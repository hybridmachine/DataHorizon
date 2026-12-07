# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract and stateless preview handler for native format v11–v12 cell styles and sheet_styles."""
import math
import re

from .borders import ALL_BORDER_SIDES, BORDER_STYLES
from .format_codes import FormatCodeError, format_cell_display, parse_format_code
from .styles import (
    ALL_ALIGNS,
    ALL_FORMATS,
    GRADIENT_TYPES,
    MAX_GRADIENT_STOPS,
    MAX_INDENT,
    MAX_NUMBER_FORMAT_LENGTH,
    MAX_PALETTE_STYLES,
    MAX_SET_RANGES,
    MAX_STYLE_RANGES,
    PATTERN_NAMES,
    UNDERLINES,
    VALIGNS,
    VERT_ALIGNS,
)
from .temporal import Temporal

_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_PREVIEW_VALUE_KINDS = ("number", "text", "boolean", "date", "time", "datetime", "blank")
_MAX_PREVIEW_TEXT = 65_536


def _to_finite_float(raw_value, message):
    from .engine import EngineError
    try:
        val = float(raw_value)
    except (ValueError, OverflowError) as error:
        raise EngineError("INVALID_ARGUMENT", message) from error
    if not math.isfinite(val):
        raise EngineError("INVALID_ARGUMENT", message)
    return val


def preview_number_format(body):
    """Validate and preview an Excel format code against one sample value; no workbook required."""
    from .engine import EngineError, require

    require(isinstance(body, dict), "INVALID_ARGUMENT", "Format preview request must be a JSON object")
    extra = set(body) - {"code", "value", "value_kind"}
    require(not extra, "INVALID_ARGUMENT", f"Unsupported format preview field(s): {', '.join(sorted(extra))}")
    code = body.get("code")
    require(
        isinstance(code, str) and 1 <= len(code) <= MAX_NUMBER_FORMAT_LENGTH and _CTRL_CHAR_RE.search(code) is None,
        "INVALID_STYLE",
        f"code must be 1–{MAX_NUMBER_FORMAT_LENGTH} characters without control characters",
    )
    raw_value = body.get("value")
    value_kind = body.get("value_kind")
    if value_kind is not None:
        require(
            value_kind in _PREVIEW_VALUE_KINDS,
            "INVALID_ARGUMENT",
            f"value_kind must be one of {', '.join(_PREVIEW_VALUE_KINDS)}",
        )
        if value_kind == "blank":
            require(raw_value is None or raw_value == "", "INVALID_ARGUMENT", "blank value_kind requires null or empty value")
            val = None
        elif value_kind == "boolean":
            require(type(raw_value) is bool, "INVALID_ARGUMENT", "boolean value_kind requires a boolean value")
            val = raw_value
        elif value_kind == "text":
            require(
                isinstance(raw_value, str) and len(raw_value) <= _MAX_PREVIEW_TEXT,
                "INVALID_ARGUMENT",
                f"text value_kind requires a string value of at most {_MAX_PREVIEW_TEXT:,} characters",
            )
            val = raw_value
        elif value_kind == "number":
            if type(raw_value) in (int, float):
                val = _to_finite_float(raw_value, "number value_kind requires a finite numeric value")
            elif isinstance(raw_value, str):
                val = _to_finite_float(raw_value.strip(), "number value_kind requires a finite numeric value")
            else:
                raise EngineError("INVALID_ARGUMENT", "number value_kind requires a finite numeric value")
        else:
            require(isinstance(raw_value, str) and len(raw_value) <= 128, "INVALID_ARGUMENT", f"{value_kind} value_kind requires an ISO string value")
            try:
                val = Temporal(raw_value, value_kind)
            except ValueError as error:
                raise EngineError("INVALID_ARGUMENT", str(error)) from error
    else:
        if raw_value is None or type(raw_value) is bool:
            val = raw_value
        elif isinstance(raw_value, str):
            require(
                len(raw_value) <= _MAX_PREVIEW_TEXT,
                "INVALID_ARGUMENT",
                f"String preview value must be at most {_MAX_PREVIEW_TEXT:,} characters",
            )
            val = raw_value
        elif type(raw_value) in (int, float):
            val = _to_finite_float(raw_value, "Numeric preview value must be finite")
        else:
            raise EngineError("INVALID_ARGUMENT", "Preview value must be a JSON scalar or null")

    try:
        parsed = parse_format_code(code)
        valid = True
        kind = parsed.kind
        locale_ignored = bool(parsed.has_locale_tag or parsed.has_dbnum)
        error_msg = None
    except FormatCodeError as error:
        valid = False
        kind = "uninterpreted"
        locale_ignored = False
        error_msg = str(error)

    display_text, text_color = format_cell_display(val, code)
    require(len(display_text) <= _MAX_PREVIEW_TEXT, "READ_LIMIT", "Formatted preview exceeds maximum display length")
    return {
        "valid": valid,
        "display": display_text,
        "text_color": text_color,
        "kind": kind,
        "locale_ignored": locale_ignored,
        "error": error_msg,
    }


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

    # Extend the Style schema with all v11–v12 properties.
    style_props = schemas["Style"]["properties"]
    style_props["format"] = {
        "type": "string",
        "enum": list(ALL_FORMATS),
        "description": "Named format alias or 'custom' (requires number_format, native format v12)",
    }
    style_props["number_format"] = {
        "type": "string",
        "minLength": 1,
        "maxLength": MAX_NUMBER_FORMAT_LENGTH,
        "description": "Verbatim Excel custom number format code (required iff format is 'custom'; mutually exclusive with decimals, grouping, and currency)",
    }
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

    schemas["FormatPreviewRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["code"],
        "properties": {
            "code": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_NUMBER_FORMAT_LENGTH,
                "description": "Excel number format code to validate and render",
            },
            "value": {
                "oneOf": [
                    {"type": "string", "maxLength": _MAX_PREVIEW_TEXT, "nullable": True},
                    {"type": "number"},
                    {"type": "boolean"},
                ],
                "description": "Sample scalar value (number, string, boolean, ISO temporal string, or null)",
            },
            "value_kind": {
                "type": "string",
                "nullable": True,
                "enum": list(_PREVIEW_VALUE_KINDS),
                "description": "Optional explicit value kind (required to treat ISO strings as date/time/datetime)",
            },
        },
        "example": {"code": "#,##0.00;[Red]-#,##0.00", "value": -1234.5, "value_kind": "number"},
    }
    schemas["FormatPreviewResponse"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["valid", "display", "text_color", "kind", "locale_ignored", "error"],
        "properties": {
            "valid": {"type": "boolean"},
            "display": {"type": "string"},
            "text_color": nullable_hex_color,
            "kind": {
                "type": "string",
                "enum": ["general", "number", "date", "time", "datetime", "elapsed", "text", "uninterpreted"],
            },
            "locale_ignored": {"type": "boolean"},
            "error": {"type": "string", "nullable": True},
        },
        "example": {
            "valid": True,
            "display": "-1,234.50",
            "text_color": "#ff0000",
            "kind": "number",
            "locale_ignored": False,
            "error": None,
        },
    }

    schemas["Receipt"]["properties"].update(
        axis={"type": "string", "enum": ["row", "column"]},
        row_ranges_count={"type": "integer", "minimum": 0},
        column_ranges_count={"type": "integer", "minimum": 0},
        styles_count={"type": "integer", "minimum": 0},
    )
