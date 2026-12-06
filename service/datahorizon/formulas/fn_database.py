# SPDX-License-Identifier: GPL-3.0-only
"""Excel Database worksheet functions (DAVERAGE, DCOUNT, DCOUNTA, DGET, DMAX, DMIN, DPRODUCT, DSTDEV, DSTDEVP, DSUM, DVAR, DVARP)."""

import math
import re

from ..temporal import PATTERNS, Temporal, temporal_key, to_serial
from .coercion import NUMBER_TEXT, bounded_text, scalar_text
from .criteria import Criterion, db_criterion, match_db_criteria
from .errors import CELL_ERRORS, FormulaError
from .parser import Parser
from .refs import translate
from .registry import register_function


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_CRITERIA_OP = re.compile(r"^(<=|>=|<>|=|<|>)(.*)\Z", re.S)
_TEMPORAL_RES = tuple((kind, re.compile(pattern + r"\Z")) for kind, pattern in PATTERNS.items())
_ROW_KEY = object()


def _always_true(_value) -> bool:
    return True


def _always_false(_value) -> bool:
    return False


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0 else value


def _finite(value: float, message: str = "Database calculation exceeds the finite range") -> float:
    if not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return _normalize_zero(value)


def _fold_header(value) -> str | None:
    if value is None or isinstance(value, FormulaError):
        return None
    text = scalar_text(value)
    if not text:
        return None
    return text.casefold()


def _has_unescaped_wildcard(text: str) -> bool:
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch == "~" and i + 1 < length and text[i + 1] in "*?~":
            i += 2
            continue
        if ch in "*?":
            return True
        i += 1
    return False


def _try_parse_temporal(text: str) -> Temporal | None:
    stripped = text.strip()
    for kind, regex in _TEMPORAL_RES:
        if regex.fullmatch(stripped):
            try:
                return Temporal(stripped, kind)
            except ValueError:
                return None
    return None


def _compare_values(op: str, left, right) -> bool:
    if op == "=":
        return left == right
    if op == "<>":
        return left != right
    if op == "<":
        return left < right
    if op == ">":
        return left > right
    if op == "<=":
        return left <= right
    return left >= right


def _wrap_numeric_criterion(crit: Criterion):
    """Wrap a numeric Criterion so blank database cells do not coerce to 0 and Temporals compare by serial."""
    op = crit.op

    def _match(cell_val) -> bool:
        crit.calculator.check()
        if isinstance(cell_val, FormulaError):
            return False
        if cell_val is None:
            return op == "<>"
        if isinstance(cell_val, Temporal):
            try:
                serial = float(to_serial(cell_val))
            except (ValueError, OverflowError):
                return False
            if not math.isfinite(serial):
                return False
            return _compare_values(op, serial, crit.value)
        return crit.matches(cell_val)

    return _match


def _wrap_temporal_text_criterion(crit: Criterion, target: Temporal):
    """Allow ISO date/time operator criteria (e.g. '>2024-01-01') to match Temporal cells as well as Text."""
    op = crit.op
    target_key = temporal_key(target)

    def _match(cell_val) -> bool:
        crit.calculator.check()
        if isinstance(cell_val, FormulaError):
            return False
        if isinstance(cell_val, Temporal):
            left_key = temporal_key(cell_val)
            if left_key[0] != target_key[0]:
                return op == "<>"
            return _compare_values(op, left_key[1], target_key[1])
        return crit.matches(cell_val)

    return _match


def _make_field_criterion(value, calc):
    """Build a criterion matcher for a database column using Excel D* rules."""
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        expected_code = value.code
        return lambda cell_val, code=expected_code: isinstance(cell_val, FormulaError) and cell_val.code == code

    if type(value) is str:
        if value == "=":
            return db_criterion("=", calc)
        op_match = _CRITERIA_OP.match(value)
        if op_match:
            crit = db_criterion(value, calc)
            if crit.kind == "number":
                return _wrap_numeric_criterion(crit)
            if crit.kind == "text" and not crit.wildcards and op_match[2]:
                parsed = _try_parse_temporal(op_match[2])
                if parsed is not None:
                    return _wrap_temporal_text_criterion(crit, parsed)
            return crit
        if NUMBER_TEXT.fullmatch(value.strip()):
            crit = Criterion(value, calc)
            return _wrap_numeric_criterion(crit)
        if _has_unescaped_wildcard(value):
            return Criterion(value, calc)
        return db_criterion(value, calc)

    if type(value) in (int, float):
        crit = db_criterion(value, calc)
        return _wrap_numeric_criterion(crit)

    return db_criterion(value, calc)


def _eval_computed_formula(calc, source: str, row_offset: int, crit_sheet: str) -> bool:
    """Evaluate a computed criteria formula translated to a record row offset."""
    calc.check()
    try:
        shifted = source if row_offset == 0 else translate(source, row_offset, 0)
        tree = Parser(shifted[1:]).parse()
        result = calc.deref_scalar(calc.evaluate(tree, crit_sheet))
    except FormulaError as error:
        if error.code not in CELL_ERRORS:
            raise
        return False
    return type(result) is bool and result is True


def _resolve_database(calc, node, sheet):
    scope = calc.range_geometry(node, sheet)
    db_sheet, r1, c1, r2, c2 = scope
    if r2 - r1 + 1 < 2:
        raise FormulaError("#VALUE!", "Database range must include a header row and at least one record row")
    header_to_col: dict[str, int] = {}
    for _, col, value in calc.stored((db_sheet, r1, c1, r1, c2), errors=True):
        calc.check()
        folded = _fold_header(value)
        if folded is not None and folded not in header_to_col:
            header_to_col[folded] = col - c1
    return scope, header_to_col


def _resolve_field(calc, node, sheet, db_width: int, header_to_col: dict[str, int], *, allow_missing: bool) -> int | None:
    if node[0] == "missing":
        if allow_missing:
            return None
        raise FormulaError("#VALUE!", "Database field argument is required")
    value = calc.scalar_value(node, sheet)
    if value is None or type(value) is bool:
        raise FormulaError("#VALUE!", "Database field must be a column label or 1-based column index")
    if type(value) in (int, float):
        if not math.isfinite(value):
            raise FormulaError("#VALUE!", "Database field index must be finite")
        index = math.trunc(value)
        if not 1 <= index <= db_width:
            raise FormulaError("#VALUE!", "Database field index is out of range")
        return index - 1
    if isinstance(value, Temporal) or type(value) is str:
        text = scalar_text(value)
        if not text:
            raise FormulaError("#VALUE!", "Database field label cannot be empty")
        calc.text_work(text)
        col = header_to_col.get(text.casefold())
        if col is None:
            raise FormulaError("#VALUE!", f"Unknown database field: {text!r}")
        return col
    raise FormulaError("#VALUE!", "Database field must be a column label or 1-based column index")


def _resolve_criteria(calc, node, sheet, header_to_col: dict[str, int], first_data_row: int):
    crit_sheet, cr1, cc1, cr2, cc2 = calc.range_geometry(node, sheet)
    num_crit_rows = cr2 - cr1
    if num_crit_rows < 1:
        raise FormulaError("#VALUE!", "Criteria range must include a header row and at least one criteria row")

    crit_width = cc2 - cc1 + 1
    crit_col_headers: list[str | None] = [None] * crit_width
    for _, col, value in calc.stored((crit_sheet, cr1, cc1, cr1, cc2), errors=True):
        calc.check()
        folded = _fold_header(value)
        if folded is not None and folded in header_to_col:
            crit_col_headers[col - cc1] = folded

    rows_by_num: dict[int, list] = {}
    needed_header_set: set[str] = set()
    has_formula_criteria = False

    for row, col, value in calc.stored((crit_sheet, cr1 + 1, cc1, cr2, cc2), errors=True):
        calc.check()
        target_header = crit_col_headers[col - cc1]
        if target_header is not None:
            if value is None or (type(value) is str and value == ""):
                continue
            cond = _make_field_criterion(value, calc)
            rows_by_num.setdefault(row, []).append((target_header, cond))
            needed_header_set.add(target_header)
        else:
            raw = calc.read(crit_sheet, row, col)
            if raw is not None and raw.get("kind") == "formula":
                source = raw["source"]
                has_formula_criteria = True
                cond = lambda db_row, src=source, fdr=first_data_row, cs=crit_sheet: _eval_computed_formula(
                    calc, src, db_row - fdr, cs
                )
                rows_by_num.setdefault(row, []).append((_ROW_KEY, cond))
            else:
                if value is None or (type(value) is str and value == ""):
                    continue
                if isinstance(value, FormulaError):
                    if value.code not in CELL_ERRORS:
                        raise value
                    rows_by_num.setdefault(row, []).append((None, _always_false))
                elif type(value) is bool and value is True:
                    rows_by_num.setdefault(row, []).append((None, _always_true))
                else:
                    rows_by_num.setdefault(row, []).append((None, _always_false))

    if len(rows_by_num) < num_crit_rows:
        return True, [], [], False

    criteria_rows = [rows_by_num[r] for r in sorted(rows_by_num)]
    needed_headers = [(hdr, header_to_col[hdr]) for hdr in sorted(needed_header_set)]
    return False, criteria_rows, needed_headers, has_formula_criteria


def _as_db_number(value, *, ignore_errors: bool = False) -> float | None:
    if isinstance(value, FormulaError):
        if ignore_errors and value.code in CELL_ERRORS:
            return None
        raise value
    if value is None or type(value) is bool:
        return None
    if isinstance(value, Temporal):
        try:
            num = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            if ignore_errors:
                return None
            raise FormulaError("#NUM!", str(error)) from error
        if not math.isfinite(num):
            if ignore_errors:
                return None
            raise FormulaError("#NUM!", "Non-finite temporal serial")
        return _normalize_zero(num)
    if type(value) in (int, float):
        if not math.isfinite(value):
            if ignore_errors:
                return None
            raise FormulaError("#NUM!", "Non-finite numeric value")
        return _normalize_zero(float(value))
    return None


def _iter_matching_records(
    calc,
    db_scope: tuple[str, int, int, int, int],
    field_col: int | None,
    matches_all: bool,
    criteria_rows: list,
    needed_headers: list[tuple[str, int]],
    has_formula_criteria: bool,
):
    """Stream matched records as ('value', field_val) or ('empty_batch', count) in O(width) memory."""
    db_sheet, r1, c1, r2, c2 = db_scope
    data_scope = (db_sheet, r1 + 1, c1, r2, c2)
    total_records = r2 - r1

    def _row_matches(db_row: int, row_cells: dict[int, object]) -> bool:
        if matches_all:
            return True
        record: dict[object, object] = {hdr: row_cells.get(col_idx) for hdr, col_idx in needed_headers}
        if has_formula_criteria:
            record[_ROW_KEY] = db_row
        return match_db_criteria(record, criteria_rows, calc)

    current_row: int | None = None
    row_cells: dict[int, object] = {}
    seen_rows = 0
    next_expected_row = r1 + 1

    for row, col, value in calc.stored(data_scope, errors=True):
        if current_row is None:
            current_row = row
        elif row != current_row:
            if has_formula_criteria:
                while next_expected_row < current_row:
                    calc.check()
                    if _row_matches(next_expected_row, {}):
                        yield "value", None
                    next_expected_row += 1
            calc.check()
            seen_rows += 1
            if _row_matches(current_row, row_cells):
                yield "value", None if field_col is None else row_cells.get(field_col)
            next_expected_row = current_row + 1
            current_row = row
            row_cells = {}
        row_cells[col - c1] = value

    if current_row is not None:
        if has_formula_criteria:
            while next_expected_row < current_row:
                calc.check()
                if _row_matches(next_expected_row, {}):
                    yield "value", None
                next_expected_row += 1
        calc.check()
        seen_rows += 1
        if _row_matches(current_row, row_cells):
            yield "value", None if field_col is None else row_cells.get(field_col)
        next_expected_row = current_row + 1

    if has_formula_criteria:
        while next_expected_row <= r2:
            calc.check()
            if _row_matches(next_expected_row, {}):
                yield "value", None
            next_expected_row += 1
    else:
        empty_rows = total_records - seen_rows
        if empty_rows > 0:
            calc.check()
            if matches_all or match_db_criteria({}, criteria_rows, calc):
                yield "empty_batch", empty_rows


def _eval_database(calc, fn_name: str, args, sheet):
    db_scope, header_to_col = _resolve_database(calc, args[0], sheet)
    db_width = db_scope[4] - db_scope[2] + 1
    field_col = _resolve_field(
        calc,
        args[1],
        sheet,
        db_width,
        header_to_col,
        allow_missing=fn_name in ("DCOUNT", "DCOUNTA"),
    )
    matches_all, criteria_rows, needed_headers, has_formula_criteria = _resolve_criteria(
        calc, args[2], sheet, header_to_col, db_scope[1] + 1
    )
    stream = _iter_matching_records(
        calc,
        db_scope,
        field_col,
        matches_all,
        criteria_rows,
        needed_headers,
        has_formula_criteria,
    )

    if fn_name == "DCOUNT":
        count = 0
        for kind, payload in stream:
            if kind == "empty_batch":
                if field_col is None:
                    count += payload
            elif field_col is None:
                count += 1
            elif _as_db_number(payload, ignore_errors=True) is not None:
                count += 1
        return count

    if fn_name == "DCOUNTA":
        count = 0
        for kind, payload in stream:
            if kind == "empty_batch":
                if field_col is None:
                    count += payload
            elif field_col is None:
                count += 1
            elif payload is not None:
                count += 1
        return count

    if fn_name == "DGET":
        match_count = 0
        matched_val = None
        for kind, payload in stream:
            if kind == "empty_batch":
                match_count += payload
                if match_count > 1:
                    raise FormulaError("#NUM!", "DGET matched more than one record")
                matched_val = None
            else:
                match_count += 1
                if match_count > 1:
                    raise FormulaError("#NUM!", "DGET matched more than one record")
                matched_val = payload
        if match_count == 0:
            raise FormulaError("#VALUE!", "DGET matched no records")
        if isinstance(matched_val, FormulaError):
            raise matched_val
        if matched_val is None:
            return 0
        if isinstance(matched_val, Temporal):
            return matched_val
        if type(matched_val) is str:
            return bounded_text(matched_val)
        if type(matched_val) in (int, float):
            if not math.isfinite(matched_val):
                raise FormulaError("#NUM!", "Non-finite DGET result")
            return 0.0 if matched_val == 0 and type(matched_val) is float else matched_val
        return matched_val

    if fn_name in ("DSUM", "DAVERAGE"):
        count = 0
        total = 0.0
        comp = 0.0
        for kind, payload in stream:
            if kind == "empty_batch":
                continue
            num = _as_db_number(payload)
            if num is None:
                continue
            count += 1
            t = total + num
            if abs(total) >= abs(num):
                comp += (total - t) + num
            else:
                comp += (num - t) + total
            total = t
            if not math.isfinite(total + comp):
                raise FormulaError("#NUM!", fn_name + " subtotal exceeds the finite range")
        if fn_name == "DSUM":
            return 0 if count == 0 else _finite(total + comp, "DSUM exceeds the finite range")
        if count == 0:
            raise FormulaError("#DIV/0!", "DAVERAGE has no numeric values in matching records")
        return _finite((total + comp) / count, "DAVERAGE exceeds the finite range")

    if fn_name in ("DMAX", "DMIN"):
        extreme: float | None = None
        for kind, payload in stream:
            if kind == "empty_batch":
                continue
            num = _as_db_number(payload)
            if num is None:
                continue
            if extreme is None:
                extreme = num
            elif fn_name == "DMAX":
                if num > extreme:
                    extreme = num
            else:
                if num < extreme:
                    extreme = num
        return 0 if extreme is None else _normalize_zero(extreme)

    if fn_name == "DPRODUCT":
        count = 0
        product = 1.0
        for kind, payload in stream:
            if kind == "empty_batch":
                continue
            num = _as_db_number(payload)
            if num is None:
                continue
            count += 1
            product *= num
            if not math.isfinite(product):
                raise FormulaError("#NUM!", "DPRODUCT exceeds the finite range")
        return 0 if count == 0 else _normalize_zero(product)

    # Statistical moments: DVAR, DVARP, DSTDEV, DSTDEVP via Welford's algorithm
    n = 0
    mean = 0.0
    m2 = 0.0
    for kind, payload in stream:
        if kind == "empty_batch":
            continue
        num = _as_db_number(payload)
        if num is None:
            continue
        n += 1
        delta = num - mean
        mean += delta / n
        delta2 = num - mean
        m2 += delta * delta2
        if not (math.isfinite(mean) and math.isfinite(m2)):
            raise FormulaError("#NUM!", fn_name + " exceeds the finite range")

    is_sample = fn_name in ("DVAR", "DSTDEV")
    if is_sample:
        if n < 2:
            raise FormulaError("#DIV/0!", fn_name + " requires at least two numeric values")
        variance = max(0.0, m2) / (n - 1)
    else:
        if n < 1:
            raise FormulaError("#DIV/0!", fn_name + " requires at least one numeric value")
        variance = max(0.0, m2) / n

    if fn_name in ("DSTDEV", "DSTDEVP"):
        return _finite(math.sqrt(variance), fn_name + " exceeds the finite range")
    return _finite(variance, fn_name + " exceeds the finite range")


# ---------------------------------------------------------------------------
# Catalog metadata fixtures & function registrations (12 functions)
# ---------------------------------------------------------------------------

_DB_COMMON_RULES = (
    "database is a rectangular range with column headers in row 1 and records in rows 2..N (#VALUE! if fewer than 2 rows). "
    "criteria is a rectangular range with headers in row 1 and OR-ed criteria rows in rows 2..M whose non-blank cells are AND-ed "
    "(an all-blank criteria row matches every record). Bare text criteria match as case-insensitive prefixes unless prefixed with "
    "'=' (exact), an operator (<, >, <=, >=, <>), or wildcards (*, ?, ~); non-matching or blank criteria headers evaluate "
    "computed boolean formulas relative to the first record row. Shared calculation budgets and #CYCLE!/#LIMIT! propagation apply."
)

_DB_TABLE_INPUTS = [
    {"row": 1, "col": 2, "source": "Tree", "kind": "text"},
    {"row": 1, "col": 3, "source": "Yield", "kind": "text"},
    {"row": 2, "col": 2, "source": "Apple", "kind": "text"},
    {"row": 2, "col": 3, "source": "10"},
    {"row": 3, "col": 2, "source": "Apple", "kind": "text"},
    {"row": 3, "col": 3, "source": "20"},
    {"row": 4, "col": 2, "source": "Pear", "kind": "text"},
    {"row": 4, "col": 3, "source": "15"},
    {"row": 5, "col": 2, "source": "Apple", "kind": "text"},
    {"row": 5, "col": 3, "source": "30"},
]

_APPLE_CRITERIA_INPUTS = _DB_TABLE_INPUTS + [
    {"row": 1, "col": 5, "source": "Tree", "kind": "text"},
    {"row": 2, "col": 5, "source": "Apple", "kind": "text"},
]

_PEAR_CRITERIA_INPUTS = _DB_TABLE_INPUTS + [
    {"row": 1, "col": 5, "source": "Tree", "kind": "text"},
    {"row": 2, "col": 5, "source": "Pear", "kind": "text"},
]

_APPLE_LE20_CRITERIA_INPUTS = _DB_TABLE_INPUTS + [
    {"row": 1, "col": 5, "source": "Tree", "kind": "text"},
    {"row": 1, "col": 6, "source": "Yield", "kind": "text"},
    {"row": 2, "col": 5, "source": "Apple", "kind": "text"},
    {"row": 2, "col": 6, "source": "<=20", "kind": "text"},
]


@register_function(
    "DAVERAGE",
    min_args=3,
    max_args=3,
    signature="DAVERAGE(database, field, criteria)",
    summary="Return the arithmetic mean of numeric field values in matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Returns #DIV/0! when no matching records contain numeric field values. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DAVERAGE(B1:C5,"Yield",E1:E2)', 20, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_daverage(calc, args, sheet):
    return _eval_database(calc, "DAVERAGE", args, sheet)


@register_function(
    "DCOUNT",
    min_args=3,
    max_args=3,
    signature="DCOUNT(database, [field], criteria)",
    summary="Count matching database records containing numeric values in a field (or all matching records when field is omitted).",
    rules=(
        "field is a 1-based column index, case-insensitive header label, or omitted (DCOUNT(db, , crit)) to count all matching records "
        "(#VALUE! if invalid). When field is given, only finite numeric and temporal values are counted; blanks, text, booleans, and "
        "ordinary cell errors are ignored. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DCOUNT(B1:C5,"Yield",E1:E2)', 3, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dcount(calc, args, sheet):
    return _eval_database(calc, "DCOUNT", args, sheet)


@register_function(
    "DCOUNTA",
    min_args=3,
    max_args=3,
    signature="DCOUNTA(database, [field], criteria)",
    summary="Count matching database records with non-blank values in a field (or all matching records when field is omitted).",
    rules=(
        "field is a 1-based column index, case-insensitive header label, or omitted (DCOUNTA(db, , crit)) to count all matching records "
        "(#VALUE! if invalid). When field is given, all non-blank values (numbers, text including empty text, booleans, temporals, "
        "and ordinary cell errors) are counted. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DCOUNTA(B1:C5,"Tree",E1:E2)', 3, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dcounta(calc, args, sheet):
    return _eval_database(calc, "DCOUNTA", args, sheet)


@register_function(
    "DGET",
    min_args=3,
    max_args=3,
    signature="DGET(database, field, criteria)",
    summary="Extract a single field value from the unique database record matching criteria.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Returns #VALUE! if zero records match, #NUM! if more than one record matches, 0 if the single matched cell is blank, "
        "or the exact cell value (propagating any error in that cell). " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DGET(B1:C5,"Yield",E1:E2)', 15, _PEAR_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dget(calc, args, sheet):
    return _eval_database(calc, "DGET", args, sheet)


@register_function(
    "DMAX",
    min_args=3,
    max_args=3,
    signature="DMAX(database, field, criteria)",
    summary="Return the largest numeric field value among matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Returns 0 when no matching records contain numeric field values. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DMAX(B1:C5,"Yield",E1:E2)', 30, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dmax(calc, args, sheet):
    return _eval_database(calc, "DMAX", args, sheet)


@register_function(
    "DMIN",
    min_args=3,
    max_args=3,
    signature="DMIN(database, field, criteria)",
    summary="Return the smallest numeric field value among matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Returns 0 when no matching records contain numeric field values. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DMIN(B1:C5,"Yield",E1:E2)', 10, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dmin(calc, args, sheet):
    return _eval_database(calc, "DMIN", args, sheet)


@register_function(
    "DPRODUCT",
    min_args=3,
    max_args=3,
    signature="DPRODUCT(database, field, criteria)",
    summary="Multiply numeric field values across matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Returns 0 when no matching records contain numeric field values; #NUM! on finite overflow. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DPRODUCT(B1:C5,"Yield",E1:E2)', 6000, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dproduct(calc, args, sheet):
    return _eval_database(calc, "DPRODUCT", args, sheet)


@register_function(
    "DSTDEV",
    min_args=3,
    max_args=3,
    signature="DSTDEV(database, field, criteria)",
    summary="Estimate sample standard deviation of numeric field values in matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Uses n-1 denominator; returns #DIV/0! when fewer than 2 numeric values match. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DSTDEV(B1:C5,"Yield",E1:E2)', 10, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dstdev(calc, args, sheet):
    return _eval_database(calc, "DSTDEV", args, sheet)


@register_function(
    "DSTDEVP",
    min_args=3,
    max_args=3,
    signature="DSTDEVP(database, field, criteria)",
    summary="Compute population standard deviation of numeric field values in matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Uses n denominator; returns #DIV/0! when 0 numeric values match. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DSTDEVP(B1:C5,"Yield",E1:F2)', 5, _APPLE_LE20_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dstdevp(calc, args, sheet):
    return _eval_database(calc, "DSTDEVP", args, sheet)


@register_function(
    "DSUM",
    min_args=3,
    max_args=3,
    signature="DSUM(database, field, criteria)",
    summary="Sum numeric field values across matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Returns 0 when no matching records contain numeric field values. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DSUM(B1:C5,"Yield",E1:E2)', 60, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dsum(calc, args, sheet):
    return _eval_database(calc, "DSUM", args, sheet)


@register_function(
    "DVAR",
    min_args=3,
    max_args=3,
    signature="DVAR(database, field, criteria)",
    summary="Estimate sample variance of numeric field values in matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Uses n-1 denominator; returns #DIV/0! when fewer than 2 numeric values match. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DVAR(B1:C5,"Yield",E1:E2)', 100, _APPLE_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dvar(calc, args, sheet):
    return _eval_database(calc, "DVAR", args, sheet)


@register_function(
    "DVARP",
    min_args=3,
    max_args=3,
    signature="DVARP(database, field, criteria)",
    summary="Compute population variance of numeric field values in matching database records.",
    rules=(
        "field is a 1-based column index or case-insensitive header label (#VALUE! if invalid or omitted). "
        "Non-numeric field values are ignored; errors in matching field cells propagate. "
        "Uses n denominator; returns #DIV/0! when 0 numeric values match. " + _DB_COMMON_RULES
    ),
    category="Database",
    example=('=DVARP(B1:C5,"Yield",E1:F2)', 25, _APPLE_LE20_CRITERIA_INPUTS),
    dynamic_precedents=True,
    takes_refs=True,
    array_lifting=False,
)
def fn_dvarp(calc, args, sheet):
    return _eval_database(calc, "DVARP", args, sheet)
