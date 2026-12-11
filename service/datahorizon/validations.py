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
            pieces = next_pieces
            if not pieces:
                break
        disjoint.extend(pieces)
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
    parsed_ranges = [_parse_range_item(item, stored=stored, code=code, status=status) for item in raw_ranges]
    if stored:
        require(len(parsed_ranges) <= MAX_RANGES_PER_RULE, "LIMIT",
                f"Validation rule exceeds {MAX_RANGES_PER_RULE} ranges", 400 if not stored else 409)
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
        anchor = [ranges[0][0], ranges[0][1]]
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
        if not stored and not formula1.startswith("="):
            if not (len(formula1) >= 2 and formula1[0] == '"' and formula1[-1] == '"'):
                quoted = '"' + formula1 + '"'
                require(len(quoted) <= MAX_FORMULA_CHARS, code,
                        f"formula1 exceeds {MAX_FORMULA_CHARS} characters", status)
                formula1 = quoted
    elif rtype == "custom":
        require(operator is None, code, "Validation type 'custom' does not accept an operator", status)
        require(formula2 is None, code, "Validation type 'custom' does not accept formula2", status)
        formula1 = _validate_formula_str(formula1, "formula1", code=code, status=status)
        if not stored and not formula1.startswith("="):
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
        if not stored:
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


def validate_sheet_payload(value, *, stored=True, code="INVALID_FORMAT", status=409):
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
            remaining = next_rem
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
        allowed_req = _RULE_FIELDS | {"action", "sheet", "operation_id", "expected_state"}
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
        allowed_req = {"action", "sheet", "id", "r1", "c1", "r2", "c2", "operation_id", "expected_state"}
        require(not (set(request) - allowed_req), "INVALID_ARGUMENT", "Unsupported validation_delete parameter")
        rid = request.get("id")
        has_rect = any(k in request for k in ("r1", "c1", "r2", "c2"))
        require(bool(rid is not None) ^ bool(has_rect), "INVALID_ARGUMENT",
                "validation_delete requires either 'id' or a rectangle (r1, c1, r2, c2)")
        if rid is not None:
            require(isinstance(rid, str) and valid_uuid(rid), "INVALID_ARGUMENT", "Invalid validation rule id")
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

def _eval_rule_expr(calc, expr, sheet_id, anchor, row, col):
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
        return calc.evaluate(tree, sheet_id)
    finally:
        calc.current_cell = prev_cell
        calc.count = prev_count


def _to_number_bound(calc, expr, sheet_id, anchor, row, col):
    """Evaluate a numeric validation bound (literal or formula). Returns float or None on error."""
    if not expr.startswith("="):
        return _parse_numeric_literal(expr)
    try:
        val = calc.deref_scalar(_eval_rule_expr(calc, expr, sheet_id, anchor, row, col))
    except FormulaError:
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
    except FormulaError:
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
    except FormulaError:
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


def _compare_operator(op, value, b1, b2=None, *, eps=1e-12):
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
        res = _eval_rule_expr(calc, formula1, sheet_id, rule["anchor"], row, col)
    except FormulaError as error:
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
            # Evaluate every cell in the 1D span (so formulas and spills resolve cleanly).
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
                    val = err
                if val is None or val == "":
                    continue
                if len(choices) >= cap:
                    truncated = True
                    break
                disp, kind = _value_display_and_kind(val)
                choices.append((val, disp, kind))
        else:
            # Sparse whole-row / whole-column list source (e.g. =Lists!$A:$A): read stored rows only.
            calc.ensure_spills(target_sid)
            rows = book.db.execute(
                "SELECT row, col FROM cells WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
                "ORDER BY row, col LIMIT ?",
                (target_sid, r1, r2, c1, c2, MAX_LIST_RANGE_CELLS + 1),
            ).fetchall()
            if len(rows) > MAX_LIST_RANGE_CELLS:
                rows = rows[:MAX_LIST_RANGE_CELLS]
                truncated = True
            for cr, cc in rows:
                try:
                    val = calc.cell(target_sid, cr, cc)
                except FormulaError as err:
                    val = err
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
            return abs(float(cell_val) - float(choice_val)) <= 1e-12
        parsed = _parse_numeric_literal(choice_disp)
        if parsed is not None:
            return abs(float(cell_val) - parsed) <= 1e-12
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
        return False, FormulaError(parsed["value"]), None
    if kind == "formula":
        try:
            val = calc.cell(sheet_id, row, col)
        except FormulaError as err:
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


def evaluate_cell(book, calc, rule, sheet_id, row, col, raw_item):
    """Evaluate ``raw_item`` at ``(sheet_id, row, col)`` against ``rule``.

    Returns ``None`` when valid, or a short machine-readable ``reason`` string when invalid.
    """
    rtype = rule["type"]
    if rtype == "any":
        return None

    is_blank, val, resolve_err = _resolve_cell_value(calc, sheet_id, row, col, raw_item)
    if resolve_err is not None:
        return resolve_err

    if is_blank:
        if rule["allow_blank"]:
            return None
        if rtype != "custom":
            return "blank_not_allowed"

    if rtype == "custom":
        try:
            res = calc.deref_scalar(_eval_rule_expr(calc, rule["formula1"], sheet_id, rule["anchor"], row, col))
        except FormulaError:
            return "custom_formula_false"
        if type(res) is bool:
            return None if res else "custom_formula_false"
        if type(res) in (int, float) and math.isfinite(res):
            return None if res != 0 else "custom_formula_false"
        return "custom_formula_false"

    if isinstance(val, FormulaError):
        return "error_value_not_allowed"

    if rtype == "whole":
        if type(val) not in (int, float) or not math.isfinite(val):
            return "not_a_whole_number"
        if float(val) != math.trunc(float(val)):
            return "not_a_whole_number"
        b1 = _to_number_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
        b2 = _to_number_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
        return None if _compare_operator(rule["operator"], float(val), b1, b2) else "out_of_range"

    if rtype == "decimal":
        if type(val) not in (int, float) or not math.isfinite(val):
            return "not_a_number"
        b1 = _to_number_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
        b2 = _to_number_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
        return None if _compare_operator(rule["operator"], float(val), b1, b2) else "out_of_range"

    if rtype == "date":
        if isinstance(val, Temporal) and val.kind in ("date", "datetime"):
            day_num = float(math.floor(to_serial(val, system="1900")))
        elif type(val) in (int, float) and math.isfinite(val):
            day_num = float(math.floor(val))
        else:
            return "not_a_date"
        b1 = _to_date_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
        b2 = _to_date_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
        return None if _compare_operator(rule["operator"], day_num, b1, b2, eps=1e-9) else "date_out_of_range"

    if rtype == "time":
        if isinstance(val, Temporal) and val.kind == "time":
            frac = to_serial(val, system="1900")
        elif isinstance(val, Temporal) and val.kind == "datetime":
            serial = to_serial(val, system="1900")
            frac = serial - math.floor(serial)
        elif type(val) in (int, float) and math.isfinite(val):
            frac = float(val)
        else:
            return "not_a_time"
        b1 = _to_time_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
        b2 = _to_time_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
        return None if _compare_operator(rule["operator"], frac, b1, b2, eps=1e-9) else "time_out_of_range"

    if rtype == "text_length":
        disp, _ = _value_display_and_kind(val)
        length = float(len(disp))
        b1 = _to_number_bound(calc, rule["formula1"], sheet_id, rule["anchor"], row, col)
        b2 = _to_number_bound(calc, rule["formula2"], sheet_id, rule["anchor"], row, col) if rule["formula2"] is not None else None
        return None if _compare_operator(rule["operator"], length, b1, b2) else "text_length_out_of_range"

    if rtype == "list":
        choices, _, source_err = resolve_list_source(book, calc, rule, sheet_id, row, col)
        if source_err is not None:
            return "invalid_list_source"
        for choice_val, choice_disp, _ in choices:
            if _matches_list_choice(val, choice_val, choice_disp):
                return None
        return "not_in_list"

    return "invalid_value"


def _violation_entry(sheet_id, sheet_name, row, col, rule, reason, *, val_display=None):
    entry = {
        "sheet_id": sheet_id,
        "sheet": sheet_name,
        "row": row,
        "col": col,
        "rule_id": rule["id"],
        "type": rule["type"],
        "error_style": rule["error_style"],
        "error_title": rule["error_title"],
        "error": rule["error"],
        "reason": reason,
    }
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


def enforce_changes(book, *, action, exempt_coords=frozenset()):
    """Validate all input-changed cells in ``book.changes`` after hooks and before COMMIT.

    Raises ``EngineError('VALIDATION_FAILED', ..., 422)`` on any ``stop`` violation (rolling
    back the parent transaction atomically). Returns ``(warnings_sample, total_warnings)`` for
    ``warning`` and ``information`` violations.
    """
    if action not in ENFORCED_ACTIONS:
        return [], 0
    if not has_any_validations(book.db):
        return [], 0

    from .engine import _NON_CELL_CHANGE_KEYS
    candidates = []
    touched_sheets = set()
    for key, (before, after) in book.changes.items():
        if key[0] in _NON_CELL_CHANGE_KEYS:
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
    for sid in touched_sheets:
        rules = sheet_rules(book.db, sid)
        if rules:
            indices[sid] = SheetValidationIndex(rules)
            row = book.db.execute("SELECT name FROM sheets WHERE id=?", (sid,)).fetchone()
            sheet_names[sid] = row[0] if row is not None else sid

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
        detail = first["error"] or f"Cell {first['sheet']}!{address(first['row'], first['col'])} violates {first['type']} data validation ({first['reason']})"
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

def list_rules(book, *, sheet=None, row=None, col=None, r1=None, c1=None, r2=None, c2=None):
    """Return validation rules across the workbook or filtered by sheet/cell/rectangle."""
    with book.lock:
        deadline = time.monotonic() + 2.0
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            with sql_deadline(book.db, deadline):
                state = book.state()
                version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
                if sheet is not None:
                    target_sid = book.sheet(sheet)
                    sheets_rows = book.db.execute("SELECT id, name FROM sheets WHERE id=?", (target_sid,)).fetchall()
                else:
                    sheets_rows = book.db.execute("SELECT id, name FROM sheets ORDER BY position, id").fetchall()
                out = []
                if version >= FORMAT_VERSION:
                    for sid, sname in sheets_rows:
                        for rule in sheet_rules(book.db, sid):
                            if row is not None and col is not None:
                                if not any(rr1 <= row <= rr2 and cc1 <= col <= cc2 for rr1, cc1, rr2, cc2 in rule["ranges"]):
                                    continue
                            elif r1 is not None:
                                if not any(
                                    not (rr2 < r1 or r2 < rr1 or cc2 < c1 or c2 < cc1)
                                    for rr1, cc1, rr2, cc2 in rule["ranges"]
                                ):
                                    continue
                            out.append({"sheet_id": sid, "sheet": sname, **rule})
                return {"state": state, "rules": out}
        finally:
            book.db.execute("ROLLBACK")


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
                calc = book.calculator(seconds=max(0.05, deadline - time.monotonic()), transactional=True)
                raw_choices, truncated, source_err = resolve_list_source(book, calc, rule, sid, row, col, limit=limit)
                choices = [
                    {
                        "value": None if isinstance(v, FormulaError) else (str(v) if isinstance(v, Temporal) else v),
                        "display": disp,
                        "kind": kind,
                    }
                    for v, disp, kind in raw_choices
                ]
                return {
                    "state": state,
                    "rule_id": rule["id"],
                    "show_dropdown": bool(rule["show_dropdown"]),
                    "allow_blank": bool(rule["allow_blank"]),
                    "choices": choices,
                    "truncated": truncated,
                    "source_error": source_err,
                }
        finally:
            book.db.execute("ROLLBACK")


def audit_workbook(book, *, sheet=None, r1=None, c1=None, r2=None, c2=None, rule_id=None, after=None, limit=200):
    """Bounded paginated invalid-data audit ('Circle Invalid Data')."""
    integer(limit, 1, MAX_AUDIT_LIMIT, "limit")
    after_key = None
    if after is not None:
        require(isinstance(after, dict) and set(after) == {"sheet_id", "row", "col"},
                "INVALID_ARGUMENT", "Invalid audit cursor")
        require(valid_uuid(after["sheet_id"]), "INVALID_ARGUMENT", "Invalid audit cursor sheet_id")
        after_key = (
            after["sheet_id"],
            integer(after["row"], 1, MAX_ROWS, "after.row"),
            integer(after["col"], 1, MAX_COLS, "after.col"),
        )
    if rule_id is not None:
        require(isinstance(rule_id, str) and valid_uuid(rule_id), "INVALID_ARGUMENT", "Invalid rule_id")

    with book.lock:
        deadline = time.monotonic() + 2.0
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            with sql_deadline(book.db, deadline):
                state = book.state()
                version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
                if sheet is not None:
                    target_sid = book.sheet(sheet)
                    sheets_rows = book.db.execute("SELECT id, name FROM sheets WHERE id=?", (target_sid,)).fetchall()
                else:
                    sheets_rows = book.db.execute("SELECT id, name FROM sheets ORDER BY position, id").fetchall()
                if version < FORMAT_VERSION:
                    return {
                        "state": state,
                        "violations": [],
                        "checked_cells": 0,
                        "has_more": False,
                        "next_cursor": None,
                        "truncated_reason": None,
                    }

                calc = book.calculator(seconds=max(0.05, deadline - time.monotonic()), transactional=True)
                violations = []
                checked_cells = 0
                has_more = False
                next_cursor = None
                truncated_reason = None
                response_bytes = 0
                sheet_order_map = {sid: pos for pos, (sid, _) in enumerate(sheets_rows)}
                after_pos = sheet_order_map.get(after_key[0], -1) if after_key is not None else -1

                for s_pos, (sid, sname) in enumerate(sheets_rows):
                    if after_key is not None and s_pos < after_pos:
                        continue
                    all_rules = sheet_rules(book.db, sid)
                    if not all_rules:
                        continue
                    idx = SheetValidationIndex(all_rules)
                    # Collect bounding boxes of rules of interest.
                    target_rules = [r for r in all_rules if rule_id is None or r["id"] == rule_id]
                    if not target_rules:
                        continue
                    # Gather candidate coordinates: all stored cells inside target ranges + bounded blanks for allow_blank=False.
                    candidate_coords = {}
                    for rule in target_rules:
                        for rr1, cc1, rr2, cc2 in rule["ranges"]:
                            qr1 = max(rr1, r1) if r1 is not None else rr1
                            qc1 = max(cc1, c1) if c1 is not None else cc1
                            qr2 = min(rr2, r2) if r2 is not None else rr2
                            qc2 = min(cc2, c2) if c2 is not None else cc2
                            if qr1 > qr2 or qc1 > qc2:
                                continue
                            for crow, ccol, source, kind, style in book.db.execute(
                                "SELECT row, col, source, kind, style FROM cells "
                                "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
                                "ORDER BY row, col",
                                (sid, qr1, qr2, qc1, qc2),
                            ):
                                if time.monotonic() > deadline:
                                    truncated_reason = "time_limit"
                                    has_more = True
                                    break
                                if after_key is not None and s_pos == after_pos and (crow, ccol) <= (after_key[1], after_key[2]):
                                    continue
                                candidate_coords[(crow, ccol)] = {
                                    "source": source,
                                    "kind": kind,
                                    "style": {} if style == "{}" else json.loads(style),
                                }
                            if truncated_reason:
                                break
                            if not rule["allow_blank"] and rule["type"] != "any":
                                area = (qr2 - qr1 + 1) * (qc2 - qc1 + 1)
                                if area > MAX_BLANK_AUDIT_CELLS:
                                    truncated_reason = truncated_reason or "blank_scan_limit"
                                else:
                                    for br in range(qr1, qr2 + 1):
                                        for bc in range(qc1, qc2 + 1):
                                            if after_key is not None and s_pos == after_pos and (br, bc) <= (after_key[1], after_key[2]):
                                                continue
                                            candidate_coords.setdefault((br, bc), None)
                        if truncated_reason == "time_limit":
                            break

                    for (crow, ccol) in sorted(candidate_coords):
                        if time.monotonic() > deadline:
                            truncated_reason = "time_limit"
                            has_more = True
                            break
                        governing = idx.rule_for(crow, ccol)
                        if governing is None:
                            continue
                        if rule_id is not None and governing["id"] != rule_id:
                            continue
                        raw_item = candidate_coords[(crow, ccol)]
                        checked_cells += 1
                        reason = evaluate_cell(book, calc, governing, sid, crow, ccol, raw_item)
                        if reason is None:
                            continue
                        if len(violations) >= limit:
                            has_more = True
                            break
                        _, val, _ = _resolve_cell_value(calc, sid, crow, ccol, raw_item)
                        disp, _ = _value_display_and_kind(val)
                        entry = _violation_entry(sid, sname, crow, ccol, governing, reason, val_display=disp)
                        entry_bytes = len(encoded(entry).encode())
                        if response_bytes + entry_bytes > 3 * 1024 * 1024:
                            truncated_reason = "byte_limit"
                            has_more = True
                            break
                        violations.append(entry)
                        response_bytes += entry_bytes
                        next_cursor = {"sheet_id": sid, "row": crow, "col": ccol}

                    if has_more:
                        break

                return {
                    "state": state,
                    "violations": violations,
                    "checked_cells": checked_cells,
                    "has_more": has_more,
                    "next_cursor": next_cursor if has_more else None,
                    "truncated_reason": truncated_reason,
                }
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


def _shift_rule_formulas(rule, dr, dc):
    """Return a deep copy of ``rule`` with anchor and relative formula references shifted by ``(dr, dc)``."""
    out = copy.deepcopy(rule)
    ar = max(1, min(MAX_ROWS, out["anchor"][0] + dr))
    ac = max(1, min(MAX_COLS, out["anchor"][1] + dc))
    out["anchor"] = [ar, ac]
    if dr != 0 or dc != 0:
        for key in ("formula1", "formula2"):
            val = out[key]
            if isinstance(val, str) and val.startswith("="):
                out[key] = translate(val, dr, dc)
    return out


def move_range(book, sheet_id, src_rect, dest_row, dest_col):
    """Move validation rules overlapping ``src_rect`` to ``(dest_row, dest_col)`` on ``sheet_id``."""
    existing = sheet_rules(book.db, sheet_id)
    if not existing:
        return
    r1, c1, r2, c2 = src_rect
    dr, dc = dest_row - r1, dest_col - c1
    dest_rect = [dest_row, dest_col, dest_row + (r2 - r1), dest_col + (c2 - c1)]

    # Extract overlapping portions from source rules before carving.
    moved_rules = []
    for rule in existing:
        clipped = []
        for rr1, cc1, rr2, cc2 in rule["ranges"]:
            ir1, ic1 = max(rr1, r1), max(cc1, c1)
            ir2, ic2 = min(rr2, r2), min(cc2, c2)
            if ir1 <= ir2 and ic1 <= ic2:
                clipped.append([ir1 + dr, ic1 + dc, ir2 + dr, ic2 + dc])
        if clipped:
            moved = _shift_rule_formulas(rule, dr, dc)
            moved["id"] = str(uuid.uuid4())
            moved["ranges"] = coalesce_rects(clipped)
            moved_rules.append(moved)

    # Carve source rectangle always; only overwrite destination rules when source carried rules.
    cuts = [[r1, c1, r2, c2], dest_rect] if moved_rules else [[r1, c1, r2, c2]]
    remaining = _carve_from_rules(existing, cuts)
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
    if mode == "down":
        # Each column inherits from its top cell (r1, col).
        by_rule = {}
        clear_cols = []
        for col in range(c1, c2 + 1):
            rule = idx.rule_for(r1, col)
            if rule is not None:
                by_rule.setdefault(rule["id"], []).append([r1, col, r2, col])
            else:
                clear_cols.append([r1, col, r2, col])
    elif mode == "right":
        by_rule = {}
        clear_cols = []
        for row in range(r1, r2 + 1):
            rule = idx.rule_for(row, c1)
            if rule is not None:
                by_rule.setdefault(rule["id"], []).append([row, c1, row, c2])
            else:
                clear_cols.append([row, c1, row, c2])
    else:
        # copy or series: entire target inherits from (r1, c1).
        by_rule = {}
        clear_cols = []
        rule = idx.rule_for(r1, c1)
        if rule is not None:
            by_rule[rule["id"]] = [[r1, c1, r2, c2]]
        else:
            clear_cols.append([r1, c1, r2, c2])

    # Carve target area from all non-owning rules, and extend owning rules cleanly!
    carved = _carve_from_rules(existing, [[r1, c1, r2, c2]])
    # Re-add extended rectangles onto each owning rule (or recreate if fully carved).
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


def _rewrite_formula_text(text, transform_fn):
    """Apply a formula reference rewrite helper to a validation operand starting with '='."""
    if not isinstance(text, str) or not text.startswith("="):
        return text
    try:
        res = transform_fn(text)
    except (Unmaintainable, FormulaError):
        return text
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
    sheet_order = [name for (name,) in book.db.execute("SELECT name FROM sheets ORDER BY position, id")]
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
                # Shift anchor consistently.
                ar, ac = rule["anchor"]
                coord = ar if axis == "row" else ac
                if not delete:
                    if coord >= start:
                        coord = min(maximum, coord + count)
                else:
                    if coord >= start + count:
                        coord -= count
                    elif coord >= start:
                        coord = coalesced[0][0] if axis == "row" else coalesced[0][1]
                new_anchor = [coord, ac] if axis == "row" else [ar, coord]
                if new_anchor != rule["anchor"]:
                    updated["anchor"] = new_anchor
                    changed = True
            for fkey in ("formula1", "formula2"):
                orig = rule[fkey]
                rewritten = _rewrite_formula_text(
                    orig,
                    lambda src: transform_structure(
                        src, sname, target_name, axis, start, count, delete,
                        target_id=target, sheet_order=sheet_order,
                    ),
                )
                if rewritten != orig:
                    updated[fkey] = rewritten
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
                    if rewritten != orig and len(rewritten) <= MAX_FORMULA_CHARS:
                        updated[fkey] = rewritten
                        changed = True
            new_rules.append(updated)
        if changed:
            _store_sheet_rules(book, sid, new_rules, check_workbook=False)
