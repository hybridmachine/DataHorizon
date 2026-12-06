# SPDX-License-Identifier: GPL-3.0-only
"""Functional programming (LET, LAMBDA, ISOMITTED, MAP, REDUCE, SCAN, BYROW, BYCOL, MAKEARRAY)
and analytical pivoting (GROUPBY, PIVOTBY) worksheet functions."""

import math
from typing import Any, Sequence

from ..temporal import Temporal, temporal_key, to_serial
from .arrays import (
    MAX_SPILL_CELLS,
    ArrayValue,
    broadcast_shapes,
    to_array,
    value_to_array,
)
from .coercion import bounded_text, bounded_text_size, scalar_text, to_number
from .errors import CELL_ERRORS, FormulaError
from .evaluator import RangeValue
from .lambda_env import (
    OMITTED,
    EtaFunctionValue,
    LambdaValue,
    capture_env,
    invoke_callable,
)
from .refs import ReferenceValue, is_cell_address
from .registry import SUPPORTED_FUNCTIONS, register_function

_NA_ERROR = FormulaError("#N/A")
_VALID_TOTAL_DEPTHS = frozenset((-2, -1, 0, 1, 2))
_VALID_FIELD_HEADERS = frozenset((0, 1, 2, 3))
_VALID_FIELD_RELATIONSHIPS = frozenset((0, 1))
_VALID_RELATIVE_TO = frozenset((0, 1, 2, 3, 4))


# ---------------------------------------------------------------------------
# Shared binding, callable, coercion, and sorting helpers
# ---------------------------------------------------------------------------


def _is_missing(node: tuple) -> bool:
    return node[0] == "missing"


def _validate_binding_name(node: tuple, seen: set[str], fn_name: str) -> str:
    """Validate a LET variable name or LAMBDA parameter AST node and return its uppercase identifier."""
    if node[0] != "name":
        raise FormulaError("#VALUE!", f"{fn_name} name must be a valid identifier")
    ident = node[1]
    upper = ident.upper()
    if upper in ("TRUE", "FALSE") or is_cell_address(ident):
        raise FormulaError("#VALUE!", f"Invalid {fn_name} identifier: {ident}")
    if upper in seen:
        raise FormulaError("#VALUE!", f"Duplicate {fn_name} identifier: {ident}")
    seen.add(upper)
    return upper


def _eval_callable(calc, node: tuple, sheet: str, *, expected_arity: int | None = None):
    """Evaluate a LAMBDA or eta-reduced function argument and validate optional parameter arity."""
    if _is_missing(node):
        raise FormulaError("#VALUE!", "Missing LAMBDA or function argument")
    callee = calc.evaluate(node, sheet)
    if isinstance(callee, FormulaError):
        raise callee
    if not isinstance(callee, (LambdaValue, EtaFunctionValue)):
        raise FormulaError("#VALUE!", "Expected a LAMBDA or function reference")
    if expected_arity is not None and isinstance(callee, LambdaValue):
        if len(callee.params) != expected_arity:
            raise FormulaError(
                "#VALUE!",
                f"LAMBDA must accept {expected_arity} parameter(s), got {len(callee.params)}",
            )
    return callee


def _format_scalar_for_totext(value: Any, *, strict: bool = False) -> str:
    if isinstance(value, FormulaError):
        return value.code
    if value is None:
        return ""
    if isinstance(value, Temporal):
        return str(value)
    if type(value) is str:
        if strict:
            return '"' + value.replace('"', '""') + '"'
        return value
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    if type(value) in (int, float):
        return scalar_text(value)
    raise FormulaError("#VALUE!", "Unsupported value for text conversion")


def _arraytotext_array(calc, arr: ArrayValue, *, strict: bool = False) -> str:
    """Concise/strict ARRAYTOTEXT formatting over an in-memory ArrayValue."""
    parts: list[str] = ["{"] if strict else []
    chars = 1 if strict else 0
    byte_count = 1 if strict else 0
    col_sep = "," if strict else ", "
    row_sep = ";" if strict else ", "
    col_sep_len = len(col_sep)
    row_sep_len = len(row_sep)

    for r_idx, row in enumerate(arr.rows):
        for c_idx, cell_val in enumerate(row):
            calc.check()
            if c_idx > 0:
                parts.append(col_sep)
                chars += col_sep_len
                byte_count += col_sep_len
            elif r_idx > 0:
                parts.append(row_sep)
                chars += row_sep_len
                byte_count += row_sep_len
            piece = _format_scalar_for_totext(cell_val, strict=strict)
            calc.text_work(piece)
            chars += len(piece)
            byte_count += len(piece.encode())
            bounded_text_size(chars + (1 if strict else 0), byte_count + (1 if strict else 0))
            parts.append(piece)
    if strict:
        parts.append("}")
    return "".join(parts)


def _invoke_raw(calc, callee: LambdaValue | EtaFunctionValue, arg_values: Sequence[Any], sheet: str) -> Any:
    """Invoke a LambdaValue or EtaFunctionValue, handling eta ARRAYTOTEXT over ArrayValue."""
    if (
        isinstance(callee, EtaFunctionValue)
        and callee.name == "ARRAYTOTEXT"
        and len(arg_values) in (1, 2)
        and isinstance(arg_values[0], ArrayValue)
    ):
        strict = False
        if len(arg_values) == 2 and arg_values[1] is not OMITTED:
            fmt = math.trunc(to_number(arg_values[1]))
            if fmt not in (0, 1):
                raise FormulaError("#VALUE!", "ARRAYTOTEXT format must be 0 or 1")
            strict = fmt == 1
        return _arraytotext_array(calc, arg_values[0], strict=strict)
    return invoke_callable(calc, callee, arg_values, sheet)


def _normalize_scalar_element(calc, value: Any, *, fn_name: str) -> Any:
    """Normalize a callable return value for insertion into an ArrayValue cell.

    Multi-cell arrays or multi-cell references raise ``#CALC!`` directly (nested arrays
    are forbidden by Excel). Single-cell arrays/references are unwrapped.
    """
    if value is OMITTED:
        return 0
    if isinstance(value, ArrayValue):
        if not value.is_scalar:
            raise FormulaError("#CALC!", f"{fn_name} lambda must return a single value, not an array")
        value = value.rows[0][0]
    elif isinstance(value, ReferenceValue):
        if not value.is_single_cell:
            raise FormulaError("#CALC!", f"{fn_name} lambda must return a single value, not a range")
        value = calc.deref_scalar(value, preserve_blank=True)
    elif isinstance(value, RangeValue):
        _, r1, c1, r2, c2 = value.scope
        if r1 != r2 or c1 != c2:
            raise FormulaError("#CALC!", f"{fn_name} lambda must return a single value, not a range")
        value = calc.cell(value.scope[0], r1, c1)
    elif isinstance(value, LambdaValue):
        raise FormulaError("#CALC!", "Lambda value cannot be an array element")
    elif isinstance(value, EtaFunctionValue):
        raise FormulaError("#NAME?", f"Unknown name: {value.name}")

    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return value
    if type(value) is float:
        if not math.isfinite(value):
            return FormulaError("#NUM!", "Non-finite result")
        if value == 0.0:
            return 0.0
    if isinstance(value, str):
        return bounded_text(value)
    return value


def _invoke_for_array_cell(
    calc,
    callee: LambdaValue | EtaFunctionValue,
    arg_values: Sequence[Any],
    sheet: str,
    *,
    fn_name: str,
) -> Any:
    """Invoke a callable for one cell of an output ArrayValue.

    Nested multi-cell arrays and uninvoked lambdas raise ``#CALC!`` immediately for the
    whole formula; ``#CYCLE!`` and ``#LIMIT!`` always propagate; ordinary per-cell errors
    (``#DIV/0!``, ``#VALUE!``, ``#N/A``, ``#NUM!``, etc.) become that cell's error value.
    """
    try:
        raw = _invoke_raw(calc, callee, arg_values, sheet)
    except OverflowError:
        return FormulaError("#NUM!", "Numeric overflow")
    except FormulaError as err:
        if err.code not in CELL_ERRORS:
            raise
        return err
    return _normalize_scalar_element(calc, raw, fn_name=fn_name)


def _optional_int_arg(
    calc,
    args: Sequence[tuple],
    idx: int,
    sheet: str,
    default: int | None,
    *,
    valid: frozenset[int] | None = None,
    label: str = "argument",
) -> int | None:
    if len(args) <= idx or _is_missing(args[idx]):
        return default
    raw = calc.scalar_value(args[idx], sheet)
    val = math.trunc(to_number(raw))
    if valid is not None and val not in valid:
        raise FormulaError("#VALUE!", f"Invalid {label}: {val}")
    return val


def _optional_sort_order(
    calc,
    args: Sequence[tuple],
    idx: int,
    sheet: str,
    max_col: int,
) -> list[int] | None:
    """Parse optional scalar or 1D array sort_order into a list of non-zero 1-based +/- indices."""
    if len(args) <= idx or _is_missing(args[idx]):
        return None
    arr = to_array(calc, args[idx], sheet)
    if arr.height != 1 and arr.width != 1:
        raise FormulaError("#VALUE!", "sort_order must be a scalar or 1D vector")
    indices: list[int] = []
    for item in arr.iter_flat():
        calc.check()
        if isinstance(item, FormulaError):
            raise item
        num = math.trunc(to_number(item))
        if num == 0 or abs(num) > max_col:
            raise FormulaError("#VALUE!", f"sort_order index {num} is out of range (1..{max_col})")
        indices.append(num)
    return indices


def _group_key_canonical(value: Any) -> tuple[str, Any]:
    """Canonical hashable grouping key matching Excel case-insensitive text and typed equality."""
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return ("error", value.code)
    if value is None:
        return ("blank", None)
    if type(value) is bool:
        return ("bool", value)
    if isinstance(value, Temporal):
        return ("temporal", temporal_key(value))
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite grouping key")
        return ("number", 0.0 if value == 0 else float(value))
    if type(value) is str:
        return ("text", value.casefold())
    raise FormulaError("#VALUE!", "Unsupported grouping key value")


def _display_label(value: Any) -> Any:
    """Display value for a group key or header cell (blank -> empty string)."""
    if value is None:
        return ""
    if type(value) is float and value == 0.0:
        return 0.0
    return value


class _DescStr:
    """Reverse-ordering wrapper for strings under descending Excel sort."""

    __slots__ = ("s",)

    def __init__(self, s: str):
        self.s = s

    def __lt__(self, other: "_DescStr") -> bool:
        return self.s > other.s

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _DescStr) and self.s == other.s


def _excel_sort_key(value: Any, *, descending: bool = False) -> tuple:
    """Total Excel sort key: Numbers/Temporals < Text < Booleans < Errors; Blanks/empty always last."""
    if value is None or value == "":
        return (1, 0, 0)
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        rank = 3
        sub: Any = _DescStr(value.code) if descending else value.code
        return (0, -rank if descending else rank, sub)
    if type(value) is bool:
        rank = 2
        bval = int(value)
        return (0, -rank if descending else rank, -bval if descending else bval)
    if isinstance(value, Temporal):
        rank = 0
        try:
            s = float(to_serial(value))
        except (ValueError, OverflowError):
            s = 0.0
        return (0, -rank if descending else rank, -s if descending else s)
    if type(value) in (int, float):
        rank = 0
        num = 0.0 if value == 0 else float(value)
        return (0, -rank if descending else rank, -num if descending else num)
    if type(value) is str:
        rank = 1
        folded = value.casefold()
        if descending:
            return (0, -rank, _DescStr(folded), _DescStr(value))
        return (0, rank, folded, value)
    return (0, -4 if descending else 4, 0)


def _auto_detect_headers(values_arr: ArrayValue) -> bool:
    """Excel heuristic: row 0 of values is text and row 1+ contains numeric/non-text data."""
    if values_arr.height < 2:
        return False
    first_row = values_arr.rows[0]
    if not all(type(cell) is str and cell != "" for cell in first_row):
        return False
    # Check row 1 (or any subsequent row) for numeric/temporal data.
    for r in range(1, values_arr.height):
        for cell in values_arr.rows[r]:
            if (type(cell) in (int, float) and type(cell) is not bool) or isinstance(cell, Temporal):
                return True
    return False


def _parse_filter_mask(
    calc,
    args: Sequence[tuple],
    idx: int,
    sheet: str,
    total_rows: int,
    start_row: int,
) -> list[int]:
    """Return filtered 0-based data row indices (relative to full input rows starting at ``start_row``)."""
    if len(args) <= idx or _is_missing(args[idx]):
        return list(range(start_row, total_rows))
    filt = to_array(calc, args[idx], sheet)
    if filt.width != 1:
        raise FormulaError("#VALUE!", "filter_array must be a single column")
    if filt.height != total_rows:
        raise FormulaError("#VALUE!", "filter_array must have the same number of rows as input data")
    kept: list[int] = []
    for r in range(start_row, total_rows):
        calc.check()
        v = filt.rows[r][0]
        if isinstance(v, FormulaError):
            raise v
        if v is None:
            continue
        if type(v) is bool:
            if v:
                kept.append(r)
        elif type(v) in (int, float):
            if not math.isfinite(v):
                raise FormulaError("#NUM!", "Non-finite value in filter_array")
            if v != 0:
                kept.append(r)
        else:
            raise FormulaError("#VALUE!", "filter_array elements must be Boolean or numeric")
    return kept


def _eval_pivot_callables(calc, node: tuple, sheet: str) -> list[LambdaValue | EtaFunctionValue]:
    """Evaluate the function argument for GROUPBY / PIVOTBY (single callable or 1D vector of callables)."""
    if _is_missing(node):
        raise FormulaError("#VALUE!", "Missing aggregation function argument")
    raw = calc.evaluate(node, sheet)
    if isinstance(raw, FormulaError):
        raise raw
    if isinstance(raw, (LambdaValue, EtaFunctionValue)):
        if isinstance(raw, LambdaValue) and len(raw.params) not in (1, 2):
            raise FormulaError(
                "#VALUE!",
                f"Aggregation LAMBDA must accept 1 or 2 parameters, got {len(raw.params)}",
            )
        return [raw]
    if isinstance(raw, ArrayValue):
        if raw.height != 1 and raw.width != 1:
            raise FormulaError("#VALUE!", "Function vector must be 1D")
        fns: list[LambdaValue | EtaFunctionValue] = []
        for elem in raw.iter_flat():
            if isinstance(elem, FormulaError):
                raise elem
            if not isinstance(elem, (LambdaValue, EtaFunctionValue)):
                raise FormulaError("#VALUE!", "Expected LAMBDA or function reference in function vector")
            if isinstance(elem, LambdaValue) and len(elem.params) not in (1, 2):
                raise FormulaError(
                    "#VALUE!",
                    f"Aggregation LAMBDA must accept 1 or 2 parameters, got {len(elem.params)}",
                )
            fns.append(elem)
        return fns
    raise FormulaError("#VALUE!", "Expected a LAMBDA or function reference")


def _callable_takes_two_args(callee: LambdaValue | EtaFunctionValue) -> bool:
    if isinstance(callee, EtaFunctionValue):
        return callee.name == "PERCENTOF"
    return len(callee.params) == 2


def _aggregate_group(
    calc,
    callee: LambdaValue | EtaFunctionValue,
    subset_vals: Sequence[Any],
    denom_vals: Sequence[Any] | None,
    sheet: str,
    *,
    fn_name: str,
) -> Any:
    """Invoke a GROUPBY / PIVOTBY aggregator over a 1-column vector of group values."""
    if not subset_vals:
        return ""
    sub_arr = ArrayValue(tuple((v,) for v in subset_vals))
    if _callable_takes_two_args(callee):
        if not denom_vals:
            return FormulaError("#DIV/0!", "Empty denominator")
        den_arr = ArrayValue(tuple((v,) for v in denom_vals))
        return _invoke_for_array_cell(calc, callee, (sub_arr, den_arr), sheet, fn_name=fn_name)
    return _invoke_for_array_cell(calc, callee, (sub_arr,), sheet, fn_name=fn_name)


# ---------------------------------------------------------------------------
# Hierarchical grouping tree shared by GROUPBY and PIVOTBY
# ---------------------------------------------------------------------------


class _GroupNode:
    __slots__ = ("depth", "display_tuple", "row_indices", "children", "parent_indices")

    def __init__(self, depth: int, display_tuple: tuple[Any, ...]):
        self.depth = depth
        self.display_tuple = display_tuple
        self.row_indices: list[int] = []
        self.children: dict[tuple[str, Any], "_GroupNode"] = {}
        self.parent_indices: list[int] = []


def _build_group_tree(
    calc,
    field_arr: ArrayValue | None,
    row_indices: Sequence[int],
) -> _GroupNode:
    """Build a multi-level grouping tree preserving first-seen display labels."""
    root = _GroupNode(0, ())
    root.row_indices = list(row_indices)
    root.parent_indices = root.row_indices
    if field_arr is None:
        return root
    num_levels = field_arr.width
    for r_idx in row_indices:
        calc.check()
        row = field_arr.rows[r_idx]
        node = root
        for lvl in range(num_levels):
            raw_val = row[lvl]
            ckey = _group_key_canonical(raw_val)
            child = node.children.get(ckey)
            if child is None:
                child = _GroupNode(lvl + 1, node.display_tuple + (_display_label(raw_val),))
                child.parent_indices = node.row_indices
                node.children[ckey] = child
            child.row_indices.append(r_idx)
            node = child
    return root


def _emit_tree_specs(
    node: _GroupNode,
    max_depth: int,
    *,
    total_depth: int,
    sort_children_fn,
    out: list[tuple[str, tuple[Any, ...], list[int], list[int]]],
) -> None:
    """Flatten a _GroupNode hierarchy into ordered (kind, display_tuple, indices, parent_indices) specs."""
    emit_subtotals = total_depth in (2, -2)
    emit_grand = total_depth in (1, 2, -1, -2)
    totals_top = total_depth < 0

    if max_depth == 0:
        out.append(("detail", (), node.row_indices, node.row_indices))
        return

    grand_label = ("Total",) + ("",) * (max_depth - 1)
    if emit_grand and totals_top:
        out.append(("total", grand_label, node.row_indices, node.row_indices))

    def _walk(cur: _GroupNode) -> None:
        if cur.depth == max_depth:
            out.append(("detail", cur.display_tuple, cur.row_indices, cur.parent_indices))
            return
        if cur.depth > 0 and emit_subtotals and totals_top:
            pad_label = cur.display_tuple + ("",) * (max_depth - cur.depth)
            out.append(("subtotal", pad_label, cur.row_indices, cur.parent_indices))
        for child in sort_children_fn(cur):
            _walk(child)
        if cur.depth > 0 and emit_subtotals and not totals_top:
            pad_label = cur.display_tuple + ("",) * (max_depth - cur.depth)
            out.append(("subtotal", pad_label, cur.row_indices, cur.parent_indices))

    _walk(node)

    if emit_grand and not totals_top:
        out.append(("total", grand_label, node.row_indices, node.row_indices))


# ---------------------------------------------------------------------------
# 1. LET
# ---------------------------------------------------------------------------


@register_function(
    "LET",
    min_args=3,
    max_args=253,
    signature="LET(name1, name_value1[, name2, name_value2, …], calculation)",
    summary="Assign names to intermediate calculation results and evaluate a final expression.",
    rules=(
        "Requires an odd number of arguments (at least 3, up to 253). Names must be valid identifiers "
        "(not cell addresses, TRUE/FALSE, or duplicates within the same LET; #VALUE! otherwise). "
        "Bindings evaluate left-to-right so later values and closures may reference earlier names. "
        "Cell errors in unused bindings do not raise unless referenced; #CYCLE! and #LIMIT! always propagate."
    ),
    category="Logical",
    example=("=LET(x,5,y,x+3,x*y)", 40),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_let(calc, args, sheet):
    if len(args) < 3 or len(args) % 2 == 0:
        raise FormulaError("#VALUE!", "LET requires an odd number of arguments (at least 3)")
    seen: set[str] = set()
    names: list[str] = []
    for idx in range(0, len(args) - 1, 2):
        names.append(_validate_binding_name(args[idx], seen, "LET"))
    calc_node = args[-1]
    if _is_missing(calc_node):
        raise FormulaError("#VALUE!", "Missing calculation argument in LET")

    frame: dict[str, Any] = {}
    calc.env_stack.append(frame)
    try:
        for pair_idx, upper in enumerate(names):
            calc.check()
            val_node = args[pair_idx * 2 + 1]
            if _is_missing(val_node):
                raise FormulaError("#VALUE!", "Missing value argument in LET")
            if val_node[0] in ("range", "union", "intersect"):
                val: Any = ReferenceValue(calc.resolve_areas(val_node, sheet))
            else:
                try:
                    val = calc.evaluate(val_node, sheet)
                except FormulaError as err:
                    if err.code not in CELL_ERRORS:
                        raise
                    val = err
            frame[upper] = val
        return calc.evaluate(calc_node, sheet)
    finally:
        calc.env_stack.pop()


# ---------------------------------------------------------------------------
# 2. LAMBDA
# ---------------------------------------------------------------------------


@register_function(
    "LAMBDA",
    min_args=1,
    max_args=254,
    signature="LAMBDA([parameter1, …], calculation)",
    summary="Create a reusable, lexically scoped custom function value.",
    rules=(
        "1–254 arguments: zero or more parameter names followed by a calculation expression. "
        "Parameter names must be distinct valid identifiers (not cell addresses or TRUE/FALSE; #VALUE! otherwise). "
        "Captures the active lexical LET/LAMBDA closure at creation time. Invoke immediately via LAMBDA(...)(args), "
        "bind inside LET, or pass to MAP/REDUCE/SCAN/BYROW/BYCOL/MAKEARRAY/GROUPBY/PIVOTBY. "
        "Returning an uninvoked LAMBDA as a cell result raises #CALC!."
    ),
    category="Logical",
    example=("=LAMBDA(x,x*2)(5)", 10),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_lambda(calc, args, sheet):
    body_node = args[-1]
    if _is_missing(body_node):
        raise FormulaError("#VALUE!", "Missing calculation argument in LAMBDA")
    seen: set[str] = set()
    params = [_validate_binding_name(node, seen, "LAMBDA") for node in args[:-1]]
    closure = capture_env(calc)
    return LambdaValue(params, body_node, closure, sheet)


# ---------------------------------------------------------------------------
# 3. ISOMITTED
# ---------------------------------------------------------------------------


@register_function(
    "ISOMITTED",
    min_args=1,
    max_args=1,
    signature="ISOMITTED(argument)",
    summary="Return TRUE if a LAMBDA parameter was omitted by the caller, FALSE otherwise.",
    rules=(
        "One argument. Returns TRUE when the argument evaluates to the omitted-parameter sentinel "
        "(an omitted trailing or empty-slot argument in a LAMBDA call) and FALSE for any supplied value, "
        "including blank cells, zero, empty text, or ordinary cell errors. #CYCLE! and #LIMIT! always propagate."
    ),
    category="Information",
    example=("=LAMBDA(x,y,IF(ISOMITTED(y),x*2,x+y))(5)", 10),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_isomitted(calc, args, sheet):
    node = args[0]
    if _is_missing(node):
        return True
    if node[0] == "name":
        upper = node[1].upper()
        for frame in reversed(calc.env_stack):
            if upper in frame:
                return frame[upper] is OMITTED
        if upper in SUPPORTED_FUNCTIONS:
            return False
        raise FormulaError("#NAME?", f"Unknown name: {node[1]}")
    if node[0] in ("range", "union", "intersect"):
        return False
    try:
        val = calc.evaluate(node, sheet)
    except FormulaError as err:
        if err.code not in CELL_ERRORS:
            raise
        return False
    return val is OMITTED


# ---------------------------------------------------------------------------
# 4. MAP
# ---------------------------------------------------------------------------


@register_function(
    "MAP",
    min_args=2,
    max_args=255,
    signature="MAP(array1[, array2, …], lambda)",
    summary="Apply a LAMBDA or eta-reduced function element-wise across one or more arrays.",
    rules=(
        "2–255 arguments: one or more array/range/scalar inputs followed by a LAMBDA (accepting one parameter "
        "per input array) or eta-reduced function. Broadcasts input array shapes using Excel rules (#N/A fills "
        "non-unit mismatches). Each invocation must return a single scalar (#CALC! for multi-cell array returns). "
        "Per-cell errors populate their corresponding output cells; #CYCLE! and #LIMIT! always propagate."
    ),
    category="Logical",
    example=("=SUM(MAP({1,2,3},LAMBDA(x,x*x)))", 14),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_map(calc, args, sheet):
    arr_nodes = args[:-1]
    callee = _eval_callable(calc, args[-1], sheet, expected_arity=len(arr_nodes))
    arrays: list[ArrayValue] = []
    for node in arr_nodes:
        if _is_missing(node):
            raise FormulaError("#VALUE!", "Missing array argument in MAP")
        arrays.append(to_array(calc, node, sheet))

    out_h, out_w = broadcast_shapes([a.shape for a in arrays])
    dims = [(a.height, a.width, a.rows) for a in arrays]
    out_rows: list[tuple[Any, ...]] = []
    for r in range(out_h):
        row_vals: list[Any] = []
        for c in range(out_w):
            calc.check()
            elems: list[Any] = []
            for h, w, rows in dims:
                if h == 1:
                    rr = 0
                elif r < h:
                    rr = r
                else:
                    rr = -1
                if rr < 0:
                    elem: Any = _NA_ERROR
                elif w == 1:
                    elem = rows[rr][0]
                elif c < w:
                    elem = rows[rr][c]
                else:
                    elem = _NA_ERROR
                elems.append(elem)
            row_vals.append(_invoke_for_array_cell(calc, callee, elems, sheet, fn_name="MAP"))
        out_rows.append(tuple(row_vals))
    return ArrayValue(out_rows)


# ---------------------------------------------------------------------------
# 5. REDUCE
# ---------------------------------------------------------------------------


@register_function(
    "REDUCE",
    min_args=3,
    max_args=3,
    signature="REDUCE([initial_value], array, lambda)",
    summary="Fold an array row-major into a single accumulated value using a two-argument LAMBDA.",
    rules=(
        "Three positional arguments: optional initial_value (omitted defaults to blank, coercing to 0 in "
        "arithmetic or empty text in concatenation), an array/range, and a 2-parameter LAMBDA(accumulator, value) "
        "or compatible eta-reduced function. Iterates row-major and returns the final accumulator value."
    ),
    category="Logical",
    example=("=REDUCE(0,{1,2,3,4},LAMBDA(a,v,a+v))", 10),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_reduce(calc, args, sheet):
    if _is_missing(args[1]):
        raise FormulaError("#VALUE!", "Missing array argument in REDUCE")
    callee = _eval_callable(calc, args[2], sheet, expected_arity=2)

    if _is_missing(args[0]):
        acc: Any = None
    elif args[0][0] in ("range", "union", "intersect"):
        acc = to_array(calc, args[0], sheet)
    else:
        try:
            acc = calc.evaluate(args[0], sheet)
        except FormulaError as err:
            if err.code not in CELL_ERRORS:
                raise
            acc = err

    arr = to_array(calc, args[1], sheet)
    for row in arr.rows:
        for item in row:
            calc.check()
            try:
                acc = _invoke_raw(calc, callee, (acc, item), sheet)
            except OverflowError:
                acc = FormulaError("#NUM!", "Numeric overflow")
            except FormulaError as err:
                if err.code not in CELL_ERRORS:
                    raise
                acc = err
    if isinstance(acc, FormulaError):
        raise acc
    if type(acc) is float:
        if not math.isfinite(acc):
            raise FormulaError("#NUM!", "Non-finite REDUCE result")
        if acc == 0.0:
            return 0.0
    return acc


# ---------------------------------------------------------------------------
# 6. SCAN
# ---------------------------------------------------------------------------


@register_function(
    "SCAN",
    min_args=3,
    max_args=3,
    signature="SCAN([initial_value], array, lambda)",
    summary="Fold an array row-major and return a same-shaped array of every intermediate accumulator.",
    rules=(
        "Three positional arguments: optional initial_value (omitted defaults to blank, coercing to 0 in "
        "arithmetic or empty text in concatenation), an array/range, and a 2-parameter LAMBDA(accumulator, value) "
        "or compatible eta-reduced function. Returns an array with the same dimensions as array; each step must "
        "produce a single scalar (#CALC! for nested multi-cell array returns)."
    ),
    category="Logical",
    example=("=SUM(SCAN(0,{1,2,3},LAMBDA(a,v,a+v)))", 10),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_scan(calc, args, sheet):
    if _is_missing(args[1]):
        raise FormulaError("#VALUE!", "Missing array argument in SCAN")
    callee = _eval_callable(calc, args[2], sheet, expected_arity=2)

    if _is_missing(args[0]):
        acc: Any = None
    elif args[0][0] in ("range", "union", "intersect"):
        init_arr = to_array(calc, args[0], sheet)
        if not init_arr.is_scalar:
            raise FormulaError("#VALUE!", "SCAN initial_value must be a scalar")
        acc = init_arr.rows[0][0]
    else:
        try:
            acc = calc.evaluate(args[0], sheet)
        except FormulaError as err:
            if err.code not in CELL_ERRORS:
                raise
            acc = err

    arr = to_array(calc, args[1], sheet)
    out_rows: list[tuple[Any, ...]] = []
    for row in arr.rows:
        out_row: list[Any] = []
        for item in row:
            calc.check()
            acc = _invoke_for_array_cell(calc, callee, (acc, item), sheet, fn_name="SCAN")
            out_row.append(acc)
        out_rows.append(tuple(out_row))
    return ArrayValue(out_rows)


# ---------------------------------------------------------------------------
# 7. BYROW & 8. BYCOL
# ---------------------------------------------------------------------------


@register_function(
    "BYROW",
    min_args=2,
    max_args=2,
    signature="BYROW(array, lambda)",
    summary="Apply a LAMBDA or eta-reduced function to each row of an array, returning a column vector.",
    rules=(
        "Two arguments: an array/range and a 1-parameter LAMBDA(row, …) or eta-reduced aggregate function "
        "(such as SUM, AVERAGE, MAX, MIN, COUNT, COUNTA, MEDIAN, CONCAT). Passes each row as a 1×W array "
        "and returns an H×1 array. Raises #CALC! if any row invocation returns a multi-cell array."
    ),
    category="Logical",
    example=("=SUM(BYROW({1,2;3,4},SUM))", 10),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_byrow(calc, args, sheet):
    if _is_missing(args[0]):
        raise FormulaError("#VALUE!", "Missing array argument in BYROW")
    callee = _eval_callable(calc, args[1], sheet, expected_arity=1)
    arr = to_array(calc, args[0], sheet)
    out_rows: list[tuple[Any, ...]] = []
    for row_vals in arr.rows:
        calc.check()
        row_slice = ArrayValue((row_vals,))
        res = _invoke_for_array_cell(calc, callee, (row_slice,), sheet, fn_name="BYROW")
        out_rows.append((res,))
    return ArrayValue(out_rows)


@register_function(
    "BYCOL",
    min_args=2,
    max_args=2,
    signature="BYCOL(array, lambda)",
    summary="Apply a LAMBDA or eta-reduced function to each column of an array, returning a row vector.",
    rules=(
        "Two arguments: an array/range and a 1-parameter LAMBDA(col, …) or eta-reduced aggregate function "
        "(such as SUM, AVERAGE, MAX, MIN, COUNT, COUNTA, MEDIAN, CONCAT). Passes each column as an H×1 array "
        "and returns a 1×W array. Raises #CALC! if any column invocation returns a multi-cell array."
    ),
    category="Logical",
    example=("=SUM(BYCOL({1,2;3,4},MAX))", 7),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_bycol(calc, args, sheet):
    if _is_missing(args[0]):
        raise FormulaError("#VALUE!", "Missing array argument in BYCOL")
    callee = _eval_callable(calc, args[1], sheet, expected_arity=1)
    arr = to_array(calc, args[0], sheet)
    out_row: list[Any] = []
    for c in range(arr.width):
        calc.check()
        col_slice = ArrayValue(tuple((arr.rows[r][c],) for r in range(arr.height)))
        res = _invoke_for_array_cell(calc, callee, (col_slice,), sheet, fn_name="BYCOL")
        out_row.append(res)
    return ArrayValue((tuple(out_row),))


# ---------------------------------------------------------------------------
# 9. MAKEARRAY
# ---------------------------------------------------------------------------


@register_function(
    "MAKEARRAY",
    min_args=3,
    max_args=3,
    signature="MAKEARRAY(rows, cols, lambda)",
    summary="Generate an array of specified dimensions by invoking a LAMBDA(row, col) at each 1-based coordinate.",
    rules=(
        "Three arguments: rows >= 1, cols >= 1 (truncated toward zero; #VALUE! if < 1; #LIMIT! if rows*cols "
        "exceeds 65,536 cells), and a 2-parameter LAMBDA(r, c, …) or compatible eta-reduced function. "
        "Invokes the callable with 1-based (row, col) indices; raises #CALC! if any cell returns a multi-cell array."
    ),
    category="Logical",
    example=("=SUM(MAKEARRAY(2,3,LAMBDA(r,c,r*c)))", 18),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_makearray(calc, args, sheet):
    if _is_missing(args[0]) or _is_missing(args[1]):
        raise FormulaError("#VALUE!", "Missing dimension argument in MAKEARRAY")
    rows = math.trunc(to_number(calc.scalar_value(args[0], sheet)))
    cols = math.trunc(to_number(calc.scalar_value(args[1], sheet)))
    if rows < 1 or cols < 1:
        raise FormulaError("#VALUE!", "MAKEARRAY rows and cols must be at least 1")
    if rows * cols > MAX_SPILL_CELLS:
        raise FormulaError(
            "#LIMIT!",
            f"MAKEARRAY size {rows}x{cols} exceeds maximum of {MAX_SPILL_CELLS:,} cells",
        )
    callee = _eval_callable(calc, args[2], sheet, expected_arity=2)
    out_rows: list[tuple[Any, ...]] = []
    for r in range(1, rows + 1):
        row_vals: list[Any] = []
        for c in range(1, cols + 1):
            calc.check()
            row_vals.append(_invoke_for_array_cell(calc, callee, (r, c), sheet, fn_name="MAKEARRAY"))
        out_rows.append(tuple(row_vals))
    return ArrayValue(out_rows)


# ---------------------------------------------------------------------------
# 10. GROUPBY
# ---------------------------------------------------------------------------

_GROUPBY_EXAMPLE = [
    {"row": 1, "col": 2, "source": "A", "kind": "text"},
    {"row": 2, "col": 2, "source": "B", "kind": "text"},
    {"row": 3, "col": 2, "source": "A", "kind": "text"},
    {"row": 4, "col": 2, "source": "B", "kind": "text"},
    {"row": 1, "col": 3, "source": "10"},
    {"row": 2, "col": 3, "source": "20"},
    {"row": 3, "col": 3, "source": "30"},
    {"row": 4, "col": 3, "source": "40"},
]


@register_function(
    "GROUPBY",
    min_args=3,
    max_args=8,
    signature="GROUPBY(row_fields, values, function[, field_headers[, total_depth[, sort_order[, filter_array[, field_relationship]]]]])",
    summary="Group rows by one or more key columns and aggregate corresponding value columns.",
    rules=(
        "3–8 arguments. row_fields and values must have equal row counts (#VALUE! otherwise). "
        "function may be an eta-reduced aggregator (SUM, AVERAGE, COUNT, COUNTA, MAX, MIN, PRODUCT, MEDIAN, "
        "STDEV.S, STDEV.P, VAR.S, VAR.P, PERCENTOF, CONCAT, ARRAYTOTEXT) or custom LAMBDA. "
        "field_headers: 0=No, 1=Yes don't show, 2=No generate, 3=Yes show (default auto-detects text row 1 + numeric row 2+). "
        "total_depth: 0=none, 1=grand total bottom (default), 2=grand & subtotals bottom, -1=grand top, -2=grand & subtotals top. "
        "sort_order: 1-based output column index (positive asc, negative desc; default sorts asc by row_fields). "
        "filter_array: optional 1D boolean/numeric column filtering input rows before grouping (#CALC! if none remain). "
        "field_relationship: 0=hierarchy (default), 1=flat table sort."
    ),
    category="Lookup and reference",
    example=("=SUM(GROUPBY(B1:B4,C1:C4,SUM,0,0))", 100, _GROUPBY_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_groupby(calc, args, sheet):
    if _is_missing(args[0]) or _is_missing(args[1]):
        raise FormulaError("#VALUE!", "GROUPBY requires row_fields and values")
    row_fields = to_array(calc, args[0], sheet)
    values_arr = to_array(calc, args[1], sheet)
    if row_fields.height != values_arr.height:
        raise FormulaError("#VALUE!", "GROUPBY row_fields and values must have the same number of rows")

    callables = _eval_pivot_callables(calc, args[2], sheet)
    n_rows = row_fields.height
    k_r = row_fields.width
    k_v = values_arr.width
    k_fn = len(callables)
    n_val_cols = k_v * k_fn
    total_cols = k_r + n_val_cols

    # field_headers
    fh_explicit = _optional_int_arg(calc, args, 3, sheet, None, valid=_VALID_FIELD_HEADERS, label="field_headers")
    if fh_explicit is None:
        if _auto_detect_headers(values_arr):
            has_input_headers = True
            show_headers = n_val_cols > 1
            generate_headers = False
        else:
            has_input_headers = False
            show_headers = False
            generate_headers = False
    else:
        has_input_headers = fh_explicit in (1, 3)
        show_headers = fh_explicit in (2, 3)
        generate_headers = fh_explicit == 2

    start_row = 1 if has_input_headers else 0
    if start_row >= n_rows:
        raise FormulaError("#CALC!", "GROUPBY has no data rows after header row")

    total_depth = _optional_int_arg(calc, args, 4, sheet, 1, valid=_VALID_TOTAL_DEPTHS, label="total_depth")
    assert total_depth is not None
    if total_depth in (2, -2) and k_r < 2:
        raise FormulaError("#VALUE!", "GROUPBY subtotals require at least 2 row_fields columns")

    sort_order = _optional_sort_order(calc, args, 5, sheet, total_cols)
    kept_indices = _parse_filter_mask(calc, args, 6, sheet, n_rows, start_row)
    if not kept_indices:
        raise FormulaError("#CALC!", "GROUPBY filter excluded all rows")

    field_rel = _optional_int_arg(calc, args, 7, sheet, 0, valid=_VALID_FIELD_RELATIONSHIPS, label="field_relationship")
    assert field_rel is not None
    if field_rel == 1 and total_depth in (2, -2):
        raise FormulaError("#VALUE!", "GROUPBY field_relationship=1 (table) cannot be combined with subtotals")

    # Pre-extract per-column values for all filtered rows (used as denominator for PERCENTOF).
    all_col_vals = [[values_arr.rows[r][vc] for r in kept_indices] for vc in range(k_v)]

    agg_cache: dict[tuple[int, ...], tuple[Any, ...]] = {}

    def _compute_agg(indices: Sequence[int]) -> tuple[Any, ...]:
        cache_key = tuple(indices)
        cached = agg_cache.get(cache_key)
        if cached is not None:
            return cached
        res: list[Any] = []
        for fn in callables:
            for vc in range(k_v):
                calc.check()
                subset = [values_arr.rows[r][vc] for r in indices]
                res.append(_aggregate_group(calc, fn, subset, all_col_vals[vc], sheet, fn_name="GROUPBY"))
        out_t = tuple(res)
        agg_cache[cache_key] = out_t
        return out_t

    tree = _build_group_tree(calc, row_fields, kept_indices)

    effective_sort = sort_order if sort_order is not None else list(range(1, k_r + 1))

    def _sort_children(parent: _GroupNode) -> list[_GroupNode]:
        lvl = parent.depth  # 0-based level of child key
        children = list(parent.children.values())

        def _child_key(child: _GroupNode) -> tuple:
            parts: list[Any] = []
            for s in effective_sort:
                desc = s < 0
                col1 = abs(s)
                if col1 <= k_r:
                    if col1 - 1 == lvl:
                        parts.append(_excel_sort_key(child.display_tuple[lvl], descending=desc))
                else:
                    val_idx = col1 - k_r - 1
                    agg_val = _compute_agg(child.row_indices)[val_idx]
                    parts.append(_excel_sort_key(agg_val, descending=desc))
            parts.append(_excel_sort_key(child.display_tuple[lvl], descending=False))
            return tuple(parts)

        children.sort(key=_child_key)
        return children

    output_rows: list[tuple[Any, ...]] = []

    # Optional header row
    if show_headers:
        if generate_headers:
            r_hdrs = [f"Row Field {i + 1}" for i in range(k_r)]
            v_hdrs: list[Any] = []
            for f_idx, fn in enumerate(callables):
                fn_label = fn.name if isinstance(fn, EtaFunctionValue) else f"Function {f_idx + 1}"
                for vc in range(k_v):
                    v_hdrs.append(f"Value {vc + 1}" if k_fn == 1 else f"{fn_label} - Value {vc + 1}")
        else:
            r_hdrs = [_display_label(row_fields.rows[0][i]) for i in range(k_r)]
            v_hdrs = []
            for f_idx, fn in enumerate(callables):
                fn_label = fn.name if isinstance(fn, EtaFunctionValue) else f"Function {f_idx + 1}"
                for vc in range(k_v):
                    base = _display_label(values_arr.rows[0][vc])
                    v_hdrs.append(base if k_fn == 1 else (f"{fn_label} of {base}" if base else fn_label))
        output_rows.append(tuple(r_hdrs) + tuple(v_hdrs))

    if field_rel == 1:
        # Flat table mode (no subtotals).
        specs: list[tuple[str, tuple[Any, ...], list[int], list[int]]] = []
        _emit_tree_specs(tree, k_r, total_depth=0, sort_children_fn=lambda n: list(n.children.values()), out=specs)
        detail_rows = [(*labels, *_compute_agg(idxs)) for _, labels, idxs, _ in specs]

        def _flat_key(row: tuple[Any, ...]) -> tuple:
            parts = [_excel_sort_key(row[abs(s) - 1], descending=(s < 0)) for s in effective_sort]
            for i in range(k_r):
                parts.append(_excel_sort_key(row[i], descending=False))
            return tuple(parts)

        detail_rows.sort(key=_flat_key)
        grand_row = ("Total",) + ("",) * (k_r - 1) + _compute_agg(kept_indices)
        if total_depth == -1:
            output_rows.append(grand_row)
            output_rows.extend(detail_rows)
        elif total_depth == 1:
            output_rows.extend(detail_rows)
            output_rows.append(grand_row)
        else:
            output_rows.extend(detail_rows)
    else:
        specs = []
        _emit_tree_specs(tree, k_r, total_depth=total_depth, sort_children_fn=_sort_children, out=specs)
        if (len(output_rows) + len(specs)) * total_cols > MAX_SPILL_CELLS:
            raise FormulaError("#LIMIT!", f"GROUPBY output exceeds maximum of {MAX_SPILL_CELLS:,} cells")
        for _, labels, idxs, _ in specs:
            calc.check()
            output_rows.append(labels + _compute_agg(idxs))

    return ArrayValue(output_rows)


# ---------------------------------------------------------------------------
# 11. PIVOTBY
# ---------------------------------------------------------------------------

_PIVOTBY_EXAMPLE = [
    {"row": 1, "col": 2, "source": "East", "kind": "text"},
    {"row": 2, "col": 2, "source": "East", "kind": "text"},
    {"row": 3, "col": 2, "source": "West", "kind": "text"},
    {"row": 4, "col": 2, "source": "West", "kind": "text"},
    {"row": 1, "col": 3, "source": "Q1", "kind": "text"},
    {"row": 2, "col": 3, "source": "Q2", "kind": "text"},
    {"row": 3, "col": 3, "source": "Q1", "kind": "text"},
    {"row": 4, "col": 3, "source": "Q2", "kind": "text"},
    {"row": 1, "col": 4, "source": "10"},
    {"row": 2, "col": 4, "source": "20"},
    {"row": 3, "col": 4, "source": "30"},
    {"row": 4, "col": 4, "source": "40"},
]


@register_function(
    "PIVOTBY",
    min_args=4,
    max_args=11,
    signature="PIVOTBY(row_fields, col_fields, values, function[, field_headers[, row_total_depth[, row_sort_order[, col_total_depth[, col_sort_order[, filter_array[, relative_to]]]]]]])",
    summary="Cross-tabulate data across row and column grouping fields with totals, subtotals, sorting, and filtering.",
    rules=(
        "4–11 arguments. row_fields and/or col_fields may be omitted; any provided field array must match "
        "values row count (#VALUE! otherwise). Supports eta-reduced aggregators (SUM, AVERAGE, COUNT, COUNTA, "
        "MAX, MIN, PRODUCT, MEDIAN, STDEV.S, STDEV.P, VAR.S, VAR.P, PERCENTOF, CONCAT, ARRAYTOTEXT) and custom LAMBDA. "
        "field_headers: 0=No, 1=Yes don't show, 2=No generate, 3=Yes show (default auto-detect). "
        "row_total_depth / col_total_depth: 0=none, 1=grand total (default when field provided), 2=grand & subtotals, "
        "-1=grand total at top/left, -2=grand & subtotals at top/left. "
        "row_sort_order / col_sort_order: 1-based positive (asc) or negative (desc) index. "
        "filter_array: optional 1D column filter (#CALC! if all rows excluded). "
        "relative_to (for PERCENTOF): 0=column totals (default), 1=row totals, 2=grand total, 3=parent col, 4=parent row."
    ),
    category="Lookup and reference",
    example=("=SUM(PIVOTBY(B1:B4,C1:C4,D1:D4,SUM,0,0,,0))", 100, _PIVOTBY_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_pivotby(calc, args, sheet):
    if _is_missing(args[2]):
        raise FormulaError("#VALUE!", "PIVOTBY requires values")
    values_arr = to_array(calc, args[2], sheet)
    n_rows = values_arr.height

    row_fields = None if _is_missing(args[0]) else to_array(calc, args[0], sheet)
    col_fields = None if _is_missing(args[1]) else to_array(calc, args[1], sheet)
    if row_fields is not None and row_fields.height != n_rows:
        raise FormulaError("#VALUE!", "PIVOTBY row_fields and values must have the same number of rows")
    if col_fields is not None and col_fields.height != n_rows:
        raise FormulaError("#VALUE!", "PIVOTBY col_fields and values must have the same number of rows")

    callables = _eval_pivot_callables(calc, args[3], sheet)
    k_r = row_fields.width if row_fields is not None else 0
    k_c = col_fields.width if col_fields is not None else 0
    k_v = values_arr.width
    k_fn = len(callables)
    n_val_per_col = k_v * k_fn

    # field_headers
    fh_explicit = _optional_int_arg(calc, args, 4, sheet, None, valid=_VALID_FIELD_HEADERS, label="field_headers")
    if fh_explicit is None:
        if _auto_detect_headers(values_arr):
            has_input_headers = True
            show_headers = n_val_per_col > 1
            generate_headers = False
        else:
            has_input_headers = False
            show_headers = False
            generate_headers = False
    else:
        has_input_headers = fh_explicit in (1, 3)
        show_headers = fh_explicit in (2, 3)
        generate_headers = fh_explicit == 2

    start_row = 1 if has_input_headers else 0
    if start_row >= n_rows:
        raise FormulaError("#CALC!", "PIVOTBY has no data rows after header row")

    default_row_td = 1 if k_r > 0 else 0
    default_col_td = 1 if k_c > 0 else 0
    row_td = _optional_int_arg(calc, args, 5, sheet, default_row_td, valid=_VALID_TOTAL_DEPTHS, label="row_total_depth")
    col_td = _optional_int_arg(calc, args, 7, sheet, default_col_td, valid=_VALID_TOTAL_DEPTHS, label="col_total_depth")
    assert row_td is not None and col_td is not None

    if row_td in (2, -2) and k_r < 2:
        raise FormulaError("#VALUE!", "PIVOTBY row subtotals require at least 2 row_fields columns")
    if col_td in (2, -2) and k_c < 2:
        raise FormulaError("#VALUE!", "PIVOTBY column subtotals require at least 2 col_fields columns")
    if k_r == 0:
        row_td = 0
    if k_c == 0:
        col_td = 0

    kept_indices = _parse_filter_mask(calc, args, 9, sheet, n_rows, start_row)
    if not kept_indices:
        raise FormulaError("#CALC!", "PIVOTBY filter excluded all rows")

    relative_to = _optional_int_arg(calc, args, 10, sheet, 0, valid=_VALID_RELATIVE_TO, label="relative_to")
    assert relative_to is not None

    row_tree = _build_group_tree(calc, row_fields, kept_indices)
    col_tree = _build_group_tree(calc, col_fields, kept_indices)

    # First pass to know the number of row/col slots for sort_order validation.
    raw_row_specs: list[tuple[str, tuple[Any, ...], list[int], list[int]]] = []
    _emit_tree_specs(
        row_tree,
        k_r,
        total_depth=row_td,
        sort_children_fn=lambda n: sorted(
            n.children.values(),
            key=lambda ch: _excel_sort_key(ch.display_tuple[n.depth], descending=False),
        ),
        out=raw_row_specs,
    )
    raw_col_specs: list[tuple[str, tuple[Any, ...], list[int], list[int]]] = []
    _emit_tree_specs(
        col_tree,
        k_c,
        total_depth=col_td,
        sort_children_fn=lambda n: sorted(
            n.children.values(),
            key=lambda ch: _excel_sort_key(ch.display_tuple[n.depth], descending=False),
        ),
        out=raw_col_specs,
    )

    val_header_rows = 1 if show_headers else 0
    header_rows = k_c + val_header_rows
    total_out_cols = k_r + len(raw_col_specs) * n_val_per_col
    total_out_rows_for_col_sort = header_rows + len(raw_row_specs)

    row_sort = _optional_sort_order(calc, args, 6, sheet, max(1, total_out_cols))
    col_sort = _optional_sort_order(calc, args, 8, sheet, max(1, total_out_rows_for_col_sort))

    def _cell_agg(
        r_indices: Sequence[int],
        r_parent: Sequence[int],
        c_indices: Sequence[int],
        c_parent: Sequence[int],
        fn_idx: int,
        vc: int,
    ) -> Any:
        c_set = set(c_indices)
        inter = [idx for idx in r_indices if idx in c_set]
        if not inter:
            return ""
        fn = callables[fn_idx]
        subset = [values_arr.rows[idx][vc] for idx in inter]
        denom: list[Any] | None = None
        if _callable_takes_two_args(fn):
            if relative_to == 0:
                d_idxs = c_indices
            elif relative_to == 1:
                d_idxs = r_indices
            elif relative_to == 2:
                d_idxs = kept_indices
            elif relative_to == 3:
                d_idxs = c_parent if c_parent else kept_indices
            else:
                d_idxs = r_parent if r_parent else kept_indices
            denom = [values_arr.rows[idx][vc] for idx in d_idxs]
        return _aggregate_group(calc, fn, subset, denom, sheet, fn_name="PIVOTBY")

    # Determine column ordering.
    eff_col_sort = col_sort if col_sort is not None else list(range(1, k_c + 1))

    def _sort_col_children(parent: _GroupNode) -> list[_GroupNode]:
        lvl = parent.depth
        children = list(parent.children.values())

        def _ckey(child: _GroupNode) -> tuple:
            parts: list[Any] = []
            for s in eff_col_sort:
                desc = s < 0
                r1 = abs(s)
                if r1 <= k_c:
                    if r1 - 1 == lvl:
                        parts.append(_excel_sort_key(child.display_tuple[lvl], descending=desc))
                elif r1 > header_rows:
                    body_idx = r1 - header_rows - 1
                    _, _, r_idxs, r_par = raw_row_specs[body_idx]
                    val = _cell_agg(r_idxs, r_par, child.row_indices, child.parent_indices, 0, 0)
                    parts.append(_excel_sort_key(val, descending=desc))
            parts.append(_excel_sort_key(child.display_tuple[lvl], descending=False))
            return tuple(parts)

        children.sort(key=_ckey)
        return children

    col_specs: list[tuple[str, tuple[Any, ...], list[int], list[int]]] = []
    _emit_tree_specs(col_tree, k_c, total_depth=col_td, sort_children_fn=_sort_col_children, out=col_specs)

    # Determine row ordering using finalized col_specs.
    eff_row_sort = row_sort if row_sort is not None else list(range(1, k_r + 1))

    def _sort_row_children(parent: _GroupNode) -> list[_GroupNode]:
        lvl = parent.depth
        children = list(parent.children.values())

        def _rkey(child: _GroupNode) -> tuple:
            parts: list[Any] = []
            for s in eff_row_sort:
                desc = s < 0
                c1 = abs(s)
                if c1 <= k_r:
                    if c1 - 1 == lvl:
                        parts.append(_excel_sort_key(child.display_tuple[lvl], descending=desc))
                else:
                    val_slot = c1 - k_r - 1
                    cs_idx, rem = divmod(val_slot, n_val_per_col)
                    fn_idx, vc = divmod(rem, k_v)
                    _, _, c_idxs, c_par = col_specs[cs_idx]
                    val = _cell_agg(child.row_indices, child.parent_indices, c_idxs, c_par, fn_idx, vc)
                    parts.append(_excel_sort_key(val, descending=desc))
            parts.append(_excel_sort_key(child.display_tuple[lvl], descending=False))
            return tuple(parts)

        children.sort(key=_rkey)
        return children

    row_specs: list[tuple[str, tuple[Any, ...], list[int], list[int]]] = []
    _emit_tree_specs(row_tree, k_r, total_depth=row_td, sort_children_fn=_sort_row_children, out=row_specs)

    # Build header labels if needed.
    if generate_headers:
        r_hdrs = [f"Row Field {i + 1}" for i in range(k_r)]
        c_hdrs = [f"Column Field {i + 1}" for i in range(k_c)]
        v_hdrs: list[Any] = []
        for f_idx, fn in enumerate(callables):
            fn_label = fn.name if isinstance(fn, EtaFunctionValue) else f"Function {f_idx + 1}"
            for vc in range(k_v):
                v_hdrs.append(f"Value {vc + 1}" if k_fn == 1 else f"{fn_label} - Value {vc + 1}")
    elif has_input_headers:
        r_hdrs = [_display_label(row_fields.rows[0][i]) for i in range(k_r)] if row_fields is not None else []
        c_hdrs = [_display_label(col_fields.rows[0][i]) for i in range(k_c)] if col_fields is not None else []
        v_hdrs = []
        for f_idx, fn in enumerate(callables):
            fn_label = fn.name if isinstance(fn, EtaFunctionValue) else f"Function {f_idx + 1}"
            for vc in range(k_v):
                base = _display_label(values_arr.rows[0][vc])
                v_hdrs.append(base if k_fn == 1 else (f"{fn_label} of {base}" if base else fn_label))
    else:
        r_hdrs = [""] * k_r
        c_hdrs = [""] * k_c
        v_hdrs = [f"Value {vc + 1}" for _ in range(k_fn) for vc in range(k_v)]

    add_val_header_row = show_headers
    est_rows = k_c + (1 if add_val_header_row else 0) + len(row_specs)
    if est_rows * total_out_cols > MAX_SPILL_CELLS:
        raise FormulaError("#LIMIT!", f"PIVOTBY output exceeds maximum of {MAX_SPILL_CELLS:,} cells")

    grid: list[tuple[Any, ...]] = []

    # Top K_c column-key header rows.
    for lvl in range(k_c):
        left = [""] * k_r
        if show_headers and k_r > 0:
            left[k_r - 1] = c_hdrs[lvl]
        right: list[Any] = []
        for _, col_labels, _, _ in col_specs:
            lbl = col_labels[lvl]
            for _ in range(n_val_per_col):
                right.append(lbl)
        grid.append(tuple(left) + tuple(right))

    # Optional field/value header row.
    if add_val_header_row:
        left_h = list(r_hdrs) if show_headers else [""] * k_r
        right_h: list[Any] = []
        for _ in col_specs:
            right_h.extend(v_hdrs)
        grid.append(tuple(left_h) + tuple(right_h))

    # Precompute column index sets once for fast intersection.
    col_sets = [(c_idxs, set(c_idxs), c_par) for _, _, c_idxs, c_par in col_specs]

    # Body rows.
    for _, r_labels, r_idxs, r_par in row_specs:
        row_cells: list[Any] = list(r_labels)
        for c_idxs, c_set, c_par in col_sets:
            inter = [idx for idx in r_idxs if idx in c_set]
            for fn_idx, fn in enumerate(callables):
                for vc in range(k_v):
                    calc.check()
                    if not inter:
                        row_cells.append("")
                        continue
                    subset = [values_arr.rows[idx][vc] for idx in inter]
                    denom: list[Any] | None = None
                    if _callable_takes_two_args(fn):
                        if relative_to == 0:
                            d_idxs = c_idxs
                        elif relative_to == 1:
                            d_idxs = r_idxs
                        elif relative_to == 2:
                            d_idxs = kept_indices
                        elif relative_to == 3:
                            d_idxs = c_par if c_par else kept_indices
                        else:
                            d_idxs = r_par if r_par else kept_indices
                        denom = [values_arr.rows[idx][vc] for idx in d_idxs]
                    row_cells.append(_aggregate_group(calc, fn, subset, denom, sheet, fn_name="PIVOTBY"))
        grid.append(tuple(row_cells))

    return ArrayValue(grid)
