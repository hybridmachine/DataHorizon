# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Excel Database worksheet functions (DAVERAGE..DVARP)."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.registry import CATALOG, REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


load_module("fn_database")

ALL_DATABASE_FUNCTIONS = (
    "DAVERAGE",
    "DCOUNT",
    "DCOUNTA",
    "DGET",
    "DMAX",
    "DMIN",
    "DPRODUCT",
    "DSTDEV",
    "DSTDEVP",
    "DSUM",
    "DVAR",
    "DVARP",
)


def _orchard_cells():
    """Classic Excel documentation orchard database (A1:E7)."""
    return {
        "A1": "Tree", "B1": "Height", "C1": "Age", "D1": "Yield", "E1": "Profit",
        "A2": "Apple",  "B2": 18, "C2": 20, "D2": 14, "E2": 105,
        "A3": "Pear",   "B3": 12, "C3": 12, "D3": 10, "E3": 96,
        "A4": "Cherry", "B4": 13, "C4": 14, "D4": 9,  "E4": 105,
        "A5": "Apple",  "B5": 14, "C5": 15, "D5": 10, "E5": 75,
        "A6": "Pear",   "B6": 9,  "C6": 8,  "D6": 8,  "E6": 76.8,
        "A7": "Apple",  "B7": 8,  "C7": 9,  "D7": 6,  "E7": 45,
    }


class DatabaseCatalogTests(unittest.TestCase):
    def test_all_12_registered_and_catalog_examples_pass(self):
        for name in ALL_DATABASE_FUNCTIONS:
            self.assertIn(name, REGISTRY)
            self.assertEqual(REGISTRY[name].category, "Database")
            self.assertTrue(REGISTRY[name].dynamic_precedents)
            self.assertTrue(REGISTRY[name].takes_refs)
            self.assertFalse(REGISTRY[name].array_lifting)
        verify_module_catalog(self, "fn_database")

    def test_catalog_examples_exact_assert_equal_through_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            for idx, name in enumerate(ALL_DATABASE_FUNCTIONS):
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
                        self.assertEqual(cell["calculation"], "current", example["formula"])
                        self.assertEqual(cell["value"], example["result"], example["formula"])


class DatabaseCoreSemanticsTests(unittest.TestCase):
    def test_orchard_all_12_functions(self):
        cells = _orchard_cells()
        # Criteria G1:H3: (Tree="Apple" AND Height>10) OR (Tree="Pear")
        # Matches: Row2 (Apple,18,20,14,105), Row3 (Pear,12,12,10,96),
        #          Row5 (Apple,14,15,10,75), Row6 (Pear,9,8,8,76.8)
        cells.update({
            "G1": "Tree", "H1": "Height",
            "G2": "Apple", "H2": ">10",
            "G3": "Pear",
        })
        # Matched Yield values: [14, 10, 10, 8] -> sum=42, avg=10.5, min=8, max=14, prod=11200
        # Deviations from 10.5: [3.5, -0.5, -0.5, -2.5] -> sum_sq = 12.25 + 0.25 + 0.25 + 6.25 = 19.0
        # var_s = 19/3, var_p = 19/4 = 4.75
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",G1:H3)', cells), 42)
        self.assertEqual(eval_formula('=DAVERAGE(A1:E7,"Yield",G1:H3)', cells), 10.5)
        self.assertEqual(eval_formula('=DCOUNT(A1:E7,"Yield",G1:H3)', cells), 4)
        self.assertEqual(eval_formula('=DCOUNTA(A1:E7,"Tree",G1:H3)', cells), 4)
        self.assertEqual(eval_formula('=DMAX(A1:E7,"Yield",G1:H3)', cells), 14)
        self.assertEqual(eval_formula('=DMIN(A1:E7,"Yield",G1:H3)', cells), 8)
        self.assertEqual(eval_formula('=DPRODUCT(A1:E7,"Yield",G1:H3)', cells), 11200)
        assert_excel_close(self, eval_formula('=DVAR(A1:E7,"Yield",G1:H3)', cells), 19.0 / 3.0)
        assert_excel_close(self, eval_formula('=DVARP(A1:E7,"Yield",G1:H3)', cells), 4.75)
        assert_excel_close(self, eval_formula('=DSTDEV(A1:E7,"Yield",G1:H3)', cells), (19.0 / 3.0) ** 0.5)
        assert_excel_close(self, eval_formula('=DSTDEVP(A1:E7,"Yield",G1:H3)', cells), 4.75 ** 0.5)

        # Unique criteria for DGET: Cherry -> Yield = 9
        cells.update({"J1": "Tree", "J2": "Cherry"})
        self.assertEqual(eval_formula('=DGET(A1:E7,"Yield",J1:J2)', cells), 9)
        self.assertEqual(eval_formula('=DGET(A1:E7,"Tree",J1:J2)', cells), "Cherry")

    def test_field_resolution_modes_and_errors(self):
        cells = _orchard_cells()
        cells.update({"G1": "Tree", "G2": "Apple", "I1": "profit", "I2": 4, "I3": ""})
        # Case-insensitive string header
        self.assertEqual(eval_formula('=DSUM(A1:E7,"yield",G1:G2)', cells), 30)
        self.assertEqual(eval_formula('=DSUM(A1:E7,"YIELD",G1:G2)', cells), 30)
        # 1-based column index & fractional truncation
        self.assertEqual(eval_formula('=DSUM(A1:E7,4,G1:G2)', cells), 30)
        self.assertEqual(eval_formula('=DSUM(A1:E7,4.9,G1:G2)', cells), 30)
        # Cell references supplying field
        self.assertEqual(eval_formula('=DSUM(A1:E7,I1,G1:G2)', cells), 225)
        self.assertEqual(eval_formula('=DSUM(A1:E7,I2,G1:G2)', cells), 30)

        # Invalid fields -> #VALUE!
        for bad_field in ('"Unknown"', '""', "0", "-1", "6", "TRUE", "FALSE", "I3", "Z99", '"4"'):
            with self.subTest(bad_field=bad_field):
                assert_formula_error(self, f"=DSUM(A1:E7,{bad_field},G1:G2)", "#VALUE!", cells)

        # Duplicate headers & blank header reachable by numeric index
        dup_cells = {
            "A1": "Item", "B1": "Val", "C1": "Val",
            "A2": "X", "B2": 10, "C2": 100, "D2": 1000,
            "A3": "X", "B3": 20, "C3": 200, "D3": 2000,
            "F1": "Item", "F2": "X",
        }
        self.assertEqual(eval_formula('=DSUM(A1:D3,"Val",F1:F2)', dup_cells), 30)
        self.assertEqual(eval_formula('=DSUM(A1:D3,3,F1:F2)', dup_cells), 300)
        self.assertEqual(eval_formula('=DSUM(A1:D3,4,F1:F2)', dup_cells), 3000)

        # Numeric column header matched by string
        num_hdr = {
            "A1": "Item", "B1": 2024,
            "A2": "A", "B2": 5,
            "A3": "A", "B3": 7,
            "D1": "Item", "D2": "A",
        }
        self.assertEqual(eval_formula('=DSUM(A1:B3,"2024",D1:D2)', num_hdr), 12)

    def test_omitted_field_for_dcount_and_dcounta_only(self):
        cells = {
            "A1": "Tree", "B1": "Yield",
            "A2": "Apple", "B2": 10,
            "A3": "Apple", "B3": "N/A",
            "A4": "Apple",  # blank Yield
            "A5": "Pear",  "B5": 15,
            "D1": "Tree", "D2": "Apple",
        }
        # Omitted field counts ALL matching records regardless of field contents
        self.assertEqual(eval_formula("=DCOUNT(A1:B5, , D1:D2)", cells), 3)
        self.assertEqual(eval_formula("=DCOUNTA(A1:B5, , D1:D2)", cells), 3)
        # Explicit field distinguishes numeric vs non-blank
        self.assertEqual(eval_formula('=DCOUNT(A1:B5, "Yield", D1:D2)', cells), 1)
        self.assertEqual(eval_formula('=DCOUNTA(A1:B5, "Yield", D1:D2)', cells), 2)

        # All other 10 functions reject omitted field with #VALUE!
        for fn in (
            "DAVERAGE", "DGET", "DMAX", "DMIN", "DPRODUCT",
            "DSTDEV", "DSTDEVP", "DSUM", "DVAR", "DVARP",
        ):
            with self.subTest(fn=fn):
                assert_formula_error(self, f"={fn}(A1:B5, , D1:D2)", "#VALUE!", cells)

    def test_dget_zero_one_many_blank_and_error(self):
        cells = {
            "A1": "Key", "B1": "Val",
            "A2": "One", "B2": 42,
            "A3": "Dup", "B3": "=1/0",
            "A4": "Dup", "B4": 99,
            "A5": "Blank",  # B5 blank
            "A6": "Err", "B6": "=1/0",
            "A7": "Bool", "B7": True,
            "A8": "Date", "B8": Temporal("2024-06-15", "date"),
            "A9": "EmptyText", "B9": "",
            "D1": "Key",
        }
        # 0 matches -> #VALUE!
        cells["D2"] = "Missing"
        assert_formula_error(self, '=DGET(A1:B9,"Val",D1:D2)', "#VALUE!", cells)

        # >1 matches -> #NUM! (even when first matching row's field has #DIV/0!)
        cells["D2"] = "Dup"
        assert_formula_error(self, '=DGET(A1:B9,"Val",D1:D2)', "#NUM!", cells)

        # 1 match -> exact values
        cells["D2"] = "One"
        self.assertEqual(eval_formula('=DGET(A1:B9,"Val",D1:D2)', cells), 42)
        cells["D2"] = "Blank"
        self.assertEqual(eval_formula('=DGET(A1:B9,"Val",D1:D2)', cells), 0)
        cells["D2"] = "Err"
        assert_formula_error(self, '=DGET(A1:B9,"Val",D1:D2)', "#DIV/0!", cells)
        cells["D2"] = "Bool"
        self.assertIs(eval_formula('=DGET(A1:B9,"Val",D1:D2)', cells), True)
        cells["D2"] = "Date"
        self.assertEqual(eval_formula('=DGET(A1:B9,"Val",D1:D2)', cells), Temporal("2024-06-15", "date"))
        cells["D2"] = "EmptyText"
        self.assertEqual(eval_formula('=DGET(A1:B9,"Val",D1:D2)', cells), "")


class DatabaseCriteriaSemanticsTests(unittest.TestCase):
    def test_text_prefix_exact_wildcards_and_escapes(self):
        cells = {
            "A1": "Name", "B1": "Val",
            "A2": "App",         "B2": 1,
            "A3": "Apple",       "B3": 2,
            "A4": "Apples",      "B4": 4,
            "A5": "Lemon",       "B5": 8,
            "A6": "*star",       "B6": 16,
            "A7": "*",           "B7": 32,
            "A8": "",            "B8": 64,
            "B9": 128,           # A9 blank
            "D1": "Name",
        }
        # Prefix match: "App" matches App(1), Apple(2), Apples(4) -> 7
        cells["D2"] = "App"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 7)
        cells["D2"] = "app"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 7)

        def _text(s):
            return {"source": s, "kind": "text", "value": s, "style": {}}

        # Exact match: "=App" (text cell or formula returning "=App") matches ONLY App(1)
        cells["D2"] = _text("=App")
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 1)
        cells["D2"] = '="=App"'
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 1)
        cells["D2"] = _text("=apple")
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 2)

        # Wildcards: "*le" matches Apple(2) only (NOT Lemon, NOT Apples!)
        cells["D2"] = "*le"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 2)

        # Wildcards: "A?ple" matches Apple(2) only (NOT Apples!)
        cells["D2"] = "A?ple"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 2)

        # Wildcards: "App*" matches App(1), Apple(2), Apples(4) -> 7
        cells["D2"] = "App*"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 7)

        # Escaped wildcard prefix: "~*" matches "*star"(16) and "*"(32) -> 48
        cells["D2"] = "~*"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 48)

        # Escaped exact wildcard: "=~*" matches ONLY "*"(32)
        cells["D2"] = _text("=~*")
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 32)

        # Blank matching "=" matches empty string (64) and blank cell (128) -> 192
        cells["D2"] = _text("=")
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 192)

        # Non-blank matching "<>" matches rows 2..7 -> 1+2+4+8+16+32 = 63
        cells["D2"] = "<>"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 63)

        # Inequality "<>Apple" matches everything except Apple(2) -> 255 - 2 = 253
        cells["D2"] = "<>Apple"
        self.assertEqual(eval_formula('=DSUM(A1:B9,"Val",D1:D2)', cells), 253)

    def test_duplicate_criteria_headers_and_or_and_all_blank_row(self):
        cells = _orchard_cells()
        # Same header twice in criteria: Age > 10 AND Age < 16 -> Pear(12->10), Cherry(14->9), Apple(15->10)
        cells.update({
            "G1": "Age", "H1": "Age",
            "G2": ">10", "H2": "<16",
        })
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",G1:H2)', cells), 29)

        # All-blank criteria row matches EVERY record (sum of all Yield = 14+10+9+10+8+6 = 57)
        cells.update({"J1": "Tree", "J2": "Apple"})  # J3 is blank
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",J1:J3)', cells), 57)

        # Criteria cell with formula returning "" is treated as blank -> all-blank row matches all
        cells.update({"K1": "Tree", "K2": '=""'})
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",K1:K2)', cells), 57)

        # Dynamic formula field criteria
        cells.update({"L1": "Age", "L2": '=">"&M1', "M1": 14})
        # Age > 14 -> Row2 (20->14), Row5 (15->10) -> 24
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",L1:L2)', cells), 24)

    def test_blank_database_cells_do_not_match_numeric_criteria(self):
        cells = {
            "A1": "Item", "B1": "Qty",
            "A2": "A", "B2": 0,
            "A3": "B", "B3": 5,
            "A4": "C",  # B4 blank
            "A5": "D", "B5": 20,
            "D1": "Qty",
        }
        # "=0" matches ONLY A(0), NOT blank C!
        cells["D2"] = 0
        self.assertEqual(eval_formula('=DCOUNT(A1:B5, , D1:D2)', cells), 1)
        self.assertEqual(eval_formula('=DGET(A1:B5, "Item", D1:D2)', cells), "A")

        # "<10" matches A(0) and B(5), NOT blank C!
        cells["D2"] = "<10"
        self.assertEqual(eval_formula('=DCOUNT(A1:B5, , D1:D2)', cells), 2)

        # "<>5" matches A(0), C(blank), D(20) -> 3
        cells["D2"] = "<>5"
        self.assertEqual(eval_formula('=DCOUNT(A1:B5, , D1:D2)', cells), 3)

    def test_boolean_and_temporal_criteria(self):
        cells = {
            "A1": "Active", "B1": "When", "C1": "Amt",
            "A2": True,  "B2": Temporal("2024-01-10", "date"), "C2": 10,
            "A3": False, "B3": Temporal("2024-06-15", "date"), "C3": 20,
            "A4": True,  "B4": Temporal("2024-12-01", "date"), "C4": 40,
            "E1": "Active", "E2": True,
        }
        self.assertEqual(eval_formula('=DSUM(A1:C4,"Amt",E1:E2)', cells), 50)
        cells["E2"] = False
        self.assertEqual(eval_formula('=DSUM(A1:C4,"Amt",E1:E2)', cells), 20)

        # Exact Temporal criterion
        cells.update({"F1": "When", "F2": Temporal("2024-06-15", "date")})
        self.assertEqual(eval_formula('=DSUM(A1:C4,"Amt",F1:F2)', cells), 20)

        # ISO operator criterion against Temporal column
        cells["F2"] = ">2024-03-01"
        self.assertEqual(eval_formula('=DSUM(A1:C4,"Amt",F1:F2)', cells), 60)

        # Numeric serial operator criterion against Temporal column (2024-06-15 is serial 45458)
        cells["F2"] = ">=45458"
        self.assertEqual(eval_formula('=DSUM(A1:C4,"Amt",F1:F2)', cells), 60)

    def test_computed_criteria_formulas_and_nonmatching_headers(self):
        cells = _orchard_cells()
        # Computed criterion with blank header: Yield > AVERAGE($D$2:$D$7)
        # Yields: [14, 10, 9, 10, 8, 6], avg = 57/6 = 9.5 -> matches 14, 10, 10 -> sum = 34
        cells.update({"G2": "=D2>AVERAGE($D$2:$D$7)"})
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",G1:G2)', cells), 34)

        # Computed criterion with non-matching label + combined field criterion (AND)
        cells.update({
            "H1": "Tree", "I1": "Check",
            "H2": "Apple", "I2": "=B2>10",
        })
        # Apple with Height>10 -> Row2 (14), Row5 (10) -> 24
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",H1:I2)', cells), 24)

        # Non-matching header typo with static text -> matches 0 records
        cells.update({"J1": "Tre", "J2": "Apple"})
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",J1:J2)', cells), 0)
        self.assertEqual(eval_formula('=DCOUNT(A1:E7, , J1:J2)', cells), 0)

        # Non-matching header with static boolean TRUE/FALSE
        cells.update({"K1": "Flag", "K2": True})
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",K1:K2)', cells), 57)
        cells["K2"] = False
        self.assertEqual(eval_formula('=DSUM(A1:E7,"Yield",K1:K2)', cells), 0)

        # Computed criterion formula with an error in row 2 still matches valid row 3
        err_cells = {
            "A1": "X", "B1": "Val",
            "A2": "=1/0", "B2": 100,
            "A3": 20,     "B3": 50,
            "D1": "Cond", "D2": "=A2>10",
        }
        self.assertEqual(eval_formula('=DSUM(A1:B3,"Val",D1:D2)', err_cells), 50)

        # Computed criterion matching an unstored empty row in the middle of database
        gap_cells = {
            "A1": "Item", "B1": "Val",
            "A2": "A", "B2": 10,
            # row 3 completely empty (no stored cells)
            "A4": "C", "B4": 30,
            "D2": "=ISBLANK(B2)",
        }
        self.assertEqual(eval_formula("=DCOUNT(A1:B4, , D1:D2)", gap_cells), 1)
        self.assertEqual(eval_formula('=DGET(A1:B4, "Val", D1:D2)', gap_cells), 0)

        # Error criterion (#N/A) under matching header matches #N/A cells; criteria >255 chars -> #LIMIT!
        err_crit = {
            "A1": "Status", "B1": "Val",
            "A2": "=#N/A", "B2": 7,
            "A3": "OK",    "B3": 100,
            "D1": "Status", "D2": "=#N/A",
        }
        self.assertEqual(eval_formula('=DSUM(A1:B3,"Val",D1:D2)', err_crit), 7)
        err_crit["D2"] = "a" * 256
        assert_formula_error(self, '=DSUM(A1:B3,"Val",D1:D2)', "#LIMIT!", err_crit)

        # Temporal values in target field column participate in numeric aggregates
        date_cells = {
            "A1": "Tag", "B1": "When",
            "A2": "X", "B2": Temporal("2024-01-01", "date"),  # serial 45292
            "A3": "X", "B3": Temporal("2024-01-03", "date"),  # serial 45294
            "D1": "Tag", "D2": "X",
        }
        self.assertEqual(eval_formula('=DCOUNT(A1:B3,"When",D1:D2)', date_cells), 2)
        self.assertEqual(eval_formula('=DAVERAGE(A1:B3,"When",D1:D2)', date_cells), 45293.0)
        self.assertEqual(eval_formula('=DMIN(A1:B3,"When",D1:D2)', date_cells), 45292.0)
        self.assertEqual(eval_formula('=DMAX(A1:B3,"When",D1:D2)', date_cells), 45294.0)


class DatabaseEdgeCasesAndErrorsTests(unittest.TestCase):
    def test_zero_and_single_numeric_match_behaviors(self):
        cells = {
            "A1": "Cat", "B1": "Val",
            "A2": "OnlyOne", "B2": 12,
            "A3": "TextOnly", "B3": "hello",
            "A4": "Neg", "B4": -10,
            "A5": "Neg", "B5": -3,
            "D1": "Cat", "D2": "None",
        }
        # 0 numeric matches
        self.assertEqual(eval_formula('=DSUM(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DMAX(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DMIN(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DPRODUCT(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DCOUNT(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DCOUNTA(A1:B5,"Val",D1:D2)', cells), 0)
        for fn in ("DAVERAGE", "DSTDEV", "DSTDEVP", "DVAR", "DVARP"):
            assert_formula_error(self, f'={fn}(A1:B5,"Val",D1:D2)', "#DIV/0!", cells)

        # Matching row has only text in Val -> 0 numeric matches, 1 non-blank
        cells["D2"] = "TextOnly"
        self.assertEqual(eval_formula('=DSUM(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DCOUNT(A1:B5,"Val",D1:D2)', cells), 0)
        self.assertEqual(eval_formula('=DCOUNTA(A1:B5,"Val",D1:D2)', cells), 1)
        assert_formula_error(self, '=DAVERAGE(A1:B5,"Val",D1:D2)', "#DIV/0!", cells)

        # Exactly 1 numeric match -> population stats return 0, sample stats return #DIV/0!
        cells["D2"] = "OnlyOne"
        self.assertEqual(eval_formula('=DAVERAGE(A1:B5,"Val",D1:D2)', cells), 12)
        self.assertEqual(eval_formula('=DVARP(A1:B5,"Val",D1:D2)', cells), 0.0)
        self.assertEqual(eval_formula('=DSTDEVP(A1:B5,"Val",D1:D2)', cells), 0.0)
        assert_formula_error(self, '=DVAR(A1:B5,"Val",D1:D2)', "#DIV/0!", cells)
        assert_formula_error(self, '=DSTDEV(A1:B5,"Val",D1:D2)', "#DIV/0!", cells)

        # All-negative values: DMAX/DMIN return negative (never 0)
        cells["D2"] = "Neg"
        self.assertEqual(eval_formula('=DMAX(A1:B5,"Val",D1:D2)', cells), -3)
        self.assertEqual(eval_formula('=DMIN(A1:B5,"Val",D1:D2)', cells), -10)

    def test_mixed_types_and_error_propagation(self):
        cells = {
            "A1": "Grp", "B1": "Val", "C1": "Other",
            "A2": "G1", "B2": 10,     "C2": "=1/0",   # error in unrelated col
            "A3": "G1", "B3": "123",                  # numeric text (ignored by numeric D*)
            "A4": "G1", "B4": True,                   # bool (ignored by numeric D*)
            "A5": "G1", "B5": "",                     # empty text (counted by DCOUNTA)
            "A6": "G1",                               # blank (not counted by DCOUNTA)
            "A7": "G2", "B7": "=1/0",                 # error in non-matching row
            "E1": "Grp", "E2": "G1",
        }
        # Error in C2 (unrelated) and B7 (non-matching) do NOT fail G1 queries
        self.assertEqual(eval_formula('=DSUM(A1:C7,"Val",E1:E2)', cells), 10)
        self.assertEqual(eval_formula('=DCOUNT(A1:C7,"Val",E1:E2)', cells), 1)
        self.assertEqual(eval_formula('=DCOUNTA(A1:C7,"Val",E1:E2)', cells), 4)

        # Matching row with error in target field: propagates for DSUM, ignored by DCOUNT, counted by DCOUNTA
        cells["E2"] = "G2"
        assert_formula_error(self, '=DSUM(A1:C7,"Val",E1:E2)', "#DIV/0!", cells)
        assert_formula_error(self, '=DAVERAGE(A1:C7,"Val",E1:E2)', "#DIV/0!", cells)
        self.assertEqual(eval_formula('=DCOUNT(A1:C7,"Val",E1:E2)', cells), 0)
        self.assertEqual(eval_formula('=DCOUNTA(A1:C7,"Val",E1:E2)', cells), 1)

        # #CYCLE! is NEVER masked even by DCOUNT/DCOUNTA
        cycle_cells = {
            "A1": "Grp", "B1": "Val",
            "A2": "G1", "B2": "=B2+1",
            "D1": "Grp", "D2": "G1",
        }
        assert_formula_error(self, '=DCOUNT(A1:B2,"Val",D1:D2)', "#CYCLE!", cycle_cells)
        assert_formula_error(self, '=DCOUNTA(A1:B2,"Val",D1:D2)', "#CYCLE!", cycle_cells)

    def test_welford_stability_and_overflow_and_neg_zero(self):
        cells = {
            "A1": "K", "B1": "V",
            "A2": "S", "B2": 1_000_000_001,
            "A3": "S", "B3": 1_000_000_002,
            "A4": "S", "B4": 1_000_000_003,
            "A5": "Z", "B5": -5,
            "A6": "Z", "B6": 0,
            "A7": "O", "B7": 1e308,
            "A8": "O", "B8": 1e308,
            "D1": "K", "D2": "S",
        }
        assert_excel_close(self, eval_formula('=DVAR(A1:B8,"V",D1:D2)', cells), 1.0)
        assert_excel_close(self, eval_formula('=DSTDEV(A1:B8,"V",D1:D2)', cells), 1.0)

        # Negative zero normalized to +0.0
        cells["D2"] = "Z"
        prod = eval_formula('=DPRODUCT(A1:B8,"V",D1:D2)', cells)
        self.assertEqual(prod, 0.0)
        self.assertFalse(str(prod).startswith("-"))

        # Overflow -> #NUM!
        cells["D2"] = "O"
        assert_formula_error(self, '=DSUM(A1:B8,"V",D1:D2)', "#NUM!", cells)
        assert_formula_error(self, '=DPRODUCT(A1:B8,"V",D1:D2)', "#NUM!", cells)

    def test_geometry_validation_cross_sheet_and_whole_column_sparse(self):
        cells = _orchard_cells()
        cells.update({"G1": "Tree", "G2": "Apple"})
        # Single-row database or single-row criteria -> #VALUE!
        assert_formula_error(self, '=DSUM(A1:E1,"Yield",G1:G2)', "#VALUE!", cells)
        assert_formula_error(self, '=DSUM(A1,1,G1:G2)', "#VALUE!", cells)
        assert_formula_error(self, '=DSUM(A1:E7,"Yield",G1:G1)', "#VALUE!", cells)
        assert_formula_error(self, '=DSUM(123,1,G1:G2)', "#VALUE!", cells)
        assert_formula_error(self, '=DSUM(A1:E7,"Yield",123)', "#VALUE!", cells)

        # Cross-sheet database and criteria
        multi = {
            "Data!A1": "Tree", "Data!B1": "Yield",
            "Data!A2": "Apple", "Data!B2": 10,
            "Data!A3": "Pear",  "Data!B3": 25,
            "Crit!A1": "Tree",  "Crit!A2": "Pear",
        }
        self.assertEqual(
            eval_formula('=DSUM(Data!A1:B3,"Yield",Crit!A1:A2)', multi, sheets=["Sheet1", "Data", "Crit"]),
            25,
        )

        # Whole-column sparse database A:B with matching criteria & empty-row DCOUNT
        sparse = {
            "A1": "Tree", "B1": "Yield",
            "A2": "Apple", "B2": 10,
            "A50000": "Apple", "B50000": 25,
            "D1": "Tree", "D2": "Apple",
        }
        self.assertEqual(eval_formula('=DSUM(A:B,"Yield",D1:D2)', sparse), 35)
        self.assertEqual(eval_formula('=DCOUNT(A:B,"Yield",D1:D2)', sparse), 2)
        self.assertEqual(eval_formula('=DCOUNT(A:B, , D1:D2)', sparse), 2)

        # Blank criteria on bounded range counts empty record rows for omitted-field DCOUNT
        bounded = {
            "A1": "Tree", "B1": "Yield",
            "A2": "Apple", "B2": 10,
            # rows 3..5 empty
            "D1": "Tree",  # D2 blank -> matches all 4 record rows
        }
        self.assertEqual(eval_formula("=DCOUNT(A1:B5, , D1:D2)", bounded), 4)
        self.assertEqual(eval_formula('=DCOUNT(A1:B5, "Yield", D1:D2)', bounded), 1)
        assert_formula_error(self, '=DGET(A1:B5, "Yield", D1:D2)', "#NUM!", bounded)

    def test_without_scan_fallback_matches_scan_results(self):
        store = {
            ("Sheet1", 1, 1): {"source": "Tree", "kind": "text", "value": "Tree"},
            ("Sheet1", 1, 2): {"source": "Yield", "kind": "text", "value": "Yield"},
            ("Sheet1", 2, 1): {"source": "Apple", "kind": "text", "value": "Apple"},
            ("Sheet1", 2, 2): {"source": "10", "kind": "number", "value": 10},
            ("Sheet1", 3, 1): {"source": "Pear", "kind": "text", "value": "Pear"},
            ("Sheet1", 3, 2): {"source": "20", "kind": "number", "value": 20},
            ("Sheet1", 4, 1): {"source": "Apple", "kind": "text", "value": "Apple"},
            ("Sheet1", 4, 2): {"source": "30", "kind": "number", "value": 30},
            ("Sheet1", 1, 4): {"source": "Tree", "kind": "text", "value": "Tree"},
            ("Sheet1", 2, 4): {"source": "Apple", "kind": "text", "value": "Apple"},
        }
        calc = Calculator(lambda s, r, c: store.get((s, r, c)), lambda n: n, scan=None)
        tree = Parser('DSUM(A1:B4,"Yield",D1:D2)').parse()
        self.assertEqual(calc.evaluate(tree, "Sheet1"), 40)

    def test_computed_criteria_external_cell_change_does_not_serve_stale_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "db_cache.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": "seed",
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "Val", "kind": "text"},
                        {"row": 2, "col": 1, "source": "10"},
                        {"row": 3, "col": 1, "source": "20"},
                        {"row": 2, "col": 3, "source": "=A2>E2"},
                        {"row": 2, "col": 5, "source": "5"},
                        {"row": 3, "col": 5, "source": "5"},
                        {"row": 1, "col": 4, "source": "=DSUM(A1:A3, 1, C1:C2)"},
                        {"row": 2, "col": 4, "source": "=D1*2"},
                    ],
                })
                first = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 1, "c1": 4, "r2": 2, "c2": 4})["cells"]}
                self.assertEqual(first[(1, 4)]["value"], 30.0)
                self.assertEqual(first[(2, 4)]["value"], 60.0)

                sheet_id = book.sheet("Sheet1")
                self.assertEqual(book.store.result((sheet_id, 1, 4)), (False, None))
                self.assertEqual(book.store.result((sheet_id, 2, 4)), (False, None))

                # Mutate E3 outside A1:A3 and C1:C2; DSUM and its downstream dependent must recompute.
                book.mutate({
                    "action": "edit",
                    "operation_id": "update-e3",
                    "expected_state": book.state(),
                    "cells": [{"row": 3, "col": 5, "source": "25"}],
                })
                second = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 1, "c1": 4, "r2": 2, "c2": 4})["cells"]}
                self.assertEqual(second[(1, 4)]["value"], 10.0)
                self.assertEqual(second[(2, 4)]["value"], 20.0)


if __name__ == "__main__":
    unittest.main()
