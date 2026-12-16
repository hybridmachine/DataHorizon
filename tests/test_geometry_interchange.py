# SPDX-License-Identifier: GPL-3.0-only
"""Tests for PR 2C: OOXML color resolver, XLSX/ODS sheet geometry round-trip, stage v3, and degradation."""
import base64
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from datahorizon.client import APIError, LocalService
from datahorizon.geometry_interchange import (
    ods_length_to_px,
    px_to_ods_cm,
    px_to_xlsx_height,
    px_to_xlsx_width,
    xlsx_height_to_px,
    xlsx_width_to_px,
)
from datahorizon.import_stage import ImportStage, VERSION as STAGE_VERSION, open_readonly
from datahorizon.interchange import S, STRICT, TRANSITIONAL, xlsx_preview
from datahorizon.ods import O, T, Y, ods_preview, q
from datahorizon.xlsx_colors import (
    INDEXED_PALETTE,
    OFFICE_THEME_DEFAULTS,
    ColorResolver,
    apply_tint,
    parse_indexed_colors,
    parse_theme_colors,
)
from xlsx_builder import workbook_bytes


def _b64(data):
    return base64.b64encode(data).decode()


class XlsxColorResolverTests(unittest.TestCase):
    def test_direct_rgb_and_auto(self):
        resolver = ColorResolver()
        self.assertEqual(resolver.resolve_attrs(rgb="FF1a2b3c"), "#1A2B3C")
        self.assertEqual(resolver.resolve_attrs(rgb="abcdef"), "#ABCDEF")
        self.assertIsNone(resolver.resolve_attrs(rgb="FF112233", auto="1"))
        self.assertIsNone(resolver.resolve_attrs(rgb="ZZZ"))

    def test_apply_tint_darken_lighten_and_identity(self):
        self.assertEqual(apply_tint("#4F81BD", 0.0), "#4F81BD")
        self.assertEqual(apply_tint("#4F81BD", None), "#4F81BD")
        # Positive tint moves luminance toward white; negative toward black.
        lighter = apply_tint("#4F81BD", 0.4)
        darker = apply_tint("#4F81BD", -0.25)
        self.assertGreater(int(lighter[1:3], 16), 0x4F)
        self.assertLess(int(darker[1:3], 16), 0x4F)
        self.assertEqual(apply_tint("#4F81BD", 1.0), "#FFFFFF")
        self.assertEqual(apply_tint("#4F81BD", -1.0), "#000000")

    def test_theme_slot_mapping_and_indexed_overrides(self):
        a = "http://schemas.openxmlformats.org/drawingml/2006/main"
        theme_xml = (
            f'<a:theme xmlns:a="{a}" name="Custom"><a:themeElements><a:clrScheme name="Custom">'
            '<a:dk1><a:sysClr val="windowText" lastClr="111111"/></a:dk1>'
            '<a:lt1><a:sysClr val="window" lastClr="FAFAFA"/></a:lt1>'
            '<a:dk2><a:srgbClr val="223344"/></a:dk2>'
            '<a:lt2><a:srgbClr val="EEDDCC"/></a:lt2>'
            '<a:accent1><a:srgbClr val="3366CC"/></a:accent1>'
            '<a:accent2><a:srgbClr val="CC3344"/></a:accent2>'
            '<a:hlink><a:srgbClr val="0044FF"/></a:hlink>'
            '<a:folHlink><a:srgbClr val="770088"/></a:folHlink>'
            '</a:clrScheme></a:themeElements></a:theme>'
        )
        palette = parse_theme_colors(ET.fromstring(theme_xml))
        # SpreadsheetML swaps lt1/dk1 (0/1) and lt2/dk2 (2/3) relative to clrScheme order.
        self.assertEqual(palette[0], "#FAFAFA")
        self.assertEqual(palette[1], "#111111")
        self.assertEqual(palette[2], "#EEDDCC")
        self.assertEqual(palette[3], "#223344")
        self.assertEqual(palette[4], "#3366CC")
        self.assertEqual(palette[5], "#CC3344")
        self.assertEqual(palette[10], "#0044FF")
        self.assertEqual(palette[11], "#770088")
        # Unspecified accent slots fall back to Office defaults.
        self.assertEqual(palette[6], OFFICE_THEME_DEFAULTS[6])

        styles_xml = (
            f'<styleSheet xmlns="{S}"><colors><indexedColors>'
            '<rgbColor rgb="FF123456"/><rgbColor rgb="FF654321"/>'
            '</indexedColors></colors></styleSheet>'
        )
        indexed = parse_indexed_colors(ET.fromstring(styles_xml), TRANSITIONAL)
        self.assertEqual(indexed[0], "#123456")
        self.assertEqual(indexed[1], "#654321")
        self.assertEqual(indexed[2], INDEXED_PALETTE[2])

        resolver = ColorResolver(theme_colors=palette, indexed_colors=indexed)
        self.assertEqual(resolver.resolve_attrs(theme="4"), "#3366CC")
        self.assertEqual(resolver.resolve_attrs(theme="4", tint="0.5"), apply_tint("#3366CC", 0.5))
        self.assertEqual(resolver.resolve_attrs(indexed="0"), "#123456")
        self.assertEqual(resolver.resolve_attrs(indexed="10"), INDEXED_PALETTE[10])
        self.assertIsNone(resolver.resolve_attrs(indexed="64"))
        self.assertIsNone(resolver.resolve_attrs(indexed="65"))

    def test_unit_conversions_are_lossless_across_native_bounds(self):
        for px in range(18, 1001):
            back, clamped = xlsx_height_to_px(px_to_xlsx_height(px))
            self.assertEqual((back, clamped), (px, False))
            ods_back, ods_clamped = ods_length_to_px(px_to_ods_cm(px), is_col=False)
            self.assertEqual((ods_back, ods_clamped), (px, False))
        for px in range(30, 2001):
            back, clamped = xlsx_width_to_px(px_to_xlsx_width(px))
            self.assertEqual((back, clamped), (px, False))
            ods_back, ods_clamped = ods_length_to_px(px_to_ods_cm(px), is_col=True)
            self.assertEqual((ods_back, ods_clamped), (px, False))
        # Other ODF length units parse accurately and clamp bounds.
        self.assertEqual(ods_length_to_px("1in", is_col=True), (96, False))
        self.assertEqual(ods_length_to_px("72pt", is_col=False), (96, False))
        self.assertEqual(ods_length_to_px("25.4mm", is_col=True), (96, False))
        self.assertEqual(ods_length_to_px("4pc", is_col=True), (64, False))
        self.assertEqual(ods_length_to_px("5px", is_col=False), (18, True))
        self.assertEqual(ods_length_to_px("5000px", is_col=True), (2000, True))


class GeometryRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _seed_rich_geometry_workbook(self, client, name="source.dhwb"):
        path = self.root / name
        with client.open(path, create=True) as book:
            # Sheet1: merges (populated anchor + empty anchor), defaults, row/col ranges,
            # hidden rows/cols (including empty row below data), frozen > v3 bounds, tab color, SUBTOTAL(109).
            book.set(1, 1, "Quarterly Report")
            book.merge_cells(1, 1, 1, 4, center=True)
            book.merge_cells(3, 2, 5, 3)  # empty anchor merge
            book.set(10, 1, "10")
            book.set(11, 1, "20")
            book.set(12, 1, "30")
            book.set(13, 1, "=SUBTOTAL(109,A10:A12)")
            book.set_sheet_properties("Sheet1", tab_color="#336699")
            book.set_presentation(
                {
                    "default_row_height": 28,
                    "default_column_width": 140,
                    "row_ranges": [[0, 0, 44], [19, 20, 36]],  # includes empty rows 20-21 (1-based)
                    "column_ranges": [[0, 0, 180], [2, 3, 95]],
                    "hidden_row_ranges": [[10, 10], [24, 25]],  # row 11 (hides 20 -> SUBTOTAL=40) + empty rows 25-26
                    "hidden_column_ranges": [[4, 5]],
                    "frozen_rows": 20,
                    "frozen_columns": 10,
                },
                "Sheet1",
            )
            # Confirm SUBTOTAL(109) excludes hidden row 11 (10 + 30 = 40).
            self.assertEqual(book.read("Sheet1", 13, 1, 13, 1)["cells"][0]["value"], 40)

            # Sheet2: hidden sheet with tab color and its own merge + frozen panes.
            book.apply("sheet_add", name="HiddenData")
            book.set(1, 1, "Secret", sheet="HiddenData")
            book.merge_cells(1, 1, 2, 2, sheet="HiddenData")
            book.set_sheet_properties("HiddenData", visibility="hidden", tab_color="#AA22CC")
            book.set_presentation({"frozen_rows": 2}, "HiddenData")

            # Sheet3: plain visible sheet with no custom geometry.
            book.apply("sheet_add", name="Plain")
            book.set(1, 1, "42", sheet="Plain")
        return path

    def _assert_matches_rich_geometry(self, book):
        info = book.refresh()
        by_name = {s["name"]: s for s in info["sheets"]}
        self.assertEqual([s["name"] for s in info["sheets"]], ["Sheet1", "HiddenData", "Plain"])
        self.assertFalse(by_name["Sheet1"]["hidden"])
        self.assertEqual(by_name["Sheet1"]["tab_color"], "#336699")
        self.assertTrue(by_name["HiddenData"]["hidden"])
        self.assertEqual(by_name["HiddenData"]["tab_color"], "#AA22CC")
        self.assertFalse(by_name["Plain"]["hidden"])
        self.assertIsNone(by_name["Plain"]["tab_color"])

        self.assertEqual(book.merges("Sheet1")["ranges"], [[1, 1, 1, 4], [3, 2, 5, 3]])
        self.assertEqual(book.merges("HiddenData")["ranges"], [[1, 1, 2, 2]])
        self.assertEqual(book.merges("Plain")["ranges"], [])

        pres1 = book.get_presentation("Sheet1")
        self.assertEqual(pres1["default_row_height"], 28)
        self.assertEqual(pres1["default_column_width"], 140)
        self.assertEqual(pres1["row_ranges"], [[0, 0, 44], [19, 20, 36]])
        self.assertEqual(pres1["column_ranges"], [[0, 0, 180], [2, 3, 95]])
        self.assertEqual(pres1["hidden_row_ranges"], [[10, 10], [24, 25]])
        self.assertEqual(pres1["hidden_column_ranges"], [[4, 5]])
        self.assertEqual(pres1["frozen_rows"], 20)
        self.assertEqual(pres1["frozen_columns"], 10)
        self.assertEqual(book.get_presentation("HiddenData"), {"frozen_rows": 2})
        self.assertEqual(book.get_presentation("Plain"), {})

        # SUBTOTAL(109) still evaluates to 40 because row 11 remained hidden across round-trip.
        self.assertEqual(book.read("Sheet1", 13, 1, 13, 1)["cells"][0]["value"], 40)

    def test_xlsx_bounded_and_streamed_full_roundtrip_and_element_order(self):
        with LocalService() as client:
            src_path = self._seed_rich_geometry_workbook(client, "xlsx_src.dhwb")
            with client.open(src_path) as book:
                bounded_resp = book.export_spreadsheet("xlsx", scope="workbook", mode="formulas")
                bounded_bytes = base64.b64decode(bounded_resp["file_base64"])
                streamed_path = self.root / "streamed.xlsx"
                book.export_spreadsheet_file(streamed_path)
                streamed_bytes = streamed_path.read_bytes()

            # Verify strict ECMA-376 element order & hidden sheet attribute on BOTH bounded and streamed exports.
            for label, payload in (("bounded", bounded_bytes), ("streamed", streamed_bytes)):
                with self.subTest(export=label), zipfile.ZipFile(io.BytesIO(payload)) as zf:
                    wb = ET.fromstring(zf.read("xl/workbook.xml"))
                    sheets = wb.findall(f"{{{S}}}sheets/{{{S}}}sheet")
                    self.assertEqual([(s.get("name"), s.get("state")) for s in sheets],
                                     [("Sheet1", None), ("HiddenData", "hidden"), ("Plain", None)])
                    ws1 = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                    child_tags = [child.tag.rsplit("}", 1)[-1] for child in ws1]
                    self.assertEqual(
                        child_tags,
                        ["sheetPr", "sheetViews", "sheetFormatPr", "cols", "sheetData", "mergeCells"],
                    )
                    self.assertEqual(ws1.find(f"{{{S}}}sheetPr/{{{S}}}tabColor").get("rgb"), "FF336699")
                    pane = ws1.find(f"{{{S}}}sheetViews/{{{S}}}sheetView/{{{S}}}pane")
                    self.assertEqual((pane.get("state"), pane.get("xSplit"), pane.get("ySplit"), pane.get("topLeftCell")),
                                     ("frozen", "10", "20", "K21"))
                    merge_refs = [m.get("ref") for m in ws1.findall(f"{{{S}}}mergeCells/{{{S}}}mergeCell")]
                    self.assertEqual(merge_refs, ["A1:D1", "B3:C5"])

            # Re-import bounded export via inline preview + workbook_import AND streamed export via staged import.
            for label, payload, staged in (
                ("bounded_inline", bounded_bytes, False),
                ("streamed_staged", streamed_bytes, True),
            ):
                with self.subTest(reimport=label):
                    dest = self.root / f"xlsx_reimport_{label}.dhwb"
                    with client.open(dest, create=True) as dst:
                        if staged:
                            src_file = self.root / f"in_{label}.xlsx"
                            src_file.write_bytes(payload)
                            summary = client.prepare_spreadsheet_file(src_file, mode="formulas", local=True)
                            self.assertEqual(summary["report_entries"], [])
                            dst.import_staged(summary)
                        else:
                            preview = xlsx_preview({"file_base64": _b64(payload), "scope": "workbook", "mode": "formulas"})
                            self.assertEqual(preview["report_entries"], [])
                            dst.apply("workbook_import", sheets=preview["workbook_sheets"])
                        self._assert_matches_rich_geometry(dst)

    def test_ods_bounded_and_streamed_full_roundtrip_and_odf_structure(self):
        with LocalService() as client:
            src_path = self._seed_rich_geometry_workbook(client, "ods_src.dhwb")
            with client.open(src_path) as book:
                bounded_resp = book.export_spreadsheet("ods", scope="workbook", mode="formulas")
                bounded_bytes = base64.b64decode(bounded_resp["file_base64"])
                streamed_path = self.root / "streamed.ods"
                book.export_spreadsheet_file(streamed_path)
                streamed_bytes = streamed_path.read_bytes()

            # Verify ODF structure: settings.xml, manifest entry, spanned & covered cells, table styles.
            for label, payload in (("bounded", bounded_bytes), ("streamed", streamed_bytes)):
                with self.subTest(export=label), zipfile.ZipFile(io.BytesIO(payload)) as zf:
                    self.assertIn("settings.xml", zf.namelist())
                    self.assertIn("settings.xml", zf.read("META-INF/manifest.xml").decode())
                    content = ET.fromstring(zf.read("content.xml"))
                    tables = content.findall(f"{q(O, 'body')}/{q(O, 'spreadsheet')}/{q(T, 'table')}")
                    self.assertEqual([t.get(q(T, "name")) for t in tables], ["Sheet1", "HiddenData", "Plain"])
                    # Sheet1 must contain covered-table-cell elements for its merges.
                    covered = list(tables[0].iter(q(T, "covered-table-cell")))
                    self.assertTrue(covered)

            # Re-import via both inline and staged ODS paths.
            for label, payload, staged in (
                ("bounded_inline", bounded_bytes, False),
                ("streamed_staged", streamed_bytes, True),
            ):
                with self.subTest(reimport=label):
                    dest = self.root / f"ods_reimport_{label}.dhwb"
                    with client.open(dest, create=True) as dst:
                        if staged:
                            src_file = self.root / f"in_{label}.ods"
                            src_file.write_bytes(payload)
                            summary = client.prepare_spreadsheet_file(src_file, mode="formulas", local=True)
                            self.assertEqual(summary["report_entries"], [])
                            dst.import_staged(summary)
                        else:
                            preview = ods_preview({"file_base64": _b64(payload), "scope": "workbook", "mode": "formulas"})
                            self.assertEqual(preview["report_entries"], [])
                            dst.apply("workbook_import", sheets=preview["workbook_sheets"])
                        self._assert_matches_rich_geometry(dst)

    def test_degradations_theme_tabcolor_veryhidden_r8_clamp_and_outline(self):
        a = "http://schemas.openxmlformats.org/drawingml/2006/main"
        theme_xml = (
            f'<a:theme xmlns:a="{a}"><a:themeElements><a:clrScheme name="Office">'
            '<a:dk1><a:srgbClr val="000000"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
            '<a:dk2><a:srgbClr val="1F497D"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
            '<a:accent1><a:srgbClr val="3366CC"/></a:accent1>'
            '</a:clrScheme></a:themeElements></a:theme>'
        )
        before_s1 = (
            '<sheetPr><tabColor theme="4" tint="0.4"/></sheetPr>'
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane xSplit="40" ySplit="100" topLeftCell="AO101" state="frozen"/>'
            '</sheetView></sheetViews>'
            '<cols><col min="1" max="1" width="10" outlineLevel="1" hidden="1"/></cols>'
        )
        before_s2 = '<sheetPr><tabColor indexed="64"/></sheetPr>'
        rows_s1 = '<row r="1" ht="5" customHeight="1" outlineLevel="1" hidden="1"><c r="A1"><v>1</v></c></row>'
        after_s1 = (
            '<mergeCells count="3">'
            '<mergeCell ref="A1:B2"/>'
            '<mergeCell ref="B2:C3"/>'  # overlaps A1:B2
            '<mergeCell ref="BADREF"/>'
            '</mergeCells>'
        )
        raw = workbook_bytes(
            {"First": rows_s1, "Second": '<row r="1"><c r="A1"><v>2</v></c></row>'},
            sheet_before={"First": before_s1, "Second": before_s2},
            sheet_after={"First": after_s1},
            extra_parts={"xl/theme/theme1.xml": theme_xml},
        )
        # Mark BOTH sheets hidden (First=veryHidden, Second=hidden) to trigger very_hidden_sheet + R8 all_sheets_hidden!
        wb_xml = zipfile.ZipFile(io.BytesIO(raw)).read("xl/workbook.xml").decode()
        wb_xml = (
            wb_xml.replace('<sheet name="First"', '<sheet state="veryHidden" name="First"')
            .replace('<sheet name="Second"', '<sheet state="hidden" name="Second"')
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(buf, "w") as dst_zip:
            for name in src.namelist():
                dst_zip.writestr(name, wb_xml if name == "xl/workbook.xml" else src.read(name))
        data = buf.getvalue()

        with LocalService() as client:
            src_file = self.root / "degrade.xlsx"
            src_file.write_bytes(data)
            summary = client.prepare_spreadsheet_file(src_file, mode="formulas", local=True)
            entries = {(e["category"], e["severity"], e["detail"]): e for e in summary["report_entries"]}
            self.assertIn(("sheet.geometry", "converted", "very_hidden_sheet"), entries)
            self.assertIn(("sheet.geometry", "converted", "all_sheets_hidden"), entries)
            self.assertIn(("sheet.geometry", "approximated", "frozen_panes_clamped"), entries)
            self.assertIn(("sheet.geometry", "approximated", "row_height_clamped"), entries)
            self.assertIn(("sheet.geometry", "omitted", "overlapping_merge_range"), entries)
            self.assertIn(("sheet.geometry", "omitted", "invalid_merge_range"), entries)
            # Outline still omitted; unresolvable indexed="64" tab color still reported; resolved theme tabColor NOT reported!
            self.assertIn(("sheet.feature", "omitted", "outline"), entries)
            self.assertEqual(entries[("sheet.feature", "omitted", "tab_colour")]["samples"], [{"sheet": "Second", "cell": None}])

            # Apply staged import and verify native state.
            dest = self.root / "degrade_out.dhwb"
            with client.open(dest, create=True) as book:
                book.import_staged(summary)
                info = book.refresh()
                by_name = {s["name"]: s for s in info["sheets"]}
                # R8 promoted First to visible; Second stays hidden.
                self.assertFalse(by_name["First"]["hidden"])
                self.assertTrue(by_name["Second"]["hidden"])
                # Theme accent1 (#3366CC) with tint +0.4 resolved to RGB.
                self.assertEqual(by_name["First"]["tab_color"], apply_tint("#3366CC", 0.4))
                self.assertIsNone(by_name["Second"]["tab_color"])
                # Only non-overlapping valid merge A1:B2 survived.
                self.assertEqual(book.merges("First")["ranges"], [[1, 1, 2, 2]])
                pres = book.get_presentation("First")
                self.assertEqual(pres["frozen_rows"], 64)
                self.assertEqual(pres["frozen_columns"], 26)
                self.assertEqual(pres["row_ranges"], [[0, 0, 18]])
                # Outline collapse imported as hidden row + hidden column.
                self.assertEqual(pres["hidden_row_ranges"], [[0, 0]])
                self.assertEqual(pres["hidden_column_ranges"], [[0, 0]])

    def test_stage_v3_digest_tampering_v2_stale_plan_and_add_sheets_geometry(self):
        # 1. Stage v2 file rejects with STALE_PLAN (409).
        old_stage = self.root / "stage-old.sqlite"
        with closing(sqlite3.connect(old_stage)) as db, db:
            db.execute("CREATE TABLE meta(singleton INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("INSERT INTO meta VALUES(1, ?)", (json.dumps({"version": 2, "summary": {}}),))
        with self.assertRaises(Exception) as err:
            open_readonly(old_stage)
        self.assertEqual(err.exception.body["code"], "STALE_PLAN")

        # 2. Stage v3 digest covers sheet_geometry and rejects tampering.
        stage_path = self.root / "stage-v3.sqlite"
        stage_path.touch()
        from datahorizon.conversion_report import ConversionReport
        with ImportStage(stage_path) as st:
            st.sheet("S1")
            st.sheet_geometry(0, {"merges": [[1, 1, 2, 2]]})
            summary = st.finish(ConversionReport(), {})
            self.assertEqual(STAGE_VERSION, 9)
            orig_digest = summary["stage_digest"]
        with closing(sqlite3.connect(stage_path)) as db, db:
            db.execute("UPDATE sheet_geometry SET payload=? WHERE sheet=0", (json.dumps({"merges": [[1, 1, 3, 3]]}),))
        with open_readonly(stage_path) as reader:
            self.assertNotEqual(reader.digest(), orig_digest)

        # 3. add_sheets preserves existing geometry and attaches imported sheet geometry.
        with LocalService() as client:
            src_path = self._seed_rich_geometry_workbook(client, "add_src.dhwb")
            exported = self.root / "add_export.xlsx"
            with client.open(src_path) as book:
                book.export_spreadsheet_file(exported)

            dest = self.root / "add_dest.dhwb"
            with client.open(dest, create=True) as dst:
                dst.apply("sheet_rename", sheet="Sheet1", name="Existing")
                dst.merge_cells(1, 1, 2, 2, sheet="Existing")
                dst.set_sheet_properties("Existing", tab_color="#112233")
                summary = client.prepare_spreadsheet_file(exported, mode="formulas", local=True)
                dst.import_staged(summary, target="add_sheets")
                by_name = {s["name"]: s for s in dst.refresh()["sheets"]}
                self.assertEqual(by_name["Existing"]["tab_color"], "#112233")
                self.assertEqual(dst.merges("Existing")["ranges"], [[1, 1, 2, 2]])
                self.assertEqual(by_name["Sheet1"]["tab_color"], "#336699")
                self.assertTrue(by_name["HiddenData"]["hidden"])
                self.assertEqual(dst.merges("Sheet1")["ranges"], [[1, 1, 1, 4], [3, 2, 5, 3]])

    def test_review_fixes_rle_compaction_overlaps_phantom_widths_leading_zeros_and_strict(self):
        # 1. Nested <col> override preserves suffix; descending rows compact instead of overflowing;
        #    leading-zero <row r="01"> preserved; hidden col without customWidth gets no phantom width; Strict OOXML theme works.
        strict_a = "http://purl.oclc.org/ooxml/drawingml/main"
        theme_xml = (
            f'<a:theme xmlns:a="{strict_a}"><a:themeElements><a:clrScheme name="Strict">'
            '<a:dk1><a:sysClr val="windowText"/></a:dk1><a:lt1><a:sysClr val="window"/></a:lt1>'
            '<a:dk2><a:srgbClr val="102030"/></a:dk2><a:lt2><a:srgbClr val="EAEAEA"/></a:lt2>'
            '<a:accent1><a:srgbClr val="118844"/></a:accent1>'
            '</a:clrScheme></a:themeElements></a:theme>'
        )
        before = (
            '<sheetPr><tabColor theme="4"/></sheetPr>'
            '<cols>'
            '<col min="1" max="10" width="12" customWidth="1"/>'
            '<col min="3" max="4" width="20" customWidth="1"/>'
            '<col min="12" max="13" width="15.7143" hidden="1"/>'
            '</cols>'
        )
        rows = '<row r="01" ht="30" customHeight="1" hidden="1"><c r="A1"><v>7</v></c></row>'
        data = workbook_bytes(
            {"S1": rows},
            strict=True,
            sheet_before={"S1": before},
            extra_parts={"xl/theme/theme1.xml": theme_xml},
        )
        preview = xlsx_preview({"file_base64": _b64(data), "scope": "workbook", "mode": "formulas"})
        self.assertEqual(preview["report_entries"], [])
        geom = preview["workbook_sheets"][0]["geometry"]
        self.assertEqual(geom["properties"]["tab_color"], "#118844")
        # Wide col 1..10 (84px) overridden on 3..4 (140px) preserves suffix 5..10 (84px); hidden cols 12..13 have NO phantom width!
        self.assertEqual(geom["presentation"]["column_ranges"], [[0, 1, 84], [2, 3, 140], [4, 9, 84]])
        self.assertEqual(geom["presentation"]["hidden_column_ranges"], [[11, 12]])
        # Leading-zero row "01" kept both row height (30pt = 40px) and hidden state.
        self.assertEqual(geom["presentation"]["row_ranges"], [[0, 0, 40]])
        self.assertEqual(geom["presentation"]["hidden_row_ranges"], [[0, 0]])

        # 2. Descending rows compact cleanly instead of falsely hitting overflow.
        from datahorizon.geometry_interchange import _RleHiddenBuilder, _RleSizeBuilder
        hb = _RleHiddenBuilder(limit=8)
        for r in range(20, 0, -1):
            hb.add(r, r)
        self.assertEqual(hb.overflow, 0)
        self.assertEqual(hb.finish(), [[1, 20]])

        sb = _RleSizeBuilder(limit=8)
        for r in range(20, 0, -1):
            sb.add(r, r, 40)
        self.assertEqual(sb.overflow, 0)
        self.assertEqual(sb.finish(), [[1, 20, 40]])

        # 3. Non-UTF-8 theme1.xml rejects identically in BOTH tree and streaming readers; DTD rejects; corrupt falls back.
        non_utf8 = workbook_bytes(
            {"S1": '<row r="1"><c r="A1"><v>1</v></c></row>'},
            extra_parts={"xl/theme/theme1.xml": b'<?xml version="1.0" encoding="ISO-8859-1"?><a/>'},
        )
        from datahorizon.engine import EngineError
        from datahorizon.xlsx_stream import read_workbook
        with self.assertRaises(EngineError) as err_tree:
            xlsx_preview({"file_base64": _b64(non_utf8), "scope": "workbook"})
        self.assertEqual(err_tree.exception.body["code"], "INVALID_SPREADSHEET")
        p_bad = self.root / "bad_theme.xlsx"
        p_bad.write_bytes(non_utf8)
        from test_xlsx_stream import ListSink
        with self.assertRaises(EngineError) as err_stream:
            read_workbook(p_bad, {"mode": "formulas"}, ListSink(), lambda *_: None)
        self.assertEqual(err_stream.exception.body["code"], "INVALID_SPREADSHEET")

        # 4. <indexedColors> > 64 never shifts indices or overrides reserved 64/65.
        styles_xml = (
            f'<styleSheet xmlns="{S}"><colors><indexedColors>'
            + "".join('<rgbColor rgb="FF112233"/>' for _ in range(64))
            + '<rgbColor rgb="INVALID"/><rgbColor rgb="FFABCDEF"/>'
            + '</indexedColors></colors></styleSheet>'
        )
        indexed = parse_indexed_colors(ET.fromstring(styles_xml), TRANSITIONAL)
        self.assertEqual(len(indexed), 64)
        self.assertIsNone(ColorResolver(indexed_colors=indexed).resolve_attrs(indexed="64"))
        self.assertIsNone(ColorResolver(indexed_colors=indexed).resolve_attrs(indexed="65"))

    def test_review_fixes_ods_dos_settings_ns_default_promotion_covered_charts_and_v3_freeze(self):
        # 1. ODS 10,000 x 10,000 repeated spanning cell DoS completes fast with bounded merges.
        import time
        from datahorizon.ods_features import CONFIG, TABLEOOO
        ods_dos_content = (
            f'<office:document-content xmlns:office="{O}" xmlns:table="{T}" xmlns:style="{Y}" '
            f'xmlns:tableooo="{TABLEOOO}" office:version="1.3">'
            '<office:automatic-styles>'
            '<style:style style:name="ta_c" style:family="table">'
            '<style:table-properties tableooo:tab-color="#2255AA" table:display="false"/></style:style>'
            '</office:automatic-styles>'
            '<office:body><office:spreadsheet>'
            '<table:table table:name="Only" table:style-name="ta_c">'
            '<table:table-row table:number-rows-repeated="10000">'
            '<table:table-cell table:number-columns-repeated="10000" '
            'table:number-rows-spanned="2" table:number-columns-spanned="2"/>'
            '</table:table-row>'
            '</table:table></office:spreadsheet></office:body></office:document-content>'
        )
        dos_buf = io.BytesIO()
        with zipfile.ZipFile(dos_buf, "w") as zf:
            zf.writestr("mimetype", "application/vnd.oasis.opendocument.spreadsheet")
            zf.writestr("content.xml", ods_dos_content)
        started = time.monotonic()
        dos_preview = ods_preview({"file_base64": _b64(dos_buf.getvalue()), "scope": "workbook"})
        self.assertLess(time.monotonic() - started, 2.0)
        # R8 promoted Only to visible; tableooo:tab-color imported; merges capped at 10,000.
        geom = dos_preview["workbook_sheets"][0]["geometry"]
        self.assertEqual(geom["properties"], {"visibility": "visible", "tab_color": "#2255AA"})
        self.assertEqual(len(geom["merges"]), 10_000)
        entries = {(e["category"], e["severity"], e["detail"]) for e in dos_preview["report_entries"]}
        self.assertIn(("sheet.geometry", "converted", "all_sheets_hidden"), entries)
        self.assertIn(("sheet.geometry", "omitted", "merges_limit_exceeded"), entries)
        # Selection scope still reports ODS tab_colour as omitted!
        sel_preview = ods_preview({"file_base64": _b64(dos_buf.getvalue()), "scope": "selection"})
        self.assertIn(("sheet.feature", "omitted", "tab_colour"),
                      {(e["category"], e["severity"], e["detail"]) for e in sel_preview["report_entries"]})

        # 2. ODS non-full column_ranges (300 cols) does NOT mutate into default_column_width;
        #    default_row_height + custom last row 1,048,576 round-trips cleanly;
        #    v3 freeze_top_row/freeze_first_column exports cleanly to both XLSX and ODS without ns1 duplicates;
        #    hidden sheet 0 sets activeTab="1" in XLSX; chart anchored on merge-covered cell survives ODS export;
        #    16,384-RLE presentation (>256 KiB) imports cleanly; bounded XLSX rejects 1M hidden rows with LIMIT.
        with LocalService() as client:
            p = self.root / "edge_rt.dhwb"
            with client.open(p, create=True) as book:
                book.set(1, 1, "Cat"); book.set(1, 2, "Val")
                book.set(2, 1, "A"); book.set(2, 2, "10")
                book.set(3, 1, "B"); book.set(3, 2, "20")
                book.merge_cells(5, 1, 6, 3)  # covers (5,2), (6,2)
                # Anchor a chart at a merge-covered cell (5, 2) to verify ODS preserves its <draw:frame>.
                spec = book.suggest_chart("Sheet1", r1=1, c1=1, r2=3, c2=2)["spec"]
                book.create_chart(spec, sheet="Sheet1", name="CoveredAnchor", anchor={"row": 5, "col": 2})
                book.set_presentation({
                    "column_ranges": [[0, 299, 180]],
                    "default_row_height": 28,
                    "row_ranges": [[1_048_575, 1_048_575, 44]],
                    "freeze_top_row": True,
                    "freeze_first_column": True,
                }, "Sheet1")
                book.apply("sheet_add", name="VisibleTwo")
                book.set_sheet_properties("Sheet1", visibility="hidden")

                xlsx_bytes = base64.b64decode(book.export_spreadsheet("xlsx", scope="workbook", mode="formulas")["file_base64"])
                ods_bounded = base64.b64decode(book.export_spreadsheet("ods", scope="workbook", mode="formulas")["file_base64"])
                ods_stream_path = self.root / "edge_stream.ods"
                book.export_spreadsheet_file(ods_stream_path)
                ods_streamed = ods_stream_path.read_bytes()

            # Check XLSX activeTab="1" and v3 freeze exported as frozen 1x1 pane.
            with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
                wb = ET.fromstring(zf.read("xl/workbook.xml"))
                bv = wb.find(f"{{{S}}}bookViews/{{{S}}}workbookView")
                self.assertIsNotNone(bv)
                self.assertEqual(bv.get("activeTab"), "1")
                ws1 = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                pane = ws1.find(f"{{{S}}}sheetViews/{{{S}}}sheetView/{{{S}}}pane")
                self.assertEqual((pane.get("xSplit"), pane.get("ySplit")), ("1", "1"))

            # Check BOTH bounded and streamed ODS exports: clean config: namespace (no ns1:), chart frame preserved,
            # column_ranges NOT mutated into default_column_width, default_row_height + last row preserved.
            for label, payload in (("bounded", ods_bounded), ("streamed", ods_streamed)):
                with self.subTest(ods=label), zipfile.ZipFile(io.BytesIO(payload)) as zf:
                    settings_text = zf.read("settings.xml").decode()
                    self.assertIn("config:config-item-set", settings_text)
                    self.assertNotIn("ns1:", settings_text)
                    content_text = zf.read("content.xml").decode()
                    self.assertIn("draw:frame", content_text)
                    dst = self.root / f"ods_edge_{label}.dhwb"
                    with client.open(dst, create=True) as dst_book:
                        f_in = self.root / f"ods_edge_{label}.ods"
                        f_in.write_bytes(payload)
                        summary = client.prepare_spreadsheet_file(f_in, mode="formulas", local=True)
                        dst_book.import_staged(summary)
                        pres = dst_book.get_presentation("Sheet1")
                        self.assertNotIn("default_column_width", pres)
                        self.assertEqual(pres["column_ranges"], [[0, 299, 180]])
                        self.assertEqual(pres["default_row_height"], 28)
                        self.assertEqual(pres["row_ranges"], [[1_048_575, 1_048_575, 44]])
                        self.assertEqual((pres["frozen_rows"], pres["frozen_columns"]), (1, 1))
                        self.assertEqual(len(dst_book.charts()), 1)

            # 3. 16,384-RLE (> 256 KiB, <= 512 KiB) presentation round-trips through import_staged cleanly;
            #    and inline validate_import_geometry rejects bad falsy types & invalid merges with 400 INVALID_ARGUMENT
            #    and enforces LAST_VISIBLE_SHEET on replace_empty (while allowing hidden-only on add_sheets).
            big_ranges = [[i * 2, i * 2, 30 + (i % 40)] for i in range(16_384)]
            self.assertGreater(len(json.dumps({"row_ranges": big_ranges}).encode()), 256 * 1024)
            p_big = self.root / "big_rle.dhwb"
            with client.open(p_big, create=True) as book:
                book.apply("workbook_import", sheets=[{"name": "Big", "cells": [], "geometry": {"presentation": {"row_ranges": big_ranges}}}])
                self.assertEqual(len(book.get_presentation("Big")["row_ranges"]), 16_384)

            p_val = self.root / "val_geom.dhwb"
            with client.open(p_val, create=True) as book:
                for bad_geom in ({"merges": False}, {"presentation": []}, {"merges": [[1, 1, 1, 1]]}):
                    with self.assertRaises(APIError) as err:
                        book.apply("workbook_import", sheets=[{"name": "S", "cells": [], "geometry": bad_geom}])
                    self.assertEqual(err.exception.status, 400)
                    self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")
                with self.assertRaises(APIError) as err:
                    book.apply("workbook_import", target="replace_empty",
                               sheets=[{"name": "OnlyHidden", "cells": [], "geometry": {"properties": {"visibility": "hidden"}}}])
                self.assertEqual(err.exception.body["code"], "LAST_VISIBLE_SHEET")
                # add_sheets allows adding a hidden sheet when existing workbook has a visible sheet.
                book.apply("workbook_import", target="add_sheets",
                           sheets=[{"name": "AddedHidden", "cells": [], "geometry": {"properties": {"visibility": "hidden"}}}])
                self.assertTrue({s["name"]: s for s in book.refresh()["sheets"]}["AddedHidden"]["hidden"])

            # 4. Bounded XLSX export rejects 1,048,576 hidden rows fast with LIMIT before blowing RAM.
            p_lim = self.root / "huge_hidden.dhwb"
            with client.open(p_lim, create=True) as book:
                book.set_presentation({"hidden_row_ranges": [[0, 1_048_575]]}, "Sheet1")
                with self.assertRaises(APIError) as err:
                    book.export_spreadsheet("xlsx", scope="workbook", mode="formulas")
                self.assertEqual(err.exception.body["code"], "LIMIT")


if __name__ == "__main__":
    unittest.main()
