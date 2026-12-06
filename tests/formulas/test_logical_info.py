# SPDX-License-Identifier: GPL-3.0-only
"""Unit and catalog tests for Phase 1C logical, information, and SUMSQ functions."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import CELL_ERRORS, FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.registry import REGISTRY, VOLATILE_FUNCTIONS, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


load_module("fn_logical_info")

EXPECTED_FUNCTIONS = frozenset(
    {
        "FALSE",
        "TRUE",
        "IFS",
        "SWITCH",
        "XOR",
        "ERROR.TYPE",
        "ISERR",
        "ISEVEN",
        "ISFORMULA",
        "ISNONTEXT",
        "ISODD",
        "ISREF",
        "N",
        "NA",
        "SHEET",
        "SHEETS",
        "TYPE",
        "CELL",
        "SUMSQ",
    }
)


def _eval_no_current_cell(source: str, cells=None, sheets=None):
    """Evaluate a formula with Calculator.current_cell left as None."""
    store = cells or {}
    sheet_names = list(sheets) if sheets is not None else ["Sheet1"]
    sheet_map = {s.lower(): s for s in sheet_names}

    def read(target, row, col):
        return store.get((target, row, col))

    def resolve(name):
        if name.lower() not in sheet_map:
            raise FormulaError("#REF!", "Missing sheet")
        return sheet_map[name.lower()]

    calc = Calculator(
        read,
        resolve,
        seconds=2.0,
        sheet_order=lambda: [(name, name) for name in sheet_names],
    )
    body = source[1:] if source.startswith("=") else source
    return calc.deref_scalar(calc.evaluate(Parser(body).parse(), sheet_names[0]))


class LogicalInfoRegistrationTests(unittest.TestCase):
    def test_all_19_functions_registered_and_volatility(self):
        mod = load_module("fn_logical_info")
        registered = {
            name for name, spec in REGISTRY.items() if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(registered, EXPECTED_FUNCTIONS)
        self.assertEqual(len(registered), 19)
        for name in ("SHEET", "SHEETS", "CELL"):
            self.assertIn(name, VOLATILE_FUNCTIONS)
            self.assertTrue(REGISTRY[name].volatile)
        for name in EXPECTED_FUNCTIONS - {"SHEET", "SHEETS", "CELL"}:
            self.assertFalse(REGISTRY[name].volatile, f"{name} should not be volatile")

    def test_module_catalog_examples(self):
        verify_module_catalog(self, "fn_logical_info")


class LogicalFunctionsTests(unittest.TestCase):
    def test_true_and_false_functions(self):
        self.assertIs(eval_formula("=TRUE()"), True)
        self.assertIs(eval_formula("=FALSE()"), False)
        self.assertEqual(eval_formula("=TRUE()+FALSE()"), 1)
        assert_formula_error(self, "=TRUE(1)", "#NAME?")
        assert_formula_error(self, "=FALSE(0)", "#NAME?")

    def test_ifs_happy_and_lazy(self):
        self.assertEqual(eval_formula('=IFS(FALSE,"a",TRUE,"b")'), "b")
        # Lazy: stops at first truthy match and skips later conditions and unselected values
        self.assertEqual(eval_formula('=IFS(TRUE,"first",1/0,1/0)'), "first")
        self.assertEqual(eval_formula('=IFS(FALSE,1/0,2,"second",TRUE,1/0)'), "second")
        # Blank condition is falsy, nonzero numeric condition is truthy
        self.assertEqual(eval_formula('=IFS(B1,"blank",0,"zero",-5,"neg")', {}), "neg")

    def test_ifs_errors(self):
        # No match -> #N/A
        assert_formula_error(self, '=IFS(FALSE,"a",0,"b")', "#N/A")
        assert_formula_error(self, '=IFS(B1,"a")', "#N/A", {})
        # Odd argument count -> #VALUE! (even if earlier condition is TRUE)
        assert_formula_error(self, '=IFS(TRUE,"a",FALSE)', "#VALUE!")
        # Non-boolean / non-numeric condition -> #VALUE!
        assert_formula_error(self, '=IFS("TRUE","a")', "#VALUE!")
        assert_formula_error(self, '=IFS("text","a")', "#VALUE!")
        assert_formula_error(self, '=IFS(A1:A2,"a")', "#VALUE!")
        # Earlier condition error propagates
        assert_formula_error(self, '=IFS(1/0,"a",TRUE,"b")', "#DIV/0!")
        # Too few args -> #NAME?
        assert_formula_error(self, "=IFS(TRUE)", "#NAME?")

    def test_switch_happy_lazy_and_types(self):
        self.assertEqual(eval_formula('=SWITCH(2,1,"one",2,"two",3,"three")'), "two")
        self.assertEqual(eval_formula('=SWITCH(9,1,"one",2,"two","default")'), "default")
        # Case-insensitive text matching
        self.assertEqual(eval_formula('=SWITCH("Hello","WORLD",1,"hello",2,3)'), 2)
        # Distinct types: number vs text vs bool
        self.assertEqual(eval_formula('=SWITCH(1,"1","str",TRUE,"bool",1,"num","none")'), "num")
        self.assertEqual(eval_formula('=SWITCH(TRUE,1,"num","TRUE","str",TRUE,"bool")'), "bool")
        # Blank equality matches blank, 0, "", FALSE
        self.assertEqual(eval_formula('=SWITCH(B1,0,"zero","other")', {}), "zero")
        self.assertEqual(eval_formula('=SWITCH(B1,"","empty","other")', {}), "empty")
        self.assertEqual(eval_formula('=SWITCH(B1,FALSE,"f","other")', {}), "f")
        self.assertEqual(eval_formula('=SWITCH(B1,B2,"blank","other")', {}), "blank")
        # Temporal matching
        self.assertEqual(
            eval_formula('=SWITCH(DATE(2024,1,1),DATE(2024,1,2),"no",DATE(2024,1,1),"yes")'),
            "yes",
        )
        # Lazy: unmatched results and post-match candidates/default are never evaluated
        self.assertEqual(eval_formula('=SWITCH(1,1,"ok",1/0,1/0,1/0)'), "ok")
        self.assertEqual(eval_formula('=SWITCH(2,1,1/0,2,"two",1/0)'), "two")
        self.assertEqual(eval_formula('=SWITCH(3,1,1/0,2,1/0,"fallback")'), "fallback")

    def test_switch_errors(self):
        # No match and no default -> #N/A
        assert_formula_error(self, '=SWITCH(3,1,"a",2,"b")', "#N/A")
        # Expression error propagates (not matched against #DIV/0! candidate)
        assert_formula_error(self, '=SWITCH(1/0,#DIV/0!,"caught","default")', "#DIV/0!")
        # Candidate error before match propagates
        assert_formula_error(self, '=SWITCH(2,1/0,"a",2,"b")', "#DIV/0!")
        # Range as expression or candidate -> #VALUE!
        assert_formula_error(self, '=SWITCH(A1:A2,1,"a")', "#VALUE!")
        assert_formula_error(self, '=SWITCH(1,A1:A2,"a")', "#VALUE!")

    def test_xor_parity_coercion_and_errors(self):
        self.assertIs(eval_formula("=XOR(TRUE)"), True)
        self.assertIs(eval_formula("=XOR(FALSE)"), False)
        self.assertIs(eval_formula("=XOR(TRUE,FALSE)"), True)
        self.assertIs(eval_formula("=XOR(TRUE,TRUE)"), False)
        self.assertIs(eval_formula("=XOR(TRUE,TRUE,TRUE)"), True)
        self.assertIs(eval_formula("=XOR(1,0,2)"), False)
        self.assertIs(eval_formula("=XOR(1,0,0)"), True)
        # Direct TRUE/FALSE text accepted
        self.assertIs(eval_formula('=XOR("TRUE","FALSE")'), True)
        # Referenced text and blanks are skipped
        cells = {"B1": True, "B2": "TRUE", "B3": "hello", "B4": 0}
        self.assertIs(eval_formula("=XOR(B1:B5)", cells), True)
        # 3D range across sheets
        self.assertIs(
            eval_formula(
                "=XOR(Sheet1:Sheet3!A1)",
                {"Sheet1!A1": True, "Sheet2!A1": False, "Sheet3!A1": False},
                sheets=["Sheet1", "Sheet2", "Sheet3"],
            ),
            True,
        )
        # Zero eligible logical inputs -> #VALUE!
        assert_formula_error(self, "=XOR(B1:B3)", "#VALUE!", {"B1": "text", "B2": "TRUE"})
        assert_formula_error(self, "=XOR(B1)", "#VALUE!", {})
        # Direct non-boolean text -> #VALUE!
        assert_formula_error(self, '=XOR("hello")', "#VALUE!")
        # Evaluates all args so later errors propagate
        assert_formula_error(self, "=XOR(TRUE,1/0)", "#DIV/0!")
        assert_formula_error(self, "=XOR(B1:B2)", "#DIV/0!", {"B1": True, "B2": "=1/0"})


class ErrorAndTypeInspectionTests(unittest.TestCase):
    def test_error_type_all_codes_and_unmapped(self):
        self.assertEqual(eval_formula("=ERROR.TYPE(#NULL!)"), 1)
        self.assertEqual(eval_formula("=ERROR.TYPE(A1:A2 B1:B2)"), 1)
        self.assertEqual(eval_formula("=ERROR.TYPE(#DIV/0!)"), 2)
        self.assertEqual(eval_formula("=ERROR.TYPE(1/0)"), 2)
        self.assertEqual(eval_formula("=ERROR.TYPE(#VALUE!)"), 3)
        self.assertEqual(eval_formula("=ERROR.TYPE(#REF!)"), 4)
        self.assertEqual(eval_formula("=ERROR.TYPE(#NAME?)"), 5)
        self.assertEqual(eval_formula("=ERROR.TYPE(#NUM!)"), 6)
        self.assertEqual(eval_formula("=ERROR.TYPE(#N/A)"), 7)
        self.assertEqual(eval_formula("=ERROR.TYPE(NA())"), 7)
        # Unmapped cell errors -> #N/A
        assert_formula_error(self, "=ERROR.TYPE(#SPILL!)", "#N/A")
        assert_formula_error(self, "=ERROR.TYPE(#CALC!)", "#N/A")
        # Non-error values -> #N/A
        assert_formula_error(self, "=ERROR.TYPE(42)", "#N/A")
        assert_formula_error(self, '=ERROR.TYPE("err")', "#N/A")
        assert_formula_error(self, "=ERROR.TYPE(B1)", "#N/A", {})
        # Range -> #VALUE!
        assert_formula_error(self, "=ERROR.TYPE(A1:B2)", "#VALUE!")

    def test_iserr_behavior(self):
        for code in CELL_ERRORS - {"#N/A"}:
            self.assertIs(eval_formula(f"=ISERR({code})"), True, code)
        self.assertIs(eval_formula("=ISERR(1/0)"), True)
        self.assertIs(eval_formula("=ISERR(#N/A)"), False)
        self.assertIs(eval_formula("=ISERR(NA())"), False)
        self.assertIs(eval_formula("=ISERR(0)"), False)
        self.assertIs(eval_formula('=ISERR("ok")'), False)
        self.assertIs(eval_formula("=ISERR(B1)", {}), False)
        assert_formula_error(self, "=ISERR(A1:B2)", "#VALUE!")

    def test_iseven_and_isodd(self):
        # Truncation toward zero for positive and negative fractions
        self.assertIs(eval_formula("=ISEVEN(0)"), True)
        self.assertIs(eval_formula("=ISODD(0)"), False)
        self.assertIs(eval_formula("=ISEVEN(2.9)"), True)
        self.assertIs(eval_formula("=ISODD(2.9)"), False)
        self.assertIs(eval_formula("=ISEVEN(-2.9)"), True)
        self.assertIs(eval_formula("=ISODD(-2.9)"), False)
        self.assertIs(eval_formula("=ISEVEN(-1.9)"), False)
        self.assertIs(eval_formula("=ISODD(-1.9)"), True)
        self.assertIs(eval_formula("=ISODD(3.99)"), True)
        # Blank coerces to 0
        self.assertIs(eval_formula("=ISEVEN(B1)", {}), True)
        self.assertIs(eval_formula("=ISODD(B1)", {}), False)
        # Numeric text coerced
        self.assertIs(eval_formula('=ISEVEN("4.7")'), True)
        self.assertIs(eval_formula('=ISODD("-3.2")'), True)
        # Temporal serial (2024-01-01 is serial 45292 -> even; 2024-01-02 is 45293 -> odd)
        self.assertIs(eval_formula("=ISEVEN(DATE(2024,1,1))"), True)
        self.assertIs(eval_formula("=ISODD(DATE(2024,1,2))"), True)
        # Booleans MUST be rejected with #VALUE!
        assert_formula_error(self, "=ISEVEN(TRUE)", "#VALUE!")
        assert_formula_error(self, "=ISEVEN(FALSE)", "#VALUE!")
        assert_formula_error(self, "=ISODD(TRUE)", "#VALUE!")
        assert_formula_error(self, "=ISODD(FALSE)", "#VALUE!")
        assert_formula_error(self, "=ISEVEN(B1)", "#VALUE!", {"B1": True})
        assert_formula_error(self, "=ISODD(B1)", "#VALUE!", {"B1": False})
        # Non-numeric text rejected with #VALUE!
        assert_formula_error(self, '=ISEVEN("abc")', "#VALUE!")
        assert_formula_error(self, '=ISODD("TRUE")', "#VALUE!")
        assert_formula_error(self, '=ISEVEN("")', "#VALUE!")
        # Errors propagate
        assert_formula_error(self, "=ISEVEN(1/0)", "#DIV/0!")
        assert_formula_error(self, "=ISODD(NA())", "#N/A")

    def test_isformula(self):
        cells = {
            "B1": "=1+2",
            "B2": "=1/0",
            "B3": 42,
            "B4": "hello",
            "B5": True,
            "B6": {"source": "=1+1", "kind": "text", "value": "=1+1", "style": {}},
            "Sheet2!A1": "=SUM(1,2)",
        }
        self.assertIs(eval_formula("=ISFORMULA(B1)", cells, sheets=["Sheet1", "Sheet2"]), True)
        # Formula evaluating to an error is still a formula
        self.assertIs(eval_formula("=ISFORMULA(B2)", cells, sheets=["Sheet1", "Sheet2"]), True)
        # 1x1 range and single-cell intersection work
        self.assertIs(eval_formula("=ISFORMULA(B1:B1)", cells), True)
        self.assertIs(eval_formula("=ISFORMULA(A1:C1 B1:B3)", cells), True)
        # Cross-sheet formula
        self.assertIs(eval_formula("=ISFORMULA(Sheet2!A1)", cells, sheets=["Sheet1", "Sheet2"]), True)
        # Non-formulas and blanks return False
        self.assertIs(eval_formula("=ISFORMULA(B3)", cells), False)
        self.assertIs(eval_formula("=ISFORMULA(B4)", cells), False)
        self.assertIs(eval_formula("=ISFORMULA(B5)", cells), False)
        self.assertIs(eval_formula("=ISFORMULA(B6)", cells), False)
        self.assertIs(eval_formula("=ISFORMULA(C9)", cells), False)
        # Non-references and multi-cell ranges -> #VALUE!
        assert_formula_error(self, "=ISFORMULA(42)", "#VALUE!", cells)
        assert_formula_error(self, '=ISFORMULA("B1")', "#VALUE!", cells)
        assert_formula_error(self, "=ISFORMULA(B1+1)", "#VALUE!", cells)
        assert_formula_error(self, "=ISFORMULA(B1:B2)", "#VALUE!", cells)
        assert_formula_error(self, "=ISFORMULA(NoSheet!A1)", "#REF!", cells)

    def test_isnontext(self):
        self.assertIs(eval_formula('=ISNONTEXT("hello")'), False)
        self.assertIs(eval_formula('=ISNONTEXT("")'), False)
        self.assertIs(eval_formula("=ISNONTEXT(B1)", {"B1": "abc"}), False)
        self.assertIs(eval_formula("=ISNONTEXT(B1)", {}), True)
        self.assertIs(eval_formula("=ISNONTEXT(123)"), True)
        self.assertIs(eval_formula("=ISNONTEXT(TRUE)"), True)
        self.assertIs(eval_formula("=ISNONTEXT(DATE(2024,1,1))"), True)
        self.assertIs(eval_formula("=ISNONTEXT(1/0)"), True)
        self.assertIs(eval_formula("=ISNONTEXT(NA())"), True)
        assert_formula_error(self, "=ISNONTEXT(A1:B2)", "#VALUE!")

    def test_isref(self):
        cells = {"B1": "=1/0", "B2": "=#REF!"}
        # Valid refs / ranges / unions / intersections / 3D refs -> True (even when cells hold errors)
        self.assertIs(eval_formula("=ISREF(B1)", cells), True)
        self.assertIs(eval_formula("=ISREF(B2)", cells), True)
        self.assertIs(eval_formula("=ISREF(B1:C3)", cells), True)
        self.assertIs(eval_formula("=ISREF(A:C)", cells), True)
        self.assertIs(eval_formula("=ISREF(1:5)", cells), True)
        self.assertIs(eval_formula("=ISREF((A1:B2, C3:D4))", cells), True)
        self.assertIs(eval_formula("=ISREF(A1:C3 B2:D4)", cells), True)
        self.assertIs(
            eval_formula("=ISREF(Sheet1:Sheet3!A1)", sheets=["Sheet1", "Sheet2", "Sheet3"]),
            True,
        )
        # Dynamic expression returning RangeValue / ReferenceValue
        self.assertIs(eval_formula("=ISREF(IF(TRUE, A1:B2, 1))"), True)
        self.assertIs(eval_formula("=ISREF(IF(TRUE, (A1, B2), 1))"), True)
        self.assertIs(eval_formula("=ISREF(IF(FALSE, A1:B2, 1))"), False)
        # Disjoint intersection, invalid sheet, errors, literals, arithmetic -> False
        self.assertIs(eval_formula("=ISREF(A1:A2 B1:B2)"), False)
        self.assertIs(eval_formula("=ISREF(NoSheet!A1)"), False)
        self.assertIs(eval_formula("=ISREF(Sheet1:Missing!A1)"), False)
        self.assertIs(eval_formula("=ISREF(#REF!)"), False)
        self.assertIs(eval_formula("=ISREF(1/0)"), False)
        self.assertIs(eval_formula("=ISREF(42)"), False)
        self.assertIs(eval_formula('=ISREF("B1")'), False)
        self.assertIs(eval_formula("=ISREF(B1+1)", {"B1": 5}), False)

    def test_n_and_na(self):
        self.assertEqual(eval_formula("=N(7)"), 7)
        self.assertEqual(eval_formula("=N(-3.5)"), -3.5)
        self.assertEqual(eval_formula("=N(-0.0)"), 0.0)
        self.assertEqual(eval_formula("=N(TRUE)"), 1)
        self.assertEqual(eval_formula("=N(FALSE)"), 0)
        self.assertEqual(eval_formula('=N("hello")'), 0)
        self.assertEqual(eval_formula('=N("123")'), 0)
        self.assertEqual(eval_formula('=N("")'), 0)
        self.assertEqual(eval_formula("=N(B1)", {}), 0)
        self.assertEqual(eval_formula("=N(DATE(2024,1,1))"), 45292)
        assert_excel_close(self, eval_formula("=N(TIME(12,0,0))"), 0.5)
        assert_formula_error(self, "=N(1/0)", "#DIV/0!")
        assert_formula_error(self, "=N(NA())", "#N/A")
        assert_formula_error(self, "=N(A1:B2)", "#VALUE!")

        assert_formula_error(self, "=NA()", "#N/A")
        self.assertIs(eval_formula("=ISNA(NA())"), True)
        self.assertIs(eval_formula("=ISERR(NA())"), False)
        self.assertEqual(eval_formula("=ERROR.TYPE(NA())"), 7)
        self.assertEqual(eval_formula('=IFNA(NA(),"missing")'), "missing")
        assert_formula_error(self, "=NA(1)", "#NAME?")

    def test_type_codes(self):
        self.assertEqual(eval_formula("=TYPE(42)"), 1)
        self.assertEqual(eval_formula("=TYPE(-3.14)"), 1)
        self.assertEqual(eval_formula("=TYPE(DATE(2024,1,1))"), 1)
        self.assertEqual(eval_formula("=TYPE(B1)", {}), 1)
        self.assertEqual(eval_formula('=TYPE("hello")'), 2)
        self.assertEqual(eval_formula('=TYPE("")'), 2)
        self.assertEqual(eval_formula("=TYPE(TRUE)"), 4)
        self.assertEqual(eval_formula("=TYPE(FALSE)"), 4)
        self.assertEqual(eval_formula("=TYPE(1/0)"), 16)
        self.assertEqual(eval_formula("=TYPE(#N/A)"), 16)
        self.assertEqual(eval_formula("=TYPE(NA())"), 16)
        self.assertEqual(eval_formula("=TYPE(#SPILL!)"), 16)
        self.assertEqual(eval_formula("=TYPE(NoSheet!A1)"), 16)
        self.assertEqual(eval_formula("=TYPE(A1:A2 B1:B2)"), 16)
        self.assertEqual(eval_formula("=TYPE({1,2;3,4})"), 64)
        self.assertEqual(eval_formula("=TYPE(A1:B2)"), 64)
        self.assertEqual(eval_formula("=TYPE((A1, B2))"), 64)
        self.assertEqual(eval_formula("=TYPE(B1:B1)", {"B1": "text"}), 2)
        self.assertEqual(eval_formula("=TYPE(B1:B1)", {"B1": "=1/0"}), 16)


class SheetAndCellMetadataTests(unittest.TestCase):
    def test_sheet_and_sheets(self):
        sheets = ["Alpha", "Beta", "Gamma"]
        cells = {"Alpha!B1": "Beta", "Beta!A1": "=1/0"}
        # Omitted arg uses current sheet
        self.assertEqual(eval_formula("=SHEET()", cells, sheets=sheets, sheet="Alpha"), 1)
        self.assertEqual(eval_formula("=SHEET()", cells, sheets=sheets, sheet="Beta"), 2)
        self.assertEqual(eval_formula("=SHEET()", cells, sheets=sheets, sheet="Gamma"), 3)
        # Reference uses target sheet (does not dereference cell text or error)
        self.assertEqual(eval_formula("=SHEET(B1)", cells, sheets=sheets, sheet="Alpha"), 1)
        self.assertEqual(eval_formula("=SHEET(Beta!A1)", cells, sheets=sheets, sheet="Alpha"), 2)
        self.assertEqual(eval_formula("=SHEET(Gamma!A1:C5)", cells, sheets=sheets, sheet="Alpha"), 3)
        # String lookup is case-insensitive
        self.assertEqual(eval_formula('=SHEET("beta")', cells, sheets=sheets, sheet="Alpha"), 2)
        self.assertEqual(eval_formula('=SHEET("GAMMA")', cells, sheets=sheets, sheet="Alpha"), 3)
        assert_formula_error(self, '=SHEET("Missing")', "#N/A", cells, sheets=sheets, sheet="Alpha")
        assert_formula_error(self, '=SHEET("")', "#N/A", cells, sheets=sheets, sheet="Alpha")
        # Multi-sheet 3D ref and invalid types -> #VALUE!; missing sheet ref -> #REF!
        assert_formula_error(self, "=SHEET(Alpha:Gamma!A1)", "#VALUE!", cells, sheets=sheets, sheet="Alpha")
        assert_formula_error(self, "=SHEET(123)", "#VALUE!", cells, sheets=sheets, sheet="Alpha")
        assert_formula_error(self, "=SHEET(NoSheet!A1)", "#REF!", cells, sheets=sheets, sheet="Alpha")

        # SHEETS
        self.assertEqual(eval_formula("=SHEETS()", cells, sheets=sheets, sheet="Alpha"), 3)
        self.assertEqual(eval_formula("=SHEETS(A1:B2)", cells, sheets=sheets, sheet="Alpha"), 1)
        self.assertEqual(eval_formula("=SHEETS(Alpha:Gamma!A1)", cells, sheets=sheets, sheet="Alpha"), 3)
        self.assertEqual(eval_formula("=SHEETS(Gamma:Alpha!A1)", cells, sheets=sheets, sheet="Alpha"), 3)
        self.assertEqual(eval_formula("=SHEETS(Alpha:Beta!A1:C3)", cells, sheets=sheets, sheet="Alpha"), 2)
        self.assertEqual(
            eval_formula("=SHEETS((Alpha!A1, Gamma!B2))", cells, sheets=sheets, sheet="Alpha"),
            2,
        )
        self.assertEqual(
            eval_formula("=SHEETS((Alpha!A1, Alpha!B2))", cells, sheets=sheets, sheet="Alpha"),
            1,
        )
        assert_formula_error(self, '=SHEETS("Alpha")', "#VALUE!", cells, sheets=sheets, sheet="Alpha")
        assert_formula_error(self, "=SHEETS(123)", "#VALUE!", cells, sheets=sheets, sheet="Alpha")
        assert_formula_error(self, "=SHEETS(NoSheet!A1)", "#REF!", cells, sheets=sheets, sheet="Alpha")
        assert_formula_error(self, "=SHEETS(A1:A2 B1:B2)", "#NULL!", cells, sheets=sheets, sheet="Alpha")

    def test_sheet_and_sheets_in_real_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "sheets.dhwb", create=True)) as book:
                book.mutate({
                    "action": "sheet_add",
                    "operation_id": "add-2",
                    "expected_state": book.state(),
                    "name": "Summary",
                })
                book.mutate({
                    "action": "sheet_add",
                    "operation_id": "add-3",
                    "expected_state": book.state(),
                    "name": "Data 2026",
                })
                book.mutate({
                    "action": "edit",
                    "operation_id": "formulas",
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "=SHEET()"},
                        {"row": 1, "col": 2, "source": '=SHEET("summary")'},
                        {"row": 1, "col": 3, "source": "=SHEET('Data 2026'!B3)"},
                        {"row": 1, "col": 4, "source": "=SHEETS()"},
                        {"row": 1, "col": 5, "source": "=SHEETS('Sheet1:Data 2026'!A1)"},
                        {"row": 1, "col": 6, "source": "=CELL(\"address\",'Data 2026'!B3)"},
                    ],
                })
                vals = [
                    cell["value"]
                    for cell in book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 6})["cells"]
                ]
                self.assertEqual(vals, [1, 2, 3, 3, 3, "'Data 2026'!$B$3"])

    def test_cell_supported_and_unsupported_types(self):
        sheets = ["Sheet1", "Sheet2", "Sales Q1"]
        cells = {
            "B2": 42,
            "B3": "hello",
            "B4": "",
            "B5": True,
            "B6": "=1/0",
            "B7": Temporal("2024-01-01", "date"),
        }
        # address, col, row
        self.assertEqual(eval_formula('=CELL("address",B2)', cells, sheets=sheets), "$B$2")
        self.assertEqual(eval_formula('=CELL("ADDRESS",B2:D5)', cells, sheets=sheets), "$B$2")
        self.assertEqual(eval_formula('=CELL("address",Sheet2!C4)', cells, sheets=sheets), "Sheet2!$C$4")
        self.assertEqual(
            eval_formula('=CELL("address",\'Sales Q1\'!AA10)', cells, sheets=sheets),
            "'Sales Q1'!$AA$10",
        )
        self.assertEqual(eval_formula('=CELL("col",B2:D5)', cells, sheets=sheets), 2)
        self.assertEqual(eval_formula('=CELL("row",B2:D5)', cells, sheets=sheets), 2)
        # Omitted reference uses current_cell
        self.assertEqual(eval_formula('=CELL("address")', cells, cell=(3, 4)), "$D$3")
        self.assertEqual(eval_formula('=CELL("row")', cells, cell=(3, 4)), 3)
        self.assertEqual(eval_formula('=CELL("col")', cells, cell=(3, 4)), 4)
        # contents
        self.assertEqual(eval_formula('=CELL("contents",B2)', cells), 42)
        self.assertEqual(eval_formula('=CELL("contents",B3)', cells), "hello")
        self.assertIs(eval_formula('=CELL("contents",B5)', cells), True)
        self.assertEqual(eval_formula('=CELL("contents",C9)', cells), 0)  # blank -> 0
        assert_formula_error(self, '=CELL("contents",B6)', "#DIV/0!", cells)
        # type
        self.assertEqual(eval_formula('=CELL("type",C9)', cells), "b")
        self.assertEqual(eval_formula('=CELL("type",B3)', cells), "l")
        self.assertEqual(eval_formula('=CELL("type",B4)', cells), "l")  # empty text is label
        self.assertEqual(eval_formula('=CELL("type",B2)', cells), "v")
        self.assertEqual(eval_formula('=CELL("type",B5)', cells), "v")
        self.assertEqual(eval_formula('=CELL("type",B6)', cells), "v")  # ordinary error -> "v"
        self.assertEqual(eval_formula('=CELL("type",B7)', cells), "v")  # Temporal -> "v"

        # Unsupported UI/OS-only info_types -> #VALUE!
        for bad in ("width", "filename", "protect", "prefix", "format", "color", "parentheses"):
            assert_formula_error(self, f'=CELL("{bad}",B2)', "#VALUE!", cells)
        assert_formula_error(self, '=CELL("bogus",B2)', "#VALUE!", cells)
        assert_formula_error(self, "=CELL(123,B2)", "#VALUE!", cells)
        assert_formula_error(self, '=CELL("row",42)', "#VALUE!", cells)
        # Omitted ref when current_cell is unavailable -> #VALUE!
        with self.assertRaises(FormulaError) as caught:
            _eval_no_current_cell('=CELL("address")')
        self.assertEqual(caught.exception.code, "#VALUE!")


class SumSqTests(unittest.TestCase):
    def test_sumsq_scalars_ranges_and_coercion(self):
        self.assertEqual(eval_formula("=SUMSQ(3,4)"), 25)
        self.assertEqual(eval_formula("=SUMSQ(-3,4,0)"), 25)
        self.assertEqual(eval_formula("=SUMSQ(TRUE,FALSE)"), 1)
        self.assertEqual(eval_formula('=SUMSQ("3","4")'), 25)
        # Referenced text, bool, and blanks are ignored
        cells = {"B1": 2, "B2": -3, "B3": "10", "B4": True, "B5": "text"}
        self.assertEqual(eval_formula("=SUMSQ(B1:B6)", cells), 13)
        self.assertEqual(eval_formula("=SUMSQ(B1:B2, 5)", cells), 38)
        # Empty / text-only range -> 0
        self.assertEqual(eval_formula("=SUMSQ(B3:B6)", cells), 0)
        # Union and 3D range
        self.assertEqual(eval_formula("=SUMSQ((B1, B2))", cells), 13)
        self.assertEqual(
            eval_formula(
                "=SUMSQ(Sheet1:Sheet3!A1)",
                {"Sheet1!A1": 1, "Sheet2!A1": 2, "Sheet3!A1": 3},
                sheets=["Sheet1", "Sheet2", "Sheet3"],
            ),
            14,
        )
        # Temporal serial
        self.assertEqual(eval_formula("=SUMSQ(DATE(1900,1,2))"), 4)

    def test_sumsq_errors_and_overflow(self):
        assert_formula_error(self, '=SUMSQ("abc")', "#VALUE!")
        assert_formula_error(self, "=SUMSQ(1, 1/0)", "#DIV/0!")
        assert_formula_error(self, "=SUMSQ(B1:B2)", "#N/A", {"B1": 3, "B2": "=NA()"})
        # Square overflow -> #NUM!
        assert_formula_error(self, "=SUMSQ(1e200)", "#NUM!")
        # Running total overflow -> #NUM!
        assert_formula_error(self, "=SUMSQ(1e154,1e154,1e154,1e154)", "#NUM!")


class CycleAndLimitPropagationTests(unittest.TestCase):
    def test_cycle_never_caught(self):
        cycle_cells = {"A1": "=B1", "B1": "=A1"}
        for formula in (
            "=ERROR.TYPE(A1)",
            "=ISERR(A1)",
            "=ISNONTEXT(A1)",
            "=TYPE(A1)",
            '=CELL("type",A1)',
            "=ISREF(IF(A1,B1,C1))",
        ):
            assert_formula_error(self, formula, "#CYCLE!", cycle_cells, cell=(5, 5))

    def test_limit_never_caught(self):
        for formula in (
            "=ERROR.TYPE(1/0)",
            "=ISERR(1/0)",
            "=ISNONTEXT(1/0)",
            "=TYPE(1/0)",
            '=CELL("type",B1)',
            "=ISREF(B1)",
        ):
            assert_formula_error(self, formula, "#LIMIT!", {"B1": 1}, seconds=-1.0)


if __name__ == "__main__":
    unittest.main()
