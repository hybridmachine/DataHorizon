# SPDX-License-Identifier: GPL-3.0-only
"""Unit and catalog tests for Phase 3A reference introspection and HYPERLINK functions."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.coercion import MAX_TEXT_CHARACTERS
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.refs import MAX_COLS, MAX_ROWS, ReferenceValue
from datahorizon.formulas.registry import (
    DYNAMIC_PRECEDENT_FUNCTIONS,
    REGISTRY,
    VOLATILE_FUNCTIONS,
    load_module,
)
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


load_module("fn_ref_info")

EXPECTED_FUNCTIONS = frozenset(
    {
        "ADDRESS",
        "AREAS",
        "COLUMN",
        "COLUMNS",
        "FORMULATEXT",
        "ROW",
        "ROWS",
        "HYPERLINK",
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


def _eval_with_ref_value(source: str, ref_value: ReferenceValue, cells=None):
    """Evaluate a formula where the dummy call ``MOCKREF()`` returns ``ref_value``."""
    store = cells or {}

    def read(target, row, col):
        return store.get((target, row, col))

    def resolve(name):
        if name.lower() == "sheet1":
            return "Sheet1"
        raise FormulaError("#REF!", "Missing sheet")

    class _MockRefCalc(Calculator):
        def evaluate(self, node, sheet):
            if node[0] == "call" and node[1] == "MOCKREF":
                return ref_value
            return super().evaluate(node, sheet)

    calc = _MockRefCalc(read, resolve, seconds=2.0, sheet_order=lambda: [("Sheet1", "Sheet1")])
    body = source[1:] if source.startswith("=") else source
    return calc.deref_scalar(calc.evaluate(Parser(body).parse(), "Sheet1"))


class RefInfoRegistrationTests(unittest.TestCase):
    def test_all_8_functions_registered_and_metadata(self):
        mod = load_module("fn_ref_info")
        registered = {
            name for name, spec in REGISTRY.items() if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(registered, EXPECTED_FUNCTIONS)
        self.assertEqual(len(registered), 8)

        ref_taking = {"AREAS", "COLUMN", "COLUMNS", "FORMULATEXT", "ROW", "ROWS"}
        for name in EXPECTED_FUNCTIONS:
            spec = REGISTRY[name]
            self.assertFalse(spec.volatile, f"{name} should not be volatile")
            self.assertNotIn(name, VOLATILE_FUNCTIONS)
            self.assertFalse(spec.dynamic_precedents, f"{name} should not have dynamic precedents")
            self.assertNotIn(name, DYNAMIC_PRECEDENT_FUNCTIONS)
            self.assertEqual(spec.takes_refs, name in ref_taking, f"{name} takes_refs mismatch")
            self.assertEqual(spec.xlfn, "_xlfn." if name == "FORMULATEXT" else None)

    def test_module_catalog_examples(self):
        verify_module_catalog(self, "fn_ref_info")


class AddressFunctionTests(unittest.TestCase):
    def test_a1_modes(self):
        self.assertEqual(eval_formula("=ADDRESS(2, 3)"), "$C$2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1)"), "$C$2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 2)"), "C$2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 3)"), "$C2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 4)"), "C2")
        self.assertEqual(eval_formula("=ADDRESS(1, 1)"), "$A$1")
        self.assertEqual(eval_formula(f"=ADDRESS({MAX_ROWS}, {MAX_COLS})"), "$XFD$1048576")

    def test_r1c1_modes(self):
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1, FALSE)"), "R2C3")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 2, FALSE)"), "R2C[3]")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 3, FALSE)"), "R[2]C3")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 4, FALSE)"), "R[2]C[3]")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1, 0)"), "R2C3")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1, 2)"), "$C$2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1, B1)"), "R2C3")

    def test_omitted_and_coerced_arguments(self):
        self.assertEqual(eval_formula("=ADDRESS(2, 3, , FALSE)"), "R2C3")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, , , "Sheet2")'), "Sheet2!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 4, , "Sheet2")'), "Sheet2!C2")
        self.assertEqual(eval_formula("=ADDRESS(2.9, 3.8, 4.7)"), "C2")
        self.assertEqual(eval_formula('=ADDRESS("2", "3", "4", "FALSE")'), "R[2]C[3]")
        self.assertEqual(eval_formula("=ADDRESS(TRUE, TRUE)"), "$A$1")

    def test_sheet_text_quoting(self):
        # Unquoted simple identifiers
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Sheet2")'), "Sheet2!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Data_2026")'), "Data_2026!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "XFE1")'), "XFE1!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Revenue")'), "Revenue!$C$2")
        # Empty / blank sheet_text omits '!'
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "")'), "$C$2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1, TRUE, B1)"), "$C$2")
        # Quoted sheet names: spaces, apostrophes, special chars, digits, keywords, A1/R1C1-like
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Q1 Sales")'), "'Q1 Sales'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Bob\'s Sheet")'), "'Bob''s Sheet'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "2026")'), "'2026'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Sheet-1")'), "'Sheet-1'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "Sheet.1")'), "'Sheet.1'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "[Book1]Sheet1")'), "'[Book1]Sheet1'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "A1")'), "'A1'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "XFD1048576")'), "'XFD1048576'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "R1C1")'), "'R1C1'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "R")'), "'R'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "C")'), "'C'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "RC")'), "'RC'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "TRUE")'), "'TRUE'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, TRUE, "FALSE")'), "'FALSE'!$C$2")
        self.assertEqual(eval_formula("=ADDRESS(2, 3, 1, TRUE, 123)"), "'123'!$C$2")
        self.assertEqual(eval_formula('=ADDRESS(2, 3, 1, FALSE, "Q1 Sales")'), "'Q1 Sales'!R2C3")

    def test_address_errors_and_limits(self):
        assert_formula_error(self, "=ADDRESS(0, 1)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(-1, 1)", "#VALUE!")
        assert_formula_error(self, f"=ADDRESS({MAX_ROWS + 1}, 1)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, 0)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, -2)", "#VALUE!")
        assert_formula_error(self, f"=ADDRESS(1, {MAX_COLS + 1})", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, 1, 0)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, 1, 5)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, 1, -1)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, 1, B1)", "#VALUE!")
        assert_formula_error(self, '=ADDRESS("bad", 1)', "#VALUE!")
        assert_formula_error(self, '=ADDRESS(1, 1, 1, "bad")', "#VALUE!")
        assert_formula_error(self, "=ADDRESS(, 1)", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1, )", "#VALUE!")
        assert_formula_error(self, "=ADDRESS(1/0, 1)", "#DIV/0!")
        assert_formula_error(self, "=ADDRESS(1, 1, 1, TRUE, 1/0)", "#DIV/0!")
        assert_formula_error(self, "=ADDRESS(1)", "#NAME?")
        assert_formula_error(self, "=ADDRESS(1, 2, 3, TRUE, \"S\", 6)", "#NAME?")
        # Exceeding MAX_TEXT_CHARACTERS raises #LIMIT!
        huge_sheet = "S" * MAX_TEXT_CHARACTERS
        assert_formula_error(
            self,
            "=ADDRESS(1, 1, 1, TRUE, B1)",
            "#LIMIT!",
            cells={"B1": huge_sheet},
        )


class AreasFunctionTests(unittest.TestCase):
    def test_areas_refs_ranges_unions_intersections(self):
        self.assertEqual(eval_formula("=AREAS(A1)"), 1)
        self.assertEqual(eval_formula("=AREAS(A1:B5)"), 1)
        self.assertEqual(eval_formula("=AREAS(A:C)"), 1)
        self.assertEqual(eval_formula("=AREAS(2:5)"), 1)
        self.assertEqual(eval_formula("=AREAS((A1:B2, C3, D4:E5))"), 3)
        self.assertEqual(eval_formula("=AREAS(((A1, B2), C3))"), 3)
        self.assertEqual(eval_formula("=AREAS((A1:B2, A1:B2))"), 2)
        self.assertEqual(eval_formula("=AREAS(A1:C3 B2:D4)"), 1)
        self.assertEqual(eval_formula("=AREAS((A1:B2, D1:E2) A1:E2)"), 2)
        self.assertEqual(eval_formula("=AREAS(Sheet2!A1:B2)", sheets=["Sheet1", "Sheet2"]), 1)
        # Does not evaluate error inside referenced cell
        self.assertEqual(eval_formula("=AREAS(B1)", cells={"B1": "=1/0"}), 1)

    def test_areas_with_reference_value(self):
        ref_val = ReferenceValue((("Sheet1", 1, 1, 2, 2), ("Sheet1", 4, 4, 5, 5)))
        self.assertEqual(_eval_with_ref_value("=AREAS(MOCKREF())", ref_val), 2)

    def test_areas_errors(self):
        assert_formula_error(self, "=AREAS(A1:B2 C3:D4)", "#NULL!")
        assert_formula_error(self, "=AREAS(42)", "#VALUE!")
        assert_formula_error(self, '=AREAS("A1")', "#VALUE!")
        assert_formula_error(self, "=AREAS(1+2)", "#VALUE!")
        assert_formula_error(self, "=AREAS({1,2})", "#VALUE!")
        assert_formula_error(self, "=AREAS(#REF!)", "#REF!")
        assert_formula_error(self, "=AREAS(Missing!A1)", "#REF!")
        assert_formula_error(self, "=AREAS(1/0)", "#DIV/0!")
        assert_formula_error(self, "=AREAS()", "#NAME?")
        assert_formula_error(self, "=AREAS(A1, B1)", "#NAME?")


class RowAndColumnTests(unittest.TestCase):
    def test_row_and_column_omitted_uses_current_cell(self):
        self.assertEqual(eval_formula("=ROW()", cell=(1, 1)), 1)
        self.assertEqual(eval_formula("=COLUMN()", cell=(1, 1)), 1)
        self.assertEqual(eval_formula("=ROW()", cell=(7, 4)), 7)
        self.assertEqual(eval_formula("=COLUMN()", cell=(7, 4)), 4)
        with self.assertRaises(FormulaError) as ctx_r:
            _eval_no_current_cell("=ROW()")
        self.assertEqual(ctx_r.exception.code, "#VALUE!")
        with self.assertRaises(FormulaError) as ctx_c:
            _eval_no_current_cell("=COLUMN()")
        self.assertEqual(ctx_c.exception.code, "#VALUE!")

    def test_row_and_column_references(self):
        self.assertEqual(eval_formula("=ROW(C5)"), 5)
        self.assertEqual(eval_formula("=COLUMN(C5)"), 3)
        self.assertEqual(eval_formula("=ROW(B3:D7)"), 3)
        self.assertEqual(eval_formula("=COLUMN(B3:D7)"), 2)
        self.assertEqual(eval_formula("=ROW(D7:B3)"), 3)
        self.assertEqual(eval_formula("=COLUMN(D7:B3)"), 2)
        self.assertEqual(eval_formula("=ROW(XFD1048576)"), MAX_ROWS)
        self.assertEqual(eval_formula("=COLUMN(XFD1048576)"), MAX_COLS)
        self.assertEqual(eval_formula("=ROW(3:8)"), 3)
        self.assertEqual(eval_formula("=COLUMN(3:8)"), 1)
        self.assertEqual(eval_formula("=ROW(C:F)"), 1)
        self.assertEqual(eval_formula("=COLUMN(C:F)"), 3)
        self.assertEqual(eval_formula("=ROW(A1:C5 B3:D6)"), 3)
        self.assertEqual(eval_formula("=COLUMN(A1:C5 B3:D6)"), 2)
        self.assertEqual(eval_formula("=ROW(Sheet2!E10:G20)", sheets=["Sheet1", "Sheet2"]), 10)
        self.assertEqual(eval_formula("=COLUMN(Sheet2!E10:G20)", sheets=["Sheet1", "Sheet2"]), 5)
        # Does not evaluate error inside referenced cell
        self.assertEqual(eval_formula("=ROW(B5)", cells={"B5": "=1/0"}), 5)
        self.assertEqual(eval_formula("=COLUMN(B5)", cells={"B5": "=1/0"}), 2)

    def test_row_and_column_reference_value(self):
        single = ReferenceValue((("Sheet1", 8, 4, 10, 6),))
        self.assertEqual(_eval_with_ref_value("=ROW(MOCKREF())", single), 8)
        self.assertEqual(_eval_with_ref_value("=COLUMN(MOCKREF())", single), 4)
        multi = ReferenceValue((("Sheet1", 1, 1, 2, 2), ("Sheet1", 4, 4, 5, 5)))
        with self.assertRaises(FormulaError) as ctx_r:
            _eval_with_ref_value("=ROW(MOCKREF())", multi)
        self.assertEqual(ctx_r.exception.code, "#VALUE!")
        with self.assertRaises(FormulaError) as ctx_c:
            _eval_with_ref_value("=COLUMN(MOCKREF())", multi)
        self.assertEqual(ctx_c.exception.code, "#VALUE!")

    def test_row_and_column_errors(self):
        assert_formula_error(self, "=ROW((A1:B2, C3:D4))", "#VALUE!")
        assert_formula_error(self, "=COLUMN((A1:B2, C3:D4))", "#VALUE!")
        assert_formula_error(self, "=ROW(Sheet1:Sheet3!B4)", "#VALUE!", sheets=["Sheet1", "Sheet2", "Sheet3"])
        assert_formula_error(self, "=COLUMN(Sheet1:Sheet3!B4)", "#VALUE!", sheets=["Sheet1", "Sheet2", "Sheet3"])
        assert_formula_error(self, "=ROW(42)", "#VALUE!")
        assert_formula_error(self, '=COLUMN("B2")', "#VALUE!")
        assert_formula_error(self, "=ROW(A1:B2 C3:D4)", "#NULL!")
        assert_formula_error(self, "=COLUMN(A1:B2 C3:D4)", "#NULL!")
        assert_formula_error(self, "=ROW(#REF!)", "#REF!")
        assert_formula_error(self, "=COLUMN(Missing!A1)", "#REF!")
        assert_formula_error(self, "=ROW(A1, B1)", "#NAME?")
        assert_formula_error(self, "=COLUMN(A1, B1)", "#NAME?")

    def test_row_and_column_in_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "rc.dhwb", create=True)) as book:
                book.mutate(
                    {
                        "action": "edit",
                        "operation_id": "rc-1",
                        "expected_state": book.state(),
                        "cells": [
                            {"row": 5, "col": 3, "source": "=ROW()"},
                            {"row": 5, "col": 4, "source": "=COLUMN()"},
                            {"row": 1, "col": 1, "source": "=C5+D5"},
                        ],
                    }
                )
                cells = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 5, "c2": 4})["cells"]}
                self.assertEqual(cells[(5, 3)]["value"], 5)
                self.assertEqual(cells[(5, 4)]["value"], 4)
                self.assertEqual(cells[(1, 1)]["value"], 9)


class RowsAndColumnsTests(unittest.TestCase):
    def test_rows_and_columns_refs_and_arrays(self):
        self.assertEqual(eval_formula("=ROWS(B2)"), 1)
        self.assertEqual(eval_formula("=COLUMNS(B2)"), 1)
        self.assertEqual(eval_formula("=ROWS(B2:D6)"), 5)
        self.assertEqual(eval_formula("=COLUMNS(B2:D6)"), 3)
        self.assertEqual(eval_formula("=ROWS(D6:B2)"), 5)
        self.assertEqual(eval_formula("=COLUMNS(D6:B2)"), 3)
        self.assertEqual(eval_formula("=ROWS(A:A)"), MAX_ROWS)
        self.assertEqual(eval_formula("=COLUMNS(B:D)"), 3)
        self.assertEqual(eval_formula("=ROWS(2:5)"), 4)
        self.assertEqual(eval_formula("=COLUMNS(1:1)"), MAX_COLS)
        self.assertEqual(eval_formula("=ROWS(A1:D5 B2:E4)"), 3)
        self.assertEqual(eval_formula("=COLUMNS(A1:D5 B2:E4)"), 3)
        self.assertEqual(eval_formula("=ROWS(Sheet2!A1:C4)", sheets=["Sheet1", "Sheet2"]), 4)
        self.assertEqual(eval_formula("=COLUMNS(Sheet2!A1:C4)", sheets=["Sheet1", "Sheet2"]), 3)
        # Array literals
        self.assertEqual(eval_formula("=ROWS({1,2,3;4,5,6})"), 2)
        self.assertEqual(eval_formula("=COLUMNS({1,2,3;4,5,6})"), 3)
        self.assertEqual(eval_formula("=ROWS({1,#DIV/0!})"), 1)
        self.assertEqual(eval_formula("=COLUMNS({1,#DIV/0!})"), 2)
        # Does not evaluate error cells
        self.assertEqual(eval_formula("=ROWS(B1:B4)", cells={"B2": "=1/0"}), 4)
        self.assertEqual(eval_formula("=COLUMNS(B1:E1)", cells={"C1": "=1/0"}), 4)

    def test_rows_and_columns_reference_value(self):
        single = ReferenceValue((("Sheet1", 2, 3, 6, 8),))
        self.assertEqual(_eval_with_ref_value("=ROWS(MOCKREF())", single), 5)
        self.assertEqual(_eval_with_ref_value("=COLUMNS(MOCKREF())", single), 6)
        multi = ReferenceValue((("Sheet1", 1, 1, 2, 2), ("Sheet1", 4, 4, 5, 5)))
        with self.assertRaises(FormulaError) as ctx_r:
            _eval_with_ref_value("=ROWS(MOCKREF())", multi)
        self.assertEqual(ctx_r.exception.code, "#VALUE!")
        with self.assertRaises(FormulaError) as ctx_c:
            _eval_with_ref_value("=COLUMNS(MOCKREF())", multi)
        self.assertEqual(ctx_c.exception.code, "#VALUE!")

    def test_rows_and_columns_errors(self):
        assert_formula_error(self, "=ROWS((A1:B2, C3:D4))", "#VALUE!")
        assert_formula_error(self, "=COLUMNS((A1:B2, C3:D4))", "#VALUE!")
        assert_formula_error(self, "=ROWS(5)", "#VALUE!")
        assert_formula_error(self, '=COLUMNS("abc")', "#VALUE!")
        assert_formula_error(self, "=ROWS(A1:B2 C3:D4)", "#NULL!")
        assert_formula_error(self, "=COLUMNS(A1:B2 C3:D4)", "#NULL!")
        assert_formula_error(self, "=ROWS(#REF!)", "#REF!")
        assert_formula_error(self, "=COLUMNS(Missing!A1)", "#REF!")
        assert_formula_error(self, "=ROWS()", "#NAME?")
        assert_formula_error(self, "=COLUMNS()", "#NAME?")


class FormulaTextTests(unittest.TestCase):
    def test_formulatext_basic_and_no_evaluation(self):
        cells = {
            "B1": "=1+2",
            "B2": "=1/0",
            "B3": "=B3+1",
            "B4": 42,
            "B5": {"source": "=1+2", "kind": "text", "value": "=1+2", "style": {}},
            "B6": True,
            "B7": Temporal("2026-01-01", "date"),
            "B8": {"source": "=SUM(A1:A3)", "kind": "unmaintained", "value": None, "style": {}},
            "Sheet2!C2": "=SUM(1,2,3)",
        }
        self.assertEqual(eval_formula("=FORMULATEXT(B1)", cells=cells), "=1+2")
        # Error-producing and cyclic formulas return raw source without evaluating
        self.assertEqual(eval_formula("=FORMULATEXT(B2)", cells=cells), "=1/0")
        self.assertEqual(eval_formula("=FORMULATEXT(B3)", cells=cells), "=B3+1")
        # Multi-cell range inspects top-left cell
        self.assertEqual(eval_formula("=FORMULATEXT(B1:D3)", cells=cells), "=1+2")
        # Cross-sheet
        self.assertEqual(
            eval_formula("=FORMULATEXT(Sheet2!C2)", cells=cells, sheets=["Sheet1", "Sheet2"]),
            "=SUM(1,2,3)",
        )
        # Non-formula / blank cells -> #N/A
        assert_formula_error(self, "=FORMULATEXT(B4)", "#N/A", cells=cells)
        assert_formula_error(self, "=FORMULATEXT(B5)", "#N/A", cells=cells)
        assert_formula_error(self, "=FORMULATEXT(B6)", "#N/A", cells=cells)
        assert_formula_error(self, "=FORMULATEXT(B7)", "#N/A", cells=cells)
        assert_formula_error(self, "=FORMULATEXT(B8)", "#N/A", cells=cells)
        assert_formula_error(self, "=FORMULATEXT(Z99)", "#N/A", cells=cells)
        assert_formula_error(self, "=FORMULATEXT(B4:B6)", "#N/A", cells=cells)

    def test_formulatext_self_reference_in_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "ft.dhwb", create=True)) as book:
                book.mutate(
                    {
                        "action": "edit",
                        "operation_id": "ft-1",
                        "expected_state": book.state(),
                        "cells": [
                            {"row": 1, "col": 1, "source": "=FORMULATEXT(A1)"},
                            {"row": 1, "col": 2, "source": "=1/0"},
                            {"row": 1, "col": 3, "source": "=FORMULATEXT(B1)"},
                        ],
                    }
                )
                cells = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 3})["cells"]}
                self.assertEqual(cells[(1, 1)]["value"], "=FORMULATEXT(A1)")
                self.assertEqual(cells[(1, 3)]["value"], "=1/0")
                # Editing precedent formula updates FORMULATEXT result
                book.mutate(
                    {
                        "action": "edit",
                        "operation_id": "ft-2",
                        "expected_state": book.state(),
                        "cells": [{"row": 1, "col": 2, "source": "=3*4"}],
                    }
                )
                updated = book.read("Sheet1", {"r1": 1, "c1": 3, "r2": 1, "c2": 3})["cells"][0]
                self.assertEqual(updated["value"], "=3*4")

    def test_formulatext_reference_value_and_errors(self):
        cells = {("Sheet1", 2, 3): {"source": "=2*3", "kind": "formula", "value": None, "style": {}}}
        single = ReferenceValue((("Sheet1", 2, 3, 2, 3),))
        self.assertEqual(_eval_with_ref_value("=FORMULATEXT(MOCKREF())", single, cells=cells), "=2*3")

        multi = ReferenceValue((("Sheet1", 2, 3, 2, 3), ("Sheet1", 1, 1, 1, 1)))
        with self.assertRaises(FormulaError) as ctx:
            _eval_with_ref_value("=FORMULATEXT(MOCKREF())", multi, cells=cells)
        self.assertEqual(ctx.exception.code, "#VALUE!")

        assert_formula_error(self, "=FORMULATEXT(42)", "#VALUE!")
        assert_formula_error(self, '=FORMULATEXT("=1+2")', "#VALUE!")
        assert_formula_error(self, "=FORMULATEXT(1+2)", "#VALUE!")
        assert_formula_error(self, "=FORMULATEXT((B1, C1))", "#VALUE!")
        assert_formula_error(self, "=FORMULATEXT(#REF!)", "#REF!")
        assert_formula_error(self, "=FORMULATEXT(Missing!A1)", "#REF!")
        assert_formula_error(self, "=FORMULATEXT(1/0)", "#DIV/0!")
        assert_formula_error(self, "=FORMULATEXT()", "#NAME?")

        # Bounded text check
        huge_formula = '="' + ("x" * MAX_TEXT_CHARACTERS) + '"'
        assert_formula_error(
            self,
            "=FORMULATEXT(B1)",
            "#LIMIT!",
            cells={"B1": {"source": huge_formula, "kind": "formula", "value": None, "style": {}}},
        )


class HyperlinkFunctionTests(unittest.TestCase):
    def test_hyperlink_values(self):
        self.assertEqual(eval_formula('=HYPERLINK("https://example.com")'), "https://example.com")
        self.assertEqual(eval_formula('=HYPERLINK("https://example.com",)'), "https://example.com")
        self.assertEqual(eval_formula('=HYPERLINK("https://example.com", "Example")'), "Example")
        self.assertEqual(eval_formula('=HYPERLINK("https://example.com", "")'), "")
        self.assertEqual(eval_formula('=HYPERLINK("https://example.com", 42)'), 42)
        self.assertIs(eval_formula('=HYPERLINK("https://example.com", TRUE)'), True)
        self.assertEqual(eval_formula('=HYPERLINK("https://example.com", B1)'), 0)
        self.assertEqual(eval_formula("=HYPERLINK(B1)"), "")
        self.assertEqual(eval_formula("=HYPERLINK(123)"), "123")
        self.assertEqual(
            eval_formula('=HYPERLINK("https://example.com", DATE(2026,1,1))'),
            Temporal("2026-01-01", "date"),
        )
        # Negative zero normalized to +0.0
        import math
        neg_zero = eval_formula('=HYPERLINK("https://example.com", -0)')
        self.assertEqual(neg_zero, 0.0)
        self.assertGreater(math.copysign(1.0, neg_zero), 0)

    def test_hyperlink_errors_and_limits(self):
        assert_formula_error(self, '=HYPERLINK(1/0, "Click")', "#DIV/0!")
        assert_formula_error(self, '=HYPERLINK("https://example.com", 1/0)', "#DIV/0!")
        assert_formula_error(self, '=HYPERLINK(A1:A2, "Click")', "#VALUE!")
        assert_formula_error(self, '=HYPERLINK("https://example.com", A1:A2)', "#VALUE!")
        assert_formula_error(self, '=HYPERLINK(, "Click")', "#VALUE!")
        assert_formula_error(self, "=HYPERLINK()", "#NAME?")
        assert_formula_error(self, '=HYPERLINK("a", "b", "c")', "#NAME?")

        huge = "a" * (MAX_TEXT_CHARACTERS + 1)
        assert_formula_error(self, "=HYPERLINK(B1)", "#LIMIT!", cells={"B1": huge})
        assert_formula_error(
            self,
            '=HYPERLINK("https://example.com", B1)',
            "#LIMIT!",
            cells={"B1": huge},
        )


if __name__ == "__main__":
    unittest.main()
