# SPDX-License-Identifier: GPL-3.0-only
"""Check fixed and caller-relative defined expressions in both workbook writers."""
import base64
from contextlib import closing
import io
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from datahorizon import interchange, names, ods, ods_stream, xlsx_stream
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import Workbook
from test_export_unevaluable import ServiceCase
from test_sheet_tables import mutate


class NameExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.book = Workbook(self.root / "origin.dhwb", create=True)
        self.addCleanup(self.book.close)
        mutate(self.book, action="sheet_add", name="Client's data")
        mutate(self.book, action="edit", cells=[dict(row=1, col=1, source="7"), dict(row=3, col=3, source="13")])
        mutate(self.book, action="edit", sheet="Client's data", cells=[dict(row=1, col=1, source="23")])

    def save(self, name, formula, **options):
        mutate(self.book, action="name_save", name=name, kind="expression", formula=formula, **options)

    def export(self, ext, stream):
        if stream:
            path = self.root / f"stream.{ext}"
            report = ConversionReport()
            writer = xlsx_stream if ext == "xlsx" else ods_stream
            with self.book.stream_workbook() as sheets:
                writer.write_workbook(path, sheets, report, lambda *_: None)
            return path.read_bytes(), report.entries()
        writer = interchange.xlsx_export if ext == "xlsx" else ods.ods_export
        result = writer(self.book.read_workbook(require_values=True), dict(mode="formulas"))
        return base64.b64decode(result["file_base64"]), result["report_entries"]

    def restore(self, ext, stream, data):
        preview = interchange.xlsx_preview if ext == "xlsx" else ods.ods_preview
        parsed = preview(dict(mode="formulas", scope="workbook", file_base64=base64.b64encode(data).decode()))
        self.assertEqual(parsed["report_entries"], [])
        book = Workbook(self.root / f"{ext}-{stream}.dhwb", create=True)
        self.addCleanup(book.close)
        mutate(book, action="workbook_import", sheets=parsed["workbook_sheets"], defined_names=parsed["workbook_names"])
        return book

    def test_fixed_relative_mixed_and_explicit_sheet(self):
        self.save("FixedValue", "=Sheet1!A1*2")
        self.save("Template", "=Sheet1!C3*2", base_row=2, base_col=2, base_sheet="Sheet1")
        self.save("BasedName", "=$A$1*2", base_sheet="Sheet1")
        self.save("OtherBase", "=SUM(A1:A1)", base_sheet="Client's data")
        self.save("Mixed", "=Sheet1!$C3+Sheet1!C$3", base_col=2, base_row=2)
        self.save("FromCell", "=Sheet1!A1")
        self.save("LocalFixed", "=A1*2", scope_sheet="Client's data")
        mutate(self.book, action="edit", sheet="Client's data", cells=[
            dict(row=1, col=2, source="=FixedValue"), dict(row=1, col=4, source="=LocalFixed"), dict(row=2, col=2, source="=Template"),
            dict(row=3, col=2, source="=BasedName"), dict(row=2, col=4, source="=OtherBase"),
            dict(row=2, col=5, source="=FromCell"), dict(row=2, col=3, source="=Mixed")])

        def values(book):
            return [c["value"] for c in book.read("Client's data", dict(r1=1, c1=2, r2=3, c2=5))["cells"]]

        original = names.names(self.book.db)
        self.assertEqual(values(self.book), [14, 46, 26, 13, 23, 7, 14])
        for ext in ("xlsx", "ods"):
            for stream in (False, True):
                with self.subTest(ext=ext, stream=stream):
                    data, entries = self.export(ext, stream)
                    self.assertEqual(names.names(self.book.db), original)
                    name_entries = [e for e in entries if e["category"] == "workbook.defined_name"]
                    self.assertEqual({e["severity"] for e in name_entries}, {"converted"})
                    with ZipFile(io.BytesIO(data)) as package:
                        if ext == "xlsx":
                            root = ET.fromstring(package.read("xl/workbook.xml"))
                            bodies = {e.get("name"): e.text for e in root.iter(f"{{{interchange.S}}}definedName")}
                            self.assertEqual(bodies["FixedValue"], "Sheet1!$A$1*2")
                            self.assertEqual(bodies["Template"], "Sheet1!B2*2")
                            self.assertEqual(bodies["Mixed"], "Sheet1!$C2+Sheet1!B$3")
                            self.assertEqual(bodies["OtherBase"], "SUM('Client''s data'!$A$1:$A$1)")
                        else:
                            root = ET.fromstring(package.read("content.xml"))
                            bases = {e.get(ods.q(ods.T, "name")): e.get(ods.q(ods.T, "base-cell-address"))
                                     for e in root.iter(ods.q(ods.T, "named-expression"))}
                            self.assertIn("Client''s data", bases["OtherBase"])
                            self.assertTrue(bases["Template"].endswith(".$B$2"))
                    restored = self.restore(ext, stream, data)
                    self.assertEqual(values(restored), values(self.book))
                    self.assertEqual(names.find(restored.db, "FromCell")["kind"], "expression")

    def test_independent_xlsx_reader_sees_adjusted_operands(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("Optional openpyxl reader unavailable")
        self.save("FixedValue", "=Sheet1!A1*2")
        self.save("OffsetValue", "=C3*2", base_sheet="Client's data", base_row=2, base_col=2)
        for stream in (False, True):
            data, _ = self.export("xlsx", stream)
            with closing(openpyxl.load_workbook(io.BytesIO(data))) as workbook:
                self.assertEqual(workbook.defined_names["FixedValue"].attr_text, "Sheet1!$A$1*2")
                self.assertEqual(workbook.defined_names["OffsetValue"].attr_text, "'Client''s data'!B2*2")

    def test_unsafe_offsets_and_caller_sheet_are_visible(self):
        self.save("OffGrid", "=Sheet1!A1+1", base_col=2)
        self.save("CallerSheet", "=$A$1*2")
        for ext, ident in [("xlsx", "OffGrid"), ("ods", "CallerSheet")]:
            for stream in (False, True):
                with self.subTest(ext=ext, stream=stream):
                    _, entries = self.export(ext, stream)
                    warnings = [e["detail"] for e in entries if e["severity"] == "approximated"]
                    self.assertTrue(any(ident in message for message in warnings), warnings)

    def test_rewrites_only_reference_tokens_and_reports_expansion_limits(self):
        from datahorizon.name_export import export_names

        report = ConversionReport()

        def expression(name, source):
            return dict(name=name, kind="expression", formula=source)

        formulas = [
            expression("Parts", '=SUM(A1:B2)+LEN("A1")+Sales[A1]+LOG10(C4)'),
            expression("Columns", "=SUM(A:$D)+SUM(1:$3)"),
            expression("TooLong", "=A1+1".ljust(names.MAX_FORMULA_BYTES)),
            expression("Opaque", '="unfinished'),
        ]
        result = export_names(formulas, ["Sheet1"], report, "xlsx")
        self.assertEqual(result[0]["formula"], '=SUM($A$1:$B$2)+LEN("A1")+Sales[A1]+LOG10($C$4)')
        self.assertEqual(result[1]["formula"], "=SUM($A:$D)+SUM($1:$3)")
        self.assertEqual(result[2:], formulas[2:])
        warnings = [e["detail"] for e in report.entries() if e["severity"] == "approximated"]
        self.assertEqual(len(warnings), 2)
        self.assertTrue(all("item" in line for line in report.lines()))
        self.assertTrue(any("TooLong" in w for w in warnings))
        self.assertTrue(any("Opaque" in w for w in warnings))


class NameExportJobTests(ServiceCase):
    def test_moved_names_recalculate_on_both_sides_of_staged_transfer(self):
        def check(book, expected):
            self.assertTrue(book.wait_for_calculation(timeout=5, expected_state=book.state)["completed"])
            cells = book.read("Summary", 1, 3, 1, 5)["cells"]
            self.assertEqual([c["value"] for c in cells], [expected] * 3)

        with closing(self.client.open(self.temp / "source.dhwb", create=True)) as book:
            book.apply("sheet_add", name="Summary")
            book.save_name("UnitCost", "Sheet1!A1")
            book.save_name("Doubled", kind="expression", formula="=Sheet1!A1*2")
            book.save_name("Based", kind="expression", formula="=A1*2", base_sheet="Sheet1")
            book.set(1, 1, "7")
            book.apply("edit", sheet="Summary", cells=[dict(row=1, col=i, source=s) for i, s in
                       enumerate(("=UnitCost*2", "=Doubled", "=Based"), start=3)])
            check(book, 14)
            book.apply("move", sheet="Sheet1", r1=1, c1=1, row=2, col=2, cut_state=book.state)
            check(book, 14)
            for ext in ("xlsx", "ods"):
                with self.subTest(ext=ext):
                    path = self.temp / f"job.{ext}"
                    receipt = book.export_spreadsheet_file(path)
                    self.assertTrue(any(e["category"] == "workbook.defined_name" and e["severity"] == "converted"
                                        for e in receipt["report_entries"]))
                    with closing(self.imported(path, "restored-" + ext)) as restored:
                        check(restored, 14)
                        restored.set(2, 2, "11")
                        check(restored, 22)
            book.apply("undo")
            check(book, 14)
            book.set(1, 1, "8")
            check(book, 16)
