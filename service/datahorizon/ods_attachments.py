# SPDX-License-Identifier: GPL-3.0-only
"""ODF 1.3 (ODS) import/export helpers for native format v14 cell attachments: hyperlinks, annotations, and rich text."""
from datetime import datetime, timezone
import math
import re
import uuid
import xml.etree.ElementTree as ET

from . import attachments
from .engine import EngineError, encoded, require
from .ods import F, O, T, X, Y, node, q
from .ods_features import XLINK
from .styles import normalize_style, validate_style

DC = "http://purl.org/dc/elements/1.1/"
ET.register_namespace("dc", DC)
ET.register_namespace("xlink", XLINK)

MAX_TEXT_STYLES = 64_000
_C0_ANY_RE = re.compile(r"[\x00-\x1f\x7f]")
_C0_COMMENT_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SIMPLE_ODS_SHEET_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ODS_ANCHOR_EP_RE = re.compile(
    r"^(?:\$?(?:'((?:[^']|'')*)'|([^.'\s:!]+)))?\.(\$?[A-Za-z]{1,3}\$?[1-9][0-9]*)$"
)
_BARE_A1_RE = re.compile(r"^\$?[A-Za-z]{1,3}\$?[1-9][0-9]*$")
_ODS_COL_EP_RE = re.compile(
    r"^(?:\$?(?:'((?:[^']|'')*)'|([^.'\s:!]+)))?\.(\$?[A-Za-z]{1,3})$"
)
_BARE_COL_RE = re.compile(r"^\$?[A-Za-z]{1,3}$")
_ODS_ROW_EP_RE = re.compile(
    r"^(?:\$?(?:'((?:[^']|'')*)'|([^.'\s:!]+)))?\.(\$?[1-9][0-9]*)$"
)
_BARE_ROW_RE = re.compile(r"^\$?[1-9][0-9]*$")


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _normalize_ods_timestamp(raw):
    """Normalize an ODF <dc:date> string (date or datetime) to ISO-8601 UTC string, or None."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            dt = datetime.fromisoformat(text + "T00:00:00+00:00")
        except ValueError:
            return None
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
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
    return _C0_ANY_RE.sub("", raw)[: attachments.MAX_COMMENT_AUTHOR_CHARS]


def _sanitize_comment_text(raw):
    if not isinstance(raw, str):
        return "", False
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _C0_COMMENT_RE.sub("", normalized)
    if len(cleaned) > attachments.MAX_COMMENT_TEXT_CHARS:
        return cleaned[: attachments.MAX_COMMENT_TEXT_CHARS], True
    return cleaned, False


# ---------------------------------------------------------------------------
# ODF Internal Anchor <-> Canonical Excel-Style Location Translation
# ---------------------------------------------------------------------------


def _unquote_ods_anchor_sheet(quoted_grp, plain_grp):
    if quoted_grp is not None:
        return quoted_grp.replace("''", "'")
    return plain_grp


def ods_anchor_to_location(href):
    """Translate an ODF internal hyperlink anchor (#Sheet2.A1, #$'My Sheet'.A1:B2, #MyName) to canonical location."""
    body = (href or "").strip()
    if body.startswith("#"):
        body = body[1:].strip()
    if not body:
        return ""
    if ":" in body:
        left, right = body.split(":", 1)
        left_s, right_s = left.strip(), right.strip()
        for ep_re, bare_re in (
            (_ODS_ANCHOR_EP_RE, _BARE_A1_RE),
            (_ODS_COL_EP_RE, _BARE_COL_RE),
            (_ODS_ROW_EP_RE, _BARE_ROW_RE),
        ):
            m1 = ep_re.fullmatch(left_s)
            if m1 is None:
                continue
            s1 = _unquote_ods_anchor_sheet(m1[1], m1[2])
            ref1 = m1[3]
            m2 = ep_re.fullmatch(right_s)
            if m2 is not None:
                s2 = _unquote_ods_anchor_sheet(m2[1], m2[2])
                ref2 = m2[3]
                if s2 is None or s1 is None or s1.lower() == s2.lower():
                    sheet = s1 or s2
                    prefix = attachments._format_sheet_prefix(sheet) if sheet else ""
                    return f"{prefix}{ref1}:{ref2}"
            elif bare_re.fullmatch(right_s):
                prefix = attachments._format_sheet_prefix(s1) if s1 else ""
                return f"{prefix}{ref1}:{right_s}"
    else:
        m1 = _ODS_ANCHOR_EP_RE.fullmatch(body)
        if m1 is not None:
            s1 = _unquote_ods_anchor_sheet(m1[1], m1[2])
            cell1 = m1[3]
            prefix = attachments._format_sheet_prefix(s1) if s1 else ""
            return f"{prefix}{cell1}"
    # Bare cell reference, range, or defined name (e.g. #MyTarget or #A1:B2).
    return body


def location_to_ods_anchor(location):
    """Translate a canonical internal location (Sheet2!A1, 'My Sheet'!A1:B2, MyName) to an ODF #anchor."""
    target = (location or "").strip()
    loc_sheet, _prefix, body, is_external = attachments._split_location(target)
    if is_external or loc_sheet is None:
        return "#" + target
    if _SIMPLE_ODS_SHEET_RE.fullmatch(loc_sheet):
        sheet_part = loc_sheet
    else:
        sheet_part = "'" + loc_sheet.replace("'", "''") + "'"
    return f"#{sheet_part}.{body}"


# ---------------------------------------------------------------------------
# ODF Text Style Resolution (style:family="text")
# ---------------------------------------------------------------------------


def resolve_ods_text_style(name, ods_styles):
    """Resolve an ODF style:family='text' style name to a normalized v14 rich-text run style dict."""
    if not name or ods_styles is None:
        return {}
    cache = getattr(ods_styles, "_text_style_cache", None)
    if cache is None:
        cache = ods_styles._text_style_cache = {}
    if name in cache:
        return cache[name]

    text_styles = getattr(ods_styles, "text_styles", None) or {}
    chain = []
    seen = set()
    cur = name
    while cur is not None:
        if cur in seen or len(chain) >= 32:
            break
        seen.add(cur)
        el = text_styles.get(cur)
        if el is None:
            break
        chain.append(el)
        cur = el.get(q(Y, "parent-style-name"))

    if not chain:
        cache[name] = {}
        return {}

    merged_props = {}
    tp_tag = q(Y, "text-properties")
    for el in reversed(chain):
        for child in el:
            if child.tag == tp_tag:
                merged_props.update(child.attrib)

    result = {}
    fw = merged_props.get(q(F, "font-weight"))
    if fw is not None:
        if fw == "bold" or (isinstance(fw, str) and fw.isdigit() and int(fw) >= 700):
            result["bold"] = True
        elif fw == "normal" or (isinstance(fw, str) and fw.isdigit() and int(fw) < 700):
            result["bold"] = False
    fs = merged_props.get(q(F, "font-style"))
    if fs in ("italic", "oblique"):
        result["italic"] = True
    elif fs == "normal":
        result["italic"] = False

    ul_style = merged_props.get(q(Y, "text-underline-style"))
    if ul_style and ul_style != "none":
        result["underline"] = "double" if merged_props.get(q(Y, "text-underline-type")) == "double" else "single"

    lt_style = merged_props.get(q(Y, "text-line-through-style"))
    if lt_style is not None:
        if lt_style and lt_style != "none":
            result["strike"] = True
        elif lt_style == "none":
            result["strike"] = False

    text_pos = merged_props.get(q(Y, "text-position"))
    if text_pos:
        low_pos = text_pos.strip().lower()
        if low_pos.startswith("super"):
            result["vert_align"] = "superscript"
        elif low_pos.startswith("sub"):
            result["vert_align"] = "subscript"

    family = merged_props.get(q(F, "font-family"))
    font_name = merged_props.get(q(Y, "font-name"))
    if font_name is not None:
        family = ods_styles.fonts.get(font_name, family or "")
    if family and len(family) >= 2 and family[0] == family[-1] and family[0] in "\"'":
        family = family[1:-1]
    if family:
        try:
            validate_style({"font_family": family})
        except EngineError:
            pass
        else:
            result["font_family"] = family

    raw_size = merged_props.get(q(F, "font-size"))
    if raw_size:
        m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)pt", raw_size.strip())
        if m:
            try:
                fval = float(m[1])
                if math.isfinite(fval) and 1.0 <= fval <= 409.0:
                    sz = int(round(fval)) if abs(fval - round(fval)) < 1e-6 else round(fval * 2.0) / 2.0
                    validate_style({"font_size": sz})
                    result["font_size"] = sz
            except (ValueError, OverflowError, EngineError):
                pass

    color = merged_props.get(q(F, "color"))
    if color:
        try:
            validate_style({"text_color": color})
        except EngineError:
            pass
        else:
            result["text_color"] = color.lower()

    norm = normalize_style(result, strip_defaults=False) if result else {}
    cache[name] = norm
    return norm


# ---------------------------------------------------------------------------
# ODF Cell Attachment Extraction (Annotation, Hyperlink, Rich Text)
# ---------------------------------------------------------------------------


def _walk_ods_paragraph_styled(paragraph, ods_styles):
    """Yield (explicit_ws, text, merged_style_dict) tokens matching ods.ods_text whitespace rules."""
    span_tag = q(X, "span")
    a_tag = q(X, "a")
    s_tag = q(X, "s")
    tab_tag = q(X, "tab")
    br_tag = q(X, "line-break")
    ruby_tag = q(X, "ruby")
    ruby_base_tag = q(X, "ruby-base")
    passthrough = frozenset((a_tag, q(X, "meta"), q(X, "meta-field"), ruby_base_tag))

    def walk(item, current_style):
        if item.text:
            yield False, item.text, current_style
        for child in item:
            ctag = child.tag
            if ctag == s_tag:
                value = child.get(q(X, "c"), "1")
                if re.fullmatch(r"[1-9][0-9]{0,4}", value) and int(value) <= 65536:
                    yield True, " " * int(value), current_style
            elif ctag == tab_tag:
                yield True, "\t", current_style
            elif ctag == br_tag:
                yield True, "\n", current_style
            elif ctag == span_tag:
                sname = child.get(q(X, "style-name"))
                extra = resolve_ods_text_style(sname, ods_styles) if sname else {}
                next_style = {**current_style, **extra} if extra else current_style
                yield from walk(child, next_style)
            elif ctag in passthrough:
                yield from walk(child, current_style)
            elif ctag == ruby_tag:
                for base in child.findall(ruby_base_tag):
                    yield from walk(base, current_style)
            if child.tail:
                yield False, child.tail, current_style

    return walk(paragraph, {})


def _extract_ods_paragraphs_text_and_runs(parent, ods_styles):
    """Extract (plain_text, raw_runs_list) from <text:p> children of `parent`."""
    paragraphs = parent.findall(q(X, "p"))
    if not paragraphs:
        return "", []

    full_parts = []
    runs = []
    pos = 0
    total_raw = 0

    def push(chunk, style):
        nonlocal pos
        if not chunk:
            return
        start = pos
        end = pos + len(chunk)
        if style:
            if runs and runs[-1]["end"] == start and runs[-1]["style"] == style:
                runs[-1]["end"] = end
            else:
                runs.append({"start": start, "end": end, "style": style})
        full_parts.append(chunk)
        pos = end

    for p_idx, paragraph in enumerate(paragraphs):
        if p_idx > 0:
            push("\n", {})
        pending = False
        pending_style = {}
        started = False
        for explicit, value, style in _walk_ods_paragraph_styled(paragraph, ods_styles):
            total_raw += len(value.encode("utf-8", "surrogatepass"))
            if total_raw > 65536:
                return None, []
            if explicit:
                if pending and started:
                    push(" ", pending_style)
                pending = False
                push(value, style)
                started = True
            else:
                for token in re.findall(r"[ \t\r\n]+|[^ \t\r\n]+", value):
                    if token[0] in " \t\r\n":
                        pending = True
                        pending_style = style
                    else:
                        if pending and started:
                            push(" ", pending_style)
                        pending = False
                        push(token, style)
                        started = True

    plain = "".join(full_parts)
    if len(plain.encode("utf-8", "surrogatepass")) > 65536:
        return None, []
    return plain, runs


def _fit_ods_comment_payload(payload):
    """Trim comment entry text if UTF-8 JSON exceeds MAX_ATTACHMENT_PAYLOAD_BYTES. Returns (payload, trimmed)."""
    if len(encoded(payload).encode("utf-8")) <= attachments.MAX_ATTACHMENT_PAYLOAD_BYTES:
        return payload, False
    entry = payload["entries"][0]
    text = entry["text"]
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        entry["text"] = text[:mid]
        if len(encoded(payload).encode("utf-8")) <= attachments.MAX_ATTACHMENT_PAYLOAD_BYTES:
            lo = mid
        else:
            hi = mid - 1
    entry["text"] = text[:lo]
    return payload, True


def _extract_ods_annotation(cell, *, report=None, sheet=None, cell_addr=None, count=1):
    """Extract comment payload and rich_in_comment flag from <office:annotation> inside `cell`, or (None, False)."""
    ann = cell.find(q(O, "annotation"))
    if ann is None:
        return None, False

    creator_el = ann.find(q(DC, "creator"))
    author = _sanitize_author(creator_el.text or "") if creator_el is not None else ""
    date_el = ann.find(q(DC, "date"))
    created_at = _normalize_ods_timestamp(date_el.text or "") if date_el is not None else None

    resolved = False
    for attr_k, attr_v in ann.attrib.items():
        if _local(attr_k) == "resolved" and str(attr_v).strip().lower() in ("true", "1"):
            resolved = True
            break

    has_rich = any(
        el.tag == q(X, "span") and bool(el.get(q(X, "style-name")))
        for el in ann.iter()
    )

    plain, _ = _extract_ods_paragraphs_text_and_runs(ann, None)
    text_truncated = False
    if plain is None:
        # Collect plain text with truncation when annotation exceeds 64 KiB raw UTF-8.
        chunks = []
        raw_len = 0
        for p_idx, p in enumerate(ann.findall(q(X, "p"))):
            if p_idx > 0:
                chunks.append("\n")
                raw_len += 1
            for _exp, val, _st in _walk_ods_paragraph_styled(p, None):
                if raw_len >= attachments.MAX_ATTACHMENT_PAYLOAD_BYTES:
                    text_truncated = True
                    break
                chunks.append(val)
                raw_len += len(val.encode("utf-8", "surrogatepass"))
        plain = "".join(chunks)
        text_truncated = True
    text_clean, was_char_trunc = _sanitize_comment_text(plain)
    text_truncated = text_truncated or was_char_trunc
    payload = {
        "resolved": resolved,
        "entries": [{
            "id": str(uuid.uuid4()),
            "author": author,
            "created_at": created_at,
            "updated_at": None,
            "text": text_clean,
        }],
    }
    payload, was_byte_trunc = _fit_ods_comment_payload(payload)
    if (text_truncated or was_byte_trunc) and report is not None:
        report.add(
            "sheet.comment",
            "approximated",
            "comment_text_truncated",
            sheet=sheet,
            cell=cell_addr,
            count=count,
        )
    try:
        return attachments.validate_comment(payload), has_rich
    except EngineError:
        return None, has_rich


def _extract_ods_hyperlink(cell, *, report=None, sheet=None, cell_addr=None, count=1):
    """Extract hyperlink payload from <text:a> inside <text:p> children of `cell`, or None."""
    a_tag = q(X, "a")
    href_attr = q(XLINK, "href")
    title_attr = q(O, "title")
    links = []
    seen = set()
    for p in cell.findall(q(X, "p")):
        for el in p.iter(a_tag):
            href = (el.get(href_attr) or "").strip()
            if not href:
                continue
            title = el.get(title_attr)
            key = (href, title)
            if key not in seen:
                seen.add(key)
                links.append((href, title))

    if not links:
        return None
    if len(links) > 1 and report is not None:
        report.add(
            "sheet.hyperlink",
            "approximated",
            "Multiple hyperlinks in one cell approximated to first link",
            sheet=sheet,
            cell=cell_addr,
            count=count,
        )

    for href, title in links:
        if href.startswith("#"):
            loc = ods_anchor_to_location(href)
            if not loc:
                continue
            candidate = {"target": loc, "target_kind": "location"}
        else:
            try:
                tkind = attachments.infer_target_kind(href)
            except EngineError:
                if report is not None:
                    report.add(
                        "sheet.hyperlink",
                        "omitted",
                        "Unsafe or unsupported hyperlink URI scheme omitted",
                        sheet=sheet,
                        cell=cell_addr,
                        count=count,
                    )
                continue
            if tkind == "location":
                tkind = "file"
            candidate = {"target": href, "target_kind": tkind}
        if title:
            clean_tip = _C0_ANY_RE.sub("", title)[: attachments.MAX_HYPERLINK_TOOLTIP_CHARS]
            if clean_tip:
                candidate["tooltip"] = clean_tip
        try:
            return attachments.validate_hyperlink(candidate)
        except EngineError:
            if report is not None:
                report.add(
                    "sheet.hyperlink",
                    "omitted",
                    "Unsafe or invalid hyperlink target omitted",
                    sheet=sheet,
                    cell=cell_addr,
                    count=count,
                )
            continue
    return None


def extract_ods_cell_attachments(cell, ods_styles, *, plain_text=None, is_text_cell=False, report=None, sheet=None, cell_addr=None, count=1):
    """Extract all v14 attachments from one <table:table-cell>.

    Returns `(att_dict, had_rich_in_comment)` where `att_dict` maps present kinds
    (`"hyperlink"`, `"comment"`, `"rich_text"`) to validated payloads.
    """
    att = {}
    comment_payload, had_rich_in_comment = _extract_ods_annotation(
        cell, report=report, sheet=sheet, cell_addr=cell_addr, count=count,
    )
    if comment_payload is not None:
        att["comment"] = comment_payload

    hl_payload = _extract_ods_hyperlink(cell, report=report, sheet=sheet, cell_addr=cell_addr, count=count)
    if hl_payload is not None:
        att["hyperlink"] = hl_payload

    if is_text_cell and plain_text:
        p_text, runs = _extract_ods_paragraphs_text_and_runs(cell, ods_styles)
        if runs and p_text == plain_text:
            truncated = False
            bounded = []
            for run in runs:
                if len(bounded) >= attachments.MAX_RICH_TEXT_RUNS or run["start"] >= attachments.MAX_RICH_TEXT_END:
                    truncated = True
                    break
                end = min(run["end"], attachments.MAX_RICH_TEXT_END, len(plain_text))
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
                    cell=cell_addr,
                    count=count,
                )
            if bounded:
                try:
                    att["rich_text"] = attachments.validate_rich_text({"runs": bounded}, max_len=len(plain_text))
                except EngineError:
                    pass

    return att, had_rich_in_comment


# ---------------------------------------------------------------------------
# ODF Export Helpers (Text Styles, Paragraphs with <text:a> & <text:span>, Annotations)
# ---------------------------------------------------------------------------


class OdsTextStyleTable:
    """Automatic style:family='text' interning table for ODS rich-text run export."""

    def __init__(self, automatic):
        self.automatic = automatic
        self.ids = {}

    def name(self, style):
        key = encoded(style)
        found = self.ids.get(key)
        if found is not None:
            return found
        require(len(self.ids) < MAX_TEXT_STYLES, "LIMIT", f"ODS export exceeds {MAX_TEXT_STYLES:,} text styles")
        sname = "T" + str(len(self.ids))
        self.ids[key] = sname
        style_el = node(self.automatic, q(Y, "style"), **{q(Y, "name"): sname, q(Y, "family"): "text"})
        tp = {}
        if "font_family" in style:
            tp[q(F, "font-family")] = style["font_family"]
        if "font_size" in style:
            fs = style["font_size"]
            tp[q(F, "font-size")] = (str(int(fs)) if float(fs).is_integer() else str(fs)) + "pt"
        if "text_color" in style:
            tp[q(F, "color")] = style["text_color"]
        if style.get("bold") is True:
            tp[q(F, "font-weight")] = "bold"
        elif style.get("bold") is False:
            tp[q(F, "font-weight")] = "normal"
        if style.get("italic") is True:
            tp[q(F, "font-style")] = "italic"
        elif style.get("italic") is False:
            tp[q(F, "font-style")] = "normal"
        if style.get("strike") is True:
            tp[q(Y, "text-line-through-style")] = "solid"
        elif style.get("strike") is False:
            tp[q(Y, "text-line-through-style")] = "none"
        if style.get("underline") in ("single", "double"):
            tp[q(Y, "text-underline-style")] = "solid"
            tp[q(Y, "text-underline-type")] = style["underline"]
        if style.get("vert_align") in ("superscript", "subscript"):
            tp[q(Y, "text-position")] = "super 58%" if style["vert_align"] == "superscript" else "sub 58%"
        if tp:
            node(style_el, q(Y, "text-properties"), **tp)
        return sname


def _append_ods_text_content(parent, text):
    """Append `text` into `parent` preserving spaces/tabs/line-breaks with ODF explicit whitespace elements."""
    nodes = 0
    for segment in re.split(r"([ \t\r\n]+)", text):
        if not segment:
            continue
        if segment[0] in " \t\r\n":
            for run in re.findall(r" +|[^ ]", segment):
                nodes += 1
                if run[0] == " ":
                    node(parent, q(X, "s"), **{q(X, "c"): str(len(run))})
                elif run == "\t":
                    node(parent, q(X, "tab"))
                else:
                    node(parent, q(X, "line-break"))
        else:
            if len(parent):
                parent[-1].tail = (parent[-1].tail or "") + segment
            else:
                parent.text = (parent.text or "") + segment
    return nodes


def build_ods_text_paragraph(text, *, rich_text=None, hyperlink=None, text_styles=None):
    """Build <text:p> for cell text, nesting <text:span> inside <text:a> when both hyperlink and rich_text exist.

    Returns `(paragraph_el, whitespace_node_count, used_xlink)`.
    """
    paragraph = ET.Element(q(X, "p"))
    used_xlink = False
    container = paragraph
    if hyperlink is not None:
        used_xlink = True
        href = location_to_ods_anchor(hyperlink["target"]) if hyperlink["target_kind"] == "location" else hyperlink["target"]
        a_attrs = {q(XLINK, "href"): href, q(XLINK, "type"): "simple"}
        if hyperlink.get("tooltip"):
            a_attrs[q(O, "title")] = hyperlink["tooltip"]
        container = ET.SubElement(paragraph, q(X, "a"), a_attrs)

    clamped = attachments.clamp_rich_text(rich_text, len(text)) if (rich_text and text) else None
    if not clamped or text_styles is None:
        # Calc reads direct character data in a link, skipping nested text:s.
        # Literal single interior spaces also survive ODF whitespace folding.
        if hyperlink is not None and text and not re.search(r"^ | $|  |[\r\n\t]", text):
            container.text = text
            return paragraph, 0, used_xlink
        ws_count = _append_ods_text_content(container, text) if text else 0
        return paragraph, ws_count, used_xlink

    ws_count = 0
    cursor = 0
    for run in clamped["runs"]:
        start, end = run["start"], run["end"]
        if start > cursor:
            ws_count += _append_ods_text_content(container, text[cursor:start])
        tname = text_styles.name(run["style"])
        span_el = ET.SubElement(container, q(X, "span"), {q(X, "style-name"): tname})
        ws_count += _append_ods_text_content(span_el, text[start:end])
        cursor = end
    if cursor < len(text):
        ws_count += _append_ods_text_content(container, text[cursor:])
    return paragraph, ws_count, used_xlink


def append_ods_annotation(cell_el, comment_payload, *, report=None, sheet=None, cell_addr=None):
    """Append <office:annotation> to `cell_el` (flattening multi-entry threads with an approximation report)."""
    entries = comment_payload.get("entries") or ()
    if not entries:
        return False
    attrs = {}
    if comment_payload.get("resolved"):
        attrs[q(O, "resolved")] = "true"
    ann = ET.SubElement(cell_el, q(O, "annotation"), attrs)
    first = entries[0]
    if first.get("author"):
        node(ann, q(DC, "creator"), first["author"])
    if first.get("created_at"):
        node(ann, q(DC, "date"), first["created_at"])

    if len(entries) == 1:
        for line in first["text"].split("\n"):
            p = ET.SubElement(ann, q(X, "p"))
            _append_ods_text_content(p, line)
    else:
        if report is not None:
            report.add(
                "sheet.comment",
                "approximated",
                "Multi-entry comment thread flattened for ODS export",
                sheet=sheet,
                cell=cell_addr,
            )
        for entry in entries:
            author = entry.get("author", "")
            ts = entry.get("created_at")
            if author and ts:
                header = f"{author} ({ts}): "
            elif author:
                header = f"{author}: "
            elif ts:
                header = f"({ts}): "
            else:
                header = ""
            lines = entry["text"].split("\n")
            for idx, line in enumerate(lines):
                p = ET.SubElement(ann, q(X, "p"))
                _append_ods_text_content(p, (header + line) if idx == 0 else line)
    return True
