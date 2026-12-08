# SPDX-License-Identifier: GPL-3.0-only
"""XLSX and ODS number-format interchange & date_mode tests for Increment 4 (PR 4C)."""

import base64
import io
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))

from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import Workbook
from datahorizon.format_codes import BUILTIN_NUM_FMTS
from datahorizon.interchange import S, xlsx_export, xlsx_preview
from datahorizon.ods import ods_export, ods_preview
from datahorizon.ods_stream import read_workbook as ods_stream_read, write_workbook as ods_stream_write
from datahorizon.xlsx_stream import read_workbook as xlsx_stream_read, write_workbook as xlsx_stream_write
from datahorizon.import_stage import ImportStage
from tests.test_interchange import fixture as xlsx_fixture


def _build_xlsx(sheet_xml: str, styles_xml: str, *, date1904: bool = False) -> bytes:
    base = xlsx_fixture(sheet_xml)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/workbook.xml" and date1904:
                data = data.replace(b"<sheets>", b'<workbookPr date1904="1"/><sheets>')
            dst.writestr(name, data)
        dst.writestr("xl/styles.xml", styles_xml)
    return out.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class NumberFormatInterchangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_xlsx_builtins_custom_uninterpreted_and_locale_roundtrip(self):
        styles_xml = (
            f'<styleSheet xmlns="{S}">'
            '<numFmts count="4">'
            '<numFmt numFmtId="164" formatCode="#,##0.00;[Red]-#,##0.00"/>'
            '<numFmt numFmtId="165" formatCode="[$€-407]#,##0.00"/>'
            '<numFmt numFmtId="166" formatCode="[Bogus]#,##0"/>'
            '<numFmt numFmtId="167" formatCode="[&gt;100][Green]#,##0;[&lt;=0][Red](#,##0);0"/>'
            "</numFmts>"
            "<fonts><font/></fonts><fills><fill/></fills><borders><border/></borders>"
            "<cellXfs>"
            '<xf numFmtId="0"/>'
            '<xf numFmtId="8"/>'    # $#,##0.00;[Red]($#,##0.00)
            '<xf numFmtId="12"/>'   # # ?/?
            '<xf numFmtId="15"/>'   # d-mmm-yy
            '<xf numFmtId="44"/>'   # Accounting $
            '<xf numFmtId="46"/>'   # [h]:mm:ss (elapsed)
            '<xf numFmtId="164"/>'  # custom red negative
            '<xf numFmtId="165"/>'  # locale euro
            '<xf numFmtId="166"/>'  # uninterpreted
            '<xf numFmtId="167"/>'  # conditional color
            "</cellXfs></styleSheet>"
        )
        cells_xml = (
            '<c r="A1" s="1"><v>-1234.5</v></c>'
            '<c r="A2" s="2"><v>1.5</v></c>'
            '<c r="A3" s="3"><v>45366</v></c>'
            '<c r="A4" s="4"><v>99.5</v></c>'
            '<c r="A5" s="5"><v>1.5</v></c>'
            '<c r="A6" s="6"><v>-42.25</v></c>'
            '<c r="A7" s="7"><v>10.5</v></c>'
            '<c r="A8" s="8"><v>77.25</v></c>'
            '<c r="A9" s="9"><v>250</v></c>'
        )
        pkg = _build_xlsx(cells_xml, styles_xml)

        # Bounded preview & apply -> verify native styles, display, and section colors.
        preview = xlsx_preview({"file_base64": _b64(pkg), "scope": "workbook", "mode": "formulas"})
        self.assertTrue(preview["can_import"], preview)
        cats = {(e["category"], e["severity"]) for e in preview["report_entries"]}
        self.assertIn(("cell.serial_date_converted", "converted"), cats)
        self.assertIn(("style.number_format", "approximated"), cats)
        # No style.number_format omissions!
        self.assertNotIn(("style.number_format", "omitted"), cats)

        wb_path = self.root / "rt.dhwb"
        book = Workbook(wb_path, create=True)
        try:
            book.mutate({
                "operation_id": "imp-1",
                "expected_state": book.state(),
                "action": "workbook_import",
                "sheets": preview["workbook_sheets"],
                "geometries": preview.get("geometries", []),
                "target": "replace_empty",
            })
            self.assertEqual(book.info()["format_version"], 12)
            sheet_name = book.info()["sheets"][0]["name"]
            rng = book.read(sheet_name, {"r1": 1, "c1": 1, "r2": 9, "c2": 1})
            by_row = {c["row"]: c for c in rng["cells"]}

            self.assertEqual(by_row[1]["display"], "($1,234.50)")
            self.assertEqual(by_row[1]["effective_style"]["text_color"], "#ff0000")
            self.assertEqual(by_row[2]["display"], "1 1/2")
            self.assertEqual(by_row[3]["kind"], "date")
            self.assertEqual(by_row[3]["source"], "2024-03-15")
            self.assertEqual(by_row[3]["display"], "15-Mar-24")
            self.assertEqual(by_row[4]["display"], " $ 99.50 ")
            # Elapsed [h]:mm:ss MUST stay numeric (not Temporal)!
            self.assertEqual(by_row[5]["kind"], "number")
            self.assertEqual(by_row[5]["display"], "36:00:00")
            self.assertEqual(by_row[6]["display"], "-42.25")
            self.assertEqual(by_row[6]["effective_style"]["text_color"], "#ff0000")
            self.assertEqual(by_row[7]["display"], "€10.50")
            # Uninterpreted code kept verbatim and rendered as General!
            self.assertEqual(by_row[8]["style"]["number_format"], "[Bogus]#,##0")
            self.assertEqual(by_row[8]["display"], "77.25")
            self.assertEqual(by_row[9]["display"], "250")
            self.assertEqual(by_row[9]["effective_style"]["text_color"], "#00ff00")

            # Export to XLSX (bounded + streaming) and verify built-in IDs + verbatim uninterpreted code!
            exported = xlsx_export(book.read_workbook(), {"mode": "formulas", "scope": "workbook"})
            exp_bytes = base64.b64decode(exported["file_base64"])
            with zipfile.ZipFile(io.BytesIO(exp_bytes)) as z:
                styles_root = ET.fromstring(z.read("xl/styles.xml"))
            num_fmts = {el.get("formatCode") for el in styles_root.findall(f"{{{S}}}numFmts/{{{S}}}numFmt")}
            # Uninterpreted code preserved verbatim in exported xl/styles.xml!
            self.assertIn("[Bogus]#,##0", num_fmts)
            # Standard built-in codes (8, 12, 15, 44, 46) emitted via built-in numFmtId, NOT duplicated in <numFmts>!
            self.assertNotIn(BUILTIN_NUM_FMTS[8], num_fmts)
            self.assertNotIn(BUILTIN_NUM_FMTS[12], num_fmts)
            self.assertNotIn(BUILTIN_NUM_FMTS[46], num_fmts)

            # Streaming export + streaming re-import produces identical native styles!
            stream_out = self.root / "stream.xlsx"
            with book.stream_workbook() as sheets_iter:
                xlsx_stream_write(stream_out, sheets_iter, ConversionReport(), lambda *_: None)
            stage_path = self.root / "stage.sqlite"
            stage_path.touch()
            stage = ImportStage(stage_path)
            try:
                xlsx_stream_read(stream_out, {"mode": "formulas", "scope": "workbook"}, stage, lambda *_: None)
                rows = list(stage.iter_cells(0))
                flat = [item for batch in rows for item in batch]
                # All 9 cells survived round-trip with identical custom number_format codes!
                self.assertEqual(len(flat), 9)
                by_r = {r: (src, k, st) for r, _c, src, k, st in flat}
                self.assertIn("[Bogus]#,##0", by_r[8][2])
                self.assertEqual(by_r[5][1], "number")
            finally:
                stage.close()
        finally:
            book.close()

    def test_xlsx_date_mode_native_vs_serial_and_1904_and_col_default(self):
        styles_xml = (
            f'<styleSheet xmlns="{S}">'
            "<fonts><font/></fonts><fills><fill/></fills><borders><border/></borders>"
            '<cellXfs><xf numFmtId="0"/><xf numFmtId="15"/><xf numFmtId="46"/></cellXfs>'
            "</styleSheet>"
        )
        # Col B has default style 1 (d-mmm-yy); B1 has no s attr -> inherits date format from col!
        # A1 has explicit style 1 (d-mmm-yy), C1 has style 2 ([h]:mm:ss elapsed).
        base = xlsx_fixture('<c r="A1" s="1"><v>1</v></c><c r="B1"><v>2</v></c><c r="C1" s="2"><v>1.5</v></c>')
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "xl/workbook.xml":
                    data = data.replace(b"<sheets>", b'<workbookPr date1904="1"/><sheets>')
                elif name.startswith("xl/worksheets/") and name.endswith(".xml"):
                    data = data.replace(b"<sheetData>", b'<cols><col min="2" max="2" width="12" style="1"/></cols><sheetData>')
                dst.writestr(name, data)
            dst.writestr("xl/styles.xml", styles_xml)
        pkg1904 = out.getvalue()

        # Native mode: converts A1 & B1 using 1904 epoch (1 -> 1904-01-02, 2 -> 1904-01-03), keeps C1 elapsed numeric!
        p_native = xlsx_preview({"file_base64": _b64(pkg1904), "scope": "workbook", "date_mode": "native"})
        cells_n = {(c["row"], c["col"]): c for c in p_native["workbook_sheets"][0]["cells"]}
        self.assertEqual((cells_n[(1, 1)]["kind"], cells_n[(1, 1)]["source"]), ("date", "1904-01-02"))
        self.assertEqual((cells_n[(1, 2)]["kind"], cells_n[(1, 2)]["source"]), ("date", "1904-01-03"))
        self.assertEqual((cells_n[(1, 3)]["kind"], cells_n[(1, 3)]["source"]), ("number", "1.5"))
        conv = [e for e in p_native["report_entries"] if e["category"] == "cell.serial_date_converted"]
        self.assertEqual(len(conv), 1)
        self.assertEqual(conv[0]["count"], 2)

        # Serial mode: keeps A1 & B1 as numbers and warns about 1904 epoch!
        p_serial = xlsx_preview({"file_base64": _b64(pkg1904), "scope": "workbook", "date_mode": "serial"})
        cells_s = {(c["row"], c["col"]): c for c in p_serial["workbook_sheets"][0]["cells"]}
        self.assertEqual((cells_s[(1, 1)]["kind"], cells_s[(1, 1)]["source"]), ("number", "1"))
        self.assertEqual((cells_s[(1, 2)]["kind"], cells_s[(1, 2)]["source"]), ("number", "2"))
        self.assertEqual((cells_s[(1, 3)]["kind"], cells_s[(1, 3)]["source"]), ("number", "1.5"))
        self.assertTrue(any(e["category"] == "workbook.date_system" for e in p_serial["report_entries"]))
        self.assertFalse(any(e["category"] == "cell.serial_date_converted" for e in p_serial["report_entries"]))

        # Verify streaming reader matches tree reader in BOTH native and serial modes!
        pkg_file = self.root / "d1904.xlsx"
        pkg_file.write_bytes(pkg1904)
        for dm, expected_a1 in (("native", ("1904-01-02", "date")), ("serial", ("1", "number"))):
            st_path = self.root / f"st-{dm}.sqlite"
            st_path.touch()
            stage = ImportStage(st_path)
            try:
                ods_rep = xlsx_stream_read(pkg_file, {"mode": "formulas", "scope": "workbook", "date_mode": dm}, stage, lambda *_: None)
                flat = [item for batch in stage.iter_cells(0) for item in batch]
                by_rc = {(r, c): (src, k) for r, c, src, k, _st in flat}
                self.assertEqual(by_rc[(1, 1)], expected_a1)
                self.assertEqual(by_rc[(1, 3)], ("1.5", "number"))
            finally:
                stage.close()

    def test_ods_custom_number_formats_roundtrip_and_corpus_clean(self):
        wb_path = self.root / "ods-nf.dhwb"
        book = Workbook(wb_path, create=True)
        try:
            book.mutate({
                "operation_id": "seed",
                "expected_state": book.state(),
                "action": "edit",
                "sheet": "Sheet1",
                "cells": [
                    {"row": 1, "col": 1, "source": "-1234.5", "style": {"format": "custom", "number_format": "#,##0.00;[Red]-#,##0.00;0.00"}},
                    {"row": 2, "col": 1, "source": "0.00123", "style": {"format": "custom", "number_format": "0.00E+00"}},
                    {"row": 3, "col": 1, "source": "1.5", "style": {"format": "custom", "number_format": "# ?/?"}},
                    {"row": 4, "col": 1, "source": "2024-03-15", "kind": "date", "style": {"format": "custom", "number_format": "d-mmm-yy"}},
                    {"row": 5, "col": 1, "source": "1.5", "style": {"format": "custom", "number_format": "[h]:mm:ss"}},
                    {"row": 6, "col": 1, "source": "00123", "kind": "text", "style": {"format": "custom", "number_format": '"ID-"@'}},
                ],
            })
            # Bounded ODS export -> re-import
            exp = ods_export(book.read_workbook(), {"mode": "formulas", "scope": "workbook"})
            rev = ods_preview({**exp, "scope": "workbook", "mode": "formulas"})
            self.assertTrue(rev["can_import"], rev)
            self.assertEqual(rev["report_entries"], [])
            re_cells = {c["row"]: c for c in rev["workbook_sheets"][0]["cells"]}
            self.assertEqual(re_cells[1]["style"]["number_format"], "#,##0.00;[Red]-#,##0.00;0.00")
            self.assertEqual(re_cells[2]["style"]["number_format"], "0.00E+00")
            self.assertEqual(re_cells[3]["style"]["number_format"], "# ?/?")
            self.assertEqual(re_cells[4]["style"]["number_format"], "d-mmm-yy")
            self.assertEqual(re_cells[5]["style"]["number_format"], "[h]:mm:ss")
            self.assertEqual(re_cells[6]["style"]["number_format"], '"ID-"@')

            # Streaming ODS export -> streaming re-import agrees with 0 report entries
            ods_path = self.root / "stream.ods"
            with book.stream_workbook() as sheets_iter:
                ods_stream_write(ods_path, sheets_iter, ConversionReport(), lambda *_: None)
            st_path = self.root / "ods-stage.sqlite"
            st_path.touch()
            stage = ImportStage(st_path)
            try:
                rep = ods_stream_read(ods_path, {"mode": "formulas", "scope": "workbook"}, stage, lambda *_: None)
                self.assertEqual(rep.entries(), [])
            finally:
                stage.close()
        finally:
            book.close()

        # Verify committed corpus fixtures now have ZERO style.number_format omissions!
        corpus_dir = Path(__file__).resolve().parent / "fixtures" / "corpus"
        ods_corpus = (corpus_dir / "number-format.ods").read_bytes()
        rev_ods = ods_preview({"file_base64": _b64(ods_corpus), "scope": "workbook", "mode": "formulas"})
        self.assertEqual([e for e in rev_ods["report_entries"] if e["category"] == "style.number_format"], [])

        xlsx_corpus = (corpus_dir / "number-formats.xlsx").read_bytes()
        rev_xlsx = xlsx_preview({"file_base64": _b64(xlsx_corpus), "scope": "workbook", "mode": "formulas"})
        self.assertEqual([e for e in rev_xlsx["report_entries"] if e["category"] == "style.number_format"], [])

    def test_pr4c_review_regressions(self):
        import xml.etree.ElementTree as ET
        from datahorizon.ods_formats import N, Y, ods_data_style_to_native, write_ods_custom_data_style

        # 1. ODF General (<number:number min-integer-digits="1"/> without decimal-places) -> {} (General), NOT decimals=0!
        gen_xml = ET.fromstring(
            f'<number:number-style xmlns:number="{N}" xmlns:style="{Y}" style:name="N0">'
            f'<number:number number:min-integer-digits="1"/></number:number-style>'
        )
        self.assertEqual(ods_data_style_to_native(gen_xml, {"N0": gen_xml}), {})

        # 2. ODF <number:boolean-style> -> {} (General)
        bool_xml = ET.fromstring(
            f'<number:boolean-style xmlns:number="{N}" xmlns:style="{Y}" style:name="B0">'
            f'<number:boolean/></number:boolean-style>'
        )
        self.assertEqual(ods_data_style_to_native(bool_xml, {"B0": bool_xml}), {})

        # 3. ODS multi-section edge cases: hide-zero, 1-section conditional, 2-cond without else, sci threshold, E-
        for code, expected in [
            ("#,##0;-#,##0;", "#,##0;-#,##0;"),
            ("[>100][Green]#,##0", "[>100][Green]#,##0;General"),
            ("[>100][Green]#,##0;[<=0][Red]#,##0", "[>100][Green]#,##0;[<=0][Red]#,##0;General"),
            ("[<0.00001]0.00E+00;0.00", "[<1e-05]0.00E+00;0.00"),
            ("0.00E-00", "0.00E-00"),
        ]:
            auto = ET.Element("auto")
            name = write_ods_custom_data_style(auto, "NC0", code)
            self.assertEqual(name, "NC0")
            all_fmts = {el.get(f"{{{Y}}}name"): el for el in auto}
            rt = ods_data_style_to_native(all_fmts["NC0"], all_fmts)
            self.assertIsNotNone(rt, f"Failed round-trip for {code}")
            self.assertEqual(rt.get("number_format"), expected, f"Mismatch for {code}: {rt}")

        # 4. XLSX: explicit General XF (s="2") in date-formatted col B stays numeric;
        #    shifted selection import on col B still converts B1 to date;
        #    serial 60 in date-formatted col B gets explicit General override;
        #    Unicode superscript "²" in style attr does not raise ValueError;
        #    whole-workbook export preserves inherited col custom date format instead of clobbering with date_iso!
        styles_xml = (
            f'<styleSheet xmlns="{S}">'
            '<fonts count="2"><font/><font><b/></font></fonts>'
            '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
            '<borders count="1"><border/></borders>'
            '<cellXfs count="3">'
            '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
            '<xf numFmtId="15" fontId="0" fillId="0" borderId="0" applyNumberFormat="1"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" applyFont="1" applyNumberFormat="1"/>'
            '</cellXfs>'
            '</styleSheet>'
        )
        sheet_xml = (
            f'<worksheet xmlns="{S}">'
            '<cols>'
            '<col min="2" max="2" width="12" style="1"/>'
            '</cols>'
            '<sheetData>'
            '<row r="1">'
            '<c r="B1"><v>45366</v></c>'
            '</row>'
            '<row r="2">'
            '<c r="B2" s="2"><v>45366</v></c>'
            '</row>'
            '<row r="3">'
            '<c r="B3"><v>60</v></c>'
            '</row>'
            '<row r="4">'
            '<c r="B4"><v>-5</v></c>'
            '</row>'
            '</sheetData>'
            '</worksheet>'
        )
        # Verify Unicode superscript "²" in style attr raises EngineError(INVALID_SPREADSHEET), not ValueError!
        from datahorizon.engine import EngineError
        bad_sheet = sheet_xml.replace('</cols>', '<col min="4" max="4" width="12" style="²"/></cols>')
        bad_out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(xlsx_fixture('<c r="A1"><v>1</v></c>'))) as src, zipfile.ZipFile(bad_out, "w") as dst:
            for name in src.namelist():
                dst.writestr(name, bad_sheet if (name.startswith("xl/worksheets/") and name.endswith(".xml")) else src.read(name))
            dst.writestr("xl/styles.xml", styles_xml)
        with self.assertRaises(EngineError) as bad_ctx:
            xlsx_preview({"file_base64": _b64(bad_out.getvalue()), "scope": "workbook", "mode": "formulas"})
        self.assertEqual(bad_ctx.exception.body["code"], "INVALID_SPREADSHEET")
        base = xlsx_fixture('<c r="A1"><v>1</v></c>')
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                    dst.writestr(name, sheet_xml)
                else:
                    dst.writestr(name, src.read(name))
            dst.writestr("xl/styles.xml", styles_xml)
        raw = out.getvalue()
        # Shifted selection import (row=5, col=3): B1 still uses original col 2's date default!
        rev_shift = xlsx_preview({"file_base64": _b64(raw), "scope": "selection", "mode": "formulas", "row": 5, "col": 3})
        self.assertTrue(rev_shift["can_import"], rev_shift)
        by_rc = {(c["row"], c["col"]): c for c in rev_shift["cells"]}
        self.assertEqual(by_rc[(5, 4)]["kind"], "date")
        self.assertEqual(by_rc[(5, 4)]["source"], "2024-03-15")
        # Explicit General XF (s="2") in B2 stays numeric!
        self.assertEqual(by_rc[(6, 4)]["kind"], "number")
        self.assertEqual(by_rc[(6, 4)]["source"], "45366")
        # Failed serial 60 (B3) and negative serial -5 (B4) override inherited col date format with General!
        self.assertEqual(by_rc[(7, 4)]["kind"], "number")
        self.assertEqual(by_rc[(7, 4)]["style"].get("number_format"), "General")
        self.assertEqual(by_rc[(8, 4)]["kind"], "number")
        self.assertEqual(by_rc[(8, 4)]["style"].get("number_format"), "General")

        # Whole-workbook import -> export -> re-import preserves inherited col d-mmm-yy (not clobbered by date_iso)!
        rev_wb = xlsx_preview({"file_base64": _b64(raw), "scope": "workbook", "mode": "formulas"})
        wb_path = self.root / "col-date-rt.dhwb"
        book = Workbook(wb_path, create=True)
        try:
            book.mutate({
                "operation_id": "imp",
                "expected_state": book.state(),
                "action": "workbook_import",
                "sheets": rev_wb["workbook_sheets"],
                "target": "replace_empty",
            })
            exp_x = xlsx_export(book.read_workbook(), {"mode": "formulas", "scope": "workbook"})
            rev_x2 = xlsx_preview({**exp_x, "scope": "workbook", "mode": "formulas"})
            b1 = next(c for c in rev_x2["workbook_sheets"][0]["cells"] if (c["row"], c["col"]) == (1, 2))
            self.assertEqual(b1["kind"], "date")
            self.assertEqual(b1["style"], {})
            ss = rev_x2["workbook_sheets"][0]["geometry"]["sheet_styles"]
            self.assertEqual(ss["styles"][0]["number_format"], "d-mmm-yy")
        finally:
            book.close()


if __name__ == "__main__":
    unittest.main()
