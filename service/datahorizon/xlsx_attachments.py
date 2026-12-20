# SPDX-License-Identifier: GPL-3.0-only
"""XLSX (OOXML) import/export helpers for native format v14 cell attachments: rich text, hyperlinks, and comments."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import posixpath
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib

from . import attachments
from .engine import EngineError, MAX_COLS, MAX_ROWS, encoded, require
from .formula import FormulaError, address, coordinates
from .interchange import P, R, S, TRANSITIONAL, text_decode, text_encode
from .styles import normalize_style, validate_style
from .xlsx_features import local, relationships_path

COMMENTS_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml"
THREADED_COMMENTS_CONTENT_TYPE = "application/vnd.ms-excel.threadedcomments+xml"
PERSON_CONTENT_TYPE = "application/vnd.ms-excel.person+xml"
VML_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.vmlDrawing"

THREADED_REL_TYPE = "http://schemas.microsoft.com/office/2017/10/relationships/threadedComment"
PERSON_REL_TYPE = "http://schemas.microsoft.com/office/2017/10/relationships/person"
THREADED_NS = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"

MAX_PERSONS = 65_536
MAX_COMMENT_PARTS_PER_SHEET = 64
_PERSON_UUID_NS = uuid.UUID("6ba7b812-9dad-11d1-80b4-00c04fd430c8")
_C0_ANY_RE = re.compile(r"[\x00-\x1f\x7f]")
_C0_COMMENT_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_THREAD_LINK_AUTHOR_RE = re.compile(r"tc=\{[0-9A-Fa-f-]+\}")
_TRUE = ("1", "true")
_FALSE = ("0", "false")


def _parse_finite_float(text):
    if text is None:
        return None
    try:
        val = float(text)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _parse_a1_rect(ref_text):
    if not isinstance(ref_text, str) or not ref_text:
        return None
    parts = ref_text.split(":")
    if len(parts) > 2:
        return None
    try:
        r1, c1 = coordinates(parts[0])
        r2, c2 = coordinates(parts[-1])
    except FormulaError:
        return None
    if r1 > r2:
        r1, r2 = r2, r1
    if c1 > c2:
        c1, c2 = c2, c1
    if not (1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS):
        return None
    return r1, c1, r2, c2


def _find_rel_id(attrib):
    for key, value in attrib.items():
        if key.startswith("{") and key.endswith("}id") and "relationships" in key:
            return value
    return None


def _normalize_uuid(raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    cleaned = raw.strip()
    if cleaned.startswith("{") and cleaned.endswith("}"):
        cleaned = cleaned[1:-1].strip()
    try:
        return str(uuid.UUID(cleaned))
    except ValueError:
        return None


def _normalize_xlsx_timestamp(raw):
    """Normalize an OOXML threaded-comment dT timestamp to ISO-8601 UTC string, or None."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        if text.endswith(("Z", "z")):
            dt = datetime.fromisoformat(text[:-1] + "+00:00")
        else:
            dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    if dt.microsecond:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0") + "Z"
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_author(raw):
    if not isinstance(raw, str):
        return ""
    cleaned = _C0_ANY_RE.sub("", raw)
    return cleaned[: attachments.MAX_COMMENT_AUTHOR_CHARS]


def _sanitize_comment_text(raw):
    if not isinstance(raw, str):
        return "", False
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _C0_COMMENT_RE.sub("", normalized)
    if len(cleaned) > attachments.MAX_COMMENT_TEXT_CHARS:
        return cleaned[: attachments.MAX_COMMENT_TEXT_CHARS], True
    return cleaned, False


def _forbidden_budgeted(archive, path, budget):
    """Scan a part in chunks under `budget` for NUL bytes, DTDs, or entity declarations."""
    from .xlsx_stream import CHUNK, _FORBIDDEN, _OVERLAP
    tail = b""
    try:
        with archive.open(path) as stream:
            while chunk := stream.read(CHUNK):
                if budget is not None:
                    budget.charge(len(chunk))
                if b"\0" in chunk:
                    return True
                window = (tail + chunk).upper()
                if any(marker in window for marker in _FORBIDDEN):
                    return True
                tail = window[-_OVERLAP:]
    except (KeyError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        return False
    return False


def _is_fatal_limit(error):
    return error.body.get("code") == "LIMIT"


def _is_fatal_data_xml_error(error):
    return (
        error.body.get("code") == "LIMIT"
        or error.body.get("message") == "UTF-8 XML without DTDs or entities is required"
    )


def _fit_comment_payload(resolved, entries):
    """Validate a comment payload, trimming entries or UTF-8 text to fit the 64 KiB payload ceiling.

    Returns `(validated_or_none, text_truncated, entries_truncated)`.
    """
    text_trunc = False
    entries_trunc = False
    work = [dict(e) for e in entries]
    while work:
        try:
            return attachments.validate_comment({"resolved": resolved, "entries": work}), text_trunc, entries_trunc
        except EngineError as err:
            if err.body.get("code") != "LIMIT":
                return None, text_trunc, entries_trunc
            if len(work) > 1:
                work.pop()
                entries_trunc = True
                continue
            # Single entry exceeds 64 KiB in UTF-8 JSON (e.g. 16,384 4-byte emoji chars): binary-search max text prefix.
            orig = work[0]["text"]
            lo, hi = 0, len(orig)
            best = None
            while lo <= hi:
                mid = (lo + hi) // 2
                cand = {**work[0], "text": orig[:mid]}
                try:
                    best = attachments.validate_comment({"resolved": resolved, "entries": [cand]})
                    lo = mid + 1
                except EngineError:
                    hi = mid - 1
            if best is not None:
                return best, True, entries_trunc
            return None, text_trunc, entries_trunc
    return None, text_trunc, entries_trunc


# ---------------------------------------------------------------------------
# Rich Text Import & Export
# ---------------------------------------------------------------------------


def _resolve_rpr_color(color_el, color_resolver):
    if color_el is None:
        return None, False
    if color_el.get("auto") in _TRUE:
        return None, False
    indexed = color_el.get("indexed")
    if indexed is not None and re.fullmatch(r"[0-9]{1,3}", indexed.strip()):
        idx = int(indexed.strip())
        if idx == 64:
            return None, False
        if idx == 65:
            return "#ffffff", False
    if color_resolver is None:
        from .xlsx_colors import ColorResolver
        color_resolver = ColorResolver()
    resolved = color_resolver.resolve(color_el)
    if resolved is not None:
        return resolved.lower(), False
    if color_resolver.has_unresolvable_explicit_color(color_el):
        return None, True
    return None, False


def _parse_rpr(rpr, main, color_resolver, *, report=None, sheet=None, cell=None):
    """Parse OOXML <rPr> into a validated v14 rich-text run style dict (or empty dict)."""
    if rpr is None:
        return {}

    def loss(severity, detail):
        if report is not None:
            report.add("style.font", severity, detail, sheet=sheet, cell=cell)

    result = {}
    for tag, key in (("b", "bold"), ("i", "italic"), ("strike", "strike")):
        el = rpr.find(main + tag)
        if el is not None:
            result[key] = el.get("val", "1") not in _FALSE

    u_elem = rpr.find(main + "u")
    if u_elem is not None:
        u_val = u_elem.get("val", "single")
        if u_val == "single":
            result["underline"] = "single"
        elif u_val == "double":
            result["underline"] = "double"
        elif u_val == "singleAccounting":
            result["underline"] = "single"
            loss("approximated", "Accounting underline is approximated as single underline.")
        elif u_val == "doubleAccounting":
            result["underline"] = "double"
            loss("approximated", "Accounting underline is approximated as double underline.")
        elif u_val != "none":
            loss("omitted", f"Unsupported underline style ({u_val}) is omitted.")

    va_elem = rpr.find(main + "vertAlign")
    if va_elem is not None:
        va_val = va_elem.get("val", "baseline")
        if va_val in ("superscript", "subscript"):
            result["vert_align"] = va_val
        elif va_val != "baseline":
            loss("omitted", f"Unsupported font vertical alignment ({va_val}) is omitted.")

    font_elem = rpr.find(main + "rFont")
    if font_elem is None:
        font_elem = rpr.find(main + "name")
    if font_elem is not None:
        fam = font_elem.get("val", "")
        if fam:
            try:
                validate_style({"font_family": fam})
            except EngineError:
                loss("omitted", "Unsupported font_family is omitted.")
            else:
                result["font_family"] = fam

    sz_elem = rpr.find(main + "sz")
    if sz_elem is not None:
        raw_sz = _parse_finite_float(sz_elem.get("val"))
        if raw_sz is not None and 1.0 <= raw_sz <= 409.0 and abs(raw_sz * 2.0 - round(raw_sz * 2.0)) < 1e-6:
            result["font_size"] = int(round(raw_sz)) if abs(raw_sz - round(raw_sz)) < 1e-6 else round(raw_sz * 2.0) / 2.0
        else:
            loss("omitted", "Unsupported font_size (outside 1–409pt in 0.5pt steps) is omitted.")

    color_elem = rpr.find(main + "color")
    if color_elem is not None:
        hex_color, unresolvable = _resolve_rpr_color(color_elem, color_resolver)
        if hex_color is not None:
            result["text_color"] = hex_color
        elif unresolvable:
            loss("omitted", "Unresolvable font color is omitted.")

    if not result:
        return {}
    return normalize_style(result, strip_defaults=False)


def parse_xlsx_rich_text(item, ns=TRANSITIONAL, color_resolver=None, *, report=None, sheet=None, cell=None):
    """Parse an OOXML <si> or <is> element into (plain_text, rich_text_payload_or_none).

    Strictly excludes <rPh> phonetic guides from both plain text and run offsets.
    Coalesces adjacent runs with identical normalized styles and returns None for rich_text when no
    styled runs exist.
    """
    if item is None:
        return "", None
    main = f"{{{ns.main}}}"
    t_tag = main + "t"
    r_tag = main + "r"
    rpr_tag = main + "rPr"

    parts = []
    runs = []
    pos = 0
    for child in item:
        tag = child.tag
        if tag == t_tag:
            chunk = text_decode(child.text or "")
            if chunk:
                parts.append(chunk)
                pos += len(chunk)
        elif tag == r_tag:
            t_el = child.find(t_tag)
            chunk = text_decode(t_el.text or "") if t_el is not None else ""
            if not chunk:
                continue
            rpr = child.find(rpr_tag)
            style = _parse_rpr(rpr, main, color_resolver, report=report, sheet=sheet, cell=cell) if rpr is not None else {}
            start = pos
            end = pos + len(chunk)
            if style:
                if runs and runs[-1]["end"] == start and runs[-1]["style"] == style:
                    runs[-1]["end"] = end
                else:
                    runs.append({"start": start, "end": end, "style": style})
            parts.append(chunk)
            pos = end
        # <rPh> and <phoneticPr> are intentionally ignored (non-goal, reported under phonetic).

    plain = "".join(parts)
    if not runs:
        return plain, None

    # Enforce v14 bounds gracefully by truncating excess runs and reporting approximation/omission.
    truncated = False
    bounded = []
    for run in runs:
        if len(bounded) >= attachments.MAX_RICH_TEXT_RUNS:
            truncated = True
            break
        if run["start"] >= attachments.MAX_RICH_TEXT_END:
            truncated = True
            break
        end = min(run["end"], attachments.MAX_RICH_TEXT_END, len(plain))
        if run["start"] < end:
            if end < run["end"]:
                truncated = True
            bounded.append({"start": run["start"], "end": end, "style": run["style"]})

    while bounded and len(encoded({"runs": bounded}).encode("utf-8")) > attachments.MAX_ATTACHMENT_PAYLOAD_BYTES:
        bounded.pop()
        truncated = True

    if truncated and report is not None:
        report.add(
            "sheet.rich_text",
            "approximated" if bounded else "omitted",
            "Rich-text runs exceeded native per-cell bounds and were truncated",
            sheet=sheet,
            cell=cell,
        )

    if not bounded:
        return plain, None
    try:
        validated = attachments.validate_rich_text({"runs": bounded}, max_len=len(plain))
    except EngineError:
        if report is not None:
            report.add("sheet.rich_text", "omitted", "Invalid rich-text runs omitted", sheet=sheet, cell=cell)
        return plain, None
    return plain, validated


def _rpr_element(style):
    """Build an OOXML <rPr> element following ECMA-376 CT_RPrElt child sequence."""
    rpr = ET.Element("rPr")
    if "font_family" in style:
        ET.SubElement(rpr, "rFont", val=style["font_family"])
    if "bold" in style:
        if style["bold"]:
            ET.SubElement(rpr, "b")
        else:
            ET.SubElement(rpr, "b", val="0")
    if "italic" in style:
        if style["italic"]:
            ET.SubElement(rpr, "i")
        else:
            ET.SubElement(rpr, "i", val="0")
    if "strike" in style:
        if style["strike"]:
            ET.SubElement(rpr, "strike")
        else:
            ET.SubElement(rpr, "strike", val="0")
    if "text_color" in style:
        ET.SubElement(rpr, "color", rgb="FF" + style["text_color"][1:].upper())
    if "font_size" in style:
        fs = style["font_size"]
        sz_str = str(int(fs)) if float(fs).is_integer() else str(fs)
        ET.SubElement(rpr, "sz", val=sz_str)
    if style.get("underline") == "single":
        ET.SubElement(rpr, "u")
    elif style.get("underline") == "double":
        ET.SubElement(rpr, "u", val="double")
    if style.get("vert_align") in ("superscript", "subscript"):
        ET.SubElement(rpr, "vertAlign", val=style["vert_align"])
    return rpr


def xlsx_inline_string_element(text, rich_text=None):
    """Build an OOXML <is> element for plain or rich-text cell strings (100% lossless plain text)."""
    inline = ET.Element("is")
    clamped = attachments.clamp_rich_text(rich_text, len(text)) if rich_text else None
    if not clamped:
        t_el = ET.SubElement(inline, "t", **{"xml:space": "preserve"})
        t_el.text = text_encode(text)
        return inline

    cursor = 0
    for run in clamped["runs"]:
        start, end = run["start"], run["end"]
        if start > cursor:
            gap_r = ET.SubElement(inline, "r")
            gap_t = ET.SubElement(gap_r, "t", **{"xml:space": "preserve"})
            gap_t.text = text_encode(text[cursor:start])
        styled_r = ET.SubElement(inline, "r")
        styled_r.append(_rpr_element(run["style"]))
        styled_t = ET.SubElement(styled_r, "t", **{"xml:space": "preserve"})
        styled_t.text = text_encode(text[start:end])
        cursor = end
    if cursor < len(text):
        tail_r = ET.SubElement(inline, "r")
        tail_t = ET.SubElement(tail_r, "t", **{"xml:space": "preserve"})
        tail_t.text = text_encode(text[cursor:])
    return inline


# ---------------------------------------------------------------------------
# Hyperlinks Import
# ---------------------------------------------------------------------------


class XlsxHyperlinkCollector:
    """Bounded collector of <hyperlinks>/<hyperlink> elements from a worksheet (tree or streaming)."""

    def __init__(self, ns, *, max_items=attachments.MAX_ATTACHMENTS_PER_SHEET):
        self.main = f"{{{ns.main}}}"
        self.max_items = max_items
        self.raw_entries = []
        self.needed_rids = set()
        self.overflow_count = 0

    def end(self, ancestors, item):
        if len(ancestors) == 2 and ancestors[1] == self.main + "hyperlinks" and item.tag == self.main + "hyperlink":
            self._add(item)

    def feed_tree(self, root):
        container = root.find(self.main + "hyperlinks")
        if container is None:
            return
        for item in container:
            if item.tag == self.main + "hyperlink":
                self._add(item)

    def _add(self, item):
        if len(self.raw_entries) >= self.max_items:
            self.overflow_count += 1
            return
        ref = item.get("ref", "")
        rid = _find_rel_id(item.attrib)
        location = item.get("location")
        display = item.get("display")
        tooltip = item.get("tooltip")
        if rid:
            self.needed_rids.add(rid)
        self.raw_entries.append((ref, rid, location, display, tooltip))


def resolve_sheet_hyperlinks(collector, hyperlink_rels, *, sheet, report, max_attachments=attachments.MAX_ATTACHMENTS_PER_SHEET):
    """Resolve collected worksheet <hyperlink> entries into {(row, col): validated_hyperlink_payload}."""
    results = {}
    if collector.overflow_count:
        report.add(
            "sheet.hyperlink",
            "omitted",
            "Hyperlinks exceed the per-sheet attachment limit",
            sheet=sheet,
            count=collector.overflow_count,
        )
    if not collector.raw_entries:
        return results

    over_cap = 0
    total_visits = 0
    max_visits = max(max_attachments * 2, 1)
    for ref, rid, location, display, tooltip in collector.raw_entries:
        rect = _parse_a1_rect(ref)
        if rect is None:
            report.add("sheet.hyperlink", "omitted", "Malformed hyperlink ref omitted", sheet=sheet)
            continue
        r1, c1, r2, c2 = rect
        first_cell = address(r1, c1)

        raw_target = None
        target_kind = None
        if rid is not None:
            rel_entry = hyperlink_rels.get(rid)
            if rel_entry is not None:
                rel_target, rel_mode = rel_entry
                rel_target = rel_target.strip()
                if rel_target:
                    if location and "#" not in rel_target:
                        raw_target = f"{rel_target}#{location}"
                    else:
                        raw_target = rel_target
                    # External relationship without a URI scheme is a relative file path, never an internal location.
                    try:
                        inferred = attachments.infer_target_kind(raw_target)
                    except EngineError:
                        report.add(
                            "sheet.hyperlink",
                            "omitted",
                            "Unsafe or unsupported hyperlink URI scheme omitted",
                            sheet=sheet,
                            cell=first_cell,
                        )
                        continue
                    if rel_mode == "External" and inferred == "location":
                        target_kind = "file"
                    else:
                        target_kind = inferred
        if raw_target is None and location is not None and location.strip():
            raw_target = location.strip()
            if raw_target.startswith("#") and len(raw_target) > 1:
                raw_target = raw_target[1:].strip()
            target_kind = "location"

        if not raw_target:
            report.add(
                "sheet.hyperlink",
                "omitted",
                "Hyperlink with missing or unresolvable target omitted",
                sheet=sheet,
                cell=first_cell,
            )
            continue

        candidate = {"target": raw_target, "target_kind": target_kind}
        if display is not None:
            clean_disp = _C0_ANY_RE.sub("", display)[: attachments.MAX_HYPERLINK_DISPLAY_CHARS]
            candidate["display"] = clean_disp
        if tooltip is not None:
            clean_tip = _C0_ANY_RE.sub("", tooltip)[: attachments.MAX_HYPERLINK_TOOLTIP_CHARS]
            candidate["tooltip"] = clean_tip

        try:
            validated = attachments.validate_hyperlink(candidate)
        except EngineError:
            report.add(
                "sheet.hyperlink",
                "omitted",
                "Unsafe or invalid hyperlink target omitted",
                sheet=sheet,
                cell=first_cell,
            )
            continue

        span_cells = (r2 - r1 + 1) * (c2 - c1 + 1)
        if len(results) >= max_attachments or total_visits >= max_visits:
            over_cap += span_cells
            continue
        placed_or_updated = 0
        capped = False
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if total_visits >= max_visits:
                    capped = True
                    break
                coord = (r, c)
                if coord not in results and len(results) >= max_attachments:
                    capped = True
                    break
                results[coord] = validated
                placed_or_updated += 1
                total_visits += 1
            if capped:
                break
        if capped:
            over_cap += span_cells - placed_or_updated

    if over_cap:
        report.add(
            "sheet.hyperlink",
            "omitted",
            "Expanded hyperlink range exceeds the per-sheet attachment limit",
            sheet=sheet,
            count=over_cap,
        )
    return results


# ---------------------------------------------------------------------------
# Unified Sheet Relationships & Comments Import (Legacy + Threaded + Persons)
# ---------------------------------------------------------------------------


@dataclass
class SheetAttachmentRels:
    hyperlink_rels: dict = field(default_factory=dict)  # rid -> (target, target_mode)
    comments_paths: list = field(default_factory=list)
    threaded_paths: list = field(default_factory=list)
    unreadable: bool = False

    @property
    def has_comments(self):
        return bool(self.comments_paths or self.threaded_paths)


def read_sheet_attachment_rels(archive, part, budget, needed_hyperlink_rids=frozenset()):
    """Stream a worksheet's .rels part once under `budget`, extracting needed hyperlink targets and comment parts."""
    from .xlsx_stream import read_part

    rel_path = relationships_path(part)
    pkg_names = set(archive.namelist())
    info = SheetAttachmentRels()
    if rel_path not in pkg_names or archive.getinfo(rel_path).file_size == 0:
        return info
    try:
        for event, item in read_part(archive, rel_path, budget, record_depth=2):
            if event != "end" or local(item.tag) != "Relationship":
                continue
            rel_type = item.get("Type", "")
            kind = rel_type.rstrip("/").rsplit("/", 1)[-1]
            rid = item.get("Id")
            target = item.get("Target", "")
            tmode = item.get("TargetMode", "")
            if kind == "hyperlink":
                if rid and rid in needed_hyperlink_rids:
                    info.hyperlink_rels[rid] = (target, tmode)
            elif kind in ("comments", "threadedComment") and tmode != "External":
                if not target:
                    continue
                norm = posixpath.normpath(
                    target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(part), target)
                )
                if not norm.startswith("xl/") or "\\" in norm:
                    continue
                if kind == "comments":
                    if norm not in info.comments_paths and len(info.comments_paths) < MAX_COMMENT_PARTS_PER_SHEET:
                        info.comments_paths.append(norm)
                else:
                    if norm not in info.threaded_paths and len(info.threaded_paths) < MAX_COMMENT_PARTS_PER_SHEET:
                        info.threaded_paths.append(norm)
    except EngineError as error:
        if _is_fatal_limit(error):
            raise
        require(not _forbidden_budgeted(archive, rel_path, budget), "INVALID_SPREADSHEET", "UTF-8 XML without DTDs or entities is required")
        info.unreadable = True
    return info


def read_xlsx_persons(archive, workbook_rels, ns, budget):
    """Read xl/persons/person.xml (via workbook rels or conventional path) into {normalized_id: display_name}."""
    from .xlsx_stream import read_part

    pkg_names = set(archive.namelist())
    person_path = None
    if workbook_rels is not None:
        for item in workbook_rels:
            if item.get("TargetMode") == "External":
                continue
            kind = item.get("Type", "").rstrip("/").rsplit("/", 1)[-1]
            if kind == "person":
                target = item.get("Target", "")
                if target:
                    cand = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
                    if cand.startswith("xl/") and "\\" not in cand and cand in pkg_names:
                        person_path = cand
                        break
    if person_path is None and "xl/persons/person.xml" in pkg_names:
        person_path = "xl/persons/person.xml"
    if person_path is None:
        return {}

    persons = {}
    count = 0
    try:
        for event, item in read_part(archive, person_path, budget, record_depth=2):
            if event != "end" or local(item.tag) != "person":
                continue
            if count >= MAX_PERSONS:
                break
            pid = item.get("id", "").strip()
            display_name = _sanitize_author(item.get("displayName", ""))
            if pid:
                low = pid.lower()
                persons[low] = display_name
                norm_id = _normalize_uuid(pid)
                if norm_id is not None:
                    persons[norm_id] = display_name
                count += 1
    except EngineError as error:
        if _is_fatal_data_xml_error(error):
            raise
        require(not _forbidden_budgeted(archive, person_path, budget), "INVALID_SPREADSHEET", "UTF-8 XML without DTDs or entities is required")
        return {}
    return persons


def _extract_comment_text_and_rich(text_el):
    """Extract plain text from a legacy <comment><text> element and detect whether rich formatting (<rPr>) was present."""
    if text_el is None:
        return "", False
    parts = []
    has_rich = False
    for child in text_el:
        tag = local(child.tag)
        if tag == "t":
            parts.append(text_decode(child.text or ""))
        elif tag == "r":
            rpr = None
            t_text = ""
            for sub in child:
                stag = local(sub.tag)
                if stag == "rPr":
                    rpr = sub
                elif stag == "t":
                    t_text += text_decode(sub.text or "")
            if rpr is not None and len(rpr) > 0:
                has_rich = True
            parts.append(t_text)
    return "".join(parts), has_rich


def read_sheet_comments(archive, rel_info, persons, ns, budget, *, sheet, report, max_attachments=attachments.MAX_ATTACHMENTS_PER_SHEET):
    """Read threaded and legacy comments for one worksheet, deduplicating Excel's [Threaded comment] fallback.

    Returns (comments_by_coord, all_parts_readable, unreadable_count).
    """
    from .xlsx_stream import read_part

    pkg_names = set(archive.namelist())
    results = {}
    all_readable = True
    unreadable_count = 0
    had_rich_in_comments = False
    truncated_text_count = 0
    truncated_entries_count = 0
    over_cap = 0

    # 1. Read threaded comments first (Excel 365). Threaded comments take precedence per cell over legacy fallback.
    threaded_groups = {}  # (row, col) -> list of raw entry dicts (bounded <= MAX_COMMENT_ENTRIES per cell)
    threaded_coords = set()
    for tc_path in rel_info.threaded_paths:
        if tc_path not in pkg_names:
            all_readable = False
            unreadable_count += 1
            continue
        try:
            for event, item in read_part(archive, tc_path, budget, record_depth=2):
                if event != "end" or local(item.tag) != "threadedComment":
                    continue
                ref = item.get("ref", "")
                try:
                    row, col = coordinates(ref)
                except FormulaError:
                    continue
                if not (1 <= row <= MAX_ROWS and 1 <= col <= MAX_COLS):
                    continue
                coord = (row, col)
                bucket = threaded_groups.get(coord)
                if bucket is None:
                    if len(threaded_groups) >= max_attachments:
                        over_cap += 1
                        continue
                    bucket = threaded_groups[coord] = []
                    threaded_coords.add(coord)
                if len(bucket) >= attachments.MAX_COMMENT_ENTRIES:
                    truncated_entries_count += 1
                    continue
                text_raw = ""
                for child in item:
                    if local(child.tag) == "text":
                        text_raw = text_decode(child.text or "")
                        break
                text_clean, was_trunc = _sanitize_comment_text(text_raw)
                if was_trunc:
                    truncated_text_count += 1
                pid = (item.get("personId") or "").strip()
                author = ""
                if pid:
                    norm_pid = _normalize_uuid(pid)
                    author = persons.get(norm_pid, persons.get(pid.lower(), "")) if norm_pid else persons.get(pid.lower(), "")
                raw_id = _normalize_uuid(item.get("id"))
                parent_id = _normalize_uuid(item.get("parentId"))
                created_at = _normalize_xlsx_timestamp(item.get("dT"))
                done = item.get("done") in _TRUE
                bucket.append({
                    "id": raw_id,
                    "parent_id": parent_id,
                    "author": author,
                    "created_at": created_at,
                    "done": done,
                    "text": text_clean,
                })
        except EngineError as error:
            if _is_fatal_data_xml_error(error):
                raise
            require(not _forbidden_budgeted(archive, tc_path, budget), "INVALID_SPREADSHEET", "UTF-8 XML without DTDs or entities is required")
            all_readable = False
            unreadable_count += 1

    # Assemble validated comment threads in O(N) using parentId index (roots before replies, preserving order).
    for coord, raw_list in threaded_groups.items():
        roots = []
        replies_by_parent = {}
        replies_in_order = []
        for idx, item in enumerate(raw_list):
            if not item["parent_id"]:
                roots.append((idx, item))
            else:
                replies_by_parent.setdefault(item["parent_id"], []).append((idx, item))
                replies_in_order.append((idx, item))

        ordered = []
        visited = set()

        def _append_subtree(start_idx, start_item):
            queue = [(start_idx, start_item)]
            while queue:
                cur_idx, cur_item = queue.pop(0)
                if cur_idx in visited:
                    continue
                visited.add(cur_idx)
                ordered.append(cur_item)
                cid = cur_item["id"]
                if cid and cid in replies_by_parent:
                    for ch_idx, ch_item in replies_by_parent[cid]:
                        if ch_idx not in visited:
                            queue.append((ch_idx, ch_item))

        for r_idx, root in roots:
            _append_subtree(r_idx, root)
        for rep_idx, rep in replies_in_order:
            if rep_idx not in visited:
                _append_subtree(rep_idx, rep)

        if len(ordered) > attachments.MAX_COMMENT_ENTRIES:
            ordered = ordered[: attachments.MAX_COMMENT_ENTRIES]
            truncated_entries_count += 1

        resolved = any(e["done"] for _, e in roots) if roots else any(e["done"] for e in ordered)
        seen_ids = set()
        entries = []
        for item in ordered:
            eid = item["id"]
            if not eid or eid in seen_ids:
                eid = str(uuid.uuid4())
            seen_ids.add(eid)
            entries.append({
                "id": eid,
                "author": item["author"],
                "created_at": item["created_at"],
                "updated_at": None,
                "text": item["text"],
            })
        validated, txt_tr, ent_tr = _fit_comment_payload(resolved, entries)
        if txt_tr:
            truncated_text_count += 1
        if ent_tr:
            truncated_entries_count += 1
        if validated is not None:
            results[coord] = validated

    # 2. Read legacy comments (skipping any cell already covered by threaded comments).
    for cm_path in rel_info.comments_paths:
        if cm_path not in pkg_names:
            all_readable = False
            unreadable_count += 1
            continue
        authors = []
        try:
            for event, item in read_part(archive, cm_path, budget, record_depth=3):
                if event != "end":
                    continue
                tag = local(item.tag)
                if tag == "author":
                    if len(authors) < MAX_PERSONS:
                        authors.append(_sanitize_author(text_decode(item.text or "")))
                elif tag == "comment":
                    ref = item.get("ref", "")
                    try:
                        row, col = coordinates(ref)
                    except FormulaError:
                        continue
                    if not (1 <= row <= MAX_ROWS and 1 <= col <= MAX_COLS):
                        continue
                    coord = (row, col)
                    # Deduplicate Excel's synthetic [Threaded comment] legacy fallback on threaded cells!
                    if coord in results or coord in threaded_coords:
                        continue
                    if len(results) >= max_attachments:
                        over_cap += 1
                        continue
                    author_idx_raw = item.get("authorId", "")
                    author = ""
                    if re.fullmatch(r"[0-9]{1,8}", author_idx_raw):
                        aidx = int(author_idx_raw)
                        if 0 <= aidx < len(authors):
                            author = authors[aidx]
                    # Excel names a threaded comment's fallback author tc={GUID}.
                    # Without the threaded part that is a link, not a person.
                    if _THREAD_LINK_AUTHOR_RE.fullmatch(author):
                        author = ""
                    text_el = None
                    for child in item:
                        if local(child.tag) == "text":
                            text_el = child
                            break
                    raw_text, is_rich = _extract_comment_text_and_rich(text_el)
                    if is_rich:
                        had_rich_in_comments = True
                    text_clean, was_trunc = _sanitize_comment_text(raw_text)
                    if was_trunc:
                        truncated_text_count += 1
                    entry = {
                        "id": str(uuid.uuid4()),
                        "author": author,
                        "created_at": None,
                        "updated_at": None,
                        "text": text_clean,
                    }
                    validated, txt_tr, _ = _fit_comment_payload(False, [entry])
                    if txt_tr:
                        truncated_text_count += 1
                    if validated is not None:
                        results[coord] = validated
        except EngineError as error:
            if _is_fatal_data_xml_error(error):
                raise
            require(not _forbidden_budgeted(archive, cm_path, budget), "INVALID_SPREADSHEET", "UTF-8 XML without DTDs or entities is required")
            all_readable = False
            unreadable_count += 1

    if had_rich_in_comments and report is not None:
        report.add("sheet.comment", "approximated", "rich_text_in_comments", sheet=sheet)
    if truncated_text_count and report is not None:
        report.add("sheet.comment", "approximated", "comment_text_truncated", sheet=sheet, count=truncated_text_count)
    if truncated_entries_count and report is not None:
        report.add("sheet.comment", "approximated", "comment_entries_truncated", sheet=sheet, count=truncated_entries_count)
    if over_cap and report is not None:
        report.add("sheet.comment", "omitted", "Comments exceed the per-sheet attachment limit", sheet=sheet, count=over_cap)

    return results, all_readable, unreadable_count


# ---------------------------------------------------------------------------
# Export Helpers (Hyperlinks, Legacy & Threaded Comments, Persons, Minimal VML)
# ---------------------------------------------------------------------------


def _is_threaded_comment(payload):
    """True when a comment thread needs Excel 365 threadedComments XML in addition to legacy comments XML."""
    if payload.get("resolved"):
        return True
    entries = payload.get("entries") or ()
    if len(entries) > 1:
        return True
    return any(e.get("created_at") is not None or e.get("updated_at") is not None for e in entries)


def _legacy_fallback_text(payload):
    """Build Excel-compatible legacy fallback text for a threaded comment."""
    entries = payload.get("entries") or ()
    if not _is_threaded_comment(payload):
        return entries[0]["text"] if entries else ""
    lines = ["[Threaded comment]", "", "Your spreadsheet software allows you to read this threaded comment; however, any edits to it will get removed if the file is opened in a newer version of Excel.", ""]
    for idx, entry in enumerate(entries):
        prefix = "Comment:" if idx == 0 else "Reply:"
        body = entry.get("text", "")
        if entry.get("author"):
            lines.append(f"{prefix} ({entry['author']}) {body}")
        else:
            lines.append(f"{prefix} {body}")
    return "\n".join(lines)


def _legacy_author(payload):
    # Excel uses the fallback author's tc={GUID} to associate the note
    # with the root thread. A display name here converts it to a plain note.
    if _is_threaded_comment(payload):
        return "tc={" + payload["entries"][0]["id"].upper() + "}"
    return payload["entries"][0]["author"] if payload.get("entries") else ""


def _build_legacy_comments_element(comments_list):
    """Build xl/commentsN.xml root <comments> element."""
    root = ET.Element("comments", xmlns=S)
    authors_el = ET.SubElement(root, "authors")
    author_to_idx = {}
    for _, _, payload in comments_list:
        author = _legacy_author(payload)
        if author not in author_to_idx:
            author_to_idx[author] = len(author_to_idx)
            a_el = ET.SubElement(authors_el, "author")
            a_el.text = text_encode(author)
    if not author_to_idx:
        a_el = ET.SubElement(authors_el, "author")
        a_el.text = ""
    clist = ET.SubElement(root, "commentList")
    for row, col, payload in comments_list:
        author = _legacy_author(payload)
        aidx = author_to_idx.get(author, 0)
        cm_el = ET.SubElement(clist, "comment", ref=address(row, col), authorId=str(aidx))
        txt_el = ET.SubElement(cm_el, "text")
        t_el = ET.SubElement(txt_el, "t", **{"xml:space": "preserve"})
        t_el.text = text_encode(_legacy_fallback_text(payload))
    return root


def _build_vml_bytes(comments_list):
    """Build minimal valid xl/drawings/vmlDrawingN.vml bytes so Excel displays comment notes properly."""
    parts = [
        '<xml xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:o="urn:schemas-microsoft-com:office:office" '
        'xmlns:x="urn:schemas-microsoft-com:office:excel">'
        '<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="1"/></o:shapelayout>'
        '<v:shapetype id="_x0000_t202" coordsize="21600,21600" o:spt="202" path="m,l,21600r21600,l21600,xe">'
        '<v:stroke joinstyle="miter"/><v:path gradientshapeok="t" o:connecttype="rect"/></v:shapetype>'
    ]
    for idx, (row, col, _) in enumerate(comments_list, 1025):
        r0 = row - 1
        c0 = col - 1
        anchor = f"{c0 + 1}, 15, {r0}, 2, {c0 + 3}, 15, {r0 + 3}, 16"
        parts.append(
            f'<v:shape id="_x0000_s{idx}" type="#_x0000_t202" '
            'style="position:absolute;visibility:hidden" fillcolor="#ffffe1" o:insetmode="auto">'
            '<v:fill color2="#ffffe1"/><v:shadow on="t" color="black" obscured="t"/>'
            '<x:ClientData ObjectType="Note"><x:MoveWithCells/><x:SizeWithCells/>'
            f'<x:Anchor>{anchor}</x:Anchor><x:AutoFill>False</x:AutoFill>'
            f'<x:Row>{r0}</x:Row><x:Column>{c0}</x:Column></x:ClientData></v:shape>'
        )
    parts.append("</xml>")
    return "".join(parts).encode("utf-8")


def _build_threaded_comments_element(threaded_list, person_id_fn):
    """Build xl/threadedComments/threadedCommentN.xml root <ThreadedComments> element."""
    root = ET.Element("ThreadedComments", xmlns=THREADED_NS)
    for row, col, payload in threaded_list:
        ref = address(row, col)
        entries = payload["entries"]
        root_guid = "{" + entries[0]["id"].upper() + "}"
        for idx, entry in enumerate(entries):
            pid = person_id_fn(entry["author"])
            attrs = {
                "ref": ref,
                "personId": pid,
                "id": "{" + entry["id"].upper() + "}",
            }
            if entry.get("created_at"):
                attrs["dT"] = entry["created_at"]
            if idx == 0 and payload.get("resolved"):
                attrs["done"] = "1"
            if idx > 0:
                attrs["parentId"] = root_guid
            tc_el = ET.SubElement(root, "threadedComment", attrs)
            t_el = ET.SubElement(tc_el, "text")
            t_el.text = text_encode(entry["text"])
    return root


def _build_persons_element(persons_by_author):
    """Build xl/persons/person.xml root <personList> element."""
    root = ET.Element("personList", xmlns=THREADED_NS)
    for author, guid in persons_by_author.items():
        ET.SubElement(
            root,
            "person",
            displayName=author,
            id=guid,
            userId=author,
            providerId="None",
        )
    return root


class XlsxAttachmentsWriter:
    """Packages sheet hyperlinks, legacy/threaded comments, VML drawings, and workbook persons without rId collisions."""

    def __init__(self, existing_parts=()):
        self._existing_rels = {
            part_name: el
            for part_name, el in existing_parts
            if part_name.startswith("xl/worksheets/_rels/sheet") and part_name.endswith(".xml.rels")
        }
        self._new_parts = []
        self._new_overrides = []
        self._comment_num = 0
        self._threaded_num = 0
        self._persons = {}  # author -> "{UUID}"
        self._has_vml = False

    def _get_or_create_rels(self, sheet_index):
        rel_path = f"xl/worksheets/_rels/sheet{sheet_index}.xml.rels"
        rels_el = self._existing_rels.get(rel_path)
        if rels_el is None:
            rels_el = ET.Element("Relationships", xmlns=P)
            self._new_parts.append((rel_path, rels_el))
            self._existing_rels[rel_path] = rels_el
        return rels_el

    @staticmethod
    def _alloc_rid(rels_el, used_rids, counter):
        while f"rId{counter[0]}" in used_rids:
            counter[0] += 1
        rid = f"rId{counter[0]}"
        used_rids.add(rid)
        counter[0] += 1
        return rid

    def _person_id(self, author):
        guid = self._persons.get(author)
        if guid is None:
            guid = "{" + str(uuid.uuid5(_PERSON_UUID_NS, f"datahorizon-person:{author}")).upper() + "}"
            self._persons[author] = guid
        return guid

    def finish_sheet(self, sheet_index, hyperlinks_list, comments_list, *, emit_part=None):
        """Register sheet hyperlinks & comments in `.rels` and package parts.

        When `emit_part(part_name, element_or_bytes)` is supplied (streaming export), per-sheet comment,
        VML, and threaded-comment parts are flushed directly to the archive instead of being retained in RAM.
        Returns `(hyperlinks_el_or_None, legacy_drawing_rid_or_None)`.
        """
        hl_el = None
        legacy_rid = None
        if not hyperlinks_list and not comments_list:
            return None, None

        def _store_part(part_name, content):
            if emit_part is not None:
                emit_part(part_name, content)
            else:
                self._new_parts.append((part_name, content))

        need_rels = bool(comments_list) or any(hl["target_kind"] != "location" for _, _, hl in hyperlinks_list)
        rels_el = self._get_or_create_rels(sheet_index) if need_rels else None
        used_rids = {child.get("Id") for child in rels_el} if rels_el is not None else set()
        counter = [1]

        if hyperlinks_list:
            hl_el = ET.Element("hyperlinks")
            for row, col, hl in hyperlinks_list:
                attrs = {"ref": address(row, col)}
                if hl["target_kind"] == "location":
                    attrs["location"] = hl["target"]
                else:
                    rid = self._alloc_rid(rels_el, used_rids, counter)
                    ET.SubElement(
                        rels_el,
                        "Relationship",
                        Id=rid,
                        Type=R + "/hyperlink",
                        Target=hl["target"],
                        TargetMode="External",
                    )
                    attrs["r:id"] = rid
                if "display" in hl:
                    attrs["display"] = hl["display"]
                if "tooltip" in hl:
                    attrs["tooltip"] = hl["tooltip"]
                ET.SubElement(hl_el, "hyperlink", attrs)

        if comments_list:
            self._comment_num += 1
            cnum = self._comment_num
            # Legacy comments part + rel
            cm_part = f"xl/comments{cnum}.xml"
            cm_rid = self._alloc_rid(rels_el, used_rids, counter)
            ET.SubElement(
                rels_el,
                "Relationship",
                Id=cm_rid,
                Type=R + "/comments",
                Target=f"../comments{cnum}.xml",
            )
            _store_part(cm_part, _build_legacy_comments_element(comments_list))
            self._new_overrides.append((cm_part, COMMENTS_CONTENT_TYPE))

            # Minimal VML drawing part + rel + <legacyDrawing r:id="..."/>
            vml_part = f"xl/drawings/vmlDrawing{cnum}.vml"
            legacy_rid = self._alloc_rid(rels_el, used_rids, counter)
            ET.SubElement(
                rels_el,
                "Relationship",
                Id=legacy_rid,
                Type=R + "/vmlDrawing",
                Target=f"../drawings/vmlDrawing{cnum}.vml",
            )
            _store_part(vml_part, _build_vml_bytes(comments_list))
            self._has_vml = True

            # Threaded comments part + rel (whenever sheet has any threaded comment)
            threaded_list = [(r, c, p) for r, c, p in comments_list if _is_threaded_comment(p)]
            if threaded_list:
                self._threaded_num += 1
                tnum = self._threaded_num
                tc_part = f"xl/threadedComments/threadedComment{tnum}.xml"
                tc_rid = self._alloc_rid(rels_el, used_rids, counter)
                ET.SubElement(
                    rels_el,
                    "Relationship",
                    Id=tc_rid,
                    Type=THREADED_REL_TYPE,
                    Target=f"../threadedComments/threadedComment{tnum}.xml",
                )
                _store_part(tc_part, _build_threaded_comments_element(threaded_list, self._person_id))
                self._new_overrides.append((tc_part, THREADED_COMMENTS_CONTENT_TYPE))

        return hl_el, legacy_rid

    def finalize(self):
        """Return `(new_parts, new_overrides, workbook_rels, default_types)` for package assembly."""
        parts = list(self._new_parts)
        overrides = list(self._new_overrides)
        wb_rels = []
        default_types = []
        if self._persons:
            person_part = "xl/persons/person.xml"
            parts.append((person_part, _build_persons_element(self._persons)))
            overrides.append((person_part, PERSON_CONTENT_TYPE))
            wb_rels.append(("persons", PERSON_REL_TYPE, "persons/person.xml"))
        if self._has_vml:
            default_types.append(("vml", VML_CONTENT_TYPE))
        return parts, overrides, wb_rels, default_types
