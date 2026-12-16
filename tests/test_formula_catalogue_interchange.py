# SPDX-License-Identifier: GPL-3.0-only
"""Check the 8c examples against literal expected results through managed transfers."""
import base64
from contextlib import closing

from test_export_unevaluable import CORPUS, ServiceCase


class CatalogueTransfers(ServiceCase):
    def check_results(self, book, sheet, col, expected, *, formulas=True):
        status = book.wait_for_calculation(timeout=5, expected_state=book.state)
        self.assertTrue(status["completed"], status)
        response = book.read(sheet, 1, col, len(expected), col)
        self.assertEqual(response["state"], book.state)
        cells = response["cells"]
        self.assertEqual([cell["row"] for cell in cells], list(range(1, len(expected) + 1)))
        for cell, value in zip(cells, expected):
            self.assertEqual(cell["calculation"], "current", cell)
            self.assertEqual(cell["kind"] == "formula", formulas, cell)
            self.assertEqual(cell["value"], value, cell)
            if isinstance(value, bool):
                self.assertIs(cell["value"], value, cell)
            if sheet == "Math" and cell["row"] in (7, 8):
                self.assertEqual(cell.get("value_kind", cell["kind"]), "date")

    def exercise(self, filename, sheet, col, edits, before, after):
        path = CORPUS / filename
        payload = [dict(row=r, col=c, source=str(new)) for r, c, old, new in edits]
        original = [dict(row=r, col=c, source=str(old)) for r, c, old, new in edits]
        for mode in ("values", "mixed", "formulas"):
            with self.subTest(sheet=sheet, mode=mode):
                summary = self.client.prepare_spreadsheet_file(path, mode=mode, local=True)
                entries = summary["report_entries"]
                if sheet == "Math" and mode == "values":
                    self.assertEqual([(e["category"], e["severity"], e["count"]) for e in entries],
                                     [("cell.serial_date_converted", "converted", 2)])
                    self.assertEqual([s["cell"] for s in entries[0]["samples"]], ["B7", "B8"])
                else:
                    self.assertEqual(entries, [])
                with closing(self.client.open(self.temp / (mode + ".dhwb"), create=True)) as book:
                    book.import_staged(summary)
                    self.check_results(book, sheet, col, before, formulas=mode != "values")
                    book.apply("edit", sheet=sheet, cells=payload)
                    if mode == "values":
                        self.check_results(book, sheet, col, before, formulas=False)
                        continue
                    self.check_results(book, sheet, col, after)
                    book.apply("undo")
                    self.check_results(book, sheet, col, before)
                    book.apply("redo")
                    self.check_results(book, sheet, col, after)
                    if mode == "formulas":
                        self.check_transfers(book, sheet, col, before, after, original)

    def check_transfers(self, book, sheet, col, before, after, original):
        for fmt in ("xlsx", "ods"):
            for streamed in (False, True):
                with self.subTest(format=fmt, streamed=streamed):
                    out = self.temp / f"result-{streamed}.{fmt}"
                    if streamed:
                        book.export_spreadsheet_file(out)
                    else:
                        result = book.export_spreadsheet(fmt, scope="workbook", mode="formulas")
                        out.write_bytes(base64.b64decode(result["file_base64"]))
                    with closing(self.imported(out, out.name + ".dhwb")) as restored:
                        self.check_results(restored, sheet, col, after)
                        # Change inputs a second time so cached results cannot satisfy a round trip.
                        restored.apply("edit", sheet=sheet, cells=original)
                        self.check_results(restored, sheet, col, before)

    def test_lookup_criteria_and_dynamic_references(self):
        self.exercise("lookup-criteria.xlsx", "Lookup", 7,
                      [(2, 2, 4, 8), (3, 2, 6, 12), (2, 5, 22, 42), (4, 2, "", 1)],
                      [4, 22, 280, 1, 4, 6, 6, 2, 20, 4, 4],
                      [8, 42, 540, 0, 7, 12, 12, 2, 20, 8, 8])

    def test_math_text_and_leap_year_dates(self):
        self.exercise("math-dates.xlsx", "Math", 2,
                      [(1, 1, -7.25, -3.5), (3, 1, 16, 25), (4, 1, 2024, 2023)],
                      ["16.00", 16, -8, 0.75, 256, 4, "2024-02-29", "2024-02-29", 59, 4, 4],
                      ["25.00", 25, -4, 0.5, 625, 5, "2023-02-28", "2023-02-28", 58, 2, 2])

    def test_information_functions(self):
        self.exercise("information.xlsx", "Info", 2, [(1, 1, 4, 5), (2, 1, "word", 6), (5, 1, "", 9)],
                      [True, False, True, True, True, True, True, True, True, False, True, True, False],
                      [False, False, True, False, True, True, True, True, True, True, True, False, False])

    def test_rounding_functions(self):
        self.exercise("rounding.xlsx", "Rounding", 2, [(1, 1, 5.5, 7.5), (2, 1, -5.5, -7.5)],
                      [6, -6, -5, 5, 6, -6, 7, 6, 4, -4, -6, -4, -6, -4],
                      [8, -8, -7, 7, 8, -8, 9, 8, 6, -6, -8, -6, -8, -6])


class IndependentReader(ServiceCase):
    def test_ods_temporal_caches_survive_managed_transfer(self):
        from formula_scorecard import census, score

        out = self.temp / "temporal.ods"
        with closing(self.client.open(self.temp / "temporal.dhwb", create=True)) as book:
            book.apply("edit", sheet="Sheet1", cells=[
                dict(row=1, col=1, source="=DATE(2024,2,29)"),
                dict(row=2, col=1, source="=TIME(1,2,3)"),
                dict(row=3, col=1, source="=A1+A2"),
            ])
            self.assertTrue(book.wait_for_calculation(timeout=5)["completed"])
            export = book.export_spreadsheet("ods", scope="workbook", mode="formulas")
            out.write_bytes(base64.b64decode(export["file_base64"]))
        positions = census(out)
        self.assertEqual([p.cache for p in positions], [
            ("date", "2024-02-29"), ("time", "01:02:03"), ("datetime", "2024-02-29T01:02:03")])
        with closing(self.imported(out, "restored.dhwb")) as restored:
            self.assertEqual(score(restored, positions)["caches"], {"matched": 3})
            restored.set(2, 1, "=TIME(2,2,3)")
            self.assertEqual(score(restored, positions)["caches"], {"matched": 1, "different": 2})

    def test_xlsx_writers_retain_function_spellings(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("Optional openpyxl reader unavailable")

        def formulas(path):
            with closing(openpyxl.load_workbook(path)) as book:
                return {cell.coordinate: cell.value for row in book.active for cell in row if cell.data_type == "f"}

        for name in ("lookup-criteria", "math-dates", "information", "rounding"):
            path = CORPUS / (name + ".xlsx")
            expected = formulas(path)
            if name == "rounding":
                # Accept the former prefix on input and export the interoperable spelling.
                self.assertEqual(expected["B14"], "=_xlfn.ISO.CEILING(A2,2)")
                expected["B14"] = "=ISO.CEILING(A2,2)"
            self.assertGreaterEqual(len(expected), 11)
            with closing(self.imported(path, name + ".dhwb")) as book:
                for streamed in (False, True):
                    with self.subTest(name=name, streamed=streamed):
                        out = self.temp / f"{name}-{streamed}.xlsx"
                        if streamed:
                            book.export_spreadsheet_file(out)
                        else:
                            result = book.export_spreadsheet("xlsx", scope="workbook", mode="formulas")
                            out.write_bytes(base64.b64decode(result["file_base64"]))
                        self.assertEqual(formulas(out), expected)
