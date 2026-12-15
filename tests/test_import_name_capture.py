# SPDX-License-Identifier: GPL-3.0-only
"""Adding sheets must preserve free workbook names inside lexical and sheet scopes."""
import base64
from contextlib import closing
import uuid

from datahorizon.client import APIError
from datahorizon.interchange import xlsx_preview
from datahorizon.sheet_tables import MAX_COLUMN_FORMULA_BYTES
from datahorizon.names import rewrite_formula_names
from test_export_unevaluable import ServiceCase, TESTS
from xlsx_builder import workbook_bytes


def colliding_names():
    definitions = """<definedNames>
      <definedName name="UnitPrice">2</definedName>
      <definedName name="UnitPrice_2" localSheetId="1">99</definedName>
      <definedName name="Doubler">_xlfn.LAMBDA(_xlpm.n,_xlpm.n*2)</definedName>
      <definedName name="Combined">_xlfn.LET(_xlpm.UnitPrice_3,7,UnitPrice+_xlpm.UnitPrice_3)</definedName>
    </definedNames>"""
    formulas = [
        "_xlfn.LET(_xlpm.UnitPrice_3,10,UnitPrice+_xlpm.UnitPrice_3)",
        "_xlfn.LAMBDA(_xlpm.unitprice_3,UnitPrice*_xlpm.UNITPRICE_3)(3)",
        "_xlfn.LET(_xlpm.Doubler_2,_xlfn.LAMBDA(_xlpm.x,_xlpm.x+3),Doubler(4)+_xlpm.Doubler_2(2))",
        "Combined",
        "_xlfn.LET(_xlpm.UnitPrice_3,99,_xlfn.LET(_xlpm.UnitPrice_3,10,UnitPrice+_xlpm.UnitPrice_3)+_xlpm.UnitPrice_3)",
        "_xlfn.LET(_xlpm.UnitPrice_3,UnitPrice,_xlpm.UnitPrice_3+1)",
    ]
    incoming = "".join(f'<row r="{r}"><c r="A{r}"><f>{f}</f></c></row>' for r, f in enumerate(formulas, 1))
    scoped = '<row r="1"><c r="A1"><f>UnitPrice</f></c><c r="B1"><f>UnitPrice_2</f></c></row>'
    rules = """<conditionalFormatting sqref="C1">
      <cfRule type="expression" priority="1"><formula>_xlfn.LET(_xlpm.UnitPrice_3,10,C1&gt;UnitPrice+_xlpm.UnitPrice_3)</formula>
        <dxf><font><b/></font></dxf></cfRule>
      </conditionalFormatting>
      <dataValidations count="1"><dataValidation type="custom" sqref="C1" showErrorMessage="1">
        <formula1>_xlfn.LET(_xlpm.UnitPrice_3,10,C1&lt;UnitPrice+_xlpm.UnitPrice_3)</formula1>
      </dataValidation></dataValidations>"""
    return workbook_bytes({"Incoming": incoming, "Scoped": scoped}, workbook_after_sheets=definitions,
                          sheet_after={"Incoming": rules})


class NameCaptureTests(ServiceCase):
    def check_results(self, book):
        self.assertTrue(book.wait_for_calculation(timeout=5, expected_state=book.state)["completed"])
        cells = book.read("Incoming", 1, 1, 6, 1)["cells"]
        self.assertEqual([c["value"] for c in cells], [12, 6, 13, 9, 111, 3])
        self.assertEqual(cells[0]["source"], "=LET(UnitPrice_3_2,10,UnitPrice_3+UnitPrice_3_2)")
        self.assertEqual(cells[2]["source"], "=LET(Doubler_2_2,LAMBDA(x,x+3),Doubler_2(4)+Doubler_2_2(2))")
        self.assertEqual(cells[-1]["source"], "=LET(UnitPrice_3,UnitPrice_3,UnitPrice_3+1)")
        self.assertEqual([c["value"] for c in book.read("Scoped", 1, 1, 1, 2)["cells"]], [2, 99])
        self.assertEqual(book.read("Sheet1", 1, 1, 1, 1)["cells"][0]["value"], 101)
        self.assertEqual(book.conditional_formats("Incoming")["rules"][0]["formula1"],
                         "=LET(UnitPrice_3_2,10,C1>UnitPrice_3+UnitPrice_3_2)")
        self.assertEqual(book.validations("Incoming")["rules"][0]["formula1"],
                         "=LET(UnitPrice_3_2,10,C1<UnitPrice_3+UnitPrice_3_2)")
        with self.assertRaises(APIError) as blocked:
            book.apply("edit", sheet="Incoming", cells=[dict(row=1, col=3, source="12")])
        self.assertEqual(blocked.exception.body["code"], "VALIDATION_FAILED")
        book.apply("edit", sheet="Incoming", cells=[dict(row=1, col=3, source="11")])

    def test_bounded_and_staged_sheet_additions_preserve_bindings(self):
        source = self.temp / "source.xlsx"
        source.write_bytes(colliding_names())
        for staged in (False, True):
            with self.subTest(staged=staged), closing(self.client.open(self.temp / f"{staged}.dhwb", create=True)) as book:
                book.apply("name_save", name="UnitPrice", kind="expression", formula="=100")
                book.apply("name_save", name="Doubler", kind="expression", formula="=LAMBDA(n,n+1)")
                book.set(1, 1, "=Doubler(UnitPrice)")
                if staged:
                    summary = self.client.prepare_spreadsheet_file(source, local=True, mode="formulas")
                    receipt = book.import_staged(summary, target="add_sheets")
                else:
                    summary = xlsx_preview(dict(file_base64=base64.b64encode(source.read_bytes()).decode(),
                                                mode="formulas", scope="workbook"))
                    receipt = book.apply("workbook_import", target="add_sheets", sheets=summary["workbook_sheets"],
                                         defined_names=summary["workbook_names"])
                self.assertEqual(summary["report_entries"], [])
                self.assertEqual({r["from"]: r["to"] for r in receipt["renamed_names"]},
                                 {"UnitPrice": "UnitPrice_3", "Doubler": "Doubler_2"})
                self.check_results(book)
                out = self.temp / f"result-{staged}.xlsx"
                book.export_spreadsheet_file(out)
                with closing(self.imported(out, f"roundtrip-{staged}")) as restored:
                    self.check_results(restored)

    def test_fresh_alias_avoids_free_and_simultaneously_renamed_identifiers(self):
        source = '=LET(x_2,3,x_2+x+X_2_2+y)&"x_2"'
        self.assertEqual(rewrite_formula_names(source, {"x": "x_2", "y": "X_2_3"}),
                         '=LET(x_2_4,3,x_2_4+x_2+X_2_2+X_2_3)&"x_2"')

    def test_structural_edits_preserve_the_sheet_namesake_and_reference(self):
        def check(book, address, expected):
            self.assertTrue(book.wait_for_calculation(timeout=5, expected_state=book.state)["completed"])
            cells = book.read("Team's Data", 7, 3, 10, 3)["cells"]
            self.assertEqual(cells[0]["source"], f"=LET(Filter,LAMBDA(n,n-1),Filter({address}))")
            self.assertEqual(cells[2]["source"], f"=LET(Data,{address},Data+'Team''s Data'!{address})")
            self.assertEqual(cells[3]["source"], f'=LET(x,{address},"_xlpm.x="&x)')
            self.assertEqual([c["value"] for c in cells], [expected-1, expected*6, expected*2, f"_xlpm.x={expected}"])

        with closing(self.imported(TESTS / "fixtures/lexical.xlsx", "transforms")) as book:
            sheet = "Team's Data"
            book.apply("sheet_rename", sheet="Data", name=sheet)
            book.apply("rows_insert", sheet=sheet, start=1, count=1)
            book.apply("columns_insert", sheet=sheet, start=1, count=1)
            check(book, "B2", 3)
            book.apply("move", sheet=sheet, r1=2, c1=2, r2=2, c2=2, row=4, col=1, cut_state=book.state)
            check(book, "A4", 3)
            book.apply("undo")
            check(book, "B2", 3)
            book.apply("redo")
            book.apply("edit", sheet=sheet, cells=[dict(row=4, col=1, source="5")])
            check(book, "A4", 5)
            out = self.temp / "shifted.xlsx"
            book.export_spreadsheet_file(out)
            with closing(self.imported(out, "shifted")) as restored:
                check(restored, "A4", 5)

    def test_table_formula_overflow_rolls_back_entire_import(self):
        with closing(self.client.open(self.temp / "limit.dhwb", create=True)) as book:
            book.apply("name_save", name="UnitPrice", kind="expression", formula="=100")
            state = book.state
            for key in ("calculated_formula", "totals_formula"):
                with self.subTest(key=key):
                    expression = "=UnitPrice".ljust(MAX_COLUMN_FORMULA_BYTES)
                    table = dict(id=str(uuid.uuid4()), name="Items", r1=1, c1=1, r2=3, c2=1,
                                 header_row=True, totals_row=True, columns=[{"name": "Qty", key: expression}],
                                 auto_filter=True, filters=[], style=None)
                    sheet = dict(name="Incoming", cells=[dict(row=1, col=1, source="Qty", kind="text")],
                                 geometry={"sheet_tables": [table]})
                    with self.assertRaises(APIError) as failure:
                        book.apply("workbook_import", target="add_sheets", sheets=[sheet],
                                   defined_names=[dict(name="UnitPrice", kind="expression", formula="=2")])
                    self.assertEqual(failure.exception.body["code"], "LIMIT")
                    self.assertEqual(failure.exception.body["outcome"], "rolled_back")
                    info = book.refresh()
                    self.assertEqual(book.state, state)
                    self.assertEqual([s["name"] for s in info["sheets"]], ["Sheet1"])
