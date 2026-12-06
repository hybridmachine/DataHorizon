# SPDX-License-Identifier: GPL-3.0-only
"""Excel modern probability distribution and hypothesis-test worksheet functions (Phase 4B-3)."""

import math

from ..temporal import Temporal, to_serial
from .arrays import ArrayValue
from .coercion import iter_numbers, to_bool, to_int_trunc, to_number
from .errors import FormulaError
from .evaluator import FORMULA_CELL_LIMIT, RangeValue
from .refs import ReferenceValue
from .registry import register_function
from .special import (
    binom_cdf,
    binom_inv,
    binom_pmf,
    chisq_cdf,
    chisq_inv,
    chisq_inv_rt,
    chisq_pdf,
    chisq_sf,
    expon_cdf,
    expon_pdf,
    f_cdf,
    f_inv,
    f_inv_rt,
    f_pdf,
    f_sf,
    gamma as sp_gamma,
    hypergeom_cdf,
    hypergeom_pmf,
    lgamma as sp_lgamma,
    lognorm_cdf,
    lognorm_inv,
    lognorm_pdf,
    negbinom_cdf,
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
    t_pdf,
    weibull_cdf,
    weibull_pdf,
)
from .stats_helpers import chisq_test_pvalue, ftest_pvalue, ttest_pvalue, ztest_pvalue

_CATEGORY = "Statistical"
_SQRT_2 = math.sqrt(2.0)
_MAX_DF = 10_000_000_000
_EXP_UNDERFLOW = -745.1332191019412
_EXP_OVERFLOW = 709.782712893384

_SCALAR_COERCION = (
    "Scalar arguments coerce blank to 0, Boolean to 0/1, Temporal to serial, "
    "and finite numeric Text; non-numeric Text and ranges return #VALUE!. Errors propagate."
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return 0.0 if value == 0.0 else float(value)


def _exp_finite(log_val: float, name: str) -> float:
    if log_val < _EXP_UNDERFLOW:
        return 0.0
    if log_val > _EXP_OVERFLOW:
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return _finite(math.exp(log_val), name)


def _arg_number(calc, node, sheet, *, default=None) -> float:
    if node[0] == "missing":
        return 0.0 if default is None else float(default)
    return to_number(calc.scalar_value(node, sheet), allow_text=True)


def _arg_bool(calc, node, sheet, *, default=False) -> bool:
    if node[0] == "missing":
        return default
    return to_bool(calc.scalar_value(node, sheet), allow_text=True)


def _arg_int_trunc(calc, node, sheet, *, default=None, minimum=None, maximum=None) -> int:
    if node[0] == "missing":
        val = 0 if default is None else int(default)
        if minimum is not None and val < minimum:
            raise FormulaError("#NUM!", f"Value {val} is below minimum {minimum}")
        if maximum is not None and val > maximum:
            raise FormulaError("#NUM!", f"Value {val} exceeds maximum {maximum}")
        return val
    return to_int_trunc(calc.scalar_value(node, sheet), minimum=minimum, maximum=maximum, allow_text=True)


def _call_special(name: str, fn, *args, **kwargs):
    try:
        result = fn(*args, **kwargs)
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", f"{name}: {error}") from error
    if type(result) is int:
        return result
    return _finite(result, name)


def _pair_number(val) -> float | None:
    if isinstance(val, FormulaError):
        raise val
    if isinstance(val, Temporal):
        try:
            num = float(to_serial(val))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        return 0.0 if num == 0.0 else num
    if type(val) in (int, float):
        if not math.isfinite(val):
            raise FormulaError("#NUM!", "Non-finite numeric input")
        return 0.0 if val == 0.0 else float(val)
    return None


def _resolve_scope_or_scalar(calc, node, sheet):
    """Return ``('scope', scope_tuple)``, ``('array', ArrayValue)``, or ``('scalar', value)``."""
    kind = node[0]
    if kind == "error":
        raise FormulaError(node[1])
    if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and node[1] == "#"):
        areas = calc.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area or 3D ranges are not supported here")
        return "scope", areas[0]
    value = calc.evaluate(node, sheet)
    if isinstance(value, ArrayValue):
        return "array", value
    if isinstance(value, RangeValue):
        return "scope", value.scope
    if isinstance(value, ReferenceValue):
        if len(value.areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area or 3D ranges are not supported here")
        return "scope", value.areas[0]
    return "scalar", value


# ---------------------------------------------------------------------------
# Normal Distribution, PHI, GAUSS & Confidence Intervals (8 functions)
# ---------------------------------------------------------------------------

@register_function(
    "NORM.DIST",
    min_args=4,
    max_args=4,
    signature="NORM.DIST(x, mean, standard_dev, cumulative)",
    summary="Return the normal distribution CDF or PDF for a given mean and standard deviation.",
    rules=_SCALAR_COERCION + " standard_dev must be > 0 (else #NUM!). cumulative=TRUE returns CDF; FALSE returns PDF.",
    category=_CATEGORY,
    example=("=NORM.DIST(0,0,1,TRUE)", 0.5),
    xlfn="_xlfn.",
)
def fn_norm_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if sd <= 0.0:
        raise FormulaError("#NUM!", "NORM.DIST requires standard_dev > 0")
    diff = x - mean
    z = diff / sd
    if math.isnan(z):
        raise FormulaError("#NUM!", "NORM.DIST encountered non-finite standardized value")
    if math.isinf(z):
        if cumulative:
            return 1.0 if z > 0.0 else 0.0
        return 0.0
    if cumulative:
        return _call_special("NORM.DIST", norm_cdf, z)
    pdf = _call_special("NORM.DIST", norm_pdf, z)
    return _finite(pdf / sd, "NORM.DIST")


@register_function(
    "NORM.INV",
    min_args=3,
    max_args=3,
    signature="NORM.INV(probability, mean, standard_dev)",
    summary="Return the inverse of the normal cumulative distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability < 1 and standard_dev > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=NORM.INV(0.5,10,2)", 10.0),
    xlfn="_xlfn.",
)
def fn_norm_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    if sd <= 0.0 or p <= 0.0 or p >= 1.0:
        raise FormulaError("#NUM!", "NORM.INV requires 0 < probability < 1 and standard_dev > 0")
    z = _call_special("NORM.INV", norm_inv, p)
    return _finite(mean + sd * z, "NORM.INV")


@register_function(
    "NORM.S.DIST",
    min_args=2,
    max_args=2,
    signature="NORM.S.DIST(z, cumulative)",
    summary="Return the standard normal cumulative distribution function or probability density.",
    rules=_SCALAR_COERCION + " cumulative=TRUE returns CDF Phi(z); FALSE returns PDF phi(z).",
    category=_CATEGORY,
    example=("=NORM.S.DIST(0,TRUE)", 0.5),
    xlfn="_xlfn.",
)
def fn_norm_s_dist(calc, args, sheet):
    z = _arg_number(calc, args[0], sheet)
    cumulative = _arg_bool(calc, args[1], sheet)
    return _call_special("NORM.S.DIST", norm_cdf if cumulative else norm_pdf, z)


@register_function(
    "NORM.S.INV",
    min_args=1,
    max_args=1,
    signature="NORM.S.INV(probability)",
    summary="Return the inverse of the standard normal cumulative distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability < 1 (else #NUM!).",
    category=_CATEGORY,
    example=("=NORM.S.INV(0.5)", 0.0),
    xlfn="_xlfn.",
)
def fn_norm_s_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    if p <= 0.0 or p >= 1.0:
        raise FormulaError("#NUM!", "NORM.S.INV requires 0 < probability < 1")
    return _call_special("NORM.S.INV", norm_inv, p)


@register_function(
    "GAUSS",
    min_args=1,
    max_args=1,
    signature="GAUSS(z)",
    summary="Return 0.5 less than the standard normal cumulative distribution, Phi(z) - 0.5.",
    rules=_SCALAR_COERCION,
    category=_CATEGORY,
    example=("=GAUSS(0)", 0.0),
    xlfn="_xlfn.",
)
def fn_gauss(calc, args, sheet):
    z = _arg_number(calc, args[0], sheet)
    if abs(z) < 0.5:
        # Avoid cancellation in Phi(z) - 0.5 near z = 0.
        return _finite(0.5 * math.erf(z / _SQRT_2), "GAUSS")
    return _finite(_call_special("GAUSS", norm_cdf, z) - 0.5, "GAUSS")


@register_function(
    "PHI",
    min_args=1,
    max_args=1,
    signature="PHI(x)",
    summary="Return the value of the standard normal probability density function.",
    rules=_SCALAR_COERCION,
    category=_CATEGORY,
    example=("=ROUND(PHI(0),4)", 0.3989),
    xlfn="_xlfn.",
)
def fn_phi(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _call_special("PHI", norm_pdf, x)


@register_function(
    "CONFIDENCE.NORM",
    min_args=3,
    max_args=3,
    signature="CONFIDENCE.NORM(alpha, standard_dev, size)",
    summary="Return the confidence interval half-width for a population mean using a normal distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < alpha < 1, standard_dev > 0, and truncated size >= 1 (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(CONFIDENCE.NORM(0.05,2.5,50),4)", 0.693),
    xlfn="_xlfn.",
)
def fn_confidence_norm(calc, args, sheet):
    alpha = _arg_number(calc, args[0], sheet)
    sd = _arg_number(calc, args[1], sheet)
    size = _arg_int_trunc(calc, args[2], sheet, minimum=1)
    if alpha <= 0.0 or alpha >= 1.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "CONFIDENCE.NORM requires 0 < alpha < 1 and standard_dev > 0")
    z = -_call_special("CONFIDENCE.NORM", norm_inv, 0.5 * alpha)
    return _finite(z * sd / math.sqrt(size), "CONFIDENCE.NORM")


@register_function(
    "CONFIDENCE.T",
    min_args=3,
    max_args=3,
    signature="CONFIDENCE.T(alpha, standard_dev, size)",
    summary="Return the confidence interval half-width for a population mean using Student's t distribution.",
    rules=(
        _SCALAR_COERCION
        + " Requires 0 < alpha < 1, standard_dev > 0, and truncated size >= 1 (#NUM! if < 1; #DIV/0! if size = 1)."
    ),
    category=_CATEGORY,
    example=("=ROUND(CONFIDENCE.T(0.05,1,50),4)", 0.2842),
    xlfn="_xlfn.",
)
def fn_confidence_t(calc, args, sheet):
    alpha = _arg_number(calc, args[0], sheet)
    sd = _arg_number(calc, args[1], sheet)
    size = _arg_int_trunc(calc, args[2], sheet, minimum=1)
    if alpha <= 0.0 or alpha >= 1.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "CONFIDENCE.T requires 0 < alpha < 1 and standard_dev > 0")
    if size == 1:
        raise FormulaError("#DIV/0!", "CONFIDENCE.T requires size >= 2")
    t_crit = -_call_special("CONFIDENCE.T", t_inv, 0.5 * alpha, float(size - 1), check=calc.check)
    return _finite(t_crit * sd / math.sqrt(size), "CONFIDENCE.T")


# ---------------------------------------------------------------------------
# Gamma & Log-Gamma Family (5 functions)
# ---------------------------------------------------------------------------

@register_function(
    "GAMMA",
    min_args=1,
    max_args=1,
    signature="GAMMA(number)",
    summary="Return the Gamma function value Gamma(number).",
    rules=_SCALAR_COERCION + " Non-positive integers (0, -1, -2, ...) and overflow return #NUM!.",
    category=_CATEGORY,
    example=("=GAMMA(5)", 24.0),
    xlfn="_xlfn.",
)
def fn_gamma(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _call_special("GAMMA", sp_gamma, x)


@register_function(
    "GAMMALN",
    min_args=1,
    max_args=1,
    signature="GAMMALN(x)",
    summary="Return the natural logarithm of the Gamma function, ln(Gamma(x)).",
    rules=_SCALAR_COERCION + " Requires x > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=GAMMALN(1)", 0.0),
)
def fn_gammaln(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x <= 0.0:
        raise FormulaError("#NUM!", "GAMMALN requires x > 0")
    return _call_special("GAMMALN", sp_lgamma, x)


@register_function(
    "GAMMALN.PRECISE",
    min_args=1,
    max_args=1,
    signature="GAMMALN.PRECISE(x)",
    summary="Return the natural logarithm of the Gamma function, ln(Gamma(x)).",
    rules=_SCALAR_COERCION + " Requires x > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=GAMMALN.PRECISE(2)", 0.0),
    xlfn="_xlfn.",
)
def fn_gammaln_precise(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x <= 0.0:
        raise FormulaError("#NUM!", "GAMMALN.PRECISE requires x > 0")
    return _call_special("GAMMALN.PRECISE", sp_lgamma, x)


@register_function(
    "GAMMA.DIST",
    min_args=4,
    max_args=4,
    signature="GAMMA.DIST(x, alpha, beta, cumulative)",
    summary="Return the gamma distribution CDF or PDF with shape alpha and scale beta.",
    rules=(
        _SCALAR_COERCION
        + " Requires x >= 0, alpha > 0, and scale beta > 0 (else #NUM!). "
        "Density at x = 0 returns #NUM! when alpha < 1, 1/beta when alpha = 1, and 0 when alpha > 1."
    ),
    category=_CATEGORY,
    example=("=ROUND(GAMMA.DIST(2,2,1,TRUE),4)", 0.594),
    xlfn="_xlfn.",
)
def fn_gamma_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if x < 0.0 or alpha <= 0.0 or beta <= 0.0:
        raise FormulaError("#NUM!", "GAMMA.DIST requires x >= 0, alpha > 0, and beta > 0")
    z = x / beta
    if cumulative:
        if math.isinf(z):
            return 1.0
        return _call_special("GAMMA.DIST", reg_gamma_p, alpha, z, check=calc.check)
    if x == 0.0:
        if alpha < 1.0:
            raise FormulaError("#NUM!", "GAMMA.DIST density is undefined at x = 0 for alpha < 1")
        if alpha == 1.0:
            return _finite(1.0 / beta, "GAMMA.DIST")
        return 0.0
    if math.isinf(z):
        return 0.0
    if z > 0.0 and math.isfinite(2.0 * z) and math.isfinite(2.0 * alpha):
        std_pdf = 2.0 * _call_special("GAMMA.DIST", chisq_pdf, 2.0 * z, 2.0 * alpha)
        if std_pdf > 0.0:
            return _finite(std_pdf / beta, "GAMMA.DIST")
    log_val = (alpha - 1.0) * math.log(x) - alpha * math.log(beta) - z - _call_special("GAMMA.DIST", sp_lgamma, alpha)
    return _exp_finite(log_val, "GAMMA.DIST")


@register_function(
    "GAMMA.INV",
    min_args=3,
    max_args=3,
    signature="GAMMA.INV(probability, alpha, beta)",
    summary="Return the inverse of the gamma cumulative distribution.",
    rules=_SCALAR_COERCION + " Requires 0 <= probability < 1, alpha > 0, and scale beta > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(GAMMA.INV(0.5,1,2),4)", 1.3863),
    xlfn="_xlfn.",
)
def fn_gamma_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    if p < 0.0 or p >= 1.0 or alpha <= 0.0 or beta <= 0.0:
        raise FormulaError("#NUM!", "GAMMA.INV requires 0 <= probability < 1, alpha > 0, and beta > 0")
    std_x = _call_special("GAMMA.INV", reg_gamma_p_inv, alpha, p, check=calc.check)
    return _finite(beta * std_x, "GAMMA.INV")


# ---------------------------------------------------------------------------
# Beta Distribution (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "BETA.DIST",
    min_args=4,
    max_args=6,
    signature="BETA.DIST(x, alpha, beta, cumulative[, A[, B]])",
    summary="Return the beta distribution CDF or PDF on [A, B] (default [0, 1]).",
    rules=(
        _SCALAR_COERCION
        + " Requires alpha > 0, beta > 0, A < B, and A <= x <= B (else #NUM!). "
        "A defaults to 0 and B defaults to 1."
    ),
    category=_CATEGORY,
    example=("=BETA.DIST(0.5,1,1,TRUE)", 0.5),
    xlfn="_xlfn.",
)
def fn_beta_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    a = _arg_number(calc, args[4], sheet, default=0.0) if len(args) >= 5 else 0.0
    b = _arg_number(calc, args[5], sheet, default=1.0) if len(args) >= 6 else 1.0
    if alpha <= 0.0 or beta <= 0.0 or a >= b or x < a or x > b:
        raise FormulaError("#NUM!", "BETA.DIST requires alpha > 0, beta > 0, A < B, and A <= x <= B")
    span = b - a
    if not math.isfinite(span) or span <= 0.0:
        raise FormulaError("#NUM!", "BETA.DIST requires finite A < B")
    u = min(1.0, max(0.0, (x - a) / span))
    v = min(1.0, max(0.0, (b - x) / span))
    if cumulative:
        if x == a:
            return 0.0
        if x == b:
            return 1.0
        return _call_special("BETA.DIST", reg_beta_i, u, alpha, beta, check=calc.check)
    if x == a or u == 0.0:
        if alpha < 1.0:
            raise FormulaError("#NUM!", "BETA.DIST density is undefined at x = A for alpha < 1")
        if alpha == 1.0:
            return _finite(beta / span, "BETA.DIST")
        return 0.0
    if x == b or v == 0.0:
        if beta < 1.0:
            raise FormulaError("#NUM!", "BETA.DIST density is undefined at x = B for beta < 1")
        if beta == 1.0:
            return _finite(alpha / span, "BETA.DIST")
        return 0.0
    if 1e-100 <= u <= 1.0 - 1e-100 and alpha < 1e150 and beta < 1e150:
        xf = (beta / alpha) * (u / v)
        if math.isfinite(xf) and xf > 0.0:
            raw = _call_special("BETA.DIST", f_pdf, xf, 2.0 * alpha, 2.0 * beta)
            if raw > 0.0:
                pdf = (raw * (beta / alpha)) / (v * v) / span
                if math.isfinite(pdf):
                    return _finite(pdf, "BETA.DIST")
    log_val = (
        (alpha - 1.0) * math.log(u)
        + (beta - 1.0) * math.log(v)
        + _call_special("BETA.DIST", sp_lgamma, alpha + beta)
        - _call_special("BETA.DIST", sp_lgamma, alpha)
        - _call_special("BETA.DIST", sp_lgamma, beta)
        - math.log(span)
    )
    return _exp_finite(log_val, "BETA.DIST")


@register_function(
    "BETA.INV",
    min_args=3,
    max_args=5,
    signature="BETA.INV(probability, alpha, beta[, A[, B]])",
    summary="Return the inverse of the beta cumulative distribution on [A, B] (default [0, 1]).",
    rules=(
        _SCALAR_COERCION
        + " Requires 0 < probability < 1, alpha > 0, beta > 0, and A < B (else #NUM!). "
        "A defaults to 0 and B defaults to 1."
    ),
    category=_CATEGORY,
    example=("=BETA.INV(0.5,1,1)", 0.5),
    xlfn="_xlfn.",
)
def fn_beta_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    a = _arg_number(calc, args[3], sheet, default=0.0) if len(args) >= 4 else 0.0
    b = _arg_number(calc, args[4], sheet, default=1.0) if len(args) >= 5 else 1.0
    if p <= 0.0 or p >= 1.0 or alpha <= 0.0 or beta <= 0.0 or a >= b:
        raise FormulaError("#NUM!", "BETA.INV requires 0 < probability < 1, alpha > 0, beta > 0, and A < B")
    span = b - a
    if not math.isfinite(span) or span <= 0.0:
        raise FormulaError("#NUM!", "BETA.INV requires finite A < B")
    u = _call_special("BETA.INV", reg_beta_i_inv, p, alpha, beta, check=calc.check)
    return _finite(a + u * span, "BETA.INV")


# ---------------------------------------------------------------------------
# Chi-Square Distribution (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "CHISQ.DIST",
    min_args=3,
    max_args=3,
    signature="CHISQ.DIST(x, deg_freedom, cumulative)",
    summary="Return the left-tailed chi-squared distribution CDF or PDF.",
    rules=(
        _SCALAR_COERCION
        + " Requires x >= 0 and truncated integer deg_freedom in [1, 10^10] (else #NUM!). "
        "Density at x = 0 with deg_freedom = 1 returns #NUM!."
    ),
    category=_CATEGORY,
    example=("=CHISQ.DIST(0,2,FALSE)", 0.5),
    xlfn="_xlfn.",
)
def fn_chisq_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    cumulative = _arg_bool(calc, args[2], sheet)
    if x < 0.0:
        raise FormulaError("#NUM!", "CHISQ.DIST requires x >= 0")
    if cumulative:
        return _call_special("CHISQ.DIST", chisq_cdf, x, float(df), check=calc.check)
    return _call_special("CHISQ.DIST", chisq_pdf, x, float(df))


@register_function(
    "CHISQ.DIST.RT",
    min_args=2,
    max_args=2,
    signature="CHISQ.DIST.RT(x, deg_freedom)",
    summary="Return the right-tailed probability of the chi-squared distribution.",
    rules=_SCALAR_COERCION + " Requires x >= 0 and truncated integer deg_freedom in [1, 10^10] (else #NUM!).",
    category=_CATEGORY,
    example=("=CHISQ.DIST.RT(0,2)", 1.0),
    xlfn="_xlfn.",
)
def fn_chisq_dist_rt(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    if x < 0.0:
        raise FormulaError("#NUM!", "CHISQ.DIST.RT requires x >= 0")
    return _call_special("CHISQ.DIST.RT", chisq_sf, x, float(df), check=calc.check)


@register_function(
    "CHISQ.INV",
    min_args=2,
    max_args=2,
    signature="CHISQ.INV(probability, deg_freedom)",
    summary="Return the inverse of the left-tailed probability of the chi-squared distribution.",
    rules=_SCALAR_COERCION + " Requires 0 <= probability < 1 and truncated integer deg_freedom in [1, 10^10] (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(CHISQ.INV(0.5,2),4)", 1.3863),
    xlfn="_xlfn.",
)
def fn_chisq_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    if p < 0.0 or p >= 1.0:
        raise FormulaError("#NUM!", "CHISQ.INV requires 0 <= probability < 1")
    return _call_special("CHISQ.INV", chisq_inv, p, float(df), check=calc.check)


@register_function(
    "CHISQ.INV.RT",
    min_args=2,
    max_args=2,
    signature="CHISQ.INV.RT(probability, deg_freedom)",
    summary="Return the inverse of the right-tailed probability of the chi-squared distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability <= 1 and truncated integer deg_freedom in [1, 10^10] (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(CHISQ.INV.RT(0.5,2),4)", 1.3863),
    xlfn="_xlfn.",
)
def fn_chisq_inv_rt(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    if p <= 0.0 or p > 1.0:
        raise FormulaError("#NUM!", "CHISQ.INV.RT requires 0 < probability <= 1")
    return _call_special("CHISQ.INV.RT", chisq_inv_rt, p, float(df), check=calc.check)


# ---------------------------------------------------------------------------
# F Distribution (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "F.DIST",
    min_args=4,
    max_args=4,
    signature="F.DIST(x, deg_freedom1, deg_freedom2, cumulative)",
    summary="Return the left-tailed F probability distribution CDF or PDF.",
    rules=(
        _SCALAR_COERCION
        + " Requires x >= 0 and truncated integer degrees of freedom in [1, 10^10] (else #NUM!). "
        "Density at x = 0 with deg_freedom1 = 1 returns #NUM!."
    ),
    category=_CATEGORY,
    example=("=F.DIST(0,2,5,FALSE)", 1.0),
    xlfn="_xlfn.",
)
def fn_f_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    d1 = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    d2 = _arg_int_trunc(calc, args[2], sheet, minimum=1, maximum=_MAX_DF)
    cumulative = _arg_bool(calc, args[3], sheet)
    if x < 0.0:
        raise FormulaError("#NUM!", "F.DIST requires x >= 0")
    if cumulative:
        return _call_special("F.DIST", f_cdf, x, float(d1), float(d2), check=calc.check)
    return _call_special("F.DIST", f_pdf, x, float(d1), float(d2))


@register_function(
    "F.DIST.RT",
    min_args=3,
    max_args=3,
    signature="F.DIST.RT(x, deg_freedom1, deg_freedom2)",
    summary="Return the right-tailed F probability distribution.",
    rules=_SCALAR_COERCION + " Requires x >= 0 and truncated integer degrees of freedom in [1, 10^10] (else #NUM!).",
    category=_CATEGORY,
    example=("=F.DIST.RT(0,2,5)", 1.0),
    xlfn="_xlfn.",
)
def fn_f_dist_rt(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    d1 = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    d2 = _arg_int_trunc(calc, args[2], sheet, minimum=1, maximum=_MAX_DF)
    if x < 0.0:
        raise FormulaError("#NUM!", "F.DIST.RT requires x >= 0")
    return _call_special("F.DIST.RT", f_sf, x, float(d1), float(d2), check=calc.check)


@register_function(
    "F.INV",
    min_args=3,
    max_args=3,
    signature="F.INV(probability, deg_freedom1, deg_freedom2)",
    summary="Return the inverse of the left-tailed F probability distribution.",
    rules=_SCALAR_COERCION + " Requires 0 <= probability < 1 and truncated integer degrees of freedom in [1, 10^10] (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(F.INV(0.5,2,2),4)", 1.0),
    xlfn="_xlfn.",
)
def fn_f_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    d1 = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    d2 = _arg_int_trunc(calc, args[2], sheet, minimum=1, maximum=_MAX_DF)
    if p < 0.0 or p >= 1.0:
        raise FormulaError("#NUM!", "F.INV requires 0 <= probability < 1")
    return _call_special("F.INV", f_inv, p, float(d1), float(d2), check=calc.check)


@register_function(
    "F.INV.RT",
    min_args=3,
    max_args=3,
    signature="F.INV.RT(probability, deg_freedom1, deg_freedom2)",
    summary="Return the inverse of the right-tailed F probability distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability <= 1 and truncated integer degrees of freedom in [1, 10^10] (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(F.INV.RT(0.5,2,2),4)", 1.0),
    xlfn="_xlfn.",
)
def fn_f_inv_rt(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    d1 = _arg_int_trunc(calc, args[1], sheet, minimum=1, maximum=_MAX_DF)
    d2 = _arg_int_trunc(calc, args[2], sheet, minimum=1, maximum=_MAX_DF)
    if p <= 0.0 or p > 1.0:
        raise FormulaError("#NUM!", "F.INV.RT requires 0 < probability <= 1")
    return _call_special("F.INV.RT", f_inv_rt, p, float(d1), float(d2), check=calc.check)


# ---------------------------------------------------------------------------
# Student's t Distribution (5 functions)
# ---------------------------------------------------------------------------

@register_function(
    "T.DIST",
    min_args=3,
    max_args=3,
    signature="T.DIST(x, deg_freedom, cumulative)",
    summary="Return the left-tailed Student's t distribution CDF or PDF.",
    rules=_SCALAR_COERCION + " Requires truncated integer deg_freedom >= 1 (else #NUM!). Accepts any finite x.",
    category=_CATEGORY,
    example=("=T.DIST(0,10,TRUE)", 0.5),
    xlfn="_xlfn.",
)
def fn_t_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1)
    cumulative = _arg_bool(calc, args[2], sheet)
    if cumulative:
        return _call_special("T.DIST", t_cdf, x, float(df), check=calc.check)
    return _call_special("T.DIST", t_pdf, x, float(df))


@register_function(
    "T.DIST.2T",
    min_args=2,
    max_args=2,
    signature="T.DIST.2T(x, deg_freedom)",
    summary="Return the two-tailed Student's t distribution probability P(|T| >= x).",
    rules=_SCALAR_COERCION + " Requires x >= 0 and truncated integer deg_freedom >= 1 (else #NUM!).",
    category=_CATEGORY,
    example=("=T.DIST.2T(0,10)", 1.0),
    xlfn="_xlfn.",
)
def fn_t_dist_2t(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1)
    if x < 0.0:
        raise FormulaError("#NUM!", "T.DIST.2T requires x >= 0")
    p_tail = _call_special("T.DIST.2T", t_cdf, -x, float(df), check=calc.check)
    return _finite(min(1.0, 2.0 * p_tail), "T.DIST.2T")


@register_function(
    "T.DIST.RT",
    min_args=2,
    max_args=2,
    signature="T.DIST.RT(x, deg_freedom)",
    summary="Return the right-tailed Student's t distribution probability P(T >= x).",
    rules=_SCALAR_COERCION + " Requires truncated integer deg_freedom >= 1 (else #NUM!). Accepts any finite x.",
    category=_CATEGORY,
    example=("=T.DIST.RT(0,10)", 0.5),
    xlfn="_xlfn.",
)
def fn_t_dist_rt(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1)
    return _call_special("T.DIST.RT", t_cdf, -x, float(df), check=calc.check)


@register_function(
    "T.INV",
    min_args=2,
    max_args=2,
    signature="T.INV(probability, deg_freedom)",
    summary="Return the left-tailed inverse of Student's t distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability < 1 and truncated integer deg_freedom >= 1 (else #NUM!).",
    category=_CATEGORY,
    example=("=T.INV(0.5,10)", 0.0),
    xlfn="_xlfn.",
)
def fn_t_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1)
    if p <= 0.0 or p >= 1.0:
        raise FormulaError("#NUM!", "T.INV requires 0 < probability < 1")
    return _call_special("T.INV", t_inv, p, float(df), check=calc.check)


@register_function(
    "T.INV.2T",
    min_args=2,
    max_args=2,
    signature="T.INV.2T(probability, deg_freedom)",
    summary="Return the two-tailed inverse of Student's t distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability <= 1 and truncated integer deg_freedom >= 1 (else #NUM!).",
    category=_CATEGORY,
    example=("=T.INV.2T(1,10)", 0.0),
    xlfn="_xlfn.",
)
def fn_t_inv_2t(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    df = _arg_int_trunc(calc, args[1], sheet, minimum=1)
    if p <= 0.0 or p > 1.0:
        raise FormulaError("#NUM!", "T.INV.2T requires 0 < probability <= 1")
    if p == 1.0:
        return 0.0
    return _finite(-_call_special("T.INV.2T", t_inv, 0.5 * p, float(df), check=calc.check), "T.INV.2T")


# ---------------------------------------------------------------------------
# Discrete Distributions (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "BINOM.DIST",
    min_args=4,
    max_args=4,
    signature="BINOM.DIST(number_s, trials, probability_s, cumulative)",
    summary="Return the individual term or cumulative binomial distribution probability.",
    rules=(
        _SCALAR_COERCION
        + " Truncates number_s and trials to integers; requires 0 <= number_s <= trials and 0 <= probability_s <= 1 (else #NUM!)."
    ),
    category=_CATEGORY,
    example=("=ROUND(BINOM.DIST(2,4,0.5,FALSE),4)", 0.375),
    xlfn="_xlfn.",
)
def fn_binom_dist(calc, args, sheet):
    k = _arg_int_trunc(calc, args[0], sheet, minimum=0)
    n = _arg_int_trunc(calc, args[1], sheet, minimum=0)
    p = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if k > n or p < 0.0 or p > 1.0:
        raise FormulaError("#NUM!", "BINOM.DIST requires 0 <= number_s <= trials and 0 <= probability_s <= 1")
    if cumulative:
        return _call_special("BINOM.DIST", binom_cdf, k, n, p, check=calc.check)
    return _call_special("BINOM.DIST", binom_pmf, k, n, p)


@register_function(
    "BINOM.DIST.RANGE",
    min_args=3,
    max_args=4,
    signature="BINOM.DIST.RANGE(trials, probability_s, number_s[, number_s2])",
    summary="Return the probability of a binomial outcome falling between number_s and number_s2 inclusive.",
    rules=(
        _SCALAR_COERCION
        + " Truncates counts to integers; requires trials >= 0, 0 <= probability_s <= 1, "
        "0 <= number_s <= number_s2 <= trials (else #NUM!). number_s2 defaults to number_s."
    ),
    category=_CATEGORY,
    example=("=ROUND(BINOM.DIST.RANGE(4,0.5,1,3),4)", 0.875),
    xlfn="_xlfn.",
)
def fn_binom_dist_range(calc, args, sheet):
    n = _arg_int_trunc(calc, args[0], sheet, minimum=0)
    p = _arg_number(calc, args[1], sheet)
    k1 = _arg_int_trunc(calc, args[2], sheet, minimum=0)
    if len(args) >= 4 and args[3][0] != "missing":
        k2 = _arg_int_trunc(calc, args[3], sheet, minimum=0)
    else:
        k2 = k1
    if p < 0.0 or p > 1.0 or k1 > n or k2 > n or k2 < k1:
        raise FormulaError(
            "#NUM!",
            "BINOM.DIST.RANGE requires 0 <= probability_s <= 1 and 0 <= number_s <= number_s2 <= trials",
        )
    if k1 == k2:
        return _call_special("BINOM.DIST.RANGE", binom_pmf, k1, n, p)
    if k1 == 0:
        return _call_special("BINOM.DIST.RANGE", binom_cdf, k2, n, p, check=calc.check)
    if k2 == n:
        # P(X >= k1) = P(n - X <= n - k1) avoids 1 - cdf cancellation in the upper tail.
        return _call_special("BINOM.DIST.RANGE", binom_cdf, n - k1, n, 1.0 - p, check=calc.check)
    if k2 - k1 <= 64:
        terms = []
        for j in range(k1, k2 + 1):
            calc.check()
            terms.append(_call_special("BINOM.DIST.RANGE", binom_pmf, j, n, p))
        return _finite(min(1.0, max(0.0, math.fsum(terms))), "BINOM.DIST.RANGE")
    if k1 > n * p:
        hi = _call_special("BINOM.DIST.RANGE", binom_cdf, n - k1, n, 1.0 - p, check=calc.check)
        lo = _call_special("BINOM.DIST.RANGE", binom_cdf, n - k2 - 1, n, 1.0 - p, check=calc.check)
        return _finite(min(1.0, max(0.0, hi - lo)), "BINOM.DIST.RANGE")
    hi = _call_special("BINOM.DIST.RANGE", binom_cdf, k2, n, p, check=calc.check)
    lo = _call_special("BINOM.DIST.RANGE", binom_cdf, k1 - 1, n, p, check=calc.check)
    return _finite(min(1.0, max(0.0, hi - lo)), "BINOM.DIST.RANGE")


@register_function(
    "BINOM.INV",
    min_args=3,
    max_args=3,
    signature="BINOM.INV(trials, probability_s, alpha)",
    summary="Return the smallest value for which the cumulative binomial distribution is >= alpha.",
    rules=(
        _SCALAR_COERCION
        + " Truncates trials to an integer >= 0; requires 0 <= probability_s <= 1 and 0 < alpha < 1 (else #NUM!)."
    ),
    category=_CATEGORY,
    example=("=BINOM.INV(6,0.5,0.75)", 4),
    xlfn="_xlfn.",
)
def fn_binom_inv(calc, args, sheet):
    n = _arg_int_trunc(calc, args[0], sheet, minimum=0)
    p = _arg_number(calc, args[1], sheet)
    alpha = _arg_number(calc, args[2], sheet)
    if p < 0.0 or p > 1.0 or alpha <= 0.0 or alpha >= 1.0:
        raise FormulaError("#NUM!", "BINOM.INV requires trials >= 0, 0 <= probability_s <= 1, and 0 < alpha < 1")
    return _call_special("BINOM.INV", binom_inv, n, p, alpha, check=calc.check)


@register_function(
    "POISSON.DIST",
    min_args=3,
    max_args=3,
    signature="POISSON.DIST(x, mean, cumulative)",
    summary="Return the Poisson distribution PMF or CDF.",
    rules=_SCALAR_COERCION + " Truncates x to an integer >= 0; requires mean >= 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=ROUND(POISSON.DIST(2,5,FALSE),4)", 0.0842),
    xlfn="_xlfn.",
)
def fn_poisson_dist(calc, args, sheet):
    k = _arg_int_trunc(calc, args[0], sheet, minimum=0)
    lam = _arg_number(calc, args[1], sheet)
    cumulative = _arg_bool(calc, args[2], sheet)
    if lam < 0.0:
        raise FormulaError("#NUM!", "POISSON.DIST requires x >= 0 and mean >= 0")
    if cumulative:
        return _call_special("POISSON.DIST", poisson_cdf, k, lam, check=calc.check)
    return _call_special("POISSON.DIST", poisson_pmf, k, lam)


@register_function(
    "HYPGEOM.DIST",
    min_args=5,
    max_args=5,
    signature="HYPGEOM.DIST(sample_s, number_sample, population_s, number_pop, cumulative)",
    summary="Return the hypergeometric distribution PMF or CDF.",
    rules=(
        _SCALAR_COERCION
        + " Truncates the first four arguments to integers; requires number_pop > 0, "
        "0 < number_sample <= number_pop, 0 < population_s <= number_pop, and "
        "max(0, number_sample - number_pop + population_s) <= sample_s <= min(number_sample, population_s) (else #NUM!)."
    ),
    category=_CATEGORY,
    example=("=ROUND(HYPGEOM.DIST(1,4,8,20,FALSE),4)", 0.3633),
    xlfn="_xlfn.",
)
def fn_hypgeom_dist(calc, args, sheet):
    k = _arg_int_trunc(calc, args[0], sheet)
    n = _arg_int_trunc(calc, args[1], sheet)
    pop_s = _arg_int_trunc(calc, args[2], sheet)
    pop_n = _arg_int_trunc(calc, args[3], sheet)
    cumulative = _arg_bool(calc, args[4], sheet)
    if pop_n <= 0 or n <= 0 or n > pop_n or pop_s <= 0 or pop_s > pop_n:
        raise FormulaError("#NUM!", "HYPGEOM.DIST parameters are out of range")
    lo = max(0, n - pop_n + pop_s)
    hi = min(n, pop_s)
    if k < lo or k > hi:
        raise FormulaError("#NUM!", "HYPGEOM.DIST sample_s is outside the feasible support")
    if cumulative:
        return _call_special("HYPGEOM.DIST", hypergeom_cdf, k, n, pop_s, pop_n, check=calc.check)
    return _call_special("HYPGEOM.DIST", hypergeom_pmf, k, n, pop_s, pop_n)


@register_function(
    "NEGBINOM.DIST",
    min_args=4,
    max_args=4,
    signature="NEGBINOM.DIST(number_f, number_s, probability_s, cumulative)",
    summary="Return the negative binomial distribution PMF or CDF.",
    rules=(
        _SCALAR_COERCION
        + " Truncates number_f (>= 0) and number_s (>= 1) to integers; requires 0 <= probability_s <= 1 (else #NUM!)."
    ),
    category=_CATEGORY,
    example=("=ROUND(NEGBINOM.DIST(10,5,0.25,FALSE),4)", 0.055),
    xlfn="_xlfn.",
)
def fn_negbinom_dist(calc, args, sheet):
    k = _arg_int_trunc(calc, args[0], sheet, minimum=0)
    r = _arg_int_trunc(calc, args[1], sheet, minimum=1)
    p = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if p < 0.0 or p > 1.0:
        raise FormulaError("#NUM!", "NEGBINOM.DIST requires 0 <= probability_s <= 1")
    if p == 0.0:
        return 0.0
    if cumulative:
        return _call_special("NEGBINOM.DIST", negbinom_cdf, k, r, p, check=calc.check)
    return _call_special("NEGBINOM.DIST", negbinom_pmf, k, r, p)


# ---------------------------------------------------------------------------
# Continuous Elementary Distributions (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "EXPON.DIST",
    min_args=3,
    max_args=3,
    signature="EXPON.DIST(x, lambda, cumulative)",
    summary="Return the exponential distribution CDF or PDF.",
    rules=_SCALAR_COERCION + " Requires x >= 0 and lambda > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=EXPON.DIST(0,2,FALSE)", 2.0),
    xlfn="_xlfn.",
)
def fn_expon_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    lam = _arg_number(calc, args[1], sheet)
    cumulative = _arg_bool(calc, args[2], sheet)
    if x < 0.0 or lam <= 0.0:
        raise FormulaError("#NUM!", "EXPON.DIST requires x >= 0 and lambda > 0")
    return _call_special("EXPON.DIST", expon_cdf if cumulative else expon_pdf, x, lam)


@register_function(
    "WEIBULL.DIST",
    min_args=4,
    max_args=4,
    signature="WEIBULL.DIST(x, alpha, beta, cumulative)",
    summary="Return the Weibull distribution CDF or PDF.",
    rules=(
        _SCALAR_COERCION
        + " Requires x >= 0, shape alpha > 0, and scale beta > 0 (else #NUM!). "
        "Density at x = 0 with alpha < 1 returns #NUM!."
    ),
    category=_CATEGORY,
    example=("=ROUND(WEIBULL.DIST(105,20,100,TRUE),4)", 0.9296),
    xlfn="_xlfn.",
)
def fn_weibull_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    alpha = _arg_number(calc, args[1], sheet)
    beta = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if x < 0.0 or alpha <= 0.0 or beta <= 0.0:
        raise FormulaError("#NUM!", "WEIBULL.DIST requires x >= 0, alpha > 0, and beta > 0")
    return _call_special("WEIBULL.DIST", weibull_cdf if cumulative else weibull_pdf, x, alpha, beta)


@register_function(
    "LOGNORM.DIST",
    min_args=4,
    max_args=4,
    signature="LOGNORM.DIST(x, mean, standard_dev, cumulative)",
    summary="Return the lognormal distribution CDF or PDF.",
    rules=_SCALAR_COERCION + " Requires x > 0 and standard_dev > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=LOGNORM.DIST(1,0,1,TRUE)", 0.5),
    xlfn="_xlfn.",
)
def fn_lognorm_dist(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    cumulative = _arg_bool(calc, args[3], sheet)
    if x <= 0.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "LOGNORM.DIST requires x > 0 and standard_dev > 0")
    return _call_special("LOGNORM.DIST", lognorm_cdf if cumulative else lognorm_pdf, x, mean, sd)


@register_function(
    "LOGNORM.INV",
    min_args=3,
    max_args=3,
    signature="LOGNORM.INV(probability, mean, standard_dev)",
    summary="Return the inverse of the lognormal cumulative distribution.",
    rules=_SCALAR_COERCION + " Requires 0 < probability < 1 and standard_dev > 0 (else #NUM!).",
    category=_CATEGORY,
    example=("=LOGNORM.INV(0.5,0,1)", 1.0),
    xlfn="_xlfn.",
)
def fn_lognorm_inv(calc, args, sheet):
    p = _arg_number(calc, args[0], sheet)
    mean = _arg_number(calc, args[1], sheet)
    sd = _arg_number(calc, args[2], sheet)
    if p <= 0.0 or p >= 1.0 or sd <= 0.0:
        raise FormulaError("#NUM!", "LOGNORM.INV requires 0 < probability < 1 and standard_dev > 0")
    return _call_special("LOGNORM.INV", lognorm_inv, p, mean, sd)


# ---------------------------------------------------------------------------
# Hypothesis Tests (4 functions)
# ---------------------------------------------------------------------------

_TTEST_EXAMPLE_INPUTS = [
    {"row": r, "col": 2, "source": str(v)}
    for r, v in enumerate((3, 4, 5, 8, 9, 1, 2, 4, 5), 1)
] + [
    {"row": r, "col": 3, "source": str(v)}
    for r, v in enumerate((6, 19, 3, 2, 14, 4, 5, 17, 1), 1)
]

_FTEST_EXAMPLE_INPUTS = [
    {"row": r, "col": 2, "source": str(v)}
    for r, v in enumerate((6, 7, 9, 15, 21), 1)
] + [
    {"row": r, "col": 3, "source": str(v)}
    for r, v in enumerate((20, 28, 31, 38, 40), 1)
]

_CHISQ_TEST_EXAMPLE_INPUTS = [
    {"row": 1, "col": 2, "source": "58"},
    {"row": 1, "col": 3, "source": "35"},
    {"row": 2, "col": 2, "source": "11"},
    {"row": 2, "col": 3, "source": "25"},
    {"row": 3, "col": 2, "source": "10"},
    {"row": 3, "col": 3, "source": "23"},
    {"row": 1, "col": 4, "source": "45.35"},
    {"row": 1, "col": 5, "source": "47.65"},
    {"row": 2, "col": 4, "source": "17.56"},
    {"row": 2, "col": 5, "source": "18.44"},
    {"row": 3, "col": 4, "source": "16.09"},
    {"row": 3, "col": 5, "source": "16.91"},
]

_ZTEST_EXAMPLE_INPUTS = [
    {"row": r, "col": 2, "source": str(v)}
    for r, v in enumerate((2, 4, 6, 8, 10), 1)
]


@register_function(
    "T.TEST",
    min_args=4,
    max_args=4,
    signature="T.TEST(array1, array2, tails, type)",
    summary="Return the probability associated with a Student's t-test.",
    rules=(
        "tails must truncate to 1 (one-tailed) or 2 (two-tailed); type must truncate to 1 (paired), "
        "2 (two-sample equal variance), or 3 (two-sample unequal variance / Welch), else #NUM!. "
        "Paired tests require equal cell counts (#N/A otherwise) and ignore positions where either side is "
        "non-numeric. Referenced blanks, Booleans, and Text are ignored; errors propagate. "
        "Insufficient data or zero variance returns #DIV/0!."
    ),
    category=_CATEGORY,
    example=("=ROUND(T.TEST(B1:B9,C1:C9,2,1),4)", 0.196, _TTEST_EXAMPLE_INPUTS),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_t_test(calc, args, sheet):
    tails = _arg_int_trunc(calc, args[2], sheet)
    kind = _arg_int_trunc(calc, args[3], sheet)
    if tails not in (1, 2):
        raise FormulaError("#NUM!", "T.TEST requires tails to be 1 or 2")
    if kind not in (1, 2, 3):
        raise FormulaError("#NUM!", "T.TEST requires type to be 1, 2, or 3")

    if kind in (2, 3):
        xs = list(iter_numbers(calc, [args[0]], sheet))
        ys = list(iter_numbers(calc, [args[1]], sheet))
        return ttest_pvalue(xs, ys, tails, kind, check=calc.check)

    # Paired t-test (kind == 1): positional alignment with equal cell count
    k1, v1 = _resolve_scope_or_scalar(calc, args[0], sheet)
    k2, v2 = _resolve_scope_or_scalar(calc, args[1], sheet)

    def _shape_of(kind_tag, obj):
        if kind_tag == "scope":
            return (obj[3] - obj[1] + 1, obj[4] - obj[2] + 1)
        if kind_tag == "array":
            return obj.shape
        return (1, 1)

    shape1 = _shape_of(k1, v1)
    shape2 = _shape_of(k2, v2)
    area1 = shape1[0] * shape1[1]
    area2 = shape2[0] * shape2[1]
    if area1 != area2:
        raise FormulaError("#N/A", "Paired T.TEST requires ranges with the same number of data points")

    xs: list[float] = []
    ys: list[float] = []
    if k1 == "scope" and k2 == "scope" and shape1 == shape2:
        for _, values in calc.aligned([v1, v2]):
            calc.check()
            a_num = _pair_number(calc.taken(values[0]))
            b_num = _pair_number(calc.taken(values[1]))
            if a_num is not None and b_num is not None:
                xs.append(a_num)
                ys.append(b_num)
    else:
        def _iter_flat(kind_tag, obj):
            if kind_tag == "scope":
                return calc.range_values(obj, empty=True)
            if kind_tag == "array":
                return obj.iter_flat()
            return (obj,)

        for a_raw, b_raw in zip(_iter_flat(k1, v1), _iter_flat(k2, v2)):
            calc.check()
            a_num = _pair_number(a_raw)
            b_num = _pair_number(b_raw)
            if a_num is not None and b_num is not None:
                xs.append(a_num)
                ys.append(b_num)

    return ttest_pvalue(xs, ys, tails, 1, check=calc.check)


@register_function(
    "F.TEST",
    min_args=2,
    max_args=2,
    signature="F.TEST(array1, array2)",
    summary="Return the two-tailed probability that the variances in array1 and array2 are not significantly different.",
    rules=(
        "Two data ranges or arrays; referenced blanks, Booleans, and Text are ignored and errors propagate. "
        "Returns #DIV/0! if either array has fewer than 2 numeric values or zero variance."
    ),
    category=_CATEGORY,
    example=("=ROUND(F.TEST(B1:B5,C1:C5),4)", 0.6483, _FTEST_EXAMPLE_INPUTS),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_f_test(calc, args, sheet):
    xs = list(iter_numbers(calc, [args[0]], sheet))
    ys = list(iter_numbers(calc, [args[1]], sheet))
    return ftest_pvalue(xs, ys, check=calc.check)


@register_function(
    "CHISQ.TEST",
    min_args=2,
    max_args=2,
    signature="CHISQ.TEST(actual_range, expected_range)",
    summary="Return the chi-squared test for independence p-value.",
    rules=(
        "Two same-shaped rectangular ranges with more than one cell (#N/A if dimensions differ or 1x1). "
        "Non-numeric positions are ignored; errors propagate. Zero expected value or no numeric pairs returns #DIV/0!; "
        "negative expected value returns #NUM!."
    ),
    category=_CATEGORY,
    example=("=ROUND(CHISQ.TEST(B1:C3,D1:E3),4)", 0.0003, _CHISQ_TEST_EXAMPLE_INPUTS),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_chisq_test(calc, args, sheet):
    k1, v1 = _resolve_scope_or_scalar(calc, args[0], sheet)
    k2, v2 = _resolve_scope_or_scalar(calc, args[1], sheet)
    if k1 == "scalar" or k2 == "scalar":
        # Propagate any scalar error, then reject 1x1 / non-range shape with #N/A.
        if k1 == "scalar" and isinstance(v1, FormulaError):
            raise v1
        if k2 == "scalar" and isinstance(v2, FormulaError):
            raise v2
        raise FormulaError("#N/A", "CHISQ.TEST requires two same-shaped ranges with more than one cell")

    rows, cols = (v1[3] - v1[1] + 1, v1[4] - v1[2] + 1) if k1 == "scope" else v1.shape
    rows2, cols2 = (v2[3] - v2[1] + 1, v2[4] - v2[2] + 1) if k2 == "scope" else v2.shape
    if (rows, cols) != (rows2, cols2):
        raise FormulaError("#N/A", "CHISQ.TEST actual and expected ranges must have the same dimensions")
    if rows == 1 and cols == 1:
        raise FormulaError("#N/A", "CHISQ.TEST requires more than one cell")

    total_cells = rows * cols
    if total_cells > FORMULA_CELL_LIMIT:
        raise FormulaError("#LIMIT!", f"CHISQ.TEST range exceeds {FORMULA_CELL_LIMIT:,} cells")

    # Initialize skipped/blank cells to (1.0, 1.0) so they contribute 0 to chi-square while preserving df shape.
    actual: list[list[float]] = []
    expected: list[list[float]] = []
    for r in range(rows):
        if (r & 63) == 0:
            calc.check()
        actual.append([1.0] * cols)
        expected.append([1.0] * cols)

    valid_pairs = 0
    if k1 == "scope" and k2 == "scope":
        for index, values in calc.aligned([v1, v2]):
            calc.check()
            a_num = _pair_number(calc.taken(values[0]))
            e_num = _pair_number(calc.taken(values[1]))
            if a_num is not None and e_num is not None:
                r_idx, c_idx = divmod(index, cols)
                actual[r_idx][c_idx] = a_num
                expected[r_idx][c_idx] = e_num
                valid_pairs += 1
    else:
        iter1 = calc.range_values(v1, empty=True) if k1 == "scope" else v1.iter_flat()
        iter2 = calc.range_values(v2, empty=True) if k2 == "scope" else v2.iter_flat()
        for index, (a_raw, e_raw) in enumerate(zip(iter1, iter2)):
            calc.check()
            a_num = _pair_number(a_raw)
            e_num = _pair_number(e_raw)
            if a_num is not None and e_num is not None:
                r_idx, c_idx = divmod(index, cols)
                actual[r_idx][c_idx] = a_num
                expected[r_idx][c_idx] = e_num
                valid_pairs += 1

    if valid_pairs == 0:
        raise FormulaError("#DIV/0!", "CHISQ.TEST requires at least one numeric actual/expected pair")
    return chisq_test_pvalue(actual, expected, check=calc.check)


@register_function(
    "Z.TEST",
    min_args=2,
    max_args=3,
    signature="Z.TEST(array, x[, sigma])",
    summary="Return the one-tailed p-value of a z-test.",
    rules=(
        "array supplies numeric sample values (referenced blanks, Booleans, and Text are ignored; errors propagate). "
        "Returns #N/A if array has no numeric values. When sigma is omitted, sample standard deviation is used "
        "(#DIV/0! if fewer than 2 numeric values or zero stdev). Negative sigma returns #NUM!; zero sigma returns #DIV/0!."
    ),
    category=_CATEGORY,
    example=("=Z.TEST(B1:B5,6)", 0.5, _ZTEST_EXAMPLE_INPUTS),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_z_test(calc, args, sheet):
    values = list(iter_numbers(calc, [args[0]], sheet))
    x = _arg_number(calc, args[1], sheet)
    if len(args) >= 3 and args[2][0] != "missing":
        sigma = _arg_number(calc, args[2], sheet)
    else:
        sigma = None
    return ztest_pvalue(values, x, sigma)
