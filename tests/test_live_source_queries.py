# SPDX-License-Identifier: GPL-3.0-only
"""Managed SQL over live sources: complete values, waiting for calculation, and private internal tables."""

from contextlib import closing
import sqlite3
import threading
import time
import unittest
from unittest import mock

from datahorizon import calculation_index, calculation_session, engine, live_sources, query_sql, query_views
from datahorizon.engine import EngineError
from datahorizon.query_jobs import QueryJobs
from test_format_v9 import mutate
from test_live_sources import SALES, SourceCase


class SourceQueryTests(SourceCase):
    def setUp(self):
        super().setUp()
        self.jobs = QueryJobs(self.book)
        self.addCleanup(lambda: self.jobs.close())
        self.count = 0

    def query(self, sql, wait=60, **options):
        """Run SQL as the workbench does; return its rows, or raise its error."""
        self.count += 1
        job = f"q{self.count}"
        self.jobs.start(dict(job_id=job, sql=sql, expected_state=self.book.state(), **options))
        deadline = time.monotonic() + wait
        while (view := self.jobs.access(job))["status"] == "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        try:
            if view["status"] != "completed":
                raise EngineError(view["error"]["code"], view["error"]["message"])
            page = self.jobs.page(job, dict(expected_state=view["state"]))
            self.result = view.get("result")
            return [tuple(row["values"] if isinstance(row, dict) else row) for row in page["rows"]]
        finally:
            self.jobs.access(job, "release")

    def fails(self, code, sql):
        with self.assertRaises(EngineError) as caught:
            self.query(sql)
        self.assertEqual(caught.exception.body["code"], code, str(caught.exception))
        return str(caught.exception)

    def test_join_a_source_with_a_table_and_another_source(self):
        self.edit(SALES)
        self.source()
        self.edit([["Id", "Region"], ["101", "West"], ["102", "East"]], 10, 1)
        self.source("Customers", "Sheet1!A10:B12")
        mutate(self.book, action="table_create", name="Targets", columns=[{"name": "Region"}, {"name": "Goal", "type": "number"}])
        mutate(self.book, action="table_insert", table="Targets", rows=[{"Region": "West", "Goal": 40}, {"Region": "East", "Goal": 200}])
        rows = self.query("SELECT c.Region,sum(s.Total) AS Total,t.Goal FROM Sales s JOIN Customers c ON c.Id=s.CustomerId "
                          "JOIN Targets t ON t.Region=c.Region GROUP BY c.Region ORDER BY 1")
        self.assertEqual(rows, [("East", 120.0, 200.0), ("West", 45.0, 40.0)])

    def test_a_header_that_sql_would_read_as_a_text(self):
        self.edit([["Code", "True", "FALSE", "Qty"], ["a", "10", "x", "1"], ["b", "20", "y", "2"]])
        self.source(reference="Sheet1!A1:D3")
        self.source("Plain", "Sheet1!A1:A3")
        for sql in ('SELECT "True" FROM Sales', 'SELECT Code FROM Sales WHERE Qty=2 OR "True" > 10', 'SELECT x."Code", "true" AS a FROM (SELECT * FROM Sales) x',
                    'SELECT max("True") FROM Sales GROUP BY Code', 'SELECT :a, "True" FROM Sales'):
            with self.subTest(sql=sql), self.assertRaises(EngineError) as caught:
                self.query(sql, **(dict(parameters=[dict(name="a", type="integer")], values=dict(a=1)) if ":a" in sql else {}))
            self.assertEqual(caught.exception.body["code"], "INVALID_SQL")
            self.assertIn("Write True2 for the column, or 'True' for the text".lower(), str(caught.exception).lower())
        self.assertIn("Write FALSE2 for the column", self.fails("INVALID_SQL", 'SELECT "FALSE" FROM Sales'))
        mutate(self.book, action="table_create", name="Flags", columns=[{"name": "Code"}, {"name": "True", "type": "number"}])
        mutate(self.book, action="table_insert", table="Flags", rows=[{"Code": "a", "True": 5}])
        for sql, rows in (("SELECT True2, FALSE2 FROM Sales", [(10, "x"), (20, "y")]), ("SELECT TRUE, FALSE, 'True' FROM Sales LIMIT 1", [(1, 0, "True")]),
                          ('SELECT "True" FROM Flags', [(5,)]), ('SELECT "True" FROM Flags JOIN Sales USING (Code)', [(5,)]), ('SELECT Sales.True2, f."True" FROM Sales, Flags f', [(10, 5), (20, 5)]),
                          ('SELECT True2 AS "True" FROM Sales ORDER BY "True" DESC', [(20,), (10,)]), ('SELECT Code, (SELECT "True" FROM Flags) FROM Sales', [("a", 5), ("b", 5)]),
                          # Without such a header, SQL stays as it is.
                          ('SELECT "True" FROM Plain', [("True",), ("True",)])):
            with self.subTest(sql=sql):
                self.assertEqual(self.query(sql), rows)

    def test_a_query_right_after_an_edit_waits_for_the_new_total(self):
        self.edit(SALES)
        self.source()
        for quantity in range(20, 30):
            self.edit([[str(quantity)]], 2, 3)
            self.assertEqual(self.query("SELECT sum(Total) FROM Sales"), [(quantity * 2.5 + 140,)])

    def test_spilled_cells_and_unstored_results_are_included(self):
        self.edit([["Total"], [""], ["10"]], 1, 2)
        self.source(reference="Sheet1!B1:B3")
        self.edit([["=SEQUENCE(1,2)"]], 2, 1)
        self.assertEqual(self.query("SELECT sum(Total),count(*) FROM Sales"), [(12, 2)])
        self.assertIsNotNone(self.settled())
        self.edit([["=YEAR(NOW())*0+5"]], 3, 2)
        self.assertEqual(self.query("SELECT sum(Total) FROM Sales"), [(7,)])
        self.assertEqual(self.outside("SELECT count(*) FROM cells WHERE row=2 AND col=2 AND source='2'"), [(0,)])

    def test_every_spilled_type_reads_as_the_grid_shows_it(self):
        self.edit([["", "a", "b", "c", "d"]])
        self.source(reference="Sheet1!B1:E2")
        self.edit([['=HSTACK(0,TRUE,"x",DATE(2024,2,29),1/0)']], 2, 1)
        grid = {cell["col"]: cell for cell in self.book.read("Sheet1", dict(r1=2, c1=2, r2=2, c2=5))["cells"]}
        self.assertEqual((grid[2]["value"], grid[3]["value"]), (True, "x"))
        self.assertEqual(self.query("SELECT a,b,c,d,_errors FROM Sales"), [(1, "x", "2024-02-29", None, 1)])

    def test_internal_tables_stay_private(self):
        self.edit(SALES)
        self.source()
        self.fails("SQL_DENIED", "SELECT source FROM cells")
        for sql in ("SELECT * FROM Sales WHERE Qty IN (SELECT source FROM cells)", "SELECT (SELECT source FROM cells) FROM Sales",
                    "WITH Sales AS (SELECT source FROM cells) SELECT * FROM Sales",
                    "WITH \"SALES\"(a) AS MATERIALIZED (SELECT source FROM cells) SELECT a FROM Sales",
                    "WITH [Sales] AS (SELECT source FROM cells) SELECT * FROM Sales",
                    "SELECT * FROM (WITH 'sales' AS (SELECT source FROM cells) SELECT * FROM Sales)",
                    "WITH x AS (SELECT * FROM Sales),y AS (SELECT * FROM cells) SELECT 1 FROM x,y",
                    "SELECT * FROM (SELECT source FROM cells) AS Sales", "SELECT reason FROM dh_source_state",
                    "SELECT Sales.Qty FROM Sales JOIN dh_calc_results r ON 1", "SELECT sql FROM sqlite_schema,Sales"):
            with self.subTest(sql=sql):
                self.fails("SQL_DENIED", sql)
        self.assertEqual(self.query("SELECT count(*) FROM (SELECT Qty FROM Sales) AS cells"), [(3,)])

    def test_columns_used_are_reported(self):
        self.edit(SALES)
        columns = {column["name"]: column["id"] for column in self.source()["columns"]}
        self.query("SELECT Item FROM Sales WHERE Qty>5")
        used = self.result["dependencies"]
        self.query("SELECT count(*) FROM Sales")
        self.assertEqual([item["table"] for item in self.result["dependencies"]], [used[0]["table"]])
        self.assertEqual(used, [dict(table=self.definition()["id"], columns=sorted([columns["Item"], columns["Qty"]]))])

    def test_skipped_errors_are_counted_in_the_columns_used(self):
        self.edit([["Item", "Qty", "Total"], ["Bolts", "#N/A", "=1/0"], ["Gears", "4", "=B3*2"], ["Nuts", "2", "#REF!"]])
        self.source(reference="Sheet1!A1:C4")

        def skipped(sql):
            self.query(sql)
            return [(item["name"], item["count"]) for item in self.result["source_errors"]]
        self.assertEqual(self.query("SELECT sum(Total),sum(_errors) FROM Sales"), [(8, 3)])
        self.assertEqual(skipped("SELECT sum(Total) FROM Sales"), [("Sales", 2)])
        self.assertEqual(skipped("SELECT Item FROM Sales WHERE Qty>1"), [("Sales", 1)])
        self.assertEqual(skipped("SELECT Item FROM Sales"), [("Sales", 0)])
        self.assertEqual(skipped("SELECT 1"), [])

    def test_a_full_width_source_reads_with_select_star(self):
        self.edit([[f"c{col}" for col in range(1, 255)], ["1"] * 254])
        self.source("Wide", "Sheet1!A1:IT2")
        self.query("SELECT * FROM Wide")
        self.assertEqual(self.result["value_count"], 256)

    def test_select_star_works_at_the_column_and_name_limits(self):
        labels = [f"{col:03}" + "\u3042" * 84 for col in range(254)]  # 64,770 bytes; the view's SQL is longer than 64 KiB.
        self.edit([labels, ["1"] * 254])
        self.source("Wide", "Sheet1!A1:IT2")
        self.assertGreater(len(self.outside("SELECT sql FROM sqlite_schema WHERE name='Wide'")[0][0].encode()), 65536)
        self.query("SELECT * FROM Wide")
        self.assertEqual([column["name"] for column in self.result["columns"]], ["_row", *labels, "_errors"])
        self.reopen()
        self.jobs = QueryJobs(self.book)
        self.query("SELECT * FROM Wide")
        self.assertEqual(self.result["value_count"], 256)

    def test_a_source_that_cannot_be_calculated_in_time_fails(self):
        self.edit(SALES)
        self.source()
        with mock.patch.object(self.book, "_can_resolve_locked", return_value=False), mock.patch.object(live_sources, "CALCULATION_SECONDS", .2):
            self.assertIn("still being calculated", self.fails("CALCULATION_PENDING", "SELECT sum(Total) FROM Sales"))

    def test_a_source_of_any_size_waits_for_its_formulas(self):
        rows = [["N", "Twice"], *([str(row), f"=A{row}*2*Z$1"] for row in range(2, 6002))]
        for start in range(0, len(rows), 4000):  # One edit takes at most 10,000 cells.
            self.edit(rows[start:start + 4000], start + 1)
        self.edit([["1"]], 1, 26)
        self.source(reference="Sheet1!A1:B6001")
        # The test is about complete values, not speed: a busy computer can need more than the usual 30 seconds.
        with mock.patch.object(live_sources, "CALCULATION_SECONDS", 300):
            for factor in (3, 5):
                self.edit([[str(factor)]], 1, 26)
                self.assertEqual(self.query("SELECT sum(Twice),sum(N),count(*) FROM Sales", wait=400),
                                 [(factor * 36_018_000, 18_009_000, 6000)])

    def test_formulas_beyond_every_limit_fail_for_good(self):
        """The limits are lowered: 5 results in the file, 8 more in memory."""
        with mock.patch.object(engine, "STORED_FORMULA_LIMIT", 5), mock.patch.object(calculation_index, "STORED_FORMULA_LIMIT", 5), \
                mock.patch.object(calculation_session, "OVERFLOW_CACHE_LIMIT", 8), mock.patch.object(live_sources, "OVERFLOW_CACHE_LIMIT", 8):
            self.edit([["Total"], *([f"={row}+1"] for row in range(12))])
            self.source(reference="Sheet1!A1:A13")
            self.assertIn("at most 5 formulas", self.settled())
            self.assertEqual(self.query("SELECT sum(Total) FROM Sales"), [(78,)])
            self.edit([[f"={row}+1"] for row in range(20)], 2)
            self.source("Rest", "Sheet1!A1:A21")
            self.assertIn("needs more formula results than DataHorizon can keep", self.fails("QUERY_LIMIT", "SELECT sum(Total) FROM Rest"))
            self.settled("Rest")
            self.fails("QUERY_LIMIT", "SELECT sum(Total) FROM Rest")
            self.assertEqual(self.query("SELECT sum(Total) FROM Sales"), [(78,)])

    def test_a_read_only_workbook_uses_its_own_results(self):
        self.edit(SALES)
        self.source()
        self.settled()
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='100' WHERE row=2 AND col=3")
        self.start(readonly=True)
        self.jobs = QueryJobs(self.book)
        self.assertEqual(self.query("SELECT sum(Total) FROM Sales"), [(390,)])

    def test_a_broken_source_says_why_and_saving_is_refused(self):
        self.edit(SALES)
        name = self.source()["name_id"]
        with self.assertRaises(EngineError) as caught:
            mutate(self.book, action="query_save", name="Kept", sql="SELECT Qty FROM Sales", parameters=[], review_digest="x")
        self.assertEqual(caught.exception.body["code"], "SOURCE_NOT_SAVABLE")
        mutate(self.book, action="name_delete", name_id=name)
        self.assertIn("defined name was deleted", self.fails("SOURCE_BROKEN", "SELECT Qty FROM Sales"))


    def test_a_source_name_that_is_not_read_does_not_matter(self):
        """A text, an alias or a CTE may be spelled like a source, in new and in saved queries."""
        mutate(self.book, action="table_create", name="Orders", columns=[{"name": "Dept"}, {"name": "Id", "type": "number"}])
        mutate(self.book, action="table_insert", table="Orders", rows=[{"Dept": "Sales", "Id": 1}, {"Dept": "Stock", "Id": 2}])
        queries = {"Text": "SELECT Id FROM Orders WHERE Dept='Sales'", "Cte": "WITH Sales AS (SELECT Id FROM Orders WHERE Id=1) SELECT Id FROM Sales",
                   "Alias": "SELECT Sales.Id FROM Orders AS Sales WHERE Sales.Id<2", "Label": 'SELECT Id AS "Sales" FROM Orders WHERE Id=1',
                   "Comment": "SELECT Id FROM Orders WHERE Id=1 -- not Sales"}

        def save(name, sql, prefix=""):
            review = query_views.preview(self.book, dict(name=prefix + name, sql=sql, parameters=[], expected_state=self.book.state()))
            return mutate(self.book, action="query_save", review_digest=review["review_digest"], **review["source_request"])["query"]["id"]

        def run(identity):
            return self.jobs.run_once(identity, state=self.book.state(), cancel_event=threading.Event(), seconds=20, max_rows=10)["rows"]
        saved = {name: save(name, sql) for name, sql in queries.items()}
        self.edit(SALES)
        source = self.source()
        for broken in (False, True):
            if broken:
                mutate(self.book, action="name_delete", name_id=source["name_id"])
                self.fails("SOURCE_BROKEN", "SELECT Qty FROM Sales")
            for name, sql in queries.items():
                with self.subTest(name=name, broken=broken):
                    self.assertEqual(self.query(sql), [(1,)])
                    self.assertEqual(run(saved[name]), [[1]])
                    save(name, sql, f"Again {broken} ")
        for sql in ("SELECT Qty FROM Sales", "SELECT count(*) FROM Sales", "SELECT Id FROM Orders WHERE Id IN (SELECT Qty FROM Sales)"):
            with self.assertRaises(EngineError) as caught:
                save("Reads it", sql)
            self.assertEqual(caught.exception.body["code"], "SOURCE_NOT_SAVABLE", sql)

    def compiles(self, stop, job=True):
        """Compile a statement that takes SQLite very long. Call ``stop`` with the number of times it asked for permission.

        The compile must never hold the workbook. Return how often SQLite asked, and the error.
        """
        joined = ["c0 AS (SELECT Qty FROM Sales)", *(f"c{i} AS (SELECT a.Qty FROM c{i - 1} a JOIN c{i - 1} b)" for i in range(1, 7))]  # SQLite 3.54 refuses more than 1,000 cursors.
        sql = "WITH " + ",".join(joined) + " SELECT count(*) FROM c6"
        real, asked, locked = query_sql.authorize, [0], []

        def counted(db, registered, sources=(), check=None):
            if job:
                locked.append(self.book.lock._is_owned())
            seen = real(db, registered, sources, check)

            def step():
                asked[0] += 1
                stop(asked[0])
                check()
            return seen if check is None else real(db, registered, sources, step)
        with mock.patch.object(query_sql, "authorize", counted), mock.patch.object(query_views, "authorize", counted), \
                mock.patch("datahorizon.query_jobs.authorize", counted):
            if job:
                self.jobs.start(dict(job_id="slow", sql=sql, expected_state=self.book.state()))
                deadline = time.monotonic() + 60
                while (view := self.jobs.access("slow"))["status"] == "running":
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                self.jobs.access("slow", "release")
                self.assertEqual(set(locked), {False})
                return asked[0], view["error"]["code"]
            with self.assertRaises(EngineError) as caught:
                query_views.preview(self.book, dict(name="Slow", sql=sql, parameters=[], expected_state=self.book.state()))
            return asked[0], caught.exception.body["code"]

    def test_a_statement_that_compiles_slowly_can_be_cancelled_and_does_not_hold_the_workbook(self):
        self.edit(SALES)
        self.source()
        self.settled()

        def cancel(count, at):
            if count == at:
                self.jobs.entries["slow"]["cancel"].set()
        for sources, at in ((True, 60), (False, 60)):  # While it looks for the sources, and in the private copy.
            with self.subTest(sources=sources), \
                    mock.patch.object(live_sources, "used_sources", live_sources.used_sources if sources else lambda db, sql: lambda check: live_sources.sources(self.book.db)):
                asked, code = self.compiles(lambda count: cancel(count, at))
                self.assertEqual(code, "CANCELLED")
                self.assertLess(asked, at + 20)
        # Reviewing a saved query holds the workbook, so its time limit has to work.
        clock = time.monotonic
        with mock.patch.object(query_views.time, "monotonic", lambda: clock() + late[0]):
            late = [0]

            def expire(count):
                if count == 60:
                    late[0] = 3
            asked, code = self.compiles(expire, job=False)
        self.assertEqual(code, "TIMEOUT")
        self.assertLess(asked, 80)

    def test_a_query_after_a_new_name_waits_without_scanning_the_workbook(self):
        """After such an edit calculation looks for arrays in every formula. A query must not do that with the lock held."""
        self.edit(SALES)
        self.source()
        scanned = []
        real = engine.scan_spill_candidates

        def scan(db):
            scanned.append(self.book.lock._is_owned())
            return real(db)
        with mock.patch.object(engine, "scan_spill_candidates", scan):
            for number in range(5):
                mutate(self.book, action="name_save", name=f"N{number}x", reference="Sheet1!A1:B2")
                self.assertEqual(self.query("SELECT sum(Total) FROM Sales"), [(165,)])
        self.assertEqual(set(scanned), {False})

    def test_wrong_sql_that_names_a_source_gives_the_sql_error(self):
        self.edit(SALES)
        self.source()
        self.assertIn("no such column: Absent", self.fails("QUERY_FAILED", "SELECT Absent FROM Sales"))
        self.assertEqual(self.query("SELECT Qty FROM Sales WHERE Item=:item", parameters=[dict(name="item", type="text", nullable=False)],
                                    values=dict(item="Nuts")), [(50,)])


if __name__ == "__main__":
    unittest.main()
