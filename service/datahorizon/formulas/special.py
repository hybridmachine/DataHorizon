# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python stdlib special mathematical functions and probability distributions.

Provides Gamma/Log-Gamma, regularized incomplete Gamma and Beta functions and
their inverses, Normal, Student's t, Chi-Square, F, Binomial, Poisson,
Hypergeometric, Negative Binomial, Weibull, Exponential, and Lognormal
distributions without third-party dependencies.

All iterative routines accept an optional ``check`` callback (e.g.
``calc.check``) to enforce evaluation time/work budgets and bound iteration
counts. Domain violations, non-finite inputs, overflows, and non-convergence
raise ``ValueError``.
"""

import math
from typing import Callable

CheckFn = Callable[[], None] | None

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SQRT_2 = math.sqrt(2.0)
_SQRT_2PI = math.sqrt(2.0 * math.pi)
_INV_SQRT_2PI = 1.0 / _SQRT_2PI
_LOG_2PI = math.log(2.0 * math.pi)
_HALF_LOG_2PI = 0.5 * _LOG_2PI
_LOG_PI = math.log(math.pi)
_TINY = 1e-300
_MAX_SERIES_ITER = 20000
_MAX_ROOT_ITER = 200

# Lanczos approximation (g = 7, n = 9) — double-precision Godfrey coefficients
_LANCZOS_G = 7.0
_LANCZOS_P = (
    0.99999999999980993227684700473478,
    676.520368121885098567009190444019,
    -1259.13921672240287047156078755283,
    771.3234287776530788486528258894,
    -176.61502916214059906584551354,
    12.507343278686904814458936853,
    -0.13857109526572011689554707,
    9.984369578019570859563e-6,
    1.50563273514931155834e-7,
)

# Exact factorials for small integers (exact in IEEE-754 float64 for n <= 22)
_SMALL_FACTORIALS = tuple(float(math.factorial(k)) for k in range(23))

# Stirling residual B_{2k} / (2k * (2k - 1)) for z >= 10 (Horner order, high -> low)
_STIRLING_COEFFS = (
    -3617.0 / 122400.0,
    1.0 / 156.0,
    -691.0 / 360360.0,
    1.0 / 1188.0,
    -1.0 / 1680.0,
    1.0 / 1260.0,
    -1.0 / 360.0,
    1.0 / 12.0,
)

# Temme uniform asymptotic expansion coefficients c_0..c_3(eta) for reg_gamma_p/q
# at large a >= 10000 and |eta| < 0.2 (Horner order: highest power of eta first)
_TEMME_C0 = (
    -281.0 / 151559100.0,
    -571.0 / 261273600.0,
    1.0 / 25515.0,
    -139.0 / 777600.0,
    1.0 / 2835.0,
    1.0 / 864.0,
    -2.0 / 135.0,
    1.0 / 12.0,
    -1.0 / 3.0,
)
_TEMME_C1 = (
    -2743.0 / 151559100.0,
    -1.0 / 2488320.0,
    1.0 / 4860.0,
    -77.0 / 77760.0,
    1.0 / 378.0,
    -1.0 / 288.0,
    -1.0 / 540.0,
)
_TEMME_C2 = (
    -1219.0 / 95528160.0,
    5531.0 / 104509440.0,
    -6199.0 / 57736800.0,
    1.0 / 497664.0,
    1.0 / 1296.0,
    -139.0 / 51840.0,
    25.0 / 6048.0,
)
_TEMME_C3 = (
    9363197.0 / 794412178560.0,
    -19321.0 / 80621568000.0,
    -20639.0 / 272937600.0,
    41969.0 / 156764160.0,
    -54179.0 / 115473600.0,
    571.0 / 2488320.0,
    101.0 / 155520.0,
)

# Peter J. Acklam rational minimax coefficients for norm_inv
_ACKLAM_A = (
    -3.969683028665376e01,
    2.209460984245205e02,
    -2.759285104469687e02,
    1.383577518672690e02,
    -3.066479806614716e01,
    2.506628277459239e00,
)
_ACKLAM_B = (
    -5.447609879822406e01,
    1.615858368580409e02,
    -1.556989798598866e02,
    6.680131188771972e01,
    -1.328068155288572e01,
)
_ACKLAM_C = (
    -7.784894002430293e-03,
    -3.223964580411365e-01,
    -2.400758277161838e00,
    -2.549732539343734e00,
    4.374664141464968e00,
    2.938163982698783e00,
)
_ACKLAM_D = (
    7.784695709041462e-03,
    3.224671290700398e-01,
    2.445134137142996e00,
    3.754408661907416e00,
)
_ACKLAM_P_LOW = 0.02425


# ---------------------------------------------------------------------------
# Internal numerical primitives
# ---------------------------------------------------------------------------

def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


def _check_finite(value: float, name: str = "value") -> float:
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite")
    return val


def _horner(coeffs: tuple[float, ...], x: float) -> float:
    acc = 0.0
    for c in coeffs:
        acc = acc * x + c
    return acc


def _stirling_err(z: float) -> float:
    """Stirling residual ln(Gamma(z)) - ((z - 0.5)*ln(z) - z + 0.5*ln(2*pi)) for z >= 10."""
    inv_z = 1.0 / z
    inv_z2 = inv_z * inv_z
    return inv_z * _horner(_STIRLING_COEFFS, inv_z2)


def _log1pmx(u: float) -> float:
    """Compute ln(1 + u) - u accurately for u > -1 without cancellation near 0."""
    if abs(u) < 0.25:
        total = 0.0
        power = 1.0
        for k in range(26):
            term = power / (k + 2)
            total += term
            if abs(term) <= abs(total) * 1e-17:
                break
            power *= -u
        return -(u * u) * total
    return math.log1p(u) - u


def _safe_exp(log_val: float) -> float:
    if log_val < -745.1332191019412:
        return 0.0
    if log_val > 709.782712893384:
        raise ValueError("Numeric overflow in exp")
    return math.exp(log_val)


def _clamp01(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def _log_gamma_prefactor(a: float, x: float) -> float:
    """Compute a*ln(x) - x - lgamma(a) without cancellation for large a."""
    if a >= 10.0:
        u = (x - a) / a
        return a * _log1pmx(u) + 0.5 * math.log(a / (2.0 * math.pi)) - _stirling_err(a)
    return a * math.log(x) - x - lgamma(a)


def _log_beta_term(x: float, y: float, a: float, b: float) -> float:
    """Compute a*ln(x) + b*ln(y) - ln(B(a, b)) accurately where x + y == 1."""
    if a >= 10.0 and b >= 10.0:
        ua = (x * b - y * a) / a
        ub = (y * a - x * b) / b
        return (
            a * _log1pmx(ua)
            + b * _log1pmx(ub)
            + 0.5 * math.log((a * b) / (2.0 * math.pi * (a + b)))
            + _stirling_err(a + b)
            - _stirling_err(a)
            - _stirling_err(b)
        )
    if a >= 10.0:
        # b < 10, a >= 10: avoid cancellation in lgamma(a+b) - lgamma(a) + a*ln(1-y)
        ba = b / a
        return (
            a * _log1pmx(ba)
            - 0.5 * math.log1p(ba)
            + a * _log1pmx(-y)
            - a * y
            + b * math.log((a + b) * y)
            - lgamma(b)
            + _stirling_err(a + b)
            - _stirling_err(a)
        )
    if b >= 10.0:
        ab = a / b
        return (
            b * _log1pmx(ab)
            - 0.5 * math.log1p(ab)
            + b * _log1pmx(-x)
            - b * x
            + a * math.log((a + b) * x)
            - lgamma(a)
            + _stirling_err(a + b)
            - _stirling_err(b)
        )
    log_x = math.log1p(-y) if y < 0.5 else math.log(x)
    log_y = math.log1p(-x) if x < 0.5 else math.log(y)
    return a * log_x + b * log_y + lgamma(a + b) - lgamma(a) - lgamma(b)


def _log_comb(n: int, k: int) -> float:
    """Compute ln(C(n, k)) accurately without overflow for large n."""
    if k < 0 or k > n:
        raise ValueError("Binomial coefficient index out of range")
    if k == 0 or k == n:
        return 0.0
    if k == 1 or k == n - 1:
        return math.log(n)
    m = n - k
    if k >= 10 and m >= 10:
        # ln(n! / (k! * m!)) via Stirling residual
        return (
            (n + 0.5) * math.log(n)
            - (k + 0.5) * math.log(k)
            - (m + 0.5) * math.log(m)
            - _HALF_LOG_2PI
            + _stirling_err(float(n))
            - _stirling_err(float(k))
            - _stirling_err(float(m))
        )
    return lgamma(float(n + 1)) - lgamma(float(k + 1)) - lgamma(float(m + 1))


# ---------------------------------------------------------------------------
# Gamma and Log-Gamma
# ---------------------------------------------------------------------------

def _lgamma_pos(x: float) -> float:
    """Lanczos ln(Gamma(x)) for x >= 0.5."""
    if x == 1.0 or x == 2.0:
        return 0.0
    if x >= 10.0:
        val = (x - 0.5) * math.log(x) - x + _HALF_LOG_2PI + _stirling_err(x)
        if not math.isfinite(val):
            raise ValueError("lgamma overflow")
        return val
    z = x - 1.0
    acc = _LANCZOS_P[0]
    for i in range(1, len(_LANCZOS_P)):
        acc += _LANCZOS_P[i] / (z + i)
    t = z + _LANCZOS_G + 0.5
    val = _HALF_LOG_2PI + (z + 0.5) * math.log(t) - t + math.log(acc)
    if not math.isfinite(val):
        raise ValueError("lgamma overflow")
    return _clean_zero(val)


def lgamma(x: float) -> float:
    """Return ln(|Gamma(x)|) using Lanczos + reflection for x < 0.5.

    Raises ValueError at non-positive integers or on overflow/non-finite input.
    """
    x = _check_finite(x, "x")
    if x <= 0.0 and x == math.floor(x):
        raise ValueError("lgamma is undefined at non-positive integers")
    if x >= 0.5:
        return _lgamma_pos(x)
    # Euler reflection: Gamma(x) * Gamma(1 - x) = pi / sin(pi * x)
    r = x - math.floor(x)
    if r > 0.5:
        r = 1.0 - r
    sin_term = math.sin(math.pi * r)
    val = _LOG_PI - math.log(sin_term) - _lgamma_pos(1.0 - x)
    if not math.isfinite(val):
        raise ValueError("lgamma overflow")
    return _clean_zero(val)


def _gamma_pos(x: float) -> float:
    """Gamma(x) for x >= 0.5 using exact small factorials and Lanczos."""
    if x == math.floor(x) and 1.0 <= x <= 23.0:
        return _SMALL_FACTORIALS[int(x) - 1]
    if x > 171.6243769563027:
        raise ValueError("gamma overflow")
    z = x - 1.0
    acc = _LANCZOS_P[0]
    for i in range(1, len(_LANCZOS_P)):
        acc += _LANCZOS_P[i] / (z + i)
    t = z + _LANCZOS_G + 0.5
    # Split exponent to avoid intermediate overflow for 140 < x <= 171.624
    if x <= 140.0:
        val = _SQRT_2PI * (t ** (z + 0.5)) * math.exp(-t) * acc
    else:
        half = (x / math.e) ** (0.5 * x)
        val = (half * math.sqrt(2.0 * math.pi / x)) * half * math.exp(_stirling_err(x))
    if not math.isfinite(val):
        raise ValueError("gamma overflow")
    return _clean_zero(val)


def gamma(x: float) -> float:
    """Return Gamma(x) using Lanczos + reflection for x < 0.5.

    Raises ValueError at non-positive integers or on overflow/non-finite input.
    """
    x = _check_finite(x, "x")
    if x <= 0.0 and x == math.floor(x):
        raise ValueError("gamma is undefined at non-positive integers")
    if x >= 0.5:
        return _gamma_pos(x)
    n = math.floor(x)
    r = x - n
    sin_val = math.sin(math.pi * (r if r <= 0.5 else 1.0 - r))
    sign = -1.0 if (n & 1) else 1.0
    one_minus_x = 1.0 - x
    if one_minus_x <= 170.0:
        val = sign * math.pi / (sin_val * _gamma_pos(one_minus_x))
        if not math.isfinite(val):
            raise ValueError("gamma overflow")
        return _clean_zero(val)
    log_abs = _LOG_PI - math.log(sin_val) - _lgamma_pos(one_minus_x)
    if log_abs > 709.782712893384:
        raise ValueError("gamma overflow")
    if log_abs < -745.1332191019412:
        return 0.0
    return _clean_zero(sign * math.exp(log_abs))


# ---------------------------------------------------------------------------
# Regularized Incomplete Gamma P(a, x), Q(a, x), and inverses
# ---------------------------------------------------------------------------

def _reg_gamma_temme(a: float, x: float) -> tuple[float, float]:
    """Temme uniform asymptotic expansion of (P(a, x), Q(a, x)) for a >= 10000, |eta| < 0.2."""
    mu = (x - a) / a
    val2 = -2.0 * _log1pmx(mu)
    eta = math.copysign(math.sqrt(max(0.0, val2)), mu)
    inv_a = 1.0 / a
    s = (
        _horner(_TEMME_C0, eta)
        + inv_a
        * (
            _horner(_TEMME_C1, eta)
            + inv_a * (_horner(_TEMME_C2, eta) + inv_a * _horner(_TEMME_C3, eta))
        )
    )
    corr = math.exp(-0.5 * a * eta * eta) / math.sqrt(2.0 * math.pi * a) * s
    z = eta * math.sqrt(0.5 * a)
    if eta <= 0.0:
        p = _clamp01(0.5 * math.erfc(-z) - corr)
        return p, _clamp01(1.0 - p)
    q = _clamp01(0.5 * math.erfc(z) + corr)
    return _clamp01(1.0 - q), q


def _reg_gamma_series(a: float, x: float, check: CheckFn = None) -> float:
    """Lower regularized incomplete gamma P(a, x) via power series (x < a + 1)."""
    log_pre = _log_gamma_prefactor(a, x)
    ap = a
    term = 1.0 / a
    total = term
    for i in range(1, _MAX_SERIES_ITER + 1):
        if check is not None and (i & 63) == 0:
            check()
        ap += 1.0
        term *= x / ap
        total += term
        if abs(term) <= abs(total) * 1e-16:
            break
    else:
        raise ValueError("reg_gamma series failed to converge")
    return _clamp01(_safe_exp(log_pre + math.log(total)))


def _reg_gamma_cf(a: float, x: float, check: CheckFn = None) -> float:
    """Upper regularized incomplete gamma Q(a, x) via modified Lentz CF (x >= a + 1)."""
    log_pre = _log_gamma_prefactor(a, x)
    b = x + 1.0 - a
    c = 1.0 / _TINY
    d = 1.0 / (b if abs(b) >= _TINY else _TINY)
    h = d
    for i in range(1, _MAX_SERIES_ITER + 1):
        if check is not None and (i & 63) == 0:
            check()
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < _TINY:
            d = _TINY
        c = b + an / c
        if abs(c) < _TINY:
            c = _TINY
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= 1e-15:
            break
    else:
        raise ValueError("reg_gamma continued fraction failed to converge")
    if h <= 0.0:
        return 0.0
    return _clamp01(_safe_exp(log_pre + math.log(h)))


def _reg_gamma_pair(a: float, x: float, check: CheckFn = None) -> tuple[float, float]:
    a = _check_finite(a, "a")
    x = _check_finite(x, "x")
    if a <= 0.0:
        raise ValueError("a must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    if x == 0.0:
        return 0.0, 1.0
    if a == 1.0:
        if x < 0.7:
            p = -math.expm1(-x)
            return _clamp01(p), _clamp01(1.0 - p)
        q = _safe_exp(-x)
        return _clamp01(1.0 - q), _clamp01(q)
    if a >= 10000.0 and 0.82 * a < x < 1.22 * a:
        return _reg_gamma_temme(a, x)
    if x < a + 1.0:
        p = _reg_gamma_series(a, x, check)
        return p, _clamp01(1.0 - p)
    q = _reg_gamma_cf(a, x, check)
    return _clamp01(1.0 - q), q


def reg_gamma_p(a: float, x: float, check: CheckFn = None) -> float:
    """Lower regularized incomplete gamma function P(a, x)."""
    return _reg_gamma_pair(a, x, check)[0]


def reg_gamma_q(a: float, x: float, check: CheckFn = None) -> float:
    """Upper regularized incomplete gamma function Q(a, x) = 1 - P(a, x)."""
    return _reg_gamma_pair(a, x, check)[1]


def _gamma_std_pdf(a: float, x: float) -> float:
    """Standard Gamma(a, 1) density x^(a-1) * exp(-x) / Gamma(a) for x > 0."""
    return _safe_exp(_log_gamma_prefactor(a, x) - math.log(x))


def _reg_gamma_inv_pq(a: float, p: float, q: float, check: CheckFn = None) -> float:
    """Solve P(a, x) = p (and Q(a, x) = q = 1 - p) for x >= 0."""
    a = _check_finite(a, "a")
    p = _check_finite(p, "p")
    q = _check_finite(q, "q")
    if a <= 0.0:
        raise ValueError("a must be positive")
    if p < 0.0 or q < 0.0 or p > 1.0 or q > 1.0:
        raise ValueError("Probability must be in [0, 1]")
    if p == 0.0:
        return 0.0
    if q == 0.0:
        raise ValueError("Inverse incomplete gamma diverges at p=1")
    if a == 1.0:
        return -math.log1p(-p) if p <= 0.5 else -math.log(q)

    use_lower = p <= 0.5
    target = p if use_lower else q

    # Initial guess
    if a > 1.0:
        z = norm_inv(p) if use_lower else -norm_inv(q)
        t = 1.0 - 1.0 / (9.0 * a) + z / (3.0 * math.sqrt(a))
        if t > 0.0:
            x = a * t * t * t
        else:
            x = _safe_exp((math.log(p) + math.log(a) + lgamma(a)) / a)
    else:
        threshold = 1.0 - a * (0.253 + a * 0.12)
        if p < threshold:
            x = _safe_exp((math.log(p) + lgamma(a + 1.0)) / a)
        else:
            denom = max(1e-16, 1.0 - threshold)
            x = max(1e-15, 1.0 - math.log(q / denom))

    if x <= 0.0 or not math.isfinite(x):
        x = max(1e-300, a)

    lo = 0.0
    hi = math.inf
    am1 = a - 1.0

    for _ in range(_MAX_ROOT_ITER):
        if check is not None:
            check()
        if use_lower:
            val = reg_gamma_p(a, x, check)
            err = val - p
        else:
            val = reg_gamma_q(a, x, check)
            err = q - val  # monotonically increasing in x

        if err == 0.0:
            return _clean_zero(x)
        if err < 0.0:
            if x > lo:
                lo = x
        else:
            if x < hi:
                hi = x

        if abs(err) <= 1e-14 * target:
            return _clean_zero(x)

        pdf = _gamma_std_pdf(a, x)
        step_ok = False
        x_new = x
        if pdf > 0.0 and math.isfinite(pdf):
            r = err / pdf
            h = am1 / x - 1.0
            denom = 1.0 - 0.5 * r * h
            dx = (r / denom) if (0.5 < denom < 1.5) else r
            if math.isfinite(dx) and abs(dx) <= 1e-13 * max(abs(x), 1e-300):
                return _clean_zero(x - dx)
            cand = x - dx
            if cand > lo and cand < hi and math.isfinite(cand):
                x_new = cand
                step_ok = True

        if not step_ok:
            if math.isfinite(hi):
                if lo > 0.0 and hi / lo > 100.0:
                    x_new = math.sqrt(lo * hi)
                else:
                    x_new = 0.5 * (lo + hi)
            else:
                # Expand upper bound monotonically
                x_new = max(x * 2.0, a + 2.0 * math.sqrt(a) + 1.0)

        if math.isfinite(hi) and (hi - lo) <= 1e-14 * max(abs(hi), 1e-300):
            return _clean_zero(x_new)
        if x_new == x:
            return _clean_zero(x)
        x = x_new

    raise ValueError("reg_gamma_p_inv failed to converge")


def reg_gamma_p_inv(a: float, p: float, check: CheckFn = None) -> float:
    """Inverse of lower regularized incomplete gamma: solve P(a, x) = p."""
    p = _check_finite(p, "p")
    if p < 0.0 or p >= 1.0:
        raise ValueError("p must be in [0, 1)")
    return _reg_gamma_inv_pq(a, p, 1.0 - p, check)


def _reg_gamma_q_inv(a: float, q: float, check: CheckFn = None) -> float:
    """Inverse of upper regularized incomplete gamma: solve Q(a, x) = q."""
    q = _check_finite(q, "q")
    if q <= 0.0 or q > 1.0:
        raise ValueError("q must be in (0, 1]")
    return _reg_gamma_inv_pq(a, 1.0 - q, q, check)


# ---------------------------------------------------------------------------
# Regularized Incomplete Beta I_x(a, b) and inverse
# ---------------------------------------------------------------------------

def _betacf(a: float, b: float, x: float, y: float, check: CheckFn = None) -> float:
    """Modified Lentz continued fraction for I_x(a, b) where y = 1 - x."""
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    # 1 - (a + b) * x / (a + 1) == ((1 - b) + (a + b) * y) / (a + 1), avoiding x ~ 1 cancellation
    d = ((1.0 - b) + qab * y) / qap
    if abs(d) < _TINY:
        d = _TINY
    d = 1.0 / d
    h = d
    for m in range(1, _MAX_SERIES_ITER + 1):
        if check is not None and (m & 63) == 0:
            check()
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < _TINY:
            d = _TINY
        c = 1.0 + aa / c
        if abs(c) < _TINY:
            c = _TINY
        d = 1.0 / d
        h *= d * c

        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < _TINY:
            d = _TINY
        c = 1.0 + aa / c
        if abs(c) < _TINY:
            c = _TINY
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= 1e-15:
            return h
    raise ValueError("reg_beta_i continued fraction failed to converge")


def _reg_beta_i_xy(x: float, y: float, a: float, b: float, check: CheckFn = None) -> float:
    """Evaluate I_x(a, b) given both x and y = 1 - x accurately."""
    if x <= 0.0:
        return 0.0
    if y <= 0.0:
        return 1.0
    if a == 1.0:
        return _clamp01(-math.expm1(b * (math.log1p(-x) if x < 0.5 else math.log(y))))
    if b == 1.0:
        return _clamp01(_safe_exp(a * (math.log1p(-y) if y < 0.5 else math.log(x))))

    # Symmetry threshold: x > (a + 1) / (a + b + 2)  <=>  (a + b + 2) * y < b + 1
    if (a + b + 2.0) * y < (b + 1.0):
        log_pre = _log_beta_term(y, x, b, a) - math.log(b)
        cf = _betacf(b, a, y, x, check)
        if cf <= 0.0:
            return 1.0
        comp = _safe_exp(log_pre + math.log(cf))
        return _clamp01(1.0 - comp)

    log_pre = _log_beta_term(x, y, a, b) - math.log(a)
    cf = _betacf(a, b, x, y, check)
    if cf <= 0.0:
        return 0.0
    return _clamp01(_safe_exp(log_pre + math.log(cf)))


def reg_beta_i(x: float, a: float, b: float, check: CheckFn = None) -> float:
    """Regularized incomplete beta function I_x(a, b)."""
    x = _check_finite(x, "x")
    a = _check_finite(a, "a")
    b = _check_finite(b, "b")
    if a <= 0.0 or b <= 0.0:
        raise ValueError("Beta shape parameters a and b must be positive")
    if x < 0.0 or x > 1.0:
        raise ValueError("x must be in [0, 1]")
    return _reg_beta_i_xy(x, 1.0 - x, a, b, check)


def _beta_pdf(x: float, y: float, a: float, b: float) -> float:
    """Beta(a, b) density x^(a-1) * y^(b-1) / B(a, b) where y = 1 - x."""
    return _safe_exp(_log_beta_term(x, y, a, b) - math.log(x) - math.log(y))


def _reg_beta_i_inv_lower(p: float, a: float, b: float, check: CheckFn = None) -> float:
    """Solve I_x(a, b) = p for 0 < p <= 0.5."""
    if a == 1.0:
        return _clamp01(-math.expm1(math.log1p(-p) / b))
    if b == 1.0:
        return _clamp01(_safe_exp(math.log(p) / a))
    if a == 0.5 and b == 0.5:
        s = math.sin(0.5 * math.pi * p)
        return s * s

    q = 1.0 - p
    # Initial guess (AS 109 / Numerical Recipes / Cran-Martin-Thomas)
    if a >= 1.0 and b >= 1.0:
        z = norm_inv(p)
        al = (z * z - 3.0) / 6.0
        inv_2a = 1.0 / (2.0 * a - 1.0)
        inv_2b = 1.0 / (2.0 * b - 1.0)
        h = 2.0 / (inv_2a + inv_2b)
        w = (z * math.sqrt(al + h) / h) - (inv_2b - inv_2a) * (
            al + 5.0 / 6.0 - 2.0 / (3.0 * h)
        )
        exp_2w = _safe_exp(2.0 * w) if 2.0 * w < 700.0 else math.inf
        if math.isfinite(exp_2w):
            x = a / (a + b * exp_2w)
        else:
            x = _safe_exp((math.log(p) + math.log(a) + lgamma(a) + lgamma(b) - lgamma(a + b)) / a)
    else:
        lna = math.log(a / (a + b))
        lnb = math.log(b / (a + b))
        t = _safe_exp(a * lna) / a
        u = _safe_exp(b * lnb) / b
        w = t + u
        if p < t / w:
            x = _safe_exp((math.log(p) + math.log(a * w)) / a)
        else:
            x = 1.0 - _safe_exp((math.log(q) + math.log(b * w)) / b)

    if x <= 0.0 or not math.isfinite(x):
        x = min(0.5, max(1e-300, a / (a + b)))
    elif x >= 1.0:
        x = 1.0 - 1e-16

    lo = 0.0
    hi = 1.0
    am1 = a - 1.0
    bm1 = b - 1.0

    for _ in range(_MAX_ROOT_ITER):
        if check is not None:
            check()
        y = 1.0 - x
        val = _reg_beta_i_xy(x, y, a, b, check)
        err = val - p
        if err == 0.0:
            return x
        if err < 0.0:
            if x > lo:
                lo = x
        else:
            if x < hi:
                hi = x

        if abs(err) <= 1e-14 * p:
            return x

        pdf = _beta_pdf(x, y, a, b)
        step_ok = False
        x_new = x
        if pdf > 0.0 and math.isfinite(pdf):
            r = err / pdf
            h_curv = am1 / x - bm1 / y
            denom = 1.0 - 0.5 * r * h_curv
            dx = (r / denom) if (0.5 < denom < 1.5) else r
            if math.isfinite(dx) and abs(dx) <= 1e-13 * max(abs(x), 1e-300):
                return x - dx
            cand = x - dx
            if cand > lo and cand < hi and math.isfinite(cand):
                x_new = cand
                step_ok = True

        if not step_ok:
            if lo > 0.0 and hi / lo > 100.0:
                x_new = math.sqrt(lo * hi)
            else:
                x_new = 0.5 * (lo + hi)

        if (hi - lo) <= 1e-14 * max(hi, 1e-300):
            return x_new
        if x_new == x:
            return x
        x = x_new

    raise ValueError("reg_beta_i_inv failed to converge")


def reg_beta_i_inv(p: float, a: float, b: float, check: CheckFn = None) -> float:
    """Inverse of regularized incomplete beta: solve I_x(a, b) = p."""
    p = _check_finite(p, "p")
    a = _check_finite(a, "a")
    b = _check_finite(b, "b")
    if a <= 0.0 or b <= 0.0:
        raise ValueError("Beta shape parameters a and b must be positive")
    if p < 0.0 or p > 1.0:
        raise ValueError("p must be in [0, 1]")
    if p == 0.0:
        return 0.0
    if p == 1.0:
        return 1.0
    if p <= 0.5:
        return _reg_beta_i_inv_lower(p, a, b, check)
    # Exact symmetry: 1 - p is exact in float64 for p >= 0.5 (Sterbenz's lemma)
    return 1.0 - _reg_beta_i_inv_lower(1.0 - p, b, a, check)


# ---------------------------------------------------------------------------
# Standard Normal Distribution
# ---------------------------------------------------------------------------

def norm_pdf(z: float) -> float:
    """Standard normal probability density function phi(z)."""
    z = _check_finite(z, "z")
    return _clean_zero(_INV_SQRT_2PI * _safe_exp(-0.5 * z * z))


def norm_cdf(z: float) -> float:
    """Standard normal cumulative distribution function Phi(z)."""
    z = _check_finite(z, "z")
    return _clean_zero(0.5 * math.erfc(-z / _SQRT_2))


def _norm_inv_lower(p: float) -> float:
    """Acklam rational approximation + 2 Halley steps for 0 < p <= 0.5."""
    if p == 0.5:
        return 0.0
    if p < _ACKLAM_P_LOW:
        q = math.sqrt(-2.0 * math.log(p))
        x = _horner(_ACKLAM_C, q) / (_horner(_ACKLAM_D, q) * q + 1.0)
    else:
        q = p - 0.5
        r = q * q
        x = _horner(_ACKLAM_A, r) * q / (_horner(_ACKLAM_B, r) * r + 1.0)

    # 2 Halley steps refine ~1e-9 -> ~1e-15..1e-16
    for _ in range(2):
        err = 0.5 * math.erfc(-x / _SQRT_2) - p
        pdf = _INV_SQRT_2PI * math.exp(-0.5 * x * x)
        if pdf == 0.0:
            break
        u = err / pdf
        x -= u / (1.0 + 0.5 * x * u)
    return _clean_zero(x)


def norm_inv(p: float) -> float:
    """Inverse standard normal CDF Phi^-1(p) for 0 < p < 1."""
    p = _check_finite(p, "p")
    if p <= 0.0 or p >= 1.0:
        raise ValueError("p must be strictly between 0 and 1")
    if p <= 0.5:
        return _norm_inv_lower(p)
    return _clean_zero(-_norm_inv_lower(1.0 - p))


# ---------------------------------------------------------------------------
# Student's t Distribution
# ---------------------------------------------------------------------------

def t_pdf(t: float, df: float) -> float:
    """Student's t probability density function for finite t and df > 0."""
    t = _check_finite(t, "t")
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    u = (t * t) / df
    if df >= 20.0:
        inv_df = 1.0 / df
        log_const = (
            0.5 * df * _log1pmx(inv_df)
            - _HALF_LOG_2PI
            + _stirling_err(0.5 * (df + 1.0))
            - _stirling_err(0.5 * df)
        )
        log_kernel = -0.5 * t * t - 0.5 * df * _log1pmx(u) - 0.5 * math.log1p(u)
        return _clean_zero(_safe_exp(log_const + log_kernel))
    log_const = lgamma(0.5 * (df + 1.0)) - lgamma(0.5 * df) - 0.5 * math.log(df * math.pi)
    log_kernel = -0.5 * (df + 1.0) * math.log1p(u)
    return _clean_zero(_safe_exp(log_const + log_kernel))


def t_cdf(t: float, df: float, check: CheckFn = None) -> float:
    """Student's t cumulative distribution function P(T <= t)."""
    t = _check_finite(t, "t")
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    if t == 0.0:
        return 0.5
    # Exact closed forms for df = 1 (Cauchy) and df = 2
    if df == 1.0:
        if t < -1.0:
            return math.atan(-1.0 / t) / math.pi
        if t > 1.0:
            return 1.0 - math.atan(1.0 / t) / math.pi
        return 0.5 + math.atan(t) / math.pi
    if df == 2.0:
        s = math.hypot(t, _SQRT_2)
        if t < 0.0:
            return 1.0 / (s * (s - t))
        return 1.0 - 1.0 / (s * (s + t))
    # Large df normal limit (3-term Edgeworth asymptotic, error O(df^-4) for df >= 1e5)
    if df >= 1e5 and (t * t) / df < 1e-2:
        t2 = t * t
        inv_df = 1.0 / df
        a1 = (t2 + 1.0) / 4.0
        a2 = (((3.0 * t2 - 7.0) * t2 - 5.0) * t2 - 3.0) / 96.0
        a3 = (((((t2 - 11.0) * t2 + 14.0) * t2 + 6.0) * t2 - 3.0) * t2 - 15.0) / 384.0
        corr = norm_pdf(t) * t * inv_df * (a1 + inv_df * (a2 + inv_df * a3))
        return _clamp01(norm_cdf(t) - corr)

    t2 = t * t
    if math.isinf(t2):
        return 0.0 if t < 0.0 else 1.0
    denom = df + t2
    x = df / denom
    y = t2 / denom
    half_two_tail = 0.5 * _reg_beta_i_xy(x, y, 0.5 * df, 0.5, check)
    if t < 0.0:
        return _clamp01(half_two_tail)
    return _clamp01(1.0 - half_two_tail)


def t_inv(p: float, df: float, check: CheckFn = None) -> float:
    """Inverse Student's t CDF for 0 < p < 1 and df > 0."""
    p = _check_finite(p, "p")
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    if p <= 0.0 or p >= 1.0:
        raise ValueError("p must be strictly between 0 and 1")
    if p == 0.5:
        return 0.0
    if p > 0.5:
        return _clean_zero(-t_inv(1.0 - p, df, check))

    # Now 0 < p < 0.5, so result t < 0
    if df == 1.0:
        return -1.0 / math.tan(math.pi * p)
    if df == 2.0:
        return (2.0 * p - 1.0) / math.sqrt(2.0 * p * (1.0 - p))

    # Large df Hill / Cornish-Fisher expansion (exact to < 1e-16 for df >= 1e6)
    if df >= 1e6:
        z = norm_inv(p)
        z2 = z * z
        g1 = (z2 + 1.0) * z / 4.0
        g2 = ((5.0 * z2 + 16.0) * z2 + 3.0) * z / 96.0
        g3 = (((3.0 * z2 + 19.0) * z2 + 17.0) * z2 - 15.0) * z / 384.0
        inv_df = 1.0 / df
        t = z + inv_df * (g1 + inv_df * (g2 + inv_df * g3))
        return _clean_zero(t)

    two_p = 2.0 * p
    if two_p <= 0.5:
        x = _reg_beta_i_inv_lower(two_p, 0.5 * df, 0.5, check)
        t = -math.sqrt(df * ((1.0 - x) / x))
    else:
        y = _reg_beta_i_inv_lower(1.0 - two_p, 0.5, 0.5 * df, check)
        t = -math.sqrt(df * (y / (1.0 - y)))

    # Polish with up to 3 Halley steps on t_cdf(t, df) - p for full 14-15 digit accuracy
    for _ in range(3):
        if check is not None:
            check()
        err = t_cdf(t, df, check) - p
        if abs(err) <= 1e-14 * p:
            break
        pdf = t_pdf(t, df)
        if pdf <= 0.0 or not math.isfinite(pdf):
            break
        r = err / pdf
        h = -(df + 1.0) * t / (df + t * t)
        denom = 1.0 - 0.5 * r * h
        dx = (r / denom) if denom > 0.25 else r
        t_new = t - dx
        if t_new >= 0.0 or not math.isfinite(t_new):
            break
        t = t_new
        if abs(dx) <= 1e-14 * max(abs(t), 1.0):
            break
    return _clean_zero(t)


# ---------------------------------------------------------------------------
# Chi-Square Distribution
# ---------------------------------------------------------------------------

def chisq_pdf(x: float, df: float) -> float:
    """Chi-square probability density function for x >= 0 and df > 0."""
    x = _check_finite(x, "x")
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    if x == 0.0:
        if df < 2.0:
            raise ValueError("Chi-square PDF diverges at x=0 for df < 2")
        return 0.5 if df == 2.0 else 0.0
    a = 0.5 * df
    z = 0.5 * x
    return _clean_zero(0.5 * _gamma_std_pdf(a, z))


def chisq_cdf(x: float, df: float, check: CheckFn = None) -> float:
    """Chi-square left-tailed CDF P(X <= x)."""
    x = _check_finite(x, "x")
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    return reg_gamma_p(0.5 * df, 0.5 * x, check)


def chisq_sf(x: float, df: float, check: CheckFn = None) -> float:
    """Chi-square right-tailed survival function P(X >= x)."""
    x = _check_finite(x, "x")
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    return reg_gamma_q(0.5 * df, 0.5 * x, check)


def chisq_inv(p: float, df: float, check: CheckFn = None) -> float:
    """Inverse left-tailed Chi-square CDF: solve P(X <= x) = p."""
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    return _clean_zero(2.0 * reg_gamma_p_inv(0.5 * df, p, check))


def chisq_inv_rt(p: float, df: float, check: CheckFn = None) -> float:
    """Inverse right-tailed Chi-square survival function: solve P(X >= x) = p."""
    df = _check_finite(df, "df")
    if df <= 0.0:
        raise ValueError("Degrees of freedom must be positive")
    return _clean_zero(2.0 * _reg_gamma_q_inv(0.5 * df, p, check))


# ---------------------------------------------------------------------------
# F Distribution
# ---------------------------------------------------------------------------

def _f_uv(x: float, d1: float, d2: float) -> tuple[float, float]:
    """Compute (u, v) = (d1*x/(d1*x+d2), d2/(d1*x+d2)) safely without overflow."""
    d1x = d1 * x
    if math.isfinite(d1x):
        denom = d1x + d2
        if math.isfinite(denom):
            return d1x / denom, d2 / denom
    # Overflow-safe ratio form: r = (d2 / d1) / x
    r = (d2 / d1) / x
    denom = 1.0 + r
    return 1.0 / denom, r / denom


def f_pdf(x: float, d1: float, d2: float) -> float:
    """F-distribution probability density function for x >= 0, d1 > 0, d2 > 0."""
    x = _check_finite(x, "x")
    d1 = _check_finite(d1, "d1")
    d2 = _check_finite(d2, "d2")
    if d1 <= 0.0 or d2 <= 0.0:
        raise ValueError("F-distribution degrees of freedom must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    if x == 0.0:
        if d1 < 2.0:
            raise ValueError("F PDF diverges at x=0 for d1 < 2")
        return 1.0 if d1 == 2.0 else 0.0
    u, v = _f_uv(x, d1, d2)
    if u <= 0.0 or v <= 0.0:
        return 0.0
    return _clean_zero(_safe_exp(_log_beta_term(u, v, 0.5 * d1, 0.5 * d2) - math.log(x)))


def f_cdf(x: float, d1: float, d2: float, check: CheckFn = None) -> float:
    """F-distribution left-tailed CDF P(F <= x)."""
    x = _check_finite(x, "x")
    d1 = _check_finite(d1, "d1")
    d2 = _check_finite(d2, "d2")
    if d1 <= 0.0 or d2 <= 0.0:
        raise ValueError("F-distribution degrees of freedom must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    if x == 0.0:
        return 0.0
    u, v = _f_uv(x, d1, d2)
    return _reg_beta_i_xy(u, v, 0.5 * d1, 0.5 * d2, check)


def f_sf(x: float, d1: float, d2: float, check: CheckFn = None) -> float:
    """F-distribution right-tailed survival function P(F >= x)."""
    x = _check_finite(x, "x")
    d1 = _check_finite(d1, "d1")
    d2 = _check_finite(d2, "d2")
    if d1 <= 0.0 or d2 <= 0.0:
        raise ValueError("F-distribution degrees of freedom must be positive")
    if x < 0.0:
        raise ValueError("x must be non-negative")
    if x == 0.0:
        return 1.0
    u, v = _f_uv(x, d1, d2)
    return _reg_beta_i_xy(v, u, 0.5 * d2, 0.5 * d1, check)


def f_inv(p: float, d1: float, d2: float, check: CheckFn = None) -> float:
    """Inverse left-tailed F CDF: solve P(F <= x) = p."""
    p = _check_finite(p, "p")
    d1 = _check_finite(d1, "d1")
    d2 = _check_finite(d2, "d2")
    if d1 <= 0.0 or d2 <= 0.0:
        raise ValueError("F-distribution degrees of freedom must be positive")
    if p < 0.0 or p >= 1.0:
        raise ValueError("p must be in [0, 1)")
    if p == 0.0:
        return 0.0
    if p <= 0.5:
        u = _reg_beta_i_inv_lower(p, 0.5 * d1, 0.5 * d2, check)
        val = (d2 / d1) * (u / (1.0 - u))
    else:
        v = _reg_beta_i_inv_lower(1.0 - p, 0.5 * d2, 0.5 * d1, check)
        if v == 0.0:
            raise ValueError("f_inv overflow")
        val = (d2 / d1) * ((1.0 - v) / v)
    if not math.isfinite(val):
        raise ValueError("f_inv overflow")
    return _clean_zero(val)


def f_inv_rt(p: float, d1: float, d2: float, check: CheckFn = None) -> float:
    """Inverse right-tailed F survival function: solve P(F >= x) = p."""
    p = _check_finite(p, "p")
    d1 = _check_finite(d1, "d1")
    d2 = _check_finite(d2, "d2")
    if d1 <= 0.0 or d2 <= 0.0:
        raise ValueError("F-distribution degrees of freedom must be positive")
    if p <= 0.0 or p > 1.0:
        raise ValueError("p must be in (0, 1]")
    if p == 1.0:
        return 0.0
    if p <= 0.5:
        v = _reg_beta_i_inv_lower(p, 0.5 * d2, 0.5 * d1, check)
        if v == 0.0:
            raise ValueError("f_inv_rt overflow")
        val = (d2 / d1) * ((1.0 - v) / v)
    else:
        u = _reg_beta_i_inv_lower(1.0 - p, 0.5 * d1, 0.5 * d2, check)
        val = (d2 / d1) * (u / (1.0 - u))
    if not math.isfinite(val):
        raise ValueError("f_inv_rt overflow")
    return _clean_zero(val)


# ---------------------------------------------------------------------------
# Discrete Distributions (Log-Space / Exact Incomplete Beta & Gamma Identities)
# ---------------------------------------------------------------------------

def _binom_log_pmf(k: int, n: int, p: float, q: float) -> float:
    """Cancellation-free log Binomial PMF ln(C(n, k) * p^k * q^(n-k)) for 0 < p < 1."""
    if n == 0:
        return 0.0
    m = n - k
    if k == 0:
        return n * (math.log1p(-p) if p < 0.5 else math.log(q))
    if m == 0:
        return n * (math.log1p(-q) if q < 0.5 else math.log(p))
    if k >= 10 and m >= 10:
        uk = (n * p - k) / k
        um = (n * q - m) / m
        return (
            k * _log1pmx(uk)
            + m * _log1pmx(um)
            + 0.5 * math.log(n / (2.0 * math.pi * k * m))
            + _stirling_err(float(n))
            - _stirling_err(float(k))
            - _stirling_err(float(m))
        )
    log_p = math.log1p(-q) if q < 0.5 else math.log(p)
    log_q = math.log1p(-p) if p < 0.5 else math.log(q)
    return _log_comb(n, k) + k * log_p + m * log_q


def binom_pmf(k: int, n: int, p: float) -> float:
    """Binomial probability mass function P(X = k) for X ~ Bin(n, p)."""
    p = _check_finite(p, "p")
    if n < 0 or k < 0 or k > n or p < 0.0 or p > 1.0:
        raise ValueError("Invalid binomial parameters")
    if p == 0.0:
        return 1.0 if k == 0 else 0.0
    if p == 1.0:
        return 1.0 if k == n else 0.0
    if n == 0:
        return 1.0
    return _clean_zero(_safe_exp(_binom_log_pmf(k, n, p, 1.0 - p)))


def binom_cdf(k: int, n: int, p: float, check: CheckFn = None) -> float:
    """Binomial cumulative distribution function P(X <= k) = I_{1-p}(n - k, k + 1)."""
    p = _check_finite(p, "p")
    if n < 0 or k < 0 or k > n or p < 0.0 or p > 1.0:
        raise ValueError("Invalid binomial parameters")
    if k == n or p == 0.0:
        return 1.0
    if p == 1.0:
        return 0.0
    return _reg_beta_i_xy(1.0 - p, p, float(n - k), float(k + 1), check)


def binom_inv(n: int, p: float, alpha: float, check: CheckFn = None) -> int:
    """Smallest integer k in 0..n such that binom_cdf(k, n, p) >= alpha."""
    p = _check_finite(p, "p")
    alpha = _check_finite(alpha, "alpha")
    if n < 0 or p < 0.0 or p > 1.0 or alpha <= 0.0 or alpha >= 1.0:
        raise ValueError("Invalid binomial inverse parameters")
    if n == 0 or p == 0.0:
        return 0
    if p == 1.0:
        return n

    # Fast check at k = 0
    if binom_cdf(0, n, p, check) >= alpha:
        return 0

    # Normal approximation initial guess + exponential galloping + binary search
    mu = n * p
    sigma = math.sqrt(n * p * (1.0 - p))
    guess = int(round(mu + sigma * norm_inv(alpha)))
    k = max(0, min(n, guess))

    c = binom_cdf(k, n, p, check)
    if c >= alpha:
        hi = k
        step = 1
        lo = max(0, hi - step)
        while lo > 0 and binom_cdf(lo, n, p, check) >= alpha:
            if check is not None:
                check()
            hi = lo
            step *= 2
            lo = max(0, hi - step)
        if lo == 0 and binom_cdf(0, n, p, check) >= alpha:
            return 0
    else:
        lo = k
        step = 1
        hi = min(n, lo + step)
        while hi < n and binom_cdf(hi, n, p, check) < alpha:
            if check is not None:
                check()
            lo = hi
            step *= 2
            hi = min(n, lo + step)

    # Invariant: cdf(lo) < alpha <= cdf(hi)
    while lo + 1 < hi:
        if check is not None:
            check()
        mid = (lo + hi) // 2
        if binom_cdf(mid, n, p, check) >= alpha:
            hi = mid
        else:
            lo = mid
    return hi


def poisson_pmf(k: int, lam: float) -> float:
    """Poisson probability mass function P(X = k) for X ~ Poisson(lam)."""
    lam = _check_finite(lam, "lam")
    if k < 0 or lam < 0.0:
        raise ValueError("Invalid Poisson parameters")
    if lam == 0.0:
        return 1.0 if k == 0 else 0.0
    if k == 0:
        return _clean_zero(_safe_exp(-lam))
    if k >= 10:
        u = (lam - k) / k
        log_val = k * _log1pmx(u) - 0.5 * math.log(2.0 * math.pi * k) - _stirling_err(float(k))
        return _clean_zero(_safe_exp(log_val))
    log_val = k * math.log(lam) - lam - lgamma(float(k + 1))
    return _clean_zero(_safe_exp(log_val))


def poisson_cdf(k: int, lam: float, check: CheckFn = None) -> float:
    """Poisson cumulative distribution function P(X <= k) = Q(k + 1, lam)."""
    lam = _check_finite(lam, "lam")
    if k < 0 or lam < 0.0:
        raise ValueError("Invalid Poisson parameters")
    if lam == 0.0:
        return 1.0
    return reg_gamma_q(float(k + 1), lam, check)


def _hypergeom_log_pmf(k: int, n: int, M: int, N: int) -> float:
    """Cancellation-free log hypergeometric PMF via Loader's binomial-ratio identity."""
    if n == 0 or n == N or M == 0 or M == N:
        return 0.0
    p = M / N
    q = (N - M) / N
    return (
        _binom_log_pmf(k, n, p, q)
        + _binom_log_pmf(M - k, N - n, p, q)
        - _binom_log_pmf(M, N, p, q)
    )


def hypergeom_pmf(k: int, n: int, M: int, N: int) -> float:
    """Hypergeometric PMF P(X = k).

    Parameters match Excel ``HYPGEOM.DIST`` order:
    - ``k``: successes in sample (``sample_s``)
    - ``n``: sample size (``number_sample``)
    - ``M``: successes in population (``population_s``)
    - ``N``: population size (``number_pop``)
    """
    if N < 0 or n < 0 or M < 0 or n > N or M > N or k < 0:
        raise ValueError("Invalid hypergeometric parameters")
    lo = max(0, n + M - N)
    hi = min(n, M)
    if k < lo or k > hi:
        return 0.0
    return _clean_zero(_safe_exp(_hypergeom_log_pmf(k, n, M, N)))


def hypergeom_cdf(k: int, n: int, M: int, N: int, check: CheckFn = None) -> float:
    """Hypergeometric CDF P(X <= k) matching Excel ``HYPGEOM.DIST`` parameter order.

    Uses unimodal tail recurrence from the peak side so large populations
    converge in O(sqrt(n)) iterations without overflow.
    """
    if N < 0 or n < 0 or M < 0 or n > N or M > N or k < 0:
        raise ValueError("Invalid hypergeometric parameters")
    lo = max(0, n + M - N)
    hi = min(n, M)
    if k < lo:
        return 0.0
    if k >= hi:
        return 1.0
    if N == 0:
        return 1.0

    mean = (n * M) / N
    if k <= mean:
        # Sum downward from k to lo (strictly decreasing away from mode)
        log_p = _hypergeom_log_pmf(k, n, M, N)
        if log_p < -745.1332191019412:
            return 0.0
        term = math.exp(log_p)
        total = term
        steps = 0
        for j in range(k, lo, -1):
            steps += 1
            if check is not None and (steps & 63) == 0:
                check()
            term *= (j * (N - M - n + j)) / ((M - j + 1) * (n - j + 1))
            total += term
            if term <= total * 1e-16:
                break
        return _clamp01(total)

    # Sum upper tail upward from k + 1 to hi (strictly decreasing away from mode)
    start = k + 1
    log_p = _hypergeom_log_pmf(start, n, M, N)
    if log_p < -745.1332191019412:
        return 1.0
    term = math.exp(log_p)
    tail = term
    steps = 0
    for j in range(start, hi):
        steps += 1
        if check is not None and (steps & 63) == 0:
            check()
        term *= ((M - j) * (n - j)) / ((j + 1) * (N - M - n + j + 1))
        tail += term
        if term <= tail * 1e-16:
            break
    return _clamp01(1.0 - tail)


def negbinom_pmf(k: int, r: int, p: float) -> float:
    """Negative binomial PMF P(X = k failures before r successes)."""
    p = _check_finite(p, "p")
    if k < 0 or r <= 0 or p <= 0.0 or p > 1.0:
        raise ValueError("Invalid negative binomial parameters")
    if p == 1.0:
        return 1.0 if k == 0 else 0.0
    if k == 0:
        return _clean_zero(_safe_exp(r * math.log(p)))
    # P(X = k) = C(k + r - 1, k) * p^r * (1 - p)^k = exp(_log_beta_term(p, 1-p, r, k)) / k
    log_val = _log_beta_term(p, 1.0 - p, float(r), float(k)) - math.log(k)
    return _clean_zero(_safe_exp(log_val))


def negbinom_cdf(k: int, r: int, p: float, check: CheckFn = None) -> float:
    """Negative binomial CDF P(X <= k) = I_p(r, k + 1)."""
    p = _check_finite(p, "p")
    if k < 0 or r <= 0 or p <= 0.0 or p > 1.0:
        raise ValueError("Invalid negative binomial parameters")
    if p == 1.0:
        return 1.0
    return _reg_beta_i_xy(p, 1.0 - p, float(r), float(k + 1), check)


# ---------------------------------------------------------------------------
# Continuous Elementary Distributions (Weibull, Exponential, Lognormal)
# ---------------------------------------------------------------------------

def weibull_pdf(x: float, alpha: float, beta: float) -> float:
    """Weibull probability density function for x >= 0, alpha > 0, beta > 0."""
    x = _check_finite(x, "x")
    alpha = _check_finite(alpha, "alpha")
    beta = _check_finite(beta, "beta")
    if x < 0.0 or alpha <= 0.0 or beta <= 0.0:
        raise ValueError("Invalid Weibull parameters")
    if x == 0.0:
        if alpha < 1.0:
            raise ValueError("Weibull PDF diverges at x=0 for alpha < 1")
        return (1.0 / beta) if alpha == 1.0 else 0.0
    log_u = math.log(x / beta)
    a_log_u = alpha * log_u
    if a_log_u > 709.0:
        return 0.0
    pow_u = _safe_exp(a_log_u)
    log_val = math.log(alpha) - math.log(beta) + (alpha - 1.0) * log_u - pow_u
    return _clean_zero(_safe_exp(log_val))


def weibull_cdf(x: float, alpha: float, beta: float) -> float:
    """Weibull cumulative distribution function 1 - exp(-(x / beta)^alpha)."""
    x = _check_finite(x, "x")
    alpha = _check_finite(alpha, "alpha")
    beta = _check_finite(beta, "beta")
    if x < 0.0 or alpha <= 0.0 or beta <= 0.0:
        raise ValueError("Invalid Weibull parameters")
    if x == 0.0:
        return 0.0
    a_log_u = alpha * math.log(x / beta)
    if a_log_u > 709.0:
        return 1.0
    pow_u = _safe_exp(a_log_u)
    return _clamp01(-math.expm1(-pow_u))


def expon_pdf(x: float, lam: float) -> float:
    """Exponential probability density function lam * exp(-lam * x)."""
    x = _check_finite(x, "x")
    lam = _check_finite(lam, "lam")
    if x < 0.0 or lam <= 0.0:
        raise ValueError("Invalid exponential parameters")
    return _clean_zero(lam * _safe_exp(-lam * x))


def expon_cdf(x: float, lam: float) -> float:
    """Exponential cumulative distribution function 1 - exp(-lam * x)."""
    x = _check_finite(x, "x")
    lam = _check_finite(lam, "lam")
    if x < 0.0 or lam <= 0.0:
        raise ValueError("Invalid exponential parameters")
    return _clamp01(-math.expm1(-lam * x))


def lognorm_pdf(x: float, mu: float, sigma: float) -> float:
    """Lognormal probability density function for x > 0, sigma > 0."""
    x = _check_finite(x, "x")
    mu = _check_finite(mu, "mu")
    sigma = _check_finite(sigma, "sigma")
    if x <= 0.0 or sigma <= 0.0:
        raise ValueError("Invalid lognormal parameters")
    z = (math.log(x) - mu) / sigma
    log_val = -0.5 * z * z - math.log(x) - math.log(sigma) - _HALF_LOG_2PI
    return _clean_zero(_safe_exp(log_val))


def lognorm_cdf(x: float, mu: float, sigma: float) -> float:
    """Lognormal cumulative distribution function Phi((ln(x) - mu) / sigma)."""
    x = _check_finite(x, "x")
    mu = _check_finite(mu, "mu")
    sigma = _check_finite(sigma, "sigma")
    if x <= 0.0 or sigma <= 0.0:
        raise ValueError("Invalid lognormal parameters")
    return norm_cdf((math.log(x) - mu) / sigma)


def lognorm_inv(p: float, mu: float, sigma: float) -> float:
    """Inverse lognormal CDF exp(mu + sigma * Phi^-1(p)) for 0 < p < 1."""
    p = _check_finite(p, "p")
    mu = _check_finite(mu, "mu")
    sigma = _check_finite(sigma, "sigma")
    if p <= 0.0 or p >= 1.0 or sigma <= 0.0:
        raise ValueError("Invalid lognormal inverse parameters")
    val = _safe_exp(mu + sigma * norm_inv(p))
    if not math.isfinite(val):
        raise ValueError("lognorm_inv overflow")
    return _clean_zero(val)
