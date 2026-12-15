# SPDX-License-Identifier: GPL-3.0-only
"""Native format v10 sheet geometry: merged cells, sheet visibility/tab color, and structural transforms."""
from bisect import bisect_left
import copy
import heapq
import json
import re

from .engine import (
    BLANK_INPUT,
    MAX_CELLS,
    MAX_COLS,
    MAX_ROWS,
    EngineError,
    boolean,
    encoded,
    integer,
    rectangle,
    require,
    sql_deadline,
    typed,
)
from .formula import address
from .metadata import (
    hidden_intervals,
    is_section_hidden,
    presentation_needs_v10,
    shift_presentation,
    validate as validate_metadata,
)

FORMAT_VERSION = 10
MAX_DH_OBJECTS_V3 = 256
MAX_DH_OBJECTS_V10 = 2_048
MAX_DH_OBJECTS_V15 = 4_096
MAX_DH_OBJECTS_BYTES = 16 * 1024 * 1024
MAX_DH_OBJECTS_BYTES_V15 = 32 * 1024 * 1024

MERGE_NAMESPACE = "merges"
MERGE_ID = "ranges"
MAX_MERGES_PER_SHEET = 10_000
MAX_MERGES_PER_WORKBOOK = 65_536
MAX_MERGES_PAYLOAD_BYTES = 512 * 1024

SHEET_PROPS_NAMESPACE = "sheet_properties"
SHEET_PROPS_ID = "sheet"
VISIBILITIES = ("visible", "hidden")
_HEX_COLOR = re.compile(r"^#[0-9A-F]{6}$")
_HEX_COLOR_INPUT = re.compile(r"^#[0-9A-Fa-f]{6}$")

ACTIONS = ("merge_cells", "unmerge_cells", "sheet_properties_set")
DEFAULT_SHEET_PROPERTIES = {"visibility": "visible", "tab_color": None}


def check_objects_budget(db):
    """Enforce dh_objects row-count and aggregate UTF-8 byte bounds for the workbook's format version."""
    version = db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    row_limit = MAX_DH_OBJECTS_V15 if version >= 15 else MAX_DH_OBJECTS_V10 if version >= FORMAT_VERSION else MAX_DH_OBJECTS_V3
    byte_limit = MAX_DH_OBJECTS_BYTES_V15 if version >= 15 else MAX_DH_OBJECTS_BYTES
    count, total_bytes = db.execute(
        "SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) FROM dh_objects"
    ).fetchone()
    require(
        count <= row_limit and total_bytes <= byte_limit,
        "LIMIT",
        f"Native metadata exceeds {row_limit:,} objects/{byte_limit // (1024 * 1024)} MiB",
    )


def ranges_disjoint(ranges):
    """Validate strictly sorted 1-based [r1, c1, r2, c2] ranges are pairwise disjoint in O(M log M)."""
    active_cols = []  # sorted list of (c1, c2, r2) for merges with mr1 <= cur_r1 <= mr2
    expire = []       # min-heap of (r2, c1, c2)
    for r1, c1, r2, c2 in ranges:
        while expire and expire[0][0] < r1:
            er2, ec1, ec2 = heapq.heappop(expire)
            pos = bisect_left(active_cols, (ec1, ec2, er2))
            if pos < len(active_cols) and active_cols[pos] == (ec1, ec2, er2):
                del active_cols[pos]
        pos = bisect_left(active_cols, (c1, 0, 0))
        if pos > 0 and active_cols[pos - 1][1] >= c1:
            return False
        if pos < len(active_cols) and active_cols[pos][0] <= c2:
            return False
        active_cols.insert(pos, (c1, c2, r2))
        heapq.heappush(expire, (r2, c1, c2))
    return True


def validate_merges(value):
    """Validate a stored or input merges payload: {'ranges': [[r1, c1, r2, c2], ...]}."""
    require(
        isinstance(value, dict) and set(value) == {"ranges"},
        "INVALID_FORMAT",
        "Merged cell metadata must contain only 'ranges'",
        409,
    )
    ranges = value["ranges"]
    require(isinstance(ranges, list), "INVALID_FORMAT", "Merged ranges must be a list", 409)
    require(
        len(ranges) <= MAX_MERGES_PER_SHEET,
        "LIMIT",
        f"A sheet holds at most {MAX_MERGES_PER_SHEET:,} merged ranges",
    )
    prev = None
    normalized = []
    for item in ranges:
        require(
            isinstance(item, list) and len(item) == 4,
            "INVALID_FORMAT",
            "Each merged range must be [r1, c1, r2, c2]",
            409,
        )
        r1, c1, r2, c2 = item
        for coord in (r1, c1, r2, c2):
            require(type(coord) is int, "INVALID_FORMAT", "Merged range coordinates must be integers", 409)
        require(
            1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS and (r2 > r1 or c2 > c1),
            "INVALID_FORMAT",
            "Merged range must be inside the grid and span at least two cells",
            409,
        )
        key = (r1, c1, r2, c2)
        require(prev is None or key > prev, "INVALID_FORMAT", "Merged ranges must be strictly sorted", 409)
        prev = key
        normalized.append([r1, c1, r2, c2])
    require(ranges_disjoint(normalized), "INVALID_FORMAT", "Merged ranges must not overlap", 409)
    require(
        len(encoded({"ranges": normalized}).encode()) <= MAX_MERGES_PAYLOAD_BYTES,
        "LIMIT",
        f"Merged range metadata exceeds {MAX_MERGES_PAYLOAD_BYTES // 1024} KiB",
    )
    return {"ranges": normalized}


def normalize_tab_color(value):
    """Accept None or #RRGGBB (case-insensitive) and return canonical uppercase #RRGGBB or None."""
    if value is None:
        return None
    require(
        isinstance(value, str) and _HEX_COLOR_INPUT.fullmatch(value) is not None,
        "INVALID_ARGUMENT",
        "Tab color must be #RRGGBB or null",
    )
    return value.upper()


def validate_sheet_properties(value):
    """Validate a stored sheet_properties payload."""
    require(
        isinstance(value, dict) and set(value) == {"visibility", "tab_color"},
        "INVALID_FORMAT",
        "Sheet properties must contain only 'visibility' and 'tab_color'",
        409,
    )
    vis = value["visibility"]
    color = value["tab_color"]
    require(vis in VISIBILITIES, "INVALID_FORMAT", "Sheet visibility must be 'visible' or 'hidden'", 409)
    require(
        color is None or (isinstance(color, str) and _HEX_COLOR.fullmatch(color) is not None),
        "INVALID_FORMAT",
        "Sheet tab_color must be uppercase #RRGGBB or null",
        409,
    )
    return {"visibility": vis, "tab_color": color}


def stored_object(book, namespace, sheet_id, identifier):
    """Read one dh_objects JSON payload for (namespace, sheet_id, identifier), or None."""
    if book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 3:
        return None
    row = book.db.execute(
        "SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
        (namespace, sheet_id, identifier),
    ).fetchone()
    return None if row is None else json.loads(row[0])


def store_object(book, namespace, sheet_id, identifier, payload, *, require_v10=True, require_v11=False, require_v12=False, require_v13=False, require_v15=False):
    """Write or delete one dh_objects row inside a transaction, recording Undo/Redo in book.changes."""
    before = stored_object(book, namespace, sheet_id, identifier)
    if before == payload:
        return False
    if payload is not None:
        if require_v15:
            book.ensure_v15()
        elif require_v13:
            book.ensure_v13()
        elif require_v12:
            book.ensure_v12()
        elif require_v11:
            book.ensure_v11()
        elif require_v10:
            book.ensure_v10()
        else:
            book.ensure_metadata()
        text = encoded(payload)
        book.db.execute(
            "INSERT INTO dh_objects VALUES(?,?,?,?) ON CONFLICT(namespace,sheet_id,id) "
            "DO UPDATE SET payload=excluded.payload",
            (namespace, identifier, sheet_id, text),
        )
        check_objects_budget(book.db)
    else:
        if book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] >= 3:
            book.db.execute(
                "DELETE FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
                (namespace, sheet_id, identifier),
            )
    key = ("dh_object", namespace, sheet_id, identifier)
    original = book.changes[key][0] if key in book.changes else before
    book.changes[key] = [original, copy.deepcopy(payload)]
    if namespace == "presentation" and identifier == "view":
        old_hidden = hidden_intervals(before or {}, "row")
        new_hidden = hidden_intervals(payload or {}, "row")
        if old_hidden != new_hidden:
            book._hidden_rows_changed = True
    return True


def sheet_merges(db, sheet_id):
    """Return sorted list of [r1, c1, r2, c2] merged ranges for ``sheet_id``."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return []
    row = db.execute(
        "SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
        (MERGE_NAMESPACE, sheet_id, MERGE_ID),
    ).fetchone()
    if row is None:
        return []
    return json.loads(row[0])["ranges"]


def workbook_merge_count(db):
    """Total merged ranges across all sheets in the workbook."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return 0
    total = 0
    for (payload,) in db.execute(
        "SELECT payload FROM dh_objects WHERE namespace=? AND id=?",
        (MERGE_NAMESPACE, MERGE_ID),
    ):
        total += len(json.loads(payload)["ranges"])
    return total


def all_sheet_properties(db):
    """Map sheet_id -> {'hidden': bool, 'tab_color': str | None} for sheets with stored properties."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return {}
    result = {}
    for sheet_id, payload in db.execute(
        "SELECT sheet_id, payload FROM dh_objects WHERE namespace=? AND id=?",
        (SHEET_PROPS_NAMESPACE, SHEET_PROPS_ID),
    ):
        data = json.loads(payload)
        result[sheet_id] = {
            "hidden": data["visibility"] == "hidden",
            "tab_color": data["tab_color"],
        }
    return result


def validate_visible_sheets(db, *, code="INVALID_FORMAT", status=409):
    """Ensure the workbook has at least one visible sheet."""
    sheet_ids = [row[0] for row in db.execute("SELECT id FROM sheets")]
    if not sheet_ids:
        return
    props = all_sheet_properties(db)
    visible = sum(1 for sid in sheet_ids if not props.get(sid, {}).get("hidden", False))
    require(visible >= 1, code, "Workbook must keep at least one visible sheet", status)


def check_sheet_delete(db, sheet_id):
    """Refuse deleting ``sheet_id`` if no other visible sheet would remain."""
    sheet_ids = [row[0] for row in db.execute("SELECT id FROM sheets") if row[0] != sheet_id]
    props = all_sheet_properties(db)
    visible = sum(1 for sid in sheet_ids if not props.get(sid, {}).get("hidden", False))
    require(visible >= 1, "LAST_VISIBLE_SHEET", "Cannot delete the last visible sheet")


def _rects_overlap(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _rect_contains(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def merges_overlapping(ranges, r1, c1, r2, c2):
    """Return every merge in sorted ``ranges`` intersecting [r1..r2, c1..c2]."""
    if not ranges:
        return []
    box = (r1, c1, r2, c2)
    found = []
    for rng in ranges:
        if rng[0] > r2:
            break
        if _rects_overlap(rng, box):
            found.append(rng)
    return found


def merge_containing(ranges, row, col):
    """Return the merge containing (row, col), or None."""
    if not ranges:
        return None
    for rng in ranges:
        if rng[0] > row:
            break
        if rng[0] <= row <= rng[2] and rng[1] <= col <= rng[3]:
            return rng
    return None


def relative_merges_in(db, sheet_id, r1, c1, r2, c2):
    """Return sorted relative 0-based [dr1, dc1, dr2, dc2] merges wholly contained inside [r1..r2, c1..c2]."""
    ranges = sheet_merges(db, sheet_id)
    if not ranges:
        return []
    box = (r1, c1, r2, c2)
    out = []
    for rng in ranges:
        if rng[0] > r2:
            break
        if _rect_contains(box, rng):
            out.append([rng[0] - r1, rng[1] - c1, rng[2] - r1, rng[3] - c1])
    return out


def list_merges(book, args):
    """State-checked read of merged ranges for a sheet, optionally filtered to a rectangle."""
    require(isinstance(args, dict), "INVALID_ARGUMENT", "Merges request must be an object")
    allowed = {"expected_state", "sheet", "r1", "c1", "r2", "c2"}
    unknown = sorted(set(args) - allowed)
    require(not unknown, "INVALID_ARGUMENT", f"Unknown merges read field(s): {', '.join(unknown)}")
    expected = args.get("expected_state")
    require(isinstance(expected, str) and bool(expected), "INVALID_ARGUMENT", "Merges read requires expected_state")
    with book.lock:
        book.refresh()
        book.db.execute("BEGIN")
        try:
            book.refresh()
            require(
                expected == book.state(),
                "STALE_STATE",
                "Refresh merged ranges before continuing",
                409,
            )
            sheet_id = book.sheet(args.get("sheet", "Sheet1"))
            ranges = sheet_merges(book.db, sheet_id)
            if any(k in args for k in ("r1", "c1", "r2", "c2")):
                require(
                    all(k in args for k in ("r1", "c1", "r2", "c2")),
                    "INVALID_ARGUMENT",
                    "Viewport merge filter requires all of r1, c1, r2 and c2",
                )
                r1, c1, r2, c2 = rectangle(args, limit=MAX_ROWS * MAX_COLS)
                ranges = merges_overlapping(ranges, r1, c1, r2, c2)
            return {"state": book.state(), "sheet": sheet_id, "ranges": ranges}
        finally:
            book.db.execute("ROLLBACK")


# ---------------------------------------------------------------------------
# Managed mutations: merge_cells, unmerge_cells, sheet_properties_set
# ---------------------------------------------------------------------------


def mutate(book, request):
    action = request["action"]
    if action == "merge_cells":
        return _merge_cells(book, request)
    if action == "unmerge_cells":
        return _unmerge_cells(book, request)
    if action == "sheet_properties_set":
        return _sheet_properties_set(book, request)
    raise EngineError("UNSUPPORTED_OPERATION", f"Unknown geometry action: {action}")


def _check_request_keys(request, allowed):
    unknown = sorted(set(request) - allowed)
    require(not unknown, "INVALID_ARGUMENT", f"Unknown {request.get('action', 'geometry')} field(s): {', '.join(unknown)}")


def _merge_cells(book, request):
    _check_request_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "r1", "c1", "r2", "c2", "confirm_discard", "center"},
    )
    require(
        all(k in request for k in ("r1", "c1", "r2", "c2")),
        "INVALID_ARGUMENT",
        "merge_cells requires r1, c1, r2 and c2",
    )
    sheet_id = book.sheet(request.get("sheet", "Sheet1"))
    r1, c1, r2, c2 = rectangle(request, limit=MAX_ROWS * MAX_COLS)
    require(r2 > r1 or c2 > c1, "INVALID_ARGUMENT", "Merged range must span at least two cells")
    from .fixed_arrays import check_target
    check_target(book.fixed_arrays, sheet_id, r1, c1, r2, c2)
    confirm_discard = boolean(request.get("confirm_discard", False), "confirm_discard")
    center = boolean(request.get("center", False), "center")

    existing = sheet_merges(book.db, sheet_id)
    hits = merges_overlapping(existing, r1, c1, r2, c2)
    if hits:
        h = hits[0]
        raise EngineError(
            "MERGE_OVERLAP",
            f"Range {address(r1, c1)}:{address(r2, c2)} overlaps existing merged range "
            f"{address(h[0], h[1])}:{address(h[2], h[3])}",
        )
    require(
        len(existing) < MAX_MERGES_PER_SHEET,
        "LIMIT",
        f"A sheet holds at most {MAX_MERGES_PER_SHEET:,} merged ranges",
    )
    require(
        workbook_merge_count(book.db) < MAX_MERGES_PER_WORKBOOK,
        "LIMIT",
        f"A workbook holds at most {MAX_MERGES_PER_WORKBOOK:,} merged ranges",
    )

    from . import attachments
    covered_rows = []
    populated = []
    populated_coords = set()
    covered_att_coords = []
    covered_att_seen = set()
    with sql_deadline(book.db, book.deadline, cancel_event=book.cancel_event):
        for row, col, source, kind, style in book.db.execute(
            "SELECT row, col, source, kind, style FROM cells "
            "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
            "ORDER BY row, col",
            (sheet_id, r1, r2, c1, c2),
        ):
            book.check_operation()
            if row == r1 and col == c1:
                continue
            covered_rows.append((row, col))
            require(
                len(covered_rows) <= MAX_CELLS,
                "LIMIT",
                f"Merging would clear more than {MAX_CELLS:,} stored cells",
            )
            if source != "" or kind != "auto":
                populated.append((row, col, source, kind))
                populated_coords.add((row, col))
        if attachments.has_table(book.db):
            for row, col, att_kind in book.db.execute(
                "SELECT row, col, kind FROM dh_cell_attachments "
                "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
                "ORDER BY row, col, kind",
                (sheet_id, r1, r2, c1, c2),
            ):
                book.check_operation()
                if row == r1 and col == c1:
                    continue
                if (row, col) not in covered_att_seen:
                    covered_att_seen.add((row, col))
                    covered_att_coords.append((row, col))
                    require(
                        len(covered_att_coords) <= MAX_CELLS,
                        "LIMIT",
                        f"Merging would clear more than {MAX_CELLS:,} attached cells",
                    )
                if (row, col) not in populated_coords:
                    populated.append((row, col, f"({att_kind})", "attachment"))
                    populated_coords.add((row, col))

    if populated and not confirm_discard:
        samples = [
            {
                "row": r,
                "col": c,
                "cell": address(r, c),
                "preview": (src[:80] if src else ("NULL" if knd == "null" else "(empty text)")),
            }
            for r, c, src, knd in populated[:100]
        ]
        raise EngineError(
            "MERGE_DISCARD_REQUIRED",
            f"Merging {address(r1, c1)}:{address(r2, c2)} keeps only {address(r1, c1)} and discards "
            f"{len(populated)} populated cell(s); resubmit with confirm_discard=true",
            409,
            discard_count=len(populated),
            samples=samples,
        )

    for row, col in covered_rows:
        book.put(sheet_id, row, col, None)
    for row, col in covered_att_coords:
        attachments.delete_for_cell(book, sheet_id, row, col)

    if center:
        anchor = book.raw(sheet_id, r1, c1)
        if anchor is None:
            anchor = {"source": "", "kind": "auto", "style": {"align": "center"}}
        else:
            anchor = copy.deepcopy(anchor)
            anchor["style"]["align"] = "center"
        book.put(sheet_id, r1, c1, anchor)

    updated = sorted(existing + [[r1, c1, r2, c2]])
    validated = validate_merges({"ranges": updated})
    store_object(book, MERGE_NAMESPACE, sheet_id, MERGE_ID, validated, require_v10=True)
    return {"merged_range": [r1, c1, r2, c2], "discarded_count": len(populated)}


def _unmerge_cells(book, request):
    _check_request_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "r1", "c1", "r2", "c2"},
    )
    require(
        all(k in request for k in ("r1", "c1", "r2", "c2")),
        "INVALID_ARGUMENT",
        "unmerge_cells requires r1, c1, r2 and c2",
    )
    sheet_id = book.sheet(request.get("sheet", "Sheet1"))
    r1, c1, r2, c2 = rectangle(request, limit=MAX_ROWS * MAX_COLS)
    existing = sheet_merges(book.db, sheet_id)
    if not existing:
        return {"removed_ranges": []}
    box = (r1, c1, r2, c2)
    kept = []
    removed = []
    for rng in existing:
        if _rects_overlap(rng, box):
            removed.append(rng)
        else:
            kept.append(rng)
    if removed:
        payload = {"ranges": kept} if kept else None
        store_object(book, MERGE_NAMESPACE, sheet_id, MERGE_ID, payload, require_v10=True)
    return {"removed_ranges": removed}


def _sheet_properties_set(book, request):
    _check_request_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "visibility", "tab_color"},
    )
    sheet_id = book.sheet(request.get("sheet"))
    has_vis = "visibility" in request
    has_color = "tab_color" in request
    require(has_vis or has_color, "INVALID_ARGUMENT", "Provide visibility and/or tab_color")

    current = stored_object(book, SHEET_PROPS_NAMESPACE, sheet_id, SHEET_PROPS_ID)
    vis = current["visibility"] if current else "visible"
    color = current["tab_color"] if current else None

    if has_vis:
        new_vis = request["visibility"]
        require(new_vis in VISIBILITIES, "INVALID_ARGUMENT", "Sheet visibility must be 'visible' or 'hidden'")
        if new_vis == "hidden" and vis != "hidden":
            props = all_sheet_properties(book.db)
            other_visible = sum(
                1
                for (sid,) in book.db.execute("SELECT id FROM sheets")
                if sid != sheet_id and not props.get(sid, {}).get("hidden", False)
            )
            require(other_visible >= 1, "LAST_VISIBLE_SHEET", "Cannot hide the last visible sheet")
        vis = new_vis
    if has_color:
        color = normalize_tab_color(request["tab_color"])

    payload = None if (vis == "visible" and color is None) else {"visibility": vis, "tab_color": color}
    store_object(book, SHEET_PROPS_NAMESPACE, sheet_id, SHEET_PROPS_ID, payload, require_v10=True)
    return {"sheet": sheet_id, "visibility": vis, "tab_color": color}


# ---------------------------------------------------------------------------
# Merge-integrity guards for edit, paste, cut/move, fill, and list sort
# ---------------------------------------------------------------------------


def check_cell_targets(db, sheet_id, coords):
    """Reject edits targeting a covered (non-anchor) cell of any merged range in O((M + N) log M)."""
    if not coords:
        return
    ranges = sheet_merges(db, sheet_id)
    if not ranges:
        return
    min_r = min(r for r, _ in coords)
    max_r = max(r for r, _ in coords)
    min_c = min(c for _, c in coords)
    max_c = max(c for _, c in coords)
    relevant = merges_overlapping(ranges, min_r, min_c, max_r, max_c)
    if not relevant:
        return
    # Sweep sorted coordinates against sorted disjoint merges.
    active_cols = []  # sorted list of (c1, c2, r1, r2)
    expire = []       # min-heap of (r2, c1, c2, r1)
    idx = 0
    total = len(relevant)
    for row, col in sorted(set(coords)):
        while idx < total and relevant[idx][0] <= row:
            mr1, mc1, mr2, mc2 = relevant[idx]
            idx += 1
            if mr2 < row:
                continue
            pos = bisect_left(active_cols, (mc1, mc2, mr1, mr2))
            active_cols.insert(pos, (mc1, mc2, mr1, mr2))
            heapq.heappush(expire, (mr2, mc1, mc2, mr1))
        while expire and expire[0][0] < row:
            er2, ec1, ec2, er1 = heapq.heappop(expire)
            pos = bisect_left(active_cols, (ec1, ec2, er1, er2))
            if pos < len(active_cols) and active_cols[pos] == (ec1, ec2, er1, er2):
                del active_cols[pos]
        if not active_cols:
            continue
        pos = bisect_left(active_cols, (col + 1, 0, 0, 0)) - 1
        if pos >= 0:
            mc1, mc2, mr1, mr2 = active_cols[pos]
            if mc1 <= col <= mc2 and (row != mr1 or col != mc1):
                raise EngineError(
                    "MERGED_CELL_COVERED",
                    f"{address(row, col)} is covered by merged range "
                    f"{address(mr1, mc1)}:{address(mr2, mc2)}; edit {address(mr1, mc1)} instead",
                )


def prepare_paste_merges(book, sheet_id, start_row, start_col, height, width, mode, source_merges=None):
    """Validate paste destination against existing merges and optional relative source merges.

    Returns ``(rel_merges_active, new_merges)`` where ``rel_merges_active`` is the sorted list of
    relative ``[dr1, dc1, dr2, dc2]`` merges that will be created (empty for ``mode == "values"``)
    and ``new_merges`` is the corresponding list of absolute ``[r1, c1, r2, c2]`` ranges.
    """
    require(height * width <= MAX_CELLS, "LIMIT", f"Paste extent exceeds {MAX_CELLS:,} cells")
    existing = sheet_merges(book.db, sheet_id)
    end_row = start_row + height - 1
    end_col = start_col + width - 1
    require(end_row <= MAX_ROWS and end_col <= MAX_COLS, "INVALID_ARGUMENT", "Paste destination exceeds grid bounds")

    rel_merges = []
    if source_merges is not None:
        require(isinstance(source_merges, list), "INVALID_ARGUMENT", "Clipboard merges must be a list")
        require(len(source_merges) <= MAX_CELLS, "LIMIT", f"Clipboard holds more than {MAX_CELLS:,} merged ranges")
        for item in source_merges:
            require(
                isinstance(item, list) and len(item) == 4 and all(type(x) is int for x in item),
                "INVALID_ARGUMENT",
                "Each clipboard merge must be [dr1, dc1, dr2, dc2]",
            )
            dr1, dc1, dr2, dc2 = item
            require(
                0 <= dr1 <= dr2 < height and 0 <= dc1 <= dc2 < width and (dr2 > dr1 or dc2 > dc1),
                "INVALID_ARGUMENT",
                "Clipboard merge falls outside pasted matrix",
            )
            rel_merges.append([dr1, dc1, dr2, dc2])
        rel_merges.sort()
        require(ranges_disjoint(rel_merges), "INVALID_ARGUMENT", "Clipboard merges must not overlap")

    if height == 1 and width == 1 and not rel_merges:
        hit = merge_containing(existing, start_row, start_col)
        if hit is not None and (start_row != hit[0] or start_col != hit[1]):
            raise EngineError(
                "MERGED_CELL_COVERED",
                f"{address(start_row, start_col)} is covered by merged range "
                f"{address(hit[0], hit[1])}:{address(hit[2], hit[3])}; edit {address(hit[0], hit[1])} instead",
            )
        return [], []

    hits = merges_overlapping(existing, start_row, start_col, end_row, end_col)
    if hits:
        h = hits[0]
        raise EngineError(
            "MERGE_PARTIAL",
            f"Paste destination {address(start_row, start_col)}:{address(end_row, end_col)} "
            f"overlaps merged range {address(h[0], h[1])}:{address(h[2], h[3])}",
        )

    if rel_merges and mode in ("all", "formats"):
        new_merges = [
            [start_row + dr1, start_col + dc1, start_row + dr2, start_col + dc2]
            for dr1, dc1, dr2, dc2 in rel_merges
        ]
        return rel_merges, new_merges
    return [], []


def is_covered_offset(rel_merges, dr, dc):
    """Return True if relative offset (dr, dc) is a covered (non-anchor) cell of any merge in ``rel_merges``."""
    hit = merge_containing(rel_merges, dr, dc)
    return hit is not None and (dr != hit[0] or dc != hit[1])


def clear_paste_merge_covered(book, sheet_id, new_merges, *, require_confirm=False, confirm_discard=False):
    """Ensure every stored non-anchor cell and attachment inside ``new_merges`` is cleared before merges are recorded."""
    if not new_merges:
        return
    from . import attachments, fixed_arrays
    covered = []
    populated = []
    populated_coords = set()
    covered_att_coords = []
    covered_att_seen = set()
    with sql_deadline(book.db, book.deadline, cancel_event=book.cancel_event):
        has_att = attachments.has_table(book.db)
        for r1, c1, r2, c2 in new_merges:
            fixed_arrays.check_target(book.fixed_arrays, sheet_id, r1, c1, r2, c2)
            for row, col, source, kind in book.db.execute(
                "SELECT row, col, source, kind FROM cells "
                "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? ORDER BY row, col",
                (sheet_id, r1, r2, c1, c2),
            ):
                book.check_operation()
                if row == r1 and col == c1:
                    continue
                covered.append((row, col))
                require(len(covered) <= MAX_CELLS, "LIMIT", f"Pasting merges would clear more than {MAX_CELLS:,} cells")
                if source != "" or kind != "auto":
                    populated.append((row, col, source, kind))
                    populated_coords.add((row, col))
            if has_att:
                for row, col, att_kind in book.db.execute(
                    "SELECT row, col, kind FROM dh_cell_attachments "
                    "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? ORDER BY row, col, kind",
                    (sheet_id, r1, r2, c1, c2),
                ):
                    book.check_operation()
                    if row == r1 and col == c1:
                        continue
                    if (row, col) not in covered_att_seen:
                        covered_att_seen.add((row, col))
                        covered_att_coords.append((row, col))
                        require(len(covered_att_coords) <= MAX_CELLS, "LIMIT", f"Pasting merges would clear more than {MAX_CELLS:,} attached cells")
                    if (row, col) not in populated_coords:
                        populated.append((row, col, f"({att_kind})", "attachment"))
                        populated_coords.add((row, col))
    if require_confirm and populated and not confirm_discard:
        samples = [
            {
                "row": r,
                "col": c,
                "cell": address(r, c),
                "preview": (src[:80] if src else ("NULL" if knd == "null" else "(empty text)")),
            }
            for r, c, src, knd in populated[:100]
        ]
        raise EngineError(
            "MERGE_DISCARD_REQUIRED",
            f"Pasting merged format(s) would discard {len(populated)} populated covered cell(s); "
            "resubmit with confirm_discard=true",
            409,
            discard_count=len(populated),
            samples=samples,
        )
    for row, col in covered:
        book.put(sheet_id, row, col, None)
    for row, col in covered_att_coords:
        attachments.delete_for_cell(book, sheet_id, row, col)


def apply_new_merges(book, sheet_id, new_merges):
    """Add validated non-overlapping merges to ``sheet_id`` via store_object."""
    if not new_merges:
        return
    existing = sheet_merges(book.db, sheet_id)
    require(
        len(existing) + len(new_merges) <= MAX_MERGES_PER_SHEET,
        "LIMIT",
        f"A sheet holds at most {MAX_MERGES_PER_SHEET:,} merged ranges",
    )
    require(
        workbook_merge_count(book.db) + len(new_merges) <= MAX_MERGES_PER_WORKBOOK,
        "LIMIT",
        f"A workbook holds at most {MAX_MERGES_PER_WORKBOOK:,} merged ranges",
    )
    combined = sorted(existing + new_merges)
    validated = validate_merges({"ranges": combined})
    store_object(book, MERGE_NAMESPACE, sheet_id, MERGE_ID, validated, require_v10=True)


def check_move_merges(db, sheet_id, rect, dest_row, dest_col):
    """Validate Cut/Move against merges and return ``(moving, staying)`` lists."""
    existing = sheet_merges(db, sheet_id)
    if not existing:
        return [], []
    r1, c1, r2, c2 = rect
    dest = (dest_row, dest_col, dest_row + (r2 - r1), dest_col + (c2 - c1))
    moving = []
    staying = []
    for rng in existing:
        if _rects_overlap(rng, rect):
            if not _rect_contains(rect, rng):
                raise EngineError(
                    "MERGE_PARTIAL",
                    f"Cut source {address(r1, c1)}:{address(r2, c2)} partially overlaps merged range "
                    f"{address(rng[0], rng[1])}:{address(rng[2], rng[3])}",
                )
            moving.append(rng)
        else:
            staying.append(rng)
    for rng in staying:
        if _rects_overlap(rng, dest):
            raise EngineError(
                "MERGE_PARTIAL",
                f"Cut destination {address(dest[0], dest[1])}:{address(dest[2], dest[3])} overlaps merged range "
                f"{address(rng[0], rng[1])}:{address(rng[2], rng[3])}",
            )
    return moving, staying


def apply_move_merges(book, sheet_id, moving, staying, dr, dc):
    """Translate ``moving`` merges by (dr, dc) and persist with ``staying``."""
    if not moving:
        return
    translated = [[r1 + dr, c1 + dc, r2 + dr, c2 + dc] for r1, c1, r2, c2 in moving]
    validated = validate_merges({"ranges": sorted(staying + translated)})
    store_object(book, MERGE_NAMESPACE, sheet_id, MERGE_ID, validated, require_v10=True)


def plan_fill_merges(db, sheet_id, r1, c1, r2, c2, mode):
    """Check fill rectangle against existing merges.

    Returns ``None`` if no merges intersect (use normal fill), or ``(mh, mw, new_merges)`` when a single
    merged seed at ``(r1, c1)`` tiles cleanly across ``[r1..r2, c1..c2]``.
    """
    existing = sheet_merges(db, sheet_id)
    hits = merges_overlapping(existing, r1, c1, r2, c2)
    if not hits:
        return None
    if mode == "series":
        raise EngineError("MERGE_PARTIAL", "Cannot fill a numeric series across merged cells")
    if len(hits) != 1:
        raise EngineError("MERGE_PARTIAL", "Fill range cannot cross multiple merged ranges")
    seed = hits[0]
    if seed[0] != r1 or seed[1] != c1 or seed[2] > r2 or seed[3] > c2:
        raise EngineError(
            "MERGE_PARTIAL",
            f"Fill range {address(r1, c1)}:{address(r2, c2)} partially overlaps merged range "
            f"{address(seed[0], seed[1])}:{address(seed[2], seed[3])}",
        )
    if mode == "down" and c2 != seed[3]:
        raise EngineError(
            "MERGE_PARTIAL",
            f"Fill down over merged seed {address(seed[0], seed[1])}:{address(seed[2], seed[3])} "
            "cannot extend across adjacent columns",
        )
    if mode == "right" and r2 != seed[2]:
        raise EngineError(
            "MERGE_PARTIAL",
            f"Fill right over merged seed {address(seed[0], seed[1])}:{address(seed[2], seed[3])} "
            "cannot extend across adjacent rows",
        )
    mh = seed[2] - seed[0] + 1
    mw = seed[3] - seed[1] + 1
    height = r2 - r1 + 1
    width = c2 - c1 + 1
    if height % mh != 0 or width % mw != 0:
        raise EngineError(
            "MERGE_PARTIAL",
            f"Fill target ({height}x{width}) must be an exact multiple of merged seed size ({mh}x{mw})",
        )
    new_merges = []
    for tr in range(r1, r2 + 1, mh):
        for tc in range(c1, c2 + 1, mw):
            if tr == r1 and tc == c1:
                continue
            new_merges.append([tr, tc, tr + mh - 1, tc + mw - 1])
    return mh, mw, new_merges


def check_list_sort(db, sheet_id, r1, c1, r2, c2, header, sort_keys):
    """Reject sorting a declared list whose data rows intersect a multi-row or boundary-crossing merge."""
    if not sort_keys:
        return
    ranges = sheet_merges(db, sheet_id)
    if not ranges:
        return
    first = r1 + int(bool(header))
    if first > r2:
        return
    for rng in merges_overlapping(ranges, first, c1, r2, c2):
        if rng[2] > rng[0] or rng[1] < c1 or rng[3] > c2 or rng[0] < first:
            raise EngineError(
                "MERGE_IN_SORT",
                f"Cannot sort list containing merged range {address(rng[0], rng[1])}:{address(rng[2], rng[3])}",
            )


# ---------------------------------------------------------------------------
# Structural transforms (shared by bounded engine.py and large_structure.py)
# ---------------------------------------------------------------------------


def _transform_merges_axis(ranges, axis, start, count, delete):
    """Compute transformed merged ranges for whole-row/column insert or delete.

    Enforces Owner Ruling R3: deleting the anchor edge while leaving covered cells behind
    raises ``MERGE_SPLIT``; interior/trailing deletions shrink cleanly (dropping 1x1 degenerates);
    whole-range deletions remove the merge; insertions shift or grow and check ``GRID_OVERFLOW``.
    """
    if not ranges:
        return [], False
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    lo_idx, hi_idx = (0, 2) if axis == "row" else (1, 3)
    other_lo, other_hi = (1, 3) if axis == "row" else (0, 2)
    end = start + count - 1
    out = []
    changed = False
    for rng in ranges:
        a1, a2 = rng[lo_idx], rng[hi_idx]
        if not delete:
            if start <= a1:
                na1, na2 = a1 + count, a2 + count
                require(na2 <= maximum, "GRID_OVERFLOW", "Insertion would push a merged range beyond the grid edge")
                changed = True
            elif a1 < start <= a2:
                na1, na2 = a1, a2 + count
                require(na2 <= maximum, "GRID_OVERFLOW", "Insertion would grow a merged range beyond the grid edge")
                changed = True
            else:
                na1, na2 = a1, a2
            item = list(rng)
            item[lo_idx], item[hi_idx] = na1, na2
            out.append(item)
        else:
            if end < a1:
                na1, na2 = a1 - count, a2 - count
                changed = True
                item = list(rng)
                item[lo_idx], item[hi_idx] = na1, na2
                out.append(item)
            elif start > a2:
                out.append(list(rng))
            elif start <= a1 and end >= a2:
                # Entire merged range deleted.
                changed = True
            elif start <= a1 <= end < a2:
                # Anchor edge deleted while covered cells remain -> R3 MERGE_SPLIT!
                raise EngineError(
                    "MERGE_SPLIT",
                    f"Cannot delete {axis}s {start}–{end}: would split merged range "
                    f"{address(rng[0], rng[1])}:{address(rng[2], rng[3])} at its anchor",
                )
            else:
                # a1 < start <= a2: anchor survives; shrink trailing/interior slice.
                deleted_in_merge = min(end, a2) - start + 1
                na1, na2 = a1, a2 - deleted_in_merge
                changed = True
                if na2 > na1 or rng[other_hi] > rng[other_lo]:
                    item = list(rng)
                    item[lo_idx], item[hi_idx] = na1, na2
                    out.append(item)
    return sorted(out), changed


def preflight_axis_structure(db, sheet_id, axis, start, count, delete):
    """Check merges for GRID_OVERFLOW or MERGE_SPLIT before cells are shifted."""
    ranges = sheet_merges(db, sheet_id)
    if ranges:
        _transform_merges_axis(ranges, axis, start, count, delete)


def adjust_structure(book, sheet_id, axis, start, count, delete):
    """Update merges and presentation metadata for a whole-row/column structural edit."""
    ranges = sheet_merges(book.db, sheet_id)
    if ranges:
        new_ranges, changed = _transform_merges_axis(ranges, axis, start, count, delete)
        if changed:
            payload = validate_merges({"ranges": new_ranges}) if new_ranges else None
            store_object(book, MERGE_NAMESPACE, sheet_id, MERGE_ID, payload, require_v10=True)

    pres = stored_object(book, "presentation", sheet_id, "view")
    if pres:
        updated, changed, hidden_changed = shift_presentation(pres, axis, start, count, delete)
        if changed:
            need_v10 = presentation_needs_v10(updated)
            cur_ver = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
            validate_metadata("presentation", "view", updated, format_version=10 if need_v10 else cur_ver)
            store_object(book, "presentation", sheet_id, "view", updated, require_v10=need_v10)
            if hidden_changed and axis == "row":
                book._hidden_rows_changed = True


def copy_sheet(book, target_id, new_id):
    """Duplicate merges and sheet_properties (tab_color preserved, copy visible) to ``new_id``."""
    if book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return
    ranges = sheet_merges(book.db, target_id)
    if ranges:
        require(
            workbook_merge_count(book.db) + len(ranges) <= MAX_MERGES_PER_WORKBOOK,
            "LIMIT",
            f"Duplicating sheet would exceed {MAX_MERGES_PER_WORKBOOK:,} merged ranges",
        )
        book.db.execute(
            "INSERT INTO dh_objects VALUES(?,?,?,?)",
            (MERGE_NAMESPACE, MERGE_ID, new_id, encoded({"ranges": ranges})),
        )
    props = stored_object(book, SHEET_PROPS_NAMESPACE, target_id, SHEET_PROPS_ID)
    if props and props.get("tab_color") is not None:
        # Duplicated sheet defaults to visible while preserving tab_color.
        book.db.execute(
            "INSERT INTO dh_objects VALUES(?,?,?,?)",
            (
                SHEET_PROPS_NAMESPACE,
                SHEET_PROPS_ID,
                new_id,
                encoded({"visibility": "visible", "tab_color": props["tab_color"]}),
            ),
        )
    check_objects_budget(book.db)


# ---------------------------------------------------------------------------
# Hidden-row lookup for SUBTOTAL (101-111) and AGGREGATE (options 1, 3, 5, 7)
# ---------------------------------------------------------------------------


def sheet_hidden_row_intervals(db, sheet_id):
    """Return sorted coalesced 0-based (start, end) hidden-row intervals from native presentation."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 3:
        return ()
    row = db.execute(
        "SELECT payload FROM dh_objects WHERE namespace='presentation' AND sheet_id=? AND id='view'",
        (sheet_id,),
    ).fetchone()
    if row is None:
        return ()
    raw = row[0]
    require(isinstance(raw, str), "INVALID_FORMAT", "Presentation metadata must be Text", 409)
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise EngineError("INVALID_FORMAT", "Invalid presentation metadata JSON", 409) from error
    require(isinstance(data, dict), "INVALID_FORMAT", "Presentation metadata must be an object", 409)
    return tuple(hidden_intervals(data, "row"))


def is_row_manually_hidden(intervals, row_1based):
    """Check whether 1-based ``row_1based`` is manually hidden given 0-based ``intervals``."""
    return is_section_hidden(intervals, row_1based - 1)
