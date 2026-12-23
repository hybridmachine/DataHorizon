# SPDX-License-Identifier: GPL-3.0-only
"""Managed SQL SDK and CLI contract tests (GH-194 Wave 1).

A small in-process mock REST service records request payloads, so these tests
pin the client side of docs/design/managed-sql-plan.md §5 independently of the
engine/service wiring.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from datahorizon.client import APIError, Client, UnknownOutcome, WorkbookClient
from datahorizon import cli

TOKEN = "mock-token"
WORKBOOK = "wb-1"
SUMMARY = {"raw_events": 2, "charged_bytes": 300, "inserted": 1, "updated": 1, "deleted": 0, "net_rows": 2,
           "tables": [{"table_id": "t-1", "table_name": "Orders", "inserted": 1, "updated": 1, "deleted": 0, "net_rows": 2}]}


def preview_reply(body):
    return 200, {"state": body["expected_state"], "can_apply": True, "review_digest": "d" * 64, "hooks_executed": False,
                 "summary": SUMMARY,
                 "samples": [{"table_id": "t-1", "table_name": "Orders", "row_id": "7", "op": "update",
                              "before": {"c1": ""}, "after": {"c1": None}}],
                 "returning": None,
                 "report": ["Preview ran inside a rolled-back savepoint. Required Python rules and event bindings do not run during preview and will run on Apply."]}


def committed_reply(body):
    return 200, {"outcome": "committed", "operation_id": body["operation_id"], "state": "s2", "changed_cells": 0,
                 "sql_summary": SUMMARY,
                 "returning": {"columns": ["id", "note"], "rows": [[1, ""], [2, None]], "truncated": False}}


class MockService:
    """Minimal DataHorizon REST double: open/close plus pluggable preview and operation replies."""

    def __init__(self):
        self.requests = []
        self.preview = preview_reply
        self.operation = committed_reply
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                if self.headers.get("Authorization") != "Bearer " + TOKEN:
                    return self.reply(401, {"code": "UNAUTHORIZED", "message": "token"})
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"null")
                service.requests.append((self.path, body))
                base = "/v1/workbooks/" + WORKBOOK
                if self.path == "/v1/open":
                    return self.reply(200, {"id": WORKBOOK, "state": "s1", "path": body["path"], "readonly": body["readonly"]})
                if self.path == base + "/close":
                    return self.reply(200, {"closed": True})
                if self.path == base + "/sql/preview":
                    return self.reply(*service.preview(body))
                if self.path == base + "/operations":
                    return self.reply(*service.operation(body))
                return self.reply(404, {"code": "NOT_FOUND", "message": self.path})

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()

    def calls(self, suffix):
        return [body for path, body in self.requests if path.endswith(suffix)]


class ManagedSqlSdkTests(unittest.TestCase):
    def setUp(self):
        self.service = MockService().__enter__()
        self.addCleanup(self.service.__exit__)
        self.book = WorkbookClient(Client(self.service.url, TOKEN), {"id": WORKBOOK, "state": "s1"})

    def test_sql_preview_payload_and_defaults(self):
        result = self.book.sql_preview("UPDATE Orders SET note = :note", parameters=({"name": "note", "type": "text", "nullable": True},),
                                       values={"note": None}, sample_limit=5)
        self.assertEqual(result["review_digest"], "d" * 64)
        self.assertEqual(self.service.calls("/sql/preview")[-1],
                         {"expected_state": "s1", "sql": "UPDATE Orders SET note = :note",
                          "parameters": [{"name": "note", "type": "text", "nullable": True}],
                          "values": {"note": None}, "sample_limit": 5})
        self.book.sql_preview("DELETE FROM Orders")
        self.assertEqual(self.service.calls("/sql/preview")[-1],
                         {"expected_state": "s1", "sql": "DELETE FROM Orders", "parameters": [], "values": {}, "sample_limit": 20})
        self.assertEqual(self.book.state, "s1", "Preview never advances the client state")
        self.assertIsNone(self.book.pending_operation)

    def test_sql_execute_payload_receipt_and_state(self):
        receipt = self.book.sql_execute("INSERT INTO Orders (note) VALUES (:n) RETURNING id, note",
                                        parameters=[{"name": "n", "type": "text", "nullable": False}], values={"n": "x"},
                                        review_digest="d" * 64, operation_id="op-1", label="Add order")
        sent = self.service.calls("/operations")[-1]
        self.assertEqual(sent, {"action": "sql_execute", "operation_id": "op-1", "expected_state": "s1",
                                "sql": "INSERT INTO Orders (note) VALUES (:n) RETURNING id, note",
                                "parameters": [{"name": "n", "type": "text", "nullable": False}], "values": {"n": "x"},
                                "review_digest": "d" * 64, "label": "Add order"})
        self.assertNotIn("sheet", sent)
        self.assertEqual(receipt["sql_summary"]["net_rows"], 2)
        self.assertEqual(receipt["returning"]["rows"], [[1, ""], [2, None]])
        self.assertEqual(self.book.state, "s2")

    def test_sql_execute_omits_optional_fields_and_generates_operation_id(self):
        self.book.sql_execute("DELETE FROM Orders")
        sent = self.service.calls("/operations")[-1]
        self.assertNotIn("review_digest", sent)
        self.assertNotIn("label", sent)
        self.assertEqual((sent["parameters"], sent["values"]), ([], {}))
        self.assertTrue(sent["operation_id"])

    def test_sql_execute_rolled_back_and_stale_raise_structured_errors(self):
        self.service.operation = lambda body: (409, {"outcome": "rolled_back", "code": "RULE_FAILED", "message": "rule said no",
                                                      "operation_id": body["operation_id"]})
        with self.assertRaises(APIError) as caught:
            self.book.sql_execute("UPDATE Orders SET note = 'x'")
        self.assertEqual(caught.exception.body["code"], "RULE_FAILED")
        self.assertIsNone(self.book.pending_operation, "A durable failure is not an unknown outcome")
        self.assertEqual(self.book.state, "s1")

    def test_lost_reply_is_unknown_outcome(self):
        self.service.operation = lambda body: (500, {"code": "INTERNAL", "message": "lost"})
        with self.assertRaises(UnknownOutcome) as caught:
            self.book.sql_execute("UPDATE Orders SET note = 'x'", operation_id="op-lost")
        self.assertEqual(caught.exception.operation_id, "op-lost")

    def test_read_only_handle_never_sends_sql_execute(self):
        self.book.info["readonly"] = True
        with self.assertRaises(APIError) as caught:
            self.book.sql_execute("DELETE FROM Orders")
        self.assertEqual(caught.exception.body["code"], "READ_ONLY")
        self.assertEqual(self.service.calls("/operations"), [])


class ManagedSqlParameterTests(unittest.TestCase):
    def test_typed_parameters(self):
        declarations, values = cli.sql_parameters(
            ["status=flagged", "n:integer=-42", "total:number=100.5", "ok:boolean=TRUE", "day:date=2026-12-17",
             "empty:text="],
            ["missing:datetime", "note"])
        self.assertEqual(declarations, [
            {"name": "status", "type": "text", "nullable": False}, {"name": "n", "type": "integer", "nullable": False},
            {"name": "total", "type": "number", "nullable": False}, {"name": "ok", "type": "boolean", "nullable": False},
            {"name": "day", "type": "date", "nullable": False}, {"name": "empty", "type": "text", "nullable": False},
            {"name": "missing", "type": "datetime", "nullable": True}, {"name": "note", "type": "text", "nullable": True}])
        self.assertEqual(values, {"status": "flagged", "n": -42, "total": 100.5, "ok": True, "day": "2026-12-17",
                                  "empty": "", "missing": None, "note": None})
        self.assertIs(type(values["n"]), int)
        self.assertEqual(cli.sql_parameters(["expr=a=b"], [])[1], {"expr": "a=b"}, "Only the first = separates the value")

    def test_invalid_parameters(self):
        for params, nulls in (
                (["novalue"], []), ([":x=1"], []), (["1x=1"], []), (["x:money=1"], []),
                (["x:integer=1.5"], []), (["x:integer="], []), (["x:number=nan"], []), (["x:number=inf"], []),
                (["x:number=1_000"], []), (["x:boolean=yes"], []), (["x:date="], []),
                (["x=1", "x=2"], []), (["x=1"], ["x"]), ([], ["x:text=1"]), ([f"p{i}=1" for i in range(65)], [])):
            with self.subTest(params=params, nulls=nulls), self.assertRaises(cli.SqlInputError):
                cli.sql_parameters(params, nulls)

    def test_exit_code_mapping(self):
        self.assertEqual(cli.sql_exit_code(cli.SqlInputError("bad")), cli.SQL_EXIT_REJECTED)
        self.assertEqual(cli.sql_exit_code(APIError(400, {"code": "SQL_DENIED", "outcome": "rejected", "message": ""})), 2)
        self.assertEqual(cli.sql_exit_code(APIError(409, {"code": "RULE_FAILED", "outcome": "rolled_back", "message": ""})), 3)
        self.assertEqual(cli.sql_exit_code(APIError(409, {"code": "STALE_STATE", "outcome": "rejected", "message": ""})), 4)
        self.assertEqual(cli.sql_exit_code(APIError(409, {"code": "STALE_REVIEW", "outcome": "rejected", "message": ""})), 4)
        self.assertEqual(cli.sql_exit_code(UnknownOutcome("op")), 5)
        self.assertEqual(cli.sql_exit_code(OSError("refused")), cli.SQL_EXIT_ERROR)


class ManagedSqlCliTests(unittest.TestCase):
    def setUp(self):
        self.service = MockService().__enter__()
        self.addCleanup(self.service.__exit__)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.book = self.temp / "book.dhwb"

    def run_cli(self, *arguments):
        env = {**os.environ, "DATAHORIZON_TOKEN": TOKEN,
               "PYTHONPATH": str(Path(cli.__file__).resolve().parents[1]) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        return subprocess.run([sys.executable, "-m", "datahorizon.cli", "--url", self.service.url, str(self.book), "sql", "exec", *arguments],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_dry_run_calls_preview_only(self):
        result = self.run_cli("--sql", "UPDATE Orders SET status = :status WHERE total > :min",
                              "--param", "status=flagged", "--param", "min:number=100", "--dry-run", "--sample-limit", "3", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["review_digest"], "d" * 64)
        self.assertEqual(self.service.calls("/operations"), [])
        self.assertEqual(self.service.calls("/sql/preview"), [{
            "expected_state": "s1", "sql": "UPDATE Orders SET status = :status WHERE total > :min",
            "parameters": [{"name": "status", "type": "text", "nullable": False}, {"name": "min", "type": "number", "nullable": False}],
            "values": {"status": "flagged", "min": 100.0}, "sample_limit": 3}])
        self.assertEqual(len(self.service.calls("/close")), 1)

    def test_dry_run_text_summary(self):
        result = self.run_cli("--sql", "UPDATE Orders SET note = NULL", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Preview only (rolled back): 2 net rows would change. Apply is allowed.", result.stdout)
        self.assertIn("Orders: 1 inserted, 1 updated, 0 deleted (2 net rows)", result.stdout)
        self.assertIn("Required Python rules and event bindings", result.stdout)
        self.assertIn("review_digest: " + "d" * 64, result.stdout)

    def test_blocked_dry_run_exits_rejected(self):
        self.service.preview = lambda body: (200, {**preview_reply(body)[1], "can_apply": False})
        result = self.run_cli("--sql", "DELETE FROM Orders", "--dry-run", "--json")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(json.loads(result.stdout)["can_apply"])

    def test_execute_from_file_with_null_param_and_review(self):
        source = self.temp / "change.sql"
        source.write_text("INSERT INTO Orders (note) VALUES (:note) RETURNING id, note\n", encoding="utf-8", newline="\n")
        result = self.run_cli("--file", str(source), "--null-param", "note", "--operation-id", "op-cli",
                              "--review-digest", "d" * 64, "--label", "Add note")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.service.calls("/operations"), [{
            "action": "sql_execute", "operation_id": "op-cli", "expected_state": "s1",
            "sql": "INSERT INTO Orders (note) VALUES (:note) RETURNING id, note\n",
            "parameters": [{"name": "note", "type": "text", "nullable": True}], "values": {"note": None},
            "review_digest": "d" * 64, "label": "Add note"}])
        self.assertIn("SQL change committed: 2 net rows (operation op-cli)", result.stdout)
        self.assertIn("RETURNING 2 rows:", result.stdout)
        self.assertIn('1 | ""', result.stdout, "Empty text stays distinct from NULL")
        self.assertIn("2 | NULL", result.stdout)

    def test_execute_json_receipt(self):
        result = self.run_cli("--sql", "DELETE FROM Orders", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["outcome"], "committed")

    def test_outcome_exit_codes(self):
        cases = (
            (2, lambda body: (400, {"outcome": "rejected", "code": "SQL_DENIED", "message": "denied", "operation_id": body["operation_id"]})),
            (3, lambda body: (409, {"outcome": "rolled_back", "code": "RULE_FAILED", "message": "no", "operation_id": body["operation_id"]})),
            (4, lambda body: (409, {"outcome": "rejected", "code": "STALE_STATE", "message": "stale", "operation_id": body["operation_id"]})),
            (5, lambda body: (500, {"code": "INTERNAL", "message": "lost"})),
        )
        for expected, reply in cases:
            with self.subTest(expected=expected):
                self.service.operation = reply
                result = self.run_cli("--sql", "DELETE FROM Orders", "--operation-id", "op-x")
                self.assertEqual(result.returncode, expected, result.stderr)
                body = json.loads(result.stderr.strip().splitlines()[-1])
                self.assertEqual(body["operation_id"], "op-x")
                if expected == 5:
                    self.assertEqual(body["outcome"], "unknown")

    def test_stale_preview_exits_stale(self):
        self.service.preview = lambda body: (409, {"code": "STALE_STATE", "outcome": "rejected", "message": "Workbook changed"})
        result = self.run_cli("--sql", "DELETE FROM Orders", "--dry-run")
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertEqual(json.loads(result.stderr)["code"], "STALE_STATE")

    def test_invalid_input_is_rejected_before_any_request(self):
        empty = self.temp / "empty.sql"
        empty.write_text("  \n", encoding="utf-8")
        for arguments in (("--sql", "DELETE FROM t", "--param", "x:integer=one"),
                          ("--sql", "   "),
                          ("--file", str(empty)),
                          ("--file", str(self.temp / "missing.sql")),
                          ("--sql", "DELETE FROM t", "--dry-run", "--review-digest", "abc"),
                          ("--sql", "DELETE FROM t", "--sample-limit", "5"),
                          ("--sql", "DELETE FROM t", "--dry-run", "--sample-limit", "101")):
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(json.loads(result.stderr)["outcome"], "rejected")
        self.assertEqual(self.service.requests, [])

    def test_sql_and_file_are_mutually_exclusive_and_required(self):
        for arguments in (("--sql", "DELETE FROM t", "--file", "x.sql"), ()):
            with self.subTest(arguments=arguments):
                result = self.run_cli(*arguments)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr)
        self.assertEqual(self.service.requests, [])


if __name__ == "__main__":
    unittest.main()
