# SPDX-License-Identifier: GPL-3.0-only
"""Whole-array preservation on managed edits, hooks and structural jobs."""
from contextlib import closing
import sqlite3
from unittest.mock import patch
import uuid

from datahorizon import fixed_arrays as fixed
from datahorizon.engine import EngineError, Workbook
from test_fixed_array_catalog import FixedArrayCase, cell, op


def change(book, action, *, large=False, **args):
    request = dict(action=action, operation_id=uuid.uuid4().hex, expected_state=book.state(), **args)
    return book.mutate(request, large_structure_progress=(lambda phase: None) if large else None)


class ProtectedEdits(FixedArrayCase):
    def assert_rejected(self, book, action, *, code="FIXED_ARRAY_CONFLICT", **args):
        before = book.state(), book.read_workbook(), book.fixed_arrays, list(book.undo), list(book.redo)
        with self.assertRaises(EngineError) as error:
            change(book, action, **args)
        body = error.exception.body
        self.assertEqual(body["code"], code, body)
        self.assertEqual(body["outcome"], "rolled_back")
        self.assertEqual(book.operation(body["operation_id"])["code"], code)
        self.assertEqual((book.state(), book.read_workbook(), book.fixed_arrays, book.undo, book.redo), before)
        return body

    def test_content_edits_and_blank_clears_are_atomic(self):
        with closing(Workbook(self.path)) as book:
            for row, col, edit in ((1, 3, dict(source="=42")), (2, 3, dict(source="hello")),
                                   (3, 3, dict(clear_input=True)), (3, 3, dict(clear=True)),
                                   (1, 5, dict(source="=1"))):
                with self.subTest(row=row, col=col, edit=edit):
                    self.assert_rejected(book, "edit", cells=[dict(row=1, col=1, source="6"),
                                                              dict(row=row, col=col, **edit)])
            self.assert_rejected(book, "paste", row=3, col=2, rows=[[{"source": "7"}, {}]])
            self.assert_rejected(book, "fill", r1=2, c1=2, r2=2, c2=3, mode="right")
            self.assert_rejected(book, "merge_cells", r1=3, c1=3, r2=3, c2=4, confirm_discard=True)
            self.assert_rejected(book, "replace_all", r1=1, c1=3, r2=1, c2=3, needle="A1", replacement="D1")
            self.assert_rejected(book, "replace_all", r1=3, c1=3, r2=3, c2=3, field="display", needle="30", replacement="0")

    def test_styles_survive_history_and_sort_is_a_projection(self):
        with closing(Workbook(self.path)) as book:
            op(book, "edit", cells=[dict(row=3, col=3, style={"italic": True}),
                                    dict(row=1, col=3, style={"bold": True})])
            self.assertTrue(cell(book, 3, 3)["style"]["italic"])
            self.assertTrue(cell(book, 1, 3)["style"]["bold"])
            op(book, "undo")
            self.assertFalse(cell(book, 3, 3)["style"].get("italic"))
            op(book, "redo")
            self.assertEqual(cell(book, 3, 3)["value"], 30)
            op(book, "paste", row=2, col=3, rows=[[dict(style={"italic": True})]], mode="formats")
            self.assertTrue(cell(book, 2, 3)["style"]["italic"])
            view = book.list_view("Sheet1", dict(r1=1, c1=1, r2=3, c2=3, sort=[dict(col=3, descending=True)]))
            self.assertEqual(view["rows"], [3, 2, 1])
            self.assertEqual(cell(book, 1, 3)["value"], 2)

    def test_move_updates_bounds_references_and_history(self):
        with closing(Workbook(self.path)) as book:
            self.assert_rejected(book, "move", r1=2, c1=3, r2=3, c2=3, row=2, col=7, cut_state=book.state())
            self.assert_rejected(book, "move", r1=3, c1=1, r2=3, c2=1, row=3, col=3, cut_state=book.state())
            op(book, "move", r1=1, c1=3, r2=3, c2=3, row=2, col=7, cut_state=book.state())
            self.assertEqual(fixed.ranges_on(book, self.sid), [[1, 5, 1, 5], [2, 7, 4, 7]])
            self.assertEqual(cell(book, 4, 7)["value"], 30)
            self.assertIsNone(cell(book, 3, 3))
            self.assertEqual(cell(book, 1, 4)["value"], 42)
            self.assertEqual(cell(book, 1, 4)["source"], "=SUM(G3:G4)")
            op(book, "undo")
            self.assertEqual(cell(book, 3, 3)["value"], 30)
            self.assertIsNone(cell(book, 4, 7))
            op(book, "redo")
            self.assertEqual(cell(book, 4, 7)["value"], 30)
            self.assert_rejected(book, "edit", cells=[dict(row=4, col=7, source="99")])

    def test_axis_changes_and_sheet_operations(self):
        for large in (False, True):
            path = self.path.with_name(f"structure-{large}.dhwb")
            with closing(Workbook(self.path)) as src:
                src.snapshot(path)
            with self.subTest(large=large), closing(Workbook(path)) as book:
                self.assert_rejected(book, "rows_insert", large=large, start=2)
                self.assert_rejected(book, "rows_delete", large=large, start=3)
                change(book, "rows_insert", start=1, count=2, large=large)
                self.assertEqual(cell(book, 5, 3)["value"], 30)
                change(book, "columns_insert", start=3, count=1, large=large)
                self.assertEqual(cell(book, 5, 4)["value"], 30)
                change(book, "sheet_duplicate", sheet="Sheet1", name="Copy", large=large)
                copied = book.sheet("Copy")
                self.assertEqual(fixed.ranges_on(book, copied), [[3, 4, 5, 4], [3, 6, 3, 6]])
                self.assertEqual(book.calculator().cell(copied, 5, 4), 30)
                change(book, "sheet_delete", sheet="Copy", large=large)
                self.assertEqual(len(book.fixed_arrays), 2)
                change(book, "columns_delete", start=4, count=1, large=large)
                self.assertEqual(fixed.ranges_on(book, self.sid), [[3, 5, 3, 5]])
                change(book, "rows_delete", start=3, count=3, large=large)
                self.assertFalse(book.fixed_arrays)
                self.assertFalse(fixed.catalog(book.db))

    def test_child_at_grid_edge_cannot_be_dropped(self):
        self.direct("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,1048575,8,'=1')", (self.sid,))
        self.set_ranges([[1048575, 8, 1048576, 8]])
        with closing(Workbook(self.path)) as book:
            for large in (False, True):
                self.assert_rejected(book, "rows_insert", large=large, start=1048575, code="GRID_OVERFLOW")

    def test_large_job_moves_more_than_the_ordinary_limit(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,?,9,'x')",
                           ((self.sid, r) for r in range(1, 10_002)))
        with closing(Workbook(self.path)) as book:
            change(book, "rows_insert", large=True, start=1, count=1)
            self.assertEqual(cell(book, 4, 3)["value"], 30)
            self.assertEqual(cell(book, 10_002, 9)["value"], "x")
            self.assertEqual(fixed.ranges_on(book, self.sid), [[2, 3, 4, 3], [2, 5, 2, 5]])
        with closing(Workbook(self.path, readonly=True)) as book:
            self.assertEqual(cell(book, 2, 4)["value"], 42)

    def test_overlapping_cut_and_reference_rewrite(self):
        with closing(Workbook(self.path)) as book:
            op(book, "move", r1=1, c1=3, r2=3, c2=3, row=2, col=3, cut_state=book.state())
            self.assertEqual(cell(book, 4, 3)["value"], 30)
            self.assertEqual(cell(book, 1, 4)["value"], 42)
            op(book, "move", r1=1, c1=1, r2=3, c2=2, row=5, col=1, cut_state=book.state())
            self.assertEqual(cell(book, 2, 3)["source"], "=A5:A7*B5:B7")
            self.assertEqual(cell(book, 1, 4)["value"], 42)
            op(book, "undo")
            self.assertEqual(cell(book, 2, 3)["source"], "=A1:A3*B1:B3")

    def test_transactional_hook_read_and_child_write(self):
        handler = self.path.with_suffix(".py")
        handler.write_text("""def on_change(context, changes):
    for change in changes:
        if (change['row'], change['col']) == (3, 1):
            sid = change['sheet']
            value = context.value(sid, 3, 3)
            context.set(sid, 1, 8, value)
            if value == 60:
                context.set(sid, 2, 3, 123)
""")
        with closing(Workbook(self.path, handler=handler)) as book:
            op(book, "edit", cells=[dict(row=3, col=1, source="6")])
            self.assertEqual(cell(book, 1, 8)["value"], 36)
            body = self.assert_rejected(book, "edit", code="HOOK_FAILED", cells=[dict(row=3, col=1, source="10")])
            self.assertIn("fixed array", body["message"])
            self.assertEqual(cell(book, 1, 8)["value"], 36)

    def test_final_validation_after_hooks(self):
        with closing(Workbook(self.path)) as book:
            def inject(_):
                book.db.execute("UPDATE cells SET source='oops' WHERE row=2 AND col=3")
            with patch.object(book, "run_hooks", side_effect=inject):
                self.assert_rejected(book, "edit", code="INVALID_FORMAT", cells=[dict(row=1, col=1, source="7")])
