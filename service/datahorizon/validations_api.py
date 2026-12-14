# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract and state-checked REST handlers for native format v15 data validation."""

import time

from . import calculation_wait, validations
from .engine import EngineError, integer, require, sql_deadline
from .formula import FormulaError, MAX_COLS, MAX_ROWS, Unmaintainable
from .formulas.parser import Parser
from .formulas.refs import parse_ref_endpoint, translate
from .validations import (
    ERROR_STYLES,
    FORMAT_VERSION,
    MAX_AUDIT_LIMIT,
    MAX_ERROR_CHARS,
    MAX_ERROR_TITLE_CHARS,
    MAX_FORMULA_CHARS,
    MAX_LIST_CHOICES,
    MAX_PROMPT_CHARS,
    MAX_PROMPT_TITLE_CHARS,
    MAX_RANGES_PER_RULE,
    MAX_REPORTED_VIOLATIONS,
    MAX_RULES_PER_SHEET,
    MAX_RULES_PER_WORKBOOK,
    OPERATORS,
    TYPES,
)


# ---------------------------------------------------------------------------
# OpenAPI v15 Schema Registration
# ---------------------------------------------------------------------------


def install(schemas, actions):
    sheet = {
        "type": "string",
        "minLength": 1,
        "description": "Sheet name or stable sheet ID",
        "default": "Sheet1",
    }
    row = {"type": "integer", "minimum": 1, "maximum": MAX_ROWS}
    col = {"type": "integer", "minimum": 1, "maximum": MAX_COLS}
    rule_uuid = {"type": "string", "format": "uuid"}
    scalar_nullable = {
        "oneOf": [
            {"type": "string", "nullable": True},
            {"type": "number"},
            {"type": "boolean"},
        ],
    }

    range_tuple = {
        "type": "array",
        "minItems": 4,
        "maxItems": 4,
        "items": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS},
        "description": "1-based inclusive rectangle [r1, c1, r2, c2]",
    }
    range_object = {
        "type": "object",
        "additionalProperties": False,
        "required": ["r1", "c1", "r2", "c2"],
        "properties": {"r1": row, "c1": col, "r2": row, "c2": col},
        "description": "1-based inclusive rectangle {r1, c1, r2, c2}",
    }
    anchor_tuple = {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS},
        "description": "1-based [row, col] base coordinate for relative formula references",
    }
    anchor_object = {
        "type": "object",
        "additionalProperties": False,
        "required": ["row", "col"],
        "properties": {"row": row, "col": col},
        "description": "1-based {row, col} base coordinate for relative formula references",
    }

    schemas["ValidationRange"] = {
        "oneOf": [range_tuple, range_object],
        "description": "1-based inclusive cell rectangle [r1, c1, r2, c2] (also accepts {r1, c1, r2, c2} on write)",
        "example": [2, 1, 10, 1],
    }

    sorted_types = sorted(TYPES)
    sorted_operators = sorted(OPERATORS)
    sorted_error_styles = sorted(ERROR_STYLES)

    schemas["ValidationRule"] = {
        "type": "object",
        "additionalProperties": False,
        "required": [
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
        ],
        "properties": {
            "sheet_id": {
                "type": "string",
                "format": "uuid",
                "description": "Stable sheet UUID (included in /validations listing responses)",
            },
            "sheet": {
                "type": "string",
                "description": "Sheet name (included in /validations listing responses)",
            },
            "id": rule_uuid,
            "ranges": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_RANGES_PER_RULE,
                "items": {"$ref": "#/components/schemas/ValidationRange"},
                "description": "Sorted, pairwise-disjoint 1-based [r1, c1, r2, c2] rectangles covered by this rule",
            },
            "anchor": anchor_tuple,
            "type": {"type": "string", "enum": sorted_types},
            "operator": {
                "type": "string",
                "nullable": True,
                "enum": [*sorted_operators, None],
                "description": "Comparison operator (required for whole, decimal, date, time, text_length; null otherwise)",
            },
            "formula1": {
                "type": "string",
                "nullable": True,
                "minLength": 1,
                "maxLength": MAX_FORMULA_CHARS,
                "description": "Literal bound, quoted inline list, or formula starting with '=' (null for type 'any')",
            },
            "formula2": {
                "type": "string",
                "nullable": True,
                "minLength": 1,
                "maxLength": MAX_FORMULA_CHARS,
                "description": "Upper bound literal or formula (required iff operator is between or not_between; null otherwise)",
            },
            "allow_blank": {"type": "boolean"},
            "show_dropdown": {"type": "boolean"},
            "show_input_message": {"type": "boolean"},
            "prompt_title": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_PROMPT_TITLE_CHARS,
            },
            "prompt": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_PROMPT_CHARS,
            },
            "show_error_message": {"type": "boolean"},
            "error_style": {"type": "string", "enum": sorted_error_styles},
            "error_title": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_ERROR_TITLE_CHARS,
            },
            "error": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_ERROR_CHARS,
            },
        },
        "example": {
            "sheet_id": "11111111-2222-4333-8444-555555555555",
            "sheet": "Sheet1",
            "id": "22222222-3333-4444-8555-666666666666",
            "ranges": [[2, 1, 10, 1]],
            "anchor": [2, 1],
            "type": "whole",
            "operator": "between",
            "formula1": "0",
            "formula2": "100",
            "allow_blank": True,
            "show_dropdown": True,
            "show_input_message": False,
            "prompt_title": None,
            "prompt": None,
            "show_error_message": True,
            "error_style": "stop",
            "error_title": "Invalid Count",
            "error": "Value must be a whole number between 0 and 100.",
        },
    }

    import copy
    stored = copy.deepcopy(schemas["ValidationRule"])
    for field in ("sheet", "sheet_id"):
        stored["properties"].pop(field, None)
        if field in stored["required"]:
            stored["required"].remove(field)
        stored["example"].pop(field, None)
    schemas["StoredValidation"] = stored
    schemas["SheetGeometryImport"]["properties"]["data_validations"] = {
        "type": "array", "maxItems": MAX_RULES_PER_SHEET,
        "items": {"$ref": "#/components/schemas/StoredValidation"},
    }
    schemas["ValidationViolation"] = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "sheet_id",
            "sheet",
            "row",
            "col",
            "rule_id",
            "type",
            "show_error_message",
            "error_style",
            "error_title",
            "error",
            "reason",
        ],
        "properties": {
            "sheet_id": {"type": "string", "format": "uuid"},
            "sheet": {"type": "string"},
            "row": row,
            "col": col,
            "rule_id": rule_uuid,
            "show_error_message": {"type":"boolean"},
            "type": {"type": "string", "enum": sorted_types},
            "error_style": {"type": "string", "enum": sorted_error_styles},
            "error_title": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_ERROR_TITLE_CHARS,
            },
            "error": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_ERROR_CHARS,
            },
            "reason": {
                "type": "string",
                "description": "Machine-readable validation failure reason (e.g. out_of_range, not_in_list, blank_not_allowed)",
            },
            "value": {
                **scalar_nullable,
                "description": "Current cell scalar value (included on /validations/audit responses)",
            },
            "display": {
                "type": "string",
                "description": "Current cell display string (included on /validations/audit responses)",
            },
        },
        "example": {
            "sheet_id": "11111111-2222-4333-8444-555555555555",
            "sheet": "Sheet1",
            "row": 2,
            "col": 1,
            "rule_id": "22222222-3333-4444-8555-666666666666",
            "type": "whole",
            "error_style": "stop",
            "error_title": "Invalid Count",
            "error": "Value must be a whole number between 0 and 100.",
            "reason": "out_of_range",
            "show_error_message": True,
            "value": 150,
            "display": "150",
        },
    }

    schemas["ValidationChoice"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["value", "display", "kind"],
        "properties": {
            "value": scalar_nullable,
            "display": {"type": "string"},
            "kind": {
                "type": "string",
                "enum": ["blank", "text", "number", "boolean", "date", "time", "datetime", "error"],
            },
        },
        "example": {"value": "Open", "display": "Open", "kind": "text"},
    }

    audit_cursor = {
        "type": "object",
        "additionalProperties": False,
        "required": ["sheet_id", "row", "col"],
        "properties": {
            "sheet_id": {"type": "string", "format": "uuid"},
            "row": row,
            "col": col,
        },
    }
    schemas["ValidationAuditCursor"] = audit_cursor

    schemas["ValidationsReadRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": {
                "type": "string",
                "minLength": 1,
                "nullable": True,
                "description": "Optional sheet name or stable UUID filter",
            },
            "row": {**row, "nullable": True, "description": "Optional 1-based cell row filter (requires col)"},
            "col": {**col, "nullable": True, "description": "Optional 1-based cell column filter (requires row)"},
            "r1": {**row, "nullable": True},
            "c1": {**col, "nullable": True},
            "r2": {**row, "nullable": True},
            "c2": {**col, "nullable": True},
        },
        "description": (
            f"State-checked listing of native data validation rules (at most {MAX_RULES_PER_SHEET:,} per sheet "
            f"and {MAX_RULES_PER_WORKBOOK:,} per workbook), optionally filtered by sheet, single cell (row/col), "
            "or intersecting rectangle (r1/c1/r2/c2)."
        ),
        "example": {"expected_state": "copy-from-workbook-info", "sheet": "Sheet1"},
    }

    schemas["ValidationsReadResponse"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["state", "rules"],
        "properties": {
            "state": {"type": "string"},
            "rules": {
                "type": "array",
                "maxItems": MAX_RULES_PER_WORKBOOK,
                "items": {"$ref": "#/components/schemas/ValidationRule"},
            },
        },
        "description": "Data validation rules matching the requested sheet, cell, or rectangle filter.",
        "example": {
            "state": "copy-from-workbook-info",
            "rules": [schemas["ValidationRule"]["example"]],
        },
    }

    schemas["ValidationChoicesRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state", "row", "col"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": sheet,
            "row": row,
            "col": col,
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIST_CHOICES,
                "default": 256,
                "description": f"Maximum number of dropdown choices to return (1–{MAX_LIST_CHOICES:,}, default 256)",
            },
        },
        "description": (
            "Resolve dropdown choices for a single validated cell from an inline list, range, defined name, or formula. "
            "Waits up to 2 seconds for pending stored formula results in scope and returns 409 CALCULATION_PENDING if still pending."
        ),
        "example": {
            "expected_state": "copy-from-workbook-info",
            "sheet": "Sheet1",
            "row": 2,
            "col": 1,
            "limit": 256,
        },
    }

    schemas["ValidationChoicesResponse"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["state", "rule_id", "show_dropdown", "allow_blank", "choices", "truncated", "source_error"],
        "properties": {
            "state": {"type": "string"},
            "rule_id": {**rule_uuid, "nullable": True},
            "show_dropdown": {"type": "boolean"},
            "allow_blank": {"type": "boolean"},
            "choices": {
                "type": "array",
                "maxItems": MAX_LIST_CHOICES,
                "items": {"$ref": "#/components/schemas/ValidationChoice"},
            },
            "truncated": {"type": "boolean"},
            "source_error": {"type": "string", "nullable": True},
        },
        "description": "Resolved dropdown choices and metadata for the queried cell.",
        "example": {
            "state": "copy-from-workbook-info",
            "rule_id": "22222222-3333-4444-8555-666666666666",
            "show_dropdown": True,
            "allow_blank": True,
            "choices": [schemas["ValidationChoice"]["example"]],
            "truncated": False,
            "source_error": None,
        },
    }

    schemas["ValidationAuditRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": {
                "type": "string",
                "minLength": 1,
                "nullable": True,
                "description": "Optional sheet name or stable UUID filter",
            },
            "r1": {**row, "nullable": True},
            "c1": {**col, "nullable": True},
            "r2": {**row, "nullable": True},
            "c2": {**col, "nullable": True},
            "rule_id": {
                **rule_uuid,
                "nullable": True,
                "description": "Optional rule UUID filter",
            },
            "after": {
                **audit_cursor,
                "nullable": True,
                "description": "Exclusive pagination cursor copied from the previous page's next_cursor",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_AUDIT_LIMIT,
                "default": 200,
                "description": f"Maximum violations to return in one page (1–{MAX_AUDIT_LIMIT:,}, default 200)",
            },
        },
        "description": (
            "Bounded paginated invalid-data audit ('Circle Invalid Data'). Respects the 2-second read deadline, "
            "4 MiB response budget, and stored-calculation wait-before-pin semantics (returns 409 CALCULATION_PENDING "
            "if required formula values remain pending past deadline)."
        ),
        "example": {"expected_state": "copy-from-workbook-info", "sheet": "Sheet1", "limit": 200},
    }

    schemas["ValidationAuditResponse"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["state", "violations", "checked_cells", "has_more", "next_cursor", "truncated_reason"],
        "properties": {
            "state": {"type": "string"},
            "violations": {
                "type": "array",
                "maxItems": MAX_AUDIT_LIMIT,
                "items": {"$ref": "#/components/schemas/ValidationViolation"},
            },
            "checked_cells": {"type": "integer", "minimum": 0},
            "has_more": {"type": "boolean"},
            "next_cursor": {
                **audit_cursor,
                "nullable": True,
                "description": "Pass as 'after' to fetch the next page when has_more is true; null on the final page",
            },
            "truncated_reason": {
                "type": "string",
                "nullable": True,
                "enum": ["time_limit", "byte_limit", "blank_scan_limit", None],
                "description": "Non-null when the audit stopped early due to time, byte, or blank-cell scan bounds",
            },
        },
        "description": "One consistent page of cells currently violating their governing data validation rule.",
        "example": {
            "state": "copy-from-workbook-info",
            "violations": [schemas["ValidationViolation"]["example"]],
            "checked_cells": 9,
            "has_more": False,
            "next_cursor": None,
            "truncated_reason": None,
        },
    }

    # 2 managed data validation operations.
    actions["validation_set"] = (
        ["ranges", "type"],
        {
            "sheet": sheet,
            "id": {
                **rule_uuid,
                "nullable": True,
                "description": "Optional canonical UUID to create with an explicit ID or update an existing rule in place",
            },
            "ranges": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_RANGES_PER_RULE,
                "items": {"$ref": "#/components/schemas/ValidationRange"},
                "description": "One or more 1-based inclusive rectangles [r1, c1, r2, c2] or {r1, c1, r2, c2}",
            },
            "anchor": {
                "oneOf": [{**anchor_tuple, "nullable": True}, anchor_object],
                "description": "Optional 1-based [row, col] or {row, col} base cell for relative formula references (null or omitted defaults to top-left of ranges[0])",
            },
            "type": {"type": "string", "enum": sorted_types},
            "operator": {
                "type": "string",
                "nullable": True,
                "enum": [*sorted_operators, None],
            },
            "formula1": {
                "type": "string",
                "nullable": True,
                "minLength": 1,
                "maxLength": MAX_FORMULA_CHARS,
            },
            "formula2": {
                "type": "string",
                "nullable": True,
                "minLength": 1,
                "maxLength": MAX_FORMULA_CHARS,
            },
            "allow_blank": {"type": "boolean", "default": True},
            "show_dropdown": {"type": "boolean", "default": True},
            "show_input_message": {"type": "boolean", "default": False},
            "prompt_title": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_PROMPT_TITLE_CHARS,
            },
            "prompt": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_PROMPT_CHARS,
            },
            "show_error_message": {"type": "boolean", "default": True},
            "error_style": {"type": "string", "enum": sorted_error_styles, "default": "stop"},
            "error_title": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_ERROR_TITLE_CHARS,
            },
            "error": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_ERROR_CHARS,
            },
        },
        {
            "sheet": "Sheet1",
            "ranges": [[2, 1, 10, 1]],
            "type": "whole",
            "operator": "between",
            "formula1": "0",
            "formula2": "100",
            "allow_blank": True,
            "error_style": "stop",
            "error_title": "Invalid Count",
            "error": "Value must be a whole number between 0 and 100.",
        },
    )

    actions["validation_delete"] = (
        [],
        {
            "sheet": sheet,
            "id": {
                **rule_uuid,
                "description": "UUID of the specific validation rule to delete (mutually exclusive with r1/c1/r2/c2)",
            },
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
        },
        {"sheet": "Sheet1", "r1": 2, "c1": 1, "r2": 10, "c2": 1},
    )

    schemas["ClipboardValidations"] = {
        "type": "object", "required": ["workbook_id", "rules"], "additionalProperties": False,
        "properties": {"workbook_id": {"type":"string", "format":"uuid"},
                       "rules": copy.deepcopy(schemas["SheetGeometryImport"]["properties"]["data_validations"])},
        "description": "Source-coordinate rules clipped to a rectangular full copy. Paste with origin_row and origin_col only.",
    }
    schemas["ClipboardResponse"]["properties"]["clipboard_validations"] = {"$ref":"#/components/schemas/ClipboardValidations"}
    actions["paste"][1]["clipboard_validations"] = {"$ref":"#/components/schemas/ClipboardValidations"}
    direct = copy.deepcopy(actions["validation_set"][1])
    direct.pop("sheet")
    actions["paste"][1]["validations"] = {
        "type":"array", "maxItems":MAX_RULES_PER_SHEET,
        "description":"Destination-coordinate rules for full paste. Exclusive with clipboard_validations.",
        "items":{"type":"object", "properties":direct, "required":["type","ranges"], "additionalProperties":False},
    }
    # Extend Receipt and Error schemas with validation fields.
    schemas["Receipt"]["properties"].update(
        validation={
            "$ref": "#/components/schemas/ValidationRule",
            "description": "Canonical data validation rule created or updated by validation_set",
        },
        cleared_range={
            "type": "boolean",
            "description": "validation_delete by range only: true when at least one rule was modified or deleted",
        },
        validation_warnings={
            "type": "array",
            "maxItems": MAX_REPORTED_VIOLATIONS,
            "items": {"$ref": "#/components/schemas/ValidationViolation"},
            "description": "Up to 100 warning/information data validation violations recorded on a committed cell-writing operation",
        },
        validation_warning_count={
            "type": "integer",
            "minimum": 1,
            "description": "Total count of warning/information data validation violations on a committed operation; present only when nonzero",
        },
    )
    schemas["Error"]["properties"].update(
        validation_errors={
            "type": "array",
            "maxItems": MAX_REPORTED_VIOLATIONS,
            "items": {"$ref": "#/components/schemas/ValidationViolation"},
            "description": "VALIDATION_FAILED (422) only: up to 100 stop data validation violations that rolled back the operation",
        },
        violation_count={
            "type": "integer",
            "minimum": 1,
            "description": "VALIDATION_FAILED (422) only: total count of stop data validation violations",
        },
    )


def install_operation_constraints(schemas):
    """Attach id vs rectangle target oneOf constraint after Operation schemas are materialized."""
    if "ValidationDeleteOperation" in schemas:
        schemas["ValidationDeleteOperation"]["oneOf"] = [
            {
                "required": ["id"],
                "not": {"anyOf": [{"required": ["r1"]}, {"required": ["c1"]}, {"required": ["r2"]}, {"required": ["c2"]}]},
            },
            {
                "required": ["r1", "c1", "r2", "c2"],
                "not": {"required": ["id"]},
            },
        ]


# ---------------------------------------------------------------------------
# State-Checked Route Handlers & Stored-Calculation Scope Helpers
# ---------------------------------------------------------------------------

_READ_ALLOWED = frozenset({"expected_state", "sheet", "row", "col", "r1", "c1", "r2", "c2"})
_CHOICES_ALLOWED = frozenset({"expected_state", "sheet", "row", "col", "limit"})
_AUDIT_ALLOWED = frozenset({"expected_state", "sheet", "r1", "c1", "r2", "c2", "rule_id", "after", "limit"})


def _check_keys(body, allowed, label):
    require(isinstance(body, dict), "INVALID_ARGUMENT", f"{label} request must be an object")
    unknown = sorted(set(body) - allowed)
    require(not unknown, "INVALID_ARGUMENT", f"Unknown {label} field(s): {', '.join(unknown)}")


def _require_expected_state(body):
    expected = body.get("expected_state")
    require(isinstance(expected, str) and bool(expected), "INVALID_ARGUMENT", "expected_state is required")
    return expected


def _optional_sheet(body):
    sheet = body.get("sheet")
    if sheet is None:
        return None
    require(isinstance(sheet, str) and bool(sheet), "INVALID_ARGUMENT", "sheet must be a non-empty string")
    return sheet


def _static_formula_scope(book, sheet_id, expr, anchor, row, col):
    """Return concrete target rectangle(s) if ``expr`` is a pure static ref/range, else ``None`` (whole workbook)."""
    dr, dc = row - anchor[0], col - anchor[1]
    src = expr if expr.startswith("=") else "=" + expr
    try:
        if dr != 0 or dc != 0:
            src = translate(src, dr, dc)
        tree = Parser(src[1:]).parse()
    except (FormulaError, Unmaintainable):
        return []

    kind = tree[0]
    if kind == "ref":
        try:
            s1, s2, rkind, r, c = parse_ref_endpoint(tree[1])
        except FormulaError:
            return []
        if rkind != "cell" or s2 is not None:
            return None
        try:
            target = book.sheet(s1) if s1 is not None else sheet_id
        except EngineError:
            return []
        return [(target, r, c, r, c)]

    if kind == "range" and tree[2][0] == "ref" and tree[3][0] == "ref":
        try:
            s1, s1_last, k1, r1, c1 = parse_ref_endpoint(tree[2][1])
            s2, s2_last, k2, r2, c2 = parse_ref_endpoint(tree[3][1])
        except FormulaError:
            return []
        if k1 != k2 or s1_last is not None or s2_last is not None:
            return None
        if s1 is not None and s2 is not None and s1 != s2:
            return None
        ref_sheet = s1 if s1 is not None else s2
        try:
            target = book.sheet(ref_sheet) if ref_sheet is not None else sheet_id
        except EngineError:
            return []
        if k1 == "cell":
            return [(target, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))]
        if k1 == "col":
            return [(target, 1, min(c1, c2), MAX_ROWS, max(c1, c2))]
        if k1 == "row":
            return [(target, min(r1, r2), 1, max(r1, r2), MAX_COLS)]
    return None


def _choices_scope(book, sheet, row, col):
    sid = book.sheet(sheet)
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < FORMAT_VERSION:
        return []
    idx = validations.SheetValidationIndex(validations.sheet_rules(book.db, sid))
    rule = idx.rule_for(row, col)
    if rule is None or rule["type"] != "list":
        return []
    formula1 = rule["formula1"]
    if not isinstance(formula1, str) or not formula1.startswith("="):
        return []
    return _static_formula_scope(book, sid, formula1, rule["anchor"], row, col)


def _audit_scope(book, sheet, rect, rule_id, after_key):
    if sheet is not None:
        target_sid = book.sheet(sheet)
        sheet_ids = [target_sid]
    else:
        sheet_ids = [r[0] for r in book.db.execute("SELECT id FROM sheets ORDER BY position, id")]
    if after_key is not None:
        require(after_key[0] in set(sheet_ids), "INVALID_ARGUMENT", "Unknown audit cursor sheet_id")
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < FORMAT_VERSION:
        return []

    rects = []
    for sid in sheet_ids:
        all_rules = validations.sheet_rules(book.db, sid)
        if not all_rules:
            continue
        for rule in all_rules:
            if rule_id is not None and rule["id"] != rule_id:
                continue
            clipped = []
            for rr1, cc1, rr2, cc2 in rule["ranges"]:
                qr1 = max(rr1, rect[0]) if rect is not None else rr1
                qc1 = max(cc1, rect[1]) if rect is not None else cc1
                qr2 = min(rr2, rect[2]) if rect is not None else rr2
                qc2 = min(cc2, rect[3]) if rect is not None else cc2
                if qr1 <= qr2 and qc1 <= qc2:
                    clipped.append((sid, qr1, qc1, qr2, qc2))
            if not clipped or rule["type"] == "any":
                continue
            f1, f2 = rule.get("formula1"), rule.get("formula2")
            if (
                rule["type"] == "custom"
                or (isinstance(f1, str) and f1.startswith("="))
                or (isinstance(f2, str) and f2.startswith("="))
            ):
                return None
            rects.extend(clipped)
    return rects


def read_validations(book, body, *, listing=validations._list_rules_pinned):
    """Handle POST /v1/workbooks/{id}/validations."""
    _check_keys(body, _READ_ALLOWED, "validations")
    expected = _require_expected_state(body)
    sheet = _optional_sheet(body)
    row = body.get("row")
    col = body.get("col")
    if row is not None or col is not None:
        require(row is not None and col is not None, "INVALID_ARGUMENT", "Cell filter requires both row and col")
        row = integer(row, 1, MAX_ROWS, "row")
        col = integer(col, 1, MAX_COLS, "col")
    rect = validations._validate_optional_rect(body.get("r1"), body.get("c1"), body.get("r2"), body.get("c2"))
    require(
        not (row is not None and rect is not None),
        "INVALID_ARGUMENT",
        "Specify either row/col or r1/c1/r2/c2, not both",
    )

    with book.lock:
        deadline = time.monotonic() + 2.0
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            book.refresh(deadline=deadline)
            require(
                expected == book.state(),
                "STALE_STATE",
                "Refresh rules before continuing",
                409,
            )
            with sql_deadline(book.db, deadline):
                return listing(
                    book, sheet=sheet, row=row, col=col, rect=rect, deadline=deadline
                )
        finally:
            book.db.execute("ROLLBACK")


def read_choices(book, body, *, cancel_event=None):
    """Handle POST /v1/workbooks/{id}/validations/choices with stored-calculation wait-before-pin."""
    _check_keys(body, _CHOICES_ALLOWED, "validation choices")
    expected = _require_expected_state(body)
    sheet = body.get("sheet", "Sheet1")
    require(isinstance(sheet, str) and bool(sheet), "INVALID_ARGUMENT", "sheet must be a non-empty string")
    row = integer(body.get("row"), 1, MAX_ROWS, "row")
    col = integer(body.get("col"), 1, MAX_COLS, "col")
    limit = integer(body.get("limit", 256), 1, MAX_LIST_CHOICES, "limit")

    deadline = time.monotonic() + 2.0
    with calculation_wait.wait_and_pin(
        book,
        lambda b: _choices_scope(b, sheet, row, col),
        deadline=deadline,
        expected_state=expected,
        cancel_event=cancel_event,
        stale_message="Refresh rules before continuing",
    ):
        read_deadline = max(deadline, time.monotonic() + 2.0)
        with sql_deadline(book.db, read_deadline, cancel_event=cancel_event):
            return validations._list_choices_pinned(
                book,
                sheet,
                row,
                col,
                limit=limit,
                deadline=read_deadline,
                transactional=False,
            )


def read_audit(book, body, *, cancel_event=None):
    """Handle POST /v1/workbooks/{id}/validations/audit with stored-calculation wait-before-pin."""
    _check_keys(body, _AUDIT_ALLOWED, "validation audit")
    expected = _require_expected_state(body)
    sheet = _optional_sheet(body)
    rect = validations._validate_optional_rect(body.get("r1"), body.get("c1"), body.get("r2"), body.get("c2"))
    rule_id = body.get("rule_id")
    if rule_id is not None:
        require(validations._is_canonical_uuid(rule_id), "INVALID_ARGUMENT", "Invalid rule_id")
    after_key = validations._parse_audit_cursor(body.get("after"))
    limit = integer(body.get("limit", 200), 1, MAX_AUDIT_LIMIT, "limit")

    deadline = time.monotonic() + 2.0
    with calculation_wait.wait_and_pin(
        book,
        lambda b: _audit_scope(b, sheet, rect, rule_id, after_key),
        deadline=deadline,
        expected_state=expected,
        cancel_event=cancel_event,
        stale_message="Refresh rules before continuing",
    ):
        # Stop at a resumable cursor before the HTTP budget expires. Leave
        # headroom for serialization, scheduling and delivery even under load.
        pinned = time.monotonic()
        read_deadline = min(pinned + 1.75, max(pinned + 0.05, deadline - 0.25))
        with sql_deadline(book.db, read_deadline + 0.5, cancel_event=cancel_event):
            return validations._audit_workbook_pinned(
                book,
                sheet=sheet,
                rect=rect,
                rule_id=rule_id,
                after_key=after_key,
                limit=limit,
                deadline=read_deadline,
                transactional=False,
                cancel_event=cancel_event,
            )
