# SPDX-License-Identifier: GPL-3.0-only
"""Bounded and large_structure.py structural maintenance tests for v14 cell attachments."""

from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon import attachments
from datahorizon.engine import EngineError, MAX_COLS, MAX_ROWS, Workbook
from datahorizon.large_structure import needs_large


class AttachmentsStructureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "struct.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.sheet = self.book.sheet("Sheet1")

    def req(self, action, **kwargs):
        return {
            "action": action,
            "operation_id": str(uuid.uuid4()),
            "expected_state": self.book.state(),
            **kwargs,
        }

    def op(self, action, **kwargs):
        return self.book.mutate(self.req(action, **kwargs))

    def large_op(self, action, **kwargs):
        phases = []
        res = self.book.mutate(self.req(action, **kwargs), large_structure_progress=phases.append)
        return res, phases

    def admit(self, request):
        with self.book.lock:
            self.book.db.execute("BEGIN")
            try:
                return needs_large(self.book, request)
            finally:
                self.book.db.execute("ROLLBACK")

    def cell(self, row, col, sheet="Sheet1"):
        res = self.book.read(sheet, {"r1": row, "c1": col, "r2": row, "c2": col})
        return res["cells"][0] if res["cells"] else None

    def _seed_attachments_and_links(self):
        self.op("sheet_add", name="Sheet2")
        self.op("edit", cells=[
            {"row": 1, "col": 1, "source": "Header"},
            {"row": 3, "col": 2, "source": "RowThree"},
            {"row": 4, "col": 2, "source": "RowFour"},
            {"row": 5, "col": 3, "source": "RowFive"},
        ])
        # Attachments on Sheet1 rows 1, 3, 4, 5 (adjacent rows test PK collision-free shifting!).
        self.op("comment_add", row=1, col=1, text="Stay above")
        self.op("comment_add", row=3, col=2, text="Row 3 note")
        self.op("rich_text_set", row=3, col=2, runs=[{"start": 0, "end": 3, "style": {"bold": True}}])
        self.op("hyperlink_set", row=3, col=2, target="Sheet1!C5")
        self.op("comment_add", row=4, col=2, text="Row 4 note")
        self.op("hyperlink_set", row=4, col=2, target="C5:D7")  # unqualified same-sheet range
        self.op("rich_text_set", row=5, col=3, runs=[{"start": 0, "end": 4, "style": {"italic": True}}])
        self.op("hyperlink_set", row=5, col=3, target="TotalSales")  # defined name — stays intact
        # Cross-sheet hyperlinks on Sheet2.
        self.op("hyperlink_set", sheet="Sheet2", row=1, col=1, target="Sheet1!$B$3:$C$5")
        self.op("hyperlink_set", sheet="Sheet2", row=1, col=2, target="C5")  # unqualified on Sheet2 — stays intact!
        self.op("hyperlink_set", sheet="Sheet2", row=1, col=3, target="https://example.com/")

    # ------------------------------------------------------------------
    # 1. Bounded row/col insert & delete + internal location rewrites
    # ------------------------------------------------------------------

    def test_bounded_rows_and_columns_insert_delete_and_location_rewrite(self):
        self._seed_attachments_and_links()

        # Insert 2 rows at row 3: row 1 stays; rows 3,4,5 -> 5,6,7.
        self.op("rows_insert", sheet="Sheet1", start=3, count=2)
        self.assertEqual(self.cell(1, 1)["comment"]["entries"][0]["text"], "Stay above")
        self.assertIsNone(self.cell(3, 2))
        self.assertIsNone(self.cell(4, 2))

        c5 = self.cell(5, 2)
        self.assertEqual(c5["comment"]["entries"][0]["text"], "Row 3 note")
        self.assertEqual(c5["rich_text"]["runs"][0]["end"], 3)
        self.assertEqual(c5["hyperlink"]["target"], "Sheet1!C7")

        c6 = self.cell(6, 2)
        self.assertEqual(c6["comment"]["entries"][0]["text"], "Row 4 note")
        self.assertEqual(c6["hyperlink"]["target"], "C7:D9")

        c7 = self.cell(7, 3)
        self.assertEqual(c7["rich_text"]["runs"][0]["end"], 4)
        self.assertEqual(c7["hyperlink"]["target"], "TotalSales")

        # Cross-sheet link on Sheet2 rewritten; unqualified Sheet2 link & URL untouched.
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "Sheet1!$B$5:$C$7")
        self.assertEqual(self.cell(1, 2, "Sheet2")["hyperlink"]["target"], "C5")
        self.assertEqual(self.cell(1, 3, "Sheet2")["hyperlink"]["target"], "https://example.com/")

        # Delete row 6 (removes old row 4 note; row 7 shifts to row 6).
        self.op("rows_delete", sheet="Sheet1", start=6, count=1)
        self.assertEqual(self.cell(5, 2)["hyperlink"]["target"], "Sheet1!C6")
        self.assertEqual(self.cell(6, 3)["rich_text"]["runs"][0]["end"], 4)
        self.assertIsNone(self.cell(7, 3))
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "Sheet1!$B$5:$C$6")

        # Insert 2 columns at col 2: col 1 stays; col 2->4, col 3->5.
        self.op("columns_insert", sheet="Sheet1", start=2, count=2)
        self.assertEqual(self.cell(1, 1)["comment"]["entries"][0]["text"], "Stay above")
        self.assertIsNone(self.cell(5, 2))
        self.assertEqual(self.cell(5, 4)["comment"]["entries"][0]["text"], "Row 3 note")
        self.assertEqual(self.cell(5, 4)["hyperlink"]["target"], "Sheet1!E6")
        self.assertEqual(self.cell(6, 5)["rich_text"]["runs"][0]["end"], 4)
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "Sheet1!$D$5:$E$6")

        # Delete col 4 (removes row 5 col 4 attachments; col 5 -> col 4).
        self.op("columns_delete", sheet="Sheet1", start=4, count=1)
        self.assertEqual(self.cell(6, 4)["rich_text"]["runs"][0]["end"], 4)
        self.assertIsNone(self.cell(6, 5))
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "Sheet1!$D$5:$D$6")

    # ------------------------------------------------------------------
    # 2. GRID_OVERFLOW preflight on blank-cell attachments (bounded & large)
    # ------------------------------------------------------------------

    def test_grid_overflow_checked_for_attachments_bounded_and_large(self):
        # Place a comment on blank cell at bottom row MAX_ROWS and rightmost col MAX_COLS.
        self.op("comment_add", row=MAX_ROWS, col=1, text="Edge row")
        self.op("hyperlink_set", row=1, col=MAX_COLS, target="https://edge.example/")

        # Bounded rows_insert & columns_insert reject with GRID_OVERFLOW.
        with self.assertRaises(EngineError) as err:
            self.op("rows_insert", start=1, count=1)
        self.assertEqual(err.exception.body["code"], "GRID_OVERFLOW")

        with self.assertRaises(EngineError) as err:
            self.op("columns_insert", start=1, count=1)
        self.assertEqual(err.exception.body["code"], "GRID_OVERFLOW")

        # large_structure.py also rejects with GRID_OVERFLOW!
        with self.assertRaises(EngineError) as err:
            self.large_op("rows_insert", start=1, count=1)
        self.assertEqual(err.exception.body["code"], "GRID_OVERFLOW")

        with self.assertRaises(EngineError) as err:
            self.large_op("columns_insert", start=1, count=1)
        self.assertEqual(err.exception.body["code"], "GRID_OVERFLOW")

    # ------------------------------------------------------------------
    # 3. sheet_rename, sheet_duplicate, sheet_delete
    # ------------------------------------------------------------------

    def test_sheet_rename_duplicate_and_delete_bounded(self):
        self.op("sheet_add", name="Sheet2")
        self.op("edit", cells=[{"row": 1, "col": 1, "source": "Bold"}])
        self.op("rich_text_set", row=1, col=1, runs=[{"start": 0, "end": 4, "style": {"bold": True}}])
        self.op("comment_add", row=1, col=1, text="Note 1")
        self.op("hyperlink_set", row=1, col=1, target="Sheet1!A1:B2")
        self.op("hyperlink_set", row=2, col=1, target="Sheet2!C3")
        self.op("hyperlink_set", sheet="Sheet2", row=1, col=1, target="Sheet1!D4")
        self.op("hyperlink_set", sheet="Sheet2", row=1, col=2, target="Sheet1!LocalName")
        self.op("hyperlink_set", sheet="Sheet2", row=1, col=3, target="GlobalName")

        # Rename Sheet1 -> "Q1 Report" (needs quoting).
        self.op("sheet_rename", sheet="Sheet1", name="Q1 Report")
        self.assertEqual(self.cell(1, 1, "Q1 Report")["hyperlink"]["target"], "'Q1 Report'!A1:B2")
        self.assertEqual(self.cell(2, 1, "Q1 Report")["hyperlink"]["target"], "Sheet2!C3")
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "'Q1 Report'!D4")
        self.assertEqual(self.cell(1, 2, "Sheet2")["hyperlink"]["target"], "'Q1 Report'!LocalName")
        self.assertEqual(self.cell(1, 3, "Sheet2")["hyperlink"]["target"], "GlobalName")

        # Rename "Q1 Report" -> "O'Brien" (escaped single quote).
        self.op("sheet_rename", sheet="Q1 Report", name="O'Brien")
        self.assertEqual(self.cell(1, 1, "O'Brien")["hyperlink"]["target"], "'O''Brien'!A1:B2")
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "'O''Brien'!D4")

        # Duplicate "O'Brien" -> "CopySheet": copies all 3 attachments and retargets same-sheet links only.
        self.op("sheet_duplicate", sheet="O'Brien", name="CopySheet")
        c_dup = self.cell(1, 1, "CopySheet")
        self.assertEqual(c_dup["rich_text"]["runs"][0]["end"], 4)
        self.assertEqual(c_dup["comment"]["entries"][0]["text"], "Note 1")
        self.assertEqual(c_dup["hyperlink"]["target"], "CopySheet!A1:B2")
        # Cross-sheet link on copy stays pointing at Sheet2!
        self.assertEqual(self.cell(2, 1, "CopySheet")["hyperlink"]["target"], "Sheet2!C3")
        # Original sheet unchanged.
        self.assertEqual(self.cell(1, 1, "O'Brien")["hyperlink"]["target"], "'O''Brien'!A1:B2")

        # Delete "O'Brien": cascades its attachments; Sheet2 cross-sheet link stays stored cleanly.
        obrien_id = self.book.sheet("O'Brien")
        self.op("sheet_delete", sheet="O'Brien")
        self.assertEqual(
            self.book.db.execute("SELECT count(*) FROM dh_cell_attachments WHERE sheet_id=?", (obrien_id,)).fetchone()[0],
            0,
        )
        self.assertEqual(self.cell(1, 1, "Sheet2")["hyperlink"]["target"], "'O''Brien'!D4")

        # Reopen passes full validation cleanly.
        self.book.close()
        with closing(Workbook(self.path)) as reopened:
            self.assertEqual(reopened.info()["format_version"], 14)

    # ------------------------------------------------------------------
    # 4. large_structure.py admission (>10k attachments) & execution
    # ------------------------------------------------------------------

    def test_large_structure_admission_and_shift_duplicate_delete_with_over_10k_attachments(self):
        # Upgrade to v14, then seed 10,001 attachments directly in SQLite (no cells needed!).
        self.op("sheet_add", name="Other")
        self.op("hyperlink_set", sheet="Other", row=1, col=1, target="Sheet1!A5000")
        comment_json = json.dumps({
            "resolved": False,
            "entries": [{
                "id": "11111111-2222-4333-8444-555555555555",
                "author": "Bulk",
                "created_at": "2026-12-09T12:00:00Z",
                "updated_at": None,
                "text": "Bulk note",
            }],
        })
        with self.book.db:
            self.book.db.execute("BEGIN")
            self.book.db.executemany(
                "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES(?,?,1,'comment',?)",
                ((self.sheet, r, comment_json) for r in range(1, 10_002)),
            )
            self.book.db.execute(
                "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES(?,5000,2,'hyperlink',?)",
                (self.sheet, json.dumps({"target": "Sheet1!A5000", "target_kind": "location"})),
            )

        # needs_large detects > 10,000 attachments!
        ins_req = self.req("rows_insert", sheet="Sheet1", start=1, count=10)
        self.assertTrue(self.admit(ins_req))

        # Bounded path without large_structure_progress rejects with LIMIT.
        with self.assertRaises(EngineError) as err:
            self.book.mutate(ins_req)
        self.assertEqual(err.exception.body["code"], "LIMIT")

        # Large path shifts all 10,002 attachments cleanly and rewrites both local & cross-sheet location links!
        _, phases = self.large_op("rows_insert", sheet="Sheet1", start=1, count=10)
        self.assertEqual(phases[0], "planning")
        self.assertEqual(phases[-1], "committing")
        min_r, max_r, cnt = self.book.db.execute(
            "SELECT min(row), max(row), count(*) FROM dh_cell_attachments WHERE sheet_id=? AND kind='comment'",
            (self.sheet,),
        ).fetchone()
        self.assertEqual((min_r, max_r, cnt), (11, 10_011, 10_001))
        self.assertEqual(self.cell(5010, 2, "Sheet1")["hyperlink"]["target"], "Sheet1!A5010")
        self.assertEqual(self.cell(1, 1, "Other")["hyperlink"]["target"], "Sheet1!A5010")

        # Large rows_delete removes rows 11..20 (10 comments) and shifts remaining back by 10!
        self.large_op("rows_delete", sheet="Sheet1", start=11, count=10)
        min_r, max_r, cnt = self.book.db.execute(
            "SELECT min(row), max(row), count(*) FROM dh_cell_attachments WHERE sheet_id=? AND kind='comment'",
            (self.sheet,),
        ).fetchone()
        self.assertEqual((min_r, max_r, cnt), (11, 10_001, 9_991))
        self.assertEqual(self.cell(5000, 2, "Sheet1")["hyperlink"]["target"], "Sheet1!A5000")
        self.assertEqual(self.cell(1, 1, "Other")["hyperlink"]["target"], "Sheet1!A5000")

        # Large columns_insert shifts col 1->3, col 2->4 and rewrites location col A->C!
        self.large_op("columns_insert", sheet="Sheet1", start=1, count=2)
        self.assertEqual(self.cell(5000, 4, "Sheet1")["hyperlink"]["target"], "Sheet1!C5000")
        self.assertEqual(self.cell(1, 1, "Other")["hyperlink"]["target"], "Sheet1!C5000")

        # Large sheet_duplicate copies all attachments & retargets same-sheet link!
        self.large_op("sheet_duplicate", sheet="Sheet1", name="BigCopy")
        big_copy_id = self.book.sheet("BigCopy")
        self.assertEqual(
            self.book.db.execute("SELECT count(*) FROM dh_cell_attachments WHERE sheet_id=?", (big_copy_id,)).fetchone()[0],
            9_992,
        )
        self.assertEqual(self.cell(5000, 4, "BigCopy")["hyperlink"]["target"], "BigCopy!C5000")

        # Large sheet_delete cascades all attachments on BigCopy cleanly!
        self.large_op("sheet_delete", sheet="BigCopy")
        self.assertEqual(
            self.book.db.execute("SELECT count(*) FROM dh_cell_attachments WHERE sheet_id=?", (big_copy_id,)).fetchone()[0],
            0,
        )

        # Reopen verifies full single-pass validation passes cleanly on 10k+ attachments.
        self.book.close()
        with closing(Workbook(self.path)) as reopened:
            self.assertEqual(reopened.info()["format_version"], 14)

    def test_on_structure_after_hook_failure_rolls_back_attachment_shifts_and_rewrites(self):
        handler = Path(self.temp.name) / "struct_reject.py"
        handler.write_text(
            "def on_change(context, changes):\n"
            "    pass\n"
            "def on_structure(context, event):\n"
            "    if event['phase'] == 'after':\n"
            "        raise RuntimeError('Reject structural change')\n"
        )
        hpath = Path(self.temp.name) / "hooked_struct.dhwb"
        with closing(Workbook(hpath, create=True, handler=handler)) as hb:
            def hop(action, **kw):
                return hb.mutate({"action": action, "operation_id": str(uuid.uuid4()), "expected_state": hb.state(), **kw})

            hop("edit", cells=[{"row": 3, "col": 1, "source": "Keep"}])
            hop("comment_add", row=3, col=1, text="Stay at row 3")
            hop("hyperlink_set", row=3, col=1, target="Sheet1!A3")

            with self.assertRaises(EngineError) as err:
                hop("rows_insert", sheet="Sheet1", start=1, count=5)
            self.assertEqual(err.exception.body["outcome"], "rolled_back")

            # Both attachment position and hyperlink target rolled back cleanly.
            c3 = hb.read("Sheet1", {"r1": 3, "c1": 1, "r2": 3, "c2": 1})["cells"][0]
            self.assertEqual(c3["comment"]["entries"][0]["text"], "Stay at row 3")
            self.assertEqual(c3["hyperlink"]["target"], "Sheet1!A3")
            self.assertEqual(hb.read("Sheet1", {"r1": 8, "c1": 1, "r2": 8, "c2": 1})["cells"], [])

    def test_sheet_duplicate_rejects_hyperlink_exceeding_64kib_or_4096_chars_atomically(self):
        # 1. Target near 4096 chars: duplicating "S" -> "LongerSheetNameHere" pushes target > 4096 -> INVALID_HYPERLINK.
        self.op("sheet_rename", sheet="Sheet1", name="S")
        long_body = "N" * (attachments.MAX_HYPERLINK_TARGET_CHARS - len("S!"))
        self.op("hyperlink_set", sheet="S", row=1, col=1, target="S!" + long_body)
        with self.assertRaises(EngineError) as err:
            self.op("sheet_duplicate", sheet="S", name="LongerSheetNameHere")
        self.assertEqual(err.exception.body["code"], "INVALID_HYPERLINK")
        self.assertEqual([s["name"] for s in self.book.info()["sheets"]], ["S"])

        # 2. Payload near 64 KiB (via escaped non-ASCII display/tooltip + short sheet name):
        # duplicating "S" -> "VeryLongSheetNameForOverflow" pushes encoded JSON > 64 KiB -> LIMIT!
        self.op("hyperlink_delete", sheet="S", row=1, col=1)
        # Each "\u4e00" takes 6 bytes in encoded(); 4096 + 4096 + 1024 = 9216 chars -> 55,296 bytes.
        # Use direct SQLite with a near-64 KiB JSON payload (65,525 bytes raw, valid hyperlink with non-ASCII).
        sid = self.book.sheet("S")
        # Build a valid hyperlink whose encoded() is within a few bytes of 65,536:
        # 4096 target + 4096 display + 1024 tooltip = 9216 chars; with 6-byte \uXXXX escapes max ~55 KiB in ASCII.
        # To hit 64 KiB with valid schema: put 65,525 bytes using raw UTF-8 + whitespace? Wait: encoded() strips whitespace.
        # Wait: 4096 + 4096 + 1024 = 9,216 chars * 6 bytes = 55,296 bytes, UNLESS characters are non-BMP (surrogate pairs \uD83D\uDE00 = 12 bytes per char in json.dumps ensure_ascii=True!!).
        # 4,096 emoji in display (49,152 bytes) + 1,024 emoji in tooltip (12,288 bytes) + ~340 emoji in target (~4,080 bytes) = 65,520 bytes!!
        emoji = "\U0001F600"
        disp = emoji * 4096
        tip = emoji * 1024
        # Tune target body so encoded payload is right under 65,536 bytes (~65,530 bytes).
        base_overhead = len(
            json.dumps(
                {"target": "S!", "target_kind": "location", "display": disp, "tooltip": tip},
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        # Fill remaining bytes with emoji (12 bytes each) + ASCII 'A' (1 byte each) to land at 65,532 bytes!
        rem = attachments.MAX_ATTACHMENT_PAYLOAD_BYTES - base_overhead - 4
        n_emoji = rem // 12
        n_ascii = rem % 12
        near_max_target = "S!" + (emoji * n_emoji) + ("A" * n_ascii)
        self.assertLessEqual(len(near_max_target), attachments.MAX_HYPERLINK_TARGET_CHARS)
        self.op("hyperlink_set", sheet="S", row=1, col=1, target=near_max_target, display=disp, tooltip=tip)

        with self.assertRaises(EngineError) as err:
            self.op("sheet_duplicate", sheet="S", name="LongerSheetName")
        self.assertEqual(err.exception.body["code"], "LIMIT")
        # Transaction rolled back cleanly; workbook still has only "S" and opens cleanly.
        self.assertEqual([s["name"] for s in self.book.info()["sheets"]], ["S"])
        self.book.close()
        with closing(Workbook(self.path)) as reopened:
            self.assertEqual(reopened.info()["format_version"], 14)

    def test_needs_large_accounts_for_over_10k_cross_sheet_hyperlinks(self):
        self.op("sheet_add", name="Links")
        self.op("hyperlink_set", sheet="Links", row=1, col=1, target="Sheet1!A1")
        links_id = self.book.sheet("Links")
        hl_json = json.dumps({"target": "Sheet1!A1", "target_kind": "location"})
        with self.book.db:
            self.book.db.execute("BEGIN")
            self.book.db.executemany(
                "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES(?,?,1,'hyperlink',?)",
                ((links_id, r, hl_json) for r in range(2, 10_003)),
            )
        # Sheet1 has 0 cells and 0 attachments, yet >10,000 cross-sheet hyperlinks on Links trigger needs_large!
        req = self.req("rows_insert", sheet="Sheet1", start=1, count=1)
        self.assertTrue(self.admit(req))
        self.large_op("rows_insert", sheet="Sheet1", start=1, count=1)
        self.assertEqual(self.cell(10_002, 1, "Links")["hyperlink"]["target"], "Sheet1!A2")


if __name__ == "__main__":
    unittest.main()
