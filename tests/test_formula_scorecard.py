# SPDX-License-Identifier: GPL-3.0-only
"""Source position accounting and actual results, independent of importer report status."""
import unittest
from xml.etree import ElementTree as ET

import formula_scorecard as card
from datahorizon.ods import O, T


class SourceTests(unittest.TestCase):
    def test_shared_followers_count_and_array_children_do_not(self):
        fixtures = card.ROOT / "tests/fixtures/corpus"
        self.assertEqual([(p.row, p.col, p.cache[1]) for p in card.census(fixtures / "shared-formulas.xlsx")],
                         [(1, 3, 11), (2, 3, 22), (3, 3, 33)])
        self.assertEqual([(p.row, p.col, p.data_table) for p in card.census(fixtures / "array-data-table.xlsx")],
                         [(1, 3, False), (6, 2, False), (8, 2, True)])
        self.assertEqual([(p.row, p.col) for p in card.census(fixtures / "dynamic-arrays.xlsx")],
                         [(1, 2), (1, 3), (2, 3)])

    def test_ods_repeat_and_covered_coordinates_are_bounded(self):
        xml = f"""<o:document-content xmlns:o="{O}" xmlns:t="{T}"><o:body><o:spreadsheet>
          <t:table t:name="Sheet"><t:table-header-rows>
          <t:table-row t:number-rows-repeated="2"><t:table-cell/></t:table-row>
          </t:table-header-rows><t:table-row t:number-rows-repeated="2">
          <t:covered-table-cell t:number-columns-repeated="4"/>
          <t:table-cell t:formula="of:=TRUE()" o:value-type="boolean" o:boolean-value="true"
           t:number-columns-repeated="2"/></t:table-row></t:table>
          </o:spreadsheet></o:body></o:document-content>"""
        results = list(card.ods_positions(ET.fromstring(xml)))
        self.assertEqual([(p.row, p.col) for p in results], [(3, 5), (3, 6), (4, 5), (4, 6)])
        self.assertTrue(all(p.cache == ("boolean", True) for p in results))
        with self.assertRaisesRegex(ValueError, "budget"):
            list(card.ods_positions(ET.fromstring(xml.replace('columns-repeated="2"', 'columns-repeated="6000"'))))

    def test_dates_follow_the_source_epoch_without_creating_a_fictitious_leap_day(self):
        cell = dict(kind="formula", calculation="current", value="1900-03-01", value_kind="date")
        self.assertEqual(card.compare(("number", 61), cell, "1900"), ("current", "matched"))
        self.assertEqual(card.compare(("number", 60), cell, "1900"), ("current", "different"))
        self.assertEqual(card.compare(("text", "1900-03-01"), cell, "1900"), ("current", "different"))
        self.assertEqual(card.compare(("number", 0), dict(cell, value="1904-01-01"), "1904"),
                         ("current", "matched"))

    def test_datetime_cache_includes_time_of_day(self):
        cell = dict(kind="formula", calculation="current", value="1904-01-02T06:00:00", value_kind="datetime")
        self.assertEqual(card.compare(("number", 1.25), cell, "1904"), ("current", "matched"))
        self.assertEqual(card.compare(("date_iso", "1904-01-02"), cell, "1904"), ("current", "different"))
        self.assertEqual(card.compare(("number", 1.25), cell, None), ("current", "unsupported"))

    def test_ods_temporal_caches_are_typed_and_never_assume_an_excel_epoch(self):
        for kind, raw, expected in (
            ("date", "2024-02-29", ("date", "2024-02-29")),
            ("date", "2024-02-29T00:00:00.0", ("datetime", "2024-02-29T00:00:00")),
            ("time", "P0DT75M0.125S", ("time", "01:15:00.125000")),
            ("time", "PT0S", ("time", "00:00:00")),
            ("time", "PT86399.999999S", ("time", "23:59:59.999999")),
        ):
            with self.subTest(raw=raw):
                cache = card.ods_temporal(kind, raw)
                self.assertEqual(cache, expected)
                cell = dict(kind="formula", calculation="current", value_kind=expected[0], value=expected[1])
                self.assertEqual(card.compare(cache, cell), ("current", "matched"))
                self.assertEqual(card.compare(cache, dict(cell, value_kind="text")), ("current", "different"))
                self.assertEqual(card.compare(cache, dict(cell, value=0)), ("current", "different"))
                self.assertEqual(card.compare(("text", expected[1]), cell), ("current", "different"))
                self.assertEqual(card.compare(("number", 0), cell), ("current", "unsupported"))
        for raw in ("PT", "-PT1H", "P1DT0S", "PT24H", "PT1440M", "PT0.1234567S"):
            self.assertEqual(card.ods_temporal("time", raw), ("unsupported", None))
        for raw in ("1900-02-29", "2024-02-29T01:00:00Z", "2024-02-29T12:00:00+03:00"):
            self.assertEqual(card.ods_temporal("date", raw), ("unsupported", None))
        self.assertEqual(card.ods_temporal("time", None), ("absent", None))

    def test_comparisons_distinguish_types_errors_conversions_and_missing_results(self):
        cell = dict(kind="formula", calculation="current", row=1, col=1, display="1", value=1.0)
        self.assertEqual(card.compare(("number", 0), dict(cell, value=None)), ("current", "different"))
        self.assertEqual(card.compare(("boolean", True), cell), ("current", "different"))
        self.assertEqual(card.compare(("text", "1"), cell), ("current", "different"))
        self.assertEqual(card.compare(("number", 1 + 1e-13), cell), ("current", "matched"))
        self.assertEqual(card.compare(("number", 1 + 1e-8), cell), ("current", "different"))
        self.assertEqual(card.compare(card.cache("n", ""), cell), ("current", "absent"))
        self.assertEqual(card.compare(card.cache("d", "2025-02-01"), cell), ("current", "unsupported"))
        self.assertEqual(card.compare(("number", 1), None), ("missing", "uncomputed"))
        self.assertEqual(card.compare(("number", 1), dict(cell, kind="number")), ("converted", "uncomputed"))
        error = dict(cell, value=None, calculation="error", display="#DIV/0!")
        self.assertEqual(card.compare(("error", "#DIV/0!"), error), ("matched_error", "matched"))
        self.assertEqual(card.compare(("error", "#VALUE!"), error), ("error", "different"))
        with self.assertRaisesRegex(AssertionError, "Unsettled"):
            card.compare(("number", 1), dict(cell, calculation="pending"))


class FormulaScorecardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = card.build()

    def test_checked_in_results_are_current(self):
        self.assertEqual(card.render(self.result), card.DEFAULT_OUT.read_text(encoding="utf-8"),
                         "Regenerate with python3 tests/formula_scorecard.py")

    def test_no_unexplained_calculation_loss_or_cache_difference(self):
        self.assertEqual(self.result["data_tables"], 1)
        for mode in card.MODES:
            issues = [(name, item["sheet"], item["cell"], item["outcome"], item["cache"])
                      for name, record in sorted(self.result["files"].items()) for item in record[mode]["issues"]]
            external = ("error", "different") if mode == "formulas" else ("converted", "uncomputed")
            self.assertEqual(issues, [
                ("tests/fixtures/corpus/calc-information.ods", "Info", "B13", "current", "different"),
                ("tests/fixtures/corpus/calc-information.xlsx", "Info", "B13", "current", "different"),
                ("tests/fixtures/corpus/external-3d-references.xlsx", "First", "A4", *external),
                ("tests/fixtures/unsupported.xlsx", "Data", "B1", "error", "absent"),
            ])
            summary = self.result["summary"][mode]
            self.assertEqual(summary["formulas"], summary["evaluated"] + 2)
            self.assertEqual(summary["outcomes"]["matched_error"], 4)
            self.assertEqual(summary["comparable"], summary["caches"]["matched"] + 3)
            self.assertEqual(sum(summary["caches"].values()), summary["formulas"])
            self.assertEqual(summary["functions"]["INFO"], 1)

    def test_calc_results_include_both_typed_error_caches(self):
        for mode in card.MODES:
            calc = self.result["vendors"]["LibreOffice Calc"][mode]
            self.assertEqual(calc["evaluated"], calc["formulas"])
            self.assertEqual(calc["caches"], {"matched": 122, "different": 2})
            for suffix in ("ods", "xlsx"):
                record = self.result["files"]["tests/fixtures/corpus/calc-information." + suffix][mode]
                self.assertEqual(record["outcomes"], {"current": 14, "matched_error": 1})
                self.assertEqual(record["issues"], [dict(sheet="Info", cell="B13", outcome="current",
                                                         cache="different", displayed="FALSE", expected="#NAME?")])

    def test_catalogue_examples_are_present_and_match_all_caches(self):
        groups = {
            "lookup-criteria": "VLOOKUP HLOOKUP SUMPRODUCT COUNTBLANK AVERAGEIF AVERAGEIFS MAXIFS MINIFS CHOOSE OFFSET INDIRECT",
            "math-dates": "TEXT VALUE INT MOD POWER SQRT EDATE EOMONTH DATEDIF WEEKDAY NETWORKDAYS",
            "information": "ISBLANK ISERR ISERROR ISEVEN ISFORMULA ISLOGICAL ISNA ISNONTEXT ISNUMBER ISODD ISREF ISTEXT ISOMITTED",
            "rounding": "ROUND ROUNDUP ROUNDDOWN TRUNC MROUND EVEN ODD CEILING FLOOR CEILING.MATH FLOOR.MATH CEILING.PRECISE FLOOR.PRECISE ISO.CEILING",
        }
        for stem, candidates in groups.items():
            for mode in card.MODES:
                with self.subTest(stem=stem, mode=mode):
                    scored = self.result["files"][f"tests/fixtures/corpus/{stem}.xlsx"][mode]
                    names = candidates.split()
                    self.assertEqual(set(names) - scored["functions"].keys(), set())
                    self.assertEqual(scored["outcomes"], {"current": len(names)})
                    self.assertEqual(scored["caches"], {"matched": len(names)})

    def test_xlsxwriter_lexical_calls_are_not_counted_as_builtin_functions(self):
        for mode in card.MODES:
            scored = self.result["files"]["tests/fixtures/lexical.xlsx"][mode]
            self.assertEqual(scored["outcomes"], {"current": 12})
            self.assertEqual(scored["caches"], {"matched": 12})
            self.assertEqual(scored["functions"], {"LET": 7, "LAMBDA": 4, "TRIPLE": 1,
                                                   "XLOOKUP": 1, "SWITCH": 1, "REDUCE": 1})

    def test_missing_vendor_evidence_is_not_a_perfect_score(self):
        for producer, _ in card.REQUIRED_PRODUCERS:
            for mode in card.MODES:
                vendor = self.result["vendors"][producer][mode]
                if vendor["formulas"] == 0:
                    self.assertIsNone(vendor["evaluation_rate"])
                if vendor["comparable"] == 0:
                    self.assertIsNone(vendor["agreement_rate"])
