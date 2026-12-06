# SPDX-License-Identifier: GPL-3.0-only
"""Excel Engineering complex-number worksheet functions (Phase 5, Worker 5D)."""

import cmath
import math
import re

from .coercion import bounded_text, to_number
from .errors import FormulaError
from .registry import register_function

_ENG_CATEGORY = "Engineering"
_NUM_PART = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_RE_REAL_ONLY = re.compile(rf"^[+-]?{_NUM_PART}\Z")
_RE_IMAG_ONLY = re.compile(rf"^([+-]?)({_NUM_PART})?([ij])\Z")
_RE_REAL_IMAG = re.compile(rf"^([+-]?{_NUM_PART})([+-])({_NUM_PART})?([ij])\Z")
_LN2 = math.log(2.0)

_COMPLEX_SCALAR_RULE = (
    "Accepts a finite real number, blank (0), or a complex text string in 'x+yi' or 'x+yj' form "
    "(preserving 'i' or 'j' suffix; no internal or surrounding spaces; lowercase 'i'/'j' only). "
    "Invalid complex text returns #NUM!; Booleans and ranges return #VALUE!. Errors propagate."
)


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _check_finite_real(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return _clean_zero(value)


def _check_finite_complex(z: complex, name: str) -> complex:
    if not (math.isfinite(z.real) and math.isfinite(z.imag)):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return complex(_clean_zero(z.real), _clean_zero(z.imag))


def _arg_real_number(calc, arg, sheet) -> float:
    value = calc.scalar_value(arg, sheet)
    if type(value) is bool:
        raise FormulaError("#VALUE!", "Complex engineering functions do not accept Boolean arguments")
    return to_number(value, allow_text=True)


def parse_complex(value, *, calc=None) -> tuple[complex, str | None]:
    """Parse an Excel complex number (numeric or 'a+bi'/'a+bj' text) into (complex, suffix).

    Returns suffix ``'i'``, ``'j'``, or ``None`` (for pure real values without an explicit suffix).
    """
    if isinstance(value, FormulaError):
        raise value
    if value is None:
        return 0j, None
    if type(value) is bool:
        raise FormulaError("#VALUE!", "Complex engineering functions do not accept Boolean arguments")
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite numeric value")
        return complex(_clean_zero(float(value)), 0.0), None
    if isinstance(value, str):
        if calc is not None:
            calc.text_work(value)
        if value == "":
            return 0j, None
        if len(value) > 512:
            raise FormulaError("#NUM!", "Invalid complex number format")
        if _RE_REAL_ONLY.match(value):
            real = float(value)
            if not math.isfinite(real):
                raise FormulaError("#NUM!", "Complex number exceeds the finite numeric range")
            return complex(_clean_zero(real), 0.0), None
        match = _RE_IMAG_ONLY.match(value)
        if match is not None:
            sign_text, coeff_text, suffix = match.groups()
            coeff = 1.0 if coeff_text is None else float(coeff_text)
            if sign_text == "-":
                coeff = -coeff
            if not math.isfinite(coeff):
                raise FormulaError("#NUM!", "Complex number exceeds the finite numeric range")
            return complex(0.0, _clean_zero(coeff)), suffix
        match = _RE_REAL_IMAG.match(value)
        if match is not None:
            real_text, sign_text, imag_text, suffix = match.groups()
            real = float(real_text)
            imag = 1.0 if imag_text is None else float(imag_text)
            if sign_text == "-":
                imag = -imag
            if not (math.isfinite(real) and math.isfinite(imag)):
                raise FormulaError("#NUM!", "Complex number exceeds the finite numeric range")
            return complex(_clean_zero(real), _clean_zero(imag)), suffix
        raise FormulaError("#NUM!", f"Invalid complex number: {value!r}")
    # Temporal or other scalar numeric type via to_number
    num = to_number(value, allow_text=False)
    return complex(_clean_zero(num), 0.0), None


def _fmt_part(value: float) -> str:
    value = _clean_zero(value)
    text = f"{value:.15g}"
    if text == "-0":
        return "0"
    return text


def format_complex(real: float, imag: float, suffix: str = "i") -> str:
    """Format (real, imag) using Excel's complex string rules, omitting zero parts."""
    if not (math.isfinite(real) and math.isfinite(imag)):
        raise FormulaError("#NUM!", "Complex result exceeds the finite numeric range")
    real = _clean_zero(real)
    imag = _clean_zero(imag)
    if real == 0.0 and imag == 0.0:
        return "0"
    if imag == 0.0:
        return bounded_text(_fmt_part(real))
    mag_str = _fmt_part(abs(imag))
    if real == 0.0:
        sign = "-" if imag < 0.0 else ""
        return bounded_text(f"{sign}{suffix}" if mag_str == "1" else f"{sign}{mag_str}{suffix}")
    re_str = _fmt_part(real)
    sign = "-" if imag < 0.0 else "+"
    im_str = suffix if mag_str == "1" else f"{mag_str}{suffix}"
    return bounded_text(f"{re_str}{sign}{im_str}")


def _arg_complex(calc, arg, sheet) -> tuple[complex, str | None]:
    return parse_complex(calc.scalar_value(arg, sheet), calc=calc)


def _merge_suffix(current: str | None, incoming: str | None) -> str | None:
    if incoming is None:
        return current
    if current is None:
        return incoming
    if current != incoming:
        raise FormulaError("#VALUE!", "Cannot combine complex numbers with different suffixes ('i' and 'j')")
    return current


# ---------------------------------------------------------------------------
# Construction and component extraction (5 functions)
# ---------------------------------------------------------------------------

@register_function(
    "COMPLEX",
    min_args=2,
    max_args=3,
    signature="COMPLEX(real_num, i_num, [suffix])",
    summary="Convert real and imaginary coefficients into a complex number string in 'x+yi' or 'x+yj' form.",
    rules=(
        "Two numeric coefficients and an optional suffix ('i' default, or 'j'). "
        "Booleans, non-numeric text, or any suffix other than lowercase 'i' or 'j' return #VALUE!. "
        "Zero components are omitted. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=("=COMPLEX(3,4)", "3+4i"),
)
def fn_complex(calc, args, sheet):
    real = _arg_real_number(calc, args[0], sheet)
    imag = _arg_real_number(calc, args[1], sheet)
    suffix = "i"
    if len(args) == 3 and args[2][0] != "missing":
        raw_suffix = calc.scalar_value(args[2], sheet)
        if type(raw_suffix) is not str or raw_suffix not in ("i", "j"):
            raise FormulaError("#VALUE!", "COMPLEX suffix must be 'i' or 'j'")
        suffix = raw_suffix
    return format_complex(real, imag, suffix)


@register_function(
    "IMREAL",
    min_args=1,
    max_args=1,
    signature="IMREAL(inumber)",
    summary="Return the real coefficient of a complex number.",
    rules=_COMPLEX_SCALAR_RULE,
    category=_ENG_CATEGORY,
    example=('=IMREAL("6-9i")', 6.0),
)
def fn_imreal(calc, args, sheet):
    z, _ = _arg_complex(calc, args[0], sheet)
    return _check_finite_real(z.real, "IMREAL")


@register_function(
    "IMAGINARY",
    min_args=1,
    max_args=1,
    signature="IMAGINARY(inumber)",
    summary="Return the imaginary coefficient of a complex number.",
    rules=_COMPLEX_SCALAR_RULE,
    category=_ENG_CATEGORY,
    example=('=IMAGINARY("3+4i")', 4.0),
)
def fn_imaginary(calc, args, sheet):
    z, _ = _arg_complex(calc, args[0], sheet)
    return _check_finite_real(z.imag, "IMAGINARY")


@register_function(
    "IMABS",
    min_args=1,
    max_args=1,
    signature="IMABS(inumber)",
    summary="Return the absolute value (modulus) of a complex number.",
    rules=_COMPLEX_SCALAR_RULE,
    category=_ENG_CATEGORY,
    example=('=IMABS("3+4i")', 5.0),
)
def fn_imabs(calc, args, sheet):
    z, _ = _arg_complex(calc, args[0], sheet)
    return _check_finite_real(math.hypot(z.real, z.imag), "IMABS")


@register_function(
    "IMARGUMENT",
    min_args=1,
    max_args=1,
    signature="IMARGUMENT(inumber)",
    summary="Return the argument theta (angle in radians, in (-pi, pi]) of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #DIV/0! when inumber is 0.",
    category=_ENG_CATEGORY,
    example=('=ROUND(IMARGUMENT("1+i"),6)', 0.785398),
)
def fn_imargument(calc, args, sheet):
    z, _ = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#DIV/0!", "IMARGUMENT(0) is undefined")
    return _check_finite_real(math.atan2(z.imag, z.real), "IMARGUMENT")


@register_function(
    "IMCONJUGATE",
    min_args=1,
    max_args=1,
    signature="IMCONJUGATE(inumber)",
    summary="Return the complex conjugate of a complex number.",
    rules=_COMPLEX_SCALAR_RULE,
    category=_ENG_CATEGORY,
    example=('=IMCONJUGATE("3+4i")', "3-4i"),
)
def fn_imconjugate(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    return format_complex(z.real, -z.imag, suffix or "i")


# ---------------------------------------------------------------------------
# Arithmetic operations (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "IMSUM",
    min_args=1,
    max_args=255,
    signature="IMSUM(inumber1, [inumber2], ...)",
    summary="Return the sum of two or more complex numbers (scalars or ranges).",
    rules=(
        "Accepts 1 to 255 complex scalar or range arguments; empty cells in ranges are ignored. "
        "Mixing 'i' and 'j' suffixes returns #VALUE!; invalid complex strings return #NUM!. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=('=IMSUM("3+4i","5-3i")', "8+i"),
)
def fn_imsum(calc, args, sheet):
    total_re = 0.0
    total_im = 0.0
    suffix = None
    for arg in args:
        if arg[0] == "missing":
            continue
        for value, referenced in calc.argument_values([arg], sheet):
            calc.check()
            if isinstance(value, FormulaError):
                raise value
            if value is None:
                if referenced:
                    continue
                continue
            z, suf = parse_complex(value, calc=calc)
            suffix = _merge_suffix(suffix, suf)
            total_re += z.real
            total_im += z.imag
            if not (math.isfinite(total_re) and math.isfinite(total_im)):
                raise FormulaError("#NUM!", "IMSUM result exceeds the finite numeric range")
    return format_complex(total_re, total_im, suffix or "i")


@register_function(
    "IMSUB",
    min_args=2,
    max_args=2,
    signature="IMSUB(inumber1, inumber2)",
    summary="Return the difference of two complex numbers.",
    rules=(
        "Two complex scalar arguments. Mixing 'i' and 'j' suffixes returns #VALUE!; "
        "invalid complex text returns #NUM!. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=('=IMSUB("13+4i","5+3i")', "8+i"),
)
def fn_imsub(calc, args, sheet):
    z1, suf1 = _arg_complex(calc, args[0], sheet)
    z2, suf2 = _arg_complex(calc, args[1], sheet)
    suffix = _merge_suffix(suf1, suf2)
    diff = _check_finite_complex(z1 - z2, "IMSUB")
    return format_complex(diff.real, diff.imag, suffix or "i")


@register_function(
    "IMPRODUCT",
    min_args=1,
    max_args=255,
    signature="IMPRODUCT(inumber1, [inumber2], ...)",
    summary="Return the product of 1 to 255 complex numbers (scalars or ranges).",
    rules=(
        "Accepts 1 to 255 complex scalar or range arguments; empty cells in ranges are ignored. "
        "Returns '0' if all referenced cells are empty. Mixing 'i' and 'j' suffixes returns #VALUE!; "
        "invalid complex text returns #NUM!. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=('=IMPRODUCT("1+2i","3+4i")', "-5+10i"),
)
def fn_improduct(calc, args, sheet):
    prod = 1.0 + 0.0j
    suffix = None
    count = 0
    for arg in args:
        if arg[0] == "missing":
            continue
        for value, referenced in calc.argument_values([arg], sheet):
            calc.check()
            if isinstance(value, FormulaError):
                raise value
            if value is None:
                if referenced:
                    continue
                z, suf = 0j, None
            else:
                z, suf = parse_complex(value, calc=calc)
            suffix = _merge_suffix(suffix, suf)
            prod *= z
            count += 1
            if not (math.isfinite(prod.real) and math.isfinite(prod.imag)):
                raise FormulaError("#NUM!", "IMPRODUCT result exceeds the finite numeric range")
    if count == 0:
        return "0"
    return format_complex(prod.real, prod.imag, suffix or "i")


@register_function(
    "IMDIV",
    min_args=2,
    max_args=2,
    signature="IMDIV(inumber1, inumber2)",
    summary="Return the quotient of two complex numbers.",
    rules=(
        "Two complex scalar arguments. Division by 0 returns #NUM!; mixing 'i' and 'j' suffixes returns #VALUE!; "
        "invalid complex text returns #NUM!. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=('=IMDIV("-238+240i","10+24i")', "5+12i"),
)
def fn_imdiv(calc, args, sheet):
    z1, suf1 = _arg_complex(calc, args[0], sheet)
    z2, suf2 = _arg_complex(calc, args[1], sheet)
    suffix = _merge_suffix(suf1, suf2)
    if z2.real == 0.0 and z2.imag == 0.0:
        raise FormulaError("#NUM!", "IMDIV division by zero")
    try:
        quot = _check_finite_complex(z1 / z2, "IMDIV")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMDIV result is undefined or overflows") from error
    return format_complex(quot.real, quot.imag, suffix or "i")


# ---------------------------------------------------------------------------
# Exponential, logarithmic, power, and root functions (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "IMEXP",
    min_args=1,
    max_args=1,
    signature="IMEXP(inumber)",
    summary="Return the exponential e^(x+yi) of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_ENG_CATEGORY,
    example=('=IMEXP("0")', "1"),
)
def fn_imexp(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        res = _check_finite_complex(cmath.exp(z), "IMEXP")
    except OverflowError as error:
        raise FormulaError("#NUM!", "IMEXP result exceeds the finite numeric range") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMLN",
    min_args=1,
    max_args=1,
    signature="IMLN(inumber)",
    summary="Return the principal natural logarithm of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! when inumber is 0.",
    category=_ENG_CATEGORY,
    example=('=IMLN("1")', "0"),
)
def fn_imln(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#NUM!", "IMLN(0) is undefined")
    try:
        res = _check_finite_complex(cmath.log(z), "IMLN")
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMLN domain or overflow error") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMLOG10",
    min_args=1,
    max_args=1,
    signature="IMLOG10(inumber)",
    summary="Return the base-10 logarithm of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! when inumber is 0.",
    category=_ENG_CATEGORY,
    example=('=IMLOG10("100")', "2"),
)
def fn_imlog10(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#NUM!", "IMLOG10(0) is undefined")
    try:
        res = _check_finite_complex(cmath.log10(z), "IMLOG10")
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMLOG10 domain or overflow error") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMLOG2",
    min_args=1,
    max_args=1,
    signature="IMLOG2(inumber)",
    summary="Return the base-2 logarithm of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! when inumber is 0.",
    category=_ENG_CATEGORY,
    example=('=IMLOG2("8")', "3"),
)
def fn_imlog2(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#NUM!", "IMLOG2(0) is undefined")
    try:
        res = _check_finite_complex(cmath.log(z) / _LN2, "IMLOG2")
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMLOG2 domain or overflow error") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMPOWER",
    min_args=2,
    max_args=2,
    signature="IMPOWER(inumber, number)",
    summary="Return a complex number raised to a real power.",
    rules=(
        "First argument is a complex number; second argument is a finite real exponent. "
        "0 raised to a non-positive power returns #NUM!. Booleans return #VALUE!. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=('=IMPOWER("2+3i",3)', "-46+9i"),
)
def fn_impower(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    n = _arg_real_number(calc, args[1], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        if n <= 0.0:
            raise FormulaError("#NUM!", "IMPOWER(0, n) is undefined for n <= 0")
        return "0"
    try:
        if n == math.trunc(n) and abs(n) <= 1024:
            res = z ** int(n)
        else:
            res = z ** n
        res = _check_finite_complex(res, "IMPOWER")
    except (ValueError, ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMPOWER result exceeds the finite numeric range") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMSQRT",
    min_args=1,
    max_args=1,
    signature="IMSQRT(inumber)",
    summary="Return the principal square root of a complex number.",
    rules=_COMPLEX_SCALAR_RULE,
    category=_ENG_CATEGORY,
    example=('=IMSQRT("3+4i")', "2+i"),
)
def fn_imsqrt(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    res = _check_finite_complex(cmath.sqrt(z), "IMSQRT")
    return format_complex(res.real, res.imag, suffix or "i")


# ---------------------------------------------------------------------------
# Circular trigonometric complex functions (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "IMSIN",
    min_args=1,
    max_args=1,
    signature="IMSIN(inumber)",
    summary="Return the sine of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_ENG_CATEGORY,
    example=('=IMSIN("0")', "0"),
)
def fn_imsin(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        res = _check_finite_complex(cmath.sin(z), "IMSIN")
    except OverflowError as error:
        raise FormulaError("#NUM!", "IMSIN result exceeds the finite numeric range") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMCOS",
    min_args=1,
    max_args=1,
    signature="IMCOS(inumber)",
    summary="Return the cosine of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_ENG_CATEGORY,
    example=('=IMCOS("0")', "1"),
)
def fn_imcos(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        res = _check_finite_complex(cmath.cos(z), "IMCOS")
    except OverflowError as error:
        raise FormulaError("#NUM!", "IMCOS result exceeds the finite numeric range") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMTAN",
    min_args=1,
    max_args=1,
    signature="IMTAN(inumber)",
    summary="Return the tangent of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Poles and overflow return #NUM!.",
    category=_ENG_CATEGORY,
    example=('=IMTAN("0")', "0"),
    xlfn="_xlfn.",
)
def fn_imtan(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        res = _check_finite_complex(cmath.tan(z), "IMTAN")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMTAN result is undefined or overflows") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMCOT",
    min_args=1,
    max_args=1,
    signature="IMCOT(inumber)",
    summary="Return the cotangent of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! at 0 or where sin(inumber) is 0.",
    category=_ENG_CATEGORY,
    example=('=ROUND(IMREAL(IMCOT("1")),4)', 0.6421),
    xlfn="_xlfn.",
)
def fn_imcot(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#NUM!", "IMCOT(0) is undefined")
    try:
        t = cmath.tan(z)
        if t == 0j:
            raise FormulaError("#NUM!", "IMCOT is undefined where tan(inumber) is 0")
        res = _check_finite_complex(1.0 / t, "IMCOT")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMCOT result is undefined or overflows") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMSEC",
    min_args=1,
    max_args=1,
    signature="IMSEC(inumber)",
    summary="Return the secant of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! where cos(inumber) is 0.",
    category=_ENG_CATEGORY,
    example=('=IMSEC("0")', "1"),
    xlfn="_xlfn.",
)
def fn_imsec(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        c = cmath.cos(z)
    except OverflowError:
        return "0"
    if c == 0j:
        raise FormulaError("#NUM!", "IMSEC is undefined where cos(inumber) is 0")
    try:
        res = _check_finite_complex(1.0 / c, "IMSEC")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMSEC result is undefined or overflows") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMCSC",
    min_args=1,
    max_args=1,
    signature="IMCSC(inumber)",
    summary="Return the cosecant of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! at 0 or where sin(inumber) is 0.",
    category=_ENG_CATEGORY,
    example=('=ROUND(IMREAL(IMCSC("1")),4)', 1.1884),
    xlfn="_xlfn.",
)
def fn_imcsc(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#NUM!", "IMCSC(0) is undefined")
    try:
        s = cmath.sin(z)
    except OverflowError:
        return "0"
    if s == 0j:
        raise FormulaError("#NUM!", "IMCSC is undefined where sin(inumber) is 0")
    try:
        res = _check_finite_complex(1.0 / s, "IMCSC")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMCSC result is undefined or overflows") from error
    return format_complex(res.real, res.imag, suffix or "i")


# ---------------------------------------------------------------------------
# Hyperbolic complex functions (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "IMSINH",
    min_args=1,
    max_args=1,
    signature="IMSINH(inumber)",
    summary="Return the hyperbolic sine of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_ENG_CATEGORY,
    example=('=IMSINH("0")', "0"),
    xlfn="_xlfn.",
)
def fn_imsinh(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        res = _check_finite_complex(cmath.sinh(z), "IMSINH")
    except OverflowError as error:
        raise FormulaError("#NUM!", "IMSINH result exceeds the finite numeric range") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMCOSH",
    min_args=1,
    max_args=1,
    signature="IMCOSH(inumber)",
    summary="Return the hyperbolic cosine of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_ENG_CATEGORY,
    example=('=IMCOSH("0")', "1"),
    xlfn="_xlfn.",
)
def fn_imcosh(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        res = _check_finite_complex(cmath.cosh(z), "IMCOSH")
    except OverflowError as error:
        raise FormulaError("#NUM!", "IMCOSH result exceeds the finite numeric range") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMSECH",
    min_args=1,
    max_args=1,
    signature="IMSECH(inumber)",
    summary="Return the hyperbolic secant of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! where cosh(inumber) is 0.",
    category=_ENG_CATEGORY,
    example=('=IMSECH("0")', "1"),
    xlfn="_xlfn.",
)
def fn_imsech(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    try:
        c = cmath.cosh(z)
    except OverflowError:
        return "0"
    if c == 0j:
        raise FormulaError("#NUM!", "IMSECH is undefined where cosh(inumber) is 0")
    try:
        res = _check_finite_complex(1.0 / c, "IMSECH")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMSECH result is undefined or overflows") from error
    return format_complex(res.real, res.imag, suffix or "i")


@register_function(
    "IMCSCH",
    min_args=1,
    max_args=1,
    signature="IMCSCH(inumber)",
    summary="Return the hyperbolic cosecant of a complex number.",
    rules=_COMPLEX_SCALAR_RULE + " Returns #NUM! at 0 or where sinh(inumber) is 0.",
    category=_ENG_CATEGORY,
    example=('=ROUND(IMREAL(IMCSCH("1")),4)', 0.8509),
    xlfn="_xlfn.",
)
def fn_imcsch(calc, args, sheet):
    z, suffix = _arg_complex(calc, args[0], sheet)
    if z.real == 0.0 and z.imag == 0.0:
        raise FormulaError("#NUM!", "IMCSCH(0) is undefined")
    try:
        s = cmath.sinh(z)
    except OverflowError:
        return "0"
    if s == 0j:
        raise FormulaError("#NUM!", "IMCSCH is undefined where sinh(inumber) is 0")
    try:
        res = _check_finite_complex(1.0 / s, "IMCSCH")
    except (ZeroDivisionError, OverflowError) as error:
        raise FormulaError("#NUM!", "IMCSCH result is undefined or overflows") from error
    return format_complex(res.real, res.imag, suffix or "i")
