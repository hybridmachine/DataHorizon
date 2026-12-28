# SPDX-License-Identifier: GPL-3.0-only
"""Saved views through the Python SDK, the command line and the documented REST requests."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import uuid

from datahorizon import client as sdk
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

    def cli(self, *arguments, code=0, given=None):
        done = subprocess.run([*CLI, str(self.path), *arguments], capture_output=True, text=True, input=given and json.dumps(given),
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

    def test_the_time_for_a_query_starts_after_the_copy_of_the_workbook(self):
        now = 0

        def sleep(seconds):
            nonlocal now
            now += seconds

        def query(job_id, action=None):
            return dict(job_id=job_id, status="running", phase=sdk.COPYING if now < .5 else "Executing read-only SQL")
        book = mock.Mock(query=query)
        # Its own clock: on a busy computer real waits last longer than asked.
        clock = mock.Mock(sleep=sleep, monotonic=lambda: now)
        with mock.patch.object(sdk, "time", clock), mock.patch.object(sdk, "QUERY_SECONDS", .2):
            for timeout, least, most in ((None, .6, .8), (.1, .1, .2)):
                now = 0
                with self.assertRaises(TimeoutError), sdk.WorkbookClient._finished(book, query("a"), timeout, "Nothing came"):
                    pass
                self.assertGreaterEqual(now, least)
                self.assertLess(now, most)

    def test_the_steps_of_the_wizard(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=CELLS + [dict(cell, col=cell["col"] + 9) for cell in CELLS])
            book.save_source("Sales", "Sheet1!A1:B4")
            book.save_source("Goals", "Sheet1!J1:K4")
            self.assertTrue(client.request("/v1/capabilities")["view_steps"])
            data = [dict(relation="Sales"), dict(relation="Goals")]
            suggestion = book.suggest_joins(data)[0]
            self.assertEqual((suggestion["keys"][0]["right"], suggestion["matched"]), (dict(of="Goals", column="Region"), 3))
            total = dict(total="sum", value=dict(of="Sales", column="Total"))
            found = book.view_steps(steps=dict(data=data, joins=[dict(keys=suggestion["keys"])], columns=[dict(value=total)]))
            self.assertEqual(found["sql"], 'SELECT sum(Sales.Total) AS "Sum of Total"\nFROM Sales\nJOIN Goals ON Sales.Region = Goals.Region')
            self.assertEqual(book.view_steps(found["sql"])["steps"], found["steps"])
            self.assertEqual(book.preview_rows(found["sql"]), dict(columns=["Sum of Total"], rows=[[34]], more=False, source_errors=book.preview_rows(found["sql"])["source_errors"]))
            self.assertIn("1 value of Region appears more than once in Goals", book.check_joins(found["steps"])[0]["warnings"][0]["message"])
            self.assertFalse(book.view_steps("SELECT 1 AS a")["fits"])
            wide = book.preview_rows("SELECT " + ",".join(f"{number} AS c{number}" for number in range(120)) + " FROM Sales, Goals, Sales, Goals")
            self.assertEqual((len(wide["rows"]), wide["rows"][80], wide["more"]), (81, list(range(120)), False))
            with self.assertRaises(APIError) as caught:
                book.view_steps(steps=dict(data=data))
            self.assertEqual((caught.exception.body["code"], caught.exception.body["path"]), ("INVALID_STEPS", "/joins/0/keys"))
            with self.assertRaises(ValueError):
                book.view_steps()
            book.save_view("Joined", found["sql"])
        shown = self.cli("views", "steps", "joined")
        self.assertEqual((shown["steps"], shown["loses"]), (found["steps"], []))
        self.assertEqual(self.cli("views", "steps", "--sql", "select region from sales")["sql"], "SELECT Region\nFROM Sales")
        self.assertEqual(self.cli("views", "steps", given=found["steps"])["sql"], found["sql"])
        self.assertEqual(self.cli("views", "first-rows", "--sql", "SELECT Region FROM Sales LIMIT 1")["rows"], [["West"]])
        self.assertEqual(self.cli("views", "first-rows", "Joined")["rows"], [[34]])
        self.assertEqual([warning["kind"] for warning in self.cli("views", "check-joins", given=shown)["joins"][0]["warnings"]], ["right_repeats"])
        self.assertEqual(self.cli("views", "suggest-joins", given=data)["suggestions"][0]["basis"], "name")
        self.assertEqual(self.cli("views", "first-rows", code=1)["code"], "CLIENT_ERROR")
        with LocalService() as client, client.open(self.path) as book:
            book.save_view("Regions", "SELECT Region AS Id, max(Total) AS Best FROM Sales GROUP BY Region")
            data = [dict(relation="Goals"), dict(relation="Regions")]
            (guess,) = book.suggest_joins(data)
            self.assertEqual((guess["basis"], guess["keys"]), ("guess", [dict(left=dict(of="Goals", column="Region"), right=dict(of="Regions", column="Id"))]))
            self.assertEqual(book.suggest_joins(data, details=True), dict(suggestions=[guess], timed_out=False))
        self.assertEqual(self.cli("views", "suggest-joins", given=data), dict(suggestions=[guess], timed_out=False))

    def test_a_saved_query_that_changed_is_not_replaced_by_a_view(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("table_create", name="Orders", columns=[{"name": "Code"}, {"name": "Amount", "type": "number"}])
            book.save_query(book.preview_query("Large", "SELECT Code FROM Orders WHERE Amount > 5"))
            read = book.query_definition("Large")
            mine = dict(sql="SELECT Code FROM Orders", query="Large", definition_digest=read["definition_digest"])
            self.assertEqual(book.preview_view("Orders5", **mine)["columns"], ["Code"])
            book.save_query(book.preview_query("Large", "SELECT Code FROM Orders WHERE Amount > 7", query=read["query"]["id"]))
            for call in (book.preview_view, book.save_view):
                with self.assertRaises(APIError) as caught:
                    call("Orders5", **mine)
                self.assertEqual((caught.exception.status, caught.exception.body["code"]), (409, "STALE_DEFINITION"))
                self.assertIn("The saved query Large has changed", caught.exception.body["message"])
            read = book.query_definition("Large")
            self.assertIn("Amount > 7", read["query"]["sql"])
            with self.assertRaises(APIError) as caught:
                book.save_view("Orders5", mine["sql"], definition_digest=read["definition_digest"])
            self.assertEqual(caught.exception.body["code"], "INVALID_ARGUMENT")
            # After looking at it, the same SQL can replace it.
            self.assertEqual(book.save_view("Orders5", **dict(mine, definition_digest=read["definition_digest"]))["query_converted"], read["query"]["id"])
            self.assertEqual(book.view_definition("Orders5")["sql"], mine["sql"])
        properties = openapi()["components"]["schemas"]
        for name in ("ViewSaveOperation", "ViewPreviewRequest"):
            self.assertIn("STALE_DEFINITION", properties[name]["properties"]["definition_digest"]["description"])

    def test_half_a_character_gets_a_clear_answer(self):
        """JSON can hold one half of a surrogate pair, and UTF-8 cannot."""
        half = "\ud83d"
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=CELLS)
            book.save_source("Sales", "Sheet1!A1:B4")
            for code, path, body in (
                    ("INVALID_STEPS", "/views/steps", dict(steps=dict(data=[dict(relation="Sales")], filters=dict(value=dict(of="Sales", column="Region"), test="equal", to=dict(text=half))))),
                    ("INVALID_STEPS", "/queries/jobs", dict(job_id="a", join_suggestions=dict(data=[dict(relation="Sales"), dict(relation="Sales", alias=half)]))),
                    *(("INVALID_SQL", path, dict(more, sql=f"SELECT '{half}' AS a")) for path, more in (
                        ("/views/steps", {}), ("/views/preview", dict(name="V")), ("/queries/jobs", dict(job_id="b")), ("/queries/jobs", dict(job_id="c", preview=True))))):
                with self.subTest(path=path, body=body), self.assertRaises(APIError) as caught:
                    client.request(book.base + path, dict(body, expected_state=book.state))
                self.assertEqual(caught.exception.body["code"], code, caught.exception.body)
                self.assertRegex(caught.exception.body["message"], "valid Unicode|half of a character")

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
        suggestion = schemas["QueryJob"]["properties"]["result"]["properties"]["suggestions"]["items"]["properties"]
        self.assertEqual(suggestion["basis"]["enum"], ["relationship", "name", "guess"])
        self.assertEqual(schemas["QueryJob"]["properties"]["result"]["properties"]["timed_out"]["type"], "boolean")
        for path in ("preview", "read", "review", "steps"):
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
            group = [dict(value=dict(of="Sales", column="Region"), test="not_in", to=[dict(text="x")]), dict(value=dict(of="Sales", column="Total"), test="is_not_null")]
            steps = dict(data=[dict(relation="Sales"), dict(relation="Sales", alias="b")], joins=[dict(keys=[{side: dict(of=of, column="Region") for side, of in (("left", "Sales"), ("right", "b"))}])],
                         columns=[dict(value=dict(total="count")), dict(name="x", value=dict(expression="1+1"))], limit=3, filters={"any": [{"all": group}, {"not": dict(expression="Sales.Total")}, dict(
                             value=dict(of="b", column="Region"), test="contains", to=dict(text="e"))]}, sort=[dict(column="x"), dict(value=dict(of="b", column="Total"), empty="last")])
            check("ViewStepsRequest", document["components"]["schemas"]["ViewStepsRequest"]["example"])
            for part in (dict(steps=steps), dict(sql="SELECT * FROM Sales -- all"), dict(sql="SELECT 1 AS a")):
                check("ViewStepsRequest", dict(part, expected_state=book.state))
                check("ViewStepsAnswer", client.request(book.base + "/views/steps", dict(part, expected_state=book.state)))
            for wrong in (dict(steps, limit=-1), dict(steps, columns=[dict(value=dict(expression="sum("))])):
                with self.assertRaises(APIError) as caught:
                    book.view_steps(steps=wrong)
                check("Error", caught.exception.body)
            book.save_view("Regions", "SELECT DISTINCT Region AS Id FROM Sales")
            seen = set()
            for number, part in enumerate((dict(join_check=steps), *(dict(join_suggestions=dict(data=[dict(relation="Sales"), dict(relation=name)])) for name in (request["name"], "Regions")), dict(preview=True, sql="SELECT 1 AS a"))):
                part.update(job_id=f"wizard{number}", expected_state=book.state)
                check("QueryRunRequest", part)
                job = client.request(book.base + "/queries/jobs", part)
                while job["status"] == "running":
                    job = book.query(job["job_id"])
                self.assertEqual(job["status"], "completed", job)
                check("QueryJob", job)
                self.assertEqual(job["result"].get("timed_out"), False if "join_suggestions" in part else None)
                seen.update(found["basis"] for found in job["result"].get("suggestions", ()))
            self.assertEqual(seen, {"name", "guess"})
            book.delete_view("Regions")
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
