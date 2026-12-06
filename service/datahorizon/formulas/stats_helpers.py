# SPDX-License-Identifier: GPL-3.0-only
"""Shared statistical primitives for descriptive, regression, distribution, and compatibility functions.

Consumed by ``fn_stats_desc``, ``fn_stats_reg``, ``fn_stats_dist``, and
``fn_compat`` so all four statistical function modules share identical,
numerically stable Excel-parity semantics.
"""

from bisect import bisect_left, bisect_right
from decimal import Decimal, ROUND_DOWN
import math

from .errors import FormulaError
from .special import CheckFn, chisq_sf, f_cdf, f_sf, norm_cdf, t_cdf


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _finite_result(value: float, message: str = "Numeric overflow") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return _clean_zero(value)


def _compensated_ss(diffs: list[float]) -> float:
    """Two-pass compensated sum of squared deviations with overflow/underflow scaling."""
    n = len(diffs)
    if n == 0:
        return 0.0
    max_abs = max(abs(d) for d in diffs)
    if max_abs == 0.0:
        return 0.0
    if max_abs > 1e150 or max_abs < 1e-150:
        inv = 1.0 / max_abs
        scaled = [d * inv for d in diffs]
        ss = math.fsum(s * s for s in scaled)
        corr = math.fsum(scaled)
        ss_comp = max(0.0, ss - (corr * corr) / n)
        return ss_comp * max_abs * max_abs
    ss = math.fsum(d * d for d in diffs)
    corr = math.fsum(diffs)
    return max(0.0, ss - (corr * corr) / n)


def _compensated_sxy(dx: list[float], dy: list[float]) -> float:
    """Two-pass compensated sum of cross-products sum((x-mx)*(y-my))."""
    n = len(dx)
    if n == 0:
        return 0.0
    mx = max(abs(d) for d in dx)
    my = max(abs(d) for d in dy)
    if mx == 0.0 or my == 0.0:
        return 0.0
    if mx > 1e150 or my > 1e150 or mx < 1e-150 or my < 1e-150:
        ix = 1.0 / mx
        iy = 1.0 / my
        sx = [d * ix for d in dx]
        sy = [d * iy for d in dy]
        sxy = math.fsum(a * b for a, b in zip(sx, sy))
        corr = (math.fsum(sx) * math.fsum(sy)) / n
        return (sxy - corr) * mx * my
    sxy = math.fsum(a * b for a, b in zip(dx, dy))
    corr = (math.fsum(dx) * math.fsum(dy)) / n
    return sxy - corr


# ---------------------------------------------------------------------------
# Moments & Spread
# ---------------------------------------------------------------------------

def mean_var_stdev(values: list[float], *, sample: bool) -> tuple[float, float, float]:
    """Return ``(mean, variance, stdev)`` using two-pass compensated summation.

    Raises ``FormulaError('#DIV/0!')`` when ``values`` is empty or when
    ``sample=True`` and ``len(values) < 2``.
    """
    n = len(values)
    if n == 0:
        raise FormulaError("#DIV/0!", "At least one numeric value is required")
    if sample and n < 2:
        raise FormulaError("#DIV/0!", "Sample variance requires at least two numeric values")

    mean = _finite_result(math.fsum(values) / n, "Mean overflow")
    diffs = [x - mean for x in values]
    denom = float(n - 1 if sample else n)

    # Guard against variance overflow even if stdev itself is finite
    max_abs = max(abs(d) for d in diffs)
    if max_abs == 0.0:
        return mean, 0.0, 0.0
    if max_abs > 1e150 or max_abs < 1e-150:
        inv = 1.0 / max_abs
        scaled = [d * inv for d in diffs]
        ss = math.fsum(s * s for s in scaled)
        corr = math.fsum(scaled)
        ss_scaled = max(0.0, ss - (corr * corr) / n)
        stdev = _finite_result(max_abs * math.sqrt(ss_scaled / denom), "Standard deviation overflow")
        var = stdev * stdev
        if not math.isfinite(var):
            raise FormulaError("#NUM!", "Variance overflow")
        return mean, _clean_zero(var), stdev

    ss_comp = _compensated_ss(diffs)
    var = _finite_result(ss_comp / denom, "Variance overflow")
    stdev = _finite_result(math.sqrt(var), "Standard deviation overflow")
    return mean, var, stdev


# ---------------------------------------------------------------------------
# Order Statistics: Percentile, Percentrank, Rank, Mode
# ---------------------------------------------------------------------------

def percentile(sorted_vals: list[float], k: float, *, inclusive: bool) -> float:
    """Compute Excel ``PERCENTILE.INC`` (``inclusive=True``) or ``PERCENTILE.EXC``."""
    if not sorted_vals:
        raise FormulaError("#NUM!", "Array cannot be empty")
    if not math.isfinite(k):
        raise FormulaError("#NUM!", "Percentile k must be finite")
    n = len(sorted_vals)
    if inclusive:
        if k < 0.0 or k > 1.0:
            raise FormulaError("#NUM!", "Inclusive percentile k must be in [0, 1]")
        if n == 1:
            return _finite_result(float(sorted_vals[0]))
        pos = k * (n - 1)
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        frac = pos - lo
        val = sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])
        return _finite_result(val)

    # Exclusive percentile: rank = k * (n + 1) must fall in [1, n]
    if k <= 0.0 or k >= 1.0 or k < 1.0 / (n + 1) or k > n / (n + 1):
        raise FormulaError("#NUM!", "Exclusive percentile k is outside (1/(n+1), n/(n+1))")
    pos = min(float(n), max(1.0, k * (n + 1)))
    idx = pos - 1.0
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    frac = idx - lo
    val = sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])
    return _finite_result(val)


def _truncate_decimal(value: float, significance: int) -> float:
    """Truncate a non-negative probability in [0, 1] to ``significance`` decimal digits."""
    if significance >= 16 or value == 0.0:
        return _clean_zero(value)
    d = Decimal(str(value))
    quantum = Decimal(1).scaleb(-significance)
    return _clean_zero(float(d.quantize(quantum, rounding=ROUND_DOWN)))


def percentrank(
    sorted_vals: list[float],
    x: float,
    significance: int = 3,
    *,
    inclusive: bool,
) -> float:
    """Compute Excel ``PERCENTRANK.INC`` (``inclusive=True``) or ``PERCENTRANK.EXC``."""
    if not sorted_vals:
        raise FormulaError("#NUM!", "Array cannot be empty")
    if not math.isfinite(x):
        raise FormulaError("#NUM!", "Value x must be finite")
    if significance < 1:
        raise FormulaError("#NUM!", "Significance must be at least 1")
    if x < sorted_vals[0] or x > sorted_vals[-1]:
        raise FormulaError("#N/A", "Value x is outside array bounds")

    n = len(sorted_vals)
    if n == 1:
        rank = 1.0 if inclusive else 0.5
        return _truncate_decimal(rank, significance)

    left = bisect_left(sorted_vals, x)
    if left < n and sorted_vals[left] == x:
        # Exact match: Excel uses the count of values strictly smaller than x
        if inclusive:
            rank = left / (n - 1)
        else:
            rank = (left + 1) / (n + 1)
        return _truncate_decimal(rank, significance)

    # Strictly between sorted_vals[lo] < x < sorted_vals[hi] (hi = lo + 1)
    lo = bisect_right(sorted_vals, x) - 1
    hi = lo + 1
    frac = (x - sorted_vals[lo]) / (sorted_vals[hi] - sorted_vals[lo])
    if inclusive:
        r_lo = lo / (n - 1)
        r_hi = hi / (n - 1)
    else:
        r_lo = (lo + 1) / (n + 1)
        r_hi = (hi + 1) / (n + 1)
    rank = r_lo + frac * (r_hi - r_lo)
    return _truncate_decimal(rank, significance)


def rank_value(
    x: float,
    values: list[float],
    *,
    ascending: bool = False,
    avg_ties: bool = False,
) -> float:
    """Compute Excel ``RANK.EQ`` (``avg_ties=False``) or ``RANK.AVG`` (``avg_ties=True``)."""
    if not math.isfinite(x):
        raise FormulaError("#NUM!", "Rank value must be finite")
    better = 0
    equal = 0
    if ascending:
        for v in values:
            if v < x:
                better += 1
            elif v == x:
                equal += 1
    else:
        for v in values:
            if v > x:
                better += 1
            elif v == x:
                equal += 1
    if equal == 0:
        raise FormulaError("#N/A", "Value not found in reference")
    if avg_ties:
        return better + 1.0 + 0.5 * (equal - 1)
    return float(better + 1)


# Convenience alias matching design doc summary
rank = rank_value


def mode_single(values: list[float]) -> float:
    """Return the most frequent value (first-occurrence tie-break); ``#N/A`` if all unique."""
    if not values:
        raise FormulaError("#N/A", "No numeric values for MODE")
    counts: dict[float, int] = {}
    for v in values:
        key = 0.0 if v == 0.0 else float(v)
        counts[key] = counts.get(key, 0) + 1
    best_val = 0.0
    best_count = 0
    for val, count in counts.items():
        if count > best_count:
            best_val = val
            best_count = count
    if best_count < 2:
        raise FormulaError("#N/A", "No duplicate values found")
    return _clean_zero(best_val)


# ---------------------------------------------------------------------------
# Bivariate Statistics & Simple Linear Regression
# ---------------------------------------------------------------------------

def covariance(xs: list[float], ys: list[float], *, sample: bool) -> float:
    """Compute population (``sample=False``) or sample (``sample=True``) covariance."""
    if len(xs) != len(ys):
        raise FormulaError("#N/A", "Arrays must have the same length")
    n = len(xs)
    if n == 0:
        raise FormulaError("#DIV/0!", "At least one numeric pair is required")
    if sample and n < 2:
        raise FormulaError("#DIV/0!", "Sample covariance requires at least two pairs")
    mx = _finite_result(math.fsum(xs) / n, "Mean overflow")
    my = _finite_result(math.fsum(ys) / n, "Mean overflow")
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    sxy = _compensated_sxy(dx, dy)
    denom = float(n - 1 if sample else n)
    return _finite_result(sxy / denom, "Covariance overflow")


def pearson_r(xs: list[float], ys: list[float]) -> float:
    """Compute Pearson correlation coefficient r in [-1, 1]."""
    if len(xs) != len(ys):
        raise FormulaError("#N/A", "Arrays must have the same length")
    n = len(xs)
    if n < 2:
        raise FormulaError("#DIV/0!", "Correlation requires at least two numeric pairs")
    mx = _finite_result(math.fsum(xs) / n, "Mean overflow")
    my = _finite_result(math.fsum(ys) / n, "Mean overflow")
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]

    max_x = max(abs(d) for d in dx)
    max_y = max(abs(d) for d in dy)
    if max_x == 0.0 or max_y == 0.0:
        raise FormulaError("#DIV/0!", "Cannot compute correlation with zero variance")

    # Scale both series to O(1) to prevent overflow/underflow in products
    ix = 1.0 / max_x
    iy = 1.0 / max_y
    sx = [d * ix for d in dx]
    sy = [d * iy for d in dy]
    sxx = max(0.0, math.fsum(a * a for a in sx) - (math.fsum(sx) ** 2) / n)
    syy = max(0.0, math.fsum(b * b for b in sy) - (math.fsum(sy) ** 2) / n)
    if sxx == 0.0 or syy == 0.0:
        raise FormulaError("#DIV/0!", "Cannot compute correlation with zero variance")
    sxy = math.fsum(a * b for a, b in zip(sx, sy)) - (math.fsum(sx) * math.fsum(sy)) / n
    r = sxy / (math.sqrt(sxx) * math.sqrt(syy))
    if r > 1.0:
        r = 1.0
    elif r < -1.0:
        r = -1.0
    return _finite_result(r, "Correlation overflow")


def linear_regression(ys: list[float], xs: list[float]) -> tuple[float, float, float]:
    """Compute simple OLS ``(slope, intercept, steyx)`` for ``ys`` regressed on ``xs``.

    Raises ``FormulaError('#N/A')`` on length mismatch and ``FormulaError('#DIV/0!')``
    when ``len(xs) < 2`` or ``xs`` has zero variance. When ``len(xs) == 2``,
    ``steyx`` is returned as ``math.nan`` (``STEYX`` requires ``n >= 3``).
    """
    if len(ys) != len(xs):
        raise FormulaError("#N/A", "known_y's and known_x's must have the same length")
    n = len(xs)
    if n < 2:
        raise FormulaError("#DIV/0!", "Linear regression requires at least two pairs")
    mx = _finite_result(math.fsum(xs) / n, "Mean overflow")
    my = _finite_result(math.fsum(ys) / n, "Mean overflow")
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]

    max_x = max(abs(d) for d in dx)
    if max_x == 0.0:
        raise FormulaError("#DIV/0!", "Zero variance in known_x's")
    max_y = max(abs(d) for d in dy)
    if max_y == 0.0:
        slope = 0.0
        intercept = my
        steyx = math.nan if n == 2 else 0.0
        return slope, intercept, steyx

    ix = 1.0 / max_x
    iy = 1.0 / max_y
    sx = [d * ix for d in dx]
    sy = [d * iy for d in dy]
    sxx_s = max(0.0, math.fsum(a * a for a in sx) - (math.fsum(sx) ** 2) / n)
    if sxx_s == 0.0:
        raise FormulaError("#DIV/0!", "Zero variance in known_x's")
    sxy_s = math.fsum(a * b for a, b in zip(sx, sy)) - (math.fsum(sx) * math.fsum(sy)) / n

    slope = _finite_result((sxy_s / sxx_s) * (max_y / max_x), "Slope overflow")
    intercept = _finite_result(my - slope * mx, "Intercept overflow")
    if n == 2:
        return slope, intercept, math.nan

    # Compute SSE from actual residuals to avoid catastrophic cancellation near R^2 = 1
    residuals = [y - (intercept + slope * x) for x, y in zip(xs, ys)]
    max_r = max(abs(r) for r in residuals)
    if max_r == 0.0:
        return slope, intercept, 0.0
    if max_r > 1e150 or max_r < 1e-150:
        ir = 1.0 / max_r
        sse_s = math.fsum((r * ir) ** 2 for r in residuals)
        steyx = _finite_result(max_r * math.sqrt(sse_s / (n - 2)), "STEYX overflow")
    else:
        sse = math.fsum(r * r for r in residuals)
        steyx = _finite_result(math.sqrt(sse / (n - 2)), "STEYX overflow")
    return slope, intercept, steyx


# ---------------------------------------------------------------------------
# Hypothesis Tests (T.TEST, F.TEST, CHISQ.TEST, Z.TEST)
# ---------------------------------------------------------------------------

def ttest_pvalue(
    xs: list[float],
    ys: list[float],
    tails: int,
    kind: int,
    check: CheckFn = None,
) -> float:
    """Compute Excel ``T.TEST`` p-value.

    - ``tails``: ``1`` (one-tailed) or ``2`` (two-tailed)
    - ``kind``: ``1`` (paired), ``2`` (two-sample homoscedastic), ``3`` (two-sample Welch)
    """
    if tails not in (1, 2):
        raise FormulaError("#NUM!", "tails must be 1 or 2")
    if kind not in (1, 2, 3):
        raise FormulaError("#NUM!", "type must be 1, 2, or 3")

    if kind == 1:
        if len(xs) != len(ys):
            raise FormulaError("#N/A", "Paired t-test requires arrays of equal length")
        n = len(xs)
        if n < 2:
            raise FormulaError("#DIV/0!", "Paired t-test requires at least two pairs")
        diffs = [x - y for x, y in zip(xs, ys)]
        mean_d, var_d, _ = mean_var_stdev(diffs, sample=True)
        if var_d == 0.0:
            raise FormulaError("#DIV/0!", "Zero variance in paired differences")
        t_stat = abs(mean_d) / math.sqrt(var_d / n)
        df = float(n - 1)
    elif kind == 2:
        n1, n2 = len(xs), len(ys)
        if n1 < 2 or n2 < 2:
            raise FormulaError("#DIV/0!", "Two-sample t-test requires at least two values per sample")
        m1, v1, _ = mean_var_stdev(xs, sample=True)
        m2, v2, _ = mean_var_stdev(ys, sample=True)
        df = float(n1 + n2 - 2)
        sp2 = ((n1 - 1) * v1 + (n2 - 1) * v2) / df
        if sp2 == 0.0:
            raise FormulaError("#DIV/0!", "Pooled variance is zero")
        t_stat = abs(m1 - m2) / math.sqrt(sp2 * (1.0 / n1 + 1.0 / n2))
    else:
        n1, n2 = len(xs), len(ys)
        if n1 < 2 or n2 < 2:
            raise FormulaError("#DIV/0!", "Welch t-test requires at least two values per sample")
        m1, v1, _ = mean_var_stdev(xs, sample=True)
        m2, v2, _ = mean_var_stdev(ys, sample=True)
        s1 = v1 / n1
        s2 = v2 / n2
        se2 = s1 + s2
        if se2 == 0.0:
            raise FormulaError("#DIV/0!", "Combined variance is zero")
        t_stat = abs(m1 - m2) / math.sqrt(se2)
        denom = (s1 * s1) / (n1 - 1) + (s2 * s2) / (n2 - 1)
        df = (se2 * se2) / denom

    try:
        p_one = t_cdf(-t_stat, df, check)
    except ValueError as error:
        raise FormulaError("#NUM!", str(error)) from error
    if tails == 1:
        return _finite_result(p_one)
    return _finite_result(min(1.0, 2.0 * p_one))


def ftest_pvalue(xs: list[float], ys: list[float], check: CheckFn = None) -> float:
    """Compute Excel ``F.TEST`` two-tailed p-value for equality of variances."""
    n1, n2 = len(xs), len(ys)
    if n1 < 2 or n2 < 2:
        raise FormulaError("#DIV/0!", "F.TEST requires at least two values in each sample")
    _, v1, _ = mean_var_stdev(xs, sample=True)
    _, v2, _ = mean_var_stdev(ys, sample=True)
    if v1 == 0.0 or v2 == 0.0:
        raise FormulaError("#DIV/0!", "Variance cannot be zero in F.TEST")
    f_stat = v1 / v2
    df1 = float(n1 - 1)
    df2 = float(n2 - 1)
    try:
        p_lo = f_cdf(f_stat, df1, df2, check)
        p_hi = f_sf(f_stat, df1, df2, check)
    except ValueError as error:
        raise FormulaError("#NUM!", str(error)) from error
    return _finite_result(min(1.0, 2.0 * min(p_lo, p_hi)))


def chisq_test_pvalue(
    actual: list[list[float]],
    expected: list[list[float]],
    check: CheckFn = None,
) -> float:
    """Compute Excel ``CHISQ.TEST`` p-value.

    Degrees of freedom follow Excel's exact rule: ``(r - 1) * (c - 1)`` when
    both ``r > 1`` and ``c > 1``, otherwise ``max(r, c) - 1`` (1x1 raises ``#N/A``).
    """
    if not actual or not expected or len(actual) != len(expected):
        raise FormulaError("#N/A", "Actual and expected ranges must have the same dimensions")
    rows = len(actual)
    cols = len(actual[0])
    if cols == 0:
        raise FormulaError("#N/A", "Ranges cannot be empty")
    for row_a, row_e in zip(actual, expected):
        if len(row_a) != cols or len(row_e) != cols:
            raise FormulaError("#N/A", "Actual and expected ranges must have the same dimensions")
    if rows == 1 and cols == 1:
        raise FormulaError("#N/A", "CHISQ.TEST requires more than one cell")

    df = float((rows - 1) * (cols - 1) if (rows > 1 and cols > 1) else max(rows, cols) - 1)
    terms: list[float] = []
    count = 0
    for row_a, row_e in zip(actual, expected):
        for a_val, e_val in zip(row_a, row_e):
            count += 1
            if check is not None and (count & 63) == 0:
                check()
            if e_val == 0.0:
                raise FormulaError("#DIV/0!", "Expected value cannot be zero")
            if e_val < 0.0:
                raise FormulaError("#NUM!", "Expected value cannot be negative")
            diff = a_val - e_val
            terms.append((diff * diff) / e_val)

    chi2 = _finite_result(math.fsum(terms), "Chi-square statistic overflow")
    try:
        return _finite_result(chisq_sf(chi2, df, check))
    except ValueError as error:
        raise FormulaError("#NUM!", str(error)) from error


def ztest_pvalue(
    values: list[float],
    x: float,
    sigma: float | None = None,
) -> float:
    """Compute Excel ``Z.TEST`` one-tailed right p-value ``1 - norm_cdf((mean - x) / (s / sqrt(n)))``."""
    if not values:
        raise FormulaError("#N/A", "Z.TEST requires at least one numeric value")
    if not math.isfinite(x):
        raise FormulaError("#NUM!", "x must be finite")
    n = len(values)
    if sigma is None:
        if n < 2:
            raise FormulaError("#DIV/0!", "Sample standard deviation requires at least two values")
        mean, _, s = mean_var_stdev(values, sample=True)
    else:
        if not math.isfinite(sigma) or sigma < 0.0:
            raise FormulaError("#NUM!", "sigma must be positive")
        if sigma == 0.0:
            raise FormulaError("#DIV/0!", "sigma cannot be zero")
        mean = _finite_result(math.fsum(values) / n, "Mean overflow")
        s = float(sigma)
    if s == 0.0:
        raise FormulaError("#DIV/0!", "Standard deviation is zero")
    z = _finite_result((mean - x) / (s / math.sqrt(n)), "Z-statistic overflow")
    return _finite_result(norm_cdf(-z))
