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
                ("Code2", "fill", dict(r1=1, c1=1, r2=1, c2=2, mode="right")),
                ("Zone", "sheet_rename", None)):
            with self.subTest(action=action):
                if arguments is None:
                    self.edit([[name]], 1, 2)
                else:
                    self.book.apply(action, "Sheet1", **arguments)
                self.assertIn(f'"{name}" AS "Region"', self.sql("ByRegion"))
                self.assertEqual(sorted(self.outside("SELECT * FROM ByRegion")), ROWS)
                self.book.refresh()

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
        self.book.save_view("Two", f'SELECT "000{"\u3042" * 84}" AS a, "001{"\u3042" * 84}" AS b FROM Wide')
        self.edit([["1" + "\u3042" * 254]], 50, 1)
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


if __name__ == "__main__":
    unittest.main()
