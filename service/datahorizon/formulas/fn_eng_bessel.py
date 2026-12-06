# SPDX-License-Identifier: GPL-3.0-only
"""Excel Engineering Bessel worksheet functions (Phase 5, Worker 5D).

Pure-Python stdlib implementations of BESSELI, BESSELJ, BESSELK, and BESSELY
matching Excel semantics (non-integer order n truncated toward zero; n < 0 -> #NUM!;
x <= 0 -> #NUM! for BESSELK and BESSELY; negative x parity for BESSELJ and BESSELI).
"""

import math

from .coercion import to_number
from .errors import FormulaError
from .registry import register_function

_ENG_CATEGORY = "Engineering"
_EULER_GAMMA = 0.577215664901532860606512090082402431
_TWO_OVER_PI = 2.0 / math.pi
_PI_OVER_4 = 0.25 * math.pi
_LN_1E100 = 100.0 * math.log(10.0)
_EXP_MAX_LOG = 709.782712893384
_EXP_MIN_LOG = -745.1332191019412
_MAX_SERIES_ITER = 20000

_BESSEL_RULE_ANY_X = (
    "Two scalar numeric arguments (x, n). Non-integer n is truncated toward zero; n < 0 returns #NUM!. "
    "Booleans, non-numeric text, and ranges return #VALUE!. Overflow returns #NUM!. Errors propagate."
)
_BESSEL_RULE_POS_X = (
    "Two scalar numeric arguments (x, n) with x > 0. Non-integer n is truncated toward zero; "
    "x <= 0 or n < 0 returns #NUM!. Booleans, non-numeric text, and ranges return #VALUE!. "
    "Overflow returns #NUM!. Errors propagate."
)


def _clean_finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return 0.0 if value == 0.0 else float(value)


def _parse_bessel_args(calc, args, sheet, *, name: str, positive_x: bool) -> tuple[float, int]:
    raw_x = calc.scalar_value(args[0], sheet)
    if type(raw_x) is bool:
        raise FormulaError("#VALUE!", f"{name} does not accept Boolean arguments")
    x = to_number(raw_x, allow_text=True)

    raw_n = calc.scalar_value(args[1], sheet)
    if type(raw_n) is bool:
        raise FormulaError("#VALUE!", f"{name} does not accept Boolean arguments")
    n_float = to_number(raw_n, allow_text=True)

    if n_float < 0.0:
        raise FormulaError("#NUM!", f"{name} order n must be non-negative")
    n = math.trunc(n_float)
    if positive_x and x <= 0.0:
        raise FormulaError("#NUM!", f"{name} requires x > 0")
    return x, n


# ---------------------------------------------------------------------------
# Hankel asymptotic expansion for J_n(x) and Y_n(x) (large x)
# ---------------------------------------------------------------------------

def _hankel_pq(n: int, x: float, calc) -> tuple[float, float, bool]:
    """Asymptotic series P(n, x) and Q(n, x) for large x >> n^2; returns (p, q, converged)."""
    mu = 4.0 * float(n) * float(n)
    p = 1.0
    q = 0.0
    term = 1.0
    inv_8x = 1.0 / (8.0 * x)
    prev_abs = math.inf
    converged = False
    for k in range(1, 200):
        if (k & 63) == 0:
            calc.check()
        t = 2 * k - 1
        term *= (mu - t * t) * inv_8x / k
        a = abs(term)
        if a > prev_abs:
            break
        prev_abs = a
        if k & 1:
            if ((k - 1) >> 1) & 1:
                q -= term
            else:
                q += term
        else:
            if (k >> 1) & 1:
                p -= term
            else:
                p += term
        if a <= 1e-15:
            converged = True
            break
    return p, q, converged


def _hankel_cos_sin(n: int, x: float) -> tuple[float, float]:
    """Compute (cos(chi), sin(chi)) for chi = x - n*pi/2 - pi/4 without large n*pi/2 subtraction."""
    t = x - _PI_OVER_4
    ct = math.cos(t)
    st = math.sin(t)
    r = n & 3
    if r == 0:
        return ct, st
    if r == 1:
        return st, -ct
    if r == 2:
        return -ct, -st
    return -st, ct


# ---------------------------------------------------------------------------
# BESSELJ: J_n(x)
# ---------------------------------------------------------------------------

def _besselj_series(x: float, n: int, calc) -> float:
    """Power series for J_n(x) where x > 0 and x^2 < 4*(n + 1) (no term growth/cancellation)."""
    half_x = 0.5 * x
    log_t0 = n * math.log(half_x) - math.lgamma(n + 1)
    if log_t0 < _EXP_MIN_LOG:
        return 0.0
    total = 1.0
    term = 1.0
    for k in range(1, _MAX_SERIES_ITER + 1):
        if (k & 63) == 0:
            calc.check()
        term *= (-half_x / k) * (half_x / (n + k))
        total += term
        if abs(term) <= abs(total) * 1e-16:
            break
    return math.exp(log_t0) * total


def _besselj_miller(x: float, n: int, calc) -> float:
    """Miller downward recurrence with Neumann normalization for J_n(x), x > 0."""
    top = max(n, int(math.floor(x)))
    m = top + max(40, int(math.ceil(4.0 * math.sqrt(top))) + 30)
    if m & 1:
        m += 1
    y_next = 0.0
    y_curr = 1.0
    norm = 0.0
    rescales = 0
    saved_val = 0.0
    saved_rescales = 0
    two_over_x = 2.0 / x
    for k in range(m, 0, -1):
        if (k & 63) == 0:
            calc.check()
        y_prev = k * two_over_x * y_curr - y_next
        y_next = y_curr
        y_curr = y_prev
        if abs(y_curr) > 1e100:
            y_curr *= 1e-100
            y_next *= 1e-100
            norm *= 1e-100
            rescales += 1
        idx = k - 1
        if idx == n:
            saved_val = y_curr
            saved_rescales = rescales
        if idx > 0 and (idx & 1) == 0:
            norm += 2.0 * y_curr
    norm += y_curr
    if n == 0:
        return y_curr / norm
    delta = rescales - saved_rescales
    if delta == 0:
        return saved_val / norm
    if saved_val == 0.0:
        return 0.0
    log_abs = math.log(abs(saved_val)) - math.log(abs(norm)) - delta * _LN_1E100
    if log_abs < _EXP_MIN_LOG:
        return 0.0
    val = math.exp(log_abs)
    return val if (saved_val > 0.0) == (norm > 0.0) else -val


def bessel_j(x: float, n: int, calc) -> float:
    """Compute Bessel function of the first kind J_n(x) for finite x and integer n >= 0."""
    if x == 0.0:
        return 1.0 if n == 0 else 0.0
    sign = 1.0
    if x < 0.0:
        x = -x
        if n & 1:
            sign = -1.0
    if x <= 2.0 or (x < 1e150 and x * x < 4.0 * (n + 1)):
        res = _besselj_series(x, n, calc)
    elif x >= 25.0 and n * n <= x:
        p, q, ok = _hankel_pq(n, x, calc)
        if ok:
            c, s = _hankel_cos_sin(n, x)
            res = math.sqrt(_TWO_OVER_PI / x) * (p * c - q * s)
        else:
            res = _besselj_miller(x, n, calc)
    else:
        res = _besselj_miller(x, n, calc)
    return _clean_finite(sign * res, "BESSELJ")


# ---------------------------------------------------------------------------
# BESSELY: Y_n(x)
# ---------------------------------------------------------------------------

def _bessely_y0_y1_series(x: float, calc) -> tuple[float, float]:
    """Power series for Y_0(x) and Y_1(x) on 0 < x <= 2."""
    half_x = 0.5 * x
    j0 = _besselj_series(x, 0, calc)
    j1 = _besselj_series(x, 1, calc)
    c = math.log(half_x) + _EULER_GAMMA

    # Y_0 series: -sum_{k>=1} (-1)^k H_k (x/2)^(2k) / (k!)^2
    s0 = 0.0
    h = 0.0
    term = 1.0
    for k in range(1, _MAX_SERIES_ITER + 1):
        if (k & 63) == 0:
            calc.check()
        h += 1.0 / k
        term *= (-half_x / k) * (half_x / k)
        delta = h * term
        s0 += delta
        if k >= 2 and abs(delta) <= abs(s0) * 1e-16:
            break
    y0 = _TWO_OVER_PI * (c * j0 - s0)

    # Y_1 series: (2/pi) * ((ln(x/2) + gamma)*J_1(x) - 1/x - (x/4)*sum_{k>=0} (-1)^k (H_k+H_{k+1}) (x/2)^(2k)/(k!(k+1)!))
    s1 = 1.0  # k = 0 term: H_0 + H_1 = 1
    h = 0.0
    term = 1.0
    for k in range(1, _MAX_SERIES_ITER + 1):
        if (k & 63) == 0:
            calc.check()
        h += 1.0 / k
        term *= (-half_x / k) * (half_x / (k + 1))
        delta = (2.0 * h + 1.0 / (k + 1)) * term
        s1 += delta
        if abs(delta) <= abs(s1) * 1e-16:
            break
    y1 = _TWO_OVER_PI * (c * j1 - 1.0 / x - 0.25 * x * s1)
    return y0, y1


def _bessely_y0_y1_miller(x: float, calc) -> tuple[float, float]:
    """Cancellation-free Neumann series via Miller downward sweep for Y_0(x), Y_1(x) on 2 < x < 25."""
    m = max(int(math.floor(x)) + max(40, int(math.ceil(4.0 * math.sqrt(x))) + 30), 40)
    if m & 1:
        m += 1
    y_next = 0.0
    y_curr = 1.0
    norm = 0.0
    y0_sum = 0.0
    y1_sum = 0.0
    two_over_x = 2.0 / x
    for k in range(m, 0, -1):
        if (k & 63) == 0:
            calc.check()
        y_prev = k * two_over_x * y_curr - y_next
        y_next = y_curr
        y_curr = y_prev
        if abs(y_curr) > 1e100:
            y_curr *= 1e-100
            y_next *= 1e-100
            norm *= 1e-100
            y0_sum *= 1e-100
            y1_sum *= 1e-100
        idx = k - 1
        if idx > 0:
            if (idx & 1) == 0:
                norm += 2.0 * y_curr
                j = idx >> 1
                if j & 1:
                    y0_sum -= y_curr / j
                else:
                    y0_sum += y_curr / j
            elif idx >= 3:
                j = (idx - 1) >> 1
                coeff = (2 * j + 1) / (j * (j + 1))
                if (j - 1) & 1:
                    y1_sum -= coeff * y_curr
                else:
                    y1_sum += coeff * y_curr
    norm += y_curr
    j0 = y_curr / norm
    j1 = y_next / norm
    c = math.log(0.5 * x) + _EULER_GAMMA
    y0 = _TWO_OVER_PI * (c * j0 - 2.0 * (y0_sum / norm))
    y1 = _TWO_OVER_PI * ((c - 1.0) * j1 - j0 / x + (y1_sum / norm))
    return y0, y1


def bessel_y(x: float, n: int, calc) -> float:
    """Compute Bessel function of the second kind Y_n(x) for x > 0 and integer n >= 0."""
    if x >= 25.0 and n * n <= x:
        p, q, ok = _hankel_pq(n, x, calc)
        if ok:
            c, s = _hankel_cos_sin(n, x)
            return _clean_finite(math.sqrt(_TWO_OVER_PI / x) * (p * s + q * c), "BESSELY")

    if x <= 2.0:
        y0, y1 = _bessely_y0_y1_series(x, calc)
    elif x < 25.0:
        y0, y1 = _bessely_y0_y1_miller(x, calc)
    else:
        scale = math.sqrt(_TWO_OVER_PI / x)
        p0, q0, _ = _hankel_pq(0, x, calc)
        c0, s0 = _hankel_cos_sin(0, x)
        y0 = scale * (p0 * s0 + q0 * c0)
        p1, q1, _ = _hankel_pq(1, x, calc)
        c1, s1 = _hankel_cos_sin(1, x)
        y1 = scale * (p1 * s1 + q1 * c1)

    if n == 0:
        return _clean_finite(y0, "BESSELY")
    if n == 1:
        return _clean_finite(y1, "BESSELY")

    y_prev, y_curr = y0, y1
    two_over_x = 2.0 / x
    for k in range(1, n):
        if (k & 63) == 0:
            calc.check()
        y_next = k * two_over_x * y_curr - y_prev
        if not math.isfinite(y_next):
            raise FormulaError("#NUM!", "BESSELY result exceeds the finite numeric range")
        y_prev = y_curr
        y_curr = y_next
    return _clean_finite(y_curr, "BESSELY")


# ---------------------------------------------------------------------------
# BESSELI: I_n(x)
# ---------------------------------------------------------------------------

def _besseli_pos(x: float, n: int, calc) -> float:
    """Peak-centered positive-term series for I_n(x), x > 0, n >= 0 (zero cancellation)."""
    nf = float(n)
    r = math.hypot(nf, x)
    if not math.isfinite(r):
        if x > nf:
            raise FormulaError("#NUM!", "BESSELI result exceeds the finite numeric range")
        return 0.0
    est = r - (nf * math.asinh(nf / x) if n > 0 else 0.0) - 0.5 * math.log(2.0 * math.pi * max(r, 1.0))
    if est > 715.0:
        raise FormulaError("#NUM!", "BESSELI result exceeds the finite numeric range")
    if est < -755.0:
        return 0.0

    k_peak = int(math.floor(0.5 * (r - nf)))
    if k_peak < 0:
        k_peak = 0
    half_x = 0.5 * x
    log_peak = (n + 2 * k_peak) * math.log(half_x) - math.lgamma(k_peak + 1) - math.lgamma(n + k_peak + 1)
    if log_peak > 715.0:
        raise FormulaError("#NUM!", "BESSELI result exceeds the finite numeric range")
    if log_peak < -755.0:
        return 0.0

    total = 1.0
    # Sum upward from k_peak + 1
    term = 1.0
    k = k_peak
    steps = 0
    while True:
        k += 1
        steps += 1
        if (steps & 63) == 0:
            calc.check()
        term *= (half_x / k) * (half_x / (n + k))
        total += term
        if term <= total * 1e-16:
            break

    # Sum downward from k_peak - 1
    term = 1.0
    k = k_peak
    steps = 0
    while k > 0:
        steps += 1
        if (steps & 63) == 0:
            calc.check()
        term *= (k / half_x) * ((n + k) / half_x)
        total += term
        k -= 1
        if term <= total * 1e-16:
            break

    log_val = log_peak + math.log(total)
    if log_val > _EXP_MAX_LOG:
        raise FormulaError("#NUM!", "BESSELI result exceeds the finite numeric range")
    if log_val < _EXP_MIN_LOG:
        return 0.0
    return math.exp(log_val)


def bessel_i(x: float, n: int, calc) -> float:
    """Compute modified Bessel function of the first kind I_n(x) for finite x and integer n >= 0."""
    if x == 0.0:
        return 1.0 if n == 0 else 0.0
    sign = 1.0
    if x < 0.0:
        x = -x
        if n & 1:
            sign = -1.0
    return _clean_finite(sign * _besseli_pos(x, n, calc), "BESSELI")


# ---------------------------------------------------------------------------
# BESSELK: K_n(x)
# ---------------------------------------------------------------------------

def _besselk_k0_k1_series(x: float, calc) -> tuple[float, float]:
    """Power series for K_0(x) and K_1(x) on 0 < x <= 2."""
    half_x = 0.5 * x
    i0 = _besseli_pos(x, 0, calc)
    i1 = _besseli_pos(x, 1, calc)
    c = math.log(half_x) + _EULER_GAMMA

    # K_0(x) = -(ln(x/2) + gamma)*I_0(x) + sum_{k>=1} H_k (x/2)^(2k) / (k!)^2
    s0 = 0.0
    h = 0.0
    term = 1.0
    for k in range(1, _MAX_SERIES_ITER + 1):
        if (k & 63) == 0:
            calc.check()
        h += 1.0 / k
        term *= (half_x / k) * (half_x / k)
        delta = h * term
        s0 += delta
        if delta <= s0 * 1e-16:
            break
    k0 = -c * i0 + s0

    # K_1(x) = 1/x + (ln(x/2) + gamma)*I_1(x) - (x/4)*sum_{k>=0} (H_k+H_{k+1}) (x/2)^(2k)/(k!(k+1)!)
    s1 = 1.0
    h = 0.0
    term = 1.0
    for k in range(1, _MAX_SERIES_ITER + 1):
        if (k & 63) == 0:
            calc.check()
        h += 1.0 / k
        term *= (half_x / k) * (half_x / (k + 1))
        delta = (2.0 * h + 1.0 / (k + 1)) * term
        s1 += delta
        if delta <= s1 * 1e-16:
            break
    k1 = 1.0 / x + c * i1 - 0.25 * x * s1
    return k0, k1


def _besselk_scaled_steed(x: float, calc) -> tuple[float, float]:
    """Steed continued fraction for scaled e^x * K_0(x) and e^x * K_1(x), x > 2."""
    b = 2.0 * (1.0 + x)
    d = 1.0 / b
    h = delh = d
    q1 = 0.0
    q2 = 1.0
    a1 = 0.25
    q = c = a1
    a = -a1
    s = 1.0 + q * delh
    for i in range(2, _MAX_SERIES_ITER + 1):
        if (i & 63) == 0:
            calc.check()
        a -= 2.0 * (i - 1)
        c = -a * c / i
        qnew = (q1 - b * q2) / a
        q1 = q2
        q2 = qnew
        q += c * qnew
        b += 2.0
        d = 1.0 / (b + a * d)
        delh = (b * d - 1.0) * delh
        h += delh
        dels = q * delh
        s += dels
        if abs(dels) <= abs(s) * 1e-16:
            break
    ek0 = math.sqrt(math.pi / (2.0 * x)) / s
    ek1 = ek0 * (x + 0.5 - a1 * h) / x
    return ek0, ek1


def bessel_k(x: float, n: int, calc) -> float:
    """Compute modified Bessel function of the second kind K_n(x) for x > 0 and integer n >= 0."""
    if x <= 2.0:
        k0, k1 = _besselk_k0_k1_series(x, calc)
        if n == 0:
            return _clean_finite(k0, "BESSELK")
        if n == 1:
            return _clean_finite(k1, "BESSELK")
        k_prev, k_curr = k0, k1
        two_over_x = 2.0 / x
        for j in range(1, n):
            if (j & 63) == 0:
                calc.check()
            k_next = k_prev + j * two_over_x * k_curr
            if not math.isfinite(k_next):
                raise FormulaError("#NUM!", "BESSELK result exceeds the finite numeric range")
            k_prev = k_curr
            k_curr = k_next
        return _clean_finite(k_curr, "BESSELK")

    ek0, ek1 = _besselk_scaled_steed(x, calc)
    if n == 0:
        ek, log_scale = ek0, 0.0
    elif n == 1:
        ek, log_scale = ek1, 0.0
    else:
        k_prev, k_curr = ek0, ek1
        log_scale = 0.0
        two_over_x = 2.0 / x
        for j in range(1, n):
            if (j & 63) == 0:
                calc.check()
            k_next = k_prev + j * two_over_x * k_curr
            k_prev = k_curr
            k_curr = k_next
            if k_curr > 1e100:
                k_prev *= 1e-100
                k_curr *= 1e-100
                log_scale += _LN_1E100
                if math.log(k_curr) + log_scale - x > _EXP_MAX_LOG:
                    raise FormulaError("#NUM!", "BESSELK result exceeds the finite numeric range")
        ek = k_curr

    log_val = math.log(ek) + log_scale - x
    if log_val > _EXP_MAX_LOG:
        raise FormulaError("#NUM!", "BESSELK result exceeds the finite numeric range")
    if log_val < _EXP_MIN_LOG:
        return 0.0
    return _clean_finite(math.exp(log_val), "BESSELK")


# ---------------------------------------------------------------------------
# Registered Excel worksheet functions (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "BESSELI",
    min_args=2,
    max_args=2,
    signature="BESSELI(x, n)",
    summary="Return the modified Bessel function of the first kind, I_n(x).",
    rules=_BESSEL_RULE_ANY_X,
    category=_ENG_CATEGORY,
    example=("=ROUND(BESSELI(1.5,1),6)", 0.981666),
)
def fn_besseli(calc, args, sheet):
    x, n = _parse_bessel_args(calc, args, sheet, name="BESSELI", positive_x=False)
    return bessel_i(x, n, calc)


@register_function(
    "BESSELJ",
    min_args=2,
    max_args=2,
    signature="BESSELJ(x, n)",
    summary="Return the Bessel function of the first kind, J_n(x).",
    rules=_BESSEL_RULE_ANY_X,
    category=_ENG_CATEGORY,
    example=("=ROUND(BESSELJ(1.9,2),6)", 0.329926),
)
def fn_besselj(calc, args, sheet):
    x, n = _parse_bessel_args(calc, args, sheet, name="BESSELJ", positive_x=False)
    return bessel_j(x, n, calc)


@register_function(
    "BESSELK",
    min_args=2,
    max_args=2,
    signature="BESSELK(x, n)",
    summary="Return the modified Bessel function of the second kind, K_n(x).",
    rules=_BESSEL_RULE_POS_X,
    category=_ENG_CATEGORY,
    example=("=ROUND(BESSELK(1.5,1),6)", 0.277388),
)
def fn_besselk(calc, args, sheet):
    x, n = _parse_bessel_args(calc, args, sheet, name="BESSELK", positive_x=True)
    return bessel_k(x, n, calc)


@register_function(
    "BESSELY",
    min_args=2,
    max_args=2,
    signature="BESSELY(x, n)",
    summary="Return the Bessel function of the second kind, Y_n(x).",
    rules=_BESSEL_RULE_POS_X,
    category=_ENG_CATEGORY,
    example=("=ROUND(BESSELY(2.5,1),6)", 0.145918),
)
def fn_bessely(calc, args, sheet):
    x, n = _parse_bessel_args(calc, args, sheet, name="BESSELY", positive_x=True)
    return bessel_y(x, n, calc)
