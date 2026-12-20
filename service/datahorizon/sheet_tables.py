# SPDX-License-Identifier: GPL-3.0-only
"""Native format v13 Excel tables (sheet_table), standalone AutoFilter, and structured references.

Tables and standalone AutoFilters are stored as plain UTF-8 JSON inside ``dh_objects`` with zero DDL:
- ``namespace='sheet_table'``, ``sheet_id=<sheet UUID>``, ``id=<table UUID>``
- ``namespace='auto_filter'``, ``sheet_id=<sheet UUID>``, ``id='sheet'``

Unlike ``dh_objects(namespace='records')``, ``sheet_table`` carries no per-row UUID array or content
fingerprint, so it scales to full 1,048,576-row worksheets while keeping workbook-unique names,
non-overlapping rectangles per sheet, column metadata, filter criteria, and ECMA-376 §18.2.3
structured-reference resolution.
"""
import copy
import json
import math
import re
import uuid

from . import geometry
from .engine import EngineError, MAX_CELLS, MAX_COLS, MAX_ROWS, boolean, encoded, integer, rectangle, require, valid_uuid
from .formula import (
    FormulaError, Unmaintainable, adjust_interval, delete_sheet_references,
    has_sheet_reference, rename_sheet_references, transform_structure,
)
from .names import R1C1, rewrite_formula_names, unique_identifier, valid_name
from .temporal import Temporal

SHEET_TABLE_NAMESPACE = "sheet_table"
AUTO_FILTER_NAMESPACE = "auto_filter"
AUTO_FILTER_ID = "sheet"

MAX_SHEET_TABLES = 256
MAX_TABLE_PAYLOAD_BYTES = 256 * 1024
MAX_AUTO_FILTER_BYTES = 64 * 1024
MAX_FILTER_CRITERIA = 64
MAX_COLUMN_NAME_CHARS = 255
MAX_STYLE_NAME_CHARS = 64
MAX_COLUMN_FORMULA_BYTES = 8_192

TOTALS_FUNCTIONS = frozenset({
    "average",
    "count",
    "countNums",
    "max",
    "min",
    "stdDev",
    "sum",
    "var",
    "custom",
})

FILTER_OPS = frozenset({"=", "<>", "<", ">", "<=", ">=", "contains"})
ACTIONS = frozenset({"sheet_table_save", "sheet_table_delete", "auto_filter_set", "auto_filter_clear"})

_TABLE_FIELDS = frozenset({
    "id", "name", "r1", "c1", "r2", "c2",
    "header_row", "totals_row", "columns", "auto_filter", "filters", "style",
})
_COLUMN_FIELDS = frozenset({"name", "totals_function", "totals_formula", "calculated_formula"})
_STYLE_FIELDS = frozenset({"name", "show_first_column", "show_last_column", "show_row_stripes", "show_column_stripes"})
_AUTO_FILTER_FIELDS = frozenset({"r1", "c1", "r2", "c2", "filters"})
_SPECIAL_ITEMS = {
    "#all": "all",
    "#data": "data",
    "#headers": "headers",
    "#totals": "totals",
    "#this row": "this_row",
}
_ESCAPE_CHARS = frozenset("'[]#@")


def _has_control(text):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _has_formula_control(text):
    return any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in text)


def _validate_filters(filters, c1, c2, *, code="INVALID_METADATA", status=400):
    require(isinstance(filters, list) and len(filters) <= MAX_FILTER_CRITERIA, code,
            f"At most {MAX_FILTER_CRITERIA} filter criteria are supported", status)
    normalized = []
    for item in filters:
        require(isinstance(item, dict), code, "Filter criteria must be objects", status)
        require(not (set(item) - {"col", "op", "value", "value_kind"}), code, "Unsupported filter field", status)
        col = item.get("col")
        require(type(col) is int and c1 <= col <= c2, code, "Filter column is outside table/AutoFilter bounds", status)
        op = item.get("op")
        require(op in FILTER_OPS, code, "Unsupported filter operator", status)
        scalar = item.get("value")
        require(type(scalar) in (str, int, float, bool, type(None)), code, "Filter value must be scalar", status)
        if type(scalar) in (int, float):
            require(math.isfinite(scalar), code, "Filter value must be finite", status)
        if "value_kind" in item:
            vk = item["value_kind"]
            require(vk in ("date", "time", "datetime") and op != "contains", code, "Invalid temporal filter", status)
            try:
                Temporal(scalar, vk)
            except (ValueError, TypeError) as error:
                raise EngineError(code, "Invalid ISO temporal filter value", status) from error
        if op == "contains":
            require(type(scalar) is str, code, "Contains filter requires Text", status)
        entry = {"col": col, "op": op, "value": scalar}
        if "value_kind" in item:
            entry["value_kind"] = item["value_kind"]
        normalized.append(entry)
    return normalized


def validate_sheet_table(value, *, expected_id=None, status=409, code="INVALID_FORMAT"):
    """Validate and canonicalize a stored or input ``sheet_table`` payload."""
    require(isinstance(value, dict), code, "Sheet table payload must be an object", status)
    require(not (set(value) - _TABLE_FIELDS), code, "Unsupported sheet table field", status)
    ident = value.get("id")
    require(valid_uuid(ident) and str(uuid.UUID(ident)) == ident, code,
            "Sheet table identity must be a canonical UUID", status)
    if expected_id is not None:
        require(ident == expected_id, code, "Sheet table identity mismatch", status)
    tname = value.get("name")
    require(valid_name(tname, v13=True), code, "Invalid sheet table name", status)

    r1, c1, r2, c2 = value.get("r1"), value.get("c1"), value.get("r2"), value.get("c2")
    for coord in (r1, c1, r2, c2):
        require(type(coord) is int, code, "Sheet table coordinates must be integers", status)
    require(1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS, code,
            "Sheet table coordinates are outside the grid", status)

    header_row = value.get("header_row", True)
    totals_row = value.get("totals_row", False)
    auto_filter = value.get("auto_filter", True)
    require(type(header_row) is bool and type(totals_row) is bool and type(auto_filter) is bool,
            code, "Sheet table boolean flags must be boolean", status)
    require(r2 - r1 + 1 >= int(header_row) + int(totals_row), code,
            "Sheet table must have enough rows for its header and totals rows", status)

    cols = value.get("columns")
    width = c2 - c1 + 1
    require(isinstance(cols, list) and len(cols) == width, code,
            f"Sheet table requires exactly {width} column definitions", status)
    seen_cols = set()
    norm_cols = []
    for col in cols:
        require(isinstance(col, dict) and not (set(col) - _COLUMN_FIELDS), code,
                "Invalid sheet table column definition", status)
        cname = col.get("name")
        require(
            isinstance(cname, str)
            and 1 <= len(cname) <= MAX_COLUMN_NAME_CHARS
            and cname.strip() != ""
            and not _has_control(cname),
            code,
            "Sheet table column name must be 1–255 printable characters",
            status,
        )
        key = cname.lower()
        require(key not in seen_cols, code, f"Duplicate sheet table column name: {cname}", status)
        seen_cols.add(key)

        tfn = col.get("totals_function")
        if tfn is not None:
            require(isinstance(tfn, str) and tfn in TOTALS_FUNCTIONS, code,
                    f"Unsupported totals_function: {tfn}", status)
        tform = col.get("totals_formula")
        if tform is not None:
            require(
                isinstance(tform, str)
                and tform.startswith("=")
                and 2 <= len(tform.encode("utf-8")) <= MAX_COLUMN_FORMULA_BYTES
                and not _has_formula_control(tform),
                code,
                "Invalid totals_formula",
                status,
            )
        cform = col.get("calculated_formula")
        if cform is not None:
            require(
                isinstance(cform, str)
                and cform.startswith("=")
                and 2 <= len(cform.encode("utf-8")) <= MAX_COLUMN_FORMULA_BYTES
                and not _has_formula_control(cform),
                code,
                "Invalid calculated_formula",
                status,
            )
        norm_cols.append({
            "name": cname,
            "totals_function": tfn,
            "totals_formula": tform,
            "calculated_formula": cform,
        })

    filters = _validate_filters(value.get("filters", []), c1, c2, code=code, status=status)

    style_in = value.get("style")
    norm_style = None
    if style_in is not None:
        require(isinstance(style_in, dict) and not (set(style_in) - _STYLE_FIELDS), code,
                "Invalid sheet table style metadata", status)
        norm_style = {}
        if "name" in style_in and style_in["name"] is not None:
            sname = style_in["name"]
            require(isinstance(sname, str) and 1 <= len(sname) <= MAX_STYLE_NAME_CHARS and not _has_control(sname),
                    code, "Invalid sheet table style name", status)
            norm_style["name"] = sname
        for bkey in ("show_first_column", "show_last_column", "show_row_stripes", "show_column_stripes"):
            if bkey in style_in:
                require(type(style_in[bkey]) is bool, code, f"Table style {bkey} must be boolean", status)
                norm_style[bkey] = style_in[bkey]

    result = {
        "id": ident,
        "name": tname,
        "r1": r1,
        "c1": c1,
        "r2": r2,
        "c2": c2,
        "header_row": header_row,
        "totals_row": totals_row,
        "columns": norm_cols,
        "auto_filter": auto_filter,
        "filters": filters,
    }
    if norm_style is not None:
        result["style"] = norm_style
    require(len(encoded(result).encode("utf-8")) <= MAX_TABLE_PAYLOAD_BYTES, "LIMIT",
            "Sheet table payload exceeds 256 KiB")
    return result


def validate_auto_filter(value, *, status=409, code="INVALID_FORMAT"):
    """Validate and canonicalize a standalone sheet ``auto_filter`` payload."""
    require(isinstance(value, dict) and not (set(value) - _AUTO_FILTER_FIELDS), code,
            "Invalid auto_filter payload", status)
    r1, c1, r2, c2 = value.get("r1"), value.get("c1"), value.get("r2"), value.get("c2")
    for coord in (r1, c1, r2, c2):
        require(type(coord) is int, code, "AutoFilter coordinates must be integers", status)
    require(1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS, code,
            "AutoFilter coordinates are outside the grid", status)
    filters = _validate_filters(value.get("filters", []), c1, c2, code=code, status=status)
    result = {"r1": r1, "c1": c1, "r2": r2, "c2": c2, "filters": filters}
    require(len(encoded(result).encode("utf-8")) <= MAX_AUTO_FILTER_BYTES, "LIMIT",
            "AutoFilter payload exceeds 64 KiB")
    return result


def _rects_overlap(a, b):
    return a["r1"] <= b["r2"] and b["r1"] <= a["r2"] and a["c1"] <= b["c2"] and b["c1"] <= a["c2"]


def tables(db, sheet_id=None):
    """Return list of ``(sheet_id, table_id, payload)`` for stored ``sheet_table`` objects."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return []
    if sheet_id is None:
        rows = db.execute(
            "SELECT sheet_id, id, payload FROM dh_objects WHERE namespace=? ORDER BY sheet_id, id",
            (SHEET_TABLE_NAMESPACE,),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT sheet_id, id, payload FROM dh_objects WHERE namespace=? AND sheet_id=? ORDER BY id",
            (SHEET_TABLE_NAMESPACE, sheet_id),
        ).fetchall()
    return [(sid, ident, json.loads(payload)) for sid, ident, payload in rows]


def auto_filters(db, sheet_id=None):
    """Return list of ``(sheet_id, payload)`` for stored standalone ``auto_filter`` objects."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return []
    if sheet_id is None:
        rows = db.execute(
            "SELECT sheet_id, payload FROM dh_objects WHERE namespace=? ORDER BY sheet_id",
            (AUTO_FILTER_NAMESPACE,),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT sheet_id, payload FROM dh_objects WHERE namespace=? AND sheet_id=?",
            (AUTO_FILTER_NAMESPACE, sheet_id),
        ).fetchall()
    return [(sid, json.loads(payload)) for sid, payload in rows]


def validate_workbook_tables(db):
    """Enforce workbook-wide table count, unique names (disjoint from workbook names), and per-sheet disjointness."""
    all_tables = tables(db)
    require(len(all_tables) <= MAX_SHEET_TABLES, "LIMIT", f"Workbook holds at most {MAX_SHEET_TABLES} sheet tables")
    seen_names = set()
    by_sheet = {}
    for sid, ident, payload in all_tables:
        validated = validate_sheet_table(payload, expected_id=ident)
        key = validated["name"].lower()
        require(key not in seen_names, "INVALID_FORMAT", f"Duplicate sheet table name: {validated['name']}", 409)
        seen_names.add(key)
        for other in by_sheet.get(sid, ()):
            require(not _rects_overlap(validated, other), "INVALID_FORMAT",
                    "Overlapping sheet tables on the same sheet", 409)
        by_sheet.setdefault(sid, []).append(validated)
    if seen_names:
        from .names import names as load_names
        for item in load_names(db):
            if item.get("scope_sheet_id") is None:
                require(item["name"].lower() not in seen_names, "INVALID_FORMAT",
                        f"Workbook name collides with sheet table: {item['name']}", 409)


def index_for_evaluation(db):
    """Build fast lookup tables ``(by_name, by_sheet)`` for structured-reference evaluation."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return {}, {}
    by_name = {}
    by_sheet = {}
    for sid, _, payload in tables(db):
        entry = dict(payload, sheet_id=sid)
        by_name[payload["name"].lower()] = entry
        by_sheet.setdefault(sid, []).append(entry)
    return by_name, by_sheet


def describe_table(db, sheet_id, payload):
    row = db.execute("SELECT name FROM sheets WHERE id=?", (sheet_id,)).fetchone()
    return dict(payload, sheet_id=sheet_id, sheet=row[0] if row else None)


def describe_auto_filter(db, sheet_id, payload):
    row = db.execute("SELECT name FROM sheets WHERE id=?", (sheet_id,)).fetchone()
    return dict(payload, sheet_id=sheet_id, sheet=row[0] if row else None)


def read(book, args):
    require(not (set(args) - {"expected_state", "sheet", "name", "table_id"}),
            "INVALID_ARGUMENT", "Unsupported sheet-tables read field")
    with book.lock:
        book.refresh()
        book.db.execute("BEGIN")
        try:
            book.refresh()
            require(args.get("expected_state") == book.state(), "STALE_STATE",
                    "Refresh workbook before inspecting sheet tables", 409)
            sid = book.sheet(args["sheet"]) if "sheet" in args and args["sheet"] is not None else None
            found_tables = [describe_table(book.db, s, p) for s, _, p in tables(book.db, sid)]
            if "table_id" in args:
                require(isinstance(args["table_id"], str) and bool(args["table_id"]), "INVALID_ARGUMENT", "table_id must be a UUID string")
                found_tables = [t for t in found_tables if t["id"] == args["table_id"]]
            if "name" in args:
                require(isinstance(args["name"], str) and bool(args["name"]), "INVALID_ARGUMENT", "name must be a non-empty string")
                needle = args["name"].lower()
                found_tables = [t for t in found_tables if t["name"].lower() == needle]
            if "table_id" in args or "name" in args:
                require(found_tables, "TABLE_NOT_FOUND", "Sheet table does not exist", 404)
            found_filters = [describe_auto_filter(book.db, s, p) for s, p in auto_filters(book.db, sid)]
            return dict(state=book.state(), tables=found_tables, auto_filters=found_filters)
        finally:
            book.db.execute("ROLLBACK")


# ---------------------------------------------------------------------------
# Structured Reference Parsing, Resolution & Rename Rewriting (ECMA-376 §18.2.3)
# ---------------------------------------------------------------------------

def unescape_column_name(raw):
    """Unescape Excel structured-reference single-quote escapes inside a column token."""
    out = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "'" and i + 1 < n and raw[i + 1] in _ESCAPE_CHARS:
            out.append(raw[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def escape_column_name(name):
    """Escape special characters in a table column name for structured-reference syntax."""
    out = []
    for ch in name:
        if ch in _ESCAPE_CHARS:
            out.append("'")
        out.append(ch)
    return "".join(out)


def _split_top_level(text, sep):
    """Split ``text`` on ``sep`` outside nested ``[...]`` brackets, honoring ``'`` escapes."""
    parts = []
    depth = 0
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'" and i + 1 < n:
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth < 0:
                raise FormulaError("#VALUE!", "Unbalanced brackets in structured reference")
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if depth != 0:
        raise FormulaError("#VALUE!", "Unbalanced brackets in structured reference")
    parts.append(text[start:])
    return parts


def _unwrap_bracket(token):
    token = token.strip()
    if len(token) >= 2 and token[0] == "[" and token[-1] == "]":
        return token[1:-1]
    raise FormulaError("#VALUE!", f"Malformed structured reference token: {token}")


def _has_unescaped_bracket(text):
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'" and i + 1 < n:
            i += 2
            continue
        if ch in "[]":
            return True
        i += 1
    return False


def parse_structured_spec(spec_text):
    """Parse inner structured-reference spec (inside outer ``[...]``) -> ``(items_set, col_start, col_end)``.

    ``items_set`` is a frozenset of canonical region tokens (``all``, ``data``, ``headers``, ``totals``, ``this_row``).
    ``col_start`` / ``col_end`` are unescaped column names or ``None`` (meaning all columns).
    """
    raw = spec_text.strip()
    if raw == "":
        return frozenset({"data"}), None, None

    # Shorthand `@` forms: `@`, `@Col`, `@[Col]`, `@[Col1]:[Col2]`
    if raw[0] == "@":
        rest = raw[1:].strip()
        if rest == "":
            return frozenset({"this_row"}), None, None
        if not _has_unescaped_bracket(rest):
            col = unescape_column_name(rest)
            return frozenset({"this_row"}), col, col
        colon_parts = _split_top_level(rest, ":")
        if len(colon_parts) == 1:
            col = unescape_column_name(_unwrap_bracket(colon_parts[0]))
            return frozenset({"this_row"}), col, col
        if len(colon_parts) == 2:
            c1 = unescape_column_name(_unwrap_bracket(colon_parts[0]))
            c2 = unescape_column_name(_unwrap_bracket(colon_parts[1]))
            return frozenset({"this_row"}), c1, c2
        raise FormulaError("#VALUE!", "Malformed structured reference column span")

    # Simple single-bracket form without nested brackets: `#All`, `#Data`, `#Headers`, `#Totals`, `#This Row`, or `ColName`
    if not _has_unescaped_bracket(raw):
        special = _SPECIAL_ITEMS.get(raw.lower())
        if special is not None:
            return frozenset({special}), None, None
        col = unescape_column_name(raw)
        return frozenset({"data"}), col, col

    # Compound form: comma-separated bracketed segments (items and/or column / column-span)
    segments = _split_top_level(raw, ",")
    items = set()
    col_start = None
    col_end = None
    for seg in segments:
        seg = seg.strip()
        if not seg:
            raise FormulaError("#VALUE!", "Empty segment in structured reference")
        # Segment may itself be `@[Col]` or `[a]:[b]` or `[a]`
        if seg[0] == "@":
            items.add("this_row")
            seg = seg[1:].strip()
            if not seg:
                continue
        colon_parts = _split_top_level(seg, ":")
        if len(colon_parts) == 1:
            inner = _unwrap_bracket(colon_parts[0])
            special = _SPECIAL_ITEMS.get(inner.strip().lower())
            if special is not None:
                if col_start is not None:
                    raise FormulaError("#VALUE!", "Item specifier must precede column specifier")
                items.add(special)
            else:
                if col_start is not None:
                    raise FormulaError("#VALUE!", "Multiple column specifiers in structured reference")
                col_start = col_end = unescape_column_name(inner)
        elif len(colon_parts) == 2:
            left_in = _unwrap_bracket(colon_parts[0])
            right_in = _unwrap_bracket(colon_parts[1])
            left_sp = _SPECIAL_ITEMS.get(left_in.strip().lower())
            right_sp = _SPECIAL_ITEMS.get(right_in.strip().lower())
            if left_sp is not None and right_sp is not None:
                if col_start is not None:
                    raise FormulaError("#VALUE!", "Item specifier must precede column specifier")
                items.add(left_sp)
                items.add(right_sp)
                if {left_sp, right_sp} == {"headers", "totals"}:
                    items.add("data")
            elif left_sp is None and right_sp is None:
                if col_start is not None:
                    raise FormulaError("#VALUE!", "Multiple column specifiers in structured reference")
                col_start = unescape_column_name(left_in)
                col_end = unescape_column_name(right_in)
            else:
                raise FormulaError("#VALUE!", "Cannot mix item specifier and column name in range")
        else:
            raise FormulaError("#VALUE!", "Malformed structured reference range")

    if not items:
        items.add("data")
    return frozenset(items), col_start, col_end


def resolve_structured_ref(table, spec_text, current_cell=None):
    """Resolve ``spec_text`` against ``table`` (dict with ``sheet_id``) -> ``(sheet_id, r1, c1, r2, c2)``."""
    items, col_start, col_end = parse_structured_spec(spec_text)
    sheet_id = table["sheet_id"]
    tr1, tc1, tr2, tc2 = table["r1"], table["c1"], table["r2"], table["c2"]
    has_header = bool(table.get("header_row", True))
    has_totals = bool(table.get("totals_row", False))
    data_r1 = tr1 + (1 if has_header else 0)
    data_r2 = tr2 - (1 if has_totals else 0)

    # Resolve column bounds.
    if col_start is None:
        out_c1, out_c2 = tc1, tc2
    else:
        col_lookup = {col["name"].lower(): tc1 + idx for idx, col in enumerate(table["columns"])}
        idx1 = col_lookup.get(col_start.lower())
        idx2 = col_lookup.get(col_end.lower())
        if idx1 is None or idx2 is None:
            raise FormulaError("#REF!", f"Unknown table column in {table['name']}")
        out_c1, out_c2 = (idx1, idx2) if idx1 <= idx2 else (idx2, idx1)

    # Resolve row bounds.
    if items == {"this_row"}:
        if current_cell is None or current_cell[0] != sheet_id or not (tr1 <= current_cell[1] <= tr2):
            raise FormulaError("#VALUE!", "Structured reference @/#This Row is outside table rows")
        return (sheet_id, current_cell[1], out_c1, current_cell[1], out_c2)
    if "this_row" in items:
        raise FormulaError("#VALUE!", "#This Row cannot be combined with other item specifiers")
    if items == {"all"} or items == {"headers", "data", "totals"}:
        return (sheet_id, tr1, out_c1, tr2, out_c2)
    if items == {"headers"}:
        if not has_header:
            raise FormulaError("#REF!", f"Table {table['name']} has no header row")
        return (sheet_id, tr1, out_c1, tr1, out_c2)
    if items == {"totals"}:
        if not has_totals:
            raise FormulaError("#REF!", f"Table {table['name']} has no totals row")
        return (sheet_id, tr2, out_c1, tr2, out_c2)
    if items == {"data"}:
        if data_r1 > data_r2:
            raise FormulaError("#REF!", f"Table {table['name']} has no data rows")
        return (sheet_id, data_r1, out_c1, data_r2, out_c2)
    if items == {"headers", "data"}:
        if not has_header:
            raise FormulaError("#REF!", f"Table {table['name']} has no header row")
        return (sheet_id, tr1, out_c1, max(tr1, data_r2), out_c2)
    if items == {"data", "totals"}:
        if not has_totals:
            raise FormulaError("#REF!", f"Table {table['name']} has no totals row")
        return (sheet_id, min(data_r1, tr2), out_c1, tr2, out_c2)
    raise FormulaError("#VALUE!", "Unsupported structured reference item combination")


def _rewrite_spec_columns(spec_text, col_renames):
    """Rewrite column names inside a structured-reference inner spec using ``{old_lower: new_name}``."""
    if not col_renames:
        return spec_text
    raw = spec_text
    stripped = raw.strip()
    if not stripped:
        return raw

    def _map_name(token_inner):
        if _SPECIAL_ITEMS.get(token_inner.strip().lower()) is not None:
            return token_inner
        unesc = unescape_column_name(token_inner)
        new_name = col_renames.get(unesc.lower())
        return escape_column_name(new_name) if new_name is not None else token_inner

    if stripped[0] == "@":
        rest = stripped[1:]
        if not rest.strip():
            return raw
        if not _has_unescaped_bracket(rest):
            return "@" + _map_name(rest)
        parts = _split_top_level(rest, ":")
        rebuilt = []
        for p in parts:
            ps = p.strip()
            if len(ps) >= 2 and ps[0] == "[" and ps[-1] == "]":
                rebuilt.append("[" + _map_name(ps[1:-1]) + "]")
            else:
                rebuilt.append(p)
        return "@" + ":".join(rebuilt)

    if not _has_unescaped_bracket(stripped):
        return _map_name(stripped)

    segments = _split_top_level(raw, ",")
    out_segs = []
    for seg in segments:
        s = seg.strip()
        prefix = ""
        if s.startswith("@"):
            prefix = "@"
            s = s[1:].strip()
        colon_parts = _split_top_level(s, ":")
        rebuilt = []
        for part in colon_parts:
            ps = part.strip()
            if len(ps) >= 2 and ps[0] == "[" and ps[-1] == "]":
                rebuilt.append("[" + _map_name(ps[1:-1]) + "]")
            else:
                rebuilt.append(part)
        out_segs.append(prefix + ":".join(rebuilt))
    return ",".join(out_segs)


def _match_balanced_brackets(source, pos):
    """Return index right after matching ``]`` starting at ``source[pos] == '['``, or ``None``."""
    depth = 0
    n = len(source)
    i = pos
    while i < n:
        ch = source[i]
        if ch == "'" and i + 1 < n:
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


_LOCAL_BINDERS = re.compile(r"\b(?:LET|LAMBDA)\s*\(", re.I)
_IDENT_RE = re.compile(r"[A-Za-z_\\][A-Za-z0-9_.\\]*")
_STRING_RE = re.compile(r'"(?:[^"]|"")*"')
_QUOTED_SHEET_RE = re.compile(r"'(?:[^']|'')+'")


def rewrite_structured_refs(source, old_table, new_table, col_renames=None, *, rewrite_implicit=False):
    """Rewrite structured references targeting ``old_table`` in ``source`` to ``new_table`` and/or ``col_renames``.

    ``col_renames`` maps lowercase old column name -> new column name.
    When ``rewrite_implicit=True`` (for formulas inside the table itself), bare ``[@Col]`` / ``[Col]``
    references are also updated for ``col_renames``.
    """
    if not isinstance(source, str) or not source.startswith("="):
        return source
    old_lower = old_table.lower()
    # Use lexical scope for bare references whenever a local binding can
    # shadow either side of a rename. Structured references are distinct.
    scoped = old_table != new_table and _LOCAL_BINDERS.search(source) is not None
    unresolved_scope = False
    if scoped:
        try:
            source = rewrite_formula_names(source, {old_lower: new_table}, calls=False, strict=True)
        except FormulaError:
            # The scanner below can still distinguish strings and structured
            # references. A bare identifier may be a local binding.
            unresolved_scope = True
    col_map = {k.lower(): v for k, v in (col_renames or {}).items()}
    out = []
    pos = 0
    n = len(source)
    while pos < n:
        ch = source[pos]
        if ch == '"':
            m = _STRING_RE.match(source, pos)
            if not m:
                return source
            out.append(source[pos:m.end()])
            pos = m.end()
        elif ch == "'":
            m = _QUOTED_SHEET_RE.match(source, pos)
            if not m:
                out.append(ch)
                pos += 1
            else:
                out.append(source[pos:m.end()])
                pos = m.end()
        elif ch == "{":
            # Skip array constant verbatim.
            end = source.find("}", pos + 1)
            if end == -1:
                return source
            out.append(source[pos:end + 1])
            pos = end + 1
        elif ch == "[" and rewrite_implicit and col_map:
            end = _match_balanced_brackets(source, pos)
            if end is None:
                out.append(ch)
                pos += 1
                continue
            # Do not touch external workbook prefix like [1]Sheet1!A1
            after_ws = end
            while after_ws < n and source[after_ws].isspace():
                after_ws += 1
            m_ext = _IDENT_RE.match(source, after_ws)
            if m_ext and m_ext.end() < n and source[m_ext.end()] == "!":
                out.append(source[pos:end])
                pos = end
                continue
            inner = source[pos + 1:end - 1]
            try:
                new_inner = _rewrite_spec_columns(inner, col_map)
            except FormulaError:
                new_inner = inner
            out.append("[" + new_inner + "]")
            pos = end
        elif (m := _IDENT_RE.match(source, pos)):
            ident = m.group(0)
            end = m.end()
            # TableName[...] structured reference
            if end < n and source[end] == "[":
                br_end = _match_balanced_brackets(source, end)
                if br_end is not None:
                    if ident.lower() == old_lower:
                        inner = source[end + 1:br_end - 1]
                        try:
                            new_inner = _rewrite_spec_columns(inner, col_map) if col_map else inner
                        except FormulaError:
                            new_inner = inner
                        out.append(new_table + "[" + new_inner + "]")
                    else:
                        out.append(source[pos:br_end])
                    pos = br_end
                    continue
            # Bare table identifier (not followed by `(`, `!`, or `[`)
            if (not scoped or unresolved_scope) and ident.lower() == old_lower and old_table != new_table:
                nxt = source[end] if end < n else ""
                if nxt not in ("(", "!", "["):
                    require(not unresolved_scope, "REFERENCE_TRANSFORM_UNAVAILABLE",
                            f"Cannot determine the scope of {old_table} in a formula", 409)
                    out.append(new_table)
                    pos = end
                    continue
            out.append(ident)
            pos = end
        else:
            out.append(ch)
            pos += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Managed CRUD Mutations
# ---------------------------------------------------------------------------

def _derive_columns_from_header(book, sheet_id, r1, c1, c2, header_row):
    cols = []
    seen = set()
    for offset, col in enumerate(range(c1, c2 + 1), 1):
        label = ""
        if header_row:
            raw = book.raw(sheet_id, r1, col)
            if raw is not None and isinstance(raw.get("source"), str):
                candidate = raw["source"].strip()
                if candidate and not _has_control(candidate) and len(candidate) <= MAX_COLUMN_NAME_CHARS:
                    label = candidate
        if not label:
            label = f"Column{offset}"
        base = label
        suffix = 2
        while label.lower() in seen:
            label = f"{base}{suffix}"
            suffix += 1
        seen.add(label.lower())
        cols.append({
            "name": label,
            "totals_function": None,
            "totals_formula": None,
            "calculated_formula": None,
        })
    return cols


def map_column_formulas(columns, transform):
    """Transform both formula slots without altering the source table or dropping an overlong update."""
    result = []
    for column in columns:
        updated = dict(column)
        for key in ("calculated_formula", "totals_formula"):
            if column.get(key):
                source = transform(column[key])
                require(len(source.encode("utf-8")) <= MAX_COLUMN_FORMULA_BYTES,
                        "LIMIT", f"Rewritten table formula exceeds {MAX_COLUMN_FORMULA_BYTES} bytes")
                updated[key] = source
        result.append(updated)
    return result


def transform_column_references(book, target, transform, *, skip_target=False, qualified_only=False):
    """Apply the grid's reference rules to surviving table formulas in the same transaction."""
    records = tables(book.db)
    if not records:
        return []
    order = book.sheet_order()
    sheets = dict(order)
    broken = set()
    for sid, tid, table in records:
        if skip_target and sid == target:
            continue
        book.check_operation()

        def rewrite(source):
            if (qualified_only or sid != target) and not has_sheet_reference(source):
                return source
            try:
                updated, count = transform(source, sheets[sid], sheets[target], order)
            except (Unmaintainable, FormulaError) as error:
                # Column metadata has no unmaintained cell kind.
                raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE",
                                  f"Cannot safely transform a column formula in {table['name']}") from error
            if count:
                broken.add(table["name"])
            return updated

        columns = map_column_formulas(table["columns"], rewrite)
        if columns != table["columns"]:
            updated = validate_sheet_table(dict(table, columns=columns), expected_id=tid)
            geometry.store_object(book, SHEET_TABLE_NAMESPACE, sid, tid, updated, require_v13=True)
    return sorted(broken)


def rename_sheet(book, target, new_name):
    transform_column_references(book, target, lambda src, local, old, order:
                                (rename_sheet_references(src, old, new_name, target_id=target), 0),
                                qualified_only=True)


def break_sheet(book, target):
    return transform_column_references(book, target, lambda src, local, old, order:
                                       delete_sheet_references(src, local, old, target_id=target),
                                       skip_target=True)


def _rewrite_workbook_structured_refs(book, table_sheet, table_rect, old_name, new_name, col_renames):
    """Maintain structured references in cells, table columns, defined names and rules."""
    if old_name == new_name and not col_renames:
        return
    tr1, tc1, tr2, tc2 = table_rect
    # Stream formula cells in bounded keyset batches so renames never materialize the whole workbook.
    last_sid, last_r, last_c = "", 0, 0
    while True:
        book.check_operation()
        batch = book.db.execute(
            "SELECT sheet_id, row, col, source, kind, style FROM cells "
            "WHERE source LIKE '=%' AND kind IN ('auto', 'formula') "
            "AND (sheet_id > ? OR (sheet_id = ? AND (row > ? OR (row = ? AND col > ?)))) "
            "ORDER BY sheet_id, row, col LIMIT 1000",
            (last_sid, last_sid, last_r, last_r, last_c),
        ).fetchall()
        if not batch:
            break
        for sid, r, c, source, kind, style_json in batch:
            in_table = sid == table_sheet and tr1 <= r <= tr2 and tc1 <= c <= tc2
            rewritten = rewrite_structured_refs(
                source, old_name, new_name, col_renames, rewrite_implicit=in_table
            )
            if rewritten != source:
                book.structural_put(
                    (sid, r, c),
                    {"source": rewritten, "kind": kind, "style": json.loads(style_json)},
                )
        last_sid, last_r, last_c = batch[-1][0], batch[-1][1], batch[-1][2]

    # Calculated column and totals expressions are exported separately
    # from the grid. Only implicit references in the renamed table point
    # to its columns. Other tables can still use explicit references.
    for sid, tid, table in tables(book.db):
        book.check_operation()
        columns = map_column_formulas(table["columns"], lambda src: rewrite_structured_refs(
            src, old_name, new_name, col_renames, rewrite_implicit=table["name"] == new_name))
        if columns != table["columns"]:
            updated = validate_sheet_table(dict(table, columns=columns), expected_id=tid)
            geometry.store_object(book, SHEET_TABLE_NAMESPACE, sid, tid, updated, require_v13=True)

    # Rewrite expression defined names, recording changes for atomic Undo/Redo.
    from . import names as names_mod
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version >= 13:
        rewrites = []
        for item in names_mod.names(book.db):
            book.check_operation()
            if item.get("kind", "range") != "expression":
                continue
            rewritten = rewrite_structured_refs(item["formula"], old_name, new_name, col_renames)
            if rewritten != item["formula"]:
                names_mod.check_rewritten_formula(rewritten)
                rewrites.append((item, dict(item, formula=rewritten)))
        names_mod.apply_rewrites(book, rewrites)
    if version >= 15:
        from . import validations
        validations.rewrite_table_refs(book, old_name, new_name, col_renames)
        from . import conditional_formats as cf
        cf.transform_all(book, lambda sid,name,item: [cf.mapped(item,lambda src:
                         rewrite_structured_refs(src,old_name,new_name,col_renames))])


def mutate(book, request):
    action = request["action"]
    if action == "sheet_table_save":
        allowed = {
            "action", "sheet", "operation_id", "expected_state", "label",
            "table_id", "name", "r1", "c1", "r2", "c2",
            "header_row", "totals_row", "columns", "auto_filter", "filters", "style",
        }
        require(not (set(request) - allowed), "INVALID_ARGUMENT", "Unsupported sheet_table_save field")
        all_existing = tables(book.db)
        before_entry = None
        if "table_id" in request:
            tid = request["table_id"]
            require(isinstance(tid, str), "INVALID_ARGUMENT", "table_id must be a UUID string")
            before_entry = next(((s, i, p) for s, i, p in all_existing if i == tid), None)
            require(before_entry is not None, "TABLE_NOT_FOUND", "Sheet table does not exist", 404)
            sheet_id = before_entry[0]
            if "sheet" in request:
                require(book.sheet(request["sheet"]) == sheet_id, "INVALID_ARGUMENT",
                        "Cannot move an existing sheet table to another sheet")
            before = before_entry[2]
        else:
            sheet_id = book.sheet(request.get("sheet", "Sheet1"))
            before = None
            require(len(all_existing) < MAX_SHEET_TABLES, "LIMIT",
                    f"Workbook holds at most {MAX_SHEET_TABLES} sheet tables")

        tname = request.get("name", before["name"] if before else None)
        require(valid_name(tname, v13=True), "NAME_INVALID",
                "Table names must be valid identifiers of at most 255 characters")
        require(before is not None and before["name"] == tname or R1C1.match(tname) is None,
                "NAME_INVALID", "Table names cannot look like R1C1-style references")

        # Coordinates.
        if any(k in request for k in ("r1", "c1", "r2", "c2")):
            rect_in = {k: request.get(k, before[k] if before else None) for k in ("r1", "c1", "r2", "c2")}
            r1 = integer(rect_in["r1"], 1, MAX_ROWS, "r1")
            c1 = integer(rect_in["c1"], 1, MAX_COLS, "c1")
            r2 = integer(rect_in["r2"], r1, MAX_ROWS, "r2")
            c2 = integer(rect_in["c2"], c1, MAX_COLS, "c2")
        elif before is not None:
            r1, c1, r2, c2 = before["r1"], before["c1"], before["r2"], before["c2"]
        else:
            require(False, "INVALID_ARGUMENT", "New sheet table requires r1, c1, r2, c2")

        header_row = boolean(request.get("header_row", before["header_row"] if before else True), "header_row")
        totals_row = boolean(request.get("totals_row", before["totals_row"] if before else False), "totals_row")
        auto_filter = boolean(request.get("auto_filter", before["auto_filter"] if before else True), "auto_filter")

        if "columns" in request:
            raw_cols = request["columns"]
            require(isinstance(raw_cols, list), "INVALID_ARGUMENT", "columns must be a list")
            cols = [
                ({"name": c, "totals_function": None, "totals_formula": None, "calculated_formula": None}
                 if isinstance(c, str) else c)
                for c in raw_cols
            ]
        elif before is not None and (c2 - c1 + 1) == len(before["columns"]):
            cols = copy.deepcopy(before["columns"])
        else:
            cols = _derive_columns_from_header(book, sheet_id, r1, c1, c2, header_row)

        filters = request.get("filters", before["filters"] if before else [])
        style = request.get("style", before.get("style") if before else None)

        table_id = before["id"] if before else str(uuid.uuid4())
        payload = validate_sheet_table(
            {
                "id": table_id,
                "name": tname,
                "r1": r1,
                "c1": c1,
                "r2": r2,
                "c2": c2,
                "header_row": header_row,
                "totals_row": totals_row,
                "columns": cols,
                "auto_filter": auto_filter,
                "filters": filters,
                **({"style": style} if style is not None else {}),
            },
            expected_id=table_id,
            status=400,
            code="INVALID_ARGUMENT",
        )

        # Uniqueness against other tables and workbook-scoped defined names; disjointness on sheet.
        for other_sid, other_id, other in all_existing:
            if other_id == table_id:
                continue
            require(other["name"].lower() != tname.lower(), "NAME_DUPLICATE",
                    f"A table named {other['name']} already exists in this workbook", 409)
            if other_sid == sheet_id:
                require(not _rects_overlap(payload, other), "TABLE_OVERLAP",
                        f"Table overlaps existing table {other['name']}", 409)
        from .names import names as load_names
        for item in load_names(book.db):
            if item.get("scope_sheet_id") is None:
                require(item["name"].lower() != tname.lower(), "NAME_DUPLICATE",
                        f"A workbook-scoped name {item['name']} already exists", 409)

        geometry.store_object(book, SHEET_TABLE_NAMESPACE, sheet_id, table_id, payload, require_v13=True)
        book._catalog_changed = True

        # Atomically rewrite structured references if table or column names changed.
        if before is not None:
            col_renames = {}
            if len(before["columns"]) == len(payload["columns"]) and before["c1"] == payload["c1"]:
                for old_c, new_c in zip(before["columns"], payload["columns"]):
                    if old_c["name"] != new_c["name"]:
                        col_renames[old_c["name"]] = new_c["name"]
            if before["name"] != payload["name"] or col_renames:
                _rewrite_workbook_structured_refs(
                    book,
                    sheet_id,
                    (payload["r1"], payload["c1"], payload["r2"], payload["c2"]),
                    before["name"],
                    payload["name"],
                    col_renames,
                )
        return {"table_id": table_id}

    if action == "sheet_table_delete":
        require(not (set(request) - {"action", "sheet", "operation_id", "expected_state", "label", "table_id", "name"}),
                "INVALID_ARGUMENT", "Unsupported sheet_table_delete field")
        all_existing = tables(book.db)
        has_id = "table_id" in request
        has_name = "name" in request
        require(has_id or has_name, "INVALID_ARGUMENT", "Specify table_id or name to delete")
        matches = list(all_existing)
        if has_id:
            require(isinstance(request["table_id"], str) and bool(request["table_id"]), "INVALID_ARGUMENT", "table_id must be a UUID string")
            matches = [entry for entry in matches if entry[1] == request["table_id"]]
        if has_name:
            require(isinstance(request["name"], str) and bool(request["name"]), "INVALID_ARGUMENT", "name must be a non-empty string")
            needle = request["name"].lower()
            matches = [entry for entry in matches if entry[2]["name"].lower() == needle]
        target = matches[0] if matches else None
        require(target is not None, "TABLE_NOT_FOUND", "Sheet table does not exist", 404)
        if "sheet" in request and request["sheet"] is not None:
            require(book.sheet(request["sheet"]) == target[0], "INVALID_ARGUMENT",
                    "Sheet table does not belong to the specified sheet")
        geometry.store_object(book, SHEET_TABLE_NAMESPACE, target[0], target[1], None, require_v10=False)
        book._catalog_changed = True
        return {"table_id": target[1]}

    if action == "auto_filter_set":
        require(
            not (set(request) - {"action", "sheet", "operation_id", "expected_state", "label", "r1", "c1", "r2", "c2", "filters"}),
            "INVALID_ARGUMENT",
            "Unsupported auto_filter_set field",
        )
        sheet_id = book.sheet(request.get("sheet", "Sheet1"))
        r1 = integer(request.get("r1"), 1, MAX_ROWS, "r1")
        c1 = integer(request.get("c1"), 1, MAX_COLS, "c1")
        r2 = integer(request.get("r2"), r1, MAX_ROWS, "r2")
        c2 = integer(request.get("c2"), c1, MAX_COLS, "c2")
        payload = validate_auto_filter(
            {"r1": r1, "c1": c1, "r2": r2, "c2": c2, "filters": request.get("filters", [])},
            status=400,
            code="INVALID_ARGUMENT",
        )
        geometry.store_object(book, AUTO_FILTER_NAMESPACE, sheet_id, AUTO_FILTER_ID, payload, require_v13=True)
        book._catalog_changed = True
        return {"auto_filter": payload}

    if action == "auto_filter_clear":
        require(not (set(request) - {"action", "sheet", "operation_id", "expected_state", "label"}),
                "INVALID_ARGUMENT", "Unsupported auto_filter_clear field")
        sheet_id = book.sheet(request.get("sheet", "Sheet1"))
        geometry.store_object(book, AUTO_FILTER_NAMESPACE, sheet_id, AUTO_FILTER_ID, None, require_v10=False)
        book._catalog_changed = True
        return {}

    raise EngineError("UNSUPPORTED_OPERATION", f"Unsupported sheet table operation: {action}")


# ---------------------------------------------------------------------------
# Structural Edit Maintenance (Bounded & 1M-cell Large Structure)
# ---------------------------------------------------------------------------

def adjust_move(book, sheet_id, rectangle, dr, dc):
    """Follow complete tables and standalone filters through a same-sheet Cut."""
    r1, c1, r2, c2 = rectangle
    source = dict(r1=r1, c1=c1, r2=r2, c2=c2)
    destination = dict(r1=r1+dr, c1=c1+dc, r2=r2+dr, c2=c2+dc)

    def contains(outer, inner):
        return (outer["r1"] <= inner["r1"] and inner["r2"] <= outer["r2"]
                and outer["c1"] <= inner["c1"] and inner["c2"] <= outer["c2"])

    def shift(item):
        if contains(source, item):
            return dict(item, r1=item["r1"]+dr, c1=item["c1"]+dc,
                        r2=item["r2"]+dr, c2=item["c2"]+dc,
                        filters=[dict(f, col=f["col"]+dc) for f in item["filters"]])
        if not (_rects_overlap(item, source) or _rects_overlap(item, destination)):
            return None
        # A standalone filter has no implicit structured references. Its
        # data cells may move freely as long as its header stays intact.
        if "name" not in item:
            header = dict(item, r2=item["r1"])
            require(not (_rects_overlap(header, source) or _rects_overlap(header, destination)),
                    "REFERENCE_TRANSFORM_UNAVAILABLE",
                    "Cut would split an AutoFilter header. Move the whole filter range or use Copy.")
            return None
        # A move inside the data body retains the same implicit structured
        # reference context. Crossing its boundary can silently rebind [@Col].
        body = dict(item, r1=item["r1"] + int(item.get("header_row", True)),
                    r2=item["r2"] - int(item.get("totals_row", False)))
        require(contains(body, source) and contains(body, destination),
                "REFERENCE_TRANSFORM_UNAVAILABLE",
                f"Cut crosses the boundary of {item['name']}. Move the whole table or use Copy.")
        return None

    for _, tid, table in tables(book.db, sheet_id):
        book.check_operation()
        if moved := shift(table):
            validated = validate_sheet_table(moved, expected_id=tid)
            geometry.store_object(book, SHEET_TABLE_NAMESPACE, sheet_id, tid, validated, require_v13=True)
            book._catalog_changed = True
    for _, standalone in auto_filters(book.db, sheet_id):
        if moved := shift(standalone):
            geometry.store_object(book, AUTO_FILTER_NAMESPACE, sheet_id, AUTO_FILTER_ID,
                                  validate_auto_filter(moved), require_v13=True)
            book._catalog_changed = True


def preflight_axis_structure(db, sheet_id, axis, start, count, delete):
    """Reject destructive axis edits that would delete only a sheet_table's header row."""
    if not delete or axis != "row":
        return
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return
    end = start + count - 1
    for _, _, table in tables(db, sheet_id):
        if not table.get("header_row", True):
            continue
        r1, r2 = table["r1"], table["r2"]
        # Deleting the entire table is allowed; deleting only the header row is rejected.
        if start <= r1 <= end and not (start <= r1 and end >= r2):
            raise EngineError(
                "TABLE_HEADER_CHANGE",
                f"Delete or resize table {table['name']} before deleting its header row",
                400,
            )


def _shift_filters_on_col_axis(filters, start, count, delete, new_c1, new_c2):
    end = start + count - 1
    out = []
    for f in filters:
        col = f["col"]
        if delete:
            if start <= col <= end:
                continue
            new_col = col - count if col > end else col
        else:
            new_col = col + count if col >= start else col
        if new_c1 <= new_col <= new_c2:
            out.append({**f, "col": new_col})
    return out


def adjust_structure(book, sheet_id, axis, start, count, delete):
    """Maintain ``sheet_table`` and ``auto_filter`` objects on whole-row/column insert or delete."""
    if book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return []
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    end = start + count - 1

    # Maintain sheet_table objects.
    for _, tid, table in tables(book.db, sheet_id):
        updated = copy.deepcopy(table)
        if axis == "row":
            moved = adjust_interval(table["r1"], table["r2"], start, count, delete, maximum)
            if moved is None:
                geometry.store_object(book, SHEET_TABLE_NAMESPACE, sheet_id, tid, None, require_v10=False)
                continue
            updated["r1"], updated["r2"] = moved
            if table.get("totals_row", False) and delete and start <= table["r2"] <= end:
                updated["totals_row"] = False
            if updated["r2"] - updated["r1"] + 1 < int(updated["header_row"]) + int(updated["totals_row"]):
                updated["totals_row"] = False
        else:
            c1, c2 = table["c1"], table["c2"]
            moved = adjust_interval(c1, c2, start, count, delete, maximum)
            if moved is None:
                geometry.store_object(book, SHEET_TABLE_NAMESPACE, sheet_id, tid, None, require_v10=False)
                continue
            new_c1, new_c2 = moved
            cols = list(table["columns"])
            if not delete:
                # If insertion falls strictly inside (c1 < start <= c2), insert unique ColumnN entries.
                if c1 < start <= c2:
                    insert_at = start - c1
                    seen = {c["name"].lower() for c in cols}
                    inserted = []
                    idx = len(cols) + 1
                    for _ in range(count):
                        while f"column{idx}" in seen:
                            idx += 1
                        cname = f"Column{idx}"
                        seen.add(cname.lower())
                        inserted.append({
                            "name": cname,
                            "totals_function": None,
                            "totals_formula": None,
                            "calculated_formula": None,
                        })
                        idx += 1
                    cols[insert_at:insert_at] = inserted
            else:
                kept = []
                for idx, col_def in enumerate(cols):
                    abs_col = c1 + idx
                    if not (start <= abs_col <= end):
                        kept.append(col_def)
                cols = kept
            updated["c1"], updated["c2"] = new_c1, new_c2
            updated["columns"] = cols
            updated["filters"] = _shift_filters_on_col_axis(table["filters"], start, count, delete, new_c1, new_c2)
        validated = validate_sheet_table(updated, expected_id=tid)
        geometry.store_object(book, SHEET_TABLE_NAMESPACE, sheet_id, tid, validated, require_v13=True)

    # Maintain standalone auto_filter.
    for _, af in auto_filters(book.db, sheet_id):
        updated = copy.deepcopy(af)
        if axis == "row":
            moved = adjust_interval(af["r1"], af["r2"], start, count, delete, maximum)
            if moved is None:
                geometry.store_object(book, AUTO_FILTER_NAMESPACE, sheet_id, AUTO_FILTER_ID, None, require_v10=False)
                continue
            updated["r1"], updated["r2"] = moved
        else:
            moved = adjust_interval(af["c1"], af["c2"], start, count, delete, maximum)
            if moved is None:
                geometry.store_object(book, AUTO_FILTER_NAMESPACE, sheet_id, AUTO_FILTER_ID, None, require_v10=False)
                continue
            updated["c1"], updated["c2"] = moved
            updated["filters"] = _shift_filters_on_col_axis(af["filters"], start, count, delete, moved[0], moved[1])
        validated = validate_auto_filter(updated)
        geometry.store_object(book, AUTO_FILTER_NAMESPACE, sheet_id, AUTO_FILTER_ID, validated, require_v13=True)

    return transform_column_references(book, sheet_id, lambda src, local, target, order:
                                       transform_structure(src, local, target, axis, start, count, delete,
                                                           target_id=sheet_id, sheet_order=order))


def copy_sheet(book, target_id, new_id, *, old_name=None, new_name=None):
    """Duplicate ``sheet_table`` (with disambiguated names) and ``auto_filter`` onto ``new_id``.

    Returns ``{old_table_name: new_table_name}`` so callers can rewrite same-sheet structured
    references on ``new_id``.
    """
    if book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return {}
    all_existing = tables(book.db)
    src_tables = [(tid, p) for sid, tid, p in all_existing if sid == target_id]
    renamed = {}
    if src_tables:
        require(len(all_existing) + len(src_tables) <= MAX_SHEET_TABLES, "LIMIT",
                f"Duplicating sheet exceeds {MAX_SHEET_TABLES} sheet tables")
        taken = {p["name"].lower() for _, _, p in all_existing}
        from .names import names as load_names
        for item in load_names(book.db):
            if item.get("scope_sheet_id") in (None, target_id):
                taken.add(item["name"].lower())
        # Plan all names first. A column may reference another table
        # that has not yet been copied.
        for _, table in src_tables:
            alias = unique_identifier(table["name"], taken)
            taken.add(alias.lower())
            renamed[table["name"]] = alias

        def retarget(source):
            if old_name is not None and new_name is not None and has_sheet_reference(source):
                try:
                    source = rename_sheet_references(source, old_name, new_name, target_id=target_id, new_id=new_id)
                except (Unmaintainable, FormulaError) as exc:
                    raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE", "Cannot retarget a table column formula") from exc
            lower = source.lower()
            for old, new in renamed.items():
                if old.lower() in lower:
                    source = rewrite_structured_refs(source, old, new)
            return source

        for _, table in src_tables:
            book.check_operation()
            new_tid = str(uuid.uuid4())
            copied = dict(table, id=new_tid, name=renamed[table["name"]],
                          columns=map_column_formulas(table["columns"], retarget))
            validated = validate_sheet_table(copied, expected_id=new_tid)
            book.db.execute(
                "INSERT INTO dh_objects VALUES(?,?,?,?)",
                (SHEET_TABLE_NAMESPACE, new_tid, new_id, encoded(validated)),
            )

    for _, af in auto_filters(book.db, target_id):
        book.db.execute(
            "INSERT INTO dh_objects VALUES(?,?,?,?)",
            (AUTO_FILTER_NAMESPACE, AUTO_FILTER_ID, new_id, encoded(af)),
        )
    if src_tables:
        geometry.check_objects_budget(book.db)
    return renamed
