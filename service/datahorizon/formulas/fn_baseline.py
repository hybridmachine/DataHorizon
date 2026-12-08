# SPDX-License-Identifier: GPL-3.0-only
"""Baseline 53 Excel worksheet functions extracted verbatim from formula.py and functions.py."""

from datetime import date, timedelta
from decimal import Context, Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, localcontext
import math
import re

from ..temporal import Temporal, from_serial
from .coercion import NUMBER_TEXT, bounded_text, bounded_text_size, numeric, scalar_text
from .criteria import Criterion
from .errors import CELL_ERRORS, FormulaError
from .evaluator import RangeValue
from .refs import ReferenceValue, split_sheet_prefix
from .registry import register_function


# ---------------------------------------------------------------------------
# Shared catalog rule text & fixtures (identical to legacy functions.py)
# ---------------------------------------------------------------------------

TEXT_RULES = (
    "One scalar argument. Blank/NULL becomes empty Text, Boolean becomes TRUE/FALSE, "
    "and numbers use invariant unformatted canonical text; existing Text is never parsed. "
    "Errors propagate. Text results are limited to 32,767 Unicode characters and 64 KiB UTF-8; "
    "limits stay visible through IFERROR."
)

SUBSTRING_RULES = (
    TEXT_RULES.removeprefix("One scalar argument. ")
    + " Positions/counts require numeric/Boolean/blank scalars, never numeric Text; "
    "finite fractional values truncate toward zero. Negative counts and MID start below 1 are #VALUE!. "
    "Counts beyond the input clamp through slicing; no padding. Unicode code points, not bytes or grapheme clusters."
)

CONDITIONAL_RULES = (
    "Cell/rectangular ranges, bounded by the time budget of the read and by 4,194,304 cells read by one formula; "
    "shared input/deadline limits apply. Scalar criteria: finite numbers (including numeric criteria Text), "
    "typed Boolean, or case-insensitive Unicode-folded Text with =, <>, <, >, <=, >=. Numeric criteria may compare "
    "finite numeric Text; blank criteria become zero. Empty Text criteria match blank/NULL/empty Text. "
    "Equality/inequality supports * and ? with ~ escaping; criteria Text is capped at 255 characters. "
    "Ordinary errors in criteria-range cells do not match; cycle/resource failures propagate. "
    "This is an explicit stage, not every Excel coercion/locale."
)

CONDITIONAL_EXAMPLE = (
    [dict(row=row, col=2, source=label, kind="text") for row, label in enumerate(("Pen", "Book", "Pen"), 1)]
    + [dict(row=row, col=3, source=str(value)) for row, value in enumerate((2, 5, 3), 1)]
)

MULTIPLE_RULES = (
    CONDITIONAL_RULES
    + " 1–127 range/criterion pairs, aligned shapes with AND semantics. All criteria expressions and each aligned "
    "criteria cell are evaluated, so mismatches do not hide cycles/resource failures. No implicit resizing."
)

LOOKUP_EXAMPLE = [
    dict(row=1, col=2, source="00123", kind="text"),
    dict(row=2, col=2, source="00456", kind="text"),
    dict(row=1, col=3, source="Pen", kind="text"),
    dict(row=2, col=3, source="Book", kind="text"),
]


# ---------------------------------------------------------------------------
# Date / Time (10 functions)
# ---------------------------------------------------------------------------

def _calendar_part(calc, name, args, sheet):
    values = [calc.scalar_value(arg, sheet) for arg in args]
    try:
        if name == "DATE":
            year, month, day = [int(numeric(value)) for value in values]
            if not 0 <= year <= 9999:
                raise ValueError("DATE year must be 0–9999")
            if year < 1900:
                year += 1900
            year, month0 = divmod(year * 12 + month - 1, 12)
            value = date(year, month0 + 1, 1) + timedelta(days=day - 1)
            return Temporal(value.isoformat(), "date")
        value = values[0]
        if isinstance(value, Temporal):
            if value.kind == "time":
                raise FormulaError("#VALUE!", "Calendar extraction requires a date")
        else:
            value = from_serial(numeric(value), "date")
        return getattr(value.parsed(), {"YEAR": "year", "MONTH": "month", "DAY": "day"}[name])
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", str(error)) from error


def _clock_part(calc, name, args, sheet):
    values = [calc.scalar_value(arg, sheet) for arg in args]
    try:
        if name == "TIME":
            hour, minute, second = [int(numeric(value)) for value in values]
            if any(not 0 <= part <= 32767 for part in (hour, minute, second)):
                raise ValueError("TIME components must be 0–32767")
            total = (hour * 3600 + minute * 60 + second) % 86400
            return Temporal(f"{total // 3600:02}:{total // 60 % 60:02}:{total % 60:02}", "time")
        value = values[0]
        if isinstance(value, Temporal):
            if value.kind == "date":
                return 0
        else:
            serial = numeric(value)
            if serial < 0:
                raise ValueError("Clock serial must be nonnegative")
            value = from_serial(serial, "time")
        return getattr(value.parsed(), {"HOUR": "hour", "MINUTE": "minute", "SECOND": "second"}[name])
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", str(error)) from error


@register_function(
    "DATE",
    min_args=3,
    max_args=3,
    signature="DATE(year, month, day)",
    summary="Construct a typed Gregorian date.",
    rules="Three scalar numeric/Boolean/blank arguments, fractions truncate. Years 0–1899 add 1900; years outside 0–9999 fail. Month/day overflow normalizes using the real Gregorian calendar; 1900-02-29 normalizes to March 1. Result outside years 0001–9999 is #NUM!. Text and ranges fail.",
    category="Date/time",
    example=("=DATE(2024,2,29)", "2024-02-29"),
)
def fn_date(calc, args, sheet):
    return _calendar_part(calc, "DATE", args, sheet)


@register_function(
    "TIME",
    min_args=3,
    max_args=3,
    signature="TIME(hour, minute, second)",
    summary="Construct a typed civil clock.",
    rules="Three scalar numeric/Boolean/blank components, fractions truncate toward zero. Each truncated component must be 0–32767. Overflow wraps within 24 hours. Text/ranges fail; invalid components are #NUM!.",
    category="Date/time",
    example=("=TIME(27,0,0)", "03:00:00"),
)
def fn_time(calc, args, sheet):
    return _clock_part(calc, "TIME", args, sheet)


@register_function(
    "TODAY",
    min_args=0,
    max_args=0,
    signature="TODAY()",
    summary="Return the calculation snapshot’s UTC date.",
    rules="No arguments. One UTC civil clock sample per calculation across all cells/sheets; later reads recalculate without writes or change hooks. Host timezone and locale do not participate.",
    category="Date/time",
    example=("=YEAR(TODAY())>=2020", True),
    volatile=True,
)
def fn_today(calc, args, sheet):
    return Temporal(calc.clock.date().isoformat(), "date")


@register_function(
    "NOW",
    min_args=0,
    max_args=0,
    signature="NOW()",
    summary="Return the calculation snapshot’s UTC datetime.",
    rules="No arguments. Shares TODAY’s UTC clock within a calculation; microsecond civil ISO result. Later snapshots receive a new sample. No timer writes or retrospective hooks.",
    category="Date/time",
    example=("=SECOND(NOW())>=0", True),
    volatile=True,
)
def fn_now(calc, args, sheet):
    return Temporal(calc.clock.isoformat(), "datetime")


for _name, _part, _result in (("HOUR", "hour", 12), ("MINUTE", "minute", 34), ("SECOND", "second", 56)):
    def _make_clock(fn_name):
        def _handler(calc, args, sheet):
            return _clock_part(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _name,
        min_args=1,
        max_args=1,
        signature=_name + "(time)",
        summary="Extract the " + _part + ".",
        rules="One scalar native time/datetime, date (midnight), or nonnegative numeric serial. Uses fractional serial day. Blank/Boolean numeric coercions apply; Text/ranges fail. SECOND discards fractional seconds.",
        category="Date/time",
        example=("=" + _name + "(TIME(12,34,56))", _result),
    )(_make_clock(_name))

for _name, _part, _result in (("YEAR", "year", 2024), ("MONTH", "month", 2), ("DAY", "day", 29)):
    def _make_cal(fn_name):
        def _handler(calc, args, sheet):
            return _calendar_part(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _name,
        min_args=1,
        max_args=1,
        signature=_name + "(date)",
        summary="Extract the Gregorian " + _part + ".",
        rules="One scalar date/datetime or numeric 1900-system serial. Time-only and Text fail; blank/Boolean numeric coercions apply. Fractional serial days are discarded. Serial 60 is #NUM!.",
        category="Date/time",
        example=("=" + _name + "(DATE(2024,2,29))", _result),
    )(_make_cal(_name))


# ---------------------------------------------------------------------------
# Aggregates (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "SUM",
    min_args=0,
    max_args=None,
    signature="SUM(value, …)",
    summary="Add numeric scalars and ranges.",
    rules="Text, blanks and Booleans are ignored. Referenced errors propagate; nonfinite subtotals fail. Zero arguments returns zero.",
    category="Aggregate",
    example=("=SUM(2,3)", 5),
    takes_refs=True,
    array_lifting=False,
)
def fn_sum(calc, args, sheet):
    total = 0
    for arg in args:
        is_ref_expr = arg[0] in ("range", "union", "intersect") or (
            arg[0] == "ref" and split_sheet_prefix(arg[1])[1] is not None
        )
        if is_ref_expr:
            areas = calc.resolve_areas(arg, sheet)
            items = (item for scope in areas for _, _, item in calc.stored(scope))
        else:
            value = calc.evaluate(arg, sheet)
            if isinstance(value, RangeValue):
                items = (item for _, _, item in calc.stored(value.scope))
            elif isinstance(value, ReferenceValue):
                items = (item for scope in value.areas for _, _, item in calc.stored(scope))
            else:
                items = [value]
        overflow = False
        for item in items:
            if not overflow and isinstance(item, (int, float)) and not isinstance(item, bool):
                total += item
                overflow = not math.isfinite(total)
        if overflow:
            raise FormulaError("#NUM!", "SUM exceeds the finite numeric range")
    return total


def _aggregate(calc, name, args, sheet):
    count = 0
    total = 0.0
    extreme = None
    for value, referenced in calc.argument_values(args, sheet):
        calc.check()
        if isinstance(value, FormulaError):
            if name == "COUNTA":
                count += 1
                continue
            if name == "COUNT":
                continue
            raise value
        if name == "COUNTA":
            count += value is not None
            continue
        if type(value) not in (int, float):
            if referenced or value is None:
                continue
            if type(value) is bool:
                value = int(value)
            elif isinstance(value, str) and NUMBER_TEXT.fullmatch(value.strip()):
                value = float(value.strip())
            elif name == "COUNT":
                continue
            else:
                raise FormulaError("#VALUE!", name + " requires numeric direct arguments")
        if not math.isfinite(value):
            if name == "COUNT":
                continue
            raise FormulaError("#NUM!", "Non-finite aggregate input")
        count += 1
        if name == "AVERAGE":
            total += value
            if not math.isfinite(total):
                raise FormulaError("#NUM!", "AVERAGE subtotal exceeds the finite range")
        elif name in ("MIN", "MAX"):
            extreme = value if extreme is None else (min(extreme, value) if name == "MIN" else max(extreme, value))
    if name == "AVERAGE":
        if not count:
            raise FormulaError("#DIV/0!", "AVERAGE has no numeric inputs")
        return total / count
    if name in ("COUNT", "COUNTA"):
        return count
    return extreme if extreme is not None else 0


_AGG_RULES = (
    "1–255 arguments. Referenced Text/Booleans are ignored by numeric aggregates; direct arguments have explicit "
    "coercion rules. COUNTA includes empty Text and ordinary errors; COUNT ignores ordinary referenced errors. "
    "AVERAGE with no numeric inputs is #DIV/0!; MIN/MAX return zero."
)

for _name, _summary, _example, _result in (
    ("AVERAGE", "Arithmetic mean of numeric inputs.", "=AVERAGE(2,4)", 3),
    ("MIN", "Smallest numeric input.", "=MIN(2,4)", 2),
    ("MAX", "Largest numeric input.", "=MAX(2,4)", 4),
    ("COUNT", "Count numeric inputs.", "=COUNT(2,4)", 2),
    ("COUNTA", "Count nonblank inputs.", "=COUNTA(2,4)", 2),
):
    def _make_agg(fn_name):
        def _handler(calc, args, sheet):
            return _aggregate(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _name,
        min_args=1,
        max_args=255,
        signature=_name + "(value, …)",
        summary=_summary,
        rules=_AGG_RULES,
        category="Aggregate",
        example=(_example, _result),
        takes_refs=True,
        array_lifting=False,
    )(_make_agg(_name))


# ---------------------------------------------------------------------------
# Logical (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "IF",
    min_args=2,
    max_args=3,
    signature="IF(condition, if_true[, if_false])",
    summary="Choose one scalar result.",
    rules="Numeric, Boolean or blank condition; evaluate only the selected branch. Omitted false result is FALSE.",
    category="Logical",
    example=("=IF(TRUE,7,1/0)", 7),
    takes_refs=True,
)
def fn_if(calc, args, sheet):
    condition = calc.deref_scalar(calc.evaluate(args[0], sheet))
    if not isinstance(condition, (int, float, bool, type(None))):
        raise FormulaError("#VALUE!", "IF condition must be numeric or boolean")
    if condition:
        return calc.evaluate(args[1], sheet)
    return calc.evaluate(args[2], sheet) if len(args) == 3 else False


def _logical_agg(calc, name, args, sheet):
    result = name == "AND"
    count = 0
    for value, referenced in calc.argument_values(args, sheet):
        calc.check()
        if isinstance(value, FormulaError):
            raise value
        if value is None or (referenced and isinstance(value, str)):
            continue
        logical = calc.logical_value(value)
        count += 1
        # Evaluate every argument: Python's any/all would hide later errors.
        result = (result and logical) if name == "AND" else (result or logical)
    if not count:
        raise FormulaError("#VALUE!", "Logical aggregate has no numeric or Boolean inputs")
    return result


for _name, _formula, _result in (("AND", "=AND(TRUE,1)", True), ("OR", "=OR(FALSE,1)", True)):
    def _make_log(fn_name):
        def _handler(calc, args, sheet):
            return _logical_agg(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _name,
        min_args=1,
        max_args=255,
        signature=_name + "(value, …)",
        summary="Combine logical inputs.",
        rules="1–255 arguments. Referenced Text/blanks are ignored. Direct TRUE/FALSE Text is accepted. All arguments are evaluated; errors propagate. No eligible inputs is #VALUE!.",
        category="Logical",
        example=(_formula, _result),
        takes_refs=True,
        array_lifting=False,
    )(_make_log(_name))


@register_function(
    "NOT",
    min_args=1,
    max_args=1,
    signature="NOT(value)",
    summary="Invert a logical input.",
    rules="One scalar argument. Numeric/Boolean/blank and TRUE/FALSE Text are accepted; other Text and ranges fail.",
    category="Logical",
    example=("=NOT(FALSE)", True),
)
def fn_not(calc, args, sheet):
    return not calc.logical_value(calc.deref_scalar(calc.evaluate(args[0], sheet)))


def _if_error_family(calc, name, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", name + " requires scalar expressions")
    try:
        value = calc.deref_scalar(calc.evaluate(args[0], sheet), preserve_blank=True)
    except FormulaError as error:
        if error.code not in (CELL_ERRORS if name == "IFERROR" else {"#N/A"}):
            raise
        value = calc.deref_scalar(calc.evaluate(args[1], sheet))
    if isinstance(value, list):
        raise FormulaError("#VALUE!", name + " array results are unavailable")
    return "" if value is None else value


@register_function(
    "IFERROR",
    min_args=2,
    max_args=2,
    signature="IFERROR(value, fallback)",
    summary="Return fallback for an ordinary spreadsheet error.",
    rules="Two scalar arguments; fallback is lazy. Blank success becomes empty Text. Cycle and resource failures remain visible.",
    category="Logical",
    example=("=IFERROR(1/0,9)", 9),
    takes_refs=True,
)
def fn_iferror(calc, args, sheet):
    return _if_error_family(calc, "IFERROR", args, sheet)


@register_function(
    "IFNA",
    min_args=2,
    max_args=2,
    signature="IFNA(value, fallback)",
    summary="Return a lazy fallback only for #N/A.",
    rules="Two scalar expressions. Other ordinary errors, cycles and resource failures propagate. Successful blank/NULL becomes empty Text, as for IFERROR; arrays unavailable.",
    category="Logical",
    example=('=IFNA(XLOOKUP(7,B1,C1),"missing")', "missing"),
    takes_refs=True,
    xlfn="_xlfn.",
)
def fn_ifna(calc, args, sheet):
    return _if_error_family(calc, "IFNA", args, sheet)


# ---------------------------------------------------------------------------
# Numeric (4 functions)
# ---------------------------------------------------------------------------

def _round_family(calc, name, args, sheet):
    number = numeric(calc.deref_scalar(calc.evaluate(args[0], sheet)))
    digits = numeric(calc.deref_scalar(calc.evaluate(args[1], sheet)))
    if not -15 <= digits <= 15:
        raise FormulaError("#NUM!", "Rounding supports -15 through 15 decimal places")
    if int(digits) != digits:
        raise FormulaError("#VALUE!", "Rounding digits must be an integer")
    rounding = {"ROUND": ROUND_HALF_UP, "ROUNDUP": ROUND_UP, "ROUNDDOWN": ROUND_DOWN}[name]
    try:
        with localcontext(Context(prec=340)):
            # Round the shortest decimal spelling of the binary64 value.
            result = float(Decimal(str(number)).quantize(Decimal(1).scaleb(-int(digits)), rounding=rounding))
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormulaError("#NUM!", "Rounding exceeded the numeric range") from error
    if not math.isfinite(result):
        raise FormulaError("#NUM!", "Rounding exceeded the finite range")
    return 0.0 if result == 0 else result


@register_function(
    "ABS",
    min_args=1,
    max_args=1,
    signature="ABS(number)",
    summary="Absolute numeric value.",
    rules="One scalar numeric argument. Boolean/blank numeric coercions apply; Text and ranges fail.",
    category="Numeric",
    example=("=ABS(-2)", 2),
)
def fn_abs(calc, args, sheet):
    return abs(numeric(calc.deref_scalar(calc.evaluate(args[0], sheet))))


for _name, _rule, _result in (
    ("ROUND", "Half away from zero.", 1.25),
    ("ROUNDUP", "Away from zero.", 1.26),
    ("ROUNDDOWN", "Toward zero.", 1.25),
):
    def _make_round(fn_name):
        def _handler(calc, args, sheet):
            return _round_family(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _name,
        min_args=2,
        max_args=2,
        signature=_name + "(number, digits)",
        summary="Round a number in decimal notation.",
        rules=_rule + " Two scalar numeric arguments; integer digits from -15 to 15. Uses the shortest decimal spelling of binary64 input. No implicit Text conversion. Nonfinite results fail.",
        category="Numeric",
        example=("=" + _name + "(1.254,2)", _result),
    )(_make_round(_name))


# ---------------------------------------------------------------------------
# Text (14 functions)
# ---------------------------------------------------------------------------

def _basic_text(calc, name, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", name + " requires a scalar argument")
    text = scalar_text(calc.deref_scalar(calc.evaluate(args[0], sheet)))
    calc.text_work(text)
    if name == "LEN":
        return len(text)
    if name == "TRIM":
        result = re.sub(" +", " ", text.strip(" "))
    elif name == "UPPER":
        result = text.upper()
    else:
        result = text.lower()
    result = bounded_text(result)
    calc.check()
    return result


@register_function(
    "LEN",
    min_args=1,
    max_args=1,
    signature="LEN(text)",
    summary="Count Unicode code points, including spaces.",
    rules=TEXT_RULES + " Combining marks and variation selectors count separately; no UTF-16 unit or grapheme counting.",
    category="Text",
    example=('=LEN("Data")', 4),
)
def fn_len(calc, args, sheet):
    return _basic_text(calc, "LEN", args, sheet)


@register_function(
    "TRIM",
    min_args=1,
    max_args=1,
    signature="TRIM(text)",
    summary="Remove outer ASCII spaces and collapse internal runs.",
    rules=TEXT_RULES + " Only U+0020 spaces are changed; tabs, newlines and nonbreaking spaces remain.",
    category="Text",
    example=('=TRIM("  Data   Horizon  ")', "Data Horizon"),
)
def fn_trim(calc, args, sheet):
    return _basic_text(calc, "TRIM", args, sheet)


@register_function(
    "UPPER",
    min_args=1,
    max_args=1,
    signature="UPPER(text)",
    summary="Convert Text to Unicode uppercase.",
    rules=TEXT_RULES + " Uses Python Unicode casing, independent of locale; casing can expand characters.",
    category="Text",
    example=('=UPPER("Data")', "DATA"),
)
def fn_upper(calc, args, sheet):
    return _basic_text(calc, "UPPER", args, sheet)


@register_function(
    "LOWER",
    min_args=1,
    max_args=1,
    signature="LOWER(text)",
    summary="Convert Text to Unicode lowercase.",
    rules=TEXT_RULES + " Uses Python Unicode casing, independent of locale; casing can expand characters.",
    category="Text",
    example=('=LOWER("Data")', "data"),
)
def fn_lower(calc, args, sheet):
    return _basic_text(calc, "LOWER", args, sheet)


def _substring(calc, name, args, sheet):
    if any(arg[0] in ("range", "union") for arg in args):
        raise FormulaError("#VALUE!", name + " requires scalar arguments")
    text = scalar_text(calc.deref_scalar(calc.evaluate(args[0], sheet)))
    calc.text_work(text)

    def count(arg, minimum):
        value = numeric(calc.deref_scalar(calc.evaluate(arg, sheet)))
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite text position")
        if value < minimum:
            raise FormulaError("#VALUE!", "Text positions/counts are outside their supported range")
        return int(value)

    if name == "MID":
        start = count(args[1], 1) - 1
        length = count(args[2], 0)
        result = text[start : start + length]
    else:
        length = count(args[1], 0) if len(args) == 2 else 1
        result = text[:length] if name == "LEFT" else text[-length:] if length else ""
    result = bounded_text(result)
    calc.check()
    return result


@register_function(
    "LEFT",
    min_args=1,
    max_args=2,
    signature="LEFT(text[, count])",
    summary="Return the first count characters (default 1).",
    rules=SUBSTRING_RULES,
    category="Text",
    example=('=LEFT("Data",2)', "Da"),
)
def fn_left(calc, args, sheet):
    return _substring(calc, "LEFT", args, sheet)


@register_function(
    "RIGHT",
    min_args=1,
    max_args=2,
    signature="RIGHT(text[, count])",
    summary="Return the last count characters (default 1).",
    rules=SUBSTRING_RULES,
    category="Text",
    example=('=RIGHT("Data",2)', "ta"),
)
def fn_right(calc, args, sheet):
    return _substring(calc, "RIGHT", args, sheet)


@register_function(
    "MID",
    min_args=3,
    max_args=3,
    signature="MID(text, start, count)",
    summary="Return characters at a 1-based starting position.",
    rules=SUBSTRING_RULES,
    category="Text",
    example=('=MID("Data",2,2)', "at"),
)
def fn_mid(calc, args, sheet):
    return _substring(calc, "MID", args, sheet)


@register_function(
    "CONCAT",
    min_args=1,
    max_args=253,
    signature="CONCAT(text, …)",
    summary="Join scalar arguments and rectangular ranges in row-major order.",
    rules="1–253 arguments. " + TEXT_RULES.removeprefix("One scalar argument. ") + " Blank/NULL contributes empty Text. All referenced errors propagate; no delimiter is inserted. Results are built incrementally and bounded before joining.",
    category="Text",
    example=('=CONCAT("Data"," ","Horizon")', "Data Horizon"),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.CONCAT",
    xlfn="_xlfn.",
)
def fn_concat(calc, args, sheet):
    return calc.concatenate_values(value for value, _ in calc.argument_values(args, sheet))


@register_function(
    "EXACT",
    min_args=2,
    max_args=2,
    signature="EXACT(text1, text2)",
    summary="Compare scalar Text with case-sensitive Unicode equality.",
    rules=TEXT_RULES.removeprefix("One scalar argument. ") + " Two scalars; formatting is ignored. No trimming, case folding or Unicode normalization.",
    category="Text",
    example=('=EXACT("Data","data")', False),
)
def fn_exact(calc, args, sheet):
    if any(node[0] in ("range", "union") for node in args):
        raise FormulaError("#VALUE!", "EXACT requires scalars")
    result = calc.text_argument(args[0], sheet) == calc.text_argument(args[1], sheet)
    calc.check()
    return result


@register_function(
    "SUBSTITUTE",
    min_args=3,
    max_args=4,
    signature="SUBSTITUTE(text, old_text, new_text[, occurrence])",
    summary="Replace literal non-overlapping Text occurrences.",
    rules=TEXT_RULES.removeprefix("One scalar argument. ") + " Occurrence requires a numeric/Boolean scalar at least 1, with finite fractions truncated; numeric Text is rejected. Case-sensitive, no wildcards/normalization. Omitted occurrence replaces all; supplied occurrence is 1-based. Empty old_text leaves input unchanged. Result size is checked before replacement allocation.",
    category="Text",
    example=('=SUBSTITUTE("a-b-a","a","x",2)', "a-b-x"),
)
def fn_substitute(calc, args, sheet):
    if any(node[0] in ("range", "union") for node in args):
        raise FormulaError("#VALUE!", "SUBSTITUTE requires scalars")
    text, old, new = (calc.text_argument(node, sheet) for node in args[:3])
    occurrence = calc.integer_argument(args[3], sheet, 1) if len(args) == 4 else None
    if not old:
        return bounded_text(text)
    if occurrence is None:
        count = text.count(old)
        calc.check()
        bounded_text_size(
            len(text) + count * (len(new) - len(old)),
            len(text.encode()) + count * (len(new.encode()) - len(old.encode())),
        )
        result = text.replace(old, new)
        calc.check()
        return result
    begin = 0
    for _ in range(occurrence):
        calc.check()
        found = text.find(old, begin)
        if found < 0:
            return bounded_text(text)
        begin = found + len(old)
    return calc.concatenate_values((text[:found], new, text[begin:]))


@register_function(
    "REPLACE",
    min_args=4,
    max_args=4,
    signature="REPLACE(text, start, count, new_text)",
    summary="Replace characters at a 1-based Unicode position.",
    rules=TEXT_RULES.removeprefix("One scalar argument. ") + " Four scalars. Numeric/Boolean/blank positions/counts, finite fractions truncate; numeric Text rejected. Start at least 1, count at least 0. Beyond-end start appends; count clamps without padding. Zero count inserts. Result built with bounded concatenation.",
    category="Text",
    example=('=REPLACE("00123",3,2,"AB")', "00AB3"),
)
def fn_replace(calc, args, sheet):
    if any(node[0] in ("range", "union") for node in args):
        raise FormulaError("#VALUE!", "REPLACE requires scalars")
    text = calc.text_argument(args[0], sheet)
    start = calc.integer_argument(args[1], sheet, 1)
    count = calc.integer_argument(args[2], sheet, 0)
    new = calc.text_argument(args[3], sheet)
    return calc.concatenate_values((text[: start - 1], new, text[start - 1 + count :]))


@register_function(
    "FIND",
    min_args=2,
    max_args=3,
    signature="FIND(find_text, within_text[, start])",
    summary="Find a case-sensitive literal Unicode Text position.",
    rules=TEXT_RULES.removeprefix("One scalar argument. ") + " Two or three scalars. Returns 1-based code-point position, start defaults to 1. Numeric/Boolean start, finite fractions truncate; numeric Text rejected. Start must be 1 through length+1; empty needle returns start. Missing match is #VALUE!. Wildcards are literal; no normalization.",
    category="Text",
    example=('=FIND("a","Data",3)', 4),
)
def fn_find(calc, args, sheet):
    if any(node[0] in ("range", "union") for node in args):
        raise FormulaError("#VALUE!", "FIND requires scalars")
    needle = calc.text_argument(args[0], sheet)
    text = calc.text_argument(args[1], sheet)
    start = calc.integer_argument(args[2], sheet, 1) if len(args) == 3 else 1
    if start > len(text) + 1:
        raise FormulaError("#VALUE!", "Start exceeds Text length plus one")
    position = text.find(needle, start - 1)
    calc.check()
    if position < 0:
        raise FormulaError("#VALUE!", "Text was not found")
    return position + 1


@register_function(
    "SEARCH",
    min_args=2,
    max_args=3,
    signature="SEARCH(find_text, within_text[, start])",
    summary="Find a case-insensitive wildcard Text position.",
    rules=TEXT_RULES.removeprefix("One scalar argument. ") + " Two or three scalars. 1-based original Unicode code-point positions after casefolding; * matches any folded sequence, ? one folded character, ~ escapes * ? ~. Pattern at most 255 original characters. Start defaults to 1; numeric/Boolean finite truncation, from 1 through length+1, no numeric Text. Empty pattern returns start; missing is #VALUE!. Bounded non-regex matcher; resource failures are visible.",
    category="Text",
    example=('=SEARCH("H*","Data Horizon")', 6),
)
def fn_search(calc, args, sheet):
    if any(node[0] in ("range", "union") for node in args):
        raise FormulaError("#VALUE!", "SEARCH requires scalars")
    needle = calc.text_argument(args[0], sheet)
    text = calc.text_argument(args[1], sheet)
    start = calc.integer_argument(args[2], sheet, 1) if len(args) == 3 else 1
    if start > len(text) + 1:
        raise FormulaError("#VALUE!", "Start exceeds Text length plus one")
    if len(needle) > 255:
        raise FormulaError("#LIMIT!", "SEARCH pattern exceeds 255 characters")
    needle = needle.casefold()
    pattern = []
    i = 0
    while i < len(needle):
        char = needle[i]
        if char == "~" and i + 1 < len(needle) and needle[i + 1] in "*?~":
            i += 1
            pattern.append(("literal", needle[i]))
        else:
            pattern.append((char, "") if char in "*?" else ("literal", char))
        i += 1
    parts = []
    origins = []
    for position, char in enumerate(text[start - 1 :], start):
        if (position - start) % 256 == 0:
            calc.check()
        folded = char.casefold()
        parts.append(folded)
        origins.extend([position] * len(folded))
    folded = "".join(parts)
    calc.text_work(folded)
    if all(kind == "literal" for kind, _ in pattern):
        found = folded.find("".join(value for _, value in pattern))
        calc.check()
        if found >= 0:
            return origins[found] if found < len(origins) else len(text) + 1
    else:
        for offset in range(len(folded) + 1):
            calc.check()
            if calc.wildcard_prefix(pattern, folded, offset):
                return origins[offset] if offset < len(origins) else len(text) + 1
    raise FormulaError("#VALUE!", "Text was not found")


@register_function(
    "TEXTJOIN",
    min_args=3,
    max_args=255,
    signature="TEXTJOIN(delimiter, ignore_empty, text, …)",
    summary="Join scalar/range values with a delimiter.",
    rules="3–255 arguments, at most 253 values/ranges. Scalar delimiter uses invariant Text conversion; ignore_empty accepts numeric/Boolean/blank, never Text. Ranges flatten row-major. True skips blank/NULL/empty Text; false keeps empty fields. Numbers/Booleans use invariant Text spelling, existing Text stays literal. Errors/cycles/limits propagate; output bounded incrementally to 32,767 characters/64 KiB.",
    category="Text",
    example=('=TEXTJOIN("-",TRUE,"00","",123)', "00-123"),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.TEXTJOIN",
    xlfn="_xlfn.",
)
def fn_textjoin(calc, args, sheet):
    if args[0][0] in ("range", "union") or args[1][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "TEXTJOIN delimiter/flag must be scalar")
    delimiter = calc.text_argument(args[0], sheet)
    flag = calc.scalar_value(args[1], sheet)
    if type(flag) not in (bool, int, float, type(None)):
        raise FormulaError("#VALUE!", "ignore_empty must be numeric, Boolean or blank")

    def pieces():
        first = True
        for value, _ in calc.argument_values(args[2:], sheet, empty=not flag):
            calc.check()
            if isinstance(value, FormulaError):
                raise value
            text = scalar_text(value)
            if flag and not text:
                continue
            if not first:
                yield delimiter
            yield text
            first = False

    return calc.concatenate_values(pieces())


# ---------------------------------------------------------------------------
# Conditional Aggregates (4 functions)
# ---------------------------------------------------------------------------

def _conditional_single(calc, name, args, sheet):
    scope = calc.range_geometry(args[0], sheet)
    sums = calc.range_geometry(args[2], sheet) if len(args) == 3 else scope
    if (scope[3] - scope[1], scope[4] - scope[2]) != (sums[3] - sums[1], sums[4] - sums[2]):
        raise FormulaError("#VALUE!", "SUMIF ranges require the same shape")
    if args[1][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Criteria must be scalar")
    criterion = Criterion(calc.deref_scalar(calc.evaluate(args[1], sheet)), calc)
    return calc.criteria_total([(scope, criterion)], None if name == "COUNTIF" else sums, name)


def _conditional_multi(calc, name, args, sheet):
    offset = 1 if name == "SUMIFS" else 0
    if not 2 <= len(args) - offset <= 254 or (len(args) - offset) % 2:
        raise FormulaError("#NAME?", name + " requires 1–127 range/criterion pairs")
    pairs = []
    shape = None
    for index in range(offset, len(args), 2):
        scope = calc.range_geometry(args[index], sheet)
        current = (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
        if shape is not None and current != shape:
            raise FormulaError("#VALUE!", "Criteria ranges must have the same shape")
        shape = current
        pairs.append((scope, Criterion(calc.scalar_value(args[index + 1], sheet), calc)))
    sums = calc.range_geometry(args[0], sheet) if offset else None
    if sums and (sums[3] - sums[1] + 1, sums[4] - sums[2] + 1) != shape:
        raise FormulaError("#VALUE!", "Sum range must have the same shape")
    return calc.criteria_total(pairs, sums, name)


@register_function(
    "COUNTIF",
    min_args=2,
    max_args=2,
    signature="COUNTIF(range, criteria)",
    summary="Count matching cells in one bounded range.",
    rules=CONDITIONAL_RULES,
    category="Conditional",
    example=('=COUNTIF(B1:B3,"Pen")', 2, CONDITIONAL_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_countif(calc, args, sheet):
    return _conditional_single(calc, "COUNTIF", args, sheet)


@register_function(
    "SUMIF",
    min_args=2,
    max_args=3,
    signature="SUMIF(range, criteria[, sum_range])",
    summary="Sum numeric values aligned with matching criteria cells.",
    rules=CONDITIONAL_RULES + " Sum range defaults to criteria range and must have the exact same shape. Only matching sum cells are evaluated; Text/Boolean/blank sums are ignored. Matching errors and nonfinite running sums propagate.",
    category="Conditional",
    example=('=SUMIF(B1:B3,"Pen",C1:C3)', 5, CONDITIONAL_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumif(calc, args, sheet):
    return _conditional_single(calc, "SUMIF", args, sheet)


@register_function(
    "COUNTIFS",
    min_args=2,
    max_args=254,
    signature="COUNTIFS(range1, criteria1[, range2, criteria2, …])",
    summary="Count cells satisfying every aligned criterion.",
    rules=MULTIPLE_RULES,
    category="Conditional",
    example=('=COUNTIFS(B1:B3,"Pen",C1:C3,">2")', 1, CONDITIONAL_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_countifs(calc, args, sheet):
    return _conditional_multi(calc, "COUNTIFS", args, sheet)


@register_function(
    "SUMIFS",
    min_args=3,
    max_args=255,
    signature="SUMIFS(sum_range, range1, criteria1[, range2, criteria2, …])",
    summary="Sum numeric cells satisfying every aligned criterion.",
    rules=MULTIPLE_RULES + " Sum range must have the same shape. Only matching sums are evaluated; Text/Boolean/blank ignored, matching errors/nonfinite totals propagate.",
    category="Conditional",
    example=('=SUMIFS(C1:C3,B1:B3,"Pen",C1:C3,">2")', 3, CONDITIONAL_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumifs(calc, args, sheet):
    return _conditional_multi(calc, "SUMIFS", args, sheet)


# ---------------------------------------------------------------------------
# Lookup (3 functions)
# ---------------------------------------------------------------------------

@register_function(
    "XLOOKUP",
    min_args=3,
    max_args=6,
    signature="XLOOKUP(value, lookup_range, return_range[, if_not_found[, match_mode[, search_mode]]])",
    summary="Return the first exact matching value from aligned vectors.",
    rules="3–6 arguments; same-shaped single-row/column ranges, bounded by the time budget of the read and by 4,194,304 cells read by one formula. Only match_mode=0 and search_mode=1 are supported. Numbers/Booleans/Text/blank remain distinct; Text uses Unicode casefolding without numeric parsing, trimming or wildcards. Only the matched return cell and needed fallback are evaluated. Missing without fallback is #N/A. Blank returns/fallbacks become zero, empty Text remains Text. Lookup errors before a match propagate; later entries are not read. Shared work/input/deadline and Text-result limits apply.",
    category="Lookup",
    example=('=XLOOKUP("00123",B1:B2,C1:C2)', "Pen", LOOKUP_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.XLOOKUP",
    xlfn="_xlfn.",
)
def fn_xlookup(calc, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Lookup value must be scalar")
    for index, expected in ((4, 0), (5, 1)):
        if len(args) > index:
            if args[index][0] in ("range", "union"):
                raise FormulaError("#VALUE!", "Lookup modes must be scalar")
            mode = calc.deref_scalar(calc.evaluate(args[index], sheet))
            if type(mode) not in (int, float) or mode != expected:
                raise FormulaError("#VALUE!", "Only exact match_mode 0 and forward search_mode 1 are supported")
    lookup = calc.range_geometry(args[1], sheet)
    returns = calc.range_geometry(args[2], sheet)
    shape = (lookup[3] - lookup[1] + 1, lookup[4] - lookup[2] + 1)
    if min(shape) != 1 or shape != (returns[3] - returns[1] + 1, returns[4] - returns[2] + 1):
        raise FormulaError("#VALUE!", "Lookup/return ranges must be same-shaped vectors")
    key = calc.exact_lookup_key(calc.deref_scalar(calc.evaluate(args[0], sheet)))
    found = calc.first_match(lookup, key, returns)
    if found is not None:
        value = found[1]
        if isinstance(value, str):
            value = bounded_text(value)
        return 0 if value is None else value
    if len(args) >= 4:
        if args[3][0] in ("range", "union"):
            raise FormulaError("#VALUE!", "Lookup fallback must be scalar")
        value = calc.deref_scalar(calc.evaluate(args[3], sheet))
        if isinstance(value, list):
            raise FormulaError("#VALUE!", "Lookup fallback must be scalar")
        if isinstance(value, str):
            value = bounded_text(value)
        return 0 if value is None else value
    raise FormulaError("#N/A", "Lookup value was not found")


@register_function(
    "INDEX",
    min_args=2,
    max_args=3,
    signature="INDEX(range, row[, column])",
    summary="Return one selected scalar from a bounded rectangle.",
    rules="Cell/rectangular references, bounded by the time budget of the read and by 4,194,304 cells read by one formula; only the selected cell is read. Indices are 1-based numeric/Boolean finite truncated scalars, never numeric Text or zero. Two arguments select a position in a vector; 2D rectangles require the column argument. Out of bounds is #REF!. Blank/NULL returns zero; Text remains literal within result limits. No arrays or reference-valued results.",
    category="Lookup",
    example=("=INDEX(C1:C2,1)", "Pen", LOOKUP_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_index(calc, args, sheet):
    scope = calc.range_geometry(args[0], sheet)
    height = scope[3] - scope[1] + 1
    width = scope[4] - scope[2] + 1
    row = calc.integer_argument(args[1], sheet, 1)
    if len(args) == 3:
        col = calc.integer_argument(args[2], sheet, 1)
    elif height == 1:
        row, col = 1, row
    elif width == 1:
        col = 1
    else:
        raise FormulaError("#VALUE!", "Two-dimensional scalar INDEX requires a column")
    if row > height or col > width:
        raise FormulaError("#REF!", "INDEX position exceeds its range")
    value = calc.cell(scope[0], scope[1] + row - 1, scope[2] + col - 1)
    if isinstance(value, str):
        value = bounded_text(value)
    calc.check()
    return 0 if value is None else value


@register_function(
    "MATCH",
    min_args=3,
    max_args=3,
    signature="MATCH(value, lookup_range, 0)",
    summary="Return the first exact matching position in a vector.",
    rules="Explicit numeric match_type 0 is required; omitted/approximate modes reject. Numbers, Boolean, Text and blank stay distinct as in XLOOKUP; Text uses Unicode casefolding, wildcard characters are literal. Forward first match, errors before match propagate, later entries unread. Missing is #N/A. One row or column, bounded by the time budget of the read and by 4,194,304 cells read by one formula; shared input/deadline bounds.",
    category="Lookup",
    example=('=MATCH("00123",B1:B2,0)', 1, LOOKUP_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_match(calc, args, sheet):
    mode = calc.scalar_value(args[2], sheet)
    if type(mode) not in (int, float) or mode != 0:
        raise FormulaError("#VALUE!", "Only exact MATCH mode 0 is supported")
    scope = calc.range_geometry(args[1], sheet)
    if scope[1] != scope[3] and scope[2] != scope[4]:
        raise FormulaError("#VALUE!", "MATCH requires a single row or column")
    found = calc.first_match(scope, calc.exact_lookup_key(calc.scalar_value(args[0], sheet)))
    if found is None:
        raise FormulaError("#N/A", "Lookup value was not found")
    return found[0] + 1


# ---------------------------------------------------------------------------
# Inspection (6 functions)
# ---------------------------------------------------------------------------

def _inspect_scalar(calc, name, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "Inspection requires a scalar")
    try:
        value = calc.deref_scalar(calc.evaluate(args[0], sheet), preserve_blank=True)
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        return name == "ISERROR" or (name == "ISNA" and error.code == "#N/A")
    if isinstance(value, list):
        raise FormulaError("#VALUE!", "Array inspection is unavailable")
    return {
        "ISBLANK": value is None,
        "ISNUMBER": type(value) in (int, float),
        "ISTEXT": type(value) is str,
        "ISLOGICAL": type(value) is bool,
        "ISERROR": False,
        "ISNA": False,
    }[name]


_INSPECT_RULES = (
    "One scalar; ranges/arrays unavailable. Blank/NULL differs from empty Text; Boolean is not Number. "
    "Ordinary errors make type predicates false; ISERROR recognizes ordinary spreadsheet errors and ISNA only #N/A. "
    "Cycles/resource failures propagate."
)

for _name, _formula, _result in (
    ("ISBLANK", "=ISBLANK(B1)", True),
    ("ISNUMBER", '=ISNUMBER("00123")', False),
    ("ISTEXT", '=ISTEXT("00123")', True),
    ("ISLOGICAL", "=ISLOGICAL(TRUE)", True),
    ("ISERROR", "=ISERROR(1/0)", True),
    ("ISNA", "=ISNA(XLOOKUP(7,B1,C1))", True),
):
    def _make_inspect(fn_name):
        def _handler(calc, args, sheet):
            return _inspect_scalar(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _name,
        min_args=1,
        max_args=1,
        signature=_name + "(value)",
        summary="Inspect a scalar type or ordinary error without coercion.",
        rules=_INSPECT_RULES,
        category="Inspection",
        example=(_formula, _result),
    )(_make_inspect(_name))
