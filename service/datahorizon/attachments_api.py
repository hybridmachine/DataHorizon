# SPDX-License-Identifier: GPL-3.0-only
"""OpenAPI contract for native format v14 cell attachments (hyperlinks, comments, and rich text)."""

from .attachments import (
    KINDS,
    MAX_ATTACHMENTS_PER_SHEET,
    MAX_ATTACHMENTS_PER_WORKBOOK,
    MAX_COMMENT_AUTHOR_CHARS,
    MAX_COMMENT_ENTRIES,
    MAX_COMMENT_TEXT_CHARS,
    MAX_HYPERLINK_DISPLAY_CHARS,
    MAX_HYPERLINK_TARGET_CHARS,
    MAX_HYPERLINK_TOOLTIP_CHARS,
    MAX_RICH_TEXT_END,
    MAX_RICH_TEXT_RUNS,
    PREVIEW_MAX_CHARS,
    RICH_TEXT_UNDERLINES,
    RICH_TEXT_VERT_ALIGNS,
    TARGET_KINDS,
)
from .formula import MAX_COLS, MAX_ROWS


def install(schemas, actions):
    sheet = {"type": "string", "minLength": 1, "description": "Sheet name or stable sheet ID", "default": "Sheet1"}
    row = {"type": "integer", "minimum": 1, "maximum": MAX_ROWS}
    col = {"type": "integer", "minimum": 1, "maximum": MAX_COLS}
    entry_id = {"type": "string", "format": "uuid"}
    utc_timestamp = {
        "type": "string",
        "format": "date-time",
        "nullable": True,
        "description": "ISO-8601 UTC timestamp (YYYY-MM-DDTHH:MM:SSZ) or null",
    }

    schemas["Hyperlink"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["target", "target_kind"],
        "properties": {
            "target": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_HYPERLINK_TARGET_CHARS,
                "description": "Canonical hyperlink target (http/https URL, mailto:, internal sheet/cell/range/name location, or stored-only file/UNC path)",
            },
            "target_kind": {
                "type": "string",
                "enum": list(TARGET_KINDS),
                "description": "Validated target classification: url, mailto, location, or file",
            },
            "display": {
                "type": "string",
                "maxLength": MAX_HYPERLINK_DISPLAY_CHARS,
                "description": "Optional display text metadata (omitted when absent)",
            },
            "tooltip": {
                "type": "string",
                "maxLength": MAX_HYPERLINK_TOOLTIP_CHARS,
                "description": "Optional hover tooltip text (omitted when absent)",
            },
        },
        "example": {
            "target": "https://example.com/",
            "target_kind": "url",
            "display": "Example site",
            "tooltip": "Project site",
        },
    }

    schemas["CommentEntry"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["id", "author", "created_at", "updated_at", "text"],
        "properties": {
            "id": entry_id,
            "author": {"type": "string", "maxLength": MAX_COMMENT_AUTHOR_CHARS},
            "created_at": utc_timestamp,
            "updated_at": utc_timestamp,
            "text": {"type": "string", "maxLength": MAX_COMMENT_TEXT_CHARS},
        },
        "example": {
            "id": "11111111-2222-4333-8444-555555555555",
            "author": "Reviewer",
            "created_at": "2026-12-09T12:00:00Z",
            "updated_at": None,
            "text": "Check this value.",
        },
    }

    schemas["CommentThread"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["resolved", "entries"],
        "properties": {
            "resolved": {"type": "boolean"},
            "entries": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_COMMENT_ENTRIES,
                "items": {"$ref": "#/components/schemas/CommentEntry"},
            },
        },
        "example": {
            "resolved": False,
            "entries": [schemas["CommentEntry"]["example"]],
        },
    }

    schemas["CommentPreview"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["resolved", "entry_count", "author", "created_at", "preview", "comment_omitted"],
        "properties": {
            "resolved": {"type": "boolean"},
            "entry_count": {"type": "integer", "minimum": 1, "maximum": MAX_COMMENT_ENTRIES},
            "author": {"type": "string", "maxLength": MAX_COMMENT_AUTHOR_CHARS},
            "created_at": utc_timestamp,
            "preview": {
                "type": "string",
                "maxLength": PREVIEW_MAX_CHARS,
                "description": f"First comment entry text truncated to at most {PREVIEW_MAX_CHARS} characters",
            },
            "comment_omitted": {
                "type": "boolean",
                "description": "True when additional replies or truncated text were omitted from preview=true reads",
            },
        },
        "example": {
            "resolved": False,
            "entry_count": 2,
            "author": "Reviewer",
            "created_at": "2026-12-09T12:00:00Z",
            "preview": "Check this value.",
            "comment_omitted": True,
        },
    }

    schemas["RichTextRunStyle"] = {
        "type": "object",
        "additionalProperties": False,
        "minProperties": 1,
        "properties": {
            "font_family": {
                "type": "string",
                "minLength": 1,
                "maxLength": 64,
                "description": "Single portable font family name without control characters, quotes, comma, or backslash",
            },
            "font_size": {
                "type": "number",
                "minimum": 1,
                "maximum": 409,
                "multipleOf": 0.5,
                "description": "Font size in points (1–409 in 0.5-pt steps)",
            },
            "bold": {"type": "boolean"},
            "italic": {"type": "boolean"},
            "underline": {"type": "string", "enum": list(RICH_TEXT_UNDERLINES)},
            "strike": {"type": "boolean"},
            "text_color": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
            "vert_align": {"type": "string", "enum": list(RICH_TEXT_VERT_ALIGNS)},
        },
        "example": {"bold": True, "text_color": "#1E40AF"},
    }

    schemas["RichTextRun"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["start", "end", "style"],
        "properties": {
            "start": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_RICH_TEXT_END - 1,
                "description": "Inclusive 0-based Unicode codepoint start offset",
            },
            "end": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_RICH_TEXT_END,
                "description": "Exclusive Unicode codepoint end offset (must satisfy start < end)",
            },
            "style": {"$ref": "#/components/schemas/RichTextRunStyle"},
        },
        "example": {"start": 0, "end": 7, "style": {"bold": True, "text_color": "#1E40AF"}},
    }

    schemas["RichText"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["runs"],
        "properties": {
            "runs": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_RICH_TEXT_RUNS,
                "items": {"$ref": "#/components/schemas/RichTextRun"},
                "description": "Strictly sorted, non-overlapping half-open [start, end) character formatting runs",
            },
        },
        "example": {
            "runs": [
                {"start": 0, "end": 7, "style": {"bold": True, "text_color": "#1E40AF"}},
            ],
        },
    }

    cursor_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["sheet_id", "row", "col", "kind"],
        "properties": {
            "sheet_id": {"type": "string", "format": "uuid"},
            "row": row,
            "col": col,
            "kind": {"type": "string", "enum": list(KINDS)},
        },
    }
    schemas["AttachmentCursor"] = cursor_schema

    schemas["AttachmentItem"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["sheet_id", "sheet", "row", "col", "kind", "payload"],
        "properties": {
            "sheet_id": {"type": "string", "format": "uuid"},
            "sheet": {"type": "string"},
            "row": row,
            "col": col,
            "kind": {"type": "string", "enum": list(KINDS)},
            "payload": {
                "oneOf": [
                    {"$ref": "#/components/schemas/Hyperlink"},
                    {"$ref": "#/components/schemas/CommentThread"},
                    {"$ref": "#/components/schemas/RichText"},
                ],
            },
        },
        "example": {
            "sheet_id": "11111111-2222-4333-8444-555555555555",
            "sheet": "Sheet1",
            "row": 1,
            "col": 1,
            "kind": "hyperlink",
            "payload": schemas["Hyperlink"]["example"],
        },
    }

    schemas["AttachmentsReadRequest"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["expected_state"],
        "properties": {
            "expected_state": {"type": "string", "minLength": 1},
            "sheet": {
                "type": "string",
                "minLength": 1,
                "nullable": True,
                "description": "Optional sheet name or stable UUID filter (required when r1/c1/r2/c2 range filter is provided)",
            },
            "kind": {
                "type": "string",
                "nullable": True,
                "enum": [*KINDS, None],
                "description": "Optional attachment kind filter: hyperlink, comment, or rich_text",
            },
            "r1": {**row, "nullable": True},
            "c1": {**col, "nullable": True},
            "r2": {**row, "nullable": True},
            "c2": {**col, "nullable": True},
            "resolved": {
                "type": "boolean",
                "nullable": True,
                "description": "Optional resolution filter (applies only to comments)",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 1000,
                "default": 200,
                "description": "Maximum number of attachment items to return in one page (1–1000, default 200)",
            },
            "after": {
                **cursor_schema,
                "nullable": True,
                "description": "Exclusive pagination cursor copied from the previous page's next_cursor",
            },
        },
        "description": (
            f"State-checked paginated listing of native cell attachments (at most {MAX_ATTACHMENTS_PER_SHEET:,} per sheet "
            f"and {MAX_ATTACHMENTS_PER_WORKBOOK:,} per workbook), subject to the 4 MiB response and 2-second read budgets."
        ),
        "example": {"expected_state": "copy-from-workbook-info", "sheet": "Sheet1", "limit": 200},
    }

    schemas["AttachmentsPage"] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["state", "items", "has_more", "next_cursor"],
        "properties": {
            "state": {"type": "string"},
            "items": {
                "type": "array",
                "maxItems": 1000,
                "items": {"$ref": "#/components/schemas/AttachmentItem"},
            },
            "has_more": {"type": "boolean"},
            "next_cursor": {
                **cursor_schema,
                "nullable": True,
                "description": "Pass as 'after' to fetch the next page when has_more is true; null on the final page",
            },
        },
        "description": "One consistent page of cell attachments ordered by (sheet_id, row, col, kind).",
        "example": {
            "state": "copy-from-workbook-info",
            "items": [schemas["AttachmentItem"]["example"]],
            "has_more": False,
            "next_cursor": None,
        },
    }

    # Document optional inline attachment fields on returned cells (/range & /clipboard).
    for cell_schema_name in ("ClipboardCell", "Cell"):
        if cell_schema_name in schemas:
            schemas[cell_schema_name]["properties"].update(
                hyperlink={"$ref": "#/components/schemas/Hyperlink"},
                comment={
                    "oneOf": [
                        {"$ref": "#/components/schemas/CommentThread"},
                        {"$ref": "#/components/schemas/CommentPreview"},
                    ],
                    "description": "Full CommentThread on normal reads, or compact CommentPreview when preview=true",
                },
                rich_text={"$ref": "#/components/schemas/RichText"},
            )

    # 8 managed attachment operations.
    actions["hyperlink_set"] = (
        ["row", "col", "target"],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "target": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_HYPERLINK_TARGET_CHARS,
                "description": "Hyperlink target; unsafe URI schemes (javascript:, vbscript:, data:, etc.) are rejected",
            },
            "target_kind": {
                "type": "string",
                "nullable": True,
                "enum": [*TARGET_KINDS, None],
                "description": "Explicit target kind (url, mailto, location, file); inferred when omitted or null",
            },
            "display": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_HYPERLINK_DISPLAY_CHARS,
            },
            "tooltip": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_HYPERLINK_TOOLTIP_CHARS,
            },
            "write_display_if_blank": {
                "type": "boolean",
                "nullable": True,
                "default": False,
                "description": "When true and the target cell is blank, write display (or target) as plain text into the cell",
            },
        },
        {
            "sheet": "Sheet1",
            "row": 1,
            "col": 5,
            "target": "https://example.com/",
            "display": "Example site",
            "tooltip": "Project site",
            "write_display_if_blank": True,
        },
    )

    actions["hyperlink_delete"] = (
        [],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
        },
        {"sheet": "Sheet1", "row": 1, "col": 5},
    )

    actions["comment_add"] = (
        ["row", "col", "text"],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "text": {"type": "string", "maxLength": MAX_COMMENT_TEXT_CHARS},
            "author": {
                "type": "string",
                "nullable": True,
                "maxLength": MAX_COMMENT_AUTHOR_CHARS,
                "default": "",
            },
            "created_at": utc_timestamp,
            "reply": {
                "type": "boolean",
                "nullable": True,
                "default": False,
                "description": "When true, requires an existing comment thread on the cell and appends a reply",
            },
        },
        {"sheet": "Sheet1", "row": 1, "col": 5, "author": "Reviewer", "text": "Check this value."},
    )

    actions["comment_edit"] = (
        ["row", "col", "entry_id", "text"],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "entry_id": entry_id,
            "text": {"type": "string", "maxLength": MAX_COMMENT_TEXT_CHARS},
        },
        {
            "sheet": "Sheet1",
            "row": 1,
            "col": 5,
            "entry_id": "11111111-2222-4333-8444-555555555555",
            "text": "Updated review note.",
        },
    )

    actions["comment_delete"] = (
        ["row", "col"],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "entry_id": {
                **entry_id,
                "nullable": True,
                "description": "Omit or null to delete the whole comment thread; provide an entry UUID to remove one entry",
            },
        },
        {"sheet": "Sheet1", "row": 1, "col": 5},
    )

    actions["comment_resolve"] = (
        ["row", "col", "resolved"],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "resolved": {"type": "boolean"},
        },
        {"sheet": "Sheet1", "row": 1, "col": 5, "resolved": True},
    )

    actions["rich_text_set"] = (
        ["row", "col", "runs"],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "runs": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_RICH_TEXT_RUNS,
                "items": {"$ref": "#/components/schemas/RichTextRun"},
            },
        },
        {
            "sheet": "Sheet1",
            "row": 1,
            "col": 5,
            "runs": [{"start": 0, "end": 7, "style": {"bold": True, "text_color": "#1E40AF"}}],
        },
    )

    actions["rich_text_clear"] = (
        [],
        {
            "sheet": sheet,
            "row": row,
            "col": col,
            "r1": row,
            "c1": col,
            "r2": row,
            "c2": col,
        },
        {"sheet": "Sheet1", "row": 1, "col": 5},
    )

    schemas["Receipt"]["properties"].update(
        changed_attachments={
            "type": "integer", "minimum": 1,
            "description": "Net attachment changes by coordinate and kind in edit, Undo or Redo. Absent when zero.",
        },
        row=row,
        col=col,
        hyperlink={"$ref": "#/components/schemas/Hyperlink"},
        comment={
            **schemas["CommentThread"],
            "nullable": True,
            "description": "Updated comment thread, or null when the thread was deleted",
        },
        entry={"$ref": "#/components/schemas/CommentEntry"},
        rich_text={"$ref": "#/components/schemas/RichText"},
        deleted={
            "oneOf": [{"type": "integer", "minimum": 0}, {"type": "boolean"}],
            "description": "Count of deleted hyperlinks/rich-text attachments, or boolean whether a comment was deleted",
        },
        rich_text_cleared={
            "type": "integer",
            "minimum": 0,
            "description": "Count of cells whose rich_text runs were automatically cleared by an edit, replace_all, paste, or clear operation",
        },
    )


def install_operation_constraints(schemas):
    """Attach single-cell vs rectangular target oneOf constraints after Operation schemas are materialized."""
    coord_choice = [
        {
            "required": ["row", "col"],
            "not": {"anyOf": [{"required": ["r1"]}, {"required": ["c1"]}, {"required": ["r2"]}, {"required": ["c2"]}]},
        },
        {
            "required": ["r1", "c1", "r2", "c2"],
            "not": {"anyOf": [{"required": ["row"]}, {"required": ["col"]}]},
        },
    ]
    for name in ("HyperlinkDeleteOperation", "RichTextClearOperation"):
        if name in schemas:
            schemas[name]["oneOf"] = coord_choice
