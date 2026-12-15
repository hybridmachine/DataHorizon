# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for native format v13 Excel tables (sheet_table) and standalone AutoFilter."""
from .formula import MAX_COLS, MAX_ROWS
from .sheet_tables import (
    FILTER_OPS,
    MAX_COLUMN_FORMULA_BYTES,
    MAX_COLUMN_NAME_CHARS,
    MAX_FILTER_CRITERIA,
    MAX_SHEET_TABLES,
    MAX_STYLE_NAME_CHARS,
    TOTALS_FUNCTIONS,
)


def install(schemas, actions):
    sheet = {"type": "string", "minLength": 1, "description": "Sheet name or stable sheet ID", "default": "Sheet1"}
    row = {"type": "integer", "minimum": 1, "maximum": MAX_ROWS}
    col = {"type": "integer", "minimum": 1, "maximum": MAX_COLS}
    table_id = {"type": "string", "format": "uuid"}
    table_name = {
        "type": "string",
        "minLength": 1,
        "maxLength": 255,
        "description": "Workbook-unique table identifier (disjoint from workbook-scoped defined names)",
    }
    scalar = {"oneOf": [{"type": "string", "nullable": True}, {"type": "number"}, {"type": "boolean"}]}

    schemas["SheetTableFilter"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["col", "op"],
        "properties": {
            "col": col,
            "op": {"type": "string", "enum": sorted(FILTER_OPS)},
            "value": scalar,
            "value_kind": {"type": "string", "enum": ["date", "time", "datetime"]},
        },
    }
    schemas["SheetTableColumn"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["name"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": MAX_COLUMN_NAME_CHARS},
            "totals_function": {"type": "string", "nullable": True, "enum": [*sorted(TOTALS_FUNCTIONS), None]},
            "totals_formula": {"type": "string", "nullable": True, "minLength": 2, "maxLength": MAX_COLUMN_FORMULA_BYTES},
            "calculated_formula": {"type": "string", "nullable": True, "minLength": 2, "maxLength": MAX_COLUMN_FORMULA_BYTES},
        },
    }
    schemas["SheetTableStyle"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "nullable": True, "minLength": 1, "maxLength": MAX_STYLE_NAME_CHARS},
            "show_first_column": {"type": "boolean"},
            "show_last_column": {"type": "boolean"},
            "show_row_stripes": {"type": "boolean"},
            "show_column_stripes": {"type": "boolean"},
        },
    }
    schemas["SheetTable"] = {
        "type": "object",
        "required": ["id", "name", "sheet_id", "sheet", "r1", "c1", "r2", "c2", "header_row", "totals_row", "columns", "auto_filter", "filters"],
        "properties": {
            "id": table_id,
            "name": table_name,
            "sheet_id": {"type": "string", "format": "uuid"},
            "sheet": {"type": "string", "nullable": True},
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
            "header_row": {"type": "boolean"},
            "totals_row": {"type": "boolean"},
            "columns": {"type": "array", "minItems": 1, "maxItems": MAX_COLS, "items": {"$ref": "#/components/schemas/SheetTableColumn"}},
            "auto_filter": {"type": "boolean"},
            "filters": {"type": "array", "maxItems": MAX_FILTER_CRITERIA, "items": {"$ref": "#/components/schemas/SheetTableFilter"}},
            "style": {"oneOf": [{"$ref": "#/components/schemas/SheetTableStyle"}, {"type": "null"}]},
        },
    }
    schemas["AutoFilter"] = {
        "type": "object",
        "required": ["sheet_id", "sheet", "r1", "c1", "r2", "c2", "filters"],
        "properties": {
            "sheet_id": {"type": "string", "format": "uuid"},
            "sheet": {"type": "string", "nullable": True},
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
            "filters": {"type": "array", "maxItems": MAX_FILTER_CRITERIA, "items": {"$ref": "#/components/schemas/SheetTableFilter"}},
        },
    }
    schemas["SheetTablesReadRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": {"type": "string", "nullable": True, "description": "Optional sheet name or UUID filter"},
            "table_id": table_id,
            "name": table_name,
        },
        "example": {"expected_state": "copy-from-workbook-info"},
    }
    schemas["SheetTablesCatalog"] = {
        "type": "object",
        "required": ["state", "tables", "auto_filters"],
        "properties": {
            "state": {"type": "string"},
            "tables": {"type": "array", "maxItems": MAX_SHEET_TABLES, "items": {"$ref": "#/components/schemas/SheetTable"}},
            "auto_filters": {"type": "array", "items": {"$ref": "#/components/schemas/AutoFilter"}},
        },
        "description": "Native Excel-compatible grid tables (with structured-reference support) and standalone worksheet AutoFilters.",
    }

    column_input = {
        "oneOf": [
            {"type": "string", "minLength": 1, "maxLength": MAX_COLUMN_NAME_CHARS},
            {"$ref": "#/components/schemas/SheetTableColumn"},
        ]
    }
    actions["sheet_table_save"] = (
        [],
        {
            "table_id": {**table_id, "description": "Present to update or rename an existing sheet table"},
            "sheet": sheet,
            "name": table_name,
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
            "header_row": {"type": "boolean", "default": True},
            "totals_row": {"type": "boolean", "default": False},
            "columns": {"type": "array", "minItems": 1, "maxItems": MAX_COLS, "items": column_input, "description": "Optional on create (derived from header row cells when omitted)"},
            "auto_filter": {"type": "boolean", "default": True},
            "filters": {"type": "array", "maxItems": MAX_FILTER_CRITERIA, "items": {"$ref": "#/components/schemas/SheetTableFilter"}},
            "style": {"oneOf": [{"$ref": "#/components/schemas/SheetTableStyle"}, {"type": "null"}]},
        },
        {"sheet": "Sheet1", "name": "Sales", "r1": 1, "c1": 1, "r2": 10, "c2": 4, "header_row": True},
    )
    actions["sheet_table_delete"] = (
        [],
        {
            "table_id": table_id,
            "name": table_name,
            "sheet": sheet,
        },
        {"name": "Sales"},
    )
    actions["auto_filter_set"] = (
        ["r1", "c1", "r2", "c2"],
        {
            "sheet": sheet,
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
            "filters": {"type": "array", "maxItems": MAX_FILTER_CRITERIA, "items": {"$ref": "#/components/schemas/SheetTableFilter"}},
        },
        {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 20, "c2": 4, "filters": []},
    )
    actions["auto_filter_clear"] = (
        [],
        {"sheet": sheet},
        {"sheet": "Sheet1"},
    )

    schemas["Receipt"]["properties"].update(
        table_id={**table_id, "description": "Sheet table created, updated or deleted by this operation"},
        broken_table_formulas={"type": "array", "maxItems": MAX_SHEET_TABLES, "items": {"type": "string"},
                               "description": "Table names with newly broken calculated column or totals references"},
        auto_filter={"type": "object", "description": "Standalone AutoFilter set by this operation"},
    )


def install_list_extensions(schemas):
    """Add table_id / auto_filter projection fields strictly to ListRequest / ListValuesRequest / ListExportRequest."""
    extra_list = {
        "table_id": {
            "type": "string",
            "format": "uuid",
            "description": "Optional sheet_table UUID to project directly (fills r1..c2, header, and default filters)",
        },
        "auto_filter": {
            "type": "boolean",
            "description": "When true, project the sheet's standalone AutoFilter directly",
        },
    }
    for name in ("ListRequest", "ListValuesRequest", "ListExportRequest"):
        if name in schemas:
            schemas[name]["properties"].update(extra_list)
    if "SheetTableDeleteOperation" in schemas:
        schemas["SheetTableDeleteOperation"]["anyOf"] = [{"required": ["table_id"]}, {"required": ["name"]}]
