# SPDX-License-Identifier: GPL-3.0-only
"""REST, OpenAPI, Python SDK, and Managed CLI parity tests for Increment 5 (Native Format v14 Cell Attachments)."""

import ast
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request
import uuid

from datahorizon import attachments
from datahorizon.client import APIError, LocalService, WorkbookClient
from datahorizon.engine import Workbook
from datahorizon.service import CAPABILITIES, openapi
import datahorizon.cli as cli

try:
    from jsonschema import ValidationError
    from openapi_schema_validator import OAS30Validator
    from openapi_spec_validator import validate as validate_openapi
except ImportError:
    ValidationError = None
    OAS30Validator = None
    validate_openapi = None


ATTACHMENT_ACTIONS = (
    "hyperlink_set",
    "hyperlink_delete",
    "comment_add",
    "comment_edit",
    "comment_delete",
    "comment_resolve",
    "rich_text_set",
    "rich_text_clear",
)


class AttachmentsOpenAPITests(unittest.TestCase):
    def test_capabilities_advertise_v14_attachments(self):
        self.assertGreaterEqual(CAPABILITIES["format_version"], 14)
        self.assertIn(14, CAPABILITIES["supported_format_versions"])
        for flag in ("cell_attachments", "hyperlinks", "comments", "rich_text"):
            self.assertIs(CAPABILITIES[flag], True, flag)
        self.assertEqual(CAPABILITIES["max_attachments_per_sheet"], 65_536)
        self.assertEqual(CAPABILITIES["max_attachments_per_workbook"], 100_000)
        for op in ATTACHMENT_ACTIONS:
            self.assertIn(op, CAPABILITIES["operations"])

    def test_openapi_documents_v14_schemas_routes_and_examples(self):
        spec = openapi()
        if validate_openapi is not None:
            validate_openapi(spec)

        paths = spec["paths"]
        self.assertIn("/v1/workbooks/{workbook}/attachments", paths)
        att_post = paths["/v1/workbooks/{workbook}/attachments"]["post"]
        self.assertEqual(
            att_post["requestBody"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/AttachmentsReadRequest",
        )
        self.assertEqual(
            att_post["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/AttachmentsPage",
        )

        schemas = spec["components"]["schemas"]
        for name in (
            "Hyperlink",
            "CommentEntry",
            "CommentThread",
            "CommentPreview",
            "RichTextRunStyle",
            "RichTextRun",
            "RichText",
            "AttachmentCursor",
            "AttachmentItem",
            "AttachmentsReadRequest",
            "AttachmentsPage",
            "HyperlinkSetOperation",
            "HyperlinkDeleteOperation",
            "CommentAddOperation",
            "CommentEditOperation",
            "CommentDeleteOperation",
            "CommentResolveOperation",
            "RichTextSetOperation",
            "RichTextClearOperation",
        ):
            self.assertIn(name, schemas, name)

        # RichTextRunStyle exposes exactly the 8 allowed v11 character font keys.
        self.assertEqual(
            set(schemas["RichTextRunStyle"]["properties"]),
            attachments.RICH_TEXT_STYLE_KEYS,
        )
        self.assertIs(schemas["RichTextRunStyle"]["additionalProperties"], False)

        # ClipboardCell documents optional inline attachment fields.
        cell_props = schemas["ClipboardCell"]["properties"]
        for field in ("hyperlink", "comment", "rich_text"):
            self.assertIn(field, cell_props, field)

        # Receipt documents rich_text_cleared and attachment result fields.
        receipt_props = schemas["Receipt"]["properties"]
        for field in ("rich_text_cleared", "hyperlink", "comment", "entry", "rich_text", "deleted"):
            self.assertIn(field, receipt_props, field)

        # OperationRequest discriminator & oneOf align with CAPABILITIES["operations"].
        op_req = schemas["OperationRequest"]
        mapping = op_req["discriminator"]["mapping"]
        self.assertEqual(set(mapping), set(CAPABILITIES["operations"]))
        self.assertEqual({item["$ref"] for item in op_req["oneOf"]}, set(mapping.values()))

        # All 8 attachment operation schemas enforce additionalProperties=False and valid examples.
        for action in ATTACHMENT_ACTIONS:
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

        # Single-cell vs rectangle oneOf constraints on delete/clear operations (mutually exclusive).
        expected_choice = [
            {
                "required": ["row", "col"],
                "not": {"anyOf": [{"required": ["r1"]}, {"required": ["c1"]}, {"required": ["r2"]}, {"required": ["c2"]}]},
            },
            {
                "required": ["r1", "c1", "r2", "c2"],
                "not": {"anyOf": [{"required": ["row"]}, {"required": ["col"]}]},
            },
        ]
        self.assertEqual(schemas["HyperlinkDeleteOperation"]["oneOf"], expected_choice)
        self.assertEqual(schemas["RichTextClearOperation"]["oneOf"], expected_choice)
        self.assertIs(schemas["HyperlinkSetOperation"]["properties"]["write_display_if_blank"]["nullable"], True)

        # NativeInspection documents checked_attachments and attachment_kind.
        ni_inputs = schemas["NativeInspection"]["properties"]["inputs"]["properties"]
        self.assertIn("checked_attachments", ni_inputs)
        self.assertIn("attachment_kind", ni_inputs["issues"]["items"]["properties"])

        # Validate examples and mixed-coordinate rejection under OAS30Validator when installed.
        if OAS30Validator is not None:
            for name in ("AttachmentsReadRequest", "AttachmentsPage", "Hyperlink", "CommentThread", "CommentPreview", "RichText"):
                OAS30Validator({**schemas[name], "components": spec["components"]}).validate(schemas[name]["example"])
            for op_name, action_name in (
                ("HyperlinkDeleteOperation", "hyperlink_delete"),
                ("RichTextClearOperation", "rich_text_clear"),
            ):
                validator = OAS30Validator({**schemas[op_name], "components": spec["components"]})
                validator.validate({
                    "operation_id": "op-1",
                    "expected_state": "s1",
                    "action": action_name,
                    "sheet": "Sheet1",
                    "r1": 1, "c1": 1, "r2": 2, "c2": 2,
                })
                for bad in (
                    {"operation_id": "op-2", "expected_state": "s1", "action": action_name, "row": 1, "col": 1, "r1": 1},
                    {"operation_id": "op-3", "expected_state": "s1", "action": action_name, "r1": 1, "c1": 1, "r2": 2, "c2": 2, "row": 1},
                    {"operation_id": "op-4", "expected_state": "s1", "action": action_name},
                ):
                    with self.assertRaises(ValidationError, msg=(op_name, bad)):
                        validator.validate(bad)

    def test_openapi_attachment_examples_execute_against_engine(self):
        spec = openapi()
        schemas = spec["components"]["schemas"]
        mapping = schemas["OperationRequest"]["discriminator"]["mapping"]

        with tempfile.TemporaryDirectory() as temp:
            book = Workbook(Path(temp) / "examples.dhwb", create=True)
            self.addCleanup(book.close)

            comment_entry_id = None
            order = (
                "hyperlink_set",
                "hyperlink_delete",
                "comment_add",
                "comment_edit",
                "comment_resolve",
                "comment_delete",
                "rich_text_set",
                "rich_text_clear",
            )
            for action in order:
                schema = schemas[mapping[action].rsplit("/", 1)[-1]]
                request = {**schema["example"], "operation_id": f"ex-{action}", "expected_state": book.state()}
                if action == "comment_edit":
                    request["entry_id"] = comment_entry_id
                receipt = book.mutate(request)
                self.assertEqual(receipt["outcome"], "committed", action)
                if action == "comment_add":
                    comment_entry_id = receipt["entry"]["id"]

            # Verify list_attachments works against AttachmentsReadRequest example shape.
            req = {**schemas["AttachmentsReadRequest"]["example"], "expected_state": book.state()}
            page = attachments.list_attachments(book, req)
            self.assertEqual(page["items"], [])
            self.assertFalse(page["has_more"])
            self.assertIsNone(page["next_cursor"])

    def test_cli_prevalidation_rejects_bad_arguments_without_service(self):
        cases = (
            (["book.dhwb", "hyperlink-set", "NOTACELL", "https://example.com"], "INVALID_ADDRESS"),
            (["book.dhwb", "hyperlink-delete", "B2:A1"], "CLIENT_ERROR"),
            (["book.dhwb", "rich-text-set", "A1", "--runs", "not-json"], "CLIENT_ERROR"),
            (["book.dhwb", "rich-text-set", "A1", "--runs", '{"not": "a list"}'], "CLIENT_ERROR"),
            (["book.dhwb", "rich-text-set", "A1", "--runs", '[{"start":0,"end":1,"style":{"font_size":NaN}}]'], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--after", "[]"], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--after", '{"sheet_id":"x","row":1,"col":Infinity,"kind":"hyperlink"}'], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--sheet", "Sheet1", "--range", "Z9:A1"], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--sheet", "Sheet1", "--range", ""], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--range", "A1:B2"], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--resolved", "--kind", "hyperlink"], "CLIENT_ERROR"),
            (["book.dhwb", "attachments", "--unresolved", "--kind", "rich_text"], "CLIENT_ERROR"),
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
            ["book.dhwb", "attachments", "--resolved", "--unresolved"],
            ["book.dhwb", "comment-resolve", "A1", "--resolved", "--reopen"],
        ):
            stderr = io.StringIO()
            with patch.object(sys, "argv", ["datahorizon", *argv]), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as raised:
                    cli.main()
            self.assertEqual(raised.exception.code, 2, argv)

    def test_sdk_local_validation_operation_id_created_at_and_preview_forwarding(self):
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
                return {"state": "state-1", "items": [], "has_more": False, "next_cursor": None}

        book = WorkbookClient(StubClient(), {"id": "wb1", "state": "state-1", "readonly": False})

        # Partial coordinate errors rejected locally before hitting service.
        with self.assertRaises(ValueError):
            book.attachments(sheet="Sheet1", r1=1, c1=1)
        with self.assertRaises(ValueError):
            book.delete_hyperlink(1, 1, r2=2)
        with self.assertRaises(ValueError):
            book.clear_rich_text(1, 1, c2=2)
        self.assertEqual(recorded, [])

        # operation_id forwarding across all 8 write methods + created_at on add_comment.
        book.set_hyperlink(1, 1, "https://example.com/", operation_id="op-hl-set")
        book.delete_hyperlink(1, 1, operation_id="op-hl-del")
        book.add_comment(1, 1, "Hi", author="A", created_at="2026-12-09T12:00:00Z", operation_id="op-cm-add")
        book.edit_comment(1, 1, "11111111-2222-4333-8444-555555555555", "Yo", operation_id="op-cm-edit")
        book.delete_comment(1, 1, operation_id="op-cm-del")
        book.resolve_comment(1, 1, resolved=False, operation_id="op-cm-res")
        book.set_rich_text(1, 1, [{"start": 0, "end": 1, "style": {"bold": True}}], operation_id="op-rt-set")
        book.clear_rich_text(1, 1, operation_id="op-rt-clr")

        sent_ops = [(b["action"], b["operation_id"]) for _, b in recorded]
        self.assertEqual(sent_ops, [
            ("hyperlink_set", "op-hl-set"),
            ("hyperlink_delete", "op-hl-del"),
            ("comment_add", "op-cm-add"),
            ("comment_edit", "op-cm-edit"),
            ("comment_delete", "op-cm-del"),
            ("comment_resolve", "op-cm-res"),
            ("rich_text_set", "op-rt-set"),
            ("rich_text_clear", "op-rt-clr"),
        ])
        self.assertEqual(recorded[2][1]["created_at"], "2026-12-09T12:00:00Z")

        # read(..., preview=...) forwards non-False values verbatim (not coerced to True).
        recorded.clear()
        book.read(preview="yes")
        self.assertEqual(recorded[0][1]["preview"], "yes")
        book.read(preview=False)
        self.assertNotIn("preview", recorded[1][1])

    def test_attachments_api_uses_only_stdlib_and_internal_imports(self):
        src = Path(__file__).resolve().parents[1] / "service" / "datahorizon" / "attachments_api.py"
        text = src.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# SPDX-License-Identifier: GPL-3.0-only"))
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertIn(top, sys.stdlib_module_names, top)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                self.assertIn(top, sys.stdlib_module_names, top)


class AttachmentsRestSdkCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "attachments_api.dhwb"

    def _run_cli(self, *args, client=None, expect_ok=True, readonly=False):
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
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
        if expect_ok:
            self.assertEqual(proc.returncode, 0, f"CLI failed: {proc.stderr}\n{proc.stdout}")
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0, f"Expected CLI failure, got stdout={proc.stdout}")
        return json.loads(proc.stderr)

    def test_rest_sdk_attachments_crud_pagination_and_range_delivery(self):
        with LocalService() as client:
            caps = client.capabilities()
            self.assertGreaterEqual(caps["format_version"], 14)
            self.assertIn(14, caps["supported_format_versions"])
            self.assertIs(caps["cell_attachments"], True)
            self.assertEqual(caps["max_attachments_per_sheet"], 65_536)
            self.assertEqual(caps["max_attachments_per_workbook"], 100_000)

            # Unknown workbook handle -> 404.
            with self.assertRaises(APIError) as exc:
                client.request("/v1/workbooks/no-such-handle/attachments", {"expected_state": "any"})
            self.assertEqual(exc.exception.status, 404)
            self.assertEqual(exc.exception.body["code"], "NOT_FOUND")

            with client.open(self.path, create=True) as book:
                book.apply("sheet_add", name="Notes")

                # 1. Hyperlinks: write_display_if_blank, unsafe scheme rejection, rectangular delete.
                hl_res = book.set_hyperlink(
                    1, 1, "https://example.com/docs",
                    display="Docs",
                    tooltip="Open docs",
                    write_display_if_blank=True,
                )
                self.assertEqual(hl_res["hyperlink"]["target_kind"], "url")
                cell_a1 = book.read(r1=1, c1=1, r2=1, c2=1)["cells"][0]
                self.assertEqual(cell_a1["value"], "Docs")
                self.assertEqual(cell_a1["hyperlink"]["tooltip"], "Open docs")

                # Blank cell hyperlink (write_display_if_blank=False) still appears as sparse blank cell in /range.
                book.set_hyperlink(1, 2, "Notes!A1", target_kind="location")
                book.set_hyperlink(1, 3, "mailto:team@example.com")
                row1 = book.read(r1=1, c1=1, r2=1, c2=3)["cells"]
                self.assertEqual(len(row1), 3)
                self.assertEqual(row1[1]["kind"], "blank")
                self.assertEqual(row1[1]["hyperlink"]["target"], "Notes!A1")

                # Unsafe URI scheme rejected with 400 INVALID_HYPERLINK.
                with self.assertRaises(APIError) as exc:
                    book.set_hyperlink(2, 1, "javascript:alert(1)")
                self.assertEqual(exc.exception.status, 400)
                self.assertEqual(exc.exception.body["code"], "INVALID_HYPERLINK")

                # Rectangular hyperlink delete clears B1:C1 without touching A1.
                del_hl = book.delete_hyperlink(1, 2, r2=1, c2=3)
                self.assertEqual(del_hl["deleted"], 2)
                self.assertEqual(len(book.attachments(sheet="Sheet1", kind="hyperlink")["items"]), 1)

                # 2. Comments: add, reply, edit, resolve/reopen, delete entry, delete thread.
                with self.assertRaises(APIError) as exc:
                    book.add_comment(3, 1, "Orphan reply", reply=True)
                self.assertEqual(exc.exception.status, 404)
                self.assertEqual(exc.exception.body["code"], "COMMENT_NOT_FOUND")

                long_note = "A" * 200
                c1 = book.add_comment(3, 1, long_note, author="Alice")
                e1 = c1["entry"]["id"]
                c2 = book.add_comment(3, 1, "Follow-up reply", author="Bob", reply=True)
                e2 = c2["entry"]["id"]
                edited = book.edit_comment(3, 1, e2, "Updated follow-up")
                self.assertIsNotNone(edited["entry"]["updated_at"])
                self.assertEqual(edited["entry"]["text"], "Updated follow-up")

                # /range preview=True returns compact CommentPreview on blank cell with comment.
                preview_cell = book.read(r1=3, c1=1, r2=3, c2=1, preview=True)["cells"][0]
                self.assertEqual(preview_cell["kind"], "blank")
                cm_prev = preview_cell["comment"]
                self.assertEqual(cm_prev["entry_count"], 2)
                self.assertFalse(cm_prev["resolved"])
                self.assertEqual(cm_prev["author"], "Alice")
                self.assertTrue(cm_prev["comment_omitted"])
                self.assertLessEqual(len(cm_prev["preview"]), 128)

                # Full /range (preview=False) returns complete CommentThread.
                full_cell = book.read(r1=3, c1=1, r2=3, c2=1)["cells"][0]
                self.assertEqual(len(full_cell["comment"]["entries"]), 2)

                # Resolve & filter by resolved.
                book.add_comment(1, 1, "Second sheet open note", sheet="Notes", author="Carol")
                resolved_res = book.resolve_comment(3, 1, resolved=True)
                self.assertTrue(resolved_res["comment"]["resolved"])

                res_only = book.attachments(resolved=True)["items"]
                unres_only = book.attachments(resolved=False)["items"]
                self.assertEqual([(i["sheet"], i["row"], i["col"]) for i in res_only], [("Sheet1", 3, 1)])
                self.assertEqual([(i["sheet"], i["row"], i["col"]) for i in unres_only], [("Notes", 1, 1)])

                # 3. Rich text: set, edit drops rich text with rich_text_cleared, rectangular clear.
                book.apply("edit", cells=[
                    {"row": 4, "col": 1, "source": "Hello World"},
                    {"row": 4, "col": 2, "source": "Bold Italic"},
                ])
                runs = [
                    {"start": 0, "end": 5, "style": {"bold": True, "text_color": "#1E40AF"}},
                    {"start": 6, "end": 11, "style": {"italic": True, "underline": "single"}},
                ]
                rt_res = book.set_rich_text(4, 1, runs)
                self.assertEqual(len(rt_res["rich_text"]["runs"]), 2)
                book.set_rich_text(4, 2, [{"start": 0, "end": 4, "style": {"bold": True}}])

                # Inline rich_text on /range.
                cell_a4 = book.read(r1=4, c1=1, r2=4, c2=1)["cells"][0]
                self.assertEqual(cell_a4["rich_text"]["runs"][0]["style"]["bold"], True)

                # Edit on A4 drops rich text and reports rich_text_cleared=1 in receipt.
                edit_receipt = book.apply("edit", cells=[{"row": 4, "col": 1, "source": "Changed text"}])
                self.assertEqual(edit_receipt.get("rich_text_cleared"), 1)
                self.assertNotIn("rich_text", book.read(r1=4, c1=1, r2=4, c2=1)["cells"][0])

                # Re-attach rich text on A4 to test pagination & filters across all kinds.
                book.set_rich_text(4, 1, [{"start": 0, "end": 7, "style": {"strike": True}}])

                # 4. POST /v1/workbooks/{id}/attachments filtering + pagination + STALE_STATE (409).
                all_items = []
                cursor = None
                pages = 0
                while True:
                    page = book.attachments(limit=2, after=cursor)
                    pages += 1
                    all_items.extend(page["items"])
                    if not page["has_more"]:
                        self.assertIsNone(page["next_cursor"])
                        break
                    self.assertIsNotNone(page["next_cursor"])
                    cursor = page["next_cursor"]
                # Total attachments: A1 hyperlink, A3 comment, A4 rich_text, B4 rich_text, Notes!A1 comment = 5.
                self.assertEqual(len(all_items), 5)
                self.assertGreaterEqual(pages, 3)

                # Range filter on Sheet1 A4:B4 returns only the 2 rich_text items.
                rect_page = book.attachments(sheet="Sheet1", r1=4, c1=1, r2=4, c2=2)
                self.assertEqual(len(rect_page["items"]), 2)
                self.assertTrue(all(i["kind"] == "rich_text" for i in rect_page["items"]))

                # STALE_STATE (409) check.
                stale_state = book.state
                book.clear_rich_text(4, 1, r2=4, c2=2)
                with self.assertRaises(APIError) as exc:
                    client.request(book.base + "/attachments", {"expected_state": stale_state})
                self.assertEqual(exc.exception.status, 409)
                self.assertEqual(exc.exception.body["code"], "STALE_STATE")

                # 401 UNAUTHORIZED, 400 INVALID_JSON ([]), and 400 INVALID_ARGUMENT on /attachments.
                req_unauth = Request(
                    client.url + book.base + "/attachments",
                    data=json.dumps({"expected_state": book.state}).encode(),
                    headers={"Authorization": "Bearer wrong-token", "Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as http_err:
                    client._opener.open(req_unauth, timeout=10)
                with closing(http_err.exception) as response:
                    self.assertEqual(response.code, 401)
                    self.assertEqual(json.load(response)["code"], "UNAUTHORIZED")

                req_arr = Request(
                    client.url + book.base + "/attachments",
                    data=b"[]",
                    headers={"Authorization": "Bearer " + client.token, "Content-Type": "application/json"},
                )
                with self.assertRaises(HTTPError) as http_err:
                    client._opener.open(req_arr, timeout=10)
                with closing(http_err.exception) as response:
                    self.assertEqual(response.code, 400)
                    self.assertEqual(json.load(response)["code"], "INVALID_JSON")

                for bad_body in (
                    {},
                    {"expected_state": book.state, "unknown_key": 1},
                    {"expected_state": book.state, "kind": "hyperlink", "resolved": True},
                    {"expected_state": book.state, "sheet": "Sheet1", "r1": 1, "c1": 1},
                ):
                    with self.assertRaises(APIError, msg=bad_body) as exc:
                        client.request(book.base + "/attachments", bad_body)
                    self.assertEqual(exc.exception.status, 400, bad_body)
                    self.assertEqual(exc.exception.body["code"], "INVALID_ARGUMENT", bad_body)

                # SDK operation_id idempotent replay & explicit created_at.
                ts = "2026-12-09T09:30:00Z"
                op_id = f"custom-{uuid.uuid4()}"
                cm_ts = book.add_comment(5, 1, "Timestamped", author="Eve", created_at=ts, operation_id=op_id)
                self.assertEqual(cm_ts["operation_id"], op_id)
                self.assertEqual(cm_ts["entry"]["created_at"], ts)

                # Single-entry delete then whole-thread delete.
                d1 = book.delete_comment(3, 1, entry_id=e1)
                self.assertTrue(d1["deleted"])
                self.assertEqual(len(d1["comment"]["entries"]), 1)
                d2 = book.delete_comment(3, 1)
                self.assertTrue(d2["deleted"])
                self.assertIsNone(d2["comment"])

    def test_readonly_workbook_allows_attachments_read_and_rejects_writes(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.set_hyperlink(1, 1, "https://example.com/", display="Home", write_display_if_blank=True)
                book.add_comment(1, 1, "Read-only test note", author="Ops")
                book.set_rich_text(1, 1, [{"start": 0, "end": 4, "style": {"bold": True}}])

            with client.open(self.path, readonly=True) as ro_book:
                # SDK and raw REST reads succeed.
                page = ro_book.attachments(sheet="Sheet1")
                self.assertEqual(len(page["items"]), 3)

                # SDK mutations reject locally with READ_ONLY (403).
                with self.assertRaises(APIError) as exc:
                    ro_book.set_hyperlink(2, 1, "https://example.org/")
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(exc.exception.body["code"], "READ_ONLY")

                with self.assertRaises(APIError) as exc:
                    ro_book.add_comment(2, 1, "Blocked")
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(exc.exception.body["code"], "READ_ONLY")

                # Raw REST write also rejects with READ_ONLY (403).
                with self.assertRaises(APIError) as exc:
                    client.request(
                        ro_book.base + "/operations",
                        {
                            "action": "hyperlink_set",
                            "operation_id": str(uuid.uuid4()),
                            "expected_state": ro_book.state,
                            "sheet": "Sheet1",
                            "row": 2,
                            "col": 1,
                            "target": "https://example.org/",
                        },
                    )
                self.assertEqual(exc.exception.status, 403)
                self.assertEqual(exc.exception.body["code"], "READ_ONLY")

    def test_cli_parity_for_all_attachment_subcommands(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", cells=[
                    {"row": 2, "col": 1, "source": "Rich Text Sample"},
                    {"row": 2, "col": 2, "source": "Second Rich Cell"},
                ])

            # 1. hyperlink-set + write-display-if-blank
            hl = self._run_cli(
                "hyperlink-set", "A1", "https://example.com/",
                "--display", "Site",
                "--tooltip", "Visit site",
                "--write-display-if-blank",
                client=client,
            )
            self.assertEqual(hl["hyperlink"]["target_kind"], "url")
            self._run_cli("hyperlink-set", "B1", "Sheet1!A2", "--target-kind", "location", client=client)

            # 2. comment-add, reply, comment-edit, comment-resolve (--resolved & --reopen), comment-delete
            c_add = self._run_cli("comment-add", "A1", "Initial note", "--author", "Alice", client=client)
            entry1 = c_add["entry"]["id"]
            c_rep = self._run_cli("comment-add", "A1", "Reply note", "--author", "Bob", "--reply", client=client)
            entry2 = c_rep["entry"]["id"]
            c_ed = self._run_cli("comment-edit", "A1", entry2, "Edited reply", client=client)
            self.assertEqual(c_ed["entry"]["text"], "Edited reply")

            c_res = self._run_cli("comment-resolve", "A1", "--resolved", client=client)
            self.assertTrue(c_res["comment"]["resolved"])
            resolved_list = self._run_cli("attachments", "--resolved", client=client)
            self.assertEqual(len(resolved_list["items"]), 1)
            unresolved_list = self._run_cli("attachments", "--unresolved", client=client)
            self.assertEqual(unresolved_list["items"], [])

            c_reopen = self._run_cli("comment-resolve", "A1", "--reopen", client=client)
            self.assertFalse(c_reopen["comment"]["resolved"])
            # Default comment-resolve (neither --resolved nor --reopen) marks thread resolved.
            c_def_res = self._run_cli("comment-resolve", "A1", client=client)
            self.assertTrue(c_def_res["comment"]["resolved"])
            self._run_cli("comment-resolve", "A1", "--reopen", client=client)

            # Empty and multi-line comment text via CLI.
            c_empty = self._run_cli("comment-add", "C1", "", "--author", "EmptyAuthor", client=client)
            self.assertEqual(c_empty["entry"]["text"], "")
            c_multi = self._run_cli("comment-edit", "C1", c_empty["entry"]["id"], "Line 1\nLine 2", client=client)
            self.assertEqual(c_multi["entry"]["text"], "Line 1\nLine 2")
            self._run_cli("comment-delete", "C1", client=client)

            # 3. rich-text-set + attachments filtering + pagination via --limit & --after
            runs_json = json.dumps([{"start": 0, "end": 4, "style": {"bold": True, "text_color": "#1E40AF"}}])
            rt = self._run_cli("rich-text-set", "A2", "--runs", runs_json, client=client)
            self.assertEqual(rt["rich_text"]["runs"][0]["end"], 4)
            self._run_cli("rich-text-set", "B2", "--runs", runs_json, client=client)

            page1 = self._run_cli("attachments", "--sheet", "Sheet1", "--limit", "2", client=client)
            self.assertEqual(len(page1["items"]), 2)
            self.assertTrue(page1["has_more"])
            page2 = self._run_cli(
                "attachments", "--sheet", "Sheet1", "--limit", "10",
                "--after", json.dumps(page1["next_cursor"]),
                client=client,
            )
            self.assertEqual(len(page1["items"]) + len(page2["items"]), 5)
            self.assertFalse(page2["has_more"])

            # Range filter via CLI (valid + empty --range "" rejected).
            rt_only = self._run_cli("attachments", "--sheet", "Sheet1", "--kind", "rich_text", "--range", "A2:B2", client=client)
            self.assertEqual(len(rt_only["items"]), 2)
            empty_rng_err = self._run_cli("attachments", "--sheet", "Sheet1", "--range", "", client=client, expect_ok=False)
            self.assertEqual(empty_rng_err["code"], "CLIENT_ERROR")

            # 4. Delete / clear via CLI: single-cell first, then range.
            self._run_cli("comment-delete", "A1", "--entry-id", entry1, client=client)
            self._run_cli("comment-delete", "A1", client=client)
            hl_del_one = self._run_cli("hyperlink-delete", "A1", client=client)
            self.assertEqual(hl_del_one["deleted"], 1)
            hl_del_rng = self._run_cli("hyperlink-delete", "A1:B1", client=client)
            self.assertEqual(hl_del_rng["deleted"], 1)
            rt_clr_one = self._run_cli("rich-text-clear", "A2", client=client)
            self.assertEqual(rt_clr_one["deleted"], 1)
            rt_clr_rng = self._run_cli("rich-text-clear", "A2:B2", client=client)
            self.assertEqual(rt_clr_rng["deleted"], 1)

            final_list = self._run_cli("attachments", client=client)
            self.assertEqual(final_list["items"], [])

            # Read-only CLI: attachments read succeeds, write fails with READ_ONLY.
            self._run_cli("attachments", client=client, readonly=True)
            ro_err = self._run_cli("hyperlink-set", "A1", "https://example.com/", client=client, readonly=True, expect_ok=False)
            self.assertEqual(ro_err["code"], "READ_ONLY")

            # Add one attachment so local-file mode (client=None) auto-readonly check verifies read on 0444 file.
            self._run_cli("hyperlink-set", "A1", "https://example.com/", client=client)

        os.chmod(self.path, 0o444)
        self.addCleanup(lambda: os.chmod(self.path, 0o644) if self.path.exists() else None)
        local_ro = self._run_cli("attachments", client=None)
        self.assertEqual(len(local_ro["items"]), 1)


if __name__ == "__main__":
    unittest.main()
