# SPDX-License-Identifier: GPL-3.0-only
"""Structural edits must not silently leave a name pointing at different data."""
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from datahorizon import large_structure, names, relational
from datahorizon.engine import EngineError, Workbook, encoded
from test_sheet_tables import mutate


class NameTransformTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "spans.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        for sheet, value in (("Sheet1", 7), ("Middle", 4), ("Other", 10), ("Outside", 12)):
            if sheet != "Sheet1":
                mutate(self.book, action="sheet_add", name=sheet)
            mutate(self.book, action="edit", sheet=sheet, cells=[
                dict(row=1, col=1, source=str(value)), dict(row=2, col=2, source="9"),
                dict(row=3, col=3, source="8")])

    def save(self, formula, name="Across", **options):
        mutate(self.book, action="name_save", name=name, kind="expression", formula=formula, **options)

    def refuse(self, action, *, sheet="Middle", large=False, expected_name="Across", **options):
        state = self.book.state()
        before = self.book.read_workbook()
        phases = []
        request = dict(operation_id=str(uuid.uuid4()), expected_state=state, action=action, sheet=sheet, **options)
        with self.assertRaises(EngineError) as caught:
            if large:
                with patch.object(large_structure, "MAX_CELLS", 2):
                    self.book.mutate(dict(request, confirm_large_structure=True), large_structure_progress=phases.append)
            else:
                self.book.mutate(request)
        failure = caught.exception.body
        self.assertEqual(failure["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")
        self.assertIn(expected_name, failure["message"])
        self.assertEqual(self.book.operation(request["operation_id"])["outcome"], "rolled_back")
        self.assertEqual(self.book.state(), state)
        self.assertEqual(self.book.read_workbook(), before)
        if large:
            self.assertIn("updating_metadata", phases)
            self.assertNotIn("committing", phases)

    def test_scope_precedes_base_sheet_for_relative_origin(self):
        self.save("=A3", scope_sheet="Other", base_sheet="Middle", base_row=3, base_col=1)
        for sheet, expected in (("Middle", 3), ("Other", 4)):
            mutate(self.book, action="rows_insert", sheet=sheet, start=2, count=1)
            self.assertEqual(names.names(self.book.db)[0]["base_row"], expected)

    def test_null_stored_origin_is_invalid(self):
        self.save("=A1", base_row=1, base_col=1)
        item = names.names(self.book.db)[0]
        for key in ("base_row", "base_col"):
            with self.assertRaises(EngineError) as caught:
                names.definition({**item, key: None})
            self.assertEqual(caught.exception.body["code"], "INVALID_FORMAT")

    def test_inner_sheet_rollback_preserves_inputs_dependent_cells_and_history(self):
        self.save("=SUM(Sheet1:Other!A1)")
        mutate(self.book, action="name_save", name="Follow", reference="Middle!B2")
        mutate(self.book, action="edit", sheet="Other", cells=[
            dict(row=2, col=1, source="=Across"), dict(row=3, col=1, source="=Middle!B2")])
        self.assertEqual(self.book.calculator().cell(self.book.sheet("Other"), 2, 1), 21)
        for large in (False, True):
            for action in ("rows_insert", "rows_delete", "columns_insert", "columns_delete"):
                with self.subTest(large=large, action=action):
                    self.refuse(action, large=large, start=1, count=1)
        with closing(Workbook(self.path)) as reopened:
            self.assertEqual(reopened.calculator().cell(reopened.sheet("Other"), 2, 1), 21)
        mutate(self.book, action="undo")
        self.assertIsNone(self.book.raw(self.book.sheet("Other"), 2, 1))

    def test_quoted_reverse_span_rejects_an_endpoint_and_rolls_back_before_hook(self):
        self.save("=SUM('Other:Sheet1'!$A$1:$B$2)", scope_sheet="Outside", hidden=True)
        self.book.handler = Path(__file__).parent / "fixtures" / "structural_hook.py"
        for large in (False, True):
            self.refuse("columns_insert", sheet="Sheet1", start=2, count=1, large=large)
            self.assertIsNone(self.book.raw(self.book.sheet("Sheet1"), 1, 8))

    def test_uuid_and_mixed_endpoints_match_the_calculated_span(self):
        first, last = self.book.sheet("Sheet1"), self.book.sheet("Other")
        self.save(f"=SUM('{first}:{last}'!A1)")
        mutate(self.book, action="edit", sheet="Outside", cells=[
            dict(row=4, col=1, source="=Across"), dict(row=5, col=1, source=f"=SUM('{last}:Sheet1'!A1)")])
        values = self.book.read("Outside", dict(r1=4, c1=1, r2=5, c2=1))["cells"]
        self.assertEqual([cell["value"] for cell in values], [21, 21])
        self.refuse("rows_insert", start=1, count=1)
        self.refuse("columns_delete", start=1, count=1, large=True)
        mutate(self.book, action="edit", sheet="Outside", cells=[dict(row=5, col=1, clear=True)])
        self.refuse("move", r1=1, c1=1, row=4, col=4, cut_state=self.book.state())
        mutate(self.book, action="name_delete", name_id=names.find(self.book.db, "Across")["id"])
        mutate(self.book, action="edit", sheet="Outside", cells=[dict(row=5, col=1, source=f"=SUM('{last}:Sheet1'!A1)")])
        receipt = mutate(self.book, action="columns_insert", sheet="Middle", start=1, count=1)
        self.assertEqual(receipt["unmaintained"], [dict(sheet="Outside", cell="A5")])

    def test_disjoint_edit_string_and_inner_sheet_deletion_still_allowed(self):
        source = '=SUM(Sheet1:Other!A1)+LEN("Middle!A3")'
        self.save(source)
        self.save("=Middle!C3", name="Single")
        mutate(self.book, action="rows_insert", sheet="Middle", start=3, count=1)
        mutate(self.book, action="columns_insert", sheet="Outside", start=1, count=1)
        self.assertEqual(names.find(self.book.db, "Single")["formula"], "=Middle!C4")
        receipt = mutate(self.book, action="sheet_delete", sheet="Middle")
        self.assertEqual(receipt["broken_names"], ["Single"])
        self.assertEqual(names.find(self.book.db, "Across")["formula"], source)
        receipt = mutate(self.book, action="sheet_delete", sheet="Sheet1")
        self.assertEqual(receipt["broken_names"], ["Across"])
        self.assertEqual(names.find(self.book.db, "Across")["formula"], '=SUM(#REF!)+LEN("Middle!A3")')

    def test_uncertain_qualified_reference_cannot_survive_rename_copy_or_delete(self):
        self.save('=Middle!A1+"unfinished', scope_sheet="Middle")
        self.refuse("sheet_rename", name="Renamed")
        self.refuse("sheet_duplicate", name="Copy")
        self.save('=Middle!A1+"unfinished', name="Survivor")
        self.refuse("sheet_delete", expected_name="Survivor")

    def test_unqualified_opaque_name_only_blocks_changes_to_its_local_targets(self):
        self.save('=A1+"unfinished', base_sheet="Middle")
        mutate(self.book, action="columns_insert", sheet="Outside", start=1, count=1)
        self.refuse("rows_insert", start=1, count=1)
        mutate(self.book, action="sheet_rename", sheet="Middle", name="Renamed")
        self.assertEqual(names.find(self.book.db, "Across")["formula"], '=A1+"unfinished')
        self.refuse("sheet_delete", sheet="Renamed")

    def test_table_formula_rejects_same_shift_and_grid_cell_reports_unmaintained(self):
        source = "=SUM(Sheet1:Other!A1)"
        mutate(self.book, action="edit", sheet="Outside", cells=[dict(row=5, col=1, source=source)])
        table = mutate(self.book, action="sheet_table_save", sheet="Outside", name="Roster",
                       r1=1, c1=3, r2=3, c2=3, columns=[dict(name="Qty", calculated_formula=source)])
        self.refuse("rows_insert", start=1, count=1, expected_name="Roster")
        mutate(self.book, action="sheet_table_delete", table_id=table["table_id"])
        receipt = mutate(self.book, action="rows_insert", sheet="Middle", start=1, count=1)
        self.assertEqual(receipt["unmaintained"], [dict(sheet="Outside", cell="A5")])

    def test_one_catalog_check_per_batch_at_full_capacity(self):
        relational.ensure_version(self.book, 13)
        items = [dict(id=str(uuid.uuid4()), name=f"Label_{i}", kind="expression", formula="=Middle!A1")
                 for i in range(names.MAX_NAMES)]
        self.book.db.execute("BEGIN")
        self.book.db.executemany("INSERT INTO dh_relational VALUES('name',?,?)",
                                 [(item["id"], encoded(item)) for item in items])
        self.book.db.commit()
        for action, options, wanted in (
            ("rows_insert", dict(start=1, count=1), "=Middle!A2"),
            ("sheet_rename", dict(name="Changed"), "='Changed'!A2"),
            ("sheet_delete", {}, "=#REF!"),
        ):
            sheet = "Changed" if action == "sheet_delete" else "Middle"
            with patch.object(relational, "objects", wraps=relational.objects) as reads:
                mutate(self.book, action=action, sheet=sheet, **options)
                self.assertLess(reads.call_count, 50)
            catalog = names.names(self.book.db)
            self.assertEqual(len(catalog), names.MAX_NAMES)
            self.assertEqual({item["formula"] for item in catalog}, {wanted})
