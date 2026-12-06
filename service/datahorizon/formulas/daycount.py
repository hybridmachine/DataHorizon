# SPDX-License-Identifier: GPL-3.0-only
"""Excel-compatible day-count conventions and calendar month arithmetic.

Shared by Date & Time worksheet functions (DAYS360, EDATE, EOMONTH, YEARFRAC)
and Phase 5B bond/fixed-income functions (ACCRINT, COUP*, PRICE, YIELD, etc.).
Follows DataHorizon's real Gregorian calendar contract (no fake 1900-02-29).
"""

from datetime import date

_MONTH_LENGTHS = (0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def is_leap_year(y: int) -> bool:
    """Return True if Gregorian year ``y`` is a leap year."""
    return (y % 4 == 0 and y % 100 != 0) or (y % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    """Return the number of days in Gregorian ``(year, month)``."""
    if month == 2 and is_leap_year(year):
        return 29
    return _MONTH_LENGTHS[month]


def is_end_of_month(d: date) -> bool:
    """Return True if ``d`` is the last calendar day of its month."""
    return d.day == days_in_month(d.year, d.month)


def _is_last_day_of_feb(d: date) -> bool:
    return d.month == 2 and d.day == (29 if is_leap_year(d.year) else 28)


def _leap_years_up_to(y: int) -> int:
    """Number of Gregorian leap years in 1..y (for y >= 0)."""
    return y // 4 - y // 100 + y // 400


def add_months(d: date, months: int, *, eom: bool = False) -> date:
    """Shift ``d`` by ``months`` calendar months.

    Normally clamps the day to the target month's length (Excel ``EDATE`` rule).
    When ``eom=True`` and ``d`` is the last day of its month, preserves the
    end-of-month position (Excel bond coupon schedule rule).

    Raises ``ValueError`` if the resulting year falls outside 0001..9999.
    """
    total_months = d.year * 12 + (d.month - 1) + months
    year, month0 = divmod(total_months, 12)
    month = month0 + 1
    if not 1 <= year <= 9999:
        raise ValueError("Resulting date exceeds years 0001–9999")
    target_max = days_in_month(year, month)
    if eom and is_end_of_month(d):
        day = target_max
    else:
        day = min(d.day, target_max)
    return date(year, month, day)


def days360(d1: date, d2: date, method: bool = False) -> int:
    """Compute the 30/360 day count between ``d1`` and ``d2``.

    - ``method=False``: US (NASD) 30/360 convention (Excel default).
    - ``method=True``: European 30E/360 convention.
    """
    y1, m1, day1 = d1.year, d1.month, d1.day
    y2, m2, day2 = d2.year, d2.month, d2.day

    if method:
        # European 30E/360: day 31 becomes 30 on both dates independently.
        if day1 == 31:
            day1 = 30
        if day2 == 31:
            day2 = 30
    else:
        # US (NASD) 30/360 matching Microsoft Excel DAYS360 / YEARFRAC basis 0.
        if _is_last_day_of_feb(d1):
            if _is_last_day_of_feb(d2):
                day2 = 30
            day1 = 30
        if day1 == 31:
            day1 = 30
        if day2 == 31 and day1 == 30:
            day2 = 30

    return (y2 - y1) * 360 + (m2 - m1) * 30 + (day2 - day1)


def actual_days_in_year(d1: date, d2: date) -> float:
    """Return Excel's exact Basis-1 (Actual/Actual) denominator for ``(d1, d2)``.

    Implements the documented Excel average-year-length rule:
    - Same year: 366.0 if leap year, else 365.0.
    - Span of at most one year across adjacent years (``d2.year == d1.year + 1``
      and ``(d2.month, d2.day) <= (d1.month, d1.day)``): 366.0 if Feb 29 falls
      within the closed interval ``[d1, d2]``, else 365.0.
    - Span exceeding one year: mean calendar year length across all years from
      ``d1.year`` through ``d2.year`` inclusive.
    """
    if d1 > d2:
        d1, d2 = d2, d1

    y1, y2 = d1.year, d2.year
    if y1 == y2:
        return 366.0 if is_leap_year(y1) else 365.0

    if y2 == y1 + 1 and (d2.month, d2.day) <= (d1.month, d1.day):
        if is_leap_year(y1) and d1 <= date(y1, 2, 29) <= d2:
            return 366.0
        if is_leap_year(y2) and d1 <= date(y2, 2, 29) <= d2:
            return 366.0
        return 365.0

    num_years = y2 - y1 + 1
    leap_years = _leap_years_up_to(y2) - _leap_years_up_to(y1 - 1)
    return (num_years * 365 + leap_years) / num_years


def yearfrac(d1: date, d2: date, basis: int = 0) -> float:
    """Compute the year fraction between ``d1`` and ``d2`` under Excel basis 0–4.

    - ``0``: US (NASD) 30/360
    - ``1``: Actual/Actual (Excel average-year-length rule)
    - ``2``: Actual/360
    - ``3``: Actual/365
    - ``4``: European 30E/360

    Symmetric in ``d1`` and ``d2`` (always nonnegative). Raises ``ValueError``
    for basis values outside ``0..4``.
    """
    if basis not in (0, 1, 2, 3, 4):
        raise ValueError(f"Invalid day-count basis {basis!r}; expected 0..4")

    if d1 > d2:
        d1, d2 = d2, d1
    if d1 == d2:
        return 0.0

    if basis == 0:
        return days360(d1, d2, method=False) / 360.0
    if basis == 1:
        return (d2 - d1).days / actual_days_in_year(d1, d2)
    if basis == 2:
        return (d2 - d1).days / 360.0
    if basis == 3:
        return (d2 - d1).days / 365.0
    return days360(d1, d2, method=True) / 360.0
