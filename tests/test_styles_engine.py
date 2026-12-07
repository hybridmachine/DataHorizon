# SPDX-License-Identifier: GPL-3.0-only
"""PR 3A tests: native format v11 cell styles, sheet_styles RLE defaults, cascade, Undo, and structural transforms."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from datahorizon import borders, styles
from datahorizon.engine import EngineError, Workbook


def mutate(book, action, **args):
    op_id = f"{action}-{book.state()}-{len(book.undo)}-{len(book.redo)}"
    return book.mutate({"action": action, "operation_id": op_id, "expected_state": book.state(), **args})


class V11StyleValidationTests(unittest.TestCase):
    def test_all_v11_alignment_font_border_fill_properties_validate(self):
        for align in styles.ALL_ALIGNS:
            styles.validate_style({"align": align})
        for valign in styles.VALIGNS:
            styles.validate_style({"valign": valign})
        for ul in styles.UNDERLINES:
            styles.validate_style({"underline": ul})
        for va in styles.VERT_ALIGNS:
            styles.validate_style({"vert_align": va})
        for size in (1, 1.5, 8.5, 10.5, 11, 72, 409, 408.5):
            styles.validate_style({"font_size": size})
        for side in borders.ALL_BORDER_SIDES:
            for line in borders.BORDER_STYLES:
                styles.validate_style({f"border_{side}": line, f"border_{side}_color": "#1122aa"})
        for pat in styles.PATTERN_NAMES:
            styles.validate_style({"fill": {"type": "pattern", "pattern": pat, "fg_color": "#ff0000", "bg_color": "#00ff00"}})
        styles.validate_style({
            "fill": {
                "type": "gradient",
                "gradient_type": "linear",
                "degree": 45,
                "stops": [{"position": 0.0, "color": "#112233"}, {"position": 1.0, "color": "#ddeeff"}],
            }
        })
        styles.validate_style({
            "fill": {
                "type": "gradient",
                "gradient_type": "path",
                "left": 0.5, "right": 0.5, "top": 0.5, "bottom": 0.5,
                "stops": [
                    {"position": 0.0, "color": "#ffffff"},
                    {"position": 0.5, "color": "#888888"},
                    {"position": 1.0, "color": "#000000"},
                ],
            }
        })
        styles.validate_style({"indent": 0, "rotation": -90, "strike": True, "shrink_to_fit": True})
        styles.validate_style({"vertical_text": True, "indent": 250})

    def test_invalid_styles_and_mutual_exclusions_rejected(self):
        bad_cases = [
            {"font_size": 0.5},
            {"font_size": 409.5},
            {"font_size": 10.25},
            {"font_size": True},
            {"font_size": float("nan")},
            {"valign": "center"},
            {"indent": -1},
            {"indent": 251},
            {"indent": True},
            {"rotation": -91},
            {"rotation": 91},
            {"rotation": 45.0},
            {"vertical_text": True, "rotation": 45},
            {"underline": "singleAccounting"},
            {"strike": "yes"},
            {"vert_align": "super"},
            {"border_color": "red"},
            {"border_diagonal_down": "wavy"},
            {"border_diagonal_up_color": "#12345"},
            {"background": "#ffffff", "fill": {"type": "pattern", "pattern": "light_gray", "fg_color": "#000000"}},
            {"fill": {"type": "unknown"}},
            {"fill": {"type": "pattern", "pattern": "polka"}},
            {"fill": {"type": "gradient", "gradient_type": "linear", "degree": 361, "stops": [{"position": 0, "color": "#000000"}, {"position": 1, "color": "#ffffff"}]}},
            {"fill": {"type": "gradient", "gradient_type": "linear", "left": 0.5, "stops": [{"position": 0, "color": "#000000"}, {"position": 1, "color": "#ffffff"}]}},
            {"fill": {"type": "gradient", "gradient_type": "path", "degree": 90, "stops": [{"position": 0, "color": "#000000"}, {"position": 1, "color": "#ffffff"}]}},
            {"fill": {"type": "gradient", "gradient_type": "linear", "stops": [{"position": 0, "color": "#000000"}]}},
            {"fill": {"type": "gradient", "gradient_type": "linear", "stops": [{"position": 0.8, "color": "#000000"}, {"position": 0.2, "color": "#ffffff"}]}},
        ]
        for case in bad_cases:
            with self.subTest(case=case):
                with self.assertRaises(EngineError) as err:
                    styles.validate_style(case)
                self.assertEqual(err.exception.body["code"], "INVALID_STYLE")

    def test_patch_style_mutual_exclusions_and_canonicalization(self):
        s = styles.patch_style({}, {"font_size": 12.0, "fill": {"type": "pattern", "pattern": "solid", "fg_color": "#AABBCC"}})
        self.assertEqual(s, {"font_size": 12, "background": "#aabbcc"})
        s = styles.patch_style(s, {"fill": {"type": "pattern", "pattern": "light_gray", "fg_color": "#112233", "bg_color": "#FFFFFF"}})
        self.assertNotIn("background", s)
        self.assertEqual(s["fill"], {"type": "pattern", "pattern": "light_gray", "fg_color": "#112233", "bg_color": "#ffffff"})
        s = styles.patch_style(s, {"fill": {"type": "none"}})
        self.assertNotIn("fill", s)
        s = styles.patch_style({"rotation": 45}, {"vertical_text": True})
        self.assertEqual(s, {"vertical_text": True})
        s = styles.patch_style(s, {"rotation": -30})
        self.assertEqual(s, {"rotation": -30})
        s = styles.patch_style({"border": "box", "border_color": "#ff0000", "border_diagonal_down": "double"}, {"border": "none"})
        self.assertEqual(s, {"border": "none", "border_diagonal_down": "double"})


class FormatV11AndSheetStylesEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "styles.dhwb"

    def test_auto_upgrade_to_v11_on_cell_style_and_never_downgrades_on_undo(self):
        with closing(Workbook(self.path, create=True)) as book:
            self.assertEqual(book.info()["format_version"], 9)
            mutate(book, "edit", cells=[{"row": 1, "col": 1, "source": "Hi", "style": {"underline": "double", "font_size": 10.5}}])
            self.assertEqual(book.info()["format_version"], 11)
            mutate(book, "undo")
            self.assertEqual(book.info()["format_version"], 11)
            self.assertEqual(book.read("Sheet1", {})["cells"], [])
            mutate(book, "redo")
            cell = book.read("Sheet1", {})["cells"][0]
            self.assertEqual(cell["style"], {"underline": "double", "font_size": 10.5})
        with closing(Workbook(self.path)) as book:
            self.assertEqual(book.info()["format_version"], 11)
            self.assertEqual(book.read("Sheet1", {})["cells"][0]["style"], {"underline": "double", "font_size": 10.5})

    def test_sheet_styles_rle_cascade_sparse_range_text_entry_and_undo(self):
        with closing(Workbook(self.path, create=True)) as book:
            # Column 2 gets fixed2 + blue background + bold; Row 3 gets italic + yellow background (overrides col fill).
            res_col = mutate(
                book, "sheet_styles_set", sheet="Sheet1", axis="column",
                ranges=[[2, 4]], style={"format": "fixed2", "background": "#ddeeff", "bold": True},
            )
            self.assertEqual(book.info()["format_version"], 11)
            self.assertEqual(res_col["column_ranges_count"], 1)

            mutate(
                book, "sheet_styles_set", sheet="Sheet1", axis="row",
                ranges=[[3, 3]], style={"italic": True, "background": "#fff2cc"},
            )
            # Column 5 gets format: "text" so auto entry keeps leading zeros as text!
            mutate(
                book, "sheet_styles_set", sheet="Sheet1", axis="column",
                ranges=[[5, 5]], style={"format": "text"},
            )

            # Edit B2 (inherits col 2), B3 (inherits col 2 -> row 3 -> cell underline), E1 (auto text entry).
            mutate(book, "edit", cells=[
                {"row": 2, "col": 2, "source": "7"},
                {"row": 3, "col": 2, "source": "12.5", "style": {"underline": "single"}},
                {"row": 1, "col": 5, "source": "00123"},
            ])

            # Read A1:E5 — cells[] stays sparse (only 3 cells, NOT 25), sheet_styles clipped to A1:E5.
            view = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 5, "c2": 5})
            self.assertEqual(len(view["cells"]), 3)
            self.assertIn("sheet_styles", view)
            by_rc = {(c["row"], c["col"]): c for c in view["cells"]}

            # B2: stored style is empty, effective_style has col 2 default, display is "7.00".
            self.assertEqual(by_rc[(2, 2)]["style"], {})
            self.assertEqual(by_rc[(2, 2)]["effective_style"], {"format": "fixed2", "background": "#ddeeff", "bold": True})
            self.assertEqual(by_rc[(2, 2)]["display"], "7.00")

            # B3: row background overrides col background; cell keeps bold+fixed2+italic+underline.
            self.assertEqual(by_rc[(3, 2)]["style"], {"underline": "single"})
            self.assertEqual(by_rc[(3, 2)]["effective_style"], {
                "format": "fixed2", "background": "#fff2cc", "bold": True, "italic": True, "underline": "single",
            })
            self.assertEqual(by_rc[(3, 2)]["display"], "12.50")

            # E1: leading zeros preserved as text via column default format="text"!
            self.assertEqual(by_rc[(1, 5)]["kind"], "text")
            self.assertEqual(by_rc[(1, 5)]["value"], "00123")
            self.assertEqual(by_rc[(1, 5)]["style"], {})

            # Format Painter read_styles returns effective style for empty and populated cells.
            painter = book.read_styles("Sheet1", {"r1": 2, "c1": 2, "r2": 3, "c2": 2, "expected_state": book.state()})
            self.assertEqual(painter["rows"][0][0], {"format": "fixed2", "background": "#ddeeff", "bold": True})
            self.assertEqual(painter["rows"][1][0]["italic"], True)

            # Read range with no intersecting defaults omits sheet_styles.
            empty_view = book.read("Sheet1", {"r1": 10, "c1": 10, "r2": 12, "c2": 12})
            self.assertNotIn("sheet_styles", empty_view)

            # Split column [2, 4] by patching column 3 with strike=True, then clear column 3 with replace_style=True.
            mutate(book, "sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[3, 3]], style={"strike": True})
            ss = styles.read_sheet_styles(book, "Sheet1", {"expected_state": book.state()})
            self.assertEqual(len(ss["column_ranges"]), 4)  # [2,2], [3,3], [4,4], [5,5]

            mutate(book, "sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[3, 3]], style={}, replace_style=True)
            ss = styles.read_sheet_styles(book, "Sheet1", {"expected_state": book.state()})
            self.assertEqual([(r[0], r[1]) for r in ss["column_ranges"]], [(2, 2), (4, 4), (5, 5)])

            # Undo restores column 3 strike style.
            mutate(book, "undo")
            ss = styles.read_sheet_styles(book, "Sheet1", {"expected_state": book.state()})
            self.assertEqual(len(ss["column_ranges"]), 4)

    def test_structural_transforms_bounded_and_duplicate_preserve_sheet_styles(self):
        with closing(Workbook(self.path, create=True)) as book:
            mutate(book, "sheet_styles_set", sheet="Sheet1", axis="row", ranges=[[2, 5]], style={"bold": True})
            mutate(book, "sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[2, 4]], style={"italic": True})

            # Insert 2 rows at row 4 -> splits [2, 5] into [2, 3] and [6, 7].
            mutate(book, "rows_insert", sheet="Sheet1", start=4, count=2)
            ss = styles.read_sheet_styles(book, "Sheet1", {})
            self.assertEqual([(r[0], r[1]) for r in ss["row_ranges"]], [(2, 3), (6, 7)])

            # Delete 2 rows at row 4 -> coalesces [2, 3] and [4, 5] back into [2, 5]!
            mutate(book, "rows_delete", sheet="Sheet1", start=4, count=2)
            ss = styles.read_sheet_styles(book, "Sheet1", {})
            self.assertEqual([(r[0], r[1]) for r in ss["row_ranges"]], [(2, 5)])

            # Delete column 3 -> shrinks [2, 4] to [2, 3].
            mutate(book, "columns_delete", sheet="Sheet1", start=3, count=1)
            ss = styles.read_sheet_styles(book, "Sheet1", {})
            self.assertEqual([(c[0], c[1]) for c in ss["column_ranges"]], [(2, 3)])

            # Duplicate sheet copies sheet_styles.
            mutate(book, "sheet_duplicate", sheet="Sheet1", name="Copy")
            ss_copy = styles.read_sheet_styles(book, "Copy", {})
            self.assertEqual(ss_copy["styles"], ss["styles"])
            self.assertEqual(ss_copy["row_ranges"], ss["row_ranges"])
            self.assertEqual(ss_copy["column_ranges"], ss["column_ranges"])

            # Delete Copy cascades cleanly.
            mutate(book, "sheet_delete", sheet="Copy")
            count = book.db.execute("SELECT count(*) FROM dh_objects WHERE namespace='sheet_styles'").fetchone()[0]
            self.assertEqual(count, 1)

    def test_v11_gate_and_corrupted_sheet_styles_rejected_on_open(self):
        with closing(Workbook(self.path, create=True)) as book:
            sid = book.sheet("Sheet1")
            book.ensure_v10()
            book.db.commit()
        # Inject sheet_styles into a v10 workbook -> must reject with INVALID_FORMAT.
        valid_payload = json.dumps({"styles": [{"bold": True}], "row_ranges": [[1, 1, 0]], "column_ranges": []})
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO dh_objects VALUES('sheet_styles','defaults',?,?)", (sid, valid_payload))
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

        # Upgrade to v11 -> opens cleanly.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE dh_meta SET format_version=11")
        with closing(Workbook(self.path)) as book:
            self.assertEqual(len(styles.read_sheet_styles(book, "Sheet1", {})["row_ranges"]), 1)

        # Unreferenced palette entry -> rejected on open.
        bad_payload = json.dumps({"styles": [{"bold": True}, {"italic": True}], "row_ranges": [[1, 1, 0]], "column_ranges": []})
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE dh_objects SET payload=? WHERE namespace='sheet_styles'", (bad_payload,))
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

    def test_spilled_cell_inherits_row_column_effective_style(self):
        with closing(Workbook(self.path, create=True)) as book:
            mutate(book, "sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[1, 1]], style={"format": "fixed2"})
            mutate(book, "edit", cells=[{"row": 1, "col": 1, "source": "=SEQUENCE(3)"}])
            view = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 3, "c2": 1})
            by_row = {c["row"]: c for c in view["cells"]}
            self.assertEqual(by_row[1]["display"], "1.00")
            self.assertEqual(by_row[2]["kind"], "spilled")
            self.assertEqual(by_row[2]["display"], "2.00")
            self.assertEqual(by_row[2]["effective_style"], {"format": "fixed2"})
            self.assertEqual(by_row[3]["display"], "3.00")

    def test_border_none_subsequent_edge_and_cascade_resets(self):
        # Adding a cardinal edge after border='none' must not be wiped out.
        cleared = styles.patch_style({"border": "box"}, {"border": "none"})
        self.assertEqual(cleared, {"border": "none"})
        readded = styles.patch_style(cleared, {"border_top": "thin"})
        self.assertEqual(readded, {"border_top": "thin"})
        self.assertEqual(styles.merge_effective_style({"border": "none"}, None, {"border_top": "thin"}), {"border_top": "thin"})

        # Hex colors canonicalize to lowercase across all direct color fields.
        norm = styles.normalize_style({
            "background": "#AABBCC",
            "text_color": "#112233",
            "border_color": "#FF00AA",
            "border_left": "thin",
            "border_left_color": "#00FF88",
        })
        self.assertEqual(norm["background"], "#aabbcc")
        self.assertEqual(norm["border_color"], "#ff00aa")
        self.assertEqual(norm["border_left_color"], "#00ff88")

        # Huge integers raise EngineError("INVALID_STYLE"), never OverflowError.
        with self.assertRaises(EngineError) as err:
            styles.validate_style({"font_size": 10**400})
        self.assertEqual(err.exception.body["code"], "INVALID_STYLE")

        # Cell-level reset values override inherited column defaults.
        with closing(Workbook(self.path, create=True)) as book:
            mutate(book, "sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[1, 1]],
                   style={"underline": "single", "strike": True, "background": "#ffee00", "rotation": 45})
            mutate(book, "edit", cells=[{
                "row": 1, "col": 1, "source": "Override",
                "style": {"underline": "none", "strike": False, "fill": {"type": "none"}, "rotation": 0},
            }])
            c = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
            eff = c["effective_style"]
            self.assertNotIn("underline", eff)
            self.assertNotIn("strike", eff)
            self.assertNotIn("background", eff)
            self.assertNotIn("fill", eff)
            self.assertNotIn("rotation", eff)


if __name__ == "__main__":
    unittest.main()
