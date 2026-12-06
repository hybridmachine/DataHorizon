# SPDX-License-Identifier: GPL-3.0-only
"""Phase 5B Excel Fixed-Income Securities, Coupon, French Depreciation & T-Bill functions (28 functions).

Implements ACCRINT, ACCRINTM, AMORDEGRC, AMORLINC, COUPDAYBS, COUPDAYS,
COUPDAYSNC, COUPNCD, COUPNUM, COUPPCD, DISC, DURATION, INTRATE, MDURATION,
ODDFPRICE, ODDFYIELD, ODDLPRICE, ODDLYIELD, PRICE, PRICEDISC, PRICEMAT,
RECEIVED, TBILLEQ, TBILLPRICE, TBILLYIELD, YIELD, YIELDDISC, and YIELDMAT
using Python stdlib only and shared day-count routines in ``formulas/daycount.py``.
"""

from datetime import date
import math

from ..temporal import Temporal
from .coercion import to_bool, to_int_trunc, to_number
from .daycount import add_months, days360, is_end_of_month, yearfrac
from .errors import FormulaError
from .fn_datetime import _date_arg
from .registry import register_function


# ---------------------------------------------------------------------------
# Shared scalar, date, basis, frequency, and schedule helpers
# ---------------------------------------------------------------------------

def _clean_number(value: float, label: str = "Result") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{label} is not finite")
    return 0.0 if value == 0 else float(value)


def _round_half_up_int(value: float) -> int:
    """Round nonnegative finite float to nearest integer (Excel half-away-from-zero)."""
    if not math.isfinite(value):
        raise FormulaError("#NUM!", "Non-finite depreciation value")
    if value >= 0:
        return math.floor(value + 0.5)
    return -math.floor(-value + 0.5)


def _num_arg(calc, node, sheet) -> float:
    return to_number(calc.scalar_value(node, sheet))


def _freq_arg(calc, node, sheet) -> int:
    freq = to_int_trunc(calc.scalar_value(node, sheet))
    if freq not in (1, 2, 4):
        raise FormulaError("#NUM!", f"Frequency must be 1, 2, or 4 (got {freq})")
    return freq


def _basis_arg(calc, args, idx: int, sheet, *, allow_basis_2: bool = True) -> int:
    if len(args) <= idx or args[idx][0] == "missing":
        return 0
    basis = to_int_trunc(calc.scalar_value(args[idx], sheet), minimum=0, maximum=4)
    if not allow_basis_2 and basis == 2:
        raise FormulaError("#NUM!", "Day-count basis 2 is not valid for this function")
    return basis


def _add_months_checked(d: date, months: int, *, eom: bool) -> date:
    try:
        return add_months(d, months, eom=eom)
    except ValueError as error:
        raise FormulaError("#NUM!", str(error)) from error


def _period_day_count(d1: date, d2: date, basis: int) -> float:
    """Day count between ``d1 <= d2`` under basis 0–4 (used inside coupon periods)."""
    if basis == 0:
        return float(days360(d1, d2, method=False))
    if basis == 4:
        return float(days360(d1, d2, method=True))
    return float((d2 - d1).days)


def _period_normal_length(p_start: date, p_end: date, frequency: int, basis: int) -> float:
    """Normal coupon period length ``E`` / ``NL`` in days under basis 0–4."""
    if basis == 1:
        return float((p_end - p_start).days)
    if basis == 3:
        return 365.0 / frequency
    return 360.0 / frequency


def _coupon_schedule(settlement: date, maturity: date, frequency: int) -> tuple[date, date, int]:
    """Return ``(pcd, ncd, num)`` stepping backward from ``maturity`` preserving EOM.

    ``pcd <= settlement < ncd <= maturity`` and ``num >= 1`` is the count of coupons
    payable strictly after ``settlement`` through ``maturity`` inclusive.
    """
    if settlement >= maturity:
        raise FormulaError("#NUM!", "Settlement date must be strictly before maturity date")
    step = 12 // frequency
    eom = is_end_of_month(maturity)

    # O(1) initial estimate of period index k such that c(k) <= settlement < c(k-1).
    month_diff = (maturity.year - settlement.year) * 12 + (maturity.month - settlement.month)
    k = max(1, month_diff // step)

    pcd = _add_months_checked(maturity, -k * step, eom=eom)
    while pcd > settlement:
        k += 1
        pcd = _add_months_checked(maturity, -k * step, eom=eom)

    while k > 1:
        cand = _add_months_checked(maturity, -(k - 1) * step, eom=eom)
        if cand <= settlement:
            k -= 1
            pcd = cand
        else:
            break

    ncd = _add_months_checked(maturity, -(k - 1) * step, eom=eom)
    return pcd, ncd, k


def _coupon_metrics(
    settlement: date,
    maturity: date,
    frequency: int,
    basis: int,
) -> tuple[date, date, int, float, float, float]:
    """Return ``(pcd, ncd, num, e_days, a_days, dsc_days)`` for regular coupon schedules."""
    pcd, ncd, num = _coupon_schedule(settlement, maturity, frequency)
    e_days = _period_normal_length(pcd, ncd, frequency, basis)
    a_days = _period_day_count(pcd, settlement, basis)
    if basis == 0:
        # Excel US 30/360 maintains A + DSC == E identically.
        dsc_days = e_days - a_days
    elif basis == 4:
        # Excel Euro 30E/360 maintains A + DSC == E (guard Feb-28 EOM overflow).
        dsc_days = max(0.0, e_days - a_days)
    else:
        dsc_days = float((ncd - settlement).days)
    return pcd, ncd, num, e_days, a_days, dsc_days


# ---------------------------------------------------------------------------
# Bond pricing, duration & bounded root-finding core
# ---------------------------------------------------------------------------

def _regular_price_and_deriv(
    yld: float,
    rate: float,
    redemption: float,
    frequency: int,
    num: int,
    e_days: float,
    a_days: float,
    dsc_days: float,
    calc,
) -> tuple[float, float]:
    """Compute ``(price, dprice/dyld)`` for a regular coupon bond (allows ``yld > -frequency``)."""
    coupon = 100.0 * rate / frequency
    d = dsc_days / e_days
    accrued = coupon * (a_days / e_days)

    if num == 1:
        denom = 1.0 + d * (yld / frequency)
        if denom <= 0.0:
            raise FormulaError("#NUM!", "Invalid yield for single-coupon bond")
        numer = redemption + coupon
        price = numer / denom - accrued
        dprice = -numer * (d / frequency) / (denom * denom)
        return price, dprice

    r = yld / frequency
    base = 1.0 + r
    if base <= 0.0:
        raise FormulaError("#NUM!", "Yield implies nonpositive discount base")

    if num <= 4000:
        # Direct summation avoids cancellation near r == 0 and gives exact derivative.
        log_base = math.log1p(r)
        pv_sum = 0.0
        wpv_sum = 0.0
        for k in range(num):
            if (k & 63) == 0:
                calc.check()
            t = k + d
            cf = coupon + (redemption if k == num - 1 else 0.0)
            exp_arg = -t * log_base
            if exp_arg < -745.0:
                continue
            if exp_arg > 709.0:
                raise FormulaError("#NUM!", "Discount factor overflow")
            pv = cf * math.exp(exp_arg)
            pv_sum += pv
            wpv_sum += t * pv
        price = pv_sum - accrued
        dprice = -wpv_sum / (frequency + yld)
        return price, dprice

    # Closed-form geometric series for very long horizons (N > 4000).
    log_base = math.log1p(r)
    exp_red = -(num - 1 + d) * log_base
    if exp_red > 709.0:
        raise FormulaError("#NUM!", "Discount factor overflow")
    red_pv = redemption * (0.0 if exp_red < -745.0 else math.exp(exp_red))
    red_dpv = -(num - 1 + d) * red_pv / (frequency + yld)

    if abs(r) < 1e-8:
        # Exact polynomial series around r = 0.
        s0 = float(num)
        s1 = num * d + num * (num - 1) / 2.0
        coupon_pv = coupon * (s0 - r * s1)
        coupon_dpv = -coupon * s1 / frequency
    else:
        exp_lead = (1.0 - d) * log_base
        exp_tail = -num * log_base
        if exp_lead > 709.0 or exp_tail > 709.0:
            raise FormulaError("#NUM!", "Discount factor overflow")
        one_minus_bn = -math.expm1(exp_tail)
        b_lead = math.exp(exp_lead)
        s0 = b_lead * one_minus_bn / r
        b_neg_d = math.exp(-d * log_base)
        b_neg_dm = 0.0 if (-(d + num) * log_base) < -745.0 else math.exp(-(d + num) * log_base)
        ds0_dr = ((1.0 - d) * b_neg_d * one_minus_bn + num * b_neg_dm - s0) / r
        coupon_pv = coupon * s0
        coupon_dpv = coupon * ds0_dr / frequency

    return red_pv + coupon_pv - accrued, red_dpv + coupon_dpv


def _solve_yield(
    eval_fn,
    target_pr: float,
    frequency: int,
    guess: float,
    calc,
) -> float:
    """Solve ``price(y) == target_pr`` on ``(-frequency, +inf)`` via Newton + Brent/bisection.

    Bounded to at most 200 iterations with ``calc.check()`` on every step.
    """
    lower_bound = -float(frequency)
    tol_f = 1e-13 * max(1.0, abs(target_pr))

    def f_and_df(y: float) -> tuple[float, float]:
        p, dp = eval_fn(y)
        return p - target_pr, dp

    # Start from a safe finite guess strictly above -frequency.
    if not math.isfinite(guess) or guess <= lower_bound + 1e-6:
        y = 0.05
    else:
        y = min(guess, 10.0)

    iters = 0
    max_iters = 200

    # Phase 1: Establish a tight bracket [lo, hi] with f(lo) >= 0 >= f(hi).
    lo = None
    f_lo = None
    hi = None
    f_hi = None

    try:
        f0, df0 = f_and_df(y)
    except FormulaError:
        y = 0.05
        f0, df0 = f_and_df(y)
    iters += 1

    if abs(f0) <= tol_f:
        return _clean_number(y, "YIELD")

    if f0 > 0.0:
        lo, f_lo = y, f0
        step = max(0.05, abs(y) * 0.5 + 0.05)
        probe = y + step
        while iters < 80:
            calc.check()
            iters += 1
            try:
                fp, _ = f_and_df(probe)
            except FormulaError:
                # Overflow on very high yield means price -> -accrued < target_pr.
                hi, f_hi = probe, -target_pr - 1.0
                break
            if abs(fp) <= tol_f:
                return _clean_number(probe, "YIELD")
            if fp <= 0.0:
                hi, f_hi = probe, fp
                break
            lo, f_lo = probe, fp
            step *= 2.0
            probe += step
            if probe > 1e6:
                raise FormulaError("#NUM!", "Yield failed to bracket upper bound")
    else:
        hi, f_hi = y, f0
        candidates = [0.0, -0.05, -0.25, -0.5]
        probe = y
        idx = 0
        while iters < 80:
            calc.check()
            iters += 1
            while idx < len(candidates) and (candidates[idx] >= probe or candidates[idx] <= lower_bound):
                idx += 1
            if idx < len(candidates):
                probe = candidates[idx]
                idx += 1
            else:
                probe = 0.5 * (probe + lower_bound)
                if probe <= lower_bound + 1e-15:
                    raise FormulaError("#NUM!", "Yield failed to bracket lower bound")
            try:
                fp, _ = f_and_df(probe)
            except FormulaError:
                # Overflow as y -> -frequency+ means price -> +infinity > target_pr.
                lo, f_lo = probe, 1e300
                break
            if abs(fp) <= tol_f:
                return _clean_number(probe, "YIELD")
            if fp >= 0.0:
                lo, f_lo = probe, fp
                break
            hi, f_hi = probe, fp

    if lo is None or hi is None:
        raise FormulaError("#NUM!", "Yield failed to converge")

    # Phase 2: Safeguarded Newton-Raphson with Brent/bisection fallback.
    # Ensure both endpoints have finite values for interpolation; bisect if sentinel.
    y = 0.5 * (lo + hi)
    prev_step = abs(hi - lo)
    while iters < max_iters:
        calc.check()
        iters += 1
        try:
            fy, dfy = f_and_df(y)
        except FormulaError:
            # Overflow happens near lo; shrink toward hi.
            lo = y
            y = 0.5 * (lo + hi)
            continue

        if abs(fy) <= tol_f:
            return _clean_number(y, "YIELD")

        if fy > 0.0:
            lo, f_lo = y, fy
        else:
            hi, f_hi = y, fy

        width = hi - lo
        if width <= 1e-14 * max(1.0, abs(y)):
            return _clean_number(0.5 * (lo + hi), "YIELD")

        # Try Newton step if derivative is finite, negative, and keeps us strictly inside (lo, hi).
        use_bisect = True
        if math.isfinite(dfy) and dfy < -1e-30:
            cand = y - fy / dfy
            if lo < cand < hi and abs(cand - y) < 0.75 * prev_step:
                prev_step = abs(cand - y)
                y = cand
                use_bisect = False
        if use_bisect:
            # Try secant step if both bracket endpoints are finite and well-behaved, else bisect.
            if (
                f_lo is not None
                and f_hi is not None
                and abs(f_lo) < 1e100
                and abs(f_hi) < 1e100
                and (f_lo - f_hi) > 0.0
            ):
                sec = lo + width * (f_lo / (f_lo - f_hi))
                margin = 0.05 * width
                if lo + margin < sec < hi - margin:
                    prev_step = width
                    y = sec
                    continue
            prev_step = width
            y = 0.5 * (lo + hi)

    # Final verification on best bracket midpoint.
    mid = 0.5 * (lo + hi)
    try:
        f_mid, _ = f_and_df(mid)
    except FormulaError as error:
        raise FormulaError("#NUM!", "Yield failed to converge") from error
    if abs(f_mid) <= 1e-7 * max(1.0, abs(target_pr)):
        return _clean_number(mid, "YIELD")
    raise FormulaError("#NUM!", "Yield failed to converge within iteration limit")


# ---------------------------------------------------------------------------
# Odd-first and odd-last coupon schedule helpers
# ---------------------------------------------------------------------------

def _oddf_schedule_metrics(
    settlement: date,
    maturity: date,
    issue: date,
    first_coupon: date,
    frequency: int,
    basis: int,
    calc,
) -> tuple[int, float, float, float]:
    """Validate odd-first bond dates and return ``(n_coupons, fc_frac, ai_frac, d_fc)``.

    Handles both odd short first coupon (``NC == 1``) and odd long first coupon (``NC > 1``).
    """
    if not (issue <= settlement < first_coupon < maturity):
        raise FormulaError(
            "#NUM!",
            "Dates must satisfy issue <= settlement < first_coupon < maturity",
        )

    step = 12 // frequency
    eom = is_end_of_month(maturity)

    # Verify first_coupon lies exactly on maturity's regular coupon schedule.
    month_diff = (maturity.year - first_coupon.year) * 12 + (maturity.month - first_coupon.month)
    if month_diff <= 0 or (month_diff % step) != 0:
        raise FormulaError("#NUM!", "first_coupon does not align with maturity coupon schedule")
    n_after = month_diff // step
    if _add_months_checked(maturity, -n_after * step, eom=eom) != first_coupon:
        raise FormulaError("#NUM!", "first_coupon does not align with maturity coupon schedule")

    n_coupons = n_after + 1  # Includes first_coupon and maturity.

    # Walk quasi-coupon periods backward from first_coupon until q_nc <= issue.
    prev_q = first_coupon
    nc = 0
    fc_frac = 0.0
    ai_frac = 0.0
    d_fc = 0.0
    found_settlement = False

    while True:
        if (nc & 63) == 0:
            calc.check()
        nc += 1
        curr_q = _add_months_checked(maturity, -(n_after + nc) * step, eom=eom)
        nl = _period_normal_length(curr_q, prev_q, frequency, basis)

        # Settlement period and discounting exponent d_fc = N_q + DSC / E_s.
        if not found_settlement and curr_q <= settlement < prev_q:
            dsc = _period_day_count(settlement, prev_q, basis)
            d_fc = (nc - 1) + dsc / nl
            found_settlement = True

        # First-coupon accrual fraction FC_frac = sum(DC_i / NL_i).
        if curr_q <= issue:
            # Final (earliest) quasi-coupon period containing issue.
            dc = _period_day_count(issue, prev_q, basis)
            fc_frac += dc / nl
            if settlement < prev_q:
                ai = _period_day_count(issue, settlement, basis)
                ai_frac += ai / nl
            else:
                ai_frac += dc / nl
            break

        # Full quasi-coupon period strictly after issue.
        fc_frac += 1.0
        if prev_q <= settlement:
            ai_frac += 1.0
        elif curr_q < settlement < prev_q:
            ai = _period_day_count(curr_q, settlement, basis)
            ai_frac += ai / nl

        prev_q = curr_q

    return n_coupons, fc_frac, ai_frac, d_fc


def _oddf_price_and_deriv(
    yld: float,
    rate: float,
    redemption: float,
    frequency: int,
    n_coupons: int,
    fc_frac: float,
    ai_frac: float,
    d_fc: float,
    calc,
) -> tuple[float, float]:
    """Compute ``(oddfprice, dprice/dyld)`` for both short and long odd first coupon bonds."""
    r = yld / frequency
    base = 1.0 + r
    if base <= 0.0:
        raise FormulaError("#NUM!", "Yield implies nonpositive discount base")

    coupon = 100.0 * rate / frequency
    log_base = math.log1p(r)

    # First coupon cash flow: coupon * fc_frac at time d_fc.
    exp_fc = -d_fc * log_base
    if exp_fc > 709.0:
        raise FormulaError("#NUM!", "Discount factor overflow")
    fc_pv = (coupon * fc_frac) * (0.0 if exp_fc < -745.0 else math.exp(exp_fc))
    fc_wpv = d_fc * fc_pv

    # Remaining coupons k = 2..n_coupons (i.e. j = 1..n_coupons-1) plus redemption at n_coupons - 1 + d_fc.
    pv_sum = fc_pv
    wpv_sum = fc_wpv
    n_rem = n_coupons - 1

    if n_rem <= 4000:
        for j in range(1, n_coupons):
            if (j & 63) == 0:
                calc.check()
            t = j + d_fc
            cf = coupon + (redemption if j == n_coupons - 1 else 0.0)
            exp_arg = -t * log_base
            if exp_arg < -745.0:
                continue
            if exp_arg > 709.0:
                raise FormulaError("#NUM!", "Discount factor overflow")
            pv = cf * math.exp(exp_arg)
            pv_sum += pv
            wpv_sum += t * pv
        price = pv_sum - coupon * ai_frac
        dprice = -wpv_sum / (frequency + yld)
        return price, dprice

    # Closed-form geometric series for very long horizons (n_rem > 4000).
    exp_red = -(n_rem + d_fc) * log_base
    if exp_red > 709.0:
        raise FormulaError("#NUM!", "Discount factor overflow")
    red_pv = redemption * (0.0 if exp_red < -745.0 else math.exp(exp_red))
    red_dpv = -(n_rem + d_fc) * red_pv / (frequency + yld)

    d_next = 1.0 + d_fc
    if abs(r) < 1e-8:
        s0 = float(n_rem)
        s1 = n_rem * d_next + n_rem * (n_rem - 1) / 2.0
        rem_pv = coupon * (s0 - r * s1)
        rem_dpv = -coupon * s1 / frequency
    else:
        exp_lead = (1.0 - d_next) * log_base
        exp_tail = -n_rem * log_base
        if exp_lead > 709.0 or exp_tail > 709.0:
            raise FormulaError("#NUM!", "Discount factor overflow")
        one_minus_bn = -math.expm1(exp_tail)
        s0 = math.exp(exp_lead) * one_minus_bn / r
        b_neg_d = math.exp(-d_next * log_base)
        b_neg_dm = 0.0 if (-(d_next + n_rem) * log_base) < -745.0 else math.exp(-(d_next + n_rem) * log_base)
        ds0_dr = ((1.0 - d_next) * b_neg_d * one_minus_bn + n_rem * b_neg_dm - s0) / r
        rem_pv = coupon * s0
        rem_dpv = coupon * ds0_dr / frequency

    price = fc_pv + rem_pv + red_pv - coupon * ai_frac
    dprice = -fc_wpv / (frequency + yld) + rem_dpv + red_dpv
    return price, dprice


def _oddl_schedule_metrics(
    settlement: date,
    maturity: date,
    last_interest: date,
    frequency: int,
    basis: int,
    calc,
) -> tuple[float, float, float]:
    """Validate odd-last bond dates and return ``(dc_tot, a_tot, dsc_tot)``."""
    if not (last_interest <= settlement < maturity):
        raise FormulaError(
            "#NUM!",
            "Dates must satisfy last_interest <= settlement < maturity",
        )

    step = 12 // frequency
    eom = is_end_of_month(last_interest)

    dc_tot = 0.0
    a_tot = 0.0
    dsc_tot = 0.0

    prev_q = last_interest
    k = 0
    while True:
        if (k & 63) == 0:
            calc.check()
        k += 1
        curr_q = _add_months_checked(last_interest, k * step, eom=eom)
        nl = _period_normal_length(prev_q, curr_q, frequency, basis)

        # Coupon accrual from last_interest to maturity.
        if curr_q >= maturity:
            dc_tot += _period_day_count(prev_q, maturity, basis) / nl
        else:
            dc_tot += 1.0

        # Accrued interest from last_interest to settlement.
        if curr_q <= settlement:
            a_tot += 1.0
        elif prev_q < settlement < curr_q:
            a_tot += _period_day_count(prev_q, settlement, basis) / nl

        # Discounting period from settlement to maturity.
        if curr_q > settlement:
            d_lo = settlement if settlement > prev_q else prev_q
            d_hi = maturity if maturity < curr_q else curr_q
            if d_lo == prev_q and d_hi == curr_q:
                dsc_tot += 1.0
            else:
                dsc_tot += _period_day_count(d_lo, d_hi, basis) / nl

        if curr_q >= maturity:
            break
        prev_q = curr_q

    return dc_tot, a_tot, dsc_tot


# ---------------------------------------------------------------------------
# Group A: Coupon Schedule Functions (6)
# ---------------------------------------------------------------------------

@register_function(
    "COUPPCD",
    min_args=3,
    max_args=4,
    signature="COUPPCD(settlement, maturity, frequency[, basis])",
    summary="Return the coupon date immediately preceding or equal to the settlement date.",
    rules=(
        "3–4 scalar arguments: settlement, maturity (settlement < maturity), frequency (1, 2, or 4), "
        "and optional day-count basis (0–4, default 0). Steps backward from maturity preserving end-of-month. "
        "Returns a typed Gregorian date."
    ),
    category="Financial",
    example=("=COUPPCD(DATE(2011,1,25),DATE(2012,11,15),2,1)", "2010-11-15"),
)
def fn_couppcd(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    frequency = _freq_arg(calc, args[2], sheet)
    _basis_arg(calc, args, 3, sheet)
    pcd, _, _ = _coupon_schedule(settlement, maturity, frequency)
    return Temporal(pcd.isoformat(), "date")


@register_function(
    "COUPNCD",
    min_args=3,
    max_args=4,
    signature="COUPNCD(settlement, maturity, frequency[, basis])",
    summary="Return the next coupon date strictly after the settlement date.",
    rules=(
        "3–4 scalar arguments: settlement, maturity (settlement < maturity), frequency (1, 2, or 4), "
        "and optional day-count basis (0–4, default 0). Steps backward from maturity preserving end-of-month. "
        "Returns a typed Gregorian date."
    ),
    category="Financial",
    example=("=COUPNCD(DATE(2011,1,25),DATE(2012,11,15),2,1)", "2011-05-15"),
)
def fn_coupncd(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    frequency = _freq_arg(calc, args[2], sheet)
    _basis_arg(calc, args, 3, sheet)
    _, ncd, _ = _coupon_schedule(settlement, maturity, frequency)
    return Temporal(ncd.isoformat(), "date")


@register_function(
    "COUPNUM",
    min_args=3,
    max_args=4,
    signature="COUPNUM(settlement, maturity, frequency[, basis])",
    summary="Return the number of coupons payable between settlement and maturity.",
    rules=(
        "3–4 scalar arguments: settlement, maturity (settlement < maturity), frequency (1, 2, or 4), "
        "and optional day-count basis (0–4, default 0). Returns a positive integer count."
    ),
    category="Financial",
    example=("=COUPNUM(DATE(2011,1,25),DATE(2012,11,15),2,1)", 4),
)
def fn_coupnum(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    frequency = _freq_arg(calc, args[2], sheet)
    _basis_arg(calc, args, 3, sheet)
    _, _, num = _coupon_schedule(settlement, maturity, frequency)
    return num


@register_function(
    "COUPDAYS",
    min_args=3,
    max_args=4,
    signature="COUPDAYS(settlement, maturity, frequency[, basis])",
    summary="Return the number of days in the coupon period containing the settlement date.",
    rules=(
        "3–4 scalar arguments: settlement, maturity (settlement < maturity), frequency (1, 2, or 4), "
        "and optional day-count basis (0–4, default 0). Basis 0/2/4 return 360/frequency; "
        "basis 1 returns actual days in the coupon period; basis 3 returns 365/frequency."
    ),
    category="Financial",
    example=("=COUPDAYS(DATE(2011,1,25),DATE(2012,11,15),2,1)", 181),
)
def fn_coupdays(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    frequency = _freq_arg(calc, args[2], sheet)
    basis = _basis_arg(calc, args, 3, sheet)
    _, _, _, e_days, _, _ = _coupon_metrics(settlement, maturity, frequency, basis)
    return int(e_days) if e_days.is_integer() else _clean_number(e_days, "COUPDAYS")


@register_function(
    "COUPDAYBS",
    min_args=3,
    max_args=4,
    signature="COUPDAYBS(settlement, maturity, frequency[, basis])",
    summary="Return the number of days from the beginning of the coupon period to the settlement date.",
    rules=(
        "3–4 scalar arguments: settlement, maturity (settlement < maturity), frequency (1, 2, or 4), "
        "and optional day-count basis (0–4, default 0). Uses US/European 30/360 on basis 0/4 and actual days on basis 1–3."
    ),
    category="Financial",
    example=("=COUPDAYBS(DATE(2011,1,25),DATE(2012,11,15),2,1)", 71),
)
def fn_coupdaybs(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    frequency = _freq_arg(calc, args[2], sheet)
    basis = _basis_arg(calc, args, 3, sheet)
    _, _, _, _, a_days, _ = _coupon_metrics(settlement, maturity, frequency, basis)
    return int(a_days) if a_days.is_integer() else _clean_number(a_days, "COUPDAYBS")


@register_function(
    "COUPDAYSNC",
    min_args=3,
    max_args=4,
    signature="COUPDAYSNC(settlement, maturity, frequency[, basis])",
    summary="Return the number of days from the settlement date to the next coupon date.",
    rules=(
        "3–4 scalar arguments: settlement, maturity (settlement < maturity), frequency (1, 2, or 4), "
        "and optional day-count basis (0–4, default 0). Preserves COUPDAYS - COUPDAYBS consistency on basis 0/4 "
        "and uses actual days on basis 1–3."
    ),
    category="Financial",
    example=("=COUPDAYSNC(DATE(2011,1,25),DATE(2012,11,15),2,1)", 110),
)
def fn_coupdaysnc(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    frequency = _freq_arg(calc, args[2], sheet)
    basis = _basis_arg(calc, args, 3, sheet)
    _, _, _, _, _, dsc_days = _coupon_metrics(settlement, maturity, frequency, basis)
    return int(dsc_days) if dsc_days.is_integer() else _clean_number(dsc_days, "COUPDAYSNC")


# ---------------------------------------------------------------------------
# Group B: Regular Bond Pricing, Yield & Duration (4)
# ---------------------------------------------------------------------------

@register_function(
    "PRICE",
    min_args=6,
    max_args=7,
    signature="PRICE(settlement, maturity, rate, yld, redemption, frequency[, basis])",
    summary="Return the clean price per 100 face value of a security that pays periodic interest.",
    rules=(
        "6–7 scalar arguments: settlement < maturity, rate >= 0, yld >= 0, redemption > 0, "
        "frequency in {1, 2, 4}, optional basis in 0–4 (default 0). Uses Excel's single-coupon simple-interest "
        "formula when COUPNUM == 1 and discounted cash-flow sum when COUPNUM > 1."
    ),
    category="Financial",
    example=("=ROUND(PRICE(DATE(2008,2,15),DATE(2017,11,15),0.0575,0.065,100,2,0),4)", 94.6344),
)
def fn_price(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    rate = _num_arg(calc, args[2], sheet)
    yld = _num_arg(calc, args[3], sheet)
    redemption = _num_arg(calc, args[4], sheet)
    frequency = _freq_arg(calc, args[5], sheet)
    basis = _basis_arg(calc, args, 6, sheet)

    if rate < 0.0 or yld < 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "PRICE requires rate >= 0, yld >= 0, and redemption > 0")

    _, _, num, e_days, a_days, dsc_days = _coupon_metrics(settlement, maturity, frequency, basis)
    price, _ = _regular_price_and_deriv(yld, rate, redemption, frequency, num, e_days, a_days, dsc_days, calc)
    return _clean_number(price, "PRICE")


@register_function(
    "YIELD",
    min_args=6,
    max_args=7,
    signature="YIELD(settlement, maturity, rate, pr, redemption, frequency[, basis])",
    summary="Return the yield of a security that pays periodic interest.",
    rules=(
        "6–7 scalar arguments: settlement < maturity, rate >= 0, pr > 0, redemption > 0, "
        "frequency in {1, 2, 4}, optional basis in 0–4 (default 0). Uses closed form for a single coupon period "
        "and bounded Newton-Raphson/Brent root-finding for multiple coupon periods."
    ),
    category="Financial",
    example=("=ROUND(YIELD(DATE(2008,2,15),DATE(2016,11,15),0.0575,95.04287,100,2,0),4)", 0.065),
)
def fn_yield(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    rate = _num_arg(calc, args[2], sheet)
    pr = _num_arg(calc, args[3], sheet)
    redemption = _num_arg(calc, args[4], sheet)
    frequency = _freq_arg(calc, args[5], sheet)
    basis = _basis_arg(calc, args, 6, sheet)

    if rate < 0.0 or pr <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "YIELD requires rate >= 0, pr > 0, and redemption > 0")

    _, _, num, e_days, a_days, dsc_days = _coupon_metrics(settlement, maturity, frequency, basis)
    if num == 1:
        if dsc_days <= 0.0:
            raise FormulaError("#NUM!", "Invalid remaining coupon days for single-coupon YIELD")
        coupon = 100.0 * rate / frequency
        dirty_pr = pr + coupon * (a_days / e_days)
        if dirty_pr <= 0.0:
            raise FormulaError("#NUM!", "Nonpositive dirty price in YIELD")
        result = ((redemption + coupon) / dirty_pr - 1.0) * (frequency * e_days / dsc_days)
        return _clean_number(result, "YIELD")

    years = max(0.25, (num - 1 + dsc_days / e_days) / frequency)
    guess = (100.0 * rate + (redemption - pr) / years) / (0.5 * (redemption + pr))

    def eval_fn(y: float) -> tuple[float, float]:
        return _regular_price_and_deriv(y, rate, redemption, frequency, num, e_days, a_days, dsc_days, calc)

    return _solve_yield(eval_fn, pr, frequency, guess, calc)


def _macaulay_duration(
    settlement: date,
    maturity: date,
    coupon: float,
    yld: float,
    frequency: int,
    basis: int,
    calc,
) -> float:
    if coupon < 0.0 or yld < 0.0:
        raise FormulaError("#NUM!", "DURATION requires coupon >= 0 and yld >= 0")

    _, _, num, e_days, _, dsc_days = _coupon_metrics(settlement, maturity, frequency, basis)
    d = dsc_days / e_days
    if num == 1:
        return _clean_number(d / frequency, "DURATION")

    c = 100.0 * coupon / frequency
    r = yld / frequency
    log_base = math.log1p(r)

    if num <= 4000:
        pv_sum = 0.0
        wpv_sum = 0.0
        for k in range(num):
            if (k & 63) == 0:
                calc.check()
            t = k + d
            cf = c + (100.0 if k == num - 1 else 0.0)
            exp_arg = -t * log_base
            if exp_arg < -745.0:
                continue
            pv = cf * math.exp(exp_arg)
            pv_sum += pv
            wpv_sum += t * pv
        if pv_sum <= 0.0:
            raise FormulaError("#NUM!", "Nonpositive present value in DURATION")
        return _clean_number((wpv_sum / pv_sum) / frequency, "DURATION")

    # Closed-form geometric series for very long maturities (N > 4000).
    exp_red = -(num - 1 + d) * log_base
    red_pv = 100.0 * (0.0 if exp_red < -745.0 else math.exp(exp_red))
    red_wpv = (num - 1 + d) * red_pv

    if abs(r) < 1e-8:
        s0 = float(num)
        s1 = num * d + num * (num - 1) / 2.0
    else:
        one_minus_bn = -math.expm1(-num * log_base)
        s0 = math.exp((1.0 - d) * log_base) * one_minus_bn / r
        b_neg_d = math.exp(-d * log_base)
        b_neg_dm = 0.0 if (-(d + num) * log_base) < -745.0 else math.exp(-(d + num) * log_base)
        ds0_dr = ((1.0 - d) * b_neg_d * one_minus_bn + num * b_neg_dm - s0) / r
        s1 = -(1.0 + r) * ds0_dr

    pv_sum = c * s0 + red_pv
    wpv_sum = c * s1 + red_wpv
    if pv_sum <= 0.0:
        raise FormulaError("#NUM!", "Nonpositive present value in DURATION")
    return _clean_number((wpv_sum / pv_sum) / frequency, "DURATION")


@register_function(
    "DURATION",
    min_args=5,
    max_args=6,
    signature="DURATION(settlement, maturity, coupon, yld, frequency[, basis])",
    summary="Return the annual Macaulay duration of a security with periodic interest payments.",
    rules=(
        "5–6 scalar arguments: settlement < maturity, coupon >= 0, yld >= 0, "
        "frequency in {1, 2, 4}, optional basis in 0–4 (default 0)."
    ),
    category="Financial",
    example=("=ROUND(DURATION(DATE(2018,7,1),DATE(2048,1,1),0.08,0.09,2,1),4)", 10.9191),
)
def fn_duration(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    coupon = _num_arg(calc, args[2], sheet)
    yld = _num_arg(calc, args[3], sheet)
    frequency = _freq_arg(calc, args[4], sheet)
    basis = _basis_arg(calc, args, 5, sheet)
    return _macaulay_duration(settlement, maturity, coupon, yld, frequency, basis, calc)


@register_function(
    "MDURATION",
    min_args=5,
    max_args=6,
    signature="MDURATION(settlement, maturity, coupon, yld, frequency[, basis])",
    summary="Return the modified Macaulay duration for a security with an assumed par value of 100.",
    rules=(
        "5–6 scalar arguments: settlement < maturity, coupon >= 0, yld >= 0, "
        "frequency in {1, 2, 4}, optional basis in 0–4 (default 0). "
        "Equals DURATION(...) / (1 + yld / frequency)."
    ),
    category="Financial",
    example=("=ROUND(MDURATION(DATE(2008,1,1),DATE(2016,1,1),0.08,0.09,2,1),4)", 5.7357),
)
def fn_mduration(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    coupon = _num_arg(calc, args[2], sheet)
    yld = _num_arg(calc, args[3], sheet)
    frequency = _freq_arg(calc, args[4], sheet)
    basis = _basis_arg(calc, args, 5, sheet)
    mac = _macaulay_duration(settlement, maturity, coupon, yld, frequency, basis, calc)
    return _clean_number(mac / (1.0 + yld / frequency), "MDURATION")


# ---------------------------------------------------------------------------
# Group C: Accrued Interest Functions (2)
# ---------------------------------------------------------------------------

@register_function(
    "ACCRINT",
    min_args=6,
    max_args=8,
    signature="ACCRINT(issue, first_interest, settlement, rate, par, frequency[, basis[, calc_method]])",
    summary="Return the accrued interest for a security that pays periodic interest.",
    rules=(
        "6–8 scalar arguments: issue < settlement, first_interest date, rate > 0, par > 0 (defaults to 1000 if omitted), "
        "frequency in {1, 2, 4}, optional basis in 0–4 (default 0), optional calc_method Boolean (default TRUE). "
        "When calc_method is FALSE and settlement > first_interest, accrues from first_interest to settlement; "
        "otherwise accrues from issue to settlement."
    ),
    category="Financial",
    example=("=ROUND(ACCRINT(DATE(2008,3,1),DATE(2008,8,31),DATE(2008,5,1),0.1,1000,2,0),4)", 16.6667),
)
def fn_accrint(calc, args, sheet):
    issue = _date_arg(calc, args[0], sheet)
    first_interest = _date_arg(calc, args[1], sheet)
    settlement = _date_arg(calc, args[2], sheet)
    rate = _num_arg(calc, args[3], sheet)
    if args[4][0] == "missing":
        par = 1000.0
    else:
        par = _num_arg(calc, args[4], sheet)
    frequency = _freq_arg(calc, args[5], sheet)
    basis = _basis_arg(calc, args, 6, sheet)
    if len(args) >= 8 and args[7][0] != "missing":
        calc_method = to_bool(calc.scalar_value(args[7], sheet))
    else:
        calc_method = True

    if issue >= settlement or rate <= 0.0 or par <= 0.0:
        raise FormulaError("#NUM!", "ACCRINT requires issue < settlement, rate > 0, and par > 0")

    start = first_interest if (not calc_method and settlement > first_interest) else issue
    if start >= settlement:
        return 0.0

    # On bases 0, 2, 3, 4 every quasi-coupon period has constant length 360/f or 365/f,
    # so par * (rate/f) * sum(A_i / NL_i) == par * rate * yearfrac(start, settlement, basis).
    if basis != 1:
        return _clean_number(par * rate * yearfrac(start, settlement, basis), "ACCRINT")

    # Basis 1 (Actual/Actual): sum A_i / NL_i over quasi-coupon periods anchored at first_interest.
    step = 12 // frequency
    eom = is_end_of_month(first_interest)

    # Locate period index m such that q(m) <= start < q(m + 1), where q(idx) = add_months(first_interest, idx * step).
    month_diff = (start.year - first_interest.year) * 12 + (start.month - first_interest.month)
    m = month_diff // step
    p_start = _add_months_checked(first_interest, m * step, eom=eom)
    while p_start > start:
        m -= 1
        p_start = _add_months_checked(first_interest, m * step, eom=eom)
    p_end = _add_months_checked(first_interest, (m + 1) * step, eom=eom)
    while p_end <= start:
        m += 1
        p_start = p_end
        p_end = _add_months_checked(first_interest, (m + 1) * step, eom=eom)

    accrual_periods = 0.0
    steps = 0
    while p_start < settlement:
        if (steps & 63) == 0:
            calc.check()
        steps += 1
        nl = (p_end - p_start).days
        seg_lo = start if start > p_start else p_start
        seg_hi = settlement if settlement < p_end else p_end
        if seg_hi > seg_lo:
            accrual_periods += (seg_hi - seg_lo).days / nl
        m += 1
        p_start = p_end
        p_end = _add_months_checked(first_interest, (m + 1) * step, eom=eom)

    return _clean_number(par * (rate / frequency) * accrual_periods, "ACCRINT")


@register_function(
    "ACCRINTM",
    min_args=3,
    max_args=5,
    signature="ACCRINTM(issue, settlement, rate[, par[, basis]])",
    summary="Return the accrued interest for a security that pays interest at maturity.",
    rules=(
        "3–5 scalar arguments: issue < settlement, rate > 0, optional par > 0 (default 1000), "
        "optional basis in 0–4 (default 0). Equals par * rate * YEARFRAC(issue, settlement, basis)."
    ),
    category="Financial",
    example=("=ROUND(ACCRINTM(DATE(2008,4,1),DATE(2008,6,15),0.1,1000,3),4)", 20.5479),
)
def fn_accrintm(calc, args, sheet):
    issue = _date_arg(calc, args[0], sheet)
    settlement = _date_arg(calc, args[1], sheet)
    rate = _num_arg(calc, args[2], sheet)
    if len(args) >= 4 and args[3][0] != "missing":
        par = _num_arg(calc, args[3], sheet)
    else:
        par = 1000.0
    basis = _basis_arg(calc, args, 4, sheet)

    if issue >= settlement or rate <= 0.0 or par <= 0.0:
        raise FormulaError("#NUM!", "ACCRINTM requires issue < settlement, rate > 0, and par > 0")

    return _clean_number(par * rate * yearfrac(issue, settlement, basis), "ACCRINTM")


# ---------------------------------------------------------------------------
# Group D: Discounted & Maturity Securities (7)
# ---------------------------------------------------------------------------

@register_function(
    "DISC",
    min_args=4,
    max_args=5,
    signature="DISC(settlement, maturity, pr, redemption[, basis])",
    summary="Return the discount rate for a security.",
    rules=(
        "4–5 scalar arguments: settlement < maturity, pr > 0, redemption > 0, optional basis in 0–4 (default 0). "
        "Equals ((redemption - pr) / redemption) / YEARFRAC(settlement, maturity, basis)."
    ),
    category="Financial",
    example=("=ROUND(DISC(DATE(2007,1,25),DATE(2007,6,15),97.975,100,2),4)", 0.0517),
)
def fn_disc(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    pr = _num_arg(calc, args[2], sheet)
    redemption = _num_arg(calc, args[3], sheet)
    basis = _basis_arg(calc, args, 4, sheet)

    if settlement >= maturity or pr <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "DISC requires settlement < maturity, pr > 0, and redemption > 0")

    yf = yearfrac(settlement, maturity, basis)
    if yf == 0.0:
        raise FormulaError("#DIV/0!", "Zero year fraction in DISC")
    return _clean_number(((redemption - pr) / redemption) / yf, "DISC")


@register_function(
    "PRICEDISC",
    min_args=4,
    max_args=5,
    signature="PRICEDISC(settlement, maturity, discount, redemption[, basis])",
    summary="Return the price per 100 face value of a discounted security.",
    rules=(
        "4–5 scalar arguments: settlement < maturity, discount > 0, redemption > 0, optional basis in 0–4 (default 0). "
        "Equals redemption - discount * redemption * YEARFRAC(settlement, maturity, basis)."
    ),
    category="Financial",
    example=("=ROUND(PRICEDISC(DATE(2008,2,16),DATE(2008,3,1),0.0525,100,2),4)", 99.7958),
)
def fn_pricedisc(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    discount = _num_arg(calc, args[2], sheet)
    redemption = _num_arg(calc, args[3], sheet)
    basis = _basis_arg(calc, args, 4, sheet)

    if settlement >= maturity or discount <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "PRICEDISC requires settlement < maturity, discount > 0, and redemption > 0")

    yf = yearfrac(settlement, maturity, basis)
    return _clean_number(redemption - discount * redemption * yf, "PRICEDISC")


@register_function(
    "YIELDDISC",
    min_args=4,
    max_args=5,
    signature="YIELDDISC(settlement, maturity, pr, redemption[, basis])",
    summary="Return the annual yield for a discounted security.",
    rules=(
        "4–5 scalar arguments: settlement < maturity, pr > 0, redemption > 0, optional basis in 0–4 (default 0). "
        "Equals ((redemption - pr) / pr) / YEARFRAC(settlement, maturity, basis)."
    ),
    category="Financial",
    example=("=ROUND(YIELDDISC(DATE(2008,2,16),DATE(2008,3,1),99.795,100,2),4)", 0.0528),
)
def fn_yielddisc(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    pr = _num_arg(calc, args[2], sheet)
    redemption = _num_arg(calc, args[3], sheet)
    basis = _basis_arg(calc, args, 4, sheet)

    if settlement >= maturity or pr <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "YIELDDISC requires settlement < maturity, pr > 0, and redemption > 0")

    yf = yearfrac(settlement, maturity, basis)
    if yf == 0.0:
        raise FormulaError("#DIV/0!", "Zero year fraction in YIELDDISC")
    return _clean_number(((redemption - pr) / pr) / yf, "YIELDDISC")


@register_function(
    "INTRATE",
    min_args=4,
    max_args=5,
    signature="INTRATE(settlement, maturity, investment, redemption[, basis])",
    summary="Return the interest rate for a fully invested security.",
    rules=(
        "4–5 scalar arguments: settlement < maturity, investment > 0, redemption > 0, optional basis in 0–4 (default 0). "
        "Equals ((redemption - investment) / investment) / YEARFRAC(settlement, maturity, basis)."
    ),
    category="Financial",
    example=("=INTRATE(DATE(2008,2,15),DATE(2008,5,15),1000000,1014420,2)", 0.05768),
)
def fn_intrate(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    investment = _num_arg(calc, args[2], sheet)
    redemption = _num_arg(calc, args[3], sheet)
    basis = _basis_arg(calc, args, 4, sheet)

    if settlement >= maturity or investment <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "INTRATE requires settlement < maturity, investment > 0, and redemption > 0")

    yf = yearfrac(settlement, maturity, basis)
    if yf == 0.0:
        raise FormulaError("#DIV/0!", "Zero year fraction in INTRATE")
    return _clean_number(((redemption - investment) / investment) / yf, "INTRATE")


@register_function(
    "RECEIVED",
    min_args=4,
    max_args=5,
    signature="RECEIVED(settlement, maturity, investment, discount[, basis])",
    summary="Return the amount received at maturity for a fully invested security.",
    rules=(
        "4–5 scalar arguments: settlement < maturity, investment > 0, discount > 0, optional basis in 0–4 (default 0). "
        "Equals investment / (1 - discount * YEARFRAC(settlement, maturity, basis))."
    ),
    category="Financial",
    example=("=ROUND(RECEIVED(DATE(2008,2,15),DATE(2008,5,15),1000000,0.0575,2),2)", 1014584.65),
)
def fn_received(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    investment = _num_arg(calc, args[2], sheet)
    discount = _num_arg(calc, args[3], sheet)
    basis = _basis_arg(calc, args, 4, sheet)

    if settlement >= maturity or investment <= 0.0 or discount <= 0.0:
        raise FormulaError("#NUM!", "RECEIVED requires settlement < maturity, investment > 0, and discount > 0")

    denom = 1.0 - discount * yearfrac(settlement, maturity, basis)
    if denom == 0.0:
        raise FormulaError("#DIV/0!", "RECEIVED denominator is zero")
    if denom < 0.0:
        raise FormulaError("#NUM!", "Discount exceeds 100% over holding period in RECEIVED")
    return _clean_number(investment / denom, "RECEIVED")


@register_function(
    "PRICEMAT",
    min_args=5,
    max_args=6,
    signature="PRICEMAT(settlement, maturity, issue, rate, yld[, basis])",
    summary="Return the price per 100 face value of a security that pays interest at maturity.",
    rules=(
        "5–6 scalar arguments: issue <= settlement < maturity, rate >= 0, yld >= 0, optional basis in 0–4 (default 0)."
    ),
    category="Financial",
    example=("=ROUND(PRICEMAT(DATE(2008,2,15),DATE(2008,4,13),DATE(2007,11,11),0.061,0.061,0),4)", 99.9845),
)
def fn_pricemat(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    issue = _date_arg(calc, args[2], sheet)
    rate = _num_arg(calc, args[3], sheet)
    yld = _num_arg(calc, args[4], sheet)
    basis = _basis_arg(calc, args, 5, sheet)

    if not (issue <= settlement < maturity) or rate < 0.0 or yld < 0.0:
        raise FormulaError("#NUM!", "PRICEMAT requires issue <= settlement < maturity, rate >= 0, and yld >= 0")

    yf_im = yearfrac(issue, maturity, basis)
    yf_sm = yearfrac(settlement, maturity, basis)
    yf_is = yearfrac(issue, settlement, basis)
    denom = 1.0 + yf_sm * yld
    if denom == 0.0:
        raise FormulaError("#DIV/0!", "Zero denominator in PRICEMAT")
    result = ((1.0 + yf_im * rate) / denom - yf_is * rate) * 100.0
    return _clean_number(result, "PRICEMAT")


@register_function(
    "YIELDMAT",
    min_args=5,
    max_args=6,
    signature="YIELDMAT(settlement, maturity, issue, rate, pr[, basis])",
    summary="Return the annual yield of a security that pays interest at maturity.",
    rules=(
        "5–6 scalar arguments: issue <= settlement < maturity, rate >= 0, pr > 0, optional basis in 0–4 (default 0)."
    ),
    category="Financial",
    example=("=ROUND(YIELDMAT(DATE(2008,3,15),DATE(2008,11,3),DATE(2007,11,8),0.0625,100.0123,0),4)", 0.061),
)
def fn_yieldmat(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    issue = _date_arg(calc, args[2], sheet)
    rate = _num_arg(calc, args[3], sheet)
    pr = _num_arg(calc, args[4], sheet)
    basis = _basis_arg(calc, args, 5, sheet)

    if not (issue <= settlement < maturity) or rate < 0.0 or pr <= 0.0:
        raise FormulaError("#NUM!", "YIELDMAT requires issue <= settlement < maturity, rate >= 0, and pr > 0")

    yf_im = yearfrac(issue, maturity, basis)
    yf_sm = yearfrac(settlement, maturity, basis)
    yf_is = yearfrac(issue, settlement, basis)
    if yf_sm == 0.0:
        raise FormulaError("#DIV/0!", "Zero settlement-to-maturity fraction in YIELDMAT")
    dirty_pr = pr / 100.0 + yf_is * rate
    if dirty_pr <= 0.0:
        raise FormulaError("#NUM!", "Nonpositive dirty price in YIELDMAT")
    result = ((1.0 + yf_im * rate) / dirty_pr - 1.0) / yf_sm
    return _clean_number(result, "YIELDMAT")


# ---------------------------------------------------------------------------
# Group E: Treasury Bill Functions (3)
# ---------------------------------------------------------------------------

def _tbill_dsm(settlement: date, maturity: date) -> int:
    if settlement >= maturity:
        raise FormulaError("#NUM!", "Treasury bill settlement must be strictly before maturity")
    dsm = (maturity - settlement).days
    if dsm > 365:
        raise FormulaError("#NUM!", "Treasury bill maturity cannot be more than 365 days after settlement")
    return dsm


@register_function(
    "TBILLPRICE",
    min_args=3,
    max_args=3,
    signature="TBILLPRICE(settlement, maturity, discount)",
    summary="Return the price per 100 face value for a Treasury bill.",
    rules=(
        "Three scalar arguments: settlement < maturity with (maturity - settlement) <= 365 days, and discount > 0. "
        "Equals 100 * (1 - discount * DSM / 360)."
    ),
    category="Financial",
    example=("=TBILLPRICE(DATE(2008,3,31),DATE(2008,6,1),0.09)", 98.45),
)
def fn_tbillprice(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    discount = _num_arg(calc, args[2], sheet)
    if discount <= 0.0:
        raise FormulaError("#NUM!", "TBILLPRICE requires discount > 0")
    dsm = _tbill_dsm(settlement, maturity)
    return _clean_number(100.0 * (1.0 - discount * dsm / 360.0), "TBILLPRICE")


@register_function(
    "TBILLYIELD",
    min_args=3,
    max_args=3,
    signature="TBILLYIELD(settlement, maturity, pr)",
    summary="Return the yield for a Treasury bill.",
    rules=(
        "Three scalar arguments: settlement < maturity with (maturity - settlement) <= 365 days, and pr > 0. "
        "Equals ((100 - pr) / pr) * (360 / DSM)."
    ),
    category="Financial",
    example=("=ROUND(TBILLYIELD(DATE(2008,3,31),DATE(2008,6,1),98.45),4)", 0.0914),
)
def fn_tbillyield(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    pr = _num_arg(calc, args[2], sheet)
    if pr <= 0.0:
        raise FormulaError("#NUM!", "TBILLYIELD requires pr > 0")
    dsm = _tbill_dsm(settlement, maturity)
    return _clean_number(((100.0 - pr) / pr) * (360.0 / dsm), "TBILLYIELD")


@register_function(
    "TBILLEQ",
    min_args=3,
    max_args=3,
    signature="TBILLEQ(settlement, maturity, discount)",
    summary="Return the bond-equivalent yield for a Treasury bill.",
    rules=(
        "Three scalar arguments: settlement < maturity with (maturity - settlement) <= 365 days, and discount > 0. "
        "Uses (365 * discount) / (360 - discount * DSM) for DSM <= 182 and Excel's semi-annual quadratic formula for DSM > 182."
    ),
    category="Financial",
    example=("=ROUND(TBILLEQ(DATE(2008,3,31),DATE(2008,6,1),0.0914),4)", 0.0942),
)
def fn_tbilleq(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    discount = _num_arg(calc, args[2], sheet)
    if discount <= 0.0:
        raise FormulaError("#NUM!", "TBILLEQ requires discount > 0")
    dsm = _tbill_dsm(settlement, maturity)

    if dsm <= 182:
        denom = 360.0 - discount * dsm
        if denom <= 0.0:
            raise FormulaError("#NUM!", "TBILLEQ discount implies nonpositive price")
        return _clean_number((365.0 * discount) / denom, "TBILLEQ")

    # DSM > 182: Excel's semi-annual bond-equivalent yield quadratic formula.
    price = 1.0 - discount * dsm / 360.0
    if price <= 0.0:
        raise FormulaError("#NUM!", "TBILLEQ discount implies nonpositive price")
    t = dsm / 365.0
    inv_p_minus_1 = (1.0 / price) - 1.0
    disc = t * t + (2.0 * t - 1.0) * inv_p_minus_1
    if disc < 0.0:
        raise FormulaError("#NUM!", "TBILLEQ discriminant is negative")
    result = (2.0 * inv_p_minus_1) / (t + math.sqrt(disc))
    return _clean_number(result, "TBILLEQ")


# ---------------------------------------------------------------------------
# Group F: French Accounting Depreciation (2)
# ---------------------------------------------------------------------------

@register_function(
    "AMORLINC",
    min_args=6,
    max_args=7,
    signature="AMORLINC(cost, date_purchased, first_period, salvage, period, rate[, basis])",
    summary="Return the linear depreciation for each accounting period (French accounting system).",
    rules=(
        "6–7 scalar arguments: cost > 0, date_purchased <= first_period, 0 <= salvage <= cost, "
        "integer period >= 0, rate > 0, optional basis in {0, 1, 3, 4} (default 0; basis 2 is #NUM!)."
    ),
    category="Financial",
    example=("=AMORLINC(2400,DATE(2008,8,19),DATE(2008,12,31),300,1,0.15,1)", 360),
)
def fn_amorlinc(calc, args, sheet):
    cost = _num_arg(calc, args[0], sheet)
    date_purchased = _date_arg(calc, args[1], sheet)
    first_period = _date_arg(calc, args[2], sheet)
    salvage = _num_arg(calc, args[3], sheet)
    period = to_int_trunc(calc.scalar_value(args[4], sheet), minimum=0)
    rate = _num_arg(calc, args[5], sheet)
    basis = _basis_arg(calc, args, 6, sheet, allow_basis_2=False)

    if cost <= 0.0 or salvage < 0.0 or salvage > cost or rate <= 0.0 or date_purchased > first_period:
        raise FormulaError("#NUM!", "Invalid parameters for AMORLINC")

    cost_delta = cost - salvage
    if cost_delta == 0.0:
        return 0.0

    one_rate = cost * rate
    zero_rate = yearfrac(date_purchased, first_period, basis) * rate * cost
    if zero_rate > cost_delta:
        zero_rate = cost_delta

    if period == 0:
        return _clean_number(zero_rate, "AMORLINC")

    rem = cost_delta - zero_rate - (period - 1) * one_rate
    if rem <= 0.0:
        return 0.0
    if rem >= one_rate:
        return _clean_number(one_rate, "AMORLINC")
    return _clean_number(rem, "AMORLINC")


@register_function(
    "AMORDEGRC",
    min_args=6,
    max_args=7,
    signature="AMORDEGRC(cost, date_purchased, first_period, salvage, period, rate[, basis])",
    summary="Return the degressive depreciation for each accounting period (French accounting system).",
    rules=(
        "6–7 scalar arguments: cost > 0, date_purchased <= first_period, 0 <= salvage <= cost, "
        "integer period >= 0, rate > 0, optional basis in {0, 1, 3, 4} (default 0; basis 2 is #NUM!). "
        "Applies coefficient 1.0 (<3 yr), 1.5 (3–4 yr), 2.0 (5–6 yr), or 2.5 (>6 yr) and rounds to the nearest integer."
    ),
    category="Financial",
    example=("=AMORDEGRC(2400,DATE(2008,8,19),DATE(2008,12,31),300,1,0.15,1)", 776),
)
def fn_amordegrc(calc, args, sheet):
    cost = _num_arg(calc, args[0], sheet)
    date_purchased = _date_arg(calc, args[1], sheet)
    first_period = _date_arg(calc, args[2], sheet)
    salvage = _num_arg(calc, args[3], sheet)
    period = to_int_trunc(calc.scalar_value(args[4], sheet), minimum=0)
    rate = _num_arg(calc, args[5], sheet)
    basis = _basis_arg(calc, args, 6, sheet, allow_basis_2=False)

    if cost <= 0.0 or salvage < 0.0 or salvage > cost or rate <= 0.0 or date_purchased > first_period:
        raise FormulaError("#NUM!", "Invalid parameters for AMORDEGRC")

    if cost == salvage:
        return 0

    use_per = 1.0 / rate
    if use_per < 3.0:
        coeff = 1.0
    elif use_per < 5.0:
        coeff = 1.5
    elif use_per <= 6.0:
        coeff = 2.0
    else:
        coeff = 2.5

    eff_rate = rate * coeff
    dep = _round_half_up_int(yearfrac(date_purchased, first_period, basis) * eff_rate * cost)
    if period == 0:
        return dep

    book = cost - dep
    rest = book - salvage

    for n in range(1, period + 1):
        if (n & 63) == 0:
            calc.check()
        dep = _round_half_up_int(eff_rate * book)
        rest -= dep
        if rest < 0.0:
            if period - n in (0, 1):
                return _round_half_up_int(max(0.0, book) * 0.5)
            return 0
        if dep == 0:
            return 0
        book -= dep

    return dep


# ---------------------------------------------------------------------------
# Group G: Odd First & Odd Last Period Securities (4)
# ---------------------------------------------------------------------------

@register_function(
    "ODDFPRICE",
    min_args=8,
    max_args=9,
    signature="ODDFPRICE(settlement, maturity, issue, first_coupon, rate, yld, redemption, frequency[, basis])",
    summary="Return the price per 100 face value of a security having an odd (short or long) first period.",
    rules=(
        "8–9 scalar arguments: issue <= settlement < first_coupon < maturity (with first_coupon aligned to "
        "maturity's coupon schedule), rate >= 0, yld >= 0, redemption > 0, frequency in {1, 2, 4}, optional basis in 0–4."
    ),
    category="Financial",
    example=(
        "=ROUND(ODDFPRICE(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0785,0.0625,100,2,1),4)",
        113.5977,
    ),
)
def fn_oddfprice(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    issue = _date_arg(calc, args[2], sheet)
    first_coupon = _date_arg(calc, args[3], sheet)
    rate = _num_arg(calc, args[4], sheet)
    yld = _num_arg(calc, args[5], sheet)
    redemption = _num_arg(calc, args[6], sheet)
    frequency = _freq_arg(calc, args[7], sheet)
    basis = _basis_arg(calc, args, 8, sheet)

    if rate < 0.0 or yld < 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "ODDFPRICE requires rate >= 0, yld >= 0, and redemption > 0")

    n_coupons, fc_frac, ai_frac, d_fc = _oddf_schedule_metrics(
        settlement, maturity, issue, first_coupon, frequency, basis, calc
    )
    price, _ = _oddf_price_and_deriv(
        yld, rate, redemption, frequency, n_coupons, fc_frac, ai_frac, d_fc, calc
    )
    return _clean_number(price, "ODDFPRICE")


@register_function(
    "ODDFYIELD",
    min_args=8,
    max_args=9,
    signature="ODDFYIELD(settlement, maturity, issue, first_coupon, rate, pr, redemption, frequency[, basis])",
    summary="Return the yield of a security that has an odd (short or long) first period.",
    rules=(
        "8–9 scalar arguments: issue <= settlement < first_coupon < maturity (with first_coupon aligned to "
        "maturity's coupon schedule), rate >= 0, pr > 0, redemption > 0, frequency in {1, 2, 4}, optional basis in 0–4."
    ),
    category="Financial",
    example=(
        "=ROUND(ODDFYIELD(DATE(2008,11,11),DATE(2021,3,1),DATE(2008,10,15),DATE(2009,3,1),0.0575,84.5,100,2,0),4)",
        0.0772,
    ),
)
def fn_oddfyield(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    issue = _date_arg(calc, args[2], sheet)
    first_coupon = _date_arg(calc, args[3], sheet)
    rate = _num_arg(calc, args[4], sheet)
    pr = _num_arg(calc, args[5], sheet)
    redemption = _num_arg(calc, args[6], sheet)
    frequency = _freq_arg(calc, args[7], sheet)
    basis = _basis_arg(calc, args, 8, sheet)

    if rate < 0.0 or pr <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "ODDFYIELD requires rate >= 0, pr > 0, and redemption > 0")

    n_coupons, fc_frac, ai_frac, d_fc = _oddf_schedule_metrics(
        settlement, maturity, issue, first_coupon, frequency, basis, calc
    )
    years = max(0.25, (n_coupons - 1 + d_fc) / frequency)
    guess = (100.0 * rate + (redemption - pr) / years) / (0.5 * (redemption + pr))

    def eval_fn(y: float) -> tuple[float, float]:
        return _oddf_price_and_deriv(
            y, rate, redemption, frequency, n_coupons, fc_frac, ai_frac, d_fc, calc
        )

    return _solve_yield(eval_fn, pr, frequency, guess, calc)


@register_function(
    "ODDLPRICE",
    min_args=7,
    max_args=8,
    signature="ODDLPRICE(settlement, maturity, last_interest, rate, yld, redemption, frequency[, basis])",
    summary="Return the price per 100 face value of a security having an odd (short or long) last coupon period.",
    rules=(
        "7–8 scalar arguments: last_interest <= settlement < maturity, rate >= 0, yld >= 0, "
        "redemption > 0, frequency in {1, 2, 4}, optional basis in 0–4 (default 0)."
    ),
    category="Financial",
    example=(
        "=ROUND(ODDLPRICE(DATE(2008,2,7),DATE(2008,6,15),DATE(2007,10,15),0.0375,0.0405,100,2,0),4)",
        99.8783,
    ),
)
def fn_oddlprice(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    last_interest = _date_arg(calc, args[2], sheet)
    rate = _num_arg(calc, args[3], sheet)
    yld = _num_arg(calc, args[4], sheet)
    redemption = _num_arg(calc, args[5], sheet)
    frequency = _freq_arg(calc, args[6], sheet)
    basis = _basis_arg(calc, args, 7, sheet)

    if rate < 0.0 or yld < 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "ODDLPRICE requires rate >= 0, yld >= 0, and redemption > 0")

    dc_tot, a_tot, dsc_tot = _oddl_schedule_metrics(
        settlement, maturity, last_interest, frequency, basis, calc
    )
    coupon = 100.0 * rate / frequency
    denom = 1.0 + dsc_tot * (yld / frequency)
    if denom <= 0.0:
        raise FormulaError("#NUM!", "Invalid yield denominator in ODDLPRICE")
    price = (redemption + coupon * dc_tot) / denom - coupon * a_tot
    return _clean_number(price, "ODDLPRICE")


@register_function(
    "ODDLYIELD",
    min_args=7,
    max_args=8,
    signature="ODDLYIELD(settlement, maturity, last_interest, rate, pr, redemption, frequency[, basis])",
    summary="Return the yield of a security that has an odd (short or long) last period.",
    rules=(
        "7–8 scalar arguments: last_interest <= settlement < maturity, rate >= 0, pr > 0, "
        "redemption > 0, frequency in {1, 2, 4}, optional basis in 0–4 (default 0)."
    ),
    category="Financial",
    example=(
        "=ROUND(ODDLYIELD(DATE(2008,4,20),DATE(2008,6,15),DATE(2007,12,24),0.0375,99.875,100,2,0),4)",
        0.0452,
    ),
)
def fn_oddlyield(calc, args, sheet):
    settlement = _date_arg(calc, args[0], sheet)
    maturity = _date_arg(calc, args[1], sheet)
    last_interest = _date_arg(calc, args[2], sheet)
    rate = _num_arg(calc, args[3], sheet)
    pr = _num_arg(calc, args[4], sheet)
    redemption = _num_arg(calc, args[5], sheet)
    frequency = _freq_arg(calc, args[6], sheet)
    basis = _basis_arg(calc, args, 7, sheet)

    if rate < 0.0 or pr <= 0.0 or redemption <= 0.0:
        raise FormulaError("#NUM!", "ODDLYIELD requires rate >= 0, pr > 0, and redemption > 0")

    dc_tot, a_tot, dsc_tot = _oddl_schedule_metrics(
        settlement, maturity, last_interest, frequency, basis, calc
    )
    if dsc_tot <= 0.0:
        raise FormulaError("#NUM!", "Zero settlement-to-maturity fraction in ODDLYIELD")
    coupon = 100.0 * rate / frequency
    dirty_pr = pr + coupon * a_tot
    if dirty_pr <= 0.0:
        raise FormulaError("#NUM!", "Nonpositive dirty price in ODDLYIELD")
    result = ((redemption + coupon * dc_tot) / dirty_pr - 1.0) * (frequency / dsc_tot)
    return _clean_number(result, "ODDLYIELD")
