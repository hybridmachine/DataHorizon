# SPDX-License-Identifier: GPL-3.0-only
"""Excel bivariate correlation, covariance, Fisher, linear regression, and ETS forecasting functions."""

from calendar import monthrange
from datetime import date
import math
from typing import NamedTuple

from ..temporal import Temporal, from_serial, to_serial
from .arrays import ArrayValue
from .coercion import extract_paired_numbers, to_int_trunc, to_number
from .errors import FormulaError
from .evaluator import RangeValue
from .refs import ReferenceValue
from .registry import register_function
from .special import norm_inv
from .stats_helpers import covariance, linear_regression, pearson_r


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _finite(value: float, message: str = "Numeric overflow") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return 0.0 if value == 0.0 else float(value)


def _collect_pairs(calc, first_node, second_node, sheet) -> tuple[list[float], list[float]]:
    """Collect aligned numeric pairs via coercion.extract_paired_numbers."""
    first: list[float] = []
    second: list[float] = []
    for a, b in extract_paired_numbers(calc, first_node, second_node, sheet):
        first.append(a)
        second.append(b)
    return first, second


def _opt_int(
    calc,
    args,
    index: int,
    sheet: str,
    default: int,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if index >= len(args) or args[index][0] == "missing":
        return default
    return to_int_trunc(
        calc.scalar_value(args[index], sheet),
        minimum=minimum,
        maximum=maximum,
    )


def _opt_confidence(calc, args, index: int, sheet: str, default: float = 0.95) -> float:
    if index >= len(args) or args[index][0] == "missing":
        return default
    val = to_number(calc.scalar_value(args[index], sheet))
    if val <= 0.0 or val >= 1.0:
        raise FormulaError("#NUM!", "Confidence level must be strictly between 0 and 1")
    return val


# ---------------------------------------------------------------------------
# Shared Holt-Winters AAA Exponential Smoothing (ETS) Engine
# ---------------------------------------------------------------------------

_ETS_MAX_SEASONALITY = 8760
_ETS_AUTO_MAX_PERIOD = 24
_ETS_MAX_MISSING_RATIO = 0.30
_ETS_PARAM_LO = 0.001
_ETS_PARAM_HI = 0.999


class _ETSSeries(NamedTuple):
    values: list[float]
    t_start: float
    t_end: float
    step_size: float
    calendar_months: int | None  # Non-None when timeline uses regular monthly/quarterly/yearly dates
    start_date: date | None
    end_date: date | None
    eom_dates: bool


class _ETSModel(NamedTuple):
    series: _ETSSeries
    seasonality: int  # 0 = non-seasonal, >= 2 = seasonal period
    alpha: float
    beta: float
    gamma: float
    level: float
    trend: float
    seasonal: tuple[float, ...]  # length == seasonality (empty if non-seasonal)
    fitted: tuple[float, ...]
    residuals: tuple[float, ...]
    mae: float
    rmse: float
    smape: float
    mase: float


def _resolve_ets_scope(calc, node, sheet):
    """Resolve an ETS values/timeline argument to a single-area scope, ArrayValue, or scalar value."""
    kind = node[0]
    if kind == "error":
        raise FormulaError(node[1])
    if kind == "missing":
        raise FormulaError("#VALUE!", "Missing required range argument")
    if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and node[1] == "#"):
        areas = calc.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area and 3D references are unsupported")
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
            raise FormulaError("#VALUE!", "Multi-area and 3D references are unsupported")
        scope = value.areas[0]
        return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
    return "scalar", value, (1, 1)


def _to_ets_number(val, *, allow_blank: bool) -> float | None:
    if isinstance(val, FormulaError):
        raise val
    if val is None:
        if allow_blank:
            return None
        raise FormulaError("#VALUE!", "Timeline contains a blank cell")
    if isinstance(val, Temporal):
        try:
            num = float(to_serial(val))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        return _finite(num, "Non-finite temporal serial")
    if type(val) in (int, float):
        return _finite(float(val), "Non-finite numeric value")
    raise FormulaError("#VALUE!", "ETS values and timeline must be numeric or dates")


def _aggregate_bucket(vals: list[float], aggregation: int) -> float:
    n = len(vals)
    if aggregation == 1:  # AVERAGE
        return _finite(math.fsum(vals) / n)
    if aggregation in (2, 3):  # COUNT / COUNTA (non-blank numeric entries)
        return float(n)
    if aggregation == 4:  # MAX
        return max(vals)
    if aggregation == 5:  # MEDIAN
        ordered = sorted(vals)
        mid = n // 2
        if n % 2 == 1:
            return ordered[mid]
        return 0.5 * (ordered[mid - 1] + ordered[mid])
    if aggregation == 6:  # MIN
        return min(vals)
    if aggregation == 7:  # SUM
        return _finite(math.fsum(vals))
    raise FormulaError("#NUM!", "Aggregation must be an integer from 1 to 7")


def _add_months(d: date, months: int, *, eom: bool) -> date:
    total_months = d.year * 12 + (d.month - 1) + months
    year, month0 = divmod(total_months, 12)
    month = month0 + 1
    last_day = monthrange(year, month)[1]
    day = last_day if eom else min(d.day, last_day)
    return date(year, month, day)


def _detect_calendar_months(ts: list[float]) -> tuple[int, list[int], date, date, bool, float] | None:
    """Detect regular monthly/quarterly/yearly calendar timelines (28-31 day month spacing)."""
    # Every timestamp must be an integer valid Gregorian date serial >= 1 (excluding serial 60)
    dates: list[date] = []
    for t in ts:
        if t < 1.0 or t != math.floor(t):
            return None
        try:
            dates.append(from_serial(int(t), "date").parsed())
        except (ValueError, OverflowError):
            return None

    d0 = dates[0]
    eom = all(d.day == monthrange(d.year, d.month)[1] for d in dates)
    month_offsets: list[int] = []
    for d in dates:
        offset = (d.year - d0.year) * 12 + (d.month - d0.month)
        if _add_months(d0, offset, eom=eom) != d:
            return None
        month_offsets.append(offset)

    month_diffs = [month_offsets[i + 1] - month_offsets[i] for i in range(len(month_offsets) - 1)]
    if any(dm <= 0 for dm in month_diffs):
        return None
    step_months = month_diffs[0]
    for dm in month_diffs[1:]:
        step_months = math.gcd(step_months, dm)
    if step_months <= 0:
        return None

    grid_indices = [off // step_months for off in month_offsets]
    n_grid = grid_indices[-1] + 1
    if n_grid < 2:
        return None
    # Reported step size in days (mean consecutive day span per single step)
    day_diffs = [(ts[i + 1] - ts[i]) / (grid_indices[i + 1] - grid_indices[i]) for i in range(len(ts) - 1)]
    avg_step_days = round(math.fsum(day_diffs) / len(day_diffs))
    return step_months, grid_indices, d0, dates[-1], eom, float(avg_step_days)


def _detect_numeric_step(ts: list[float]) -> tuple[float, list[int]] | None:
    """Detect a consistent positive numeric step size allowing integer-multiple missing gaps."""
    diffs = [ts[i + 1] - ts[i] for i in range(len(ts) - 1)]
    min_diff = min(diffs)
    if min_diff <= 0.0 or not math.isfinite(min_diff):
        return None

    span = ts[-1] - ts[0]
    for div in (1, 2, 3, 4):
        step = min_diff / div
        if step <= 0.0:
            continue
        est_grid = span / step + 1.0
        # Quick reject if missing ratio alone would exceed 30%
        if est_grid > len(ts) / (1.0 - _ETS_MAX_MISSING_RATIO) + 2.0:
            continue
        tol = 1e-6 * max(1.0, abs(step))
        indices = [0]
        ok = True
        for i in range(1, len(ts)):
            ratio = (ts[i] - ts[0]) / step
            idx = round(ratio)
            if idx <= indices[-1] or abs((ts[i] - ts[0]) - idx * step) > tol * max(1.0, idx):
                ok = False
                break
            indices.append(idx)
        if ok:
            return step, indices
    return None


def _prepare_ets_series(
    calc,
    values_node,
    timeline_node,
    sheet: str,
    data_completion: int,
    aggregation: int,
) -> _ETSSeries:
    """Extract, sort, aggregate, validate step spacing, and complete missing ETS observations."""
    v_kind, v_obj, v_shape = _resolve_ets_scope(calc, values_node, sheet)
    t_kind, t_obj, t_shape = _resolve_ets_scope(calc, timeline_node, sheet)
    if v_shape != t_shape:
        raise FormulaError("#N/A", "Values and timeline ranges must have the same dimensions")
    if v_kind == "scalar" or t_kind == "scalar":
        raise FormulaError("#NUM!", "ETS requires at least two timeline points")
    if v_shape[0] > 1 and v_shape[1] > 1:
        raise FormulaError("#VALUE!", "ETS values and timeline must be one-dimensional ranges")

    grouped: dict[float, list[float]] = {}
    seen_timestamps: set[float] = set()
    rows_seen = 0
    if v_kind == "scope" and t_kind == "scope":
        for _, pair in calc.aligned([v_obj, t_obj]):
            rows_seen += 1
            if (rows_seen & 63) == 0:
                calc.check()
            raw_v = calc.taken(pair[0])
            raw_t = calc.taken(pair[1])
            if raw_v is None and raw_t is None:
                continue
            t_num = _to_ets_number(raw_t, allow_blank=False)
            v_num = _to_ets_number(raw_v, allow_blank=True)
            assert t_num is not None
            seen_timestamps.add(t_num)
            bucket = grouped.setdefault(t_num, [])
            if v_num is not None:
                bucket.append(v_num)
    else:
        v_iter = calc.range_values(v_obj, empty=True) if v_kind == "scope" else v_obj.iter_flat()
        t_iter = calc.range_values(t_obj, empty=True) if t_kind == "scope" else t_obj.iter_flat()
        for raw_v, raw_t in zip(v_iter, t_iter):
            rows_seen += 1
            if (rows_seen & 63) == 0:
                calc.check()
            if raw_v is None and raw_t is None:
                continue
            t_num = _to_ets_number(raw_t, allow_blank=False)
            v_num = _to_ets_number(raw_v, allow_blank=True)
            assert t_num is not None
            seen_timestamps.add(t_num)
            bucket = grouped.setdefault(t_num, [])
            if v_num is not None:
                bucket.append(v_num)

    ts = sorted(seen_timestamps)
    if len(ts) < 2:
        raise FormulaError("#NUM!", "ETS requires at least two distinct timeline points")

    agg_vals: list[float | None] = [
        _aggregate_bucket(grouped[t], aggregation) if grouped[t] else None
        for t in ts
    ]

    numeric_step = _detect_numeric_step(ts)
    calendar_months: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    eom_dates = False

    if numeric_step is not None:
        step_size, grid_indices = numeric_step
    else:
        cal_info = _detect_calendar_months(ts)
        if cal_info is None:
            raise FormulaError("#NUM!", "Timeline does not have a consistent step size")
        calendar_months, grid_indices, start_date, end_date, eom_dates, step_size = cal_info

    n_grid = grid_indices[-1] + 1
    if n_grid < 2:
        raise FormulaError("#NUM!", "ETS requires at least two timeline points")
    calc.charge(n_grid)
    calc.check()

    series: list[float | None] = [None] * n_grid
    for idx, val in zip(grid_indices, agg_vals):
        series[idx] = val

    missing_count = sum(1 for v in series if v is None)
    if missing_count / n_grid > _ETS_MAX_MISSING_RATIO + 1e-9:
        raise FormulaError("#NUM!", "Timeline exceeds 30% missing data points")

    non_missing_indices = [i for i, v in enumerate(series) if v is not None]
    if len(non_missing_indices) < 2:
        raise FormulaError("#NUM!", "ETS requires at least two non-missing values")

    completed: list[float] = [0.0] * n_grid
    if data_completion == 0:
        for i, v in enumerate(series):
            completed[i] = 0.0 if v is None else v
    else:
        # Linear interpolation between nearest non-missing neighbors (constant pad at ends)
        first_i = non_missing_indices[0]
        last_i = non_missing_indices[-1]
        for i in range(0, first_i):
            completed[i] = series[first_i]  # type: ignore[assignment]
        for pos in range(len(non_missing_indices) - 1):
            if (pos & 63) == 0:
                calc.check()
            i0 = non_missing_indices[pos]
            i1 = non_missing_indices[pos + 1]
            v0 = series[i0]
            v1 = series[i1]
            assert v0 is not None and v1 is not None
            completed[i0] = v0
            span = i1 - i0
            for k in range(1, span):
                completed[i0 + k] = v0 + (v1 - v0) * (k / span)
        completed[last_i] = series[last_i]  # type: ignore[assignment]
        for i in range(last_i + 1, n_grid):
            completed[i] = series[last_i]  # type: ignore[assignment]

    return _ETSSeries(
        values=completed,
        t_start=ts[0],
        t_end=ts[-1],
        step_size=step_size,
        calendar_months=calendar_months,
        start_date=start_date,
        end_date=end_date,
        eom_dates=eom_dates,
    )


def _detect_seasonality(values: list[float], check) -> int:
    """Detect fundamental seasonal period in 2..min(n//2, 24) via detrended ACF & variance ratio.

    Returns 0 when no statistically significant seasonal cycle is detected.
    """
    n = len(values)
    max_m = min(n // 2, _ETS_AUTO_MAX_PERIOD)
    if max_m < 2:
        return 0

    # Linearly detrend y[t] so strong trends do not mask or fabricate seasonality
    xs = [float(i) for i in range(n)]
    slope, intercept, _ = linear_regression(values, xs)
    resid = [values[i] - (intercept + slope * i) for i in range(n)]
    mean_r = math.fsum(resid) / n
    resid = [r - mean_r for r in resid]

    ss0 = math.fsum(r * r for r in resid)
    scale_y = max(1.0, math.fsum(v * v for v in values))
    if ss0 <= 1e-18 * scale_y:
        return 0

    # Compute lag Pearson correlations for k = 1 .. min(max_m + 1, n - 2)
    upper_k = min(max_m + 1, n - 2)
    corrs: dict[int, float] = {0: 1.0}
    for k in range(1, upper_k + 1):
        check()
        m_len = n - k
        if m_len < 2:
            corrs[k] = 0.0
            continue
        a = resid[:m_len]
        b = resid[k:]
        ma = math.fsum(a) / m_len
        mb = math.fsum(b) / m_len
        num = math.fsum((x - ma) * (y - mb) for x, y in zip(a, b))
        da = math.fsum((x - ma) ** 2 for x in a)
        db = math.fsum((y - mb) ** 2 for y in b)
        denom = math.sqrt(da * db)
        corrs[k] = (num / denom) if denom > 0.0 else 0.0

    # Significance threshold scales with 1/sqrt(n) to reject noise on short series
    min_corr = max(0.35, min(0.70, 1.96 / math.sqrt(n)))
    candidates: list[tuple[int, float, float]] = []  # (period, score, corr)

    for m in range(2, max_m + 1):
        check()
        c_m = corrs.get(m, 0.0)
        if c_m <= min_corr:
            continue
        # Must be a positive local peak in lag correlation (eliminates monotone decay)
        if c_m <= corrs.get(m - 1, 1.0) + 1e-9:
            continue
        if m + 1 in corrs and c_m < corrs[m + 1] - 1e-9:
            continue

        # Measure fraction of detrended variance explained by period-m bucket means
        buckets = [0.0] * m
        counts = [0] * m
        for i, r in enumerate(resid):
            j = i % m
            buckets[j] += r
            counts[j] += 1
        means = [buckets[j] / counts[j] for j in range(m)]
        sse_m = math.fsum((r - means[i % m]) ** 2 for i, r in enumerate(resid))
        r2 = 1.0 - sse_m / ss0
        if n > m + 1:
            adj_r2 = 1.0 - (sse_m / (n - m)) / (ss0 / (n - 1))
            if r2 < 0.45 or adj_r2 < 0.35:
                continue
        else:
            adj_r2 = r2
            if r2 < 0.75:
                continue

        score = 0.5 * c_m + 0.5 * max(0.0, adj_r2)
        candidates.append((m, score, c_m))

    if not candidates:
        return 0

    best_score = max(item[1] for item in candidates)
    # Prefer the smallest fundamental period within 0.05 of the best score
    for m, score, _ in candidates:
        if score >= best_score - 0.05:
            return m
    return candidates[0][0]


def _ets_init_state(values: list[float], m: int) -> tuple[float, float, list[float]]:
    """Initialize Holt (m=0) or Holt-Winters AAA (m>=2) level, trend, and seasonal indices."""
    n = len(values)
    if m == 0:
        k = min(n, 10)
        xs = [float(i) for i in range(k)]
        slope, intercept, _ = linear_regression(values[:k], xs)
        # State immediately before t=0 so y_hat[0] = level + trend == intercept
        return intercept - slope, slope, []

    if n >= 2 * m:
        avg0 = math.fsum(values[:m]) / m
        avg1 = math.fsum(values[m : 2 * m]) / m
        trend = (avg1 - avg0) / m
        level = avg0 - trend * (0.5 * (m + 1))
        n_cycles = min(n // m, 4)
        seasonal = [0.0] * m
        for j in range(m):
            acc = 0.0
            for c in range(n_cycles):
                idx = c * m + j
                acc += values[idx] - (level + trend * (idx + 1))
            seasonal[j] = acc / n_cycles
        mean_s = math.fsum(seasonal) / m
        seasonal = [s - mean_s for s in seasonal]
        return level, trend, seasonal

    # Single complete cycle + partial second cycle (m <= n < 2*m)
    if n > m:
        trend = math.fsum((values[j + m] - values[j]) / m for j in range(n - m)) / (n - m)
    else:
        xs = [float(i) for i in range(n)]
        trend, _, _ = linear_regression(values, xs)
    avg0 = math.fsum(values[:m]) / m
    level = avg0 - trend * (0.5 * (m + 1))
    seasonal = [values[j] - (level + trend * (j + 1)) for j in range(m)]
    mean_s = math.fsum(seasonal) / m
    seasonal = [s - mean_s for s in seasonal]
    return level, trend, seasonal


def _ets_eval_sse(
    values: list[float],
    m: int,
    init_level: float,
    init_trend: float,
    init_seasonal: list[float],
    alpha: float,
    beta: float,
    gamma: float,
    check,
) -> float:
    """Evaluate in-sample sum of squared one-step forecast errors for (alpha, beta, gamma)."""
    level = init_level
    trend = init_trend
    one_m_a = 1.0 - alpha
    one_m_b = 1.0 - beta
    sse = 0.0
    if m == 0:
        for i, y in enumerate(values):
            if (i & 255) == 255:
                check()
            pred = level + trend
            err = y - pred
            sse += err * err
            level_new = alpha * y + one_m_a * pred
            trend = beta * (level_new - level) + one_m_b * trend
            level = level_new
        return sse

    one_m_g = 1.0 - gamma
    seasonal = list(init_seasonal)
    for i, y in enumerate(values):
        if (i & 255) == 255:
            check()
        s_idx = i % m
        s_prev = seasonal[s_idx]
        pred = level + trend + s_prev
        err = y - pred
        sse += err * err
        level_new = alpha * (y - s_prev) + one_m_a * (level + trend)
        trend = beta * (level_new - level) + one_m_b * trend
        seasonal[s_idx] = gamma * (y - level_new) + one_m_g * s_prev
        level = level_new
    return sse


def _clamp_params(point: list[float]) -> list[float]:
    return [min(_ETS_PARAM_HI, max(_ETS_PARAM_LO, x)) for x in point]


def _nelder_mead_bounded(
    objective,
    start: list[float],
    check,
    *,
    step: float = 0.08,
    max_iter: int = 120,
) -> tuple[list[float], float]:
    """Bounded Nelder-Mead simplex optimizer on [0.001, 0.999]^d (<= 120 iterations)."""
    d = len(start)
    simplex: list[list[float]] = [_clamp_params(start)]
    for j in range(d):
        vertex = list(simplex[0])
        vertex[j] = vertex[j] + step if vertex[j] + step <= _ETS_PARAM_HI else vertex[j] - step
        simplex.append(_clamp_params(vertex))

    fvals = [objective(v) for v in simplex]

    for _ in range(max_iter):
        check()
        order = sorted(range(d + 1), key=lambda idx: fvals[idx])
        simplex = [simplex[i] for i in order]
        fvals = [fvals[i] for i in order]

        f_best = fvals[0]
        f_worst = fvals[-1]
        if f_worst - f_best <= 1e-10 * (1.0 + abs(f_best)):
            break
        diam = max(abs(simplex[i][j] - simplex[0][j]) for i in range(1, d + 1) for j in range(d))
        if diam <= 1e-5:
            break

        centroid = [sum(simplex[i][j] for i in range(d)) / d for j in range(d)]
        xr = _clamp_params([centroid[j] + (centroid[j] - simplex[-1][j]) for j in range(d)])
        fr = objective(xr)

        if fvals[0] <= fr < fvals[-2]:
            simplex[-1] = xr
            fvals[-1] = fr
            continue

        if fr < fvals[0]:
            xe = _clamp_params([centroid[j] + 2.0 * (xr[j] - centroid[j]) for j in range(d)])
            fe = objective(xe)
            if fe < fr:
                simplex[-1] = xe
                fvals[-1] = fe
            else:
                simplex[-1] = xr
                fvals[-1] = fr
            continue

        # Contraction
        if fr < fvals[-1]:
            xc = _clamp_params([centroid[j] + 0.5 * (xr[j] - centroid[j]) for j in range(d)])
        else:
            xc = _clamp_params([centroid[j] + 0.5 * (simplex[-1][j] - centroid[j]) for j in range(d)])
        fc = objective(xc)
        if fc < min(fr, fvals[-1]):
            simplex[-1] = xc
            fvals[-1] = fc
            continue

        # Shrink toward best vertex
        best = simplex[0]
        for i in range(1, d + 1):
            simplex[i] = _clamp_params([best[j] + 0.5 * (simplex[i][j] - best[j]) for j in range(d)])
            fvals[i] = objective(simplex[i])

    best_idx = min(range(d + 1), key=lambda idx: fvals[idx])
    return simplex[best_idx], fvals[best_idx]


def _fit_ets_model(series: _ETSSeries, seasonality: int, check) -> _ETSModel:
    """Fit Holt (m=0) or Holt-Winters AAA (m>=2) minimizing in-sample RMSE."""
    values = series.values
    n = len(values)
    if seasonality == 1:
        m = _detect_seasonality(values, check)
    elif seasonality == 0:
        m = 0
    else:
        if seasonality > n:
            raise FormulaError("#NUM!", "Seasonality period exceeds available timeline length")
        m = seasonality

    init_level, init_trend, init_seasonal = _ets_init_state(values, m)
    ss_y = max(1.0, math.fsum(v * v for v in values))
    exact_tol = 1e-22 * ss_y

    if m == 0:
        def obj_2d(p: list[float]) -> float:
            return _ets_eval_sse(values, 0, init_level, init_trend, init_seasonal, p[0], p[1], 0.0, check)

        best_p = [0.2, 0.1]
        best_sse = obj_2d(best_p)
        if best_sse > exact_tol:
            for a in (0.05, 0.2, 0.4, 0.65, 0.9):
                for b in (0.01, 0.1, 0.3, 0.6, 0.9):
                    check()
                    sse = obj_2d([a, b])
                    if sse < best_sse:
                        best_sse = sse
                        best_p = [a, b]
            best_p, best_sse = _nelder_mead_bounded(obj_2d, best_p, check)
        alpha, beta, gamma = best_p[0], best_p[1], 0.0
    else:
        def obj_3d(p: list[float]) -> float:
            return _ets_eval_sse(values, m, init_level, init_trend, init_seasonal, p[0], p[1], p[2], check)

        best_p = [0.2, 0.1, 0.1]
        best_sse = obj_3d(best_p)
        if best_sse > exact_tol:
            for a in (0.05, 0.25, 0.55, 0.85):
                for b in (0.01, 0.15, 0.45, 0.8):
                    for g in (0.05, 0.25, 0.55, 0.85):
                        check()
                        sse = obj_3d([a, b, g])
                        if sse < best_sse:
                            best_sse = sse
                            best_p = [a, b, g]
            best_p, best_sse = _nelder_mead_bounded(obj_3d, best_p, check)
        alpha, beta, gamma = best_p[0], best_p[1], best_p[2]

    # Run final forward pass to capture terminal states, fitted values, and error statistics
    level = init_level
    trend = init_trend
    seasonal = list(init_seasonal)
    fitted: list[float] = []
    residuals: list[float] = []
    for i, y in enumerate(values):
        if (i & 255) == 255:
            check()
        if m == 0:
            pred = level + trend
            err = y - pred
            level_new = alpha * y + (1.0 - alpha) * pred
            trend = beta * (level_new - level) + (1.0 - beta) * trend
            level = level_new
        else:
            s_idx = i % m
            s_prev = seasonal[s_idx]
            pred = level + trend + s_prev
            err = y - pred
            level_new = alpha * (y - s_prev) + (1.0 - alpha) * (level + trend)
            trend = beta * (level_new - level) + (1.0 - beta) * trend
            seasonal[s_idx] = gamma * (y - level_new) + (1.0 - gamma) * s_prev
            level = level_new
        fitted.append(pred)
        residuals.append(err)

    mae = math.fsum(abs(e) for e in residuals) / n
    rmse = math.sqrt(math.fsum(e * e for e in residuals) / n)

    smape_terms = []
    for y, yh, e in zip(values, fitted, residuals):
        denom = abs(y) + abs(yh)
        smape_terms.append(0.0 if denom == 0.0 else (2.0 * abs(e) / denom))
    smape = math.fsum(smape_terms) / n

    # MASE scale: seasonal naive difference when m >= 2 and n > m, else 1-step naive
    scale_lag = m if (m >= 2 and n > m) else 1
    naive_scale = math.fsum(abs(values[i] - values[i - scale_lag]) for i in range(scale_lag, n)) / (n - scale_lag)
    if naive_scale == 0.0:
        mase = 0.0 if mae == 0.0 else math.nan
    else:
        mase = mae / naive_scale

    return _ETSModel(
        series=series,
        seasonality=m,
        alpha=alpha,
        beta=beta,
        gamma=gamma,
        level=level,
        trend=trend,
        seasonal=tuple(seasonal),
        fitted=tuple(fitted),
        residuals=tuple(residuals),
        mae=mae,
        rmse=rmse,
        smape=smape,
        mase=mase,
    )


def _ets_horizon(series: _ETSSeries, target: float) -> float:
    """Compute horizon h in steps relative to the last historical timestamp t_end."""
    if target < series.t_start - 1e-9 * max(1.0, abs(series.t_start)):
        raise FormulaError("#NUM!", "Target date cannot precede the start of the timeline")
    if series.calendar_months is not None and series.end_date is not None:
        try:
            t_int = int(math.floor(target))
            frac_day = target - t_int
            t_date = from_serial(t_int, "date").parsed()
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        d_end = series.end_date
        month_diff = (t_date.year - d_end.year) * 12 + (t_date.month - d_end.month)
        aligned = _add_months(d_end, month_diff, eom=series.eom_dates)
        extra_days = (t_date - aligned).days + frac_day
        return (month_diff + extra_days / 30.4375) / series.calendar_months
    return (target - series.t_end) / series.step_size


def _ets_point_forecast(model: _ETSModel, h: float) -> float:
    """Compute point forecast at horizon h steps past the last observation."""
    n = len(model.series.values)
    m = model.seasonality
    if h <= 0.0:
        # In-sample position: interpolate along fitted values
        pos = (n - 1) + h
        pos = max(0.0, min(float(n - 1), pos))
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        if lo == hi:
            return _finite(model.fitted[lo], "FORECAST.ETS overflow")
        frac = pos - lo
        return _finite(model.fitted[lo] + frac * (model.fitted[hi] - model.fitted[lo]), "FORECAST.ETS overflow")

    if m == 0:
        return _finite(model.level + h * model.trend, "FORECAST.ETS overflow")

    # Seasonal additive forecast; linearly interpolate between integer steps if h is fractional
    h_lo = int(math.floor(h))
    h_hi = int(math.ceil(h))

    def _at_step(step_k: int) -> float:
        if step_k <= 0:
            return model.fitted[-1]
        s_idx = (n - 1 + step_k) % m
        return model.level + step_k * model.trend + model.seasonal[s_idx]

    if h_lo == h_hi:
        return _finite(_at_step(h_lo), "FORECAST.ETS overflow")
    frac = h - h_lo
    v_lo = _at_step(h_lo)
    v_hi = _at_step(h_hi)
    return _finite(v_lo + frac * (v_hi - v_lo), "FORECAST.ETS overflow")


def _ets_variance_multiplier(model: _ETSModel, h_int: int) -> float:
    """Closed-form Hyndman ETS(A,A,N)/ETS(A,A,A) multi-step variance multiplier c_h for integer h >= 1."""
    if h_int <= 1:
        return 1.0
    k = h_int - 1
    a = model.alpha
    b = model.alpha * model.beta
    # sum_{j=1}^k (a + b*j)^2
    sum_j = k * (k + 1) / 2.0
    sum_j2 = k * (k + 1) * (2 * k + 1) / 6.0
    c_h = 1.0 + k * a * a + 2.0 * a * b * sum_j + b * b * sum_j2
    if model.seasonality >= 2:
        m = model.seasonality
        g = model.gamma * (1.0 - model.alpha)
        q = k // m
        if q > 0:
            sum_r = q * (q + 1) / 2.0
            c_h += q * (2.0 * g * a + g * g) + 2.0 * g * b * m * sum_r
    return _finite(c_h, "FORECAST.ETS.CONFINT variance overflow")


def _ets_confint(model: _ETSModel, h: float, confidence_level: float) -> float:
    """Compute half-width of the multi-step prediction interval z * sigma_h."""
    if h <= 0.0:
        return 0.0
    try:
        z = norm_inv(0.5 + 0.5 * confidence_level)
    except ValueError as error:
        raise FormulaError("#NUM!", str(error)) from error
    sigma = model.rmse
    if sigma == 0.0:
        return 0.0
    if h <= 1.0:
        c_h = 1.0
    else:
        h_lo = int(math.floor(h))
        h_hi = int(math.ceil(h))
        if h_lo == h_hi:
            c_h = _ets_variance_multiplier(model, h_lo)
        else:
            c_lo = _ets_variance_multiplier(model, h_lo)
            c_hi = _ets_variance_multiplier(model, h_hi)
            c_h = c_lo + (h - h_lo) * (c_hi - c_lo)
    return _finite(z * sigma * math.sqrt(c_h), "FORECAST.ETS.CONFINT overflow")


# ---------------------------------------------------------------------------
# Shared catalog fixtures
# ---------------------------------------------------------------------------

_LINEAR_XY_INPUTS = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 2, "col": 2, "source": "2"},
    {"row": 3, "col": 2, "source": "3"},
    {"row": 4, "col": 2, "source": "4"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 3, "source": "4"},
    {"row": 3, "col": 3, "source": "6"},
    {"row": 4, "col": 3, "source": "8"},
]

_REG_YX_INPUTS = [
    {"row": 1, "col": 2, "source": "3"},
    {"row": 2, "col": 2, "source": "5"},
    {"row": 3, "col": 2, "source": "7"},
    {"row": 4, "col": 2, "source": "9"},
    {"row": 1, "col": 3, "source": "1"},
    {"row": 2, "col": 3, "source": "2"},
    {"row": 3, "col": 3, "source": "3"},
    {"row": 4, "col": 3, "source": "4"},
]

_STEYX_INPUTS = [
    {"row": 1, "col": 2, "source": "2"},
    {"row": 2, "col": 2, "source": "5"},
    {"row": 3, "col": 2, "source": "3"},
    {"row": 4, "col": 2, "source": "6"},
    {"row": 1, "col": 3, "source": "1"},
    {"row": 2, "col": 3, "source": "2"},
    {"row": 3, "col": 3, "source": "2"},
    {"row": 4, "col": 3, "source": "3"},
]

_ETS_SEASONAL_INPUTS = [
    {"row": i + 1, "col": 2, "source": str(v)}
    for i, v in enumerate((10, 20, 30, 15, 10, 20, 30, 15))
] + [
    {"row": i + 1, "col": 3, "source": str(i + 1)}
    for i in range(8)
]

_ETS_LINEAR_INPUTS = [
    {"row": i + 1, "col": 2, "source": str(10 * (i + 1))}
    for i in range(6)
] + [
    {"row": i + 1, "col": 3, "source": str(i + 1)}
    for i in range(6)
]


# ---------------------------------------------------------------------------
# Registered Functions — Correlation, Covariance, Fisher & Linear Regression
# ---------------------------------------------------------------------------

@register_function(
    "CORREL",
    min_args=2,
    max_args=2,
    signature="CORREL(array1, array2)",
    summary="Return the Pearson correlation coefficient between two cell ranges.",
    rules=(
        "Two same-shaped ranges or scalars (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Requires at least two numeric pairs with nonzero "
        "variance in both arrays (#DIV/0! otherwise)."
    ),
    category="Statistical",
    example={"formula": "=CORREL(B1:B4,C1:C4)", "result": 1, "inputs": _LINEAR_XY_INPUTS},
    takes_refs=True,
)
def fn_correl(calc, args, sheet):
    xs, ys = _collect_pairs(calc, args[0], args[1], sheet)
    return pearson_r(xs, ys)


@register_function(
    "COVARIANCE.P",
    min_args=2,
    max_args=2,
    signature="COVARIANCE.P(array1, array2)",
    summary="Return the population covariance of two data sets.",
    rules=(
        "Two same-shaped ranges or scalars (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Divides by n; returns #DIV/0! when no numeric pairs exist."
    ),
    category="Statistical",
    example={"formula": "=COVARIANCE.P(B1:B4,C1:C4)", "result": 2.5, "inputs": _LINEAR_XY_INPUTS},
    takes_refs=True,
    ods_name="COM.MICROSOFT.COVARIANCE.P",
    xlfn="_xlfn.",
)
def fn_covariance_p(calc, args, sheet):
    xs, ys = _collect_pairs(calc, args[0], args[1], sheet)
    return covariance(xs, ys, sample=False)


@register_function(
    "COVARIANCE.S",
    min_args=2,
    max_args=2,
    signature="COVARIANCE.S(array1, array2)",
    summary="Return the sample covariance of two data sets.",
    rules=(
        "Two same-shaped ranges or scalars (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Divides by n - 1; requires at least two numeric pairs (#DIV/0!)."
    ),
    category="Statistical",
    example={
        "formula": "=COVARIANCE.S(B1:B3,C1:C3)",
        "result": 2,
        "inputs": [
            {"row": 1, "col": 2, "source": "1"},
            {"row": 2, "col": 2, "source": "2"},
            {"row": 3, "col": 2, "source": "3"},
            {"row": 1, "col": 3, "source": "2"},
            {"row": 2, "col": 3, "source": "4"},
            {"row": 3, "col": 3, "source": "6"},
        ],
    },
    takes_refs=True,
    ods_name="COM.MICROSOFT.COVARIANCE.S",
    xlfn="_xlfn.",
)
def fn_covariance_s(calc, args, sheet):
    xs, ys = _collect_pairs(calc, args[0], args[1], sheet)
    return covariance(xs, ys, sample=True)


@register_function(
    "FISHER",
    min_args=1,
    max_args=1,
    signature="FISHER(x)",
    summary="Return the Fisher transformation 0.5 * LN((1 + x) / (1 - x)).",
    rules=(
        "One scalar numeric argument strictly between -1 and 1 (#NUM! if x <= -1 or x >= 1; "
        "#VALUE! if non-numeric)."
    ),
    category="Statistical",
    example=("=ROUND(FISHER(0.75),4)", 0.973),
)
def fn_fisher(calc, args, sheet):
    x = to_number(calc.scalar_value(args[0], sheet))
    if x <= -1.0 or x >= 1.0:
        raise FormulaError("#NUM!", "FISHER requires -1 < x < 1")
    return _finite(math.atanh(x), "FISHER overflow")


@register_function(
    "FISHERINV",
    min_args=1,
    max_args=1,
    signature="FISHERINV(y)",
    summary="Return the inverse Fisher transformation tanh(y).",
    rules="One finite scalar numeric argument (#VALUE! if non-numeric).",
    category="Statistical",
    example=("=ROUND(FISHERINV(0.972955),2)", 0.75),
)
def fn_fisherinv(calc, args, sheet):
    y = to_number(calc.scalar_value(args[0], sheet))
    return _finite(math.tanh(y), "FISHERINV overflow")


def _forecast_linear_impl(calc, args, sheet, name: str) -> float:
    x = to_number(calc.scalar_value(args[0], sheet))
    ys, xs = _collect_pairs(calc, args[1], args[2], sheet)
    slope, intercept, _ = linear_regression(ys, xs)
    return _finite(intercept + slope * x, f"{name} overflow")


@register_function(
    "FORECAST",
    min_args=3,
    max_args=3,
    signature="FORECAST(x, known_y's, known_x's)",
    summary="Predict a y-value for a given x using ordinary least squares linear regression.",
    rules=(
        "Scalar numeric x followed by same-shaped known_y's and known_x's (#N/A on shape mismatch). "
        "Requires at least two numeric pairs and nonzero variance in known_x's (#DIV/0! otherwise)."
    ),
    category="Statistical",
    example={"formula": "=FORECAST(5,B1:B4,C1:C4)", "result": 11, "inputs": _REG_YX_INPUTS},
    takes_refs=True,
)
def fn_forecast(calc, args, sheet):
    return _forecast_linear_impl(calc, args, sheet, "FORECAST")


@register_function(
    "FORECAST.LINEAR",
    min_args=3,
    max_args=3,
    signature="FORECAST.LINEAR(x, known_y's, known_x's)",
    summary="Predict a y-value for a given x along a linear regression trend line.",
    rules=(
        "Scalar numeric x followed by same-shaped known_y's and known_x's (#N/A on shape mismatch). "
        "Requires at least two numeric pairs and nonzero variance in known_x's (#DIV/0! otherwise)."
    ),
    category="Statistical",
    example={"formula": "=FORECAST.LINEAR(5,B1:B4,C1:C4)", "result": 11, "inputs": _REG_YX_INPUTS},
    takes_refs=True,
    ods_name="COM.MICROSOFT.FORECAST.LINEAR",
    xlfn="_xlfn.",
)
def fn_forecast_linear(calc, args, sheet):
    return _forecast_linear_impl(calc, args, sheet, "FORECAST.LINEAR")


@register_function(
    "INTERCEPT",
    min_args=2,
    max_args=2,
    signature="INTERCEPT(known_y's, known_x's)",
    summary="Return the y-intercept of the linear regression line through known_y's and known_x's.",
    rules=(
        "Same-shaped known_y's and known_x's (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Requires at least two pairs and nonzero x-variance (#DIV/0!)."
    ),
    category="Statistical",
    example={"formula": "=INTERCEPT(B1:B4,C1:C4)", "result": 1, "inputs": _REG_YX_INPUTS},
    takes_refs=True,
)
def fn_intercept(calc, args, sheet):
    ys, xs = _collect_pairs(calc, args[0], args[1], sheet)
    _, intercept, _ = linear_regression(ys, xs)
    return intercept


@register_function(
    "PEARSON",
    min_args=2,
    max_args=2,
    signature="PEARSON(array1, array2)",
    summary="Return the Pearson product-moment correlation coefficient r.",
    rules=(
        "Two same-shaped ranges or scalars (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Requires at least two numeric pairs with nonzero "
        "variance in both arrays (#DIV/0! otherwise)."
    ),
    category="Statistical",
    example={"formula": "=PEARSON(B1:B4,C1:C4)", "result": 1, "inputs": _LINEAR_XY_INPUTS},
    takes_refs=True,
)
def fn_pearson(calc, args, sheet):
    xs, ys = _collect_pairs(calc, args[0], args[1], sheet)
    return pearson_r(xs, ys)


@register_function(
    "RSQ",
    min_args=2,
    max_args=2,
    signature="RSQ(known_y's, known_x's)",
    summary="Return the square of the Pearson correlation coefficient (R-squared).",
    rules=(
        "Same-shaped known_y's and known_x's (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Requires at least two numeric pairs with nonzero "
        "variance in both arrays (#DIV/0! otherwise)."
    ),
    category="Statistical",
    example={"formula": "=RSQ(B1:B4,C1:C4)", "result": 1, "inputs": _REG_YX_INPUTS},
    takes_refs=True,
)
def fn_rsq(calc, args, sheet):
    ys, xs = _collect_pairs(calc, args[0], args[1], sheet)
    r = pearson_r(xs, ys)
    return _finite(r * r, "RSQ overflow")


@register_function(
    "SLOPE",
    min_args=2,
    max_args=2,
    signature="SLOPE(known_y's, known_x's)",
    summary="Return the slope of the linear regression line through known_y's and known_x's.",
    rules=(
        "Same-shaped known_y's and known_x's (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Requires at least two pairs and nonzero x-variance (#DIV/0!)."
    ),
    category="Statistical",
    example={"formula": "=SLOPE(B1:B4,C1:C4)", "result": 2, "inputs": _REG_YX_INPUTS},
    takes_refs=True,
)
def fn_slope(calc, args, sheet):
    ys, xs = _collect_pairs(calc, args[0], args[1], sheet)
    slope, _, _ = linear_regression(ys, xs)
    return slope


@register_function(
    "STEYX",
    min_args=2,
    max_args=2,
    signature="STEYX(known_y's, known_x's)",
    summary="Return the standard error of the predicted y-value for each x in a regression.",
    rules=(
        "Same-shaped known_y's and known_x's (#N/A on shape mismatch). Skips positions where either side "
        "is blank, Boolean, or text; errors propagate. Requires at least three numeric pairs and nonzero "
        "x-variance (#DIV/0! otherwise)."
    ),
    category="Statistical",
    example={"formula": "=STEYX(B1:B4,C1:C4)", "result": 1, "inputs": _STEYX_INPUTS},
    takes_refs=True,
)
def fn_steyx(calc, args, sheet):
    ys, xs = _collect_pairs(calc, args[0], args[1], sheet)
    if len(xs) < 3:
        raise FormulaError("#DIV/0!", "STEYX requires at least three numeric pairs")
    _, _, steyx = linear_regression(ys, xs)
    if not math.isfinite(steyx):
        raise FormulaError("#DIV/0!", "STEYX requires at least three numeric pairs")
    return steyx


# ---------------------------------------------------------------------------
# Registered Functions — Holt-Winters AAA Exponential Smoothing (FORECAST.ETS*)
# ---------------------------------------------------------------------------

@register_function(
    "FORECAST.ETS",
    min_args=3,
    max_args=6,
    signature="FORECAST.ETS(target_date, values, timeline[, seasonality[, data_completion[, aggregation]]])",
    summary="Predict a future value using Holt-Winters additive exponential triple smoothing (ETS AAA).",
    rules=(
        "Same-shaped 1D values and timeline ranges (#N/A on mismatch) with consistent step spacing "
        "(up to 30% missing steps allowed; #NUM! otherwise). seasonality: 1=auto (default), 0=non-seasonal, "
        "k>=2=fixed period. data_completion: 1=linear interpolation (default), 0=zero fill. "
        "aggregation (for duplicate timestamps): 1=AVERAGE (default), 2=COUNT, 3=COUNTA, 4=MAX, 5=MEDIAN, 6=MIN, 7=SUM."
    ),
    category="Statistical",
    example={"formula": "=ROUND(FORECAST.ETS(9,B1:B8,C1:C8),4)", "result": 10, "inputs": _ETS_SEASONAL_INPUTS},
    takes_refs=True,
    ods_name="COM.MICROSOFT.FORECAST.ETS",
    xlfn="_xlfn.",
)
def fn_forecast_ets(calc, args, sheet):
    target = to_number(calc.scalar_value(args[0], sheet))
    seasonality = _opt_int(calc, args, 3, sheet, 1, minimum=0, maximum=_ETS_MAX_SEASONALITY)
    data_completion = _opt_int(calc, args, 4, sheet, 1, minimum=0, maximum=1)
    aggregation = _opt_int(calc, args, 5, sheet, 1, minimum=1, maximum=7)
    series = _prepare_ets_series(calc, args[1], args[2], sheet, data_completion, aggregation)
    h = _ets_horizon(series, target)
    model = _fit_ets_model(series, seasonality, calc.check)
    return _ets_point_forecast(model, h)


@register_function(
    "FORECAST.ETS.CONFINT",
    min_args=3,
    max_args=7,
    signature=(
        "FORECAST.ETS.CONFINT(target_date, values, timeline"
        "[, confidence_level[, seasonality[, data_completion[, aggregation]]]])"
    ),
    summary="Return the half-width of a confidence interval for a FORECAST.ETS prediction.",
    rules=(
        "confidence_level defaults to 0.95 and must satisfy 0 < confidence_level < 1 (#NUM! otherwise). "
        "Uses the same timeline validation, seasonality detection, data completion, and duplicate aggregation "
        "rules as FORECAST.ETS."
    ),
    category="Statistical",
    example={"formula": "=FORECAST.ETS.CONFINT(7,B1:B6,C1:C6)", "result": 0, "inputs": _ETS_LINEAR_INPUTS},
    takes_refs=True,
    ods_name="COM.MICROSOFT.FORECAST.ETS.CONFINT",
    xlfn="_xlfn.",
)
def fn_forecast_ets_confint(calc, args, sheet):
    target = to_number(calc.scalar_value(args[0], sheet))
    confidence_level = _opt_confidence(calc, args, 3, sheet, 0.95)
    seasonality = _opt_int(calc, args, 4, sheet, 1, minimum=0, maximum=_ETS_MAX_SEASONALITY)
    data_completion = _opt_int(calc, args, 5, sheet, 1, minimum=0, maximum=1)
    aggregation = _opt_int(calc, args, 6, sheet, 1, minimum=1, maximum=7)
    series = _prepare_ets_series(calc, args[1], args[2], sheet, data_completion, aggregation)
    h = _ets_horizon(series, target)
    model = _fit_ets_model(series, seasonality, calc.check)
    return _ets_confint(model, h, confidence_level)


@register_function(
    "FORECAST.ETS.SEASONALITY",
    min_args=2,
    max_args=4,
    signature="FORECAST.ETS.SEASONALITY(values, timeline[, data_completion[, aggregation]])",
    summary="Return the length of the repetitive seasonal pattern detected in a time series.",
    rules=(
        "Same-shaped 1D values and timeline ranges (#N/A on mismatch) with consistent step spacing "
        "(up to 30% missing points). Returns an integer period >= 2 when seasonality is detected, or 0 otherwise."
    ),
    category="Statistical",
    example={"formula": "=FORECAST.ETS.SEASONALITY(B1:B8,C1:C8)", "result": 4, "inputs": _ETS_SEASONAL_INPUTS},
    takes_refs=True,
    ods_name="COM.MICROSOFT.FORECAST.ETS.SEASONALITY",
    xlfn="_xlfn.",
)
def fn_forecast_ets_seasonality(calc, args, sheet):
    data_completion = _opt_int(calc, args, 2, sheet, 1, minimum=0, maximum=1)
    aggregation = _opt_int(calc, args, 3, sheet, 1, minimum=1, maximum=7)
    series = _prepare_ets_series(calc, args[0], args[1], sheet, data_completion, aggregation)
    return _detect_seasonality(series.values, calc.check)


@register_function(
    "FORECAST.ETS.STAT",
    min_args=3,
    max_args=6,
    signature="FORECAST.ETS.STAT(values, timeline, statistic_type[, seasonality[, data_completion[, aggregation]]])",
    summary="Return a statistical diagnostic value for an ETS exponential smoothing model.",
    rules=(
        "statistic_type is an integer 1–8 (#NUM! outside): 1=alpha, 2=beta, 3=gamma, 4=MASE, "
        "5=SMAPE, 6=MAE, 7=RMSE, 8=step_size. Uses the same timeline, seasonality, data completion, "
        "and aggregation rules as FORECAST.ETS."
    ),
    category="Statistical",
    example={"formula": "=FORECAST.ETS.STAT(B1:B6,C1:C6,8)", "result": 1, "inputs": _ETS_LINEAR_INPUTS},
    takes_refs=True,
    ods_name="COM.MICROSOFT.FORECAST.ETS.STAT",
    xlfn="_xlfn.",
)
def fn_forecast_ets_stat(calc, args, sheet):
    stat_type = to_int_trunc(calc.scalar_value(args[2], sheet), minimum=1, maximum=8)
    seasonality = _opt_int(calc, args, 3, sheet, 1, minimum=0, maximum=_ETS_MAX_SEASONALITY)
    data_completion = _opt_int(calc, args, 4, sheet, 1, minimum=0, maximum=1)
    aggregation = _opt_int(calc, args, 5, sheet, 1, minimum=1, maximum=7)
    series = _prepare_ets_series(calc, args[0], args[1], sheet, data_completion, aggregation)
    if stat_type == 8:
        return _finite(series.step_size, "Step size overflow")
    model = _fit_ets_model(series, seasonality, calc.check)
    if stat_type == 1:
        return _finite(model.alpha)
    if stat_type == 2:
        return _finite(model.beta)
    if stat_type == 3:
        return _finite(model.gamma)
    if stat_type == 4:
        if not math.isfinite(model.mase):
            raise FormulaError("#DIV/0!", "MASE is undefined when naive scaling denominator is zero")
        return _finite(model.mase)
    if stat_type == 5:
        return _finite(model.smape)
    if stat_type == 6:
        return _finite(model.mae)
    return _finite(model.rmse)
