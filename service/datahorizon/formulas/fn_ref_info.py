# SPDX-License-Identifier: GPL-3.0-only
"""Phase 3A Excel reference introspection and link functions (8 functions)."""

import math
import re

from .coercion import bounded_text, scalar_text, to_bool, to_number
from .errors import FormulaError
from .evaluator import RangeValue
from .refs import MAX_COLS, MAX_ROWS, ReferenceValue, column_name, is_cell_address
from .registry import register_function


_SIMPLE_SHEET_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
_R1C1_SHEET_NAME = re.compile(r"(?:[Rr][0-9]*[Cc][0-9]*|[Rr][0-9]*|[Cc][0-9]*)\Z")


def _format_address_sheet(name: str) -> str:
    """Format a sheet prefix for ADDRESS, quoting when Excel or the parser requires it."""
    if (
        _SIMPLE_SHEET_NAME.fullmatch(name)
        and name.upper() not in ("TRUE", "FALSE")
        and not is_cell_address(name)
        and not _R1C1_SHEET_NAME.fullmatch(name)
    ):
        return name
    return "'" + name.replace("'", "''") + "'"


def _address_int(calc, node, sheet, minimum: int, maximum: int, label: str) -> int:
    if node[0] == "missing":
        raise FormulaError("#VALUE!", f"ADDRESS {label} is required")
    num = to_number(calc.scalar_value(node, sheet), allow_text=True)
    result = math.trunc(num)
    if not minimum <= result <= maximum:
        raise FormulaError("#VALUE!", f"ADDRESS {label} must be between {minimum} and {maximum}")
    return result


def _ref_origin(calc, args, sheet, fn_name: str) -> tuple[int, int]:
    """Return top-left (row, col) for ROW/COLUMN, using current_cell when omitted."""
    if not args or args[0][0] == "missing":
        if calc.current_cell is None:
            raise FormulaError("#VALUE!", f"{fn_name}() without a reference requires a cell context")
        return calc.current_cell[1], calc.current_cell[2]
    areas = calc.resolve_areas(args[0], sheet)
    if len(areas) != 1:
        raise FormulaError("#VALUE!", f"{fn_name} requires a single contiguous reference")
    _, r1, c1, _, _ = areas[0]
    return r1, c1


def _ref_shape(calc, arg, sheet, fn_name: str) -> tuple[int, int]:
    """Return (height, width) for ROWS/COLUMNS from a reference, array literal, or ReferenceValue."""
    if arg[0] == "missing":
        raise FormulaError("#VALUE!", f"{fn_name} requires a reference or array")
    if arg[0] == "array":
        rows = arg[1]
        if not rows or not rows[0]:
            raise FormulaError("#VALUE!", f"{fn_name} received an empty array")
        return len(rows), len(rows[0])
    if arg[0] in ("ref", "range", "union", "intersect", "error"):
        areas = calc.resolve_areas(arg, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", f"{fn_name} requires a single contiguous range")
        _, r1, c1, r2, c2 = areas[0]
        return r2 - r1 + 1, c2 - c1 + 1
    value = calc.evaluate(arg, sheet)
    if isinstance(value, ReferenceValue):
        if len(value.areas) != 1:
            raise FormulaError("#VALUE!", f"{fn_name} requires a single contiguous range")
        _, r1, c1, r2, c2 = value.areas[0]
        return r2 - r1 + 1, c2 - c1 + 1
    if isinstance(value, RangeValue):
        _, r1, c1, r2, c2 = value.scope
        return r2 - r1 + 1, c2 - c1 + 1
    if hasattr(value, "height") and hasattr(value, "width"):
        return int(value.height), int(value.width)
    raise FormulaError("#VALUE!", f"{fn_name} requires a reference or array")


@register_function(
    "ADDRESS",
    min_args=2,
    max_args=5,
    signature="ADDRESS(row_num, col_num[, abs_num[, a1[, sheet_text]]])",
    summary="Build a cell address as Text in A1 or R1C1 notation.",
    rules=(
        "row_num (1–1,048,576) and col_num (1–16,384) truncate toward zero; values outside the grid "
        "fail with #VALUE!. abs_num defaults to 1 (1=absolute, 2=absolute row/relative col, "
        "3=relative row/absolute col, 4=relative; outside 1–4 is #VALUE!). a1 defaults to TRUE "
        "(FALSE emits R1C1 notation). Non-empty sheet_text is prepended with '!' and single-quoted "
        "with doubled apostrophes whenever needed. Omitted optional arguments use defaults. "
        "Text results are bounded to 32,767 characters and 64 KiB UTF-8."
    ),
    category="Lookup",
    example=[
        {"formula": "=ADDRESS(2,3)", "result": "$C$2"},
        {"formula": '=ADDRESS(2,3,4,FALSE,"Q1 Sales")', "result": "'Q1 Sales'!R[2]C[3]"},
    ],
)
def fn_address(calc, args, sheet):
    row_num = _address_int(calc, args[0], sheet, 1, MAX_ROWS, "row_num")
    col_num = _address_int(calc, args[1], sheet, 1, MAX_COLS, "col_num")

    if len(args) >= 3 and args[2][0] != "missing":
        abs_num = _address_int(calc, args[2], sheet, 1, 4, "abs_num")
    else:
        abs_num = 1

    if len(args) >= 4 and args[3][0] != "missing":
        a1 = to_bool(calc.scalar_value(args[3], sheet), allow_text=True)
    else:
        a1 = True

    if len(args) >= 5 and args[4][0] != "missing":
        sheet_text = scalar_text(calc.scalar_value(args[4], sheet))
        calc.text_work(sheet_text)
    else:
        sheet_text = ""

    if a1:
        col_str = column_name(col_num)
        if abs_num == 1:
            body = f"${col_str}${row_num}"
        elif abs_num == 2:
            body = f"{col_str}${row_num}"
        elif abs_num == 3:
            body = f"${col_str}{row_num}"
        else:
            body = f"{col_str}{row_num}"
    else:
        if abs_num == 1:
            body = f"R{row_num}C{col_num}"
        elif abs_num == 2:
            body = f"R{row_num}C[{col_num}]"
        elif abs_num == 3:
            body = f"R[{row_num}]C{col_num}"
        else:
            body = f"R[{row_num}]C[{col_num}]"

    result = f"{_format_address_sheet(sheet_text)}!{body}" if sheet_text else body
    result = bounded_text(result)
    calc.text_work(result)
    return result


@register_function(
    "AREAS",
    min_args=1,
    max_args=1,
    signature="AREAS(reference)",
    summary="Return the number of contiguous areas in a reference.",
    rules=(
        "One reference argument: single cell, range, whole-row/column range, parenthesized union, "
        "range intersection, or reference-returning expression. Does not evaluate referenced cell values. "
        "Disjoint intersections return #NULL!; non-reference values fail with #VALUE!."
    ),
    category="Lookup",
    example=("=AREAS((A1:B2,C3,D4:E5))", 3),
    takes_refs=True,
    array_lifting=False,
)
def fn_areas(calc, args, sheet):
    arg = args[0]
    if arg[0] == "missing":
        raise FormulaError("#VALUE!", "AREAS requires a reference")
    areas = calc.resolve_areas(arg, sheet)
    return len(areas)


@register_function(
    "ROW",
    min_args=0,
    max_args=1,
    signature="ROW([reference])",
    summary="Return the 1-based row number of a reference or the current cell.",
    rules=(
        "Omitted argument returns the evaluating cell's 1-based row (#VALUE! if no cell context exists). "
        "A single cell or contiguous range returns its top-left 1-based row without evaluating cell values. "
        "Multi-area unions and non-references fail with #VALUE!."
    ),
    category="Lookup",
    example=[
        {"formula": "=ROW()", "result": 1},
        {"formula": "=ROW(C5)", "result": 5},
    ],
    takes_refs=True,
    array_lifting=False,
)
def fn_row(calc, args, sheet):
    row, _ = _ref_origin(calc, args, sheet, "ROW")
    return row


@register_function(
    "COLUMN",
    min_args=0,
    max_args=1,
    signature="COLUMN([reference])",
    summary="Return the 1-based column number of a reference or the current cell.",
    rules=(
        "Omitted argument returns the evaluating cell's 1-based column (#VALUE! if no cell context exists). "
        "A single cell or contiguous range returns its top-left 1-based column without evaluating cell values. "
        "Multi-area unions and non-references fail with #VALUE!."
    ),
    category="Lookup",
    example=[
        {"formula": "=COLUMN()", "result": 1},
        {"formula": "=COLUMN(C5)", "result": 3},
    ],
    takes_refs=True,
    array_lifting=False,
)
def fn_column(calc, args, sheet):
    _, col = _ref_origin(calc, args, sheet, "COLUMN")
    return col


@register_function(
    "ROWS",
    min_args=1,
    max_args=1,
    signature="ROWS(array)",
    summary="Return the number of rows in a reference or array.",
    rules=(
        "One cell, contiguous range (including whole-row/column references), reference-returning "
        "expression, or array literal. Does not evaluate referenced cell values. "
        "Multi-area unions and non-reference scalars fail with #VALUE!."
    ),
    category="Lookup",
    example=("=ROWS(B2:D6)", 5),
    takes_refs=True,
    array_lifting=False,
)
def fn_rows(calc, args, sheet):
    height, _ = _ref_shape(calc, args[0], sheet, "ROWS")
    return height


@register_function(
    "COLUMNS",
    min_args=1,
    max_args=1,
    signature="COLUMNS(array)",
    summary="Return the number of columns in a reference or array.",
    rules=(
        "One cell, contiguous range (including whole-row/column references), reference-returning "
        "expression, or array literal. Does not evaluate referenced cell values. "
        "Multi-area unions and non-reference scalars fail with #VALUE!."
    ),
    category="Lookup",
    example=("=COLUMNS(B2:D6)", 3),
    takes_refs=True,
    array_lifting=False,
)
def fn_columns(calc, args, sheet):
    _, width = _ref_shape(calc, args[0], sheet, "COLUMNS")
    return width


@register_function(
    "FORMULATEXT",
    min_args=1,
    max_args=1,
    signature="FORMULATEXT(reference)",
    summary="Return the stored formula text of a referenced cell.",
    rules=(
        "One reference argument; non-references and multi-area unions fail with #VALUE!. "
        "For a multi-cell range, inspects the top-left cell in scalar mode. "
        "Reads the raw stored cell without evaluating its formula value, so formula errors and "
        "self-references return the formula source text. Returns #N/A for non-formula or blank cells. "
        "Text results are bounded to 32,767 characters and 64 KiB UTF-8."
    ),
    category="Lookup",
    example={
        "formula": "=FORMULATEXT(B1)",
        "result": "=1+2",
        "inputs": [{"row": 1, "col": 2, "source": "=1+2"}],
    },
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_formulatext(calc, args, sheet):
    arg = args[0]
    if arg[0] == "missing":
        raise FormulaError("#VALUE!", "FORMULATEXT requires a cell reference")
    areas = calc.resolve_areas(arg, sheet)
    if len(areas) != 1:
        raise FormulaError("#VALUE!", "FORMULATEXT requires a single contiguous reference")
    target, r1, c1, _, _ = areas[0]
    calc.charge(1)
    calc.check()
    item = calc.read(target, r1, c1)
    if item is None or item.get("kind") != "formula":
        raise FormulaError("#N/A", "Referenced cell does not contain a formula")
    source = bounded_text(item["source"])
    calc.text_work(source)
    return source


@register_function(
    "HYPERLINK",
    min_args=1,
    max_args=2,
    signature="HYPERLINK(link_location[, friendly_name])",
    summary="Return the display value for a hyperlink formula.",
    rules=(
        "Evaluates link_location as a scalar and enforces text bounds; errors propagate. "
        "Returns friendly_name when supplied (preserving numeric, Boolean, or Text values; "
        "blank references become 0), or link_location as Text when friendly_name is omitted. "
        "Text values are bounded to 32,767 characters and 64 KiB UTF-8."
    ),
    category="Lookup",
    example=[
        {"formula": '=HYPERLINK("https://example.com","Example")', "result": "Example"},
        {"formula": '=HYPERLINK("https://example.com")', "result": "https://example.com"},
    ],
)
def fn_hyperlink(calc, args, sheet):
    if args[0][0] == "missing":
        raise FormulaError("#VALUE!", "HYPERLINK requires link_location")
    link_val = calc.scalar_value(args[0], sheet)
    link_text = bounded_text(scalar_text(link_val))
    calc.text_work(link_text)
    if len(args) == 2 and args[1][0] != "missing":
        friendly = calc.scalar_value(args[1], sheet)
        if isinstance(friendly, str):
            friendly = bounded_text(friendly)
            calc.text_work(friendly)
            return friendly
        if friendly is None:
            return 0
        if type(friendly) in (int, float):
            if not math.isfinite(friendly):
                raise FormulaError("#NUM!", "Non-finite HYPERLINK friendly_name")
            if type(friendly) is int:
                return friendly
            return 0.0 if friendly == 0 else friendly
        return friendly
    return link_text
