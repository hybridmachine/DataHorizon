# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for Excel bivariate correlation, covariance, Fisher, regression, and ETS functions."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


load_module("fn_stats_reg")


class StatsRegRegistryTests(unittest.TestCase):
    EXPECTED_FUNCTIONS = (
        "CORREL",
        "COVARIANCE.P",
        "COVARIANCE.S",
        "FISHER",
        "FISHERINV",
        "FORECAST",
        "FORECAST.LINEAR",
        "INTERCEPT",
        "PEARSON",
        "RSQ",
        "SLOPE",
        "STEYX",
        "FORECAST.ETS",
        "FORECAST.ETS.CONFINT",
        "FORECAST.ETS.SEASONALITY",
        "FORECAST.ETS.STAT",
    )
    EXPECTED_XLFN = {
        "COVARIANCE.P",
        "COVARIANCE.S",
        "FORECAST.LINEAR",
        "FORECAST.ETS",
        "FORECAST.ETS.CONFINT",
        "FORECAST.ETS.SEASONALITY",
        "FORECAST.ETS.STAT",
    }

    def test_all_16_functions_registered_with_xlfn_metadata(self):
        for name in self.EXPECTED_FUNCTIONS:
            spec = REGISTRY.get(name)
            self.assertIsNotNone(spec, f"{name} not registered")
            self.assertEqual(spec.category, "Statistical")
            if name in self.EXPECTED_XLFN:
                self.assertEqual(spec.xlfn, "_xlfn.", f"{name} missing _xlfn. metadata")
            else:
                self.assertIsNone(spec.xlfn, f"{name} should not have xlfn prefix")

    def test_module_catalog_and_exact_workbook_examples(self):
        verify_module_catalog(self, "fn_stats_reg")
        # Also verify exact assertEqual matching tests/test_function_catalog.py
        mod = load_module("fn_stats_reg")
        specs = [s for s in REGISTRY.values() if s.handler.__module__ == mod.__name__]
        self.assertEqual(len(specs), 16)
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for spec in sorted(specs, key=lambda s: s.name):
                for example in spec.examples:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"cat-{idx}",
                            "expected_state": book.state(),
                            "cells": [
                                *example.get("inputs", []),
                                {"row": 1, "col": 1, "source": example["formula"]},
                            ],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", spec.name)
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")


class BivariateAndRegressionTests(unittest.TestCase):
    def setUp(self):
        # Classic Microsoft Excel documentation dataset:
        # known_y = {3, 2, 4, 5, 6}, known_x = {9, 7, 12, 15, 17}
        self.excel_cells = {
            "A1": 3, "A2": 2, "A3": 4, "A4": 5, "A5": 6,
            "B1": 9, "B2": 7, "B3": 12, "B4": 15, "B5": 17,
        }

    def test_correl_and_pearson_exact_and_reference_values(self):
        # Reference Excel value for CORREL/PEARSON on {3,2,4,5,6} vs {9,7,12,15,17}
        # mean_y = 4, dy = [-1,-2,0,1,2], syy = 10
        # mean_x = 12, dx = [-3,-5,0,3,5], sxx = 68
        # sxy = 3 + 10 + 0 + 3 + 10 = 26 -> r = 26 / sqrt(680)
        expected_r = 26.0 / math.sqrt(680.0)
        for fn in ("CORREL", "PEARSON"):
            assert_excel_close(self, eval_formula(f"={fn}(A1:A5,B1:B5)", self.excel_cells), expected_r, tier=1)
            assert_excel_close(self, eval_formula(f"={fn}(B1:B5,A1:A5)", self.excel_cells), expected_r, tier=1)

        # Negative perfect correlation
        neg = {"A1": 1, "A2": 2, "A3": 3, "B1": 10, "B2": 5, "B3": 0}
        assert_excel_close(self, eval_formula("=CORREL(A1:A3,B1:B3)", neg), -1.0, tier=1)
        assert_excel_close(self, eval_formula("=PEARSON(A1:A3,B1:B3)", neg), -1.0, tier=1)

        # Zero correlation
        orth = {"A1": -1, "A2": 0, "A3": 1, "B1": 1, "B2": -2, "B3": 1}
        assert_excel_close(self, eval_formula("=CORREL(A1:A3,B1:B3)", orth), 0.0, tier=1)

    def test_correl_pearson_rsq_errors_and_pair_filtering(self):
        # Skip text, boolean, and blank pairs cleanly
        mixed = {
            "A1": 1, "A2": "skip", "A3": 2, "A4": True, "A5": 3, "A6": 4,
            "B1": 2, "B2": 99,     "B3": 4, "B4": 88,   "B5": None, "B6": 8,
        }
        # Surviving numeric pairs: (1,2), (2,4), (4,8) -> r = 1
        assert_excel_close(self, eval_formula("=CORREL(A1:A6,B1:B6)", mixed), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=PEARSON(A1:A6,B1:B6)", mixed), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=RSQ(A1:A6,B1:B6)", mixed), 1.0, tier=1)

        # Shape mismatch -> #N/A
        assert_formula_error(self, "=CORREL(A1:A5,B1:B4)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=PEARSON(A1:A5,B1:B4)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=RSQ(A1:A5,B1:B4)", "#N/A", self.excel_cells)

        # Constant array (zero variance) -> #DIV/0!
        const_y = {"A1": 5, "A2": 5, "A3": 5, "B1": 1, "B2": 2, "B3": 3}
        assert_formula_error(self, "=CORREL(A1:A3,B1:B3)", "#DIV/0!", const_y)
        assert_formula_error(self, "=PEARSON(A1:A3,B1:B3)", "#DIV/0!", const_y)
        assert_formula_error(self, "=RSQ(A1:A3,B1:B3)", "#DIV/0!", const_y)

        # Fewer than 2 numeric pairs -> #DIV/0!
        one = {"A1": 1, "A2": "x", "B1": 2, "B2": 3}
        assert_formula_error(self, "=CORREL(A1:A2,B1:B2)", "#DIV/0!", one)
        assert_formula_error(self, "=RSQ(A1:A2,B1:B2)", "#DIV/0!", one)

        # Cell error propagates even when paired with text
        err_cells = {"A1": 1, "A2": "text", "A3": 3, "B1": 2, "B2": "=1/0", "B3": 6}
        assert_formula_error(self, "=CORREL(A1:A3,B1:B3)", "#DIV/0!", err_cells)

    def test_covariance_p_and_s(self):
        # sxy = 26, n = 5 -> cov.p = 5.2, cov.s = 6.5
        assert_excel_close(self, eval_formula("=COVARIANCE.P(A1:A5,B1:B5)", self.excel_cells), 5.2, tier=1)
        assert_excel_close(self, eval_formula("=COVARIANCE.S(A1:A5,B1:B5)", self.excel_cells), 6.5, tier=1)

        # Single pair: COVARIANCE.P returns 0, COVARIANCE.S returns #DIV/0!
        one = {"A1": 10, "B1": 20}
        assert_excel_close(self, eval_formula("=COVARIANCE.P(A1:A1,B1:B1)", one), 0.0, tier=1)
        assert_formula_error(self, "=COVARIANCE.S(A1:A1,B1:B1)", "#DIV/0!", one)

        # Empty numeric pairs -> #DIV/0!
        empty = {"A1": "a", "B1": "b"}
        assert_formula_error(self, "=COVARIANCE.P(A1:A1,B1:B1)", "#DIV/0!", empty)
        assert_formula_error(self, "=COVARIANCE.S(A1:A1,B1:B1)", "#DIV/0!", empty)

        # Shape mismatch -> #N/A
        assert_formula_error(self, "=COVARIANCE.P(A1:A5,B1:B3)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=COVARIANCE.S(A1:A5,B1:B3)", "#N/A", self.excel_cells)

        # Numerical stability with large common offsets
        shifted = {
            "A1": 1e9 + 1, "A2": 1e9 + 2, "A3": 1e9 + 3, "A4": 1e9 + 4,
            "B1": 1e9 + 2, "B2": 1e9 + 4, "B3": 1e9 + 6, "B4": 1e9 + 8,
        }
        assert_excel_close(self, eval_formula("=COVARIANCE.P(A1:A4,B1:B4)", shifted), 2.5, tier=1)
        assert_excel_close(self, eval_formula("=CORREL(A1:A4,B1:B4)", shifted), 1.0, tier=1)

    def test_fisher_and_fisherinv(self):
        assert_excel_close(self, eval_formula("=FISHER(0)", {}), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=FISHER(0.75)", {}), 0.5 * math.log(1.75 / 0.25), tier=1)
        assert_excel_close(self, eval_formula("=FISHER(-0.5)", {}), -math.atanh(0.5), tier=1)
        assert_excel_close(self, eval_formula('=FISHER("0.5")', {}), math.atanh(0.5), tier=1)
        assert_excel_close(self, eval_formula("=FISHER(FALSE)", {}), 0.0, tier=1)

        # Domain violations -> #NUM!
        assert_formula_error(self, "=FISHER(1)", "#NUM!")
        assert_formula_error(self, "=FISHER(-1)", "#NUM!")
        assert_formula_error(self, "=FISHER(1.5)", "#NUM!")
        assert_formula_error(self, "=FISHER(-2)", "#NUM!")
        assert_formula_error(self, "=FISHER(TRUE)", "#NUM!")
        assert_formula_error(self, '=FISHER("abc")', "#VALUE!")

        # FISHERINV round-trip & extreme stability
        assert_excel_close(self, eval_formula("=FISHERINV(0)", {}), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=FISHERINV(FISHER(0.75))", {}), 0.75, tier=1)
        assert_excel_close(self, eval_formula("=FISHERINV(FISHER(-0.99))", {}), -0.99, tier=1)
        assert_excel_close(self, eval_formula("=FISHERINV(1000)", {}), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=FISHERINV(-1000)", {}), -1.0, tier=1)
        assert_formula_error(self, '=FISHERINV("bad")', "#VALUE!")

    def test_slope_intercept_rsq_steyx_forecast_and_argument_order(self):
        # Dataset: known_y = A1:A5 = {3,2,4,5,6}, known_x = B1:B5 = {9,7,12,15,17}
        # slope = sxy / sxx = 26 / 68 = 13 / 34
        # intercept = 4 - (13/34) * 12 = (136 - 156) / 34 = -20 / 34 = -10 / 17
        # rsq = 26^2 / (10 * 68) = 676 / 680 = 169 / 170
        # sse = syy - sxy^2 / sxx = 10 - 676 / 68 = 4 / 68 = 1 / 17
        # steyx = sqrt((1/17) / (5 - 2)) = sqrt(1 / 51)
        expected_slope = 26.0 / 68.0
        expected_intercept = 4.0 - expected_slope * 12.0
        expected_rsq = 676.0 / 680.0
        expected_steyx = math.sqrt(1.0 / 51.0)
        expected_f20 = expected_intercept + expected_slope * 20.0

        assert_excel_close(self, eval_formula("=SLOPE(A1:A5,B1:B5)", self.excel_cells), expected_slope, tier=1)
        assert_excel_close(self, eval_formula("=INTERCEPT(A1:A5,B1:B5)", self.excel_cells), expected_intercept, tier=1)
        assert_excel_close(self, eval_formula("=RSQ(A1:A5,B1:B5)", self.excel_cells), expected_rsq, tier=1)
        assert_excel_close(self, eval_formula("=STEYX(A1:A5,B1:B5)", self.excel_cells), expected_steyx, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST(20,A1:A5,B1:B5)", self.excel_cells), expected_f20, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.LINEAR(20,A1:A5,B1:B5)", self.excel_cells), expected_f20, tier=1)

        # Verify argument order: swapping known_y and known_x produces a different slope (26/10 = 2.6)
        assert_excel_close(self, eval_formula("=SLOPE(B1:B5,A1:A5)", self.excel_cells), 2.6, tier=1)
        assert_excel_close(self, eval_formula("=INTERCEPT(B1:B5,A1:A5)", self.excel_cells), 1.6, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST(10,B1:B5,A1:A5)", self.excel_cells), 27.6, tier=1)

    def test_regression_boundary_and_error_conditions(self):
        # n = 2: SLOPE/INTERCEPT/FORECAST succeed, STEYX returns #DIV/0!
        two = {"A1": 3, "A2": 7, "B1": 1, "B2": 3}
        assert_excel_close(self, eval_formula("=SLOPE(A1:A2,B1:B2)", two), 2.0, tier=1)
        assert_excel_close(self, eval_formula("=INTERCEPT(A1:A2,B1:B2)", two), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST(5,A1:A2,B1:B2)", two), 11.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.LINEAR(5,A1:A2,B1:B2)", two), 11.0, tier=1)
        assert_formula_error(self, "=STEYX(A1:A2,B1:B2)", "#DIV/0!", two)

        # n = 1 -> #DIV/0!
        one = {"A1": 3, "B1": 1}
        assert_formula_error(self, "=SLOPE(A1:A1,B1:B1)", "#DIV/0!", one)
        assert_formula_error(self, "=INTERCEPT(A1:A1,B1:B1)", "#DIV/0!", one)
        assert_formula_error(self, "=FORECAST(5,A1:A1,B1:B1)", "#DIV/0!", one)
        assert_formula_error(self, "=FORECAST.LINEAR(5,A1:A1,B1:B1)", "#DIV/0!", one)

        # Zero x-variance -> #DIV/0!
        const_x = {"A1": 1, "A2": 2, "A3": 3, "B1": 5, "B2": 5, "B3": 5}
        assert_formula_error(self, "=SLOPE(A1:A3,B1:B3)", "#DIV/0!", const_x)
        assert_formula_error(self, "=INTERCEPT(A1:A3,B1:B3)", "#DIV/0!", const_x)
        assert_formula_error(self, "=STEYX(A1:A3,B1:B3)", "#DIV/0!", const_x)
        assert_formula_error(self, "=FORECAST(5,A1:A3,B1:B3)", "#DIV/0!", const_x)
        assert_formula_error(self, "=FORECAST.LINEAR(5,A1:A3,B1:B3)", "#DIV/0!", const_x)

        # Constant y with varying x: slope=0, intercept=c, steyx=0, forecast=c
        const_y = {"A1": 7, "A2": 7, "A3": 7, "B1": 1, "B2": 2, "B3": 3}
        assert_excel_close(self, eval_formula("=SLOPE(A1:A3,B1:B3)", const_y), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=INTERCEPT(A1:A3,B1:B3)", const_y), 7.0, tier=1)
        assert_excel_close(self, eval_formula("=STEYX(A1:A3,B1:B3)", const_y), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST(99,A1:A3,B1:B3)", const_y), 7.0, tier=1)

        # Shape mismatch -> #N/A
        assert_formula_error(self, "=SLOPE(A1:A5,B1:B4)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=INTERCEPT(A1:A5,B1:B4)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=STEYX(A1:A5,B1:B4)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=FORECAST(5,A1:A5,B1:B4)", "#N/A", self.excel_cells)
        assert_formula_error(self, "=FORECAST.LINEAR(5,A1:A5,B1:B4)", "#N/A", self.excel_cells)

        # Non-numeric x in FORECAST -> #VALUE!
        assert_formula_error(self, '=FORECAST("bad",A1:A5,B1:B5)', "#VALUE!", self.excel_cells)
        assert_formula_error(self, '=FORECAST.LINEAR("bad",A1:A5,B1:B5)', "#VALUE!", self.excel_cells)


class ForecastETSTests(unittest.TestCase):
    @staticmethod
    def _table(vals, times):
        cells = {}
        for i, (v, t) in enumerate(zip(vals, times), start=1):
            if v is not None:
                cells[f"A{i}"] = v
            if t is not None:
                cells[f"B{i}"] = t
        return cells

    def test_exact_linear_trend_nonseasonal(self):
        vals = [10, 15, 20, 25, 30, 35, 40, 45]
        times = [1, 2, 3, 4, 5, 6, 7, 8]
        cells = self._table(vals, times)

        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A8,B1:B8)", cells), 0)
        assert_excel_close(self, eval_formula("=FORECAST.ETS(9,A1:A8,B1:B8)", cells), 50.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS(11,A1:A8,B1:B8)", cells), 60.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS(9,A1:A8,B1:B8,0)", cells), 50.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.CONFINT(9,A1:A8,B1:B8)", cells), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A8,B1:B8,3)", cells), 0.0, tier=1)  # gamma=0
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A8,B1:B8,6)", cells), 0.0, tier=1)  # MAE=0
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A8,B1:B8,7)", cells), 0.0, tier=1)  # RMSE=0
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A8,B1:B8,8)", cells), 1.0, tier=1)  # step=1

    def test_exact_seasonal_plus_trend_auto_and_explicit(self):
        # y[t] = 100 + 5*t + seasonal[t % 4], seasonal = [+20, -10, +30, -40]
        seasonal = [20.0, -10.0, 30.0, -40.0]
        n = 12
        times = [10 * (i + 1) for i in range(n)]  # step_size = 10
        vals = [100.0 + 5.0 * i + seasonal[i % 4] for i in range(n)]
        cells = self._table(vals, times)

        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A12,B1:B12)", cells), 4)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,8)", cells), 10.0, tier=1)

        # Next 4 steps (t = 130, 140, 150, 160 -> indices 12, 13, 14, 15)
        for step in range(1, 5):
            target = 120 + 10 * step
            expected = 100.0 + 5.0 * (11 + step) + seasonal[(11 + step) % 4]
            assert_excel_close(
                self,
                eval_formula(f"=FORECAST.ETS({target},A1:A12,B1:B12)", cells),
                expected,
                tier=2,
            )
            assert_excel_close(
                self,
                eval_formula(f"=FORECAST.ETS({target},A1:A12,B1:B12,4)", cells),
                expected,
                tier=2,
            )

    def test_seasonality_detection_periods_2_4_12_and_nonseasonal(self):
        # Period 2 alternating
        p2 = self._table([10, 20, 10, 20, 10, 20, 10, 20], list(range(1, 9)))
        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A8,B1:B8)", p2), 2)

        # Period 12 sinusoidal + trend (36 points)
        vals12 = [50.0 + 0.5 * t + 15.0 * math.sin(2.0 * math.pi * t / 12.0) for t in range(36)]
        p12 = self._table(vals12, list(range(1, 37)))
        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A36,B1:B36)", p12), 12)
        pred37 = eval_formula("=FORECAST.ETS(37,A1:A36,B1:B36)", p12)
        expected37 = 50.0 + 0.5 * 36 + 15.0 * math.sin(2.0 * math.pi * 36 / 12.0)
        self.assertAlmostEqual(pred37, expected37, delta=1.0)

        # Non-seasonal quadratic trend -> seasonality 0
        quad = self._table([i * i for i in range(1, 13)], list(range(1, 13)))
        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A12,B1:B12)", quad), 0)

    def test_noisy_series_confint_and_all_8_stat_types(self):
        # Trend + period 4 + small noise
        seasonal = [12.0, -6.0, 18.0, -24.0]
        noise = [1.5, -1.2, 0.8, -1.0, -0.9, 1.4, -1.1, 0.7, 1.1, -0.8, 0.6, -1.1]
        vals = [100.0 + 3.0 * t + seasonal[t % 4] + noise[t] for t in range(12)]
        times = list(range(1, 13))
        cells = self._table(vals, times)

        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A12,B1:B12)", cells), 4)

        alpha = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,1)", cells)
        beta = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,2)", cells)
        gamma = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,3)", cells)
        mase = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,4)", cells)
        smape = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,5)", cells)
        mae = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,6)", cells)
        rmse = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,7)", cells)
        step = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,8)", cells)

        self.assertTrue(0.0 < alpha < 1.0)
        self.assertTrue(0.0 < beta < 1.0)
        self.assertTrue(0.0 < gamma < 1.0)
        self.assertGreater(mase, 0.0)
        self.assertTrue(0.0 < smape < 0.2)
        self.assertGreater(mae, 0.0)
        self.assertGreaterEqual(rmse, mae - 1e-12)
        self.assertEqual(step, 1.0)

        # Confidence interval: 1-step exact formula z * rmse, widens with horizon and confidence level
        ci_95_h1 = eval_formula("=FORECAST.ETS.CONFINT(13,A1:A12,B1:B12)", cells)
        ci_80_h1 = eval_formula("=FORECAST.ETS.CONFINT(13,A1:A12,B1:B12,0.8)", cells)
        ci_99_h1 = eval_formula("=FORECAST.ETS.CONFINT(13,A1:A12,B1:B12,0.99)", cells)
        ci_95_h4 = eval_formula("=FORECAST.ETS.CONFINT(16,A1:A12,B1:B12,0.95)", cells)

        self.assertGreater(ci_95_h1, 0.0)
        self.assertLess(ci_80_h1, ci_95_h1)
        self.assertLess(ci_95_h1, ci_99_h1)
        self.assertGreater(ci_95_h4, ci_95_h1)
        # Verify omitted confidence_level uses default 0.95
        ci_omitted = eval_formula("=FORECAST.ETS.CONFINT(13,A1:A12,B1:B12,,4)", cells)
        assert_excel_close(self, ci_omitted, ci_95_h1, tier=1)

    def test_unsorted_timeline_and_duplicate_aggregation_modes(self):
        # Unsorted timeline with 3 duplicates at t=2: values [10, 20, 90]
        # Other points: t=1->10, t=3->30, t=4->40, t=5->50
        vals = [50, 10, 90, 30, 20, 10, 40]
        times = [5, 2, 2, 3, 2, 1, 4]
        cells = self._table(vals, times)

        # Aggregation 5 = MEDIAN -> t=2 becomes 20 -> exact line [10,20,30,40,50] -> f(6)=60
        assert_excel_close(self, eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,5)", cells), 60.0, tier=1)
        # Aggregation 1 = AVERAGE -> t=2 becomes 40 (differs from MEDIAN=20)
        avg_pred = eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,1)", cells)
        self.assertNotAlmostEqual(avg_pred, 60.0, places=2)
        # Verify all 7 aggregation codes succeed and produce distinct expected behaviors
        # t=1:[10], t=2:[10,20,90], t=3:[30], t=4:[40], t=5:[50]
        # COUNT(2) & COUNTA(3): counts at t=1..5 are [1, 3, 1, 1, 1]
        c_pred = eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,2)", cells)
        ca_pred = eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,3)", cells)
        assert_excel_close(self, c_pred, ca_pred, tier=1)
        # MAX(4): [10,90,30,40,50], MIN(6): [10,10,30,40,50], SUM(7): [10,120,30,40,50]
        max_pred = eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,4)", cells)
        min_pred = eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,6)", cells)
        sum_pred = eval_formula("=FORECAST.ETS(6,A1:A7,B1:B7,0,1,7)", cells)
        self.assertTrue(all(math.isfinite(x) for x in (max_pred, min_pred, sum_pred)))
        self.assertNotAlmostEqual(max_pred, min_pred, places=2)
        self.assertNotAlmostEqual(sum_pred, min_pred, places=2)

    def test_missing_data_completion_and_30_percent_limit(self):
        # Missing step t=4 (1/7 = 14.3% <= 30%): linear interpolation fills 40 exactly!
        vals_gap = [10, 20, 30, 50, 60, 70]
        times_gap = [1, 2, 3, 5, 6, 7]
        cells_gap = self._table(vals_gap, times_gap)

        # data_completion=1 (linear interpolation) -> exact line -> f(8) = 80
        assert_excel_close(self, eval_formula("=FORECAST.ETS(8,A1:A6,B1:B6,0,1)", cells_gap), 80.0, tier=1)
        # data_completion=0 (zero fill at t=4) -> RMSE > 0 and forecast != 80
        rmse_zero = eval_formula("=FORECAST.ETS.STAT(A1:A6,B1:B6,7,0,0)", cells_gap)
        self.assertGreater(rmse_zero, 5.0)

        # Blank value cell in values range at t=4 (still 1/7 <= 30%)
        cells_blank = self._table([10, 20, 30, None, 50, 60, 70], [1, 2, 3, 4, 5, 6, 7])
        assert_excel_close(self, eval_formula("=FORECAST.ETS(8,A1:A7,B1:B7,0,1)", cells_blank), 80.0, tier=1)

        # Exactly 30% missing (3 missing out of 10: t=3,4,5 absent) -> allowed
        cells_30 = self._table([10, 20, 60, 70, 80, 90, 100], [1, 2, 6, 7, 8, 9, 10])
        assert_excel_close(self, eval_formula("=FORECAST.ETS(11,A1:A7,B1:B7,0,1)", cells_30), 110.0, tier=1)

        # 40% missing (4 missing out of 10: t=2,3,4,5 absent) -> #NUM!
        cells_40 = self._table([10, 60, 70, 80, 90, 100], [1, 6, 7, 8, 9, 10])
        assert_formula_error(self, "=FORECAST.ETS(11,A1:A6,B1:B6)", "#NUM!", cells_40)

    def test_monthly_temporal_date_timeline(self):
        # 12 monthly dates (1st of each month, 2024) with linear growth 100 + 10*m
        dates = [Temporal(f"2024-{m:02d}-01", "date") for m in range(1, 13)]
        vals = [100.0 + 10.0 * i for i in range(12)]
        cells = self._table(vals, dates)
        cells["C1"] = Temporal("2025-01-01", "date")

        assert_excel_close(self, eval_formula("=FORECAST.ETS(C1,A1:A12,B1:B12,0)", cells), 220.0, tier=1)
        step = eval_formula("=FORECAST.ETS.STAT(A1:A12,B1:B12,8,0)", cells)
        self.assertTrue(29.0 <= step <= 31.0)

        # End-of-month quarterly dates (Mar 31, Jun 30, Sep 30, Dec 31 across 2 years)
        q_dates = [
            Temporal("2023-03-31", "date"), Temporal("2023-06-30", "date"),
            Temporal("2023-09-30", "date"), Temporal("2023-12-31", "date"),
            Temporal("2024-03-31", "date"), Temporal("2024-06-30", "date"),
            Temporal("2024-09-30", "date"), Temporal("2024-12-31", "date"),
        ]
        q_vals = [100.0 + 5.0 * i + [10.0, -5.0, 20.0, -25.0][i % 4] for i in range(8)]
        q_cells = self._table(q_vals, q_dates)
        q_cells["C1"] = Temporal("2025-03-31", "date")
        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:A8,B1:B8)", q_cells), 4)
        assert_excel_close(
            self,
            eval_formula("=FORECAST.ETS(C1,A1:A8,B1:B8)", q_cells),
            100.0 + 5.0 * 8 + 10.0,
            tier=2,
        )

    def test_row_vectors_fractional_horizons_and_constant_series(self):
        # Row-shaped 1D ranges (1x8)
        row_cells = {}
        for col_idx, (v, t) in enumerate(zip([10, 20, 30, 15, 10, 20, 30, 15], range(1, 9)), start=1):
            col = chr(ord("A") + col_idx - 1)
            row_cells[f"{col}1"] = v
            row_cells[f"{col}2"] = t
        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY(A1:H1,A2:H2)", row_cells), 4)
        assert_excel_close(self, eval_formula("=FORECAST.ETS(9,A1:H1,A2:H2)", row_cells), 10.0, tier=2)

        # Constant series: zero RMSE, zero MAE, zero MASE, zero SMAPE, zero CONFINT
        const_cells = self._table([5, 5, 5, 5, 5, 5], [1, 2, 3, 4, 5, 6])
        assert_excel_close(self, eval_formula("=FORECAST.ETS(7,A1:A6,B1:B6)", const_cells), 5.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.CONFINT(7,A1:A6,B1:B6)", const_cells), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A6,B1:B6,4)", const_cells), 0.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A6,B1:B6,5)", const_cells), 0.0, tier=1)

        # Fractional step timeline & fractional/large target horizon (O(1) CONFINT check)
        noisy = self._table([10, 22, 29, 41, 49, 62], [0.5, 1.0, 1.5, 2.0, 2.5, 3.0])
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT(A1:A6,B1:B6,8,0)", noisy), 0.5, tier=1)
        ci_mid = eval_formula("=FORECAST.ETS.CONFINT(3.75,A1:A6,B1:B6,0.95,0)", noisy)
        ci_far = eval_formula("=FORECAST.ETS.CONFINT(100000,A1:A6,B1:B6,0.95,0)", noisy)
        self.assertGreater(ci_mid, 0.0)
        self.assertGreater(ci_far, ci_mid)
        # In-sample target_date returns fitted value and 0 CONFINT
        in_sample = eval_formula("=FORECAST.ETS(2.0,A1:A6,B1:B6,0)", noisy)
        self.assertTrue(30.0 < in_sample < 50.0)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.CONFINT(2.0,A1:A6,B1:B6,0.95,0)", noisy), 0.0, tier=1)

    def test_ets_validation_errors(self):
        cells = self._table([10, 20, 30, 40, 50, 60], [1, 2, 3, 4, 5, 6])

        # Shape mismatch -> #N/A
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B5)", "#N/A", cells)
        assert_formula_error(self, "=FORECAST.ETS.CONFINT(7,A1:A6,B1:B5)", "#N/A", cells)
        assert_formula_error(self, "=FORECAST.ETS.SEASONALITY(A1:A6,B1:B5)", "#N/A", cells)
        assert_formula_error(self, "=FORECAST.ETS.STAT(A1:A6,B1:B5,7)", "#N/A", cells)

        # Inconsistent spacing -> #NUM!
        bad_spacing = self._table([10, 20, 30, 40], [1, 2, 3.7, 10])
        assert_formula_error(self, "=FORECAST.ETS(11,A1:A4,B1:B4)", "#NUM!", bad_spacing)

        # Target date before timeline start -> #NUM!
        assert_formula_error(self, "=FORECAST.ETS(0,A1:A6,B1:B6)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS.CONFINT(0,A1:A6,B1:B6)", "#NUM!", cells)

        # Invalid confidence_level -> #NUM!
        assert_formula_error(self, "=FORECAST.ETS.CONFINT(7,A1:A6,B1:B6,0)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS.CONFINT(7,A1:A6,B1:B6,1)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS.CONFINT(7,A1:A6,B1:B6,-0.5)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS.CONFINT(7,A1:A6,B1:B6,1.2)", "#NUM!", cells)

        # Invalid seasonality / data_completion / aggregation / statistic_type -> #NUM!
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B6,-1)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B6,8761)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B6,1,2)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B6,1,1,0)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B6,1,1,8)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS.STAT(A1:A6,B1:B6,0)", "#NUM!", cells)
        assert_formula_error(self, "=FORECAST.ETS.STAT(A1:A6,B1:B6,9)", "#NUM!", cells)

        # Seasonality larger than timeline -> #NUM!
        assert_formula_error(self, "=FORECAST.ETS(7,A1:A6,B1:B6,10)", "#NUM!", cells)

        # Non-numeric text in values or timeline -> #VALUE!
        bad_val = self._table([10, "oops", 30, 40], [1, 2, 3, 4])
        assert_formula_error(self, "=FORECAST.ETS(5,A1:A4,B1:B4)", "#VALUE!", bad_val)
        bad_time = self._table([10, 20, 30, 40], [1, "bad", 3, 4])
        assert_formula_error(self, "=FORECAST.ETS(5,A1:A4,B1:B4)", "#VALUE!", bad_time)

        # Cell error propagation
        err_val = self._table([10, "=1/0", 30, 40], [1, 2, 3, 4])
        assert_formula_error(self, "=FORECAST.ETS(5,A1:A4,B1:B4)", "#DIV/0!", err_val)

    def test_array_values_and_spill_refs_in_regression_ets_prob_and_hypothesis_tests(self):
        # Finding #7: Array literals, LET names, calls, call_exprs in regression & covariance
        assert_excel_close(self, eval_formula("=SLOPE({2,4,6}, {1,2,3})"), 2.0, tier=1)
        assert_excel_close(self, eval_formula("=INTERCEPT({3,5,7}, {1,2,3})"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=CORREL({2,4,6}, {1,2,3})"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=PEARSON({2,4,6}, {1,2,3})"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=RSQ({2,4,6}, {1,2,3})"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=STEYX({2,5,3,6}, {1,2,2,3})"), 1.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST(4, {3,5,7}, {1,2,3})"), 9.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.LINEAR(4, {3,5,7}, {1,2,3})"), 9.0, tier=1)
        assert_excel_close(self, eval_formula("=COVARIANCE.P({1,2,3,4}, {2,4,6,8})"), 2.5, tier=1)
        assert_excel_close(self, eval_formula("=COVARIANCE.S({1,2,3}, {2,4,6})"), 2.0, tier=1)
        assert_excel_close(self, eval_formula("=COVAR({1,2,3,4}, {2,4,6,8})"), 2.5, tier=1)

        # LET variables ("name"), SEQUENCE ("call"), LAMBDA invocation ("call_expr")
        assert_excel_close(self, eval_formula("=LET(y, {2,4,6}, x, {1,2,3}, SLOPE(y, x))"), 2.0, tier=1)
        assert_excel_close(self, eval_formula("=SLOPE(SEQUENCE(3, 1, 2, 2), SEQUENCE(3))"), 2.0, tier=1)
        assert_excel_close(
            self,
            eval_formula("=SLOPE(LAMBDA(n, SEQUENCE(n, 1, 2, 2))(3), SEQUENCE(3))"),
            2.0,
            tier=1,
        )

        # Non-numeric pairs skipped, errors propagated, length mismatch -> #N/A
        assert_excel_close(self, eval_formula('=SLOPE({2,"skip",6,8}, {1,2,3,4})'), 2.0, tier=1)
        assert_formula_error(self, "=SLOPE({2, #DIV/0!, 6}, {1, 2, 3})", "#DIV/0!")
        assert_formula_error(self, "=SLOPE({2, 4}, {1, 2, 3})", "#N/A")
        assert_formula_error(self, "=COVAR({2, 4}, {1, 2, 3})", "#N/A")

        # PROB on ArrayValue
        assert_excel_close(self, eval_formula("=PROB({0,1}, {0.4,0.6}, 1)"), 0.6, tier=1)
        assert_excel_close(self, eval_formula("=PROB({0,1,2}, {0.2,0.5,0.3}, 1, 2)"), 0.8, tier=1)
        assert_formula_error(self, "=PROB({0,1}, {0.4,0.3,0.3}, 1)", "#N/A")

        # FORECAST.ETS* on ArrayValue
        assert_excel_close(self, eval_formula("=FORECAST.ETS(4, {10;20;30}, {1;2;3})"), 40.0, tier=1)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.CONFINT(4, {10;20;30}, {1;2;3})"), 0.0, tier=1)
        self.assertEqual(eval_formula("=FORECAST.ETS.SEASONALITY({10;20;30;15;10;20;30;15}, {1;2;3;4;5;6;7;8})"), 4)
        assert_excel_close(self, eval_formula("=FORECAST.ETS.STAT({10;20;30}, {1;2;3}, 8)"), 1.0, tier=1)
        assert_formula_error(self, "=FORECAST.ETS(4, {10;20}, {1;2;3})", "#N/A")

        # Hypothesis tests (T.TEST/TTEST, F.TEST/FTEST, CHISQ.TEST/CHITEST, Z.TEST/ZTEST) on ArrayValue
        self.assertAlmostEqual(
            eval_formula("=T.TEST({3,4,5,8,9,1,2,4,5}, {6,19,3,2,14,4,5,17,1}, 2, 1)"),
            0.196016,
            places=5,
        )
        self.assertAlmostEqual(
            eval_formula("=TTEST({3,4,5,8,9,1,2,4,5}, {6,19,3,2,14,4,5,17,1}, 2, 1)"),
            0.196016,
            places=5,
        )
        assert_formula_error(self, "=T.TEST({1,2}, {1,2,3}, 2, 1)", "#N/A")
        assert_formula_error(self, "=TTEST({1,2}, {1,2,3}, 2, 1)", "#N/A")
        self.assertAlmostEqual(
            eval_formula("=F.TEST({6,7,9,15,21}, {20,28,31,38,40})"),
            0.648318,
            places=5,
        )
        self.assertAlmostEqual(
            eval_formula("=FTEST({6,7,9,15,21}, {20,28,31,38,40})"),
            0.648318,
            places=5,
        )
        self.assertAlmostEqual(
            eval_formula("=CHISQ.TEST({58,35;11,25;10,23}, {45.35,47.65;17.56,18.44;16.09,16.91})"),
            0.000308,
            places=5,
        )
        self.assertAlmostEqual(
            eval_formula("=CHITEST({58,35;11,25;10,23}, {45.35,47.65;17.56,18.44;16.09,16.91})"),
            0.000308,
            places=5,
        )
        assert_formula_error(self, "=CHISQ.TEST({1,2}, {1,2,3})", "#N/A")
        assert_formula_error(self, "=CHITEST({1,2}, {1,2,3})", "#N/A")
        assert_excel_close(self, eval_formula("=Z.TEST({2,4,6,8,10}, 6)"), 0.5, tier=1)
        assert_excel_close(self, eval_formula("=ZTEST({1,2,3,4}, 2.5)"), 0.5, tier=1)

        # Workbook spill-ref B10# in regression, COVAR, ETS, PROB, and hypothesis tests
        with tempfile.TemporaryDirectory() as temp, closing(
            Workbook(Path(temp) / "stats_spill.dhwb", create=True)
        ) as book:
            book.mutate({
                "action": "edit",
                "operation_id": "stats-spill",
                "expected_state": book.state(),
                "cells": [
                    {"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 10, 10)"},  # B10:B12 = 10, 20, 30
                    {"row": 10, "col": 3, "source": "=SEQUENCE(3, 1, 1, 1)"},    # C10:C12 = 1, 2, 3
                    {"row": 10, "col": 4, "source": "={0.2;0.5;0.3}"},           # D10:D12
                    {"row": 15, "col": 1, "source": "=SLOPE(B10#, C10#)"},
                    {"row": 16, "col": 1, "source": "=INTERCEPT(B10#, C10#)"},
                    {"row": 17, "col": 1, "source": "=FORECAST.LINEAR(4, B10#, C10#)"},
                    {"row": 18, "col": 1, "source": "=COVAR(B10#, C10#)"},
                    {"row": 19, "col": 1, "source": "=FORECAST.ETS(4, B10#, C10#)"},
                    {"row": 20, "col": 1, "source": "=PROB(C10#, D10#, 2)"},
                    {"row": 21, "col": 1, "source": "=Z.TEST(B10#, 20)"},
                    {"row": 22, "col": 1, "source": "=T.TEST(B10#, {12;19;32}, 2, 1)"},
                    {"row": 23, "col": 1, "source": "=CHISQ.TEST(B10#, {10;20;30})"},
                ],
            })
            resp = book.read("Sheet1", {"r1": 10, "c1": 1, "r2": 23, "c2": 4})
            by_coord = {(c["row"], c["col"]): c["value"] for c in resp["cells"]}
            assert_excel_close(self, by_coord[(15, 1)], 10.0, tier=1)
            assert_excel_close(self, by_coord[(16, 1)], 0.0, tier=1)
            assert_excel_close(self, by_coord[(17, 1)], 40.0, tier=1)
            assert_excel_close(self, by_coord[(18, 1)], 20.0 / 3.0, tier=1)
            assert_excel_close(self, by_coord[(19, 1)], 40.0, tier=1)
            assert_excel_close(self, by_coord[(20, 1)], 0.5, tier=1)
            assert_excel_close(self, by_coord[(21, 1)], 0.5, tier=1)
            self.assertTrue(0.0 < by_coord[(22, 1)] <= 1.0)
            assert_excel_close(self, by_coord[(23, 1)], 1.0, tier=1)


if __name__ == "__main__":
    unittest.main()
