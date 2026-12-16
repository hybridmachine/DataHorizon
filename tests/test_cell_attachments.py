# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive engine, validation, operation-matrix, undo, hook, direct-SQLite, and calc-isolation tests for v14 cell attachments."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from datahorizon import attachments
from datahorizon.calculation_freshness import CALCULATION_VERSION
from datahorizon.engine import EngineError, Workbook
from datahorizon.record_operations import copy as record_copy, review as record_review
from datahorizon.recovery import inspect_inputs, inspect_native


class CellAttachmentsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "book.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.sheet = self.book.sheet("Sheet1")

    def op(self, action, **kwargs):
        return self.book.mutate({
            "action": action,
            "operation_id": str(uuid.uuid4()),
            "expected_state": self.book.state(),
            **kwargs,
        })

    def cell(self, row, col, *, sheet="Sheet1", preview=False, require_current=False):
        res = self.book.read(
            sheet,
            {"r1": row, "c1": col, "r2": row, "c2": col, "preview": preview},
            require_current=require_current,
        )
        return res["cells"][0] if res["cells"] else None

    # ------------------------------------------------------------------
    # 1. Native format v14 auto-upgrade & < v14 schema gate
    # ------------------------------------------------------------------

    def test_v14_auto_upgrade_and_undo_never_downgrades(self):
        self.assertEqual(self.book.info()["format_version"], 9)
        self.assertFalse(attachments.has_table(self.book.db))

        res = self.op(
            "hyperlink_set",
            row=1,
            col=1,
            target="https://example.com/",
            display="Example",
            tooltip="Open example",
        )
        self.assertEqual(self.book.info()["format_version"], 14)
        self.assertTrue(attachments.has_table(self.book.db))
        self.assertEqual(res["hyperlink"]["target_kind"], "url")
        self.assertEqual(self.book.info()["undo"], "Set hyperlink")

        # Confirm plain SQLite table with no triggers, virtual tables, or secondary indexes.
        extras = self.book.db.execute(
            "SELECT type, name FROM sqlite_schema WHERE tbl_name='dh_cell_attachments' AND type<>'table'"
        ).fetchall()
        self.assertEqual(extras, [])

        # Undo deletes the hyperlink row but keeps format_version == 14.
        self.op("undo")
        self.assertEqual(self.book.info()["format_version"], 14)
        self.assertIsNone(self.cell(1, 1))
        self.assertEqual(
            self.book.db.execute("SELECT count(*) FROM dh_cell_attachments").fetchone()[0],
            0,
        )

        # Redo restores the hyperlink.
        self.op("redo")
        self.assertEqual(self.cell(1, 1)["hyperlink"]["target"], "https://example.com/")

    def test_schema_gate_below_v14_and_missing_table_at_v14(self):
        # < v14 workbook containing dh_cell_attachments must reject with SCHEMA_CHANGED (409).
        p1 = Path(self.temp.name) / "v9_with_table.dhwb"
        with closing(Workbook(p1, create=True)) as b:
            b.db.execute(attachments.SCHEMA)
        with self.assertRaises(EngineError) as err:
            Workbook(p1)
        self.assertEqual(err.exception.body["code"], "SCHEMA_CHANGED")
        self.assertEqual(err.exception.status, 409)

        # v14 workbook missing dh_cell_attachments must reject with SCHEMA_CHANGED (409).
        p2 = Path(self.temp.name) / "v14_no_table.dhwb"
        with closing(Workbook(p2, create=True)) as b:
            b.db.execute("UPDATE dh_meta SET format_version=14")
        with self.assertRaises(EngineError) as err:
            Workbook(p2)
        self.assertEqual(err.exception.body["code"], "SCHEMA_CHANGED")
        self.assertEqual(err.exception.status, 409)

    def test_replace_empty_blocks_when_only_blank_cell_attachment_exists(self):
        self.op("comment_add", row=2, col=2, text="Pinned note")
        with self.assertRaises(EngineError) as err:
            self.op("workbook_import", target="replace_empty", sheets=[{"name": "S1", "cells": []}])
        self.assertEqual(err.exception.body["code"], "DESTINATION_NOT_EMPTY")

    # ------------------------------------------------------------------
    # 2. Hyperlink validation, target_kind inference, write_display_if_blank
    # ------------------------------------------------------------------

    def test_hyperlink_kinds_inference_and_unsafe_scheme_rejection(self):
        # URL
        r = self.op("hyperlink_set", row=1, col=1, target="https://example.org/docs?a=1#top")
        self.assertEqual(r["hyperlink"]["target_kind"], "url")
        # mailto
        r = self.op("hyperlink_set", row=1, col=2, target="mailto:team@example.org?subject=Hi")
        self.assertEqual(r["hyperlink"]["target_kind"], "mailto")
        # location (sheet-qualified, unqualified A1 range, defined name)
        r = self.op("hyperlink_set", row=1, col=3, target="Sheet1!B2:D5")
        self.assertEqual(r["hyperlink"]["target_kind"], "location")
        r = self.op("hyperlink_set", row=1, col=4, target="A1:C3")
        self.assertEqual(r["hyperlink"]["target_kind"], "location")
        r = self.op("hyperlink_set", row=1, col=5, target="TotalRevenue")
        self.assertEqual(r["hyperlink"]["target_kind"], "location")
        # file (file://, UNC, Windows drive, relative path)
        for col_idx, target in enumerate(
            ("file:///Users/alice/report.xlsx", r"\\fileserver\share\q1.xlsx", r"C:\data\q1.xlsx", "../sibling/book.xlsx"),
            start=6,
        ):
            r = self.op("hyperlink_set", row=1, col=col_idx, target=target)
            self.assertEqual(r["hyperlink"]["target_kind"], "file", target)

        # Unsafe schemes and malformed targets rejected with INVALID_HYPERLINK.
        bad_targets = [
            ("javascript:alert(1)", None),
            ("JavaScript:alert(1)", "url"),
            ("  javascript:alert(1)", None),
            ("vbscript:msgbox(1)", None),
            ("data:text/html,<script>alert(1)</script>", None),
            ("ftp://example.com/file", None),
            ("tel:+15551234567", None),
            ("http://", "url"),
            ("https://bad host.com", "url"),
            ("mailto:", "mailto"),
            ("mailto:?subject=Empty", "mailto"),
            ("file:///etc/passwd", "url"),
            ("https://example.com", "location"),
            ("https://example.com", "file"),
            ("bad\x00target", "location"),
            ("bad\ntarget", "location"),
            ("", "location"),
        ]
        for bad_target, kind in bad_targets:
            args = {"row": 2, "col": 1, "target": bad_target}
            if kind is not None:
                args["target_kind"] = kind
            with self.assertRaises(EngineError, msg=f"Should reject {bad_target!r} ({kind})") as err:
                self.op("hyperlink_set", **args)
            self.assertEqual(err.exception.body["code"], "INVALID_HYPERLINK")

        # C0 control rejected in display & tooltip.
        with self.assertRaises(EngineError) as err:
            self.op("hyperlink_set", row=2, col=1, target="https://example.com", tooltip="hi\x07there")
        self.assertEqual(err.exception.body["code"], "INVALID_HYPERLINK")

        # Rectangle delete.
        d = self.op("hyperlink_delete", r1=1, c1=1, r2=1, c2=5)
        self.assertEqual(d["deleted"], 5)
        self.assertIsNone(self.cell(1, 1))

    def test_hyperlink_write_display_if_blank(self):
        # Blank cell receives display text.
        self.op(
            "hyperlink_set",
            row=1,
            col=1,
            target="https://example.com/",
            display="Visit site",
            write_display_if_blank=True,
        )
        c1 = self.cell(1, 1)
        self.assertEqual(c1["value"], "Visit site")
        self.assertEqual(c1["hyperlink"]["target"], "https://example.com/")

        # Blank cell without display receives target string.
        self.op(
            "hyperlink_set",
            row=1,
            col=2,
            target="https://example.org/",
            write_display_if_blank=True,
        )
        self.assertEqual(self.cell(1, 2)["value"], "https://example.org/")

        # Populated cell is NOT overwritten.
        self.op("edit", cells=[{"row": 1, "col": 3, "source": "Keep me"}])
        self.op(
            "hyperlink_set",
            row=1,
            col=3,
            target="https://example.net/",
            display="Overwrite?",
            write_display_if_blank=True,
        )
        self.assertEqual(self.cell(1, 3)["value"], "Keep me")
        self.assertEqual(self.cell(1, 3)["hyperlink"]["target"], "https://example.net/")

    # ------------------------------------------------------------------
    # 3. Comment threads CRUD & validation
    # ------------------------------------------------------------------

    def test_comment_thread_lifecycle_validation_and_caps(self):
        # reply=True fails when no thread exists.
        with self.assertRaises(EngineError) as err:
            self.op("comment_add", row=1, col=1, text="Orphan reply", reply=True)
        self.assertEqual(err.exception.body["code"], "COMMENT_NOT_FOUND")

        # Add root comment (normalizes CRLF/CR to LF; permits tab and newline).
        r1 = self.op("comment_add", row=1, col=1, text="Line 1\r\nLine\t2\rLine 3", author="Alice")
        e1 = r1["entry"]
        self.assertEqual(e1["text"], "Line 1\nLine\t2\nLine 3")
        self.assertEqual(e1["author"], "Alice")
        self.assertIsNotNone(e1["created_at"])
        self.assertIsNone(e1["updated_at"])
        self.assertFalse(r1["comment"]["resolved"])

        # Reply appends entry.
        r2 = self.op("comment_add", row=1, col=1, text="Follow-up", author="Bob", reply=True)
        e2 = r2["entry"]
        self.assertEqual(len(r2["comment"]["entries"]), 2)

        # Edit entry stamps updated_at.
        r3 = self.op("comment_edit", row=1, col=1, entry_id=e1["id"], text="Edited line 1")
        self.assertEqual(r3["entry"]["text"], "Edited line 1")
        self.assertIsNotNone(r3["entry"]["updated_at"])

        # Resolve and reopen.
        r4 = self.op("comment_resolve", row=1, col=1, resolved=True)
        self.assertTrue(r4["comment"]["resolved"])
        r5 = self.op("comment_resolve", row=1, col=1, resolved=False)
        self.assertFalse(r5["comment"]["resolved"])

        # Delete single entry keeps remaining entry.
        r6 = self.op("comment_delete", row=1, col=1, entry_id=e1["id"])
        self.assertEqual(len(r6["comment"]["entries"]), 1)
        self.assertEqual(r6["comment"]["entries"][0]["id"], e2["id"])

        # Deleting the last entry removes the entire thread.
        r7 = self.op("comment_delete", row=1, col=1, entry_id=e2["id"])
        self.assertIsNone(r7["comment"])
        self.assertIsNone(self.cell(1, 1))

        # C0 controls (other than \t and \n) rejected in text; any C0 rejected in author.
        with self.assertRaises(EngineError) as err:
            self.op("comment_add", row=2, col=1, text="bad\x00char")
        self.assertEqual(err.exception.body["code"], "INVALID_COMMENT")
        with self.assertRaises(EngineError) as err:
            self.op("comment_add", row=2, col=1, text="ok", author="bad\nauthor")
        self.assertEqual(err.exception.body["code"], "INVALID_COMMENT")

        # Entry cap (100 entries max).
        entries = [
            {
                "id": str(uuid.uuid4()),
                "author": "A",
                "created_at": "2026-12-09T12:00:00Z",
                "updated_at": None,
                "text": f"m{i}",
            }
            for i in range(attachments.MAX_COMMENT_ENTRIES)
        ]
        self.book.db.execute(
            "INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)",
            (self.sheet, 3, 1, "comment", json.dumps({"resolved": False, "entries": entries})),
        )
        with self.assertRaises(EngineError) as err:
            self.op("comment_add", row=3, col=1, text="101st", reply=True)
        self.assertEqual(err.exception.body["code"], "INVALID_COMMENT")

    # ------------------------------------------------------------------
    # 4. Rich text validation
    # ------------------------------------------------------------------

    def test_rich_text_validation_and_edge_cases(self):
        self.op(
            "edit",
            cells=[
                {"row": 1, "col": 1, "source": "Hello World"},
                {"row": 1, "col": 2, "source": "42"},
                {"row": 1, "col": 3, "source": "'007"},
                {"row": 1, "col": 4, "source": "=1+1"},
            ],
        )
        # Valid touching runs with all 8 allowed keys.
        runs = [
            {
                "start": 0,
                "end": 5,
                "style": {
                    "font_family": "Georgia",
                    "font_size": 11.5,
                    "bold": True,
                    "italic": True,
                    "underline": "double",
                    "strike": True,
                    "text_color": "#1E40AF",
                    "vert_align": "superscript",
                },
            },
            {"start": 5, "end": 11, "style": {"underline": "single", "vert_align": "subscript"}},
        ]
        res = self.op("rich_text_set", row=1, col=1, runs=runs)
        self.assertEqual(res["rich_text"]["runs"][0]["style"]["text_color"], "#1e40af")

        # Apostrophe-prefixed auto text resolves to text of length 3 ("007").
        self.op("rich_text_set", row=1, col=3, runs=[{"start": 0, "end": 3, "style": {"bold": True}}])

        # Non-text cells (number, formula, blank) rejected.
        for r, c in ((1, 2), (1, 4), (5, 5)):
            with self.assertRaises(EngineError) as err:
                self.op("rich_text_set", row=r, col=c, runs=[{"start": 0, "end": 1, "style": {"bold": True}}])
            self.assertEqual(err.exception.body["code"], "INVALID_RICH_TEXT")

        # Invalid runs: out of bounds, overlapping, unsorted, empty style, disallowed keys, underline=none, vert_align=baseline.
        bad_runs_cases = [
            [],
            [{"start": 0, "end": 12, "style": {"bold": True}}],  # > len("Hello World") == 11
            [{"start": 3, "end": 3, "style": {"bold": True}}],   # empty span
            [{"start": 0, "end": 5, "style": {"bold": True}}, {"start": 4, "end": 8, "style": {"italic": True}}],  # overlap
            [{"start": 6, "end": 9, "style": {"bold": True}}, {"start": 0, "end": 3, "style": {"italic": True}}],  # unsorted
            [{"start": 0, "end": 3, "style": {}}],  # empty style
            [{"start": 0, "end": 3, "style": {"background": "#ffffff"}}],  # disallowed style key
            [{"start": 0, "end": 3, "style": {"underline": "none"}}],
            [{"start": 0, "end": 3, "style": {"vert_align": "baseline"}}],
        ]
        for bad_runs in bad_runs_cases:
            with self.assertRaises(EngineError, msg=f"Should reject {bad_runs!r}") as err:
                self.op("rich_text_set", row=1, col=1, runs=bad_runs)
            self.assertEqual(err.exception.body["code"], "INVALID_RICH_TEXT")

        # Clear rich text.
        cleared = self.op("rich_text_clear", row=1, col=1)
        self.assertEqual(cleared["deleted"], 1)
        self.assertNotIn("rich_text", self.cell(1, 1))

    # ------------------------------------------------------------------
    # 5. /range delivery (normal, require_current, blank cells, preview=True)
    # ------------------------------------------------------------------

    def test_range_read_with_blank_attached_cells_and_preview(self):
        long_text = "A" * 200
        self.op("edit", cells=[{"row": 1, "col": 1, "source": long_text}, {"row": 1, "col": 2, "source": "Plain"}])
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 150, "style": {"bold": True}}])
        self.op(
            "hyperlink_set",
            row=1,
            col=1,
            target="https://example.com/",
            display="D" * 200,
            tooltip="T" * 200,
        )
        self.op("comment_add", row=1, col=1, text="C" * 200, author="Alice")
        self.op("comment_add", row=1, col=1, text="Second reply", author="Bob", reply=True)
        # Blank cell with comment & blank cell with hyperlink.
        self.op("comment_add", row=2, col=1, text="Blank cell note", author="Cara")
        self.op("hyperlink_set", row=2, col=2, target="Sheet1!A1")

        for req_curr in (False, True):
            full = self.book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 2, "c2": 2}, require_current=req_curr)
            by_coord = {(c["row"], c["col"]): c for c in full["cells"]}
            self.assertEqual(sorted(by_coord), [(1, 1), (1, 2), (2, 1), (2, 2)])
            # Unattached plain cell has no attachment keys.
            for k in attachments.KINDS:
                self.assertNotIn(k, by_coord[(1, 2)])
            # Attached cell has full payloads.
            self.assertEqual(len(by_coord[(1, 1)]["comment"]["entries"]), 2)
            self.assertEqual(by_coord[(1, 1)]["rich_text"]["runs"][0]["end"], 150)
            # Blank cells emit kind="blank" with attachments.
            self.assertEqual(by_coord[(2, 1)]["kind"], "blank")
            self.assertEqual(by_coord[(2, 1)]["comment"]["entries"][0]["text"], "Blank cell note")
            self.assertEqual(by_coord[(2, 2)]["kind"], "blank")
            self.assertEqual(by_coord[(2, 2)]["hyperlink"]["target"], "Sheet1!A1")

            # preview=True compacts comment, caps hyperlink display/tooltip, clamps rich_text to 128.
            prev = self.book.read(
                "Sheet1",
                {"r1": 1, "c1": 1, "r2": 2, "c2": 2, "preview": True},
                require_current=req_curr,
            )
            p_by = {(c["row"], c["col"]): c for c in prev["cells"]}
            c11 = p_by[(1, 1)]
            self.assertTrue(c11["source_omitted"])
            self.assertEqual(c11["rich_text"]["runs"], [{"start": 0, "end": 128, "style": {"bold": True}}])
            self.assertTrue(c11["comment"]["comment_omitted"])
            self.assertEqual(c11["comment"]["entry_count"], 2)
            self.assertEqual(c11["comment"]["author"], "Alice")
            self.assertLessEqual(len(c11["comment"]["preview"]), 128)
            self.assertTrue(c11["hyperlink"]["display"].endswith("…"))
            self.assertLessEqual(len(c11["hyperlink"]["display"]), 128)
            self.assertTrue(c11["hyperlink"]["tooltip"].endswith("…"))
            self.assertLessEqual(len(c11["hyperlink"]["tooltip"]), 128)
            # Single short comment on blank cell has comment_omitted=False.
            self.assertFalse(p_by[(2, 1)]["comment"]["comment_omitted"])
            self.assertEqual(p_by[(2, 1)]["comment"]["preview"], "Blank cell note")

    # ------------------------------------------------------------------
    # 6. list_attachments pagination & filters
    # ------------------------------------------------------------------

    def test_list_attachments_cursor_pagination_and_filters(self):
        # Before v14 returns empty list cleanly.
        empty = attachments.list_attachments(self.book, {"expected_state": self.book.state()})
        self.assertEqual(empty["items"], [])
        self.assertFalse(empty["has_more"])
        self.assertIsNone(empty["next_cursor"])

        self.op("sheet_add", name="Sheet2")
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Styled"}])
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 6, "style": {"bold": True}}])
        self.op("hyperlink_set", row=1, col=1, target="https://a.example/")
        self.op("comment_add", row=1, col=1, text="Open 1")
        self.op("comment_add", row=2, col=1, text="Resolved 1")
        self.op("comment_resolve", row=2, col=1, resolved=True)
        self.op("comment_add", sheet="Sheet2", row=3, col=2, text="Sheet2 open")

        # Paginate all 5 items with limit=2.
        st = self.book.state()
        collected = []
        cursor = None
        while True:
            req = {"expected_state": st, "limit": 2}
            if cursor is not None:
                req["after"] = cursor
            page = attachments.list_attachments(self.book, req)
            collected.extend(page["items"])
            if not page["has_more"]:
                self.assertIsNone(page["next_cursor"])
                break
            cursor = page["next_cursor"]
        self.assertEqual(len(collected), 5)

        # Filter by sheet + kind + range.
        r_page = attachments.list_attachments(
            self.book,
            {"expected_state": st, "sheet": "Sheet1", "kind": "comment", "r1": 1, "c1": 1, "r2": 1, "c2": 1},
        )
        self.assertEqual(len(r_page["items"]), 1)
        self.assertEqual(r_page["items"][0]["payload"]["entries"][0]["text"], "Open 1")

        # Filter by resolved=True / resolved=False.
        res_true = attachments.list_attachments(self.book, {"expected_state": st, "resolved": True})
        self.assertEqual(len(res_true["items"]), 1)
        self.assertEqual(res_true["items"][0]["row"], 2)

        res_false = attachments.list_attachments(self.book, {"expected_state": st, "resolved": False})
        self.assertEqual(len(res_false["items"]), 2)

    # ------------------------------------------------------------------
    # 7. §4.2 Operation Matrix (edit, clear, paste, cut, fill, replace_all, merge, sort)
    # ------------------------------------------------------------------

    def test_edit_and_clear_modes_and_single_step_undo(self):
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Hello World"}])
        self.op("hyperlink_set", row=1, col=1, target="https://example.com/")
        self.op("comment_add", row=1, col=1, text="Note")
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 5, "style": {"bold": True}}])

        # Normal style patch preserves all 3 attachments.
        r = self.op("edit", cells=[{"row": 1, "col": 1, "style": {"italic": True}}])
        self.assertNotIn("rich_text_cleared", r)
        c = self.cell(1, 1)
        self.assertIn("hyperlink", c)
        self.assertIn("comment", c)
        self.assertIn("rich_text", c)

        # Editing text drops rich_text (reporting rich_text_cleared=1) while keeping hyperlink & comment.
        r = self.op("edit", cells=[{"row": 1, "col": 1, "source": "Changed Text"}])
        self.assertEqual(r["rich_text_cleared"], 1)
        c = self.cell(1, 1)
        self.assertNotIn("rich_text", c)
        self.assertIn("hyperlink", c)
        self.assertIn("comment", c)

        # Single-step Undo restores BOTH original text AND dropped rich_text!
        self.op("undo")
        c = self.cell(1, 1)
        self.assertEqual(c["value"], "Hello World")
        self.assertEqual(c["rich_text"]["runs"][0]["end"], 5)

        # Clear formats (replace_style=True, style={}) drops rich_text, keeps hyperlink & comment.
        r = self.op("edit", cells=[{"row": 1, "col": 1, "style": {}, "replace_style": True}])
        self.assertEqual(r["rich_text_cleared"], 1)
        c = self.cell(1, 1)
        self.assertNotIn("rich_text", c)
        self.assertIn("hyperlink", c)
        self.assertIn("comment", c)
        self.op("undo")

        # Clear contents (clear_input=True) drops hyperlink & rich_text, keeps comment!
        r = self.op("edit", cells=[{"row": 1, "col": 1, "clear_input": True}])
        self.assertEqual(r["rich_text_cleared"], 1)
        c = self.cell(1, 1)
        self.assertNotIn("hyperlink", c)
        self.assertNotIn("rich_text", c)
        self.assertIn("comment", c)
        self.op("undo")

        # Clear all (clear=True) deletes all 3 attachments!
        r = self.op("edit", cells=[{"row": 1, "col": 1, "clear": True}])
        self.assertEqual(r["rich_text_cleared"], 1)
        self.assertIsNone(self.cell(1, 1))
        self.op("undo")
        c = self.cell(1, 1)
        self.assertIn("hyperlink", c)
        self.assertIn("comment", c)
        self.assertIn("rich_text", c)

    def test_paste_all_values_formats_and_cut(self):
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "Source Text", "style": {"bold": True}},
            {"row": 2, "col": 1, "source": "Dest Text"},
            {"row": 3, "col": 1, "source": "Dest Formats"},
        ])
        self.op("hyperlink_set", row=1, col=1, target="https://src.example/")
        self.op("comment_add", row=1, col=1, text="Src comment")
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 6, "style": {"bold": True}}])

        self.op("hyperlink_set", row=2, col=1, target="https://dest.example/")
        self.op("comment_add", row=2, col=1, text="Dest comment")
        self.op("rich_text_set", row=2, col=1, runs=[{"start": 0, "end": 4, "style": {"italic": True}}])

        self.op("hyperlink_set", row=3, col=1, target="https://fmt.example/")
        self.op("comment_add", row=3, col=1, text="Fmt comment")
        self.op("rich_text_set", row=3, col=1, runs=[{"start": 0, "end": 4, "style": {"italic": True}}])

        src_cell = self.cell(1, 1)

        # paste mode="values": preserves dest hyperlink & comment, drops dest rich_text.
        r_val = self.op("paste", row=2, col=1, mode="values", rows=[[src_cell]])
        self.assertEqual(r_val["rich_text_cleared"], 1)
        c2 = self.cell(2, 1)
        self.assertEqual(c2["value"], "Source Text")
        self.assertEqual(c2["hyperlink"]["target"], "https://dest.example/")
        self.assertEqual(c2["comment"]["entries"][0]["text"], "Dest comment")
        self.assertNotIn("rich_text", c2)

        # paste mode="formats": preserves dest hyperlink, comment, AND rich_text (even empty style!).
        self.op("paste", row=3, col=1, mode="formats", rows=[[{"style": {}}]])
        c3 = self.cell(3, 1)
        self.assertEqual(c3["hyperlink"]["target"], "https://fmt.example/")
        self.assertEqual(c3["comment"]["entries"][0]["text"], "Fmt comment")
        self.assertIn("rich_text", c3)

        # paste mode="all": copies all 3 attachments and overwrites destination attachments.
        self.op("paste", row=2, col=1, mode="all", rows=[[src_cell]])
        c2 = self.cell(2, 1)
        self.assertEqual(c2["hyperlink"]["target"], "https://src.example/")
        self.assertEqual(c2["comment"]["entries"][0]["text"], "Src comment")
        self.assertEqual(c2["rich_text"]["runs"][0]["end"], 6)

        # Preview comment rejected in paste mode="all".
        prev_src = self.cell(1, 1, preview=True)
        # Make comment long enough to trigger comment_omitted.
        self.op("comment_add", row=1, col=1, text="Second", reply=True)
        prev_src = self.cell(1, 1, preview=True)
        with self.assertRaises(EngineError) as err:
            self.op("paste", row=4, col=1, mode="all", rows=[[prev_src]])
        self.assertEqual(err.exception.body["code"], "INCOMPLETE_CLIPBOARD")

        # Cut/move moves all 3 attachments and overwrites destination attachments; Undo reverses atomically.
        self.op("move", r1=1, c1=1, r2=1, c2=1, row=3, col=1, cut_state=self.book.state())
        self.assertIsNone(self.cell(1, 1))
        c3_after = self.cell(3, 1)
        self.assertEqual(c3_after["hyperlink"]["target"], "https://src.example/")
        self.assertEqual(len(c3_after["comment"]["entries"]), 2)
        self.assertEqual(c3_after["rich_text"]["runs"][0]["end"], 6)

        self.op("undo")
        self.assertEqual(self.cell(1, 1)["hyperlink"]["target"], "https://src.example/")
        self.assertEqual(self.cell(3, 1)["hyperlink"]["target"], "https://fmt.example/")

    def test_fill_copies_hyperlink_and_static_rich_text_never_comments(self):
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Static Text"}])
        self.op("hyperlink_set", row=1, col=1, target="https://fill.example/")
        self.op("comment_add", row=1, col=1, text="Seed only note")
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 6, "style": {"bold": True}}])

        self.op("fill", r1=1, c1=1, r2=3, c2=1, mode="down")
        for r in (2, 3):
            c = self.cell(r, 1)
            self.assertEqual(c["hyperlink"]["target"], "https://fill.example/")
            self.assertEqual(c["rich_text"]["runs"][0]["end"], 6)
            self.assertNotIn("comment", c)
        self.assertIn("comment", self.cell(1, 1))

        # Series fill drops rich_text on numeric targets.
        self.op("edit", cells=[{"row": 1, "col": 2, "source": "10"}, {"row": 2, "col": 2, "source": "Will drop"}])
        self.op("rich_text_set", row=2, col=2, runs=[{"start": 0, "end": 4, "style": {"bold": True}}])
        self.op("fill", r1=1, c1=2, r2=3, c2=2, mode="series", step=5)
        self.assertNotIn("rich_text", self.cell(2, 2))
        self.assertEqual(self.cell(2, 2)["value"], 15.0)

    def test_replace_all_drops_rich_text_and_keeps_hyperlink_and_comment(self):
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "foo bar"}])
        self.op("hyperlink_set", row=1, col=1, target="https://keep.example/")
        self.op("comment_add", row=1, col=1, text="Keep comment")
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 3, "style": {"bold": True}}])

        res = self.op("replace_all", r1=1, c1=1, r2=1, c2=1, needle="foo", replacement="baz")
        self.assertEqual(res["rich_text_cleared"], 1)
        c = self.cell(1, 1)
        self.assertEqual(c["value"], "baz bar")
        self.assertNotIn("rich_text", c)
        self.assertIn("hyperlink", c)
        self.assertIn("comment", c)

    def test_merge_cells_accounts_for_covered_attachments(self):
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Anchor"}])
        self.op("comment_add", row=1, col=1, text="Anchor comment")
        # Covered cell (1, 2) is blank in cells but carries a comment!
        self.op("comment_add", row=1, col=2, text="Covered blank comment")

        with self.assertRaises(EngineError) as err:
            self.op("merge_cells", r1=1, c1=1, r2=1, c2=2)
        self.assertEqual(err.exception.body["code"], "MERGE_DISCARD_REQUIRED")
        self.assertEqual(err.exception.body["discard_count"], 1)

        # Confirmed merge deletes covered attachment and preserves anchor attachment.
        self.op("merge_cells", r1=1, c1=1, r2=1, c2=2, confirm_discard=True)
        self.assertIn("comment", self.cell(1, 1))
        self.assertIsNone(self.cell(1, 2))

        # Undo restores covered attachment.
        self.op("undo")
        self.assertEqual(self.cell(1, 2)["comment"]["entries"][0]["text"], "Covered blank comment")

    def test_sorted_record_copy_and_paste_moves_attachments_with_rows(self):
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "Item"}, {"row": 1, "col": 2, "source": "Score"},
            {"row": 2, "col": 1, "source": "Alpha"}, {"row": 2, "col": 2, "source": "10"},
            {"row": 3, "col": 1, "source": "Beta"}, {"row": 3, "col": 2, "source": "30"},
        ])
        self.op("hyperlink_set", row=2, col=1, target="https://alpha.example/")
        self.op("comment_add", row=2, col=1, text="Alpha note")
        self.op("rich_text_set", row=2, col=1, runs=[{"start": 0, "end": 5, "style": {"bold": True}}])
        self.op("hyperlink_set", row=3, col=1, target="https://beta.example/")
        self.op("comment_add", row=3, col=1, text="Beta note")

        self.op("list_declare", id="Scores", spec={"r1": 1, "c1": 1, "r2": 3, "c2": 2, "header": True})
        copied = record_copy(
            self.book,
            {"id": "Scores", "expected_state": self.book.state(), "sort": [{"col": 2, "descending": True}]},
        )
        self.assertEqual(copied["source_rows"], [3, 2])
        self.op("paste", row=5, col=1, mode="all", rows=copied["rows"], record_projection=True)

        # Row 5 now holds Beta + Beta's attachments; Row 6 holds Alpha + Alpha's attachments.
        c5 = self.cell(5, 1)
        self.assertEqual(c5["value"], "Beta")
        self.assertEqual(c5["hyperlink"]["target"], "https://beta.example/")
        self.assertEqual(c5["comment"]["entries"][0]["text"], "Beta note")
        c6 = self.cell(6, 1)
        self.assertEqual(c6["value"], "Alpha")
        self.assertEqual(c6["hyperlink"]["target"], "https://alpha.example/")
        self.assertEqual(c6["comment"]["entries"][0]["text"], "Alpha note")
        self.assertEqual(c6["rich_text"]["runs"][0]["end"], 5)

    # ------------------------------------------------------------------
    # 8. Hook isolation & rollback atomicity
    # ------------------------------------------------------------------

    def test_hooks_silent_on_metadata_only_and_atomic_rollback_on_failure(self):
        handler = Path(self.temp.name) / "handler.py"
        log = Path(self.temp.name) / "events.jsonl"
        handler.write_text(
            "import json\n"
            f"LOG = {str(log)!r}\n"
            "def on_change(context, changes):\n"
            "    with open(LOG, 'a') as f:\n"
            "        f.write(json.dumps(changes) + '\\n')\n"
            "    for ch in changes:\n"
            "        if ch.get('after') and 'REJECT' in ch['after'].get('source', ''):\n"
            "            raise RuntimeError('Hook rejected change')\n"
        )
        hpath = Path(self.temp.name) / "hooked.dhwb"
        with closing(Workbook(hpath, create=True, handler=handler)) as hb:
            def hop(action, **kw):
                return hb.mutate({"action": action, "operation_id": str(uuid.uuid4()), "expected_state": hb.state(), **kw})

            hop("edit", cells=[{"row": 1, "col": 1, "source": "Hello"}])
            before_lines = len(log.read_text().splitlines())

            # Metadata-only attachment ops do NOT trigger on_change.
            hop("hyperlink_set", row=1, col=1, target="https://ok.example/")
            hop("comment_add", row=1, col=1, text="Metadata only")
            hop("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 5, "style": {"bold": True}}])
            self.assertEqual(len(log.read_text().splitlines()), before_lines)

            # Hook rejecting edit rolls back dropped rich_text atomically!
            with self.assertRaises(EngineError) as err:
                hop("edit", cells=[{"row": 1, "col": 1, "source": "REJECT ME"}])
            self.assertEqual(err.exception.body["outcome"], "rolled_back")
            c = hb.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(c["value"], "Hello")
            self.assertEqual(c["rich_text"]["runs"][0]["end"], 5)

            # hyperlink_set with write_display_if_blank=True fires on_change; rejection rolls back both cell & link!
            with self.assertRaises(EngineError) as err:
                hop(
                    "hyperlink_set",
                    row=2,
                    col=1,
                    target="https://fail.example/",
                    display="REJECT LINK",
                    write_display_if_blank=True,
                )
            self.assertEqual(err.exception.body["outcome"], "rolled_back")
            self.assertEqual(hb.read("Sheet1", {"r1": 2, "c1": 1, "r2": 2, "c2": 1})["cells"], [])

    # ------------------------------------------------------------------
    # 9. Direct-SQLite out-of-range rich-text clamping & recovery inspection
    # ------------------------------------------------------------------

    def test_direct_sqlite_shortened_text_clamps_rich_text_safely_and_recovery_validates(self):
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Hello World"}])
        self.op("rich_text_set", row=1, col=1, runs=[
            {"start": 0, "end": 5, "style": {"bold": True}},
            {"start": 6, "end": 11, "style": {"italic": True}},
        ])
        self.op("hyperlink_set", row=1, col=1, target="https://direct.example/")
        self.op("comment_add", row=1, col=1, text="Direct check")
        self.book.close()

        # External SQLite edit shortens cells.source to "Hi" without touching dh_cell_attachments.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='Hi' WHERE row=1 AND col=1")

        # Reopening must succeed without error; read clamps runs to [0, 2) and drops [6, 11).
        with closing(Workbook(self.path)) as reopened:
            c = reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(c["value"], "Hi")
            self.assertEqual(c["rich_text"]["runs"], [{"start": 0, "end": 2, "style": {"bold": True}}])

        # Recovery inspection validates attachments cleanly.
        report = inspect_native(self.path)
        self.assertTrue(report["inputs"]["complete"])
        self.assertTrue(report["inputs"]["inputs_valid"])
        self.assertEqual(report["inputs"]["checked_attachments"], 3)

        # Direct SQLite corrupt JSON / unsafe scheme rejected on open.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE dh_cell_attachments SET payload=? WHERE kind='hyperlink'",
                (json.dumps({"target": "javascript:alert(1)", "target_kind": "url"}),),
            )
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")
        self.assertEqual(err.exception.status, 409)

    # ------------------------------------------------------------------
    # 10. Zero dh_calc_* invalidation on attachment-only edits
    # ------------------------------------------------------------------

    def test_zero_calculation_store_invalidation_on_attachment_only_edits(self):
        self.assertEqual(self.book.store.calculation_version(), CALCULATION_VERSION)
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "10"},
            {"row": 1, "col": 2, "source": "=A1*2"},
            {"row": 2, "col": 1, "source": "Hello"},
            {"row": 2, "col": 2, "source": "=LEN(A2)"},
        ])
        # Populate calculation store.
        self.book.wait_for_calculation(timeout=2.0)
        self.assertEqual(self.cell(1, 2)["value"], 20.0)
        self.assertEqual(self.cell(2, 2)["value"], 5.0)

        def snapshot_calc():
            return (
                self.book.calculation_generation(),
                self.book.db.execute("SELECT * FROM dh_calc_meta").fetchall(),
                self.book.db.execute("SELECT * FROM dh_calc_results ORDER BY sheet, row, col").fetchall(),
                self.book.db.execute("SELECT * FROM dh_calc_digests ORDER BY sheet, block").fetchall(),
                self.book.db.execute("SELECT * FROM dh_calc_roots").fetchall(),
            )

        before_calc = snapshot_calc()
        self.assertTrue(before_calc[2])  # results are indeed stored!

        # Perform every attachment-only mutation + undo/redo.
        self.op("hyperlink_set", row=1, col=1, target="https://example.com/")
        c_res = self.op("comment_add", row=1, col=1, text="Note")
        self.op("comment_edit", row=1, col=1, entry_id=c_res["entry"]["id"], text="Edited note")
        self.op("comment_resolve", row=1, col=1, resolved=True)
        self.op("rich_text_set", row=2, col=1, runs=[{"start": 0, "end": 5, "style": {"bold": True}}])
        self.op("undo")
        self.op("redo")
        self.op("rich_text_clear", row=2, col=1)
        self.op("comment_delete", row=1, col=1)
        self.op("hyperlink_delete", row=1, col=1)

        after_calc = snapshot_calc()
        self.assertEqual(after_calc, before_calc)

        # Contrast: hyperlink_set with write_display_if_blank=True on a referenced blank cell DOES invalidate!
        self.op("edit", cells=[{"row": 3, "col": 2, "source": "=LEN(A3)"}])
        self.book.wait_for_calculation(timeout=2.0)
        self.assertEqual(self.cell(3, 2)["value"], 0.0)
        self.op(
            "hyperlink_set",
            row=3,
            col=1,
            target="https://example.com/",
            display="LinkText",
            write_display_if_blank=True,
        )
        self.assertEqual(self.cell(3, 2)["value"], 8.0)

    def test_open_validation_rejects_corrupt_direct_sqlite_rows_and_orphans(self):
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Text"}])
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 4, "style": {"bold": True}}])
        self.book.close()

        # Clearing cells.source via direct SQLite leaves rich_text orphaned on blank cell: reopens cleanly and omits rich_text.
        p_blank = Path(self.temp.name) / "rt_blank.dhwb"
        p_blank.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(p_blank)) as db, db:
            db.execute("DELETE FROM cells WHERE row=1 AND col=1")
        with closing(Workbook(p_blank)) as reopened:
            self.assertEqual(reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"], [])

        # NaN constant in JSON rejected with INVALID_FORMAT (409).
        p_nan = Path(self.temp.name) / "nan.dhwb"
        p_nan.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(p_nan)) as db, db:
            db.execute(
                "INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)",
                (self.sheet, 2, 1, "rich_text", '{"runs":[{"start":0,"end":1,"style":{"font_size":NaN}}]}'),
            )
        with self.assertRaises(EngineError) as err:
            Workbook(p_nan)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")
        self.assertEqual(err.exception.status, 409)

        # Orphaned sheet_id (inserted with foreign_keys=OFF) rejected via PRAGMA foreign_key_check.
        p_fk = Path(self.temp.name) / "orphan.dhwb"
        p_fk.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(p_fk)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute(
                "INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)",
                (str(uuid.uuid4()), 2, 1, "hyperlink", json.dumps({"target": "https://x.example/", "target_kind": "url"})),
            )
        with self.assertRaises(EngineError) as err:
            Workbook(p_fk)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")
        self.assertEqual(err.exception.status, 409)

        # Uppercase UUID and non-UTC timestamp in comment rejected on open.
        p_uuid = Path(self.temp.name) / "bad_uuid.dhwb"
        p_uuid.write_bytes(self.path.read_bytes())
        with closing(sqlite3.connect(p_uuid)) as db, db:
            db.execute(
                "INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)",
                (
                    self.sheet, 2, 1, "comment",
                    json.dumps({
                        "resolved": False,
                        "entries": [{
                            "id": str(uuid.uuid4()).upper(),
                            "author": "A",
                            "created_at": "2026-12-09T12:00:00+02:00",
                            "updated_at": None,
                            "text": "x",
                        }],
                    }),
                ),
            )
        with self.assertRaises(EngineError) as err:
            Workbook(p_uuid)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

    def test_overlapping_cut_empty_paste_and_list_edit_modes(self):
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "Row1"},
            {"row": 2, "col": 1, "source": "Row2"},
        ])
        self.op("comment_add", row=1, col=1, text="C1")
        self.op("comment_add", row=2, col=1, text="C2")
        self.op("hyperlink_set", row=1, col=1, target="https://one.example/")

        # Overlapping move (1..2 -> 2..3).
        self.op("move", r1=1, c1=1, r2=2, c2=1, row=2, col=1, cut_state=self.book.state())
        self.assertIsNone(self.cell(1, 1))
        self.assertEqual(self.cell(2, 1)["comment"]["entries"][0]["text"], "C1")
        self.assertEqual(self.cell(2, 1)["hyperlink"]["target"], "https://one.example/")
        self.assertEqual(self.cell(3, 1)["comment"]["entries"][0]["text"], "C2")

        # Undo overlapping move restores exact original positions.
        self.op("undo")
        self.assertEqual(self.cell(1, 1)["comment"]["entries"][0]["text"], "C1")
        self.assertEqual(self.cell(2, 1)["comment"]["entries"][0]["text"], "C2")
        self.assertIsNone(self.cell(3, 1))

        # Paste empty {} with mode="all" deletes all attachments at destination.
        self.op("paste", row=1, col=1, mode="all", rows=[[{}]])
        self.assertIsNone(self.cell(1, 1))

        # Paste blank cell with comment via mode="all" creates attached blank cell.
        blank_comment_cell = self.cell(2, 1)
        self.op("edit", cells=[{"row": 2, "col": 1, "clear_input": True}])  # keeps comment C2 on blank cell!
        blank_comment_cell = self.cell(2, 1)
        self.assertEqual(blank_comment_cell["kind"], "blank")
        self.op("paste", row=4, col=1, mode="all", rows=[[blank_comment_cell]])
        self.assertEqual(self.cell(4, 1)["comment"]["entries"][0]["text"], "C2")

        # list_edit clear scopes: contents keeps comment, formats keeps hyperlink+comment & drops rich_text, all deletes all.
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "H"},
            {"row": 2, "col": 1, "source": "Alpha"},
            {"row": 3, "col": 1, "source": "Beta"},
        ])
        self.op("hyperlink_set", row=2, col=1, target="https://a.example/")
        self.op("rich_text_set", row=2, col=1, runs=[{"start": 0, "end": 5, "style": {"bold": True}}])
        self.op("list_declare", id="L", spec={"r1": 1, "c1": 1, "r2": 3, "c2": 1, "header": True})
        recs = record_review(self.book, {"id": "L", "expected_state": self.book.state()})["records"]
        rid_row2 = next(r["id"] for r in recs if r["row"] == 2)
        self.op("list_edit", id="L", record_ids=[rid_row2], columns=[1], mode="clear", clear_scope="formats")
        c2 = self.cell(2, 1)
        self.assertNotIn("rich_text", c2)
        self.assertIn("hyperlink", c2)
        self.assertIn("comment", c2)
        self.op("list_edit", id="L", record_ids=[rid_row2], columns=[1], mode="clear", clear_scope="contents")
        c2 = self.cell(2, 1)
        self.assertNotIn("hyperlink", c2)
        self.assertIn("comment", c2)
        self.op("list_edit", id="L", record_ids=[rid_row2], columns=[1], mode="clear", clear_scope="all")
        self.assertIsNone(self.cell(2, 1))

    def test_upgrade_from_v3_workbook_to_v14(self):
        p_v3 = Path(self.temp.name) / "v3.dhwb"
        with closing(sqlite3.connect(p_v3)) as db, db:
            from datahorizon.engine import METADATA_SCHEMA, SCHEMA
            db.executescript(SCHEMA + METADATA_SCHEMA)
            db.execute("INSERT INTO dh_meta VALUES(1,3,?,0)", (str(uuid.uuid4()),))
            db.execute("INSERT INTO sheets VALUES(?,?,0)", (str(uuid.uuid4()), "Sheet1"))
        with closing(Workbook(p_v3)) as b:
            self.assertEqual(b.info()["format_version"], 3)
            b.mutate({
                "action": "comment_add",
                "operation_id": str(uuid.uuid4()),
                "expected_state": b.state(),
                "row": 1,
                "col": 1,
                "text": "Upgraded from v3",
            })
            self.assertEqual(b.info()["format_version"], 14)
            self.assertEqual(b.store.schema, "main")
        with closing(Workbook(p_v3)) as reopened:
            self.assertEqual(reopened.info()["format_version"], 14)
            c = reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(c["comment"]["entries"][0]["text"], "Upgraded from v3")

    def test_malformed_urls_whitespace_targets_and_leading_space_location(self):
        bad_cases = [
            ("http://[bad", "url"),
            ("http://example.com:abc", "url"),
            ("http://example.com:99999", "url"),
            ("   ", None),
            ("   ", "location"),
            ("   ", "file"),
            ("file://   ", "file"),
            ("file://", "file"),
            (" Sheet1!A1", "location"),
            ("Sheet1!A1 ", "location"),
            (" Sheet1!A1", None),
        ]
        for bad_target, kind in bad_cases:
            args = {"row": 1, "col": 1, "target": bad_target}
            if kind is not None:
                args["target_kind"] = kind
            with self.assertRaises(EngineError, msg=f"Must reject {bad_target!r} ({kind})") as err:
                self.op("hyperlink_set", **args)
            self.assertEqual(err.exception.body["code"], "INVALID_HYPERLINK")

        # Also verify direct-SQLite malformed URL rejects cleanly with INVALID_FORMAT (409), never ValueError.
        self.op("hyperlink_set", row=1, col=1, target="https://valid.example/")
        self.book.close()
        for bad_url in ("http://[invalid", "http://example.com:abc", "http://example.com:99999"):
            p_bad = Path(self.temp.name) / f"bad_{abs(hash(bad_url))}.dhwb"
            p_bad.write_bytes(self.path.read_bytes())
            with closing(sqlite3.connect(p_bad)) as db, db:
                db.execute(
                    "UPDATE dh_cell_attachments SET payload=? WHERE kind='hyperlink'",
                    (json.dumps({"target": bad_url, "target_kind": "url"}),),
                )
            with self.assertRaises(EngineError) as err:
                Workbook(p_bad)
            self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")
            self.assertEqual(err.exception.status, 409)

    def test_orphaned_rich_text_omitted_on_non_text_spilled_and_custom_text_format(self):
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "Hello"},
            {"row": 2, "col": 1, "source": "Hello"},
            {"row": 3, "col": 1, "source": "Hello"},
            {"row": 4, "col": 1, "source": "Hello", "style": {"format": "custom", "number_format": '"PREFIX: "@'}},
            {"row": 5, "col": 1, "source": "=SEQUENCE(2)"},
            {"row": 6, "col": 1, "source": "SpillTarget"},
        ])
        for r in (1, 2, 3, 4, 6):
            self.op("rich_text_set", row=r, col=1, runs=[{"start": 0, "end": 5, "style": {"bold": True}}])
        self.book.close()

        # Direct SQLite: overwrite rows 1..3 to number/boolean/formula, widen row 4 run past len("Hello"),
        # and delete row 6 cell so =SEQUENCE(2) spills into (6, 1) where orphaned rich_text sits.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='12345', kind='number' WHERE row=1 AND col=1")
            db.execute("UPDATE cells SET source='TRUE', kind='boolean' WHERE row=2 AND col=1")
            db.execute("UPDATE cells SET source='=\"Hello\"', kind='formula' WHERE row=3 AND col=1")
            db.execute(
                "UPDATE dh_cell_attachments SET payload=? WHERE row=4 AND col=1 AND kind='rich_text'",
                (json.dumps({"runs": [{"start": 0, "end": 12, "style": {"bold": True}}]}),),
            )
            db.execute("DELETE FROM cells WHERE row=6 AND col=1")

        with closing(Workbook(self.path)) as reopened:
            for req_curr in (False, True):
                res = reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 6, "c2": 1}, require_current=req_curr)
                by_row = {c["row"]: c for c in res["cells"]}
                self.assertNotIn("rich_text", by_row[1])
                self.assertNotIn("rich_text", by_row[2])
                self.assertNotIn("rich_text", by_row[3])
                # Row 4 display is "PREFIX: Hello" (len 13), but plain text value is "Hello" (len 5) -> clamped to 5!
                self.assertEqual(by_row[4]["display"], "PREFIX: Hello")
                self.assertEqual(by_row[4]["rich_text"]["runs"], [{"start": 0, "end": 5, "style": {"bold": True}}])
                # Row 6 is spilled value 2 from =SEQUENCE(2); orphaned rich_text must NOT be attached!
                self.assertEqual(by_row[6]["kind"], "spilled")
                self.assertNotIn("rich_text", by_row[6])

    def test_list_edit_values_preserves_commented_blank_cell_as_blank_not_null(self):
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "Name"}, {"row": 1, "col": 2, "source": "NoteCol"},
            {"row": 2, "col": 1, "source": "RowA"},
            {"row": 3, "col": 1, "source": "RowB"}, {"row": 3, "col": 2, "source": "OldVal"},
        ])
        # Row 2 col 2 is blank with a comment; Row 3 col 2 has text and its own comment.
        self.op("comment_add", row=2, col=2, text="Blank cell comment")
        self.op("comment_add", row=3, col=2, text="Dest comment")
        self.op("list_declare", id="T", spec={"r1": 1, "c1": 1, "r2": 3, "c2": 2, "header": True})

        copied = record_copy(
            self.book,
            {"id": "T", "expected_state": self.book.state(), "columns": [2]},
        )
        # copied['rows'][0][0] is the blank cell (row 2, col 2) with kind="blank" and a comment!
        self.assertEqual(copied["rows"][0][0]["kind"], "blank")
        recs = record_review(self.book, {"id": "T", "expected_state": self.book.state()})["records"]
        rid_row3 = next(r["id"] for r in recs if r["row"] == 3)

        self.op(
            "list_edit",
            id="T",
            record_ids=[rid_row3],
            columns=[2],
            mode="values",
            rows=[[copied["rows"][0][0]]],
        )
        # Row 3 col 2 must be cleared to blank (NOT kind="null"!), while preserving its destination comment!
        self.assertIsNone(self.book.raw(self.sheet, 3, 2))
        c3 = self.cell(3, 2)
        self.assertEqual(c3["kind"], "blank")
        self.assertEqual(c3["comment"]["entries"][0]["text"], "Dest comment")

    def test_undo_multi_cell_attachments_checks_bounds_once_after_loop(self):
        from unittest.mock import patch
        for r in range(1, 11):
            self.op("comment_add", row=r, col=1, text=f"Note {r}")
        # Cut/move all 10 comments to col 2 in one operation.
        self.op("move", r1=1, c1=1, r2=10, c2=1, row=1, col=2, cut_state=self.book.state())

        with patch("datahorizon.attachments.check_bounds", wraps=attachments.check_bounds) as spy:
            self.op("undo")
            self.assertEqual(spy.call_count, 1)
        for r in range(1, 11):
            self.assertEqual(self.cell(r, 1)["comment"]["entries"][0]["text"], f"Note {r}")
            self.assertIsNone(self.cell(r, 2))

    def test_noop_attachment_ops_do_not_wake_worker_or_touch_session(self):
        from unittest.mock import MagicMock, patch
        self.op("comment_add", row=1, col=1, text="Hello")
        self.op("comment_resolve", row=1, col=1, resolved=True)

        fake_worker = MagicMock()
        self.book.worker = fake_worker
        try:
            with patch.object(self.book.session, "on_commit", wraps=self.book.session.on_commit) as sess_spy:
                # No-op hyperlink_delete on empty cell (0 changes).
                res1 = self.op("hyperlink_delete", row=5, col=5)
                self.assertEqual(res1["deleted"], 0)
                # No-op comment_resolve setting resolved=True when already True (0 changes).
                self.op("comment_resolve", row=1, col=1, resolved=True)
                self.assertEqual(sess_spy.call_count, 0)
                # Note: worker.wake() is called pre-commit to release read cursor (1x per mutate),
                # NEVER post-commit on attachment-only ops (would be 2x per mutate otherwise).
                self.assertEqual(fake_worker.wake.call_count, 2)
        finally:
            self.book.worker = None

    def test_upgrade_from_v1_to_v14_and_failed_upgrade_rollback(self):
        p_v1 = Path(self.temp.name) / "v1.dhwb"
        with closing(sqlite3.connect(p_v1)) as db, db:
            from datahorizon.engine import SCHEMA
            db.executescript(SCHEMA)
            db.execute("INSERT INTO dh_meta VALUES(1,1,?,0)", (str(uuid.uuid4()),))
            db.execute("INSERT INTO sheets VALUES(?,?,0)", (str(uuid.uuid4()), "Sheet1"))

        # Failed attachment op (invalid hyperlink) leaves v1 untouched without upgrading!
        with closing(Workbook(p_v1)) as b:
            self.assertEqual(b.info()["format_version"], 1)
            with self.assertRaises(EngineError) as err:
                b.mutate({
                    "action": "hyperlink_set",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": b.state(),
                    "row": 1,
                    "col": 1,
                    "target": "javascript:alert(1)",
                })
            self.assertEqual(err.exception.body["code"], "INVALID_HYPERLINK")
            self.assertEqual(b.info()["format_version"], 1)
            self.assertFalse(attachments.has_table(b.db))

            # Successful attachment op upgrades v1 -> v14 atomically!
            b.mutate({
                "action": "hyperlink_set",
                "operation_id": str(uuid.uuid4()),
                "expected_state": b.state(),
                "row": 1,
                "col": 1,
                "target": "https://v1-to-v14.example/",
            })
            self.assertEqual(b.info()["format_version"], 14)
            self.assertEqual(b.store.schema, "main")

        with closing(Workbook(p_v1)) as reopened:
            self.assertEqual(reopened.info()["format_version"], 14)
            c = reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(c["hyperlink"]["target"], "https://v1-to-v14.example/")

    def test_direct_sqlite_utf8_cjk_comment_under_64kib_opens_cleanly(self):
        # 15,000 CJK chars = 45,000 UTF-8 bytes (< 64 KiB raw), which would exceed 64 KiB if ascii-escaped (\uXXXX = 90 KB).
        self.op("comment_add", row=1, col=1, text="init")
        self.book.close()
        cjk_text = "漢" * 15_000
        payload = json.dumps(
            {
                "resolved": False,
                "entries": [{
                    "id": str(uuid.uuid4()),
                    "author": "テスト",
                    "created_at": "2026-12-09T12:00:00Z",
                    "updated_at": None,
                    "text": cjk_text,
                }],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        self.assertLess(len(payload.encode("utf-8")), attachments.MAX_ATTACHMENT_PAYLOAD_BYTES)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE dh_cell_attachments SET payload=? WHERE kind='comment'", (payload,))
        with closing(Workbook(self.path)) as reopened:
            c = reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(c["comment"]["entries"][0]["text"], cjk_text)


if __name__ == "__main__":
    unittest.main()
