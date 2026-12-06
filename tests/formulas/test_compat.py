# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive unit tests for Phase 4 Worker 4B-4 Compatibility functions (fn_compat.py)."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.formulas import special as sp
from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)

load_module("fn_compat")

EXPECTED_COMPAT_FUNCTIONS = frozenset({
    "BETADIST",
    "BETAINV",
    "BINOMDIST",
    "CHIDIST",
    "CHIINV",
    "CHITEST",
    "CONFIDENCE",
    "COVAR",
    "CRITBINOM",
    "EXPONDIST",
    "FDIST",
    "FINV",
    "FTEST",
    "GAMMADIST",
    "GAMMAINV",
    "HYPGEOMDIST",
    "LOGINV",
    "LOGNORMDIST",
    "MODE",
    "NEGBINOMDIST",
    "NORMDIST",
    "NORMINV",
    "NORMSDIST",
    "NORMSINV",
    "PERCENTILE",
    "PERCENTRANK",
    "POISSON",
    "QUARTILE",
    "RANK",
    "STDEV",
    "STDEVP",
    "TDIST",
    "TINV",
    "TTEST",
    "VAR",
    "VARP",
    "WEIBULL",
    "ZTEST",
})


class TestCompatCatalogAndRegistration(unittest.TestCase):
    def test_exact_38_functions_registered_as_compatibility_without_xlfn(self):
        mod = load_module("fn_compat")
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
        names = {spec.name for spec in specs}
        self.assertEqual(len(EXPECTED_COMPAT_FUNCTIONS), 38)
        self.assertEqual(names, EXPECTED_COMPAT_FUNCTIONS)
        for spec in specs:
            self.assertEqual(spec.category, "Compatibility", spec.name)
            self.assertIsNone(spec.xlfn, f"{spec.name} must not have an _xlfn. prefix")

    def test_verify_module_catalog_and_exact_workbook_equality(self):
        verify_module_catalog(self, "fn_compat")
        mod = load_module("fn_compat")
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for spec in sorted(specs, key=lambda s: s.name):
                for example in spec.examples:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"compat-example-{idx}",
                            "expected_state": book.state(),
                            "cells": [
                                *example.get("inputs", []),
                                {"row": 1, "col": 1, "source": example["formula"]},
                            ],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")


class TestBetaAndBinomialCompat(unittest.TestCase):
    def test_betadist_always_cumulative_and_optional_bounds(self):
        # Always cumulative (no cumulative boolean arg)
        assert_excel_close(self, eval_formula("=BETADIST(0.5, 2, 3)"), 0.6875, tier=1)
        # Microsoft docs example: BETADIST(2, 8, 10, 1, 3) = I_0.5(8, 10) = 89846 / 131072
        assert_excel_close(self, eval_formula("=BETADIST(2, 8, 10, 1, 3)"), 89846.0 / 131072.0, tier=1)
        # Optional A omitted, B provided: [0, 2]
        assert_excel_close(self, eval_formula("=BETADIST(1, 2, 3, , 2)"), 0.6875, tier=1)
        # Optional B omitted, A provided: [-1, 1]
        assert_excel_close(self, eval_formula("=BETADIST(0, 2, 3, -1)"), 0.6875, tier=1)
        # Endpoints
        self.assertEqual(eval_formula("=BETADIST(1, 2, 3, 1, 5)"), 0.0)
        self.assertEqual(eval_formula("=BETADIST(5, 2, 3, 1, 5)"), 1.0)
        # Domain and arity errors
        assert_formula_error(self, "=BETADIST(0.5, 2, 3, 0, 1, TRUE)", "#NAME?")
        assert_formula_error(self, "=BETADIST(-0.1, 2, 3)", "#NUM!")
        assert_formula_error(self, "=BETADIST(1.1, 2, 3)", "#NUM!")
        assert_formula_error(self, "=BETADIST(0.5, 0, 3)", "#NUM!")
        assert_formula_error(self, "=BETADIST(0.5, 2, -1)", "#NUM!")
        assert_formula_error(self, "=BETADIST(2, 2, 3, 2, 2)", "#NUM!")
        assert_formula_error(self, "=BETADIST(2, 2, 3, 3, 1)", "#NUM!")

    def test_betainv_round_trip_and_errors(self):
        assert_excel_close(self, eval_formula("=BETAINV(0.6854705810546875, 8, 10, 1, 3)"), 2.0, tier=2)
        for p in (1e-8, 0.05, 0.5, 0.95, 1.0 - 1e-8):
            x = eval_formula(f"=BETAINV({p!r}, 2.5, 7.5, -2, 6)")
            p_back = eval_formula(f"=BETADIST({x!r}, 2.5, 7.5, -2, 6)")
            assert_excel_close(self, p_back, p, tier=2)
        assert_excel_close(self, eval_formula("=BETAINV(0.5, 1, 1, , 4)"), 2.0, tier=1)
        assert_formula_error(self, "=BETAINV(0, 2, 3)", "#NUM!")
        assert_formula_error(self, "=BETAINV(1, 2, 3)", "#NUM!")
        assert_formula_error(self, "=BETAINV(0.5, 0, 3)", "#NUM!")
        assert_formula_error(self, "=BETAINV(0.5, 2, 3, 5, 5)", "#NUM!")

    def test_binomdist_and_critbinom(self):
        # Microsoft docs: BINOMDIST(6, 10, 0.5, FALSE) = 0.205078125
        assert_excel_close(self, eval_formula("=BINOMDIST(6, 10, 0.5, FALSE)"), 210.0 / 1024.0, tier=1)
        assert_excel_close(self, eval_formula("=BINOMDIST(6, 10, 0.5, TRUE)"), 848.0 / 1024.0, tier=1)
        # Truncation of number_s and trials
        assert_excel_close(self, eval_formula("=BINOMDIST(6.9, 10.7, 0.5, FALSE)"), 210.0 / 1024.0, tier=1)
        self.assertEqual(eval_formula("=BINOMDIST(0, 0, 0.5, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=BINOMDIST(0, 5, 0, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=BINOMDIST(5, 5, 1, TRUE)"), 1.0)
        assert_formula_error(self, "=BINOMDIST(-0.5, 10, 0.5, FALSE)", "#NUM!")
        assert_formula_error(self, "=BINOMDIST(11, 10, 0.5, FALSE)", "#NUM!")
        assert_formula_error(self, "=BINOMDIST(5, 10, -0.1, FALSE)", "#NUM!")
        assert_formula_error(self, "=BINOMDIST(5, 10, 1.1, TRUE)", "#NUM!")

        # CRITBINOM
        self.assertEqual(eval_formula("=CRITBINOM(6, 0.5, 0.75)"), 4)
        self.assertEqual(eval_formula("=CRITBINOM(6.9, 0.5, 0.75)"), 4)
        self.assertEqual(eval_formula("=CRITBINOM(0, 0.5, 0.5)"), 0)
        self.assertEqual(eval_formula("=CRITBINOM(10, 0, 0.5)"), 0)
        self.assertEqual(eval_formula("=CRITBINOM(10, 1, 0.5)"), 10)
        # Quantile invariant on large n
        k = eval_formula("=CRITBINOM(1000, 0.3, 0.95)")
        self.assertGreaterEqual(eval_formula(f"=BINOMDIST({k}, 1000, 0.3, TRUE)"), 0.95)
        self.assertLess(eval_formula(f"=BINOMDIST({k - 1}, 1000, 0.3, TRUE)"), 0.95)
        assert_formula_error(self, "=CRITBINOM(-1, 0.5, 0.5)", "#NUM!")
        assert_formula_error(self, "=CRITBINOM(6, -0.1, 0.5)", "#NUM!")
        assert_formula_error(self, "=CRITBINOM(6, 0.5, 0)", "#NUM!")
        assert_formula_error(self, "=CRITBINOM(6, 0.5, 1)", "#NUM!")


class TestChiSquareAndFCompat(unittest.TestCase):
    def test_chidist_and_chiinv_right_tailed(self):
        # Right-tailed: CHIDIST(18.307, 10) ~ 0.050000589...
        assert_excel_close(self, eval_formula("=CHIDIST(18.307, 10)"), sp.chisq_sf(18.307, 10.0), tier=1)
        assert_excel_close(self, eval_formula("=CHIDIST(18.307, 10.9)"), sp.chisq_sf(18.307, 10.0), tier=1)
        self.assertEqual(eval_formula("=CHIDIST(0, 5)"), 1.0)
        # Round-trip right-tailed inverse
        for df in (1, 5, 10, 50):
            for p in (1e-6, 0.05, 0.5, 0.95):
                x = eval_formula(f"=CHIINV({p!r}, {df})")
                p_back = eval_formula(f"=CHIDIST({x!r}, {df})")
                assert_excel_close(self, p_back, p, tier=2)
        self.assertEqual(eval_formula("=CHIINV(1, 5)"), 0.0)
        assert_formula_error(self, "=CHIDIST(-1, 10)", "#NUM!")
        assert_formula_error(self, "=CHIDIST(5, 0.9)", "#NUM!")
        assert_formula_error(self, "=CHIDIST(5, 10000000001)", "#NUM!")
        assert_formula_error(self, "=CHIINV(0, 10)", "#NUM!")
        assert_formula_error(self, "=CHIINV(1.1, 10)", "#NUM!")
        assert_formula_error(self, "=CHIINV(0.05, 0)", "#NUM!")

    def test_chitest(self):
        cells = {
            "A1": 58, "B1": 35,
            "A2": 11, "B2": 25,
            "A3": 10, "B3": 23,
            "C1": 45.35, "D1": 47.65,
            "C2": 17.56, "D2": 18.44,
            "C3": 16.09, "D3": 16.91,
        }
        assert_excel_close(self, eval_formula("=CHITEST(A1:B3, C1:D3)", cells), 0.0003081920170257996, tier=2)
        # 1D range df = max(r, c) - 1
        cells_1d = {"A1": 10, "A2": 20, "A3": 30, "B1": 20, "B2": 20, "B3": 20}
        assert_excel_close(self, eval_formula("=CHITEST(A1:A3, B1:B3)", cells_1d), sp.chisq_sf(10.0, 2.0), tier=1)
        # Non-numeric pair skipped while keeping range shape df
        cells_skip = {"A1": 10, "A2": "skip", "A3": 30, "B1": 20, "B2": 20, "B3": 20}
        assert_excel_close(self, eval_formula("=CHITEST(A1:A3, B1:B3)", cells_skip), sp.chisq_sf(10.0, 2.0), tier=1)
        # Errors
        assert_formula_error(self, "=CHITEST(A1:A2, B1:B3)", "#N/A", cells_1d)
        assert_formula_error(self, "=CHITEST(A1, B1)", "#N/A", cells_1d)
        assert_formula_error(self, "=CHITEST(A1:A2, B1:B2)", "#DIV/0!", {"A1": 5, "A2": 5, "B1": 0, "B2": 5})
        assert_formula_error(self, "=CHITEST(A1:A2, B1:B2)", "#NUM!", {"A1": 5, "A2": 5, "B1": -1, "B2": 5})
        assert_formula_error(self, "=CHITEST(A1:A2, B1:B2)", "#DIV/0!", {"A1": "x", "A2": "y", "B1": 1, "B2": 2})
        assert_formula_error(self, "=CHITEST(A1:A2, B1:B2)", "#VALUE!", {"A1": "=1/\"a\"", "A2": 5, "B1": 5, "B2": 5})

    def test_fdist_finv_and_ftest(self):
        # Right-tailed FDIST / FINV (Microsoft docs: FDIST(15.20686486, 6, 4) = 0.01)
        assert_excel_close(self, eval_formula("=FDIST(15.20686486, 6, 4)"), 0.01, tier=2)
        assert_excel_close(self, eval_formula("=FDIST(15.20686486, 6.9, 4.9)"), 0.01, tier=2)
        assert_excel_close(self, eval_formula("=FDIST(1, 5, 5)"), 0.5, tier=1)
        self.assertEqual(eval_formula("=FDIST(0, 5, 5)"), 1.0)
        assert_excel_close(self, eval_formula("=FINV(0.01, 6, 4)"), 15.206864861157, tier=2)
        self.assertEqual(eval_formula("=FINV(1, 6, 4)"), 0.0)
        for p in (1e-5, 0.05, 0.5, 0.95):
            x = eval_formula(f"=FINV({p!r}, 8, 12)")
            assert_excel_close(self, eval_formula(f"=FDIST({x!r}, 8, 12)"), p, tier=2)
        assert_formula_error(self, "=FDIST(-0.1, 6, 4)", "#NUM!")
        assert_formula_error(self, "=FDIST(1, 0, 4)", "#NUM!")
        assert_formula_error(self, "=FDIST(1, 6, 10000000000)", "#NUM!")
        assert_formula_error(self, "=FINV(0, 6, 4)", "#NUM!")
        assert_formula_error(self, "=FINV(1.1, 6, 4)", "#NUM!")
        assert_formula_error(self, "=FINV(0.05, 0, 4)", "#NUM!")

        # FTEST
        cells = {
            "A1": 6, "A2": 7, "A3": 9, "A4": 15, "A5": 21,
            "B1": 20, "B2": 28, "B3": 31, "B4": 38, "B5": 40,
        }
        assert_excel_close(self, eval_formula("=FTEST(A1:A5, B1:B5)", cells), 0.648317846786175, tier=2)
        # Symmetry and unequal sizes
        assert_excel_close(self, eval_formula("=FTEST(B1:B5, A1:A5)", cells), 0.648317846786175, tier=2)
        p_unequal = eval_formula("=FTEST(A1:A4, B1:B5)", cells)
        self.assertTrue(0.0 < p_unequal <= 1.0)
        assert_formula_error(self, "=FTEST(A1, B1:B5)", "#DIV/0!", cells)
        assert_formula_error(self, "=FTEST(A1:A3, B1:B3)", "#DIV/0!", {"A1": 5, "A2": 5, "A3": 5, "B1": 1, "B2": 2, "B3": 3})


class TestNormalTAndContinuousCompat(unittest.TestCase):
    def test_norm_family_and_confidence(self):
        # NORMDIST / NORMINV
        assert_excel_close(self, eval_formula("=NORMDIST(42, 40, 1.5, TRUE)"), 0.9087887802741321, tier=1)
        assert_excel_close(self, eval_formula("=NORMDIST(42, 40, 1.5, FALSE)"), 0.10934004978399577, tier=1)
        assert_excel_close(self, eval_formula("=NORMINV(0.9087887802741321, 40, 1.5)"), 42.0, tier=1)
        assert_formula_error(self, "=NORMDIST(42, 40, 0, TRUE)", "#NUM!")
        assert_formula_error(self, "=NORMINV(0, 40, 1.5)", "#NUM!")
        assert_formula_error(self, "=NORMINV(1, 40, 1.5)", "#NUM!")
        assert_formula_error(self, "=NORMINV(0.5, 40, -1)", "#NUM!")

        # NORMSDIST (1 arg ONLY, always cumulative) & NORMSINV
        assert_excel_close(self, eval_formula("=NORMSDIST(1.333333)"), 0.9087887256040954, tier=1)
        assert_excel_close(self, eval_formula("=NORMSDIST(-1.96) + NORMSDIST(1.96)"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=NORMSINV(0.975)"), 1.959963984540054, tier=1)
        assert_excel_close(self, eval_formula("=NORMSDIST(NORMSINV(1E-10))"), 1e-10, tier=1)
        assert_formula_error(self, "=NORMSDIST(0, TRUE)", "#NAME?")
        assert_formula_error(self, "=NORMSINV(0)", "#NUM!")
        assert_formula_error(self, "=NORMSINV(1)", "#NUM!")

        # CONFIDENCE
        assert_excel_close(self, eval_formula("=CONFIDENCE(0.05, 2.5, 50)"), 0.6929519121748387, tier=1)
        assert_excel_close(self, eval_formula("=CONFIDENCE(0.05, 2.5, 50.9)"), 0.6929519121748387, tier=1)
        assert_formula_error(self, "=CONFIDENCE(0, 2.5, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE(1, 2.5, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE(0.05, 0, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE(0.05, 2.5, 0.9)", "#NUM!")

    def test_gamma_expon_lognorm_weibull(self):
        # GAMMADIST / GAMMAINV
        exact_gamma_pdf = (10.0**8 * math.exp(-5.0)) / (2.0**9 * math.factorial(8))
        assert_excel_close(self, eval_formula("=GAMMADIST(10, 9, 2, FALSE)"), exact_gamma_pdf, tier=1)
        assert_excel_close(self, eval_formula("=GAMMADIST(10, 9, 2, TRUE)"), 0.06809363472184837, tier=1)
        assert_excel_close(self, eval_formula("=GAMMAINV(0.06809363472184837, 9, 2)"), 10.0, tier=2)
        self.assertEqual(eval_formula("=GAMMADIST(0, 2, 3, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=GAMMADIST(0, 1, 2, FALSE)"), 0.5)
        self.assertEqual(eval_formula("=GAMMAINV(0, 9, 2)"), 0.0)
        assert_formula_error(self, "=GAMMADIST(0, 0.5, 2, FALSE)", "#NUM!")
        assert_formula_error(self, "=GAMMADIST(-1, 9, 2, TRUE)", "#NUM!")
        assert_formula_error(self, "=GAMMADIST(1, 0, 2, TRUE)", "#NUM!")
        assert_formula_error(self, "=GAMMAINV(1, 9, 2)", "#NUM!")
        assert_formula_error(self, "=GAMMAINV(-0.1, 9, 2)", "#NUM!")

        # EXPONDIST
        assert_excel_close(self, eval_formula("=EXPONDIST(0.2, 10, TRUE)"), 1.0 - math.exp(-2.0), tier=1)
        assert_excel_close(self, eval_formula("=EXPONDIST(0.2, 10, FALSE)"), 10.0 * math.exp(-2.0), tier=1)
        assert_formula_error(self, "=EXPONDIST(-0.1, 10, TRUE)", "#NUM!")
        assert_formula_error(self, "=EXPONDIST(0.2, 0, TRUE)", "#NUM!")

        # LOGNORMDIST (3 args ONLY, always cumulative) & LOGINV
        assert_excel_close(self, eval_formula("=LOGNORMDIST(4, 3.5, 1.2)"), sp.lognorm_cdf(4.0, 3.5, 1.2), tier=1)
        p_ln = eval_formula("=LOGNORMDIST(4, 3.5, 1.2)")
        assert_excel_close(self, eval_formula(f"=LOGINV({p_ln!r}, 3.5, 1.2)"), 4.0, tier=1)
        assert_formula_error(self, "=LOGNORMDIST(4, 3.5, 1.2, TRUE)", "#NAME?")
        assert_formula_error(self, "=LOGNORMDIST(0, 3.5, 1.2)", "#NUM!")
        assert_formula_error(self, "=LOGNORMDIST(4, 3.5, 0)", "#NUM!")
        assert_formula_error(self, "=LOGINV(0, 3.5, 1.2)", "#NUM!")
        assert_formula_error(self, "=LOGINV(1, 3.5, 1.2)", "#NUM!")
        assert_formula_error(self, "=LOGINV(0.5, 3.5, -1)", "#NUM!")

        # WEIBULL
        assert_excel_close(self, eval_formula("=WEIBULL(105, 20, 100, TRUE)"), sp.weibull_cdf(105.0, 20.0, 100.0), tier=1)
        assert_excel_close(self, eval_formula("=WEIBULL(105, 20, 100, FALSE)"), sp.weibull_pdf(105.0, 20.0, 100.0), tier=1)
        self.assertEqual(eval_formula("=WEIBULL(0, 2, 10, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=WEIBULL(0, 1, 2, FALSE)"), 0.5)
        self.assertEqual(eval_formula("=WEIBULL(0, 0.5, 2, TRUE)"), 0.0)
        assert_formula_error(self, "=WEIBULL(0, 0.5, 2, FALSE)", "#NUM!")
        assert_formula_error(self, "=WEIBULL(-1, 2, 10, TRUE)", "#NUM!")
        assert_formula_error(self, "=WEIBULL(1, 0, 10, TRUE)", "#NUM!")
        assert_formula_error(self, "=WEIBULL(1, 2, 0, TRUE)", "#NUM!")

    def test_discrete_hypgeom_negbinom_poisson(self):
        # HYPGEOMDIST (4 args ONLY, always PMF)
        assert_excel_close(self, eval_formula("=HYPGEOMDIST(1, 4, 8, 20)"), 1760.0 / 4845.0, tier=1)
        assert_excel_close(self, eval_formula("=HYPGEOMDIST(1.9, 4.9, 8.9, 20.9)"), 1760.0 / 4845.0, tier=1)
        assert_formula_error(self, "=HYPGEOMDIST(1, 4, 8, 20, TRUE)", "#NAME?")
        # Outside support -> Excel #NUM!
        assert_formula_error(self, "=HYPGEOMDIST(5, 4, 8, 20)", "#NUM!")
        assert_formula_error(self, "=HYPGEOMDIST(0, 15, 10, 20)", "#NUM!")
        assert_formula_error(self, "=HYPGEOMDIST(0, 0, 8, 20)", "#NUM!")
        assert_formula_error(self, "=HYPGEOMDIST(0, 4, 0, 20)", "#NUM!")
        assert_formula_error(self, "=HYPGEOMDIST(1, 25, 8, 20)", "#NUM!")
        assert_formula_error(self, "=HYPGEOMDIST(-0.5, 4, 8, 20)", "#NUM!")

        # NEGBINOMDIST (3 args ONLY, always PMF)
        expected_nb = math.comb(14, 4) * (0.25**5) * (0.75**10)
        assert_excel_close(self, eval_formula("=NEGBINOMDIST(10, 5, 0.25)"), expected_nb, tier=1)
        assert_excel_close(self, eval_formula("=NEGBINOMDIST(10.8, 5.9, 0.25)"), expected_nb, tier=1)
        self.assertEqual(eval_formula("=NEGBINOMDIST(0, 3, 1)"), 1.0)
        self.assertEqual(eval_formula("=NEGBINOMDIST(2, 3, 1)"), 0.0)
        assert_formula_error(self, "=NEGBINOMDIST(10, 5, 0.25, TRUE)", "#NAME?")
        assert_formula_error(self, "=NEGBINOMDIST(-0.5, 5, 0.25)", "#NUM!")
        assert_formula_error(self, "=NEGBINOMDIST(10, 0.9, 0.25)", "#NUM!")
        assert_formula_error(self, "=NEGBINOMDIST(10, 5, 0)", "#NUM!")
        assert_formula_error(self, "=NEGBINOMDIST(10, 5, 1.1)", "#NUM!")

        # POISSON
        assert_excel_close(self, eval_formula("=POISSON(2, 5, TRUE)"), sp.poisson_cdf(2, 5.0), tier=1)
        assert_excel_close(self, eval_formula("=POISSON(2, 5, FALSE)"), sp.poisson_pmf(2, 5.0), tier=1)
        assert_excel_close(self, eval_formula("=POISSON(2.9, 5, FALSE)"), sp.poisson_pmf(2, 5.0), tier=1)
        self.assertEqual(eval_formula("=POISSON(0, 0, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=POISSON(2, 0, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=POISSON(2, 0, TRUE)"), 1.0)
        assert_formula_error(self, "=POISSON(-0.5, 5, FALSE)", "#NUM!")
        assert_formula_error(self, "=POISSON(2, -1, TRUE)", "#NUM!")

    def test_tdist_tinv_and_ttest(self):
        # TDIST: x >= 0, tails in {1, 2}
        assert_excel_close(self, eval_formula("=TDIST(1.959964, 60, 1)"), sp.t_cdf(-1.959964, 60.0), tier=1)
        assert_excel_close(self, eval_formula("=TDIST(1.959964, 60, 2)"), 2.0 * sp.t_cdf(-1.959964, 60.0), tier=1)
        assert_excel_close(self, eval_formula("=TDIST(1.959964, 60.8, 2.7)"), 2.0 * sp.t_cdf(-1.959964, 60.0), tier=1)
        self.assertEqual(eval_formula("=TDIST(0, 10, 1)"), 0.5)
        self.assertEqual(eval_formula("=TDIST(0, 10, 2)"), 1.0)
        assert_formula_error(self, "=TDIST(-1, 10, 1)", "#NUM!")
        assert_formula_error(self, "=TDIST(1, 0.9, 1)", "#NUM!")
        assert_formula_error(self, "=TDIST(1, 10, 0)", "#NUM!")
        assert_formula_error(self, "=TDIST(1, 10, 3)", "#NUM!")

        # TINV: TWO-TAILED inverse!
        p_t60 = 2.0 * sp.t_cdf(-1.96, 60.0)
        assert_excel_close(self, eval_formula(f"=TINV({p_t60!r}, 60)"), 1.96, tier=2)
        self.assertEqual(eval_formula("=TINV(1, 10)"), 0.0)
        for df in (1, 2, 10, 60):
            for p in (1e-6, 0.01, 0.05, 0.5, 0.9):
                t = eval_formula(f"=TINV({p!r}, {df})")
                assert_excel_close(self, eval_formula(f"=TDIST({t!r}, {df}, 2)"), p, tier=2)
        assert_formula_error(self, "=TINV(0, 10)", "#NUM!")
        assert_formula_error(self, "=TINV(1.1, 10)", "#NUM!")
        assert_formula_error(self, "=TINV(0.05, 0.5)", "#NUM!")

        # TTEST: paired (1), homoscedastic (2), Welch (3)
        cells = {
            "A1": 3, "A2": 4, "A3": 5, "A4": 8, "A5": 9, "A6": 1, "A7": 2, "A8": 4, "A9": 5,
            "B1": 6, "B2": 19, "B3": 3, "B4": 2, "B5": 14, "B6": 4, "B7": 5, "B8": 17, "B9": 1,
        }
        assert_excel_close(self, eval_formula("=TTEST(A1:A9, B1:B9, 2, 1)", cells), 0.19601578492528193, tier=1)
        assert_excel_close(self, eval_formula("=TTEST(A1:A9, B1:B9, 1, 1)", cells), 0.5 * 0.19601578492528193, tier=1)
        assert_excel_close(self, eval_formula("=TTEST(A1:A9, B1:B9, 2, 2)", cells), 0.19199588676039647, tier=1)
        assert_excel_close(self, eval_formula("=TTEST(A1:A9, B1:B9, 2, 3)", cells), 0.2022939233686748, tier=1)
        # Unequal lengths permitted for types 2 and 3, rejected (#N/A) for type 1
        self.assertTrue(0.0 < eval_formula("=TTEST(A1:A7, B1:B9, 2, 2)", cells) < 1.0)
        self.assertTrue(0.0 < eval_formula("=TTEST(A1:A7, B1:B9, 2, 3)", cells) < 1.0)
        assert_formula_error(self, "=TTEST(A1:A7, B1:B9, 2, 1)", "#N/A", cells)
        assert_formula_error(self, "=TTEST(A1:A9, B1:B9, 3, 1)", "#NUM!", cells)
        assert_formula_error(self, "=TTEST(A1:A9, B1:B9, 2, 4)", "#NUM!", cells)


class TestDescriptiveAndOrderStatsCompat(unittest.TestCase):
    def test_covar_population_vs_sample(self):
        cells = {
            "A1": 3, "A2": 2, "A3": 4, "A4": 5, "A5": 6,
            "B1": 9, "B2": 7, "B3": 12, "B4": 15, "B5": 17,
        }
        # Population covariance = 5.2 (NOT sample covariance 6.5!)
        assert_excel_close(self, eval_formula("=COVAR(A1:A5, B1:B5)", cells), 5.2, tier=1)
        # Dynamic OFFSET reference
        assert_excel_close(self, eval_formula("=COVAR(OFFSET(A1,0,0,5,1), B1:B5)", cells), 5.2, tier=1)
        # Skips non-numeric pairs
        cells_mix = {**cells, "A6": "txt", "B6": 99, "A7": True, "B7": 100}
        assert_excel_close(self, eval_formula("=COVAR(A1:A7, B1:B7)", cells_mix), 5.2, tier=1)
        assert_formula_error(self, "=COVAR(A1:A4, B1:B5)", "#N/A", cells)
        assert_formula_error(self, "=COVAR(A6:A7, B6:B7)", "#DIV/0!", cells_mix)
        assert_formula_error(self, "=COVAR(A1:A2, B1:B2)", "#DIV/0!", {"A1": "=1/0", "A2": 2, "B1": 3, "B2": 4})

    def test_mode_percentile_percentrank_quartile_rank(self):
        # MODE
        self.assertEqual(eval_formula("=MODE(5, 2, 5, 2, 9)"), 5.0)
        self.assertEqual(eval_formula("=MODE(2, 5, 5, 2, 9)"), 2.0)
        cells = {"A1": 5, "A2": "txt", "A3": True, "A4": 5, "A5": None, "A6": 2}
        self.assertEqual(eval_formula("=MODE(A1:A6)", cells), 5.0)
        assert_formula_error(self, "=MODE(1, 2, 3)", "#N/A")
        assert_formula_error(self, "=MODE(A2:A3)", "#N/A", cells)

        # PERCENTILE (inclusive)
        p_cells = {"A1": 1, "A2": 2, "A3": 3, "A4": 4}
        self.assertEqual(eval_formula("=PERCENTILE(A1:A4, 0)", p_cells), 1.0)
        assert_excel_close(self, eval_formula("=PERCENTILE(A1:A4, 0.25)", p_cells), 1.75, tier=1)
        assert_excel_close(self, eval_formula("=PERCENTILE(A1:A4, 0.5)", p_cells), 2.5, tier=1)
        self.assertEqual(eval_formula("=PERCENTILE(A1:A4, 1)", p_cells), 4.0)
        assert_formula_error(self, "=PERCENTILE(A1:A4, -0.01)", "#NUM!", p_cells)
        assert_formula_error(self, "=PERCENTILE(A1:A4, 1.01)", "#NUM!", p_cells)
        assert_formula_error(self, "=PERCENTILE(B1:B4, 0.5)", "#NUM!", p_cells)

        # PERCENTRANK (inclusive)
        pr_cells = {"A1": 1, "A2": 2, "A3": 2, "A4": 4}
        self.assertEqual(eval_formula("=PERCENTRANK(A1:A4, 1)", pr_cells), 0.0)
        self.assertEqual(eval_formula("=PERCENTRANK(A1:A4, 4)", pr_cells), 1.0)
        self.assertEqual(eval_formula("=PERCENTRANK(A1:A4, 2)", pr_cells), 0.333)
        self.assertEqual(eval_formula("=PERCENTRANK(A1:A4, 2, )", pr_cells), 0.333)
        self.assertEqual(eval_formula("=PERCENTRANK(A1:A4, 3, 4)", pr_cells), 0.8333)
        assert_formula_error(self, "=PERCENTRANK(A1:A4, 5)", "#N/A", pr_cells)
        assert_formula_error(self, "=PERCENTRANK(A1:A4, 2, 0)", "#NUM!", pr_cells)
        assert_formula_error(self, "=PERCENTRANK(B1:B4, 2)", "#NUM!", pr_cells)

        # QUARTILE (inclusive)
        q_cells = {"A1": 1, "A2": 2, "A3": 4, "A4": 7, "A5": 8, "A6": 9, "A7": 10, "A8": 12}
        self.assertEqual(eval_formula("=QUARTILE(A1:A8, 0)", q_cells), 1.0)
        assert_excel_close(self, eval_formula("=QUARTILE(A1:A8, 1)", q_cells), 3.5, tier=1)
        assert_excel_close(self, eval_formula("=QUARTILE(A1:A8, 1.9)", q_cells), 3.5, tier=1)
        assert_excel_close(self, eval_formula("=QUARTILE(A1:A8, 2)", q_cells), 7.5, tier=1)
        assert_excel_close(self, eval_formula("=QUARTILE(A1:A8, 3)", q_cells), 9.25, tier=1)
        self.assertEqual(eval_formula("=QUARTILE(A1:A8, 4)", q_cells), 12.0)
        assert_formula_error(self, "=QUARTILE(A1:A8, -0.5)", "#NUM!", q_cells)
        assert_formula_error(self, "=QUARTILE(A1:A8, 4.5)", "#NUM!", q_cells)
        assert_formula_error(self, "=QUARTILE(A1:A8, 5)", "#NUM!", q_cells)
        assert_formula_error(self, "=QUARTILE(B1:B4, 1)", "#NUM!", q_cells)

        # RANK (same as RANK.EQ)
        r_cells = {"A1": 7, "A2": 3.5, "A3": 3.5, "A4": 1, "A5": 2}
        self.assertEqual(eval_formula("=RANK(7, A1:A5)", r_cells), 1.0)
        self.assertEqual(eval_formula("=RANK(3.5, A1:A5)", r_cells), 2.0)
        self.assertEqual(eval_formula("=RANK(3.5, A1:A5, )", r_cells), 2.0)
        self.assertEqual(eval_formula("=RANK(3.5, A1:A5, 0)", r_cells), 2.0)
        self.assertEqual(eval_formula("=RANK(3.5, A1:A5, 1)", r_cells), 3.0)
        # Nonzero fractional order must still mean ascending (not truncated to 0!)
        self.assertEqual(eval_formula("=RANK(3.5, A1:A5, 0.5)", r_cells), 3.0)
        self.assertEqual(eval_formula("=RANK(2, (A1:A3, A4:A5))", r_cells), 4.0)
        assert_formula_error(self, "=RANK(99, A1:A5)", "#N/A", r_cells)

    def test_stdev_stdevp_var_varp_and_ztest(self):
        # Sample vs Population
        assert_excel_close(self, eval_formula("=VAR(1, 2, 3, 4)"), 5.0 / 3.0, tier=1)
        assert_excel_close(self, eval_formula("=VARP(1, 2, 3, 4)"), 1.25, tier=1)
        assert_excel_close(self, eval_formula("=STDEV(1, 2, 3, 4)"), math.sqrt(5.0 / 3.0), tier=1)
        assert_excel_close(self, eval_formula("=STDEVP(1, 2, 3, 4)"), math.sqrt(1.25), tier=1)
        # Compensated numerical stability on large offset
        assert_excel_close(self, eval_formula("=VAR(1000000001, 1000000002, 1000000003)"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=STDEV(1000000001, 1000000002, 1000000003)"), 1.0, tier=1)
        # Single value: pop = 0, sample = #DIV/0!
        self.assertEqual(eval_formula("=VARP(42)"), 0.0)
        self.assertEqual(eval_formula("=STDEVP(42)"), 0.0)
        assert_formula_error(self, "=VAR(42)", "#DIV/0!")
        assert_formula_error(self, "=STDEV(42)", "#DIV/0!")
        # Range ignores text/bool/blank; direct args coerce bool/numeric text
        mix = {"A1": 0, "A2": "ignore", "A3": True, "A4": 2, "A5": 4}
        self.assertEqual(eval_formula("=VAR(A1:A5)", mix), 4.0)
        self.assertEqual(eval_formula("=STDEV(A1:A5)", mix), 2.0)
        self.assertEqual(eval_formula('=VAR(0, "2", 4)'), 4.0)
        self.assertEqual(eval_formula("=VARP(TRUE, FALSE)"), 0.25)
        assert_formula_error(self, '=STDEV("bad", 1, 2)', "#VALUE!")
        assert_formula_error(self, "=VARP(A2:A3)", "#DIV/0!", mix)

        # ZTEST
        z_cells = {f"A{i}": v for i, v in enumerate((3, 6, 7, 8, 6, 5, 4, 2, 1, 9), start=1)}
        assert_excel_close(self, eval_formula("=ZTEST(A1:A10, 4)", z_cells), 0.09057419685136381, tier=1)
        assert_excel_close(self, eval_formula("=ZTEST(A1:A10, 4, )", z_cells), 0.09057419685136381, tier=1)
        assert_excel_close(self, eval_formula("=ZTEST(A1:A10, 6)", z_cells), 0.8630433891295299, tier=1)
        expected_sigma = sp.norm_cdf(-(1.1 / (2.5 / math.sqrt(10.0))))
        assert_excel_close(self, eval_formula("=ZTEST(A1:A10, 4, 2.5)", z_cells), expected_sigma, tier=1)
        # Single value with explicit sigma works; without sigma -> #DIV/0!
        assert_excel_close(self, eval_formula("=ZTEST(A1, 3, 2)", z_cells), 0.5, tier=1)
        assert_formula_error(self, "=ZTEST(A1, 3)", "#DIV/0!", z_cells)
        assert_formula_error(self, "=ZTEST(B1:B5, 4)", "#N/A", z_cells)
        assert_formula_error(self, "=ZTEST(A1:A10, 4, 0)", "#DIV/0!", z_cells)
        assert_formula_error(self, "=ZTEST(A1:A10, 4, -1)", "#NUM!", z_cells)

    def test_text_coercion_and_error_propagation(self):
        assert_excel_close(self, eval_formula('=NORMSDIST("0")'), 0.5, tier=1)
        assert_formula_error(self, '=NORMSDIST("abc")', "#VALUE!")
        assert_formula_error(self, "=CHIDIST(1/0, 5)", "#DIV/0!")
        assert_formula_error(self, "=TDIST(#N/A, 5, 1)", "#N/A")
        assert_formula_error(self, '=BINOMDIST(1, 2, 0.5, "notabool")', "#VALUE!")


if __name__ == "__main__":
    unittest.main()
