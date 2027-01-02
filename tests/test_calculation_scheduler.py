# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Stage 4A priority scheduling, session-local store, clock rules, cap behavior, and hook reuse."""

from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon import calculation_index, calculation_session, calculation_worker, engine, table_promotion
from datahorizon.calculation_store import CalculationStore
from datahorizon.calculation_worker import CalculationWorker
from datahorizon.engine import EngineError, Workbook
from datahorizon.formula import Calculator, FormulaError
from datahorizon.temporal import Temporal
from test_format_v9 import make_downgraded_v8


def mutate(book, action="edit", sheet="Sheet1", **args):
    request = dict(action=action, operation_id=uuid.uuid4().hex, expected_state=book.state(), **args)
    if action in ("edit", "paste", "move", "fill", "replace_all"):
        request.setdefault("sheet", sheet)
    return book.mutate(request)


def wait_idle(book, timeout=5.0):
    deadline = time.monotonic() + timeout
    assert book.worker is not None
    ok = book.worker.wait_until(
        lambda: book.calculation_status()["pending_count"] == 0,
        deadline,
    )
    if not ok:
        raise AssertionError(f"Worker did not settle; status={book.calculation_status()}")


@contextmanager
def few_reads(case, limit):
    """Fail when the background calculation reads more than ``limit`` cells.

    A time limit would measure the disk as well: every 128 results are stored in a transaction of their own."""
    reads, real = [], calculation_worker._Reader.raw

    def raw(*args):
        reads.append(None)
        return real(*args)
    with patch.object(calculation_worker._Reader, "raw", raw):
        yield
    case.assertLess(len(reads), limit)


class CalculationSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def _new_book(self, name="sched.dhwb", **kwargs):
        path = Path(self.temp.name) / name
        book = Workbook(path, create=True, **kwargs)
        self.addCleanup(book.close)
        return book

    def test_visible_and_fresh_priorities_preempt_background_scan(self):
        book = self._new_book("prio.dhwb")
        mutate(book, action="sheet_add", name="Target")
        s1 = book.sheet("Sheet1")
        s2 = book.sheet("Target")

        # Populate Sheet1 with many independent formulas so background scan has work before Target.
        mutate(book, sheet="Sheet1", cells=[dict(row=r, col=1, source=f"={r}+1") for r in range(1, 401)])
        # Build a 200-row chain on Target; row 200 depends on rows 1..199.
        chain = [dict(row=1, col=1, source="5")] + [
            dict(row=r, col=1, source=f"=A{r-1}+1") for r in range(2, 201)
        ]
        mutate(book, sheet="Target", cells=chain)

        published_order = []
        orig_publish = CalculationWorker.publish

        def spy_publish(worker, state, batch, digests):
            ok = orig_publish(worker, state, batch, digests)
            if ok:
                published_order.extend(key for key, _, _ in batch)
            return ok

        with patch.object(CalculationWorker, "publish", spy_publish):
            book.start_calculation_worker()
            # Request Target!A200 as Tier-1 fresh before background finishes Sheet1.
            book.worker.prioritize_fresh((s2, 200, 1, 200, 1))
            ok = book.worker.wait_until(
                lambda: book.store.result((s2, 200, 1)) == (True, 204),
                time.monotonic() + 5.0,
            )
            self.assertTrue(ok)
            wait_idle(book)

        # Target!A200 must have completed before the tail of Sheet1.
        self.assertIn((s2, 200, 1), published_order)
        self.assertIn((s1, 400, 1), published_order)
        self.assertLess(published_order.index((s2, 200, 1)), published_order.index((s1, 400, 1)))

        # Also test Tier-2 visible range via calculation="cached" on a bottom cell after editing A1.
        mutate(book, sheet="Target", cells=[dict(row=1, col=1, source="10")])
        cached = book.read("Target", dict(r1=200, r2=200, c1=1, c2=1, calculation="cached"))
        self.assertIn(cached["cells"][0]["calculation"], ("pending", "current"))
        ok = book.worker.wait_until(
            lambda: book.store.result((s2, 200, 1)) == (True, 209),
            time.monotonic() + 5.0,
        )
        self.assertTrue(ok)
        after = book.read("Target", dict(r1=200, r2=200, c1=1, c2=1, calculation="cached"))
        self.assertEqual((after["cells"][0]["calculation"], after["cells"][0]["value"]), ("current", 209))

    def test_session_clock_today_same_day_skips_dependents_and_rollover_invalidates(self):
        current_now = [datetime(2026, 6, 15, 10, 0, 0)]
        book = self._new_book("clock.dhwb", clock_source=lambda: current_now[0])
        sheet = book.sheet("Sheet1")
        mutate(book, cells=[
            dict(row=1, col=1, source="=TODAY()"),
            dict(row=1, col=2, source="=A1+1"),
            dict(row=1, col=3, source="=B1+1"),
            dict(row=2, col=1, source="=NOW()"),
            dict(row=2, col=2, source="=HOUR(A2)"),
            dict(row=3, col=1, source="100"),
        ])
        book.start_calculation_worker()
        wait_idle(book)

        # All volatile and dependent cells are resolved in session, never in SQLite dh_calc_results.
        for r, c in ((1, 1), (1, 2), (1, 3), (2, 1), (2, 2)):
            self.assertEqual(book.store.result((sheet, r, c)), (False, None))
            self.assertTrue(book.session.result((sheet, r, c))[0])
        self.assertEqual(book.session.result((sheet, 1, 1)), (True, Temporal("2026-06-15", "date")))
        self.assertEqual(book.session.result((sheet, 1, 3)), (True, Temporal("2026-06-17", "date")))
        self.assertEqual(book.session.result((sheet, 2, 2)), (True, 10))

        # Advance clock by 2 hours on the SAME UTC day and commit an unrelated cell.
        current_now[0] = datetime(2026, 6, 15, 12, 0, 0)
        recalculated = []
        orig_publish_session = CalculationWorker.publish_session

        def spy_session(worker, state, session_batch, spills=None, spilled_cells=None, failed_spills=None):
            recalculated.extend(key for key, _, _, _ in session_batch)
            return orig_publish_session(worker, state, session_batch, spills, spilled_cells, failed_spills)

        with (
            patch("datahorizon.engine.utc_clock", side_effect=lambda: current_now[0]),
            patch.object(CalculationWorker, "publish_session", spy_session),
        ):
            mutate(book, cells=[dict(row=3, col=1, source="200")])
            wait_idle(book)

        # TODAY() rechecked, returned same date -> B1 and C1 were NOT recalculated!
        self.assertIn((sheet, 1, 1), recalculated)
        self.assertNotIn((sheet, 1, 2), recalculated)
        self.assertNotIn((sheet, 1, 3), recalculated)
        # NOW() changed -> A2 and its dependent B2 WERE recalculated!
        self.assertIn((sheet, 2, 1), recalculated)
        self.assertIn((sheet, 2, 2), recalculated)
        self.assertEqual(book.session.result((sheet, 2, 2)), (True, 12))

        # Roll over to the NEXT UTC day and call explicit recalculate().
        recalculated.clear()
        current_now[0] = datetime(2026, 6, 16, 1, 0, 0)
        with patch.object(CalculationWorker, "publish_session", spy_session):
            book.recalculate()
            wait_idle(book)

        self.assertIn((sheet, 1, 1), recalculated)
        self.assertIn((sheet, 1, 2), recalculated)
        self.assertIn((sheet, 1, 3), recalculated)
        self.assertEqual(book.session.result((sheet, 1, 1)), (True, Temporal("2026-06-16", "date")))
        self.assertEqual(book.session.result((sheet, 1, 3)), (True, Temporal("2026-06-18", "date")))
        self.assertEqual(book.session.result((sheet, 2, 2)), (True, 1))

    def test_volatiles_dynamic_refs_3d_and_spills_stay_session_local_and_serve_cached(self):
        book = self._new_book("session_types.dhwb")
        mutate(book, action="sheet_add", name="Sheet2")
        s1 = book.sheet("Sheet1")
        mutate(book, sheet="Sheet1", cells=[
            dict(row=1, col=1, source="10"),
            dict(row=1, col=2, source="=RAND()"),
            dict(row=1, col=3, source='=INDIRECT("A1")*2'),
            dict(row=1, col=4, source="=OFFSET(A1,0,0)+5"),
            dict(row=1, col=5, source="=SUM(Sheet1:Sheet2!A1)"),
            dict(row=2, col=1, source="=SEQUENCE(3)"),
            dict(row=2, col=2, source="=SUM(A2#)"),
        ])
        mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="7")])

        book.start_calculation_worker()
        wait_idle(book)

        # None of these should exist in on-disk dh_calc_results.
        for r, c in ((1, 2), (1, 3), (1, 4), (1, 5), (2, 1), (2, 2)):
            self.assertEqual(book.store.result((s1, r, c)), (False, None))

        # All of them (including spilled cells A3 and A4!) must serve via calculation="cached".
        resp = book.read("Sheet1", dict(r1=1, r2=5, c1=1, c2=5, calculation="cached"))
        by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}
        self.assertEqual(by_coord[(1, 2)]["calculation"], "current")
        self.assertTrue(0.0 <= by_coord[(1, 2)]["value"] < 1.0)
        self.assertEqual(by_coord[(1, 3)]["value"], 20)
        self.assertEqual(by_coord[(1, 4)]["value"], 15)
        self.assertEqual(by_coord[(1, 5)]["value"], 17)
        self.assertEqual(by_coord[(2, 1)]["value"], 1)
        self.assertEqual((by_coord[(3, 1)]["kind"], by_coord[(3, 1)]["value"]), ("spilled", 2))
        self.assertEqual((by_coord[(4, 1)]["kind"], by_coord[(4, 1)]["value"]), ("spilled", 3))
        self.assertEqual(by_coord[(2, 2)]["value"], 6)

        # Reopening does not inherit stale session results from the previous session.
        path = book.path
        book.close()
        with closing(Workbook(path)) as reopened:
            cached = reopened.read("Sheet1", dict(r1=1, r2=2, c1=2, c2=5, calculation="cached"))
            for cell in cached["cells"]:
                self.assertEqual(cell["calculation"], "pending")

    def test_false_branch_self_ref_actual_cycle_and_deterministic_limit(self):
        book = self._new_book("errors.dhwb")
        sheet = book.sheet("Sheet1")
        mutate(book, cells=[
            dict(row=1, col=1, source="=IF(FALSE,A1,42)"),
            dict(row=2, col=1, source="TRUE"),
            dict(row=2, col=2, source="=IF(A2,C2,99)"),
            dict(row=2, col=3, source="=B2"),
            dict(row=3, col=1, source='=REPT("a",40000)'),
        ])
        book.start_calculation_worker()
        wait_idle(book)

        # False branch self-ref evaluates to 42 and is stored.
        self.assertEqual(book.store.result((sheet, 1, 1)), (True, 42))
        # Actual cycle stores #CYCLE!.
        found_b, err_b = book.store.result((sheet, 2, 2))
        found_c, err_c = book.store.result((sheet, 2, 3))
        self.assertTrue(found_b and isinstance(err_b, FormulaError) and err_b.code == "#CYCLE!")
        self.assertTrue(found_c and isinstance(err_c, FormulaError) and err_c.code == "#CYCLE!")
        # Deterministic #LIMIT! is stored and counted in calculation_status().
        found_l, err_l = book.store.result((sheet, 3, 1))
        self.assertTrue(found_l and isinstance(err_l, FormulaError) and err_l.code == "#LIMIT!")
        status = book.calculation_status()
        self.assertEqual(status["pending_count"], 0)
        self.assertEqual(status["limit_count"], 1)

        # Flipping A2 to FALSE breaks the cycle and resolves B2, C2 to 99.
        mutate(book, cells=[dict(row=2, col=1, source="FALSE")])
        wait_idle(book)
        self.assertEqual(book.store.result((sheet, 2, 2)), (True, 99))
        self.assertEqual(book.store.result((sheet, 2, 3)), (True, 99))

    def test_transactional_hook_reuses_untouched_store_and_sees_uncommitted_edits(self):
        book = self._new_book("hook_reuse.dhwb")
        sheet = book.sheet("Sheet1")
        mutate(book, cells=[
            dict(row=1, col=1, source="5"),
            dict(row=1, col=2, source="=A1*2"),
            dict(row=1, col=3, source="=100+200"),
        ])
        book.start_calculation_worker()
        wait_idle(book)
        self.assertEqual(book.store.result((sheet, 1, 2)), (True, 10))
        self.assertEqual(book.store.result((sheet, 1, 3)), (True, 300))

        handler = Path(self.temp.name) / "check_hook.py"
        handler.write_text(
            "def on_change(ctx, changes):\n"
            "    dirty_val = ctx.value('Sheet1', 1, 2)\n"
            "    clean_val = ctx.value('Sheet1', 1, 3)\n"
            "    if dirty_val != 20 or clean_val != 300:\n"
            "        raise ValueError(f'bad values: {dirty_val}, {clean_val}')\n"
            "    if changes[0]['after']['source'] == '999':\n"
            "        raise ValueError('forced rollback')\n"
        )
        book.handler = str(handler)

        evaluated_keys = []
        orig_eval = Calculator._evaluate_cell

        def spy_eval(calc_self, key):
            evaluated_keys.append(key)
            return orig_eval(calc_self, key)

        with patch.object(Calculator, "_evaluate_cell", spy_eval):
            receipt = mutate(book, cells=[dict(row=1, col=1, source="10")])
        self.assertEqual(receipt["outcome"], "committed")
        # B1 was affected by A1 and evaluated live; C1 was untouched and reused from dh_calc_results!
        self.assertIn((sheet, 1, 2), evaluated_keys)
        self.assertNotIn((sheet, 1, 3), evaluated_keys)
        wait_idle(book)
        self.assertEqual(book.store.result((sheet, 1, 2)), (True, 20))

        # Rollback must keep stored B1=20 and C1=300 intact.
        with self.assertRaises(EngineError):
            mutate(book, cells=[dict(row=1, col=1, source="999")])
        self.assertEqual(book.store.result((sheet, 1, 2)), (True, 20))
        self.assertEqual(book.store.result((sheet, 1, 3)), (True, 300))

    def test_overflow_above_index_cap_never_stays_permanently_pending(self):
        with (
            patch.object(engine, "STORED_FORMULA_LIMIT", 4),
            patch.object(calculation_index, "STORED_FORMULA_LIMIT", 4),
        ):
            book = self._new_book("cap_overflow.dhwb")
            sheet = book.sheet("Sheet1")
            mutate(book, cells=[dict(row=1, col=1, source="10")] + [
                dict(row=r, col=2, source=f"=A1+{r}") for r in range(1, 11)
            ])
            book.start_calculation_worker()
            wait_idle(book)

            status = book.calculation_status()
            self.assertEqual(status["pending_count"], 0)
            self.assertTrue(status["index_cap_reached"])
            self.assertEqual(book.store.formula_count(), 4)

            # Request an unindexed overflow cell (row 10, col 2) as visible/fresh -> resolves via overflow LRU.
            book.worker.prioritize_fresh((sheet, 10, 2, 10, 2))
            ok = book.worker.wait_until(
                lambda: book.session.result((sheet, 10, 2)) == (True, 20),
                time.monotonic() + 5.0,
            )
            self.assertTrue(ok)
            cached = book.read("Sheet1", dict(r1=10, r2=10, c1=2, c2=2, calculation="cached"))
            self.assertEqual((cached["cells"][0]["calculation"], cached["cells"][0]["value"]), ("current", 20))

            # Editing A1 clears the overflow LRU so stale overflow values are never served.
            mutate(book, cells=[dict(row=1, col=1, source="50")])
            self.assertEqual(book.session.result((sheet, 10, 2)), (False, None))
            book.worker.prioritize_fresh((sheet, 10, 2, 10, 2))
            ok = book.worker.wait_until(
                lambda: book.session.result((sheet, 10, 2)) == (True, 60),
                time.monotonic() + 5.0,
            )
            self.assertTrue(ok)

    def test_readonly_and_pre_v9_sessions_run_scheduler_on_private_store(self):
        path = Path(self.temp.name) / "legacy_ro.dhwb"
        make_downgraded_v8(path)
        with closing(sqlite3.connect(path)) as db, db:
            sheet = db.execute("SELECT id FROM sheets").fetchone()[0]
            db.execute("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,1,2,'=A1+5')", (sheet,))
            db.execute("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,1,3,'=TODAY()')", (sheet,))

        before_bytes = path.read_bytes()
        with closing(Workbook(path, readonly=True)) as ro_book:
            ro_book.start_calculation_worker()
            wait_idle(ro_book)
            self.assertEqual(ro_book.store.result((sheet, 1, 2)), (True, 47))
            self.assertTrue(ro_book.session.result((sheet, 1, 3))[0])
            status = ro_book.calculation_status()
            self.assertEqual(status["pending_count"], 0)
            # H5: private store generation must advance when persistent results publish.
            self.assertGreater(status["generation"], 0)
            self.assertGreater(ro_book.store.generation(), 0)
        self.assertEqual(path.read_bytes(), before_bytes)

    def test_session_clips_spills_by_viewport_and_projected_rows(self):
        from datahorizon.calculation_session import SessionCalculationStore

        class ProbeMap(dict):
            def items(self):
                raise AssertionError("Narrow read scanned every spill child")

        store = SessionCalculationStore()
        origin = ("s", 1, 1)
        children = {("s", r, c): (origin, r * c) for r in range(2, 102) for c in (1, 2)}
        store.publish([], spilled_cells=children)
        self.assertEqual(store.spilled_in("s", 1, 1, 1048576, 16384), children)
        self.assertEqual(store.spilled_in("s", 1, 1, 1048576, 16384, {2}),
                         {("s", 2, 1): (origin, 2), ("s", 2, 2): (origin, 4)})
        store._spilled_by_sheet["s"] = ProbeMap(children)
        self.assertEqual(store.spilled_in("s", 101, 2, 101, 2), {("s", 101, 2): (origin, 202)})
        self.assertEqual(store.spilled_in("s", 1, 2, 101, 3, {1, 2, 101}),
                         {("s", 2, 2): (origin, 4), ("s", 101, 2): (origin, 202)})
        self.assertEqual(store.spilled_in("s", 1, 1, 101, 2, set()), {})

    def test_pinned_clipboard_probes_only_requested_fixed_children(self):
        book = self._new_book()
        sid = book.sheet("Sheet1")
        mutate(book, "fixed_array_set", r1=1, c1=1, r2=512, c2=1, formula="=SEQUENCE(512)")
        book.start_calculation_worker()
        wait_idle(book)
        with patch.object(book.session, "spilled_in", wraps=book.session.spilled_in) as read:
            result = book.read("Sheet1", dict(rows=[2, 512], c1=1, c2=1),
                               include_merges=True, require_current=True)
            self.assertEqual([c["value"] for c in result["cells"]], [2, 512])
            self.assertTrue(all(c["fixed_array_member"] for c in result["cells"]))
            read.assert_called_once_with(sid, 2, 1, 512, 1, allowed_rows={2, 512})

    def test_worker_releases_projection_before_cyclic_collection(self):
        import gc
        import sys
        import weakref
        from datahorizon import calculation_worker as worker

        book = self._new_book()
        sid = book.sheet("Sheet1")
        key = (sid, 1, 1)
        mutate(book, "fixed_array_set", r1=1, c1=1, r2=512, c2=1, formula="=SEQUENCE(512)")
        refs = []

        class Tracked(worker._Calculator):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                refs.append(weakref.ref(self))

        was_enabled = gc.isenabled()
        try:
            gc.disable()
            with patch.object(worker, "_Calculator", Tracked):
                for batch_size in (1, 512):
                    with patch.object(worker, "BATCH_RESULTS", batch_size):
                        result = worker._evaluate_keys(book.db, book, [key], lambda: None, False)
                    self.assertEqual(result[7][(sid, 512, 1)], (key, 512))
                    if sys.implementation.name == "cpython":
                        self.assertIsNone(refs[-1](), "Worker still retains the finished calculator")
        finally:
            if was_enabled:
                gc.enable()

    def test_spill_origin_served_from_session_preserves_spills_on_fresh_and_worker_dependents(self):
        """Regression for C1: worker evaluating C2 = =A3+10 after A2 = =SEQUENCE(3), plus fresh read."""
        book = self._new_book("c1_spills.dhwb")
        sheet = book.sheet("Sheet1")
        mutate(book, cells=[
            dict(row=2, col=1, source="=SEQUENCE(3)"),
            dict(row=2, col=2, source="=SUM(A2#)"),
            dict(row=2, col=3, source="=A3+10"),
        ])
        book.start_calculation_worker()
        wait_idle(book)

        # C2 must NOT have been corrupted into dh_calc_results with 10; it must be 12 in session.
        self.assertEqual(book.store.result((sheet, 2, 3)), (False, None))
        self.assertEqual(book.session.result((sheet, 2, 3)), (True, 12))

        # Fresh read after worker warms session must still return all spilled cells and exact values.
        fresh = book.read("Sheet1", dict(r1=1, r2=5, c1=1, c2=3, calculation="fresh"))
        by_coord = {(c["row"], c["col"]): c for c in fresh["cells"]}
        self.assertEqual(by_coord[(2, 1)]["value"], 1)
        self.assertEqual((by_coord[(3, 1)]["kind"], by_coord[(3, 1)]["value"]), ("spilled", 2))
        self.assertEqual((by_coord[(4, 1)]["kind"], by_coord[(4, 1)]["value"]), ("spilled", 3))
        self.assertEqual(by_coord[(2, 2)]["value"], 6)
        self.assertEqual(by_coord[(2, 3)]["value"], 12)

    def test_overflow_lru_does_not_leak_into_session_results_and_evicts_cleanly(self):
        """Regression for C2 & H2: overflow stays strictly in bounded _overflow LRU, and its dependents stay volatile."""
        with (
            patch.object(engine, "STORED_FORMULA_LIMIT", 2),
            patch.object(calculation_index, "STORED_FORMULA_LIMIT", 2),
            patch.object(calculation_session, "OVERFLOW_CACHE_LIMIT", 3),
        ):
            book = self._new_book("c2_overflow.dhwb")
            sheet = book.sheet("Sheet1")
            mutate(book, cells=[dict(row=1, col=1, source="10")] + [
                dict(row=r, col=2, source=f"=A1+{r}") for r in range(1, 9)
            ])
            book.start_calculation_worker()
            wait_idle(book)

            for r in range(3, 9):
                book.worker.prioritize_fresh((sheet, r, 2, r, 2))
                ok = book.worker.wait_until(
                    lambda row=r: book.session.result((sheet, row, 2)) == (True, 10 + row),
                    time.monotonic() + 5.0,
                )
                self.assertTrue(ok)

            # Zero overflow keys leaked into unbounded _results or _index; _overflow stays <= 3.
            self.assertEqual(len(book.session._results), 0)
            self.assertEqual(len(book.session._overflow), 3)

            # Mid-batch cap crossing during prioritize_fresh (H3) must still resolve every cell in rect
            # (2 in dh_calc_results + 3 in _overflow LRU == all 5 cells resolved simultaneously).
            book2 = self._new_book("h3_midbatch.dhwb")
            s2 = book2.sheet("Sheet1")
            mutate(book2, cells=[dict(row=1, col=1, source="1")] + [
                dict(row=r, col=2, source=f"=A1+{r}") for r in range(1, 6)
            ])
            book2.start_calculation_worker()
            book2.worker.prioritize_fresh((s2, 1, 2, 5, 2))
            ok = book2.worker.wait_until(
                lambda: all(
                    book2.store.result((s2, r, 2))[0] or book2.session.result((s2, r, 2))[0]
                    for r in range(1, 6)
                ),
                time.monotonic() + 5.0,
            )
            self.assertTrue(ok)

    def test_cross_sheet_shrinking_and_scalar_to_spill_invalidation_and_tx_hooks(self):
        """Regression for C3: cross-sheet shrink removes ghost spills; scalar->spill invalidates store & session & hooks."""
        book = self._new_book("c3_spills.dhwb")
        mutate(book, action="sheet_add", name="Sheet2")
        s1 = book.sheet("Sheet1")
        s2 = book.sheet("Sheet2")
        mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="5")])
        mutate(book, sheet="Sheet1", cells=[
            dict(row=1, col=2, source="=SEQUENCE(Sheet2!A1)"),
            dict(row=1, col=4, source="=B3+10"),
            dict(row=1, col=3, source="=YEAR(TODAY())+B3"),
        ])
        book.start_calculation_worker()
        wait_idle(book)

        # Shrink Sheet2!A1 from 5 to 2 -> B3..B5 must vanish (no ghost spilled cells!).
        mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="2")])
        wait_idle(book)
        cached = book.read("Sheet1", dict(r1=1, r2=6, c1=1, c2=4, calculation="cached"))
        by_coord = {(c["row"], c["col"]): c for c in cached["cells"]}
        self.assertIn((2, 2), by_coord)
        self.assertNotIn((3, 2), by_coord)
        self.assertNotIn((4, 2), by_coord)
        self.assertNotIn((5, 2), by_coord)
        self.assertEqual(by_coord[(1, 4)]["value"], 10)  # B3 is blank -> 0 + 10

        # Expand Sheet2!A1 from 1 (scalar) to 5 -> stored D1 (=B3+10) and session C1 (=YEAR(TODAY())+B3) must update!
        mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="1")])
        wait_idle(book)
        self.assertEqual(book.store.result((s1, 1, 4)), (True, 10))
        mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="5")])
        wait_idle(book)
        cached2 = book.read("Sheet1", dict(r1=1, r2=6, c1=1, c2=4, calculation="cached"))
        by_coord2 = {(c["row"], c["col"]): c for c in cached2["cells"]}
        self.assertEqual(by_coord2[(1, 4)]["value"], 13)
        self.assertEqual(by_coord2[(1, 3)]["value"], book.session.current_clock().year + 3)

        # Cross-sheet spill edit inside a transaction must not serve stale dh_calc_results to hook.
        mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="1")])
        wait_idle(book)
        self.assertEqual(book.store.result((s1, 1, 4)), (True, 10))
        handler = Path(self.temp.name) / "spill_hook.py"
        handler.write_text(
            "def on_change(ctx, changes):\n"
            "    v = ctx.value('Sheet1', 1, 4)\n"
            "    if v != 13:\n"
            "        raise ValueError(f'stale cross-sheet spill value: {v}')\n"
        )
        book.handler = str(handler)
        receipt = mutate(book, sheet="Sheet2", cells=[dict(row=1, col=1, source="5")])
        self.assertEqual(receipt["outcome"], "committed")

    def test_table_promotion_preview_on_reopened_workbook_with_stored_results(self):
        """Regression for C4: table_promotion.preview() must not crash with AttributeError on self.changes."""
        path = Path(self.temp.name) / "c4_promote.dhwb"
        with closing(Workbook(path, create=True)) as book:
            mutate(book, cells=[
                dict(row=1, col=1, source="Name"),
                dict(row=1, col=2, source="Total"),
                dict(row=2, col=1, source="Pen"),
                dict(row=2, col=2, source="=2+3"),
            ])
            book.read("Sheet1", dict(r1=1, r2=2, c1=1, c2=2))
            self.assertGreater(book.store.formula_count(), 0)

        # Reopen fresh without calling mutate() first.
        with closing(Workbook(path)) as reopened:
            preview = table_promotion.preview(
                reopened,
                dict(sheet="Sheet1", r1=1, r2=2, c1=1, c2=2, name="Items", expected_state=reopened.state()),
            )
            self.assertEqual(len(preview["columns"]), 2)

    def test_clock_recheck_kind_change_back_to_back_and_invalid_cell_no_spin(self):
        """Regression for H1: kind flip invalidates dependents; double advance preserves prev; invalid cell doesn't spin."""
        current_now = [datetime(2026, 6, 15, 10, 0, 0)]
        book = self._new_book("h1_clock.dhwb", clock_source=lambda: current_now[0])
        sheet = book.sheet("Sheet1")
        mutate(book, cells=[
            dict(row=1, col=1, source="=TODAY()"),
            dict(row=1, col=2, source="=A1+1"),
            dict(row=3, col=1, source="=IF(TODAY()=DATE(2026,6,15),1,SEQUENCE(2,,10))"),
            dict(row=3, col=2, source="=A3+5"),
        ])
        book.start_calculation_worker()
        wait_idle(book)
        self.assertEqual(book.session.result((sheet, 3, 2)), (True, 6))

        # Double advance on same day must NOT clobber saved previous value with None.
        current_now[0] = datetime(2026, 6, 15, 11, 0, 0)
        book.session.advance_clock(force_all_clock=True)
        current_now[0] = datetime(2026, 6, 15, 12, 0, 0)
        book.session.advance_clock(force_all_clock=True)
        self.assertEqual(book.session._clock_recheck[(sheet, 1, 1)], Temporal("2026-06-15", "date"))
        book.worker.wake()
        wait_idle(book)

        # Flip day to June 16: A3 changes from scalar "clock" (1) to spilling "volatile" (10, 11) -> B3 must update to 15!
        current_now[0] = datetime(2026, 6, 16, 1, 0, 0)
        book.recalculate()
        wait_idle(book)
        self.assertEqual(book.session.result((sheet, 3, 2)), (True, 15))

    def test_cumulative_8mib_input_cache_does_not_persist_limit_for_valid_formula(self):
        """Regression for H4: cumulative Calculator.bytes > 8 MiB must not store #LIMIT! in dh_calc_results."""
        book = self._new_book("h4_bytes.dhwb")
        sheet = book.sheet("Sheet1")
        payload = "x" * 60000
        # 145 * 60 KiB > 8 MiB; read via formulas in one Calculator so Calculator.bytes crosses 8 MiB before =1+1.
        mutate(book, cells=[dict(row=r, col=2, source=payload, kind="text") for r in range(1, 76)])
        mutate(book, cells=[dict(row=r, col=2, source=payload, kind="text") for r in range(76, 146)])
        mutate(book, cells=[dict(row=r, col=1, source=f"=LEN(B{r})") for r in range(1, 146)]
               + [dict(row=146, col=1, source="=1+1")])
        resp = book.read("Sheet1", dict(r1=1, r2=146, c1=1, c2=1, preview=True))
        self.assertEqual(resp["cells"][-1]["display"], "#LIMIT!")
        # Must NOT have persisted #LIMIT! for =1+1.
        self.assertEqual(book.store.result((sheet, 146, 1)), (False, None))
        # Reading =1+1 on its own returns 2.
        solo = book.read("Sheet1", dict(r1=146, r2=146, c1=1, c2=1))
        self.assertEqual(solo["cells"][0]["value"], 2)

    def test_warm_cached_read_does_not_wake_idle_worker(self):
        """Regression for M2: warm calculation='cached' read with zero pending cells keeps worker idle."""
        book = self._new_book("m2_warm.dhwb")
        sheet = book.sheet("Sheet1")
        mutate(book, cells=[dict(row=1, col=1, source="5"), dict(row=1, col=2, source="=A1*3")])
        book.start_calculation_worker()
        wait_idle(book)
        state_pair = (book.state(), book.version)
        # The worker has one more look at the workbook after the last result, and is idle then.
        self.assertTrue(book.worker.wait_until(lambda: book.worker.is_idle_for(state_pair), time.monotonic() + 10))

        with patch.object(book.worker, "set_visible_range", side_effect=AssertionError("must not wake on warm read")):
            resp = book.read("Sheet1", dict(r1=1, r2=1, c1=1, c2=2, calculation="cached"))
        self.assertEqual(resp["cells"][1]["value"], 15)
        self.assertTrue(book.worker.is_idle_for(state_pair))

    def test_deep_chain_priority_visible_read_avoids_quadratic_rewalk(self):
        """Regression: scrolling to the tail of a deep chain drains its ancestor stack linearly across batches."""
        rows = 4000
        book = self._new_book("deep_tail.dhwb")
        path = book.path
        sheet = book.sheet("Sheet1")
        book.db.execute("BEGIN")
        book.db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,1,'1','number')", (sheet,))
        book.db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,2,'=A1','formula')", (sheet,))
        book.db.executemany(
            "INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,2,?,'formula')",
            ((sheet, r, f"=B{r - 1}+1") for r in range(2, rows + 1)),
        )
        # Also put a row-1 cell depending on the tail to cover background-scan continuation.
        book.db.execute(
            "INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,3,?,'formula')",
            (sheet, f"=B{rows}+10"),
        )
        book.db.execute("COMMIT")
        book.close()

        reopened = Workbook(path)
        self.addCleanup(reopened.close)
        # Each cell of the chain is read about twice. Walking the chain again for every batch takes 16 reads for each.
        with few_reads(self, 4 * rows):
            reopened.start_calculation_worker()
            # Register Tier-2 visible range at the tail of the uncalculated chain.
            reopened.read("Sheet1", dict(r1=rows - 5, r2=rows, c1=2, c2=2, calculation="cached"))
            wait_idle(reopened, timeout=60.0)
        tail = reopened.read("Sheet1", dict(r1=rows, r2=rows, c1=2, c2=2, calculation="fresh"))["cells"][0]
        self.assertEqual((tail["calculation"], tail["value"]), ("current", rows))
        top = reopened.read("Sheet1", dict(r1=1, r2=1, c1=3, c2=3, calculation="fresh"))["cells"][0]
        self.assertEqual((top["calculation"], top["value"]), ("current", rows + 10))

    def test_background_scan_deep_chain_continuation_without_visible_read(self):
        """Regression: background evaluate_page drains ancestor stacks linearly with no visible read."""
        rows = 4000
        book = self._new_book("bg_deep_tail.dhwb")
        path = book.path
        sheet = book.sheet("Sheet1")
        book.db.execute("BEGIN")
        book.db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,1,?,'formula')", (sheet, f"=B{rows}+10"))
        book.db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,2,'1','number')", (sheet,))
        book.db.executemany(
            "INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,2,?,'formula')",
            ((sheet, r, f"=B{r - 1}+1") for r in range(2, rows + 1)),
        )
        book.db.execute("COMMIT")
        book.close()

        reopened = Workbook(path)
        self.addCleanup(reopened.close)
        with few_reads(self, 4 * rows):
            reopened.start_calculation_worker()
            # No visible read: pure Tier-3 background page scan starting at A1 (=B4000+10).
            wait_idle(reopened, timeout=60.0)
        top = reopened.read("Sheet1", dict(r1=1, r2=1, c1=1, c2=1, calculation="fresh"))["cells"][0]
        self.assertEqual((top["calculation"], top["value"]), ("current", rows + 10))

    def test_source_may_spill_distinguishes_scalar_and_spilling_lookup_wrappers(self):
        """Regression: _source_may_spill keeps 1x1 XLOOKUP / 2-arg 2D INDEX spills and skips scalar wrappers."""
        from datahorizon.engine import _source_may_spill

        # Must remain spill candidates (false-negative regressions).
        self.assertTrue(_source_may_spill('=XLOOKUP("a", A1, B1:D1)'))
        self.assertTrue(_source_may_spill('=XLOOKUP("a", A1:A1, B1:B3)'))
        self.assertTrue(_source_may_spill('=IF(TRUE, INDEX(A1:C3, 2))'))
        self.assertTrue(_source_may_spill('=INDEX(XLOOKUP("a", A1:A2, B1:C2) + XLOOKUP("a", D1:E1, F1:G2), 1)'))

        # Must NOT be spill candidates (false-positive regressions).
        self.assertFalse(_source_may_spill('=XLOOKUP("x", B1:B1, A1:A1)+1'))
        self.assertFalse(_source_may_spill('=SUM(A1:A10) + XLOOKUP("a", B1:B10, C1:C10)'))
        self.assertFalse(_source_may_spill('=INDEX(A1:A10, 1) + AVERAGE(B1:B10)'))
        self.assertFalse(_source_may_spill('=INDEX(A1:C10, 2, 3) * 2'))

        # End-to-end runtime check: 1x1 XLOOKUP into multi-cell 1D return must spill on read.
        book = self._new_book("xlookup_spill.dhwb")
        mutate(book, cells=[
            dict(row=1, col=1, source="a"),
            dict(row=1, col=2, source="10"),
            dict(row=1, col=3, source="20"),
            dict(row=1, col=4, source="30"),
            dict(row=2, col=1, source='=XLOOKUP("a", A1, B1:D1)'),
        ])
        book.start_calculation_worker()
        wait_idle(book)
        row2 = {c["col"]: c["value"] for c in book.read("Sheet1", dict(r1=2, r2=2, c1=1, c2=3, calculation="fresh"))["cells"]}
        self.assertEqual(row2, {1: 10, 2: 20, 3: 30})


if __name__ == "__main__":
    unittest.main()
