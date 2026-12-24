# SPDX-License-Identifier: GPL-3.0-only
"""Sheet ranges that SQL can read through generated SQLite views (native format 18).

A source points at a defined name or an Excel-style sheet table. Its definition is stored in ``dh_relational`` with the
kind ``source``. Each source has one SQLite view of the same name that turns cells into rows and columns.

``finalize`` runs at the end of every managed commit. It follows the target's current rectangle and header row, rebuilds
a view whose definition changed, and marks sources not ready when the edit could have changed a formula result or a
spilled array they show. ``settle`` runs when background calculation is idle and marks them ready again. A view reads
that state before any cell and fails while the source is not ready, so an outside reader never gets a partial total.
"""

import time
import uuid

from . import cell_values
from .engine import EngineError, require, valid_uuid

FORMAT_VERSION = 18
ACTIONS = ("source_save", "source_delete")
KIND = "source"
MAX_SOURCES = 64
# With _row and _errors a full source has the 256 columns and 64 KiB of labels that a managed query result allows.
MAX_COLUMNS = 254
MAX_LABEL_BYTES = 65536
MAX_COLUMN_CHARS = 255
ROW, ERRORS = "_row", "_errors"
FIELDS = {"id", "name", "target", "sheet_id", "row1", "row2", "columns", "problem"}
COLUMN_FIELDS = {"id", "name", "col", "included"}
INTERNAL = frozenset({"cells", "dh_calc_results", "dh_calc_sheets", "dh_source_state"})
CALCULATION_SECONDS = 30
MAX_OVERLAY = 200_000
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
                 and 1 <= len(included(item)) <= MAX_COLUMNS
                 and type(item["row1"]) is int and type(item["row2"]) is int and valid_uuid(item["sheet_id"])
                 and (item["problem"] is None or isinstance(item["problem"], str)))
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
    raw = book.raw(sheet, row, col)
    text = raw["source"].strip() if raw is not None else ""
    text = text[1:].strip() if text.startswith("'") else text
    return text if len(text) <= MAX_COLUMN_CHARS and not any(ord(char) < 32 or ord(char) == 127 for char in text) else ""


def _describe(book, source, *, exclude=(), strict=False):
    """Return the source with its current rectangle and columns, and notices about columns left out.

    ``source["columns"]`` holds the columns known so far, at their current sheet positions. They keep their identity and
    whether they are included. ``strict`` refuses a source over a limit instead of leaving columns out.
    """
    found = _target(book, source["target"])
    if isinstance(found, str):
        return dict(source, problem=f"Source {source['name']} needs attention: {found}"), []
    sheet, r1, c1, r2, c2, names, first, last = found
    known = {column["col"]: column for column in source["columns"]} if source["sheet_id"] in (None, sheet) else {}
    wanted = {name.lower() for name in exclude}
    used, columns, notices, labels = {ROW, ERRORS}, [], [], _label_bytes(())
    for offset, col in enumerate(range(c1, c2 + 1)):
        label = (names[offset] if names else _header(book, sheet, r1, col)) or f"Column{offset + 1}"
        base, suffix = label, 2
        while label.lower() in used:
            label, suffix = f"{base}{suffix}", suffix + 1
        used.add(label.lower())
        before = known.get(col)
        keep = before["included"] if before else label.lower() not in wanted
        wanted.discard(label.lower())
        size = len(label.encode())
        if keep and (sum(column["included"] for column in columns) >= MAX_COLUMNS or labels + size > MAX_LABEL_BYTES):
            require(not strict, "SOURCE_LIMIT",
                    f"A source holds at most {MAX_COLUMNS} columns and {MAX_LABEL_BYTES:,} bytes of column names; "
                    "leave columns out or shorten names")
            keep = False
            notices.append(f"{source['name']}: column {label} was left out because the source is full")
        labels += size if keep else 0
        columns.append(dict(id=before["id"] if before else str(uuid.uuid4()), name=label, col=col, included=keep))
    require(not strict or not wanted, "INVALID_ARGUMENT", "A column to leave out does not exist: " + ", ".join(sorted(wanted)))
    require(any(column["included"] for column in columns), "SOURCE_LIMIT", "A source needs at least one column")
    return dict(source, sheet_id=sheet, row1=first, row2=last, columns=columns, problem=None), notices


# --- Edits that move a source's columns ---------------------------------------------------------------------------

def _store(book, item):
    from .relational import store
    store(book, KIND, item)


def adjust_structure(book, sheet_id, axis, start, count, delete):
    """Keep column identities at their new positions after whole columns are inserted or deleted."""
    if axis == "row":
        return
    end = start + count - 1
    for source in sources(book.db):
        if source["sheet_id"] != sheet_id:
            continue
        columns = []
        for column in source["columns"]:
            col = column["col"]
            if delete and start <= col <= end:
                continue
            columns.append(dict(column, col=col - count if delete and col > end else col + count if not delete and col >= start else col))
        _store(book, dict(source, columns=columns))


def adjust_move(book, sheet_id, rectangle, dr, dc):
    """Keep column identities when a cut moves a source's whole range sideways."""
    r1, c1, r2, c2 = rectangle
    for source in sources(book.db):
        cols = [column["col"] for column in source["columns"]]
        if (source["sheet_id"] == sheet_id and dc and r1 < source["row1"] and source["row2"] <= r2
                and c1 <= min(cols) and max(cols) <= c2):
            _store(book, dict(source, columns=[dict(column, col=column["col"] + dc) for column in source["columns"]]))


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


def _first_formula(book, source, *, unstored=False):
    """Return ``(row, col)`` of a formula in the source, optionally only one whose result is not stored in the file."""
    missing = (" AND NOT EXISTS (SELECT 1 FROM main.dh_calc_results r WHERE r.sheet=(SELECT number FROM main.dh_calc_sheets"
               " WHERE sheet_id=c.sheet_id) AND r.row=c.row AND r.col=c.col)") if unstored else ""
    for run in _runs(source):
        found = book.db.execute(
            "SELECT row,col FROM main.cells c WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? AND "
            + FORMULA.format("c") + missing + " LIMIT 1", (run[0], run[1], run[3], run[2], run[4])).fetchone()
        if found:
            return found
    return None


def _arrays(book, changed, whole):
    """Return ``{sheet_id: {(row, col)}}`` for formulas that may spill, as this uncommitted edit leaves them.

    A formula the edit removed may still be listed. That costs one recalculation notice, never a wrong total.
    """
    from .engine import _is_spill_candidate_item, _spill_catalog, scan_spill_candidates
    if whole:
        return {sheet: set(found) for sheet, found in scan_spill_candidates(book.db).items()}
    if not book._spill_candidates_loaded:
        book._reload_spill_candidates()
    arrays = {sheet: set(found) for sheet, found in book._spill_candidates.items()}
    names, has_tables = _spill_catalog(book.db)
    for (sheet, row, col), after in changed.items():
        if _is_spill_candidate_item(after, spill_names=names, has_tables=has_tables):
            arrays.setdefault(sheet, set()).add((row, col))
    return arrays


def _reachable(source, arrays):
    """Whether an array formula on the sheet starts where it could spill into the source."""
    last = max(column["col"] for column in included(source))
    return any(row <= source["row2"] and col <= last for row, col in arrays.get(source["sheet_id"], ()))


def _reasons(db):
    return dict(db.execute("SELECT source_id,reason FROM main.dh_source_state"))


def _write_reasons(db, wanted):
    current = _reasons(db)
    db.executemany("DELETE FROM main.dh_source_state WHERE source_id=?", [(key,) for key in current if key not in wanted])
    db.executemany("INSERT INTO main.dh_source_state VALUES(?,?) ON CONFLICT(source_id) DO UPDATE SET reason=excluded.reason",
                   [item for item in wanted.items() if item[0] not in current or current[item[0]] != item[1]])


def finalize(book):
    """Bring every source up to date with this commit, inside its transaction. Return notices for the receipt."""
    items = sources(book.db)
    if not items:
        return []
    from .engine import _NON_CELL_CHANGE_KEYS
    notices, reasons = [], {}
    views = dict(book.db.execute("SELECT name,sql FROM main.sqlite_schema WHERE type='view'"))
    changed = {key: pair[1] for key, pair in book.changes.items() if key[0] not in _NON_CELL_CHANGE_KEYS}
    # Whole-sheet edits and imports do not list their cells, and names decide which formulas can spill.
    whole = book._tx_structural or book._catalog_changed or book.bulk_loaded
    if whole:
        book._source_formulas.clear()
    arrays = _arrays(book, changed, whole)
    for before in items:
        book.check_operation()
        source, notes = _describe(book, before)
        notices += notes
        if source != before:
            _store(book, source)
        sql = view_sql(source)
        if views.get(source["name"]) != sql:
            if source["name"] in views:
                book.db.execute(f"DROP VIEW {_identifier(source['name'])}")
            book.db.execute(sql)
        if source["problem"] is not None:
            reasons[source["id"]] = source["problem"]
            continue
        cols = {column["col"] for column in included(source)}
        if source != before or source["id"] not in book._source_formulas:
            book._source_formulas[source["id"]] = _first_formula(book, source) is not None
        elif any(key[0] == source["sheet_id"] and source["row1"] <= key[1] <= source["row2"] and key[2] in cols
                 and after is not None and after["kind"] in ("auto", "formula") and after["source"].startswith("=")
                 for key, after in changed.items()):
            book._source_formulas[source["id"]] = True
        waiting = book._source_formulas[source["id"]] or _reachable(source, arrays)
        reasons[source["id"]] = f"DataHorizon is recalculating {source['name']}; retry" if waiting else None
    _write_reasons(book.db, reasons)
    return notices


def _state(book, source):
    """Return why outside readers cannot use a source once calculation is idle, or None when they can."""
    from .formula import address
    if source["problem"] is not None:
        return source["problem"]
    names = {column["col"]: column["name"] for column in included(source)}
    runs = list(_runs(source))
    for run in runs:
        filled = book.session.spilled_in(*run)
        if filled:
            (_, _, col), (origin, _) = min(filled.items(), key=lambda entry: entry[0])
            return (f"{source['name']}.{names[col]} includes cells filled by the formula in {address(origin[1], origin[2])}, "
                    "which only DataHorizon can show")
    if not book._rects_resolved_locked(runs):
        return f"DataHorizon is recalculating {source['name']}; retry"
    unstored = _first_formula(book, source, unstored=True)
    if unstored:
        return (f"{source['name']}.{names[unstored[1]]} uses the formula in {address(*unstored)}, whose result is not "
                "stored in the file")
    return None


def settle(book):
    """Record the state of every source after calculation. The caller holds the workbook lock.

    Return False when the state could not be written and the caller must try again.
    """
    if book.readonly or book.store is None or book.distrusted or book.store.schema != "main":
        return True
    items = sources(book.db)
    if not items:
        return True
    wanted = {source["id"]: _state(book, source) for source in items}
    if wanted == _reasons(book.db):
        return True
    return bool(book.store_write(lambda: _write_reasons(book.db, wanted)))


# --- Queries inside DataHorizon -----------------------------------------------------------------------------------

def mentioned(db, sql):
    """Return the sources that a statement names, refusing a CTE that takes a source's name.

    SQLite reports a read inside such a CTE as if the source's view had made it, which would open internal tables.
    """
    items = sources(db)
    if not items or not isinstance(sql, str):
        return []
    from .sql_mutations import _cte_names, _tokens
    tokens = _tokens(sql)
    words = {text.lower() for kind, text in tokens if kind in ("word", "identifier", "string")}
    used = [source for source in items if source["name"].lower() in words]
    taken = _cte_names(tokens) & {source["name"].lower() for source in items}
    require(not taken, "SQL_DENIED", "A WITH query cannot use the name of a source", 403)
    return used


def prepare_query(book, sql, cancel_event, state, deadline):
    """Wait until every formula and array behind the sources in ``sql`` is calculated. Return those sources."""
    from .query_jobs import owned
    until = min(deadline, time.monotonic() + CALCULATION_SECONDS)
    with owned(book, cancel_event, until):
        used = mentioned(book.db, sql)
        for source in used:
            require(source["problem"] is None, "SOURCE_BROKEN", source["problem"] or "", 409)
        if not used:
            return used
        runs = [run for source in used for run in _runs(source)]
        if book.worker is not None and book.state() == state and not book._rects_resolved_locked(runs):
            book._prioritize_target_rects_locked(runs)

    def calculated():
        # Do not queue for the lock here: whoever holds it may be waiting for this query to stop.
        if not book.lock.acquire(timeout=.05):
            return False
        try:
            book.refresh(deadline=time.monotonic() + 2)
            require(book.state() == state, "STALE_STATE", "Workbook changed while waiting on calculation", 409)
            return book._rects_resolved_locked(runs) or book.worker.is_idle_for((state, book.version))
        finally:
            book.lock.release()
    if book.worker is not None:
        book.worker.wait_until(calculated, until, cancel_event=cancel_event)
    require(not cancel_event.is_set(), "CANCELLED", "Query cancelled", 409)
    return used


def overlay(book, used):
    """Collect the results and spilled cells that only this session knows, for the state being copied."""
    results, spilled = [], {}
    # A read-only or distrusted workbook keeps its verified results in a temporary store, and the file's may be stale.
    unstored = (" AND NOT EXISTS (SELECT 1 FROM main.dh_calc_results r WHERE r.sheet=(SELECT number FROM main.dh_calc_sheets"
                " WHERE sheet_id=c.sheet_id) AND r.row=c.row AND r.col=c.col)") if book.store.schema == "main" else ""
    for source in used:
        runs = list(_runs(source))
        require(book._rects_resolved_locked(runs), "CALCULATION_PENDING",
                f"{source['name']} is still being calculated. Run the query again", 409)
        for run in runs:
            spilled.update((key, value) for key, (_, value) in book.session.spilled_in(*run).items())
            for row, col in book.db.execute(
                    "SELECT row,col FROM main.cells c WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? AND "
                    + FORMULA.format("c") + unstored, (run[0], run[1], run[3], run[2], run[4])):
                key = (run[0], row, col)
                found, value = book.store.result(key)
                if not found:
                    found, value = book.session.result(key)
                require(found, "CALCULATION_PENDING", f"{source['name']} is still being calculated. Run the query again", 409)
                results.append((key, value))
                require(len(results) + len(spilled) <= MAX_OVERLAY, "QUERY_LIMIT",
                        f"Sources use more than {MAX_OVERLAY:,} results that are not stored in the file", 409)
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
    for source in used:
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
    """Require a SQL name that no table, index or other source uses."""
    from .relational import name, objects
    name(value)
    require(not any(kind in ("table", "index", KIND) and item["id"] != besides and item["name"].lower() == value.lower()
                    for kind, item in objects(book.db)),
            "SOURCE_EXISTS", "A table, index or source with that SQL name already exists", 409)


def _new_target(book, request):
    given = [key for key in ("reference", "defined_name", "sheet_table") if key in request]
    require(len(given) == 1, "INVALID_ARGUMENT", "Choose one of reference, defined_name or sheet_table")
    value = request[given[0]]
    if given[0] == "sheet_table":
        from .sheet_tables import tables
        found = next((identity for _, identity, table in tables(book.db)
                      if isinstance(value, str) and (identity == value or table["name"].lower() == value.lower())), None)
        require(found is not None, "TABLE_NOT_FOUND", "Sheet table does not exist", 404)
        return dict(kind="sheet_table", id=found), None
    from . import names as names_module
    if given[0] == "defined_name":
        item = names_module.find(book.db, value)
        require(item is not None, "NAME_NOT_FOUND", "Name does not exist", 404)
        return dict(kind="name", id=item["id"]), None
    # Any other range first gets a defined name, so it follows row and column edits like every named range.
    created = names_module.mutate(book, dict(action="name_save", operation_id=request["operation_id"],
                                             name=request["name"], reference=value))
    book._catalog_changed = True  # Formulas that already use the new name must be calculated again.
    return dict(kind="name", id=created["name_id"]), created["name_id"]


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
        book.db.execute(f"DROP VIEW IF EXISTS main.{_identifier(before['name'])}")
        book.db.execute("DELETE FROM main.dh_relational WHERE kind=? AND id=?", (KIND, before["id"]))
        book.db.execute("DELETE FROM main.dh_source_state WHERE source_id=?", (before["id"],))
        book._source_formulas.pop(before["id"], None)
        structure_hook(book, request, "after", catalog)
        return dict(source_id=before["id"])
    title = request.get("name", before["name"] if before else None)
    check_name(book, title, besides=before["id"] if before else None)
    require(before is not None or len(sources(book.db)) < MAX_SOURCES, "SOURCE_LIMIT", f"A workbook holds at most {MAX_SOURCES} sources", 409)
    exclude = request.get("exclude", [])
    require(isinstance(exclude, list) and all(isinstance(name, str) for name in exclude), "INVALID_ARGUMENT",
            "exclude must list column names")
    book.ensure_v18()
    result = {}
    retarget = before is None or any(key in request for key in ("reference", "defined_name", "sheet_table"))
    if retarget:
        target, created = _new_target(book, dict(request, name=title))
        if created:
            result["name_id"] = created
    else:
        target = before["target"]
    item = dict(id=before["id"] if before else str(uuid.uuid4()), name=title, target=target, sheet_id=None, row1=0, row2=0,
                columns=[], problem=None)
    if before and not retarget:
        item.update(sheet_id=before["sheet_id"], columns=[
            dict(column, included=column["name"].lower() not in {name.lower() for name in exclude}) if "exclude" in request
            else column for column in before["columns"]])
    source, _ = _describe(book, item, exclude=exclude, strict=True)
    require(source["problem"] is None, "SOURCE_TARGET", source["problem"] or "", 409)
    if before:
        book.db.execute(f"DROP VIEW IF EXISTS main.{_identifier(before['name'])}")
    _store(book, source)
    book._source_formulas.pop(source["id"], None)
    structure_hook(book, request, "after", catalog)
    return dict(result, source_id=source["id"], name=source["name"],
                columns=[dict(id=column["id"], name=column["name"], included=column["included"]) for column in source["columns"]])


def overview(db):
    """List sources briefly for the workbook information, which clients read after every edit."""
    items = sources(db)
    reasons = _reasons(db) if items else {}
    return [dict(id=source["id"], name=source["name"], external_ready=reasons.get(source["id"], "") is None) for source in items]


def summaries(db):
    """Describe sources with their columns for the SQL schema tree."""
    items = sources(db)
    reasons = _reasons(db) if items else {}
    return [dict(id=source["id"], name=source["name"], sheet_id=source["sheet_id"], target=source["target"],
                 columns=[dict(id=column["id"], name=column["name"]) for column in included(source)],
                 excluded=[column["name"] for column in source["columns"] if not column["included"]],
                 external_ready=reasons.get(source["id"], "") is None, external_reason=reasons.get(source["id"]))
            for source in items]


def store_limit(kind, version):
    """Return the largest stored definition in bytes: sources repeat up to 64 KiB of column names."""
    return 1024 * 1024 if kind == KIND and version >= FORMAT_VERSION else 256 * 1024
