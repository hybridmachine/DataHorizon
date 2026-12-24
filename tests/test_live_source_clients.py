# SPDX-License-Identifier: GPL-3.0-only
"""Live sources through REST, the Python SDK, the command line and a plain SQLite connection."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from datahorizon.client import APIError, LocalService
from datahorizon.service import openapi

try:
    from openapi_schema_validator import OAS30Validator
except ImportError:
    OAS30Validator = None

CLI = [sys.executable, "-m", "datahorizon.cli"]
SERVICE = str(Path(__file__).resolve().parents[1] / "service")  # A relative PYTHONPATH would not reach another folder.
ROWS = [["Item", "Qty", "Price", "Total"], ["Bolts", "10", "2.5", "=B2*C2"], ["Gears", "4", "30", "=B3*C3"]]
CELLS = [{"row": r, "col": c, "source": source, "kind": "auto"} for r, row in enumerate(ROWS, 1) for c, source in enumerate(row, 1)]


class SourceClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "sources.dhwb"

    def run_query(self, book, sql):
        job = book.run_query(sql)["job_id"]
        deadline = time.monotonic() + 30
        while (view := book.query(job))["status"] == "running" and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(view["status"], "completed", view)
        rows = book.query(job, "page")["rows"]
        book.query(job, "release")
        return [row["values"] if isinstance(row, dict) else row for row in rows]

    def cli(self, *arguments):
        done = subprocess.run([*CLI, str(self.path), "sources", *arguments], capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": SERVICE})
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_sdk_command_line_and_sqlite_agree(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=CELLS)
            receipt = book.save_source("Sales", "Sheet1!A1:D3", exclude=["Price"])
            source, = book.sources()
            self.assertEqual((source["id"], source["name"], source["excluded"]), (receipt["source_id"], "Sales", ["Price"]))
            self.assertEqual([column["name"] for column in source["columns"]], ["Item", "Qty", "Total"])
            self.assertEqual(book.refresh()["sources"][0]["name"], "Sales")
            self.assertEqual(self.run_query(book, "SELECT Item,Total FROM Sales WHERE Total>30"), [["Gears", 120.0]])
            deadline = time.monotonic() + 30
            while not book.sources()[0]["external_ready"]:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.02)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT sum(Total) FROM Sales").fetchone(), (145.0,))
        self.assertEqual(self.cli("read")["sources"][0]["id"], source["id"])
        self.assertEqual(self.cli("save", "Sales", "--name", "Orders", "--exclude", "Qty", "--exclude", "Price")["source_id"], source["id"])
        self.assertEqual([column["name"] for column in self.cli("read")["sources"][0]["columns"]], ["Item", "Total"])
        self.cli("save", "--name", "Parts", "--reference", "Sheet1!A1:B3")
        self.assertEqual(self.cli("delete", "Orders")["outcome"], "committed")
        self.assertEqual([item["name"] for item in self.cli("read")["sources"]], ["Parts"])

    def test_capabilities_and_errors(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            capabilities = client.request("/v1/capabilities")
            self.assertEqual((capabilities["live_sources"], capabilities["max_live_sources"]), (True, 64))
            self.assertLessEqual({"source_save", "source_delete"}, set(capabilities["operations"]))
            for code, call in (("SOURCE_NOT_FOUND", lambda: book.delete_source("Missing")),
                               ("INVALID_ARGUMENT", lambda: book.save_source("Both", "Sheet1!A1:B2", sheet_table="T"))):
                with self.assertRaises(APIError) as caught:
                    call()
                self.assertEqual(caught.exception.body["code"], code)

    @unittest.skipIf(OAS30Validator is None, "Optional build-only OpenAPI validators unavailable")
    def test_documented_requests_and_responses_are_true(self):
        document = openapi()
        schemas = document["components"]["schemas"]

        def check(name, value):
            OAS30Validator({**schemas[name], "components": document["components"]}).validate(value)
        with LocalService() as client, client.open(self.path, create=True) as book:
            for name in ("SourceSaveOperation", "SourceDeleteOperation"):
                self.assertIs(schemas[name]["additionalProperties"], False)
                request = dict(schemas[name]["example"], operation_id=str(uuid.uuid4()), expected_state=book.state)
                check(name, request)
                receipt = client.request(book.base + "/operations", request)
                check("Receipt", receipt)
                book.state = receipt["state"]
                for source in book.sources():
                    check("LiveSource", source)
                check("WorkbookInfo", client.request(book.base))


if __name__ == "__main__":
    unittest.main()
