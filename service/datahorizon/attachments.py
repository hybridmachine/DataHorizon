# SPDX-License-Identifier: GPL-3.0-only
"""Native format v14 cell attachments: hyperlinks, comment threads, and rich-text runs."""

import copy
from datetime import datetime, timedelta
import json
import re
import sqlite3
import time
from urllib.parse import urlsplit
import uuid

from .engine import (
    EngineError,
    MAX_CELLS,
    MAX_COLS,
    MAX_ROWS,
    boolean,
    encoded,
    integer,
    rectangle,
    require,
    sql_deadline,
    typed,
)
from .formula import _fold, adjust_interval, column_name
from .formula_refs import _CELL, _COLUMN, _ROW, _column_number, _is_cell
from .styles import normalize_style, validate_style

FORMAT_VERSION = 14

SCHEMA = (
    "CREATE TABLE dh_cell_attachments ("
    "sheet_id TEXT NOT NULL REFERENCES sheets(id) ON DELETE CASCADE, "
    "row INTEGER NOT NULL CHECK(row BETWEEN 1 AND 1048576), "
    "col INTEGER NOT NULL CHECK(col BETWEEN 1 AND 16384), "
    "kind TEXT NOT NULL CHECK(kind IN ('hyperlink', 'comment', 'rich_text')), "
    "payload TEXT NOT NULL, "
    "PRIMARY KEY(sheet_id, row, col, kind)"
    ") WITHOUT ROWID;"
)

KINDS = ("hyperlink", "comment", "rich_text")
TARGET_KINDS = ("url", "mailto", "location", "file")

MAX_ATTACHMENT_PAYLOAD_BYTES = 64 * 1024
MAX_ATTACHMENTS_PER_SHEET = 65_536
MAX_ATTACHMENTS_PER_WORKBOOK = 100_000
MAX_ATTACHMENTS_TOTAL_BYTES = 32 * 1024 * 1024

MAX_HYPERLINK_TARGET_CHARS = 4096
MAX_HYPERLINK_DISPLAY_CHARS = 4096
MAX_HYPERLINK_TOOLTIP_CHARS = 1024

MAX_COMMENT_ENTRIES = 100
MAX_COMMENT_AUTHOR_CHARS = 256
MAX_COMMENT_TEXT_CHARS = 16384

MAX_RICH_TEXT_RUNS = 512
MAX_RICH_TEXT_END = 65536
RICH_TEXT_STYLE_KEYS = frozenset((
    "font_family",
    "font_size",
    "bold",
    "italic",
    "underline",
    "strike",
    "text_color",
    "vert_align",
))
RICH_TEXT_UNDERLINES = ("single", "double")
RICH_TEXT_VERT_ALIGNS = ("superscript", "subscript")

ACTIONS = (
    "hyperlink_set",
    "hyperlink_delete",
    "comment_add",
    "comment_edit",
    "comment_delete",
    "comment_resolve",
    "rich_text_set",
    "rich_text_clear",
)

UNDO_LABELS = {
    "hyperlink_set": "Set hyperlink",
    "hyperlink_delete": "Remove hyperlink",
    "comment_add": "Add comment",
    "comment_edit": "Edit comment",
    "comment_delete": "Delete comment",
    "comment_resolve": "Update comment status",
    "rich_text_set": "Format rich text",
    "rich_text_clear": "Clear rich text",
}

PREVIEW_MAX_CHARS = 128

_C0_ANY_RE = re.compile(r"[\x00-\x1f\x7f]")
_C0_COMMENT_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_URI_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
_ISO_UTC_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]00:00)$"
)
_UNQUOTED_SHEET_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_EXTERNAL_PREFIX_RE = re.compile(r"^(?:.*[\\/])?\[[^\]]*\]")


# ---------------------------------------------------------------------------
# JSON & Payload Validation
# ---------------------------------------------------------------------------


def _reject_json_constant(token):
    raise ValueError(f"Non-standard JSON constant: {token}")


def _extract_uri_scheme(target):
    """Return lowercased RFC 3986 URI scheme if present (excluding Windows drive paths & A1 ranges), else None."""
    stripped = target.lstrip()
    if _WIN_DRIVE_RE.match(stripped):
        return None
    if _parse_location_ref(stripped) is not None:
        return None
    match = _URI_SCHEME_RE.match(stripped)
    return match.group(1).lower() if match else None


def infer_target_kind(target, *, code="INVALID_HYPERLINK", status=400):
    """Infer hyperlink target_kind when unambiguous; reject unsafe URI schemes."""
    require(
        isinstance(target, str) and 1 <= len(target) <= MAX_HYPERLINK_TARGET_CHARS
        and bool(target.strip())
        and _C0_ANY_RE.search(target) is None,
        code,
        f"Hyperlink target must be 1–{MAX_HYPERLINK_TARGET_CHARS} non-whitespace characters without control characters",
        status,
    )
    scheme = _extract_uri_scheme(target)
    if scheme is not None:
        if scheme in ("http", "https"):
            return "url"
        if scheme == "mailto":
            return "mailto"
        if scheme == "file":
            return "file"
        raise EngineError(code, f"Unsupported or unsafe hyperlink URI scheme: {scheme}:", status)
    if (
        _WIN_DRIVE_RE.match(target)
        or target.startswith(("\\\\", "/", "./", "../", ".\\", "..\\"))
        or "/" in target
        or "\\" in target
    ):
        return "file"
    return "location"


def _payload_utf8_bytes(normalized, *, stored=False):
    if stored:
        return len(json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8"))
    return len(encoded(normalized).encode("utf-8"))


def validate_hyperlink(payload, *, infer_kind=False, stored=False, code="INVALID_HYPERLINK", status=400):
    """Validate and normalize a hyperlink attachment payload."""
    require(isinstance(payload, dict), code, "Hyperlink payload must be an object", status)
    allowed = {"target", "target_kind", "display", "tooltip"}
    unknown = sorted(set(payload) - allowed)
    require(not unknown, code, f"Unsupported hyperlink field(s): {', '.join(unknown)}", status)

    target = payload.get("target")
    require(
        isinstance(target, str) and 1 <= len(target) <= MAX_HYPERLINK_TARGET_CHARS
        and bool(target.strip())
        and _C0_ANY_RE.search(target) is None,
        code,
        f"Hyperlink target must be 1–{MAX_HYPERLINK_TARGET_CHARS} non-whitespace characters without control characters",
        status,
    )

    scheme = _extract_uri_scheme(target)
    if scheme is not None and scheme not in ("http", "https", "mailto", "file"):
        raise EngineError(code, f"Unsupported or unsafe hyperlink URI scheme: {scheme}:", status)

    target_kind = payload.get("target_kind")
    if target_kind is None and infer_kind:
        target_kind = infer_target_kind(target, code=code, status=status)
    require(
        target_kind in TARGET_KINDS,
        code,
        "Hyperlink target_kind must be url, mailto, location, or file",
        status,
    )

    if target_kind == "url":
        require(target == target.lstrip(), code, "URL hyperlink target must not have leading whitespace", status)
        require(scheme in ("http", "https"), code, "URL hyperlink requires http:// or https:// scheme", status)
        try:
            parsed = urlsplit(target)
            host = parsed.hostname
            _ = parsed.port
        except ValueError as error:
            raise EngineError(code, "Invalid URL hyperlink syntax", status) from error
        require(
            parsed.scheme in ("http", "https")
            and bool(parsed.netloc)
            and bool(host)
            and not any(ch.isspace() for ch in parsed.netloc),
            code,
            "URL hyperlink requires http:// or https:// with a non-empty host",
            status,
        )
    elif target_kind == "mailto":
        require(target == target.lstrip(), code, "mailto hyperlink target must not have leading whitespace", status)
        require(scheme == "mailto", code, "mailto hyperlink requires mailto: scheme", status)
        addr_part = target[len("mailto:"):].split("?", 1)[0]
        require(bool(addr_part.strip()), code, "mailto hyperlink requires a non-empty address", status)
    elif target_kind == "location":
        require(
            target == target.strip(),
            code,
            "Internal location hyperlink must not have leading or trailing whitespace",
            status,
        )
        require(scheme is None, code, "Internal location hyperlink must not use a URI scheme", status)
    elif target_kind == "file":
        require(scheme in (None, "file"), code, "File hyperlink only allows file://, relative, or UNC paths", status)
        if scheme == "file":
            require(
                target == target.lstrip()
                and target.lower().startswith("file://")
                and bool(target[len("file://"):].strip()),
                code,
                "file:// hyperlink requires a non-empty path",
                status,
            )

    normalized = {"target": target, "target_kind": target_kind}

    display = payload.get("display")
    if display is not None:
        require(
            isinstance(display, str) and len(display) <= MAX_HYPERLINK_DISPLAY_CHARS
            and _C0_ANY_RE.search(display) is None,
            code,
            f"Hyperlink display must be at most {MAX_HYPERLINK_DISPLAY_CHARS} characters without control characters",
            status,
        )
        normalized["display"] = display

    tooltip = payload.get("tooltip")
    if tooltip is not None:
        require(
            isinstance(tooltip, str) and len(tooltip) <= MAX_HYPERLINK_TOOLTIP_CHARS
            and _C0_ANY_RE.search(tooltip) is None,
            code,
            f"Hyperlink tooltip must be at most {MAX_HYPERLINK_TOOLTIP_CHARS} characters without control characters",
            status,
        )
        normalized["tooltip"] = tooltip

    require(
        _payload_utf8_bytes(normalized, stored=stored) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
        "LIMIT",
        f"Hyperlink payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
    )
    return normalized


def _validate_utc_timestamp(value, field, *, code="INVALID_COMMENT", status=400):
    if value is None:
        return None
    require(
        isinstance(value, str) and _ISO_UTC_RE.fullmatch(value) is not None,
        code,
        f"Comment {field} must be an ISO-8601 UTC timestamp or null",
        status,
    )
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise EngineError(code, f"Invalid comment {field} timestamp", status) from error
    require(
        dt.tzinfo is not None and dt.utcoffset() == timedelta(0),
        code,
        f"Comment {field} must be in UTC",
        status,
    )
    return value


def _normalize_comment_text(text, *, code="INVALID_COMMENT", status=400):
    require(isinstance(text, str), code, "Comment text must be a string", status)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    require(
        len(normalized) <= MAX_COMMENT_TEXT_CHARS,
        code,
        f"Comment text must be at most {MAX_COMMENT_TEXT_CHARS} characters",
        status,
    )
    require(
        _C0_COMMENT_RE.search(normalized) is None,
        code,
        "Comment text must not contain control characters other than tab and newline",
        status,
    )
    return normalized


def validate_comment(payload, *, stored=False, code="INVALID_COMMENT", status=400):
    """Validate and normalize a comment thread attachment payload."""
    require(isinstance(payload, dict), code, "Comment payload must be an object", status)
    require(
        set(payload) == {"resolved", "entries"},
        code,
        "Comment payload must contain only 'resolved' and 'entries'",
        status,
    )
    resolved = payload["resolved"]
    require(type(resolved) is bool, code, "Comment resolved flag must be boolean", status)

    entries = payload["entries"]
    require(
        isinstance(entries, list) and 1 <= len(entries) <= MAX_COMMENT_ENTRIES,
        code,
        f"Comment thread must contain 1–{MAX_COMMENT_ENTRIES} entries",
        status,
    )

    seen_ids = set()
    normalized_entries = []
    entry_fields = {"id", "author", "created_at", "updated_at", "text"}
    for entry in entries:
        require(
            isinstance(entry, dict) and set(entry) == entry_fields,
            code,
            "Each comment entry must contain exactly id, author, created_at, updated_at, and text",
            status,
        )
        eid = entry["id"]
        require(isinstance(eid, str), code, "Comment entry id must be a canonical lowercase UUID", status)
        try:
            parsed_uuid = str(uuid.UUID(eid))
        except ValueError as error:
            raise EngineError(code, "Comment entry id must be a valid UUID", status) from error
        require(
            parsed_uuid == eid and eid not in seen_ids,
            code,
            "Comment entry ids must be unique canonical lowercase UUIDs",
            status,
        )
        seen_ids.add(eid)

        author = entry["author"]
        require(
            isinstance(author, str) and len(author) <= MAX_COMMENT_AUTHOR_CHARS
            and _C0_ANY_RE.search(author) is None,
            code,
            f"Comment author must be at most {MAX_COMMENT_AUTHOR_CHARS} characters without control characters",
            status,
        )
        created_at = _validate_utc_timestamp(entry["created_at"], "created_at", code=code, status=status)
        updated_at = _validate_utc_timestamp(entry["updated_at"], "updated_at", code=code, status=status)
        text = _normalize_comment_text(entry["text"], code=code, status=status)
        normalized_entries.append({
            "id": eid,
            "author": author,
            "created_at": created_at,
            "updated_at": updated_at,
            "text": text,
        })

    normalized = {"resolved": resolved, "entries": normalized_entries}
    require(
        _payload_utf8_bytes(normalized, stored=stored) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
        "LIMIT",
        f"Comment thread payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
    )
    return normalized


def validate_rich_text(payload, *, max_len=None, stored=False, code="INVALID_RICH_TEXT", status=400):
    """Validate and normalize a rich_text attachment payload."""
    require(isinstance(payload, dict), code, "Rich text payload must be an object", status)
    require(set(payload) == {"runs"}, code, "Rich text payload must contain only 'runs'", status)
    runs = payload["runs"]
    require(
        isinstance(runs, list) and 1 <= len(runs) <= MAX_RICH_TEXT_RUNS,
        code,
        f"Rich text must contain 1–{MAX_RICH_TEXT_RUNS} runs",
        status,
    )

    prev_end = 0
    normalized_runs = []
    for run in runs:
        require(
            isinstance(run, dict) and set(run) == {"start", "end", "style"},
            code,
            "Each rich text run must contain only start, end, and style",
            status,
        )
        start, end, style = run["start"], run["end"], run["style"]
        require(
            type(start) is int and type(end) is int and 0 <= start < end <= MAX_RICH_TEXT_END,
            code,
            f"Rich text run bounds must satisfy 0 <= start < end <= {MAX_RICH_TEXT_END}",
            status,
        )
        require(
            start >= prev_end,
            code,
            "Rich text runs must be strictly sorted and non-overlapping",
            status,
        )
        if max_len is not None:
            require(
                end <= max_len,
                code,
                f"Rich text run end ({end}) exceeds plain text length ({max_len})",
                status,
            )
        require(isinstance(style, dict) and bool(style), code, "Rich text run style must be a non-empty object", status)
        disallowed = sorted(set(style) - RICH_TEXT_STYLE_KEYS)
        require(
            not disallowed,
            code,
            f"Unsupported rich text style key(s): {', '.join(disallowed)}",
            status,
        )
        if "underline" in style:
            require(
                style["underline"] in RICH_TEXT_UNDERLINES,
                code,
                "Rich text underline must be single or double",
                status,
            )
        if "vert_align" in style:
            require(
                style["vert_align"] in RICH_TEXT_VERT_ALIGNS,
                code,
                "Rich text vert_align must be superscript or subscript",
                status,
            )
        try:
            validate_style(style)
            norm_style = normalize_style(style, strip_defaults=False)
        except EngineError as error:
            raise EngineError(code, str(error), status) from error
        normalized_runs.append({"start": start, "end": end, "style": norm_style})
        prev_end = end

    normalized = {"runs": normalized_runs}
    require(
        _payload_utf8_bytes(normalized, stored=stored) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
        "LIMIT",
        f"Rich text payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
    )
    return normalized


def validate_attachment(kind, payload, *, stored=False, max_len=None):
    """Validate an attachment payload of the given kind."""
    code_override = "INVALID_FORMAT" if stored else None
    status = 409 if stored else 400
    require(kind in KINDS, code_override or "INVALID_ARGUMENT", "Unsupported attachment kind", status)
    if kind == "hyperlink":
        return validate_hyperlink(payload, stored=stored, code=code_override or "INVALID_HYPERLINK", status=status)
    if kind == "comment":
        return validate_comment(payload, stored=stored, code=code_override or "INVALID_COMMENT", status=status)
    return validate_rich_text(
        payload,
        max_len=None if stored else max_len,
        stored=stored,
        code=code_override or "INVALID_RICH_TEXT",
        status=status,
    )


# ---------------------------------------------------------------------------
# Preview & Clamping Helpers
# ---------------------------------------------------------------------------


def preview_hyperlink(payload):
    """Return a bounded preview hyperlink (full target; display/tooltip capped at <= 128 chars)."""
    out = {"target": payload["target"], "target_kind": payload["target_kind"]}
    for field in ("display", "tooltip"):
        if field in payload:
            val = payload[field]
            out[field] = (val[:PREVIEW_MAX_CHARS - 1] + "…") if len(val) > PREVIEW_MAX_CHARS else val
    return out


def preview_comment(payload):
    """Return compact comment thread summary for preview=True reads."""
    entries = payload["entries"]
    first = entries[0]
    text = first["text"]
    truncated_text = len(text) > PREVIEW_MAX_CHARS
    snippet = (text[:PREVIEW_MAX_CHARS - 1] + "…") if truncated_text else text
    return {
        "resolved": payload["resolved"],
        "entry_count": len(entries),
        "author": first["author"],
        "created_at": first["created_at"],
        "preview": snippet,
        "comment_omitted": len(entries) > 1 or truncated_text,
    }


def clamp_rich_text(payload, max_len):
    """Clamp rich-text runs to [0, max_len); return None if no non-empty runs remain."""
    if not payload or max_len <= 0:
        return None
    clamped = []
    for run in payload.get("runs", ()):
        start = run["start"]
        if start >= max_len:
            break
        end = min(run["end"], max_len)
        if start < end:
            clamped.append({"start": start, "end": end, "style": run["style"]})
    return {"runs": clamped} if clamped else None


def attach_to_cell(cell_dict, cell_atts, *, preview=False, full_text_len=0):
    """Attach hyperlink, comment, and clamped rich_text keys onto a /range cell dict."""
    if not cell_atts:
        return False
    attached = False
    if "hyperlink" in cell_atts:
        hl = cell_atts["hyperlink"]
        cell_dict["hyperlink"] = preview_hyperlink(hl) if preview else hl
        attached = True
    if "comment" in cell_atts:
        cm = cell_atts["comment"]
        cell_dict["comment"] = preview_comment(cm) if preview else cm
        attached = True
    if "rich_text" in cell_atts and cell_dict.get("kind") == "text":
        limit = min(full_text_len, PREVIEW_MAX_CHARS) if (preview and (cell_dict.get("source_omitted") or full_text_len > PREVIEW_MAX_CHARS)) else full_text_len
        clamped = clamp_rich_text(cell_atts["rich_text"], limit)
        if clamped is not None:
            cell_dict["rich_text"] = clamped
            attached = True
    return attached


# ---------------------------------------------------------------------------
# Storage, Bounds, Undo & Bounded Range Fetch
# ---------------------------------------------------------------------------


def has_table(db):
    """True when the workbook format version includes dh_cell_attachments (v14+)."""
    return db.execute("SELECT format_version FROM dh_meta").fetchone()[0] >= FORMAT_VERSION


def has_sheet_attachments(db, sheet_id):
    """Cheap O(1) probe: True if dh_cell_attachments exists and contains at least one row on sheet_id."""
    if not has_table(db):
        return False
    return db.execute(
        "SELECT 1 FROM dh_cell_attachments WHERE sheet_id=? LIMIT 1",
        (sheet_id,),
    ).fetchone() is not None


def stored(book, sid, row, col, kind):
    """Read one stored attachment payload for (sid, row, col, kind), or None."""
    if not has_table(book.db):
        return None
    found = book.db.execute(
        "SELECT payload FROM dh_cell_attachments WHERE sheet_id=? AND row=? AND col=? AND kind=?",
        (sid, row, col, kind),
    ).fetchone()
    return None if found is None else json.loads(found[0])


def stored_for_cell(book, sid, row, col):
    """Read all stored attachment payloads for (sid, row, col) as {kind: payload}."""
    if not has_table(book.db):
        return {}
    return {
        kind: json.loads(payload)
        for kind, payload in book.db.execute(
            "SELECT kind, payload FROM dh_cell_attachments WHERE sheet_id=? AND row=? AND col=? ORDER BY kind",
            (sid, row, col),
        )
    }


def check_bounds(db, sheet_id=None):
    """Enforce per-sheet, per-workbook, and total UTF-8 byte bounds on dh_cell_attachments."""
    if not has_table(db):
        return
    total_count, total_bytes = db.execute(
        "SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) FROM dh_cell_attachments"
    ).fetchone()
    require(
        total_count <= MAX_ATTACHMENTS_PER_WORKBOOK,
        "LIMIT",
        f"Workbook cell attachments exceed {MAX_ATTACHMENTS_PER_WORKBOOK:,}",
    )
    require(
        total_bytes <= MAX_ATTACHMENTS_TOTAL_BYTES,
        "LIMIT",
        f"Workbook cell attachments exceed {MAX_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)} MiB",
    )
    if sheet_id is not None:
        sheet_count = db.execute(
            "SELECT count(*) FROM dh_cell_attachments WHERE sheet_id=?",
            (sheet_id,),
        ).fetchone()[0]
        require(
            sheet_count <= MAX_ATTACHMENTS_PER_SHEET,
            "LIMIT",
            f"Sheet cell attachments exceed {MAX_ATTACHMENTS_PER_SHEET:,}",
        )


def store(book, sid, row, col, kind, payload, *, check_budget=True):
    """Write or delete one dh_cell_attachments row inside a transaction, recording Undo/Redo."""
    before = stored(book, sid, row, col, kind)
    if before == payload:
        return False
    book.check_operation()
    book.change_bytes += len(encoded([before, payload]).encode("utf-8"))
    require(book.change_bytes <= 8 * 1024 * 1024, "LIMIT", "Operation before/after history exceeds 8 MiB")

    if payload is not None:
        book.ensure_v14()
        text = encoded(payload)
        require(
            len(text.encode("utf-8")) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
            "LIMIT",
            f"Attachment payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
        )
        book.db.execute(
            "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES(?,?,?,?,?) "
            "ON CONFLICT(sheet_id, row, col, kind) DO UPDATE SET payload=excluded.payload",
            (sid, row, col, kind, text),
        )
        if check_budget:
            check_bounds(book.db, sid)
    else:
        if has_table(book.db):
            book.db.execute(
                "DELETE FROM dh_cell_attachments WHERE sheet_id=? AND row=? AND col=? AND kind=?",
                (sid, row, col, kind),
            )

    key = ("dh_attachment", sid, row, col, kind)
    original = book.changes[key][0] if key in book.changes else before
    book.changes[key] = [original, copy.deepcopy(payload)]
    return True


def delete_for_cell(book, sid, row, col, kinds=KINDS, *, check_budget=False):
    """Delete specified attachment kinds on (sid, row, col); return list of kinds deleted."""
    if not has_table(book.db):
        return []
    deleted = []
    for kind in kinds:
        if store(book, sid, row, col, kind, None, check_budget=check_budget):
            deleted.append(kind)
    return deleted


def cell_attachments_in(db, sid, rows, c1, c2, deadline=None):
    """Bounded range fetch of dh_cell_attachments -> {(row, col): {kind: payload}}."""
    if not has_table(db):
        return {}
    result = {}
    if isinstance(rows, range):
        if len(rows) == 0:
            return {}
        if len(rows) <= 16:
            for row in rows:
                if deadline is not None:
                    require(time.monotonic() <= deadline, "TIMEOUT", "Attachment query exceeded its time budget")
                for col, kind, payload in db.execute(
                    "SELECT col, kind, payload FROM dh_cell_attachments "
                    "WHERE sheet_id=? AND row=? AND col BETWEEN ? AND ? ORDER BY col, kind",
                    (sid, row, c1, c2),
                ):
                    result.setdefault((row, col), {})[kind] = json.loads(payload)
        else:
            for row, col, kind, payload in db.execute(
                "SELECT row, col, kind, payload FROM dh_cell_attachments "
                "WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? ORDER BY row, col, kind",
                (sid, rows.start, rows.stop - 1, c1, c2),
            ):
                if deadline is not None:
                    require(time.monotonic() <= deadline, "TIMEOUT", "Attachment query exceeded its time budget")
                result.setdefault((row, col), {})[kind] = json.loads(payload)
    else:
        for row in rows:
            if deadline is not None:
                require(time.monotonic() <= deadline, "TIMEOUT", "Attachment query exceeded its time budget")
            for col, kind, payload in db.execute(
                "SELECT col, kind, payload FROM dh_cell_attachments "
                "WHERE sheet_id=? AND row=? AND col BETWEEN ? AND ? ORDER BY col, kind",
                (sid, row, c1, c2),
            ):
                result.setdefault((row, col), {})[kind] = json.loads(payload)
    return result


# ---------------------------------------------------------------------------
# Open Validation (Single-Pass)
# ---------------------------------------------------------------------------


def validate_workbook(db, deadline):
    """Single-pass validation of dh_cell_attachments on open/refresh (format_version >= 14)."""
    sheet_counts = {}
    total_count = 0
    total_bytes = 0
    cursor = db.execute(
        "SELECT sheet_id, row, col, kind, "
        "typeof(row), typeof(col), typeof(kind), typeof(payload), "
        "length(CAST(payload AS BLOB)), substr(payload, 1, 65537) "
        "FROM dh_cell_attachments"
    )
    for (
        sheet_id, row, col, kind,
        row_type, col_type, kind_type, payload_type,
        raw_bytes, payload_text,
    ) in cursor:
        require(time.monotonic() <= deadline, "TIMEOUT", "Attachment validation exceeded the opening budget")
        require(
            row_type == "integer" and col_type == "integer" and 1 <= row <= MAX_ROWS and 1 <= col <= MAX_COLS,
            "INVALID_FORMAT",
            "Cell attachments require integer coordinates within the supported grid",
            409,
        )
        require(
            kind_type == "text" and kind in KINDS,
            "INVALID_FORMAT",
            "Cell attachment kind must be hyperlink, comment, or rich_text",
            409,
        )
        require(payload_type == "text", "INVALID_FORMAT", "Cell attachment payload must be Text", 409)
        require(
            raw_bytes <= MAX_ATTACHMENT_PAYLOAD_BYTES,
            "LIMIT",
            f"Cell attachment payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
        )
        total_count += 1
        total_bytes += raw_bytes
        sheet_count = sheet_counts.get(sheet_id, 0) + 1
        sheet_counts[sheet_id] = sheet_count
        require(
            total_count <= MAX_ATTACHMENTS_PER_WORKBOOK,
            "LIMIT",
            f"Workbook cell attachments exceed {MAX_ATTACHMENTS_PER_WORKBOOK:,}",
        )
        require(
            sheet_count <= MAX_ATTACHMENTS_PER_SHEET,
            "LIMIT",
            f"Sheet cell attachments exceed {MAX_ATTACHMENTS_PER_SHEET:,}",
        )
        require(
            total_bytes <= MAX_ATTACHMENTS_TOTAL_BYTES,
            "LIMIT",
            f"Workbook cell attachments exceed {MAX_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)} MiB",
        )
        try:
            value = json.loads(payload_text, parse_constant=_reject_json_constant)
        except (ValueError, TypeError) as error:
            raise EngineError("INVALID_FORMAT", "Invalid cell attachment JSON", 409) from error
        validate_attachment(kind, value, stored=True)

    require(
        db.execute("PRAGMA foreign_key_check(dh_cell_attachments)").fetchone() is None,
        "INVALID_FORMAT",
        "Cell attachments contain orphaned sheet references",
        409,
    )


# ---------------------------------------------------------------------------
# Paginated Read: list_attachments
# ---------------------------------------------------------------------------


def list_attachments(book, args):
    """State-checked paginated listing of attachments for POST /v1/workbooks/{id}/attachments."""
    require(isinstance(args, dict), "INVALID_ARGUMENT", "Attachments request must be an object")
    allowed = {"expected_state", "sheet", "kind", "r1", "c1", "r2", "c2", "resolved", "after", "limit"}
    unknown = sorted(set(args) - allowed)
    require(not unknown, "INVALID_ARGUMENT", f"Unknown attachments read field(s): {', '.join(unknown)}")

    expected = args.get("expected_state")
    require(isinstance(expected, str) and bool(expected), "INVALID_ARGUMENT", "Attachments read requires expected_state")

    kind_filter = args.get("kind")
    if kind_filter is not None:
        require(kind_filter in KINDS, "INVALID_ARGUMENT", "Attachment kind must be hyperlink, comment, or rich_text")

    resolved_filter = args.get("resolved")
    if resolved_filter is not None:
        require(type(resolved_filter) is bool, "INVALID_ARGUMENT", "resolved filter must be boolean")
        require(
            kind_filter in (None, "comment"),
            "INVALID_ARGUMENT",
            "resolved filter applies only to comments",
        )
        kind_filter = "comment"

    has_rect = any(k in args and args[k] is not None for k in ("r1", "c1", "r2", "c2"))
    rect = None
    if has_rect:
        require(
            all(k in args and args[k] is not None for k in ("r1", "c1", "r2", "c2")),
            "INVALID_ARGUMENT",
            "Range filter requires all of r1, c1, r2, and c2",
        )
        require(
            args.get("sheet") is not None,
            "INVALID_ARGUMENT",
            "Range filter requires sheet",
        )
        rect = rectangle(args, limit=MAX_ROWS * MAX_COLS)

    limit = integer(args.get("limit", 200), 1, 1000, "limit")

    after = args.get("after")
    after_tuple = None
    if after is not None:
        require(
            isinstance(after, dict) and set(after) == {"sheet_id", "row", "col", "kind"},
            "INVALID_ARGUMENT",
            "Cursor 'after' must contain sheet_id, row, col, and kind",
        )
        require(isinstance(after["sheet_id"], str) and bool(after["sheet_id"]), "INVALID_ARGUMENT", "Invalid cursor sheet_id")
        after_row = integer(after["row"], 1, MAX_ROWS, "after.row")
        after_col = integer(after["col"], 1, MAX_COLS, "after.col")
        require(after["kind"] in KINDS, "INVALID_ARGUMENT", "Invalid cursor kind")
        after_tuple = (after["sheet_id"], after_row, after_col, after["kind"])

    with book.lock:
        deadline = time.monotonic() + 2
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        try:
            book.refresh(deadline=deadline)
            require(
                expected == book.state(),
                "STALE_STATE",
                "Refresh attachments before continuing",
                409,
            )
            with sql_deadline(book.db, deadline):
                sheet_id_filter = book.sheet(args["sheet"]) if args.get("sheet") is not None else None
                if not has_table(book.db):
                    return {"state": book.state(), "items": [], "has_more": False, "next_cursor": None}

                clauses = []
                params = []
                if sheet_id_filter is not None:
                    clauses.append("a.sheet_id = ?")
                    params.append(sheet_id_filter)
                if kind_filter is not None:
                    clauses.append("a.kind = ?")
                    params.append(kind_filter)
                if rect is not None:
                    r1, c1, r2, c2 = rect
                    clauses.append("a.row BETWEEN ? AND ? AND a.col BETWEEN ? AND ?")
                    params.extend((r1, r2, c1, c2))
                if after_tuple is not None:
                    clauses.append("(a.sheet_id, a.row, a.col, a.kind) > (?, ?, ?, ?)")
                    params.extend(after_tuple)

                where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
                sql = (
                    "SELECT a.sheet_id, s.name, a.row, a.col, a.kind, a.payload "
                    "FROM dh_cell_attachments a JOIN sheets s ON s.id = a.sheet_id"
                    f"{where_sql} "
                    "ORDER BY a.sheet_id, a.row, a.col, a.kind"
                )
                if resolved_filter is None:
                    sql += " LIMIT ?"
                    params.append(limit + 1)

                items = []
                has_more = False
                response = {"state": book.state(), "items": items, "has_more": False, "next_cursor": None}
                size = len(encoded(response).encode("utf-8"))

                for sid, sname, row, col, kind, raw_payload in book.db.execute(sql, params):
                    require(time.monotonic() <= deadline, "TIMEOUT", "Attachments read exceeded its time budget")
                    parsed = json.loads(raw_payload)
                    if resolved_filter is not None and parsed.get("resolved") is not resolved_filter:
                        continue
                    if len(items) == limit:
                        has_more = True
                        break
                    entry = {
                        "sheet_id": sid,
                        "sheet": sname,
                        "row": row,
                        "col": col,
                        "kind": kind,
                        "payload": parsed,
                    }
                    size += len(encoded(entry).encode("utf-8")) + int(bool(items))
                    require(
                        size <= 4 * 1024 * 1024,
                        "READ_LIMIT",
                        "Attachments response exceeds 4 MiB; request a smaller page",
                    )
                    items.append(entry)

                next_cursor = None
                if has_more and items:
                    last = items[-1]
                    next_cursor = {
                        "sheet_id": last["sheet_id"],
                        "row": last["row"],
                        "col": last["col"],
                        "kind": last["kind"],
                    }
                return {
                    "state": book.state(),
                    "items": items,
                    "has_more": has_more,
                    "next_cursor": next_cursor,
                }
        finally:
            book.db.execute("ROLLBACK")


# ---------------------------------------------------------------------------
# Managed Mutations (8 Actions)
# ---------------------------------------------------------------------------


def _check_keys(request, allowed):
    unknown = sorted(set(request) - allowed)
    require(
        not unknown,
        "INVALID_ARGUMENT",
        f"Unknown {request.get('action', 'attachment')} field(s): {', '.join(unknown)}",
    )


def _target_coords_single_or_rect(request):
    """Resolve either (row, col) single target or (r1, c1, r2, c2) rectangle bounded by MAX_CELLS."""
    has_single = any(request.get(k) is not None for k in ("row", "col"))
    has_rect = any(request.get(k) is not None for k in ("r1", "c1", "r2", "c2"))
    require(has_single ^ has_rect, "INVALID_ARGUMENT", "Specify either row/col or r1/c1/r2/c2")
    if has_single:
        require(
            request.get("row") is not None and request.get("col") is not None,
            "INVALID_ARGUMENT",
            "Both row and col are required",
        )
        row = integer(request["row"], 1, MAX_ROWS, "row")
        col = integer(request["col"], 1, MAX_COLS, "col")
        return row, col, row, col
    require(
        all(request.get(k) is not None for k in ("r1", "c1", "r2", "c2")),
        "INVALID_ARGUMENT",
        "Rectangle target requires r1, c1, r2, and c2",
    )
    return rectangle(request, limit=MAX_CELLS)


def _utc_now_str(book):
    return book.operation_clock.strftime("%Y-%m-%dT%H:%M:%SZ")


def mutate(book, request):
    """Dispatch all 8 native attachment mutations inside Workbook.mutate."""
    action = request["action"]
    with sql_deadline(book.db, book.deadline, cancel_event=book.cancel_event):
        if action == "hyperlink_set":
            return _hyperlink_set(book, request)
        if action == "hyperlink_delete":
            return _hyperlink_delete(book, request)
        if action == "comment_add":
            return _comment_add(book, request)
        if action == "comment_edit":
            return _comment_edit(book, request)
        if action == "comment_delete":
            return _comment_delete(book, request)
        if action == "comment_resolve":
            return _comment_resolve(book, request)
        if action == "rich_text_set":
            return _rich_text_set(book, request)
        if action == "rich_text_clear":
            return _rich_text_clear(book, request)
    raise EngineError("UNSUPPORTED_OPERATION", f"Unknown attachment action: {action}")


def _hyperlink_set(book, request):
    _check_keys(
        request,
        {
            "action", "operation_id", "expected_state", "label",
            "sheet", "row", "col", "target", "target_kind", "display", "tooltip",
            "write_display_if_blank",
        },
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    row = integer(request.get("row"), 1, MAX_ROWS, "row")
    col = integer(request.get("col"), 1, MAX_COLS, "col")
    raw_write_if_blank = request.get("write_display_if_blank")
    write_if_blank = boolean(False if raw_write_if_blank is None else raw_write_if_blank, "write_display_if_blank")

    from . import geometry
    geometry.check_cell_targets(book.db, sid, [(row, col)])

    raw_payload = {"target": request.get("target")}
    if request.get("target_kind") is not None:
        raw_payload["target_kind"] = request["target_kind"]
    if "display" in request and request["display"] is not None:
        raw_payload["display"] = request["display"]
    if "tooltip" in request and request["tooltip"] is not None:
        raw_payload["tooltip"] = request["tooltip"]

    payload = validate_hyperlink(raw_payload, infer_kind=("target_kind" not in raw_payload))

    if write_if_blank:
        existing_cell = book.raw(sid, row, col)
        is_blank = existing_cell is None or (existing_cell["kind"] == "auto" and existing_cell["source"] == "")
        if is_blank:
            text_to_write = payload["display"] if payload.get("display") else payload["target"]
            cell_style = copy.deepcopy(existing_cell["style"]) if existing_cell is not None else {}
            book.put(sid, row, col, {"source": text_to_write, "kind": "text", "style": cell_style})

    store(book, sid, row, col, "hyperlink", payload)
    return {"sheet": sid, "row": row, "col": col, "hyperlink": payload}


def _hyperlink_delete(book, request):
    _check_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "row", "col", "r1", "c1", "r2", "c2"},
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    r1, c1, r2, c2 = _target_coords_single_or_rect(request)
    deleted = 0
    if has_table(book.db):
        coords = book.db.execute(
            "SELECT row, col FROM dh_cell_attachments "
            "WHERE sheet_id=? AND kind='hyperlink' AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
            "ORDER BY row, col",
            (sid, r1, r2, c1, c2),
        ).fetchall()
        for r, c in coords:
            if store(book, sid, r, c, "hyperlink", None, check_budget=False):
                deleted += 1
    return {"sheet": sid, "deleted": deleted}


def _comment_add(book, request):
    _check_keys(
        request,
        {
            "action", "operation_id", "expected_state", "label",
            "sheet", "row", "col", "text", "author", "created_at", "reply",
        },
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    row = integer(request.get("row"), 1, MAX_ROWS, "row")
    col = integer(request.get("col"), 1, MAX_COLS, "col")
    raw_reply = request.get("reply")
    reply = boolean(False if raw_reply is None else raw_reply, "reply")
    raw_author = request.get("author")
    author = "" if raw_author is None else raw_author
    text = request.get("text")
    require(isinstance(text, str), "INVALID_COMMENT", "Comment text must be a string")

    from . import geometry
    geometry.check_cell_targets(book.db, sid, [(row, col)])

    existing = stored(book, sid, row, col, "comment")
    if reply:
        require(existing is not None, "COMMENT_NOT_FOUND", "Cannot reply: cell has no existing comment thread", 404)

    created_at = request.get("created_at")
    if created_at is None:
        created_at = _utc_now_str(book)
    entry = {
        "id": str(uuid.uuid4()),
        "author": author,
        "created_at": created_at,
        "updated_at": None,
        "text": text,
    }
    if existing is None:
        thread = {"resolved": False, "entries": [entry]}
    else:
        thread = {"resolved": existing["resolved"], "entries": [*existing["entries"], entry]}
    validated = validate_comment(thread)
    store(book, sid, row, col, "comment", validated)
    return {"sheet": sid, "row": row, "col": col, "entry": validated["entries"][-1], "comment": validated}


def _comment_edit(book, request):
    _check_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "row", "col", "entry_id", "text"},
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    row = integer(request.get("row"), 1, MAX_ROWS, "row")
    col = integer(request.get("col"), 1, MAX_COLS, "col")
    entry_id = request.get("entry_id")
    require(isinstance(entry_id, str) and bool(entry_id), "INVALID_ARGUMENT", "entry_id is required")
    text = request.get("text")
    require(isinstance(text, str), "INVALID_COMMENT", "Comment text must be a string")

    existing = stored(book, sid, row, col, "comment")
    require(existing is not None, "COMMENT_NOT_FOUND", "Cell has no comment thread", 404)

    found = False
    updated_entries = []
    edited_index = -1
    now_str = _utc_now_str(book)
    for idx, entry in enumerate(existing["entries"]):
        if entry["id"] == entry_id:
            found = True
            edited_index = idx
            updated_entries.append({**entry, "text": text, "updated_at": now_str})
        else:
            updated_entries.append(dict(entry))
    require(found, "COMMENT_ENTRY_NOT_FOUND", "Comment entry does not exist", 404)

    validated = validate_comment({"resolved": existing["resolved"], "entries": updated_entries})
    store(book, sid, row, col, "comment", validated)
    return {"sheet": sid, "row": row, "col": col, "entry": validated["entries"][edited_index], "comment": validated}


def _comment_delete(book, request):
    _check_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "row", "col", "entry_id"},
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    row = integer(request.get("row"), 1, MAX_ROWS, "row")
    col = integer(request.get("col"), 1, MAX_COLS, "col")
    entry_id = request.get("entry_id")

    existing = stored(book, sid, row, col, "comment")
    if entry_id is None:
        deleted = store(book, sid, row, col, "comment", None)
        return {"sheet": sid, "row": row, "col": col, "deleted": deleted, "comment": None}

    require(isinstance(entry_id, str) and bool(entry_id), "INVALID_ARGUMENT", "entry_id must be a non-empty string")
    require(existing is not None, "COMMENT_NOT_FOUND", "Cell has no comment thread", 404)
    remaining = [dict(e) for e in existing["entries"] if e["id"] != entry_id]
    require(len(remaining) == len(existing["entries"]) - 1, "COMMENT_ENTRY_NOT_FOUND", "Comment entry does not exist", 404)

    payload = validate_comment({"resolved": existing["resolved"], "entries": remaining}) if remaining else None
    store(book, sid, row, col, "comment", payload)
    return {"sheet": sid, "row": row, "col": col, "deleted": True, "comment": payload}


def _comment_resolve(book, request):
    _check_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "row", "col", "resolved"},
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    row = integer(request.get("row"), 1, MAX_ROWS, "row")
    col = integer(request.get("col"), 1, MAX_COLS, "col")
    resolved = boolean(request.get("resolved"), "resolved")

    existing = stored(book, sid, row, col, "comment")
    require(existing is not None, "COMMENT_NOT_FOUND", "Cell has no comment thread", 404)
    validated = validate_comment({"resolved": resolved, "entries": existing["entries"]})
    store(book, sid, row, col, "comment", validated)
    return {"sheet": sid, "row": row, "col": col, "comment": validated}


def _rich_text_set(book, request):
    _check_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "row", "col", "runs"},
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    row = integer(request.get("row"), 1, MAX_ROWS, "row")
    col = integer(request.get("col"), 1, MAX_COLS, "col")

    from . import geometry
    geometry.check_cell_targets(book.db, sid, [(row, col)])

    raw_cell = book.raw(sid, row, col)
    item = typed(raw_cell) if raw_cell is not None else None
    require(
        item is not None and item["kind"] == "text",
        "INVALID_RICH_TEXT",
        "Rich text requires a plain text cell",
    )
    plain_text = item["value"]
    validated = validate_rich_text({"runs": request.get("runs")}, max_len=len(plain_text))
    store(book, sid, row, col, "rich_text", validated)
    return {"sheet": sid, "row": row, "col": col, "rich_text": validated}


def _rich_text_clear(book, request):
    _check_keys(
        request,
        {"action", "operation_id", "expected_state", "label", "sheet", "row", "col", "r1", "c1", "r2", "c2"},
    )
    sid = book.sheet(request.get("sheet", "Sheet1"))
    r1, c1, r2, c2 = _target_coords_single_or_rect(request)
    deleted = 0
    if has_table(book.db):
        coords = book.db.execute(
            "SELECT row, col FROM dh_cell_attachments "
            "WHERE sheet_id=? AND kind='rich_text' AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
            "ORDER BY row, col",
            (sid, r1, r2, c1, c2),
        ).fetchall()
        for r, c in coords:
            if store(book, sid, r, c, "rich_text", None, check_budget=False):
                deleted += 1
    return {"sheet": sid, "deleted": deleted}


# ---------------------------------------------------------------------------
# Internal Location Hyperlink Rewriting
# ---------------------------------------------------------------------------


def _format_sheet_prefix(sheet_name):
    """Format sheet prefix with single-quoting when required (spaces, quotes, digits, cell-like)."""
    needs_quote = (
        _UNQUOTED_SHEET_RE.fullmatch(sheet_name) is None
        or _is_cell(sheet_name)
    )
    if needs_quote:
        return "'" + sheet_name.replace("'", "''") + "'!"
    return sheet_name + "!"


def _split_location(target):
    """Split an internal location target into (sheet_name_or_None, prefix_str, body_str, is_external)."""
    if "!" not in target:
        return None, "", target, False
    prefix, body = target.rsplit("!", 1)
    if prefix.startswith("'") and prefix.endswith("'") and len(prefix) >= 2:
        unquoted = prefix[1:-1].replace("''", "'")
        if _EXTERNAL_PREFIX_RE.match(unquoted):
            return None, prefix + "!", body, True
        return unquoted, prefix + "!", body, False
    if "[" in prefix:
        return None, prefix + "!", body, True
    return prefix, prefix + "!", body, False


def _parse_location_ref(body):
    """Parse A1 cell, cell range, column range, or row range body. Returns None for defined names."""
    if ":" in body:
        left, right = body.split(":", 1)
        m1, m2 = _CELL.fullmatch(left), _CELL.fullmatch(right)
        if m1 and m2:
            c1, r1 = _column_number(m1[2]), int(m1[4])
            c2, r2 = _column_number(m2[2]), int(m2[4])
            if 1 <= r1 <= MAX_ROWS and 1 <= r2 <= MAX_ROWS and 1 <= c1 <= MAX_COLS and 1 <= c2 <= MAX_COLS:
                return ("cell_range", (bool(m1[1]), c1, bool(m1[3]), r1), (bool(m2[1]), c2, bool(m2[3]), r2))
        m1, m2 = _COLUMN.fullmatch(left), _COLUMN.fullmatch(right)
        if m1 and m2:
            c1, c2 = _column_number(m1[2]), _column_number(m2[2])
            if 1 <= c1 <= MAX_COLS and 1 <= c2 <= MAX_COLS:
                return ("col_range", (bool(m1[1]), c1), (bool(m2[1]), c2))
        m1, m2 = _ROW.fullmatch(left), _ROW.fullmatch(right)
        if m1 and m2:
            r1, r2 = int(m1[2]), int(m2[2])
            if 1 <= r1 <= MAX_ROWS and 1 <= r2 <= MAX_ROWS:
                return ("row_range", (bool(m1[1]), r1), (bool(m2[1]), r2))
        return None
    m = _CELL.fullmatch(body)
    if m:
        col, row = _column_number(m[2]), int(m[4])
        if 1 <= row <= MAX_ROWS and 1 <= col <= MAX_COLS:
            return ("cell", (bool(m[1]), col, bool(m[3]), row))
    return None


def _fmt_cell(abs_col, col, abs_row, row):
    return ("$" if abs_col else "") + column_name(col) + ("$" if abs_row else "") + str(row)


def _rewrite_location_target_structure(target, row_sheet_id, target_sheet_id, sheet_name, axis, start, count, delete):
    """Rewrite one internal location target string for a row/column insert or delete."""
    loc_sheet, prefix, body, is_external = _split_location(target)
    if is_external:
        return target
    if loc_sheet is not None:
        if _fold(loc_sheet) != _fold(sheet_name) and loc_sheet != target_sheet_id:
            return target
    else:
        if row_sheet_id != target_sheet_id:
            return target

    parsed = _parse_location_ref(body)
    if parsed is None:
        return target  # Defined name or opaque target — leave intact.

    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    kind = parsed[0]
    if kind == "cell":
        abs_c, col, abs_r, row = parsed[1]
        val = row if axis == "row" else col
        adjusted = adjust_interval(val, val, start, count, delete, maximum)
        if adjusted is None:
            return target
        new_val = adjusted[0]
        if new_val == val:
            return target
        new_body = _fmt_cell(abs_c, col if axis == "row" else new_val, abs_r, new_val if axis == "row" else row)
        return prefix + new_body

    if kind == "cell_range":
        (ac1, c1, ar1, r1), (ac2, c2, ar2, r2) = parsed[1], parsed[2]
        v1, v2 = (r1, r2) if axis == "row" else (c1, c2)
        adjusted = adjust_interval(v1, v2, start, count, delete, maximum)
        if adjusted is None:
            return target
        nv1, nv2 = adjusted
        if (nv1, nv2) == (v1, v2):
            return target
        if axis == "row":
            new_body = f"{_fmt_cell(ac1, c1, ar1, nv1)}:{_fmt_cell(ac2, c2, ar2, nv2)}"
        else:
            new_body = f"{_fmt_cell(ac1, nv1, ar1, r1)}:{_fmt_cell(ac2, nv2, ar2, r2)}"
        return prefix + new_body

    if kind == "col_range" and axis == "col":
        (ac1, c1), (ac2, c2) = parsed[1], parsed[2]
        adjusted = adjust_interval(c1, c2, start, count, delete, MAX_COLS)
        if adjusted is None or adjusted == (c1, c2):
            return target
        nc1, nc2 = adjusted
        new_body = f"{'$' if ac1 else ''}{column_name(nc1)}:{'$' if ac2 else ''}{column_name(nc2)}"
        return prefix + new_body

    if kind == "row_range" and axis == "row":
        (ar1, r1), (ar2, r2) = parsed[1], parsed[2]
        adjusted = adjust_interval(r1, r2, start, count, delete, MAX_ROWS)
        if adjusted is None or adjusted == (r1, r2):
            return target
        nr1, nr2 = adjusted
        new_body = f"{'$' if ar1 else ''}{nr1}:{'$' if ar2 else ''}{nr2}"
        return prefix + new_body

    return target


def retarget_location_duplicate(payload, old_name, new_name):
    """Retarget a same-sheet explicit internal location hyperlink on sheet duplication."""
    if not isinstance(payload, dict) or payload.get("target_kind") != "location":
        return payload
    target = payload.get("target", "")
    loc_sheet, _prefix, body, is_external = _split_location(target)
    if is_external or loc_sheet is None:
        return payload
    if _fold(loc_sheet) != _fold(old_name):
        return payload
    new_target = _format_sheet_prefix(new_name) + body
    require(
        len(new_target) <= MAX_HYPERLINK_TARGET_CHARS,
        "INVALID_HYPERLINK",
        f"Duplicated hyperlink target exceeds {MAX_HYPERLINK_TARGET_CHARS} characters",
    )
    updated = dict(payload)
    updated["target"] = new_target
    return updated


def rewrite_location_rename(book, old_name, new_name):
    """Rewrite internal location hyperlinks referencing old_name across the workbook in bounded batches."""
    if not has_table(book.db):
        return 0
    old_folded = _fold(old_name)
    new_prefix = _format_sheet_prefix(new_name)
    updated_count = 0
    last_key = ("", 0, 0)
    while True:
        book.check_operation()
        batch = book.db.execute(
            "SELECT sheet_id, row, col, payload FROM dh_cell_attachments "
            "WHERE kind='hyperlink' AND (sheet_id, row, col) > (?, ?, ?) "
            "ORDER BY sheet_id, row, col LIMIT 1000",
            last_key,
        ).fetchall()
        if not batch:
            break
        updates = []
        for sid, row, col, raw_payload in batch:
            book.check_operation()
            data = json.loads(raw_payload)
            if data.get("target_kind") != "location":
                continue
            loc_sheet, _prefix, body, is_external = _split_location(data["target"])
            if is_external or loc_sheet is None or _fold(loc_sheet) != old_folded:
                continue
            new_target = new_prefix + body
            require(
                len(new_target) <= MAX_HYPERLINK_TARGET_CHARS,
                "INVALID_HYPERLINK",
                f"Renamed hyperlink target exceeds {MAX_HYPERLINK_TARGET_CHARS} characters",
            )
            data["target"] = new_target
            text = encoded(data)
            require(
                len(text.encode("utf-8")) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
                "LIMIT",
                f"Renamed hyperlink payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
            )
            updates.append((text, sid, row, col))
        if updates:
            book.db.executemany(
                "UPDATE dh_cell_attachments SET payload=? WHERE sheet_id=? AND row=? AND col=? AND kind='hyperlink'",
                updates,
            )
            updated_count += len(updates)
        last_key = (batch[-1][0], batch[-1][1], batch[-1][2])
    if updated_count:
        check_bounds(book.db)
    return updated_count


def rewrite_location_structure(book, target_sheet_id, sheet_name, axis, start, count, delete):
    """Rewrite internal location hyperlinks targeting sheet_name after a row/column edit in bounded batches."""
    if not has_table(book.db):
        return 0
    updated_count = 0
    last_key = ("", 0, 0)
    while True:
        book.check_operation()
        batch = book.db.execute(
            "SELECT sheet_id, row, col, payload FROM dh_cell_attachments "
            "WHERE kind='hyperlink' AND (sheet_id, row, col) > (?, ?, ?) "
            "ORDER BY sheet_id, row, col LIMIT 1000",
            last_key,
        ).fetchall()
        if not batch:
            break
        updates = []
        for sid, row, col, raw_payload in batch:
            book.check_operation()
            data = json.loads(raw_payload)
            if data.get("target_kind") != "location":
                continue
            old_target = data["target"]
            new_target = _rewrite_location_target_structure(
                old_target, sid, target_sheet_id, sheet_name, axis, start, count, delete
            )
            if new_target != old_target:
                require(
                    len(new_target) <= MAX_HYPERLINK_TARGET_CHARS,
                    "INVALID_HYPERLINK",
                    f"Rewritten hyperlink target exceeds {MAX_HYPERLINK_TARGET_CHARS} characters",
                )
                data["target"] = new_target
                text = encoded(data)
                require(
                    len(text.encode("utf-8")) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
                    "LIMIT",
                    f"Rewritten hyperlink payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
                )
                updates.append((text, sid, row, col))
        if updates:
            book.db.executemany(
                "UPDATE dh_cell_attachments SET payload=? WHERE sheet_id=? AND row=? AND col=? AND kind='hyperlink'",
                updates,
            )
            updated_count += len(updates)
        last_key = (batch[-1][0], batch[-1][1], batch[-1][2])
    if updated_count:
        check_bounds(book.db)
    return updated_count


# ---------------------------------------------------------------------------
# Structural Coordinate Maintenance (Bounded & Large 1M-Cell Paths)
# ---------------------------------------------------------------------------


def preflight_axis_structure(db, target, axis, start, count, delete):
    """Check GRID_OVERFLOW if inserting rows/columns would push any attachment beyond grid bounds."""
    if delete or not has_table(db):
        return
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    overflow = db.execute(
        f"SELECT 1 FROM dh_cell_attachments WHERE sheet_id=? AND {axis}>=? AND {axis}>? LIMIT 1",
        (target, start, maximum - count),
    ).fetchone()
    require(
        overflow is None,
        "GRID_OVERFLOW",
        "Insertion would discard cell attachments beyond the grid edge",
    )


def _shift_axis_sql(book, target, axis, start, count, delete):
    """Collision-free temp-table shift/delete of dh_cell_attachments on target sheet."""
    shift = -count if delete else count
    end = start + count - 1
    row_expr = "row+?" if axis == "row" else "row"
    col_expr = "col+?" if axis == "col" else "col"
    keep_threshold = end if delete else start - 1

    book.db.execute(
        "CREATE TEMP TABLE IF NOT EXISTS dh_att_shift ("
        "row INTEGER NOT NULL, col INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    try:
        book.db.execute("DELETE FROM temp.dh_att_shift")
        book.db.execute(
            f"INSERT INTO temp.dh_att_shift(row, col, kind, payload) "
            f"SELECT {row_expr}, {col_expr}, kind, payload FROM main.dh_cell_attachments "
            f"WHERE sheet_id=? AND {axis}>?",
            (shift, target, keep_threshold),
        )
        book.db.execute(
            f"DELETE FROM main.dh_cell_attachments WHERE sheet_id=? AND {axis}>=?",
            (target, start),
        )
        book.db.execute(
            "INSERT INTO main.dh_cell_attachments(sheet_id, row, col, kind, payload) "
            "SELECT ?, row, col, kind, payload FROM temp.dh_att_shift",
            (target,),
        )
    finally:
        try:
            book.db.execute("DROP TABLE IF EXISTS temp.dh_att_shift")
        except sqlite3.Error:
            pass


def shift_axis_bounded(book, target, sheet_name, axis, start, count, delete):
    """Bounded structural shift of dh_cell_attachments + internal location hyperlink rewrites."""
    if not has_table(book.db):
        return
    preflight_axis_structure(book.db, target, axis, start, count, delete)
    affected = book.db.execute(
        f"SELECT count(*) FROM (SELECT 1 FROM dh_cell_attachments WHERE sheet_id=? AND {axis}>=? LIMIT ?)",
        (target, start, MAX_CELLS + 1),
    ).fetchone()[0]
    require(affected <= MAX_CELLS, "LIMIT", "Structure change exceeds 10,000 cell attachments")
    if affected:
        _shift_axis_sql(book, target, axis, start, count, delete)
    rewrite_location_structure(book, target, sheet_name, axis, start, count, delete)


def shift_axis_large(book, target, sheet_name, axis, start, count, delete):
    """Disk-backed large structural shift of dh_cell_attachments + internal location hyperlink rewrites."""
    if not has_table(book.db):
        return
    preflight_axis_structure(book.db, target, axis, start, count, delete)
    has_any = book.db.execute(
        f"SELECT 1 FROM dh_cell_attachments WHERE sheet_id=? AND {axis}>=? LIMIT 1",
        (target, start),
    ).fetchone()
    if has_any is not None:
        _shift_axis_sql(book, target, axis, start, count, delete)
    rewrite_location_structure(book, target, sheet_name, axis, start, count, delete)


def _duplicate_sheet_impl(book, target, new_id, old_name, new_name, *, bounded):
    if not has_table(book.db):
        return
    sheet_count, sheet_bytes = book.db.execute(
        "SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) "
        "FROM dh_cell_attachments WHERE sheet_id=?",
        (target,),
    ).fetchone()
    if sheet_count == 0:
        return
    if bounded:
        require(sheet_count <= MAX_CELLS, "LIMIT", "Sheet duplication exceeds 10,000 cell attachments")
        require(sheet_bytes <= 8 * 1024 * 1024, "LIMIT", "Sheet duplication attachments exceed 8 MiB")
    total_count, total_bytes = book.db.execute(
        "SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) FROM dh_cell_attachments"
    ).fetchone()
    require(
        total_count + sheet_count <= MAX_ATTACHMENTS_PER_WORKBOOK,
        "LIMIT",
        f"Duplicating sheet would exceed {MAX_ATTACHMENTS_PER_WORKBOOK:,} workbook cell attachments",
    )
    require(
        total_bytes + sheet_bytes <= MAX_ATTACHMENTS_TOTAL_BYTES,
        "LIMIT",
        f"Duplicating sheet would exceed {MAX_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)} MiB of cell attachments",
    )
    # Copy comments & rich_text verbatim in SQL.
    book.db.execute(
        "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) "
        "SELECT ?, row, col, kind, payload FROM dh_cell_attachments "
        "WHERE sheet_id=? AND kind<>'hyperlink'",
        (new_id, target),
    )
    # Copy hyperlinks in batches, retargeting same-sheet internal locations.
    batch = []
    for row, col, raw_payload in book.db.execute(
        "SELECT row, col, payload FROM dh_cell_attachments WHERE sheet_id=? AND kind='hyperlink' ORDER BY row, col",
        (target,),
    ):
        book.check_operation()
        data = json.loads(raw_payload)
        retargeted = retarget_location_duplicate(data, old_name, new_name)
        text = raw_payload if retargeted is data else encoded(retargeted)
        require(
            len(text.encode("utf-8")) <= MAX_ATTACHMENT_PAYLOAD_BYTES,
            "LIMIT",
            f"Duplicated hyperlink payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
        )
        batch.append((new_id, row, col, "hyperlink", text))
        if len(batch) >= 1000:
            book.db.executemany(
                "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES(?,?,?,?,?)",
                batch,
            )
            batch.clear()
    if batch:
        book.db.executemany(
            "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES(?,?,?,?,?)",
            batch,
        )
    check_bounds(book.db, new_id)


def duplicate_sheet_bounded(book, target, new_id, old_name, new_name):
    """Bounded sheet duplication of dh_cell_attachments with same-sheet hyperlink retargeting."""
    _duplicate_sheet_impl(book, target, new_id, old_name, new_name, bounded=True)


def duplicate_sheet_large(book, target, new_id, old_name, new_name):
    """Disk-backed large sheet duplication of dh_cell_attachments with same-sheet hyperlink retargeting."""
    _duplicate_sheet_impl(book, target, new_id, old_name, new_name, bounded=False)
