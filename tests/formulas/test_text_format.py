# SPDX-License-Identifier: GPL-3.0-only
"""Formula unit tests for TEXT, DOLLAR, and FIXED (fn_text_format)."""

import unittest

from datahorizon.formulas.registry import load_module
from datahorizon.temporal import Temporal

from formulas.helpers import assert_formula_error, eval_formula, verify_module_catalog

load_module("fn_text_format")


class TextFormatCatalogTests(unittest.TestCase):
    def test_module_catalog(self):
        verify_module_catalog(self, "fn_text_format")


class TextFunctionTests(unittest.TestCase):
    def test_text_numeric_percentage_scientific_fraction(self):
        cases = [
            ('=TEXT(1234.567, "$#,##0.00")', "$1,234.57"),
            ('=TEXT(-1234.567, "$#,##0.00")', "-$1,234.57"),
            ('=TEXT(-1234.567, "$#,##0.00;($#,##0.00)")', "($1,234.57)"),
            ('=TEXT(0, "$#,##0.00;($#,##0.00);""-""")', "-"),
            ('=TEXT(0.285, "0.0%")', "28.5%"),
            ('=TEXT(12345, "0.00E+00")', "1.23E+04"),
            ('=TEXT(12345, "##0.0E+0")', "12.3E+3"),
            ('=TEXT(1.5, "# ?/?")', "1 1/2"),
            ('=TEXT(1.5, "# ?/8")', "1 4/8"),
            ('=TEXT(1234567, "#,##0,")', "1,235"),
            ('=TEXT(1234567, "0.00,,"" M""")', "1.23 M"),
            ('=TEXT(2134, "00000")', "02134"),
            ('=TEXT(8005551234, "(000) 000-0000")', "(800) 555-1234"),
            ('=TEXT(1234.5, "[$€-407]#,##0.00")', "€1,234.50"),
            ('=TEXT(150, "[>100]""High"";""Low""")', "High"),
            ('=TEXT(50, "[>100]""High"";""Low""")', "Low"),
            ('=TEXT(123, "[Red]0.00")', "123.00"),
            ('=TEXT(123, "")', ""),
            ("=TEXT(123, 0)", "123"),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)

    def test_text_date_time_and_elapsed(self):
        cases = [
            ('=TEXT(DATE(2025,1,15), "yyyy-mm-dd")', "2025-01-15"),
            ('=TEXT(DATE(2025,1,15), "dddd, mmmm d, yyyy")', "Wednesday, January 15, 2025"),
            ('=TEXT(DATE(2025,1,15), "d-mmm-yy")', "15-Jan-25"),
            ('=TEXT(TIME(14,5,9), "h:mm AM/PM")', "2:05 PM"),
            ('=TEXT(TIME(14,5,9), "hh:mm:ss")', "14:05:09"),
            ('=TEXT(TIME(0,5,0), "h:mm AM/PM")', "12:05 AM"),
            ('=TEXT(1.5, "[h]:mm:ss")', "36:00:00"),
            ('=TEXT(1.5, "[m]:ss")', "2160:00"),
            ('=TEXT(45672.5, "yyyy-mm-dd hh:mm")', "2025-01-15 12:00"),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)

        # Cell-stored Temporal datetime
        cells = {"A1": Temporal("2025-03-07T14:05:09.25", "datetime")}
        self.assertEqual(eval_formula('=TEXT(A1, "yyyy-mm-dd hh:mm:ss.00")', cells), "2025-03-07 14:05:09.25")
        self.assertEqual(eval_formula('=TEXT(A1, "mm:ss")', cells), "05:09")
        self.assertEqual(eval_formula('=TEXT(A1, "mm")', cells), "03")

    def test_text_coercion_strings_booleans_blanks(self):
        self.assertEqual(eval_formula('=TEXT("123.45", "0.0")'), "123.5")
        self.assertEqual(eval_formula('=TEXT("hello", "0.00")'), "hello")
        self.assertEqual(eval_formula('=TEXT("hello", "0;0;0;""Hi ""@")'), "Hi hello")
        self.assertEqual(eval_formula('=TEXT("00123", "@")'), "00123")
        self.assertEqual(eval_formula('=TEXT(TRUE, "0.00")'), "TRUE")
        self.assertEqual(eval_formula('=TEXT(FALSE, "0.00")'), "FALSE")
        self.assertEqual(eval_formula('=TEXT(A1, "0.00")'), "0.00")
        self.assertEqual(eval_formula('=TEXT(A1, "General")'), "")
        self.assertEqual(eval_formula('=TEXT(A1, "@")'), "")
        self.assertEqual(eval_formula('=TEXT("", "0.00")'), "")

    def test_text_errors_and_bounds(self):
        assert_formula_error(self, '=TEXT(123, "invalid")', "#VALUE!")
        assert_formula_error(self, '=TEXT(123, "0;0;0;0;0")', "#VALUE!")
        assert_formula_error(self, '=TEXT(123, "[BadColor]0")', "#VALUE!")
        assert_formula_error(self, '=TEXT(-1, "yyyy-mm-dd")', "#VALUE!")
        assert_formula_error(self, '=TEXT(-0.5, "[h]:mm")', "#VALUE!")
        assert_formula_error(self, '=TEXT(60, "yyyy-mm-dd")', "#NUM!")
        assert_formula_error(self, '=TEXT(1/0, "0.00")', "#DIV/0!")
        assert_formula_error(self, '=TEXT(123, #N/A)', "#N/A")
        assert_formula_error(self, '=TEXT(A1:A2, "0.00")', "#VALUE!")
        # Exceeding 32,767 character output bound raises #LIMIT!
        cells = {"A1": "x" * 20000}
        assert_formula_error(self, '=TEXT(A1, "@@")', "#LIMIT!", cells)
        # Exceeding 64 KiB UTF-8 byte bound with multi-byte chars (< 32,767 chars) raises #LIMIT!
        utf8_cells = {"A1": "😀" * 10000}  # 10,000 chars = 40,000 bytes; @@ -> 80,000 bytes > 65,536
        assert_formula_error(self, '=TEXT(A1, "@@")', "#LIMIT!", utf8_cells)
        # Date serial exceeding year 9999 raises #NUM!
        assert_formula_error(self, '=TEXT(2958466, "yyyy-mm-dd")', "#NUM!")


class DollarFunctionTests(unittest.TestCase):
    def test_dollar_formatting(self):
        cases = [
            ("=DOLLAR(1234.567)", "$1,234.57"),
            ("=DOLLAR(1234.567, 2)", "$1,234.57"),
            ("=DOLLAR(-1234.567, 2)", "($1,234.57)"),
            ("=DOLLAR(1234.567, 0)", "$1,235"),
            ("=DOLLAR(1234.567, -2)", "$1,200"),
            ("=DOLLAR(-1234.567, -2)", "($1,200)"),
            ("=DOLLAR(1250, -2)", "$1,300"),
            ("=DOLLAR(-1250, -2)", "($1,300)"),
            ("=DOLLAR(-0.123, 4)", "($0.1230)"),
            ("=DOLLAR(99.888, 0)", "$100"),
            ("=DOLLAR(0)", "$0.00"),
            ("=DOLLAR(-0.001, 2)", "$0.00"),
            ("=DOLLAR(1.005, 2)", "$1.01"),
            ("=DOLLAR(1234.567, 1.9)", "$1,234.6"),  # decimals truncated toward zero
            ("=DOLLAR(1234.567, -1.9)", "$1,230"),
            ('=DOLLAR("1234.5", 2)', "$1,234.50"),
            ("=DOLLAR(TRUE, 2)", "$1.00"),
            ("=DOLLAR(A1)", "$0.00"),
            ("=DOLLAR(1234.567, )", "$1,234.57"),
            ("=DOLLAR(1234.567, -500)", "$0"),
            ("=DOLLAR(1000000000000, 0)", "$1,000,000,000,000"),
            ("=DOLLAR(-0, 2)", "$0.00"),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)

    def test_dollar_errors(self):
        assert_formula_error(self, '=DOLLAR("abc")', "#VALUE!")
        assert_formula_error(self, '=DOLLAR(123, "abc")', "#VALUE!")
        assert_formula_error(self, "=DOLLAR(1/0)", "#DIV/0!")
        assert_formula_error(self, "=DOLLAR(1, 40000)", "#LIMIT!")


class FixedFunctionTests(unittest.TestCase):
    def test_fixed_formatting(self):
        cases = [
            ("=FIXED(1234.567)", "1,234.57"),
            ("=FIXED(1234.567, 1)", "1,234.6"),
            ("=FIXED(1234.567, -1)", "1,230"),
            ("=FIXED(-1234.567, -1, TRUE)", "-1230"),
            ("=FIXED(-1234.567, -1, FALSE)", "-1,230"),
            ("=FIXED(44.332)", "44.33"),
            ("=FIXED(1234.567, , TRUE)", "1234.57"),
            ("=FIXED(1234.567, 0, TRUE)", "1235"),
            ("=FIXED(1234.567, 0, FALSE)", "1,235"),
            ("=FIXED(0)", "0.00"),
            ("=FIXED(-0.001, 2)", "0.00"),
            ("=FIXED(1.005, 2)", "1.01"),
            ("=FIXED(1250, -2)", "1,300"),
            ("=FIXED(-1250, -2, TRUE)", "-1300"),
            ("=FIXED(1234.567, 1.9)", "1,234.6"),
            ("=FIXED(1234.567, -1.9)", "1,230"),
            ('=FIXED("1234.5", 2, TRUE)', "1234.50"),
            ("=FIXED(TRUE, 2)", "1.00"),
            ("=FIXED(A1)", "0.00"),
            ("=FIXED(1234.567, -500)", "0"),
            ("=FIXED(1000000000000, 0)", "1,000,000,000,000"),
            ("=FIXED(-0, 2)", "0.00"),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)

    def test_fixed_errors(self):
        assert_formula_error(self, '=FIXED("abc")', "#VALUE!")
        assert_formula_error(self, '=FIXED(123, "abc")', "#VALUE!")
        assert_formula_error(self, '=FIXED(123, 2, "maybe")', "#VALUE!")
        assert_formula_error(self, "=FIXED(1/0)", "#DIV/0!")
        assert_formula_error(self, "=FIXED(1, 40000)", "#LIMIT!")


if __name__ == "__main__":
    unittest.main()
