# SPDX-License-Identifier: GPL-3.0-only
"""Core Excel scalar math, rounding, combinatorics, base, Roman, and series functions."""

from decimal import Context, Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, localcontext
from fractions import Fraction
import math

from ..temporal import Temporal, to_serial
from .coercion import bounded_text, iter_numbers, numeric, scalar_text, to_int_trunc, to_number
from .errors import FormulaError
from .registry import register_function

_MAX_INT53 = 1 << 53  # 9007199254740992 (exclusive upper bound for GCD/LCM/BASE)
_BASE_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

# Conciseness tables for Excel ROMAN(number, form) forms 0..4.
_ROMAN_BASE: tuple[tuple[int, str], ...] = (
    (1000, "M"),
    (900, "CM"),
    (500, "D"),
    (400, "CD"),
    (100, "C"),
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
)
_ROMAN_FORM_EXTRAS: tuple[tuple[tuple[int, str], ...], ...] = (
    (),
    ((950, "LM"), (450, "LD"), (95, "VC"), (45, "VL")),
    ((990, "XM"), (490, "XD"), (99, "IC"), (49, "IL")),
    ((995, "VM"), (495, "VD")),
    ((999, "IM"), (499, "ID")),
)
_ROMAN_TABLES: tuple[tuple[tuple[int, str], ...], ...] = tuple(
    tuple(
        sorted(
            [item for lvl in range(form + 1) for item in (_ROMAN_BASE if lvl == 0 else _ROMAN_FORM_EXTRAS[lvl])],
            key=lambda pair: pair[0],
            reverse=True,
        )
    )
    for form in range(5)
)


# ---------------------------------------------------------------------------
# Internal numeric & rounding helpers
# ---------------------------------------------------------------------------

def _finite(value: float, message: str = "Non-finite numeric result") -> float:
    if isinstance(value, complex) or not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return 0.0 if value == 0 else float(value)


def _scalar_number(calc, node, sheet, *, default=None, allow_text=True) -> float:
    if node[0] == "missing":
        if default is not None:
            return float(default)
        return 0.0
    return to_number(calc.scalar_value(node, sheet), allow_text=allow_text)


def _frac(value: float) -> Fraction:
    return Fraction(str(value))


def _frac_to_float(value: Fraction, message: str = "Numeric result exceeds the finite range") -> float:
    try:
        return _finite(float(value), message)
    except OverflowError as error:
        raise FormulaError("#NUM!", message) from error


def _round_decimal(number: float, digits: int, rounding_mode, name: str) -> float:
    if not math.isfinite(number):
        raise FormulaError("#NUM!", f"{name} requires a finite number")
    if number == 0:
        return 0.0
    if digits >= 350:
        return 0.0 if number == 0 else float(number)
    if digits <= -310:
        if rounding_mode == ROUND_UP:
            raise FormulaError("#NUM!", f"{name} exceeded the finite numeric range")
        return 0.0
    try:
        with localcontext(Context(prec=700)):
            result = float(Decimal(str(number)).quantize(Decimal(1).scaleb(-digits), rounding=rounding_mode))
    except (InvalidOperation, OverflowError, ValueError) as error:
        raise FormulaError("#NUM!", f"{name} exceeded the numeric range") from error
    return _finite(result, f"{name} exceeded the finite range")


def _safe_comb(n: int, k: int) -> int:
    if n < 0 or k < 0 or n < k:
        raise FormulaError("#NUM!", "COMBIN requires 0 <= number_chosen <= number")
    if k == 0 or k == n:
        return 1
    k_eff = min(k, n - k)
    if k_eff == 1:
        return n
    # For k_eff > 520 and n >= 2*k_eff, C(n, k_eff) >= C(1042, 521) > 10^312 > binary64 max.
    if k_eff > 520:
        raise FormulaError("#NUM!", "COMBIN result exceeds the finite numeric range")
    if n > 10**155:
        raise FormulaError("#NUM!", "COMBIN result exceeds the finite numeric range")
    # Log-gamma precheck avoids constructing huge integers that will overflow float64.
    log_est = math.lgamma(n + 1) - math.lgamma(k_eff + 1) - math.lgamma(n - k_eff + 1)
    if log_est > 712.0:
        raise FormulaError("#NUM!", "COMBIN result exceeds the finite numeric range")
    return math.comb(n, k_eff)


# ---------------------------------------------------------------------------
# Upgraded ROUND / ROUNDUP / ROUNDDOWN (override=True)
# ---------------------------------------------------------------------------

def _round_family(calc, name, args, sheet):
    number = numeric(calc.scalar_value(args[0], sheet))
    raw_digits = numeric(calc.scalar_value(args[1], sheet))
    if not math.isfinite(number) or not math.isfinite(raw_digits):
        raise FormulaError("#NUM!", f"{name} requires finite numeric inputs")
    digits = math.trunc(raw_digits)
    rounding = {"ROUND": ROUND_HALF_UP, "ROUNDUP": ROUND_UP, "ROUNDDOWN": ROUND_DOWN}[name]
    return _round_decimal(float(number), digits, rounding, name)


for _rname, _rrule, _rresult in (
    ("ROUND", "Half away from zero.", 1.25),
    ("ROUNDUP", "Away from zero.", 1.26),
    ("ROUNDDOWN", "Toward zero.", 1.25),
):
    def _make_round(fn_name):
        def _handler(calc, args, sheet):
            return _round_family(calc, fn_name, args, sheet)
        return _handler

    register_function(
        _rname,
        min_args=2,
        max_args=2,
        signature=_rname + "(number, num_digits)",
        summary="Round a number in decimal notation.",
        rules=(
            _rrule
            + " Two scalar numeric arguments; fractional num_digits truncates toward zero across the full "
            "finite binary64 digit range. Uses the shortest decimal spelling of binary64 input. "
            "No implicit Text conversion. Nonfinite results fail."
        ),
        category="Numeric",
        example=("=" + _rname + "(1.254,2)", _rresult),
        override=True,
    )(_make_round(_rname))


# ---------------------------------------------------------------------------
# Ceiling & Floor family (7 functions)
# ---------------------------------------------------------------------------

@register_function(
    "CEILING",
    min_args=2,
    max_args=2,
    signature="CEILING(number, significance)",
    summary="Round a number up to the nearest multiple of significance.",
    rules=(
        "Two scalar numeric arguments. Returns 0 when number or significance is 0. "
        "Positive number with negative significance is #NUM!. Negative number with negative significance "
        "rounds away from zero; negative number with positive significance rounds toward zero."
    ),
    category="Numeric",
    example=("=CEILING(2.5,1)", 3),
    ods_name="COM.MICROSOFT.CEILING",
)
def fn_ceiling(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    sig = _scalar_number(calc, args[1], sheet)
    if number == 0 or sig == 0:
        return 0.0
    if number > 0 and sig < 0:
        raise FormulaError("#NUM!", "CEILING requires same sign when number is positive")
    f_num, f_sig = _frac(number), _frac(sig)
    return _frac_to_float(math.ceil(f_num / f_sig) * f_sig, "CEILING exceeded the finite numeric range")


@register_function(
    "CEILING.MATH",
    min_args=1,
    max_args=3,
    signature="CEILING.MATH(number[, significance[, mode]])",
    summary="Round a number up to the nearest integer or multiple of significance.",
    rules=(
        "1–3 scalar numeric arguments. Significance defaults to 1 and its sign is ignored. "
        "Returns 0 when number or significance is 0. Positive numbers round away from zero; "
        "negative numbers round toward zero when mode is 0 (default) and away from zero when mode is nonzero."
    ),
    category="Numeric",
    example=("=CEILING.MATH(-5.5,2,1)", -6),
    ods_name="COM.MICROSOFT.CEILING.MATH",
    xlfn="_xlfn.",
)
def fn_ceiling_math(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    sig = _scalar_number(calc, args[1], sheet, default=1.0) if len(args) >= 2 else 1.0
    mode = _scalar_number(calc, args[2], sheet, default=0.0) if len(args) >= 3 else 0.0
    if number == 0 or sig == 0:
        return 0.0
    f_num, f_sig = _frac(number), abs(_frac(sig))
    if number < 0 and mode != 0:
        q = math.floor(f_num / f_sig)
    else:
        q = math.ceil(f_num / f_sig)
    return _frac_to_float(q * f_sig, "CEILING.MATH exceeded the finite numeric range")


def _ceiling_precise_impl(calc, args, sheet, name):
    number = _scalar_number(calc, args[0], sheet)
    sig = _scalar_number(calc, args[1], sheet, default=1.0) if len(args) >= 2 else 1.0
    if number == 0 or sig == 0:
        return 0.0
    f_num, f_sig = _frac(number), abs(_frac(sig))
    return _frac_to_float(math.ceil(f_num / f_sig) * f_sig, f"{name} exceeded the finite numeric range")


@register_function(
    "CEILING.PRECISE",
    min_args=1,
    max_args=2,
    signature="CEILING.PRECISE(number[, significance])",
    summary="Round a number up toward +infinity to the nearest multiple of significance.",
    rules=(
        "1–2 scalar numeric arguments. Significance defaults to 1 and its sign is ignored. "
        "Always rounds toward +infinity regardless of the sign of number. Returns 0 when number or significance is 0."
    ),
    category="Numeric",
    example=("=CEILING.PRECISE(-4.3,2)", -4),
    ods_name="COM.MICROSOFT.CEILING.PRECISE",
    xlfn="_xlfn.",
)
def fn_ceiling_precise(calc, args, sheet):
    return _ceiling_precise_impl(calc, args, sheet, "CEILING.PRECISE")


@register_function(
    "ISO.CEILING",
    min_args=1,
    max_args=2,
    signature="ISO.CEILING(number[, significance])",
    summary="Round a number up toward +infinity to the nearest multiple of significance (ISO).",
    rules=(
        "1–2 scalar numeric arguments. Identical to CEILING.PRECISE: significance defaults to 1, "
        "its sign is ignored, and rounding always moves toward +infinity."
    ),
    category="Numeric",
    example=("=ISO.CEILING(4.3,2)", 6),
    ods_name="COM.MICROSOFT.ISO.CEILING",
)
def fn_iso_ceiling(calc, args, sheet):
    return _ceiling_precise_impl(calc, args, sheet, "ISO.CEILING")


@register_function(
    "FLOOR",
    min_args=2,
    max_args=2,
    signature="FLOOR(number, significance)",
    summary="Round a number down to the nearest multiple of significance.",
    rules=(
        "Two scalar numeric arguments. Returns 0 when number is 0; nonzero number with significance 0 is #DIV/0!. "
        "Positive number with negative significance is #NUM!. Negative number with negative significance "
        "rounds toward zero; negative number with positive significance rounds away from zero."
    ),
    category="Numeric",
    example=("=FLOOR(3.7,2)", 2),
    ods_name="COM.MICROSOFT.FLOOR",
)
def fn_floor(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    sig = _scalar_number(calc, args[1], sheet)
    if number == 0:
        return 0.0
    if sig == 0:
        raise FormulaError("#DIV/0!", "FLOOR significance cannot be zero")
    if number > 0 and sig < 0:
        raise FormulaError("#NUM!", "FLOOR requires same sign when number is positive")
    f_num, f_sig = _frac(number), _frac(sig)
    return _frac_to_float(math.floor(f_num / f_sig) * f_sig, "FLOOR exceeded the finite numeric range")


@register_function(
    "FLOOR.MATH",
    min_args=1,
    max_args=3,
    signature="FLOOR.MATH(number[, significance[, mode]])",
    summary="Round a number down to the nearest integer or multiple of significance.",
    rules=(
        "1–3 scalar numeric arguments. Significance defaults to 1 and its sign is ignored. "
        "Returns 0 when number or significance is 0. Positive numbers round toward zero; "
        "negative numbers round away from zero when mode is 0 (default) and toward zero when mode is nonzero."
    ),
    category="Numeric",
    example=("=FLOOR.MATH(-5.5,2,1)", -4),
    ods_name="COM.MICROSOFT.FLOOR.MATH",
    xlfn="_xlfn.",
)
def fn_floor_math(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    sig = _scalar_number(calc, args[1], sheet, default=1.0) if len(args) >= 2 else 1.0
    mode = _scalar_number(calc, args[2], sheet, default=0.0) if len(args) >= 3 else 0.0
    if number == 0 or sig == 0:
        return 0.0
    f_num, f_sig = _frac(number), abs(_frac(sig))
    if number < 0 and mode != 0:
        q = math.ceil(f_num / f_sig)
    else:
        q = math.floor(f_num / f_sig)
    return _frac_to_float(q * f_sig, "FLOOR.MATH exceeded the finite numeric range")


@register_function(
    "FLOOR.PRECISE",
    min_args=1,
    max_args=2,
    signature="FLOOR.PRECISE(number[, significance])",
    summary="Round a number down toward -infinity to the nearest multiple of significance.",
    rules=(
        "1–2 scalar numeric arguments. Significance defaults to 1 and its sign is ignored. "
        "Always rounds toward -infinity regardless of the sign of number. Returns 0 when number or significance is 0."
    ),
    category="Numeric",
    example=("=FLOOR.PRECISE(-3.2,-1)", -4),
    ods_name="COM.MICROSOFT.FLOOR.PRECISE",
    xlfn="_xlfn.",
)
def fn_floor_precise(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    sig = _scalar_number(calc, args[1], sheet, default=1.0) if len(args) >= 2 else 1.0
    if number == 0 or sig == 0:
        return 0.0
    f_num, f_sig = _frac(number), abs(_frac(sig))
    return _frac_to_float(math.floor(f_num / f_sig) * f_sig, "FLOOR.PRECISE exceeded the finite numeric range")


# ---------------------------------------------------------------------------
# Basic scalar rounding, integer & division functions (8 functions)
# ---------------------------------------------------------------------------

@register_function(
    "EVEN",
    min_args=1,
    max_args=1,
    signature="EVEN(number)",
    summary="Round a number away from zero to the nearest even integer.",
    rules="One scalar numeric argument. Returns 0 for 0; positive values round up and negative values round down to an even integer.",
    category="Numeric",
    example=("=EVEN(1.5)", 2),
)
def fn_even(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    if number == 0:
        return 0.0
    f_num = _frac(number)
    if f_num > 0:
        result = 2 * math.ceil(f_num / 2)
    else:
        result = -2 * math.ceil((-f_num) / 2)
    try:
        return _finite(float(result), "EVEN exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "EVEN exceeded the finite numeric range") from error


@register_function(
    "ODD",
    min_args=1,
    max_args=1,
    signature="ODD(number)",
    summary="Round a number away from zero to the nearest odd integer.",
    rules="One scalar numeric argument. Returns 1 for 0; positive values round up and negative values round down to an odd integer.",
    category="Numeric",
    example=("=ODD(1.5)", 3),
)
def fn_odd(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    if number == 0:
        return 1.0
    f_num = _frac(number)
    if f_num > 0:
        c = math.ceil(f_num)
        if c % 2 == 0:
            c += 1
        result = c
    else:
        c = math.ceil(-f_num)
        if c % 2 == 0:
            c += 1
        result = -c
    try:
        return _finite(float(result), "ODD exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "ODD exceeded the finite numeric range") from error


@register_function(
    "INT",
    min_args=1,
    max_args=1,
    signature="INT(number)",
    summary="Round a number down to the nearest integer.",
    rules="One scalar numeric argument. Rounds toward -infinity (INT(-2.3) is -3).",
    category="Numeric",
    example=("=INT(-2.3)", -3),
)
def fn_int(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    return _finite(float(math.floor(number)))


@register_function(
    "TRUNC",
    min_args=1,
    max_args=2,
    signature="TRUNC(number[, num_digits])",
    summary="Truncate a number toward zero to a specified number of decimal places.",
    rules=(
        "1–2 scalar numeric arguments. num_digits defaults to 0 and fractional num_digits truncates toward zero. "
        "Truncates toward zero (TRUNC(-2.3) is -2)."
    ),
    category="Numeric",
    example=("=TRUNC(-2.3)", -2),
)
def fn_trunc(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    if len(args) == 1 or args[1][0] == "missing":
        digits = 0
    else:
        digits = to_int_trunc(calc.scalar_value(args[1], sheet))
    return _round_decimal(number, digits, ROUND_DOWN, "TRUNC")


@register_function(
    "MOD",
    min_args=2,
    max_args=2,
    signature="MOD(number, divisor)",
    summary="Return the remainder after division with the sign of the divisor.",
    rules="Two scalar numeric arguments. Divisor 0 is #DIV/0!. Satisfies MOD(n, d) = n - d * INT(n / d).",
    category="Numeric",
    example=("=MOD(-3,2)", 1),
)
def fn_mod(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    divisor = _scalar_number(calc, args[1], sheet)
    if divisor == 0:
        raise FormulaError("#DIV/0!", "MOD divisor cannot be zero")
    if number == 0:
        return 0.0
    rem = _frac(number) % _frac(divisor)
    return _frac_to_float(rem, "MOD exceeded the finite numeric range")


@register_function(
    "MROUND",
    min_args=2,
    max_args=2,
    signature="MROUND(number, multiple)",
    summary="Round a number to the nearest multiple using half-away-from-zero rounding.",
    rules=(
        "Two scalar numeric arguments. Returns 0 when number or multiple is 0. "
        "Opposite signs produce #NUM!. Exact halfway ties round away from zero."
    ),
    category="Numeric",
    example=("=MROUND(10,3)", 9),
)
def fn_mround(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    multiple = _scalar_number(calc, args[1], sheet)
    if number == 0 or multiple == 0:
        return 0.0
    if (number > 0 and multiple < 0) or (number < 0 and multiple > 0):
        raise FormulaError("#NUM!", "MROUND requires number and multiple to have the same sign")
    f_num, f_mult = _frac(number), _frac(multiple)
    ratio = f_num / f_mult  # Strictly positive since signs match.
    rounded_q = (2 * ratio.numerator + ratio.denominator) // (2 * ratio.denominator)
    return _frac_to_float(rounded_q * f_mult, "MROUND exceeded the finite numeric range")


@register_function(
    "QUOTIENT",
    min_args=2,
    max_args=2,
    signature="QUOTIENT(numerator, denominator)",
    summary="Return the integer portion of a division, truncated toward zero.",
    rules="Two scalar numeric arguments. Denominator 0 is #DIV/0!. Truncates toward zero (QUOTIENT(-7, 2) is -3).",
    category="Numeric",
    example=("=QUOTIENT(-7,2)", -3),
)
def fn_quotient(calc, args, sheet):
    num = _scalar_number(calc, args[0], sheet)
    den = _scalar_number(calc, args[1], sheet)
    if den == 0:
        raise FormulaError("#DIV/0!", "QUOTIENT denominator cannot be zero")
    if num == 0:
        return 0.0
    q = math.trunc(_frac(num) / _frac(den))
    try:
        return _finite(float(q), "QUOTIENT exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "QUOTIENT exceeded the finite numeric range") from error


@register_function(
    "SIGN",
    min_args=1,
    max_args=1,
    signature="SIGN(number)",
    summary="Return the sign of a number: 1, 0, or -1.",
    rules="One scalar numeric argument. Returns 1 for positive, 0 for zero, and -1 for negative numbers.",
    category="Numeric",
    example=("=SIGN(-4.5)", -1),
)
def fn_sign(calc, args, sheet):
    number = _scalar_number(calc, args[0], sheet)
    if number > 0:
        return 1.0
    if number < 0:
        return -1.0
    return 0.0


# ---------------------------------------------------------------------------
# Exponentials, logarithms, roots, powers & constants (8 functions)
# ---------------------------------------------------------------------------

@register_function(
    "EXP",
    min_args=1,
    max_args=1,
    signature="EXP(number)",
    summary="Return e raised to the power of number.",
    rules="One scalar numeric argument. Overflow beyond binary64 produces #NUM!.",
    category="Numeric",
    example=("=EXP(0)", 1),
)
def fn_exp(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    try:
        return _finite(math.exp(x), "EXP exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "EXP exceeded the finite numeric range") from error


@register_function(
    "LN",
    min_args=1,
    max_args=1,
    signature="LN(number)",
    summary="Return the natural logarithm of a positive number.",
    rules="One scalar numeric argument. Numbers <= 0 produce #NUM!.",
    category="Numeric",
    example=("=LN(1)", 0),
)
def fn_ln(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    if x <= 0:
        raise FormulaError("#NUM!", "LN requires a positive number")
    return _finite(math.log(x))


@register_function(
    "LOG",
    min_args=1,
    max_args=2,
    signature="LOG(number[, base])",
    summary="Return the logarithm of a number to a specified base (default 10).",
    rules=(
        "1–2 scalar numeric arguments. Base defaults to 10 when omitted. "
        "number <= 0 or base <= 0 is #NUM!; base = 1 is #DIV/0!."
    ),
    category="Numeric",
    example=("=LOG(8,2)", 3),
)
def fn_log(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    base = _scalar_number(calc, args[1], sheet) if len(args) == 2 else 10.0
    if x <= 0 or base <= 0:
        raise FormulaError("#NUM!", "LOG requires positive number and base")
    if base == 1.0:
        raise FormulaError("#DIV/0!", "LOG base cannot be 1")
    if base == 10.0:
        return _finite(math.log10(x))
    if base == 2.0:
        return _finite(math.log2(x))
    return _finite(math.log(x) / math.log(base))


@register_function(
    "LOG10",
    min_args=1,
    max_args=1,
    signature="LOG10(number)",
    summary="Return the base-10 logarithm of a positive number.",
    rules="One scalar numeric argument. Numbers <= 0 produce #NUM!.",
    category="Numeric",
    example=("=LOG10(1000)", 3),
)
def fn_log10(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    if x <= 0:
        raise FormulaError("#NUM!", "LOG10 requires a positive number")
    return _finite(math.log10(x))


@register_function(
    "PI",
    min_args=0,
    max_args=0,
    signature="PI()",
    summary="Return the mathematical constant pi.",
    rules="No arguments. Returns binary64 pi (3.141592653589793).",
    category="Numeric",
    example=("=ROUND(PI(),5)", 3.14159),
)
def fn_pi(calc, args, sheet):
    return math.pi


@register_function(
    "POWER",
    min_args=2,
    max_args=2,
    signature="POWER(number, power)",
    summary="Return number raised to a power.",
    rules=(
        "Two scalar numeric arguments. POWER(0, 0) is #NUM!; POWER(0, negative) is #DIV/0!. "
        "Negative base with non-integer exponent or nonfinite result is #NUM!."
    ),
    category="Numeric",
    example=("=POWER(2,10)", 1024),
)
def fn_power(calc, args, sheet):
    base = _scalar_number(calc, args[0], sheet)
    exp = _scalar_number(calc, args[1], sheet)
    if base == 0:
        if exp == 0:
            raise FormulaError("#NUM!", "POWER(0, 0) is undefined")
        if exp < 0:
            raise FormulaError("#DIV/0!", "Zero raised to a negative power")
        return 0.0
    try:
        return _finite(math.pow(base, exp), "POWER exceeded the finite numeric range")
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", "POWER domain or range error") from error


@register_function(
    "SQRT",
    min_args=1,
    max_args=1,
    signature="SQRT(number)",
    summary="Return the nonnegative square root of a number.",
    rules="One scalar numeric argument. Negative inputs produce #NUM!.",
    category="Numeric",
    example=("=SQRT(16)", 4),
)
def fn_sqrt(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    if x < 0:
        raise FormulaError("#NUM!", "SQRT requires a nonnegative number")
    return _finite(math.sqrt(x))


@register_function(
    "SQRTPI",
    min_args=1,
    max_args=1,
    signature="SQRTPI(number)",
    summary="Return the square root of number multiplied by pi.",
    rules="One scalar numeric argument. Negative inputs produce #NUM!.",
    category="Numeric",
    example=("=ROUND(SQRTPI(2),5)", 2.50663),
)
def fn_sqrtpi(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    if x < 0:
        raise FormulaError("#NUM!", "SQRTPI requires a nonnegative number")
    if x < 5e307:
        return _finite(math.sqrt(x * math.pi))
    return _finite(math.sqrt(x) * math.sqrt(math.pi))


# ---------------------------------------------------------------------------
# Combinatorics, factorials, number theory & aggregates (8 functions)
# ---------------------------------------------------------------------------

@register_function(
    "COMBIN",
    min_args=2,
    max_args=2,
    signature="COMBIN(number, number_chosen)",
    summary="Return the number of combinations without repetition for a given number of items.",
    rules=(
        "Two scalar numeric arguments truncated toward zero. Requires number >= 0, number_chosen >= 0, "
        "and number >= number_chosen; otherwise #NUM!."
    ),
    category="Numeric",
    example=("=COMBIN(8,2)", 28),
)
def fn_combin(calc, args, sheet):
    raw_n = _scalar_number(calc, args[0], sheet)
    raw_k = _scalar_number(calc, args[1], sheet)
    if raw_n < 0 or raw_k < 0:
        raise FormulaError("#NUM!", "COMBIN requires nonnegative arguments")
    n, k = math.trunc(raw_n), math.trunc(raw_k)
    if n < k:
        raise FormulaError("#NUM!", "COMBIN requires number >= number_chosen")
    try:
        return _finite(float(_safe_comb(n, k)), "COMBIN exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "COMBIN exceeded the finite numeric range") from error


@register_function(
    "COMBINA",
    min_args=2,
    max_args=2,
    signature="COMBINA(number, number_chosen)",
    summary="Return the number of combinations with repetition for a given number of items.",
    rules=(
        "Two scalar numeric arguments truncated toward zero. Negative inputs produce #NUM!. "
        "COMBINA(0, 0) is 1; COMBINA(0, k > 0) is 0; otherwise COMBIN(number + number_chosen - 1, number_chosen)."
    ),
    category="Numeric",
    example=("=COMBINA(4,3)", 20),
    xlfn="_xlfn.",
)
def fn_combina(calc, args, sheet):
    raw_n = _scalar_number(calc, args[0], sheet)
    raw_k = _scalar_number(calc, args[1], sheet)
    if raw_n < 0 or raw_k < 0:
        raise FormulaError("#NUM!", "COMBINA requires nonnegative arguments")
    n, k = math.trunc(raw_n), math.trunc(raw_k)
    if n == 0:
        return 1.0 if k == 0 else 0.0
    try:
        return _finite(float(_safe_comb(n + k - 1, k)), "COMBINA exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "COMBINA exceeded the finite numeric range") from error


@register_function(
    "FACT",
    min_args=1,
    max_args=1,
    signature="FACT(number)",
    summary="Return the factorial of a nonnegative integer.",
    rules="One scalar numeric argument truncated toward zero. Supports 0 through 170; negative or > 170 is #NUM!.",
    category="Numeric",
    example=("=FACT(5)", 120),
)
def fn_fact(calc, args, sheet):
    raw = _scalar_number(calc, args[0], sheet)
    if raw < 0:
        raise FormulaError("#NUM!", "FACT requires a nonnegative number")
    n = math.trunc(raw)
    if n > 170:
        raise FormulaError("#NUM!", "FACT overflows above 170")
    return _finite(float(math.factorial(n)))


@register_function(
    "FACTDOUBLE",
    min_args=1,
    max_args=1,
    signature="FACTDOUBLE(number)",
    summary="Return the double factorial n!! of a number.",
    rules=(
        "One scalar numeric argument truncated toward zero. FACTDOUBLE(-1) and FACTDOUBLE(0) return 1. "
        "Inputs below -1 or results exceeding binary64 (n > 300) produce #NUM!."
    ),
    category="Numeric",
    example=("=FACTDOUBLE(6)", 48),
)
def fn_factdouble(calc, args, sheet):
    raw = _scalar_number(calc, args[0], sheet)
    if raw < -1:
        raise FormulaError("#NUM!", "FACTDOUBLE requires number >= -1")
    n = math.trunc(raw)
    if n <= 1:
        return 1.0
    if n > 300:
        raise FormulaError("#NUM!", "FACTDOUBLE overflows above 300")
    prod = 1
    for step, k in enumerate(range(n, 0, -2)):
        if step % 64 == 0:
            calc.check()
        prod *= k
    try:
        return _finite(float(prod), "FACTDOUBLE exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "FACTDOUBLE exceeded the finite numeric range") from error


@register_function(
    "GCD",
    min_args=1,
    max_args=255,
    signature="GCD(number1[, number2, …])",
    summary="Return the greatest common divisor of one or more nonnegative integers.",
    rules=(
        "1–255 numeric or range arguments. Values truncate toward zero. Negative values or values >= 2^53 "
        "produce #NUM!. Empty ranges return 0."
    ),
    category="Numeric",
    example=("=GCD(24,36)", 12),
    takes_refs=True,
    array_lifting=False,
)
def fn_gcd(calc, args, sheet):
    acc = 0
    filtered = [arg for arg in args if arg[0] != "missing"]
    for value in iter_numbers(calc, filtered, sheet):
        if value < 0 or value >= _MAX_INT53:
            raise FormulaError("#NUM!", "GCD requires integers in [0, 2^53 - 1]")
        acc = math.gcd(acc, math.trunc(value))
    return float(acc)


@register_function(
    "LCM",
    min_args=1,
    max_args=255,
    signature="LCM(number1[, number2, …])",
    summary="Return the least common multiple of one or more nonnegative integers.",
    rules=(
        "1–255 numeric or range arguments. Values truncate toward zero. Negative values, values >= 2^53, "
        "or results >= 2^53 produce #NUM!. Returns 0 if any input is 0 or no numbers are present."
    ),
    category="Numeric",
    example=("=LCM(24,36)", 72),
    takes_refs=True,
    array_lifting=False,
)
def fn_lcm(calc, args, sheet):
    filtered = [arg for arg in args if arg[0] != "missing"]
    has_missing = len(filtered) != len(args)
    values = []
    for value in iter_numbers(calc, filtered, sheet):
        if value < 0 or value >= _MAX_INT53:
            raise FormulaError("#NUM!", "LCM requires integers in [0, 2^53 - 1]")
        values.append(math.trunc(value))
    if not values or has_missing:
        return 0.0
    if any(v == 0 for v in values):
        return 0.0
    acc = 1
    for idx, v in enumerate(values):
        if idx % 64 == 0:
            calc.check()
        acc = math.lcm(acc, v)
        if acc >= _MAX_INT53:
            raise FormulaError("#NUM!", "LCM result exceeds 2^53 - 1")
    return float(acc)


@register_function(
    "MULTINOMIAL",
    min_args=1,
    max_args=255,
    signature="MULTINOMIAL(number1[, number2, …])",
    summary="Return the multinomial coefficient of a set of nonnegative integers.",
    rules=(
        "1–255 numeric or range arguments truncated toward zero. Negative inputs or nonfinite results produce #NUM!. "
        "Computes (n1 + … + nk)! / (n1! … nk!)."
    ),
    category="Numeric",
    example=("=MULTINOMIAL(2,3,4)", 1260),
    takes_refs=True,
    array_lifting=False,
)
def fn_multinomial(calc, args, sheet):
    filtered = [arg for arg in args if arg[0] != "missing"]
    counts = []
    for value in iter_numbers(calc, filtered, sheet):
        if value < 0:
            raise FormulaError("#NUM!", "MULTINOMIAL requires nonnegative integers")
        counts.append(math.trunc(value))
    running_sum = 0
    result = 1
    for idx, n in enumerate(counts):
        if idx % 64 == 0:
            calc.check()
        if n == 0:
            continue
        running_sum += n
        if running_sum == n:
            continue
        result *= _safe_comb(running_sum, n)
        if result.bit_length() > 1025:
            raise FormulaError("#NUM!", "MULTINOMIAL exceeded the finite numeric range")
    try:
        return _finite(float(result), "MULTINOMIAL exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "MULTINOMIAL exceeded the finite numeric range") from error


@register_function(
    "PRODUCT",
    min_args=1,
    max_args=255,
    signature="PRODUCT(number1[, number2, …])",
    summary="Multiply all numeric arguments and ranges.",
    rules=(
        "1–255 numeric or range arguments. Referenced blanks, Text, and Booleans are ignored; "
        "direct Booleans and numeric Text coerce. Returns 0 when no numeric inputs are present; errors propagate."
    ),
    category="Numeric",
    example=("=PRODUCT(2,3,4)", 24),
    takes_refs=True,
    array_lifting=False,
)
def fn_product(calc, args, sheet):
    filtered = [arg for arg in args if arg[0] != "missing"]
    has_missing = len(filtered) != len(args)
    prod = 1.0
    has_any = False
    overflow = False
    for value in iter_numbers(calc, filtered, sheet):
        has_any = True
        if not overflow:
            prod *= value
            if not math.isfinite(prod):
                overflow = True
    if overflow:
        raise FormulaError("#NUM!", "PRODUCT exceeded the finite numeric range")
    if not has_any or has_missing:
        return 0.0
    return _finite(prod)


# ---------------------------------------------------------------------------
# Random volatile functions (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "RAND",
    min_args=0,
    max_args=0,
    signature="RAND()",
    summary="Return a uniformly distributed random number in [0, 1).",
    rules="No arguments. Volatile: recalculates on every snapshot using the calculator's random generator.",
    category="Numeric",
    example=("=AND(RAND()>=0,RAND()<1)", True),
    volatile=True,
)
def fn_rand(calc, args, sheet):
    return float(calc.rng.random())


@register_function(
    "RANDBETWEEN",
    min_args=2,
    max_args=2,
    signature="RANDBETWEEN(bottom, top)",
    summary="Return a random integer between bottom and top, inclusive.",
    rules=(
        "Two scalar numeric arguments. Volatile. Fractional bottom rounds up and fractional top rounds down; "
        "if bottom > top (or no integer lies between them), returns #NUM!."
    ),
    category="Numeric",
    example=("=AND(RANDBETWEEN(1,10)>=1,RANDBETWEEN(1,10)<=10)", True),
    volatile=True,
)
def fn_randbetween(calc, args, sheet):
    bottom = _scalar_number(calc, args[0], sheet)
    top = _scalar_number(calc, args[1], sheet)
    if bottom > top:
        raise FormulaError("#NUM!", "RANDBETWEEN requires bottom <= top")
    lo = math.ceil(bottom)
    hi = math.floor(top)
    if lo > hi:
        raise FormulaError("#NUM!", "No integer exists between bottom and top")
    try:
        return _finite(float(calc.rng.randint(lo, hi)), "RANDBETWEEN exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "RANDBETWEEN exceeded the finite numeric range") from error


# ---------------------------------------------------------------------------
# Roman numerals, base conversion & power series (5 functions)
# ---------------------------------------------------------------------------

@register_function(
    "ROMAN",
    min_args=1,
    max_args=2,
    signature="ROMAN(number[, form])",
    summary="Convert an Arabic integer (0–3999) to a Roman numeral as text.",
    rules=(
        "1–2 scalar arguments. number truncates toward zero and must be 0–3999 (0 returns \"\"); "
        "outside range is #VALUE!. form supports 0–4 (classic to simplified), TRUE -> 0, FALSE -> 4."
    ),
    category="Numeric",
    example=("=ROMAN(499,0)", "CDXCIX"),
)
def fn_roman(calc, args, sheet):
    raw_num = _scalar_number(calc, args[0], sheet)
    if raw_num < 0 or raw_num >= 4000:
        raise FormulaError("#VALUE!", "ROMAN number must be between 0 and 3999")
    n = math.trunc(raw_num)
    if n < 0 or n > 3999:
        raise FormulaError("#VALUE!", "ROMAN number must be between 0 and 3999")
    if len(args) == 1 or args[1][0] == "missing":
        form = 0
    else:
        raw_form = calc.scalar_value(args[1], sheet)
        if type(raw_form) is bool:
            form = 0 if raw_form else 4
        else:
            fnum = to_number(raw_form)
            if fnum < 0 or fnum >= 5:
                raise FormulaError("#VALUE!", "ROMAN form must be 0 through 4 or Boolean")
            form = math.trunc(fnum)
            if not 0 <= form <= 4:
                raise FormulaError("#VALUE!", "ROMAN form must be 0 through 4 or Boolean")
    if n == 0:
        return ""
    out = []
    rem = n
    for value, symbol in _ROMAN_TABLES[form]:
        if rem >= value:
            count, rem = divmod(rem, value)
            out.append(symbol * count)
            if rem == 0:
                break
    return bounded_text("".join(out))


@register_function(
    "ARABIC",
    min_args=1,
    max_args=1,
    signature="ARABIC(text)",
    summary="Convert a Roman numeral string to an Arabic integer.",
    rules=(
        "One scalar text argument up to 255 characters. Case-insensitive, ignores spaces, "
        "accepts an optional leading '-' sign, and returns 0 for empty or whitespace text. "
        "Invalid characters or syntax produce #VALUE!."
    ),
    category="Numeric",
    example=('=ARABIC("MCMXII")', 1912),
    xlfn="_xlfn.",
)
def fn_arabic(calc, args, sheet):
    raw = calc.scalar_value(args[0], sheet)
    if raw is None:
        return 0.0
    if type(raw) is not str:
        raise FormulaError("#VALUE!", "ARABIC requires a text argument")
    calc.text_work(raw)
    if len(raw) > 255:
        raise FormulaError("#VALUE!", "ARABIC text exceeds 255 characters")
    cleaned = raw.replace(" ", "").upper()
    if not cleaned:
        return 0.0
    sign = 1
    if cleaned[0] == "-":
        sign = -1
        cleaned = cleaned[1:]
        if not cleaned:
            raise FormulaError("#VALUE!", "Invalid Roman numeral")
    total = 0
    max_val = 0
    for idx, ch in enumerate(reversed(cleaned)):
        if idx % 64 == 0:
            calc.check()
        val = _ROMAN_VALUES.get(ch)
        if val is None:
            raise FormulaError("#VALUE!", f"Invalid Roman numeral character: {ch!r}")
        if val < max_val:
            total -= val
        else:
            total += val
            max_val = val
    return _finite(float(sign * total))


@register_function(
    "BASE",
    min_args=2,
    max_args=3,
    signature="BASE(number, radix[, min_length])",
    summary="Convert a nonnegative integer into a text representation in the given radix (2–36).",
    rules=(
        "2–3 scalar numeric arguments truncated toward zero. number must be in [0, 2^53 - 1], "
        "radix in 2–36, and optional min_length in 0–255; out-of-range values produce #NUM!."
    ),
    category="Numeric",
    example=("=BASE(255,16)", "FF"),
    xlfn="_xlfn.",
)
def fn_base(calc, args, sheet):
    raw_num = _scalar_number(calc, args[0], sheet)
    if raw_num < 0 or raw_num >= _MAX_INT53:
        raise FormulaError("#NUM!", "BASE number must be in [0, 2^53 - 1]")
    n = math.trunc(raw_num)
    radix = to_int_trunc(calc.scalar_value(args[1], sheet), minimum=2, maximum=36)
    if len(args) == 2 or args[2][0] == "missing":
        min_len = 0
    else:
        raw_min = _scalar_number(calc, args[2], sheet)
        if raw_min < 0:
            raise FormulaError("#NUM!", "BASE min_length must be between 0 and 255")
        min_len = math.trunc(raw_min)
        if min_len > 255:
            raise FormulaError("#NUM!", "BASE min_length must be between 0 and 255")
    if n == 0:
        digits = "0"
    else:
        chars = []
        rem = n
        while rem > 0:
            rem, digit = divmod(rem, radix)
            chars.append(_BASE_DIGITS[digit])
        digits = "".join(reversed(chars))
    if min_len > len(digits):
        digits = digits.rjust(min_len, "0")
    return bounded_text(digits)


@register_function(
    "DECIMAL",
    min_args=2,
    max_args=2,
    signature="DECIMAL(text, radix)",
    summary="Convert a text representation of a number in a given radix (2–36) to base 10.",
    rules=(
        "Two scalar arguments. radix truncates toward zero and must be 2–36 (#NUM! otherwise). "
        "text may be up to 255 characters (#VALUE! if longer or Boolean); leading/trailing spaces are ignored, "
        "empty text returns 0, and invalid radix digits produce #NUM!."
    ),
    category="Numeric",
    example=('=DECIMAL("FF",16)', 255),
    xlfn="_xlfn.",
)
def fn_decimal(calc, args, sheet):
    raw = calc.scalar_value(args[0], sheet)
    radix = to_int_trunc(calc.scalar_value(args[1], sheet), minimum=2, maximum=36)
    if raw is None:
        return 0.0
    if type(raw) is bool:
        raise FormulaError("#VALUE!", "DECIMAL text cannot be Boolean")
    if type(raw) is str:
        text = raw
    else:
        text = scalar_text(raw)
    calc.text_work(text)
    if len(text) > 255:
        raise FormulaError("#VALUE!", "DECIMAL text exceeds 255 characters")
    cleaned = text.strip().upper()
    if not cleaned:
        return 0.0
    valid = _BASE_DIGITS[:radix]
    for idx, ch in enumerate(cleaned):
        if idx % 64 == 0:
            calc.check()
        if ch not in valid:
            raise FormulaError("#NUM!", f"Invalid digit {ch!r} for radix {radix}")
    try:
        return _finite(float(int(cleaned, radix)), "DECIMAL exceeded the finite numeric range")
    except OverflowError as error:
        raise FormulaError("#NUM!", "DECIMAL exceeded the finite numeric range") from error


@register_function(
    "SERIESSUM",
    min_args=4,
    max_args=4,
    signature="SERIESSUM(x, n, m, coefficients)",
    summary="Return the sum of a power series sum(a_i * x^(n + i*m)).",
    rules=(
        "Three scalar numeric arguments (x, n, m) and a coefficient scalar or range. "
        "Blank cells in coefficients act as 0 while advancing index i; text or Boolean cells produce #VALUE!. "
        "0^0 evaluates as 1 in power-series terms; negative exponents on 0 produce #DIV/0!."
    ),
    category="Numeric",
    example={
        "formula": "=SERIESSUM(2,0,1,B1:B3)",
        "result": 17,
        "inputs": [
            {"row": 1, "col": 2, "source": "1"},
            {"row": 2, "col": 2, "source": "2"},
            {"row": 3, "col": 2, "source": "3"},
        ],
    },
    takes_refs=True,
    array_lifting=False,
)
def fn_seriessum(calc, args, sheet):
    x = _scalar_number(calc, args[0], sheet)
    n = _scalar_number(calc, args[1], sheet)
    m = _scalar_number(calc, args[2], sheet)
    total = 0.0
    idx = 0
    for value, referenced in calc.argument_values([args[3]], sheet, empty=True):
        calc.check()
        if isinstance(value, FormulaError):
            raise value
        if value is None:
            coeff = 0.0
        elif isinstance(value, Temporal):
            try:
                coeff = _finite(float(to_serial(value)))
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", str(error)) from error
        elif type(value) in (int, float):
            coeff = _finite(float(value))
        elif referenced:
            raise FormulaError("#VALUE!", "SERIESSUM coefficients must be numeric")
        else:
            coeff = to_number(value, allow_text=True)

        exp = n + idx * m
        idx += 1
        if not math.isfinite(exp):
            raise FormulaError("#NUM!", "SERIESSUM exponent exceeded the finite range")
        if x == 0.0:
            if exp < 0:
                raise FormulaError("#DIV/0!", "SERIESSUM zero raised to a negative power")
            power = 1.0 if exp == 0.0 else 0.0
        else:
            try:
                power = math.pow(x, exp)
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", "SERIESSUM power domain or range error") from error
        term = coeff * power
        if not math.isfinite(term):
            raise FormulaError("#NUM!", "SERIESSUM term exceeded the finite range")
        total += term
        if not math.isfinite(total):
            raise FormulaError("#NUM!", "SERIESSUM total exceeded the finite range")
    return _finite(total)
