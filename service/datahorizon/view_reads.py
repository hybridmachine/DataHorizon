# SPDX-License-Identifier: GPL-3.0-only
"""Rows that someone read from a view and keeps on the screen: what they were read from, and whether that changed since.

``read_state`` describes everything a view reads: the definitions, and for each table and source a mark. Every commit
that can have changed the values of a table or source gives it a new mark (``mark``). So an edit that cannot reach a view
leaves its rows current, and ``outdated`` answers without reading any rows. When it is not cheap to know what an edit
changed, the mark is new. A view may be called out of date without need, but never current when it is not.

The marks are in memory. Another program's change, and opening the workbook again, give the workbook another epoch, which
is part of the description.
"""

from . import live_sources, saved_views
from .engine import _NON_CELL_CHANGE_KEYS, EngineError, input_signature, require

FIELDS = {"view", "sort", "job_id", "expected_state"}
MAX_SORT = 8


# --- Marks ----------------------------------------------------------------------------------------------------------

def mark(book, sources=(), exposed=(), reasons=None, whole=False):
    """Give a new mark to every table and source whose values this uncommitted operation can have changed.

    ``exposed`` holds the IDs of the sources that a formula result or an array can change, ``reasons`` why other programs
    could not read each source before the operation. ``whole`` tells that names, sheet tables or whole sheets changed.
    """
    found = {key[1] for key in book.table_record_keys}
    changed = [(key, pair[1]) for key, pair in book.changes.items()
               if key[0] not in _NON_CELL_CHANGE_KEYS and input_signature(pair[0]) != input_signature(pair[1])]
    unlisted = book.bulk_loaded or book.large_edit  # These do not list the cells they change.
    settled = []
    for source in sources:
        place = live_sources._place(source)
        if unlisted or any(live_sources._reads(place, key) for key, _ in changed):
            found.add(source["id"])
        elif source["id"] in exposed:
            if (reasons or {}).get(source["id"], "") is None:
                settled.append(source)
            else:  # Results that are not stored, such as NOW() or an array, can change with every operation.
                found.add(source["id"])
    if settled and (changed or whole or book._hidden_rows_changed or book.table_record_keys):
        found |= _recalculated(book, settled, changed, whole)
    if found:  # Replaced, never changed in place: a failed commit puts the earlier marks back.
        revision = book.db.execute("SELECT revision FROM main.dh_meta").fetchone()[0]
        book.data_marks = {**book.data_marks, **dict.fromkeys(found, revision)}


def _recalculated(book, sources, changed, whole):
    """Return the IDs of the sources in which a stored formula result can change. All their results were stored before."""
    roots = book.commit_roots
    if whole or book._hidden_rows_changed or book.table_record_keys or roots is None or book.index is None or not book._spill_candidates_loaded:
        return {source["id"] for source in sources}
    found = live_sources._in_reach(book, sources, changed, True)
    # Calculation uses the same index to find the results that it has to calculate again.
    cells = book.index.affected(roots) if len(found) < len(sources) else ()
    for source in sources:
        if source["id"] not in found:
            place = live_sources._place(source)
            if any(live_sources._reads(place, key) for key in cells):
                found.add(source["id"])
    return found


def recalculated(book):
    """Give a new mark to the sources with results such as NOW(), which a recalculation without an edit changes."""
    reasons = live_sources._reasons(book.db) if live_sources.sources(book.db) else {}
    book.data_marks = {**book.data_marks, **{key: object() for key, reason in reasons.items() if reason is not None}}


# --- What a view was read from --------------------------------------------------------------------------------------

def read_state(book, view):
    """Describe what a view reads now, at every level. The caller holds the workbook lock."""
    known = {item["id"]: item for item in (*live_sources.sources(book.db), *saved_views._tables(book))}
    saved = saved_views.stored_views(book)
    parts, waiting = {}, [view]
    while waiting:
        key = waiting.pop(0)
        if key in parts:
            continue
        if key in saved:
            item = saved[key]
            definition = [item[field] for field in ("columns", "sql", "problem")]
            waiting += [used["relation"] for used in item["dependencies"]]
        else:
            item = known.get(key)
            definition = None if item is None else [item["columns"]] if "target" not in item else [
                item["sheet_id"], item["row1"], item["row2"], live_sources.included(item), item["problem"]]
        parts[key] = (item["name"] if item is not None else None, definition, book.data_marks.get(key))
    return dict(view=view, epoch=book.epoch, parts=parts)


def outdated(book, reads):
    """Say why rows that were read at ``reads`` may not be what the view returns now, or return None."""
    if reads["epoch"] != book.epoch:
        return "Another program changed the workbook"
    now = read_state(book, reads["view"])["parts"]
    view = reads["view"]
    if now[view][1] is None:
        return "The view was deleted"
    changed = [name for key, (name, *before) in reads["parts"].items() if key != view and (key not in now or list(now[key][1:]) != before)]
    if changed:
        return saved_views._listed(changed) + " changed"
    return "The view was changed" if now[view][1] != reads["parts"][view][1] else None


# --- Reading --------------------------------------------------------------------------------------------------------

def prepare(book, request):
    """Return the request to read a view with its SQL, and the description of what it reads. The caller holds the lock."""
    unknown = sorted(set(request) - FIELDS)
    require(not unknown, "INVALID_ARGUMENT", f"Reading a view takes view and sort, not {', '.join(unknown)}")
    view = saved_views.find(book.db, request["view"])
    problem = saved_views.inherited(saved_views.stored_views(book), saved_views.issues(book)).get(view["id"])
    if problem is not None:
        raise EngineError("VIEW_BROKEN", problem, 409)
    sort = request.get("sort", [])
    require(isinstance(sort, list) and len(sort) <= MAX_SORT and all(
        isinstance(entry, dict) and set(entry) == {"column", "direction"} and isinstance(entry["column"], str)
        and entry["direction"] in ("asc", "desc") for entry in sort), "INVALID_ARGUMENT",
            f"sort lists at most {MAX_SORT} entries with column and direction asc or desc")
    places = {column["name"].lower(): number for number, column in enumerate(view["columns"], 1)}
    order = []
    for entry in sort:
        place = places.pop(entry["column"].lower(), None)
        require(place is not None, "COLUMN_NOT_FOUND", f"View {view['name']} has no column {entry['column']}, or sort names it twice", 409)
        order.append(f"{place} {entry['direction']}")
    sql = f"SELECT * FROM {saved_views._quote(view['name'])}" + (f" ORDER BY {', '.join(order)}" if order else "")
    return dict(request, sql=sql), dict(read_state(book, view["id"]), name=view["name"], sort=sort)
