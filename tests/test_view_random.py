# SPDX-License-Identifier: GPL-3.0-only
"""Random edits, renames, structural edits, view changes, fixes, Undo, Redo, reopening and failed commits.

After every step another SQLite connection reads every view. The expected rows come from the grid and from a plain
Python description of each view that names its columns by identity, so they follow no SQL and no name.
"""

from collections import defaultdict
from contextlib import closing
import random
import sqlite3
import time
import unittest
from unittest import mock

from datahorizon import live_sources, saved_views, sheet_tables, table_schema
from datahorizon.engine import EngineError
from datahorizon.relational import table, tables
from test_format_v9 import mutate
from test_live_sources import SourceCase

NUMBERS = ["", "1", "2", "7", "#N/A", "=1+1", "=3*2", "=1/0", "4"]
WORDS = ["", "West", "East", "North", "#REF!", '="We"&"st"']
CODES = ["c1", "c2", "c3", ""]
NAMES = ["Region", "Qty", "Total", "Area", "Goal", "Code", "Name", "Note", "a", "select", 'x "y"', "Größe"]
EXPECTED = {"NO_HISTORY", "REFERENCE_TRANSFORM_UNAVAILABLE", "VIEW_LIMIT", "DUPLICATE_COLUMN", "INVALID_SQL", "VIEW_EXISTS",
            "SOURCE_BROKEN", "COLUMN_ID_REQUIRED", "INVALID_SCHEMA", "VIEW_NOT_FOUND", "TABLE_HEADER_CHANGE", "INVALID_ARGUMENT", "DUPLICATE_TABLE_COLUMN"}


def flat(rows):
    """Make rows comparable: their order does not matter, nor does 2 against 2.0."""
    return sorted((tuple(float(value) if isinstance(value, (int, float)) else value for value in row) for row in rows), key=repr)


class Plan:
    """What a view returns, by column identity. ``base`` is the source or another view."""

    def __init__(self, kind, base, *columns):
        self.kind, self.base, self.columns = kind, base, columns


class RandomViewTests(SourceCase):
    def begin(self, seed):
        self.rnd, self.plans, self.kinds, self.serial, self.done, self.last = random.Random(seed), {}, {}, 0, defaultdict(int), ''
        self.edit([["Code", "Region", "Qty", "Total"], *([self.rnd.choice(CODES), self.rnd.choice(WORDS), self.rnd.choice(NUMBERS),
                                                          self.rnd.choice(NUMBERS)] for _ in range(5))], 2, 2)
        self.table = seed % 3 == 2  # Every third run follows an Excel-style table instead of a named range.
        if self.table:
            mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Grid", r1=2, c1=2, r2=7, c2=5)
            mutate(self.book, action="source_save", name="Sales", sheet_table="Grid")
        else:
            self.source(reference="Sheet1!B2:E7")
        for column, kind in zip(self.definition()["columns"], ("code", "word", "number", "number")):
            self.kinds[column["id"]] = kind
        mutate(self.book, action="table_create", name="Goals", columns=[{"name": "Code"}, {"name": "Goal", "type": "integer"}])
        mutate(self.book, action="table_insert", table="Goals", rows=[{"Code": "c1", "Goal": 5}, {"Code": "c2", "Goal": 9}, {"Code": "c2", "Goal": 1}])

    # --- The present state ---

    def columns(self, kind=None):
        """Return the included columns of the source as ``{id: (name, sheet column)}``."""
        return {column["id"]: (column["name"], column["col"]) for column in live_sources.included(self.definition())
                if kind is None or self.kinds.get(column["id"], "word") == kind}

    def views(self):
        with self.book.lock:
            return saved_views.stored_views(self.book)

    def key(self, view):
        return view["id"], repr(view["dependencies"]), repr([column["name"] for column in view["columns"]])

    def remember(self, name, plan):
        view = next(view for view in self.views().values() if view["name"] == name)
        self.plans[self.key(view)] = plan

    def grid(self):
        """Return the rows of the source as the grid shows them, by column identity."""
        source, columns = self.definition(), self.columns()
        if source["row2"] < source["row1"]:
            return []
        cells = {(cell["row"], cell["col"]): cell for cell in self.book.read(source["sheet_id"], dict(
            r1=source["row1"], r2=source["row2"], c1=min(col for _, col in columns.values()), c2=max(col for _, col in columns.values())))["cells"]}
        rows = []
        for row in range(source["row1"], source["row2"] + 1):
            found = {key: cells.get((row, col), {}) for key, (_, col) in columns.items()}
            if any(cell.get("source") for cell in found.values()):
                rows.append({key: None if cell.get("error") or cell.get("calculation") == "error" or cell.get("source", "") == "" else cell.get("value")
                             for key, cell in found.items()})
        return rows

    def expected(self, view, rows, goals, views):
        plan = self.plans[self.key(view)]
        if plan.kind in ("rows", "gone", "none"):  # What a fix put there: a count of the source, of the table, or nothing.
            return [(dict(rows=len(rows), gone=len(goals), none=0)[plan.kind],)]
        if plan.kind == "count":
            return [(len(self.expected(views[plan.base], rows, goals, views)),)]
        if plan.kind == "shown":
            return [tuple(row[key] for key in plan.columns) for row in rows]
        if plan.kind == "joined":
            return [(goal, *(row[key] for key in plan.columns[1:])) for row in rows for code, goal in goals if code is not None and code == row[plan.columns[0]]]
        groups = defaultdict(list)
        for row in rows:
            groups[row[plan.columns[0]]].append(row[plan.columns[1]])
        return [(key, sum(value for value in values if value is not None) if any(value is not None for value in values) else None)
                for key, values in groups.items()]

    def compare(self, action):
        """Read every view from outside at once and again after calculation. Refusing is right only before."""
        views = self.views()
        early = {}
        for view in views.values():
            try:
                early[view["id"]] = self.outside(f'SELECT * FROM "{view["name"]}"')
            except sqlite3.OperationalError as error:
                self.assertRegex(str(error), "recalculating|locked|without a stored result", action)
        rows, goals = self.grid(), self.outside(f"SELECT Code, Goal FROM {self.goals()}") if self.goals() else []
        for view in views.values():
            want = flat(self.expected(view, rows, goals, views))
            self.assertEqual(flat(self.read(view["name"])), want, (action, view["sql"]))
            if view["id"] in early:
                self.assertEqual(flat(early[view["id"]]), want, (action, "before calculation finished", view["sql"]))
        with self.book.lock:
            stored = {item["name"]: saved_views.ddl(item) for item in (*live_sources.sources(self.book.db), *views.values())}
        self.assertEqual(dict(self.outside("SELECT name,sql FROM sqlite_schema WHERE type='view'")), stored)

    def read(self, name):
        """Read a view from outside as soon as its formula results are stored."""
        deadline = time.monotonic() + 30
        while True:
            try:
                return self.outside(f'SELECT * FROM "{name}"')
            except sqlite3.OperationalError as error:
                self.assertRegex(str(error), "recalculating|locked|without a stored result")
                self.assertLess(time.monotonic(), deadline, str(error))
                time.sleep(.01)

    def goals(self):
        with self.book.lock:
            return next((item["name"] for item in tables(self.book.db)), None)

    # --- Steps ---

    def draw(self):
        """Return a random SELECT over the present columns, and what it means."""
        rnd, named = self.rnd, {key: name for key, (name, _) in self.columns().items()}
        quote = lambda key: rnd.choice([view_name(named[key]), view_name(named[key]), f"s.{view_name(named[key])}"])  # noqa: E731
        views = [view for view in self.views().values() if self.plans[self.key(view)].kind != "count"]
        kind = rnd.choice(["shown", "grouped", "grouped", "joined", "count" if views else "shown"])
        codes, numbers = list(self.columns("code")), list(self.columns("number"))
        if kind == "count":
            base = rnd.choice(views)
            return f'SELECT count(*) AS "n" FROM {base["name"]}', Plan("count", base["id"])
        if kind == "joined" and codes and self.goals():
            code, other = codes[0], rnd.choice(list(named))
            goal, name = self.goals(), view_name(named[code])
            using = f"USING ({name})" if fold(named[code]) == "code" and rnd.random() < .5 else f"ON g.Code=s.{name}"
            return f"SELECT g.Goal AS \"The goal\", s.{view_name(named[other])} AS \"Other\" FROM Sales s JOIN {goal} g {using}", Plan("joined", None, code, other)
        if kind == "grouped" and numbers:
            group, number = rnd.choice(list(named)), rnd.choice(numbers)
            alias = rnd.choice(["Area", "Region", "k"])
            by = rnd.choice(["1", quote(group), quote(group)])
            return (f"SELECT {quote(group)} AS {alias}, sum({quote(number)}) AS {rnd.choice(['Total', 'Qty', 't'])} /* kept */ FROM Sales s "
                    f"GROUP BY {by}", Plan("grouped", None, group, number))
        chosen = rnd.sample(list(named), rnd.randint(1, len(named)))
        return "SELECT " + ", ".join(quote(key) for key in chosen) + " FROM Sales s", Plan("shown", None, *chosen)

    def submit(self, plan=None, **request):
        """Submit an edit. When it asks for fixes, cancel it or fix every view."""
        try:
            return mutate(self.book, **request)
        except EngineError as error:
            if error.body["code"] != "VIEW_REVIEW_REQUIRED":
                raise
            review = error.body["review"]
        if self.rnd.random() < .3:
            self.done["cancelled"] += 1
            return None
        self.done["asked"] += 1
        fixes, plans = [], {}
        for _ in range(8):
            open_views = [view for view in review["views"] if view["status"] == "needs_fix"]
            if not open_views:
                break
            for view in open_views:
                action = self.rnd.choice(view["fixes"])
                fix = dict(view=view["view"], action=action)
                if action == "edit":
                    lost = any(change["name"] == "Sales" and change["unavailable"] for change in review["changes"])
                    fix["sql"], plans[view["view"]] = ("SELECT 0 AS n", Plan("none", None)) if lost else (
                        "SELECT count(*) AS n FROM Sales", Plan("rows", None))
                fixes.append(fix)
            review = saved_views.check_fixes(self.book, dict(digest=review["digest"], fixes=fixes))
        self.assertTrue(review["complete"], review)
        before = {key: self.plans[self.key(view)] for key, view in self.views().items()}
        receipt = mutate(self.book, **request, view_review=dict(digest=review["digest"], fixes=fixes))
        for key, view in self.views().items():
            if self.key(view) not in self.plans:
                self.plans[self.key(view)] = plans.get(key) or self.shorter(before[key], view)
        return receipt

    def shorter(self, plan, view):
        """Return the plan of a view that lost columns it only showed."""
        used = {column for entry in view["dependencies"] for column in entry["columns"]}
        return Plan(plan.kind, plan.base, *(key for key in plan.columns if key in used))

    def step(self):
        rnd, source = self.rnd, self.definition()
        columns = self.columns()
        left, right = min(col for _, col in columns.values()), max(col for _, col in columns.values())
        top, bottom = source["row1"] - 1, source["row2"]
        sheet = self.outside(f"SELECT name FROM sheets WHERE id='{source['sheet_id']}'")[0][0]
        self.serial += 1
        action = rnd.choice(["value"] * 4 + ["rename"] * 4 + ["rows_insert", "rows_delete", "columns_insert", "columns_delete", "columns_delete",
                             "move", "sheet_rename", "clear_header"] + ["view_save"] * 4 + ["view_change", "view_delete", "view_rename",
                             "goals_row", "goals_schema"] + ["undo"] * 4 + ["redo"] + ["reopen", "outside"])
        if self.last in ("undo", "redo") and rnd.random() < .6:
            action = rnd.choice(["undo", "redo", "redo"])
        self.last = action
        failing = rnd.random() < .1
        if failing:
            injected = rnd.choice(["error", "error", "reader"])
            before = self.outside("SELECT * FROM dh_relational ORDER BY 1,2"), self.outside("SELECT sql FROM sqlite_schema ORDER BY 1"), len(self.book.undo), len(self.book.redo)
            with closing(sqlite3.connect(self.path, isolation_level=None)) as reader, mock.patch.object(
                    saved_views, "sync", **({"side_effect": EngineError("INJECTED", "x")} if injected == "error" else {"wraps": saved_views.sync})):
                if injected == "reader":
                    reader.execute("BEGIN")
                    reader.execute("SELECT count(*) FROM cells").fetchone()
                try:
                    self.perform(action, rnd, source, columns, left, right, top, bottom, sheet)
                except EngineError as error:
                    self.assertIn(error.body["code"], EXPECTED | {"INJECTED", "OUTCOME_UNKNOWN", "VIEW_REVIEW_REQUIRED"}, (action, str(error)))
                    self.done["failed"] += 1
                except sqlite3.OperationalError as error:
                    self.assertIn("locked", str(error))
            if self.done["failed"] and self.outside("SELECT * FROM dh_relational ORDER BY 1,2") == before[0]:
                self.assertEqual(self.outside("SELECT sql FROM sqlite_schema ORDER BY 1"), before[1])
            return action + " failing"
        try:
            self.perform(action, rnd, source, columns, left, right, top, bottom, sheet)
            self.done[action] += 1
        except EngineError as error:
            self.assertIn(error.body["code"], EXPECTED, (action, str(error)))
            self.done[f"refused with {error.body['code']}"] += 1
        return action

    def perform(self, action, rnd, source, columns, left, right, top, bottom, sheet):
        if action == "value" and bottom > top:
            key = rnd.choice(list(columns))
            kind = self.kinds.get(key, "word")
            values = NUMBERS if kind == "number" else CODES if kind == "code" else WORDS
            self.submit(action="edit", sheet=sheet, cells=[dict(row=rnd.randint(top + 1, bottom), col=columns[key][1], source=rnd.choice(values), kind="auto")])
        elif action in ("rename", "clear_header") and self.table:
            with self.book.lock:
                _, identity, grid = sheet_tables.tables(self.book.db)[0]
            names = [dict(column) for column in grid["columns"]]
            rnd.choice(names)["name"] = rnd.choice(NAMES)
            self.submit(action="sheet_table_save", sheet=sheet, table_id=identity, name="Grid", columns=names)
        elif action == "rename":
            self.submit(action="edit", sheet=sheet, cells=[dict(row=top, col=rnd.choice(list(columns.values()))[1], source=rnd.choice(NAMES), kind="auto")])
        elif action == "clear_header":
            self.submit(action="edit", sheet=sheet, cells=[dict(row=top, col=rnd.choice(list(columns.values()))[1], clear_input=True)])
        elif action == "rows_insert":
            self.submit(action=action, sheet=sheet, start=rnd.randint(1, bottom + 1))
        elif action == "rows_delete" and bottom > top:
            self.submit(action=action, sheet=sheet, start=rnd.randint(top + 1, bottom + 1))
        elif action == "columns_insert":
            self.submit(action=action, sheet=sheet, start=rnd.randint(1, right + 1))
        elif action == "columns_delete" and right > left:
            self.submit(action=action, sheet=sheet, start=rnd.randint(1, right + 1))
        elif action == "move":
            self.submit(action="move", sheet=sheet, r1=top, c1=left, r2=bottom, c2=right, row=rnd.randint(1, 6), col=rnd.randint(1, 6), cut_state=self.book.state())
        elif action == "sheet_rename":
            self.submit(action=action, sheet=sheet, name=f"S{self.serial}")
        elif action == "view_save" and len(self.views()) < 7:
            sql, plan = self.draw()
            mutate(self.book, action="view_save", name=f"V{self.serial}", sql=sql)
            self.remember(f"V{self.serial}", plan)
        elif action in ("view_change", "view_delete", "view_rename") and self.views():
            view = rnd.choice(list(self.views().values()))
            if action == "view_delete":
                self.submit(action=action, view=view["id"])
            elif action == "view_rename":
                mutate(self.book, action="view_save", view=view["id"], name=f"V{self.serial}")
            else:
                sql, plan = self.draw()
                if plan.kind != "count":
                    names = {item["id"]: item["name"] for item in self.views().values()}
                    try:
                        mutate(self.book, action="view_save", view=view["id"], sql=sql)
                    except EngineError as error:  # Another view reads it.
                        if error.body["code"] != "VIEW_REVIEW_REQUIRED":
                            raise
                        return
                    self.remember(names[view["id"]], plan)
        elif action == "goals_row" and self.goals():
            with self.book.lock:
                item = table(self.book.db, self.goals())
            mutate(self.book, action="table_insert", table=item["id"], rows=[{item["columns"][0]["name"]: rnd.choice(CODES[:3]), item["columns"][1]["name"]: rnd.randint(1, 9)}])
        elif action == "goals_schema" and self.goals():
            with self.book.lock:
                item = table(self.book.db, self.goals())
            extra = {"name": rnd.choice(["Region", "Other", f"New{self.serial}"])}
            review = table_schema.preview(self.book, dict(table=item["id"], columns=[*item["columns"], extra], expected_state=self.book.state(),
                                                          name=rnd.choice([item["name"], f"Goals{self.serial}"])))
            self.submit(action="table_schema", **review["source_request"], review_digest=review["review_digest"])
        elif action in ("undo", "redo"):
            mutate(self.book, action=action)
        elif action == "reopen":
            self.reopen()
        elif action == "outside":
            key = next(key for key, (_, col) in columns.items() if col == right)
            value = "3" if self.kinds.get(key) == "number" else "c1"
            row = bottom if self.table else rnd.choice([bottom, bottom, top])
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE cells SET source=?,kind='auto' WHERE sheet_id=? AND row=? AND col=?",
                           (rnd.choice(NAMES) if row == top else value, source["sheet_id"], row, right))

    def run_steps(self, seed, steps=None, seconds=None):
        self.begin(seed)
        started, count = time.monotonic(), 0
        while count < steps if steps else time.monotonic() - started < seconds:
            count += 1
            action = self.step()
            with self.book.lock:
                self.book.refresh()
            self.compare(f"seed {seed}, step {count}: {action}")
        self.reopen()
        self.compare("the end")
        return count

    def test_views_always_match_the_grid(self):
        total = defaultdict(int)
        for seed in range(5):
            with self.subTest(seed=seed):
                if seed:
                    self.book.close()
                    self.path.unlink()
                    self.start(create=True)
                self.run_steps(seed, steps=30)
                for action, count in self.done.items():
                    total[action] += count
        for action in ("rename", "columns_delete", "view_save", "undo", "redo", "failed", "asked"):
            self.assertGreater(total[action], 0, dict(total))


def fold(name):
    return name.lower()


def view_name(name):
    return '"' + name.replace('"', '""') + '"'


if __name__ == "__main__":
    unittest.main()
