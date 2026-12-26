# SPDX-License-Identifier: GPL-3.0-only
"""The steps of the wizard: what fits, the SQL that steps give, and that neither direction changes what a view means."""

from contextlib import closing
import json
import random
import sqlite3
import time
import unittest
from unittest import mock

from datahorizon import saved_views, view_steps
from datahorizon.engine import EngineError
import test_view_portability as portability
from test_format_v9 import mutate
from test_saved_views import ViewCase
from test_view_sql import NEVER, entry

# "Places" is a view with a name of another collation. Orders has columns with an affinity.
SALES = entry("Sales", ["Code", "Region", "Qty", "Total", "Order date", "Größe"])
PEOPLE = entry("People", ["Code", "Name", "Goal", "select"])
ORDERS = entry("Orders", ["Code", "Amount", "Qty"], "table", Code="text", Amount="number", Qty="integer")
PLACES = entry("Places", ["Region", "Code", "x y"], "view")
CATALOG = saved_views.by_name([SALES, PEOPLE, ORDERS, PLACES])
TYPES = {"text": " TEXT", "number": " REAL", "integer": " INTEGER", "key": " INTEGER PRIMARY KEY"}
SCHEMA = [f'CREATE TABLE "{item["name"]}"(' + ",".join(f'"{column["name"]}"{TYPES.get(column["type"], "")}' for column in item["columns"]) + ")"
          for item in (SALES, PEOPLE, ORDERS)]
SCHEMA += ["CREATE TABLE Raw(Region,Code,\"x y\")", "CREATE INDEX ByCode ON Orders(Code)"]
PLACES_SQL = 'SELECT Region COLLATE NOCASE, Code COLLATE NOCASE, "x y" FROM Raw'
SNAPSHOT = dict(schema=SCHEMA, sources=[], views=dict(p=dict(name="Places", sql=PLACES_SQL, problem=None, columns=[dict(name="Region"), dict(name="Code"), dict(name="x y")])))
VALUES = ["NULL", "'a'", "'A'", "'b'", "'a%b'", "''", "1", "1.0", "2", "'1'", "'2'", "-4", "2.5", "'2026-01-02'"]


def convert(sql):
    return view_steps.from_sql(sql, CATALOG, SNAPSHOT, NEVER)[0]


def from_steps(steps):
    return view_steps.from_steps(steps, CATALOG, NEVER)[:2]


def filled(rnd):
    """Return a database with the tables above and random rows."""
    db = sqlite3.connect(":memory:")
    for sql in [*SCHEMA, saved_views.create_sql(SNAPSHOT["views"]["p"])]:
        db.execute(sql)
    for table, width in (("Sales", 8), ("People", 6), ("Orders", 4), ("Raw", 3)):
        for row in range(2, 11):
            fixed = [str(row)] * (table != "Raw")
            db.execute(f"INSERT INTO {table} VALUES({','.join(fixed + [rnd.choice(VALUES) for _ in range(width - len(fixed))])})")
    return db


def rows(db, sql):
    """Return the names and rows of a statement with the type of every value, in their order, or its error."""
    try:
        with closing(db.execute(sql)) as cursor:
            return [column[0] for column in cursor.description], [[(type(value), value) for value in row] for row in cursor]
    except sqlite3.Error as error:
        return str(error)


class Writer:
    """Writes random SELECTs as people do: any case, spaces, comments, parentheses, old spellings and names of results."""

    def __init__(self, rnd):
        self.rnd = rnd

    def one(self, *choices):
        return self.rnd.choice(choices)

    def gap(self):
        return self.one(" ", " ", " ", "  ", "\n", " /* it's */ ", " -- a note\n", "\t")

    def word(self, text):
        return self.gap().join(self.one(part, part, part.lower()) for part in text.split())

    def ident(self, name):
        plain = name.isascii() and name.isalpha() and name.upper() != "SELECT"
        return self.one(name, name, name.lower() if name.isascii() else name, f'"{name}"', f"[{name}]", f"`{name}`") if plain else self.one(f'"{name}"', f"[{name}]")

    def column(self):
        alias, item = self.rnd.choice(self.items)
        name = self.rnd.choice([column["name"] for column in item["columns"] if not column["name"].startswith("_") or self.rnd.random() < .1] or ["Code"])
        return f"{self.ident(alias)}.{self.ident(name)}" if len(self.items) > 1 and self.rnd.random() < .95 or self.rnd.random() < .2 else self.ident(name)

    def literal(self):
        return self.one("1", "2", "-4", "- 1", "2.50", ".5", "1e0", "0x1", "'a'", "'A%'", "'it''s'", "NULL", "'2026-01-02'", "''", "+1", "TRUE")

    def value(self, depth=0, total=False, names=()):
        kind = self.rnd.random()
        if names and kind < .1:
            return self.ident(self.rnd.choice(names))
        if kind < .45 or depth > 2:
            text = self.column()
        elif kind < .6:
            text = self.literal()
        elif kind < .75:
            first, second = (self.value(depth + 1, total, names) for _ in range(2))
            text = f"{first}{self.one(' ', '')}{self.one('+', '*', '||', ' - ', '/', '%', '&', '<', '=', ' AND ', ' IS ')}{self.one(' ', '')}{second}".replace("--", "- -")
            text = text if self.rnd.random() < .5 else f"({text})"
        elif kind < .85 and total:
            text = self.total(depth)
        else:
            inner = self.value(depth + 1, total, names)
            text = self.one(f"upper({inner})", f"coalesce({inner}, 0)", f"round( {inner} ,1)", f"typeof({inner})", f"CAST({inner} AS TEXT)", f"max({inner},1)",
                            f"CASE WHEN {inner} THEN 1 ELSE 'x' END", f"substr({inner},1,1)", f"({inner}) COLLATE NOCASE", f"-{self.column()}", f"NOT({inner})")
        return text if self.rnd.random() < .9 else f"( {text} )"

    def total(self, depth=0):
        inner = self.column() if self.rnd.random() < .7 else self.value(depth + 1)
        return self.one("count(*)", "COUNT( * )", "count()", f"sum({inner})", f"SUM({inner})", f"avg({inner})", f"min({inner})", f"Max({inner})", f"count({inner})",
                        f"count(DISTINCT {inner})", f"total({inner})", f"sum({inner}) FILTER (WHERE {self.column()} > 1)")

    def condition(self, depth=0, total=False, names=()):
        kind = self.rnd.random()
        if kind < .3 and depth < 3:
            text = f"{self.gap()}{self.word(self.one('AND', 'OR'))} ".join(self.condition(depth + 1, total, names) for _ in range(self.rnd.randint(2, 3)))
            return text if self.rnd.random() < .5 else f"({text})"
        if kind < .4:
            return f"{self.word('NOT')} {self.condition(depth + 1, total, names)}"
        left, right, third = (self.value(1, total, names) for _ in range(3))
        no = self.one("", "", self.word("NOT") + " ")
        return self.one(*[f"{left}{self.gap()}{self.one('=', '==', '<>', '!=', '<', '<=', '>', '>=')}{self.gap()}{right}"] * 5, f"{left} {self.word('IS NULL')}",
                        f"{left} {self.one('IS NOT NULL', 'NOTNULL', 'ISNULL', 'NOT NULL')}", f"{left} {no}BETWEEN {right} AND {third}", f"{left} {no}IN ({right}, {third})",
                        f"{left} {no}LIKE {self.one(repr('%a%'), repr('a%'), repr('%b'), repr('_'), repr('%'), repr('%a!%%') + ' ESCAPE ' + repr('!'), repr('a#%') + ' ESCAPE ' + repr('#'), right)}",
                        f"{left} IS {right}", f"{left} IS NOT {right}", f"{left} GLOB 'a*'", left)

    def select(self):
        rnd, self.items = self.rnd, []
        count = rnd.choice([1, 1, 1, 2, 2, 3])
        for index in range(count):
            item = rnd.choice(list(CATALOG.values()))
            alias = item["name"] if item["name"] not in [alias for alias, _ in self.items] and rnd.random() < .4 else self.one(f"t{index}", f"T {index}")
            self.items.append((alias, item))
        text = ""
        for index, (alias, item) in enumerate(self.items):
            name = self.ident(item["name"]) + ("" if alias == item["name"] and rnd.random() < .8 else f"{self.gap()}{self.one('', 'AS ')}{self.ident(alias)}")
            if index == 0:
                text = name
                continue
            keys, everything = [], self.items
            for _ in range(self.one(1, 1, 2)):
                self.items = everything[index:index + 1]
                here = f"{self.ident(alias)}.{self.column().rpartition('.')[2]}"
                other = rnd.choice(everything[:index])
                self.items = [other]
                there = f"{self.ident(other[0])}.{self.column().rpartition('.')[2]}"
                pair = [here, there] if rnd.random() < .5 else [there, here]
                keys.append(f"{pair[0]}{self.one('=', ' = ', ' == ')}{pair[1]}")
            self.items = everything
            on = f"{self.gap()}{self.word('ON')} {' AND '.join(keys)}"
            if rnd.random() < .3:
                on = self.one(" USING (Code)", " using( \"Code\" )", " ON 1", f" ON {self.condition(2)}", f"{on} AND {self.condition(2)}")
            text += self.gap() + (self.word(self.one("JOIN", "INNER JOIN", "LEFT JOIN", "LEFT OUTER JOIN")) if rnd.random() < .97 else self.one(",", "CROSS JOIN")) + f" {name}{on}"
        grouped = rnd.random() < .4
        fields, names = [], []
        for index in range(rnd.randint(1, 4)):
            field = self.value(total=grouped, depth=self.one(0, 1, 2, 3))
            if rnd.random() < .6:
                names.append(self.one(f"a{index}", "Region", "Name", f"Col {index}", "order", "Qty") if rnd.random() < .5 else f"a{index}")
                field += f"{self.gap()}{self.one('AS ', 'as ', '')}\"{names[-1]}\""
            fields.append(field)
        if grouped:
            fields.append(self.total() + self.one("", " AS n"))
        if rnd.random() < .08:
            fields.insert(0, self.one("*", f"{self.ident(self.items[0][0])}.*"))
        sql = f"{self.word(self.one('SELECT', 'SELECT', 'SELECT DISTINCT', 'SELECT ALL'))}{self.gap()}{f'{self.gap()},'.join(fields)}{self.gap()}{self.word('FROM')} {text}"
        if rnd.random() < .5:
            sql += f"{self.gap()}{self.word('WHERE')} {self.condition(names=names)}"
        if grouped and rnd.random() < .8:
            sql += f"{self.gap()}{self.word('GROUP BY')} " + ", ".join(self.one(self.value(3), "1", *names) for _ in range(self.one(1, 1, 2)))
            if rnd.random() < .4:
                sql += f"{self.gap()}{self.word('HAVING')} {self.condition(1, True, names)}"
        if rnd.random() < .5:
            sql += f"{self.gap()}{self.word('ORDER BY')} " + ", ".join(
                self.one(self.value(2, grouped), str(rnd.randint(1, len(fields))), *names) + self.one("", " ASC", " DESC", " desc nulls first", " NULLS LAST")
                for _ in range(self.one(1, 1, 2)))
        if rnd.random() < .2:
            sql += self.one(" LIMIT 3", " limit 03", " LIMIT 1+1", " LIMIT 2 OFFSET 1")
        return sql + self.one("", "", ";", " -- end", "\n")


class LawTests(unittest.TestCase):
    path = ":memory:"  # Where PortabilityTests.old reads

    def check(self, seed, count):
        """Read random SQL and check the laws on all that fits. Return how many statements were valid, and ``(SQL with its stars
        replaced, SQL from the steps)`` of those that fit."""
        rnd, valid, fits, unsure = random.Random(seed), 0, [], 0
        with closing(filled(rnd)) as db:
            for _ in range(count):
                sql = Writer(rnd).select()
                try:
                    found = convert(sql)
                except EngineError as error:
                    self.assertIn(error.body["code"], ("INVALID_SQL", "DUPLICATE_COLUMN", "VIEW_NOT_PORTABLE"), sql)
                    continue
                valid += 1
                if not found["fits"]:
                    self.assertTrue(found["problems"], sql)
                    self.assertTrue(all(problem["position"] < problem["end"] <= len(sql) for problem in found["problems"]), sql)
                    unsure += found["problems"][0]["message"] == view_steps.UNSURE
                    continue
                again = convert(found["sql"])
                self.assertEqual((again["steps"], again["sql"], again["loses"]), (found["steps"], found["sql"], []), sql)
                self.assertEqual(from_steps(json.loads(json.dumps(found["steps"]))), (found["steps"], found["sql"]), sql)
                view = saved_views.define("V", sql, CATALOG, NEVER)[0]
                for _ in range(3):
                    before, after = rows(db, sql), rows(db, found["sql"])
                    if isinstance(before, tuple):  # A star repeats names, which the view numbers.
                        before = [column["name"] for column in view["columns"]], before[1]
                    self.assertEqual(before, after, f"{sql}\n{found['sql']}")
                    table = rnd.choice(["Sales", "People", "Orders", "Raw"])
                    column = rnd.choice([info[1] for info in db.execute(f"PRAGMA table_info({table})") if not info[1].startswith("_")])
                    db.execute(f'UPDATE {table} SET "{column}"={rnd.choice(VALUES)} WHERE rowid%3={rnd.randint(0, 2)}')
                fits.append((view["sql"], found["sql"]))
        self.assertLess(unsure, valid * .02)
        return valid, fits

    def test_sql_that_fits_means_the_same_after_it_is_written_from_its_steps(self):
        valid, fits = self.check(4, 1200)
        self.assertGreater(len(fits), valid * .6)
        self.assertGreater(valid, 800)

    @unittest.skipUnless(portability.OLD, "Set DATAHORIZON_SQLITE_331 to a Python with SQLite 3.31 to compare the results")
    def test_what_the_steps_give_means_the_same_in_sqlite_3_31(self):
        _, fits = self.check(331, 600)
        with closing(filled(random.Random(1))) as db:
            setup = [sql for sql in db.iterdump() if sql not in ("BEGIN TRANSACTION;", "COMMIT;")]
            queries = {f"{side} {number}": sql for number, pair in enumerate(fits) for side, sql in zip(("read", "written"), pair)}
            found, same = portability.PortabilityTests.old(self, setup=setup, queries=queries)["found"], 0
            for number, (_, sql) in enumerate(fits):
                old = found[f"written {number}"]
                self.assertEqual(found[f"read {number}"], old, sql)
                here = rows(db, sql)
                if isinstance(old, list) and isinstance(here, tuple) and "LIMIT" not in sql:
                    same += 1
                    self.assertEqual(sorted(old, key=repr), sorted(([value for _, value in row] for row in here[1]), key=repr), sql)
        self.assertGreater(same, 100)

    def test_every_form_of_the_same_steps_gives_one_form(self):
        """Take steps apart as a client can send them: without defaults, with more groups, with text for columns and other case."""
        rnd = random.Random(12)
        for _ in range(400):
            try:
                found = convert(Writer(rnd).select())
            except EngineError:
                continue
            if found["fits"]:
                loose = self.loosen(rnd, json.loads(json.dumps(found["steps"])))
                self.assertEqual(from_steps(loose), (found["steps"], found["sql"]), loose)

    def loosen(self, rnd, steps):
        def value(entry):
            if "column" in entry and rnd.random() < .5:
                return dict(of=entry["of"].upper(), column=entry["column"]) if entry["of"].isascii() and rnd.random() < .5 else \
                    dict(expression=f"( {view_steps._full(entry['of'], entry['column'])} ) -- a")
            return dict(entry, value=entry["value"] and value(entry["value"]), distinct=entry.get("distinct", False)) if "total" in entry else entry

        def condition(entry):
            kind = next(iter(entry))
            if kind in ("all", "any"):
                found, cut = [condition(part) for part in entry[kind]], rnd.randint(1, len(entry[kind]))
                return {kind: [{kind: found[:cut]}, {"all": []}, *found[cut:]]}
            if kind == "not":
                return {"any": [{"not": condition(entry[kind])}]}
            if rnd.random() < .4:
                return dict(expression=view_steps._condition(entry, view_steps._full))
            return dict(entry, value=value(entry["value"])) if "test" in entry else entry
        steps.update(columns=[dict(column, value=value(column["value"])) for column in steps["columns"]],
                     filters=steps["filters"] and condition(steps["filters"]),
                     sort=[{key: part for key, part in term.items() if (key, part) != ("direction", "asc")} for term in steps["sort"]])
        steps["summarize"].update(group=list(map(value, steps["summarize"]["group"])), filters=steps["summarize"]["filters"] and condition(steps["summarize"]["filters"]))
        return {key: part for key, part in steps.items() if key == "data" or part}


def steps_of(*data, **steps):
    """Return steps with every field, without defaults to write down."""
    return dict(data=[dict(relation=name, alias=alias) for name, alias in data], **steps)


def column(name, of="Sales"):
    return dict(of=of, column=name)


class ScopeTests(unittest.TestCase):
    def fits(self, sql):
        found = convert(sql)
        self.assertTrue(found["fits"], (sql, found["problems"]))
        return found

    def test_what_people_write_and_what_the_steps_give(self):
        for sql, expected in (
                ("select * from sales", 'SELECT _row, Code, Region, Qty, Total, "Order date", "Größe", _errors\nFROM Sales'),
                ("SELECT s.* , p.Name FROM Sales s JOIN People p USING (Code)",
                 'SELECT s._row, s.Code, s.Region, s.Qty, s.Total, s."Order date", s."Größe", s._errors, p.Name\nFROM Sales s\nJOIN People p ON s.Code = p.Code'),
                ("SELECT Code, Name FROM Sales JOIN People USING (Code)", "SELECT Sales.Code, People.Name\nFROM Sales\nJOIN People ON Sales.Code = People.Code"),
                ("SELECT a.Region FROM Sales a LEFT OUTER JOIN Sales AS b ON b.Qty=a.Qty AND (a.Code == b.Code) WHERE b.Code ISNULL",
                 "SELECT a.Region\nFROM Sales a\nLEFT JOIN Sales b ON b.Qty = a.Qty AND a.Code = b.Code\nWHERE b.Code IS NULL"),
                ("SELECT Region, SUM(Total) Total FROM Sales GROUP BY 1 HAVING Total > 5 ORDER BY 2 DESC LIMIT 10",
                 "SELECT Region, sum(Total) AS Total\nFROM Sales\nGROUP BY Region\nHAVING Total > 5\nORDER BY Total DESC\nLIMIT 10"),
                ("SELECT Region AS Area, sum(Total) AS T FROM Sales GROUP BY Area HAVING T > 5 ORDER BY T, Region",
                 "SELECT Region AS Area, sum(Total) AS T\nFROM Sales\nGROUP BY Region\nHAVING sum(Total) > 5\nORDER BY T, Area"),
                ("SELECT upper(Region), count(*) FROM Sales GROUP BY upper(Region)",
                 'SELECT upper(Region) AS "upper(Region)", count(*) AS "count(*)"\nFROM Sales\nGROUP BY upper(Region)'),
                ("SELECT Qty*2 AS d FROM Sales WHERE d-1 > 5", "SELECT Qty*2 AS d\nFROM Sales\nWHERE (Qty*2)-1 > 5"),
                ("SELECT round( Total /* each */ ,2) AS Total FROM Sales ORDER BY Total, Sales.Total",
                 "SELECT round( Total ,2) AS Total\nFROM Sales\nORDER BY Total, Sales.Total"),
                ("SELECT Code FROM Sales WHERE (Qty=1 OR Qty=2 AND Region='x') AND (Total>3 AND NOT (Code='a' OR Code='b'))",
                 "SELECT Code\nFROM Sales\nWHERE (Qty = 1 OR (Qty = 2 AND Region = 'x'))\n  AND Total > 3\n  AND NOT (Code = 'a' OR Code = 'b')"),
                ("SELECT Code FROM Sales WHERE Region LIKE '%it''s%' AND Region NOT LIKE '50!%%' ESCAPE '!' AND Region LIKE 'a_c' AND Region LIKE '10#%' ESCAPE '#'",
                 "SELECT Code\nFROM Sales\nWHERE Region LIKE '%it''s%'\n  AND Region NOT LIKE '50!%%' ESCAPE '!'\n  AND Region LIKE 'a_c'\n  AND Region LIKE '10#%' ESCAPE '#'"),
                ("SELECT Code FROM Sales WHERE Qty NOT BETWEEN -1 AND 0x1F AND Region IN ('a', NULL, Code) AND 3 < Qty AND \"Order date\" >= '2026-01-01'",
                 "SELECT Code\nFROM Sales\nWHERE Qty NOT BETWEEN -1 AND 0x1F\n  AND Region IN ('a', NULL, Code)\n  AND 3 < Qty\n  AND \"Order date\" >= '2026-01-01'"),
                ("SELECT DISTINCT Region FROM Sales ORDER BY Region DESC NULLS LAST, 1 NULLS LAST, Region COLLATE NOCASE LIMIT 0",
                 "SELECT DISTINCT Region\nFROM Sales\nORDER BY Region DESC, Region NULLS LAST, Region COLLATE NOCASE\nLIMIT 0"),
                ("SELECT sum(Qty) FILTER (WHERE Region='a' OR Region='b') / count(DISTINCT Code) AS x, group_concat(Region, ';') AS r FROM Sales",
                 "SELECT\n  sum(Qty) FILTER (WHERE Region='a' OR Region='b') / count(DISTINCT Code) AS x,\n  group_concat(Region, ';') AS r\nFROM Sales"),
                ("SELECT p.\"select\" FROM People p WHERE p.\"select\" IS TRUE", 'SELECT "select"\nFROM People p\nWHERE "select" IS TRUE')):
            with self.subTest(sql=sql):
                found = self.fits(sql)
                self.assertEqual(found["sql"], expected)
                self.assertEqual(self.fits(expected)["steps"], found["steps"])

    def test_the_steps_of_a_statement(self):
        found = self.fits("SELECT p.Name, count(DISTINCT s.Region) AS n, count(*) FROM Sales s LEFT JOIN People p ON s.Code = p.Code "
                          "WHERE s.Region NOT LIKE '%50!%%' ESCAPE '!' AND s.Qty IS NOT NULL OR s.Qty*2 > -5 GROUP BY p.Name "
                          "HAVING count(*) BETWEEN 1 AND 3 ORDER BY n DESC, s.Qty NULLS LAST")
        self.assertEqual(found["steps"], dict(
            data=[dict(relation="Sales", alias="s"), dict(relation="People", alias="p")],
            joins=[dict(keep="all_left", keys=[dict(left=column("Code", "s"), right=column("Code", "p"))])],
            columns=[dict(name="Name", value=column("Name", "p")), dict(name="n", value=dict(total="count", value=column("Region", "s"), distinct=True)),
                     dict(name="count(*)", value=dict(total="count", value=None))],
            distinct=False, filters=dict(any=[
                dict(all=[dict(value=column("Region", "s"), test="not_contains", to=dict(text="50%")), dict(value=column("Qty", "s"), test="is_not_null")]),
                dict(value=dict(expression="s.Qty*2"), test="greater", to=dict(number="-5"))]),
            summarize=dict(group=[column("Name", "p")], filters=dict(value=dict(total="count", value=None), test="between", to=[dict(number="1"), dict(number="3")])),
            sort=[dict(column="n", direction="desc", empty="last"), dict(value=column("Qty", "s"), direction="asc", empty="last")], limit=None))

    def test_what_does_not_fit_is_named_with_its_place(self):
        for sql, parts in (
                ("WITH x AS (SELECT Code FROM Sales) SELECT Code FROM x", [("WITH", "WITH"), ("x", "WITH query as data")]),
                ("SELECT Code FROM Sales UNION ALL SELECT Code FROM People ORDER BY 1", [("UNION ALL", "one SELECT")]),
                ("SELECT Code FROM Sales INTERSECT VALUES (1)", [("INTERSECT", "one SELECT")]),
                ("VALUES (1,2)", [("VALUES", "VALUES")]),
                ("SELECT 1 AS a", [("SELECT", "FROM")]),
                ("SELECT a FROM (SELECT Code AS a FROM Sales) q", [("(SELECT Code AS a FROM Sales) q", "Save it as a view")]),
                ("SELECT Code, (SELECT max(Goal) FROM People) AS m, rank() OVER (ORDER BY Qty) AS r FROM Sales WHERE EXISTS (SELECT 1 FROM People)",
                 [("(SELECT max(Goal) FROM People)", "a SELECT inside"), ("rank() OVER (ORDER BY Qty)", "window functions"), ("EXISTS (SELECT 1 FROM People)", "a SELECT inside")]),
                ("SELECT Code, sum(Qty) OVER w AS r FROM Sales WINDOW w AS (ORDER BY Qty)", [("sum(Qty) OVER w", "window functions"), ("WINDOW", "WINDOW")]),
                ("SELECT Name FROM Sales, People WHERE Sales.Code=People.Code", [("People", "no such condition")]),
                ("SELECT Name FROM Sales JOIN People", [("People", "no such condition")]),
                ("SELECT Name FROM Sales CROSS JOIN People USING (Code)", [("People USING (Code)", "CROSS JOIN")]),
                ("SELECT Name FROM Sales s JOIN People p ON s.Code=p.Code AND p.Goal > 5 AND upper(s.Region)=p.Name AND s.Qty=s.Total",
                 [("p.Goal > 5", "a column of the new data equals"), ("upper(s.Region)=p.Name", "equals"), ("s.Qty=s.Total", "equals")]),
                ("SELECT Code FROM Sales WHERE (Code, Region) IN (SELECT Code, Name FROM People) AND (Code,Qty)=(1,2)",
                 [("(Code, Region) IN (SELECT Code, Name FROM People)", "a SELECT inside"), ("(Code,Qty)", "several values"), ("(1,2)", "several values")]),
                ("SELECT Code FROM Sales LIMIT 5 OFFSET 2", [("2", "OFFSET")]), ("SELECT Code FROM Sales LIMIT 2+3", [("2+3", "whole number")])):
            with self.subTest(sql=sql):
                found = convert(sql)
                self.assertFalse(found["fits"])
                self.assertEqual((found["steps"], found["sql"]), (None, None))
                self.assertEqual([sql[problem["position"]:problem["end"]] for problem in found["problems"]], [part for part, _ in parts])
                for problem, (_, words) in zip(found["problems"], parts):
                    self.assertIn(words, problem["message"])
        for sql in ("SELECT Code FROM Sales ORDER BY 'a'", "SELECT Code FROM Sales ORDER BY +1", "SELECT Code FROM Sales WHERE Qty IN ()", "SELECT 1 AS a FROM Sales s JOIN People s ON 1"):
            self.assertFalse(convert(sql)["fits"], sql)

    def test_positions_count_from_the_start_of_the_text(self):
        for before in ("", "  \n", "\ufeff ", "-- first\n"):
            sql = before + "SELECT Code FROM Sales LIMIT 5 OFFSET 2 ;"
            self.assertEqual(sql[convert(sql)["problems"][0]["position"]], "2")
            with self.assertRaises(EngineError) as caught:
                convert(before + "SELECT Coda FROM Sales")
            self.assertEqual((before + "SELECT Coda")[caught.exception.body["position"]:], "Coda")

    def test_what_a_rewrite_would_lose(self):
        for sql, loses in (("SELECT Code\nFROM Sales", []), ("SELECT Code FROM Sales", ["layout"]), ("select Code\nFROM Sales", ["layout"]),
                           ("SELECT Code\nFROM Sales -- mine", ["comments", "layout"]), ("/* mine */ SELECT Code\nFROM Sales", ["comments", "layout"]),
                           ("SELECT '--' AS a, Code\nFROM Sales", []), ("SELECT * FROM Sales", ["star", "layout"]), ("SELECT count(*) AS n\nFROM Sales", [])):
            with self.subTest(sql=sql):
                self.assertEqual(convert(sql)["loses"], loses)

    def test_sql_does_not_fit_when_sqlite_compiles_the_rewrite_to_another_program(self):
        sql = "SELECT Code FROM Sales WHERE Qty<5 AND Total>1"
        self.assertTrue(convert(sql)["fits"])
        with mock.patch.dict(view_steps.TESTS, less="<="):
            self.assertEqual(convert(sql)["problems"], [dict(message=view_steps.UNSURE, position=0, end=len(sql))])
        # Under COLLATE, SQLite sorts by the result with that name, and DataHorizon takes the column. Only the program shows it.
        self.assertEqual(convert("SELECT upper(Region) AS Region FROM Sales ORDER BY Region COLLATE NOCASE")["problems"][0]["message"], view_steps.UNSURE)
        # A name can have a collation only in the real views. The order of the sides then decides which one counts.
        for one, other in (("Sales", "Places"), ("Places", "Sales")):
            self.assertEqual(self.fits(f"SELECT Sales.Qty FROM Sales JOIN Places ON {one}.Code={other}.Code")["sql"],
                             f"SELECT Sales.Qty\nFROM Sales\nJOIN Places ON {one}.Code = {other}.Code")

    def test_a_star_beside_a_result_of_the_same_name_keeps_its_order(self):
        """In ORDER BY, Qty is the first column with that name: the one of the star, until the star is replaced."""
        for sql in ("SELECT *, 'x' AS Qty FROM Orders ORDER BY Qty", "SELECT *, -Qty AS Code FROM Orders ORDER BY Code"):
            with self.assertRaisesRegex(EngineError, "which columns . stands for"):
                saved_views.define("V", sql, CATALOG, NEVER)


class StepsTests(unittest.TestCase):
    """Steps as a client sends them."""

    def test_the_first_steps_show_every_column_but_the_made_up_ones(self):
        steps, sql = from_steps(dict(data=[dict(relation="sales")]))
        self.assertEqual(sql, 'SELECT Code, Region, Qty, Total, "Order date", "Größe"\nFROM Sales')
        self.assertEqual(from_steps(steps), (steps, sql))
        # The key of a join comes once, and other repeated names get a number.
        _, sql = from_steps(dict(data=[dict(relation="Orders"), dict(relation="Orders")], joins=[dict(keys=[dict(left=column("Code", "Orders"), right=column("Code", "Orders2"))])]))
        self.assertEqual(sql, "SELECT Orders.Code, Orders.Amount, Orders.Qty, Orders2.Amount AS Amount2, Orders2.Qty AS Qty2\n"
                              "FROM Orders\nJOIN Orders Orders2 ON Orders.Code = Orders2.Code")

    def test_names_that_a_client_leaves_out(self):
        values = [dict(total="sum", value=column("Total")), dict(total="count"), column("Region"), dict(expression="Qty*2"), dict(total="sum", value=column("Total"))]
        steps, _ = from_steps(steps_of(("Sales", None), columns=[dict(value=value) for value in values]))
        self.assertEqual([entry["name"] for entry in steps["columns"]], ["Sum of Total", "Count", "Region", "Column4", "Sum of Total2"])

    def test_a_table_with_a_column_that_a_view_cannot_have(self):
        """A view numbers such a name, as it does for a star. Every way to choose the column has to."""
        flags = saved_views.by_name([entry("Flags", ["Code", "True", "FALSE"], "table"), SALES])
        for steps, names in ((dict(data=[dict(relation="Flags")]), ["Code", "True2", "FALSE2"]),
                             (steps_of(("Flags", None), columns=[dict(value=column("True", "Flags")), dict(name="true2", value=column("Code", "Flags"))]), ["True3", "true2"])):
            found, sql, view, _ = view_steps.from_steps(steps, flags, NEVER)
            self.assertEqual(([entry["name"] for entry in found["columns"]], [entry["name"] for entry in view["columns"]]), (names, names))
            self.assertEqual(view_steps.from_steps(found, flags, NEVER)[:2], (found, sql))

    def test_the_word_true_never_becomes_a_column_of_a_table_that_is_added(self):
        catalog = saved_views.by_name([entry("Flags", ["Code", "True"], "table"), SALES])
        steps = view_steps.from_steps(steps_of(("Sales", None), columns=[dict(value=column("Qty"))], filters=dict(expression="(Qty > 2) = TRUE")), catalog, NEVER)[0]
        steps["data"].append(dict(relation="Flags", alias="f"))
        steps["joins"] = [dict(keys=[dict(left=column("Code"), right=column("Code", "f"))])]
        for number, text in ((1, "(Sales.Qty > 2) = TRUE"), (1, "true")):
            with self.assertRaises(EngineError) as caught:
                view_steps.from_steps(dict(steps, filters=dict(expression=text)), catalog, NEVER)
            body = caught.exception.body
            self.assertEqual((body["code"], body["path"], body["position"]), ("INVALID_STEPS", "/filters/expression", text.lower().index("true")))
            self.assertIn(f'Write {number} for the value, or f."True" for the column', body["message"])
        for text, written in (("(Sales.Qty > 2) = 1", "(Sales.Qty > 2) = 1"), ('"True" = 1', 'f."True" = 1'), ("Sales.Qty IS FALSE", "Sales.Qty IS FALSE")):
            self.assertTrue(view_steps.from_steps(dict(steps, filters=dict(expression=text)), catalog, NEVER)[1].endswith(f"WHERE {written}"))
        # In SQL, the word is the column as soon as there is one.
        found, _, _ = view_steps.from_sql("SELECT Code FROM Flags WHERE TRUE", catalog, dict(schema=["CREATE TABLE Flags(_dh_row_id INTEGER PRIMARY KEY,Code,\"True\")"], sources=[], views={}), NEVER)
        self.assertEqual(found["sql"], 'SELECT Code\nFROM Flags\nWHERE "True"')

    def test_half_a_character_is_refused_where_it_is(self):
        half, qty = "\ud83d", column("Qty")
        for path, steps in (("/data/0/relation", dict(data=[dict(relation=half)])), ("/data/0/alias", steps_of(("Sales", half))),
                            ("/columns/0/name", steps_of(("Sales", None), columns=[dict(name=half, value=qty)])), ("/columns/0/value/text", steps_of(("Sales", None), columns=[dict(value=dict(text=half))])),
                            ("/columns/0/value/expression", steps_of(("Sales", None), columns=[dict(value=dict(expression=f"'{half}'"))])), ("/columns/0/value", steps_of(("Sales", None), columns=[dict(value=column(half))])),
                            ("/filters/to/text", steps_of(("Sales", None), filters=dict(value=qty, test="contains", to=dict(text=half)))), ("/filters/escape", steps_of(("Sales", None), filters=dict(value=qty, test="like", to=dict(text="x"), escape=half))),
                            ("/sort/0/column", steps_of(("Sales", None), sort=[dict(column=half)]))):
            with self.subTest(path=path), self.assertRaises(EngineError) as caught:
                from_steps(steps)
            self.assertEqual((caught.exception.body["code"], caught.exception.body["path"]), ("INVALID_STEPS", path))
        self.assertEqual(from_steps(steps_of(("Sales", None), columns=[dict(value=dict(text="\U0001f600"))]))[1], "SELECT '\U0001f600' AS Column1\nFROM Sales")

    def test_two_columns_that_show_the_same(self):
        columns = [dict(name=name, value=column("Region")) for name in ("r", "Region", "z")]
        for name in ("r", "Region", "z"):
            steps, sql = from_steps(steps_of(("Sales", None), columns=columns, sort=[dict(column=name)]))
            self.assertEqual((steps["sort"][0]["column"], sql.splitlines()[-1]), (name, f"ORDER BY {name}"))
        self.assertEqual(from_steps(steps_of(("Sales", None), columns=columns, sort=[dict(value=column("Region"))]))[0]["sort"][0]["column"], "Region")

    def test_an_expression_keeps_its_meaning_when_a_step_adds_data(self):
        steps, sql = from_steps(steps_of(("Sales", None), columns=[dict(name="x", value=dict(expression="qty * 2"))], filters=dict(expression="Code = 'a'")))
        self.assertEqual((steps["columns"][0]["value"], sql), (dict(expression="Sales.Qty * 2"), "SELECT Qty * 2 AS x\nFROM Sales\nWHERE Code = 'a'"))
        steps["data"].append(dict(relation="Orders", alias="o"))
        steps["joins"] = [dict(keys=[dict(left=column("Code"), right=column("Code", "o"))])]
        self.assertEqual(from_steps(steps)[1], "SELECT Sales.Qty * 2 AS x\nFROM Sales\nJOIN Orders o ON Sales.Code = o.Code\nWHERE Sales.Code = 'a'")
        with self.assertRaisesRegex(EngineError, "Write Sales.Qty or o.Qty"):
            from_steps(dict(steps, columns=[dict(value=dict(expression="Qty * 2"))]))

    def test_texts_that_people_look_for(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(SCHEMA[0])
            db.executemany("INSERT INTO Sales(_row,Region) VALUES(?,?)", enumerate(["50% off", "50 off", "it's a_b", "aXb", "!x", "100%", None, "a\nb"]))
            for test, text, found in (("contains", "50%", {0}), ("contains", "a_b", {2}), ("starts_with", "50", {0, 1}), ("ends_with", "%", {5}), ("contains", "'", {2}),
                                      ("not_contains", "off", {2, 3, 4, 5, 7}), ("starts_with", "!", {4}), ("contains", "!%", set()), ("contains", "AXB", {3}), ("ends_with", "\nb", {7})):
                with self.subTest(test=test, text=text):
                    _, sql = from_steps(steps_of(("Sales", None), columns=[dict(value=column("_row"))], filters=dict(value=column("Region"), test=test, to=dict(text=text))))
                    self.assertEqual({row for (row,) in db.execute(sql)}, found, sql)

    def test_what_the_wizard_refuses_and_where(self):
        two = [("Sales", "s"), ("People", "p")]
        key = dict(left=column("Code", "s"), right=column("Code", "p"))
        total, one = dict(total="sum", value=column("Total")), dict(number="1")
        for steps, path, message in (
                (dict(), "", "needs data"), (dict(data=[]), "/data", "Choose the data first"), (dict(data=[dict(relation="cells")]), "/data/0/relation", "There is no table"),
                (dict(data=[dict(relation="Sales")], other=1), "", "can have joins"), (steps_of(("Sales", "x"), ("People", "X")), "/data/1/alias", "short name X"),
                (steps_of(*two), "/joins/0/keys", "Choose the columns that connect p"), (steps_of(("Sales", None), joins=[dict(keys=[key])]), "/joins", "one join for each"),
                (steps_of(*two, joins=[dict(keys=[dict(left=column("Qty", "s"), right=column("Code", "s"))])]), "/joins/0/keys/0", "a column of p"),
                (steps_of(*two, joins=[dict(keep="right", keys=[key])]), "/joins/0/keep", "matching, all_left"),
                (steps_of(*two, joins=[dict(keys=[dict(key, left=dict(expression="s.Qty+1"))])]), "/joins/0/keys/0/left", "compares columns"),
                (steps_of(("Sales", None), columns=[dict(value=column("Price"))]), "/columns/0/value", "no column Price"),
                (steps_of(("Sales", None), columns=[dict(value=dict(number="1,5"))]), "/columns/0/value", "a number written as text"),
                (steps_of(("Sales", None), columns=[dict(value=dict(number=1))]), "/columns/0/value", "a number written as text"),
                (steps_of(("Sales", None), columns=[dict(name="a", value=one), dict(name="A", value=one)]), "/columns/1/name", "Two columns are named A"),
                (steps_of(("Sales", None), columns=[dict(value=dict(total="sum"))]), "/columns/0/value/value", "what to summarize"),
                (steps_of(("Sales", None), columns=[dict(value=dict(total="sum", value=total))]), "/columns/0/value/value", "total cannot be used"),
                (steps_of(("Sales", None), filters=dict(value=total, test="less", to=one)), "/filters/value", "summarize step"),
                (steps_of(("Sales", None), filters=dict(all=[dict(expression="Qty>1"), dict(expression="sum(Qty)>1")])), "/filters/all/1", "summarize step"),
                (steps_of(("Sales", None), filters=dict(value=column("Qty"), test="near", to=one)), "/filters/test", "Choose one of equal"),
                (steps_of(("Sales", None), filters=dict(value=column("Qty"), test="less")), "/filters", "needs value, test, to"),
                (steps_of(("Sales", None), filters=dict(value=column("Qty"), test="in", to=[])), "/filters/to", "at least one value"),
                (steps_of(("Sales", None), filters=dict(value=column("Qty"), test="between", to=[one])), "/filters/to", "first and the last"),
                (steps_of(("Sales", None), filters=dict(value=column("Qty"), test="contains", to=dict(text=""))), "/filters/to", "text to look for"),
                (steps_of(("Sales", None), summarize=dict(group=[total])), "/summarize/group/0", "grouped by a total"),
                (steps_of(("Sales", None), summarize=dict(group=[one])), "/summarize/group/0", "Choose a column"),
                (steps_of(("Sales", None), summarize=dict(filters=dict(value=total, test="less", to=one))), "/summarize/filters", "column to group by"),
                (steps_of(("Sales", None), sort=[dict(value=dict(expression="1+1"))]), "/sort/0/value", "Choose a column"),
                (steps_of(("Sales", None), sort=[dict(column="Price")]), "/sort/0/column", "shows no column Price"),
                (steps_of(("Sales", None), sort=[dict(column="Qty", direction="up")]), "/sort/0/direction", "asc, desc"),
                (steps_of(("Sales", None), limit=-1), "/limit", "whole number"), (steps_of(("Sales", None), limit=True), "/limit", "whole number")):
            with self.subTest(path=path, message=message), self.assertRaises(EngineError) as caught:
                from_steps(steps)
            self.assertEqual((caught.exception.body["code"], caught.exception.body["path"]), ("INVALID_STEPS", path))
            self.assertIn(message, str(caught.exception))
        nested = dict(expression="Qty")
        for _ in range(30):
            nested = {"not": nested}
        with self.assertRaisesRegex(EngineError, "at most 20 levels"):
            from_steps(steps_of(("Sales", None), filters=nested))

    def test_errors_in_an_expression_have_their_place_in_it(self):
        for text, code, position, message in (
                ("Qty +", "INVALID_SQL", 5, "A value expected"), ("Qty) FROM Sales --", "INVALID_SQL", 3, "end of the expression"), ("Qty; DROP", "INVALID_SQL", 3, "Unexpected character"),
                ("1 + Qt", "INVALID_STEPS", 4, "There is no column Qt"), ("x.Qty", "INVALID_STEPS", 2, "no table x"), ("iif(Qty,1,2)", "VIEW_NOT_PORTABLE", 0, "CASE"),
                ("load_extension('x')", "SQL_DENIED", 0, "not available"), ("(SELECT 1)", "INVALID_STEPS", 0, "a SELECT"), ("1+rank() OVER ()", "INVALID_STEPS", 2, "window functions")):
            with self.subTest(text=text), self.assertRaises(EngineError) as caught:
                from_steps(steps_of(("Sales", None), columns=[dict(value=column("Qty")), dict(value=dict(expression=text))]))
            body = caught.exception.body
            self.assertEqual((body["code"], body["path"], body["position"]), (code, "/columns/1/value/expression", position))
            self.assertIn(message, body["message"])
            self.assertNotIn("sql", body)
        # What only the whole statement shows comes with that statement.
        with self.assertRaises(EngineError) as caught:
            from_steps(steps_of(("Sales", None), sort=[dict(value=dict(total="count"))]))
        body = caught.exception.body
        self.assertEqual((body["code"], body["path"], body["sql"][body["position"]:]), ("VIEW_NOT_PORTABLE", "/sort/0", "count(*)"))

    def test_columns_that_are_neither_grouped_nor_summarized(self):
        for sql, names in (
                ("SELECT Region, Qty, sum(Total) AS t FROM Sales GROUP BY Region", "Qty is"), ("SELECT Region, Code||Qty AS x, Qty, count(*) FROM Sales GROUP BY Region", "x, Qty are"),
                ("SELECT Region, count(*) FROM Sales", "Region is"), ("SELECT Region FROM Sales GROUP BY Code", "Region is"), ("SELECT Region, Qty FROM Sales", None),
                ("SELECT upper(Region) AS r, sum(Qty)+1 AS q FROM Sales GROUP BY upper(Region)", None), ("SELECT Region||'!' AS r, 1 AS n FROM Sales GROUP BY Region", None),
                ("SELECT Region, max(Qty) AS m FROM Sales", None), ("SELECT Region, max(Qty) AS m, min(Qty) AS n FROM Sales", "Region is"),
                ("SELECT Region FROM Sales GROUP BY Region HAVING sum(Qty) > 1", None)):
            with self.subTest(sql=sql):
                found = [text for text in view_steps._unclear(convert(sql)["steps"])]
                self.assertEqual([text.partition(" neither")[0] for text in found], [names] if names else [])


    def test_totals_that_count_repeated_rows(self):
        for select, columns, counts in (
                ("Region, sum(Total) AS t", [1], True), ("round(sum(Total), 2) AS t, Region", [0], True), ("count(*) AS n", [0], True), ("avg(Qty)/2 AS n", [0], True),
                ("min(Total) AS a, max(Total)+1 AS b", [0, 1], False), ("count(DISTINCT Code) AS n, round(sum(DISTINCT Qty)) AS m", [0, 1], False),
                ("group_concat(Code) AS n", [0], True), ("max(Qty, 1) AS n", [], None), ("max(Qty) - total(Qty) AS n", [0], True)):
            with self.subTest(select=select):
                steps = convert(f"SELECT {select} FROM Sales GROUP BY Region")["steps"]
                self.assertEqual(([index for index, entry in enumerate(steps["columns"]) if view_steps._totals(entry["value"])[0]], view_steps.counts_rows(steps)), (columns, counts))
        self.assertTrue(view_steps.counts_rows(convert("SELECT Region FROM Sales GROUP BY Region HAVING count(*) > 1")["steps"]))
        self.assertEqual(view_steps.totalled(convert("SELECT sum(s.Qty) AS a, max(p.Goal) AS b, round(count(DISTINCT p.Name)) AS c FROM Sales s JOIN People p USING (Code)")["steps"]), {"s"})


class WorkbookTests(ViewCase):
    def ask(self, **request):
        return view_steps.convert(self.book, dict(expected_state=self.book.state(), **request))

    def test_wizard_output_reopens_unchanged_and_other_sql_is_never_altered(self):
        self.data()
        steps = steps_of(("Sales", "s"), columns=[dict(value=column("Region", "s")), dict(name="Total", value=dict(total="sum", value=column("Total", "s")))],
                         filters=dict(value=column("Region", "s"), test="contains", to=dict(text="50%")), summarize=dict(group=[column("Region", "s")]),
                         sort=[dict(column="Total", direction="desc")], limit=5)
        found = self.ask(steps=steps)
        self.assertEqual((found["totals"], found["counts_rows"]), ([1], True))
        self.assertEqual((found["fits"], found["columns"], found["loses"], [item["name"] for item in found["reads"]]), (True, ["Region", "Total"], [], ["Sales"]))
        self.view("ByRegion", found["sql"])
        self.reopen()
        stored = self.stored("ByRegion")["sql"]
        self.assertEqual(stored, found["sql"])
        again = self.ask(sql=stored)
        self.assertEqual((again["steps"], again["sql"], again["loses"]), (found["steps"], found["sql"], []))
        # The same view after a renamed column.
        mutate(self.book, action="edit", sheet="Sheet1", cells=[dict(row=1, col=2, source="Area", kind="auto")])
        again = self.ask(sql=self.stored("ByRegion")["sql"])
        self.assertEqual(again["steps"]["columns"][0], dict(name="Region", value=column("Area", "s")))
        before = self.definitions()
        for sql in ("SELECT Code FROM Sales UNION SELECT 1", "SELECT Code -- mine\nFROM Sales"):
            self.view("Mine", sql, **({"view": "Mine"} if "Mine" in [view["name"] for view in self.book.info()["views"]] else {}))
            self.ask(sql=sql)
            self.assertEqual(self.stored("Mine")["sql"], sql)
        mutate(self.book, action="view_delete", view="Mine")
        self.ask(steps=again["steps"])
        self.assertEqual([part for part in self.definitions()[0] if part[0] != "receipt"], before[0])

    def test_steps_that_build_on_a_view_that_does_not_fit(self):
        self.data()
        sql = "SELECT Region, rank() OVER (ORDER BY Total) AS Place FROM Sales"
        self.assertFalse(self.ask(sql=sql)["fits"])
        self.view("Places", sql)
        found = self.ask(steps=dict(data=[dict(relation="Places")]))
        self.assertEqual((found["sql"], found["reads"][0]["kind"]), ("SELECT Region, Place\nFROM Places", "view"))

    def test_requests_that_make_no_sense(self):
        self.data()
        self.fails("INVALID_ARGUMENT", sql="SELECT 1", steps={})
        self.fails("INVALID_ARGUMENT")
        self.fails("INVALID_STEPS", steps=[])
        self.fails("INVALID_SQL", sql=5)
        self.fails("SQL_DENIED", sql="SELECT * FROM cells")
        self.fails("INVALID_SQL", steps=dict(data=[dict(relation="Sales")], filters=dict(expression=" AND ".join(["Qty"] * 5000))))
        with self.assertRaises(EngineError) as caught:
            view_steps.convert(self.book, dict(expected_state="old", sql="SELECT 1"))
        self.assertEqual(caught.exception.body["code"], "STALE_STATE")
        self.direct("DROP VIEW Sales")
        self.assertIn("Restore the stored definition", self.fails("SOURCE_BROKEN", steps=dict(data=[dict(relation="Sales")])))

    def fails(self, code, **request):
        with self.assertRaises(EngineError) as caught:
            self.ask(**request)
        self.assertEqual(caught.exception.body["code"], code, str(caught.exception))
        return str(caught.exception)

    def test_a_source_as_wide_as_possible(self):
        self.edit([[f"Größe der Spalte {number}" for number in range(1, 255)], ["1"] * 254])
        self.source(reference="Sheet1!A1:IT2")
        started = time.monotonic()
        found = self.ask(sql="SELECT * FROM Sales")
        self.assertEqual((found["fits"], len(found["steps"]["columns"])), (True, 256))
        self.assertEqual(self.ask(steps=found["steps"])["sql"], found["sql"])
        self.assertLess(time.monotonic() - started, 4)


if __name__ == "__main__":
    unittest.main()
