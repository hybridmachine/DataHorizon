# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive (value, code, expected_text, expected_color) reference table for Increment 4 (PR 4E)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))

from datahorizon.format_codes import (
    BUILTIN_NUM_FMTS,
    format_cell_display,
    format_value,
    resolve_section_color,
)
from datahorizon.temporal import Temporal
from datahorizon.xlsx_colors import INDEXED_PALETTE


# Reference table of (value, format_code, expected_text, expected_color_hex)
# covering ECMA-376 §18.8.30 built-ins 0-49, multi-section & conditional codes,
# named/indexed colors, accounting, fractions, scientific/engineering, dates/times,
# elapsed durations, locale tags, negative-date errors, pre-1900 dates, and fallback.
REFERENCE_CASES = [
    # Built-ins 0..13
    (1234.56, BUILTIN_NUM_FMTS[0], "1234.56", None),
    (1234.56, BUILTIN_NUM_FMTS[1], "1235", None),
    (1234.56, BUILTIN_NUM_FMTS[2], "1234.56", None),
    (1234.56, BUILTIN_NUM_FMTS[3], "1,235", None),
    (1234.56, BUILTIN_NUM_FMTS[4], "1,234.56", None),
    (1234.56, BUILTIN_NUM_FMTS[5], "$1,235", None),
    (-1234.56, BUILTIN_NUM_FMTS[5], "($1,235)", None),
    (-1234.56, BUILTIN_NUM_FMTS[6], "($1,235)", "#ff0000"),
    (1234.56, BUILTIN_NUM_FMTS[7], "$1,234.56", None),
    (-1234.56, BUILTIN_NUM_FMTS[8], "($1,234.56)", "#ff0000"),
    (0.256, BUILTIN_NUM_FMTS[9], "26%", None),
    (0.256, BUILTIN_NUM_FMTS[10], "25.60%", None),
    (1234.56, BUILTIN_NUM_FMTS[11], "1.23E+03", None),
    (1.5, BUILTIN_NUM_FMTS[12], "1 1/2", None),
    (0.75, BUILTIN_NUM_FMTS[12], " 3/4", None),
    (1.25, BUILTIN_NUM_FMTS[13], "1  1/4 ", None),
    # Built-ins 14..22 (dates & times; serial 45366 = 2024-03-15, .5625 = 13:30:00)
    (45366, BUILTIN_NUM_FMTS[14], "03-15-24", None),
    (45366, BUILTIN_NUM_FMTS[15], "15-Mar-24", None),
    (45366, BUILTIN_NUM_FMTS[16], "15-Mar", None),
    (45366, BUILTIN_NUM_FMTS[17], "Mar-24", None),
    (0.5625, BUILTIN_NUM_FMTS[18], "1:30 PM", None),
    (0.5625, BUILTIN_NUM_FMTS[19], "1:30:00 PM", None),
    (0.5625, BUILTIN_NUM_FMTS[20], "13:30", None),
    (0.5625, BUILTIN_NUM_FMTS[21], "13:30:00", None),
    (45366.5625, BUILTIN_NUM_FMTS[22], "3/15/24 13:30", None),
    # Built-ins 27..36 (CJK locale-dependent date/time IDs within 0..49)
    (45366, BUILTIN_NUM_FMTS[27], "2024-03-15", None),
    (45366, BUILTIN_NUM_FMTS[28], "2024-03-15", None),
    (45366, BUILTIN_NUM_FMTS[30], "3/15/24", None),
    (45366, BUILTIN_NUM_FMTS[31], "2024-03-15", None),
    (0.5625, BUILTIN_NUM_FMTS[32], "13:30", None),
    (0.5625, BUILTIN_NUM_FMTS[33], "13:30:00", None),
    (45366, BUILTIN_NUM_FMTS[36], "2024-03-15", None),
    # Built-ins 37..44 (parenthesized negatives & Accounting with repeat-space)
    (-1234.56, BUILTIN_NUM_FMTS[37], "(1,235)", None),
    (-1234.56, BUILTIN_NUM_FMTS[38], "(1,235)", "#ff0000"),
    (-1234.56, BUILTIN_NUM_FMTS[39], "(1,234.56)", None),
    (-1234.56, BUILTIN_NUM_FMTS[40], "(1,234.56)", "#ff0000"),
    (1234.56, BUILTIN_NUM_FMTS[41], "  1,235 ", None),
    (1234.56, BUILTIN_NUM_FMTS[42], " $ 1,235 ", None),
    (-1234.56, BUILTIN_NUM_FMTS[42], " $ (1,235)", None),
    (0, BUILTIN_NUM_FMTS[42], " $ - ", None),
    (1234.56, BUILTIN_NUM_FMTS[43], "  1,234.56 ", None),
    (1234.56, BUILTIN_NUM_FMTS[44], " $ 1,234.56 ", None),
    (-1234.56, BUILTIN_NUM_FMTS[44], " $ (1,234.56)", None),
    (0, BUILTIN_NUM_FMTS[44], " $ -   ", None),
    ("acct", BUILTIN_NUM_FMTS[44], " acct ", None),
    # Built-ins 45..49 (clock, elapsed, fractional seconds, engineering, text)
    (0.5625, BUILTIN_NUM_FMTS[45], "30:00", None),
    (1.5, BUILTIN_NUM_FMTS[46], "36:00:00", None),
    (0.0020949074074074074, BUILTIN_NUM_FMTS[47], "0301.0", None),
    (12345.0, BUILTIN_NUM_FMTS[48], "12.3E+3", None),
    ("00123", BUILTIN_NUM_FMTS[49], "00123", None),
    # Multi-section, zero suppression, text section & section colors
    (50, "#,##0.00;[Red]-#,##0.00;[Blue]\"Zero\";[Magenta]@!", "50.00", None),
    (-50, "#,##0.00;[Red]-#,##0.00;[Blue]\"Zero\";[Magenta]@!", "-50.00", "#ff0000"),
    (0, "#,##0.00;[Red]-#,##0.00;[Blue]\"Zero\";[Magenta]@!", "Zero", "#0000ff"),
    ("hi", "#,##0.00;[Red]-#,##0.00;[Blue]\"Zero\";[Magenta]@!", "hi!", "#ff00ff"),
    (42, ";;;", "", None),
    # Conditional brackets
    (250, "[>100][Green]#,##0;[<=0][Red](#,##0);[Color10]0.0", "250", "#00ff00"),
    (0, "[>100][Green]#,##0;[<=0][Red](#,##0);[Color10]0.0", "(0)", "#ff0000"),
    (50, "[>100][Green]#,##0;[<=0][Red](#,##0);[Color10]0.0", "50.0", "#008000"),
    # Thousands & millions scaling
    (1250000, '#,##0,"K"', "1,250K", None),
    (1250000, '0.00,,"M"', "1.25M", None),
    # Fixed-denominator fractions
    (0.625, "?/8", "5/8", None),
    (2.375, "# ?/8", "2 3/8", None),
    # Elapsed minutes/seconds & subseconds
    (0.0625, "[m]:ss", "90:00", None),
    (0.0006944444444444445, "[s].00", "60.00", None),
    # Native Temporal values (including pre-1900 civil date)
    (Temporal("2026-12-07", "date"), "dddd, mmmm d, yyyy", "Monday, December 7, 2026", None),
    (Temporal("1850-05-15", "date"), "mmm d, yyyy", "May 15, 1850", None),
    (Temporal("14:05:09.25", "time"), "h:mm:ss.00 AM/PM", "2:05:09.25 PM", None),
    (Temporal("2026-12-07T09:30:00", "datetime"), "yyyy-mm-dd hh:mm", "2026-12-07 09:30", None),
    # Locale & currency bracket tags (currency honored, locale ignored)
    (1234.5, "[$€-407]#,##0.00", "€1,234.50", None),
    (1234.5, "[$-409]#,##0.0", "1,234.5", None),
    (42, "[DBNum1]0", "42", None),
    # All 8 named colors + [Color n] with space
    (1, "[Black]0", "1", "#000000"),
    (1, "[White]0", "1", "#ffffff"),
    (1, "[Yellow]0", "1", "#ffff00"),
    (1, "[Cyan]0", "1", "#00ffff"),
    (50, "[Color 10]0.0", "50.0", "#008000"),
    # Non-space repeat omission (*0, *-) and backslash escape (\x)
    (42, "*00.0", "42.0", None),
    (42, "*-0.0", "42.0", None),
    (42, r"0\k\g", "42kg", None),
    # Negative exponent / E-00 scientific
    (1234.5, "0.00E-00", "1.23E03", None),
    (0.0123, "0.00E-00", "1.23E-02", None),
    # Temporal formatted with a numeric code (serial conversion)
    (Temporal("2024-03-15", "date"), "#,##0", "45,366", None),
    # Negative / invalid / overflow date & elapsed serials -> #### (preserving section color)
    (-1, "[Red]yyyy-mm-dd", "####", "#ff0000"),
    (60, "[Blue]yyyy-mm-dd", "####", "#0000ff"),
    (9999999, "[Red]yyyy-mm-dd", "####", "#ff0000"),
    (-1, "[Red][h]:mm:ss", "####", "#ff0000"),
    # Blank, boolean, and uninterpreted fallbacks (unknown bracket & unclosed quote)
    (None, "#,##0.00", "", None),
    (True, "#,##0.00", "TRUE", None),
    (False, "#,##0.00", "FALSE", None),
    (42.5, "[UnknownToken]#,##0.00", "42.5", None),
    (42.5, '"unclosed', "42.5", None),
]


class NumberFormatReferenceTests(unittest.TestCase):
    def test_reference_table(self):
        for idx, (value, code, expected_text, expected_color) in enumerate(REFERENCE_CASES):
            with self.subTest(case=idx, value=value, code=code):
                text, color = format_cell_display(value, code)
                self.assertEqual(text, expected_text)
                self.assertEqual(color, expected_color)

    def test_all_56_indexed_colors_resolve_to_valid_lowercase_hex(self):
        for i in range(1, 57):
            expected = INDEXED_PALETTE[i + 7].lower()
            self.assertEqual(resolve_section_color(f"Color{i}"), expected)
            self.assertEqual(resolve_section_color(f"Color {i}"), expected)

    def test_text_function_remains_unchanged_for_accounting_repeat(self):
        # TEXT() must not emit repeat-space even though cell display does.
        self.assertEqual(format_value(1234.56, BUILTIN_NUM_FMTS[44]).text, " $1,234.56 ")
        self.assertEqual(format_cell_display(1234.56, BUILTIN_NUM_FMTS[44])[0], " $ 1,234.56 ")


if __name__ == "__main__":
    unittest.main()
