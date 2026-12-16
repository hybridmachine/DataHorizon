# SPDX-License-Identifier: GPL-3.0-only
"""Table renames and sheet copies keep formula cells and column metadata in sync."""
import base64
from contextlib import closing
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from datahorizon import large_structure, names, sheet_tables
from datahorizon.engine import EngineError, Workbook
from datahorizon.interchange import xlsx_export
from test_sheet_tables import mutate


class TableFormulaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "formulas.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        mutate(self.book, action="edit", cells=[
            dict(row=1, col=1, source="Qty"), dict(row=2, col=1, source="3"), dict(row=3, col=1, source="4"),
            dict(row=1, col=3, source="=LET(Orders,10,Orders+SUM(Sales))"),
            dict(row=2, col=3, source="=LET(Sales,7,Sales+SUM(Sales[Qty]))"),
            dict(row=3, col=3, source="=SUM(Sales[Qty])"),
        ])
        self.sales = mutate(self.book, action="sheet_table_save", name="Sales", r1=1, c1=1, r2=4, c2=1,
                            totals_row=True, columns=[dict(name="Qty", totals_formula="=SUM(Sales[Qty])")])["table_id"]
        self.other = mutate(self.book, action="sheet_table_save", name="OtherItems", r1=1, c1=5, r2=4, c2=5,
                            totals_row=True, columns=[dict(name="Qty", calculated_formula="=[@Qty]+SUM(Sales[Qty])",
                                                          totals_formula="=Sheet1!A2+SUM(OtherItems[Qty])+SUM(Sales[Qty])")])["table_id"]

    def snapshot(self, sheet="Sheet1"):
        return {t["name"]: t["columns"][0] for _, _, t in sheet_tables.tables(self.book.db, self.book.sheet(sheet))}

    def check_values(self, sheet="Sheet1"):
        cells = self.book.read(sheet, dict(r1=1, c1=3, r2=3, c2=3))["cells"]
        self.assertEqual([c["value"] for c in cells], [17, 14, 7])
        return [c["source"] for c in cells]

    def test_rename_updates_bound_and_free_refs_in_history_and_export(self):
        mutate(self.book, action="name_save", name="GrandTotal", kind="expression", formula="=SUM(Sales[Qty])")
        before = self.snapshot()
        original = self.check_values()
        mutate(self.book, action="sheet_table_save", table_id=self.sales, name="Orders",
               columns=[dict(before["Sales"], name="Units", calculated_formula="=[@Qty]+1")])
        self.assertEqual(self.check_values(), ["=LET(Orders_2,10,Orders_2+SUM(Orders))",
                                               "=LET(Sales,7,Sales+SUM(Orders[Units]))", "=SUM(Orders[Units])"])
        after = self.snapshot()
        self.assertEqual(names.find(self.book.db, "GrandTotal")["formula"], "=SUM(Orders[Units])")
        self.assertEqual(after["Orders"]["totals_formula"], "=SUM(Orders[Units])")
        self.assertEqual(after["Orders"]["calculated_formula"], "=[@Units]+1")
        self.assertEqual(after["OtherItems"]["calculated_formula"], "=[@Qty]+SUM(Orders[Units])")
        self.assertEqual(after["OtherItems"]["totals_formula"], "=Sheet1!A2+SUM(OtherItems[Qty])+SUM(Orders[Units])")
        mutate(self.book, action="undo")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(names.find(self.book.db, "GrandTotal")["formula"], "=SUM(Sales[Qty])")
        self.assertEqual(self.check_values(), original)
        mutate(self.book, action="redo")
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(names.find(self.book.db, "GrandTotal")["formula"], "=SUM(Orders[Units])")
        self.check_values()
        with closing(Workbook(self.path)) as reopened:
            result = xlsx_export(reopened.read_workbook(), {"mode": "formulas"})
        with ZipFile(BytesIO(base64.b64decode(result["file_base64"]))) as package:
            tables = [ET.fromstring(package.read(p)) for p in package.namelist() if p.startswith("xl/tables/table")]
            self.assertEqual(len(tables), 2)
            for table in tables:
                column = after[table.get("name")]
                for tag, slot in (("calculatedColumnFormula", "calculated_formula"), ("totalsRowFormula", "totals_formula")):
                    self.assertEqual(table.findtext(".//{*}" + tag), column[slot][1:])

    def test_duplicate_retargets_sibling_tables_and_sheet_references(self):
        before = self.snapshot()
        mutate(self.book, action="name_save", scope_sheet="Sheet1", name="Sales_2", kind="expression", formula="=99")
        for large, sheet in ((False, "Copy"), (True, "Large Copy")):
            with self.subTest(large=large):
                if large:
                    with patch.object(large_structure, "MAX_CELLS", 2):
                        self.book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=self.book.state(),
                                              action="sheet_duplicate", sheet="Sheet1", name=sheet, confirm_large_structure=True),
                                         large_structure_progress=lambda _p: None)
                else:
                    mutate(self.book, action="sheet_duplicate", sheet="Sheet1", name=sheet)
                copied = self.snapshot(sheet)
                sales, other = ("Sales_4", "OtherItems_3") if large else ("Sales_3", "OtherItems_2")
                self.assertEqual(copied[sales]["totals_formula"], f"=SUM({sales}[Qty])")
                self.assertEqual(copied[other]["calculated_formula"], f"=[@Qty]+SUM({sales}[Qty])")
                self.assertEqual(copied[other]["totals_formula"], f"='{sheet}'!A2+SUM({other}[Qty])+SUM({sales}[Qty])")
                self.check_values(sheet)
                self.assertEqual(self.snapshot(), before)

    def test_overflow_rolls_back_rename_and_copy(self):
        for slot in ("column", "name"):
            with self.subTest(slot=slot):
                if slot == "column":
                    formula = "=SUM(Sales[Qty])".ljust(sheet_tables.MAX_COLUMN_FORMULA_BYTES)
                    mutate(self.book, action="sheet_table_save", table_id=self.other,
                           columns=[dict(name="Qty", calculated_formula=formula)])
                else:
                    mutate(self.book, action="sheet_table_save", table_id=self.other, columns=["Qty"])
                    mutate(self.book, action="name_save", name="GrandTotal", scope_sheet="Sheet1",
                           kind="expression", formula="=SUM(Sales[Qty])".ljust(names.MAX_FORMULA_BYTES))
                snapshot, state = self.snapshot(), self.book.state()
                for request in (dict(action="sheet_table_save", table_id=self.sales, name="LongerName"),
                                dict(action="sheet_duplicate", sheet="Sheet1", name="Copy")):
                    with self.assertRaises(EngineError) as failed:
                        mutate(self.book, **request)
                    self.assertEqual(failed.exception.body["code"], "LIMIT")
                    self.assertEqual(self.book.state(), state)
                    self.assertEqual(self.snapshot(), snapshot)
                    self.check_values()

    def test_axis_edit_and_sheet_rename_retarget_local_and_qualified_columns(self):
        mutate(self.book, action="sheet_table_save", table_id=self.sales, columns=[
            dict(name="Qty", calculated_formula='=A2+$A$3+LEN("Sheet1!A2")', totals_formula="=SUM(A2:A3)")])
        mutate(self.book, action="rows_insert", start=2, count=1)
        mutate(self.book, action="columns_insert", start=1, count=1)
        mutate(self.book, action="sheet_rename", sheet="Sheet1", name="Client's items")
        current = self.snapshot("Client's items")
        self.assertEqual(current["Sales"]["calculated_formula"], '=B3+$B$4+LEN("Sheet1!A2")')
        self.assertEqual(current["Sales"]["totals_formula"], "=SUM(B3:B4)")
        self.assertEqual(current["OtherItems"]["totals_formula"],
                         "='Client''s items'!B3+SUM(OtherItems[Qty])+SUM(Sales[Qty])")
        receipt = mutate(self.book, action="rows_delete", sheet="Client's items", start=3, count=2)
        self.assertEqual(receipt["broken_table_formulas"], ["OtherItems", "Sales"])
        after = self.snapshot("Client's items")
        self.assertEqual(after["Sales"]["totals_formula"], "=SUM(#REF!)")
        self.assertEqual(after["Sales"]["calculated_formula"], '=#REF!+#REF!+LEN("Sheet1!A2")')
        self.assertEqual(after["OtherItems"]["totals_formula"], "=#REF!+SUM(OtherItems[Qty])+SUM(Sales[Qty])")
        with closing(Workbook(self.path)) as reopened:
            result = xlsx_export(reopened.read_workbook(), {"mode": "formulas"})
        with ZipFile(BytesIO(base64.b64decode(result["file_base64"]))) as archive:
            for path in archive.namelist():
                if path.startswith("xl/tables/table"):
                    table = ET.fromstring(archive.read(path))
                    self.assertEqual(table.findtext(".//{*}totalsRowFormula"), after[table.get("name")]["totals_formula"][1:])

    def test_cross_sheet_move_history_and_delete(self):
        mutate(self.book, action="sheet_add", name="Inputs")
        mutate(self.book, action="edit", sheet="Inputs", cells=[dict(row=1, col=1, source="10")])
        mutate(self.book, action="sheet_table_save", table_id=self.sales,
               columns=[dict(name="Qty", totals_formula="=A1+Inputs!$A$1")])
        mutate(self.book, action="move", sheet="Inputs", r1=1, c1=1, r2=1, c2=1, row=2, col=3,
               cut_state=self.book.state())
        self.assertEqual(self.snapshot()["Sales"]["totals_formula"], "=A1+Inputs!$C$2")
        mutate(self.book, action="undo")
        self.assertEqual(self.snapshot()["Sales"]["totals_formula"], "=A1+Inputs!$A$1")
        mutate(self.book, action="redo")
        self.assertEqual(self.snapshot()["Sales"]["totals_formula"], "=A1+Inputs!$C$2")
        receipt = mutate(self.book, action="sheet_delete", sheet="Inputs")
        self.assertEqual(receipt["broken_table_formulas"], ["Sales"])
        self.assertEqual(self.snapshot()["Sales"]["totals_formula"], "=A1+#REF!")

    def test_large_axis_and_sheet_delete_preserve_metadata_warnings(self):
        mutate(self.book, action="sheet_add", name="Inputs")
        mutate(self.book, action="edit", sheet="Inputs", cells=[dict(row=r, col=1, source=str(r)) for r in range(1, 6)])
        mutate(self.book, action="sheet_table_save", table_id=self.sales,
               columns=[dict(name="Qty", calculated_formula="=Inputs!A1", totals_formula="=SUM(Inputs!A2:A5)")])
        def large(action, **args):
            with patch.object(large_structure, "MAX_CELLS", 2):
                return self.book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=self.book.state(),
                                             action=action, sheet="Inputs", confirm_large_structure=True, **args),
                                        large_structure_progress=lambda _p: None)
        self.assertEqual(large("rows_delete", start=1, count=1)["broken_table_formulas"], ["Sales"])
        self.assertEqual(self.snapshot()["Sales"]["calculated_formula"], "=#REF!")
        self.assertEqual(self.snapshot()["Sales"]["totals_formula"], "=SUM(Inputs!A1:A4)")
        self.assertEqual(large("sheet_delete")["broken_table_formulas"], ["Sales"])
        self.assertEqual(self.snapshot()["Sales"]["totals_formula"], "=SUM(#REF!)")

    def test_partial_move_and_oversized_sheet_rename_are_atomic(self):
        mutate(self.book, action="sheet_table_save", table_id=self.other,
               columns=[dict(name="Qty", totals_formula="=SUM(Sheet1!A2:A3)".ljust(sheet_tables.MAX_COLUMN_FORMULA_BYTES))])
        before, state = self.snapshot(), self.book.state()
        with self.assertRaises(EngineError) as err:
            mutate(self.book, action="move", sheet="Sheet1", r1=2, c1=1, r2=2, c2=1, row=5, col=2, cut_state=state)
        self.assertEqual(err.exception.body["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")
        self.assertEqual(self.book.state(), state)
        with self.assertRaises(EngineError) as err:
            mutate(self.book, action="sheet_rename", sheet="Sheet1", name="Longer Sheet")
        self.assertEqual(err.exception.body["code"], "LIMIT")
        self.assertEqual(self.book.state(), state)
        self.assertEqual(self.snapshot(), before)
        self.check_values()
