# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Excel trigonometric and hyperbolic functions (Phase 1, Worker 1B)."""

from contextlib import closing
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.temporal import Temporal

from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)

load_module("fn_trig")

EXPECTED_TRIG_FUNCTIONS = {
    "ACOS",
    "ACOSH",
    "ACOT",
    "ACOTH",
    "ASIN",
    "ASINH",
    "ATAN",
    "ATAN2",
    "ATANH",
    "COS",
    "COSH",
    "COT",
    "COTH",
    "CSC",
    "CSCH",
    "DEGREES",
    "RADIANS",
    "SEC",
    "SECH",
    "SIN",
    "SINH",
    "TAN",
    "TANH",
}

EXPECTED_XLFN_FUNCTIONS = {"ACOT", "ACOTH", "COT", "COTH", "CSC", "CSCH", "SEC", "SECH"}


class TrigRegistrationAndCatalogTests(unittest.TestCase):
    def test_all_23_functions_registered_with_expected_metadata(self):
        mod = load_module("fn_trig")
        registered = {
            name: spec
            for name, spec in REGISTRY.items()
            if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(set(registered), EXPECTED_TRIG_FUNCTIONS)
        self.assertEqual(len(registered), 23)
        for name, spec in registered.items():
            self.assertFalse(spec.volatile, name)
            self.assertFalse(spec.dynamic_precedents, name)
            expected_xlfn = "_xlfn." if name in EXPECTED_XLFN_FUNCTIONS else None
            self.assertEqual(spec.xlfn, expected_xlfn, name)
            if name == "ATAN2":
                self.assertEqual((spec.min_args, spec.max_args), (2, 2))
            else:
                self.assertEqual((spec.min_args, spec.max_args), (1, 1))

    def test_verify_module_catalog_and_exact_equality(self):
        verify_module_catalog(self, "fn_trig")
        # Also verify strict assertEqual on every catalog example (matching tests/test_function_catalog.py).
        mod = load_module("fn_trig")
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for spec in sorted(specs, key=lambda s: s.name):
                for example in spec.examples:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"exact-{idx}",
                            "expected_state": book.state(),
                            "cells": [*example.get("inputs", []), {"row": 1, "col": 1, "source": example["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")


class AngleConversionTests(unittest.TestCase):
    def test_degrees_and_radians_values(self):
        self.assertEqual(eval_formula("=DEGREES(0)"), 0.0)
        self.assertEqual(eval_formula("=RADIANS(0)"), 0.0)
        assert_excel_close(self, eval_formula("=DEGREES(A1)", {"A1": math.pi}), 180.0)
        assert_excel_close(self, eval_formula("=DEGREES(A1)", {"A1": -math.pi / 2}), -90.0)
        assert_excel_close(self, eval_formula("=DEGREES(A1)", {"A1": 2 * math.pi}), 360.0)
        assert_excel_close(self, eval_formula("=RADIANS(180)"), math.pi)
        assert_excel_close(self, eval_formula("=RADIANS(-90)"), -math.pi / 2)
        assert_excel_close(self, eval_formula("=RADIANS(45)"), math.pi / 4)
        assert_excel_close(self, eval_formula("=RADIANS(360)"), 2 * math.pi)

    def test_degrees_overflow(self):
        assert_formula_error(self, "=DEGREES(1E308)", "#NUM!")
        assert_formula_error(self, "=DEGREES(-1E308)", "#NUM!")


class CircularTrigTests(unittest.TestCase):
    def test_sin_cos_tan_special_angles(self):
        self.assertEqual(eval_formula("=SIN(0)"), 0.0)
        self.assertEqual(eval_formula("=COS(0)"), 1.0)
        self.assertEqual(eval_formula("=TAN(0)"), 0.0)

        cases = [
            (math.pi / 6, 0.5, math.sqrt(3) / 2, 1 / math.sqrt(3)),
            (math.pi / 4, math.sqrt(2) / 2, math.sqrt(2) / 2, 1.0),
            (math.pi / 3, math.sqrt(3) / 2, 0.5, math.sqrt(3)),
            (math.pi / 2, 1.0, 0.0, None),
            (-math.pi / 2, -1.0, 0.0, None),
            (math.pi, 0.0, -1.0, 0.0),
            (-math.pi / 4, -math.sqrt(2) / 2, math.sqrt(2) / 2, -1.0),
        ]
        for angle, exp_sin, exp_cos, exp_tan in cases:
            with self.subTest(angle=angle):
                assert_excel_close(self, eval_formula("=SIN(A1)", {"A1": angle}), exp_sin)
                assert_excel_close(self, eval_formula("=COS(A1)", {"A1": angle}), exp_cos)
                if exp_tan is not None:
                    assert_excel_close(self, eval_formula("=TAN(A1)", {"A1": angle}), exp_tan)

    def test_cot_csc_sec_special_angles(self):
        self.assertEqual(eval_formula("=SEC(0)"), 1.0)
        cases = [
            (math.pi / 6, math.sqrt(3), 2.0, 2.0 / math.sqrt(3)),
            (math.pi / 4, 1.0, math.sqrt(2), math.sqrt(2)),
            (math.pi / 3, 1.0 / math.sqrt(3), 2.0 / math.sqrt(3), 2.0),
            (-math.pi / 4, -1.0, -math.sqrt(2), math.sqrt(2)),
            (math.pi / 2, 0.0, 1.0, None),
            (-math.pi / 2, 0.0, -1.0, None),
            (math.pi, None, None, -1.0),
        ]
        for angle, exp_cot, exp_csc, exp_sec in cases:
            with self.subTest(angle=angle):
                if exp_cot is not None:
                    assert_excel_close(self, eval_formula("=COT(A1)", {"A1": angle}), exp_cot)
                if exp_csc is not None:
                    assert_excel_close(self, eval_formula("=CSC(A1)", {"A1": angle}), exp_csc)
                if exp_sec is not None:
                    assert_excel_close(self, eval_formula("=SEC(A1)", {"A1": angle}), exp_sec)

    def test_large_arguments_use_exact_stdlib_math(self):
        large = float(2**28)
        assert_excel_close(self, eval_formula("=SIN(A1)", {"A1": large}), math.sin(large))
        assert_excel_close(self, eval_formula("=COS(A1)", {"A1": large}), math.cos(large))
        assert_excel_close(self, eval_formula("=TAN(A1)", {"A1": large}), math.tan(large))
        assert_excel_close(self, eval_formula("=COT(A1)", {"A1": large}), math.cos(large) / math.sin(large))
        assert_excel_close(self, eval_formula("=CSC(A1)", {"A1": large}), 1.0 / math.sin(large))
        assert_excel_close(self, eval_formula("=SEC(A1)", {"A1": large}), 1.0 / math.cos(large))

    def test_circular_domain_and_overflow_errors(self):
        assert_formula_error(self, "=COT(0)", "#DIV/0!")
        assert_formula_error(self, "=COT(-0)", "#DIV/0!")
        assert_formula_error(self, "=CSC(0)", "#DIV/0!")
        assert_formula_error(self, "=CSC(-0)", "#DIV/0!")
        assert_formula_error(self, "=COT(1E-309)", "#NUM!")
        assert_formula_error(self, "=CSC(1E-309)", "#NUM!")


class InverseCircularTrigTests(unittest.TestCase):
    def test_asin_acos_atan_values_and_boundaries(self):
        self.assertEqual(eval_formula("=ASIN(0)"), 0.0)
        self.assertEqual(eval_formula("=ACOS(1)"), 0.0)
        self.assertEqual(eval_formula("=ATAN(0)"), 0.0)

        assert_excel_close(self, eval_formula("=ASIN(1)"), math.pi / 2)
        assert_excel_close(self, eval_formula("=ASIN(-1)"), -math.pi / 2)
        assert_excel_close(self, eval_formula("=ASIN(0.5)"), math.pi / 6)
        assert_excel_close(self, eval_formula("=ASIN(-0.5)"), -math.pi / 6)

        assert_excel_close(self, eval_formula("=ACOS(0)"), math.pi / 2)
        assert_excel_close(self, eval_formula("=ACOS(-1)"), math.pi)
        assert_excel_close(self, eval_formula("=ACOS(0.5)"), math.pi / 3)
        assert_excel_close(self, eval_formula("=ACOS(-0.5)"), 2 * math.pi / 3)

        assert_excel_close(self, eval_formula("=ATAN(1)"), math.pi / 4)
        assert_excel_close(self, eval_formula("=ATAN(-1)"), -math.pi / 4)
        assert_excel_close(self, eval_formula("=ATAN(1E100)"), math.pi / 2)
        assert_excel_close(self, eval_formula("=ATAN(-1E100)"), -math.pi / 2)

    def test_atan2_excel_xy_argument_order_and_quadrants(self):
        # Excel ATAN2(x_num, y_num) is the reverse of Python math.atan2(y, x).
        cases = [
            (1, 0, 0.0),
            (0, 1, math.pi / 2),
            (-1, 0, math.pi),
            (0, -1, -math.pi / 2),
            (1, 1, math.pi / 4),
            (-1, 1, 3 * math.pi / 4),
            (-1, -1, -3 * math.pi / 4),
            (1, -1, -math.pi / 4),
            (1, math.sqrt(3), math.pi / 3),
            (math.sqrt(3), 1, math.pi / 6),
            (-1, math.sqrt(3), 2 * math.pi / 3),
            (math.sqrt(3), -1, -math.pi / 6),
        ]
        for x, y, expected in cases:
            with self.subTest(x=x, y=y):
                assert_excel_close(self, eval_formula("=ATAN2(A1,B1)", {"A1": x, "B1": y}), expected)

        assert_formula_error(self, "=ATAN2(0,0)", "#DIV/0!")
        assert_formula_error(self, "=ATAN2(A1,B1)", "#DIV/0!", {})

    def test_acot_principal_value_in_zero_to_pi(self):
        # ACOT(x) must lie in (0, pi), never negative for x < 0.
        cases = [
            (0.0, math.pi / 2),
            (1.0, math.pi / 4),
            (-1.0, 3 * math.pi / 4),
            (math.sqrt(3), math.pi / 6),
            (-math.sqrt(3), 5 * math.pi / 6),
            (2.0, math.pi / 2 - math.atan(2.0)),
            (-2.0, math.pi / 2 - math.atan(-2.0)),
            (1e16, 1e-16),
            (-1e16, math.pi),
        ]
        for x, expected in cases:
            with self.subTest(x=x):
                actual = eval_formula("=ACOT(A1)", {"A1": x})
                self.assertGreater(actual, 0.0)
                self.assertLessEqual(actual, math.pi)
                assert_excel_close(self, actual, expected)

    def test_inverse_circular_domain_errors(self):
        for bad in (1.000001, -1.000001, 2, -2, 1e10):
            assert_formula_error(self, "=ASIN(A1)", "#NUM!", {"A1": bad})
            assert_formula_error(self, "=ACOS(A1)", "#NUM!", {"A1": bad})


class HyperbolicTrigTests(unittest.TestCase):
    def test_sinh_cosh_tanh_values(self):
        self.assertEqual(eval_formula("=SINH(0)"), 0.0)
        self.assertEqual(eval_formula("=COSH(0)"), 1.0)
        self.assertEqual(eval_formula("=TANH(0)"), 0.0)

        for x in (-5.0, -2.0, -1.0, -0.5, 0.5, 1.0, 2.0, 5.0):
            with self.subTest(x=x):
                assert_excel_close(self, eval_formula("=SINH(A1)", {"A1": x}), math.sinh(x))
                assert_excel_close(self, eval_formula("=COSH(A1)", {"A1": x}), math.cosh(x))
                assert_excel_close(self, eval_formula("=TANH(A1)", {"A1": x}), math.tanh(x))

        self.assertEqual(eval_formula("=TANH(1000)"), 1.0)
        self.assertEqual(eval_formula("=TANH(-1000)"), -1.0)

    def test_coth_csch_sech_values_and_large_arguments(self):
        self.assertEqual(eval_formula("=SECH(0)"), 1.0)

        for x in (-5.0, -2.0, -1.0, -0.5, 0.5, 1.0, 2.0, 5.0):
            with self.subTest(x=x):
                assert_excel_close(self, eval_formula("=COTH(A1)", {"A1": x}), 1.0 / math.tanh(x))
                assert_excel_close(self, eval_formula("=CSCH(A1)", {"A1": x}), 1.0 / math.sinh(x))
                assert_excel_close(self, eval_formula("=SECH(A1)", {"A1": x}), 1.0 / math.cosh(x))

        # Large |x| should converge cleanly without intermediate sinh/cosh overflow.
        self.assertEqual(eval_formula("=COTH(1000)"), 1.0)
        self.assertEqual(eval_formula("=COTH(-1000)"), -1.0)
        self.assertEqual(eval_formula("=CSCH(1000)"), 0.0)
        self.assertEqual(eval_formula("=CSCH(-1000)"), 0.0)
        self.assertEqual(eval_formula("=SECH(1000)"), 0.0)
        self.assertEqual(eval_formula("=SECH(-1000)"), 0.0)

        # Transition near |x| = 700 stays accurate.
        assert_excel_close(self, eval_formula("=CSCH(705)"), 2.0 * math.exp(-705))
        assert_excel_close(self, eval_formula("=CSCH(-705)"), -2.0 * math.exp(-705))
        assert_excel_close(self, eval_formula("=SECH(705)"), 2.0 * math.exp(-705))

    def test_hyperbolic_domain_and_overflow_errors(self):
        assert_formula_error(self, "=COTH(0)", "#DIV/0!")
        assert_formula_error(self, "=CSCH(0)", "#DIV/0!")
        assert_formula_error(self, "=SINH(1000)", "#NUM!")
        assert_formula_error(self, "=SINH(-1000)", "#NUM!")
        assert_formula_error(self, "=COSH(1000)", "#NUM!")
        assert_formula_error(self, "=COSH(-1000)", "#NUM!")
        assert_formula_error(self, "=COTH(1E-309)", "#NUM!")
        assert_formula_error(self, "=CSCH(1E-309)", "#NUM!")


class InverseHyperbolicTrigTests(unittest.TestCase):
    def test_asinh_acosh_atanh_acoth_values(self):
        self.assertEqual(eval_formula("=ASINH(0)"), 0.0)
        self.assertEqual(eval_formula("=ACOSH(1)"), 0.0)
        self.assertEqual(eval_formula("=ATANH(0)"), 0.0)

        for x in (-1e100, -10.0, -1.0, -0.5, 0.5, 1.0, 10.0, 1e100):
            assert_excel_close(self, eval_formula("=ASINH(A1)", {"A1": x}), math.asinh(x))

        for x in (1.0, 1.0001, 2.0, 10.0, 1e100):
            assert_excel_close(self, eval_formula("=ACOSH(A1)", {"A1": x}), math.acosh(x))

        for x in (-0.999, -0.5, -0.1, 0.1, 0.5, 0.999):
            assert_excel_close(self, eval_formula("=ATANH(A1)", {"A1": x}), math.atanh(x))

        for x in (-1e100, -1e16, -10.0, -2.0, -1.5, -1.0001, 1.0001, 1.5, 2.0, 10.0, 1e16, 1e100):
            expected = 0.5 * math.log((x + 1.0) / (x - 1.0)) if abs(x) < 2.0 else math.atanh(1.0 / x)
            assert_excel_close(self, eval_formula("=ACOTH(A1)", {"A1": x}), expected)

    def test_inverse_hyperbolic_domain_errors(self):
        for bad in (0.999999, 0.0, -1.0, -100.0):
            assert_formula_error(self, "=ACOSH(A1)", "#NUM!", {"A1": bad})
        for bad in (-2.0, -1.0, 1.0, 2.0):
            assert_formula_error(self, "=ATANH(A1)", "#NUM!", {"A1": bad})
        for bad in (-1.0, -0.5, 0.0, 0.5, 1.0):
            assert_formula_error(self, "=ACOTH(A1)", "#NUM!", {"A1": bad})


class TrigIdentityAndEdgeCaseTests(unittest.TestCase):
    def test_trigonometric_and_hyperbolic_identities(self):
        for x in (-2.3, -0.7, 0.4, 1.1, 2.7):
            cells = {"A1": x}
            with self.subTest(x=x):
                assert_excel_close(self, eval_formula("=SIN(A1)^2 + COS(A1)^2", cells), 1.0)
                assert_excel_close(self, eval_formula("=1 + TAN(A1)^2 - SEC(A1)^2", cells), 0.0)
                assert_excel_close(self, eval_formula("=1 + COT(A1)^2 - CSC(A1)^2", cells), 0.0)
                assert_excel_close(self, eval_formula("=TAN(A1) * COT(A1)", cells), 1.0)
                assert_excel_close(self, eval_formula("=SIN(A1) * CSC(A1)", cells), 1.0)
                assert_excel_close(self, eval_formula("=COS(A1) * SEC(A1)", cells), 1.0)
                assert_excel_close(self, eval_formula("=COSH(A1)^2 - SINH(A1)^2", cells), 1.0)
                assert_excel_close(self, eval_formula("=1 - TANH(A1)^2 - SECH(A1)^2", cells), 0.0)
                assert_excel_close(self, eval_formula("=COTH(A1)^2 - CSCH(A1)^2", cells), 1.0)
                assert_excel_close(self, eval_formula("=ACOT(A1) + ACOT(-A1)", cells), math.pi)
                assert_excel_close(self, eval_formula("=DEGREES(RADIANS(A1))", cells), x)
                assert_excel_close(self, eval_formula("=RADIANS(DEGREES(A1))", cells), x)

        # Round-trip inverse identities
        for x in (-0.8, -0.25, 0.0, 0.25, 0.8):
            assert_excel_close(self, eval_formula("=SIN(ASIN(A1))", {"A1": x}), x)
            assert_excel_close(self, eval_formula("=COS(ACOS(A1))", {"A1": x}), x)
            assert_excel_close(self, eval_formula("=TANH(ATANH(A1))", {"A1": x}), x)
        for x in (-3.5, -0.5, 0.5, 3.5):
            assert_excel_close(self, eval_formula("=TAN(ATAN(A1))", {"A1": x}), x)
            assert_excel_close(self, eval_formula("=COT(ACOT(A1))", {"A1": x}), x)
            assert_excel_close(self, eval_formula("=SINH(ASINH(A1))", {"A1": x}), x)
        for x in (1.2, 2.5, 6.0):
            assert_excel_close(self, eval_formula("=COSH(ACOSH(A1))", {"A1": x}), x)
            assert_excel_close(self, eval_formula("=COTH(ACOTH(A1))", {"A1": x}), x)
            assert_excel_close(self, eval_formula("=COTH(ACOTH(-A1))", {"A1": x}), -x)

    def test_negative_zero_normalized_to_positive_zero(self):
        zero_formulas = [
            "=SIN(-0)",
            "=TAN(-0)",
            "=ASIN(-0)",
            "=ATAN(-0)",
            "=ATAN2(1,-0)",
            "=SINH(-0)",
            "=TANH(-0)",
            "=ASINH(-0)",
            "=ATANH(-0)",
            "=DEGREES(-0)",
            "=RADIANS(-0)",
            "=CSCH(-1000)",
        ]
        for formula in zero_formulas:
            with self.subTest(formula=formula):
                val = eval_formula(formula)
                self.assertEqual(val, 0.0)
                self.assertEqual(math.copysign(1.0, val), 1.0)

    def test_coercion_references_arity_and_error_propagation(self):
        # Blank coerces to 0
        self.assertEqual(eval_formula("=SIN(A1)", {}), 0.0)
        self.assertEqual(eval_formula("=COS(A1)", {}), 1.0)
        assert_formula_error(self, "=COT(A1)", "#DIV/0!", {})

        # Booleans coerce to 1 / 0
        assert_excel_close(self, eval_formula("=SIN(TRUE)"), math.sin(1.0))
        self.assertEqual(eval_formula("=SIN(FALSE)"), 0.0)
        self.assertEqual(eval_formula("=ACOS(TRUE)"), 0.0)
        self.assertEqual(eval_formula("=ATAN2(TRUE,FALSE)"), 0.0)

        # Numeric text is parsed; non-numeric text returns #VALUE!
        self.assertEqual(eval_formula('=COS("0")'), 1.0)
        assert_excel_close(self, eval_formula('=ASIN(" 0.5 ")'), math.pi / 6)
        assert_excel_close(self, eval_formula('=ATAN2("0", "1")'), math.pi / 2)
        assert_formula_error(self, '=SIN("abc")', "#VALUE!")
        assert_formula_error(self, '=ATAN2(1,"abc")', "#VALUE!")

        # Temporal coerces to serial number
        t = Temporal("12:00:00", "time")
        assert_excel_close(self, eval_formula("=ASIN(A1)", {"A1": t}), math.pi / 6)

        # Single-cell ref & intersection work; ranges & unions return #VALUE!
        cells = {"A1": 0, "B1": 1, "A2": 2, "B2": 0}
        self.assertEqual(eval_formula("=COS(A2:B2 B1:B2)", cells), 1.0)
        assert_formula_error(self, "=SIN(A1:B1)", "#VALUE!", cells)
        assert_formula_error(self, "=SIN((A1,B1))", "#VALUE!", cells)
        assert_formula_error(self, "=SIN(A1:A2 B1:B2)", "#NULL!", cells)

        # Errors propagate untouched
        for code in ("#DIV/0!", "#N/A", "#VALUE!", "#REF!", "#NUM!", "#NAME?", "#NULL!"):
            assert_formula_error(self, f"=SIN({code})", code)
            assert_formula_error(self, f"=ATAN2(1,{code})", code)

        # Arity errors
        assert_formula_error(self, "=SIN()", "#NAME?")
        assert_formula_error(self, "=SIN(1,2)", "#NAME?")
        assert_formula_error(self, "=ATAN2(1)", "#NAME?")
        assert_formula_error(self, "=ATAN2(1,2,3)", "#NAME?")
        assert_formula_error(self, "=ATAN2(1,)", "#VALUE!")


if __name__ == "__main__":
    unittest.main()
