# SPDX-License-Identifier: GPL-3.0-only
"""Rows read from a view: paging, sorting, export, and the note that they are out of date."""

from contextlib import closing
from datetime import datetime
import sqlite3
import threading
import time
import unittest
from unittest import mock

from datahorizon import live_sources, relational_export, view_reads
from datahorizon.engine import EngineError
from datahorizon.query_jobs import QueryJobs
from datahorizon.relational_export import export_query
from test_format_v9 import mutate
from test_saved_views import ViewCase


class ReadCase(ViewCase):
    def setUp(self):
        super().setUp()
        self.jobs = QueryJobs(self.book)
        self.addCleanup(lambda: self.jobs.close())
        self.count = 0

    def start_read(self, view, **options):
        self.count += 1
        self.jobs.start(dict(job_id=f"v{self.count}", view=view, **options))
        return f"v{self.count}"

    def finish(self, job):
        deadline = time.monotonic() + 60
        while (status := self.jobs.access(job))["status"] == "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        if status["status"] != "completed":
            raise EngineError(status["error"]["code"], status["error"]["message"])
        return job

    def open(self, view, **options):
        return self.finish(self.start_read(view, **options))

    def rows(self, job, **options):
        return [tuple(row["values"]) for row in self.jobs.page(job, options)["rows"]]

    def old(self, job):
        """Return why the rows may be old, or None. The three states must always agree with it."""
        status = self.jobs.access(job)
        why = status["out_of_date"]
        self.assertEqual(status["freshness"], "current" if why is None else "checking" if why == view_reads.UNKNOWN else "out_of_date")
        return why

    def fails(self, code, call, *args, **options):
        with self.assertRaises(EngineError) as caught:
            call(*args, **options)
        self.assertEqual(caught.exception.body["code"], code, str(caught.exception))
        return str(caught.exception)

    def idle(self):
        """Wait until calculation has nothing left to do."""
        def finished():
            with self.book.lock:
                return self.book.worker.is_idle_for((self.book.state(), self.book.version))
        self.assertTrue(self.book.worker.wait_until(finished, time.monotonic() + 30))

    def open_idle(self, view):
        self.idle()
        return self.open(view)

    def ready(self):
        """Data without formulas, so that only an edit of its own cells can reach the views."""
        self.edit([["Code", "Region", "Qty"], ["c1", "West", "2"], ["c2", "East", "10"], ["c3", "West", "#N/A"]])
        self.source(reference="Sheet1!A1:C4")
        self.view("Lines", "SELECT Code, Region, Qty FROM Sales ORDER BY Code DESC")
        self.view("Sums", "SELECT Region, sum(Qty) AS Total FROM Lines GROUP BY Region")


class ReadTests(ReadCase):
    def test_rows_come_in_pages_in_the_order_of_the_view_or_of_a_column(self):
        self.ready()
        job = self.open("Lines")
        status = self.jobs.access(job)
        self.assertEqual((status["view"]["name"], status["view"]["sort"], status["out_of_date"]), ("Lines", [], None))
        self.assertEqual([column["name"] for column in status["result"]["columns"]], ["Code", "Region", "Qty"])
        self.assertEqual(self.rows(job), [("c3", "West", None), ("c2", "East", 10), ("c1", "West", 2)])
        self.assertEqual(self.rows(job, offset=1, limit=1, columns=["2"]), [(10,)])
        self.assertEqual([entry["count"] for entry in status["result"]["source_errors"]], [1])
        by_qty = self.open("lines", sort=[dict(column="qty", direction="desc")])
        self.assertEqual(self.rows(by_qty), [("c2", "East", 10), ("c1", "West", 2), ("c3", "West", None)])
        two = self.open("Lines", sort=[dict(column="Region", direction="asc"), dict(column="Code", direction="asc")])
        self.assertEqual([row[0] for row in self.rows(two)], ["c2", "c1", "c3"])

    def test_wrong_requests_are_refused(self):
        self.ready()
        self.fails("VIEW_NOT_FOUND", self.open, "Nothing")
        self.fails("COLUMN_NOT_FOUND", self.open, "Lines", sort=[dict(column="Price", direction="asc")])
        self.fails("COLUMN_NOT_FOUND", self.open, "Lines", sort=[dict(column="Qty", direction="asc"), dict(column="qty", direction="desc")])
        for sort in ("Qty", [dict(column="Qty")], [dict(column="Qty", direction="up")], [dict(column=1, direction="asc")]):
            self.fails("INVALID_ARGUMENT", self.open, "Lines", sort=sort)
        self.fails("INVALID_ARGUMENT", self.open, "Lines", sql="SELECT 1")
        self.fails("STALE_STATE", self.open, "Lines", expected_state="another")

    def test_an_edit_marks_only_the_views_that_it_can_reach(self):
        self.ready()
        mutate(self.book, action="table_create", name="Goals", columns=[{"name": "Region"}, {"name": "Goal", "type": "integer"}])
        self.view("Goaled", "SELECT Region, Goal FROM Goals")
        lines, sums, goals = (self.open(name) for name in ("Lines", "Sums", "Goaled"))

        def old():
            return [self.old(job) for job in (lines, sums, goals)]
        self.edit([["x"]], 20, 20)
        self.edit([["=A2"]], 1, 7)
        mutate(self.book, action="edit", cells=[dict(row=2, col=3, style=dict(bold=True))])
        mutate(self.book, action="sheet_add", name="Other")
        self.edit([["1"]], sheet="Other")
        self.view("New", "SELECT 1 AS n")
        self.assertEqual(old(), [None, None, None])
        mutate(self.book, action="table_insert", table="Goals", rows=[{"Region": "West", "Goal": 4}])
        self.assertEqual(old(), [None, None, "Goals changed"])
        self.edit([["3"]], 2, 3)
        self.assertEqual(old(), ["Sales changed", "Sales changed", "Goals changed"])
        # The rows that were read stay available, with the note.
        page = self.jobs.page(lines, {})
        self.assertEqual((page["freshness"], page["out_of_date"], page["rows"][2]["values"]), ("out_of_date", "Sales changed", ["c1", "West", 2]))
        self.assertEqual(self.rows(self.open("Lines"))[2], ("c1", "West", 3))
        mutate(self.book, action="undo")
        self.assertIsNotNone(self.old(lines))

    def test_a_new_definition_and_a_deleted_view_are_noticed(self):
        self.ready()
        lines, sums = self.open("Lines"), self.open("Sums")
        mutate(self.book, action="view_save", view="Lines", name="Details")
        self.assertIsNone(self.old(lines))
        self.assertIsNotNone(self.old(sums))  # Its SQL has the new name now.
        sums = self.open("Sums")
        mutate(self.book, action="view_save", view="Details", sql="SELECT Code, Region, Qty FROM Sales WHERE Qty > 2")
        self.assertEqual((self.old(lines), self.old(sums)), ("The view was changed", "Details changed"))
        mutate(self.book, action="view_delete", view="Sums")
        self.assertEqual(self.old(sums), "The view was deleted")

    def test_a_formula_result_counts_as_a_change_of_its_source(self):
        self.data()  # Total is =C2*5
        self.edit([["2"], ["7"]], 1, 9)
        self.view("Totals", "SELECT Code, Total FROM Sales")
        self.settled()
        totals = self.open("Totals")
        self.settled()
        self.edit([["8"]], 2, 9)  # No formula reads it.
        self.assertIsNone(self.old(totals))
        self.settled()
        self.edit([["=I1*5"]], 2, 4)
        self.assertIsNotNone(self.old(totals))
        self.settled()
        totals = self.open("Totals")
        self.assertEqual(self.rows(totals)[0], ("c1", 10))
        self.settled()
        self.edit([["3"]], 1, 9)  # Outside the source, but one of its formulas reads it.
        self.assertEqual(self.old(totals), "Sales changed")
        self.assertEqual(self.rows(self.open("Totals"))[0], ("c1", 15))

    def test_an_array_that_grows_into_the_source_counts(self):
        self.edit([["Code", "Qty"], ["c1", "1"], ["c2", ""]], 1, 3)
        self.edit([["1"], ["=SEQUENCE(1,A1)"]], 1, 1)
        self.source(reference="Sheet1!C1:D3")
        self.view("Lines", "SELECT Code, Qty FROM Sales")
        lines = self.open_idle("Lines")
        self.edit([["2"]], 1, 1)  # Still outside the source
        self.assertIn(self.old(lines), (None, view_reads.UNKNOWN))
        self.idle()
        self.assertIsNone(self.old(lines))
        self.edit([[""]], 2, 3)
        lines = self.open_idle("Lines")
        self.edit([["3"]], 1, 1)
        self.assertIsNotNone(self.old(lines))
        self.idle()
        self.assertEqual(self.old(lines), "Sales changed")
        self.assertEqual(self.rows(self.open("Lines"))[0], (3, 1))

    def grows(self, edit, *cells, reader="=Data!E5", calculate=None):
        """Check that rows with a formula that reads the place of an array get a note when the array fills it."""
        mutate(self.book, action="sheet_add", name="Data")
        for row, col, text in ((1, 1, "1"), *cells):
            self.edit([[text]], row, col, "Data")
        self.edit([["Code", "Value"], ["c1", reader]])
        self.source(reference="Sheet1!A1:B2")
        self.view("Lines", "SELECT Value FROM Sales")
        lines = self.open_idle("Lines")
        self.assertEqual(self.reason(), None)  # The result is in the file, so nothing but the array can change it.
        before = self.rows(lines)
        edit()
        self.assertIsNotNone(self.old(lines))
        early = self.open("Lines")  # A read waits until the arrays have their size.
        self.idle()
        self.assertEqual(self.old(lines), "Sales changed")
        self.assertIsNone(self.old(early))
        self.fails("STALE_RESULT", export_query, self.jobs, lines, "csv", {})
        self.assertNotEqual(self.rows(early), before)
        self.assertEqual(self.rows(self.open("Lines")), self.rows(early))
        return self.rows(early)[0][0]

    def size(self, text="9"):
        self.edit([[text]], 1, 1, "Data")

    def test_an_array_that_fills_a_cell_that_a_formula_reads_counts(self):
        self.assertEqual(self.grows(self.size, (1, 5, "=SEQUENCE(A1)")), 5)

    def test_an_array_that_fills_a_part_of_a_range_counts(self):
        self.assertEqual(self.grows(self.size, (1, 5, "=IF(A1>1,SEQUENCE(9),0)"), reader="=SUM(Data!E3:E30)"), 42)

    def test_an_array_behind_stored_results_counts(self):
        self.assertEqual(self.grows(self.size, (1, 2, "=A1"), (1, 5, "=SEQUENCE(B1)"), (1, 7, "=E5+1"), reader="=Data!G1*2"), 12)

    def test_an_array_whose_size_another_array_decides_counts(self):
        self.assertEqual(self.grows(self.size, (1, 5, "=SEQUENCE(A1)"), (1, 7, "=SEQUENCE(1+SUM(E2:E9))"), reader="=Data!G20"), 20)

    def test_an_array_that_grows_with_redo_counts(self):
        def again():
            self.size()
            mutate(self.book, action="undo")
            self.idle()
            lines = self.open("Lines")
            mutate(self.book, action="redo")
            self.assertIsNotNone(self.old(lines))
            self.idle()
            self.assertEqual(self.old(lines), "Sales changed")
        self.assertEqual(self.grows(again, (1, 5, "=SEQUENCE(A1)")), 5)

    def test_an_array_that_grows_without_an_edit_counts(self):
        def later():
            self.book._clock_source = self.book.session._clock_source = lambda: datetime(2026, 1, 1, 8, 30)
            self.book.recalculate()
        self.book._clock_source = self.book.session._clock_source = lambda: datetime(2026, 1, 1, 0, 30)
        self.assertEqual(self.grows(later, (1, 5, "=SEQUENCE(1+HOUR(NOW()))")), 5)

    def test_an_array_elsewhere_does_not_make_every_edit_count(self):
        mutate(self.book, action="sheet_add", name="Data")
        self.edit([["3", "=SEQUENCE(A1)"]], sheet="Data")
        self.edit([["1", "Code", "Value"], ["", "c1", "=A1*2"]])
        self.edit([["=SEQUENCE(4)"]], 1, 6)
        self.source(reference="Sheet1!B1:C2")
        self.view("Lines", "SELECT Value FROM Sales")
        lines = self.open_idle("Lines")
        for edit in ([["5"]], 1, 1, "Data"), ([["x"]], 20, 20), ([["x"]], 3, 6):
            self.edit(*edit)
            self.idle()
            self.assertIsNone(self.old(lines))
        self.book.recalculate()
        self.idle()
        self.assertIsNone(self.old(lines))

    def test_an_edit_that_does_not_list_its_cells_counts(self):
        mutate(self.book, action="sheet_add", name="Data")
        self.edit([["1"], ["2"], ["4"]], sheet="Data")
        self.edit([["Code", "Value", "Gone"], ["c1", "=SUM(Data!A1:A9)", '=IFERROR(New!A1+1,"none")']])
        self.source(reference="Sheet1!A1:C2")
        self.view("Lines", "SELECT Value, Gone FROM Sales")

        def delete_row():
            self.book.mutate(dict(action="rows_delete", sheet="Data", start=2, operation_id="large", expected_state=self.book.state(),
                                  confirm_large_structure=True), large_structure_progress=lambda _: None)

        def add_sheets():
            mutate(self.book, action="workbook_import", target="add_sheets", sheets=[dict(name="New", cells=[dict(row=1, col=1, source="4", kind="auto")])])
        for edit, expected in ((delete_row, (5, "none")), (add_sheets, (5, 5))):
            lines = self.open_idle("Lines")
            edit()
            self.assertEqual(self.old(lines), "Sales changed")
            self.assertEqual(self.rows(self.open("Lines")), [expected])

    def test_the_cells_of_a_source_in_an_edit_that_does_not_list_them_count(self):
        self.ready()
        lines = self.open("Lines")
        self.book.mutate(dict(action="rows_delete", sheet="Sheet1", start=2, operation_id="large", expected_state=self.book.state(),
                              confirm_large_structure=True), large_structure_progress=lambda _: None)
        self.assertEqual(self.old(lines), "Sales changed")
        self.assertEqual([row[0] for row in self.rows(self.open("Lines"))], ["c3", "c2"])

    def test_each_batch_of_a_job_counts(self):
        self.edit([["Code", "Value", "Third"], ["c1", "=SUM(H1:H30)", "=J3"]])
        self.edit([["=SEQUENCE(MAX(1,H30))"]], 1, 10)
        self.source(reference="Sheet1!A1:C2")
        self.view("Lines", "SELECT Value, Third FROM Sales")
        lines = self.open_idle("Lines")
        self.assertEqual(self.rows(lines), [(0, None)])
        jobs = self.book.operation_jobs()
        jobs.create(dict(job_id="batches", expected_state=self.book.state(), mode="batches", batch_size=10))
        jobs.append("batches", [dict(row=row, col=8, source="3") for row in range(1, 31)])
        plan, notes, original = jobs.seal("batches"), [], self.book.mutate

        def noted(*args, **options):
            receipt = original(*args, **options)
            with self.book.lock:
                notes.append(self.old(lines))
            return receipt
        with mock.patch.object(self.book, "mutate", noted):
            jobs.start("batches", dict(plan_digest=plan["plan_digest"], expected_state=self.book.state()))
            deadline = time.monotonic() + 60
            while jobs.view("batches")["status"] == "running":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
        self.assertEqual((jobs.view("batches")["status"], notes), ("completed", ["Sales changed"] * 3))
        self.assertEqual(self.rows(self.open("Lines")), [(90, 3)])

    def test_rows_that_are_hidden_count_for_the_formulas_that_skip_them(self):
        self.edit([["Code", "Value"], ["c1", "=SUBTOTAL(109,H1:H3)"]])
        self.edit([["1"], ["2"], ["4"]], 1, 8)
        self.source(reference="Sheet1!A1:B2")
        self.view("Lines", "SELECT Value FROM Sales")
        for hidden, expected in (([1], 5), ([], 7)):
            lines = self.open_idle("Lines")
            mutate(self.book, action="metadata_set", sheet="Sheet1", namespace="presentation", id="view", payload=dict(hidden_rows=hidden))
            self.assertEqual(self.old(lines), "Sales changed")
            self.assertEqual(self.rows(self.open("Lines")), [(expected,)])

    def test_a_result_that_is_not_stored_changes_with_every_edit_and_every_recalculation(self):
        self.edit([["Code", "When"], ["c1", "=RAND()"]])
        self.source(reference="Sheet1!A1:B2")
        self.view("Lines", "SELECT Code, \"When\" FROM Sales")
        self.settled()
        lines = self.open("Lines")
        self.assertIsNone(self.old(lines))
        self.book.recalculate()
        self.assertEqual(self.old(lines), "Sales changed")
        for edit in (dict(row=9, col=9, source="x", kind="auto"), dict(row=9, col=9, style=dict(bold=True))):
            self.settled()
            lines = self.open("Lines")
            mutate(self.book, action="edit", cells=[edit])
            self.assertNotEqual(self.rows(self.open("Lines")), self.rows(lines))
            self.assertEqual(self.old(lines), "Sales changed")

    def test_a_failed_commit_marks_nothing(self):
        self.ready()
        lines = self.open("Lines")
        with mock.patch.object(self.book, "history_entry", side_effect=EngineError("INJECTED", "x")):
            self.refuses("INJECTED", action="edit", cells=[dict(row=2, col=3, source="9", kind="auto")])
        self.assertIsNone(self.old(lines))
        self.assertEqual(self.rows(self.open("Lines"))[2], ("c1", "West", 2))

    def test_a_change_by_another_program_is_noticed(self):
        self.ready()
        lines = self.open("Lines")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='77' WHERE row=2 AND col=3")
        self.assertEqual(self.old(lines), "Another program changed the workbook")
        self.assertEqual(self.rows(self.open("Lines"))[2], ("c1", "West", 77))

    def test_an_edit_during_the_read_starts_it_again(self):
        self.ready()
        original, edits = QueryJobs._snapshot, []

        def interrupted(jobs, entry):
            if not edits:
                edits.append(self.edit([["5"]], 2, 3))
            return original(jobs, entry)
        with mock.patch.object(QueryJobs, "_snapshot", interrupted):
            job = self.open("Lines")
        self.assertEqual(self.rows(job)[2], ("c1", "West", 5))
        self.assertIsNone(self.old(job))

    def test_an_edit_after_the_copy_leaves_a_note(self):
        self.ready()
        original = QueryJobs._snapshot

        def then_edited(jobs, entry):
            found = original(jobs, entry)
            self.edit([["5"]], 2, 3)
            return found
        with mock.patch.object(QueryJobs, "_snapshot", then_edited):
            job = self.open("Lines")
        self.assertEqual(self.rows(job)[2], ("c1", "West", 2))
        self.assertEqual(self.old(job), "Sales changed")

    def test_a_view_that_needs_attention_says_why(self):
        self.ready()
        lines = self.open("Lines")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='Zone' WHERE row=1 AND col=2")
            db.execute("UPDATE cells SET source='Region' WHERE row=1 AND col=3")
        self.assertIsNotNone(self.old(lines))
        self.assertIn("View Lines needs attention", self.fails("VIEW_BROKEN", self.open, "Lines"))
        self.assertIn("View Sums cannot be read", self.fails("VIEW_BROKEN", self.open, "Sums"))

    def test_views_and_sql_do_not_take_each_others_results(self):
        self.ready()
        lines = self.open("Lines")
        self.jobs.start(dict(job_id="sql", sql="SELECT 1 AS n", expected_state=self.book.state()))
        self.finish("sql")
        sums = self.open("Sums")
        self.assertEqual(self.jobs.access("sql")["status"], "completed")
        self.assertEqual(len(self.rows(lines)) + len(self.rows(sums)), 5)

    def test_the_rows_looked_at_least_recently_make_room(self):
        self.ready()
        self.jobs.max_views = 2
        first, second = self.open("Lines"), self.open("Sums")
        self.jobs.access(first)
        # The clock of Windows can stand still for 16 ms. The order of the looks counts, not their times.
        self.jobs.entries[first]["finished"] = self.jobs.entries[second]["finished"]
        third = self.open("Lines")
        self.assertEqual(len(self.rows(first)) + len(self.rows(third)), 6)
        self.fails("JOB_NOT_FOUND", self.jobs.access, second)

    def test_rows_stay_as_long_as_someone_looks_at_them(self):
        self.ready()
        job = self.open("Lines")
        with self.jobs.lock:
            self.jobs.entries[job]["finished"] -= self.jobs.retention - 1
        self.jobs.access(job)
        with self.jobs.lock:
            self.assertGreater(self.jobs.entries[job]["finished"], time.monotonic() - 10)
            self.jobs.entries[job]["finished"] -= self.jobs.retention
        self.fails("JOB_NOT_FOUND", self.jobs.access, job)

    def test_an_export_is_complete_and_never_out_of_date(self):
        self.edit([["Code", "Qty"], *([f"c{n}", str(n)] for n in range(1, 401)), ["bad", "#N/A"]])
        self.source(reference="Sheet1!A1:B402")
        self.view("Lines", "SELECT Code, Qty FROM Sales")
        job = self.open("Lines", sort=[dict(column="Qty", direction="desc")])
        self.edit([["x"]], 9, 9)
        result = export_query(self.jobs, job, "csv", {})
        lines = result["csv"].splitlines()
        self.assertEqual((len(lines), lines[0], lines[1]), (402, "Code,Qty", "c400,400"))
        self.assertEqual(result["state"], self.book.state())
        report = " ".join(result["report"])
        self.assertIn("Cells with errors were read as empty: 1 in Sales", report)
        self.assertIn("The definition of the view Lines is not in this file", report)
        for format in ("xlsx", "ods"):
            exported = export_query(self.jobs, job, format, {})
            self.assertEqual(exported["records"], 401)
            self.assertIn("The definition of the view Lines", " ".join(exported["report"]))
        self.edit([["7"]], 2, 2)
        self.assertIn("Sales changed", self.fails("STALE_RESULT", export_query, self.jobs, job, "csv", {}))

    def test_while_arrays_are_calculated_the_rows_are_being_checked(self):
        self.edit([["Code", "Qty"], ["c1", "=1+1"]])
        self.source(reference="Sheet1!A1:B2")
        self.view("Lines", "SELECT Code, Qty FROM Sales")
        lines = self.open_idle("Lines")
        self.assertEqual((self.jobs.access(lines)["freshness"], self.old(lines)), ("current", None))
        with mock.patch.object(self.book, "arrays_calculated", return_value=False) as arrays, mock.patch.object(relational_export, "CHECKING_SECONDS", .2):
            status, page = self.jobs.access(lines), self.jobs.page(lines, {})
            self.assertEqual([(found["freshness"], found["out_of_date"]) for found in (status, page)], [("checking", view_reads.UNKNOWN)] * 2)
            started = time.monotonic()
            message = self.fails("CALCULATION_PENDING", export_query, self.jobs, lines, "csv", {})
            self.assertIn("still checking", message)
            self.assertNotIn("out of date", message)
            self.assertGreaterEqual(time.monotonic() - started, .2)
            # What is known to have changed is out of date, whatever the arrays do.
            changed = self.open("Lines")
            self.edit([["c2"]], 2, 1)
            self.assertEqual((self.jobs.access(changed)["freshness"], self.old(changed)), ("out_of_date", "Sales changed"))
            self.assertIn("out of date: Sales changed", self.fails("STALE_RESULT", export_query, self.jobs, changed, "csv", {}))
            # An export waits for an answer that comes in time.
            current = self.open("Lines")
            relational_export.CHECKING_SECONDS = 20
            timer = threading.Timer(.2, lambda: setattr(arrays, "return_value", True))
            timer.start()
            self.assertEqual(export_query(self.jobs, current, "csv", {})["csv"].splitlines()[1], "c2,2")
            self.assertEqual(self.jobs.access(current)["freshness"], "current")

    def test_marks_follow_one_source_and_not_all(self):
        self.ready()
        self.edit([["A"], ["1"]], 1, 8)
        self.source("Other", "Sheet1!H1:H2")
        with self.book.lock:
            before = dict(self.book.data_marks)
        self.edit([["2"]], 2, 8)
        with self.book.lock:
            sales, other = (live_sources.find(self.book.db, name)["id"] for name in ("Sales", "Other"))
            self.assertEqual(self.book.data_marks.get(sales), before.get(sales))
            self.assertNotEqual(self.book.data_marks.get(other), before.get(other))
            self.assertIsNone(view_reads.outdated(self.book, view_reads.read_state(self.book, self.stored("Lines")["id"])))


if __name__ == "__main__":
    unittest.main()
