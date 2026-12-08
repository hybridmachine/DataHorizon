# SPDX-License-Identifier: GPL-3.0-only
"""ODF 1.3 (<number:*-style>) <-> Excel format-code translation for Increment 4."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET

from .format_codes import (
    FormatCodeError,
    ParsedSection,
    parse_format_code,
    resolve_section_color,
)
from .formats import exact_named_number_style
from .styles import MAX_NUMBER_FORMAT_LENGTH
from .xlsx_colors import INDEXED_PALETTE

N = "urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0"
Y = "urn:oasis:names:tc:opendocument:xmlns:style:1.0"
F = "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAP_COND_RE = re.compile(r"^\s*value\(\)\s*(<=|>=|!=|=|<|>)\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Reverse map from lowercase #rrggbb to Excel section color token ([Red], ..., [Color1]..[Color56]).
_NAMED_HEX = {
    "#000000": "[Black]",
    "#ffffff": "[White]",
    "#ff0000": "[Red]",
    "#00ff00": "[Green]",
    "#0000ff": "[Blue]",
    "#ffff00": "[Yellow]",
    "#ff00ff": "[Magenta]",
    "#00ffff": "[Cyan]",
}
_HEX_TO_EXCEL_COLOR: dict[str, str] = {}
for _idx in range(1, 57):
    _hex = INDEXED_PALETTE[_idx + 7].lower()
    if _hex not in _HEX_TO_EXCEL_COLOR:
        _HEX_TO_EXCEL_COLOR[_hex] = _NAMED_HEX.get(_hex, f"[Color{_idx}]")

# Characters safe to emit unquoted in Excel format codes.
_SAFE_UNQUOTED = frozenset("$+-/():!^&'~{}<>= €£¥¢")


def _q(ns: str, local: str) -> str:
    return f"{{{ns}}}{local}"


def _node(parent, tag, text=None, **attrs):
    el = ET.SubElement(parent, tag, attrs)
    if text is not None:
        el.text = text
    return el


def _escape_excel_literal(text: str, *, allow_percent: bool = False) -> str:
    if not text:
        return ""
    if allow_percent and text == "%":
        return "%"
    if all(ch in _SAFE_UNQUOTED for ch in text):
        return text
    # Escape embedded quotes (Excel has no escaped quote inside quotes; split with \").
    if '"' not in text:
        return f'"{text}"'
    parts = []
    for seg in text.split('"'):
        if seg:
            parts.append(f'"{seg}"')
        parts.append('\\"')
    return "".join(parts[:-1])


def _hex_to_excel_color_token(color: str | None, *, on_approx=None) -> str:
    if not color or not _HEX_RE.fullmatch(color.strip()):
        return ""
    low = color.strip().lower()
    token = _HEX_TO_EXCEL_COLOR.get(low)
    if token:
        return token
    if on_approx is not None:
        on_approx("ODS section color outside Excel's 56-color palette is omitted.")
    return ""


def _compile_number_pattern(
    *,
    min_int: int,
    dec_places: int,
    min_dec: int | None,
    grouping: bool,
    display_factor: str | None = None,
) -> str | None:
    if min_int < 0 or min_int > 30 or dec_places < 0 or dec_places > 15:
        return None
    if min_dec is None:
        min_dec = dec_places
    if min_dec < 0 or min_dec > dec_places:
        return None

    scale_commas = ""
    if display_factor is not None:
        try:
            factor = float(display_factor)
        except ValueError:
            return None
        if factor == 1:
            scale_commas = ""
        elif factor == 1000:
            scale_commas = ","
        elif factor == 1_000_000:
            scale_commas = ",,"
        elif factor == 1_000_000_000:
            scale_commas = ",,,"
        else:
            return None

    if grouping:
        if min_int <= 1:
            int_part = "#,##0" if min_int == 1 else "#,###"
        elif min_int == 2:
            int_part = "#,#00"
        elif min_int == 3:
            int_part = "#,000"
        else:
            zeros = "0" * min_int
            chunks = []
            while len(zeros) > 3:
                chunks.append(zeros[-3:])
                zeros = zeros[:-3]
            chunks.append(zeros)
            int_part = ",".join(reversed(chunks))
    else:
        int_part = "0" * min_int if min_int > 0 else "#"

    if dec_places > 0:
        frac_part = "." + ("0" * min_dec) + ("#" * (dec_places - min_dec))
    else:
        frac_part = ""

    return int_part + frac_part + scale_commas


def _compile_single_ods_style(fmt: ET.Element, *, on_approx=None, allow_empty: bool = False) -> tuple[str | None, list[tuple[str, str]]]:
    """Compile one ODF <number:*-style> element into (excel_section_code, list_of_(cond, target_style))."""
    tag = fmt.tag
    valid_tags = (
        _q(N, "number-style"),
        _q(N, "currency-style"),
        _q(N, "percentage-style"),
        _q(N, "date-style"),
        _q(N, "time-style"),
        _q(N, "text-style"),
        _q(N, "boolean-style"),
    )
    if tag not in valid_tags:
        return None, []
    if tag == _q(N, "boolean-style"):
        if any(c.tag not in (_q(N, "boolean"), _q(Y, "text-properties")) for c in fmt):
            return None, []
        return "General", []

    is_time_style = tag == _q(N, "time-style")
    truncate = fmt.get(_q(N, "truncate-on-overflow"), "true").lower()
    elapsed_mode = is_time_style and truncate == "false"

    # Determine largest time unit present when elapsed_mode is active.
    child_locals = [c.tag.rsplit("}", 1)[-1] for c in fmt]
    elapsed_unit = None
    if elapsed_mode:
        for cand in ("hours", "minutes", "seconds"):
            if cand in child_locals:
                elapsed_unit = cand
                break

    color_prefix = ""
    parts: list[str] = []
    maps: list[tuple[str, str]] = []

    for child in fmt:
        if child.tag == _q(Y, "text-properties"):
            col = child.get(_q(F, "color"))
            if col:
                color_prefix = _hex_to_excel_color_token(col, on_approx=on_approx)
            continue
        if child.tag == _q(Y, "map"):
            cond = child.get(_q(Y, "condition"), "")
            target = child.get(_q(Y, "apply-style-name"), "")
            if cond and target:
                maps.append((cond, target))
            continue

        if child.tag == _q(N, "text"):
            txt = child.text or ""
            parts.append(_escape_excel_literal(txt, allow_percent=(tag == _q(N, "percentage-style"))))
        elif child.tag == _q(N, "currency-symbol"):
            sym = child.text or ""
            if sym in ("$", "€", "£", "¥", "¢"):
                parts.append(sym)
            elif sym:
                parts.append(_escape_excel_literal(sym))
        elif child.tag == _q(N, "fill-character"):
            ch = (child.text or " ")[:1]
            parts.append("*" + ch)
        elif child.tag == _q(N, "text-content"):
            parts.append("@")
        elif child.tag == _q(N, "number"):
            if child.findall(_q(N, "embedded-text")):
                return None, []
            dp_raw = child.get(_q(N, "decimal-places"))
            mdp_raw = child.get(_q(N, "min-decimal-places"))
            mi_raw = child.get(_q(N, "min-integer-digits"), "1")
            try:
                min_int = int(mi_raw)
                min_dec = int(mdp_raw) if mdp_raw is not None else None
            except ValueError:
                return None, []
            grouping = child.get(_q(N, "grouping"), "false").lower() == "true"
            factor = child.get(_q(N, "display-factor"))
            if dp_raw is None and mdp_raw is None:
                if min_int == 1 and not grouping and factor is None:
                    parts.append("General")
                    continue
                return None, []
            try:
                dec_places = int(dp_raw) if dp_raw is not None else (min_dec if min_dec is not None else 0)
            except ValueError:
                return None, []
            pat = _compile_number_pattern(
                min_int=min_int,
                dec_places=dec_places,
                min_dec=min_dec,
                grouping=grouping,
                display_factor=factor,
            )
            if pat is None:
                return None, []
            parts.append(pat)
        elif child.tag == _q(N, "scientific-number"):
            try:
                dec_places = int(child.get(_q(N, "decimal-places"), "2"))
                min_int = int(child.get(_q(N, "min-integer-digits"), "1"))
                min_exp = int(child.get(_q(N, "min-exponent-digits"), "2"))
            except ValueError:
                return None, []
            if not (0 <= dec_places <= 15 and 0 <= min_int <= 10 and 1 <= min_exp <= 4):
                return None, []
            grouping = child.get(_q(N, "grouping"), "false").lower() == "true"
            forced_sign = child.get(_q(N, "forced-exponent-sign"), "true").lower() != "false"
            mant = _compile_number_pattern(min_int=min_int, dec_places=dec_places, min_dec=dec_places, grouping=grouping)
            if mant is None:
                return None, []
            exp_sign = "+" if forced_sign else "-"
            parts.append(f"{mant}E{exp_sign}{'0' * min_exp}")
        elif child.tag == _q(N, "fraction"):
            try:
                min_int = int(child.get(_q(N, "min-integer-digits"), "0"))
                min_num = int(child.get(_q(N, "min-numerator-digits"), "1"))
                min_den = int(child.get(_q(N, "min-denominator-digits"), "1"))
                fixed_den = child.get(_q(N, "denominator-value"))
            except ValueError:
                return None, []
            if not (0 <= min_int <= 10 and 1 <= min_num <= 9 and 1 <= min_den <= 9):
                return None, []
            grouping = child.get(_q(N, "grouping"), "false").lower() == "true"
            num_pat = "?" * min_num
            if fixed_den is not None:
                if not re.fullmatch(r"[1-9][0-9]{0,8}", fixed_den):
                    return None, []
                den_pat = fixed_den
            else:
                den_pat = "?" * min_den
            if min_int > 0:
                int_pat = "#,##0" if grouping else ("#" if min_int == 1 else "0" * min_int)
                parts.append(f"{int_pat} {num_pat}/{den_pat}")
            else:
                parts.append(f"{num_pat}/{den_pat}")
        elif child.tag == _q(N, "year"):
            if child.get(_q(N, "calendar")) not in (None, "gregorian"):
                return None, []
            parts.append("yyyy" if child.get(_q(N, "style"), "short") == "long" else "yy")
        elif child.tag == _q(N, "month"):
            if child.get(_q(N, "calendar")) not in (None, "gregorian"):
                return None, []
            textual = child.get(_q(N, "textual"), "false").lower() == "true"
            long_s = child.get(_q(N, "style"), "short") == "long"
            if textual:
                parts.append("mmmm" if long_s else "mmm")
            else:
                parts.append("mm" if long_s else "m")
        elif child.tag == _q(N, "day"):
            if child.get(_q(N, "calendar")) not in (None, "gregorian"):
                return None, []
            parts.append("dd" if child.get(_q(N, "style"), "short") == "long" else "d")
        elif child.tag == _q(N, "day-of-week"):
            if child.get(_q(N, "calendar")) not in (None, "gregorian"):
                return None, []
            parts.append("dddd" if child.get(_q(N, "style"), "short") == "long" else "ddd")
        elif child.tag == _q(N, "hours"):
            tok = "hh" if child.get(_q(N, "style"), "short") == "long" else "h"
            parts.append(f"[{tok}]" if elapsed_unit == "hours" else tok)
        elif child.tag == _q(N, "minutes"):
            tok = "mm" if child.get(_q(N, "style"), "short") == "long" else "m"
            parts.append(f"[{tok}]" if elapsed_unit == "minutes" else tok)
        elif child.tag == _q(N, "seconds"):
            tok = "ss" if child.get(_q(N, "style"), "short") == "long" else "s"
            base = f"[{tok}]" if elapsed_unit == "seconds" else tok
            dp_raw = child.get(_q(N, "decimal-places"))
            if dp_raw is not None:
                try:
                    dp = int(dp_raw)
                except ValueError:
                    return None, []
                if not (0 <= dp <= 6):
                    return None, []
                if dp > 0:
                    base += "." + ("0" * dp)
            parts.append(base)
        elif child.tag == _q(N, "am-pm"):
            parts.append("AM/PM")
        else:
            # Unsupported ODF data-style element (e.g. era, quarter, week-of-year, spell-out).
            return None, []

    body = color_prefix + "".join(parts)
    if not body and not maps and not allow_empty:
        return None, []
    return body, maps


def ods_data_style_to_native(
    fmt: ET.Element,
    all_formats: dict[str, ET.Element],
    *,
    on_approx=None,
) -> dict | None:
    """Translate an ODF <number:*-style> (with optional <style:map> sections) to a native style dict.

    Returns a native style dict (possibly {} for General), or None if the ODF style is unsupported.
    """
    approx_notes: list[str] = []
    def note(msg: str) -> None:
        if msg not in approx_notes:
            approx_notes.append(msg)

    root_body, maps = _compile_single_ods_style(fmt, on_approx=note)
    if root_body is None:
        return None

    # Resolve <style:map> multi-section references (non-cyclic).
    code = root_body
    if maps:
        root_name = fmt.get(_q(Y, "name"), "")
        parsed_maps: list[tuple[str, float, str]] = []
        for cond_str, target_name in maps:
            if target_name == root_name or target_name not in all_formats:
                return None
            m = _MAP_COND_RE.fullmatch(cond_str)
            if not m:
                return None
            op, num_text = m.group(1), m.group(2)
            op = "<>" if op == "!=" else op
            try:
                thresh = float(num_text)
            except ValueError:
                return None
            if not math.isfinite(thresh):
                return None
            sub_body, sub_maps = _compile_single_ods_style(all_formats[target_name], on_approx=note, allow_empty=True)
            if sub_body is None or sub_maps:
                return None
            parsed_maps.append((op, thresh, sub_body))

        # Recognize canonical Excel 2/3-section layouts:
        #   - value()<0 -> pos;neg
        #   - value()>0, value()<0 -> pos;neg;zero
        #   - value()>=0 -> pos;neg (root is negative)
        #   - value()>0, value()==0 -> pos;neg;zero (root is negative)
        by_cond = {(op, thresh): body for op, thresh, body in parsed_maps}
        if len(parsed_maps) == 1 and ("<", 0.0) in by_cond:
            code = f"{root_body};{by_cond[('<', 0.0)]}"
        elif len(parsed_maps) == 1 and (">=", 0.0) in by_cond:
            code = f"{by_cond[('>=', 0.0)]};{root_body}"
        elif len(parsed_maps) == 2 and ("<", 0.0) in by_cond and ("=", 0.0) in by_cond:
            code = f"{root_body};{by_cond[('<', 0.0)]};{by_cond[('=', 0.0)]}"
        elif len(parsed_maps) == 2 and (">", 0.0) in by_cond and ("=", 0.0) in by_cond:
            code = f"{by_cond[('>', 0.0)]};{root_body};{by_cond[('=', 0.0)]}"
        elif len(parsed_maps) == 2 and (">", 0.0) in by_cond and ("<", 0.0) in by_cond:
            code = f"{by_cond[('>', 0.0)]};{by_cond[('<', 0.0)]};{root_body}"
        elif len(parsed_maps) <= 2:
            # Arbitrary conditional brackets [opN]sub;[opM]sub;else
            sections = []
            for op, thresh, sub_body in parsed_maps:
                t_str = str(int(thresh)) if thresh.is_integer() else repr(thresh)
                sections.append(f"[{op}{t_str}]{sub_body}")
            sections.append(root_body)
            code = ";".join(sections)
        else:
            return None

    # Exact alias check first (preserves named formats like fixed2, percent2, date_iso, currency USD).
    # Note: `" USD"` with space right before currency symbol becomes `" USD"` in Excel.
    # For currency-style with `number` + `" "` + `"USD"`, compiled code is e.g. `#,##0.00 "USD"` or `0.00" USD"`.
    # Normalize ` "CCC"` -> `" CCC"` when it matches the DataHorizon canonical currency suffix.
    cur_fix = re.fullmatch(r'((?:#,##)?0(?:\.0{1,15})?) "([A-Z]{3})"', code)
    if cur_fix:
        code = f'{cur_fix.group(1)}" {cur_fix.group(2)}"'

    exact = exact_named_number_style(code)
    if exact is not None:
        if on_approx is not None:
            for msg in approx_notes:
                on_approx(msg)
        return exact

    if not (1 <= len(code) <= MAX_NUMBER_FORMAT_LENGTH) or _CTRL_RE.search(code) is not None:
        return None

    # Verify our format_codes engine can parse the generated code cleanly.
    try:
        parse_format_code(code)
    except FormatCodeError:
        return None

    if on_approx is not None:
        for msg in approx_notes:
            on_approx(msg)
    return {"format": "custom", "number_format": code}


# ---------------------------------------------------------------------------
# Export: native Excel format code -> ODF <number:*-style>
# ---------------------------------------------------------------------------

def _emit_ods_section(
    automatic: ET.Element,
    style_name: str,
    section: ParsedSection,
    *,
    report=None,
) -> ET.Element:
    """Emit one ODF <number:*-style> element for one parsed Excel format section."""
    sec_color = resolve_section_color(section.color)

    if section.mode == "text":
        el = _node(automatic, _q(N, "text-style"), **{_q(Y, "name"): style_name})
        if sec_color:
            _node(el, _q(Y, "text-properties"), **{_q(F, "color"): sec_color})
        for tok in section.tokens:
            if tok.kind == "at":
                _node(el, _q(N, "text-content"))
            elif tok.kind == "literal":
                _node(el, _q(N, "text"), tok.value)
            elif tok.kind == "space":
                _node(el, _q(N, "text"), " ")
                if report is not None:
                    report.add("style.number_format", "approximated", "ODS approximates Excel '_' character-width padding as a space.")
            elif tok.kind == "repeat":
                if tok.value == " ":
                    _node(el, _q(N, "fill-character"), " ")
                elif report is not None:
                    report.add("style.number_format", "approximated", "ODS omits non-space Excel '*' repeat fill in text/general formats.")
        return el

    if section.mode == "datetime":
        is_time_only = not section.has_date
        tag = _q(N, "time-style" if is_time_only else "date-style")
        attrs = {_q(Y, "name"): style_name}
        if section.has_elapsed:
            attrs[_q(N, "truncate-on-overflow")] = "false"
        el = _node(automatic, tag, **attrs)
        if sec_color:
            _node(el, _q(Y, "text-properties"), **{_q(F, "color"): sec_color})
        i = 0
        toks = section.tokens
        while i < len(toks):
            tok = toks[i]
            k = tok.kind
            if k == "literal":
                _node(el, _q(N, "text"), tok.value)
            elif k == "space":
                _node(el, _q(N, "text"), " ")
                if report is not None:
                    report.add("style.number_format", "approximated", "ODS approximates Excel '_' character-width padding as a space.")
            elif k == "repeat":
                if report is not None:
                    report.add("style.number_format", "approximated", "ODS omits Excel '*' repeat fill in date/time formats.")
            elif k == "year":
                _node(el, _q(N, "year"), **{_q(N, "style"): "long" if tok.width >= 3 else "short"})
            elif k == "month":
                if tok.width >= 3:
                    _node(el, _q(N, "month"), **{_q(N, "textual"): "true", _q(N, "style"): "long" if tok.width >= 4 else "short"})
                else:
                    _node(el, _q(N, "month"), **{_q(N, "style"): "long" if tok.width == 2 else "short"})
            elif k == "day":
                if tok.width >= 3:
                    _node(el, _q(N, "day-of-week"), **{_q(N, "style"): "long" if tok.width >= 4 else "short"})
                else:
                    _node(el, _q(N, "day"), **{_q(N, "style"): "long" if tok.width == 2 else "short"})
            elif k in ("hour", "elapsed_h"):
                _node(el, _q(N, "hours"), **{_q(N, "style"): "long" if tok.width >= 2 else "short"})
            elif k in ("minute", "elapsed_m"):
                _node(el, _q(N, "minutes"), **{_q(N, "style"): "long" if tok.width >= 2 else "short"})
            elif k in ("second", "elapsed_s"):
                s_attrs = {_q(N, "style"): "long" if tok.width >= 2 else "short"}
                if i + 1 < len(toks) and toks[i + 1].kind == "subsec":
                    s_attrs[_q(N, "decimal-places")] = str(toks[i + 1].width)
                    i += 1
                _node(el, _q(N, "seconds"), **s_attrs)
            elif k == "ampm":
                _node(el, _q(N, "am-pm"))
            i += 1
        return el

    # Numeric / scientific / fraction / literal / empty / general sections -> number-style / percentage-style / currency-style.
    has_pct = any(t.kind == "percent" for t in section.tokens)
    style_tag = _q(N, "percentage-style" if has_pct else "number-style")
    el = _node(automatic, style_tag, **{_q(Y, "name"): style_name})
    if sec_color:
        _node(el, _q(Y, "text-properties"), **{_q(F, "color"): sec_color})

    if section.mode == "empty":
        return el
    if section.mode in ("literal", "general"):
        for tok in section.tokens:
            if tok.kind == "literal":
                _node(el, _q(N, "text"), tok.value)
            elif tok.kind == "space":
                _node(el, _q(N, "text"), " ")
                if report is not None:
                    report.add("style.number_format", "approximated", "ODS approximates Excel '_' character-width padding as a space.")
            elif tok.kind == "general":
                _node(el, _q(N, "number"), **{_q(N, "min-integer-digits"): "1"})
            elif tok.kind == "repeat":
                if tok.value == " ":
                    _node(el, _q(N, "fill-character"), " ")
                elif report is not None:
                    report.add("style.number_format", "approximated", "ODS omits non-space Excel '*' repeat fill in literal/general formats.")
        return el

    toks = section.tokens
    if section.mode == "scientific":
        exp_idx = next(i for i, t in enumerate(toks) if t.kind == "exp")
        mant = toks[:exp_idx]
        exp_t = toks[exp_idx + 1 :]
        dec_idx = next((i for i, t in enumerate(mant) if t.kind == "decimal"), None)
        int_t = mant if dec_idx is None else mant[:dec_idx]
        frac_t = () if dec_idx is None else mant[dec_idx + 1 :]
        min_int = sum(1 for t in int_t if t.kind == "digit" and t.value == "0")
        int_hash = sum(1 for t in int_t if t.kind == "digit" and t.value == "#")
        dec_places = sum(1 for t in frac_t if t.kind == "digit")
        min_exp = max(1, sum(1 for t in exp_t if t.kind == "digit"))
        forced_sign = not toks[exp_idx].value.endswith("-")
        if int_hash > 0 and report is not None:
            report.add("style.number_format", "approximated", "ODS approximates engineering-notation '#' integer placeholders in scientific formats.")
        sci_attrs = {
            _q(N, "decimal-places"): str(dec_places),
            _q(N, "min-integer-digits"): str(max(1, min_int)),
            _q(N, "min-exponent-digits"): str(min_exp),
        }
        if not forced_sign:
            sci_attrs[_q(N, "forced-exponent-sign")] = "false"
        _emit_surrounding_literals(el, toks, is_prefix=True, report=report)
        _node(el, _q(N, "scientific-number"), **sci_attrs)
        _emit_surrounding_literals(el, toks, is_prefix=False, report=report)
        return el

    if section.mode == "fraction":
        slash_idx = next(i for i, t in enumerate(toks) if t.kind == "slash")
        before = toks[:slash_idx]
        after = toks[slash_idx + 1 :]
        digit_idxs = [i for i, t in enumerate(before) if t.kind == "digit"]
        num_start = digit_idxs[-1]
        while num_start > 0 and before[num_start - 1].kind == "digit":
            num_start -= 1
        has_int = any(t.kind == "digit" for t in before[:num_start])
        num_len = sum(1 for t in before[num_start:] if t.kind == "digit")
        first_den = next(i for i, t in enumerate(after) if t.kind in ("digit", "const_digit"))
        f_attrs = {
            _q(N, "min-integer-digits"): "1" if has_int else "0",
            _q(N, "min-numerator-digits"): str(max(1, num_len)),
        }
        if after[first_den].kind == "const_digit":
            fixed = []
            for t in after[first_den:]:
                if t.kind == "const_digit" or (t.kind == "digit" and t.value == "0"):
                    fixed.append(t.value)
                else:
                    break
            f_attrs[_q(N, "denominator-value")] = "".join(fixed)
        else:
            den_len = sum(1 for t in after[first_den:] if t.kind == "digit")
            f_attrs[_q(N, "min-denominator-digits")] = str(max(1, den_len))
        _emit_surrounding_literals(el, toks, is_prefix=True, report=report)
        _node(el, _q(N, "fraction"), **f_attrs)
        _emit_surrounding_literals(el, toks, is_prefix=False, report=report)
        return el

    # Ordinary numeric / percentage section
    dec_idx = next((i for i, t in enumerate(toks) if t.kind == "decimal"), None)
    int_t = toks if dec_idx is None else toks[:dec_idx]
    frac_t = () if dec_idx is None else toks[dec_idx + 1 :]
    num_pos = [i for i, t in enumerate(toks) if t.kind in ("digit", "decimal")]
    if not num_pos:
        # Bare '%' or punctuation-only numeric section without digit placeholders.
        _node(el, _q(N, "number"), **{_q(N, "decimal-places"): "0", _q(N, "min-integer-digits"): "0", _q(N, "grouping"): "false"})
        for tok in toks:
            _emit_ods_literal_tok(el, tok, report=report)
        return el
    first_num = num_pos[0]
    last_num = max(i for i, t in enumerate(toks) if t.kind in ("digit", "decimal", "comma"))
    if any(t.kind in ("literal", "space", "repeat", "percent") for t in toks[first_num : last_num + 1]) and report is not None:
        report.add("style.number_format", "approximated", "ODS approximates literals embedded inside numeric digit patterns.")

    # Check grouping vs trailing scaling commas
    int_digits_idx = [i for i, t in enumerate(int_t) if t.kind == "digit"]
    grouping = False
    scale_commas = 0
    if int_digits_idx:
        first_d, last_d = int_digits_idx[0], int_digits_idx[-1]
        grouping = any(t.kind == "comma" for t in int_t[first_d:last_d])
        for t in int_t[last_d + 1 :]:
            if t.kind == "comma":
                scale_commas += 1
    for t in frac_t:
        if t.kind == "comma":
            scale_commas += 1

    min_int = sum(1 for t in int_t if t.kind == "digit" and t.value == "0")
    dec_places = sum(1 for t in frac_t if t.kind == "digit")
    min_dec = sum(1 for t in frac_t if t.kind == "digit" and t.value == "0")

    for tok in toks[:first_num]:
        _emit_ods_literal_tok(el, tok, report=report)

    num_attrs = {
        _q(N, "decimal-places"): str(dec_places),
        _q(N, "min-integer-digits"): str(min_int),
        _q(N, "grouping"): "true" if grouping else "false",
    }
    if min_dec != dec_places:
        num_attrs[_q(N, "min-decimal-places")] = str(min_dec)
    if 1 <= scale_commas <= 3:
        num_attrs[_q(N, "display-factor")] = str(1000 ** scale_commas)
    elif scale_commas > 3 and report is not None:
        report.add("style.number_format", "approximated", "ODS approximates extreme comma scaling.")
    _node(el, _q(N, "number"), **num_attrs)

    for tok in toks[last_num + 1 :]:
        _emit_ods_literal_tok(el, tok, report=report)
    return el


def _emit_ods_literal_tok(el: ET.Element, tok, *, report=None) -> None:
    if tok.kind == "literal":
        _node(el, _q(N, "text"), tok.value)
    elif tok.kind == "percent":
        _node(el, _q(N, "text"), "%")
    elif tok.kind == "space":
        _node(el, _q(N, "text"), " ")
        if report is not None:
            report.add("style.number_format", "approximated", "ODS approximates Excel '_' character-width padding as a space.")
    elif tok.kind == "repeat":
        _node(el, _q(N, "fill-character"), tok.value)


def _emit_surrounding_literals(el: ET.Element, toks, *, is_prefix: bool, report=None) -> None:
    num_idxs = [i for i, t in enumerate(toks) if t.kind in ("digit", "const_digit", "decimal", "exp", "slash")]
    if not num_idxs:
        return
    subset = toks[: num_idxs[0]] if is_prefix else toks[num_idxs[-1] + 1 :]
    for tok in subset:
        _emit_ods_literal_tok(el, tok, report=report)


def write_ods_custom_data_style(
    automatic: ET.Element,
    data_name: str,
    code: str,
    *,
    report=None,
) -> str | None:
    """Emit ODF <number:*-style> element(s) for a custom Excel format code and return ``data_name``."""
    try:
        parsed = parse_format_code(code)
    except FormatCodeError:
        if report is not None:
            report.add(
                "style.number_format",
                "omitted",
                "Uninterpreted custom number format cannot be represented in ODS; values are retained.",
            )
        return None

    sections = parsed.sections
    if parsed.has_conditions:
        cond_secs = [s for s in sections if s.condition is not None]
        else_idx = len(cond_secs)
        sub_maps: list[tuple[str, str]] = []
        for idx, csec in enumerate(cond_secs):
            sub_name = f"{data_name}_c{idx}"
            _emit_ods_section(automatic, sub_name, csec, report=report)
            op = "!=" if csec.condition.op == "<>" else csec.condition.op
            th = csec.condition.threshold
            th_str = str(int(th)) if th.is_integer() else repr(th)
            sub_maps.append((f"value(){op}{th_str}", sub_name))
        if else_idx < len(sections):
            root_el = _emit_ods_section(automatic, data_name, sections[else_idx], report=report)
        else:
            root_el = _node(automatic, _q(N, "number-style"), **{_q(Y, "name"): data_name})
            _node(root_el, _q(N, "number"), **{_q(N, "min-integer-digits"): "1"})
        if len(sections) == 4 and report is not None:
            report.add(
                "style.number_format",
                "approximated",
                "ODS omits the fourth text section of multi-section Excel number formats.",
            )
        for cond, target in sub_maps:
            _node(root_el, _q(Y, "map"), **{_q(Y, "condition"): cond, _q(Y, "apply-style-name"): target})
        return data_name

    if len(sections) == 1:
        _emit_ods_section(automatic, data_name, sections[0], report=report)
        return data_name

    # Standard 2, 3, or 4 section format: positive ; negative [; zero [; text]]
    neg_name = f"{data_name}_n"
    _emit_ods_section(automatic, neg_name, sections[1], report=report)
    sub_maps = [("value()<0", neg_name)]
    if len(sections) >= 3:
        zero_name = f"{data_name}_z"
        _emit_ods_section(automatic, zero_name, sections[2], report=report)
        sub_maps.append(("value()=0", zero_name))
    if len(sections) == 4 and report is not None:
        report.add(
            "style.number_format",
            "approximated",
            "ODS omits the fourth text section of multi-section Excel number formats.",
        )
    root_el = _emit_ods_section(automatic, data_name, sections[0], report=report)
    for cond, target in sub_maps:
        _node(root_el, _q(Y, "map"), **{_q(Y, "condition"): cond, _q(Y, "apply-style-name"): target})
    return data_name
