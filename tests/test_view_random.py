# SPDX-License-Identifier: GPL-3.0-only
"""Random edits, renames, reordered columns, new ranges, view changes, fixes, Undo, Redo, reopening and failed commits.

After every step another SQLite connection reads every view. The expected rows come from the grid and from a plain
Python description of each view. It names the columns by what they hold, which the test itself follows through every edit,
so the expected rows depend on no SQL, no column ID and no rule of the program.

Rows that were read earlier must be the present ones unless they are marked out of date. Charts must show the present values
of their column, or say that it is gone.
"""

from collections import defaultdict
from contextlib import closing
import random
import re
import sqlite3
import time
import unittest
from unittest import mock
import uuid

from datahorizon import charts, live_sources, names, saved_views, sheet_tables, table_schema, view_reads
from datahorizon.engine import EngineError
from datahorizon.formula import address
from datahorizon.query_jobs import QueryJobs
from datahorizon.relational import table, tables
from test_format_v9 import mutate
from test_live_sources import SourceCase
from test_view_reads import ReadCase

NUMBERS = ["", "1", "2", "7", "#N/A", "=1+1", "=3*2", "=1/0", "4", *["=$J$40+1", "=$J$40*2"] * 2]
WORDS = ["", "West", "East", "North", "#REF!", '="We"&"st"']
CODES = ["c1", "c2", "c3", ""]
NAMES = ["Region", "Qty", "Total", "Area", "Goal", "Code", "Name", "Note", "a", "select", 'x "y"', "Größe"]
NAME = '"(?:[^"]|"")*"'
LABELED = re.compile(f"SELECT ((?:{NAME}(?: AS {NAME})?(?:, )?)+) FROM \\((.*)\\)", re.DOTALL)
EXPECTED = {"NO_HISTORY", "REFERENCE_TRANSFORM_UNAVAILABLE", "VIEW_LIMIT", "DUPLICATE_COLUMN", "INVALID_SQL", "VIEW_EXISTS",
            "SOURCE_BROKEN", "COLUMN_ID_REQUIRED", "INVALID_SCHEMA", "VIEW_NOT_FOUND", "TABLE_HEADER_CHANGE", "INVALID_ARGUMENT", "DUPLICATE_TABLE_COLUMN"}


def flat(rows):
    """Make rows comparable: their order does not matter, nor does 2 against 2.0."""
    return sorted((tuple(float(value) if isinstance(value, (int, float)) else value for value in row) for row in rows), key=repr)


class Plan:
    """What a view returns. ``base`` is another view, and ``columns`` says what the columns it uses hold."""

    def __init__(self, kind, base, *columns):
        self.kind, self.base, self.columns = kind, base, columns


class RandomViewTests(SourceCase):
    def begin(self, seed):
        self.rnd, self.plans, self.serial, self.done, self.last = random.Random(seed), {}, 0, defaultdict(int), ''
        self.places = dict(code=2, word=3, number=4, amount=5)  # Which sheet column holds what
        self.kinds = dict(code="code", word="word", number="number", amount="number")
        self.kept, self.charts = {}, {}  # What was read from each view, and the view, column and place of each chart
        self.past = {}  # The places and plans before and after each edit in the history
        self.edit([["Code", "Region", "Qty", "Total"], *([self.rnd.choice(CODES), self.rnd.choice(WORDS), self.rnd.choice(NUMBERS),
                                                          self.rnd.choice(NUMBERS)] for _ in range(5))], 2, 2)
        self.table = seed % 3 == 2  # Every third run follows an Excel-style table instead of a named range.
        if self.table:
            mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Grid", r1=2, c1=2, r2=7, c2=5)
            mutate(self.book, action="source_save", name="Sales", sheet_table="Grid")
        else:
            self.source(reference="Sheet1!B2:E7")
        mutate(self.book, action="table_create", name="Goals", columns=[{"name": "Code"}, {"name": "Goal", "type": "integer"}])
        mutate(self.book, action="table_insert", table="Goals", rows=[{"Code": "c1", "Goal": 5}, {"Code": "c2", "Goal": 9}, {"Code": "c2", "Goal": 1}])

    # --- The present state ---

    def labels(self):
        """Return the column names of the source by sheet column, the columns whose header is blank, and the header texts."""
        source = self.definition()
        names = {column["col"]: column["name"] for column in source["columns"]}
        with self.book.lock:
            headers = {col: self.book.raw(source["sheet_id"], source["row1"] - 1, col) for col in names}
        texts = names if self.table else {col: cell["source"].strip() if cell is not None else "" for col, cell in headers.items()}
        return names, {col for col, text in texts.items() if not text}, texts

    def columns(self, kind=None):
        """Return the columns of the source as ``{what it holds: (name, sheet column)}``."""
        names, _, _ = self.labels()
        return {key: (names[col], col) for key, col in self.places.items() if kind is None or self.kinds[key] == kind}

    def views(self):
        with self.book.lock:
            return saved_views.stored_views(self.book)

    def commit(self, places=None, plans=None, **request):
        """Run an operation. When it commits, follow what it did to the columns, also through Undo and Redo.

        ``places`` maps what each column holds to its new sheet column. A column that the source gets holds something new.
        ``plans`` is called after the commit and returns the new plans.
        """
        kind, before = request["action"], (self.places, self.plans)
        entry = (self.book.undo if kind == "undo" else self.book.redo)[-1:] if kind in ("undo", "redo") else []
        receipt = mutate(self.book, **request)
        if entry:
            _, *states = self.past.get(id(entry[0]), (None, before, before))  # The first ones come from begin.
            self.places, self.plans = states[kind == "redo"]
        else:
            self.places = self.settle_places(self.places if places is None else places)
            found = self.views()
            self.plans = {key: plan for key, plan in (self.plans if plans is None else plans()).items() if key in found}
            states = before, (self.places, self.plans)
        stack = self.book.redo if kind == "undo" else self.book.undo
        if stack:
            self.past.setdefault(id(stack[-1]), (stack[-1], *states))
        return receipt

    def settle_places(self, places):
        cols = {column["col"] for column in self.definition()["columns"]}
        places = {key: col for key, col in places.items() if col in cols}
        for col in sorted(cols - set(places.values())):
            key = f"new{len(self.kinds)}"
            places[key], self.kinds[key] = col, "word"
        return places

    def grid(self):
        """Return the rows of the source as the grid shows them, by what each column holds."""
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
        plan = self.plans[view["id"]]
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
        return [(key, sum(value for value in values if isinstance(value, (int, float))) if any(value is not None for value in values) else None)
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
        fresh = {}
        rows, goals = self.grid(), self.outside(f"SELECT Code, Goal FROM {self.goals()}") if self.goals() else []
        for view in views.values():
            want = flat(self.expected(view, rows, goals, views))
            fresh[view["id"]] = self.read(view["name"])
            self.assertEqual(flat(fresh[view["id"]]), want, (action, view["sql"]))
            if view["id"] in early:
                self.assertEqual(flat(early[view["id"]]), want, (action, "before calculation finished", view["sql"]))
        with self.book.lock:
            stored = {item["name"]: saved_views.ddl(item) for item in (*live_sources.sources(self.book.db), *views.values())}
        self.assertEqual(dict(self.outside("SELECT name,sql FROM sqlite_schema WHERE type='view'")), stored)
        self.compare_kept(action, views, fresh)
        self.compare_charts(action, views, fresh)

    def compare_kept(self, action, views, fresh):
        """Rows from an earlier read without a note must be what the view returns now, in the same order."""
        for key, (reads, rows) in list(self.kept.items()):
            with self.book.lock:
                why = view_reads.outdated(self.book, reads)
            self.done["out of date" if why else "current"] += 1
            if why is None:
                self.assertEqual(rows, fresh.get(key), (action, "not marked as out of date"))
            else:
                del self.kept[key]
        for key in views.keys() - self.kept.keys():
            with self.book.lock:
                self.kept[key] = view_reads.read_state(self.book, key), fresh[key]

    def compare_charts(self, action, views, fresh):
        """A chart keeps its column by name. Under another name it goes on only when the view is the same query."""
        with self.book.lock:
            present = {identity: charts.describe(self.book.db, sheet, identity, payload) for sheet, identity, payload in charts.objects(self.book)}
        for identity in list(self.charts.keys() - present.keys()):  # Undo or Redo of its creation, or its sheet is gone.
            del self.charts[identity]
        for identity in present:
            source = present[identity]["spec"]["series"][0]["values"]["source"]
            view = views.get(source["view_id"])
            labels = [column["name"].lower() for column in view["columns"]] if view else []
            _, name, place = self.charts.get(identity, (None, None, None))
            if name is not None and name.lower() != source["column"].lower():
                self.assertEqual(labels.index(source["column"].lower()), place, (action, "a chart shows another column"))
                self.assertNotIn(name.lower(), labels, action)
                self.done["chart followed"] += 1
            self.assertEqual(source["broken"], source["column"].lower() not in labels, action)
            self.done["chart broken" if source["broken"] else "chart whole"] += 1
            self.charts[identity] = source["view_id"], source["column"], labels.index(source["column"].lower()) if not source["broken"] else place
        if present:
            identity = self.rnd.choice(sorted(present))
            source = present[identity]["spec"]["series"][0]["values"]["source"]
            if not source["broken"]:
                place = self.charts[identity][2]
                self.assertEqual(self.resolve(identity), [float(row[place]) if isinstance(row[place], (int, float)) else None
                                                          for row in fresh[source["view_id"]]], action)

    def resolve(self, chart):
        """Return the values that a chart shows, or its error code."""
        jobs, job = self.book.chart_jobs(), f"c{time.monotonic_ns()}"
        with self.book.lock:
            state = self.book.state()
        jobs.start(dict(job_id=job, chart_id=chart, kind="resolve", expected_state=state))
        while (status := jobs.access(job))["status"] == "running":
            time.sleep(.002)
        jobs.access(job, "release")
        return status["result"]["resolved"]["series"][0]["values"] if status["status"] == "completed" else status["error"]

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
        views = [view for view in self.views().values() if self.plans[view["id"]].kind != "count"]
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

    def submit(self, places=None, **request):
        """Submit an edit. When it asks for fixes, cancel it or fix every view."""
        names, blank, _ = self.labels()
        old = {key: names[col] for key, col in self.places.items()}
        before = self.places
        try:
            receipt = self.commit(places, **request)
        except EngineError as error:
            if error.body["code"] != "VIEW_REVIEW_REQUIRED":
                raise
            review = error.body["review"]
        else:
            if receipt is not None and request["action"] not in ("undo", "redo"):
                now = {name.lower(): col for col, name in self.labels()[0].items()}
                for view in self.views().values():  # Nobody was asked, so every name must mean what it meant, and none has moved.
                    plan = self.plans[view["id"]]
                    self.assertEqual(self.by_name(plan, old, before, blank, request["action"]).columns, plan.columns, (request, view["sql"]))
                    if request["action"] in ("edit", "sheet_table_save"):
                        for key in plan.columns:
                            self.assertIn(now.get(old[key].lower()), (None, before[key]), (request, view["sql"]))
            return receipt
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
                action = next((action for action in ("match_names", "follow_renames") if action in view["fixes"] and self.rnd.random() < .7),
                              None) or self.rnd.choice(view["fixes"])
                self.done[action] += 1
                fix = dict(view=view["view"], action=action)
                if action == "edit":
                    lost = any(change["name"] == "Sales" and change["unavailable"] for change in review["changes"])
                    fix["sql"], plans[view["view"]] = ("SELECT 0 AS n", Plan("none", None)) if lost else (
                        "SELECT count(*) AS n FROM Sales", Plan("rows", None))
                fixes.append(fix)
            review = saved_views.check_fixes(self.book, dict(digest=review["digest"], fixes=fixes))
        self.assertTrue(review["complete"], review)
        chosen = {fix["view"]: fix["action"] for fix in fixes}

        def fixed():
            # With follow_renames, a view goes on with the columns that hold the same, so its plan stays.
            return {view: plans.get(view) or (self.by_name(plan, old, before, blank, request["action"]) if chosen.get(view) in ("match_names", "remove_column") else plan)
                    for view, plan in self.plans.items() if chosen.get(view) != "delete"}
        return self.commit(places, fixed, **request, view_review=dict(digest=review["digest"], fixes=fixes))

    def by_name(self, plan, old, before, was_blank, action):
        """Return what a view means after the user said that its names decide, without the columns that are gone.

        ``old`` holds the name and ``before`` the place that each column had, and ``was_blank`` the places without a header.
        """
        if action not in ("edit", "sheet_table_save", "name_save"):  # Whole columns moved, whatever their names are.
            return Plan(plan.kind, plan.base, *(key for key in plan.columns if key in self.places))
        names, blank, texts = self.labels()
        replaced = action != "name_save" and self.replaced(old, before, was_blank)
        now, had = {name.lower(): col for col, name in names.items() if col not in blank}, {name.lower() for name in old.values()}
        holds, found = {col: key for key, col in self.places.items()}, []
        moved = {key for key, name in old.items() if now.get(name.lower()) not in (None, before[key])}
        for key in plan.columns:
            col, place = now.get(old[key].lower()), before[key]
            if col is None and action != "name_save" and (place in blank or not moved) and (
                    place in was_blank if place in blank else not replaced and names[place].lower() not in had and (
                        texts[place].lower() not in had or re.fullmatch(re.escape(texts[place]) + "[0-9]+", old[key], re.IGNORECASE))):
                col = place  # It only got a new name, or never had one.
            if col is not None:
                found.append(holds[col])
        return Plan(plan.kind, plan.base, *found)

    def replaced(self, old, before, was_blank):
        """Whether several columns have a new name now and none kept its own. A blank header has no name."""
        names, blank, _ = self.labels()
        now, had = {name.lower() for col, name in names.items() if col not in blank}, {old[key].lower() for key, col in before.items() if col not in was_blank}
        changed = sum(names[col].lower() != old[key].lower() and not (col in blank and col in was_blank) for key, col in before.items() if col in names)
        return changed > 1 and not now & had

    def step(self):
        rnd, source = self.rnd, self.definition()
        columns = self.columns()
        left, right = min(col for _, col in columns.values()), max(col for _, col in columns.values())
        top, bottom = source["row1"] - 1, source["row2"]
        sheet = self.outside(f"SELECT name FROM sheets WHERE id='{source['sheet_id']}'")[0][0]
        self.serial += 1
        action = rnd.choice(["value"] * 4 + ["rename"] * 4 + ["rows_insert", "rows_delete", "columns_insert", "columns_delete", "columns_delete",
                             "move", "sheet_rename", "clear_header"] + ["reorder"] * 3 + ["rename_all"] * 2 + ["retarget"] * 2 + ["view_save"] * 4 + ["view_change", "view_delete", "view_rename", "view_labels", "view_labels",
                             "goals_row", "goals_schema", *["beside"] * 10, "chart", "chart", "chart"] + ["undo"] * 4 + ["redo"] + ["reopen", "outside", "outside_reorder", "outside_names"])
        if self.last in ("undo", "redo") and rnd.random() < .6:
            action = rnd.choice(["undo", "redo", "redo"])
        self.last = action
        failing = rnd.random() < .1 and not action.startswith("outside")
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
        elif action == "reorder" and self.table:
            with self.book.lock:
                _, identity, grid = sheet_tables.tables(self.book.db)[0]
            names = [dict(column) for column in grid["columns"]]
            for column, name in zip(names, rnd.sample([column["name"] for column in names], len(names))):
                column["name"] = name
            if rnd.random() < .4:  # One name is lost, and a new one comes in.
                rnd.choice(names)["name"] = f"Extra{self.serial}"
            self.submit(action="sheet_table_save", sheet=sheet, table_id=identity, name="Grid", columns=names)
        elif action == "reorder" and bottom > top and len(self.labels()[1]) < len(columns):
            cells, places = self.reordered(rnd, source, columns)
            self.submit(places, action="edit", sheet=sheet, cells=cells)
        elif action == "retarget" and not self.table and len(self.labels()[1]) < len(columns):
            self.retarget(rnd, sheet, columns, top, bottom)
        elif action in ("rename", "clear_header") and self.table:
            with self.book.lock:
                _, identity, grid = sheet_tables.tables(self.book.db)[0]
            names = [dict(column) for column in grid["columns"]]
            rnd.choice(names)["name"] = rnd.choice(NAMES)
            self.submit(action="sheet_table_save", sheet=sheet, table_id=identity, name="Grid", columns=names)
        elif action == "rename_all" and self.table:
            with self.book.lock:
                _, identity, grid = sheet_tables.tables(self.book.db)[0]
            self.submit(action="sheet_table_save", sheet=sheet, table_id=identity, name="Grid", columns=[
                dict(column, name=name) for column, name in zip(grid["columns"], self.fresh_names(rnd, len(grid["columns"])))])
        elif action == "rename_all":
            self.submit(action="edit", sheet=sheet, cells=[dict(row=top, col=col, **(dict(source=name, kind="auto") if name else dict(clear_input=True)))
                                                           for (_, col), name in zip(columns.values(), self.fresh_names(rnd, len(columns), blank=True))])
        elif action == "outside_names" and not self.table:
            self.write_outside([(name, source["sheet_id"], top, col) for (_, col), name in zip(columns.values(), self.fresh_names(rnd, len(columns)))],
                               self.places)
        elif action == "rename":
            self.submit(action="edit", sheet=sheet, cells=[dict(row=top, col=rnd.choice(list(columns.values()))[1], source=rnd.choice(NAMES), kind="auto")])
        elif action == "clear_header":
            self.submit(action="edit", sheet=sheet, cells=[dict(row=top, col=rnd.choice(list(columns.values()))[1], clear_input=True)])
        elif action == "rows_insert":
            self.submit(action=action, sheet=sheet, start=rnd.randint(1, bottom + 1))
        elif action == "rows_delete" and bottom > top:
            self.submit(action=action, sheet=sheet, start=rnd.randint(top + 1, bottom + 1))
        elif action == "columns_insert":
            start = rnd.randint(1, right + 1)
            self.submit({key: col + (col >= start) for key, col in self.places.items()}, action=action, sheet=sheet, start=start)
        elif action == "columns_delete" and right > left:
            start = rnd.randint(1, right + 1)
            self.submit({key: col - (col > start) for key, col in self.places.items() if col != start}, action=action, sheet=sheet, start=start)
        elif action == "move":
            row, col = rnd.randint(1, 6), rnd.randint(1, 6)
            self.submit({key: place + col - left for key, place in self.places.items()}, action="move", sheet=sheet, r1=top, c1=left, r2=bottom,
                        c2=right, row=row, col=col, cut_state=self.book.state())
        elif action == "sheet_rename":
            self.submit(action=action, sheet=sheet, name=f"S{self.serial}")
        elif action == "view_save" and len(self.views()) < 7:
            sql, plan = self.draw()
            self.commit(plans=lambda: {**self.plans, self.identity(f"V{self.serial}"): plan}, action="view_save", name=f"V{self.serial}", sql=sql)
        elif action == "beside":  # Some formulas of the source read the cell in the first column.
            self.commit(action="edit", sheet=sheet, cells=[dict(row=40, col=rnd.choice([10, 10, 10, 12]), source=str(rnd.randint(1, 9)), kind="auto")])
        elif action == "chart" and self.views() and len(self.charts) < 5:
            view = rnd.choice(list(self.views().values()))
            self.commit(action="chart_create", sheet=sheet, spec=dict(spec_version=1, type="line", series=[dict(name=dict(text="s"), values=dict(
                source=dict(kind="view", view=view["id"], column=rnd.choice(view["columns"])["name"])))]))
        elif action in ("view_change", "view_delete", "view_rename", "view_labels") and self.views():
            shown = {view for view, *_ in self.charts.values()}
            view = rnd.choice([view for view in self.views().values() if action == "view_labels" and view["id"] in shown] or list(self.views().values()))
            if action == "view_labels":  # The same rows under other names
                known = LABELED.fullmatch(view["sql"])
                if known is None:
                    shown = [view_name(column["name"]) for column in view["columns"]]
                    known = LABELED.fullmatch(f"SELECT {', '.join(shown)} FROM ({view['sql']})")
                    self.commit(action="view_save", view=view["id"], sql=known[0])
                shown = [re.match(NAME, entry)[0] for entry in re.findall(NAME + f"(?: AS {NAME})?(?:, |$)", known[1])]
                labels = ", ".join(f'{name} AS "L{self.serial}x{place}"' if rnd.random() < .7 else name for place, name in enumerate(shown))
                self.commit(action="view_save", view=view["id"], sql=f"SELECT {labels} FROM ({known[2]})")
            elif action == "view_delete":
                self.submit(action=action, view=view["id"])
            elif action == "view_rename":
                self.commit(action="view_save", view=view["id"], name=f"V{self.serial}")
            else:
                sql, plan = self.draw()
                if plan.kind != "count":
                    try:
                        self.commit(plans=lambda: {**self.plans, view["id"]: plan}, action="view_save", view=view["id"], sql=sql)
                    except EngineError as error:  # Another view reads it.
                        if error.body["code"] != "VIEW_REVIEW_REQUIRED":
                            raise
        elif action == "goals_row" and self.goals():
            with self.book.lock:
                item = table(self.book.db, self.goals())
            self.commit(action="table_insert", table=item["id"], rows=[{item["columns"][0]["name"]: rnd.choice(CODES[:3]), item["columns"][1]["name"]: rnd.randint(1, 9)}])
        elif action == "goals_schema" and self.goals():
            with self.book.lock:
                item = table(self.book.db, self.goals())
            extra = {"name": rnd.choice(["Region", "Other", f"New{self.serial}"])}
            review = table_schema.preview(self.book, dict(table=item["id"], columns=[*item["columns"], extra], expected_state=self.book.state(),
                                                          name=rnd.choice([item["name"], f"Goals{self.serial}"])))
            self.submit(action="table_schema", **review["source_request"], review_digest=review["review_digest"])
        elif action in ("undo", "redo"):
            self.commit(action=action)
        elif action == "reopen":
            self.reopen()
        elif action == "outside":
            key = next(key for key, (_, col) in columns.items() if col == right)
            value = "3" if self.kinds[key] == "number" else "c1"
            row = bottom if self.table else rnd.choice([bottom, bottom, top])
            self.write_outside([(rnd.choice(NAMES) if row == top else value, source["sheet_id"], row, right)], self.places)
        elif action == "outside_reorder" and not self.table and bottom > top and len(self.labels()[1]) < len(columns):
            cells, places = self.reordered(rnd, source, columns)
            self.write_outside([(cell.get("source", ""), source["sheet_id"], cell["row"], cell["col"]) for cell in cells], places)

    def identity(self, name):
        return next(key for key, view in self.views().items() if view["name"] == name)

    def reordered(self, rnd, source, columns):
        """Return the cells of the same columns in another order, headers included, and their places. A column can get lost
        while another one comes in, as in a new export pasted over the old one. Columns without a header stay: their made-up
        names count places."""
        top, bottom, blank = source["row1"] - 1, source["row2"], self.labels()[1]
        named = [key for key, (_, col) in columns.items() if col not in blank]
        places, order, cells = sorted(columns[key][1] for key in named), rnd.sample(named, len(named)), []
        lost = None
        if rnd.random() < .5 and len(order) > 1:
            lost = rnd.choice(order)
            order.remove(lost)  # The new column often has the place of the lost one, where it is easy to take for it.
            order.insert(places.index(columns[lost][1]) if rnd.random() < .7 else rnd.randint(0, len(order)), None)
        with self.book.lock:
            header = rnd.choice(["Discount", "Note", "Area"])
            for col, key in zip(places, order):
                for row in range(top, bottom + 1):
                    raw = self.book.raw(source["sheet_id"], row, columns[key][1]) if key else dict(
                        source=header if row == top else rnd.choice(WORDS), kind="auto")
                    if key and row == top:
                        raw = dict(source=columns[key][0], kind="auto")  # Two equal headers could change places without a trace.
                    cells.append(dict(row=row, col=col, source=raw["source"], kind=raw["kind"]) if raw and raw["source"] else dict(row=row, col=col, clear_input=True))
        # A new column in the place of the lost one looks like the same column. The rule is to follow that while no other column
        # moves. With the same name, it is the same column to everyone.
        moved = any(key and columns[key][1] != col for col, key in zip(places, order))
        renamed = lost is not None and header.lower() not in {name.lower() for key, (name, _) in columns.items() if key != lost} and (
            not moved or header.lower() == columns[lost][0].lower())
        changed = {key or (lost if renamed and columns[lost][1] == col else self.fresh()): col for col, key in zip(places, order)}
        return cells, {**{key: col for key, col in self.places.items() if col in blank}, **changed}

    def fresh_names(self, rnd, count, blank=False):
        """Return a name for every column. Most are new, but a view can have used one of them, and one can be the old one."""
        names = [f"Fresh{self.serial}x{index}" for index in range(count)]
        for name in rnd.sample(NAMES, rnd.choice([0, 0, 1, 2])):
            names[rnd.randrange(count)] = name
        if blank and rnd.random() < .2:
            names[rnd.randrange(count)] = ""
        return names

    def fresh(self):
        key = f"new{len(self.kinds)}"
        self.kinds[key] = "word"
        return key

    def retarget(self, rnd, sheet, columns, top, bottom):
        """Write a new block with the same names in another order, and give the source's name that range."""
        row = next(row for row in range(20 + self.serial % 3, 200, 9) if row > bottom + 1 or row + 5 < top)
        order, col, places, cells = [key for key in columns if not self.definition_blank(key)], rnd.randint(1, 5), {}, []
        rnd.shuffle(order)
        order = order[:max(1, len(order) - (rnd.random() < .2))]
        if rnd.random() < .5:
            order.insert(rnd.randint(0, len(order)), None)
        for index, key in enumerate(order):
            kind, name = (self.kinds[key], columns[key][0]) if key else ("word", f"Extra{self.serial}")
            places[key or self.fresh()] = col + index
            values = [rnd.choice(NUMBERS if kind == "number" else CODES if kind == "code" else WORDS) for _ in range(4)]
            cells += [dict(row=row + offset, col=col + index, **(dict(source=value, kind="auto") if value else dict(clear_input=True)))
                      for offset, value in enumerate([name, *values])]
        self.commit(action="edit", sheet=sheet, cells=cells)
        with self.book.lock:
            name = next(item for item in names.names(self.book.db) if item["id"] == self.definition()["target"]["id"])
        self.submit(places, action="name_save", name_id=name["id"], name=name["name"],
                    reference=f"{sheet}!{address(row, col)}:{address(row + 4, col + len(order) - 1)}")

    def definition_blank(self, key):
        return self.places[key] in self.labels()[1]

    def write_outside(self, cells, places):
        """Write cells as another program does. A view that reads a column whose name another one has now must need attention, and
        no other view. Then the user saves such a view again, which says that its names are right."""
        old = {key: name.lower() for key, (name, _) in self.columns().items()}
        before, blank, views = self.places, self.labels()[1], self.views()
        with closing(sqlite3.connect(self.path)) as db, db:
            for source, sheet, row, col in cells:
                db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,?,?,'auto') ON CONFLICT(sheet_id,row,col) DO UPDATE SET "
                           "source=excluded.source,kind='auto'", (sheet, row, col, source))
        with self.book.lock:
            self.book.refresh()
        mutate(self.book, action="sheet_add", name=f"Extra{self.serial}")  # The first edit accepts the change.
        self.places = self.settle_places(places)
        now = {name.lower(): col for col, name in self.labels()[0].items()}
        moved = {column for column, name in old.items() if now.get(name) not in (None, before[column])}
        unclear = {key for key, plan in self.plans.items() if any(column in moved or moved and old[column] not in now for column in plan.columns)}
        if self.replaced(old, before, blank):
            unclear |= {key for key, plan in self.plans.items() if any(before[column] not in blank for column in plan.columns)}
        attention = {key for key, view in self.views().items() if view["problem"] is not None}
        self.assertLessEqual(unclear, attention)
        for key in sorted(attention, key=lambda key: self.plans[key].kind == "count"):
            self.done["attention"] += 1
            plan = self.by_name(self.plans[key], old, before, blank, "edit")
            sql = views[key]["sql"]
            if len(plan.columns) < len(self.plans[key].columns) or self.views()[key]["sql"] != sql:
                sql, plan = "SELECT count(*) AS n FROM Sales", Plan("rows", None)
            try:
                self.commit(plans=lambda: {**self.plans, key: plan}, action="view_save", view=key, sql=sql)
            except EngineError as error:  # A name of the view became ambiguous, or other views need the columns it had.
                self.assertIn(error.body["code"], ("VIEW_REVIEW_REQUIRED", "INVALID_SQL", "DUPLICATE_COLUMN"))
                for other in [*(view for view, item in self.plans.items() if item.kind == "count"), key]:
                    self.commit(action="view_delete", view=other)

    def run_steps(self, seed, steps=None, seconds=None):
        """Run one seed. IDs decide the order of the views, so they follow the seed too, and a failure comes back."""
        ids = random.Random(seed)
        with mock.patch.object(uuid, "uuid4", lambda: uuid.UUID(int=ids.getrandbits(128), version=4)):
            return self.random_steps(seed, steps, seconds)

    def random_steps(self, seed, steps, seconds):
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
        for seed in (2, 3, 6, 13, 15):  # Together they reach everything below.
            with self.subTest(seed=seed):
                if total:
                    self.book.close()
                    self.path.unlink()
                    self.start(create=True)
                self.run_steps(seed, steps=40)
                for action, count in self.done.items():
                    total[action] += count
        for action in ("rename", "reorder", "rename_all", "retarget", "columns_delete", "view_save", "undo", "redo", "failed", "asked",
                       "follow_renames", "current", "out of date", "chart whole", "chart broken", "chart followed"):
            self.assertGreater(total[action], 0, dict(total))


class RandomArrayTests(ReadCase):
    """Rows of a view whose formulas read cells that arrays in other places fill, leave, or cannot fill.

    No formula of the source names an array, and only calculation knows what an array fills. Every read is compared with
    one after calculation has finished. At no moment may the rows differ without a note.
    """
    READERS = ["=Arrays!C5", "=SUM(Arrays!C3:C9)", "=COUNT(Arrays!C:C)", "=Arrays!H1", "=Chain!B1", "=SUM(Chain!D2:D9)", "=Pick", "=SUM(Area)",
               "=IFERROR(VLOOKUP(4,Arrays!C1:D9,1,FALSE),0)", "=XLOOKUP(5,Arrays!C1:C9,Arrays!D1:D9,0)", "=Arrays!E4", "=J23", "=K23+1", "=Arrays!A1*2", "7",
               "=INDEX(Arrays!C1:C9,3)", "=SUBTOTAL(109,Arrays!C4:C9)", "=Fixed!E3", "=SUM(Fixed!E1:F9)", ""]
    ARRAYS = ["=SEQUENCE(A1)", "=SEQUENCE(A1,2)", "=IF(A2>2,SEQUENCE(A2),1)", "=FILTER(A1:A6,A1:A6>B1,0)", "=UNIQUE(A1:A6)", "=SEQUENCE(B2)", "=SORT(A1:A4)", "4", ""]

    def begin(self, seed):
        self.rnd, self.done = random.Random(seed), defaultdict(int)
        for name in ("Arrays", "Chain", "Fixed"):
            mutate(self.book, action="sheet_add", name=name)
        self.edit([["1", "2"], ["1", "=A1"], ["2"], ["3"], ["2"], ["5"]], sheet="Arrays")
        self.edit([["=C5+1"], ["=H1*2"]], 1, 8, "Arrays")  # Stored results between an array and the source
        self.edit([["=SEQUENCE(A1)"]], 1, 3, "Arrays")
        self.edit([["=SUM(Arrays!C4:C9)", "=A1+1", "", "=SEQUENCE(A1+1)"]], sheet="Chain")  # Another array decides the size of this one.
        mutate(self.book, action="fixed_array_set", sheet="Fixed", r1=1, c1=5, r2=4, c2=6, formula="=Arrays!C1:D4")
        mutate(self.book, action="name_save", name="Pick", reference="Arrays!C6")
        mutate(self.book, action="name_save", name="Area", formula="=Arrays!C4:C8")
        self.edit([["=SEQUENCE(1,Arrays!A1)"]], 23, 7)  # On the sheet of the source, below it
        # Each view reads one formula, because one result that is not stored already marks a source with every edit.
        for number in range(4):
            self.edit([["V"], [self.rnd.choice(self.READERS)]], 2 * number + 1, 1)
            self.source(f"S{number}", f"Sheet1!A{2 * number + 1}:A{2 * number + 2}")
            self.view(f"V{number}", f"SELECT V FROM S{number}")
        self.edit([["V"], ["2"]], 1, 12)
        self.source("Plain", "Sheet1!L1:L2")
        self.view("Still", "SELECT V FROM Plain")  # No formula and no array reaches it.
        self.jobs.max_views = 100

    def cell(self, sheet, row, col, text):
        mutate(self.book, action="edit", sheet=sheet, cells=[
            dict(row=row, col=col, source=text, kind="auto") if text else dict(row=row, col=col, clear_input=True)])

    def perform(self, volatile):
        rnd = self.rnd
        action = rnd.choice(["size"] * 8 + ["array", "array", "reader", "block", "block", "chain", "undo", "undo", "redo", "hide", "recalculate", "elsewhere", "elsewhere"])
        if action == "size":
            self.cell("Arrays", rnd.randint(1, 3), rnd.choice([1, 1, 2]), str(rnd.randint(1, 9)))
        elif action == "array":
            self.cell("Arrays", *rnd.choice([(1, 3), (4, 3), (1, 5), (4, 5)]), rnd.choice(self.ARRAYS + ["=SEQUENCE(RANDBETWEEN(1,9))"] * 3 * volatile))
        elif action == "reader":
            self.cell("Sheet1", 2 * rnd.randint(1, 4), 1, rnd.choice(self.READERS))
        elif action == "block":
            self.cell(rnd.choice(["Arrays", "Arrays", "Chain"]), rnd.randint(2, 8), rnd.choice([3, 4]), rnd.choice(["", "", "x"]))
        elif action == "chain":
            self.cell("Chain", 1, 1, rnd.choice(["=SUM(Arrays!C4:C9)", "=Arrays!C5", "=Arrays!H2"]))
        elif action == "hide":
            mutate(self.book, action="metadata_set", sheet="Arrays", namespace="presentation", id="view",
                   payload=dict(hidden_rows=sorted(rnd.sample(range(2, 9), rnd.randint(0, 3)))))
        elif action == "recalculate":
            self.book.recalculate()
        elif action == "elsewhere":
            self.cell("Arrays", rnd.randint(20, 30), 20, "x")
        else:
            mutate(self.book, action=action)
        return action

    def take(self):
        """Read every view. Return each with its rows and its note after the read."""
        return [(view, job, self.rows(job), self.old(job)) for view in ("V0", "V1", "V2", "V3") for job in [self.open(view)]]

    def run_steps(self, seed, steps, volatile=False):
        self.begin(seed)
        self.idle()
        before, still = self.take(), self.open("Still")
        for step in range(steps):
            try:
                action = self.perform(volatile)
            except EngineError as error:
                self.assertIn(error.body["code"], ("NO_HISTORY", "FIXED_ARRAY_CONFLICT"), str(error))
                continue
            where = f"seed {seed}, step {step}: {action}"
            at_once = [self.old(job) for _, job, _, _ in before]
            early = self.take() if self.rnd.random() < .3 else []
            self.idle()
            fresh = self.take()
            now = {view: rows for view, _, rows, _ in fresh}
            for (view, job, rows, _), note in zip(before, at_once):
                late = self.old(job)
                self.done["current" if late is None else "out of date"] += 1
                self.done["checking"] += note == view_reads.UNKNOWN
                self.assertNotEqual(late, view_reads.UNKNOWN, (where, "still checked when nothing is left to calculate"))
                if late is None or note is None:
                    self.assertEqual(rows, now[view], (where, view, "was not marked", note, late))
            self.assertIsNone(self.old(still), where)
            for view, _, rows, note in early:
                self.assertTrue(note is not None or rows == now[view], (where, view, "read before calculation finished", rows, now[view]))
            for view, _, rows, note in fresh:
                self.assertIsNone(note, (where, view))
            shown = {cell["row"]: None if cell.get("error") or not cell.get("source") else cell.get("value") for cell in
                     self.book.read(self.book.sheet("Sheet1"), dict(r1=1, r2=8, c1=1, c2=1))["cells"]}
            for number in range(4):
                self.assertEqual(now[f"V{number}"], [(shown.get(2 * number + 2),)] if 2 * number + 2 in shown else [], where)
            before = fresh

    def test_rows_without_a_note_are_current_when_arrays_change_their_size(self):
        total = defaultdict(int)
        for number, seed in enumerate((17, 18, 101)):  # Without the marks that follow an array, the first two fail.
            with self.subTest(seed=seed):
                if number:
                    self.jobs.close()
                    self.book.close()
                    self.path.unlink()
                    self.start(create=True)
                    self.jobs = QueryJobs(self.book)
                self.run_steps(seed, 7, volatile=seed == 101)
                for key, count in self.done.items():
                    total[key] += count
        for key in ("current", "out of date", "checking"):
            self.assertGreater(total[key], 0, dict(total))


def fold(name):
    return name.lower()


def view_name(name):
    return '"' + name.replace('"', '""') + '"'


if __name__ == "__main__":
    unittest.main()
