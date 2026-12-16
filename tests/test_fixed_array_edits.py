# SPDX-License-Identifier: GPL-3.0-only
"""Whole-array preservation on managed edits, hooks and structural jobs."""
from contextlib import closing
import sqlite3
import subprocess
import sys
import threading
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

    def test_unmaintainable_fixed_anchor_rejected_before_after_hooks(self):
        with closing(Workbook(self.path)) as book:
            for sheet in ("Sheet2", "Sheet3"):
                op(book, "sheet_add", name=sheet)
            op(book, "fixed_array_set", sheet="Sheet3", r1=1, c1=1, r2=2, c2=2,
               formula="=SUM(Sheet1:Sheet2!A1:A5)")
            for large in (False, True):
                with patch.object(book, "structure_hook", wraps=book.structure_hook) as hook:
                    self.assert_rejected(book, "rows_insert", sheet="Sheet1", start=1,
                                         large=large, code="REFERENCE_TRANSFORM_UNAVAILABLE")
                    self.assertEqual([call.args[2] for call in hook.call_args_list], ["before"])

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


class WholeArrayOperations(FixedArrayCase):
    box = dict(r1=1, c1=7, r2=3, c2=7)

    def test_create_replace_delete_and_history(self):
        with closing(Workbook(self.path)) as book:
            op(book, "edit", cells=[dict(row=1, col=7, style={"bold": True}),
                                    dict(row=2, col=7, style={"italic": True})])
            request = dict(action="fixed_array_set", expected_state=book.state(), operation_id=uuid.uuid4().hex,
                           formula="=A1:A3*B1:B3", **self.box)
            receipt = book.mutate(request)
            self.assertEqual(book.mutate(request), receipt)
            self.assertEqual(receipt["fixed_array"], dict(sheet_id=self.sid, range=[1, 7, 3, 7], deleted=False))
            self.assertEqual(cell(book, 3, 7)["value"], 30)
            self.assertTrue(cell(book, 2, 7)["style"]["italic"])
            op(book, "fixed_array_set", formula="=SEQUENCE(6)", **self.box)
            self.assertEqual(cell(book, 3, 7)["value"], 3)
            self.assertIsNone(cell(book, 4, 7))
            self.assertTrue(op(book, "fixed_array_delete", **self.box)["fixed_array"]["deleted"])
            self.assertTrue(cell(book, 1, 7)["style"]["bold"])
            self.assertTrue(cell(book, 2, 7)["style"]["italic"])
            self.assertIsNone(cell(book, 3, 7))
            for expected in (3, 30, None):
                op(book, "undo")
                self.assertEqual((cell(book, 3, 7) or {}).get("value"), expected)
            for expected in (30, 3, None):
                op(book, "redo")
                self.assertEqual((cell(book, 3, 7) or {}).get("value"), expected)

    def test_scalar_replacement_refreshes_transitive_child_dependents(self):
        with closing(Workbook(self.path)) as book:
            op(book, "edit", cells=[dict(row=2, col=4, source="=D1+1")])
            book.start_calculation_worker()
            self.assertEqual(cell(book, 2, 4)["value"], 43)
            op(book, "fixed_array_set", formula="=10", r1=1, c1=3, r2=3, c2=3)
            self.assertEqual(cell(book, 2, 4)["value"], 21)
            op(book, "undo")
            self.assertEqual(cell(book, 2, 4)["value"], 43)
            op(book, "redo")
            self.assertEqual(cell(book, 2, 4)["value"], 21)
        with closing(Workbook(self.path, readonly=True)) as book:
            self.assertEqual(cell(book, 2, 4)["value"], 21)

    def test_unchanged_formula_can_be_reserved_without_overwriting_an_input(self):
        with closing(Workbook(self.path)) as book:
            box = dict(r1=1, c1=7, r2=2, c2=7)
            for kind, formula in (("text", "=42"), ("formula", "=41")):
                op(book, "edit", cells=[dict(row=1, col=7, source="=42", kind=kind)])
                with self.assertRaises(EngineError) as caught:
                    op(book, "fixed_array_set", formula=formula, **box)
                self.assertEqual(caught.exception.body["code"], "FIXED_ARRAY_CONFLICT")
            op(book, "fixed_array_set", formula="=42", **box)
            self.assertEqual(cell(book, 2, 7)["value"], 42)
            op(book, "undo")
            self.assertIsNone(cell(book, 2, 7))
            self.assertEqual(cell(book, 1, 7)["value"], 42)

    def test_callable_results_and_errors_fill_the_reserved_rectangle(self):
        with closing(Workbook(self.path)) as book:
            bounds = dict(r1=1, c1=7, r2=2, c2=8)
            op(book, "edit", cells=[dict(row=2, col=9, source="10"),
                                    dict(row=3, col=9, source="=COUNT(G2:I2)"),
                                    dict(row=4, col=9, source="=AGGREGATE(9,6,G2:I2)")])
            for formula, error in (("=LAMBDA(x,x)", "#CALC!"), ("=SUM", "#NAME?"),
                                   ("=A1:A2 B1:B2", "#NULL!"), ("=(A1,B2)", "#VALUE!"),
                                   ("=IF({TRUE,FALSE},1,LAMBDA(x,x))", "#CALC!")):
                with self.subTest(formula=formula):
                    op(book, "fixed_array_set", formula=formula, **bounds)
                    self.assertEqual(cell(book, 2, 8)["display"], error)
                    count = 2 if formula.startswith("=IF") else 1
                    self.assertEqual(cell(book, 3, 9)["value"], count)
                    self.assertEqual(cell(book, 4, 9)["value"], 9 + count)

    def test_clipboard_marks_pending_styled_child(self):
        with closing(Workbook(self.path)) as book:
            for pinned in (False, True):
                reply = book.read(self.sid, dict(r1=2, r2=2, c1=3, c2=3, calculation="cached"),
                                  include_merges=True, require_current=pinned)
                self.assertTrue(reply["cells"][0]["fixed_array_member"])

    def test_cached_and_current_owner_without_anchor(self):
        with closing(Workbook(self.path)) as book:
            for mode in ("cached", "fresh"):
                for pinned in (False, True):
                    result = book.read(self.sid, dict(r1=3, r2=3, c1=3, c2=5, calculation=mode),
                                       require_current=pinned)
                    self.assertEqual(result["fixed_arrays"], [[1, 3, 3, 3]])
            op(book, "fixed_array_set", formula="=7", r1=2, r2=2, c1=7, c2=7)
            result = book.read(self.sid, dict(rows=[3, 1], c1=3, c2=7))
            self.assertEqual(result["fixed_arrays"], [[1, 3, 3, 3], [1, 5, 1, 5]])
            self.assertNotIn("fixed_arrays", book.read(self.sid, dict(r1=8, c1=3)))

    def test_conflicting_operations_and_invalid_requests(self):
        with closing(Workbook(self.path)) as book:
            op(book, "merge_cells", **self.box)
            for action, box, args, code in (
                ("fixed_array_set", self.box, {"formula": "=1"}, "FIXED_ARRAY_CONFLICT"),
                ("fixed_array_set", dict(r1=1, c1=1, r2=3, c2=1), {"formula": "=1"}, "FIXED_ARRAY_CONFLICT"),
                ("fixed_array_set", dict(r1=1, c1=3, r2=2, c2=3), {"formula": "=1"}, "FIXED_ARRAY_CONFLICT"),
                ("fixed_array_delete", dict(r1=2, c1=3, r2=3, c2=3), {}, "FIXED_ARRAY_CONFLICT"),
                ("fixed_array_delete", self.box, {}, "FIXED_ARRAY_NOT_FOUND"),
                ("fixed_array_delete", self.box, {"formula": "=1"}, "INVALID_ARGUMENT"),
                ("fixed_array_set", self.box, {"formula": "=1+"}, "INVALID_ARGUMENT"),
                ("fixed_array_set", self.box, {"formula": "1"}, "INVALID_ARGUMENT"),
                ("fixed_array_set", {"r1": 1}, {"formula": "=1"}, "INVALID_ARGUMENT"),
                ("fixed_array_set", dict(r1=1, c1=3, r2=65537, c2=3), {"formula": "=1"}, "LIMIT"),
            ):
                before = book.state(), book.read_workbook()
                with self.subTest(action=action, box=box), self.assertRaises(EngineError) as error:
                    op(book, action, **box, **args)
                self.assertEqual(error.exception.body["code"], code)
                self.assertEqual(before, (book.state(), book.read_workbook()))

    def test_first_set_upgrades_v9_and_failed_hook_rolls_back_catalog(self):
        path = self.path.with_name("first.dhwb")
        handler = self.path.with_suffix(".py")
        handler.write_text("""def on_change(context, changes):
    for change in changes:
        if change['col'] == 7:
            sid = change['sheet']
            if context.value(sid, 1, 8) != 43:
                raise ValueError('Stale dependency')
            context.set(sid, 3, 7, 1)
""")
        with closing(Workbook(path, create=True)) as book:
            op(book, "edit", cells=[dict(row=1, col=8, source="=G3+1")])
            self.assertEqual(cell(book, 1, 8)["value"], 1)
            book.handler = handler
            with self.assertRaises(EngineError) as error:
                op(book, "fixed_array_set", formula="=42", **self.box)
            self.assertIn("fixed array", str(error.exception))
            self.assertEqual(book.info()["format_version"], 9)
            self.assertFalse(book.fixed_arrays)
            self.assertEqual(cell(book, 1, 8)["value"], 1)
            book.handler = None
            op(book, "fixed_array_set", formula="=42", **self.box)
            self.assertEqual(book.info()["format_version"], 17)
            self.assertEqual(cell(book, 1, 8)["value"], 43)
        with closing(Workbook(path)) as book:
            self.assertEqual(cell(book, 3, 7)["value"], 42)
            op(book, "fixed_array_delete", **self.box)
            self.assertEqual(cell(book, 1, 8)["value"], 1)
            self.assertEqual(book.info()["format_version"], 17)

    def test_cancel_after_reservation_before_commit(self):
        path = self.path.with_name("cancel.dhwb")
        with closing(Workbook(path, create=True)) as book:
            event = threading.Event()
            def cancel(_):
                self.assertTrue(book.fixed_arrays)
                event.set()
            request = dict(action="fixed_array_set", formula="=42", expected_state=book.state(),
                           operation_id="cancel-fixed", **self.box)
            with patch.object(book, "run_hooks", side_effect=cancel), self.assertRaises(EngineError) as err:
                book.mutate(request, cancel_event=event)
            self.assertEqual(err.exception.body["code"], "CANCELLED")
            self.assertEqual(book.state(), request["expected_state"])
            self.assertFalse(book.fixed_arrays)
            self.assertEqual(book.info()["format_version"], 9)
            self.assertIsNone(cell(book, 1, 7))
            self.assertEqual(book.operation("cancel-fixed")["outcome"], "rolled_back")

    def test_exit_before_and_after_commit_recovers_an_atomic_array(self):
        path = self.path.with_name("interrupted.dhwb")
        with closing(Workbook(path, create=True)):
            pass
        script = """
import os, sys
from datahorizon.engine import Workbook
book = Workbook(sys.argv[1])
if sys.argv[2] == 'before':
    book.run_hooks = lambda operation: os._exit(71)
book.mutate(dict(action='fixed_array_set', formula='=SEQUENCE(3)', r1=1, r2=3, c1=7, c2=7,
                 operation_id='interrupted', expected_state=book.state()), on_commit=lambda: os._exit(72))
"""
        for phase, exit_code in (("before", 71), ("after", 72)):
            completed = subprocess.run([sys.executable, "-c", script, str(path), phase], timeout=15)
            self.assertEqual(completed.returncode, exit_code)
            with closing(Workbook(path)) as book:
                self.assertEqual(book.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                self.assertEqual(book.db.execute("PRAGMA foreign_key_check").fetchall(), [])
                if phase == "before":
                    self.assertEqual(book.info()["format_version"], 9)
                    self.assertFalse(book.fixed_arrays)
                    self.assertIsNone(cell(book, 1, 7))
                    self.assertFalse(book.db.execute("SELECT 1 FROM operations").fetchone())
                else:
                    self.assertEqual(book.info()["format_version"], 17)
                    self.assertEqual(book.operation("interrupted")["outcome"], "committed")
                    self.assertEqual(cell(book, 3, 7)["value"], 3)
