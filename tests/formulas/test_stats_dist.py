# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive tests for Excel probability distribution and hypothesis-test functions (Phase 4B-3)."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.xlsx_future_functions import FUTURE as XLFN_FUTURE

from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)

load_module("fn_stats_dist")

EXPECTED_FUNCTIONS = {
    "BETA.DIST",
    "BETA.INV",
    "BINOM.DIST",
    "BINOM.DIST.RANGE",
    "BINOM.INV",
    "CHISQ.DIST",
    "CHISQ.DIST.RT",
    "CHISQ.INV",
    "CHISQ.INV.RT",
    "CHISQ.TEST",
    "CONFIDENCE.NORM",
    "CONFIDENCE.T",
    "EXPON.DIST",
    "F.DIST",
    "F.DIST.RT",
    "F.INV",
    "F.INV.RT",
    "F.TEST",
    "GAMMA",
    "GAMMA.DIST",
    "GAMMA.INV",
    "GAMMALN",
    "GAMMALN.PRECISE",
    "GAUSS",
    "HYPGEOM.DIST",
    "LOGNORM.DIST",
    "LOGNORM.INV",
    "NEGBINOM.DIST",
    "NORM.DIST",
    "NORM.INV",
    "NORM.S.DIST",
    "NORM.S.INV",
    "PHI",
    "POISSON.DIST",
    "T.DIST",
    "T.DIST.2T",
    "T.DIST.RT",
    "T.INV",
    "T.INV.2T",
    "T.TEST",
    "WEIBULL.DIST",
    "Z.TEST",
}

EXPECTED_REF_FUNCTIONS = {"CHISQ.TEST", "F.TEST", "T.TEST", "Z.TEST"}


class RegistrationAndCatalogTests(unittest.TestCase):
    def test_all_42_functions_registered_with_expected_metadata(self):
        mod = load_module("fn_stats_dist")
        registered = {
            name: spec
            for name, spec in REGISTRY.items()
            if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(set(registered), EXPECTED_FUNCTIONS)
        self.assertEqual(len(registered), 42)
        for name, spec in registered.items():
            self.assertFalse(spec.volatile, name)
            self.assertFalse(spec.dynamic_precedents, name)
            self.assertEqual(spec.category, "Statistical", name)
            expected_xlfn = "_xlfn." if name != "GAMMALN" else None
            self.assertEqual(spec.xlfn, expected_xlfn, name)
            self.assertEqual(name in XLFN_FUTURE, expected_xlfn is not None, name)
            if name in EXPECTED_REF_FUNCTIONS:
                self.assertTrue(spec.takes_refs, name)
                self.assertFalse(spec.array_lifting, name)
            else:
                self.assertFalse(spec.takes_refs, name)
                self.assertTrue(spec.array_lifting, name)

    def test_verify_module_catalog_and_exact_equality(self):
        verify_module_catalog(self, "fn_stats_dist")
        mod = load_module("fn_stats_dist")
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for spec in sorted(specs, key=lambda s: s.name):
                for example in spec.examples:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"exact-{idx}",
                            "expected_state": book.state(),
                            "cells": [*example.get("inputs", []), {"row": 1, "col": 1, "source": example["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")


class NormalFamilyTests(unittest.TestCase):
    def test_norm_dist_and_inv(self):
        # Microsoft Excel docs: NORM.DIST(42, 40, 1.5, TRUE) = 0.9087887802741321
        assert_excel_close(self, eval_formula("=NORM.DIST(42, 40, 1.5, TRUE)"), 0.9087887802741321, tier=1)
        assert_excel_close(self, eval_formula("=NORM.DIST(42, 40, 1.5, FALSE)"), 0.10934004978399577, tier=1)
        self.assertEqual(eval_formula("=NORM.DIST(10, 10, 2.5, TRUE)"), 0.5)
        # Round-trip including extreme tails
        for p in (1e-12, 1e-6, 0.025, 0.5, 0.975, 1.0 - 1e-6, 1.0 - 1e-12):
            x = eval_formula(f"=NORM.INV({p!r}, 40, 1.5)")
            p_back = eval_formula("=NORM.DIST(A1, 40, 1.5, TRUE)", {"A1": x})
            assert_excel_close(self, p_back, p, tier=1)
        # Extreme standardized z overflow -> clean CDF 0/1 and PDF 0
        self.assertEqual(eval_formula("=NORM.DIST(1E308, 0, 1E-10, TRUE)"), 1.0)
        self.assertEqual(eval_formula("=NORM.DIST(-1E308, 0, 1E-10, TRUE)"), 0.0)
        self.assertEqual(eval_formula("=NORM.DIST(1E308, 0, 1E-10, FALSE)"), 0.0)
        # Domain errors
        assert_formula_error(self, "=NORM.DIST(1, 0, 0, TRUE)", "#NUM!")
        assert_formula_error(self, "=NORM.DIST(1, 0, -2, FALSE)", "#NUM!")
        assert_formula_error(self, "=NORM.INV(0, 0, 1)", "#NUM!")
        assert_formula_error(self, "=NORM.INV(1, 0, 1)", "#NUM!")
        assert_formula_error(self, "=NORM.INV(0.5, 0, 0)", "#NUM!")

    def test_norm_s_dist_inv_gauss_phi(self):
        self.assertEqual(eval_formula("=NORM.S.DIST(0, TRUE)"), 0.5)
        assert_excel_close(self, eval_formula("=NORM.S.DIST(1.333333, TRUE)"), 0.908788725604095, tier=1)
        assert_excel_close(self, eval_formula("=NORM.S.DIST(1.333333, FALSE)"), 0.16401014756936722, tier=1)
        self.assertEqual(eval_formula("=NORM.S.INV(0.5)"), 0.0)
        assert_excel_close(self, eval_formula("=NORM.S.INV(0.975)"), 1.959963984540054, tier=1)
        assert_formula_error(self, "=NORM.S.INV(0)", "#NUM!")
        assert_formula_error(self, "=NORM.S.INV(1)", "#NUM!")

        # GAUSS(z) = Phi(z) - 0.5
        self.assertEqual(eval_formula("=GAUSS(0)"), 0.0)
        assert_excel_close(self, eval_formula("=GAUSS(2)"), 0.4772498680518208, tier=1)
        assert_excel_close(self, eval_formula("=GAUSS(-2)"), -0.4772498680518208, tier=1)
        # Small z without cancellation near 0: GAUSS(1e-10) ~ 1e-10 / sqrt(2*pi)
        assert_excel_close(self, eval_formula("=GAUSS(1E-10)"), 1e-10 / math.sqrt(2.0 * math.pi), tier=1)

        # PHI(x) = norm_pdf(x)
        assert_excel_close(self, eval_formula("=PHI(0)"), 1.0 / math.sqrt(2.0 * math.pi), tier=1)
        assert_excel_close(self, eval_formula("=PHI(0.75)"), 0.30113743215480443, tier=1)
        self.assertEqual(eval_formula("=PHI(2)"), eval_formula("=PHI(-2)"))

    def test_confidence_norm_and_t(self):
        # Microsoft Excel docs: CONFIDENCE.NORM(0.05, 2.5, 50) = 0.692951912174839
        assert_excel_close(self, eval_formula("=CONFIDENCE.NORM(0.05, 2.5, 50)"), 0.692951912174839, tier=1)
        # Truncation of size: 50.9 -> 50
        self.assertEqual(
            eval_formula("=CONFIDENCE.NORM(0.05, 2.5, 50.9)"),
            eval_formula("=CONFIDENCE.NORM(0.05, 2.5, 50)"),
        )
        # size = 1 valid for CONFIDENCE.NORM
        assert_excel_close(self, eval_formula("=CONFIDENCE.NORM(0.05, 1, 1)"), 1.959963984540054, tier=1)
        assert_formula_error(self, "=CONFIDENCE.NORM(0, 2.5, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE.NORM(1, 2.5, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE.NORM(0.05, 0, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE.NORM(0.05, 2.5, 0.9)", "#NUM!")

        # Microsoft Excel docs: CONFIDENCE.T(0.05, 1, 50) = 0.28419685549572965
        assert_excel_close(self, eval_formula("=CONFIDENCE.T(0.05, 1, 50)"), 0.28419685549572965, tier=1)
        self.assertEqual(
            eval_formula("=CONFIDENCE.T(0.05, 1, 50.7)"),
            eval_formula("=CONFIDENCE.T(0.05, 1, 50)"),
        )
        # size = 1 (or 1.9 truncated to 1) -> #DIV/0!, size < 1 -> #NUM!
        assert_formula_error(self, "=CONFIDENCE.T(0.05, 1, 1)", "#DIV/0!")
        assert_formula_error(self, "=CONFIDENCE.T(0.05, 1, 1.9)", "#DIV/0!")
        assert_formula_error(self, "=CONFIDENCE.T(0.05, 1, 0.9)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE.T(0, 1, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE.T(1, 1, 50)", "#NUM!")
        assert_formula_error(self, "=CONFIDENCE.T(0.05, -1, 50)", "#NUM!")


class GammaFamilyTests(unittest.TestCase):
    def test_gamma_and_gammaln(self):
        self.assertEqual(eval_formula("=GAMMA(1)"), 1.0)
        self.assertEqual(eval_formula("=GAMMA(5)"), 24.0)
        assert_excel_close(self, eval_formula("=GAMMA(2.5)"), 1.329340388179137, tier=1)
        assert_excel_close(self, eval_formula("=GAMMA(-0.5)"), -2.0 * math.sqrt(math.pi), tier=1)
        assert_excel_close(self, eval_formula("=GAMMA(-3.75)"), math.gamma(-3.75), tier=1)
        for bad in ("0", "-1", "-2", "-10", "172"):
            assert_formula_error(self, f"=GAMMA({bad})", "#NUM!")

        self.assertEqual(eval_formula("=GAMMALN(1)"), 0.0)
        self.assertEqual(eval_formula("=GAMMALN(2)"), 0.0)
        self.assertEqual(eval_formula("=GAMMALN.PRECISE(1)"), 0.0)
        for x in (0.25, 4.0, 4.5, 50.0, 1000.0):
            g1 = eval_formula(f"=GAMMALN({x})")
            g2 = eval_formula(f"=GAMMALN.PRECISE({x})")
            self.assertEqual(g1, g2)
            assert_excel_close(self, g1, math.lgamma(x), tier=1)
        for bad in ("0", "-0.5", "-3"):
            assert_formula_error(self, f"=GAMMALN({bad})", "#NUM!")
            assert_formula_error(self, f"=GAMMALN.PRECISE({bad})", "#NUM!")

    def test_gamma_dist_and_inv(self):
        # Microsoft Excel docs: GAMMA.DIST(10.00001131, 9, 2, FALSE/TRUE)
        # Verify beta is SCALE parameter: Gamma(1, beta) == Exponential(rate = 1/beta)
        for x in (0.5, 2.0, 7.5):
            assert_excel_close(
                self,
                eval_formula(f"=GAMMA.DIST({x}, 1, 4, TRUE)"),
                eval_formula(f"=EXPON.DIST({x}, 0.25, TRUE)"),
                tier=1,
            )
            assert_excel_close(
                self,
                eval_formula(f"=GAMMA.DIST({x}, 1, 4, FALSE)"),
                eval_formula(f"=EXPON.DIST({x}, 0.25, FALSE)"),
                tier=1,
            )
        # Microsoft docs example: GAMMA.DIST(10.00001131, 9, 2, FALSE/TRUE)
        assert_excel_close(self, eval_formula("=GAMMA.DIST(10.00001131, 9, 2, FALSE)"), 0.032639130418294, tier=1)
        assert_excel_close(self, eval_formula("=GAMMA.DIST(10.00001131, 9, 2, TRUE)"), 0.06809400386978748, tier=1)
        # x = 0 boundaries
        self.assertEqual(eval_formula("=GAMMA.DIST(0, 2, 3, TRUE)"), 0.0)
        self.assertEqual(eval_formula("=GAMMA.DIST(0, 2, 3, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=GAMMA.DIST(0, 1, 4, FALSE)"), 0.25)
        assert_formula_error(self, "=GAMMA.DIST(0, 0.5, 2, FALSE)", "#NUM!")
        # GAMMA.INV boundaries & round-trips
        self.assertEqual(eval_formula("=GAMMA.INV(0, 9, 2)"), 0.0)
        assert_excel_close(self, eval_formula("=GAMMA.INV(0.06809400386978748, 9, 2)"), 10.00001131, tier=2)
        for alpha, beta in ((0.5, 2.0), (2.5, 0.4), (50.0, 3.0)):
            for p in (1e-8, 0.05, 0.5, 0.95, 1.0 - 1e-8):
                x = eval_formula(f"=GAMMA.INV({p!r}, {alpha}, {beta})")
                p_back = eval_formula(f"=GAMMA.DIST(A1, {alpha}, {beta}, TRUE)", {"A1": x})
                assert_excel_close(self, p_back, p, tier=2)
        # Domain errors
        assert_formula_error(self, "=GAMMA.DIST(-1, 2, 1, TRUE)", "#NUM!")
        assert_formula_error(self, "=GAMMA.DIST(1, 0, 1, TRUE)", "#NUM!")
        assert_formula_error(self, "=GAMMA.DIST(1, 2, 0, TRUE)", "#NUM!")
        assert_formula_error(self, "=GAMMA.INV(-0.1, 2, 1)", "#NUM!")
        assert_formula_error(self, "=GAMMA.INV(1, 2, 1)", "#NUM!")
        assert_formula_error(self, "=GAMMA.INV(0.5, 0, 1)", "#NUM!")
        assert_formula_error(self, "=GAMMA.INV(0.5, 2, -1)", "#NUM!")


class BetaFamilyTests(unittest.TestCase):
    def test_beta_dist_and_inv(self):
        # Microsoft Excel docs: BETA.DIST(2, 8, 10, TRUE, 1, 3) = 0.6854705810546875
        assert_excel_close(self, eval_formula("=BETA.DIST(2, 8, 10, TRUE, 1, 3)"), 0.6854705810546875, tier=1)
        assert_excel_close(self, eval_formula("=BETA.DIST(2, 8, 10, FALSE, 1, 3)"), 1.4837646484375, tier=1)
        # Default [A=0, B=1] and omitted A with explicit B
        self.assertEqual(eval_formula("=BETA.DIST(0.5, 1, 1, TRUE)"), 0.5)
        self.assertEqual(eval_formula("=BETA.DIST(0.5, 1, 1, FALSE)"), 1.0)
        assert_excel_close(
            self,
            eval_formula("=BETA.DIST(1.5, 2, 3, TRUE, , 2)"),
            eval_formula("=BETA.DIST(0.75, 2, 3, TRUE)"),
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=BETA.INV(0.5, 2, 3, , 2)"),
            2.0 * eval_formula("=BETA.INV(0.5, 2, 3)"),
            tier=1,
        )
        # Endpoint PDF boundaries
        self.assertEqual(eval_formula("=BETA.DIST(0, 1, 3, FALSE)"), 3.0)
        self.assertEqual(eval_formula("=BETA.DIST(1, 4, 1, FALSE)"), 4.0)
        self.assertEqual(eval_formula("=BETA.DIST(0, 2, 3, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=BETA.DIST(1, 2, 3, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=BETA.DIST(1, 1, 3, FALSE, 1, 5)"), 0.75)
        assert_formula_error(self, "=BETA.DIST(0, 0.5, 2, FALSE)", "#NUM!")
        assert_formula_error(self, "=BETA.DIST(1, 2, 0.5, FALSE)", "#NUM!")
        # Large alpha, beta PDF accuracy (tests cancellation-free f_pdf path)
        assert_excel_close(
            self,
            eval_formula("=BETA.DIST(0.5, 500, 500, FALSE)"),
            math.exp(math.lgamma(1000) - 2 * math.lgamma(500) - 998 * math.log(2)),
            tier=2,
        )
        # BETA.INV round-trips including shifted [A, B]
        assert_excel_close(self, eval_formula("=BETA.INV(0.6854705810546875, 8, 10, 1, 3)"), 2.0, tier=2)
        for p in (1e-8, 0.1, 0.5, 0.9, 1.0 - 1e-8):
            x = eval_formula(f"=BETA.INV({p!r}, 2.5, 5.5, -10, 20)")
            p_back = eval_formula("=BETA.DIST(A1, 2.5, 5.5, TRUE, -10, 20)", {"A1": x})
            assert_excel_close(self, p_back, p, tier=2)
        # Domain errors
        assert_formula_error(self, "=BETA.DIST(-0.1, 2, 3, TRUE)", "#NUM!")
        assert_formula_error(self, "=BETA.DIST(1.1, 2, 3, TRUE)", "#NUM!")
        assert_formula_error(self, "=BETA.DIST(2, 2, 3, TRUE, 3, 1)", "#NUM!")
        assert_formula_error(self, "=BETA.DIST(1, 2, 3, TRUE, 1, 1)", "#NUM!")
        assert_formula_error(self, "=BETA.DIST(0.5, 0, 3, TRUE)", "#NUM!")
        assert_formula_error(self, "=BETA.INV(0, 2, 3)", "#NUM!")
        assert_formula_error(self, "=BETA.INV(1, 2, 3)", "#NUM!")
        assert_formula_error(self, "=BETA.INV(0.5, 2, 3, 5, 5)", "#NUM!")
        assert_formula_error(self, "=BETA.INV(0.5, 2, 3, 6, 5)", "#NUM!")


class ChiSquareFamilyTests(unittest.TestCase):
    def test_chisq_dist_and_inv(self):
        # Microsoft Excel docs: CHISQ.DIST(0.5, 1, TRUE) = 0.5204998778130465
        assert_excel_close(self, eval_formula("=CHISQ.DIST(0.5, 1, TRUE)"), 0.5204998778130465, tier=1)
        assert_excel_close(self, eval_formula("=CHISQ.DIST(2, 3, FALSE)"), 0.2075537487102974, tier=1)
        assert_excel_close(self, eval_formula("=CHISQ.DIST.RT(18.307, 10)"), 0.05000058909139826, tier=1)
        # Left + right tail complementarity
        for x, df in ((0.5, 1), (3.7, 5), (25.0, 20), (500.0, 500)):
            left = eval_formula(f"=CHISQ.DIST({x}, {df}, TRUE)")
            right = eval_formula(f"=CHISQ.DIST.RT({x}, {df})")
            assert_excel_close(self, left + right, 1.0, tier=1)
        # df truncation
        self.assertEqual(eval_formula("=CHISQ.DIST(3, 4.9, TRUE)"), eval_formula("=CHISQ.DIST(3, 4, TRUE)"))
        self.assertEqual(eval_formula("=CHISQ.DIST.RT(3, 4.9)"), eval_formula("=CHISQ.DIST.RT(3, 4)"))
        # x = 0 boundaries
        self.assertEqual(eval_formula("=CHISQ.DIST(0, 2, FALSE)"), 0.5)
        self.assertEqual(eval_formula("=CHISQ.DIST(0, 3, FALSE)"), 0.0)
        assert_formula_error(self, "=CHISQ.DIST(0, 1, FALSE)", "#NUM!")
        # Inverses & boundaries
        self.assertEqual(eval_formula("=CHISQ.INV(0, 5)"), 0.0)
        self.assertEqual(eval_formula("=CHISQ.INV.RT(1, 5)"), 0.0)
        assert_excel_close(self, eval_formula("=CHISQ.INV(0.93, 1)"), 3.283020286473263, tier=2)
        assert_excel_close(self, eval_formula("=CHISQ.INV.RT(0.05, 10)"), 18.307038053275146, tier=2)
        for df in (1, 2, 10, 100):
            for p in (1e-8, 0.05, 0.5, 0.95, 1.0 - 1e-8):
                x = eval_formula(f"=CHISQ.INV({p!r}, {df})")
                assert_excel_close(self, eval_formula(f"=CHISQ.DIST(A1, {df}, TRUE)", {"A1": x}), p, tier=2)
                x_rt = eval_formula(f"=CHISQ.INV.RT({p!r}, {df})")
                assert_excel_close(self, eval_formula(f"=CHISQ.DIST.RT(A1, {df})", {"A1": x_rt}), p, tier=2)
        # Domain errors
        assert_formula_error(self, "=CHISQ.DIST(-0.1, 2, TRUE)", "#NUM!")
        assert_formula_error(self, "=CHISQ.DIST(1, 0, TRUE)", "#NUM!")
        assert_formula_error(self, "=CHISQ.DIST(1, 10000000001, TRUE)", "#NUM!")
        assert_formula_error(self, "=CHISQ.DIST.RT(-1, 2)", "#NUM!")
        assert_formula_error(self, "=CHISQ.INV(-0.1, 2)", "#NUM!")
        assert_formula_error(self, "=CHISQ.INV(1, 2)", "#NUM!")
        assert_formula_error(self, "=CHISQ.INV.RT(0, 2)", "#NUM!")
        assert_formula_error(self, "=CHISQ.INV.RT(1.1, 2)", "#NUM!")


class FFamilyTests(unittest.TestCase):
    def test_f_dist_and_inv(self):
        # Microsoft Excel docs: F.DIST(15.20686486, 6, 4, TRUE/FALSE), F.DIST.RT
        assert_excel_close(self, eval_formula("=F.DIST(15.20686486, 6, 4, TRUE)"), 0.9899999999985832, tier=1)
        assert_excel_close(self, eval_formula("=F.DIST(15.20686486, 6, 4, FALSE)"), 0.0012237995987608916, tier=1)
        assert_excel_close(self, eval_formula("=F.DIST.RT(15.20686486, 6, 4)"), 0.010000000001416764, tier=1)
        # Reciprocal symmetry & relation to t^2
        assert_excel_close(
            self,
            eval_formula("=F.DIST(2.5, 5, 12, TRUE)"),
            eval_formula("=F.DIST.RT(0.4, 12, 5)"),
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=F.DIST.RT(4, 1, 10)"),
            eval_formula("=T.DIST.2T(2, 10)"),
            tier=1,
        )
        # x = 0 boundaries
        self.assertEqual(eval_formula("=F.DIST(0, 2, 5, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=F.DIST(0, 4, 5, FALSE)"), 0.0)
        assert_formula_error(self, "=F.DIST(0, 1, 5, FALSE)", "#NUM!")
        # Truncation
        self.assertEqual(eval_formula("=F.DIST(2, 5.9, 10.8, TRUE)"), eval_formula("=F.DIST(2, 5, 10, TRUE)"))
        # Inverses & round-trips
        self.assertEqual(eval_formula("=F.INV(0, 6, 4)"), 0.0)
        self.assertEqual(eval_formula("=F.INV.RT(1, 6, 4)"), 0.0)
        assert_excel_close(self, eval_formula("=F.INV(0.01, 6, 4)"), 0.1093099141245785, tier=2)
        assert_excel_close(self, eval_formula("=F.INV.RT(0.01, 6, 4)"), 15.206864861157128, tier=2)
        for p in (1e-8, 0.05, 0.5, 0.95, 1.0 - 1e-8):
            x = eval_formula(f"=F.INV({p!r}, 5, 12)")
            assert_excel_close(self, eval_formula("=F.DIST(A1, 5, 12, TRUE)", {"A1": x}), p, tier=2)
            x_rt = eval_formula(f"=F.INV.RT({p!r}, 5, 12)")
            assert_excel_close(self, eval_formula("=F.DIST.RT(A1, 5, 12)", {"A1": x_rt}), p, tier=2)
        # Domain errors
        assert_formula_error(self, "=F.DIST(-1, 2, 5, TRUE)", "#NUM!")
        assert_formula_error(self, "=F.DIST(1, 0, 5, TRUE)", "#NUM!")
        assert_formula_error(self, "=F.DIST(1, 2, 10000000001, TRUE)", "#NUM!")
        assert_formula_error(self, "=F.DIST.RT(-0.1, 2, 5)", "#NUM!")
        assert_formula_error(self, "=F.INV(-0.1, 2, 5)", "#NUM!")
        assert_formula_error(self, "=F.INV(1, 2, 5)", "#NUM!")
        assert_formula_error(self, "=F.INV.RT(0, 2, 5)", "#NUM!")
        assert_formula_error(self, "=F.INV.RT(1.1, 2, 5)", "#NUM!")


class StudentTFamilyTests(unittest.TestCase):
    def test_t_dist_and_inv(self):
        # Microsoft Excel docs: T.DIST(60, 1, TRUE) = 0.9946953263673741
        assert_excel_close(self, eval_formula("=T.DIST(60, 1, TRUE)"), 0.9946953263673741, tier=1)
        assert_excel_close(self, eval_formula("=T.DIST(8, 1, FALSE)"), 0.004897075172058341, tier=1)
        # Left-tailed vs right-tailed for negative & positive x
        for x in (-3.5, -1.0, 0.0, 1.0, 3.5):
            left = eval_formula(f"=T.DIST({x}, 10, TRUE)")
            right = eval_formula(f"=T.DIST.RT({x}, 10)")
            assert_excel_close(self, left + right, 1.0, tier=1)
        # Negative x in T.DIST.RT is allowed and > 0.5
        self.assertGreater(eval_formula("=T.DIST.RT(-2, 10)"), 0.95)
        # T.DIST.2T requires x >= 0 and equals 2 * T.DIST.RT(x, df)
        assert_excel_close(self, eval_formula("=T.DIST.2T(1.959999998, 60)"), 0.05464492997592041, tier=1)
        assert_excel_close(self, eval_formula("=T.DIST.2T(2.5, 12)"), 2.0 * eval_formula("=T.DIST.RT(2.5, 12)"), tier=1)
        assert_formula_error(self, "=T.DIST.2T(-0.01, 10)", "#NUM!")
        # T.INV and T.INV.2T
        assert_excel_close(self, eval_formula("=T.INV(0.75, 2)"), 0.816496580927726, tier=1)
        assert_excel_close(self, eval_formula("=T.INV(0.025, 10)"), -eval_formula("=T.INV.2T(0.05, 10)"), tier=1)
        assert_excel_close(self, eval_formula("=T.INV.2T(0.05464492997592041, 60)"), 1.959999998, tier=2)
        self.assertEqual(eval_formula("=T.INV.2T(1, 10)"), 0.0)
        # Truncation of df
        self.assertEqual(eval_formula("=T.DIST(1.5, 5.9, TRUE)"), eval_formula("=T.DIST(1.5, 5, TRUE)"))
        self.assertEqual(eval_formula("=T.INV(0.9, 5.9)"), eval_formula("=T.INV(0.9, 5)"))
        # Round-trips
        for df in (1, 2, 10, 1000):
            for p in (1e-8, 0.025, 0.5, 0.975, 1.0 - 1e-8):
                t_val = eval_formula(f"=T.INV({p!r}, {df})")
                assert_excel_close(self, eval_formula(f"=T.DIST(A1, {df}, TRUE)", {"A1": t_val}), p, tier=2)
        # Domain errors
        assert_formula_error(self, "=T.DIST(1, 0, TRUE)", "#NUM!")
        assert_formula_error(self, "=T.DIST.2T(1, 0)", "#NUM!")
        assert_formula_error(self, "=T.DIST.RT(1, 0)", "#NUM!")
        assert_formula_error(self, "=T.INV(0, 10)", "#NUM!")
        assert_formula_error(self, "=T.INV(1, 10)", "#NUM!")
        assert_formula_error(self, "=T.INV.2T(0, 10)", "#NUM!")
        assert_formula_error(self, "=T.INV.2T(1.01, 10)", "#NUM!")


class DiscreteDistributionTests(unittest.TestCase):
    def test_binom_dist_range_inv(self):
        # Microsoft Excel docs: BINOM.DIST(6, 10, 0.5, FALSE) = 0.205078125
        assert_excel_close(self, eval_formula("=BINOM.DIST(6, 10, 0.5, FALSE)"), 210.0 / 1024.0, tier=1)
        assert_excel_close(self, eval_formula("=BINOM.DIST(6, 10, 0.5, TRUE)"), 848.0 / 1024.0, tier=1)
        self.assertEqual(eval_formula("=BINOM.DIST(0, 0, 0.5, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=BINOM.DIST(0, 5, 0, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=BINOM.DIST(5, 5, 1, FALSE)"), 1.0)
        assert_excel_close(self, eval_formula("=BINOM.DIST(2.9, 4.8, 0.5, FALSE)"), 0.375, tier=1)
        assert_formula_error(self, "=BINOM.DIST(-1, 10, 0.5, FALSE)", "#NUM!")
        assert_formula_error(self, "=BINOM.DIST(11, 10, 0.5, FALSE)", "#NUM!")
        assert_formula_error(self, "=BINOM.DIST(5, 10, 1.1, FALSE)", "#NUM!")

        # BINOM.DIST.RANGE: 3-arg, omitted 4th arg, lower/upper/middle/wide windows
        assert_excel_close(
            self,
            eval_formula("=BINOM.DIST.RANGE(60, 0.75, 48)"),
            eval_formula("=BINOM.DIST(48, 60, 0.75, FALSE)"),
            tier=1,
        )
        self.assertEqual(
            eval_formula("=BINOM.DIST.RANGE(60, 0.75, 48, )"),
            eval_formula("=BINOM.DIST.RANGE(60, 0.75, 48)"),
        )
        self.assertEqual(eval_formula("=BINOM.DIST.RANGE(10, 0.3, 0, 10)"), 1.0)
        assert_excel_close(
            self,
            eval_formula("=BINOM.DIST.RANGE(10, 0.3, 0, 4)"),
            eval_formula("=BINOM.DIST(4, 10, 0.3, TRUE)"),
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=BINOM.DIST.RANGE(10, 0.3, 7, 10)"),
            1.0 - eval_formula("=BINOM.DIST(6, 10, 0.3, TRUE)"),
            tier=1,
        )
        # Wide window (> 64) on both lower and upper sides of mean
        wide_lo = eval_formula("=BINOM.DIST.RANGE(500, 0.5, 100, 200)")
        expected_lo = eval_formula("=BINOM.DIST(200, 500, 0.5, TRUE)-BINOM.DIST(99, 500, 0.5, TRUE)")
        assert_excel_close(self, wide_lo, expected_lo, tier=1)
        wide_hi = eval_formula("=BINOM.DIST.RANGE(500, 0.5, 300, 400)")
        assert_excel_close(self, wide_hi, wide_lo, tier=1)
        # Domain errors
        assert_formula_error(self, "=BINOM.DIST.RANGE(10, 0.5, 6, 4)", "#NUM!")
        assert_formula_error(self, "=BINOM.DIST.RANGE(10, 0.5, 0, 11)", "#NUM!")
        assert_formula_error(self, "=BINOM.DIST.RANGE(-1, 0.5, 0)", "#NUM!")

        # BINOM.INV
        self.assertEqual(eval_formula("=BINOM.INV(6, 0.5, 0.75)"), 4)
        self.assertEqual(eval_formula("=BINOM.INV(0, 0.5, 0.5)"), 0)
        self.assertEqual(eval_formula("=BINOM.INV(10, 0, 0.5)"), 0)
        self.assertEqual(eval_formula("=BINOM.INV(10, 1, 0.5)"), 10)
        k = eval_formula("=BINOM.INV(100, 0.3, 0.9)")
        self.assertGreaterEqual(eval_formula(f"=BINOM.DIST({k}, 100, 0.3, TRUE)"), 0.9)
        self.assertLess(eval_formula(f"=BINOM.DIST({k - 1}, 100, 0.3, TRUE)"), 0.9)
        assert_formula_error(self, "=BINOM.INV(6, 0.5, 0)", "#NUM!")
        assert_formula_error(self, "=BINOM.INV(6, 0.5, 1)", "#NUM!")
        assert_formula_error(self, "=BINOM.INV(-1, 0.5, 0.5)", "#NUM!")

    def test_poisson_hypgeom_negbinom(self):
        # POISSON.DIST: Microsoft Excel docs (2, 5, TRUE/FALSE)
        assert_excel_close(self, eval_formula("=POISSON.DIST(2, 5, FALSE)"), 0.08422433748856833, tier=1)
        assert_excel_close(self, eval_formula("=POISSON.DIST(2, 5, TRUE)"), 0.12465201948308113, tier=1)
        self.assertEqual(eval_formula("=POISSON.DIST(0, 0, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=POISSON.DIST(3, 0, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=POISSON.DIST(0, 0, TRUE)"), 1.0)
        self.assertEqual(eval_formula("=POISSON.DIST(2.9, 5, FALSE)"), eval_formula("=POISSON.DIST(2, 5, FALSE)"))
        assert_formula_error(self, "=POISSON.DIST(-1, 5, FALSE)", "#NUM!")
        assert_formula_error(self, "=POISSON.DIST(2, -1, FALSE)", "#NUM!")

        # HYPGEOM.DIST: Microsoft Excel docs (1, 4, 8, 20, FALSE/TRUE)
        assert_excel_close(self, eval_formula("=HYPGEOM.DIST(1, 4, 8, 20, FALSE)"), 1760.0 / 4845.0, tier=1)
        assert_excel_close(self, eval_formula("=HYPGEOM.DIST(1, 4, 8, 20, TRUE)"), (495.0 + 1760.0) / 4845.0, tier=1)
        # All Excel #NUM! support & parameter bounds
        assert_formula_error(self, "=HYPGEOM.DIST(0, 4, 8, 0, FALSE)", "#NUM!")
        assert_formula_error(self, "=HYPGEOM.DIST(0, 0, 8, 20, FALSE)", "#NUM!")
        assert_formula_error(self, "=HYPGEOM.DIST(0, 21, 8, 20, FALSE)", "#NUM!")
        assert_formula_error(self, "=HYPGEOM.DIST(0, 4, 0, 20, FALSE)", "#NUM!")
        assert_formula_error(self, "=HYPGEOM.DIST(0, 4, 21, 20, FALSE)", "#NUM!")
        assert_formula_error(self, "=HYPGEOM.DIST(-1, 4, 8, 20, FALSE)", "#NUM!")
        assert_formula_error(self, "=HYPGEOM.DIST(5, 4, 8, 20, FALSE)", "#NUM!")
        # sample_s < max(0, n - N + M): n=15, M=10, N=20 -> lo=5, so k=4 -> #NUM!
        assert_formula_error(self, "=HYPGEOM.DIST(4, 15, 10, 20, FALSE)", "#NUM!")

        # NEGBINOM.DIST: Microsoft Excel docs (10, 5, 0.25, FALSE/TRUE)
        expected_pmf = math.comb(14, 4) * (0.25**5) * (0.75**10)
        assert_excel_close(self, eval_formula("=NEGBINOM.DIST(10, 5, 0.25, FALSE)"), expected_pmf, tier=1)
        assert_excel_close(self, eval_formula("=NEGBINOM.DIST(10, 5, 0.25, TRUE)"), 0.3135140584781766, tier=1)
        self.assertEqual(eval_formula("=NEGBINOM.DIST(0, 5, 0, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=NEGBINOM.DIST(10, 5, 0, TRUE)"), 0.0)
        self.assertEqual(eval_formula("=NEGBINOM.DIST(0, 5, 1, FALSE)"), 1.0)
        self.assertEqual(eval_formula("=NEGBINOM.DIST(1, 5, 1, FALSE)"), 0.0)
        self.assertEqual(eval_formula("=NEGBINOM.DIST(1, 5, 1, TRUE)"), 1.0)
        assert_formula_error(self, "=NEGBINOM.DIST(-1, 5, 0.25, FALSE)", "#NUM!")
        assert_formula_error(self, "=NEGBINOM.DIST(10, 0, 0.25, FALSE)", "#NUM!")
        assert_formula_error(self, "=NEGBINOM.DIST(10, 5, -0.1, FALSE)", "#NUM!")
        assert_formula_error(self, "=NEGBINOM.DIST(10, 5, 1.1, FALSE)", "#NUM!")


class ContinuousElementaryTests(unittest.TestCase):
    def test_expon_weibull_lognorm(self):
        # EXPON.DIST: Microsoft Excel docs (0.2, 10, TRUE/FALSE)
        assert_excel_close(self, eval_formula("=EXPON.DIST(0.2, 10, TRUE)"), 1.0 - math.exp(-2.0), tier=1)
        assert_excel_close(self, eval_formula("=EXPON.DIST(0.2, 10, FALSE)"), 10.0 * math.exp(-2.0), tier=1)
        assert_formula_error(self, "=EXPON.DIST(-0.1, 1, TRUE)", "#NUM!")
        assert_formula_error(self, "=EXPON.DIST(1, 0, TRUE)", "#NUM!")

        # WEIBULL.DIST: Microsoft Excel docs (105, 20, 100, TRUE/FALSE)
        assert_excel_close(self, eval_formula("=WEIBULL.DIST(105, 20, 100, TRUE)"), 0.9295813900692769, tier=1)
        assert_excel_close(self, eval_formula("=WEIBULL.DIST(105, 20, 100, FALSE)"), 0.03558886402450435, tier=1)
        self.assertEqual(eval_formula("=WEIBULL.DIST(0, 1, 4, FALSE)"), 0.25)
        self.assertEqual(eval_formula("=WEIBULL.DIST(0, 2, 4, FALSE)"), 0.0)
        assert_formula_error(self, "=WEIBULL.DIST(0, 0.5, 4, FALSE)", "#NUM!")
        assert_formula_error(self, "=WEIBULL.DIST(-1, 2, 4, TRUE)", "#NUM!")
        assert_formula_error(self, "=WEIBULL.DIST(1, 0, 4, TRUE)", "#NUM!")
        assert_formula_error(self, "=WEIBULL.DIST(1, 2, 0, TRUE)", "#NUM!")

        # LOGNORM.DIST & LOGNORM.INV: Microsoft Excel docs (4, 3.5, 1.2)
        assert_excel_close(self, eval_formula("=LOGNORM.DIST(4, 3.5, 1.2, TRUE)"), 0.0390835557068005, tier=1)
        assert_excel_close(self, eval_formula("=LOGNORM.DIST(4, 3.5, 1.2, FALSE)"), 0.01761759668181924, tier=1)
        assert_excel_close(self, eval_formula("=LOGNORM.INV(0.0390835557068005, 3.5, 1.2)"), 4.0, tier=1)
        assert_formula_error(self, "=LOGNORM.DIST(0, 0, 1, TRUE)", "#NUM!")
        assert_formula_error(self, "=LOGNORM.DIST(1, 0, 0, TRUE)", "#NUM!")
        assert_formula_error(self, "=LOGNORM.INV(0, 0, 1)", "#NUM!")
        assert_formula_error(self, "=LOGNORM.INV(1, 0, 1)", "#NUM!")
        assert_formula_error(self, "=LOGNORM.INV(0.5, 0, -1)", "#NUM!")


class HypothesisTestFunctionTests(unittest.TestCase):
    def test_t_test_all_modes_and_edge_cases(self):
        a1 = [3, 4, 5, 8, 9, 1, 2, 4, 5]
        a2 = [6, 19, 3, 2, 14, 4, 5, 17, 1]
        cells = {f"A{i}": v for i, v in enumerate(a1, 1)}
        cells.update({f"B{i}": v for i, v in enumerate(a2, 1)})

        assert_excel_close(self, eval_formula("=T.TEST(A1:A9, B1:B9, 2, 1)", cells), 0.19601578492528193, tier=1)
        assert_excel_close(self, eval_formula("=T.TEST(A1:A9, B1:B9, 1, 1)", cells), 0.09800789246264096, tier=1)
        assert_excel_close(self, eval_formula("=T.TEST(A1:A9, B1:B9, 2, 2)", cells), 0.19199588676039647, tier=1)
        assert_excel_close(self, eval_formula("=T.TEST(A1:A9, B1:B9, 2, 3)", cells), 0.2022939233686748, tier=1)

        # Row vs column paired with equal cell count
        row_cells = {"A1": 3, "B1": 4, "C1": 5, "D1": 8, "A2": 6, "A3": 19, "A4": 3, "A5": 2}
        col_cells = {"A1": 3, "A2": 4, "A3": 5, "A4": 8, "B1": 6, "B2": 19, "B3": 3, "B4": 2}
        assert_excel_close(
            self,
            eval_formula("=T.TEST(A1:D1, A2:A5, 2, 1)", row_cells),
            eval_formula("=T.TEST(A1:A4, B1:B4, 2, 1)", col_cells),
            tier=1,
        )

        # Paired ignores positions where either side is text/blank/bool WITHOUT shifting indices
        gap_cells = {
            "A1": 3, "A2": "skip", "A3": 5, "A4": 8,
            "B1": 6, "B2": 999,    "B3": 3, "B4": 2,
        }
        clean_cells = {"A1": 3, "A2": 5, "A3": 8, "B1": 6, "B2": 3, "B3": 2}
        assert_excel_close(
            self,
            eval_formula("=T.TEST(A1:A4, B1:B4, 2, 1)", gap_cells),
            eval_formula("=T.TEST(A1:A3, B1:B3, 2, 1)", clean_cells),
            tier=1,
        )

        # Unequal sizes: #N/A for paired, allowed for two-sample (type 2 & 3)
        assert_formula_error(self, "=T.TEST(A1:A9, B1:B8, 2, 1)", "#N/A", cells)
        self.assertGreater(eval_formula("=T.TEST(A1:A9, B1:B6, 2, 2)", cells), 0.0)
        self.assertGreater(eval_formula("=T.TEST(A1:A9, B1:B6, 2, 3)", cells), 0.0)

        # Invalid tails/type, zero variance, error propagation
        assert_formula_error(self, "=T.TEST(A1:A9, B1:B9, 3, 1)", "#NUM!", cells)
        assert_formula_error(self, "=T.TEST(A1:A9, B1:B9, 2, 4)", "#NUM!", cells)
        assert_formula_error(self, "=T.TEST(A1:A3, B1:B3, 2, 1)", "#DIV/0!", {"A1": 1, "A2": 2, "A3": 3, "B1": 1, "B2": 2, "B3": 3})
        assert_formula_error(self, "=T.TEST(A1:A3, B1:B3, 2, 1)", "#DIV/0!", {"A1": 1, "A2": "=1/0", "A3": 3, "B1": 2, "B2": 4, "B3": 6})

    def test_f_test(self):
        cells = {
            "A1": 6, "A2": 7, "A3": 9, "A4": 15, "A5": 21,
            "B1": 20, "B2": 28, "B3": 31, "B4": 38, "B5": 40,
            "A6": "ignored", "B6": True,
        }
        p = eval_formula("=F.TEST(A1:A6, B1:B6)", cells)
        assert_excel_close(self, p, 0.648317846786175, tier=2)
        assert_excel_close(self, eval_formula("=F.TEST(B1:B6, A1:A6)", cells), p, tier=1)
        assert_formula_error(self, "=F.TEST(A1:A1, B1:B5)", "#DIV/0!", cells)
        assert_formula_error(self, "=F.TEST(A1:A3, B1:B3)", "#DIV/0!", {"A1": 5, "A2": 5, "A3": 5, "B1": 1, "B2": 2, "B3": 3})
        assert_formula_error(self, "=F.TEST(A1:A3, B1:B3)", "#VALUE!", {"A1": 1, "A2": "=#VALUE!", "A3": 3, "B1": 1, "B2": 2, "B3": 4})

    def test_chisq_test(self):
        cells = {
            "A1": 58, "B1": 35, "C1": 45.35, "D1": 47.65,
            "A2": 11, "B2": 25, "C2": 17.56, "D2": 18.44,
            "A3": 10, "B3": 23, "C3": 16.09, "D3": 16.91,
        }
        assert_excel_close(self, eval_formula("=CHISQ.TEST(A1:B3, C1:D3)", cells), 0.0003081920170257996, tier=2)
        # 1D row and 1D col use df = max(r, c) - 1
        row_cells = {"A1": 10, "B1": 20, "C1": 30, "A2": 20, "B2": 20, "C2": 20}
        assert_excel_close(
            self,
            eval_formula("=CHISQ.TEST(A1:C1, A2:C2)", row_cells),
            eval_formula("=CHISQ.DIST.RT(10, 2)"),
            tier=1,
        )
        # Non-numeric position is skipped without triggering expected==0 error
        skip_cells = {"A1": 10, "B1": 20, "C1": "hdr", "A2": 20, "B2": 20, "C2": 0}
        assert_excel_close(
            self,
            eval_formula("=CHISQ.TEST(A1:C1, A2:C2)", skip_cells),
            eval_formula("=CHISQ.DIST.RT(5, 2)"),
            tier=1,
        )
        # Shape, 1x1, expected <= 0, all-empty, and error propagation
        assert_formula_error(self, "=CHISQ.TEST(A1:B3, C1:D2)", "#N/A", cells)
        assert_formula_error(self, "=CHISQ.TEST(A1, C1)", "#N/A", cells)
        assert_formula_error(self, "=CHISQ.TEST(5, 5)", "#N/A")
        assert_formula_error(self, "=CHISQ.TEST(A1:B1, A2:B2)", "#DIV/0!", {"A1": 5, "B1": 5, "A2": 0, "B2": 5})
        assert_formula_error(self, "=CHISQ.TEST(A1:B1, A2:B2)", "#NUM!", {"A1": 5, "B1": 5, "A2": -1, "B2": 5})
        assert_formula_error(self, "=CHISQ.TEST(A1:B1, A2:B2)", "#DIV/0!", {})
        assert_formula_error(self, "=CHISQ.TEST(A1:B1, A2:B2)", "#REF!", {"A1": "=#REF!", "B1": 5, "A2": 5, "B2": 5})

    def test_z_test(self):
        vals = [3, 6, 7, 8, 6, 5, 4, 2, 1, 9]
        cells = {f"A{i}": v for i, v in enumerate(vals, 1)}
        cells["A11"] = "text"
        cells["A12"] = True
        # Microsoft Excel docs: Z.TEST(A1:A10, 4) = 0.09057419685136381, Z.TEST(A1:A10, 6) = 0.8630433891295299
        assert_excel_close(self, eval_formula("=Z.TEST(A1:A12, 4)", cells), 0.09057419685136381, tier=1)
        assert_excel_close(self, eval_formula("=Z.TEST(A1:A12, 6)", cells), 0.8630433891295299, tier=1)
        # Omitted 3rd arg falls back to sample stdev
        self.assertEqual(
            eval_formula("=Z.TEST(A1:A10, 4, )", cells),
            eval_formula("=Z.TEST(A1:A10, 4)", cells),
        )
        # Explicit sigma (including single-element sample)
        assert_excel_close(
            self,
            eval_formula("=Z.TEST(A1:A10, 4, 2.5)", cells),
            eval_formula("=NORM.S.DIST(-(1.1 / (2.5 / SQRT(10))), TRUE)"),
            tier=1,
        )
        assert_excel_close(
            self,
            eval_formula("=Z.TEST(A1:A1, 3, 2)", {"A1": 3}),
            0.5,
            tier=1,
        )
        # Errors
        assert_formula_error(self, "=Z.TEST(A1:A3, 4)", "#N/A", {})
        assert_formula_error(self, "=Z.TEST(A1:A1, 4)", "#DIV/0!", {"A1": 5})
        assert_formula_error(self, "=Z.TEST(A1:A10, 4, 0)", "#DIV/0!", cells)
        assert_formula_error(self, "=Z.TEST(A1:A10, 4, -1)", "#NUM!", cells)
        assert_formula_error(self, "=Z.TEST(A1:A3, 4)", "#DIV/0!", {"A1": 2, "A2": "=1/0", "A3": 4})


class CoercionErrorAndBudgetTests(unittest.TestCase):
    def test_scalar_coercion_and_error_propagation(self):
        # Numeric text and Booleans coerce cleanly on scalar args
        self.assertEqual(eval_formula('=NORM.S.DIST("0", TRUE)'), 0.5)
        self.assertEqual(eval_formula('=GAMMA("5")'), 24.0)
        self.assertEqual(eval_formula("=NORM.S.DIST(0, 1)"), 0.5)
        self.assertEqual(eval_formula("=NORM.S.DIST(A1, TRUE)", {}), 0.5)
        # Non-numeric text -> #VALUE!
        assert_formula_error(self, '=NORM.S.DIST("abc", TRUE)', "#VALUE!")
        assert_formula_error(self, '=GAMMA("nope")', "#VALUE!")
        assert_formula_error(self, '=BINOM.DIST(2, 4, 0.5, "maybe")', "#VALUE!")
        # Propagated cell errors
        assert_formula_error(self, "=NORM.S.DIST(#DIV/0!, TRUE)", "#DIV/0!")
        assert_formula_error(self, "=GAMMA(#N/A)", "#N/A")
        assert_formula_error(self, "=BETA.INV(#REF!, 2, 3)", "#REF!")

    def test_deadline_budget_propagates_limit(self):
        assert_formula_error(self, "=BETA.INV(0.25, 3, 7)", "#LIMIT!", seconds=-1.0)
        assert_formula_error(self, "=CHISQ.INV(0.95, 20)", "#LIMIT!", seconds=-1.0)


if __name__ == "__main__":
    unittest.main()
