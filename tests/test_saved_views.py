# SPDX-License-Identifier: GPL-3.0-only
"""Saved views: definitions, limits, the format upgrade, table rebuilds, changes by other programs, and queries on them."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import threading
import time
import unittest
from unittest import mock

from datahorizon import engine, live_sources, query_sql, query_views, saved_views, table_schema, view_sql
from datahorizon.engine import EngineError, Workbook
from datahorizon.relational import table
from datahorizon.workbook_code import activation, fingerprint
from test_format_v9 import mutate
from test_live_source_queries import SourceQueryTests
from test_live_sources import SourceCase

DATA = [["Code", "Region", "Qty", "Total"], ["c1", "West", "2", "=C2*5"], ["c2", "East", "3", "=C3*5"], ["c1", "West", "4", "=C4*5"]]
HOOK = Path(__file__).parent / "fixtures" / "structural_hook.py"


class ViewCase(SourceCase):
    def view(self, name, sql, **options):
        return mutate(self.book, action="view_save", name=name, sql=sql, **options)

    def stored(self, name):
        with self.book.lock:
            return saved_views.find(self.book.db, name)

    def data(self):
        self.edit(DATA)
        self.source(reference="Sheet1!A1:D4")

    def orders(self):
        """A structured table with two nested views and one that joins."""
        mutate(self.book, action="table_create", name="Orders", columns=[{"name": "Code"}, {"name": "Amount", "type": "number"}])
        mutate(self.book, action="table_create", name="Staff", columns=[{"name": "Code"}, {"name": "Name"}])
        mutate(self.book, action="table_insert", table="Orders", rows=[{"Code": "a", "Amount": 1.5}, {"Code": "b", "Amount": 2}])
        mutate(self.book, action="table_insert", table="Staff", rows=[{"Code": "a", "Name": "Ann"}])
        self.view("Sums", "SELECT Code, sum(Amount) AS Amount FROM Orders GROUP BY Code")
        self.view("Named", "SELECT Name, Amount FROM Sums JOIN Staff USING (Code)")
        self.view("Joined", "SELECT Name FROM Orders JOIN Staff USING (Code)")

    def table_change(self, key, columns, **options):
        """Return the arguments of a reviewed table_schema operation."""
        review = table_schema.preview(self.book, dict(table=key, columns=columns, expected_state=self.book.state(), **options))
        return dict(action="table_schema", **review["source_request"], review_digest=review["review_digest"])

    def definitions(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [db.execute("SELECT * FROM dh_relational ORDER BY 1,2").fetchall(),
                    db.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY 1,2").fetchall(),
                    db.execute("SELECT format_version FROM dh_meta").fetchone()]

    def direct(self, *statements):
        with closing(sqlite3.connect(self.path)) as db, db:
            for sql in statements:
                db.execute(sql)
        with self.book.lock:
            self.book.refresh()

    def attention(self, name):
        return next(item["attention"] for item in self.book.info()["views"] if item["name"] == name)


class DefinitionTests(ViewCase):
    def test_a_view_can_be_read_by_other_programs_and_after_reopening(self):
        self.data()
        result = self.view("ByRegion", "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region ORDER BY 1;  -- done")
        self.assertEqual(result["columns"], ["Region", "Total"])
        self.assertEqual(result["view_id"], self.stored("ByRegion")["id"])
        self.settled()
        for _ in range(2):
            self.assertEqual(self.outside("SELECT * FROM ByRegion"), [("East", 15), ("West", 30)])
            self.assertEqual(self.book.info()["views"], [dict(id=result["view_id"], name="ByRegion", external_ready=True, attention=None)])
            self.reopen()
            self.settled()
        self.book.close()
        with closing(Workbook(self.path, readonly=True)) as book:
            self.assertTrue(book.info()["views"][0]["external_ready"])
            self.assertEqual(saved_views.read(book, dict(view="byregion", expected_state=book.state()))["view"]["sql"],
                             "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region ORDER BY 1")
        self.start()
        mutate(self.book, action="view_save", view="ByRegion", name="Places", sql="SELECT DISTINCT Region FROM Sales")
        self.assertEqual(self.stored("Places")["id"], result["view_id"])
        self.assertEqual(self.outside("SELECT name FROM sqlite_schema WHERE type='view' ORDER BY 1"), [("Places",), ("Sales",)])
        mutate(self.book, action="view_delete", view="Places")
        self.assertEqual(self.outside("SELECT name FROM sqlite_schema WHERE type='view'"), [("Sales",)])
        self.reopen()

    def test_names_are_unique_and_views_cannot_read_themselves(self):
        self.data()
        self.view("A", "SELECT Code FROM Sales")
        self.view("B", "SELECT Code FROM A")
        for name in ("Sales", "a", "B"):
            self.refuses("VIEW_EXISTS", action="view_save", name=name, sql="SELECT 1 AS x")
        self.refuses("VIEW_EXISTS", action="table_create", name="A", columns=[{"name": "x"}])
        self.refuses("SOURCE_EXISTS", action="source_save", name="A", reference="Sheet1!A1:B2")
        self.refuses("INVALID_IDENTIFIER", action="view_save", name="two words", sql="SELECT 1 AS x")
        self.refuses("VIEW_CYCLE", action="view_save", view="A", sql="SELECT Code FROM B")
        self.refuses("VIEW_CYCLE", action="view_save", view="A", sql="SELECT Code FROM A")
        self.refuses("VIEW_NOT_FOUND", action="view_delete", view="C")
        self.refuses("INVALID_ARGUMENT", action="view_save", name="C")

    def test_a_shared_name_never_changes_a_saved_join(self):
        """USING lists its keys, and * was expanded, so a column that both sides get later does not take part."""
        self.edit([["Code", "Qty", "x"], ["a", "1", "p"], ["b", "2", "q"]])
        self.edit([["Code", "Name", "y"], ["a", "Ann", "r"], ["b", "Bo", "s"]], 1, 8)
        self.source(reference="Sheet1!A1:C3")
        self.source("Staff", "Sheet1!H1:J3")
        self.view("Joined", "SELECT * FROM Sales JOIN Staff USING (Code)")
        before = self.outside("SELECT Qty,Name FROM Joined")
        self.assertEqual(before, [(1, "Ann"), (2, "Bo")])
        self.edit([["Shared"]], 1, 3)
        self.edit([["Shared"]], 1, 10)
        self.assertEqual(self.outside("SELECT Qty,Name,x,y FROM Joined"), [(1, "Ann", "p", "r"), (2, "Bo", "q", "s")])
        self.refuses("VIEW_NOT_PORTABLE", action="view_save", name="Other", sql="SELECT Qty FROM Sales NATURAL JOIN Staff")

    def test_a_preview_changes_nothing_and_shows_what_reads_the_view(self):
        self.data()
        self.view("A", "SELECT Code, Qty FROM Sales")
        self.view("B", "SELECT Qty FROM A")
        before = self.definitions()

        def preview(**request):
            return saved_views.preview(self.book, dict(request, expected_state=self.book.state()))
        seen = preview(name="C", sql="SELECT s.* FROM Sales s ORDER BY 1 LIMIT 3")
        self.assertEqual((seen["columns"], seen["review"], seen["view"]), (["_row", "Code", "Region", "Qty", "Total", "_errors"], None, None))
        self.assertEqual(seen["reads"][0]["name"], "Sales")
        self.assertIn('SELECT "_row", "Code"', seen["sql"])
        self.assertIn("without ORDER BY", preview(name="C", sql="SELECT Qty FROM Sales LIMIT 3")["warnings"][0])
        seen = preview(view="A", sql="SELECT Code FROM Sales")
        self.assertEqual([(view["name"], view["status"], view["problem"]) for view in seen["review"]["views"]], [("B", "needs_fix", "Shows Qty")])
        self.assertEqual(self.definitions(), before)
        identity = self.stored("B")["id"]
        self.answer([dict(view=identity, action="edit", sql="SELECT Code FROM A")], action="view_save", view="A", sql="SELECT Code FROM Sales")
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM B LIMIT 1"), [("c1",)])
        self.assertEqual(self.review(action="view_delete", view="A")["views"][0]["fixes"], ["edit", "delete"])

    # --- Limits ---

    def test_limits_leave_the_present_definition_as_it_is(self):
        self.data()
        self.view("Kept", "SELECT Code FROM Sales")
        before = self.definitions()
        many = "SELECT " + ",".join(f"Qty AS c{number}" for number in range(257)) + " FROM Sales"
        reads = "SELECT a0.Qty FROM " + ",".join(f"Sales a{number}" for number in range(257))
        for sql, words in (("SELECT Code FROM Sales --" + "x" * 65536, "65,536 bytes"), (many, "256 columns"), (reads, "256 tables"),
                           ("SELECT a0.Qty FROM " + ",".join(f"Sales a{number}" for number in range(65)), "SQLite|at most 64 tables")):
            with self.subTest(words=words), self.assertRaisesRegex(EngineError, words):
                mutate(self.book, action="view_save", view="Kept", sql=sql)
        with mock.patch.object(saved_views, "MAX_EXPANDED", 60), self.assertRaisesRegex(EngineError, "Select fewer columns"):
            mutate(self.book, action="view_save", view="Kept", sql="SELECT * FROM Sales")
        self.assertEqual(self.definitions(), before)

    def test_nesting_and_number_of_views(self):
        self.data()
        self.view("V1", "SELECT Qty FROM Sales")
        for number in range(2, 9):
            self.view(f"V{number}", f"SELECT Qty FROM V{number - 1}")
        self.refuses("VIEW_LIMIT", action="view_save", name="V9", sql="SELECT Qty FROM V8")
        # The limit also holds when the lower view gets deeper.
        self.view("Low", "SELECT Qty FROM Sales")
        self.refuses("VIEW_LIMIT", action="view_save", view="V1", sql="SELECT Qty FROM Low")
        for number in range(9, 64):
            self.view(f"V{number}", "SELECT Qty FROM Sales")
        self.refuses("VIEW_LIMIT", action="view_save", name="Last", sql="SELECT 1 AS x")
        self.settled()
        self.assertEqual(self.outside("SELECT sum(Qty) FROM V8"), [(9,)])
        started = time.monotonic()
        self.reopen()
        self.assertEqual(len(self.book.info()["views"]), 64)
        self.assertLess(time.monotonic() - started, 5)

    def test_a_full_width_star_saves_and_reopens(self):
        """The saved SQL is longer than a person may write, and a new connection still reads the view under the service's limits."""
        names = [f"{col:03}" + "\u3042" * 84 for col in range(254)]
        self.edit([names, [str(col) for col in range(254)]])
        self.source("Wide", "Sheet1!A1:IT2")
        self.source("Small", "Sheet1!A1:B2")
        self.view("Everything", "SELECT * FROM Wide")
        self.assertGreater(len(self.stored("Everything")["sql"].encode()), 65536)
        self.reopen()
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            query_sql.configure(db)
            row = db.execute("SELECT * FROM Everything").fetchone()
            self.assertEqual((len(row), row[1], row[254]), (256, 0, 253))
            with self.assertRaises((sqlite3.Error, sqlite3.DataError)):
                db.execute("SELECT * FROM Everything --" + "x" * 65536)
        before = self.definitions()
        # Two copies with a prefix and an alias for every column do not fit any more.
        with self.assertRaisesRegex(EngineError, "Select fewer columns|256 columns"):
            mutate(self.book, action="view_save", view="Everything", sql="SELECT a.*, b.* FROM Wide a JOIN Wide b ON b._row=a._row")
        self.assertEqual(self.definitions(), before)

    def test_a_view_can_read_a_with_query_many_times(self):
        self.data()
        columns = ", ".join(f"(SELECT sum(Qty) FROM sums) AS a{at}" for at in range(30))
        often = f"WITH sums AS (SELECT Region, sum(Qty) AS Qty FROM Sales GROUP BY Region) SELECT {columns}"
        self.view("Often", often)
        self.settled()
        total = self.outside("SELECT sum(Qty) FROM Sales")[0]
        self.assertEqual(set(self.outside("SELECT * FROM Often")[0]), set(total))
        read = self.book.query_jobs().run_once(self.stored("Often")["id"], state=self.book.state(), cancel_event=threading.Event(), seconds=20, max_rows=10, view=True)
        self.assertEqual([tuple(row) for row in read["rows"]], [total * 30])
        # SQLite 3.54 counts the copies before it looks at the expressions in a view. Those must not become deeper because of that.
        before = self.definitions()
        for sql in (often, "SELECT Qty"):
            for depth in (90, 110):
                with self.subTest(sql=sql[:10], depth=depth):
                    deep = f"{sql}, {'+'.join(['1'] * depth)} AS deep" + ("" if sql is often else " FROM Sales")
                    if depth == 90:
                        saved_views.preview(self.book, dict(name="Deep", sql=deep, expected_state=self.book.state()))
                    else:
                        with self.assertRaisesRegex(EngineError, r"Expression tree is too large \(maximum depth 100\)") as caught:
                            self.view("Deep", deep)
                        self.assertEqual(caught.exception.body["code"], "VIEW_LIMIT")
        self.assertEqual(self.definitions(), before)

    # --- The first view ---

    def test_the_first_view_upgrades_a_workbook_without_sources(self):
        for convert in (False, True):
            with self.subTest(convert=convert):
                if convert:
                    self.book.close()
                    self.path.unlink()
                    self.start(create=True)
                mutate(self.book, action="table_create", name="Orders", columns=[{"name": "Code"}, {"name": "Amount", "type": "number"}])
                mutate(self.book, action="table_insert", table="Orders", rows=[{"Code": "a", "Amount": 1.5}])
                review = query_views.preview(self.book, dict(name="My query", sql="SELECT Code FROM Orders", parameters=[], expected_state=self.book.state()))
                query = mutate(self.book, action="query_save", review_digest=review["review_digest"], **review["source_request"])["query"]["id"]
                request = dict(action="view_save", name="Codes", **(dict(query="my query") if convert else dict(sql="SELECT Code FROM Orders")))
                before = self.definitions()
                self.assertLess(before[2][0], 18)
                for part in ("sync", "_describe"):
                    failing = mock.patch.object(saved_views if part == "sync" else live_sources, "sync" if part == "sync" else "at_start",
                                                side_effect=EngineError("BROKEN", "Injected"))
                    with failing:
                        self.refuses("BROKEN", **request)
                    self.assertEqual(self.definitions(), before)
                self.reopen()
                result = mutate(self.book, **request)
                self.assertEqual(self.definitions()[2], (18,))
                self.assertEqual(self.outside("SELECT * FROM Codes"), [("a",)])
                self.assertEqual(result.get("query_converted"), query if convert else None)
                self.assertEqual([item["name"] for item in self.book.info()["queries"]], [] if convert else ["My query"])
                self.reopen()
                self.assertEqual(self.outside("SELECT * FROM Codes"), [("a",)])

    def test_converting_a_saved_query(self):
        self.orders()

        def save(name, sql, parameters=()):
            review = query_views.preview(self.book, dict(name=name, sql=sql, parameters=list(parameters), expected_state=self.book.state()))
            return mutate(self.book, action="query_save", review_digest=review["review_digest"], **review["source_request"])["query"]["id"]
        save("Typed", "SELECT Code FROM Orders WHERE Code=:code", [dict(name="code", type="text")])
        self.refuses("VIEW_PARAMETERS", action="view_save", name="Typed", query="Typed")
        save("New", "SELECT iif(Amount>1,1,2) AS a FROM Orders")
        self.refuses("VIEW_NOT_PORTABLE", action="view_save", name="New", query="New")
        charted = save("Charted", "SELECT Code, Amount FROM Orders")
        source = dict(kind="query", query=charted)
        mutate(self.book, action="chart_create", sheet="Sheet1", name="Amounts", anchor=dict(row=1, col=1), size=dict(width=400, height=300), spec=dict(
            spec_version=1,
            type="column", categories=dict(source=dict(source, column="Code")),
            series=[dict(name=dict(text="Amount"), values=dict(source=dict(source, column="Amount")))]))
        result = mutate(self.book, action="view_save", name="Charted", query=charted)
        self.assertEqual((result["query_converted"], len(result["charts_converted"])), (charted, 1))
        self.assertEqual({item["name"] for item in self.book.info()["queries"]}, {"New", "Typed"})
        # The query can change on the way. The check names the charts that would lose what they show.
        changed = save("Changed", "SELECT Code, Amount FROM Orders")
        source = dict(kind="query", query=changed)
        mutate(self.book, action="chart_create", sheet="Sheet1", name="Later", anchor=dict(row=20, col=1), size=dict(width=400, height=300), spec=dict(
            spec_version=1, type="column", categories=dict(source=dict(source, column="Code")),
            series=[dict(name=dict(text="Amount"), values=dict(source=dict(source, column="Amount")))]))
        request = dict(name="Changed", query=changed, sql="SELECT Code FROM Orders")
        self.assertEqual([chart["name"] for chart in saved_views.preview(self.book, dict(request, expected_state=self.book.state()))["charts"]], ["Later"])
        request["sql"] = "SELECT Code, Amount FROM Orders WHERE Amount > 1"
        self.assertEqual(saved_views.preview(self.book, dict(request, expected_state=self.book.state()))["charts"], [])
        result = mutate(self.book, action="view_save", **request)
        self.assertEqual((result["query_converted"], len(result["charts_converted"])), (changed, 1))
        self.assertEqual(saved_views.find(self.book.db, "Changed")["sql"], request["sql"])

    # --- Compiling and the lock ---

    def test_new_sql_never_compiles_while_the_workbook_is_locked(self):
        self.data()
        self.view("A", "SELECT Region FROM Sales")
        real, held = saved_views.define, []

        def watched(name, sql, *arguments, written=True, **options):
            if written:  # Text that this service has not compiled before.
                held.append(self.book.lock._is_owned())
            return real(name, sql, *arguments, written=written, **options)
        with mock.patch.object(saved_views, "define", watched):
            self.view("B", "SELECT Qty FROM Sales")
            identity = self.stored("A")["id"]
            self.answer([dict(view=identity, action="edit", sql="SELECT Code AS Region FROM Sales")], action="columns_delete", start=2)
        self.assertGreaterEqual(len(held), 2)
        self.assertEqual(set(held), {False})

    def test_ordinary_edits_do_not_check_views(self):
        self.data()
        self.view("A", "SELECT Region FROM Sales")
        with mock.patch.object(saved_views, "resolve", side_effect=AssertionError("checked")):
            self.edit([["c9", "North", "7"]], 3, 1)
            mutate(self.book, action="rows_insert", start=3)
            mutate(self.book, action="undo")
            mutate(self.book, action="undo")


class TableTests(ViewCase):
    """Views over structured tables, whose rebuild SQLite would refuse while a view reads them."""

    def test_adding_a_column_works_with_nested_and_broken_views(self):
        self.orders()
        self.data()
        self.view("Elsewhere", "SELECT Region FROM Sales")
        self.direct("DELETE FROM dh_relational WHERE kind='name'")  # Another program takes the range of the source away.
        self.assertIn("name was deleted", self.attention("Elsewhere"))
        self.direct("DROP VIEW Joined", "CREATE VIEW Joined AS SELECT lost FROM nowhere")
        columns = table(self.book.db, "Orders")["columns"]
        receipt = mutate(self.book, **self.table_change("Orders", [*columns, {"name": "Note"}]))
        self.assertNotIn("view_changes", receipt)
        self.assertEqual(self.outside("SELECT * FROM Named"), [("Ann", 1.5)])
        # The view that another program changed is back as that program left it.
        self.assertEqual(self.outside("SELECT sql FROM sqlite_schema WHERE name='Joined'"), [("CREATE VIEW Joined AS SELECT lost FROM nowhere",)])
        mutate(self.book, action="view_restore", view="Joined")
        self.assertEqual(self.outside("SELECT * FROM Joined"), [("Ann",)])
        self.reopen()

    def test_a_failure_while_the_views_come_back_restores_everything(self):
        self.orders()
        change = self.table_change("Orders", [*table(self.book.db, "Orders")["columns"], {"name": "Note"}])
        before, rows = self.definitions(), self.outside("SELECT * FROM Named")
        with mock.patch.object(saved_views, "sync", side_effect=EngineError("BROKEN", "Injected")):
            self.refuses("BROKEN", **change)
        self.assertEqual((self.definitions(), self.outside("SELECT * FROM Named")), (before, rows))
        # SQLite itself refuses to create a view again: the table is rebuilt by then.
        real, done = table_schema.quote, []

        def quote(name):
            if name == "Orders" and done and done[-1] == "Orders":
                raise sqlite3.OperationalError("Injected")
            done.append(name)
            return real(name)
        with mock.patch.object(table_schema, "quote", quote), self.assertRaises(EngineError):
            mutate(self.book, **change)
        self.assertEqual((self.definitions(), self.outside("SELECT * FROM Named")), (before, rows))
        mutate(self.book, **change)
        self.assertEqual(self.outside("SELECT * FROM Named"), rows)

    def test_names_are_followed_and_losses_ask(self):
        self.orders()
        code, amount = table(self.book.db, "Orders")["columns"]
        receipt = mutate(self.book, **self.table_change("Orders", [dict(code, name="Id"), amount], name="Deals"))
        self.assertEqual({item["name"] for item in receipt["view_changes"]}, {"Sums", "Joined"})
        self.assertEqual(self.outside("SELECT * FROM Named"), [("Ann", 1.5)])
        self.assertIn('FROM Deals AS Orders JOIN Staff ON Orders."Id" = Staff."Code"', self.stored("Joined")["sql"])
        code, amount = table(self.book.db, "Deals")["columns"]
        for request, problem in (
                (self.table_change("Deals", [code], drop_columns=[amount["id"]]), "Calculates with Amount"),
                (self.table_change("Deals", [code, dict(amount, type="text")], conversion_policy="invariant"), "Depends on the type of Amount"),
                (dict(action="table_drop", table="Deals", allow_data_loss=True), "Reads Deals, which is being deleted")):
            with self.subTest(problem=problem):
                review = self.review(**request)
                self.assertEqual(next(view["problem"] for view in review["views"] if view["name"] == "Sums"), problem)
                self.assertEqual(next(view["status"] for view in review["views"] if view["name"] == "Named"), "waiting")
        ids = {name: self.stored(name)["id"] for name in ("Sums", "Named", "Joined")}
        self.answer([dict(view=identity, action="delete") for identity in ids.values()], action="table_drop", table="Deals", allow_data_loss=True)
        self.assertEqual(self.book.info()["views"], [])
        self.reopen()

    def test_an_ambiguous_new_column_asks(self):
        self.orders()
        review = self.review(**self.table_change("Orders", [*table(self.book.db, "Orders")["columns"], {"name": "Name"}]))
        self.assertEqual([(view["name"], view["problem"]) for view in review["views"]],
                         [("Joined", "Uses Name, and more than one table would have that column. Name the table in the SQL")])


class OutsideChangeTests(ViewCase):
    def setUp(self):
        super().setUp()
        self.data()
        self.view("ByRegion", "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region")
        self.view("Best", "SELECT Region FROM ByRegion ORDER BY Total DESC LIMIT 1")
        self.view("Codes", "SELECT Code FROM Sales")
        self.settled()

    def test_an_altered_view_is_reported_and_restored(self):
        good = self.definitions()
        for statements in (["DROP VIEW ByRegion"], ["DROP VIEW ByRegion", "CREATE VIEW ByRegion AS SELECT 'x' AS Region, 1 AS Total"]):
            for reopened in (True, False):
                with self.subTest(statements=len(statements), reopened=reopened):
                    self.direct(*statements)
                    if reopened:
                        self.reopen()
                    self.assertIn("another program changed or deleted its SQLite view", self.attention("ByRegion"))
                    self.assertIn("View Best cannot be read: View ByRegion needs attention", self.attention("Best"))
                    self.assertIsNone(self.attention("Codes"))
                    self.assertFalse(next(item for item in self.book.info()["views"] if item["name"] == "Best")["external_ready"])
                    self.edit([["5"]], 9, 9)  # An unrelated edit neither asks nor puts the view back.
                    self.assertIn("needs attention", self.attention("ByRegion"))
                    self.refuses("VIEW_UNCHANGED", action="view_restore", view="Codes")
                    self.refuses("VIEW_BROKEN", action="view_save", name="More", sql="SELECT Region FROM ByRegion")
                    mutate(self.book, action="view_restore", view="ByRegion")
                    self.assertIsNone(self.attention("Best"))
                    self.assertEqual(self.definitions()[1], good[1])
                    self.edit([[""]], 9, 9)
                    self.settled()

    def test_a_header_that_another_program_changed_breaks_only_its_views(self):
        sheet = self.outside("SELECT id FROM sheets")[0][0]
        header = f"UPDATE cells SET source='{{}}' WHERE sheet_id='{sheet}' AND row=1 AND col=2"
        self.direct(header.format(""))
        for _ in range(2):
            self.assertIn("View ByRegion needs attention: Region is no longer there. The view groups by Region and shows Region", self.attention("ByRegion"))
            self.assertIsNone(self.attention("Codes"))
            self.reopen()
        receipt = self.edit([["1"]], 9, 9)
        self.assertIn("groups by Region", " ".join(receipt["source_notices"]))
        self.assertEqual(self.book.undo[-1][1].keys(), {(sheet, 9, 9)})  # Undo does not bring back what the other program changed.
        for sql in ("SELECT * FROM ByRegion", "SELECT * FROM Best", "SELECT count(*) FROM ByRegion"):
            with self.assertRaisesRegex(sqlite3.Error, "View ByRegion needs attention"):
                self.outside(sql)
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM Codes")[0], ("c1",))
        self.reopen()
        self.assertIn("needs attention", self.attention("ByRegion"))
        self.edit([["2"]], 9, 9)
        # Another column with that name is not the one the view used.
        self.edit([["Region"]], 1, 3)
        self.assertIn("needs attention", self.attention("ByRegion"))
        self.edit([["Qty"]], 1, 3)
        # With the name back on the same column, nobody has to repair the view.
        receipt = self.edit([["Region"]], 1, 2)
        self.assertEqual(receipt["view_notice"], "1 view can be read again.")
        self.assertIsNone(self.attention("Best"))
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM Best"), [("West",)])

    def test_columns_that_another_program_moved_need_attention(self):
        sheet = self.outside("SELECT id FROM sheets")[0][0]
        rows = [["Total", "Code", "Region", "Qty"], *([f"=D{r}*5", *line[:3]] for r, line in enumerate(DATA[1:], 2))]
        write = [f"INSERT INTO cells(sheet_id,row,col,source,kind) VALUES('{sheet}',{r},{c},'{text}','auto') ON CONFLICT DO UPDATE "
                 "SET source=excluded.source,kind='auto'"
                 for r, line in enumerate(rows, 1) for c, text in enumerate(line, 1)]
        self.view("Marks", "SELECT _row FROM Sales")
        before, sql = {column["name"]: column["id"] for column in self.definition()["columns"]}, self.stored("ByRegion")["sql"]
        self.direct(*write)
        for _ in range(2):  # Before and after DataHorizon accepts the change.
            self.assertIn("Region, Total are now the names of other columns. Check the view and save it again", self.attention("ByRegion"))
            self.assertIsNotNone(self.attention("Best"))
            self.assertIsNone(self.attention("Marks"))
            receipt = self.edit([["1"]], 9, 9)
        self.assertEqual({column["name"]: column["id"] for column in self.definition()["columns"]}, before)
        self.assertEqual(self.stored("ByRegion")["sql"], sql)
        # Nothing but the user can say what the names mean: neither another edit nor another order brings the view back.
        self.edit([["Sum"]], 1, 1)
        self.edit([["Total"]], 1, 1)
        self.reopen()
        self.assertIn("names of other columns", self.attention("ByRegion"))
        self.settled()
        for view in ("ByRegion", "Best"):
            with self.assertRaisesRegex(sqlite3.Error, "names of other columns"):
                self.outside(f"SELECT * FROM {view}")
        receipt = mutate(self.book, action="view_save", view="ByRegion", sql=sql)
        self.assertNotIn("view_changes", receipt)
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM ByRegion"), [("East", 15), ("West", 30)])
        self.assertEqual(self.outside("SELECT * FROM Best"), [("West",)])

    def test_a_column_that_another_program_replaced_while_others_moved_is_no_rename(self):
        self.view("Marks", "SELECT Total FROM Sales")
        self.settled()
        sheet, sql = self.outside("SELECT id FROM sheets")[0][0], self.stored("Codes")["sql"]
        header = f"UPDATE cells SET source='{{}}' WHERE sheet_id='{sheet}' AND row=1 AND col={{}}"
        self.direct(*(header.format(name, col) for col, name in enumerate(("Discount", "Qty", "Region"), 1)))
        for _ in range(2):  # Before and after DataHorizon accepts the change.
            self.assertIn("View Codes needs attention: Code is no longer there. The view shows Code", self.attention("Codes"))
            self.assertIn("Region is now the name of another column. Check the view and save it again", self.attention("ByRegion"))
            self.assertIsNone(self.attention("Marks"))
            self.edit([["1"]], 9, 9)
        self.assertEqual(self.stored("Codes")["sql"], sql)
        # Only the user can say that this column has the codes again.
        self.edit([["Code"]], 1, 1)
        self.assertIsNotNone(self.attention("Codes"))
        mutate(self.book, action="view_save", view="Codes", sql=sql)
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM Codes"), [("c1",), ("c2",), ("c1",)])

    def test_a_view_recovers_only_when_every_name_means_its_old_column(self):
        sheet = self.outside("SELECT id FROM sheets")[0][0]
        self.edit([["Id", "Name"], ["c1", "Ann"]], 1, 11)
        self.source("People", "Sheet1!K1:L2")
        self.view("Both", "SELECT Code, Qty AS q, Total AS t, Name AS n FROM Sales, People WHERE Region IS NOT NULL")
        self.settled()
        good = [("c1", 2, 10, "Ann"), ("c2", 3, 15, "Ann"), ("c1", 4, 20, "Ann")]
        clear = f"UPDATE cells SET source='' WHERE sheet_id='{sheet}' AND row=1 AND col=2"
        exchange = dict(step=[((1, 3), "x"), ((1, 4), "Qty"), ((1, 3), "Total")], back=[((1, 3), "x"), ((1, 4), "Total"), ((1, 3), "Qty")])
        across = dict(step=[((1, 3), "x"), ((1, 12), "Qty"), ((1, 3), "Name")], back=[((1, 3), "x"), ((1, 12), "Name"), ((1, 3), "Qty")])
        for steps in (exchange, across):
            self.direct(clear)
            self.edit([["1"]], 9, 9)
            for (row, col), text in steps["step"]:
                self.edit([[text]], row, col)
            receipt = self.edit([["Region"]], 1, 2)
            self.assertNotIn("Both", [view["name"] for view in receipt.get("view_changes", ())])
            self.assertIn("View Both needs attention: Region is no longer there. The view filters by Region", self.attention("Both"))
            for (row, col), text in steps["back"]:
                receipt = self.edit([[text]], row, col)
            self.assertEqual(receipt["view_notice"].split(". ")[-1], "1 view can be read again.")
            self.settled()
            self.settled("People")
            self.assertEqual(self.outside("SELECT * FROM Both"), good)
        # Exchanged in one step, only the user knows which column is which.
        self.direct(clear)
        self.edit([["1"]], 9, 9)
        for header in (["", "Total", "Qty"], ["Region", "Total", "Qty"], ["Region", "Qty", "Total"]):
            self.edit([header], 1, 2)
            self.assertIn("needs attention", self.attention("Both"))

    def test_a_rename_by_another_program_is_followed(self):
        self.direct("UPDATE cells SET source='Area' WHERE row=1 AND col=2")
        self.assertIsNone(self.attention("ByRegion"))
        receipt = self.edit([["1"]], 9, 9)
        self.assertIn("View ByRegion was updated after a change by another program", receipt["source_notices"])
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM Best"), [("West",)])
        self.assertIn('GROUP BY "Area"', self.stored("ByRegion")["sql"])

    def test_a_view_heals_when_its_column_comes_back(self):
        view, source = self.stored("Codes"), self.definition()
        names = [[source["id"], column["id"], column["name"].lower()] for column in source["columns"] if column["name"] == "Code"]
        broken = dict(view, problem="View Codes needs attention: test", names=names)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE dh_relational SET payload=? WHERE id=?", (json.dumps(broken), view["id"]))
        with self.book.lock:
            self.book.refresh()
        self.assertIn("another program changed", self.attention("Codes"))  # Its SQLite view does not match any more.
        self.edit([["Code", "Place"]], 1, 1)
        self.assertIsNone(self.attention("Codes"))
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM Codes")[0], ("c1",))

    def test_a_definition_that_another_program_broke_does_not_block_the_workbook(self):
        good = self.stored("Codes")
        for sql in ("SELECT Lost FROM Sales", "SELECT iif(Qty,1,2) FROM Sales", 'SELECT "Region" AS Code FROM Missing'):
            with self.subTest(sql=sql):
                broken = dict(good, sql=sql)
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("UPDATE dh_relational SET payload=? WHERE id=?", (json.dumps(broken), good["id"]))
                    db.execute("DROP VIEW Codes")
                    db.execute(saved_views.create_sql(broken))
                self.reopen()
                self.assertIn("View Codes needs attention", self.attention("Codes"))
                self.assertIsNone(self.attention("Best"))
                self.edit([["1"]], 9, 9)
                with self.assertRaisesRegex(sqlite3.Error, "View Codes needs attention"):
                    self.outside("SELECT * FROM Codes")
                mutate(self.book, action="view_save", view="Codes", sql=good["sql"])
                self.settled()
        with self.assertRaises(EngineError) as caught:
            self.direct("CREATE VIEW Stranger AS SELECT 1 AS x")
        self.assertEqual(caught.exception.body["code"], "SCHEMA_CHANGED")
        self.direct("DROP VIEW Stranger")

    def test_a_name_that_came_later_does_not_disturb_a_view(self):
        """A WITH query keeps its meaning when a table or source gets its name."""
        self.view("Inner", "WITH Later AS (SELECT Code FROM Sales) SELECT count(*) AS n FROM Later")
        mutate(self.book, action="table_create", name="Later", columns=[{"name": "Code"}])
        self.reopen()
        self.assertIsNone(self.attention("Inner"))
        self.edit([["Id"]], 1, 1)
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM Inner"), [(3,)])
        self.assertIn('"Id" AS "Code"', self.stored("Inner")["sql"])

    def test_another_sqlite_can_name_expressions_differently(self):
        """The file holds the names of result columns, so a new SQLite version does not make a view need attention."""
        self.view("Unnamed", "SELECT upper(Region), count(*) FROM Sales GROUP BY 1")
        real = saved_views.Shape.compile

        def renamed(shape, sql):
            program, labels = real(shape, sql)
            return program, [f"column {number}" for number, _ in enumerate(labels)]
        with mock.patch.object(saved_views.Shape, "compile", renamed):
            self.reopen()
            self.assertIsNone(self.attention("Unnamed"))
            self.edit([["Area"]], 1, 2)
        self.assertEqual([column["name"] for column in self.stored("Unnamed")["columns"]], ["upper(Region)", "count(*)"])
        self.settled()
        self.assertEqual(sorted(self.outside('SELECT "upper(Region)" FROM Unnamed')), [("EAST",), ("WEST",)])

    def test_a_missing_column_is_never_read_as_text(self):
        """SQLite reads a name in double quotes that it does not know as text, which would be a wrong result."""
        self.view("Quoted", 'SELECT "Region" FROM Sales')
        self.settled()
        self.direct("UPDATE cells SET source='' WHERE row=1 AND col=2")
        self.edit([["1"]], 9, 9)
        with self.assertRaisesRegex(sqlite3.Error, "View Quoted needs attention: Region is no longer there. The view shows Region"):
            self.outside("SELECT * FROM Quoted")


class HistoryTests(ViewCase):
    def setUp(self):
        super().setUp()
        self.data()
        self.view("ByRegion", "SELECT Region, sum(Total) AS Total FROM Sales GROUP BY Region")

    def test_an_edit_over_the_history_budget_asks_first(self):
        self.edit([["1"]], 9, 9)
        fix = [dict(view=self.stored("ByRegion")["id"], action="edit", sql="SELECT Code AS Region, 1 AS Total FROM Sales")]
        with mock.patch.object(engine, "MAX_HISTORY_BYTES", 120):
            for request in (dict(action="rows_insert", start=2), dict(action="sheet_rename", sheet="Sheet1", name="Other")):
                state, before = self.book.state(), self.definitions()
                with self.assertRaises(EngineError) as caught:
                    mutate(self.book, **request)
                body = caught.exception.body
                self.assertEqual((body["code"], body["outcome"], body["clears_history"], body["expected_state"]),
                                 ("LARGE_STRUCTURE_CONFIRMATION_REQUIRED", "rejected", True, state))
                self.assertEqual((self.book.state(), self.definitions(), len(self.book.undo)), (state, before, 1))
                self.assertIsNone(self.book.db.execute("SELECT 1 FROM operations WHERE id=?", (body["operation_id"],)).fetchone())
            digest = self.review(action="columns_delete", start=2)["digest"]
            request = dict(action="columns_delete", start=2, operation_id="same", expected_state=self.book.state(), view_review=dict(digest=digest, fixes=fix))
            with self.assertRaises(EngineError) as caught:
                self.book.mutate(request)
            self.assertEqual(caught.exception.body["code"], "LARGE_STRUCTURE_CONFIRMATION_REQUIRED")
            # The answer keeps the operation ID.
            self.assertEqual(self.book.mutate(dict(request, confirm_large_structure=True))["outcome"], "committed")
        self.assertEqual((self.book.undo, self.book.redo), ([], []))
        self.refuses("NO_HISTORY", action="undo")

    def test_undo_of_a_structural_edit_does_not_check_validation_again(self):
        """A rule can come after the values that it does not allow. They must not get lost with a row, a column or a sheet."""
        self.edit([["500"]], 3, 3)
        mutate(self.book, action="sheet_add", name="Other")
        mutate(self.book, action="validation_set", sheet="Sheet1", ranges=[[2, 3, 4, 3]], type="whole", operator="between", formula1="1", formula2="99")
        view = self.stored("ByRegion")["id"]
        edit = dict(view=view, action="edit", sql="SELECT Code AS Region, 1 AS Total FROM Sales")

        def everything():
            return [self.outside(f"SELECT * FROM {name} ORDER BY 1,2,3") for name in ("sheets", "cells", "dh_objects", "dh_relational")]
        for request, fix in ((dict(action="rows_delete", start=3), None), (dict(action="columns_insert", start=1), None),
                             (dict(action="columns_delete", start=2, count=3), edit), (dict(action="sheet_delete"), dict(view=view, action="delete"))):
            with self.subTest(action=request["action"]):
                before = everything()
                if fix:
                    self.answer([fix], sheet="Sheet1", **request)
                else:
                    mutate(self.book, sheet="Sheet1", **request)
                after = everything()
                for action, state in (("undo", before), ("redo", after), ("undo", before)):
                    mutate(self.book, action=action)
                    self.assertEqual(everything(), state)
        self.settled()
        self.assertEqual(self.outside("SELECT max(Qty) FROM Sales"), [(500,)])
        # What a handler writes meanwhile is checked. This one writes text into H1.
        mutate(self.book, action="validation_set", sheet="Sheet1", ranges=[[1, 8, 1, 8]], type="whole", operator="between", formula1="1", formula2="99")
        mutate(self.book, action="rows_insert", start=1)
        self.book.handler = HOOK
        self.refuses("VALIDATION_FAILED", action="undo")
        self.book.handler = None
        mutate(self.book, action="undo")

    def test_undo_goes_on_after_a_handler_changed_what_undo_put_back(self):
        """The handler writes into H1: the header of a source, and a cell with formatted text that the edit moved."""
        self.edit([["Kind", "Mark"], ["x", "1"], ["y", "2"]], 1, 7)
        self.source("Marks", "Sheet1!G1:H3")
        self.view("Seen", "SELECT Mark, Kind FROM Marks")
        mutate(self.book, action="rich_text_set", sheet="Sheet1", row=1, col=8, runs=[dict(start=0, end=2, style=dict(bold=True))])

        def everything():
            return [self.outside(f"SELECT * FROM {name} ORDER BY 1,2,3") for name in ("sheets", "cells", "dh_objects", "dh_relational",
                                                                                      "dh_cell_attachments")]
        for request in (dict(action="rows_delete", start=3), dict(action="columns_insert", start=1)):
            with self.subTest(action=request["action"]):
                before = everything()
                mutate(self.book, sheet="Sheet1", **request)
                after = everything()
                self.book.handler = HOOK
                receipt = mutate(self.book, action="undo")
                self.book.handler = None
                self.assertEqual(receipt["view_notice"], "Renamed Mark to after:undo. 1 view updated.")
                self.assertEqual(self.outside("SELECT * FROM pragma_table_info('Seen')")[0][1], "Mark")
                changed = everything()
                self.assertNotEqual(changed, before)
                for action, state in (("redo", after), ("undo", changed), ("redo", after), ("undo", changed)):
                    receipt = mutate(self.book, action=action)
                    self.assertNotIn("source_notices", receipt)  # No other program changed anything.
                    self.assertEqual(everything(), state)
                self.edit([["Mark"]], 1, 8)
                mutate(self.book, action="rich_text_set", sheet="Sheet1", row=1, col=8, runs=[dict(start=0, end=2, style=dict(bold=True))])
        self.reopen()

    def test_the_summary_says_what_a_new_name_replaces(self):
        with mock.patch.object(saved_views, "MAX_EXPANDED", len(self.stored("ByRegion")["sql"])):
            review = self.review(action="source_save", source="Sales", name="SalesOfThisYear")
        self.assertEqual(review["summary"], "Sales becomes SalesOfThisYear. This affects 1 view")

    def test_a_structural_edit_beside_every_source_still_clears_undo(self):
        mutate(self.book, action="sheet_add", name="Other")
        self.edit([["1"]], 9, 9)
        self.assertEqual(len(self.book.undo), 1)
        mutate(self.book, action="rows_insert", sheet="Other", start=1)
        self.assertEqual(self.book.undo, [])

    def test_a_structural_step_joins_the_history(self):
        before = self.definitions()
        self.edit([["9"]], 2, 3)
        mutate(self.book, action="rows_insert", start=1)
        self.edit([["Area"]], 2, 2)
        mutate(self.book, action="columns_insert", start=1, label="Room")
        self.assertEqual([entry[0] for entry in self.book.undo], ["Edit", "Insert rows", "Edit", "Room"])
        done = self.definitions()
        for _ in range(4):
            mutate(self.book, action="undo")
        self.assertEqual(self.definitions(), before)
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM ByRegion"), [("East", 15), ("West", 30)])
        for _ in range(4):
            mutate(self.book, action="redo")
        self.assertEqual(self.definitions(), done)

    def test_a_failed_structural_undo_changes_nothing(self):
        mutate(self.book, action="rows_insert", start=1)
        before, entries = self.definitions(), len(self.book.undo)
        for name in ("sync", "apply_shapes"):
            with mock.patch.object(saved_views, name, side_effect=EngineError("TIMEOUT", "Injected")):
                self.refuses("TIMEOUT", action="undo")
        with closing(sqlite3.connect(self.path, isolation_level=None)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM cells").fetchone()
            self.refuses("OUTCOME_UNKNOWN", action="undo")
        self.assertEqual((self.definitions(), len(self.book.undo), self.book.redo), (before, entries, []))
        mutate(self.book, action="undo")
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM ByRegion"), [("East", 15), ("West", 30)])

    def test_undo_restores_everything_that_belongs_to_the_sheet(self):
        """Styles, names, tables, charts, merges, sizes, comments, validation, conditional formats and their order."""
        add = lambda action, **arguments: mutate(self.book, action=action, sheet="Sheet1", **arguments)  # noqa: E731
        add("sheet_table_save", name="Side", r1=1, c1=6, r2=3, c2=7)
        add("name_save", name="Place", reference="Sheet1!B2:B4")
        add("merge_cells", r1=6, c1=2, r2=6, c2=3)
        add("comment_add", row=3, col=2, text="Why?", author="A")
        add("hyperlink_set", row=4, col=1, target="https://example.org")
        add("validation_set", ranges=[[2, 3, 4, 3]], type="whole", operator="between", formula1="1", formula2="99")
        add("conditional_format_set", ranges=[[2, 4, 4, 4]], type="colorScale")
        add("sheet_styles_set", axis="row", ranges=[[3, 3]], style=dict(italic=True))
        add("metadata_set", namespace="presentation", id="view", payload=dict(rows={"2": 40}, columns={"1": 90}))
        add("fixed_array_set", r1=8, c1=1, r2=9, c2=1, formula="=C2:C3")
        mutate(self.book, action="sheet_add", name="Other")
        mutate(self.book, action="edit", sheet="Other", cells=[dict(row=1, col=1, source="=SUM(Sheet1!C2:C4)")])
        self.settled()
        tables = ("sheets", "cells", "dh_objects", "dh_relational", "dh_cell_attachments")

        def everything():
            return [self.outside(f"SELECT * FROM {name} ORDER BY 1,2,3") for name in tables] + [self.outside("SELECT name,sql FROM sqlite_schema ORDER BY 1")]
        for request in (dict(action="rows_insert", start=3), dict(action="rows_delete", start=3, count=2), dict(action="columns_insert", start=2),
                        dict(action="columns_delete", start=1), dict(action="sheet_rename", name="Renamed"), dict(action="sheet_delete")):
            with self.subTest(action=request["action"]):
                before = everything()
                fixes = [dict(view=self.stored("ByRegion")["id"], action="delete")]
                if request["action"] == "sheet_delete":
                    self.answer(fixes, sheet="Sheet1", **request)
                else:
                    mutate(self.book, sheet="Sheet1", **request)
                after = everything()
                self.assertNotEqual(after, before)
                for action, state in (("undo", before), ("redo", after), ("undo", before)):
                    mutate(self.book, action=action)
                    self.assertEqual(everything(), state)
                self.settled()
                self.assertEqual(self.outside("SELECT * FROM ByRegion"), [("East", 15), ("West", 30)])
                self.book.wait_for_calculation(timeout=30)
                self.assertEqual(self.book.read("Other", dict(r1=1, c1=1, r2=1, c2=1))["cells"][0]["value"], 9)
        self.reopen()

    def test_handlers_and_macros_take_part(self):
        self.book.handler = HOOK
        mutate(self.book, action="rows_insert", start=9)
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 1, 8)["source"], "after:rows_insert")
        mutate(self.book, action="undo")
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 1, 8)["source"], "after:undo")
        self.book.handler = Path(__file__).parent / "fixtures" / "validation_hook.py"
        self.refuses("UNSUPPORTED_HOOK_SCOPE", action="redo")  # This handler does not expect structural events.
        self.book.handler = None
        source = "def run(ctx):\n    ctx.set('Sheet1!B1', '')\n    return 1\n"
        mutate(self.book, action="module_save", name="Clear", source=source, macros=[dict(name="run", parameters=[], result=dict(type="integer"))],
               fingerprint=fingerprint(self.book.db))
        self.book.approved_code = frozenset([activation(self.book)["activation_key"]])
        request = dict(action="macro_run", module="Clear", macro="run", fingerprint=fingerprint(self.book.db))
        review = self.review(**request)
        self.assertEqual(review["views"][0]["problem"], "Groups by Region and shows Region")
        self.answer([dict(view=review["views"][0]["view"], action="edit", sql="SELECT Code AS Region, 1 AS Total FROM Sales")], **request)
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM ByRegion")[0], ("c1", 1))

    def test_a_large_structural_edit_asks_too(self):
        phases = []

        def large(**request):
            return self.book.mutate(dict(request, operation_id="large", expected_state=self.book.state(), confirm_large_structure=True),
                                    large_structure_progress=phases.append)
        before = self.definitions()
        with self.assertRaises(EngineError) as caught:
            large(action="columns_delete", start=2)
        review = caught.exception.body["review"]
        self.assertEqual(self.definitions(), before)
        large(action="columns_delete", start=2, view_review=dict(digest=review["digest"], fixes=[
            dict(view=review["views"][0]["view"], action="edit", sql="SELECT Code AS Region, sum(Total) AS Total FROM Sales GROUP BY 1")]))
        self.assertEqual(self.book.undo, [])
        self.settled()
        self.assertEqual(self.outside("SELECT * FROM ByRegion"), [("c1", 30), ("c2", 15)])


class QueryTests(ViewCase):
    query, fails = SourceQueryTests.query, SourceQueryTests.fails

    def setUp(self):
        from datahorizon.query_jobs import QueryJobs
        super().setUp()
        self.jobs, self.count = QueryJobs(self.book), 0
        self.addCleanup(lambda: self.jobs.close())

    def test_queries_inside_datahorizon_show_what_the_grid_shows(self):
        self.edit([["Item", "Qty", "Total"], ["a", "2", "=SEQUENCE(2,1)"], ["b", "3", ""], ["c", "#N/A", "7"]])
        self.source(reference="Sheet1!A1:C4")
        self.view("Items", "SELECT Item, Qty, Total FROM Sales")
        self.view("Sums", "SELECT sum(Total) AS T, count(*) AS n FROM Items")
        self.assertEqual(self.query("SELECT * FROM Sums"), [(10, 3)])
        self.assertEqual(self.query("SELECT i.Qty FROM Items i ORDER BY Item"), [(2,), (3,), (None,)])
        self.assertEqual([(entry["name"], entry["count"]) for entry in self.result["source_errors"]], [("Sales", 1)])
        self.assertIn("filled by the formula in C2", self.settled())
        with self.assertRaisesRegex(sqlite3.Error, "filled by the formula"):
            self.outside("SELECT * FROM Sums")
        self.assertIn("filled by the formula", [item for item in saved_views.summaries(self.book) if item["name"] == "Sums"][0]["external_reason"])

    def test_internal_tables_stay_private_behind_views(self):
        self.data()
        self.view("Codes", "SELECT Code FROM Sales")
        self.fails("SQL_DENIED", "SELECT source FROM cells")
        self.fails("SQL_DENIED", "WITH Sales AS (SELECT source AS Code FROM cells) SELECT * FROM Codes, Sales")
        self.fails("SQL_DENIED", "WITH Codes AS (SELECT source AS Code FROM cells) SELECT * FROM Sales, Codes")
        self.fails("SQL_DENIED", "SELECT c.Code, (SELECT source FROM cells) FROM Codes c")
        self.assertEqual(self.query("WITH x AS (SELECT Code FROM Codes) SELECT count(*) FROM x"), [(3,)])
        with self.assertRaises(EngineError) as caught:
            query_views.preview(self.book, dict(name="q", sql="SELECT * FROM Codes", parameters=[], expected_state=self.book.state()))
        self.assertEqual(caught.exception.body["code"], "SOURCE_NOT_SAVABLE")

    def test_a_view_that_needs_attention_does_not_run(self):
        self.data()
        self.view("Codes", "SELECT Code FROM Sales")
        self.view("More", "SELECT Code FROM Codes")
        # The changed view reads an internal table. The definition decides what may be read, not the file.
        self.direct("DROP VIEW Codes", "CREATE VIEW Codes AS SELECT source AS Code FROM cells")
        self.assertIn("View Codes needs attention", self.fails("VIEW_BROKEN", "SELECT * FROM Codes"))
        self.assertIn("View Codes needs attention", self.fails("VIEW_BROKEN", "SELECT * FROM More"))
        self.direct("DROP VIEW Sales", "CREATE VIEW Sales AS SELECT 1 AS Code")
        self.assertIn("Source Sales needs attention", self.fails("SOURCE_BROKEN", "SELECT * FROM Codes"))
        mutate(self.book, action="view_restore", source="Sales")
        mutate(self.book, action="view_restore", view="Codes")
        self.assertEqual(self.query("SELECT count(*) FROM More"), [(3,)])


if __name__ == "__main__":
    unittest.main()
