# SPDX-License-Identifier: GPL-3.0-only
"""Rows read from a view: paging, sorting, export, and the note that they are out of date."""

from contextlib import closing
import sqlite3
import time
import unittest
from unittest import mock

from datahorizon import live_sources, view_reads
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
        return self.jobs.access(job)["out_of_date"]

    def fails(self, code, call, *args, **options):
        with self.assertRaises(EngineError) as caught:
            call(*args, **options)
        self.assertEqual(caught.exception.body["code"], code, str(caught.exception))
        return str(caught.exception)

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
        self.assertEqual((page["out_of_date"], page["rows"][2]["values"]), ("Sales changed", ["c1", "West", 2]))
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

    def test_an_array_that_can_grow_into_the_source_counts(self):
        self.edit([["Code", "Qty"], ["c1", "1"], ["c2", ""]], 1, 3)
        self.edit([["1"], ["=SEQUENCE(1,A1)"]], 1, 1)
        self.source(reference="Sheet1!C1:D3")
        self.view("Lines", "SELECT Code, Qty FROM Sales")
        self.settled()
        lines = self.open("Lines")
        self.settled()
        self.edit([["2"]], 1, 1)  # Still outside the source, but nobody can tell from the edit.
        self.assertIsNotNone(self.old(lines))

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
