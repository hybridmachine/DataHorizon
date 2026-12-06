# SPDX-License-Identifier: GPL-3.0-only
"""Phase 1C Excel logical, inspection/information, sheet metadata, and SUMSQ functions."""

import math
import re

from ..temporal import Temporal, to_serial
from .coercion import iter_numbers, to_bool, to_number
from .errors import CELL_ERRORS, ERROR_CODES, FormulaError
from .evaluator import RangeValue
from .refs import ReferenceValue, _fold, column_name, is_cell_address
from .registry import register_function


_SIMPLE_SHEET_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
_CELL_SUPPORTED_TYPES = frozenset(("address", "col", "row", "contents", "type"))
_CELL_UNSUPPORTED_TYPES = frozenset(
    ("width", "filename", "protect", "prefix", "format", "color", "parentheses")
)


def _format_sheet_prefix(name: str) -> str:
    if (
        _SIMPLE_SHEET_NAME.fullmatch(name)
        and name.upper() not in ("TRUE", "FALSE")
        and not is_cell_address(name)
    ):
        return name
    return "'" + name.replace("'", "''") + "'"


def _sheet_index_by_id(calc, sheet_id: str) -> int:
    if calc.sheet_order is None:
        return 1
    for idx, (sid, _) in enumerate(calc.sheet_order(), 1):
        calc.check()
        if sid == sheet_id:
            return idx
    raise FormulaError("#REF!", "Sheet not found in workbook order")


def _sheet_name_by_id(calc, sheet_id: str) -> str:
    if calc.sheet_order is None:
        return sheet_id
    for sid, sname in calc.sheet_order():
        calc.check()
        if sid == sheet_id:
            return sname
    return sheet_id


def _sheet_index_by_name(calc, name: str) -> int:
    if calc.sheet_order is None:
        raise FormulaError("#N/A", "Workbook sheet list is unavailable")
    folded = _fold(name)
    casefolded = name.casefold()
    for idx, (_, sname) in enumerate(calc.sheet_order(), 1):
        calc.check()
        if _fold(sname) == folded or sname.casefold() == casefolded:
            return idx
    raise FormulaError("#N/A", f"Unknown sheet name: {name}")


def _switch_equal(calc, left, right) -> bool:
    if left is None or right is None:
        other = right if left is None else left
        if other is None:
            return True
        if type(other) is bool:
            return other is False
        if type(other) in (int, float):
            return other == 0
        if type(other) is str:
            return other == ""
        return False
    return calc.exact_lookup_key(left) == calc.exact_lookup_key(right)


def _parity_trunc(calc, args, sheet) -> int:
    value = calc.scalar_value(args[0], sheet)
    if type(value) is bool:
        raise FormulaError("#VALUE!", "ISEVEN/ISODD do not accept Boolean arguments")
    num = to_number(value, allow_text=True)
    return math.trunc(num)


# ---------------------------------------------------------------------------
# Logical (5 functions)
# ---------------------------------------------------------------------------


@register_function(
    "FALSE",
    min_args=0,
    max_args=0,
    signature="FALSE()",
    summary="Return the logical value FALSE.",
    rules="No arguments. Always returns Boolean FALSE.",
    category="Logical",
    example=("=FALSE()", False),
)
def fn_false(calc, args, sheet):
    return False


@register_function(
    "TRUE",
    min_args=0,
    max_args=0,
    signature="TRUE()",
    summary="Return the logical value TRUE.",
    rules="No arguments. Always returns Boolean TRUE.",
    category="Logical",
    example=("=TRUE()", True),
)
def fn_true(calc, args, sheet):
    return True


@register_function(
    "IFS",
    min_args=2,
    max_args=254,
    signature="IFS(condition1, value1[, condition2, value2, …])",
    summary="Return the value for the first truthy condition.",
    rules=(
        "1–127 condition/value pairs (even argument count; odd count is #VALUE!). "
        "Conditions must be numeric, Boolean, or blank scalars (Text and ranges fail with #VALUE!). "
        "Evaluates lazily: stops at the first truthy condition and evaluates only its paired result. "
        "Returns #N/A if no condition is truthy. Earlier condition errors propagate."
    ),
    category="Logical",
    example=('=IFS(1>2,"a",2>1,"b",TRUE,"c")', "b"),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.IFS",
    xlfn="_xlfn.",
)
def fn_ifs(calc, args, sheet):
    if len(args) % 2 != 0:
        raise FormulaError("#VALUE!", "IFS requires condition/value pairs")
    for idx in range(0, len(args), 2):
        calc.check()
        cond_node = args[idx]
        if cond_node[0] in ("range", "union"):
            raise FormulaError("#VALUE!", "IFS condition must be scalar")
        condition = calc.deref_scalar(calc.evaluate(cond_node, sheet))
        if isinstance(condition, list):
            raise FormulaError("#VALUE!", "IFS condition must be scalar")
        if type(condition) not in (bool, int, float, type(None)):
            raise FormulaError("#VALUE!", "IFS condition must be numeric, Boolean or blank")
        if type(condition) in (int, float) and not math.isfinite(condition):
            raise FormulaError("#NUM!", "Non-finite condition")
        if condition:
            return calc.evaluate(args[idx + 1], sheet)
    raise FormulaError("#N/A", "No IFS condition evaluated to TRUE")


@register_function(
    "SWITCH",
    min_args=3,
    max_args=255,
    signature="SWITCH(expression, value1, result1[, value2, result2, …][, default])",
    summary="Match an expression against candidate values and return the paired result.",
    rules=(
        "Evaluates expression once as a scalar, then compares against candidate values in order "
        "using case-insensitive Text equality and distinct number/Boolean/Text types. "
        "Evaluates only the selected result or optional default branch lazily. "
        "Returns #N/A if unmatched with no default. Expression and evaluated candidate errors propagate."
    ),
    category="Logical",
    example=('=SWITCH(2,1,"one",2,"two","other")', "two"),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.SWITCH",
    xlfn="_xlfn.",
)
def fn_switch(calc, args, sheet):
    target = calc.scalar_value(args[0], sheet)
    has_default = len(args) % 2 == 0
    pair_end = len(args) - 1 if has_default else len(args)
    for idx in range(1, pair_end, 2):
        calc.check()
        candidate = calc.scalar_value(args[idx], sheet)
        if _switch_equal(calc, target, candidate):
            return calc.evaluate(args[idx + 1], sheet)
    if has_default:
        return calc.evaluate(args[-1], sheet)
    raise FormulaError("#N/A", "No SWITCH value matched")


@register_function(
    "XOR",
    min_args=1,
    max_args=255,
    signature="XOR(logical1[, logical2, …])",
    summary="Return TRUE if an odd number of logical inputs are TRUE.",
    rules=(
        "1–255 arguments across scalars and ranges. Referenced Text and blanks are ignored; "
        "direct numeric, Boolean, and TRUE/FALSE Text inputs are accepted. "
        "All arguments are evaluated so errors propagate. Zero eligible inputs returns #VALUE!."
    ),
    category="Logical",
    example=("=XOR(TRUE,FALSE,FALSE)", True),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_xor(calc, args, sheet):
    result = False
    count = 0
    for value, referenced in calc.argument_values(args, sheet):
        calc.check()
        if isinstance(value, FormulaError):
            raise value
        if value is None or (referenced and isinstance(value, str)):
            continue
        if isinstance(value, Temporal):
            try:
                serial = to_serial(value)
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", str(error)) from error
            logical = bool(serial)
        else:
            logical = to_bool(value, allow_text=True)
        count += 1
        result = result != logical
    if not count:
        raise FormulaError("#VALUE!", "XOR has no numeric or Boolean inputs")
    return result


# ---------------------------------------------------------------------------
# Inspection / Information (13 functions)
# ---------------------------------------------------------------------------


@register_function(
    "ERROR.TYPE",
    min_args=1,
    max_args=1,
    signature="ERROR.TYPE(error_val)",
    summary="Return the numeric code corresponding to an Excel error value.",
    rules=(
        "Maps #NULL!->1, #DIV/0!->2, #VALUE!->3, #REF!->4, #NAME?->5, #NUM!->6, #N/A->7. "
        "Returns #N/A for non-error values or unmapped errors (#SPILL!, #CALC!). "
        "Cycle and resource failures (#CYCLE!, #LIMIT!) propagate."
    ),
    category="Inspection",
    example=("=ERROR.TYPE(1/0)", 2),
)
def fn_error_type(calc, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "ERROR.TYPE requires a scalar")
    try:
        value = calc.deref_scalar(calc.evaluate(args[0], sheet))
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        code = ERROR_CODES.get(error.code)
        if code is None:
            raise FormulaError("#N/A", f"No ERROR.TYPE code for {error.code}") from None
        return code
    if isinstance(value, list):
        raise FormulaError("#VALUE!", "ERROR.TYPE requires a scalar")
    raise FormulaError("#N/A", "ERROR.TYPE argument is not an error")


@register_function(
    "ISERR",
    min_args=1,
    max_args=1,
    signature="ISERR(value)",
    summary="Return TRUE for any ordinary spreadsheet error except #N/A.",
    rules=(
        "One scalar argument; ranges/arrays fail with #VALUE!. Returns TRUE for any ordinary "
        "cell error other than #N/A, and FALSE for #N/A or non-error values. "
        "Cycles and resource failures (#CYCLE!, #LIMIT!) propagate."
    ),
    category="Inspection",
    example=("=ISERR(1/0)", True),
)
def fn_iserr(calc, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "ISERR requires a scalar")
    try:
        value = calc.deref_scalar(calc.evaluate(args[0], sheet))
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        return error.code != "#N/A"
    if isinstance(value, list):
        raise FormulaError("#VALUE!", "Array inspection is unavailable")
    return False


@register_function(
    "ISEVEN",
    min_args=1,
    max_args=1,
    signature="ISEVEN(number)",
    summary="Return TRUE if a truncated number is even.",
    rules=(
        "One scalar numeric argument; fractional values truncate toward zero. "
        "Blank coerces to 0; numeric Text and Temporal serials are accepted. "
        "Booleans and non-numeric Text fail with #VALUE!."
    ),
    category="Inspection",
    example=("=ISEVEN(4.9)", True),
)
def fn_iseven(calc, args, sheet):
    return _parity_trunc(calc, args, sheet) % 2 == 0


@register_function(
    "ISODD",
    min_args=1,
    max_args=1,
    signature="ISODD(number)",
    summary="Return TRUE if a truncated number is odd.",
    rules=(
        "One scalar numeric argument; fractional values truncate toward zero. "
        "Blank coerces to 0; numeric Text and Temporal serials are accepted. "
        "Booleans and non-numeric Text fail with #VALUE!."
    ),
    category="Inspection",
    example=("=ISODD(3.9)", True),
)
def fn_isodd(calc, args, sheet):
    return _parity_trunc(calc, args, sheet) % 2 != 0


@register_function(
    "ISFORMULA",
    min_args=1,
    max_args=1,
    signature="ISFORMULA(reference)",
    summary="Return TRUE if the referenced cell contains a formula.",
    rules=(
        "Requires a single-cell reference; non-references and multi-cell ranges return #VALUE!. "
        "Inspects cell storage kind without evaluating the referenced cell, so formula cells "
        "evaluating to ordinary errors still return TRUE."
    ),
    category="Inspection",
    example=("=ISFORMULA(B1)", True, [{"row": 1, "col": 2, "source": "=1+1"}]),
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_isformula(calc, args, sheet):
    arg = args[0]
    if arg[0] == "missing":
        raise FormulaError("#VALUE!", "ISFORMULA requires a cell reference")
    areas = calc.resolve_areas(arg, sheet)
    if len(areas) != 1:
        raise FormulaError("#VALUE!", "ISFORMULA requires a single cell reference")
    target, r1, c1, r2, c2 = areas[0]
    if r1 != r2 or c1 != c2:
        raise FormulaError("#VALUE!", "ISFORMULA requires a single cell reference")
    calc.charge(1)
    calc.check()
    item = calc.read(target, r1, c1)
    return item is not None and item.get("kind") == "formula"


@register_function(
    "ISNONTEXT",
    min_args=1,
    max_args=1,
    signature="ISNONTEXT(value)",
    summary="Return TRUE if a scalar value is not Text.",
    rules=(
        "One scalar argument; ranges/arrays fail with #VALUE!. Returns FALSE only for Text "
        "(including empty Text); returns TRUE for blanks, numbers, Booleans, dates/times, "
        "and ordinary cell errors. Cycles and resource failures propagate."
    ),
    category="Inspection",
    example=("=ISNONTEXT(42)", True),
)
def fn_isnontext(calc, args, sheet):
    if args[0][0] in ("range", "union"):
        raise FormulaError("#VALUE!", "ISNONTEXT requires a scalar")
    try:
        value = calc.deref_scalar(calc.evaluate(args[0], sheet))
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        return True
    if isinstance(value, list):
        raise FormulaError("#VALUE!", "Array inspection is unavailable")
    return type(value) is not str


@register_function(
    "ISREF",
    min_args=1,
    max_args=1,
    signature="ISREF(value)",
    summary="Return TRUE if the argument is a valid cell or range reference.",
    rules=(
        "Returns TRUE for valid cell references, ranges, unions, non-empty intersections, "
        "and expressions returning ReferenceValue/RangeValue. Returns FALSE for literals, "
        "arithmetic expressions, invalid references (#REF!), disjoint intersections (#NULL!), "
        "and ordinary errors. Cycles and resource failures propagate."
    ),
    category="Inspection",
    example=("=ISREF(B1)", True),
    takes_refs=True,
    array_lifting=False,
)
def fn_isref(calc, args, sheet):
    arg = args[0]
    try:
        if arg[0] in ("ref", "range", "union", "intersect") or (arg[0] == "unary" and arg[1] == "#"):
            calc.resolve_areas(arg, sheet)
            return True
        value = calc.evaluate(arg, sheet)
        return isinstance(value, (ReferenceValue, RangeValue))
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        return False


@register_function(
    "N",
    min_args=1,
    max_args=1,
    signature="N(value)",
    summary="Convert a scalar value to a number.",
    rules=(
        "Numbers stay numeric, Temporal values convert to Excel serial numbers, "
        "TRUE becomes 1, FALSE becomes 0, and Text (including numeric Text) or blanks become 0. "
        "Errors propagate."
    ),
    category="Inspection",
    example=("=N(TRUE)", 1),
)
def fn_n(calc, args, sheet):
    value = calc.scalar_value(args[0], sheet)
    if value is None or type(value) is str:
        return 0
    if type(value) is bool:
        return 1 if value else 0
    if isinstance(value, Temporal):
        try:
            serial = to_serial(value)
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        if not math.isfinite(serial):
            raise FormulaError("#NUM!", "Non-finite serial value")
        return 0.0 if serial == 0 else serial
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Non-finite numeric value")
        return 0.0 if value == 0 else value
    raise FormulaError("#VALUE!", "N requires a scalar value")


@register_function(
    "NA",
    min_args=0,
    max_args=0,
    signature="NA()",
    summary="Return the #N/A error value.",
    rules="No arguments. Always raises the #N/A cell error.",
    category="Inspection",
    example=("=ISNA(NA())", True),
)
def fn_na(calc, args, sheet):
    raise FormulaError("#N/A", "Value not available")


@register_function(
    "SHEET",
    min_args=0,
    max_args=1,
    signature="SHEET([value])",
    summary="Return the 1-based workbook display index of a sheet.",
    rules=(
        "Volatile. Omitted argument returns the current sheet's 1-based index. "
        "A single-sheet reference returns its target sheet index; a Text sheet name performs "
        "a case-insensitive workbook lookup (#N/A if missing). Multi-sheet references and "
        "non-reference/non-Text scalars fail with #VALUE!."
    ),
    category="Inspection",
    example=("=SHEET()", 1),
    volatile=True,
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_sheet(calc, args, sheet):
    if not args or args[0][0] == "missing":
        return _sheet_index_by_id(calc, sheet)
    arg = args[0]
    if arg[0] in ("ref", "range", "union", "intersect"):
        areas = calc.resolve_areas(arg, sheet)
        sheet_ids = {area[0] for area in areas}
        if len(sheet_ids) != 1:
            raise FormulaError("#VALUE!", "SHEET requires a single-sheet reference")
        return _sheet_index_by_id(calc, areas[0][0])
    value = calc.evaluate(arg, sheet)
    if isinstance(value, ReferenceValue):
        sheet_ids = {area[0] for area in value.areas}
        if len(sheet_ids) != 1:
            raise FormulaError("#VALUE!", "SHEET requires a single-sheet reference")
        return _sheet_index_by_id(calc, value.areas[0][0])
    if isinstance(value, RangeValue):
        return _sheet_index_by_id(calc, value.scope[0])
    if isinstance(value, str):
        if not value:
            raise FormulaError("#N/A", "Empty sheet name")
        return _sheet_index_by_name(calc, value)
    raise FormulaError("#VALUE!", "SHEET requires a reference or sheet name")


@register_function(
    "SHEETS",
    min_args=0,
    max_args=1,
    signature="SHEETS([reference])",
    summary="Return the number of sheets in the workbook or in a reference.",
    rules=(
        "Volatile. Omitted argument returns the total sheet count of the workbook. "
        "A reference returns the count of distinct sheets it spans (1 for a single-sheet "
        "reference, span length for a 3D reference). Non-references fail with #VALUE!."
    ),
    category="Inspection",
    example=("=SHEETS()", 1),
    volatile=True,
    takes_refs=True,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_sheets(calc, args, sheet):
    if not args or args[0][0] == "missing":
        return len(calc.sheet_order()) if calc.sheet_order is not None else 1
    areas = calc.resolve_areas(args[0], sheet)
    return len({area[0] for area in areas})


@register_function(
    "TYPE",
    min_args=1,
    max_args=1,
    signature="TYPE(value)",
    summary="Return a numeric code identifying the data type of a value.",
    rules=(
        "Returns 1 for numbers, dates/times, or blanks; 2 for Text; 4 for Booleans; "
        "16 for ordinary cell errors; and 64 for arrays or multi-cell ranges. "
        "Cycles and resource failures (#CYCLE!, #LIMIT!) propagate."
    ),
    category="Inspection",
    example=('=TYPE("hello")', 2),
    takes_refs=True,
    array_lifting=False,
)
def fn_type(calc, args, sheet):
    arg = args[0]
    if arg[0] == "array":
        return 64
    if arg[0] in ("range", "union", "intersect"):
        try:
            areas = calc.resolve_areas(arg, sheet)
        except FormulaError as error:
            if error.code not in CELL_ERRORS:
                raise
            return 16
        if len(areas) == 1 and areas[0][1] == areas[0][3] and areas[0][2] == areas[0][4]:
            target, r1, c1, _, _ = areas[0]
            try:
                value = calc.cell(target, r1, c1)
            except FormulaError as error:
                if error.code not in CELL_ERRORS:
                    raise
                return 16
        else:
            return 64
    else:
        try:
            value = calc.evaluate(arg, sheet)
            if isinstance(value, ReferenceValue):
                if value.is_single_cell:
                    value = calc.deref_scalar(value)
                else:
                    return 64
            elif isinstance(value, RangeValue):
                _, r1, c1, r2, c2 = value.scope
                if r1 == r2 and c1 == c2:
                    value = calc.cell(value.scope[0], r1, c1)
                else:
                    return 64
        except FormulaError as error:
            if error.code not in CELL_ERRORS:
                raise
            return 16
    if isinstance(value, list) or type(value).__name__ == "ArrayValue":
        return 64
    if value is None or isinstance(value, Temporal) or type(value) in (int, float):
        return 1
    if type(value) is str:
        return 2
    if type(value) is bool:
        return 4
    return 16


@register_function(
    "CELL",
    min_args=1,
    max_args=2,
    signature="CELL(info_type[, reference])",
    summary="Return deterministic metadata or contents for a cell reference.",
    rules=(
        "Volatile. Supports case-insensitive info_type values: 'address' ($A$1 or Sheet!$A$1), "
        "'col' (1-based column), 'row' (1-based row), 'contents' (evaluated value, 0 if blank), "
        "and 'type' ('b' blank, 'l' Text, 'v' value/Boolean/error). Uses upper-left cell for ranges "
        "and current cell when reference is omitted. UI/OS-dependent types ('width', 'filename', "
        "'protect', 'prefix', 'format', 'color', 'parentheses') fail with #VALUE!."
    ),
    category="Inspection",
    example=('=CELL("address",B2)', "$B$2"),
    volatile=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_cell(calc, args, sheet):
    raw_info = calc.scalar_value(args[0], sheet)
    if type(raw_info) is not str:
        raise FormulaError("#VALUE!", "CELL info_type must be a text keyword")
    info = raw_info.lower()
    if info in _CELL_UNSUPPORTED_TYPES:
        raise FormulaError("#VALUE!", f"CELL info_type {info!r} is unsupported in headless calculation")
    if info not in _CELL_SUPPORTED_TYPES:
        raise FormulaError("#VALUE!", f"Unknown CELL info_type: {raw_info!r}")

    if len(args) == 1 or args[1][0] == "missing":
        if calc.current_cell is None:
            raise FormulaError("#VALUE!", "CELL requires a reference when current cell context is unavailable")
        target, r1, c1 = calc.current_cell
    else:
        areas = calc.resolve_areas(args[1], sheet)
        target, r1, c1, _, _ = areas[0]

    if info == "address":
        coord = f"${column_name(c1)}${r1}"
        if target == sheet:
            return coord
        sname = _sheet_name_by_id(calc, target)
        return f"{_format_sheet_prefix(sname)}!{coord}"
    if info == "col":
        return c1
    if info == "row":
        return r1
    if info == "contents":
        value = calc.cell(target, r1, c1)
        return 0 if value is None else value
    # info == "type"
    try:
        value = calc.cell(target, r1, c1)
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        return "v"
    if value is None:
        return "b"
    if type(value) is str:
        return "l"
    return "v"


# ---------------------------------------------------------------------------
# Math / Aggregate (1 function)
# ---------------------------------------------------------------------------


@register_function(
    "SUMSQ",
    min_args=1,
    max_args=255,
    signature="SUMSQ(number1[, number2, …])",
    summary="Return the sum of the squares of numeric arguments.",
    rules=(
        "1–255 arguments across scalars and ranges. Follows SUM/AVERAGE coercion: "
        "ignores referenced Text, Booleans, and blanks; coerces direct Booleans, "
        "numeric Text, and Temporal serials. Errors propagate; non-finite results fail with #NUM!."
    ),
    category="Aggregate",
    example=("=SUMSQ(3,4)", 25),
    takes_refs=True,
    array_lifting=False,
)
def fn_sumsq(calc, args, sheet):
    total = 0.0
    for num in iter_numbers(calc, args, sheet):
        sq = num * num
        if not math.isfinite(sq):
            raise FormulaError("#NUM!", "SUMSQ exceeds the finite numeric range")
        total += sq
        if not math.isfinite(total):
            raise FormulaError("#NUM!", "SUMSQ exceeds the finite numeric range")
    return total
