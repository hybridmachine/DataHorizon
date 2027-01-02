# SPDX-License-Identifier: GPL-3.0-only
"""Live sources: sheet ranges that any SQLite reader can query, and when they may."""

from contextlib import closing
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from datahorizon import live_sources, names, table_schema
from datahorizon.engine import EngineError, Workbook
from datahorizon.relational import tables
from test_format_v9 import mutate

SERVICE = str(Path(__file__).resolve().parents[1] / "service")
SALES = [["CustomerId", "Item", "Qty", "Price", "Total"], ["101", "Bolts", "10", "2.5", "=C2*D2"],
         ["102", "Gears", "4", "30", "=C3*D3"], ["101", "Nuts", "50", "0.4", "=C4*D4"]]


class SourceCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "sources.dhwb"
        self.start(create=True)
        self.addCleanup(lambda: self.book.close())

    def start(self, **options):
        """Open the workbook as the service does, with background calculation."""
        self.book = Workbook(self.path, **options)
        self.book.start_calculation_worker()

    def edit(self, rows, row=1, col=1, sheet="Sheet1"):
        return mutate(self.book, action="edit", sheet=sheet, cells=[
            {"row": row + r, "col": col + c, "source": source, "kind": "auto"}
            for r, line in enumerate(rows) for c, source in enumerate(line)])

    def source(self, name="Sales", reference="Sheet1!A1:E4", **options):
        return mutate(self.book, action="source_save", name=name, reference=reference, **options)

    def outside(self, sql):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql).fetchall()

    def definition(self, name="Sales"):
        with self.book.lock:  # The calculation worker uses the same connection.
            return live_sources.find(self.book.db, name)

    def names(self):
        with self.book.lock:
            return names.names(self.book.db)

    def reason(self, name="Sales"):
        identity = self.definition(name)["id"]
        return self.outside(f"SELECT reason FROM dh_source_state WHERE source_id='{identity}'")[0][0]

    def settled(self, name="Sales"):
        """Wait until calculation has decided the source's state, then return it."""
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            reason = self.reason(name)
            if reason is None or "recalculating" not in reason:
                return reason
            time.sleep(.02)
        self.fail("The source state was not settled")

    def refuses(self, code, **request):
        with self.assertRaises(EngineError) as caught:
            mutate(self.book, **request)
        self.assertEqual(caught.exception.body["code"], code)

    def review(self, **request):
        """Submit an edit that must ask for fixes, and return its review."""
        with self.assertRaises(EngineError) as caught:
            mutate(self.book, **request)
        self.assertEqual(caught.exception.body["code"], "VIEW_REVIEW_REQUIRED", str(caught.exception))
        return caught.exception.body["review"]

    def answer(self, fixes, **request):
        """Submit an edit again with a fix for everything its review asks for."""
        return mutate(self.book, **request, view_review=dict(digest=self.review(**request)["digest"], fixes=fixes))

    def reopen(self):
        self.book.close()
        self.start()


class SourceTests(SourceCase):
    def test_an_outside_reader_sees_rows_columns_and_formula_results(self):
        self.edit(SALES)
        result = self.source()
        self.assertEqual([column["name"] for column in result["columns"]], SALES[0])
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT * FROM Sales"), [
            (2, 101, "Bolts", 10, 2.5, 25.0, 0), (3, 102, "Gears", 4, 30, 120.0, 0), (4, 101, "Nuts", 50, 0.4, 20.0, 0)])
        self.assertEqual(self.outside("SELECT CustomerId,sum(Total) FROM Sales GROUP BY CustomerId"), [(101, 45.0), (102, 120.0)])
        with self.assertRaisesRegex(sqlite3.Error, "view"):
            self.outside("UPDATE Sales SET Qty=1")

    def test_it_reopens_and_its_definition_is_checked(self):
        self.edit(SALES)
        self.source()
        self.settled()
        self.reopen()
        self.assertEqual([item["name"] for item in self.book.info()["sources"]], ["Sales"])
        self.assertIsNone(self.settled())
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP VIEW Sales")
            db.execute("CREATE VIEW Sales AS SELECT 1 AS Total")
        self.start()
        source, = self.book.info()["sources"]
        self.assertFalse(source["external_ready"])
        self.assertIn("another program changed or deleted its SQLite view", source["attention"])
        mutate(self.book, action="view_restore", source="Sales")
        self.assertIsNone(self.settled())
        self.assertIsNone(self.book.info()["sources"][0]["attention"])
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(165.0,)])
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE VIEW Other AS SELECT 1 AS Total")
        with self.assertRaises(EngineError) as caught:
            Workbook(self.path)
        self.assertEqual(caught.exception.body["code"], "SCHEMA_CHANGED")

    def test_a_partial_total_is_never_readable(self):
        self.edit(SALES)
        self.source()
        self.settled()
        seen = set()
        for quantity in range(20, 40):
            self.edit([[str(quantity)]], 2, 3)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    total = self.outside("SELECT sum(Total) FROM Sales")[0][0]
                except sqlite3.OperationalError as error:
                    self.assertIn("recalculating Sales", str(error))
                    seen.add("refused")
                    time.sleep(.002)  # Without a pause the reader keeps the file locked and delays the result.
                    continue
                self.assertEqual(total, quantity * 2.5 + 140)
                break
            else:
                self.fail("The source did not become ready")
        self.assertIn("refused", seen)

    def test_bulk_edits_and_undo_close_the_source_until_results_are_stored(self):
        self.edit(SALES)
        self.edit([["100"]], 9, 9)
        self.source()
        self.settled()
        total = "SELECT sum(Total) FROM Sales"
        steps = [
            (dict(action="edit", sheet="Sheet1", cells=[dict(row=2, col=3, source="20", kind="auto")]), 190.0),
            (dict(action="replace_all", sheet="Sheet1", r1=1, c1=1, r2=9, c2=9, needle="0.4", replacement="1"), 220.0),
            (dict(action="fill", sheet="Sheet1", r1=2, c1=3, r2=4, c2=3), 670.0),
            (dict(action="undo"), 220.0), (dict(action="undo"), 190.0), (dict(action="redo"), 220.0),
            (dict(action="rows_insert", sheet="Sheet1", start=3, count=2), 220.0),
            (dict(action="rows_delete", sheet="Sheet1", start=6, count=1), 170.0)]
        # Holding the worker's pass keeps the time between the commit and the new results open.
        for request, expected in steps:
            with self.subTest(request=request["action"]):
                with mock.patch.object(live_sources, "settle", return_value=False):
                    mutate(self.book, **request)
                    with self.assertRaisesRegex(sqlite3.OperationalError, "recalculating Sales"):
                        self.outside(total)
                self.book.worker.wake()
                self.assertIsNone(self.settled())
                self.assertEqual(self.outside(total), [(expected,)])

    def test_a_source_on_an_existing_name_keeps_formula_results(self):
        self.edit(SALES)
        mutate(self.book, action="name_save", name="Figures", reference="Sheet1!A1:E4")
        self.assertTrue(self.book.wait_for_calculation(timeout=30)["completed"])
        count = "SELECT count(*) FROM main.dh_calc_results"
        with mock.patch.object(live_sources, "settle", return_value=False):
            mutate(self.book, action="source_save", name="Sales", defined_name="Figures")
            self.assertEqual(self.outside(count), [(3,)])
        self.book.worker.wake()
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(165.0,)])
        self.edit([["20"]], 2, 3)
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(190.0,)])
        mutate(self.book, action="source_delete", source="Sales")
        self.assertEqual(self.outside(count), [(3,)])
        self.assertEqual(self.book.read("Sheet1", dict(r1=2, c1=5, r2=2, c2=5))["cells"][0]["value"], 50)

    def test_a_name_created_for_a_source_recalculates_formulas_that_use_it(self):
        self.edit([["A"], ["5"]])
        self.edit([["=SUM(Sales)"]], 1, 4)
        self.source(reference="Sheet1!A1:A2")
        self.assertTrue(self.book.wait_for_calculation(timeout=30)["completed"])
        self.assertEqual(self.book.read("Sheet1", dict(r1=1, c1=4, r2=1, c2=4))["cells"][0]["value"], 5)

    def test_a_crash_before_recalculation_leaves_the_source_closed(self):
        self.edit(SALES)
        self.source()
        self.assertIsNone(self.settled())
        self.book.close()
        # The process gets every path it needs, because the caller's PYTHONPATH may be relative or not set.
        code = ("import os,sys\nsys.path.insert(0,sys.argv[2])\nfrom datahorizon.engine import Workbook\n"
                "book=Workbook(sys.argv[1])\n"
                "book.mutate(dict(operation_id='crash',expected_state=book.state(),action='edit',sheet='Sheet1',"
                "cells=[dict(row=2,col=3,source='20',kind='auto')]))\nos._exit(7)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code, str(self.path), SERVICE]).returncode, 7)
        with self.assertRaisesRegex(sqlite3.OperationalError, "recalculating Sales"):
            self.outside("SELECT sum(Total) FROM Sales")
        self.start()
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(190.0,)])

    def test_structured_tables_can_be_rebuilt_beside_sources(self):
        self.edit(SALES)
        broken = self.source()["name_id"]
        self.source("Kept")
        mutate(self.book, action="name_delete", name_id=broken)
        mutate(self.book, action="table_create", name="Goals", columns=[dict(name="Item"), dict(name="Goal", type="number")])
        mutate(self.book, action="table_insert", table="Goals", rows=[dict(Item="Bolts", Goal=5)])
        with self.book.lock:
            table = next(item for item in tables(self.book.db) if item["name"] == "Goals")
        columns = [dict(column) for column in table["columns"]]
        columns[1]["name"] = "Target"
        change = dict(table="Goals", name="Targets", columns=columns)
        review = table_schema.preview(self.book, dict(change, expected_state=self.book.state()))
        mutate(self.book, action="table_schema", review_digest=review["review_digest"], **change)
        self.assertEqual(self.outside("SELECT Item,Target FROM Targets"), [("Bolts", 5.0)])
        self.assertIsNone(self.settled("Kept"))
        self.assertEqual(self.outside("SELECT count(*) FROM Kept"), [(3,)])
        self.reopen()

    def test_literal_sources_stay_ready_through_edits(self):
        self.edit([["Region", "Total"], ["East", "5"], ["West", "7"]])
        self.source(reference="Sheet1!A1:B3")
        self.assertIsNone(self.settled())
        self.edit([["8"]], 3, 2)
        self.assertIsNone(self.reason())
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(13,)])

    def test_an_array_spilling_in_from_outside_blocks_outside_reads(self):
        self.edit([["Total"], [""], ["10"]], 1, 2)
        self.source(reference="Sheet1!B1:B3")
        self.assertIsNone(self.settled())
        self.edit([["=SEQUENCE(1,2)"]], 2, 1)
        self.assertIn("Sales.Total includes cells filled by the formula in A2", self.settled())
        with self.assertRaisesRegex(sqlite3.Error, "only DataHorizon can show"):
            self.outside("SELECT sum(Total) FROM Sales")
        self.edit([["1"]], 2, 1)
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(10,)])

    def test_an_array_resized_from_another_sheet_blocks_outside_reads(self):
        mutate(self.book, action="sheet_add", name="Inputs")
        self.edit([["1"]], sheet="Inputs")
        self.edit([["=SEQUENCE(1,Inputs!A1)", "Total"], ["", "10"]])
        self.source(reference="Sheet1!B1:B2")
        self.edit([["=SEQUENCE(1,Inputs!A1)"]], 2, 1)
        self.assertIsNone(self.settled())
        self.edit([[""]], 2, 2)
        self.settled()
        self.edit([["2"]], sheet="Inputs")
        self.assertIsNotNone(self.settled())

    def test_results_that_are_not_stored_block_outside_reads(self):
        self.edit([["Year", "Qty"], ["=YEAR(NOW())", "4"]])
        self.source(reference="Sheet1!A1:B2")
        self.assertIn("Sales.Year uses the formula in A2", self.settled())
        mutate(self.book, action="source_save", source="Sales", exclude=["Year"])
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT * FROM Sales"), [(2, 4, 0)])

    def test_the_file_alone_refuses_a_formula_without_a_result(self):
        self.edit([["Qty"], ["4"], ["5"]])
        self.source(reference="Sheet1!A1:A3")
        self.settled()
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='=1+1' WHERE row=3")
        with self.assertRaisesRegex(sqlite3.Error, "without a stored result"):
            self.outside("SELECT sum(Qty) FROM Sales")
        self.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                self.assertEqual(self.outside("SELECT sum(Qty) FROM Sales"), [(6,)])
                return
            except sqlite3.Error:
                time.sleep(.02)
        self.fail("The externally added formula was not calculated")

    def test_errors_are_skipped_and_counted(self):
        self.edit([["Total"], ["10"], ["#N/A"], ["=1/0"], ["#hashtag"]])
        self.source(reference="Sheet1!A1:A5")
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT Total,_errors FROM Sales"), [(10, 0), (None, 1), (None, 1), ("#hashtag", 0)])

    def test_only_inputs_in_included_columns_make_a_row(self):
        self.edit([["A", "Skip", "C"], ["1", "", "2"], ["", "x", ""], ["", "", ""]])
        self.source(reference="Sheet1!A1:C5", exclude=["Skip"])
        mutate(self.book, action="edit", sheet="Sheet1", cells=[
            {"row": 4, "col": 1, "source": "", "kind": "auto", "style": {"bold": True}},
            {"row": 5, "col": 1, "source": "", "kind": "text"}])
        self.assertEqual(self.outside("SELECT _row,A,C FROM Sales"), [(2, 1, 2), (5, "", None)])
        self.edit([["y"], ["=1+1"]], 3, 2)
        self.assertEqual(self.outside("SELECT count(*) FROM Sales"), [(2,)])

    def test_columns_keep_their_identity_when_the_sheet_changes_shape(self):
        self.edit(SALES)
        before = {column["name"]: column["id"] for column in self.source()["columns"]}

        def columns():
            return {column["name"]: column["id"] for column in self.definition()["columns"]}
        mutate(self.book, action="columns_insert", sheet="Sheet1", start=3, count=1)
        self.assertEqual({name: columns()[name] for name in before}, before)
        self.edit([["Unit"]], 1, 3)
        mutate(self.book, action="columns_delete", sheet="Sheet1", start=2, count=1)
        self.assertEqual(list(columns()), ["CustomerId", "Unit", "Qty", "Price", "Total"])
        self.assertEqual(columns()["Total"], before["Total"])
        self.edit([["Count"]], 1, 3)
        self.assertEqual(columns()["Count"], before["Qty"])
        mutate(self.book, action="rows_insert", sheet="Sheet1", start=1, count=2)
        self.settled()
        self.assertEqual(self.outside("SELECT _row,Count FROM Sales"), [(4, 10), (5, 4), (6, 50)])
        mutate(self.book, action="sheet_rename", sheet="Sheet1", name="Orders")
        self.settled()
        self.assertEqual(self.outside("SELECT count(*) FROM Sales"), [(3,)])

    def test_moving_the_range_keeps_the_source(self):
        self.edit([["Region", "Total"], ["East", "5"]])
        before = self.source(reference="Sheet1!A1:B2")["columns"]
        mutate(self.book, action="move", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2, row=4, col=5,
               cut_state=self.book.state())
        self.assertEqual(self.outside("SELECT _row,Region,Total FROM Sales"), [(5, "East", 5)])
        self.assertEqual([column["id"] for column in self.definition()["columns"]],
                         [column["id"] for column in before])

    def test_undo_restores_a_renamed_header(self):
        self.edit([["Region", "Total"], ["East", "5"]])
        self.source(reference="Sheet1!A1:B2")
        self.edit([["Area"]])
        self.assertEqual(self.outside("SELECT Area FROM Sales"), [("East",)])
        mutate(self.book, action="undo")
        self.assertEqual(self.outside("SELECT Region FROM Sales"), [("East",)])

    def test_a_lost_range_needs_attention_and_can_be_replaced(self):
        self.edit([["Total"], ["5"]])
        name = self.source(reference="Sheet1!A1:A2")["name_id"]
        mutate(self.book, action="name_delete", name_id=name)
        self.assertIn("its defined name was deleted", self.reason())
        with self.assertRaisesRegex(sqlite3.Error, "needs attention"):
            self.outside("SELECT Total FROM Sales")
        self.reopen()
        mutate(self.book, action="source_save", source="Sales", reference="Sheet1!A1:A2")
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT Total FROM Sales"), [(5,)])
        mutate(self.book, action="source_delete", source="Sales")
        self.assertEqual(self.outside("SELECT count(*) FROM sqlite_schema WHERE type='view'"), [(0,)])
        self.reopen()

    def test_a_sheet_table_is_a_source(self):
        self.edit([["Region", "Total"], ["East", "5"], ["West", "7"], ["Sum", "12"]])
        mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Regions", r1=1, c1=1, r2=4, c2=2, totals_row=True)
        mutate(self.book, action="source_save", name="ByRegion", sheet_table="Regions")
        self.assertIsNone(self.settled("ByRegion"))
        self.assertEqual(self.outside("SELECT Region,Total FROM ByRegion"), [("East", 5), ("West", 7)])

    def test_a_column_named_true_shows_its_values(self):
        self.edit([["Code", "True", "false"], ["a", "yes!", "no!"]])
        self.source(reference="Sheet1!A1:C2")
        self.assertEqual(self.outside("SELECT True2,false2 FROM Sales"), [("yes!", "no!")])
        self.assertEqual(self.outside("SELECT * FROM Sales"), [(2, "a", "yes!", "no!", 0)])
        self.edit([["Code", "True", "False2"], ["a", "yes!", "new"]])
        self.assertEqual(self.outside("SELECT True2,False2 FROM Sales"), [("yes!", "new")])
        self.reopen()
        self.assertEqual(self.outside("SELECT True2 FROM Sales"), [("yes!",)])

    def test_names_are_checked_and_made_unique(self):
        self.edit([["_row", "Total", "total", "", 'Say "hi"'], ["1", "2", "3", "4", "5"]])
        self.source(reference="Sheet1!A1:E2")
        self.assertEqual(self.outside("SELECT _row,_row2,Total,total2,Column4,\"Say \"\"hi\"\"\" FROM Sales"), [(2, 1, 2, 3, 4, 5)])
        self.refuses("SOURCE_EXISTS", action="source_save", name="sales", reference="Sheet1!A1:B2")
        self.refuses("SOURCE_EXISTS", action="table_create", name="SALES", columns=[{"name": "A"}])
        self.refuses("INVALID_IDENTIFIER", action="source_save", name="My sales", reference="Sheet1!A1:B2")
        mutate(self.book, action="table_create", name="Stock", columns=[{"name": "A"}])
        self.refuses("SOURCE_EXISTS", action="source_save", name="Stock", reference="Sheet1!A1:B2")
        self.reopen()

    def test_width_and_label_limits(self):
        self.edit([[f"c{col}" for col in range(1, 256)], ["1"] * 255])
        self.refuses("SOURCE_LIMIT", action="source_save", name="Wide", reference="Sheet1!A1:IU2")
        self.source("Wide", "Sheet1!A1:IT2")
        self.assertEqual(len(self.outside("SELECT * FROM Wide")[0]), 256)
        result = mutate(self.book, action="columns_insert", sheet="Sheet1", start=3, count=1)
        self.assertIn("left out", " ".join(result["source_notices"]))
        self.assertEqual(len(self.outside("SELECT * FROM Wide")[0]), 256)
        long = dict(action="edit", sheet="Sheet1", cells=[dict(row=1, col=col, source="\u3042" * 90, kind="auto") for col in range(1, 251)])
        self.answer([dict(source=self.definition("Wide")["id"], action="leave_out")], **long)
        self.assertLessEqual(sum(len(row[1].encode()) for row in self.outside("PRAGMA table_info(Wide)")), 65536)
        self.reopen()

    def test_every_successful_outside_read_matches_the_grid(self):
        """Read from a second connection all the time while random edits change values, formulas and arrays."""
        self.random_edits(seconds=4, seed=18)

    def random_edits(self, seconds, seed):
        rnd, seen, truth, stop, broken = random.Random(seed), {}, {}, threading.Event(), []
        self.book.db.execute("PRAGMA synchronous=OFF")  # The test counts what happens in a time. A slow disk must not decide that.
        mutate(self.book, action="sheet_add", name="Inputs")
        self.edit([["1", "2", "3"]], sheet="Inputs")
        self.edit([["", "A", "B", "C"], *([["", "1", "2", "3"]] * 6)])
        self.source(reference="Sheet1!B1:D7")

        def read_outside():
            with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                while not stop.is_set():
                    try:
                        db.execute("BEGIN")
                        revision = db.execute("SELECT revision FROM dh_meta").fetchone()[0]
                        rows = db.execute("SELECT * FROM Sales").fetchall()
                        if seen.setdefault(revision, rows) != rows:
                            broken.append((revision, "two answers", seen[revision], rows))
                    except sqlite3.OperationalError as error:
                        if "Sales" not in str(error) and "locked" not in str(error):
                            broken.append(str(error))
                    finally:
                        if db.in_transaction:
                            db.execute("ROLLBACK")
                    # A reader that retries without any pause keeps the file locked and delays the results it wants.
                    time.sleep(.002)
        reader = threading.Thread(target=read_outside)
        reader.start()
        try:
            started = time.monotonic()
            for step in range(100_000):
                elapsed = time.monotonic() - started
                if elapsed > 60 or elapsed > seconds and len(truth.keys() & list(seen)) > 5:
                    break
                if step % 6 == 5:
                    # Arrays and volatile formulas keep the source closed to outside readers, so remove them regularly.
                    self.edit([["", str(step), "2", "=B2+C2"], *([["", "1", "=B3*2", "x"]] * 5)], 2, 1)
                target = rnd.choice(["Inputs", "Sheet1", "Sheet1", "Sheet1"])
                if target == "Inputs":
                    self.edit([[str(rnd.randint(0, 4))]], 1, rnd.randint(1, 3), "Inputs")
                else:
                    source = rnd.choice(["", str(rnd.randint(0, 99)), "word", "#N/A", "TRUE", "=B2+C3", "=SUM(B2:D3)", "=1/0",
                                         "=Inputs!A1*2", "=Inputs!C1+B4", "7.25", "=C4*2", "=SEQUENCE(1,Inputs!B1)", "=SEQUENCE(Inputs!A1,2)", "=NOW()", "=A2&A3"])
                    try:
                        self.edit([[source]], rnd.randint(2, 7), rnd.randint(1, 4))
                    except EngineError:
                        continue
                cells = {(cell["row"], cell["col"]): cell for cell in self.book.read("Sheet1", dict(r1=2, c1=2, r2=7, c2=4))["cells"]}
                with self.book.lock:
                    revision = self.book.db.execute("SELECT revision FROM dh_meta").fetchone()[0]
                truth[revision] = {key: (cell.get("value"), cell.get("calculation") == "error" or bool(cell.get("error")))
                                   for key, cell in cells.items()}
                time.sleep(rnd.choice([0, 0, .02, .1]))
        finally:
            stop.set()
            reader.join()
        self.assertEqual(broken[:3], [])
        compared = 0
        for revision, rows in seen.items():
            if revision not in truth:
                continue
            compared += 1
            shown = {(row[0], col): row[col - 1] for row in rows for col in (2, 3, 4)}
            for (row, col), (value, error) in truth[revision].items():
                got = shown.get((row, col))
                want = None if error else int(value) if isinstance(value, bool) else value
                self.assertTrue(got == want or (got in (None, "") and want in (None, "")), (revision, row, col, got, want))
            errors = {row[0]: row[4] for row in rows}
            self.assertEqual(sum(errors.values()), sum(error for _, error in truth[revision].values()), revision)
        self.assertGreater(compared, 5)
        return compared, len(truth)


if __name__ == "__main__":
    unittest.main()
