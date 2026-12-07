# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for native format v11 cell styles and per-sheet RLE row/column default styles."""
from .borders import ALL_BORDER_SIDES, BORDER_STYLES
from .styles import (
    ALL_ALIGNS,
    GRADIENT_TYPES,
    MAX_GRADIENT_STOPS,
    MAX_INDENT,
    MAX_PALETTE_STYLES,
    MAX_SET_RANGES,
    MAX_STYLE_RANGES,
    PATTERN_NAMES,
    UNDERLINES,
    VALIGNS,
    VERT_ALIGNS,
)


def install(schemas, actions):
    sheet = {"type": "string", "minLength": 1, "description": "Sheet name or stable sheet ID", "default": "Sheet1"}
    hex_color = {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"}
    nullable_hex_color = {"type": "string", "nullable": True, "pattern": "^#[0-9a-fA-F]{6}$"}

    schemas["GradientStop"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["position", "color"],
        "properties": {
            "position": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "color": hex_color,
        },
    }
    schemas["PatternFill"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["type", "pattern"],
        "properties": {
            "type": {"type": "string", "enum": ["pattern"]},
            "pattern": {"type": "string", "enum": list(PATTERN_NAMES)},
            "fg_color": nullable_hex_color,
            "bg_color": nullable_hex_color,
        },
    }
    schemas["GradientFill"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["type", "gradient_type", "stops"],
        "properties": {
            "type": {"type": "string", "enum": ["gradient"]},
            "gradient_type": {"type": "string", "enum": list(GRADIENT_TYPES)},
            "degree": {"type": "number", "minimum": 0.0, "maximum": 360.0},
            "left": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "right": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "top": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "bottom": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "stops": {
                "type": "array",
                "minItems": 2,
                "maxItems": MAX_GRADIENT_STOPS,
                "items": {"$ref": "#/components/schemas/GradientStop"},
            },
        },
    }
    schemas["NoneFill"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["type"],
        "properties": {"type": {"type": "string", "enum": ["none"]}},
    }
    schemas["Fill"] = {
        "oneOf": [
            {"$ref": "#/components/schemas/PatternFill"},
            {"$ref": "#/components/schemas/GradientFill"},
            {"$ref": "#/components/schemas/NoneFill"},
        ],
        "description": "Pattern fill (18 Excel patterns), linear/path gradient fill (2–16 stops), or none; mutually exclusive with background",
    }

    # Extend the Style schema with all v11 properties.
    style_props = schemas["Style"]["properties"]
    style_props["font_size"] = {
        "type": "number",
        "minimum": 1,
        "maximum": 409,
        "multipleOf": 0.5,
        "description": "Font size in points (1–409 in 0.5-point increments; integer 6–72 stays v1–v10 compatible)",
    }
    style_props["align"] = {"type": "string", "enum": list(ALL_ALIGNS)}
    style_props["valign"] = {"type": "string", "enum": list(VALIGNS)}
    style_props["indent"] = {"type": "integer", "minimum": 0, "maximum": MAX_INDENT}
    style_props["rotation"] = {
        "type": "integer",
        "minimum": -90,
        "maximum": 90,
        "description": "Text rotation in degrees (-90 to 90); mutually exclusive with vertical_text: true",
    }
    style_props["vertical_text"] = {
        "type": "boolean",
        "description": "Stacked top-to-bottom vertical text (OOXML textRotation=255); mutually exclusive with non-zero rotation",
    }
    style_props["shrink_to_fit"] = {"type": "boolean"}
    style_props["underline"] = {"type": "string", "enum": list(UNDERLINES)}
    style_props["strike"] = {"type": "boolean"}
    style_props["vert_align"] = {"type": "string", "enum": list(VERT_ALIGNS)}
    style_props["fill"] = {"$ref": "#/components/schemas/Fill"}
    style_props["border_color"] = {**hex_color, "description": "Default RGB color for cardinal border edges"}
    for side in ALL_BORDER_SIDES:
        style_props[f"border_{side}"] = {"type": "string", "enum": list(BORDER_STYLES)}
        style_props[f"border_{side}_color"] = hex_color

    schemas["StyleIndexRange"] = {
        "type": "array",
        "minItems": 3,
        "maxItems": 3,
        "items": {"type": "integer", "minimum": 0},
        "description": "Inclusive 1-based [start, end, style_index] run-length default style interval",
        "example": [2, 4, 0],
    }
    schemas["AxisRangePair"] = {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": {"type": "integer", "minimum": 1},
        "description": "Inclusive 1-based [start, end] row or column range",
        "example": [2, 4],
    }
    schemas["SheetStylesReadRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": sheet,
        },
        "description": "Read palette-deduplicated RLE row and column default styles for a sheet.",
        "example": {"expected_state": "copy-from-workbook-info", "sheet": "Sheet1"},
    }
    schemas["SheetStylesCatalog"] = {
        "type": "object",
        "required": ["state", "sheet", "styles", "row_ranges", "column_ranges"],
        "properties": {
            "state": {"type": "string"},
            "sheet": {"type": "string", "description": "Stable sheet UUID"},
            "styles": {
                "type": "array",
                "maxItems": MAX_PALETTE_STYLES,
                "items": {"$ref": "#/components/schemas/Style"},
            },
            "row_ranges": {
                "type": "array",
                "maxItems": MAX_STYLE_RANGES,
                "items": {"$ref": "#/components/schemas/StyleIndexRange"},
            },
            "column_ranges": {
                "type": "array",
                "maxItems": MAX_STYLE_RANGES,
                "items": {"$ref": "#/components/schemas/StyleIndexRange"},
            },
        },
        "example": {
            "state": "copy-from-workbook-info",
            "sheet": "sheet-uuid",
            "styles": [{"bold": True, "background": "#fff2cc"}],
            "row_ranges": [[1, 1, 0]],
            "column_ranges": [],
        },
    }

    actions["sheet_styles_set"] = (
        ["axis", "ranges"],
        {
            "sheet": sheet,
            "axis": {"type": "string", "enum": ["row", "column"]},
            "ranges": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_SET_RANGES,
                "items": {"$ref": "#/components/schemas/AxisRangePair"},
            },
            "style": {"$ref": "#/components/schemas/Style", "default": {}},
            "replace_style": {
                "type": "boolean",
                "default": False,
                "description": "Replace existing default styles on the target ranges instead of patching (pass style={} to clear)",
            },
        },
        {
            "sheet": "Sheet1",
            "axis": "column",
            "ranges": [[2, 4]],
            "style": {"format": "fixed2", "bold": True},
        },
    )

    schemas["Receipt"]["properties"].update(
        axis={"type": "string", "enum": ["row", "column"]},
        row_ranges_count={"type": "integer", "minimum": 0},
        column_ranges_count={"type": "integer", "minimum": 0},
        styles_count={"type": "integer", "minimum": 0},
    )
