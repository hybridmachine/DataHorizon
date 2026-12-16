# SPDX-License-Identifier: GPL-3.0-only
"""Unit and integration tests for Phase 2A Date & Time functions and daycount module."""

from contextlib import closing
from datetime import date
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas import daycount
from datahorizon.formulas.registry import CATALOG, NATIVE_TO_ODS, ODS_TO_NATIVE, REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import assert_excel_close, assert_formula_error, eval_formula, verify_module_catalog

load_module("fn_datetime")

EXPECTED_FUNCTIONS = frozenset((
    "DATEDIF",
    "DATEVALUE",
    "DAYS",
    "DAYS360",
    "EDATE",
    "EOMONTH",
    "ISOWEEKNUM",
    "NETWORKDAYS",
    "NETWORKDAYS.INTL",
    "TIMEVALUE",
    "WEEKDAY",
    "WEEKNUM",
    "WORKDAY",
    "WORKDAY.INTL",
    "YEARFRAC",
))


class DaycountUnitTests(unittest.TestCase):
    def test_is_leap_year_and_month_helpers(self):
        self.assertFalse(daycount.is_leap_year(1900))
        self.assertTrue(daycount.is_leap_year(2000))
        self.assertTrue(daycount.is_leap_year(2024))
        self.assertFalse(daycount.is_leap_year(2023))
        self.assertFalse(daycount.is_leap_year(2100))
        self.assertEqual(daycount.days_in_month(2024, 2), 29)
        self.assertEqual(daycount.days_in_month(2023, 2), 28)
        self.assertEqual(daycount.days_in_month(1900, 2), 28)
        self.assertEqual(daycount.days_in_month(2024, 4), 30)
        self.assertEqual(daycount.days_in_month(2024, 7), 31)
        self.assertTrue(daycount.is_end_of_month(date(2024, 2, 29)))
        self.assertFalse(daycount.is_end_of_month(date(2024, 2, 28)))
        self.assertTrue(daycount.is_end_of_month(date(2023, 2, 28)))
        self.assertTrue(daycount.is_end_of_month(date(2024, 4, 30)))

    def test_add_months_clamping_and_eom_preservation(self):
        # Standard EDATE clamping (eom=False)
        self.assertEqual(daycount.add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertEqual(daycount.add_months(date(2023, 1, 31), 1), date(2023, 2, 28))
        self.assertEqual(daycount.add_months(date(2024, 2, 29), 1), date(2024, 3, 29))
        self.assertEqual(daycount.add_months(date(2023, 2, 28), 1), date(2023, 3, 28))
        self.assertEqual(daycount.add_months(date(2024, 2, 29), 12), date(2025, 2, 28))
        self.assertEqual(daycount.add_months(date(2024, 3, 31), -1), date(2024, 2, 29))
        self.assertEqual(daycount.add_months(date(2024, 1, 15), 0), date(2024, 1, 15))

        # Bond coupon EOM preservation (eom=True)
        self.assertEqual(daycount.add_months(date(2024, 2, 29), 6, eom=True), date(2024, 8, 31))
        self.assertEqual(daycount.add_months(date(2023, 2, 28), 6, eom=True), date(2023, 8, 31))
        self.assertEqual(daycount.add_months(date(2024, 4, 30), 6, eom=True), date(2024, 10, 31))
        self.assertEqual(daycount.add_months(date(2024, 8, 31), -6, eom=True), date(2024, 2, 29))
        self.assertEqual(daycount.add_months(date(2024, 2, 28), 6, eom=True), date(2024, 8, 28))

        with self.assertRaises(ValueError):
            daycount.add_months(date(9999, 12, 1), 1)
        with self.assertRaises(ValueError):
            daycount.add_months(date(1, 1, 1), -1)

    def test_days360_us_and_european(self):
        # US NASD method (method=False)
        self.assertEqual(daycount.days360(date(2011, 1, 1), date(2011, 12, 31), False), 360)
        self.assertEqual(daycount.days360(date(2011, 1, 30), date(2011, 2, 1), False), 1)
        self.assertEqual(daycount.days360(date(2011, 1, 1), date(2011, 2, 1), False), 30)
        self.assertEqual(daycount.days360(date(2011, 1, 31), date(2011, 2, 28), False), 28)
        self.assertEqual(daycount.days360(date(2011, 2, 28), date(2011, 2, 28), False), 0)
        self.assertEqual(daycount.days360(date(2011, 2, 28), date(2011, 3, 1), False), 1)
        self.assertEqual(daycount.days360(date(2011, 2, 28), date(2011, 3, 31), False), 30)
        self.assertEqual(daycount.days360(date(2011, 2, 28), date(2012, 2, 29), False), 360)
        self.assertEqual(daycount.days360(date(2008, 2, 28), date(2008, 3, 31), False), 33)
        self.assertEqual(daycount.days360(date(2008, 2, 29), date(2008, 3, 31), False), 30)
        self.assertEqual(daycount.days360(date(2011, 1, 15), date(2011, 3, 31), False), 76)
        self.assertEqual(daycount.days360(date(2011, 1, 30), date(2011, 3, 31), False), 60)
        self.assertEqual(daycount.days360(date(2011, 3, 31), date(2011, 1, 15), False), -75)

        # European 30E/360 (method=True)
        self.assertEqual(daycount.days360(date(2011, 1, 1), date(2011, 12, 31), True), 359)
        self.assertEqual(daycount.days360(date(2011, 1, 15), date(2011, 3, 31), True), 75)
        self.assertEqual(daycount.days360(date(2011, 2, 28), date(2011, 3, 31), True), 32)
        self.assertEqual(daycount.days360(date(2011, 3, 31), date(2011, 1, 15), True), -75)

    def test_actual_days_in_year_excel_basis1_rules(self):
        # Same year
        self.assertEqual(daycount.actual_days_in_year(date(2024, 3, 1), date(2024, 6, 1)), 366.0)
        self.assertEqual(daycount.actual_days_in_year(date(2023, 1, 1), date(2023, 12, 31)), 365.0)
        self.assertEqual(daycount.actual_days_in_year(date(2024, 1, 1), date(2024, 12, 31)), 366.0)

        # Adjacent years, span <= 1 year
        self.assertEqual(daycount.actual_days_in_year(date(2012, 1, 1), date(2013, 1, 1)), 366.0)
        self.assertEqual(daycount.actual_days_in_year(date(2012, 2, 29), date(2013, 2, 28)), 366.0)
        self.assertEqual(daycount.actual_days_in_year(date(2012, 3, 1), date(2013, 3, 1)), 365.0)
        self.assertEqual(daycount.actual_days_in_year(date(2011, 3, 1), date(2012, 2, 28)), 365.0)
        self.assertEqual(daycount.actual_days_in_year(date(2011, 3, 1), date(2012, 2, 29)), 366.0)
        self.assertEqual(daycount.actual_days_in_year(date(2011, 3, 1), date(2012, 3, 1)), 366.0)

        # Span > 1 year (average year length across inclusive years)
        self.assertEqual(daycount.actual_days_in_year(date(2012, 2, 29), date(2013, 3, 1)), 365.5)
        self.assertEqual(daycount.actual_days_in_year(date(2012, 1, 1), date(2016, 12, 31)), 1827 / 5)
        self.assertEqual(daycount.actual_days_in_year(date(2013, 1, 1), date(2015, 12, 31)), 365.0)

        # Order symmetry
        self.assertEqual(
            daycount.actual_days_in_year(date(2016, 12, 31), date(2012, 1, 1)),
            daycount.actual_days_in_year(date(2012, 1, 1), date(2016, 12, 31)),
        )

    def test_yearfrac_all_bases_and_errors(self):
        d1, d2 = date(2012, 1, 1), date(2012, 7, 30)
        assert_excel_close(self, daycount.yearfrac(d1, d2, 0), 209 / 360)
        assert_excel_close(self, daycount.yearfrac(d1, d2, 1), 211 / 366)
        assert_excel_close(self, daycount.yearfrac(d1, d2, 2), 211 / 360)
        assert_excel_close(self, daycount.yearfrac(d1, d2, 3), 211 / 365)
        assert_excel_close(self, daycount.yearfrac(d1, d2, 4), 209 / 360)

        for basis in range(5):
            self.assertEqual(daycount.yearfrac(d1, d1, basis), 0.0)
            self.assertEqual(daycount.yearfrac(d2, d1, basis), daycount.yearfrac(d1, d2, basis))

        with self.assertRaises(ValueError):
            daycount.yearfrac(d1, d2, -1)
        with self.assertRaises(ValueError):
            daycount.yearfrac(d1, d2, 5)


class DateTimeFormulaTests(unittest.TestCase):
    def test_registry_and_catalog_completeness(self):
        registered = {
            name for name, spec in REGISTRY.items()
            if spec.handler.__module__ == "datahorizon.formulas.fn_datetime"
        }
        self.assertEqual(registered, EXPECTED_FUNCTIONS)
        for name in EXPECTED_FUNCTIONS:
            self.assertIn(name, CATALOG)
            self.assertEqual(CATALOG[name]["category"], "Date/time")

        # Verify xlfn and ODS metadata for Excel 2010/2013+ functions
        for name in ("NETWORKDAYS.INTL", "WORKDAY.INTL"):
            self.assertIsNone(REGISTRY[name].xlfn)
        for name in ("DAYS", "ISOWEEKNUM"):
            self.assertEqual(REGISTRY[name].xlfn, "_xlfn.")
        self.assertEqual(NATIVE_TO_ODS["NETWORKDAYS.INTL"], "COM.MICROSOFT.NETWORKDAYS.INTL")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.NETWORKDAYS.INTL"], "NETWORKDAYS.INTL")
        self.assertEqual(NATIVE_TO_ODS["WORKDAY.INTL"], "COM.MICROSOFT.WORKDAY.INTL")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.WORKDAY.INTL"], "WORKDAY.INTL")

    def test_module_catalog_examples_exact(self):
        verify_module_catalog(self, "fn_datetime")
        # Also verify exact assertEqual matching tests/test_function_catalog.py
        specs = [
            spec for spec in REGISTRY.values()
            if spec.handler.__module__ == "datahorizon.formulas.fn_datetime"
        ]
        with tempfile.TemporaryDirectory() as temp:
            for idx, spec in enumerate(sorted(specs, key=lambda s: s.name)):
                for example in spec.examples:
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"ex-{idx}",
                            "expected_state": book.state(),
                            "cells": [
                                *example.get("inputs", []),
                                {"row": 1, "col": 1, "source": example["formula"]},
                            ],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", spec.name)
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")

    def test_datevalue(self):
        self.assertEqual(eval_formula('=DATEVALUE("2024-03-15")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("2024/03/15")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("3/15/2024")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("03/15/24")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("15-Mar-2024")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("15 March 2024")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("March 15, 2024")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("Mar 15, 2024")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("2024-Mar-15")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("  2024-03-15  ")'), 45366)
        # Combined datetime text ignores time portion
        self.assertEqual(eval_formula('=DATEVALUE("2024-03-15 14:30:00")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("2024-03-15T14:30:00")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("3/15/2024 2:30 PM")'), 45366)
        self.assertEqual(eval_formula('=DATEVALUE("22-Aug-2008")'), 39682)
        self.assertEqual(eval_formula('=DATEVALUE("8/22/2008")'), 39682)
        # Two-digit year pivot: 00..29 -> 2000..2029, 30..99 -> 1930..1999
        self.assertEqual(eval_formula('=DATEVALUE("1/1/99")'), eval_formula('=DATEVALUE("1999-01-01")'))
        self.assertEqual(eval_formula('=DATEVALUE("1/1/30")'), eval_formula('=DATEVALUE("1930-01-01")'))
        self.assertEqual(eval_formula('=DATEVALUE("1/1/29")'), eval_formula('=DATEVALUE("2029-01-01")'))
        # 1900 Gregorian boundary (serial 60 is nonexistent 1900-02-29)
        self.assertEqual(eval_formula('=DATEVALUE("1900-01-01")'), 1)
        self.assertEqual(eval_formula('=DATEVALUE("1900-02-28")'), 59)
        self.assertEqual(eval_formula('=DATEVALUE("1900-03-01")'), 61)
        assert_formula_error(self, '=DATEVALUE("1900-02-29")', "#VALUE!")
        assert_formula_error(self, '=DATEVALUE("1899-12-31")', "#VALUE!")
        assert_formula_error(self, '=DATEVALUE("2023-02-29")', "#VALUE!")
        assert_formula_error(self, '=DATEVALUE("14:30:00")', "#VALUE!")
        assert_formula_error(self, '=DATEVALUE("2024-03-15 25:00")', "#VALUE!")
        assert_formula_error(self, '=DATEVALUE("")', "#VALUE!")
        assert_formula_error(self, '=DATEVALUE("not a date")', "#VALUE!")
        # Non-text inputs (including Temporal!) fail with #VALUE!
        assert_formula_error(self, "=DATEVALUE(DATE(2024,3,15))", "#VALUE!")
        assert_formula_error(self, "=DATEVALUE(45366)", "#VALUE!")
        assert_formula_error(self, "=DATEVALUE(TRUE)", "#VALUE!")
        assert_formula_error(self, "=DATEVALUE(A1)", "#VALUE!", cells={})

    def test_timevalue(self):
        self.assertEqual(eval_formula('=TIMEVALUE("00:00:00")'), 0.0)
        self.assertEqual(eval_formula('=TIMEVALUE("06:00")'), 0.25)
        self.assertEqual(eval_formula('=TIMEVALUE("12:00")'), 0.5)
        self.assertEqual(eval_formula('=TIMEVALUE("18:00:00")'), 0.75)
        self.assertEqual(eval_formula('=TIMEVALUE("24:00:00")'), 0.0)
        self.assertEqual(eval_formula('=TIMEVALUE("12:00 AM")'), 0.0)
        self.assertEqual(eval_formula('=TIMEVALUE("12:00 PM")'), 0.5)
        self.assertEqual(eval_formula('=TIMEVALUE("6:00 AM")'), 0.25)
        self.assertEqual(eval_formula('=TIMEVALUE("6:00 PM")'), 0.75)
        self.assertEqual(eval_formula('=TIMEVALUE("6:00pm")'), 0.75)
        self.assertEqual(eval_formula('=TIMEVALUE("6 PM")'), 0.75)
        assert_excel_close(self, eval_formula('=TIMEVALUE("2:24 AM")'), 0.1)
        assert_excel_close(self, eval_formula('=TIMEVALUE("2:30:45.5 PM")'), (14 * 3600 + 30 * 60 + 45.5) / 86400)
        # Combined datetime strings ignore date; date-only yields 0.0
        self.assertEqual(eval_formula('=TIMEVALUE("2024-03-15 18:00:00")'), 0.75)
        self.assertEqual(eval_formula('=TIMEVALUE("2024-03-15T06:00:00")'), 0.25)
        self.assertEqual(eval_formula('=TIMEVALUE("22-Aug-2011 6:00 AM")'), 0.25)
        self.assertEqual(eval_formula('=TIMEVALUE("3/15/2024 12:00 PM")'), 0.5)
        self.assertEqual(eval_formula('=TIMEVALUE("2024-03-15")'), 0.0)
        # Invalid time text and non-text inputs
        assert_formula_error(self, '=TIMEVALUE("13:00 PM")', "#VALUE!")
        assert_formula_error(self, '=TIMEVALUE("0:30 AM")', "#VALUE!")
        assert_formula_error(self, '=TIMEVALUE("25:00")', "#VALUE!")
        assert_formula_error(self, '=TIMEVALUE("12:60")', "#VALUE!")
        assert_formula_error(self, '=TIMEVALUE("12")', "#VALUE!")
        assert_formula_error(self, '=TIMEVALUE("")', "#VALUE!")
        assert_formula_error(self, "=TIMEVALUE(TIME(12,0,0))", "#VALUE!")
        assert_formula_error(self, "=TIMEVALUE(0.5)", "#VALUE!")
        assert_formula_error(self, "=TIMEVALUE(FALSE)", "#VALUE!")
        assert_formula_error(self, "=TIMEVALUE(A1)", "#VALUE!", cells={})

    def test_days(self):
        self.assertEqual(eval_formula("=DAYS(DATE(2024,3,15),DATE(2024,3,1))"), 14)
        self.assertEqual(eval_formula("=DAYS(DATE(2024,3,1),DATE(2024,3,15))"), -14)
        self.assertEqual(eval_formula("=DAYS(DATE(2024,3,15),DATE(2024,3,15))"), 0)
        self.assertEqual(eval_formula('=DAYS("2024-03-15","2024-03-01")'), 14)
        self.assertEqual(eval_formula("=DAYS(45366,45352)"), 14)
        # Real Gregorian calendar across 1900-02-28 -> 1900-03-01 (no fake Feb 29)
        self.assertEqual(eval_formula("=DAYS(DATE(1900,3,1),DATE(1900,2,28))"), 1)
        self.assertEqual(eval_formula("=DAYS(61,59)"), 1)
        assert_formula_error(self, "=DAYS(60,1)", "#NUM!")
        assert_formula_error(self, "=DAYS(-1,1)", "#NUM!")
        assert_formula_error(self, "=DAYS(TIME(12,0,0),DATE(2024,1,1))", "#VALUE!")

    def test_days360(self):
        self.assertEqual(eval_formula("=DAYS360(DATE(2011,1,1),DATE(2011,12,31))"), 360)
        self.assertEqual(eval_formula("=DAYS360(DATE(2011,1,1),DATE(2011,12,31),FALSE)"), 360)
        self.assertEqual(eval_formula("=DAYS360(DATE(2011,1,1),DATE(2011,12,31),TRUE)"), 359)
        self.assertEqual(eval_formula("=DAYS360(DATE(2011,1,1),DATE(2011,12,31),)"), 360)
        self.assertEqual(eval_formula('=DAYS360("1/30/2011","2/1/2011")'), 1)
        self.assertEqual(eval_formula('=DAYS360("2011-01-31","2011-02-28",FALSE)'), 28)
        self.assertEqual(eval_formula('=DAYS360("2011-02-28","2012-02-29",FALSE)'), 360)
        assert_formula_error(self, "=DAYS360(60,100)", "#NUM!")

    def test_datedif_all_six_units(self):
        # Standard multi-year span: 2020-01-15 to 2024-03-20
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"Y")'), 4)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"y")'), 4)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"M")'), 50)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"D")'), 1526)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"YM")'), 2)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"MD")'), 5)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"YD")'), 65)

        # Day-of-month rollover (d2 < d1)
        self.assertEqual(eval_formula('=DATEDIF("2024-01-20","2024-03-10","M")'), 1)
        self.assertEqual(eval_formula('=DATEDIF("2024-01-20","2024-03-10","MD")'), 19)
        self.assertEqual(eval_formula('=DATEDIF("2023-01-20","2023-03-10","MD")'), 18)
        self.assertEqual(eval_formula('=DATEDIF("2020-03-15","2024-01-10","Y")'), 3)
        self.assertEqual(eval_formula('=DATEDIF("2020-03-15","2024-01-10","YM")'), 9)

        # Leap-day boundaries
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,2,29),DATE(2021,2,28),"Y")'), 0)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,2,29),DATE(2021,2,28),"YD")'), 365)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,2,29),DATE(2021,3,1),"Y")'), 1)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,2,29),DATE(2021,3,1),"YD")'), 1)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2020,2,29),DATE(2024,2,29),"Y")'), 4)
        self.assertEqual(eval_formula('=DATEDIF(DATE(2024,1,31),DATE(2024,3,1),"MD")'), 1)

        # Equal dates -> 0 for all units
        for unit in ("Y", "M", "D", "MD", "YM", "YD"):
            self.assertEqual(eval_formula(f'=DATEDIF(DATE(2024,5,1),DATE(2024,5,1),"{unit}")'), 0)

        # Errors
        assert_formula_error(self, '=DATEDIF(DATE(2024,3,20),DATE(2024,3,19),"D")', "#NUM!")
        assert_formula_error(self, '=DATEDIF(DATE(2024,1,1),DATE(2024,3,1),"W")', "#NUM!")
        assert_formula_error(self, '=DATEDIF(DATE(2024,1,1),DATE(2024,3,1),"")', "#NUM!")
        assert_formula_error(self, "=DATEDIF(DATE(2024,1,1),DATE(2024,3,1),1)", "#NUM!")
        assert_formula_error(self, '=DATEDIF(60,100,"D")', "#NUM!")

    def test_edate_and_eomonth(self):
        res = eval_formula("=EDATE(DATE(2024,1,31),1)")
        self.assertIsInstance(res, Temporal)
        self.assertEqual(res.kind, "date")
        self.assertEqual(res, "2024-02-29")

        self.assertEqual(eval_formula("=EDATE(DATE(2023,1,31),1)"), "2023-02-28")
        self.assertEqual(eval_formula("=EDATE(DATE(2024,2,29),1)"), "2024-03-29")
        self.assertEqual(eval_formula("=EDATE(DATE(2024,3,31),-1)"), "2024-02-29")
        self.assertEqual(eval_formula("=EDATE(DATE(2024,1,15),1.9)"), "2024-02-15")
        self.assertEqual(eval_formula("=EDATE(DATE(2024,3,15),-1.9)"), "2024-02-15")
        self.assertEqual(eval_formula('=EDATE("2024-01-15",0)'), "2024-01-15")
        assert_formula_error(self, "=EDATE(60,1)", "#NUM!")
        assert_formula_error(self, "=EDATE(DATE(9999,12,1),1)", "#NUM!")

        eo = eval_formula("=EOMONTH(DATE(2024,1,15),1)")
        self.assertIsInstance(eo, Temporal)
        self.assertEqual(eo.kind, "date")
        self.assertEqual(eo, "2024-02-29")

        self.assertEqual(eval_formula("=EOMONTH(DATE(2023,1,15),1)"), "2023-02-28")
        self.assertEqual(eval_formula("=EOMONTH(DATE(2024,1,15),0)"), "2024-01-31")
        self.assertEqual(eval_formula("=EOMONTH(DATE(2024,3,15),-1)"), "2024-02-29")
        self.assertEqual(eval_formula("=EOMONTH(DATE(2024,1,15),2.8)"), "2024-03-31")
        assert_formula_error(self, "=EOMONTH(60,0)", "#NUM!")
        assert_formula_error(self, "=EOMONTH(DATE(9999,12,1),1)", "#NUM!")

    def test_weekday_all_return_types(self):
        # 2024-03-11 = Monday .. 2024-03-17 = Sunday
        expected = {
            1: [2, 3, 4, 5, 6, 7, 1],
            2: [1, 2, 3, 4, 5, 6, 7],
            3: [0, 1, 2, 3, 4, 5, 6],
            11: [1, 2, 3, 4, 5, 6, 7],
            12: [7, 1, 2, 3, 4, 5, 6],
            13: [6, 7, 1, 2, 3, 4, 5],
            14: [5, 6, 7, 1, 2, 3, 4],
            15: [4, 5, 6, 7, 1, 2, 3],
            16: [3, 4, 5, 6, 7, 1, 2],
            17: [2, 3, 4, 5, 6, 7, 1],
        }
        for rt, days_vals in expected.items():
            for idx, exp in enumerate(days_vals):
                day_num = 11 + idx
                self.assertEqual(
                    eval_formula(f"=WEEKDAY(DATE(2024,3,{day_num}),{rt})"),
                    exp,
                    f"day={day_num}, return_type={rt}",
                )
        # Default / omitted return_type == 1
        self.assertEqual(eval_formula("=WEEKDAY(DATE(2024,3,17))"), 1)
        self.assertEqual(eval_formula("=WEEKDAY(DATE(2024,3,17),)"), 1)
        self.assertEqual(eval_formula("=WEEKDAY(DATE(2024,3,15),2.9)"), 5)

        for bad in (0, 4, 10, 18, -1):
            assert_formula_error(self, f"=WEEKDAY(DATE(2024,3,15),{bad})", "#NUM!")
        assert_formula_error(self, "=WEEKDAY(60)", "#NUM!")

    def test_weeknum_and_isoweeknum(self):
        # Microsoft Excel reference examples for 2012-03-09
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9))"), 10)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9),1)"), 10)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9),)"), 10)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9),2)"), 11)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9),11)"), 11)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9),17)"), 10)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2012,3,9),21)"), 10)
        self.assertEqual(eval_formula("=ISOWEEKNUM(DATE(2012,3,9))"), 10)

        # All System 1 return types on 2024-01-07 (Sunday; Jan 1 2024 was Monday)
        # Week 1 contains Jan 1 (Mon).
        # Sun start (1, 17): Jan 1-6 = W1, Jan 7 = W2
        # Mon start (2, 11): Jan 1-7 = W1
        # Tue start (12): Jan 1 = W1, Jan 2-8 = W2
        # Wed start (13): Jan 1-2 = W1, Jan 3-9 = W2
        # Thu start (14): Jan 1-3 = W1, Jan 4-10 = W2
        # Fri start (15): Jan 1-4 = W1, Jan 5-11 = W2
        # Sat start (16): Jan 1-5 = W1, Jan 6-12 = W2
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2024,1,7),1)"), 2)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2024,1,7),17)"), 2)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2024,1,7),2)"), 1)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2024,1,7),11)"), 1)
        for rt in (12, 13, 14, 15, 16):
            self.assertEqual(eval_formula(f"=WEEKNUM(DATE(2024,1,7),{rt})"), 2)

        # ISO week year-boundary cases
        self.assertEqual(eval_formula("=ISOWEEKNUM(DATE(2023,1,1))"), 52)
        self.assertEqual(eval_formula("=WEEKNUM(DATE(2023,1,1),21)"), 52)
        self.assertEqual(eval_formula("=ISOWEEKNUM(DATE(2021,1,1))"), 53)
        self.assertEqual(eval_formula("=ISOWEEKNUM(DATE(2020,12,31))"), 53)
        self.assertEqual(eval_formula("=ISOWEEKNUM(DATE(2019,12,30))"), 1)

        for bad in (0, 3, 10, 18, 20, 22, -1):
            assert_formula_error(self, f"=WEEKNUM(DATE(2024,3,15),{bad})", "#NUM!")
        assert_formula_error(self, "=ISOWEEKNUM(60)", "#NUM!")

    def test_networkdays_and_intl(self):
        # Microsoft Excel reference examples
        cells = {
            "A1": Temporal("2012-10-01", "date"),
            "A2": Temporal("2013-03-01", "date"),
            "B1": Temporal("2012-11-22", "date"),
            "B2": Temporal("2012-12-04", "date"),
            "B3": Temporal("2013-01-21", "date"),
            "B4": None,  # blank skipped
            "B5": Temporal("2012-11-22", "date"),  # duplicate deduplicated
            "B6": Temporal("2012-11-24", "date"),  # Saturday: not double-subtracted
        }
        self.assertEqual(eval_formula("=NETWORKDAYS(A1,A2)", cells), 110)
        self.assertEqual(eval_formula("=NETWORKDAYS(A1,A2,B1)", cells), 109)
        self.assertEqual(eval_formula("=NETWORKDAYS(A1,A2,B1:B3)", cells), 107)
        self.assertEqual(eval_formula("=NETWORKDAYS(A1,A2,B1:B6)", cells), 107)
        self.assertEqual(eval_formula("=NETWORKDAYS(A2,A1,B1:B3)", cells), -107)
        self.assertEqual(eval_formula("=NETWORKDAYS(DATE(2024,3,16),DATE(2024,3,17))"), 0)
        self.assertEqual(eval_formula("=NETWORKDAYS(DATE(2024,3,15),DATE(2024,3,15))"), 1)
        self.assertEqual(eval_formula("=NETWORKDAYS(DATE(2024,3,15),DATE(2024,3,15),DATE(2024,3,15))"), 0)

        # Large span O(1) performance test
        self.assertGreater(eval_formula("=NETWORKDAYS(DATE(1900,1,1),DATE(9999,12,31))"), 2_000_000)

        # NETWORKDAYS.INTL across numeric codes 1..7 (2 weekend days -> 5 workdays/week)
        for code in range(1, 8):
            self.assertEqual(
                eval_formula(f"=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),{code})"),
                5,
                f"code={code}",
            )
        # Numeric codes 11..17 (1 weekend day -> 6 workdays/week)
        for code in range(11, 18):
            self.assertEqual(
                eval_formula(f"=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),{code})"),
                6,
                f"code={code}",
            )
        # Specific weekday exclusions verified on 1-day intervals (2024-03-11 = Mon .. 2024-03-17 = Sun)
        self.assertEqual(eval_formula("=NETWORKDAYS.INTL(DATE(2024,3,15),DATE(2024,3,16),7)"), 0)  # Fri+Sat
        self.assertEqual(eval_formula("=NETWORKDAYS.INTL(DATE(2024,3,17),DATE(2024,3,17),7)"), 1)  # Sun works
        # 7-char bitstrings (Mon..Sun)
        self.assertEqual(eval_formula('=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"0000011")'), 5)
        self.assertEqual(eval_formula('=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"0000000")'), 7)
        self.assertEqual(eval_formula('=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"1010101")'), 3)
        # Omitted weekend arg with holidays
        self.assertEqual(eval_formula("=NETWORKDAYS.INTL(A1,A2,,B1:B3)", cells), 107)

        # Error cases
        assert_formula_error(self, '=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"1111111")', "#VALUE!")
        assert_formula_error(self, '=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"000011")', "#VALUE!")
        assert_formula_error(self, '=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"0000012")', "#VALUE!")
        assert_formula_error(self, '=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),"1")', "#VALUE!")
        for bad_code in (0, 8, 9, 10, 18, -1):
            assert_formula_error(
                self, f"=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),{bad_code})", "#NUM!"
            )
        assert_formula_error(
            self, "=NETWORKDAYS(DATE(2024,3,11),DATE(2024,3,15),B1:B2)", "#DIV/0!",
            cells={"B1": Temporal("2024-03-12", "date"), "B2": "=1/0"},
        )
        assert_formula_error(
            self, "=NETWORKDAYS(DATE(2024,3,11),DATE(2024,3,15),B1)", "#VALUE!",
            cells={"B1": True},
        )

    def test_workday_and_intl(self):
        # Microsoft Excel reference examples
        cells = {
            "A1": Temporal("2008-10-01", "date"),
            "B1": Temporal("2008-11-26", "date"),
            "B2": Temporal("2008-12-04", "date"),
            "B3": Temporal("2009-01-21", "date"),
        }
        res = eval_formula("=WORKDAY(A1,151)", cells)
        self.assertIsInstance(res, Temporal)
        self.assertEqual(res.kind, "date")
        self.assertEqual(res, "2009-04-30")
        self.assertEqual(eval_formula("=WORKDAY(A1,151,B1:B3)", cells), "2009-05-05")

        # Zero days returns start_date unchanged even on weekend or holiday
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,16),0)"), "2024-03-16")
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,15),0,DATE(2024,3,15))"), "2024-03-15")

        # Negative days and fractional truncation
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,18),-1)"), "2024-03-15")
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,18),-1.9)"), "2024-03-15")
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,15),1.9)"), "2024-03-18")

        # Cascading consecutive holidays both forward and backward
        hol_cells = {
            "H1": Temporal("2024-03-18", "date"),
            "H2": Temporal("2024-03-19", "date"),
            "H3": Temporal("2024-03-20", "date"),
        }
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,15),1,H1:H3)", hol_cells), "2024-03-21")
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,21),-1,H1:H3)", hol_cells), "2024-03-15")

        # WORKDAY.INTL custom weekends & omitted weekend
        wi = eval_formula("=WORKDAY.INTL(DATE(2024,3,15),3,7)")
        self.assertIsInstance(wi, Temporal)
        self.assertEqual(wi.kind, "date")
        self.assertEqual(wi, "2024-03-19")
        self.assertEqual(eval_formula('=WORKDAY.INTL(DATE(2024,3,15),3,"0000000")'), "2024-03-18")
        self.assertEqual(eval_formula('=WORKDAY.INTL(DATE(2024,3,11),2,"0111111")'), "2024-03-25")
        self.assertEqual(eval_formula('=WORKDAY.INTL(DATE(2024,3,25),-2,"0111111")'), "2024-03-11")
        self.assertEqual(eval_formula("=WORKDAY.INTL(A1,151,,B1:B3)", cells), "2009-05-05")

        # Errors
        assert_formula_error(self, '=WORKDAY.INTL(DATE(2024,3,15),3,"1111111")', "#VALUE!")
        assert_formula_error(self, "=WORKDAY.INTL(DATE(2024,3,15),3,8)", "#NUM!")
        assert_formula_error(self, "=WORKDAY(DATE(9999,12,31),1)", "#NUM!")
        assert_formula_error(
            self, "=WORKDAY(A1,-1)", "#NUM!",
            cells={"A1": Temporal("0001-01-01", "date")},
        )
        assert_formula_error(self, "=WORKDAY(DATE(2024,1,1),1000000000000)", "#NUM!")
        assert_formula_error(self, "=WORKDAY(60,5)", "#NUM!")

        # Cross-check invariant: NETWORKDAYS.INTL(start, WORKDAY.INTL(start, n, wk, hols), wk, hols) == n + 1
        # when start itself is a working day and not a holiday.
        for wk in (1, 7, 11, '"0000000"', '"1010101"'):
            target = eval_formula(f"=WORKDAY.INTL(DATE(2024,3,12),10,{wk},H1:H3)", hol_cells)
            count = eval_formula(
                f"=NETWORKDAYS.INTL(DATE(2024,3,12),A1,{wk},H1:H3)",
                {**hol_cells, "A1": target},
            )
            self.assertEqual(count, 11, f"wk={wk}, target={target}")

        # 2D holiday range, union holiday range, and string scalar holiday
        grid_hols = {
            "B1": Temporal("2024-03-18", "date"),
            "C1": Temporal("2024-03-19", "date"),
            "B2": None,
            "C2": Temporal("2024-03-20", "date"),
        }
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,15),1,B1:C2)", grid_hols), "2024-03-21")
        self.assertEqual(eval_formula("=WORKDAY(DATE(2024,3,15),1,(B1:B2,C1:C2))", grid_hols), "2024-03-21")
        self.assertEqual(eval_formula('=WORKDAY(DATE(2024,3,15),1,"2024-03-18")'), "2024-03-19")

    def test_datetime_temporal_inputs_and_cell_refs(self):
        cells = {
            "A1": Temporal("2024-03-15T14:30:00", "datetime"),
            "A2": Temporal("2024-03-01T08:00:00", "datetime"),
            "B1": "2024-03-15",
            "B2": "18:00",
            "C1": Temporal("2024-03-15", "date"),
            "C2": Temporal("18:00:00", "time"),
        }
        self.assertEqual(eval_formula("=DAYS(A1,A2)", cells), 14)
        self.assertEqual(eval_formula('=DATEDIF(A2,A1,"D")', cells), 14)
        self.assertEqual(eval_formula("=WEEKDAY(A1)", cells), 6)
        self.assertEqual(eval_formula("=ISOWEEKNUM(A1)", cells), 11)
        self.assertEqual(eval_formula("=EDATE(A1,1)", cells), "2024-04-15")
        self.assertEqual(eval_formula("=EOMONTH(A1,0)", cells), "2024-03-31")
        self.assertEqual(eval_formula("=DATEVALUE(B1)", cells), 45366)
        self.assertEqual(eval_formula("=TIMEVALUE(B2)", cells), 0.75)
        assert_formula_error(self, "=DATEVALUE(C1)", "#VALUE!", cells)
        assert_formula_error(self, "=TIMEVALUE(C2)", "#VALUE!", cells)
        assert_formula_error(self, "=EDATE(DATE(2024,1,1),1000000)", "#NUM!")
        assert_formula_error(self, "=EOMONTH(DATE(2024,1,1),-1000000)", "#NUM!")
        assert_formula_error(self, "=DAYS(1/0,DATE(2024,1,1))", "#DIV/0!")

    def test_yearfrac_formula(self):
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30))"), 209 / 360)
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30),)"), 209 / 360)
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30),0)"), 209 / 360)
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30),1)"), 211 / 366)
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30),2)"), 211 / 360)
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30),3)"), 211 / 365)
        assert_excel_close(self, eval_formula("=YEARFRAC(DATE(2012,1,1),DATE(2012,7,30),4)"), 209 / 360)
        # Symmetry & truncation of fractional basis
        self.assertEqual(
            eval_formula("=YEARFRAC(DATE(2024,7,1),DATE(2024,1,1),0)"),
            eval_formula("=YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),0)"),
        )
        self.assertEqual(eval_formula("=YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),0.9)"), 0.5)
        self.assertEqual(eval_formula('=YEARFRAC("2024-01-01","2024-07-01",0)'), 0.5)

        assert_formula_error(self, "=YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),-1)", "#NUM!")
        assert_formula_error(self, "=YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),5)", "#NUM!")
        assert_formula_error(self, "=YEARFRAC(60,100,0)", "#NUM!")


if __name__ == "__main__":
    unittest.main()
