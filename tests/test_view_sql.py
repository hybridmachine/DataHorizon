# SPDX-License-Identifier: GPL-3.0-only
"""The SQL of saved views: what is refused, what a name refers to, and rewriting names without changing the result."""

from contextlib import closing
import random
import sqlite3
import time
import unittest
from unittest import mock

from datahorizon import saved_views, view_sql
from datahorizon.engine import EngineError

NEVER = lambda: None  # noqa: E731  A check that never stops a compile.


def entry(name, columns, kind="source", **kinds):
    fixed = ["_row", *columns, "_errors"] if kind == "source" else ["_dh_row_id", *columns] if kind == "table" else columns
    return dict(id=f"id-{name}", name=name, kind=kind, problem=None, columns=[
        dict(id=f"{name}.{column}", name=column, type=kinds.get(column, "key" if column == "_dh_row_id" else None)) for column in fixed])


SALES = entry("Sales", ["Code", "Region", "Qty", "Total", "Day", "Doc"])
PEOPLE = entry("People", ["Code", "Name", "Goal"])
ORDERS = entry("Orders", ["Code", "Amount", "Qty"], "table", Code="text", Amount="number", Qty="integer")
CATALOG = saved_views.by_name([SALES, PEOPLE, ORDERS])


def define(sql, catalog=CATALOG):
    return saved_views.define("V", sql, catalog, NEVER)


class PortableSqlTests(unittest.TestCase):
    def refused(self, sql, code="VIEW_NOT_PORTABLE"):
        with self.assertRaises(EngineError) as caught:
            define(sql)
        self.assertEqual(caught.exception.body["code"], code, f"{sql}: {caught.exception}")
        return caught.exception.body

    def test_what_sqlite_3_31_does_not_run_is_refused_with_a_replacement(self):
        for sql, item, says in (
                ("SELECT s.Qty FROM Sales s RIGHT JOIN People p ON p.Code=s.Code", "RIGHT JOIN", "LEFT JOIN with the two sides swapped"),
                ("SELECT s.Qty FROM Sales s FULL JOIN People p ON p.Code=s.Code", "FULL JOIN", "UNION ALL"),
                ("SELECT Qty IS DISTINCT FROM 1 FROM Sales", "IS DISTINCT FROM", "Use IS NOT"),
                ("SELECT Qty IS NOT DISTINCT FROM 1 FROM Sales", "IS NOT DISTINCT FROM", "Use IS"),
                ("SELECT Doc->>'$.a' FROM Sales", "->>", "json_extract()"),
                ("SELECT Doc->'$.a' FROM Sales", "->", "saved query"),
                ("SELECT iif(Qty>1,1,2) FROM Sales", "iif()", "CASE"),
                ("SELECT substring(Region,1,2) FROM Sales", "substring()", "substr()"),
                ("SELECT format('%d',Qty) FROM Sales", "format()", "printf()"),
                ("SELECT unixepoch(Day) FROM Sales", "unixepoch()", "CAST(strftime('%s', x) AS INTEGER)"),
                ("SELECT sign(Qty) FROM Sales", "sign()", "CASE"),
                ("SELECT unhex(Region) FROM Sales", "unhex()", "saved query"),
                ("SELECT timediff(Day,Day) FROM Sales", "timediff()", "saved query"),
                ("WITH a AS MATERIALIZED (SELECT Qty FROM Sales) SELECT * FROM a", "MATERIALIZED", "Leave out the hint"),
                ("WITH a AS NOT MATERIALIZED (SELECT Qty FROM Sales) SELECT * FROM a", "MATERIALIZED", "Leave out the hint"),
                ("SELECT group_concat(Region ORDER BY Qty) FROM Sales", "ORDER BY inside a function", "saved query"),
                ("SELECT max(Qty) AS m FROM Sales HAVING max(Qty)>1", "HAVING without GROUP BY", "outer SELECT"),
                ("SELECT Qty FROM Sales ORDER BY count(Code)", "count() only in ORDER BY", "Add GROUP BY"),
                ("SELECT sum(count(*)) OVER () AS x FROM Sales", "count() only in a window function", "Add GROUP BY"),
                ("SELECT rank() OVER (ORDER BY sum(Qty)) AS r FROM Sales", "sum() only in a window function", "Add GROUP BY"),
                ("SELECT 1+rank() OVER w AS r FROM Sales WINDOW w AS (ORDER BY sum(Qty))", "sum() only in a window function", "Add GROUP BY"),
                ("SELECT Code FROM Sales WHERE Qty IN (SELECT max(count(*)) OVER () FROM People)", "count() only in a window function", "Add GROUP BY"),
                ("SELECT Qty FROM Sales ORDER BY rank() OVER (ORDER BY sum(Qty))", "sum() only in ORDER BY", "Add GROUP BY"),
                ("SELECT printf('%,.2f',Total) FROM Sales", "printf() with %,.2f", "another format"),
                ("SELECT printf('%d %,g',Qty,Total) FROM Sales", "printf() with %,g", "another format"),
                ("SELECT Name FROM Sales NATURAL JOIN People", "NATURAL JOIN", "JOIN ... USING"),
                ("SELECT sqlite_version()", "sqlite_version()", "depends on the program"),
                ("SELECT json_valid(Doc,1) FROM Sales", "json_valid() with two arguments", "json_valid(x)"),
                ("SELECT strftime('%F',Day) FROM Sales", "strftime() with %F", "'%Y-%m-%d'"),
                ("SELECT strftime('%Y %G',Day) FROM Sales", "strftime() with %G", "saved query"),
                ("SELECT date('2023-02-29')", "The date '2023-02-29'", "not a date that exists"),
                ("SELECT julianday('2024-13-01')", "The date '2024-13-01'", "not a date that exists"),
                ("SELECT date(Day,'subsec') FROM Sales", "The date modifier 'subsec'", "'+1 day'"),
                ("SELECT date(Day,'auto') FROM Sales", "The date modifier 'auto'", "'+1 day'"),
                ("SELECT json('{a:1}')", "json() with this text", "not standard JSON"),
                ("SELECT printf('%!s',Region) FROM Sales", "printf() with %!", "another format"),
                ("SELECT Region REGEXP 'a' FROM Sales", "REGEXP", "no built-in function"),
                ("SELECT max(Qty,1,2) FROM Sales, json_each('[1]')", "json_each() as a table", "built"),
                ("SELECT Region COLLATE french FROM Sales", "COLLATE french", "BINARY, NOCASE and RTRIM"),
                ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT a.i+1 FROM n a JOIN n b) SELECT i FROM n",
                 "A WITH query that reads itself twice", "3.34")):
            with self.subTest(sql=sql):
                body = self.refused(sql)
                self.assertEqual(body["item"], item)
                self.assertIn(says, body["message"])
                self.assertLess(body["position"], len(sql))

    def test_what_every_supported_version_runs_is_accepted(self):
        for sql in ("SELECT json_valid(Doc) FROM Sales", "SELECT strftime('%Y-%m-%d',Day,'start of month','+1 month','-1 day') FROM Sales",
                    "SELECT date('2024-02-29')", "SELECT time('12:34:56.1235'),strftime('%f','12:34:56.9999')",
                    "SELECT datetime(Day,'localtime'),CAST(strftime('%s',Day) AS INTEGER) FROM Sales",
                    "SELECT json_array(json(Doc)) FROM Sales", "SELECT count(*) FILTER (WHERE Qty>1) FROM Sales",
                    "SELECT Region, row_number() OVER w, lag(Qty,1,0) OVER (ORDER BY Qty) FROM Sales WINDOW w AS (PARTITION BY Region ORDER BY "
                    "Qty ROWS BETWEEN 1 PRECEDING AND UNBOUNDED FOLLOWING EXCLUDE NO OTHERS)",
                    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<5) SELECT i FROM n",
                    "SELECT Qty FROM Sales WHERE (Code,Region) IN (SELECT Code,Name FROM People) ORDER BY Qty DESC NULLS LAST LIMIT 5 OFFSET 1",
                    "SELECT Qty FROM Sales EXCEPT SELECT Goal FROM People INTERSECT SELECT 1 UNION ALL VALUES (3)",
                    "SELECT Name FROM People p WHERE EXISTS (SELECT 1 FROM Sales WHERE Code=p.Code) AND NOT EXISTS (SELECT 1 FROM Orders)",
                    "SELECT CASE Region WHEN 'a' THEN 1 END, Qty NOT BETWEEN 1 AND 2, Region NOT LIKE '%a!_' ESCAPE '!', Qty ISNULL FROM Sales",
                    "SELECT Qty IS TRUE, x'00' IS NULL, 0x1F, .5e-3, -Qty, ~Qty, Qty||'', Qty<<1 FROM Sales",
                    "SELECT Code, sum(count(*)) OVER () FROM Sales GROUP BY Code", "SELECT count(*), rank() OVER (ORDER BY max(Qty)) FROM Sales",
                    "SELECT count(*) FROM Sales ORDER BY rank() OVER (ORDER BY max(Qty))", "SELECT printf('%,d %-,12i',Qty,Qty) FROM Sales",
                    "SELECT [Qty], `Region`, \"Code\" FROM Sales; -- the end"):
            with self.subTest(sql=sql):
                define(sql)

    def test_other_statements_parameters_and_unknown_names_are_refused(self):
        for sql in ("", "  -- nothing", "DELETE FROM Sales", "SELECT :a", "SELECT ?1", "SELECT 'open", "SELECT 1_000", "SELECT Missing FROM Sales",
                    'SELECT "Regoin" FROM Sales', "SELECT s.Qty FROM Sales", "SELECT Code FROM Sales, People", "SELECT rowid FROM Sales",
                    "SELECT Qty FROM Sales s JOIN (People p JOIN Orders o)", "SELECT main.Sales.Qty FROM Sales", "SELECT * FROM main.Sales",
                    "SELECT " + "(" * 5000 + "1" + ")" * 5000, "SELECT " + "-" * 1 + "- " * 3000 + "1", "SELECT 1" + " AND 1" * 3000):
            with self.subTest(sql=sql[:60]):
                self.refused(sql, "INVALID_SQL")
        for sql in ("SELECT 1; SELECT 2", "SELECT source FROM cells", "SELECT * FROM sqlite_schema", "SELECT * FROM dh_meta", "WITH Sales AS (SELECT 1 AS Qty) SELECT * FROM Sales",
                    "SELECT load_extension('x')", "SELECT randomblob(9)", "SELECT * FROM pragma_table_list"):
            with self.subTest(sql=sql):
                self.refused(sql, "SQL_DENIED")

    def test_json_that_versions_embed_differently_is_refused(self):
        inner = define("SELECT json(Doc) AS doc, Region FROM Sales")[0]
        self.assertEqual([column["json"] for column in inner["columns"]], [True, False])
        catalog = {**CATALOG, "docs": saved_views.view_entry(dict(inner, name="Docs"))}
        for sql in ("SELECT json_array(doc) FROM Docs", "SELECT json_object('a',doc) FROM Docs", "SELECT json_group_array(coalesce(doc,1)) FROM Docs",
                    "SELECT json_array(d) FROM (SELECT json(Doc) AS d FROM Sales)", "WITH a(d) AS (SELECT json_array(1)) SELECT json_array(d) FROM a"):
            with self.subTest(sql=sql), self.assertRaises(EngineError) as caught:
                define(sql, catalog)
            self.assertEqual(caught.exception.body["code"], "VIEW_NOT_PORTABLE")
            self.assertIn("json(...)", str(caught.exception))
        define("SELECT json_array(json(doc)), json_array(Region) FROM Docs", catalog)

    def test_a_decimal_total_that_decides_the_rows_gives_a_warning(self):
        inner = define("SELECT Code, sum(Total) AS T FROM Sales GROUP BY Code")[0]
        catalog = {**CATALOG, "totals": saved_views.view_entry(dict(inner, name="Totals"))}
        for sql in ("SELECT Code FROM Sales GROUP BY Code HAVING sum(Total)>0", "SELECT Code, avg(Total) AS a FROM Sales GROUP BY Code ORDER BY a",
                    "SELECT Code, avg(Total) FROM Sales GROUP BY Code ORDER BY 2", "SELECT Code FROM Totals WHERE T>5",
                    "SELECT p.Code FROM People p JOIN Totals t ON t.T=p.Goal", "SELECT count(*) FROM Totals GROUP BY round(T,2)",
                    "SELECT Code, sum(Total)>0 AS pos FROM Sales GROUP BY Code", "SELECT Code, CASE WHEN sum(Total)=100 THEN 1 END FROM Sales GROUP BY Code",
                    "SELECT Code, CASE sum(Total) WHEN 100 THEN 1 END FROM Sales GROUP BY Code", "SELECT CASE WHEN T THEN 1 END FROM Totals",
                    "SELECT Code, rank() OVER (ORDER BY sum(Total)) FROM Sales GROUP BY Code", "SELECT count(*) OVER (PARTITION BY T) FROM Totals",
                    "SELECT rank() OVER w FROM Totals WINDOW w AS (ORDER BY T DESC)", "SELECT DISTINCT sum(Total) FROM Sales GROUP BY Code",
                    "SELECT T FROM Totals UNION SELECT Goal FROM People", "SELECT Goal FROM People EXCEPT SELECT T FROM Totals", "SELECT count(DISTINCT T) FROM Totals",
                    "SELECT max(CASE WHEN T>1 THEN Code END) FROM Totals", "SELECT nullif(T,0) FROM Totals", "SELECT Code FROM Totals WHERE T",
                    "SELECT a.Code FROM Totals a JOIN (SELECT Goal AS T FROM People) b USING (T)", "SELECT Goal IN (SELECT T FROM Totals) FROM People"):
            with self.subTest(sql=sql):
                self.assertIn("total of decimal numbers", " ".join(define(sql, catalog)[1]))
        for sql in ("SELECT Code, sum(Total) FROM Sales GROUP BY Code", "SELECT Code FROM Orders GROUP BY Code HAVING sum(Qty)>0",
                    "SELECT Code FROM Sales GROUP BY Code HAVING count(*)>1", "SELECT Code, T, T+1, coalesce(T,0) FROM Totals ORDER BY Code",
                    "SELECT T FROM Totals UNION ALL SELECT Goal FROM People", "SELECT T IS NULL, CASE WHEN Code='a' THEN T END FROM Totals",
                    "SELECT Code, sum(T) OVER (ORDER BY Code) FROM Totals", "SELECT DISTINCT Code, sum(Qty)>1 FROM Orders GROUP BY Code"):
            with self.subTest(sql=sql):
                self.assertEqual(define(sql, catalog)[1], [])

    def test_the_offered_full_join_returns_the_same_rows(self):
        body = self.refused("SELECT s.Qty, p.Name FROM Sales s FULL OUTER JOIN People p ON p.Code=s.Code WHERE coalesce(Qty,9)>1")
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE Sales(_row,Code,Region,Qty,Total,Day,Doc,_errors)")
            db.execute("CREATE TABLE People(_row,Code,Name,Goal,_errors)")
            db.executemany("INSERT INTO Sales(_row,Code,Qty) VALUES(?,?,?)", [(2, "a", 1), (3, "a", 2), (4, "b", 3), (5, None, 4)])
            db.executemany("INSERT INTO People(_row,Code,Name) VALUES(?,?,?)", [(2, "a", "A"), (3, "c", "C"), (4, None, "N")])
            rows = sorted(db.execute(body["replacement"]).fetchall(), key=repr)
            self.assertEqual(rows, [(2, "A"), (3, None), (4, None), (None, "C"), (None, "N")])
            if sqlite3.sqlite_version_info >= (3, 39):
                self.assertEqual(rows, sorted(db.execute("SELECT s.Qty, p.Name FROM Sales s FULL OUTER JOIN People p ON p.Code=s.Code "
                                                         "WHERE coalesce(Qty,9)>1").fetchall(), key=repr))
        define(body["replacement"])
        for sql in ("SELECT * FROM Sales s FULL JOIN People p ON p.Code=s.Code", "SELECT count(*) FROM Sales s FULL JOIN People p ON p.Code=s.Code",
                    "SELECT Name FROM Sales s FULL JOIN People p USING (Code)"):
            self.assertNotIn("replacement", self.refused(sql))

    def test_a_statement_that_would_compile_for_a_long_time_is_refused_at_once(self):
        steps = ["c0 AS (SELECT Qty FROM Sales)", *(f"c{i} AS (SELECT a.Qty FROM c{i - 1} a JOIN c{i - 1} b)" for i in range(1, 12))]
        started = time.monotonic()
        self.assertIn("at most 256 tables", self.refused("WITH " + ",".join(steps) + " SELECT count(*) FROM c11", "VIEW_LIMIT")["message"])
        self.assertLess(time.monotonic() - started, 1)


class MeaningTests(unittest.TestCase):
    def used(self, sql):
        view = define(sql)[0]
        return {entry["relation"][3:]: [column.partition(".")[2] for column in entry["columns"]] for entry in view["dependencies"]}

    def test_the_columns_a_view_uses(self):
        self.assertEqual(self.used("SELECT Name FROM Sales JOIN People USING (Code)"), {"Sales": ["Code"], "People": ["Code", "Name"]})
        self.assertEqual(self.used("SELECT count(*) FROM Sales"), {"Sales": []})
        self.assertEqual(self.used("SELECT 1 AS one FROM Sales s WHERE EXISTS (SELECT 1 FROM People WHERE Name=s.Region)"),
                         {"Sales": ["Region"], "People": ["Name"]})
        # A column that the program does not read still has to exist.
        self.assertEqual(self.used("SELECT a FROM (SELECT Qty AS a, Region AS b FROM Sales)"), {"Sales": ["Qty", "Region"]})
        self.assertEqual(self.used("SELECT Region AS Area FROM Sales GROUP BY Area"), {"Sales": ["Region"]})

    def test_a_star_becomes_the_present_columns_at_every_level(self):
        view = define("SELECT *, 1 AS Code FROM Sales s JOIN (SELECT * FROM People) p USING (Code) -- all")[0]
        self.assertEqual(view["sql"], 'SELECT s."_row", s."Code" AS "Code2", s."Region", s."Qty", s."Total", s."Day", s."Doc", s."_errors", '
                         'p."_row" AS "_row2", p."Name", p."Goal", p."_errors" AS "_errors2", 1 AS Code FROM Sales s JOIN '
                         '(SELECT "_row", "Code", "Name", "Goal", "_errors" FROM People) p USING (Code) -- all')
        view = define("WITH a AS (SELECT * FROM People) SELECT a.* FROM a, Sales")[0]
        self.assertEqual([column["name"] for column in view["columns"]], ["_row", "Code", "Name", "Goal", "_errors"])
        with self.assertRaises(EngineError) as caught:
            define("SELECT s.Code, p.Code FROM Sales s, People p")
        self.assertEqual(caught.exception.body["code"], "DUPLICATE_COLUMN")

    def test_a_column_that_sqlite_would_name_differently_is_refused(self):
        catalog = saved_views.by_name([entry("Flags", ["Code", "True", "FALSE"], "table"), PEOPLE])
        for sql in ('SELECT "True" FROM Flags', 'SELECT Code AS "false" FROM Flags', "SELECT TRUE",
                    'SELECT "True" AS a FROM (SELECT "True" FROM Flags)', 'SELECT x.Code FROM (SELECT Code, "True" FROM Flags) x WHERE x."True"=1',
                    'SELECT * FROM (SELECT "True" FROM Flags)',
                    'WITH x(Code, "True") AS (SELECT 1, 2) SELECT Code FROM x ORDER BY "True"'):
            with self.subTest(sql=sql), self.assertRaises(EngineError) as caught:
                define(sql, catalog)
            self.assertIn("Give it another name with AS", str(caught.exception))
        view = define('SELECT * FROM (SELECT * FROM Flags WHERE "True"=1) x', catalog)[0]
        self.assertEqual([column["name"] for column in view["columns"]], ["_dh_row_id", "Code", "True2", "FALSE2"])
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute('CREATE TABLE Flags(_dh_row_id, Code, "True", "FALSE")')
            db.execute("INSERT INTO Flags VALUES(7,'a',1,'x')")
            db.execute(saved_views.create_sql(dict(view, name="V")))
            self.assertEqual(db.execute("SELECT True2, FALSE2 FROM V").fetchall(), [(1, "x")])

    def test_a_star_never_loses_a_column_that_a_subquery_repeats(self):
        for sql in ("SELECT * FROM (SELECT s.Qty, o.Qty FROM Sales s JOIN Orders o ON o.Code=s.Code) x",
                    "WITH x AS (SELECT s.Qty, o.qty FROM Sales s JOIN Orders o USING (Code)) SELECT x.*, 1 AS one FROM x",
                    "SELECT count(*) AS n FROM (SELECT * FROM (SELECT Code, Region AS code FROM Sales))"):
            with self.subTest(sql=sql), self.assertRaises(EngineError) as caught:
                define(sql)
            self.assertEqual(caught.exception.body["code"], "DUPLICATE_COLUMN")
            self.assertRegex(str(caught.exception), "(?i)two columns named (qty|code)")
            self.assertEqual(sql[caught.exception.body["position"]:][0], "x" if "x.*" in sql else "*")
        # The second column of a star inside gets a number, so nothing is repeated any more.
        for sql, count in (("SELECT * FROM (SELECT * FROM Sales JOIN People USING (Code)) x", 12), ("SELECT * FROM (SELECT * FROM Sales, Orders)", 12),
                           ("WITH a AS (SELECT * FROM People), b AS (SELECT * FROM a x JOIN a y USING (Code)) SELECT * FROM b, Orders", 13)):
            with self.subTest(sql=sql):
                view = define(sql)[0]
                self.assertEqual(len(view["columns"]), count)
                with closing(saved_views.Shape(NEVER)) as shape:
                    for item in CATALOG.values():
                        shape.table(item["name"], [(column["name"], column["type"]) for column in item["columns"]])
                    self.assertEqual(len(shape.compile(sql)[1]), count)
        doubled = ["c0 AS (SELECT 1 AS a, 2 AS b)", *(f"c{i} AS (SELECT * FROM c{i - 1} x JOIN c{i - 1} y)" for i in range(1, 40))]
        with self.assertRaises(EngineError) as caught:
            define("WITH " + ",".join(doubled) + " SELECT * FROM c39")
        self.assertEqual(caught.exception.body["code"], "VIEW_LIMIT")

    def renamed(self, sql, columns, names=None):
        """Rename in every place, let SQLite compile both, and return the new SQL."""
        view = define(sql)[0]
        old = {item["id"]: item for item in CATALOG.values()}
        new = {key: dict(item, name=(names or {}).get(item["name"], item["name"]), columns=[
            dict(column, name=columns.get(column["id"], column["name"])) for column in item["columns"]]) for key, item in old.items()}
        outcome = saved_views.resolve(old, new, {view["id"]: view}, NEVER)
        self.assertEqual(outcome.open, [], outcome.items)
        return outcome.definitions[view["id"]]["sql"]

    def test_a_rename_keeps_the_meaning_and_the_text_around_it(self):
        for sql, columns, expected in (
                ("SELECT Region, -- the place\n  sum( Total ) AS Total FROM Sales GROUP BY Region", {"Sales.Region": "Area"},
                 'SELECT "Area" AS "Region", -- the place\n  sum( Total ) AS Total FROM Sales GROUP BY "Area"'),
                ("SELECT Region AS Area, SUM(Qty) AS Total FROM Sales GROUP BY Area", {"Sales.Qty": "Area"},
                 'SELECT Region AS Area, SUM(Sales."Area") AS Total FROM Sales GROUP BY Sales."Region"'),
                ("SELECT Code, Name FROM Sales s JOIN People USING (Code)", {"People.Code": "Id"},
                 'SELECT s.Code AS "Code", Name FROM Sales s JOIN People ON s."Code" = People."Id"'),
                ("SELECT Code, Name FROM Sales s JOIN People USING (Code)", {"Sales.Code": "Id"},
                 'SELECT s."Id" AS "Code", Name FROM Sales s JOIN People ON s."Id" = People."Code"'),
                ("SELECT Region, Name FROM Sales, People", {"Sales.Region": "Goal"},
                 'SELECT Sales."Goal" AS "Region", Name FROM Sales, People'),
                ("SELECT upper(Region) FROM Sales ORDER BY 1", {"Sales.Region": 'The "area"'},
                 'SELECT upper("The ""area""") AS "upper(Region)" FROM Sales ORDER BY 1'),
                ("SELECT Name FROM People WHERE Goal>(SELECT max(Qty) FROM Sales WHERE Region=Name)", {"People.Name": "Region"},
                 'SELECT "Region" AS "Name" FROM People WHERE Goal>(SELECT max(Qty) FROM Sales WHERE Region=People."Region")')):
            with self.subTest(sql=sql, columns=columns):
                if columns == {"People.Name": "Region"}:
                    self.assertIn('WHERE Sales.Region=People."Region"', self.renamed(sql, columns))
                else:
                    self.assertEqual(self.renamed(sql, columns), expected)
        self.assertEqual(self.renamed("SELECT Sales.Qty, Name FROM Sales, People p", {}, {"Sales": "Deals", "People": "Staff"}),
                         "SELECT Sales.Qty, Name FROM Deals AS Sales, Staff p")
        self.assertEqual(self.renamed("SELECT Sales.Qty, Name FROM Sales, People p", {}, {"Sales": "Order", "People": "group"}),
                         'SELECT Sales.Qty, Name FROM "Order" AS Sales, "group" p')

    def test_random_statements_agree_with_sqlite_in_python_3_11(self):
        """There DataHorizon cannot tell SQLite that an unknown name in double quotes is an error."""
        class Older(sqlite3.Connection):
            def __getattribute__(self, name):
                if name == "setconfig":
                    raise AttributeError(name)
                return super().__getattribute__(name)
        connect = sqlite3.connect
        with mock.patch.object(sqlite3, "connect", lambda *args, **options: connect(*args, factory=Older, **options)):
            self.test_random_statements_agree_with_sqlite(strict=False)

    def test_random_statements_agree_with_sqlite(self, seed=18, count=1500, strict=hasattr(sqlite3.Connection, "setconfig")):
        """Compare the parser with SQLite: the columns a statement uses, and every rename, on random statements.

        Without ``strict``, SQLite takes an unknown name in double quotes for text. The parser refuses it anyway.
        """
        rnd, compiled, followed = random.Random(seed), 0, 0
        refused = "result columns are named|is ambiguous" + ("" if strict else "|There is no column")
        for _ in range(count):
            sql = Statement(rnd).select()
            try:
                view = define(sql)[0]
            except EngineError as error:
                with closing(saved_views.Shape(NEVER)) as shape:
                    for item in CATALOG.values():
                        shape.table(item["name"], [(column["name"], column["type"]) for column in item["columns"]])
                    try:
                        shape.compile(sql)
                    except EngineError:
                        continue
                self.assertIn(error.body["code"], ("DUPLICATE_COLUMN", "INVALID_SQL"), sql)
                self.assertRegex(str(error), refused, sql)
                if "There is no column" in str(error):
                    self.assertRegex(str(error), 'There is no column "')  # The name was in double quotes.
                continue
            compiled += 1
            used = [column for item in view["dependencies"] for column in item["columns"] if not column.partition(".")[2].startswith("_")]
            if not used:
                continue
            column = rnd.choice(used)
            old = {item["id"]: item for item in CATALOG.values()}
            fresh = rnd.choice(["Fresh", "Name", "Area", "Qty", "Region"])
            new = {key: dict(item, columns=[dict(entry, name=fresh if entry["id"] == column else entry["name"]) for entry in item["columns"]])
                   for key, item in old.items()}
            if any(len({entry["name"] for entry in item["columns"]}) < len(item["columns"]) for item in new.values()):
                continue
            outcome = saved_views.resolve(old, new, {view["id"]: view}, NEVER)
            for item in outcome.open:
                self.assertEqual(item["status"], "needs_fix")
            followed += not outcome.open
        self.assertGreater(compiled, 250)
        self.assertGreater(followed, 200)


class Statement:
    """Random SELECT statements over the catalog, most of them valid."""

    def __init__(self, rnd):
        self.rnd = rnd

    def select(self, depth=0):
        rnd, items = self.rnd, []
        for index in range(rnd.choice([1, 1, 2, 2, 3])):
            source = rnd.choice(list(CATALOG.values()))
            alias = rnd.choice(["", "", f" t{index}", f" AS t{index}"])
            if depth < 2 and rnd.random() < .15:
                items.append((f"({self.select(depth + 1)})", f" t{index}", []))
            else:
                items.append((source["name"], alias, [column["name"] for column in source["columns"][1:4]]))
        text = items[0][0] + items[0][1]
        for name, alias, _ in items[1:]:
            text += rnd.choice([", ", " JOIN ", " LEFT JOIN "]) + name + alias
            if "JOIN" in text and rnd.random() < .7 and not text.endswith(","):
                text += rnd.choice([" USING (Code)", f" ON {self.value(items)}={self.value(items)}"]) if " JOIN " in text.rpartition(name)[0][-7:] else ""
        fields = []
        for index in range(rnd.randint(1, 3)):
            fields.append(self.value(items, depth) + rnd.choice(["", "", f" AS a{index}", " AS Area", " AS Name", f' "Col {index}"']))
        sql = f"SELECT {', '.join(fields)} FROM {text}"
        if rnd.random() < .4:
            sql += f" WHERE {self.value(items, depth)} {rnd.choice(['=', '<', 'IS NOT', 'LIKE'])} {self.value(items, depth)}"
        if rnd.random() < .3:
            sql += f" GROUP BY {self.value(items, 3)}"
        if rnd.random() < .3:
            sql += f" ORDER BY {rnd.choice([self.value(items, 3), 'Area', 'Name'])}"
        return sql

    def value(self, items, depth=0):
        rnd = self.rnd
        kind = rnd.random()
        if kind < .1:
            return rnd.choice(["1", "'x'", "NULL", "Area"])
        if kind < .2 and depth < 2:
            return f"(SELECT {rnd.choice(['max', 'min', 'count'])}({self.value([('People', '', ['Code', 'Name', 'Goal']), *items], 3)}) FROM People)"
        if kind < .35:
            return f"{rnd.choice(['upper', 'sum', 'count', 'typeof'])}({self.value(items, 3)})"
        name, alias, columns = rnd.choice(items)
        column = rnd.choice(columns or ["a0", "Area", "Name"])
        label = alias.split()[-1] if alias else name
        return rnd.choice([column, column, f"{label}.{column}", f'"{column}"'])


if __name__ == "__main__":
    unittest.main()
