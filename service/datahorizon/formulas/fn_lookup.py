# SPDX-License-Identifier: GPL-3.0-only
"""Classic and modern Excel lookup & reference functions (Phase 3B).

New functions (7): CHOOSE, HLOOKUP, INDIRECT, LOOKUP, OFFSET, VLOOKUP, XMATCH.
Full-parity upgrades (3, override=True): XLOOKUP, MATCH, INDEX.
"""

import math
import re

from ..temporal import Temporal, temporal_key
from .coercion import bounded_text, to_bool, to_int_trunc, to_number
from .errors import FormulaError, UNMAINTAINED_MESSAGE
from .evaluator import SCAN_ROWS
from .refs import (
    ADDRESS,
    COL_ADDRESS,
    MAX_COLS,
    MAX_ROWS,
    ROW_ADDRESS,
    ReferenceValue,
    column_number,
    coordinates,
)
from .registry import register_function


# ---------------------------------------------------------------------------
# Shared catalog fixtures
# ---------------------------------------------------------------------------

_LOOKUP_TABLE_EXAMPLE = [
    {"row": 1, "col": 2, "source": "00123", "kind": "text"},
    {"row": 2, "col": 2, "source": "00456", "kind": "text"},
    {"row": 1, "col": 3, "source": "Pen", "kind": "text"},
    {"row": 2, "col": 3, "source": "Book", "kind": "text"},
]

_HLOOKUP_EXAMPLE = [
    {"row": 1, "col": 2, "source": "A", "kind": "text"},
    {"row": 1, "col": 3, "source": "B", "kind": "text"},
    {"row": 2, "col": 2, "source": "10"},
    {"row": 2, "col": 3, "source": "20"},
]

_NUMERIC_VEC_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "20"},
    {"row": 3, "col": 2, "source": "30"},
    {"row": 1, "col": 3, "source": "Low", "kind": "text"},
    {"row": 2, "col": 3, "source": "Mid", "kind": "text"},
    {"row": 3, "col": 3, "source": "High", "kind": "text"},
]

_OFFSET_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "20"},
    {"row": 3, "col": 2, "source": "30"},
]

_INDIRECT_EXAMPLE = [
    {"row": 1, "col": 2, "source": "42"},
]


# ---------------------------------------------------------------------------
# Shared comparison, wildcard, and vector search helpers
# ---------------------------------------------------------------------------

_TYPE_RANK = {
    "number": 0,
    "calendar": 1,
    "time": 2,
    "text": 3,
    "boolean": 4,
    "blank": 5,
}

_R1C1_CELL = re.compile(r"^[Rr](?:(\[[+-]?\d+\])|([1-9]\d*))?[Cc](?:(\[[+-]?\d+\])|([1-9]\d*))?\Z")
_R1C1_ROW = re.compile(r"^[Rr](?:(\[[+-]?\d+\])|([1-9]\d*))?\Z")
_R1C1_COL = re.compile(r"^[Cc](?:(\[[+-]?\d+\])|([1-9]\d*))?\Z")
_UNQUOTED_SHEET_INVALID = re.compile(r"[\s'\[\]:!]")


def _is_missing(node) -> bool:
    return node == ("missing",)


def _scalar_or_blank(calc, node, sheet):
    if _is_missing(node):
        return None
    return calc.scalar_value(node, sheet)


def _finalize_lookup_value(value):
    if isinstance(value, str):
        value = bounded_text(value)
    return 0 if value is None else value


def _lookup_key(calc, value):
    if isinstance(value, Temporal):
        return temporal_key(value)
    if isinstance(value, list):
        raise FormulaError("#VALUE!", "Lookup value must be scalar")
    if value is None:
        return "blank", None
    if type(value) is bool:
        return "boolean", value
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Lookup value must be finite")
        return "number", 0.0 if value == 0 else float(value)
    if type(value) is str:
        calc.text_work(value)
        return "text", value.casefold()
    raise FormulaError("#VALUE!", "Lookup value must be scalar")


def _approx_target_key(calc, value):
    """Target comparison key for approximate lookups: blank lookup_value coerces to 0."""
    if value is None:
        return "number", 0.0
    return _lookup_key(calc, value)


def _compile_wildcard(pattern_text: str):
    """Compile an Excel wildcard string into (tokens, has_wildcards, unescaped_literal)."""
    folded = pattern_text.casefold()
    tokens = []
    has_wildcards = False
    i = 0
    n = len(folded)
    while i < n:
        ch = folded[i]
        if ch == "~" and i + 1 < n and folded[i + 1] in "*?~":
            i += 1
            tokens.append(("literal", folded[i]))
        elif ch in "*?":
            tokens.append((ch, ""))
            has_wildcards = True
        else:
            tokens.append(("literal", ch))
        i += 1
    literal = None if has_wildcards else "".join(ch for _, ch in tokens)
    return tokens, has_wildcards, literal


def _wildcard_fullmatch(tokens, text: str, calc) -> bool:
    p = 0
    t = 0
    star = -1
    retry = 0
    steps = 0
    plen = len(tokens)
    tlen = len(text)
    while t < tlen:
        steps += 1
        if steps % 64 == 1:
            calc.check()
        if p < plen and (tokens[p][0] == "?" or tokens[p] == ("literal", text[t])):
            p += 1
            t += 1
        elif p < plen and tokens[p][0] == "*":
            star = p
            p += 1
            retry = t
        elif star >= 0:
            retry += 1
            t = retry
            p = star + 1
        else:
            return False
    while p < plen and tokens[p][0] == "*":
        p += 1
    return p == plen


def _vec_len(scope) -> int:
    _, r1, c1, r2, c2 = scope
    return (c2 - c1 + 1) if r1 == r2 else (r2 - r1 + 1)


def _vec_coord(scope, idx: int) -> tuple[str, int, int]:
    target, r1, c1, r2, _ = scope
    if r1 == r2:
        return target, r1, c1 + idx
    return target, r1 + idx, c1


def _decode_scanned_cell(calc, target, row, col, stored):
    calc.charge(1)
    item = calc.decode(stored)
    if item["kind"] == "formula":
        value = calc.result((target, row, col))
    elif item["kind"] == "unmaintained":
        value = FormulaError("#REF!", UNMAINTAINED_MESSAGE)
    elif item["kind"] in ("blank", "null") and (target, row, col) in calc.spilled_cells:
        value = calc.spilled_cells[(target, row, col)][1]
    else:
        value = item["value"]
    if isinstance(value, FormulaError):
        raise value
    return value


def _iter_vector_forward(calc, scope):
    target, r1, c1, r2, _ = scope
    is_row = r1 == r2
    for row, col, val in calc.stored(scope):
        yield (col - c1 if is_row else row - r1), val


def _merge_reverse_band(calc, target, band_items, spill_items, *, is_row: bool, r1: int, c1: int):
    bi = len(band_items) - 1
    si = len(spill_items) - 1
    seen = 0
    while bi >= 0 or si >= 0:
        seen += 1
        if seen % 256 == 0:
            calc.check()
        if bi >= 0 and (
            si < 0 or (band_items[bi][0], band_items[bi][1]) >= (spill_items[si][0], spill_items[si][1])
        ):
            row, col, stored = band_items[bi]
            bi -= 1
            if si >= 0 and (spill_items[si][0], spill_items[si][1]) == (row, col):
                si -= 1
            yield (col - c1 if is_row else row - r1), _decode_scanned_cell(calc, target, row, col, stored)
        else:
            sr, sc, sval = spill_items[si]
            si -= 1
            calc.charge(1)
            if isinstance(sval, FormulaError):
                raise sval
            yield (sc - c1 if is_row else sr - r1), sval


def _iter_vector_reverse(calc, scope):
    target, r1, c1, r2, c2 = scope
    if calc.fixed_arrays:
        calc.prepare_fixed_in(scope)
    is_row = r1 == r2
    length = (c2 - c1 + 1) if is_row else (r2 - r1 + 1)
    if calc.scan is None:
        for step, idx in enumerate(range(length - 1, -1, -1)):
            if step % 64 == 0:
                calc.check()
            row = r1 if is_row else r1 + idx
            col = c1 + idx if is_row else c1
            yield idx, calc.cell(target, row, col)
        return
    if is_row:
        calc.check()
        band_items = list(calc.scan(target, r1, c1, r1, c2))
        spill_items = calc._spilled_in_rect(target, r1, c1, r1, c2) if calc.spills else []
        yield from _merge_reverse_band(calc, target, band_items, spill_items, is_row=True, r1=r1, c1=c1)
        return
    band_end = r2
    while band_end >= r1:
        calc.check()
        band_start = max(r1, band_end - SCAN_ROWS + 1)
        band_items = list(calc.scan(target, band_start, c1, band_end, c2))
        spill_items = calc._spilled_in_rect(target, band_start, c1, band_end, c2) if calc.spills else []
        yield from _merge_reverse_band(calc, target, band_items, spill_items, is_row=False, r1=r1, c1=c1)
        band_end = band_start - 1


def _aligned_exact_or_wildcard_search(calc, lookup_val, scope, *, allow_wildcards: bool, returns=None):
    """Forward exact or wildcard search streaming via calc.aligned(..., bands=True).

    When ``returns`` is provided (same shape as ``scope``), returns ``(index, return_val)``
    decoding the matched return cell from the aligned scan without extra point reads.
    Otherwise returns ``index`` (int) or ``None``.
    """
    scopes = [scope, returns] if returns is not None else [scope]
    if allow_wildcards and type(lookup_val) is str:
        calc.text_work(lookup_val)
        tokens, has_wc, literal = _compile_wildcard(lookup_val)
        for index, values in calc.aligned(scopes, bands=True):
            if values is None:
                continue
            val = calc.taken(values[0])
            if type(val) is str:
                calc.text_work(val)
                folded = val.casefold()
                if has_wc:
                    if _wildcard_fullmatch(tokens, folded, calc):
                        return (index, calc.taken(values[1])) if returns is not None else index
                elif folded == literal:
                    return (index, calc.taken(values[1])) if returns is not None else index
        return None

    key = _lookup_key(calc, lookup_val)
    is_blank = key == ("blank", None)
    expected = 0
    for index, values in calc.aligned(scopes, bands=True):
        if is_blank and index > expected:
            return (expected, None) if returns is not None else expected
        if values is None:
            continue
        expected = index + 1
        val = calc.taken(values[0])
        if _lookup_key(calc, val) == key:
            return (index, calc.taken(values[1])) if returns is not None else index
    length = _vec_len(scope)
    if is_blank and expected < length:
        return (expected, None) if returns is not None else expected
    return None


def _exact_or_wildcard_search(calc, lookup_val, scope, *, allow_wildcards: bool, reverse: bool = False) -> int | None:
    if not reverse:
        return _aligned_exact_or_wildcard_search(calc, lookup_val, scope, allow_wildcards=allow_wildcards)
    if allow_wildcards and type(lookup_val) is str:
        calc.text_work(lookup_val)
        tokens, has_wc, literal = _compile_wildcard(lookup_val)
        for idx, val in _iter_vector_reverse(calc, scope):
            if type(val) is str:
                calc.text_work(val)
                folded = val.casefold()
                if has_wc:
                    if _wildcard_fullmatch(tokens, folded, calc):
                        return idx
                elif folded == literal:
                    return idx
        return None

    key = _lookup_key(calc, lookup_val)
    is_blank = key == ("blank", None)
    length = _vec_len(scope)
    expected = length - 1
    for idx, val in _iter_vector_reverse(calc, scope):
        if is_blank and idx < expected:
            return expected
        expected = idx - 1
        if _lookup_key(calc, val) == key:
            return idx
    if is_blank and expected >= 0:
        return expected
    return None


def _classic_approx_search(calc, lookup_val, scope, *, descending: bool = False) -> int | None:
    """Sorted approximate search for VLOOKUP/HLOOKUP/LOOKUP/MATCH (last same-type bound)."""
    t_kind, t_val = _approx_target_key(calc, lookup_val)
    best_idx = None
    for idx, val in _iter_vector_forward(calc, scope):
        if val is None:
            continue
        v_kind, v_val = _lookup_key(calc, val)
        if v_kind != t_kind:
            continue
        if not descending:
            if v_val <= t_val:
                best_idx = idx
            else:
                break
        else:
            if v_val >= t_val:
                best_idx = idx
            else:
                break
    return best_idx


def _x_linear_approx_search(calc, lookup_val, scope, *, match_mode: int, reverse: bool = False) -> int | None:
    """Unsorted linear search for XLOOKUP/XMATCH match_mode -1 (<=) or 1 (>=)."""
    t_kind, t_val = _approx_target_key(calc, lookup_val)
    best_idx = None
    best_val = None
    iterator = _iter_vector_reverse(calc, scope) if reverse else _iter_vector_forward(calc, scope)
    for idx, val in iterator:
        if val is None:
            continue
        v_kind, v_val = _lookup_key(calc, val)
        if v_kind != t_kind:
            continue
        if v_val == t_val:
            return idx
        if match_mode == -1:
            if v_val < t_val and (best_val is None or v_val > best_val):
                best_val = v_val
                best_idx = idx
        else:
            if v_val > t_val and (best_val is None or v_val < best_val):
                best_val = v_val
                best_idx = idx
    return best_idx


def _x_binary_search(calc, lookup_val, scope, *, match_mode: int, descending: bool = False) -> int | None:
    """O(log N) binary search for XLOOKUP/XMATCH search_mode 2 (asc) and -2 (desc)."""
    if match_mode == 0:
        t_kind, t_val = _lookup_key(calc, lookup_val)
    else:
        t_kind, t_val = _approx_target_key(calc, lookup_val)
    t_rank = _TYPE_RANK[t_kind]
    length = _vec_len(scope)
    lo, hi = 0, length - 1
    best_idx = None

    while lo <= hi:
        calc.check()
        mid = (lo + hi) // 2
        val = calc.cell(*_vec_coord(scope, mid))
        if t_kind == "blank":
            if val is None:
                return mid
            # Blanks always sort last in both ascending and descending order.
            lo = mid + 1
            continue
        if val is None:
            # Blanks always sort last in both ascending and descending order.
            hi = mid - 1
            continue
        v_kind, v_val = _lookup_key(calc, val)
        if v_kind == t_kind:
            if v_val == t_val:
                return mid
            if not descending:
                if v_val < t_val:
                    if match_mode == -1:
                        best_idx = mid
                    lo = mid + 1
                else:
                    if match_mode == 1:
                        best_idx = mid
                    hi = mid - 1
            else:
                if v_val > t_val:
                    if match_mode == 1:
                        best_idx = mid
                    lo = mid + 1
                else:
                    if match_mode == -1:
                        best_idx = mid
                    hi = mid - 1
        else:
            v_rank = _TYPE_RANK[v_kind]
            if not descending:
                if v_rank < t_rank:
                    lo = mid + 1
                else:
                    hi = mid - 1
            else:
                if v_rank > t_rank:
                    lo = mid + 1
                else:
                    hi = mid - 1
    return best_idx


def _x_search(calc, lookup_val, scope, match_mode: int, search_mode: int) -> int | None:
    if search_mode in (2, -2):
        return _x_binary_search(calc, lookup_val, scope, match_mode=match_mode, descending=(search_mode == -2))
    reverse = search_mode == -1
    if match_mode in (0, 2):
        return _exact_or_wildcard_search(calc, lookup_val, scope, allow_wildcards=(match_mode == 2), reverse=reverse)
    return _x_linear_approx_search(calc, lookup_val, scope, match_mode=match_mode, reverse=reverse)


def _parse_x_modes(calc, args, sheet, match_idx: int, search_idx: int) -> tuple[int, int]:
    match_mode = 0
    if len(args) > match_idx and not _is_missing(args[match_idx]):
        raw = to_number(calc.scalar_value(args[match_idx], sheet))
        match_mode = math.trunc(raw)
        if match_mode not in (-1, 0, 1, 2):
            raise FormulaError("#VALUE!", "match_mode must be -1, 0, 1, or 2")
    search_mode = 1
    if len(args) > search_idx and not _is_missing(args[search_idx]):
        raw = to_number(calc.scalar_value(args[search_idx], sheet))
        search_mode = math.trunc(raw)
        if search_mode not in (-2, -1, 1, 2):
            raise FormulaError("#VALUE!", "search_mode must be -2, -1, 1, or 2")
    if match_mode == 2 and search_mode in (2, -2):
        raise FormulaError("#VALUE!", "Wildcard match_mode 2 cannot be combined with binary search_mode")
    return match_mode, search_mode


# ---------------------------------------------------------------------------
# INDIRECT parsing helpers
# ---------------------------------------------------------------------------

def _split_indirect_sheet(text: str) -> tuple[str | None, str]:
    """Split optional leading sheet prefix from an INDIRECT reference string."""
    if not text:
        raise FormulaError("#REF!", "INDIRECT reference text is empty")
    if text.startswith("'"):
        i = 1
        chars = []
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                if i + 1 < n and text[i + 1] == "!":
                    sheet_name = "".join(chars)
                    if not sheet_name:
                        raise FormulaError("#REF!", "Empty quoted sheet name")
                    return sheet_name, text[i + 2 :]
                raise FormulaError("#REF!", "Invalid quoted sheet prefix in INDIRECT")
            chars.append(ch)
            i += 1
        raise FormulaError("#REF!", "Unterminated quoted sheet prefix in INDIRECT")
    bang = text.find("!")
    colon = text.find(":")
    if bang != -1 and (colon == -1 or bang < colon):
        sheet_name = text[:bang]
        if not sheet_name or _UNQUOTED_SHEET_INVALID.search(sheet_name):
            raise FormulaError("#REF!", "Invalid sheet prefix in INDIRECT")
        return sheet_name, text[bang + 1 :]
    return None, text


def _parse_a1_endpoint(body: str) -> tuple[str, int | None, int | None]:
    if ADDRESS.fullmatch(body):
        r, c = coordinates(body)
        return "cell", r, c
    col_match = COL_ADDRESS.fullmatch(body)
    if col_match:
        return "column", None, column_number(col_match[2])
    row_match = ROW_ADDRESS.fullmatch(body)
    if row_match:
        if len(row_match[2]) > len(str(MAX_ROWS)):
            raise FormulaError("#REF!", "Address exceeds the supported grid")
        row = int(row_match[2])
        if not 1 <= row <= MAX_ROWS:
            raise FormulaError("#REF!", "Address exceeds the supported grid")
        return "row", row, None
    raise FormulaError("#REF!", "Invalid A1 reference in INDIRECT")


def _resolve_r1c1_axis(rel_tok: str | None, abs_tok: str | None, current: int | None, maximum: int) -> int:
    if abs_tok is not None:
        if len(abs_tok) > 10:
            raise FormulaError("#REF!", "R1C1 coordinate exceeds the supported grid")
        val = int(abs_tok)
    elif rel_tok is not None:
        if current is None:
            raise FormulaError("#REF!", "Relative R1C1 reference requires current cell context")
        inner = rel_tok[1:-1]
        if len(inner) > 11:
            raise FormulaError("#REF!", "R1C1 offset exceeds the supported grid")
        val = current + int(inner)
    else:
        if current is None:
            raise FormulaError("#REF!", "Relative R1C1 reference requires current cell context")
        val = current
    if not 1 <= val <= maximum:
        raise FormulaError("#REF!", "R1C1 reference is outside the grid")
    return val


def _parse_r1c1_endpoint(body: str, cur_row: int | None, cur_col: int | None) -> tuple[str, int | None, int | None]:
    m = _R1C1_CELL.fullmatch(body)
    if m:
        row = _resolve_r1c1_axis(m[1], m[2], cur_row, MAX_ROWS)
        col = _resolve_r1c1_axis(m[3], m[4], cur_col, MAX_COLS)
        return "cell", row, col
    m = _R1C1_ROW.fullmatch(body)
    if m:
        row = _resolve_r1c1_axis(m[1], m[2], cur_row, MAX_ROWS)
        return "row", row, None
    m = _R1C1_COL.fullmatch(body)
    if m:
        col = _resolve_r1c1_axis(m[1], m[2], cur_col, MAX_COLS)
        return "column", None, col
    raise FormulaError("#REF!", "Invalid R1C1 reference in INDIRECT")


def _parse_indirect_ref(calc, text: str, a1: bool, sheet: str) -> ReferenceValue:
    if not text or text != text.strip():
        raise FormulaError("#REF!", "Invalid reference text in INDIRECT")
    sheet1, body = _split_indirect_sheet(text)
    if not body:
        raise FormulaError("#REF!", "Missing reference body in INDIRECT")
    target = calc.resolve_sheet(sheet1) if sheet1 is not None else sheet
    cur_row = calc.current_cell[1] if calc.current_cell is not None else None
    cur_col = calc.current_cell[2] if calc.current_cell is not None else None

    if ":" not in body:
        if a1:
            kind, r, c = _parse_a1_endpoint(body)
            if kind != "cell":
                raise FormulaError("#REF!", "Standalone row or column reference requires a range")
            return ReferenceValue(((target, r, c, r, c),))
        kind, r, c = _parse_r1c1_endpoint(body, cur_row, cur_col)
        if kind == "cell":
            return ReferenceValue(((target, r, c, r, c),))
        if kind == "row":
            return ReferenceValue(((target, r, 1, r, MAX_COLS),))
        return ReferenceValue(((target, 1, c, MAX_ROWS, c),))

    left_raw, right_raw = body.split(":", 1)
    if not left_raw or not right_raw:
        raise FormulaError("#REF!", "Incomplete range in INDIRECT")
    sheet2, right_body = _split_indirect_sheet(right_raw)
    if sheet2 is not None:
        target2 = calc.resolve_sheet(sheet2)
        if target2 != target:
            raise FormulaError("#REF!", "INDIRECT ranges cannot span different sheets")
    if ":" in right_body:
        raise FormulaError("#REF!", "Invalid range syntax in INDIRECT")

    if a1:
        k1, r1, c1 = _parse_a1_endpoint(left_raw)
        k2, r2, c2 = _parse_a1_endpoint(right_body)
    else:
        k1, r1, c1 = _parse_r1c1_endpoint(left_raw, cur_row, cur_col)
        k2, r2, c2 = _parse_r1c1_endpoint(right_body, cur_row, cur_col)

    if k1 != k2:
        raise FormulaError("#REF!", "Range endpoints must have matching reference kinds")
    if k1 == "cell":
        ra, rb = sorted((r1, r2))
        ca, cb = sorted((c1, c2))
    elif k1 == "column":
        ra, rb = 1, MAX_ROWS
        ca, cb = sorted((c1, c2))
    else:
        ra, rb = sorted((r1, r2))
        ca, cb = 1, MAX_COLS
    return ReferenceValue(((target, ra, ca, rb, cb),))


# ---------------------------------------------------------------------------
# New Lookup & Reference Functions (7)
# ---------------------------------------------------------------------------

@register_function(
    "VLOOKUP",
    min_args=3,
    max_args=4,
    signature="VLOOKUP(lookup_value, table_array, col_index_num[, range_lookup])",
    summary="Search the first column of a table and return a value from the same row.",
    rules=(
        "3–4 arguments. col_index_num truncates toward zero; <1 is #VALUE!, >table width is #REF!. "
        "range_lookup defaults to TRUE (ascending approximate match returning the last same-type entry <= lookup_value, "
        "#N/A if all same-type entries exceed it). FALSE performs case-insensitive exact forward match supporting *, ?, ~ "
        "wildcards on Text; numbers, Booleans and Text remain distinct. Errors before match propagate; only the matched "
        "return cell is read; blank returns become 0."
    ),
    category="Lookup",
    example=('=VLOOKUP("00456",B1:C2,2,FALSE)', "Book", _LOOKUP_TABLE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_vlookup(calc, args, sheet):
    lookup_val = _scalar_or_blank(calc, args[0], sheet)
    target, r1, c1, r2, c2 = calc.range_geometry(args[1], sheet)
    width = c2 - c1 + 1
    col_num = math.trunc(to_number(calc.scalar_value(args[2], sheet)))
    if col_num < 1:
        raise FormulaError("#VALUE!", "VLOOKUP col_index_num must be at least 1")
    if col_num > width:
        raise FormulaError("#REF!", "VLOOKUP col_index_num exceeds table width")
    range_lookup = True
    if len(args) == 4 and not _is_missing(args[3]):
        range_lookup = to_bool(calc.scalar_value(args[3], sheet))

    col_scope = (target, r1, c1, r2, c1)
    if range_lookup:
        match_idx = _classic_approx_search(calc, lookup_val, col_scope, descending=False)
    else:
        match_idx = _exact_or_wildcard_search(calc, lookup_val, col_scope, allow_wildcards=True, reverse=False)
    if match_idx is None:
        raise FormulaError("#N/A", "Lookup value was not found")
    return _finalize_lookup_value(calc.cell(target, r1 + match_idx, c1 + col_num - 1))


@register_function(
    "HLOOKUP",
    min_args=3,
    max_args=4,
    signature="HLOOKUP(lookup_value, table_array, row_index_num[, range_lookup])",
    summary="Search the top row of a table and return a value from the same column.",
    rules=(
        "3–4 arguments. row_index_num truncates toward zero; <1 is #VALUE!, >table height is #REF!. "
        "range_lookup defaults to TRUE (ascending approximate match returning the last same-type entry <= lookup_value, "
        "#N/A if all same-type entries exceed it). FALSE performs case-insensitive exact forward match supporting *, ?, ~ "
        "wildcards on Text; numbers, Booleans and Text remain distinct. Errors before match propagate; only the matched "
        "return cell is read; blank returns become 0."
    ),
    category="Lookup",
    example=('=HLOOKUP("B",B1:C2,2,FALSE)', 20, _HLOOKUP_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_hlookup(calc, args, sheet):
    lookup_val = _scalar_or_blank(calc, args[0], sheet)
    target, r1, c1, r2, c2 = calc.range_geometry(args[1], sheet)
    height = r2 - r1 + 1
    row_num = math.trunc(to_number(calc.scalar_value(args[2], sheet)))
    if row_num < 1:
        raise FormulaError("#VALUE!", "HLOOKUP row_index_num must be at least 1")
    if row_num > height:
        raise FormulaError("#REF!", "HLOOKUP row_index_num exceeds table height")
    range_lookup = True
    if len(args) == 4 and not _is_missing(args[3]):
        range_lookup = to_bool(calc.scalar_value(args[3], sheet))

    row_scope = (target, r1, c1, r1, c2)
    if range_lookup:
        match_idx = _classic_approx_search(calc, lookup_val, row_scope, descending=False)
    else:
        match_idx = _exact_or_wildcard_search(calc, lookup_val, row_scope, allow_wildcards=True, reverse=False)
    if match_idx is None:
        raise FormulaError("#N/A", "Lookup value was not found")
    return _finalize_lookup_value(calc.cell(target, r1 + row_num - 1, c1 + match_idx))


@register_function(
    "LOOKUP",
    min_args=2,
    max_args=3,
    signature="LOOKUP(lookup_value, lookup_vector[, result_vector])",
    summary="Perform an ascending approximate lookup in vector or array form.",
    rules=(
        "2–3 arguments. Vector form searches a 1D lookup_vector and returns the corresponding element from a "
        "same-length 1D result_vector. Array form searches the first row when width > height (returning from the last row), "
        "otherwise the first column (returning from the last column). Matches the largest same-type entry <= lookup_value; "
        "#N/A if none exists. Blank returns become 0."
    ),
    category="Lookup",
    example=("=LOOKUP(25,B1:B3,C1:C3)", "Mid", _NUMERIC_VEC_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_lookup(calc, args, sheet):
    lookup_val = _scalar_or_blank(calc, args[0], sheet)
    if len(args) == 3 and not _is_missing(args[2]):
        l_scope = calc.range_geometry(args[1], sheet)
        r_scope = calc.range_geometry(args[2], sheet)
        lh, lw = l_scope[3] - l_scope[1] + 1, l_scope[4] - l_scope[2] + 1
        rh, rw = r_scope[3] - r_scope[1] + 1, r_scope[4] - r_scope[2] + 1
        if min(lh, lw) != 1 or min(rh, rw) != 1:
            raise FormulaError("#VALUE!", "LOOKUP vector form requires 1D ranges")
        if max(lh, lw) != max(rh, rw):
            raise FormulaError("#VALUE!", "LOOKUP vectors must have matching lengths")
        match_idx = _classic_approx_search(calc, lookup_val, l_scope, descending=False)
        if match_idx is None:
            raise FormulaError("#N/A", "Lookup value was not found")
        return _finalize_lookup_value(calc.cell(*_vec_coord(r_scope, match_idx)))

    target, r1, c1, r2, c2 = calc.range_geometry(args[1], sheet)
    height = r2 - r1 + 1
    width = c2 - c1 + 1
    if width > height:
        search_scope = (target, r1, c1, r1, c2)
        match_idx = _classic_approx_search(calc, lookup_val, search_scope, descending=False)
        if match_idx is None:
            raise FormulaError("#N/A", "Lookup value was not found")
        return _finalize_lookup_value(calc.cell(target, r2, c1 + match_idx))
    search_scope = (target, r1, c1, r2, c1)
    match_idx = _classic_approx_search(calc, lookup_val, search_scope, descending=False)
    if match_idx is None:
        raise FormulaError("#N/A", "Lookup value was not found")
    return _finalize_lookup_value(calc.cell(target, r1 + match_idx, c2))


@register_function(
    "OFFSET",
    min_args=3,
    max_args=5,
    signature="OFFSET(reference, rows, cols[, height[, width]])",
    summary="Return a reference offset and optionally resized from a starting reference.",
    rules=(
        "3–5 arguments. Volatile with dynamic precedents. reference must be a single contiguous area. "
        "rows, cols, height and width truncate toward zero. height/width default to reference dimensions; <=0 is #VALUE!. "
        "Shifting outside the supported grid is #REF!. Returns a ReferenceValue usable in ranges and range-aware functions."
    ),
    category="Lookup",
    example=("=OFFSET(B1,1,0)", 20, _OFFSET_EXAMPLE),
    volatile=True,
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_offset(calc, args, sheet):
    areas = calc.resolve_areas(args[0], sheet)
    if len(areas) != 1:
        raise FormulaError("#VALUE!", "OFFSET requires a single contiguous reference")
    target, r1, c1, r2, c2 = areas[0]
    row_off = 0 if _is_missing(args[1]) else to_int_trunc(calc.scalar_value(args[1], sheet))
    col_off = 0 if _is_missing(args[2]) else to_int_trunc(calc.scalar_value(args[2], sheet))
    height = r2 - r1 + 1
    width = c2 - c1 + 1
    if len(args) >= 4 and not _is_missing(args[3]):
        height = to_int_trunc(calc.scalar_value(args[3], sheet))
        if height <= 0:
            raise FormulaError("#VALUE!", "OFFSET height must be positive")
    if len(args) >= 5 and not _is_missing(args[4]):
        width = to_int_trunc(calc.scalar_value(args[4], sheet))
        if width <= 0:
            raise FormulaError("#VALUE!", "OFFSET width must be positive")
    nr1 = r1 + row_off
    nc1 = c1 + col_off
    nr2 = nr1 + height - 1
    nc2 = nc1 + width - 1
    if not (1 <= nr1 <= nr2 <= MAX_ROWS and 1 <= nc1 <= nc2 <= MAX_COLS):
        raise FormulaError("#REF!", "OFFSET reference is outside the supported grid")
    return ReferenceValue(((target, nr1, nc1, nr2, nc2),))


@register_function(
    "INDIRECT",
    min_args=1,
    max_args=2,
    signature="INDIRECT(ref_text[, a1])",
    summary="Resolve a text reference string in A1 or R1C1 notation into a live reference.",
    rules=(
        "1–2 arguments. Volatile with dynamic precedents. Parses A1 (a1=TRUE, default) or R1C1 (a1=FALSE, relative to "
        "the evaluating cell) cell, range, whole-row/column, and optional single-sheet references. Invalid reference text "
        "or unknown sheet names return #REF!. Returns a ReferenceValue."
    ),
    category="Lookup",
    example=('=INDIRECT("B1")', 42, _INDIRECT_EXAMPLE),
    volatile=True,
    dynamic_precedents=True,
    takes_refs=False,
    array_lifting=False,
)
def fn_indirect(calc, args, sheet):
    raw_ref = _scalar_or_blank(calc, args[0], sheet)
    if type(raw_ref) is not str:
        raise FormulaError("#REF!", "INDIRECT requires a valid reference text string")
    calc.text_work(raw_ref)
    a1 = True
    if len(args) == 2 and not _is_missing(args[1]):
        a1 = to_bool(calc.scalar_value(args[1], sheet))
    return _parse_indirect_ref(calc, raw_ref, a1, sheet)


@register_function(
    "CHOOSE",
    min_args=2,
    max_args=255,
    signature="CHOOSE(index_num, value1[, value2, …])",
    summary="Lazily select one value or reference from a list by 1-based index.",
    rules=(
        "2–255 arguments. index_num truncates toward zero and must be between 1 and the number of choices (#VALUE! otherwise). "
        "Only the selected branch is evaluated. Reference/range arguments preserve ReferenceValue so CHOOSE works inside "
        "range-aware functions and the : range operator."
    ),
    category="Lookup",
    example=('=CHOOSE(2,"Red","Green","Blue")', "Green"),
    takes_refs=True,
    array_lifting=False,
)
def fn_choose(calc, args, sheet):
    idx = math.trunc(to_number(calc.scalar_value(args[0], sheet)))
    choices = args[1:]
    if not 1 <= idx <= len(choices):
        raise FormulaError("#VALUE!", "CHOOSE index_num is out of range")
    selected = choices[idx - 1]
    if _is_missing(selected):
        return 0
    if selected[0] in ("ref", "range", "union", "intersect"):
        return ReferenceValue(calc.resolve_areas(selected, sheet))
    return calc.evaluate(selected, sheet)


@register_function(
    "XMATCH",
    min_args=2,
    max_args=4,
    signature="XMATCH(lookup_value, lookup_array[, match_mode[, search_mode]])",
    summary="Return the 1-based relative position of an item in a 1D range.",
    rules=(
        "2–4 arguments; lookup_array must be a single row or column. match_mode: 0 exact (default), -1 exact or next smaller, "
        "1 exact or next larger, 2 wildcard (*, ?, ~). search_mode: 1 first-to-last (default), -1 last-to-first, "
        "2 ascending binary search, -2 descending binary search. Wildcard mode 2 cannot be combined with binary search (#VALUE!). "
        "Missing match is #N/A."
    ),
    category="Lookup",
    example=("=XMATCH(25,B1:B3,1)", 3, _NUMERIC_VEC_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.XMATCH",
    xlfn="_xlfn.",
)
def fn_xmatch(calc, args, sheet):
    lookup_val = _scalar_or_blank(calc, args[0], sheet)
    scope = calc.range_geometry(args[1], sheet)
    if scope[1] != scope[3] and scope[2] != scope[4]:
        raise FormulaError("#VALUE!", "XMATCH requires a single row or column")
    match_mode, search_mode = _parse_x_modes(calc, args, sheet, 2, 3)
    match_idx = _x_search(calc, lookup_val, scope, match_mode, search_mode)
    if match_idx is None:
        raise FormulaError("#N/A", "Lookup value was not found")
    return match_idx + 1


# ---------------------------------------------------------------------------
# Full-Parity Upgrades (3, override=True)
# ---------------------------------------------------------------------------

@register_function(
    "XLOOKUP",
    min_args=3,
    max_args=6,
    signature="XLOOKUP(lookup_value, lookup_array, return_array[, if_not_found[, match_mode[, search_mode]]])",
    summary="Search a 1D range and return the corresponding value from an aligned range.",
    rules=(
        "3–6 arguments; same-shaped 1D lookup and return vectors. Supports omitted optional arguments, lazy if_not_found "
        "fallback (#N/A when omitted), match_mode (0 exact, -1 exact or next smaller, 1 exact or next larger, 2 wildcard), "
        "and search_mode (1 forward, -1 reverse, 2 ascending binary, -2 descending binary). Wildcard mode 2 cannot be "
        "combined with binary search (#VALUE!). Numbers, Booleans, Text and blank stay distinct; blank return/fallback "
        "becomes 0 while empty Text remains Text."
    ),
    category="Lookup",
    example=('=XLOOKUP("00123",B1:B2,C1:C2)', "Pen", _LOOKUP_TABLE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.XLOOKUP",
    xlfn="_xlfn.",
    override=True,
)
def fn_xlookup(calc, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Lookup value must be scalar")
    match_mode, search_mode = _parse_x_modes(calc, args, sheet, 4, 5)
    lookup = calc.range_geometry(args[1], sheet)
    returns = calc.range_geometry(args[2], sheet)
    shape = (lookup[3] - lookup[1] + 1, lookup[4] - lookup[2] + 1)
    if min(shape) != 1 or shape != (returns[3] - returns[1] + 1, returns[4] - returns[2] + 1):
        raise FormulaError("#VALUE!", "Lookup/return ranges must be same-shaped vectors")
    lookup_val = _scalar_or_blank(calc, args[0], sheet)
    if search_mode == 1 and match_mode in (0, 2):
        found = _aligned_exact_or_wildcard_search(
            calc, lookup_val, lookup, allow_wildcards=(match_mode == 2), returns=returns
        )
        if found is not None:
            return _finalize_lookup_value(found[1])
    else:
        match_idx = _x_search(calc, lookup_val, lookup, match_mode, search_mode)
        if match_idx is not None:
            return _finalize_lookup_value(calc.cell(*_vec_coord(returns, match_idx)))
    if len(args) >= 4 and not _is_missing(args[3]):
        if args[3][0] in ("range", "union"):
            raise FormulaError("#VALUE!", "Lookup fallback must be scalar")
        value = calc.deref_scalar(calc.evaluate(args[3], sheet))
        if isinstance(value, list):
            raise FormulaError("#VALUE!", "Lookup fallback must be scalar")
        return _finalize_lookup_value(value)
    raise FormulaError("#N/A", "Lookup value was not found")


@register_function(
    "MATCH",
    min_args=2,
    max_args=3,
    signature="MATCH(lookup_value, lookup_array[, match_type])",
    summary="Return the 1-based position of a matching entry in a single row or column.",
    rules=(
        "2–3 arguments; lookup_array must be 1D. match_type defaults to 1 (ascending approximate: largest same-type <= key). "
        "0 performs exact forward match with case-insensitive *, ?, ~ wildcard support on Text. "
        "-1 performs descending approximate match (smallest same-type >= key). Missing is #N/A."
    ),
    category="Lookup",
    example=('=MATCH("00123",B1:B2,0)', 1, _LOOKUP_TABLE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    override=True,
)
def fn_match(calc, args, sheet):
    lookup_val = _scalar_or_blank(calc, args[0], sheet)
    scope = calc.range_geometry(args[1], sheet)
    if scope[1] != scope[3] and scope[2] != scope[4]:
        raise FormulaError("#VALUE!", "MATCH requires a single row or column")
    if len(args) < 3 or _is_missing(args[2]):
        match_type = 1
    else:
        raw = to_number(calc.scalar_value(args[2], sheet))
        match_type = 0 if raw == 0 else (1 if raw > 0 else -1)

    if match_type == 0:
        match_idx = _exact_or_wildcard_search(calc, lookup_val, scope, allow_wildcards=True, reverse=False)
    elif match_type > 0:
        match_idx = _classic_approx_search(calc, lookup_val, scope, descending=False)
    else:
        match_idx = _classic_approx_search(calc, lookup_val, scope, descending=True)

    if match_idx is None:
        raise FormulaError("#N/A", "Lookup value was not found")
    return match_idx + 1


def _index_coord(calc, node, sheet, *, minimum: int) -> int:
    value = math.trunc(to_number(calc.scalar_value(node, sheet)))
    if value < minimum:
        raise FormulaError("#VALUE!", f"INDEX coordinate must be at least {minimum}")
    return value


@register_function(
    "INDEX",
    min_args=2,
    max_args=4,
    signature="INDEX(reference, row_num[, col_num[, area_num]])",
    summary="Return a cell or row/column slice reference from one or more range areas.",
    rules=(
        "2–4 arguments. Supports multi-area unions via 1-based area_num (#REF! out of bounds, #VALUE! <1). "
        "row_num=0 or omitted selects the whole column; col_num=0 or omitted selects the whole row. "
        "Returns a ReferenceValue (single cell or slice) usable inside range-aware functions and the : range operator; "
        "single-cell references auto-dereference in scalar contexts. Negative indices are #VALUE!; out-of-bounds are #REF!."
    ),
    category="Lookup",
    example=("=INDEX(C1:C2,1)", "Pen", _LOOKUP_TABLE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    override=True,
)
def fn_index(calc, args, sheet):
    areas = calc.resolve_areas(args[0], sheet)
    if not areas:
        raise FormulaError("#REF!", "INDEX reference contains no areas")
    area_num = 1
    if len(args) >= 4 and not _is_missing(args[3]):
        area_num = _index_coord(calc, args[3], sheet, minimum=1)
        if area_num > len(areas):
            raise FormulaError("#REF!", "INDEX area_num exceeds number of areas")
    target, r1, c1, r2, c2 = areas[area_num - 1]
    height = r2 - r1 + 1
    width = c2 - c1 + 1

    row_missing = _is_missing(args[1])
    has_col = len(args) >= 3
    col_missing = (not has_col) or _is_missing(args[2])

    if not has_col:
        r = 0 if row_missing else _index_coord(calc, args[1], sheet, minimum=0)
        if r == 0:
            return ReferenceValue(((target, r1, c1, r2, c2),))
        if height == 1:
            if r > width:
                raise FormulaError("#REF!", "INDEX position exceeds its range")
            return ReferenceValue(((target, r1, c1 + r - 1, r1, c1 + r - 1),))
        if width == 1:
            if r > height:
                raise FormulaError("#REF!", "INDEX position exceeds its range")
            return ReferenceValue(((target, r1 + r - 1, c1, r1 + r - 1, c1),))
        if r > height:
            raise FormulaError("#REF!", "INDEX position exceeds its range")
        return ReferenceValue(((target, r1 + r - 1, c1, r1 + r - 1, c2),))

    r = 0 if row_missing else _index_coord(calc, args[1], sheet, minimum=0)
    c = 0 if col_missing else _index_coord(calc, args[2], sheet, minimum=0)

    if r == 0 and c == 0:
        return ReferenceValue(((target, r1, c1, r2, c2),))
    if r == 0:
        if c > width:
            raise FormulaError("#REF!", "INDEX column exceeds its range")
        return ReferenceValue(((target, r1, c1 + c - 1, r2, c1 + c - 1),))
    if c == 0:
        if r > height:
            raise FormulaError("#REF!", "INDEX row exceeds its range")
        return ReferenceValue(((target, r1 + r - 1, c1, r1 + r - 1, c2),))
    if r > height or c > width:
        raise FormulaError("#REF!", "INDEX position exceeds its range")
    return ReferenceValue(((target, r1 + r - 1, c1 + c - 1, r1 + r - 1, c1 + c - 1),))
