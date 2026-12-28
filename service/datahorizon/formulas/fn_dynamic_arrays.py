# SPDX-License-Identifier: GPL-3.0-only
"""Modern Excel Dynamic Array functions (19 functions) and array-spill upgrades (Phase 6B-2).

New functions (19):
  CHOOSECOLS, CHOOSEROWS, DROP, EXPAND, FILTER, HSTACK, RANDARRAY, SEQUENCE,
  SORT, SORTBY, TAKE, TEXTSPLIT, TOCOL, TOROW, TRIMRANGE, UNIQUE, VSTACK,
  WRAPCOLS, WRAPROWS.

Array-spill upgrades (override=True):
  XLOOKUP (2D return_array row/col spill + ArrayValue support),
  INDEX (ArrayValue indexing + 0-slice spill),
  REGEXEXTRACT (return_mode 1 all matches & return_mode 2 capture groups),
  FILTERXML (multi-node vertical ArrayValue spill).
"""

import math
import re
from typing import Any

from ..temporal import Temporal, temporal_key, to_serial
from .arrays import (
    MAX_SPILL_CELLS,
    ArrayValue,
    _scope_to_array,
    from_values_1d,
    to_array,
    value_to_array,
)
from .coercion import bounded_text, scalar_text, to_bool, to_number
from .errors import CELL_ERRORS, FormulaError
from .evaluator import RangeValue
from .fn_lookup import (
    _TYPE_RANK,
    _aligned_exact_or_wildcard_search,
    _approx_target_key,
    _compile_wildcard,
    _finalize_lookup_value,
    _index_coord,
    _lookup_key,
    _parse_x_modes,
    _vec_coord,
    _wildcard_fullmatch,
    _x_search,
)
from .fn_text_ext import _compile_regex, _optional_int
from .fn_web_addin import _coerce_xml_text_result
from .lambda_env import OMITTED, EtaFunctionValue, LambdaValue
from .refs import ReferenceValue
from .registry import register_function
from .xpath1 import XPathError, evaluate_xpath


# ---------------------------------------------------------------------------
# Shared catalog example fixtures (A1 is always reserved for the formula)
# ---------------------------------------------------------------------------

_GRID_3X3_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 1, "col": 4, "source": "3"},
    {"row": 2, "col": 2, "source": "4"},
    {"row": 2, "col": 3, "source": "5"},
    {"row": 2, "col": 4, "source": "6"},
    {"row": 3, "col": 2, "source": "7"},
    {"row": 3, "col": 3, "source": "8"},
    {"row": 3, "col": 4, "source": "9"},
]

_FILTER_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "25"},
    {"row": 3, "col": 2, "source": "15"},
    {"row": 1, "col": 3, "source": "1"},
    {"row": 2, "col": 3, "source": "0"},
    {"row": 3, "col": 3, "source": "1"},
]

_SORT_EXAMPLE = [
    {"row": 1, "col": 2, "source": "30"},
    {"row": 2, "col": 2, "source": "10"},
    {"row": 3, "col": 2, "source": "20"},
]

_SORTBY_EXAMPLE = [
    {"row": 1, "col": 2, "source": "Alpha", "kind": "text"},
    {"row": 2, "col": 2, "source": "Beta", "kind": "text"},
    {"row": 3, "col": 2, "source": "Gamma", "kind": "text"},
    {"row": 1, "col": 3, "source": "20"},
    {"row": 2, "col": 3, "source": "10"},
    {"row": 3, "col": 3, "source": "30"},
]

_UNIQUE_EXAMPLE = [
    {"row": 1, "col": 2, "source": "Apple", "kind": "text"},
    {"row": 2, "col": 2, "source": "apple", "kind": "text"},
    {"row": 3, "col": 2, "source": "Pear", "kind": "text"},
]

_TRIM_EXAMPLE = [
    {"row": 2, "col": 3, "source": "5"},
    {"row": 2, "col": 4, "source": "7"},
]

_XLOOKUP_EXAMPLE = [
    {"row": 1, "col": 2, "source": "00123", "kind": "text"},
    {"row": 2, "col": 2, "source": "00456", "kind": "text"},
    {"row": 1, "col": 3, "source": "Pen", "kind": "text"},
    {"row": 2, "col": 3, "source": "Book", "kind": "text"},
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _is_missing(node) -> bool:
    return node[0] == "missing"


def _eval_array_arg(calc, node, sheet: str, *, allow_callables: bool = False) -> ArrayValue:
    if _is_missing(node):
        raise FormulaError("#VALUE!", "Missing required array argument")
    arr = to_array(calc, node, sheet)
    for r_idx, row in enumerate(arr.rows):
        if r_idx % 64 == 0:
            calc.check()
        for elem in row:
            if elem is OMITTED:
                raise FormulaError("#VALUE!", "Omitted value cannot be used as an array element")
            if not allow_callables:
                if isinstance(elem, EtaFunctionValue):
                    raise FormulaError("#NAME?", f"Unknown name: {elem.name}")
                if isinstance(elem, LambdaValue):
                    raise FormulaError("#CALC!", "Lambda value cannot be an array element")
    return arr


def _scalar_arg(calc, node, sheet: str) -> Any:
    """Evaluate a scalar argument, unwrapping 1x1 ArrayValue and rejecting multi-cell arrays/ranges."""
    if _is_missing(node):
        raise FormulaError("#VALUE!", "Missing required argument")
    if node[0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Scalar argument required")
    val = calc.evaluate(node, sheet)
    if val is OMITTED:
        raise FormulaError("#VALUE!", "Missing required argument")
    if isinstance(val, ArrayValue):
        if not val.is_scalar:
            raise FormulaError("#VALUE!", "Scalar argument required")
        elem = val.rows[0][0]
        if isinstance(elem, FormulaError):
            raise elem
        return elem
    val = calc.deref_scalar(val)
    if isinstance(val, list):
        raise FormulaError("#VALUE!", "Scalar argument required")
    return val


def _scalar_arg_allow_error(calc, node, sheet: str) -> Any:
    """Evaluate a scalar argument (e.g. pad_with), preserving CELL_ERRORS as values."""
    if node[0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Scalar argument required")
    try:
        val = calc.evaluate(node, sheet)
        if isinstance(val, ArrayValue):
            if not val.is_scalar:
                raise FormulaError("#VALUE!", "Scalar argument required")
            val = val.rows[0][0]
            if isinstance(val, FormulaError):
                if val.code not in CELL_ERRORS:
                    raise val
                return val
        else:
            val = calc.deref_scalar(val)
            if isinstance(val, list):
                raise FormulaError("#VALUE!", "Scalar argument required")
    except FormulaError as err:
        if err.code not in CELL_ERRORS:
            raise
        return err
    if val is OMITTED:
        return FormulaError("#N/A")
    if isinstance(val, str):
        calc.text_work(val)
        return bounded_text(val)
    return val


def _int_trunc(value: Any) -> int:
    return math.trunc(to_number(value, allow_text=True))


def _check_spill_size(rows: int, cols: int) -> None:
    if rows * cols > MAX_SPILL_CELLS:
        raise FormulaError(
            "#LIMIT!",
            f"Array size {rows}x{cols} exceeds maximum of {MAX_SPILL_CELLS:,} cells",
        )


def _extract_index_list(calc, arg_nodes: list, sheet: str) -> list[int]:
    """Flatten one or more scalar/array index arguments into a list of truncated integers."""
    indices: list[int] = []
    for node in arg_nodes:
        if _is_missing(node):
            raise FormulaError("#VALUE!", "Index argument cannot be omitted")
        arr = _eval_array_arg(calc, node, sheet)
        for val in arr.iter_flat():
            calc.check()
            if isinstance(val, FormulaError):
                raise val
            indices.append(_int_trunc(val))
    return indices


def _excel_sort_key(calc, value: Any) -> tuple[int, Any] | None:
    """Return Excel sort key (type_rank, comparable_value) or None for blank.

    Excel order: numbers (0) < text case-insensitive (1) < booleans (2) < errors (3);
    blanks (None) always sort last in both ascending and descending order.
    """
    if value is None:
        return None
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return (3, 0)
    if type(value) is bool:
        return (2, 1 if value else 0)
    if isinstance(value, Temporal):
        try:
            serial = float(to_serial(value))
        except (ValueError, OverflowError) as err:
            raise FormulaError("#NUM!", str(err)) from err
        return (0, 0.0 if serial == 0 else serial)
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite sort key")
        return (0, 0.0 if value == 0 else float(value))
    if type(value) is str:
        calc.text_work(value)
        return (1, value.casefold())
    raise FormulaError("#VALUE!", "Unsupported value in sort key")


def _stable_excel_sort_indices(
    calc,
    count: int,
    key_specs: list[tuple[list[Any], int]],
) -> list[int]:
    """Multi-key stable sort of indices [0..count-1] using Excel sort order.

    ``key_specs`` is a list of ``(raw_values_of_length_count, sort_order)`` pairs
    in primary-to-secondary priority order (sort_order: 1 ascending, -1 descending).
    Blanks always sort last in both ascending and descending passes.
    """
    order_idx = list(range(count))
    for raw_values, sort_order in reversed(key_specs):
        calc.check()
        keys = [_excel_sort_key(calc, v) for v in raw_values]
        non_blank: list[int] = []
        blanks: list[int] = []
        for idx in order_idx:
            if keys[idx] is None:
                blanks.append(idx)
            else:
                non_blank.append(idx)
        non_blank.sort(key=lambda idx: keys[idx], reverse=(sort_order == -1))
        order_idx = non_blank + blanks
    return order_idx


def _unique_cell_key(calc, value: Any) -> tuple[str, Any]:
    """Equivalence key for UNIQUE preserving type distinction and case-insensitive text."""
    if value is None:
        return ("blank", None)
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return ("error", value.code)
    if type(value) is bool:
        return ("bool", value)
    if isinstance(value, Temporal):
        return temporal_key(value)
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite value in UNIQUE")
        return ("num", 0.0 if value == 0 else float(value))
    if type(value) is str:
        calc.text_work(value)
        return ("text", value.casefold())
    raise FormulaError("#VALUE!", "Unsupported value in UNIQUE")


def _extract_delimiters(calc, node, sheet: str) -> list[str]:
    """Extract non-empty delimiter strings from a scalar or array/range argument."""
    arr = _eval_array_arg(calc, node, sheet)
    delims: list[str] = []
    for val in arr.iter_flat():
        calc.check()
        if isinstance(val, FormulaError):
            raise val
        if val is None:
            raise FormulaError("#VALUE!", "TEXTSPLIT delimiter cannot be blank")
        s = scalar_text(val)
        if not s:
            raise FormulaError("#VALUE!", "TEXTSPLIT delimiter cannot be empty")
        calc.text_work(s)
        delims.append(s)
    return delims


# ---------------------------------------------------------------------------
# 19 Modern Dynamic Array Functions
# ---------------------------------------------------------------------------

@register_function(
    "CHOOSECOLS",
    min_args=2,
    max_args=255,
    signature="CHOOSECOLS(array, col_num1[, col_num2, …])",
    summary="Return the specified columns from an array in the requested order.",
    rules="2–255 arguments. Positive column indices count from 1 (left); negative indices count from -1 (right). Zero or out-of-bounds indices return #VALUE!. Index arguments may be scalars or arrays. Preserves cell errors and blanks.",
    category="Lookup",
    example=("=SUM(CHOOSECOLS(B1:D3,1,-1))", 30, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_choosecols(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width
    raw_indices = _extract_index_list(calc, args[1:], sheet)
    cols: list[int] = []
    for idx in raw_indices:
        if idx == 0 or abs(idx) > w:
            raise FormulaError("#VALUE!", f"CHOOSECOLS column index {idx} is out of bounds for width {w}")
        cols.append(idx - 1 if idx > 0 else w + idx)
    _check_spill_size(h, len(cols))
    out_rows = []
    for r in range(h):
        if r % 64 == 0:
            calc.check()
        src = arr.rows[r]
        out_rows.append(tuple(src[c] for c in cols))
    return ArrayValue(out_rows)


@register_function(
    "CHOOSEROWS",
    min_args=2,
    max_args=255,
    signature="CHOOSEROWS(array, row_num1[, row_num2, …])",
    summary="Return the specified rows from an array in the requested order.",
    rules="2–255 arguments. Positive row indices count from 1 (top); negative indices count from -1 (bottom). Zero or out-of-bounds indices return #VALUE!. Index arguments may be scalars or arrays. Preserves cell errors and blanks.",
    category="Lookup",
    example=("=SUM(CHOOSEROWS(B1:D3,1,-1))", 30, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_chooserows(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width
    raw_indices = _extract_index_list(calc, args[1:], sheet)
    rows: list[int] = []
    for idx in raw_indices:
        if idx == 0 or abs(idx) > h:
            raise FormulaError("#VALUE!", f"CHOOSEROWS row index {idx} is out of bounds for height {h}")
        rows.append(idx - 1 if idx > 0 else h + idx)
    _check_spill_size(len(rows), w)
    out_rows = []
    for step, r in enumerate(rows):
        if step % 64 == 0:
            calc.check()
        out_rows.append(arr.rows[r])
    return ArrayValue(out_rows)


@register_function(
    "DROP",
    min_args=2,
    max_args=3,
    signature="DROP(array, rows[, columns])",
    summary="Exclude a specified number of rows and/or columns from the start or end of an array.",
    rules="2–3 arguments. Positive rows/columns drop from the top/left; negative values drop from the bottom/right; 0 or omitted drops none. Dropping all rows or all columns returns #CALC!.",
    category="Lookup",
    example=("=SUM(DROP(B1:D3,1,1))", 28, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_drop(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width
    drop_rows = 0 if _is_missing(args[1]) else _int_trunc(_scalar_arg(calc, args[1], sheet))
    drop_cols = 0 if len(args) < 3 or _is_missing(args[2]) else _int_trunc(_scalar_arg(calc, args[2], sheet))
    if abs(drop_rows) >= h:
        raise FormulaError("#CALC!", "DROP removed all rows")
    if abs(drop_cols) >= w:
        raise FormulaError("#CALC!", "DROP removed all columns")
    r_start, r_end = (drop_rows, h) if drop_rows > 0 else (0, h + drop_rows)
    c_start, c_end = (drop_cols, w) if drop_cols > 0 else (0, w + drop_cols)
    if r_start == 0 and r_end == h and c_start == 0 and c_end == w:
        return arr
    out_rows = []
    for r in range(r_start, r_end):
        if (r - r_start) % 64 == 0:
            calc.check()
        out_rows.append(arr.rows[r][c_start:c_end])
    return ArrayValue(out_rows)


@register_function(
    "TAKE",
    min_args=2,
    max_args=3,
    signature="TAKE(array, rows[, columns])",
    summary="Return a specified number of contiguous rows and/or columns from the start or end of an array.",
    rules="2–3 arguments. Positive rows/columns take from the top/left; negative values take from the bottom/right; omitted keeps the full axis; explicit 0 returns #VALUE!. Counts exceeding array dimensions clamp to the array size.",
    category="Lookup",
    example=("=SUM(TAKE(B1:D3,2,2))", 12, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_take(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width
    if _is_missing(args[1]):
        r_start, r_end = 0, h
    else:
        r_cnt = _int_trunc(_scalar_arg(calc, args[1], sheet))
        if r_cnt == 0:
            raise FormulaError("#VALUE!", "TAKE rows cannot be zero")
        if r_cnt > 0:
            r_start, r_end = 0, min(r_cnt, h)
        else:
            r_start, r_end = max(0, h + r_cnt), h

    if len(args) < 3 or _is_missing(args[2]):
        c_start, c_end = 0, w
    else:
        c_cnt = _int_trunc(_scalar_arg(calc, args[2], sheet))
        if c_cnt == 0:
            raise FormulaError("#VALUE!", "TAKE columns cannot be zero")
        if c_cnt > 0:
            c_start, c_end = 0, min(c_cnt, w)
        else:
            c_start, c_end = max(0, w + c_cnt), w

    if r_start == 0 and r_end == h and c_start == 0 and c_end == w:
        return arr
    out_rows = []
    for r in range(r_start, r_end):
        if (r - r_start) % 64 == 0:
            calc.check()
        out_rows.append(arr.rows[r][c_start:c_end])
    return ArrayValue(out_rows)


@register_function(
    "EXPAND",
    min_args=2,
    max_args=4,
    signature="EXPAND(array, rows[, columns[, pad_with]])",
    summary="Expand or pad an array to specified row and column dimensions.",
    rules="2–4 arguments. rows and columns default to the source dimensions when omitted; shrinking below source height or width returns #VALUE!. New cells are filled with pad_with (default #N/A). Total size is bounded by MAX_SPILL_CELLS.",
    category="Lookup",
    example=("=SUM(EXPAND(B1:C2,3,3,1))", 17, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_expand(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width
    target_rows = h if _is_missing(args[1]) else _int_trunc(_scalar_arg(calc, args[1], sheet))
    target_cols = w if len(args) < 3 or _is_missing(args[2]) else _int_trunc(_scalar_arg(calc, args[2], sheet))
    if target_rows < h or target_cols < w:
        raise FormulaError("#VALUE!", "EXPAND target dimensions cannot be smaller than the source array")
    _check_spill_size(target_rows, target_cols)
    if len(args) >= 4 and not _is_missing(args[3]):
        pad_with = _scalar_arg_allow_error(calc, args[3], sheet)
    else:
        pad_with = FormulaError("#N/A")

    if target_rows == h and target_cols == w:
        return arr
    extra_cols = target_cols - w
    row_pad = (pad_with,) * extra_cols
    full_pad_row = (pad_with,) * target_cols
    out_rows = []
    for r in range(h):
        if r % 64 == 0:
            calc.check()
        out_rows.append(arr.rows[r] + row_pad if extra_cols else arr.rows[r])
    for r in range(h, target_rows):
        if r % 64 == 0:
            calc.check()
        out_rows.append(full_pad_row)
    return ArrayValue(out_rows)


@register_function(
    "HSTACK",
    min_args=1,
    max_args=255,
    signature="HSTACK(array1[, array2, …])",
    summary="Append arrays horizontally side by side into one combined array.",
    rules="1–255 arguments. Combines arrays left to right; arrays shorter than the maximum height are padded at the bottom with #N/A. Total size is bounded by MAX_SPILL_CELLS.",
    category="Lookup",
    example=("=SUM(HSTACK(B1:B3,D1:D3))", 30, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_hstack(calc, args, sheet):
    arrays = [_eval_array_arg(calc, arg, sheet, allow_callables=True) for arg in args]
    max_h = max(a.height for a in arrays)
    total_w = sum(a.width for a in arrays)
    _check_spill_size(max_h, total_w)
    missing = FormulaError("#N/A")
    out_rows = []
    for r in range(max_h):
        if r % 64 == 0:
            calc.check()
        row_parts: list[Any] = []
        for a in arrays:
            if r < a.height:
                row_parts.extend(a.rows[r])
            else:
                row_parts.extend((missing,) * a.width)
        out_rows.append(tuple(row_parts))
    return ArrayValue(out_rows)


@register_function(
    "VSTACK",
    min_args=1,
    max_args=255,
    signature="VSTACK(array1[, array2, …])",
    summary="Append arrays vertically top to bottom into one combined array.",
    rules="1–255 arguments. Combines arrays top to bottom; arrays narrower than the maximum width are padded on the right with #N/A. Total size is bounded by MAX_SPILL_CELLS.",
    category="Lookup",
    example=("=SUM(VSTACK(B1:D1,B3:D3))", 30, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_vstack(calc, args, sheet):
    arrays = [_eval_array_arg(calc, arg, sheet, allow_callables=True) for arg in args]
    max_w = max(a.width for a in arrays)
    total_h = sum(a.height for a in arrays)
    _check_spill_size(total_h, max_w)
    missing = FormulaError("#N/A")
    out_rows = []
    written = 0
    for a in arrays:
        pad = (missing,) * (max_w - a.width)
        for row in a.rows:
            if written % 64 == 0:
                calc.check()
            out_rows.append(row + pad if pad else row)
            written += 1
    return ArrayValue(out_rows)


def _flatten_array(calc, args, sheet: str, *, horizontal: bool) -> ArrayValue:
    arr = _eval_array_arg(calc, args[0], sheet)
    ignore = 0 if len(args) < 2 or _is_missing(args[1]) else _int_trunc(_scalar_arg(calc, args[1], sheet))
    if ignore not in (0, 1, 2, 3):
        raise FormulaError("#VALUE!", "ignore must be 0, 1, 2, or 3")
    scan_by_col = (
        False if len(args) < 3 or _is_missing(args[2]) else to_bool(_scalar_arg(calc, args[2], sheet))
    )
    ignore_blanks = bool(ignore & 1)
    ignore_errors = bool(ignore & 2)

    h, w = arr.height, arr.width
    kept: list[Any] = []
    steps = 0
    if not scan_by_col:
        for r in range(h):
            for c in range(w):
                steps += 1
                if steps % 64 == 0:
                    calc.check()
                val = arr.rows[r][c]
                if ignore_blanks and val is None:
                    continue
                if ignore_errors and isinstance(val, FormulaError):
                    continue
                kept.append(val)
    else:
        for c in range(w):
            for r in range(h):
                steps += 1
                if steps % 64 == 0:
                    calc.check()
                val = arr.rows[r][c]
                if ignore_blanks and val is None:
                    continue
                if ignore_errors and isinstance(val, FormulaError):
                    continue
                kept.append(val)

    if not kept:
        raise FormulaError("#CALC!", "No values remain after filtering blanks/errors")
    return from_values_1d(kept, horizontal=horizontal)


@register_function(
    "TOCOL",
    min_args=1,
    max_args=3,
    signature="TOCOL(array[, ignore[, scan_by_column]])",
    summary="Transform an array into a single vertical column.",
    rules="1–3 arguments. ignore: 0 keep all (default), 1 ignore blanks, 2 ignore errors, 3 ignore blanks and errors. scan_by_column: FALSE scans by row (default), TRUE scans by column. Returns #CALC! if no values remain.",
    category="Lookup",
    example=("=INDEX(TOCOL(B1:D2,0,TRUE),2,1)", 4, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_tocol(calc, args, sheet):
    return _flatten_array(calc, args, sheet, horizontal=False)


@register_function(
    "TOROW",
    min_args=1,
    max_args=3,
    signature="TOROW(array[, ignore[, scan_by_column]])",
    summary="Transform an array into a single horizontal row.",
    rules="1–3 arguments. ignore: 0 keep all (default), 1 ignore blanks, 2 ignore errors, 3 ignore blanks and errors. scan_by_column: FALSE scans by row (default), TRUE scans by column. Returns #CALC! if no values remain.",
    category="Lookup",
    example=("=INDEX(TOROW(B1:D2,0,FALSE),1,4)", 4, _GRID_3X3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_torow(calc, args, sheet):
    return _flatten_array(calc, args, sheet, horizontal=True)


def _wrap_vector(calc, args, sheet: str, *, by_cols: bool) -> ArrayValue:
    vec = _eval_array_arg(calc, args[0], sheet)
    if vec.height > 1 and vec.width > 1:
        raise FormulaError("#VALUE!", "WRAPCOLS/WRAPROWS requires a 1D row or column vector")
    wrap_count = _int_trunc(_scalar_arg(calc, args[1], sheet))
    if wrap_count < 1:
        raise FormulaError("#NUM!", "wrap_count must be at least 1")
    if len(args) >= 3 and not _is_missing(args[2]):
        pad_with = _scalar_arg_allow_error(calc, args[2], sheet)
    else:
        pad_with = FormulaError("#N/A")

    items = list(vec.iter_flat())
    n = len(items)
    chunks = (n + wrap_count - 1) // wrap_count

    if not by_cols:
        # WRAPROWS: chunks rows x wrap_count cols
        _check_spill_size(chunks, wrap_count)
        out_rows = []
        for r in range(chunks):
            if r % 64 == 0:
                calc.check()
            start = r * wrap_count
            chunk = items[start : start + wrap_count]
            if len(chunk) < wrap_count:
                chunk.extend([pad_with] * (wrap_count - len(chunk)))
            out_rows.append(tuple(chunk))
        return ArrayValue(out_rows)

    # WRAPCOLS: wrap_count rows x chunks cols
    _check_spill_size(wrap_count, chunks)
    out_rows = []
    for r in range(wrap_count):
        if r % 64 == 0:
            calc.check()
        row = []
        for c in range(chunks):
            idx = c * wrap_count + r
            row.append(items[idx] if idx < n else pad_with)
        out_rows.append(tuple(row))
    return ArrayValue(out_rows)


@register_function(
    "WRAPCOLS",
    min_args=2,
    max_args=3,
    signature="WRAPCOLS(vector, wrap_count[, pad_with])",
    summary="Wrap a 1D vector into columns of a specified height.",
    rules="2–3 arguments. vector must be 1D (#VALUE! if 2D). wrap_count must be >= 1 (#NUM! otherwise). Short trailing column positions are filled with pad_with (default #N/A).",
    category="Lookup",
    example=("=INDEX(WRAPCOLS({1,2,3,4,5},2,0),2,3)", 0),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_wrapcols(calc, args, sheet):
    return _wrap_vector(calc, args, sheet, by_cols=True)


@register_function(
    "WRAPROWS",
    min_args=2,
    max_args=3,
    signature="WRAPROWS(vector, wrap_count[, pad_with])",
    summary="Wrap a 1D vector into rows of a specified width.",
    rules="2–3 arguments. vector must be 1D (#VALUE! if 2D). wrap_count must be >= 1 (#NUM! otherwise). Short trailing row positions are filled with pad_with (default #N/A).",
    category="Lookup",
    example=("=INDEX(WRAPROWS({1,2,3,4,5},2,0),3,2)", 0),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_wraprows(calc, args, sheet):
    return _wrap_vector(calc, args, sheet, by_cols=False)


@register_function(
    "SEQUENCE",
    min_args=1,
    max_args=4,
    signature="SEQUENCE(rows[, columns[, start[, step]]])",
    summary="Generate an array of sequential numbers.",
    rules="1–4 scalar arguments. rows and columns truncate toward zero and must be >= 1 (#CALC! if < 1). columns defaults to 1, start defaults to 1, step defaults to 1. Bounded by MAX_SPILL_CELLS (#LIMIT!).",
    category="Math",
    example=("=SUM(SEQUENCE(2,3,1,2))", 36),
    takes_refs=False,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_sequence(calc, args, sheet):
    rows = _int_trunc(_scalar_arg(calc, args[0], sheet))
    cols = 1 if len(args) < 2 or _is_missing(args[1]) else _int_trunc(_scalar_arg(calc, args[1], sheet))
    start = 1.0 if len(args) < 3 or _is_missing(args[2]) else to_number(_scalar_arg(calc, args[2], sheet))
    step = 1.0 if len(args) < 4 or _is_missing(args[3]) else to_number(_scalar_arg(calc, args[3], sheet))
    if rows < 1 or cols < 1:
        raise FormulaError("#CALC!", "SEQUENCE rows and columns must be at least 1")
    _check_spill_size(rows, cols)

    exact_int = (
        start == math.trunc(start)
        and step == math.trunc(step)
        and abs(start) <= 9_007_199_254_740_991
        and abs(step) <= 9_007_199_254_740_991
    )
    out_rows = []
    if exact_int:
        i_start = int(start)
        i_step = int(step)
        k = 0
        for r in range(rows):
            row_vals = []
            for _ in range(cols):
                if k % 64 == 0:
                    calc.check()
                val = i_start + k * i_step
                row_vals.append(val)
                k += 1
            out_rows.append(tuple(row_vals))
    else:
        k = 0
        for r in range(rows):
            row_vals = []
            for _ in range(cols):
                if k % 64 == 0:
                    calc.check()
                val = start + k * step
                if not math.isfinite(val):
                    raise FormulaError("#NUM!", "SEQUENCE value exceeds finite numeric range")
                row_vals.append(0.0 if val == 0 else val)
                k += 1
            out_rows.append(tuple(row_vals))
    return ArrayValue(out_rows)


@register_function(
    "RANDARRAY",
    min_args=0,
    max_args=5,
    signature="RANDARRAY([rows[, columns[, min[, max[, whole_number]]]]])",
    summary="Generate an array of random numbers or integers.",
    rules="0–5 scalar arguments. Volatile. rows and columns default to 1 (<1 returns #VALUE!). min defaults to 0, max defaults to 1 (min > max returns #VALUE!). whole_number defaults to FALSE; when TRUE, min and max must be integers (#VALUE! otherwise) and results are uniform integers in [min, max]. Bounded by MAX_SPILL_CELLS.",
    category="Math",
    example=("=AND(INDEX(RANDARRAY(2,2,1,10,TRUE),1,1)>=1,INDEX(RANDARRAY(2,2,1,10,TRUE),1,1)<=10)", True),
    volatile=True,
    takes_refs=False,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_randarray(calc, args, sheet):
    rows = 1 if len(args) < 1 or _is_missing(args[0]) else _int_trunc(_scalar_arg(calc, args[0], sheet))
    cols = 1 if len(args) < 2 or _is_missing(args[1]) else _int_trunc(_scalar_arg(calc, args[1], sheet))
    min_v = 0.0 if len(args) < 3 or _is_missing(args[2]) else to_number(_scalar_arg(calc, args[2], sheet))
    max_v = 1.0 if len(args) < 4 or _is_missing(args[3]) else to_number(_scalar_arg(calc, args[3], sheet))
    whole = False if len(args) < 5 or _is_missing(args[4]) else to_bool(_scalar_arg(calc, args[4], sheet))

    if rows < 1 or cols < 1:
        raise FormulaError("#VALUE!", "RANDARRAY rows and columns must be at least 1")
    _check_spill_size(rows, cols)
    if min_v > max_v:
        raise FormulaError("#VALUE!", "RANDARRAY min cannot exceed max")

    rng = calc.rng
    out_rows = []
    if whole:
        if min_v != math.trunc(min_v) or max_v != math.trunc(max_v):
            raise FormulaError("#VALUE!", "RANDARRAY whole_number=TRUE requires integer min and max")
        lo, hi = int(min_v), int(max_v)
        steps = 0
        for _ in range(rows):
            row_vals = []
            for _ in range(cols):
                if steps % 64 == 0:
                    calc.check()
                row_vals.append(rng.randint(lo, hi))
                steps += 1
            out_rows.append(tuple(row_vals))
    else:
        span = max_v - min_v
        use_half = not math.isfinite(span)
        half_span = (max_v / 2.0) - (min_v / 2.0) if use_half else 0.0
        steps = 0
        for _ in range(rows):
            row_vals = []
            for _ in range(cols):
                if steps % 64 == 0:
                    calc.check()
                if min_v == max_v:
                    val = min_v
                elif use_half:
                    val = min_v + (rng.random() * half_span) * 2.0
                else:
                    val = min_v + rng.random() * span
                if not math.isfinite(val):
                    raise FormulaError("#NUM!", "RANDARRAY value exceeds finite numeric range")
                row_vals.append(0.0 if val == 0 else val)
                steps += 1
            out_rows.append(tuple(row_vals))
    return ArrayValue(out_rows)


def _include_truthy(val: Any) -> bool:
    if isinstance(val, FormulaError):
        raise val
    if val is None:
        return False
    if type(val) is bool:
        return val
    if type(val) in (int, float):
        if not math.isfinite(val):
            raise FormulaError("#NUM!", "Non-finite value in FILTER include")
        return bool(val)
    raise FormulaError("#VALUE!", "FILTER include values must be numeric or boolean")


@register_function(
    "FILTER",
    min_args=2,
    max_args=3,
    signature="FILTER(array, include[, if_empty])",
    summary="Filter rows or columns of an array based on a Boolean/numeric inclusion vector.",
    rules="2–3 arguments. include must be a 1D vector matching array height (row filter) or array width (column filter); #VALUE! otherwise. Errors in include propagate; non-numeric Text in include returns #VALUE!. If no rows/columns match, lazily evaluates and returns if_empty, or #CALC! if omitted.",
    category="Lookup",
    example=("=SUM(FILTER(B1:B3,C1:C3))", 25, _FILTER_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn._xlws.",
)
def fn_filter(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    inc = _eval_array_arg(calc, args[1], sheet)
    h, w = arr.height, arr.width
    ih, iw = inc.height, inc.width

    if ih == h and iw == 1:
        kept_rows = []
        for r in range(h):
            if r % 64 == 0:
                calc.check()
            if _include_truthy(inc.rows[r][0]):
                kept_rows.append(arr.rows[r])
        if kept_rows:
            return ArrayValue(kept_rows)
    elif ih == 1 and iw == w:
        kept_cols = []
        for c in range(w):
            if c % 64 == 0:
                calc.check()
            if _include_truthy(inc.rows[0][c]):
                kept_cols.append(c)
        if kept_cols:
            out_rows = []
            for r in range(h):
                if r % 64 == 0:
                    calc.check()
                src = arr.rows[r]
                out_rows.append(tuple(src[c] for c in kept_cols))
            return ArrayValue(out_rows)
    else:
        raise FormulaError("#VALUE!", "FILTER include array must match array height (Hx1) or width (1xW)")

    # No matches: lazily evaluate if_empty or raise #CALC!
    if len(args) >= 3 and not _is_missing(args[2]):
        fb_node = args[2]
        if fb_node[0] in ("range", "union", "intersect"):
            return _eval_array_arg(calc, fb_node, sheet)
        fb = calc.evaluate(fb_node, sheet)
        if isinstance(fb, ArrayValue):
            return fb
        if isinstance(fb, ReferenceValue):
            if fb.is_single_cell:
                return calc.deref_scalar(fb)
            return value_to_array(calc, fb)
        if isinstance(fb, RangeValue):
            return value_to_array(calc, fb)
        fb = calc.deref_scalar(fb)
        return 0 if fb is None else fb
    raise FormulaError("#CALC!", "FILTER produced no matching rows or columns")


@register_function(
    "SORT",
    min_args=1,
    max_args=4,
    signature="SORT(array[, sort_index[, sort_order[, by_col]]])",
    summary="Sort the contents of an array by one or more columns or rows.",
    rules="1–4 arguments. sort_index defaults to 1 (1-based column/row index, scalar or 1D array). sort_order defaults to 1 (1 ascending, -1 descending; scalar or matching 1D array). by_col defaults to FALSE (sort rows); TRUE sorts columns. Stable Excel sort order: numbers < case-insensitive text < booleans < errors < blanks (blanks always last in both ascending and descending).",
    category="Lookup",
    example=("=INDEX(SORT(B1:B3,1,1),1,1)", 10, _SORT_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn._xlws.",
)
def fn_sort(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width
    by_col = False if len(args) < 4 or _is_missing(args[3]) else to_bool(_scalar_arg(calc, args[3], sheet))
    max_idx = h if by_col else w

    if len(args) < 2 or _is_missing(args[1]):
        indices = [1]
    else:
        idx_arr = _eval_array_arg(calc, args[1], sheet)
        if idx_arr.height > 1 and idx_arr.width > 1:
            raise FormulaError("#VALUE!", "SORT sort_index must be a scalar or 1D array")
        indices = []
        for v in idx_arr.iter_flat():
            if isinstance(v, FormulaError):
                raise v
            idx = _int_trunc(v)
            if not 1 <= idx <= max_idx:
                raise FormulaError("#VALUE!", f"SORT sort_index {idx} is out of range 1..{max_idx}")
            indices.append(idx)

    if len(args) < 3 or _is_missing(args[2]):
        orders = [1] * len(indices)
    else:
        ord_arr = _eval_array_arg(calc, args[2], sheet)
        if ord_arr.height > 1 and ord_arr.width > 1:
            raise FormulaError("#VALUE!", "SORT sort_order must be a scalar or 1D array")
        raw_orders = []
        for v in ord_arr.iter_flat():
            if isinstance(v, FormulaError):
                raise v
            o = _int_trunc(v)
            if o not in (1, -1):
                raise FormulaError("#VALUE!", "SORT sort_order must be 1 or -1")
            raw_orders.append(o)
        if len(raw_orders) == 1:
            orders = raw_orders * len(indices)
        elif len(raw_orders) == len(indices):
            orders = raw_orders
        else:
            raise FormulaError("#VALUE!", "SORT sort_order length must match sort_index length")

    if not by_col:
        key_specs = [([arr.rows[r][idx - 1] for r in range(h)], order) for idx, order in zip(indices, orders)]
        perm = _stable_excel_sort_indices(calc, h, key_specs)
        return ArrayValue(tuple(arr.rows[r] for r in perm))

    key_specs = [(list(arr.rows[idx - 1]), order) for idx, order in zip(indices, orders)]
    perm = _stable_excel_sort_indices(calc, w, key_specs)
    out_rows = []
    for r in range(h):
        if r % 64 == 0:
            calc.check()
        src = arr.rows[r]
        out_rows.append(tuple(src[c] for c in perm))
    return ArrayValue(out_rows)


@register_function(
    "SORTBY",
    min_args=2,
    max_args=255,
    signature="SORTBY(array, by_array1[, sort_order1[, by_array2, sort_order2, …]])",
    summary="Sort an array based on the values in one or more corresponding key arrays.",
    rules="2–255 arguments. Each by_array must be 1D matching the array height (Hx1 to sort rows) or width (1xW to sort columns); all by_array arguments must share the same axis. Each sort_order defaults to 1 (1 ascending, -1 descending). Uses stable Excel sort order with blanks always last.",
    category="Lookup",
    example=("=INDEX(SORTBY(B1:B3,C1:C3,1),1,1)", "Beta", _SORTBY_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_sortby(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    h, w = arr.height, arr.width

    by_col: bool | None = None
    key_specs: list[tuple[list[Any], int]] = []
    i = 1
    while i < len(args):
        calc.check()
        by_arr = _eval_array_arg(calc, args[i], sheet)
        bh, bw = by_arr.height, by_arr.width
        if bh > 1 and bw > 1:
            raise FormulaError("#VALUE!", "SORTBY by_array must be a 1D vector")

        if by_col is None:
            if bh == h and bw == 1:
                by_col = False
            elif bh == 1 and bw == w:
                by_col = True
            else:
                raise FormulaError("#VALUE!", "SORTBY by_array dimensions do not match array")
        else:
            if not by_col:
                if not (bh == h and bw == 1):
                    raise FormulaError("#VALUE!", "SORTBY by_array dimensions do not match array height")
            else:
                if not (bh == 1 and bw == w):
                    raise FormulaError("#VALUE!", "SORTBY by_array dimensions do not match array width")

        if i + 1 < len(args) and not _is_missing(args[i + 1]):
            order = _int_trunc(_scalar_arg(calc, args[i + 1], sheet))
            if order not in (1, -1):
                raise FormulaError("#VALUE!", "SORTBY sort_order must be 1 or -1")
        else:
            order = 1

        key_specs.append((list(by_arr.iter_flat()), order))
        i += 2

    assert by_col is not None
    if not by_col:
        perm = _stable_excel_sort_indices(calc, h, key_specs)
        return ArrayValue(tuple(arr.rows[r] for r in perm))

    perm = _stable_excel_sort_indices(calc, w, key_specs)
    out_rows = []
    for r in range(h):
        if r % 64 == 0:
            calc.check()
        src = arr.rows[r]
        out_rows.append(tuple(src[c] for c in perm))
    return ArrayValue(out_rows)


@register_function(
    "UNIQUE",
    min_args=1,
    max_args=3,
    signature="UNIQUE(array[, by_col[, exactly_once]])",
    summary="Return unique rows or columns from an array in first-occurrence order.",
    rules="1–3 arguments. by_col defaults to FALSE (deduplicate rows); TRUE deduplicates columns. exactly_once defaults to FALSE (all distinct items); TRUE returns only items occurring exactly once (#CALC! if none). Text comparison is case-insensitive and retains the first encountered spelling.",
    category="Lookup",
    example=('=TEXTJOIN(",",TRUE,UNIQUE(B1:B3))', "Apple,Pear", _UNIQUE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_unique(calc, args, sheet):
    arr = _eval_array_arg(calc, args[0], sheet)
    by_col = False if len(args) < 2 or _is_missing(args[1]) else to_bool(_scalar_arg(calc, args[1], sheet))
    exactly_once = (
        False if len(args) < 3 or _is_missing(args[2]) else to_bool(_scalar_arg(calc, args[2], sheet))
    )
    h, w = arr.height, arr.width

    seen: dict[tuple, list[Any]] = {}
    if not by_col:
        for r in range(h):
            if r % 64 == 0:
                calc.check()
            row = arr.rows[r]
            key = tuple(_unique_cell_key(calc, v) for v in row)
            entry = seen.get(key)
            if entry is None:
                seen[key] = [1, row]
            else:
                entry[0] += 1
        kept = [item for count, item in seen.values() if not exactly_once or count == 1]
        if not kept:
            raise FormulaError("#CALC!", "UNIQUE found no matching items")
        return ArrayValue(kept)

    for c in range(w):
        if c % 64 == 0:
            calc.check()
        col = tuple(arr.rows[r][c] for r in range(h))
        key = tuple(_unique_cell_key(calc, v) for v in col)
        entry = seen.get(key)
        if entry is None:
            seen[key] = [1, col]
        else:
            entry[0] += 1
    kept_cols = [item for count, item in seen.values() if not exactly_once or count == 1]
    if not kept_cols:
        raise FormulaError("#CALC!", "UNIQUE found no matching items")
    out_rows = []
    for r in range(h):
        if r % 64 == 0:
            calc.check()
        out_rows.append(tuple(col[r] for col in kept_cols))
    return ArrayValue(out_rows)


@register_function(
    "TEXTSPLIT",
    min_args=2,
    max_args=6,
    signature="TEXTSPLIT(text, col_delimiter[, row_delimiter[, ignore_empty[, match_mode[, pad_with]]]])",
    summary="Split text across columns and/or rows using one or more delimiters.",
    rules="2–6 arguments. col_delimiter or row_delimiter may be a scalar or array of non-empty delimiter strings (at least one must be provided; empty delimiter returns #VALUE!). ignore_empty defaults to FALSE; when TRUE, empty tokens/rows are omitted (#CALC! if none remain). match_mode: 0 case-sensitive (default), 1 case-insensitive. Ragged rows are padded with pad_with (default #N/A).",
    category="Text",
    example=('=INDEX(TEXTSPLIT("a,b;c,d",",",";"),2,1)', "c"),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_textsplit(calc, args, sheet):
    raw_text = _scalar_arg(calc, args[0], sheet)
    text = scalar_text(raw_text)
    calc.text_work(text)

    col_delims = None if _is_missing(args[1]) else _extract_delimiters(calc, args[1], sheet)
    row_delims = (
        None if len(args) < 3 or _is_missing(args[2]) else _extract_delimiters(calc, args[2], sheet)
    )
    if col_delims is None and row_delims is None:
        raise FormulaError("#VALUE!", "TEXTSPLIT requires col_delimiter and/or row_delimiter")

    ignore_empty = (
        False if len(args) < 4 or _is_missing(args[3]) else to_bool(_scalar_arg(calc, args[3], sheet))
    )
    match_mode = (
        0 if len(args) < 5 or _is_missing(args[4]) else _int_trunc(_scalar_arg(calc, args[4], sheet))
    )
    if match_mode not in (0, 1):
        raise FormulaError("#VALUE!", "TEXTSPLIT match_mode must be 0 or 1")
    if len(args) >= 6 and not _is_missing(args[5]):
        pad_with = _scalar_arg_allow_error(calc, args[5], sheet)
    else:
        pad_with = FormulaError("#N/A")

    flags = re.IGNORECASE if match_mode == 1 else 0
    if row_delims is not None:
        ordered_row_delims = sorted(row_delims, key=len, reverse=True)
        row_pat = re.compile("|".join(re.escape(d) for d in ordered_row_delims), flags)
        raw_rows = row_pat.split(text)
    else:
        raw_rows = [text]

    if ignore_empty:
        raw_rows = [r for r in raw_rows if r != ""]

    if col_delims is not None:
        ordered_col_delims = sorted(col_delims, key=len, reverse=True)
        col_pat = re.compile("|".join(re.escape(d) for d in ordered_col_delims), flags)
    else:
        col_pat = None

    split_rows: list[list[str]] = []
    max_cols = 0
    for idx, row_str in enumerate(raw_rows):
        if idx % 64 == 0:
            calc.check()
        cols = col_pat.split(row_str) if col_pat is not None else [row_str]
        if ignore_empty:
            cols = [c for c in cols if c != ""]
            if not cols:
                continue
        split_rows.append(cols)
        if len(cols) > max_cols:
            max_cols = len(cols)

    if not split_rows or max_cols == 0:
        raise FormulaError("#CALC!", "TEXTSPLIT produced an empty array")

    _check_spill_size(len(split_rows), max_cols)
    out_rows = []
    for r_idx, row_vals in enumerate(split_rows):
        if r_idx % 64 == 0:
            calc.check()
        bounded_row: list[Any] = [bounded_text(piece) for piece in row_vals]
        if len(bounded_row) < max_cols:
            bounded_row.extend([pad_with] * (max_cols - len(bounded_row)))
        out_rows.append(tuple(bounded_row))
    return ArrayValue(out_rows)


@register_function(
    "TRIMRANGE",
    min_args=1,
    max_args=3,
    signature="TRIMRANGE(range[, trim_rows[, trim_cols]])",
    summary="Exclude leading and/or trailing all-blank rows and columns from a range or array.",
    rules="1–3 arguments. trim_rows and trim_cols default to 3 (0 none, 1 leading, 2 trailing, 3 both; #VALUE! otherwise). Interior blank rows/columns are preserved. Returns #CALC! if the range is wholly blank and trimming is enabled.",
    category="Lookup",
    example=("=SUM(TRIMRANGE(B1:E3))", 12, _TRIM_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_trimrange(calc, args, sheet):
    trim_rows = 3 if len(args) < 2 or _is_missing(args[1]) else _int_trunc(_scalar_arg(calc, args[1], sheet))
    trim_cols = 3 if len(args) < 3 or _is_missing(args[2]) else _int_trunc(_scalar_arg(calc, args[2], sheet))
    if trim_rows not in (0, 1, 2, 3):
        raise FormulaError("#VALUE!", "TRIMRANGE trim_rows must be 0, 1, 2, or 3")
    if trim_cols not in (0, 1, 2, 3):
        raise FormulaError("#VALUE!", "TRIMRANGE trim_cols must be 0, 1, 2, or 3")

    # Fast sparse path for worksheet range references (supports whole columns like A:C!).
    arg0 = args[0]
    scope = None
    if arg0[0] in ("ref", "range", "union", "intersect") or (arg0[0] == "unary" and arg0[1] == "#"):
        areas = calc.resolve_areas(arg0, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "TRIMRANGE requires a single contiguous range")
        scope = areas[0]
    else:
        raw = calc.evaluate(arg0, sheet)
        if isinstance(raw, ReferenceValue):
            if len(raw.areas) != 1:
                raise FormulaError("#VALUE!", "TRIMRANGE requires a single contiguous range")
            scope = raw.areas[0]
        elif isinstance(raw, RangeValue):
            scope = raw.scope
        else:
            arr = value_to_array(calc, raw)
            return _trim_array_value(calc, arr, trim_rows, trim_cols)

    target, r1, c1, r2, c2 = scope
    non_blank: list[tuple[int, int, Any]] = []
    min_r = r2 + 1
    max_r = r1 - 1
    min_c = c2 + 1
    max_c = c1 - 1
    for found_r, found_c, val in calc.stored(scope, errors=True):
        if val is not None:
            non_blank.append((found_r, found_c, val))
            if found_r < min_r:
                min_r = found_r
            if found_r > max_r:
                max_r = found_r
            if found_c < min_c:
                min_c = found_c
            if found_c > max_c:
                max_c = found_c

    if not non_blank:
        if trim_rows != 0 or trim_cols != 0:
            raise FormulaError("#CALC!", "TRIMRANGE range is wholly blank")
        return _scope_to_array(calc, scope)

    out_r1 = min_r if (trim_rows & 1) else r1
    out_r2 = max_r if (trim_rows & 2) else r2
    out_c1 = min_c if (trim_cols & 1) else c1
    out_c2 = max_c if (trim_cols & 2) else c2
    height = out_r2 - out_r1 + 1
    width = out_c2 - out_c1 + 1
    _check_spill_size(height, width)

    grid: list[list[Any]] = [[None] * width for _ in range(height)]
    for step, (fr, fc, val) in enumerate(non_blank):
        if step % 64 == 0:
            calc.check()
        grid[fr - out_r1][fc - out_c1] = val
    return ArrayValue(tuple(tuple(row) for row in grid))


def _trim_array_value(calc, arr: ArrayValue, trim_rows: int, trim_cols: int) -> ArrayValue:
    h, w = arr.height, arr.width
    min_r = h
    max_r = -1
    min_c = w
    max_c = -1
    for r in range(h):
        if r % 64 == 0:
            calc.check()
        row = arr.rows[r]
        for c in range(w):
            if row[c] is not None:
                if r < min_r:
                    min_r = r
                if r > max_r:
                    max_r = r
                if c < min_c:
                    min_c = c
                if c > max_c:
                    max_c = c

    if max_r < 0:
        if trim_rows != 0 or trim_cols != 0:
            raise FormulaError("#CALC!", "TRIMRANGE array is wholly blank")
        return arr

    r_start = min_r if (trim_rows & 1) else 0
    r_end = (max_r + 1) if (trim_rows & 2) else h
    c_start = min_c if (trim_cols & 1) else 0
    c_end = (max_c + 1) if (trim_cols & 2) else w
    if r_start == 0 and r_end == h and c_start == 0 and c_end == w:
        return arr
    return ArrayValue(tuple(arr.rows[r][c_start:c_end] for r in range(r_start, r_end)))


# ---------------------------------------------------------------------------
# Array-Spill Upgrades (override=True): XLOOKUP, INDEX, REGEXEXTRACT, FILTERXML
# ---------------------------------------------------------------------------

def _resolve_xlookup_source(calc, node, sheet: str) -> tuple[str, Any, tuple[int, int]]:
    """Resolve an XLOOKUP array argument as either ('scope', scope, shape) or ('array', arr, shape)."""
    if node[0] in ("ref", "range", "union", "intersect") or (node[0] == "unary" and node[1] == "#"):
        scope = calc.range_geometry(node, sheet)
        return ("scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1))
    val = calc.evaluate(node, sheet)
    if isinstance(val, ReferenceValue):
        if len(val.areas) != 1:
            raise FormulaError("#REF!", "3D or multi-area ranges are unsupported here")
        scope = val.areas[0]
        return ("scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1))
    if isinstance(val, RangeValue):
        scope = val.scope
        return ("scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1))
    arr = value_to_array(calc, val)
    return ("array", arr, arr.shape)


def _x_search_array(calc, lookup_val: Any, items: list[Any], match_mode: int, search_mode: int) -> int | None:
    """Search a materialized 1D ArrayValue list with full XLOOKUP match_mode / search_mode semantics."""
    n = len(items)
    if search_mode in (2, -2):
        descending = search_mode == -2
        t_kind, t_val = _lookup_key(calc, lookup_val) if match_mode == 0 else _approx_target_key(calc, lookup_val)
        t_rank = _TYPE_RANK[t_kind]
        lo, hi = 0, n - 1
        best_idx = None
        while lo <= hi:
            calc.check()
            mid = (lo + hi) // 2
            val = items[mid]
            if isinstance(val, FormulaError):
                raise val
            if t_kind == "blank":
                if val is None:
                    return mid
                lo = mid + 1
                continue
            if val is None:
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

    indices = range(n - 1, -1, -1) if search_mode == -1 else range(n)
    if match_mode == 2 and type(lookup_val) is str:
        calc.text_work(lookup_val)
        tokens, has_wc, literal = _compile_wildcard(lookup_val)
        for step, idx in enumerate(indices):
            if step % 64 == 0:
                calc.check()
            val = items[idx]
            if isinstance(val, FormulaError):
                raise val
            if type(val) is str:
                calc.text_work(val)
                folded = val.casefold()
                if has_wc:
                    if _wildcard_fullmatch(tokens, folded, calc):
                        return idx
                elif folded == literal:
                    return idx
        return None

    if match_mode in (0, 2):
        key = _lookup_key(calc, lookup_val)
        for step, idx in enumerate(indices):
            if step % 64 == 0:
                calc.check()
            val = items[idx]
            if isinstance(val, FormulaError):
                raise val
            if _lookup_key(calc, val) == key:
                return idx
        return None

    t_kind, t_val = _approx_target_key(calc, lookup_val)
    best_idx = None
    best_val = None
    for step, idx in enumerate(indices):
        if step % 64 == 0:
            calc.check()
        val = items[idx]
        if isinstance(val, FormulaError):
            raise val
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


def _finalize_xlookup_array_cell(val: Any) -> Any:
    if isinstance(val, FormulaError):
        if val.code not in CELL_ERRORS:
            raise val
        return val
    return _finalize_lookup_value(val)


@register_function(
    "XLOOKUP",
    min_args=3,
    max_args=6,
    signature="XLOOKUP(lookup_value, lookup_array, return_array[, if_not_found[, match_mode[, search_mode]]])",
    summary="Search a 1D range or array and return the corresponding value or 2D row/column slice.",
    rules=(
        "3–6 arguments; 1D lookup_array aligned with a 1D or 2D return_array (returning a 1xW row ArrayValue for "
        "vertical lookups or Hx1 column ArrayValue for horizontal lookups when return_array is 2D). Supports omitted "
        "optional arguments, lazy if_not_found fallback (#N/A when omitted), match_mode (0 exact, -1 next smaller, "
        "1 next larger, 2 wildcard), and search_mode (1 forward, -1 reverse, 2 ascending binary, -2 descending binary). "
        "Blank returns become 0 while empty Text remains Text."
    ),
    category="Lookup",
    example=('=XLOOKUP("00123",B1:B2,C1:C2)', "Pen", _XLOOKUP_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.XLOOKUP",
    xlfn="_xlfn.",
    override=True,
)
def fn_xlookup_dynamic(calc, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Lookup value must be scalar")
    match_mode, search_mode = _parse_x_modes(calc, args, sheet, 4, 5)

    l_kind, l_obj, (lh, lw) = _resolve_xlookup_source(calc, args[1], sheet)
    r_kind, r_obj, (rh, rw) = _resolve_xlookup_source(calc, args[2], sheet)

    if min(lh, lw) != 1:
        raise FormulaError("#VALUE!", "XLOOKUP lookup_array must be a 1D row or column")

    # Determine orientation and validate alignment between lookup_array and return_array.
    if lh > 1:
        # Vertical lookup (H x 1) -> return_array must have H rows (H x W)
        if rh != lh:
            raise FormulaError("#VALUE!", "Lookup/return ranges must have matching row counts")
        is_row_return = rw > 1
        is_col_return = False
    elif lw > 1:
        # Horizontal lookup (1 x W) -> return_array must have W columns (H x W)
        if rw != lw:
            raise FormulaError("#VALUE!", "Lookup/return ranges must have matching column counts")
        is_row_return = False
        is_col_return = rh > 1
    else:
        # 1 x 1 lookup_array
        if rh == 1 and rw == 1:
            is_row_return = False
            is_col_return = False
        elif rh == 1 and rw > 1:
            is_row_return = True
            is_col_return = False
        elif rw == 1 and rh > 1:
            is_row_return = False
            is_col_return = True
        else:
            raise FormulaError("#VALUE!", "XLOOKUP 1x1 lookup_array cannot align with a 2D return_array")

    lookup_val = None if _is_missing(args[0]) else _scalar_arg(calc, args[0], sheet)

    if (
        l_kind == "scope"
        and r_kind == "scope"
        and not is_row_return
        and not is_col_return
        and search_mode == 1
        and match_mode in (0, 2)
    ):
        found = _aligned_exact_or_wildcard_search(
            calc, lookup_val, l_obj, allow_wildcards=(match_mode == 2), returns=r_obj
        )
        if found is not None:
            return _finalize_lookup_value(found[1])
        match_idx = None
    elif l_kind == "scope":
        match_idx = _x_search(calc, lookup_val, l_obj, match_mode, search_mode)
    else:
        match_idx = _x_search_array(calc, lookup_val, list(l_obj.iter_flat()), match_mode, search_mode)

    if match_idx is not None:
        if not is_row_return and not is_col_return:
            if r_kind == "scope":
                return _finalize_lookup_value(calc.cell(*_vec_coord(r_obj, match_idx)))
            val = list(r_obj.iter_flat())[match_idx]
            if isinstance(val, FormulaError):
                raise val
            return _finalize_lookup_value(val)

        if is_row_return:
            _check_spill_size(1, rw)
            if r_kind == "scope":
                target, r1, c1, _, c2 = r_obj
                row_num = r1 + match_idx
                vals = []
                for step, c in enumerate(range(c1, c2 + 1)):
                    if step % 64 == 0:
                        calc.check()
                    try:
                        cell_v = calc.cell(target, row_num, c)
                    except FormulaError as err:
                        if err.code not in CELL_ERRORS:
                            raise
                        cell_v = err
                    vals.append(_finalize_xlookup_array_cell(cell_v))
                return ArrayValue((tuple(vals),))
            return ArrayValue((tuple(_finalize_xlookup_array_cell(v) for v in r_obj.rows[match_idx]),))

        # is_col_return: vertical H x 1 ArrayValue
        _check_spill_size(rh, 1)
        if r_kind == "scope":
            target, r1, c1, r2, _ = r_obj
            col_num = c1 + match_idx
            rows_out = []
            for step, r in enumerate(range(r1, r2 + 1)):
                if step % 64 == 0:
                    calc.check()
                try:
                    cell_v = calc.cell(target, r, col_num)
                except FormulaError as err:
                    if err.code not in CELL_ERRORS:
                        raise
                    cell_v = err
                rows_out.append((_finalize_xlookup_array_cell(cell_v),))
            return ArrayValue(rows_out)
        return ArrayValue(tuple((_finalize_xlookup_array_cell(r_obj.rows[r][match_idx]),) for r in range(rh)))

    # Not found: lazy if_not_found fallback
    if len(args) >= 4 and not _is_missing(args[3]):
        if args[3][0] in ("range", "union"):
            raise FormulaError("#VALUE!", "Lookup fallback must be scalar")
        raw_fb = calc.evaluate(args[3], sheet)
        if isinstance(raw_fb, ArrayValue):
            return raw_fb
        value = calc.deref_scalar(raw_fb)
        if isinstance(value, list):
            raise FormulaError("#VALUE!", "Lookup fallback must be scalar")
        return _finalize_lookup_value(value)
    raise FormulaError("#N/A", "Lookup value was not found")


@register_function(
    "INDEX",
    min_args=2,
    max_args=4,
    signature="INDEX(reference_or_array, row_num[, col_num[, area_num]])",
    summary="Return a cell, element, or row/column slice from a reference or dynamic array.",
    rules=(
        "2–4 arguments. Supports multi-area reference unions via 1-based area_num (#REF! out of bounds, #VALUE! <1) "
        "and dynamic ArrayValue inputs. row_num=0 or omitted selects the whole column; col_num=0 or omitted selects "
        "the whole row. Single-cell reference selections return a ReferenceValue (usable with ISREF and :); "
        "multi-cell slices return a spillable ArrayValue."
    ),
    category="Lookup",
    example=("=INDEX(C1:C2,1)", "Pen", _XLOOKUP_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    override=True,
)
def fn_index_dynamic(calc, args, sheet):
    area_num = 1
    if len(args) >= 4 and not _is_missing(args[3]):
        area_num = _index_coord(calc, args[3], sheet, minimum=1)

    arg0 = args[0]
    areas = None
    arr: ArrayValue | None = None
    if arg0[0] in ("ref", "range", "union", "intersect") or (arg0[0] == "unary" and arg0[1] == "#"):
        areas = calc.resolve_areas(arg0, sheet)
    else:
        raw = calc.evaluate(arg0, sheet)
        if isinstance(raw, ReferenceValue):
            areas = raw.areas
        elif isinstance(raw, RangeValue):
            areas = (raw.scope,)
        else:
            arr = value_to_array(calc, raw)

    row_missing = _is_missing(args[1])
    has_col = len(args) >= 3
    col_missing = (not has_col) or _is_missing(args[2])

    if areas is not None:
        if not areas:
            raise FormulaError("#REF!", "INDEX reference contains no areas")
        if area_num > len(areas):
            raise FormulaError("#REF!", "INDEX area_num exceeds number of areas")
        target, r1, c1, r2, c2 = areas[area_num - 1]
        height = r2 - r1 + 1
        width = c2 - c1 + 1

        if not has_col:
            r = 0 if row_missing else _index_coord(calc, args[1], sheet, minimum=0)
            if r == 0:
                sr1, sc1, sr2, sc2 = r1, c1, r2, c2
            elif height == 1:
                if r > width:
                    raise FormulaError("#REF!", "INDEX position exceeds its range")
                sr1, sc1, sr2, sc2 = r1, c1 + r - 1, r1, c1 + r - 1
            elif width == 1:
                if r > height:
                    raise FormulaError("#REF!", "INDEX position exceeds its range")
                sr1, sc1, sr2, sc2 = r1 + r - 1, c1, r1 + r - 1, c1
            else:
                if r > height:
                    raise FormulaError("#REF!", "INDEX position exceeds its range")
                sr1, sc1, sr2, sc2 = r1 + r - 1, c1, r1 + r - 1, c2
        else:
            r = 0 if row_missing else _index_coord(calc, args[1], sheet, minimum=0)
            c = 0 if col_missing else _index_coord(calc, args[2], sheet, minimum=0)
            if r == 0 and c == 0:
                sr1, sc1, sr2, sc2 = r1, c1, r2, c2
            elif r == 0:
                if c > width:
                    raise FormulaError("#REF!", "INDEX column exceeds its range")
                sr1, sc1, sr2, sc2 = r1, c1 + c - 1, r2, c1 + c - 1
            elif c == 0:
                if r > height:
                    raise FormulaError("#REF!", "INDEX row exceeds its range")
                sr1, sc1, sr2, sc2 = r1 + r - 1, c1, r1 + r - 1, c2
            else:
                if r > height or c > width:
                    raise FormulaError("#REF!", "INDEX position exceeds its range")
                sr1, sc1, sr2, sc2 = r1 + r - 1, c1 + c - 1, r1 + r - 1, c1 + c - 1

        return ReferenceValue(((target, sr1, sc1, sr2, sc2),))

    # ArrayValue input
    assert arr is not None
    if area_num != 1:
        raise FormulaError("#REF!", "INDEX area_num exceeds number of areas")
    height, width = arr.height, arr.width

    def _scalar_elem(val: Any) -> Any:
        if isinstance(val, FormulaError):
            raise val
        return _finalize_lookup_value(val)

    if not has_col:
        r = 0 if row_missing else _index_coord(calc, args[1], sheet, minimum=0)
        if r == 0:
            return arr
        if height == 1:
            if r > width:
                raise FormulaError("#REF!", "INDEX position exceeds its array")
            return _scalar_elem(arr.rows[0][r - 1])
        if width == 1:
            if r > height:
                raise FormulaError("#REF!", "INDEX position exceeds its array")
            return _scalar_elem(arr.rows[r - 1][0])
        if r > height:
            raise FormulaError("#REF!", "INDEX position exceeds its array")
        return ArrayValue((arr.rows[r - 1],))

    r = 0 if row_missing else _index_coord(calc, args[1], sheet, minimum=0)
    c = 0 if col_missing else _index_coord(calc, args[2], sheet, minimum=0)
    if r == 0 and c == 0:
        return arr
    if r == 0:
        if c > width:
            raise FormulaError("#REF!", "INDEX column exceeds its array")
        if height == 1:
            return _scalar_elem(arr.rows[0][c - 1])
        return ArrayValue(tuple((arr.rows[i][c - 1],) for i in range(height)))
    if c == 0:
        if r > height:
            raise FormulaError("#REF!", "INDEX row exceeds its array")
        if width == 1:
            return _scalar_elem(arr.rows[r - 1][0])
        return ArrayValue((arr.rows[r - 1],))
    if r > height or c > width:
        raise FormulaError("#REF!", "INDEX position exceeds its array")
    return _scalar_elem(arr.rows[r - 1][c - 1])


@register_function(
    "REGEXEXTRACT",
    min_args=2,
    max_args=4,
    signature="REGEXEXTRACT(text, pattern[, return_mode[, case_sensitivity]])",
    summary="Extract substring match(es) or capture groups matching a regular expression.",
    rules=(
        "2–4 scalar arguments. return_mode=0 (default) returns the first full match as scalar Text; "
        "return_mode=1 returns all matches as a horizontal 1xN ArrayValue; return_mode=2 returns the capturing "
        "groups of the first match as a horizontal ArrayValue (unmatched optional groups return ''). "
        "Returns #N/A when no match is found. case_sensitivity: 0 case-sensitive (default), 1 case-insensitive."
    ),
    category="Text",
    example=('=REGEXEXTRACT("Order-2026-AB","[0-9]+")', "2026"),
    takes_refs=False,
    array_lifting=True,
    xlfn="_xlfn.",
    override=True,
)
def fn_regexextract_dynamic(calc, args, sheet):
    text = calc.text_argument(args[0], sheet)
    pattern = calc.text_argument(args[1], sheet)
    return_mode = _optional_int(calc, args, 2, sheet, 0)
    case_sens = _optional_int(calc, args, 3, sheet, 0)
    if return_mode not in (0, 1, 2):
        raise FormulaError("#VALUE!", "REGEXEXTRACT return_mode must be 0, 1, or 2")
    compiled = _compile_regex(pattern, case_sens)
    calc.check()

    if return_mode == 0:
        match = compiled.search(text)
        if match is None:
            raise FormulaError("#N/A", "No regex match found")
        return bounded_text(match.group(0))

    if return_mode == 1:
        matches: list[str] = []
        for idx, m in enumerate(compiled.finditer(text), 1):
            if idx % 64 == 0:
                calc.check()
            if idx > MAX_SPILL_CELLS:
                raise FormulaError(
                    "#LIMIT!",
                    f"REGEXEXTRACT match count exceeds maximum of {MAX_SPILL_CELLS:,} cells",
                )
            matches.append(bounded_text(m.group(0)))
        if not matches:
            raise FormulaError("#N/A", "No regex match found")
        return from_values_1d(matches, horizontal=True)

    # return_mode == 2: capturing groups from first match
    match = compiled.search(text)
    if match is None:
        raise FormulaError("#N/A", "No regex match found")
    if compiled.groups == 0:
        return ArrayValue(((bounded_text(match.group(0)),),))
    groups = [bounded_text("" if g is None else g) for g in match.groups()]
    return from_values_1d(groups, horizontal=True)


@register_function(
    "FILTERXML",
    min_args=2,
    max_args=2,
    signature="FILTERXML(xml, xpath)",
    summary="Extract scalar or vertical array data from XML text using an XPath 1.0 expression.",
    rules=(
        "Two scalar text arguments (xml <= 64 KiB; DOCTYPE and ENTITY declarations are rejected for XXE safety). "
        "Returns a scalar when XPath matches a single node or evaluates to a scalar, or a vertical Nx1 ArrayValue "
        "when XPath matches multiple nodes (numeric strings coerce to numbers). Malformed XML, invalid XPath, "
        "or empty node-sets return #VALUE!."
    ),
    category="Web",
    example=('=FILTERXML("<items><item>42</item></items>","//item")', 42.0),
    takes_refs=False,
    array_lifting=True,
    ods_name="COM.MICROSOFT.FILTERXML",
    xlfn="_xlfn.",
    override=True,
)
def fn_filterxml_dynamic(calc, args, sheet):
    xml_text = calc.text_argument(args[0], sheet)
    xpath_expr = calc.text_argument(args[1], sheet)
    try:
        result = evaluate_xpath(xml_text, xpath_expr, check=calc.check)
    except XPathError as error:
        raise FormulaError("#VALUE!", str(error)) from error

    if isinstance(result, list):
        if not result:
            raise FormulaError("#VALUE!", "FILTERXML XPath matched no nodes")
        if len(result) == 1:
            return _coerce_xml_text_result(result[0])
        if len(result) > MAX_SPILL_CELLS:
            raise FormulaError(
                "#LIMIT!",
                f"FILTERXML node count exceeds maximum of {MAX_SPILL_CELLS:,} cells",
            )
        values = []
        for idx, item in enumerate(result):
            if idx % 64 == 0:
                calc.check()
            values.append(_coerce_xml_text_result(item))
        return from_values_1d(values, horizontal=False)
    if type(result) is bool:
        return result
    if type(result) in (int, float):
        if not math.isfinite(result):
            raise FormulaError("#VALUE!", "FILTERXML numeric result is not finite")
        return 0.0 if result == 0 else float(result)
    if type(result) is str:
        return _coerce_xml_text_result(result)
    raise FormulaError("#VALUE!", "Unsupported FILTERXML result")
