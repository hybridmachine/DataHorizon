# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Stage 6B-1 Matrix Algebra & Array Statistics functions (fn_matrix_stats)."""

from contextlib import closing
from fractions import Fraction
import math
from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_array_equal,
    assert_excel_close,
    assert_formula_error,
    eval_array,
    eval_formula,
    verify_module_catalog,
)

load_module("fn_matrix_stats")


class MatrixStatsCatalogAndMetadataTests(unittest.TestCase):
    def test_verify_module_catalog(self):
        verify_module_catalog(self, "fn_matrix_stats")

    def test_all_11_functions_registered_with_expected_metadata(self):
        expected_names = {
            "MDETERM",
            "MINVERSE",
            "MMULT",
            "MUNIT",
            "TRANSPOSE",
            "FREQUENCY",
            "MODE.MULT",
            "LINEST",
            "LOGEST",
            "TREND",
            "GROWTH",
        }
        for name in expected_names:
            self.assertIn(name, REGISTRY, f"Missing registration for {name}")
            spec = REGISTRY[name]
            self.assertFalse(spec.array_lifting, f"{name} should disable element-wise array_lifting")

        self.assertEqual(REGISTRY["MUNIT"].xlfn, "_xlfn.")
        self.assertEqual(REGISTRY["MODE.MULT"].xlfn, "_xlfn.")
        for name in ("MDETERM", "MINVERSE", "MMULT", "MUNIT"):
            self.assertEqual(REGISTRY[name].category, "Math and trigonometry")
        self.assertEqual(REGISTRY["TRANSPOSE"].category, "Lookup and reference")
        for name in ("FREQUENCY", "MODE.MULT", "LINEST", "LOGEST", "TREND", "GROWTH"):
            self.assertEqual(REGISTRY[name].category, "Statistical")

    def test_catalog_examples_exact_equality_like_test_function_catalog(self):
        names = (
            "MDETERM",
            "MINVERSE",
            "MMULT",
            "MUNIT",
            "TRANSPOSE",
            "FREQUENCY",
            "MODE.MULT",
            "LINEST",
            "LOGEST",
            "TREND",
            "GROWTH",
        )
        with tempfile.TemporaryDirectory() as temp:
            for idx, name in enumerate(names):
                for ex_i, example in enumerate(REGISTRY[name].examples):
                    with closing(Workbook(Path(temp) / f"{idx}_{ex_i}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"ex-{idx}-{ex_i}",
                            "expected_state": book.state(),
                            "cells": [
                                *example.get("inputs", []),
                                {"row": 1, "col": 1, "source": example["formula"]},
                            ],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", example["formula"])
                        self.assertEqual(cell["value"], example["result"], example["formula"])


class MatrixAlgebraTests(unittest.TestCase):
    def test_mdeterm_basic_pivoting_singular_and_extreme_scale(self):
        assert_excel_close(self, eval_formula("=MDETERM(7)"), 7.0)
        assert_excel_close(self, eval_formula("=MDETERM({1,2;3,4})"), -2.0)
        # Requires row swaps during partial pivoting (leading zero): det = 0 - 1*(1-9) + 2*(1-6) = -2
        assert_excel_close(self, eval_formula("=MDETERM({0,1,2;1,2,3;3,1,1})"), -2.0)
        # 4x4 matrix with known determinant
        assert_excel_close(
            self,
            eval_formula("=MDETERM({1,3,5,9;1,3,1,7;4,3,9,7;5,2,0,9})"),
            -376.0,
        )
        # Singular 3x3
        assert_excel_close(self, eval_formula("=MDETERM({1,2,3;4,5,6;7,8,9})"), 0.0)
        # Identity matrix via MUNIT
        assert_excel_close(self, eval_formula("=MDETERM(MUNIT(5))"), 1.0)
        # Extreme alternating diagonal scales (avoids intermediate overflow/underflow)
        assert_excel_close(
            self,
            eval_formula("=MDETERM({1E200,0,0,0;0,1E200,0,0;0,0,1E-200,0;0,0,0,1E-200})"),
            1.0,
        )
        # Overflow -> #NUM!
        assert_formula_error(self, "=MDETERM({1E200,0;0,1E200})", "#NUM!")

    def test_mdeterm_errors(self):
        assert_formula_error(self, "=MDETERM({1,2,3;4,5,6})", "#VALUE!")
        assert_formula_error(self, '=MDETERM({1,"a";3,4})', "#VALUE!")
        assert_formula_error(self, "=MDETERM({1,TRUE;3,4})", "#VALUE!")
        assert_formula_error(self, "=MDETERM(A1:B2)", "#VALUE!", cells={"A1": 1, "B1": 2, "A2": 3})
        assert_formula_error(self, "=MDETERM({1,#DIV/0!;3,4})", "#DIV/0!")

    def test_minverse_identities_and_pivoting(self):
        # 1x1
        assert_array_equal(self, eval_array("=MINVERSE(4)"), [[0.25]])
        # 2x2
        assert_array_equal(self, eval_array("=MINVERSE({4,7;2,6})"), [[0.6, -0.7], [-0.2, 0.4]])
        # 3x3 requiring pivoting (leading zero) -> A * A^-1 == I
        cells = {
            "A1": 0, "B1": 2, "C1": 1,
            "A2": 1, "B2": -2, "C2": -3,
            "A3": -1, "B3": 1, "C3": 2,
        }
        prod = eval_array("=MMULT(A1:C3, MINVERSE(A1:C3))", cells=cells)
        assert_array_equal(self, prod, [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        # det(A^-1) == 1 / det(A)
        det_a = eval_formula("=MDETERM(A1:C3)", cells=cells)
        det_inv = eval_formula("=MDETERM(MINVERSE(A1:C3))", cells=cells)
        assert_excel_close(self, det_a * det_inv, 1.0)
        # Equilibrated small/large diagonal matrix still inverts cleanly
        inv_diag = eval_array("=MINVERSE({1,0;0,1E-100})")
        assert_array_equal(self, inv_diag, [[1.0, 0.0], [0.0, 1e100]])
        # Larger 12x12 diagonally dominant matrix: A * A^-1 == I_12
        n = 12
        big_cells = {}
        for r in range(1, n + 1):
            for c in range(1, n + 1):
                big_cells[(r, c)] = float(n + r) if r == c else float((r - c) % 3 - 1) * 0.25
        big_prod = eval_array("=MMULT(A1:L12, MINVERSE(A1:L12))", cells=big_cells)
        expected_id = [[1.0 if r == c else 0.0 for c in range(n)] for r in range(n)]
        assert_array_equal(self, big_prod, expected_id)

    def test_minverse_singular_and_errors(self):
        assert_formula_error(self, "=MINVERSE(0)", "#NUM!")
        assert_formula_error(self, "=MINVERSE({1,2;2,4})", "#NUM!")
        assert_formula_error(self, "=MINVERSE({1,2,3;4,5,6;7,8,9})", "#NUM!")
        assert_formula_error(self, "=MINVERSE({0,0;1,2})", "#NUM!")
        assert_formula_error(self, "=MINVERSE({1,2,3;4,5,6})", "#VALUE!")
        assert_formula_error(self, '=MINVERSE({1,"x";3,4})', "#VALUE!")
        assert_formula_error(self, "=MINVERSE({1,FALSE;3,4})", "#VALUE!")
        assert_formula_error(self, "=MINVERSE(A1:B2)", "#VALUE!", cells={"A1": 1, "B2": 1})
        assert_formula_error(self, "=MINVERSE({1,#N/A;3,4})", "#N/A")

    def test_mmult_shapes_and_errors(self):
        # (2x3) * (3x2) -> (2x2)
        res = eval_array("=MMULT({1,2,3;4,5,6},{7,8;9,10;11,12})")
        assert_array_equal(self, res, [[58, 64], [139, 154]])
        # Dot product (1x3) * (3x1) -> (1x1)
        assert_array_equal(self, eval_array("=MMULT({1,2,3},{4;5;6})"), [[32]])
        # Outer product (3x1) * (1x2) -> (3x2)
        assert_array_equal(self, eval_array("=MMULT({2;3;4},{10,20})"), [[20, 40], [30, 60], [40, 80]])
        # Scalar (1x1) * (1x1)
        assert_array_equal(self, eval_array("=MMULT(6,7)"), [[42]])
        # Dimension mismatch
        assert_formula_error(self, "=MMULT({1,2;3,4},{1,2,3})", "#VALUE!")
        # Non-numeric / blank / bool / error
        assert_formula_error(self, '=MMULT({1,"a"},{1;2})', "#VALUE!")
        assert_formula_error(self, "=MMULT({1,TRUE},{1;2})", "#VALUE!")
        assert_formula_error(self, "=MMULT(A1:B1,C1:C2)", "#VALUE!", cells={"A1": 1, "C1": 1, "C2": 2})
        assert_formula_error(self, "=MMULT({1,#VALUE!},{1;2})", "#VALUE!")

    def test_munit_valid_and_errors(self):
        assert_array_equal(self, eval_array("=MUNIT(1)"), [[1]])
        assert_array_equal(self, eval_array("=MUNIT(3)"), [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        # Truncates fractional dimension toward zero
        assert_array_equal(self, eval_array("=MUNIT(2.9)"), [[1, 0], [0, 1]])
        # Numeric text & TRUE coerce
        assert_array_equal(self, eval_array('=MUNIT("2")'), [[1, 0], [0, 1]])
        assert_array_equal(self, eval_array("=MUNIT(TRUE)"), [[1]])
        # Invalid dimensions
        assert_formula_error(self, "=MUNIT(0)", "#VALUE!")
        assert_formula_error(self, "=MUNIT(-2)", "#VALUE!")
        assert_formula_error(self, "=MUNIT(FALSE)", "#VALUE!")
        assert_formula_error(self, '=MUNIT("abc")', "#VALUE!")
        assert_formula_error(self, "=MUNIT(257)", "#LIMIT!")

    def test_transpose_shapes_types_blanks_and_errors(self):
        assert_array_equal(self, eval_array("=TRANSPOSE({1,2,3;4,5,6})"), [[1, 4], [2, 5], [3, 6]])
        assert_array_equal(self, eval_array("=TRANSPOSE({10,20,30})"), [[10], [20], [30]])
        assert_array_equal(self, eval_array("=TRANSPOSE({10;20;30})"), [[10, 20, 30]])
        # Preserves mixed types and converts empty range cells to 0
        cells = {
            "A1": 1,
            "B1": "hi",
            # C1 intentionally blank
            "A2": True,
            "B2": Temporal("2024-05-10", "date"),
            "C2": "=1/0",
        }
        t = eval_array("=TRANSPOSE(A1:C2)", cells=cells)
        assert_array_equal(
            self,
            t,
            [
                [1, True],
                ["hi", Temporal("2024-05-10", "date")],
                [0, "#DIV/0!"],
            ],
        )
        # Double transpose round-trip
        assert_array_equal(self, eval_array("=TRANSPOSE(TRANSPOSE({1,2;3,4;5,6}))"), [[1, 2], [3, 4], [5, 6]])
        # #CYCLE! is never masked
        assert_formula_error(self, "=TRANSPOSE(A1:A2)", "#CYCLE!", cells={"A1": "=A1", "A2": 1})


class FrequencyAndModeMultTests(unittest.TestCase):
    def test_frequency_sorted_unsorted_and_duplicate_bins(self):
        # Sorted bins
        assert_array_equal(
            self,
            eval_array("=FREQUENCY({79,85,78,85,50,81,95,88,97},{70,79,89})"),
            [[1], [2], [4], [2]],
        )
        # Unsorted bins + duplicate bins: ties placed in FIRST occurrence, 0 in duplicate!
        assert_array_equal(
            self,
            eval_array("=FREQUENCY({5,10,15,20,25,35},{20,10,20,30})"),
            [[2], [2], [0], [1], [1]],
        )
        # Negative values & exact boundaries
        assert_array_equal(
            self,
            eval_array("=FREQUENCY({-10,-5,0,5,10},{-5,0,5})"),
            [[2], [1], [1], [1]],
        )

    def test_frequency_blanks_text_booleans_empty_and_errors(self):
        cells = {
            "A1": 10, "A2": "text", "A3": True, "A4": 25, "A5": 5,  # A6 blank
            "B1": 10, "B2": "skip", "B3": 20, "B4": False,
        }
        # Only numeric bins 10 and 20 participate -> 3x1 output
        assert_array_equal(self, eval_array("=FREQUENCY(A1:A6, B1:B4)", cells=cells), [[2], [0], [1]])
        # Empty / non-numeric bins_array -> single count of all numeric data
        assert_array_equal(self, eval_array("=FREQUENCY(A1:A6, C1:C2)", cells=cells), [[3]])
        # Empty data_array -> all zeros
        assert_array_equal(self, eval_array("=FREQUENCY(C1:C3, B1:B4)", cells=cells), [[0], [0], [0]])
        # Temporal dates participate as numeric serials
        date_cells = {
            "A1": Temporal("2024-01-01", "date"),
            "A2": Temporal("2024-01-15", "date"),
            "A3": Temporal("2024-02-01", "date"),
            "B1": Temporal("2024-01-15", "date"),
        }
        assert_array_equal(self, eval_array("=FREQUENCY(A1:A3, B1:B1)", cells=date_cells), [[2], [1]])
        # Large-offset X in TREND preserves full precision via centered prediction
        assert_array_equal(
            self,
            eval_array("=TREND({8;11;14;17},{1000000001;1000000002;1000000003;1000000004},{1000000005;1000000006})"),
            [[20.0], [23.0]],
        )
        # Errors propagate from either argument
        assert_formula_error(self, "=FREQUENCY({1,#DIV/0!},{2})", "#DIV/0!")
        assert_formula_error(self, "=FREQUENCY({1,2},{#N/A})", "#N/A")

    def test_mode_mult_single_multi_order_and_errors(self):
        # Multiple ties returned vertically in first-occurrence order
        assert_array_equal(self, eval_array("=MODE.MULT({5,3,1,3,5,2,5,3})"), [[5.0], [3.0]])
        # Single mode
        assert_array_equal(self, eval_array("=MODE.MULT({1,2,2,3})"), [[2.0]])
        # Multiple args + ranges + referenced text/bool/blank ignored
        cells = {"A1": 4, "A2": "txt", "A3": True, "A4": 7, "A5": 4, "B1": 7}
        assert_array_equal(self, eval_array("=MODE.MULT(A1:A6, B1, 9)", cells=cells), [[4.0], [7.0]])
        # Direct numeric text & bool coerce (matching iter_numbers / MODE.SNGL)
        assert_array_equal(self, eval_array('=MODE.MULT(1, TRUE, "2", 2)'), [[1.0], [2.0]])
        # Negative zero merges with positive zero
        assert_array_equal(self, eval_array("=MODE.MULT({-0, 0, 5})"), [[0.0]])
        # No repeats -> #N/A
        assert_formula_error(self, "=MODE.MULT({1,2,3,4})", "#N/A")
        assert_formula_error(self, "=MODE.MULT(A1:A3)", "#N/A", cells={"A1": "only text"})
        # Error propagation
        assert_formula_error(self, "=MODE.MULT({1,1,#DIV/0!})", "#DIV/0!")


class RegressionFunctionsTests(unittest.TestCase):
    def test_linest_simple_and_stats_cross_check(self):
        # Noisy simple linear regression cross-checked against SLOPE/INTERCEPT/RSQ/STEYX
        cells = {
            "A1": 2.1, "A2": 3.9, "A3": 6.2, "A4": 7.8, "A5": 10.5,
            "B1": 1, "B2": 2, "B3": 3, "B4": 4, "B5": 5,
        }
        slope = eval_formula("=SLOPE(A1:A5,B1:B5)", cells=cells)
        intercept = eval_formula("=INTERCEPT(A1:A5,B1:B5)", cells=cells)
        rsq = eval_formula("=RSQ(A1:A5,B1:B5)", cells=cells)
        steyx = eval_formula("=STEYX(A1:A5,B1:B5)", cells=cells)

        # stats=FALSE -> 1x2 [m, b]
        simple = eval_array("=LINEST(A1:A5,B1:B5)", cells=cells)
        assert_array_equal(self, simple, [[slope, intercept]])

        # stats=TRUE -> 5x2 full table
        full = eval_array("=LINEST(A1:A5,B1:B5,TRUE,TRUE)", cells=cells)
        self.assertEqual(full.shape, (5, 2))
        assert_excel_close(self, full.get(0, 0), slope)
        assert_excel_close(self, full.get(0, 1), intercept)
        assert_excel_close(self, full.get(2, 0), rsq)
        assert_excel_close(self, full.get(2, 1), steyx)
        assert_excel_close(self, full.get(3, 1), 3.0)  # df = n - 2 = 3

        # Verify exact standard errors and F-stat analytically:
        # sxx = sum((x - 3)^2) = 10, mse = steyx^2, se_m = steyx / sqrt(10), se_b = steyx * sqrt(1/5 + 9/10)
        mse = steyx * steyx
        assert_excel_close(self, full.get(1, 0), steyx / math.sqrt(10.0))
        assert_excel_close(self, full.get(1, 1), steyx * math.sqrt(1.0 / 5.0 + 9.0 / 10.0))
        ss_resid = full.get(4, 1)
        ss_reg = full.get(4, 0)
        assert_excel_close(self, ss_resid, 3.0 * mse)
        assert_excel_close(self, full.get(3, 0), ss_reg / mse)
        assert_excel_close(self, ss_reg / (ss_reg + ss_resid), rsq)

    def test_linest_const_false_and_omitted_x(self):
        # Omitted known_x's defaults to {1, 2, 3, 4}
        assert_array_equal(self, eval_array("=LINEST({5,8,11,14})"), [[3.0, 2.0]])
        # Omitted known_x's with const=FALSE, stats=TRUE: y = [2.1, 3.9, 6.2, 7.8], x = [1, 2, 3, 4]
        res = eval_array("=LINEST({2.1,3.9,6.2,7.8}, , FALSE, TRUE)")
        self.assertEqual(res.shape, (5, 2))
        # Exact OLS through origin: m = sum(x*y) / sum(x^2) = (2.1+7.8+18.6+31.2)/30 = 59.7/30 = 1.99
        m = 59.7 / 30.0
        ys = [2.1, 3.9, 6.2, 7.8]
        xs = [1.0, 2.0, 3.0, 4.0]
        ss_resid = sum((y - m * x) ** 2 for x, y in zip(xs, ys))
        ss_tot = sum(y * y for y in ys)  # uncentered!
        ss_reg = ss_tot - ss_resid
        df = 3.0
        sey = math.sqrt(ss_resid / df)
        se_m = sey / math.sqrt(30.0)
        f_stat = (ss_reg / 1.0) / (ss_resid / df)
        assert_array_equal(
            self,
            res,
            [
                [m, 0.0],
                [se_m, "#N/A"],
                [ss_reg / ss_tot, sey],
                [f_stat, df],
                [ss_reg, ss_resid],
            ],
        )

    def test_linest_multiple_regression_col_row_and_microsoft_example(self):
        # Multiple regression (column layout): y = 2*x1 + 3*x2 + 5 (noiseless)
        # Excel returns reversed slope order: [m2, m1, b] = [3, 2, 5]
        cells = {
            "A1": 10, "A2": 15, "A3": 14, "A4": 23, "A5": 25,
            "B1": 1,  "B2": 2,  "B3": 3,  "B4": 3,  "B5": 4,
            "C1": 1,  "C2": 2,  "C3": 1,  "C4": 4,  "C5": 4,
        }
        assert_array_equal(self, eval_array("=LINEST(A1:A5, B1:C5)", cells=cells), [[3.0, 2.0, 5.0]])

        # Exact fit stats=TRUE: F is #NUM!, pad col 2 with #N/A in rows 3..5
        exact_stats = eval_array("=LINEST(A1:A5, B1:C5, TRUE, TRUE)", cells=cells)
        assert_array_equal(
            self,
            exact_stats,
            [
                [3.0, 2.0, 5.0],
                [0.0, 0.0, 0.0],
                [1.0, 0.0, "#N/A"],
                ["#NUM!", 2.0, "#N/A"],
                [161.2, 0.0, "#N/A"],
            ],
        )

        # Row layout: known_y's is 1x5, known_x's is 2x5 -> identical coefficients [m2, m1, b]
        row_res = eval_array("=LINEST({10,15,14,23,25},{1,2,3,3,4;1,2,1,4,4})")
        assert_array_equal(self, row_res, [[3.0, 2.0, 5.0]])

        # Multi-predictor 4-variable regression cross-checked against exact rational normal equations
        ms_y = [142000, 144000, 151000, 150000, 139000, 169000, 126000, 142900, 163000, 169000, 149000]
        ms_x = [
            [2310, 2, 2, 20],
            [2333, 2, 2, 12],
            [2356, 3, 1.5, 33],
            [2379, 3, 2, 43],
            [2402, 2, 3, 53],
            [2425, 4, 2, 23],
            [2448, 2, 1.5, 99],
            [2471, 2, 2, 34],
            [2494, 3, 3, 23],
            [2517, 4, 4, 55],
            [2540, 2, 3, 22],
        ]
        ms_cells = {}
        for i, yv in enumerate(ms_y, start=1):
            ms_cells[(i, 1)] = yv
            for j, xv in enumerate(ms_x[i - 1], start=2):
                ms_cells[(i, j)] = xv
        ms_out = eval_array("=LINEST(A1:A11, B1:E11, TRUE, TRUE)", cells=ms_cells)
        self.assertEqual(ms_out.shape, (5, 5))

        # Exact rational reference solution (A^T A)^{-1} A^T y and covariance diagonal
        a_mat = [[Fraction(str(row[j])) for j in (3, 2, 1, 0)] + [Fraction(1)] for row in ms_x]
        y_vec = [Fraction(str(v)) for v in ms_y]
        p = 5
        ata = [[sum(a_mat[i][r] * a_mat[i][c] for i in range(len(y_vec))) for c in range(p)] for r in range(p)]
        aty = [sum(a_mat[i][r] * y_vec[i] for i in range(len(y_vec))) for r in range(p)]
        aug = [ata[r] + [Fraction(1 if r == c else 0) for c in range(p)] + [aty[r]] for r in range(p)]
        for k_idx in range(p):
            piv = aug[k_idx][k_idx]
            aug[k_idx] = [v / piv for v in aug[k_idx]]
            for r_idx in range(p):
                if r_idx != k_idx:
                    fac = aug[r_idx][k_idx]
                    aug[r_idx] = [aug[r_idx][c] - fac * aug[k_idx][c] for c in range(2 * p + 1)]
        beta_exact = [aug[r][-1] for r in range(p)]
        cov_diag = [aug[r][p + r] for r in range(p)]
        y_bar = sum(y_vec) / len(y_vec)
        ss_tot = sum((yv - y_bar) ** 2 for yv in y_vec)
        ss_resid = sum((y_vec[i] - sum(a_mat[i][j] * beta_exact[j] for j in range(p))) ** 2 for i in range(len(y_vec)))
        ss_reg = ss_tot - ss_resid
        df = len(y_vec) - p
        mse = ss_resid / df
        for col_idx in range(p):
            assert_excel_close(self, ms_out.get(0, col_idx), float(beta_exact[col_idx]), tier=2)
            assert_excel_close(self, ms_out.get(1, col_idx), math.sqrt(float(mse * cov_diag[col_idx])), tier=2)
        assert_excel_close(self, ms_out.get(2, 0), float(ss_reg / ss_tot), tier=2)
        assert_excel_close(self, ms_out.get(2, 1), math.sqrt(float(mse)), tier=2)
        assert_excel_close(self, ms_out.get(3, 0), float((ss_reg / 4) / mse), tier=2)
        assert_excel_close(self, ms_out.get(3, 1), float(df))
        assert_excel_close(self, ms_out.get(4, 0), float(ss_reg), tier=2)
        assert_excel_close(self, ms_out.get(4, 1), float(ss_resid), tier=2)
        for r_idx in (2, 3, 4):
            for c_idx in (2, 3, 4):
                self.assertIsInstance(ms_out.get(r_idx, c_idx), FormulaError)
                self.assertEqual(ms_out.get(r_idx, c_idx).code, "#N/A")

    def test_linest_numerical_stability_collinearity_and_2d_layout(self):
        # Large-offset ill-conditioned X: x = 1e9 + {1,2,3,4}, y = 3*(x - 1e9) + 5 = {8,11,14,17}
        res_offset = eval_array("=LINEST({8;11;14;17},{1000000001;1000000002;1000000003;1000000004})")
        assert_excel_close(self, res_offset.get(0, 0), 3.0)
        assert_excel_close(self, res_offset.get(0, 1), -2999999995.0, tier=2)

        # Collinear predictors: x2 = 2 * x1 -> one column dropped with m=0, se=0, df=n-2
        collinear = eval_array("=LINEST({3;5;7;9},{1,2;2,4;3,6;4,8},TRUE,TRUE)")
        self.assertEqual(collinear.shape, (5, 3))
        # Verify predictions match y exactly and one slope + SE is 0.0
        m2, m1, b = collinear.get(0, 0), collinear.get(0, 1), collinear.get(0, 2)
        for x1 in (1.0, 2.0, 3.0, 4.0):
            assert_excel_close(self, m1 * x1 + m2 * (2.0 * x1) + b, 2.0 * x1 + 1.0)
        self.assertTrue(m1 == 0.0 or m2 == 0.0)
        assert_excel_close(self, collinear.get(3, 1), 2.0)  # df = 4 - 2 = 2 (rank 2, not 3!)

        # Constant predictor with const=TRUE -> slope=0, b=mean(y)
        const_x = eval_array("=LINEST({2;4;6},{5;5;5},TRUE,TRUE)")
        assert_array_equal(
            self,
            const_x,
            [
                [0.0, 4.0],
                [0.0, math.sqrt(8.0 / 2.0 / 3.0)],
                [0.0, 2.0],
                ["#NUM!", 2.0],
                [0.0, 8.0],
            ],
        )

        # 2D block layout (2x2 known_y's and 2x2 known_x's)
        res_2d = eval_array("=LINEST({3,5;7,9},{1,2;3,4})")
        assert_array_equal(self, res_2d, [[2.0, 1.0]])

        # Underdetermined system (k=3 predictors > n=2 observations): drops redundant columns cleanly
        under = eval_array("=LINEST({5;9},{1,2,3;2,5,7},TRUE,TRUE)")
        self.assertEqual(under.shape, (5, 4))
        assert_excel_close(self, under.get(3, 1), 0.0)  # df = 2 - 2 = 0
        # Fitted prediction reproduces both observed points
        m3, m2, m1, b_u = under.get(0, 0), under.get(0, 1), under.get(0, 2), under.get(0, 3)
        assert_excel_close(self, m1 * 1 + m2 * 2 + m3 * 3 + b_u, 5.0)
        assert_excel_close(self, m1 * 2 + m2 * 5 + m3 * 7 + b_u, 9.0)

        # Zero degrees of freedom (n=2, k=1, const=TRUE) -> #DIV/0! for SE/sey, #NUM! for F
        zero_df = eval_array("=LINEST({3;5},{1;2},TRUE,TRUE)")
        assert_array_equal(
            self,
            zero_df,
            [
                [2.0, 1.0],
                ["#DIV/0!", "#DIV/0!"],
                [1.0, "#DIV/0!"],
                ["#NUM!", 0.0],
                [2.0, 0.0],
            ],
        )

    def test_linest_errors(self):
        assert_formula_error(self, "=LINEST({1;2;3},{1;2})", "#REF!")
        assert_formula_error(self, "=LINEST({1;2;3},{1,2,3})", "#REF!")
        assert_formula_error(self, "=LINEST({1,2;3,4},{1,2,3;4,5,6})", "#REF!")
        assert_formula_error(self, '=LINEST({1;"a";3},{1;2;3})', "#VALUE!")
        assert_formula_error(self, "=LINEST({1;TRUE;3},{1;2;3})", "#VALUE!")
        assert_formula_error(self, "=LINEST(A1:A3,B1:B3)", "#VALUE!", cells={"A1": 1, "A3": 3, "B1": 1, "B2": 2, "B3": 3})
        assert_formula_error(self, "=LINEST({1;#DIV/0!;3},{1;2;3})", "#DIV/0!")

    def test_logest_basic_multi_const_false_stats_and_errors(self):
        # Single variable: y = 3 * 2^x
        assert_array_equal(self, eval_array("=LOGEST({6,12,24,48},{1,2,3,4})"), [[2.0, 3.0]])
        # Omitted known_x's
        assert_array_equal(self, eval_array("=LOGEST({6,12,24,48})"), [[2.0, 3.0]])
        # const=FALSE forces b = 1: y = 2^x -> [2, 1]
        assert_array_equal(self, eval_array("=LOGEST({2,4,8,16},{1,2,3,4},FALSE)"), [[2.0, 1.0]])
        # Multiple predictors: y = 5 * 2^x1 * 3^x2 -> [3, 2, 5]
        multi = eval_array("=LOGEST({30;180;120;1080},{1,1;2,2;3,1;3,3})")
        assert_array_equal(self, multi, [[3.0, 2.0, 5.0]])

        # Noisy stats=TRUE matches log-space LINEST rows 2..5 identically
        ys = [2.2, 4.1, 7.8, 16.5, 31.2]
        xs = [1.0, 2.0, 3.0, 4.0, 5.0]
        cells = {f"A{i}": ys[i - 1] for i in range(1, 6)}
        cells.update({f"B{i}": xs[i - 1] for i in range(1, 6)})
        cells.update({f"C{i}": math.log(ys[i - 1]) for i in range(1, 6)})
        log_out = eval_array("=LOGEST(A1:A5,B1:B5,TRUE,TRUE)", cells=cells)
        lin_out = eval_array("=LINEST(C1:C5,B1:B5,TRUE,TRUE)", cells=cells)
        assert_excel_close(self, log_out.get(0, 0), math.exp(lin_out.get(0, 0)))
        assert_excel_close(self, log_out.get(0, 1), math.exp(lin_out.get(0, 1)))
        for r in range(1, 5):
            for c in range(2):
                assert_excel_close(self, log_out.get(r, c), lin_out.get(r, c))

        # const=FALSE stats=TRUE -> se_b is #N/A
        log_cf = eval_array("=LOGEST(A1:A5,B1:B5,FALSE,TRUE)", cells=cells)
        assert_excel_close(self, log_cf.get(0, 1), 1.0)
        self.assertIsInstance(log_cf.get(1, 1), FormulaError)
        self.assertEqual(log_cf.get(1, 1).code, "#N/A")

        # Non-positive y -> #NUM!
        assert_formula_error(self, "=LOGEST({0,2,4},{1,2,3})", "#NUM!")
        assert_formula_error(self, "=LOGEST({-1,2,4},{1,2,3})", "#NUM!")
        # Shape mismatch -> #REF!, non-numeric -> #VALUE!
        assert_formula_error(self, "=LOGEST({2,4,8},{1,2})", "#REF!")
        assert_formula_error(self, '=LOGEST({2,"x",8},{1,2,3})', "#VALUE!")

    def test_trend_shapes_const_false_and_errors(self):
        # Single predictor, omitted new_x's -> same shape as known_y's
        assert_array_equal(self, eval_array("=TREND({3;5;7},{1;2;3})"), [[3.0], [5.0], [7.0]])
        assert_array_equal(self, eval_array("=TREND({3,5,7},{1,2,3})"), [[3.0, 5.0, 7.0]])
        # Omitted known_x's, explicit new_x's
        assert_array_equal(self, eval_array("=TREND({3;5;7}, , {4,5;6,7})"), [[9.0, 11.0], [13.0, 15.0]])
        # const=FALSE
        assert_array_equal(self, eval_array("=TREND({2;4;6},{1;2;3},{5;10},FALSE)"), [[10.0], [20.0]])
        # Multiple predictors (column layout -> N x 1 output)
        assert_array_equal(
            self,
            eval_array("=TREND({10;15;14;23;25},{1,1;2,2;3,1;3,4;4,4},{5,2;0,0})"),
            [[21.0], [5.0]],
        )
        # Multiple predictors (row layout -> 1 x N output)
        assert_array_equal(
            self,
            eval_array("=TREND({10,15,14,23,25},{1,2,3,3,4;1,2,1,4,4},{5,0;2,0})"),
            [[21.0, 5.0]],
        )
        # 2D block layout with omitted new_x's
        assert_array_equal(self, eval_array("=TREND({3,5;7,9},{1,2;3,4})"), [[3.0, 5.0], [7.0, 9.0]])
        # Large-offset X in TREND preserves full precision via centered prediction
        assert_array_equal(
            self,
            eval_array("=TREND({8;11;14;17},{1000000001;1000000002;1000000003;1000000004},{1000000005;1000000006})"),
            [[20.0], [23.0]],
        )
        # Errors
        assert_formula_error(self, "=TREND({10;15;14;23;25},{1,1;2,2;3,1;3,4;4,4},{1,2,3})", "#REF!")
        assert_formula_error(self, "=TREND({1;2;3},{1;2})", "#REF!")
        assert_formula_error(self, '=TREND({3;5;7},{1;2;3},{4;"bad"})', "#VALUE!")

    def test_growth_shapes_const_false_and_errors(self):
        # Single predictor
        assert_array_equal(self, eval_array("=GROWTH({6;12;24},{1;2;3},{4;5})"), [[48.0], [96.0]])
        # Omitted known_x's & new_x's -> reproduces exact fit in row shape
        assert_array_equal(self, eval_array("=GROWTH({6,12,24})"), [[6.0, 12.0, 24.0]])
        # const=FALSE (b = 1)
        assert_array_equal(self, eval_array("=GROWTH({2;4;8},{1;2;3},{0;4},FALSE)"), [[1.0], [16.0]])
        # Multiple predictors (column layout): y = 5 * 2^x1 * 3^x2
        assert_array_equal(
            self,
            eval_array("=GROWTH({30;180;120;1080},{1,1;2,2;3,1;3,3},{2,1;0,0})"),
            [[60.0], [5.0]],
        )
        # Multiple predictors (row layout)
        assert_array_equal(
            self,
            eval_array("=GROWTH({30,180,120,1080},{1,2,3,3;1,2,1,3},{2,0;1,0})"),
            [[60.0, 5.0]],
        )
        # Temporal dates in known_x's and new_x's
        date_cells = {
            "A1": 10, "A2": 20, "A3": 40,
            "B1": Temporal("2024-01-01", "date"),
            "B2": Temporal("2024-01-02", "date"),
            "B3": Temporal("2024-01-03", "date"),
            "C1": Temporal("2024-01-04", "date"),
        }
        assert_array_equal(self, eval_array("=GROWTH(A1:A3,B1:B3,C1:C1)", cells=date_cells), [[80.0]])
        # Large-offset X in TREND preserves full precision via centered prediction
        assert_array_equal(
            self,
            eval_array("=TREND({8;11;14;17},{1000000001;1000000002;1000000003;1000000004},{1000000005;1000000006})"),
            [[20.0], [23.0]],
        )
        # Errors
        assert_formula_error(self, "=GROWTH({0;2;4},{1;2;3})", "#NUM!")
        assert_formula_error(self, "=GROWTH({-2;4;8},{1;2;3})", "#NUM!")
        assert_formula_error(self, "=GROWTH({30;180;120;1080},{1,1;2,2;3,1;3,3},{1,2,3})", "#REF!")


class WorkbookMatrixStatsSpillTests(unittest.TestCase):
    def test_workbook_spills_matrix_and_stats_functions(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "matrix_spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        # 2x2 matrix in A1:B2
                        {"row": 1, "col": 1, "source": "4"},
                        {"row": 1, "col": 2, "source": "7"},
                        {"row": 2, "col": 1, "source": "2"},
                        {"row": 2, "col": 2, "source": "6"},
                        # MINVERSE spills into D1:E2
                        {"row": 1, "col": 4, "source": "=MINVERSE(A1:B2)"},
                        # MMULT using spill ref D1# spills into G1:H2 -> identity
                        {"row": 1, "col": 7, "source": "=MMULT(A1:B2,D1#)"},
                        # MUNIT(2) spills into A4:B5
                        {"row": 4, "col": 1, "source": "=MUNIT(2)"},
                        # TRANSPOSE(A1:B2) spills into D4:E5
                        {"row": 4, "col": 4, "source": "=TRANSPOSE(A1:B2)"},
                        # FREQUENCY spills into G4:G6
                        {"row": 4, "col": 7, "source": "=FREQUENCY(A1:B2,{3,6})"},
                        # MODE.MULT spills into I4:I5
                        {"row": 4, "col": 9, "source": "=MODE.MULT({10,20,10,30,20})"},
                        # LINEST 5x2 spills into A7:B11 (const=FALSE -> B8 is #N/A)
                        {"row": 7, "col": 1, "source": "=LINEST({2.1;3.9;6.2;7.8},{1;2;3;4},FALSE,TRUE)"},
                        # TREND spills into D7:D8
                        {"row": 7, "col": 4, "source": "=TREND({3;5;7},{1;2;3},{4;5})"},
                        # GROWTH spills into F7:F8
                        {"row": 7, "col": 6, "source": "=GROWTH({2;4;8},{1;2;3},{4;5})"},
                        # LOGEST spills into H7:I7
                        {"row": 7, "col": 8, "source": "=LOGEST({6;12;24},{1;2;3})"},
                    ],
                })
                resp = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 12, "c2": 10})
                by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}

                # MINVERSE D1:E2
                assert_excel_close(self, by_coord[(1, 4)]["value"], 0.6)
                assert_excel_close(self, by_coord[(1, 5)]["value"], -0.7)
                assert_excel_close(self, by_coord[(2, 4)]["value"], -0.2)
                assert_excel_close(self, by_coord[(2, 5)]["value"], 0.4)
                self.assertEqual(by_coord[(2, 5)]["kind"], "spilled")
                self.assertEqual(by_coord[(2, 5)]["spill_origin"], "D1")

                # MMULT(A1:B2, D1#) -> identity in G1:H2
                assert_excel_close(self, by_coord[(1, 7)]["value"], 1.0)
                assert_excel_close(self, by_coord[(1, 8)]["value"], 0.0)
                assert_excel_close(self, by_coord[(2, 7)]["value"], 0.0)
                assert_excel_close(self, by_coord[(2, 8)]["value"], 1.0)

                # MUNIT(2) in A4:B5
                self.assertEqual(by_coord[(4, 1)]["value"], 1)
                self.assertEqual(by_coord[(4, 2)]["value"], 0)
                self.assertEqual(by_coord[(5, 1)]["value"], 0)
                self.assertEqual(by_coord[(5, 2)]["value"], 1)

                # TRANSPOSE in D4:E5
                self.assertEqual(by_coord[(4, 4)]["value"], 4)
                self.assertEqual(by_coord[(4, 5)]["value"], 2)
                self.assertEqual(by_coord[(5, 4)]["value"], 7)
                self.assertEqual(by_coord[(5, 5)]["value"], 6)

                # FREQUENCY(A1:B2={4,7,2,6}, {3,6}) -> [1, 2, 1] in G4:G6
                self.assertEqual(by_coord[(4, 7)]["value"], 1)
                self.assertEqual(by_coord[(5, 7)]["value"], 2)
                self.assertEqual(by_coord[(6, 7)]["value"], 1)

                # MODE.MULT in I4:I5
                self.assertEqual(by_coord[(4, 9)]["value"], 10.0)
                self.assertEqual(by_coord[(5, 9)]["value"], 20.0)
                self.assertEqual(by_coord[(5, 9)]["spill_origin"], "I4")

                # LINEST 5x2 in A7:B11 with const=FALSE -> B8 is #N/A error cell
                assert_excel_close(self, by_coord[(7, 1)]["value"], 1.99)
                assert_excel_close(self, by_coord[(7, 2)]["value"], 0.0)
                self.assertEqual(by_coord[(8, 2)]["kind"], "spilled")
                self.assertEqual(by_coord[(8, 2)]["calculation"], "error")
                self.assertEqual(by_coord[(8, 2)]["display"], "#N/A")
                assert_excel_close(self, by_coord[(10, 2)]["value"], 3.0)

                # TREND in D7:D8
                assert_excel_close(self, by_coord[(7, 4)]["value"], 9.0)
                assert_excel_close(self, by_coord[(8, 4)]["value"], 11.0)

                # GROWTH in F7:F8
                assert_excel_close(self, by_coord[(7, 6)]["value"], 16.0)
                assert_excel_close(self, by_coord[(8, 6)]["value"], 32.0)

                # LOGEST in H7:I7
                assert_excel_close(self, by_coord[(7, 8)]["value"], 2.0)
                assert_excel_close(self, by_coord[(7, 9)]["value"], 3.0)

    def test_workbook_spill_obstruction_recovery_and_frequency_spill_ref(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "spill_obstruct.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "=MUNIT(2)"},
                        {"row": 2, "col": 2, "source": "blocker"},
                    ],
                })
                blocked = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 3, "c2": 3})["cells"]}
                self.assertEqual(blocked[(1, 1)]["calculation"], "error")
                self.assertEqual(blocked[(1, 1)]["display"], "#SPILL!")

                # Clear blocker and add FREQUENCY consuming A1# spill range
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 2, "col": 2, "source": ""},
                        {"row": 1, "col": 4, "source": "=FREQUENCY(A1#,{0,1})"},
                    ],
                })
                clear = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 4, "c2": 5})["cells"]}
                self.assertEqual(clear[(1, 1)]["value"], 1)
                self.assertEqual(clear[(2, 2)]["value"], 1)
                self.assertEqual(clear[(2, 2)]["spill_origin"], "A1")
                # MUNIT(2) has two 0s and two 1s -> FREQUENCY(A1#, {0, 1}) = [2, 2, 0]
                self.assertEqual(clear[(1, 4)]["value"], 2)
                self.assertEqual(clear[(2, 4)]["value"], 2)
                self.assertEqual(clear[(3, 4)]["value"], 0)
                self.assertEqual(clear[(3, 4)]["spill_origin"], "D1")


if __name__ == "__main__":
    unittest.main()
