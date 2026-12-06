# SPDX-License-Identifier: GPL-3.0-only
"""Shared scalar/range coercion, text bounds, and numeric streaming helpers."""

from datetime import date
import math
import re

from ..temporal import Temporal, from_serial, to_serial
from .arrays import ArrayValue
from .errors import CELL_ERRORS, FormulaError
from .refs import ReferenceValue

NUMBER_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")
MAX_TEXT_CHARACTERS = 32767
MAX_TEXT_BYTES = 65536


def numeric(value):
    """Strict arithmetic coercion (operators & baseline scalar math): no implicit Text parsing."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    raise FormulaError("#VALUE!", "Arithmetic requires numeric inputs")


def to_number(value, *, allow_text=True):
    """Excel scalar function numeric coercion: blank->0, bool->0/1, Temporal->serial, optional numeric text."""
    if isinstance(value, FormulaError):
        raise value
    if value is None:
        return 0.0
    if type(value) is bool:
        return 1.0 if value else 0.0
    if isinstance(value, Temporal):
        try:
            result = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        return 0.0 if result == 0 else result
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite numeric value")
        return 0.0 if value == 0 else float(value)
    if isinstance(value, str) and allow_text:
        stripped = value.strip()
        if NUMBER_TEXT.fullmatch(stripped):
            result = float(stripped)
            if not math.isfinite(result):
                raise FormulaError("#NUM!", "Numeric text exceeds the finite range")
            return 0.0 if result == 0 else result
    raise FormulaError("#VALUE!", "Expected a numeric value")


def to_int_trunc(value, *, minimum=None, maximum=None, allow_text=True):
    """Coerce scalar to finite number, truncate toward zero, and validate optional bounds."""
    num = to_number(value, allow_text=allow_text)
    result = math.trunc(num)
    if minimum is not None and result < minimum:
        raise FormulaError("#NUM!", f"Value {result} is below minimum {minimum}")
    if maximum is not None and result > maximum:
        raise FormulaError("#NUM!", f"Value {result} exceeds maximum {maximum}")
    return result


def to_bool(value, *, allow_text=True):
    """Coerce scalar to Boolean: blank->False, number->nonzero, optional 'TRUE'/'FALSE' text."""
    if isinstance(value, FormulaError):
        raise value
    if value is None:
        return False
    if type(value) is bool:
        return value
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite logical input")
        return bool(value)
    if isinstance(value, str) and allow_text:
        upper = value.strip().upper()
        if upper == "TRUE":
            return True
        if upper == "FALSE":
            return False
    raise FormulaError("#VALUE!", "Expected numeric, Boolean or TRUE/FALSE text")


def from_date_serial(serial):
    """Convert an Excel 1900-system serial to a Gregorian Temporal('date'), rejecting serial 60."""
    try:
        return from_serial(serial, "date")
    except (ValueError, OverflowError) as error:
        raise FormulaError("#NUM!", str(error)) from error


def to_date_serial(value) -> tuple[int, date]:
    """Coerce a Temporal date/datetime or nonnegative numeric serial to (int_day_serial, datetime.date)."""
    if isinstance(value, FormulaError):
        raise value
    if isinstance(value, Temporal):
        if value.kind == "time":
            raise FormulaError("#VALUE!", "Date argument cannot be time-only")
        parsed = value.parsed()
        day_date = parsed.date() if value.kind == "datetime" else parsed
        serial = int(math.floor(to_serial(value)))
        return serial, day_date
    num = to_number(value, allow_text=True)
    if num < 0:
        raise FormulaError("#NUM!", "Date serial must be nonnegative")
    serial = int(math.floor(num))
    temporal = from_date_serial(serial)
    return serial, temporal.parsed()


def to_time_serial(value) -> float:
    """Coerce a Temporal or nonnegative numeric serial to a fractional day in [0.0, 1.0)."""
    if isinstance(value, FormulaError):
        raise value
    if isinstance(value, Temporal):
        if value.kind == "date":
            return 0.0
        serial = to_serial(value)
        return serial - math.floor(serial)
    num = to_number(value, allow_text=True)
    if num < 0:
        raise FormulaError("#NUM!", "Time serial must be nonnegative")
    return num - math.floor(num)


def scalar_text(value):
    """Unformatted invariant scalar spelling; never parse Text as a number."""
    if value is None:
        return ""
    if isinstance(value, Temporal):
        return str(value)
    if type(value) is str:
        return value
    if type(value) is bool:
        return "TRUE" if value else "FALSE"
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite text conversion")
        if value == 0:
            return "0"
        return str(int(value)) if value == int(value) and abs(value) <= 9007199254740991 else repr(value)
    raise FormulaError("#VALUE!", "Text functions require scalar arguments")


def bounded_text_size(characters, byte_count):
    if characters > MAX_TEXT_CHARACTERS or byte_count > MAX_TEXT_BYTES:
        raise FormulaError("#LIMIT!", "Text result exceeds 32,767 characters or 64 KiB UTF-8")


def bounded_text(value):
    bounded_text_size(len(value), len(value.encode()))
    return value


def iter_numbers(calc, args, sheet, *, include_a=False):
    """Stream numeric values from scalar args, ranges, unions, intersections, and 3D ranges.

    Propagates all FormulaErrors. When ``include_a=True`` (for AVERAGEA/STDEVA/VARA/MAXA/MINA),
    referenced Booleans map to 1.0/0.0 and referenced Text maps to 0.0 (blanks are still skipped).
    """
    for value, referenced in calc.argument_values(args, sheet):
        calc.check()
        if isinstance(value, FormulaError):
            raise value
        if value is None:
            continue
        if isinstance(value, Temporal):
            try:
                num = float(to_serial(value))
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", str(error)) from error
            yield 0.0 if num == 0 else num
            continue
        if type(value) in (int, float):
            if not math.isfinite(value):
                raise FormulaError("#NUM!", "Non-finite numeric input")
            yield 0.0 if value == 0 else float(value)
            continue
        if referenced:
            if include_a:
                if type(value) is bool:
                    yield 1.0 if value else 0.0
                elif type(value) is str:
                    yield 0.0
            continue
        # Direct (non-referenced) scalar argument
        if type(value) is bool:
            yield 1.0 if value else 0.0
        elif isinstance(value, str):
            stripped = value.strip()
            if NUMBER_TEXT.fullmatch(stripped):
                num = float(stripped)
                if not math.isfinite(num):
                    raise FormulaError("#NUM!", "Non-finite numeric input")
                yield 0.0 if num == 0 else num
            else:
                raise FormulaError("#VALUE!", "Numeric aggregate requires numeric direct arguments")
        else:
            raise FormulaError("#VALUE!", "Numeric aggregate requires numeric direct arguments")


def iter_numbers_a(calc, args, sheet):
    """Stream numeric values with Excel *A semantics (referenced bool->1/0, text->0)."""
    return iter_numbers(calc, args, sheet, include_a=True)


def extract_paired_numbers(calc, y_node, x_node, sheet):
    """Stream aligned (y, x) finite numeric pairs from two same-sized ranges, arrays, or scalars.

    Raises #N/A if the two inputs have different element counts/shapes. Propagates errors from
    either side; skips positions where either side is blank, Boolean, or Text.
    """
    def _to_numeric_pair_val(val):
        if isinstance(val, FormulaError):
            raise val
        if isinstance(val, Temporal):
            try:
                num = float(to_serial(val))
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", str(error)) from error
            return 0.0 if num == 0 else num
        if type(val) in (int, float):
            if not math.isfinite(val):
                raise FormulaError("#NUM!", "Non-finite numeric input")
            return 0.0 if val == 0 else float(val)
        return None

    def _resolve_source(node):
        kind = node[0]
        if kind == "error":
            raise FormulaError(node[1])
        if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and node[1] == "#"):
            scope = calc.range_geometry(node, sheet)
            return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
        val = calc.evaluate(node, sheet)
        if isinstance(val, ArrayValue):
            return "array", val, val.shape
        if isinstance(val, ReferenceValue):
            if len(val.areas) != 1:
                raise FormulaError("#REF!", "3D or multi-area ranges are unsupported here")
            scope = val.areas[0]
            return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
        if isinstance(val, list) and hasattr(val, "scope"):
            scope = val.scope
            return "scope", scope, (scope[3] - scope[1] + 1, scope[4] - scope[2] + 1)
        val = calc.deref_scalar(val)
        return "scalar", val, (1, 1)

    y_kind, y_obj, y_shape = _resolve_source(y_node)
    x_kind, x_obj, x_shape = _resolve_source(x_node)

    if y_shape[0] * y_shape[1] != x_shape[0] * x_shape[1]:
        raise FormulaError("#N/A", "Paired ranges must have the same dimensions")

    if y_kind == "scope" and x_kind == "scope" and y_shape == x_shape:
        for _, values in calc.aligned([y_obj, x_obj]):
            calc.check()
            yv = calc.taken(values[0])
            xv = calc.taken(values[1])
            yn = _to_numeric_pair_val(yv)
            xn = _to_numeric_pair_val(xv)
            if yn is not None and xn is not None:
                yield yn, xn
        return

    def _iter_flat(kind, obj):
        if kind == "scope":
            return calc.range_values(obj, empty=True)
        if kind == "array":
            return obj.iter_flat()
        return (obj,)

    for idx, (yv, xv) in enumerate(zip(_iter_flat(y_kind, y_obj), _iter_flat(x_kind, x_obj))):
        if (idx & 63) == 0:
            calc.check()
        yn = _to_numeric_pair_val(yv)
        xn = _to_numeric_pair_val(xv)
        if yn is not None and xn is not None:
            yield yn, xn
