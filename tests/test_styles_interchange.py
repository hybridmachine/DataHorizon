# SPDX-License-Identifier: GPL-3.0-only
"""PR 3C tests: XLSX & ODS v11 cell styles, colors, cellStyleXfs, deduplicated export, and row/column default styles."""
import base64
from contextlib import closing
import io
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from datahorizon import borders, ods, ods_stream, styles, xlsx_stream, xlsx_styles
from datahorizon.client import LocalService
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import Workbook
from datahorizon.import_stage import ImportStage
from datahorizon.interchange import S, xlsx_export, xlsx_preview


class XlsxV11StyleInterchangeTests(unittest.TestCase):
    def test_all_v11_cell_styles_roundtrip_and_deduplicate_tables(self):
        test_styles = [
            {"align": "justify", "valign": "top", "indent": 3, "shrink_to_fit": True},
            {"align": "fill", "valign": "middle", "rotation": 45},
            {"align": "distributed", "valign": "bottom", "rotation": -60},
            {"align": "center_across", "valign": "justify", "vertical_text": True},
            {"valign": "distributed", "underline": "single", "strike": True, "vert_align": "superscript", "font_size": 10.5},
            {"underline": "double", "vert_align": "subscript", "font_size": 8.5, "font_family": "Arial", "text_color": "#114488"},
            {"font_size": 144, "bold": True},
            {"border": "box", "border_color": "#cc0000"},
            {
                "border_left": "medium_dashed", "border_left_color": "#008800",
                "border_right": "dash_dot", "border_right_color": "#0000cc",
                "border_top": "double", "border_top_color": "#aa5500",
                "border_bottom": "slant_dash_dot", "border_bottom_color": "#660066",
            },
            {
                "border_left": "hair",
                "border_right": "medium_dash_dot",
                "border_top": "dash_dot_dot",
                "border_bottom": "medium_dash_dot_dot",
            },
            {
                "border_diagonal_down": "double", "border_diagonal_down_color": "#cc3300",
                "border_diagonal_up": "double", "border_diagonal_up_color": "#cc3300",
            },
            {"fill": {"type": "pattern", "pattern": "dark_trellis", "fg_color": "#112233", "bg_color": "#ddeeff"}},
            {"fill": {"type": "pattern", "pattern": "gray125", "fg_color": "#444444"}},
            {
                "fill": {
                    "type": "gradient", "gradient_type": "linear", "degree": 135,
                    "stops": [
                        {"position": 0.0, "color": "#ff0000"},
                        {"position": 0.5, "color": "#ffff00"},
                        {"position": 1.0, "color": "#0000ff"},
                    ],
                }
            },
            {
                "fill": {
                    "type": "gradient", "gradient_type": "path",
                    "left": 0.5, "right": 0.5, "top": 0.5, "bottom": 0.5,
                    "stops": [{"position": 0.0, "color": "#ffffff"}, {"position": 1.0, "color": "#224466"}],
                }
            },
        ]
        # Add 10 styles sharing the same font+border with different fills to verify component deduplication.
        for i in range(10):
            test_styles.append({"bold": True, "font_size": 11, "background": f"#1020{i:02x}"})

        cells = [
            {"row": r, "col": 1, "kind": "text", "source": f"r{r}", "value": f"r{r}", "calculation": "current", "style": st}
            for r, st in enumerate(test_styles, 1)
        ]
        exported = xlsx_export({"cells": cells, "state": "s", "range": [1, 1, len(cells), 1]}, {})
        raw_xlsx = base64.b64decode(exported["file_base64"])

        # Independent stdlib XML verification: fonts/borders are deduplicated (< cellXfs count).
        with zipfile.ZipFile(io.BytesIO(raw_xlsx)) as zf:
            sroot = ET.fromstring(zf.read("xl/styles.xml"))
            fonts_cnt = int(sroot.find(f"{{{S}}}fonts").get("count"))
            borders_cnt = int(sroot.find(f"{{{S}}}borders").get("count"))
            xfs_cnt = int(sroot.find(f"{{{S}}}cellXfs").get("count"))
            self.assertEqual(xfs_cnt, len(test_styles) + 1)
            self.assertLess(fonts_cnt, xfs_cnt)
            self.assertLess(borders_cnt, xfs_cnt)

        reviewed = xlsx_preview({"file_base64": exported["file_base64"]})
        self.assertTrue(reviewed["can_import"])
        self.assertEqual(reviewed["report_entries"], [])
        self.assertEqual([c["style"] for c in reviewed["cells"]], test_styles)

    def test_theme_colours_corpus_imports_cleanly_with_zero_omissions(self):
        corpus_path = Path("tests/fixtures/corpus/theme-colours.xlsx")
        with tempfile.TemporaryDirectory() as temp:
            stage_path = Path(temp) / "theme.stage"
            stage_path.touch()
            with closing(ImportStage(stage_path)) as sink:
                report = xlsx_stream.read_workbook(corpus_path, {"mode": "formulas"}, sink, lambda *_: None)
            self.assertEqual(report.entries(), [])

    def test_xlsx_bounded_and_streaming_roundtrip_sheet_styles(self):
        with tempfile.TemporaryDirectory() as temp:
            wb_path = Path(temp) / "book.dhwb"
            xlsx_path = Path(temp) / "stream.xlsx"
            stage_path = Path(temp) / "reimport.stage"
            with closing(Workbook(wb_path, create=True)) as book:
                def m(action, **kw):
                    book.mutate({"action": action, "operation_id": f"{action}-{book.state()}-{len(book.undo)}", "expected_state": book.state(), **kw})
                m("sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[2, 3]], style={"background": "#eef5ff", "valign": "top"})
                m("sheet_styles_set", sheet="Sheet1", axis="row", ranges=[[1, 1]], style={"bold": True, "underline": "double", "font_size": 12.5})
                m("edit", cells=[{"row": 1, "col": 2, "source": "Header"}, {"row": 2, "col": 2, "source": "42"}])

                # 1. Bounded workbook export & re-import check.
                snap = book.read_workbook()
                bounded = xlsx_export(snap, {"scope": "workbook", "mode": "formulas"})
                self.assertEqual(bounded["report_entries"], [])

                # 2. Streaming workbook export & re-import via ImportStage v4.
                report = ConversionReport()
                with book.stream_workbook() as sheets_iter:
                    xlsx_stream.write_workbook(xlsx_path, sheets_iter, report, lambda *_: None)
                self.assertEqual(report.entries(), [])

            stage_path.touch()
            with closing(ImportStage(stage_path)) as sink:
                re_report = xlsx_stream.read_workbook(xlsx_path, {"mode": "formulas"}, sink, lambda *_: None)
                self.assertEqual(re_report.entries(), [])
                geoms = sink.sheet_geometries()
                self.assertEqual(len(geoms), 1)
                ss = geoms[0]["sheet_styles"]
                self.assertEqual([(r[0], r[1]) for r in ss["row_ranges"]], [(1, 1)])
                self.assertEqual([(c[0], c[1]) for c in ss["column_ranges"]], [(2, 3)])
                sink.finish(re_report, {"mode": "formulas"})

            # Apply stage into a fresh workbook and verify format v11 + effective styles!
            wb2_path = Path(temp) / "reimported.dhwb"
            with closing(Workbook(wb2_path, create=True)) as book2:
                from datahorizon.engine import STAGE_PATH
                with closing(ImportStage.open_readonly(stage_path)) as reader:
                    digest = reader.digest()
                book2.mutate({
                    "action": "workbook_import", "operation_id": "imp1", "expected_state": book2.state(),
                    "target": "replace_empty", "stage_id": "s1", "stage_digest": digest,
                    STAGE_PATH: str(stage_path),
                })
                self.assertEqual(book2.info()["format_version"], 11)
                ss2 = styles.read_sheet_styles(book2, "Sheet1", {})
                self.assertEqual([(r[0], r[1]) for r in ss2["row_ranges"]], [(1, 1)])
                self.assertEqual([(c[0], c[1]) for c in ss2["column_ranges"]], [(2, 3)])
                view = book2.read("Sheet1", {"r1": 1, "c1": 2, "r2": 2, "c2": 2})
                by_row = {c["row"]: c for c in view["cells"]}
                self.assertEqual(by_row[1]["effective_style"]["underline"], "double")
                self.assertEqual(by_row[1]["effective_style"]["font_size"], 12.5)
                self.assertEqual(by_row[1]["effective_style"]["background"], "#eef5ff")
                self.assertEqual(by_row[2]["effective_style"], {"background": "#eef5ff", "valign": "top"})


class OdsV11StyleInterchangeTests(unittest.TestCase):
    def test_ods_v11_styles_and_sheet_styles_roundtrip_and_approximations(self):
        with tempfile.TemporaryDirectory() as temp:
            wb_path = Path(temp) / "ods_styles.dhwb"
            ods_path = Path(temp) / "stream.ods"
            stage_path = Path(temp) / "ods.stage"
            with closing(Workbook(wb_path, create=True)) as book:
                def m(action, **kw):
                    book.mutate({"action": action, "operation_id": f"{action}-{book.state()}-{len(book.undo)}", "expected_state": book.state(), **kw})
                m("sheet_styles_set", sheet="Sheet1", axis="column", ranges=[[1, 2]], style={"valign": "top", "background": "#f0f4ff"})
                m("sheet_styles_set", sheet="Sheet1", axis="row", ranges=[[1, 1]], style={"bold": True, "strike": True})
                m("edit", cells=[
                    {
                        "row": 1, "col": 1, "source": "Styled",
                        "style": {
                            "underline": "double", "vert_align": "superscript", "font_size": 10.5,
                            "align": "justify", "indent": 2, "rotation": -45, "shrink_to_fit": True,
                            "border_left": "double", "border_left_color": "#cc0000",
                            "border_diagonal_down": "thin", "border_diagonal_down_color": "#008800",
                            "border_diagonal_up": "medium", "border_diagonal_up_color": "#0000cc",
                        },
                    },
                    {
                        "row": 2, "col": 1, "source": "Grad",
                        "style": {
                            "vertical_text": True,
                            "fill": {
                                "type": "gradient", "gradient_type": "linear", "degree": 90,
                                "stops": [{"position": 0.0, "color": "#112233"}, {"position": 1.0, "color": "#ddeeff"}],
                            },
                        },
                    },
                    {
                        "row": 3, "col": 1, "source": "Approx",
                        "style": {
                            "border_top": "slant_dash_dot",
                            "fill": {"type": "pattern", "pattern": "dark_trellis", "fg_color": "#000000"},
                        },
                    },
                ])
                report = ConversionReport()
                with book.stream_workbook() as sheets_iter:
                    ods_stream.write_workbook(ods_path, sheets_iter, report, lambda *_: None)
                cats = {(e["category"], e["severity"]) for e in report.entries()}
                self.assertIn(("style.fill", "omitted"), cats)
                self.assertIn(("style.border", "approximated"), cats)

            stage_path.touch()
            with closing(ImportStage(stage_path)) as sink:
                re_report = ods_stream.read_workbook(ods_path, {"mode": "formulas"}, sink, lambda *_: None)
                self.assertEqual(re_report.entries(), [])
                geoms = sink.sheet_geometries()
                ss = geoms[0]["sheet_styles"]
                self.assertEqual([(r[0], r[1]) for r in ss["row_ranges"]], [(1, 1)])
                self.assertEqual([(c[0], c[1]) for c in ss["column_ranges"]], [(1, 2)])
                cells = [c for batch in sink.iter_cells(0) for c in batch]
                # Row 1 col 1 round-trips exact ODF styles including independent diagonals and colored double border!
                import json
                s1 = json.loads(cells[0][4])
                self.assertEqual(s1["underline"], "double")
                self.assertEqual(s1["vert_align"], "superscript")
                self.assertEqual(s1["font_size"], 10.5)
                self.assertEqual(s1["indent"], 2)
                self.assertEqual(s1["rotation"], -45)
                self.assertTrue(s1["shrink_to_fit"])
                self.assertEqual(s1["border_left"], "double")
                self.assertEqual(s1["border_left_color"], "#cc0000")
                self.assertEqual(s1["border_diagonal_down"], "thin")
                self.assertEqual(s1["border_diagonal_down_color"], "#008800")
                self.assertEqual(s1["border_diagonal_up"], "medium")
                self.assertEqual(s1["border_diagonal_up_color"], "#0000cc")
                # Row 2 col 1 round-trips vertical_text and linear gradient!
                s2 = json.loads(cells[1][4])
                self.assertTrue(s2["vertical_text"])
                self.assertEqual(s2["fill"]["gradient_type"], "linear")
                self.assertEqual(s2["fill"]["degree"], 90)
                self.assertEqual(s2["fill"]["stops"][0]["color"], "#112233")
                self.assertEqual(s2["fill"]["stops"][1]["color"], "#ddeeff")

    def test_whole_workbook_export_preserves_row_col_defaults_for_excel_and_calc(self):
        """Populated cells without overrides omit s/table:style-name; partial overrides emit merged effective style."""
        import xml.etree.ElementTree as ET
        import zipfile
        with tempfile.TemporaryDirectory() as tmp:
            wb_path = Path(tmp) / "defaults.dhwb"
            xlsx_path = Path(tmp) / "defaults.xlsx"
            ods_path = Path(tmp) / "defaults.ods"
            with closing(Workbook(wb_path, create=True)) as book:
                book.mutate({
                    "action": "sheet_styles_set", "sheet": "Sheet1", "axis": "column", "ranges": [[1, 1]],
                    "style": {"background": "#eef2ff", "bold": True},
                    "expected_state": book.state(), "operation_id": "op1",
                })
                book.mutate({
                    "action": "edit", "sheet": "Sheet1",
                    "cells": [
                        {"row": 1, "col": 1, "source": "Inherits"},
                        {"row": 2, "col": 1, "source": "Override", "style": {"italic": True}},
                    ],
                    "expected_state": book.state(), "operation_id": "op2",
                })
                with book.stream_workbook() as sheets_iter:
                    xlsx_stream.write_workbook(xlsx_path, sheets_iter, ConversionReport(), lambda *_: None)
                with book.stream_workbook() as sheets_iter:
                    ods_stream.write_workbook(ods_path, sheets_iter, ConversionReport(), lambda *_: None)

            with zipfile.ZipFile(xlsx_path) as zf:
                s1 = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                styles_root = ET.fromstring(zf.read("xl/styles.xml"))
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            by_ref = {c.get("r"): c for c in s1.findall(f".//{ns}c")}
            # A1 has empty stored style inside styled column A -> s attribute omitted so Excel inherits <col style>.
            self.assertNotIn("s", by_ref["A1"].attrib)
            # A2 has partial override (italic) -> emits merged style (bold + italic + background).
            self.assertIn("s", by_ref["A2"].attrib)
            from datahorizon.xlsx_styles import XlsxStyles
            with zipfile.ZipFile(xlsx_path) as zf:
                xs = XlsxStyles(zf, "xl/styles.xml", report=ConversionReport())
                a2_style = xs.style(by_ref["A2"].get("s"))
            self.assertTrue(a2_style.get("bold"))
            self.assertTrue(a2_style.get("italic"))
            self.assertEqual(a2_style.get("background"), "#eef2ff")

            with zipfile.ZipFile(ods_path) as zf:
                content = ET.fromstring(zf.read("content.xml"))
            t_ns = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
            rows_el = content.findall(f".//{t_ns}table-row")
            a1_cell = rows_el[0].find(f"{t_ns}table-cell")
            a2_cell = rows_el[1].find(f"{t_ns}table-cell")
            self.assertNotIn(f"{t_ns}style-name", a1_cell.attrib)
            self.assertIn(f"{t_ns}style-name", a2_cell.attrib)

    def test_xlsx_apply_alignment_zero_and_ods_nonfinite_fuzz(self):
        from datahorizon.ods import OdsStyles, O, Y, F, DRAW_NS, q
        from datahorizon.xlsx_styles import XlsxStyles
        from xlsx_builder import workbook_bytes
        import io
        import xml.etree.ElementTree as ET
        import zipfile
        # XLSX applyAlignment="0" with no base <alignment> ignores cell <alignment>.
        styles_xml = (
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="0">'
            '<alignment horizontal="center" wrapText="1"/></xf>'
            '</cellXfs></styleSheet>'
        )
        data = workbook_bytes({"Sheet1": '<row r="1"><c r="A1" s="1"><v>1</v></c></row>'}, styles_xml=styles_xml)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            xs = XlsxStyles(zf, "xl/styles.xml", report=ConversionReport())
            s = xs.style("1")
            self.assertNotIn("align", s)
            self.assertNotIn("wrap", s)

        # ODS non-finite / overflow numeric attributes do not raise OverflowError or INVALID_STYLE.
        root = ET.Element(q(O, "document-content"))
        ET.SubElement(root, q(DRAW_NS, "gradient"), {
            q(DRAW_NS, "name"): "GBad", q(DRAW_NS, "style"): "linear",
            q(DRAW_NS, "start-color"): "#112233", q(DRAW_NS, "end-color"): "#445566",
            q(DRAW_NS, "angle"): "nan",
        })
        st = ET.SubElement(root, q(Y, "style"), {q(Y, "name"): "SBad", q(Y, "family"): "table-cell"})
        ET.SubElement(st, q(Y, "text-properties"), {q(F, "font-size"): ("9" * 400) + "pt"})
        ET.SubElement(st, q(Y, "paragraph-properties"), {q(F, "margin-left"): ("9" * 400) + "pt"})
        ET.SubElement(st, q(Y, "table-cell-properties"), {
            q(DRAW_NS, "fill"): "gradient", q(DRAW_NS, "fill-gradient-name"): "GBad",
            q(Y, "rotation-angle"): "inf",
        })
        rep = ConversionReport()
        parsed = OdsStyles([root], report=rep).style("SBad")
        self.assertEqual(parsed, {})
        self.assertTrue(rep.entries())


if __name__ == "__main__":
    unittest.main()
