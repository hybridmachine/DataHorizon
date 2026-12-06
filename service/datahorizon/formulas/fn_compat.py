# SPDX-License-Identifier: GPL-3.0-only
"""Excel Compatibility-category legacy statistical and distribution functions (Phase 4, Worker 4B-4).

Implements all 38 Excel 97-2007 Compatibility functions without ``_xlfn.`` prefixes,
preserving exact legacy signatures and domain contracts while delegating all special
mathematical and statistical calculations to ``formulas/special.py`` and
``formulas/stats_helpers.py``.
"""

import math

from ..temporal import Temporal, to_serial
from .arrays import ArrayValue
from .coercion import iter_numbers, to_bool, to_number
from .errors import FormulaError
from .evaluator import FORMULA_CELL_LIMIT, RangeValue
from .refs import ReferenceValue
from .registry import register_function
from .special import (
    binom_cdf,
    binom_inv,
    binom_pmf,
    chisq_inv_rt,
    chisq_pdf,
    chisq_sf,
    expon_cdf,
    expon_pdf,
    f_inv_rt,
    f_sf,
    hypergeom_pmf,
    lgamma,
    lognorm_cdf,
    lognorm_inv,
    negbinom_pmf,
    norm_cdf,
    norm_inv,
    norm_pdf,
    poisson_cdf,
    poisson_pmf,
    reg_beta_i,
    reg_beta_i_inv,
    reg_gamma_p,
    reg_gamma_p_inv,
    t_cdf,
    t_inv,
    weibull_cdf,
    weibull_pdf,
)
from .stats_helpers import (
    chisq_test_pvalue,
    covariance,
    ftest_pvalue,
    mean_var_stdev,
    mode_single,
    percentile,
    percentrank,
    rank_value,
    ttest_pvalue,
    ztest_pvalue,
)

_COMPAT_CATEGORY = "Compatibility"


# ---------------------------------------------------------------------------
# Internal coercion & range-extraction helpers
# ---------------------------------------------------------------------------

def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return 0.0 if value == 0.0 else float(value)


def _arg_number(calc, node, sheet, *, default: float | None = None) -> float:
    if node[0] == "missing":
        return 0.0 if default is None else float(default)
    return to_number(calc.scalar_value(node, sheet), allow_text=True)


def _arg_int(
    calc,
    node,
    sheet,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    default: int | None = None,
    check_raw_max: bool = False,
) -> int:
    if node[0] == "missing":
        if default is not None:
            return default
        num = 0.0
    else:
        num = to_number(calc.scalar_value(node, sheet), allow_text=True)
    if minimum is not None and num < minimum:
        raise FormulaError("#NUM!", f"Argument value {num} is below minimum {minimum}")
    if check_raw_max and maximum is not None and num > maximum:
        raise FormulaError("#NUM!", f"Argument value {num} exceeds maximum {maximum}")
    result = math.trunc(num)
    if minimum is not None and result < minimum:
        raise FormulaError("#NUM!", f"Argument value {result} is below minimum {minimum}")
    if maximum is not None and result > maximum:
        raise FormulaError("#NUM!", f"Argument value {result} exceeds maximum {maximum}")
    return result


def _arg_bool(calc, node, sheet) -> bool:
    if node[0] == "missing":
        return False
    return to_bool(calc.scalar_value(node, sheet), allow_text=True)


def _call_special(name: str, fn, *args) -> float:
    try:
        result = fn(*args)
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", str(error)) from error
    return _finite(result, name)


def _range_number_or_none(value) -> float | None:
    """Convert a cell value in an array argument to finite float, or None for blank/bool/text."""
    if isinstance(value, FormulaError):
        raise value
    if value is None or type(value) is bool:
        return None
    if isinstance(value, Temporal):
        try:
            num = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        if not math.isfinite(num):
            raise FormulaError("#NUM!", "Non-finite temporal serial")
        return 0.0 if num == 0.0 else num
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite numeric value")
        return 0.0 if value == 0.0 else float(value)
    return None


def _resolve_array_arg(calc, node, sheet):
    """Resolve an array argument to ``('scope', scope, shape)``, ``('array', arr, shape)``, or ``('scalar', value, (1, 1))``."""
    kind = node[0]
    if kind == "error":
        raise FormulaError(node[1])
    if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and node[1] == "#"):
        areas = calc.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#REF!", "3D or multi-area references are unsupported here")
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
            raise FormulaError("#REF!", "3D or multi-area references are unsupported here")
        scope = value.areas[0]
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    return "scalar", value, (1, 1)


def _extract_paired_arrays(calc, node1, node2, sheet) -> tuple[list[float], list[float]]:
    """Extract aligned numeric pairs from two equal-sized arrays/references/scalars."""
    k1, v1, s1 = _resolve_array_arg(calc, node1, sheet)
    k2, v2, s2 = _resolve_array_arg(calc, node2, sheet)
    if s1[0] * s1[1] != s2[0] * s2[1]:
        raise FormulaError("#N/A", "Paired ranges must have the same dimensions")

    xs: list[float] = []
    ys: list[float] = []
    if k1 == "scope" and k2 == "scope" and s1 == s2:
        for _, values in calc.aligned([v1, v2]):
            calc.check()
            a = calc.taken(values[0])
            b = calc.taken(values[1])
            na = _range_number_or_none(a)
            nb = _range_number_or_none(b)
            if na is not None and nb is not None:
                xs.append(na)
                ys.append(nb)
        return xs, ys

    def _iter_flat(kind_tag, obj):
        if kind_tag == "scope":
            return calc.range_values(obj, empty=True)
        if kind_tag == "array":
            return obj.iter_flat()
        return (obj,)

    for raw1, raw2 in zip(_iter_flat(k1, v1), _iter_flat(k2, v2)):
        calc.check()
        na = _range_number_or_none(raw1)
        nb = _range_number_or_none(raw2)
        if na is not None and nb is not None:
            xs.append(na)
            ys.append(nb)
    return xs, ys


def _collect_numbers(calc, args, sheet) -> list[float]:
    return list(iter_numbers(calc, args, sheet))


# ---------------------------------------------------------------------------
# Beta Distribution (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "BETADIST",
    min_args=3,
    max_args=5,
    signature="BETADIST(x, alpha, beta[, A[, B]])",
    summary="Return the cumulative beta probability density function (legacy compatibility).",
    rules=(
        "3 to 5 scalar numeric arguments. Always returns the cumulative distribution function "
        "over [A, B] (defaults A=0, B=1). Returns #NUM! when alpha <= 0, beta <= 0, A >= B, "
        "x < A, or x > B."
    ),
    category=_COMPAT_CATEGORY,
    example=("=BETADIST(2,1,1,1,3)", 0.5),
)
def fn_betadist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    lower = _arg_number(calc, args[3], sheet, default=0.0) if len(args) >= 4 else 0.0
    upper = _arg_number(calc, args[4], sheet, default=1.0) if len(args) >= 5 else 1.0
    if alpha <= 0.0 or beta <= 0.0 or lower >= upper or x < lower or x > upper:
        raise FormulaError("#NUM!", "Invalid BETADIST parameters")
    if x == lower:
        return 0.0
    if x == upper:
        return 1.0
    span = upper - lower
    if math.isfinite(span):
        z = (x - lower) / span
    else:
        z = (0.5 * x - 0.5 * lower) / (0.5 * upper - 0.5 * lower)
    z = min(1.0, max(0.0, z))
    return _call_special("BETADIST", reg_beta_i, z, alpha, beta, calc.check)


@register_function(
    "BETAINV",
    min_args=3,
    max_args=5,
    signature="BETAINV(probability, alpha, beta[, A[, B]])",
    summary="Return the inverse of the cumulative beta distribution function (legacy compatibility).",
    rules=(
        "3 to 5 scalar numeric arguments matching BETA.INV over [A, B] (defaults A=0, B=1). "
        "Returns #NUM! when probability <= 0, probability >= 1, alpha <= 0, beta <= 0, or A >= B."
    ),
    category=_COMPAT_CATEGORY,
    example=("=BETAINV(0.5,1,1,1,3)", 2.0),
)
def fn_betainv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    lower = _arg_number(calc, args[3], sheet, default=0.0) if len(args) >= 4 else 0.0
    upper = _arg_number(calc, args[4], sheet, default=1.0) if len(args) >= 5 else 1.0
    if prob <= 0.0 or prob >= 1.0 or alpha <= 0.0 or beta <= 0.0 or lower >= upper:
        raise FormulaError("#NUM!", "Invalid BETAINV parameters")
    u = _call_special("BETAINV", reg_beta_i_inv, prob, alpha, beta, calc.check)
    span = upper - lower
    if math.isfinite(span):
        return _finite(lower + u * span, "BETAINV")
    return _finite((1.0 - u) * lower + u * upper, "BETAINV")


# ---------------------------------------------------------------------------
# Binomial Distribution (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "BINOMDIST",
    min_args=4,
    max_args=4,
    signature="BINOMDIST(number_s, trials, probability_s, cumulative)",
    summary="Return the individual term binomial distribution probability (legacy compatibility).",
    rules=(
        "Four scalar arguments matching BINOM.DIST. number_s and trials are truncated to integers. "
        "Returns #NUM! when number_s < 0, number_s > trials, probability_s < 0, or probability_s > 1."
    ),
    category=_COMPAT_CATEGORY,
    example=("=BINOMDIST(1,2,0.5,FALSE)", 0.5),
)
def fn_binomdist(calc, args, sheet):
    number_s = _arg_int(calc, args[0], sheet, minimum=0)
    trials = _arg_int(calc, args[1], sheet, minimum=0)
    prob = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if number_s > trials or prob < 0.0 or prob > 1.0:
        raise FormulaError("#NUM!", "Invalid BINOMDIST parameters")
    if cumulative:
        return _call_special("BINOMDIST", binom_cdf, number_s, trials, prob, calc.check)
    return _call_special("BINOMDIST", binom_pmf, number_s, trials, prob)


@register_function(
    "CRITBINOM",
    min_args=3,
    max_args=3,
    signature="CRITBINOM(trials, probability_s, alpha)",
    summary="Return the smallest value for which the cumulative binomial distribution is >= alpha.",
    rules=(
        "Three scalar numeric arguments matching BINOM.INV. trials is truncated to a non-negative integer. "
        "Returns #NUM! when trials < 0, probability_s < 0 or > 1, or alpha <= 0 or >= 1."
    ),
    category=_COMPAT_CATEGORY,
    example=("=CRITBINOM(6,0.5,0.75)", 4),
)
def fn_critbinom(calc, args, sheet):
    trials = _arg_int(calc, args[0], sheet, minimum=0)
    prob = _arg_number(calc, args[1], sheet)
    alpha = _arg_number(calc, args[2], sheet)
    if prob < 0.0 or prob > 1.0 or alpha <= 0.0 or alpha >= 1.0:
        raise FormulaError("#NUM!", "Invalid CRITBINOM parameters")
    try:
        return int(binom_inv(trials, prob, alpha, calc.check))
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", str(error)) from error


# ---------------------------------------------------------------------------
# Chi-Square Distribution & Test (3 functions)
# ---------------------------------------------------------------------------

@register_function(
    "CHIDIST",
    min_args=2,
    max_args=2,
    signature="CHIDIST(x, deg_freedom)",
    summary="Return the right-tailed probability of the chi-squared distribution (legacy compatibility).",
    rules=(
        "Two scalar numeric arguments matching CHISQ.DIST.RT. deg_freedom is truncated to an integer "
        "in [1, 10^10]. Returns #NUM! when x < 0 or deg_freedom is out of range."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(CHIDIST(18.307,10),4)", 0.05),
)
def fn_chidist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int(calc, args[1], sheet, minimum=1, maximum=10**10)
    if x < 0.0:
        raise FormulaError("#NUM!", "CHIDIST requires x >= 0")
    return _call_special("CHIDIST", chisq_sf, x, float(df), calc.check)


@register_function(
    "CHIINV",
    min_args=2,
    max_args=2,
    signature="CHIINV(probability, deg_freedom)",
    summary="Return the inverse of the right-tailed chi-squared distribution (legacy compatibility).",
    rules=(
        "Two scalar numeric arguments matching CHISQ.INV.RT. deg_freedom is truncated to an integer "
        "in [1, 10^10]. Returns #NUM! when probability <= 0, probability > 1, or deg_freedom is out of range."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(CHIINV(0.05,10),4)", 18.307),
)
def fn_chiinv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    df = _arg_int(calc, args[1], sheet, minimum=1, maximum=10**10)
    if prob <= 0.0 or prob > 1.0:
        raise FormulaError("#NUM!", "CHIINV requires 0 < probability <= 1")
    return _call_special("CHIINV", chisq_inv_rt, prob, float(df), calc.check)


@register_function(
    "CHITEST",
    min_args=2,
    max_args=2,
    signature="CHITEST(actual_range, expected_range)",
    summary="Return the chi-squared test for independence p-value (legacy compatibility).",
    rules=(
        "Two equal-shaped rectangular ranges matching CHISQ.TEST. Returns #N/A when shapes differ "
        "or ranges are 1x1; #DIV/0! when an expected value is 0 or no numeric pairs exist; "
        "#NUM! when an expected value is negative. Errors propagate."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=ROUND(CHITEST(A2:B4,C2:D4),6)",
        "inputs": [
            {"row": 2, "col": 1, "source": "58"},
            {"row": 2, "col": 2, "source": "35"},
            {"row": 3, "col": 1, "source": "11"},
            {"row": 3, "col": 2, "source": "25"},
            {"row": 4, "col": 1, "source": "10"},
            {"row": 4, "col": 2, "source": "23"},
            {"row": 2, "col": 3, "source": "45.35"},
            {"row": 2, "col": 4, "source": "47.65"},
            {"row": 3, "col": 3, "source": "17.56"},
            {"row": 3, "col": 4, "source": "18.44"},
            {"row": 4, "col": 3, "source": "16.09"},
            {"row": 4, "col": 4, "source": "16.91"},
        ],
        "result": 0.000308,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_chitest(calc, args, sheet):
    k_a, v_a, s_a = _resolve_array_arg(calc, args[0], sheet)
    k_e, v_e, s_e = _resolve_array_arg(calc, args[1], sheet)
    if s_a != s_e:
        raise FormulaError("#N/A", "Actual and expected ranges must have the same dimensions")
    rows, cols = s_a
    if rows == 1 and cols == 1:
        raise FormulaError("#N/A", "CHITEST requires more than one cell")
    if rows * cols > FORMULA_CELL_LIMIT:
        raise FormulaError("#LIMIT!", "CHITEST range exceeds cell limit")

    # Initialize skipped positions to (1.0, 1.0) so non-numeric pairs contribute 0 to chi-square
    # while preserving exact Excel (rows, cols) degrees-of-freedom semantics.
    actual_grid: list[list[float]] = []
    expected_grid: list[list[float]] = []
    for r in range(rows):
        if (r & 63) == 0:
            calc.check()
        actual_grid.append([1.0] * cols)
        expected_grid.append([1.0] * cols)

    valid_pairs = 0
    if k_a == "scope" and k_e == "scope":
        for idx, values in calc.aligned([v_a, v_e]):
            calc.check()
            va = calc.taken(values[0])
            ve = calc.taken(values[1])
            na = _range_number_or_none(va)
            ne = _range_number_or_none(ve)
            if na is not None and ne is not None:
                r, c = divmod(idx, cols)
                actual_grid[r][c] = na
                expected_grid[r][c] = ne
                valid_pairs += 1
    else:
        iter_a = calc.range_values(v_a, empty=True) if k_a == "scope" else v_a.iter_flat()
        iter_e = calc.range_values(v_e, empty=True) if k_e == "scope" else v_e.iter_flat()
        for idx, (va, ve) in enumerate(zip(iter_a, iter_e)):
            calc.check()
            na = _range_number_or_none(va)
            ne = _range_number_or_none(ve)
            if na is not None and ne is not None:
                r, c = divmod(idx, cols)
                actual_grid[r][c] = na
                expected_grid[r][c] = ne
                valid_pairs += 1

    if valid_pairs == 0:
        raise FormulaError("#DIV/0!", "CHITEST requires at least one numeric pair")
    return chisq_test_pvalue(actual_grid, expected_grid, calc.check)


# ---------------------------------------------------------------------------
# Confidence, Covariance, Exponential (3 functions)
# ---------------------------------------------------------------------------

@register_function(
    "CONFIDENCE",
    min_args=3,
    max_args=3,
    signature="CONFIDENCE(alpha, standard_dev, size)",
    summary="Return the confidence interval half-width for a population mean using a normal distribution.",
    rules=(
        "Three scalar numeric arguments matching CONFIDENCE.NORM. size is truncated to an integer >= 1. "
        "Returns #NUM! when alpha <= 0, alpha >= 1, standard_dev <= 0, or size < 1."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(CONFIDENCE(0.05,2.5,50),6)", 0.692952),
)
def fn_confidence(calc, args, sheet):
    alpha = _arg_number(calc, args[0], sheet)
    sd = _arg_number(calc, args[1], sheet)
    size = _arg_int(calc, args[2], sheet, minimum=1)
    if alpha <= 0.0 or alpha >= 1.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "Invalid CONFIDENCE parameters")
    z = -_call_special("CONFIDENCE", norm_inv, 0.5 * alpha)
    return _finite(z * sd / math.sqrt(float(size)), "CONFIDENCE")


@register_function(
    "COVAR",
    min_args=2,
    max_args=2,
    signature="COVAR(array1, array2)",
    summary="Return population covariance, the average of products of deviations for paired data points.",
    rules=(
        "Two equal-shaped ranges or arrays matching COVARIANCE.P (population denominator N). "
        "Skips positions where either side is blank, Boolean, or text; propagates errors. "
        "Returns #N/A on shape mismatch and #DIV/0! when no numeric pairs exist."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=COVAR(A2:A5,B2:B5)",
        "inputs": [
            {"row": 2, "col": 1, "source": "1"},
            {"row": 3, "col": 1, "source": "2"},
            {"row": 4, "col": 1, "source": "3"},
            {"row": 5, "col": 1, "source": "4"},
            {"row": 2, "col": 2, "source": "2"},
            {"row": 3, "col": 2, "source": "4"},
            {"row": 4, "col": 2, "source": "6"},
            {"row": 5, "col": 2, "source": "8"},
        ],
        "result": 2.5,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_covar(calc, args, sheet):
    xs, ys = _extract_paired_arrays(calc, args[0], args[1], sheet)
    return covariance(xs, ys, sample=False)


@register_function(
    "EXPONDIST",
    min_args=3,
    max_args=3,
    signature="EXPONDIST(x, lambda, cumulative)",
    summary="Return the exponential distribution PDF or CDF (legacy compatibility).",
    rules=(
        "Three scalar arguments matching EXPON.DIST. Returns #NUM! when x < 0 or lambda <= 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=EXPONDIST(0,2,FALSE)", 2.0),
)
def fn_expondist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    lam = _arg_number(calc, args[1], sheet)
    cumulative = _arg_bool(calc, args[2], sheet)
    if x < 0.0 or lam <= 0.0:
        raise FormulaError("#NUM!", "Invalid EXPONDIST parameters")
    if cumulative:
        return _call_special("EXPONDIST", expon_cdf, x, lam)
    return _call_special("EXPONDIST", expon_pdf, x, lam)


# ---------------------------------------------------------------------------
# F Distribution & Test (3 functions)
# ---------------------------------------------------------------------------

@register_function(
    "FDIST",
    min_args=3,
    max_args=3,
    signature="FDIST(x, deg_freedom1, deg_freedom2)",
    summary="Return the right-tailed F probability distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments matching F.DIST.RT. Degrees of freedom are truncated to "
        "integers in [1, 10^10 - 1]. Returns #NUM! when x < 0 or degrees of freedom are out of range."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(FDIST(15.20686486,6,4),4)", 0.01),
)
def fn_fdist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    d1 = _arg_int(calc, args[1], sheet, minimum=1, maximum=10**10 - 1)
    d2 = _arg_int(calc, args[2], sheet, minimum=1, maximum=10**10 - 1)
    if x < 0.0:
        raise FormulaError("#NUM!", "FDIST requires x >= 0")
    return _call_special("FDIST", f_sf, x, float(d1), float(d2), calc.check)


@register_function(
    "FINV",
    min_args=3,
    max_args=3,
    signature="FINV(probability, deg_freedom1, deg_freedom2)",
    summary="Return the inverse of the right-tailed F probability distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments matching F.INV.RT. Degrees of freedom are truncated to "
        "integers in [1, 10^10 - 1]. Returns #NUM! when probability <= 0, probability > 1, "
        "or degrees of freedom are out of range."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(FINV(0.01,6,4),4)", 15.2069),
)
def fn_finv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    d1 = _arg_int(calc, args[1], sheet, minimum=1, maximum=10**10 - 1)
    d2 = _arg_int(calc, args[2], sheet, minimum=1, maximum=10**10 - 1)
    if prob <= 0.0 or prob > 1.0:
        raise FormulaError("#NUM!", "FINV requires 0 < probability <= 1")
    return _call_special("FINV", f_inv_rt, prob, float(d1), float(d2), calc.check)


@register_function(
    "FTEST",
    min_args=2,
    max_args=2,
    signature="FTEST(array1, array2)",
    summary="Return the two-tailed F-test probability that two samples have equal variances.",
    rules=(
        "Two numeric ranges or arrays matching F.TEST. Ignores blanks, Booleans, and text in ranges; "
        "propagates errors. Returns #DIV/0! when either sample has fewer than 2 numeric values or zero variance."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=ROUND(FTEST(A2:A6,B2:B6),4)",
        "inputs": [
            {"row": 2, "col": 1, "source": "6"},
            {"row": 3, "col": 1, "source": "7"},
            {"row": 4, "col": 1, "source": "9"},
            {"row": 5, "col": 1, "source": "15"},
            {"row": 6, "col": 1, "source": "21"},
            {"row": 2, "col": 2, "source": "20"},
            {"row": 3, "col": 2, "source": "28"},
            {"row": 4, "col": 2, "source": "31"},
            {"row": 5, "col": 2, "source": "38"},
            {"row": 6, "col": 2, "source": "40"},
        ],
        "result": 0.6483,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_ftest(calc, args, sheet):
    xs = _collect_numbers(calc, [args[0]], sheet)
    ys = _collect_numbers(calc, [args[1]], sheet)
    return ftest_pvalue(xs, ys, calc.check)


# ---------------------------------------------------------------------------
# Gamma Distribution (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "GAMMADIST",
    min_args=4,
    max_args=4,
    signature="GAMMADIST(x, alpha, beta, cumulative)",
    summary="Return the gamma distribution PDF or CDF (legacy compatibility).",
    rules=(
        "Four scalar arguments matching GAMMA.DIST (shape alpha > 0, scale beta > 0, x >= 0). "
        "Returns #NUM! on domain violations or when x = 0, alpha < 1, and cumulative is FALSE."
    ),
    category=_COMPAT_CATEGORY,
    example=("=GAMMADIST(0,1,2,FALSE)", 0.5),
)
def fn_gammadist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if x < 0.0 or alpha <= 0.0 or beta <= 0.0:
        raise FormulaError("#NUM!", "Invalid GAMMADIST parameters")
    if cumulative:
        z = x / beta
        if not math.isfinite(z):
            return 1.0
        return _call_special("GAMMADIST", reg_gamma_p, alpha, z, calc.check)
    if x == 0.0:
        if alpha < 1.0:
            raise FormulaError("#NUM!", "GAMMADIST PDF diverges at x=0 for alpha < 1")
        if alpha == 1.0:
            return _finite(1.0 / beta, "GAMMADIST")
        return 0.0
    z2 = 2.0 * (x / beta)
    df2 = 2.0 * alpha
    scale = 2.0 / beta
    if math.isfinite(z2) and math.isfinite(df2) and math.isfinite(scale):
        return _finite(scale * _call_special("GAMMADIST", chisq_pdf, z2, df2), "GAMMADIST")
    try:
        log_val = (alpha - 1.0) * math.log(x) - alpha * math.log(beta) - (x / beta) - lgamma(alpha)
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", str(error)) from error
    if log_val < -745.1332191019412:
        return 0.0
    if log_val > 709.782712893384:
        raise FormulaError("#NUM!", "GAMMADIST overflow")
    return _finite(math.exp(log_val), "GAMMADIST")


@register_function(
    "GAMMAINV",
    min_args=3,
    max_args=3,
    signature="GAMMAINV(probability, alpha, beta)",
    summary="Return the inverse of the gamma cumulative distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments matching GAMMA.INV. Returns #NUM! when probability < 0, "
        "probability >= 1, alpha <= 0, or beta <= 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(GAMMAINV(0.068094,9,2),4)", 10.0),
)
def fn_gammainv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    if prob < 0.0 or prob >= 1.0 or alpha <= 0.0 or beta <= 0.0:
        raise FormulaError("#NUM!", "Invalid GAMMAINV parameters")
    std_x = _call_special("GAMMAINV", reg_gamma_p_inv, alpha, prob, calc.check)
    return _finite(beta * std_x, "GAMMAINV")


# ---------------------------------------------------------------------------
# Hypergeometric, Lognormal, Negative Binomial, Poisson, Weibull (7 functions)
# ---------------------------------------------------------------------------

@register_function(
    "HYPGEOMDIST",
    min_args=4,
    max_args=4,
    signature="HYPGEOMDIST(sample_s, number_sample, population_s, number_pop)",
    summary="Return the hypergeometric distribution probability mass function (legacy compatibility).",
    rules=(
        "Four scalar numeric arguments truncated to integers; always returns the PMF (no cumulative "
        "argument). Returns #NUM! when number_pop <= 0, number_sample <= 0 or > number_pop, "
        "population_s <= 0 or > number_pop, or sample_s is outside [max(0, n+M-N), min(n, M)]."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(HYPGEOMDIST(1,4,8,20),6)", 0.363261),
)
def fn_hypgeomdist(calc, args, sheet):
    sample_s = _arg_int(calc, args[0], sheet, minimum=0)
    number_sample = _arg_int(calc, args[1], sheet, minimum=1)
    population_s = _arg_int(calc, args[2], sheet, minimum=1)
    number_pop = _arg_int(calc, args[3], sheet, minimum=1)
    lo = max(0, number_sample + population_s - number_pop)
    hi = min(number_sample, population_s)
    if number_sample > number_pop or population_s > number_pop or sample_s < lo or sample_s > hi:
        raise FormulaError("#NUM!", "Invalid HYPGEOMDIST parameters")
    return _call_special("HYPGEOMDIST", hypergeom_pmf, sample_s, number_sample, population_s, number_pop)


@register_function(
    "LOGINV",
    min_args=3,
    max_args=3,
    signature="LOGINV(probability, mean, standard_dev)",
    summary="Return the inverse of the lognormal cumulative distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments matching LOGNORM.INV. Returns #NUM! when probability <= 0, "
        "probability >= 1, or standard_dev <= 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=LOGINV(0.5,0,1)", 1.0),
)
def fn_loginv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    if prob <= 0.0 or prob >= 1.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "Invalid LOGINV parameters")
    return _call_special("LOGINV", lognorm_inv, prob, mean, sd)


@register_function(
    "LOGNORMDIST",
    min_args=3,
    max_args=3,
    signature="LOGNORMDIST(x, mean, standard_dev)",
    summary="Return the cumulative lognormal distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments; always returns the cumulative distribution function "
        "(no cumulative argument). Returns #NUM! when x <= 0 or standard_dev <= 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=LOGNORMDIST(1,0,1)", 0.5),
)
def fn_lognormdist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    if x <= 0.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "Invalid LOGNORMDIST parameters")
    return _call_special("LOGNORMDIST", lognorm_cdf, x, mean, sd)


@register_function(
    "NEGBINOMDIST",
    min_args=3,
    max_args=3,
    signature="NEGBINOMDIST(number_f, number_s, probability_s)",
    summary="Return the negative binomial distribution probability mass function (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments; always returns the PMF (no cumulative argument). "
        "number_f and number_s are truncated to integers. Returns #NUM! when number_f < 0, "
        "number_s < 1, probability_s <= 0, or probability_s > 1."
    ),
    category=_COMPAT_CATEGORY,
    example=("=NEGBINOMDIST(0,1,0.5)", 0.5),
)
def fn_negbinomdist(calc, args, sheet):
    number_f = _arg_int(calc, args[0], sheet, minimum=0)
    number_s = _arg_int(calc, args[1], sheet, minimum=1)
    prob = _arg_number(calc, args[2], sheet)
    if prob <= 0.0 or prob > 1.0:
        raise FormulaError("#NUM!", "Invalid NEGBINOMDIST parameters")
    return _call_special("NEGBINOMDIST", negbinom_pmf, number_f, number_s, prob)


@register_function(
    "POISSON",
    min_args=3,
    max_args=3,
    signature="POISSON(x, mean, cumulative)",
    summary="Return the Poisson distribution PMF or CDF (legacy compatibility).",
    rules=(
        "Three scalar arguments matching POISSON.DIST. x is truncated to a non-negative integer. "
        "Returns #NUM! when x < 0 or mean < 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(POISSON(2,5,TRUE),6)", 0.124652),
)
def fn_poisson(calc, args, sheet):
    x = _arg_int(calc, args[0], sheet, minimum=0)
    mean = _arg_number(calc, args[1], sheet)
    cumulative = _arg_bool(calc, args[2], sheet)
    if mean < 0.0:
        raise FormulaError("#NUM!", "POISSON requires mean >= 0")
    if cumulative:
        return _call_special("POISSON", poisson_cdf, x, mean, calc.check)
    return _call_special("POISSON", poisson_pmf, x, mean)


@register_function(
    "WEIBULL",
    min_args=4,
    max_args=4,
    signature="WEIBULL(x, alpha, beta, cumulative)",
    summary="Return the Weibull distribution PDF or CDF (legacy compatibility).",
    rules=(
        "Four scalar arguments matching WEIBULL.DIST. Returns #NUM! when x < 0, alpha <= 0, "
        "beta <= 0, or when x = 0, alpha < 1, and cumulative is FALSE."
    ),
    category=_COMPAT_CATEGORY,
    example=("=WEIBULL(0,1,2,FALSE)", 0.5),
)
def fn_weibull(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if x < 0.0 or alpha <= 0.0 or beta <= 0.0:
        raise FormulaError("#NUM!", "Invalid WEIBULL parameters")
    if cumulative:
        return _call_special("WEIBULL", weibull_cdf, x, alpha, beta)
    return _call_special("WEIBULL", weibull_pdf, x, alpha, beta)


# ---------------------------------------------------------------------------
# Normal Distributions (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "NORMDIST",
    min_args=4,
    max_args=4,
    signature="NORMDIST(x, mean, standard_dev, cumulative)",
    summary="Return the normal distribution PDF or CDF (legacy compatibility).",
    rules=(
        "Four scalar arguments matching NORM.DIST. Returns #NUM! when standard_dev <= 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=NORMDIST(10,10,2,TRUE)", 0.5),
)
def fn_normdist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if sd <= 0.0:
        raise FormulaError("#NUM!", "NORMDIST requires standard_dev > 0")
    z = (x - mean) / sd
    if not math.isfinite(z):
        if cumulative:
            return 1.0 if x > mean else 0.0
        return 0.0
    if cumulative:
        return _call_special("NORMDIST", norm_cdf, z)
    return _finite(_call_special("NORMDIST", norm_pdf, z) / sd, "NORMDIST")


@register_function(
    "NORMINV",
    min_args=3,
    max_args=3,
    signature="NORMINV(probability, mean, standard_dev)",
    summary="Return the inverse of the normal cumulative distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments matching NORM.INV. Returns #NUM! when probability <= 0, "
        "probability >= 1, or standard_dev <= 0."
    ),
    category=_COMPAT_CATEGORY,
    example=("=NORMINV(0.5,10,2)", 10.0),
)
def fn_norminv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    if prob <= 0.0 or prob >= 1.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "Invalid NORMINV parameters")
    z = _call_special("NORMINV", norm_inv, prob)
    return _finite(mean + sd * z, "NORMINV")


@register_function(
    "NORMSDIST",
    min_args=1,
    max_args=1,
    signature="NORMSDIST(z)",
    summary="Return the standard normal cumulative distribution function (legacy compatibility).",
    rules=(
        "One scalar numeric argument; always returns the standard normal CDF Phi(z) "
        "(no cumulative argument)."
    ),
    category=_COMPAT_CATEGORY,
    example=("=NORMSDIST(0)", 0.5),
)
def fn_normsdist(calc, args, sheet):
    z = _arg_number(calc, args[0], sheet)
    return _call_special("NORMSDIST", norm_cdf, z)


@register_function(
    "NORMSINV",
    min_args=1,
    max_args=1,
    signature="NORMSINV(probability)",
    summary="Return the inverse of the standard normal cumulative distribution (legacy compatibility).",
    rules=(
        "One scalar numeric argument matching NORM.S.INV. Returns #NUM! when probability <= 0 "
        "or probability >= 1."
    ),
    category=_COMPAT_CATEGORY,
    example=("=NORMSINV(0.5)", 0.0),
)
def fn_normsinv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    if prob <= 0.0 or prob >= 1.0:
        raise FormulaError("#NUM!", "NORMSINV requires 0 < probability < 1")
    return _call_special("NORMSINV", norm_inv, prob)


# ---------------------------------------------------------------------------
# Student's t Distribution & Test (3 functions)
# ---------------------------------------------------------------------------

@register_function(
    "TDIST",
    min_args=3,
    max_args=3,
    signature="TDIST(x, deg_freedom, tails)",
    summary="Return the one-tailed or two-tailed Student's t-distribution (legacy compatibility).",
    rules=(
        "Three scalar numeric arguments. Requires x >= 0, deg_freedom truncated to integer >= 1, "
        "and tails truncated to 1 (right-tail) or 2 (two-tail). Returns #NUM! on domain violations."
    ),
    category=_COMPAT_CATEGORY,
    example=("=TDIST(1,1,2)", 0.5),
)
def fn_tdist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int(calc, args[1], sheet, minimum=1)
    tails = _arg_int(calc, args[2], sheet)
    if x < 0.0 or tails not in (1, 2):
        raise FormulaError("#NUM!", "TDIST requires x >= 0 and tails in {1, 2}")
    # By symmetry P(T >= x) = P(T <= -x), avoiding cancellation near 1 for large x.
    p_right = _call_special("TDIST", t_cdf, -x, float(df), calc.check)
    if tails == 1:
        return p_right
    return _finite(min(1.0, 2.0 * p_right), "TDIST")


@register_function(
    "TINV",
    min_args=2,
    max_args=2,
    signature="TINV(probability, deg_freedom)",
    summary="Return the two-tailed inverse of the Student's t-distribution (legacy compatibility).",
    rules=(
        "Two scalar numeric arguments matching T.INV.2T. Requires 0 < probability <= 1 and "
        "deg_freedom truncated to integer >= 1. Returns #NUM! on domain violations."
    ),
    category=_COMPAT_CATEGORY,
    example=("=ROUND(TINV(0.05464493,60),4)", 1.96),
)
def fn_tinv(calc, args, sheet):
    prob = _arg_number(calc, args[0], sheet)
    df = _arg_int(calc, args[1], sheet, minimum=1)
    if prob <= 0.0 or prob > 1.0:
        raise FormulaError("#NUM!", "TINV requires 0 < probability <= 1")
    # -t_inv(prob / 2, df) == t_inv(1 - prob / 2, df) without 1 - prob/2 cancellation.
    return _finite(-_call_special("TINV", t_inv, 0.5 * prob, float(df), calc.check), "TINV")


@register_function(
    "TTEST",
    min_args=4,
    max_args=4,
    signature="TTEST(array1, array2, tails, type)",
    summary="Return the probability associated with a Student's t-test (legacy compatibility).",
    rules=(
        "Four arguments matching T.TEST: tails in {1, 2}, type in {1=paired, 2=homoscedastic, 3=Welch}. "
        "Paired mode requires equal-shaped ranges (#N/A otherwise) and keeps aligned numeric pairs. "
        "Two-sample modes extract numeric values independently. Errors propagate."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=ROUND(TTEST(A2:A10,B2:B10,2,1),6)",
        "inputs": [
            {"row": 2, "col": 1, "source": "3"},
            {"row": 3, "col": 1, "source": "4"},
            {"row": 4, "col": 1, "source": "5"},
            {"row": 5, "col": 1, "source": "8"},
            {"row": 6, "col": 1, "source": "9"},
            {"row": 7, "col": 1, "source": "1"},
            {"row": 8, "col": 1, "source": "2"},
            {"row": 9, "col": 1, "source": "4"},
            {"row": 10, "col": 1, "source": "5"},
            {"row": 2, "col": 2, "source": "6"},
            {"row": 3, "col": 2, "source": "19"},
            {"row": 4, "col": 2, "source": "3"},
            {"row": 5, "col": 2, "source": "2"},
            {"row": 6, "col": 2, "source": "14"},
            {"row": 7, "col": 2, "source": "4"},
            {"row": 8, "col": 2, "source": "5"},
            {"row": 9, "col": 2, "source": "17"},
            {"row": 10, "col": 2, "source": "1"},
        ],
        "result": 0.196016,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_ttest(calc, args, sheet):
    tails = _arg_int(calc, args[2], sheet)
    kind = _arg_int(calc, args[3], sheet)
    if tails not in (1, 2):
        raise FormulaError("#NUM!", "TTEST tails must be 1 or 2")
    if kind not in (1, 2, 3):
        raise FormulaError("#NUM!", "TTEST type must be 1, 2, or 3")
    if kind == 1:
        xs, ys = _extract_paired_arrays(calc, args[0], args[1], sheet)
    else:
        xs = _collect_numbers(calc, [args[0]], sheet)
        ys = _collect_numbers(calc, [args[1]], sheet)
    return ttest_pvalue(xs, ys, tails, kind, calc.check)


# ---------------------------------------------------------------------------
# Descriptive & Order Statistics (10 functions)
# ---------------------------------------------------------------------------

@register_function(
    "MODE",
    min_args=1,
    max_args=255,
    signature="MODE(number1[, number2, ...])",
    summary="Return the most frequently occurring value in a dataset (legacy compatibility).",
    rules=(
        "1 to 255 arguments matching MODE.SNGL. Ignores blanks, Booleans, and text in ranges; "
        "coerces direct Booleans and numeric text; propagates errors. Ties break by first occurrence. "
        "Returns #N/A if there are no duplicate values."
    ),
    category=_COMPAT_CATEGORY,
    example=("=MODE(1,2,2,3,3,3)", 3.0),
    takes_refs=True,
    array_lifting=False,
)
def fn_mode(calc, args, sheet):
    return mode_single(_collect_numbers(calc, args, sheet))


@register_function(
    "PERCENTILE",
    min_args=2,
    max_args=2,
    signature="PERCENTILE(array, k)",
    summary="Return the k-th inclusive percentile of values in a range (legacy compatibility).",
    rules=(
        "Two arguments matching PERCENTILE.INC. Requires 0 <= k <= 1 and at least one numeric value "
        "in array (#NUM! otherwise). Ignores blanks, Booleans, and text in ranges; propagates errors."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=PERCENTILE(A2:A5,0.5)",
        "inputs": [
            {"row": 2, "col": 1, "source": "1"},
            {"row": 3, "col": 1, "source": "2"},
            {"row": 4, "col": 1, "source": "3"},
            {"row": 5, "col": 1, "source": "4"},
        ],
        "result": 2.5,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_percentile(calc, args, sheet):
    values = _collect_numbers(calc, [args[0]], sheet)
    k = _arg_number(calc, args[1], sheet)
    values.sort()
    return percentile(values, k, inclusive=True)


@register_function(
    "PERCENTRANK",
    min_args=2,
    max_args=3,
    signature="PERCENTRANK(array, x[, significance])",
    summary="Return the inclusive percentage rank of a value in a dataset (legacy compatibility).",
    rules=(
        "2 or 3 arguments matching PERCENTRANK.INC. significance defaults to 3 and truncates to "
        "an integer >= 1 (#NUM! if < 1 or array is empty). Returns #N/A if x lies outside array bounds."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=PERCENTRANK(A2:A5,2)",
        "inputs": [
            {"row": 2, "col": 1, "source": "1"},
            {"row": 3, "col": 1, "source": "2"},
            {"row": 4, "col": 1, "source": "2"},
            {"row": 5, "col": 1, "source": "4"},
        ],
        "result": 0.333,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_percentrank(calc, args, sheet):
    values = _collect_numbers(calc, [args[0]], sheet)
    x = _arg_number(calc, args[1], sheet)
    sig = _arg_int(calc, args[2], sheet, minimum=1, default=3) if len(args) >= 3 else 3
    values.sort()
    return percentrank(values, x, sig, inclusive=True)


@register_function(
    "QUARTILE",
    min_args=2,
    max_args=2,
    signature="QUARTILE(array, quart)",
    summary="Return the inclusive quartile of a dataset (legacy compatibility).",
    rules=(
        "Two arguments matching QUARTILE.INC. quart must be in [0, 4] and is truncated to an integer "
        "(0=MIN, 1=25%, 2=MEDIAN, 3=75%, 4=MAX). Returns #NUM! when array is empty or quart is out of range."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=QUARTILE(A2:A6,1)",
        "inputs": [
            {"row": 2, "col": 1, "source": "1"},
            {"row": 3, "col": 1, "source": "2"},
            {"row": 4, "col": 1, "source": "4"},
            {"row": 5, "col": 1, "source": "7"},
            {"row": 6, "col": 1, "source": "8"},
        ],
        "result": 2.0,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_quartile(calc, args, sheet):
    values = _collect_numbers(calc, [args[0]], sheet)
    quart = _arg_int(calc, args[1], sheet, minimum=0, maximum=4, check_raw_max=True)
    values.sort()
    return percentile(values, quart / 4.0, inclusive=True)


@register_function(
    "RANK",
    min_args=2,
    max_args=3,
    signature="RANK(number, ref[, order])",
    summary="Return the rank of a number in a list of numbers (legacy compatibility).",
    rules=(
        "2 or 3 arguments matching RANK.EQ. order=0 or omitted ranks descending; any nonzero order "
        "ranks ascending. Ties receive the top rank. Returns #N/A if number is not found in ref."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=RANK(3.5,A2:A6)",
        "inputs": [
            {"row": 2, "col": 1, "source": "7"},
            {"row": 3, "col": 1, "source": "3.5"},
            {"row": 4, "col": 1, "source": "3.5"},
            {"row": 5, "col": 1, "source": "1"},
            {"row": 6, "col": 1, "source": "2"},
        ],
        "result": 2.0,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_rank(calc, args, sheet):
    number = _arg_number(calc, args[0], sheet)
    values = _collect_numbers(calc, [args[1]], sheet)
    order = _arg_number(calc, args[2], sheet, default=0.0) if len(args) >= 3 else 0.0
    return rank_value(number, values, ascending=(order != 0.0), avg_ties=False)


@register_function(
    "STDEV",
    min_args=1,
    max_args=255,
    signature="STDEV(number1[, number2, ...])",
    summary="Estimate standard deviation based on a sample (legacy compatibility).",
    rules=(
        "1 to 255 arguments matching STDEV.S (denominator N - 1). Ignores blanks, Booleans, and text "
        "in ranges; coerces direct Booleans and numeric text; propagates errors. Returns #DIV/0! "
        "when fewer than 2 numeric values are supplied."
    ),
    category=_COMPAT_CATEGORY,
    example=("=STDEV(0,2,4)", 2.0),
    takes_refs=True,
    array_lifting=False,
)
def fn_stdev(calc, args, sheet):
    return mean_var_stdev(_collect_numbers(calc, args, sheet), sample=True)[2]


@register_function(
    "STDEVP",
    min_args=1,
    max_args=255,
    signature="STDEVP(number1[, number2, ...])",
    summary="Calculate standard deviation based on the entire population (legacy compatibility).",
    rules=(
        "1 to 255 arguments matching STDEV.P (denominator N). Ignores blanks, Booleans, and text "
        "in ranges; coerces direct Booleans and numeric text; propagates errors. Returns #DIV/0! "
        "when no numeric values are supplied."
    ),
    category=_COMPAT_CATEGORY,
    example=("=STDEVP(2,4,4,4,5,5,7,9)", 2.0),
    takes_refs=True,
    array_lifting=False,
)
def fn_stdevp(calc, args, sheet):
    return mean_var_stdev(_collect_numbers(calc, args, sheet), sample=False)[2]


@register_function(
    "VAR",
    min_args=1,
    max_args=255,
    signature="VAR(number1[, number2, ...])",
    summary="Estimate variance based on a sample (legacy compatibility).",
    rules=(
        "1 to 255 arguments matching VAR.S (denominator N - 1). Ignores blanks, Booleans, and text "
        "in ranges; coerces direct Booleans and numeric text; propagates errors. Returns #DIV/0! "
        "when fewer than 2 numeric values are supplied."
    ),
    category=_COMPAT_CATEGORY,
    example=("=VAR(0,2,4)", 4.0),
    takes_refs=True,
    array_lifting=False,
)
def fn_var(calc, args, sheet):
    return mean_var_stdev(_collect_numbers(calc, args, sheet), sample=True)[1]


@register_function(
    "VARP",
    min_args=1,
    max_args=255,
    signature="VARP(number1[, number2, ...])",
    summary="Calculate variance based on the entire population (legacy compatibility).",
    rules=(
        "1 to 255 arguments matching VAR.P (denominator N). Ignores blanks, Booleans, and text "
        "in ranges; coerces direct Booleans and numeric text; propagates errors. Returns #DIV/0! "
        "when no numeric values are supplied."
    ),
    category=_COMPAT_CATEGORY,
    example=("=VARP(2,4,4,4,5,5,7,9)", 4.0),
    takes_refs=True,
    array_lifting=False,
)
def fn_varp(calc, args, sheet):
    return mean_var_stdev(_collect_numbers(calc, args, sheet), sample=False)[1]


@register_function(
    "ZTEST",
    min_args=2,
    max_args=3,
    signature="ZTEST(array, x[, sigma])",
    summary="Return the one-tailed right p-value of a z-test (legacy compatibility).",
    rules=(
        "2 or 3 arguments matching Z.TEST. Uses sample standard deviation when sigma is omitted. "
        "Returns #N/A when array has no numeric values, #DIV/0! when sigma = 0 or sample size < 2 "
        "with omitted sigma or zero sample variance, and #NUM! when sigma < 0."
    ),
    category=_COMPAT_CATEGORY,
    example={
        "formula": "=ZTEST(A2:A5,2.5)",
        "inputs": [
            {"row": 2, "col": 1, "source": "1"},
            {"row": 3, "col": 1, "source": "2"},
            {"row": 4, "col": 1, "source": "3"},
            {"row": 5, "col": 1, "source": "4"},
        ],
        "result": 0.5,
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_ztest(calc, args, sheet):
    values = _collect_numbers(calc, [args[0]], sheet)
    x = _arg_number(calc, args[1], sheet)
    if len(args) >= 3 and args[2][0] != "missing":
        sigma = _arg_number(calc, args[2], sheet)
    else:
        sigma = None
    return ztest_pvalue(values, x, sigma=sigma)
