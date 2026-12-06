# SPDX-License-Identifier: GPL-3.0-only
"""Phase 0 foundation tests: package split, extended parser, registry, evaluator, and facade compatibility."""

from contextlib import closing
from pathlib import Path
import random
import tempfile
import unittest
import uuid

from datahorizon import formula
from datahorizon.engine import Workbook
from datahorizon.formula_admission import status as admission_status
from datahorizon.formulas import (
    CATALOG,
    CELL_ERRORS,
    DYNAMIC_PRECEDENT_FUNCTIONS,
    ERROR_CODES,
    NATIVE_TO_ODS,
    ODS_TO_NATIVE,
    REGISTRY,
    SUPPORTED_FUNCTIONS,
    VOLATILE_FUNCTIONS,
    Calculator,
    FormulaError,
    Parser,
    ReferenceValue,
    get_function,
    has_dynamic_precedents,
    is_volatile,
    register_function,
)
from datahorizon.formulas.coercion import (
    extract_paired_numbers,
    from_date_serial,
    iter_numbers,
    iter_numbers_a,
    to_bool,
    to_date_serial,
    to_int_trunc,
    to_number,
    to_time_serial,
)
from datahorizon.formulas.criteria import Criterion, db_criterion, match_db_criteria
from datahorizon.functions import FUNCTIONS, function_catalog
from datahorizon.ods import native_to_ods, ods_to_native
from datahorizon.temporal import Temporal
from datahorizon.xlsx_future_functions import FUTURE, PREFIX

from formulas.helpers import assert_excel_close, assert_formula_error, eval_formula, verify_module_catalog


class Phase0ParserTests(unittest.TestCase):
    def test_dotted_function_names_and_cell_disambiguation(self):
        self.assertEqual(Parser("STDEV.S(A1:A10)").parse(), ("call", "STDEV.S", [("range", ":", ("ref", "A1"), ("ref", "A10"))]))
        self.assertEqual(Parser("T.DIST.2T(2, 10)").parse(), ("call", "T.DIST.2T", [("literal", 2.0), ("literal", 10.0)]))
        self.assertEqual(Parser("FORECAST.ETS.CONFINT(A1,B1:B5,C1:C5)").parse()[1], "FORECAST.ETS.CONFINT")
        self.assertEqual(Parser("LOG10(100)").parse(), ("call", "LOG10", [("literal", 100.0)]))
        # Without "(", LOG10 is still a cell reference.
        self.assertEqual(Parser("LOG10").parse(), ("ref", "LOG10"))
        self.assertEqual(Parser("T.TEST(A1,B1,2,1)").parse()[1], "T.TEST")

    def test_all_nine_error_literals(self):
        expected = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#NUM!", "#N/A", "#NULL!", "#SPILL!", "#CALC!")
        for code in expected:
            with self.subTest(code=code):
                self.assertIn(code, CELL_ERRORS)
                self.assertEqual(Parser(code).parse(), ("error", code))
                self.assertEqual(Parser(code.lower()).parse(), ("error", code))
                assert_formula_error(self, "=" + code, code)
                self.assertTrue(eval_formula(f"=ISERROR({code})"))
                self.assertEqual(eval_formula(f"=IFERROR({code}, 42)"), 42)
        self.assertEqual(ERROR_CODES["#NULL!"], 1)
        self.assertEqual(ERROR_CODES["#DIV/0!"], 2)
        self.assertEqual(ERROR_CODES["#VALUE!"], 3)
        self.assertEqual(ERROR_CODES["#REF!"], 4)
        self.assertEqual(ERROR_CODES["#NAME?"], 5)
        self.assertEqual(ERROR_CODES["#NUM!"], 6)
        self.assertEqual(ERROR_CODES["#N/A"], 7)
        self.assertNotIn("#SPILL!", ERROR_CODES)
        self.assertNotIn("#CALC!", ERROR_CODES)

    def test_omitted_arguments(self):
        self.assertEqual(
            Parser("PV(0.05, 10, , 1000)").parse(),
            ("call", "PV", [("literal", 0.05), ("literal", 10.0), ("missing",), ("literal", 1000.0)]),
        )
        self.assertEqual(
            Parser("INDEX(A1:C3, 2, )").parse(),
            ("call", "INDEX", [("range", ":", ("ref", "A1"), ("ref", "C3")), ("literal", 2.0), ("missing",)]),
        )
        self.assertEqual(Parser("F(, 1)").parse(), ("call", "F", [("missing",), ("literal", 1.0)]))
        self.assertEqual(Parser("F(,)").parse(), ("call", "F", [("missing",), ("missing",)]))
        self.assertEqual(Parser("F()").parse(), ("call", "F", []))

    def test_whole_column_and_whole_row_ranges(self):
        self.assertEqual(Parser("A:C").parse(), ("range", ":", ("ref", "A"), ("ref", "C")))
        self.assertEqual(Parser("$A:$C").parse(), ("range", ":", ("ref", "$A"), ("ref", "$C")))
        self.assertEqual(Parser("Sheet1!A:C").parse(), ("range", ":", ("ref", "Sheet1!A"), ("ref", "C")))
        self.assertEqual(Parser("1:5").parse(), ("range", ":", ("ref", "1"), ("ref", "5")))
        self.assertEqual(Parser("$1:$5").parse(), ("range", ":", ("ref", "$1"), ("ref", "$5")))
        self.assertEqual(Parser("Sheet1!$1:$5").parse(), ("range", ":", ("ref", "Sheet1!$1"), ("ref", "$5")))
        # Standalone $A or $1 is invalid syntax
        with self.assertRaises(FormulaError):
            Parser("$A").parse()
        with self.assertRaises(FormulaError):
            Parser("$1").parse()

    def test_3d_sheet_ranges_and_cross_sheet_disambiguation(self):
        self.assertEqual(
            Parser("Sheet1:Sheet3!A1:B5").parse(),
            ("range", ":", ("ref", "Sheet1:Sheet3!A1"), ("ref", "B5")),
        )
        self.assertEqual(
            Parser("'Sheet 1:Sheet 3'!A1:B5").parse(),
            ("range", ":", ("ref", "'Sheet 1:Sheet 3'!A1"), ("ref", "B5")),
        )
        self.assertEqual(Parser("Jan:Mar!B2").parse(), ("ref", "Jan:Mar!B2"))
        # A1:Other!B2 is NOT a 3D ref (A1 is a cell address).
        self.assertEqual(
            Parser("A1:Other!B2").parse(),
            ("range", ":", ("ref", "A1"), ("ref", "Other!B2")),
        )

    def test_parenthesized_unions_and_space_intersections(self):
        self.assertEqual(
            Parser("(A1:B2, C3:D4)").parse(),
            ("union", ",", [("range", ":", ("ref", "A1"), ("ref", "B2")), ("range", ":", ("ref", "C3"), ("ref", "D4"))]),
        )
        self.assertEqual(
            Parser("A1:C3 B2:D4").parse(),
            ("intersect", " ", ("range", ":", ("ref", "A1"), ("ref", "C3")), ("range", ":", ("ref", "B2"), ("ref", "D4"))),
        )
        self.assertEqual(
            Parser("A:C 2:5").parse(),
            ("intersect", " ", ("range", ":", ("ref", "A"), ("ref", "C")), ("range", ":", ("ref", "2"), ("ref", "5"))),
        )
        # Non-reference numbers separated by space are still a syntax error.
        with self.assertRaises(FormulaError):
            Parser("1 2").parse()
        with self.assertRaises(FormulaError):
            Parser("10% 2").parse()

    def test_array_constants_implicit_intersect_spill_names_and_call_expr(self):
        self.assertEqual(
            Parser("{1,2;3,4}").parse(),
            ("array", [[("literal", 1.0), ("literal", 2.0)], [("literal", 3.0), ("literal", 4.0)]]),
        )
        self.assertEqual(
            Parser('{-1,"a",TRUE,#N/A}').parse(),
            ("array", [[("literal", -1.0), ("literal", "a"), ("literal", True), ("error", "#N/A")]]),
        )
        with self.assertRaises(FormulaError):
            Parser("{1,2;3}").parse()
        self.assertEqual(Parser("@A1:A5").parse(), ("unary", "@", ("range", ":", ("ref", "A1"), ("ref", "A5"))))
        self.assertEqual(Parser("A1#").parse(), ("unary", "#", ("ref", "A1")))
        self.assertEqual(Parser("A1#:B5").parse(), ("range", ":", ("unary", "#", ("ref", "A1")), ("ref", "B5")))
        self.assertEqual(Parser("x").parse(), ("name", "x"))
        self.assertEqual(
            Parser("LAMBDA(x, x*2)(5)").parse(),
            (
                "call_expr",
                ("call", "LAMBDA", [("name", "x"), ("binary", "*", ("name", "x"), ("literal", 2.0))]),
                [("literal", 5.0)],
            ),
        )


class Phase0EvaluatorTests(unittest.TestCase):
    def test_whole_column_and_whole_row_streaming(self):
        cells = {"A1": 10, "A50000": 25, "B2": 7, "Z5": 100}
        self.assertEqual(eval_formula("=SUM(A:A)", cells), 35)
        self.assertEqual(eval_formula("=SUM(A:B)", cells), 42)
        self.assertEqual(eval_formula("=SUM(1:5)", cells), 117)
        self.assertEqual(eval_formula("=AVERAGE(A:A)", cells), 17.5)
        self.assertEqual(eval_formula("=COUNT(A:B)", cells), 3)

    def test_3d_sheet_range_evaluation(self):
        cells = {
            "Jan!A1": 10,
            "Jan!A2": 5,
            "Feb!A1": 20,
            "Feb!A2": 15,
            "Mar!A1": 30,
            "Mar!A2": 25,
            "Apr!A1": 999,
        }
        order = ["Jan", "Feb", "Mar", "Apr"]
        self.assertEqual(eval_formula("=SUM(Jan:Mar!A1)", cells, sheets=order), 60)
        self.assertEqual(eval_formula("=SUM(Jan:Mar!A1:A2)", cells, sheets=order), 105)
        self.assertEqual(eval_formula("=AVERAGE(Jan:Mar!A1)", cells, sheets=order), 20)
        self.assertEqual(eval_formula("=MAX(Mar:Jan!A1:A2)", cells, sheets=order), 30)
        assert_formula_error(self, "=SUM(Jan:Missing!A1)", "#REF!", cells, sheets=order)

    def test_union_and_intersection_evaluation(self):
        cells = {"A1": 1, "B1": 2, "C1": 3, "A2": 4, "B2": 5, "C2": 6, "A3": 7, "B3": 8, "C3": 9}
        self.assertEqual(eval_formula("=SUM((A1:A2, C2:C3))", cells), 20)
        self.assertEqual(eval_formula("=AVERAGE((A1, C3))", cells), 5)
        self.assertEqual(eval_formula("=SUM(A1:C3 B2:C3)", cells), 28)  # B2+C2+B3+C3 = 5+6+8+9
        self.assertEqual(eval_formula("=SUM(B:B 2:3)", cells), 13)  # B2+B3 = 5+8
        # Single-cell intersection dereferences automatically as a scalar.
        self.assertEqual(eval_formula("=A2:C2 B1:B3", cells), 5)
        self.assertEqual(eval_formula("=(A2:C2 B1:B3) * 10", cells), 50)
        # Disjoint intersection yields #NULL!.
        assert_formula_error(self, "=SUM(A1:A2 C1:C2)", "#NULL!", cells)
        assert_formula_error(self, "=A1:A2 C1:C2", "#NULL!", cells)

    def test_reference_value_deref_and_colon_operator(self):
        # Register a temporary test helper function returning ReferenceValue and remove afterwards.
        def _test_ref(calc, args, sheet):
            return ReferenceValue(((sheet, 2, 2, 2, 2),))

        register_function(
            "__TEST_REF__",
            min_args=0,
            max_args=0,
            signature="__TEST_REF__()",
            summary="Test helper.",
            rules="Test.",
            category="Test",
            example=("=__TEST_REF__()", 0),
        )(_test_ref)
        try:
            cells = {"A1": 1, "B1": 2, "A2": 3, "B2": 4}
            # Direct scalar dereference of ReferenceValue
            self.assertEqual(eval_formula("=__TEST_REF__()", cells), 4)
            self.assertEqual(eval_formula("=__TEST_REF__() + 10", cells), 14)
            # Dynamic `:` range operator over ReferenceValue
            self.assertEqual(eval_formula("=SUM(A1:__TEST_REF__())", cells), 10)
            self.assertEqual(eval_formula("=SUM(__TEST_REF__():A1)", cells), 10)
        finally:
            REGISTRY.pop("__TEST_REF__", None)
            CATALOG.pop("__TEST_REF__", None)
            SUPPORTED_FUNCTIONS.discard("__TEST_REF__")

    def test_current_cell_stack_and_sheet_order_in_workbook(self):
        observed = []

        def _capture_ctx(calc, args, sheet):
            observed.append((calc.current_cell, calc.sheet_order() if calc.sheet_order else None))
            return calc.current_cell[1] * 100 + calc.current_cell[2] if calc.current_cell else -1

        register_function(
            "__TEST_CTX__",
            min_args=0,
            max_args=0,
            signature="__TEST_CTX__()",
            summary="Test context helper.",
            rules="Test.",
            category="Test",
            example=("=__TEST_CTX__()", 101),
            volatile=True,
        )(_capture_ctx)
        try:
            with tempfile.TemporaryDirectory() as temp:
                with closing(Workbook(Path(temp) / "ctx.dhwb", create=True)) as book:
                    book.mutate({
                        "action": "sheet_add",
                        "name": "Second",
                        "operation_id": str(uuid.uuid4()),
                        "expected_state": book.state(),
                    })
                    book.mutate({
                        "action": "edit",
                        "sheet": "Sheet1",
                        "operation_id": str(uuid.uuid4()),
                        "expected_state": book.state(),
                        "cells": [
                            {"row": 2, "col": 3, "source": "=__TEST_CTX__()"},
                            {"row": 4, "col": 5, "source": "=C2 + __TEST_CTX__()"},
                        ],
                    })
                    cells = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 4, "c2": 5})["cells"]}
                    self.assertEqual(cells[(2, 3)]["value"], 203)
                    self.assertEqual(cells[(4, 5)]["value"], 203 + 405)
                    # Verify sheet_order returned workbook sheets in display order.
                    self.assertTrue(observed)
                    self.assertEqual([name for _, name in observed[0][1]], ["Sheet1", "Second"])
        finally:
            REGISTRY.pop("__TEST_CTX__", None)
            CATALOG.pop("__TEST_CTX__", None)
            SUPPORTED_FUNCTIONS.discard("__TEST_CTX__")
            VOLATILE_FUNCTIONS.discard("__TEST_CTX__")

    def test_rng_hook_is_deterministic(self):
        calc1 = Calculator(lambda *a: None, lambda n: n, rng=random.Random(12345))
        calc2 = Calculator(lambda *a: None, lambda n: n, rng=random.Random(12345))
        self.assertEqual([calc1.rng.random() for _ in range(5)], [calc2.rng.random() for _ in range(5)])

    def test_phase6_placeholder_nodes_error_cleanly(self):
        assert_formula_error(self, "=UnknownName", "#NAME?")
        assert_formula_error(self, "={1,2;3,4}", "#VALUE!")
        assert_formula_error(self, "=@B2:B5", "#VALUE!", cell=(1, 1))
        assert_formula_error(self, "=1#", "#VALUE!")


class Phase0RegistryAndFacadeTests(unittest.TestCase):
    def test_registry_exports_and_live_views(self):
        self.assertGreaterEqual(len(SUPPORTED_FUNCTIONS), 53)
        self.assertIs(formula.SUPPORTED_FUNCTIONS, SUPPORTED_FUNCTIONS)
        self.assertIs(FUNCTIONS, CATALOG)
        self.assertTrue(is_volatile("TODAY"))
        self.assertTrue(is_volatile("now"))
        self.assertFalse(is_volatile("SUM"))
        self.assertFalse(has_dynamic_precedents("SUM"))
        self.assertEqual(get_function("sum").name, "SUM")
        self.assertEqual(NATIVE_TO_ODS["XLOOKUP"], "COM.MICROSOFT.XLOOKUP")
        self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT.TEXTJOIN"], "TEXTJOIN")
        self.assertEqual(ods_to_native("of:=COM.MICROSOFT.CONCAT([.A1];[.B1])"), "=CONCAT(A1,B1)")
        self.assertEqual(native_to_ods("=XLOOKUP(A1,B1:B2,C1:C2)"), "of:=COM.MICROSOFT.XLOOKUP([.A1];[.B1:.B2];[.C1:.C2])")

    def test_duplicate_registration_guard_and_override(self):
        with self.assertRaises(ValueError):
            register_function(
                "SUM",
                min_args=0,
                max_args=None,
                signature="SUM()",
                summary="Dup.",
                rules="Dup.",
                category="Aggregate",
                example=("=SUM()", 0),
            )(lambda calc, args, sheet: 0)

    def test_xlsx_future_functions_additions(self):
        for name in ("GROUPBY", "PIVOTBY", "TRIMRANGE", "ISO.CEILING", "PERCENTOF", "DBCS"):
            self.assertIn(name, FUTURE)
            self.assertEqual(PREFIX[name], "_xlfn." + name)

    def test_baseline_catalog_examples_via_verify_module_catalog(self):
        verify_module_catalog(self, "fn_baseline")

    def test_coercion_and_criteria_helpers(self):
        self.assertEqual(to_number(None), 0.0)
        self.assertEqual(to_number(True), 1.0)
        self.assertEqual(to_number("-42.5"), -42.5)
        self.assertEqual(to_number(Temporal("2024-02-29", "date")), 45351.0)
        self.assertEqual(to_int_trunc(-3.9), -3)
        with self.assertRaises(FormulaError):
            to_int_trunc(-1, minimum=0)
        self.assertTrue(to_bool("TRUE"))
        self.assertFalse(to_bool(0))
        serial, dt = to_date_serial(Temporal("2024-02-29", "date"))
        self.assertEqual((serial, dt.isoformat()), (45351, "2024-02-29"))
        self.assertEqual(from_date_serial(45351), Temporal("2024-02-29", "date"))
        with self.assertRaises(FormulaError) as caught:
            to_date_serial(60)
        self.assertEqual(caught.exception.code, "#NUM!")
        assert_excel_close(self, to_time_serial(Temporal("12:00:00", "time")), 0.5, tier=1)

        # Streaming iter_numbers / iter_numbers_a / extract_paired_numbers
        calc = Calculator(
            lambda s, r, c: {("Sheet1", 1, 1): {"source": "2", "kind": "number", "value": 2},
                             ("Sheet1", 2, 1): {"source": "TRUE", "kind": "boolean", "value": True},
                             ("Sheet1", 3, 1): {"source": "hi", "kind": "text", "value": "hi"},
                             ("Sheet1", 1, 2): {"source": "10", "kind": "number", "value": 10},
                             ("Sheet1", 2, 2): {"source": "20", "kind": "number", "value": 20},
                             ("Sheet1", 3, 2): {"source": "30", "kind": "number", "value": 30}}.get((s, r, c)),
            lambda n: n,
        )
        rng_a = Parser("A1:A3").parse()
        rng_b = Parser("B1:B3").parse()
        self.assertEqual(list(iter_numbers(calc, [rng_a], "Sheet1")), [2.0])
        self.assertEqual(list(iter_numbers_a(calc, [rng_a], "Sheet1")), [2.0, 1.0, 0.0])
        self.assertEqual(list(extract_paired_numbers(calc, rng_b, rng_a, "Sheet1")), [(10.0, 2.0)])

        # DB criteria helper
        c_prefix = db_criterion("App", calc)
        c_gt = db_criterion(">10", calc)
        self.assertTrue(match_db_criteria({"name": "Apple", "qty": 15}, [[("name", c_prefix), ("qty", c_gt)]], calc))
        self.assertFalse(match_db_criteria({"name": "Apple", "qty": 5}, [[("name", c_prefix), ("qty", c_gt)]], calc))
        self.assertTrue(match_db_criteria({"name": "Orange", "qty": 5}, [[("name", c_prefix)], [("qty", Criterion("<=5", calc))]], calc))

    def test_admission_status_backward_compatibility(self):
        self.assertEqual(admission_status("=REGISTER.ID(A1:A3)", ["Sheet1"]), ("formula.unsupported_function", "REGISTER.ID"))
        self.assertEqual(admission_status("=Rate*2", ["Sheet1"]), ("formula.name", "Rate"))
        self.assertEqual(admission_status("={1,2}", ["Sheet1"]), ("formula.array", ""))
        self.assertEqual(admission_status("=SUM(A:A)", ["Sheet1"]), ("formula.unsupported_reference", "A:A"))
        self.assertEqual(admission_status("=SUM(Jan:Mar!B2)", ["Sheet1"]), ("formula.unsupported_reference", "Jan:Mar!B2"))
        self.assertIsNone(admission_status("=SUM(A1:A3)", ["Sheet1"]))


class DeepReviewRegressionTests(unittest.TestCase):
    def test_finding11_dynamic_range_endpoints_reference_transforms(self):
        # Valid dynamic reference-returning endpoints fall back cleanly to scanned rewrites.
        self.assertEqual(
            formula.transform_structure("=SUM(A1:INDEX(B1:B5,2))", "Sheet1", "Sheet1", "row", 1, 1),
            ("=SUM(A2:INDEX(B2:B6,2))", 0),
        )
        self.assertEqual(
            formula.transform_structure("=SUM(A1:OFFSET(B1,1,0))", "Sheet1", "Sheet1", "row", 1, 1),
            ("=SUM(A2:OFFSET(B2,1,0))", 0),
        )
        self.assertEqual(
            formula.transform_structure("=SUM(A1:CHOOSE(1,B2,B3))", "Sheet1", "Sheet1", "row", 1, 1),
            ("=SUM(A2:CHOOSE(1,B3,B4))", 0),
        )
        self.assertEqual(
            formula.transform_structure('=SUM(A1:INDIRECT("B5"))', "Sheet1", "Sheet1", "row", 1, 1),
            ('=SUM(A2:INDIRECT("B5"))', 0),
        )
        self.assertEqual(
            formula.delete_sheet_references("=SUM(A1:INDEX(B1:B5,2))", "Sheet1", "Sheet2"),
            ("=SUM(A1:INDEX(B1:B5,2))", 0),
        )
        self.assertEqual(
            formula.move_references("=SUM(A1:INDEX(B1:B5,2))", "Sheet1", "Sheet1", (10, 1, 10, 1), 1, 0),
            "=SUM(A1:INDEX(B1:B5,2))",
        )
        # Invalid non-reference range endpoints still reject via the strict path.
        for bad in ("=SUM((A1+1):A3)", "=SUM(A1:(A2:A3))"):
            with self.subTest(bad=bad), self.assertRaises(FormulaError) as caught:
                formula.transform_structure(bad, "Sheet1", "Sheet1", "row", 1, 1)
            self.assertEqual(caught.exception.code, "#REF!")

    def test_finding12_spaced_dynamic_calls_and_cross_sheet_whole_axis_ranges(self):
        # Whitespace before dynamic call arguments parses as call_expr, not space intersection.
        self.assertEqual(Parser("LAMBDA(x, x+1) (5)").parse()[0], "call_expr")
        self.assertEqual(Parser("(LAMBDA(x, x+1)) (5)").parse()[0], "call_expr")
        self.assertEqual(eval_formula("=LAMBDA(x, x+1) (5)"), 6.0)
        self.assertEqual(eval_formula("=(LAMBDA(x, x+1)) (5)"), 6.0)
        self.assertEqual(eval_formula("=LAMBDA(x, y, x+y) (3, 4)"), 7.0)
        self.assertEqual(eval_formula("=LAMBDA(42) ()"), 42.0)
        self.assertEqual(eval_formula("=LET(k, 10, LAMBDA(x, x+k)) (5)"), 15.0)
        self.assertEqual(eval_formula("=LAMBDA(a, LAMBDA(b, a*10+b)) (2) (3)"), 23.0)
        # Parenthesized range intersection still parses and evaluates as intersection.
        self.assertEqual(Parser("(A1:C3) (B2:D4)").parse()[0], "intersect")
        cells = {"A1": 1, "B1": 2, "C1": 3, "A2": 4, "B2": 5, "C2": 6, "A3": 7, "B3": 8, "C3": 9}
        self.assertEqual(eval_formula("=SUM((A1:C3) (B2:C3))", cells), 28)
        self.assertEqual(eval_formula("=INDEX(A1:C3, 0, 1) (A2:C2)", cells), 4)

        # Cross-sheet whole-axis ranges lex cleanly as range endpoints and raise #REF! on evaluation.
        self.assertEqual(Parser("A:Sheet2!C").parse(), ("range", ":", ("ref", "A"), ("ref", "Sheet2!C")))
        self.assertEqual(Parser("1:Sheet2!5").parse(), ("range", ":", ("ref", "1"), ("ref", "Sheet2!5")))
        self.assertEqual(Parser("Jan:Mar!B2").parse(), ("ref", "Jan:Mar!B2"))
        self.assertEqual(Parser("Jan:Mar!A:C").parse(), ("range", ":", ("ref", "Jan:Mar!A"), ("ref", "C")))
        assert_formula_error(self, "=SUM(A:Sheet2!C)", "#REF!", {"A1": 1}, sheets=["Sheet1", "Sheet2"])
        assert_formula_error(self, "=SUM(1:Sheet2!5)", "#REF!", {"A1": 1}, sheets=["Sheet1", "Sheet2"])

    def test_finding13_formula_admission_evaluable_phase0_to_6(self):
        admitted = (
            "=XLOOKUP(1,A1:A3,B1:B3,,0)",
            "=LET(x,1,x+1)",
            "=LET(sq,LAMBDA(x,x*x),sq(7))",
            "=LET(f,SUM,f(1,2,3))",
            "=LAMBDA(x,x)(5)",
            "=LAMBDA(x, x+1) (5)",
            "=BYROW(A1:B2,SUM)",
            "=SUM(A1:INDEX(B1:B5,2))",
            "=SUM(A1:OFFSET(B1,1,0))",
            "=SUM(A1:CHOOSE(1,B2,B3))",
            '=SUM(A1:INDIRECT("B5"))',
            "=A1#",
            "=@A1:A5",
            "=SUM(A1#:B5)",
        )
        for src in admitted:
            with self.subTest(admitted=src):
                self.assertIsNone(admission_status(src, ["Sheet1"]))

        rejected = (
            ("=Rate*2", ("formula.name", "Rate")),
            ("={1,2}", ("formula.array", "")),
            ("=A1%:A2", ("formula.syntax", "range endpoints must be cell references")),
            ("=SUM(A:A)", ("formula.unsupported_reference", "A:A")),
            ("=LET(x,1,x+Rate)", ("formula.name", "Rate")),
            ("=LET(x,x+1,x)", ("formula.name", "x")),
            ("=BYROW(A1:B2,CUBEVALUE)", ("formula.name", "CUBEVALUE")),
            ("=SUM", ("formula.name", "SUM")),
            ("=Missing!A1#", ("formula.missing_sheet", "Missing")),
        )
        for src, expected in rejected:
            with self.subTest(rejected=src):
                self.assertEqual(admission_status(src, ["Sheet1"]), expected)


if __name__ == "__main__":
    unittest.main()
