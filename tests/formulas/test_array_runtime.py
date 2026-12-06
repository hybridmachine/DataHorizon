# SPDX-License-Identifier: GPL-3.0-only
"""Stage 6A dynamic array runtime, broadcasting, spill engine, lexical LAMBDA/eta, and Workbook tests."""

from contextlib import closing
import base64
import io
from pathlib import Path
import tempfile
import unittest
import uuid
import zipfile

from datahorizon.engine import EngineError, Workbook
from datahorizon.interchange import local_formula, xlsx_export, xlsx_preview
from datahorizon.ods import native_to_ods, ods_export, ods_preview
from datahorizon.formulas.arrays import (
    MAX_SPILL_CELLS,
    ArrayValue,
    broadcast_map,
    broadcast_shapes,
    from_values_1d,
    to_array,
    value_to_array,
)
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.evaluator import Calculator
from datahorizon.formulas.lambda_env import (
    MAX_LAMBDA_DEPTH,
    OMITTED,
    EtaFunctionValue,
    LambdaValue,
    capture_env,
    invoke_callable,
)
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.refs import MAX_COLS, MAX_ROWS
from datahorizon.formulas.registry import CATALOG, REGISTRY, SUPPORTED_FUNCTIONS, register_function
from datahorizon.formulas.spill import SpillRect, compute_spill, resolve_spill_ref
from datahorizon.temporal import Temporal

from formulas.helpers import assert_array_equal, assert_excel_close, assert_formula_error, eval_array, eval_formula


class ArrayValueUnitTests(unittest.TestCase):
    def test_construction_properties_and_immutability(self):
        arr = ArrayValue([[1, 2, 3], [4, 5, 6]])
        self.assertEqual(arr.height, 2)
        self.assertEqual(arr.width, 3)
        self.assertEqual(arr.shape, (2, 3))
        self.assertEqual(arr.size, 6)
        self.assertFalse(arr.is_scalar)
        self.assertEqual(arr.top_left, 1)
        self.assertEqual(arr.get(1, 2), 6)
        self.assertEqual(list(arr.iter_flat()), [1, 2, 3, 4, 5, 6])
        self.assertEqual(arr.rows, ((1, 2, 3), (4, 5, 6)))

        scalar = ArrayValue([[42]])
        self.assertTrue(scalar.is_scalar)
        self.assertEqual(scalar.shape, (1, 1))

        with self.assertRaises(AttributeError):
            arr.rows = ((0,),)  # type: ignore[misc]
        with self.assertRaises(AttributeError):
            del arr.rows  # type: ignore[misc]

    def test_empty_ragged_nested_and_size_limit_errors(self):
        for bad in ([], [[]], ()):
            with self.assertRaises(FormulaError) as ctx:
                ArrayValue(bad)
            self.assertEqual(ctx.exception.code, "#CALC!")

        with self.assertRaises(FormulaError) as ctx:
            ArrayValue([[1, 2], [3]])
        self.assertEqual(ctx.exception.code, "#VALUE!")

        inner = ArrayValue([[1, 2]])
        with self.assertRaises(FormulaError) as ctx:
            ArrayValue([[inner]])
        self.assertEqual(ctx.exception.code, "#CALC!")

        # Boundary: 256 x 256 == 65,536 allowed; 256 x 257 -> #LIMIT!
        ok = ArrayValue(((0,) * 256,) * 256)
        self.assertEqual(ok.size, MAX_SPILL_CELLS)
        with self.assertRaises(FormulaError) as ctx:
            ArrayValue(((0,) * 257,) * 256)
        self.assertEqual(ctx.exception.code, "#LIMIT!")

    def test_from_values_1d(self):
        v = from_values_1d([10, 20, 30], horizontal=False)
        assert_array_equal(self, v, [[10], [20], [30]])
        h = from_values_1d([10, 20, 30], horizontal=True)
        assert_array_equal(self, h, [[10, 20, 30]])
        with self.assertRaises(FormulaError) as ctx:
            from_values_1d([])
        self.assertEqual(ctx.exception.code, "#CALC!")

    def test_to_array_and_value_to_array_preserve_cell_errors(self):
        store = {
            ("Sheet1", 1, 1): {"source": "10", "kind": "number", "value": 10},
            ("Sheet1", 1, 2): {"source": "=1/0", "kind": "formula", "value": None},
            ("Sheet1", 2, 1): {"source": "hi", "kind": "text", "value": "hi"},
            ("Sheet1", 3, 1): {"source": "=A3", "kind": "formula", "value": None},
        }
        calc = Calculator(lambda s, r, c: store.get((s, r, c)), lambda n: n)
        arr = to_array(calc, Parser("A1:B2").parse(), "Sheet1")
        assert_array_equal(self, arr, [[10, "#DIV/0!"], ["hi", None]])

        # #CYCLE! is never swallowed into an array element.
        with self.assertRaises(FormulaError) as ctx:
            to_array(calc, Parser("A1:A3").parse(), "Sheet1")
        self.assertEqual(ctx.exception.code, "#CYCLE!")

        # Scalar value_to_array wraps into 1x1.
        assert_array_equal(self, value_to_array(calc, 7), [[7]])
        assert_array_equal(self, value_to_array(calc, FormulaError("#N/A")), [["#N/A"]])


class BroadcastingTests(unittest.TestCase):
    def test_broadcast_shapes_and_limits(self):
        self.assertEqual(broadcast_shapes([(1, 1), (3, 4)]), (3, 4))
        self.assertEqual(broadcast_shapes([(1, 3), (2, 1)]), (2, 3))
        self.assertEqual(broadcast_shapes([(2, 3), (3, 2)]), (3, 3))
        with self.assertRaises(FormulaError) as ctx:
            broadcast_shapes([(1, 300), (300, 1)])
        self.assertEqual(ctx.exception.code, "#LIMIT!")

    def test_broadcast_matrix_and_mismatch_na_fill(self):
        row = ArrayValue([[1, 2, 3]])
        col = ArrayValue([[10], [20]])
        out = broadcast_map([row, col], lambda a, b: a + b)
        assert_array_equal(self, out, [[11, 12, 13], [21, 22, 23]])

        # Non-unit mismatch fills #N/A in out-of-bounds positions.
        a = ArrayValue([[1, 2]])
        b = ArrayValue([[10, 20, 30]])
        out_mm = broadcast_map([a, b], lambda x, y: x + y)
        assert_array_equal(self, out_mm, [[11, 22, "#N/A"]])

        a2 = ArrayValue([[1, 2], [3, 4]])
        b2 = ArrayValue([[10, 20], [30, 40], [50, 60]])
        out_mm2 = broadcast_map([a2, b2], lambda x, y: x + y)
        assert_array_equal(self, out_mm2, [[11, 22], [33, 44], ["#N/A", "#N/A"]])

        left_b, right_b = a.broadcast(b)
        assert_array_equal(self, left_b, [[1, 2, "#N/A"]])
        assert_array_equal(self, right_b, [[10, 20, 30]])

    def test_broadcast_error_propagation_and_nested_rejection(self):
        a = ArrayValue([[1, FormulaError("#DIV/0!")]])
        out = broadcast_map([a, ArrayValue([[2]])], lambda x, y: x * y)
        assert_array_equal(self, out, [[2, "#DIV/0!"]])

        # #CYCLE! always propagates out of broadcast_map.
        with self.assertRaises(FormulaError) as ctx:
            broadcast_map([ArrayValue([[FormulaError("#CYCLE!")]])], lambda x: x)
        self.assertEqual(ctx.exception.code, "#CYCLE!")

        # Callback returning ArrayValue raises #CALC!.
        with self.assertRaises(FormulaError) as ctx:
            broadcast_map([ArrayValue([[1, 2]])], lambda x: ArrayValue([[x]]))
        self.assertEqual(ctx.exception.code, "#CALC!")


class ArrayLiftingAndOperatorTests(unittest.TestCase):
    def test_array_constants_and_scalar_unwrap(self):
        assert_array_equal(self, eval_array("={1,2;3,4}"), [[1, 2], [3, 4]])
        assert_array_equal(self, eval_array('={-1,"a",TRUE,#N/A}'), [[-1, "a", True, "#N/A"]])
        # 1x1 array unwraps to scalar in eval_formula; multi-cell errors in scalar eval_formula.
        self.assertEqual(eval_formula("={42}"), 42.0)
        assert_formula_error(self, "={1,2;3,4}", "#VALUE!")

    def test_unary_and_binary_lifting(self):
        assert_array_equal(self, eval_array("=-{1,-2,#DIV/0!}"), [[-1, 2, "#DIV/0!"]])
        assert_array_equal(self, eval_array("=+{1,2}"), [[1, 2]])
        assert_array_equal(self, eval_array("={10,25}%"), [[0.1, 0.25]])

        assert_array_equal(self, eval_array("={1,2,3}*2"), [[2, 4, 6]])
        assert_array_equal(self, eval_array("=10-{1,2;3,4}"), [[9, 8], [7, 6]])
        assert_array_equal(self, eval_array("={1,2}+{10;20}"), [[11, 12], [21, 22]])
        assert_array_equal(self, eval_array("={1,2}+{10,20,30}"), [[11, 22, "#N/A"]])
        assert_array_equal(self, eval_array("={1,2;3,4}/{1,0;2,2}"), [[1, "#DIV/0!"], [1.5, 2]])
        assert_array_equal(self, eval_array("={2,3}^{3,2}"), [[8, 9]])
        assert_array_equal(self, eval_array('={"A","B"}&{1;2}'), [["A1", "B1"], ["A2", "B2"]])
        assert_array_equal(self, eval_array("={1,2,3}>1"), [[False, True, True]])
        assert_array_equal(self, eval_array("={1,2}={1,3}"), [[True, False]])

    def test_scalar_function_lifting(self):
        assert_array_equal(self, eval_array("=ABS({-1,-2;3,-4})"), [[1, 2], [3, 4]])
        assert_array_equal(self, eval_array("=ROUND({1.234,5.678},{1,2})"), [[1.2, 5.68]])
        assert_array_equal(self, eval_array('=UPPER({"hi","there"})'), [["HI", "THERE"]])
        assert_array_equal(self, eval_array("=ISERROR({1,#DIV/0!})"), [[False, True]])
        assert_array_equal(self, eval_array("=ISNA({1,#N/A,#DIV/0!})"), [[False, True, False]])
        assert_array_equal(self, eval_array("=ISNUMBER({1,\"a\",TRUE})"), [[True, False, False]])
        assert_array_equal(self, eval_array("=CEILING.MATH({-5.5,2.3},,1)"), [[-6, 3]])
        assert_array_equal(
            self,
            eval_array("=DATE(2024,1,{1,2})"),
            [[Temporal("2024-01-01", "date"), Temporal("2024-01-02", "date")]],
        )

    def test_if_iferror_ifna_lifting_and_laziness(self):
        assert_array_equal(self, eval_array('=IF({1,2,3}>1,"big","small")'), [["small", "big", "big"]])
        assert_array_equal(self, eval_array("=IF({TRUE,FALSE},{10,20},{30,40})"), [[10, 40]])
        assert_array_equal(self, eval_array("=IF({TRUE,TRUE},{10,20},1/0)"), [[10, 20]])
        assert_array_equal(self, eval_array("=IF(TRUE,{1,2},1/0)"), [[1, 2]])
        assert_array_equal(self, eval_array("=IFERROR({1,#DIV/0!},0)"), [[1, 0]])
        assert_array_equal(self, eval_array("=IFNA({1,#N/A,#DIV/0!},0)"), [[1, 0, "#DIV/0!"]])
        # Scalar lazy IF still skips cycles in untaken branches.
        self.assertEqual(eval_formula("=IF(FALSE,A1,42)", {"A1": "=A1"}), 42)

    def test_aggregates_and_introspection_on_array_values(self):
        self.assertEqual(eval_formula("=SUM({1,2;3,4})"), 10)
        self.assertEqual(eval_formula('=SUM({1,"x",TRUE,2})'), 3)
        assert_formula_error(self, "=SUM({1,#DIV/0!})", "#DIV/0!")
        self.assertEqual(eval_formula('=AVERAGE({1,"x",3})'), 2.0)
        self.assertEqual(eval_formula("=MIN({5,2;8,1})"), 1.0)
        self.assertEqual(eval_formula("=MAX({5,2;8,1})"), 8.0)
        self.assertEqual(eval_formula('=COUNT({1,"a",TRUE,#N/A,2})'), 2)
        self.assertEqual(eval_formula('=COUNTA({1,"a",TRUE,#N/A,2})'), 5)
        self.assertEqual(eval_formula("=PRODUCT({2,3;4,5})"), 120.0)
        self.assertEqual(eval_formula("=MEDIAN({1,2;3,10})"), 2.5)
        self.assertEqual(eval_formula('=CONCAT({"a","b";"c","d"})'), "abcd")
        self.assertEqual(eval_formula('=TEXTJOIN("-",TRUE,{"a","","b"})'), "a-b")
        self.assertEqual(eval_formula("=ROWS({1,2;3,4})"), 2)
        self.assertEqual(eval_formula("=COLUMNS({1,2;3,4})"), 2)
        self.assertEqual(eval_formula("=TYPE({1,2;3,4})"), 64)

    def test_range_value_non_regression(self):
        cells = {"A1": 1, "A2": 2, "A3": 3}
        self.assertEqual(eval_formula("=SUM(A1:A3)", cells), 6)
        assert_formula_error(self, "=A1:A3", "#VALUE!", cells)
        assert_formula_error(self, "=A1:A3+1", "#VALUE!", cells)
        assert_formula_error(self, "=IF(A1:A3,1,2)", "#VALUE!", cells)
        assert_formula_error(self, "=ISBLANK(A1:A3)", "#VALUE!", cells)


class ImplicitIntersectionTests(unittest.TestCase):
    def test_column_and_row_range_intersection(self):
        cells = {"A1": 10, "A2": 20, "A3": 30, "B1": 100, "C1": 200, "D1": 300}
        # Column vector intersects current row
        self.assertEqual(eval_formula("=@A1:A3", cells, cell=(2, 5)), 20)
        self.assertEqual(eval_formula("=@A1:A3", cells, cell=(3, 2)), 30)
        assert_formula_error(self, "=@A1:A3", "#VALUE!", cells, cell=(4, 2))
        # Row vector intersects current column
        self.assertEqual(eval_formula("=@B1:D1", cells, cell=(5, 3)), 200)
        assert_formula_error(self, "=@B1:D1", "#VALUE!", cells, cell=(5, 1))

    def test_exact_2d_array_and_cross_sheet_intersection(self):
        cells = {"Sheet2!A1": 1, "Sheet2!B1": 2, "Sheet2!A2": 3, "Sheet2!B2": 4}
        self.assertEqual(eval_formula("=@Sheet2!A1:B2", cells, sheets=["Sheet1", "Sheet2"], cell=(2, 2)), 4)
        assert_formula_error(self, "=@Sheet2!A1:B2", "#VALUE!", cells, sheets=["Sheet1", "Sheet2"], cell=(3, 1))
        # ArrayValue implicit intersection takes top-left
        self.assertEqual(eval_formula("=@{10,20;30,40}"), 10)
        assert_formula_error(self, "=@{#DIV/0!,2}", "#DIV/0!")
        # Scalar passes through
        self.assertEqual(eval_formula("=@5"), 5)


class SpillAndSpillRefTests(unittest.TestCase):
    def test_spill_grid_bounds_and_obstruction(self):
        calc = Calculator(lambda s, r, c: None, lambda n: n)
        arr2x2 = ArrayValue([[1, 2], [3, 4]])
        rect = compute_spill(calc, "Sheet1", 1, 1, arr2x2)
        self.assertEqual((rect.r1, rect.c1, rect.r2, rect.c2), (1, 1, 2, 2))

        # Beyond grid edges -> #SPILL!
        with self.assertRaises(FormulaError) as ctx:
            compute_spill(calc, "Sheet1", MAX_ROWS, 1, ArrayValue([[1], [2]]))
        self.assertEqual(ctx.exception.code, "#SPILL!")
        with self.assertRaises(FormulaError) as ctx:
            compute_spill(calc, "Sheet1", 1, MAX_COLS, ArrayValue([[1, 2]]))
        self.assertEqual(ctx.exception.code, "#SPILL!")

        # Stored non-empty cell obstructs -> #SPILL!
        blocked = {("Sheet1", 1, 2): {"source": "99", "kind": "number", "value": 99}}
        calc_blocked = Calculator(lambda s, r, c: blocked.get((s, r, c)), lambda n: n)
        with self.assertRaises(FormulaError) as ctx:
            compute_spill(calc_blocked, "Sheet1", 1, 1, arr2x2)
        self.assertEqual(ctx.exception.code, "#SPILL!")

        # Formatted blank cell does NOT obstruct.
        blank_only = {("Sheet1", 1, 2): {"source": "", "kind": "blank", "value": None, "style": {"bold": True}}}
        calc_blank = Calculator(lambda s, r, c: blank_only.get((s, r, c)), lambda n: n)
        rect2 = compute_spill(calc_blank, "Sheet1", 1, 1, arr2x2)
        self.assertEqual(rect2.r2, 2)

        # Overlapping existing spill -> #SPILL!
        calc.spills[("Sheet1", 1, 2)] = SpillRect("Sheet1", 1, 2, 2, 2, ArrayValue([[10], [20]]))
        with self.assertRaises(FormulaError) as ctx:
            compute_spill(calc, "Sheet1", 2, 1, ArrayValue([[1, 2]]))
        self.assertEqual(ctx.exception.code, "#SPILL!")

    def test_spill_ref_operator_and_range_consumption(self):
        cells = {"A1": "={1,2;3,4}"}
        assert_array_equal(self, eval_array("=A1#", cells, cell=(1, 4)), [[1, 2], [3, 4]])
        assert_array_equal(self, eval_array("=A1#*10", cells, cell=(1, 4)), [[10, 20], [30, 40]])
        self.assertEqual(eval_formula("=SUM(A1#)", cells, cell=(1, 4)), 10)
        self.assertEqual(eval_formula("=ROWS(A1#)", cells, cell=(1, 4)), 2)
        self.assertEqual(eval_formula("=COLUMNS(A1#)", cells, cell=(1, 4)), 2)
        self.assertEqual(eval_formula('=COUNTIF(A1#,">2")', cells, cell=(1, 4)), 2)
        # Range over anchor + spilled cells includes spilled values!
        self.assertEqual(eval_formula("=SUM(A1:B2)", cells, cell=(1, 4)), 10)
        self.assertEqual(eval_formula('=COUNTIF(A1:B2,">1")', {"A1": "={1,2;3,4}", "D1": "=SUM(A1#)"}, cell=(1, 5)), 3)

        # Scalar cell wrapped as 1x1 by A1#
        assert_array_equal(self, eval_array("=A1#", {"A1": 42}, cell=(1, 2)), [[42]])
        # Error on anchor propagates through A1#
        assert_formula_error(self, "=A1#", "#SPILL!", {"A1": "={1,2}", "B1": "blocker"}, cell=(1, 4))
        assert_formula_error(self, "=(A1:B2)#", "#REF!", cells, cell=(1, 4))


class LexicalLambdaAndEtaTests(unittest.TestCase):
    def test_lambda_binding_omitted_and_lexical_closures(self):
        calc = Calculator(lambda s, r, c: None, lambda n: n)
        body = Parser("x * 2 + k").parse()
        lam = LambdaValue(("x",), body, {"k": 10}, "Sheet1")
        self.assertEqual(invoke_callable(calc, lam, [5], "Sheet1"), 20.0)
        # Case-insensitive parameter & closure lookup, unaffected by dynamic caller env_stack.
        calc.env_stack.append({"K": 999, "SECRET": 77})
        try:
            self.assertEqual(invoke_callable(calc, lam, [3], "Sheet1"), 16.0)
            # Dynamic variable SECRET is NOT visible inside closure!
            leaker = LambdaValue(("x",), Parser("x + secret").parse(), {}, "Sheet1")
            with self.assertRaises(FormulaError) as ctx:
                invoke_callable(calc, leaker, [1], "Sheet1")
            self.assertEqual(ctx.exception.code, "#NAME?")
        finally:
            calc.env_stack.clear()

        # Too many arguments -> #VALUE!
        with self.assertRaises(FormulaError) as ctx:
            invoke_callable(calc, lam, [1, 2], "Sheet1")
        self.assertEqual(ctx.exception.code, "#VALUE!")

        # Duplicate parameter names -> #VALUE!
        with self.assertRaises(FormulaError) as ctx:
            LambdaValue(("x", "X"), Parser("x").parse(), {}, "Sheet1")
        self.assertEqual(ctx.exception.code, "#VALUE!")

        # Omitted trailing parameter binds to OMITTED sentinel.
        om_lam = LambdaValue(("x", "y"), Parser("y").parse(), {}, "Sheet1")
        self.assertIs(invoke_callable(calc, om_lam, [5], "Sheet1"), OMITTED)
        self.assertIs(invoke_callable(calc, om_lam, [5, OMITTED], "Sheet1"), OMITTED)

    def test_lambda_recursion_depth_limit(self):
        calc = Calculator(lambda s, r, c: None, lambda n: n)
        # Self-passing countdown: f(f, n) = IF(n<=0, 0, f(f, n-1))
        body = Parser("IF(n<=0, 0, self(self, n-1))").parse()
        rec = LambdaValue(("self", "n"), body, {}, "Sheet1")
        self.assertEqual(invoke_callable(calc, rec, [rec, 10], "Sheet1"), 0.0)
        with self.assertRaises(FormulaError) as ctx:
            invoke_callable(calc, rec, [rec, MAX_LAMBDA_DEPTH + 5], "Sheet1")
        self.assertEqual(ctx.exception.code, "#NUM!")
        # Depth must be cleanly restored after error.
        self.assertEqual(calc.lambda_depth, 0)
        self.assertEqual(calc.env_stack, [])

        # Direct MAX_LAMBDA_DEPTH guard check.
        calc.lambda_depth = MAX_LAMBDA_DEPTH
        try:
            with self.assertRaises(FormulaError) as ctx:
                invoke_callable(calc, rec, [rec, 0], "Sheet1")
            self.assertEqual(ctx.exception.code, "#NUM!")
        finally:
            calc.lambda_depth = 0

    def test_eta_function_values_and_call_expr(self):
        calc = Calculator(lambda s, r, c: None, lambda n: n)
        arr = ArrayValue([[1, 2], [3, 4]])
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("SUM"), [arr], "Sheet1"), 10)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("AVERAGE"), [arr], "Sheet1"), 2.5)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("MAX"), [arr], "Sheet1"), 4)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("MIN"), [arr], "Sheet1"), 1)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("COUNT"), [arr], "Sheet1"), 4)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("COUNTA"), [arr], "Sheet1"), 4)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("PRODUCT"), [arr], "Sheet1"), 24.0)
        self.assertEqual(invoke_callable(calc, EtaFunctionValue("MEDIAN"), [arr], "Sheet1"), 2.5)
        assert_excel_close(
            self,
            invoke_callable(calc, EtaFunctionValue("PERCENTOF"), [ArrayValue([[1, 2]]), ArrayValue([[1, 2, 7]])], "Sheet1"),
            0.3,
        )
        assert_array_equal(self, invoke_callable(calc, EtaFunctionValue("ABS"), [ArrayValue([[-1, -2]])], "Sheet1"), [[1, 2]])

        # Bare function name evaluates to EtaFunctionValue inside expressions, #NAME? at cell top-level!
        self.assertEqual(calc.evaluate(Parser("SUM").parse(), "Sheet1"), EtaFunctionValue("SUM"))
        assert_formula_error(self, "=SUM", "#NAME?")
        assert_formula_error(self, "=SUM+1", "#NAME?")
        assert_formula_error(self, "=UnknownName", "#NAME?")

    def test_call_expr_and_currying_and_uninvoked_lambda_calc_error(self):
        # Register a temporary helper returning a LambdaValue to exercise parser call_expr end-to-end.
        def _make_adder(calc, args, sheet):
            return LambdaValue(("x",), Parser("x + base").parse(), {"base": calc.scalar_value(args[0], sheet)}, sheet)

        def _make_curried(calc, args, sheet):
            inner = LambdaValue(("y",), Parser("x + y").parse(), capture_env(calc), sheet)
            return LambdaValue(("x",), ("call", "__TEST_MAKE_INNER__", []), capture_env(calc), sheet)

        def _make_inner(calc, args, sheet):
            return LambdaValue(("y",), Parser("x + y").parse(), capture_env(calc), sheet)

        register_function(
            "__TEST_ADDER__",
            min_args=1,
            max_args=1,
            signature="__TEST_ADDER__(base)",
            summary="Test.",
            rules="Test.",
            category="Test",
            example=("=__TEST_ADDER__(1)(2)", 3),
            takes_refs=True,
            array_lifting=False,
        )(_make_adder)
        register_function(
            "__TEST_CURRY__",
            min_args=0,
            max_args=0,
            signature="__TEST_CURRY__()",
            summary="Test.",
            rules="Test.",
            category="Test",
            example=("=__TEST_CURRY__()(3)(4)", 7),
            takes_refs=True,
            array_lifting=False,
        )(_make_curried)
        register_function(
            "__TEST_MAKE_INNER__",
            min_args=0,
            max_args=0,
            signature="__TEST_MAKE_INNER__()",
            summary="Test.",
            rules="Test.",
            category="Test",
            example=("=__TEST_CURRY__()(3)(4)", 7),
            takes_refs=True,
            array_lifting=False,
        )(_make_inner)
        try:
            self.assertEqual(eval_formula("=__TEST_ADDER__(10)(5)"), 15.0)
            self.assertEqual(eval_formula("=__TEST_CURRY__()(3)(4)"), 7.0)
            # Uninvoked LambdaValue at cell top-level raises #CALC!
            assert_formula_error(self, "=__TEST_ADDER__(10)", "#CALC!")
            # Passing a CELL_ERROR into a lambda lets IFERROR inside handle it, or propagates if used.
            calc = Calculator(lambda s, r, c: None, lambda n: n)
            safe_lam = LambdaValue(("x",), Parser("IFERROR(x, 99)").parse(), {}, "Sheet1")
            calc.env_stack.append({"SAFE": safe_lam})
            self.assertEqual(calc.evaluate(Parser("(SAFE)(1/0)").parse(), "Sheet1"), 99.0)
            calc.env_stack.clear()
        finally:
            for fn in ("__TEST_ADDER__", "__TEST_CURRY__", "__TEST_MAKE_INNER__"):
                REGISTRY.pop(fn, None)
                CATALOG.pop(fn, None)
                SUPPORTED_FUNCTIONS.discard(fn)


class WorkbookSpillIntegrationTests(unittest.TestCase):
    def test_workbook_read_overlays_spilled_cells_and_handles_store_cleanly(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "={10,20;30,40}"},
                        {"row": 1, "col": 4, "source": "=SUM(A1#)"},
                        {"row": 2, "col": 4, "source": "=B1+A2"},
                    ],
                })
                resp = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 4, "c2": 4})
                by_coord = {(c["row"], c["col"]): c for c in resp["cells"]}

                # Anchor cell A1
                self.assertEqual(by_coord[(1, 1)]["kind"], "formula")
                self.assertEqual(by_coord[(1, 1)]["value"], 10.0)
                self.assertEqual(by_coord[(1, 1)]["calculation"], "current")

                # Spilled cells B1, A2, B2
                for coord, expected_val in (((1, 2), 20.0), ((2, 1), 30.0), ((2, 2), 40.0)):
                    cell = by_coord[coord]
                    self.assertEqual(cell["kind"], "spilled")
                    self.assertEqual(cell["value"], expected_val)
                    self.assertEqual(cell["calculation"], "current")
                    self.assertEqual(cell["spill_origin"], "A1")

                # Downstream formulas reading A1# and spilled cells directly
                self.assertEqual(by_coord[(1, 4)]["value"], 100.0)
                self.assertEqual(by_coord[(2, 4)]["value"], 50.0)

                # Coordinates are returned in row-major order.
                coords = [(c["row"], c["col"]) for c in resp["cells"]]
                self.assertEqual(coords, sorted(coords))

                # Spilled formulas are marked unstorable in v9 dh_calc_results (no encoding error).
                sheet_id = book.sheet("Sheet1")
                self.assertEqual(book.store.result((sheet_id, 1, 1)), (False, None))
                self.assertEqual(book.store.result((sheet_id, 1, 4)), (False, None))
                self.assertEqual(book.store.result((sheet_id, 2, 4)), (False, None))

                # Partial viewport only includes spilled cells inside requested rectangle.
                partial = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 2})
                self.assertEqual([(c["row"], c["col"]) for c in partial["cells"]], [(1, 1), (1, 2)])

    def test_workbook_spill_obstruction_recovery_and_error_elements(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "obstruct.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "={1,#DIV/0!}"},
                        {"row": 1, "col": 2, "source": "blocker"},
                    ],
                })
                first = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 2, "c2": 3})["cells"]}
                self.assertEqual(first[(1, 1)]["calculation"], "error")
                self.assertEqual(first[(1, 1)]["display"], "#SPILL!")
                self.assertEqual(first[(1, 2)]["value"], "blocker")

                # Clear blocker; next read must spill cleanly (proving #SPILL! was not stale-cached).
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 1, "col": 2, "source": ""}],
                })
                second = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 2, "c2": 3})["cells"]}
                self.assertEqual(second[(1, 1)]["calculation"], "current")
                self.assertEqual(second[(1, 1)]["value"], 1.0)
                self.assertEqual(second[(1, 2)]["kind"], "spilled")
                self.assertEqual(second[(1, 2)]["calculation"], "error")
                self.assertEqual(second[(1, 2)]["display"], "#DIV/0!")
                self.assertEqual(second[(1, 2)]["spill_origin"], "A1")

    def test_workbook_spilled_temporal_and_non_spill_response_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "temporal_spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "=DATE(2024,1,{1,2})"},
                        {"row": 3, "col": 1, "source": "=1+2"},
                    ],
                })
                resp = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 3, "c2": 3})["cells"]}
                self.assertEqual(resp[(1, 1)]["value"], Temporal("2024-01-01", "date"))
                self.assertEqual(resp[(1, 2)]["kind"], "spilled")
                self.assertEqual(resp[(1, 2)]["value"], Temporal("2024-01-02", "date"))
                self.assertEqual(resp[(1, 2)]["value_kind"], "date")
                self.assertEqual(resp[(1, 2)]["spill_origin"], "A1")

                # Plain cell row 3 has no spill_origin key and stores normally in v9 store.
                self.assertNotIn("spill_origin", resp[(3, 1)])
                self.assertEqual(resp[(3, 1)]["value"], 3.0)
                self.assertEqual(book.store.result((book.sheet("Sheet1"), 3, 1)), (True, 3.0))

    def test_spill_cache_safety_outside_anchor_viewport_and_cross_sheet(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "spill_cache.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "=B11+1"},
                        {"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 100, 10)"},
                    ],
                })
                # Reading ONLY A1:A1 (outside B10 anchor) must prepare B10 first and NOT poison dh_calc_results.
                a1 = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"]
                self.assertEqual(len(a1), 1)
                self.assertEqual(a1[0]["value"], 111.0)
                sheet1_id = book.sheet("Sheet1")
                self.assertEqual(book.store.result((sheet1_id, 1, 1)), (False, None))

                # Reading ONLY spilled cells B11:B12 (outside B10 anchor) must return both spilled cells.
                spilled_only = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 11, "c1": 2, "r2": 12, "c2": 2})["cells"]}
                self.assertEqual(sorted(spilled_only), [(11, 2), (12, 2)])
                self.assertEqual(spilled_only[(11, 2)]["kind"], "spilled")
                self.assertEqual(spilled_only[(11, 2)]["value"], 110)
                self.assertEqual(spilled_only[(11, 2)]["spill_origin"], "B10")
                self.assertEqual(spilled_only[(12, 2)]["kind"], "spilled")
                self.assertEqual(spilled_only[(12, 2)]["value"], 120)
                self.assertEqual(spilled_only[(12, 2)]["spill_origin"], "B10")

                # Cross-sheet spill consumer reading Sheet2!B11 without touching Sheet2 directly.
                book.mutate({
                    "action": "sheet_add",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "name": "Sheet2",
                })
                book.mutate({
                    "action": "edit",
                    "sheet": "Sheet2",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 200, 5)"}],
                })
                book.mutate({
                    "action": "edit",
                    "sheet": "Sheet1",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 2, "col": 1, "source": "=Sheet2!B11+1"}],
                })
                a2 = book.read("Sheet1", {"r1": 2, "c1": 1, "r2": 2, "c2": 1})["cells"]
                self.assertEqual(a2[0]["value"], 206.0)
                self.assertEqual(book.store.result((sheet1_id, 2, 1)), (False, None))

    def test_obstructed_spill_and_scalar_to_spill_transition_never_serve_stale_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "spill_transition.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 1, "source": "=B11+1"},
                        {"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 100, 10)"},
                        {"row": 12, "col": 2, "source": "blocker"},
                    ],
                })
                sheet_id = book.sheet("Sheet1")
                # B12 obstructs B10, so A1 reads blank B11 -> 1.0, and must NOT be cached.
                self.assertEqual(book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]["value"], 1.0)
                self.assertEqual(book.store.result((sheet_id, 1, 1)), (False, None))

                # Clear B12 (not a static precedent of A1): A1 must now see spilled 110 -> 111.0.
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 12, "col": 2, "source": ""}],
                })
                self.assertEqual(book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]["value"], 111.0)

                # Scalar-to-spill transition controlled by C1.
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 3, "source": "FALSE"},
                        {"row": 10, "col": 2, "source": "=IF(C1, SEQUENCE(3, 1, 100, 10), 10)"},
                    ],
                })
                self.assertEqual(book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]["value"], 1.0)
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 1, "col": 3, "source": "TRUE"}],
                })
                self.assertEqual(book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]["value"], 111.0)

    def test_summary_read_workbook_and_xlsx_ods_exports_for_spilled_cells(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "spill_export.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [{"row": 10, "col": 2, "source": "=SEQUENCE(3, 1, 100, 10)"}],
                })
                # Summary over anchor + spilled cells
                full_sum = book.summary("Sheet1", {"r1": 10, "c1": 2, "r2": 12, "c2": 2})
                self.assertEqual(full_sum["count"], 3)
                self.assertEqual(full_sum["numeric_count"], 3)
                self.assertEqual(full_sum["sum"], 330.0)
                self.assertEqual(full_sum["average"], 110.0)

                # Summary over spilled cells only (excluding anchor B10)
                spilled_sum = book.summary("Sheet1", {"r1": 11, "c1": 2, "r2": 12, "c2": 2})
                self.assertEqual(spilled_sum["count"], 2)
                self.assertEqual(spilled_sum["numeric_count"], 2)
                self.assertEqual(spilled_sum["sum"], 230.0)
                self.assertEqual(spilled_sum["average"], 115.0)

                # read_workbook includes spilled cells
                wb_snap = book.read_workbook()
                by_coord = {(c["row"], c["col"]): c for c in wb_snap["sheets"][0]["cells"]}
                self.assertEqual(sorted(by_coord), [(10, 2), (11, 2), (12, 2)])
                self.assertEqual(by_coord[(10, 2)]["value"], 100)
                self.assertEqual(by_coord[(11, 2)]["kind"], "spilled")
                self.assertEqual(by_coord[(11, 2)]["value"], 110)
                self.assertEqual(by_coord[(12, 2)]["kind"], "spilled")
                self.assertEqual(by_coord[(12, 2)]["value"], 120)

                # XLSX values export writes B10, B11, B12
                x_vals = xlsx_export(wb_snap, {"mode": "values"})
                x_vals_prev = xlsx_preview({"file_base64": x_vals["file_base64"], "mode": "values"})
                x_vals_map = {(c["row"], c["col"]): c["source"] for c in x_vals_prev["cells"]}
                self.assertEqual(x_vals_map, {(10, 2): "100", (11, 2): "110", (12, 2): "120"})

                # XLSX formulas export writes ONLY anchor B10 (no blocking literals at B11/B12)
                x_forms = xlsx_export(wb_snap, {"mode": "formulas"})
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(x_forms["file_base64"]))) as zf:
                    sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode()
                self.assertIn('r="B10"', sheet_xml)
                self.assertNotIn('r="B11"', sheet_xml)
                self.assertNotIn('r="B12"', sheet_xml)

                # Re-importing XLSX formula export into a fresh workbook recalculates cleanly without #SPILL!
                x_forms_prev = xlsx_preview({"file_base64": x_forms["file_base64"], "mode": "formulas"})
                with closing(Workbook(Path(temp) / "reimport_xlsx.dhwb", create=True)) as reimp:
                    reimp.mutate({
                        "action": "edit",
                        "operation_id": "reimp",
                        "expected_state": reimp.state(),
                        "cells": x_forms_prev["cells"],
                    })
                    got = {(c["row"], c["col"]): c for c in reimp.read("Sheet1", {"r1": 10, "c1": 2, "r2": 12, "c2": 2})["cells"]}
                    self.assertEqual(got[(10, 2)]["value"], 100)
                    self.assertEqual(got[(11, 2)]["value"], 110)
                    self.assertEqual(got[(12, 2)]["value"], 120)

                # ODS values export writes B10, B11, B12
                o_vals = ods_export(wb_snap, {"mode": "values"})
                o_vals_prev = ods_preview({"file_base64": o_vals["file_base64"], "mode": "values"})
                o_vals_map = {(c["row"], c["col"]): c["source"] for c in o_vals_prev["cells"]}
                self.assertEqual(o_vals_map, {(10, 2): "100", (11, 2): "110", (12, 2): "120"})

                # ODS formulas export omits spilled cells so Calc does not hit obstruction
                o_forms = ods_export(wb_snap, {"mode": "formulas"})
                o_forms_prev = ods_preview({"file_base64": o_forms["file_base64"], "mode": "formulas"})
                self.assertEqual([(c["row"], c["col"]) for c in o_forms_prev["cells"]], [(10, 2)])

    def test_deterministic_spill_collision_order_independent_of_observer_position(self):
        with tempfile.TemporaryDirectory() as temp:
            results = []
            for observer_col in (1, 5):  # A1 vs E1
                with closing(Workbook(Path(temp) / f"collide_{observer_col}.dhwb", create=True)) as book:
                    book.mutate({
                        "action": "edit",
                        "operation_id": str(uuid.uuid4()),
                        "expected_state": book.state(),
                        "cells": [
                            {"row": 1, "col": observer_col, "source": "=SUM(A2#)"},
                            {"row": 1, "col": 2, "source": "={10;20}"},  # B1 -> B1:B2
                            {"row": 2, "col": 1, "source": "={1,2}"},    # A2 -> A2:B2 (collides at B2)
                        ],
                    })
                    cells = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 2, "c2": 5})["cells"]}
                    results.append((
                        cells[(1, 2)]["calculation"],
                        cells[(1, 2)]["value"],
                        cells[(2, 2)]["kind"],
                        cells[(2, 2)]["value"],
                        cells[(2, 1)]["calculation"],
                        cells[(2, 1)]["display"],
                        cells[(1, observer_col)]["calculation"],
                        cells[(1, observer_col)]["display"],
                    ))
            expected = ("current", 10.0, "spilled", 20.0, "error", "#SPILL!", "error", "#SPILL!")
            self.assertEqual(results[0], expected)
            self.assertEqual(results[1], expected)

    def test_top_level_index_and_offset_spill_in_workbook(self):
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "ref_spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 1, "col": 2, "source": "10"},
                        {"row": 1, "col": 3, "source": "20"},
                        {"row": 2, "col": 2, "source": "30"},
                        {"row": 2, "col": 3, "source": "40"},
                        {"row": 1, "col": 5, "source": "=INDEX(B1:C2, 0, 2)"},
                        {"row": 1, "col": 7, "source": "=OFFSET(B1, 0, 0, 2, 1)"},
                        {"row": 4, "col": 1, "source": "=B1:B2"},
                    ],
                })
                # Outside-anchor viewport read finds spilled E2 and G2
                row2 = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 2, "c1": 5, "r2": 2, "c2": 7})["cells"]}
                self.assertEqual(row2[(2, 5)]["kind"], "spilled")
                self.assertEqual(row2[(2, 5)]["value"], 40.0)
                self.assertEqual(row2[(2, 5)]["spill_origin"], "E1")
                self.assertEqual(row2[(2, 7)]["kind"], "spilled")
                self.assertEqual(row2[(2, 7)]["value"], 30.0)
                self.assertEqual(row2[(2, 7)]["spill_origin"], "G1")

                full = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 4, "c2": 7})["cells"]}
                self.assertEqual(full[(1, 5)]["value"], 20.0)
                self.assertEqual(full[(2, 5)]["value"], 40.0)
                self.assertEqual(full[(1, 7)]["value"], 10.0)
                self.assertEqual(full[(2, 7)]["value"], 30.0)
                # Bare range still raises #VALUE!
                self.assertEqual(full[(4, 1)]["calculation"], "error")
                self.assertEqual(full[(4, 1)]["display"], "#VALUE!")

                sheet_id = book.sheet("Sheet1")
                self.assertEqual(book.store.result((sheet_id, 1, 5)), (False, None))
                self.assertEqual(book.store.result((sheet_id, 1, 7)), (False, None))

    def test_interchange_local_formula_and_native_to_ods_extended_refs(self):
        # Whole-row/col, dynamic ':', and '#' allowed when bounds is None, rejected for selection bounds.
        for src in ("=SUM(A:B)", "=SUM(1:3)", "=SUM(A1:INDEX(A1:A5,3))", "=SUM(A1#)"):
            with self.subTest(src=src):
                self.assertEqual(local_formula(src), src)
                with self.assertRaises(EngineError):
                    local_formula(src, bounds=[1, 1, 5, 5])
        self.assertEqual(local_formula("=SUM(Sheet2!A:B)", sheet_names=["Sheet1", "Sheet2"]), "=SUM(Sheet2!A:B)")
        with self.assertRaises(EngineError):
            local_formula("=SUM(Missing!A:B)", sheet_names=["Sheet1"])

        # Implicit intersection '@' allowed with bounds checked on inner refs.
        self.assertEqual(local_formula("=@A1:A3"), "=@A1:A3")
        self.assertEqual(local_formula("=@A1:A3", bounds=[1, 1, 3, 1]), "=@A1:A3")
        with self.assertRaises(EngineError):
            local_formula("=@A1:A3", bounds=[1, 1, 2, 1])

        # OpenFormula translation for whole-row/column refs; '@' and '#' rejected cleanly for ODS.
        self.assertEqual(native_to_ods("=SUM(A:B)"), "of:=SUM([.A:.B])")
        self.assertEqual(native_to_ods("=SUM($A:$B)"), "of:=SUM([.$A:.$B])")
        self.assertEqual(native_to_ods("=SUM(1:3)"), "of:=SUM([.1:.3])")
        self.assertEqual(
            native_to_ods("=SUM(Sheet2!A:B)", sheet_names=["Sheet1", "Sheet2"]),
            "of:=SUM([$'Sheet2'.A:$'Sheet2'.B])",
        )
        for ods_bad in ("=SUM(A1#)", "=@A1:A3"):
            with self.subTest(ods_bad=ods_bad), self.assertRaises(EngineError):
                native_to_ods(ods_bad)


if __name__ == "__main__":
    unittest.main()
