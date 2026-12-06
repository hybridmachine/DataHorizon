# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Phase 2C Web & Add-in functions (fn_web_addin.py) and XPath 1.0 evaluator (xpath1.py)."""

from contextlib import closing
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import Workbook
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.formulas.xpath1 import XPathError, evaluate_xpath
from formulas.helpers import (
    assert_excel_close,
    assert_formula_error,
    eval_formula,
    verify_module_catalog,
)


def _eval(source, cells=None, **kwargs):
    return eval_formula(source, cells, extra_modules=("fn_web_addin",), **kwargs)


def _assert_err(case, source, code, cells=None, **kwargs):
    assert_formula_error(case, source, code, cells, extra_modules=("fn_web_addin",), **kwargs)


_SAMPLE_XML = """
<catalog id="cat1">
  <book id="b1" lang="en">
    <title>Alpha Guide</title>
    <price>10.50</price>
    <div class="note">first</div>
  </book>
  <book id="b2" lang="fr">
    <title>Beta Manual</title>
    <price>20</price>
    <div class="note">second</div>
  </book>
  <book id="b3" lang="en">
    <title>Gamma  Ref</title>
    <price>30.25</price>
  </book>
</catalog>
"""


class XPath1UnitTests(unittest.TestCase):
    def test_axes_and_predicates(self):
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "/catalog/book/title"), ["Alpha Guide", "Beta Manual", "Gamma  Ref"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[2]/title"), ["Beta Manual"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[last()]/@id"), ["b3"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[@lang='en']/@id"), ["b1", "b3"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[price > 15]/title"), ["Beta Manual", "Gamma  Ref"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[price >= 20 and @lang='fr']/title"), ["Beta Manual"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[@id='b1' or @id='b3']/title"), ["Alpha Guide", "Gamma  Ref"])
        # Parent, ancestor, sibling, descendant, self, attribute axes
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//title[.='Beta Manual']/../@id"), ["b2"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//title[.='Beta Manual']/parent::book/@lang"), ["fr"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//title[.='Beta Manual']/following-sibling::price"), ["20"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//price[.='20']/preceding-sibling::title"), ["Beta Manual"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[@id='b3']/preceding-sibling::book[1]/@id"), ["b2"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//price[.='20']/ancestor::catalog/@id"), ["cat1"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "/catalog/descendant::price"), ["10.50", "20", "30.25"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[@id='b1']/attribute::lang"), ["en"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[@id='b1']/self::book/@id"), ["b1"])
        # Context-sensitive 'div' element name vs 'div' arithmetic operator
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book/div"), ["first", "second"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "count(//book) div 2"), 1.5)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "10 mod 3"), 1.0)
        # Union
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//book[1]/title | //book[2]/price"), ["Alpha Guide", "20"])
        # text() and wildcard *
        self.assertEqual(evaluate_xpath("<r>a<b>mid</b>c</r>", "/r/text()"), ["a", "c"])
        self.assertEqual(evaluate_xpath("<r><x>1</x><y>2</y></r>", "/r/*"), ["1", "2"])

    def test_xpath_core_functions(self):
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "count(//book)"), 3.0)
        self.assertAlmostEqual(evaluate_xpath(_SAMPLE_XML, "sum(//price)"), 60.75)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "name(/catalog/book[1])"), "book")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "local-name(/catalog/book[1])"), "book")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "string(//book[1]/title)"), "Alpha Guide")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "number(//book[2]/price)"), 20.0)
        self.assertIs(evaluate_xpath(_SAMPLE_XML, "boolean(//book)"), True)
        self.assertIs(evaluate_xpath(_SAMPLE_XML, "not(//missing)"), True)
        self.assertIs(evaluate_xpath(_SAMPLE_XML, "true() and not(false())"), True)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//title[contains(., 'Manual')]"), ["Beta Manual"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "//title[starts-with(., 'Alpha')]"), ["Alpha Guide"])
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "string-length(//book[1]/title)"), 11.0)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "substring('abcdef', 2, 3)"), "bcd")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "substring-before('a:b:c', ':')"), "a")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "substring-after('a:b:c', ':')"), "b:c")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "normalize-space(//book[3]/title)"), "Gamma Ref")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "concat(//book[1]/@id, '-', //book[2]/@id)"), "b1-b2")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "translate('bar', 'abc', 'ABC')"), "BAr")
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "floor(3.7)"), 3.0)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "ceiling(3.2)"), 4.0)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "round(3.5)"), 4.0)
        self.assertEqual(evaluate_xpath(_SAMPLE_XML, "round(-1.5)"), -1.0)

    def test_xxe_size_and_budget_safety(self):
        xxe = '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><root>&xxe;</root>'
        with self.assertRaises(XPathError):
            evaluate_xpath(xxe, "/root")
        billion = '<!DOCTYPE lolz [<!ENTITY lol "lol">]><root>&lol;</root>'
        with self.assertRaises(XPathError):
            evaluate_xpath(billion, "/root")
        entity_only = '<!ENTITY x "1"><root/>'
        with self.assertRaises(XPathError):
            evaluate_xpath(entity_only, "/root")
        oversized = "<r>" + ("a" * 66000) + "</r>"
        with self.assertRaises(XPathError):
            evaluate_xpath(oversized, "/r")

        # Verify check() callback is invoked and budget errors propagate
        calls = 0

        def budget_check():
            nonlocal calls
            calls += 1
            if calls >= 5:
                raise FormulaError("#LIMIT!", "Budget exceeded")

        with self.assertRaises(FormulaError) as ctx:
            evaluate_xpath(_SAMPLE_XML, "//book/title", check=budget_check)
        self.assertEqual(ctx.exception.code, "#LIMIT!")


class WebAddinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_module("fn_web_addin")

    def test_module_registers_all_3_functions_and_catalog(self):
        expected = {"ENCODEURL", "FILTERXML", "EUROCONVERT"}
        self.assertLessEqual(expected, set(REGISTRY))
        self.assertEqual(REGISTRY["ENCODEURL"].xlfn, "_xlfn.")
        self.assertEqual(REGISTRY["FILTERXML"].xlfn, "_xlfn.")
        verify_module_catalog(self, "fn_web_addin")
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

    def test_encodeurl(self):
        self.assertEqual(
            _eval('=ENCODEURL("http://contoso.sharepoint.com/Finance/Profit and Loss Statement.xlsx")'),
            "http%3A%2F%2Fcontoso.sharepoint.com%2FFinance%2FProfit%20and%20Loss%20Statement.xlsx",
        )
        # Excel keeps A-Za-z0-9-_. unencoded and encodes '~' as %7E and space as %20
        self.assertEqual(_eval('=ENCODEURL("Az09-_.~ ")'), "Az09-_.%7E%20")
        self.assertEqual(_eval('=ENCODEURL("café")'), "caf%C3%A9")
        self.assertEqual(_eval('=ENCODEURL("")'), "")
        # Expanding percent-encoding past 32,767 characters returns #LIMIT!
        _assert_err(self, "=ENCODEURL(B1)", "#LIMIT!", {"B1": " " * 11000})

    def test_filterxml(self):
        cells = {"B1": _SAMPLE_XML}
        self.assertEqual(_eval('=FILTERXML(B1,"//book[1]/title")', cells), "Alpha Guide")
        assert_excel_close(self, _eval('=FILTERXML(B1,"//book[1]/price")', cells), 10.5)
        assert_excel_close(self, _eval('=FILTERXML(B1,"count(//book)")', cells), 3.0)
        assert_excel_close(self, _eval('=FILTERXML(B1,"sum(//price)")', cells), 60.75)
        self.assertIs(_eval('=FILTERXML(B1,"boolean(//book[@lang=\'fr\'])")', cells), True)
        self.assertEqual(_eval('=FILTERXML("<r><a/></r>","//a")'), "")
        # Error cases
        _assert_err(self, '=FILTERXML(B1,"//nonexistent")', "#VALUE!", cells)
        _assert_err(self, '=FILTERXML("<broken>","//broken")', "#VALUE!")
        _assert_err(self, '=FILTERXML(B1,"///invalid[[")', "#VALUE!", cells)
        _assert_err(self, '=FILTERXML(B1,"1 div 0")', "#VALUE!", cells)
        _assert_err(self, '=FILTERXML(B1,"number(\'abc\')")', "#VALUE!", cells)
        _assert_err(
            self,
            '=FILTERXML("<!DOCTYPE x [<!ENTITY a \'1\'>]><r>&a;</r>","/r")',
            "#VALUE!",
        )
        # Namespaced XML: local-name() and prefix:local matching
        ns_xml = '<root xmlns:ns="urn:test"><ns:item>99</ns:item></root>'
        assert_excel_close(self, _eval('=FILTERXML(B1,"//*[local-name()=\'item\']")', {"B1": ns_xml}), 99.0)
        assert_excel_close(self, _eval('=FILTERXML(B1,"//ns:item")', {"B1": ns_xml}), 99.0)

    def test_euroconvert_all_20_currencies_and_rules(self):
        # Official Excel / EU Reg 1103/97 examples
        assert_excel_close(self, _eval('=EUROCONVERT(1.20,"DEM","EUR")'), 0.61)
        assert_excel_close(self, _eval('=EUROCONVERT(1,"FRF","DEM",TRUE,3)'), 0.29728616)
        assert_excel_close(self, _eval('=EUROCONVERT(1,"FRF","DEM",FALSE,3)'), 0.3)
        assert_excel_close(self, _eval('=EUROCONVERT(1,"EUR","DEM",FALSE)'), 1.96)
        assert_excel_close(self, _eval('=EUROCONVERT(1,"EUR","DEM",TRUE)'), 1.95583)
        assert_excel_close(self, _eval('=EUROCONVERT(1,"EUR","ITL",FALSE)'), 1936.0)
        assert_excel_close(self, _eval('=EUROCONVERT(1,"EUR","ITL",TRUE)'), 1936.27)
        # Same source and target returns unmodified number
        assert_excel_close(self, _eval('=EUROCONVERT(1.23456,"DEM","DEM",FALSE)'), 1.23456)
        # Case-insensitivity
        assert_excel_close(self, _eval('=EUROCONVERT(1,"eur","hrk",TRUE)'), 7.5345)

        # Verify all 20 EU Council member rates
        rates = {
            "ATS": 13.7603,
            "BEF": 40.3399,
            "CYP": 0.585274,
            "DEM": 1.95583,
            "EEK": 15.6466,
            "ESP": 166.386,
            "FIM": 5.94573,
            "FRF": 6.55957,
            "GRD": 340.750,
            "HRK": 7.53450,
            "IEP": 0.787564,
            "ITL": 1936.27,
            "LTL": 3.45280,
            "LUF": 40.3399,
            "LVL": 0.702804,
            "MTL": 0.429300,
            "NLG": 2.20371,
            "PTE": 200.482,
            "SIT": 239.640,
            "SKK": 30.1260,
        }
        self.assertEqual(len(rates), 20)
        for code, rate in rates.items():
            assert_excel_close(self, _eval(f'=EUROCONVERT(1,"EUR","{code}",TRUE)'), rate, msg=code)
            assert_excel_close(self, _eval(f'=EUROCONVERT({rate},"{code}","EUR",TRUE)'), 1.0, msg=code)

        # Triangulation precision with >= 3 decimal places on EUR intermediate
        assert_excel_close(self, _eval('=EUROCONVERT(100,"FRF","DEM",TRUE,3)'), 15.245 * 1.95583)

        # Error cases
        _assert_err(self, '=EUROCONVERT(1,"USD","EUR")', "#VALUE!")
        _assert_err(self, '=EUROCONVERT(1,"EUR","GBP")', "#VALUE!")
        _assert_err(self, '=EUROCONVERT(1,"FRF","DEM",TRUE,2)', "#VALUE!")
        _assert_err(self, '=EUROCONVERT(1,"FRF","DEM",TRUE,0)', "#VALUE!")


if __name__ == "__main__":
    unittest.main()
