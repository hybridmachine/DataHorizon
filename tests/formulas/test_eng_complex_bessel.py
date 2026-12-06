# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for Phase 5 Worker 5D: Complex, CONVERT, and Bessel functions."""

from contextlib import closing
import cmath
import math
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.fn_eng_complex import format_complex, parse_complex
from datahorizon.formulas.registry import REGISTRY, load_module
from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)

_MODULES = ("fn_eng_complex", "fn_eng_convert", "fn_eng_bessel")

_EXPECTED_COMPLEX = {
    "COMPLEX",
    "IMABS",
    "IMAGINARY",
    "IMARGUMENT",
    "IMCONJUGATE",
    "IMCOS",
    "IMCOSH",
    "IMCOT",
    "IMCSC",
    "IMCSCH",
    "IMDIV",
    "IMEXP",
    "IMLN",
    "IMLOG10",
    "IMLOG2",
    "IMPOWER",
    "IMPRODUCT",
    "IMREAL",
    "IMSEC",
    "IMSECH",
    "IMSIN",
    "IMSINH",
    "IMSQRT",
    "IMSUB",
    "IMSUM",
    "IMTAN",
}
_EXPECTED_XLFN = {"IMCOSH", "IMCOT", "IMCSC", "IMCSCH", "IMSEC", "IMSECH", "IMSINH", "IMTAN"}
_EXPECTED_BESSEL = {"BESSELI", "BESSELJ", "BESSELK", "BESSELY"}


def _ev(source, cells=None, **kwargs):
    return eval_formula(source, cells, extra_modules=_MODULES, **kwargs)


def _ev_complex(source, cells=None):
    raw = _ev(source, cells)
    z, suf = parse_complex(raw)
    return z, suf, raw


class EngCatalogAndRegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for mod in _MODULES:
            load_module(mod)

    def test_module_catalogs_and_exact_workbook_examples(self):
        for mod_name in _MODULES:
            verify_module_catalog(self, mod_name)
            mod = load_module(mod_name)
            specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
            with tempfile.TemporaryDirectory() as temp:
                for idx, spec in enumerate(sorted(specs, key=lambda s: s.name)):
                    self.assertEqual(spec.category, "Engineering", spec.name)
                    for ex_idx, example in enumerate(spec.examples):
                        with closing(Workbook(Path(temp) / f"{mod_name}_{idx}_{ex_idx}.dhwb", create=True)) as book:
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
                            self.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                            self.assertEqual(cell["value"], example["result"], f"{spec.name}: {example['formula']}")

    def test_exact_function_counts_and_xlfn_metadata(self):
        mod_complex = load_module("fn_eng_complex")
        mod_convert = load_module("fn_eng_convert")
        mod_bessel = load_module("fn_eng_bessel")

        complex_names = {s.name for s in REGISTRY.values() if s.handler.__module__ == mod_complex.__name__}
        convert_names = {s.name for s in REGISTRY.values() if s.handler.__module__ == mod_convert.__name__}
        bessel_names = {s.name for s in REGISTRY.values() if s.handler.__module__ == mod_bessel.__name__}

        self.assertEqual(complex_names, _EXPECTED_COMPLEX)
        self.assertEqual(len(complex_names), 26)
        self.assertEqual(convert_names, {"CONVERT"})
        self.assertEqual(bessel_names, _EXPECTED_BESSEL)
        self.assertEqual(len(complex_names | convert_names | bessel_names), 31)

        for name in _EXPECTED_COMPLEX:
            spec = REGISTRY[name]
            expected_xlfn = "_xlfn." if name in _EXPECTED_XLFN else None
            self.assertEqual(spec.xlfn, expected_xlfn, f"{name} xlfn mismatch")


class ComplexFunctionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for mod in _MODULES:
            load_module(mod)

    def _assert_complex_close(self, actual_str, expected: complex, *, expected_suffix=None, tier=1, msg=None):
        z, suf = parse_complex(actual_str)
        rel_tol, abs_tol = (1e-12, 1e-15) if tier == 1 else (1e-9, 1e-12)
        self.assertTrue(
            cmath.isclose(z, expected, rel_tol=rel_tol, abs_tol=abs_tol),
            f"{z!r} != {expected!r} within tier {tier} ({msg or actual_str})",
        )
        if expected_suffix is not None and z.imag != 0.0:
            self.assertEqual(suf, expected_suffix, msg)

    def test_parser_and_formatter_edge_cases(self):
        cases = [
            ("0", 0j, None),
            ("5", 5 + 0j, None),
            ("-5.25", -5.25 + 0j, None),
            ("+3.5", 3.5 + 0j, None),
            ("i", 1j, "i"),
            ("+i", 1j, "i"),
            ("-i", -1j, "i"),
            ("j", 1j, "j"),
            ("-j", -1j, "j"),
            ("3i", 3j, "i"),
            ("-3.5j", -3.5j, "j"),
            ("3+4i", 3 + 4j, "i"),
            ("3-4i", 3 - 4j, "i"),
            ("3+i", 3 + 1j, "i"),
            ("3-i", 3 - 1j, "i"),
            ("-3+4j", -3 + 4j, "j"),
            ("1.5e-2+3e4i", 1.5e-2 + 3e4j, "i"),
            ("-1.2E+3-4.5e-2j", -1.2e3 - 4.5e-2j, "j"),
            ("1e-5-i", 1e-5 - 1j, "i"),
            (".5-.5i", 0.5 - 0.5j, "i"),
            ("", 0j, None),
        ]
        for text, expected_z, expected_suf in cases:
            z, suf = parse_complex(text)
            self.assertEqual(z, expected_z, text)
            self.assertEqual(suf, expected_suf, text)

        # Formatting zero omission and unit imaginary omission
        self.assertEqual(format_complex(0, 0), "0")
        self.assertEqual(format_complex(-0.0, -0.0), "0")
        self.assertEqual(format_complex(0, 1), "i")
        self.assertEqual(format_complex(0, -1), "-i")
        self.assertEqual(format_complex(0, 1, "j"), "j")
        self.assertEqual(format_complex(0, -1, "j"), "-j")
        self.assertEqual(format_complex(3, 1), "3+i")
        self.assertEqual(format_complex(3, -1), "3-i")
        self.assertEqual(format_complex(3, 0), "3")
        self.assertEqual(format_complex(-3, 0), "-3")
        self.assertEqual(format_complex(0, 5, "j"), "5j")
        self.assertEqual(format_complex(0, -5, "j"), "-5j")

    def test_invalid_complex_strings_and_booleans(self):
        bad_strings = [
            "3 + 4i",
            " 3+4i",
            "3+4i ",
            "3+4I",
            "3+4J",
            "I",
            "J",
            "3+4k",
            "abc",
            "3++4i",
            "3+-4i",
            "i+3",
            "1e+i",
        ]
        for bad in bad_strings:
            assert_formula_error(self, f'=IMREAL("{bad}")', "#NUM!", extra_modules=_MODULES)
            assert_formula_error(self, f'=IMABS("{bad}")', "#NUM!", extra_modules=_MODULES)

        assert_formula_error(self, "=IMREAL(TRUE)", "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, "=COMPLEX(TRUE, 1)", "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=COMPLEX(3, 4, "I")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=COMPLEX(3, 4, "k")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=COMPLEX(3, 4, "")', "#VALUE!", extra_modules=_MODULES)

    def test_complex_construction_and_components(self):
        self.assertEqual(_ev("=COMPLEX(3, 4)"), "3+4i")
        self.assertEqual(_ev('=COMPLEX(3, 4, "j")'), "3+4j")
        self.assertEqual(_ev("=COMPLEX(0, 1)"), "i")
        self.assertEqual(_ev("=COMPLEX(0, -1)"), "-i")
        self.assertEqual(_ev("=COMPLEX(3, 1)"), "3+i")
        self.assertEqual(_ev("=COMPLEX(3, -1)"), "3-i")
        self.assertEqual(_ev("=COMPLEX(3, 0)"), "3")
        self.assertEqual(_ev("=COMPLEX(0, 0)"), "0")
        self.assertEqual(_ev("=COMPLEX(0, 0, )"), "0")

        self.assertEqual(_ev('=IMREAL("6-9i")'), 6.0)
        self.assertEqual(_ev('=IMAGINARY("6-9i")'), -9.0)
        self.assertEqual(_ev('=IMREAL("5")'), 5.0)
        self.assertEqual(_ev('=IMAGINARY("5")'), 0.0)
        self.assertEqual(_ev('=IMREAL("i")'), 0.0)
        self.assertEqual(_ev('=IMAGINARY("i")'), 1.0)
        self.assertEqual(_ev('=IMAGINARY("-j")'), -1.0)
        self.assertEqual(_ev("=IMREAL(A1)", {"A1": None}), 0.0)

        assert_excel_close(self, _ev('=IMABS("5+12i")'), 13.0)
        assert_excel_close(self, _ev('=IMABS("3-4j")'), 5.0)
        self.assertEqual(_ev('=IMABS("0")'), 0.0)

        assert_excel_close(self, _ev('=IMARGUMENT("1+i")'), math.pi / 4.0)
        assert_excel_close(self, _ev('=IMARGUMENT("-1")'), math.pi)
        assert_excel_close(self, _ev('=IMARGUMENT("-i")'), -math.pi / 2.0)
        assert_excel_close(self, _ev('=IMARGUMENT("3+4i")'), math.atan2(4.0, 3.0))
        assert_formula_error(self, '=IMARGUMENT("0")', "#DIV/0!", extra_modules=_MODULES)
        assert_formula_error(self, "=IMARGUMENT(0)", "#DIV/0!", extra_modules=_MODULES)

        self.assertEqual(_ev('=IMCONJUGATE("3+4i")'), "3-4i")
        self.assertEqual(_ev('=IMCONJUGATE("3-4j")'), "3+4j")
        self.assertEqual(_ev('=IMCONJUGATE("5")'), "5")

    def test_arithmetic_ranges_and_suffix_preservation(self):
        self.assertEqual(_ev('=IMSUM("3+4i", "5-3i")'), "8+i")
        self.assertEqual(_ev('=IMSUM("3+4j", 2, "-1-2j")'), "4+2j")
        self.assertEqual(_ev('=IMSUB("13+4i", "5+3i")'), "8+i")
        self.assertEqual(_ev('=IMSUB("13+4j", "5+3j")'), "8+j")
        self.assertEqual(_ev('=IMPRODUCT("3+4i", "5-3i")'), "27+11i")
        self.assertEqual(_ev('=IMPRODUCT("1+2j", "3+4j")'), "-5+10j")
        self.assertEqual(_ev('=IMDIV("-238+240i", "10+24i")'), "5+12i")
        self.assertEqual(_ev('=IMDIV("-238+240j", "10+24j")'), "5+12j")

        # Range support + empty cell skipping in IMSUM and IMPRODUCT
        cells = {"A1": "1+2i", "A2": None, "A3": "3-i", "A4": 2}
        self.assertEqual(_ev("=IMSUM(A1:A4)", cells), "6+i")
        # (1+2i)*(3-i)*2 = (5+5i)*2 = 10+10i
        self.assertEqual(_ev("=IMPRODUCT(A1:A4)", cells), "10+10i")
        # All-empty range
        self.assertEqual(_ev("=IMSUM(B1:B3)", cells), "0")
        self.assertEqual(_ev("=IMPRODUCT(B1:B3)", cells), "0")

        # Mixed 'i' and 'j' suffixes -> #VALUE!
        assert_formula_error(self, '=IMSUM("1+i", "1+j")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMSUB("1+i", "1+j")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMPRODUCT("1+i", "1+j")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMDIV("1+i", "1+j")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, "=IMSUM(A1:A2)", "#VALUE!", {"A1": "1+i", "A2": "2+j"}, extra_modules=_MODULES)

        # Division by zero -> #NUM!
        assert_formula_error(self, '=IMDIV("1+i", "0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMDIV("1+i", 0)', "#NUM!", extra_modules=_MODULES)

        # Product * conjugate = |z|^2
        cells_z = {"A1": "3.5-2.25i"}
        prod_conj = _ev("=IMPRODUCT(A1, IMCONJUGATE(A1))", cells_z)
        abs_sq = _ev("=IMABS(A1)^2", cells_z)
        self._assert_complex_close(prod_conj, complex(abs_sq, 0.0))

    def test_exp_log_power_sqrt_and_identities(self):
        z_str = "1.2-0.7i"
        z = 1.2 - 0.7j
        self._assert_complex_close(_ev(f'=IMEXP("{z_str}")'), cmath.exp(z), expected_suffix="i")
        self._assert_complex_close(_ev(f'=IMLN("{z_str}")'), cmath.log(z), expected_suffix="i")
        self._assert_complex_close(_ev(f'=IMLOG10("{z_str}")'), cmath.log10(z), expected_suffix="i")
        self._assert_complex_close(_ev(f'=IMLOG2("{z_str}")'), cmath.log(z) / math.log(2.0), expected_suffix="i")
        self._assert_complex_close(_ev(f'=IMSQRT("{z_str}")'), cmath.sqrt(z), expected_suffix="i")
        self._assert_complex_close(_ev(f'=IMPOWER("{z_str}", 2.5)'), z ** 2.5, expected_suffix="i")

        # Suffix 'j' preservation
        self._assert_complex_close(_ev('=IMEXP("1+2j")'), cmath.exp(1 + 2j), expected_suffix="j")
        self._assert_complex_close(_ev('=IMSQRT("3+4j")'), 2 + 1j, expected_suffix="j")
        self.assertEqual(_ev('=IMPOWER("i", 2)'), "-1")
        self.assertEqual(_ev('=IMPOWER("2+3j", 3)'), "-46+9j")
        self.assertEqual(_ev('=IMPOWER("0", 2)'), "0")

        # Round-trip identities: exp(ln(z)) == z, ln(exp(z)) == z, sqrt(z)^2 == z
        self._assert_complex_close(_ev(f'=IMEXP(IMLN("{z_str}"))'), z)
        self._assert_complex_close(_ev(f'=IMLN(IMEXP("{z_str}"))'), z)
        self._assert_complex_close(_ev(f'=IMPOWER(IMSQRT("{z_str}"), 2)'), z)
        # Euler's identity: exp(i*pi) == -1
        self._assert_complex_close(_ev('=IMEXP(COMPLEX(0, PI()))'), -1 + 0j)

        # Singularities & overflow
        assert_formula_error(self, '=IMLN("0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMLOG10("0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMLOG2("0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMPOWER("0", 0)', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMPOWER("0", -2)', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMEXP("1000")', "#NUM!", extra_modules=_MODULES)

    def test_trig_and_hyperbolic_complex_identities(self):
        for z_str, z, suf in [("1.1+0.8i", 1.1 + 0.8j, "i"), ("-0.5+1.3j", -0.5 + 1.3j, "j")]:
            self._assert_complex_close(_ev(f'=IMSIN("{z_str}")'), cmath.sin(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMCOS("{z_str}")'), cmath.cos(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMTAN("{z_str}")'), cmath.tan(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMCOT("{z_str}")'), 1.0 / cmath.tan(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMSEC("{z_str}")'), 1.0 / cmath.cos(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMCSC("{z_str}")'), 1.0 / cmath.sin(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMSINH("{z_str}")'), cmath.sinh(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMCOSH("{z_str}")'), cmath.cosh(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMSECH("{z_str}")'), 1.0 / cmath.cosh(z), expected_suffix=suf)
            self._assert_complex_close(_ev(f'=IMCSCH("{z_str}")'), 1.0 / cmath.sinh(z), expected_suffix=suf)

            # Pythagorean circular and hyperbolic identities via worksheet formulas
            cells = {"A1": z_str}
            self._assert_complex_close(
                _ev("=IMSUM(IMPOWER(IMSIN(A1), 2), IMPOWER(IMCOS(A1), 2))", cells),
                1 + 0j,
            )
            self._assert_complex_close(
                _ev("=IMSUB(IMPOWER(IMCOSH(A1), 2), IMPOWER(IMSINH(A1), 2))", cells),
                1 + 0j,
            )
            self._assert_complex_close(
                _ev("=IMPRODUCT(IMTAN(A1), IMCOT(A1))", cells),
                1 + 0j,
            )
            self._assert_complex_close(
                _ev("=IMPRODUCT(IMSEC(A1), IMCOS(A1))", cells),
                1 + 0j,
            )
            self._assert_complex_close(
                _ev("=IMPRODUCT(IMCSC(A1), IMSIN(A1))", cells),
                1 + 0j,
            )
            self._assert_complex_close(
                _ev("=IMPRODUCT(IMSECH(A1), IMCOSH(A1))", cells),
                1 + 0j,
            )
            self._assert_complex_close(
                _ev("=IMPRODUCT(IMCSCH(A1), IMSINH(A1))", cells),
                1 + 0j,
            )

        # Singularities at 0
        assert_formula_error(self, '=IMCOT("0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMCSC("0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, '=IMCSCH("0")', "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, "=IMCOT(0)", "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, "=IMCSC(0)", "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, "=IMCSCH(0)", "#NUM!", extra_modules=_MODULES)

        # Reciprocals underflowing cleanly for large hyperbolic arguments
        self.assertEqual(_ev('=IMSECH("1000")'), "0")
        self.assertEqual(_ev('=IMCSCH("1000")'), "0")


class ConvertFunctionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for mod in _MODULES:
            load_module(mod)

    def test_all_13_measurement_groups(self):
        # 1. Weight / Mass
        assert_excel_close(self, _ev('=CONVERT(1, "lbm", "g")'), 453.59237)
        assert_excel_close(self, _ev('=CONVERT(1, "lbm", "ozm")'), 16.0)
        assert_excel_close(self, _ev('=CONVERT(1, "lbm", "grain")'), 7000.0)
        assert_excel_close(self, _ev('=CONVERT(1, "stone", "lbm")'), 14.0)
        assert_excel_close(self, _ev('=CONVERT(1, "cwt", "lbm")'), 100.0)
        assert_excel_close(self, _ev('=CONVERT(1, "uk_cwt", "lbm")'), 112.0)
        assert_excel_close(self, _ev('=CONVERT(1, "ton", "lbm")'), 2000.0)
        assert_excel_close(self, _ev('=CONVERT(1, "uk_ton", "lbm")'), 2240.0)
        assert_excel_close(self, _ev('=CONVERT(1, "sg", "lbm")'), 9.80665 / 0.3048)
        assert_excel_close(self, _ev('=CONVERT(1, "u", "g")'), 1.66053886e-24)
        assert_excel_close(self, _ev('=CONVERT(1, "ku", "u")'), 1000.0)

        # 2. Distance
        assert_excel_close(self, _ev('=CONVERT(1, "mi", "ft")'), 5280.0)
        assert_excel_close(self, _ev('=CONVERT(1, "yd", "in")'), 36.0)
        assert_excel_close(self, _ev('=CONVERT(1, "Nmi", "m")'), 1852.0)
        assert_excel_close(self, _ev('=CONVERT(1, "ell", "in")'), 45.0)
        assert_excel_close(self, _ev('=CONVERT(1, "ang", "nm")'), 0.1)
        assert_excel_close(self, _ev('=CONVERT(1, "ly", "m")'), 9460730472580800.0)
        assert_excel_close(self, _ev('=CONVERT(1, "parsec", "ly")'), 3.261563777167433)
        assert_excel_close(self, _ev('=CONVERT(72, "Pica", "in")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(72, "Picapt", "in")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(6, "pica", "in")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "pica", "Pica")'), 12.0)
        assert_excel_close(self, _ev('=CONVERT(1, "survey_mi", "m")'), 6336000.0 / 3937.0)

        # 3. Time
        assert_excel_close(self, _ev('=CONVERT(1, "yr", "day")'), 365.25)
        assert_excel_close(self, _ev('=CONVERT(1, "day", "hr")'), 24.0)
        assert_excel_close(self, _ev('=CONVERT(1, "hr", "mn")'), 60.0)
        assert_excel_close(self, _ev('=CONVERT(1, "mn", "sec")'), 60.0)
        assert_excel_close(self, _ev('=CONVERT(1, "sec", "msec")'), 1000.0)

        # 4. Pressure
        assert_excel_close(self, _ev('=CONVERT(1, "atm", "Pa")'), 101325.0)
        assert_excel_close(self, _ev('=CONVERT(1, "at", "p")'), 101325.0)
        assert_excel_close(self, _ev('=CONVERT(1, "atm", "Torr")'), 760.0)
        assert_excel_close(self, _ev('=CONVERT(1, "atm", "mmHg")'), 760.0)
        assert_excel_close(self, _ev('=CONVERT(1, "PSI", "Pa")'), 6894.757293168361)

        # 5. Force
        assert_excel_close(self, _ev('=CONVERT(1, "N", "dyn")'), 1e5)
        assert_excel_close(self, _ev('=CONVERT(1, "N", "dy")'), 1e5)
        assert_excel_close(self, _ev('=CONVERT(1, "lbf", "N")'), 4.4482216152605)
        assert_excel_close(self, _ev('=CONVERT(1, "kpond", "N")'), 9.80665)

        # 6. Energy
        assert_excel_close(self, _ev('=CONVERT(1, "J", "e")'), 1e7)
        assert_excel_close(self, _ev('=CONVERT(1, "c", "J")'), 4.184)
        assert_excel_close(self, _ev('=CONVERT(1, "cal", "J")'), 4.1868)
        assert_excel_close(self, _ev('=CONVERT(1, "Wh", "J")'), 3600.0)
        assert_excel_close(self, _ev('=CONVERT(1, "kWh", "MJ")'), 3.6)
        assert_excel_close(self, _ev('=CONVERT(1, "wh", "J")'), 3600.0)
        assert_excel_close(self, _ev('=CONVERT(1, "HPh", "flb")'), 550.0 * 3600.0)
        assert_excel_close(self, _ev('=CONVERT(1, "hh", "HPh")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "BTU", "J")'), 1055.05585262)
        assert_excel_close(self, _ev('=CONVERT(1, "btu", "BTU")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "MeV", "ev")'), 1e6)
        assert_excel_close(self, _ev('=CONVERT(1, "eV", "J")'), 1.602176634e-19)

        # 7. Power
        assert_excel_close(self, _ev('=CONVERT(1, "HP", "W")'), 745.6998715822702)
        assert_excel_close(self, _ev('=CONVERT(1, "h", "w")'), 745.6998715822702)
        assert_excel_close(self, _ev('=CONVERT(1, "PS", "W")'), 735.49875)
        assert_excel_close(self, _ev('=CONVERT(1, "kW", "W")'), 1000.0)

        # 8. Magnetism
        assert_excel_close(self, _ev('=CONVERT(1, "T", "ga")'), 1e4)
        assert_excel_close(self, _ev('=CONVERT(1, "mT", "ga")'), 10.0)

        # 9. Temperature (affine)
        assert_excel_close(self, _ev('=CONVERT(0, "C", "F")'), 32.0)
        assert_excel_close(self, _ev('=CONVERT(100, "cel", "fah")'), 212.0)
        assert_excel_close(self, _ev('=CONVERT(-40, "F", "C")'), -40.0)
        assert_excel_close(self, _ev('=CONVERT(0, "C", "K")'), 273.15)
        assert_excel_close(self, _ev('=CONVERT(0, "kel", "C")'), -273.15)
        assert_excel_close(self, _ev('=CONVERT(0, "C", "mK")'), 273150.0)
        assert_excel_close(self, _ev('=CONVERT(1000, "mK", "K")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(0, "C", "Rank")'), 491.67)
        assert_excel_close(self, _ev('=CONVERT(0, "Rank", "F")'), -459.67)
        assert_excel_close(self, _ev('=CONVERT(100, "C", "Reau")'), 80.0)
        assert_excel_close(self, _ev('=CONVERT(80, "Reau", "F")'), 212.0)
        assert_excel_close(self, _ev('=CONVERT(25, "C", "cel")'), 25.0)

        # 10. Volume
        assert_excel_close(self, _ev('=CONVERT(1, "gal", "in3")'), 231.0)
        assert_excel_close(self, _ev('=CONVERT(1, "gal", "qt")'), 4.0)
        assert_excel_close(self, _ev('=CONVERT(1, "gal", "pt")'), 8.0)
        assert_excel_close(self, _ev('=CONVERT(1, "pt", "us_pt")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "gal", "cup")'), 16.0)
        assert_excel_close(self, _ev('=CONVERT(1, "gal", "oz")'), 128.0)
        assert_excel_close(self, _ev('=CONVERT(1, "oz", "tbs")'), 2.0)
        assert_excel_close(self, _ev('=CONVERT(1, "tbs", "tsp")'), 3.0)
        assert_excel_close(self, _ev('=CONVERT(1, "tspm", "ml")'), 5.0)
        assert_excel_close(self, _ev('=CONVERT(1, "barrel", "gal")'), 42.0)
        assert_excel_close(self, _ev('=CONVERT(1, "bushel", "in3")'), 2150.42)
        assert_excel_close(self, _ev('=CONVERT(1, "uk_gal", "L")'), 4.54609)
        assert_excel_close(self, _ev('=CONVERT(1, "uk_gal", "uk_qt")'), 4.0)
        assert_excel_close(self, _ev('=CONVERT(1, "uk_gal", "uk_pt")'), 8.0)
        assert_excel_close(self, _ev('=CONVERT(1, "l", "lt")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "GRT", "ft3")'), 100.0)
        assert_excel_close(self, _ev('=CONVERT(1, "regton", "GRT")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "MTON", "ft3")'), 40.0)
        assert_excel_close(self, _ev('=CONVERT(1, "yd3", "ft3")'), 27.0)
        assert_excel_close(self, _ev('=CONVERT(1, "mi3", "yd3")'), 1760.0 ** 3)
        assert_excel_close(self, _ev('=CONVERT(1, "Nmi3", "m3")'), 1852.0 ** 3)
        assert_excel_close(self, _ev('=CONVERT(1, "ang3", "m3")'), 1e-30)
        assert_excel_close(self, _ev('=CONVERT(1, "ly3", "m3")'), 9460730472580800.0 ** 3)
        assert_excel_close(self, _ev('=CONVERT(72^3, "Pica3", "in3")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(72^3, "Picapt3", "in3")'), 1.0)

        # 11. Area
        assert_excel_close(self, _ev('=CONVERT(1, "ha", "m2")'), 10000.0)
        assert_excel_close(self, _ev('=CONVERT(1, "ar", "m2")'), 100.0)
        assert_excel_close(self, _ev('=CONVERT(1, "har", "ha")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "Morgen", "m2")'), 2500.0)
        assert_excel_close(self, _ev('=CONVERT(1, "uk_acre", "ft2")'), 43560.0)
        assert_excel_close(self, _ev('=CONVERT(1, "us_acre", "m2")'), 43560.0 * (1200.0 / 3937.0) ** 2)
        assert_excel_close(self, _ev('=CONVERT(1, "yd2", "ft2")'), 9.0)
        assert_excel_close(self, _ev('=CONVERT(1, "ft2", "in2")'), 144.0)
        assert_excel_close(self, _ev('=CONVERT(1, "mi2", "uk_acre")'), 640.0)
        assert_excel_close(self, _ev('=CONVERT(1, "Nmi2", "m2")'), 1852.0 ** 2)
        assert_excel_close(self, _ev('=CONVERT(1, "ang2", "m2")'), 1e-20)
        assert_excel_close(self, _ev('=CONVERT(1, "ly2", "m2")'), 9460730472580800.0 ** 2)
        assert_excel_close(self, _ev('=CONVERT(72^2, "Pica2", "in2")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(72^2, "Picapt2", "in2")'), 1.0)

        # 12. Information
        assert_excel_close(self, _ev('=CONVERT(1, "byte", "bit")'), 8.0)
        assert_excel_close(self, _ev('=CONVERT(1, "kbyte", "byte")'), 1000.0)
        assert_excel_close(self, _ev('=CONVERT(1, "kibyte", "byte")'), 1024.0)
        assert_excel_close(self, _ev('=CONVERT(1, "Mibyte", "kibyte")'), 1024.0)
        assert_excel_close(self, _ev('=CONVERT(1, "Gibyte", "bit")'), 8.0 * (1024.0 ** 3))

        # 13. Speed
        assert_excel_close(self, _ev('=CONVERT(1, "m/s", "m/h")'), 3600.0)
        assert_excel_close(self, _ev('=CONVERT(1, "m/sec", "m/hr")'), 3600.0)
        assert_excel_close(self, _ev('=CONVERT(36, "km/h", "m/s")'), 10.0)
        assert_excel_close(self, _ev('=CONVERT(1, "kn", "m/h")'), 1852.0)
        assert_excel_close(self, _ev('=CONVERT(1, "admkn", "m/h")'), 6080.0 * 0.3048)
        assert_excel_close(self, _ev('=CONVERT(60, "mph", "m/s")'), 60.0 * 1609.344 / 3600.0)

    def test_all_si_and_iec_prefixes_and_powered_scaling(self):
        si_prefixes = [
            ("Y", 1e24), ("Z", 1e21), ("E", 1e18), ("P", 1e15), ("T", 1e12),
            ("G", 1e9), ("M", 1e6), ("k", 1e3), ("h", 1e2), ("e", 1e1), ("da", 1e1),
            ("d", 1e-1), ("c", 1e-2), ("m", 1e-3), ("u", 1e-6), ("n", 1e-9),
            ("p", 1e-12), ("f", 1e-15), ("a", 1e-18), ("z", 1e-21), ("y", 1e-24),
        ]
        for prefix, factor in si_prefixes:
            assert_excel_close(self, _ev(f'=CONVERT(1, "{prefix}m", "m")'), factor, msg=f"SI prefix {prefix}")

        iec_prefixes = [
            ("ki", 2**10), ("Mi", 2**20), ("Gi", 2**30), ("Ti", 2**40),
            ("Pi", 2**50), ("Ei", 2**60), ("Zi", 2**70), ("Yi", 2**80),
        ]
        for prefix, factor in iec_prefixes:
            assert_excel_close(self, _ev(f'=CONVERT(1, "{prefix}bit", "bit")'), float(factor), msg=f"IEC {prefix}bit")
            assert_excel_close(self, _ev(f'=CONVERT(1, "{prefix}byte", "byte")'), float(factor), msg=f"IEC {prefix}byte")

        # Squared and cubed prefix scaling on m2, m3, ang2, ang3
        assert_excel_close(self, _ev('=CONVERT(1, "km2", "m2")'), 1e6)
        assert_excel_close(self, _ev('=CONVERT(1, "cm2", "m2")'), 1e-4)
        assert_excel_close(self, _ev('=CONVERT(1, "dam2", "m2")'), 100.0)
        assert_excel_close(self, _ev('=CONVERT(1, "cm3", "ml")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "dm3", "l")'), 1.0)
        assert_excel_close(self, _ev('=CONVERT(1, "dam3", "m3")'), 1000.0)
        assert_excel_close(self, _ev('=CONVERT(1, "km3", "m3")'), 1e9)
        assert_excel_close(self, _ev('=CONVERT(1, "kang2", "ang2")'), 1e6)
        assert_excel_close(self, _ev('=CONVERT(1, "kang3", "ang3")'), 1e9)

    def test_convert_errors_and_case_sensitivity(self):
        # Incompatible groups -> #N/A
        assert_formula_error(self, '=CONVERT(1, "m", "g")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "C", "m")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "m2", "m3")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "bit", "sec")', "#N/A", extra_modules=_MODULES)
        # Case sensitivity and invalid prefixes -> #N/A
        assert_formula_error(self, '=CONVERT(1, "KM", "m")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "Kg", "g")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "pa", "Pa")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "kft", "ft")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "kim", "m")', "#N/A", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT(1, "unknown", "m")', "#N/A", extra_modules=_MODULES)
        # Non-numeric / Boolean number -> #VALUE!
        assert_formula_error(self, '=CONVERT(TRUE, "m", "ft")', "#VALUE!", extra_modules=_MODULES)
        assert_formula_error(self, '=CONVERT("abc", "m", "ft")', "#VALUE!", extra_modules=_MODULES)


class BesselFunctionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for mod in _MODULES:
            load_module(mod)

    def test_excel_and_nist_reference_values(self):
        # Official Microsoft Excel documentation examples & high-precision NIST values
        assert_excel_close(self, _ev("=BESSELI(1.5, 1)"), 0.9816664285779074, tier=1)
        assert_excel_close(self, _ev("=BESSELJ(1.9, 2)"), 0.32992572769238724, tier=1)
        assert_excel_close(self, _ev("=BESSELK(1.5, 1)"), 0.2773878004568438, tier=1)
        assert_excel_close(self, _ev("=BESSELY(2.5, 1)"), 0.1459181379667839, tier=1)

        # Additional NIST / Abramowitz & Stegun table reference values
        assert_excel_close(self, _ev("=BESSELJ(1, 0)"), 0.7651976865579666, tier=1)
        assert_excel_close(self, _ev("=BESSELJ(5, 0)"), -0.1775967713143383, tier=1)
        assert_excel_close(self, _ev("=BESSELJ(10, 5)"), -0.2340615281867936, tier=1)
        assert_excel_close(self, _ev("=BESSELJ(50, 0)"), 0.05581232766925175, tier=1)
        assert_excel_close(self, _ev("=BESSELY(1, 0)"), 0.08825696421567697, tier=1)
        assert_excel_close(self, _ev("=BESSELY(5, 0)"), -0.3085176252490338, tier=1)
        assert_excel_close(self, _ev("=BESSELY(10, 3)"), -0.2513626571838373, tier=1)
        assert_excel_close(self, _ev("=BESSELI(1, 0)"), 1.2660658777520084, tier=1)
        assert_excel_close(self, _ev("=BESSELI(5, 2)"), 17.505614966624236, tier=1)
        assert_excel_close(self, _ev("=BESSELK(1, 0)"), 0.4210244382407083, tier=1)
        assert_excel_close(self, _ev("=BESSELK(2, 0)"), 0.1138938727495334, tier=1)
        assert_excel_close(self, _ev("=BESSELK(5, 2)"), 0.00530894371222346, tier=1)

    def test_wronskian_identities_across_regimes(self):
        # Wronskian 1: J_{n+1}(x) * Y_n(x) - J_n(x) * Y_{n+1}(x) == 2 / (pi * x)
        jy_pairs = [
            (0.01, 0), (0.5, 0), (0.5, 3), (1.5, 1), (2.0, 2),
            (2.404825557695773, 0), (5.0, 0), (5.0, 4), (10.0, 0), (10.0, 8),
            (24.9, 5), (25.0, 0), (25.0, 15), (50.0, 0), (50.0, 20), (100.0, 30), (500.0, 5),
        ]
        for x, n in jy_pairs:
            jn = _ev(f"=BESSELJ({x}, {n})")
            jn1 = _ev(f"=BESSELJ({x}, {n + 1})")
            yn = _ev(f"=BESSELY({x}, {n})")
            yn1 = _ev(f"=BESSELY({x}, {n + 1})")
            wronskian = jn1 * yn - jn * yn1
            expected = 2.0 / (math.pi * x)
            assert_excel_close(self, wronskian, expected, tier=2, msg=f"JY Wronskian x={x}, n={n}")

        # Wronskian 2: I_{n+1}(x) * K_n(x) + I_n(x) * K_{n+1}(x) == 1 / x
        ik_pairs = [
            (0.01, 0), (0.5, 0), (0.5, 4), (1.5, 2), (2.0, 0), (2.0, 5),
            (2.1, 3), (5.0, 10), (10.0, 0), (10.0, 20), (25.0, 12),
            (50.0, 30), (100.0, 50), (500.0, 10),
        ]
        for x, n in ik_pairs:
            i_n = _ev(f"=BESSELI({x}, {n})")
            i_n1 = _ev(f"=BESSELI({x}, {n + 1})")
            k_n = _ev(f"=BESSELK({x}, {n})")
            k_n1 = _ev(f"=BESSELK({x}, {n + 1})")
            wronskian = i_n1 * k_n + i_n * k_n1
            expected = 1.0 / x
            assert_excel_close(self, wronskian, expected, tier=2, msg=f"IK Wronskian x={x}, n={n}")

    def test_recurrence_relations(self):
        for x, n in [(0.8, 2), (3.5, 3), (12.0, 5), (30.0, 4)]:
            # J_{n-1} + J_{n+1} == (2n/x) * J_n
            lhs_j = _ev(f"=BESSELJ({x}, {n - 1}) + BESSELJ({x}, {n + 1})")
            rhs_j = _ev(f"=(2*{n}/{x}) * BESSELJ({x}, {n})")
            assert_excel_close(self, lhs_j, rhs_j, tier=2, msg=f"J recurrence x={x}, n={n}")

            # Y_{n-1} + Y_{n+1} == (2n/x) * Y_n
            lhs_y = _ev(f"=BESSELY({x}, {n - 1}) + BESSELY({x}, {n + 1})")
            rhs_y = _ev(f"=(2*{n}/{x}) * BESSELY({x}, {n})")
            assert_excel_close(self, lhs_y, rhs_y, tier=2, msg=f"Y recurrence x={x}, n={n}")

            # I_{n-1} - I_{n+1} == (2n/x) * I_n
            lhs_i = _ev(f"=BESSELI({x}, {n - 1}) - BESSELI({x}, {n + 1})")
            rhs_i = _ev(f"=(2*{n}/{x}) * BESSELI({x}, {n})")
            assert_excel_close(self, lhs_i, rhs_i, tier=2, msg=f"I recurrence x={x}, n={n}")

            # K_{n+1} - K_{n-1} == (2n/x) * K_n
            lhs_k = _ev(f"=BESSELK({x}, {n + 1}) - BESSELK({x}, {n - 1})")
            rhs_k = _ev(f"=(2*{n}/{x}) * BESSELK({x}, {n})")
            assert_excel_close(self, lhs_k, rhs_k, tier=2, msg=f"K recurrence x={x}, n={n}")

    def test_zero_negative_parity_truncation_and_errors(self):
        # x == 0
        self.assertEqual(_ev("=BESSELJ(0, 0)"), 1.0)
        self.assertEqual(_ev("=BESSELJ(0, 3)"), 0.0)
        self.assertEqual(_ev("=BESSELI(0, 0)"), 1.0)
        self.assertEqual(_ev("=BESSELI(0, 3)"), 0.0)

        # Negative x parity: f_n(-x) = (-1)^n f_n(x)
        for n in (0, 1, 2, 3, 4):
            sign = -1.0 if (n & 1) else 1.0
            assert_excel_close(self, _ev(f"=BESSELJ(-3.7, {n})"), sign * _ev(f"=BESSELJ(3.7, {n})"))
            assert_excel_close(self, _ev(f"=BESSELI(-3.7, {n})"), sign * _ev(f"=BESSELI(3.7, {n})"))

        # Truncation of non-integer n toward zero
        self.assertEqual(_ev("=BESSELJ(1.9, 2.9)"), _ev("=BESSELJ(1.9, 2)"))
        self.assertEqual(_ev("=BESSELI(1.5, 1.8)"), _ev("=BESSELI(1.5, 1)"))
        self.assertEqual(_ev("=BESSELK(1.5, 1.99)"), _ev("=BESSELK(1.5, 1)"))
        self.assertEqual(_ev("=BESSELY(2.5, 1.7)"), _ev("=BESSELY(2.5, 1)"))

        # Domain errors
        for fn in ("BESSELI", "BESSELJ", "BESSELK", "BESSELY"):
            assert_formula_error(self, f"={fn}(1.5, -1)", "#NUM!", extra_modules=_MODULES)
            assert_formula_error(self, f"={fn}(1.5, -0.5)", "#NUM!", extra_modules=_MODULES)
            assert_formula_error(self, f"={fn}(TRUE, 1)", "#VALUE!", extra_modules=_MODULES)
            assert_formula_error(self, f"={fn}(1.5, FALSE)", "#VALUE!", extra_modules=_MODULES)
            assert_formula_error(self, f'={fn}("abc", 1)', "#VALUE!", extra_modules=_MODULES)

        for fn in ("BESSELK", "BESSELY"):
            assert_formula_error(self, f"={fn}(0, 0)", "#NUM!", extra_modules=_MODULES)
            assert_formula_error(self, f"={fn}(-1.5, 1)", "#NUM!", extra_modules=_MODULES)

        # Large overflow / clean underflow
        assert_formula_error(self, "=BESSELI(1000, 0)", "#NUM!", extra_modules=_MODULES)
        assert_formula_error(self, "=BESSELK(1, 1000)", "#NUM!", extra_modules=_MODULES)
        self.assertEqual(_ev("=BESSELK(1000, 0)"), 0.0)
        self.assertEqual(_ev("=BESSELJ(1, 500)"), 0.0)


if __name__ == "__main__":
    unittest.main()
