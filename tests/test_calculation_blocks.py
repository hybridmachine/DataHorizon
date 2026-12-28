# SPDX-License-Identifier: GPL-3.0-only
"""The worker reads cells and stored results in blocks of rows, with the results and errors of single reads."""
from collections import Counter
from contextlib import closing
import gc
from pathlib import Path
import random
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid
import weakref

from datahorizon import calculation_results, calculation_worker
from datahorizon.calculation_blocks import BlockCache
from datahorizon.calculation_results import CollectingCalculator
from datahorizon.calculation_store import CalculationStore
from datahorizon.calculation_worker import CalculationWorker
from datahorizon.engine import Workbook, typed
from datahorizon.formula import Calculator, FormulaError, address
from datahorizon.formulas import evaluator


class Source:
    """Cells of one sheet that count how they are read."""

    def __init__(self, cells):
        self.cells, self.singles, self.loads, self.yielded = cells, 0, [], 0

    def load(self, sheet, col, first_row, last_row):
        self.loads.append((sheet, col, first_row, last_row))
        for row in range(first_row, last_row + 1):
            if (row, col) in self.cells:
                self.yielded += 1
                yield row, *self.cells[row, col]

    def read(self, cache, row, col, sheet="s"):
        def single():
            self.singles += 1
            return self.cells.get((row, col), (None,))[0]
        return cache.get(sheet, row, col, single)


class BlockCacheTests(unittest.TestCase):
    def test_second_read_loads_block(self):
        source = Source({(row, col): (f"v{row}.{col}", 10) for row in range(1, 100) for col in (1, 2) if row != 2})
        cache = BlockCache(source.load)
        self.assertEqual([source.read(cache, row, 1) for row in (3, 64, 1)], ["v3.1", "v64.1", "v1.1"])
        self.assertEqual((source.singles, source.loads), (1, [("s", 1, 1, 64)]))
        self.assertIsNone(source.read(cache, 2, 1))  # The block knows that this cell is empty.
        self.assertEqual((source.singles, len(source.loads)), (1, 1))
        # Other rows, another column and another sheet are other blocks.
        self.assertEqual([source.read(cache, row, 1) for row in (65, 66)], ["v65.1", "v66.1"])
        self.assertEqual((source.singles, source.loads[1:]), (2, [("s", 1, 65, 128)]))
        self.assertEqual([source.read(cache, row, 2) for row in (1, 3)], ["v1.2", "v3.2"])
        self.assertEqual((source.singles, source.loads[2:]), (3, [("s", 2, 1, 64)]))
        self.assertEqual([source.read(cache, row, 1, "t") for row in (1, 3)], ["v1.1", "v3.1"])
        self.assertEqual((source.singles, source.loads[3:]), (4, [("t", 1, 1, 64)]))

    def test_large_block_uses_single_reads(self):
        text = {(row, 1): (chr(64 + row) * 32768, 32768) for row in range(1, 65)}  # 2 MiB
        source = Source(text)
        cache = BlockCache(source.load)
        for key, (value, _) in text.items():
            self.assertEqual(source.read(cache, *key), value)
        self.assertEqual((source.singles, len(source.loads), source.yielded), (64, 1, 5))  # The fifth passes 128 KiB.
        fits = Source({(row, 1): (row, 2048) for row in range(1, 65)})
        cache = BlockCache(fits.load)
        self.assertEqual([fits.read(cache, row, 1) for row in range(1, 65)], list(range(1, 65)))
        self.assertEqual((fits.singles, len(fits.loads)), (1, 1))

    def test_limits_allow_32_mib(self):
        cache = BlockCache(None)
        self.assertLessEqual(cache._max_bytes * cache._max_blocks, 32 * 1024 * 1024)

    def test_block_used_longest_ago_is_dropped_and_not_loaded_again(self):
        source = Source({(row, 1): (row, 1) for row in range(1, 64 * 4)})
        cache = BlockCache(source.load, max_blocks=2)
        for row in (1, 2, 65, 66, 3, 129, 130):  # Block 0 is used after block 1, so block 2 takes the place of block 1.
            self.assertEqual(source.read(cache, row, 1), row)
        self.assertEqual((source.singles, len(source.loads)), (3, 3))
        self.assertEqual([source.read(cache, row, 1) for row in (4, 131)], [4, 131])
        self.assertEqual((source.singles, len(source.loads)), (3, 3))
        # A formula that goes around more blocks than the cache holds must not load whole blocks for each of its reads.
        self.assertEqual([source.read(cache, row, 1) for row in (67, 68, 69)], [67, 68, 69])
        self.assertEqual((source.singles, len(source.loads)), (6, 3))

    def test_blocks_read_once_are_not_remembered_without_a_bound(self):
        source = Source({})
        cache = BlockCache(source.load)
        with patch.object(BlockCache, "MAX_KNOWN", 100):
            for block in range(1000):
                self.assertIsNone(source.read(cache, block * 64 + 1, 1))
                self.assertLessEqual(len(cache._loadable), 100)
        self.assertEqual((source.singles, source.loads), (1000, []))


class WorkerBlockTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "blocks.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.sheet = self.book.sheet("Sheet1")

    def insert(self, cells):
        """Store (row, col, source, kind) or (row, col, source, kind, style) as another program would."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind,style) VALUES(?,?,?,?,?,?)",
                           ((self.sheet, *(cell if len(cell) == 5 else (*cell, "{}"))) for cell in cells))

    def chain(self, rows):
        self.insert([(row, 1, str(row), "number") for row in range(1, rows + 1)]
                    + [(row, 2, "=A1" if row == 1 else f"=B{row-1}+A{row}", "formula") for row in range(1, rows + 1)])
        self.book.refresh()

    def worker_pass(self):
        """Evaluate and store the sheet as the worker does, without its thread. Return all results of the pass."""
        cursor, results, continuation = (0, 0), {}, []
        while cursor is not None:
            cursor, batch, digests, session, *_ = calculation_worker.evaluate_page(
                self.path, None, self.sheet, cursor, lambda: None, continuation=continuation)
            if batch:
                self.assertTrue(self.book.flush_results(batch, prepared_digests=digests))
            results.update((item[0][1:], item[1]) for item in (*batch, *session))
        return results

    def full_evaluation(self, row, col, calc=None):
        try:
            return (calc or self.book.calculator(seconds=60, transactional=True)).cell(self.sheet, row, col)
        except FormulaError as error:
            return error

    def assert_same(self, actual, expected):
        if isinstance(expected, FormulaError):
            self.assertIsInstance(actual, FormulaError)
            self.assertEqual((actual.code, str(actual)), (expected.code, str(expected)))
        else:
            self.assertEqual((type(actual), actual), (type(expected), expected))

    def test_formula_is_parsed_once(self):
        self.chain(200)
        parsed = Counter()

        class Counting(evaluator.Parser):
            def __init__(self, source, *args, **kwargs):
                parsed[source] += 1
                super().__init__(source, *args, **kwargs)

        with patch.object(calculation_results, "Parser", Counting), patch.object(evaluator, "Parser", Counting):
            self.assertEqual(self.worker_pass()[200, 2], 200 * 201 // 2)
        self.assertEqual((len(parsed), set(parsed.values())), (200, {1}))

    def test_chain_uses_few_statements(self):
        self.chain(2000)
        statements = []
        start = calculation_worker._Reader.__init__

        def traced(reader, db, *args, **kwargs):
            db.set_trace_callback(statements.append)
            start(reader, db, *args, **kwargs)

        with patch.object(calculation_worker._Reader, "__init__", traced):
            self.assertEqual(self.worker_pass()[2000, 2], 2000 * 2001 // 2)
        self.assertTrue(statements)
        self.assertLess(len(statements), 1000)

    def count_loads(self):
        """Patch the worker so that the returned list receives the parameters of each block it loads."""
        loads, rows = [], calculation_worker.block_rows

        def counted(db, sql, parameters):
            loads.append(parameters)
            return rows(db, sql, parameters)
        patcher = patch.object(calculation_worker, "block_rows", counted)
        patcher.start()
        self.addCleanup(patcher.stop)
        return loads

    def test_scattered_reads_cost_no_more(self):
        rows = [number * 64 + 5 for number in range(100)]
        self.insert([(row, col, str(row * col), "number") for row in rows for col in (3, 4)]
                    + [(row, 1, f"=C{row}+D{row}", "formula") for row in rows])
        self.book.refresh()
        loads = self.count_loads()
        self.assertEqual(self.worker_pass(), {(row, 1): row * 7 for row in rows})
        self.assertEqual(loads, [])

    def test_batch_over_few_rows_loads_no_block(self):
        """A batch in a wide sheet reads each column in a few rows only, and a block would cost more than it saves."""
        loads = self.count_loads()
        for columns, used in ((60, False), (4, True)):
            with self.subTest(columns):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("DELETE FROM cells")
                self.insert([(row, 1, str(row), "number") for row in range(1, 65)]
                            + [(row, col, f"=A{row}+{address(row, col-1)}", "formula")
                               for row in range(1, 65) for col in range(2, columns + 1)])
                self.book.refresh()
                loads.clear()
                results = self.worker_pass()
                self.assertEqual(results, {(row, col): row * col for row in range(1, 65) for col in range(2, columns + 1)})
                self.assertEqual(bool(loads), used)

    def test_expect_counts_the_rows_of_the_next_batch(self):
        with closing(sqlite3.connect(self.path)) as db:
            reader = calculation_worker._Reader(db, None)
            for rows, columns, others, used in ((11, 1, 0, False), (12, 1, 0, True), (11, 5, 0, False), (12, 5, 0, True),
                                                (8, 16, 50, False)):  # The first 128 formulas are the batch.
                with self.subTest(rows=rows, columns=columns):
                    reader.expect([(self.sheet, row, col) for row in range(1, rows + 1) for col in range(1, columns + 1)]
                                  + [(self.sheet, row, 1) for row in range(100, 100 + others)])
                    self.assertEqual((reader._blocks.enabled, reader.store.blocks.enabled), (used, used))

    def blocks_used(self, keys, resolved, *, continued):
        """Whether evaluate_page reads in blocks when the session has the results of some formulas of the batch."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM cells")
        self.insert([(row, col, "=1", "formula") for _, row, col in keys])
        self.book.refresh()
        snapshot = calculation_worker._SessionSnapshot(dict.fromkeys(resolved, 1), dict.fromkeys(resolved, "volatile"), None)
        used, evaluate = [], calculation_worker._evaluate_keys

        def spied(db, reader, coords, *args, **kwargs):
            used.append((reader._blocks.enabled, reader.store.blocks.enabled))
            return evaluate(db, reader, coords, *args, **kwargs)

        with patch.object(calculation_worker, "_evaluate_keys", spied):
            _, batch, *_ = calculation_worker.evaluate_page(
                self.path, None, self.sheet, (0, 0), lambda: None, session_snapshot=snapshot,
                continuation=list(reversed(keys)) if continued else None)
        self.assertEqual({key for key, *_ in batch}, set(keys) - set(resolved))
        self.assertEqual(len(used), 1)
        return used[0]

    def check_resolved_formulas_do_not_count(self, *, continued):
        area = lambda first, last, columns: [(self.sheet, row, col) for row in range(first, last + 1)
                                             for col in range(1, columns + 1)]
        # Eleven of 40 rows are left, and twenty rows follow a whole batch in eight rows.
        self.assertEqual(self.blocks_used(area(1, 40, 1), area(1, 29, 1), continued=continued), (False, False))
        self.assertEqual(self.blocks_used(area(1, 8, 16) + area(9, 28, 1), area(1, 8, 16), continued=continued), (True, True))

    def test_resolved_formulas_of_a_page_do_not_count(self):
        self.check_resolved_formulas_do_not_count(continued=False)

    def test_resolved_formulas_of_a_continuation_do_not_count(self):
        self.check_resolved_formulas_do_not_count(continued=True)

    def test_blocks_may_be_switched_during_a_batch(self):
        self.insert([(row, 1, str(row), "number") for row in range(1, 65)])
        loads = self.count_loads()
        with closing(sqlite3.connect(self.path)) as db:
            reader = calculation_worker._Reader(db, None)
            keys = [(self.sheet, row, 2) for row in range(1, 65)]
            for row, expected in ((1, keys), (2, keys), (3, keys[:1]), (4, keys), (65, keys[:1]), (65, keys)):
                reader.expect(expected)
                item = reader.raw(self.sheet, row, 1)
                self.assertEqual(item and item["source"], str(row) if row < 65 else None)
        self.assertEqual(len(loads), 1)  # The block of the second read was used again after the switch.

    def test_no_statement_stays_open_during_evaluation(self):
        self.chain(200)
        evaluate = calculation_worker._Calculator.evaluate
        checked = []

        def closed(calc, tree, sheet):
            # In rollback-journal mode a statement that is still open keeps a commit of another connection waiting.
            if len(checked) < 80:
                with closing(sqlite3.connect(self.path, timeout=0, isolation_level=None)) as other:
                    other.execute("BEGIN EXCLUSIVE")
                    other.execute("ROLLBACK")
                checked.append(calc.current_cell)
            return evaluate(calc, tree, sheet)

        with patch.object(calculation_worker._Calculator, "evaluate", closed):
            self.assertEqual(self.worker_pass()[200, 2], 200 * 201 // 2)
        self.assertGreaterEqual(len(checked), 80)

    def test_batch_releases_its_blocks_without_the_garbage_collector(self):
        self.chain(200)
        start, readers, caches = calculation_worker._Reader.__init__, [], []
        loads = self.count_loads()

        def tracked(reader, *args, **kwargs):
            start(reader, *args, **kwargs)
            readers.append(weakref.ref(reader))
            caches.extend(map(weakref.ref, (reader._blocks, reader.store.blocks)))

        was_enabled = gc.isenabled()
        gc.disable()
        try:
            with patch.object(calculation_worker._Reader, "__init__", tracked):
                calculation_worker.evaluate_page(self.path, None, self.sheet, (0, 0), lambda: None)
            self.assertTrue(loads)
            if sys.implementation.name == "cpython":
                self.assertEqual([item() for item in (*readers, *caches)], [None] * 3)
        finally:
            if was_enabled:
                gc.enable()

    def test_error_in_held_results_does_not_keep_the_blocks(self):
        """The traceback of an error refers to the reader, and the worker's results can live until the next edit."""
        rows = 40
        self.insert([(row, 1, str(row), "number") for row in range(1, rows + 1)]
                    + [(row, 2, f"=IF(YEAR(TODAY())>A{row},1/0,1)", "formula") for row in range(1, rows + 1)])
        self.book.refresh()
        start, caches, loads = calculation_worker._Reader.__init__, [], self.count_loads()

        def tracked(reader, *args, **kwargs):
            start(reader, *args, **kwargs)
            caches.extend(map(weakref.ref, (reader._blocks, reader.store.blocks)))

        keys = [(self.sheet, row, 2) for row in range(1, rows + 1)]
        was_enabled = gc.isenabled()
        gc.disable()
        try:
            for evaluate, area in ((calculation_worker.evaluate_page, (self.sheet, (0, 0))),
                                   (calculation_worker.evaluate_rectangle, ((self.sheet, 1, 1, rows, 2),)),
                                   (calculation_worker.evaluate_clock_keys, (keys,))):
                with self.subTest(evaluate.__name__), patch.object(calculation_worker._Reader, "__init__", tracked):
                    caches.clear(), loads.clear()
                    results = evaluate(self.path, None, *area, lambda: None)
                    self.assertEqual([(key, value.code, kind) for key, value, _, kind in results[3]],
                                     [(key, "#DIV/0!", "clock") for key in keys])
                    self.assertTrue(loads)
                    self.assertEqual(len(caches), 2)
                    for cache in filter(None, (item() for item in caches)):
                        self.assertEqual((len(cache._blocks), len(cache._loadable), cache.enabled), (0, 0, False))
        finally:
            if was_enabled:
                gc.enable()

    def test_store_write_replaces_precedents(self):
        store, key, other = self.book.store, (self.sheet, 1, 2), (self.sheet, 2, 2)
        first, second = [(self.sheet, 1, 1, 1, 1), (self.sheet, 2, 1, 5, 1)], [(self.sheet, 3, 3, 3, 3)]
        for calls in ([[(key, 10, first), (other, 1, first)], [(key, 20, second)]],
                      [[(key, 10, first), (other, 1, first), (key, 20, second)]]):  # Also twice in one call.
            with self.subTest(calls=len(calls)):
                self.book.db.execute("BEGIN")
                for items in calls:
                    store.write(items)
                self.assertEqual(store.result(key), (True, 20))
                self.assertEqual(sorted(store.precedents()), sorted([(key, second[0]), *((other, area) for area in first)]))
                self.book.db.execute("ROLLBACK")

    def test_random_functions_still_vary(self):
        self.insert([(1, 1, "=RAND()", "formula"), (2, 1, "=RAND()", "formula")])
        self.book.refresh()
        results = self.worker_pass()
        self.assertNotEqual(results[1, 1], results[2, 1])
        cells = {1: "=RAND()", 2: "=RANDBETWEEN(1,1000000)"}
        for kind in (Calculator, CollectingCalculator):
            calc = kind(lambda sheet, row, col: typed(dict(source=cells[row], kind="formula", style={})),
                        lambda name: name, seconds=30, rng=random.Random(7))
            expected = random.Random(7)
            self.assertEqual([calc.cell("s", 1, 1), calc.cell("s", 2, 1)],
                             [expected.random(), expected.randint(1, 1000000)])

    def test_parsed_trees_do_not_collect_or_outlive_a_change(self):
        cells = {1: "=1+1", 2: "=FORMULATEXT(A1)&FORMULATEXT(A3)", 3: "=2+2"}
        calc = CollectingCalculator(lambda sheet, row, col: typed(dict(source=cells[row], kind="formula", style={})),
                                    lambda name: name, seconds=30)
        self.assertEqual(calc.cell("s", 2, 1), "=1+1=2+2")
        self.assertLessEqual(len(calc.trees), 1)  # FORMULATEXT reads a formula that nothing evaluates.
        cells[3] = "=3+3"
        self.assertEqual(calc.cell("s", 3, 1), 6)
        self.assertEqual(calc.trees, {})
        calc.read("s", 1, 1)
        cells[1] = "=1+"
        with self.assertRaises(FormulaError) as error:
            calc.cell("s", 1, 1)
        with self.assertRaises(FormulaError) as expected:
            evaluator.Parser("1+").parse()
        self.assertEqual((error.exception.code, str(error.exception)),
                         (expected.exception.code, str(expected.exception)))

    def test_edit_during_batch_discards_it(self):
        for writer in ("engine", "sqlite"):
            with self.subTest(writer), closing(Workbook(self.path.with_name(f"{writer}.dhwb"), create=True)) as book:
                sheet, last = book.sheet("Sheet1"), 40
                cells = [dict(row=1, col=1, source="1")] + [dict(row=row, col=2, source=f"=A1*{row}") for row in range(1, last + 1)]
                book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(), cells=cells))
                evaluated, resume, ended, batches, stored = *(threading.Event() for _ in range(3)), [], []
                publish, write = CalculationWorker.publish, book.store.write

                def paused(worker, state, batch, digests):
                    batches.append({key[1]: value for key, value, _ in batch})
                    evaluated.set()
                    if not resume.wait(30):
                        raise TimeoutError("Test did not release the worker")
                    try:
                        return publish(worker, state, batch, digests)
                    finally:
                        ended.set()

                def record(items):
                    stored.extend(value for key, value, _ in items if key == (sheet, last, 2))
                    write(items)

                with patch.object(CalculationWorker, "publish", paused), patch.object(book.store, "write", record):
                    book.start_calculation_worker()
                    try:
                        self.assertTrue(evaluated.wait(30))
                        if writer == "engine":
                            book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(),
                                             cells=[dict(row=1, col=1, source="5")]))
                        else:
                            with closing(sqlite3.connect(book.path)) as db, db:
                                db.execute("UPDATE cells SET source='5' WHERE row=1 AND col=1")
                    finally:
                        resume.set()
                    self.assertTrue(ended.wait(30))  # Waiting for results would interrupt the publication before its checks.
                    self.assertTrue(book.wait_for_calculation(timeout=30)["completed"])
                self.assertEqual(batches[0][last], last)  # The old input was read, then discarded with the batch.
                self.assertEqual(stored, [5 * last])
                with book.lock:
                    self.assertEqual([book.store.result((sheet, row, 2)) for row in (1, last)], [(True, 5), (True, 5 * last)])

    def test_edit_between_two_cached_reads_discards_the_batch(self):
        """The batch keeps the first value of A1 although the file has another before its last formulas read it."""
        for writer in ("engine", "sqlite"):
            with self.subTest(writer), closing(Workbook(self.path.with_name(f"{writer}.dhwb"), create=True)) as book:
                sheet, last = book.sheet("Sheet1"), 40
                cells = [dict(row=1, col=1, source="1")] + [dict(row=row, col=2, source=f"=A1*{row}") for row in range(1, last + 1)]
                book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(), cells=cells))
                evaluate, write, edited, stored = calculation_worker._Calculator.evaluate, book.store.write, [], []

                def edit(calc, tree, scope):
                    if calc.current_cell == (sheet, 20, 2) and not edited:
                        edited.append(True)
                        if writer == "engine":
                            book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(),
                                             cells=[dict(row=1, col=1, source="5")]))
                        else:
                            with closing(sqlite3.connect(book.path)) as db, db:
                                db.execute("UPDATE cells SET source='5' WHERE row=1 AND col=1")
                    return evaluate(calc, tree, scope)

                def record(items):
                    stored.extend(value for _, value, _ in items)
                    write(items)

                with patch.object(calculation_worker._Calculator, "evaluate", edit), patch.object(book.store, "write", record):
                    book.start_calculation_worker()
                    self.assertTrue(book.wait_for_calculation(timeout=30)["completed"])
                self.assertEqual((edited, stored), ([True], [5 * row for row in range(1, last + 1)]))

    def test_wide_sheet_matches_full_evaluation(self):
        def source(row, col, columns):
            if col % 5 == 0:
                return f"=SUM({chr(64 + col % 26 or 65)}{row}:C{row})+1", "formula"
            if col % 5 == 4:
                return f"=INDEX($A$1:$C$64,{row},{col % 3 + 1})+B{65 - row}", "formula"
            if col % 7 == 3 and row > 1:
                return f"=A{row-1}/(C{row}-{row})", "formula"
            return (f"text {row}.{col}", "text") if col % 11 == 6 else (str(row * col), "number")

        loads = self.count_loads()
        for columns in (100, 24, 12):  # 100 columns are too many for blocks, and 12 are few enough.
            with self.subTest(columns):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("DELETE FROM cells")
                cells = {(row, col): source(row, col, columns) for row in range(1, 65) for col in range(1, columns + 1)}
                self.insert([(*key, *value) for key, value in cells.items()])
                self.book.refresh()
                loads.clear()
                results = self.worker_pass()
                if columns != 24:
                    self.assertEqual(bool(loads), columns == 12)
                self.assertEqual(set(results), {key for key, (_, kind) in cells.items() if kind == "formula"})
                calc = self.book.calculator(seconds=60, transactional=True)
                for (row, col), value in results.items():
                    self.assert_same(value, self.full_evaluation(row, col, calc))

    def test_unread_bad_neighbors_change_nothing(self):
        """A block also loads cells that no formula reads. What is wrong with one of them must not show elsewhere."""
        good = [(row, 1, str(row), "number") for row in range(1, 11)] + [
            (row, 2, f"=A{row}*2", "formula") for row in range(1, 11)]
        bad = {"kind": (20, 1, "1", "nonsense"), "style": (20, 1, "1", "number", "{"),
               "size": (20, 1, "x" * 70_000, "text"), "blob": (20, 1, b"\xff\x00", "text"),
               "utf-8": (20, 1, "1", "number")}
        self.insert(good)
        for name, cell in bad.items():
            with self.subTest(name), closing(sqlite3.connect(self.path)) as db:
                self.insert([cell])
                if name == "utf-8":
                    with db:
                        db.execute("UPDATE cells SET source=CAST(x'ff' AS TEXT) WHERE row=20")
                reader = calculation_worker._Reader(db, None)
                for row in range(1, 11):
                    self.assertEqual(reader.raw(self.sheet, row, 1), dict(source=str(row), kind="number", style={}))
                    self.assertEqual(reader.raw(self.sheet, row, 2)["source"], f"=A{row}*2")
                self.assertIsNone(reader.raw(self.sheet, 11, 1))

                if name in ("kind", "style", "blob"):
                    self.assertIn((self.sheet, 1, 0), reader._blocks._blocks)

                def outcome(read):
                    try:
                        return typed(read(self.sheet, 20, 1))
                    except Exception as error:
                        return type(error), str(error)
                self.assertEqual(outcome(reader.raw), outcome(super(calculation_worker._Reader, reader).raw))
                with db:
                    db.execute("DELETE FROM cells WHERE row=20")

    def test_unread_bad_stored_result_changes_nothing(self):
        store = self.book.store
        store.write([((self.sheet, row, 1), row * 1.5, ()) for row in range(1, 11)]
                    + [((self.sheet, 11, 1), FormulaError("#DIV/0!", "Division by zero"), ())])
        self.book.db.execute("INSERT INTO dh_calc_results(sheet,row,col,kind,value) SELECT sheet,20,1,99,1 FROM dh_calc_results LIMIT 1")
        with closing(sqlite3.connect(self.path)) as db:
            cached = calculation_worker._Reader(db, None).store
            for row in (*range(1, 12), 12):
                found, value = cached.result((self.sheet, row, 1))
                self.assertEqual(found, row < 12)
                self.assert_same(value, store.result((self.sheet, row, 1))[1])
            self.assertIsNot(cached.result((self.sheet, 11, 1))[1], cached.result((self.sheet, 11, 1))[1])
            for reader in (cached, store):
                with self.assertRaisesRegex(ValueError, "Unknown stored result kind"):
                    reader.result((self.sheet, 20, 1))

    def test_values_from_blocks_count_against_the_input_budget_of_each_formula(self):
        rows, text = 5120, "x" * 1700  # 64 rows fit in a block, and all rows together exceed 8 MiB.
        parts = [f"=SUM({','.join(f'LEN(B{row})' for row in range(first, first + 160))})" for first in range(1, rows, 160)]
        self.insert([(row, 2, text, "text") for row in range(1, rows + 1)]
                    + [(row, 3, f"=LEN(B{row})", "formula") for row in range(1, rows + 1)]
                    + [(1, 1, "=" + "+".join(f"A{row}" for row in range(2, 34)), "formula")] + [(row, 1, part, "formula") for row, part in enumerate(parts, 2)])
        self.book.refresh()
        loads = []
        get = BlockCache.get

        def watched(cache, sheet, row, col, single):
            return get(cache, sheet, row, col, lambda: loads.append((row, col)) or single())

        with patch.object(BlockCache, "get", watched):
            results = self.worker_pass()
        singles = len([key for key in loads if key[1] == 2])
        self.assertTrue(0 < singles < rows // 4, singles)  # Nearly all texts came from blocks.
        self.assert_same(self.full_evaluation(1, 1), FormulaError("#LIMIT!", "Calculation input cache exceeds 8 MiB"))
        self.assertNotIn((1, 1), results)
        self.assertEqual({results[row, 1] for row in range(2, 34)}, {160 * len(text)})  # Each has a budget of its own.
        self.assertEqual({results[row, 3] for row in range(1, rows + 1)}, {len(text)})


if __name__ == "__main__":
    unittest.main()
