# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive golden test suite for service/datahorizon/format_codes.py."""

import math
import unittest

from datahorizon.format_codes import (
    FormatCodeError,
    FormatRangeError,
    FormatResult,
    FormatValueError,
    classify_format_code,
    format_value,
    parse_format_code,
)
from datahorizon.temporal import Temporal


class FormatCodesClassificationTests(unittest.TestCase):
    def test_classify_all_seven_kinds(self):
        cases = [
            ("", "general"),
            ("General", "general"),
            ("general", "general"),
            ('"Value: "General', "general"),
            ("0", "number"),
            ("0.00", "number"),
            ("#,##0.00", "number"),
            ("#,##0;(#,##0);\"-\";@", "number"),
            ("0.00%", "number"),
            ("0.00E+00", "number"),
            ("# ?/?", "number"),
            ("[Red][<0]0.00;[Blue]0.00", "number"),
            ("yyyy-mm-dd", "date"),
            ("m/d/yy", "date"),
            ("ddd, mmm d, yyyy", "date"),
            ("mmmm", "date"),
            ("dddd", "date"),
            ("hh:mm:ss", "time"),
            ("h:mm AM/PM", "time"),
            ("mm:ss.00", "time"),
            ("m:ss", "time"),
            ("yyyy-mm-dd hh:mm:ss", "datetime"),
            ("m/d/yyyy h:mm AM/PM", "datetime"),
            ("yyyy-mm-dd hh:mm:ss.000", "datetime"),
            ("[h]:mm:ss", "elapsed"),
            ("[hh]:mm", "elapsed"),
            ("[m]:ss", "elapsed"),
            ("[s].00", "elapsed"),
            ("@", "text"),
            ('"ID-"@', "text"),
            (";;;@", "text"),
        ]
        for code, expected in cases:
            with self.subTest(code=code):
                self.assertEqual(classify_format_code(code), expected)


class FormatCodesNumericGoldenTests(unittest.TestCase):
    def test_general_and_basic_numeric(self):
        cases = [
            (0, "General", "0"),
            (-0.0, "General", "0"),
            (42, "General", "42"),
            (-3.5, "General", "-3.5"),
            (1234.567, "General", "1234.567"),
            (123456789012, "General", "123456789012"),
            (1e20, "General", "1E+20"),
            (42, '"Total: "General', "Total: 42"),
            (-42, '"Total: "General', "-Total: 42"),
            (123, "", ""),
            # Zero / # / ? placeholders
            (1234.567, "0", "1235"),
            (1234.567, "0.00", "1234.57"),
            (1.005, "0.00", "1.01"),  # Half-away-from-zero (Decimal, no float drift)
            (2.5, "0", "3"),
            (0.5, "0.00", "0.50"),
            (0.5, "#.00", ".50"),
            (0.5, ".00", ".50"),
            (0.5, "#.##", ".5"),
            (5, "0.##", "5."),
            (5.1, "0.##", "5.1"),
            (5.12, "0.0#", "5.12"),
            (5, "0.0#", "5.0"),
            (0, "#", ""),
            (0, "#.##", "."),
            (0, "#.00", ".00"),
            (0, "0.00", "0.00"),
            (5, "0.??", "5.  "),
            (5.1, "0.??", "5.1 "),
            (5.12, "0.??", "5.12"),
            (5, "??0", "  5"),
            (42, "??0", " 42"),
            (123, "??0", "123"),
            (1234, "??0", "1234"),
            (2134, "00000", "02134"),
            (5, "0#0", "005"),
            (5, "0.#0", "5.00"),
            (-1234.5, "$#,##0.00", "-$1,234.50"),
            (-0.001, "0.00", "-0.00"),
            (-0.0, "0.00", "0.00"),
            # Embedded literals (phone / SSN)
            (8005551234, "(000) 000-0000", "(800) 555-1234"),
            (5551234, "(000) 000-0000", "(000) 555-1234"),
            (123456789, "000-00-0000", "123-45-6789"),
            (42, '0" kg"', "42 kg"),
            (42, r"0\k\g", "42kg"),
        ]
        for value, code, expected in cases:
            with self.subTest(value=value, code=code):
                self.assertEqual(format_value(value, code).text, expected)

    def test_thousands_grouping_and_scaling(self):
        cases = [
            (0, "#,##0", "0"),
            (0, "#,###", ""),
            (5, "0,000", "0,005"),
            (1234, "#,##0", "1,234"),
            (1234567.89, "#,##0.00", "1,234,567.89"),
            (1234567890, "#,##0", "1,234,567,890"),
            (5, "???,??0", "     5"),
            (1234, "???,??0", "  1,234"),
            (-0.5, "#.00", "-.50"),
            (-0.5, "0.00", "-0.50"),
            (-0.5, "#.##", "-.5"),
            # Thousands scaling (trailing commas)
            (1234567, "#,##0,", "1,235"),
            (1234567, "#,##0,,", "1"),
            (1234567, "#,##0.0,", "1,234.6"),
            (1234567, "#,##0,.0", "1,234.6"),
            (1234567, '0.00,," M"', "1.23 M"),
            (1234567, '#,##0," K"', "1,235 K"),
            (2500000000, '0.0,,," B"', "2.5 B"),
            (500, "#,##0,", "1"),  # 0.5 rounds up to 1
            (499, "#,##0,", "0"),
        ]
        for value, code, expected in cases:
            with self.subTest(value=value, code=code):
                self.assertEqual(format_value(value, code).text, expected)

    def test_percentages(self):
        cases = [
            (0.285, "0%", "29%"),
            (0.285, "0.0%", "28.5%"),
            (0.285, "0.00%", "28.50%"),
            (0.29, "0.00%", "29.00%"),  # Avoids 28.999999999999996%
            (12.34, "#,##0%", "1,234%"),
            (12.345, "#,##0.0%", "1,234.5%"),
            (-0.125, "0.0%", "-12.5%"),
            (0.05, "0%%", "500%%"),
            (50, '0"%"', "50%"),  # Quoted % does NOT multiply by 100
            (50, r"0\%", "50%"),  # Escaped % does NOT multiply by 100
        ]
        for value, code, expected in cases:
            with self.subTest(value=value, code=code):
                self.assertEqual(format_value(value, code).text, expected)

    def test_scientific_and_engineering(self):
        cases = [
            (12345, "0.00E+00", "1.23E+04"),
            (0.001234, "0.00E+00", "1.23E-03"),
            (12345, "0.00E-00", "1.23E04"),
            (0.001234, "0.00E-00", "1.23E-03"),
            (12345, "0.00e+0", "1.23e+4"),
            (12345, "0.00e-0", "1.23e4"),
            (0.001234, "0.00e-0", "1.23e-3"),
            (0, "0.00E+00", "0.00E+00"),
            (0, "0.00E-00", "0.00E00"),
            (-12345, "0.00E+00", "-1.23E+04"),
            (9.999, "0.00E+00", "1.00E+01"),  # Carry across decade on rounding
            (1234, ".00E+00", ".12E+04"),
            # Engineering notation (multiple integer placeholders with #)
            (12345, "##0.0E+0", "12.3E+3"),
            (1234567, "##0.0E+0", "1.2E+6"),
            (0.00123, "##0.0E+0", "1.2E-3"),
            (999.99, "##0.0E+0", "1.0E+3"),
            # Fixed multi-digit mantissa (all 0s)
            (12345, "000.0E+0", "123.5E+2"),
        ]
        for value, code, expected in cases:
            with self.subTest(value=value, code=code):
                self.assertEqual(format_value(value, code).text, expected)

    def test_fractions(self):
        cases = [
            (1.5, "# ?/?", "1 1/2"),
            (0.5, "# ?/?", " 1/2"),
            (0.5, "0 ?/?", "0 1/2"),
            (5.25, "# ?/?", "5 1/4"),
            (5, "# ?/?", "5    "),
            (5, "0 ?/?", "5    "),
            (0, "0 ?/?", "0    "),
            (0.3333333, "# ?/?", " 1/3"),
            (1.25, "# ??/??", "1  1/4 "),
            (1.125, "# ??/??", "1  1/8 "),
            (1 + 5 / 16, "# ??/??", "1  5/16"),
            (1.5, "# ?/8", "1 4/8"),
            (0.25, "# ?/8", " 2/8"),
            (0.99, "# ?/8", "1    "),  # Rounds up to next whole
            (5, "# #/#", "5"),
            (5, "# 0/0", "5 0/1"),
            (-1.5, "# ?/?", "-1 1/2"),
            # Improper fractions
            (1.25, "?/?", "5/4"),
            (0.25, "?/?", "1/4"),
            (5, "?/?", "5/1"),
            (0, "?/?", "0/1"),
            (1.5, "?/8", "12/8"),
            (0.5, "?/8", "4/8"),
            (0, "?/8", "0/8"),
            (1.25, "??/??", " 5/4 "),
            (-0.5, "?/?", "-1/2"),
            (1234.5, "#,##0 ?/?", "1,234 1/2"),
            (0.25, "# ?/10", " 3/10"),
            (0.25, "# ??/100", " 25/100"),
            (0.5, "0/0", "1/2"),
            (5, "0/0", "5/1"),
        ]
        for value, code, expected in cases:
            with self.subTest(value=value, code=code):
                self.assertEqual(format_value(value, code).text, expected)


class FormatCodesSectionsColorsConditionsTests(unittest.TestCase):
    def test_multi_section_selection(self):
        fmt2 = "$#,##0.00;($#,##0.00)"
        self.assertEqual(format_value(1234.5, fmt2).text, "$1,234.50")
        self.assertEqual(format_value(0, fmt2).text, "$0.00")
        self.assertEqual(format_value(-1234.5, fmt2).text, "($1,234.50)")
        self.assertEqual(format_value("hello", fmt2).text, "hello")

        fmt3 = '+0.00;-0.00;"zero"'
        self.assertEqual(format_value(5, fmt3).text, "+5.00")
        self.assertEqual(format_value(-5, fmt3).text, "-5.00")
        self.assertEqual(format_value(0, fmt3).text, "zero")
        self.assertEqual(format_value("hello", fmt3).text, "hello")

        fmt4 = '0.00;(0.00);"-";"Text: "@'
        self.assertEqual(format_value(12.3, fmt4).text, "12.30")
        self.assertEqual(format_value(-12.3, fmt4).text, "(12.30)")
        self.assertEqual(format_value(0, fmt4).text, "-")
        self.assertEqual(format_value("abc", fmt4).text, "Text: abc")

        # Empty sections hide values
        self.assertEqual(format_value(42, ";;;").text, "")
        self.assertEqual(format_value(-42, ";;;").text, "")
        self.assertEqual(format_value(0, ";;;").text, "")
        self.assertEqual(format_value("hi", ";;;").text, "")
        self.assertEqual(format_value(-5, "0.00;;0.00").text, "")
        self.assertEqual(format_value(0, "0.00;;0.00").text, "0.00")

        # Semicolons inside quotes or escaped are NOT section separators
        self.assertEqual(format_value(5, '0";"0').text, "0;5")
        self.assertEqual(format_value(5, r"0\;0").text, "0;5")

    def test_conditional_brackets(self):
        fmt = '[>100]"High: "0;[<=0]"NonPos: "0;"Mid: "0'
        self.assertEqual(format_value(150, fmt).text, "High: 150")
        self.assertEqual(format_value(100, fmt).text, "Mid: 100")
        self.assertEqual(format_value(50, fmt).text, "Mid: 50")
        self.assertEqual(format_value(0, fmt).text, "NonPos: 0")
        self.assertEqual(format_value(-5, fmt).text, "-NonPos: 5")

        # All 6 operators
        self.assertEqual(format_value(5, '[=5]"Five";"Other"').text, "Five")
        self.assertEqual(format_value(6, '[=5]"Five";"Other"').text, "Other")
        self.assertEqual(format_value(5, '[<>5]"NotFive";"Five"').text, "Five")
        self.assertEqual(format_value(6, '[<>5]"NotFive";"Five"').text, "NotFive")
        self.assertEqual(format_value(10, '[>=10]"GE";"LT"').text, "GE")
        self.assertEqual(format_value(9.9, '[>=10]"GE";"LT"').text, "LT")
        self.assertEqual(format_value(-1, '[<0]"Neg";"Pos"').text, "Neg")

        # Unmatched single conditional falls back to General
        self.assertEqual(format_value(50, "[>100]0.00").text, "50")
        self.assertEqual(format_value(150, "[>100]0.00").text, "150.00")

    def test_colors_and_currency_locale_tags(self):
        fmt = "[Green]#,##0.00;[Red](#,##0.00);[Blue]0.00;[Magenta]@"
        r_pos = format_value(10, fmt)
        self.assertEqual(r_pos, FormatResult(text="10.00", color="Green", kind="number"))
        r_neg = format_value(-10, fmt)
        self.assertEqual(r_neg, FormatResult(text="(10.00)", color="Red", kind="number"))
        r_zero = format_value(0, fmt)
        self.assertEqual(r_zero, FormatResult(text="0.00", color="Blue", kind="number"))
        r_txt = format_value("hi", fmt)
        self.assertEqual(r_txt, FormatResult(text="hi", color="Magenta", kind="text"))

        # All 8 named colors + indexed Color1..Color56
        for name in ("Black", "Blue", "Cyan", "Green", "Magenta", "Red", "White", "Yellow"):
            res = format_value(1, f"[{name.lower()}]0")
            self.assertEqual(res.color, name)
            self.assertEqual(res.text, "1")

        self.assertEqual(format_value(1, "[Color1]0").color, "Color1")
        self.assertEqual(format_value(1, "[COLOR56]0").color, "Color56")
        self.assertEqual(format_value(1, "[Color 12]0").color, "Color12")

        # Currency / locale tags
        self.assertEqual(format_value(1234.5, "[$€-407]#,##0.00").text, "€1,234.50")
        self.assertEqual(format_value(1234.5, "[$$-409]#,##0.00").text, "$1,234.50")
        self.assertEqual(format_value(1234.5, "[$£-809]#,##0.00").text, "£1,234.50")
        self.assertEqual(format_value(1234.5, "[$USD-409] #,##0.00").text, "USD 1,234.50")
        self.assertEqual(format_value(1234.5, "[$-409]#,##0.00").text, "1,234.50")

    def test_accounting_padding_and_repeat(self):
        acct = '_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)'
        self.assertEqual(format_value(1234.5, acct).text, " $1,234.50 ")
        self.assertEqual(format_value(-1234.5, acct).text, " $(1,234.50)")
        self.assertEqual(format_value(0, acct).text, " $-   ")
        self.assertEqual(format_value("total", acct).text, " total ")

    def test_text_at_booleans_and_blank(self):
        self.assertEqual(format_value("abc", "@").text, "abc")
        self.assertEqual(format_value("abc", '"["@"]"').text, "[abc]")
        self.assertEqual(format_value("ab", "@@").text, "abab")
        self.assertEqual(format_value(123, '"#"@').text, "#123")
        self.assertEqual(format_value(True, "0.00").text, "TRUE")
        self.assertEqual(format_value(False, "0.00").text, "FALSE")
        self.assertEqual(format_value(None, "0.00").text, "0.00")
        self.assertEqual(format_value(None, "General").text, "")
        self.assertEqual(format_value(None, "@").text, "")


class FormatCodesDateTimeGoldenTests(unittest.TestCase):
    def test_date_tokens_serial_and_temporal(self):
        # 2025-01-15 is Excel serial 45672 (Wednesday)
        serial = 45672
        dt = Temporal("2025-01-15", "date")
        cases = [
            ("yyyy-mm-dd", "2025-01-15"),
            ("yy-m-d", "25-1-15"),
            ("mm/dd/yyyy", "01/15/2025"),
            ("d-mmm-yy", "15-Jan-25"),
            ("mmmm d, yyyy", "January 15, 2025"),
            ("mmmmm", "J"),
            ("ddd", "Wed"),
            ("dddd", "Wednesday"),
            ("dddd, mmmm d, yyyy", "Wednesday, January 15, 2025"),
            ("[$-409]mmmm d, yyyy", "January 15, 2025"),
        ]
        for code, expected in cases:
            with self.subTest(code=code):
                self.assertEqual(format_value(serial, code).text, expected)
                self.assertEqual(format_value(dt, code).text, expected)
                self.assertEqual(format_value(dt, code).kind, "date")

        # Verify all 12 months
        expected_months = [
            ("Jan", "January", "J"), ("Feb", "February", "F"), ("Mar", "March", "M"),
            ("Apr", "April", "A"), ("May", "May", "M"), ("Jun", "June", "J"),
            ("Jul", "July", "J"), ("Aug", "August", "A"), ("Sep", "September", "S"),
            ("Oct", "October", "O"), ("Nov", "November", "N"), ("Dec", "December", "D"),
        ]
        for m_num, (short, full, narrow) in enumerate(expected_months, 1):
            tval = Temporal(f"2025-{m_num:02d}-01", "date")
            self.assertEqual(format_value(tval, "mmm").text, short)
            self.assertEqual(format_value(tval, "mmmm").text, full)
            self.assertEqual(format_value(tval, "mmmmm").text, narrow)

        # Verify all 7 weekdays (2025-01-06 is Monday .. 2025-01-12 is Sunday)
        expected_days = [
            ("Mon", "Monday"), ("Tue", "Tuesday"), ("Wed", "Wednesday"),
            ("Thu", "Thursday"), ("Fri", "Friday"), ("Sat", "Saturday"), ("Sun", "Sunday"),
        ]
        for offset, (short, full) in enumerate(expected_days):
            tval = Temporal(f"2025-01-{6 + offset:02d}", "date")
            self.assertEqual(format_value(tval, "ddd").text, short)
            self.assertEqual(format_value(tval, "dddd").text, full)

    def test_time_tokens_and_minute_month_disambiguation(self):
        dt = Temporal("2025-03-07T14:05:09.25", "datetime")
        cases = [
            ("hh:mm:ss", "14:05:09"),
            ("h:mm", "14:05"),
            ("h:m:s", "14:5:9"),
            ("hh:mm:ss.0", "14:05:09.3"),
            ("hh:mm:ss.00", "14:05:09.25"),
            ("hh:mm:ss.000", "14:05:09.250"),
            ("h:mm AM/PM", "2:05 PM"),
            ("hh:mm am/pm", "02:05 pm"),
            ("h:mm A/P", "2:05 P"),
            ("h:mm a/p", "2:05 p"),
            # Disambiguation: first mm = month (03), second mm = minute (05)
            ("yyyy-mm-dd hh:mm:ss", "2025-03-07 14:05:09"),
            ("m/d/yy h:mm AM/PM", "3/7/25 2:05 PM"),
            # Disambiguation across quoted literals
            ('h "hrs" m "mins"', "14 hrs 5 mins"),
            ('m "mins" s "secs"', "5 mins 9 secs"),
            # mm immediately before ss -> minute (05), NOT month (03)
            ("mm:ss", "05:09"),
            ("m:ss.00", "5:09.25"),
            # Standalone mm -> month (03)
            ("mm", "03"),
            # Mixed month + minute in one format
            ("yyyy-mm-dd m:ss", "2025-03-07 5:09"),
            # mmm before ss is ALWAYS month (never minute)
            ("mmm:ss", "Mar:09"),
            # Escaped letters in date/time formats
            (r"hh\hmm\m", "14h05m"),
            ('yyyy"年"mm"月"dd"日"', "2025年03月07日"),
        ]
        for code, expected in cases:
            with self.subTest(code=code):
                self.assertEqual(format_value(dt, code).text, expected)

        # Midnight and noon in 12-hour clock
        self.assertEqual(format_value(Temporal("00:05:00", "time"), "h:mm AM/PM").text, "12:05 AM")
        self.assertEqual(format_value(Temporal("12:05:00", "time"), "h:mm AM/PM").text, "12:05 PM")
        self.assertEqual(format_value(Temporal("00:05:00", "time"), "hh:mm AM/PM").text, "12:05 AM")
        self.assertEqual(format_value(0.0, "h:mm AM/PM").text, "12:00 AM")
        self.assertEqual(format_value(0.5, "h:mm AM/PM").text, "12:00 PM")

        # Subsecond rounding carry across midnight
        near_midnight = Temporal("2025-01-15T23:59:59.99", "datetime")
        self.assertEqual(format_value(near_midnight, "yyyy-mm-dd hh:mm:ss.0").text, "2025-01-16 00:00:00.0")
        self.assertEqual(format_value(near_midnight, "yyyy-mm-dd hh:mm:ss").text, "2025-01-16 00:00:00")
        # hh:mm does NOT round 59s up to the next minute
        self.assertEqual(format_value(near_midnight, "yyyy-mm-dd hh:mm").text, "2025-01-15 23:59")

    def test_elapsed_time_tokens(self):
        cases = [
            (1.5, "[h]:mm", "36:00"),
            (1.5, "[h]:mm:ss", "36:00:00"),
            (0.25, "[hh]:mm", "06:00"),
            (0.25, "[h]:mm", "6:00"),
            (1.5, "[m]:ss", "2160:00"),
            (1.5, "[s]", "129600"),
            (64.8 / 86400, "[m]:ss.00", "1:04.80"),
            (64.8 / 86400, "[s].0", "64.8"),
            (Temporal("14:30:00", "time"), "[h]:mm", "14:30"),
            (Temporal("02:05:00", "time"), "[hh]:mm", "02:05"),
            # Negative elapsed time handled via 2nd section
            (-1.5, '[h]:mm;"-"[h]:mm', "-36:00"),
        ]
        for value, code, expected in cases:
            with self.subTest(value=value, code=code):
                res = format_value(value, code)
                self.assertEqual(res.text, expected)
                self.assertEqual(res.kind, "elapsed")

    def test_temporal_with_numeric_format(self):
        dt = Temporal("2025-01-15", "date")
        self.assertEqual(format_value(dt, "0").text, "45672")
        self.assertEqual(format_value(dt, "General").text, "45672")
        tm = Temporal("12:00:00", "time")
        self.assertEqual(format_value(tm, "0.00").text, "0.50")


class FormatCodesErrorTests(unittest.TestCase):
    def test_invalid_format_codes_raise_format_code_error(self):
        bad_codes = [
            '"unterminated',
            "[Red",
            "[]0",
            "[UnknownToken]0",
            "[Color0]0",
            "[Color57]0",
            "[Red][Blue]0",
            "[>1][<10]0",
            "0;0;0;0;0",  # > 4 sections
            "[>1]0;[>2]0;[>3]0",  # > 2 conditions
            "0;[>1]0",  # condition in 2nd section only
            "0;0;[>1]0",  # condition in 3rd section
            "0\\",  # trailing backslash
            "0_",  # trailing underscore
            "0*",  # trailing repeat
            "invalid",  # bare ASCII letters
            "0.00E+",  # missing exponent placeholders
            "E+00",  # missing mantissa placeholders
            "0.0E+0E+0",  # duplicate exponent
            "yyyy 0.00",  # mixing date and numeric
            "General 0.00",  # mixing General and numeric
            "0.0/0",  # mixing decimal and fraction
            "hh:mm:ss.0000000",  # >6 subsec digits
        ]
        for code in bad_codes:
            with self.subTest(code=code):
                with self.assertRaises(FormatCodeError):
                    parse_format_code(code)

    def test_value_and_range_errors(self):
        with self.assertRaises(FormatValueError):
            format_value(-1, "yyyy-mm-dd")
        with self.assertRaises(FormatValueError):
            format_value(-0.5, "hh:mm:ss")
        with self.assertRaises(FormatValueError):
            format_value(-0.5, "[h]:mm")
        with self.assertRaises(FormatRangeError):
            format_value(60, "yyyy-mm-dd")
        with self.assertRaises(FormatRangeError):
            format_value(math.inf, "0.00")
        with self.assertRaises(FormatRangeError):
            format_value(math.nan, "General")
        # Time-only format on serial 60.5 does NOT touch the calendar date
        self.assertEqual(format_value(60.5, "hh:mm:ss").text, "12:00:00")
        # Boundary Gregorian serials: 0, 1, 59, 61, 2958465 (9999-12-31), 2958466 (overflow)
        self.assertEqual(format_value(0, "yyyy-mm-dd").text, "1899-12-31")
        self.assertEqual(format_value(1, "yyyy-mm-dd").text, "1900-01-01")
        self.assertEqual(format_value(59, "yyyy-mm-dd").text, "1900-02-28")
        self.assertEqual(format_value(61, "yyyy-mm-dd").text, "1900-03-01")
        self.assertEqual(format_value(2958465, "yyyy-mm-dd").text, "9999-12-31")
        with self.assertRaises(FormatRangeError):
            format_value(2958466, "yyyy-mm-dd")
        # Fractional microseconds half-up rounding in Temporal
        self.assertEqual(
            format_value(Temporal("2025-01-15T12:30:45.1235", "datetime"), "hh:mm:ss.000").text,
            "12:30:45.124",
        )
        # Caching identity on parse_format_code
        self.assertIs(parse_format_code("#,##0.00"), parse_format_code("#,##0.00"))

    def test_large_precision_and_scale_regression_no_invalid_operation(self):
        """Regression tests for Finding #1: no unhandled decimal.InvalidOperation."""
        from datahorizon.formulas.registry import load_module
        from formulas.helpers import assert_formula_error, eval_formula

        load_module("fn_text_format")
        load_module("fn_text_ext")

        # 1. Long fractional placeholder (>400 digits)
        res1 = eval_formula('=TEXT(1, "0." & REPT("0", 450))')
        self.assertEqual(res1, "1." + "0" * 450)

        # 2. Large value with many percentage scaling factors
        res2 = eval_formula('=TEXT(1e100, "0" & REPT("%", 200))')
        self.assertEqual(res2, "1" + "0" * 500 + "%" * 200)

        # 3. Scientific format with >400 fractional placeholders
        res3 = eval_formula('=TEXT(1, "0." & REPT("0", 450) & "E+0")')
        self.assertEqual(res3, "1." + "0" * 450 + "E+0")

        # 4. Fixed-denominator fraction with >200-digit denominator
        res4 = eval_formula('=TEXT(0.5, "#/" & REPT("9", 250))')
        self.assertEqual(res4, "5" + "0" * 249 + "/" + "9" * 250)

        # 5. Huge elapsed time serial (>80 digits)
        res5 = eval_formula('=TEXT(1e80, "[h]:mm:ss")')
        self.assertEqual(res5, "24" + "0" * 80 + ":00:00")

        # Huge elapsed time without seconds (previously risked float OverflowError)
        res6 = eval_formula('=TEXT(1e308, "[h]:mm")')
        self.assertEqual(res6, "24" + "0" * 308 + ":00")

        # Excessive placeholders / scaling factors / fixed denominator digits fail cleanly
        assert_formula_error(self, '=TEXT(1, "0." & REPT("0", 2001))', "#VALUE!")
        assert_formula_error(self, '=TEXT(1e100, "0" & REPT("%", 1001))', "#VALUE!")
        assert_formula_error(self, '=TEXT(0.5, "#/" & REPT("9", 1001))', "#VALUE!")
        # Combined decimal precision overflow maps cleanly to #NUM!
        assert_formula_error(self, '=TEXT(1e308, "0." & REPT("0", 1900) & REPT("%", 1000))', "#NUM!")
        # Direct format_codes API checks
        with self.assertRaises(FormatCodeError):
            parse_format_code("0." + "0" * 2001)
        with self.assertRaises(FormatCodeError):
            parse_format_code("0" + "%" * 1001)
        with self.assertRaises(FormatCodeError):
            parse_format_code("#/" + "9" * 1001)
        with self.assertRaises(FormatRangeError):
            format_value(1e308, "0." + "0" * 1900 + "%" * 1000)


if __name__ == "__main__":
    unittest.main()
