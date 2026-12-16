# SPDX-License-Identifier: GPL-3.0-only
"""Fixed (Ctrl+Shift+Enter) array reservations stored alongside sheet geometry."""
import json
import time

from . import geometry
from .engine import EngineError, edited, encoded, input_signature, integer, rectangle, require, sql_deadline
from .formulas.arrays import MAX_SPILL_CELLS
from .formulas.errors import FormulaError
from .formulas.parser import Parser
from .formulas.refs import MAX_COLS, MAX_ROWS
from .formulas.spill import ArrayBounds

FORMAT_VERSION = 17
NAMESPACE = "fixed_arrays"
ID = "ranges"
MAX_ARRAYS = 256
MAX_RESERVED_CELLS = 262_144
MAX_BYTES = 16 * 1024
ACTIONS = ("fixed_array_set", "fixed_array_delete")


def _valid(condition, message):
    require(condition, "INVALID_FORMAT", message, 409)


def _unique_fields(pairs):
    result = dict(pairs)
    _valid(len(result) == len(pairs), "Duplicate fixed array metadata field")
    return result


def decode(sheet, identifier, payload):
    """Decode a nonempty, sorted, disjoint sheet catalog. Empty catalogs are absent."""
    _valid(identifier == ID and isinstance(payload, str), "Invalid fixed array metadata")
    require(len(payload.encode()) <= MAX_BYTES, "LIMIT", "Fixed array metadata exceeds 16 KiB")
    try:
        obj = json.loads(payload, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as error:
        raise EngineError("INVALID_FORMAT", "Invalid fixed array JSON", 409) from error
    _valid(isinstance(obj, dict) and set(obj) == {ID}, "Expected a fixed array ranges object")
    ranges = obj[ID]
    _valid(isinstance(ranges, list) and ranges, "Expected a nonempty list of fixed arrays")
    require(len(ranges) <= MAX_ARRAYS, "LIMIT", f"Workbook exceeds {MAX_ARRAYS} fixed arrays")
    result = []
    previous = None
    for coords in ranges:
        _valid(isinstance(coords, list) and len(coords) == 4 and all(type(v) is int for v in coords),
               "Each fixed array needs four integer coordinates")
        r1, c1, r2, c2 = coords
        _valid(1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS, "Fixed array outside grid")
        _valid(previous is None or previous < coords, "Fixed arrays must be strictly sorted")
        previous = coords
        require((r2 - r1 + 1) * (c2 - c1 + 1) <= MAX_SPILL_CELLS, "LIMIT",
                f"Fixed array exceeds {MAX_SPILL_CELLS:,} cells")
        result.append(ArrayBounds(sheet, *coords))
    _valid(geometry.ranges_disjoint(ranges), "Fixed arrays overlap")
    return result


def catalog(db):
    """Read bounds from the caller's SQLite snapshot without loading any cells."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return ()
    result = []
    cells = 0
    for sheet, identifier, payload in db.execute(
        "SELECT sheet_id,id,payload FROM dh_objects WHERE namespace=? ORDER BY sheet_id,id", (NAMESPACE,)
    ):
        for area in decode(sheet, identifier, payload):
            result.append(area)
            require(len(result) <= MAX_ARRAYS, "LIMIT", f"Workbook exceeds {MAX_ARRAYS} fixed arrays")
            height, width = area.shape
            cells += height * width
            require(cells <= MAX_RESERVED_CELLS, "LIMIT",
                    f"Workbook exceeds {MAX_RESERVED_CELLS:,} fixed array cells")
    return tuple(result)


def import_bounds(ranges, merges):
    """Apply the native catalog rules to a reviewed sheet before installing it."""
    try:
        decode("", ID, encoded({ID: ranges}))
    except EngineError as error:
        if error.body["code"] == "INVALID_FORMAT":
            raise EngineError("INVALID_ARGUMENT", error.body["message"]) from error
        raise
    require(not merges or geometry.ranges_disjoint(sorted(merges + ranges)),
            "INVALID_ARGUMENT", "Fixed array intersects a merge")
    return ranges


def check_import(geometries, *, sheets=None, stage=None, existing=(), check=None):
    """Check ownership before structure events. Staged reads use the pinned review snapshot."""
    count = len(existing)
    total = sum(area.shape[0] * area.shape[1] for area in existing)
    for pos, geom in enumerate(geometries):
        ranges = geom.get("fixed_arrays")
        if not ranges:
            continue
        count += len(ranges)
        total += sum((b-a+1) * (d-c+1) for a, c, b, d in ranges)
        require(count <= MAX_ARRAYS and total <= MAX_RESERVED_CELLS, "LIMIT",
                "Import exceeds the workbook fixed array limit")
        if stage is None:
            # Bounded imports use the same ordered edit semantics as apply_edit.
            inputs = {}
            for cell in sheets[pos]["cells"]:
                require(isinstance(cell, dict), "INVALID_ARGUMENT", "Each cell edit must be an object")
                key = (integer(cell.get("row"), 1, MAX_ROWS, "row"), integer(cell.get("col"), 1, MAX_COLS, "col"))
                inputs[key] = edited(inputs.get(key), cell)
        for box in ranges:
            if check:
                check()
            area = ArrayBounds(pos, *box)
            if stage is None:
                anchor = inputs.get((area.r1, area.c1))
                row = (anchor["source"], anchor["kind"]) if anchor else None
                conflict = any((r, c) != (area.r1, area.c1) and area.contains(pos, r, c)
                               and input_signature(item) is not None for (r, c), item in inputs.items())
            else:
                row = stage.db.execute("SELECT source,kind FROM cells WHERE sheet=? AND row=? AND col=?",
                                       area.anchor).fetchone()
                conflict = _has_child_input(stage.db, area, staged=True)
            _validate_anchor(row, "INVALID_ARGUMENT", 400)
            require(not conflict, "INVALID_ARGUMENT", "Fixed array child has a stored input")


def _validate_anchor(row, code, status):
    require(row and row[1] in ("formula", "auto") and isinstance(row[0], str)
            and row[0].startswith("=") and len(row[0].encode()) <= 65536,
            code, "Fixed array requires a formula at its top left", status)
    try:
        Parser(row[0][1:]).parse()
    except (FormulaError, RecursionError) as error:
        raise EngineError(code, "Invalid fixed array formula", status) from error


def validate_workbook(db, deadline):
    """Validate inside the caller's deadline and transaction. Never evaluate a formula."""
    arrays = catalog(db)
    by_sheet = {}
    for area in arrays:
        by_sheet.setdefault(area.sheet, []).append(list(area.as_tuple()[1:]))
    for sheet, ranges in by_sheet.items():
        merges = geometry.sheet_merges(db, sheet)
        if merges:
            _valid(geometry.ranges_disjoint(sorted(merges + ranges)), "Fixed array intersects a merge")
    for area in arrays:
        require(time.monotonic() <= deadline, "TIMEOUT", "Fixed array validation exceeded its time budget")
        row = db.execute(
            "SELECT source,kind FROM cells WHERE sheet_id=? AND row=? AND col=? "
            "AND typeof(source)='text' AND length(CAST(source AS BLOB))<=65536", area.anchor
        ).fetchone()
        _validate_anchor(row, "INVALID_FORMAT", 409)
        _valid(not _has_child_input(db, area), "Fixed array child has a stored input")
    return arrays


def _has_child_input(db, area, *, staged=False):
    if area.shape == (1, 1):
        return False
    # Style-only cells use the empty auto input. Explicit nulls and empty
    # text are stored inputs, so never silently hide them under a result.
    sheet_column = "sheet" if staged else "sheet_id"
    return db.execute(
        f"SELECT 1 FROM cells WHERE {sheet_column}=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
        "AND (row,col)<>(?,?) AND (kind<>'auto' OR source<>'') LIMIT 1",
        (area.sheet, area.r1, area.r2, area.c1, area.c2, area.r1, area.c1),
    ).fetchone() is not None


def store(book, sheet, ranges):
    """Write the reservation in the operation that writes its anchor. Caller validates final state."""
    require(book.db.in_transaction, "INVALID_STATE", "Fixed arrays require a transaction", 409)
    if ranges:
        book.ensure_v17()
    changed = geometry.store_object(book, NAMESPACE, sheet, ID, {ID: ranges} if ranges else None, require_v10=False)
    if changed and book._in_mutation:
        book._catalog_changed = True
        book._tx_fixed_arrays = catalog(book.db)


def _conflict(area, message):
    raise EngineError("FIXED_ARRAY_CONFLICT", message, 409, sheet_id=area.sheet,
                      array_range=list(area.as_tuple()[1:]))


def check_target(arrays, sheet, r1, c1, r2, c2):
    for area in arrays:
        if area.intersects(sheet, r1, c1, r2, c2):
            _conflict(area, "Change the complete fixed array with a whole-array operation")


def ranges_on(book, sheet):
    return [list(area.as_tuple()[1:]) for area in book.fixed_arrays if area.sheet == sheet]


def describe(book, response, rows, *, clipboard=False):
    """Expose ownership even for pending reads and mark stored members in clipboard reads."""
    if not book.fixed_arrays:
        return ()
    ranges = [list(area.as_tuple()[1:]) for area in book.fixed_arrays
              if area.intersects(response["sheet"], *response["range"])
              and (isinstance(rows, range) or any(area.r1 <= r <= area.r2 for r in rows))]
    if ranges:
        response["fixed_arrays"] = ranges
    if not clipboard:
        return ()
    # Include origins outside a partial selection for computed spill children.
    members = {(box[0], box[1]) for box in ranges}
    top, left, bottom, right = response["range"]
    for r1, c1, r2, c2 in ranges:
        members.update((r, c) for r in range(max(top, r1), min(bottom, r2) + 1)
                       for c in range(max(left, c1), min(right, c2) + 1))
    return members


def export_ranges(ranges, bounds=None):
    """Only a complete reservation can keep its formula in a rectangular export."""
    if bounds is not None:
        for r, c, bottom, right in ranges:
            require(bounds[0] <= r <= bottom <= bounds[2] and bounds[1] <= c <= right <= bounds[3],
                    "FIXED_ARRAY_EXPORT", "Select the complete fixed array or export values", 409)
    return ranges


def stream_ranges(sheets):
    """Resolve reservations by sheet name before the snapshot becomes a sequence of cell streams."""
    by_sheet = {}
    for area in getattr(sheets, "fixed_arrays", ()):
        by_sheet.setdefault(area.sheet, []).append(area.as_tuple()[1:])
    return {name: by_sheet[sid] for sid, name in getattr(sheets, "catalog", ()) if sid in by_sheet}


def mutate(book, request):
    """Set or remove one exact rectangle without discarding unrelated stored inputs."""
    delete = request["action"] == "fixed_array_delete"
    coords = {"r1", "c1", "r2", "c2"}
    allowed = coords | {"action", "sheet", "operation_id", "expected_state", "label"}
    if not delete:
        allowed.add("formula")
    require(coords <= request.keys() <= allowed, "INVALID_ARGUMENT",
            "Specify the complete fixed array rectangle and only supported fields")
    sheet = book.sheet(request.get("sheet", "Sheet1"))
    box = list(rectangle(request, MAX_SPILL_CELLS))
    area = ArrayBounds(sheet, *box)
    ranges = ranges_on(book, sheet)
    existing = box in ranges
    if not existing:
        check_target(book.fixed_arrays, sheet, *box)
        require(not delete, "FIXED_ARRAY_NOT_FOUND", "No fixed array at this rectangle", 404)
    previous = book.raw(*area.anchor)
    style = previous["style"] if previous else {}
    if delete:
        ranges.remove(box)
        item = dict(source="", kind="auto", style=style)
    else:
        source = request.get("formula")
        require(isinstance(source, str) and source.startswith("=") and len(source.encode()) <= 65_536,
                "INVALID_ARGUMENT", "A fixed array requires a formula starting with = of at most 64 KiB")
        try:
            Parser(source[1:]).parse()
        except (FormulaError, RecursionError) as error:
            raise EngineError("INVALID_ARGUMENT", "Invalid fixed array formula") from error
        if not existing:
            with sql_deadline(book.db, book.deadline, cancel_event=book.cancel_event):
                # Ctrl+Shift+Enter may reserve an existing formula unchanged.
                # Explicit text, different inputs and occupied children stay protected.
                unchanged = (previous and previous["kind"] in ("auto", "formula")
                             and previous["source"] == source)
                if ((input_signature(previous) is not None and not unchanged) or _has_child_input(book.db, area)
                        or geometry.merges_overlapping(geometry.sheet_merges(book.db, sheet), *box)):
                    _conflict(area, "Choose cells without inputs or merged ranges")
            ranges.append(box)
        item = dict(source=source, kind="formula", style=style)
    store(book, sheet, sorted(ranges))
    book.put(*area.anchor, item, maintain_arrays=True)
    return {"fixed_array": {"sheet_id": sheet, "range": box, "deleted": delete}}


def shifted_ranges(arrays, sheet, axis, start, count, delete):
    """An axis edit either translates, preserves or removes the whole reservation."""
    offset = 0 if axis == "row" else 1
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    end = start + count - 1
    result = []
    for area in arrays:
        if area.sheet != sheet:
            continue
        box = list(area.as_tuple()[1:])
        lo, hi = box[offset], box[offset + 2]
        if delete and start <= lo and hi <= end:
            continue
        if hi >= start:
            if (delete and lo <= end) or (not delete and lo < start):
                _conflict(area, "The structural edit would split a fixed array")
            delta = -count if delete else count
            require(hi + delta <= maximum, "GRID_OVERFLOW", "Insertion pushes a fixed array beyond the grid")
            box[offset] += delta
            box[offset + 2] += delta
        result.append(box)
    return result


def adjust_axis(book, sheet, axis, start, count, delete):
    if any(area.sheet == sheet for area in book.fixed_arrays):
        store(book, sheet, shifted_ranges(book.fixed_arrays, sheet, axis, start, count, delete))


def move(book, sheet, source, dr, dc):
    """Move completely enclosed reservations, allowing overlap with their old positions."""
    r1, c1, r2, c2 = source
    ranges = []
    moved = False
    for area in book.fixed_arrays:
        if area.sheet != sheet:
            continue
        if area.intersects(sheet, *source):
            if not (r1 <= area.r1 and area.r2 <= r2 and c1 <= area.c1 and area.c2 <= c2):
                _conflict(area, "Cut would split a fixed array")
            ranges.append([area.r1 + dr, area.c1 + dc, area.r2 + dr, area.c2 + dc])
            moved = True
        elif area.intersects(sheet, r1 + dr, c1 + dc, r2 + dr, c2 + dc):
            _conflict(area, "Cut destination overlaps a fixed array")
        else:
            ranges.append(list(area.as_tuple()[1:]))
    if moved:
        store(book, sheet, sorted(ranges))
