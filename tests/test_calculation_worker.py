# SPDX-License-Identifier: GPL-3.0-only
"""Recovery tests observe the SQLite result store without triggering a calculation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from calculation_fixture import create_fixture, expected_value
from datahorizon import calculation_worker
from datahorizon.calculation_worker import CalculationWorker
from datahorizon.calculation_store import CalculationStore
from datahorizon.client import LocalService
from datahorizon.engine import EngineError, Workbook
from datahorizon.formula import FormulaError
from test_format_v9 import make_downgraded_v8


def edit_first(book, source):
    return book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex,
                            expected_state=book.state(), sheet="Sheet1",
                            cells=[dict(row=1, col=1, source=source)]))


class CalculationWorkerTests(unittest.TestCase):
    def test_concurrent_state_read_waits_for_rollback(self):
        with (tempfile.TemporaryDirectory() as temp,
              closing(Workbook(Path(temp)/"state.dhwb", create=True)) as book,
              ThreadPoolExecutor(max_workers=1) as readers):
            expected = book.state()
            started = threading.Event()

            def read_state():
                started.set()
                return book.state()

            with book.lock:
                book.db.execute("BEGIN IMMEDIATE")
                try:
                    book.db.execute("UPDATE dh_meta SET revision=revision+1")
                    self.assertNotEqual(book.state(), expected)
                    pending = readers.submit(read_state)
                    self.assertTrue(started.wait(5))
                    with self.assertRaises(TimeoutError):
                        pending.result(timeout=0.1)
                finally:
                    book.db.rollback()
            self.assertEqual(pending.result(timeout=5), expected)

    def test_page_boundaries_include_stored_inputs_and_skip_cached_formulas(self):
        with (tempfile.TemporaryDirectory() as temp,
              closing(Workbook(Path(temp)/"pages.dhwb", create=True)) as book,
              patch.object(calculation_worker, "PAGE_CELLS", 3)):
            sheet = book.sheet("Sheet1")
            db = book.db
            db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,?,?,?)", [
                (sheet, 1, 1, "=3", "formula"), (sheet, 1, 7, "=4", "text"),
                (sheet, 1, 8, "=5", "auto"), (sheet, 1, 10, "=6", "formula"),
                (sheet, 64, 9, "7", "auto"), (sheet, 65, 1, "=8", "formula"),
                (sheet, 1048576, 16384, "=9", "auto"),
            ])
            book.store.write([((sheet, 1, 1), 3, [])])
            cursor = (0, 0)
            for end, expected in (((1, 8), [(sheet, 1, 8)]),
                                  ((65, 1), [(sheet, 1, 10), (sheet, 65, 1)]),
                                  (None, [(sheet, 1048576, 16384)])):
                cursor, missing = calculation_worker._missing_page(db, "main", sheet, cursor)
                self.assertEqual((cursor, missing), (end, expected))
                self.assertFalse(db.in_transaction)

    def test_page_seek_and_filter_share_one_snapshot_during_a_direct_write(self):
        with (tempfile.TemporaryDirectory() as temp,
              closing(Workbook(Path(temp)/"snapshot.dhwb", create=True)) as book,
              closing(sqlite3.connect(book.path, isolation_level=None)) as other,
              patch.object(calculation_worker, "PAGE_CELLS", 2)):
            sheet = book.sheet("Sheet1")
            db = book.db
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            insert = "INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,1,'=1','formula')"
            db.executemany(insert, [(sheet, 1), (sheet, 3)])
            wrote = []
            def insert_before_filter(sql):
                if "NOT EXISTS" in sql and not wrote:
                    other.execute(insert, (sheet, 2))
                    wrote.append(True)
            db.set_trace_callback(insert_before_filter)
            first = calculation_worker._missing_page(db, "main", sheet, (0, 0))
            db.set_trace_callback(None)
            self.assertTrue(wrote)
            self.assertEqual(first, ((3, 1), [(sheet, 1, 1), (sheet, 3, 1)]))
            self.assertFalse(db.in_transaction)
            self.assertEqual(calculation_worker._missing_page(db, "main", sheet, (0, 0)),
                             ((2, 1), [(sheet, 1, 1), (sheet, 2, 1)]))

    def test_clean_page_run_yields_and_obeys_priority_before_next_page(self):
        with (tempfile.TemporaryDirectory() as temp,
              closing(Workbook(Path(temp)/"clean.dhwb", create=True)) as book,
              patch.object(calculation_worker, "PAGE_CELLS", 2),
              patch.object(calculation_worker, "CLEAN_PAGES_PER_CONNECTION", 3)):
            sheet = book.sheet("Sheet1")
            book.db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,1,'1','number')",
                                [(sheet, row) for row in range(1, 9)])
            book.db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,9,1,'=42','formula')", (sheet,))
            def evaluate(cursor, checkpoint=lambda: None):
                return calculation_worker.evaluate_page(book.path, None, sheet, cursor, checkpoint)
            with patch.object(calculation_worker, "_missing_page", wraps=calculation_worker._missing_page) as page:
                def preempt():
                    if page.call_count:
                        raise calculation_worker._Preempt()
                with self.assertRaises(calculation_worker._Preempt):
                    evaluate((0, 0), preempt)
                self.assertEqual(page.call_count, 1)
            cursor, batch, *_ = evaluate((0, 0))
            self.assertEqual((cursor, batch), ((6, 1), []))
            cursor, batch, *_ = evaluate(cursor)
            self.assertIsNone(cursor)
            self.assertEqual([(key, value) for key, value, _ in batch], [((sheet, 9, 1), 42)])

    def wait_for_result(self, path, key, expected):
        with closing(sqlite3.connect(path)) as db:
            store = CalculationStore(db, "main")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                result = store.result(key)
                if result == (True, expected):
                    return
                time.sleep(.01)
            self.fail(f"Expected stored {expected} at {key}, last observed {result}")

    def test_idle_service_recovers_running_total_after_committed_invalidation(self):
        rows = 512
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "total.dhwb"
            sheet = create_fixture(path, rows)["data"]
            key = sheet, rows, 10
            total = expected_value(rows, "Sheet1", rows, 10)
            with closing(Workbook(path)) as book:
                for first in range(1, rows + 1, 64):
                    book.read(sheet, dict(r1=first, r2=first+63, c1=10, c2=10))
                self.assertEqual(book.store.result(key), (True, total))

            child = subprocess.run([sys.executable, __file__, "--child", str(path), "before"], timeout=10)
            self.assertEqual(child.returncode, 73)
            with closing(sqlite3.connect(path)) as db:
                store = CalculationStore(db, "main")
                self.assertEqual(store.roots(), [])
                self.assertEqual(store.result(key), (False, None))

            with LocalService() as client, client.open(path) as managed:
                self.wait_for_result(path, key, total + 9)
                managed.set(1, 1, "21")
                self.wait_for_result(path, key, total + 20)

    def test_kill_after_first_worker_batch_resumes_remaining_chain(self):
        rows = 1536
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "partial.dhwb"
            sheet = create_fixture(path, rows)["data"]
            child = subprocess.run([sys.executable, __file__, "--child", str(path), "during"], timeout=15)
            self.assertEqual(child.returncode, 74)
            with closing(sqlite3.connect(path)) as db:
                store = CalculationStore(db, "main")
                self.assertEqual(store.result((sheet, 1, 10)), (True, 10))
                self.assertEqual(store.result((sheet, rows, 10)), (False, None))
            with closing(Workbook(path)) as book:
                book.start_calculation_worker()
                self.wait_for_result(path, (sheet, rows, 10), expected_value(rows, "Sheet1", rows, 10) + 9)

    def test_restart_at_cap_recovers_indexed_formulas_after_unadmitted_batch(self):
        with (tempfile.TemporaryDirectory() as temp,
              patch("datahorizon.engine.STORED_FORMULA_LIMIT", 5),
              patch("datahorizon.calculation_worker.BATCH_RESULTS", 2)):
            path = Path(temp) / "cap.dhwb"
            with closing(Workbook(path, create=True)) as book:
                sheet = book.sheet("Sheet1")
                inputs = [dict(row=1, col=1, source="1")]
                inputs += [dict(row=r, col=1, source=f"=A1+{r}") for r in range(10, 15)]
                book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex,
                                 expected_state=book.state(), cells=inputs))
                book.read(sheet, dict(r1=10, r2=14, c1=1, c2=1))
                self.assertEqual(len(book.index), 5)
                # The first new formula fills a batch from its nested precedents.
                # Every member is unindexed, and the invalidated rows follow it.
                book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex,
                                 expected_state=book.state(), cells=[
                                     dict(row=r, col=2, source=f"=B{r+1}+1") for r in range(1, 7)]))
                edit_first(book, "5")
                self.assertEqual(book.store.formula_count(), 0)
            with closing(Workbook(path)) as book:
                book.start_calculation_worker()
                self.wait_for_result(path, (sheet, 14, 1), 19)
                with book.lock:
                    self.assertEqual(len(book.index), 5)
                    self.assertEqual(book.store.formula_count(), 5)
                    for r in range(10, 15):
                        self.assertEqual(book.store.result((sheet, r, 1)), (True, r+5))

    def test_each_worker_formula_gets_its_own_input_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "budget.dhwb"
            with closing(Workbook(path, create=True)) as book:
                sheet = book.sheet("Sheet1")
            rows = 145
            payload = "x" * 60000
            large = "=SUM(" + ",".join(f"LEN(B{r})" for r in range(1, rows+1)) + ")"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,1,1,?)", (sheet, large))
                db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,?,2,?)",
                               ((sheet, r, payload) for r in range(1, rows+1)))
                db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,?,3,?)",
                               ((sheet, r, f"=LEN(B{r})") for r in range(1, rows+1)))
            with patch("datahorizon.calculation_worker.BATCH_RESULTS", 512), closing(Workbook(path)) as book:
                with self.assertRaisesRegex(FormulaError, "input cache exceeds"):
                    book.calculator(seconds=5, transactional=True).cell(sheet, 1, 1)
                book.start_calculation_worker()
                self.wait_for_result(path, (sheet, rows, 3), len(payload))
                with book.lock:
                    self.assertEqual(book.store.result((sheet, 1, 1)), (False, None))
                    self.assertEqual(book.store.formula_count(), rows)

    def test_consecutive_worker_edits_leave_dependent_walk_until_after_commit(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp)/"rapid.dhwb", create=True)) as book:
            sheet = book.sheet("Sheet1")
            book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(),
                             cells=[dict(row=1, col=1, source="1"), dict(row=1, col=2, source="=A1*2")]))
            book.start_calculation_worker()
            self.wait_for_result(book.path, (sheet, 1, 2), 2)
            with book.lock, patch.object(book.index, "affected", side_effect=AssertionError("synchronous walk")):
                edit_first(book, "3")
                edit_first(book, "5")
                self.assertTrue(book.store.roots())
            self.wait_for_result(book.path, (sheet, 1, 2), 10)

    def test_newer_edit_wins_between_evaluation_and_publication(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp)/"race.dhwb", create=True)) as book:
            sheet = book.sheet("Sheet1")
            edit_first(book, "=1+1")
            evaluated, resume = threading.Event(), threading.Event()
            publish = CalculationWorker.publish
            writes = []
            write = book.store.write
            def record(items):
                writes.extend(value for key, value, _ in items if key == (sheet, 1, 1))
                write(items)
            def paused(worker, state, batch, digests):
                evaluated.set()
                if not resume.wait(5):
                    raise TimeoutError("Test did not release worker")
                return publish(worker, state, batch, digests)
            with patch.object(CalculationWorker, "publish", paused), patch.object(book.store, "write", record):
                book.start_calculation_worker()
                try:
                    self.assertTrue(evaluated.wait(3))
                    receipt = edit_first(book, "=3+4")
                    with book.lock:
                        self.assertFalse(book.store.result((sheet, 1, 1))[0])
                finally:
                    resume.set()
                self.wait_for_result(book.path, (sheet, 1, 1), 7)
                with book.lock:
                    self.assertEqual(set(writes), {7})
                    self.assertEqual(book.state(), receipt["state"])
                    self.assertEqual(len(book.undo), 2)
                    self.assertEqual(book.db.execute("SELECT count(*) FROM operations").fetchone()[0], 2)

    def test_clean_open_prepares_writable_index_and_keeps_readonly_tiles_lazy(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "warm.dhwb"
            with closing(Workbook(path, create=True)) as seed:
                seed.mutate(dict(action="edit", operation_id="seed", expected_state=seed.state(),
                                 cells=[dict(row=1, col=1, source="3"), dict(row=1, col=2, source="=A1*2")]))
                self.assertEqual(seed.read("Sheet1", dict(r1=1, c1=2, r2=1, c2=2))["cells"][0]["value"], 6)

            args = dict(r1=1, c1=2, r2=1, c2=2, calculation="cached")
            for readonly in (True, False):
                with self.subTest(readonly=readonly), closing(Workbook(path, readonly=readonly)) as book:
                    self.assertEqual(book.info()["calculation_status"]["pending_count"], 0)
                    book.start_calculation_worker()
                    with book.lock:
                        self.assertEqual(book.index is None, readonly)
                        with patch.object(book.store, "precedents", side_effect=AssertionError("tile loaded index")):
                            current = book.read("Sheet1", args)["cells"][0]
                            self.assertEqual((current["calculation"], current["value"]), ("current", 6))
                            if not readonly:
                                edit_first(book, "8")
                                self.assertEqual(book.read("Sheet1", args)["cells"][0]["calculation"], "pending")
                    if not readonly:
                        self.assertTrue(book.wait_for_calculation(timeout=5)["completed"])
                        self.assertEqual(book.read("Sheet1", args)["cells"][0]["value"], 16)

    def test_cached_read_after_external_change_does_not_serve_old_precedents(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "refresh.dhwb"
            with closing(Workbook(path, create=True)) as seed:
                seed.mutate(dict(action="edit", operation_id="seed", expected_state=seed.state(),
                                 cells=[dict(row=1, col=1, source="3"), dict(row=90, col=2, source="=A1*2")]))
                self.assertEqual(seed.read("Sheet1", dict(r1=90, c1=2, r2=90, c2=2))["cells"][0]["value"], 6)

            with closing(Workbook(path, readonly=True)) as book:
                scope = dict(r1=90, c1=2, r2=90, c2=2)
                self.assertEqual(book.read("Sheet1", dict(scope, calculation="cached"))["cells"][0]["value"], 6)
                self.assertIsNone(book.index)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("UPDATE cells SET source='9' WHERE row=1 AND col=1")
                pending = book.read("Sheet1", dict(scope, calculation="cached"))["cells"][0]
                self.assertEqual((pending["calculation"], pending["value"]), ("pending", None))
                self.assertEqual(book.read("Sheet1", scope)["cells"][0]["value"], 18)

    def test_immediate_cached_read_undo_and_structural_edit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"changes.dhwb"
            sheet = create_fixture(path, 160)["data"]
            key = (sheet, 160, 10)
            total = expected_value(160, "Sheet1", 160, 10)
            with closing(Workbook(path)) as book:
                book.start_calculation_worker()
                self.wait_for_result(path, key, total)
                with book.lock:
                    edit_first(book, "5")
                    response = book.read(sheet, dict(r1=160, r2=160, c1=10, c2=10, calculation="cached"))
                    self.assertEqual(response["cells"][0]["calculation"], "pending")
                self.wait_for_result(path, key, total + 4)
                book.mutate(dict(action="undo", operation_id=uuid.uuid4().hex, expected_state=book.state()))
                self.wait_for_result(path, key, total)
                book.mutate(dict(action="rows_insert", sheet=sheet, start=1, count=1,
                                 operation_id=uuid.uuid4().hex, expected_state=book.state()))
                self.wait_for_result(path, (sheet, 161, 10), total)

    def test_locked_store_retries_and_readonly_work_uses_private_store(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"locked.dhwb"
            with closing(Workbook(path, create=True)) as book:
                sheet = book.sheet("Sheet1")
                edit_first(book, "=6*7")
                with closing(sqlite3.connect(path)) as reader:
                    reader.execute("BEGIN")
                    reader.execute("SELECT * FROM dh_meta").fetchall()
                    book.start_calculation_worker()
                    deadline = time.monotonic()+3
                    while not book.store_skips and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertGreater(book.store_skips, 0)
                self.wait_for_result(path, (sheet, 1, 1), 42)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE cells SET source='=2+3'")
            before = path.read_bytes()
            with closing(Workbook(path, readonly=True)) as book:
                book.start_calculation_worker()
                self.wait_for_result(Path(book._temp_store_dir)/"calc.sqlite", (sheet, 1, 1), 5)
            self.assertEqual(path.read_bytes(), before)

    def test_direct_write_during_evaluation_discards_batch(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp)/"direct.dhwb", create=True)) as book:
            sheet = book.sheet("Sheet1")
            edit_first(book, "=1+1")
            publish = CalculationWorker.publish
            attempted = []
            def edit_once(worker, state, batch, digests):
                if not attempted:
                    with closing(sqlite3.connect(book.path)) as direct, direct:
                        direct.execute("UPDATE cells SET source='=3+5' WHERE row=1 AND col=1")
                attempted.append(batch[0][1])
                return publish(worker, state, batch, digests)
            with patch.object(CalculationWorker, "publish", edit_once):
                book.start_calculation_worker()
                self.wait_for_result(book.path, (sheet, 1, 1), 8)
                self.assertEqual(attempted, [2, 8])
                with book.lock:
                    self.assertEqual(book.undo, [])
                    self.assertEqual(book.db.execute("SELECT count(*) FROM operations").fetchone()[0], 1)

    def test_legacy_private_results_follow_first_managed_upgrade(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"legacy.dhwb"
            make_downgraded_v8(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO cells(sheet_id,row,col,source) SELECT sheet_id,1,2,'=A1+1' FROM cells")
            with closing(Workbook(path)) as book:
                key = book.sheet("Sheet1"), 1, 2
                private = Path(book._temp_store_dir)
                book.start_calculation_worker()
                self.wait_for_result(private/"calc.sqlite", key, 43)
                with book.lock:
                    edit_first(book, "49")
                    self.assertEqual(book.store.roots(), [])
                self.wait_for_result(path, key, 50)
                self.assertFalse(private.exists())

    def test_invalid_external_cell_leaves_independent_results_available(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"invalid.dhwb"
            with closing(Workbook(path, create=True)) as book:
                sheet = book.sheet("Sheet1")
            with closing(sqlite3.connect(path)) as db, db:
                db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,?,?,'formula')",
                               [(sheet, 1, "invalid"), (sheet, 2, "=A1"), (sheet, 3, "=3+5")])
            with closing(Workbook(path)) as book:
                book.start_calculation_worker()
                self.wait_for_result(path, (sheet, 1, 3), 8)
                with self.assertRaises(EngineError) as failure:
                    book.read(sheet, dict(r1=1, r2=1, c1=2, c2=2))
                self.assertEqual(failure.exception.body["code"], "INVALID_INPUT")

    def test_required_hook_sees_transaction_and_rollback_keeps_stored_value(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp)/"hook.dhwb", create=True)) as book:
            sheet = book.sheet("Sheet1")
            book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(),
                             cells=[dict(row=1, col=1, source="2"), dict(row=1, col=2, source="=A1*2")]))
            book.start_calculation_worker()
            self.wait_for_result(book.path, (sheet, 1, 2), 4)
            handler = Path(temp)/"reject.py"
            handler.write_text("def on_change(ctx, changes):\n"
                               "    raise ValueError('saw ' + str(ctx.value('Sheet1', 1, 2)))\n")
            book.handler = str(handler)
            state = book.state()
            with self.assertRaises(EngineError) as failure:
                edit_first(book, "10")
            self.assertEqual(failure.exception.body["code"], "HOOK_FAILED")
            self.assertIn("saw 20", str(failure.exception))
            with book.lock:
                self.assertEqual(book.state(), state)
                self.assertEqual(book.store.result((sheet, 1, 2)), (True, 4))

    def test_unreferenced_sheet_skips_roots_but_cross_sheet_range_invalidates(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp)/"sheets.dhwb", create=True)) as book:
            def apply(action, **args):
                book.mutate(dict(action=action, operation_id=uuid.uuid4().hex, expected_state=book.state(), **args))
            apply("sheet_add", name="Report")
            edit_first(book, "2")
            apply("edit", sheet="Report", cells=[dict(row=1, col=1, source="=SUM(Sheet1!A1:A5)")])
            key = (book.sheet("Report"), 1, 1)
            book.start_calculation_worker()
            self.wait_for_result(book.path, key, 2)
            with book.lock:
                apply("edit", sheet="Report", cells=[dict(row=1, col=2, source="123")])
                self.assertEqual(book.store.roots(), [])
                edit_first(book, "9")
                cached = book.read("Report", dict(r1=1, r2=1, c1=1, c2=1, calculation="cached"))
                self.assertEqual(cached["cells"][0]["calculation"], "pending")
            self.wait_for_result(book.path, key, 9)

    def test_close_while_holding_workbook_lock_stops_worker(self):
        with tempfile.TemporaryDirectory() as temp:
            book = Workbook(Path(temp)/"close.dhwb", create=True)
            entered = threading.Event()
            calculate = CalculationWorker.calculate
            def started(worker):
                entered.set()
                calculate(worker)
            with book.lock, patch.object(CalculationWorker, "calculate", started):
                book.start_calculation_worker()
                self.assertTrue(entered.wait(2))
                worker = book.worker
                book.close()
            self.assertFalse(worker.thread.is_alive())


def crash_child(path, point):
    book = Workbook(Path(path))
    edit_first(book, "10")
    if point == "during":
        publish = CalculationWorker.publish
        def kill_after_publication(worker, state, batch, digests):
            if publish(worker, state, batch, digests):
                os._exit(74)
        with patch.object(CalculationWorker, "publish", kill_after_publication):
            book.start_calculation_worker()
            book.worker.thread.join(10)
        raise AssertionError("Worker did not reach the crash point")
    os._exit(73)  # Simulated process death after COMMIT, before any result publication.


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        crash_child(*sys.argv[2:])
    else:
        unittest.main()
