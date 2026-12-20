# SPDX-License-Identifier: GPL-3.0-only
"""Native format v15 data validation rules, transactional enforcement, audit, and structural transforms.

Validation rules are stored per sheet as plain UTF-8 JSON inside ``dh_objects`` with zero DDL:
- ``namespace = 'data_validation'``
- ``id = 'rules'``
- ``payload = '{"rules": [...]}'`` (row deleted when a sheet has no rules)

Enforcement runs inside ``Workbook.execute`` after Python ``on_change`` hooks complete and before
``COMMIT``, ensuring strict ``stop`` parity across all managed cell-writing paths while keeping
``warning`` and ``information`` rules non-blocking and direct SQLite access callback-free.
"""

from bisect import bisect_left
import copy
import heapq
import json
import math
import time
import uuid

from . import geometry
from .engine import (
    CELL_ERRORS,
    MAX_CELLS,
    MAX_COLS,
    MAX_ROWS,
    EngineError,
    boolean,
    encoded,
    input_signature,
    integer,
    require,
    sql_deadline,
    typed,
    valid_uuid,
)
from .formula import (
    FormulaError,
    Unmaintainable,
    address,
    adjust_interval,
    delete_sheet_references,
    has_sheet_reference,
    move_references,
    rename_sheet_references,
    transform_structure,
)
from .formulas.arrays import ArrayValue
from .formulas.evaluator import RangeValue
from .formulas.parser import Parser
from .formulas.refs import ReferenceValue, translate
from .temporal import Temporal, import_temporal, to_serial

FORMAT_VERSION = 15
NAMESPACE = "data_validation"
OBJECT_ID = "rules"

ACTIONS = frozenset({"validation_set", "validation_delete"})
UNDO_LABELS = {
    "validation_set": "Set data validation",
    "validation_delete": "Remove data validation",
}

TYPES = frozenset({"any", "whole", "decimal", "list", "date", "time", "text_length", "custom"})
OPERATOR_REQUIRED_TYPES = frozenset({"whole", "decimal", "date", "time", "text_length"})
BINARY_OPERATORS = frozenset({"between", "not_between"})
UNARY_OPERATORS = frozenset({
    "equal",
    "not_equal",
    "greater_than",
    "less_than",
    "greater_than_or_equal",
    "less_than_or_equal",
})
OPERATORS = BINARY_OPERATORS | UNARY_OPERATORS
ERROR_STYLES = frozenset({"stop", "warning", "information"})

MAX_RULES_PER_SHEET = 1_024
MAX_RULES_PER_WORKBOOK = 8_192
MAX_RANGES_PER_RULE = 256
MAX_PAYLOAD_BYTES = 512 * 1024
MAX_FORMULA_CHARS = 8_192
MAX_PROMPT_TITLE_CHARS = 64
MAX_PROMPT_CHARS = 1_024
MAX_ERROR_TITLE_CHARS = 64
MAX_ERROR_CHARS = 1_024
MAX_LIST_CHOICES = 1_000
MAX_LIST_RANGE_CELLS = 10_000
MAX_REPORTED_VIOLATIONS = 100
MAX_AUDIT_LIMIT = 1_000
MAX_BLANK_AUDIT_CELLS = 10_000
_MAX_WORK_RECTS = MAX_RANGES_PER_RULE * 8

_RULE_FIELDS = frozenset({
    "id",
    "ranges",
    "anchor",
    "type",
    "operator",
    "formula1",
    "formula2",
    "allow_blank",
    "show_dropdown",
    "show_input_message",
    "prompt_title",
    "prompt",
    "show_error_message",
    "error_style",
    "error_title",
    "error",
})


def _is_canonical_uuid(value):
    return isinstance(value, str) and valid_uuid(value) and str(uuid.UUID(value)) == value


def _has_control(text):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _has_multiline_control(text):
    return any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in text)


def _normalize_multiline(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _ranges_disjoint(ranges):
    """Validate sorted 1-based [r1, c1, r2, c2] ranges are pairwise disjoint in O(M log M)."""
    active_cols = []
    expire = []
    for r1, c1, r2, c2 in ranges:
        while expire and expire[0][0] < r1:
            er2, ec1, ec2 = heapq.heappop(expire)
            pos = bisect_left(active_cols, (ec1, ec2, er2))
            if pos < len(active_cols) and active_cols[pos] == (ec1, ec2, er2):
                del active_cols[pos]
        pos = bisect_left(active_cols, (c1, 0, 0))
        if pos > 0 and active_cols[pos - 1][1] >= c1:
            return False
        if pos < len(active_cols) and active_cols[pos][0] <= c2:
            return False
        active_cols.insert(pos, (c1, c2, r2))
        heapq.heappush(expire, (r2, c1, c2))
    return True


def _parse_range_item(item, *, stored=False, code="INVALID_VALIDATION", status=400):
    if isinstance(item, dict) and not stored:
        require(not (set(item) - {"r1", "c1", "r2", "c2"}), code, "Range object must contain only r1, c1, r2, c2", status)
        coords = (item.get("r1"), item.get("c1"), item.get("r2"), item.get("c2"))
    elif isinstance(item, (list, tuple)) and len(item) == 4:
        coords = tuple(item)
    else:
        raise EngineError(code, "Validation range must be [r1, c1, r2, c2]", status)
    r1, c1, r2, c2 = coords
    for coord in (r1, c1, r2, c2):
        require(type(coord) is int, code, "Validation range coordinates must be integers", status)
    require(
        1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS,
        code,
        "Validation range coordinates are outside the supported grid",
        status,
    )
    return [r1, c1, r2, c2]


def subtract_rect(rect, cut):
    """Subtract rectangle ``cut`` from ``rect`` (both [r1, c1, r2, c2]), returning 0..4 disjoint rects."""
    ar1, ac1, ar2, ac2 = rect
    br1, bc1, br2, bc2 = cut
    if ar2 < br1 or br2 < ar1 or ac2 < bc1 or bc2 < ac1:
        return [list(rect)]
    ir1, ic1 = max(ar1, br1), max(ac1, bc1)
    ir2, ic2 = min(ar2, br2), min(ac2, bc2)
    out = []
    if ar1 < ir1:
        out.append([ar1, ac1, ir1 - 1, ac2])
    if ir2 < ar2:
        out.append([ir2 + 1, ac1, ar2, ac2])
    if ac1 < ic1:
        out.append([ir1, ac1, ir2, ic1 - 1])
    if ic2 < ac2:
        out.append([ir1, ic2 + 1, ir2, ac2])
    return out


def coalesce_rects(rects):
    """Sort and coalesce adjacent exact-matching disjoint rectangles."""
    if not rects:
        return []
    current = sorted([list(r) for r in rects], key=lambda x: (x[0], x[1], x[2], x[3]))
    # Remove exact duplicates.
    dedup = []
    for r in current:
        if not dedup or dedup[-1] != r:
            dedup.append(r)
    current = dedup
    changed = True
    while changed and len(current) > 1:
        changed = False
        # Horizontal merge: same (r1, r2) and adjacent columns.
        current.sort(key=lambda x: (x[0], x[2], x[1], x[3]))
        merged = [current[0]]
        for r in current[1:]:
            prev = merged[-1]
            if prev[0] == r[0] and prev[2] == r[2] and prev[3] + 1 == r[1]:
                prev[3] = r[3]
                changed = True
            else:
                merged.append(r)
        # Vertical merge: same (c1, c2) and adjacent rows.
        merged.sort(key=lambda x: (x[1], x[3], x[0], x[2]))
        vmerged = [merged[0]]
        for r in merged[1:]:
            prev = vmerged[-1]
            if prev[1] == r[1] and prev[3] == r[3] and prev[2] + 1 == r[0]:
                prev[2] = r[2]
                changed = True
            else:
                vmerged.append(r)
        current = vmerged
    current.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
    return current


def normalize_union_rects(rects):
    """Turn arbitrary possibly-overlapping rectangles into sorted pairwise-disjoint coalesced rectangles."""
    disjoint = []
    for raw in rects:
        pieces = [list(raw)]
        for existing in disjoint:
            next_pieces = []
            for p in pieces:
                next_pieces.extend(subtract_rect(p, existing))
                require(len(next_pieces) <= _MAX_WORK_RECTS, "LIMIT",
                        f"Validation range union exceeds {MAX_RANGES_PER_RULE} disjoint ranges")
            pieces = next_pieces
            if not pieces:
                break
        disjoint.extend(pieces)
        if len(disjoint) > MAX_RANGES_PER_RULE * 2:
            disjoint = coalesce_rects(disjoint)
        require(len(disjoint) <= _MAX_WORK_RECTS, "LIMIT",
                f"Validation range union exceeds {MAX_RANGES_PER_RULE} disjoint ranges")
    return coalesce_rects(disjoint)


def _parse_numeric_literal(text):
    """Parse a finite numeric literal string, returning float or None."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    try:
        val = float(stripped)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _parse_date_literal(text):
    """Parse an ISO date/datetime literal or finite Excel serial number into a float day number, or None."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    num = _parse_numeric_literal(stripped)
    if num is not None:
        return float(math.floor(num))
    for kind in ("date", "datetime"):
        try:
            t = import_temporal(stripped, kind)
            return float(math.floor(to_serial(t, system="1900")))
        except ValueError:
            pass
    return None


def _parse_time_literal(text):
    """Parse an ISO time literal or finite fractional-day serial into float [0, 1), or None."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None
    num = _parse_numeric_literal(stripped)
    if num is not None:
        return num
    try:
        t = import_temporal(stripped, "time")
        return to_serial(t, system="1900")
    except ValueError:
        return None


def _validate_optional_text(value, field, max_len, *, multiline=False, code="INVALID_VALIDATION", status=400):
    if value is None:
        return None
    require(isinstance(value, str), code, f"{field} must be text or null", status)
    if multiline:
        require(not _has_multiline_control(value), code, f"{field} contains invalid control characters", status)
        value = _normalize_multiline(value)
    else:
        require(not _has_control(value), code, f"{field} contains invalid control characters", status)
    require(len(value) <= max_len, code, f"{field} exceeds {max_len} characters", status)
    return value


def _validate_formula_str(value, field, *, code="INVALID_VALIDATION", status=400):
    require(isinstance(value, str) and 1 <= len(value) <= MAX_FORMULA_CHARS, code,
            f"{field} must be 1..{MAX_FORMULA_CHARS} characters", status)
    require(not _has_multiline_control(value), code, f"{field} contains invalid control characters", status)
    return _normalize_multiline(value)


def validate_rule(raw, *, stored=False, code=None, status=None):
    """Validate and canonicalize a single data validation rule."""
    if code is None:
        code = "INVALID_FORMAT" if stored else "INVALID_VALIDATION"
    if status is None:
        status = 409 if stored else 400
    require(isinstance(raw, dict), code, "Validation rule must be an object", status)
    require(not (set(raw) - _RULE_FIELDS), code, "Unsupported validation rule field", status)
    if stored:
        require(set(raw) == _RULE_FIELDS, code, "Stored validation rule is missing required fields", status)

    ident = raw.get("id")
    if ident is None and not stored:
        ident = str(uuid.uuid4())
    require(
        isinstance(ident, str) and valid_uuid(ident) and str(uuid.UUID(ident)) == ident,
        code,
        "Validation rule id must be a canonical lowercase UUID",
        status,
    )

    raw_ranges = raw.get("ranges")
    require(isinstance(raw_ranges, list) and len(raw_ranges) >= 1, code,
            "Validation rule requires at least one range", status)
    require(len(raw_ranges) <= MAX_RANGES_PER_RULE, "LIMIT",
            f"Validation rule exceeds {MAX_RANGES_PER_RULE} ranges", 400 if not stored else 409)
    parsed_ranges = [_parse_range_item(item, stored=stored, code=code, status=status) for item in raw_ranges]
    first_input_anchor = [parsed_ranges[0][0], parsed_ranges[0][1]]
    if stored:
        prev = None
        for r in parsed_ranges:
            key = tuple(r)
            require(prev is None or key > prev, code, "Stored validation ranges must be strictly sorted", status)
            prev = key
        require(_ranges_disjoint(parsed_ranges), code, "Stored validation ranges within a rule must be disjoint", status)
        ranges = parsed_ranges
    else:
        ranges = normalize_union_rects(parsed_ranges)
        require(1 <= len(ranges) <= MAX_RANGES_PER_RULE, "LIMIT",
                f"Validation rule exceeds {MAX_RANGES_PER_RULE} disjoint ranges", 400)

    raw_anchor = raw.get("anchor")
    if raw_anchor is None and not stored:
        anchor = first_input_anchor
    elif isinstance(raw_anchor, dict) and not stored:
        require(set(raw_anchor) == {"row", "col"}, code, "Anchor must contain row and col", status)
        ar, ac = raw_anchor.get("row"), raw_anchor.get("col")
        require(type(ar) is int and type(ac) is int and 1 <= ar <= MAX_ROWS and 1 <= ac <= MAX_COLS,
                code, "Invalid validation anchor coordinates", status)
        anchor = [ar, ac]
    elif isinstance(raw_anchor, (list, tuple)) and len(raw_anchor) == 2:
        ar, ac = raw_anchor
        require(type(ar) is int and type(ac) is int and 1 <= ar <= MAX_ROWS and 1 <= ac <= MAX_COLS,
                code, "Invalid validation anchor coordinates", status)
        anchor = [ar, ac]
    else:
        raise EngineError(code, "Validation anchor must be [row, col]", status)

    rtype = raw.get("type")
    require(isinstance(rtype, str) and rtype in TYPES, code, f"Unsupported validation type: {rtype}", status)

    operator = raw.get("operator")
    formula1 = raw.get("formula1")
    formula2 = raw.get("formula2")

    if rtype == "any":
        require(operator is None, code, "Validation type 'any' does not accept an operator", status)
        require(formula1 is None and formula2 is None, code, "Validation type 'any' does not accept formulas", status)
    elif rtype == "list":
        require(operator is None, code, "Validation type 'list' does not accept an operator", status)
        require(formula2 is None, code, "Validation type 'list' does not accept formula2", status)
        formula1 = _validate_formula_str(formula1, "formula1", code=code, status=status)
        if not formula1.startswith("="):
            if not (len(formula1) >= 2 and formula1[0] == '"' and formula1[-1] == '"'):
                require(not stored, code, "Stored inline lists must be quoted", status)
                quoted = '"' + formula1 + '"'
                require(len(quoted) <= MAX_FORMULA_CHARS, code,
                        f"formula1 exceeds {MAX_FORMULA_CHARS} characters", status)
                formula1 = quoted
    elif rtype == "custom":
        require(operator is None, code, "Validation type 'custom' does not accept an operator", status)
        require(formula2 is None, code, "Validation type 'custom' does not accept formula2", status)
        formula1 = _validate_formula_str(formula1, "formula1", code=code, status=status)
        if not formula1.startswith("="):
            require(not stored, code, "Stored custom validations must start with '='", status)
            prefixed = "=" + formula1
            require(len(prefixed) <= MAX_FORMULA_CHARS, code,
                    f"formula1 exceeds {MAX_FORMULA_CHARS} characters", status)
            formula1 = prefixed
    else:
        # whole, decimal, date, time, text_length
        require(isinstance(operator, str) and operator in OPERATORS, code,
                f"Validation type '{rtype}' requires a valid operator", status)
        formula1 = _validate_formula_str(formula1, "formula1", code=code, status=status)
        if operator in BINARY_OPERATORS:
            formula2 = _validate_formula_str(formula2, "formula2", code=code, status=status)
        else:
            require(formula2 is None, code, f"Operator '{operator}' does not accept formula2", status)
        for fname, fval in (("formula1", formula1), ("formula2", formula2)):
            if fval is None or fval.startswith("="):
                continue
            if rtype in ("whole", "decimal", "text_length"):
                require(_parse_numeric_literal(fval) is not None, code,
                        f"{fname} must be a finite number or formula starting with '='", status)
            elif rtype == "date":
                require(_parse_date_literal(fval) is not None, code,
                        f"{fname} must be an ISO date, Excel serial, or formula starting with '='", status)
            elif rtype == "time":
                require(_parse_time_literal(fval) is not None, code,
                        f"{fname} must be an ISO time, Excel serial, or formula starting with '='", status)

    allow_blank = raw.get("allow_blank", True)
    show_dropdown = raw.get("show_dropdown", True)
    show_input_message = raw.get("show_input_message", False)
    show_error_message = raw.get("show_error_message", True)
    for bname, bval in (
        ("allow_blank", allow_blank),
        ("show_dropdown", show_dropdown),
        ("show_input_message", show_input_message),
        ("show_error_message", show_error_message),
    ):
        require(type(bval) is bool, code, f"{bname} must be boolean", status)

    error_style = raw.get("error_style", "stop")
    require(isinstance(error_style, str) and error_style in ERROR_STYLES, code,
            f"Unsupported error_style: {error_style}", status)

    prompt_title = _validate_optional_text(raw.get("prompt_title"), "prompt_title", MAX_PROMPT_TITLE_CHARS,
                                           multiline=False, code=code, status=status)
    prompt = _validate_optional_text(raw.get("prompt"), "prompt", MAX_PROMPT_CHARS,
                                     multiline=True, code=code, status=status)
    error_title = _validate_optional_text(raw.get("error_title"), "error_title", MAX_ERROR_TITLE_CHARS,
                                          multiline=False, code=code, status=status)
    error = _validate_optional_text(raw.get("error"), "error", MAX_ERROR_CHARS,
                                    multiline=True, code=code, status=status)

    return {
        "id": ident,
        "ranges": ranges,
        "anchor": anchor,
        "type": rtype,
        "operator": operator,
        "formula1": formula1,
        "formula2": formula2,
        "allow_blank": allow_blank,
        "show_dropdown": show_dropdown,
        "show_input_message": show_input_message,
        "prompt_title": prompt_title,
        "prompt": prompt,
        "show_error_message": show_error_message,
        "error_style": error_style,
        "error_title": error_title,
        "error": error,
    }


def validate_sheet_payload(value, *, stored=True, code="INVALID_FORMAT", status=409, check_bytes=True):
    """Validate a stored or candidate ``dh_objects(data_validation, rules)`` payload."""
    require(isinstance(value, dict) and set(value) == {"rules"}, code,
            "Data validation metadata must contain only 'rules'", status)
    raw_rules = value["rules"]
    require(isinstance(raw_rules, list), code, "Data validation rules must be a list", status)
    require(len(raw_rules) <= MAX_RULES_PER_SHEET, "LIMIT",
            f"A sheet holds at most {MAX_RULES_PER_SHEET:,} data validation rules")
    seen_ids = set()
    normalized = []
    for raw in raw_rules:
        rule = validate_rule(raw, stored=stored, code=code, status=status)
        require(rule["id"] not in seen_ids, code, f"Duplicate validation rule id: {rule['id']}", status)
        seen_ids.add(rule["id"])
        normalized.append(rule)
    out = {"rules": normalized}
    if check_bytes:
        require(len(encoded(out).encode()) <= MAX_PAYLOAD_BYTES, "LIMIT",
                f"Sheet data validation metadata exceeds {MAX_PAYLOAD_BYTES // 1024} KiB")
    return out


def validate_workbook(db):
    """Verify workbook-wide uniqueness of validation rule IDs and total rule count."""
    seen_ids = set()
    total = 0
    for (payload,) in db.execute(
        "SELECT payload FROM dh_objects WHERE namespace=? AND id=?",
        (NAMESPACE, OBJECT_ID),
    ):
        data = json.loads(payload)
        for rule in data.get("rules", ()):
            rid = rule["id"]
            require(rid not in seen_ids, "INVALID_FORMAT",
                    f"Duplicate validation rule id across sheets: {rid}", 409)
            seen_ids.add(rid)
            total += 1
            require(total <= MAX_RULES_PER_WORKBOOK, "LIMIT",
                    f"Workbook exceeds {MAX_RULES_PER_WORKBOOK:,} data validation rules")


def sheet_rules(db, sheet_id):
    """Return the validated rule list for ``sheet_id`` (empty list if none)."""
    row = db.execute(
        "SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
        (NAMESPACE, sheet_id, OBJECT_ID),
    ).fetchone()
    if row is None:
        return []
    return json.loads(row[0]).get("rules", [])


def has_any_validations(db):
    """Fast O(1) check whether the workbook has any stored data validation rules."""
    version = db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < FORMAT_VERSION:
        return False
    return db.execute(
        "SELECT 1 FROM dh_objects WHERE namespace=? AND id=? LIMIT 1",
        (NAMESPACE, OBJECT_ID),
    ).fetchone() is not None


def _store_sheet_rules(book, sheet_id, rules, *, check_workbook=True):
    """Persist ``rules`` for ``sheet_id`` (deleting row when empty) with v15 upgrade and Undo tracking."""
    if not rules:
        return geometry.store_object(book, NAMESPACE, sheet_id, OBJECT_ID, None, require_v10=False)
    payload = validate_sheet_payload({"rules": rules}, stored=True, code="INVALID_VALIDATION", status=400)
    changed = geometry.store_object(
        book,
        NAMESPACE,
        sheet_id,
        OBJECT_ID,
        payload,
        require_v10=False,
        require_v15=True,
    )
    if check_workbook:
        validate_workbook(book.db)
    return changed


class SheetValidationIndex:
    """Fast per-sheet coordinate lookup over validation rules (last-matching-rule wins)."""

    def __init__(self, rules):
        self.rules = list(rules)
        self._boxes = []
        for rule in self.rules:
            rs = rule["ranges"]
            min_r = min(r[0] for r in rs)
            min_c = min(r[1] for r in rs)
            max_r = max(r[2] for r in rs)
            max_c = max(r[3] for r in rs)
            self._boxes.append((min_r, min_c, max_r, max_c, rule))

    def __bool__(self):
        return bool(self._boxes)

    def rule_for(self, row, col):
        for min_r, min_c, max_r, max_c, rule in reversed(self._boxes):
            if min_r <= row <= max_r and min_c <= col <= max_c:
                for r1, c1, r2, c2 in rule["ranges"]:
                    if r1 <= row <= r2 and c1 <= col <= c2:
                        return rule
        return None


def _carve_from_rules(rules, cut_rects, *, skip_id=None):
    """Carve ``cut_rects`` out of every rule in ``rules`` (except ``skip_id``), dropping empty rules."""
    out = []
    for rule in rules:
        if skip_id is not None and rule["id"] == skip_id:
            continue
        remaining = [list(r) for r in rule["ranges"]]
        for cut in cut_rects:
            next_rem = []
            for r in remaining:
                next_rem.extend(subtract_rect(r, cut))
                require(len(next_rem) <= _MAX_WORK_RECTS, "LIMIT",
                        f"Carving validation range exceeds {MAX_RANGES_PER_RULE} disjoint ranges")
            remaining = next_rem
            if len(remaining) > MAX_RANGES_PER_RULE * 2:
                remaining = coalesce_rects(remaining)
            if not remaining:
                break
        if not remaining:
            continue
        coalesced = coalesce_rects(remaining)
        require(len(coalesced) <= MAX_RANGES_PER_RULE, "LIMIT",
                f"Carving validation range exceeds {MAX_RANGES_PER_RULE} disjoint ranges")
        updated = copy.deepcopy(rule)
        updated["ranges"] = coalesced
        out.append(updated)
    return out


# ---------------------------------------------------------------------------
# Managed CRUD operations (validation_set / validation_delete)
# ---------------------------------------------------------------------------

def mutate(book, request):
    """Execute ``validation_set`` or ``validation_delete`` inside ``Workbook.execute``."""
    action = request["action"]
    sheet_id = book.sheet(request.get("sheet", "Sheet1"))
    existing = sheet_rules(book.db, sheet_id)

    if action == "validation_set":
        allowed_req = _RULE_FIELDS | {"action", "sheet", "operation_id", "expected_state", "label"}
        require(not (set(request) - allowed_req), "INVALID_ARGUMENT", "Unsupported validation_set parameter")
        rule_input = {k: v for k, v in request.items() if k in _RULE_FIELDS}
        rule = validate_rule(rule_input, stored=False)
        # Ensure rule ID does not collide with a rule on a different sheet.
        for other_sid, other_payload in book.db.execute(
            "SELECT sheet_id, payload FROM dh_objects WHERE namespace=? AND id=? AND sheet_id<>?",
            (NAMESPACE, OBJECT_ID, sheet_id),
        ):
            for other_rule in json.loads(other_payload).get("rules", ()):
                require(other_rule["id"] != rule["id"], "INVALID_VALIDATION",
                        f"Validation rule id already exists on another sheet: {rule['id']}")
        carved = _carve_from_rules(existing, rule["ranges"], skip_id=rule["id"])
        carved.append(rule)
        require(len(carved) <= MAX_RULES_PER_SHEET, "LIMIT",
                f"A sheet holds at most {MAX_RULES_PER_SHEET:,} data validation rules")
        _store_sheet_rules(book, sheet_id, carved)
        return {"validation": rule}

    if action == "validation_delete":
        allowed_req = {"action", "sheet", "id", "r1", "c1", "r2", "c2", "operation_id", "expected_state", "label"}
        require(not (set(request) - allowed_req), "INVALID_ARGUMENT", "Unsupported validation_delete parameter")
        has_id = "id" in request
        has_rect = any(k in request for k in ("r1", "c1", "r2", "c2"))
        require(has_id ^ has_rect, "INVALID_ARGUMENT",
                "validation_delete requires either 'id' or a rectangle (r1, c1, r2, c2)")
        if has_id:
            rid = request.get("id")
            require(_is_canonical_uuid(rid), "INVALID_ARGUMENT", "Invalid validation rule id")
            remaining = [r for r in existing if r["id"] != rid]
            deleted_count = len(existing) - len(remaining)
            require(deleted_count > 0, "NOT_FOUND", f"Validation rule not found: {rid}", 404)
            _store_sheet_rules(book, sheet_id, remaining, check_workbook=False)
            return {"deleted": deleted_count}
        r1 = integer(request.get("r1"), 1, MAX_ROWS, "r1")
        c1 = integer(request.get("c1"), 1, MAX_COLS, "c1")
        r2 = integer(request.get("r2"), r1, MAX_ROWS, "r2")
        c2 = integer(request.get("c2"), c1, MAX_COLS, "c2")
        before_json = encoded(existing)
        remaining = _carve_from_rules(existing, [[r1, c1, r2, c2]])
        changed = encoded(remaining) != before_json
        if changed:
            _store_sheet_rules(book, sheet_id, remaining, check_workbook=False)
        return {"deleted": len(existing) - len(remaining), "cleared_range": changed}

    raise EngineError("UNSUPPORTED_OPERATION", f"Unknown validation action: {action}")


# ---------------------------------------------------------------------------
# Formula & value evaluation helpers
# ---------------------------------------------------------------------------

def _eval_rule_expr(calc, expr, sheet_id, anchor, row, col, *, prefer_areas=False):
    """Shift relative references from ``anchor`` to ``(row, col)`` and evaluate in ``sheet_id``."""
    dr, dc = row - anchor[0], col - anchor[1]
    src = expr if expr.startswith("=") else "=" + expr
    if dr != 0 or dc != 0:
        src = translate(src, dr, dc)
    tree = Parser(src[1:]).parse()
    prev_cell = calc.current_cell
    prev_count = calc.count
    calc.current_cell = (sheet_id, row, col)
    calc.count = 0
    try:
        if prefer_areas and tree[0] in ("range", "ref", "structured_ref", "union", "intersect"):
            return ReferenceValue(calc.resolve_areas(tree, sheet_id))
        return calc.evaluate(tree, sheet_id)
    finally:
        calc.current_cell = prev_cell
        calc.count = prev_count


class _UnresolvableBound(Exception):
    """Raised when a validation bound formula cannot be resolved (#LIMIT!/#CYCLE!)."""


def _check_formula_timeout(err):
    if getattr(err, "timeout", False):
        raise EngineError("TIMEOUT", "Validation formula exceeded its time budget") from err
    if err.code in ("#LIMIT!", "#CYCLE!"):
        raise _UnresolvableBound(err.code) from err


def _to_number_bound(calc, expr, sheet_id, anchor, row, col):
    """Evaluate a numeric validation bound (literal or formula). Returns float or None on error."""
    if not expr.startswith("="):
        return _parse_numeric_literal(expr)
    try:
        val = calc.deref_scalar(_eval_rule_expr(calc, expr, sheet_id, anchor, row, col))
    except FormulaError as err:
        _check_formula_timeout(err)
        return None
    if val is None:
        return 0.0
    if type(val) in (int, float) and math.isfinite(val):
        return float(val)
    return None


def _to_date_bound(calc, expr, sheet_id, anchor, row, col):
    """Evaluate a date validation bound (ISO literal, serial, or formula). Returns float day or None."""
    if not expr.startswith("="):
        return _parse_date_literal(expr)
    try:
        val = calc.deref_scalar(_eval_rule_expr(calc, expr, sheet_id, anchor, row, col))
    except FormulaError as err:
        _check_formula_timeout(err)
        return None
    if isinstance(val, Temporal):
        if val.kind in ("date", "datetime"):
            return float(math.floor(to_serial(val, system="1900")))
        return None
    if type(val) in (int, float) and math.isfinite(val):
        return float(math.floor(val))
    if isinstance(val, str):
        return _parse_date_literal(val)
    return None


def _to_time_bound(calc, expr, sheet_id, anchor, row, col):
    """Evaluate a time validation bound (ISO literal, serial, or formula). Returns float fraction or None."""
    if not expr.startswith("="):
        return _parse_time_literal(expr)
    try:
        val = calc.deref_scalar(_eval_rule_expr(calc, expr, sheet_id, anchor, row, col))
    except FormulaError as err:
        _check_formula_timeout(err)
        return None
    if isinstance(val, Temporal):
        if val.kind == "time":
            return to_serial(val, system="1900")
        if val.kind == "datetime":
            serial = to_serial(val, system="1900")
            return serial - math.floor(serial)
        return None
    if type(val) in (int, float) and math.isfinite(val):
        return float(val)
    if isinstance(val, str):
        return _parse_time_literal(val)
    return None


def _compare_operator(op, value, b1, b2=None, *, eps=0.0):
    if b1 is None:
        return False
    if op == "between":
        if b2 is None:
            return False
        return (b1 - eps) <= value <= (b2 + eps)
    if op == "not_between":
        if b2 is None:
            return False
        return value < (b1 - eps) or value > (b2 + eps)
    if op == "equal":
        return abs(value - b1) <= eps
    if op == "not_equal":
        return abs(value - b1) > eps
    if op == "greater_than":
        return value > b1 + eps
    if op == "less_than":
        return value < b1 - eps
    if op == "greater_than_or_equal":
        return value >= b1 - eps
    if op == "less_than_or_equal":
        return value <= b1 + eps
    return False


def _split_inline_list(formula1):
    """Extract string entries from an inline list literal such as '\"Open,Closed,Pending\"'."""
    inner = formula1
    if len(inner) >= 2 and inner[0] == '"' and inner[-1] == '"':
        inner = inner[1:-1]
    return inner.split(",")


def _value_display_and_kind(val):
    if val is None:
        return "", "blank"
    if isinstance(val, Temporal):
        return str(val), val.kind
    if type(val) is bool:
        return ("TRUE" if val else "FALSE"), "boolean"
    if type(val) in (int, float):
        if isinstance(val, float) and val.is_integer() and abs(val) < 1e15:
            return str(int(val)), "number"
        return str(val), "number"
    if isinstance(val, FormulaError):
        return val.code, "error"
    return str(val), "text"


def resolve_list_source(book, calc, rule, sheet_id, row, col, *, limit=None):
    """Resolve allowed list choices for a ``type == 'list'`` rule at ``(sheet_id, row, col)``.

    Returns ``(choices, truncated, source_error)`` where ``choices`` is a list of
    ``(raw_value, display_text, kind)`` tuples.
    """
    formula1 = rule["formula1"]
    if not formula1.startswith("="):
        items = _split_inline_list(formula1)
        cap = limit if limit is not None else MAX_LIST_RANGE_CELLS
        truncated = len(items) > cap
        out = [(item, item, "text") for item in items[:cap]]
        return out, truncated, None

    try:
        res = _eval_rule_expr(calc, formula1, sheet_id, rule["anchor"], row, col, prefer_areas=True)
    except FormulaError as error:
        if getattr(error, "timeout", False):
            raise EngineError("TIMEOUT", "Validation list source exceeded its time budget") from error
        return [], False, f"{error.code}: {error}"

    cap = limit if limit is not None else MAX_LIST_RANGE_CELLS
    choices = []
    truncated = False

    if isinstance(res, (RangeValue, ReferenceValue)):
        areas = (res.scope,) if isinstance(res, RangeValue) else res.areas
        if len(areas) != 1:
            return [], False, "List validation source must be a single contiguous 1D range"
        target_sid, r1, c1, r2, c2 = areas[0]
        if r1 != r2 and c1 != c2:
            return [], False, "List validation source must be a single row or single column"
        span = (r2 - r1 + 1) * (c2 - c1 + 1)
        if span <= MAX_LIST_RANGE_CELLS:
            # Evaluate every populated cell in the 1D span (so formulas and spills resolve cleanly).
            calc.ensure_spills(target_sid)
            if r1 == r2:
                coords = [(r1, c) for c in range(c1, c2 + 1)]
            else:
                coords = [(r, c1) for r in range(r1, r2 + 1)]
            for cr, cc in coords:
                raw_stored = calc.read(target_sid, cr, cc)
                spilled = calc.spilled_cells.get((target_sid, cr, cc))
                if raw_stored is None and spilled is None:
                    continue
                try:
                    val = calc.cell(target_sid, cr, cc)
                except FormulaError as err:
                    if getattr(err, "timeout", False):
                        raise EngineError("TIMEOUT", "Validation list source exceeded its time budget") from err
                    val = err
                if val is None or val == "":
                    continue
                if len(choices) >= cap:
                    truncated = True
                    break
                disp, kind = _value_display_and_kind(val)
                choices.append((val, disp, kind))
        else:
            # Sparse whole-row / whole-column list source (e.g. =Lists!$A:$A): merge stored rows and spills.
            calc.ensure_spills(target_sid)
            rows = book.db.execute(
                "SELECT row, col FROM cells WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
                "ORDER BY row, col LIMIT ?",
                (target_sid, r1, r2, c1, c2, MAX_LIST_RANGE_CELLS + 1),
            ).fetchall()
            if len(rows) > MAX_LIST_RANGE_CELLS:
                rows = rows[:MAX_LIST_RANGE_CELLS]
                truncated = True
            spilled_map = {
                (sr, sc): sval
                for sr, sc, sval in calc._spilled_in_rect(target_sid, r1, c1, r2, c2)
            }
            stored_set = set(rows)
            merged_coords = sorted(stored_set | set(spilled_map))
            if len(merged_coords) > MAX_LIST_RANGE_CELLS:
                merged_coords = merged_coords[:MAX_LIST_RANGE_CELLS]
                truncated = True
            for cr, cc in merged_coords:
                if (cr, cc) in stored_set:
                    try:
                        val = calc.cell(target_sid, cr, cc)
                    except FormulaError as err:
                        if getattr(err, "timeout", False):
                            raise EngineError("TIMEOUT", "Validation list source exceeded its time budget") from err
                        val = err
                else:
                    val = spilled_map[(cr, cc)]
                if val is None or val == "":
                    continue
                if len(choices) >= cap:
                    truncated = True
                    break
                disp, kind = _value_display_and_kind(val)
                choices.append((val, disp, kind))
        return choices, truncated, None

    if isinstance(res, ArrayValue):
        nrows = len(res.rows)
        ncols = len(res.rows[0]) if res.rows else 0
        if nrows != 1 and ncols != 1:
            return [], False, "List validation array source must be 1D"
        flat = [v for row_vals in res.rows for v in row_vals]
        for val in flat:
            if val is None or val == "":
                continue
            if len(choices) >= cap:
                truncated = True
                break
            disp, kind = _value_display_and_kind(val)
            choices.append((val, disp, kind))
        return choices, truncated, None

    if res is not None and res != "":
        disp, kind = _value_display_and_kind(res)
        choices.append((res, disp, kind))
    return choices, False, None


def _matches_list_choice(cell_val, choice_val, choice_disp):
    """Compare a cell value against one resolved list choice using Excel list semantics."""
    if isinstance(choice_val, FormulaError) or isinstance(cell_val, FormulaError):
        return isinstance(choice_val, FormulaError) and isinstance(cell_val, FormulaError) and cell_val.code == choice_val.code
    if isinstance(cell_val, str) and not isinstance(cell_val, Temporal):
        return cell_val.casefold() == choice_disp.casefold()
    if type(cell_val) is bool:
        if type(choice_val) is bool:
            return cell_val is choice_val
        return ("true" if cell_val else "false") == choice_disp.casefold()
    if type(cell_val) in (int, float):
        if type(choice_val) in (int, float):
            return float(cell_val) == float(choice_val)
        if isinstance(choice_val, Temporal):
            return abs(to_serial(choice_val, system="1900") - float(cell_val)) <= 1e-9
        parsed = _parse_numeric_literal(choice_disp)
        if parsed is not None:
            return float(cell_val) == parsed
        return False
    if isinstance(cell_val, Temporal):
        if isinstance(choice_val, Temporal):
            return cell_val.kind == choice_val.kind and str(cell_val) == str(choice_val)
        if type(choice_val) in (int, float):
            return abs(to_serial(cell_val, system="1900") - float(choice_val)) <= 1e-9
        return str(cell_val).casefold() == choice_disp.casefold()
    return False


def _resolve_cell_value(calc, sheet_id, row, col, raw_item):
    """Return ``(is_blank, value, error_reason)`` for a cell's stored input."""
    if raw_item is None:
        return True, None, None
    parsed = typed(raw_item)
    kind = parsed["kind"]
    if kind in ("blank", "null"):
        return True, None, None
    if kind == "unmaintained":
        return False, None, "formula_unresolvable"
    if kind == "error":
        return False, FormulaError(parsed["source"]), None
    if kind == "formula":
        try:
            val = calc.cell(sheet_id, row, col)
        except FormulaError as err:
            if getattr(err, "timeout", False):
                raise EngineError("TIMEOUT", "Validation formula exceeded its time budget") from err
            if err.code in CELL_ERRORS:
                return False, err, None
            return False, None, "formula_unresolvable"
        if val is None:
            return True, None, None
        return False, val, None
    val = parsed["value"]
    if kind == "text" and val == "":
        return True, None, None
    return False, val, None


def _evaluate_cell_with_value(book, calc, rule, sheet_id, row, col, raw_item):
    """Evaluate ``raw_item`` at ``(sheet_id, row, col)`` against ``rule``, returning ``(reason, val)``."""
    rtype = rule["type"]
    if rtype == "any":
        return None, None

    is_blank, val, resolve_err = _resolve_cell_value(calc, sheet_id, row, col, raw_item)
    if resolve_err is not None:
        return resolve_err, val

    if is_blank:
        if rule["allow_blank"]:
            return None, val
        if rtype != "custom":
            return "blank_not_allowed", val

    if rtype == "custom":
        try:
            res = calc.deref_scalar(_eval_rule_expr(calc, rule["formula1"], sheet_id, rule["anchor"], row, col))
        except FormulaError as err:
            if getattr(err, "timeout", False):
                raise EngineError("TIMEOUT", "Validation formula exceeded its time budget") from err
            if err.code in ("#LIMIT!", "#CYCLE!"):
                return "formula_unresolvable", val
            return "custom_formula_false", val
        if type(res) is bool:
            return (None if res else "custom_formula_false"), val
        if type(res) in (int, float) and math.isfinite(res):
            return (None if res != 0 else "custom_formula_false"), val
        return "custom_formula_false", val

    if isinstance(val, FormulaError):
        return "error_value_not_allowed", val

    try:
        if rtype == "whole":
            if type(val) not in (int, float) or not math.isfinite(val):
                return "not_a_whole_number", val
            if float(val) != math.trunc(float(val)):
                return "not_a_whole_number", val
            b1 = _to_number_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
            b2 = _to_number_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
            return (None if _compare_operator(rule["operator"], float(val), b1, b2) else "out_of_range"), val

        if rtype == "decimal":
            if type(val) not in (int, float) or not math.isfinite(val):
                return "not_a_number", val
            b1 = _to_number_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
            b2 = _to_number_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
            return (None if _compare_operator(rule["operator"], float(val), b1, b2) else "out_of_range"), val

        if rtype == "date":
            if isinstance(val, Temporal) and val.kind in ("date", "datetime"):
                day_num = float(math.floor(to_serial(val, system="1900")))
            elif type(val) in (int, float) and math.isfinite(val):
                day_num = float(math.floor(val))
            else:
                return "not_a_date", val
            b1 = _to_date_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
            b2 = _to_date_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
            return (None if _compare_operator(rule["operator"], day_num, b1, b2, eps=1e-9) else "date_out_of_range"), val

        if rtype == "time":
            if isinstance(val, Temporal) and val.kind == "time":
                frac = to_serial(val, system="1900")
            elif type(val) in (int, float) and math.isfinite(val):
                frac = float(val)
            else:
                return "not_a_time", val
            b1 = _to_time_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
            b2 = _to_time_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
            return (None if _compare_operator(rule["operator"], frac, b1, b2, eps=1e-9) else "time_out_of_range"), val

        if rtype == "text_length":
            disp, _ = _value_display_and_kind(val)
            length = float(len(disp))
            b1 = _to_number_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
            b2 = _to_number_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
            return (None if _compare_operator(rule["operator"], length, b1, b2) else "text_length_out_of_range"), val
    except _UnresolvableBound:
        return "formula_unresolvable", val

    if rtype == "list":
        choices, _, source_err = resolve_list_source(book, calc, rule, sheet_id, row, col)
        if source_err is not None:
            return "invalid_list_source", val
        for choice_val, choice_disp, _ in choices:
            if _matches_list_choice(val, choice_val, choice_disp):
                return None, val
        return "not_in_list", val

    return "invalid_value", val


def evaluate_cell(book, calc, rule, sheet_id, row, col, raw_item):
    """Evaluate ``raw_item`` at ``(sheet_id, row, col)`` against ``rule``.

    Returns ``None`` when valid, or a short machine-readable ``reason`` string when invalid.
    """
    reason, _ = _evaluate_cell_with_value(book, calc, rule, sheet_id, row, col, raw_item)
    return reason


def _violation_entry(sheet_id, sheet_name, row, col, rule, reason, *, val_display=None, include_value=False, val_value=None):
    entry = {
        "sheet_id": sheet_id,
        "sheet": sheet_name,
        "row": row,
        "col": col,
        "rule_id": rule["id"],
        "type": rule["type"],
        "show_error_message": rule["show_error_message"],
        "error_style": rule["error_style"],
        "error_title": rule["error_title"],
        "error": rule["error"],
        "reason": reason,
    }
    if include_value:
        entry["value"] = val_value
    if val_display is not None:
        entry["display"] = val_display
    return entry


# ---------------------------------------------------------------------------
# Post-hook / Pre-commit transactional enforcement (Owner rulings A1 & A2)
# ---------------------------------------------------------------------------

ENFORCED_ACTIONS = frozenset({
    "edit",
    "paste",
    "move",
    "fill",
    "replace_all",
    "undo",
    "redo",
    "list_edit",
    "macro_run",
})


def _is_covered_merge_cell(merges, row, col):
    if not merges:
        return False
    rng = geometry.merge_containing(merges, row, col)
    return rng is not None and (rng[0] != row or rng[1] != col)


def _validate_optional_rect(r1, c1, r2, c2):
    provided = [v is not None for v in (r1, c1, r2, c2)]
    if not any(provided):
        return None
    require(all(provided), "INVALID_ARGUMENT", "Rectangle filter requires all of r1, c1, r2, and c2")
    r1 = integer(r1, 1, MAX_ROWS, "r1")
    c1 = integer(c1, 1, MAX_COLS, "c1")
    r2 = integer(r2, r1, MAX_ROWS, "r2")
    c2 = integer(c2, c1, MAX_COLS, "c2")
    return (r1, c1, r2, c2)


def enforce_changes(book, *, action, exempt_coords=frozenset(), hook_coords=frozenset()):
    """Validate all input-changed cells in ``book.changes`` after hooks and before COMMIT.

    Raises ``EngineError('VALIDATION_FAILED', ..., 422)`` on any ``stop`` violation (rolling
    back the parent transaction atomically). Returns ``(warnings_sample, total_warnings)`` for
    ``warning`` and ``information`` violations.
    """
    enforce_all = action in ENFORCED_ACTIONS
    if not enforce_all and not hook_coords:
        return [], 0
    if not has_any_validations(book.db):
        return [], 0

    from .engine import _NON_CELL_CHANGE_KEYS
    candidates = []
    touched_sheets = set()
    for key, (before, after) in book.changes.items():
        if key[0] in _NON_CELL_CHANGE_KEYS:
            continue
        if not enforce_all and key not in hook_coords:
            continue
        if key in exempt_coords and (after is None or typed(after)["kind"] in ("blank", "null")):
            continue
        # Style-only edits (identical stored input signature) never trigger data validation.
        if input_signature(before) == input_signature(after):
            continue
        candidates.append((key, after))
        touched_sheets.add(key[0])

    if not candidates:
        return [], 0

    indices = {}
    sheet_names = {}
    sheet_merges_map = {}
    for sid in touched_sheets:
        rules = sheet_rules(book.db, sid)
        if rules:
            indices[sid] = SheetValidationIndex(rules)
            row = book.db.execute("SELECT name FROM sheets WHERE id=?", (sid,)).fetchone()
            sheet_names[sid] = row[0] if row is not None else sid
            sheet_merges_map[sid] = geometry.sheet_merges(book.db, sid)

    if not indices:
        return [], 0

    # Keep deterministic row-major order for repeatable error/warning samples.
    candidates.sort(key=lambda item: item[0])
    remaining_seconds = max(0.05, book.deadline - time.monotonic())
    calc = book.calculator(seconds=remaining_seconds, clock=book.operation_clock, transactional=True)

    stop_errors = []
    stop_count = 0
    warnings = []
    warning_count = 0

    for (sid, row, col), after in candidates:
        book.check_operation()
        idx = indices.get(sid)
        if idx is None:
            continue
        if _is_covered_merge_cell(sheet_merges_map.get(sid), row, col):
            continue
        rule = idx.rule_for(row, col)
        if rule is None:
            continue
        reason = evaluate_cell(book, calc, rule, sid, row, col, after)
        if reason is None:
            continue
        entry = _violation_entry(sid, sheet_names[sid], row, col, rule, reason)
        if rule["error_style"] == "stop":
            stop_count += 1
            if len(stop_errors) < MAX_REPORTED_VIOLATIONS:
                stop_errors.append(entry)
        else:
            warning_count += 1
            if len(warnings) < MAX_REPORTED_VIOLATIONS:
                warnings.append(entry)

    if stop_count > 0:
        first = stop_errors[0]
        detail = (first["error"] if first["show_error_message"] else None) or f"Cell {first['sheet']}!{address(first['row'], first['col'])} violates {first['type']} data validation ({first['reason']})"
        if stop_count > 1:
            detail = f"{detail} ({stop_count} validation violations)"
        raise EngineError(
            "VALIDATION_FAILED",
            detail,
            422,
            validation_errors=stop_errors,
            violation_count=stop_count,
        )

    return warnings, warning_count


# ---------------------------------------------------------------------------
# Read helpers: list rules, resolve choices, and bounded paginated audit
# ---------------------------------------------------------------------------

def _list_rules_pinned(book, *, sheet=None, row=None, col=None, rect=None, deadline=None):
    """Read validation rules inside an already-pinned BEGIN snapshot."""
    if deadline is None:
        deadline = time.monotonic() + 2.0
    state = book.state()
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if sheet is not None:
        target_sid = book.sheet(sheet)
        sheets_rows = book.db.execute("SELECT id, name FROM sheets WHERE id=?", (target_sid,)).fetchall()
    else:
        sheets_rows = book.db.execute("SELECT id, name FROM sheets ORDER BY position, id").fetchall()
    out = []
    if version >= FORMAT_VERSION:
        size = len(encoded({"state": state, "rules": []}).encode("utf-8"))
        for sid, sname in sheets_rows:
            require(time.monotonic() <= deadline, "TIMEOUT", "Validations read exceeded its time budget")
            for rule in sheet_rules(book.db, sid):
                if row is not None:
                    if not any(rr1 <= row <= rr2 and cc1 <= col <= cc2 for rr1, cc1, rr2, cc2 in rule["ranges"]):
                        continue
                elif rect is not None:
                    fr1, fc1, fr2, fc2 = rect
                    if not any(
                        not (rr2 < fr1 or fr2 < rr1 or cc2 < fc1 or fc2 < cc1)
                        for rr1, cc1, rr2, cc2 in rule["ranges"]
                    ):
                        continue
                entry = {"sheet_id": sid, "sheet": sname, **rule}
                size += len(encoded(entry).encode("utf-8")) + int(bool(out))
                require(
                    size <= 4 * 1024 * 1024,
                    "READ_LIMIT",
                    "Validations response exceeds 4 MiB; filter by sheet or range",
                )
                out.append(entry)
    return {"state": state, "rules": out}


def list_rules(book, *, sheet=None, row=None, col=None, r1=None, c1=None, r2=None, c2=None):
    """Return validation rules across the workbook or filtered by sheet/cell/rectangle."""
    if row is not None or col is not None:
        require(row is not None and col is not None, "INVALID_ARGUMENT", "Cell filter requires both row and col")
        row = integer(row, 1, MAX_ROWS, "row")
        col = integer(col, 1, MAX_COLS, "col")
    rect = _validate_optional_rect(r1, c1, r2, c2)
    require(not (row is not None and rect is not None), "INVALID_ARGUMENT",
            "Specify either row/col or r1/c1/r2/c2, not both")
    with book.lock:
        deadline = time.monotonic() + 2.0
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            with sql_deadline(book.db, deadline):
                return _list_rules_pinned(book, sheet=sheet, row=row, col=col, rect=rect, deadline=deadline)
        finally:
            book.db.execute("ROLLBACK")


def _list_choices_pinned(book, sheet, row, col, *, limit=256, deadline=None, transactional=False):
    """Resolve dropdown choices for a single cell inside an already-pinned BEGIN snapshot."""
    if deadline is None:
        deadline = time.monotonic() + 2.0
    state = book.state()
    sid = book.sheet(sheet)
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < FORMAT_VERSION:
        return {
            "state": state,
            "rule_id": None,
            "show_dropdown": False,
            "allow_blank": True,
            "choices": [],
            "truncated": False,
            "source_error": None,
        }
    idx = SheetValidationIndex(sheet_rules(book.db, sid))
    rule = idx.rule_for(row, col)
    if rule is None or rule["type"] != "list":
        return {
            "state": state,
            "rule_id": rule["id"] if rule else None,
            "show_dropdown": False,
            "allow_blank": rule["allow_blank"] if rule else True,
            "choices": [],
            "truncated": False,
            "source_error": None,
        }
    calc = book.calculator(seconds=max(0.05, deadline - time.monotonic()), transactional=transactional)
    raw_choices, truncated, source_err = resolve_list_source(book, calc, rule, sid, row, col, limit=limit)
    result = {
        "state": state,
        "rule_id": rule["id"],
        "show_dropdown": bool(rule["show_dropdown"]),
        "allow_blank": bool(rule["allow_blank"]),
        "choices": [],
        "truncated": truncated,
        "source_error": source_err,
    }
    size = len(encoded(result).encode("utf-8"))
    require(
        size <= 4 * 1024 * 1024,
        "READ_LIMIT",
        "Validation choices response exceeds 4 MiB; request a smaller limit",
    )
    choices = []
    for v, disp, kind in raw_choices:
        item = {
            "value": None if isinstance(v, FormulaError) else (str(v) if isinstance(v, Temporal) else v),
            "display": disp,
            "kind": kind,
        }
        size += len(encoded(item).encode("utf-8")) + int(bool(choices))
        require(
            size <= 4 * 1024 * 1024,
            "READ_LIMIT",
            "Validation choices response exceeds 4 MiB; request a smaller limit",
        )
        choices.append(item)
    result["choices"] = choices
    return result


def list_choices(book, sheet, row, col, *, limit=256):
    """Resolve dropdown choices for a single cell under a pinned read snapshot."""
    integer(row, 1, MAX_ROWS, "row")
    integer(col, 1, MAX_COLS, "col")
    integer(limit, 1, MAX_LIST_CHOICES, "limit")
    with book.lock:
        deadline = time.monotonic() + 2.0
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            with sql_deadline(book.db, deadline):
                return _list_choices_pinned(book, sheet, row, col, limit=limit, deadline=deadline, transactional=True)
        finally:
            book.db.execute("ROLLBACK")


def _iter_sheet_audit_candidates(book, sid, target_rules, rect, after_rc, deadline, blank_budget, *, cancel_event=None):
    """Stream (row, col, raw_item_or_None) in strictly ascending (row, col) order with bounded RAM.

    ``blank_budget`` is a mutable ``[remaining_blank_cells, truncated_flag]`` accumulator shared
    across the entire audit call so cumulative blank enumeration stays strictly bounded.
    """
    # Compute union bounding box of target rules clipped to optional rect.
    clipped_boxes = []
    blank_rects = []
    for rule in target_rules:
        for rr1, cc1, rr2, cc2 in rule["ranges"]:
            qr1 = max(rr1, rect[0]) if rect is not None else rr1
            qc1 = max(cc1, rect[1]) if rect is not None else cc1
            qr2 = min(rr2, rect[2]) if rect is not None else rr2
            qc2 = min(cc2, rect[3]) if rect is not None else cc2
            if qr1 > qr2 or qc1 > qc2:
                continue
            clipped_boxes.append((qr1, qc1, qr2, qc2))
            if not rule["allow_blank"] and rule["type"] != "any":
                blank_rects.append((qr1, qc1, qr2, qc2))
    if not clipped_boxes:
        return

    min_r = min(b[0] for b in clipped_boxes)
    min_c = min(b[1] for b in clipped_boxes)
    max_r = max(b[2] for b in clipped_boxes)
    max_c = max(b[3] for b in clipped_boxes)

    # Stream stored cells in (row, col) order without decoding style JSON.
    if after_rc is not None:
        ar, ac = after_rc
        sql = (
            "SELECT row, col, source, kind FROM cells "
            "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
            "AND (row > ? OR (row = ? AND col > ?)) "
            "ORDER BY row, col"
        )
        args = (sid, max(min_r, ar), max_r, min_c, max_c, ar, ar, ac)
    else:
        sql = (
            "SELECT row, col, source, kind FROM cells "
            "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
            "ORDER BY row, col"
        )
        args = (sid, min_r, max_r, min_c, max_c)

    # Bounded blank coordinates for allow_blank=False rules (deduplicated & sorted).
    blank_coords = []
    if blank_rects:
        merged_blanks = normalize_union_rects(blank_rects)
        for br1, bc1, br2, bc2 in merged_blanks:
            require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
            if time.monotonic() > deadline:
                break
            eff_r1 = max(br1, after_rc[0]) if after_rc is not None else br1
            if eff_r1 > br2:
                continue
            area = (br2 - eff_r1 + 1) * (bc2 - bc1 + 1)
            if area > blank_budget[0]:
                blank_budget[1] = True
                continue
            blank_budget[0] -= area
            for br in range(eff_r1, br2 + 1):
                require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
                if time.monotonic() > deadline:
                    break
                for bc in range(bc1, bc2 + 1):
                    if after_rc is not None and (br, bc) <= after_rc:
                        continue
                    blank_coords.append((br, bc))
        blank_coords.sort()

    # Merge-stream stored SQL cursor and sorted blank_coords in ascending (row, col) order.
    cursor = book.db.execute(sql, args)
    b_idx = 0
    b_len = len(blank_coords)
    s_row = cursor.fetchone()
    while s_row is not None or b_idx < b_len:
        require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
        if s_row is not None and (b_idx >= b_len or (s_row[0], s_row[1]) <= blank_coords[b_idx]):
            crow, ccol, source, kind = s_row
            if b_idx < b_len and blank_coords[b_idx] == (crow, ccol):
                b_idx += 1
            s_row = cursor.fetchone()
            yield crow, ccol, {"source": source, "kind": kind, "style": {}}
        else:
            brow, bcol = blank_coords[b_idx]
            b_idx += 1
            yield brow, bcol, None


def _parse_audit_cursor(after):
    if after is None:
        return None
    require(isinstance(after, dict) and set(after) == {"sheet_id", "row", "col"},
            "INVALID_ARGUMENT", "Invalid audit cursor")
    require(_is_canonical_uuid(after["sheet_id"]),
            "INVALID_ARGUMENT", "Invalid audit cursor sheet_id")
    return (
        after["sheet_id"],
        integer(after["row"], 1, MAX_ROWS, "after.row"),
        integer(after["col"], 1, MAX_COLS, "after.col"),
    )


def _audit_workbook_pinned(
    book,
    *,
    sheet=None,
    rect=None,
    rule_id=None,
    after_key=None,
    limit=200,
    deadline=None,
    transactional=False,
    cancel_event=None,
):
    """Run bounded paginated invalid-data audit inside an already-pinned BEGIN snapshot."""
    if deadline is None:
        deadline = time.monotonic() + 2.0
    state = book.state()
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if sheet is not None:
        target_sid = book.sheet(sheet)
        sheets_rows = book.db.execute("SELECT id, name FROM sheets WHERE id=?", (target_sid,)).fetchall()
    else:
        sheets_rows = book.db.execute("SELECT id, name FROM sheets ORDER BY position, id").fetchall()
    sheet_order_map = {sid: pos for pos, (sid, _) in enumerate(sheets_rows)}
    if after_key is not None:
        require(after_key[0] in sheet_order_map, "INVALID_ARGUMENT", "Unknown audit cursor sheet_id")
    if version < FORMAT_VERSION:
        return {
            "state": state,
            "violations": [],
            "checked_cells": 0,
            "has_more": False,
            "next_cursor": None,
            "truncated_reason": None,
        }

    calc = book.calculator(seconds=max(0.05, deadline - time.monotonic()), transactional=transactional)
    violations = []
    checked_cells = 0
    has_more = False
    last_cursor = (
        {"sheet_id": after_key[0], "row": after_key[1], "col": after_key[2]}
        if after_key is not None
        else None
    )
    truncated_reason = None
    response_bytes = 0
    after_pos = sheet_order_map[after_key[0]] if after_key is not None else -1
    blank_budget = [MAX_BLANK_AUDIT_CELLS, False]

    for s_pos, (sid, sname) in enumerate(sheets_rows):
        require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
        if after_key is not None and s_pos < after_pos:
            continue
        all_rules = sheet_rules(book.db, sid)
        if not all_rules:
            continue
        idx = SheetValidationIndex(all_rules)
        target_rules = [r for r in all_rules if rule_id is None or r["id"] == rule_id]
        if not target_rules:
            continue
        merges = geometry.sheet_merges(book.db, sid)
        after_rc = (after_key[1], after_key[2]) if (after_key is not None and s_pos == after_pos) else None

        for crow, ccol, raw_item in _iter_sheet_audit_candidates(
            book, sid, target_rules, rect, after_rc, deadline, blank_budget, cancel_event=cancel_event
        ):
            require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
            if time.monotonic() > deadline:
                truncated_reason = "time_limit"
                has_more = True
                break
            if _is_covered_merge_cell(merges, crow, ccol):
                last_cursor = {"sheet_id": sid, "row": crow, "col": ccol}
                continue
            governing = idx.rule_for(crow, ccol)
            if governing is None:
                last_cursor = {"sheet_id": sid, "row": crow, "col": ccol}
                continue
            if rule_id is not None and governing["id"] != rule_id:
                last_cursor = {"sheet_id": sid, "row": crow, "col": ccol}
                continue
            checked_cells += 1
            try:
                reason, val = _evaluate_cell_with_value(book, calc, governing, sid, crow, ccol, raw_item)
            except EngineError as err:
                require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
                if err.body["code"] == "TIMEOUT":
                    truncated_reason = "time_limit"
                    has_more = True
                    break
                raise
            if reason is None:
                last_cursor = {"sheet_id": sid, "row": crow, "col": ccol}
                continue
            if len(violations) >= limit:
                has_more = True
                break
            disp, _ = _value_display_and_kind(val)
            wire_val = None if isinstance(val, FormulaError) else (str(val) if isinstance(val, Temporal) else val)
            entry = _violation_entry(
                sid, sname, crow, ccol, governing, reason,
                val_display=disp, include_value=True, val_value=wire_val,
            )
            entry_bytes = len(encoded(entry).encode())
            if response_bytes + entry_bytes > 3 * 1024 * 1024:
                truncated_reason = "byte_limit"
                has_more = True
                break
            violations.append(entry)
            response_bytes += entry_bytes
            last_cursor = {"sheet_id": sid, "row": crow, "col": ccol}

        if has_more:
            break

    if has_more and (last_cursor is None or (after_key is not None and
            (last_cursor["sheet_id"], last_cursor["row"], last_cursor["col"]) == after_key)):
        if truncated_reason == "time_limit":
            raise EngineError("TIMEOUT", "Validation audit exceeded its time budget")
        if truncated_reason == "byte_limit":
            raise EngineError("READ_LIMIT", "Validation audit response exceeds 3 MiB; narrow the audit scope")

    if blank_budget[1] and truncated_reason is None:
        truncated_reason = "blank_scan_limit"

    return {
        "state": state,
        "violations": violations,
        "checked_cells": checked_cells,
        "has_more": has_more,
        "next_cursor": last_cursor if has_more else None,
        "truncated_reason": truncated_reason,
    }


def audit_workbook(book, *, sheet=None, r1=None, c1=None, r2=None, c2=None, rule_id=None, after=None, limit=200):
    """Bounded streaming paginated invalid-data audit ('Circle Invalid Data')."""
    integer(limit, 1, MAX_AUDIT_LIMIT, "limit")
    rect = _validate_optional_rect(r1, c1, r2, c2)
    after_key = _parse_audit_cursor(after)
    if rule_id is not None:
        require(_is_canonical_uuid(rule_id), "INVALID_ARGUMENT", "Invalid rule_id")

    with book.lock:
        deadline = time.monotonic() + 2.0
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            with sql_deadline(book.db, deadline + 0.5):
                return _audit_workbook_pinned(
                    book,
                    sheet=sheet,
                    rect=rect,
                    rule_id=rule_id,
                    after_key=after_key,
                    limit=limit,
                    deadline=deadline,
                    transactional=True,
                )
        finally:
            book.db.execute("ROLLBACK")


# ---------------------------------------------------------------------------
# Operation helpers: clear, paste, fill, move, structural transforms
# ---------------------------------------------------------------------------

def clear_cells(book, sheet_id, coords):
    """Carve ``coords`` (1-based ``(row, col)`` pairs) out of ``sheet_id``'s validation rules (Clear All)."""
    if not coords:
        return
    existing = sheet_rules(book.db, sheet_id)
    if not existing:
        return
    rects = coalesce_rects([[r, c, r, c] for r, c in coords])
    updated = _carve_from_rules(existing, rects)
    if updated != existing:
        _store_sheet_rules(book, sheet_id, updated, check_workbook=False)


def _reanchor_rule_formulas(rule, new_anchor_r, new_anchor_c):
    """Return a deep copy of ``rule`` re-anchored to ``(new_anchor_r, new_anchor_c)`` with shifted formulas."""
    out = copy.deepcopy(rule)
    dr = new_anchor_r - out["anchor"][0]
    dc = new_anchor_c - out["anchor"][1]
    out["anchor"] = [new_anchor_r, new_anchor_c]
    if dr != 0 or dc != 0:
        for key in ("formula1", "formula2"):
            val = out[key]
            if isinstance(val, str) and val.startswith("="):
                try:
                    shifted = translate(val, dr, dc, reject_out_of_grid=True)
                except (Unmaintainable, FormulaError) as error:
                    raise EngineError("INVALID_VALIDATION", "Cannot translate validation references") from error
                require(len(shifted) <= MAX_FORMULA_CHARS, "LIMIT",
                        f"Shifted validation {key} exceeds {MAX_FORMULA_CHARS} characters")
                out[key] = shifted
    return out


def move_range(book, sheet_id, src_rect, dest_row, dest_col):
    """Move validation rules overlapping ``src_rect`` to ``(dest_row, dest_col)`` and rewrite references."""
    if not has_any_validations(book.db):
        return
    r1, c1, r2, c2 = src_rect
    dr, dc = dest_row - r1, dest_col - c1
    target_name = book.db.execute("SELECT name FROM sheets WHERE id=?", (sheet_id,)).fetchone()[0]
    sheet_order = book.sheet_order()

    def rewrite(rule, local_name, *, absolute_only=False):
        def transform(src):
            return move_references(src, local_name, target_name, src_rect, dr, dc,
                                   target_id=sheet_id, sheet_order=sheet_order, absolute_only=absolute_only)
        for key in ("formula1", "formula2"):
            rule[key] = _rewrite_formula_text(rule[key], transform, qualified_only=local_name != target_name)

    # Rewrite cross-sheet validation formulas referencing the moved rectangle.
    for sid, sname, payload in book.db.execute(
        "SELECT o.sheet_id, s.name, o.payload FROM dh_objects o JOIN sheets s ON s.id=o.sheet_id "
        "WHERE o.namespace=? AND o.id=? AND o.sheet_id<>?",
        (NAMESPACE, OBJECT_ID, sheet_id),
    ).fetchall():
        rules = json.loads(payload).get("rules", [])
        new_rules = copy.deepcopy(rules)
        for rule in new_rules:
            rewrite(rule, sname)
        if rules != new_rules:
            _store_sheet_rules(book, sid, new_rules, check_workbook=False)

    existing = sheet_rules(book.db, sheet_id)
    if not existing:
        return

    # Extract overlapping portions from pre-move source rules and re-anchor each moved slice once.
    moved_rules = []
    moved_dest_rects = []
    for rule in existing:
        clipped_dest = []
        for rr1, cc1, rr2, cc2 in rule["ranges"]:
            ir1, ic1 = max(rr1, r1), max(cc1, c1)
            ir2, ic2 = min(rr2, r2), min(cc2, c2)
            if ir1 <= ir2 and ic1 <= ic2:
                drect = [ir1 + dr, ic1 + dc, ir2 + dr, ic2 + dc]
                clipped_dest.append(drect)
                moved_dest_rects.append(drect)
        if clipped_dest:
            coalesced_dest = coalesce_rects(clipped_dest)
            dest_top_r, dest_top_c = coalesced_dest[0][0], coalesced_dest[0][1]
            # Resolve mixed references at the source slice first. The cut
            # follows absolute components, the anchor shift handles relative ones.
            moved = _reanchor_rule_formulas(rule, dest_top_r - dr, dest_top_c - dc)
            rewrite(moved, target_name, absolute_only=True)
            moved = _reanchor_rule_formulas(moved, dest_top_r, dest_top_c)
            moved["id"] = str(uuid.uuid4())
            moved["ranges"] = coalesced_dest
            moved_rules.append(moved)

    # Carve source rectangle and only the destination rectangles actually overwritten by moved rules.
    cuts = [[r1, c1, r2, c2]] + moved_dest_rects
    remaining = _carve_from_rules(existing, cuts)
    # Rewrite references inside staying rules on sheet_id that point at the moved rectangle.
    for index, rule in enumerate(remaining):
        ar, ac = rule["anchor"]
        if r1 <= ar <= r2 and c1 <= ac <= c2:
            # A removed anchor must not drag the surviving relative template along.
            rule = remaining[index] = _reanchor_rule_formulas(rule, *rule["ranges"][0][:2])
        rewrite(rule, target_name)
    remaining.extend(moved_rules)
    require(len(remaining) <= MAX_RULES_PER_SHEET, "LIMIT",
            f"A sheet holds at most {MAX_RULES_PER_SHEET:,} data validation rules")
    if remaining != existing:
        _store_sheet_rules(book, sheet_id, remaining)


def fill_range(book, sheet_id, r1, c1, r2, c2, mode):
    """Extend/copy validation rules from fill seed cells onto ``[r1..r2] x [c1..c2]``."""
    existing = sheet_rules(book.db, sheet_id)
    if not existing:
        return
    idx = SheetValidationIndex(existing)
    by_rule = {}
    if mode == "down":
        # Each column inherits from its top cell (r1, col).
        for col in range(c1, c2 + 1):
            rule = idx.rule_for(r1, col)
            if rule is not None:
                by_rule.setdefault(rule["id"], []).append([r1, col, r2, col])
    elif mode == "right":
        for row in range(r1, r2 + 1):
            rule = idx.rule_for(row, c1)
            if rule is not None:
                by_rule.setdefault(rule["id"], []).append([row, c1, row, c2])
    else:
        # copy or series: entire target inherits from (r1, c1).
        rule = idx.rule_for(r1, c1)
        if rule is not None:
            by_rule[rule["id"]] = [[r1, c1, r2, c2]]

    # Carve target area from all non-owning rules, and extend owning rules cleanly.
    carved = _carve_from_rules(existing, [[r1, c1, r2, c2]])
    orig_by_id = {r["id"]: r for r in existing}
    carved_by_id = {r["id"]: r for r in carved}
    for rid, add_rects in by_rule.items():
        if rid in carved_by_id:
            target_rule = carved_by_id[rid]
            merged = normalize_union_rects(target_rule["ranges"] + add_rects)
            require(len(merged) <= MAX_RANGES_PER_RULE, "LIMIT",
                    f"Validation rule exceeds {MAX_RANGES_PER_RULE} disjoint ranges")
            target_rule["ranges"] = merged
        else:
            clone = copy.deepcopy(orig_by_id[rid])
            clone["ranges"] = normalize_union_rects(add_rects)
            carved.append(clone)
    if carved != existing:
        _store_sheet_rules(book, sheet_id, carved, check_workbook=False)


def clipboard_rules(db, sheet_id, r1, c1, r2, c2):
    """Clip in source coordinates, retaining the original formula anchor."""
    result = []
    if has_any_validations(db):
        for rule in sheet_rules(db, sheet_id):
            clipped = [[max(a,r1),max(b,c1),min(c,r2),min(d,c2)]
                       for a,b,c,d in rule["ranges"] if a <= r2 and c >= r1 and b <= c2 and d >= c1]
            if clipped:
                result.append({**rule, "ranges": sorted(clipped)})
    return {"workbook_id": db.execute("SELECT workbook_id FROM dh_meta").fetchone()[0], "rules": result}


def translate_clipboard(book, payload, origin_row, origin_col, row, col, height, width):
    require(isinstance(payload, dict) and set(payload) == {"workbook_id", "rules"} and
            _is_canonical_uuid(payload["workbook_id"]), "INVALID_ARGUMENT", "Invalid validation clipboard")
    rules = validate_sheet_payload({"rules": payload["rules"]}, code="INVALID_ARGUMENT", status=400)["rules"]
    same = payload["workbook_id"] == book.db.execute("SELECT workbook_id FROM dh_meta").fetchone()[0]
    dr, dc = row - origin_row, col - origin_col
    translated = []
    for rule in rules:
        require(same or not any((rule[k] or "").startswith("=") for k in ("formula1", "formula2")),
                "INVALID_VALIDATION", "Validation formulas cannot be copied across workbooks. Paste values instead.")
        ranges = []
        for a,b,c,d in rule["ranges"]:
            require(origin_row <= a <= c < origin_row+height and origin_col <= b <= d < origin_col+width,
                    "INVALID_ARGUMENT", "Validation outside copied cells")
            ranges.append([a+dr, b+dc, c+dr, d+dc])
        moved = _reanchor_rule_formulas(rule, *ranges[0][:2])
        moved["ranges"] = ranges
        translated.append(moved)
    return translated


def apply_paste_rules(book, sheet_id, start_row, start_col, height, width, paste_validations):
    """Apply carried clipboard validation rules on ``paste(mode='all')`` when explicitly provided."""
    if paste_validations is None:
        return
    dest_rect = [start_row, start_col, start_row + height - 1, start_col + width - 1]
    existing = sheet_rules(book.db, sheet_id)
    if not existing and not paste_validations:
        return
    remaining = _carve_from_rules(existing, [dest_rect])
    if paste_validations:
        require(isinstance(paste_validations, list) and len(paste_validations) <= MAX_RULES_PER_SHEET,
                "INVALID_ARGUMENT", "Invalid clipboard validation rules")
        for raw in paste_validations:
            rule = validate_rule(raw, stored=False)
            rule["id"] = str(uuid.uuid4())
            # Clip pasted ranges to the paste destination rectangle.
            clipped = []
            for rr1, cc1, rr2, cc2 in rule["ranges"]:
                ir1, ic1 = max(rr1, dest_rect[0]), max(cc1, dest_rect[1])
                ir2, ic2 = min(rr2, dest_rect[2]), min(cc2, dest_rect[3])
                if ir1 <= ir2 and ic1 <= ic2:
                    clipped.append([ir1, ic1, ir2, ic2])
            if clipped:
                rule["ranges"] = coalesce_rects(clipped)
                remaining.append(rule)
    require(len(remaining) <= MAX_RULES_PER_SHEET, "LIMIT",
            f"A sheet holds at most {MAX_RULES_PER_SHEET:,} data validation rules")
    if remaining != existing:
        _store_sheet_rules(book, sheet_id, remaining)


def _rewrite_formula_text(text, transform_fn, *, qualified_only=False):
    """Apply a formula reference rewrite helper to a validation operand starting with '='."""
    if not isinstance(text, str) or not text.startswith("="):
        return text
    if qualified_only and not has_sheet_reference(text):
        return text
    try:
        res = transform_fn(text)
    except (Unmaintainable, FormulaError) as error:
        raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE",
                          f"Cannot safely transform a data validation reference: {error}") from error
    if isinstance(res, tuple):
        return res[0]
    return res


def preflight_axis_structure(db, target, axis, start, count, delete):
    """Verify axis insertion will not push an interior validation range's start beyond the grid."""
    if delete:
        return
    version = db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < FORMAT_VERSION:
        return
    rules = sheet_rules(db, target)
    if not rules:
        return
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    for rule in rules:
        for r1, c1, r2, c2 in rule["ranges"]:
            lo, hi = (r1, r2) if axis == "row" else (c1, c2)
            # Whole-axis rules (hi == maximum) or rules growing across the edge clamp safely at maximum.
            if lo >= start and lo + count > maximum:
                raise EngineError("GRID_OVERFLOW", "Insertion would push data validation rules beyond the grid edge")


def _shift_validation_rect(rect, axis, start, count, delete):
    """Shift one [r1, c1, r2, c2] validation range along ``axis``, clamping whole-axis end safely."""
    r1, c1, r2, c2 = rect
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    lo, hi = (r1, r2) if axis == "row" else (c1, c2)
    if not delete:
        if hi < start:
            new_lo, new_hi = lo, hi
        elif lo >= start:
            new_lo = lo + count
            new_hi = min(maximum, hi + count)
        else:
            new_lo = lo
            new_hi = min(maximum, hi + count)
        if new_lo > maximum:
            return None
        return [new_lo, c1, new_hi, c2] if axis == "row" else [r1, new_lo, r2, new_hi]
    if delete and lo == 1 and hi == maximum:
        # Whole-column (1..MAX_ROWS) or whole-row (1..MAX_COLS) rules stay full-axis on delete.
        return [1, c1, maximum, c2] if axis == "row" else [r1, 1, r2, maximum]
    shifted = adjust_interval(lo, hi, start, count, True, maximum=maximum)
    if shifted is None:
        return None
    new_lo, new_hi = shifted
    return [new_lo, c1, new_hi, c2] if axis == "row" else [r1, new_lo, r2, new_hi]


def adjust_structure(book, target, axis, start, count, delete):
    """Update validation rule ranges, anchors, and formula operands across all sheets on axis insert/delete."""
    if not has_any_validations(book.db):
        return
    target_name = book.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
    sheet_order = book.sheet_order()
    maximum = MAX_ROWS if axis == "row" else MAX_COLS

    for sid, sname, payload in book.db.execute(
        "SELECT o.sheet_id, s.name, o.payload FROM dh_objects o JOIN sheets s ON s.id=o.sheet_id "
        "WHERE o.namespace=? AND o.id=?",
        (NAMESPACE, OBJECT_ID),
    ).fetchall():
        rules = json.loads(payload).get("rules", [])
        if not rules:
            continue
        new_rules = []
        changed = False
        for rule in rules:
            updated = copy.deepcopy(rule)
            if sid == target:
                shifted_ranges = []
                for rect in rule["ranges"]:
                    sr = _shift_validation_rect(rect, axis, start, count, delete)
                    if sr is not None:
                        shifted_ranges.append(sr)
                if not shifted_ranges:
                    changed = True
                    continue
                coalesced = coalesce_rects(shifted_ranges)
                if coalesced != rule["ranges"]:
                    updated["ranges"] = coalesced
                    changed = True
                # Shift anchor consistently; when deleting the anchor row/col of a surviving rule,
                # re-anchor relative formulas to the pre-delete surviving coordinate BEFORE transform_structure
                # so surviving rows do not turn into spurious #REF!.
                ar, ac = rule["anchor"]
                coord = ar if axis == "row" else ac
                reanchor_dr = reanchor_dc = 0
                if not delete:
                    if coord >= start:
                        coord = min(maximum, coord + count)
                else:
                    if coord >= start + count:
                        coord -= count
                    elif coord >= start:
                        surv_coord = coalesced[0][0] if axis == "row" else coalesced[0][1]
                        old_surv_coord = surv_coord + count if surv_coord >= start else surv_coord
                        if axis == "row":
                            reanchor_dr = old_surv_coord - ar
                        else:
                            reanchor_dc = old_surv_coord - ac
                        coord = surv_coord
                new_anchor = [coord, ac] if axis == "row" else [ar, coord]
                if new_anchor != rule["anchor"]:
                    updated["anchor"] = new_anchor
                    changed = True
                if reanchor_dr != 0 or reanchor_dc != 0:
                    for fkey in ("formula1", "formula2"):
                        updated[fkey] = _rewrite_formula_text(
                            updated[fkey],
                            lambda src: translate(src, reanchor_dr, reanchor_dc, reject_out_of_grid=True),
                        )
            for fkey in ("formula1", "formula2"):
                orig = updated[fkey]
                rewritten = _rewrite_formula_text(
                    orig,
                    lambda src: transform_structure(
                        src, sname, target_name, axis, start, count, delete,
                        target_id=target, sheet_order=sheet_order,
                    ),
                    qualified_only=sid != target,
                )
                updated[fkey] = rewritten
                if rewritten != rule[fkey]:
                    changed = True
            new_rules.append(updated)
        if changed:
            _store_sheet_rules(book, sid, new_rules, check_workbook=False)


def rename_sheet(book, target, old_name, new_name):
    """Rewrite sheet references in validation formulas across all sheets on ``sheet_rename``."""
    if not has_any_validations(book.db):
        return
    for sid, payload in book.db.execute(
        "SELECT sheet_id, payload FROM dh_objects WHERE namespace=? AND id=?",
        (NAMESPACE, OBJECT_ID),
    ).fetchall():
        rules = json.loads(payload).get("rules", [])
        changed = False
        new_rules = []
        for rule in rules:
            updated = copy.deepcopy(rule)
            for fkey in ("formula1", "formula2"):
                orig = rule[fkey]
                rewritten = _rewrite_formula_text(
                    orig,
                    lambda src: rename_sheet_references(src, old_name, new_name, target_id=target),
                    qualified_only=True,
                )
                if rewritten != orig:
                    updated[fkey] = rewritten
                    changed = True
            new_rules.append(updated)
        if changed:
            _store_sheet_rules(book, sid, new_rules, check_workbook=False)


def copy_sheet(book, target, new_id, *, old_name=None, new_name=None, table_renames=None):
    """Duplicate ``target``'s validation rules onto ``new_id`` with fresh UUIDs and retargeted formulas."""
    if not has_any_validations(book.db):
        return
    src_rules = sheet_rules(book.db, target)
    if not src_rules:
        return
    from .sheet_tables import rewrite_structured_refs
    copied = []
    for rule in src_rules:
        clone = copy.deepcopy(rule)
        clone["id"] = str(uuid.uuid4())
        for fkey in ("formula1", "formula2"):
            val = clone[fkey]
            if isinstance(val, str) and val.startswith("="):
                if old_name is not None and new_name is not None:
                    val = _rewrite_formula_text(
                        val,
                        lambda src: rename_sheet_references(src, old_name, new_name, target_id=target, new_id=new_id),
                        qualified_only=True,
                    )
                if table_renames:
                    for old_t, new_t in table_renames.items():
                        val = rewrite_structured_refs(val, old_t, new_t)
                clone[fkey] = val
        copied.append(clone)
    _store_sheet_rules(book, new_id, copied)


def break_sheet(book, target):
    """Rewrite cross-sheet validation formulas targeting a deleted sheet to ``#REF!``."""
    if not has_any_validations(book.db):
        return
    target_name = book.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
    for sid, sname, payload in book.db.execute(
        "SELECT o.sheet_id, s.name, o.payload FROM dh_objects o JOIN sheets s ON s.id=o.sheet_id "
        "WHERE o.namespace=? AND o.id=? AND o.sheet_id<>?",
        (NAMESPACE, OBJECT_ID, target),
    ).fetchall():
        rules = json.loads(payload).get("rules", [])
        changed = False
        new_rules = []
        for rule in rules:
            updated = copy.deepcopy(rule)
            for fkey in ("formula1", "formula2"):
                orig = rule[fkey]
                rewritten = _rewrite_formula_text(
                    orig,
                    lambda src: delete_sheet_references(src, sname, target_name, target_id=target),
                    qualified_only=True,
                )
                if rewritten != orig:
                    updated[fkey] = rewritten
                    changed = True
            new_rules.append(updated)
        if changed:
            _store_sheet_rules(book, sid, new_rules, check_workbook=False)


def rewrite_table_refs(book, old_name, new_name, col_renames=None):
    """Rewrite structured table/column references inside validation formulas on table/column rename."""
    if not has_any_validations(book.db):
        return
    from .sheet_tables import rewrite_structured_refs
    for sid, payload in book.db.execute(
        "SELECT sheet_id, payload FROM dh_objects WHERE namespace=? AND id=?",
        (NAMESPACE, OBJECT_ID),
    ).fetchall():
        rules = json.loads(payload).get("rules", [])
        changed = False
        new_rules = []
        for rule in rules:
            updated = copy.deepcopy(rule)
            for fkey in ("formula1", "formula2"):
                orig = rule[fkey]
                if isinstance(orig, str) and orig.startswith("="):
                    rewritten = rewrite_structured_refs(orig, old_name, new_name, col_renames)
                    if rewritten != orig:
                        updated[fkey] = rewritten
                        changed = True
            new_rules.append(updated)
        if changed:
            _store_sheet_rules(book, sid, new_rules, check_workbook=False)
