# SPDX-License-Identifier: GPL-3.0-only
"""How live sources follow edits that change their shape, Undo, failed commits and a new range."""

from contextlib import closing
import random
import sqlite3
import time
import unittest
from unittest import mock

from datahorizon import calculation_index, engine, live_sources
from datahorizon.engine import EngineError, Workbook
from datahorizon.names import valid_name
from test_format_v9 import mutate
from test_live_sources import SALES, SourceCase

COSTS = [["Item", "Cost", "Total"], ["a", "100", "1"], ["b", "200", "2"]]


class ShapeTests(SourceCase):
    def fresh(self):
        """Start again with a new workbook."""
        self.book.close()
        self.path.unlink()
        self.start(create=True)

    def move(self, r1, c1, r2, c2, row, col):
        return mutate(self.book, action="move", sheet="Sheet1", r1=r1, c1=c1, r2=r2, c2=c2, row=row, col=col,
                      cut_state=self.book.state())

    def structure(self, action, start, count=1):
        return mutate(self.book, action=action, sheet="Sheet1", start=start, count=count)

    def columns(self, name="Sales"):
        return [(column["name"], column["id"], column["included"]) for column in self.definition(name)["columns"]]

    # --- Losing columns ---

    def test_a_source_that_loses_every_column_keeps_the_workbook_usable(self):
        for steps in ([(1, 5)], [(1, 2), (1, 3)]):
            for kind in ("name", "table"):
                with self.subTest(steps=steps, kind=kind):
                    self.fresh()
                    mutate(self.book, action="sheet_add", name="Next")
                    self.edit(SALES)
                    if kind == "table":
                        mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Orders", r1=1, c1=1, r2=4, c2=5)
                        mutate(self.book, action="source_save", name="Sales", sheet_table="Orders")
                    else:
                        self.source()
                    kept = {column["name"]: column["id"] for column in self.definition()["columns"][2 if len(steps) > 1 else 0:]}
                    for start, count in steps:
                        self.structure("columns_delete", start, count)
                    self.assertIn("needs attention", self.reason())
                    with self.assertRaisesRegex(sqlite3.Error, "needs attention"):
                        self.outside("SELECT * FROM Sales")
                    self.book.close()
                    for options in (dict(readonly=True), dict(repair=True), {}):
                        Workbook(self.path, **options).close()
                    self.start()
                    self.edit([["x", "y"], ["1", "2"]])
                    self.move(1, 1, 2, 2, 10, 5)
                    self.structure("columns_insert", 1)
                    self.edit(SALES, 1, 1, "Next")
                    mutate(self.book, action="source_save", source="Sales", reference="Next!A1:E4")
                    self.assertIsNone(self.settled())
                    self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(165.0,)])
                    now = {column["name"]: column["id"] for column in self.definition()["columns"]}
                    self.assertEqual({name: now[name] for name in kept}, kept)
                    self.reopen()
                    mutate(self.book, action="source_delete", source="Sales")

    def test_deleting_the_only_included_column_leaves_the_rest_out(self):
        self.edit(COSTS)
        self.source(reference="Sheet1!A1:C3", exclude=["Item", "Cost"])
        self.structure("columns_delete", 3)
        self.assertIn("every column it included was deleted", self.reason())
        self.edit([["Name"]])
        self.assertIn("every column it included was deleted", self.reason())
        self.reopen()
        mutate(self.book, action="source_save", source="Sales", exclude=["Name"])
        self.assertEqual(self.outside("SELECT * FROM Sales"), [(2, 100, 0), (3, 200, 0)])

    def test_deleting_the_header_row_needs_attention(self):
        self.edit([["Total"], ["10"], ["20"], ["30"]])
        before = self.source(reference="Sheet1!A1:A4")["columns"]
        self.structure("rows_delete", 1)
        self.assertIn("the row with its column names was deleted", self.reason())
        self.refuses("SOURCE_TARGET", action="source_save", source="Sales", name="Renamed")
        self.reopen()
        self.structure("rows_insert", 1)
        self.edit([["Total"]])
        self.assertIn("was deleted", self.reason())
        mutate(self.book, action="source_save", source="Sales", reference="Sheet1!A1:A4")
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(60,)])
        self.assertEqual(self.definition()["columns"][0]["id"], before[0]["id"])
        self.structure("rows_delete", 1, 4)
        self.assertIn("no longer refers to a range", self.reason())

    # --- Undo ---

    def test_undo_and_redo_of_a_cut_restore_the_definition(self):
        for kind in ("name", "table", "headerless table"):
            for row, col in ((1, 2), (1, 9), (6, 1), (6, 2)):
                with self.subTest(kind=kind, row=row, col=col):
                    self.fresh()
                    self.edit(COSTS)
                    if kind == "name":
                        self.source(reference="Sheet1!A1:C3", exclude=["Cost"])
                    else:
                        mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Costs", r1=1, c1=1, r2=3, c2=3,
                               header_row=kind == "table")
                        mutate(self.book, action="source_save", name="Sales", sheet_table="Costs",
                               exclude=["Cost" if kind == "table" else "Column2"])
                    states = [(self.definition(), self.outside("SELECT * FROM Sales"))]
                    columns = self.columns()
                    self.move(1, 1, 3, 3, row, col)
                    self.assertEqual(self.columns(), columns)
                    states.append((self.definition(), self.outside("SELECT * FROM Sales")))
                    self.assertEqual([line[1:] for line in states[1][1]], [line[1:] for line in states[0][1]])
                    for action, state in (("undo", 0), ("redo", 1), ("undo", 0)):
                        mutate(self.book, action=action)
                        self.assertEqual((self.definition(), self.outside("SELECT * FROM Sales")), states[state])

    def test_undo_restores_a_deleted_sheet_table_and_its_source(self):
        self.edit(COSTS)
        table = mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Costs", r1=1, c1=1, r2=3, c2=3)["table_id"]
        mutate(self.book, action="source_save", name="Sales", sheet_table="Costs", exclude=["Cost"])
        before = self.definition()
        mutate(self.book, action="sheet_table_delete", sheet="Sheet1", table_id=table)
        self.assertIn("its table was deleted", self.reason())
        mutate(self.book, action="undo")
        self.assertEqual(self.definition(), before)
        self.assertEqual(self.outside("SELECT * FROM Sales"), [(2, "a", 1, 0), (3, "b", 2, 0)])

    def test_random_edits_undo_and_reopening_keep_every_column(self):
        """Compare the SQL rows with the grid, and each column identity with a mark that moves with the column."""
        for seed in range(6):
            with self.subTest(seed=seed):
                self.fresh()
                self.random_shapes(random.Random(seed), 40, ("name", "table")[seed % 2])

    def random_shapes(self, rnd, steps, kind):
        mark = iter(range(100, 10_000))
        self.edit([["A", "B", "C", "D"], [f"m{next(mark)}" for _ in range(4)], ["1", "2", "3", "=A3+1"], ["5", "6", "7", "=1/0"]], 3, 3)
        if kind == "table":
            mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Grid", r1=3, c1=3, r2=6, c2=6)
            mutate(self.book, action="source_save", name="Sales", sheet_table="Grid", exclude=["B"])
        else:
            self.source(reference="Sheet1!C3:F6", exclude=["B"])
        known, history = {}, {}
        done = 0
        for _ in range(steps):
            place = self.definition()
            left, right = min(c["col"] for c in place["columns"]), max(c["col"] for c in place["columns"])
            top, bottom = place["row1"] - 1, place["row2"]
            action = rnd.choice(["value", "header", "undo", "undo", "redo", "move", "move", "rows_insert", "rows_delete",
                                 "columns_insert", "columns_delete", "reopen"])
            try:
                if action == "value":
                    self.edit([[rnd.choice(["", "4", "word", "#N/A", "=1+1", "'9"])]], rnd.randint(top + 2, max(bottom, top + 2)), rnd.randint(left, right))
                elif action == "header":
                    self.edit([[f"H{next(mark)}"]], top, rnd.randint(left, right))
                elif action == "move":
                    self.move(top, left, bottom, right, rnd.randint(1, 8), rnd.randint(1, 8))
                elif action == "reopen":
                    self.reopen()
                elif action in ("undo", "redo"):
                    mutate(self.book, action=action)
                elif action.startswith("rows"):
                    # The row with the marks stays.
                    self.structure(action, rnd.choice([row for row in range(1, bottom + 2) if row not in (top, top + 1) or action == "rows_insert" and row == top]))
                elif action == "columns_insert":
                    at = rnd.randint(1, right + 1)
                    self.structure(action, at)
                    if left < at <= right:
                        self.edit([[f"m{next(mark)}"]], self.definition()["row1"], at)
                        mutate(self.book, action="sheet_add", name=f"S{next(mark)}")  # Clears the history, so that Undo keeps the mark.
                elif right > left:
                    self.structure(action, rnd.randint(1, right))
            except EngineError as error:
                self.assertIn(error.body["code"], ("NO_HISTORY", "REFERENCE_TRANSFORM_UNAVAILABLE", "TABLE_HEADER_CHANGE"), str(error))
                continue
            done += 1
            after = self.definition()
            if after["problem"]:
                self.assertIn("every column it included was deleted", after["problem"])
                return
            cells = {(cell["row"], cell["col"]): cell for cell in self.book.read("Sheet1", dict(
                r1=1, c1=1, r2=after["row2"] + 1, c2=max(column["col"] for column in after["columns"])))["cells"]}

            def shown(row, col):
                cell = cells.get((row, col), {})
                return None if cell.get("error") or cell.get("calculation") == "error" else cell.get("value")
            for column in after["columns"]:
                label = shown(after["row1"], column["col"])
                self.assertEqual(known.setdefault(column["id"], (label, column["included"])), (label, column["included"]), action)
            self.assertEqual(len({known[column["id"]][0] for column in after["columns"]}), len(after["columns"]))
            included = [column for column in after["columns"] if column["included"]]
            self.settled()
            names = ",".join('"' + column["name"] + '"' for column in included)
            read = {row[0]: list(row[1:]) for row in self.outside(f"SELECT _row,{names} FROM Sales")}
            for row in range(after["row1"], after["row2"] + 1):
                want = [shown(row, column["col"]) for column in included]
                self.assertEqual([value or None for value in read.pop(row, [None] * len(want))], [value or None for value in want], (action, row))
            self.assertEqual(read, {}, action)
            # The same revision content must come back with the same definition.
            key = repr(sorted((place, cell.get("source")) for place, cell in cells.items() if cell.get("source")))
            if action in ("undo", "redo") and key in history:
                self.assertEqual({k: v for k, v in after.items()}, history[key], action)
            history[key] = after
        self.assertGreater(done, steps // 3)

    # --- Commits that fail ---

    def test_a_commit_that_fails_changes_nothing_that_is_remembered(self):
        """An outside reader that holds the file makes COMMIT fail, after the new state was worked out."""
        self.edit([["Item", "Qty", "Total"], ["Bolts", "10", "5"], ["Gears", "4", "=B3*10"], ["Nuts", "1", ""]])
        self.source(reference="Sheet1!A1:C4")
        self.edit([["Total"], [""], ["7"]], 1, 8)
        self.edit([["=SEQUENCE(1,2)"]], 2, 7)
        self.source("Spilled", "Sheet1!H1:H3")
        mutate(self.book, action="sheet_add", name="Inputs")
        self.edit([["Plain"], ["1"]], sheet="Inputs")
        self.source("Literal", "Inputs!A1:A2")
        self.assertIsNone(self.settled())
        self.assertIn("filled by the formula in G2", self.settled("Spilled"))
        for loaded in (True, False):
            for request in (dict(action="rows_delete", sheet="Sheet1", start=3, count=1),
                            dict(action="edit", sheet="Sheet1", cells=[dict(row=2, col=7, clear=True)]),
                            dict(action="edit", sheet="Sheet1", cells=[dict(row=3, col=3, source="40")]),
                            dict(action="name_save", name="Other", reference="Sheet1!A1:B2")):
                with self.subTest(loaded=loaded, request=request["action"]):
                    # Nothing recalculates or publishes while this thread holds the workbook, so the test decides the order.
                    with self.book.lock, mock.patch.object(live_sources, "settle", return_value=False):
                        if not loaded:  # As after a structural edit, before the next read.
                            self.book._spill_candidates, self.book._spill_candidates_loaded = {}, False
                            self.book._source_formulas, self.book._total_formulas = {}, None
                        caches = {name: getattr(self.book, name) for name in engine.COMMITTED_CACHES}
                        with closing(sqlite3.connect(self.path, isolation_level=None)) as reader:
                            reader.execute("BEGIN")
                            reader.execute("SELECT count(*) FROM cells").fetchone()
                            with self.assertRaises(EngineError) as caught:
                                mutate(self.book, **request)
                            self.assertEqual(caught.exception.body["code"], "OUTCOME_UNKNOWN")
                        self.assertEqual({name: getattr(self.book, name) for name in caches}, caches)
                        self.edit([["11"]], 3, 2)
                        self.edit([["8"]], 3, 8)
                        for name in ("Sales", "Spilled"):
                            with self.assertRaisesRegex(sqlite3.Error, f"recalculating {name}"):
                                self.outside(f"SELECT sum(Total) FROM {name}")
                        self.assertEqual(self.outside("SELECT Plain FROM Literal"), [(1,)])
                    self.book.worker.wake()
                    self.assertIsNone(self.settled())
                    self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(115,)])
                    self.assertIn("filled by the formula in G2", self.settled("Spilled"))

    def test_an_operation_that_times_out_after_its_changes_keeps_the_caches(self):
        self.edit([["Qty", "Total"], ["4", "=A2*10"]])
        self.source(reference="Sheet1!A1:B2")
        self.settled()
        finalize = live_sources.finalize

        def late(book, **options):
            finalize(book, **options)
            raise EngineError("TIMEOUT", "Operation exceeded its time budget")
        with mock.patch.object(live_sources, "finalize", late):
            self.refuses("TIMEOUT", action="edit", sheet="Sheet1", cells=[dict(row=2, col=2, source="1")])
            self.refuses("TIMEOUT", action="columns_delete", sheet="Sheet1", start=2, count=1)
        with mock.patch.object(live_sources, "settle", return_value=False):
            self.edit([["5"]], 2, 1)
            with self.assertRaisesRegex(sqlite3.Error, "recalculating Sales"):
                self.outside("SELECT sum(Total) FROM Sales")

    # --- A new range ---

    def test_a_source_moves_to_a_new_range_under_its_own_name(self):
        self.edit(SALES)
        self.edit([["=ROWS(Sales)"]], 1, 9)
        first = self.source(reference="Sheet1!A1:E3", exclude=["Price"])
        before = {name: identity for name, identity, _ in self.columns()}
        again = mutate(self.book, action="source_save", source="Sales", reference="Sheet1!A1:E4")
        self.assertEqual((again["source_id"], again["name_id"]), (first["source_id"], first["name_id"]))
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT * FROM Sales LIMIT 1"), [(2, 101, "Bolts", 10, 25.0, 0)])
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(165.0,)])
        self.book.wait_for_calculation(timeout=30)
        self.assertEqual(self.book.read("Sheet1", dict(r1=1, c1=9, r2=1, c2=9))["cells"][0]["value"], 4)
        # The columns are the same ones where the names match, also in another order.
        self.edit([["Total", "Price", "Item"], ["1", "2", "Bolts"]], 20, 3)
        mutate(self.book, action="source_save", source="Sales", reference="Sheet1!C20:E21")
        self.assertEqual(self.columns(), [("Total", before["Total"], True), ("Price", before["Price"], False), ("Item", before["Item"], True)])
        mutate(self.book, action="source_save", source="Sales", reference="Sheet1!C20:E21", exclude=[])
        self.assertEqual(self.outside("SELECT * FROM Sales"), [(21, 1, 2, "Bolts", 0)])
        # A new SQL name keeps the defined name that the source created.
        mutate(self.book, action="source_save", source="Sales", name="Parts", reference="Sheet1!A1:E4")
        self.assertEqual([item["name"] for item in self.names()], ["Sales"])

    def test_the_range_can_be_replaced_after_its_rows_were_deleted(self):
        self.edit(SALES)
        self.edit([["Total"], ["7"]], 20, 1)
        self.source()
        self.structure("rows_delete", 1, 4)
        self.assertIn("needs attention", self.reason())
        mutate(self.book, action="source_save", source="Sales", reference="Sheet1!A16:A17")
        self.assertEqual(self.outside("SELECT Total FROM Sales"), [(7,)])
        self.reopen()

    def test_a_removed_source_can_be_created_again(self):
        self.edit(SALES)
        name = self.source()["name_id"]
        mutate(self.book, action="source_delete", source="Sales")
        self.assertEqual(self.source()["name_id"], name)
        mutate(self.book, action="source_delete", source="Sales")
        with self.assertRaisesRegex(EngineError, "Sales already refers to 'Sheet1'!A1:E4"):
            self.source(reference="Sheet1!A1:E3")
        self.structure("rows_delete", 1, 4)
        self.edit([["Total"], ["7"]])
        with self.assertRaisesRegex(EngineError, "Sales has lost its range. Give it a range, delete it or choose another"):
            self.source(reference="Sheet1!A1:A2")
        mutate(self.book, action="name_delete", name_id=name)
        self.source(reference="Sheet1!A1:A2")
        self.assertEqual(self.outside("SELECT Total FROM Sales"), [(7,)])

    def test_a_name_that_someone_else_made_is_not_moved(self):
        self.edit(SALES)
        figures = mutate(self.book, action="name_save", name="Figures", reference="Sheet1!A1:E4")["name_id"]
        mutate(self.book, action="source_save", name="Sales", defined_name="Figures")
        moved = mutate(self.book, action="source_save", source="Sales", reference="Sheet1!A1:E3")
        self.assertNotEqual(moved["name_id"], figures)
        self.assertEqual({item["name"]: item["row2"] for item in self.names()}, {"Figures": 4, "Sales": 3})

    def test_a_name_that_someone_else_made_is_not_moved_when_it_has_the_sql_name(self):
        """Whether the source was given that name or found it on the same range."""
        for choice in (dict(defined_name="Sales"), dict(reference="Sheet1!A1:A3")):
            with self.subTest(**choice):
                self.fresh()
                self.edit([["Total"], ["10"], ["20"], ["99"]])
                self.edit([["=SUM(Sales)"]], 1, 8)
                mutate(self.book, action="name_save", name="Sales", reference="Sheet1!A1:A3")
                before = self.names()
                mutate(self.book, action="source_save", name="Sales", **choice)
                self.refuses("NAME_DUPLICATE", action="source_save", source="Sales", reference="Sheet1!A1:A4")
                self.reopen()
                self.refuses("NAME_DUPLICATE", action="source_save", source="Sales", reference="Sheet1!A1:A4")
                self.assertEqual(self.names(), before)
                self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(30,)])
                # What the message suggests works: another SQL name, or a new range for the name.
                mutate(self.book, action="source_save", source="Sales", name="Parts", reference="Sheet1!A1:A4")
                self.assertEqual({item["name"]: item["row2"] for item in self.names()}, {"Sales": 3, "Parts": 4})
                self.assertEqual(self.outside("SELECT sum(Total) FROM Parts"), [(129,)])

    def test_the_name_a_source_created_moves_after_the_source_or_the_name_was_renamed(self):
        self.edit(SALES)
        name = self.source()["name_id"]
        mutate(self.book, action="source_save", source="Sales", name="Parts")
        mutate(self.book, action="source_save", source="Parts", reference="Sheet1!A1:E3")
        self.assertEqual([(item["id"], item["name"], item["row2"]) for item in self.names()], [(name, "Sales", 3)])
        mutate(self.book, action="name_save", name_id=name, name="Figures")
        mutate(self.book, action="name_save", name="Parts", reference="Sheet1!A1:B2")
        mutate(self.book, action="source_save", source="Parts", reference="Sheet1!A1:E4")
        self.assertEqual({item["name"]: item["row2"] for item in self.names()}, {"Figures": 4, "Parts": 2})
        self.assertEqual(self.settled("Parts"), None)
        # A name that the source did not create stays, also when the source once created another one.
        mutate(self.book, action="source_save", source="Parts", defined_name="Parts")
        self.refuses("NAME_DUPLICATE", action="source_save", source="Parts", reference="Sheet1!A1:E3")
        self.assertEqual({item["name"]: item["row2"] for item in self.names()}, {"Figures": 4, "Parts": 2})

    def test_another_source_on_a_moved_name_is_reported(self):
        self.edit([["Total", "Cost"], ["10", "1"], ["20", "2"]])
        self.source(reference="Sheet1!A1:A3")
        mutate(self.book, action="source_save", name="Copy", defined_name="Sales")
        same = mutate(self.book, action="source_save", source="Sales", reference="Sheet1!A1:A3")
        self.assertNotIn("source_notices", same)
        moved = mutate(self.book, action="source_save", source="Sales", reference="Sheet1!B1:B3")
        self.assertEqual(moved["source_notices"], ["Copy reads the new range too, because it uses the same defined name"])
        self.assertEqual(self.outside("SELECT sum(Cost) FROM Copy"), [(3,)])

    def test_a_column_stays_left_out_when_the_columns_change_places(self):
        self.edit([["Item", "Salary", "Qty"], ["a", "900", "1"], ["b", "800", "2"]])
        self.source(reference="Sheet1!A1:C3", exclude=["Salary"])
        before = {column["name"]: column["id"] for column in self.definition()["columns"]}
        for header in (["Qty", "Item", "Salary"], ["Salary", "Qty", "Item"], ["Item", "Salary", "Qty"]):
            self.edit([header])
            self.assertEqual({column["name"]: column["id"] for column in self.definition()["columns"]}, before)
            self.assertEqual([column["name"] for column in self.definition()["columns"] if not column["included"]], ["Salary"])
        for header in (["Item", "Pay", "Qty"], ["Item", "Item", "Qty"], ["Item", "", "Qty"]):  # A new name does not show it either.
            self.edit([header])
            self.assertEqual([column["col"] for column in self.definition()["columns"] if not column["included"]], [2])
        self.edit([["Salary", "Total", "Qty"]])  # Total has the place of the column that was left out before.
        self.assertEqual([(column["name"], column["included"]) for column in self.definition()["columns"]], [("Salary", True), ("Total", False), ("Qty", True)])
        mutate(self.book, action="undo")
        self.assertEqual([column["col"] for column in self.definition()["columns"] if not column["included"]], [2])

    def test_a_new_range_for_the_name_repairs_a_source_without_its_header_row(self):
        self.edit([["Item", "Total"], ["a", "10"], ["b", "20"]])
        name = self.source(reference="Sheet1!A1:B3", exclude=["Item"])["name_id"]
        before = self.columns()
        self.structure("rows_delete", 1)
        self.assertIn("give its defined name another range", self.reason())
        self.structure("rows_insert", 1)
        self.edit([["Item", "Total"]])
        # Only a new range says that its first row holds the column names.
        for request in (dict(name="Figures"), dict(name="Figures", reference="Sheet1!A2:B3"), dict(name="Figures", comment="Checked")):
            mutate(self.book, action="name_save", name_id=name, **request)
            self.assertIn("was deleted", self.reason())
        self.reopen()
        mutate(self.book, action="name_save", name_id=name, name="Figures", reference="Sheet1!A1:B3")
        self.assertIsNone(self.reason())
        self.assertEqual(self.columns(), before)
        self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(30,)])
        self.reopen()

    # --- Names and limits ---

    def test_a_full_source_leaves_the_new_column_out(self):
        self.edit([[f"c{col}" for col in range(1, 255)], ["1"] * 254])
        self.source("Wide", "Sheet1!A1:IT2")
        notices = self.structure("columns_insert", 3)["source_notices"]
        self.assertEqual(notices, ["Wide: column Column3 was left out because the source is full"])
        self.assertEqual([name for name, _, kept in self.columns("Wide") if not kept], ["Column3"])

    def test_a_long_header_does_not_push_out_other_columns(self):
        self.edit([[f"{col:03}" + "\u3042" * 84 for col in range(254)], ["1"] * 254])  # 64,770 of 65,536 bytes.
        self.source("Wide", "Sheet1!A1:IT2")
        longer = "\u3042" * 255
        self.assertNotIn("source_notices", self.edit([["1" + longer[:-1]]], 1, 1))
        second = dict(action="edit", sheet="Sheet1", cells=[dict(row=1, col=2, source="2" + longer[:-1], kind="auto")])
        asked, = self.review(**second)["sources"]
        self.assertEqual((asked["name"], asked["fixes"], asked["status"]), ("Wide", ["leave_out"], "needs_fix"))
        self.assertIn("Shorten it, or leave the column out", asked["problem"])
        self.assertEqual(len(self.answer([dict(source=asked["source"], action="leave_out")], **second)["source_notices"]), 1)
        self.assertEqual([name[0] for name, _, kept in self.columns("Wide") if not kept], ["2"])
        mutate(self.book, action="undo")
        self.assertEqual([kept for _, _, kept in self.columns("Wide")], [True] * 254)

    def test_headers_keep_their_text(self):
        self.edit([["Unit\nPrice", " a\t b ", "Two  spaces", '="Q"&1', "x" * 300, "'7"], ["1"] * 6])
        self.source(reference="Sheet1!A1:F2")
        self.assertEqual([name for name, _, _ in self.columns()], ["Unit Price", "a b", "Two  spaces", '="Q"&1', "x" * 255, "7"])
        self.assertEqual(self.outside('SELECT "Unit Price" FROM Sales'), [(1,)])
        self.reopen()

    def test_every_sql_name_works_for_a_range(self):
        self.edit(SALES)
        for title in ("Q1", "A1", "TRUE", "R1C1", "Sum", "Select"):
            with self.subTest(title=title):
                self.source(title)
                self.assertIsNone(self.settled(title))
                self.assertEqual(self.outside(f'SELECT sum(Total) FROM "{title}"'), [(165.0,)])
                mutate(self.book, action="source_save", source=title, reference="Sheet1!A1:E3")
                mutate(self.book, action="source_save", source=title, reference="Sheet1!A1:E4")
        self.assertEqual({item["name"] for item in self.names()}, {"Q1_", "A1_", "TRUE_", "R1C1_", "Sum_", "Select"})

    # --- Cost and storage limits ---

    def test_many_sources_share_one_scan(self):
        """An operation may take 5 seconds, so its scans must not grow with the number of sources."""
        self.edit([["A", "B"], *([["1", "2"]] * 50)])
        for number in range(6):
            self.source(f"S{number}", f"Sheet1!A1:B{number + 40}")
        statements = []

        def scans(**request):
            with self.book.lock, mock.patch.object(live_sources, "settle", return_value=False):
                self.book.db.set_trace_callback(statements.append)
                try:
                    statements.clear()
                    mutate(self.book, **request)
                    return sum("FROM main.cells" in sql and "=*" in sql for sql in statements)
                finally:
                    self.book.db.set_trace_callback(None)
        def know_arrays():
            """Calculation does this once after an edit, without the lock."""
            with self.book.lock:
                self.book._reload_spill_candidates()
        know_arrays()
        self.assertEqual(scans(action="sheet_add", name="More"), 0)
        # These edits do not tell what became an array, so one pass looks for arrays that start in reach.
        self.assertEqual(scans(action="sheet_rename", sheet="More", name="Rest"), 1)
        self.assertEqual(scans(action="rows_insert", sheet="Rest", start=1, count=1), 1)
        self.assertEqual(scans(action="name_save", name="Other", reference="Sheet1!A1:B2"), 1)
        # One more pass looks for formulas in sources that moved.
        self.assertEqual(scans(action="rows_insert", sheet="Sheet1", start=3, count=1), 2)
        self.assertEqual(scans(action="source_save", name="Last", reference="Sheet1!A1:B9"), 2)
        # The next edit does not look again, although calculation has not found the arrays of the workbook yet.
        self.assertFalse(self.book._spill_candidates_loaded)
        for value in ("7", "=1+1", "7"):
            self.assertEqual(scans(action="edit", sheet="Sheet1", cells=[dict(row=1, col=9, source=value)]), 0)
        know_arrays()
        self.assertEqual(scans(action="edit", sheet="Sheet1", cells=[dict(row=2, col=1, source="7")]), 0)
        # Idle calculation holds the workbook too, so it must not scan sources that no formula can change.
        with self.book.lock:
            know_arrays()
            self.book.db.set_trace_callback(statements.append)
            statements.clear()
            self.assertTrue(live_sources.settle(self.book))
            self.book.db.set_trace_callback(None)
        self.assertEqual([sql for sql in statements if "FROM main.cells" in sql or "FROM cells" in sql], [])

    def test_edits_do_not_look_at_every_formula_in_the_workbook(self):
        """An operation may take 5 seconds. Looking at every formula of a large workbook takes longer."""
        mutate(self.book, action="sheet_add", name="Model")
        self.edit([["A", "B"], ["1", "2"], ["3", "4"]], 5, 1)
        self.source(reference="Sheet1!A5:B7")
        formulas = [["=SUM(Z1:Z3)*2", "=ROUND(Z1,2)"]] * 500
        self.edit(formulas, sheet="Model")
        self.edit(formulas, 8, 1)  # Below the source.
        self.edit(formulas, 1, 3)  # Beside it.

        def looked_at(count, closed):
            """Make edits of every kind and check how many formulas each one looks at, and what it says of the source."""
            for request in (dict(action="name_save", name="Other", reference="Sheet1!A1:B2"),
                            dict(action="edit", sheet="Sheet1", cells=[dict(row=6, col=1, source="7")]),
                            dict(action="auto_filter_set", sheet="Model", r1=1, c1=9, r2=3, c2=9),
                            dict(action="sheet_table_save", sheet="Model", name="Grid", r1=1, c1=11, r2=3, c2=12),
                            dict(action="undo"), dict(action="redo"), dict(action="undo"),
                            dict(action="source_save", name="Second", reference="Sheet1!A5:B6"),
                            dict(action="source_delete", source="Second"),
                            dict(action="sheet_rename", sheet="Model", name="Model2"),
                            dict(action="sheet_rename", sheet="Model2", name="Model"),
                            dict(action="auto_filter_clear", sheet="Model"),
                            dict(action="name_delete", name_id=None)):
                if request["action"] == "name_delete":
                    request["name_id"] = next(item["id"] for item in self.names() if item["name"] == "Other")
                with self.subTest(request=request["action"]), \
                        mock.patch.object(engine, "_source_may_spill", wraps=engine._source_may_spill) as parsed, \
                        mock.patch.object(engine, "scan_spill_candidates", wraps=engine.scan_spill_candidates) as scanned:
                    mutate(self.book, **request)
                    self.assertLessEqual(parsed.call_count, count)
                    self.assertEqual(scanned.call_count, 0)
                    self.assertEqual(self.reason() is not None, closed)
        self.book.close()
        self.book = Workbook(self.path)  # Without background calculation, which looks at every formula without the lock.
        looked_at(4, False)  # The one-cell edit looks at its own cell.
        # Formulas above and to the left can reach it. After a certain effort the source closes without looking further.
        self.edit([["=SUM(Z1:Z3)*2", "=Z1*2"]] * 4)
        looked_at(8, False)
        with mock.patch.object(live_sources, "MAX_EFFORT", 60):
            looked_at(4, True)
        self.reopen()
        self.assertIsNone(self.settled())

    def test_an_array_that_only_a_name_or_table_creates_closes_the_source(self):
        """Such an edit lists no cell. The formula may be plain text in every other way."""
        for formula in ("=Wide", "=Wide*2", "=A0", "=a_1", "=q", "=ABS(q)"):
            with self.subTest(formula=formula):
                self.fresh()
                self.edit([["A", "B"], ["", "2"], ["3", "4"]], 1, 5)
                self.source(reference="Sheet1!E1:F3")
                name = "q" if formula.startswith("=ABS") else formula[1:].partition("*")[0]
                identity = mutate(self.book, action="name_save", name=name, reference="Sheet1!A1")["name_id"]
                self.edit([[formula]], 2, 4)
                self.assertIsNone(self.settled())
                with mock.patch.object(live_sources, "settle", return_value=False):
                    mutate(self.book, action="name_save", name_id=identity, name=name, reference="Sheet1!A1:B1")
                    self.assertIn("recalculating", self.reason())
                    mutate(self.book, action="name_save", name_id=identity, name=name, reference="Sheet1!A1")
                    self.assertIsNone(self.reason())

    def test_a_fixed_array_with_a_plain_formula_closes_the_source(self):
        for sheet, row, col, closed in (("Sheet1", 6, 1, False), ("Sheet1", 1, 7, False), ("Next", 1, 1, False), ("Sheet1", 5, 4, True)):
            with self.subTest(sheet=sheet, row=row, col=col):
                self.fresh()
                mutate(self.book, action="sheet_add", name="Next")
                self.edit([["A", "B"], ["1", "2"], ["3", ""], ["5", "6"], ["", "8"]], 1, 5)
                self.source(reference="Sheet1!E1:F5")
                self.assertIsNone(self.settled())
                area = dict(sheet=sheet, r1=row, c1=col, r2=row, c2=col + 1)
                with mock.patch.object(live_sources, "settle", return_value=False):
                    for action in (dict(action="fixed_array_set", formula="=1+1"), dict(action="name_save", name="Other", reference="Sheet1!A1")):
                        mutate(self.book, **action, **(area if "formula" in action else {}))
                        self.assertEqual(self.reason() is not None, closed)

    def test_edits_before_the_arrays_are_known_again_close_the_source(self):
        """After such an edit the workbook does not know its arrays until calculation has found them."""
        self.edit([["A", "B"], ["", ""], ["3", "4"]], 1, 5)
        self.source(reference="Sheet1!E1:F3")
        self.assertIsNone(self.settled())
        with self.book.lock, mock.patch.object(live_sources, "settle", return_value=False):
            mutate(self.book, action="name_save", name="Other", reference="Sheet1!A1")
            self.edit([["5"]], 3, 6)
            self.assertIsNone(self.reason())
            self.edit([["=SEQUENCE(1,2)"]], 2, 9)
            self.assertIsNone(self.reason())
            self.edit([["=SEQUENCE(1,3)"]], 2, 4)
            self.assertIn("recalculating", self.reason())
            self.edit([["6"]], 3, 6)
            self.assertIn("recalculating", self.reason())
        self.book.worker.wake()
        self.assertIn("filled by the formula in D2", self.settled())

    def test_a_plain_formula_is_one_that_cannot_spill(self):
        rnd = random.Random(1)
        parts = ["A1", "$B$2", "AB12", "XFD1", "XYZ1", "A0", "A12345678", "A1048576", "q", "_a", "a.b", "A1.b", "A1_", "\\x", "Wide", "Wide2",
                 "SUM(", "SEQUENCE(", "(", ")", "{1,2}", "#", "#REF!", "[", "]", ":", ",", " ", "+", "*", "&", "=", '"text"', "1", "2.5", "1E5",
                 "Sheet1!", "'My sheet'!", "TRUE", "\n", "\u00e9", "%"]
        names = frozenset(part.lower() for part in parts if valid_name(part))
        plain = 0
        for _ in range(20_000):
            text = "=" + "".join(rnd.choice(parts) for _ in range(rnd.randint(1, 4)))
            if engine._PLAIN_FORMULA_RE.match(text):
                plain += 1
                with mock.patch.object(engine, "_PLAIN_FORMULA_RE", engine.re.compile(r"(?!)")):
                    self.assertFalse(engine._source_may_spill(text, spill_names=names, has_tables=True), text)
        self.assertGreater(plain, 1000)

    def test_formulas_in_excluded_columns_and_beside_the_source_do_not_close_it(self):
        self.edit([["A", "B", "C"], *([["1", "=1+1", "2"]] * 4)])
        self.source("Left", "Sheet1!A1:B5", exclude=["B"])
        self.source("Both", "Sheet1!A1:C5", exclude=["B"])
        self.source("Whole", "Sheet1!A1:C5")
        with mock.patch.object(live_sources, "settle", return_value=False):
            self.structure("rows_insert", 3)
            self.assertEqual([self.reason(name) is None for name in ("Left", "Both", "Whole")], [True, True, False])
            self.edit([["=2+2"]], 2, 1)
            self.assertEqual([self.reason(name) is None for name in ("Left", "Both", "Whole")], [False, False, False])

    def test_a_growing_table_notices_formulas_in_its_new_rows(self):
        self.edit([["A", "B"], ["1", "2"], ["3", "4"], ["5", "=A4*2"], ["7", "8"]])
        table = dict(action="sheet_table_save", sheet="Sheet1", name="Grid", r1=1, c1=1, c2=2)
        identity = mutate(self.book, **table, r2=2)["table_id"]
        mutate(self.book, action="source_save", name="Sales", sheet_table="Grid")
        with mock.patch.object(live_sources, "settle", return_value=False):
            for last, closed in ((3, False), (4, True), (5, True)):
                mutate(self.book, **table, table_id=identity, r2=last)
                self.assertEqual(self.reason() is not None, closed, last)
        self.book.worker.wake()
        self.assertIsNone(self.settled())
        self.assertEqual(self.outside("SELECT sum(B) FROM Sales"), [(24,)])

    def test_formulas_beyond_the_storage_limit_give_a_lasting_reason(self):
        with mock.patch.object(engine, "STORED_FORMULA_LIMIT", 5), mock.patch.object(calculation_index, "STORED_FORMULA_LIMIT", 5):
            self.edit([["Total"], *([f"={row}+1"] for row in range(20))])
            self.source(reference="Sheet1!A1:A21")
            self.assertIn("at most 5 formulas", self.settled())
            with self.assertRaisesRegex(sqlite3.Error, "needs formula results that are not stored in the file"):
                self.outside("SELECT sum(Total) FROM Sales")
            self.edit([[str(row)] for row in range(18)], 2)
            self.assertIsNone(self.settled())
            self.assertEqual(self.outside("SELECT sum(Total) FROM Sales"), [(sum(range(18)) + 19 + 20,)])


if __name__ == "__main__":
    unittest.main()
