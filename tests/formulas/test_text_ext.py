# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Phase 2C extended Excel Text functions (fn_text_ext.py)."""

from contextlib import closing
from pathlib import Path
import tempfile
import time
import unittest
import uuid

from datahorizon.engine import Workbook
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.temporal import Temporal
from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


def _eval(source, cells=None, **kwargs):
    return eval_formula(source, cells, extra_modules=("fn_text_ext",), **kwargs)


def _assert_err(case, source, code, cells=None, **kwargs):
    assert_formula_error(case, source, code, cells, extra_modules=("fn_text_ext",), **kwargs)


class TextExtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_module("fn_text_ext")

    def test_module_registers_all_21_functions_and_catalog(self):
        expected = {
            "ASC",
            "BAHTTEXT",
            "CHAR",
            "CLEAN",
            "CODE",
            "CONCATENATE",
            "DBCS",
            "NUMBERVALUE",
            "PROPER",
            "REGEXEXTRACT",
            "REGEXREPLACE",
            "REGEXTEST",
            "REPT",
            "T",
            "TEXTAFTER",
            "TEXTBEFORE",
            "UNICHAR",
            "UNICODE",
            "VALUE",
            "VALUETOTEXT",
            "ARRAYTOTEXT",
        }
        self.assertLessEqual(expected, set(REGISTRY))
        verify_module_catalog(self, "fn_text_ext")
        # Also verify exact assertEqual (matching tests/test_function_catalog.py)
        specs = [REGISTRY[name] for name in sorted(expected)]
        with tempfile.TemporaryDirectory() as temp:
            for idx, spec in enumerate(sorted(specs, key=lambda s: s.name)):
                for ex_idx, ex in enumerate(spec.examples):
                    with closing(Workbook(Path(temp) / f"{idx}_{ex_idx}.dhwb", create=True)) as book:
                        book.mutate({
                            "action": "edit",
                            "operation_id": "ex",
                            "expected_state": book.state(),
                            "cells": [*ex.get("inputs", []), {"row": 1, "col": 1, "source": ex["formula"]}],
                        })
                        cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                        self.assertEqual(cell["value"], ex["result"], f"{spec.name}: {ex['formula']}")
                        self.assertEqual(cell["calculation"], "current")

    def test_asc_and_dbcs(self):
        self.assertEqual(_eval('=ASC("\uff25\uff38\uff23\uff25\uff2c\u3000\uff11\uff12\uff13")'), "EXCEL 123")
        self.assertEqual(_eval('=DBCS("EXCEL 123")'), "\uff25\uff38\uff23\uff25\uff2c\u3000\uff11\uff12\uff13")
        # Katakana including voiced/semi-voiced marks
        self.assertEqual(_eval('=ASC("カタカナ ガパヴ")'), "ｶﾀｶﾅ ｶﾞﾊﾟｳﾞ")
        self.assertEqual(_eval('=DBCS("ｶﾀｶﾅ ｶﾞﾊﾟｳﾞ")'), "カタカナ\u3000ガパヴ")
        self.assertEqual(_eval('=ASC(DBCS("Abc-123!"))'), "Abc-123!")

    def test_bahttext(self):
        self.assertEqual(_eval("=BAHTTEXT(0)"), "ศูนย์บาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(-0.001)"), "ศูนย์บาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(1)"), "หนึ่งบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(11)"), "สิบเอ็ดบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(20)"), "ยี่สิบบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(21)"), "ยี่สิบเอ็ดบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(101)"), "หนึ่งร้อยเอ็ดบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(1234)"), "หนึ่งพันสองร้อยสามสิบสี่บาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(1234.5)"), "หนึ่งพันสองร้อยสามสิบสี่บาทห้าสิบสตางค์")
        self.assertEqual(_eval("=BAHTTEXT(0.25)"), "ยี่สิบห้าสตางค์")
        self.assertEqual(_eval("=BAHTTEXT(0.01)"), "หนึ่งสตางค์")
        self.assertEqual(_eval("=BAHTTEXT(0.21)"), "ยี่สิบเอ็ดสตางค์")
        self.assertEqual(_eval("=BAHTTEXT(-10.5)"), "ลบสิบบาทห้าสิบสตางค์")
        self.assertEqual(_eval("=BAHTTEXT(1000000)"), "หนึ่งล้านบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(1000001)"), "หนึ่งล้านเอ็ดบาทถ้วน")
        self.assertEqual(_eval("=BAHTTEXT(21000000)"), "ยี่สิบเอ็ดล้านบาทถ้วน")
        self.assertEqual(
            _eval("=BAHTTEXT(999999999999.99)"),
            "เก้าแสนเก้าหมื่นเก้าพันเก้าร้อยเก้าสิบเก้าล้านเก้าแสนเก้าหมื่นเก้าพันเก้าร้อยเก้าสิบเก้าบาทเก้าสิบเก้าสตางค์",
        )
        _assert_err(self, "=BAHTTEXT(1E15)", "#NUM!")
        _assert_err(self, '=BAHTTEXT("abc")', "#VALUE!")

    def test_char_and_code_cp1252(self):
        self.assertEqual(_eval("=CHAR(65)"), "A")
        self.assertEqual(_eval("=CHAR(128)"), "€")
        self.assertEqual(_eval("=CHAR(65.9)"), "A")
        self.assertEqual(_eval('=CODE("ABC")'), 65)
        self.assertEqual(_eval('=CODE("€")'), 128)
        # Round-trip all 1..255 including undefined C1 bytes 129, 141, 143, 144, 157
        for n in (1, 9, 32, 65, 128, 129, 141, 143, 144, 157, 255):
            ch = _eval(f"=CHAR({n})")
            self.assertEqual(_eval("=CODE(B1)", {"B1": ch}), n)
        # Unmappable Unicode falls back to '?' (63)
        self.assertEqual(_eval('=CODE("😀")'), 63)
        _assert_err(self, "=CHAR(0)", "#VALUE!")
        _assert_err(self, "=CHAR(256)", "#VALUE!")
        _assert_err(self, "=CHAR(-1)", "#VALUE!")
        _assert_err(self, '=CODE("")', "#VALUE!")

    def test_unichar_and_unicode(self):
        self.assertEqual(_eval("=UNICHAR(65)"), "A")
        self.assertEqual(_eval("=UNICHAR(9650)"), "▲")
        self.assertEqual(_eval("=UNICHAR(128512)"), "😀")
        self.assertEqual(_eval('=UNICODE("▲")'), 9650)
        self.assertEqual(_eval('=UNICODE("😀abc")'), 128512)
        _assert_err(self, "=UNICHAR(0)", "#VALUE!")
        _assert_err(self, "=UNICHAR(1114112)", "#VALUE!")
        _assert_err(self, "=UNICHAR(55296)", "#N/A")  # 0xD800 surrogate
        _assert_err(self, "=UNICHAR(57343)", "#N/A")  # 0xDFFF surrogate
        _assert_err(self, '=UNICODE("")', "#VALUE!")

    def test_clean(self):
        raw = "\x00Hello\x07\x0a\x1f World\x7f!"
        self.assertEqual(_eval("=CLEAN(B1)", {"B1": raw}), "Hello World\x7f!")

    def test_concatenate(self):
        self.assertEqual(_eval('=CONCATENATE("a", 1, TRUE, "b")'), "a1TRUEb")
        self.assertEqual(_eval('=CONCATENATE("a",,"b")'), "ab")
        self.assertEqual(_eval("=CONCATENATE(B1, C1)", {"B1": "Hi", "C1": 42}), "Hi42")
        # Multi-cell range rejected in CONCATENATE (unlike CONCAT)
        _assert_err(self, "=CONCATENATE(B1:B2)", "#VALUE!", {"B1": "a", "B2": "b"})

    def test_numbervalue(self):
        assert_excel_close(self, _eval('=NUMBERVALUE("2.500,27",",",".")'), 2500.27)
        assert_excel_close(self, _eval('=NUMBERVALUE(" 3 000 ")'), 3000.0)
        assert_excel_close(self, _eval('=NUMBERVALUE("3.5%")'), 0.035)
        assert_excel_close(self, _eval('=NUMBERVALUE("9%%")'), 0.0009)
        assert_excel_close(self, _eval('=NUMBERVALUE("")'), 0.0)
        assert_excel_close(self, _eval('=NUMBERVALUE("   ")'), 0.0)
        assert_excel_close(self, _eval('=NUMBERVALUE("1,5",",")'), 1.5)
        # Only first char of separators used
        assert_excel_close(self, _eval('=NUMBERVALUE("1_234;5",";x","_y")'), 1234.5)
        # Group separator anywhere before decimal separator is stripped per Excel spec
        assert_excel_close(self, _eval('=NUMBERVALUE("1,2.3",".",",")'), 12.3)
        # Errors
        _assert_err(self, '=NUMBERVALUE("1.2,3",".",",")', "#VALUE!")  # group after decimal
        _assert_err(self, '=NUMBERVALUE("1.2.3")', "#VALUE!")  # multiple decimals
        _assert_err(self, '=NUMBERVALUE("1.2",".",".")', "#VALUE!")  # equal separators
        _assert_err(self, '=NUMBERVALUE("1.2","")', "#VALUE!")  # empty decimal sep
        _assert_err(self, '=NUMBERVALUE("%")', "#VALUE!")

    def test_proper(self):
        self.assertEqual(_eval('=PROPER("this is a TITLE")'), "This Is A Title")
        self.assertEqual(_eval('=PROPER("2-cent\'s worth")'), "2-Cent'S Worth")
        self.assertEqual(_eval('=PROPER("76BudGet")'), "76Budget")
        self.assertEqual(_eval('=PROPER("hello_world")'), "Hello_World")
        self.assertEqual(_eval('=PROPER("mcDonald")'), "Mcdonald")
        self.assertEqual(_eval('=PROPER("")'), "")

    def test_regextest(self):
        self.assertIs(_eval('=REGEXTEST("Order-2026","[0-9]{4}")'), True)
        self.assertIs(_eval('=REGEXTEST("Order-2026","order")'), False)
        self.assertIs(_eval('=REGEXTEST("Order-2026","order",1)'), True)
        self.assertIs(_eval('=REGEXTEST("Order-2026","order",0)'), False)
        _assert_err(self, '=REGEXTEST("abc","[unclosed")', "#VALUE!")
        _assert_err(self, '=REGEXTEST("abc","a",2)', "#VALUE!")
        # Safety guards: nested quantifiers & length cap
        _assert_err(self, '=REGEXTEST("aaaaaaaaaaaaaaaaaaaaaaaaa!","(a+)+$")', "#LIMIT!")
        _assert_err(self, '=REGEXTEST("abc","(a*)*")', "#LIMIT!")
        _assert_err(self, "=REGEXTEST(\"abc\",B1)", "#LIMIT!", {"B1": "a" * 1025})

    def test_regex_redos_hardening_regression(self):
        """Regression tests for Finding #2: ReDoS patterns fail fast (<0.05s) with #LIMIT!."""
        redos_formulas = [
            '=REGEXTEST(REPT("a", 38) & "!", "[a-z]*[a-z]*[a-z]*[a-z]*[a-z]*[a-z]*c")',
            '=REGEXEXTRACT(REPT("a", 29) & "!", "(a|aa)+b")',
            '=REGEXREPLACE(REPT("a", 29) & "!", "(a|aa)+b", "x")',
            '=REGEXTEST(REPT("a", 30) & "!", "[a-z]*[a-z]*[a-z]*c")',
            '=REGEXTEST(REPT("a", 30) & "!", "([a-z]*)([a-z]*)([a-z]*)c")',
            '=REGEXTEST(REPT("a", 30) & "!", "\\w+a\\w+a\\w+a\\w+b")',
            '=REGEXTEST(REPT("a", 30) & "!", "((a|aa))+b")',
            '=REGEXTEST(REPT("a", 30) & "!", "(a|A)+b", 1)',
        ]
        for formula in redos_formulas:
            with self.subTest(formula=formula):
                t0 = time.perf_counter()
                _assert_err(self, formula, "#LIMIT!")
                elapsed = time.perf_counter() - t0
                self.assertLess(elapsed, 0.05, f"ReDoS guard too slow ({elapsed:.4f}s) for {formula}")

        # Safe patterns remain allowed
        self.assertIs(_eval('=REGEXTEST("cat","(?:cat|dog)")'), True)
        self.assertIs(_eval('=REGEXTEST("ababa","([ab])+")'), True)
        self.assertIs(_eval('=REGEXTEST("ababa","(a|b)+")'), True)

    def test_regexextract(self):
        self.assertEqual(_eval('=REGEXEXTRACT("Order-2026-AB","[0-9]+")'), "2026")
        self.assertEqual(_eval('=REGEXEXTRACT("Order-2026-AB","ab",0,1)'), "AB")
        _assert_err(self, '=REGEXEXTRACT("Order-2026-AB","ab",0,0)', "#N/A")
        # Array return_mode 1 and 2 cleanly raise #VALUE! until Phase 6C
        _assert_err(self, '=REGEXEXTRACT("a1 b2","[0-9]+",1)', "#VALUE!")
        _assert_err(self, '=REGEXEXTRACT("a1 b2","([a-z])([0-9])",2)', "#VALUE!")
        _assert_err(self, '=REGEXEXTRACT("a1","[0-9]+",3)', "#VALUE!")
        _assert_err(self, '=REGEXEXTRACT("a1","[bad")', "#VALUE!")

    def test_regexreplace(self):
        self.assertEqual(_eval('=REGEXREPLACE("a1 b2 c3","[0-9]","X")'), "aX bX cX")
        self.assertEqual(_eval('=REGEXREPLACE("a1 b2 c3","[0-9]","X",2)'), "a1 bX c3")
        self.assertEqual(_eval('=REGEXREPLACE("a1 b2 c3","[0-9]","X",-1)'), "a1 b2 cX")
        self.assertEqual(_eval('=REGEXREPLACE("a1 b2 c3","[0-9]","X",-2)'), "a1 bX c3")
        self.assertEqual(_eval('=REGEXREPLACE("a1 b2 c3","[0-9]","X",5)'), "a1 b2 c3")
        self.assertEqual(_eval('=REGEXREPLACE("a1 b2 c3","[0-9]","X",-5)'), "a1 b2 c3")
        # Backreferences & literal $$
        self.assertEqual(_eval('=REGEXREPLACE("John Doe","(\\w+) (\\w+)","$2, $1")'), "Doe, John")
        self.assertEqual(_eval('=REGEXREPLACE("Price 10","[0-9]+","$$$0.00")'), "Price $10.00")
        self.assertEqual(_eval('=REGEXREPLACE("Hello world","hello","Hi",0,1)'), "Hi world")
        # Output bound enforcement
        _assert_err(self, '=REGEXREPLACE(REPT("a",500),"a",REPT("b",100))', "#LIMIT!")

    def test_rept(self):
        self.assertEqual(_eval('=REPT("ab",3)'), "ababab")
        self.assertEqual(_eval('=REPT("ab",0)'), "")
        self.assertEqual(_eval('=REPT("ab",2.9)'), "abab")
        self.assertEqual(_eval('=REPT("",100000)'), "")
        _assert_err(self, '=REPT("a",-1)', "#VALUE!")
        _assert_err(self, '=REPT("a",32768)', "#LIMIT!")
        _assert_err(self, '=REPT("€",22000)', "#LIMIT!")  # > 64 KiB UTF-8 (66,000 bytes)

    def test_t_function(self):
        self.assertEqual(_eval('=T("Hello")'), "Hello")
        self.assertEqual(_eval("=T(123)"), "")
        self.assertEqual(_eval("=T(TRUE)"), "")
        self.assertEqual(_eval("=T(B1)", {"B1": None}), "")
        self.assertEqual(_eval("=T(B1)", {"B1": Temporal("2026-01-15", "date")}), "")
        _assert_err(self, "=T(1/0)", "#DIV/0!")

    def test_textbefore_and_textafter(self):
        # Basic positive & negative instances
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue-Green","-")'), "Red")
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue-Green","-",2)'), "Red-Blue")
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue-Green","-",-1)'), "Red-Blue")
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue-Green","-",-2)'), "Red")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue-Green","-")'), "Blue-Green")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue-Green","-",2)'), "Green")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue-Green","-",-1)'), "Green")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue-Green","-",-2)'), "Blue-Green")
        # Case sensitivity (match_mode)
        _assert_err(self, '=TEXTBEFORE("RedXBlue","x")', "#N/A")
        self.assertEqual(_eval('=TEXTBEFORE("RedXBlue","x",1,1)'), "Red")
        self.assertEqual(_eval('=TEXTAFTER("RedXBlue","x",1,1)'), "Blue")
        # match_end=1
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue","-",2,0,1)'), "Red-Blue")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue","-",2,0,1)'), "")
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue","-",-2,0,1)'), "")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue","-",-2,0,1)'), "Red-Blue")
        _assert_err(self, '=TEXTBEFORE("Red-Blue","-",3,0,1)', "#N/A")
        # if_not_found (lazy evaluation!)
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue","-",1,0,0,1/0)'), "Red")
        self.assertEqual(_eval('=TEXTBEFORE("Red-Blue","z",1,0,0,"missing")'), "missing")
        self.assertEqual(_eval('=TEXTAFTER("Red-Blue","z",,,, "none")'), "none")
        # Empty delimiter semantics
        self.assertEqual(_eval('=TEXTBEFORE("abc","")'), "")
        self.assertEqual(_eval('=TEXTBEFORE("abc","",-1)'), "abc")
        self.assertEqual(_eval('=TEXTAFTER("abc","")'), "abc")
        self.assertEqual(_eval('=TEXTAFTER("abc","",-1)'), "")
        # Overlapping delimiter direction
        self.assertEqual(_eval('=TEXTBEFORE("aaa","aa",1)'), "")
        self.assertEqual(_eval('=TEXTBEFORE("aaa","aa",-1)'), "a")
        self.assertEqual(_eval('=TEXTAFTER("aaa","aa",1)'), "a")
        self.assertEqual(_eval('=TEXTAFTER("aaa","aa",-1)'), "")
        # Invalid arguments
        _assert_err(self, '=TEXTBEFORE("a-b","-",0)', "#VALUE!")
        _assert_err(self, '=TEXTBEFORE("a-b","-",1,2)', "#VALUE!")
        _assert_err(self, '=TEXTBEFORE("a-b","-",1,0,2)', "#VALUE!")

    def test_value(self):
        assert_excel_close(self, _eval('=VALUE("$1,250.50")'), 1250.5)
        assert_excel_close(self, _eval('=VALUE("($100.25)")'), -100.25)
        assert_excel_close(self, _eval('=VALUE("50%")'), 0.5)
        assert_excel_close(self, _eval('=VALUE("-1.5e2")'), -150.0)
        assert_excel_close(self, _eval('=VALUE("16:48:00")-VALUE("12:00:00")'), 0.2)
        assert_excel_close(self, _eval('=VALUE("2024-01-15")'), 45306.0)
        assert_excel_close(self, _eval('=VALUE("1/15/2024")'), 45306.0)
        assert_excel_close(self, _eval('=VALUE("15-Jan-2024")'), 45306.0)
        assert_excel_close(self, _eval('=VALUE("Jan 15, 2024")'), 45306.0)
        assert_excel_close(self, _eval('=VALUE("12:00 PM")'), 0.5)
        assert_excel_close(self, _eval('=VALUE("12:00 AM")'), 0.0)
        assert_excel_close(self, _eval('=VALUE("-$1,250.50")'), -1250.5)
        assert_excel_close(self, _eval('=VALUE("$-1,250.50")'), -1250.5)
        assert_excel_close(self, _eval("=VALUE(B1)", {"B1": None}), 0.0)
        assert_excel_close(self, _eval("=VALUE(42)"), 42.0)
        assert_excel_close(self, _eval("=VALUE(B1)", {"B1": Temporal("2024-01-15", "date")}), 45306.0)
        _assert_err(self, "=VALUE(TRUE)", "#VALUE!")
        _assert_err(self, '=VALUE("not a number")', "#VALUE!")
        _assert_err(self, '=VALUE("")', "#VALUE!")

    def test_valuetotext_and_arraytotext(self):
        self.assertEqual(_eval('=VALUETOTEXT("Hello")'), "Hello")
        self.assertEqual(_eval('=VALUETOTEXT("Hello",0)'), "Hello")
        self.assertEqual(_eval('=VALUETOTEXT("Hello",1)'), '"Hello"')
        self.assertEqual(_eval('=VALUETOTEXT("A""B",1)'), '"A""B"')
        self.assertEqual(_eval("=VALUETOTEXT(TRUE,1)"), "TRUE")
        self.assertEqual(_eval("=VALUETOTEXT(123.5,1)"), "123.5")
        self.assertEqual(_eval("=VALUETOTEXT(1/0,0)"), "#DIV/0!")
        self.assertEqual(_eval("=VALUETOTEXT(#N/A,1)"), "#N/A")
        _assert_err(self, '=VALUETOTEXT("a",2)', "#VALUE!")

        cells = {
            "B1": 1,
            "C1": "hi",
            "B2": True,
            "C2": "=1/0",
        }
        self.assertEqual(_eval("=ARRAYTOTEXT(B1:C2)", cells), "1, hi, TRUE, #DIV/0!")
        self.assertEqual(_eval("=ARRAYTOTEXT(B1:C2,0)", cells), "1, hi, TRUE, #DIV/0!")
        self.assertEqual(_eval("=ARRAYTOTEXT(B1:C2,1)", cells), '{1,"hi";TRUE,#DIV/0!}')
        self.assertEqual(_eval('=ARRAYTOTEXT("solo",0)'), "solo")
        self.assertEqual(_eval('=ARRAYTOTEXT("solo",1)'), '{"solo"}')
        # #CYCLE! must never be caught by VALUETOTEXT or ARRAYTOTEXT
        _assert_err(self, "=VALUETOTEXT(B1)", "#CYCLE!", {"B1": "=B1"})
        _assert_err(self, "=ARRAYTOTEXT(B1:B1)", "#CYCLE!", {"B1": "=B1"})
        # Bounded incremental check on huge whole-column range
        _assert_err(self, "=ARRAYTOTEXT(B:B)", "#LIMIT!")

        # ArrayValue literals and spill references (B10#)
        load_module("fn_dynamic_arrays")
        self.assertEqual(_eval("=ARRAYTOTEXT({1,2;3,4}, 1)"), "{1,2;3,4}")
        self.assertEqual(_eval("=ARRAYTOTEXT({1,2;3,4}, 0)"), "1, 2, 3, 4")
        self.assertEqual(_eval('=ARRAYTOTEXT({1,"a";TRUE,#DIV/0!}, 1)'), '{1,"a";TRUE,#DIV/0!}')
        self.assertEqual(_eval('=ARRAYTOTEXT({1,"a";TRUE,#DIV/0!})'), "1, a, TRUE, #DIV/0!")
        self.assertEqual(
            _eval("=ARRAYTOTEXT(B10#)", {"B10": "=SEQUENCE(1,3,100,10)"}),
            "100, 110, 120",
        )
        self.assertEqual(
            _eval("=ARRAYTOTEXT(B10#, 1)", {"B10": "=SEQUENCE(1,3,100,10)"}),
            "{100,110,120}",
        )
        self.assertEqual(
            _eval("=ARRAYTOTEXT(B10#, 1)", {"B10": "=SEQUENCE(2,2,1,1)"}),
            "{1,2;3,4}",
        )

        # End-to-end Workbook integration with spill reference B10#
        with tempfile.TemporaryDirectory() as temp:
            with closing(Workbook(Path(temp) / "arraytotext_spill.dhwb", create=True)) as book:
                book.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": book.state(),
                    "cells": [
                        {"row": 10, "col": 2, "source": "=SEQUENCE(1,3,100,10)"},
                        {"row": 1, "col": 1, "source": "=ARRAYTOTEXT(B10#)"},
                        {"row": 2, "col": 1, "source": "=ARRAYTOTEXT(B10#, 1)"},
                    ],
                })
                cells_out = {(c["row"], c["col"]): c for c in book.read("Sheet1", {"r2": 10, "c2": 5})["cells"]}
                self.assertEqual(cells_out[(1, 1)]["value"], "100, 110, 120")
                self.assertEqual(cells_out[(2, 1)]["value"], "{100,110,120}")


if __name__ == "__main__":
    unittest.main()
