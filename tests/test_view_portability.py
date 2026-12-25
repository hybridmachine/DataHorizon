# SPDX-License-Identifier: GPL-3.0-only
"""Saved views in SQLite 3.31, the oldest version that reads them, compared with the SQLite of this Python.

Set DATAHORIZON_SQLITE_331 to a Python (3.6 or later) whose sqlite3 module has SQLite 3.31. Without it, the comparison is
skipped and the views are only checked here. That Python runs as a separate program and reads the workbook file.
"""

from contextlib import closing
import json
import os
import random
import sqlite3
import subprocess
import unittest

from datahorizon import saved_views
from datahorizon.engine import EngineError
from test_format_v9 import mutate
from test_saved_views import ViewCase
from test_view_sql import CATALOG, Statement, define

OLD = os.environ.get("DATAHORIZON_SQLITE_331")
READER = r"""
import json, sqlite3, sys
request = json.loads(sys.stdin.read())
db = sqlite3.connect(request["path"])
for sql in request.get("setup", ()):
    db.execute(sql)
functions = True
try:
    db.execute("SELECT json_array(1)")
except sqlite3.Error:
    # A build without JSON. The state check of a source needs json_extract only to raise its message.
    functions = False
    def json_extract(text, path):
        raise ValueError(path)
    db.create_function("json_extract", 2, json_extract)
found = {}
for name, sql in request["queries"].items():
    try:
        found[name] = [[value.hex() if isinstance(value, bytes) else value for value in row] for row in db.execute(sql)]
    except sqlite3.Error as error:
        found[name] = str(error)
json.dump({"version": sqlite3.sqlite_version, "json": functions, "found": found}, sys.stdout)
"""
ROWS = [["Code", "Region", "Qty", "Total", "Paid", "Day", "Clock", "Doc"],
        ["c1", "West", "2", "=C2*5", "TRUE", "2024-02-29", "2024-02-29T12:34:56.123", '{"a":[1,"x"]}'],
        ["c2", "east", "9007199254740991", "=C3-1", "FALSE", "2023-12-31", "2023-12-31T23:59:59.500", '{"a":null}'],
        ["c1", "West", "-4", "=SUM(C2,C4)", "", "2024-01-31", "2024-01-31T00:00:00", "[1,2]"],
        ["", "O'Neil \u00e9", "0.125", "#N/A", "TRUE", "", "", ""]]
KINDS = {6: "date", 7: "datetime", 8: "text"}
# The operations whose results every supported version shares (section 7.2 of the design).
SAME = {
    "Stored": "SELECT * FROM Sales",
    "Compared": "SELECT Code, Qty>1 AS big, Region='West' AS west, Region LIKE 'E%' AS e, Qty IS NOT NULL AS known, Day BETWEEN '2024-01-01' AND "
                "'2024-12-31' AS y, Qty IN (2,-4) AS listed FROM Sales",
    "Filtered": "SELECT Region, Qty FROM Sales WHERE (Qty<100 OR Paid=0) AND Code IS NOT NULL AND NOT Region GLOB 'x*' ORDER BY Qty DESC",
    "Joined": "SELECT s._row AS line, p.Name, o.Amount FROM Sales s JOIN People p USING (Code) LEFT JOIN Orders o ON o.Code=s.Code AND o.Amount>1 ORDER BY 1,2,3",
    "Grouped": "SELECT Region, count(*) AS n, count(Total) AS totals, min(Qty) AS low, max(Day) AS last FROM Sales GROUP BY Region HAVING count(*)>0 ORDER BY Region",
    "Whole": "SELECT sum(Units) AS units, total(Units)=sum(Units) AS same FROM Orders",
    "Dates": "SELECT date(Day,'+1 month','start of month','-1 day') AS a, strftime('%Y-%m-%d %H:%M:%f %j %w %W %%',Clock) AS b, datetime(Clock,'-1.5 hours') AS c, "
             "CAST(strftime('%s',Clock) AS INTEGER) AS d, time(Clock) AS e, date('2024-02-29','weekday 1') AS f, strftime('%H:%M:%f','12:34:56.123') AS g FROM Sales",
    "Named": "WITH west AS (SELECT * FROM Sales WHERE Region='West'), n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<4) "
             "SELECT i, (SELECT count(*) FROM west WHERE west._row<=i+1) AS upto FROM n ORDER BY i",
    "Windowed": "SELECT Code, row_number() OVER (PARTITION BY Code ORDER BY _row) AS nr, lag(Region,1,'-') OVER (ORDER BY _row) AS before, "
                "count(*) FILTER (WHERE Qty>0) OVER (ORDER BY _row ROWS BETWEEN 1 PRECEDING AND CURRENT ROW EXCLUDE NO OTHERS) AS near FROM Sales ORDER BY _row",
    "Ranked": "SELECT Region, rank() OVER (ORDER BY max(Qty)) AS place, sum(count(*)) OVER () AS n FROM Sales GROUP BY Region ORDER BY Region",
    "Ranked1": "SELECT count(*) AS n, rank() OVER (ORDER BY max(Qty)) AS place, printf('%,d|%,9i',max(Qty),-1234) AS p FROM Sales",
    "Combined": "SELECT Code FROM Sales UNION SELECT Code FROM People EXCEPT SELECT 'c2' ORDER BY 1",
    "Words": "SELECT CASE WHEN Qty>1 THEN 'many' ELSE 'few' END AS amount, upper(Region)||substr(Region,1,1) AS t, printf('%03d|%s',length(Region),Region) AS p, "
             "replace(Region,'e','E') AS r, coalesce(Code,'none') AS c, instr(Region,'s') AS i, hex(Region) AS h, typeof(Qty) AS k FROM Sales",
    "Sorted": "SELECT Region, Day FROM Sales ORDER BY Day DESC NULLS LAST, Region COLLATE NOCASE LIMIT 3 OFFSET 1",
    "Nested": "SELECT n.Region, n.n, f.Qty FROM Grouped n LEFT JOIN Filtered f ON f.Region=n.Region ORDER BY 1,3",
}
JSON = {
    "Json": "SELECT json_extract(Doc,'$.a[1]') AS x, json_valid(Doc) AS v, json_type(Doc,'$.a') AS t, json_array(json(Doc)) AS w, json_object('q',Qty) AS o "
            "FROM Sales WHERE Doc IS NOT NULL AND Qty<100",
}
# Allowed, although versions round differently. The warning or the user guide says so.
DIFFERENT = {
    "Sums": ("SELECT sum(Amount) AS s FROM Extreme", [[0.0]], [[0.01]]),
    "Positive": ("SELECT count(*) AS n FROM (SELECT Code FROM Extreme GROUP BY Code HAVING sum(Amount)>0)", [[0]], [[1]]),
    "Late": ("SELECT strftime('%f','12:34:56.9999') AS f, strftime('%f','12:34:56.1235') AS g", [["57.000", "56.124"]], [["56.999", "56.123"]]),
}


class PortabilityTests(ViewCase):
    def test_views_return_the_same_values_in_every_supported_version(self):
        mutate(self.book, action="edit", sheet="Sheet1", cells=[
            dict(row=r, col=c, source=source, kind=KINDS.get(c, "auto") if r > 1 and source else "auto")
            for r, line in enumerate(ROWS, 1) for c, source in enumerate(line, 1)])
        self.edit([["Code", "Name"], ["c1", "Ann"], ["c2", "Bo"], ["c3", "Cy"]], 1, 11)
        self.source(reference="Sheet1!A1:H5")
        self.source("People", "Sheet1!K1:L4")
        number = {"type": "number"}
        mutate(self.book, action="table_create", name="Orders", columns=[{"name": "Code"}, {"name": "Amount", **number}, {"name": "Units", "type": "integer"}])
        mutate(self.book, action="table_insert", table="Orders", rows=[
            {"Code": "c1", "Amount": 1.5, "Units": 2**53 - 1}, {"Code": "c1", "Amount": 0.1, "Units": 2**53 - 1}, {"Code": "c2", "Amount": 3, "Units": -5}])
        mutate(self.book, action="table_create", name="Extreme", columns=[{"name": "Code"}, {"name": "Amount", **number}])
        mutate(self.book, action="table_insert", table="Extreme", rows=[{"Code": "a", "Amount": amount} for amount in (1e15, 0.01, -1e15)])
        for name, sql in {**SAME, **JSON, **{name: sql for name, (sql, _, _) in DIFFERENT.items()}}.items():
            with self.subTest(name=name):
                result = self.view(name, sql)
                self.assertEqual("view_warnings" in result, name == "Positive")
        self.assertIsNone(self.settled())
        queries = {name: f"SELECT * FROM {name}" for name in (*SAME, *JSON, *DIFFERENT)}
        here = {name: [list(row) for row in self.outside(sql)] for name, sql in queries.items()}
        self.assertTrue(all(here.values()), [name for name, rows in here.items() if not rows])
        self.assertEqual(here["Whole"][0][0], 2 * (2**53 - 1) - 5)
        if sqlite3.sqlite_version_info >= (3, 47):
            self.assertEqual({name: here[name] for name in DIFFERENT}, {name: rows for name, (_, _, rows) in DIFFERENT.items()})
        if not OLD:
            self.skipTest("Set DATAHORIZON_SQLITE_331 to a Python with SQLite 3.31 to compare the results")
        old = self.old(queries=queries)
        self.assertTrue(old["version"].startswith("3.31."), old["version"])
        for name in (*SAME, *(JSON if old["json"] else ())):
            with self.subTest(name=name, version=old["version"]):
                self.assertEqual(old["found"][name], here[name])
        self.assertEqual({name: old["found"][name] for name in DIFFERENT}, {name: rows for name, (_, rows, _) in DIFFERENT.items()})
        # A view that needs attention stops this reader as well.
        sheet = self.outside("SELECT id FROM sheets")[0][0]
        self.direct(f"UPDATE cells SET source='' WHERE sheet_id='{sheet}' AND row=1 AND col=2")
        self.edit([["x"]], 1, 20)
        self.settled()
        broken = self.old(queries={name: f"SELECT count(*) FROM {name}" for name in ("Stored", "Nested", "People")})["found"]
        self.assertEqual((type(broken["Stored"]), type(broken["Nested"]), broken["People"]), (str, str, [[3]]))

    @unittest.skipUnless(OLD, "Set DATAHORIZON_SQLITE_331 to a Python with SQLite 3.31 to compare the results")
    def test_random_accepted_statements_return_the_same_rows(self):
        rnd, setup = random.Random(331), []
        values = dict(text=["'a'", "'b'"], number=["1.5", "2.0", "3.25"], integer=["1", "2", "3"])
        for item in CATALOG.values():
            setup.append(f"CREATE TABLE {item['name']}(" + ",".join(
                f'"{column["name"]}"' + {"text": " TEXT", "number": " REAL", "integer": " INTEGER"}.get(column["type"], "") for column in item["columns"]) + ")")
            setup += [f"INSERT INTO {item['name']} VALUES(" + ",".join(
                str(row) if column["name"].startswith("_") else rnd.choice(values.get(column["type"], ["NULL", "'a'", "'b'", "'A'", "1", "2", "-4"]))
                for column in item["columns"]) + ")" for row in range(2, 9)]
        queries = {}
        for number in range(1500):
            try:
                view = define(Statement(rnd).select())[0]
            except EngineError:
                continue
            setup.append(saved_views.create_sql(dict(view, name=f"V{number}")))
            queries[view["sql"]] = f"SELECT * FROM V{number}"
        self.assertGreater(len(queries), 400)
        found = self.old(path=":memory:", setup=setup, queries=queries)["found"]
        with closing(sqlite3.connect(":memory:")) as db:
            for sql in setup:
                db.execute(sql)
            for sql, query in queries.items():
                self.assertEqual(sorted(found[sql], key=repr), sorted(map(list, db.execute(query)), key=repr), sql)

    def old(self, **request):
        """Run queries in the program with SQLite 3.31."""
        done = subprocess.run([OLD, "-c", READER], input=json.dumps(dict(dict(path=str(self.path)), **request)), capture_output=True, text=True, encoding="utf-8",
                              env={**{key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}, "PYTHONIOENCODING": "utf-8"}, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)


if __name__ == "__main__":
    unittest.main()
