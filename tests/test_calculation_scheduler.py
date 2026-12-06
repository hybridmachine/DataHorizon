# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Stage 4A priority scheduling, session-local store, clock rules, cap behavior, and hook reuse."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon import calculation_index, engine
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
            self.assertEqual(ro_book.calculation_status()["pending_count"], 0)
        self.assertEqual(path.read_bytes(), before_bytes)


if __name__ == "__main__":
    unittest.main()
