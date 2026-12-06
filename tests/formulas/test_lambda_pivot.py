# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive tests for Stage 6B-3 functional programming & analytical pivoting functions."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon.engine import Workbook
from datahorizon.formulas.arrays import ArrayValue
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.registry import REGISTRY, load_module

from formulas.helpers import (
    assert_array_equal,
    assert_excel_close,
    assert_formula_error,
    eval_array,
    eval_formula,
    verify_module_catalog,
)

load_module("fn_lambda_pivot")

EXPECTED_FUNCTIONS = {
    "LET",
    "LAMBDA",
    "ISOMITTED",
    "MAP",
    "REDUCE",
    "SCAN",
    "BYROW",
    "BYCOL",
    "MAKEARRAY",
    "GROUPBY",
    "PIVOTBY",
}


class CatalogAndRegistrationTests(unittest.TestCase):
    def test_all_11_functions_registered_with_expected_flags(self):
        for name in EXPECTED_FUNCTIONS:
            spec = REGISTRY.get(name)
            self.assertIsNotNone(spec, f"{name} not registered")
            self.assertTrue(spec.takes_refs, f"{name} must set takes_refs=True")
            self.assertFalse(spec.array_lifting, f"{name} must set array_lifting=False")
            self.assertEqual(spec.xlfn, "_xlfn.", f"{name} must set xlfn='_xlfn.'")

        self.assertEqual(REGISTRY["ISOMITTED"].category, "Information")
        self.assertEqual(REGISTRY["GROUPBY"].category, "Lookup and reference")
        self.assertEqual(REGISTRY["PIVOTBY"].category, "Lookup and reference")
        for name in ("LET", "LAMBDA", "MAP", "REDUCE", "SCAN", "BYROW", "BYCOL", "MAKEARRAY"):
            self.assertEqual(REGISTRY[name].category, "Logical")

    def test_verify_module_catalog(self):
        verify_module_catalog(self, "fn_lambda_pivot")


class LetLambdaIsomittedTests(unittest.TestCase):
    def test_let_sequential_shadowing_and_ranges(self):
        self.assertEqual(eval_formula("=LET(x, 5, x * 2)"), 10.0)
        self.assertEqual(eval_formula("=LET(x, 3, y, x + 4, z, x * y, z + 1)"), 22.0)
        # Case-insensitive lookup and nested shadowing with clean scope restoration
        self.assertEqual(eval_formula("=LET(x, 10, LET(X, 99, x) + x)"), 109.0)
        # Range binding preserves reference and does not prematurely raise on errors
        cells = {"A1": 10, "A2": "=1/0", "A3": 30}
        self.assertEqual(eval_formula("=LET(r, A1:A3, COUNT(r))", cells), 2)
        self.assertEqual(eval_formula("=LET(r, A1:A1, SUM(r))", cells), 10)
        # Unused cell error does not fail; IFERROR catches referenced error
        self.assertEqual(eval_formula("=LET(bad, 1/0, good, 42, good)"), 42.0)
        self.assertEqual(eval_formula("=LET(bad, 1/0, IFERROR(bad, 99))"), 99.0)
        assert_formula_error(self, "=LET(bad, 1/0, bad)", "#DIV/0!")
        # #CYCLE! in unused binding must still propagate
        assert_formula_error(self, "=LET(bad, A1, 5)", "#CYCLE!", {"A1": "=A1"})
        # Shadowing a built-in function name with a value or binding an eta function
        self.assertEqual(eval_formula("=LET(sum, 10, sum + 5)"), 15.0)
        self.assertEqual(eval_formula("=LET(f, SUM, f(1, 2, 3))"), 6.0)

    def test_let_validation_errors(self):
        assert_formula_error(self, "=LET(x, 1)", "#NAME?")  # < 3 args
        assert_formula_error(self, "=LET(x, 1, y, 2)", "#VALUE!")  # even arg count
        assert_formula_error(self, "=LET(1, 2, 3)", "#VALUE!")  # non-identifier
        assert_formula_error(self, '=LET("x", 2, 3)', "#VALUE!")
        assert_formula_error(self, "=LET(A1, 2, A1)", "#VALUE!")  # cell ref
        assert_formula_error(self, "=LET(TRUE, 2, 3)", "#VALUE!")
        assert_formula_error(self, "=LET(FALSE, 2, 3)", "#VALUE!")
        assert_formula_error(self, "=LET(x, 1, X, 2, x)", "#VALUE!")  # duplicate name
        assert_formula_error(self, "=LET(x, , 1)", "#VALUE!")  # missing value
        assert_formula_error(self, "=LET(x, 1, )", "#VALUE!")  # missing calculation

    def test_lambda_closures_currying_and_recursion(self):
        # Immediate invocation & zero-arg lambda
        self.assertEqual(eval_formula("=LAMBDA(42)()"), 42.0)
        self.assertEqual(eval_formula("=LAMBDA(x, y, x + y)(3, 4)"), 7.0)
        # Named via LET
        self.assertEqual(eval_formula("=LET(sq, LAMBDA(x, x * x), sq(7))"), 49.0)
        # Returned from LET and invoked immediately
        self.assertEqual(eval_formula("=LET(k, 10, LAMBDA(x, x + k))(5)"), 15.0)
        # Lexical closure immunity to dynamic shadowing
        self.assertEqual(
            eval_formula("=LET(k, 10, f, LAMBDA(x, x + k), LET(k, 999, f(5)))"),
            15.0,
        )
        # Multi-level currying
        self.assertEqual(
            eval_formula("=LAMBDA(a, LAMBDA(b, LAMBDA(c, a*100 + b*10 + c)))(1)(2)(3)"),
            123.0,
        )
        self.assertEqual(
            eval_formula("=LET(make_mul, LAMBDA(k, LAMBDA(x, x*k)), triple, make_mul(3), triple(7))"),
            21.0,
        )
        # Higher-order function passing
        self.assertEqual(
            eval_formula("=LET(apply, LAMBDA(f, v, f(v)), apply(LAMBDA(n, n*n), 6))"),
            36.0,
        )
        # Self-passing recursion: factorial, Fibonacci, Euclidean GCD
        self.assertEqual(
            eval_formula("=LET(fact, LAMBDA(self, n, IF(n<=1, 1, n*self(self, n-1))), fact(fact, 5))"),
            120.0,
        )
        self.assertEqual(
            eval_formula(
                "=LET(fib, LAMBDA(self, n, IF(n<=1, n, self(self, n-1) + self(self, n-2))), fib(fib, 8))"
            ),
            21.0,
        )
        self.assertEqual(
            eval_formula(
                "=LET(g, LAMBDA(self, a, b, IF(b=0, a, self(self, b, MOD(a, b)))), g(g, 48, 18))"
            ),
            6.0,
        )

    def test_lambda_errors(self):
        assert_formula_error(self, "=LAMBDA(x, x+1)", "#CALC!")  # uninvoked
        assert_formula_error(self, "=LAMBDA(x, X, x)(1, 2)", "#VALUE!")  # duplicate param
        assert_formula_error(self, "=LAMBDA(A1, A1)(1)", "#VALUE!")  # cell ref param
        assert_formula_error(self, "=LAMBDA(TRUE, 1)(1)", "#VALUE!")
        assert_formula_error(self, "=LAMBDA(x, x+1)(1, 2)", "#VALUE!")  # too many args
        assert_formula_error(
            self,
            "=LET(inf, LAMBDA(self, n, self(self, n+1)), inf(inf, 0))",
            "#NUM!",
        )

    def test_isomitted_semantics(self):
        # Trailing omitted arg
        self.assertEqual(eval_formula("=LAMBDA(x, y, IF(ISOMITTED(y), x*2, x+y))(5)"), 10.0)
        self.assertEqual(eval_formula("=LAMBDA(x, y, IF(ISOMITTED(y), x*2, x+y))(5, 3)"), 8.0)
        # Explicit empty slot (middle and trailing)
        self.assertEqual(eval_formula("=LAMBDA(x, y, IF(ISOMITTED(y), x*2, x+y))(5, )"), 10.0)
        self.assertEqual(eval_formula("=LAMBDA(a, b, c, IF(ISOMITTED(b), a+c, a+b+c))(1, , 3)"), 4.0)
        self.assertIs(eval_formula("=LAMBDA(x, ISOMITTED(x))()"), True)
        # Supplied values (including 0, "", FALSE, blank cell, and error) are NOT omitted!
        self.assertIs(eval_formula("=LAMBDA(x, ISOMITTED(x))(0)"), False)
        self.assertIs(eval_formula('=LAMBDA(x, ISOMITTED(x))("")'), False)
        self.assertIs(eval_formula("=LAMBDA(x, ISOMITTED(x))(FALSE)"), False)
        self.assertIs(eval_formula("=LAMBDA(x, ISOMITTED(x))(A1)", {}), False)
        self.assertIs(eval_formula("=LAMBDA(x, ISOMITTED(x))(1/0)"), False)
        # Outside LAMBDA
        self.assertIs(eval_formula("=ISOMITTED(5)"), False)
        self.assertIs(eval_formula("=ISOMITTED(A1:A3)"), False)
        assert_formula_error(self, "=ISOMITTED(unknown_ident)", "#NAME?")
        assert_formula_error(self, "=ISOMITTED(A1)", "#CYCLE!", {"A1": "=A1"})


class HigherOrderArrayTests(unittest.TestCase):
    def test_map_single_multi_broadcast_eta_and_errors(self):
        assert_array_equal(self, eval_array("=MAP({1,2;3,4}, LAMBDA(x, x*x))"), [[1, 4], [9, 16]])
        # Multi-array MAP
        assert_array_equal(
            self,
            eval_array("=MAP({1,2,3}, {10,20,30}, LAMBDA(a, b, a+b))"),
            [[11, 22, 33]],
        )
        # Broadcasting 1x2 with 3x1
        assert_array_equal(
            self,
            eval_array("=MAP({1,2}, {10;20;30}, LAMBDA(a, b, a+b))"),
            [[11, 12], [21, 22], [31, 32]],
        )
        # Non-unit mismatch fills #N/A, which LAMBDA can catch or propagate
        assert_array_equal(
            self,
            eval_array("=MAP({1,2,3}, {10,20}, LAMBDA(a, b, a+b))"),
            [[11, 22, "#N/A"]],
        )
        assert_array_equal(
            self,
            eval_array("=MAP({1,2,3}, {10,20}, LAMBDA(a, b, IFERROR(a+b, -1)))"),
            [[11, 22, -1]],
        )
        # Eta-reduced function in MAP
        assert_array_equal(self, eval_array("=MAP({-1,-2;3,-4}, ABS)"), [[1, 2], [3, 4]])
        assert_array_equal(self, eval_array("=MAP({1,2}, {10,20}, SUM)"), [[11, 22]])
        # Closure capturing LET variable
        assert_array_equal(
            self,
            eval_array("=LET(k, 100, MAP({1,2,3}, LAMBDA(x, x+k)))"),
            [[101, 102, 103]],
        )
        # Per-cell errors vs nested array #CALC!
        assert_array_equal(
            self,
            eval_array("=MAP({2,0,4}, LAMBDA(x, 10/x))"),
            [[5, "#DIV/0!", 2.5]],
        )
        assert_formula_error(self, "=MAP({1,2}, LAMBDA(x, {1,2}))", "#CALC!")
        assert_formula_error(self, "=MAP({1,2}, LAMBDA(x, y, x+y))", "#VALUE!")

    def test_reduce_explicit_omitted_and_order(self):
        self.assertEqual(eval_formula("=REDUCE(0, {1,2,3,4}, LAMBDA(a, v, a+v))"), 10.0)
        self.assertEqual(eval_formula("=REDUCE(1, {2,3,4}, LAMBDA(a, v, a*v))"), 24.0)
        # Omitted initial_value (None -> 0 in arithmetic, "" in text concat)
        self.assertEqual(eval_formula("=REDUCE(, {1,2,3,4}, LAMBDA(a, v, a+v))"), 10.0)
        self.assertEqual(eval_formula('=REDUCE(, {"a","b","c"}, LAMBDA(a, v, a&v))'), "abc")
        # Row-major traversal on 2D array
        self.assertEqual(eval_formula('=REDUCE("", {"a","b";"c","d"}, LAMBDA(a, v, a&v))'), "abcd")
        # Range with blanks & conditional accumulation
        cells = {"A1": 2, "A2": 5, "A3": 1, "A4": 8}
        self.assertEqual(
            eval_formula("=REDUCE(0, A1:A4, LAMBDA(a, v, IF(v>3, a+v, a)))", cells),
            13.0,
        )
        # Eta-reduced 2-arg function
        self.assertEqual(eval_formula("=REDUCE(0, {3,9,2,7}, MAX)"), 9.0)
        # Error propagation vs recovery in accumulator
        assert_formula_error(self, "=REDUCE(0, {1,0,2}, LAMBDA(a, v, a + 10/v))", "#DIV/0!")
        self.assertEqual(
            eval_formula("=REDUCE(0, {1,0,2}, LAMBDA(a, v, IFERROR(a, 0) + IFERROR(10/v, 0)))"),
            15.0,
        )
        assert_formula_error(self, "=REDUCE(0, {1,2}, LAMBDA(x, x))", "#VALUE!")

    def test_scan_running_totals_and_errors(self):
        assert_array_equal(
            self,
            eval_array("=SCAN(0, {1,2,3,4}, LAMBDA(a, v, a+v))"),
            [[1, 3, 6, 10]],
        )
        # 2D row-major running total
        assert_array_equal(
            self,
            eval_array("=SCAN(0, {1,2;3,4}, LAMBDA(a, v, a+v))"),
            [[1, 3], [6, 10]],
        )
        # Omitted initial value with string concat
        assert_array_equal(
            self,
            eval_array('=SCAN(, {"a","b","c"}, LAMBDA(a, v, a&v))'),
            [["a", "ab", "abc"]],
        )
        # Running max with eta MAX
        assert_array_equal(self, eval_array("=SCAN(0, {3,1,5,2,6}, MAX)"), [[3, 3, 5, 5, 6]])
        # Nested array return -> #CALC!
        assert_formula_error(self, "=SCAN(0, {1,2}, LAMBDA(a, v, {1,2}))", "#CALC!")

    def test_byrow_and_bycol_with_lambdas_and_eta(self):
        cells = {
            "A1": 1, "B1": 2, "C1": 3,
            "A2": 4, "B2": 5, "C2": 6,
            "A3": 7, "B3": 8, "C3": 9,
        }
        assert_array_equal(self, eval_array("=BYROW(A1:C3, SUM)", cells), [[6], [15], [24]])
        assert_array_equal(self, eval_array("=BYCOL(A1:C3, SUM)", cells), [[12, 15, 18]])
        assert_array_equal(self, eval_array("=BYROW(A1:C3, AVERAGE)", cells), [[2], [5], [8]])
        assert_array_equal(self, eval_array("=BYCOL(A1:C3, AVERAGE)", cells), [[4, 5, 6]])
        assert_array_equal(self, eval_array("=BYROW(A1:C3, MAX)", cells), [[3], [6], [9]])
        assert_array_equal(self, eval_array("=BYCOL(A1:C3, MIN)", cells), [[1, 2, 3]])
        assert_array_equal(self, eval_array("=BYROW(A1:C3, MEDIAN)", cells), [[2], [5], [8]])
        assert_array_equal(self, eval_array('=BYROW({1,"x",3;4,5,6}, COUNT)'), [[2], [3]])
        assert_array_equal(self, eval_array('=BYROW({1,"x",3;4,5,6}, COUNTA)'), [[3], [3]])
        assert_array_equal(self, eval_array('=BYROW({"a","b";"c","d"}, CONCAT)'), [["ab"], ["cd"]])
        assert_array_equal(self, eval_array('=BYCOL({"a","b";"c","d"}, CONCAT)'), [["ac", "bd"]])
        assert_array_equal(self, eval_array("=BYROW({1,2;3,4}, ARRAYTOTEXT)"), [["1, 2"], ["3, 4"]])
        # Custom LAMBDA on row/col slices
        assert_array_equal(
            self,
            eval_array("=BYROW(A1:C3, LAMBDA(r, MAX(r) - MIN(r)))", cells),
            [[2], [2], [2]],
        )
        assert_array_equal(
            self,
            eval_array("=BYCOL(A1:C3, LAMBDA(c, SUM(c) * 10))", cells),
            [[120, 150, 180]],
        )
        # Returning multi-cell array from BYROW/BYCOL raises #CALC!
        assert_formula_error(self, "=BYROW({1,2;3,4}, LAMBDA(r, r*2))", "#CALC!")
        assert_formula_error(self, "=BYCOL({1,2;3,4}, LAMBDA(c, c+1))", "#CALC!")
        assert_formula_error(self, "=BYROW({1,2}, LAMBDA(a, b, a+b))", "#VALUE!")

    def test_makearray_grid_and_bounds(self):
        assert_array_equal(
            self,
            eval_array("=MAKEARRAY(3, 4, LAMBDA(r, c, r*c))"),
            [[1, 2, 3, 4], [2, 4, 6, 8], [3, 6, 9, 12]],
        )
        # Identity matrix
        assert_array_equal(
            self,
            eval_array("=MAKEARRAY(3, 3, LAMBDA(r, c, IF(r=c, 1, 0)))"),
            [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        )
        # Fractional dimensions truncate toward zero
        assert_array_equal(
            self,
            eval_array('=MAKEARRAY(2.9, 2.2, LAMBDA(r, c, "R"&r&"C"&c))'),
            [["R1C1", "R1C2"], ["R2C1", "R2C2"]],
        )
        # Bounds & errors
        assert_formula_error(self, "=MAKEARRAY(0, 3, LAMBDA(r, c, r))", "#VALUE!")
        assert_formula_error(self, "=MAKEARRAY(3, -1, LAMBDA(r, c, r))", "#VALUE!")
        assert_formula_error(self, "=MAKEARRAY(300, 300, LAMBDA(r, c, r))", "#LIMIT!")
        assert_formula_error(self, "=MAKEARRAY(2, 2, LAMBDA(r, c, {1,2}))", "#CALC!")


class GroupByTests(unittest.TestCase):
    def _sales_table(self):
        # Row 1: Headers (Region, Product, Sales, Units)
        # Rows 2..7: Data
        return {
            "A1": "Region", "B1": "Product", "C1": "Sales", "D1": "Units",
            "A2": "East",   "B2": "Apple",   "C2": 100,     "D2": 10,
            "A3": "East",   "B3": "Banana",  "C3": 50,      "D3": 5,
            "A4": "West",   "B4": "Apple",   "C4": 200,     "D4": 20,
            "A5": "East",   "B5": "apple",   "C5": 150,     "D5": 15,  # case-insensitive match!
            "A6": "West",   "B6": "Cherry",  "C6": 300,     "D6": 30,
            "A7": "North",  "B7": "Apple",   "C7": 200,     "D7": 10,
        }

    def test_groupby_basic_headers_and_auto_detect(self):
        cells = self._sales_table()
        # Auto-detect headers (row 1 text, row 2 numeric): strips header, doesn't show for 1 value col, grand total at bottom
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A7, C1:C7, SUM)", cells),
            [["East", 300], ["North", 200], ["West", 500], ["Total", 1000]],
        )
        # Explicit field_headers=3 (Yes and show)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A7, C1:C7, SUM, 3)", cells),
            [["Region", "Sales"], ["East", 300], ["North", 200], ["West", 500], ["Total", 1000]],
        )
        # Explicit field_headers=0 on data-only rows, total_depth=0
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A2:A7, C2:C7, SUM, 0, 0)", cells),
            [["East", 300], ["North", 200], ["West", 500]],
        )
        # Explicit field_headers=2 (No input headers, generate output headers)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A2:A7, C2:C7, SUM, 2, 0)", cells),
            [["Row Field 1", "Value 1"], ["East", 300], ["North", 200], ["West", 500]],
        )
        # Multiple value columns with auto-detect shows headers
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A7, C1:D7, SUM)", cells),
            [
                ["Region", "Sales", "Units"],
                ["East", 300, 30],
                ["North", 200, 10],
                ["West", 500, 50],
                ["Total", 1000, 90],
            ],
        )

    def test_groupby_all_eta_aggregators_and_custom_lambda(self):
        cells = {
            "A1": "G1", "B1": 10,
            "A2": "G1", "B2": 20,
            "A3": "G1", "B3": 30,
            "A4": "G2", "B4": 40,
            "A5": "G2", "B5": 60,
        }
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, SUM, 0, 0)", cells), [["G1", 60], ["G2", 100]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, AVERAGE, 0, 0)", cells), [["G1", 20], ["G2", 50]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, COUNT, 0, 0)", cells), [["G1", 3], ["G2", 2]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, COUNTA, 0, 0)", cells), [["G1", 3], ["G2", 2]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, MAX, 0, 0)", cells), [["G1", 30], ["G2", 60]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, MIN, 0, 0)", cells), [["G1", 10], ["G2", 40]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, PRODUCT, 0, 0)", cells), [["G1", 6000], ["G2", 2400]])
        assert_array_equal(self, eval_array("=GROUPBY(A1:A5, B1:B5, MEDIAN, 0, 0)", cells), [["G1", 20], ["G2", 50]])
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, STDEV.S, 0, 0)", cells),
            [["G1", 10.0], ["G2", 200.0**0.5]],
        )
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, STDEV.P, 0, 0)", cells),
            [["G1", (200.0 / 3.0) ** 0.5], ["G2", 10.0]],
        )
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, VAR.S, 0, 0)", cells),
            [["G1", 100.0], ["G2", 200.0]],
        )
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, VAR.P, 0, 0)", cells),
            [["G1", 200.0 / 3.0], ["G2", 100.0]],
        )
        # PERCENTOF with grand total = 1.0
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, PERCENTOF, 0, 1)", cells),
            [["G1", 0.375], ["G2", 0.625], ["Total", 1.0]],
        )
        # Text aggregators CONCAT & ARRAYTOTEXT
        tcells = {"A1": "X", "B1": "a", "A2": "X", "B2": "b", "A3": "Y", "B3": "c"}
        assert_array_equal(self, eval_array("=GROUPBY(A1:A3, B1:B3, CONCAT, 0, 0)", tcells), [["X", "ab"], ["Y", "c"]])
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A3, B1:B3, ARRAYTOTEXT, 0, 0)", tcells),
            [["X", "a, b"], ["Y", "c"]],
        )
        # Custom LAMBDA (1-arg and 2-arg)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, LAMBDA(x, MAX(x) - MIN(x)), 0, 0)", cells),
            [["G1", 20], ["G2", 20]],
        )
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A5, B1:B5, LAMBDA(sub, all, SUM(sub)/SUM(all)), 0, 0)", cells),
            [["G1", 0.375], ["G2", 0.625]],
        )

    def test_groupby_totals_subtotals_sorting_filtering_and_relationship(self):
        cells = self._sales_table()
        # Grand total at top (-1)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A7, C1:C7, SUM, 1, -1)", cells),
            [["Total", 1000], ["East", 300], ["North", 200], ["West", 500]],
        )
        # Multi-column row_fields with subtotals at bottom (total_depth=2)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:B7, C1:C7, SUM, 1, 2)", cells),
            [
                ["East", "Apple", 250],
                ["East", "Banana", 50],
                ["East", "", 300],
                ["North", "Apple", 200],
                ["North", "", 200],
                ["West", "Apple", 200],
                ["West", "Cherry", 300],
                ["West", "", 500],
                ["Total", "", 1000],
            ],
        )
        # Multi-column row_fields with subtotals at top (total_depth=-2)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:B7, C1:C7, SUM, 1, -2)", cells),
            [
                ["Total", "", 1000],
                ["East", "", 300],
                ["East", "Apple", 250],
                ["East", "Banana", 50],
                ["North", "", 200],
                ["North", "Apple", 200],
                ["West", "", 500],
                ["West", "Apple", 200],
                ["West", "Cherry", 300],
            ],
        )
        # Sort descending by value column (-3) in hierarchy mode (West 500 -> East 300 -> North 200)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:B7, C1:C7, SUM, 1, 2, -3)", cells),
            [
                ["West", "Cherry", 300],
                ["West", "Apple", 200],
                ["West", "", 500],
                ["East", "Apple", 250],
                ["East", "Banana", 50],
                ["East", "", 300],
                ["North", "Apple", 200],
                ["North", "", 200],
                ["Total", "", 1000],
            ],
        )
        # Flat table sort (field_relationship=1) by value descending (-3)
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:B7, C1:C7, SUM, 1, 0, -3, , 1)", cells),
            [
                ["West", "Cherry", 300],
                ["East", "Apple", 250],
                ["North", "Apple", 200],
                ["West", "Apple", 200],
                ["East", "Banana", 50],
            ],
        )
        # Filter array excluding North and low sales (using explicit boolean column E1:E7)
        cells_f = dict(cells)
        cells_f.update({"E1": "Keep", "E2": True, "E3": False, "E4": True, "E5": True, "E6": False, "E7": False})
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A7, C1:C7, SUM, 1, 1, , E1:E7)", cells_f),
            [["East", 250], ["West", 200], ["Total", 450]],
        )
        # Error checks
        assert_formula_error(self, "=GROUPBY(A1:A7, C1:C7, SUM, 1, 2)", "#VALUE!", cells)  # subtotals on 1 col
        assert_formula_error(self, "=GROUPBY(A1:A5, C1:C7, SUM)", "#VALUE!", cells)  # row count mismatch
        assert_formula_error(self, "=GROUPBY(A1:A7, C1:C7, SUM, 9)", "#VALUE!", cells)  # bad field_headers
        assert_formula_error(self, "=GROUPBY(A1:A7, C1:C7, SUM, 1, 5)", "#VALUE!", cells)  # bad total_depth
        assert_formula_error(self, "=GROUPBY(A1:A7, C1:C7, SUM, 1, 1, 5)", "#VALUE!", cells)  # bad sort col
        # Filter excluding all rows -> #CALC!
        cells_none = dict(cells)
        cells_none.update({"E1": "Keep", "E2": False, "E3": False, "E4": False, "E5": False, "E6": False, "E7": False})
        assert_formula_error(self, "=GROUPBY(A1:A7, C1:C7, SUM, 1, 1, , E1:E7)", "#CALC!", cells_none)


class PivotByTests(unittest.TestCase):
    def _pivot_table(self):
        return {
            "A1": "Region", "B1": "Quarter", "C1": "Sales", "D1": "Units",
            "A2": "East",   "B2": "Q1",      "C2": 10,      "D2": 1,
            "A3": "East",   "B3": "Q2",      "C3": 30,      "D3": 3,
            "A4": "West",   "B4": "Q1",      "C4": 40,      "D4": 4,
            "A5": "West",   "B5": "Q2",      "C5": 20,      "D5": 2,
        }

    def test_pivotby_basic_headers_totals_and_empty_intersections(self):
        cells = self._pivot_table()
        # Default: auto-detect headers (1 value col -> strip, don't show field headers), grand totals bottom/right
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM)", cells),
            [
                ["", "Q1", "Q2", "Total"],
                ["East", 10, 30, 40],
                ["West", 40, 20, 60],
                ["Total", 50, 50, 100],
            ],
        )
        # Explicit field_headers=3 (show headers)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 3)", cells),
            [
                ["Quarter", "Q1", "Q2", "Total"],
                ["Region", "Sales", "Sales", "Sales"],
                ["East", 10, 30, 40],
                ["West", 40, 20, 60],
                ["Total", 50, 50, 100],
            ],
        )
        # Totals at top (-1) and left (-1)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, -1, , -1)", cells),
            [
                ["", "Total", "Q1", "Q2"],
                ["Total", 100, 50, 50],
                ["East", 40, 10, 30],
                ["West", 60, 40, 20],
            ],
        )
        # No totals (0, 0)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, 0, , 0)", cells),
            [
                ["", "Q1", "Q2"],
                ["East", 10, 30],
                ["West", 40, 20],
            ],
        )
        # Sparse crosstab with empty intersection -> ""
        sparse = {
            "A1": "East", "B1": "Q1", "C1": 10,
            "A2": "West", "B2": "Q2", "C2": 25,
        }
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A2, B1:B2, C1:C2, SUM, 0, 1, , 1)", sparse),
            [
                ["", "Q1", "Q2", "Total"],
                ["East", 10, "", 10],
                ["West", "", 25, 25],
                ["Total", 10, 25, 35],
            ],
        )

    def test_pivotby_omitted_row_or_col_fields_and_sorting_filtering(self):
        cells = self._pivot_table()
        # Omitted row_fields -> single value row across columns
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(, B1:B5, C1:C5, SUM, 1)", cells),
            [
                ["Q1", "Q2", "Total"],
                [50, 50, 100],
            ],
        )
        # Omitted col_fields -> behaves like GROUPBY
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, , C1:C5, SUM, 1)", cells),
            [
                ["East", 40],
                ["West", 60],
                ["Total", 100],
            ],
        )
        # Both omitted -> single aggregated cell
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(, , C1:C5, SUM, 1)", cells),
            [[100]],
        )
        # Sorting: row_sort_order=-4 (desc by Total col), col_sort_order=-1 (desc by Quarter)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, 1, -4, 1, -1)", cells),
            [
                ["", "Q2", "Q1", "Total"],
                ["West", 20, 40, 60],
                ["East", 30, 10, 40],
                ["Total", 50, 50, 100],
            ],
        )
        # Filter array keeping only Q1 rows
        cells_f = dict(cells)
        cells_f.update({"E1": "Keep", "E2": True, "E3": False, "E4": True, "E5": False})
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, 1, , 1, , E1:E5)", cells_f),
            [
                ["", "Q1", "Total"],
                ["East", 10, 10],
                ["West", 40, 40],
                ["Total", 50, 50],
            ],
        )

    def test_pivotby_percentof_relative_to_and_multi_level_subtotals(self):
        cells = self._pivot_table()
        # relative_to = 0 (column totals)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, PERCENTOF, 1, 1, , 1, , , 0)", cells),
            [
                ["", "Q1", "Q2", "Total"],
                ["East", 0.2, 0.6, 0.4],
                ["West", 0.8, 0.4, 0.6],
                ["Total", 1.0, 1.0, 1.0],
            ],
        )
        # relative_to = 1 (row totals)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, PERCENTOF, 1, 1, , 1, , , 1)", cells),
            [
                ["", "Q1", "Q2", "Total"],
                ["East", 0.25, 0.75, 1.0],
                ["West", 40 / 60, 20 / 60, 1.0],
                ["Total", 0.5, 0.5, 1.0],
            ],
        )
        # relative_to = 2 (grand total)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, PERCENTOF, 1, 1, , 1, , , 2)", cells),
            [
                ["", "Q1", "Q2", "Total"],
                ["East", 0.1, 0.3, 0.4],
                ["West", 0.4, 0.2, 0.6],
                ["Total", 0.5, 0.5, 1.0],
            ],
        )
        # Multi-level row_fields + col_fields with subtotals (2, 2)
        multi = {
            "A1": "East", "B1": "A", "C1": 2024, "D1": "Q1", "E1": 10,
            "A2": "East", "B2": "B", "C2": 2024, "D2": "Q2", "E2": 20,
            "A3": "West", "B3": "A", "C3": 2025, "D3": "Q1", "E3": 30,
        }
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:B3, C1:D3, E1:E3, SUM, 0, 2, , 2)", multi),
            [
                ["", "", 2024, 2024, 2024, 2025, 2025, "Total"],
                ["", "", "Q1", "Q2", "", "Q1", "", ""],
                ["East", "A", 10, "", 10, "", "", 10],
                ["East", "B", "", 20, 20, "", "", 20],
                ["East", "", 10, 20, 30, "", "", 30],
                ["West", "A", "", "", "", 30, 30, 30],
                ["West", "", "", "", "", 30, 30, 30],
                ["Total", "", 10, 20, 30, 30, 30, 60],
            ],
        )
        # Custom LAMBDA in PIVOTBY
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, LAMBDA(x, SUM(x)*2), 1, 0, , 0)", cells),
            [
                ["", "Q1", "Q2"],
                ["East", 20, 60],
                ["West", 80, 40],
            ],
        )


class WorkbookSpillTests(unittest.TestCase):
    def test_groupby_pivotby_and_makearray_spill_in_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "lambda_pivot.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        # Input table in A1:C5
                        {"row": 1, "col": 1, "source": "Region"},
                        {"row": 1, "col": 2, "source": "Quarter"},
                        {"row": 1, "col": 3, "source": "Sales"},
                        {"row": 2, "col": 1, "source": "East"},
                        {"row": 2, "col": 2, "source": "Q1"},
                        {"row": 2, "col": 3, "source": "10"},
                        {"row": 3, "col": 1, "source": "East"},
                        {"row": 3, "col": 2, "source": "Q2"},
                        {"row": 3, "col": 3, "source": "30"},
                        {"row": 4, "col": 1, "source": "West"},
                        {"row": 4, "col": 2, "source": "Q1"},
                        {"row": 4, "col": 3, "source": "40"},
                        {"row": 5, "col": 1, "source": "West"},
                        {"row": 5, "col": 2, "source": "Q2"},
                        {"row": 5, "col": 3, "source": "20"},
                        # GROUPBY anchored at E1 -> spills E1:F3
                        {"row": 1, "col": 5, "source": "=GROUPBY(A1:A5,C1:C5,SUM)"},
                        # Downstream spill reference consuming E1#
                        {"row": 1, "col": 8, "source": "=SUM(E1#)"},
                        # PIVOTBY anchored at E5 -> spills E5:H8
                        {"row": 5, "col": 5, "source": "=PIVOTBY(A1:A5,B1:B5,C1:C5,SUM)"},
                        # MAKEARRAY anchored at A8 -> spills A8:C9
                        {"row": 8, "col": 1, "source": "=MAKEARRAY(2,3,LAMBDA(r,c,r*10+c))"},
                    ],
                })
                resp = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 10, "c2": 10})
                by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}

                # Verify GROUPBY spill E1:F3
                self.assertEqual(by_coord[(1, 5)]["value"], "East")
                self.assertEqual(by_coord[(1, 6)]["value"], 40.0)
                self.assertEqual(by_coord[(1, 6)]["kind"], "spilled")
                self.assertEqual(by_coord[(1, 6)]["spill_origin"], "E1")
                self.assertEqual(by_coord[(2, 5)]["value"], "West")
                self.assertEqual(by_coord[(2, 6)]["value"], 60.0)
                self.assertEqual(by_coord[(3, 5)]["value"], "Total")
                self.assertEqual(by_coord[(3, 6)]["value"], 100.0)
                # SUM(E1#) sums 40 + 60 + 100 = 200
                self.assertEqual(by_coord[(1, 8)]["value"], 200.0)

                # Verify PIVOTBY spill E5:H8
                self.assertEqual(by_coord[(5, 5)]["value"], "")
                self.assertEqual(by_coord[(5, 6)]["value"], "Q1")
                self.assertEqual(by_coord[(5, 7)]["value"], "Q2")
                self.assertEqual(by_coord[(5, 8)]["value"], "Total")
                self.assertEqual(by_coord[(6, 5)]["value"], "East")
                self.assertEqual(by_coord[(6, 6)]["value"], 10.0)
                self.assertEqual(by_coord[(6, 7)]["value"], 30.0)
                self.assertEqual(by_coord[(6, 8)]["value"], 40.0)
                self.assertEqual(by_coord[(7, 5)]["value"], "West")
                self.assertEqual(by_coord[(7, 6)]["value"], 40.0)
                self.assertEqual(by_coord[(7, 7)]["value"], 20.0)
                self.assertEqual(by_coord[(7, 8)]["value"], 60.0)
                self.assertEqual(by_coord[(8, 5)]["value"], "Total")
                self.assertEqual(by_coord[(8, 8)]["value"], 100.0)
                self.assertEqual(by_coord[(8, 8)]["spill_origin"], "E5")

                # Verify MAKEARRAY spill A8:C9
                self.assertEqual(by_coord[(8, 1)]["value"], 11.0)
                self.assertEqual(by_coord[(8, 2)]["value"], 12.0)
                self.assertEqual(by_coord[(8, 3)]["value"], 13.0)
                self.assertEqual(by_coord[(9, 1)]["value"], 21.0)
                self.assertEqual(by_coord[(9, 2)]["value"], 22.0)
                self.assertEqual(by_coord[(9, 3)]["value"], 23.0)
                self.assertEqual(by_coord[(9, 3)]["spill_origin"], "A8")

    def test_groupby_spill_obstruction_and_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "obstruct_gb.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "A"},
                        {"row": 2, "col": 1, "source": "B"},
                        {"row": 1, "col": 2, "source": "10"},
                        {"row": 2, "col": 2, "source": "20"},
                        {"row": 1, "col": 4, "source": "=GROUPBY(A1:A2,B1:B2,SUM,0,0)"},
                        {"row": 2, "col": 5, "source": "blocker"},
                    ],
                })
                first = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 3, "c2": 6})["cells"]}
                self.assertEqual(first[(1, 4)]["calculation"], "error")
                self.assertEqual(first[(1, 4)]["display"], "#SPILL!")

                # Clear blocker -> GROUPBY spills cleanly
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 2, "col": 5, "source": ""}],
                })
                second = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 3, "c2": 6})["cells"]}
                self.assertEqual(second[(1, 4)]["calculation"], "current")
                self.assertEqual(second[(1, 4)]["value"], "A")
                self.assertEqual(second[(1, 5)]["value"], 10.0)
                self.assertEqual(second[(2, 4)]["value"], "B")
                self.assertEqual(second[(2, 5)]["value"], 20.0)
                self.assertEqual(second[(2, 5)]["spill_origin"], "D1")


class EdgeCaseCompositionTests(unittest.TestCase):
    def test_let_scope_cleanup_on_error_and_range_return(self):
        from datahorizon.formulas.evaluator import Calculator
        from datahorizon.formulas.parser import Parser

        calc = Calculator(lambda s, r, c: None, lambda n: n)
        with self.assertRaises(FormulaError) as ctx:
            calc.evaluate(Parser("LET(x, 1, y, 2, 1/0)").parse(), "Sheet1")
        self.assertEqual(ctx.exception.code, "#DIV/0!")
        self.assertEqual(calc.env_stack, [])

        # LET returning range consumed by SUM and passing range into LAMBDA closure
        cells = {"A1": 5, "A2": 10, "A3": 15}
        self.assertEqual(eval_formula("=SUM(LET(r, A1:A3, r))", cells), 30)
        self.assertEqual(eval_formula("=LET(r, A1:A3, f, LAMBDA(x, SUM(r)+x), f(7))", cells), 37)

    def test_reduce_array_accumulator_and_error_init(self):
        assert_array_equal(
            self,
            eval_array("=REDUCE({1,2}, {10,20}, LAMBDA(acc, v, acc + v))"),
            [[31, 32]],
        )
        self.assertEqual(
            eval_formula("=REDUCE(1/0, {1,2}, LAMBDA(a, v, IFERROR(a, 0) + v))"),
            3.0,
        )

    def test_groupby_blank_keys_mixed_types_per_group_error_and_map_filter(self):
        # Blank keys group together and sort last; numbers sort before text
        cells = {
            "A1": "East", "B1": 10,
            "A2": None,   "B2": 5,
            "A3": 100,    "B3": 20,
            "A4": None,   "B4": 7,
        }
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A4, B1:B4, SUM, 0, 0)", cells),
            [[100, 20], ["East", 10], ["", 12]],
        )
        # Per-group error (AVERAGE on text-only group -> #DIV/0! in that group only)
        err_cells = {
            "A1": "Good", "B1": 10,
            "A2": "Good", "B2": 20,
            "A3": "Bad",  "B3": "n/a",
        }
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A3, B1:B3, AVERAGE, 0, 0)", err_cells),
            [["Bad", "#DIV/0!"], ["Good", 15]],
        )
        # Composing MAP + LAMBDA as GROUPBY filter_array
        sales = {
            "A1": "East", "B1": 100,
            "A2": "East", "B2": 250,
            "A3": "West", "B3": 50,
            "A4": "West", "B4": 300,
        }
        assert_array_equal(
            self,
            eval_array("=GROUPBY(A1:A4, B1:B4, SUM, 0, 1, , MAP(B1:B4, LAMBDA(x, x>=100)))", sales),
            [["East", 350], ["West", 300], ["Total", 650]],
        )

    def test_pivotby_multi_values_top_left_subtotals_col_sort_and_errors(self):
        cells = {
            "A1": "Region", "B1": "Quarter", "C1": "Sales", "D1": "Units",
            "A2": "East",   "B2": "Q1",      "C2": 10,      "D2": 1,
            "A3": "East",   "B3": "Q2",      "C3": 30,      "D3": 3,
            "A4": "West",   "B4": "Q1",      "C4": 40,      "D4": 4,
            "A5": "West",   "B5": "Q2",      "C5": 50,      "D5": 5,
        }
        # Multiple value columns with auto-detected shown headers
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:D5, SUM)", cells),
            [
                ["Quarter", "Q1", "Q1", "Q2", "Q2", "Total", "Total"],
                ["Region", "Sales", "Units", "Sales", "Units", "Sales", "Units"],
                ["East", 10, 1, 30, 3, 40, 4],
                ["West", 40, 4, 50, 5, 90, 9],
                ["Total", 50, 5, 80, 8, 130, 13],
            ],
        )
        # Sort columns descending by Total row (row 4: Q1=50, Q2=80 -> Q2 before Q1)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, 1, , 1, -4)", cells),
            [
                ["", "Q2", "Q1", "Total"],
                ["East", 30, 10, 40],
                ["West", 50, 40, 90],
                ["Total", 80, 50, 130],
            ],
        )
        # Generated headers (field_headers=2)
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A2:A5, B2:B5, C2:C5, SUM, 2, 0, , 0)", cells),
            [
                ["Column Field 1", "Q1", "Q2"],
                ["Row Field 1", "Value 1", "Value 1"],
                ["East", 10, 30],
                ["West", 40, 50],
            ],
        )
        # Multi-level top/left subtotals (-2, -2) + parent relative_to=3/4
        multi = {
            "A1": "East", "B1": "A", "C1": 2024, "D1": "Q1", "E1": 10,
            "A2": "East", "B2": "B", "C2": 2024, "D2": "Q2", "E2": 30,
            "A3": "West", "B3": "A", "C3": 2025, "D3": "Q1", "E3": 60,
        }
        assert_array_equal(
            self,
            eval_array("=PIVOTBY(A1:B3, C1:D3, E1:E3, SUM, 0, -2, , -2)", multi),
            [
                ["", "", "Total", 2024, 2024, 2024, 2025, 2025],
                ["", "", "", "", "Q1", "Q2", "", "Q1"],
                ["Total", "", 100, 40, 10, 30, 60, 60],
                ["East", "", 40, 40, 10, 30, "", ""],
                ["East", "A", 10, 10, 10, "", "", ""],
                ["East", "B", 30, 30, "", 30, "", ""],
                ["West", "", 60, "", "", "", 60, 60],
                ["West", "A", 60, "", "", "", 60, 60],
            ],
        )
        # Error checks
        assert_formula_error(self, "=PIVOTBY(A1:A3, B1:B5, C1:C5, SUM)", "#VALUE!", cells)
        assert_formula_error(self, "=PIVOTBY(A1:A5, B1:B3, C1:C5, SUM)", "#VALUE!", cells)
        assert_formula_error(self, "=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, 2)", "#VALUE!", cells)
        assert_formula_error(self, "=PIVOTBY(A1:A5, B1:B5, C1:C5, SUM, 1, 1, , 2)", "#VALUE!", cells)
        assert_formula_error(self, "=PIVOTBY(A1:A5, B1:B5, C1:C5, PERCENTOF, 1, 1, , 1, , , 9)", "#VALUE!", cells)

    def test_groupby_hstack_vstack_callables_and_pivotby_col_sort_with_headers(self):
        # Finding #9: GROUPBY / PIVOTBY with HSTACK / VSTACK of eta-functions and lambdas
        assert_array_equal(
            self,
            eval_array('=GROUPBY({"A";"B"}, {10;20}, HSTACK(SUM, AVERAGE), 0, 1, , , 1)'),
            [
                ["A", 10, 10.0],
                ["B", 20, 20.0],
                ["Total", 30, 15.0],
            ],
        )
        assert_array_equal(
            self,
            eval_array('=GROUPBY({"A";"B"}, {10;20}, VSTACK(SUM, AVERAGE), 0, 1)'),
            [
                ["A", 10, 10.0],
                ["B", 20, 20.0],
                ["Total", 30, 15.0],
            ],
        )
        assert_array_equal(
            self,
            eval_array('=GROUPBY({"A";"A";"B"}, {10;20;30}, HSTACK(SUM, LAMBDA(x, MAX(x)-MIN(x))), 0, 0)'),
            [
                ["A", 30, 10],
                ["B", 30, 0],
            ],
        )
        assert_array_equal(
            self,
            eval_array('=PIVOTBY({"A";"B"}, {"X";"Y"}, {10;20}, HSTACK(SUM, MAX), 0, 0, , 0)'),
            [
                ["", "X", "X", "Y", "Y"],
                ["A", 10, 10, "", ""],
                ["B", "", "", 20, 20],
            ],
        )

        # Finding #10: PIVOTBY col_sort_order accounts for value-label header row when show_headers=True
        # Output rows (1-based) when field_headers=3:
        #   Row 1: Col  | Q1  | Q2  | Total
        #   Row 2: Row  | Val | Val | Val
        #   Row 3: East | 10  | ""  | 10
        #   Row 4: West | ""  | 20  | 20
        #   Row 5: Total| 10  | 20  | 30
        p3 = eval_array('=PIVOTBY({"Row";"East";"West"}, {"Col";"Q1";"Q2"}, {"Val";10;20}, SUM, 3, 1, , 1, 3)')
        assert_array_equal(
            self,
            p3,
            [
                ["Col", "Q1", "Q2", "Total"],
                ["Row", "Val", "Val", "Val"],
                ["East", 10, "", 10],
                ["West", "", 20, 20],
                ["Total", 10, 20, 30],
            ],
        )
        # Sort by row 4 (West: Q2=20, Q1="" -> Q2 before Q1 because blanks sort last)
        p4 = eval_array('=PIVOTBY({"Row";"East";"West"}, {"Col";"Q1";"Q2"}, {"Val";10;20}, SUM, 3, 1, , 1, 4)')
        self.assertEqual(p4.rows[0], ("Col", "Q2", "Q1", "Total"))

        # Sort by row 5 (Total) succeeds instead of raising #VALUE!
        p5 = eval_array('=PIVOTBY({"Row";"East";"West"}, {"Col";"Q1";"Q2"}, {"Val";10;20}, SUM, 3, 1, , 1, 5)')
        self.assertEqual(p5.rows[0], ("Col", "Q1", "Q2", "Total"))
        pm5 = eval_array('=PIVOTBY({"Row";"East";"West"}, {"Col";"Q1";"Q2"}, {"Val";10;20}, SUM, 3, 1, , 1, -5)')
        self.assertEqual(pm5.rows[0], ("Col", "Q2", "Q1", "Total"))

        # Value-label header row index (2) is valid and does not wrap to Total row
        p2 = eval_array('=PIVOTBY({"Row";"East";"West"}, {"Col";"Q1";"Q2"}, {"Val";10;20}, SUM, 3, 1, , 1, -2)')
        self.assertEqual(p2.rows[0], ("Col", "Q1", "Q2", "Total"))

        # Out of bounds (6 > 5) still raises #VALUE!
        assert_formula_error(
            self,
            '=PIVOTBY({"Row";"East";"West"}, {"Col";"Q1";"Q2"}, {"Val";10;20}, SUM, 3, 1, , 1, 6)',
            "#VALUE!",
        )

        # Generated headers (field_headers=2, show_headers=True) also accounts for row 5 Total
        p_gen = eval_array('=PIVOTBY({"East";"West"}, {"Q1";"Q2"}, {10;20}, SUM, 2, 1, , 1, -5)')
        self.assertEqual(p_gen.rows[0], ("Column Field 1", "Q2", "Q1", "Total"))


if __name__ == "__main__":
    unittest.main()
