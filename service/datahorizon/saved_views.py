# SPDX-License-Identifier: GPL-3.0-only
"""Saved views: queries that the workbook file holds as SQLite views, and the check of every change to what they read.

A definition is stored in ``dh_relational`` with the kind ``view``. Its SQL is complete: ``*`` is expanded when it is saved.
``dependencies`` lists the tables, sources and views that it reads directly, with the IDs of the columns it uses. A result
column of a view has its folded name as its ID.

``resolve`` decides what a change of names or columns does to the views. It lets SQLite compile each view against empty
tables with the old and the new names in the same places. A view whose program and result names stay the same needs
nothing. A renamed column is rewritten first. Any other view needs a fix from the user, and the edit waits for it.
``live_sources.finalize`` calls this at the end of every commit that changes a shape, so no command can skip the check.

Text that nobody has compiled before never compiles while the workbook is locked: ``prepare`` runs before the operation
takes the lock, and the operation uses its result only if the workbook has not changed since.
"""

from collections import OrderedDict
from contextlib import closing
import hashlib
import sqlite3
import time
import uuid

from . import live_sources, view_sql
from .engine import OPERATION_SECONDS, EngineError, encoded, require, sql_deadline, valid_uuid
from .query_sql import EXPRESSION_DEPTH, configure, execute
from .query_views import statement, zero_rows

KIND = "view"
ACTIONS = ("view_save", "view_delete", "view_restore")
FIELDS = {"id", "name", "sql", "columns", "dependencies", "problem", "names"}
COLUMN_FIELDS = {"name", "json", "decimal_total"}
MAX_VIEWS = 64
MAX_NESTING = 8
MAX_SQL = 64 * 1024  # What a person writes
MAX_EXPANDED = 256 * 1024  # After * was expanded or a name was rewritten
MAX_DEFINITION = 1024 * 1024
COMPILE_SECONDS = 2
MAX_REVIEWS = 8
_TYPES = {"integer": " INTEGER", "boolean": " INTEGER", "number": " REAL"}


def _quote(name):
    return live_sources._identifier(name)


def views(db):
    """Return every stored view, ordered by identity."""
    from .relational import objects
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < live_sources.FORMAT_VERSION:
        return []
    return [item for _, item in objects(db, KIND)]


def find(db, key):
    """Return the view with this identity or name."""
    require(isinstance(key, str), "INVALID_ARGUMENT", "A view name or ID is required")
    items = views(db)
    found = next((item for item in items if item["id"] == key), None) or next(
        (item for item in items if item["name"].lower() == key.lower()), None)
    require(found is not None, "VIEW_NOT_FOUND", "View does not exist", 404)
    return found


def create_sql(view):
    """Return the CREATE VIEW statement of a definition. The file must hold exactly this text."""
    head = f"CREATE VIEW {_quote(view['name'])}({','.join(_quote(column['name']) for column in view['columns'])}) AS\n"
    if view["problem"] is not None:
        # Its SQL could still compile, with a missing column read as text. This always fails, with the reason.
        fields = ",".join("NULL" for _ in view["columns"])
        reason = live_sources._text(view["problem"])
        return head + f"SELECT {fields} FROM (SELECT json_extract('{{}}',{reason}) AS ok) WHERE ok"
    return head + view["sql"]


def validate(item, taken):
    """Check the form of one stored definition. ``inspect`` checks what it means, without keeping the workbook closed."""
    from .relational import name
    try:
        columns = item["columns"]
        valid = (set(item) == FIELDS and isinstance(item["sql"], str) and 0 < len(item["sql"].encode()) <= MAX_EXPANDED
                 and item["sql"] == item["sql"].strip() and "\0" not in item["sql"]
                 and (item["problem"] is None and item["names"] is None or isinstance(item["problem"], str) and isinstance(item["names"], list)
                      and all(isinstance(entry, list) and len(entry) == 3 and all(isinstance(text, str) for text in entry)
                              for entry in item["names"]))
                 and isinstance(columns, list) and 1 <= len(columns) <= 256
                 and all(set(column) == COLUMN_FIELDS and isinstance(column["name"], str) and type(column["json"]) is bool
                         and type(column["decimal_total"]) is bool for column in columns)
                 and len({view_sql.fold(column["name"]) for column in columns}) == len(columns)
                 and isinstance(item["dependencies"], list)
                 and all(set(used) == {"relation", "columns", "times"} and valid_uuid(used["relation"]) and type(used["times"]) is int
                         and isinstance(used["columns"], list) and all(isinstance(column, str) for column in used["columns"])
                         for used in item["dependencies"]))
    except (KeyError, TypeError, AttributeError) as error:
        raise EngineError("INVALID_FORMAT", "Invalid stored view definition", 409) from error
    require(valid, "INVALID_FORMAT", "Invalid stored view definition", 409)
    name(item["name"])
    require(item["name"].lower() not in taken, "INVALID_FORMAT", "Duplicate SQL names", 409)
    taken.add(item["name"].lower())
    return item


# --- What a view can read -------------------------------------------------------------------------------------------

def table_entry(table):
    return dict(id=table["id"], name=table["name"], kind="table", problem=None,
                columns=[dict(id="_dh_row_id", name="_dh_row_id", type="key"),
                         *(dict(id=column["id"], name=column["name"], type=column["type"]) for column in table["columns"])])


def source_entry(source, marks=None):
    """``marks`` says for the columns whose views have to be asked why: they are ``moved`` or ``replaced``."""
    names = [live_sources.ROW, live_sources.ERRORS]
    row, errors = (dict(id=name, name=name) for name in names)
    columns = [dict(id=column["id"], name=column["name"], **({marks[column["id"]]: True} if marks and column["id"] in marks else {}))
               for column in live_sources.included(source)]
    return dict(id=source["id"], name=source["name"], kind="source", problem=source["problem"], columns=[row, *columns, errors])


def view_entry(view):
    return dict(id=view["id"], name=view["name"], kind=KIND, problem=view["problem"],
                columns=[dict(column, id=view_sql.fold(column["name"])) for column in view["columns"]])


def entries(tables, sources, marks=None):
    """Describe tables and sources by ID. ``marks`` maps a source to the marks of its columns."""
    return {item["id"]: item for item in (*map(table_entry, tables),
                                          *(source_entry(source, (marks or {}).get(source["id"])) for source in sources))}


def by_name(items):
    return {view_sql.fold(item["name"]): item for item in items}


def by_id(catalog):
    return {entry["id"]: entry for entry in catalog.values()}


def measure(definitions):
    """Return ``{id: (nesting depth, tables read)}``, counting everything inside a view each time it is used."""
    found, waiting = {}, dict(definitions)
    while waiting:
        ready = [identity for identity, view in waiting.items()
                 if not any(used["relation"] in waiting for used in view["dependencies"])]
        require(ready, "VIEW_CYCLE", "Views cannot read themselves", 409)
        for identity in ready:
            uses = [(found.get(used["relation"], (0, 1)), used["times"]) for used in waiting.pop(identity)["dependencies"]]
            found[identity] = 1 + max((depth for (depth, _), _ in uses), default=0), sum(reads * times for (_, reads), times in uses)
    return found


def _check_sizes(definitions):
    sizes = measure(definitions).values()
    depth, reads = max((depth for depth, _ in sizes), default=0), max((reads for _, reads in sizes), default=0)
    require(depth <= MAX_NESTING, "VIEW_LIMIT", f"Views can read other views at most {MAX_NESTING} levels deep", 409)
    require(reads <= view_sql.MAX_READS, "VIEW_LIMIT", f"A view reads at most {view_sql.MAX_READS} tables, counting each use of a "
            "view with everything it reads", 409)


# --- Compiling ------------------------------------------------------------------------------------------------------

def deadline_check(deadline, cancel_event=None):
    def check():
        require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Cancellation confirmed before commit", 409)
        require(time.monotonic() <= deadline, "TIMEOUT", "Checking the views exceeded the time budget")
    return check


class Shape:
    """An empty database with the columns that a view reads. It holds no data and needs no lock."""

    def __init__(self, check):
        self.check, self.db = check, sqlite3.connect(":memory:", isolation_level=None)
        if hasattr(self.db, "setconfig"):  # Python 3.12. The parser already refuses an unknown name in double quotes.
            self.db.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
            self.db.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DDL, False)

        def allow(*_):
            # SQLite calls this all the time while it compiles; a progress handler runs only with the statement.
            try:
                check()
            except EngineError:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        self.db.set_authorizer(allow)

    def close(self):
        self.db.close()

    def add(self, sql):
        self.check()
        try:
            self.db.execute(sql)
        except (sqlite3.Error, sqlite3.Warning) as error:
            self.check()  # Then SQLite was stopped, which it reports as a refusal.
            raise EngineError("INVALID_SQL", str(error)[:512], 409) from error

    def table(self, name, columns):
        """Add a table with ``(name, type)`` columns."""
        self.add(f"CREATE TABLE {_quote(name)}(" + ",".join(
            _quote(column) + (" INTEGER PRIMARY KEY" if kind == "key" else " TEXT" if kind and kind not in _TYPES else _TYPES.get(kind, ""))
            for column, kind in columns) + ")")

    def view(self, view):
        self.add(create_sql(view))

    def compile(self, sql):
        """Return the program and the result names of a statement."""
        self.check()
        try:
            with closing(self.db.execute("EXPLAIN " + sql)) as cursor:
                # Explain rows name the tables. Transaction holds the version of the schema.
                program = [row[:7] if row[1] != "Transaction" else row[:4] for row in cursor if row[1] != "Explain"]
            try:
                cursor = self.db.execute(zero_rows(sql))
            except sqlite3.OperationalError:  # VALUES cannot have a LIMIT.
                cursor = self.db.execute(f"SELECT * FROM (\n{sql}\n) LIMIT 0")
            with closing(cursor):
                return program, [column[0] for column in cursor.description]
        except (sqlite3.Error, sqlite3.Warning) as error:
            self.check()
            raise EngineError("INVALID_SQL", str(error)[:512], 409) from error


def define(name, sql, catalog, check, identity=None, written=True):
    """Check the SQL of a view and return its definition and warnings. ``catalog`` maps folded names to entries."""
    require(isinstance(sql, str) and "\0" not in sql, "INVALID_SQL", "SQL must be text")
    try:
        size = len(sql.encode())
    except UnicodeEncodeError as error:
        raise EngineError("INVALID_SQL", "SQL must be valid Unicode text") from error
    require(size <= (MAX_SQL if written else MAX_EXPANDED), "VIEW_LIMIT",
            f"The SQL of a view has at most {MAX_SQL if written else MAX_EXPANDED:,} bytes. Select fewer columns", 409)
    sql = statement(sql.removeprefix("\ufeff")).strip()
    require(bool(sql), "INVALID_SQL", "Write a SELECT")
    try:
        expanded, analysis = view_sql.expand(sql, catalog)
        require(len(expanded.encode()) <= MAX_EXPANDED, "VIEW_LIMIT",
                f"With every column of * named, the SQL has more than {MAX_EXPANDED:,} bytes. Select fewer columns", 409)
    except EngineError as error:
        if error.body.get("item") == "FULL JOIN" and "replacement" not in error.body:
            replacement = view_sql.full_join(sql, lambda key: {"table": "_dh_row_id", "source": live_sources.ROW}.get(
                catalog.get(view_sql.fold(key), {}).get("kind")))
            if replacement:
                error.body["replacement"] = replacement
        raise
    if written and analysis.shadowed is not None:
        raise EngineError("SQL_DENIED", f"A WITH query cannot use the name of the table, source or view {analysis.shadowed.name()}", 409,
                          position=analysis.shadowed.start)
    used, read = analysis.dependencies(), by_id(catalog)
    for entry in (read[relation] for relation in used) if written else ():
        require(entry["problem"] is None, "VIEW_BROKEN" if entry["kind"] == KIND else "SOURCE_BROKEN", entry["problem"] or "", 409)

    def compiled(hidden):
        with closing(Shape(check)) as shape:
            for relation, columns in used.items():
                shape.table(read[relation]["name"], [
                    (f"_dh_unused_{index}" if hidden and column["id"] not in columns else column["name"], column.get("type"))
                    for index, column in enumerate(read[relation]["columns"])])
            return shape.compile(expanded)
    program, labels = compiled(False)
    if expanded != sql:
        with closing(Shape(check)) as shape:
            for relation in used:
                shape.table(read[relation]["name"], [(column["name"], column.get("type")) for column in read[relation]["columns"]])
            # A name in ORDER BY can mean a column of * and, once that column is named, another result with the same name.
            original = shape.compile(sql)
            require((original[0], len(original[1])) == (program, len(labels)), "INVALID_SQL",
                    "DataHorizon could not find out which columns * stands for. Name the columns", 409)
    # SQLite is the judge of what the view uses: without the other columns it must compile to the same program.
    if compiled(True) != (program, labels):
        raise EngineError("INVALID_SQL", "DataHorizon could not find out which columns this SQL uses. Name the table of every column", 409)
    require(len(labels) == len(analysis.columns) <= 256, "VIEW_LIMIT", "A view has at most 256 columns", 409)
    require(all(label.strip() and len(label.encode()) <= 1024 and not any(ord(c) < 32 and c not in "\t\r\n" for c in label)
                for label in labels) and sum(len(label.encode()) for label in labels) <= 65536, "VIEW_LIMIT",
            "Column names need 1 to 1,024 bytes each and 65,536 together. Give long expressions a name with AS", 409)
    seen = set()
    repeated = next((label for label in labels if view_sql.fold(label) in seen or seen.add(view_sql.fold(label))), None)
    require(repeated is None, "DUPLICATE_COLUMN", f"Two result columns are named {repeated}. Give one another name with AS", 409)
    view = dict(id=identity or str(uuid.uuid4()), name=name, sql=expanded, problem=None, names=None,
                columns=[dict(name=label, json=column.json, decimal_total=column.decimal_total)
                         for label, column in zip(labels, analysis.columns)],
                dependencies=[dict(relation=relation, columns=sorted(columns), times=analysis.times[relation])
                              for relation, columns in sorted(used.items())])
    require(len(encoded(view).encode()) <= MAX_DEFINITION, "VIEW_LIMIT", "The view definition exceeds 1 MiB. Select fewer columns", 409)
    return view, analysis.warnings


# --- What a change does to the views --------------------------------------------------------------------------------

class Change:
    """The difference between two descriptions of one table, source or view."""

    def __init__(self, old, new):
        self.old, self.new = old, new
        self.gone = None  # Why nothing can read it any more, in words that follow its name
        if new is None:
            self.gone = "is being deleted"
        elif new["problem"] is not None and old["problem"] is None:
            self.gone = f"would no longer work: {new['problem'].partition('needs attention: ')[2]}"
        before = {column["id"]: column for column in old["columns"]}
        after = {column["id"]: column for column in new["columns"]} if new is not None else {}
        self.renamed = {key: after[key]["name"] for key in before if key in after and before[key]["name"] != after[key]["name"]}
        self.removed = {key: column["name"] for key, column in before.items() if key not in after}
        self.added = [column["name"] for key, column in after.items() if key not in before]
        self.moved = {key: column["name"] for key, column in after.items() if column.get("moved")}
        # The old names of columns that all got a new one at once. Until the user says that they were renamed, they are gone.
        self.replaced = {key: before[key]["name"] for key in self.renamed if after[key].get("replaced")}
        self.retyped = {key: after[key]["name"] for key in before.keys() & after.keys()
                        if any(before[key].get(trait) != after[key].get(trait) for trait in ("type", "json", "decimal_total"))}
        self.name = new["name"] if new is not None and new["name"] != old["name"] else None

    def __bool__(self):
        return bool(self.gone or self.renamed or self.removed or self.added or self.moved or self.retyped or self.name)

    def summary(self):
        names = {column["id"]: column["name"] for column in self.old["columns"]}
        pairs = {asked: [dict(before=names[key], after=name) for key, name in self.renamed.items() if (key in self.replaced) == asked]
                 for asked in (False, True)}
        return dict(id=self.old["id"], name=self.old["name"], kind=self.old["kind"], new_name=self.name,
                    unavailable=f"{self.old['name']} {self.gone}" if self.gone else None,
                    removed=[] if self.gone else sorted((self.removed | self.replaced).values()),
                    added=[*(pair["after"] for pair in pairs[True]), *self.added],
                    moved=sorted(self.moved.values()), renamed=pairs[False], replaced=pairs[True],
                    columns=[column["name"] for column in self.new["columns"]] if self.new is not None and not self.gone else [])


class Outcome:
    """The views after a change. ``items`` describes every view that the change touches, in the order of their fixes."""

    def __init__(self, definitions):
        self.definitions, self.items, self.warnings = dict(definitions), [], []

    @property
    def open(self):
        return [item for item in self.items if item["status"] in ("needs_fix", "waiting")]


def _pair(shapes, serial, old, new):
    """Add one table to both databases, with the same columns in the same places. Another name fills each gap."""
    before = {column["id"]: column for column in old["columns"]} if old is not None else {}
    after = {column["id"]: column for column in new["columns"]} if new is not None else {}
    order = [*before, *(key for key in after if key not in before)] or [None]
    for shape, entry, columns in ((shapes[0], old, before), (shapes[1], new, after)):
        shape.table(entry["name"] if entry is not None else f"_dh_absent_{serial}", [
            (columns[key]["name"], columns[key].get("type")) if key in columns else (f"_dh_absent_{serial}_{index}", None)
            for index, key in enumerate(order)])


def _names_read(sql):
    """Return every folded name in the SQL that could be a table."""
    try:
        return {view_sql.fold(token.name()) for token in view_sql.tokenize(sql) if token.kind in ("word", "quoted")}
    except EngineError:
        return set()


def resolve(old, new, definitions, check, *, edited=None, fixes=None, outside=False):
    """Find out what happens to every view when the tables and sources change from ``old`` to ``new``.

    ``definitions`` holds the views before the change, by ID. ``edited`` holds views that the operation itself created,
    changed or deleted (None). ``fixes`` maps view IDs to what the user chose. With ``outside`` another program made the
    change already, so a view that would need a fix is marked with its problem instead.
    """
    edited, fixes = edited or {}, fixes or {}
    result = Outcome(definitions)
    changes = {key: Change(entry, new.get(key)) for key, entry in old.items()}
    if not (outside or edited or fixes or any(changes.values())):
        return result
    if outside:  # A source or view with a problem keeps its last known columns, and its state already stops every reader.
        old, new = ({key: dict(entry, problem=None) for key, entry in shape.items()} for shape in (old, new))
        changes = {key: Change(entry, new.get(key)) for key, entry in old.items()}
    affected = {key for key, change in changes.items() if change}
    read = {used["relation"] for view in (*definitions.values(), *filter(None, edited.values())) for used in view["dependencies"]}
    old_catalog = by_name([*old.values(), *map(view_entry, definitions.values())])
    available = {key: entry for key, entry in new.items() if not (key in changes and changes[key].gone)}
    catalog = by_name(available.values())
    names = by_name([view_entry(view) for view in (*definitions.values(), *filter(None, edited.values()))])
    shapes = Shape(check), Shape(check)
    serial, unresolved, late = 0, set(), False
    waiting = {**{key: None for key in edited}, **{key: None for key in definitions}}
    inputs = {}
    for key in waiting:
        fix = fixes.get(key)
        view = edited[key] if key in edited else definitions[key]
        found = {used["relation"] for used in (view or definitions[key])["dependencies"]}
        if fix is not None and fix["action"] == "edit":
            found = {names[name]["id"] for name in _names_read(fix["sql"]) & names.keys()} - {key}
        inputs[key] = found
    try:
        for key in (*old, *(key for key in new if key not in old)):
            if key not in read:
                continue
            serial += 1
            _pair(shapes, serial, old.get(key), available.get(key))
        while waiting and not late:
            key = next((key for key in waiting if not inputs[key] & waiting.keys()), None)
            if key is None:  # Only a fix can close a circle.
                for key in waiting:
                    if key in fixes:
                        result.items.append(dict(view=key, name=definitions[key]["name"], status="needs_fix", problem="It would read itself",
                                                 error=dict(code="VIEW_CYCLE", message="Views cannot read themselves"), fixes=["edit"]))
                break
            del waiting[key]
            serial += 1
            before = definitions.get(key)
            if key in edited:
                after = edited[key]
                item = None
            else:
                try:
                    item, after = _one(before, changes, affected, unresolved, fixes.get(key), old_catalog, catalog, shapes, check, outside)
                except EngineError as error:
                    if not outside or error.body["code"] != "TIMEOUT":
                        raise
                    late = True
                    waiting[key] = None
                    break
                if any(used["relation"] in affected for used in before["dependencies"]):
                    affected.add(key)
            result.definitions[key] = after
            if after is None:
                del result.definitions[key]
            if item is not None:
                result.warnings += item.pop("_warnings", [])
                if item["status"] in ("needs_fix", "waiting"):
                    unresolved.add(key)
                if item["status"] != "unchanged":
                    result.items.append(item)
            entry = view_entry(after) if after is not None else None
            if outside:
                entry["problem"] = None
            if before is not None:
                changes[key] = Change(dict(view_entry(before), problem=None) if outside else view_entry(before), entry)
                if changes[key]:
                    affected.add(key)
            if entry is not None and key not in unresolved:
                catalog[view_sql.fold(entry["name"])] = entry
            same = item is not None and item["status"] in ("unchanged", "updated") and before["problem"] is None
            if same:  # The complete views, so that a change shows through every level.
                shapes[0].view(before)
                shapes[1].view(after)
            else:
                _pair(shapes, serial, view_entry(before) if before is not None else None, entry if key not in unresolved else None)
        for key in waiting if late else ():
            # Nobody can say whether these still work. One that reads something that changed must not run until someone looks.
            if any(used["relation"] in affected for used in definitions[key]["dependencies"]):
                affected.add(key)
                result.definitions[key], item = _broken(definitions[key], "it could not be checked in time after another program changed "
                                                        "what it reads. Save it again", by_id(old_catalog), _moved(definitions[key], changes))
                result.items.append(item)
        if not result.open and not outside:
            # A view that did not change itself can still be too deep now, because one below it is.
            _check_sizes(result.definitions)
        return result
    finally:
        for shape in shapes:
            shape.close()


def _broken(view, why, relations, moved):
    """Return a view that needs attention, and its item for the review.

    It remembers which column each name in its SQL means, because it recovers only when all of them are back. When a name
    has ``moved`` to another place, only the user can say what the view means, so it remembers nothing that can come back.
    """
    problem = f"View {view['name']} needs attention: {why}"
    names = [] if moved else view["names"] if view["problem"] is not None else _names(view, relations)
    return dict(view, problem=view["problem"] or problem, names=names), dict(view=view["id"], name=view["name"], status="broken", problem=problem)


def _names(view, relations):
    """Return ``[relation, column, name]`` for every column a view uses. ``relations`` maps IDs to entries."""
    return sorted([used["relation"], column["id"], view_sql.fold(column["name"])] for used in view["dependencies"]
                  for column in relations.get(used["relation"], {"columns": ()})["columns"] if column["id"] in used["columns"])


def _moved(view, changes):
    """Return the names of the columns a view uses that are in another place now."""
    return _used(view, changes, "moved")


def _used(view, changes, kind):
    return sorted(getattr(change, kind)[column] for used in view["dependencies"] if (change := changes.get(used["relation"])) is not None
                  for column in getattr(change, kind).keys() & set(used["columns"]))


def _one(before, changes, affected, unresolved, fix, old_catalog, catalog, shapes, check, outside):
    """Return what happens to one view, as an item for the review, and its definition after the change."""
    key, uses = before["id"], {used["relation"]: set(used["columns"]) for used in before["dependencies"]}
    touched = {relation: changes[relation] for relation in uses if relation in changes and changes[relation]}
    item = dict(view=key, name=before["name"], status="unchanged")
    reached = bool(uses.keys() & affected)
    moved, replaced = _moved(before, changes), _used(before, changes, "replaced")
    if before["problem"] is not None and fix is None:
        if moved:
            before = dict(before, names=[])
        elif reached or outside:
            try:  # The columns may be back.
                healed, _ = define(before["name"], before["sql"], catalog, check, key, written=False)
                if _came_back(healed, before, catalog):
                    return dict(item, status="healed"), _named_as(before, healed)
            except EngineError as error:
                if error.body["code"] in ("TIMEOUT", "CANCELLED"):
                    raise
        return item, before
    if uses.keys() & unresolved and not (fix is not None and fix["action"] == "delete"):
        return dict(item, status="waiting", problem="It reads a view that must be fixed first", fixes=[]), before
    if not reached and fix is None and not outside:
        return item, before
    gone = [change.gone for change in touched.values() if change.gone]
    try:
        old = view_sql.analyse(before["sql"], old_catalog) if touched else None
    except EngineError:  # Only another program can have stored such SQL.
        old = None
    if fix is not None and fix["action"] == "delete":
        if gone:
            return dict(item, status="deleted"), None
        error = dict(code="INVALID_FIX", message="Deleting this view is offered only when a table, source or view it reads goes away")
        return dict(_problem(item, before, uses, touched, old, catalog, shapes, check, None), error=error), before
    if fix is not None:
        try:
            if fix["action"] in ("match_names", "follow_renames"):
                if fix["action"] == "match_names":
                    require(moved and not replaced, "INVALID_FIX", "Matching by name is not enough for this view. Edit it" if moved else
                            "This view uses no column whose name another column has now")
                else:
                    require(replaced and not moved, "INVALID_FIX", "Following the new names is not enough for this view. Edit it" if replaced
                            else "This view uses no column of a source whose names are all new")
                view = _follow(before, touched, uses, old, catalog, shapes, check)
                return dict(item, status="fixed", sql=view["sql"], columns=[column["name"] for column in view["columns"]], warnings=[]), view
            sql = fix.get("sql")
            if fix["action"] == "remove_column":
                sql = _without(old, touched, uses, shapes)
                require(sql is not None, "INVALID_FIX", "The view does more with the column than show it. Edit the view")
            view, warnings = define(before["name"], sql, catalog, check, key, written=fix["action"] == "edit")
            return dict(item, status="fixed", sql=view["sql"], columns=[column["name"] for column in view["columns"]], warnings=warnings,
                        _warnings=[f"{before['name']}: {text}" for text in warnings]), view
        except EngineError as error:
            if error.body["code"] in ("TIMEOUT", "CANCELLED"):
                raise
            shown = _problem(item, before, uses, touched, old, catalog, shapes, check, None)
            return dict(shown, error={name: value for name, value in error.body.items() if name != "outcome"}), before
    try:
        if not reached:  # Another program can also have changed the stored definition itself.
            require(_same_use(define(before["name"], before["sql"], catalog, check, key, written=False)[0], before), "INVALID_SQL",
                    "Its stored definition does not match its SQL")
            return item, before
        require(not gone and not moved and not replaced, "INVALID_SQL", "")
        after = _follow(before, touched, uses, old, catalog, shapes, check)
        return (item, after) if after["sql"] == before["sql"] else (dict(item, status="updated", sql=after["sql"]), after)
    except EngineError as error:
        if error.body["code"] in ("TIMEOUT", "CANCELLED"):
            raise
        shown = _problem(item, before, uses, touched, old, catalog, shapes, check, error)
        if outside:
            why, lost = shown["problem"][0].lower() + shown["problem"][1:], shown["lost_columns"]
            if lost and not moved:  # What the view does with a column does not say that the column is missing.
                why = f"{_gone(lost)}. The view {why}"
            broken, item = _broken(before, why + (". Check the view and save it again" if moved else ""), by_id(old_catalog), moved)
            return item, broken
        return shown, before


def _follow(before, touched, uses, old, catalog, shapes, check):
    """Return the definition of a view with the new names of what it uses, or raise an error when it would mean something else."""
    columns, names = _renames(touched, uses)
    sql = before["sql"]
    if (columns or names) and old is not None:
        sql = view_sql.rename(old, columns, names)
        require(len(sql.encode()) <= MAX_EXPANDED, "VIEW_LIMIT", f"With the new name, the SQL has more than {MAX_EXPANDED:,} bytes")
    program, labels = shapes[0].compile(before["sql"])
    require(shapes[1].compile(sql) == (program, labels), "INVALID_SQL", "")
    # The same program reads the same columns, so only the SQL differs. Its result can still be of another kind.
    after = dict(before, sql=sql)
    require(len(encoded(after).encode()) <= MAX_DEFINITION, "VIEW_LIMIT", "With the new name, the definition exceeds 1 MiB")
    if any(change.retyped for change in touched.values()):
        after, _ = define(before["name"], sql, catalog, check, before["id"], written=False)
        require(_same_use(after, before), "INVALID_SQL", "")
        after = _named_as(before, after)
    return after


def _same_use(one, other):
    """Whether two definitions read the same columns and return as many."""
    return one["dependencies"] == other["dependencies"] and len(one["columns"]) == len(other["columns"])


def _named_as(before, view):
    """Keep the result names of the earlier definition. Another SQLite can name an expression without AS differently."""
    return dict(view, columns=[dict(column, name=old["name"]) for old, column in zip(before["columns"], view["columns"])])


def _came_back(healed, before, catalog):
    """Whether every name in a view means its old column again. One whose name was cleared and typed again has another ID."""
    def earlier(entry, column):
        old = next(used["columns"] for used in before["dependencies"] if used["relation"] == entry["relation"])
        return next((key for key in old if valid_uuid(key) and live_sources.cleared(key) == column), column)
    if [entry["relation"] for entry in healed["dependencies"]] != [entry["relation"] for entry in before["dependencies"]]:
        return False
    back = {entry["relation"]: {column: earlier(entry, column) for column in entry["columns"]} for entry in healed["dependencies"]}
    return _same_use(dict(healed, dependencies=[dict(entry, columns=sorted(back[entry["relation"]].values()))
                                                for entry in healed["dependencies"]]), before) and before["names"] == sorted(
        [relation, back[relation][column], name] for relation, column, name in _names(healed, by_id(catalog)))


def _without(analysis, touched, uses, shapes):
    """Return the SQL of a view without the removed columns it only shows, with every other change applied, or None."""
    gone = {relation: (change.removed.keys() | change.replaced.keys()) & uses[relation] for relation, change in touched.items()}
    if analysis is None or not any(gone.values()) or any(change.gone for change in touched.values()):
        return None
    try:
        sql = view_sql.remove_columns(analysis, gone)
        if sql is None:
            return None
        columns, names = _renames(touched, uses)
        if columns or names:
            sql = view_sql.rename(view_sql.analyse(sql, analysis.catalog), columns, names)
        shapes[1].compile(sql)
        return sql
    except EngineError as error:
        if error.body["code"] in ("TIMEOUT", "CANCELLED"):
            raise
        return None


def _renames(touched, uses):
    """Return the new names of the columns a view uses and of what it reads, by ID."""
    columns = {relation: {column: name for column, name in change.renamed.items() if column in uses[relation]}
               for relation, change in touched.items()}
    return {key: value for key, value in columns.items() if value}, {key: change.name for key, change in touched.items() if change.name}


def _problem(item, before, uses, touched, old, catalog, shapes, check, error):
    """Describe in plain words why a view needs a fix, and which fixes it can have."""
    reasons, lost, elsewhere, replaced = [], [], [], False
    for relation, change in touched.items():
        missing = change.removed | change.replaced
        removed, moved = missing.keys() & uses[relation], change.moved.keys() & uses[relation]
        replaced = replaced or bool(change.replaced.keys() & uses[relation])
        if change.gone:
            reasons.append(f"reads {change.old['name']}, which {change.gone}")
        elif (removed or moved) and old is not None:
            reasons.append(old.uses(relation, removed | moved))
            lost += sorted(missing[column] for column in removed)
            elsewhere += sorted(change.moved[column] for column in moved)
        elif retyped := change.retyped.keys() & uses[relation]:
            reasons.append(f"depends on the type of {', '.join(sorted(change.retyped[column] for column in retyped))}")
    if not reasons:
        message = str(error or "")
        fresh = [name for change in touched.values() for name in (*change.added, *change.renamed.values())]
        if "ambiguous column name: " in message or message.endswith("more than one table has it"):
            name = message.partition("ambiguous column name: ")[2] or message.partition(" is ambiguous")[0]
            reasons.append(f"uses {name}, and more than one table would have that column. Name the table in the SQL")
        elif error is not None and error.body["code"] == "VIEW_LIMIT":
            reasons.append(f"becomes too long. {message}")
        elif fresh:
            reasons.append(f"would mean something else with a column named {', '.join(fresh)}")
        else:
            reasons.append(f"cannot stay as it is. {message}".rstrip())
    text = " and ".join(reasons)
    if elsewhere:
        text += f". {_elsewhere(elsewhere)}" + (f". {_gone(lost)}" if lost else "")
    fixes = ["edit"]
    if bool(elsewhere) != replaced:  # A view with both kinds of columns needs new SQL.
        try:
            _follow(before, touched, uses, old, catalog, shapes, check)
            fixes.append("follow_renames" if replaced else "match_names")
        except EngineError as failure:
            if failure.body["code"] in ("TIMEOUT", "CANCELLED"):
                raise
    if lost and _without(old, touched, uses, shapes) is not None:
        fixes.append("remove_column")
    if any(change.gone for change in touched.values()):
        fixes.append("delete")
    return dict(item, status="needs_fix", problem=text[0].upper() + text[1:], lost_columns=lost, fixes=fixes, sql=before["sql"])


def _elsewhere(names):
    return f"{_listed(names)} {'is now the name of another column' if len(names) == 1 else 'are now the names of other columns'}"


def _gone(names):
    return f"{_listed(names)} {'is' if len(names) == 1 else 'are'} no longer there"


def _listed(names):
    """Return at most five names as text."""
    return ", ".join(name if len(name) <= 40 else name[:39] + "\u2026" for name in names[:5]) + (" and more" if len(names) > 5 else "")


# --- Reviews: what an edit needs before it can commit ---------------------------------------------------------------

class Review:
    """An edit that waits for fixes. It holds everything needed to check them without the workbook.

    ``charts`` lists the charts that read each view (``charts.view_use``). They never ask for a fix. The review says which
    ones would lose what they show.
    """

    def __init__(self, old, new, definitions, edited, crowded, charts=None):
        self.old, self.new, self.definitions, self.edited, self.crowded = old, new, definitions, edited, crowded
        self.charts = charts or {}
        self.digest = hashlib.sha256(encoded([
            [entry for key, entry in sorted(old.items()) if entry != new.get(key)],
            [entry for key, entry in sorted(new.items()) if entry != old.get(key)],
            sorted(definitions.items()), sorted(edited.items()), crowded]).encode()).hexdigest()

    def resolve(self, fixes, check):
        return resolve(self.old, self.new, self.definitions, check, edited=self.edited,
                       fixes={key: fix for key, fix in fixes.items() if key in self.definitions})

    def chart_effects(self, outcome, check):
        """Return ``{view: (new names of its columns, charts that lose a column)}`` for the views that charts read.

        A column of a view is renamed when the new SQL runs the same program and only the result names differ. Then the
        charts follow it. Otherwise nobody can say which column is which, and a chart whose column is gone shows nothing.
        """
        found = {}
        for key, charts in self.charts.items() if outcome is not None else ():
            before, after = self.definitions.get(key), outcome.definitions.get(key)
            if before is None or before["columns"] == (after or before)["columns"] and after is not None:
                continue
            names = {view_sql.fold(column["name"]) for column in before["columns"]}
            present = {view_sql.fold(column["name"]) for column in after["columns"]} if after is not None else set()
            renamed = _new_names(before, after, self.new, outcome.definitions, check) if after is not None else {}
            lost = [dict(chart, columns=[column["name"] for column in before["columns"] if view_sql.fold(column["name"]) in gone])
                    for chart in charts if (gone := (set(chart["columns"]) & names) - present - renamed.keys())]
            found[key] = renamed, lost
        return found

    def describe(self, outcome, fixes, effects=None):
        """Return the review as the interfaces show it."""
        sources = [dict(entry, status="fixed" if entry["source"] in fixes else "needs_fix", fixes=["leave_out"]) for entry in self.crowded]
        changes = [change.summary() for key, entry in self.old.items() if (change := Change(entry, self.new.get(key)))]
        items, size = [], 0
        for item in outcome.items:
            size += len(item.get("sql") or "")
            if lost := (effects or {}).get(item["view"], ((), ()))[1]:
                item = dict(item, charts=lost)
            items.append(dict(item, sql=None) if "sql" in item and size > 1024 * 1024 else item)  # Read the view for its SQL.
        return dict(digest=self.digest, complete=not outcome.open and all(entry["status"] == "fixed" for entry in sources),
                    summary=self.summary(changes, len(outcome.items)), changes=changes, sources=sources, views=items)

    def summary(self, changes, count):
        said = []
        for change in changes:
            if change["unavailable"]:
                said.append(f"{change['name']} would no longer be available")
            for key, verb in (("removed", "loses"), ("added", "gets")):
                if change[key]:
                    said.append(f"{change['name']} {verb} {_listed(change[key])}")
            if change["moved"]:
                said.append(f"{_elsewhere(change['moved'])} in {change['name']}")
            said += [f"{change['name']}.{_listed([item['before']])} becomes {_listed([item['after']])}" for item in change["renamed"][:5]]
            if change["new_name"]:
                said.append(f"{change['name']} becomes {change['new_name']}")
        said = said or ["The change"]
        return f"{'; '.join(said)}" + (f". This affects {count} view{'s' if count != 1 else ''}" if count else "")


def _new_names(before, after, relations, views, check):
    """Return ``{folded old name: new name}`` for the result columns that a view got under another name, or nothing.

    Only a name that no other column of the view had counts as new, like the header of a sheet column."""
    names, now = [[view_sql.fold(column["name"]) for column in view["columns"]] for view in (before, after)]
    pairs = {old: after["columns"][place]["name"] for place, old in enumerate(names)
             if len(names) == len(now) and names[place] != now[place] and old not in now and now[place] not in names}
    if not pairs or before["problem"] is not None or after["problem"] is not None or before["dependencies"] != after["dependencies"]:
        return {}
    entry = {**relations, **{key: view_entry(view) for key, view in views.items()}}
    try:
        with closing(Shape(check)) as shape:
            for used in before["dependencies"]:
                shape.table(entry[used["relation"]]["name"], [(column["name"], column.get("type")) for column in entry[used["relation"]]["columns"]])
            return pairs if shape.compile(before["sql"])[0] == shape.compile(after["sql"])[0] else {}
    except EngineError as error:
        if error.body["code"] in ("TIMEOUT", "CANCELLED"):
            raise
        return {}  # What the view reads got another name in the same edit.


def parse_fixes(names, request):
    """Return the chosen fixes by view or source ID. ``names`` maps lower-case names to IDs."""
    require(isinstance(request, dict) and set(request) <= {"digest", "fixes"} and isinstance(request.get("digest"), str)
            and isinstance(request.get("fixes", []), list), "INVALID_ARGUMENT", "view_review needs the digest of a review and a list of fixes")
    found = {}
    for fix in request.get("fixes", []):
        valid = isinstance(fix, dict) and (
            set(fix) == {"source", "action"} and fix["action"] == "leave_out" or
            set(fix) == {"view", "action"} and fix["action"] in ("remove_column", "match_names", "follow_renames", "delete") or
            set(fix) == {"view", "action", "sql"} and fix["action"] == "edit" and isinstance(fix["sql"], str))
        require(valid, "INVALID_ARGUMENT", "A fix is edit with sql, remove_column, match_names, follow_renames or delete for a view, or "
                "leave_out for a source")
        key = fix.get("view", fix.get("source"))
        require(isinstance(key, str), "INVALID_ARGUMENT", "A fix names its view or source")
        key = names.get(key.lower(), key)
        require(key not in found, "INVALID_ARGUMENT", "Give each view one fix")
        found[key] = fix
    return found


def remember(book, review):
    book.view_reviews[review.digest] = review
    book.view_reviews.move_to_end(review.digest)
    while len(book.view_reviews) > MAX_REVIEWS:
        book.view_reviews.popitem(last=False)


def _reviewed(book, request, check):
    """Resolve the fixes in a request against the review they answer. Return ``(review, fixes, outcome)`` or None."""
    digest = request.get("digest") if isinstance(request, dict) else None
    with book.lock:
        review = book.view_reviews.get(digest) if isinstance(digest, str) else None
    names = {} if review is None else {view["name"].lower(): view["id"] for view in review.definitions.values()}
    names.update((entry["name"].lower(), entry["source"]) for entry in (review.crowded if review is not None else ()))
    fixes = parse_fixes(names, request)
    if review is None:
        return None
    known = {*review.definitions, *(entry["source"] for entry in review.crowded)}
    unknown = next((key for key in fixes if key not in known), None)
    require(unknown is None, "INVALID_FIX", f"The review has no view or source {unknown}", 409)
    return review, fixes, review.resolve(fixes, check)


def check_fixes(book, request):
    """Say what the chosen fixes would do, without changing anything. This needs no lock."""
    require(set(request) <= {"digest", "fixes"}, "INVALID_ARGUMENT", "A review check has a digest and fixes")
    check = deadline_check(time.monotonic() + 2 * COMPILE_SECONDS)
    found = _reviewed(book, request, check)
    require(found is not None, "STALE_REVIEW", "This review is no longer known. Submit the edit again for a new one", 409)
    review, fixes, outcome = found
    return review.describe(outcome, fixes, review.chart_effects(outcome, check))


# --- The commit -----------------------------------------------------------------------------------------------------

def stored_views(book):
    return {view["id"]: view for view in views(book.db)}


def apply_shapes(book, old, new, current, started, crowded, restored):
    """Bring the views in line with this commit, or refuse it. Return notes for the receipt, and the views.

    ``old`` and ``new`` describe the tables and sources before and after. ``current`` holds the views now and ``started``
    those that the operation started with, by ID. ``restored`` tells that Undo or Redo put back definitions that belong
    together.
    """
    before = current if restored else started
    edited = {key: current.get(key) for key in before.keys() | current.keys() if before.get(key) != current.get(key)}
    if not crowded and not edited and (not before or old == new):
        return {}, list(current.values())
    require(old == new or not any(edited.values()), "HOOK_CHANGED_SCHEMA_SOURCE", "A required hook changed what the view reads. Save it again", 409)
    from .charts import rename_view_columns, view_use
    review = Review(old, new, before, edited, crowded, view_use(book))
    check = deadline_check(book.deadline, book.cancel_event)
    work = book.view_work or {}
    chosen = work.get("fixes")
    if chosen is not None and chosen[0].digest == review.digest:
        _, fixes, outcome = chosen
        work["asked"] = False  # Answered.
    else:
        fixes, outcome = {}, review.resolve({}, check)
    effects = review.chart_effects(outcome, check)
    described = review.describe(outcome, fixes, effects)
    if not described["complete"]:
        remember(book, review)
        count = len(outcome.open) + sum(entry["status"] != "fixed" for entry in described["sources"])
        raise EngineError("VIEW_REVIEW_REQUIRED", f"{described['summary']}. {count} need{'s' if count == 1 else ''} a fix first", 409,
                          review=dict(described, stale=work.get("asked", False)))
    changed = [key for key in current.keys() | outcome.definitions.keys() if outcome.definitions.get(key) != current.get(key)]
    for key in changed:
        live_sources.store(book, outcome.definitions.get(key), KIND, key, last=key == changed[-1])
    for key, (renamed, _) in effects.items():
        if renamed:
            rename_view_columns(book, key, renamed)
    lost = {chart["id"]: chart["name"] for _, charts in effects.values() for chart in charts}
    names = {}
    for item in outcome.items:
        names.setdefault(item["status"], []).append(item["name"])
    notes = {}
    if outcome.items:
        notes["view_changes"] = [dict(id=item["view"], name=item["name"], change=item["status"]) for item in outcome.items]
        renamed = [f"{entry['before']} to {entry['after']}" for change in described["changes"] for entry in change["renamed"]]
        said = [f"Renamed {', '.join(renamed)}"] if renamed and "updated" in names else []
        said += [f"{len(found)} view{'s' if len(found) != 1 else ''} {'can be read again' if status == 'healed' else status}"
                 for status, found in names.items()]
        notes["view_notice"] = ". ".join(said) + "."
    if lost:
        notes["broken_charts"] = sorted(lost)
        said = f"{len(lost)} chart{'s' if len(lost) != 1 else ''} lost what {'they show' if len(lost) != 1 else 'it shows'}: {_listed(sorted(lost.values()))}."
        notes["view_notice"] = " ".join(filter(None, (notes.get("view_notice"), said)))
    if outcome.warnings:
        notes["view_warnings"] = outcome.warnings
    return notes, list(outcome.definitions.values())


# --- Changes by other programs --------------------------------------------------------------------------------------

def inspect(book, check):
    """Compare every source and view with the sheets as another program left them. The caller holds the workbook lock.

    Return the stored sources, their current definitions with notices, and the outcome for the views. The result is kept
    until the next commit accepts it, so new columns keep the IDs they get here.
    """
    if book.outside_changes is not None:
        return book.outside_changes
    stored = live_sources.sources(book.db)
    described = [live_sources._describe(book, source) for source in stored]
    found, marks = [entry[:2] for entry in described], {source["id"]: entry[3] for source, entry in zip(stored, described)}
    tables = _tables(book)
    current = stored_views(book)
    outcome = resolve(entries(tables, stored), entries(tables, [source for source, _ in found], marks), current, check,
                      outside=True)
    book.outside_changes = stored, found, outcome
    return book.outside_changes


def _tables(book):
    from .relational import tables
    return tables(book.db)


def adopt(book):
    """Accept what other programs changed, at the start of the first operation after it. Return notices."""
    if book.outside_checked:
        return []
    if not (live_sources.sources(book.db) or views(book.db)):
        book.outside_checked = True
        return []
    stored, found, outcome = inspect(book, deadline_check(book.deadline, book.cancel_event))
    book.outside_checked, book.outside_changes = True, None  # A failed commit puts the earlier values back.
    notices = []
    for before, (source, notes) in zip(stored, found):
        notices += notes
        if source != before:
            live_sources.store(book, source)
    for key, before in stored_views(book).items():
        after = outcome.definitions[key]
        if after != before:
            live_sources.store(book, after, KIND)
    notices += [item["problem"] if item["status"] == "broken" else f"View {item['name']} was {item['status']} after a change by another program"
                for item in outcome.items]
    if book.changes:
        present = {live_sources.KIND: live_sources.sources(book.db), KIND: views(book.db)}
        sync(book, [item for items in present.values() for item in items],
             [item for kind, items in present.items() for item in live_sources.at_start(book, kind, items).values()])
        book.changes.clear()  # They are not part of the operation, and Undo must not bring them back.
    return notices


def ddl(item):
    return create_sql(item) if "sql" in item else live_sources.view_sql(item)


def sync(book, wanted, earlier, restore=()):
    """Give the file the SQLite views of these definitions. ``earlier`` holds the ones that the operation started with.

    A view that another program changed stays as it is until the user restores it or its own definition changes.
    Return the names of the views that were put back that way.
    """
    actual = dict(book.db.execute("SELECT name,sql FROM main.sqlite_schema WHERE type='view'"))
    wanted = {item["name"]: ddl(item) for item in wanted}
    earlier = {item["name"]: item for item in earlier}
    replaced, create = [], []
    altered = set()
    for name in actual:
        if name not in wanted:
            book.db.execute(f"DROP VIEW main.{_quote(name)}")
    for name, sql in wanted.items():
        if actual.get(name) == sql:
            continue
        before = ddl(earlier[name]) if name in earlier else None
        changed_outside = before is not None and actual.get(name) != before
        if changed_outside and before == sql and name not in restore:
            altered.add(name)
            continue
        if changed_outside and name not in restore:
            replaced.append(name)
        if name in actual:
            book.db.execute(f"DROP VIEW main.{_quote(name)}")
        create.append(sql)
    for sql in create:
        book.db.execute(sql)
    book.altered_views = frozenset(altered)
    book.view_issues = None
    return replaced


def altered(definitions, signature):
    """Return the names of views whose SQL in the file is not what the definitions say."""
    actual = {name: sql for kind, name, sql in signature if kind == "view"}
    expected = {item["name"]: ddl(item) for item in definitions}
    require(actual.keys() <= expected.keys(), "SCHEMA_CHANGED",
            "The file contains a view that DataHorizon did not create; preserve the file for recovery", 409)
    return frozenset(name for name, sql in expected.items() if actual.get(name) != sql)


def definitions(book):
    """Return the sources, and the views by ID, as the next operation will find them."""
    if book.outside_checked:
        return live_sources.sources(book.db), stored_views(book)
    _, found, outcome = inspect(book, deadline_check(time.monotonic() + COMPILE_SECONDS))
    return [source for source, _ in found], outcome.definitions


def issues(book):
    """Return why each source and view that needs attention does, by ID. The caller holds the workbook lock."""
    if book.view_issues is not None:
        return book.view_issues
    found = {}
    try:
        sources, saved = definitions(book)
    except EngineError as error:
        if error.body["code"] != "TIMEOUT":
            raise
        sources, saved = live_sources.sources(book.db), stored_views(book)
    for item in (*sources, *saved.values()):
        if item["name"] in book.altered_views:
            word = "Source" if "target" in item else "View"
            found[item["id"]] = (f"{word} {item['name']} needs attention: another program changed or deleted its SQLite view. Restore the "
                                 "stored definition")
        elif item["problem"] is not None:
            found[item["id"]] = item["problem"]
    book.view_issues = found
    return found


def _ordered(saved):
    """Return the IDs of the views, each after the views it reads."""
    sizes = measure(saved)
    return sorted(saved, key=lambda key: sizes[key][0])


def inherited(saved, found):
    """Add the views that read, at any level, something that needs attention."""
    found = dict(found)
    for key in _ordered(saved) if found else ():
        cause = next((found[used["relation"]] for used in saved[key]["dependencies"] if used["relation"] in found), None)
        if key not in found and cause is not None:
            found[key] = f"View {saved[key]['name']} cannot be read: {cause}"
    return found


# --- Operations -----------------------------------------------------------------------------------------------------

def _snapshot(book, expected):
    """Copy the definitions while the workbook is locked."""
    with book.lock:
        book.refresh(deadline=time.monotonic() + COMPILE_SECONDS, settle=False)
        require(expected == book.state(), "STALE_STATE", "Workbook changed. Refresh and review the edit before retrying", 409)
        from .charts import view_use
        from .query_views import queries
        sources, saved = definitions(book)
        found = issues(book)
        tables = _tables(book)
        catalog = [*entries(tables, sources).values(), *map(view_entry, saved.values())]
        for entry in catalog:
            entry["problem"] = found.get(entry["id"], entry["problem"])
        schema = [sql for (sql,) in book.db.execute(
            "SELECT sql FROM main.sqlite_schema WHERE type IN ('table','index') AND name NOT GLOB 'sqlite_*' ORDER BY type DESC")]
        return dict(catalog=catalog, views=saved, tables=tables, sources=sources, queries=queries(book.db), schema=schema, charts=view_use(book))


def _build(snapshot, request, check):
    """Return ``(definition, warnings, saved query)`` for a view_save, without the workbook."""
    from .relational import name as sql_name
    from .query_views import definition_digest
    saved = snapshot["views"]
    key, query = request.get("view"), None
    require("query" in request or "definition_digest" not in request, "INVALID_ARGUMENT", "definition_digest belongs to a saved query")
    before = None
    if "view" in request:
        require(isinstance(key, str), "INVALID_ARGUMENT", "A view name or ID is required")
        before = saved.get(key) or next((view for view in saved.values() if view["name"].lower() == key.lower()), None)
        require(before is not None, "VIEW_NOT_FOUND", "View does not exist", 404)
    require(before is not None or len(saved) < MAX_VIEWS, "VIEW_LIMIT", f"A workbook holds at most {MAX_VIEWS} views", 409)
    title = sql_name(request.get("name", before["name"] if before else None))
    taken = next((entry for entry in snapshot["catalog"] if entry["name"].lower() == title.lower()
                  and entry["id"] != (before or {}).get("id")), None)
    require(taken is None, "VIEW_EXISTS", f"A table, source or view named {title} already exists", 409)
    sql = request.get("sql")
    if "query" in request:
        wanted = request["query"]
        query = next((item for item in snapshot["queries"] if isinstance(wanted, str) and wanted == item["id"]), None) or next(
            (item for item in snapshot["queries"] if isinstance(wanted, str) and wanted.casefold() == item["name"].casefold()), None)
        require(query is not None, "QUERY_NOT_FOUND", "Saved query does not exist", 404)
        require(request.get("definition_digest", definition_digest(query)) == definition_digest(query), "STALE_DEFINITION",
                f"The saved query {query['name']} has changed. Read it again before a view replaces it", 409)
        require(not query["parameters"], "VIEW_PARAMETERS", "A view cannot have parameters, so this saved query cannot become one", 409)
        sql = query["sql"] if sql is None else sql  # The user can change the query on the way.
    if sql is None:
        require(before is not None, "INVALID_ARGUMENT", "A new view needs sql, or a saved query to convert")
        problem = before["problem"] and before["problem"].replace(f"View {before['name']} ", f"View {title} ", 1)
        return dict(before, name=title, problem=problem), [], None
    view, warnings = define(title, sql, by_name(snapshot["catalog"]), check, before["id"] if before else None)
    definitions = {**saved, view["id"]: view}
    _check_sizes(definitions)
    compile_whole(snapshot, definitions, [f"SELECT * FROM {_quote(view['name'])}"], check)
    return view, warnings, query


def compile_whole(snapshot, definitions, statements, check):
    """Return the program of each statement over the real tables, sources and views, under the limits of a managed query."""
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
        for sql in snapshot["schema"]:
            db.execute(sql)
        for item in snapshot["sources"]:
            db.execute(ddl(item))

        def allow(*_):
            try:
                check()
            except EngineError:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        try:
            # While SQLite parses them. SQLite 3.54 can stop at the number of cursors before it looks at the expressions in a view.
            db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, EXPRESSION_DEPTH)
            for item in definitions.values():
                db.execute(ddl(item))
            configure(db)
            db.set_authorizer(allow)
            return [[row[:7] for row in execute(db, "EXPLAIN " + sql) if row[1] != "Explain"] for sql in statements]
        except sqlite3.Error as error:
            check()
            raise EngineError("VIEW_LIMIT", f"SQLite cannot run this view: {str(error)[:256]}", 409) from error


SAVE_FIELDS = {"name", "sql", "view", "query", "definition_digest"}
ENVELOPE = {"action", "sheet", "operation_id", "expected_state", "label"}


def prepare(book, request):
    """Do everything that compiles new SQL, before the operation takes the lock. Errors wait for their turn.

    An operation that was already committed returns its receipt whatever this finds.
    """
    work = {}
    try:
        if "view_review" in request:
            work["asked"] = True
            try:
                work["fixes"] = _reviewed(book, request["view_review"], deadline_check(time.monotonic() + OPERATION_SECONDS))
            except EngineError as error:
                work["refused"] = error
                raise
        if request.get("action") == "view_save":
            require(not set(request) - ENVELOPE - SAVE_FIELDS - {"view_review", "confirm_large_structure"}, "INVALID_ARGUMENT",
                    "Unsupported view field")
            work["save"] = _build(_snapshot(book, request.get("expected_state")), request, deadline_check(time.monotonic() + COMPILE_SECONDS))
            work["state"] = request["expected_state"]
    except EngineError as error:
        work["error"] = error
    return work


def mutate(book, request):
    """Create, change, delete or restore a view inside the caller's transaction."""
    from .relational import structure_hook, tables
    action = request["action"]
    allowed = ENVELOPE | dict(view_save=SAVE_FIELDS, view_delete={"view"}, view_restore={"view", "source"})[action]
    require(not set(request) - allowed, "INVALID_ARGUMENT", "Unsupported view operation field")
    if action == "view_restore":
        require(("view" in request) != ("source" in request), "INVALID_ARGUMENT", "Choose the view or source to restore")
        item = find(book.db, request["view"]) if "view" in request else live_sources.find(book.db, request["source"])
        require(item["name"] in book.altered_views, "VIEW_UNCHANGED", f"The SQLite view of {item['name']} is as DataHorizon stored it", 409)
        book.view_work["restore"] = {item["name"]}
        return {"view_id" if "view" in request else "source_id": item["id"]}
    catalog = tables(book.db)
    if action == "view_delete":
        view = find(book.db, request.get("view"))
        structure_hook(book, request, "before", catalog)
        live_sources.store(book, None, KIND, view["id"])
        structure_hook(book, request, "after", catalog)
        return dict(view_id=view["id"])
    view, warnings, query = book.view_work["save"]
    require(book.view_work["state"] == book.state(), "STALE_STATE", "Workbook changed. Refresh and review the edit before retrying", 409)
    structure_hook(book, request, "before", catalog)
    live_sources.check_name(book, view["name"], besides=view["id"])
    book.ensure_v18()
    live_sources.store(book, view, KIND)
    result = dict(view_id=view["id"], name=view["name"], columns=[column["name"] for column in view["columns"]])
    if warnings:
        result["view_warnings"] = warnings
    if query is not None:
        from .charts import query_to_view
        charts = query_to_view(book, query["id"], view["id"])
        book.db.execute("DELETE FROM main.dh_relational WHERE kind='query' AND id=?", (query["id"],))
        result.update(query_converted=query["id"], **(dict(charts_converted=charts) if charts else {}))
    structure_hook(book, request, "after", catalog)
    return result


def preview(book, request):
    """Check a definition without saving it, and say what it would do to the views that read it."""
    require(not set(request) - SAVE_FIELDS - {"expected_state"}, "INVALID_ARGUMENT", "Unsupported view field")
    check = deadline_check(time.monotonic() + COMPILE_SECONDS)
    snapshot = _snapshot(book, request.get("expected_state"))
    view, warnings, query = _build(snapshot, request, check)
    shapes = entries(snapshot["tables"], snapshot["sources"])
    outcome = resolve(shapes, shapes, snapshot["views"], check, edited={view["id"]: view})
    review = Review(shapes, shapes, snapshot["views"], {view["id"]: view}, [], snapshot["charts"])
    effects = review.chart_effects(outcome, check)
    charts = effects.get(view["id"], ({}, []))[1]
    if query is not None:  # Its charts read the view afterwards.
        present = {view_sql.fold(column["name"]) for column in view["columns"]}
        charts = [chart for chart in snapshot["charts"].get(query["id"], ()) if set(chart["columns"]) - present]
    if outcome.open:
        with book.lock:
            remember(book, review)
    return dict(state=request["expected_state"], view=view["id"] if "view" in request else None, name=view["name"], sql=view["sql"],
                columns=[column["name"] for column in view["columns"]], reads=_reads(view, snapshot["catalog"]), warnings=warnings,
                review=review.describe(outcome, {}, effects) if outcome.items else None, charts=charts)


def _reads(view, catalog):
    known = {entry["id"]: entry for entry in catalog}
    return [dict(id=used["relation"], name=known[used["relation"]]["name"], kind=known[used["relation"]]["kind"],
                 columns=[column["name"] for column in known[used["relation"]]["columns"] if column["id"] in used["columns"]])
            for used in view["dependencies"] if used["relation"] in known]


# --- Information ----------------------------------------------------------------------------------------------------

def _readiness(book, saved, reasons):
    """Return why other programs cannot read each view now, or None."""
    found = {}
    for key in _ordered(saved):
        found[key] = next((reason for used in saved[key]["dependencies"]
                           if (reason := found.get(used["relation"]) or reasons.get(used["relation"]))), None)
    return found


def _states(book):
    """Return the stored views, why each needs attention, and why other programs cannot read it now."""
    saved = stored_views(book)
    if not saved:
        return saved, {}, {}
    attention = inherited(saved, issues(book))
    return saved, attention, _readiness(book, saved, live_sources._reasons(book.db))


def overview(book):
    """List views briefly for the workbook information, which clients read after every edit."""
    saved, attention, reasons = _states(book)
    return [dict(id=key, name=view["name"], external_ready=key not in attention and reasons[key] is None, attention=attention.get(key))
            for key, view in saved.items()]


def used_by(saved):
    """Return the views that read each table, source and view directly."""
    found = {}
    for view in saved.values():
        for used in view["dependencies"]:
            found.setdefault(used["relation"], []).append(dict(id=view["id"], name=view["name"]))
    return found


def summaries(book):
    """Describe the views for the SQL schema tree."""
    saved, attention, reasons = _states(book)
    if not saved:
        return []
    from .charts import view_use
    charts = view_use(book)
    catalog = [*entries(_tables(book), live_sources.sources(book.db)).values(), *map(view_entry, saved.values())]
    return [dict(id=key, name=view["name"], columns=[column["name"] for column in view["columns"]],
                 charts=[{field: chart[field] for field in ("id", "name", "sheet")} for chart in charts.get(key, ())],
                 reads=[dict(id=entry["id"], name=entry["name"], kind=entry["kind"]) for entry in _reads(view, catalog)],
                 external_ready=key not in attention and reasons[key] is None, external_reason=attention.get(key) or reasons[key],
                 attention=attention.get(key), altered=view["name"] in book.altered_views)
            for key, view in saved.items()]


def read(book, request):
    """Return one view with its SQL."""
    require(set(request) == {"view", "expected_state"}, "INVALID_ARGUMENT", "Choose a view and the expected state")
    with book.lock:
        deadline = time.monotonic() + COMPILE_SECONDS
        book.refresh(deadline=deadline)
        with sql_deadline(book.db, deadline):
            require(request["expected_state"] == book.state(), "STALE_STATE", "Refresh the workbook catalog", 409)
            view = find(book.db, request["view"])
            summary = next(item for item in summaries(book) if item["id"] == view["id"])
            catalog = [*entries(_tables(book), live_sources.sources(book.db)).values(), *map(view_entry, views(book.db))]
            return dict(state=book.state(), view=dict(summary, sql=view["sql"], reads=_reads(view, catalog)))
