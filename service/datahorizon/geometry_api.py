# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for native format v10 sheet geometry (merges, sheet properties, extended presentation)."""
from .formula import MAX_COLS, MAX_ROWS
from .geometry import MAX_MERGES_PER_SHEET, MAX_MERGES_PER_WORKBOOK, VISIBILITIES
from .metadata import (
    COL_WIDTH_BOUNDS,
    ROW_HEIGHT_BOUNDS,
    V10_MAX_FROZEN_COLUMNS,
    V10_MAX_FROZEN_ROWS,
    V10_MAX_RANGES,
)


def install(schemas, actions):
    sheet = {"type": "string", "minLength": 1, "description": "Sheet name or stable sheet ID", "default": "Sheet1"}
    row = {"type": "integer", "minimum": 1, "maximum": MAX_ROWS}
    col = {"type": "integer", "minimum": 1, "maximum": MAX_COLS}
    rect = {"r1": row, "c1": col, "r2": row, "c2": col}
    tab_color = {
        "type": "string",
        "nullable": True,
        "pattern": "^#[0-9A-Fa-f]{6}$",
        "description": "Hex RGB sheet tab color (#RRGGBB) or null to clear",
    }

    schemas["MergeRange"] = {
        "type": "array",
        "minItems": 4,
        "maxItems": 4,
        "items": {"type": "integer", "minimum": 1},
        "description": "Inclusive 1-based merged rectangle [r1, c1, r2, c2] spanning at least two cells",
        "example": [10, 1, 11, 2],
    }
    schemas["RelativeMergeRange"] = {
        "type": "array",
        "minItems": 4,
        "maxItems": 4,
        "items": {"type": "integer", "minimum": 0},
        "description": "Inclusive 0-based relative merged rectangle [dr1, dc1, dr2, dc2] inside a clipboard/paste matrix",
        "example": [0, 0, 1, 1],
    }
    schemas["MergesReadRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": sheet,
            **rect,
        },
        "description": (
            f"Read state-checked merged ranges on a sheet (at most {MAX_MERGES_PER_SHEET:,} per sheet and "
            f"{MAX_MERGES_PER_WORKBOOK:,} per workbook). Supply r1/c1/r2/c2 to filter to ranges overlapping a viewport."
        ),
        "example": {"expected_state": "copy-from-workbook-info", "sheet": "Sheet1"},
    }
    schemas["MergesCatalog"] = {
        "type": "object",
        "required": ["state", "sheet", "ranges"],
        "properties": {
            "state": {"type": "string"},
            "sheet": {"type": "string", "description": "Stable sheet UUID"},
            "ranges": {"type": "array", "items": {"$ref": "#/components/schemas/MergeRange"}},
        },
        "example": {"state": "copy-from-workbook-info", "sheet": "sheet-uuid", "ranges": [[10, 1, 11, 2]]},
    }
    schemas["DiscardSample"] = {
        "type": "object",
        "required": ["row", "col", "cell", "preview"],
        "properties": {
            "row": row,
            "col": col,
            "cell": {"type": "string"},
            "preview": {"type": "string"},
        },
    }

    actions["merge_cells"] = (
        ["r1", "c1", "r2", "c2"],
        {
            "sheet": sheet,
            **rect,
            "confirm_discard": {
                "type": "boolean",
                "default": False,
                "description": "Set true after reviewing MERGE_DISCARD_REQUIRED (409) to discard populated non-anchor cells",
            },
            "center": {
                "type": "boolean",
                "default": False,
                "description": "Also apply horizontal center alignment to the anchor cell in the same atomic operation",
            },
        },
        {"sheet": "Sheet1", "r1": 10, "c1": 1, "r2": 11, "c2": 2},
    )
    actions["unmerge_cells"] = (
        ["r1", "c1", "r2", "c2"],
        {"sheet": sheet, **rect},
        {"sheet": "Sheet1", "r1": 10, "c1": 1, "r2": 11, "c2": 2},
    )
    actions["sheet_properties_set"] = (
        ["sheet"],
        {
            "sheet": {"type": "string", "minLength": 1, "description": "Sheet name or stable sheet ID"},
            "visibility": {
                "type": "string",
                "enum": list(VISIBILITIES),
                "description": "Sheet visibility; hiding the last visible sheet rejects with LAST_VISIBLE_SHEET",
            },
            "tab_color": tab_color,
        },
        {"sheet": "Sheet1", "tab_color": "#4472C4"},
    )

    # Extend paste action schema with optional relative merges and format-paste discard confirmation.
    actions["paste"][1]["merges"] = {
        "type": "array",
        "items": {"$ref": "#/components/schemas/RelativeMergeRange"},
        "description": "Optional relative 0-based merged ranges from /clipboard; recreated on destination for all/formats paste",
    }
    actions["paste"][1]["confirm_discard"] = {
        "type": "boolean",
        "default": False,
        "description": "Required when mode='formats' pastes merges over populated covered cells",
    }

    # Document extended v10 presentation keys on metadata_set payload description.
    actions["metadata_set"][1]["payload"]["description"] = (
        f"Presentation or list payload. Format v10 presentation adds default_row_height ({ROW_HEIGHT_BOUNDS[0]}–{ROW_HEIGHT_BOUNDS[1]}), "
        f"default_column_width ({COL_WIDTH_BOUNDS[0]}–{COL_WIDTH_BOUNDS[1]}), row_ranges/column_ranges/hidden_row_ranges/hidden_column_ranges "
        f"(up to {V10_MAX_RANGES:,} sorted non-overlapping 0-based intervals), and frozen_rows/frozen_columns up to "
        f"{V10_MAX_FROZEN_ROWS}/{V10_MAX_FROZEN_COLUMNS}."
    )

    schemas["Receipt"]["properties"].update(
        merged_range={"$ref": "#/components/schemas/MergeRange"},
        discarded_count={"type": "integer", "minimum": 0},
        removed_ranges={"type": "array", "items": {"$ref": "#/components/schemas/MergeRange"}},
        visibility={"type": "string", "enum": list(VISIBILITIES)},
        tab_color=tab_color,
    )
    schemas["Error"]["properties"].update(
        discard_count={
            "type": "integer",
            "minimum": 1,
            "description": "MERGE_DISCARD_REQUIRED only: count of populated covered cells that would be cleared",
        },
        samples={
            "type": "array",
            "maxItems": 100,
            "items": {"$ref": "#/components/schemas/DiscardSample"},
            "description": "MERGE_DISCARD_REQUIRED only: first 100 populated covered cells",
        },
    )
