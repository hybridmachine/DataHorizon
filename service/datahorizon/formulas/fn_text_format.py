# SPDX-License-Identifier: GPL-3.0-only
"""Excel text-formatting worksheet functions: TEXT, DOLLAR, and FIXED."""

from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import math

from ..format_codes import (
    FormatCodeError,
    FormatRangeError,
    FormatValueError,
    format_value,
    parse_format_code,
)
from .coercion import (
    MAX_TEXT_CHARACTERS,
    NUMBER_TEXT,
    bounded_text,
    scalar_text,
    to_bool,
    to_int_trunc,
    to_number,
)
from .errors import FormulaError
from .registry import register_function


def _round_half_up_decimal(number: float, decimals: int, name: str) -> tuple[Decimal, int]:
    """Round finite ``number`` to ``decimals`` places (may be negative) using half-away-from-zero."""
    if not math.isfinite(number):
        raise FormulaError("#NUM!", f"{name} requires a finite number")
    if decimals > MAX_TEXT_CHARACTERS:
        raise FormulaError("#LIMIT!", f"{name} decimals exceed 32,767 characters")
    if decimals < -310 or number == 0:
        return Decimal(0), max(0, decimals)
    prec = max(400, abs(decimals) + 60)
    try:
        with localcontext(Context(prec=prec)):
            rounded = Decimal(str(number)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
            if rounded == 0:
                rounded = Decimal(0)
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormulaError("#NUM!", f"{name} exceeded the numeric range") from error
    return rounded, max(0, decimals)


@register_function(
    "TEXT",
    min_args=2,
    max_args=2,
    signature="TEXT(value, format_text)",
    summary="Format a value as Text using an Excel number, date, time, or text format code.",
    rules=(
        "Two scalar arguments. Supports up to four semicolon-separated sections "
        "(positive;negative;zero;text), conditional brackets, color tokens, currency/locale tags, "
        "numeric/percentage/scientific/fraction placeholders, invariant English date/time tokens, "
        "elapsed time ([h]/[m]/[s]), and text @ placeholders. Numeric text coerces to number when "
        "a non-text format is used; non-numeric text passes through unless a text section applies. "
        "Invalid format codes and negative date/time serials return #VALUE!; serial 60 and non-finite "
        "numbers return #NUM!. Output is bounded to 32,767 characters and 64 KiB UTF-8."
    ),
    category="Text",
    example=[
        {"formula": '=TEXT(1234.567,"$#,##0.00")', "result": "$1,234.57"},
        {"formula": '=TEXT(DATE(2025,1,15),"yyyy-mm-dd")', "result": "2025-01-15"},
        {"formula": '=TEXT(0.285,"0.0%")', "result": "28.5%"},
    ],
)
def fn_text(calc, args, sheet):
    value = None if args[0][0] == "missing" else calc.scalar_value(args[0], sheet)
    fmt_raw = "" if args[1][0] == "missing" else calc.scalar_value(args[1], sheet)
    fmt_text = scalar_text(fmt_raw)
    calc.text_work(fmt_text)

    try:
        parsed = parse_format_code(fmt_text)
    except FormatCodeError as error:
        raise FormulaError("#VALUE!", str(error)) from error
    except FormatRangeError as error:
        raise FormulaError("#NUM!", str(error)) from error

    # In Excel TEXT(), numeric strings coerce to numbers for non-text formats.
    if type(value) is str and parsed.kind != "text" and fmt_text != "":
        stripped = value.strip()
        if NUMBER_TEXT.fullmatch(stripped):
            num = float(stripped)
            if not math.isfinite(num):
                raise FormulaError("#NUM!", "Numeric text exceeds the finite range")
            value = 0.0 if num == 0 else num

    try:
        result = format_value(value, fmt_text)
    except (FormatCodeError, FormatValueError) as error:
        raise FormulaError("#VALUE!", str(error)) from error
    except FormatRangeError as error:
        raise FormulaError("#NUM!", str(error)) from error

    calc.text_work(result.text)
    return bounded_text(result.text)


@register_function(
    "DOLLAR",
    min_args=1,
    max_args=2,
    signature="DOLLAR(number[, decimals])",
    summary="Format a number as invariant USD currency text with thousands separators.",
    rules=(
        "One or two scalar arguments. Uses invariant '$' currency symbol, ',' thousands grouping, "
        "and accounting parentheses for negative values (e.g. ($1,234.57)). Decimals defaults to 2 "
        "and truncates toward zero; negative decimals round to the left of the decimal point using "
        "half-away-from-zero rounding. Rounded zero formats without parentheses. Output is bounded "
        "to 32,767 characters and 64 KiB UTF-8."
    ),
    category="Text",
    example=[
        {"formula": "=DOLLAR(1234.567,2)", "result": "$1,234.57"},
        {"formula": "=DOLLAR(-1234.567,2)", "result": "($1,234.57)"},
        {"formula": "=DOLLAR(1234.567,-2)", "result": "$1,200"},
    ],
)
def fn_dollar(calc, args, sheet):
    number = 0.0 if args[0][0] == "missing" else to_number(calc.scalar_value(args[0], sheet), allow_text=True)
    if len(args) < 2 or args[1][0] == "missing":
        decimals = 2
    else:
        decimals = to_int_trunc(calc.scalar_value(args[1], sheet), allow_text=True)

    rounded, places = _round_half_up_decimal(number, decimals, "DOLLAR")
    abs_val = abs(rounded)
    digits = f"{abs_val:,.{places}f}" if places > 0 else f"{int(abs_val):,}"
    text = f"(${digits})" if rounded < 0 else f"${digits}"
    calc.text_work(text)
    return bounded_text(text)


@register_function(
    "FIXED",
    min_args=1,
    max_args=3,
    signature="FIXED(number[, decimals[, no_commas]])",
    summary="Format a number as fixed-decimal text with optional thousands separators.",
    rules=(
        "One to three scalar arguments. Rounds using half-away-from-zero to decimals places "
        "(defaults to 2; truncated toward zero; negative decimals round left of the decimal point). "
        "no_commas defaults to FALSE (includes ',' thousands grouping); TRUE omits commas. "
        "Rounded zero formats without a minus sign. Output is bounded to 32,767 characters and "
        "64 KiB UTF-8."
    ),
    category="Text",
    example=[
        {"formula": "=FIXED(1234.567,1)", "result": "1,234.6"},
        {"formula": "=FIXED(-1234.567,-1,TRUE)", "result": "-1230"},
        {"formula": "=FIXED(44.332)", "result": "44.33"},
    ],
)
def fn_fixed(calc, args, sheet):
    number = 0.0 if args[0][0] == "missing" else to_number(calc.scalar_value(args[0], sheet), allow_text=True)
    if len(args) < 2 or args[1][0] == "missing":
        decimals = 2
    else:
        decimals = to_int_trunc(calc.scalar_value(args[1], sheet), allow_text=True)
    if len(args) < 3 or args[2][0] == "missing":
        no_commas = False
    else:
        no_commas = to_bool(calc.scalar_value(args[2], sheet), allow_text=True)

    rounded, places = _round_half_up_decimal(number, decimals, "FIXED")
    abs_val = abs(rounded)
    sep = "" if no_commas else ","
    sign = "-" if rounded < 0 else ""
    digits = f"{abs_val:{sep}.{places}f}" if places > 0 else f"{int(abs_val):{sep}d}"
    text = sign + digits
    calc.text_work(text)
    return bounded_text(text)
