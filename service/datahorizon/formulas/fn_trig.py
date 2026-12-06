# SPDX-License-Identifier: GPL-3.0-only
"""Excel trigonometric and hyperbolic worksheet functions (Phase 1, Worker 1B)."""

import math

from .coercion import to_number
from .errors import FormulaError
from .registry import register_function

_TRIG_CATEGORY = "Math and trigonometry"
_SCALAR_RULE = (
    "One scalar numeric argument; blank coerces to 0, Boolean to 0/1, Temporal to serial, "
    "and finite numeric Text is parsed. Non-numeric Text and ranges return #VALUE!. Errors propagate."
)


def _arg_number(calc, arg, sheet) -> float:
    return to_number(calc.scalar_value(arg, sheet), allow_text=True)


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", f"{name} result exceeds the finite numeric range")
    return 0.0 if value == 0 else float(value)


# ---------------------------------------------------------------------------
# Angle conversion (2 functions)
# ---------------------------------------------------------------------------

@register_function(
    "DEGREES",
    min_args=1,
    max_args=1,
    signature="DEGREES(angle)",
    summary="Convert an angle from radians to degrees.",
    rules=_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=DEGREES(0)", 0.0),
)
def fn_degrees(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    try:
        return _finite(math.degrees(x), "DEGREES")
    except OverflowError as error:
        raise FormulaError("#NUM!", "DEGREES result exceeds the finite numeric range") from error


@register_function(
    "RADIANS",
    min_args=1,
    max_args=1,
    signature="RADIANS(angle)",
    summary="Convert an angle from degrees to radians.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=RADIANS(0)", 0.0),
)
def fn_radians(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    try:
        return _finite(math.radians(x), "RADIANS")
    except OverflowError as error:
        raise FormulaError("#NUM!", "RADIANS result exceeds the finite numeric range") from error


# ---------------------------------------------------------------------------
# Circular trigonometric functions (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "SIN",
    min_args=1,
    max_args=1,
    signature="SIN(number)",
    summary="Return the sine of an angle in radians.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=SIN(0)", 0.0),
)
def fn_sin(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _finite(math.sin(x), "SIN")


@register_function(
    "COS",
    min_args=1,
    max_args=1,
    signature="COS(number)",
    summary="Return the cosine of an angle in radians.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=COS(0)", 1.0),
)
def fn_cos(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _finite(math.cos(x), "COS")


@register_function(
    "TAN",
    min_args=1,
    max_args=1,
    signature="TAN(number)",
    summary="Return the tangent of an angle in radians.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=TAN(0)", 0.0),
)
def fn_tan(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _finite(math.tan(x), "TAN")


@register_function(
    "COT",
    min_args=1,
    max_args=1,
    signature="COT(number)",
    summary="Return the cotangent of an angle in radians.",
    rules=_SCALAR_RULE + " Returns #DIV/0! at 0 (or where SIN(number) is 0) and #NUM! on overflow.",
    category=_TRIG_CATEGORY,
    example=("=ROUND(COT(1),4)", 0.6421),
    xlfn="_xlfn.",
)
def fn_cot(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x == 0.0:
        raise FormulaError("#DIV/0!", "COT(0) is undefined")
    sine = math.sin(x)
    if sine == 0.0:
        raise FormulaError("#DIV/0!", "COT is undefined where SIN(number) is 0")
    try:
        return _finite(math.cos(x) / sine, "COT")
    except OverflowError as error:
        raise FormulaError("#NUM!", "COT result exceeds the finite numeric range") from error


@register_function(
    "CSC",
    min_args=1,
    max_args=1,
    signature="CSC(number)",
    summary="Return the cosecant of an angle in radians.",
    rules=_SCALAR_RULE + " Returns #DIV/0! at 0 (or where SIN(number) is 0) and #NUM! on overflow.",
    category=_TRIG_CATEGORY,
    example=("=ROUND(CSC(1),4)", 1.1884),
    xlfn="_xlfn.",
)
def fn_csc(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x == 0.0:
        raise FormulaError("#DIV/0!", "CSC(0) is undefined")
    sine = math.sin(x)
    if sine == 0.0:
        raise FormulaError("#DIV/0!", "CSC is undefined where SIN(number) is 0")
    try:
        return _finite(1.0 / sine, "CSC")
    except OverflowError as error:
        raise FormulaError("#NUM!", "CSC result exceeds the finite numeric range") from error


@register_function(
    "SEC",
    min_args=1,
    max_args=1,
    signature="SEC(number)",
    summary="Return the secant of an angle in radians.",
    rules=_SCALAR_RULE + " Returns #DIV/0! where COS(number) is 0 and #NUM! on overflow.",
    category=_TRIG_CATEGORY,
    example=("=SEC(0)", 1.0),
    xlfn="_xlfn.",
)
def fn_sec(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    cosine = math.cos(x)
    if cosine == 0.0:
        raise FormulaError("#DIV/0!", "SEC is undefined where COS(number) is 0")
    try:
        return _finite(1.0 / cosine, "SEC")
    except OverflowError as error:
        raise FormulaError("#NUM!", "SEC result exceeds the finite numeric range") from error


# ---------------------------------------------------------------------------
# Inverse circular trigonometric functions (5 functions)
# ---------------------------------------------------------------------------

@register_function(
    "ASIN",
    min_args=1,
    max_args=1,
    signature="ASIN(number)",
    summary="Return the arcsine of a number in radians, in [-pi/2, pi/2].",
    rules=_SCALAR_RULE + " Input must be in [-1, 1]; values outside [-1, 1] return #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=ASIN(0)", 0.0),
)
def fn_asin(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x < -1.0 or x > 1.0:
        raise FormulaError("#NUM!", "ASIN requires a number between -1 and 1")
    return _finite(math.asin(x), "ASIN")


@register_function(
    "ACOS",
    min_args=1,
    max_args=1,
    signature="ACOS(number)",
    summary="Return the arccosine of a number in radians, in [0, pi].",
    rules=_SCALAR_RULE + " Input must be in [-1, 1]; values outside [-1, 1] return #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=ACOS(1)", 0.0),
)
def fn_acos(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x < -1.0 or x > 1.0:
        raise FormulaError("#NUM!", "ACOS requires a number between -1 and 1")
    return _finite(math.acos(x), "ACOS")


@register_function(
    "ATAN",
    min_args=1,
    max_args=1,
    signature="ATAN(number)",
    summary="Return the arctangent of a number in radians, in (-pi/2, pi/2).",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=ATAN(0)", 0.0),
)
def fn_atan(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _finite(math.atan(x), "ATAN")


@register_function(
    "ATAN2",
    min_args=2,
    max_args=2,
    signature="ATAN2(x_num, y_num)",
    summary="Return the arctangent from x- and y-coordinates in radians, in (-pi, pi].",
    rules=(
        "Two scalar numeric arguments in Excel (x_num, y_num) order; blank coerces to 0, Boolean to 0/1, "
        "Temporal to serial, and finite numeric Text is parsed. ATAN2(0, 0) returns #DIV/0!. "
        "Non-numeric Text and ranges return #VALUE!. Errors propagate."
    ),
    category=_TRIG_CATEGORY,
    example=("=ATAN2(1,0)", 0.0),
)
def fn_atan2(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    y = _arg_number(calc, args[1], sheet)
    if x == 0.0 and y == 0.0:
        raise FormulaError("#DIV/0!", "ATAN2(0, 0) is undefined")
    return _finite(math.atan2(y, x), "ATAN2")


@register_function(
    "ACOT",
    min_args=1,
    max_args=1,
    signature="ACOT(number)",
    summary="Return the principal arccotangent of a number in radians, in (0, pi).",
    rules=_SCALAR_RULE + " Always returns the principal value in (0, pi).",
    category=_TRIG_CATEGORY,
    example=("=ROUND(ACOT(0),4)", 1.5708),
    xlfn="_xlfn.",
)
def fn_acot(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    # atan2(1, x) equals pi/2 - atan(x) over all reals while avoiding
    # catastrophic cancellation for large positive x.
    return _finite(math.atan2(1.0, x), "ACOT")


# ---------------------------------------------------------------------------
# Hyperbolic functions (6 functions)
# ---------------------------------------------------------------------------

@register_function(
    "SINH",
    min_args=1,
    max_args=1,
    signature="SINH(number)",
    summary="Return the hyperbolic sine of a number.",
    rules=_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=SINH(0)", 0.0),
)
def fn_sinh(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    try:
        return _finite(math.sinh(x), "SINH")
    except OverflowError as error:
        raise FormulaError("#NUM!", "SINH result exceeds the finite numeric range") from error


@register_function(
    "COSH",
    min_args=1,
    max_args=1,
    signature="COSH(number)",
    summary="Return the hyperbolic cosine of a number.",
    rules=_SCALAR_RULE + " Overflow beyond finite binary64 returns #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=COSH(0)", 1.0),
)
def fn_cosh(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    try:
        return _finite(math.cosh(x), "COSH")
    except OverflowError as error:
        raise FormulaError("#NUM!", "COSH result exceeds the finite numeric range") from error


@register_function(
    "TANH",
    min_args=1,
    max_args=1,
    signature="TANH(number)",
    summary="Return the hyperbolic tangent of a number.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=TANH(0)", 0.0),
)
def fn_tanh(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _finite(math.tanh(x), "TANH")


@register_function(
    "COTH",
    min_args=1,
    max_args=1,
    signature="COTH(number)",
    summary="Return the hyperbolic cotangent of a number.",
    rules=_SCALAR_RULE + " Returns #DIV/0! at 0 and #NUM! on overflow.",
    category=_TRIG_CATEGORY,
    example=("=ROUND(COTH(2),4)", 1.0373),
    xlfn="_xlfn.",
)
def fn_coth(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x == 0.0:
        raise FormulaError("#DIV/0!", "COTH(0) is undefined")
    t = math.tanh(x)
    if t == 0.0:
        raise FormulaError("#DIV/0!", "COTH is undefined at 0")
    try:
        return _finite(1.0 / t, "COTH")
    except OverflowError as error:
        raise FormulaError("#NUM!", "COTH result exceeds the finite numeric range") from error


@register_function(
    "CSCH",
    min_args=1,
    max_args=1,
    signature="CSCH(number)",
    summary="Return the hyperbolic cosecant of a number.",
    rules=_SCALAR_RULE + " Returns #DIV/0! at 0 and #NUM! on overflow.",
    category=_TRIG_CATEGORY,
    example=("=ROUND(CSCH(1),4)", 0.8509),
    xlfn="_xlfn.",
)
def fn_csch(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x == 0.0:
        raise FormulaError("#DIV/0!", "CSCH(0) is undefined")
    if abs(x) > 700.0:
        # Avoid intermediate sinh overflow for large |x| where 1/sinh(x) underflows toward 0.
        return _finite(math.copysign(2.0 * math.exp(-abs(x)), x), "CSCH")
    sh = math.sinh(x)
    if sh == 0.0:
        raise FormulaError("#DIV/0!", "CSCH is undefined at 0")
    try:
        return _finite(1.0 / sh, "CSCH")
    except OverflowError as error:
        raise FormulaError("#NUM!", "CSCH result exceeds the finite numeric range") from error


@register_function(
    "SECH",
    min_args=1,
    max_args=1,
    signature="SECH(number)",
    summary="Return the hyperbolic secant of a number.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=SECH(0)", 1.0),
    xlfn="_xlfn.",
)
def fn_sech(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if abs(x) > 700.0:
        # Avoid intermediate cosh overflow for large |x| where 1/cosh(x) underflows toward 0.
        return _finite(2.0 * math.exp(-abs(x)), "SECH")
    return _finite(1.0 / math.cosh(x), "SECH")


# ---------------------------------------------------------------------------
# Inverse hyperbolic functions (4 functions)
# ---------------------------------------------------------------------------

@register_function(
    "ASINH",
    min_args=1,
    max_args=1,
    signature="ASINH(number)",
    summary="Return the inverse hyperbolic sine of a number.",
    rules=_SCALAR_RULE,
    category=_TRIG_CATEGORY,
    example=("=ASINH(0)", 0.0),
)
def fn_asinh(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    return _finite(math.asinh(x), "ASINH")


@register_function(
    "ACOSH",
    min_args=1,
    max_args=1,
    signature="ACOSH(number)",
    summary="Return the inverse hyperbolic cosine of a number.",
    rules=_SCALAR_RULE + " Input must be >= 1; values below 1 return #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=ACOSH(1)", 0.0),
)
def fn_acosh(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x < 1.0:
        raise FormulaError("#NUM!", "ACOSH requires a number greater than or equal to 1")
    return _finite(math.acosh(x), "ACOSH")


@register_function(
    "ATANH",
    min_args=1,
    max_args=1,
    signature="ATANH(number)",
    summary="Return the inverse hyperbolic tangent of a number.",
    rules=_SCALAR_RULE + " Input must satisfy -1 < number < 1; |number| >= 1 returns #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=ATANH(0)", 0.0),
)
def fn_atanh(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if x <= -1.0 or x >= 1.0:
        raise FormulaError("#NUM!", "ATANH requires a number strictly between -1 and 1")
    return _finite(math.atanh(x), "ATANH")


@register_function(
    "ACOTH",
    min_args=1,
    max_args=1,
    signature="ACOTH(number)",
    summary="Return the inverse hyperbolic cotangent of a number.",
    rules=_SCALAR_RULE + " Input must satisfy |number| > 1; |number| <= 1 returns #NUM!.",
    category=_TRIG_CATEGORY,
    example=("=ROUND(ACOTH(2),4)", 0.5493),
    xlfn="_xlfn.",
)
def fn_acoth(calc, args, sheet):
    x = _arg_number(calc, args[0], sheet)
    if -1.0 <= x <= 1.0:
        raise FormulaError("#NUM!", "ACOTH requires |number| > 1")
    if abs(x) < 2.0:
        result = 0.5 * math.log((x + 1.0) / (x - 1.0))
    else:
        result = math.atanh(1.0 / x)
    return _finite(result, "ACOTH")
