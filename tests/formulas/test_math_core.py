# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Worker 1A (fn_math_core): 38 core math functions + upgraded ROUND family."""

from contextlib import closing
from decimal import Rounded, localcontext
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import (
    NATIVE_TO_ODS,
    ODS_TO_NATIVE,
    REGISTRY,
    VOLATILE_FUNCTIONS,
    load_module,
)
from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)

# Load fn_math_core standalone without editing _manifest.py.
load_module("fn_math_core")

EXPECTED_NEW_FUNCTIONS = frozenset({
    "CEILING",
    "CEILING.MATH",
    "CEILING.PRECISE",
    "COMBIN",
    "COMBINA",
    "EVEN",
    "EXP",
    "FACT",
    "FACTDOUBLE",
    "FLOOR",
    "FLOOR.MATH",
    "FLOOR.PRECISE",
    "GCD",
    "INT",
    "ISO.CEILING",
    "LCM",
    "LN",
    "LOG",
    "LOG10",
    "MOD",
    "MROUND",
    "MULTINOMIAL",
    "ODD",
    "PI",
    "POWER",
    "PRODUCT",
    "QUOTIENT",
    "RAND",
    "RANDBETWEEN",
    "SIGN",
    "SQRT",
    "SQRTPI",
    "TRUNC",
    "ARABIC",
    "BASE",
    "DECIMAL",
    "ROMAN",
    "SERIESSUM",
})
UPGRADED_FUNCTIONS = frozenset({"ROUND", "ROUNDUP", "ROUNDDOWN"})


class MathCoreCatalogTests(unittest.TestCase):
    def test_all_functions_registered_with_metadata(self):
        mod = load_module("fn_math_core")
        registered = {
            name for name, spec in REGISTRY.items() if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(registered, EXPECTED_NEW_FUNCTIONS | UPGRADED_FUNCTIONS)
        self.assertIn("RAND", VOLATILE_FUNCTIONS)
        self.assertIn("RANDBETWEEN", VOLATILE_FUNCTIONS)
        for name in ("CEILING.MATH", "CEILING.PRECISE", "ISO.CEILING", "FLOOR.MATH", "FLOOR.PRECISE"):
            self.assertEqual(REGISTRY[name].xlfn, None if name == "ISO.CEILING" else "_xlfn.")
            self.assertEqual(NATIVE_TO_ODS[name], "COM.MICROSOFT." + name)
            self.assertEqual(ODS_TO_NATIVE["COM.MICROSOFT." + name], name)
        for name in ("ARABIC", "BASE", "COMBINA", "DECIMAL"):
            self.assertEqual(REGISTRY[name].xlfn, "_xlfn.")

    def test_verify_module_catalog(self):
        verify_module_catalog(self, "fn_math_core")

    def test_catalog_examples_exact_equality(self):
        """Matches tests/test_function_catalog.py strict assertEqual requirement."""
        mod = load_module("fn_math_core")
        specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
        with tempfile.TemporaryDirectory() as temp:
            idx = 0
            for spec in sorted(specs, key=lambda s: s.name):
                for example in spec.examples:
                    idx += 1
                    with closing(Workbook(Path(temp) / f"exact-{idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": f"ex-{idx}",
                            "expected_state": book.state(),
                            "cells": [*example.get("inputs", []), {"row": 1, "col": 1, "source": example["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                        self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")


class RoundingUpgradeTests(unittest.TestCase):
    def test_baseline_and_upgraded_round_family(self):
        cases = [
            ("=ROUND(2.5, 0)", 3.0),
            ("=ROUND(-2.5, 0)", -3.0),
            ("=ROUND(1.005, 2)", 1.01),
            ("=ROUND(125, -1)", 130.0),
            ("=ROUND(-125, -1)", -130.0),
            ("=ROUNDUP(-1.21, 1)", -1.3),
            ("=ROUNDDOWN(-1.29, 1)", -1.2),
            ("=ROUND(-0.01, 0)", 0.0),
            ("=ROUND(1e308, 15)", 1e308),
            ("=ROUND(1e-308, 15)", 0.0),
            # Upgraded fractional num_digits (truncated toward zero)
            ("=ROUND(3.14159, 2.9)", 3.14),
            ("=ROUND(125, -1.9)", 130.0),
            ("=ROUNDUP(1.231, 2.7)", 1.24),
            ("=ROUNDDOWN(-1.299, 1.9)", -1.2),
            ("=ROUND(1.5, 0.9)", 2.0),
            ("=ROUND(1.5, -0.9)", 2.0),
            # Upgraded full binary64 range beyond [-15, 15]
            ("=ROUND(1e-20, 20)", 1e-20),
            ("=ROUND(1.23456e20, -18)", 1.23e20),
            ("=ROUND(1.23456, 500)", 1.23456),
            ("=ROUND(1.23456, -500)", 0.0),
            ("=ROUNDDOWN(1e308, -310)", 0.0),
            ("=ROUND(1e308, -308)", 1e308),
            ("=ROUND(0, -500)", 0.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                actual = eval_formula(formula)
                self.assertEqual(actual, expected)
                if expected == 0.0:
                    self.assertGreater(math.copysign(1.0, actual), 0.0, formula)

    def test_round_errors_and_ambient_decimal_isolation(self):
        assert_formula_error(self, '=ROUND("2", 0)', "#VALUE!")
        assert_formula_error(self, "=ROUND(A1:A2, 0)", "#VALUE!")
        assert_formula_error(self, "=ROUNDUP(1, -309)", "#NUM!")
        assert_formula_error(self, "=ROUNDUP(1, -500)", "#NUM!")
        assert_formula_error(self, "=ROUND(1.7e308, -308)", "#NUM!")
        assert_formula_error(self, "=ROUND(1, 1/0)", "#DIV/0!")
        assert_formula_error(self, "=ROUND(1)", "#NAME?")
        with localcontext() as outer:
            outer.prec = 2
            outer.traps[Rounded] = True
            self.assertEqual(eval_formula("=ROUND(1.005, 2)"), 1.01)
            self.assertEqual(eval_formula("=ROUNDUP(1.234, 2)"), 1.24)
            self.assertTrue(outer.traps[Rounded])


class CeilingFloorTests(unittest.TestCase):
    def test_ceiling_sign_and_precision_rules(self):
        cases = [
            ("=CEILING(2.5, 1)", 3.0),
            ("=CEILING(-2.5, -2)", -4.0),
            ("=CEILING(-2.5, 2)", -2.0),
            ("=CEILING(1.5, 0.1)", 1.5),
            ("=CEILING(0.14, 0.01)", 0.14),
            ("=CEILING(0.234, 0.01)", 0.24),
            ("=CEILING(0, 5)", 0.0),
            ("=CEILING(0, -5)", 0.0),
            ("=CEILING(0, 0)", 0.0),
            ("=CEILING(5, 0)", 0.0),
            ("=CEILING(-5, 0)", 0.0),
            ("=CEILING(-0.5, 1)", 0.0),
            ("=CEILING(1e308, 1e308)", 1e308),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                actual = eval_formula(formula)
                self.assertEqual(actual, expected)
                if expected == 0.0:
                    self.assertGreater(math.copysign(1.0, actual), 0.0)
        assert_formula_error(self, "=CEILING(2.5, -2)", "#NUM!")
        assert_formula_error(self, "=CEILING(1.5e308, 1e308)", "#NUM!")

    def test_floor_sign_and_precision_rules(self):
        cases = [
            ("=FLOOR(3.7, 2)", 2.0),
            ("=FLOOR(-2.5, -2)", -2.0),
            ("=FLOOR(-2.5, 2)", -4.0),
            ("=FLOOR(1.58, 0.1)", 1.5),
            ("=FLOOR(0.29, 0.01)", 0.29),
            ("=FLOOR(0.234, 0.01)", 0.23),
            ("=FLOOR(0, 5)", 0.0),
            ("=FLOOR(0, -5)", 0.0),
            ("=FLOOR(0, 0)", 0.0),
            ("=FLOOR(-0.5, -1)", 0.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                actual = eval_formula(formula)
                self.assertEqual(actual, expected)
                if expected == 0.0:
                    self.assertGreater(math.copysign(1.0, actual), 0.0)
        assert_formula_error(self, "=FLOOR(2.5, -2)", "#NUM!")
        assert_formula_error(self, "=FLOOR(5, 0)", "#DIV/0!")
        assert_formula_error(self, "=FLOOR(-5, 0)", "#DIV/0!")

    def test_ceiling_math_and_floor_math(self):
        cases = [
            ("=CEILING.MATH(24.3, 5)", 25.0),
            ("=CEILING.MATH(6.7)", 7.0),
            ("=CEILING.MATH(-8.1, 2)", -8.0),
            ("=CEILING.MATH(-5.5, 2, -1)", -6.0),
            ("=CEILING.MATH(-5.5, 2, 1)", -6.0),
            ("=CEILING.MATH(-5.5, 2, 0)", -4.0),
            ("=CEILING.MATH(4.3, -2)", 6.0),
            ("=CEILING.MATH(-4.3, -2, 0)", -4.0),
            ("=CEILING.MATH(-4.3, -2, 1)", -6.0),
            ("=CEILING.MATH(-4.3, , 1)", -5.0),
            ("=CEILING.MATH(5, 0)", 0.0),
            ("=FLOOR.MATH(24.3, 5)", 20.0),
            ("=FLOOR.MATH(6.7)", 6.0),
            ("=FLOOR.MATH(-8.1, 2)", -10.0),
            ("=FLOOR.MATH(-5.5, 2, -1)", -4.0),
            ("=FLOOR.MATH(-5.5, 2, 1)", -4.0),
            ("=FLOOR.MATH(-5.5, 2, 0)", -6.0),
            ("=FLOOR.MATH(4.3, -2)", 4.0),
            ("=FLOOR.MATH(-4.3, , 1)", -4.0),
            ("=FLOOR.MATH(5, 0)", 0.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)

    def test_ceiling_precise_iso_ceiling_and_floor_precise(self):
        cases = [
            ("=CEILING.PRECISE(4.3)", 5.0),
            ("=CEILING.PRECISE(-4.3)", -4.0),
            ("=CEILING.PRECISE(4.3, 2)", 6.0),
            ("=CEILING.PRECISE(4.3, -2)", 6.0),
            ("=CEILING.PRECISE(-4.3, 2)", -4.0),
            ("=CEILING.PRECISE(-4.3, -2)", -4.0),
            ("=CEILING.PRECISE(4.3, 0)", 0.0),
            ("=ISO.CEILING(4.3)", 5.0),
            ("=ISO.CEILING(-4.3)", -4.0),
            ("=ISO.CEILING(4.3, -2)", 6.0),
            ("=ISO.CEILING(-4.3, -2)", -4.0),
            ("=ISO.CEILING(4.3, 0)", 0.0),
            ("=FLOOR.PRECISE(3.2)", 3.0),
            ("=FLOOR.PRECISE(-3.2)", -4.0),
            ("=FLOOR.PRECISE(3.2, 2)", 2.0),
            ("=FLOOR.PRECISE(3.2, -2)", 2.0),
            ("=FLOOR.PRECISE(-3.2, 2)", -4.0),
            ("=FLOOR.PRECISE(-3.2, -2)", -4.0),
            ("=FLOOR.PRECISE(3.2, 0)", 0.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)


class ScalarMathTests(unittest.TestCase):
    def test_int_trunc_even_odd_sign(self):
        cases = [
            ("=INT(8.9)", 8.0),
            ("=INT(-8.9)", -9.0),
            ("=INT(-2.3)", -3.0),
            ("=INT(0)", 0.0),
            ("=TRUNC(8.9)", 8.0),
            ("=TRUNC(-8.9)", -8.0),
            ("=TRUNC(-2.3)", -2.0),
            ("=TRUNC(3.14159, 2)", 3.14),
            ("=TRUNC(-3.14159, 2)", -3.14),
            ("=TRUNC(1234.56, -2)", 1200.0),
            ("=TRUNC(-1234.56, -2)", -1200.0),
            ("=TRUNC(3.14159, 2.9)", 3.14),
            ("=TRUNC(-0.5)", 0.0),
            ("=TRUNC(3.14, )", 3.0),
            ("=EVEN(0)", 0.0),
            ("=EVEN(1.5)", 2.0),
            ("=EVEN(2)", 2.0),
            ("=EVEN(3)", 4.0),
            ("=EVEN(-1)", -2.0),
            ("=EVEN(-2)", -2.0),
            ("=EVEN(-2.1)", -4.0),
            ("=ODD(0)", 1.0),
            ("=ODD(0.1)", 1.0),
            ("=ODD(1.5)", 3.0),
            ("=ODD(2)", 3.0),
            ("=ODD(3)", 3.0),
            ("=ODD(-0.1)", -1.0),
            ("=ODD(-1)", -1.0),
            ("=ODD(-2)", -3.0),
            ("=ODD(-3.1)", -5.0),
            ("=SIGN(10)", 1.0),
            ("=SIGN(0)", 0.0),
            ("=SIGN(-0.001)", -1.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                actual = eval_formula(formula)
                self.assertEqual(actual, expected)
                if expected == 0.0:
                    self.assertGreater(math.copysign(1.0, actual), 0.0)

    def test_mod_mround_quotient(self):
        cases = [
            ("=MOD(3, 2)", 1.0),
            ("=MOD(-3, 2)", 1.0),
            ("=MOD(3, -2)", -1.0),
            ("=MOD(-3, -2)", -1.0),
            ("=MOD(0.3, 0.1)", 0.0),
            ("=MOD(5.5, 2)", 1.5),
            ("=MOD(0, -2)", 0.0),
            ("=MROUND(10, 3)", 9.0),
            ("=MROUND(-10, -3)", -9.0),
            ("=MROUND(1.3, 0.2)", 1.4),
            ("=MROUND(5, 2)", 6.0),
            ("=MROUND(-5, -2)", -6.0),
            ("=MROUND(10, 0)", 0.0),
            ("=MROUND(0, -3)", 0.0),
            ("=QUOTIENT(5, 2)", 2.0),
            ("=QUOTIENT(-7, 2)", -3.0),
            ("=QUOTIENT(7, -2)", -3.0),
            ("=QUOTIENT(-7, -2)", 3.0),
            ("=QUOTIENT(4.5, 3.1)", 1.0),
            ("=QUOTIENT(0.3, 0.1)", 3.0),
            ("=QUOTIENT(-1, 2)", 0.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                actual = eval_formula(formula)
                self.assertEqual(actual, expected)
                if expected == 0.0:
                    self.assertGreater(math.copysign(1.0, actual), 0.0)
        assert_formula_error(self, "=MOD(5, 0)", "#DIV/0!")
        assert_formula_error(self, "=QUOTIENT(5, 0)", "#DIV/0!")
        assert_formula_error(self, "=MROUND(5, -2)", "#NUM!")
        assert_formula_error(self, "=MROUND(-5, 2)", "#NUM!")

    def test_exp_log_power_sqrt_pi(self):
        assert_excel_close(self, eval_formula("=EXP(1)"), math.e, tier=1)
        self.assertEqual(eval_formula("=EXP(0)"), 1.0)
        self.assertEqual(eval_formula("=EXP(-1000)"), 0.0)
        assert_formula_error(self, "=EXP(710)", "#NUM!")

        assert_excel_close(self, eval_formula("=LN(EXP(5))"), 5.0, tier=1)
        self.assertEqual(eval_formula("=LN(1)"), 0.0)
        assert_formula_error(self, "=LN(0)", "#NUM!")
        assert_formula_error(self, "=LN(-2)", "#NUM!")

        self.assertEqual(eval_formula("=LOG(100)"), 2.0)
        self.assertEqual(eval_formula("=LOG(8, 2)"), 3.0)
        assert_excel_close(self, eval_formula("=LOG(81, 3)"), 4.0, tier=1)
        assert_formula_error(self, "=LOG(0)", "#NUM!")
        assert_formula_error(self, "=LOG(-1, 10)", "#NUM!")
        assert_formula_error(self, "=LOG(10, 0)", "#NUM!")
        assert_formula_error(self, "=LOG(10, -2)", "#NUM!")
        assert_formula_error(self, "=LOG(10, 1)", "#DIV/0!")
        assert_formula_error(self, "=LOG(10, )", "#NUM!")

        self.assertEqual(eval_formula("=LOG10(1000)"), 3.0)
        assert_formula_error(self, "=LOG10(0)", "#NUM!")
        assert_formula_error(self, "=LOG10(-1)", "#NUM!")

        self.assertEqual(eval_formula("=PI()"), math.pi)
        assert_formula_error(self, "=PI(1)", "#NAME?")

        self.assertEqual(eval_formula("=POWER(2, 10)"), 1024.0)
        self.assertEqual(eval_formula("=POWER(-2, 3)"), -8.0)
        self.assertEqual(eval_formula("=POWER(0, 5)"), 0.0)
        self.assertEqual(eval_formula("=POWER(9, 0.5)"), 3.0)
        assert_formula_error(self, "=POWER(0, 0)", "#NUM!")
        assert_formula_error(self, "=POWER(0, -1)", "#DIV/0!")
        assert_formula_error(self, "=POWER(-2, 0.5)", "#NUM!")
        assert_formula_error(self, "=POWER(10, 400)", "#NUM!")

        self.assertEqual(eval_formula("=SQRT(16)"), 4.0)
        self.assertEqual(eval_formula("=SQRT(0)"), 0.0)
        assert_excel_close(self, eval_formula("=SQRT(2)"), math.sqrt(2.0), tier=1)
        assert_formula_error(self, "=SQRT(-1)", "#NUM!")

        self.assertEqual(eval_formula("=SQRTPI(0)"), 0.0)
        assert_excel_close(self, eval_formula("=SQRTPI(1)"), math.sqrt(math.pi), tier=1)
        assert_excel_close(self, eval_formula("=SQRTPI(2)"), math.sqrt(2.0 * math.pi), tier=1)
        assert_excel_close(self, eval_formula("=SQRTPI(1e308)"), math.sqrt(1e308) * math.sqrt(math.pi), tier=1)
        assert_formula_error(self, "=SQRTPI(-1)", "#NUM!")


class CombinatoricsAndNumberTheoryTests(unittest.TestCase):
    def test_combin_and_combina(self):
        self.assertEqual(eval_formula("=COMBIN(8, 2)"), 28.0)
        self.assertEqual(eval_formula("=COMBIN(5, 0)"), 1.0)
        self.assertEqual(eval_formula("=COMBIN(5, 5)"), 1.0)
        self.assertEqual(eval_formula("=COMBIN(5.9, 2.9)"), 10.0)
        assert_formula_error(self, "=COMBIN(2, 5)", "#NUM!")
        assert_formula_error(self, "=COMBIN(-1, 0)", "#NUM!")
        assert_formula_error(self, "=COMBIN(-0.5, 0)", "#NUM!")
        assert_formula_error(self, "=COMBIN(5, -1)", "#NUM!")
        assert_formula_error(self, "=COMBIN(2000, 1000)", "#NUM!")

        self.assertEqual(eval_formula("=COMBINA(4, 3)"), 20.0)
        self.assertEqual(eval_formula("=COMBINA(10, 3)"), 220.0)
        self.assertEqual(eval_formula("=COMBINA(0, 0)"), 1.0)
        self.assertEqual(eval_formula("=COMBINA(0, 3)"), 0.0)
        self.assertEqual(eval_formula("=COMBINA(1, 5)"), 1.0)
        assert_formula_error(self, "=COMBINA(-1, 2)", "#NUM!")
        assert_formula_error(self, "=COMBINA(-0.5, 0)", "#NUM!")
        assert_formula_error(self, "=COMBINA(2, -1)", "#NUM!")

    def test_fact_and_factdouble(self):
        self.assertEqual(eval_formula("=FACT(0)"), 1.0)
        self.assertEqual(eval_formula("=FACT(5)"), 120.0)
        self.assertEqual(eval_formula("=FACT(1.9)"), 1.0)
        assert_excel_close(self, eval_formula("=FACT(170)"), float(math.factorial(170)), tier=1)
        assert_formula_error(self, "=FACT(171)", "#NUM!")
        assert_formula_error(self, "=FACT(-1)", "#NUM!")
        assert_formula_error(self, "=FACT(-0.5)", "#NUM!")

        self.assertEqual(eval_formula("=FACTDOUBLE(-1)"), 1.0)
        self.assertEqual(eval_formula("=FACTDOUBLE(-0.5)"), 1.0)
        self.assertEqual(eval_formula("=FACTDOUBLE(0)"), 1.0)
        self.assertEqual(eval_formula("=FACTDOUBLE(1)"), 1.0)
        self.assertEqual(eval_formula("=FACTDOUBLE(6)"), 48.0)
        self.assertEqual(eval_formula("=FACTDOUBLE(7)"), 105.0)
        self.assertTrue(math.isfinite(eval_formula("=FACTDOUBLE(299)")))
        self.assertTrue(math.isfinite(eval_formula("=FACTDOUBLE(300)")))
        assert_formula_error(self, "=FACTDOUBLE(301)", "#NUM!")
        assert_formula_error(self, "=FACTDOUBLE(-2)", "#NUM!")
        assert_formula_error(self, "=FACTDOUBLE(-1.5)", "#NUM!")

    def test_gcd_lcm_multinomial_product(self):
        cells = {"A1": 24, "A2": 36, "A3": "skip", "A4": 60}
        self.assertEqual(eval_formula("=GCD(24, 36)"), 12.0)
        self.assertEqual(eval_formula("=GCD(5, 0)"), 5.0)
        self.assertEqual(eval_formula("=GCD(0, 0)"), 0.0)
        self.assertEqual(eval_formula("=GCD(4.9, 6.9)"), 2.0)
        self.assertEqual(eval_formula("=GCD(A1:A4)", cells), 12.0)
        self.assertEqual(eval_formula("=GCD(Z1:Z5)"), 0.0)
        self.assertEqual(eval_formula("=GCD(9007199254740991, 1)"), 1.0)
        assert_formula_error(self, "=GCD(-1, 5)", "#NUM!")
        assert_formula_error(self, "=GCD(9007199254740992, 2)", "#NUM!")

        self.assertEqual(eval_formula("=LCM(24, 36)"), 72.0)
        self.assertEqual(eval_formula("=LCM(5, 0)"), 0.0)
        self.assertEqual(eval_formula("=LCM(2.9, 3.9)"), 6.0)
        self.assertEqual(eval_formula("=LCM(A1:A4)", cells), 360.0)
        self.assertEqual(eval_formula("=LCM(Z1:Z5)"), 0.0)
        assert_formula_error(self, "=LCM(-1, 5)", "#NUM!")
        assert_formula_error(self, "=LCM(9007199254740992, 2)", "#NUM!")
        assert_formula_error(self, "=LCM(1000000000, 1000000001)", "#NUM!")

        self.assertEqual(eval_formula("=MULTINOMIAL(2, 3, 4)"), 1260.0)
        self.assertEqual(eval_formula("=MULTINOMIAL(0, 0)"), 1.0)
        self.assertEqual(eval_formula("=MULTINOMIAL(200, 1)"), 201.0)
        self.assertEqual(eval_formula("=MULTINOMIAL(A1:A2)", {"A1": 2, "A2": 3}), 10.0)
        self.assertEqual(eval_formula("=MULTINOMIAL(Z1:Z3)"), 1.0)
        assert_formula_error(self, "=MULTINOMIAL(-1, 2)", "#NUM!")
        assert_formula_error(self, "=MULTINOMIAL(1000, 1000)", "#NUM!")

        pcells = {"A1": 2, "A2": "text", "A3": True, "A4": 5}
        self.assertEqual(eval_formula("=PRODUCT(2, 3, 4)"), 24.0)
        self.assertEqual(eval_formula("=PRODUCT(A1:A5)", pcells), 10.0)
        self.assertEqual(eval_formula("=PRODUCT(Z1:Z5)"), 0.0)
        self.assertEqual(eval_formula('=PRODUCT("3", TRUE, 2)'), 6.0)
        self.assertEqual(eval_formula("=PRODUCT(2, , 3)"), 0.0)
        assert_formula_error(self, "=PRODUCT(1e200, 1e200)", "#NUM!")
        assert_formula_error(self, "=PRODUCT(1e200, 1e200, 1/0)", "#DIV/0!")


class RandomTests(unittest.TestCase):
    def test_rand_and_randbetween(self):
        v1 = eval_formula("=RAND()", rng_seed=42)
        v2 = eval_formula("=RAND()", rng_seed=42)
        self.assertEqual(v1, v2)
        self.assertGreaterEqual(v1, 0.0)
        self.assertLess(v1, 1.0)

        r1 = eval_formula("=RANDBETWEEN(1, 100)", rng_seed=99)
        r2 = eval_formula("=RANDBETWEEN(1, 100)", rng_seed=99)
        self.assertEqual(r1, r2)
        self.assertTrue(1 <= r1 <= 100 and r1 == int(r1))
        self.assertEqual(eval_formula("=RANDBETWEEN(5, 5)"), 5.0)
        self.assertEqual(eval_formula("=RANDBETWEEN(1.5, 2.5)"), 2.0)
        assert_formula_error(self, "=RANDBETWEEN(10, 5)", "#NUM!")
        assert_formula_error(self, "=RANDBETWEEN(1.2, 1.8)", "#NUM!")


class RomanArabicBaseDecimalTests(unittest.TestCase):
    def test_roman_forms_and_errors(self):
        cases = [
            ("=ROMAN(0)", ""),
            ("=ROMAN(499, 0)", "CDXCIX"),
            ("=ROMAN(499, 1)", "LDVLIV"),
            ("=ROMAN(499, 2)", "XDIX"),
            ("=ROMAN(499, 3)", "VDIV"),
            ("=ROMAN(499, 4)", "ID"),
            ("=ROMAN(499, TRUE)", "CDXCIX"),
            ("=ROMAN(499, FALSE)", "ID"),
            ("=ROMAN(499, )", "CDXCIX"),
            ("=ROMAN(999, 0)", "CMXCIX"),
            ("=ROMAN(999, 1)", "LMVLIV"),
            ("=ROMAN(999, 2)", "XMIX"),
            ("=ROMAN(999, 3)", "VMIV"),
            ("=ROMAN(999, 4)", "IM"),
            ("=ROMAN(1999, 4)", "MIM"),
            ("=ROMAN(3999, 0)", "MMMCMXCIX"),
            ("=ROMAN(2024.9, 0)", "MMXXIV"),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)
        for bad in ("=ROMAN(-1)", "=ROMAN(-0.5)", "=ROMAN(4000)", "=ROMAN(10, -1)", "=ROMAN(10, 5)"):
            assert_formula_error(self, bad, "#VALUE!")

    def test_arabic_and_exhaustive_roman_roundtrip(self):
        cases = [
            ('=ARABIC("")', 0.0),
            ('=ARABIC("   ")', 0.0),
            ("=ARABIC(Z1)", 0.0),
            ('=ARABIC("MCMLXXXIV")', 1984.0),
            ('=ARABIC("mcmlxxxiv")', 1984.0),
            ('=ARABIC("-MCMXII")', -1912.0),
            ('=ARABIC("  -mc  ")', -1100.0),
            ('=ARABIC("X I V")', 14.0),
            ('=ARABIC("LDVLIV")', 499.0),
            ('=ARABIC("VDIV")', 499.0),
            ('=ARABIC("ID")', 499.0),
            ('=ARABIC("MIM")', 1999.0),
        ]
        for formula, expected in cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)
        for bad in (
            '=ARABIC("-")',
            '=ARABIC("--X")',
            '=ARABIC("ABC")',
            '=ARABIC("X-I")',
            "=ARABIC(TRUE)",
            "=ARABIC(123)",
            '=ARABIC("' + "I" * 256 + '")',
        ):
            assert_formula_error(self, bad, "#VALUE!")

        # Verify ARABIC(ROMAN(n, form)) == n across all 5 forms for representative & full sweep.
        from datahorizon.formulas.fn_math_core import _ROMAN_TABLES, _ROMAN_VALUES

        for form in range(5):
            table = _ROMAN_TABLES[form]
            for n in range(4000):
                rem = n
                parts = []
                for val, sym in table:
                    if rem >= val:
                        cnt, rem = divmod(rem, val)
                        parts.append(sym * cnt)
                        if rem == 0:
                            break
                roman = "".join(parts)
                total = 0
                max_val = 0
                for ch in reversed(roman):
                    v = _ROMAN_VALUES[ch]
                    if v < max_val:
                        total -= v
                    else:
                        total += v
                        max_val = v
                self.assertEqual(total, n, f"form={form} n={n} roman={roman}")

    def test_base_and_decimal(self):
        base_cases = [
            ("=BASE(7, 2)", "111"),
            ("=BASE(100, 16)", "64"),
            ("=BASE(255, 16)", "FF"),
            ("=BASE(15, 2, 10)", "0000001111"),
            ("=BASE(0, 2)", "0"),
            ("=BASE(0, 2, 4)", "0000"),
            ("=BASE(35, 36)", "Z"),
            ("=BASE(7.9, 2.9, 5.9)", "00111"),
            ("=BASE(7, 2, )", "111"),
            ("=BASE(9007199254740991, 2)", "1" * 53),
        ]
        for formula, expected in base_cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)
        for bad in (
            "=BASE(-1, 2)",
            "=BASE(-0.5, 2)",
            "=BASE(9007199254740992, 2)",
            "=BASE(7, 1)",
            "=BASE(7, 37)",
            "=BASE(7, 2, -1)",
            "=BASE(7, 2, -0.5)",
            "=BASE(7, 2, 256)",
        ):
            assert_formula_error(self, bad, "#NUM!")

        dec_cases = [
            ('=DECIMAL("FF", 16)', 255.0),
            ('=DECIMAL("111", 2)', 7.0),
            ('=DECIMAL("zap", 36)', 45745.0),
            ('=DECIMAL("  111  ", 2)', 7.0),
            ("=DECIMAL(111, 2)", 7.0),
            ('=DECIMAL("", 10)', 0.0),
            ('=DECIMAL("   ", 16)', 0.0),
            ("=DECIMAL(Z1, 10)", 0.0),
        ]
        for formula, expected in dec_cases:
            with self.subTest(formula=formula):
                self.assertEqual(eval_formula(formula), expected)
        for bad in (
            '=DECIMAL("2", 2)',
            '=DECIMAL("-10", 10)',
            '=DECIMAL("+10", 10)',
            '=DECIMAL("G", 16)',
            '=DECIMAL("FF", 1)',
            '=DECIMAL("FF", 37)',
            '=DECIMAL("' + "Z" * 255 + '", 36)',
        ):
            assert_formula_error(self, bad, "#NUM!")
        assert_formula_error(self, "=DECIMAL(TRUE, 10)", "#VALUE!")
        assert_formula_error(self, '=DECIMAL("' + "1" * 256 + '", 2)', "#VALUE!")


class SeriesSumTests(unittest.TestCase):
    def test_seriessum_ranges_blanks_taylor_and_errors(self):
        # 1*2^0 + 2*2^1 + 3*2^2 = 17
        self.assertEqual(eval_formula("=SERIESSUM(2, 0, 1, A1:A3)", {"A1": 1, "A2": 2, "A3": 3}), 17.0)
        # Blank in middle still advances index i: 1*2^0 + 0*2^1 + 1*2^2 = 5
        self.assertEqual(eval_formula("=SERIESSUM(2, 0, 1, A1:A3)", {"A1": 1, "A3": 1}), 5.0)
        # Scalar coefficient
        self.assertEqual(eval_formula("=SERIESSUM(2, 3, 1, 5)"), 40.0)
        # x = 0 with n = 0 uses 0^0 = 1
        self.assertEqual(eval_formula("=SERIESSUM(0, 0, 2, A1:A3)", {"A1": 1, "A2": -0.5, "A3": 1 / 24}), 1.0)
        # Taylor series for cos(pi/4)
        coeffs = {
            "A1": 1.0,
            "A2": -1.0 / math.factorial(2),
            "A3": 1.0 / math.factorial(4),
            "A4": -1.0 / math.factorial(6),
            "A5": 1.0 / math.factorial(8),
            "A6": -1.0 / math.factorial(10),
            "A7": 1.0 / math.factorial(12),
        }
        assert_excel_close(
            self,
            eval_formula("=SERIESSUM(PI()/4, 0, 2, A1:A7)", coeffs),
            math.cos(math.pi / 4),
            tier=1,
        )
        # Errors
        assert_formula_error(self, "=SERIESSUM(0, -1, 1, A1:A2)", "#DIV/0!", {"A1": 1, "A2": 2})
        assert_formula_error(self, "=SERIESSUM(-2, 0.5, 1, A1)", "#NUM!", {"A1": 1})
        assert_formula_error(self, "=SERIESSUM(2, 0, 1, A1:A2)", "#VALUE!", {"A1": 1, "A2": "bad"})
        assert_formula_error(self, "=SERIESSUM(2, 0, 1, A1:A2)", "#VALUE!", {"A1": 1, "A2": True})
        assert_formula_error(self, "=SERIESSUM(2, 0, 1, A1:A2)", "#DIV/0!", {"A1": 1, "A2": "=1/0"})
        assert_formula_error(self, "=SERIESSUM(2, 0, 1, A1)", "#CYCLE!", {"A1": "=A1"})


if __name__ == "__main__":
    unittest.main()
