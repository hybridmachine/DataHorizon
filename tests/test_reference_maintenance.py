# SPDX-License-Identifier: GPL-3.0-only
"""Reference maintenance across the managed edit, history and transfer boundaries."""
from contextlib import closing
import base64
from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon import charts, interchange, names, ods, ods_stream, sheet_tables, validations, xlsx_stream
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError, Workbook
from datahorizon.export_charts import workbook_drafts
from datahorizon.formula import column_name
from test_charts import series, spec


class ReferenceMaintenance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "references.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def op(self, action, **request):
        return self.book.mutate({"action": action, "expected_state": self.book.state(),
                                 "operation_id": str(uuid.uuid4()), **request})

    def move(self, box, row, col):
        a, b, c, d = box
        return self.op("move", r1=a, c1=b, r2=c, c2=d, row=row, col=col, cut_state=self.book.state())

    def reject_move(self, box, row, col, detail):
        before = self.book.read_workbook()
        state = self.book.state()
        operation_id = str(uuid.uuid4())
        a, b, c, d = box
        with self.assertRaises(EngineError) as caught:
            self.op("move", operation_id=operation_id, r1=a, c1=b, r2=c, c2=d, row=row, col=col, cut_state=state)
        self.assertEqual(caught.exception.body["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")
        self.assertIn(detail, caught.exception.body["message"])
        self.assertEqual(self.book.operation(operation_id)["outcome"], "rolled_back")
        self.assertEqual(self.book.state(), state)
        self.assertEqual(self.book.read_workbook(), before)

    def test_moved_validation_rebases_once_and_preserves_surviving_slice(self):
        self.op("validation_set", ranges=[[2, 2, 5, 2]], type="custom",
                formula1="=B2+A2+$A2+A$2+$A$2>0")
        before = validations.list_rules(self.book, sheet="Sheet1")["rules"]
        self.move((2, 1, 3, 2), 6, 4)
        after = validations.list_rules(self.book, sheet="Sheet1")["rules"]
        self.assertEqual([(r["ranges"], r["anchor"], r["formula1"]) for r in after], [
            ([[4, 2, 5, 2]], [4, 2], "=B4+A4+$A4+D$6+$D$6>0"),
            ([[6, 5, 7, 5]], [6, 5], "=E6+D6+$D6+D$6+$D$6>0"),
        ])
        for action, wanted in (("undo", before), ("redo", after)):
            self.op(action)
            self.assertEqual(validations.list_rules(self.book, sheet="Sheet1")["rules"], wanted)

    def test_partial_validation_source_rolls_back_on_same_and_other_sheet(self):
        self.op("sheet_add", name="Other")
        self.op("edit", cells=[dict(row=1, col=1, source="5")])
        self.op("name_save", name="FirstItem", reference="Sheet1!A1")
        for sheet, source in (("Sheet1", "=$A$1:$A$3"), ("Other", "=Sheet1!$A$1:$A$3")):
            with self.subTest(sheet=sheet):
                rule = self.op("validation_set", sheet=sheet, ranges=[[1, 5, 2, 5]], type="list",
                               formula1=source)["validation"]
                self.reject_move((1, 1, 2, 1), 1, 2, "validation")
                self.op("validation_delete", sheet=sheet, id=rule["id"])

    def test_ambiguous_validation_rejects_both_axis_paths_without_blocking_unrelated_edits(self):
        self.op("sheet_add", name="Other")
        self.op("edit", cells=[dict(row=1, col=1, source="7")])
        self.op("validation_set", sheet="Other", ranges=[[3, 1, 4, 1]], type="custom",
                formula1="=SUM(Sheet1:Other!A1)")
        before = self.book.read_workbook()
        for large in (False, True):
            phases = []
            request = dict(action="rows_insert", sheet="Sheet1", start=1, count=1,
                           operation_id=str(uuid.uuid4()), expected_state=self.book.state())
            with self.assertRaises(EngineError) as caught:
                self.book.mutate(request, large_structure_progress=phases.append if large else None)
            self.assertEqual(caught.exception.body["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")
            self.assertEqual(self.book.operation(request["operation_id"])["outcome"], "rolled_back")
            self.assertEqual(self.book.read_workbook(), before)
        # An opaque unqualified rule is local to Other.
        self.op("validation_set", sheet="Other", ranges=[[3, 1, 4, 1]], type="custom", formula1="=A1 ` 1")
        self.op("rows_insert", sheet="Sheet1", start=1, count=1)
        self.move((2, 1, 2, 1), 3, 2)
        self.assertEqual(self.book.read("Sheet1", dict(r2=3, c2=2))["cells"][0]["value"], 7)

    def seed(self):
        self.op("edit", cells=[dict(row=1, col=1, source="Qty"), dict(row=1, col=2, source="Total"),
                               dict(row=2, col=1, source="3"), dict(row=3, col=1, source="4"),
                               dict(row=2, col=2, source="=[@Qty]+$A2")])
        self.op("sheet_table_save", name="Sales", r1=1, c1=1, r2=3, c2=2, columns=[
            dict(name="Qty"), dict(name="Total", calculated_formula="=[@Qty]+$A2")],
            filters=[dict(col=1, op=">", value=2)])
        self.op("fill", mode="down", r1=2, c1=2, r2=3, c2=2)
        self.op("sheet_add", name="Report")
        self.op("name_save", name="FirstItem", reference="Sheet1!A2", scope_sheet="Report")
        self.op("edit", sheet="Report", cells=[
            dict(row=1, col=1, source="=SUM(Sales[Total])+FirstItem+Sheet1!$B$3")])
        self.op("validation_set", sheet="Report", ranges=[[2, 1, 5, 1]], type="list", formula1="=Sales[Qty]")
        self.op("chart_create", sheet="Report", spec=spec(categories=None, series=[series("B2:B3")]))

    def verify_targets(self, book, row, col, *, converted=False):
        a, b = column_name(col), column_name(col+1)
        table, = [t for _, _, t in sheet_tables.tables(book.db) if t["name"] == "Sales"]
        self.assertEqual([table[k] for k in ("r1", "c1", "r2", "c2")], [row, col, row+2, col+1])
        self.assertEqual(table["filters"][0]["col"], col)
        self.assertEqual(table["columns"][1]["calculated_formula"], None if converted else f"=[@Qty]+${a}{row+1}")
        name, = names.names(book.db)
        self.assertEqual(name["scope_sheet_id"], book.sheet("Report"))
        self.assertEqual((name["row1"], name["col1"]), (row+1, col))
        chart, = charts.read(book, dict(expected_state=book.state()))["charts"]
        self.assertEqual(chart["spec"]["series"][0]["values"]["source"]["ref"], f"{b}{row+1}:{b}{row+2}")
        for target_row in (2, 5):
            choices = validations.list_choices(book, "Report", target_row, 1)["choices"]
            self.assertEqual([c["display"] for c in choices], ["3", "4"])
        total = book.read("Report", dict(r1=1, c1=1, r2=1, c2=1))["cells"][0]
        self.assertEqual(total["value"], 25)
        self.assertIn(f"${b}${row+2}", total["source"])

    def test_table_cut_history_and_reopen(self):
        self.seed()
        self.verify_targets(self.book, 1, 1)
        self.move((1, 1, 3, 2), 4, 3)
        self.verify_targets(self.book, 4, 3)
        self.op("undo")
        self.verify_targets(self.book, 1, 1)
        self.op("redo")
        self.verify_targets(self.book, 4, 3)
        with closing(Workbook(self.path)) as reopened:
            self.verify_targets(reopened, 4, 3)

    def test_partial_header_and_overwriting_another_table_roll_back(self):
        self.seed()
        self.op("sheet_table_save", name="OtherItems", r1=5, c1=4, r2=6, c2=4, columns=["Item"])
        self.reject_move((1, 1, 1, 2), 8, 1, "Sales")
        self.reject_move((1, 1, 3, 2), 4, 3, "OtherItems")
        self.verify_targets(self.book, 1, 1)

    def test_body_edits_keep_table_and_standalone_filter_bounds(self):
        self.op("sheet_table_save", name="Sales", r1=1, c1=1, r2=3, c2=2, columns=["Qty", "Total"])
        self.op("auto_filter_set", sheet="Sheet1", r1=5, c1=1, r2=9, c2=2)
        self.op("edit", cells=[dict(row=2, col=2, source="=[@Qty]"), dict(row=3, col=1, source="8"),
                               dict(row=6, col=2, source="42")])
        self.reject_move((2, 2, 2, 2), 4, 2, "Sales")
        self.reject_move((5, 2, 5, 2), 4, 2, "AutoFilter")
        self.move((2, 2, 2, 2), 3, 2)
        self.move((6, 2, 6, 2), 4, 2)
        self.assertEqual([c["value"] for c in self.book.read("Sheet1", dict(r1=3, c1=2, r2=4, c2=2))["cells"]],
                         [8, 42])
        self.assertEqual(sheet_tables.tables(self.book.db)[0][2]["r1"], 1)
        self.assertEqual(sheet_tables.auto_filters(self.book.db)[0][1]["r1"], 5)

    def test_overlapping_move_of_two_tables_and_standalone_filter(self):
        for col, name in [(1, "FirstList"), (2, "SecondList")]:
            self.op("sheet_table_save", name=name, r1=1, c1=col, r2=3, c2=col, columns=["Qty"])
        self.op("auto_filter_set", sheet="Sheet1", r1=5, c1=1, r2=9, c2=2,
                filters=[dict(col=2, op=">", value=0)])
        self.move((1, 1, 9, 2), 1, 2)
        for action, base in ((None, 2), ("undo", 1), ("redo", 2)):
            if action:
                self.op(action)
            self.assertEqual({t["name"]: t["c1"] for _, _, t in sheet_tables.tables(self.book.db)},
                             dict(FirstList=base, SecondList=base+1))
            (_, standalone), = sheet_tables.auto_filters(self.book.db)
            self.assertEqual((standalone["c1"], standalone["c2"], standalone["filters"][0]["col"]),
                             (base, base+1, base+1))
        # Exercise the opposite order regardless of the catalog's UUID ordering.
        self.move((1, 2, 9, 3), 1, 1)
        self.op("undo")
        self.op("redo")
        self.assertEqual({t["name"]: t["c1"] for _, _, t in sheet_tables.tables(self.book.db)},
                         dict(FirstList=1, SecondList=2))

    def test_axis_edits_through_both_execution_paths(self):
        self.seed()
        for large in (False, True):
            for action, row, col in (("rows_insert", 3, 1), ("columns_insert", 3, 3),
                                     ("rows_delete", 1, 3), ("columns_delete", 1, 1)):
                with self.subTest(large=large, action=action):
                    phases = []
                    request = dict(action=action, sheet="Sheet1", start=1, count=2,
                                   operation_id=str(uuid.uuid4()), expected_state=self.book.state())
                    self.book.mutate(request, large_structure_progress=phases.append if large else None)
                    if large:
                        self.assertIn("updating_metadata", phases)
                    self.verify_targets(self.book, row, col)

    def test_whole_workbook_after_cut_through_bounded_and_streaming_exports(self):
        self.seed()
        self.move((1, 1, 3, 2), 4, 3)
        for ext, write, stream, preview in (
            ("xlsx", interchange.xlsx_export, xlsx_stream, interchange.xlsx_preview),
            ("ods", ods.ods_export, ods_stream, ods.ods_preview),
        ):
            for streaming in (False, True):
                with self.subTest(ext=ext, streaming=streaming):
                    path = self.path.with_name(f"export-{streaming}.{ext}")
                    if streaming:
                        report = ConversionReport()
                        with self.book.stream_workbook() as source:
                            drafts, _ = workbook_drafts(source.native, report)
                            stream.write_workbook(path, source, report, lambda *_: None, charts=drafts)
                        encoded = base64.b64encode(path.read_bytes()).decode()
                        entries = report.entries()
                    else:
                        result = write(self.book.read_workbook(require_values=True), dict(mode="formulas"))
                        encoded, entries = result["file_base64"], result["report_entries"]
                    reviewed = preview(dict(scope="workbook", mode="formulas", file_base64=encoded))
                    self.assertTrue(reviewed["can_import"])
                    with closing(Workbook(str(path)+".dhwb", create=True)) as copy:
                        copy.mutate(dict(action="workbook_import", operation_id="import", expected_state=copy.state(),
                                         sheets=reviewed["workbook_sheets"], charts=reviewed["workbook_charts"],
                                         defined_names=reviewed["workbook_names"]))
                        self.verify_targets(copy, 4, 3, converted=ext == "ods")
                    if ext == "ods":
                        self.assertIn(("sheet.table", "omitted", "calculated_formula"),
                                      [(e["category"], e["severity"], e["detail"]) for e in entries])
                    else:
                        self.assertEqual([e["category"] for e in entries],
                                         ["formula.display_not_evaluated"] if streaming else [])

    def test_selection_transfer_offsets_relative_parts_only(self):
        self.op("edit", cells=[dict(row=1, col=1, source="5"), dict(row=1, col=2, source="=A1+$A1+A$1+$A$1"),
                               dict(row=3, col=1, source="1"), dict(row=1, col=4, source="2")])
        selection = self.book.read("Sheet1", dict(r1=1, c1=1, r2=1, c2=2))
        for write, preview in ((interchange.xlsx_export, interchange.xlsx_preview), (ods.ods_export, ods.ods_preview)):
            with self.subTest(write=write.__name__):
                result = write(selection, dict(mode="formulas"))
                reviewed = preview(dict(scope="selection", mode="formulas", file_base64=result["file_base64"]))
                self.op("edit", cells=interchange.import_edits(reviewed, 3, 4))
                for action in (None, "undo", "redo", "undo"):
                    if action:
                        self.op(action)
                    cells = self.book.read("Sheet1", dict(r1=3, c1=4, r2=3, c2=5))["cells"]
                    if action == "undo":
                        self.assertFalse(cells)
                    else:
                        self.assertEqual(cells[1]["value"], 13)
                        self.assertEqual(cells[1]["source"].replace("(", "").replace(")", ""), "=D3+$A3+D$1+$A$1")
