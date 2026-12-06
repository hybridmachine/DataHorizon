# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive unit tests for descriptive Excel statistical functions (fn_stats_desc.py)."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.registry import (
    CATALOG,
    NATIVE_TO_ODS,
    ODS_TO_NATIVE,
    REGISTRY,
    load_module,
)
from datahorizon.temporal import Temporal
from datahorizon.xlsx_future_functions import FUTURE as XLSX_FUTURE

from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


load_module("fn_stats_desc")

ALL_STATS_DESC_FUNCTIONS = (
    "AVEDEV",
    "AVERAGEA",
    "AVERAGEIF",
    "AVERAGEIFS",
    "COUNTBLANK",
    "DEVSQ",
    "GEOMEAN",
    "HARMEAN",
    "KURT",
    "LARGE",
    "MAXA",
    "MAXIFS",
    "MEDIAN",
    "MINA",
    "MINIFS",
    "MODE.SNGL",
    "PERCENTILE.EXC",
    "PERCENTILE.INC",
    "PERCENTRANK.EXC",
    "PERCENTRANK.INC",
    "PERMUT",
    "PERMUTATIONA",
    "PROB",
    "QUARTILE.EXC",
    "QUARTILE.INC",
    "RANK.AVG",
    "RANK.EQ",
    "SKEW",
    "SKEW.P",
    "SMALL",
    "STANDARDIZE",
    "STDEV.P",
    "STDEV.S",
    "STDEVA",
    "STDEVPA",
    "TRIMMEAN",
    "VAR.P",
    "VAR.S",
    "VARA",
    "VARPA",
)

EXPECTED_XLFN = frozenset({
    "MAXIFS",
    "MINIFS",
    "MODE.SNGL",
    "PERCENTILE.EXC",
    "PERCENTILE.INC",
    "PERCENTRANK.EXC",
    "PERCENTRANK.INC",
    "PERMUTATIONA",
    "QUARTILE.EXC",
    "QUARTILE.INC",
    "RANK.AVG",
    "RANK.EQ",
    "SKEW.P",
    "STDEV.P",
    "STDEV.S",
    "VAR.P",
    "VAR.S",
})


class StatsDescCatalogTests(unittest.TestCase):
    def test_all_40_registered_with_exact_metadata(self):
        self.assertEqual(len(ALL_STATS_DESC_FUNCTIONS), 40)
        for name in ALL_STATS_DESC_FUNCTIONS:
            self.assertIn(name, REGISTRY)
            spec = REGISTRY[name]
            self.assertEqual(spec.category, "Statistical")
            expected_xlfn = "_xlfn." if name in EXPECTED_XLFN else None
            self.assertEqual(spec.xlfn, expected_xlfn, f"{name} xlfn mismatch")
            self.assertEqual(name in EXPECTED_XLFN, name in XLSX_FUTURE, f"{name} vs xlsx_future_functions")
        self.assertEqual(REGISTRY["MAXIFS"].ods_name, "COM.MICROSOFT.MAXIFS")
        self.assertEqual(REGISTRY["MINIFS"].ods_name, "COM.MICROSOFT.MINIFS")
        self.assertEqual(NATIVE_TO_ODS["MAXIFS"], "COM.MICROSOFT.MAXIFS")
        self.assertEqual(NATIVE_TO_ODS["MINIFS"], "COM.MICROSOFT.MINIFS")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.MAXIFS"], "MAXIFS")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.MINIFS"], "MINIFS")
        verify_module_catalog(self, "fn_stats_desc")

    def test_catalog_examples_exact_assert_equal_through_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            for idx, name in enumerate(ALL_STATS_DESC_FUNCTIONS):
                for ex_idx, example in enumerate(CATALOG[name]["examples"]):
                    with closing(Workbook(Path(temp) / f"{idx}_{ex_idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"ex-{idx}-{ex_idx}",
                            "expected_state": book.state(),
                            "cells": [
                                *example.get("inputs", []),
                                {"row": 1, "col": 1, "source": example["formula"]},
                            ],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{name}: {example['formula']}")


class VarianceStdevAndAFunctionsTests(unittest.TestCase):
    def test_var_and_stdev_numeric_and_offset_stability(self):
        # Classic Microsoft Excel STDEV.S/STDEV.P/VAR.S/VAR.P dataset
        cells = {
            "A1": 1345, "A2": 1301, "A3": 1368, "A4": 1322, "A5": 1310,
            "A6": 1370, "A7": 1318, "A8": 1350, "A9": 1303, "A10": 1299,
            "A11": "ignored", "A12": True,
        }
        assert_excel_close(self, eval_formula("=VAR.S(A1:A12)", cells), 754.2666666666667)
        assert_excel_close(self, eval_formula("=VAR.P(A1:A12)", cells), 678.84)
        assert_excel_close(self, eval_formula("=STDEV.S(A1:A12)", cells), math.sqrt(754.2666666666667))
        assert_excel_close(self, eval_formula("=STDEV.P(A1:A12)", cells), math.sqrt(678.84))

        # Catastrophic cancellation resistance on large constant offset
        offset = 1e9
        shift_cells = {"A1": offset + 1.0, "A2": offset + 2.0, "A3": offset + 3.0}
        assert_excel_close(self, eval_formula("=VAR.S(A1:A3)", shift_cells), 1.0)
        assert_excel_close(self, eval_formula("=STDEV.S(A1:A3)", shift_cells), 1.0)
        assert_excel_close(self, eval_formula("=VAR.P(A1:A3)", shift_cells), 2.0 / 3.0)
        assert_excel_close(self, eval_formula("=STDEV.P(A1:A3)", shift_cells), math.sqrt(2.0 / 3.0))

        # Single value: population -> 0, sample -> #DIV/0!
        self.assertEqual(eval_formula("=VAR.P(42)"), 0.0)
        self.assertEqual(eval_formula("=STDEV.P(42)"), 0.0)
        assert_formula_error(self, "=VAR.S(42)", "#DIV/0!")
        assert_formula_error(self, "=STDEV.S(42)", "#DIV/0!")

        # Empty range -> #DIV/0!
        for fn in ("VAR.S", "VAR.P", "STDEV.S", "STDEV.P"):
            assert_formula_error(self, f"={fn}(A1:A3)", "#DIV/0!")

        # 3D range & union support
        s3d = {("Sheet1", 1, 1): 2, ("Sheet2", 1, 1): 4, ("Sheet3", 1, 1): 6}
        assert_excel_close(
            self,
            eval_formula("=VAR.S(Sheet1:Sheet3!A1)", s3d, sheets=["Sheet1", "Sheet2", "Sheet3"]),
            4.0,
        )
        assert_excel_close(self, eval_formula("=STDEV.S((A1,A3))", {"A1": 2, "A3": 6}), math.sqrt(8.0))

    def test_star_a_semantics_all_7_functions(self):
        # B1=10, B2="hello" (->0), B3=TRUE (->1), B4=FALSE (->0), B5="" (->0), B6 blank (ignored)
        cells = {"B1": 10, "B2": "hello", "B3": True, "B4": False, "B5": ""}
        # Effective values: [10, 0, 1, 0, 0], n=5, mean=2.2
        vals = [10.0, 0.0, 1.0, 0.0, 0.0]
        mean = sum(vals) / 5.0
        ss = sum((v - mean) ** 2 for v in vals)
        assert_excel_close(self, eval_formula("=AVERAGEA(B1:B6)", cells), 2.2)
        self.assertEqual(eval_formula("=MAXA(B1:B6)", cells), 10.0)
        self.assertEqual(eval_formula("=MINA(B1:B6)", cells), 0.0)
        assert_excel_close(self, eval_formula("=VARA(B1:B6)", cells), ss / 4.0)
        assert_excel_close(self, eval_formula("=VARPA(B1:B6)", cells), ss / 5.0)
        assert_excel_close(self, eval_formula("=STDEVA(B1:B6)", cells), math.sqrt(ss / 4.0))
        assert_excel_close(self, eval_formula("=STDEVPA(B1:B6)", cells), math.sqrt(ss / 5.0))

        # MAXA with negatives + text -> text becomes 0 which exceeds negatives
        self.assertEqual(eval_formula("=MAXA(B1:B3)", {"B1": -5, "B2": -2, "B3": "abc"}), 0.0)
        # MAXA with only negatives -> returns negative max, NOT 0
        self.assertEqual(eval_formula("=MAXA(B1:B2)", {"B1": -5, "B2": -2}), -2.0)
        # MINA with positives + FALSE -> 0; only positives -> positive min
        self.assertEqual(eval_formula("=MINA(B1:B2)", {"B1": 5, "B2": False}), 0.0)
        self.assertEqual(eval_formula("=MINA(B1:B2)", {"B1": 5, "B2": 2}), 2.0)

        # Empty range behavior
        self.assertEqual(eval_formula("=MAXA(B1:B3)"), 0.0)
        self.assertEqual(eval_formula("=MINA(B1:B3)"), 0.0)
        for fn in ("AVERAGEA", "VARA", "VARPA", "STDEVA", "STDEVPA"):
            assert_formula_error(self, f"={fn}(B1:B3)", "#DIV/0!")

        # Single value: VARPA/STDEVPA -> 0, VARA/STDEVA -> #DIV/0!
        self.assertEqual(eval_formula("=VARPA(B1)", {"B1": "text"}), 0.0)
        self.assertEqual(eval_formula("=STDEVPA(B1)", {"B1": True}), 0.0)
        assert_formula_error(self, "=VARA(B1)", "#DIV/0!", {"B1": "text"})
        assert_formula_error(self, "=STDEVA(B1)", "#DIV/0!", {"B1": True})

        # Direct non-numeric text raises #VALUE!, errors propagate
        for fn in ("AVERAGEA", "MAXA", "MINA", "VARA", "VARPA", "STDEVA", "STDEVPA"):
            assert_formula_error(self, f'={fn}(1,"not_a_number")', "#VALUE!")
            assert_formula_error(self, f"={fn}(B1:B2)", "#DIV/0!", {"B1": 1, "B2": "=1/0"})


class ConditionalStatisticalTests(unittest.TestCase):
    def test_averageif_semantics_and_edges(self):
        cells = {
            "A1": "Pen", "B1": 10,
            "A2": "Book", "B2": 50,
            "A3": "pen", "B3": 20,
            "A4": "Pen", "B4": "skip_text",
            "A5": "Pen", "B5": True,
            "A6": "Pencil", "B6": 30,
        }
        # Case-insensitive exact match; ignores text & bool in average_range
        assert_excel_close(self, eval_formula('=AVERAGEIF(A1:A6,"Pen",B1:B6)', cells), 15.0)
        # Wildcard match ("Pen*" matches Pen, pen, Pencil -> 10, 20, 30)
        assert_excel_close(self, eval_formula('=AVERAGEIF(A1:A6,"Pen*",B1:B6)', cells), 20.0)
        # 2-arg form (averages range itself)
        assert_excel_close(self, eval_formula('=AVERAGEIF(B1:B6,">15")', cells), (50.0 + 20.0 + 30.0) / 3.0)
        # Explicit omitted 3rd arg
        assert_excel_close(self, eval_formula('=AVERAGEIF(B1:B6,">15",)', cells), (50.0 + 20.0 + 30.0) / 3.0)
        # No numeric matches -> #DIV/0!
        assert_formula_error(self, '=AVERAGEIF(A1:A6,"Missing",B1:B6)', "#DIV/0!", cells)
        assert_formula_error(self, '=AVERAGEIF(A4:A5,"Pen",B4:B5)', "#DIV/0!", cells)
        # Shape mismatch -> #VALUE!
        assert_formula_error(self, '=AVERAGEIF(A1:A4,"Pen",B1:B5)', "#VALUE!", cells)
        # Non-scalar criteria -> #VALUE!
        assert_formula_error(self, "=AVERAGEIF(A1:A3,A1:A2,B1:B3)", "#VALUE!", cells)

    def test_averageifs_maxifs_minifs_semantics_and_edges(self):
        cells = {
            "A1": "East", "B1": "Pen", "C1": 10,
            "A2": "East", "B2": "Pen", "C2": 30,
            "A3": "East", "B3": "Book", "C3": 100,
            "A4": "West", "B4": "Pen", "C4": -5,
            "A5": "West", "B5": "Pen", "C5": -20,
            "A6": "East", "B6": "Pen", "C6": "text",
            "A7": "East", "B7": "Pen", "C7": True,
        }
        assert_excel_close(self, eval_formula('=AVERAGEIFS(C1:C7,A1:A7,"East",B1:B7,"Pen")', cells), 20.0)
        self.assertEqual(eval_formula('=MAXIFS(C1:C7,A1:A7,"East",B1:B7,"Pen")', cells), 30.0)
        self.assertEqual(eval_formula('=MINIFS(C1:C7,A1:A7,"East",B1:B7,"Pen")', cells), 10.0)

        # All-negative matches: MAXIFS returns -5 (NOT 0!)
        self.assertEqual(eval_formula('=MAXIFS(C1:C7,A1:A7,"West",B1:B7,"Pen")', cells), -5.0)
        self.assertEqual(eval_formula('=MINIFS(C1:C7,A1:A7,"West",B1:B7,"Pen")', cells), -20.0)

        # 0 numeric matches: AVERAGEIFS -> #DIV/0!, MAXIFS/MINIFS -> 0
        assert_formula_error(self, '=AVERAGEIFS(C1:C7,A1:A7,"North",B1:B7,"Pen")', "#DIV/0!", cells)
        self.assertEqual(eval_formula('=MAXIFS(C1:C7,A1:A7,"North",B1:B7,"Pen")', cells), 0.0)
        self.assertEqual(eval_formula('=MINIFS(C1:C7,A1:A7,"North",B1:B7,"Pen")', cells), 0.0)
        # Only non-numeric target cells match -> treated as 0 numeric matches
        self.assertEqual(eval_formula('=MAXIFS(C6:C7,A6:A7,"East")', cells), 0.0)
        self.assertEqual(eval_formula('=MINIFS(C6:C7,A6:A7,"East")', cells), 0.0)
        assert_formula_error(self, '=AVERAGEIFS(C6:C7,A6:A7,"East")', "#DIV/0!", cells)

        # Temporal values in target range
        date_cells = {
            "A1": "x", "B1": Temporal("2024-01-01", "date"),
            "A2": "x", "B2": Temporal("2024-01-11", "date"),
        }
        self.assertEqual(eval_formula('=MAXIFS(B1:B2,A1:A2,"x")', date_cells), 45302.0)
        self.assertEqual(eval_formula('=MINIFS(B1:B2,A1:A2,"x")', date_cells), 45292.0)
        self.assertEqual(eval_formula('=AVERAGEIFS(B1:B2,A1:A2,"x")', date_cells), 45297.0)

        # Arity & shape errors
        for fn in ("AVERAGEIFS", "MAXIFS", "MINIFS"):
            assert_formula_error(self, f'={fn}(C1:C4,A1:A4,"East",B1:B4)', "#NAME?", cells)
            assert_formula_error(self, f'={fn}(C1:C4,A1:A5,"East")', "#VALUE!", cells)

    def test_conditional_error_isolation_and_sparse_whole_columns(self):
        cells = {
            "A1": "ok", "B1": 10,
            "A2": "=1/0", "B2": 999,       # error in criteria -> does not match; B2 unread
            "A3": "skip", "B3": "=1/0",    # non-matching row -> B3 unread
            "A4": "ok", "B4": 30,
        }
        assert_excel_close(self, eval_formula('=AVERAGEIF(A1:A4,"ok",B1:B4)', cells), 20.0)
        self.assertEqual(eval_formula('=MAXIFS(B1:B4,A1:A4,"ok")', cells), 30.0)
        self.assertEqual(eval_formula('=MINIFS(B1:B4,A1:A4,"ok")', cells), 10.0)

        # Matching row error in target propagates
        assert_formula_error(self, '=AVERAGEIF(A1:A4,"skip",B1:B4)', "#DIV/0!", cells)
        assert_formula_error(self, '=MAXIFS(B1:B4,A1:A4,"skip")', "#DIV/0!", cells)
        assert_formula_error(self, '=MINIFS(B1:B4,A1:A4,"skip")', "#DIV/0!", cells)

        # Cycle in criteria propagates even if another criterion fails
        cycle_cells = {"A1": "no", "B1": "=B1", "C1": 5}
        assert_formula_error(self, '=MAXIFS(C1:C1,A1:A1,"yes",B1:B1,"x")', "#CYCLE!", cycle_cells)

        # Whole-column sparse ranges run fast and match blanks accurately
        sparse_cells = {"B1": 10, "B500000": 30, "A500000": "keep"}
        assert_excel_close(self, eval_formula('=AVERAGEIF(A:A,"",B:B)', sparse_cells), 10.0)
        self.assertEqual(eval_formula('=MAXIFS(B:B,A:A,"keep")', sparse_cells), 30.0)
        self.assertEqual(eval_formula('=MINIFS(B:B,A:A,"")', sparse_cells), 10.0)


class CountBlankTests(unittest.TestCase):
    def test_countblank_empty_and_empty_text_and_errors(self):
        cells = {
            "A1": 0,           # non-blank
            "A2": False,       # non-blank
            "A3": "",          # stored empty text -> BLANK!
            "A4": '=""',       # formula returning "" -> BLANK!
            "A5": " ",         # single space -> non-blank
            "A6": "=1/0",      # ordinary error -> non-blank, does NOT propagate
            # A7..A10 unstored -> 4 truly blank cells
        }
        self.assertEqual(eval_formula("=COUNTBLANK(A1:A10)", cells), 6)

        # Whole-column sparse scan
        self.assertEqual(eval_formula("=COUNTBLANK(A:A)", cells), 1_048_576 - 4)

        # Cycle still propagates
        assert_formula_error(self, "=COUNTBLANK(A1:A2)", "#CYCLE!", {"A2": "=A2"})

        # Non-reference scalar argument rejected
        assert_formula_error(self, '=COUNTBLANK("")', "#VALUE!")

    def test_countblank_without_scan_callback(self):
        # Verify identical result when Calculator has scan=None
        store = {
            ("Sheet1", 1, 1): {"source": "1", "kind": "number", "value": 1},
            ("Sheet1", 2, 1): {"source": '=""', "kind": "formula", "value": None},
            ("Sheet1", 3, 1): {"source": "=1/0", "kind": "formula", "value": None},
        }
        calc = Calculator(lambda s, r, c: store.get((s, r, c)), lambda s: s)
        tree = Parser("COUNTBLANK(A1:A5)").parse()
        # A1=1 (non-blank), A2="" (blank), A3=#DIV/0! (non-blank), A4=None (blank), A5=None (blank) -> 3
        self.assertEqual(calc.evaluate(tree, "Sheet1"), 3)


class MeansMomentsAndTrimmeanTests(unittest.TestCase):
    def test_avedev_and_devsq(self):
        # Excel docs AVEDEV(4,5,6,7,5,4,3) = 1.0204081632653061
        assert_excel_close(self, eval_formula("=AVEDEV(4,5,6,7,5,4,3)"), 50.0 / 49.0)
        self.assertEqual(eval_formula("=AVEDEV(42)"), 0.0)
        assert_formula_error(self, "=AVEDEV(A1:A3)", "#NUM!")

        # Excel docs DEVSQ(4,5,8,7,11,4,3) = 48
        assert_excel_close(self, eval_formula("=DEVSQ(4,5,8,7,11,4,3)"), 48.0)
        self.assertEqual(eval_formula("=DEVSQ(42)"), 0.0)
        assert_formula_error(self, "=DEVSQ(A1:A3)", "#NUM!")

        # Large-offset numerical stability for DEVSQ
        offset = 1e9
        assert_excel_close(
            self,
            eval_formula("=DEVSQ(A1:A3)", {"A1": offset + 1, "A2": offset + 2, "A3": offset + 3}),
            2.0,
        )

    def test_geomean_and_harmean(self):
        # Excel docs GEOMEAN(4,5,8,7,11,4,3) = 5.476986969656962
        assert_excel_close(self, eval_formula("=GEOMEAN(4,5,8,7,11,4,3)"), (4 * 5 * 8 * 7 * 11 * 4 * 3) ** (1 / 7))
        # Log-space avoids overflow on huge numbers and underflow on tiny numbers
        assert_excel_close(self, eval_formula("=GEOMEAN(1e200,1e200,1e200)"), 1e200)
        assert_excel_close(self, eval_formula("=GEOMEAN(1e-200,1e-200,1e-200)"), 1e-200)
        # Domain errors
        assert_formula_error(self, "=GEOMEAN(4,0,9)", "#NUM!")
        assert_formula_error(self, "=GEOMEAN(4,-1,9)", "#NUM!")
        assert_formula_error(self, "=GEOMEAN(A1:A3)", "#NUM!")

        # Excel docs HARMEAN(4,5,8,7,11,4,3) = 5.028375962061728
        expected_hm = 7.0 / sum(1.0 / x for x in (4, 5, 8, 7, 11, 4, 3))
        assert_excel_close(self, eval_formula("=HARMEAN(4,5,8,7,11,4,3)"), expected_hm)
        # Scaled reciprocal avoids overflow/underflow
        assert_excel_close(self, eval_formula("=HARMEAN(1e308,1e308)"), 1e308)
        assert_excel_close(self, eval_formula("=HARMEAN(1e-308,1e-308)"), 1e-308)
        # Domain errors
        assert_formula_error(self, "=HARMEAN(2,0)", "#NUM!")
        assert_formula_error(self, "=HARMEAN(2,-3)", "#NUM!")
        assert_formula_error(self, "=HARMEAN(A1:A3)", "#NUM!")

    def test_median(self):
        self.assertEqual(eval_formula("=MEDIAN(1,2,3,4,5)"), 3.0)
        self.assertEqual(eval_formula("=MEDIAN(1,2,3,4,5,6)"), 3.5)
        self.assertEqual(eval_formula("=MEDIAN(7)"), 7.0)
        # Ignores text/bool/blank in ranges
        self.assertEqual(eval_formula("=MEDIAN(A1:A5)", {"A1": 10, "A2": "txt", "A3": True, "A4": 20}), 15.0)
        # Avoids (a+b)/2 overflow near DBL_MAX
        assert_excel_close(self, eval_formula("=MEDIAN(1e308,1e308)"), 1e308)
        assert_formula_error(self, "=MEDIAN(A1:A3)", "#NUM!")

    def test_kurt_skew_skew_p(self):
        # Official Microsoft Excel documentation dataset: {3, 4, 5, 2, 3, 4, 5, 6, 4, 7}
        assert_excel_close(self, eval_formula("=KURT(3,4,5,2,3,4,5,6,4,7)"), -0.15179963720841627)
        assert_excel_close(self, eval_formula("=SKEW(3,4,5,2,3,4,5,6,4,7)"), 0.3595430714067974)
        assert_excel_close(self, eval_formula("=SKEW.P(3,4,5,2,3,4,5,6,4,7)"), 0.303193339354144)

        # Symmetric data -> skewness 0
        assert_excel_close(self, eval_formula("=SKEW(1,2,3,4,5)"), 0.0)
        assert_excel_close(self, eval_formula("=SKEW.P(1,2,3,4,5)"), 0.0)

        # Insufficient points or zero variance -> #DIV/0!
        assert_formula_error(self, "=KURT(1,2,3)", "#DIV/0!")
        assert_formula_error(self, "=KURT(5,5,5,5)", "#DIV/0!")
        assert_formula_error(self, "=SKEW(1,2)", "#DIV/0!")
        assert_formula_error(self, "=SKEW(5,5,5)", "#DIV/0!")
        assert_formula_error(self, "=SKEW.P(1,2)", "#DIV/0!")
        assert_formula_error(self, "=SKEW.P(5,5,5)", "#DIV/0!")

    def test_trimmean(self):
        # Excel docs: TRIMMEAN({4,5,6,7,2,3,4,5,1,2,3}, 0.2) -> n=11, floor(11*0.2/2)=1 each end -> 3.7777777777777777
        cells = {f"A{i}": v for i, v in enumerate((4, 5, 6, 7, 2, 3, 4, 5, 1, 2, 3), 1)}
        assert_excel_close(self, eval_formula("=TRIMMEAN(A1:A11,0.2)", cells), 34.0 / 9.0)
        # Rounds down to even count: n=10, percent=0.3 -> floor(10*0.3/2)=1 from each end (2 total, not 3)
        c10 = {f"A{i}": i for i in range(1, 11)}
        assert_excel_close(self, eval_formula("=TRIMMEAN(A1:A10,0.3)", c10), 5.5)
        # percent=0 -> ordinary mean
        assert_excel_close(self, eval_formula("=TRIMMEAN(A1:A10,0)", c10), 5.5)
        # Bounds & empty errors
        assert_formula_error(self, "=TRIMMEAN(A1:A10,-0.1)", "#NUM!", c10)
        assert_formula_error(self, "=TRIMMEAN(A1:A10,1)", "#NUM!", c10)
        assert_formula_error(self, "=TRIMMEAN(A1:A10,1.5)", "#NUM!", c10)
        assert_formula_error(self, "=TRIMMEAN(B1:B3,0.2)", "#NUM!")


class OrderStatisticsTests(unittest.TestCase):
    def test_large_and_small(self):
        cells = {"A1": 3, "A2": 5, "A3": 3, "A4": 5, "A5": 4, "A6": "txt", "A7": True}
        # Sorted desc: [5, 5, 4, 3, 3]
        self.assertEqual(eval_formula("=LARGE(A1:A7,1)", cells), 5.0)
        self.assertEqual(eval_formula("=LARGE(A1:A7,2)", cells), 5.0)
        self.assertEqual(eval_formula("=LARGE(A1:A7,3)", cells), 4.0)
        self.assertEqual(eval_formula("=LARGE(A1:A7,5)", cells), 3.0)
        # Truncates fractional k
        self.assertEqual(eval_formula("=LARGE(A1:A7,3.9)", cells), 4.0)
        self.assertEqual(eval_formula("=SMALL(A1:A7,1)", cells), 3.0)
        self.assertEqual(eval_formula("=SMALL(A1:A7,2.8)", cells), 3.0)
        self.assertEqual(eval_formula("=SMALL(A1:A7,3)", cells), 4.0)
        self.assertEqual(eval_formula("=SMALL(A1:A7,5)", cells), 5.0)
        # Out-of-bounds k or empty array -> #NUM!
        for fn in ("LARGE", "SMALL"):
            assert_formula_error(self, f"={fn}(A1:A7,0)", "#NUM!", cells)
            assert_formula_error(self, f"={fn}(A1:A7,-1)", "#NUM!", cells)
            assert_formula_error(self, f"={fn}(A1:A7,6)", "#NUM!", cells)
            assert_formula_error(self, f"={fn}(B1:B3,1)", "#NUM!", cells)

    def test_mode_sngl(self):
        self.assertEqual(eval_formula("=MODE.SNGL(5.6,4,4,3,2,4)"), 4.0)
        # Tie breaks by first occurrence
        self.assertEqual(eval_formula("=MODE.SNGL(7,3,3,7)"), 7.0)
        self.assertEqual(eval_formula("=MODE.SNGL(3,7,7,3)"), 3.0)
        # All unique or empty -> #N/A
        assert_formula_error(self, "=MODE.SNGL(1,2,3,4)", "#N/A")
        assert_formula_error(self, "=MODE.SNGL(A1:A3)", "#N/A")

    def test_percentile_and_quartile_inc_and_exc(self):
        cells = {"A1": 1, "A2": 2, "A3": 3, "A4": 4}
        # PERCENTILE.INC: pos = k * 3
        self.assertEqual(eval_formula("=PERCENTILE.INC(A1:A4,0)", cells), 1.0)
        assert_excel_close(self, eval_formula("=PERCENTILE.INC(A1:A4,0.3)", cells), 1.9)
        self.assertEqual(eval_formula("=PERCENTILE.INC(A1:A4,1)", cells), 4.0)
        assert_formula_error(self, "=PERCENTILE.INC(A1:A4,-0.01)", "#NUM!", cells)
        assert_formula_error(self, "=PERCENTILE.INC(A1:A4,1.01)", "#NUM!", cells)
        assert_formula_error(self, "=PERCENTILE.INC(B1:B3,0.5)", "#NUM!", cells)

        # PERCENTILE.EXC: n=4 -> valid k in [0.2, 0.8]
        self.assertEqual(eval_formula("=PERCENTILE.EXC(A1:A4,0.2)", cells), 1.0)
        assert_excel_close(self, eval_formula("=PERCENTILE.EXC(A1:A4,0.25)", cells), 1.25)
        self.assertEqual(eval_formula("=PERCENTILE.EXC(A1:A4,0.5)", cells), 2.5)
        self.assertEqual(eval_formula("=PERCENTILE.EXC(A1:A4,0.8)", cells), 4.0)
        assert_formula_error(self, "=PERCENTILE.EXC(A1:A4,0)", "#NUM!", cells)
        assert_formula_error(self, "=PERCENTILE.EXC(A1:A4,0.19)", "#NUM!", cells)
        assert_formula_error(self, "=PERCENTILE.EXC(A1:A4,0.81)", "#NUM!", cells)
        assert_formula_error(self, "=PERCENTILE.EXC(A1:A4,1)", "#NUM!", cells)

        # QUARTILE.INC (0..4, truncated)
        self.assertEqual(eval_formula("=QUARTILE.INC(A1:A4,0)", cells), 1.0)
        self.assertEqual(eval_formula("=QUARTILE.INC(A1:A4,1)", cells), 1.75)
        self.assertEqual(eval_formula("=QUARTILE.INC(A1:A4,2.9)", cells), 2.5)
        self.assertEqual(eval_formula("=QUARTILE.INC(A1:A4,3)", cells), 3.25)
        self.assertEqual(eval_formula("=QUARTILE.INC(A1:A4,4)", cells), 4.0)
        assert_formula_error(self, "=QUARTILE.INC(A1:A4,-1)", "#NUM!", cells)
        assert_formula_error(self, "=QUARTILE.INC(A1:A4,5)", "#NUM!", cells)

        # QUARTILE.EXC (1..3, truncated)
        self.assertEqual(eval_formula("=QUARTILE.EXC(A1:A4,1)", cells), 1.25)
        self.assertEqual(eval_formula("=QUARTILE.EXC(A1:A4,2)", cells), 2.5)
        self.assertEqual(eval_formula("=QUARTILE.EXC(A1:A4,3)", cells), 3.75)
        assert_formula_error(self, "=QUARTILE.EXC(A1:A4,0)", "#NUM!", cells)
        assert_formula_error(self, "=QUARTILE.EXC(A1:A4,4)", "#NUM!", cells)
        # Too few points for Q1 in EXC (n=2 -> 1/(2+1)=0.333 > 0.25)
        assert_formula_error(self, "=QUARTILE.EXC(A1:A2,1)", "#NUM!", cells)

    def test_percentrank_inc_and_exc(self):
        # Excel docs dataset: {13, 12, 11, 8, 4, 3, 2, 1, 1, 1}
        cells = {f"A{i}": v for i, v in enumerate((13, 12, 11, 8, 4, 3, 2, 1, 1, 1), 1)}
        self.assertEqual(eval_formula("=PERCENTRANK.INC(A1:A10,2)", cells), 0.333)
        self.assertEqual(eval_formula("=PERCENTRANK.INC(A1:A10,2,5)", cells), 0.33333)
        self.assertEqual(eval_formula("=PERCENTRANK.INC(A1:A10,5)", cells), 0.583)
        self.assertEqual(eval_formula("=PERCENTRANK.INC(A1:A10,1)", cells), 0.0)
        self.assertEqual(eval_formula("=PERCENTRANK.INC(A1:A10,13)", cells), 1.0)
        # Explicit omitted significance argument defaults to 3
        self.assertEqual(eval_formula("=PERCENTRANK.INC(A1:A10,2,)", cells), 0.333)

        # PERCENTRANK.EXC on {1,2,3,6,6,6,7,8,9} -> n=9
        c9 = {f"A{i}": v for i, v in enumerate((1, 2, 3, 6, 6, 6, 7, 8, 9), 1)}
        self.assertEqual(eval_formula("=PERCENTRANK.EXC(A1:A9,7)", c9), 0.7)
        self.assertEqual(eval_formula("=PERCENTRANK.EXC(A1:A9,6)", c9), 0.4)
        self.assertEqual(eval_formula("=PERCENTRANK.EXC(A1:A9,5.43)", c9), 0.381)
        self.assertEqual(eval_formula("=PERCENTRANK.EXC(A1:A9,7,)", c9), 0.7)

        # Error cases
        assert_formula_error(self, "=PERCENTRANK.INC(A1:A10,0)", "#N/A", cells)
        assert_formula_error(self, "=PERCENTRANK.INC(A1:A10,14)", "#N/A", cells)
        assert_formula_error(self, "=PERCENTRANK.INC(A1:A10,2,0)", "#NUM!", cells)
        assert_formula_error(self, "=PERCENTRANK.EXC(A1:A9,0)", "#N/A", c9)
        assert_formula_error(self, "=PERCENTRANK.EXC(A1:A9,7,0)", "#NUM!", c9)
        assert_formula_error(self, "=PERCENTRANK.EXC(B1:B3,1)", "#NUM!")

    def test_rank_eq_and_rank_avg(self):
        # Dataset: [7, 3.5, 3.5, 1, 2]
        cells = {"A1": 7, "A2": 3.5, "A3": 3.5, "A4": 1, "A5": 2, "A6": "text"}
        # Descending (default / 0 / omitted)
        self.assertEqual(eval_formula("=RANK.EQ(7,A1:A6)", cells), 1.0)
        self.assertEqual(eval_formula("=RANK.EQ(3.5,A1:A6)", cells), 2.0)
        self.assertEqual(eval_formula("=RANK.EQ(2,A1:A6,0)", cells), 4.0)
        self.assertEqual(eval_formula("=RANK.EQ(3.5,A1:A6,)", cells), 2.0)
        self.assertEqual(eval_formula("=RANK.AVG(3.5,A1:A6)", cells), 2.5)
        self.assertEqual(eval_formula("=RANK.AVG(7,A1:A6,)", cells), 1.0)
        # Ascending (nonzero order)
        self.assertEqual(eval_formula("=RANK.EQ(3.5,A1:A6,1)", cells), 3.0)
        self.assertEqual(eval_formula("=RANK.AVG(3.5,A1:A6,-5)", cells), 3.5)
        self.assertEqual(eval_formula("=RANK.EQ(1,A1:A6,1)", cells), 1.0)
        # Value not found -> #N/A
        assert_formula_error(self, "=RANK.EQ(99,A1:A6)", "#N/A", cells)
        assert_formula_error(self, "=RANK.AVG(99,A1:A6)", "#N/A", cells)


class CombinatoricsStandardizeAndProbTests(unittest.TestCase):
    def test_permut_and_permutationa(self):
        self.assertEqual(eval_formula("=PERMUT(0,0)"), 1.0)
        self.assertEqual(eval_formula("=PERMUT(5,0)"), 1.0)
        self.assertEqual(eval_formula("=PERMUT(5,1)"), 5.0)
        self.assertEqual(eval_formula("=PERMUT(5,3)"), 60.0)
        self.assertEqual(eval_formula("=PERMUT(5,5)"), 120.0)
        self.assertEqual(eval_formula("=PERMUT(5.9,3.7)"), 60.0)
        assert_excel_close(self, eval_formula("=PERMUT(100,3)"), 970200.0)
        assert_excel_close(self, eval_formula("=PERMUT(170,170)"), float(math.factorial(170)))
        # Overflow & domain checks (including huge n without hanging)
        assert_formula_error(self, "=PERMUT(171,171)", "#NUM!")
        assert_formula_error(self, "=PERMUT(1000000000,1000000000)", "#NUM!")
        assert_formula_error(self, "=PERMUT(3,4)", "#NUM!")
        assert_formula_error(self, "=PERMUT(-1,0)", "#NUM!")
        assert_formula_error(self, "=PERMUT(-0.5,0)", "#NUM!")
        assert_formula_error(self, "=PERMUT(5,-0.5)", "#NUM!")

        self.assertEqual(eval_formula("=PERMUTATIONA(0,0)"), 1.0)
        self.assertEqual(eval_formula("=PERMUTATIONA(0,5)"), 0.0)
        self.assertEqual(eval_formula("=PERMUTATIONA(5,0)"), 1.0)
        self.assertEqual(eval_formula("=PERMUTATIONA(1,1000000000)"), 1.0)
        self.assertEqual(eval_formula("=PERMUTATIONA(3,2)"), 9.0)
        self.assertEqual(eval_formula("=PERMUTATIONA(3.9,2.8)"), 9.0)
        assert_formula_error(self, "=PERMUTATIONA(2,1024)", "#NUM!")
        assert_formula_error(self, "=PERMUTATIONA(-1,2)", "#NUM!")
        assert_formula_error(self, "=PERMUTATIONA(-0.5,0)", "#NUM!")
        assert_formula_error(self, "=PERMUTATIONA(3,-0.1)", "#NUM!")

    def test_standardize(self):
        assert_excel_close(self, eval_formula("=STANDARDIZE(42,40,1.5)"), 4.0 / 3.0)
        assert_excel_close(self, eval_formula("=STANDARDIZE(38,40,2)"), -1.0)
        assert_excel_close(self, eval_formula("=STANDARDIZE(40,40,2)"), 0.0)
        assert_formula_error(self, "=STANDARDIZE(42,40,0)", "#NUM!")
        assert_formula_error(self, "=STANDARDIZE(42,40,-1.5)", "#NUM!")

    def test_prob(self):
        # Excel docs dataset: x={0,1,2,3}, p={0.2,0.3,0.1,0.4}
        cells = {
            "A1": 0, "B1": 0.2,
            "A2": 1, "B2": 0.3,
            "A3": 2, "B3": 0.1,
            "A4": 3, "B4": 0.4,
        }
        # Omitted upper_limit matches x == lower_limit
        assert_excel_close(self, eval_formula("=PROB(A1:A4,B1:B4,2)", cells), 0.1)
        assert_excel_close(self, eval_formula("=PROB(A1:A4,B1:B4,2,)", cells), 0.1)
        assert_excel_close(self, eval_formula("=PROB(A1:A4,B1:B4,99)", cells), 0.0)
        # Closed interval [lower_limit, upper_limit]
        assert_excel_close(self, eval_formula("=PROB(A1:A4,B1:B4,1,3)", cells), 0.8)
        assert_excel_close(self, eval_formula("=PROB(A1:A4,B1:B4,1,2)", cells), 0.4)
        # upper < lower returns 0 after validation
        assert_excel_close(self, eval_formula("=PROB(A1:A4,B1:B4,3,1)", cells), 0.0)

        # Zero probability entry is valid in [0, 1]
        z_cells = {"A1": 0, "B1": 0.0, "A2": 1, "B2": 0.5, "A3": 2, "B3": 0.5}
        assert_excel_close(self, eval_formula("=PROB(A1:A3,B1:B3,0,1)", z_cells), 0.5)

        # Sum within 1e-6 tolerance accepted, outside rejected
        ok_tol = {"A1": 1, "B1": 0.5, "A2": 2, "B2": 0.5 + 5e-7}
        assert_excel_close(self, eval_formula("=PROB(A1:A2,B1:B2,1)", ok_tol), 0.5)
        bad_tol = {"A1": 1, "B1": 0.5, "A2": 2, "B2": 0.5 + 2e-6}
        assert_formula_error(self, "=PROB(A1:A2,B1:B2,1)", "#NUM!", bad_tol)

        # Negative or > 1 probability -> #NUM!
        assert_formula_error(self, "=PROB(A1:A2,B1:B2,1)", "#NUM!", {"A1": 1, "B1": -0.2, "A2": 2, "B2": 1.2})
        assert_formula_error(self, "=PROB(A1:A2,B1:B2,1)", "#NUM!", {"A1": 1, "B1": 1.1, "A2": 2, "B2": -0.1})

        # Different lengths -> #N/A
        assert_formula_error(self, "=PROB(A1:A3,B1:B4,1)", "#N/A", cells)
        assert_formula_error(self, "=PROB(1,B1:B4,1)", "#N/A", cells)

        # Transposed same-count vectors (1x2 vs 2x1) work
        t_cells = {"A1": 1, "B1": 2, "C1": 0.4, "C2": 0.6}
        assert_excel_close(self, eval_formula("=PROB(A1:B1,C1:C2,2)", t_cells), 0.6)

        # Scalar 1x1 works
        assert_excel_close(self, eval_formula("=PROB(5,1,5)"), 1.0)

        # Error propagation
        assert_formula_error(self, "=PROB(A1:A2,B1:B2,1)", "#DIV/0!", {"A1": 1, "B1": "=1/0", "A2": 2, "B2": 1})


if __name__ == "__main__":
    unittest.main()
