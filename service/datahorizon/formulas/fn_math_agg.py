# SPDX-License-Identifier: GPL-3.0-only
"""Array math, paired sum-of-squares, PERCENTOF, SUBTOTAL, and AGGREGATE functions."""

import math

from ..temporal import Temporal, to_serial
from .arrays import ArrayValue
from .coercion import NUMBER_TEXT, iter_numbers, to_int_trunc, to_number
from .errors import CELL_ERRORS, FormulaError, UNMAINTAINED_MESSAGE
from .evaluator import RangeValue
from .parser import Parser
from .refs import ReferenceValue, split_sheet_prefix
from .registry import register_function


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_SUBTOTAL_NAMES = frozenset({"SUBTOTAL"})
_AGGREGATE_SKIP_NAMES = frozenset({"SUBTOTAL", "AGGREGATE"})


def _finite(value: float, message: str = "Numeric overflow") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return 0.0 if value == 0 else value


def _as_range_number(value) -> float | None:
    """Return finite float for a numeric/Temporal cell value, or None for blank/bool/text."""
    if isinstance(value, FormulaError):
        raise value
    if value is None or type(value) is bool:
        return None
    if isinstance(value, Temporal):
        try:
            num = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        return _finite(num, "Non-finite temporal serial")
    if type(value) in (int, float):
        return _finite(float(value), "Non-finite numeric value")
    return None


def _resolve_array_arg(calc, node, sheet):
    """Resolve a SUMPRODUCT / SUMX* argument to ``("scope", scope, shape)``, ``("array", arr, shape)``, or ``("scalar", value, (1, 1))``.

    Multi-area unions and 3D references raise ``#VALUE!``. Reference errors (``#REF!``, ``#NULL!``)
    and scalar evaluation errors propagate.
    """
    kind = node[0]
    if kind == "error":
        raise FormulaError(node[1])
    if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and node[1] == "#"):
        areas = calc.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area and 3D references are unsupported")
        scope = areas[0]
        shape = (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
        return "scope", scope, shape
    value = calc.evaluate(node, sheet)
    if isinstance(value, ArrayValue):
        return "array", value, value.shape
    if isinstance(value, RangeValue):
        scope = value.scope
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    if isinstance(value, ReferenceValue):
        if len(value.areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area and 3D references are unsupported")
        scope = value.areas[0]
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    return "scalar", value, (1, 1)


def _node_has_3d_ref(node) -> bool:
    """Return True if an AST reference expression contains a 3D sheet span (e.g. Sheet1:Sheet3!A1)."""
    pending = [node]
    while pending:
        cur = pending.pop()
        kind = cur[0]
        if kind == "ref":
            if split_sheet_prefix(cur[1])[1] is not None:
                return True
        elif kind == "range":
            pending.append(cur[2])
            pending.append(cur[3])
        elif kind == "union":
            pending.extend(cur[2])
        elif kind == "intersect":
            pending.append(cur[2])
            pending.append(cur[3])
        elif kind == "unary":
            pending.append(cur[2])
    return False


def _formula_calls_any(source: str, target_names: frozenset[str]) -> bool:
    """Inspect a raw stored formula string's AST and return True if it calls any function in target_names."""
    if not isinstance(source, str) or not source.startswith("="):
        return False
    upper = source.upper()
    if not any(name in upper for name in target_names):
        return False
    try:
        tree = Parser(source[1:]).parse()
    except (FormulaError, RecursionError):
        return False
    pending = [tree]
    while pending:
        node = pending.pop()
        kind = node[0]
        if kind == "call":
            if node[1] in target_names:
                return True
            pending.extend(node[2])
        elif kind in ("binary", "range", "intersect"):
            pending.append(node[2])
            pending.append(node[3])
        elif kind == "unary":
            pending.append(node[2])
        elif kind == "union":
            pending.extend(node[2])
        elif kind == "array":
            for row in node[1]:
                pending.extend(row)
        elif kind == "call_expr":
            pending.append(node[1])
            pending.extend(node[2])
    return False


def _is_row_hidden(calc, sheet: str, row: int, *, include_manual_hidden: bool) -> bool:
    """Hidden/filtered row visibility hook for Increment 2/8a sheet row-visibility metadata.

    When Increment 2/8a attaches ``is_row_hidden(sheet, row, *, include_manual_hidden=...)`` to
    ``Calculator``, SUBTOTAL (1–11 filtered-only; 101–111 filtered + manually hidden) and
    AGGREGATE (options 1, 3, 5, 7) automatically exclude hidden rows without changing formula handlers.
    """
    hook = getattr(calc, "is_row_hidden", None)
    if hook is None:
        return False
    return bool(hook(sheet, row, include_manual_hidden=include_manual_hidden))


def _iter_area_cells(
    calc,
    scope: tuple[str, int, int, int, int],
    *,
    skip_calls: frozenset[str] | None,
    check_hidden: bool,
    include_manual_hidden: bool,
    ignore_errors: bool,
):
    """Stream cell values from a single area with nested-subtotal skipping, hidden-row hook, and error filtering.

    Never hides ``#CYCLE!`` or ``#LIMIT!`` (only errors in ``CELL_ERRORS`` may be ignored when
    ``ignore_errors=True``). Cells currently in ``calc.active`` are never skipped so circular
    self-references always surface ``#CYCLE!``.
    """
    target, r1, c1, r2, c2 = scope
    if calc.fixed_arrays:
        calc.prepare_fixed_in(scope)
    seen = 0
    if calc.scan is None:
        for row in range(r1, r2 + 1):
            if check_hidden and _is_row_hidden(calc, target, row, include_manual_hidden=include_manual_hidden):
                seen += 1
                if seen & 63 == 0:
                    calc.check()
                continue
            for col in range(c1, c2 + 1):
                seen += 1
                if seen & 63 == 0:
                    calc.check()
                calc.charge(1)
                key = (target, row, col)
                if key in calc.active:
                    raise FormulaError("#CYCLE!", "Circular reference")
                item = calc.read(target, row, col)
                if item is None or item["kind"] in ("blank", "null"):
                    spilled = calc.spilled_cells.get(key)
                    if spilled is None:
                        continue
                    value = spilled[1]
                elif skip_calls and item["kind"] == "formula" and _formula_calls_any(item["source"], skip_calls):
                    continue
                elif item["kind"] == "formula":
                    value = calc.result(key)
                elif item["kind"] == "unmaintained":
                    value = FormulaError("#REF!", UNMAINTAINED_MESSAGE)
                else:
                    value = item["value"]
                if isinstance(value, FormulaError):
                    if value.code not in CELL_ERRORS:
                        raise value
                    if ignore_errors:
                        continue
                yield value
        return

    spill_list = calc._spilled_in_rect(target, r1, c1, r2, c2) if calc.spills else None
    spill_count = len(calc.spills)
    spill_idx = 0

    def _emit_spilled(sr: int, sc: int, sval):
        nonlocal seen
        seen += 1
        if seen & 63 == 0:
            calc.check()
        if check_hidden and _is_row_hidden(calc, target, sr, include_manual_hidden=include_manual_hidden):
            return False, None
        calc.charge(1)
        skey = (target, sr, sc)
        if skey in calc.active:
            raise FormulaError("#CYCLE!", "Circular reference")
        if isinstance(sval, FormulaError):
            if sval.code not in CELL_ERRORS:
                raise sval
            if ignore_errors:
                return False, None
        return True, sval

    for row, col, stored in calc.scanned(target, r1, c1, r2, c2):
        if spill_list is not None:
            while spill_idx < len(spill_list) and (spill_list[spill_idx][0], spill_list[spill_idx][1]) < (row, col):
                sr, sc, sval = spill_list[spill_idx]
                spill_idx += 1
                ok, val = _emit_spilled(sr, sc, sval)
                if ok:
                    yield val
            if spill_idx < len(spill_list) and (spill_list[spill_idx][0], spill_list[spill_idx][1]) == (row, col):
                spill_idx += 1
        seen += 1
        if seen & 63 == 0:
            calc.check()
        if check_hidden and _is_row_hidden(calc, target, row, include_manual_hidden=include_manual_hidden):
            continue
        calc.charge(1)
        key = (target, row, col)
        if key in calc.active:
            raise FormulaError("#CYCLE!", "Circular reference")
        item = calc.decode(stored)
        if item is None or item["kind"] in ("blank", "null"):
            spilled = calc.spilled_cells.get(key)
            if spilled is None:
                continue
            value = spilled[1]
        elif skip_calls and item["kind"] == "formula" and _formula_calls_any(item["source"], skip_calls):
            continue
        elif item["kind"] == "formula":
            value = calc.result(key)
            if len(calc.spills) != spill_count:
                spill_count = len(calc.spills)
                spill_list = [
                    entry
                    for entry in calc._spilled_in_rect(target, r1, c1, r2, c2)
                    if (entry[0], entry[1]) > (row, col)
                ]
                spill_idx = 0
        elif item["kind"] == "unmaintained":
            value = FormulaError("#REF!", UNMAINTAINED_MESSAGE)
        else:
            value = item["value"]
        if isinstance(value, FormulaError):
            if value.code not in CELL_ERRORS:
                raise value
            if ignore_errors:
                continue
        yield value
    if spill_list is not None:
        while spill_idx < len(spill_list):
            sr, sc, sval = spill_list[spill_idx]
            spill_idx += 1
            ok, val = _emit_spilled(sr, sc, sval)
            if ok:
                yield val


def _iter_agg_values(
    calc,
    args: list,
    sheet: str,
    *,
    fn_name: str,
    allow_scalars: bool,
    skip_calls: frozenset[str] | None,
    check_hidden: bool,
    include_manual_hidden: bool,
    ignore_errors: bool,
):
    """Yield ``(value, referenced)`` across all reference (and optionally scalar/array) arguments."""
    for arg in args:
        calc.check()
        kind = arg[0]
        if kind == "missing":
            raise FormulaError("#VALUE!", f"{fn_name} missing argument")
        if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and arg[1] == "#"):
            if _node_has_3d_ref(arg):
                raise FormulaError("#VALUE!", f"{fn_name} does not support 3D references")
            try:
                areas = calc.resolve_areas(arg, sheet)
            except FormulaError as error:
                if error.code not in CELL_ERRORS:
                    raise
                if ignore_errors:
                    continue
                yield error, True
                continue
            for scope in areas:
                for value in _iter_area_cells(
                    calc,
                    scope,
                    skip_calls=skip_calls,
                    check_hidden=check_hidden,
                    include_manual_hidden=include_manual_hidden,
                    ignore_errors=ignore_errors,
                ):
                    yield value, True
            continue

        if kind == "error":
            error = FormulaError(arg[1])
            if not allow_scalars:
                raise error
            if error.code not in CELL_ERRORS:
                raise error
            if ignore_errors:
                continue
            yield error, False
            continue

        # Non-reference AST node: evaluate to check for ReferenceValue/RangeValue/ArrayValue or scalar.
        try:
            value = calc.evaluate(arg, sheet)
        except FormulaError as error:
            if error.code not in CELL_ERRORS:
                raise
            if not allow_scalars:
                raise
            if ignore_errors:
                continue
            yield error, False
            continue

        if isinstance(value, RangeValue):
            for item in _iter_area_cells(
                calc,
                value.scope,
                skip_calls=skip_calls,
                check_hidden=check_hidden,
                include_manual_hidden=include_manual_hidden,
                ignore_errors=ignore_errors,
            ):
                yield item, True
        elif isinstance(value, ReferenceValue):
            for scope in value.areas:
                for item in _iter_area_cells(
                    calc,
                    scope,
                    skip_calls=skip_calls,
                    check_hidden=check_hidden,
                    include_manual_hidden=include_manual_hidden,
                    ignore_errors=ignore_errors,
                ):
                    yield item, True
        elif isinstance(value, ArrayValue):
            if not allow_scalars:
                raise FormulaError("#VALUE!", f"{fn_name} requires cell or range references")
            for row in value.rows:
                for item in row:
                    calc.check()
                    if isinstance(item, FormulaError):
                        if item.code not in CELL_ERRORS:
                            raise item
                        if ignore_errors:
                            continue
                    yield item, True
        else:
            if not allow_scalars:
                raise FormulaError("#VALUE!", f"{fn_name} requires cell or range references")
            yield value, False


def _coerce_agg_number(value, referenced: bool, *, ignore_non_numeric_direct: bool = False) -> float | None:
    """Coerce a non-error value for SUBTOTAL/AGGREGATE numeric calculations."""
    if value is None:
        return None
    if isinstance(value, Temporal):
        try:
            num = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        return _finite(num, "Non-finite temporal serial")
    if type(value) in (int, float):
        return _finite(float(value), "Non-finite numeric value")
    if referenced:
        return None
    if type(value) is bool:
        return 1.0 if value else 0.0
    if isinstance(value, str):
        stripped = value.strip()
        if NUMBER_TEXT.fullmatch(stripped):
            return _finite(float(stripped), "Non-finite numeric value")
        if ignore_non_numeric_direct:
            return None
        raise FormulaError("#VALUE!", "Expected a numeric value")
    if ignore_non_numeric_direct:
        return None
    raise FormulaError("#VALUE!", "Expected a numeric value")


def _percentile_inc(sorted_vals: list[float], k: float) -> float:
    n = len(sorted_vals)
    if n == 0 or not (0.0 <= k <= 1.0):
        raise FormulaError("#NUM!", "PERCENTILE.INC requires non-empty data and 0 <= k <= 1")
    pos = k * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return _finite(sorted_vals[lo])
    frac = pos - lo
    return _finite(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]))


def _percentile_exc(sorted_vals: list[float], k: float) -> float:
    n = len(sorted_vals)
    if n == 0 or not (0.0 < k < 1.0):
        raise FormulaError("#NUM!", "PERCENTILE.EXC requires non-empty data and 0 < k < 1")
    pos = k * (n + 1)
    if pos < 1.0 or pos > n:
        raise FormulaError("#NUM!", "PERCENTILE.EXC k is outside the exclusive sample range")
    idx = pos - 1.0
    lo = int(math.floor(idx))
    hi = min(int(math.ceil(idx)), n - 1)
    if lo == hi:
        return _finite(sorted_vals[lo])
    frac = idx - lo
    return _finite(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]))


def _compute_agg_code(calc, code: int, stream, *, k_arg=None, sheet: str = "", ignore_errors: bool = False):
    """Execute aggregate function code 1..19 over a ``(value, referenced)`` stream."""
    # Code 2: COUNT
    if code == 2:
        count = 0
        for value, referenced in stream:
            if isinstance(value, FormulaError):
                if value.code not in CELL_ERRORS:
                    raise value
                continue
            num = _coerce_agg_number(value, referenced, ignore_non_numeric_direct=True)
            if num is not None:
                count += 1
        return count

    # Code 3: COUNTA
    if code == 3:
        count = 0
        for value, _ in stream:
            if isinstance(value, FormulaError):
                if value.code not in CELL_ERRORS:
                    raise value
                if not ignore_errors:
                    count += 1
                continue
            if value is not None:
                count += 1
        return count

    # Streaming O(1)-memory codes: 1=AVERAGE, 4=MAX, 5=MIN, 6=PRODUCT, 7=STDEV.S, 8=STDEV.P, 9=SUM, 10=VAR.S, 11=VAR.P
    if code in (1, 4, 5, 6, 7, 8, 9, 10, 11):
        n = 0
        total = 0.0
        prod = 1.0
        extreme = None
        mean = 0.0
        m2 = 0.0
        for value, referenced in stream:
            if isinstance(value, FormulaError):
                raise value
            num = _coerce_agg_number(value, referenced)
            if num is None:
                continue
            n += 1
            if code in (1, 9):
                total += num
                if not math.isfinite(total):
                    raise FormulaError("#NUM!", "Aggregate sum exceeds finite range")
            elif code == 4:
                extreme = num if extreme is None else max(extreme, num)
            elif code == 5:
                extreme = num if extreme is None else min(extreme, num)
            elif code == 6:
                prod *= num
                if not math.isfinite(prod):
                    raise FormulaError("#NUM!", "PRODUCT exceeds finite range")
            else:
                # Welford's online variance algorithm (O(1) memory, numerically stable).
                delta = num - mean
                mean += delta / n
                delta2 = num - mean
                m2 += delta * delta2
                if not math.isfinite(m2):
                    raise FormulaError("#NUM!", "Variance calculation exceeds finite range")

        if code == 1:  # AVERAGE
            if n == 0:
                raise FormulaError("#DIV/0!", "AVERAGE has no numeric inputs")
            return _finite(total / n)
        if code == 4 or code == 5:  # MAX / MIN
            return 0.0 if extreme is None else _finite(extreme)
        if code == 6:  # PRODUCT
            return 0.0 if n == 0 else _finite(prod)
        if code == 9:  # SUM
            return _finite(total)
        if code in (7, 10):  # STDEV.S / VAR.S
            if n < 2:
                raise FormulaError("#DIV/0!", "Sample variance/stdev requires at least two numeric values")
            var = max(0.0, m2 / (n - 1))
            return _finite(math.sqrt(var) if code == 7 else var)
        # code in (8, 11): STDEV.P / VAR.P
        if n < 1:
            raise FormulaError("#DIV/0!", "Population variance/stdev requires at least one numeric value")
        var = max(0.0, m2 / n)
        return _finite(math.sqrt(var) if code == 8 else var)

    # Order-statistic / frequency codes (12..19): collect numeric values.
    nums: list[float] = []
    for value, referenced in stream:
        if isinstance(value, FormulaError):
            raise value
        num = _coerce_agg_number(value, referenced)
        if num is not None:
            nums.append(num)

    # Evaluate k parameter for codes 14..19 (errors in k always propagate).
    k_val = None
    if code >= 14:
        if k_arg is None or k_arg[0] == "missing":
            raise FormulaError("#VALUE!", "AGGREGATE array function requires a k argument")
        k_val = to_number(calc.scalar_value(k_arg, sheet))

    if code == 12:  # MEDIAN
        if not nums:
            raise FormulaError("#NUM!", "MEDIAN has no numeric inputs")
        nums.sort()
        mid = len(nums) // 2
        if len(nums) % 2 == 1:
            return _finite(nums[mid])
        return _finite((nums[mid - 1] + nums[mid]) / 2.0)

    if code == 13:  # MODE.SNGL
        counts: dict[float, int] = {}
        for x in nums:
            counts[x] = counts.get(x, 0) + 1
        best_val = None
        best_count = 1
        for val, cnt in counts.items():
            if cnt > best_count:
                best_count = cnt
                best_val = val
        if best_val is None:
            raise FormulaError("#N/A", "MODE.SNGL found no repeated numeric value")
        return _finite(best_val)

    if code in (14, 15):  # LARGE / SMALL
        if not nums or k_val < 1:
            raise FormulaError("#NUM!", "LARGE/SMALL k is out of bounds")
        k_int = math.trunc(k_val)
        if k_int < 1 or k_int > len(nums):
            raise FormulaError("#NUM!", "LARGE/SMALL k exceeds number of numeric values")
        nums.sort()
        return _finite(nums[len(nums) - k_int] if code == 14 else nums[k_int - 1])

    if code == 16:  # PERCENTILE.INC
        nums.sort()
        return _percentile_inc(nums, k_val)

    if code == 17:  # QUARTILE.INC
        if not nums or k_val < 0 or k_val > 4:
            raise FormulaError("#NUM!", "QUARTILE.INC quart must be 0 through 4")
        q = math.trunc(k_val)
        nums.sort()
        return _percentile_inc(nums, q / 4.0)

    if code == 18:  # PERCENTILE.EXC
        nums.sort()
        return _percentile_exc(nums, k_val)

    if code == 19:  # QUARTILE.EXC
        if not nums or k_val < 1 or k_val > 3:
            raise FormulaError("#NUM!", "QUARTILE.EXC quart must be 1 through 3")
        q = math.trunc(k_val)
        nums.sort()
        return _percentile_exc(nums, q / 4.0)

    raise FormulaError("#VALUE!", f"Unsupported aggregate function code: {code}")


# ---------------------------------------------------------------------------
# Registered functions (7 functions)
# ---------------------------------------------------------------------------

_SUMPRODUCT_EXAMPLE = [
    {"row": 1, "col": 2, "source": "2"},
    {"row": 2, "col": 2, "source": "3"},
    {"row": 3, "col": 2, "source": "4"},
    {"row": 1, "col": 3, "source": "5"},
    {"row": 2, "col": 3, "source": "6"},
    {"row": 3, "col": 3, "source": "7"},
]

_PAIRED_EXAMPLE = [
    {"row": 1, "col": 2, "source": "2"},
    {"row": 2, "col": 2, "source": "3"},
    {"row": 1, "col": 3, "source": "1"},
    {"row": 2, "col": 3, "source": "2"},
]

_SUMXMY2_EXAMPLE = [
    {"row": 1, "col": 2, "source": "5"},
    {"row": 2, "col": 2, "source": "8"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 3, "source": "4"},
]

_PERCENTOF_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "15"},
    {"row": 3, "col": 2, "source": "25"},
    {"row": 4, "col": 2, "source": "50"},
]

_SUBTOTAL_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "20"},
    {"row": 3, "col": 2, "source": "=SUBTOTAL(9,B1:B2)"},
    {"row": 4, "col": 2, "source": "30"},
]

_AGGREGATE_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "=1/0"},
    {"row": 3, "col": 2, "source": "30"},
    {"row": 4, "col": 2, "source": "20"},
]


@register_function(
    "SUMPRODUCT",
    min_args=1,
    max_args=255,
    signature="SUMPRODUCT(array1[, array2, …])",
    summary="Multiply corresponding elements in equal-shaped ranges and sum the products.",
    rules=(
        "1–255 arguments; all arguments must have identical (rows, cols) dimensions (#VALUE! if mismatched). "
        "Non-numeric entries (Text, blank, Boolean) count as 0; errors in any position propagate even when another "
        "array is 0 or blank. Ranges stream sparsely via aligned scans within calculation budgets."
    ),
    category="Aggregate",
    example=("=SUMPRODUCT(B1:B3,C1:C3)", 56, _SUMPRODUCT_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumproduct(calc, args, sheet):
    resolved = [_resolve_array_arg(calc, arg, sheet) for arg in args]
    expected_shape = resolved[0][2]
    for _, _, shape in resolved[1:]:
        if shape != expected_shape:
            raise FormulaError("#VALUE!", "SUMPRODUCT arguments must have the same dimensions")

    # Fast path when all arguments are (1, 1) (supports mixing single-cell refs, 1x1 arrays, and scalars).
    if expected_shape == (1, 1):
        nums = []
        for kind, payload, _ in resolved:
            if kind == "scope":
                val = calc.cell(payload[0], payload[1], payload[2])
            elif kind == "array":
                val = payload.rows[0][0]
            else:
                val = payload
            num = _as_range_number(val)
            nums.append(0.0 if num is None else num)
        prod = 1.0
        for num in nums:
            prod *= num
            if not math.isfinite(prod):
                raise FormulaError("#NUM!", "SUMPRODUCT product exceeds finite range")
        return _finite(prod)

    if all(kind == "scope" for kind, _, _ in resolved):
        scopes = [payload for _, payload, _ in resolved]
        total = 0.0
        steps = 0
        for _, values in calc.aligned(scopes):
            steps += 1
            if steps & 63 == 0:
                calc.check()
            # Evaluate every cell at this aligned position first so errors never hide behind 0/blank.
            row_nums = []
            for entry in values:
                val = calc.taken(entry)
                num = _as_range_number(val)
                row_nums.append(0.0 if num is None else num)
            prod = 1.0
            for num in row_nums:
                prod *= num
                if not math.isfinite(prod):
                    raise FormulaError("#NUM!", "SUMPRODUCT intermediate product exceeds finite range")
            total += prod
            if not math.isfinite(total):
                raise FormulaError("#NUM!", "SUMPRODUCT total exceeds finite range")
        return _finite(total)

    iters = [
        calc.range_values(payload, empty=True) if kind == "scope" else payload.iter_flat()
        for kind, payload, _ in resolved
    ]
    total = 0.0
    steps = 0
    for entries in zip(*iters):
        steps += 1
        if steps & 63 == 0:
            calc.check()
        row_nums = []
        for val in entries:
            num = _as_range_number(val)
            row_nums.append(0.0 if num is None else num)
        prod = 1.0
        for num in row_nums:
            prod *= num
            if not math.isfinite(prod):
                raise FormulaError("#NUM!", "SUMPRODUCT intermediate product exceeds finite range")
        total += prod
        if not math.isfinite(total):
            raise FormulaError("#NUM!", "SUMPRODUCT total exceeds finite range")
    return _finite(total)


def _sum_paired(calc, args, sheet, mode: str) -> float:
    x_kind, x_payload, x_shape = _resolve_array_arg(calc, args[0], sheet)
    y_kind, y_payload, y_shape = _resolve_array_arg(calc, args[1], sheet)
    if x_shape != y_shape:
        raise FormulaError("#N/A", f"{mode} arrays must have the same dimensions")

    def _pair_term(x: float, y: float) -> float:
        if mode == "SUMX2MY2":
            if not (math.isfinite(x * x) and math.isfinite(y * y)):
                raise FormulaError("#NUM!", "SUMX2MY2 term exceeds finite range")
            return _finite((x - y) * (x + y), "SUMX2MY2 term exceeds finite range")
        if mode == "SUMX2PY2":
            x2 = x * x
            y2 = y * y
            return _finite(x2 + y2, "SUMX2PY2 term exceeds finite range")
        diff = x - y
        return _finite(diff * diff, "SUMXMY2 term exceeds finite range")

    if x_shape == (1, 1):
        if x_kind == "scope":
            xv = calc.cell(x_payload[0], x_payload[1], x_payload[2])
        elif x_kind == "array":
            xv = x_payload.rows[0][0]
        else:
            xv = x_payload
        if y_kind == "scope":
            yv = calc.cell(y_payload[0], y_payload[1], y_payload[2])
        elif y_kind == "array":
            yv = y_payload.rows[0][0]
        else:
            yv = y_payload
        xn = _as_range_number(xv)
        yn = _as_range_number(yv)
        if xn is None or yn is None:
            return 0.0
        return _pair_term(xn, yn)

    if x_kind == "scope" and y_kind == "scope":
        total = 0.0
        steps = 0
        for _, values in calc.aligned([x_payload, y_payload]):
            steps += 1
            if steps & 63 == 0:
                calc.check()
            # Take both entries before checking numeric types so errors on either side always propagate.
            xv = calc.taken(values[0])
            yv = calc.taken(values[1])
            xn = _as_range_number(xv)
            yn = _as_range_number(yv)
            if xn is None or yn is None:
                continue
            total += _pair_term(xn, yn)
            if not math.isfinite(total):
                raise FormulaError("#NUM!", f"{mode} total exceeds finite range")
        return _finite(total)

    x_iter = calc.range_values(x_payload, empty=True) if x_kind == "scope" else x_payload.iter_flat()
    y_iter = calc.range_values(y_payload, empty=True) if y_kind == "scope" else y_payload.iter_flat()
    total = 0.0
    steps = 0
    for xv, yv in zip(x_iter, y_iter):
        steps += 1
        if steps & 63 == 0:
            calc.check()
        xn = _as_range_number(xv)
        yn = _as_range_number(yv)
        if xn is None or yn is None:
            continue
        total += _pair_term(xn, yn)
        if not math.isfinite(total):
            raise FormulaError("#NUM!", f"{mode} total exceeds finite range")
    return _finite(total)


@register_function(
    "SUMX2MY2",
    min_args=2,
    max_args=2,
    signature="SUMX2MY2(array_x, array_y)",
    summary="Sum of the difference of squares of corresponding values: Σ(x² - y²).",
    rules=(
        "Two equal-shaped ranges or scalars (#N/A if dimensions differ). Positions where either entry is blank, "
        "Text, or Boolean are skipped; errors on either side propagate. Non-finite intermediates or totals are #NUM!."
    ),
    category="Aggregate",
    example=("=SUMX2MY2(B1:B2,C1:C2)", 8, _PAIRED_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumx2my2(calc, args, sheet):
    return _sum_paired(calc, args, sheet, "SUMX2MY2")


@register_function(
    "SUMX2PY2",
    min_args=2,
    max_args=2,
    signature="SUMX2PY2(array_x, array_y)",
    summary="Sum of the sum of squares of corresponding values: Σ(x² + y²).",
    rules=(
        "Two equal-shaped ranges or scalars (#N/A if dimensions differ). Positions where either entry is blank, "
        "Text, or Boolean are skipped; errors on either side propagate. Non-finite intermediates or totals are #NUM!."
    ),
    category="Aggregate",
    example=("=SUMX2PY2(B1:B2,C1:C2)", 18, _PAIRED_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumx2py2(calc, args, sheet):
    return _sum_paired(calc, args, sheet, "SUMX2PY2")


@register_function(
    "SUMXMY2",
    min_args=2,
    max_args=2,
    signature="SUMXMY2(array_x, array_y)",
    summary="Sum of squares of differences of corresponding values: Σ(x - y)².",
    rules=(
        "Two equal-shaped ranges or scalars (#N/A if dimensions differ). Positions where either entry is blank, "
        "Text, or Boolean are skipped; errors on either side propagate. Non-finite intermediates or totals are #NUM!."
    ),
    category="Aggregate",
    example=("=SUMXMY2(B1:B2,C1:C2)", 25, _SUMXMY2_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumxmy2(calc, args, sheet):
    return _sum_paired(calc, args, sheet, "SUMXMY2")


@register_function(
    "PERCENTOF",
    min_args=2,
    max_args=2,
    signature="PERCENTOF(data_subset, data_all)",
    summary="Return the ratio SUM(data_subset) / SUM(data_all).",
    rules=(
        "Two range or scalar arguments summed with Excel numeric aggregation rules (referenced Text, blanks, and "
        "Booleans ignored; errors propagate). Returns #DIV/0! when SUM(data_all) is zero."
    ),
    category="Aggregate",
    example=("=PERCENTOF(B1:B2,B1:B4)", 0.25, _PERCENTOF_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_percentof(calc, args, sheet):
    subset_sum = 0.0
    for val in iter_numbers(calc, [args[0]], sheet):
        subset_sum += val
        if not math.isfinite(subset_sum):
            raise FormulaError("#NUM!", "PERCENTOF subset sum exceeds finite range")

    all_sum = 0.0
    for val in iter_numbers(calc, [args[1]], sheet):
        all_sum += val
        if not math.isfinite(all_sum):
            raise FormulaError("#NUM!", "PERCENTOF total sum exceeds finite range")

    if all_sum == 0.0:
        raise FormulaError("#DIV/0!", "PERCENTOF denominator is zero")
    return _finite(subset_sum / all_sum, "PERCENTOF result exceeds finite range")


@register_function(
    "SUBTOTAL",
    min_args=2,
    max_args=255,
    signature="SUBTOTAL(function_num, ref1[, ref2, …])",
    summary="Compute a subtotal over cell references while skipping nested SUBTOTAL cells.",
    rules=(
        "function_num must be 1–11 or 101–111 (truncated toward zero; #VALUE! outside those ranges): "
        "1=AVERAGE, 2=COUNT, 3=COUNTA, 4=MAX, 5=MIN, 6=PRODUCT, 7=STDEV.S, 8=STDEV.P, 9=SUM, 10=VAR.S, 11=VAR.P. "
        "Inspects referenced cells' raw formula AST and skips any cell calling SUBTOTAL to prevent double-counting. "
        "Requires cell or range references (no 3D references or scalar constants). Hidden-row exclusion (101–111 vs "
        "filtered 1–11) hooks into Calculator row-visibility metadata (Increment 2/8a)."
    ),
    category="Aggregate",
    example=("=SUBTOTAL(9,B1:B4)", 60, _SUBTOTAL_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_subtotal(calc, args, sheet):
    code = to_int_trunc(calc.scalar_value(args[0], sheet))
    if 1 <= code <= 11:
        base_code = code
        include_manual_hidden = False
    elif 101 <= code <= 111:
        base_code = code - 100
        include_manual_hidden = True
    else:
        raise FormulaError("#VALUE!", "SUBTOTAL function_num must be 1–11 or 101–111")

    stream = _iter_agg_values(
        calc,
        args[1:],
        sheet,
        fn_name="SUBTOTAL",
        allow_scalars=False,
        skip_calls=_SUBTOTAL_NAMES,
        check_hidden=True,
        include_manual_hidden=include_manual_hidden,
        ignore_errors=False,
    )
    return _compute_agg_code(calc, base_code, stream, sheet=sheet, ignore_errors=False)


@register_function(
    "AGGREGATE",
    min_args=3,
    max_args=255,
    signature="AGGREGATE(function_num, options, ref1[, ref2 / k, …])",
    summary="Compute one of 19 aggregates with configurable nested-formula, hidden-row, and error skipping.",
    rules=(
        "function_num is 1–19 (1–11 same as SUBTOTAL; 12=MEDIAN, 13=MODE.SNGL, 14=LARGE, 15=SMALL, "
        "16=PERCENTILE.INC, 17=QUARTILE.INC, 18=PERCENTILE.EXC, 19=QUARTILE.EXC) and options is 0–7 (#VALUE! "
        "outside valid ranges). Options 0–3 skip nested SUBTOTAL/AGGREGATE cells; options 1,3,5,7 hook into "
        "hidden-row exclusion; options 2,3,6,7 skip ordinary cell errors (never hiding #CYCLE! or #LIMIT!). "
        "Codes 14–19 require a 4th k argument. 3D references return #VALUE!."
    ),
    category="Aggregate",
    example=("=AGGREGATE(14,6,B1:B4,2)", 20, _AGGREGATE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_aggregate(calc, args, sheet):
    code = to_int_trunc(calc.scalar_value(args[0], sheet))
    if not 1 <= code <= 19:
        raise FormulaError("#VALUE!", "AGGREGATE function_num must be 1 through 19")
    options = to_int_trunc(calc.scalar_value(args[1], sheet))
    if not 0 <= options <= 7:
        raise FormulaError("#VALUE!", "AGGREGATE options must be 0 through 7")

    ignore_nested = (options & 4) == 0   # options 0, 1, 2, 3
    ignore_hidden = (options & 1) != 0   # options 1, 3, 5, 7
    ignore_errors = (options & 2) != 0   # options 2, 3, 6, 7

    if code >= 14:
        if len(args) != 4:
            raise FormulaError("#VALUE!", "AGGREGATE array functions (14–19) require (function_num, options, array, k)")
        data_args = [args[2]]
        k_arg = args[3]
    else:
        data_args = args[2:]
        k_arg = None

    stream = _iter_agg_values(
        calc,
        data_args,
        sheet,
        fn_name="AGGREGATE",
        allow_scalars=True,
        skip_calls=_AGGREGATE_SKIP_NAMES if ignore_nested else None,
        check_hidden=ignore_hidden,
        include_manual_hidden=True,
        ignore_errors=ignore_errors,
    )
    return _compute_agg_code(calc, code, stream, k_arg=k_arg, sheet=sheet, ignore_errors=ignore_errors)
