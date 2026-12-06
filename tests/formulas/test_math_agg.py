# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive tests for Worker 1D (fn_math_agg): SUMPRODUCT, SUMX*, PERCENTOF, SUBTOTAL, AGGREGATE."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import (
    _build_cell_store,
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)

load_module("fn_math_agg")


def _eval_with_custom_calc(source, cells, *, use_scan=True, is_row_hidden=None, seconds=2.0, sheet="Sheet1"):
    """Evaluate a formula with configurable scan mode and optional hidden-row hook."""
    store, sheet_names = _build_cell_store(cells, sheet, [sheet])
    by_sheet = {}
    for (s, r, c), item in store.items():
        by_sheet.setdefault(s, []).append((r, c, item))
    for entries in by_sheet.values():
        entries.sort(key=lambda e: (e[0], e[1]))

    def read(target, row, col):
        return store.get((target, row, col))

    def resolve_sheet(name):
        for sname in sheet_names:
            if sname.lower() == name.lower():
                return sname
        raise FormulaError("#REF!", "Unknown sheet")

    def scan(target, r1, c1, r2, c2):
        for r, c, item in by_sheet.get(target, ()):
            if r < r1:
                continue
            if r > r2:
                break
            if c1 <= c <= c2:
                yield r, c, item

    calc = Calculator(
        read,
        resolve_sheet,
        seconds=seconds,
        scan=scan if use_scan else None,
        sheet_order=lambda: [(n, n) for n in sheet_names],
    )
    if is_row_hidden is not None:
        calc.is_row_hidden = is_row_hidden
    tree = Parser(source[1:] if source.startswith("=") else source).parse()
    return calc.deref_scalar(calc.evaluate(tree, sheet))


class MathAggCatalogTests(unittest.TestCase):
    def test_module_catalog_and_exact_examples(self):
        verify_module_catalog(self, "fn_math_agg")
        expected_names = {
            "SUMPRODUCT",
            "SUMX2MY2",
            "SUMX2PY2",
            "SUMXMY2",
            "PERCENTOF",
            "SUBTOTAL",
            "AGGREGATE",
        }
        for name in expected_names:
            self.assertIn(name, REGISTRY)
        self.assertEqual(REGISTRY["PERCENTOF"].xlfn, "_xlfn.")
        self.assertEqual(REGISTRY["AGGREGATE"].xlfn, "_xlfn.")
        self.assertIsNone(REGISTRY["SUBTOTAL"].xlfn)
        self.assertIsNone(REGISTRY["SUMPRODUCT"].xlfn)

        # Also assert exact equality matching tests/test_function_catalog.py.
        with tempfile.TemporaryDirectory() as temp:
            for idx, name in enumerate(sorted(expected_names), 1):
                for ex in REGISTRY[name].examples:
                    with closing(Workbook(Path(temp) / f"{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"exact-{idx}",
                            "expected_state": book.state(),
                            "cells": [*ex.get("inputs", []), {"row": 1, "col": 1, "source": ex["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["value"], ex["result"], f"{name}: {ex['formula']}")
                        self.assertEqual(cell["calculation"], "current")


class SumproductTests(unittest.TestCase):
    def test_basic_1d_2d_and_multi_array(self):
        cells = {
            "B1": 2, "B2": 3, "B3": 4,
            "C1": 5, "C2": 6, "C3": 7,
            "D1": 1, "D2": 2, "D3": 3,
        }
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:B3)", cells), 9)
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:B3, C1:C3)", cells), 56)
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:B3, C1:C3, D1:D3)", cells), 2 * 5 * 1 + 3 * 6 * 2 + 4 * 7 * 3)
        # 2D ranges
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:C2, C1:D2)", cells), 2 * 5 + 5 * 1 + 3 * 6 + 6 * 2)
        # Horizontal 1D ranges
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:D1, B2:D2)", cells), 2 * 3 + 5 * 6 + 1 * 2)

    def test_non_numeric_entries_count_as_zero(self):
        cells = {
            "B1": 2, "B2": "text", "B3": True, "B4": False, "B5": None, "B6": 5,
            "C1": 10, "C2": 20, "C3": 30, "C4": 40, "C5": 50, "C6": 6,
        }
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:B6, C1:C6)", cells), 2 * 10 + 5 * 6)
        # Direct scalars: non-numeric text/bool count as 0 (Excel rule)
        self.assertEqual(eval_formula("=SUMPRODUCT(3, 4)", {}), 12)
        self.assertEqual(eval_formula('=SUMPRODUCT("abc", 4)', {}), 0)
        self.assertEqual(eval_formula("=SUMPRODUCT(TRUE, 4)", {}), 0)
        # Single cell ref mixed with scalar (both 1x1)
        self.assertEqual(eval_formula("=SUMPRODUCT(B1, 10)", cells), 20)
        self.assertEqual(eval_formula("=SUMPRODUCT(B2, 10)", cells), 0)
        # Empty ranges
        self.assertEqual(eval_formula("=SUMPRODUCT(E1:E10, F1:F10)", {}), 0)

    def test_shape_mismatch_and_ref_errors(self):
        cells = {"B1": 1, "B2": 2, "B3": 3, "C1": 4, "C2": 5}
        assert_formula_error(self, "=SUMPRODUCT(B1:B3, C1:C2)", "#VALUE!", cells)
        assert_formula_error(self, "=SUMPRODUCT(B1:B3, B1:D1)", "#VALUE!", cells)
        assert_formula_error(self, "=SUMPRODUCT(B1:B3, 5)", "#VALUE!", cells)
        assert_formula_error(self, "=SUMPRODUCT(B1:C2, B1:B4)", "#VALUE!", cells)
        assert_formula_error(self, "=SUMPRODUCT((B1:B2, C1:C2), B1:B2)", "#VALUE!", cells)
        assert_formula_error(self, "=SUMPRODUCT(#REF!, C1:C2)", "#REF!", cells)
        assert_formula_error(self, "=SUMPRODUCT(B1:B2 C1:C2, B1:B2)", "#NULL!", cells)

    def test_error_propagation_even_with_zero_or_blank(self):
        # Error in A paired with blank in B
        assert_formula_error(self, "=SUMPRODUCT(B1:B3, C1:C3)", "#DIV/0!", {"B1": 1, "B2": "=1/0", "C1": 2})
        # Error in B paired with 0 in A
        assert_formula_error(
            self,
            "=SUMPRODUCT(B1:B3, C1:C3)",
            "#N/A",
            {"B1": 0, "B2": 0, "C1": 5, "C2": "=#N/A"},
        )
        # Error in B paired with text in A
        assert_formula_error(
            self,
            "=SUMPRODUCT(B1:B2, C1:C2)",
            "#VALUE!",
            {"B1": "abc", "C1": "=#VALUE!"},
        )

    def test_sparse_whole_column_streaming_overflow_and_non_scan(self):
        cells = {"B1": 2, "C1": 5, "B500000": 3, "C500000": 7}
        self.assertEqual(eval_formula("=SUMPRODUCT(B:B, C:C)", cells), 31)
        # Overflow in product and sum
        assert_formula_error(self, "=SUMPRODUCT(B1:B2, C1:C2)", "#NUM!", {"B1": 1e200, "C1": 1e200})
        assert_formula_error(
            self,
            "=SUMPRODUCT(B1:B2, C1:C2)",
            "#NUM!",
            {"B1": 1e308, "C1": 1, "B2": 1e308, "C2": 1},
        )
        # Negative zero normalized
        res = eval_formula("=SUMPRODUCT(B1:B1, C1:C1)", {"B1": 0, "C1": -1})
        self.assertEqual(res, 0.0)
        self.assertFalse(math.copysign(1.0, res) < 0)
        # Non-scan Calculator path
        self.assertEqual(
            _eval_with_custom_calc("=SUMPRODUCT(B1:B3, C1:C3)", {"B1": 2, "B2": 3, "C1": 4, "C2": 5}, use_scan=False),
            23,
        )
        # Temporal serial support
        d = Temporal("2024-01-01", "date")
        assert_excel_close(self, eval_formula("=SUMPRODUCT(B1:B1, C1:C1)", {"B1": d, "C1": 2}), 45292 * 2)


class SumPairedTests(unittest.TestCase):
    def test_sumx2my2_sumx2py2_sumxmy2_values(self):
        cells = {
            "B1": 2, "B2": 3, "B3": 9, "B4": 1, "B5": 8, "B6": 7, "B7": 5,
            "C1": 6, "C2": 5, "C3": 11, "C4": 7, "C5": 5, "C6": 4, "C7": 4,
        }
        # Microsoft Excel documentation examples!
        assert_excel_close(self, eval_formula("=SUMX2MY2(B1:B7, C1:C7)", cells), -55)
        assert_excel_close(self, eval_formula("=SUMX2PY2(B1:B7, C1:C7)", cells), 521)
        assert_excel_close(self, eval_formula("=SUMXMY2(B1:B7, C1:C7)", cells), 79)

    def test_2d_and_scalar_pairs(self):
        cells = {"B1": 3, "C1": 4, "B2": 5, "C2": 6, "D1": 1, "E1": 2, "D2": 3, "E2": 4}
        # (9-1)+(16-4)+(25-9)+(36-16) = 8 + 12 + 16 + 20 = 56
        self.assertEqual(eval_formula("=SUMX2MY2(B1:C2, D1:E2)", cells), 56)
        # Scalar & single-cell 1x1 pairs
        self.assertEqual(eval_formula("=SUMX2MY2(5, 3)", {}), 16)
        self.assertEqual(eval_formula("=SUMX2PY2(5, 3)", {}), 34)
        self.assertEqual(eval_formula("=SUMXMY2(5, 3)", {}), 4)
        self.assertEqual(eval_formula("=SUMXMY2(B1, 1)", cells), 4)
        self.assertEqual(eval_formula('=SUMX2MY2("abc", 3)', {}), 0)
        self.assertEqual(eval_formula("=SUMX2MY2(TRUE, 3)", {}), 0)

    def test_skip_non_numeric_pairs_and_propagate_errors(self):
        cells = {
            "B1": 4, "B2": "text", "B3": True, "B4": None, "B5": 5,
            "C1": 3, "C2": 10, "C3": 10, "C4": 10, "C5": "skip",
        }
        # Only pair 1 (4, 3) is numeric on both sides
        self.assertEqual(eval_formula("=SUMX2MY2(B1:B5, C1:C5)", cells), 7)
        self.assertEqual(eval_formula("=SUMX2PY2(B1:B5, C1:C5)", cells), 25)
        self.assertEqual(eval_formula("=SUMXMY2(B1:B5, C1:C5)", cells), 1)

        # Error on one side with blank/text/bool on the other MUST propagate
        assert_formula_error(self, "=SUMX2MY2(B1:B2, C1:C2)", "#DIV/0!", {"B1": "=1/0", "C1": "text"})
        assert_formula_error(self, "=SUMX2PY2(B1:B2, C1:C2)", "#N/A", {"B1": None, "C1": "=#N/A"})
        assert_formula_error(self, "=SUMXMY2(B1:B2, C1:C2)", "#VALUE!", {"B1": True, "C1": "=#VALUE!"})

    def test_shape_mismatch_is_na_and_overflow_is_num(self):
        cells = {"B1": 1, "B2": 2, "B3": 3, "C1": 4, "C2": 5}
        for fn in ("SUMX2MY2", "SUMX2PY2", "SUMXMY2"):
            assert_formula_error(self, f"={fn}(B1:B3, C1:C2)", "#N/A", cells)
            assert_formula_error(self, f"={fn}(B1:B3, B1:D1)", "#N/A", cells)
            assert_formula_error(self, f"={fn}(B1:B3, 5)", "#N/A", cells)
            assert_formula_error(self, f"={fn}(B1:B2, C1:C2)", "#NUM!", {"B1": 1e200, "C1": 1})

        # Cancellation accuracy in SUMX2MY2
        self.assertEqual(eval_formula("=SUMX2MY2(B1:B1, C1:C1)", {"B1": 100000001, "C1": 100000000}), 200000001)
        # Whole-column sparse streaming
        self.assertEqual(
            eval_formula("=SUMXMY2(B:B, C:C)", {"B1": 5, "C1": 2, "B200000": 10, "C200000": 6}),
            9 + 16,
        )


class PercentofTests(unittest.TestCase):
    def test_percentof_ranges_scalars_and_errors(self):
        cells = {"B1": 10, "B2": 15, "B3": 25, "B4": 50, "B5": "text", "B6": True}
        self.assertEqual(eval_formula("=PERCENTOF(B1:B2, B1:B6)", cells), 0.25)
        self.assertEqual(eval_formula("=PERCENTOF(25, 100)", {}), 0.25)
        self.assertEqual(eval_formula("=PERCENTOF(E1:E5, B1:B4)", cells), 0.0)
        self.assertEqual(eval_formula("=PERCENTOF(B3:B4, B1:B2)", cells), 3.0)
        # Zero denominator -> #DIV/0!
        assert_formula_error(self, "=PERCENTOF(B1:B2, E1:E5)", "#DIV/0!", cells)
        assert_formula_error(self, "=PERCENTOF(0, 0)", "#DIV/0!", {})
        assert_formula_error(self, "=PERCENTOF(B1, C1:C2)", "#DIV/0!", {"B1": 5, "C1": 10, "C2": -10})
        # Error propagation
        assert_formula_error(self, "=PERCENTOF(B1:B2, C1:C2)", "#DIV/0!", {"B1": "=1/0", "C1": 10})
        assert_formula_error(self, "=PERCENTOF(B1:B2, C1:C2)", "#N/A", {"B1": 1, "C1": "=#N/A"})
        # 3D range works through iter_numbers
        self.assertEqual(
            eval_formula(
                "=PERCENTOF(Sheet1!B1, Sheet1:Sheet2!B1)",
                {("Sheet1", 1, 2): 20, ("Sheet2", 1, 2): 80},
                sheets=["Sheet1", "Sheet2"],
            ),
            0.2,
        )
        # Overflow
        assert_formula_error(self, "=PERCENTOF(B1:B2, C1)", "#NUM!", {"B1": 1e308, "B2": 1e308, "C1": 1})


class SubtotalTests(unittest.TestCase):
    def test_all_11_and_101_to_111_codes(self):
        # Dataset: [2, 4, 4, 4, 5, 5, 7, 9], mean=5, sum=40, var.p=4, stdev.p=2, var.s=32/7, stdev.s=sqrt(32/7)
        cells = {
            "B1": 2, "B2": 4, "B3": 4, "B4": 4, "B5": 5, "B6": 5, "B7": 7, "B8": 9,
            "B9": "label", "B10": True, "B11": "",
        }
        expected = {
            1: 5.0,
            2: 8,
            3: 11,  # 8 numbers + "label" + True + ""
            4: 9.0,
            5: 2.0,
            6: 2 * 4 * 4 * 4 * 5 * 5 * 7 * 9,
            7: math.sqrt(32.0 / 7.0),
            8: 2.0,
            9: 40.0,
            10: 32.0 / 7.0,
            11: 4.0,
        }
        for code, exp in expected.items():
            for variant in (code, code + 100):
                with self.subTest(code=variant):
                    res = eval_formula(f"=SUBTOTAL({variant}, B1:B12)", cells)
                    assert_excel_close(self, res, exp)

    def test_empty_and_single_value_edge_cases(self):
        assert_formula_error(self, "=SUBTOTAL(1, B1:B3)", "#DIV/0!", {})
        self.assertEqual(eval_formula("=SUBTOTAL(2, B1:B3)", {}), 0)
        self.assertEqual(eval_formula("=SUBTOTAL(3, B1:B3)", {}), 0)
        self.assertEqual(eval_formula("=SUBTOTAL(4, B1:B3)", {}), 0)
        self.assertEqual(eval_formula("=SUBTOTAL(5, B1:B3)", {}), 0)
        self.assertEqual(eval_formula("=SUBTOTAL(6, B1:B3)", {}), 0)
        assert_formula_error(self, "=SUBTOTAL(7, B1:B3)", "#DIV/0!", {"B1": 5})
        self.assertEqual(eval_formula("=SUBTOTAL(8, B1:B3)", {"B1": 5}), 0)
        assert_formula_error(self, "=SUBTOTAL(8, B1:B3)", "#DIV/0!", {})
        self.assertEqual(eval_formula("=SUBTOTAL(9, B1:B3)", {}), 0)
        assert_formula_error(self, "=SUBTOTAL(10, B1:B3)", "#DIV/0!", {"B1": 5})
        self.assertEqual(eval_formula("=SUBTOTAL(11, B1:B3)", {"B1": 5}), 0)
        assert_formula_error(self, "=SUBTOTAL(11, B1:B3)", "#DIV/0!", {})
        # Welford stability for shifted large values
        assert_excel_close(
            self,
            eval_formula("=SUBTOTAL(10, B1:B3)", {"B1": 1e9 + 1, "B2": 1e9 + 2, "B3": 1e9 + 3}),
            1.0,
        )

    def test_nested_subtotal_skipping_ast_and_workbook_store(self):
        cells = {
            "B1": 10,
            "B2": 20,
            "B3": "=SUBTOTAL(9, B1:B2)",           # skipped (direct)
            "B4": 30,
            "B5": "=IF(TRUE, SUBTOTAL(9, B1:B4), 0)",  # skipped (nested inside IF)
            "B6": "=SUBTOTAL(1, D1:D2)",           # skipped even though it would be #DIV/0!
            "B7": '="SUBTOTAL"',                   # literal string, NOT a SUBTOTAL call!
            "B8": 40,
        }
        self.assertEqual(eval_formula("=SUBTOTAL(9, B1:B8)", cells), 100)
        self.assertEqual(eval_formula("=SUBTOTAL(2, B1:B8)", cells), 4)
        # COUNTA counts B1, B2, B4, B7 (string "SUBTOTAL"), B8 -> 5 (skips B3, B5, B6)
        self.assertEqual(eval_formula("=SUBTOTAL(3, B1:B8)", cells), 5)
        # Non-scan Calculator path skips nested SUBTOTAL identically
        self.assertEqual(_eval_with_custom_calc("=SUBTOTAL(9, B1:B8)", cells, use_scan=False), 100)

        # End-to-end Workbook test with persisted calculation store
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp) / "sub.dhwb", create=True)) as book:
            book.mutate({
                "action": "edit",
                "operation_id": "seed",
                "expected_state": book.state(),
                "cells": [
                    {"row": 1, "col": 2, "source": "10"},
                    {"row": 2, "col": 2, "source": "20"},
                    {"row": 3, "col": 2, "source": "=SUBTOTAL(9,B1:B2)"},
                    {"row": 4, "col": 2, "source": "40"},
                    {"row": 1, "col": 1, "source": "=SUBTOTAL(9,B1:B4)"},
                ],
            })
            snap = book.read("Sheet1", {"r2": 4, "c2": 2})["cells"]
            by_pos = {(c["row"], c["col"]): c for c in snap}
            self.assertEqual(by_pos[(3, 2)]["value"], 30)
            self.assertEqual(by_pos[(1, 1)]["value"], 70)
            # Re-read when cached in store: still 70
            self.assertEqual(book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]["value"], 70)
            # Edit B3 to a plain SUM formula -> parent A1 must invalidate and now include B3 (30) -> 100
            book.mutate({
                "action": "edit",
                "operation_id": "edit-b3",
                "expected_state": book.state(),
                "cells": [{"row": 3, "col": 2, "source": "=SUM(B1:B2)"}],
            })
            self.assertEqual(book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]["value"], 100)

    def test_self_reference_cycle_is_never_skipped(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp) / "cyc.dhwb", create=True)) as book:
            book.mutate({
                "action": "edit",
                "operation_id": "cyc",
                "expected_state": book.state(),
                "cells": [
                    {"row": 1, "col": 1, "source": "=SUBTOTAL(9,A1:A3)"},
                    {"row": 2, "col": 1, "source": "5"},
                ],
            })
            cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(cell["calculation"], "error")
            self.assertEqual(cell["display"], "#CYCLE!")

    def test_validation_multi_ref_errors_and_hidden_hook(self):
        cells = {"B1": 10, "B2": 20, "C1": 5, "C2": "=1/0"}
        # Invalid function_num -> #VALUE!
        for bad in (0, -1, 12, 100, 112, '"abc"', "FALSE"):
            assert_formula_error(self, f"=SUBTOTAL({bad}, B1:B2)", "#VALUE!", cells)
        # Truncated function_num & bool/text coercion
        self.assertEqual(eval_formula("=SUBTOTAL(9.9, B1:B2)", cells), 30)
        self.assertEqual(eval_formula('=SUBTOTAL("109", B1:B2)', cells), 30)
        self.assertEqual(eval_formula("=SUBTOTAL(TRUE, B1:B2)", cells), 15)
        # Constants and 3D references rejected with #VALUE!
        assert_formula_error(self, "=SUBTOTAL(9, 1, 2)", "#VALUE!", cells)
        assert_formula_error(
            self,
            "=SUBTOTAL(9, Sheet1:Sheet2!B1:B2)",
            "#VALUE!",
            {("Sheet1", 1, 2): 1, ("Sheet2", 1, 2): 2},
            sheets=["Sheet1", "Sheet2"],
        )
        # Multi-ref and union
        self.assertEqual(eval_formula("=SUBTOTAL(9, B1:B2, C1)", cells), 35)
        self.assertEqual(eval_formula("=SUBTOTAL(9, (B1, C1))", cells), 15)
        # Ordinary errors: COUNT ignores, COUNTA counts, SUM propagates
        self.assertEqual(eval_formula("=SUBTOTAL(2, C1:C2)", cells), 1)
        self.assertEqual(eval_formula("=SUBTOTAL(3, C1:C2)", cells), 2)
        assert_formula_error(self, "=SUBTOTAL(9, C1:C2)", "#DIV/0!", cells)

        # Hidden-row hook (Increment 2/8a contract): row 2 is manually hidden, row 3 is filtered out
        def mock_hidden(sheet, row, *, include_manual_hidden):
            if row == 3:
                return True  # filtered out
            if row == 2 and include_manual_hidden:
                return True  # manually hidden
            return False

        hcells = {"B1": 10, "B2": 20, "B3": 40}
        self.assertEqual(_eval_with_custom_calc("=SUBTOTAL(9, B1:B3)", hcells, is_row_hidden=mock_hidden), 30)
        self.assertEqual(_eval_with_custom_calc("=SUBTOTAL(109, B1:B3)", hcells, is_row_hidden=mock_hidden), 10)
        self.assertEqual(
            _eval_with_custom_calc("=SUBTOTAL(109, B1:B3)", hcells, use_scan=False, is_row_hidden=mock_hidden),
            10,
        )


class AggregateTests(unittest.TestCase):
    def test_codes_1_through_19(self):
        # Dataset: [10, 20, 20, 40] -> sum=90, avg=22.5, count=4, median=20, mode=20
        cells = {"B1": 10, "B2": 20, "B3": 20, "B4": 40, "B5": "hi"}
        assert_excel_close(self, eval_formula("=AGGREGATE(1, 4, B1:B5)", cells), 22.5)
        self.assertEqual(eval_formula("=AGGREGATE(2, 4, B1:B5)", cells), 4)
        self.assertEqual(eval_formula("=AGGREGATE(3, 4, B1:B5)", cells), 5)
        self.assertEqual(eval_formula("=AGGREGATE(4, 4, B1:B5)", cells), 40)
        self.assertEqual(eval_formula("=AGGREGATE(5, 4, B1:B5)", cells), 10)
        self.assertEqual(eval_formula("=AGGREGATE(6, 4, B1:B5)", cells), 160000)
        assert_excel_close(self, eval_formula("=AGGREGATE(7, 4, B1:B5)", cells), math.sqrt(475.0 / 3.0))
        assert_excel_close(self, eval_formula("=AGGREGATE(8, 4, B1:B5)", cells), math.sqrt(475.0 / 4.0))
        self.assertEqual(eval_formula("=AGGREGATE(9, 4, B1:B5)", cells), 90)
        assert_excel_close(self, eval_formula("=AGGREGATE(10, 4, B1:B5)", cells), 475.0 / 3.0)
        assert_excel_close(self, eval_formula("=AGGREGATE(11, 4, B1:B5)", cells), 475.0 / 4.0)
        # 12: MEDIAN (even & odd)
        self.assertEqual(eval_formula("=AGGREGATE(12, 4, B1:B5)", cells), 20)
        self.assertEqual(eval_formula("=AGGREGATE(12, 4, B1:B3)", {"B1": 5, "B2": 1, "B3": 9}), 5)
        assert_formula_error(self, "=AGGREGATE(12, 4, D1:D3)", "#NUM!", cells)
        # 13: MODE.SNGL (unique winner, tie-break by first occurrence, no repeats -> #N/A)
        self.assertEqual(eval_formula("=AGGREGATE(13, 4, B1:B5)", cells), 20)
        self.assertEqual(
            eval_formula("=AGGREGATE(13, 4, B1:B4)", {"B1": 7, "B2": 3, "B3": 3, "B4": 7}),
            7,  # 7 appeared first
        )
        assert_formula_error(self, "=AGGREGATE(13, 4, B1:B3)", "#N/A", {"B1": 1, "B2": 2, "B3": 3})
        assert_formula_error(self, "=AGGREGATE(13, 4, D1:D3)", "#N/A", {})

    def test_array_form_codes_14_through_19(self):
        cells = {"B1": 1, "B2": 2, "B3": 3, "B4": 4}
        # 14: LARGE & 15: SMALL
        self.assertEqual(eval_formula("=AGGREGATE(14, 4, B1:B4, 1)", cells), 4)
        self.assertEqual(eval_formula("=AGGREGATE(14, 4, B1:B4, 2.9)", cells), 3)
        self.assertEqual(eval_formula("=AGGREGATE(15, 4, B1:B4, 1)", cells), 1)
        self.assertEqual(eval_formula("=AGGREGATE(15, 4, B1:B4, 3)", cells), 3)
        assert_formula_error(self, "=AGGREGATE(14, 4, B1:B4, 0)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(14, 4, B1:B4, 5)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(15, 4, B1:B4, 0.5)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(14, 4, D1:D3, 1)", "#NUM!", cells)

        # 16: PERCENTILE.INC & 17: QUARTILE.INC
        assert_excel_close(self, eval_formula("=AGGREGATE(16, 4, B1:B4, 0)", cells), 1.0)
        assert_excel_close(self, eval_formula("=AGGREGATE(16, 4, B1:B4, 0.25)", cells), 1.75)
        assert_excel_close(self, eval_formula("=AGGREGATE(16, 4, B1:B4, 0.3)", cells), 1.9)
        assert_excel_close(self, eval_formula("=AGGREGATE(16, 4, B1:B4, 0.5)", cells), 2.5)
        assert_excel_close(self, eval_formula("=AGGREGATE(16, 4, B1:B4, 1)", cells), 4.0)
        assert_formula_error(self, "=AGGREGATE(16, 4, B1:B4, -0.01)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(16, 4, B1:B4, 1.01)", "#NUM!", cells)

        assert_excel_close(self, eval_formula("=AGGREGATE(17, 4, B1:B4, 0)", cells), 1.0)
        assert_excel_close(self, eval_formula("=AGGREGATE(17, 4, B1:B4, 1)", cells), 1.75)
        assert_excel_close(self, eval_formula("=AGGREGATE(17, 4, B1:B4, 1.9)", cells), 1.75)
        assert_excel_close(self, eval_formula("=AGGREGATE(17, 4, B1:B4, 2)", cells), 2.5)
        assert_excel_close(self, eval_formula("=AGGREGATE(17, 4, B1:B4, 3)", cells), 3.25)
        assert_excel_close(self, eval_formula("=AGGREGATE(17, 4, B1:B4, 4)", cells), 4.0)
        assert_formula_error(self, "=AGGREGATE(17, 4, B1:B4, -0.5)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(17, 4, B1:B4, 4.5)", "#NUM!", cells)

        # 18: PERCENTILE.EXC & 19: QUARTILE.EXC
        assert_excel_close(self, eval_formula("=AGGREGATE(18, 4, B1:B4, 0.2)", cells), 1.0)
        assert_excel_close(self, eval_formula("=AGGREGATE(18, 4, B1:B4, 0.25)", cells), 1.25)
        assert_excel_close(self, eval_formula("=AGGREGATE(18, 4, B1:B4, 0.5)", cells), 2.5)
        assert_excel_close(self, eval_formula("=AGGREGATE(18, 4, B1:B4, 0.75)", cells), 3.75)
        assert_excel_close(self, eval_formula("=AGGREGATE(18, 4, B1:B4, 0.8)", cells), 4.0)
        assert_formula_error(self, "=AGGREGATE(18, 4, B1:B4, 0.19)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(18, 4, B1:B4, 0.81)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(18, 4, B1:B4, 0)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(18, 4, B1:B4, 1)", "#NUM!", cells)
        # Single-element PERCENTILE.EXC works only at k=0.5
        assert_excel_close(self, eval_formula("=AGGREGATE(18, 4, B1:B1, 0.5)", {"B1": 42}), 42.0)
        assert_formula_error(self, "=AGGREGATE(18, 4, B1:B1, 0.25)", "#NUM!", {"B1": 42})

        assert_excel_close(self, eval_formula("=AGGREGATE(19, 4, B1:B4, 1)", cells), 1.25)
        assert_excel_close(self, eval_formula("=AGGREGATE(19, 4, B1:B4, 2)", cells), 2.5)
        assert_excel_close(self, eval_formula("=AGGREGATE(19, 4, B1:B4, 3)", cells), 3.75)
        assert_formula_error(self, "=AGGREGATE(19, 4, B1:B4, 0)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(19, 4, B1:B4, 4)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(19, 4, B1:B4, 0.5)", "#NUM!", cells)
        assert_formula_error(self, "=AGGREGATE(19, 4, B1:B4, 3.5)", "#NUM!", cells)
        # n=2: QUARTILE.EXC Q1/Q3 are #NUM!, Q2 is valid
        assert_formula_error(self, "=AGGREGATE(19, 4, B1:B2, 1)", "#NUM!", cells)
        assert_excel_close(self, eval_formula("=AGGREGATE(19, 4, B1:B2, 2)", cells), 1.5)

    def test_all_options_0_through_7_nested_hidden_and_errors(self):
        # Row 1: 10 (visible)
        # Row 2: 20 (hidden)
        # Row 3: =SUBTOTAL(9, B1:B1) -> 10 (nested SUBTOTAL, visible)
        # Row 4: =AGGREGATE(9, 4, B1:B1) -> 10 (nested AGGREGATE, visible)
        # Row 5: =1/0 (#DIV/0!, visible)
        # Row 6: 40 (visible)
        cells = {
            "B1": 10,
            "B2": 20,
            "B3": "=SUBTOTAL(9, B1:B1)",
            "B4": "=AGGREGATE(9, 4, B1:B1)",
            "B5": "=1/0",
            "B6": 40,
        }
        mock_hidden = lambda sheet, row, *, include_manual_hidden: row == 2

        # Options 0, 1, 4, 5 do NOT ignore errors -> #DIV/0!
        for opt in (0, 1, 4, 5):
            with self.subTest(option=opt, with_error=True):
                with self.assertRaises(FormulaError) as caught:
                    _eval_with_custom_calc(f"=AGGREGATE(9, {opt}, B1:B6)", cells, is_row_hidden=mock_hidden)
                self.assertEqual(caught.exception.code, "#DIV/0!")

        # Options 2, 3, 6, 7 ignore errors:
        # opt=2 (ignore nested + errors): 10 + 20 + 40 = 70
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 2, B1:B6)", cells, is_row_hidden=mock_hidden), 70)
        # opt=3 (ignore nested + hidden + errors): 10 + 40 = 50
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 3, B1:B6)", cells, is_row_hidden=mock_hidden), 50)
        # opt=6 (ignore errors only; includes nested & hidden): 10 + 20 + 10 + 10 + 40 = 90
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 6, B1:B6)", cells, is_row_hidden=mock_hidden), 90)
        # opt=7 (ignore hidden + errors; includes nested): 10 + 10 + 10 + 40 = 70
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 7, B1:B6)", cells, is_row_hidden=mock_hidden), 70)

        # Without the error row (B1:B4 + B6 via two args): verify options 0, 1, 4, 5
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 0, B1:B4, B6)", cells, is_row_hidden=mock_hidden), 70)
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 1, B1:B4, B6)", cells, is_row_hidden=mock_hidden), 50)
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 4, B1:B4, B6)", cells, is_row_hidden=mock_hidden), 90)
        self.assertEqual(_eval_with_custom_calc("=AGGREGATE(9, 5, B1:B4, B6)", cells, is_row_hidden=mock_hidden), 70)

        # COUNTA (code 3) with ignore_errors=False counts error cell vs ignore_errors=True skips error cell
        ecells = {"B1": 10, "B2": "=1/0", "B3": "hi"}
        self.assertEqual(eval_formula("=AGGREGATE(3, 4, B1:B3)", ecells), 3)
        self.assertEqual(eval_formula("=AGGREGATE(3, 6, B1:B3)", ecells), 2)

        # Direct scalar arguments with ignore_errors
        self.assertEqual(eval_formula("=AGGREGATE(9, 6, 1, 1/0, 3)", {}), 4)
        assert_formula_error(self, "=AGGREGATE(9, 4, 1, 1/0, 3)", "#DIV/0!", {})

    def test_never_hides_cycle_or_limit(self):
        # Cycle in referenced cell must NEVER be hidden by options 2, 3, 6, 7
        for opt in (2, 3, 6, 7):
            with self.subTest(option=opt):
                with tempfile.TemporaryDirectory() as temp, closing(
                    Workbook(Path(temp) / f"agg_cyc_{opt}.dhwb", create=True)
                ) as book:
                    book.mutate({
                        "action": "edit",
                        "operation_id": "cyc",
                        "expected_state": book.state(),
                        "cells": [
                            {"row": 1, "col": 2, "source": "10"},
                            {"row": 2, "col": 2, "source": "=B2+1"},  # #CYCLE!
                            {"row": 1, "col": 1, "source": f"=AGGREGATE(9,{opt},B1:B2)"},
                        ],
                    })
                    cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                    self.assertEqual(cell["calculation"], "error")
                    self.assertEqual(cell["display"], "#CYCLE!")

        # Self-referencing AGGREGATE with option 0/2 (ignore nested) must still raise #CYCLE!
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp) / "self.dhwb", create=True)) as book:
            book.mutate({
                "action": "edit",
                "operation_id": "self",
                "expected_state": book.state(),
                "cells": [{"row": 1, "col": 1, "source": "=AGGREGATE(9,2,A1:A2)"}],
            })
            cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
            self.assertEqual(cell["calculation"], "error")
            self.assertEqual(cell["display"], "#CYCLE!")

        # #LIMIT! (expired deadline) must NEVER be hidden even with option 6
        with self.assertRaises(FormulaError) as caught:
            _eval_with_custom_calc("=AGGREGATE(9, 6, B1:B3)", {"B1": 1, "B2": 2}, seconds=-1.0)
        self.assertEqual(caught.exception.code, "#LIMIT!")

    def test_validation_and_error_in_k(self):
        cells = {"B1": 10, "B2": 20, "B3": 30}
        assert_formula_error(self, "=AGGREGATE(0, 4, B1:B3)", "#VALUE!", cells)
        assert_formula_error(self, "=AGGREGATE(20, 4, B1:B3)", "#VALUE!", cells)
        assert_formula_error(self, "=AGGREGATE(9, -1, B1:B3)", "#VALUE!", cells)
        assert_formula_error(self, "=AGGREGATE(9, 8, B1:B3)", "#VALUE!", cells)
        # Missing / extra k for codes 14..19
        assert_formula_error(self, "=AGGREGATE(14, 4, B1:B3)", "#VALUE!", cells)
        assert_formula_error(self, "=AGGREGATE(14, 4, B1:B3, )", "#VALUE!", cells)
        assert_formula_error(self, "=AGGREGATE(14, 4, B1:B3, 1, 2)", "#VALUE!", cells)
        # Error in k propagates even when option=6 ignores errors in array
        assert_formula_error(self, "=AGGREGATE(14, 6, B1:B3, 1/0)", "#DIV/0!", cells)
        # 3D reference -> #VALUE!
        assert_formula_error(
            self,
            "=AGGREGATE(9, 4, Sheet1:Sheet2!B1:B2)",
            "#VALUE!",
            {("Sheet1", 1, 2): 1, ("Sheet2", 1, 2): 2},
            sheets=["Sheet1", "Sheet2"],
        )

    def test_spilled_cells_spill_refs_and_array_values_in_subtotal_aggregate_sumproduct_sumx(self):
        # Finding #6: Spilled cells & B10# in SUBTOTAL and AGGREGATE + ArrayValue in AGGREGATE
        with tempfile.TemporaryDirectory() as temp, closing(
            Workbook(Path(temp) / "agg_spill.dhwb", create=True)
        ) as book:
            book.mutate({
                "action": "edit",
                "operation_id": "spill-agg",
                "expected_state": book.state(),
                "cells": [
                    # Formulas placed above the spill anchor
                    {"row": 1, "col": 1, "source": "=SUBTOTAL(9, B10:B12)"},
                    {"row": 2, "col": 1, "source": "=AGGREGATE(9, 0, B10:B12)"},
                    {"row": 3, "col": 1, "source": "=SUBTOTAL(9, B10#)"},
                    {"row": 4, "col": 1, "source": "=AGGREGATE(9, 0, B10#)"},
                    # Spill anchors
                    {"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 100, 10)"},  # B10:B12 = 100, 110, 120
                    {"row": 10, "col": 3, "source": "=SEQUENCE(3, 1, 1, 1)"},     # C10:C12 = 1, 2, 3
                    # Formulas placed below the spill anchor
                    {"row": 15, "col": 1, "source": "=SUBTOTAL(9, B10:B12)"},
                    {"row": 16, "col": 1, "source": "=AGGREGATE(9, 0, B10:B12)"},
                    {"row": 17, "col": 1, "source": "=SUBTOTAL(9, B10#)"},
                    {"row": 18, "col": 1, "source": "=AGGREGATE(9, 0, B10#)"},
                    {"row": 19, "col": 1, "source": "=SUMPRODUCT(B10#, C10#)"},
                    {"row": 20, "col": 1, "source": "=SUMXMY2(B10#, C10#)"},
                ],
            })
            resp = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 21, "c2": 3})
            by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}
            for r in (1, 2, 3, 4, 15, 16, 17, 18):
                self.assertEqual(by_coord[(r, 1)]["value"], 330.0, f"Row {r}")
            # 100*1 + 110*2 + 120*3 = 680
            self.assertEqual(by_coord[(19, 1)]["value"], 680.0)
            # (100-1)^2 + (110-2)^2 + (120-3)^2 = 9801 + 11664 + 13689 = 35154
            self.assertEqual(by_coord[(20, 1)]["value"], 35154.0)

        # ArrayValue in AGGREGATE (while SUBTOTAL still requires references)
        self.assertEqual(eval_formula("=AGGREGATE(15, 4, {3,1,2}, 1)"), 1.0)
        self.assertEqual(eval_formula("=AGGREGATE(14, 4, {3,1,2}, 1)"), 3.0)
        self.assertEqual(eval_formula("=AGGREGATE(9, 6, {10, #DIV/0!, 20})"), 30.0)
        assert_formula_error(self, "=AGGREGATE(9, 4, {10, #DIV/0!, 20})", "#DIV/0!")
        assert_formula_error(self, "=SUBTOTAL(9, {1, 2, 3})", "#VALUE!")

        # Finding #7: ArrayValue in SUMPRODUCT and SUMX*
        self.assertEqual(eval_formula("=SUMPRODUCT({1,2,3}, {4,5,6})"), 32.0)
        self.assertEqual(eval_formula("=SUMPRODUCT(B1:B3, {4;5;6})", {"B1": 1, "B2": 2, "B3": 3}), 32.0)
        self.assertEqual(eval_formula("=SUMPRODUCT({2}, {5})"), 10.0)
        assert_formula_error(self, "=SUMPRODUCT({1,2}, {1,2,3})", "#VALUE!")
        assert_formula_error(self, "=SUMPRODUCT({0, 1}, {#DIV/0!, 2})", "#DIV/0!")

        self.assertEqual(eval_formula("=SUMX2MY2({3,4}, {1,2})"), 20.0)
        self.assertEqual(eval_formula("=SUMX2PY2({3,4}, {1,2})"), 30.0)
        self.assertEqual(eval_formula("=SUMXMY2({3,4}, {1,2})"), 8.0)
        self.assertEqual(eval_formula("=SUMXMY2(B1:B2, {1;2})", {"B1": 3, "B2": 4}), 8.0)
        assert_formula_error(self, "=SUMX2MY2({3,4}, {1,2,3})", "#N/A")
        assert_formula_error(self, "=SUMXMY2({3, #N/A}, {1, 2})", "#N/A")


if __name__ == "__main__":
    unittest.main()
