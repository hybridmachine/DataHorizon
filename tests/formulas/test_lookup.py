# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive tests for Phase 3B lookup & reference functions (fn_lookup)."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.registry import (
    NATIVE_TO_ODS,
    ODS_TO_NATIVE,
    REGISTRY,
    get_function,
    has_dynamic_precedents,
    is_volatile,
    load_module,
)
from datahorizon.interchange import xlsx_export, xlsx_preview
from datahorizon.ods import ods_export, ods_preview
from datahorizon.temporal import Temporal
from formulas.helpers import assert_formula_error, eval_formula, verify_module_catalog


load_module("fn_lookup")


def _eval_no_scan(source, cells=None, *, sheet="Sheet1", cell=(1, 1)):
    """Evaluate a formula using a plain scan=None Calculator to exercise dense fallback paths."""
    store = {}
    for (r, c), raw in (cells or {}).items():
        if isinstance(raw, dict):
            store[(r, c)] = raw
        elif raw is None:
            store[(r, c)] = {"source": "", "kind": "null", "value": None}
        elif type(raw) is bool:
            store[(r, c)] = {"source": "TRUE" if raw else "FALSE", "kind": "boolean", "value": raw}
        elif type(raw) in (int, float):
            store[(r, c)] = {"source": str(raw), "kind": "number", "value": raw}
        elif isinstance(raw, str) and raw.startswith("="):
            store[(r, c)] = {"source": raw, "kind": "formula", "value": None}
        else:
            store[(r, c)] = {"source": str(raw), "kind": "text", "value": raw}

    calc = Calculator(lambda s, r, c: store.get((r, c)), lambda s: s, seconds=2.0)
    tree = Parser(source[1:] if source.startswith("=") else source).parse()
    calc.current_cell = (sheet, cell[0], cell[1])
    result = calc.deref_scalar(calc.evaluate(tree, sheet))
    if isinstance(result, list):
        raise FormulaError("#VALUE!", "Range cannot be a scalar result")
    return result


class LookupCatalogAndMetadataTests(unittest.TestCase):
    def test_module_catalog_examples_pass_exact_workbook(self):
        verify_module_catalog(self, "fn_lookup")

    def test_module_catalog_examples_roundtrip_xlsx_and_ods(self):
        load_module("fn_lookup")
        expected = {"CHOOSE", "HLOOKUP", "INDIRECT", "LOOKUP", "OFFSET", "VLOOKUP", "XMATCH", "XLOOKUP", "MATCH", "INDEX"}
        self.assertLessEqual(expected, set(REGISTRY))
        specs = [REGISTRY[name] for name in sorted(expected)]
        with tempfile.TemporaryDirectory() as temp:
            for index, spec in enumerate(sorted(specs, key=lambda s: s.name)):
                example = spec.examples[0]
                with closing(Workbook(Path(temp) / f"{index}.dhwb", create=True)) as book:
                    book.mutate({
                        "action": "edit",
                        "operation_id": "seed",
                        "expected_state": book.state(),
                        "cells": [*example.get("inputs", []), {"row": 1, "col": 1, "source": example["formula"]}],
                    })
                    snapshot = book.read("Sheet1", {"r2": 4, "c2": 4})
                    for export, preview in ((xlsx_export, xlsx_preview), (ods_export, ods_preview)):
                        data = preview({
                            "file_base64": export(snapshot, {"mode": "formulas"})["file_base64"],
                            "mode": "formulas",
                        })
                        self.assertTrue(data["can_import"], f"{spec.name} ({export.__name__}): {data['issues']}")
                        with closing(Workbook(Path(temp) / f"{index}_{export.__name__}.dhwb", create=True)) as imported:
                            imported.mutate({
                                "action": "edit",
                                "operation_id": "import",
                                "expected_state": imported.state(),
                                "cells": data["cells"],
                            })
                            cell = imported.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                            self.assertEqual(cell["calculation"], "current", spec.name)
                            self.assertEqual(cell["value"], example["result"], spec.name)

    def test_registry_flags_and_interchange_names(self):
        self.assertTrue(is_volatile("OFFSET"))
        self.assertTrue(has_dynamic_precedents("OFFSET"))
        self.assertTrue(is_volatile("INDIRECT"))
        self.assertTrue(has_dynamic_precedents("INDIRECT"))
        for name in ("VLOOKUP", "HLOOKUP", "LOOKUP", "CHOOSE", "XMATCH", "XLOOKUP", "MATCH", "INDEX"):
            self.assertFalse(is_volatile(name), name)
            self.assertFalse(has_dynamic_precedents(name), name)
        xmatch = get_function("XMATCH")
        self.assertEqual(xmatch.xlfn, "_xlfn.")
        self.assertEqual(xmatch.ods_name, "COM.MICROSOFT.XMATCH")
        self.assertEqual(NATIVE_TO_ODS["XMATCH"], "COM.MICROSOFT.XMATCH")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.XMATCH"], "XMATCH")
        xlookup = get_function("XLOOKUP")
        self.assertEqual(xlookup.xlfn, "_xlfn.")
        self.assertEqual(xlookup.ods_name, "COM.MICROSOFT.XLOOKUP")


class VLookupTests(unittest.TestCase):
    def test_exact_match_types_wildcards_blanks_and_laziness(self):
        cells = {
            "A1": "00123", "B1": "id",
            "A2": 123, "B2": "num",
            "A3": True, "B3": "bool",
            "A4": "Apple", "B4": "first_a",
            "A5": "Apricot", "B5": "second_a",
            "A6": "a*b?c~d", "B6": "special",
            "A7": "BlankRet",
            "A8": "EmptyStrRet", "B8": "",
            "A9": Temporal("2024-05-01", "date"), "B9": "mayday",
            "A10": "=1/0", "B10": "err_row",
        }
        self.assertEqual(eval_formula('=VLOOKUP("00123", A1:B10, 2, FALSE)', cells), "id")
        self.assertEqual(eval_formula('=VLOOKUP(123, A1:B10, 2, 0)', cells), "num")
        self.assertEqual(eval_formula('=VLOOKUP(TRUE, A1:B10, 2, FALSE)', cells), "bool")
        self.assertEqual(eval_formula('=VLOOKUP("apple", A1:B10, 2, FALSE)', cells), "first_a")
        self.assertEqual(eval_formula('=VLOOKUP("ap*", A1:B10, 2, FALSE)', cells), "first_a")
        self.assertEqual(eval_formula('=VLOOKUP("ap?icot", A1:B10, 2, FALSE)', cells), "second_a")
        self.assertEqual(eval_formula('=VLOOKUP("a~*b~?c~~d", A1:B10, 2, FALSE)', cells), "special")
        self.assertEqual(eval_formula('=VLOOKUP("BlankRet", A1:B10, 2, FALSE)', cells), 0)
        self.assertEqual(eval_formula('=VLOOKUP("EmptyStrRet", A1:B10, 2, FALSE)', cells), "")
        self.assertEqual(eval_formula('=VLOOKUP(DATE(2024,5,1), A1:B10, 2, FALSE)', cells), "mayday")
        # Error before match propagates; match before error succeeds cleanly.
        assert_formula_error(self, '=VLOOKUP("missing", A1:B10, 2, FALSE)', "#DIV/0!", cells)
        # Non-matched return cell error is never evaluated.
        cells_lazy = {"A1": "ok", "B1": 10, "A2": "bad", "B2": "=1/0"}
        self.assertEqual(eval_formula('=VLOOKUP("ok", A1:B2, 2, FALSE)', cells_lazy), 10)
        assert_formula_error(self, '=VLOOKUP("bad", A1:B2, 2, FALSE)', "#DIV/0!", cells_lazy)
        # Missing without prior error -> #N/A.
        assert_formula_error(self, '=VLOOKUP("nope", A1:B9, 2, FALSE)', "#N/A", cells)
        # Wildcards never match numbers.
        assert_formula_error(self, '=VLOOKUP("12*", A2:B2, 2, FALSE)', "#N/A", cells)

    def test_approximate_match_sorted_and_type_distinct(self):
        cells = {
            "A1": "Header", "B1": "Label",
            "A2": 10, "B2": "ten",
            "A3": 20, "B3": "twenty_1",
            "A4": 20, "B4": "twenty_2",
            "A5": 30, "B5": "thirty",
        }
        self.assertEqual(eval_formula("=VLOOKUP(25, A1:B5, 2)", cells), "twenty_2")
        self.assertEqual(eval_formula("=VLOOKUP(20, A1:B5, 2, TRUE)", cells), "twenty_2")
        self.assertEqual(eval_formula("=VLOOKUP(10, A1:B5, 2, 1)", cells), "ten")
        self.assertEqual(eval_formula("=VLOOKUP(100, A1:B5, 2)", cells), "thirty")
        assert_formula_error(self, "=VLOOKUP(5, A1:B5, 2)", "#N/A", cells)
        # Text approximate lookup skips numeric rows.
        text_tbl = {"A1": "alpha", "B1": 1, "A2": "gamma", "B2": 2, "A3": "omega", "B3": 3}
        self.assertEqual(eval_formula('=VLOOKUP("beta", A1:B3, 2, TRUE)', text_tbl), 1)
        self.assertEqual(eval_formula('=VLOOKUP("GAMMA", A1:B3, 2, TRUE)', text_tbl), 2)
        assert_formula_error(self, '=VLOOKUP("aaa", A1:B3, 2, TRUE)', "#N/A", text_tbl)
        # Bool approximate lookup never cross-matches numbers.
        assert_formula_error(self, "=VLOOKUP(TRUE, A2:B5, 2, TRUE)", "#N/A", cells)
        bool_tbl = {"A1": False, "B1": "F", "A2": True, "B2": "T"}
        self.assertEqual(eval_formula("=VLOOKUP(TRUE, A1:B2, 2, TRUE)", bool_tbl), "T")
        # Whole-column sparse lookup works cleanly.
        self.assertEqual(eval_formula("=VLOOKUP(25, A:B, 2, TRUE)", cells), "twenty_2")

    def test_vlookup_column_index_and_argument_errors(self):
        cells = {"A1": 1, "B1": "x", "C1": "y"}
        self.assertEqual(eval_formula("=VLOOKUP(1, A1:C1, 2.9, FALSE)", cells), "x")
        assert_formula_error(self, "=VLOOKUP(1, A1:C1, 0, FALSE)", "#VALUE!", cells)
        assert_formula_error(self, "=VLOOKUP(1, A1:C1, -1, FALSE)", "#VALUE!", cells)
        assert_formula_error(self, "=VLOOKUP(1, A1:C1, 4, FALSE)", "#REF!", cells)
        assert_formula_error(self, "=VLOOKUP(1, A1:C1, 1e300, FALSE)", "#REF!", cells)
        assert_formula_error(self, '=VLOOKUP(1, A1:C1, 2, "maybe")', "#VALUE!", cells)


class HLookupTests(unittest.TestCase):
    def test_exact_and_approximate_horizontal_lookup(self):
        cells = {
            "A1": 10, "B1": 20, "C1": 30,
            "A2": "low", "B2": "mid", "C2": "high",
            "A3": "Alpha", "B3": "Beta", "C3": "",
        }
        self.assertEqual(eval_formula("=HLOOKUP(20, A1:C3, 2, FALSE)", cells), "mid")
        self.assertEqual(eval_formula("=HLOOKUP(25, A1:C3, 2)", cells), "mid")
        self.assertEqual(eval_formula("=HLOOKUP(30, A1:C3, 3, FALSE)", cells), "")
        self.assertEqual(eval_formula("=HLOOKUP(10, A1:C4, 4, FALSE)", cells), 0)
        self.assertEqual(eval_formula('=HLOOKUP("b?ta", A3:C3, 1, FALSE)', cells), "Beta")
        assert_formula_error(self, "=HLOOKUP(5, A1:C3, 2, TRUE)", "#N/A", cells)
        assert_formula_error(self, "=HLOOKUP(10, A1:C3, 0, FALSE)", "#VALUE!", cells)
        assert_formula_error(self, "=HLOOKUP(10, A1:C3, 4, FALSE)", "#REF!", cells)


class LookupFunctionTests(unittest.TestCase):
    def test_vector_form_orientations(self):
        cells = {
            "A1": 10, "A2": 20, "A3": 30,
            "B1": "Low", "B2": "Mid", "B3": "High",
            "D1": "R1", "E1": "R2", "F1": "R3",
        }
        self.assertEqual(eval_formula("=LOOKUP(25, A1:A3, B1:B3)", cells), "Mid")
        self.assertEqual(eval_formula("=LOOKUP(30, A1:A3, B1:B3)", cells), "High")
        self.assertEqual(eval_formula("=LOOKUP(100, A1:A3, B1:B3)", cells), "High")
        # Column lookup vector paired with row result vector of same length.
        self.assertEqual(eval_formula("=LOOKUP(20, A1:A3, D1:F1)", cells), "R2")
        assert_formula_error(self, "=LOOKUP(5, A1:A3, B1:B3)", "#N/A", cells)
        assert_formula_error(self, "=LOOKUP(20, A1:A3, B1:B2)", "#VALUE!", cells)
        assert_formula_error(self, "=LOOKUP(20, A1:B3, B1:B3)", "#VALUE!", cells)

    def test_array_form_tall_square_and_wide(self):
        tall = {
            "A1": 1, "B1": "x", "C1": "one",
            "A2": 5, "B2": "y", "C2": "five",
            "A3": 10, "B3": "z", "C3": "ten",
            "A4": 20, "B4": "w", "C4": "twenty",
        }
        # Tall (4x3): searches col 1, returns last col.
        self.assertEqual(eval_formula("=LOOKUP(7, A1:C4)", tall), "five")
        # Square (3x3): height == width -> searches col 1, returns last col.
        self.assertEqual(eval_formula("=LOOKUP(10, A1:C3)", tall), "ten")
        # Wide (2x3): width > height -> searches top row, returns bottom row.
        wide = {
            "A1": 10, "B1": 20, "C1": 30,
            "A2": "first", "B2": "second", "C2": "third",
        }
        self.assertEqual(eval_formula("=LOOKUP(25, A1:C2)", wide), "second")
        self.assertEqual(eval_formula("=LOOKUP(5, A1:A4)", tall), 5)
        assert_formula_error(self, "=LOOKUP(0, A1:C4)", "#N/A", tall)


class OffsetTests(unittest.TestCase):
    def test_offset_single_cell_ranges_and_colon(self):
        cells = {
            "A1": 1, "B1": 2, "C1": 3,
            "A2": 4, "B2": 5, "C2": 6,
            "A3": 7, "B3": 8, "C3": 9,
        }
        self.assertEqual(eval_formula("=OFFSET(A1, 1, 2)", cells), 6)
        self.assertEqual(eval_formula("=OFFSET(C3, -2, -1)", cells), 2)
        self.assertEqual(eval_formula("=OFFSET(A1, 1.9, 1.9)", cells), 5)
        self.assertEqual(eval_formula("=SUM(OFFSET(A1, 1, 0, 2, 2))", cells), 24)  # A2:B3 = 4+5+7+8
        # Default height/width inherit from reference rectangle.
        self.assertEqual(eval_formula("=SUM(OFFSET(A1:B2, 1, 1))", cells), 28)  # B2:C3 = 5+6+8+9
        # Dynamic `:` range operator with OFFSET.
        self.assertEqual(eval_formula("=SUM(A1:OFFSET(A1, 2, 1))", cells), 27)  # A1:B3 = 1+2+4+5+7+8
        self.assertEqual(eval_formula("=SUM(OFFSET(A1, 1, 1):C3)", cells), 28)  # B2:C3
        self.assertTrue(eval_formula("=ISREF(OFFSET(A1, 1, 0))", cells))
        # Cross-sheet OFFSET.
        multi = {"Other!B2": 10, "Other!B3": 20}
        self.assertEqual(eval_formula("=SUM(OFFSET(Other!A1, 1, 1, 2, 1))", multi, sheets=["Sheet1", "Other"]), 30)

    def test_offset_errors(self):
        assert_formula_error(self, "=OFFSET(A1, -1, 0)", "#REF!")
        assert_formula_error(self, "=OFFSET(A1, 0, -1)", "#REF!")
        assert_formula_error(self, "=OFFSET(A1, 1048576, 0)", "#REF!")
        assert_formula_error(self, "=OFFSET(A1, 0, 16384)", "#REF!")
        assert_formula_error(self, "=OFFSET(A1, 0, 0, 0, 1)", "#VALUE!")
        assert_formula_error(self, "=OFFSET(A1, 0, 0, -2, 1)", "#VALUE!")
        assert_formula_error(self, "=OFFSET(A1, 0, 0, 1, 0)", "#VALUE!")
        assert_formula_error(self, "=OFFSET((A1:A2, B1:B2), 0, 0)", "#VALUE!")
        # Multi-cell OFFSET in scalar context raises #VALUE!.
        assert_formula_error(self, "=OFFSET(A1, 0, 0, 2, 1)", "#VALUE!")


class IndirectTests(unittest.TestCase):
    def test_indirect_a1_single_range_sheets_and_whole_axis(self):
        cells = {
            "A1": 10, "A2": 20, "A3": 30,
            "B1": 4, "B2": 5,
            "My Sheet!C3": 7, "My Sheet!D4": 8,
            "Bob's!A1": 99,
        }
        sheets = ["Sheet1", "My Sheet", "Bob's"]
        self.assertEqual(eval_formula('=INDIRECT("A2")', cells, sheets=sheets), 20)
        self.assertEqual(eval_formula('=INDIRECT("$B$2")', cells, sheets=sheets), 5)
        self.assertEqual(eval_formula('=SUM(INDIRECT("A1:A3"))', cells, sheets=sheets), 60)
        self.assertEqual(eval_formula('=SUM(INDIRECT("A:A"))', cells, sheets=sheets), 60)
        self.assertEqual(eval_formula('=SUM(INDIRECT("1:2"))', cells, sheets=sheets), 39)
        self.assertEqual(eval_formula('=SUM(INDIRECT("\'My Sheet\'!C3:D4"))', cells, sheets=sheets), 15)
        self.assertEqual(eval_formula('=INDIRECT("\'Bob\'\'s\'!A1")', cells, sheets=sheets), 99)
        self.assertEqual(eval_formula('=SUM(A1:INDIRECT("B2"))', cells, sheets=sheets), 39)
        self.assertTrue(eval_formula('=ISREF(INDIRECT("A1"))', cells, sheets=sheets))

    def test_indirect_r1c1_absolute_and_relative(self):
        cells = {
            "A1": 1, "B1": 2, "C1": 3,
            "A2": 4, "B2": 5, "C2": 6,
            "A3": 7, "B3": 8, "C3": 9,
            "My Sheet!C2": 50,
        }
        sheets = ["Sheet1", "My Sheet"]
        self.assertEqual(eval_formula('=INDIRECT("R2C3", FALSE)', cells, sheets=sheets), 6)
        self.assertEqual(eval_formula('=INDIRECT("r1c2", 0)', cells, sheets=sheets), 2)
        # Relative to current_cell = (2, 3) -> C2: R[1]C[-1] is (3, 2) -> B3 = 8!
        self.assertEqual(eval_formula('=INDIRECT("R[1]C[-1]", FALSE)', cells, sheets=sheets, cell=(2, 3)), 8)
        # Same row, 1 col left: RC[-1] from C2 -> B2 = 5!
        self.assertEqual(eval_formula('=INDIRECT("RC[-1]", FALSE)', cells, sheets=sheets, cell=(2, 3)), 5)
        # Relative range from A1 (1, 1): R[0]C[1]:R[2]C[1] -> B1:B3 = 2+5+8 = 15!
        self.assertEqual(eval_formula('=SUM(INDIRECT("R[0]C[1]:R[2]C[1]", FALSE))', cells, sheets=sheets, cell=(1, 1)), 15)
        # Absolute R1C1 range
        self.assertEqual(eval_formula('=SUM(INDIRECT("R2C2:R3C3", FALSE))', cells, sheets=sheets), 28)
        # Whole row and column in R1C1
        self.assertEqual(eval_formula('=SUM(INDIRECT("R2", FALSE))', cells, sheets=sheets), 15)
        self.assertEqual(eval_formula('=SUM(INDIRECT("C1:C2", FALSE))', cells, sheets=sheets), 27)
        self.assertEqual(eval_formula('=INDIRECT("\'My Sheet\'!R2C3", FALSE)', cells, sheets=sheets), 50)

    def test_indirect_errors(self):
        assert_formula_error(self, '=INDIRECT("")', "#REF!")
        assert_formula_error(self, '=INDIRECT("not_a_ref")', "#REF!")
        assert_formula_error(self, '=INDIRECT("A0")', "#REF!")
        assert_formula_error(self, '=INDIRECT("XFE1")', "#REF!")
        assert_formula_error(self, '=INDIRECT("A1048577")', "#REF!")
        assert_formula_error(self, '=INDIRECT("MissingSheet!A1")', "#REF!")
        assert_formula_error(self, '=INDIRECT("Sheet1:Sheet2!A1")', "#REF!", sheets=["Sheet1", "Sheet2"])
        assert_formula_error(self, '=INDIRECT("Sheet1!A1:Sheet2!B2")', "#REF!", sheets=["Sheet1", "Sheet2"])
        assert_formula_error(self, '=INDIRECT("A1", FALSE)', "#REF!")
        assert_formula_error(self, '=INDIRECT("R0C1", FALSE)', "#REF!")
        assert_formula_error(self, '=INDIRECT("R[-5]C1", FALSE)', "#REF!", cell=(1, 1))
        assert_formula_error(self, "=INDIRECT(123)", "#REF!")
        assert_formula_error(self, "=INDIRECT(B1)", "#REF!")


class ChooseTests(unittest.TestCase):
    def test_choose_lazy_evaluation_and_reference_preservation(self):
        cells = {
            "A1": 1, "A2": 2, "A3": 3,
            "B1": 10, "B2": 20, "B3": 30,
        }
        self.assertEqual(eval_formula('=CHOOSE(1, "a", 1/0)', cells), "a")
        self.assertEqual(eval_formula('=CHOOSE(2, 1/0, "b")', cells), "b")
        self.assertEqual(eval_formula('=CHOOSE(2.9, "a", "b", "c")', cells), "b")
        self.assertEqual(eval_formula('=CHOOSE("2", "a", "b")', cells), "b")
        self.assertEqual(eval_formula('=CHOOSE(TRUE, "a", "b")', cells), "a")
        self.assertEqual(eval_formula("=CHOOSE(2, 10, , 30)", cells), 0)
        # Lazy cycle avoidance on unselected branch!
        self.assertEqual(eval_formula("=CHOOSE(1, 99, D1)", {"D1": "=D1"}), 99)
        # Reference preservation for range-aware functions and `:` operator.
        self.assertEqual(eval_formula("=SUM(CHOOSE(2, A1:A3, B1:B3))", cells), 60)
        self.assertEqual(eval_formula("=SUM(A1:CHOOSE(2, A2, B2))", cells), 33)  # A1:B2 = 1+2+10+20
        self.assertTrue(eval_formula("=ISREF(CHOOSE(1, A1, 42))", cells))
        self.assertFalse(eval_formula("=ISREF(CHOOSE(2, A1, 42))", cells))

    def test_choose_errors(self):
        assert_formula_error(self, '=CHOOSE(0, "a", "b")', "#VALUE!")
        assert_formula_error(self, '=CHOOSE(3, "a", "b")', "#VALUE!")
        assert_formula_error(self, '=CHOOSE(-1, "a", "b")', "#VALUE!")
        assert_formula_error(self, '=CHOOSE(FALSE, "a", "b")', "#VALUE!")
        assert_formula_error(self, '=CHOOSE(1/0, "a", "b")', "#DIV/0!")
        assert_formula_error(self, '=CHOOSE(2, "a", 1/0)', "#DIV/0!")


class XMatchAndXLookupTests(unittest.TestCase):
    def test_xmatch_all_match_and_search_modes(self):
        unsorted = {"A1": 30, "A2": 10, "A3": 50, "A4": 30, "A5": 20}
        # Exact forward & reverse
        self.assertEqual(eval_formula("=XMATCH(30, A1:A5)", unsorted), 1)
        self.assertEqual(eval_formula("=XMATCH(30, A1:A5, 0, -1)", unsorted), 4)
        # Next smaller (-1) on unsorted data (ties pick first in scan direction)
        self.assertEqual(eval_formula("=XMATCH(35, A1:A5, -1, 1)", unsorted), 1)
        self.assertEqual(eval_formula("=XMATCH(35, A1:A5, -1, -1)", unsorted), 4)
        self.assertEqual(eval_formula("=XMATCH(25, A1:A5, -1)", unsorted), 5)
        assert_formula_error(self, "=XMATCH(5, A1:A5, -1)", "#N/A", unsorted)
        # Next larger (1) on unsorted data
        self.assertEqual(eval_formula("=XMATCH(25, A1:A5, 1, 1)", unsorted), 1)
        self.assertEqual(eval_formula("=XMATCH(25, A1:A5, 1, -1)", unsorted), 4)
        assert_formula_error(self, "=XMATCH(60, A1:A5, 1)", "#N/A", unsorted)
        # Wildcard mode (2) forward & reverse
        words = {"A1": "alpha", "A2": "beta", "A3": "apricot", "A4": "a*b", "A5": 123}
        self.assertEqual(eval_formula('=XMATCH("a*", A1:A5, 2, 1)', words), 1)
        self.assertEqual(eval_formula('=XMATCH("a*", A1:A5, 2, -1)', words), 4)
        self.assertEqual(eval_formula('=XMATCH("a~*b", A1:A5, 2)', words), 4)
        # Exact mode (0) treats * literally!
        self.assertEqual(eval_formula('=XMATCH("a*b", A1:A5, 0)', words), 4)
        assert_formula_error(self, '=XMATCH("a*", A1:A5, 0)', "#N/A", words)
        # Ascending binary search (search_mode=2), including trailing blanks
        asc = {"A1": 10, "A2": 20, "A3": 30, "A4": 40}
        self.assertEqual(eval_formula("=XMATCH(30, A1:A10, 0, 2)", asc), 3)
        self.assertEqual(eval_formula("=XMATCH(25, A1:A10, -1, 2)", asc), 2)
        self.assertEqual(eval_formula("=XMATCH(25, A1:A10, 1, 2)", asc), 3)
        assert_formula_error(self, "=XMATCH(25, A1:A10, 0, 2)", "#N/A", asc)
        assert_formula_error(self, "=XMATCH(5, A1:A10, -1, 2)", "#N/A", asc)
        assert_formula_error(self, "=XMATCH(50, A1:A10, 1, 2)", "#N/A", asc)
        # Descending binary search (search_mode=-2), including trailing blanks
        desc = {"A1": 40, "A2": 30, "A3": 20, "A4": 10}
        self.assertEqual(eval_formula("=XMATCH(30, A1:A10, 0, -2)", desc), 2)
        self.assertEqual(eval_formula("=XMATCH(25, A1:A10, -1, -2)", desc), 3)
        self.assertEqual(eval_formula("=XMATCH(25, A1:A10, 1, -2)", desc), 2)
        assert_formula_error(self, "=XMATCH(5, A1:A10, -1, -2)", "#N/A", desc)
        assert_formula_error(self, "=XMATCH(50, A1:A10, 1, -2)", "#N/A", desc)
        # Omitted optional arg
        self.assertEqual(eval_formula("=XMATCH(20, A1:A4, , 2)", asc), 2)

    def test_xlookup_full_parity_modes_omitted_args_and_fallback(self):
        cells = {
            "A1": 10, "B1": "ten_1",
            "A2": 20, "B2": "twenty",
            "A3": 10, "B3": "ten_2",
            "A4": "apple", "B4": "fruit_1",
            "A5": "apricot", "B5": "fruit_2",
        }
        # Omitted if_not_found with match_mode and search_mode
        self.assertEqual(eval_formula("=XLOOKUP(10, A1:A5, B1:B5, , , -1)", cells), "ten_2")
        self.assertEqual(eval_formula("=XLOOKUP(15, A1:A5, B1:B5, , -1, 1)", cells), "ten_1")
        self.assertEqual(eval_formula("=XLOOKUP(15, A1:A5, B1:B5, , -1, -1)", cells), "ten_2")
        self.assertEqual(eval_formula("=XLOOKUP(15, A1:A5, B1:B5, , 1)", cells), "twenty")
        self.assertEqual(eval_formula('=XLOOKUP("ap*", A1:A5, B1:B5, , 2, 1)', cells), "fruit_1")
        self.assertEqual(eval_formula('=XLOOKUP("ap*", A1:A5, B1:B5, , 2, -1)', cells), "fruit_2")
        # Binary search ascending & descending
        asc = {"A1": 10, "B1": "a", "A2": 20, "B2": "b", "A3": 30, "B3": "c"}
        self.assertEqual(eval_formula("=XLOOKUP(25, A1:A3, B1:B3, \"none\", -1, 2)", asc), "b")
        self.assertEqual(eval_formula("=XLOOKUP(25, A1:A3, B1:B3, \"none\", 1, 2)", asc), "c")
        self.assertEqual(eval_formula("=XLOOKUP(25, A1:A3, B1:B3, \"none\", 0, 2)", asc), "none")
        desc = {"A1": 30, "B1": "c", "A2": 20, "B2": "b", "A3": 10, "B3": "a"}
        self.assertEqual(eval_formula("=XLOOKUP(25, A1:A3, B1:B3, , -1, -2)", desc), "b")
        self.assertEqual(eval_formula("=XLOOKUP(25, A1:A3, B1:B3, , 1, -2)", desc), "c")
        # Lazy if_not_found + blank fallback -> 0, empty string stays ""
        self.assertEqual(eval_formula("=XLOOKUP(10, A1:A3, B1:B3, 1/0)", asc), "a")
        self.assertEqual(eval_formula("=XLOOKUP(99, A1:A3, B1:B3, D1)", asc), 0)
        self.assertEqual(eval_formula('=XLOOKUP(99, A1:A3, B1:B3, "")', asc), "")
        # Dense scan=None reverse search path
        self.assertEqual(_eval_no_scan("=XLOOKUP(10, A1:A3, B1:B3, , 0, -1)", {(1, 1): 10, (1, 2): "x", (3, 1): 10, (3, 2): "y"}), "y")
        self.assertEqual(_eval_no_scan("=XLOOKUP(D1, A1:A3, B1:B3, , 0, -1)", {(1, 1): 10, (1, 2): "x", (2, 2): "blank_mid", (3, 2): "blank_end"}), "blank_end")
        # Invalid mode combinations
        assert_formula_error(self, '=XLOOKUP("a*", A1:A5, B1:B5, , 2, 2)', "#VALUE!", cells)
        assert_formula_error(self, '=XLOOKUP("a*", A1:A5, B1:B5, , 2, -2)', "#VALUE!", cells)
        assert_formula_error(self, "=XLOOKUP(10, A1:A5, B1:B5, , 3)", "#VALUE!", cells)
        assert_formula_error(self, "=XLOOKUP(10, A1:A5, B1:B5, , 0, 0)", "#VALUE!", cells)
        assert_formula_error(self, "=XMATCH(10, A1:A5, 2, 2)", "#VALUE!", cells)


class MatchUpgradeTests(unittest.TestCase):
    def test_match_ascending_exact_wildcard_and_descending(self):
        asc = {"A1": 10, "A2": 20, "A3": 20, "A4": 30}
        # Default omitted match_type=1
        self.assertEqual(eval_formula("=MATCH(25, A1:A4)", asc), 3)
        self.assertEqual(eval_formula("=MATCH(20, A1:A4)", asc), 3)
        self.assertEqual(eval_formula("=MATCH(20, A1:A4, )", asc), 3)
        self.assertEqual(eval_formula("=MATCH(25, A1:A4, 1)", asc), 3)
        assert_formula_error(self, "=MATCH(5, A1:A4)", "#N/A", asc)
        # Descending match_type=-1
        desc = {"A1": 30, "A2": 20, "A3": 20, "A4": 10}
        self.assertEqual(eval_formula("=MATCH(25, A1:A4, -1)", desc), 1)
        self.assertEqual(eval_formula("=MATCH(20, A1:A4, -1)", desc), 3)
        self.assertEqual(eval_formula("=MATCH(5, A1:A4, -1)", desc), 4)
        assert_formula_error(self, "=MATCH(50, A1:A4, -1)", "#N/A", desc)
        # Exact match_type=0 with wildcards
        words = {"A1": "Pen", "A2": "Pencil", "A3": "a*b", "A4": ""}
        self.assertEqual(eval_formula('=MATCH("pen*", A1:A4, 0)', words), 1)
        self.assertEqual(eval_formula('=MATCH("pen???", A1:A4, 0)', words), 2)
        self.assertEqual(eval_formula('=MATCH("a~*b", A1:A4, 0)', words), 3)
        self.assertEqual(eval_formula('=MATCH("", A1:A4, 0)', words), 4)
        # Horizontal vector
        row_vec = {"A1": 10, "B1": 20, "C1": 30}
        self.assertEqual(eval_formula("=MATCH(25, A1:C1)", row_vec), 2)
        assert_formula_error(self, "=MATCH(10, A1:B2, 0)", "#VALUE!", asc)


class IndexUpgradeTests(unittest.TestCase):
    def test_index_single_cell_slices_colon_and_multi_area(self):
        cells = {
            "A1": 1, "B1": 2, "C1": 3,
            "A2": 4, "B2": 5, "C2": 6,
            "A3": 7, "B3": 8, "C3": 9,
            "E1": 100, "F1": 200,
            "E2": 300, "F2": 400,
        }
        # Single cell selection
        self.assertEqual(eval_formula("=INDEX(A1:C3, 2, 3)", cells), 6)
        self.assertEqual(eval_formula("=INDEX(A1:A3, 2)", cells), 4)
        self.assertEqual(eval_formula("=INDEX(A1:C1, 2)", cells), 2)
        # Whole column / whole row via 0 or omitted
        self.assertEqual(eval_formula("=SUM(INDEX(A1:C3, 0, 2))", cells), 15)  # B1:B3 = 2+5+8
        self.assertEqual(eval_formula("=SUM(INDEX(A1:C3, , 2))", cells), 15)
        self.assertEqual(eval_formula("=SUM(INDEX(A1:C3, 2, 0))", cells), 15)  # A2:C2 = 4+5+6
        self.assertEqual(eval_formula("=SUM(INDEX(A1:C3, 2, ))", cells), 15)
        self.assertEqual(eval_formula("=SUM(INDEX(A1:C3, 2))", cells), 15)
        self.assertEqual(eval_formula("=SUM(INDEX(A1:C3, 0, 0))", cells), 45)
        # Dynamic `:` range operator with INDEX
        self.assertEqual(eval_formula("=SUM(A1:INDEX(A1:A3, 2))", cells), 5)  # A1:A2 = 1+4
        self.assertEqual(eval_formula("=SUM(A1:INDEX(A1:C3, 2, 2))", cells), 12)  # A1:B2 = 1+2+4+5
        self.assertTrue(eval_formula("=ISREF(INDEX(A1:C3, 2, 2))", cells))
        # Multi-area union via area_num
        self.assertEqual(eval_formula("=INDEX((A1:B2, E1:F2), 2, 1, 2)", cells), 300)
        self.assertEqual(eval_formula("=INDEX((A1:B2, E1:F2), 1, 2, 1)", cells), 2)
        self.assertEqual(eval_formula("=INDEX((A1:B2, E1:F2), 1, 2)", cells), 2)
        self.assertEqual(eval_formula("=SUM(INDEX((A1:B2, E1:F2), 0, 2, 2))", cells), 600)  # F1:F2
        # Composed with OFFSET / INDIRECT
        self.assertEqual(eval_formula("=INDEX(OFFSET(A1, 1, 1, 2, 2), 2, 2)", cells), 9)
        self.assertEqual(eval_formula('=INDEX(INDIRECT("E1:F2"), 2, 2)', cells), 400)

    def test_index_errors(self):
        cells = {"A1": 1, "B1": 2, "A2": 3, "B2": 4}
        assert_formula_error(self, "=INDEX(A1:B2, 3, 1)", "#REF!", cells)
        assert_formula_error(self, "=INDEX(A1:B2, 1, 3)", "#REF!", cells)
        assert_formula_error(self, "=INDEX(A1:B2, -1, 1)", "#VALUE!", cells)
        assert_formula_error(self, "=INDEX(A1:B2, 1, -1)", "#VALUE!", cells)
        assert_formula_error(self, "=INDEX((A1:A2, B1:B2), 1, 1, 3)", "#REF!", cells)
        assert_formula_error(self, "=INDEX((A1:A2, B1:B2), 1, 1, 0)", "#VALUE!", cells)
        # Multi-cell slice in scalar context raises #VALUE!
        assert_formula_error(self, "=INDEX(A1:B2, 0, 1)", "#VALUE!", cells)
        assert_formula_error(self, "=INDEX(A1:B2, 1)", "#VALUE!", cells)
        # Cycle on self-reference
        assert_formula_error(self, "=INDEX(A1, 1)", "#CYCLE!", {"A1": "=INDEX(A1, 1)"})


if __name__ == "__main__":
    unittest.main()
