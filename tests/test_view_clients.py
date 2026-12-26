# SPDX-License-Identifier: GPL-3.0-only
"""Saved views through the Python SDK, the command line and the documented REST requests."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

from datahorizon.client import APIError, LocalService
from datahorizon.service import openapi

try:
    from openapi_schema_validator import OAS30Validator
except ImportError:
    OAS30Validator = None

CLI = [sys.executable, "-m", "datahorizon.cli"]
SERVICE = str(Path(__file__).resolve().parents[1] / "service")
CELLS = [{"row": r, "col": c, "source": source, "kind": "auto"}
         for r, row in enumerate([["Region", "Total"], ["West", "10"], ["East", "4"], ["West", "5"]], 1) for c, source in enumerate(row, 1)]
SQL = "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region"


class ViewClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "views.dhwb"

    def cli(self, *arguments, code=0):
        done = subprocess.run([*CLI, str(self.path), *arguments], capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": SERVICE})
        self.assertEqual(done.returncode, code, done.stderr)
        return json.loads(done.stderr if code else done.stdout)

    def test_the_command_line_does_what_the_sdk_does(self):
        self.cli("create")
        with LocalService() as client, client.open(self.path) as book:
            book.apply("edit", "Sheet1", cells=CELLS)
        self.cli("sources", "save", "--name", "Sales", "--reference", "Sheet1!A1:B4")
        self.assertEqual(self.cli("views", "preview", "--name", "ByRegion", "--sql", "SELECT * FROM Sales")["columns"], ["_row", "Region", "Total", "_errors"])
        self.assertEqual(self.cli("views", "list")["views"], [])
        file = Path(self.temp.name) / "view.sql"
        file.write_text(SQL, encoding="utf-8")
        saved = self.cli("views", "save", "--name", "ByRegion", "--file", str(file))
        self.assertEqual(self.cli("views", "read", "byregion")["sql"], SQL)
        self.assertEqual(self.cli("views", "save", "ByRegion", "--name", "Regions")["view_id"], saved["view_id"])
        self.assertEqual(self.cli("views", "save", "--name", "Bad", "--sql", "SELECT iif(1,2,3) AS x", code=1)["code"], "VIEW_NOT_PORTABLE")
        self.assertEqual([view["name"] for view in self.cli("info")["views"]], ["Regions"])
        with LocalService() as client, client.open(self.path) as book:
            with self.assertRaises(APIError) as caught:
                book.apply("columns_delete", start=1)
            review = caught.exception.body["review"]
            fixes = [dict(view="Regions", action="edit", sql="SELECT sum(Total) AS Total FROM Sales")]
            checked = book.review_views(review["digest"], fixes)
            self.assertEqual((checked["complete"], checked["views"][0]["columns"]), (True, ["Total"]))
            book.apply("columns_delete", start=1, view_review=dict(digest=review["digest"], fixes=fixes))
            tables = book.tables()
            self.assertEqual([item["name"] for item in tables["used_by"][book.sources()[0]["id"]]], ["Regions"])
            self.assertEqual(tables["views"][0]["reads"][0]["kind"], "source")
        self.assertEqual(self.cli("views", "restore", "Regions", code=1)["code"], "VIEW_UNCHANGED")
        self.assertEqual(self.cli("views", "delete", "Regions")["outcome"], "committed")

    def test_the_rows_of_a_view(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=CELLS)
            book.save_source("Sales", "Sheet1!A1:B4")
            book.save_view("ByRegion", SQL)
            with book.open_view("ByRegion", sort=[dict(column="Total", direction="desc")]) as job:
                self.assertEqual([row["values"] for row in book.query(job["job_id"], "page")["rows"]], [["West", 15], ["East", 4]])
                book.apply("edit", "Sheet1", cells=[dict(row=9, col=9, source="x", kind="auto")])
                self.assertIsNone(book.query(job["job_id"])["out_of_date"])
                self.assertEqual(book.query(job["job_id"])["freshness"], "current")
                book.apply("edit", "Sheet1", cells=[dict(row=2, col=2, source="20", kind="auto")])
                self.assertEqual(book.query(job["job_id"])["out_of_date"], "Sales changed")
                self.assertEqual(book.query(job["job_id"], "page")["out_of_date"], "Sales changed")
                with self.assertRaises(APIError) as caught:
                    book.export_query(job["job_id"])
                self.assertEqual(caught.exception.body["code"], "STALE_RESULT")
            with self.assertRaises(APIError):
                book.query(job["job_id"])
            path = Path(self.temp.name) / "sdk.csv"
            book.publish_export(book.export_view("ByRegion", sort=[dict(column="Region", direction="asc")]), path)
            self.assertEqual(path.read_text(encoding="utf-8").splitlines(), ["Region,Total", "East,4", "West,25"])
            chart = book.create_chart(book.suggest_chart(view="ByRegion")["spec"])["chart_id"]
            self.assertEqual(book.resolve_chart(chart)["resolved"]["series"][0]["values"], [4, 25])
            self.assertEqual([item["id"] for item in book.views()[0]["charts"]], [chart])
            with self.assertRaises(APIError) as caught, book.open_view("Missing"):
                pass
            self.assertEqual(caught.exception.body["code"], "VIEW_NOT_FOUND")
        rows = self.cli("views", "rows", "ByRegion", "--sort", "Total:desc", "--sort", "Region")
        self.assertEqual(([row["values"] for row in rows["rows"]], rows["freshness"], rows["out_of_date"]), ([["West", 25], ["East", 4]], "current", None))
        for format in ("csv", "xlsx", "ods"):
            path = Path(self.temp.name) / f"cli.{format}"
            self.cli("views", "rows", "ByRegion", "--export", format, "--output", str(path))
            self.assertGreater(path.stat().st_size, 20)
        self.assertEqual(self.cli("views", "rows", "ByRegion", "--sort", "Price", code=1)["code"], "COLUMN_NOT_FOUND")
        self.assertEqual(self.cli("charts", "suggest", "--view", "ByRegion")["spec"]["series"][0]["values"]["source"]["column"], "Total")
        self.assertEqual(self.cli("charts", "suggest", "--view", "ByRegion", "--table", "x", code=1)["code"], "CLIENT_ERROR")

    def test_errors_and_capabilities(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            capabilities = client.request("/v1/capabilities")
            self.assertEqual((capabilities["saved_views"], capabilities["max_saved_views"]), (True, 64))
            self.assertLessEqual({"view_save", "view_delete", "view_restore"}, set(capabilities["operations"]))
            for code, call in (("VIEW_NOT_FOUND", lambda: book.view_definition("Missing")), ("VIEW_NOT_FOUND", lambda: book.delete_view("Missing")),
                               ("INVALID_SQL", lambda: book.preview_view("x", "SELECT")), ("SQL_DENIED", lambda: book.save_view("x", "SELECT * FROM cells")),
                               ("QUERY_NOT_FOUND", lambda: book.save_view("x", query="none")), ("INVALID_ARGUMENT", lambda: book.apply("view_restore")),
                               ("INVALID_ARGUMENT", lambda: book.apply("view_save", name="x", sql="SELECT 1 AS a", other=1))):
                with self.subTest(code=code), self.assertRaises(APIError) as caught:
                    call()
                self.assertEqual(caught.exception.body["code"], code)
            book.save_view("One", "SELECT 1 AS a")
        with LocalService() as client, client.open(self.path, readonly=True) as book:
            self.assertEqual(book.view_definition("One")["sql"], "SELECT 1 AS a")
            self.assertEqual(book.preview_view("Two", "SELECT a FROM One")["columns"], ["a"])

    def test_every_view_schema_is_complete(self):
        document = openapi()
        schemas = document["components"]["schemas"]
        for name in ("ViewSaveOperation", "ViewDeleteOperation", "ViewRestoreOperation"):
            self.assertIs(schemas[name]["additionalProperties"], False)
        self.assertIn("view_review", schemas["EditOperation"]["properties"])
        self.assertIn("ViewReview", json.dumps(schemas["Error"]["properties"]["review"]))
        for path in ("preview", "read", "review"):
            self.assertIn(f"/v1/workbooks/{{workbook}}/views/{path}", document["paths"])

    @unittest.skipIf(OAS30Validator is None, "Optional build-only OpenAPI validators unavailable")
    def test_documented_requests_and_responses_are_true(self):
        document = openapi()

        def check(name, value):
            OAS30Validator({**document["components"]["schemas"][name], "components": document["components"]}).validate(value)
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=CELLS)
            book.save_source("Sales", "Sheet1!A1:B4")
            preview = dict(document["components"]["schemas"]["ViewPreviewRequest"]["example"], expected_state=book.state)
            check("ViewPreviewRequest", preview)
            check("ViewPreview", client.request(book.base + "/views/preview", preview))
            request = dict(document["components"]["schemas"]["ViewSaveOperation"]["example"], operation_id=str(uuid.uuid4()), expected_state=book.state)
            check("ViewSaveOperation", request)
            receipt = client.request(book.base + "/operations", request)
            check("Receipt", receipt)
            book.refresh()
            check("WorkbookInfo", book.info)
            for view in book.views():
                check("SavedView", view)
            for example in document["components"]["schemas"]["QueryRunRequest"]["x-examples"].values():
                check("QueryRunRequest", example)
            for request_ in (dict(job_id="rows", view=request["name"], sort=[dict(column="Region", direction="asc")]), dict(job_id="sql", sql="SELECT 1 AS a", expected_state=book.state)):
                check("QueryRunRequest", request_)
                job = client.request(book.base + "/queries/jobs", request_)
                check("QueryJob", job)
                while job["status"] == "running":
                    job = book.query(job["job_id"])
                check("QueryJob", job)
                check("QueryPage", book.query(job["job_id"], "page"))
            suggestion = dict(expected_state=book.state, job_id="rows", type="column")
            check("ChartSuggestRequest", suggestion)
            check("ChartSuggestion", client.request(book.base + "/charts/suggest", suggestion))
            check("Receipt", client.request(book.base + "/operations", dict(action="chart_create", operation_id="chart", expected_state=book.state, spec=client.request(
                book.base + "/charts/suggest", suggestion)["spec"])))
            book.refresh()
            for chart in book.charts():
                check("Chart", chart)
            check("ViewDefinition", client.request(book.base + "/views/read", dict(view=request["name"], expected_state=book.state)))
            with self.assertRaises(APIError) as caught:
                book.apply("columns_delete", start=1)
            check("OperationConflict", caught.exception.body)
            review = caught.exception.body["review"]
            answer = dict(digest=review["digest"], fixes=[dict(view=review["views"][0]["view"], action="edit", sql="SELECT Total FROM Sales")])
            check("ViewReviewRequest", answer)
            check("ViewReview", client.request(book.base + "/views/review", answer))
            check("Receipt", book.apply("columns_delete", start=1, view_review=answer))


if __name__ == "__main__":
    unittest.main()
