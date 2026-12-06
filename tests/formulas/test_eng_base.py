# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Excel Engineering radix, bitwise, error, and threshold functions (Phase 5, Worker 5C)."""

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

load_module("fn_eng_base")

EXPECTED_ENG_BASE_FUNCTIONS = {
    "BIN2DEC",
    "BIN2HEX",
    "BIN2OCT",
    "BITAND",
    "BITLSHIFT",
    "BITOR",
    "BITRSHIFT",
    "BITXOR",
    "DEC2BIN",
    "DEC2HEX",
    "DEC2OCT",
    "DELTA",
    "ERF",
    "ERF.PRECISE",
    "ERFC",
    "ERFC.PRECISE",
    "GESTEP",
    "HEX2BIN",
    "HEX2DEC",
    "HEX2OCT",
    "OCT2BIN",
    "OCT2DEC",
    "OCT2HEX",
}

EXPECTED_XLFN_FUNCTIONS = {
    "BITAND",
    "BITLSHIFT",
    "BITOR",
    "BITRSHIFT",
    "BITXOR",
    "ERF.PRECISE",
    "ERFC.PRECISE",
}

EXPECTED_ARITY = {
    "BIN2DEC": (1, 1),
    "BIN2HEX": (1, 2),
    "BIN2OCT": (1, 2),
    "BITAND": (2, 2),
    "BITLSHIFT": (2, 2),
    "BITOR": (2, 2),
    "BITRSHIFT": (2, 2),
    "BITXOR": (2, 2),
    "DEC2BIN": (1, 2),
    "DEC2HEX": (1, 2),
    "DEC2OCT": (1, 2),
    "DELTA": (1, 2),
    "ERF": (1, 2),
    "ERF.PRECISE": (1, 1),
    "ERFC": (1, 1),
    "ERFC.PRECISE": (1, 1),
    "GESTEP": (1, 2),
    "HEX2BIN": (1, 2),
    "HEX2DEC": (1, 1),
    "HEX2OCT": (1, 2),
    "OCT2BIN": (1, 2),
    "OCT2DEC": (1, 1),
    "OCT2HEX": (1, 2),
}

BIT_MAX = (1 << 48) - 1  # 281_474_976_710_655


class EngBaseRegistrationAndCatalogTests(unittest.TestCase):
    def test_all_23_functions_registered_with_expected_metadata(self):
        mod = load_module("fn_eng_base")
        registered = {
            name: spec
            for name, spec in REGISTRY.items()
            if spec.handler.__module__ == mod.__name__
        }
        self.assertEqual(set(registered), EXPECTED_ENG_BASE_FUNCTIONS)
        self.assertEqual(len(registered), 23)
        for name, spec in registered.items():
            self.assertEqual(spec.category, "Engineering", name)
            self.assertFalse(spec.volatile, name)
            self.assertFalse(spec.dynamic_precedents, name)
            expected_xlfn = "_xlfn." if name in EXPECTED_XLFN_FUNCTIONS else None
            self.assertEqual(spec.xlfn, expected_xlfn, name)
            self.assertEqual((spec.min_args, spec.max_args), EXPECTED_ARITY[name], name)
        self.assertEqual(registered["ERF.PRECISE"].ods_name, "COM.MICROSOFT.ERF.PRECISE")
        self.assertEqual(registered["ERFC.PRECISE"].ods_name, "COM.MICROSOFT.ERFC.PRECISE")

    def test_verify_module_catalog_and_exact_equality(self):
        verify_module_catalog(self, "fn_eng_base")
        mod = load_module("fn_eng_base")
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

    def test_arity_errors(self):
        assert_formula_error(self, "=BIN2DEC()", "#NAME?")
        assert_formula_error(self, '=BIN2DEC("1", 2)', "#NAME?")
        assert_formula_error(self, "=DEC2BIN()", "#NAME?")
        assert_formula_error(self, "=DEC2BIN(1, 2, 3)", "#NAME?")
        assert_formula_error(self, "=BITAND(1)", "#NAME?")
        assert_formula_error(self, "=BITAND(1, 2, 3)", "#NAME?")
        assert_formula_error(self, "=ERF()", "#NAME?")
        assert_formula_error(self, "=ERF(0, 1, 2)", "#NAME?")
        assert_formula_error(self, "=ERF.PRECISE(0, 1)", "#NAME?")
        assert_formula_error(self, "=ERFC(0, 1)", "#NAME?")
        assert_formula_error(self, "=ERFC.PRECISE(0, 1)", "#NAME?")
        assert_formula_error(self, "=DELTA()", "#NAME?")
        assert_formula_error(self, "=DELTA(1, 2, 3)", "#NAME?")
        assert_formula_error(self, "=GESTEP()", "#NAME?")
        assert_formula_error(self, "=GESTEP(1, 2, 3)", "#NAME?")


class RadixConversionTests(unittest.TestCase):
    def test_bin2dec_oct2dec_hex2dec_boundaries_and_values(self):
        # BIN: 10-bit signed [-512, 511]
        self.assertEqual(eval_formula('=BIN2DEC("0")'), 0)
        self.assertEqual(eval_formula('=BIN2DEC("0000000000")'), 0)
        self.assertEqual(eval_formula('=BIN2DEC("1100100")'), 100)
        self.assertEqual(eval_formula('=BIN2DEC("111111111")'), 511)
        self.assertEqual(eval_formula('=BIN2DEC("0111111111")'), 511)
        self.assertEqual(eval_formula('=BIN2DEC("1000000000")'), -512)
        self.assertEqual(eval_formula('=BIN2DEC("1111111111")'), -1)
        self.assertEqual(eval_formula("=BIN2DEC(101)"), 5)
        self.assertEqual(eval_formula("=BIN2DEC(1111111111)"), -1)
        self.assertEqual(eval_formula("=BIN2DEC(A1)", {"A1": None}), 0)
        self.assertEqual(eval_formula('=BIN2DEC("")'), 0)

        # OCT: 10-char signed [-536870912, 536870911]
        self.assertEqual(eval_formula('=OCT2DEC("0")'), 0)
        self.assertEqual(eval_formula('=OCT2DEC("54")'), 44)
        self.assertEqual(eval_formula('=OCT2DEC("3777777777")'), 536870911)
        self.assertEqual(eval_formula('=OCT2DEC("4000000000")'), -536870912)
        self.assertEqual(eval_formula('=OCT2DEC("7777777777")'), -1)
        self.assertEqual(eval_formula('=OCT2DEC("7777777533")'), -165)
        self.assertEqual(eval_formula("=OCT2DEC(7777777777)"), -1)
        self.assertEqual(eval_formula('=OCT2DEC("")'), 0)

        # HEX: 10-char signed [-549755813888, 549755813887]
        self.assertEqual(eval_formula('=HEX2DEC("0")'), 0)
        self.assertEqual(eval_formula('=HEX2DEC("A5")'), 165)
        self.assertEqual(eval_formula('=HEX2DEC("a5")'), 165)
        self.assertEqual(eval_formula('=HEX2DEC("fF")'), 255)
        self.assertEqual(eval_formula('=HEX2DEC("7FFFFFFFFF")'), 549755813887)
        self.assertEqual(eval_formula('=HEX2DEC("7fffffffff")'), 549755813887)
        self.assertEqual(eval_formula('=HEX2DEC("8000000000")'), -549755813888)
        self.assertEqual(eval_formula('=HEX2DEC("FFFFFFFFFF")'), -1)
        self.assertEqual(eval_formula('=HEX2DEC("ffffffff5b")'), -165)
        self.assertEqual(eval_formula("=HEX2DEC(8000000000)"), -549755813888)
        self.assertEqual(eval_formula('=HEX2DEC("")'), 0)

    def test_dec2bin_dec2oct_dec2hex_boundaries_places_and_truncation(self):
        # DEC2BIN
        self.assertEqual(eval_formula("=DEC2BIN(0)"), "0")
        self.assertEqual(eval_formula("=DEC2BIN(0, 4)"), "0000")
        self.assertEqual(eval_formula("=DEC2BIN(9, 4)"), "1001")
        self.assertEqual(eval_formula("=DEC2BIN(9, 6.9)"), "001001")
        self.assertEqual(eval_formula("=DEC2BIN(511)"), "111111111")
        self.assertEqual(eval_formula("=DEC2BIN(511.9)"), "111111111")
        self.assertEqual(eval_formula("=DEC2BIN(511, 10)"), "0111111111")
        self.assertEqual(eval_formula("=DEC2BIN(-1)"), "1111111111")
        self.assertEqual(eval_formula("=DEC2BIN(-100)"), "1110011100")
        self.assertEqual(eval_formula("=DEC2BIN(-100, 4)"), "1110011100")
        self.assertEqual(eval_formula("=DEC2BIN(-512)"), "1000000000")
        self.assertEqual(eval_formula("=DEC2BIN(-512.9)"), "1000000000")
        self.assertEqual(eval_formula('=DEC2BIN("10", "5")'), "01010")
        self.assertEqual(eval_formula("=DEC2BIN(9,)"), "1001")
        self.assertEqual(eval_formula("=DEC2BIN(, 4)"), "0000")

        # DEC2OCT
        self.assertEqual(eval_formula("=DEC2OCT(0)"), "0")
        self.assertEqual(eval_formula("=DEC2OCT(58, 3)"), "072")
        self.assertEqual(eval_formula("=DEC2OCT(-100)"), "7777777634")
        self.assertEqual(eval_formula("=DEC2OCT(-100, 2)"), "7777777634")
        self.assertEqual(eval_formula("=DEC2OCT(536870911)"), "3777777777")
        self.assertEqual(eval_formula("=DEC2OCT(-536870912)"), "4000000000")

        # DEC2HEX (uppercase output)
        self.assertEqual(eval_formula("=DEC2HEX(0)"), "0")
        self.assertEqual(eval_formula("=DEC2HEX(100, 4)"), "0064")
        self.assertEqual(eval_formula("=DEC2HEX(255)"), "FF")
        self.assertEqual(eval_formula("=DEC2HEX(-54)"), "FFFFFFFFCA")
        self.assertEqual(eval_formula("=DEC2HEX(-54, 3)"), "FFFFFFFFCA")
        self.assertEqual(eval_formula("=DEC2HEX(549755813887)"), "7FFFFFFFFF")
        self.assertEqual(eval_formula("=DEC2HEX(-549755813888)"), "8000000000")

    def test_cross_radix_conversions_and_round_trips(self):
        # BIN <-> OCT, BIN <-> HEX
        self.assertEqual(eval_formula('=BIN2OCT("1001", 3)'), "011")
        self.assertEqual(eval_formula('=BIN2OCT("1100100")'), "144")
        self.assertEqual(eval_formula('=BIN2OCT("1111111111")'), "7777777777")
        self.assertEqual(eval_formula('=BIN2OCT("1000000000", 2)'), "7777777000")
        self.assertEqual(eval_formula('=BIN2HEX("11111011", 4)'), "00FB")
        self.assertEqual(eval_formula('=BIN2HEX("1110")'), "E")
        self.assertEqual(eval_formula('=BIN2HEX("1111111111")'), "FFFFFFFFFF")
        self.assertEqual(eval_formula('=BIN2HEX("1000000000", 3)'), "FFFFFFFE00")

        # OCT <-> BIN, OCT <-> HEX
        self.assertEqual(eval_formula('=OCT2BIN("3", 3)'), "011")
        self.assertEqual(eval_formula('=OCT2BIN("7777777000")'), "1000000000")
        self.assertEqual(eval_formula('=OCT2BIN("777")'), "111111111")
        self.assertEqual(eval_formula('=OCT2HEX("100", 4)'), "0040")
        self.assertEqual(eval_formula('=OCT2HEX("7777777533")'), "FFFFFFFF5B")
        self.assertEqual(eval_formula('=OCT2HEX("4000000000", 5)'), "FFE0000000")

        # HEX <-> BIN, HEX <-> OCT
        self.assertEqual(eval_formula('=HEX2BIN("f", 8)'), "00001111")
        self.assertEqual(eval_formula('=HEX2BIN("B7")'), "10110111")
        self.assertEqual(eval_formula('=HEX2BIN("FFFFFFFFFF")'), "1111111111")
        self.assertEqual(eval_formula('=HEX2BIN("fffffffe00", 4)'), "1000000000")
        self.assertEqual(eval_formula('=HEX2OCT("f", 3)'), "017")
        self.assertEqual(eval_formula('=HEX2OCT("3B4E")'), "35516")
        self.assertEqual(eval_formula('=HEX2OCT("FFFFFFFF00")'), "7777777400")
        self.assertEqual(eval_formula('=HEX2OCT("FFE0000000")'), "4000000000")

        # Exact round-trips across all signed values
        for val in (-512, -255, -1, 0, 1, 42, 255, 511):
            with self.subTest(val=val):
                b = eval_formula("=DEC2BIN(A1)", {"A1": val})
                o = eval_formula("=BIN2OCT(A1)", {"A1": b})
                h = eval_formula("=OCT2HEX(A1)", {"A1": o})
                b2 = eval_formula("=HEX2BIN(A1)", {"A1": h})
                self.assertEqual(b2, b)
                self.assertEqual(eval_formula("=BIN2DEC(A1)", {"A1": b2}), val)
                self.assertEqual(eval_formula("=OCT2DEC(A1)", {"A1": o}), val)
                self.assertEqual(eval_formula("=HEX2DEC(A1)", {"A1": h}), val)

    def test_radix_errors_bounds_booleans_and_places(self):
        # Out-of-range decimal inputs
        assert_formula_error(self, "=DEC2BIN(512)", "#NUM!")
        assert_formula_error(self, "=DEC2BIN(-513)", "#NUM!")
        assert_formula_error(self, "=DEC2BIN(1E300)", "#NUM!")
        assert_formula_error(self, "=DEC2OCT(536870912)", "#NUM!")
        assert_formula_error(self, "=DEC2OCT(-536870913)", "#NUM!")
        assert_formula_error(self, "=DEC2HEX(549755813888)", "#NUM!")
        assert_formula_error(self, "=DEC2HEX(-549755813889)", "#NUM!")

        # Cross-radix target overflow
        assert_formula_error(self, '=HEX2BIN("200")', "#NUM!")
        assert_formula_error(self, '=HEX2BIN("FFFFFFFDFF")', "#NUM!")
        assert_formula_error(self, '=OCT2BIN("1000")', "#NUM!")
        assert_formula_error(self, '=OCT2BIN("7777776777")', "#NUM!")
        assert_formula_error(self, '=HEX2OCT("20000000")', "#NUM!")
        assert_formula_error(self, '=HEX2OCT("FFDFFFFFFF")', "#NUM!")

        # Invalid digits or >10 characters
        assert_formula_error(self, '=BIN2DEC("102")', "#NUM!")
        assert_formula_error(self, '=BIN2DEC("00000000001")', "#NUM!")
        assert_formula_error(self, '=BIN2DEC(" 101")', "#NUM!")
        assert_formula_error(self, '=BIN2DEC("-1")', "#NUM!")
        assert_formula_error(self, "=BIN2DEC(-1)", "#NUM!")
        assert_formula_error(self, "=BIN2DEC(10.5)", "#NUM!")
        assert_formula_error(self, "=BIN2DEC(10000000000)", "#NUM!")
        assert_formula_error(self, '=OCT2DEC("8")', "#NUM!")
        assert_formula_error(self, '=OCT2DEC("00000000001")', "#NUM!")
        assert_formula_error(self, '=HEX2DEC("G")', "#NUM!")
        assert_formula_error(self, '=HEX2DEC("0x10")', "#NUM!")
        assert_formula_error(self, '=HEX2DEC("00000000001")', "#NUM!")

        # Places validation
        assert_formula_error(self, "=DEC2BIN(9, 3)", "#NUM!")
        assert_formula_error(self, "=DEC2BIN(0, 0)", "#NUM!")
        assert_formula_error(self, "=DEC2BIN(1, -1)", "#NUM!")
        assert_formula_error(self, "=DEC2BIN(1, 11)", "#NUM!")
        assert_formula_error(self, "=DEC2BIN(-1, -1)", "#NUM!")
        assert_formula_error(self, '=HEX2BIN("F", 3)', "#NUM!")
        assert_formula_error(self, '=BIN2HEX("101", 0)', "#NUM!")
        assert_formula_error(self, '=OCT2HEX("10", 11)', "#NUM!")
        assert_formula_error(self, '=DEC2BIN(5, "abc")', "#VALUE!")
        assert_formula_error(self, '=DEC2BIN(-1, "abc")', "#VALUE!")
        assert_formula_error(self, "=DEC2BIN(5, TRUE)", "#VALUE!")
        assert_formula_error(self, "=DEC2BIN(-1, FALSE)", "#VALUE!")

        # Boolean rejection on first argument across all radix families
        for formula in (
            "=BIN2DEC(TRUE)",
            "=BIN2OCT(FALSE)",
            "=BIN2HEX(TRUE)",
            "=OCT2DEC(TRUE)",
            "=OCT2BIN(FALSE)",
            "=OCT2HEX(TRUE)",
            "=HEX2DEC(FALSE)",
            "=HEX2BIN(TRUE)",
            "=HEX2OCT(FALSE)",
            "=DEC2BIN(TRUE)",
            "=DEC2OCT(FALSE)",
            "=DEC2HEX(TRUE)",
            '=DEC2BIN("abc")',
            '=DEC2OCT("abc")',
            '=DEC2HEX("abc")',
        ):
            with self.subTest(formula=formula):
                assert_formula_error(self, formula, "#VALUE!")

        # Error propagation & range rejection
        assert_formula_error(self, "=BIN2DEC(1/0)", "#DIV/0!")
        assert_formula_error(self, "=DEC2BIN(9999, 1/0)", "#DIV/0!")
        assert_formula_error(self, "=HEX2DEC(A1:A2)", "#VALUE!", {"A1": "A", "A2": "B"})


class BitwiseFunctionTests(unittest.TestCase):
    def test_bitand_bitor_bitxor_values_and_boundaries(self):
        self.assertEqual(eval_formula("=BITAND(1, 5)"), 1)
        self.assertEqual(eval_formula("=BITAND(13, 25)"), 9)
        self.assertEqual(eval_formula("=BITAND(0, A1)", {"A1": BIT_MAX}), 0)
        self.assertEqual(eval_formula("=BITAND(A1, A1)", {"A1": BIT_MAX}), BIT_MAX)

        self.assertEqual(eval_formula("=BITOR(23, 10)"), 31)
        self.assertEqual(eval_formula("=BITOR(0, 0)"), 0)
        self.assertEqual(eval_formula("=BITOR(0, A1)", {"A1": BIT_MAX}), BIT_MAX)

        self.assertEqual(eval_formula("=BITXOR(5, 3)"), 6)
        self.assertEqual(eval_formula("=BITXOR(A1, A1)", {"A1": BIT_MAX}), 0)
        self.assertEqual(eval_formula("=BITXOR(0, A1)", {"A1": BIT_MAX}), BIT_MAX)

        # Scalar coercions (blank, bool, numeric text, exact float int)
        self.assertEqual(eval_formula('=BITAND("13", 25.0)'), 9)
        self.assertEqual(eval_formula("=BITOR(TRUE, 2)"), 3)
        self.assertEqual(eval_formula("=BITXOR(A1, 7)", {"A1": None}), 7)

    def test_bitlshift_and_bitrshift_values_and_boundaries(self):
        self.assertEqual(eval_formula("=BITLSHIFT(4, 2)"), 16)
        self.assertEqual(eval_formula("=BITLSHIFT(4, 0)"), 4)
        self.assertEqual(eval_formula("=BITLSHIFT(16, -2)"), 4)
        self.assertEqual(eval_formula("=BITLSHIFT(1, 47)"), 1 << 47)
        self.assertEqual(eval_formula("=BITLSHIFT(0, 53)"), 0)
        self.assertEqual(eval_formula("=BITLSHIFT(A1, -53)", {"A1": BIT_MAX}), 0)

        self.assertEqual(eval_formula("=BITRSHIFT(13, 2)"), 3)
        self.assertEqual(eval_formula("=BITRSHIFT(13, 0)"), 13)
        self.assertEqual(eval_formula("=BITRSHIFT(4, -2)"), 16)
        self.assertEqual(eval_formula("=BITRSHIFT(1, -47)"), 1 << 47)
        self.assertEqual(eval_formula("=BITRSHIFT(0, -53)"), 0)
        self.assertEqual(eval_formula("=BITRSHIFT(A1, 47)", {"A1": BIT_MAX}), 1)
        self.assertEqual(eval_formula("=BITRSHIFT(A1, 53)", {"A1": BIT_MAX}), 0)

    def test_bitwise_domain_and_type_errors(self):
        # Negative, > 2^48 - 1, non-integer
        for formula in (
            "=BITAND(-1, 1)",
            "=BITAND(1, -1)",
            f"=BITAND({BIT_MAX + 1}, 1)",
            "=BITAND(1.5, 1)",
            "=BITAND(1, 2.1)",
            "=BITOR(-5, 0)",
            f"=BITOR(0, {BIT_MAX + 1})",
            "=BITOR(0.5, 1)",
            "=BITXOR(-1, 0)",
            f"=BITXOR({BIT_MAX + 1}, 0)",
            "=BITXOR(3, 1.2)",
            "=BITLSHIFT(-1, 1)",
            f"=BITLSHIFT({BIT_MAX + 1}, 0)",
            "=BITLSHIFT(1.5, 1)",
            "=BITLSHIFT(4, 1.5)",
            "=BITLSHIFT(4, 54)",
            "=BITLSHIFT(4, -54)",
            "=BITLSHIFT(1, 48)",
            f"=BITLSHIFT({BIT_MAX}, 1)",
            "=BITRSHIFT(-1, 1)",
            f"=BITRSHIFT({BIT_MAX + 1}, 0)",
            "=BITRSHIFT(1.5, 1)",
            "=BITRSHIFT(4, 1.5)",
            "=BITRSHIFT(4, 54)",
            "=BITRSHIFT(4, -54)",
            "=BITRSHIFT(1, -48)",
            f"=BITRSHIFT({BIT_MAX}, -1)",
        ):
            with self.subTest(formula=formula):
                assert_formula_error(self, formula, "#NUM!")

        assert_formula_error(self, '=BITAND("abc", 1)', "#VALUE!")
        assert_formula_error(self, '=BITLSHIFT(4, "abc")', "#VALUE!")
        assert_formula_error(self, "=BITOR(-1, 1/0)", "#DIV/0!")
        assert_formula_error(self, "=BITRSHIFT(1, #N/A)", "#N/A")


class ErrorFunctionTests(unittest.TestCase):
    def test_erf_and_erf_precise_values_and_identities(self):
        self.assertEqual(eval_formula("=ERF(0)"), 0.0)
        self.assertEqual(eval_formula("=ERF.PRECISE(0)"), 0.0)
        self.assertEqual(eval_formula("=ERF(1, 1)"), 0.0)
        self.assertFalse(math.copysign(1.0, eval_formula("=ERF(0)")) < 0)

        for x in (-3.5, -1.0, -0.5, 0.0, 0.5, 0.745, 1.0, 2.5, 5.0):
            with self.subTest(x=x):
                expected = math.erf(x)
                assert_excel_close(self, eval_formula("=ERF(A1)", {"A1": x}), expected)
                assert_excel_close(self, eval_formula("=ERF.PRECISE(A1)", {"A1": x}), expected)
                # Odd symmetry
                assert_excel_close(
                    self,
                    eval_formula("=ERF(-A1)", {"A1": x}),
                    -expected,
                )

        # Two-argument ERF(lower, upper)
        assert_excel_close(self, eval_formula("=ERF(0, 1.5)"), math.erf(1.5))
        assert_excel_close(self, eval_formula("=ERF(1, 0)"), -math.erf(1.0))
        assert_excel_close(self, eval_formula("=ERF(-1, 1)"), 2.0 * math.erf(1.0))
        assert_excel_close(self, eval_formula("=ERF(-2, -1)"), math.erf(-1.0) - math.erf(-2.0))
        assert_excel_close(self, eval_formula("=ERF(0.745,)"), math.erf(0.745))
        # Tail accuracy without catastrophic cancellation
        tail_expected = math.erfc(5.0) - math.erfc(6.0)
        assert_excel_close(self, eval_formula("=ERF(5, 6)"), tail_expected)
        assert_excel_close(self, eval_formula("=ERF(-6, -5)"), tail_expected)

    def test_erfc_and_erfc_precise_values_and_identities(self):
        self.assertEqual(eval_formula("=ERFC(0)"), 1.0)
        self.assertEqual(eval_formula("=ERFC.PRECISE(0)"), 1.0)

        for x in (-3.0, -1.0, 0.0, 0.5, 1.0, 3.0, 10.0):
            with self.subTest(x=x):
                expected = math.erfc(x)
                assert_excel_close(self, eval_formula("=ERFC(A1)", {"A1": x}), expected)
                assert_excel_close(self, eval_formula("=ERFC.PRECISE(A1)", {"A1": x}), expected)
                # Complementary identity: erf(x) + erfc(x) == 1
                assert_excel_close(
                    self,
                    eval_formula("=ERF(A1)+ERFC(A1)", {"A1": x}),
                    1.0,
                )

        # Large finite inputs stay finite
        self.assertEqual(eval_formula("=ERF(1E100)"), 1.0)
        self.assertEqual(eval_formula("=ERF(-1E100)"), -1.0)
        self.assertEqual(eval_formula("=ERFC(1E100)"), 0.0)
        self.assertEqual(eval_formula("=ERFC(-1E100)"), 2.0)

    def test_erf_erfc_errors(self):
        for formula in (
            '=ERF("abc")',
            '=ERF(0, "abc")',
            '=ERF.PRECISE("abc")',
            '=ERFC("abc")',
            '=ERFC.PRECISE("abc")',
            "=ERF(A1:A2)",
        ):
            with self.subTest(formula=formula):
                assert_formula_error(self, formula, "#VALUE!", {"A1": 1, "A2": 2})

        assert_formula_error(self, "=ERF(1/0)", "#DIV/0!")
        assert_formula_error(self, "=ERF(0, #N/A)", "#N/A")
        assert_formula_error(self, "=ERFC(#REF!)", "#REF!")


class DeltaAndGestepTests(unittest.TestCase):
    def test_delta_values(self):
        self.assertEqual(eval_formula("=DELTA(5, 4)"), 0)
        self.assertEqual(eval_formula("=DELTA(5, 5)"), 1)
        self.assertEqual(eval_formula("=DELTA(0.5, 0)"), 0)
        self.assertEqual(eval_formula("=DELTA(0)"), 1)
        self.assertEqual(eval_formula("=DELTA(1)"), 0)
        self.assertEqual(eval_formula("=DELTA(-0.0, 0.0)"), 1)
        self.assertEqual(eval_formula("=DELTA(0,)"), 1)
        self.assertEqual(eval_formula("=DELTA(, 0)"), 1)
        self.assertEqual(eval_formula("=DELTA(A1)", {"A1": None}), 1)
        self.assertEqual(eval_formula('=DELTA("5", 5)'), 1)
        self.assertEqual(eval_formula('=DELTA(" -2.5 ", -2.5)'), 1)
        self.assertEqual(
            eval_formula("=DELTA(A1, A2)", {"A1": Temporal("2026-01-01", "date"), "A2": Temporal("2026-01-01", "date")}),
            1,
        )

    def test_gestep_values(self):
        self.assertEqual(eval_formula("=GESTEP(5, 4)"), 1)
        self.assertEqual(eval_formula("=GESTEP(5, 5)"), 1)
        self.assertEqual(eval_formula("=GESTEP(4, 5)"), 0)
        self.assertEqual(eval_formula("=GESTEP(-4, -5)"), 1)
        self.assertEqual(eval_formula("=GESTEP(-1)"), 0)
        self.assertEqual(eval_formula("=GESTEP(0)"), 1)
        self.assertEqual(eval_formula("=GESTEP(0.0001)"), 1)
        self.assertEqual(eval_formula("=GESTEP(-0.0001)"), 0)
        self.assertEqual(eval_formula("=GESTEP(0,)"), 1)
        self.assertEqual(eval_formula("=GESTEP(A1)", {"A1": None}), 1)
        self.assertEqual(eval_formula('=GESTEP("5", "4.5")'), 1)
        self.assertEqual(
            eval_formula("=GESTEP(A1, A2)", {"A1": Temporal("2026-01-02", "date"), "A2": Temporal("2026-01-01", "date")}),
            1,
        )

    def test_delta_and_gestep_reject_booleans_and_non_numeric_text(self):
        for formula in (
            "=DELTA(TRUE)",
            "=DELTA(FALSE, 0)",
            "=DELTA(1, TRUE)",
            '=DELTA("abc")',
            '=DELTA(1, "abc")',
            '=DELTA("TRUE", 1)',
            "=DELTA(A1:A2)",
            "=GESTEP(TRUE)",
            "=GESTEP(FALSE, 0)",
            "=GESTEP(1, FALSE)",
            '=GESTEP("abc")',
            '=GESTEP(1, "abc")',
            '=GESTEP("FALSE", 0)',
            "=GESTEP(A1:A2)",
        ):
            with self.subTest(formula=formula):
                assert_formula_error(self, formula, "#VALUE!", {"A1": 1, "A2": 2})

        assert_formula_error(self, "=DELTA(1/0, 1)", "#DIV/0!")
        assert_formula_error(self, "=DELTA(1, #N/A)", "#N/A")
        assert_formula_error(self, "=GESTEP(1/0)", "#DIV/0!")
        assert_formula_error(self, "=GESTEP(1, #REF!)", "#REF!")


if __name__ == "__main__":
    unittest.main()
