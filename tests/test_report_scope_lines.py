# SPDX-License-Identifier: GPL-3.0-only
"""Every preview, review summary and export result names its fixed scope lines, which its report starts with and
one line per report entry follows, for XLSX and ODS alike; clients read them instead of slicing the report."""
import base64
from pathlib import Path
import unittest

from datahorizon.cli import report_text
from datahorizon.client import report_scope_lines
from datahorizon.interchange import xlsx_preview
from datahorizon.ods import ods_preview
from datahorizon.service import openapi
from test_export_unevaluable import ServiceCase

FIXTURES = Path(__file__).resolve().parent/"fixtures"


class ScopeLinesTests(ServiceCase):
    def assert_shape(self, result):
        scope = result["scope_lines"]
        self.assertTrue(scope)
        self.assertEqual(result["report"][:len(scope)], scope)
        self.assertEqual(len(result["report"])-len(scope), len(result["report_entries"]))
        self.assertEqual(report_scope_lines(result), scope)

    def test_export_scope_describes_the_chosen_mode_without_import_instructions(self):
        with self.client.open(self.temp/"scope.dhwb", create=True) as book:
            book.set(1, 1, "=1+2")
            for fmt in ("xlsx", "ods"):
                for mode in ("values", "formulas", "stream"):
                    with self.subTest(fmt=fmt, mode=mode):
                        if mode == "stream":
                            result = book.export_spreadsheet_file(self.temp/("file."+fmt))
                        else:
                            result = book.export_spreadsheet(fmt, scope="workbook", mode=mode)
                        self.assert_shape(result)
                        lines = " ".join(result["scope_lines"])
                        self.assertNotIn("Whole-workbook import", lines)
                        self.assertNotIn("dimensions, view state", lines)
                        self.assertIn("Code, queries", lines)
                        self.assertEqual("Cell formulas become calculated values" in lines, mode == "values")
                        if mode == "values":
                            self.assertNotIn("caches", lines)
                            self.assertNotIn("recalculation is requested", lines)
                values = book.export_spreadsheet(fmt, mode="values", sheet="Sheet1", r1=1, c1=1, r2=1, c2=1)
                self.assertIn("Cell formulas become calculated values", " ".join(values["scope_lines"]))

    def test_openapi_reports_match_the_documented_line_counts_and_ods_fallback(self):
        schemas = openapi()["components"]["schemas"]
        for name in ("ExportJobResult", "StagedImportSummary", "SpreadsheetImportPreview", "SpreadsheetExportResult"):
            with self.subTest(name=name):
                self.assert_shape(schemas[name]["example"])
        description = schemas["OdsExportJobRequest"]["description"]
        self.assertIn("formula.unsupported_syntax", description)
        self.assertNotIn("fails the job with UNSUPPORTED_FORMULA", description)

    def test_inline_previews_in_both_scopes(self):
        for name, preview in (("unsupported.xlsx", xlsx_preview), ("fidelity.ods", ods_preview)):
            for scope in ("selection", "workbook"):
                with self.subTest(file=name, scope=scope):
                    self.assert_shape(preview({"file_base64": base64.b64encode((FIXTURES/name).read_bytes()).decode(), "scope": scope}))

    def test_staged_summaries_and_exports(self):
        for name in ("unsupported.xlsx", "fidelity.ods"):
            with self.subTest(file=name):
                summary = self.client.prepare_spreadsheet_file(FIXTURES/name, mode="formulas", local=True)
                self.assert_shape(summary)
                book = self.client.open(self.temp/(name+".dhwb"), create=True)
                try:
                    book.import_staged(summary)
                    for fmt in ("xlsx", "ods"):
                        self.assert_shape(book.export_spreadsheet(fmt, scope="workbook", mode="formulas"))
                        self.assert_shape(book.export_spreadsheet_file(self.temp/(name+"."+fmt)))
                finally:
                    book.close()

    def test_the_inline_and_staged_ods_reports_have_the_same_order(self):
        data = (FIXTURES/"fidelity.ods").read_bytes()
        inline = ods_preview({"file_base64": base64.b64encode(data).decode(), "scope": "workbook", "mode": "formulas"})
        staged = self.client.prepare_spreadsheet_file(FIXTURES/"fidelity.ods", mode="formulas", local=True)
        self.assertEqual(inline["scope_lines"], staged["scope_lines"])
        self.assertTrue(inline["scope_lines"][-1].startswith("Supported dates/datetimes"))
        self.client.discard_job(staged["stage_id"])


class ClientFallbackTests(unittest.TestCase):
    def test_clients_read_scope_lines_and_fall_back_to_slicing_only_without_them(self):
        entry = {"category": "c", "severity": "omitted", "detail": "d", "count": 1, "samples": []}
        named = {"report": ["entry line", "scope"], "scope_lines": ["scope"], "report_entries": [entry], "totals": {}}
        self.assertEqual(report_scope_lines(named), ["scope"])
        self.assertIn("  scope", report_text(named).splitlines())
        self.assertNotIn("  entry line", report_text(named).splitlines())
        older = {"report": ["scope", "entry line"], "report_entries": [entry]}
        self.assertEqual(report_scope_lines(older), ["scope"])

    def test_the_cli_names_every_chart_left_out(self):
        samples = [{"sheet": "Data", "cell": "By table"}, {"sheet": "Data", "cell": "Other table"}]
        skipped = {"category": "chart.skipped", "severity": "omitted", "detail": "table_source", "count": 2, "samples": samples}
        other = {"category": "cell.format", "severity": "converted", "detail": "d", "count": 2, "samples": [{"sheet": "Data", "cell": "A1"}, {"sheet": "Data", "cell": "A2"}]}
        text = report_text({"report": [], "scope_lines": [], "report_entries": [skipped, other], "totals": {}})
        self.assertIn("chart.skipped: table_source; Data!By table, Data!Other table", text)
        self.assertIn("cell.format: d; first at Data!A1", text)
        self.assertNotIn("Data!A2", text)
        more = report_text({"report": [], "scope_lines": [], "report_entries": [{**skipped, "count": 5}], "totals": {}})
        self.assertIn("Data!By table, Data!Other table and 3 more", more)

    def test_a_saturated_count_reads_as_a_lower_bound_in_the_cli(self):
        entry = {"category": "sheet.feature", "severity": "omitted", "detail": "data_validation", "count": 9, "samples": [], "at_least": True}
        self.assertIn(">=9", report_text({"report": [], "scope_lines": [], "report_entries": [entry], "totals": {}}))


if __name__ == "__main__":
    unittest.main()
