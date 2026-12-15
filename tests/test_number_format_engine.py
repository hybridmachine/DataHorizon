# SPDX-License-Identifier: GPL-3.0-only
"""Engine, style validation, section-color, and v12 upgrade tests for Increment 4 (PR 4A)."""

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))

from datahorizon.engine import EngineError, Workbook, display, display_with_style
from datahorizon.format_codes import (
    BUILTIN_CODE_TO_ID,
    BUILTIN_NUM_FMTS,
    LOCALE_DEPENDENT_BUILTIN_IDS,
    format_cell_display,
    format_value,
    parse_format_code,
    resolve_section_color,
    safe_classify_format_code,
)
from datahorizon.formats import exact_named_number_style, number_format_code, style_is_text_format, style_temporal_kind
from datahorizon.recovery import inspect_native
from datahorizon.styles import (
    MAX_NUMBER_FORMAT_LENGTH,
    merge_effective_style,
    normalize_style,
    patch_style,
    style_needs_v12,
    validate_style,
)
from datahorizon.temporal import Temporal


class NumberFormatEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "book.dhwb"

    def tearDown(self):
        self.tmp.cleanup()

    def test_builtin_catalog_and_section_colors(self):
        # Every standard ECMA-376 built-in ID 0..22, 37..49 exists and parses cleanly.
        for num_id in (*range(0, 23), *range(37, 50)):
            code = BUILTIN_NUM_FMTS[num_id]
            parsed = parse_format_code(code)
            self.assertIsNotNone(parsed)
            self.assertIn(code, BUILTIN_CODE_TO_ID)
        # Locale-dependent CJK IDs exist and are marked locale-dependent.
        for num_id in (*range(27, 37), *range(50, 59)):
            self.assertIn(num_id, LOCALE_DEPENDENT_BUILTIN_IDS)
            self.assertIn(num_id, BUILTIN_NUM_FMTS)
        # Named and indexed colors map to standard Excel 56-color palette (lowercase #rrggbb).
        self.assertEqual(resolve_section_color("Red"), "#ff0000")
        self.assertEqual(resolve_section_color("Blue"), "#0000ff")
        self.assertEqual(resolve_section_color("Black"), "#000000")
        self.assertEqual(resolve_section_color("Color1"), "#000000")
        self.assertEqual(resolve_section_color("Color3"), "#ff0000")
        self.assertEqual(resolve_section_color("Color10"), "#008000")
        self.assertEqual(resolve_section_color("Color56"), "#333333")
        self.assertIsNone(resolve_section_color(None))
        self.assertIsNone(resolve_section_color("Color0"))
        self.assertIsNone(resolve_section_color("Color57"))

    def test_accounting_repeat_space_in_cell_display_vs_text_function(self):
        code = BUILTIN_NUM_FMTS[44]  # _($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)
        # TEXT() keeps exact existing output (repeat token omitted).
        self.assertEqual(format_value(1234.56, code).text, " $1,234.56 ")
        # Cell display emits a single space for `* ` so currency symbol and digits separate cleanly.
        text_pos, col_pos = format_cell_display(1234.56, code)
        self.assertEqual(text_pos, " $ 1,234.56 ")
        self.assertIsNone(col_pos)
        text_neg, _ = format_cell_display(-1234.56, code)
        self.assertEqual(text_neg, " $ (1,234.56)")
        text_zero, _ = format_cell_display(0, code)
        self.assertEqual(text_zero, " $ -   ")

    def test_locale_dbnum_telemetry_uninterpreted_and_temporal_edge_cases(self):
        p_euro = parse_format_code("[$€-407]#,##0.00")
        self.assertTrue(p_euro.has_locale_tag)
        self.assertFalse(p_euro.has_dbnum)
        self.assertEqual(format_cell_display(1234.5, "[$€-407]#,##0.00"), ("€1,234.50", None))

        p_cur_no_locale = parse_format_code("[$€]#,##0.00")
        self.assertFalse(p_cur_no_locale.has_locale_tag)

        p_db = parse_format_code("[DBNum1]#,##0")
        self.assertTrue(p_db.has_dbnum)

        # Uninterpreted format code falls back safely to General display with no error.
        bad = "[BogusToken]#,##0"
        self.assertEqual(safe_classify_format_code(bad), "uninterpreted")
        self.assertEqual(format_cell_display(42.5, bad), ("42.5", None))
        self.assertEqual(format_cell_display("hello", bad), ("hello", None))

        # Blank cells stay empty; booleans stay TRUE/FALSE.
        self.assertEqual(format_cell_display(None, "0.00"), ("", None))
        self.assertEqual(format_cell_display(True, "0.00"), ("TRUE", None))
        self.assertEqual(format_cell_display(False, "0.00"), ("FALSE", None))

        # Negative date serial displays #### (preserving section color if present).
        self.assertEqual(format_cell_display(-5, "[Red]yyyy-mm-dd"), ("####", "#ff0000"))

        # Pre-1900 native ISO Temporal renders cleanly in calendar formats.
        pre1900 = Temporal("1850-05-15", "date")
        self.assertEqual(format_cell_display(pre1900, "mmm d, yyyy"), ("May 15, 1850", None))

    def test_exact_named_aliases_and_classification(self):
        self.assertEqual(exact_named_number_style("General"), {})
        self.assertEqual(exact_named_number_style("@"), {"format": "text"})
        self.assertEqual(exact_named_number_style("0.00"), {"format": "fixed2"})
        self.assertEqual(exact_named_number_style("0.00%"), {"format": "percent2"})
        self.assertEqual(exact_named_number_style("#,##0.00"), {"format": "number", "decimals": 2, "grouping": True})
        self.assertEqual(exact_named_number_style("yyyy-mm-dd"), {"format": "date_iso"})
        # Lossy Excel date/time codes must NOT alias onto date_iso/time24 anymore.
        self.assertIsNone(exact_named_number_style("d-mmm-yy"))
        self.assertIsNone(exact_named_number_style("h:mm AM/PM"))
        self.assertIsNone(exact_named_number_style("m/d/yy h:mm"))
        self.assertIsNone(exact_named_number_style("#,##0.00;[Red]-#,##0.00"))

        self.assertTrue(style_is_text_format({"format": "text"}))
        self.assertTrue(style_is_text_format({"format": "custom", "number_format": '"ID-"@'}))
        self.assertFalse(style_is_text_format({"format": "custom", "number_format": "0.00"}))

        self.assertEqual(style_temporal_kind({"format": "custom", "number_format": "d-mmm-yy"}), "date")
        self.assertEqual(style_temporal_kind({"format": "custom", "number_format": "h:mm AM/PM"}), "time")
        self.assertEqual(style_temporal_kind({"format": "custom", "number_format": "m/d/yy h:mm"}), "datetime")
        # Elapsed time stays numeric (not converted to Temporal).
        self.assertIsNone(style_temporal_kind({"format": "custom", "number_format": "[h]:mm:ss"}))
        self.assertEqual(number_format_code({"format": "custom", "number_format": "# ?/?"}), "# ?/?")

    def test_style_validation_mutual_exclusions_and_patching(self):
        valid = {"format": "custom", "number_format": "#,##0.00;[Red]-#,##0.00"}
        self.assertEqual(normalize_style(valid), valid)
        self.assertTrue(style_needs_v12(valid))
        self.assertFalse(style_needs_v12({"format": "fixed2"}))

        # Uninterpreted codes remain valid to store verbatim for round-trip preservation.
        uninterp = {"format": "custom", "number_format": "[Unknown]0.00"}
        self.assertEqual(validate_style(uninterp), uninterp)

        invalid_cases = [
            {"format": "custom"},
            {"format": "custom", "number_format": ""},
            {"format": "custom", "number_format": "0" * (MAX_NUMBER_FORMAT_LENGTH + 1)},
            {"format": "custom", "number_format": "0.00\n"},
            {"format": "custom", "number_format": "0.00\x00"},
            {"format": "custom", "number_format": 123},
            {"format": "number", "number_format": "0.00"},
            {"number_format": "0.00"},
            {"format": "custom", "number_format": "0.00", "decimals": 2},
            {"format": "custom", "number_format": "0.00", "grouping": True},
            {"format": "custom", "number_format": "0.00", "currency": "USD"},
        ]
        for bad in invalid_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(EngineError) as ctx:
                    validate_style(bad)
                self.assertEqual(ctx.exception.body["code"], "INVALID_STYLE")

        # Patching from named numeric -> custom clears decimals/grouping/currency.
        base_num = {"format": "currency", "decimals": 2, "grouping": True, "currency": "USD", "bold": True}
        patched = patch_style(base_num, {"format": "custom", "number_format": "# ?/?"})
        self.assertEqual(patched, {"format": "custom", "number_format": "# ?/?", "bold": True})

        # Patching from custom -> named clears number_format.
        reverted = patch_style(patched, {"format": "fixed2"})
        self.assertEqual(reverted, {"format": "fixed2", "bold": True})

    def _mutate(self, book, op_id, **payload):
        return book.mutate({"operation_id": op_id, "expected_state": book.state(), **payload})

    def test_v12_auto_upgrade_undo_section_color_and_effective_style(self):
        book = Workbook(self.path, create=True)
        try:
            self.assertEqual(book.info()["format_version"], 9)
            self._mutate(
                book,
                "op-1",
                action="edit",
                sheet="Sheet1",
                cells=[
                    {
                        "row": 1, "col": 1, "source": "-1234.5",
                        "style": {
                            "format": "custom",
                            "number_format": "#,##0.00;[Red]-#,##0.00",
                            "text_color": "#0000ff",
                        },
                    },
                    {
                        "row": 2, "col": 1, "source": "1234.5",
                        "style": {
                            "format": "custom",
                            "number_format": "#,##0.00;[Red]-#,##0.00",
                            "text_color": "#0000ff",
                        },
                    },
                    {
                        "row": 3, "col": 1, "source": "=-A2",
                        "style": {
                            "format": "custom",
                            "number_format": "#,##0.00;[Color10]-#,##0.00",
                        },
                    },
                ],
            )
            self.assertEqual(book.info()["format_version"], 12)

            rng = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 1})
            by_row = {c["row"]: c for c in rng["cells"]}

            # Row 1: negative number -> section color [Red] overrides stored blue text_color in effective_style only.
            self.assertEqual(by_row[1]["display"], "-1,234.50")
            self.assertEqual(by_row[1]["style"]["text_color"], "#0000ff")
            self.assertEqual(by_row[1]["effective_style"]["text_color"], "#ff0000")

            # Row 2: positive number -> no section color; stored blue text_color applies; effective_style omitted when no defaults.
            self.assertEqual(by_row[2]["display"], "1,234.50")
            self.assertEqual(by_row[2]["style"]["text_color"], "#0000ff")
            self.assertNotIn("effective_style", by_row[2])

            # Row 3: formula returning negative number -> [Color10] (#008000) emitted on effective_style.
            self.assertEqual(by_row[3]["display"], "-1,234.50")
            self.assertEqual(by_row[3]["effective_style"]["text_color"], "#008000")

            # Undo reverses edits without downgrading format_version below 12.
            self._mutate(book, "op-undo", action="undo")
            self.assertEqual(book.info()["format_version"], 12)
            self.assertEqual(book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 1})["cells"], [])

            # Redo restores custom formats cleanly.
            self._mutate(book, "op-redo", action="redo")
            rng2 = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})
            self.assertEqual(rng2["cells"][0]["display"], "-1,234.50")
            self.assertEqual(rng2["cells"][0]["effective_style"]["text_color"], "#ff0000")
        finally:
            book.close()

        # Reopen confirms v12 persists and inspects cleanly.
        inspected = inspect_native(self.path)
        self.assertEqual(inspected["format_version"], 12)
        self.assertTrue(inspected["inputs"]["inputs_valid"])

    def test_sheet_styles_custom_format_text_entry_spills_and_find(self):
        book = Workbook(self.path, create=True)
        try:
            # Column 1 default: custom text format `"ID-"@` -> triggers v12 auto-upgrade.
            self._mutate(
                book,
                "op-col1",
                action="sheet_styles_set",
                sheet="Sheet1",
                axis="column",
                ranges=[[1, 1]],
                style={"format": "custom", "number_format": '"ID-"@'},
            )
            self.assertEqual(book.info()["format_version"], 12)

            # Column 2 default: colored negative accounting format.
            self._mutate(
                book,
                "op-col2",
                action="sheet_styles_set",
                sheet="Sheet1",
                axis="column",
                ranges=[[2, 2]],
                style={"format": "custom", "number_format": "$#,##0.00;[Red]($#,##0.00)"},
            )

            # Auto entry `00123` into column 1 stays text because effective custom format classifies as text.
            self._mutate(
                book,
                "op-entries",
                action="edit",
                sheet="Sheet1",
                cells=[
                    {"row": 1, "col": 1, "source": "00123"},
                    {"row": 1, "col": 2, "source": "=SEQUENCE(2,1,-10,20)"},
                    # Entering "25%" on a custom-formatted cell must NOT overwrite its custom format.
                    {
                        "row": 3, "col": 3, "source": "25%",
                        "style": {"format": "custom", "number_format": "0.000"},
                    },
                ],
            )

            rng = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 3})
            cells = {(c["row"], c["col"]): c for c in rng["cells"]}

            self.assertEqual(cells[(1, 1)]["kind"], "text")
            self.assertEqual(cells[(1, 1)]["value"], "00123")
            self.assertEqual(cells[(1, 1)]["display"], "ID-00123")

            # Anchor cell (1,2) = -10 -> red ($10.00) via column default; spilled cell (2,2) = 10 -> $10.00.
            self.assertEqual(cells[(1, 2)]["display"], "($10.00)")
            self.assertEqual(cells[(1, 2)]["effective_style"]["text_color"], "#ff0000")
            self.assertEqual(cells[(2, 2)]["kind"], "spilled")
            self.assertEqual(cells[(2, 2)]["display"], "$10.00")
            self.assertNotIn("text_color", cells[(2, 2)]["effective_style"])

            # Custom format preserved on "25%" entry.
            self.assertEqual(cells[(3, 3)]["style"]["format"], "custom")
            self.assertEqual(cells[(3, 3)]["display"], "0.250")

            # Find in display finds custom-formatted values (both cell-level and column-default / spilled).
            found = book.find("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 3, "needle": "0.250", "field": "display"})
            self.assertEqual(len(found["matches"]), 1)
            self.assertEqual((found["matches"][0]["row"], found["matches"][0]["col"]), (3, 3))

            found_id = book.find("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 3, "needle": "ID-00123", "field": "display"})
            self.assertEqual(len(found_id["matches"]), 1)
            self.assertEqual((found_id["matches"][0]["row"], found_id["matches"][0]["col"]), (1, 1))

            found_spill = book.find("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 3, "needle": "$10.00", "field": "display"})
            self.assertEqual(len(found_spill["matches"]), 2)
        finally:
            book.close()

    def test_v12_gate_and_corrupted_custom_format_rejected(self):
        book = Workbook(self.path, create=True)
        try:
            self._mutate(
                book,
                "op-s",
                action="sheet_styles_set",
                sheet="Sheet1",
                axis="column",
                ranges=[[1, 1]],
                style={"format": "custom", "number_format": "0.000"},
            )
        finally:
            book.close()

        # Downgrading format_version to 11 while sheet_styles holds a v12 custom format must reject on open.
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("UPDATE dh_meta SET format_version=11")
            conn.commit()
        with self.assertRaises(EngineError) as ctx:
            Workbook(self.path)
        self.assertEqual(ctx.exception.body["code"], "INVALID_FORMAT")

        # Restore v12, then corrupt a cell's style JSON with missing number_format -> recovery inspect flags issue.
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("UPDATE dh_meta SET format_version=12")
            sid = conn.execute("SELECT id FROM sheets LIMIT 1").fetchone()[0]
            conn.execute(
                "INSERT INTO cells VALUES(?,?,?,?,?,?)",
                (sid, 1, 1, "42", "number", json.dumps({"format": "custom"})),
            )
            conn.commit()
        inspected = inspect_native(self.path)
        self.assertFalse(inspected["inputs"]["inputs_valid"])
        self.assertEqual(inspected["inputs"]["issues"][0]["code"], "INVALID_STYLE")

    def test_pr4a_review_regressions(self):
        # 1. patch_style / merge_effective_style: decimals/grouping/currency patch overrides custom format cleanly.
        merged = patch_style({"format": "custom", "number_format": "$#,##0.00"}, {"decimals": 3})
        self.assertEqual(merged, {"decimals": 3})
        eff = merge_effective_style({"format": "custom", "number_format": "$#,##0.00"}, {}, {"decimals": 3})
        self.assertEqual(eff, {"decimals": 3})

        # 2. style_is_text_format must NOT treat multi-section General;General;General;@ or ;;;@ as text entry.
        self.assertFalse(style_is_text_format({"format": "custom", "number_format": "General;General;General;@"}))
        self.assertFalse(style_is_text_format({"format": "custom", "number_format": ";;;@"}))
        self.assertTrue(style_is_text_format({"format": "custom", "number_format": '"ID-"@'}))

        # 3. 00:00:00 Temporal flows through zero section; pre-1900 elapsed renders #### with section color.
        txt, col = format_cell_display(Temporal("00:00:00", "time"), 'hh:mm:ss;hh:mm:ss;[Blue]"Midnight"')
        self.assertEqual((txt, col), ("Midnight", "#0000ff"))
        txt_e, col_e = format_cell_display(Temporal("1850-05-15T12:30:00", "datetime"), "[Red][h]:mm:ss")
        self.assertEqual((txt_e, col_e), ("####", "#ff0000"))

        # 4. @ amplification is bounded (no multi-megabyte allocation).
        txt_amp, _ = format_cell_display("A" * 1000, "@" * 200)
        self.assertEqual(txt_amp, "####")

        # 5. Cell-level v12 gate on < v12 workbooks (Workbook open & inspect_native) + replace_all(display) guard.
        book = Workbook(self.path, create=True)
        try:
            self._mutate(
                book,
                "op-cell-v12",
                action="edit",
                sheet="Sheet1",
                cells=[{"row": 1, "col": 1, "source": "00123", "kind": "text", "style": {"format": "custom", "number_format": '"ID-"@'}}],
            )
            # replace_all(field="display") rejects formatted text displays instead of corrupting source.
            with self.assertRaises(EngineError) as err:
                self._mutate(
                    book,
                    "op-rep-disp",
                    action="replace_all",
                    sheet="Sheet1",
                    r1=1,
                    c1=1,
                    r2=1,
                    c2=1,
                    needle="123",
                    replacement="999",
                    field="display",
                )
            self.assertEqual(err.exception.body["code"], "DISPLAY_REPLACEMENT_UNSUPPORTED")
        finally:
            book.close()

        # Cell-only v12 file downgraded to v11 (no sheet_styles) must reject on open!
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("UPDATE dh_meta SET format_version=11")
            conn.commit()
        with self.assertRaises(EngineError) as ctx:
            Workbook(self.path)
        self.assertEqual(ctx.exception.body["code"], "INVALID_FORMAT")


if __name__ == "__main__":
    unittest.main()
