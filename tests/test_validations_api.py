# SPDX-License-Identifier: GPL-3.0-only
"""REST, OpenAPI v15, Python SDK, and Managed CLI parity tests for Increment 6 (Data Validation)."""

import ast
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request
import uuid

from datahorizon import calculation_worker, validations, validations_api
import datahorizon.cli as cli
from datahorizon.client import APIError, Client, LocalService, WorkbookClient
from datahorizon.engine import Workbook
from datahorizon.service import CAPABILITIES, Service, openapi

try:
    from jsonschema import ValidationError
    from openapi_schema_validator import OAS30Validator
    from openapi_spec_validator import validate as validate_openapi
except ImportError:
    ValidationError = None
    OAS30Validator = None
    validate_openapi = None


VALIDATION_ACTIONS = ("validation_set", "validation_delete")


class ValidationsOpenAPITests(unittest.TestCase):
    def test_capabilities_advertise_v15_data_validation(self):
        self.assertEqual(CAPABILITIES["format_version"], 15)
        self.assertEqual(CAPABILITIES["supported_format_versions"], list(range(1, 16)))
        self.assertIs(CAPABILITIES["data_validation"], True)
        self.assertEqual(CAPABILITIES["max_validations_per_sheet"], 1_024)
        self.assertEqual(CAPABILITIES["max_validations_per_workbook"], 8_192)
        for op in VALIDATION_ACTIONS:
            self.assertIn(op, CAPABILITIES["operations"])

    def test_openapi_documents_v15_schemas_routes_and_examples(self):
        spec = openapi()
        if validate_openapi is not None:
            validate_openapi(spec)

        paths = spec["paths"]
        route_contracts = {
            "/v1/workbooks/{workbook}/validations": ("ValidationsReadRequest", "ValidationsReadResponse"),
            "/v1/workbooks/{workbook}/validations/choices": ("ValidationChoicesRequest", "ValidationChoicesResponse"),
            "/v1/workbooks/{workbook}/validations/audit": ("ValidationAuditRequest", "ValidationAuditResponse"),
        }
        for route, (req_schema, resp_schema) in route_contracts.items():
            self.assertIn(route, paths, route)
            post = paths[route]["post"]
            self.assertEqual(
                post["requestBody"]["content"]["application/json"]["schema"]["$ref"],
                f"#/components/schemas/{req_schema}",
                route,
            )
            self.assertEqual(
                post["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
                f"#/components/schemas/{resp_schema}",
                route,
            )

        # /operations documents 422 VALIDATION_FAILED.
        op_responses = paths["/v1/workbooks/{workbook}/operations"]["post"]["responses"]
        self.assertIn("422", op_responses)
        self.assertEqual(
            op_responses["422"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/Error",
        )

        schemas = spec["components"]["schemas"]
        for name in (
            "ValidationRange",
            "ValidationRule",
            "ValidationViolation",
            "ValidationChoice",
            "ValidationAuditCursor",
            "ValidationsReadRequest",
            "ValidationsReadResponse",
            "ValidationChoicesRequest",
            "ValidationChoicesResponse",
            "ValidationAuditRequest",
            "ValidationAuditResponse",
            "ValidationSetOperation",
            "ValidationDeleteOperation",
        ):
            self.assertIn(name, schemas, name)

        # Receipt & Error validation fields.
        receipt_props = schemas["Receipt"]["properties"]
        for field in ("validation", "cleared_range", "deleted", "validation_warnings", "validation_warning_count"):
            self.assertIn(field, receipt_props, field)
        error_props = schemas["Error"]["properties"]
        for field in ("validation_errors", "violation_count"):
            self.assertIn(field, error_props, field)

        # OperationRequest discriminator & oneOf align with CAPABILITIES["operations"].
        op_req = schemas["OperationRequest"]
        mapping = op_req["discriminator"]["mapping"]
        self.assertEqual(set(mapping), set(CAPABILITIES["operations"]))
        self.assertEqual({item["$ref"] for item in op_req["oneOf"]}, set(mapping.values()))

        # Both validation operations enforce additionalProperties=False and valid examples.
        for action in VALIDATION_ACTIONS:
            schema_name = mapping[action].rsplit("/", 1)[-1]
            schema = schemas[schema_name]
            self.assertIs(schema["additionalProperties"], False, schema_name)
            example = schema["example"]
            self.assertEqual(example["action"], action)
            self.assertEqual(schema["properties"]["action"]["enum"], [action])
            self.assertTrue(set(schema["required"]).issubset(example), schema_name)
            self.assertTrue(set(example).issubset(schema["properties"]), schema_name)
            if OAS30Validator is not None:
                OAS30Validator({**schema, "components": spec["components"]}).validate(example)

        # ValidationDeleteOperation enforces id vs rectangle oneOf exclusivity.
        expected_oneof = [
            {
                "required": ["id"],
                "not": {"anyOf": [{"required": ["r1"]}, {"required": ["c1"]}, {"required": ["r2"]}, {"required": ["c2"]}]},
            },
            {
                "required": ["r1", "c1", "r2", "c2"],
                "not": {"required": ["id"]},
            },
        ]
        self.assertEqual(schemas["ValidationDeleteOperation"]["oneOf"], expected_oneof)

        if OAS30Validator is not None:
            for name in (
                "ValidationRange",
                "ValidationRule",
                "ValidationViolation",
                "ValidationChoice",
                "ValidationsReadRequest",
                "ValidationsReadResponse",
                "ValidationChoicesRequest",
                "ValidationChoicesResponse",
                "ValidationAuditRequest",
                "ValidationAuditResponse",
            ):
                OAS30Validator({**schemas[name], "components": spec["components"]}).validate(schemas[name]["example"])

            del_validator = OAS30Validator({**schemas["ValidationDeleteOperation"], "components": spec["components"]})
            del_validator.validate({
                "operation_id": "op-1",
                "expected_state": "s1",
                "action": "validation_delete",
                "sheet": "Sheet1",
                "id": "11111111-2222-4333-8444-555555555555",
            })
            for bad in (
                {"operation_id": "op-2", "expected_state": "s1", "action": "validation_delete"},
                {
                    "operation_id": "op-3",
                    "expected_state": "s1",
                    "action": "validation_delete",
                    "id": "11111111-2222-4333-8444-555555555555",
                    "r1": 1, "c1": 1, "r2": 2, "c2": 2,
                },
                {"operation_id": "op-4", "expected_state": "s1", "action": "validation_delete", "r1": 1, "c1": 1},
            ):
                with self.assertRaises(ValidationError, msg=bad):
                    del_validator.validate(bad)

    def test_openapi_validation_examples_execute_against_engine(self):
        spec = openapi()
        schemas = spec["components"]["schemas"]
        mapping = schemas["OperationRequest"]["discriminator"]["mapping"]

        with tempfile.TemporaryDirectory() as temp:
            book = Workbook(Path(temp) / "examples.dhwb", create=True)
            self.addCleanup(book.close)

            # Execute validation_set example.
            set_schema = schemas[mapping["validation_set"].rsplit("/", 1)[-1]]
            set_req = {**set_schema["example"], "operation_id": "ex-val-set", "expected_state": book.state()}
            set_receipt = book.mutate(set_req)
            self.assertEqual(set_receipt["outcome"], "committed")
            self.assertEqual(set_receipt["validation"]["type"], "whole")

            # Execute read, choices, and audit example shapes.
            read_req = {**schemas["ValidationsReadRequest"]["example"], "expected_state": book.state()}
            read_res = validations_api.read_validations(book, read_req)
            self.assertEqual(len(read_res["rules"]), 1)

            choices_req = {**schemas["ValidationChoicesRequest"]["example"], "expected_state": book.state()}
            choices_res = validations_api.read_choices(book, choices_req)
            self.assertEqual(choices_res["choices"], [])
            self.assertEqual(choices_res["rule_id"], set_receipt["validation"]["id"])

            audit_req = {**schemas["ValidationAuditRequest"]["example"], "expected_state": book.state()}
            audit_res = validations_api.read_audit(book, audit_req)
            self.assertEqual(audit_res["violations"], [])
            self.assertFalse(audit_res["has_more"])

            # Execute validation_delete example.
            del_schema = schemas[mapping["validation_delete"].rsplit("/", 1)[-1]]
            del_req = {**del_schema["example"], "operation_id": "ex-val-del", "expected_state": book.state()}
            del_receipt = book.mutate(del_req)
            self.assertEqual(del_receipt["outcome"], "committed")
            self.assertEqual(del_receipt["deleted"], 1)

            after_read = validations_api.read_validations(book, {"expected_state": book.state(), "sheet": "Sheet1"})
            self.assertEqual(after_read["rules"], [])

    def test_service_package_uses_only_stdlib_and_internal_imports(self):
        pkg_root = Path(__file__).resolve().parents[1] / "service" / "datahorizon"
        val_api = pkg_root / "validations_api.py"
        self.assertTrue(val_api.read_text(encoding="utf-8").startswith("# SPDX-License-Identifier: GPL-3.0-only"))
        allowed_top = sys.stdlib_module_names | {"datahorizon"}
        for path in sorted(pkg_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, allowed_top, (path.name, top))
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    self.assertIn(top, allowed_top, (path.name, top))

    def test_cli_prevalidation_rejects_bad_arguments_without_service(self):
        cases = (
            (["book.dhwb", "validations", "--cell", "NOTACELL"], "INVALID_ADDRESS"),
            (["book.dhwb", "validations", "--range", "B2:A1"], "CLIENT_ERROR"),
            (["book.dhwb", "validations", "--range", ""], "CLIENT_ERROR"),
            (["book.dhwb", "validation-choices", "NOTACELL"], "INVALID_ADDRESS"),
            (["book.dhwb", "validation-audit", "--range", "C5:A1"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-audit", "--after", "not-json"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-audit", "--after", "[]"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-audit", "--after", '{"sheet_id":"x","row":1,"col":NaN}'], "CLIENT_ERROR"),
            (["book.dhwb", "validation-set"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-set", "--range", "A1:A5"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-set", "--type", "whole"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-set", "--range", "B2:A1", "--type", "whole"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-set", "--range", "A1", "--type", "whole", "--anchor", "BAD"], "INVALID_ADDRESS"),
            (["book.dhwb", "validation-set", "--json-stdin", "--type", "whole"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-set", "--json-stdin", "--range", "A1"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-delete"], "CLIENT_ERROR"),
            (["book.dhwb", "validation-delete", "--range", "B2:A1"], "CLIENT_ERROR"),
        )
        for argv, expected_code in cases:
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch.object(sys, "argv", ["datahorizon", *argv]), redirect_stdout(stdout), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as raised:
                    cli.main()
            self.assertEqual(raised.exception.code, 1, argv)
            self.assertEqual(stdout.getvalue(), "", argv)
            body = json.loads(stderr.getvalue())
            self.assertEqual(body["code"], expected_code, argv)

        # Mutually exclusive flags reject with argparse exit code 2.
        for argv in (
            ["book.dhwb", "validations", "--cell", "A1", "--range", "A1:B2"],
            ["book.dhwb", "validation-delete", "--rule-id", "11111111-2222-4333-8444-555555555555", "--range", "A1:B2"],
        ):
            stderr = io.StringIO()
            with patch.object(sys, "argv", ["datahorizon", *argv]), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as raised:
                    cli.main()
            self.assertEqual(raised.exception.code, 2, argv)

    def test_sdk_local_validation_and_operation_id_forwarding(self):
        recorded = []

        class StubClient:
            def request(self, path, body=None, *, timeout=15):
                recorded.append((path, body))
                if path.endswith("/operations"):
                    return {
                        "operation_id": body["operation_id"],
                        "outcome": "committed",
                        "state": "state-next",
                        "changed_cells": 0,
                    }
                return {"state": "state-1", "rules": []}

        book = WorkbookClient(StubClient(), {"id": "wb1", "state": "state-1", "readonly": False})

        # Local validation errors before hitting service.
        with self.assertRaises(ValueError):
            book.validations(row=1)
        with self.assertRaises(ValueError):
            book.validations(r1=1, c1=1)
        with self.assertRaises(ValueError):
            book.validations(row=1, col=1, r1=1, c1=1, r2=2, c2=2)
        with self.assertRaises(ValueError):
            book.audit_validations(r1=1, c1=1, r2=2)
        with self.assertRaises(ValueError):
            book.delete_validation()
        with self.assertRaises(ValueError):
            book.delete_validation(rule_id="11111111-2222-4333-8444-555555555555", r1=1, c1=1, r2=2, c2=2)
        with self.assertRaises(ValueError):
            book.delete_validation(r1=1, c1=1)
        self.assertEqual(recorded, [])

        # operation_id & argument forwarding.
        rid = "11111111-2222-4333-8444-555555555555"
        book.set_validation(
            [[2, 1, 5, 1]],
            "whole",
            operator="between",
            formula1="1",
            formula2="10",
            anchor=[2, 1],
            rule_id=rid,
            operation_id="op-val-set",
        )
        book.delete_validation(rule_id=rid, operation_id="op-val-del-id")
        book.delete_validation(r1=2, c1=1, r2=5, c2=1, operation_id="op-val-del-rect")

        self.assertEqual(
            [(b["action"], b["operation_id"]) for _, b in recorded],
            [
                ("validation_set", "op-val-set"),
                ("validation_delete", "op-val-del-id"),
                ("validation_delete", "op-val-del-rect"),
            ],
        )
        self.assertEqual(recorded[0][1]["id"], rid)
        self.assertEqual(recorded[0][1]["anchor"], [2, 1])
        self.assertEqual(recorded[1][1]["id"], rid)
        self.assertEqual(
            {k: recorded[2][1][k] for k in ("r1", "c1", "r2", "c2")},
            {"r1": 2, "c1": 1, "r2": 5, "c2": 1},
        )


class ValidationsRestSdkCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "validations_api.dhwb"

    def _run_cli(self, *args, client=None, expect_ok=True, readonly=False, stdin_text=None):
        env = {
            **os.environ,
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "service"),
            "NO_PROXY": "127.0.0.1,localhost",
        }
        cmd = [sys.executable, "-m", "datahorizon.cli"]
        if client is not None:
            cmd.extend(["--url", client.url])
            env["DATAHORIZON_TOKEN"] = client.token
        if readonly:
            cmd.append("--readonly")
        cmd.extend([str(self.path), *args])
        proc = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, env=env, timeout=30)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, f"CLI failed: {proc.stderr}\n{proc.stdout}")
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0, f"Expected CLI failure, got stdout={proc.stdout}")
        return json.loads(proc.stderr)

    def test_rest_sdk_crud_filters_choices_audit_enforcement_and_errors(self):
        with LocalService() as client:
            caps = client.capabilities()
            self.assertEqual(caps["format_version"], 15)
            self.assertEqual(caps["supported_format_versions"], list(range(1, 16)))
            self.assertIs(caps["data_validation"], True)
            self.assertEqual(caps["max_validations_per_sheet"], 1_024)
            self.assertEqual(caps["max_validations_per_workbook"], 8_192)

            # Unknown workbook handle -> 404.
            for suffix in ("/validations", "/validations/choices", "/validations/audit"):
                with self.assertRaises(APIError) as exc:
                    client.request("/v1/workbooks/no-such-handle" + suffix, {"expected_state": "any"})
                self.assertEqual(exc.exception.status, 404)
                self.assertEqual(exc.exception.body["code"], "NOT_FOUND")

            with client.open(self.path, create=True) as book:
                book.apply("sheet_add", name="Lists")
                book.apply("edit", sheet="Lists", cells=[
                    {"row": 1, "col": 1, "source": "Alpha"},
                    {"row": 2, "col": 1, "source": "Beta"},
                    {"row": 3, "col": 1, "source": "Gamma"},
                    {"row": 4, "col": 1, "source": "Delta"},
                ])
                book.save_name("StatusList", "Lists!$A$1:$A$4")

                # 1. Create rules: inline list, cross-sheet range list, defined-name list, whole stop, decimal warning.
                r_inline = book.set_validation(
                    [{"r1": 2, "c1": 1, "r2": 4, "c2": 1}],
                    "list",
                    formula1="Open,Closed,Pending,Escalated",
                    prompt_title="Status",
                    prompt="Pick a status.",
                    show_input_message=True,
                )["validation"]
                r_cross = book.set_validation(
                    [[2, 2, 4, 2]],
                    "list",
                    formula1="=Lists!$A$1:$A$4",
                )["validation"]
                r_name = book.set_validation(
                    [[2, 3, 4, 3]],
                    "list",
                    formula1="=StatusList",
                )["validation"]
                r_stop = book.set_validation(
                    [[2, 4, 6, 4]],
                    "whole",
                    operator="between",
                    formula1="1",
                    formula2="100",
                    error_style="stop",
                    error_title="Bad Count",
                    error="Enter 1..100",
                )["validation"]
                r_warn = book.set_validation(
                    [[2, 5, 5, 5]],
                    "decimal",
                    operator="less_than_or_equal",
                    formula1="10.5",
                    error_style="warning",
                    error_title="High Value",
                    error="Above threshold",
                )["validation"]
                r_lists_rule = book.set_validation(
                    [[1, 2, 5, 2]],
                    "text_length",
                    sheet="Lists",
                    operator="less_than_or_equal",
                    formula1="5",
                    error_style="information",
                )["validation"]

                # Format version upgraded cleanly to 15.
                self.assertEqual(book.refresh()["format_version"], 15)

                # 2. POST /validations filtering: all, sheet, cell (row/col), rect (r1..c2).
                all_rules = book.validations()
                self.assertEqual(len(all_rules["rules"]), 6)
                self.assertEqual({r["sheet"] for r in all_rules["rules"]}, {"Sheet1", "Lists"})

                s1_rules = book.validations(sheet="Sheet1")
                self.assertEqual(len(s1_rules["rules"]), 5)

                cell_rules = book.validations(sheet="Sheet1", row=3, col=4)
                self.assertEqual([r["id"] for r in cell_rules["rules"]], [r_stop["id"]])

                rect_rules = book.validations(sheet="Sheet1", r1=2, c1=2, r2=4, c2=3)
                self.assertEqual({r["id"] for r in rect_rules["rules"]}, {r_cross["id"], r_name["id"]})

                # 3. POST /validations/choices: inline, truncation, cross-sheet, name, non-list, unvalidated cell.
                ch_inline = book.validation_choices(2, 1, sheet="Sheet1")
                self.assertEqual(ch_inline["rule_id"], r_inline["id"])
                self.assertTrue(ch_inline["show_dropdown"])
                self.assertEqual([c["value"] for c in ch_inline["choices"]], ["Open", "Closed", "Pending", "Escalated"])
                self.assertFalse(ch_inline["truncated"])
                self.assertIsNone(ch_inline["source_error"])

                ch_trunc = book.validation_choices(2, 1, sheet="Sheet1", limit=2)
                self.assertEqual([c["value"] for c in ch_trunc["choices"]], ["Open", "Closed"])
                self.assertTrue(ch_trunc["truncated"])

                ch_cross = book.validation_choices(2, 2, sheet="Sheet1")
                self.assertEqual(ch_cross["rule_id"], r_cross["id"])
                self.assertEqual([c["value"] for c in ch_cross["choices"]], ["Alpha", "Beta", "Gamma", "Delta"])

                ch_name = book.validation_choices(2, 3, sheet="Sheet1")
                self.assertEqual(ch_name["rule_id"], r_name["id"])
                self.assertEqual([c["value"] for c in ch_name["choices"]], ["Alpha", "Beta", "Gamma", "Delta"])

                ch_non_list = book.validation_choices(2, 4, sheet="Sheet1")
                self.assertEqual(ch_non_list["rule_id"], r_stop["id"])
                self.assertEqual(ch_non_list["choices"], [])
                self.assertFalse(ch_non_list["show_dropdown"])

                ch_none = book.validation_choices(1, 1, sheet="Sheet1")
                self.assertIsNone(ch_none["rule_id"])
                self.assertEqual(ch_none["choices"], [])

                # 4. Enforcement: 422 VALIDATION_FAILED (stop) + atomic rollback + durable replay; warning receipt.
                op_fail = f"stop-{uuid.uuid4()}"
                with self.assertRaises(APIError) as exc:
                    book.apply("edit", "Sheet1", operation_id=op_fail, cells=[
                        {"row": 1, "col": 1, "source": "ShouldRollback"},
                        {"row": 2, "col": 4, "source": "999"},
                    ])
                self.assertEqual(exc.exception.status, 422)
                self.assertEqual(exc.exception.body["code"], "VALIDATION_FAILED")
                self.assertEqual(exc.exception.body["outcome"], "rolled_back")
                self.assertEqual(exc.exception.violation_count, 1)
                self.assertEqual(len(exc.exception.validation_errors), 1)
                self.assertEqual(exc.exception.validation_errors[0]["rule_id"], r_stop["id"])
                self.assertEqual(exc.exception.validation_errors[0]["reason"], "out_of_range")
                # Atomic rollback: A1 was not written.
                self.assertEqual(book.read(r1=1, c1=1, r2=1, c2=1)["cells"], [])
                # Durable outcome preserves 422 validation_errors.
                durable = book.outcome(op_fail)
                self.assertEqual(durable["code"], "VALIDATION_FAILED")
                self.assertEqual(durable["http_status"], 422)
                self.assertEqual(durable["violation_count"], 1)

                # Warning & information rules commit and attach validation_warnings + validation_warning_count.
                warn_receipt = book.apply("edit", "Sheet1", cells=[
                    {"row": 2, "col": 5, "source": "25.5"},
                    {"row": 3, "col": 5, "source": "99.9"},
                ])
                self.assertEqual(warn_receipt["outcome"], "committed")
                self.assertEqual(warn_receipt["validation_warning_count"], 2)
                self.assertEqual(len(warn_receipt["validation_warnings"]), 2)
                self.assertEqual(warn_receipt["validation_warnings"][0]["error_style"], "warning")

                info_receipt = book.apply("edit", "Lists", cells=[{"row": 1, "col": 2, "source": "TooLongText"}])
                self.assertEqual(info_receipt["outcome"], "committed")
                self.assertEqual(info_receipt["validation_warning_count"], 1)
                self.assertEqual(info_receipt["validation_warnings"][0]["error_style"], "information")

                # 5. Audit pagination + filters (sheet, rect, rule_id).
                all_viols = []
                cursor = None
                pages = 0
                while True:
                    page = book.audit_validations(limit=1, after=cursor)
                    pages += 1
                    all_viols.extend(page["violations"])
                    if not page["has_more"]:
                        self.assertIsNone(page["next_cursor"])
                        break
                    self.assertIsNotNone(page["next_cursor"])
                    cursor = page["next_cursor"]
                # 2 warning violations on Sheet1 (E2, E3) + 1 info violation on Lists (B1) = 3 total.
                self.assertEqual(len(all_viols), 3)
                self.assertGreaterEqual(pages, 3)

                by_rule = book.audit_validations(sheet="Sheet1", rule_id=r_warn["id"])
                self.assertEqual([(v["row"], v["col"]) for v in by_rule["violations"]], [(2, 5), (3, 5)])

                by_rect = book.audit_validations(sheet="Sheet1", r1=3, c1=5, r2=3, c2=5)
                self.assertEqual([(v["row"], v["col"]) for v in by_rect["violations"]], [(3, 5)])

                # 6. Delete by rule_id and by rect (with partial carving).
                del_by_id = book.delete_validation(sheet="Lists", rule_id=r_lists_rule["id"])
                self.assertEqual(del_by_id["deleted"], 1)
                self.assertEqual(book.validations(sheet="Lists")["rules"], [])

                # Carve row 2..3 out of r_stop (2..6, col 4) -> leaves 4..6, col 4.
                carved = book.delete_validation(sheet="Sheet1", r1=2, c1=4, r2=3, c2=4)
                self.assertEqual(carved["deleted"], 0)
                self.assertTrue(carved["cleared_range"])
                rem = book.validations(sheet="Sheet1", row=4, col=4)["rules"]
                self.assertEqual(len(rem), 1)
                self.assertEqual(rem[0]["ranges"], [[4, 4, 6, 4]])

                # 7. STALE_STATE (409) on all 3 read endpoints.
                stale_state = book.state
                book.delete_validation(sheet="Sheet1", rule_id=r_stop["id"])
                for suffix, extra in (
                    ("/validations", {}),
                    ("/validations/choices", {"sheet": "Sheet1", "row": 2, "col": 1}),
                    ("/validations/audit", {}),
                ):
                    with self.assertRaises(APIError, msg=suffix) as exc:
                        client.request(book.base + suffix, {"expected_state": stale_state, **extra})
                    self.assertEqual(exc.exception.status, 409, suffix)
                    self.assertEqual(exc.exception.body["code"], "STALE_STATE", suffix)

                # 8. 401 UNAUTHORIZED, 400 INVALID_JSON, unknown fields, and invalid args.
                for suffix in ("/validations", "/validations/choices", "/validations/audit"):
                    req_unauth = Request(
                        client.url + book.base + suffix,
                        data=json.dumps({"expected_state": book.state}).encode(),
                        headers={"Authorization": "Bearer wrong-token", "Content-Type": "application/json"},
                    )
                    with self.assertRaises(HTTPError) as http_err:
                        client._opener.open(req_unauth, timeout=10)
                    with closing(http_err.exception) as err_resp:
                        self.assertEqual(err_resp.code, 401)
                        self.assertEqual(json.load(err_resp)["code"], "UNAUTHORIZED")

                    req_arr = Request(
                        client.url + book.base + suffix,
                        data=b"[]",
                        headers={"Authorization": "Bearer " + client.token, "Content-Type": "application/json"},
                    )
                    with self.assertRaises(HTTPError) as http_err:
                        client._opener.open(req_arr, timeout=10)
                    with closing(http_err.exception) as err_resp:
                        self.assertEqual(err_resp.code, 400)
                        self.assertEqual(json.load(err_resp)["code"], "INVALID_JSON")

                bad_requests = (
                    ("/validations", {}),
                    ("/validations", {"expected_state": book.state, "extra_field": 1}),
                    ("/validations", {"expected_state": book.state, "row": 1}),
                    ("/validations", {"expected_state": book.state, "r1": 1, "c1": 1}),
                    ("/validations", {"expected_state": book.state, "row": 1, "col": 1, "r1": 1, "c1": 1, "r2": 2, "c2": 2}),
                    ("/validations/choices", {"expected_state": book.state, "row": 2, "col": 1, "extra": True}),
                    ("/validations/choices", {"expected_state": book.state, "row": 2, "col": 1, "limit": 0}),
                    ("/validations/choices", {"expected_state": book.state, "row": 2, "col": 1, "limit": 1001}),
                    ("/validations/choices", {"expected_state": book.state, "row": 2}),
                    ("/validations/audit", {"expected_state": book.state, "unknown": 1}),
                    ("/validations/audit", {"expected_state": book.state, "rule_id": "not-a-uuid"}),
                    ("/validations/audit", {"expected_state": book.state, "limit": 1001}),
                    ("/validations/audit", {"expected_state": book.state, "after": {"sheet_id": "bad", "row": 1, "col": 1}}),
                    ("/validations/audit", {"expected_state": book.state, "r1": 1, "c1": 1}),
                )
                for suffix, payload in bad_requests:
                    with self.assertRaises(APIError, msg=(suffix, payload)) as exc:
                        client.request(book.base + suffix, payload)
                    self.assertEqual(exc.exception.status, 400, (suffix, payload))
                    self.assertEqual(exc.exception.body["code"], "INVALID_ARGUMENT", (suffix, payload))

                # Unknown field on validation_set / validation_delete operations.
                for bad_op in (
                    {
                        "action": "validation_set",
                        "operation_id": str(uuid.uuid4()),
                        "expected_state": book.state,
                        "sheet": "Sheet1",
                        "ranges": [[1, 1, 1, 1]],
                        "type": "any",
                        "bogus": 1,
                    },
                    {
                        "action": "validation_delete",
                        "operation_id": str(uuid.uuid4()),
                        "expected_state": book.state,
                        "sheet": "Sheet1",
                        "r1": 1, "c1": 1, "r2": 1, "c2": 1,
                        "bogus": 1,
                    },
                ):
                    with self.assertRaises(APIError, msg=bad_op) as exc:
                        client.request(book.base + "/operations", bad_op)
                    self.assertEqual(exc.exception.status, 400)
                    self.assertEqual(exc.exception.body["code"], "INVALID_ARGUMENT")

            # Direct-SQLite invalid write detected by audit_validations on reopen.
            with client.open(self.path) as book:
                book.set_validation(
                    [[1, 6, 3, 6]],
                    "whole",
                    operator="between",
                    formula1="10",
                    formula2="20",
                    error_style="stop",
                )
            with closing(sqlite3.connect(self.path)) as direct:
                sid = direct.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
                direct.execute(
                    "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 6, '999', 'number', '{}')",
                    (sid,),
                )
                direct.commit()
            with client.open(self.path) as book:
                audit = book.audit_validations(sheet="Sheet1", r1=1, c1=6, r2=3, c2=6)
                self.assertEqual(len(audit["violations"]), 1)
                self.assertEqual(audit["violations"][0]["row"], 1)
                self.assertEqual(audit["violations"][0]["col"], 6)
                self.assertEqual(audit["violations"][0]["value"], 999)
                self.assertEqual(audit["violations"][0]["reason"], "out_of_range")

    def test_stored_calculation_wait_and_409_calculation_pending(self):
        """Choices and audit wait for stored calculations, reuse StoreCalculator when current,
        and return 409 CALCULATION_PENDING with calculation_status when blocked past deadline."""
        service = Service(0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            with client.open(self.path, create=True) as book:
                engine_book = next(iter(service.workbooks.values()))
                book.apply("edit", "Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "10"},
                    {"row": 2, "col": 1, "source": "=A1*2"},   # 20 -> list source cell
                    {"row": 3, "col": 1, "source": "=A1*5"},   # 50 -> validated formula cell
                ])
                # Inline list rule (no formulas) on C1, range-formula list on C2, whole-number rule on A3.
                book.set_validation([[1, 3, 1, 3]], "list", formula1="Yes,No")
                book.set_validation([[2, 3, 2, 3]], "list", formula1="=$A$2:$A$2")
                book.set_validation([[3, 1, 3, 1]], "whole", operator="between", formula1="0", formula2="100")

                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
                # When current, choices and audit succeed cleanly using stored results.
                ch_ok = book.validation_choices(2, 3, sheet="Sheet1")
                self.assertEqual([c["value"] for c in ch_ok["choices"]], [20])
                aud_ok = book.audit_validations(sheet="Sheet1")
                self.assertEqual(aud_ok["violations"], [])

                # Block calculation worker, edit A1 -> 30 so A2 (=60) and A3 (=150, invalid!) are pending.
                release = threading.Event()
                orig_rect = calculation_worker.evaluate_rectangle
                orig_page = calculation_worker.evaluate_page

                def slow_rect(*args, **kwargs):
                    while not release.is_set() and not engine_book.worker.stopped.is_set():
                        release.wait(timeout=0.05)
                    return orig_rect(*args, **kwargs)

                def slow_page(*args, **kwargs):
                    while not release.is_set() and not engine_book.worker.stopped.is_set():
                        release.wait(timeout=0.05)
                    return orig_page(*args, **kwargs)

                from datahorizon.calculation_wait import wait_and_pin as real_wait_and_pin

                def fast_wait_and_pin(b, scope=None, *, deadline, **kw):
                    return real_wait_and_pin(b, scope, deadline=min(deadline, time.monotonic() + 0.08), **kw)

                with (
                    patch.object(calculation_worker, "evaluate_rectangle", side_effect=slow_rect),
                    patch.object(calculation_worker, "evaluate_page", side_effect=slow_page),
                ):
                    try:
                        book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 1, "source": "30"}])
                        with patch("datahorizon.calculation_wait.wait_and_pin", side_effect=fast_wait_and_pin):
                            # Inline list on C1 has empty calc scope -> succeeds without blocking!
                            ch_inline = book.validation_choices(1, 3, sheet="Sheet1")
                            self.assertEqual([c["value"] for c in ch_inline["choices"]], ["Yes", "No"])

                            # Range-formula list on C2 depends on pending A2 -> 409 CALCULATION_PENDING.
                            with self.assertRaises(APIError) as exc_ch:
                                book.validation_choices(2, 3, sheet="Sheet1")
                            self.assertEqual(exc_ch.exception.status, 409)
                            self.assertEqual(exc_ch.exception.body["code"], "CALCULATION_PENDING")
                            self.assertIn("calculation_status", exc_ch.exception.body)
                            self.assertGreaterEqual(exc_ch.exception.body["calculation_status"]["pending_count"], 1)

                            # Audit covering pending formula A3 -> 409 CALCULATION_PENDING.
                            with self.assertRaises(APIError) as exc_aud:
                                book.audit_validations(sheet="Sheet1")
                            self.assertEqual(exc_aud.exception.status, 409)
                            self.assertEqual(exc_aud.exception.body["code"], "CALCULATION_PENDING")
                            self.assertIn("calculation_status", exc_aud.exception.body)
                            self.assertGreaterEqual(exc_aud.exception.body["calculation_status"]["pending_count"], 1)
                    finally:
                        release.set()

                # Once worker finishes, choices reflects 60 and audit detects A3 = 150 > 100!
                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
                ch_after = book.validation_choices(2, 3, sheet="Sheet1")
                self.assertEqual([c["value"] for c in ch_after["choices"]], [60])
                aud_after = book.audit_validations(sheet="Sheet1")
                self.assertEqual(len(aud_after["violations"]), 1)
                self.assertEqual(aud_after["violations"][0]["row"], 3)
                self.assertEqual(aud_after["violations"][0]["col"], 1)
                self.assertEqual(aud_after["violations"][0]["value"], 150)
        finally:
            service.shutdown()
            thread.join(timeout=5)
            service.server_close()

    def test_readonly_workbook_allows_validation_reads_and_rejects_writes(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.set_validation([[1, 1, 3, 1]], "list", formula1="Red,Green,Blue")
                book.set_validation([[1, 2, 3, 2]], "whole", operator="between", formula1="1", formula2="5", error_style="warning")
                book.apply("edit", cells=[{"row": 1, "col": 2, "source": "99"}])

            with client.open(self.path, readonly=True) as ro_book:
                # All 3 read endpoints succeed on read-only handles.
                self.assertEqual(len(ro_book.validations(sheet="Sheet1")["rules"]), 2)
                self.assertEqual([c["value"] for c in ro_book.validation_choices(1, 1)["choices"]], ["Red", "Green", "Blue"])
                self.assertEqual(len(ro_book.audit_validations(sheet="Sheet1")["violations"]), 1)

                # SDK write methods reject with READ_ONLY (403).
                with self.assertRaises(APIError) as exc:
                    ro_book.set_validation([[1, 3, 1, 3]], "any")
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(exc.exception.body["code"], "READ_ONLY")

                with self.assertRaises(APIError) as exc:
                    ro_book.delete_validation(r1=1, c1=1, r2=1, c2=1)
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(exc.exception.body["code"], "READ_ONLY")

                # Raw REST write also rejects with READ_ONLY (403).
                with self.assertRaises(APIError) as exc:
                    client.request(
                        ro_book.base + "/operations",
                        {
                            "action": "validation_set",
                            "operation_id": str(uuid.uuid4()),
                            "expected_state": ro_book.state,
                            "sheet": "Sheet1",
                            "ranges": [[1, 3, 1, 3]],
                            "type": "any",
                        },
                    )
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(exc.exception.body["code"], "READ_ONLY")

    def test_cli_parity_for_all_validation_subcommands(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", cells=[
                    {"row": 1, "col": 4, "source": "East"},
                    {"row": 2, "col": 4, "source": "West"},
                    {"row": 3, "col": 4, "source": "North"},
                ])

            # 1. validation-set via flags (whole stop, list range, decimal warning) and via --json-stdin.
            r_stop = self._run_cli(
                "validation-set",
                "--sheet", "Sheet1",
                "--range", "A2:A5",
                "--type", "whole",
                "--operator", "between",
                "--formula1", "1",
                "--formula2", "10",
                "--error-style", "stop",
                "--error-title", "Range Error",
                "--error", "Must be 1..10",
                client=client,
            )["validation"]
            self.assertEqual(r_stop["ranges"], [[2, 1, 5, 1]])

            r_list = self._run_cli(
                "validation-set",
                "--range", "B2:B5",
                "--type", "list",
                "--formula1", "=$D$1:$D$3",
                client=client,
            )["validation"]
            self.assertEqual(r_list["type"], "list")

            stdin_payload = json.dumps({
                "sheet": "Sheet1",
                "ranges": [[2, 3, 5, 3]],
                "type": "decimal",
                "operator": "less_than_or_equal",
                "formula1": "50",
                "error_style": "warning",
                "error_title": "Soft Cap",
                "error": "Above 50",
            })
            r_warn = self._run_cli(
                "validation-set", "--json-stdin",
                client=client,
                stdin_text=stdin_payload,
            )["validation"]
            self.assertEqual(r_warn["error_style"], "warning")

            # 2. validations listing filters (--sheet, --cell, --range).
            all_v = self._run_cli("validations", "--sheet", "Sheet1", client=client)
            self.assertEqual(len(all_v["rules"]), 3)
            cell_v = self._run_cli("validations", "--sheet", "Sheet1", "--cell", "A3", client=client)
            self.assertEqual([r["id"] for r in cell_v["rules"]], [r_stop["id"]])
            rect_v = self._run_cli("validations", "--sheet", "Sheet1", "--range", "B2:C2", client=client)
            self.assertEqual({r["id"] for r in rect_v["rules"]}, {r_list["id"], r_warn["id"]})

            # 3. validation-choices with --limit.
            ch_all = self._run_cli("validation-choices", "B2", "--sheet", "Sheet1", client=client)
            self.assertEqual([c["value"] for c in ch_all["choices"]], ["East", "West", "North"])
            ch_lim = self._run_cli("validation-choices", "B2", "--limit", "2", client=client)
            self.assertEqual([c["value"] for c in ch_lim["choices"]], ["East", "West"])
            self.assertTrue(ch_lim["truncated"])

            # 4. Enforcement parity via CLI `set`: stop fails with VALIDATION_FAILED JSON on stderr; warning commits with validation_warnings.
            stop_err = self._run_cli("set", "A2", "99", client=client, expect_ok=False)
            self.assertEqual(stop_err["code"], "VALIDATION_FAILED")
            self.assertEqual(stop_err["violation_count"], 1)
            self.assertEqual(stop_err["validation_errors"][0]["rule_id"], r_stop["id"])

            warn_ok = self._run_cli("set", "C2", "75", client=client)
            self.assertEqual(warn_ok["outcome"], "committed")
            self.assertEqual(warn_ok["validation_warning_count"], 1)
            self.assertEqual(warn_ok["validation_warnings"][0]["rule_id"], r_warn["id"])

            self._run_cli("set", "C3", "85", client=client)

            # 5. validation-audit with --limit & --after pagination and --rule-id / --range filters.
            p1 = self._run_cli("validation-audit", "--sheet", "Sheet1", "--limit", "1", client=client)
            self.assertEqual(len(p1["violations"]), 1)
            self.assertTrue(p1["has_more"])
            p2 = self._run_cli(
                "validation-audit", "--sheet", "Sheet1", "--limit", "10",
                "--after", json.dumps(p1["next_cursor"]),
                client=client,
            )
            self.assertEqual(len(p1["violations"]) + len(p2["violations"]), 2)
            self.assertFalse(p2["has_more"])

            aud_filtered = self._run_cli(
                "validation-audit", "--sheet", "Sheet1", "--rule-id", r_warn["id"], "--range", "C3",
                client=client,
            )
            self.assertEqual([(v["row"], v["col"]) for v in aud_filtered["violations"]], [(3, 3)])

            # 6. validation-delete by --rule-id and by --range.
            d1 = self._run_cli("validation-delete", "--sheet", "Sheet1", "--rule-id", r_stop["id"], client=client)
            self.assertEqual(d1["deleted"], 1)
            d2 = self._run_cli("validation-delete", "--sheet", "Sheet1", "--range", "C2:C5", client=client)
            self.assertEqual(d2["deleted"], 1)
            self.assertTrue(d2["cleared_range"])

            # Read-only CLI: reads succeed, writes fail with READ_ONLY.
            self._run_cli("validations", client=client, readonly=True)
            self._run_cli("validation-choices", "B2", client=client, readonly=True)
            self._run_cli("validation-audit", client=client, readonly=True)
            ro_err = self._run_cli(
                "validation-set", "--range", "A1", "--type", "any",
                client=client, readonly=True, expect_ok=False,
            )
            self.assertEqual(ro_err["code"], "READ_ONLY")

        # Local-file mode (client=None) auto-readonly check on 0444 file for all 3 read subcommands.
        os.chmod(self.path, 0o444)
        self.addCleanup(lambda: os.chmod(self.path, 0o644) if self.path.exists() else None)
        local_rules = self._run_cli("validations", client=None)
        self.assertEqual(len(local_rules["rules"]), 1)
        local_ch = self._run_cli("validation-choices", "B2", client=None)
        self.assertEqual([c["value"] for c in local_ch["choices"]], ["East", "West", "North"])
        local_aud = self._run_cli("validation-audit", client=None)
        self.assertEqual(local_aud["violations"], [])


if __name__ == "__main__":
    unittest.main()
