# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for workbook- and sheet-scoped defined names (ranges, constants, and formula expressions)."""
from .formula import MAX_COLS, MAX_ROWS
from .names import MAX_COMMENT_CHARS, MAX_FORMULA_BYTES, MAX_NAMES


def install(schemas, actions):
    name = {
        "type": "string",
        "minLength": 1,
        "maxLength": 255,
        "description": f"Name identifier of at most 255 characters; at most {MAX_NAMES:,} names per workbook",
    }
    reference = {
        "type": "string",
        "minLength": 1,
        "description": "Sheet-qualified cell or rectangle such as Sheet1!A1:B2 or 'My Sheet'!C3",
    }
    name_id = {"type": "string", "format": "uuid"}
    sheet_ref = {
        "type": "string",
        "nullable": True,
        "description": "Sheet name or stable UUID; null or omitted means workbook scope",
    }
    target = {
        **reference,
        "description": reference["description"] + ". Required when creating or retargeting a range name; may be omitted when renaming an unbroken range name",
    }
    formula = {
        "type": "string",
        "minLength": 2,
        "maxLength": MAX_FORMULA_BYTES,
        "description": "Formula or constant expression starting with '=' (e.g. '=0.2', '=SUM(Sheet1!$A$1:$A$10)', '=LAMBDA(x, x*2)')",
    }
    comment = {
        "type": "string",
        "nullable": True,
        "maxLength": MAX_COMMENT_CHARS,
        "description": "Optional descriptive comment (at most 1,024 printable characters)",
    }

    actions["name_save"] = (
        ["name"],
        {
            "name": name,
            "kind": {"type": "string", "enum": ["range", "expression"], "description": "Range reference (default) or formula/constant expression (native format 13)"},
            "reference": target,
            "formula": formula,
            "scope_sheet": sheet_ref,
            "hidden": {"type": "boolean", "default": False, "description": "Hide name from default UI listings while keeping it evaluable in formulas"},
            "comment": comment,
            "base_sheet": sheet_ref,
            "base_row": {"type": "integer", "nullable": True, "minimum": 1, "maximum": MAX_ROWS, "description": "1-based origin row for relative references in expression names (null clears)"},
            "base_col": {"type": "integer", "nullable": True, "minimum": 1, "maximum": MAX_COLS, "description": "1-based origin column for relative references in expression names (null clears)"},
            "name_id": {**name_id, "description": "Present to rename, retarget or update an existing name"},
            "sheet": {"type": "string"},
        },
        {"name": "Quantities", "reference": "Sheet1!B2:B4"},
    )
    actions["name_delete"] = (
        ["name_id"],
        {"name_id": name_id, "sheet": {"type": "string"}},
        {"name_id": "00000000-0000-4000-8000-000000000000"},
    )

    schemas["NamesReadRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "name": name,
            "scope_sheet": sheet_ref,
            "include_hidden": {"type": "boolean", "default": True},
        },
        "example": {"expected_state": "copy-from-workbook-info"},
    }
    schemas["WorkbookName"] = {
        "type": "object",
        "required": ["id", "name", "kind", "sheet_id", "row1", "col1", "row2", "col2", "sheet", "reference", "broken", "scope_sheet_id", "scope_sheet", "formula", "hidden", "comment"],
        "properties": {
            "id": name_id,
            "name": name,
            "kind": {"type": "string", "enum": ["range", "expression"]},
            "sheet_id": {"type": "string", "nullable": True},
            "row1": {"type": "integer", "nullable": True},
            "col1": {"type": "integer", "nullable": True},
            "row2": {"type": "integer", "nullable": True},
            "col2": {"type": "integer", "nullable": True},
            "sheet": {"type": "string", "nullable": True},
            "reference": {"type": "string", "nullable": True, "description": "Null when broken or when kind is expression"},
            "broken": {"type": "boolean"},
            "scope_sheet_id": {"type": "string", "format": "uuid", "nullable": True},
            "scope_sheet": {"type": "string", "nullable": True},
            "formula": {"type": "string", "nullable": True},
            "hidden": {"type": "boolean"},
            "comment": comment,
            "base_sheet_id": {"type": "string", "format": "uuid", "nullable": True},
            "base_row": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS},
            "base_col": {"type": "integer", "minimum": 1, "maximum": MAX_COLS},
        },
    }
    schemas["NameCatalog"] = {
        "type": "object",
        "required": ["state", "names"],
        "properties": {
            "state": {"type": "string"},
            "names": {"type": "array", "maxItems": MAX_NAMES, "items": {"$ref": "#/components/schemas/WorkbookName"}},
        },
        "description": "Workbook- and sheet-scoped defined names (ranges, constants, and formula expressions) usable directly in formulas, Python code, and navigation.",
    }
    schemas["Receipt"]["properties"].update(
        name_id={**name_id, "description": "Name created, changed or deleted by this operation"},
        broken_names={"type": "array", "items": {"type": "string"}, "description": "Names broken by this structural change"},
    )
