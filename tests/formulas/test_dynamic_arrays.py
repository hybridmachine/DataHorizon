# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive tests for Phase 6B-2 dynamic array functions and array-spill upgrades."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon.engine import Workbook
from datahorizon.formulas.arrays import ArrayValue
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.registry import (
    NATIVE_TO_ODS,
    ODS_TO_NATIVE,
    REGISTRY,
    get_function,
    is_volatile,
    load_module,
)
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_array_equal,
    assert_excel_close,
    assert_formula_error,
    eval_array,
    eval_formula,
    verify_module_catalog,
)


load_module("fn_dynamic_arrays")


_NEW_19_FUNCTIONS = {
    "CHOOSECOLS",
    "CHOOSEROWS",
    "DROP",
    "EXPAND",
    "FILTER",
    "HSTACK",
    "RANDARRAY",
    "SEQUENCE",
    "SORT",
    "SORTBY",
    "TAKE",
    "TEXTSPLIT",
    "TOCOL",
    "TOROW",
    "TRIMRANGE",
    "UNIQUE",
    "VSTACK",
    "WRAPCOLS",
    "WRAPROWS",
}

_UPGRADED_4_FUNCTIONS = {"XLOOKUP", "INDEX", "REGEXEXTRACT", "FILTERXML"}


class DynamicArrayCatalogAndMetadataTests(unittest.TestCase):
    def test_module_registers_all_19_plus_upgrades_and_metadata(self):
        mod = load_module("fn_dynamic_arrays")
        registered = {
            name for name, spec in REGISTRY.items() if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(registered, _NEW_19_FUNCTIONS | _UPGRADED_4_FUNCTIONS)

        # Volatility: only RANDARRAY is volatile.
        self.assertTrue(is_volatile("RANDARRAY"))
        for name in (_NEW_19_FUNCTIONS - {"RANDARRAY"}) | _UPGRADED_4_FUNCTIONS:
            self.assertFalse(is_volatile(name), name)

        # xlfn prefixes match Excel's _xlfn. / _xlfn._xlws. specification.
        for name in ("FILTER", "SORT"):
            self.assertEqual(get_function(name).xlfn, "_xlfn._xlws.", name)
        for name in (_NEW_19_FUNCTIONS - {"FILTER", "SORT"}) | {"XLOOKUP", "REGEXEXTRACT", "FILTERXML"}:
            self.assertEqual(get_function(name).xlfn, "_xlfn.", name)
        self.assertIsNone(get_function("INDEX").xlfn)

        # All 19 dynamic array functions disable element-wise scalar array lifting.
        for name in _NEW_19_FUNCTIONS:
            self.assertFalse(get_function(name).array_lifting, name)

        # ODS mappings preserved on upgraded functions.
        self.assertEqual(NATIVE_TO_ODS["XLOOKUP"], "COM.MICROSOFT.XLOOKUP")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.XLOOKUP"], "XLOOKUP")
        self.assertEqual(NATIVE_TO_ODS["FILTERXML"], "COM.MICROSOFT.FILTERXML")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.FILTERXML"], "FILTERXML")

    def test_module_catalog_examples_pass_exact_workbook(self):
        verify_module_catalog(self, "fn_dynamic_arrays")
        # Also verify strict assertEqual matching tests/test_function_catalog.py
        mod = load_module("fn_dynamic_arrays")
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
        with tempfile.TemporaryDirectory() as temp:
            for idx, spec in enumerate(sorted(specs, key=lambda s: s.name)):
                for ex_idx, ex in enumerate(spec.examples):
                    with closing(Workbook(Path(temp) / f"{idx}_{ex_idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"ex-{idx}-{ex_idx}",
                            "expected_state": book.state(),
                            "cells": [*ex.get("inputs", []), {"row": 1, "col": 1, "source": ex["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{spec.name}: {ex['formula']}")
                        self.assertEqual(cell["value"], ex["result"], f"{spec.name}: {ex['formula']}")


class ShapeSelectionAndStackTests(unittest.TestCase):
    def setUp(self):
        self.grid = {
            "A1": 1, "B1": 2, "C1": 3, "D1": 4,
            "A2": 5, "B2": 6, "C2": 7, "D2": 8,
            "A3": 9, "B3": 10, "C3": 11, "D3": 12,
        }

    def test_choosecols_and_chooserows(self):
        assert_array_equal(
            self,
            eval_array("=CHOOSECOLS(A1:D3, 1, -1, 2)", self.grid),
            [[1, 4, 2], [5, 8, 6], [9, 12, 10]],
        )
        assert_array_equal(
            self,
            eval_array("=CHOOSECOLS(A1:D3, {4, 1})", self.grid),
            [[4, 1], [8, 5], [12, 9]],
        )
        assert_array_equal(
            self,
            eval_array("=CHOOSECOLS(A1:D3, -4)", self.grid),
            [[1], [5], [9]],
        )
        assert_formula_error(self, "=CHOOSECOLS(A1:D3, 0)", "#VALUE!", self.grid)
        assert_formula_error(self, "=CHOOSECOLS(A1:D3, 5)", "#VALUE!", self.grid)
        assert_formula_error(self, "=CHOOSECOLS(A1:D3, -5)", "#VALUE!", self.grid)

        assert_array_equal(
            self,
            eval_array("=CHOOSEROWS(A1:D3, 3, 1, -2)", self.grid),
            [[9, 10, 11, 12], [1, 2, 3, 4], [5, 6, 7, 8]],
        )
        assert_array_equal(
            self,
            eval_array("=CHOOSEROWS(A1:D3, {-1, 1})", self.grid),
            [[9, 10, 11, 12], [1, 2, 3, 4]],
        )
        assert_formula_error(self, "=CHOOSEROWS(A1:D3, 0)", "#VALUE!", self.grid)
        assert_formula_error(self, "=CHOOSEROWS(A1:D3, 4)", "#VALUE!", self.grid)
        assert_formula_error(self, "=CHOOSEROWS(A1:D3, -4)", "#VALUE!", self.grid)

    def test_drop_and_take(self):
        assert_array_equal(self, eval_array("=DROP(A1:D3, 1)", self.grid), [[5, 6, 7, 8], [9, 10, 11, 12]])
        assert_array_equal(self, eval_array("=DROP(A1:D3, -1)", self.grid), [[1, 2, 3, 4], [5, 6, 7, 8]])
        assert_array_equal(self, eval_array("=DROP(A1:D3, 1, 2)", self.grid), [[7, 8], [11, 12]])
        assert_array_equal(self, eval_array("=DROP(A1:D3, -1, -2)", self.grid), [[1, 2], [5, 6]])
        assert_array_equal(self, eval_array("=DROP(A1:D3, , 2)", self.grid), [[3, 4], [7, 8], [11, 12]])
        assert_array_equal(self, eval_array("=DROP(A1:D3, 0, 0)", self.grid), [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]])
        assert_formula_error(self, "=DROP(A1:D3, 3)", "#CALC!", self.grid)
        assert_formula_error(self, "=DROP(A1:D3, -3)", "#CALC!", self.grid)
        assert_formula_error(self, "=DROP(A1:D3, 0, 4)", "#CALC!", self.grid)
        assert_formula_error(self, "=DROP(A1:D3, 0, -5)", "#CALC!", self.grid)

        assert_array_equal(self, eval_array("=TAKE(A1:D3, 2)", self.grid), [[1, 2, 3, 4], [5, 6, 7, 8]])
        assert_array_equal(self, eval_array("=TAKE(A1:D3, -1)", self.grid), [[9, 10, 11, 12]])
        assert_array_equal(self, eval_array("=TAKE(A1:D3, 2, -2)", self.grid), [[3, 4], [7, 8]])
        assert_array_equal(self, eval_array("=TAKE(A1:D3, , 2)", self.grid), [[1, 2], [5, 6], [9, 10]])
        # Over-large TAKE clamps cleanly to full array
        assert_array_equal(self, eval_array("=TAKE(A1:D3, 10, -10)", self.grid), [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]])
        # 1x1 TAKE unwraps cleanly in scalar eval_formula
        self.assertEqual(eval_formula("=TAKE(A1:D3, 1, 1)", self.grid), 1)
        assert_formula_error(self, "=TAKE(A1:D3, 0)", "#VALUE!", self.grid)
        assert_formula_error(self, "=TAKE(A1:D3, 2, 0)", "#VALUE!", self.grid)

    def test_expand_hstack_and_vstack(self):
        assert_array_equal(
            self,
            eval_array("=EXPAND({1,2;3,4}, 3, 3)", {}),
            [[1, 2, "#N/A"], [3, 4, "#N/A"], ["#N/A", "#N/A", "#N/A"]],
        )
        assert_array_equal(
            self,
            eval_array('=EXPAND({1,2}, 2, 4, "-")', {}),
            [[1, 2, "-", "-"], ["-", "-", "-", "-"]],
        )
        assert_array_equal(
            self,
            eval_array("=EXPAND({1;2}, , 2, 0)", {}),
            [[1, 0], [2, 0]],
        )
        assert_formula_error(self, "=EXPAND({1,2;3,4}, 1, 2)", "#VALUE!")
        assert_formula_error(self, "=EXPAND({1,2;3,4}, 2, 1)", "#VALUE!")
        assert_formula_error(self, "=EXPAND({1}, 300, 300)", "#LIMIT!")

        assert_array_equal(
            self,
            eval_array("=HSTACK({1,2;3,4}, {10;20;30})", {}),
            [[1, 2, 10], [3, 4, 20], ["#N/A", "#N/A", 30]],
        )
        assert_array_equal(
            self,
            eval_array("=HSTACK(1, 2, 3)", {}),
            [[1, 2, 3]],
        )
        assert_array_equal(
            self,
            eval_array("=VSTACK({1,2}, {3,4,5})", {}),
            [[1, 2, "#N/A"], [3, 4, 5]],
        )
        assert_array_equal(
            self,
            eval_array("=VSTACK(A1:B1, C3:D3)", self.grid),
            [[1, 2], [11, 12]],
        )


class ReshapeAndGenerationTests(unittest.TestCase):
    def test_tocol_and_torow_ignore_and_scan_order(self):
        cells = {
            "A1": 1, "B1": None, "C1": "=1/0",
            "A2": "", "B2": 2, "C2": 3,
        }
        assert_array_equal(
            self,
            eval_array("=TOCOL(A1:C2)", cells),
            [[1], [None], ["#DIV/0!"], [""], [2], [3]],
        )
        assert_array_equal(
            self,
            eval_array("=TOCOL(A1:C2, 0, TRUE)", cells),
            [[1], [""], [None], [2], ["#DIV/0!"], [3]],
        )
        # ignore=1 skips blanks (None) but keeps "" and errors
        assert_array_equal(
            self,
            eval_array("=TOCOL(A1:C2, 1)", cells),
            [[1], ["#DIV/0!"], [""], [2], [3]],
        )
        # ignore=2 skips errors but keeps blanks
        assert_array_equal(
            self,
            eval_array("=TOCOL(A1:C2, 2)", cells),
            [[1], [None], [""], [2], [3]],
        )
        # ignore=3 skips both blanks and errors
        assert_array_equal(
            self,
            eval_array("=TOCOL(A1:C2, 3)", cells),
            [[1], [""], [2], [3]],
        )
        assert_array_equal(
            self,
            eval_array("=TOROW(A1:C2, 3, TRUE)", cells),
            [[1, "", 2, 3]],
        )
        # Empty after ignoring -> #CALC!
        assert_formula_error(self, "=TOCOL(D1:E2, 1)", "#CALC!", cells)
        assert_formula_error(self, "=TOROW({#N/A,#DIV/0!}, 2)", "#CALC!")
        assert_formula_error(self, "=TOCOL(A1:C2, 4)", "#VALUE!", cells)
        # #CYCLE! is never ignored by ignore=2 or 3!
        assert_formula_error(self, "=TOCOL(A1:A1, 3)", "#CYCLE!", {"A1": "=A1"})

    def test_wrapcols_and_wraprows(self):
        assert_array_equal(
            self,
            eval_array("=WRAPROWS({1,2,3,4,5}, 2)", {}),
            [[1, 2], [3, 4], [5, "#N/A"]],
        )
        assert_array_equal(
            self,
            eval_array('=WRAPROWS({1;2;3;4;5}, 3, "-")', {}),
            [[1, 2, 3], [4, 5, "-"]],
        )
        assert_array_equal(
            self,
            eval_array("=WRAPCOLS({1,2,3,4,5}, 2)", {}),
            [[1, 3, 5], [2, 4, "#N/A"]],
        )
        assert_array_equal(
            self,
            eval_array("=WRAPCOLS({1;2;3;4;5}, 3, 0)", {}),
            [[1, 4], [2, 5], [3, 0]],
        )
        assert_formula_error(self, "=WRAPROWS({1,2;3,4}, 2)", "#VALUE!")
        assert_formula_error(self, "=WRAPCOLS({1,2;3,4}, 2)", "#VALUE!")
        assert_formula_error(self, "=WRAPROWS({1,2,3}, 0)", "#NUM!")
        assert_formula_error(self, "=WRAPCOLS({1,2,3}, -1)", "#NUM!")

    def test_sequence_and_randarray(self):
        assert_array_equal(self, eval_array("=SEQUENCE(3)"), [[1], [2], [3]])
        assert_array_equal(self, eval_array("=SEQUENCE(2, 3, 10, 5)"), [[10, 15, 20], [25, 30, 35]])
        assert_array_equal(self, eval_array("=SEQUENCE(1, 4, 5, -2)"), [[5, 3, 1, -1]])
        assert_array_equal(self, eval_array("=SEQUENCE(1, 3, 0.5, 0.25)"), [[0.5, 0.75, 1.0]])
        assert_formula_error(self, "=SEQUENCE(0)", "#CALC!")
        assert_formula_error(self, "=SEQUENCE(-2, 3)", "#CALC!")
        assert_formula_error(self, "=SEQUENCE(2, 0)", "#CALC!")
        assert_formula_error(self, "=SEQUENCE(300, 300)", "#LIMIT!")

        # Deterministic RANDARRAY with rng_seed
        r1 = eval_array("=RANDARRAY(2, 3, 1, 10, TRUE)", rng_seed=42)
        r2 = eval_array("=RANDARRAY(2, 3, 1, 10, TRUE)", rng_seed=42)
        self.assertEqual(r1, r2)
        self.assertEqual(r1.shape, (2, 3))
        for v in r1.iter_flat():
            self.assertIs(type(v), int)
            self.assertTrue(1 <= v <= 10)

        rf = eval_array("=RANDARRAY(3, 2, -5.5, 5.5, FALSE)", rng_seed=7)
        self.assertEqual(rf.shape, (3, 2))
        for v in rf.iter_flat():
            self.assertTrue(-5.5 <= v < 5.5)

        # Default 0-arg RANDARRAY() returns 1x1 in [0, 1)
        val0 = eval_formula("=RANDARRAY()", rng_seed=99)
        self.assertTrue(0.0 <= val0 < 1.0)
        # min == max works for both whole and float
        assert_array_equal(self, eval_array("=RANDARRAY(2, 2, 5, 5, TRUE)", rng_seed=1), [[5, 5], [5, 5]])
        assert_array_equal(self, eval_array("=RANDARRAY(1, 2, 2.5, 2.5)", rng_seed=1), [[2.5, 2.5]])
        # Error validation
        assert_formula_error(self, "=RANDARRAY(0, 2)", "#VALUE!")
        assert_formula_error(self, "=RANDARRAY(2, -1)", "#VALUE!")
        assert_formula_error(self, "=RANDARRAY(2, 2, 10, 5)", "#VALUE!")
        assert_formula_error(self, "=RANDARRAY(2, 2, 1.5, 5, TRUE)", "#VALUE!")
        assert_formula_error(self, "=RANDARRAY(2, 2, 1, 5.5, TRUE)", "#VALUE!")
        assert_formula_error(self, "=RANDARRAY(300, 300)", "#LIMIT!")


class FilterSortUniqueTests(unittest.TestCase):
    def test_computed_array_arguments_use_range_values_elementwise(self):
        cells = {"A1": 2, "A2": 3, "A3": 5, "B1": 10, "B2": 20, "B3": 30}
        assert_array_equal(self, eval_array("=FILTER(A1:B3,B1:B3>10)", cells), [[3, 20], [5, 30]])
        assert_array_equal(self, eval_array("=FILTER(A1:A3*B1:B3,(B1:B3>10)*(A1:A3<5))", cells), [[60]])
        assert_array_equal(self, eval_array("=SORT(-A1:A3)", cells), [[-5], [-3], [-2]])
        assert_array_equal(self, eval_array("=TRANSPOSE(B1:B3%)", cells), [[0.1, 0.2, 0.3]])
        assert_array_equal(self, eval_array("=TRANSPOSE(10/(A1:A3-3))", cells), [[-10, "#DIV/0!", 5]])
        self.assertEqual(eval_formula("=FILTER(A1:A3, B1:B3>99, 7)", cells), 7)
        assert_formula_error(self, "=FILTER(A1:A3, 10/(A1:A3-3)>0)", "#DIV/0!", cells)
        assert_formula_error(self, "=FILTER(A1:A3,B1:B65537>1)", "#LIMIT!", cells)

    def test_filter_rows_columns_fallback_and_errors(self):
        cells = {
            "A1": "Alice", "B1": 100, "C1": True,
            "A2": "Bob", "B2": 50, "C2": False,
            "A3": "Carol", "B3": 200, "C3": True,
        }
        assert_array_equal(
            self,
            eval_array("=FILTER(A1:B3, C1:C3)", cells),
            [["Alice", 100], ["Carol", 200]],
        )
        # Computed boolean mask (broadcasting!)
        assert_array_equal(
            self,
            eval_array("=FILTER(A1:B3, {100;50;200}>80)", cells),
            [["Alice", 100], ["Carol", 200]],
        )
        # Horizontal column filter (1 x W mask)
        assert_array_equal(
            self,
            eval_array("=FILTER(A1:C2, {TRUE,FALSE,TRUE})", cells),
            [["Alice", True], ["Bob", False]],
        )
        # Lazy if_empty: 1/0 is NOT evaluated when rows match
        assert_array_equal(
            self,
            eval_array("=FILTER(A1:A3, C1:C3, 1/0)", cells),
            [["Alice"], ["Carol"]],
        )
        # Empty match -> if_empty or #CALC!
        self.assertEqual(eval_formula('=FILTER(A1:A3, {FALSE;FALSE;FALSE}, "None")', cells), "None")
        assert_array_equal(
            self,
            eval_array('=FILTER(A1:A3, {FALSE;FALSE;FALSE}, {"x","y"})', cells),
            [["x", "y"]],
        )
        assert_formula_error(self, "=FILTER(A1:A3, {FALSE;FALSE;FALSE})", "#CALC!", cells)
        # Error & shape mismatch handling
        assert_formula_error(self, "=FILTER(A1:B3, {TRUE;FALSE})", "#VALUE!", cells)
        assert_formula_error(self, '=FILTER(A1:A3, {"yes";TRUE;FALSE})', "#VALUE!", cells)
        assert_formula_error(self, "=FILTER(A1:A3, {TRUE;#DIV/0!;FALSE})", "#DIV/0!", cells)

    def test_sort_excel_type_order_blanks_last_stability_and_by_col(self):
        # Numbers < text (case-insensitive) < booleans < errors < blanks (blanks ALWAYS last!)
        cells = {
            "A1": None,
            "A2": 10,
            "A3": "banana",
            "A4": True,
            "A5": 2,
            "A6": "Apple",
            "A7": False,
            "A8": "=1/0",
            "A9": None,
        }
        assert_array_equal(
            self,
            eval_array("=SORT(A1:A9, 1, 1)", cells),
            [[2], [10], ["Apple"], ["banana"], [False], [True], ["#DIV/0!"], [None], [None]],
        )
        # Descending: errors > booleans > text > numbers, and blanks STILL LAST!
        assert_array_equal(
            self,
            eval_array("=SORT(A1:A9, 1, -1)", cells),
            [["#DIV/0!"], [True], [False], ["banana"], ["Apple"], [10], [2], [None], [None]],
        )

        # Stability on case-insensitive ties + multi-key sort
        tbl = {
            "A1": "b", "B1": 2,
            "A2": "A", "B2": 1,
            "A3": "a", "B3": 3,
            "A4": "a", "B4": 2,
        }
        # Single key keeps original order of "A", "a"(3), "a"(2)
        assert_array_equal(
            self,
            eval_array("=SORT(A1:B4, 1, 1)", tbl),
            [["A", 1], ["a", 3], ["a", 2], ["b", 2]],
        )
        # Multi-key: col 1 asc, col 2 desc
        assert_array_equal(
            self,
            eval_array("=SORT(A1:B4, {1,2}, {1,-1})", tbl),
            [["a", 3], ["a", 2], ["A", 1], ["b", 2]],
        )

        # Temporal dates sort numerically
        dates = {
            "A1": Temporal("2024-03-01", "date"),
            "A2": Temporal("2024-01-15", "date"),
            "A3": Temporal("2024-02-10", "date"),
        }
        assert_array_equal(
            self,
            eval_array("=SORT(A1:A3)", dates),
            [
                [Temporal("2024-01-15", "date")],
                [Temporal("2024-02-10", "date")],
                [Temporal("2024-03-01", "date")],
            ],
        )

        # Sort by column (by_col=TRUE)
        horiz = {"A1": "c", "B1": "a", "C1": "b", "A2": 3, "B2": 1, "C2": 2}
        assert_array_equal(
            self,
            eval_array("=SORT(A1:C2, 1, 1, TRUE)", horiz),
            [["a", "b", "c"], [1, 2, 3]],
        )
        assert_formula_error(self, "=SORT(A1:B4, 3, 1)", "#VALUE!", tbl)
        assert_formula_error(self, "=SORT(A1:B4, 1, 2)", "#VALUE!", tbl)

    def test_sortby_multi_key_and_horizontal(self):
        cells = {
            "A1": "East", "B1": "Ann", "C1": 30,
            "A2": "West", "B2": "Bob", "C2": 10,
            "A3": "East", "B3": "Cid", "C3": 20,
            "A4": "West", "B4": "Dan", "C4": 40,
        }
        assert_array_equal(
            self,
            eval_array("=SORTBY(B1:B4, A1:A4, 1, C1:C4, -1)", cells),
            [["Ann"], ["Cid"], ["Dan"], ["Bob"]],
        )
        # Horizontal SORTBY
        assert_array_equal(
            self,
            eval_array('=SORTBY({"c","a","b"}, {3,1,2})', {}),
            [["a", "b", "c"]],
        )
        # Blanks in by_array sort last in both asc & desc
        blank_keys = {"A1": "x", "B1": None, "A2": "y", "B2": 5, "A3": "z", "B3": 1}
        assert_array_equal(self, eval_array("=SORTBY(A1:A3, B1:B3, 1)", blank_keys), [["z"], ["y"], ["x"]])
        assert_array_equal(self, eval_array("=SORTBY(A1:A3, B1:B3, -1)", blank_keys), [["y"], ["z"], ["x"]])
        # Mismatched shape or invalid sort_order
        assert_formula_error(self, "=SORTBY(B1:B4, A1:A3, 1)", "#VALUE!", cells)
        assert_formula_error(self, "=SORTBY(B1:B4, A1:A4, 0)", "#VALUE!", cells)

    def test_unique_rows_cols_case_insensitive_and_exactly_once(self):
        cells = {
            "A1": "Apple",
            "A2": "Pear",
            "A3": "apple",
            "A4": "Banana",
            "A5": "PEAR",
        }
        assert_array_equal(self, eval_array("=UNIQUE(A1:A5)", cells), [["Apple"], ["Pear"], ["Banana"]])
        assert_array_equal(self, eval_array("=UNIQUE(A1:A5, FALSE, TRUE)", cells), [["Banana"]])

        # Distinct types: 1 vs "1" vs TRUE vs blank
        mixed = {"A1": 1, "A2": "1", "A3": True, "A4": None, "A5": 1.0}
        assert_array_equal(self, eval_array("=UNIQUE(A1:A5)", mixed), [[1], ["1"], [True], [None]])

        # Multi-column row deduplication
        rows_2d = {
            "A1": "a", "B1": 1,
            "A2": "A", "B2": 1,
            "A3": "a", "B3": 2,
        }
        assert_array_equal(self, eval_array("=UNIQUE(A1:B3)", rows_2d), [["a", 1], ["a", 2]])

        # by_col=TRUE
        cols_2d = {
            "A1": 1, "B1": 2, "C1": 1,
            "A2": "x", "B2": "y", "C2": "X",
        }
        assert_array_equal(self, eval_array("=UNIQUE(A1:C2, TRUE)", cols_2d), [[1, 2], ["x", "y"]])
        assert_array_equal(self, eval_array("=UNIQUE(A1:C2, TRUE, TRUE)", cols_2d), [[2], ["y"]])

        # No unique-once items -> #CALC!
        assert_formula_error(self, '=UNIQUE({"a";"A"}, FALSE, TRUE)', "#CALC!")


class TextSplitAndTrimRangeTests(unittest.TestCase):
    def test_textsplit_all_modes_and_delimiters(self):
        assert_array_equal(self, eval_array('=TEXTSPLIT("a,b,c", ",")'), [["a", "b", "c"]])
        assert_array_equal(self, eval_array('=TEXTSPLIT("a;b;c", , ";")'), [["a"], ["b"], ["c"]])
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("a,b;c,d", ",", ";")'),
            [["a", "b"], ["c", "d"]],
        )
        # Ragged rows padded with #N/A by default or custom pad_with
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("a,b;c", ",", ";")'),
            [["a", "b"], ["c", "#N/A"]],
        )
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("a,b;c", ",", ";", FALSE, 0, "")'),
            [["a", "b"], ["c", ""]],
        )
        # ignore_empty
        assert_array_equal(self, eval_array('=TEXTSPLIT("a,,b,", ",", , FALSE)'), [["a", "", "b", ""]])
        assert_array_equal(self, eval_array('=TEXTSPLIT("a,,b,", ",", , TRUE)'), [["a", "b"]])
        # match_mode=1 case-insensitive
        assert_array_equal(self, eval_array('=TEXTSPLIT("aXbxc", "x", , FALSE, 0)'), [["aXb", "c"]])
        assert_array_equal(self, eval_array('=TEXTSPLIT("aXbxc", "x", , FALSE, 1)'), [["a", "b", "c"]])
        # Array and range of delimiters
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("a, b-c;d, e", {", ","-"}, ";")'),
            [["a", "b", "c"], ["d", "e", "#N/A"]],
        )
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("a.b+c", B1:B2)', {"B1": ".", "B2": "+"}),
            [["a", "b", "c"]],
        )
        # Error cases
        assert_formula_error(self, '=TEXTSPLIT("a,b", , )', "#VALUE!")
        assert_formula_error(self, '=TEXTSPLIT("a,b", "")', "#VALUE!")
        assert_formula_error(self, '=TEXTSPLIT("a,b", ",", , FALSE, 2)', "#VALUE!")
        assert_formula_error(self, '=TEXTSPLIT(",,,", ",", , TRUE)', "#CALC!")

    def test_trimrange_modes_interior_blanks_and_sparse_whole_column(self):
        cells = {
            "B2": 10, "D2": 20,
            "B4": 0, "C4": False, "D4": "",
        }
        # Default (3, 3): trims row 1, row 5, col A, col E, keeps interior blank row 3 and col C in row 2
        assert_array_equal(
            self,
            eval_array("=TRIMRANGE(A1:E5)", cells),
            [[10, None, 20], [None, None, None], [0, False, ""]],
        )
        # trim_rows=1 (leading only), trim_cols=2 (trailing only)
        assert_array_equal(
            self,
            eval_array("=TRIMRANGE(A1:E5, 1, 2)", cells),
            [
                [None, 10, None, 20],
                [None, None, None, None],
                [None, 0, False, ""],
                [None, None, None, None],
            ],
        )
        # trim_rows=0, trim_cols=0 keeps full range
        assert_array_equal(self, eval_array("=TRIMRANGE(A1:B2, 0, 0)", {"B2": 1}), [[None, None], [None, 1]])
        # Whole-column range A:E with sparse data trims cleanly without hitting MAX_SPILL_CELLS!
        assert_array_equal(
            self,
            eval_array("=TRIMRANGE(A:E)", cells),
            [[10, None, 20], [None, None, None], [0, False, ""]],
        )
        # ArrayValue input
        assert_array_equal(self, eval_array("=TRIMRANGE(DROP(A1:E5, 0, 0))", cells), [[10, None, 20], [None, None, None], [0, False, ""]])
        # Wholly blank range -> #CALC! unless trim_rows=0 and trim_cols=0
        assert_formula_error(self, "=TRIMRANGE(A1:C3)", "#CALC!")
        assert_array_equal(self, eval_array("=TRIMRANGE(A1:B2, 0, 0)"), [[None, None], [None, None]])
        # Invalid trim flags
        assert_formula_error(self, "=TRIMRANGE(A1:E5, 4, 3)", "#VALUE!", cells)
        assert_formula_error(self, "=TRIMRANGE(A1:E5, 3, -1)", "#VALUE!", cells)


class ArraySpillUpgradeTests(unittest.TestCase):
    def test_xlookup_2d_return_array_and_arrayvalue_inputs(self):
        cells = {
            "A1": "ID1", "B1": "Alice", "C1": 100, "D1": "",
            "A2": "ID2", "B2": "Bob", "C2": "=1/0", "D2": 200,
            "A3": "ID3", "B3": "Carol", "C3": None, "D3": 300,
        }
        # Vertical lookup into 2D return_array returns horizontal 1x3 row ArrayValue
        assert_array_equal(
            self,
            eval_array('=XLOOKUP("ID1", A1:A3, B1:D3)', cells),
            [["Alice", 100, ""]],
        )
        # Matched row with error cell preserves error while returning sibling values; blank -> 0
        assert_array_equal(
            self,
            eval_array('=XLOOKUP("ID2", A1:A3, B1:D3)', cells),
            [["Bob", "#DIV/0!", 200]],
        )
        assert_array_equal(
            self,
            eval_array('=XLOOKUP("ID3", A1:A3, B1:D3)', cells),
            [["Carol", 0, 300]],
        )
        # Horizontal lookup into 2D return_array returns vertical 2x1 column ArrayValue
        horiz = {
            "A1": "Q1", "B1": "Q2", "C1": "Q3",
            "A2": 10, "B2": 20, "C2": 30,
            "A3": 100, "B3": 200, "C3": 300,
        }
        assert_array_equal(
            self,
            eval_array('=XLOOKUP("Q2", A1:C1, A2:C3)', horiz),
            [[20], [200]],
        )
        # ArrayValue lookup_array & return_array
        self.assertEqual(eval_formula('=XLOOKUP(2, {1,2,3}, {"a","b","c"})'), "b")
        assert_array_equal(
            self,
            eval_array('=XLOOKUP(2, SEQUENCE(3), {10,20;30,40;50,60})'),
            [[30, 40]],
        )
        # ArrayValue search modes: reverse, wildcard, binary asc/desc
        self.assertEqual(eval_formula('=XLOOKUP("a*", {"alpha","beta","apricot"}, {1,2,3}, , 2, -1)'), 3)
        self.assertEqual(eval_formula("=XLOOKUP(25, {10,20,30}, {1,2,3}, , -1, 2)"), 2)
        self.assertEqual(eval_formula("=XLOOKUP(25, {30,20,10}, {3,2,1}, , 1, -2)"), 3)
        # Scalar backward compatibility
        self.assertEqual(eval_formula('=XLOOKUP("ID1", A1:A3, B1:B3, 1/0)', cells), "Alice")
        self.assertEqual(eval_formula('=XLOOKUP("MISSING", A1:A3, B1:D3, "fallback")', cells), "fallback")
        assert_formula_error(self, '=XLOOKUP("ID1", A1:B3, C1:D3)', "#VALUE!", cells)
        assert_formula_error(self, '=XLOOKUP(A1:A2, A1:A3, B1:B3)', "#VALUE!", cells)

    def test_index_arrayvalue_and_slice_spill(self):
        cells = {"A1": 1, "B1": 2, "A2": 3, "B2": 4}
        assert_array_equal(self, eval_array("=INDEX(A1:B2, 0, 2)", cells), [[2], [4]])
        assert_array_equal(self, eval_array("=INDEX(A1:B2, 2, 0)", cells), [[3, 4]])
        self.assertEqual(eval_formula("=INDEX({10,20;30,40}, 2, 1)"), 30)
        assert_array_equal(self, eval_array("=INDEX({10,20;30,40}, 0, 2)"), [[20], [40]])
        assert_array_equal(self, eval_array("=INDEX({10,20;30,40}, 1, 0)"), [[10, 20]])
        # Single-cell ref still preserves ReferenceValue for ISREF and `:`
        self.assertTrue(eval_formula("=ISREF(INDEX(A1:B2, 2, 2))", cells))
        self.assertEqual(eval_formula("=SUM(A1:INDEX(A1:B2, 2, 1))", cells), 4)

    def test_regexextract_array_modes_1_and_2(self):
        # Mode 0 remains scalar
        self.assertEqual(eval_formula('=REGEXEXTRACT("Order-2026-99", "[0-9]+")'), "2026")
        # Mode 1: all matches as horizontal 1xN ArrayValue
        assert_array_equal(
            self,
            eval_array('=REGEXEXTRACT("a12 b345 c6", "[0-9]+", 1)'),
            [["12", "345", "6"]],
        )
        assert_array_equal(
            self,
            eval_array('=REGEXEXTRACT("Ab aB", "ab", 1, 1)'),
            [["Ab", "aB"]],
        )
        # Mode 2: capture groups from first match as horizontal ArrayValue
        assert_array_equal(
            self,
            eval_array('=REGEXEXTRACT("2026-12-05", "(\\d{4})-(\\d{2})-(\\d{2})", 2)'),
            [["2026", "12", "05"]],
        )
        # Unmatched optional group becomes ""
        assert_array_equal(
            self,
            eval_array('=REGEXEXTRACT("abc", "(a)(z)?(b)", 2)'),
            [["a", "", "b"]],
        )
        # No capture groups in pattern returns full match
        assert_array_equal(
            self,
            eval_array('=REGEXEXTRACT("abc", "b", 2)'),
            [["b"]],
        )
        assert_formula_error(self, '=REGEXEXTRACT("abc", "[0-9]+", 1)', "#N/A")
        assert_formula_error(self, '=REGEXEXTRACT("abc", "[0-9]+", 2)', "#N/A")
        assert_formula_error(self, '=REGEXEXTRACT("a1", "[0-9]+", 3)', "#VALUE!")
        assert_formula_error(self, '=REGEXEXTRACT("aaaaaaaaaaaaaaaaaaaaaaaa!", "(a+)+$", 1)', "#LIMIT!")

    def test_filterxml_multi_node_vertical_spill(self):
        xml = "<items><item>10</item><item>Apple</item><item>30.5</item></items>"
        cells = {"B1": xml}
        # Multi-node -> vertical Nx1 ArrayValue with numeric coercion
        assert_array_equal(
            self,
            eval_array('=FILTERXML(B1, "//item")', cells),
            [[10.0], ["Apple"], [30.5]],
        )
        # Single node -> scalar (not ArrayValue)
        single = eval_array('=FILTERXML(B1, "//item[2]")', cells)
        self.assertEqual(single, "Apple")
        self.assertNotIsInstance(single, ArrayValue)
        # Scalar XPath -> scalar
        assert_excel_close(self, eval_formula('=FILTERXML(B1, "count(//item)")', cells), 3.0)
        # Empty match / XXE -> #VALUE!
        assert_formula_error(self, '=FILTERXML(B1, "//missing")', "#VALUE!", cells)
        assert_formula_error(
            self,
            '=FILTERXML("<!DOCTYPE x [<!ENTITY a \'1\'>]><r>&a;</r>", "/r")',
            "#VALUE!",
        )


class WorkbookDynamicArraySpillIntegrationTests(unittest.TestCase):
    def test_workbook_spills_dynamic_arrays_and_chains_spill_refs(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "dyn_spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        # Raw data in A1:B5
                        {"row": 1, "col": 1, "source": "Pear", "kind": "text"},
                        {"row": 1, "col": 2, "source": "10"},
                        {"row": 2, "col": 1, "source": "Apple", "kind": "text"},
                        {"row": 2, "col": 2, "source": "25"},
                        {"row": 3, "col": 1, "source": "apple", "kind": "text"},
                        {"row": 3, "col": 2, "source": "5"},
                        {"row": 4, "col": 1, "source": "Banana", "kind": "text"},
                        {"row": 4, "col": 2, "source": "30"},
                        # D1: SORT(UNIQUE(A1:A4)) -> spills D1:D3 ("Apple", "Banana", "Pear")
                        {"row": 1, "col": 4, "source": "=SORT(UNIQUE(A1:A4))"},
                        # F1: SEQUENCE(2,2,10,5) -> spills F1:G2
                        {"row": 1, "col": 6, "source": "=SEQUENCE(2,2,10,5)"},
                        # F4: SUM(F1#) -> 10+15+20+25 = 70
                        {"row": 4, "col": 6, "source": "=SUM(F1#)"},
                        # I1: TEXTSPLIT("x,y;z",",",";") -> spills I1:J2 with #N/A pad in J2
                        {"row": 1, "col": 9, "source": '=TEXTSPLIT("x,y;z",",",";")'},
                        # A7: XLOOKUP 2D spill -> returns 1x2 row ("Banana", 30) in A7:B7
                        {"row": 7, "col": 1, "source": '=XLOOKUP("Banana",A1:A4,A1:B4)'},
                        # D7: REGEXEXTRACT mode 1 spill -> ("12", "34") in D7:E7
                        {"row": 7, "col": 4, "source": '=REGEXEXTRACT("k12 m34","[0-9]+",1)'},
                        # G7: FILTERXML multi-node vertical spill -> (100, 200) in G7:G8
                        {"row": 7, "col": 7, "source": '=FILTERXML("<r><a>100</a><a>200</a></r>","//a")'},
                    ],
                })
                resp = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 9, "c2": 10})
                by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}

                # SORT(UNIQUE(...)) in D1:D3
                self.assertEqual(by_coord[(1, 4)]["value"], "Apple")
                self.assertEqual(by_coord[(2, 4)]["kind"], "spilled")
                self.assertEqual(by_coord[(2, 4)]["value"], "Banana")
                self.assertEqual(by_coord[(2, 4)]["spill_origin"], "D1")
                self.assertEqual(by_coord[(3, 4)]["value"], "Pear")

                # SEQUENCE in F1:G2 + SUM(F1#) in F4
                self.assertEqual(by_coord[(1, 6)]["value"], 10)
                self.assertEqual(by_coord[(1, 7)]["value"], 15)
                self.assertEqual(by_coord[(2, 6)]["value"], 20)
                self.assertEqual(by_coord[(2, 7)]["value"], 25)
                self.assertEqual(by_coord[(4, 6)]["value"], 70)

                # TEXTSPLIT in I1:J2 with #N/A pad
                self.assertEqual(by_coord[(1, 9)]["value"], "x")
                self.assertEqual(by_coord[(1, 10)]["value"], "y")
                self.assertEqual(by_coord[(2, 9)]["value"], "z")
                self.assertEqual(by_coord[(2, 10)]["calculation"], "error")
                self.assertEqual(by_coord[(2, 10)]["display"], "#N/A")

                # XLOOKUP 2D spill in A7:B7
                self.assertEqual(by_coord[(7, 1)]["value"], "Banana")
                self.assertEqual(by_coord[(7, 2)]["kind"], "spilled")
                self.assertEqual(by_coord[(7, 2)]["value"], 30)

                # REGEXEXTRACT mode 1 spill in D7:E7
                self.assertEqual(by_coord[(7, 4)]["value"], "12")
                self.assertEqual(by_coord[(7, 5)]["kind"], "spilled")
                self.assertEqual(by_coord[(7, 5)]["value"], "34")

                # FILTERXML vertical spill in G7:G8
                self.assertEqual(by_coord[(7, 7)]["value"], 100.0)
                self.assertEqual(by_coord[(8, 7)]["kind"], "spilled")
                self.assertEqual(by_coord[(8, 7)]["value"], 200.0)

    def test_workbook_spill_obstruction_and_recovery_with_sequence(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "obstruction.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "=SEQUENCE(3)"},
                        {"row": 3, "col": 1, "source": "blocked"},
                    ],
                })
                first = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 4, "c2": 2})["cells"]}
                self.assertEqual(first[(1, 1)]["calculation"], "error")
                self.assertEqual(first[(1, 1)]["display"], "#SPILL!")

                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 3, "col": 1, "source": ""}],
                })
                second = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 4, "c2": 2})["cells"]}
                self.assertEqual(second[(1, 1)]["value"], 1)
                self.assertEqual(second[(2, 1)]["value"], 2)
                self.assertEqual(second[(3, 1)]["value"], 3)
                self.assertEqual(second[(3, 1)]["kind"], "spilled")

    def test_spilled_reverse_lookup_isref_hstack_callables_and_textsplit_longest_match(self):
        from datahorizon.formulas.lambda_env import EtaFunctionValue, LambdaValue

        # Finding #6: Spilled cells in reverse XLOOKUP/XMATCH + ISREF on B10#
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "rev_spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 100, 10)"},  # B10:B12 = 100, 110, 120
                        {"row": 10, "col": 3, "source": "=SEQUENCE(3, 1, 1, 1)"},     # C10:C12 = 1, 2, 3
                        {"row": 15, "col": 1, "source": '=XLOOKUP(110, B10:B12, C10:C12, "miss", 0, -1)'},
                        {"row": 16, "col": 1, "source": "=XMATCH(110, B10:B12, 0, -1)"},
                        {"row": 17, "col": 1, "source": '=XLOOKUP(110, B10#, C10#, "miss", 0, -1)'},
                        {"row": 18, "col": 1, "source": "=XMATCH(110, B10#, 0, -1)"},
                        {"row": 19, "col": 1, "source": "=ISREF(B10#)"},
                        {"row": 20, "col": 1, "source": "=ISREF((B10:B12)#)"},
                        # Horizontal spill reverse lookup
                        {"row": 22, "col": 2, "source": "=SEQUENCE(1, 3, 100, 10)"},  # B22:D22
                        {"row": 23, "col": 2, "source": "=SEQUENCE(1, 3, 1, 1)"},     # B23:D23
                        {"row": 24, "col": 1, "source": '=XLOOKUP(110, B22:D22, B23:D23, "miss", 0, -1)'},
                        {"row": 25, "col": 1, "source": "=XMATCH(110, B22:D22, 0, -1)"},
                    ],
                })
                resp = book.read("Sheet1", {"r1": 10, "c1": 1, "r2": 25, "c2": 4})
                by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}
                self.assertEqual(by_coord[(15, 1)]["value"], 2)
                self.assertEqual(by_coord[(16, 1)]["value"], 2)
                self.assertEqual(by_coord[(17, 1)]["value"], 2)
                self.assertEqual(by_coord[(18, 1)]["value"], 2)
                self.assertIs(by_coord[(19, 1)]["value"], True)
                self.assertIs(by_coord[(20, 1)]["value"], False)
                self.assertEqual(by_coord[(24, 1)]["value"], 2)
                self.assertEqual(by_coord[(25, 1)]["value"], 2)

        # Finding #9: HSTACK/VSTACK preserve EtaFunctionValue & LambdaValue
        h_lam = eval_array("=HSTACK(LAMBDA(x,x+1), LAMBDA(x,x*2))")
        self.assertIsInstance(h_lam, ArrayValue)
        self.assertEqual(h_lam.shape, (1, 2))
        self.assertTrue(all(isinstance(elem, LambdaValue) for elem in h_lam.rows[0]))

        v_lam = eval_array("=VSTACK(LAMBDA(x,x+1), LAMBDA(x,x*2))")
        self.assertIsInstance(v_lam, ArrayValue)
        self.assertEqual(v_lam.shape, (2, 1))
        self.assertTrue(all(isinstance(row[0], LambdaValue) for row in v_lam.rows))

        h_eta = eval_array("=HSTACK(SUM, AVERAGE)")
        self.assertEqual(h_eta.shape, (1, 2))
        self.assertEqual([e.name for e in h_eta.rows[0]], ["SUM", "AVERAGE"])
        self.assertTrue(all(isinstance(e, EtaFunctionValue) for e in h_eta.rows[0]))

        # Non-stack array functions still reject bare callables
        assert_formula_error(self, "=SORT(SUM)", "#NAME?")
        assert_formula_error(self, "=SORT(LAMBDA(x, x))", "#CALC!")

        # Finding #14: TEXTSPLIT longest-match multi-delimiter ordering
        assert_array_equal(self, eval_array('=TEXTSPLIT("a--b", {"-", "--"})'), [["a", "b"]])
        assert_array_equal(self, eval_array('=TEXTSPLIT("a--b-c", {"-", "--"})'), [["a", "b", "c"]])
        assert_array_equal(self, eval_array('=TEXTSPLIT("a;;b;c", , {";", ";;"})'), [["a"], ["b"], ["c"]])
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("a--b;;c-d", {"-", "--"}, {";", ";;"})'),
            [["a", "b"], ["c", "d"]],
        )
        assert_array_equal(
            self,
            eval_array('=TEXTSPLIT("aXXbXc", {"x", "xx"}, , FALSE, 1)'),
            [["a", "b", "c"]],
        )


if __name__ == "__main__":
    unittest.main()
