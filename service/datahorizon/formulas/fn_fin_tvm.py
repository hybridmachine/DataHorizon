# SPDX-License-Identifier: GPL-3.0-only
"""Excel Financial TVM, Cash-Flow, Depreciation, and Rate/Price Conversion functions."""

from decimal import Decimal
import math

from .coercion import iter_numbers, to_bool, to_date_serial, to_number
from .errors import FormulaError
from .registry import register_function


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_BRACKET_GRID: tuple[float, ...] = (
    -0.999999,
    -0.9999,
    -0.99,
    -0.95,
    -0.9,
    -0.8,
    -0.6,
    -0.4,
    -0.2,
    -0.1,
    -0.05,
    -0.02,
    -0.01,
    -0.001,
    0.0,
    0.001,
    0.01,
    0.02,
    0.05,
    0.1,
    0.2,
    0.35,
    0.5,
    0.75,
    1.0,
    2.0,
    5.0,
    10.0,
    25.0,
    100.0,
    1000.0,
)


def _finite(value: float, message: str = "Numeric result exceeds the finite range") -> float:
    if isinstance(value, complex) or not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return 0.0 if value == 0 else float(value)


def _opt_number(calc, args, index: int, sheet: str, default: float = 0.0) -> float:
    if index >= len(args) or args[index][0] == "missing":
        return float(default)
    return to_number(calc.scalar_value(args[index], sheet))


def _opt_bool(calc, args, index: int, sheet: str, default: bool = False) -> bool:
    if index >= len(args) or args[index][0] == "missing":
        return default
    return to_bool(calc.scalar_value(args[index], sheet))


def _pay_type(raw_type: float) -> int:
    return 0 if raw_type == 0 else 1


def _pow1p(rate: float, nper: float, *, allow_zero_base_div: bool = False) -> float:
    """Compute (1 + rate) ** nper safely without premature overflow."""
    base = 1.0 + rate
    if base > 0.0:
        ln_val = nper * math.log1p(rate)
        if ln_val > 709.782712893384:
            raise FormulaError("#NUM!", "Compound growth factor exceeds the finite range")
        if ln_val < -745.1332191019412:
            return 0.0
        return math.exp(ln_val)
    if base == 0.0:
        if nper == 0.0:
            return 1.0
        if nper > 0.0:
            return 0.0
        if allow_zero_base_div:
            raise FormulaError("#DIV/0!", "Division by zero at rate = -1")
        raise FormulaError("#NUM!", "Invalid rate = -1 for negative periods")
    # base < 0: only defined for integer nper
    if nper == math.trunc(nper):
        try:
            result = base ** int(nper)
        except OverflowError as error:
            raise FormulaError("#NUM!", "Compound growth factor exceeds the finite range") from error
        except ZeroDivisionError as error:
            raise FormulaError("#DIV/0!", "Division by zero in compound growth factor") from error
        return _finite(result, "Compound growth factor exceeds the finite range")
    raise FormulaError("#NUM!", "Rate <= -1 is invalid for non-integer periods")


# ---------------------------------------------------------------------------
# Core TVM equations
# ---------------------------------------------------------------------------

def _fv_core(rate: float, nper: float, pmt: float, pv: float, pay_type: int) -> float:
    if rate == 0.0:
        return _finite(-(pv + pmt * nper))
    base = 1.0 + rate
    if base > 0.0:
        if pv == 0.0 and pmt == 0.0:
            return 0.0
        ln_g = nper * math.log1p(rate)
        if ln_g > 709.782712893384:
            raise FormulaError("#NUM!", "Future value exceeds the finite range")
        if ln_g < -745.1332191019412:
            g = 0.0
            g_minus_1 = -1.0
        else:
            g = math.exp(ln_g)
            g_minus_1 = math.expm1(ln_g)
        return _finite(-(pv * g + pmt * (1.0 + rate * pay_type) * (g_minus_1 / rate)))
    if base == 0.0:
        if nper == 0.0:
            return _finite(-pv)
        if nper > 0.0:
            return _finite(-pmt * (1.0 - pay_type))
        raise FormulaError("#DIV/0!", "FV is undefined when rate = -1 and nper < 0")
    g = _pow1p(rate, nper)
    return _finite(-(pv * g + pmt * (1.0 + rate * pay_type) * ((g - 1.0) / rate)))


def _pv_core(rate: float, nper: float, pmt: float, fv: float, pay_type: int) -> float:
    if rate == 0.0:
        return _finite(-(fv + pmt * nper))
    base = 1.0 + rate
    if base > 0.0:
        if fv == 0.0 and pmt == 0.0:
            return 0.0
        neg_ln = -nper * math.log1p(rate)
        if neg_ln > 709.782712893384:
            raise FormulaError("#NUM!", "Present value exceeds the finite range")
        if neg_ln < -745.1332191019412:
            inv_g = 0.0
            one_minus_inv_g = 1.0
        else:
            inv_g = math.exp(neg_ln)
            one_minus_inv_g = -math.expm1(neg_ln)
        return _finite(-fv * inv_g - pmt * (1.0 + rate * pay_type) * (one_minus_inv_g / rate))
    if base == 0.0:
        if nper == 0.0:
            return _finite(-fv)
        raise FormulaError("#DIV/0!", "PV is undefined when rate = -1 and nper <> 0")
    g = _pow1p(rate, nper)
    if g == 0.0:
        raise FormulaError("#DIV/0!", "PV division by zero")
    return _finite(-(fv + pmt * (1.0 + rate * pay_type) * ((g - 1.0) / rate)) / g)


def _pmt_core(rate: float, nper: float, pv: float, fv: float, pay_type: int) -> float:
    if nper == 0.0:
        raise FormulaError("#DIV/0!", "PMT requires non-zero nper")
    if rate == 0.0:
        return _finite(-(pv + fv) / nper)
    type_factor = 1.0 + rate * pay_type
    if type_factor == 0.0:
        raise FormulaError("#DIV/0!", "PMT division by zero when rate = -1 and type = 1")
    base = 1.0 + rate
    if base > 0.0:
        ln_g = nper * math.log1p(rate)
        if ln_g >= 0.0:
            if ln_g > 745.1332191019412:
                inv_g = 0.0
                one_minus_inv_g = 1.0
            else:
                inv_g = math.exp(-ln_g)
                one_minus_inv_g = -math.expm1(-ln_g)
            denom = type_factor * (one_minus_inv_g / rate)
            if denom == 0.0:
                raise FormulaError("#DIV/0!", "PMT denominator is zero")
            return _finite(-(pv + fv * inv_g) / denom)
        if ln_g < -745.1332191019412:
            g = 0.0
            g_minus_1 = -1.0
        else:
            g = math.exp(ln_g)
            g_minus_1 = math.expm1(ln_g)
        denom = type_factor * (g_minus_1 / rate)
        if denom == 0.0:
            raise FormulaError("#DIV/0!", "PMT denominator is zero")
        return _finite(-(pv * g + fv) / denom)
    if base == 0.0:
        if nper > 0.0:
            # g = 0, (g - 1) / (-1) = 1
            return _finite(-fv / type_factor)
        raise FormulaError("#DIV/0!", "PMT is undefined when rate = -1 and nper < 0")
    g = _pow1p(rate, nper)
    denom = type_factor * ((g - 1.0) / rate)
    if denom == 0.0:
        raise FormulaError("#DIV/0!", "PMT denominator is zero")
    return _finite(-(pv * g + fv) / denom)


def _ipmt_core(rate: float, per: float, nper: float, pv: float, fv: float, pay_type: int) -> float:
    if per < 1.0 or per > nper:
        raise FormulaError("#NUM!", "Period must be between 1 and nper")
    pmt = _pmt_core(rate, nper, pv, fv, pay_type)
    if rate == 0.0:
        return 0.0
    if pay_type == 1:
        if per == 1.0:
            return 0.0
        return _finite(_fv_core(rate, per - 2.0, pmt, pv + pmt, 0) * rate)
    return _finite(_fv_core(rate, per - 1.0, pmt, pv, 0) * rate)


def _ppmt_core(rate: float, per: float, nper: float, pv: float, fv: float, pay_type: int) -> float:
    if per < 1.0 or per > nper:
        raise FormulaError("#NUM!", "Period must be between 1 and nper")
    pmt = _pmt_core(rate, nper, pv, fv, pay_type)
    ipmt = _ipmt_core(rate, per, nper, pv, fv, pay_type)
    return _finite(pmt - ipmt)


# ---------------------------------------------------------------------------
# Bounded root-finding (Newton-Raphson + bracketed Brent fallback <= 200 iters)
# ---------------------------------------------------------------------------

def _brent_root(
    calc,
    eval_f,
    a: float,
    fa: float,
    b: float,
    fb: float,
    *,
    max_steps: int,
    tol: float = 1e-13,
) -> float | None:
    """Bracketed Brent root finder on [a, b] with fa * fb <= 0, strictly bounded by max_steps."""
    if fa == 0.0:
        return a
    if fb == 0.0:
        return b
    if fa * fb > 0.0:
        return None
    c, fc = a, fa
    d = e = b - a
    for _ in range(max_steps):
        calc.check()
        if (fb > 0.0 and fc > 0.0) or (fb < 0.0 and fc < 0.0):
            c, fc = a, fa
            d = e = b - a
        if abs(fc) < abs(fb):
            a, b, c = b, c, b
            fa, fb, fc = fb, fc, fb
        tol1 = 2.0 * 2.220446049250313e-16 * abs(b) + 0.5 * tol
        xm = 0.5 * (c - b)
        if abs(xm) <= tol1 or fb == 0.0:
            return b
        if abs(e) >= tol1 and abs(fa) > abs(fb):
            s = fb / fa
            if a == c:
                p = 2.0 * xm * s
                q = 1.0 - s
            else:
                q = fa / fc
                r = fb / fc
                p = s * (2.0 * xm * q * (q - r) - (b - a) * (r - 1.0))
                q = (q - 1.0) * (r - 1.0) * (s - 1.0)
            if p > 0.0:
                q = -q
            p = abs(p)
            if 2.0 * p < min(3.0 * xm * q - abs(tol1 * q), abs(e * q)):
                e = d
                d = p / q
            else:
                d = xm
                e = d
        else:
            d = xm
            e = d
        a, fa = b, fb
        if abs(d) > tol1:
            b += d
        else:
            b += tol1 if xm > 0.0 else -tol1
        fb = eval_f(b)
        if fb is None:
            return None
    return b


def _solve_rate_root(
    calc,
    eval_fn,
    guess: float,
    *,
    residual_tol: float,
    max_iters: int = 200,
    error_message: str = "Iterative solver failed to converge",
) -> float:
    """Solve f(r) = 0 on r > -1 via Newton-Raphson with bracketed Brent fallback (<= max_iters)."""
    iters = 0

    def eval_both(r: float):
        nonlocal iters
        if not math.isfinite(r) or r <= -1.0:
            return None, None
        calc.check()
        iters += 1
        return eval_fn(r)

    def eval_only_f(r: float):
        val, _ = eval_both(r)
        return val

    # Phase 1: Newton-Raphson from guess (bounded to 80 iterations)
    if math.isfinite(guess) and guess > -1.0:
        r = float(guess)
        for _ in range(min(80, max_iters)):
            y, dy = eval_both(r)
            if y is None:
                break
            if y == 0.0:
                return _finite(r, error_message)
            if dy is None or dy == 0.0 or not math.isfinite(dy):
                break
            step = y / dy
            if not math.isfinite(step):
                break
            r_next = r - step
            if r_next <= -1.0:
                r_next = -1.0 + 0.5 * (r + 1.0)
            elif abs(r_next - r) > 5.0 * max(1.0, abs(r)):
                r_next = r - math.copysign(5.0 * max(1.0, abs(r)), step)
            delta = abs(r_next - r)
            r = r_next
            if delta <= 1e-13 * max(1.0, abs(r)):
                y_final, _ = eval_both(r)
                if y_final is not None and abs(y_final) <= residual_tol:
                    return _finite(r, error_message)
                break

    # Phase 2: Bracketed Brent fallback using remaining iteration budget
    probes = list(_BRACKET_GRID)
    if math.isfinite(guess) and guess > -1.0:
        probes.append(float(guess))
    probes = sorted(set(probes))

    samples: list[tuple[float, float]] = []
    for point in probes:
        if iters >= max_iters - 2:
            break
        val = eval_only_f(point)
        if val is None:
            continue
        if val == 0.0:
            return _finite(point, error_message)
        samples.append((point, val))

    brackets: list[tuple[float, float, float, float]] = []
    for idx in range(len(samples) - 1):
        a, fa = samples[idx]
        b, fb = samples[idx + 1]
        if (fa < 0.0 < fb) or (fb < 0.0 < fa):
            brackets.append((a, fa, b, fb))

    ref_guess = guess if math.isfinite(guess) else 0.1
    brackets.sort(key=lambda item: min(abs(item[0] - ref_guess), abs(item[2] - ref_guess)))

    for a, fa, b, fb in brackets:
        remaining = max_iters - iters
        if remaining <= 0:
            break
        root = _brent_root(calc, eval_only_f, a, fa, b, fb, max_steps=remaining)
        if root is not None and math.isfinite(root) and root > -1.0:
            y_check, _ = eval_both(root)
            if y_check is not None and abs(y_check) <= residual_tol:
                return _finite(root, error_message)

    raise FormulaError("#NUM!", error_message)


# ---------------------------------------------------------------------------
# Cash-flow / date extraction helpers
# ---------------------------------------------------------------------------

def _extract_xnpv_series(calc, values_node, dates_node, sheet: str) -> tuple[list[float], list[float]]:
    raw_values = []
    for val, _ in calc.argument_values([values_node], sheet, empty=True):
        calc.check()
        if isinstance(val, FormulaError):
            raise val
        raw_values.append(val)

    raw_dates = []
    for val, _ in calc.argument_values([dates_node], sheet, empty=True):
        calc.check()
        if isinstance(val, FormulaError):
            raise val
        raw_dates.append(val)

    if not raw_values or len(raw_values) != len(raw_dates):
        raise FormulaError("#NUM!", "Values and dates must have the same non-zero length")

    values: list[float] = []
    for val in raw_values:
        calc.check()
        if val is None:
            values.append(0.0)
        elif type(val) is bool or isinstance(val, str):
            raise FormulaError("#VALUE!", "Cash flow values must be numeric")
        else:
            values.append(to_number(val, allow_text=False))

    day_dates = []
    for val in raw_dates:
        calc.check()
        if type(val) is bool:
            raise FormulaError("#VALUE!", "Date values cannot be Boolean")
        _, day_date = to_date_serial(val)
        day_dates.append(day_date)

    d0 = day_dates[0]
    year_fracs: list[float] = []
    for day_date in day_dates:
        diff = (day_date - d0).days
        if diff < 0:
            raise FormulaError("#NUM!", "Dates cannot precede the starting date")
        year_fracs.append(diff / 365.0)
    return values, year_fracs


def _dollar_scale(frac_int: int) -> int:
    scale = 1
    while scale < frac_int:
        scale *= 10
    return scale


# ---------------------------------------------------------------------------
# Registered Financial Functions (27)
# ---------------------------------------------------------------------------

@register_function(
    "PV",
    min_args=3,
    max_args=5,
    signature="PV(rate, nper, pmt, [fv], [type])",
    summary="Returns the present value of a loan or an investment, based on a constant interest rate.",
    rules="Solves PV*(1+r)^n + PMT*(1+r*type)*(((1+r)^n - 1)/r) + FV = 0 (or PV + PMT*n + FV = 0 when rate = 0). Defaults: fv=0, type=0.",
    category="Financial",
    example=("=ROUND(PV(0.08/12, 20*12, 500, 0, 0), 2)", -59777.15),
)
def _fn_pv(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    nper = _opt_number(calc, args, 1, sheet, 0.0)
    pmt = _opt_number(calc, args, 2, sheet, 0.0)
    fv = _opt_number(calc, args, 3, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 4, sheet, 0.0))
    return _pv_core(rate, nper, pmt, fv, pay_type)


@register_function(
    "FV",
    min_args=3,
    max_args=5,
    signature="FV(rate, nper, pmt, [pv], [type])",
    summary="Returns the future value of an investment based on periodic, constant payments and a constant interest rate.",
    rules="Solves PV*(1+r)^n + PMT*(1+r*type)*(((1+r)^n - 1)/r) + FV = 0 (or PV + PMT*n + FV = 0 when rate = 0). Defaults: pv=0, type=0.",
    category="Financial",
    example=("=ROUND(FV(0.06/12, 10, -200, -500, 1), 2)", 2581.4),
)
def _fn_fv(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    nper = _opt_number(calc, args, 1, sheet, 0.0)
    pmt = _opt_number(calc, args, 2, sheet, 0.0)
    pv = _opt_number(calc, args, 3, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 4, sheet, 0.0))
    return _fv_core(rate, nper, pmt, pv, pay_type)


@register_function(
    "PMT",
    min_args=3,
    max_args=5,
    signature="PMT(rate, nper, pv, [fv], [type])",
    summary="Calculates the payment for a loan based on constant payments and a constant interest rate.",
    rules="Returns #DIV/0! when nper is 0. Defaults: fv=0, type=0 (end of period); nonzero type denotes beginning of period.",
    category="Financial",
    example=("=ROUND(PMT(0.08/12, 10, 10000), 2)", -1037.03),
)
def _fn_pmt(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    nper = _opt_number(calc, args, 1, sheet, 0.0)
    pv = _opt_number(calc, args, 2, sheet, 0.0)
    fv = _opt_number(calc, args, 3, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 4, sheet, 0.0))
    return _pmt_core(rate, nper, pv, fv, pay_type)


@register_function(
    "IPMT",
    min_args=4,
    max_args=6,
    signature="IPMT(rate, per, nper, pv, [fv], [type])",
    summary="Returns the interest payment for a given period for an investment based on periodic, constant payments and a constant interest rate.",
    rules="Requires 1 <= per <= nper (#NUM! otherwise). When type = 1 and per = 1, interest payment is 0. Always satisfies IPMT + PPMT = PMT.",
    category="Financial",
    example=("=ROUND(IPMT(0.1/12, 1, 3*12, 8000), 2)", -66.67),
)
def _fn_ipmt(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    per = _opt_number(calc, args, 1, sheet, 0.0)
    nper = _opt_number(calc, args, 2, sheet, 0.0)
    pv = _opt_number(calc, args, 3, sheet, 0.0)
    fv = _opt_number(calc, args, 4, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 5, sheet, 0.0))
    return _ipmt_core(rate, per, nper, pv, fv, pay_type)


@register_function(
    "PPMT",
    min_args=4,
    max_args=6,
    signature="PPMT(rate, per, nper, pv, [fv], [type])",
    summary="Returns the payment on the principal for a given period for an investment based on periodic, constant payments and a constant interest rate.",
    rules="Requires 1 <= per <= nper (#NUM! otherwise). Always satisfies IPMT + PPMT = PMT.",
    category="Financial",
    example=("=ROUND(PPMT(0.1/12, 1, 2*12, 2000), 2)", -75.62),
)
def _fn_ppmt(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    per = _opt_number(calc, args, 1, sheet, 0.0)
    nper = _opt_number(calc, args, 2, sheet, 0.0)
    pv = _opt_number(calc, args, 3, sheet, 0.0)
    fv = _opt_number(calc, args, 4, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 5, sheet, 0.0))
    return _ppmt_core(rate, per, nper, pv, fv, pay_type)


def _validate_cum_args(calc, args, sheet) -> tuple[float, int, float, int, int, int]:
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    nper_raw = _opt_number(calc, args, 1, sheet, 0.0)
    pv = _opt_number(calc, args, 2, sheet, 0.0)
    start_raw = _opt_number(calc, args, 3, sheet, 0.0)
    end_raw = _opt_number(calc, args, 4, sheet, 0.0)
    type_raw = _opt_number(calc, args, 5, sheet, 0.0)

    nper = math.trunc(nper_raw)
    start = math.trunc(start_raw)
    end = math.trunc(end_raw)

    if rate <= 0.0 or nper <= 0 or pv <= 0.0:
        raise FormulaError("#NUM!", "rate, nper, and pv must be positive")
    if type_raw not in (0.0, 1.0):
        raise FormulaError("#NUM!", "type must be 0 or 1")
    if start < 1 or end < 1 or start > end or end > nper:
        raise FormulaError("#NUM!", "start_period and end_period must satisfy 1 <= start <= end <= nper")
    return rate, nper, pv, start, end, int(type_raw)


@register_function(
    "CUMIPMT",
    min_args=6,
    max_args=6,
    signature="CUMIPMT(rate, nper, pv, start_period, end_period, type)",
    summary="Returns the cumulative interest paid on a loan between start_period and end_period.",
    rules="Requires rate > 0, nper > 0, pv > 0, type in {0, 1}, and 1 <= start_period <= end_period <= nper (truncated to integers), else #NUM!.",
    category="Financial",
    example=("=ROUND(CUMIPMT(0.09/12, 30*12, 125000, 13, 24, 0), 2)", -11135.23),
)
def _fn_cumipmt(calc, args, sheet):
    rate, nper, pv, start, end, pay_type = _validate_cum_args(calc, args, sheet)
    if end - start <= 4096:
        terms = []
        for idx, per in enumerate(range(start, end + 1)):
            if idx % 64 == 0:
                calc.check()
            terms.append(_ipmt_core(rate, float(per), float(nper), pv, 0.0, pay_type))
        return _finite(math.fsum(terms))
    pmt = _pmt_core(rate, float(nper), pv, 0.0, pay_type)
    if pay_type == 0:
        cum_princ = _fv_core(rate, float(start - 1), pmt, pv, 0) - _fv_core(rate, float(end), pmt, pv, 0)
    else:
        b_prev = pv if start == 1 else -_fv_core(rate, float(start - 2), pmt, pv + pmt, 0)
        b_end = -_fv_core(rate, float(end - 1), pmt, pv + pmt, 0)
        cum_princ = b_end - b_prev
    return _finite((end - start + 1) * pmt - cum_princ)


@register_function(
    "CUMPRINC",
    min_args=6,
    max_args=6,
    signature="CUMPRINC(rate, nper, pv, start_period, end_period, type)",
    summary="Returns the cumulative principal paid on a loan between start_period and end_period.",
    rules="Requires rate > 0, nper > 0, pv > 0, type in {0, 1}, and 1 <= start_period <= end_period <= nper (truncated to integers), else #NUM!.",
    category="Financial",
    example=("=ROUND(CUMPRINC(0.09/12, 30*12, 125000, 13, 24, 0), 2)", -934.11),
)
def _fn_cumprinc(calc, args, sheet):
    rate, nper, pv, start, end, pay_type = _validate_cum_args(calc, args, sheet)
    if end - start <= 4096:
        terms = []
        for idx, per in enumerate(range(start, end + 1)):
            if idx % 64 == 0:
                calc.check()
            terms.append(_ppmt_core(rate, float(per), float(nper), pv, 0.0, pay_type))
        return _finite(math.fsum(terms))
    pmt = _pmt_core(rate, float(nper), pv, 0.0, pay_type)
    if pay_type == 0:
        return _finite(_fv_core(rate, float(start - 1), pmt, pv, 0) - _fv_core(rate, float(end), pmt, pv, 0))
    b_prev = pv if start == 1 else -_fv_core(rate, float(start - 2), pmt, pv + pmt, 0)
    b_end = -_fv_core(rate, float(end - 1), pmt, pv + pmt, 0)
    return _finite(b_end - b_prev)


@register_function(
    "NPER",
    min_args=3,
    max_args=5,
    signature="NPER(rate, pmt, pv, [fv], [type])",
    summary="Returns the number of periods for an investment based on periodic, constant payments and a constant interest rate.",
    rules="Returns -(pv + fv) / pmt when rate = 0 (#DIV/0! if pmt = 0). Requires rate > -1 and a valid positive logarithm ratio when rate <> 0 (#NUM! otherwise).",
    category="Financial",
    example=("=ROUND(NPER(0.12/12, -100, -1000, 10000, 1), 2)", 59.67),
)
def _fn_nper(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    pmt = _opt_number(calc, args, 1, sheet, 0.0)
    pv = _opt_number(calc, args, 2, sheet, 0.0)
    fv = _opt_number(calc, args, 3, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 4, sheet, 0.0))

    if rate == 0.0:
        if pmt == 0.0:
            raise FormulaError("#DIV/0!", "NPER requires non-zero pmt when rate is 0")
        return _finite(-(pv + fv) / pmt)
    if rate <= -1.0:
        raise FormulaError("#NUM!", "NPER requires rate > -1")
    p = pmt * (1.0 + rate * pay_type) / rate
    denom = pv + p
    if denom == 0.0:
        raise FormulaError("#NUM!", "NPER has no finite solution for the given cash flows")
    ratio = (p - fv) / denom
    if ratio <= 0.0:
        raise FormulaError("#NUM!", "NPER requires a positive compound factor")
    return _finite(math.log(ratio) / math.log1p(rate))


@register_function(
    "RATE",
    min_args=3,
    max_args=6,
    signature="RATE(nper, pmt, pv, [fv], [type], [guess])",
    summary="Returns the interest rate per period of an annuity.",
    rules="Solves the TVM equation via bounded Newton-Raphson with bracketed Brent fallback (<= 200 iterations). Requires nper > 0; returns #NUM! if no root converges.",
    category="Financial",
    example=("=ROUND(RATE(4*12, -200, 8000), 4)", 0.0077),
)
def _fn_rate(calc, args, sheet):
    nper = _opt_number(calc, args, 0, sheet, 0.0)
    pmt = _opt_number(calc, args, 1, sheet, 0.0)
    pv = _opt_number(calc, args, 2, sheet, 0.0)
    fv = _opt_number(calc, args, 3, sheet, 0.0)
    pay_type = _pay_type(_opt_number(calc, args, 4, sheet, 0.0))
    guess = _opt_number(calc, args, 5, sheet, 0.1)

    if nper <= 0.0:
        raise FormulaError("#NUM!", "RATE requires nper > 0")
    scale = max(abs(pv), abs(pmt), abs(fv))
    if scale == 0.0:
        raise FormulaError("#NUM!", "RATE requires at least one non-zero cash flow")

    if pmt == 0.0:
        if pv == 0.0:
            raise FormulaError("#NUM!", "RATE requires non-zero pv when pmt is 0")
        ratio = -fv / pv
        if ratio <= 0.0:
            raise FormulaError("#NUM!", "RATE has no real solution for the given pv and fv")
        return _finite(math.expm1(math.log(ratio) / nper))

    # Scale cash flows so max(|pv|, |pmt|, |fv|) == 1.0 for scale invariance.
    s_pv = pv / scale
    s_pmt = pmt / scale
    s_fv = fv / scale

    def eval_rate(r: float):
        if r <= -1.0:
            return None, None
        ln1p = math.log1p(r)
        ln_g = nper * ln1p
        # Smooth Taylor expansion around r = 0 when |r| is tiny and |n*r| is small
        if abs(r) < 1e-6 and abs(ln_g) < 1e-3:
            n = nper
            n1 = n - 1.0
            n2 = n - 2.0
            n3 = n - 3.0
            g = 1.0 + n * r + 0.5 * n * n1 * r * r + (n * n1 * n2 / 6.0) * (r ** 3)
            dg = n + n * n1 * r + 0.5 * n * n1 * n2 * r * r
            a = n + 0.5 * n * n1 * r + (n * n1 * n2 / 6.0) * r * r + (n * n1 * n2 * n3 / 24.0) * (r ** 3)
            da = 0.5 * n * n1 + (n * n1 * n2 / 3.0) * r + (n * n1 * n2 * n3 / 8.0) * r * r
            y = s_pv * g + s_pmt * (1.0 + r * pay_type) * a + s_fv
            dy = s_pv * dg + s_pmt * (pay_type * a + (1.0 + r * pay_type) * da)
            return y, dy
        if r > 0.0:
            # Overflow-free formulation: divide TVM equation by (1+r)^n > 0
            if ln_g > 745.1332191019412:
                inv_g = 0.0
                d_inv_g = 0.0
                one_minus_inv_g = 1.0
            else:
                inv_g = math.exp(-ln_g)
                d_inv_g = -nper * inv_g / (1.0 + r)
                one_minus_inv_g = -math.expm1(-ln_g)
            b = one_minus_inv_g / r
            db = (-d_inv_g - b) / r
            y = s_pv + s_pmt * (1.0 + r * pay_type) * b + s_fv * inv_g
            dy = s_pmt * (pay_type * b + (1.0 + r * pay_type) * db) + s_fv * d_inv_g
            return y, dy
        # -1 < r < 0: ln_g < 0, so exp(ln_g) in (0, 1) never overflows
        if ln_g < -745.1332191019412:
            g = 0.0
            dg = 0.0
            g_minus_1 = -1.0
        else:
            g = math.exp(ln_g)
            dg = nper * g / (1.0 + r)
            g_minus_1 = math.expm1(ln_g)
        a = g_minus_1 / r
        da = (dg - a) / r
        y = s_pv * g + s_pmt * (1.0 + r * pay_type) * a + s_fv
        dy = s_pv * dg + s_pmt * (pay_type * a + (1.0 + r * pay_type) * da)
        return y, dy

    res_tol = 1e-8 * max(1.0, abs(s_pv) + abs(s_fv) + abs(s_pmt) * min(nper, 1e6))
    return _solve_rate_root(
        calc,
        eval_rate,
        guess,
        residual_tol=res_tol,
        max_iters=200,
        error_message="RATE failed to converge to a valid interest rate",
    )


@register_function(
    "ISPMT",
    min_args=4,
    max_args=4,
    signature="ISPMT(rate, per, nper, pv)",
    summary="Calculates the interest paid during a specific period of an investment with even principal payments.",
    rules="Computes pv * rate * (per / nper - 1). Returns #DIV/0! when nper is 0.",
    category="Financial",
    example=("=ISPMT(0.1, 1, 4, 1000)", -75.0),
)
def _fn_ispmt(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    per = _opt_number(calc, args, 1, sheet, 0.0)
    nper = _opt_number(calc, args, 2, sheet, 0.0)
    pv = _opt_number(calc, args, 3, sheet, 0.0)
    if nper == 0.0:
        raise FormulaError("#DIV/0!", "ISPMT requires non-zero nper")
    return _finite(pv * rate * (per / nper - 1.0))


@register_function(
    "NPV",
    min_args=2,
    max_args=None,
    signature="NPV(rate, value1, [value2], ...)",
    summary="Calculates the net present value of an investment by using a discount rate and a series of future payments and income.",
    rules="Discounts value1 at period 1 (not 0), value2 at period 2, etc. Returns #DIV/0! if rate = -1. Skips text, Booleans, and blanks in ranges.",
    category="Financial",
    array_lifting=False,
    example=("=ROUND(NPV(0.1, -10000, 3000, 4200, 6800), 2)", 1188.44),
)
def _fn_npv(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    if rate == -1.0:
        raise FormulaError("#DIV/0!", "NPV discount rate cannot be -1")
    value_args = [("literal", 0.0) if arg[0] == "missing" else arg for arg in args[1:]]
    values = list(iter_numbers(calc, value_args, sheet))
    if not values:
        return 0.0
    factor = 1.0 + rate
    # Horner evaluation from last cash flow to first: sum_{i=1}^n v_i / (1 + rate)^i
    acc = 0.0
    for idx, val in enumerate(reversed(values)):
        if idx % 64 == 0:
            calc.check()
        acc = (acc + val) / factor
        if not math.isfinite(acc):
            raise FormulaError("#NUM!", "NPV exceeded the finite numeric range")
    return _finite(acc)


@register_function(
    "IRR",
    min_args=1,
    max_args=2,
    signature="IRR(values, [guess])",
    summary="Returns the internal rate of return for a series of cash flows represented by the numbers in values.",
    rules="Requires at least one positive and one negative cash flow (#NUM! otherwise). Uses bounded Newton-Raphson with bracketed Brent fallback (<= 200 iterations).",
    category="Financial",
    array_lifting=False,
    example={
        "formula": "=ROUND(IRR(B1:B6), 4)",
        "result": 0.0866,
        "inputs": [
            {"row": 1, "col": 2, "source": "-70000"},
            {"row": 2, "col": 2, "source": "12000"},
            {"row": 3, "col": 2, "source": "15000"},
            {"row": 4, "col": 2, "source": "18000"},
            {"row": 5, "col": 2, "source": "21000"},
            {"row": 6, "col": 2, "source": "26000"},
        ],
    },
)
def _fn_irr(calc, args, sheet):
    values = list(iter_numbers(calc, [args[0]], sheet))
    guess = _opt_number(calc, args, 1, sheet, 0.1)

    has_pos = any(v > 0.0 for v in values)
    has_neg = any(v < 0.0 for v in values)
    if not (has_pos and has_neg):
        raise FormulaError("#NUM!", "IRR requires at least one positive and one negative cash flow")

    # Strip leading and trailing zeros: preserves all roots for r > -1 and prevents q=0 / u=0 degeneracy
    lo = 0
    while lo < len(values) and values[lo] == 0.0:
        lo += 1
    hi = len(values) - 1
    while hi >= lo and values[hi] == 0.0:
        hi -= 1
    trimmed = values[lo : hi + 1]
    scale = max(abs(v) for v in trimmed)
    coeffs = [v / scale for v in trimmed]
    n = len(coeffs)

    def eval_irr(r: float):
        if r <= -1.0:
            return None, None
        if r >= 0.0:
            # P(u) = sum_{i=0}^{n-1} c_i * u^i with u = 1/(1+r) in (0, 1]
            u = 1.0 / (1.0 + r)
            p = coeffs[n - 1]
            dp_du = 0.0
            for idx in range(n - 2, -1, -1):
                if idx % 64 == 0:
                    calc.check()
                dp_du = dp_du * u + p
                p = p * u + coeffs[idx]
            # dP/dr = P'(u) * du/dr = -u^2 * P'(u)
            return p, -(u * u) * dp_du
        # -1 < r < 0: Q(q) = sum_{i=0}^{n-1} c_i * q^{n-1-i} with q = 1 + r in (0, 1)
        q = 1.0 + r
        val = coeffs[0]
        dval = 0.0
        for idx in range(1, n):
            if idx % 64 == 0:
                calc.check()
            dval = dval * q + val
            val = val * q + coeffs[idx]
        # dQ/dr = dQ/dq
        return val, dval

    res_tol = 1e-8 * sum(abs(c) for c in coeffs)
    return _solve_rate_root(
        calc,
        eval_irr,
        guess,
        residual_tol=res_tol,
        max_iters=200,
        error_message="IRR failed to converge",
    )


@register_function(
    "MIRR",
    min_args=3,
    max_args=3,
    signature="MIRR(values, finance_rate, reinvest_rate)",
    summary="Returns the modified internal rate of return for a series of periodic cash flows.",
    rules="Requires at least one positive and one negative cash flow (#DIV/0! otherwise). Returns #DIV/0! if finance_rate or reinvest_rate equals -1.",
    category="Financial",
    array_lifting=False,
    example={
        "formula": "=ROUND(MIRR(B1:B6, 0.1, 0.12), 4)",
        "result": 0.1261,
        "inputs": [
            {"row": 1, "col": 2, "source": "-120000"},
            {"row": 2, "col": 2, "source": "39000"},
            {"row": 3, "col": 2, "source": "30000"},
            {"row": 4, "col": 2, "source": "21000"},
            {"row": 5, "col": 2, "source": "37000"},
            {"row": 6, "col": 2, "source": "46000"},
        ],
    },
)
def _fn_mirr(calc, args, sheet):
    values = list(iter_numbers(calc, [args[0]], sheet))
    finance_rate = _opt_number(calc, args, 1, sheet, 0.0)
    reinvest_rate = _opt_number(calc, args, 2, sheet, 0.0)

    has_pos = any(v > 0.0 for v in values)
    has_neg = any(v < 0.0 for v in values)
    if not (has_pos and has_neg):
        raise FormulaError("#DIV/0!", "MIRR requires at least one positive and one negative cash flow")
    if finance_rate == -1.0 or reinvest_rate == -1.0:
        raise FormulaError("#DIV/0!", "MIRR rates cannot be -1")

    n = len(values)
    # FV of positive cash flows compounded to period n - 1 at reinvest_rate
    reinvest_factor = 1.0 + reinvest_rate
    fv_pos = 0.0
    for idx, val in enumerate(values):
        if idx % 64 == 0:
            calc.check()
        fv_pos = fv_pos * reinvest_factor + (val if val > 0.0 else 0.0)
        if not math.isfinite(fv_pos):
            raise FormulaError("#NUM!", "MIRR future value overflow")

    # PV of negative cash flows discounted to period 0 at finance_rate (Horner from back)
    finance_factor = 1.0 + finance_rate
    pv_neg = 0.0
    for idx in range(n - 1, -1, -1):
        if idx % 64 == 0:
            calc.check()
        val = values[idx]
        neg_part = -val if val < 0.0 else 0.0
        pv_neg = pv_neg / finance_factor + neg_part
        if not math.isfinite(pv_neg):
            raise FormulaError("#NUM!", "MIRR present value overflow")

    if pv_neg == 0.0:
        raise FormulaError("#DIV/0!", "MIRR discounted negative cash flow is zero")
    ratio = fv_pos / pv_neg
    if ratio < 0.0:
        raise FormulaError("#NUM!", "MIRR ratio is negative")
    if ratio == 0.0:
        return -1.0
    return _finite(math.expm1(math.log(ratio) / (n - 1)))


@register_function(
    "XNPV",
    min_args=3,
    max_args=3,
    signature="XNPV(rate, values, dates)",
    summary="Returns the net present value for a schedule of cash flows that is not necessarily periodic.",
    rules="Uses 365-day year exponent (d_i - d_0) / 365. Returns #NUM! if rate <= -1, lengths differ, or any date precedes the first date.",
    category="Financial",
    array_lifting=False,
    example={
        "formula": "=ROUND(XNPV(0.09, B1:B5, C1:C5), 2)",
        "result": 2086.65,
        "inputs": [
            {"row": 1, "col": 2, "source": "-10000"},
            {"row": 2, "col": 2, "source": "2750"},
            {"row": 3, "col": 2, "source": "4250"},
            {"row": 4, "col": 2, "source": "3250"},
            {"row": 5, "col": 2, "source": "2750"},
            {"row": 1, "col": 3, "source": "=DATE(2008,1,1)"},
            {"row": 2, "col": 3, "source": "=DATE(2008,3,1)"},
            {"row": 3, "col": 3, "source": "=DATE(2008,10,30)"},
            {"row": 4, "col": 3, "source": "=DATE(2009,2,15)"},
            {"row": 5, "col": 3, "source": "=DATE(2009,4,1)"},
        ],
    },
)
def _fn_xnpv(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    values, year_fracs = _extract_xnpv_series(calc, args[1], args[2], sheet)
    if rate <= -1.0:
        raise FormulaError("#NUM!", "XNPV requires rate > -1")
    ln1p = math.log1p(rate)
    terms = []
    for idx, (val, t) in enumerate(zip(values, year_fracs)):
        if idx % 64 == 0:
            calc.check()
        if val == 0.0:
            continue
        exponent = -t * ln1p
        if exponent > 709.782712893384:
            raise FormulaError("#NUM!", "XNPV term exceeds the finite range")
        if exponent < -745.1332191019412:
            continue
        terms.append(val * math.exp(exponent))
    return _finite(math.fsum(terms))


@register_function(
    "XIRR",
    min_args=2,
    max_args=3,
    signature="XIRR(values, dates, [guess])",
    summary="Returns the internal rate of return for a schedule of cash flows that is not necessarily periodic.",
    rules="Uses 365-day year exponent (d_i - d_0) / 365 with bounded Newton-Raphson + Brent fallback (<= 200 iterations). Returns #NUM! if lengths differ, any date precedes d_0, no sign change exists, or solver fails to converge.",
    category="Financial",
    array_lifting=False,
    example={
        "formula": "=ROUND(XIRR(B1:B5, C1:C5), 4)",
        "result": 0.3734,
        "inputs": [
            {"row": 1, "col": 2, "source": "-10000"},
            {"row": 2, "col": 2, "source": "2750"},
            {"row": 3, "col": 2, "source": "4250"},
            {"row": 4, "col": 2, "source": "3250"},
            {"row": 5, "col": 2, "source": "2750"},
            {"row": 1, "col": 3, "source": "=DATE(2008,1,1)"},
            {"row": 2, "col": 3, "source": "=DATE(2008,3,1)"},
            {"row": 3, "col": 3, "source": "=DATE(2008,10,30)"},
            {"row": 4, "col": 3, "source": "=DATE(2009,2,15)"},
            {"row": 5, "col": 3, "source": "=DATE(2009,4,1)"},
        ],
    },
)
def _fn_xirr(calc, args, sheet):
    values, year_fracs = _extract_xnpv_series(calc, args[0], args[1], sheet)
    guess = _opt_number(calc, args, 2, sheet, 0.1)

    has_pos = any(v > 0.0 for v in values)
    has_neg = any(v < 0.0 for v in values)
    if not (has_pos and has_neg):
        raise FormulaError("#NUM!", "XIRR requires at least one positive and one negative cash flow")

    max_t = max(year_fracs)
    if max_t == 0.0:
        raise FormulaError("#NUM!", "XIRR requires at least two distinct dates")

    scale = max(abs(v) for v in values)
    norm_vals = [v / scale for v in values]

    def eval_xirr(r: float):
        if r <= -1.0:
            return None, None
        ln1p = math.log1p(r)
        # Shift exponents by t_ref so every exponent <= 0 (overflow-free on all r > -1)
        t_ref = max_t if ln1p < 0.0 else 0.0
        inv_one_plus_r = 1.0 / (1.0 + r)
        f_terms = []
        df_terms = []
        for idx, (val, t) in enumerate(zip(norm_vals, year_fracs)):
            if idx % 64 == 0:
                calc.check()
            if val == 0.0:
                continue
            dt = t - t_ref
            exponent = -dt * ln1p
            if exponent < -745.1332191019412:
                continue
            w = val * math.exp(exponent)
            f_terms.append(w)
            df_terms.append(-dt * w)
        return math.fsum(f_terms), math.fsum(df_terms) * inv_one_plus_r

    res_tol = 1e-8 * sum(abs(v) for v in norm_vals)
    return _solve_rate_root(
        calc,
        eval_xirr,
        guess,
        residual_tol=res_tol,
        max_iters=200,
        error_message="XIRR failed to converge",
    )


@register_function(
    "FVSCHEDULE",
    min_args=2,
    max_args=2,
    signature="FVSCHEDULE(principal, schedule)",
    summary="Returns the future value of an initial principal after applying a series of compound interest rates.",
    rules="Compounds principal by (1 + r_i) for each entry in schedule. Blank cells are treated as 0; text or Booleans in schedule return #VALUE!.",
    category="Financial",
    array_lifting=False,
    example={
        "formula": "=ROUND(FVSCHEDULE(1, B1:B3), 5)",
        "result": 1.33089,
        "inputs": [
            {"row": 1, "col": 2, "source": "0.09"},
            {"row": 2, "col": 2, "source": "0.11"},
            {"row": 3, "col": 2, "source": "0.1"},
        ],
    },
)
def _fn_fvschedule(calc, args, sheet):
    principal = _opt_number(calc, args, 0, sheet, 0.0)
    result = float(principal)
    for idx, (val, _) in enumerate(calc.argument_values([args[1]], sheet, empty=False)):
        if idx % 64 == 0:
            calc.check()
        if isinstance(val, FormulaError):
            raise val
        if val is None:
            continue
        if type(val) is bool or isinstance(val, str):
            raise FormulaError("#VALUE!", "FVSCHEDULE schedule must contain only numbers or blanks")
        rate = to_number(val, allow_text=False)
        result *= 1.0 + rate
        if not math.isfinite(result):
            raise FormulaError("#NUM!", "FVSCHEDULE exceeded the finite numeric range")
    return _finite(result)


@register_function(
    "SLN",
    min_args=3,
    max_args=3,
    signature="SLN(cost, salvage, life)",
    summary="Returns the straight-line depreciation of an asset for one period.",
    rules="Computes (cost - salvage) / life. Returns #DIV/0! if life is 0.",
    category="Financial",
    example=("=SLN(30000, 7500, 10)", 2250.0),
)
def _fn_sln(calc, args, sheet):
    cost = _opt_number(calc, args, 0, sheet, 0.0)
    salvage = _opt_number(calc, args, 1, sheet, 0.0)
    life = _opt_number(calc, args, 2, sheet, 0.0)
    if life == 0.0:
        raise FormulaError("#DIV/0!", "SLN requires non-zero life")
    return _finite((cost - salvage) / life)


@register_function(
    "SYD",
    min_args=4,
    max_args=4,
    signature="SYD(cost, salvage, life, per)",
    summary="Returns the sum-of-years' digits depreciation of an asset for a specified period.",
    rules="Computes (cost - salvage) * (life - per + 1) * 2 / (life * (life + 1)). Requires life > 0 and 0 < per <= life (#NUM! otherwise).",
    category="Financial",
    example=("=ROUND(SYD(30000, 7500, 10, 1), 2)", 4090.91),
)
def _fn_syd(calc, args, sheet):
    cost = _opt_number(calc, args, 0, sheet, 0.0)
    salvage = _opt_number(calc, args, 1, sheet, 0.0)
    life = _opt_number(calc, args, 2, sheet, 0.0)
    per = _opt_number(calc, args, 3, sheet, 0.0)
    if life <= 0.0 or per <= 0.0 or per > life:
        raise FormulaError("#NUM!", "SYD requires life > 0 and 0 < per <= life")
    return _finite((cost - salvage) * (life - per + 1.0) * 2.0 / (life * (life + 1.0)))


@register_function(
    "DB",
    min_args=4,
    max_args=5,
    signature="DB(cost, salvage, life, period, [month])",
    summary="Returns the depreciation of an asset for a specified period using the fixed-declining balance method.",
    rules="Rounds depreciation rate to 3 decimal places per Excel specification. Handles partial first and final years via month (1..12, default 12). Returns #NUM! on invalid domain.",
    category="Financial",
    example=("=ROUND(DB(1000000, 100000, 6, 1, 7), 2)", 186083.33),
)
def _fn_db(calc, args, sheet):
    cost = _opt_number(calc, args, 0, sheet, 0.0)
    salvage = _opt_number(calc, args, 1, sheet, 0.0)
    life = _opt_number(calc, args, 2, sheet, 0.0)
    period = _opt_number(calc, args, 3, sheet, 0.0)
    month = _opt_number(calc, args, 4, sheet, 12.0)

    if cost < 0.0 or salvage < 0.0 or life <= 0.0 or period < 1.0:
        raise FormulaError("#NUM!", "DB requires cost >= 0, salvage >= 0, life > 0, and period >= 1")
    if month < 1.0 or month > 12.0:
        raise FormulaError("#NUM!", "DB month must be between 1 and 12")
    month_int = math.trunc(month)
    period_int = math.trunc(period)
    max_period = life if month_int == 12 else life + 1.0
    if period_int > max_period:
        raise FormulaError("#NUM!", "DB period exceeds asset depreciation span")
    if cost == 0.0:
        return 0.0

    rate = round(1.0 - (salvage / cost) ** (1.0 / life), 3)
    if period_int == 1:
        return _finite(cost * rate * month_int / 12.0)
    rem_after_first = cost * (1.0 - rate * month_int / 12.0)
    if period_int <= life:
        return _finite(rem_after_first * ((1.0 - rate) ** (period_int - 2)) * rate)
    # Partial final year (period_int == life + 1 when month_int < 12)
    return _finite(rem_after_first * ((1.0 - rate) ** (period_int - 2)) * rate * (12.0 - month_int) / 12.0)


@register_function(
    "DDB",
    min_args=4,
    max_args=5,
    signature="DDB(cost, salvage, life, period, [factor])",
    summary="Returns the depreciation of an asset for a specified period using the double-declining balance method or another specified factor.",
    rules="Requires cost >= 0, salvage >= 0, life > 0, 0 < period <= life, and factor > 0 (default 2), else #NUM!. Never depreciates below salvage value.",
    category="Financial",
    example=("=DDB(2400, 300, 10, 1, 2)", 480.0),
)
def _fn_ddb(calc, args, sheet):
    cost = _opt_number(calc, args, 0, sheet, 0.0)
    salvage = _opt_number(calc, args, 1, sheet, 0.0)
    life = _opt_number(calc, args, 2, sheet, 0.0)
    period = _opt_number(calc, args, 3, sheet, 0.0)
    factor = _opt_number(calc, args, 4, sheet, 2.0)

    if cost < 0.0 or salvage < 0.0 or life <= 0.0 or period <= 0.0 or period > life or factor <= 0.0:
        raise FormulaError("#NUM!", "DDB arguments are outside the valid domain")
    if cost == 0.0 or cost <= salvage:
        return 0.0

    rate = factor / life
    if rate >= 1.0:
        if period <= 1.0:
            return _finite(cost - salvage)
        return 0.0

    old_bv = cost * ((1.0 - rate) ** max(0.0, period - 1.0))
    new_bv = cost * ((1.0 - rate) ** period)
    dep = old_bv - max(new_bv, salvage)
    return _finite(max(0.0, dep))


def _vdb_ddb_period(cost: float, salvage: float, rate: float, period_index: int) -> float:
    """Declining-balance depreciation during integer period k (covering [k-1, k])."""
    if rate >= 1.0:
        return (cost - salvage) if period_index == 1 else 0.0
    old_bv = cost * ((1.0 - rate) ** (period_index - 1))
    if old_bv <= salvage:
        return 0.0
    new_bv = cost * ((1.0 - rate) ** period_index)
    return max(0.0, old_bv - max(new_bv, salvage))


@register_function(
    "VDB",
    min_args=5,
    max_args=7,
    signature="VDB(cost, salvage, life, start_period, end_period, [factor], [no_switch])",
    summary="Returns the depreciation of an asset for any period you specify, including partial periods, using the double-declining balance method or another factor.",
    rules="Requires cost >= 0, salvage >= 0, life > 0, 0 <= start_period <= end_period <= life, and factor > 0 (default 2). Switches to straight-line when no_switch is FALSE (default).",
    category="Financial",
    example=("=VDB(2400, 300, 10, 0, 0.875)", 420.0),
)
def _fn_vdb(calc, args, sheet):
    cost = _opt_number(calc, args, 0, sheet, 0.0)
    salvage = _opt_number(calc, args, 1, sheet, 0.0)
    life = _opt_number(calc, args, 2, sheet, 0.0)
    start_period = _opt_number(calc, args, 3, sheet, 0.0)
    end_period = _opt_number(calc, args, 4, sheet, 0.0)
    factor = _opt_number(calc, args, 5, sheet, 2.0)
    no_switch = _opt_bool(calc, args, 6, sheet, False)

    if (
        cost < 0.0
        or salvage < 0.0
        or life <= 0.0
        or start_period < 0.0
        or end_period < start_period
        or end_period > life
        or factor <= 0.0
    ):
        raise FormulaError("#NUM!", "VDB arguments are outside the valid domain")
    if cost == 0.0 or cost <= salvage or start_period == end_period:
        return 0.0

    rate = factor / life

    if no_switch:
        # O(1) exact piecewise-linear declining balance across fractional [start_period, end_period]
        s_floor = math.floor(start_period)
        e_floor = math.floor(end_period)
        if s_floor == e_floor:
            dep_k = _vdb_ddb_period(cost, salvage, rate, s_floor + 1)
            return _finite(dep_k * (end_period - start_period))
        total = 0.0
        s_ceil = math.ceil(start_period)
        if start_period < s_ceil:
            total += _vdb_ddb_period(cost, salvage, rate, s_floor + 1) * (s_ceil - start_period)
        if s_ceil < e_floor:
            if rate >= 1.0:
                if s_ceil == 0:
                    total += cost - salvage
            else:
                bv_s = max(salvage, cost * ((1.0 - rate) ** s_ceil))
                bv_e = max(salvage, cost * ((1.0 - rate) ** e_floor))
                total += max(0.0, bv_s - bv_e)
        if end_period > e_floor:
            total += _vdb_ddb_period(cost, salvage, rate, e_floor + 1) * (end_period - e_floor)
        return _finite(total)

    # no_switch == False: step period by period, switching to straight-line when SLN > DDB
    bv = cost
    total = 0.0
    switched = False
    sln_rate = 0.0
    last_k = math.ceil(end_period)

    for k in range(1, last_k + 1):
        if k % 64 == 0:
            calc.check()
        if bv <= salvage:
            break
        period_start = float(k - 1)
        period_end = min(float(k), life)
        period_len = period_end - period_start
        rem_life = life - period_start

        if not switched:
            ddb_full = min(bv * rate, bv - salvage)
            sln_full = (bv - salvage) / rem_life
            if sln_full > ddb_full:
                switched = True
                sln_rate = sln_full
                dep_per_unit = sln_rate
            else:
                dep_per_unit = ddb_full
        else:
            dep_per_unit = sln_rate

        # Once switched and past start_period, jump directly to end_period in O(1)
        if switched and period_start >= start_period:
            total += dep_per_unit * (end_period - period_start)
            break

        lo = max(start_period, period_start)
        hi = min(end_period, period_end)
        if hi > lo:
            total += dep_per_unit * (hi - lo)
        bv = max(salvage, bv - dep_per_unit * period_len)

    return _finite(total)


@register_function(
    "DOLLARDE",
    min_args=2,
    max_args=2,
    signature="DOLLARDE(fractional_dollar, fraction)",
    summary="Converts a dollar price expressed as a fraction into a dollar price expressed as a decimal number.",
    rules="Truncates fraction to an integer; returns #NUM! if fraction < 0 and #DIV/0! if 0 <= fraction < 1.",
    category="Financial",
    example=("=DOLLARDE(1.02, 16)", 1.125),
)
def _fn_dollarde(calc, args, sheet):
    frac_dollar = _opt_number(calc, args, 0, sheet, 0.0)
    fraction = _opt_number(calc, args, 1, sheet, 0.0)
    if fraction < 0.0:
        raise FormulaError("#NUM!", "DOLLARDE fraction must be nonnegative")
    frac_int = math.trunc(fraction)
    if frac_int < 1:
        raise FormulaError("#DIV/0!", "DOLLARDE fraction must be at least 1")
    scale = _dollar_scale(frac_int)
    d = Decimal(str(frac_dollar))
    int_part = int(d)
    frac_part = d - int_part
    result = float(Decimal(int_part) + frac_part * Decimal(scale) / Decimal(frac_int))
    return _finite(result)


@register_function(
    "DOLLARFR",
    min_args=2,
    max_args=2,
    signature="DOLLARFR(decimal_dollar, fraction)",
    summary="Converts a dollar price expressed as a decimal number into a dollar price expressed as a fraction.",
    rules="Truncates fraction to an integer; returns #NUM! if fraction < 0 and #DIV/0! if 0 <= fraction < 1.",
    category="Financial",
    example=("=DOLLARFR(1.125, 16)", 1.02),
)
def _fn_dollarfr(calc, args, sheet):
    dec_dollar = _opt_number(calc, args, 0, sheet, 0.0)
    fraction = _opt_number(calc, args, 1, sheet, 0.0)
    if fraction < 0.0:
        raise FormulaError("#NUM!", "DOLLARFR fraction must be nonnegative")
    frac_int = math.trunc(fraction)
    if frac_int < 1:
        raise FormulaError("#DIV/0!", "DOLLARFR fraction must be at least 1")
    scale = _dollar_scale(frac_int)
    d = Decimal(str(dec_dollar))
    int_part = int(d)
    frac_part = d - int_part
    result = float(Decimal(int_part) + frac_part * Decimal(frac_int) / Decimal(scale))
    return _finite(result)


@register_function(
    "EFFECT",
    min_args=2,
    max_args=2,
    signature="EFFECT(nominal_rate, npery)",
    summary="Returns the effective annual interest rate, given the nominal annual interest rate and the number of compounding periods per year.",
    rules="Truncates npery to an integer. Requires nominal_rate > 0 and npery >= 1 (#NUM! otherwise).",
    category="Financial",
    example=("=ROUND(EFFECT(0.0525, 4), 4)", 0.0535),
)
def _fn_effect(calc, args, sheet):
    nominal_rate = _opt_number(calc, args, 0, sheet, 0.0)
    npery = math.trunc(_opt_number(calc, args, 1, sheet, 0.0))
    if nominal_rate <= 0.0 or npery < 1:
        raise FormulaError("#NUM!", "EFFECT requires nominal_rate > 0 and npery >= 1")
    return _finite(math.expm1(npery * math.log1p(nominal_rate / npery)))


@register_function(
    "NOMINAL",
    min_args=2,
    max_args=2,
    signature="NOMINAL(effect_rate, npery)",
    summary="Returns the nominal annual interest rate, given the effective rate and the number of compounding periods per year.",
    rules="Truncates npery to an integer. Requires effect_rate > 0 and npery >= 1 (#NUM! otherwise).",
    category="Financial",
    example=("=ROUND(NOMINAL(0.053543, 4), 4)", 0.0525),
)
def _fn_nominal(calc, args, sheet):
    effect_rate = _opt_number(calc, args, 0, sheet, 0.0)
    npery = math.trunc(_opt_number(calc, args, 1, sheet, 0.0))
    if effect_rate <= 0.0 or npery < 1:
        raise FormulaError("#NUM!", "NOMINAL requires effect_rate > 0 and npery >= 1")
    return _finite(npery * math.expm1(math.log1p(effect_rate) / npery))


@register_function(
    "PDURATION",
    min_args=3,
    max_args=3,
    signature="PDURATION(rate, pv, fv)",
    summary="Returns the number of periods required by an investment to reach a specified value.",
    rules="Computes (LN(fv) - LN(pv)) / LN(1 + rate). Requires rate > 0, pv > 0, and fv > 0 (#NUM! otherwise).",
    category="Financial",
    xlfn="_xlfn.",
    example=("=ROUND(PDURATION(0.025, 2000, 2200), 2)", 3.86),
)
def _fn_pduration(calc, args, sheet):
    rate = _opt_number(calc, args, 0, sheet, 0.0)
    pv = _opt_number(calc, args, 1, sheet, 0.0)
    fv = _opt_number(calc, args, 2, sheet, 0.0)
    if rate <= 0.0 or pv <= 0.0 or fv <= 0.0:
        raise FormulaError("#NUM!", "PDURATION requires rate > 0, pv > 0, and fv > 0")
    return _finite(math.log(fv / pv) / math.log1p(rate))


@register_function(
    "RRI",
    min_args=3,
    max_args=3,
    signature="RRI(nper, pv, fv)",
    summary="Returns an equivalent interest rate for the growth of an investment.",
    rules="Computes (fv / pv) ^ (1 / nper) - 1. Requires nper > 0; returns 0 when pv = 0 and fv = 0, and #NUM! when pv = 0 with fv <> 0 or fv / pv < 0.",
    category="Financial",
    xlfn="_xlfn.",
    example=("=RRI(2, 100, 400)", 1.0),
)
def _fn_rri(calc, args, sheet):
    nper = _opt_number(calc, args, 0, sheet, 0.0)
    pv = _opt_number(calc, args, 1, sheet, 0.0)
    fv = _opt_number(calc, args, 2, sheet, 0.0)
    if nper <= 0.0:
        raise FormulaError("#NUM!", "RRI requires nper > 0")
    if pv == 0.0:
        if fv == 0.0:
            return 0.0
        raise FormulaError("#NUM!", "RRI requires non-zero pv when fv is non-zero")
    ratio = fv / pv
    if ratio < 0.0:
        raise FormulaError("#NUM!", "RRI requires pv and fv to have the same sign")
    if ratio == 0.0:
        return -1.0
    return _finite(math.expm1(math.log(ratio) / nper))
