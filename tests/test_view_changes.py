# SPDX-License-Identifier: GPL-3.0-only
"""Every edit in section 5.2 of the live views design, through REST: what adjusts, what is followed, and what asks first.

After each step an outside sqlite3 connection reads the views.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from datahorizon.client import APIError, LocalService

SALES = [["Code", "Region", "Qty", "Total", "Note"], ["c1", "West", "2", "=C2*5", "x"], ["c2", "East", "3", "=C3*5", "y"],
         ["c1", "West", "4", "=C4*5", ""]]
PEOPLE = [["Code", "Name"], ["c1", "Ann"], ["c2", "Bo"]]
BY_REGION = "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region -- by place"
ROWS = [("East", 15), ("West", 30)]


class ViewRestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "views.dhwb"
        self.start(create=True)
        self.addCleanup(lambda: self.service.__exit__(None, None, None))
        self.fill()

    def start(self, **options):
        self.service = LocalService()
        self.client = self.service.__enter__()
        self.book = self.client.open(self.path, **options)

    def fill(self):
        """Two sources on Sheet1, two views on them, and one view on both views' data."""
        self.edit(SALES)
        self.edit(PEOPLE, 1, 8)
        self.book.save_source("Sales", "Sheet1!A1:E4")
        self.book.save_source("People", "Sheet1!H1:I3")
        self.book.save_view("ByRegion", BY_REGION)
        self.book.save_view("Lines", "SELECT Code, Region, Qty FROM Sales")
        self.book.save_view("Best", "SELECT Region FROM ByRegion ORDER BY Total DESC LIMIT 1")
        self.book.save_view("Joined", "SELECT Name, sum(Qty) AS Qty FROM Sales JOIN People USING (Code) GROUP BY Name")

    def edit(self, rows, row=1, col=1, sheet="Sheet1", **options):
        return self.book.apply("edit", sheet, cells=self.cells(rows, row, col), **options)

    def cells(self, rows, row=1, col=1):
        return [dict(row=row + r, col=col + c, source=source, kind="auto") for r, line in enumerate(rows) for c, source in enumerate(line)]

    def outside(self, sql):
        """Read as another program does. While DataHorizon calculates it must refuse, never answer something else."""
        deadline = time.monotonic() + 30
        while True:
            try:
                with closing(sqlite3.connect(self.path)) as db:
                    return db.execute(sql).fetchall()
            except sqlite3.OperationalError as error:
                self.assertRegex(str(error), "recalculating|locked")
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.02)

    def sql(self, name):
        self.book.refresh()
        return self.book.view_definition(name)["sql"]

    def everything(self):
        """Return all that Undo has to restore, as another program sees it."""
        with closing(sqlite3.connect(self.path)) as db:
            return [db.execute(f"SELECT * FROM {table} ORDER BY 1,2,3").fetchall() for table in ("sheets", "cells", "dh_objects", "dh_relational",
                                                                                               "dh_cell_attachments")] + [
                db.execute("SELECT name,sql FROM sqlite_schema WHERE type='view' ORDER BY 1").fetchall()]

    def asks(self, action, sheet="Sheet1", **arguments):
        """Submit an edit that must ask for fixes, check that nothing changed, and return its review."""
        before = self.everything()
        with self.assertRaises(APIError) as caught:
            self.book.apply(action, sheet, **arguments)
        body = caught.exception.body
        self.assertEqual((caught.exception.status, body["code"], body["outcome"]), (409, "VIEW_REVIEW_REQUIRED", "rejected"), body["message"])
        self.assertEqual(self.everything(), before)
        self.book.refresh()
        review = body["review"]
        self.assertFalse(review["complete"])
        return review

    def problems(self, review):
        return {view["name"]: (view["status"], view.get("problem"), view.get("fixes")) for view in review["views"]}

    def goes_through(self, action, sheet="Sheet1", rows=ROWS, **arguments):
        """Submit an edit that needs no fix, undo it, redo it, and leave it done."""
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.book.refresh()
        before = self.everything()
        receipt = self.book.apply(action, sheet, **arguments)
        after = self.everything()
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), rows)
        self.book.refresh()
        self.book.apply("undo")
        self.assertEqual(self.everything(), before)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.book.refresh()
        self.book.apply("redo")
        self.assertEqual(self.everything(), after)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), rows)
        self.book.refresh()
        return receipt

    def fixed(self, fixes, review, action, sheet="Sheet1", **arguments):
        """Check the fixes, submit the edit with them, and check that one Undo and one Redo restore everything."""
        checked = self.book.review_views(review["digest"], fixes)
        self.assertTrue(checked["complete"], checked)
        before = self.everything()
        receipt = self.book.apply(action, sheet, view_review=dict(digest=review["digest"], fixes=fixes), **arguments)
        after = self.everything()
        self.book.apply("undo")
        self.assertEqual(self.everything(), before)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.book.refresh()
        self.book.apply("redo")
        self.assertEqual(self.everything(), after)
        return receipt


class EditTests(ViewRestCase):
    # --- Edits that never ask ---

    def test_rows_columns_moves_and_sheet_names_adjust_the_source(self):
        for action, arguments in (("rows_insert", dict(start=1, count=2)), ("rows_insert", dict(start=4)), ("rows_delete", dict(start=1)),
                                  ("columns_insert", dict(start=1)), ("sheet_rename", dict(name="Deals"))):
            with self.subTest(action=action):
                sheet = self.book.info["sheets"][0]["id"]
                self.assertNotIn("view_changes", self.goes_through(action, sheet, **arguments))
        self.assertIn("-- by place", self.sql("ByRegion"))
        receipt = self.book.apply("rows_delete", self.book.info["sheets"][0]["id"], start=4)
        self.assertNotIn("view_changes", receipt)
        self.assertLess(self.outside("SELECT sum(Total) FROM ByRegion")[0][0], 45)

    def test_moving_the_whole_range(self):
        receipt = self.goes_through("move", r1=1, c1=1, r2=4, c2=5, row=20, col=3, cut_state=self.book.state)
        self.assertNotIn("view_changes", receipt)

    def test_inserting_a_column_asks_only_when_a_name_becomes_ambiguous(self):
        self.goes_through("columns_insert", start=3)
        self.edit([["Discount"]], 1, 3)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.assertEqual(self.outside("SELECT * FROM Lines")[0], ("c1", "West", 2))  # A new column does not appear in a saved *.
        self.book.refresh()
        review = self.asks("edit", cells=self.cells([["Name"]], 1, 3))
        self.assertEqual(self.problems(review), {"Joined": ("needs_fix", "Uses Name, and more than one table would have that column. Name the "
                                                            "table in the SQL", ["edit"])})
        joined, = review["views"]
        self.fixed([dict(view=joined["view"], action="edit", sql=joined["sql"].replace("Name", "People.Name"))], review, "edit",
                   cells=self.cells([["Name"]], 1, 3))
        self.assertEqual(sorted(self.outside("SELECT * FROM Joined")), [("Ann", 6), ("Bo", 3)])

    def test_a_sheet_table_that_gets_a_column_asks_the_same_way(self):
        self.edit([["Id", "Goal"], ["c1", "7"]], 30, 1)
        self.book.save_sheet_table("Goals", sheet="Sheet1", r1=30, c1=1, r2=31, c2=2)
        self.book.save_source("Targets", sheet_table="Goals")
        self.book.save_view("Reached", "SELECT Region, Goal FROM Sales, Targets WHERE Id=Code")
        table = self.book.sheet_tables()["tables"][0]
        wider = dict(table_id=table["id"], name="Goals", r1=30, c1=1, r2=31, c2=3,
                     columns=[*table["columns"], {"name": "Region"}])
        review = self.asks("sheet_table_save", **wider)
        self.assertEqual(list(self.problems(review)), ["Reached"])
        self.assertIn("Uses Region, and more than one table", review["views"][0]["problem"])
        self.fixed([dict(view=review["views"][0]["view"], action="edit", sql="SELECT s.Region, Goal FROM Sales s, Targets WHERE Id=Code")],
                   review, "sheet_table_save", **wider)
        self.assertEqual(self.outside("SELECT * FROM Reached"), [("West", 7), ("West", 7)])

    def test_renaming_a_column_of_a_sheet_table(self):
        self.book.save_sheet_table("Grid", sheet="Sheet1", r1=1, c1=1, r2=4, c2=5)
        self.book.save_source(source="Sales", sheet_table="Grid")
        self.outside("SELECT * FROM ByRegion")
        self.book.refresh()
        grid = self.book.sheet_tables()["tables"][0]
        columns = [dict(column, name="Area") if column["name"] == "Region" else column for column in grid["columns"]]
        receipt = self.goes_through("sheet_table_save", table_id=grid["id"], name="Grid", columns=columns)
        self.assertEqual(receipt["view_notice"], "Renamed Region to Area. 2 views updated.")

    def test_a_column_that_no_view_uses(self):
        self.goes_through("edit", cells=self.cells([["Remark"]], 1, 5))
        review = self.asks("edit", cells=self.cells([["Name"]], 1, 5))
        self.assertEqual(list(self.problems(review)), ["Joined"])
        self.goes_through("columns_delete", start=5)

    def test_ordinary_values_change_the_result_only(self):
        self.goes_through("edit", rows=[("East", 60), ("North", 20)],
                          cells=self.cells([["c2", "East", "9"]], 2, 1) + self.cells([["North"]], 4, 2))

    # --- Renames ---

    def test_renaming_a_used_column_is_followed_and_reported(self):
        receipt = self.goes_through("edit", cells=self.cells([["Area"]], 1, 2))
        self.assertEqual(sorted((view["name"], view["change"]) for view in receipt["view_changes"]), [("ByRegion", "updated"), ("Lines", "updated")])
        self.assertEqual(receipt["view_notice"], "Renamed Region to Area. 2 views updated.")
        self.assertEqual(self.sql("ByRegion"), 'SELECT "Area" AS "Region", sum(Total) AS Total FROM Sales GROUP BY "Area" -- by place')
        self.assertEqual(self.sql("Best"), "SELECT Region FROM ByRegion ORDER BY Total DESC LIMIT 1")
        self.assertEqual(self.outside("SELECT Region FROM Best"), [("West",)])

    def test_every_command_that_changes_a_header_is_followed(self):
        self.edit([["Place"]], 40, 1)
        for name, action, arguments in (
                ("Area", "replace_all", dict(needle="Region", replacement="Area", field="source", r1=1, c1=1, r2=1, c2=5)),
                ("Place", "paste", dict(row=1, col=2, rows=[[dict(source="Place", kind="text", style={})]])),
                ("Zone", "sheet_rename", None)):
            with self.subTest(action=action):
                if arguments is None:
                    self.edit([[name]], 1, 2)
                else:
                    self.book.apply(action, "Sheet1", **arguments)
                self.assertIn(f'"{name}" AS "Region"', self.sql("ByRegion"))
                self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
                self.book.refresh()
        review = self.asks("fill", r1=1, c1=1, r2=1, c2=2, mode="right")  # This copies the name of another column.
        self.assertEqual((review["changes"][0]["removed"], review["changes"][0]["added"]), (["Zone"], ["Code2"]))

    def test_a_rename_that_would_change_the_meaning_keeps_it(self):
        self.book.save_view("Alias", "SELECT Region AS Area, SUM(Qty) AS Total FROM Sales GROUP BY Area")
        self.goes_through("edit", cells=self.cells([["Area"]], 1, 3))
        self.assertIn('GROUP BY Sales."Region"', self.sql("Alias"))
        self.assertEqual(sorted(self.outside("SELECT * FROM Alias")), [("East", 3), ("West", 6)])

    def test_a_rename_that_cannot_keep_the_meaning_asks(self):
        # The alias stands for an expression, so no plain name says the same after Qty became Area.
        self.book.save_view("Alias", "SELECT upper(Region) AS Area, SUM(Qty) AS Total FROM Sales GROUP BY Area")
        review = self.asks("edit", cells=self.cells([["Area"]], 1, 3))
        status = self.problems(review)["Alias"]
        self.assertEqual((status[0], status[2]), ("needs_fix", ["edit"]))
        self.assertIn("ould mean something else with a column named Area", status[1])
        self.assertEqual({view["name"]: view["status"] for view in review["views"]}, {"Alias": "needs_fix", "Joined": "updated", "Lines": "updated"})

    def test_renaming_a_using_key(self):
        receipt = self.goes_through("edit", cells=self.cells([["Id"]], 1, 8))
        self.assertEqual(receipt["view_changes"][0]["name"], "Joined")
        self.assertIn('ON Sales."Code" = People."Id"', self.sql("Joined"))
        self.assertEqual(sorted(self.outside("SELECT * FROM Joined")), [("Ann", 6), ("Bo", 3)])

    def test_a_name_past_the_limit_asks_to_leave_the_column_out(self):
        self.edit([[f"{col:03}" + "\u3042" * 84 for col in range(250)]], 50, 1)
        self.book.save_source("Wide", "Sheet1!A50:IP51")
        wide = "\u3042" * 84
        self.book.save_view("Two", f'SELECT "000{wide}" AS a, "001{wide}" AS b FROM Wide')
        self.edit([["0" + "\u3042" * 254]], 50, 1)
        # The first long names use the room that was left. The others do not fit any more, and a view uses one of them.
        longer = dict(cells=self.cells([[str(col) + "\u3042" * 254 for col in range(1, 9)]], 50, 2))
        review = self.asks("edit", **longer)
        self.assertTrue(review["sources"])
        for source in review["sources"]:
            self.assertEqual((source["name"], source["status"], source["fixes"]), ("Wide", "needs_fix", ["leave_out"]))
            self.assertIn("Shorten it, or leave the column out", source["problem"])
        wide = review["sources"][0]["source"]
        self.assertEqual(self.book.review_views(review["digest"], [dict(source=wide, action="leave_out")])["complete"], True)
        receipt = self.fixed([dict(source=wide, action="leave_out")], review, "edit", **longer)
        self.assertEqual(len(receipt["source_notices"]), len(review["sources"]))
        # Without its other columns there is room for no long name at all, so the view loses what it reads.
        review = self.asks("edit", cells=self.cells([["9" + "\u3042" * 254]], 50, 1) + self.cells([["\u3042" * 85 + str(col) for col in range(200)]], 50, 40))
        self.assertTrue(review["sources"])

    # --- Losing what a view uses ---

    def test_clearing_the_header_of_a_used_column(self):
        cleared = dict(cells=[dict(row=1, col=2, clear_input=True)])
        review = self.asks("edit", **cleared)
        self.assertEqual(self.problems(review), {
            "ByRegion": ("needs_fix", "Groups by Region and shows Region", ["edit"]),
            "Lines": ("needs_fix", "Shows Region", ["edit", "remove_column"]),
            "Best": ("waiting", "It reads a view that must be fixed first", [])})
        ids = {view["name"]: view["view"] for view in review["views"]}
        self.fixed([dict(view=ids["Lines"], action="remove_column"),
                    dict(view=ids["ByRegion"], action="edit", sql="SELECT Column2 AS Region, sum(Total) AS Total FROM Sales GROUP BY 1")],
                   review, "edit", **cleared)
        self.assertEqual(self.outside("SELECT * FROM Best"), [("West",)])
        self.assertEqual(self.outside("SELECT * FROM Lines")[0], ("c1", 2))

    def test_deleting_a_used_column(self):
        review = self.asks("columns_delete", start=2)
        self.assertEqual(review["summary"], "Sales loses Region. This affects 3 views")
        order = [view["name"] for view in review["views"]]
        self.assertLess(order.index("ByRegion"), order.index("Best"))
        ids = {view["name"]: view["view"] for view in review["views"]}
        self.assertEqual(review["changes"][0]["columns"], ["_row", "Code", "Qty", "Total", "Note", "_errors"])
        fixes = [dict(view=ids["Lines"], action="remove_column"), dict(view=ids["ByRegion"], action="edit", sql="SELECT Code, sum(Total) AS T FROM Sales GROUP BY 1")]
        checked = self.book.review_views(review["digest"], fixes)
        self.assertFalse(checked["complete"])  # ByRegion lost its column Region, which Best shows.
        self.assertEqual(self.problems(checked)["Best"], ("needs_fix", "Sorts by Total and shows Region", ["edit"]))
        with self.assertRaises(APIError) as caught:
            self.book.apply("columns_delete", start=2, view_review=dict(digest=review["digest"], fixes=fixes))
        self.assertEqual([view["status"] for view in caught.exception.body["review"]["views"] if view["name"] == "Best"], ["needs_fix"])
        fixes.append(dict(view=ids["Best"], action="edit", sql="SELECT Code FROM ByRegion ORDER BY T DESC LIMIT 1"))
        receipt = self.fixed(fixes, review, "columns_delete", start=2)
        self.assertEqual({view["change"] for view in receipt["view_changes"]}, {"fixed"})
        self.assertEqual(self.outside("SELECT * FROM Best"), [("c1",)])

    def test_deleting_a_using_key(self):
        review = self.asks("columns_delete", start=8)
        self.assertEqual(self.problems(review), {"Joined": ("needs_fix", "Joins on Code", ["edit"])})

    def test_a_fix_that_does_not_work_says_why(self):
        review = self.asks("columns_delete", start=2)
        ids = {view["name"]: view["view"] for view in review["views"]}
        checked = self.book.review_views(review["digest"], [
            dict(view=ids["Lines"], action="edit", sql="SELECT Region FROM Sales"), dict(view=ids["ByRegion"], action="remove_column")])
        errors = {view["name"]: view["error"] for view in checked["views"] if "error" in view}
        self.assertEqual(errors["Lines"], dict(code="INVALID_SQL", message="There is no column Region", position=7))
        self.assertEqual(errors["ByRegion"]["code"], "INVALID_FIX")
        self.assertEqual(self.book.review_views(review["digest"], [dict(view=ids["Lines"], action="delete")])["views"][0]["status"], "needs_fix")
        for digest, fixes, code in (("0" * 64, [], "STALE_REVIEW"), (review["digest"], [dict(view="other", action="delete")], "INVALID_FIX"),
                                    (review["digest"], [dict(view=ids["Lines"], action="ignore")], "INVALID_ARGUMENT")):
            with self.assertRaises(APIError) as caught:
                self.book.review_views(digest, fixes)
            self.assertEqual(caught.exception.body["code"], code)

    def test_an_answer_to_an_earlier_review_is_refused_with_the_present_one(self):
        review = self.asks("columns_delete", start=2)
        lines = next(view["view"] for view in review["views"] if view["name"] == "Lines")
        self.book.delete_view("Best")
        with self.assertRaises(APIError) as caught:
            self.book.apply("columns_delete", start=2, view_review=dict(digest=review["digest"], fixes=[dict(view=lines, action="remove_column")]))
        fresh = caught.exception.body["review"]
        self.assertTrue(fresh["stale"])
        self.assertNotEqual(fresh["digest"], review["digest"])
        self.assertEqual(len(fresh["views"]), 2)
        for name in ("ByRegion", "Lines"):
            self.book.save_view(view=name, sql="SELECT Code, Code AS Region, Total FROM Sales")
        with self.assertRaises(APIError) as caught:  # The user's fixes must not get lost without a word.
            self.book.apply("columns_delete", start=2, view_review=dict(digest=fresh["digest"], fixes=[dict(view=lines, action="remove_column")]))
        self.assertEqual(caught.exception.body["code"], "STALE_REVIEW")
        self.book.apply("columns_delete", start=2)

    def test_an_answer_works_in_a_service_that_did_not_ask(self):
        review = self.asks("columns_delete", start=2)
        fixes = [dict(view=view["view"], action="edit", sql="SELECT Code AS Region, 1 AS Total FROM Sales") for view in review["views"]
                 if view["status"] == "needs_fix"]
        self.book.close()
        self.service.__exit__(None, None, None)
        self.start()
        with self.assertRaises(APIError) as caught:
            self.book.review_views(review["digest"], fixes)
        self.assertEqual(caught.exception.body["code"], "STALE_REVIEW")
        receipt = self.book.apply("columns_delete", start=2, view_review=dict(digest=review["digest"], fixes=fixes))
        self.assertEqual(len(receipt["view_changes"]), 2)

    def losing(self, action, **arguments):
        """An edit that takes the whole source away offers to delete the views that read it."""
        review = self.asks(action, **arguments)
        problems = self.problems(review)
        self.assertEqual({name: status for name, (status, _, _) in problems.items()},
                         {"ByRegion": "needs_fix", "Lines": "needs_fix", "Joined": "needs_fix", "Best": "waiting"})
        self.assertIn("Reads Sales, which ", problems["Lines"][1])
        self.assertEqual(problems["Lines"][2], ["edit", "delete"])
        self.assertIsNotNone(review["changes"][0]["unavailable"])
        ids = {view["name"]: view["view"] for view in review["views"]}
        fixes = [dict(view=ids[name], action="delete") for name in ("ByRegion", "Lines", "Best")]
        fixes.append(dict(view=ids["Joined"], action="edit", sql="SELECT Name, 0 AS Qty FROM People"))
        return ids, fixes, review

    def test_deleting_the_range(self):
        _, fixes, review = self.losing("columns_delete", start=1, count=5)
        self.fixed(fixes, review, "columns_delete", start=1, count=5)
        self.assertEqual([view["name"] for view in self.book.views()], ["Joined"])
        self.assertEqual(self.outside("SELECT Name FROM Joined"), [("Ann",), ("Bo",)])

    def test_deleting_the_rows_of_the_range_or_its_header(self):
        for start, count in ((1, 1), (1, 4)):
            with self.subTest(count=count):
                review = self.asks("rows_delete", start=start, count=count)
                self.assertTrue(all("delete" in view["fixes"] for view in review["views"] if view["status"] == "needs_fix"))

    def test_deleting_the_name(self):
        name = next(item for item in self.book.names()["names"] if item["name"] == "Sales")
        _, fixes, review = self.losing("name_delete", sheet=None, name_id=name["id"])
        self.fixed(fixes, review, "name_delete", None, name_id=name["id"])
        with self.assertRaises(APIError) as caught:
            self.book.preview_view("Again", "SELECT Qty FROM Sales")
        self.assertEqual(caught.exception.body["code"], "SOURCE_BROKEN")

    def test_giving_the_name_a_formula_or_another_range(self):
        name = next(item for item in self.book.names()["names"] if item["name"] == "Sales")
        self.losing("name_save", sheet=None, name_id=name["id"], name="Sales", kind="expression", formula="=1+1")
        review = self.asks("name_save", None, name_id=name["id"], name="Sales", reference="Sheet1!A1:A4")
        self.assertEqual(review["changes"][0]["removed"], ["Note", "Qty", "Region", "Total"])
        wide = self.book.save_name("Sales", "Sheet1!A1:F4", name_id=name["id"])
        self.assertNotIn("view_changes", wide)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.book.refresh()
        self.assertEqual(self.book.info["undo"], "Change name")

    def test_deleting_the_sheet(self):
        self.book.apply("sheet_add", None, name="Rest")
        self.book.apply("edit", "Rest", cells=[dict(row=1, col=1, source="=Sheet1!C2")])
        self.book.apply("hyperlink_set", "Sheet1", row=2, col=1, target="https://example.org")
        self.book.apply("edit", "Sheet1", cells=[dict(row=2, col=2, style=dict(bold=True))])
        self.outside("SELECT * FROM ByRegion")
        self.book.refresh()
        review = self.asks("sheet_delete")
        ids = {view["name"]: view["view"] for view in review["views"]}
        self.assertEqual(self.problems(review)["Joined"][2], ["edit", "delete"])
        self.fixed([dict(view=identity, action="delete") for identity in ids.values()], review, "sheet_delete")
        self.assertEqual(self.book.views(), [])
        self.book.apply("undo")
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.book.refresh()
        self.assertEqual(self.book.read("Rest", 1, 1, 1, 1)["cells"][0]["source"], "=Sheet1!C2")

    def test_deleting_the_sheet_table(self):
        self.book.save_sheet_table("Grid", sheet="Sheet1", r1=1, c1=1, r2=4, c2=5)
        self.book.save_source(source="Sales", sheet_table="Grid")
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.book.refresh()
        table = self.book.sheet_tables()["tables"][0]
        _, fixes, review = self.losing("sheet_table_delete", table_id=table["id"])
        self.fixed(fixes, review, "sheet_table_delete", table_id=table["id"])

    def test_deleting_or_changing_the_source_itself(self):
        ids, fixes, review = self.losing("source_delete", sheet=None, source="Sales")
        self.assertIn("Sales is being deleted", review["changes"][0]["unavailable"])
        review = self.asks("source_save", None, source="Sales", exclude=["Region"])
        self.assertEqual(self.problems(review)["Lines"][1], "Shows Region")
        self.book.save_source("Deals", source="Sales")
        self.assertEqual(self.sql("Lines"), "SELECT Code, Region, Qty FROM Deals")
        self.assertIn("FROM Deals JOIN People USING (Code)", self.sql("Joined"))
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)

    def test_python_and_replays_get_the_same_answer(self):
        """A retry with the same operation ID after a lost response returns the receipt, also with fixes."""
        review = self.asks("columns_delete", start=2)
        fixes = [dict(view=view["view"], action="edit", sql="SELECT Code AS Region, 1 AS Total FROM Sales") for view in review["views"]
                 if view["status"] == "needs_fix"]
        request = dict(action="columns_delete", sheet="Sheet1", start=2, operation_id="same", expected_state=self.book.state)
        with self.assertRaises(APIError):
            self.client.request(self.book.base + "/operations", request)
        answer = dict(request, view_review=dict(digest=review["digest"], fixes=fixes))
        receipt = self.client.request(self.book.base + "/operations", answer)
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(self.client.request(self.book.base + "/operations", answer), receipt)
        self.assertEqual(self.client.request(self.book.base + "/operations/same"), receipt)

    def test_a_refused_answer_leaves_the_operation_id_free(self):
        review = self.asks("columns_delete", start=2)
        ids = {view["name"]: view["view"] for view in review["views"]}
        fixes = [dict(view=ids[name], action="edit", sql="SELECT Code AS Region, 1 AS Total FROM Sales") for name in ("ByRegion", "Lines")]
        path, delete = self.book.base + "/operations", dict(action="columns_delete", sheet="Sheet1", start=2, operation_id="delete")
        other = dict(action="edit", sheet="Sheet1", cells=self.cells([["1"]], 30, 9), operation_id="other")
        answer = dict(digest=review["digest"], fixes=fixes)
        before = self.everything()
        for request, wrong, code in (
                (delete, dict(answer, digest=[review["digest"]]), "INVALID_ARGUMENT"), (delete, dict(answer, digest={}), "INVALID_ARGUMENT"),
                (delete, dict(answer, fixes=[dict(view=ids["Lines"], action=["edit"])]), "INVALID_ARGUMENT"), (delete, None, "INVALID_ARGUMENT"),
                (delete, dict(answer, fixes=[dict(view="nothing", action="delete")]), "INVALID_FIX"), (other, answer, "STALE_REVIEW")):
            with self.subTest(code=code, wrong=wrong):
                with self.assertRaises(APIError) as caught:
                    self.client.request(path, dict(request, expected_state=self.book.state, view_review=wrong))
                self.assertEqual((caught.exception.body["code"], caught.exception.body["outcome"]), (code, "rejected"))
                self.assertEqual(self.everything(), before)
        with self.assertRaises(APIError) as caught:  # The SDK knows too that nothing is pending.
            self.book.apply("columns_delete", start=2, view_review=dict(digest=[1], fixes=[]))
        self.assertEqual(caught.exception.body["code"], "INVALID_ARGUMENT")
        self.assertIsNone(self.book.pending_operation)
        for request in (dict(delete, view_review=answer), other):
            self.assertEqual(self.client.request(path, dict(request, expected_state=self.book.state))["outcome"], "committed")
            self.book.refresh()

    def test_a_name_that_is_an_sql_keyword_is_followed(self):
        for name in ("Order", "Group", "Values"):
            self.assertIn("updated", self.book.save_source(name, source="Sales")["view_notice"])
            self.book.save_view(view="ByRegion", name="Select")
            self.assertIn(f'FROM "{name}"', self.sql("Lines"))
            self.assertIn('FROM "Select"', self.sql("Best"))
            self.assertEqual(sorted(self.outside('SELECT * FROM "Select"')), ROWS)
            self.book.refresh()
            self.book.save_source("Sales", source=name)
            self.book.save_view(view="Select", name="ByRegion")


class OrderTests(ViewRestCase):
    """Headers that move to another column. They are not new names, so no view may follow the place."""
    NARROW = [["Code", "Region", "Total", "Qty", "Note"], ["c1", "West", "10", "2", "x"], ["c2", "East", "15", "3", "y"], ["c1", "West", "20", "4", ""]]
    BLOCK = [["Total", "Code", "Region", "Extra", "Qty"], ["7", "c1", "West", "1", "5"], ["8", "c2", "East", "2", "6"]]
    LINES = [("c1", "West", 2), ("c2", "East", 3), ("c1", "West", 4)]

    def matched(self, review):
        return [dict(view=view["view"], action="match_names") for view in review["views"] if view["status"] == "needs_fix"]

    def test_another_range_matches_columns_by_name_for_every_source(self):
        name = next(item for item in self.book.names()["names"] if item["name"] == "Sales")
        self.book.save_source("Again", defined_name="Sales")
        self.book.save_view("AgainLines", "SELECT Code, Region, Qty FROM Again")
        self.edit(self.BLOCK, 20, 1)
        lines, before = [("c1", "West", 5), ("c2", "East", 6)], {view: self.sql(view) for view in ("Lines", "ByRegion", "Joined", "AgainLines")}
        receipt = self.goes_through("name_save", None, [("East", 8), ("West", 7)], name_id=name["id"], name="Sales", reference="Sheet1!A20:E22")
        self.assertNotIn("view_changes", receipt)
        for view in ("Lines", "AgainLines"):
            self.assertEqual(self.outside(f"SELECT * FROM {view}"), lines)
        self.book.refresh()
        self.book.save_source(source="Sales", reference="Sheet1!A1:E4")
        self.assertEqual(self.outside("SELECT * FROM AgainLines"), self.LINES)
        self.book.refresh()
        self.book.save_source(source="Sales", reference="Sheet1!A20:E22")
        self.assertEqual(self.outside("SELECT * FROM AgainLines"), lines)
        self.assertEqual({view: self.sql(view) for view in before}, before)

    def test_a_range_that_starts_one_row_lower_loses_its_names(self):
        name = next(item for item in self.book.names()["names"] if item["name"] == "Sales")
        review = self.asks("name_save", None, name_id=name["id"], name="Sales", reference="Sheet1!A2:E4")
        self.assertEqual(review["changes"][0]["removed"], ["Code", "Note", "Qty", "Region", "Total"])

    def test_a_sheet_table_that_gets_another_range_matches_by_name(self):
        self.book.save_sheet_table("Grid", sheet="Sheet1", r1=1, c1=1, r2=4, c2=5)
        self.book.save_source(source="Sales", sheet_table="Grid")
        self.edit(self.BLOCK, 20, 1)
        grid = self.book.sheet_tables()["tables"][0]
        self.book.apply("sheet_table_save", table_id=grid["id"], name="Grid", r1=20, c1=1, r2=22, c2=5, columns=[{"name": name} for name in self.BLOCK[0]])
        self.assertEqual(self.outside("SELECT * FROM Lines"), [("c1", "West", 5), ("c2", "East", 6)])

    def test_columns_that_change_places_ask_and_can_match_by_name(self):
        """The same table pasted again, with its columns in another order."""
        pasted = dict(cells=self.cells([[row[index] for index in (0, 3, 1, 2, 4)] for row in self.NARROW]))
        review = self.asks("edit", **pasted)
        self.assertEqual(review["summary"], "Qty, Region are now the names of other columns in Sales. This affects 4 views")
        change, = review["changes"]
        self.assertEqual((change["moved"], change["renamed"], change["removed"], change["added"]), (["Qty", "Region"], [], [], []))
        self.assertEqual(self.problems(review), {
            "ByRegion": ("needs_fix", "Groups by Region and shows Region. Region is now the name of another column", ["edit", "match_names"]),
            "Lines": ("needs_fix", "Shows Region, Qty. Qty, Region are now the names of other columns", ["edit", "match_names"]),
            "Joined": ("needs_fix", "Calculates with Qty. Qty is now the name of another column", ["edit", "match_names"]),
            "Best": ("waiting", "It reads a view that must be fixed first", [])})
        before = {view: self.sql(view) for view in ("Lines", "ByRegion", "Joined", "Best")}
        receipt = self.fixed(self.matched(review), review, "edit", **pasted)
        self.assertEqual(receipt["view_notice"], "3 views fixed.")
        self.assertEqual(self.outside("SELECT * FROM Lines"), self.LINES)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
        self.assertEqual(self.outside("SELECT * FROM Best"), [("West",)])
        self.assertEqual({view: self.sql(view) for view in before}, before)

    def test_a_new_column_inside_a_new_export_asks(self):
        # Total gets the place of Qty, which is lost, and Discount the place of Total.
        rows = [["Code", "Region", "Discount", "Qty", "Note"], ["c1", "West", "0", "2", ""], ["c2", "East", "50", "3", ""], ["c1", "West", "0", "4", ""]]
        review = self.asks("edit", cells=self.cells(rows))
        change, = review["changes"]
        self.assertEqual((change["moved"], change["removed"], change["added"]), (["Qty"], ["Total"], ["Discount"]))
        self.assertEqual({view: fixes for view, (_, _, fixes) in self.problems(review).items()},
                         {"ByRegion": ["edit"], "Lines": ["edit", "match_names"], "Joined": ["edit", "match_names"], "Best": []})
        fixes = [dict(view=view["view"], action="match_names") for view in review["views"] if "match_names" in view["fixes"]]
        by_region = next(view["view"] for view in review["views"] if view["name"] == "ByRegion")
        checked = self.book.review_views(review["digest"], [*fixes, dict(view=by_region, action="match_names")])
        self.assertEqual(next(view for view in checked["views"] if view["name"] == "ByRegion")["error"]["code"], "INVALID_FIX")
        fixes.append(dict(view=by_region, action="edit", sql="SELECT Region, sum(Qty) AS Total FROM Sales GROUP BY Region"))
        self.fixed(fixes, review, "edit", cells=self.cells(rows))
        self.assertEqual(self.outside("SELECT * FROM Lines"), self.LINES)
        self.assertEqual(sorted(self.outside("SELECT * FROM Joined")), [("Ann", 6), ("Bo", 3)])

    def test_a_lost_column_is_no_rename_when_another_column_changed_places(self):
        """Discount has the place of Code, which the new export does not have. No view may read discounts as codes."""
        self.edit([["Discount"]], 40, 1)
        header = [dict(source=name, kind="text", style={}) for name in ("Discount", "Qty", "Region", "Total", "Note")]
        rows = [["Discount", "Qty", "Region", "Total", "Note"], ["5", "2", "West", "10", "x"], ["6", "3", "East", "15", "y"], ["7", "4", "West", "20", ""]]
        for action, arguments in (("paste", dict(row=1, col=1, rows=[header])), ("edit", dict(cells=self.cells(rows)))):
            with self.subTest(action=action):
                review = self.asks(action, **arguments)
                change, = review["changes"]
                self.assertEqual((change["removed"], change["added"], change["renamed"], change["moved"]), (["Code"], ["Discount"], [], ["Qty", "Region"]))
                self.assertEqual({name: (problem, fixes) for name, (_, problem, fixes) in self.problems(review).items() if name in ("Lines", "ByRegion")}, {
                    "Lines": ("Shows Code, Region, Qty. Qty, Region are now the names of other columns. Code is no longer there",
                              ["edit", "remove_column"]),
                    "ByRegion": ("Groups by Region and shows Region. Region is now the name of another column", ["edit", "match_names"])})
        fixes = {view["name"]: dict(view=view["view"], action="match_names" if "match_names" in view["fixes"] else "remove_column") for view in review["views"]}
        del fixes["Best"]
        fixes["Joined"].update(action="edit", sql="SELECT Name, 0 AS Qty FROM People")
        self.fixed(list(fixes.values()), review, "edit", cells=self.cells(rows))
        self.assertEqual(self.outside("SELECT * FROM Lines"), [("West", 2), ("East", 3), ("West", 4)])
        self.assertEqual(self.sql("ByRegion"), BY_REGION)

    def test_a_lost_column_of_a_sheet_table_is_no_rename_either(self):
        self.book.save_sheet_table("Grid", sheet="Sheet1", r1=1, c1=1, r2=4, c2=5)
        self.book.save_source(source="Sales", sheet_table="Grid")
        grid = self.book.sheet_tables()["tables"][0]
        change = lambda **names: dict(table_id=grid["id"], name="Grid", columns=[  # noqa: E731
            dict(column, name=names.get(column["name"], column["name"])) for column in grid["columns"]])
        review = self.asks("sheet_table_save", **change(Code="Discount", Region="Note", Note="Region"))
        self.assertEqual((review["changes"][0]["removed"], review["changes"][0]["renamed"]), (["Code"], []))
        receipt = self.book.apply("sheet_table_save", "Sheet1", **change(Code="Discount", Region="Area"))
        self.assertEqual(receipt["view_notice"], "Renamed Code to Discount, Region to Area. 3 views updated.")

    def test_several_new_names_in_one_edit_are_followed_while_one_name_stays(self):
        for names in (["Id", "Area", "Pieces", "Sum", "Note"], ["Id", "Area", "Pieces", "Total", "Remark"]):
            receipt = self.goes_through("edit", cells=self.cells([names]))
            self.assertEqual(sorted(view["name"] for view in receipt["view_changes"]), ["ByRegion", "Joined", "Lines"])
            self.assertEqual(self.outside("SELECT * FROM Lines"), self.LINES)
            self.assertEqual(sorted(self.outside("SELECT * FROM Joined")), [("Ann", 6), ("Bo", 3)])
            self.book.refresh()
            self.book.apply("undo")
        self.edit([["Said"], ["x"]], 1, 12)
        self.book.save_source("Notes", "Sheet1!L1:L2")  # With one column there is nothing that could stay.
        self.book.save_view("Words", "SELECT Said FROM Notes")
        self.assertEqual(self.edit([["Remark"]], 1, 12)["view_notice"], "Renamed Said to Remark. 1 view updated.")

    OTHER = [["Id", "Name", "Age", "Floor", "Hint"], ["7", "Ann", "41", "2", ""], ["8", "Bo", "35", "3", ""], ["9", "Cy", "50", "1", ""]]

    def test_another_table_in_the_same_place_is_no_rename(self):
        """No name of the source is left, so nobody can tell a new table from new names. The user says which it is."""
        whole = dict(cells=self.cells(self.OTHER))
        review = self.asks("edit", **whole)
        self.assertEqual(review["summary"], "Sales loses Code, Note, Qty, Region, Total; Sales gets Id, Name, Age, Floor, Hint. This affects 4 views")
        change, = review["changes"]
        self.assertEqual((change["renamed"], change["moved"], change["replaced"]), ([], [], [
            dict(before=old, after=new) for old, new in zip(SALES[0], self.OTHER[0])]))
        self.assertEqual(self.problems(review), {
            "ByRegion": ("needs_fix", "Groups by Region and calculates with Total and shows Region", ["edit", "follow_renames"]),
            "Lines": ("needs_fix", "Shows Code, Region, Qty", ["edit", "follow_renames"]),
            "Joined": ("needs_fix", "Joins on Code and calculates with Qty", ["edit"]),  # Following would make Name ambiguous.
            "Best": ("waiting", "It reads a view that must be fixed first", [])})
        self.assertEqual({view["name"]: view["lost_columns"] for view in review["views"] if view["status"] == "needs_fix"},
                         {"ByRegion": ["Region", "Total"], "Lines": ["Code", "Qty", "Region"], "Joined": ["Code", "Qty"]})
        ids = {view["name"]: view["view"] for view in review["views"]}
        checked = self.book.review_views(review["digest"], [dict(view=ids["Lines"], action="match_names"), dict(view=ids["Joined"], action="follow_renames")])
        self.assertEqual({view["name"]: view["error"]["code"] for view in checked["views"] if "error" in view}, {"Lines": "INVALID_FIX", "Joined": "INVALID_SQL"})
        fixes = [dict(view=ids["Lines"], action="edit", sql="SELECT Id, Name FROM Sales"), dict(view=ids["ByRegion"], action="follow_renames"),
                 dict(view=ids["Joined"], action="edit", sql="SELECT Name, 0 AS Qty FROM People")]
        self.fixed(fixes, review, "edit", **whole)
        self.assertEqual(self.outside("SELECT * FROM Lines")[0], (7, "Ann"))

    def test_the_user_can_say_that_every_column_was_renamed(self):
        """By every command that can write all headers. The views go on with the columns in the same places."""
        header = ["Id", "Area", "Pieces", "Sum", "Remark"]
        for action, arguments in (("edit", dict(cells=self.cells([header]))),
                                  ("paste", dict(row=1, col=1, rows=[[dict(source=name, kind="text", style={}) for name in header]]))):
            with self.subTest(action=action):
                review = self.asks(action, **arguments)
                self.assertEqual({view["name"]: view["status"] for view in review["views"]},
                                 {"ByRegion": "needs_fix", "Lines": "needs_fix", "Joined": "needs_fix", "Best": "waiting"})
                fixes = [dict(view=view["view"], action="follow_renames") for view in review["views"] if view["status"] == "needs_fix"]
                receipt = self.fixed(fixes, review, action, **arguments)
                self.assertEqual(receipt["view_notice"], "3 views fixed.")
                self.assertEqual(self.sql("ByRegion"), 'SELECT "Area" AS "Region", sum("Sum") AS Total FROM Sales GROUP BY "Area" -- by place')
                self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
                self.assertEqual(self.outside("SELECT * FROM Lines"), self.LINES)
                self.assertEqual(sorted(self.outside("SELECT * FROM Joined")), [("Ann", 6), ("Bo", 3)])
                self.book.refresh()
                self.book.apply("undo")

    def test_a_sheet_table_whose_names_are_all_new_asks(self):
        self.book.save_sheet_table("Grid", sheet="Sheet1", r1=1, c1=1, r2=4, c2=5)
        self.book.save_source(source="Sales", sheet_table="Grid")
        self.outside("SELECT * FROM ByRegion")
        self.book.refresh()
        grid = self.book.sheet_tables()["tables"][0]
        change = dict(table_id=grid["id"], name="Grid", columns=[dict(column, name=f"{column['name']} 2027") for column in grid["columns"]])
        review = self.asks("sheet_table_save", **change)
        self.fixed([dict(view=view["view"], action="follow_renames") for view in review["views"] if view["status"] == "needs_fix"], review,
                   "sheet_table_save", **change)
        self.assertEqual(self.outside("SELECT * FROM Lines"), self.LINES)

    def test_what_counts_as_a_name_that_stays(self):
        def replaced(before, after):
            """Return whether the program follows no new name when these headers of a new source change."""
            row = 60 + 10 * len(self.book.views())
            self.edit([before, ["1"] * len(before)], row, 1)
            name = self.book.save_source(f"S{row}", f"Sheet1!A{row}:{'ABCDEF'[len(before) - 1]}{row + 1}")["columns"][-1]["name"]
            self.book.save_view(f"V{row}", f'SELECT "{name}" FROM S{row}')
            try:
                self.book.apply("edit", "Sheet1", cells=[dict(row=row, col=col, **(dict(source=text, kind="auto") if text else dict(clear_input=True)))
                                                         for col, text in enumerate(after, 1)])
            except APIError as error:
                self.assertEqual([view["fixes"][1:] for view in error.body["review"]["views"]], [["follow_renames"]])
                return True
            self.book.apply("undo")
            return False
        self.assertTrue(replaced(["Region", "Qty"], ["Area", "Pieces"]))
        self.assertFalse(replaced(["Region", "Qty"], ["Region", "Pieces"]))
        self.assertTrue(replaced(["Region", "Qty", ""], ["Area", "Pieces", "Note"]))
        self.assertTrue(replaced(["", "Region", "Qty"], ["", "Area", "Pieces"]))  # Column1 is no name that a person gave.
        self.assertFalse(replaced(["", "Region"], ["", "Area"]))  # One new name
        self.assertTrue(replaced(["Region", "Qty"], ["", "Pieces"]))
        self.assertTrue(replaced(["Sum1", "Sum2"], ["Sum", "Cost"]))
        self.assertTrue(replaced(["Sales2026", "Cost2026"], ["Sales", "Cost"]))
        # Here nobody typed a name. The second Region and Qty lose the number that they had as repeated names.
        self.book.apply("sheet_add", None, name="Twice")
        self.edit([["Region", "Qty"] * 2, ["1", "2", "3", "4"]], sheet="Twice")
        self.book.save_source("Twice", "Twice!A1:D2")
        self.book.save_view("Later", "SELECT Region2, Qty2 FROM Twice")
        self.assertEqual([view["name"] for view in self.book.apply("columns_delete", "Twice", start=1, count=2)["view_changes"]], ["Later"])
        self.assertEqual(self.outside("SELECT * FROM Later"), [(3, 4)])

    def test_one_view_can_need_a_name_that_moved_and_one_that_is_new(self):
        cells = [*self.cells([["Code", "Region", "Total", "Qty", "Note"]]), *self.cells([["Person", "Nick"]], 1, 8)]
        self.assertEqual(self.problems(self.asks("edit", cells=cells))["Joined"][2], ["edit"])

    def test_a_table_that_another_program_replaced_needs_attention(self):
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            for col, name in enumerate(self.OTHER[0], 1):
                db.execute("UPDATE cells SET source=? WHERE row=1 AND col=?", (name, col))
        self.start()
        attention = {view["name"]: view["attention"] for view in self.book.views()}
        self.assertEqual(attention["Lines"], "View Lines needs attention: Code, Qty, Region are no longer there. The view shows Code, Region, Qty")
        self.assertTrue(all(attention.values()), attention)
        self.edit([["1"]], 40, 1)
        with self.assertRaisesRegex(sqlite3.Error, "View Lines needs attention"), closing(sqlite3.connect(self.path)) as db:
            db.execute("SELECT * FROM Lines").fetchall()
        self.book.save_view(view="ByRegion", sql="SELECT Name AS Region, sum(Floor) AS Total FROM Sales GROUP BY Name")
        self.assertIsNone(next(view for view in self.book.views() if view["name"] == "Best")["attention"])
        # With the old names back, the views that nobody changed mean what they meant. The other one asks.
        back = dict(cells=self.cells([SALES[0]]))
        review = self.asks("edit", **back)
        self.assertEqual({view["name"]: view["status"] for view in review["views"]},
                         {"ByRegion": "needs_fix", "Best": "waiting", "Lines": "healed", "Joined": "healed"})
        fix = next(dict(view=view["view"], action="follow_renames") for view in review["views"] if view["name"] == "ByRegion")
        self.book.apply("edit", "Sheet1", view_review=dict(digest=review["digest"], fixes=[fix]), **back)
        self.assertEqual(self.outside("SELECT * FROM Lines"), self.LINES)
        self.assertEqual(self.outside("SELECT * FROM Best"), [("West",)])

    def test_matching_by_name_still_follows_a_new_name_in_another_source(self):
        cells = [*self.cells(self.NARROW), *self.cells([["Person"]], 1, 9)]
        review = self.asks("edit", cells=cells)
        self.assertEqual({change["name"]: (change["moved"], change["renamed"]) for change in review["changes"]},
                         {"Sales": (["Qty", "Total"], []), "People": ([], [dict(before="Name", after="Person")])})
        self.fixed(self.matched(review), review, "edit", cells=cells)
        self.assertIn('"Person" AS "Name"', self.sql("Joined"))
        self.assertEqual(sorted(self.outside("SELECT * FROM Joined")), [("Ann", 6), ("Bo", 3)])

    def test_a_header_that_takes_the_name_of_another_column_asks(self):
        review = self.asks("edit", cells=self.cells([["Region"]], 1, 1))  # Region becomes Region2.
        self.assertEqual(review["changes"][0]["columns"], ["_row", "Region", "Region2", "Qty", "Total", "Note", "_errors"])
        self.assertEqual({name for name, (_, _, fixes) in self.problems(review).items() if "match_names" in fixes}, {"ByRegion"})  # The others need Code.
        # The same to the right of that column, where the number goes to the header that was typed.
        review = self.asks("edit", cells=self.cells([["Region"]], 1, 4))
        self.assertEqual({name: problem for name, (_, problem, _) in self.problems(review).items()},
                         {"ByRegion": "Calculates with Total", "Best": "It reads a view that must be fixed first"})
        self.assertEqual((review["changes"][0]["removed"], review["changes"][0]["added"]), (["Total"], ["Region2"]))
        self.assertNotIn("view_changes", self.edit([["Note"]], 1, 12))  # Beside the source.
        self.assertNotIn("view_changes", self.edit([["Remark"]], 1, 5))

    def test_names_that_change_places_in_a_sheet_table_ask(self):
        self.book.save_sheet_table("Grid", sheet="Sheet1", r1=1, c1=1, r2=4, c2=5)
        self.book.save_source(source="Sales", sheet_table="Grid")
        self.outside("SELECT * FROM ByRegion")
        self.book.refresh()
        grid = self.book.sheet_tables()["tables"][0]
        names = dict(Region="Note", Note="Region")
        change = dict(table_id=grid["id"], name="Grid", columns=[dict(column, name=names.get(column["name"], column["name"])) for column in grid["columns"]])
        review = self.asks("sheet_table_save", **change)
        self.assertEqual(review["changes"][0]["moved"], ["Note", "Region"])
        self.fixed(self.matched(review), review, "sheet_table_save", **change)
        self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion"), key=repr), [("x", 10), ("y", 15), (None, 20)])

    def test_an_edit_of_whole_columns_moves_names_without_a_question(self):
        """There the program knows which column is which, also when a repeated name loses its number."""
        self.edit([["Region"]], 1, 5)
        self.book.save_view("Second", "SELECT Region2 FROM Sales")
        self.outside("SELECT * FROM ByRegion")
        self.book.refresh()
        for view in ("ByRegion", "Lines"):
            self.book.save_view(view=view, sql="SELECT Code AS Region, sum(Total) AS Total, Code, Qty FROM Sales GROUP BY Code")
        receipt = self.book.apply("columns_delete", start=2)
        self.assertEqual([view["name"] for view in receipt["view_changes"]], ["Second"])
        self.assertEqual(self.outside("SELECT * FROM Second"), [("x",), ("y",), (None,)])
        self.book.refresh()
        self.book.delete_view("Joined")
        for view in ("ByRegion", "Lines"):
            self.book.save_view(view=view, sql="SELECT Code AS Region, 1 AS Total FROM Sales")
        self.edit([["", ""]], 1, 2)  # Blank headers are numbered by their place, so an inserted column changes the names.
        self.book.save_view("Blank", "SELECT Column2, Column3 FROM Sales")
        receipt = self.book.apply("columns_insert", start=2)
        self.assertEqual([view["name"] for view in receipt["view_changes"]], ["Blank"])
        self.assertEqual(self.outside("SELECT * FROM Blank"), [(2, 10), (3, 15), (4, 20)])


if __name__ == "__main__":
    unittest.main()
