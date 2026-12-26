# SPDX-License-Identifier: GPL-3.0-only
"""Charts that read a view: what they show, and what an edit of the view does to them."""

import time
import unittest
from unittest import mock

from datahorizon import charts, query_views, saved_views
from datahorizon.chart_resolve import suggest
from datahorizon.engine import EngineError
from datahorizon.interchange import xlsx_export
from datahorizon.ods import ods_export
from test_format_v9 import mutate
from test_saved_views import ViewCase


class ChartCase(ViewCase):
    def setUp(self):
        super().setUp()
        self.edit([["Code", "Region", "Qty"], ["c1", "West", "2"], ["c2", "East", "10"], ["c3", "West", "3"]])
        self.source(reference="Sheet1!A1:C4")
        self.view("Sums", "SELECT Region, sum(Qty) AS Total FROM Sales GROUP BY Region ORDER BY 1")

    def chart(self, view="Sums", values="Total", categories="Region", name="Totals", sheet="Sheet1"):
        def source(column):
            return dict(source=dict(kind="view", view=view, column=column))
        return mutate(self.book, action="chart_create", sheet=sheet, name=name, spec=dict(
            spec_version=1, type="column", categories=source(categories), series=[dict(name=dict(text=values), values=source(values))]))["chart_id"]

    def stored_chart(self, chart):
        with self.book.lock:
            sheet, payload = charts.find(self.book, chart)
            return charts.describe(self.book.db, sheet, chart, payload)

    def columns(self, chart):
        spec = self.stored_chart(chart)["spec"]
        return [(source["column"], source["broken"]) for source in charts._sources(spec)]

    def resolve(self, chart):
        jobs = self.book.chart_jobs()
        job = f"c{time.monotonic_ns()}"
        jobs.start(dict(job_id=job, chart_id=chart, kind="resolve", expected_state=self.book.state()))
        deadline = time.monotonic() + 40
        while (status := jobs.access(job))["status"] == "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        jobs.access(job, "release")
        if status["status"] != "completed":
            raise EngineError(status["error"]["code"], status["error"]["message"])
        found = status["result"]["resolved"]
        return found["categories"], found["series"][0]["values"]

    def fails(self, code, call, *args, **options):
        with self.assertRaises(EngineError) as caught:
            call(*args, **options)
        self.assertEqual(caught.exception.body["code"], code, str(caught.exception))
        return str(caught.exception)


class ViewChartTests(ChartCase):
    def test_a_chart_shows_the_present_rows_of_a_view(self):
        chart = self.chart(categories="region")
        self.assertEqual(self.columns(chart), [("Region", False), ("Total", False)])
        self.assertEqual(self.resolve(chart), (["East", "West"], [10, 5]))
        self.edit([["20"]], 2, 3)
        self.edit([["=C2*2"]], 4, 3)
        self.assertEqual(self.resolve(chart), (["East", "West"], [10, 60]))
        self.reopen()
        self.assertEqual(self.resolve(chart), (["East", "West"], [10, 60]))

    def test_a_chart_needs_a_view_and_a_column_that_exist(self):
        self.fails("VIEW_NOT_FOUND", self.chart, view="Nothing")
        self.fails("COLUMN_NOT_FOUND", self.chart, values="Price")
        self.fails("INVALID_SPEC", mutate, self.book, action="chart_create", spec=dict(spec_version=1, type="column", series=[
            dict(name=dict(source=dict(kind="view", view="Sums", column="Region")), values=dict(source=dict(kind="view", view="Sums", column="Total")))]))

    def test_a_new_name_of_the_view_or_of_what_it_reads_changes_nothing(self):
        chart = self.chart()
        mutate(self.book, action="view_save", view="Sums", name="Totals")
        self.edit([["Zone"]], 1, 2)
        self.assertEqual(self.stored_chart(chart)["spec"]["categories"]["source"]["view"], "Totals")
        self.assertEqual(self.resolve(chart), (["East", "West"], [10, 5]))

    def test_a_chart_follows_a_column_that_only_got_another_name(self):
        chart = self.chart()
        result = mutate(self.book, action="view_save", view="Sums", sql="SELECT Region AS Zone, sum(Qty) AS Amount FROM Sales GROUP BY Region ORDER BY 1")
        self.assertNotIn("broken_charts", result)
        self.assertEqual(self.columns(chart), [("Zone", False), ("Amount", False)])
        self.assertEqual(self.resolve(chart), (["East", "West"], [10, 5]))
        # The same names on other columns: the name decides, as for the columns of a sheet.
        self.view("Pair", "SELECT Qty AS a, 2*Qty AS b FROM Sales")
        pair = self.chart(view="Pair", categories="a", values="b", name="Pair")
        mutate(self.book, action="view_save", view="Pair", sql="SELECT Qty AS b, 2*Qty AS a FROM Sales")
        self.assertEqual(self.columns(pair), [("a", False), ("b", False)])

    def test_a_column_that_means_something_else_is_never_followed(self):
        chart = self.chart()
        preview = saved_views.preview(self.book, dict(expected_state=self.book.state(), view="Sums", sql="SELECT Region, count(*) AS Orders FROM Sales GROUP BY Region"))
        self.assertEqual(preview["charts"], [dict(id=chart, name="Totals", sheet="Sheet1", columns=["Total"])])
        result = mutate(self.book, action="view_save", view="Sums", sql="SELECT Region, count(*) AS Orders FROM Sales GROUP BY Region")
        self.assertEqual(result["broken_charts"], [chart])
        self.assertIn("1 chart lost what it shows: Totals", result["view_notice"])
        self.assertEqual(self.columns(chart), [("Region", False), ("Total", True)])
        self.assertIn("View Sums has no column named Total", self.fails("SOURCE_BROKEN", self.resolve, chart))
        mutate(self.book, action="view_save", view="Sums", sql="SELECT Region, sum(Qty) AS total FROM Sales GROUP BY Region ORDER BY 1")
        self.assertEqual(self.resolve(chart), (["East", "West"], [10, 5]))

    def test_the_same_columns_in_another_calculation_are_not_followed(self):
        chart = self.chart()
        result = mutate(self.book, action="view_save", view="Sums", sql="SELECT Region, max(Qty) AS Largest FROM Sales GROUP BY Region ORDER BY 1")
        self.assertEqual(result["broken_charts"], [chart])
        self.assertEqual(self.columns(chart), [("Region", False), ("Total", True)])

    def test_a_deleted_view_leaves_its_charts_with_a_reason(self):
        chart = self.chart()
        view, = self.book_views()
        self.assertEqual(view["charts"], [dict(id=chart, name="Totals", sheet="Sheet1")])
        result = mutate(self.book, action="view_delete", view="Sums")
        self.assertEqual(result["broken_charts"], [chart])
        self.assertIn("names a view that no longer exists", self.fails("SOURCE_BROKEN", self.resolve, chart))
        self.assertIsNone(self.stored_chart(chart)["spec"]["categories"]["source"]["view"])
        self.reopen()
        self.assertEqual(self.columns(chart), [("Region", True), ("Total", True)])

    def book_views(self):
        with self.book.lock:
            return saved_views.summaries(self.book)

    def test_a_fix_names_the_charts_that_lose_a_column_and_undo_brings_them_back(self):
        self.view("Lines", "SELECT Code, Region, Qty FROM Sales")
        chart = self.chart(view="Lines", values="Qty", name="By region")
        other = self.chart(view="Lines", values="Qty", categories="Code", name="By code")
        edit = dict(action="columns_delete", sheet="Sheet1", start=2)
        review = self.review(**edit)
        fixes = [dict(view="Lines", action="remove_column"), dict(view="Sums", action="edit", sql="SELECT sum(Qty) AS Total FROM Sales")]
        checked = saved_views.check_fixes(self.book, dict(digest=review["digest"], fixes=fixes))
        lines = next(item for item in checked["views"] if item["name"] == "Lines")
        self.assertEqual(lines["charts"], [dict(id=chart, name="By region", sheet="Sheet1", columns=["Region"])])
        result = mutate(self.book, **edit, view_review=dict(digest=review["digest"], fixes=fixes))
        self.assertEqual(result["broken_charts"], [chart])
        self.assertEqual(self.resolve(other), (["c1", "c2", "c3"], [2, 10, 3]))
        mutate(self.book, action="undo")
        self.assertEqual(self.resolve(chart), (["West", "East", "West"], [2, 10, 3]))

    def test_a_view_that_needs_attention_gives_the_chart_its_reason(self):
        chart = self.chart()
        self.direct("UPDATE cells SET source='Region' WHERE row=1 AND col=3", "UPDATE cells SET source='Qty' WHERE row=1 AND col=2")
        self.assertIn("View Sums needs attention", self.fails("VIEW_BROKEN", self.resolve, chart))

    def test_charts_move_with_a_converted_query(self):
        mutate(self.book, action="table_create", name="Orders", columns=[{"name": "Code"}, {"name": "Amount", "type": "integer"}])
        mutate(self.book, action="table_insert", table="Orders", rows=[{"Code": "a", "Amount": 4}])
        review = query_views.preview(self.book, dict(name="Mine", sql="SELECT Code, Amount FROM Orders", expected_state=self.book.state()))
        query = mutate(self.book, action="query_save", review_digest=review["review_digest"], **review["source_request"])["query"]["id"]

        def source(column):
            return dict(source=dict(kind="query", query=query, column=column))
        chart = mutate(self.book, action="chart_create", spec=dict(spec_version=1, type="column", categories=source("Code"), series=[
            dict(name=dict(text="Amount"), values=source("Amount"))]))["chart_id"]
        result = mutate(self.book, action="view_save", name="Amounts", query=query)
        self.assertEqual((result["query_converted"], result["charts_converted"]), (query, [chart]))
        self.assertNotIn("broken_charts", result)
        self.assertEqual(self.book.info()["queries"], [])
        self.assertEqual(self.resolve(chart), (["a"], [4]))

    def test_a_failed_save_leaves_the_charts_as_they_were(self):
        chart = self.chart()
        with mock.patch.object(saved_views, "sync", side_effect=EngineError("INJECTED", "x")):
            self.refuses("INJECTED", action="view_save", view="Sums", sql="SELECT Region AS Zone, sum(Qty) AS Total FROM Sales GROUP BY Region ORDER BY 1")
        self.assertEqual(self.columns(chart), [("Region", False), ("Total", False)])

    def test_a_chart_is_suggested_from_a_read_of_the_view(self):
        self.view("Mixed", "SELECT _row, Code, Qty, NULL AS Empty, 'x' AS Word FROM Sales")
        jobs = self.book.query_jobs()
        jobs.start(dict(job_id="read", view="Mixed"))
        while jobs.access("read")["status"] == "running":
            time.sleep(.01)
        spec = suggest(self.book, dict(job_id="read", type="line", expected_state=self.book.state()))["spec"]
        self.assertEqual([item["name"]["text"] for item in spec["series"]], ["Qty"])
        self.assertEqual(spec["categories"]["source"]["column"], "Code")
        chart = mutate(self.book, action="chart_create", spec=spec)["chart_id"]
        self.assertEqual(self.resolve(chart), (["c1", "c2", "c3"], [2, 10, 3]))
        self.fails("INVALID_ARGUMENT", suggest, self.book, dict(job_id="read", table="Orders"))
        self.fails("JOB_NOT_FOUND", suggest, self.book, dict(job_id="none", expected_state=self.book.state()))

    def test_an_export_names_the_charts_and_views_that_it_leaves_out(self):
        self.chart()
        for export, kind in ((xlsx_export, "xlsx"), (ods_export, "ods")):
            with self.subTest(kind):
                result = export(self.book.read_workbook(), dict(mode="formulas"))
                entry = next(entry for entry in result["report_entries"] if entry["category"] == "chart.skipped")
                self.assertEqual((entry["detail"], entry["samples"][0]["cell"]), ("view_source", "Totals"))
                self.assertIn("Views left out, because this file format cannot hold their SQL: Sums. To export the rows of a view", " ".join(result["report"]))


if __name__ == "__main__":
    unittest.main()
