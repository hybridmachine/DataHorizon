# SPDX-License-Identifier: GPL-3.0-only
"""Fixed XLSX arrays, dynamic metadata and cached child ownership."""
import base64
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
import uuid
from xml.etree import ElementTree as ET
import zipfile

from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError, Workbook
from datahorizon.interchange import xlsx_export, xlsx_preview
from datahorizon.xlsx_stream import read_workbook, write_workbook
from test_attachments_interchange import _apply_preview_workbook, _stage_and_apply
from test_export_unevaluable import CORPUS, ServiceCase
from test_fixed_array_catalog import op
from test_xlsx_arrays import package
from test_xlsx_stream import ListSink
from xlsx_builder import workbook_bytes


ROWS = """
<row r="1"><c r="A1"><v>2</v></c>
<c r="B1"><f t="array" ref="B1:B3">A1:A3*2</f><v>91</v></c>
<c r="C1"><f t="array" ref="C1">SUM(A1:A3*2)</f><v>92</v></c>
<c r="D1" cm="2"><f t="array" ref="D1:D2">_xlfn.SEQUENCE(A1)</f><v>93</v></c></row>
<row r="2"><c r="A2"><v>3</v></c><c r="B2" s="1"><v>94</v></c><c r="D2"><v>95</v></c></row>
<row r="3"><c r="A3"><v>4</v></c><c r="B3"><v>96</v></c></row>"""


def preview(data, mode="formulas", scope="workbook"):
    return xlsx_preview(dict(file_base64=base64.b64encode(data).decode(), scope=scope, mode=mode))


class FixedPackages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def book(self):
        book = Workbook(self.root / (uuid.uuid4().hex + ".dhwb"), create=True)
        self.addCleanup(book.close)
        return book

    def read(self, data, mode, stream):
        if stream:
            sink = ListSink()
            path = self.root / "test.xlsx"
            path.write_bytes(data)
            report = read_workbook(path, dict(mode=mode), sink, lambda *_: None)
            return sink.sheets[0][1], sink.geometries[0], report.entries()
        result = preview(data, mode)
        sheet = result["workbook_sheets"][0]
        return sheet["cells"], sheet.get("geometry", {}), result["report_entries"]

    def test_stale_styled_caches_mixed_with_dynamic_metadata(self):
        for strict in (False, True):
            data = package(ROWS, strict=strict)
            for mode in ("mixed", "formulas", "values"):
                cells, geom, entries = self.read(data, mode, False)
                self.assertEqual((cells, geom, entries), self.read(data, mode, True))
                self.assertFalse(entries)
                col = [c for c in cells if c["col"] == 2]
                self.assertTrue(col[1]["style"]["bold"])
                if mode == "values":
                    self.assertNotIn("fixed_arrays", geom)
                    self.assertEqual([c["source"] for c in col], ["91", "94", "96"])
                    continue
                self.assertEqual([c["source"] for c in col], ["=A1:A3*2", "", ""])
                self.assertEqual(geom["fixed_arrays"], [[1, 2, 3, 2], [1, 3, 1, 3]])
                book = self.book()
                _apply_preview_workbook(book, preview(data, mode))
                self.check(book)
                op(book, "edit", cells=[dict(row=1, col=1, source="4")])
                result = book.read("Sheet1", dict(r1=1, r2=4, c1=2, c2=4))
                self.assertEqual([c["value"] for c in result["cells"]], [8, 22, 1, 6, 2, 8, 3, 4])

    def check(self, book):
        result = book.read("Sheet1", dict(r1=1, r2=3, c1=2, c2=4))
        self.assertEqual(result["fixed_arrays"], [[1, 2, 3, 2], [1, 3, 1, 3]])
        self.assertEqual([c["value"] for c in result["cells"]], [4, 18, 1, 6, 2, 8])
        self.assertTrue(result["cells"][3]["style"]["bold"])

    def test_writers_preserve_single_cell_context_and_isolate_sheet_ownership(self):
        original = self.book()
        _apply_preview_workbook(original, preview(package(ROWS)))
        op(original, "sheet_add", name="Other")
        op(original, "fixed_array_set", sheet="Other", r1=1, r2=2, c1=4, c2=4, formula="=SEQUENCE(2)")
        for stream in (False, True):
            path = self.root / f"roundtrip-{stream}.xlsx"
            if stream:
                with original.stream_workbook() as source:
                    write_workbook(path, source, ConversionReport(), lambda *_: None)
            else:
                out = xlsx_export(original.read_workbook(), dict(mode="formulas"))
                path.write_bytes(base64.b64decode(out["file_base64"]))
            with zipfile.ZipFile(path) as archive:
                first = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                second = ET.fromstring(archive.read("xl/worksheets/sheet2.xml"))
                for sheet, address, ref, cm in ((first,"B1","B1:B3",None), (first,"C1","C1",None),
                                                (first,"D1","D1","1"), (second,"D1","D1:D2",None)):
                    cell = sheet.find(f".//{{*}}c[@r='{address}']")
                    self.assertEqual(cell.get("cm"), cm)
                    self.assertEqual(cell.find("{*}f").attrib, {"t":"array", "ref":ref})
                self.assertEqual(len(ET.fromstring(archive.read("xl/metadata.xml")).find("{*}cellMetadata")), 1)
                self.assertIsNotNone(first.find(".//{*}c[@r='B2']").get("s"))
            for staged in (False, True):
                restored = self.book()
                if staged:
                    summary, _ = _stage_and_apply(restored, path, "xlsx", self.root, mode="mixed")
                else:
                    summary = preview(path.read_bytes(), "mixed")
                    _apply_preview_workbook(restored, summary)
                self.assertEqual(summary["report_entries"], [])
                self.check(restored)
                self.assertEqual(restored.read("Other", dict(r1=2,r2=2,c1=4,c2=4))["fixed_arrays"], [[1,4,2,4]])

    def test_unadmitted_formulas_and_selected_sheet_import_keep_fallback(self):
        for expr in ("SEQUENCE()", "UNKNOWN(A1:A3)", "A1+"):
            data = package(ROWS.replace("A1:A3*2</f>", expr + "</f>"))
            for stream in (False, True):
                cells, geom, entries = self.read(data, "mixed", stream)
                self.assertTrue(entries)
                self.assertEqual(geom["fixed_arrays"], [[1,3,1,3]])
                self.assertEqual([c["source"] for c in cells if c["col"] == 2], ["91","94","96"])
        selected = preview(package(ROWS), "mixed", "selection")
        self.assertEqual(selected["report_entries"][0]["category"], "formula.array")
        self.assertEqual([c["source"] for c in selected["cells"] if c["col"] == 2], ["91","94","96"])

    def test_independent_fixed_array_packages(self):
        try:
            import openpyxl
            import xlsxwriter
        except ImportError:
            self.skipTest("Optional XlsxWriter and openpyxl readers unavailable")
        source = self.root / "original.xlsx"
        with xlsxwriter.Workbook(source) as writer:
            sheet = writer.add_worksheet()
            sheet.write_column("A1", [1, 3, 5])
            sheet.write_column("B1", [2, 4, 6])
            sheet.write_array_formula("C1:C3", "{=A1:A3*B1:B3}")
            sheet.write_array_formula("D1", "{=SUM(A1:A3*B1:B3)}")
        for stream in (False, True):
            book = self.book()
            path = self.root / f"independent-{stream}.xlsx"
            if stream:
                summary, _ = _stage_and_apply(book, source, "xlsx", self.root, mode="mixed")
                with book.stream_workbook() as snapshot:
                    write_workbook(path, snapshot, ConversionReport(), lambda *_: None)
            else:
                summary = preview(source.read_bytes(), "mixed")
                _apply_preview_workbook(book, summary)
                output = xlsx_export(book.read_workbook(), dict(mode="formulas"))
                path.write_bytes(base64.b64decode(output["file_base64"]))
            self.assertEqual(summary["report_entries"], [])
            result = book.read("Sheet1", dict(r1=1, c1=3, r2=3, c2=4))
            self.assertEqual([c["value"] for c in result["cells"]], [2, 44, 12, 30])
            with closing(openpyxl.load_workbook(path)) as check:
                self.assertEqual(check.active.array_formulae, {"C1":"C1:C3", "D1":"D1"})
                self.assertEqual(check.active["C1"].value.text, "=A1:A3*B1:B3")
                self.assertEqual(check.active["D1"].value.text, "=SUM(A1:A3*B1:B3)")

    def test_conflicting_arrays_malformed_extents_and_limits_reject(self):
        for data, code in (
            (package(ROWS.replace('ref="B1:B3"', 'ref="A1:B3"')), "INVALID_SPREADSHEET"),
            (package(ROWS.replace('ref="B1:B3"', 'ref="B1:B65537"')), "LIMIT"),
            (package(ROWS.replace('ref="B1:B3"', 'ref="B1:D2"')), "INVALID_SPREADSHEET"),
            (package(ROWS.replace("<v>94", "<f>42</f><v>94")), "INVALID_SPREADSHEET"),
            (package(ROWS.replace('ref="B1:B3"', 'ref="B1:BAD"')), "INVALID_SPREADSHEET"),
            (workbook_bytes({f"S{i}":'<row r="1"><c r="A1"><f t="array" ref="A1:A65536">1</f></c></row>'
                             for i in range(5)}), "LIMIT"),
            (workbook_bytes({"S":"".join(f'<row r="{i}"><c r="A{i}"><f t="array" ref="A{i}">1</f></c></row>'
                                         for i in range(1,258))}), "LIMIT"),
        ):
            for stream in (False, True):
                with self.subTest(stream=stream, code=code), self.assertRaises(EngineError) as error:
                    self.read(data, "formulas", stream)
                self.assertEqual(error.exception.body["code"], code)


class FixedServiceTests(ServiceCase):
    def test_legacy_corpus_retains_only_what_if_warning_and_recalculates(self):
        path = CORPUS / "array-data-table.xlsx"
        for mode in ("mixed", "formulas", "values"):
            summary = self.client.prepare_spreadsheet_file(path, mode=mode, local=True)
            inline = preview(path.read_bytes(), mode)
            self.assertEqual(summary["report_entries"], inline["report_entries"])
            self.assertEqual([e["category"] for e in summary["report_entries"]],
                             [] if mode == "values" else ["formula.data_table"])
            if mode != "values":
                self.assertEqual(summary["sheets"][0]["fixed_arrays"], [[1,3,3,3]])
                self.assertEqual(summary["report_entries"][0]["samples"], [dict(sheet="Arrays", cell="B8")])
            with closing(self.client.open(self.temp / (mode + ".dhwb"), create=True)) as book:
                book.import_staged(summary)
                self.assertEqual([c["value"] for c in book.read("Arrays", 1, 3, 3, 3)["cells"]], [2,12,30])
                book.set(3, 1, "10", sheet="Arrays")
                child = book.read("Arrays", 3, 3, 3, 3)
                if mode == "values":
                    self.assertNotIn("fixed_arrays", child)
                    self.assertEqual(child["cells"][0]["value"], 30)
                    continue
                self.assertEqual(child["cells"][0]["value"], 60)
                book.apply("undo")
                self.assertEqual(book.read("Arrays", 3, 3, 3, 3)["cells"][0]["value"], 30)
                book.apply("redo")
                out = self.temp / (mode + ".xlsx")
                book.export_spreadsheet_file(out)
                with closing(self.imported(out, mode + "-again")) as restored:
                    self.assertEqual(restored.read("Arrays", 3, 3, 3, 3)["cells"][0]["value"], 60)
