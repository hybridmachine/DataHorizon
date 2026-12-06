# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for Phase 5A Financial TVM, Cash-Flow, Depreciation, and Rate/Price functions."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import CATALOG, REGISTRY, load_module
from datahorizon.temporal import Temporal
from formulas.helpers import assert_excel_close, assert_formula_error, eval_formula, verify_module_catalog


EXPECTED_FUNCTIONS = frozenset(
    {
        "CUMIPMT",
        "CUMPRINC",
        "DB",
        "DDB",
        "DOLLARDE",
        "DOLLARFR",
        "EFFECT",
        "FV",
        "FVSCHEDULE",
        "IPMT",
        "IRR",
        "ISPMT",
        "MIRR",
        "NOMINAL",
        "NPER",
        "NPV",
        "PDURATION",
        "PMT",
        "PPMT",
        "PV",
        "RATE",
        "RRI",
        "SLN",
        "SYD",
        "VDB",
        "XIRR",
        "XNPV",
    }
)


class FinTvmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_module("fn_fin_tvm")

    # ------------------------------------------------------------------
    # Registration & catalog verification
    # ------------------------------------------------------------------

    def test_registration_and_metadata(self):
        registered = {
            name for name, spec in REGISTRY.items() if spec.handler.__module__ == self.module.__name__
        }
        self.assertEqual(registered, EXPECTED_FUNCTIONS)
        self.assertEqual(len(registered), 27)
        for name in EXPECTED_FUNCTIONS:
            spec = REGISTRY[name]
            self.assertEqual(spec.category, "Financial", name)
            self.assertIn(name, CATALOG)
        self.assertEqual(REGISTRY["PDURATION"].xlfn, "_xlfn.")
        self.assertEqual(REGISTRY["RRI"].xlfn, "_xlfn.")
        for name in EXPECTED_FUNCTIONS - {"PDURATION", "RRI"}:
            self.assertIsNone(REGISTRY[name].xlfn, name)

    def test_module_catalog_and_exact_workbook_examples(self):
        verify_module_catalog(self, "fn_fin_tvm")
        # Mirror tests/test_function_catalog.py exact assertEqual verification
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == self.module.__name__]
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for spec in sorted(specs, key=lambda s: s.name):
                for example in spec.examples:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate(
                            {
                                "action": "edit",
                                "operation_id": f"exact-{idx}",
                                "expected_state": book.state(),
                                "cells": [
                                    *example.get("inputs", []),
                                    {"row": 1, "col": 1, "source": example["formula"]},
                                ],
                            }
                        )
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")

    # ------------------------------------------------------------------
    # Core TVM: PV, FV, PMT, NPER, RATE, IPMT, PPMT
    # ------------------------------------------------------------------

    def test_pv_and_fv_identities_and_omitted_args(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=PV(0.08/12, 20*12, 500, 0, 0)"), -59777.14585118778)
        assert_excel_close(self, eval_formula("=FV(0.06/12, 10, -200, -500, 1)"), 2581.403374060136)
        assert_excel_close(self, eval_formula("=FV(0.12/12, 12, -1000)"), 12682.503013196977)
        assert_excel_close(self, eval_formula("=FV(0.11/12, 35, -2000, , 1)"), 82846.24637189951)

        # Omitted positional argument (pmt missing -> 0)
        assert_excel_close(self, eval_formula("=PV(0.05, 10, , 1000)"), -1000.0 / (1.05**10))
        assert_excel_close(self, eval_formula("=FV(0.05, 10, , -1000)"), 1000.0 * (1.05**10))
        assert_excel_close(self, eval_formula("=PV(0.05, 10, -100, , 1)"), 810.7821675644061)

        # Zero interest rate edge case
        assert_excel_close(self, eval_formula("=PV(0, 10, -100, -500)"), 1500.0)
        assert_excel_close(self, eval_formula("=FV(0, 10, -100, -500)"), 1500.0)
        assert_excel_close(self, eval_formula("=PV(0, 10, -100, -500, 1)"), 1500.0)
        assert_excel_close(self, eval_formula("=FV(0, 10, -100, -500, 1)"), 1500.0)

        # Very small rate precision (expm1/log1p)
        assert_excel_close(self, eval_formula("=PV(1E-9, 12, -100)"), 1199.9999922000001)

        # Round-trip PV <-> FV for both type=0 and type=1
        for pay_type in (0, 1):
            fv = eval_formula(f"=FV(0.05, 12, -150, -1000, {pay_type})")
            pv_back = eval_formula(f"=PV(0.05, 12, -150, {fv!r}, {pay_type})")
            assert_excel_close(self, pv_back, -1000.0)

        # rate = -1 edge cases
        assert_excel_close(self, eval_formula("=PV(-1, 0, 100, 500)"), -500.0)
        assert_formula_error(self, "=PV(-1, 5, 100)", "#DIV/0!")
        assert_excel_close(self, eval_formula("=FV(-1, 5, 100, 500, 0)"), -100.0)
        assert_excel_close(self, eval_formula("=FV(-1, 5, 100, 500, 1)"), 0.0)
        assert_formula_error(self, "=FV(-1, -2, 100)", "#DIV/0!")
        assert_formula_error(self, "=FV(-1.5, 2.5, 100)", "#NUM!")

    def test_pmt_nper_and_tvm_closure(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=PMT(0.08/12, 10, 10000)"), -1037.0320893591642)
        assert_excel_close(self, eval_formula("=PMT(0.08/12, 10, 10000, 0, 1)"), -1030.1643271779777)
        assert_excel_close(self, eval_formula("=PMT(0.06/12, 18*12, 0, 50000)"), -129.08116086799092)
        assert_excel_close(self, eval_formula("=NPER(0.12/12, -100, -1000, 10000, 1)"), 59.67386567429457)
        assert_excel_close(self, eval_formula("=NPER(0.12/12, -100, -1000, 10000)"), 60.08212285376161)

        # Zero rate
        assert_excel_close(self, eval_formula("=PMT(0, 10, 1000)"), -100.0)
        assert_excel_close(self, eval_formula("=PMT(0, 10, 1000, -200)"), -80.0)
        assert_excel_close(self, eval_formula("=NPER(0, -100, 1000)"), 10.0)
        assert_excel_close(self, eval_formula("=NPER(0, -100, 1000, -200)"), 8.0)

        assert_excel_close(self, eval_formula("=NPER(0.1, 100, 1000)"), -7.272540897341719)

        # Errors
        assert_formula_error(self, "=PMT(0.05, 0, 1000)", "#DIV/0!")
        assert_formula_error(self, "=PMT(0, 0, 1000)", "#DIV/0!")
        assert_formula_error(self, "=PMT(-1, 5, 1000, 0, 1)", "#DIV/0!")
        assert_formula_error(self, "=NPER(0, 0, 1000)", "#DIV/0!")
        assert_formula_error(self, "=NPER(-1, -100, 1000)", "#NUM!")
        assert_formula_error(self, "=NPER(0.1, -100, 1000)", "#NUM!")  # payment only covers interest
        assert_formula_error(self, "=NPER(0.1, -50, 1000)", "#NUM!")  # payment < interest -> negative ratio

    def test_ipmt_and_ppmt(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=IPMT(0.1/12, 1, 3*12, 8000)"), -66.66666666666667)
        assert_excel_close(self, eval_formula("=IPMT(0.1, 3, 3, 8000)"), -292.4471299093656)
        assert_excel_close(self, eval_formula("=PPMT(0.1/12, 1, 2*12, 2000)"), -75.62318600839887)
        assert_excel_close(self, eval_formula("=PPMT(0.08, 10, 10, 200000)"), -27598.053462421376)

        # IPMT + PPMT == PMT for every period, both type=0 and type=1, with and without fv
        for pay_type in (0, 1):
            for fv in (0, -250):
                pmt = eval_formula(f"=PMT(0.06, 6, 5000, {fv}, {pay_type})")
                ppmt_sum = 0.0
                for per in range(1, 7):
                    ipmt = eval_formula(f"=IPMT(0.06, {per}, 6, 5000, {fv}, {pay_type})")
                    ppmt = eval_formula(f"=PPMT(0.06, {per}, 6, 5000, {fv}, {pay_type})")
                    assert_excel_close(self, ipmt + ppmt, pmt)
                    if pay_type == 1 and per == 1:
                        self.assertEqual(ipmt, 0.0)
                    ppmt_sum += ppmt
                if fv == 0:
                    assert_excel_close(self, ppmt_sum, -5000.0)

        # Zero interest rate
        self.assertEqual(eval_formula("=IPMT(0, 2, 5, 1000)"), 0.0)
        assert_excel_close(self, eval_formula("=PPMT(0, 2, 5, 1000)"), -200.0)

        # Out-of-bounds period -> #NUM!
        assert_formula_error(self, "=IPMT(0.05, 0, 10, 1000)", "#NUM!")
        assert_formula_error(self, "=IPMT(0.05, 11, 10, 1000)", "#NUM!")
        assert_formula_error(self, "=PPMT(0.05, 0, 10, 1000)", "#NUM!")
        assert_formula_error(self, "=PPMT(0.05, 11, 10, 1000)", "#NUM!")

    def test_cumipmt_and_cumprinc(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=CUMIPMT(0.09/12, 30*12, 125000, 13, 24, 0)"), -11135.232130750843)
        assert_excel_close(self, eval_formula("=CUMIPMT(0.09/12, 30*12, 125000, 1, 1, 0)"), -937.5)
        assert_excel_close(self, eval_formula("=CUMPRINC(0.09/12, 30*12, 125000, 13, 24, 0)"), -934.1071234208765)
        assert_excel_close(self, eval_formula("=CUMPRINC(0.09/12, 30*12, 125000, 1, 1, 0)"), -68.27827118097842)

        # Full-term identities for both type=0 and type=1
        for pay_type in (0, 1):
            cum_p = eval_formula(f"=CUMPRINC(0.06/12, 24, 10000, 1, 24, {pay_type})")
            cum_i = eval_formula(f"=CUMIPMT(0.06/12, 24, 10000, 1, 24, {pay_type})")
            pmt = eval_formula(f"=PMT(0.06/12, 24, 10000, 0, {pay_type})")
            assert_excel_close(self, cum_p, -10000.0)
            assert_excel_close(self, cum_i + cum_p, 24 * pmt)
            # Matches sum of IPMT/PPMT on a sub-window
            sub_i = eval_formula(f"=CUMIPMT(0.06/12, 24, 10000, 4, 9, {pay_type})")
            sub_p = eval_formula(f"=CUMPRINC(0.06/12, 24, 10000, 4, 9, {pay_type})")
            manual_i = sum(eval_formula(f"=IPMT(0.06/12, {k}, 24, 10000, 0, {pay_type})") for k in range(4, 10))
            manual_p = sum(eval_formula(f"=PPMT(0.06/12, {k}, 24, 10000, 0, {pay_type})") for k in range(4, 10))
            assert_excel_close(self, sub_i, manual_i)
            assert_excel_close(self, sub_p, manual_p)

        # Truncation of fractional nper, start_period, end_period
        assert_excel_close(
            self,
            eval_formula("=CUMIPMT(0.06/12, 24.9, 10000, 1.8, 5.7, 0)"),
            eval_formula("=CUMIPMT(0.06/12, 24, 10000, 1, 5, 0)"),
        )
        # Large span (> 4096 periods exercises O(1) closed-form path)
        for pay_type in (0, 1):
            big_p = eval_formula(f"=CUMPRINC(0.001, 5000, 100000, 1, 5000, {pay_type})")
            big_i = eval_formula(f"=CUMIPMT(0.001, 5000, 100000, 1, 5000, {pay_type})")
            big_pmt = eval_formula(f"=PMT(0.001, 5000, 100000, 0, {pay_type})")
            assert_excel_close(self, big_p, -100000.0, tier=2)
            assert_excel_close(self, big_i + big_p, 5000 * big_pmt, tier=2)

        # Validation errors -> #NUM!
        for fn in ("CUMIPMT", "CUMPRINC"):
            assert_formula_error(self, f"={fn}(0, 12, 1000, 1, 12, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(-0.05, 12, 1000, 1, 12, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 0, 1000, 1, 1, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 0, 1, 12, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, -1000, 1, 12, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 1000, 0, 12, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 1000, 5, 3, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 1000, 1, 13, 0)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 1000, 1, 12, 2)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 1000, 1, 12, 0.5)", "#NUM!")
            assert_formula_error(self, f"={fn}(0.05, 12, 1000, 1, 12, -1)", "#NUM!")

    def test_rate(self):
        # Microsoft Excel official example (4-year $8,000 loan, $200/mo -> ~0.770147%/mo)
        r = eval_formula("=RATE(4*12, -200, 8000)")
        assert_excel_close(self, r, 0.00770147248820165, tier=2)
        assert_excel_close(self, eval_formula(f"=PV({r!r}, 48, -200)"), 8000.0, tier=2)

        # Type=1, non-zero fv, zero rate, negative rate, pmt=0 closed form
        r_type1 = eval_formula("=RATE(12, -100, 1000, 0, 1)")
        assert_excel_close(self, eval_formula(f"=PV({r_type1!r}, 12, -100, 0, 1)"), 1000.0, tier=2)
        assert_excel_close(self, eval_formula("=RATE(10, -100, 1000)"), 0.0, tier=2)
        assert_excel_close(self, eval_formula("=RATE(10, -80, 1000)"), -0.038641905262326394, tier=2)
        assert_excel_close(self, eval_formula("=RATE(10, 0, -1000, 2000)"), 2.0 ** 0.1 - 1.0)
        assert_excel_close(self, eval_formula("=RATE(10, , -1000, 2000)"), 2.0 ** 0.1 - 1.0)
        # Omitted intermediate arguments with custom guess, plus distant guess (Brent fallback)
        assert_excel_close(self, eval_formula("=RATE(48, -200, 8000, , , 0.01)"), r, tier=2)
        assert_excel_close(self, eval_formula("=RATE(48, -200, 8000, 0, 0, 50)"), r, tier=2)
        assert_excel_close(self, eval_formula("=RATE(48, -200, 8000, 0, 0, -0.95)"), r, tier=2)

        # Non-convergence / domain errors -> #NUM!
        assert_formula_error(self, "=RATE(0, -100, 1000)", "#NUM!")
        assert_formula_error(self, "=RATE(-5, -100, 1000)", "#NUM!")
        assert_formula_error(self, "=RATE(10, 100, 1000)", "#NUM!")
        assert_formula_error(self, "=RATE(10, 0, 0, 0)", "#NUM!")
        assert_formula_error(self, "=RATE(10, 0, 1000, 2000)", "#NUM!")

    def test_ispmt(self):
        assert_excel_close(self, eval_formula("=ISPMT(0.1/12, 1, 3*12, 8000000)"), -64814.81481481482)
        assert_excel_close(self, eval_formula("=ISPMT(0.1, 1, 3, 8000000)"), -533333.3333333334)
        assert_excel_close(self, eval_formula("=ISPMT(0.1, 0, 4, 1000)"), -100.0)
        assert_excel_close(self, eval_formula("=ISPMT(0.1, 4, 4, 1000)"), 0.0)
        assert_formula_error(self, "=ISPMT(0.1, 1, 0, 1000)", "#DIV/0!")

    # ------------------------------------------------------------------
    # Cash-Flow Functions: NPV, IRR, MIRR, XNPV, XIRR, FVSCHEDULE
    # ------------------------------------------------------------------

    def test_npv(self):
        # Microsoft Excel official examples: value1 discounted at period 1 (NOT 0!)
        assert_excel_close(self, eval_formula("=NPV(0.1, -10000, 3000, 4200, 6800)"), 1188.4434123352216)
        cells = {"A1": -40000, "A2": 8000, "A3": 9200, "A4": 10000, "A5": 12000, "A6": 14500}
        assert_excel_close(self, eval_formula("=NPV(0.08, A2:A6) + A1", cells), 1922.0615549323722)

        # Period-1 check explicitly and omitted direct argument
        assert_excel_close(self, eval_formula("=NPV(0.1, 110)"), 100.0)
        assert_excel_close(self, eval_formula("=NPV(0.1, 110, , 133.1)"), 200.0)

        # Skips text, bool, and blanks in ranges
        mixed = {"A1": 110, "A2": "skip", "A3": True, "A4": None, "A5": 121}
        assert_excel_close(self, eval_formula("=NPV(0.1, A1:A5)", mixed), 200.0)

        # Errors
        assert_formula_error(self, "=NPV(-1, 100, 200)", "#DIV/0!")
        assert_formula_error(self, "=NPV(0.1, A1:A2)", "#DIV/0!", {"A1": 100, "A2": "=1/0"})

    def test_irr(self):
        # Microsoft Excel official examples
        cells = {"A1": -70000, "A2": 12000, "A3": 15000, "A4": 18000, "A5": 21000, "A6": 26000}
        assert_excel_close(self, eval_formula("=IRR(A1:A5)", cells), -0.021244848273294462, tier=2)
        assert_excel_close(self, eval_formula("=IRR(A1:A6)", cells), 0.08663094803653162, tier=2)
        assert_excel_close(self, eval_formula("=IRR(A1:A3, -0.1)", cells), -0.4435069412798804, tier=2)

        # Leading and trailing zeros preserved cleanly
        assert_excel_close(
            self,
            eval_formula("=IRR(A1:A5)", {"A1": 0, "A2": -100, "A3": 110, "A4": 0, "A5": 0}),
            0.1,
            tier=2,
        )

        # Zero IRR
        assert_excel_close(self, eval_formula("=IRR(A1:A3)", {"A1": -100, "A2": 50, "A3": 50}), 0.0, tier=2)

        # Multiple roots (non-monotonic cash flows): -100 + 230/(1+r) - 132/(1+r)^2 = 0 -> r=0.1 and r=0.2
        multi = {"A1": -100, "A2": 230, "A3": -132}
        assert_excel_close(self, eval_formula("=IRR(A1:A3, 0.05)", multi), 0.1, tier=2)
        assert_excel_close(self, eval_formula("=IRR(A1:A3, 0.25)", multi), 0.2, tier=2)
        # Distant guess triggers Brent fallback cleanly
        assert_excel_close(self, eval_formula("=IRR(A1:A6, 100)", cells), 0.08663094803653162, tier=2)

        # Skips text/bool/blank in range
        assert_excel_close(
            self,
            eval_formula("=IRR(A1:A4)", {"A1": -100, "A2": "note", "A3": False, "A4": 120}),
            0.2,
            tier=2,
        )

        # Errors: no sign change or no real root -> #NUM!
        assert_formula_error(self, "=IRR(A1:A3)", "#NUM!", {"A1": 100, "A2": 200, "A3": 300})
        assert_formula_error(self, "=IRR(A1:A3)", "#NUM!", {"A1": -100, "A2": -200, "A3": -300})
        assert_formula_error(self, "=IRR(A1:A3)", "#NUM!", {"A1": -100, "A2": 100, "A3": -100})

    def test_mirr(self):
        # Microsoft Excel official example
        cells = {"A1": -120000, "A2": 39000, "A3": 30000, "A4": 21000, "A5": 37000, "A6": 46000}
        assert_excel_close(self, eval_formula("=MIRR(A1:A6, 0.1, 0.12)", cells), 0.1260941303659051)
        assert_excel_close(self, eval_formula("=MIRR(A1:A4, 0.1, 0.12)", cells), -0.04804465524998082)

        # Zero cash flow in middle is still counted in n
        assert_excel_close(
            self,
            eval_formula("=MIRR(A1:A3, 0.1, 0.1)", {"A1": -100, "A2": 0, "A3": 144}),
            0.2,
        )

        # Errors -> #DIV/0!
        assert_formula_error(self, "=MIRR(A1:A3, 0.1, 0.12)", "#DIV/0!", {"A1": 100, "A2": 200, "A3": 300})
        assert_formula_error(self, "=MIRR(A1:A3, 0.1, 0.12)", "#DIV/0!", {"A1": -100, "A2": -200, "A3": -300})
        assert_formula_error(self, "=MIRR(A1:A2, -1, 0.1)", "#DIV/0!", {"A1": -100, "A2": 200})
        assert_formula_error(self, "=MIRR(A1:A2, 0.1, -1)", "#DIV/0!", {"A1": -100, "A2": 200})

    def test_xnpv_and_xirr(self):
        # Microsoft Excel official example using Temporal dates
        cells = {
            "A1": -10000,
            "A2": 2750,
            "A3": 4250,
            "A4": 3250,
            "A5": 2750,
            "B1": Temporal("2008-01-01", "date"),
            "B2": Temporal("2008-03-01", "date"),
            "B3": Temporal("2008-10-30", "date"),
            "B4": Temporal("2009-02-15", "date"),
            "B5": Temporal("2009-04-01", "date"),
        }
        assert_excel_close(self, eval_formula("=XNPV(0.09, A1:A5, B1:B5)", cells), 2086.647602031535)
        xirr = eval_formula("=XIRR(A1:A5, B1:B5)", cells)
        assert_excel_close(self, xirr, 0.37336253351883136, tier=2)
        # XNPV evaluated at XIRR is zero
        assert_excel_close(self, eval_formula(f"=XNPV({xirr!r}, A1:A5, B1:B5)", cells), 0.0, tier=2)

        # Numeric serial dates (2020-01-01 = 43831, +365 days = 44196)
        serial_cells = {"A1": -1000, "A2": 1100, "B1": 43831, "B2": 44196}
        assert_excel_close(self, eval_formula("=XNPV(0.1, A1:A2, B1:B2)", serial_cells), 0.0)
        assert_excel_close(self, eval_formula("=XIRR(A1:A2, B1:B2)", serial_cells), 0.1, tier=2)

        # Negative XIRR
        neg_cells = {"A1": -1000, "A2": 800, "B1": 43831, "B2": 44196}
        assert_excel_close(self, eval_formula("=XIRR(A1:A2, B1:B2)", neg_cells), -0.2, tier=2)

        # Zero rate XNPV = sum(values)
        assert_excel_close(self, eval_formula("=XNPV(0, A1:A5, B1:B5)", cells), 3000.0)

        # Errors
        assert_formula_error(self, "=XNPV(-1, A1:A5, B1:B5)", "#NUM!", cells)
        assert_formula_error(self, "=XNPV(-1.5, A1:A5, B1:B5)", "#NUM!", cells)
        assert_formula_error(self, "=XNPV(0.09, A1:A5, B1:B4)", "#NUM!", cells)
        assert_formula_error(self, "=XIRR(A1:A5, B1:B4)", "#NUM!", cells)
        # Date preceding d_0 -> #NUM!
        bad_dates = {**serial_cells, "B2": 43830}
        assert_formula_error(self, "=XNPV(0.1, A1:A2, B1:B2)", "#NUM!", bad_dates)
        assert_formula_error(self, "=XIRR(A1:A2, B1:B2)", "#NUM!", bad_dates)
        # No sign change in XIRR -> #NUM!
        assert_formula_error(self, "=XIRR(A1:A2, B1:B2)", "#NUM!", {"A1": 100, "A2": 200, "B1": 43831, "B2": 44196})
        # Identical dates in XIRR -> #NUM!
        assert_formula_error(self, "=XIRR(A1:A2, B1:B2)", "#NUM!", {"A1": -100, "A2": 200, "B1": 43831, "B2": 43831})
        # Serial 60 (1900-02-29) -> #NUM!
        assert_formula_error(self, "=XNPV(0.1, A1:A2, B1:B2)", "#NUM!", {"A1": -100, "A2": 110, "B1": 59, "B2": 60})
        # Non-numeric text or boolean in values/dates -> #VALUE!
        assert_formula_error(self, "=XNPV(0.1, A1:A2, B1:B2)", "#VALUE!", {"A1": "bad", "A2": 110, "B1": 43831, "B2": 44196})
        assert_formula_error(self, "=XNPV(0.1, A1:A2, B1:B2)", "#VALUE!", {"A1": True, "A2": 110, "B1": 43831, "B2": 44196})
        assert_formula_error(self, "=XNPV(0.1, A1:A2, B1:B2)", "#VALUE!", {"A1": -100, "A2": 110, "B1": True, "B2": 44196})

    def test_fvschedule(self):
        # Microsoft Excel official example
        assert_excel_close(self, eval_formula("=FVSCHEDULE(1, A1:A3)", {"A1": 0.09, "A2": 0.11, "A3": 0.1}), 1.33089)
        # Blanks treated as 0
        assert_excel_close(
            self,
            eval_formula("=FVSCHEDULE(100, A1:A4)", {"A1": 0.1, "A3": -0.05}),
            100.0 * 1.1 * 0.95,
        )
        # Text or Boolean in schedule -> #VALUE!
        assert_formula_error(self, "=FVSCHEDULE(100, A1:A2)", "#VALUE!", {"A1": 0.1, "A2": "bad"})
        assert_formula_error(self, "=FVSCHEDULE(100, A1:A2)", "#VALUE!", {"A1": 0.1, "A2": True})

    # ------------------------------------------------------------------
    # Depreciation Functions: SLN, SYD, DB, DDB, VDB
    # ------------------------------------------------------------------

    def test_sln_and_syd(self):
        assert_excel_close(self, eval_formula("=SLN(30000, 7500, 10)"), 2250.0)
        assert_formula_error(self, "=SLN(30000, 7500, 0)", "#DIV/0!")

        # Microsoft Excel official SYD examples
        assert_excel_close(self, eval_formula("=SYD(30000, 7500, 10, 1)"), 4090.909090909091)
        assert_excel_close(self, eval_formula("=SYD(30000, 7500, 10, 10)"), 409.09090909090907)
        syd_total = sum(eval_formula(f"=SYD(30000, 7500, 10, {p})") for p in range(1, 11))
        assert_excel_close(self, syd_total, 22500.0)

        assert_formula_error(self, "=SYD(30000, 7500, 0, 1)", "#NUM!")
        assert_formula_error(self, "=SYD(30000, 7500, 10, 0)", "#NUM!")
        assert_formula_error(self, "=SYD(30000, 7500, 10, 11)", "#NUM!")

    def test_db(self):
        # All 7 periods of Microsoft Excel official example: DB(1000000, 100000, 6, p, 7)
        expected = [
            186083.33333333334,
            259639.41666666666,
            176814.44275,
            120410.63551275,
            81999.64278418275,
            55841.75673602845,
            15845.098473848073,
        ]
        for period, exp in enumerate(expected, start=1):
            assert_excel_close(self, eval_formula(f"=DB(1000000, 100000, 6, {period}, 7)"), exp)

        # Default month = 12
        assert_excel_close(self, eval_formula("=DB(1000000, 100000, 6, 1)"), 319000.0)
        assert_excel_close(self, eval_formula("=DB(1000000, 100000, 6, 1, )"), 319000.0)
        assert_excel_close(self, eval_formula("=DB(0, 0, 5, 1)"), 0.0)
        assert_excel_close(self, eval_formula("=DB(1000, 0, 5, 1, 6)"), 500.0)
        assert_excel_close(self, eval_formula("=DB(1000, 0, 5, 2, 6)"), 500.0)
        assert_excel_close(self, eval_formula("=DB(1000, 0, 5, 3, 6)"), 0.0)

        # Domain errors -> #NUM!
        assert_formula_error(self, "=DB(-1000, 100, 5, 1)", "#NUM!")
        assert_formula_error(self, "=DB(1000, -100, 5, 1)", "#NUM!")
        assert_formula_error(self, "=DB(1000, 100, 0, 1)", "#NUM!")
        assert_formula_error(self, "=DB(1000, 100, 5, 0)", "#NUM!")
        assert_formula_error(self, "=DB(1000, 100, 6, 7, 12)", "#NUM!")
        assert_formula_error(self, "=DB(1000, 100, 6, 8, 7)", "#NUM!")
        assert_formula_error(self, "=DB(1000, 100, 6, 1, 0)", "#NUM!")
        assert_formula_error(self, "=DB(1000, 100, 6, 1, 13)", "#NUM!")

    def test_ddb(self):
        # All 5 Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=DDB(2400, 300, 10*365, 1)"), 2400.0 * 2.0 / 3650.0)
        assert_excel_close(self, eval_formula("=DDB(2400, 300, 10*12, 1, 2)"), 40.0)
        assert_excel_close(self, eval_formula("=DDB(2400, 300, 10, 1, 2)"), 480.0)
        assert_excel_close(self, eval_formula("=DDB(2400, 300, 10, 2, 1.5)"), 306.0)
        assert_excel_close(self, eval_formula("=DDB(2400, 300, 10, 10)"), 22.1225472)

        # Factor >= life, salvage >= cost
        assert_excel_close(self, eval_formula("=DDB(1000, 100, 2, 1, 2)"), 900.0)
        assert_excel_close(self, eval_formula("=DDB(1000, 100, 2, 2, 2)"), 0.0)
        assert_excel_close(self, eval_formula("=DDB(500, 600, 5, 1)"), 0.0)

        # Errors -> #NUM!
        assert_formula_error(self, "=DDB(-100, 10, 5, 1)", "#NUM!")
        assert_formula_error(self, "=DDB(100, -10, 5, 1)", "#NUM!")
        assert_formula_error(self, "=DDB(100, 10, 0, 1)", "#NUM!")
        assert_formula_error(self, "=DDB(100, 10, 5, 0)", "#NUM!")
        assert_formula_error(self, "=DDB(100, 10, 5, 6)", "#NUM!")
        assert_formula_error(self, "=DDB(100, 10, 5, 1, 0)", "#NUM!")

    def test_vdb(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10*365, 0, 1)"), 2400.0 * 2.0 / 3650.0)
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10*12, 0, 1)"), 40.0)
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10, 0, 1)"), 480.0)
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10, 0, 0.875)"), 420.0)
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10, 0, 0.875, 1.5)"), 315.0)

        # Fractional span crossing period boundary
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10, 0.5, 1.5, 2, FALSE)"), 432.0)
        assert_excel_close(self, eval_formula("=VDB(2400, 300, 10, 0.5, 1.5, 2, TRUE)"), 432.0)

        # Straight-line switch (no_switch=FALSE) vs pure DDB (no_switch=TRUE)
        # cost=1000, salvage=0, life=5, factor=2: DDB=[400,240,144,86.4,51.84], VDB(switch)=[400,240,144,108,108]
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 3, 4, 2, FALSE)"), 108.0)
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 4, 5, 2, FALSE)"), 108.0)
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 0, 5, 2, FALSE)"), 1000.0)
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 3, 4, 2, TRUE)"), 86.4)
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 4, 5, 2, TRUE)"), 51.84)
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 0, 5, 2, TRUE)"), 922.24)
        # Omitted factor with no_switch=TRUE
        assert_excel_close(self, eval_formula("=VDB(1000, 0, 5, 3, 4, , TRUE)"), 86.4)

        # Additivity across contiguous fractional intervals
        part1 = eval_formula("=VDB(1000, 0, 5, 0, 1.25)")
        part2 = eval_formula("=VDB(1000, 0, 5, 1.25, 3.75)")
        part3 = eval_formula("=VDB(1000, 0, 5, 3.75, 5)")
        assert_excel_close(self, part1 + part2 + part3, 1000.0)

        # Zero-length interval, salvage >= cost, fractional life, and large life O(1) no_switch
        self.assertEqual(eval_formula("=VDB(2400, 300, 10, 3, 3)"), 0.0)
        self.assertEqual(eval_formula("=VDB(200, 300, 10, 0, 5)"), 0.0)
        assert_excel_close(self, eval_formula("=VDB(1000, 100, 4.5, 0, 4.5, 2, FALSE)"), 900.0)
        assert_excel_close(
            self,
            eval_formula("=VDB(1000, 0, 100000, 0, 100000, 2, TRUE)"),
            1000.0 * (1.0 - (1.0 - 2.0 / 100000.0) ** 100000),
            tier=2,
        )

        # Domain errors -> #NUM!
        assert_formula_error(self, "=VDB(-100, 10, 5, 0, 1)", "#NUM!")
        assert_formula_error(self, "=VDB(100, -10, 5, 0, 1)", "#NUM!")
        assert_formula_error(self, "=VDB(100, 10, 0, 0, 0)", "#NUM!")
        assert_formula_error(self, "=VDB(100, 10, 5, -1, 1)", "#NUM!")
        assert_formula_error(self, "=VDB(100, 10, 5, 3, 2)", "#NUM!")
        assert_formula_error(self, "=VDB(100, 10, 5, 0, 6)", "#NUM!")
        assert_formula_error(self, "=VDB(100, 10, 5, 0, 1, 0)", "#NUM!")

    # ------------------------------------------------------------------
    # Rate & Price Conversion: DOLLARDE, DOLLARFR, EFFECT, NOMINAL, PDURATION, RRI
    # ------------------------------------------------------------------

    def test_dollarde_and_dollarfr(self):
        # Microsoft Excel official examples
        self.assertEqual(eval_formula("=DOLLARDE(1.02, 16)"), 1.125)
        self.assertEqual(eval_formula("=DOLLARDE(1.1, 32)"), 1.3125)
        self.assertEqual(eval_formula("=DOLLARFR(1.125, 16)"), 1.02)
        self.assertEqual(eval_formula("=DOLLARFR(1.125, 32)"), 1.04)

        # Negative values, exact powers of 10, fraction=1, truncated non-integer fraction
        self.assertEqual(eval_formula("=DOLLARDE(-1.02, 16)"), -1.125)
        self.assertEqual(eval_formula("=DOLLARFR(-1.125, 16)"), -1.02)
        self.assertEqual(eval_formula("=DOLLARDE(1.5, 10)"), 1.5)
        self.assertEqual(eval_formula("=DOLLARFR(1.5, 10)"), 1.5)
        self.assertEqual(eval_formula("=DOLLARDE(1.25, 100)"), 1.25)
        self.assertEqual(eval_formula("=DOLLARFR(1.25, 100)"), 1.25)
        self.assertEqual(eval_formula("=DOLLARDE(1.005, 1000)"), 1.005)
        self.assertEqual(eval_formula("=DOLLARDE(1.5, 1)"), 1.5)
        self.assertEqual(eval_formula("=DOLLARDE(1.02, 16.9)"), 1.125)
        self.assertEqual(eval_formula("=DOLLARFR(1.125, 16.9)"), 1.02)

        # Errors: 0 <= fraction < 1 -> #DIV/0!, fraction < 0 -> #NUM!
        assert_formula_error(self, "=DOLLARDE(1.02, 0)", "#DIV/0!")
        assert_formula_error(self, "=DOLLARDE(1.02, 0.9)", "#DIV/0!")
        assert_formula_error(self, "=DOLLARDE(1.02, -1)", "#NUM!")
        assert_formula_error(self, "=DOLLARFR(1.125, 0)", "#DIV/0!")
        assert_formula_error(self, "=DOLLARFR(1.125, 0.5)", "#DIV/0!")
        assert_formula_error(self, "=DOLLARFR(1.125, -4)", "#NUM!")

    def test_effect_and_nominal(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=EFFECT(0.0525, 4)"), 0.0535426673707582)
        assert_excel_close(self, eval_formula("=NOMINAL(0.053543, 4)"), 0.05250031986835586)

        # Round-trip & truncation of npery
        assert_excel_close(self, eval_formula("=NOMINAL(EFFECT(0.08, 12), 12)"), 0.08)
        assert_excel_close(self, eval_formula("=EFFECT(0.0525, 4.9)"), eval_formula("=EFFECT(0.0525, 4)"))
        assert_excel_close(self, eval_formula("=NOMINAL(0.053543, 4.9)"), eval_formula("=NOMINAL(0.053543, 4)"))

        # Domain errors -> #NUM!
        assert_formula_error(self, "=EFFECT(0, 4)", "#NUM!")
        assert_formula_error(self, "=EFFECT(-0.05, 4)", "#NUM!")
        assert_formula_error(self, "=EFFECT(0.05, 0.9)", "#NUM!")
        assert_formula_error(self, "=NOMINAL(0, 4)", "#NUM!")
        assert_formula_error(self, "=NOMINAL(-0.05, 4)", "#NUM!")
        assert_formula_error(self, "=NOMINAL(0.05, 0)", "#NUM!")

    def test_pduration_and_rri(self):
        # Microsoft Excel official examples
        assert_excel_close(self, eval_formula("=PDURATION(0.025, 2000, 2200)"), 3.8598661626226454)
        assert_excel_close(self, eval_formula("=PDURATION(0.025/12, 1000, 1200)"), 87.60547641937563)
        assert_excel_close(self, eval_formula("=RRI(96, 10000, 11000)"), 0.0009933073762913949)
        assert_excel_close(self, eval_formula("=RRI(8, 10000, 11000)"), 0.011985024140399585)

        # Exact round-trip & edge cases
        assert_excel_close(self, eval_formula("=PDURATION(RRI(10, 1000, 2500), 1000, 2500)"), 10.0)
        self.assertEqual(eval_formula("=RRI(5, 0, 0)"), 0.0)
        self.assertEqual(eval_formula("=RRI(5, 100, 0)"), -1.0)
        assert_excel_close(self, eval_formula("=RRI(2, -100, -400)"), 1.0)

        # Errors -> #NUM!
        assert_formula_error(self, "=PDURATION(0, 100, 200)", "#NUM!")
        assert_formula_error(self, "=PDURATION(-0.05, 100, 200)", "#NUM!")
        assert_formula_error(self, "=PDURATION(0.05, 0, 200)", "#NUM!")
        assert_formula_error(self, "=PDURATION(0.05, 100, 0)", "#NUM!")
        assert_formula_error(self, "=PDURATION(0.05, -100, 200)", "#NUM!")
        assert_formula_error(self, "=RRI(0, 100, 200)", "#NUM!")
        assert_formula_error(self, "=RRI(-5, 100, 200)", "#NUM!")
        assert_formula_error(self, "=RRI(5, 0, 200)", "#NUM!")
        assert_formula_error(self, "=RRI(5, -100, 200)", "#NUM!")

    def test_error_propagation_and_signed_zero(self):
        assert_formula_error(self, "=PV(1/0, 10, -100)", "#DIV/0!")
        assert_formula_error(self, "=FV(0.05, NA(), -100)", "#N/A")
        assert_formula_error(self, "=IRR(A1:A3)", "#N/A", {"A1": -100, "A2": "=NA()", "A3": 120})
        assert_formula_error(self, "=MIRR(A1:A3, 0.1, 0.12)", "#REF!", {"A1": -100, "A2": "=#REF!", "A3": 120})
        assert_formula_error(self, "=FVSCHEDULE(100, A1:A2)", "#DIV/0!", {"A1": 0.1, "A2": "=1/0"})
        assert_formula_error(
            self,
            "=XNPV(0.1, A1:A2, B1:B2)",
            "#REF!",
            {"A1": -100, "A2": 110, "B1": "=#REF!", "B2": 44196},
        )
        # Ensure -0.0 is normalized to +0.0
        for formula in (
            "=PV(0.05, 10, 0, 0)",
            "=FV(0.05, 10, 0, 0)",
            "=PMT(0.05, 10, 0, 0)",
            "=IPMT(0.05, 1, 10, 1000, 0, 1)",
            "=ISPMT(0.1, 4, 4, 1000)",
        ):
            val = eval_formula(formula)
            self.assertEqual(val, 0.0, formula)
            self.assertGreater(math.copysign(1.0, val), 0.0, formula)


if __name__ == "__main__":
    unittest.main()
