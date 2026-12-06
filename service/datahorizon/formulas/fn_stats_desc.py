# SPDX-License-Identifier: GPL-3.0-only
"""Descriptive, order, conditional, and combinatorial Excel statistical functions (40 functions)."""

import math

from ..temporal import Temporal, to_serial
from .arrays import ArrayValue
from .coercion import iter_numbers, iter_numbers_a, to_int_trunc, to_number
from .criteria import Criterion
from .errors import FormulaError
from .evaluator import RangeValue
from .refs import ReferenceValue
from .registry import register_function
from .stats_helpers import (
    mean_var_stdev,
    mode_single,
    percentile,
    percentrank,
    rank_value,
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_STAT_AGG_RULES = (
    "1–255 numeric scalars, cell references, ranges, unions, or 3D references. "
    "Referenced blanks, Text, and Booleans are ignored; direct Booleans and numeric Text coerce to numbers. "
    "Referenced and direct errors propagate; non-finite results are #NUM!."
)

_STAT_AGG_A_RULES = (
    "1–255 values or ranges. Referenced empty cells are ignored; referenced Text evaluates as 0, "
    "TRUE as 1, and FALSE as 0. Direct Booleans and numeric Text coerce to numbers; direct non-numeric Text is #VALUE!. "
    "Errors propagate; non-finite results are #NUM!."
)

_CONDITIONAL_STAT_RULES = (
    "Cell or rectangular ranges of identical shape, bounded by the read cell/time budget. "
    "Scalar criteria support finite numbers (including numeric criteria Text), typed Booleans, and "
    "case-insensitive Unicode-folded Text with =, <>, <, >, <=, >= and * / ? / ~ wildcards (capped at 255 chars). "
    "Ordinary cell errors in criteria ranges do not match; matching target errors and #CYCLE!/#LIMIT! propagate. "
    "Only numeric/Temporal target cells participate; target blanks, Text, and Booleans are ignored."
)


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _finite(value: float, message: str = "Numeric overflow") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return _clean_zero(value)


def _compensated_ss(calc, values: list[float]) -> float:
    """Two-pass compensated sum of squared deviations from the mean with scaling."""
    n = len(values)
    if n <= 1:
        return 0.0
    mean = _finite(math.fsum(values) / n, "Mean overflow")
    diffs: list[float] = []
    max_abs = 0.0
    for idx, x in enumerate(values):
        if (idx & 63) == 0:
            calc.check()
        d = x - mean
        diffs.append(d)
        ad = abs(d)
        if ad > max_abs:
            max_abs = ad
    if max_abs == 0.0:
        return 0.0
    if max_abs > 1e150 or max_abs < 1e-150:
        inv = 1.0 / max_abs
        scaled = [d * inv for d in diffs]
        ss = math.fsum(s * s for s in scaled)
        corr = math.fsum(scaled)
        ss_comp = max(0.0, ss - (corr * corr) / n)
        return _finite(ss_comp * max_abs * max_abs, "Sum of squared deviations overflow")
    ss = math.fsum(d * d for d in diffs)
    corr = math.fsum(diffs)
    return _finite(max(0.0, ss - (corr * corr) / n), "Sum of squared deviations overflow")


def _as_target_number(value) -> float | None:
    """Return finite float for a numeric/Temporal conditional-aggregate target cell, else None."""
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


def _criteria_aggregate(calc, pairs: list, target_scope, mode: str):
    """Stream aligned criteria/target scopes for AVERAGEIF/AVERAGEIFS/MAXIFS/MINIFS.

    Every criteria cell in a visited row-major position is evaluated so cycles and
    resource limits in later criteria ranges are never hidden. Target cells are read
    only at positions where all criteria match.
    """
    scopes = [scope for scope, _ in pairs] + [target_scope]
    count = 0
    total = 0.0
    comp = 0.0  # Neumaier summation compensation for AVERAGEIF(S)
    extreme = None
    steps = 0

    for _, values in calc.aligned(scopes):
        steps += 1
        if (steps & 63) == 0:
            calc.check()
        matched = True
        for entry, (_, criterion) in zip(values, pairs):
            if not criterion.matches(calc.taken(entry, errors=True)):
                matched = False
        if not matched:
            continue
        raw = calc.taken(values[-1])
        num = _as_target_number(raw)
        if num is None:
            continue
        count += 1
        if mode in ("AVERAGEIF", "AVERAGEIFS"):
            t = total + num
            if not math.isfinite(t):
                raise FormulaError("#NUM!", f"{mode} subtotal exceeds the finite range")
            if abs(total) >= abs(num):
                comp += (total - t) + num
            else:
                comp += (num - t) + total
            total = t
        elif mode == "MAXIFS":
            extreme = num if extreme is None else (num if num > extreme else extreme)
        else:  # MINIFS
            extreme = num if extreme is None else (num if num < extreme else extreme)

    if mode in ("AVERAGEIF", "AVERAGEIFS"):
        if count == 0:
            raise FormulaError("#DIV/0!", f"{mode} matched no numeric values")
        return _finite((total + comp) / count, f"{mode} exceeds the finite range")
    return 0.0 if extreme is None else _clean_zero(extreme)


def _conditional_multi_args(calc, name: str, args: list, sheet: str):
    """Parse ``(target_range, criteria_range1, criteria1, ...)`` for AVERAGEIFS/MAXIFS/MINIFS."""
    if not 2 <= len(args) - 1 <= 254 or (len(args) - 1) % 2:
        raise FormulaError("#NAME?", f"{name} requires 1–127 range/criterion pairs")
    target = calc.range_geometry(args[0], sheet)
    shape = (target[3] - target[1] + 1, target[4] - target[2] + 1)
    pairs = []
    for index in range(1, len(args), 2):
        scope = calc.range_geometry(args[index], sheet)
        current = (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
        if current != shape:
            raise FormulaError("#VALUE!", f"{name} ranges must have the same shape")
        pairs.append((scope, Criterion(calc.scalar_value(args[index + 1], sheet), calc)))
    return pairs, target


def _resolve_prob_arg(calc, node, sheet):
    """Resolve a PROB array argument to ``('scope', scope, shape)``, ``('array', arr, shape)``, or ``('scalar', value, (1, 1))``."""
    kind = node[0]
    if kind == "error":
        raise FormulaError(node[1])
    if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and node[1] == "#"):
        areas = calc.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "PROB does not support multi-area or 3D references")
        scope = areas[0]
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    value = calc.evaluate(node, sheet)
    if isinstance(value, ArrayValue):
        return "array", value, value.shape
    if isinstance(value, RangeValue):
        scope = value.scope
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    if isinstance(value, ReferenceValue):
        if len(value.areas) != 1:
            raise FormulaError("#VALUE!", "PROB does not support multi-area or 3D references")
        scope = value.areas[0]
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    return "scalar", value, (1, 1)


def _iter_prob_pairs(calc, x_node, p_node, sheet):
    """Yield finite numeric ``(x, p)`` pairs for PROB, enforcing matching counts and error propagation."""
    x_kind, x_payload, x_shape = _resolve_prob_arg(calc, x_node, sheet)
    p_kind, p_payload, p_shape = _resolve_prob_arg(calc, p_node, sheet)
    if x_shape[0] * x_shape[1] != p_shape[0] * p_shape[1]:
        raise FormulaError("#N/A", "PROB x_range and prob_range must have the same number of data points")

    if x_kind == "scope" and p_kind == "scope" and x_shape == p_shape:
        if x_shape == (1, 1):
            xv = calc.cell(x_payload[0], x_payload[1], x_payload[2])
            pv = calc.cell(p_payload[0], p_payload[1], p_payload[2])
            xn = _as_target_number(xv)
            pn = _as_target_number(pv)
            if xn is not None and pn is not None:
                yield xn, pn
            return
        steps = 0
        for _, values in calc.aligned([x_payload, p_payload]):
            steps += 1
            if (steps & 63) == 0:
                calc.check()
            xv = calc.taken(values[0])
            pv = calc.taken(values[1])
            xn = _as_target_number(xv)
            pn = _as_target_number(pv)
            if xn is not None and pn is not None:
                yield xn, pn
        return

    def _iter_flat(kind, payload):
        if kind == "scope":
            return calc.range_values(payload, empty=True)
        if kind == "array":
            return payload.iter_flat()
        return (payload,)

    for idx, (xv, pv) in enumerate(zip(_iter_flat(x_kind, x_payload), _iter_flat(p_kind, p_payload))):
        if (idx & 63) == 0:
            calc.check()
        if isinstance(xv, FormulaError):
            raise xv
        if isinstance(pv, FormulaError):
            raise pv
        xn = _as_target_number(xv)
        pn = _as_target_number(pv)
        if xn is not None and pn is not None:
            yield xn, pn


# ---------------------------------------------------------------------------
# Shared catalog example fixtures
# ---------------------------------------------------------------------------

_AVERAGEA_EXAMPLE = [
    {"row": 1, "col": 2, "source": "2"},
    {"row": 2, "col": 2, "source": "4"},
    {"row": 3, "col": 2, "source": "TRUE"},
    {"row": 4, "col": 2, "source": "text", "kind": "text"},
]

_COND_IF_EXAMPLE = [
    {"row": 1, "col": 2, "source": "Pen", "kind": "text"},
    {"row": 2, "col": 2, "source": "Book", "kind": "text"},
    {"row": 3, "col": 2, "source": "Pen", "kind": "text"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 3, "source": "5"},
    {"row": 3, "col": 3, "source": "4"},
]

_COND_IFS_EXAMPLE = [
    {"row": 1, "col": 2, "source": "Pen", "kind": "text"},
    {"row": 2, "col": 2, "source": "Book", "kind": "text"},
    {"row": 3, "col": 2, "source": "Pen", "kind": "text"},
    {"row": 4, "col": 2, "source": "Pen", "kind": "text"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 3, "source": "9"},
    {"row": 3, "col": 3, "source": "4"},
    {"row": 4, "col": 3, "source": "6"},
]

_COUNTBLANK_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 3, "col": 2, "source": '=""'},
]

_ORDER_4_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "40"},
    {"row": 3, "col": 2, "source": "20"},
    {"row": 4, "col": 2, "source": "30"},
]

_ORDER_3_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "20"},
    {"row": 3, "col": 2, "source": "30"},
]

_ORDER_5_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "20"},
    {"row": 3, "col": 2, "source": "30"},
    {"row": 4, "col": 2, "source": "40"},
    {"row": 5, "col": 2, "source": "50"},
]

_MODE_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 2, "col": 2, "source": "2"},
    {"row": 3, "col": 2, "source": "2"},
    {"row": 4, "col": 2, "source": "3"},
    {"row": 5, "col": 2, "source": "4"},
]

_RANK_EXAMPLE = [
    {"row": 1, "col": 2, "source": "10"},
    {"row": 2, "col": 2, "source": "20"},
    {"row": 3, "col": 2, "source": "20"},
    {"row": 4, "col": 2, "source": "30"},
]

_MAXA_EXAMPLE = [
    {"row": 1, "col": 2, "source": "-5"},
    {"row": 2, "col": 2, "source": "-2"},
    {"row": 3, "col": 2, "source": "text", "kind": "text"},
]

_MINA_EXAMPLE = [
    {"row": 1, "col": 2, "source": "5"},
    {"row": 2, "col": 2, "source": "2"},
    {"row": 3, "col": 2, "source": "text", "kind": "text"},
]

_PROB_EXAMPLE = [
    {"row": 1, "col": 2, "source": "0"},
    {"row": 2, "col": 2, "source": "1"},
    {"row": 3, "col": 2, "source": "2"},
    {"row": 4, "col": 2, "source": "3"},
    {"row": 1, "col": 3, "source": "0.25"},
    {"row": 2, "col": 3, "source": "0.25"},
    {"row": 3, "col": 3, "source": "0.25"},
    {"row": 4, "col": 3, "source": "0.25"},
]

_STDEVA_EXAMPLE = [
    {"row": 1, "col": 2, "source": "text", "kind": "text"},
    {"row": 2, "col": 2, "source": "2"},
    {"row": 3, "col": 2, "source": "4"},
]

_STDEVPA_EXAMPLE = [
    {"row": 1, "col": 2, "source": "text", "kind": "text"},
    {"row": 2, "col": 2, "source": "0"},
    {"row": 3, "col": 2, "source": "2"},
    {"row": 4, "col": 2, "source": "2"},
]

_TRIMMEAN_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 2, "col": 2, "source": "10"},
    {"row": 3, "col": 2, "source": "20"},
    {"row": 4, "col": 2, "source": "30"},
    {"row": 5, "col": 2, "source": "40"},
    {"row": 6, "col": 2, "source": "100"},
]


# ---------------------------------------------------------------------------
# Descriptive Central Tendency & Spread Functions
# ---------------------------------------------------------------------------

@register_function(
    "AVEDEV",
    min_args=1,
    max_args=255,
    signature="AVEDEV(number1[, number2, …])",
    summary="Return the average of the absolute deviations of data points from their mean.",
    rules=_STAT_AGG_RULES + " Returns #NUM! when no numeric values are provided.",
    category="Statistical",
    example=("=AVEDEV(2,4,6,8)", 2),
    takes_refs=True,
    array_lifting=False,
)
def fn_avedev(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    if not vals:
        raise FormulaError("#NUM!", "AVEDEV requires at least one numeric value")
    n = len(vals)
    mean = _finite(math.fsum(vals) / n, "AVEDEV mean overflow")
    abs_devs = []
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        abs_devs.append(abs(x - mean))
    return _finite(math.fsum(abs_devs) / n, "AVEDEV overflow")


@register_function(
    "AVERAGEA",
    min_args=1,
    max_args=255,
    signature="AVERAGEA(value1[, value2, …])",
    summary="Return the arithmetic mean of values, counting referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Returns #DIV/0! when no values are provided.",
    category="Statistical",
    example=("=AVERAGEA(B1:B4)", 1.75, _AVERAGEA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_averagea(calc, args, sheet):
    count = 0
    total = 0.0
    comp = 0.0
    for num in iter_numbers_a(calc, args, sheet):
        count += 1
        t = total + num
        if not math.isfinite(t):
            raise FormulaError("#NUM!", "AVERAGEA subtotal exceeds the finite range")
        if abs(total) >= abs(num):
            comp += (total - t) + num
        else:
            comp += (num - t) + total
        total = t
    if count == 0:
        raise FormulaError("#DIV/0!", "AVERAGEA has no values")
    return _finite((total + comp) / count, "AVERAGEA overflow")


@register_function(
    "AVERAGEIF",
    min_args=2,
    max_args=3,
    signature="AVERAGEIF(range, criteria[, average_range])",
    summary="Return the arithmetic mean of numeric cells matching a criterion.",
    rules=(
        _CONDITIONAL_STAT_RULES
        + " average_range defaults to range and must match its shape (#VALUE! otherwise). "
        "Returns #DIV/0! if no numeric cells match."
    ),
    category="Statistical",
    example=('=AVERAGEIF(B1:B3,"Pen",C1:C3)', 3, _COND_IF_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_averageif(calc, args, sheet):
    scope = calc.range_geometry(args[0], sheet)
    if len(args) == 3 and args[2][0] != "missing":
        target = calc.range_geometry(args[2], sheet)
    else:
        target = scope
    if (scope[3] - scope[1], scope[4] - scope[2]) != (target[3] - target[1], target[4] - target[2]):
        raise FormulaError("#VALUE!", "AVERAGEIF ranges require the same shape")
    if args[1][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Criteria must be scalar")
    criterion = Criterion(calc.deref_scalar(calc.evaluate(args[1], sheet)), calc)
    return _criteria_aggregate(calc, [(scope, criterion)], target, "AVERAGEIF")


@register_function(
    "AVERAGEIFS",
    min_args=3,
    max_args=255,
    signature="AVERAGEIFS(average_range, criteria_range1, criteria1[, …])",
    summary="Return the arithmetic mean of numeric cells satisfying all aligned criteria.",
    rules=(
        _CONDITIONAL_STAT_RULES
        + " Accepts 1–127 range/criterion pairs with AND semantics. Returns #DIV/0! if no numeric cells match."
    ),
    category="Statistical",
    example=('=AVERAGEIFS(C1:C4,B1:B4,"Pen",C1:C4,">2")', 5, _COND_IFS_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_averageifs(calc, args, sheet):
    pairs, target = _conditional_multi_args(calc, "AVERAGEIFS", args, sheet)
    return _criteria_aggregate(calc, pairs, target, "AVERAGEIFS")


@register_function(
    "COUNTBLANK",
    min_args=1,
    max_args=1,
    signature="COUNTBLANK(range)",
    summary="Count empty cells and cells evaluating to empty Text in a range.",
    rules=(
        "Single cell or rectangular range. Counts both truly blank cells and cells holding empty Text (\"\"). "
        "Numbers (including 0), Booleans, non-empty Text, and ordinary cell errors are not counted as blank and "
        "do not propagate; #CYCLE! and #LIMIT! propagate. Uses sparse scanning over stored cells."
    ),
    category="Statistical",
    example=("=COUNTBLANK(B1:B4)", 3, _COUNTBLANK_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_countblank(calc, args, sheet):
    scope = calc.range_geometry(args[0], sheet)
    area = (scope[3] - scope[1] + 1) * (scope[4] - scope[2] + 1)
    non_blank = 0
    for idx, (_, _, value) in enumerate(calc.stored(scope, errors=True)):
        if (idx & 63) == 0:
            calc.check()
        if value is not None and not (type(value) is str and value == ""):
            non_blank += 1
    return area - non_blank


@register_function(
    "DEVSQ",
    min_args=1,
    max_args=255,
    signature="DEVSQ(number1[, number2, …])",
    summary="Return the sum of squares of deviations of data points from their sample mean.",
    rules=_STAT_AGG_RULES + " Returns #NUM! when no numeric values are provided.",
    category="Statistical",
    example=("=DEVSQ(2,4,6)", 8),
    takes_refs=True,
    array_lifting=False,
)
def fn_devsq(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    if not vals:
        raise FormulaError("#NUM!", "DEVSQ requires at least one numeric value")
    return _compensated_ss(calc, vals)


@register_function(
    "GEOMEAN",
    min_args=1,
    max_args=255,
    signature="GEOMEAN(number1[, number2, …])",
    summary="Return the geometric mean of positive numbers.",
    rules=_STAT_AGG_RULES + " All numeric values must be strictly positive (> 0); empty inputs or values <= 0 return #NUM!.",
    category="Statistical",
    example=("=ROUND(GEOMEAN(4,9),4)", 6),
    takes_refs=True,
    array_lifting=False,
)
def fn_geomean(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    if not vals:
        raise FormulaError("#NUM!", "GEOMEAN requires at least one positive number")
    logs = []
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        if x <= 0.0:
            raise FormulaError("#NUM!", "GEOMEAN requires all values to be greater than zero")
        logs.append(math.log(x))
    return _finite(math.exp(math.fsum(logs) / len(vals)), "GEOMEAN overflow")


@register_function(
    "HARMEAN",
    min_args=1,
    max_args=255,
    signature="HARMEAN(number1[, number2, …])",
    summary="Return the harmonic mean of positive numbers.",
    rules=_STAT_AGG_RULES + " All numeric values must be strictly positive (> 0); empty inputs or values <= 0 return #NUM!.",
    category="Statistical",
    example=("=ROUND(HARMEAN(2,6),4)", 3),
    takes_refs=True,
    array_lifting=False,
)
def fn_harmean(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    if not vals:
        raise FormulaError("#NUM!", "HARMEAN requires at least one positive number")
    min_val = math.inf
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        if x <= 0.0:
            raise FormulaError("#NUM!", "HARMEAN requires all values to be greater than zero")
        if x < min_val:
            min_val = x
    # Scale by min_val so every term min_val / x lies in (0, 1], preventing reciprocal overflow/underflow.
    scaled_recips = []
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        scaled_recips.append(min_val / x)
    denom = math.fsum(scaled_recips)
    return _finite(min_val * (len(vals) / denom), "HARMEAN overflow")


@register_function(
    "KURT",
    min_args=1,
    max_args=255,
    signature="KURT(number1[, number2, …])",
    summary="Return the sample excess kurtosis of a data set.",
    rules=_STAT_AGG_RULES + " Requires at least 4 data points and a non-zero sample standard deviation (#DIV/0! otherwise).",
    category="Statistical",
    example=("=ROUND(KURT(3,4,5,2,3,4,5,6,4,7),4)", -0.1518),
    takes_refs=True,
    array_lifting=False,
)
def fn_kurt(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    n = len(vals)
    if n < 4:
        raise FormulaError("#DIV/0!", "KURT requires at least four numeric values")
    mean, _, s = mean_var_stdev(vals, sample=True)
    if s == 0.0:
        raise FormulaError("#DIV/0!", "KURT standard deviation is zero")
    z4_terms = []
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        z = (x - mean) / s
        z2 = z * z
        z4_terms.append(z2 * z2)
    z4_sum = _finite(math.fsum(z4_terms), "KURT overflow")
    coeff = (n * (n + 1)) / ((n - 1) * (n - 2) * (n - 3))
    bias = (3.0 * (n - 1) * (n - 1)) / ((n - 2) * (n - 3))
    return _finite(coeff * z4_sum - bias, "KURT overflow")


@register_function(
    "LARGE",
    min_args=2,
    max_args=2,
    signature="LARGE(array, k)",
    summary="Return the k-th largest numeric value in a data set.",
    rules=(
        "array is a range or scalar numeric source (blanks, referenced Text, and referenced Booleans ignored; "
        "errors propagate). k is truncated toward zero and must be between 1 and the number of numeric values (#NUM! otherwise)."
    ),
    category="Statistical",
    example=("=LARGE(B1:B4,2)", 30, _ORDER_4_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_large(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    k = to_int_trunc(calc.scalar_value(args[1], sheet))
    if not vals or k < 1 or k > len(vals):
        raise FormulaError("#NUM!", "LARGE k must be between 1 and the number of numeric values")
    vals.sort(reverse=True)
    return _clean_zero(vals[k - 1])


@register_function(
    "MAXA",
    min_args=1,
    max_args=255,
    signature="MAXA(value1[, value2, …])",
    summary="Return the largest value, treating referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Returns 0 when no values are provided.",
    category="Statistical",
    example=("=MAXA(B1:B3)", 0, _MAXA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_maxa(calc, args, sheet):
    extreme = None
    for num in iter_numbers_a(calc, args, sheet):
        if extreme is None or num > extreme:
            extreme = num
    return 0.0 if extreme is None else _clean_zero(extreme)


@register_function(
    "MAXIFS",
    min_args=3,
    max_args=255,
    signature="MAXIFS(max_range, criteria_range1, criteria1[, …])",
    summary="Return the maximum numeric value among cells satisfying all aligned criteria.",
    rules=(
        _CONDITIONAL_STAT_RULES
        + " Accepts 1–127 range/criterion pairs with AND semantics. Returns 0 when no numeric cells match."
    ),
    category="Statistical",
    example=('=MAXIFS(C1:C4,B1:B4,"Pen",C1:C4,"<6")', 4, _COND_IFS_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.MAXIFS",
    xlfn="_xlfn.",
)
def fn_maxifs(calc, args, sheet):
    pairs, target = _conditional_multi_args(calc, "MAXIFS", args, sheet)
    return _criteria_aggregate(calc, pairs, target, "MAXIFS")


@register_function(
    "MEDIAN",
    min_args=1,
    max_args=255,
    signature="MEDIAN(number1[, number2, …])",
    summary="Return the median of numeric inputs.",
    rules=_STAT_AGG_RULES + " Even counts return the average of the two middle values. Empty inputs return #NUM!.",
    category="Statistical",
    example=("=MEDIAN(1,2,4,9)", 3),
    takes_refs=True,
    array_lifting=False,
)
def fn_median(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    if not vals:
        raise FormulaError("#NUM!", "MEDIAN requires at least one numeric value")
    vals.sort()
    n = len(vals)
    mid = n // 2
    if n % 2 == 1:
        return _clean_zero(vals[mid])
    return _finite(vals[mid - 1] + 0.5 * (vals[mid] - vals[mid - 1]), "MEDIAN overflow")


@register_function(
    "MINA",
    min_args=1,
    max_args=255,
    signature="MINA(value1[, value2, …])",
    summary="Return the smallest value, treating referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Returns 0 when no values are provided.",
    category="Statistical",
    example=("=MINA(B1:B3)", 0, _MINA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_mina(calc, args, sheet):
    extreme = None
    for num in iter_numbers_a(calc, args, sheet):
        if extreme is None or num < extreme:
            extreme = num
    return 0.0 if extreme is None else _clean_zero(extreme)


@register_function(
    "MINIFS",
    min_args=3,
    max_args=255,
    signature="MINIFS(min_range, criteria_range1, criteria1[, …])",
    summary="Return the minimum numeric value among cells satisfying all aligned criteria.",
    rules=(
        _CONDITIONAL_STAT_RULES
        + " Accepts 1–127 range/criterion pairs with AND semantics. Returns 0 when no numeric cells match."
    ),
    category="Statistical",
    example=('=MINIFS(C1:C4,B1:B4,"Pen",C1:C4,">2")', 4, _COND_IFS_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.MINIFS",
    xlfn="_xlfn.",
)
def fn_minifs(calc, args, sheet):
    pairs, target = _conditional_multi_args(calc, "MINIFS", args, sheet)
    return _criteria_aggregate(calc, pairs, target, "MINIFS")


@register_function(
    "MODE.SNGL",
    min_args=1,
    max_args=255,
    signature="MODE.SNGL(number1[, number2, …])",
    summary="Return the most frequently occurring numeric value.",
    rules=_STAT_AGG_RULES + " Ties break by first occurrence. Returns #N/A if there are no duplicate numeric values.",
    category="Statistical",
    example=("=MODE.SNGL(B1:B5)", 2, _MODE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_mode_sngl(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    return mode_single(vals)


# ---------------------------------------------------------------------------
# Percentiles, Quartiles, Percentranks & Ranks (delegated to stats_helpers)
# ---------------------------------------------------------------------------

@register_function(
    "PERCENTILE.EXC",
    min_args=2,
    max_args=2,
    signature="PERCENTILE.EXC(array, k)",
    summary="Return the k-th exclusive percentile of values in a range (0 < k < 1).",
    rules=(
        "array provides numeric inputs (blanks, referenced Text, and referenced Booleans ignored; errors propagate). "
        "Requires 1/(n+1) <= k <= n/(n+1) and non-empty data (#NUM! otherwise). Linearly interpolates using rank k*(n+1)."
    ),
    category="Statistical",
    example=("=PERCENTILE.EXC(B1:B3,0.5)", 20, _ORDER_3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_percentile_exc(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    k = to_number(calc.scalar_value(args[1], sheet))
    vals.sort()
    return percentile(vals, k, inclusive=False)


@register_function(
    "PERCENTILE.INC",
    min_args=2,
    max_args=2,
    signature="PERCENTILE.INC(array, k)",
    summary="Return the k-th inclusive percentile of values in a range (0 <= k <= 1).",
    rules=(
        "array provides numeric inputs (blanks, referenced Text, and referenced Booleans ignored; errors propagate). "
        "Requires 0 <= k <= 1 and non-empty data (#NUM! otherwise). Linearly interpolates using index k*(n-1)."
    ),
    category="Statistical",
    example=("=PERCENTILE.INC(B1:B5,0.25)", 20, _ORDER_5_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_percentile_inc(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    k = to_number(calc.scalar_value(args[1], sheet))
    vals.sort()
    return percentile(vals, k, inclusive=True)


@register_function(
    "PERCENTRANK.EXC",
    min_args=2,
    max_args=3,
    signature="PERCENTRANK.EXC(array, x[, significance])",
    summary="Return the exclusive percentage rank (0..1 exclusive) of a value in a data set.",
    rules=(
        "array provides numeric inputs; empty array or significance < 1 is #NUM!. "
        "x outside [min(array), max(array)] is #N/A. significance truncates toward zero (default 3 decimal places). "
        "Interpolates linearly between neighboring values using rank (i+1)/(n+1)."
    ),
    category="Statistical",
    example=("=PERCENTRANK.EXC(B1:B3,20)", 0.5, _ORDER_3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_percentrank_exc(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    x = to_number(calc.scalar_value(args[1], sheet))
    sig = to_int_trunc(calc.scalar_value(args[2], sheet)) if len(args) == 3 and args[2][0] != "missing" else 3
    vals.sort()
    return percentrank(vals, x, sig, inclusive=False)


@register_function(
    "PERCENTRANK.INC",
    min_args=2,
    max_args=3,
    signature="PERCENTRANK.INC(array, x[, significance])",
    summary="Return the inclusive percentage rank (0..1 inclusive) of a value in a data set.",
    rules=(
        "array provides numeric inputs; empty array or significance < 1 is #NUM!. "
        "x outside [min(array), max(array)] is #N/A. significance truncates toward zero (default 3 decimal places). "
        "Interpolates linearly between neighboring values using rank i/(n-1)."
    ),
    category="Statistical",
    example=("=PERCENTRANK.INC(B1:B5,20)", 0.25, _ORDER_5_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_percentrank_inc(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    x = to_number(calc.scalar_value(args[1], sheet))
    sig = to_int_trunc(calc.scalar_value(args[2], sheet)) if len(args) == 3 and args[2][0] != "missing" else 3
    vals.sort()
    return percentrank(vals, x, sig, inclusive=True)


@register_function(
    "PERMUT",
    min_args=2,
    max_args=2,
    signature="PERMUT(number, number_chosen)",
    summary="Return the number of k-permutations from n distinct items without repetition.",
    rules=(
        "Two scalar numeric arguments truncated toward zero. Negative inputs or number_chosen > number return #NUM!. "
        "PERMUT(n, 0) is 1. Results exceeding binary64 return #NUM!."
    ),
    category="Statistical",
    example=("=PERMUT(5,3)", 60),
)
def fn_permut(calc, args, sheet):
    raw_n = to_number(calc.scalar_value(args[0], sheet))
    raw_k = to_number(calc.scalar_value(args[1], sheet))
    if raw_n < 0.0 or raw_k < 0.0:
        raise FormulaError("#NUM!", "PERMUT requires nonnegative arguments")
    n = math.trunc(raw_n)
    k = math.trunc(raw_k)
    if k > n:
        raise FormulaError("#NUM!", "PERMUT requires number_chosen <= number")
    if k == 0:
        return 1.0
    if k == 1:
        return _finite(float(n), "PERMUT exceeds finite numeric range")
    # For k > 170 and n >= k, P(n, k) >= 171! > DBL_MAX (~1.7977e308).
    if k > 170:
        raise FormulaError("#NUM!", "PERMUT exceeds finite numeric range")
    try:
        log_val = math.lgamma(n + 1) - math.lgamma(n - k + 1)
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", "PERMUT exceeds finite numeric range") from error
    if log_val > 710.0:
        raise FormulaError("#NUM!", "PERMUT exceeds finite numeric range")
    try:
        return _finite(float(math.perm(n, k)), "PERMUT exceeds finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "PERMUT exceeds finite numeric range") from error


@register_function(
    "PERMUTATIONA",
    min_args=2,
    max_args=2,
    signature="PERMUTATIONA(number, number_chosen)",
    summary="Return the number of k-permutations from n items with repetition (n^k).",
    rules=(
        "Two scalar numeric arguments truncated toward zero. Negative inputs return #NUM!. "
        "PERMUTATIONA(0, 0) returns 1; PERMUTATIONA(0, k > 0) returns 0. Results exceeding binary64 return #NUM!."
    ),
    category="Statistical",
    example=("=PERMUTATIONA(3,2)", 9),
    xlfn="_xlfn.",
)
def fn_permutationa(calc, args, sheet):
    raw_n = to_number(calc.scalar_value(args[0], sheet))
    raw_k = to_number(calc.scalar_value(args[1], sheet))
    if raw_n < 0.0 or raw_k < 0.0:
        raise FormulaError("#NUM!", "PERMUTATIONA requires nonnegative arguments")
    n = math.trunc(raw_n)
    k = math.trunc(raw_k)
    if k == 0:
        return 1.0
    if n == 0:
        return 0.0
    if n == 1:
        return 1.0
    if k * math.log(n) > 710.0:
        raise FormulaError("#NUM!", "PERMUTATIONA exceeds finite numeric range")
    try:
        return _finite(float(n ** k), "PERMUTATIONA exceeds finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "PERMUTATIONA exceeds finite numeric range") from error


@register_function(
    "PROB",
    min_args=3,
    max_args=4,
    signature="PROB(x_range, prob_range, lower_limit[, upper_limit])",
    summary="Return the probability that values in a discrete distribution fall within specified limits.",
    rules=(
        "x_range and prob_range must have the same number of data points (#N/A otherwise). "
        "Every probability must lie in [0, 1] and probabilities must sum to 1 within 1e-6 (#NUM! otherwise). "
        "When upper_limit is omitted, returns the probability that x equals lower_limit; otherwise sums probabilities "
        "for lower_limit <= x <= upper_limit. Errors propagate."
    ),
    category="Statistical",
    example=("=PROB(B1:B4,C1:C4,1,2)", 0.5, _PROB_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_prob(calc, args, sheet):
    lower = to_number(calc.scalar_value(args[2], sheet))
    has_upper = len(args) == 4 and args[3][0] != "missing"
    upper = to_number(calc.scalar_value(args[3], sheet)) if has_upper else lower

    probs: list[float] = []
    matched: list[float] = []
    for idx, (x, p) in enumerate(_iter_prob_pairs(calc, args[0], args[1], sheet)):
        if (idx & 63) == 0:
            calc.check()
        if p < 0.0 or p > 1.0:
            raise FormulaError("#NUM!", "PROB probabilities must lie between 0 and 1")
        probs.append(p)
        if has_upper:
            if lower <= x <= upper:
                matched.append(p)
        else:
            if x == lower:
                matched.append(p)

    if not probs:
        raise FormulaError("#NUM!", "PROB requires numeric x and probability values")
    total_prob = math.fsum(probs)
    if abs(total_prob - 1.0) > 1e-6:
        raise FormulaError("#NUM!", "PROB probabilities must sum to 1")
    return _finite(math.fsum(matched), "PROB overflow")


@register_function(
    "QUARTILE.EXC",
    min_args=2,
    max_args=2,
    signature="QUARTILE.EXC(array, quart)",
    summary="Return the exclusive quartile (1..3) of a data set.",
    rules=(
        "array provides numeric inputs (blanks, referenced Text, and referenced Booleans ignored; errors propagate). "
        "quart truncates toward zero and must be 1, 2, or 3 (#NUM! otherwise). Equivalent to PERCENTILE.EXC(array, quart/4)."
    ),
    category="Statistical",
    example=("=QUARTILE.EXC(B1:B3,1)", 10, _ORDER_3_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_quartile_exc(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    quart = to_int_trunc(calc.scalar_value(args[1], sheet))
    if quart < 1 or quart > 3:
        raise FormulaError("#NUM!", "QUARTILE.EXC quart must be 1, 2, or 3")
    vals.sort()
    return percentile(vals, quart * 0.25, inclusive=False)


@register_function(
    "QUARTILE.INC",
    min_args=2,
    max_args=2,
    signature="QUARTILE.INC(array, quart)",
    summary="Return the inclusive quartile (0..4) of a data set.",
    rules=(
        "array provides numeric inputs (blanks, referenced Text, and referenced Booleans ignored; errors propagate). "
        "quart truncates toward zero and must be 0, 1, 2, 3, or 4 (#NUM! otherwise). Equivalent to PERCENTILE.INC(array, quart/4)."
    ),
    category="Statistical",
    example=("=QUARTILE.INC(B1:B5,3)", 40, _ORDER_5_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_quartile_inc(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    quart = to_int_trunc(calc.scalar_value(args[1], sheet))
    if quart < 0 or quart > 4:
        raise FormulaError("#NUM!", "QUARTILE.INC quart must be 0, 1, 2, 3, or 4")
    vals.sort()
    return percentile(vals, quart * 0.25, inclusive=True)


@register_function(
    "RANK.AVG",
    min_args=2,
    max_args=3,
    signature="RANK.AVG(number, ref[, order])",
    summary="Return the rank of a number in a list, averaging tied ranks.",
    rules=(
        "number is a scalar numeric value; ref supplies numeric values (non-numeric referenced cells ignored; errors propagate). "
        "order=0 or omitted ranks descending; non-zero order ranks ascending. Tied values receive their average rank. "
        "Returns #N/A if number is not present in ref."
    ),
    category="Statistical",
    example=("=RANK.AVG(20,B1:B4)", 2.5, _RANK_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_rank_avg(calc, args, sheet):
    x = to_number(calc.scalar_value(args[0], sheet))
    vals = list(iter_numbers(calc, [args[1]], sheet))
    order = to_number(calc.scalar_value(args[2], sheet)) if len(args) == 3 and args[2][0] != "missing" else 0.0
    return rank_value(x, vals, ascending=(order != 0.0), avg_ties=True)


@register_function(
    "RANK.EQ",
    min_args=2,
    max_args=3,
    signature="RANK.EQ(number, ref[, order])",
    summary="Return the rank of a number in a list, assigning ties the top rank.",
    rules=(
        "number is a scalar numeric value; ref supplies numeric values (non-numeric referenced cells ignored; errors propagate). "
        "order=0 or omitted ranks descending; non-zero order ranks ascending. Tied values receive the same top rank. "
        "Returns #N/A if number is not present in ref."
    ),
    category="Statistical",
    example=("=RANK.EQ(20,B1:B4)", 2, _RANK_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_rank_eq(calc, args, sheet):
    x = to_number(calc.scalar_value(args[0], sheet))
    vals = list(iter_numbers(calc, [args[1]], sheet))
    order = to_number(calc.scalar_value(args[2], sheet)) if len(args) == 3 and args[2][0] != "missing" else 0.0
    return rank_value(x, vals, ascending=(order != 0.0), avg_ties=False)


# ---------------------------------------------------------------------------
# Skewness, SMALL, STANDARDIZE, Variance, Standard Deviation & TRIMMEAN
# ---------------------------------------------------------------------------

@register_function(
    "SKEW",
    min_args=1,
    max_args=255,
    signature="SKEW(number1[, number2, …])",
    summary="Return the sample skewness of a distribution.",
    rules=_STAT_AGG_RULES + " Requires at least 3 data points and a non-zero sample standard deviation (#DIV/0! otherwise).",
    category="Statistical",
    example=("=ROUND(SKEW(3,4,5,2,3,4,5,6,4,7),4)", 0.3595),
    takes_refs=True,
    array_lifting=False,
)
def fn_skew(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    n = len(vals)
    if n < 3:
        raise FormulaError("#DIV/0!", "SKEW requires at least three numeric values")
    mean, _, s = mean_var_stdev(vals, sample=True)
    if s == 0.0:
        raise FormulaError("#DIV/0!", "SKEW standard deviation is zero")
    z3_terms = []
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        z = (x - mean) / s
        z3_terms.append(z * z * z)
    z3_sum = _finite(math.fsum(z3_terms), "SKEW overflow")
    return _finite((n / ((n - 1) * (n - 2))) * z3_sum, "SKEW overflow")


@register_function(
    "SKEW.P",
    min_args=1,
    max_args=255,
    signature="SKEW.P(number1[, number2, …])",
    summary="Return the population skewness of a distribution.",
    rules=_STAT_AGG_RULES + " Requires at least 3 data points and a non-zero population standard deviation (#DIV/0! otherwise).",
    category="Statistical",
    example=("=ROUND(SKEW.P(3,4,5,2,3,4,5,6,4,7),4)", 0.3032),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_skew_p(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    n = len(vals)
    if n < 3:
        raise FormulaError("#DIV/0!", "SKEW.P requires at least three numeric values")
    mean, _, sigma = mean_var_stdev(vals, sample=False)
    if sigma == 0.0:
        raise FormulaError("#DIV/0!", "SKEW.P standard deviation is zero")
    z3_terms = []
    for idx, x in enumerate(vals):
        if (idx & 63) == 0:
            calc.check()
        z = (x - mean) / sigma
        z3_terms.append(z * z * z)
    z3_sum = _finite(math.fsum(z3_terms), "SKEW.P overflow")
    return _finite(z3_sum / n, "SKEW.P overflow")


@register_function(
    "SMALL",
    min_args=2,
    max_args=2,
    signature="SMALL(array, k)",
    summary="Return the k-th smallest numeric value in a data set.",
    rules=(
        "array is a range or scalar numeric source (blanks, referenced Text, and referenced Booleans ignored; "
        "errors propagate). k is truncated toward zero and must be between 1 and the number of numeric values (#NUM! otherwise)."
    ),
    category="Statistical",
    example=("=SMALL(B1:B4,2)", 20, _ORDER_4_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_small(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    k = to_int_trunc(calc.scalar_value(args[1], sheet))
    if not vals or k < 1 or k > len(vals):
        raise FormulaError("#NUM!", "SMALL k must be between 1 and the number of numeric values")
    vals.sort()
    return _clean_zero(vals[k - 1])


@register_function(
    "STANDARDIZE",
    min_args=3,
    max_args=3,
    signature="STANDARDIZE(x, mean, standard_dev)",
    summary="Return a normalized z-score (x - mean) / standard_dev.",
    rules="Three scalar numeric arguments. Returns #NUM! if standard_dev <= 0 or the result is non-finite.",
    category="Statistical",
    example=("=STANDARDIZE(42,40,2)", 1),
)
def fn_standardize(calc, args, sheet):
    x = to_number(calc.scalar_value(args[0], sheet))
    mean = to_number(calc.scalar_value(args[1], sheet))
    sd = to_number(calc.scalar_value(args[2], sheet))
    if sd <= 0.0:
        raise FormulaError("#NUM!", "STANDARDIZE standard_dev must be positive")
    return _finite((x - mean) / sd, "STANDARDIZE overflow")


@register_function(
    "STDEV.P",
    min_args=1,
    max_args=255,
    signature="STDEV.P(number1[, number2, …])",
    summary="Return the population standard deviation of numeric inputs.",
    rules=_STAT_AGG_RULES + " Requires at least 1 numeric value (#DIV/0! otherwise).",
    category="Statistical",
    example=("=STDEV.P(2,4,4,4,5,5,7,9)", 2),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_stdev_p(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    return mean_var_stdev(vals, sample=False)[2]


@register_function(
    "STDEV.S",
    min_args=1,
    max_args=255,
    signature="STDEV.S(number1[, number2, …])",
    summary="Return the sample standard deviation of numeric inputs.",
    rules=_STAT_AGG_RULES + " Requires at least 2 numeric values (#DIV/0! otherwise).",
    category="Statistical",
    example=("=STDEV.S(2,4,6)", 2),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_stdev_s(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    return mean_var_stdev(vals, sample=True)[2]


@register_function(
    "STDEVA",
    min_args=1,
    max_args=255,
    signature="STDEVA(value1[, value2, …])",
    summary="Return the sample standard deviation, treating referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Requires at least 2 values (#DIV/0! otherwise).",
    category="Statistical",
    example=("=STDEVA(B1:B3)", 2, _STDEVA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_stdeva(calc, args, sheet):
    vals = list(iter_numbers_a(calc, args, sheet))
    return mean_var_stdev(vals, sample=True)[2]


@register_function(
    "STDEVPA",
    min_args=1,
    max_args=255,
    signature="STDEVPA(value1[, value2, …])",
    summary="Return the population standard deviation, treating referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Requires at least 1 value (#DIV/0! otherwise).",
    category="Statistical",
    example=("=STDEVPA(B1:B4)", 1, _STDEVPA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_stdevpa(calc, args, sheet):
    vals = list(iter_numbers_a(calc, args, sheet))
    return mean_var_stdev(vals, sample=False)[2]


@register_function(
    "TRIMMEAN",
    min_args=2,
    max_args=2,
    signature="TRIMMEAN(array, percent)",
    summary="Return the mean of the interior of a data set after symmetrically trimming extreme values.",
    rules=(
        "array provides numeric inputs (blanks, referenced Text, and referenced Booleans ignored; errors propagate). "
        "percent must satisfy 0 <= percent < 1 (#NUM! otherwise). Trims floor(n * percent / 2) values from each end "
        "(an even total count). Empty array returns #NUM!."
    ),
    category="Statistical",
    example=("=TRIMMEAN(B1:B6,0.4)", 25, _TRIMMEAN_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_trimmean(calc, args, sheet):
    vals = list(iter_numbers(calc, [args[0]], sheet))
    percent = to_number(calc.scalar_value(args[1], sheet))
    if percent < 0.0 or percent >= 1.0:
        raise FormulaError("#NUM!", "TRIMMEAN percent must satisfy 0 <= percent < 1")
    n = len(vals)
    if n == 0:
        raise FormulaError("#NUM!", "TRIMMEAN requires at least one numeric value")
    trim_each = int(math.floor(n * percent / 2.0))
    if 2 * trim_each >= n:
        raise FormulaError("#NUM!", "TRIMMEAN trims all values")
    vals.sort()
    interior = vals[trim_each : n - trim_each] if trim_each > 0 else vals
    return _finite(math.fsum(interior) / len(interior), "TRIMMEAN overflow")


@register_function(
    "VAR.P",
    min_args=1,
    max_args=255,
    signature="VAR.P(number1[, number2, …])",
    summary="Return the population variance of numeric inputs.",
    rules=_STAT_AGG_RULES + " Requires at least 1 numeric value (#DIV/0! otherwise).",
    category="Statistical",
    example=("=VAR.P(2,4,4,4,5,5,7,9)", 4),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_var_p(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    return mean_var_stdev(vals, sample=False)[1]


@register_function(
    "VAR.S",
    min_args=1,
    max_args=255,
    signature="VAR.S(number1[, number2, …])",
    summary="Return the sample variance of numeric inputs.",
    rules=_STAT_AGG_RULES + " Requires at least 2 numeric values (#DIV/0! otherwise).",
    category="Statistical",
    example=("=VAR.S(2,4,6)", 4),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_var_s(calc, args, sheet):
    vals = list(iter_numbers(calc, args, sheet))
    return mean_var_stdev(vals, sample=True)[1]


@register_function(
    "VARA",
    min_args=1,
    max_args=255,
    signature="VARA(value1[, value2, …])",
    summary="Return the sample variance, treating referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Requires at least 2 values (#DIV/0! otherwise).",
    category="Statistical",
    example=("=VARA(B1:B3)", 4, _STDEVA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_vara(calc, args, sheet):
    vals = list(iter_numbers_a(calc, args, sheet))
    return mean_var_stdev(vals, sample=True)[1]


@register_function(
    "VARPA",
    min_args=1,
    max_args=255,
    signature="VARPA(value1[, value2, …])",
    summary="Return the population variance, treating referenced Text as 0 and Booleans as 1/0.",
    rules=_STAT_AGG_A_RULES + " Requires at least 1 value (#DIV/0! otherwise).",
    category="Statistical",
    example=("=VARPA(B1:B4)", 1, _STDEVPA_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_varpa(calc, args, sheet):
    vals = list(iter_numbers_a(calc, args, sheet))
    return mean_var_stdev(vals, sample=False)[1]
