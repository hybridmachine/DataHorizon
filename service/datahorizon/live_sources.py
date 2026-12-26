# SPDX-License-Identifier: GPL-3.0-only
"""Sheet ranges that SQL can read through generated SQLite views (native format 18).

A source points at a defined name or an Excel-style sheet table. Its definition is stored in ``dh_relational`` with the
kind ``source``. Each source has one SQLite view of the same name that turns cells into rows and columns.

``finalize`` runs at the end of every managed commit. It follows the target's current rectangle and header row, lets
``saved_views`` check the views that read a changed source, rebuilds a view whose definition changed, and marks sources not
ready when the edit could have changed a formula result or a spilled array they show. ``settle`` runs when background calculation is idle and marks them ready again. A view reads
that state before any cell and fails while the source is not ready, so an outside reader never gets a partial total.

Definition changes are part of an edit's history, so Undo restores a source together with the cells it reads.
"""

from collections import defaultdict
from contextlib import closing
import json
import re
import sqlite3
import time
import uuid

from . import calculation_index, cell_values
from .calculation_session import OVERFLOW_CACHE_LIMIT
from .engine import EngineError, require, valid_uuid
from .view_sql import _TOKEN, RESERVED, fold

FORMAT_VERSION = 18
ACTIONS = ("source_save", "source_delete")
KIND = "source"
MAX_SOURCES = 64
# With _row and _errors a full source has the 256 columns and 64 KiB of labels that a managed query result allows.
MAX_COLUMNS = 254
MAX_LABEL_BYTES = 65536
MAX_COLUMN_CHARS = 255
ROW, ERRORS = "_row", "_errors"
FIELDS = {"id", "name", "target", "sheet_id", "row1", "row2", "columns", "owns_name", "header_lost", "problem"}
COLUMN_FIELDS = {"id", "name", "col", "included"}
INTERNAL = frozenset({"cells", "dh_calc_results", "dh_calc_sheets", "dh_source_state"})
CALCULATION_SECONDS = 30
MAX_OVERLAY = 200_000
# What a query looks at while it locks the workbook once, in about 20 ms: cells, or formulas that could fill other cells.
PART = 20_000
ARRAYS_PART = 200
# How many formulas an edit looks at to tell whether they can spill. One that has to be parsed counts as 25. It treats any
# further ones as if they could, because an operation may take 5 seconds.
MAX_EFFORT = 50_000
# Structural operations that neither move cells nor change names or sheet tables, so they cannot create an array.
QUIET = frozenset({"sheet_add", "sheet_reorder", "source_save", "source_delete", "view_save", "view_delete", "view_restore"})
_MADE_UP = re.compile(r"column[0-9]+", re.IGNORECASE)  # The name of a column without a header
FORMULA = "({0}.kind='formula' OR ({0}.kind='auto' AND {0}.source GLOB '=*'))"


def _text(value):
    return "'" + value.replace("'", "''") + "'"


def _identifier(value):
    return '"' + value.replace('"', '""') + '"'


def included(source):
    return [column for column in source["columns"] if column["included"]]


def sources(db):
    """Return every stored source definition, ordered by identity."""
    from .relational import objects
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return []
    return [item for _, item in objects(db, KIND)]


def find(db, key):
    """Return the source with this identity or SQL name."""
    require(isinstance(key, str), "INVALID_ARGUMENT", "A source name or ID is required")
    items = sources(db)
    found = next((item for item in items if item["id"] == key), None) or next(
        (item for item in items if item["name"].lower() == key.lower()), None)
    require(found is not None, "SOURCE_NOT_FOUND", "Source does not exist", 404)
    return found


# --- The generated view -------------------------------------------------------------------------------------------

def view_sql(source):
    """Return the CREATE VIEW statement for a source. The text is part of the native schema check."""
    columns = included(source)
    identity = _text(source["id"])
    missing = _text(f"Source {source['name']} has no state; open the workbook in DataHorizon")
    ready = (f"(SELECT CASE WHEN count(*)=1 AND max(reason) IS NULL THEN 1"
             f" ELSE json_extract('{{}}',coalesce(max(reason),{missing})) END AS ok"
             f" FROM dh_source_state WHERE source_id={identity}) g")
    if source["problem"] is not None:
        # The state holds the problem, so the view always fails with it. Its columns stay visible to schema readers.
        names = [ROW, *(column["name"] for column in columns), ERRORS]
        fields = ",\n ".join(f"NULL AS {_identifier(name)}" for name in names)
        return f"CREATE VIEW {_identifier(source['name'])} AS SELECT {fields}\nFROM {ready} WHERE g.ok=1"
    formula = FORMULA.format("c")
    result = ("(SELECT {0} FROM dh_calc_results r WHERE r.sheet=(SELECT number FROM dh_calc_sheets"
              f" WHERE sheet_id={_text(source['sheet_id'])}) AND r.row=c.row AND r.col=c.col)")
    stored = result.format("CASE r.kind WHEN 8 THEN NULL WHEN 2 THEN CAST(r.value AS NUMERIC) ELSE r.value END")
    absent = _text(f"Source {source['name']} has a formula without a stored result; open the workbook in DataHorizon")
    value = (f"CASE WHEN {formula} THEN CASE WHEN {result.format('1')} THEN {stored}"
             f" ELSE json_extract('{{}}',{absent}) END ELSE {cell_values.cell_sql('c')} END")
    error = (f"CASE WHEN {formula} THEN coalesce({result.format('r.kind=8')},0)"
             f" ELSE {cell_values.error_sql('c')} END")
    fields = ",\n ".join([
        f"v.row AS {_identifier(ROW)}",
        *(f"max(CASE WHEN v.col={column['col']} THEN v.value END) AS {_identifier(column['name'])}" for column in columns),
        f"sum(v.error) AS {_identifier(ERRORS)}"])
    # A formatted blank has the kind auto and no source. Everything else a person entered makes the row exist.
    return (f"CREATE VIEW {_identifier(source['name'])} AS SELECT {fields}\n"
            f"FROM (SELECT c.row AS row,c.col AS col,{value} AS value,{error} AS error"
            f"\n FROM {ready} CROSS JOIN cells c WHERE g.ok=1 AND c.sheet_id={_text(source['sheet_id'])}"
            f" AND c.row BETWEEN {source['row1']} AND {source['row2']}"
            f" AND c.col IN ({','.join(str(column['col']) for column in columns)})"
            f" AND NOT (c.kind='auto' AND c.source='')) v\nGROUP BY v.row")


# --- Definitions --------------------------------------------------------------------------------------------------

def validate(db, item, taken):
    """Check one stored definition; ``taken`` holds the lower-case SQL names used so far."""
    from .relational import name
    broken = EngineError("INVALID_FORMAT", "Invalid stored source definition", 409)
    try:
        target, columns = item["target"], item["columns"]
        valid = (set(item) == FIELDS and set(target) == {"kind", "id"} and target["kind"] in ("name", "sheet_table")
                 and valid_uuid(target["id"]) and isinstance(columns, list) and columns
                 and all(set(column) == COLUMN_FIELDS and valid_uuid(column["id"]) and type(column["included"]) is bool
                         and type(column["col"]) is int and 1 <= column["col"] <= 16384
                         and isinstance(column["name"], str) for column in columns)
                 and len({column["id"] for column in columns}) == len({column["col"] for column in columns}) == len(columns)
                 and len(included(item)) <= MAX_COLUMNS
                 and type(item["row1"]) is int and type(item["row2"]) is int and type(item["header_lost"]) is bool
                 and type(item["owns_name"]) is bool and (target["kind"] == "name" or not item["owns_name"])
                 and (isinstance(item["problem"], str) and (item["sheet_id"] is None or valid_uuid(item["sheet_id"]))
                      or item["problem"] is None and valid_uuid(item["sheet_id"]) and bool(included(item))))
        labels = [ROW, ERRORS, *(column["name"].lower() for column in included(item))]
        valid = valid and len(set(labels)) == len(labels) and _label_bytes(included(item)) <= MAX_LABEL_BYTES
    except (KeyError, TypeError, AttributeError) as error:
        raise broken from error
    if not valid:
        raise broken
    name(item["name"])
    require(item["name"].lower() not in taken, "INVALID_FORMAT", "Duplicate SQL names", 409)
    taken.add(item["name"].lower())
    return item


def _label_bytes(columns):
    return sum(len(label.encode()) for label in (ROW, ERRORS, *(column["name"] for column in columns)))


def _target(book, target):
    """Return ``(sheet_id, r1, c1, r2, c2, header names or None, first data row, last data row)``, or a problem text."""
    if target["kind"] == "name":
        from .names import names
        item = next((item for item in names(book.db) if item["id"] == target["id"]), None)
        if item is None:
            return "its defined name was deleted"
        if item.get("kind", "range") != "range" or item["row1"] is None:
            return f"the name {item['name']} no longer refers to a range"
        return (item["sheet_id"], item["row1"], item["col1"], item["row2"], item["col2"], None, item["row1"] + 1, item["row2"])
    from .sheet_tables import tables
    found = next(((sheet, payload) for sheet, identity, payload in tables(book.db) if identity == target["id"]), None)
    if found is None:
        return "its table was deleted"
    sheet, table = found
    return (sheet, table["r1"], table["c1"], table["r2"], table["c2"], [column["name"] for column in table["columns"]],
            table["r1"] + int(table["header_row"]), table["r2"] - int(table["totals_row"]))


def _header(book, sheet, row, col):
    """Return the text of a header cell. A line break or tab becomes a space, and a formula gives its own text."""
    raw = book.raw(sheet, row, col)
    text = raw["source"].strip() if raw is not None else ""
    text = text[1:] if text.startswith("'") else text
    return re.sub(r" *[\x00-\x1f\x7f][\x00-\x20\x7f]*", " ", text).strip()[:MAX_COLUMN_CHARS].rstrip()


def cleared(identity):
    """Return the ID that a column gets when its name is cleared. It keeps it when it gets a name again."""
    return str(uuid.uuid5(uuid.UUID(identity), "cleared"))


def _describe(book, source, *, exclude=None, strict=False, start=None):
    """Return the source with its current rectangle and columns, notices about columns left out, renamed columns that no
    longer fit, and what makes their views ask, by column ID: ``moved`` when the name is in another place now, and
    ``replaced`` when no column of the source kept its name.

    ``source["columns"]`` holds the columns known so far. A header that one of them already had means that column. Any other
    header is a new name for the column at that place, but only while every known column stays at its place. As soon as one
    of them is in another place, nobody can tell a rename from another column, and it counts as a new column. The same goes
    for an edit that leaves no name of a source with several columns, because it can be another table in the same place.
    When the source gets another range, only names count.
    ``adjust_structure`` and ``adjust_move`` have already moved the columns that an edit of whole rows or columns, or a
    cut, moved. A column stays left out like the column it was or, for a new one, like the column at its place.

    ``exclude`` lists the columns to leave out and replaces the earlier choice. ``strict`` refuses a source over a limit
    instead of leaving columns out. ``start`` is the source as the operation found it, if that is known.
    """
    def attention(problem, **changes):
        return dict(source, problem=f"Source {source['name']} needs attention: {problem}", **changes), [], [], {}
    found = _target(book, source["target"])
    if isinstance(found, str):
        # Keep the last known columns: they tell which column is which when the source gets a new range.
        return attention(found, sheet_id=None)
    if source["header_lost"]:
        return attention("the row with its column names was deleted. Choose its range again, or give its defined name "
                         "another range. The first row must hold the column names", sheet_id=None)
    sheet, r1, c1, r2, c2, names, first, last = found
    at = {column["col"]: column for column in source["columns"]} if (source["sheet_id"], source["row1"]) == (sheet, first) else {}
    stays = bool(at) and (min(at), max(at), source["row2"]) == (c1, c2, last)
    named = {column["name"].lower(): column for column in source["columns"]}
    wanted = {name.lower() for name in exclude or ()}
    revision = book.db.execute("SELECT revision FROM main.dh_meta").fetchone()[0]

    def identity(col, label):
        # The same edit, submitted again with an answer to its review, gives a new column the same ID.
        return str(uuid.uuid5(uuid.UUID(source["id"]), f"{revision}/{col}/{label}"))
    used, labels, columns, notices, crowded = {ROW, ERRORS, *RESERVED}, [], [], [], []
    for offset, col in enumerate(range(c1, c2 + 1)):
        text = names[offset] if names else _header(book, sheet, r1, col)
        label = text or f"Column{offset + 1}"
        base, suffix = label, 2
        while label.lower() in used:
            label, suffix = f"{base}{suffix}", suffix + 1
        used.add(label.lower())
        labels.append((col, label, text))
    taken = {label.lower() for _, label, text in labels if text}
    # The columns whose name is in another place now.
    moved = {named[label.lower()]["id"] for col, label, text in labels
             if stays and text and label.lower() in named and named[label.lower()] is not at.get(col)}
    replaced = stays and not moved and _replaced(at, labels, named, start or source)
    marks = dict.fromkeys(moved, "moved")
    for col, label, text in labels:
        # The number in a made-up name such as Column3 only counts places, so it says nothing while the range stays.
        before, here = named.get(label.lower()) if text or not stays else None, at.get(col)
        if before is None and stays and here is not None and here["name"].lower() not in taken and (
                text.lower() not in named or re.fullmatch(re.escape(text) + "[0-9]+", here["name"], re.IGNORECASE)):
            # With the header of another column, it is no new name either, although a number makes it another one.
            if not moved or here["name"].lower() == label.lower():
                before = here
        choice = before or here
        keep = choice["included"] if choice and exclude is None else label.lower() not in wanted
        # When the source is full, a column it already had goes before a renamed one, and that before a new one.
        turn = 2 if before is None or not before["included"] else int(before["name"] != label)
        # A column whose name was cleared is another column to SQL: a view must not follow it to a made-up name.
        same = before is not None and (text or before["name"].lower() == label.lower() or _MADE_UP.fullmatch(before["name"]) is not None)
        known = identity(col, label) if before is None else before["id"] if same else cleared(before["id"])
        if replaced and before is not None and same and before["name"] != label:
            marks[known] = "replaced"  # It keeps its ID, so that the user can say that the columns were renamed.
        columns.append((turn, dict(id=known, name=label, col=col, included=keep)))
    room, left = MAX_COLUMNS, MAX_LABEL_BYTES - _label_bytes(())
    for turn, column in sorted(columns, key=lambda entry: entry[0]):
        size = len(column["name"].encode())
        if column["included"] and (room == 0 or size > left):
            require(not strict, "SOURCE_LIMIT",
                    f"A source holds at most {MAX_COLUMNS} columns and {MAX_LABEL_BYTES:,} bytes of column names; "
                    "leave columns out or shorten names")
            column["included"] = False
            notices.append(f"{source['name']}: column {column['name']} was left out because the source is full")
            if turn == 1:
                crowded.append(dict(source=source["id"], name=source["name"], column=column["name"], problem=(
                    f"The new name {column['name'][:60]} is too long: a source holds at most {MAX_LABEL_BYTES:,} bytes of column "
                    "names. Shorten it, or leave the column out")))
        if column["included"]:
            room, left = room - 1, left - size
    columns = [column for _, column in columns]
    missing = wanted - {column["name"].lower() for column in columns}
    require(not strict or not missing, "INVALID_ARGUMENT", "A column to leave out does not exist: " + ", ".join(sorted(missing)))
    placed = dict(sheet_id=sheet, row1=first, row2=last, columns=columns)
    if not any(column["included"] for column in columns):
        require(not strict, "SOURCE_LIMIT", "A source needs at least one column")
        return attention("every column it included was deleted", **placed)
    return dict(source, problem=None, **placed), notices, crowded, marks


def _replaced(at, labels, named, start):
    """Whether an edit gave several columns a new name and left none of the names that the source had."""
    names, renamed = {column["name"].lower() for column in start["columns"]}, 0
    for col, label, text in labels:
        here = at.get(col)
        if here is None:
            continue
        if text and (label.lower() in named or text.lower() in names and re.fullmatch(
                re.escape(text) + "[0-9]+", here["name"], re.IGNORECASE)):  # Only the number of a repeated name changed.
            return False
        # A blank header has only a made-up name, which counts places. It says nothing about the other columns.
        renamed += bool(text) or _MADE_UP.fullmatch(here["name"]) is None
    return renamed > 1


# --- Edits that move a source's columns ---------------------------------------------------------------------------

def store(book, item, kind=KIND, identity=None, last=True):
    """Write or, with None, delete a definition. Remember the earlier one, so that Undo restores it with the cells.

    Of several in a row, only the last needs to check the whole catalog.
    """
    from . import relational
    identity = item["id"] if item is not None else identity
    key = ("dh_relational", kind, identity)
    before = book.changes[key][0] if key in book.changes else relational.stored(book.db, kind, identity)
    book.changes[key] = [before, item]
    if before == item:
        del book.changes[key]
    if item is None:
        book.db.execute("DELETE FROM main.dh_relational WHERE kind=? AND id=?", (kind, identity))
    else:
        relational.store(book, kind, item, last=last)


def at_start(book, kind, items):
    """Return the definitions that the current operation started with, by ID. ``items`` holds the present ones."""
    found = {item["id"]: item for item in items}
    for key, (before, _) in book.changes.items():
        if key[:2] == ("dh_relational", kind):
            identity = key[2]
        elif key[:3] == ("row", "dh_relational", kind):  # Undo of a structural edit
            identity, before = key[3], json.loads(before[2]) if before is not None else None
        else:
            continue
        found.pop(identity, None)
        if before is not None:
            found[identity] = before
    return found


def adjust_structure(book, sheet_id, axis, start, count, delete):
    """Keep column identities at their new positions after whole rows or columns are inserted or deleted."""
    # The edit moves cells without listing them.
    book._source_formulas = {key: known for key, known in book._source_formulas.items() if known[0][0] != sheet_id}
    end = start + count - 1
    for source in sources(book.db):
        if source["sheet_id"] != sheet_id:
            continue
        if axis == "row":
            # Another row would silently become the column names. A sheet table refuses this edit itself.
            if delete and source["target"]["kind"] == "name" and start <= source["row1"] - 1 <= end < source["row2"]:
                store(book, dict(source, header_lost=True))
            else:
                _follow_rows(book, source)
            continue
        columns = []
        for column in source["columns"]:
            col = column["col"]
            if delete and start <= col <= end:
                continue
            columns.append(dict(column, col=col - count if delete and col > end else col + count if not delete and col >= start else col))
        if columns:  # Otherwise the whole range is gone, and _describe keeps the last known columns.
            store(book, dict(source, columns=columns))


def _follow_rows(book, source):
    """Accept the rows that an edit gave the target of a source, so that it does not look like another range."""
    found = _target(book, source["target"])
    if not isinstance(found, str) and found[6:] != (source["row1"], source["row2"]):
        source = dict(source, row1=found[6], row2=found[7])
        store(book, source)
    return source


def adjust_move(book, sheet_id):
    """Keep column identities after a cut moved a source's name or sheet table."""
    for source in sources(book.db):
        found = _target(book, source["target"]) if source["sheet_id"] == sheet_id else ""
        if isinstance(found, str):
            continue
        source = _follow_rows(book, source)
        shift = found[2] - min(column["col"] for column in source["columns"])
        if shift:
            store(book, dict(source, columns=[dict(column, col=column["col"] + shift) for column in source["columns"]]))


def adjust_name(book, name_id):
    """Accept the first row of a range that someone gave a name as the header, after the earlier header row was deleted."""
    for source in sources(book.db):
        if source["header_lost"] and source["target"]["id"] == name_id:
            store(book, dict(source, header_lost=False))


# --- Readiness ----------------------------------------------------------------------------------------------------

def _runs(source):
    """Yield ``(sheet, r1, c1, r2, c2)`` for each run of neighbouring included columns."""
    if source["row2"] < source["row1"]:
        return
    run = None
    for col in sorted(column["col"] for column in included(source)):
        if run and col == run[1] + 1:
            run[1] = col
            continue
        if run:
            yield source["sheet_id"], source["row1"], run[0], source["row2"], run[1]
        run = [col, col]
    yield source["sheet_id"], source["row1"], run[0], source["row2"], run[1]


def _unstored(book, runs):
    """Yield the key of every formula in these cells whose current result is not in the file."""
    # A read-only or distrusted workbook keeps its verified results in a temporary store, and the file's may be stale.
    missing = (" AND NOT EXISTS (SELECT 1 FROM main.dh_calc_results r WHERE r.sheet=(SELECT number FROM main.dh_calc_sheets"
               " WHERE sheet_id=c.sheet_id) AND r.row=c.row AND r.col=c.col)") if book.store.schema == "main" else ""
    for sheet, r1, c1, r2, c2 in runs:
        for row, col in book.db.execute(
                "SELECT row,col FROM main.cells c WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? AND "
                + FORMULA.format("c") + missing, (sheet, r1, r2, c1, c2)):
            yield sheet, row, col


def _plain(book, source):
    """Whether it is known that no formula result and no array can fill cells of a source. See ``_exposed``. The caller holds the lock."""
    place, holding, reached = book._source_formulas.get(source["id"], (None, True, True))
    return not holding and reached is False and place == _place(source)


def _place(source):
    """Return the cells a source reads, as a value that can be compared: its sheet, rows and set of columns."""
    return source["sheet_id"], source["row1"], source["row2"], frozenset(column["col"] for column in included(source))


def _reads(place, key):
    return key[0] == place[0] and place[1] <= key[1] <= place[2] and key[2] in place[3]


def _holding(book, sheet, boxes, matters=None):
    """Return the keys of the boxes that hold a formula. ``boxes`` maps a key to its first row, last row and columns.

    ``matters`` can reject a formula by its text. All boxes share one pass over the sheet, however many they are. It ends
    as soon as every box is known to hold a formula.
    """
    boxes, found, row, col = dict(boxes), set(), 0, 0
    while boxes:
        areas = [value for first, last, columns in boxes.values() for value in (first, last, min(columns), max(columns))]
        cells = book.db.execute(
            "SELECT row,col,source FROM main.cells c WHERE sheet_id=? AND (row,col)>(?,?) AND row BETWEEN ? AND ? AND "
            + FORMULA.format("c") + " AND (" + " OR ".join(["row BETWEEN ? AND ? AND col BETWEEN ? AND ?"] * len(boxes))
            + ") ORDER BY row,col", (sheet, row, col, min(areas[::4]), max(areas[1::4]), *areas))
        for row, col, text in cells:
            if matters is not None and not matters(text):
                continue
            holding = [key for key, (first, last, columns) in boxes.items() if first <= row <= last and col in columns]
            if holding:  # Continue behind this formula without these boxes.
                found.update(holding)
                boxes = {key: box for key, box in boxes.items() if key not in found}
                break
        else:
            break
    return found


def _with_formulas(book, items, changed):
    """Return the IDs of the sources that contain a formula.

    Only cells that a source did not read before need a scan, so a table that grows by a row stays cheap. A source that
    lost its last formula may still be listed, which costs a recalculation notice, never a wrong total.
    """
    holding, waiting = set(), defaultdict(dict)
    for source in items:
        place = _place(source)
        before = book._source_formulas.get(source["id"])
        old, found, _ = before or (place, False, None)
        if before and old[1] == place[1] and old[2] <= place[2] and (old[0], old[3]) == (place[0], place[3]):
            found = found or any(
                _reads(place, key) and after is not None and after["kind"] in ("auto", "formula") and after["source"].startswith("=")
                for key, after in changed)
            first = old[2] + 1
        else:
            found, first = False, place[1]
        if found:
            holding.add(source["id"])
        elif first <= place[2]:
            waiting[source["sheet_id"]][source["id"]] = first, place[2], place[3]
    for sheet, boxes in waiting.items():
        holding |= _holding(book, sheet, boxes)
    return holding


def _spill_test(db):
    """Return a function that tells from a formula's text whether it could spill, or True after ``MAX_EFFORT``."""
    from .engine import _PLAIN_FORMULA_RE, _source_may_spill, _spill_catalog
    names, has_tables = _spill_catalog(db)
    effort = 0

    def test(text):
        nonlocal effort
        plain = _PLAIN_FORMULA_RE.match(text) is not None
        effort += 1 if plain else 25
        return effort > MAX_EFFORT or not plain and _source_may_spill(text, spill_names=names, has_tables=has_tables)
    return test


def _in_reach(book, items, changed, listed):
    """Return the IDs of the sources that an array could spill into.

    An array spills down and to the right, so only one that starts at or above a source's last row and at or left of its
    last column can reach it. After an edit that does not list what it did, this reads the formulas that start in reach,
    and no others: a workbook can have very many. Otherwise it uses the arrays that the workbook knows. Until calculation
    has found them again, the answer from the edit before is used. A formula that cannot spill may count as an array.
    That costs a recalculation notice, never a wrong total.
    """
    from . import fixed_arrays
    if not items:
        return set()
    found, test, boxes, unseen = set(), _spill_test(book.db), defaultdict(dict), defaultdict(dict)
    for source in items:
        key, sheet, last = source["id"], source["sheet_id"], source["row2"]
        columns = range(1, max(column["col"] for column in included(source)) + 1)
        boxes[sheet][key] = 1, last, columns
        place, _, reached = book._source_formulas.get(key, (None, None, None))
        if listed and book._spill_candidates_loaded:
            reached = any(row <= last and col in columns for row, col in book._spill_candidates.get(sheet, ()))
        elif not listed or reached is None or place != _place(source):
            reached = any(area.sheet == sheet and area.r1 <= last and area.c1 in columns for area in fixed_arrays.catalog(book.db))
            if not reached:
                unseen[sheet][key] = boxes[sheet][key]
        if reached:
            found.add(key)
    for sheet, waiting in unseen.items():
        found |= _holding(book, sheet, waiting, test)
    for (sheet, row, col), after in changed if listed else ():
        if sheet in boxes and after is not None and after["kind"] in ("auto", "formula") and after["source"].startswith("="):
            places = [key for key, (_, last, columns) in boxes[sheet].items() if key not in found and row <= last and col in columns]
            if places and test(after["source"]):
                found.update(places)
    return found


def _exposed(book, items, changed=(), listed=True):
    """Return the IDs of the sources that a formula result or a spilled array can change, as this uncommitted edit leaves
    them, and remember what decided it for the next edit.

    ``listed`` tells that ``changed`` holds every cell the edit changed, and that the edit left names and sheet tables
    alone, which decide what a formula can do.
    """
    holding = _with_formulas(book, items, changed)
    reached = _in_reach(book, [source for source in items if source["id"] not in holding], changed, listed)
    # Replaced, never changed in place: a failed commit puts the earlier value back.
    book._source_formulas = {source["id"]: (_place(source), source["id"] in holding,
                                            None if source["id"] in holding else source["id"] in reached) for source in items}
    return holding | reached


def _reasons(db):
    return dict(db.execute("SELECT source_id,reason FROM main.dh_source_state"))


def _write_reasons(db, wanted):
    current = _reasons(db)
    db.executemany("DELETE FROM main.dh_source_state WHERE source_id=?", [(key,) for key in current if key not in wanted])
    db.executemany("INSERT INTO main.dh_source_state VALUES(?,?) ON CONFLICT(source_id) DO UPDATE SET reason=excluded.reason",
                   [item for item in wanted.items() if item[0] not in current or current[item[0]] != item[1]])


def finalize(book, restored=False):
    """Bring every source and view up to date with this commit, inside its transaction. Return fields for the receipt.

    ``restored`` tells that Undo or Redo put back definitions that belong together. An edit that a view cannot follow
    raises VIEW_REVIEW_REQUIRED.
    """
    from . import saved_views, view_reads
    from .relational import tables
    if book.db.execute("SELECT format_version FROM main.dh_meta").fetchone()[0] < FORMAT_VERSION:
        return {}
    exposed, whole = set(), False
    items, views = sources(book.db), saved_views.views(book.db)
    started = {kind: at_start(book, kind, found) for kind, found in ((KIND, items), (saved_views.KIND, views))}
    if not (items or views or started[KIND] or started[saved_views.KIND]):
        view_reads.mark(book)  # Undo can bring the views back.
        return {}
    from .engine import _NON_CELL_CHANGE_KEYS
    notices, reasons, current, crowded, marks = [], {}, [], [], {}
    before = {item["id"]: item for item in items} if restored else started[KIND]
    changed = [(key, pair[1]) for key, pair in book.changes.items() if key[0] not in _NON_CELL_CHANGE_KEYS]
    for index, item in enumerate(items):
        book.check_operation()
        source, notes, full, marks[item["id"]] = _describe(book, item, start=started[KIND].get(item["id"]))
        notices += notes
        crowded += full
        if source != item:
            store(book, source)
            items[index] = source
        reasons[source["id"]] = source["problem"]
        if source["problem"] is None:
            current.append(source)
    report = {}
    if views or crowded or started[saved_views.KIND]:
        report, views = saved_views.apply_shapes(
            book, saved_views.entries(book.relational_before.values(), before.values()), saved_views.entries(tables(book.db), items, marks),
            {item["id"]: item for item in views}, started[saved_views.KIND], crowded, restored)
    # Fixes that nothing needs any more must not get lost without a word.
    require(not book.view_work.get("asked"), "STALE_REVIEW", "This edit no longer needs that review. Submit it again without view_review", 409)
    put_back = saved_views.sync(book, [*items, *views], [item for found in started.values() for item in found.values()],
                                book.view_work.get("restore", ()))
    notices += [f"Another program had changed the SQLite view of {name}. This edit changed its definition, so DataHorizon "
                "wrote the view again" for name in put_back]
    if items:
        if book.bulk_loaded:  # An import does not list its cells.
            book._source_formulas = {}
        # Whole-sheet edits and imports do not list their cells, and names decide which formulas can spill.
        whole = book._catalog_changed or book.bulk_loaded or book._tx_structural and book.operation_action not in QUIET
        exposed = _exposed(book, current, changed, listed=not whole)
        for source in current:
            if source["id"] in exposed:
                reasons[source["id"]] = f"DataHorizon is recalculating {source['name']}; retry"
    view_reads.mark(book, current, exposed, _reasons(book.db), whole)
    _write_reasons(book.db, reasons)
    return dict(report, source_notices=notices) if notices else report


def _beyond_limit(book):
    """Whether the workbook has more formulas than DataHorizon stores results for."""
    return (book.worker is not None and book.worker.cap_skipped()
            or book.index is not None and len(book.index) >= calculation_index.STORED_FORMULA_LIMIT)


def _too_many(source):
    return EngineError("QUERY_LIMIT", f"{source['name']} needs more formula results than DataHorizon can keep: "
                       f"{calculation_index.STORED_FORMULA_LIMIT:,} in the file and {OVERFLOW_CACHE_LIMIT:,} in memory for "
                       "the whole workbook", 409)


def _state(book, source):
    """Return why outside readers cannot use a source once calculation is idle, or None when they can.

    Nothing more is calculated until the next edit, so every reason given here lasts. Only ``finalize`` says "retry".
    """
    from .formula import address
    names = {column["col"]: column["name"] for column in included(source)}
    runs = list(_runs(source))
    for run in runs:
        filled = book.session.spilled_in(*run)
        if filled:
            (_, _, col), (origin, _) = min(filled.items(), key=lambda entry: entry[0])
            return (f"{source['name']}.{names[col]} includes cells filled by the formula in {address(origin[1], origin[2])}, "
                    "which only DataHorizon can show")
    unstored = next(_unstored(book, runs), None)
    if unstored and book.session.result_with_kind(unstored)[2] not in (None, "overflow"):
        return (f"{source['name']}.{names[unstored[2]]} uses the formula in {address(*unstored[1:])}, whose result is not "
                "stored in the file")
    if unstored is None and book._rects_resolved_locked(runs):
        return None
    if _beyond_limit(book):
        return (f"{source['name']} needs formula results that are not stored in the file. DataHorizon stores the results of "
                f"at most {calculation_index.STORED_FORMULA_LIMIT:,} formulas in a workbook")
    where = f" in {address(*unstored[1:])}" if unstored else " that could fill its cells"
    return f"{source['name']} has a formula{where} that DataHorizon could not calculate"


def settle(book):
    """Record the state of every source after calculation. The caller holds the workbook lock.

    Return False when the state could not be written and the caller must try again.
    """
    if book.readonly or book.store is None or book.distrusted or book.store.schema != "main":
        return True
    items = sources(book.db)
    if not items:
        return True
    wanted = {source["id"]: source["problem"] for source in items}
    current = [source for source in items if source["problem"] is None]
    exposed = _exposed(book, current)
    for source in current:
        if source["id"] in exposed:  # Nothing else can keep a source closed.
            wanted[source["id"]] = _state(book, source)
    if wanted == _reasons(book.db):
        return True
    return bool(book.store_write(lambda: _write_reasons(book.db, wanted)))


# --- Queries inside DataHorizon -----------------------------------------------------------------------------------

def _unnamed(book, source):
    """Return ``{folded header: name in SQL}`` for the columns with the header True or False, which got a number."""
    numbered = [column for column in included(source) if re.fullmatch("(?:true|false)[0-9]+", column["name"], re.IGNORECASE)]
    target = _target(book, source["target"]) if numbered else ""
    if isinstance(target, str):
        return {}
    sheet, row, first, _, last, names = target[:6]
    headers = [(names[column["col"] - first] if names else _header(book, sheet, row, column["col"]), column["name"])
               for column in numbered if first <= column["col"] <= last]
    return {fold(header): name for header, name in reversed(headers) if fold(header) in RESERVED}


def used_sources(book, sql):
    """Prepare to find the sources and saved views that a statement reads. Call this while the workbook is locked.

    Return a function that finds them. It needs no lock and should run without one: SQLite can take very long to compile a
    statement whose CTEs join each other. It takes a function that raises an error when the search should stop.
    """
    from . import saved_views
    from .query_sql import authorize
    from .relational import tables
    from .sql_mutations import _cte_names, _tokens
    items, views = sources(book.db), saved_views.stored_views(book)
    tokens = _tokens(sql) if (items or views) and isinstance(sql, str) else []
    words = {text.lower() for kind, text in tokens if kind in ("word", "identifier", "string")}
    by_id = {item["id"]: item for item in (*items, *views.values())}
    named, waiting = [], [item for item in by_id.values() if item["name"].lower() in words]
    while waiting:
        item = waiting.pop()
        if item not in named:
            named.append(item)
            waiting += [by_id[used["relation"]] for used in item.get("dependencies", ()) if used["relation"] in by_id]
    if not named:
        return lambda check: []
    registered = tables(book.db)
    # The definitions, not the file: another program can have changed the SQLite view of a source, which can read anything.
    schema = [text for (text,) in book.db.execute(
        "SELECT sql FROM main.sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'")] + list(map(saved_views.ddl, named))
    quoted = [match for match in _TOKEN.finditer(sql) if match["quoted"] and fold(match["quoted"][1:-1]) in RESERVED]
    unnamed = {item["id"]: (item["name"], _unnamed(book, item)) for item in items if quoted and item["name"].lower() in words}

    def find(check):
        """Return what the statement reads, refusing a CTE that takes the name of a source beside one that it reads.

        SQLite reports a read inside such a CTE as if the source's view had made it, which would open internal tables. A
        statement that needs no source gets no such rights, so there a CTE may have any name.
        """
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as empty:
            for text in schema:
                empty.execute(text)

            def reads(granted):
                """Return the IDs that the statement reads with rights to these, or None when SQLite refuses it."""
                dependencies, _ = authorize(empty, registered, granted, check)
                try:
                    empty.execute("EXPLAIN " + sql, defaultdict(lambda: None)).close()  # Compiles it and runs nothing.
                    return dependencies
                except (sqlite3.Error, sqlite3.Warning):
                    check()
                    return None
            if reads(()) is not None:
                return []
            require(not _cte_names(tokens) & {item["name"].lower() for item in by_id.values()}, "SQL_DENIED",
                    "A WITH query that reads a source cannot use the name of a source or view", 403)
            used = reads(named)

            def program(place, text):
                try:
                    return [row[:7] for row in empty.execute(f"EXPLAIN {sql[:place.start()]}{text}{sql[place.end():]}", defaultdict(lambda: None))]
                except (sqlite3.Error, sqlite3.Warning):
                    check()
                    return None
            for place in quoted if used else ():
                # A source has no column with this name, so SQLite can read it as a text in every row. It does when the same text in
                # single quotes gives the same program, and another text does not. A table can own the name, or a result named with AS.
                # Where only a name can stand, the parentheses make both of them fail.
                name = place["quoted"][1:-1]
                owner = next((entry for key, entry in unnamed.items() if key in used and fold(name) in entry[1]), None)
                if owner is not None and program(place, place["quoted"]) == program(place, f"('{name}')") != program(place, "('_dh_other')"):
                    raise EngineError("INVALID_SQL", f"{owner[0]} has no column named {name} in SQL, so {place['quoted']} would be the same text in every row. "
                                      f"Write {owner[1][fold(name)]} for the column, or '{name}' for the text", 409, position=place.start())
        # A refused statement fails again when it runs, and that error is the one to show.
        return named if used is None else [item for item in named if item["id"] in used]
    return find


def prepare_query(book, sql, cancel_event, state, deadline, wait=True):
    """Wait until every formula and array behind the sources in ``sql`` is calculated. Return the sources and views it reads.

    Without ``wait`` it only finds them and checks that they can be read.
    """
    from .query_jobs import owned
    from .saved_views import issues
    until = min(deadline, time.monotonic() + CALCULATION_SECONDS)

    def check():
        require(not cancel_event.is_set(), "CANCELLED", "Query cancelled", 409)
        require(time.monotonic() <= until, "TIMEOUT", "Query exceeded its time budget", 409)
    with owned(book, cancel_event, until):
        find, attention = used_sources(book, sql), issues(book)
    found = find(check)
    for item in sorted(found, key=lambda item: "sql" in item):  # A source explains more than the views that read it.
        require(item["id"] not in attention, "VIEW_BROKEN" if "sql" in item else "SOURCE_BROKEN", attention.get(item["id"], ""), 409)
    if wait:
        wait_for_sources(book, found, cancel_event, state, until)
    return found


def _parts(book, items):
    """Split what has to be calculated for these sources into parts, so that an edit never waits for all of them: first the
    formulas on their sheets that could fill other cells, as ``(sheet, cells)``, and then the cells. The caller holds the lock."""
    from .calculation_wait import tile_rects
    runs = [run for source in items if not _plain(book, source) for run in _runs(source)]
    if runs and not book._spill_candidates_loaded:
        book._reload_spill_candidates()
    arrays = ((sheet, list(book._spill_candidates.get(sheet, ()))) for sheet in dict.fromkeys(run[0] for run in runs))
    return [*((sheet, cells[at:at + ARRAYS_PART]) for sheet, cells in arrays for at in range(0, len(cells), ARRAYS_PART)),
            *tile_rects(runs, PART)], runs


def wait_for_sources(book, found, cancel_event, state, until):
    """Wait until every formula and array behind these sources is calculated, or until the time is up."""
    used = [item for item in found if "target" in item]
    if not used or book.worker is None:
        return
    asked, waiting, runs, marks, asking = False, None, None, None, None

    def calculated():
        while (answer := next_part()) is None and time.monotonic() <= until:
            require(not cancel_event.is_set(), "CANCELLED", "Query cancelled", 409)
            time.sleep(.001)  # Whoever waits for the workbook gets it now.
        return bool(answer)

    def next_part():
        """Return whether everything is calculated, or None after a part that is."""
        nonlocal asked, waiting, runs, marks, asking
        # Do not queue for the lock here: whoever holds it may be waiting for this query to stop.
        if not book.lock.acquire(timeout=.05):
            return False
        try:
            book.refresh(deadline=time.monotonic() + 2)
            require(book.state() == state, "STALE_STATE", "Workbook changed while waiting on calculation", 409)
            idle = book.worker.is_idle_for((state, book.version))
            if not idle and not book._spill_candidates_loaded:
                return False  # Calculation first looks for arrays, without the lock. In a large workbook that takes seconds.
            if waiting is None or marks is not book.data_marks:  # A new mark: Recalculate, or an array that fills other cells now.
                (waiting, runs), marks = _parts(book, used), book.data_marks
            # Once every array has its size, a part that was calculated stays so in this state with these marks.
            if book.arrays_calculated():
                if not waiting:
                    return True
                if book._can_resolve_locked() and _calculated(book, waiting[0]):
                    waiting.pop(0)
                    return None
            if asked:
                return idle
            if asking:
                book._prioritize_arrays_locked(*asking.pop(0))
                return None
            if asking is None and idle and _beyond_limit(book):
                # All results that fit in the file are there, and memory holds a fixed number of the others.
                rest = sum(1 for key in _unstored(book, runs) if book.session.result_with_kind(key)[2] in (None, "overflow"))
                if rest > OVERFLOW_CACHE_LIMIT:
                    raise _too_many(used[0])
            if asking is None and not book._many_arrays():  # With very many arrays the answer comes when calculation is idle.
                asking = [part for part in waiting if len(part) == 2]
                return None
            asked = True
            for run in runs:
                book.worker.prioritize_fresh(run)
            return False
        finally:
            book.lock.release()
    book.worker.wait_until(calculated, until, cancel_event=cancel_event)
    require(not cancel_event.is_set(), "CANCELLED", "Query cancelled", 409)


def _calculated(book, part):
    """Whether one of the ``_parts`` is calculated. Results that have to be calculated again count in every part."""
    return book._arrays_resolved_locked(*part) if len(part) == 2 else book._cells_resolved_locked(part, arrays=True)


def overlay(book, used, looking):
    """Collect the results and spilled cells that only this session knows, for the state being copied.

    ``looking`` locks the workbook for each part, in that state and with the marks of the first part.
    """
    results, spilled, sheets, used = [], {}, set(), [item for item in used if "target" in item]

    def complete(done, source):
        if not done and _beyond_limit(book) and book.worker is not None and book.worker.is_idle_for((book.state(), book.version)):
            raise _too_many(source)
        require(done, "CALCULATION_PENDING", f"{source['name']} is still being calculated. Run the query again", 409)
    for source in used:
        with looking():
            parts, runs = _parts(book, [source])
        for part in parts:
            if part[0] in sheets and len(part) == 2:  # Another source is on the same sheet.
                continue
            with looking():
                complete(book._can_resolve_locked(), source)
                if len(part) == 2:
                    complete(_calculated(book, part), source)
                else:
                    complete(not book._unserved_in_locked(part, arrays=True), source)
                    spilled.update((key, value) for key, (_, value) in book.session.spilled_in(*part).items())
                    for key in _unstored(book, [part]):
                        # In the file, only the results of a read-only or distrusted workbook can be missing here.
                        found, value = (False, None) if book.store.schema == "main" else book.store.result(key)
                        if not found:
                            found, value = book.session.result(key)
                        complete(found, source)
                        results.append((key, value))
                        require(len(results) + len(spilled) <= MAX_OVERLAY, "QUERY_LIMIT",
                                f"Sources use more than {MAX_OVERLAY:,} results that are not stored in the file", 409)
            time.sleep(.001)  # Whoever waits for the workbook gets it now.
        sheets.update(run[0] for run in runs)
    return dict(results=results, spilled=spilled, sources=[source["id"] for source in used])


def _input(value):
    """Return the ``(source, kind)`` that stores a calculated value as a literal cell, or None for a blank."""
    from .formula import FormulaError
    from .temporal import Temporal
    if value is None:
        return None
    if isinstance(value, FormulaError):
        return value.code, "error"
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE"), "boolean"
    if isinstance(value, (int, float)):
        return repr(value), "number"
    if isinstance(value, Temporal):
        return str(value), value.kind
    return value, "text"


def complete_snapshot(db, values):
    """Write session-only values into a private copy, so its source views show everything the grid does."""
    from .calculation_store import _encode_result
    numbers = dict(db.execute("SELECT sheet_id,number FROM dh_calc_sheets"))
    for sheet in {key[0] for key, _ in values["results"]} - set(numbers):
        numbers[sheet] = max(numbers.values(), default=0) + 1
        db.execute("INSERT INTO dh_calc_sheets(number,sheet_id) VALUES(?,?)", (numbers[sheet], sheet))
    db.executemany("INSERT OR REPLACE INTO dh_calc_results(sheet,row,col,kind,value,message) VALUES(?,?,?,?,?,?)",
                   ((numbers[key[0]], key[1], key[2], *_encode_result(value)) for key, value in values["results"]))
    db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,?,?,?)"
                   " ON CONFLICT(sheet_id,row,col) DO UPDATE SET source=excluded.source,kind=excluded.kind",
                   ((*key, *_input(value)) for key, value in values["spilled"].items() if value is not None))
    db.executemany("UPDATE dh_source_state SET reason=NULL WHERE source_id=?", [(key,) for key in values["sources"]])
    db.commit()


def error_counts(db, used, dependencies):
    """Count the cells that read as NULL because they hold an error, in the columns a query used."""
    counts = []
    formula = FORMULA.format("c")
    for source in (item for item in used if "target" in item):
        cols = [column["col"] for column in included(source) if column["id"] in dependencies.get(source["id"], ())]
        if not cols:
            continue
        count = db.execute(
            f"SELECT count(*) FROM cells c WHERE sheet_id=? AND row BETWEEN ? AND ? AND col IN ({','.join(map(str, cols))})"
            f" AND CASE WHEN {formula} THEN EXISTS(SELECT 1 FROM dh_calc_results r WHERE r.sheet=(SELECT number FROM dh_calc_sheets"
            f" WHERE sheet_id=c.sheet_id) AND r.row=c.row AND r.col=c.col AND r.kind=8) ELSE {cell_values.error_sql('c')} END",
            (source["sheet_id"], source["row1"], source["row2"])).fetchone()[0]
        counts.append(dict(source=source["id"], name=source["name"], count=count))
    return counts


# --- Operations ---------------------------------------------------------------------------------------------------

def check_name(book, value, *, besides=None):
    """Require a SQL name that no table, index, view or other source uses."""
    from .relational import name, objects
    name(value)
    require(not any(kind in ("table", "index", KIND, "view") and item["id"] != besides and item["name"].lower() == value.lower()
                    for kind, item in objects(book.db)),
            "SOURCE_EXISTS", "A table, index, view or source with that SQL name already exists", 409)


def _new_target(book, request, before):
    """Return the target that a request names, the ID of the defined name it uses for a plain reference, and whether the
    source created that name. A source moves only a name that it created itself."""
    given = [key for key in ("reference", "defined_name", "sheet_table") if key in request]
    require(len(given) == 1, "INVALID_ARGUMENT", "Choose one of reference, defined_name or sheet_table")
    value = request[given[0]]
    if given[0] == "sheet_table":
        from .sheet_tables import tables
        found = next((identity for _, identity, table in tables(book.db)
                      if isinstance(value, str) and (identity == value or table["name"].lower() == value.lower())), None)
        require(found is not None, "TABLE_NOT_FOUND", "Sheet table does not exist", 404)
        return dict(kind="sheet_table", id=found), None, False
    from . import names as names_module
    owned = before["target"]["id"] if before is not None and before["owns_name"] else None
    if given[0] == "defined_name":
        item = names_module.find(book.db, value)
        require(item is not None, "NAME_NOT_FOUND", "Name does not exist", 404)
        return dict(kind="name", id=item["id"]), None, item["id"] == owned
    # Any other range first gets a defined name, so it follows row and column edits like every named range.
    title = request["name"]
    if not names_module.valid_name(title) or names_module.R1C1.match(title):
        title += "_"  # Q1 and TRUE, for example, cannot be defined names.
    items = names_module.names(book.db)
    span = names_module.parse_reference(book, value)
    own = next((item for item in items if item["id"] == owned and item.get("kind", "range") == "range"), None)
    # The name that this source created moves with it, whatever that name and the source are called now.
    item = own or next((item for item in items if item.get("scope_sheet_id") is None and item["name"].lower() == title.lower()), None)
    if item is not None and all(item.get(key) == span[key] for key in span):
        return dict(kind="name", id=item["id"]), item["id"], own is not None
    if own is None and item is not None:
        described = names_module.describe(book.db, item)
        meaning = described["reference"] or described["formula"]
        require(False, "NAME_DUPLICATE", (
            f"The defined name {item['name']} already refers to {meaning}. Choose another SQL name, change or delete that "
            "defined name, or use it with defined_name" if meaning else
            f"The defined name {item['name']} has lost its range. Give it a range, delete it or choose another SQL name"), 409)
    identity = names_module.mutate(book, dict(
        dict(name_id=own["id"]) if own else {}, action="name_save", operation_id=request["operation_id"],
        name=own["name"] if own else title, reference=value))["name_id"]
    book._catalog_changed = True  # Formulas that use the name must be calculated again.
    return dict(kind="name", id=identity), identity, True


def mutate(book, request):
    """Create, change or remove a source inside the caller's transaction."""
    from .relational import structure_hook, tables
    action = request["action"]
    common = {"action", "sheet", "operation_id", "expected_state", "label", "source"}
    allowed = common | ({"name", "reference", "defined_name", "sheet_table", "exclude"} if action == "source_save" else set())
    require(not set(request) - allowed, "INVALID_ARGUMENT", "Unsupported source operation field")
    before = find(book.db, request["source"]) if "source" in request else None
    require(before is not None or action == "source_save", "INVALID_ARGUMENT", "Choose the source to remove")
    catalog = tables(book.db)
    structure_hook(book, request, "before", catalog)
    if action == "source_delete":
        store(book, None, identity=before["id"])
        structure_hook(book, request, "after", catalog)
        return dict(source_id=before["id"])
    title = request.get("name", before["name"] if before else None)
    check_name(book, title, besides=before["id"] if before else None)
    require(before is not None or len(sources(book.db)) < MAX_SOURCES, "SOURCE_LIMIT", f"A workbook holds at most {MAX_SOURCES} sources", 409)
    exclude = request.get("exclude")
    require("exclude" not in request or isinstance(exclude, list) and all(isinstance(name, str) for name in exclude),
            "INVALID_ARGUMENT", "exclude must list column names")
    book.ensure_v18()
    result, was = {}, _target(book, before["target"]) if before else None
    retarget = before is None or any(key in request for key in ("reference", "defined_name", "sheet_table"))
    item = dict(before) if before else dict(id=str(uuid.uuid4()), sheet_id=None, row1=0, row2=0, columns=[], problem=None,
                                             owns_name=False, header_lost=False)
    item["name"] = title
    if retarget:
        item["target"], name_id, item["owns_name"] = _new_target(book, dict(request, name=title), before)
        item["header_lost"] = False
        item["sheet_id"] = None  # Only names tell which column is which now, so a column keeps its identity and stays left out.
        if name_id:
            result["name_id"] = name_id
        if before and item["target"] == before["target"] and _target(book, item["target"]) != was:
            result["source_notices"] = [f"{other['name']} reads the new range too, because it uses the same defined name"
                                        for other in sources(book.db) if other["target"] == item["target"] and other["id"] != item["id"]]
    source, *_ = _describe(book, item, exclude=exclude, strict=True)
    require(source["problem"] is None, "SOURCE_TARGET", source["problem"] or "", 409)
    store(book, source)
    structure_hook(book, request, "after", catalog)
    return dict(result, source_id=source["id"], name=source["name"],
                columns=[dict(id=column["id"], name=column["name"], included=column["included"]) for column in source["columns"]])


def _states(book):
    """Return the sources, why each needs attention, and why other programs cannot read it now."""
    from .saved_views import issues
    items = sources(book.db)
    if not items:
        return items, {}, {}
    attention, reasons = issues(book), _reasons(book.db)
    return items, attention, {source["id"]: attention.get(source["id"]) or reasons.get(source["id"], "It has no state") for source in items}


def overview(book):
    """List sources briefly for the workbook information, which clients read after every edit."""
    items, attention, reasons = _states(book)
    return [dict(id=source["id"], name=source["name"], external_ready=reasons[source["id"]] is None,
                 attention=attention.get(source["id"])) for source in items]


def summaries(book):
    """Describe sources with their columns for the SQL schema tree."""
    items, attention, reasons = _states(book)
    return [dict(id=source["id"], name=source["name"], sheet_id=source["sheet_id"], target=source["target"],
                 columns=[dict(id=column["id"], name=column["name"]) for column in included(source)],
                 excluded=[column["name"] for column in source["columns"] if not column["included"]],
                 external_ready=reasons[source["id"]] is None, external_reason=reasons[source["id"]],
                 attention=attention.get(source["id"]), altered=source["name"] in book.altered_views)
            for source in items]


def store_limit(kind, version):
    """Return the largest stored definition in bytes: sources and views repeat up to 64 KiB of column names."""
    return 1024 * 1024 if kind in (KIND, "view") and version >= FORMAT_VERSION else 256 * 1024
