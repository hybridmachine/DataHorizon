# SPDX-License-Identifier: GPL-3.0-only
"""Excel Engineering radix conversion, bitwise, error, and threshold functions (Phase 5, Worker 5C)."""

import math

from ..temporal import Temporal, to_serial
from .coercion import to_number
from .errors import FormulaError
from .registry import register_function

_CATEGORY = "Engineering"

_MAX_RADIX_CHARS = 10
_RADIX_META: dict[int, tuple[frozenset[str], int, str]] = {
    2: (frozenset("01"), 10, "b"),
    8: (frozenset("01234567"), 30, "o"),
    16: (frozenset("0123456789ABCDEFabcdef"), 40, "X"),
}

_BIT_MAX = (1 << 48) - 1  # 281_474_976_710_655 (2^48 - 1)
_SHIFT_MAX = 53


# ---------------------------------------------------------------------------
# Internal coercion & formatting helpers
# ---------------------------------------------------------------------------

def _eval_opt_scalar(calc, args, index, sheet):
    """Evaluate an optional scalar argument; returns (present, value)."""
    if index >= len(args) or args[index][0] == "missing":
        return False, None
    return True, calc.scalar_value(args[index], sheet)


def _eval_req_scalar(calc, args, index, sheet):
    """Evaluate a positional scalar argument, treating an omitted slot as blank (None)."""
    if args[index][0] == "missing":
        return None
    return calc.scalar_value(args[index], sheet)


def _strict_no_bool_number(value, name: str) -> float:
    """Coerce scalar to finite float while rejecting Booleans with #VALUE!."""
    if type(value) is bool:
        raise FormulaError("#VALUE!", f"{name} does not accept Boolean arguments")
    return to_number(value, allow_text=True)


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return 0.0 if value == 0 else float(value)


def _parse_radix(calc, value, base: int, name: str) -> int:
    """Parse a 10-character two's-complement BIN/OCT/HEX scalar into a signed Python int."""
    if type(value) is bool:
        raise FormulaError("#VALUE!", f"{name} does not accept Boolean arguments")
    if value is None:
        return 0
    if isinstance(value, Temporal):
        try:
            value = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", f"{name} requires a finite input")
        if value < 0 or value >= 10**_MAX_RADIX_CHARS:
            raise FormulaError("#NUM!", f"{name} input is out of range")
        truncated = math.trunc(value)
        if value != truncated:
            raise FormulaError("#NUM!", f"{name} input must not have a fractional part")
        text = str(truncated)
    elif type(value) is str:
        calc.text_work(value)
        text = value
    else:
        raise FormulaError("#VALUE!", f"{name} requires a scalar radix input")

    if not text:
        return 0
    if len(text) > _MAX_RADIX_CHARS:
        raise FormulaError("#NUM!", f"{name} input exceeds {_MAX_RADIX_CHARS} characters")

    valid_chars, total_bits, _ = _RADIX_META[base]
    if not all(ch in valid_chars for ch in text):
        raise FormulaError("#NUM!", f"{name} received an invalid base-{base} digit")

    raw_int = int(text, base)
    sign_threshold = 1 << (total_bits - 1)
    if raw_int >= sign_threshold:
        return raw_int - (1 << total_bits)
    return raw_int


def _parse_places(has_places: bool, places_raw, name: str) -> int | None:
    """Validate and truncate an optional places argument (rejecting Booleans/non-numeric)."""
    if not has_places:
        return None
    num = _strict_no_bool_number(places_raw, name)
    if num <= -1 or num >= _MAX_RADIX_CHARS + 1:
        # Preserve negative-places error check separately from >10 so negative numbers
        # can still reject negative places while ignoring valid places.
        return -1 if num < 0 else _MAX_RADIX_CHARS + 1
    return math.trunc(num)


def _format_radix(n: int, base: int, places: int | None, name: str) -> str:
    """Format a signed integer as a 10-char two's-complement BIN/OCT/HEX string."""
    _, total_bits, fmt_spec = _RADIX_META[base]
    sign_threshold = 1 << (total_bits - 1)
    min_val = -sign_threshold
    max_val = sign_threshold - 1
    if n < min_val or n > max_val:
        raise FormulaError("#NUM!", f"{name} value {n} is outside [{min_val}, {max_val}]")

    if n < 0:
        if places is not None and places < 0:
            raise FormulaError("#NUM!", f"{name} places cannot be negative")
        unsigned = n + (1 << total_bits)
        return format(unsigned, f"0{_MAX_RADIX_CHARS}{fmt_spec}")

    out = format(n, fmt_spec)
    if places is not None:
        if places <= 0 or places > _MAX_RADIX_CHARS or places < len(out):
            raise FormulaError("#NUM!", f"{name} places must be between {len(out)} and {_MAX_RADIX_CHARS}")
        out = out.zfill(places)
    return out


def _dec_to_radix(calc, args, sheet, base: int, name: str) -> str:
    """Shared implementation for DEC2BIN, DEC2OCT, and DEC2HEX."""
    raw_num = _eval_req_scalar(calc, args, 0, sheet)
    has_places, raw_places = _eval_opt_scalar(calc, args, 1, sheet)

    num = _strict_no_bool_number(raw_num, name)
    places = _parse_places(has_places, raw_places, name)

    _, total_bits, _ = _RADIX_META[base]
    sign_threshold = 1 << (total_bits - 1)
    min_val = -sign_threshold
    max_val = sign_threshold - 1
    if num <= min_val - 1 or num >= max_val + 1:
        raise FormulaError("#NUM!", f"{name} input is outside [{min_val}, {max_val}]")
    return _format_radix(math.trunc(num), base, places, name)


def _radix_to_radix(calc, args, sheet, src_base: int, dst_base: int, name: str) -> str:
    """Shared implementation for BIN2OCT, BIN2HEX, OCT2BIN, OCT2HEX, HEX2BIN, HEX2OCT."""
    raw_num = _eval_req_scalar(calc, args, 0, sheet)
    has_places, raw_places = _eval_opt_scalar(calc, args, 1, sheet)

    n = _parse_radix(calc, raw_num, src_base, name)
    places = _parse_places(has_places, raw_places, name)
    return _format_radix(n, dst_base, places, name)


def _bit_int(value, name: str) -> int:
    """Coerce scalar to an exact integer in [0, 2^48 - 1] (non-integer or out of range -> #NUM!)."""
    num = to_number(value, allow_text=True)
    if num < 0 or num > _BIT_MAX:
        raise FormulaError("#NUM!", f"{name} requires an integer between 0 and {_BIT_MAX}")
    truncated = math.trunc(num)
    if num != truncated:
        raise FormulaError("#NUM!", f"{name} requires integer arguments")
    return truncated


def _shift_int(value, name: str) -> int:
    """Coerce scalar to an exact integer shift amount in [-53, 53]."""
    num = to_number(value, allow_text=True)
    if abs(num) > _SHIFT_MAX:
        raise FormulaError("#NUM!", f"{name} shift_amount must be between -{_SHIFT_MAX} and {_SHIFT_MAX}")
    truncated = math.trunc(num)
    if num != truncated:
        raise FormulaError("#NUM!", f"{name} shift_amount must be an integer")
    return truncated


# ---------------------------------------------------------------------------
# Radix conversion functions (12 functions)
# ---------------------------------------------------------------------------

@register_function(
    "BIN2DEC",
    min_args=1,
    max_args=1,
    signature="BIN2DEC(number)",
    summary="Convert a signed 10-bit two's-complement binary number to decimal.",
    rules=(
        "Accepts up to 10 binary characters (bits '0'/'1'); the 10th bit is the sign bit (-512 to 511). "
        "Blank and empty string evaluate to 0. Invalid digits or >10 characters return #NUM!. "
        "Booleans and ranges return #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=('=BIN2DEC("1100100")', 100),
)
def fn_bin2dec(calc, args, sheet):
    raw = _eval_req_scalar(calc, args, 0, sheet)
    return _parse_radix(calc, raw, 2, "BIN2DEC")


@register_function(
    "BIN2OCT",
    min_args=1,
    max_args=2,
    signature="BIN2OCT(number[, places])",
    summary="Convert a signed 10-bit two's-complement binary number to octal.",
    rules=(
        "Accepts up to 10 binary characters (-512 to 511) and optional truncated places (1..10). "
        "Negative outputs are always 10 octal characters in two's-complement form (valid places ignored). "
        "For non-negative outputs, places < output length, <= 0, or > 10 returns #NUM!. "
        "Booleans return #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=('=BIN2OCT("1001", 3)', "011"),
)
def fn_bin2oct(calc, args, sheet):
    return _radix_to_radix(calc, args, sheet, 2, 8, "BIN2OCT")


@register_function(
    "BIN2HEX",
    min_args=1,
    max_args=2,
    signature="BIN2HEX(number[, places])",
    summary="Convert a signed 10-bit two's-complement binary number to uppercase hexadecimal.",
    rules=(
        "Accepts up to 10 binary characters (-512 to 511) and optional truncated places (1..10). "
        "Outputs uppercase hex digits (A-F). Negative outputs are always 10 hex characters in two's-complement "
        "form (valid places ignored). Booleans return #VALUE!; invalid digits or bounds return #NUM!."
    ),
    category=_CATEGORY,
    example=('=BIN2HEX("11111011", 4)', "00FB"),
)
def fn_bin2hex(calc, args, sheet):
    return _radix_to_radix(calc, args, sheet, 2, 16, "BIN2HEX")


@register_function(
    "OCT2DEC",
    min_args=1,
    max_args=1,
    signature="OCT2DEC(number)",
    summary="Convert a signed 10-character two's-complement octal number to decimal.",
    rules=(
        "Accepts up to 10 octal digits ('0'-'7'); 30-bit signed range (-536870912 to 536870911). "
        "Blank and empty string evaluate to 0. Invalid digits or >10 characters return #NUM!. "
        "Booleans and ranges return #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=('=OCT2DEC("54")', 44),
)
def fn_oct2dec(calc, args, sheet):
    raw = _eval_req_scalar(calc, args, 0, sheet)
    return _parse_radix(calc, raw, 8, "OCT2DEC")


@register_function(
    "OCT2BIN",
    min_args=1,
    max_args=2,
    signature="OCT2BIN(number[, places])",
    summary="Convert a signed octal number to 10-bit two's-complement binary.",
    rules=(
        "Accepts up to 10 octal characters whose signed value lies in [-512, 511] (else #NUM!), "
        "and optional truncated places (1..10). Negative outputs are always 10 binary characters "
        "(valid places ignored). Booleans return #VALUE!."
    ),
    category=_CATEGORY,
    example=('=OCT2BIN("3", 3)', "011"),
)
def fn_oct2bin(calc, args, sheet):
    return _radix_to_radix(calc, args, sheet, 8, 2, "OCT2BIN")


@register_function(
    "OCT2HEX",
    min_args=1,
    max_args=2,
    signature="OCT2HEX(number[, places])",
    summary="Convert a signed 10-character octal number to uppercase hexadecimal.",
    rules=(
        "Accepts up to 10 octal characters (-536870912 to 536870911) and optional truncated places (1..10). "
        "Outputs uppercase hex digits (A-F). Negative outputs are always 10 hex characters "
        "(valid places ignored). Booleans return #VALUE!; invalid digits or bounds return #NUM!."
    ),
    category=_CATEGORY,
    example=('=OCT2HEX("100", 4)', "0040"),
)
def fn_oct2hex(calc, args, sheet):
    return _radix_to_radix(calc, args, sheet, 8, 16, "OCT2HEX")


@register_function(
    "HEX2DEC",
    min_args=1,
    max_args=1,
    signature="HEX2DEC(number)",
    summary="Convert a signed 10-character two's-complement hexadecimal number to decimal.",
    rules=(
        "Accepts up to 10 case-insensitive hex digits ('0'-'9', 'A'-'F'); 40-bit signed range "
        "(-549755813888 to 549755813887). Blank and empty string evaluate to 0. "
        "Invalid digits or >10 characters return #NUM!. Booleans return #VALUE!."
    ),
    category=_CATEGORY,
    example=('=HEX2DEC("A5")', 165),
)
def fn_hex2dec(calc, args, sheet):
    raw = _eval_req_scalar(calc, args, 0, sheet)
    return _parse_radix(calc, raw, 16, "HEX2DEC")


@register_function(
    "HEX2BIN",
    min_args=1,
    max_args=2,
    signature="HEX2BIN(number[, places])",
    summary="Convert a signed hexadecimal number to 10-bit two's-complement binary.",
    rules=(
        "Accepts up to 10 case-insensitive hex characters whose signed value lies in [-512, 511] (else #NUM!), "
        "and optional truncated places (1..10). Negative outputs are always 10 binary characters "
        "(valid places ignored). Booleans return #VALUE!."
    ),
    category=_CATEGORY,
    example=('=HEX2BIN("F", 8)', "00001111"),
)
def fn_hex2bin(calc, args, sheet):
    return _radix_to_radix(calc, args, sheet, 16, 2, "HEX2BIN")


@register_function(
    "HEX2OCT",
    min_args=1,
    max_args=2,
    signature="HEX2OCT(number[, places])",
    summary="Convert a signed hexadecimal number to 10-character two's-complement octal.",
    rules=(
        "Accepts up to 10 case-insensitive hex characters whose signed value lies in [-536870912, 536870911] "
        "(else #NUM!), and optional truncated places (1..10). Negative outputs are always 10 octal characters "
        "(valid places ignored). Booleans return #VALUE!."
    ),
    category=_CATEGORY,
    example=('=HEX2OCT("F", 3)', "017"),
)
def fn_hex2oct(calc, args, sheet):
    return _radix_to_radix(calc, args, sheet, 16, 8, "HEX2OCT")


@register_function(
    "DEC2BIN",
    min_args=1,
    max_args=2,
    signature="DEC2BIN(number[, places])",
    summary="Convert a decimal number in [-512, 511] to signed 10-bit binary.",
    rules=(
        "Truncates number toward zero; valid range [-512, 511] (else #NUM!). "
        "Optional truncated places pads non-negative output with leading zeros (1..10, >= output length); "
        "ignored for negative outputs (always 10-bit two's-complement). Booleans and non-numeric text return #VALUE!."
    ),
    category=_CATEGORY,
    example=("=DEC2BIN(9, 4)", "1001"),
)
def fn_dec2bin(calc, args, sheet):
    return _dec_to_radix(calc, args, sheet, 2, "DEC2BIN")


@register_function(
    "DEC2OCT",
    min_args=1,
    max_args=2,
    signature="DEC2OCT(number[, places])",
    summary="Convert a decimal number in [-536870912, 536870911] to signed 10-character octal.",
    rules=(
        "Truncates number toward zero; valid range [-536870912, 536870911] (else #NUM!). "
        "Optional truncated places pads non-negative output with leading zeros (1..10, >= output length); "
        "ignored for negative outputs (always 10-char two's-complement). Booleans and non-numeric text return #VALUE!."
    ),
    category=_CATEGORY,
    example=("=DEC2OCT(58, 3)", "072"),
)
def fn_dec2oct(calc, args, sheet):
    return _dec_to_radix(calc, args, sheet, 8, "DEC2OCT")


@register_function(
    "DEC2HEX",
    min_args=1,
    max_args=2,
    signature="DEC2HEX(number[, places])",
    summary="Convert a decimal number in [-549755813888, 549755813887] to uppercase hexadecimal.",
    rules=(
        "Truncates number toward zero; valid range [-549755813888, 549755813887] (else #NUM!). "
        "Outputs uppercase hex digits (A-F). Optional truncated places pads non-negative output with leading zeros "
        "(1..10, >= output length); ignored for negative outputs (always 10-char two's-complement). "
        "Booleans and non-numeric text return #VALUE!."
    ),
    category=_CATEGORY,
    example=("=DEC2HEX(100, 4)", "0064"),
)
def fn_dec2hex(calc, args, sheet):
    return _dec_to_radix(calc, args, sheet, 16, "DEC2HEX")


# ---------------------------------------------------------------------------
# Bitwise functions (5 functions, all _xlfn.)
# ---------------------------------------------------------------------------

@register_function(
    "BITAND",
    min_args=2,
    max_args=2,
    signature="BITAND(number1, number2)",
    summary="Return the bitwise AND of two non-negative 48-bit integers.",
    rules=(
        "Two scalar numeric arguments that must be exact integers in [0, 2^48 - 1] (281474976710655). "
        "Non-integers or values outside [0, 2^48 - 1] return #NUM!. Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=BITAND(13, 25)", 9),
    xlfn="_xlfn.",
)
def fn_bitand(calc, args, sheet):
    raw1 = _eval_req_scalar(calc, args, 0, sheet)
    raw2 = _eval_req_scalar(calc, args, 1, sheet)
    return _bit_int(raw1, "BITAND") & _bit_int(raw2, "BITAND")


@register_function(
    "BITOR",
    min_args=2,
    max_args=2,
    signature="BITOR(number1, number2)",
    summary="Return the bitwise OR of two non-negative 48-bit integers.",
    rules=(
        "Two scalar numeric arguments that must be exact integers in [0, 2^48 - 1] (281474976710655). "
        "Non-integers or values outside [0, 2^48 - 1] return #NUM!. Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=BITOR(23, 10)", 31),
    xlfn="_xlfn.",
)
def fn_bitor(calc, args, sheet):
    raw1 = _eval_req_scalar(calc, args, 0, sheet)
    raw2 = _eval_req_scalar(calc, args, 1, sheet)
    return _bit_int(raw1, "BITOR") | _bit_int(raw2, "BITOR")


@register_function(
    "BITXOR",
    min_args=2,
    max_args=2,
    signature="BITXOR(number1, number2)",
    summary="Return the bitwise XOR of two non-negative 48-bit integers.",
    rules=(
        "Two scalar numeric arguments that must be exact integers in [0, 2^48 - 1] (281474976710655). "
        "Non-integers or values outside [0, 2^48 - 1] return #NUM!. Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=BITXOR(5, 3)", 6),
    xlfn="_xlfn.",
)
def fn_bitxor(calc, args, sheet):
    raw1 = _eval_req_scalar(calc, args, 0, sheet)
    raw2 = _eval_req_scalar(calc, args, 1, sheet)
    return _bit_int(raw1, "BITXOR") ^ _bit_int(raw2, "BITXOR")


@register_function(
    "BITLSHIFT",
    min_args=2,
    max_args=2,
    signature="BITLSHIFT(number, shift_amount)",
    summary="Return a non-negative 48-bit integer shifted left by shift_amount bits.",
    rules=(
        "number must be an integer in [0, 2^48 - 1]; shift_amount must be an integer in [-53, 53]. "
        "Negative shift_amount shifts right. Results > 2^48 - 1, non-integers, or out-of-range inputs return #NUM!."
    ),
    category=_CATEGORY,
    example=("=BITLSHIFT(4, 2)", 16),
    xlfn="_xlfn.",
)
def fn_bitlshift(calc, args, sheet):
    raw_num = _eval_req_scalar(calc, args, 0, sheet)
    raw_shift = _eval_req_scalar(calc, args, 1, sheet)
    n = _bit_int(raw_num, "BITLSHIFT")
    shift = _shift_int(raw_shift, "BITLSHIFT")
    if shift >= 0:
        result = n << shift
        if result > _BIT_MAX:
            raise FormulaError("#NUM!", f"BITLSHIFT result exceeds {_BIT_MAX}")
        return result
    return n >> (-shift)


@register_function(
    "BITRSHIFT",
    min_args=2,
    max_args=2,
    signature="BITRSHIFT(number, shift_amount)",
    summary="Return a non-negative 48-bit integer shifted right by shift_amount bits.",
    rules=(
        "number must be an integer in [0, 2^48 - 1]; shift_amount must be an integer in [-53, 53]. "
        "Negative shift_amount shifts left (overflow > 2^48 - 1 returns #NUM!). "
        "Non-integers or out-of-range inputs return #NUM!."
    ),
    category=_CATEGORY,
    example=("=BITRSHIFT(13, 2)", 3),
    xlfn="_xlfn.",
)
def fn_bitrshift(calc, args, sheet):
    raw_num = _eval_req_scalar(calc, args, 0, sheet)
    raw_shift = _eval_req_scalar(calc, args, 1, sheet)
    n = _bit_int(raw_num, "BITRSHIFT")
    shift = _shift_int(raw_shift, "BITRSHIFT")
    if shift >= 0:
        return n >> shift
    result = n << (-shift)
    if result > _BIT_MAX:
        raise FormulaError("#NUM!", f"BITRSHIFT result exceeds {_BIT_MAX}")
    return result


# ---------------------------------------------------------------------------
# Error functions (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "ERF",
    min_args=1,
    max_args=2,
    signature="ERF(lower_limit[, upper_limit])",
    summary="Return the Gauss error function integrated from 0 to lower_limit, or from lower_limit to upper_limit.",
    rules=(
        "1 or 2 scalar numeric arguments (negative limits accepted per modern Excel). "
        "With one argument returns erf(lower_limit); with two arguments returns erf(upper_limit) - erf(lower_limit). "
        "Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=ROUND(ERF(0.745), 4)", 0.7079),
)
def fn_erf(calc, args, sheet):
    raw_lower = _eval_req_scalar(calc, args, 0, sheet)
    has_upper, raw_upper = _eval_opt_scalar(calc, args, 1, sheet)
    lower = to_number(raw_lower, allow_text=True)
    if not has_upper:
        return _finite(math.erf(lower), "ERF")
    upper = to_number(raw_upper, allow_text=True)
    # Avoid catastrophic cancellation when both limits lie in the same tail.
    if lower >= 0.5 and upper >= 0.5:
        result = math.erfc(lower) - math.erfc(upper)
    elif lower <= -0.5 and upper <= -0.5:
        result = math.erfc(-upper) - math.erfc(-lower)
    else:
        result = math.erf(upper) - math.erf(lower)
    return _finite(result, "ERF")


@register_function(
    "ERF.PRECISE",
    min_args=1,
    max_args=1,
    signature="ERF.PRECISE(x)",
    summary="Return the Gauss error function integrated from 0 to x.",
    rules=(
        "One scalar numeric argument (positive, zero, or negative). "
        "Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=ROUND(ERF.PRECISE(0.745), 4)", 0.7079),
    xlfn="_xlfn.",
    ods_name="COM.MICROSOFT.ERF.PRECISE",
)
def fn_erf_precise(calc, args, sheet):
    raw_x = _eval_req_scalar(calc, args, 0, sheet)
    x = to_number(raw_x, allow_text=True)
    return _finite(math.erf(x), "ERF.PRECISE")


@register_function(
    "ERFC",
    min_args=1,
    max_args=1,
    signature="ERFC(x)",
    summary="Return the complementary Gauss error function integrated from x to infinity.",
    rules=(
        "One scalar numeric argument (positive, zero, or negative). "
        "Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=ROUND(ERFC(1), 4)", 0.1573),
)
def fn_erfc(calc, args, sheet):
    raw_x = _eval_req_scalar(calc, args, 0, sheet)
    x = to_number(raw_x, allow_text=True)
    return _finite(math.erfc(x), "ERFC")


@register_function(
    "ERFC.PRECISE",
    min_args=1,
    max_args=1,
    signature="ERFC.PRECISE(x)",
    summary="Return the complementary Gauss error function integrated from x to infinity.",
    rules=(
        "One scalar numeric argument (positive, zero, or negative). "
        "Non-numeric Text returns #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=ROUND(ERFC.PRECISE(1), 4)", 0.1573),
    xlfn="_xlfn.",
    ods_name="COM.MICROSOFT.ERFC.PRECISE",
)
def fn_erfc_precise(calc, args, sheet):
    raw_x = _eval_req_scalar(calc, args, 0, sheet)
    x = to_number(raw_x, allow_text=True)
    return _finite(math.erfc(x), "ERFC.PRECISE")


# ---------------------------------------------------------------------------
# Threshold / equality functions (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "DELTA",
    min_args=1,
    max_args=2,
    signature="DELTA(number1[, number2])",
    summary="Test whether two numbers are equal (Kronecker delta), returning 1 if equal and 0 otherwise.",
    rules=(
        "1 or 2 scalar numeric arguments; number2 defaults to 0. Blank coerces to 0 and numeric Text is parsed. "
        "Booleans, non-numeric Text, and ranges return #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=DELTA(5, 5)", 1),
)
def fn_delta(calc, args, sheet):
    raw1 = _eval_req_scalar(calc, args, 0, sheet)
    has2, raw2 = _eval_opt_scalar(calc, args, 1, sheet)
    n1 = _strict_no_bool_number(raw1, "DELTA")
    n2 = _strict_no_bool_number(raw2, "DELTA") if has2 else 0.0
    return 1 if n1 == n2 else 0


@register_function(
    "GESTEP",
    min_args=1,
    max_args=2,
    signature="GESTEP(number[, step])",
    summary="Test whether a number is greater than or equal to a threshold step, returning 1 or 0.",
    rules=(
        "1 or 2 scalar numeric arguments; step defaults to 0. Blank coerces to 0 and numeric Text is parsed. "
        "Booleans, non-numeric Text, and ranges return #VALUE!. Errors propagate."
    ),
    category=_CATEGORY,
    example=("=GESTEP(5, 4)", 1),
)
def fn_gestep(calc, args, sheet):
    raw_num = _eval_req_scalar(calc, args, 0, sheet)
    has_step, raw_step = _eval_opt_scalar(calc, args, 1, sheet)
    num = _strict_no_bool_number(raw_num, "GESTEP")
    step = _strict_no_bool_number(raw_step, "GESTEP") if has_step else 0.0
    return 1 if num >= step else 0
