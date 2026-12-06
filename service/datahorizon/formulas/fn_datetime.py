# SPDX-License-Identifier: GPL-3.0-only
"""Phase 2A Excel Date & Time worksheet functions (15 functions).

Implements DATEDIF, DATEVALUE, DAYS, DAYS360, EDATE, EOMONTH, ISOWEEKNUM,
NETWORKDAYS, NETWORKDAYS.INTL, TIMEVALUE, WEEKDAY, WEEKNUM, WORKDAY,
WORKDAY.INTL, and YEARFRAC under DataHorizon's real Gregorian calendar and
invariant English/ISO text parsing contract.
"""

from datetime import date, timedelta
import math
import re

from ..temporal import Temporal, to_serial
from .coercion import NUMBER_TEXT, from_date_serial, to_bool, to_int_trunc
from .daycount import add_months, days360, days_in_month, yearfrac
from .errors import FormulaError
from .registry import register_function


# ---------------------------------------------------------------------------
# Invariant English / ISO date & time text parsing (no host locale)
# ---------------------------------------------------------------------------

_MAX_TEMPORAL_TEXT = 256

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# Date-only patterns (matched against stripped input).
_RE_ISO_DATE = re.compile(r"(\d{4})([/-])(\d{1,2})\2(\d{1,2})\Z")
_RE_US_DATE = re.compile(r"(\d{1,2})([/-])(\d{1,2})\2(\d{2}|\d{4})\Z")
_RE_DMY_NAMED = re.compile(r"(\d{1,2})[-\s]+([A-Za-z]+)[-\s]+(\d{2}|\d{4})\Z")
_RE_MDY_NAMED = re.compile(r"([A-Za-z]+)[-\s]+(\d{1,2})(?:,\s*|[-\s]+)(\d{2}|\d{4})\Z")
_RE_YMD_NAMED = re.compile(r"(\d{4})[-\s]+([A-Za-z]+)[-\s]+(\d{1,2})\Z")

# Time-only patterns.
_RE_TIME_12H = re.compile(
    r"(\d{1,2})(?::(\d{1,2})(?::(\d{1,2})(?:\.(\d{1,12}))?)?)?\s*(AM|PM)\Z",
    re.IGNORECASE,
)
_RE_TIME_24H = re.compile(
    r"(\d{1,2}):(\d{1,2})(?::(\d{1,2})(?:\.(\d{1,12}))?)?\Z",
)

# Combined date + time splitters.
_RE_ISO_DATETIME = re.compile(
    r"(\d{4}-\d{1,2}-\d{1,2})[Tt](\d{1,2}:\d{1,2}(?::\d{1,2}(?:\.\d{1,12})?)?)\Z"
)
_RE_SPACE_DATETIME = re.compile(
    r"(.*\S)\s+(\d{1,2}(?::\d{1,2}(?::\d{1,2}(?:\.\d{1,12})?)?)?\s*(?:AM|PM)"
    r"|\d{1,2}:\d{1,2}(?::\d{1,2}(?:\.\d{1,12})?)?)\Z",
    re.IGNORECASE,
)


def _expand_year(raw: str) -> int:
    year = int(raw)
    if len(raw) == 2:
        return 2000 + year if year <= 29 else 1900 + year
    return year


def _make_excel_date(year: int, month: int, day: int) -> date | None:
    if not (1900 <= year <= 9999 and 1 <= month <= 12):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_date_str(text: str) -> date | None:
    s = text.strip()
    if not s or len(s) > _MAX_TEMPORAL_TEXT:
        return None

    m = _RE_ISO_DATE.fullmatch(s)
    if m:
        return _make_excel_date(int(m[1]), int(m[3]), int(m[4]))

    m = _RE_US_DATE.fullmatch(s)
    if m:
        return _make_excel_date(_expand_year(m[4]), int(m[1]), int(m[3]))

    m = _RE_DMY_NAMED.fullmatch(s)
    if m:
        month = _MONTH_NAMES.get(m[2].lower())
        if month is not None:
            return _make_excel_date(_expand_year(m[3]), month, int(m[1]))

    m = _RE_MDY_NAMED.fullmatch(s)
    if m:
        month = _MONTH_NAMES.get(m[1].lower())
        if month is not None:
            return _make_excel_date(_expand_year(m[3]), month, int(m[2]))

    m = _RE_YMD_NAMED.fullmatch(s)
    if m:
        month = _MONTH_NAMES.get(m[2].lower())
        if month is not None:
            return _make_excel_date(int(m[1]), month, int(m[3]))

    return None


def _parse_time_str(text: str) -> float | None:
    s = text.strip()
    if not s or len(s) > _MAX_TEMPORAL_TEXT:
        return None

    m = _RE_TIME_12H.fullmatch(s)
    if m:
        hour = int(m[1])
        minute = int(m[2]) if m[2] is not None else 0
        second = int(m[3]) if m[3] is not None else 0
        frac = float("0." + m[4]) if m[4] is not None else 0.0
        ampm = m[5].upper()
        if not (1 <= hour <= 12 and 0 <= minute <= 59 and 0 <= second <= 59):
            return None
        if ampm == "AM":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
        total_seconds = hour * 3600 + minute * 60 + second + frac
        result = total_seconds / 86400.0
        return 0.0 if result == 0 else result

    m = _RE_TIME_24H.fullmatch(s)
    if m:
        hour = int(m[1])
        minute = int(m[2])
        second = int(m[3]) if m[3] is not None else 0
        frac = float("0." + m[4]) if m[4] is not None else 0.0
        if hour == 24 and minute == 0 and second == 0 and frac == 0.0:
            return 0.0
        if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
            return None
        total_seconds = hour * 3600 + minute * 60 + second + frac
        result = total_seconds / 86400.0
        return 0.0 if result == 0 else result

    return None


def _parse_date_and_time(text: str) -> tuple[date | None, float | None]:
    """Parse invariant date, time, or combined datetime text into ``(date, time_frac)``."""
    s = text.strip()
    if not s or len(s) > _MAX_TEMPORAL_TEXT:
        return None, None

    iso_dt = _RE_ISO_DATETIME.fullmatch(s)
    if iso_dt:
        d = _parse_date_str(iso_dt[1])
        t = _parse_time_str(iso_dt[2])
        if d is not None and t is not None:
            return d, t
        return None, None

    d = _parse_date_str(s)
    if d is not None:
        return d, None

    t = _parse_time_str(s)
    if t is not None:
        return None, t

    sp_dt = _RE_SPACE_DATETIME.fullmatch(s)
    if sp_dt:
        d = _parse_date_str(sp_dt[1])
        t = _parse_time_str(sp_dt[2])
        if d is not None and t is not None:
            return d, t

    return None, None


# ---------------------------------------------------------------------------
# Shared date / weekend / holiday coercion helpers
# ---------------------------------------------------------------------------

_DEFAULT_WEEKENDS = frozenset((5, 6))  # Saturday (5), Sunday (6)

# Excel numeric weekend codes -> frozenset of Python date.weekday() ints (Mon=0..Sun=6).
_WEEKEND_CODES: dict[int, frozenset[int]] = {
    1: frozenset((5, 6)),   # Saturday, Sunday
    2: frozenset((6, 0)),   # Sunday, Monday
    3: frozenset((0, 1)),   # Monday, Tuesday
    4: frozenset((1, 2)),   # Tuesday, Wednesday
    5: frozenset((2, 3)),   # Wednesday, Thursday
    6: frozenset((3, 4)),   # Thursday, Friday
    7: frozenset((4, 5)),   # Friday, Saturday
    11: frozenset((6,)),    # Sunday only
    12: frozenset((0,)),    # Monday only
    13: frozenset((1,)),    # Tuesday only
    14: frozenset((2,)),    # Wednesday only
    15: frozenset((3,)),    # Thursday only
    16: frozenset((4,)),    # Friday only
    17: frozenset((5,)),    # Saturday only
}

# WEEKNUM System 1 return_type -> week start day in Python date.weekday() (Mon=0..Sun=6).
_WEEKNUM_START_WD: dict[int, int] = {
    1: 6,   # Sunday
    2: 0,   # Monday
    11: 0,  # Monday
    12: 1,  # Tuesday
    13: 2,  # Wednesday
    14: 3,  # Thursday
    15: 4,  # Friday
    16: 5,  # Saturday
    17: 6,  # Sunday
}


def _coerce_date(value) -> date:
    """Coerce a scalar value (Temporal, serial number, or invariant date text) to ``date``."""
    if isinstance(value, FormulaError):
        raise value
    if isinstance(value, Temporal):
        if value.kind == "time":
            raise FormulaError("#VALUE!", "Date argument cannot be time-only")
        parsed = value.parsed()
        return parsed.date() if value.kind == "datetime" else parsed
    if type(value) is str:
        if len(value) > _MAX_TEMPORAL_TEXT:
            raise FormulaError("#VALUE!", "Invalid date text")
        stripped = value.strip()
        if NUMBER_TEXT.fullmatch(stripped):
            num = float(stripped)
            if not math.isfinite(num) or num < 0:
                raise FormulaError("#NUM!", "Date serial must be finite and nonnegative")
            return from_date_serial(math.floor(num)).parsed()
        parsed_date, _ = _parse_date_and_time(value)
        if parsed_date is not None:
            return parsed_date
        raise FormulaError("#VALUE!", f"Invalid date text: {value!r}")
    if value is None:
        return from_date_serial(0).parsed()
    if type(value) is bool:
        return from_date_serial(int(value)).parsed()
    if type(value) in (int, float):
        if not math.isfinite(value) or value < 0:
            raise FormulaError("#NUM!", "Date serial must be finite and nonnegative")
        return from_date_serial(math.floor(value)).parsed()
    raise FormulaError("#VALUE!", "Expected a date or nonnegative serial number")


def _date_arg(calc, node, sheet) -> date:
    value = calc.scalar_value(node, sheet)
    if type(value) is str:
        calc.text_work(value)
    return _coerce_date(value)


def _parse_weekend_arg(calc, node, sheet) -> frozenset[int]:
    """Parse NETWORKDAYS.INTL / WORKDAY.INTL weekend code or 7-char Mon–Sun bitmask."""
    if node[0] == "missing":
        return _DEFAULT_WEEKENDS
    value = calc.scalar_value(node, sheet)
    if isinstance(value, FormulaError):
        raise value
    if isinstance(value, Temporal):
        raise FormulaError("#VALUE!", "Weekend parameter cannot be a temporal value")
    if type(value) is str:
        calc.text_work(value)
        if len(value) != 7 or any(ch not in ("0", "1") for ch in value):
            raise FormulaError("#VALUE!", "Weekend string must be 7 characters of '0' and '1'")
        if value == "1111111":
            raise FormulaError("#VALUE!", "Weekend string cannot mark all 7 days as non-working")
        return frozenset(idx for idx, ch in enumerate(value) if ch == "1")
    code = to_int_trunc(value, allow_text=False)
    weekends = _WEEKEND_CODES.get(code)
    if weekends is None:
        raise FormulaError("#NUM!", f"Invalid weekend code: {code}")
    return weekends


def _extract_holidays(calc, node, sheet) -> frozenset[date]:
    """Extract a deduplicated set of holiday dates from a scalar or range argument."""
    if node[0] == "missing":
        return frozenset()
    holidays: set[date] = set()
    for value, _ in calc.argument_values([node], sheet):
        calc.check()
        if isinstance(value, FormulaError):
            raise value
        if value is None:
            continue
        if type(value) is bool:
            raise FormulaError("#VALUE!", "Holiday dates cannot be Boolean values")
        if type(value) is str:
            calc.text_work(value)
        holidays.add(_coerce_date(value))
    return frozenset(holidays)


def _count_networkdays(calc, start: date, end: date, weekends: frozenset[int], holidays: frozenset[date]) -> int:
    """Count inclusive working days between ``start`` and ``end`` in O(1 + |holidays|)."""
    if start > end:
        sign = -1
        lo, hi = end, start
    else:
        sign = 1
        lo, hi = start, end

    total_days = (hi - lo).days + 1
    full_weeks, rem = divmod(total_days, 7)
    workdays_per_week = 7 - len(weekends)
    count = full_weeks * workdays_per_week
    start_wd = lo.weekday()
    for offset in range(rem):
        if (start_wd + offset) % 7 not in weekends:
            count += 1

    if holidays:
        for idx, hol in enumerate(holidays):
            if idx % 64 == 0:
                calc.check()
            if lo <= hol <= hi and hol.weekday() not in weekends:
                count -= 1

    return 0 if count == 0 else sign * count


def _step_workdays_no_holidays(base: date, count: int, direction: int, weekends: frozenset[int]) -> date:
    """Advance ``base`` by ``count > 0`` working days in ``direction`` (+1 or -1), ignoring holidays."""
    workdays_per_week = 7 - len(weekends)
    full_weeks, rem = divmod(count - 1, workdays_per_week)
    try:
        current = base + timedelta(days=direction * full_weeks * 7)
    except (OverflowError, ValueError) as error:
        raise FormulaError("#NUM!", "Resulting date exceeds years 0001–9999") from error

    needed = rem + 1
    delta = timedelta(days=direction)
    while needed > 0:
        try:
            current = current + delta
        except (OverflowError, ValueError) as error:
            raise FormulaError("#NUM!", "Resulting date exceeds years 0001–9999") from error
        if current.weekday() not in weekends:
            needed -= 1
    return current


def _advance_workdays(calc, start: date, days: int, weekends: frozenset[int], holidays: frozenset[date]) -> date:
    """Advance ``start`` by ``days`` working days skipping ``weekends`` and ``holidays``."""
    if days == 0:
        return start

    direction = 1 if days > 0 else -1
    remaining = abs(days)

    if direction > 0:
        relevant = sorted(h for h in holidays if h > start and h.weekday() not in weekends)
    else:
        relevant = sorted((h for h in holidays if h < start and h.weekday() not in weekends), reverse=True)

    current = start
    idx = 0
    n_hol = len(relevant)

    while remaining > 0:
        calc.check()
        candidate = _step_workdays_no_holidays(current, remaining, direction, weekends)
        skipped = 0
        if direction > 0:
            while idx < n_hol and relevant[idx] <= candidate:
                skipped += 1
                idx += 1
        else:
            while idx < n_hol and relevant[idx] >= candidate:
                skipped += 1
                idx += 1
        if skipped == 0:
            return candidate
        current = candidate
        remaining = skipped

    return current


# ---------------------------------------------------------------------------
# Registered Date & Time functions (15 functions)
# ---------------------------------------------------------------------------

@register_function(
    "DATEDIF",
    min_args=3,
    max_args=3,
    signature="DATEDIF(start_date, end_date, unit)",
    summary="Calculate the difference between two dates in years, months, or days.",
    rules=(
        "Three scalar arguments: start_date, end_date, and unit text. "
        "Supports all six case-insensitive unit codes: 'Y', 'M', 'D', 'MD', 'YM', and 'YD'. "
        "Returns #NUM! if start_date > end_date or unit is unrecognized. "
        "Dates may be native Temporal dates/datetimes, nonnegative 1900-system serials (serial 60 is #NUM!), or invariant date text."
    ),
    category="Date/time",
    example=('=DATEDIF(DATE(2020,1,15),DATE(2024,3,20),"Y")', 4),
)
def fn_datedif(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    end = _date_arg(calc, args[1], sheet)
    unit_val = calc.scalar_value(args[2], sheet)
    if isinstance(unit_val, FormulaError):
        raise unit_val
    if type(unit_val) is not str:
        raise FormulaError("#NUM!", "DATEDIF unit must be one of 'Y', 'M', 'D', 'MD', 'YM', 'YD'")
    calc.text_work(unit_val)
    unit = unit_val.upper()
    if unit not in ("Y", "M", "D", "MD", "YM", "YD"):
        raise FormulaError("#NUM!", f"Invalid DATEDIF unit: {unit_val!r}")
    if start > end:
        raise FormulaError("#NUM!", "DATEDIF requires start_date <= end_date")

    if unit == "D":
        return (end - start).days

    years = end.year - start.year
    if (end.month, end.day) < (start.month, start.day):
        years -= 1
    if unit == "Y":
        return years

    if unit == "YD":
        anniversary = add_months(start, years * 12)
        return (end - anniversary).days

    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    if unit == "M":
        return months
    if unit == "YM":
        return months % 12

    # unit == "MD": remaining days after subtracting complete months (non-negative).
    prev_anchor = add_months(start, months)
    return (end - prev_anchor).days


@register_function(
    "DATEVALUE",
    min_args=1,
    max_args=1,
    signature="DATEVALUE(date_text)",
    summary="Convert an invariant date text string to an Excel 1900-system serial number.",
    rules=(
        "One plain Text argument (non-text values including Temporal dates, numbers, Booleans, and blanks return #VALUE!). "
        "Parses invariant English/ISO and US formats (YYYY-MM-DD, M/D/YYYY, DD-Mon-YYYY, Month D, YYYY, with optional time ignored) "
        "for Gregorian dates in 1900-01-01..9999-12-31. Nonexistent 1900-02-29 is #VALUE!. Returns an integer serial number."
    ),
    category="Date/time",
    example=('=DATEVALUE("2024-03-15")', 45366),
)
def fn_datevalue(calc, args, sheet):
    value = calc.scalar_value(args[0], sheet)
    if isinstance(value, FormulaError):
        raise value
    if type(value) is not str:
        raise FormulaError("#VALUE!", "DATEVALUE requires a text argument")
    calc.text_work(value)
    parsed_date, _ = _parse_date_and_time(value)
    if parsed_date is None:
        raise FormulaError("#VALUE!", f"DATEVALUE could not parse date text: {value!r}")
    return int(to_serial(Temporal(parsed_date.isoformat(), "date")))


@register_function(
    "DAYS",
    min_args=2,
    max_args=2,
    signature="DAYS(end_date, start_date)",
    summary="Return the number of Gregorian calendar days between two dates.",
    rules=(
        "Two scalar date arguments in (end_date, start_date) order. "
        "Accepts native Temporal dates/datetimes, nonnegative 1900-system serials (serial 60 is #NUM!), or invariant date text. "
        "Returns end_date - start_date as an integer (negative when end_date < start_date)."
    ),
    category="Date/time",
    example=("=DAYS(DATE(2024,3,15),DATE(2024,3,1))", 14),
    xlfn="_xlfn.",
)
def fn_days(calc, args, sheet):
    end = _date_arg(calc, args[0], sheet)
    start = _date_arg(calc, args[1], sheet)
    return (end - start).days


@register_function(
    "DAYS360",
    min_args=2,
    max_args=3,
    signature="DAYS360(start_date, end_date[, method])",
    summary="Return the number of days between two dates based on a 360-day year.",
    rules=(
        "2–3 scalar arguments: start_date, end_date, and optional Boolean method (FALSE/omitted = US NASD 30/360, "
        "TRUE = European 30E/360). Dates accept Temporal dates/datetimes, nonnegative serials (serial 60 is #NUM!), or invariant date text."
    ),
    category="Date/time",
    example=("=DAYS360(DATE(2024,1,1),DATE(2024,12,31))", 360),
)
def fn_days360(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    end = _date_arg(calc, args[1], sheet)
    if len(args) >= 3 and args[2][0] != "missing":
        method = to_bool(calc.scalar_value(args[2], sheet))
    else:
        method = False
    return days360(start, end, method=method)


@register_function(
    "EDATE",
    min_args=2,
    max_args=2,
    signature="EDATE(start_date, months)",
    summary="Return the date a specified number of months before or after start_date.",
    rules=(
        "Two scalar arguments: start_date and integer months (fractions truncate toward zero). "
        "Clamps day-of-month to the target month's end when necessary. Returns a typed Gregorian date; "
        "results outside years 0001–9999 or serial 60 return #NUM!."
    ),
    category="Date/time",
    example=("=EDATE(DATE(2024,1,31),1)", "2024-02-29"),
)
def fn_edate(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    months = to_int_trunc(calc.scalar_value(args[1], sheet))
    try:
        result = add_months(start, months, eom=False)
    except ValueError as error:
        raise FormulaError("#NUM!", str(error)) from error
    return Temporal(result.isoformat(), "date")


@register_function(
    "EOMONTH",
    min_args=2,
    max_args=2,
    signature="EOMONTH(start_date, months)",
    summary="Return the last day of the month a specified number of months before or after start_date.",
    rules=(
        "Two scalar arguments: start_date and integer months (fractions truncate toward zero). "
        "Returns a typed Gregorian date for the final calendar day of the target month; "
        "results outside years 0001–9999 or serial 60 return #NUM!."
    ),
    category="Date/time",
    example=("=EOMONTH(DATE(2024,1,15),2)", "2024-03-31"),
)
def fn_eomonth(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    months = to_int_trunc(calc.scalar_value(args[1], sheet))
    total_months = start.year * 12 + (start.month - 1) + months
    year, month0 = divmod(total_months, 12)
    month = month0 + 1
    if not 1 <= year <= 9999:
        raise FormulaError("#NUM!", "Resulting date exceeds years 0001–9999")
    result = date(year, month, days_in_month(year, month))
    return Temporal(result.isoformat(), "date")


@register_function(
    "ISOWEEKNUM",
    min_args=1,
    max_args=1,
    signature="ISOWEEKNUM(date)",
    summary="Return the ISO 8601 week number (1–53) for a date.",
    rules=(
        "One scalar date argument (Temporal date/datetime, nonnegative 1900-system serial, or invariant date text). "
        "ISO weeks begin on Monday and week 1 contains the first Thursday of the year. Serial 60 is #NUM!."
    ),
    category="Date/time",
    example=("=ISOWEEKNUM(DATE(2024,3,15))", 11),
    xlfn="_xlfn.",
)
def fn_isoweeknum(calc, args, sheet):
    d = _date_arg(calc, args[0], sheet)
    return int(d.isocalendar().week)


@register_function(
    "NETWORKDAYS",
    min_args=2,
    max_args=3,
    signature="NETWORKDAYS(start_date, end_date[, holidays])",
    summary="Return the number of whole working days (Mon–Fri) between two dates.",
    rules=(
        "2–3 arguments: start_date, end_date, and optional scalar or range of holiday dates. "
        "Both endpoints are inclusive; Saturday and Sunday are excluded. Returns a negative count when start_date > end_date. "
        "Blank cells in holidays are ignored; errors and invalid holiday values propagate."
    ),
    category="Date/time",
    example=("=NETWORKDAYS(DATE(2024,3,11),DATE(2024,3,15))", 5),
    takes_refs=True,
    array_lifting=False,
)
def fn_networkdays(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    end = _date_arg(calc, args[1], sheet)
    holidays = _extract_holidays(calc, args[2], sheet) if len(args) >= 3 else frozenset()
    return _count_networkdays(calc, start, end, _DEFAULT_WEEKENDS, holidays)


@register_function(
    "NETWORKDAYS.INTL",
    min_args=2,
    max_args=4,
    signature="NETWORKDAYS.INTL(start_date, end_date[, weekend[, holidays]])",
    summary="Return the number of whole working days between two dates with custom weekends.",
    rules=(
        "2–4 arguments: start_date, end_date, optional weekend code (1–7, 11–17) or 7-character Mon–Sun '0'/'1' bitmask "
        "('1111111' is #VALUE!; default is Saturday/Sunday), and optional scalar or range of holiday dates. "
        "Both endpoints are inclusive; returns a negative count when start_date > end_date."
    ),
    category="Date/time",
    example=("=NETWORKDAYS.INTL(DATE(2024,3,11),DATE(2024,3,17),11)", 6),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.NETWORKDAYS.INTL",
    xlfn="_xlfn.",
)
def fn_networkdays_intl(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    end = _date_arg(calc, args[1], sheet)
    weekends = _parse_weekend_arg(calc, args[2], sheet) if len(args) >= 3 else _DEFAULT_WEEKENDS
    holidays = _extract_holidays(calc, args[3], sheet) if len(args) >= 4 else frozenset()
    return _count_networkdays(calc, start, end, weekends, holidays)


@register_function(
    "TIMEVALUE",
    min_args=1,
    max_args=1,
    signature="TIMEVALUE(time_text)",
    summary="Convert an invariant time text string to a fractional day in [0, 1).",
    rules=(
        "One plain Text argument (non-text values including Temporal times, numbers, Booleans, and blanks return #VALUE!). "
        "Parses invariant 24-hour and 12-hour AM/PM clock formats (with optional leading date ignored; date-only text yields 0.0). "
        "Returns a decimal fraction of a 24-hour day in [0, 1)."
    ),
    category="Date/time",
    example=('=TIMEVALUE("18:00")', 0.75),
)
def fn_timevalue(calc, args, sheet):
    value = calc.scalar_value(args[0], sheet)
    if isinstance(value, FormulaError):
        raise value
    if type(value) is not str:
        raise FormulaError("#VALUE!", "TIMEVALUE requires a text argument")
    calc.text_work(value)
    parsed_date, parsed_time = _parse_date_and_time(value)
    if parsed_time is not None:
        return parsed_time
    if parsed_date is not None:
        return 0.0
    raise FormulaError("#VALUE!", f"TIMEVALUE could not parse time text: {value!r}")


@register_function(
    "WEEKDAY",
    min_args=1,
    max_args=2,
    signature="WEEKDAY(serial_number[, return_type])",
    summary="Return the day of the week as an integer.",
    rules=(
        "1–2 scalar arguments: date (Temporal date/datetime, nonnegative serial, or invariant date text) and optional "
        "return_type (1: Sun=1..Sat=7 default; 2/11: Mon=1..Sun=7; 3: Mon=0..Sun=6; 12..17: Tue..Sun=1..7). "
        "Invalid return_type or serial 60 returns #NUM!."
    ),
    category="Date/time",
    example=("=WEEKDAY(DATE(2024,3,15))", 6),
)
def fn_weekday(calc, args, sheet):
    d = _date_arg(calc, args[0], sheet)
    if len(args) >= 2 and args[1][0] != "missing":
        return_type = to_int_trunc(calc.scalar_value(args[1], sheet))
    else:
        return_type = 1

    wd = d.weekday()  # Mon=0 .. Sun=6
    if return_type == 1:
        return (wd + 1) % 7 + 1
    if return_type == 2:
        return wd + 1
    if return_type == 3:
        return wd
    if 11 <= return_type <= 17:
        start_wd = return_type - 11
        return (wd - start_wd) % 7 + 1
    raise FormulaError("#NUM!", f"Invalid WEEKDAY return_type: {return_type}")


@register_function(
    "WEEKNUM",
    min_args=1,
    max_args=2,
    signature="WEEKNUM(serial_number[, return_type])",
    summary="Return the week number of the year for a date.",
    rules=(
        "1–2 scalar arguments: date and optional return_type (1/17: week begins Sunday [default]; "
        "2/11: Monday; 12..16: Tuesday..Saturday; 21: ISO 8601 week number). "
        "Invalid return_type or serial 60 returns #NUM!."
    ),
    category="Date/time",
    example=("=WEEKNUM(DATE(2012,3,9),1)", 10),
)
def fn_weeknum(calc, args, sheet):
    d = _date_arg(calc, args[0], sheet)
    if len(args) >= 2 and args[1][0] != "missing":
        return_type = to_int_trunc(calc.scalar_value(args[1], sheet))
    else:
        return_type = 1

    if return_type == 21:
        return int(d.isocalendar().week)

    start_wd = _WEEKNUM_START_WD.get(return_type)
    if start_wd is None:
        raise FormulaError("#NUM!", f"Invalid WEEKNUM return_type: {return_type}")

    jan1 = date(d.year, 1, 1)
    offset = (jan1.weekday() - start_wd) % 7
    day_of_year0 = (d - jan1).days
    return (day_of_year0 + offset) // 7 + 1


@register_function(
    "WORKDAY",
    min_args=2,
    max_args=3,
    signature="WORKDAY(start_date, days[, holidays])",
    summary="Return the date a specified number of working days (Mon–Fri) before or after start_date.",
    rules=(
        "2–3 arguments: start_date, integer days (fractions truncate toward zero), and optional scalar or range of holiday dates. "
        "Excludes Saturdays, Sundays, and holidays; days=0 returns start_date unchanged. "
        "Returns a typed Gregorian date; results outside years 0001–9999 return #NUM!."
    ),
    category="Date/time",
    example=("=WORKDAY(DATE(2024,3,15),3)", "2024-03-20"),
    takes_refs=True,
    array_lifting=False,
)
def fn_workday(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    days = to_int_trunc(calc.scalar_value(args[1], sheet))
    holidays = _extract_holidays(calc, args[2], sheet) if len(args) >= 3 else frozenset()
    result = _advance_workdays(calc, start, days, _DEFAULT_WEEKENDS, holidays)
    return Temporal(result.isoformat(), "date")


@register_function(
    "WORKDAY.INTL",
    min_args=2,
    max_args=4,
    signature="WORKDAY.INTL(start_date, days[, weekend[, holidays]])",
    summary="Return the date a specified number of working days before or after start_date with custom weekends.",
    rules=(
        "2–4 arguments: start_date, integer days (fractions truncate toward zero), optional weekend code (1–7, 11–17) or "
        "7-character Mon–Sun '0'/'1' bitmask ('1111111' is #VALUE!; default is Saturday/Sunday), and optional scalar or range of holidays. "
        "days=0 returns start_date unchanged. Returns a typed Gregorian date."
    ),
    category="Date/time",
    example=("=WORKDAY.INTL(DATE(2024,3,15),3,7)", "2024-03-19"),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.WORKDAY.INTL",
    xlfn="_xlfn.",
)
def fn_workday_intl(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    days = to_int_trunc(calc.scalar_value(args[1], sheet))
    weekends = _parse_weekend_arg(calc, args[2], sheet) if len(args) >= 3 else _DEFAULT_WEEKENDS
    holidays = _extract_holidays(calc, args[3], sheet) if len(args) >= 4 else frozenset()
    result = _advance_workdays(calc, start, days, weekends, holidays)
    return Temporal(result.isoformat(), "date")


@register_function(
    "YEARFRAC",
    min_args=2,
    max_args=3,
    signature="YEARFRAC(start_date, end_date[, basis])",
    summary="Return the fraction of the year represented by the whole days between two dates.",
    rules=(
        "2–3 scalar arguments: start_date, end_date, and optional day-count basis (0=US 30/360 [default], "
        "1=Actual/Actual, 2=Actual/360, 3=Actual/365, 4=European 30E/360; fractions truncate toward zero). "
        "Order of start_date and end_date does not affect the nonnegative result. Invalid basis or serial 60 is #NUM!."
    ),
    category="Date/time",
    example=("=YEARFRAC(DATE(2024,1,1),DATE(2024,7,1),0)", 0.5),
)
def fn_yearfrac(calc, args, sheet):
    start = _date_arg(calc, args[0], sheet)
    end = _date_arg(calc, args[1], sheet)
    if len(args) >= 3 and args[2][0] != "missing":
        basis = to_int_trunc(calc.scalar_value(args[2], sheet))
    else:
        basis = 0
    if basis not in (0, 1, 2, 3, 4):
        raise FormulaError("#NUM!", f"YEARFRAC basis must be 0–4, got {basis}")
    result = yearfrac(start, end, basis=basis)
    if not math.isfinite(result):
        raise FormulaError("#NUM!", "YEARFRAC produced a non-finite result")
    return 0.0 if result == 0 else result
