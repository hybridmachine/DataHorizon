# SPDX-License-Identifier: GPL-3.0-only
"""Unit and integration tests for Phase 5B fixed-income, coupon, French depreciation & T-bill functions."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import CATALOG, REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import assert_excel_close, assert_formula_error, eval_formula, verify_module_catalog

load_module("fn_fin_bonds")

EXPECTED_FUNCTIONS = frozenset((
    "ACCRINT",
    "ACCRINTM",
    "AMORDEGRC",
    "AMORLINC",
    "COUPDAYBS",
    "COUPDAYS",
    "COUPDAYSNC",
    "COUPNCD",
    "COUPNUM",
    "COUPPCD",
    "DISC",
    "DURATION",
    "INTRATE",
    "MDURATION",
    "ODDFPRICE",
    "ODDFYIELD",
    "ODDLPRICE",
    "ODDLYIELD",
    "PRICE",
    "PRICEDISC",
    "PRICEMAT",
    "RECEIVED",
    "TBILLEQ",
    "TBILLPRICE",
    "TBILLYIELD",
    "YIELD",
    "YIELDDISC",
    "YIELDMAT",
))


class FinBondsRegistrationAndCatalogTests(unittest.TestCase):
    def test_all_28_functions_registered_in_financial_category(self):
        mod = load_module("fn_fin_bonds")
        registered = {
            name for name, spec in REGISTRY.items() if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(len(registered), 28)
        self.assertEqual(registered, EXPECTED_FUNCTIONS)
        for name in EXPECTED_FUNCTIONS:
            self.assertEqual(REGISTRY[name].category, "Financial")
            self.assertEqual(CATALOG[name]["category"], "Financial")

    def test_catalog_examples_pass_workbook_and_exact_equality(self):
        verify_module_catalog(self, "fn_fin_bonds")
        # Also verify exact assertEqual matching tests/test_function_catalog.py.
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for name in sorted(EXPECTED_FUNCTIONS):
                for example in CATALOG[name]["examples"]:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"exact-{idx}",
                            "expected_state": book.state(),
                            "cells": [*example.get("inputs", []), {"row": 1, "col": 1, "source": example["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{name}: {example['formula']}")


class CouponScheduleTests(unittest.TestCase):
    def test_excel_doc_examples_all_bases(self):
        # Settlement 2011-01-25, Maturity 2012-11-15, Frequency 2
        pcd = eval_formula("=COUPPCD(DATE(2011,1,25),DATE(2012,11,15),2,1)")
        ncd = eval_formula("=COUPNCD(DATE(2011,1,25),DATE(2012,11,15),2,1)")
        self.assertIsInstance(pcd, Temporal)
        self.assertEqual(pcd.kind, "date")
        self.assertEqual(str(pcd), "2010-11-15")
        self.assertIsInstance(ncd, Temporal)
        self.assertEqual(ncd.kind, "date")
        self.assertEqual(str(ncd), "2011-05-15")
        self.assertEqual(eval_formula("=COUPNUM(DATE(2011,1,25),DATE(2012,11,15),2,1)"), 4)

        # Basis 0 (US 30/360)
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2,0)"), 70)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2,0)"), 180)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2,0)"), 110)
        # Omitted basis defaults to 0
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2)"), 70)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2)"), 180)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2)"), 110)

        # Basis 1 (Actual/Actual)
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2,1)"), 71)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2,1)"), 181)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2,1)"), 110)

        # Basis 2 (Actual/360)
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2,2)"), 71)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2,2)"), 180)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2,2)"), 110)

        # Basis 3 (Actual/365)
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2,3)"), 71)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2,3)"), 182.5)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2,3)"), 110)

        # Basis 4 (Euro 30E/360)
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2,4)"), 70)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2,4)"), 180)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2,4)"), 110)

    def test_eom_preservation_and_frequencies(self):
        # Maturity on EOM Aug 31, 2024 (leap year) -> previous coupon Feb 29, 2024
        self.assertEqual(str(eval_formula("=COUPPCD(DATE(2024,3,15),DATE(2024,8,31),2,1)")), "2024-02-29")
        self.assertEqual(str(eval_formula("=COUPNCD(DATE(2024,3,15),DATE(2024,8,31),2,1)")), "2024-08-31")
        # Settlement Feb 28 < Feb 29 -> PCD is 2023-08-31, NCD is 2024-02-29, NUM is 2
        self.assertEqual(str(eval_formula("=COUPPCD(DATE(2024,2,28),DATE(2024,8,31),2,1)")), "2023-08-31")
        self.assertEqual(str(eval_formula("=COUPNCD(DATE(2024,2,28),DATE(2024,8,31),2,1)")), "2024-02-29")
        self.assertEqual(eval_formula("=COUPNUM(DATE(2024,2,28),DATE(2024,8,31),2,1)"), 2)

        # Maturity on EOM Feb 28, 2023 (non-leap) -> preserves EOM to Aug 31, 2022
        self.assertEqual(str(eval_formula("=COUPPCD(DATE(2022,10,1),DATE(2023,2,28),2,1)")), "2022-08-31")
        self.assertEqual(str(eval_formula("=COUPNCD(DATE(2022,10,1),DATE(2023,2,28),2,1)")), "2023-02-28")

        # Maturity on NON-EOM Feb 28, 2024 (leap year) -> stays on day 28 (Aug 28, 2023)
        self.assertEqual(str(eval_formula("=COUPPCD(DATE(2023,10,1),DATE(2024,2,28),2,1)")), "2023-08-28")

        # Settlement exactly on coupon date
        self.assertEqual(str(eval_formula("=COUPPCD(DATE(2011,5,15),DATE(2012,11,15),2,1)")), "2011-05-15")
        self.assertEqual(str(eval_formula("=COUPNCD(DATE(2011,5,15),DATE(2012,11,15),2,1)")), "2011-11-15")
        self.assertEqual(eval_formula("=COUPNUM(DATE(2011,5,15),DATE(2012,11,15),2,1)"), 3)
        self.assertEqual(eval_formula("=COUPDAYBS(DATE(2011,5,15),DATE(2012,11,15),2,1)"), 0)
        self.assertEqual(eval_formula("=COUPDAYSNC(DATE(2011,5,15),DATE(2012,11,15),2,1)"), 184)

        # Annual (freq=1) & quarterly (freq=4)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2024,4,1),DATE(2026,12,31),4,3)"), 91.25)
        self.assertEqual(eval_formula("=COUPDAYS(DATE(2024,4,1),DATE(2026,12,31),1,0)"), 360)
        self.assertEqual(eval_formula("=COUPNUM(DATE(2024,4,1),DATE(2026,12,31),4,0)"), 11)

        # Basis 0 & 4 consistency: COUPDAYBS + COUPDAYSNC == COUPDAYS on Feb-ending period
        for basis in (0, 4):
            a = eval_formula(f"=COUPDAYBS(DATE(2009,2,27),DATE(2009,2,28),2,{basis})")
            e = eval_formula(f"=COUPDAYS(DATE(2009,2,27),DATE(2009,2,28),2,{basis})")
            dsc = eval_formula(f"=COUPDAYSNC(DATE(2009,2,27),DATE(2009,2,28),2,{basis})")
            self.assertEqual(a + dsc, e)

    def test_coupon_errors_and_truncation(self):
        # Fractional frequency/basis truncated toward zero
        self.assertEqual(eval_formula("=COUPNUM(DATE(2011,1,25),DATE(2012,11,15),2.9,1.8)"), 4)
        # Invariant date strings accepted
        self.assertEqual(eval_formula('=COUPNUM("2011-01-25","2012-11-15",2,1)'), 4)

        for fn in ("COUPPCD", "COUPNCD", "COUPNUM", "COUPDAYS", "COUPDAYBS", "COUPDAYSNC"):
            assert_formula_error(self, f"={fn}(DATE(2012,11,15),DATE(2012,11,15),2,0)", "#NUM!")
            assert_formula_error(self, f"={fn}(DATE(2013,1,1),DATE(2012,11,15),2,0)", "#NUM!")
            assert_formula_error(self, f"={fn}(DATE(2011,1,25),DATE(2012,11,15),3,0)", "#NUM!")
            assert_formula_error(self, f"={fn}(DATE(2011,1,25),DATE(2012,11,15),2,-1)", "#NUM!")
            assert_formula_error(self, f"={fn}(DATE(2011,1,25),DATE(2012,11,15),2,5)", "#NUM!")
            assert_formula_error(self, f"={fn}(60,DATE(2012,11,15),2,0)", "#NUM!")


class PriceYieldDurationTests(unittest.TestCase):
    def test_price_and_yield_excel_examples(self):
        # Microsoft PRICE example
        pr = eval_formula("=PRICE(DATE(2008,2,15),DATE(2017,11,15),0.0575,0.065,100,2,0)")
        assert_excel_close(self, pr, 94.63436162132213, tier=1)

        # Microsoft YIELD example (verify exact root via residual and published 6.50% value)
        yld = eval_formula("=YIELD(DATE(2008,2,15),DATE(2016,11,15),0.0575,95.04287,100,2,0)")
        assert_excel_close(self, yld, 0.06500000688074739, tier=1)
        assert_excel_close(
            self,
            eval_formula(f"=PRICE(DATE(2008,2,15),DATE(2016,11,15),0.0575,{yld!r},100,2,0)"),
            95.04287,
            tier=1,
        )

        # Exact round-trip PRICE -> YIELD
        rt_yld = eval_formula(f"=YIELD(DATE(2008,2,15),DATE(2017,11,15),0.0575,{pr!r},100,2,0)")
        assert_excel_close(self, rt_yld, 0.065, tier=1)

    def test_price_and_yield_single_coupon_closed_form(self):
        # N == 1 (settlement 2024-03-15, maturity 2024-05-15, freq=2 -> 1 coupon remaining)
        for basis in range(5):
            pr = eval_formula(f"=PRICE(DATE(2024,3,15),DATE(2024,5,15),0.06,0.08,100,2,{basis})")
            yld = eval_formula(f"=YIELD(DATE(2024,3,15),DATE(2024,5,15),0.06,{pr!r},100,2,{basis})")
            assert_excel_close(self, yld, 0.08, tier=1, msg=f"single-coupon basis={basis}")

        # Verify simple-interest formula explicitly on basis 0:
        # pcd=2023-11-15, settlement=2024-03-15 (A=120), ncd=2024-05-15 (DSC=60, E=180)
        # T1 = 100 + 3 = 103, T2 = 1 + (60/180)*(0.08/2) = 1 + 0.04/3, T3 = 3 * (120/180) = 2
        expected = 103.0 / (1.0 + 0.04 / 3.0) - 2.0
        assert_excel_close(
            self,
            eval_formula("=PRICE(DATE(2024,3,15),DATE(2024,5,15),0.06,0.08,100,2,0)"),
            expected,
            tier=1,
        )

    def test_price_and_yield_edge_cases_and_roundtrips(self):
        # Par bond on coupon date: rate == yld -> PRICE == 100
        assert_excel_close(
            self,
            eval_formula("=PRICE(DATE(2020,5,15),DATE(2030,5,15),0.05,0.05,100,2,0)"),
            100.0,
            tier=1,
        )
        # Zero-coupon bond, zero yield, high yield, all frequencies & bases
        for freq in (1, 2, 4):
            for basis in (0, 1, 2, 3, 4):
                for rate, target_y in ((0.0, 0.07), (0.04, 0.0), (0.05, 0.35), (0.08, 0.0001)):
                    pr = eval_formula(
                        f"=PRICE(DATE(2020,3,10),DATE(2028,9,15),{rate},{target_y},100,{freq},{basis})"
                    )
                    yld = eval_formula(
                        f"=YIELD(DATE(2020,3,10),DATE(2028,9,15),{rate},{pr!r},100,{freq},{basis})"
                    )
                    assert_excel_close(
                        self,
                        yld,
                        target_y,
                        tier=2,
                        msg=f"freq={freq} basis={basis} rate={rate} y={target_y}",
                    )

        # Negative yield in YIELD (multi-coupon & single-coupon when pr > total undiscounted cashflows)
        neg_y = eval_formula("=YIELD(DATE(2020,1,1),DATE(2025,1,1),0.02,120,100,2,0)")
        self.assertLess(neg_y, 0.0)
        neg_y1 = eval_formula("=YIELD(DATE(2024,10,1),DATE(2025,1,1),0.02,105,100,2,0)")
        self.assertLess(neg_y1, 0.0)

        # Very long horizon (N > 4000 exercises closed-form geometric series path)
        long_pr = eval_formula("=PRICE(DATE(2020,1,1),DATE(3100,1,1),0.06,0.06,100,4,0)")
        assert_excel_close(self, long_pr, 100.0, tier=1)
        long_yld = eval_formula("=YIELD(DATE(2020,1,1),DATE(3100,1,1),0.06,80,100,4,0)")
        assert_excel_close(self, long_yld, 0.075, tier=2)

    def test_price_and_yield_errors(self):
        assert_formula_error(self, "=PRICE(DATE(2020,1,1),DATE(2020,1,1),0.05,0.05,100,2,0)", "#NUM!")
        assert_formula_error(self, "=PRICE(DATE(2020,1,1),DATE(2025,1,1),-0.01,0.05,100,2,0)", "#NUM!")
        assert_formula_error(self, "=PRICE(DATE(2020,1,1),DATE(2025,1,1),0.05,-0.01,100,2,0)", "#NUM!")
        assert_formula_error(self, "=PRICE(DATE(2020,1,1),DATE(2025,1,1),0.05,0.05,0,2,0)", "#NUM!")
        assert_formula_error(self, "=YIELD(DATE(2020,1,1),DATE(2025,1,1),-0.01,100,100,2,0)", "#NUM!")
        assert_formula_error(self, "=YIELD(DATE(2020,1,1),DATE(2025,1,1),0.05,0,100,2,0)", "#NUM!")
        assert_formula_error(self, "=YIELD(DATE(2020,1,1),DATE(2025,1,1),0.05,100,0,2,0)", "#NUM!")

    def test_duration_and_mduration(self):
        # Microsoft DURATION example
        dur = eval_formula("=DURATION(DATE(2018,7,1),DATE(2048,1,1),0.08,0.09,2,1)")
        assert_excel_close(self, dur, 10.919145281591926, tier=1)

        # Microsoft MDURATION example
        mdur = eval_formula("=MDURATION(DATE(2008,1,1),DATE(2016,1,1),0.08,0.09,2,1)")
        assert_excel_close(self, mdur, 5.735669813918838, tier=1)

        # Identity: MDURATION == DURATION / (1 + yld / freq)
        dur2 = eval_formula("=DURATION(DATE(2008,1,1),DATE(2016,1,1),0.08,0.09,2,1)")
        assert_excel_close(self, mdur, dur2 / (1.0 + 0.09 / 2.0), tier=1)

        # Zero-coupon bond: Macaulay duration equals exact years to maturity
        assert_excel_close(
            self,
            eval_formula("=DURATION(DATE(2020,1,1),DATE(2025,1,1),0,0.06,2,0)"),
            5.0,
            tier=1,
        )
        # Single-coupon bond duration equals d / freq
        assert_excel_close(
            self,
            eval_formula("=DURATION(DATE(2024,3,15),DATE(2024,5,15),0.06,0.08,2,0)"),
            (60.0 / 180.0) / 2.0,
            tier=1,
        )

        # Numerical verification: MDURATION == -(d(dirty_price)/dyld) / dirty_price
        h = 1e-6
        p_mid = eval_formula("=PRICE(DATE(2020,4,1),DATE(2030,1,1),0.06,0.05,100,2,0)")
        a_days = eval_formula("=COUPDAYBS(DATE(2020,4,1),DATE(2030,1,1),2,0)")
        e_days = eval_formula("=COUPDAYS(DATE(2020,4,1),DATE(2030,1,1),2,0)")
        dirty = p_mid + 3.0 * (a_days / e_days)
        p_up = eval_formula(f"=PRICE(DATE(2020,4,1),DATE(2030,1,1),0.06,{0.05 + h},100,2,0)")
        p_dn = eval_formula(f"=PRICE(DATE(2020,4,1),DATE(2030,1,1),0.06,{0.05 - h},100,2,0)")
        mdur_num = -((p_up - p_dn) / (2.0 * h)) / dirty
        mdur_fn = eval_formula("=MDURATION(DATE(2020,4,1),DATE(2030,1,1),0.06,0.05,2,0)")
        self.assertAlmostEqual(mdur_fn, mdur_num, places=7)

        # Errors
        assert_formula_error(self, "=DURATION(DATE(2025,1,1),DATE(2025,1,1),0.05,0.05,2,0)", "#NUM!")
        assert_formula_error(self, "=DURATION(DATE(2020,1,1),DATE(2025,1,1),-0.01,0.05,2,0)", "#NUM!")
        assert_formula_error(self, "=MDURATION(DATE(2020,1,1),DATE(2025,1,1),0.05,-0.01,2,0)", "#NUM!")


class AccruedInterestTests(unittest.TestCase):
    def test_accrint_excel_examples_and_calc_method(self):
        # Three official Microsoft ACCRINT examples (basis 0)
        assert_excel_close(
            self,
            eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,0)"),
            1000 * 0.1 * 60 / 360,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=ACCRINT(DATE(2008,3,5),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,0)"),
            1000 * 0.1 * 56 / 360,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=ACCRINT(DATE(2008,4,5),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,0)"),
            1000 * 0.1 * 26 / 360,
            tier=1,
        )

        # Omitted par defaults to 1000
        assert_excel_close(
            self,
            eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0.1,,2,0)"),
            1000 * 0.1 * 60 / 360,
            tier=1,
        )

        # Basis 1 quasi-coupon period [2008-02-29, 2008-08-31] has NL = 184, A = 61
        assert_excel_close(
            self,
            eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,1)"),
            1000 * (0.1 / 2.0) * (61.0 / 184.0),
            tier=1,
        )

        # calc_method TRUE vs FALSE when settlement > first_interest
        acc_true = eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,10,1),0.1,1000,2,0,TRUE)")
        acc_false = eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,10,1),0.1,1000,2,0,FALSE)")
        assert_excel_close(self, acc_true, 1000 * 0.1 * 210 / 360, tier=1)
        assert_excel_close(self, acc_false, 1000 * 0.1 * 31 / 360, tier=1)

        # Basis 1 across two quasi-coupon periods with calc_method TRUE vs FALSE
        acc_b1_true = eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,10,1),0.1,1000,2,1,TRUE)")
        acc_b1_false = eval_formula("=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,10,1),0.1,1000,2,1,FALSE)")
        # Period 1 [2008-02-29, 2008-08-31]: NL=184, overlap [Mar 1, Aug 31]=183
        # Period 2 [2008-08-31, 2009-02-28]: NL=181, overlap [Aug 31, Oct 1]=31
        assert_excel_close(self, acc_b1_true, 50.0 * (183.0 / 184.0 + 31.0 / 181.0), tier=1)
        assert_excel_close(self, acc_b1_false, 50.0 * (31.0 / 181.0), tier=1)

        # Errors
        assert_formula_error(self, "=ACCRINT(DATE(2008,5,1),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,0)", "#NUM!")
        assert_formula_error(self, "=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0,1000,2,0)", "#NUM!")
        assert_formula_error(self, "=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0.1,0,2,0)", "#NUM!")
        assert_formula_error(self, "=ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,3,0)", "#NUM!")

    def test_accrintm_excel_example_and_errors(self):
        assert_excel_close(
            self,
            eval_formula("=ACCRINTM(DATE(2008,4,1),DATE(2008,6,15),0.1,1000,3)"),
            1000 * 0.1 * 75 / 365,
            tier=1,
        )
        # Omitted par defaults to 1000 and basis defaults to 0
        assert_excel_close(
            self,
            eval_formula("=ACCRINTM(DATE(2008,4,1),DATE(2008,6,15),0.1)"),
            1000 * 0.1 * 74 / 360,
            tier=1,
        )
        assert_formula_error(self, "=ACCRINTM(DATE(2008,6,15),DATE(2008,6,15),0.1,1000,3)", "#NUM!")
        assert_formula_error(self, "=ACCRINTM(DATE(2008,4,1),DATE(2008,6,15),0,1000,3)", "#NUM!")
        assert_formula_error(self, "=ACCRINTM(DATE(2008,4,1),DATE(2008,6,15),0.1,-100,3)", "#NUM!")


class DiscountAndMaturitySecurityTests(unittest.TestCase):
    def test_disc_pricedisc_yielddisc_intrate_received(self):
        # Official Microsoft examples
        assert_excel_close(
            self,
            eval_formula("=DISC(DATE(2007,1,25),DATE(2007,6,15),97.975,100,2)"),
            0.05170212765957447,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=PRICEDISC(DATE(2008,2,16),DATE(2008,3,1),0.0525,100,2)"),
            99.79583333333333,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=YIELDDISC(DATE(2008,2,16),DATE(2008,3,1),99.795,100,2)"),
            0.05282257198685876,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=INTRATE(DATE(2008,2,15),DATE(2008,5,15),1000000,1014420,2)"),
            0.05768,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=RECEIVED(DATE(2008,2,15),DATE(2008,5,15),1000000,0.0575,2)"),
            1014584.654407102,
            tier=1,
        )

        # Round-trip identities across all 5 bases
        for basis in range(5):
            pr = eval_formula(f"=PRICEDISC(DATE(2024,1,15),DATE(2024,7,15),0.06,100,{basis})")
            disc = eval_formula(f"=DISC(DATE(2024,1,15),DATE(2024,7,15),{pr!r},100,{basis})")
            assert_excel_close(self, disc, 0.06, tier=1, msg=f"DISC/PRICEDISC basis={basis}")

            rec = eval_formula(f"=RECEIVED(DATE(2024,1,15),DATE(2024,7,15),1000,0.06,{basis})")
            y_d = eval_formula(f"=YIELDDISC(DATE(2024,1,15),DATE(2024,7,15),1000,{rec!r},{basis})")
            ir = eval_formula(f"=INTRATE(DATE(2024,1,15),DATE(2024,7,15),1000,{rec!r},{basis})")
            assert_excel_close(self, y_d, ir, tier=1, msg=f"YIELDDISC==INTRATE basis={basis}")

        # Error checks
        assert_formula_error(self, "=DISC(DATE(2008,3,1),DATE(2008,3,1),99,100,0)", "#NUM!")
        assert_formula_error(self, "=PRICEDISC(DATE(2008,2,16),DATE(2008,3,1),0,100,2)", "#NUM!")
        assert_formula_error(self, "=YIELDDISC(DATE(2008,2,16),DATE(2008,3,1),0,100,2)", "#NUM!")
        assert_formula_error(self, "=INTRATE(DATE(2008,2,15),DATE(2008,5,15),-1,1000,2)", "#NUM!")
        assert_formula_error(self, "=RECEIVED(DATE(2008,2,15),DATE(2008,5,15),1000,0,2)", "#NUM!")
        assert_formula_error(self, "=RECEIVED(DATE(2008,1,1),DATE(2009,1,1),1000,1.0,0)", "#DIV/0!")
        assert_formula_error(self, "=RECEIVED(DATE(2008,1,1),DATE(2009,1,1),1000,1.5,0)", "#NUM!")

    def test_pricemat_and_yieldmat(self):
        # Official Microsoft examples
        assert_excel_close(
            self,
            eval_formula("=PRICEMAT(DATE(2008,2,15),DATE(2008,4,13),DATE(2007,11,11),0.061,0.061,0)"),
            99.98449887555694,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=YIELDMAT(DATE(2008,3,15),DATE(2008,11,3),DATE(2007,11,8),0.0625,100.0123,0)"),
            0.060954333691538576,
            tier=1,
        )

        # Round-trip PRICEMAT <-> YIELDMAT across all bases
        for basis in range(5):
            pr = eval_formula(
                f"=PRICEMAT(DATE(2024,3,15),DATE(2024,11,15),DATE(2023,11,15),0.055,0.062,{basis})"
            )
            yld = eval_formula(
                f"=YIELDMAT(DATE(2024,3,15),DATE(2024,11,15),DATE(2023,11,15),0.055,{pr!r},{basis})"
            )
            assert_excel_close(self, yld, 0.062, tier=1, msg=f"PRICEMAT/YIELDMAT basis={basis}")

        # Settlement == issue is valid
        pr0 = eval_formula("=PRICEMAT(DATE(2024,1,1),DATE(2025,1,1),DATE(2024,1,1),0.05,0.05,0)")
        assert_excel_close(self, pr0, 100.0, tier=1)

        # Errors
        assert_formula_error(self, "=PRICEMAT(DATE(2023,10,1),DATE(2024,11,15),DATE(2023,11,15),0.05,0.05,0)", "#NUM!")
        assert_formula_error(self, "=YIELDMAT(DATE(2024,11,15),DATE(2024,11,15),DATE(2023,11,15),0.05,100,0)", "#NUM!")
        assert_formula_error(self, "=PRICEMAT(DATE(2024,3,15),DATE(2024,11,15),DATE(2023,11,15),-0.01,0.05,0)", "#NUM!")
        assert_formula_error(self, "=YIELDMAT(DATE(2024,3,15),DATE(2024,11,15),DATE(2023,11,15),0.05,0,0)", "#NUM!")


class TreasuryBillTests(unittest.TestCase):
    def test_tbill_excel_examples_and_long_maturity_quadratic(self):
        # Official Microsoft examples (DSM = 62 <= 182)
        assert_excel_close(
            self,
            eval_formula("=TBILLPRICE(DATE(2008,3,31),DATE(2008,6,1),0.09)"),
            98.45,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=TBILLYIELD(DATE(2008,3,31),DATE(2008,6,1),98.45)"),
            0.09141696292534281,
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=TBILLEQ(DATE(2008,3,31),DATE(2008,6,1),0.0914)"),
            0.09415149356594302,
            tier=1,
        )

        # Boundary DSM == 182 (linear) vs DSM == 183 (quadratic)
        eq182 = eval_formula("=TBILLEQ(DATE(2023,1,1),DATE(2023,7,2),0.05)")
        assert_excel_close(self, eq182, (365.0 * 0.05) / (360.0 - 0.05 * 182), tier=1)

        # DSM == 183, 275, 365: verify exact quadratic equation 1/P == 1 + t*y + (t - 0.5)*y^2 / 2
        for end_date, dsm in (("DATE(2023,7,3)", 183), ("DATE(2023,10,3)", 275), ("DATE(2024,1,1)", 365)):
            disc = 0.05
            y = eval_formula(f"=TBILLEQ(DATE(2023,1,1),{end_date},{disc})")
            p = 1.0 - disc * dsm / 360.0
            t = dsm / 365.0
            lhs = 1.0 + t * y + 0.5 * (t - 0.5) * y * y
            assert_excel_close(self, lhs, 1.0 / p, tier=1, msg=f"TBILLEQ quadratic dsm={dsm}")

        # At DSM == 365, (1 + y/2)^2 == 1/P
        y365 = eval_formula("=TBILLEQ(DATE(2023,1,1),DATE(2024,1,1),0.06)")
        p365 = 1.0 - 0.06 * 365.0 / 360.0
        assert_excel_close(self, (1.0 + y365 / 2.0) ** 2, 1.0 / p365, tier=1)

    def test_tbill_errors(self):
        # > 365 days (366 days in leap year 2024) -> #NUM!
        for expr in (
            "=TBILLPRICE(DATE(2024,1,1),DATE(2025,1,1),0.05)",
            "=TBILLYIELD(DATE(2024,1,1),DATE(2025,1,1),95)",
            "=TBILLEQ(DATE(2024,1,1),DATE(2025,1,1),0.05)",
            "=TBILLPRICE(DATE(2024,1,1),DATE(2024,1,1),0.05)",
            "=TBILLPRICE(DATE(2024,1,1),DATE(2024,6,1),0)",
            "=TBILLYIELD(DATE(2024,1,1),DATE(2024,6,1),0)",
            "=TBILLEQ(DATE(2024,1,1),DATE(2024,6,1),-0.01)",
            "=TBILLEQ(DATE(2023,1,1),DATE(2024,1,1),1.0)",
        ):
            assert_formula_error(self, expr, "#NUM!")


class FrenchDepreciationTests(unittest.TestCase):
    def test_amorlinc_full_schedule_and_errors(self):
        # Official Microsoft example: period 1 -> 360
        assert_excel_close(
            self,
            eval_formula("=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),300,1,0.15,1)"),
            360.0,
            tier=1,
        )
        # Sum across periods 0..6 equals cost - salvage = 2100, period 7 -> 0
        deps = [
            eval_formula(f"=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),300,{p},0.15,1)")
            for p in range(8)
        ]
        assert_excel_close(self, deps[0], 2400 * 0.15 * 134 / 366, tier=1)
        assert_excel_close(self, sum(deps[:7]), 2100.0, tier=1)
        self.assertEqual(deps[7], 0.0)

        # date_purchased == first_period -> period 0 is 0
        self.assertEqual(eval_formula("=AMORLINC(2400,DATE(2008,12,31),DATE(2008,12,31),300,0,0.15,1)"), 0.0)
        # cost == salvage -> 0
        self.assertEqual(eval_formula("=AMORLINC(300,DATE(2008,8,19),DATE(2008,12,31),300,1,0.15,1)"), 0.0)

        # Basis 2 rejected; bases 0, 1, 3, 4 accepted
        assert_formula_error(self, "=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),300,1,0.15,2)", "#NUM!")
        for basis in (0, 1, 3, 4):
            self.assertGreater(
                eval_formula(f"=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),300,0,0.15,{basis})"),
                0.0,
            )

        assert_formula_error(self, "=AMORLINC(0,DATE(2008,8,19),DATE(2008,12,31),0,1,0.15,1)", "#NUM!")
        assert_formula_error(self, "=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),2500,1,0.15,1)", "#NUM!")
        assert_formula_error(self, "=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),300,-1,0.15,1)", "#NUM!")
        assert_formula_error(self, "=AMORLINC(2400,DATE(2009,1,1),DATE(2008,12,31),300,1,0.15,1)", "#NUM!")

    def test_amordegrc_full_schedule_and_coefficient_tiers(self):
        # Official Microsoft example: period 1 -> 776, full schedule periods 0..7
        expected = [330, 776, 485, 303, 190, 158, 158, 0]
        for p, exp in enumerate(expected):
            actual = eval_formula(f"=AMORDEGRC(2400,DATE(2008,8,19),DATE(2008,12,31),300,{p},0.15,1)")
            self.assertEqual(actual, exp, f"AMORDEGRC period {p}")

        # Verify all 4 coefficient tiers (life <3 -> 1.0, 3..4 -> 1.5, 5..6 -> 2.0, >6 -> 2.5)
        # With date_purchased == first_period (period 0 = 0), period 1 = round(cost * rate * coeff)
        self.assertEqual(
            eval_formula("=AMORDEGRC(1000,DATE(2020,12,31),DATE(2020,12,31),0,1,0.5,1)"),
            500,  # life=2 < 3 -> coeff=1.0 -> 1000*0.5*1.0
        )
        self.assertEqual(
            eval_formula("=AMORDEGRC(1000,DATE(2020,12,31),DATE(2020,12,31),0,1,0.25,1)"),
            375,  # life=4 in 3..4 -> coeff=1.5 -> 1000*0.25*1.5
        )
        self.assertEqual(
            eval_formula("=AMORDEGRC(1000,DATE(2020,12,31),DATE(2020,12,31),0,1,0.2,1)"),
            400,  # life=5 in 5..6 -> coeff=2.0 -> 1000*0.2*2.0
        )
        self.assertEqual(
            eval_formula("=AMORDEGRC(1000,DATE(2020,12,31),DATE(2020,12,31),0,1,0.1,1)"),
            250,  # life=10 > 6 -> coeff=2.5 -> 1000*0.1*2.5
        )

        # Basis 2 rejected
        assert_formula_error(self, "=AMORDEGRC(2400,DATE(2008,8,19),DATE(2008,12,31),300,1,0.15,2)", "#NUM!")


class OddFirstAndOddLastTests(unittest.TestCase):
    def test_oddfprice_and_oddfyield_short_and_long(self):
        # Official Microsoft ODDFPRICE example (short first coupon)
        pr = eval_formula(
            "=ODDFPRICE(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,0.0625,100,2,1)"
        )
        assert_excel_close(self, pr, 113.59771747407877, tier=1)

        # Round-trip ODDFYIELD on short first coupon
        yld_rt = eval_formula(
            f"=ODDFYIELD(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,{pr!r},100,2,1)"
        )
        assert_excel_close(self, yld_rt, 0.0625, tier=1)

        # Official Microsoft ODDFYIELD example
        yld_doc = eval_formula(
            "=ODDFYIELD(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0575,84.5,100,2,0)"
        )
        assert_excel_close(self, yld_doc, 0.07724554159709226, tier=2)

        # Odd LONG first coupon (issue 2008-06-15, first_coupon 2009-03-01 -> ~8.5 months > 6 months)
        for settle in ("DATE(2008,7,15)", "DATE(2008,11,11)"):
            for basis in range(5):
                p_long = eval_formula(
                    f"=ODDFPRICE({settle},DATE(2021,3,1),DATE(2008,6,15),DATE(2009,3,1),0.06,0.07,100,2,{basis})"
                )
                y_long = eval_formula(
                    f"=ODDFYIELD({settle},DATE(2021,3,1),DATE(2008,6,15),DATE(2009,3,1),0.06,{p_long!r},100,2,{basis})"
                )
                assert_excel_close(self, y_long, 0.07, tier=2, msg=f"ODDF long settle={settle} basis={basis}")

        # Degenerate regular first period: issue == 1 regular period before first_coupon matches PRICE
        # on bases 0, 1, 4 (where DFC == E; on bases 2/3 actual_days != 360/freq or 365/freq).
        for basis in (0, 1, 4):
            p_oddf = eval_formula(
                f"=ODDFPRICE(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,9,1),DATE(2009,3,1),0.06,0.07,100,2,{basis})"
            )
            p_reg = eval_formula(
                f"=PRICE(DATE(2008,11,11),DATE(2021,3,1),0.06,0.07,100,2,{basis})"
            )
            assert_excel_close(self, p_oddf, p_reg, tier=1, msg=f"ODDF==PRICE basis={basis}")

        # Settlement == issue is valid (zero accrued interest)
        p_at_issue = eval_formula(
            "=ODDFPRICE(DATE(2008,10,15),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,0.0625,105,2,1)"
        )
        y_at_issue = eval_formula(
            f"=ODDFYIELD(DATE(2008,10,15),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,{p_at_issue!r},105,2,1)"
        )
        assert_excel_close(self, y_at_issue, 0.0625, tier=1)

        # Errors: unaligned first_coupon, bad date ordering, negative params
        assert_formula_error(
            self,
            "=ODDFPRICE(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,2),0.0785,0.0625,100,2,1)",
            "#NUM!",
        )
        assert_formula_error(
            self,
            "=ODDFPRICE(DATE(2008,10,1),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,0.0625,100,2,1)",
            "#NUM!",
        )
        assert_formula_error(
            self,
            "=ODDFYIELD(DATE(2009,3,1),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,100,100,2,1)",
            "#NUM!",
        )

    def test_oddlprice_and_oddlyield_short_and_long(self):
        # Official Microsoft ODDLPRICE example (long last period: Oct 15, 2007 -> Jun 15, 2008 = 8 months)
        pr_doc = eval_formula(
            "=ODDLPRICE(DATE(2008,2,7),DATE(2008,6,15),DATE(2007,10,15),0.0375,0.0405,100,2,0)"
        )
        assert_excel_close(self, pr_doc, 99.87828601472134, tier=1)

        # Official Microsoft ODDLYIELD example (short last period: Dec 24, 2007 -> Jun 15, 2008)
        yld_doc = eval_formula(
            "=ODDLYIELD(DATE(2008,4,20),DATE(2008,6,15),DATE(2007,12,24),0.0375,99.875,100,2,0)"
        )
        assert_excel_close(self, yld_doc, 0.04519223562916903, tier=1)

        # Round-trip ODDLPRICE <-> ODDLYIELD across both short and long periods and all 5 bases
        for last_int, settle in (
            ("DATE(2007,12,24)", "DATE(2008,4,20)"),  # short
            ("DATE(2007,10,15)", "DATE(2008,2,7)"),   # long, settle in 1st quasi-period
            ("DATE(2007,10,15)", "DATE(2008,5,1)"),   # long, settle in 2nd quasi-period
        ):
            for basis in range(5):
                p = eval_formula(
                    f"=ODDLPRICE({settle},DATE(2008,6,15),{last_int},0.05,0.06,100,2,{basis})"
                )
                y = eval_formula(
                    f"=ODDLYIELD({settle},DATE(2008,6,15),{last_int},0.05,{p!r},100,2,{basis})"
                )
                assert_excel_close(self, y, 0.06, tier=1, msg=f"ODDL {last_int}/{settle} basis={basis}")

        # Degenerate regular single last period matches PRICE(N == 1) on bases 0, 1, 4
        # (where DC == E; on bases 2/3 actual_days != 360/freq or 365/freq).
        for basis in (0, 1, 4):
            p_oddl = eval_formula(
                f"=ODDLPRICE(DATE(2024,3,15),DATE(2024,5,15),DATE(2023,11,15),0.06,0.08,100,2,{basis})"
            )
            p_reg = eval_formula(
                f"=PRICE(DATE(2024,3,15),DATE(2024,5,15),0.06,0.08,100,2,{basis})"
            )
            assert_excel_close(self, p_oddl, p_reg, tier=1, msg=f"ODDL==PRICE basis={basis}")

        # Settlement == last_interest is valid (zero accrued interest)
        p_l0 = eval_formula(
            "=ODDLPRICE(DATE(2007,12,24),DATE(2008,6,15),DATE(2007,12,24),0.0375,0.045,105,2,0)"
        )
        y_l0 = eval_formula(
            f"=ODDLYIELD(DATE(2007,12,24),DATE(2008,6,15),DATE(2007,12,24),0.0375,{p_l0!r},105,2,0)"
        )
        assert_excel_close(self, y_l0, 0.045, tier=1)

        # Errors
        assert_formula_error(
            self,
            "=ODDLPRICE(DATE(2007,10,1),DATE(2008,6,15),DATE(2007,10,15),0.0375,0.0405,100,2,0)",
            "#NUM!",
        )
        assert_formula_error(
            self,
            "=ODDLYIELD(DATE(2008,6,15),DATE(2008,6,15),DATE(2007,10,15),0.0375,99.875,100,2,0)",
            "#NUM!",
        )


class ErrorPropagationTests(unittest.TestCase):
    def test_error_propagation_and_bad_types(self):
        assert_formula_error(self, "=PRICE(#N/A,DATE(2017,11,15),0.05,0.06,100,2,0)", "#N/A")
        assert_formula_error(self, '=COUPNUM("not-a-date",DATE(2017,11,15),2,0)', "#VALUE!")
        assert_formula_error(self, '=TBILLPRICE(DATE(2008,3,31),DATE(2008,6,1),"abc")', "#VALUE!")
        assert_formula_error(self, "=ACCRINT(TIME(12,0,0),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,0)", "#VALUE!")


if __name__ == "__main__":
    unittest.main()
