# SPDX-License-Identifier: GPL-3.0-only
"""XLSX lexical parameters in cells and defined expressions, through both writers."""
import base64
from contextlib import closing
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from datahorizon.interchange import FUTURE_PREFIX, map_formula_functions, xlsx_formula_to_native, xlsx_preview
from datahorizon.xlsx_tables import _rewrite_names_in_formula
from test_export_unevaluable import ServiceCase, TESTS


SOURCE = TESTS / "fixtures/lexical.xlsx"
FORMULAS = [
    "=LET(x,A1,y,x+1,X*y)",
    "=LAMBDA(x,x+1)(A1)",
    "=Triple(A1)",
    "=LET(x,A1,f,LAMBDA(y,x+y),f(2))",
    "=LET(x,A1,LAMBDA(x,x*2)(x+1)+x)",
    "=LET(Filter,LAMBDA(n,n-1),Filter(A1))",
    "=LET(TaxRate,TaxRate+1,TaxRate*A1)",
    "=LET(Data,A1,Data+'Data'!A1)",
    '=LET(x,A1,"_xlpm.x="&x)',
    "=XLOOKUP(A1,A1:A1,A1:A1)",
    "=SWITCH(A1,3,10,0)",
    "=REDUCE(1,A1:A1,Plus)",
]
BEFORE = [12, 4, 9, 5, 11, 2, 18, 6, "_xlpm.x=3", 3, 10, 4]
AFTER = [30, 6, 15, 7, 17, 4, 30, 10, "_xlpm.x=5", 5, 0, 6]


def expressions(path):
    with ZipFile(path) as package:
        book = ET.fromstring(package.read("xl/workbook.xml"))
        sheet = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
        names = {n.get("name"): n.text for n in book.findall(".//{*}definedName")}
        formulas = {c.get("r"): (f.text, f.get("t"), f.get("ref"), c.get("cm") is not None)
                    for c in sheet.iterfind(".//{*}c") if (f := c.find("{*}f")) is not None}
        return names, formulas


class ParameterSpellingTests(unittest.TestCase):
    def test_lexical_and_workbook_scopes(self):
        for source, expected in (
            ("=LET(x,x,fn,LAMBDA(z,x+z),fn(x))+x",
             "=_xlfn.LET(_xlpm.x,x,_xlpm.fn,_xlfn.LAMBDA(_xlpm.z,_xlpm.x+_xlpm.z),_xlpm.fn(_xlpm.x))+x"),
            ("=LAMBDA(Filter,Filter(2))(FILTER(A1:A2,B1:B2))",
             "=_xlfn.LAMBDA(_xlpm.Filter,_xlpm.Filter(2))(_xlfn._xlws.FILTER(A1:A2,B1:B2))"),
            ("=LET(LET,LAMBDA(a,b,d,a+b+d),LET(x,2,x))",
             "=_xlfn.LET(_xlpm.LET,_xlfn.LAMBDA(_xlpm.a,_xlpm.b,_xlpm.d,_xlpm.a+_xlpm.b+_xlpm.d),_xlpm.LET(x,2,x))"),
            ("=LET( x , A1 , SUM(x#)+@X )",
             "=_xlfn.LET( _xlpm.x , A1 , SUM(_xlfn.ANCHORARRAY(_xlpm.x))+_xlfn.SINGLE(_xlpm.X) )"),
            ("=LAMBDA(x,Sales[_xlpm.x]+x+'_xlpm.x'!A1)(2)",
             "=_xlfn.LAMBDA(_xlpm.x,Sales[_xlpm.x]+_xlpm.x+'_xlpm.x'!A1)(2)"),
        ):
            with self.subTest(source=source):
                self.assertEqual(map_formula_functions(source, FUTURE_PREFIX), expected)
                self.assertEqual(xlsx_formula_to_native(expected), source)
                self.assertEqual(map_formula_functions(expected, FUTURE_PREFIX), expected)
        self.assertEqual(xlsx_formula_to_native("=LET(_XLPM.X,2,_xLpM.x)"), "=LET(X,2,x)")

    def test_do_not_capture_or_reclassify_unrelated_identifiers(self):
        for source in ("=LET(_xlpm.x,x,_xlpm.x+x)", "=LET(x,2,x+_xlpm.x)",
                       "=LET(_xlpm.x,1,LET(x,2,x+_xlpm.x))",
                       "=LET(_xlpm.Filter,2,_xlpm.Filter+FILTER(A1:A2,B1:B2))",
                       "=LAMBDA(_xlpm.A1,_xlpm.A1)(3)", "=LAMBDA(_xlpm.TRUE,_xlpm.TRUE)(4)",
                       "=LAMBDA(_xlpm._xlpm.x,_xlpm._xlpm.x)(2)", "=_xlpm.x+_xlpm.fn(3)"):
            with self.subTest(source=source):
                self.assertEqual(xlsx_formula_to_native(map_formula_functions(source, FUTURE_PREFIX)), source)
        self.assertEqual(xlsx_formula_to_native("=_xlfn.LET(_xlpm.x,1,_xlpm.x)+_xlpm.x"), "=LET(x,1,x)+_xlpm.x")

    def test_import_renames_only_free_names_and_calls(self):
        source = "=LET(x,x+1,Triple,LAMBDA(x,x*2),Triple(x))+Triple(x)"
        self.assertEqual(_rewrite_names_in_formula(source, {"x": "x_2", "triple": "Triple_2"}),
                         "=LET(x,x_2+1,Triple,LAMBDA(x,x*2),Triple(x))+Triple_2(x_2)")
        self.assertEqual(_rewrite_names_in_formula("=LAMBDA(x,x)(1)", {}, forbidden={"x"}), "=LAMBDA(x,x)(1)")

    def test_bounded_preview_decodes_cells_and_named_lambda(self):
        for mode in ("formulas", "mixed"):
            preview = xlsx_preview(dict(file_base64=base64.b64encode(SOURCE.read_bytes()).decode(),
                                        mode=mode, scope="workbook"))
            self.assertEqual(preview["report_entries"], [])
            self.assertEqual([c["source"] for c in preview["workbook_sheets"][0]["cells"] if c["col"] == 2],
                             FORMULAS)
            self.assertEqual({n["name"]: n["formula"] for n in preview["workbook_names"]},
                             {"Triple": "=LAMBDA(n,n*3)", "TaxRate": "=5", "Plus": "=LAMBDA(lhs,rhs,lhs+rhs)"})


class LexicalTransferTests(ServiceCase):
    def check_cells(self, book, values, *, literals=False):
        status = book.wait_for_calculation(timeout=5, expected_state=book.state)
        self.assertTrue(status["completed"], status)
        cells = book.read("Data", 1, 2, len(values), 2)["cells"]
        self.assertEqual([c["value"] for c in cells], values)
        self.assertTrue(all(c["calculation"] == "current" for c in cells))
        if literals:
            self.assertFalse(any(c["kind"] == "formula" for c in cells))
        else:
            self.assertEqual([c["source"] for c in cells], FORMULAS)

    def test_recalculate_and_transfer(self):
        for mode in ("formulas", "mixed", "values"):
            with self.subTest(mode=mode), closing(self.client.open(self.temp / (mode + ".dhwb"), create=True)) as book:
                summary = self.client.prepare_spreadsheet_file(SOURCE, mode=mode, local=True)
                self.assertEqual(summary["report_entries"], [])
                book.import_staged(summary)
                self.check_cells(book, BEFORE, literals=mode == "values")
                book.apply("edit", sheet="Data", cells=[dict(row=1, col=1, source="5")])
                if mode == "values":
                    self.check_cells(book, BEFORE, literals=True)
                    continue
                self.check_cells(book, AFTER)
                book.apply("undo")
                self.check_cells(book, BEFORE)
                book.apply("redo")
                self.check_cells(book, AFTER)
                if mode == "formulas":
                    self.check_exports(book)

    def export(self, book, streamed):
        path = self.temp / f"roundtrip-{streamed}.xlsx"
        if streamed:
            book.export_spreadsheet_file(path)
        else:
            result = book.export_spreadsheet("xlsx", scope="workbook", mode="formulas")
            path.write_bytes(base64.b64decode(result["file_base64"]))
        return path

    def check_exports(self, book):
        for streamed in (False, True):
            with self.subTest(streamed=streamed):
                path = self.export(book, streamed)
                self.assertEqual(expressions(path), expressions(SOURCE))
                with closing(self.imported(path, path.stem)) as restored:
                    self.check_cells(restored, AFTER)
                    restored.apply("edit", sheet="Data", cells=[dict(row=1, col=1, source="3")])
                    self.check_cells(restored, BEFORE)

    def test_independent_reader(self):
        try:
            import openpyxl
            from openpyxl.worksheet.formula import ArrayFormula
        except ImportError:
            self.skipTest("Optional openpyxl 3.1 reader unavailable")

        def read(path):
            with closing(openpyxl.load_workbook(path)) as data:
                names = {key: name.attr_text for key, name in data.defined_names.items()}
                formulas = [(value.text, value.ref) if isinstance(value, ArrayFormula) else (value, None)
                            for (value,) in data.active.iter_rows(min_col=2, max_col=2, values_only=True)]
                return names, formulas

        expected = read(SOURCE)
        self.assertEqual(len(expected[0]), 3)
        self.assertEqual(sum(ref is not None for _, ref in expected[1]), 7)
        with closing(self.imported(SOURCE, "independent")) as book:
            self.check_cells(book, BEFORE)
            for streamed in (False, True):
                self.assertEqual(read(self.export(book, streamed)), expected)
