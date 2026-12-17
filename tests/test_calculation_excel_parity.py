# SPDX-License-Identifier: GPL-3.0-only
"""Unit and fixture tests for the Stage 5 Excel cached-value parity harness."""

from pathlib import Path
import tempfile
import unittest
import zipfile

from calculation_excel_parity import (
    compare_workbook,
    excel_status,
    read_formula_cells,
    default_fixture_paths,
    extract_xlsx_cached_formulas,
    run_parity_suite,
)
from datahorizon.client import LocalService

ROOT = Path(__file__).resolve().parents[1]


def _write_minimal_xlsx(path: Path, sheet_xml: str, *, date1904: bool = False) -> None:
    wb_pr = '<workbookPr date1904="1"/>' if date1904 else ""
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"{wb_pr}"
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("xl/workbook.xml", workbook_xml)
        archive.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)


class ExcelCachedValueParityHarnessTests(unittest.TestCase):
    def test_harness_detects_matches_mismatches_errors_booleans_dates_and_volatiles(self):
        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<sheetData>"
            '<row r="1">'
            '<c r="A1"><v>10</v></c>'
            '<c r="B1"><f>A1*2.5</f><v>25</v></c>'
            '<c r="C1" t="b"><f>A1&gt;5</f><v>1</v></c>'
            '<c r="D1" t="str"><f>UPPER("ok")</f><v>OK</v></c>'
            '<c r="E1" t="e"><f>1/0</f><v>#DIV/0!</v></c>'
            '<c r="F1"><f>DATE(2025,6,15)</f><v>45823</v></c>'
            '<c r="G1"><f>TODAY()</f><v>45823</v></c>'
            '<c r="H1"><f>A1+1</f><v>999</v></c>'
            '<c r="I1"><f>A1+2</f></c>'
            '<c r="J1" t="d"><f>DATE(2025,6,15)</f><v>2025-06-15</v></c>'
            '<c r="K1"><f>G1+1</f><v>45824</v></c>'
            "</row>"
            '<row r="500">'
            '<c r="Z500"><f>A1+5</f><v>15</v></c>'
            "</row>"
            "</sheetData></worksheet>"
        )
        with tempfile.TemporaryDirectory(prefix="dh-parity-unit-") as tmp:
            xlsx_path = Path(tmp) / "synthetic.xlsx"
            _write_minimal_xlsx(xlsx_path, sheet_xml)
            extracted = extract_xlsx_cached_formulas(xlsx_path)
            self.assertEqual(len(extracted["formulas"]), 11)

            with LocalService() as client:
                report = compare_workbook(client, xlsx_path)

            counts = report["counts"]
            self.assertEqual(counts["total_formulas"], 11)
            self.assertEqual(counts["matched"], 7, report)
            self.assertEqual(counts["mismatched"], 1, report)
            self.assertEqual(counts["volatile_skipped"], 2, report)
            self.assertEqual(counts["missing_cache"], 1, report)
            self.assertEqual(report["mismatches"][0]["cell"], "H1")
            self.assertEqual(report["mismatches"][0]["cached_value"], 999)
            self.assertEqual(report["mismatches"][0]["actual_value"], 11)

    def test_sheet_reads_are_bounded_and_reject_state_changes(self):
        class Book:
            state = "original"

            def __init__(self):
                self.requests = []
                self.changed = False

            def read(self, sheet, r1, c1, r2, c2, calculation):
                self.requests.append((r1, c1, r2, c2))
                return {"state": "stale" if self.changed else self.state,
                        "cells": [dict(row=r1, col=c1, calculation="current")]}

        book = Book()
        positions = [(1, 1), (1, 80), (80, 1), (80, 80), (1048576, 16384)]
        self.assertEqual(set(read_formula_cells(book, "Test", positions)), set(positions))
        self.assertTrue(all((bottom - top + 1) * (right - left + 1) <= 4096
                            for top, left, bottom, right in book.requests))
        book.changed = True
        with self.assertRaisesRegex(RuntimeError, "changed"):
            read_formula_cells(book, "Test", [(1, 1)])

    def test_vendor_verification_requires_actual_complete_matches(self):
        def report(total, matches, failures=0):
            return dict(counts=dict(total_formulas=total, matched=matches, mismatched=failures))

        self.assertEqual(excel_status([]), "open_pending_owner_excel_corpus")
        self.assertEqual(excel_status([report(0, 0)]), "incomplete")
        self.assertEqual(excel_status([report(2, 1)]), "incomplete")
        self.assertEqual(excel_status([report(1, 1), report(1, 0, 1)]), "mismatches_found")
        self.assertEqual(excel_status([report(2, 2)]), "verified")

    def test_committed_fixtures_have_only_the_calc_isomitted_difference(self):
        paths = default_fixture_paths()
        self.assertGreater(len(paths), 5)
        result = run_parity_suite(paths, provenance_path=ROOT / "tests" / "fixtures" / "corpus" / "provenance.json")
        differences = [(Path(r["file"]).name, r["producer"], m["sheet"], m["cell"],
                        m["source"].upper(), m["cached_kind"], m["cached_value"], m["actual_display"])
                       for r in result["workbooks"] for m in r["mismatches"]]
        self.assertEqual(differences, [("calc-information.xlsx", "LibreOffice Calc", "Info", "B13",
                                        "=ISOMITTED(A5)", "error", "#NAME?", "FALSE")])
        self.assertEqual(result["totals"]["mismatched"], len(differences))
        self.assertGreater(result["totals"]["matched"], 0, result)
        by_name = {Path(r["file"]).name: r["counts"] for r in result["workbooks"]}
        for name, matches in (("defined-names.xlsx", 2), ("excel-table.xlsx", 1),
                              ("array-data-table.xlsx", 2), ("dynamic-arrays.xlsx", 3)):
            self.assertEqual(by_name[name]["matched"], matches, name)
        self.assertEqual(by_name["array-data-table.xlsx"]["unevaluable_skipped"], 1)
        # No real Excel-saved workbook is checked into the repository yet.
        self.assertFalse(result["excel_saved_corpus_present"])
        self.assertEqual(result["excel_saved_criterion_status"], "open_pending_owner_excel_corpus")


if __name__ == "__main__":
    unittest.main()
