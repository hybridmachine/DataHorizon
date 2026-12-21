# SPDX-License-Identifier: GPL-3.0-only
"""Controls for the external Excel workflow. These are never vendor test results."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from datahorizon.client import LocalService
import qualify_excel_interchange as check


def synthetic_caches(source, target):
    """Supply literal test answers, including physical spill children, without invoking Excel."""
    with ZipFile(source) as src, ZipFile(target, "x") as dst:
        for part in src.namelist():
            data = src.read(part)
            if part == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(data)
                ns = root.tag.removesuffix("worksheet")
                root.find(".//{*}c[@r='J2']/{*}f").set("ref", "J2:J3")
                for ref, answer in {"D2": 5, "E2": 5, "F2": 4, "F3": 6, "J2": 2, "J3": 3, "K2": 29}.items():
                    cell = root.find(f".//{{*}}c[@r='{ref}']")
                    if cell is None:
                        cell = ET.SubElement(root.find(".//{*}row[@r='3']"), ns + "c", r=ref)
                    ET.SubElement(cell, ns + "v").text = str(answer)
                data = ET.tostring(root)
            dst.writestr(part, data)


class ExcelHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.directory = Path(workspace.name)
        service = LocalService()
        cls.client = service.__enter__()
        cls.addClassCleanup(service.__exit__, None, None, None)
        cls.seed = cls.directory/"seed.xlsx"
        cls.receipt = check.seed(cls.client, cls.seed)

    def test_missing_cache_omissions_match_cells_and_report_samples(self):
        package = check.inspect_package(self.seed)
        self.assertEqual(set(package["formulas"]), check.ANCHORS)
        self.assertFalse(package["numbers"].keys() & check.ANCHORS)
        summary = self.client.prepare_spreadsheet_file(self.seed, mode="values", local=True)
        entry, = summary["report_entries"]
        self.assertEqual((entry["category"], entry["severity"], entry["count"]), ("cell.missing_cache", "omitted", 5))
        self.assertEqual({(s["sheet"], s["cell"]) for s in entry["samples"]},
                         {("Sheet1", ref) for ref in check.ANCHORS})
        with self.client.open(self.directory/"values.dhwb", create=True) as book:
            book.import_staged(summary)
            self.assertEqual(set(check.managed_cells(book)), {"A1", "B1", "A2", "B2", "G2", "H2", "I2", "A3", "B3"})

    def test_transfer_keeps_live_formulas_separate_from_saved_values(self):
        source = self.directory/"synthetic.xlsx"
        synthetic_caches(self.seed, source)
        report = check.transfer(self.client, source, self.directory)
        self.assertEqual(report["discrepancies"], [])
        for mode in check.MODES:
            record = report["modes"][mode]
            self.assertEqual(record["import"], [])
            self.assertEqual(record["edited"]["D2"], 5 if mode == "values" else 7)
            self.assertEqual(record["edited"]["G2"], "2024-02-29")
            if mode == "values":
                self.assertEqual(record["export"], [])
            else:
                entry, = record["export"]
                self.assertEqual((entry["category"], entry["severity"], entry["count"]),
                                 ("formula.display_not_evaluated", "approximated", 5))
                self.assertEqual({s["cell"] for s in entry["samples"]}, check.ANCHORS)
                self.assertFalse(record["package"]["numbers"].keys() & check.ANCHORS)

    def test_fixture_leaves_inputs_and_date_visible(self):
        with ZipFile(self.seed) as archive:
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            drawing = ET.fromstring(archive.read("xl/drawings/drawing1.xml"))
        # Drawing anchors are zero-based. The table and spill occupy rows 1–3.
        self.assertGreaterEqual(int(drawing.findtext(".//{*}from/{*}row")), 3)
        for col in (7, 8):
            span = next(c for c in sheet.findall(".//{*}col")
                        if int(c.get("min")) <= col <= int(c.get("max")))
            self.assertGreaterEqual(float(span.get("width")), 12)

    def test_synthetic_producer_and_stale_recalculation_cannot_pass(self):
        package = check.inspect_package(self.seed)
        package["numbers"] = check.expected(4, "formulas")
        del package["formulas"]["D2"]
        package["features"]["H2 hyperlink"] = False
        issues = check.check_package("Excel formulas", package, "formulas", 7, excel=True)
        self.assertIn("producer", [issue["feature"] for issue in issues])
        self.assertEqual({i["location"] for i in issues if i["feature"] == "formula"}, {"Sheet1!D2"})
        self.assertEqual({i["location"] for i in issues if i["feature"] == "hyperlink"}, {"Sheet1!H2"})
        self.assertEqual({i["location"] for i in issues if i["feature"] == "dynamic array"},
                         {"Sheet1!J2", "Sheet1!J3"})

    def test_fallback_note_does_not_count_as_a_preserved_thread(self):
        fallback = self.directory/"fallback.xlsx"
        with ZipFile(self.seed) as src, ZipFile(fallback, "x") as dst:
            for part in src.namelist():
                if not part.startswith("xl/threadedComments/"):
                    dst.writestr(part, src.read(part))
        package = check.inspect_package(fallback)
        self.assertTrue(package["features"]["I2 comment"])
        issues = check.check_package("fallback", package, "formulas", 2, excel=False)
        self.assertEqual([(i["location"], i["feature"]) for i in issues],
                         [("Sheet1!I2", "threaded comment")])

    def test_same_author_threads_link_to_their_own_roots(self):
        path = self.directory/"threads.xlsx"
        with self.client.open(self.directory/"threads.dhwb", create=True) as book:
            book.add_comment(1, 1, "Check quantity.", author="Fixture")
            book.add_comment(1, 1, "Confirmed.", author="Responder", reply=True)
            book.add_comment(1, 2, "Another topic.", author="Fixture")
            book.export_spreadsheet_file(path)
        with ZipFile(path) as archive:
            notes = ET.fromstring(archive.read("xl/comments1.xml"))
            threads = ET.fromstring(archive.read("xl/threadedComments/threadedComment1.xml"))
        authors = [node.text for node in notes.find("{*}authors")]
        roots = {c.get("ref"): c.get("id") for c in threads if c.get("parentId") is None}
        self.assertEqual(set(roots), {"A1", "B1"})
        self.assertNotEqual(roots["A1"], roots["B1"])
        self.assertEqual([c.get("parentId") for c in threads if c.get("parentId")], [roots["A1"]])
        self.assertEqual({note.get("ref"): authors[int(note.get("authorId"))]
                          for note in notes.find("{*}commentList")},
                         {ref: "tc=" + root for ref, root in roots.items()})

    def test_info_and_external_reference_reports_match_managed_results(self):
        fixtures = Path(__file__).resolve().parent/"fixtures"
        for mode in check.MODES:
            with self.subTest(mode=mode):
                info = self.client.prepare_spreadsheet_file(fixtures/"unsupported.xlsx", mode=mode, local=True)
                entry, = info["report_entries"]
                self.assertEqual(entry["samples"], [{"sheet": "Data", "cell": "B1"}])
                with self.client.open(self.directory/f"info-{mode}.dhwb", create=True) as book:
                    book.import_staged(info)
                    cell = book.read("Data", 1, 2, 1, 2)["cells"]
                    if mode == "values":
                        self.assertEqual((entry["category"], entry["severity"], cell),
                                         ("cell.missing_cache", "omitted", []))
                    else:
                        self.assertEqual((entry["category"], entry["severity"], entry["detail"]),
                                         ("formula.unsupported_function", "unevaluable", "INFO"))
                        self.assertEqual(cell[0]["source"], '=INFO("osversion")')
                        self.assertEqual(cell[0]["calculation"], "error")

                path = fixtures/"corpus"/"external-3d-references.xlsx"
                review = self.client.prepare_spreadsheet_file(path, mode=mode, local=True)
                entries = {e["category"]: e for e in review["report_entries"]}
                self.assertEqual(entries["workbook.feature"]["detail"], "external_references")
                self.assertEqual(entries["workbook.feature"]["severity"], "omitted")
                if mode != "values":
                    ext = entries["formula.external_reference"]
                    self.assertEqual(ext["samples"], [{"sheet": "First", "cell": "A4"}])
                    self.assertEqual(ext["severity"], "converted" if mode == "mixed" else "unevaluable")
                with self.client.open(self.directory/f"ext-{mode}.dhwb", create=True) as book:
                    book.import_staged(review)
                    book.set(1, 1, "7", sheet="First")
                    internal, external = book.read("First", 3, 1, 4, 1)["cells"]
                    self.assertEqual(internal["value"], 3 if mode == "values" else 9)
                    if mode == "formulas":
                        self.assertEqual(external["source"], "=[1]Budget!$A$1")
                        self.assertEqual(external["calculation"], "error")
                    else:
                        self.assertEqual((external["kind"], external["value"]), ("number", 100))
