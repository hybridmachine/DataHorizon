# SPDX-License-Identifier: GPL-3.0-only
"""Native format v11 cell styles, effective-style cascade, and per-sheet RLE row/column default styles."""
from bisect import bisect_right
import copy
import json
import math
import re

from .borders import (
    ALL_BORDER_SIDES,
    BORDER_STYLES,
    DIAGONAL_SIDES,
    SIDES,
    V11_BORDER_STYLES,
    border_edges,
)
from .formats import TEMPORAL_FORMATS

FORMAT_VERSION = 11
V12_FORMAT_VERSION = 12
SHEET_STYLES_NAMESPACE = "sheet_styles"
SHEET_STYLES_ID = "defaults"

MAX_ROWS = 1_048_576
MAX_COLS = 16_384
MAX_STYLE_RANGES = 16_384
MAX_PALETTE_STYLES = 4_096
MAX_SHEET_STYLES_BYTES = 512 * 1024
MAX_SET_RANGES = 1_024
MAX_GRADIENT_STOPS = 16
MAX_INDENT = 250
MAX_NUMBER_FORMAT_LENGTH = 512

ACTIONS = ("sheet_styles_set",)

V1_ALIGNS = ("left", "center", "right")
ALL_ALIGNS = ("left", "center", "right", "justify", "fill", "distributed", "center_across")
V11_ALIGNS = frozenset(ALL_ALIGNS) - frozenset(V1_ALIGNS)

VALIGNS = ("top", "middle", "bottom", "justify", "distributed")
UNDERLINES = ("none", "single", "double")
VERT_ALIGNS = ("baseline", "superscript", "subscript")

# All 18 ECMA-376 §18.18.55 non-none ST_PatternType values.
PATTERN_TO_OOXML = {
    "solid": "solid",
    "dark_gray": "darkGray",
    "medium_gray": "mediumGray",
    "light_gray": "lightGray",
    "gray125": "gray125",
    "gray0625": "gray0625",
    "dark_horizontal": "darkHorizontal",
    "dark_vertical": "darkVertical",
    "dark_down": "darkDown",
    "dark_up": "darkUp",
    "dark_grid": "darkGrid",
    "dark_trellis": "darkTrellis",
    "light_horizontal": "lightHorizontal",
    "light_vertical": "lightVertical",
    "light_down": "lightDown",
    "light_up": "lightUp",
    "light_grid": "lightGrid",
    "light_trellis": "lightTrellis",
}
OOXML_TO_PATTERN = {ooxml: native for native, ooxml in PATTERN_TO_OOXML.items()}
PATTERN_NAMES = tuple(PATTERN_TO_OOXML.keys())
NON_SOLID_PATTERNS = frozenset(PATTERN_NAMES) - {"solid"}
GRADIENT_TYPES = ("linear", "path")

V1_STYLE_KEYS = frozenset({
    "format", "bold", "italic", "align", "background", "wrap", "border",
    "decimals", "grouping", "currency", "font_family", "font_size", "text_color",
    *(f"border_{side}" for side in SIDES),
})
V11_STYLE_KEYS = frozenset({
    "valign", "indent", "rotation", "vertical_text", "shrink_to_fit",
    "underline", "strike", "vert_align", "fill", "border_color",
    *(f"border_{side}" for side in DIAGONAL_SIDES),
    *(f"border_{side}_color" for side in ALL_BORDER_SIDES),
})
V12_STYLE_KEYS = frozenset({"number_format"})
ALL_STYLE_KEYS = V1_STYLE_KEYS | V11_STYLE_KEYS | V12_STYLE_KEYS

NAMED_FORMATS = ("general", "text", "fixed2", "percent2", "number", "percent", "currency", *TEMPORAL_FORMATS)
ALL_FORMATS = (*NAMED_FORMATS, "custom")

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_FONT_FAMILY_RE = re.compile(r"^[^\x00-\x1f\x7f,\\\"']+$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_BORDER_EDGE_KEYS = frozenset(f"border_{side}" for side in ALL_BORDER_SIDES)
_BORDER_COLOR_KEYS = frozenset({"border_color", *(f"border_{side}_color" for side in ALL_BORDER_SIDES)})
_CARDINAL_BORDER_KEYS = frozenset(f"border_{side}" for side in SIDES)
_CARDINAL_COLOR_KEYS = frozenset(f"border_{side}_color" for side in SIDES)
_BOOL_STYLE_KEYS = frozenset({"bold", "italic", "wrap", "grouping", "strike", "vertical_text", "shrink_to_fit"})


def _require(condition, code, message, status=400):
    if not condition:
        from .engine import EngineError
        raise EngineError(code, message, status)


def _encoded(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _is_finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_color(value, label="color"):
    _require(isinstance(value, str) and _HEX_COLOR_RE.fullmatch(value) is not None,
             "INVALID_STYLE", f"{label}: Expected #RRGGBB")


def _validate_fill(fill):
    _require(isinstance(fill, dict), "INVALID_STYLE", "Fill must be an object")
    kind = fill.get("type")
    if kind == "none":
        _require(set(fill) == {"type"}, "INVALID_STYLE", "Empty fill accepts only 'type'")
        return
    if kind == "pattern":
        _require(not (set(fill) - {"type", "pattern", "fg_color", "bg_color"}),
                 "INVALID_STYLE", "Unsupported pattern fill property")
        pattern = fill.get("pattern")
        _require(pattern in PATTERN_NAMES, "INVALID_STYLE", "Unsupported pattern fill name")
        for color_key in ("fg_color", "bg_color"):
            if color_key in fill and fill[color_key] is not None:
                _validate_color(fill[color_key], color_key)
        return
    if kind == "gradient":
        gtype = fill.get("gradient_type")
        _require(gtype in GRADIENT_TYPES, "INVALID_STYLE", "gradient_type must be linear or path")
        if gtype == "linear":
            allowed = {"type", "gradient_type", "degree", "stops"}
            _require(not (set(fill) - allowed), "INVALID_STYLE", "Unsupported linear gradient property")
            if "degree" in fill:
                deg = fill["degree"]
                _require(_is_finite_number(deg) and 0.0 <= float(deg) <= 360.0,
                         "INVALID_STYLE", "Gradient degree must be between 0 and 360")
        else:
            allowed = {"type", "gradient_type", "left", "right", "top", "bottom", "stops"}
            _require(not (set(fill) - allowed), "INVALID_STYLE", "Unsupported path gradient property")
            for coord in ("left", "right", "top", "bottom"):
                if coord in fill:
                    val = fill[coord]
                    _require(_is_finite_number(val) and 0.0 <= float(val) <= 1.0,
                             "INVALID_STYLE", f"Gradient {coord} must be between 0 and 1")
        stops = fill.get("stops")
        _require(isinstance(stops, list) and 2 <= len(stops) <= MAX_GRADIENT_STOPS,
                 "INVALID_STYLE", f"Gradient requires 2 to {MAX_GRADIENT_STOPS} color stops")
        prev_pos = -1.0
        for stop in stops:
            _require(isinstance(stop, dict) and set(stop) == {"position", "color"},
                     "INVALID_STYLE", "Each gradient stop must contain position and color")
            pos = stop["position"]
            _require(_is_finite_number(pos) and 0.0 <= float(pos) <= 1.0,
                     "INVALID_STYLE", "Gradient stop position must be between 0 and 1")
            _require(float(pos) >= prev_pos, "INVALID_STYLE", "Gradient stops must be ordered by position")
            prev_pos = float(pos)
            _validate_color(stop["color"], "stop color")
        return
    _require(False, "INVALID_STYLE", "Fill type must be pattern, gradient, or none")


def validate_style(style):
    """Validate a v1–v12 native cell style dict."""
    _require(isinstance(style, dict), "INVALID_STYLE", "Style must be an object")
    _require(not (set(style) - ALL_STYLE_KEYS), "UNSUPPORTED_STYLE", "Unsupported style property")
    for key, value in style.items():
        if key == "format":
            _require(value in ALL_FORMATS,
                     "UNSUPPORTED_STYLE", "Unsupported number format")
        elif key == "number_format":
            _require(isinstance(value, str) and 1 <= len(value) <= MAX_NUMBER_FORMAT_LENGTH
                     and _CTRL_CHAR_RE.search(value) is None,
                     "INVALID_STYLE", f"number_format must be 1–{MAX_NUMBER_FORMAT_LENGTH} characters without control characters")
        elif key == "font_family":
            _require(isinstance(value, str) and 1 <= len(value) <= 64 and value == value.strip()
                     and _FONT_FAMILY_RE.fullmatch(value) is not None,
                     "INVALID_STYLE", "Font family must be 1–64 characters without controls, quotes, comma or backslash")
        elif key == "font_size":
            _require(_is_finite_number(value) and 1.0 <= float(value) <= 409.0
                     and abs(float(value) * 2.0 - round(float(value) * 2.0)) < 1e-9,
                     "INVALID_STYLE", "Font size must be 1 to 409 points in 0.5-point increments")
        elif key == "currency":
            _require(isinstance(value, str) and _CURRENCY_RE.fullmatch(value) is not None,
                     "INVALID_STYLE", "Currency label must be three uppercase ASCII letters")
        elif key == "decimals":
            _require(type(value) is int and 0 <= value <= 15,
                     "INVALID_STYLE", "Decimal places must be an integer from 0 to 15")
        elif key == "align":
            _require(value in ALL_ALIGNS, "INVALID_STYLE", "Invalid alignment")
        elif key == "valign":
            _require(value in VALIGNS, "INVALID_STYLE", "Invalid vertical alignment")
        elif key == "indent":
            _require(type(value) is int and 0 <= value <= MAX_INDENT,
                     "INVALID_STYLE", f"Indent must be an integer from 0 to {MAX_INDENT}")
        elif key == "rotation":
            _require(type(value) is int and -90 <= value <= 90,
                     "INVALID_STYLE", "Rotation must be an integer from -90 to 90 degrees")
        elif key == "underline":
            _require(value in UNDERLINES, "INVALID_STYLE", "Underline must be none, single, or double")
        elif key == "vert_align":
            _require(value in VERT_ALIGNS, "INVALID_STYLE", "vert_align must be baseline, superscript, or subscript")
        elif key in ("background", "text_color") or key in _BORDER_COLOR_KEYS:
            _validate_color(value, key)
        elif key in _BORDER_EDGE_KEYS:
            _require(value in BORDER_STYLES, "INVALID_STYLE", "Unsupported border edge style")
        elif key == "border":
            _require(value in ("none", "box"), "INVALID_STYLE", "Border must be none or box")
        elif key == "fill":
            _validate_fill(value)
        elif key in _BOOL_STYLE_KEYS:
            _require(type(value) is bool, "INVALID_STYLE", f"{key} must be boolean")
        else:
            _require(False, "UNSUPPORTED_STYLE", "Unsupported style property")
    _require(not ("background" in style and "fill" in style),
             "INVALID_STYLE", "background and fill are mutually exclusive")
    _require(not (style.get("vertical_text") is True and style.get("rotation", 0) != 0),
             "INVALID_STYLE", "vertical_text and non-zero rotation are mutually exclusive")
    if style.get("format") == "custom":
        _require("number_format" in style,
                 "INVALID_STYLE", "format 'custom' requires a non-empty number_format string")
        _require(not ({"decimals", "grouping", "currency"} & set(style)),
                 "INVALID_STYLE", "format 'custom' cannot be combined with decimals, grouping, or currency")
    else:
        _require("number_format" not in style,
                 "INVALID_STYLE", "number_format is only allowed when format is 'custom'")
    return style


def style_needs_v12(style):
    """True if ``style`` uses native format v12 custom number formats."""
    if not style:
        return False
    return style.get("format") == "custom" or "number_format" in style


def sheet_styles_needs_v12(payload):
    """True if any palette style inside a sheet_styles payload requires native format v12."""
    if not payload:
        return False
    return any(style_needs_v12(entry) for entry in payload.get("styles", ()))


def style_needs_v11(style):
    """True if ``style`` uses any native format v11 property, value, or widened font size."""
    if not style:
        return False
    if V11_STYLE_KEYS.intersection(style):
        return True
    if style.get("align") in V11_ALIGNS:
        return True
    if "font_size" in style:
        fs = style["font_size"]
        if type(fs) is float and not fs.is_integer():
            return True
        if fs < 6 or fs > 72:
            return True
    for side in SIDES:
        if style.get(f"border_{side}") in V11_BORDER_STYLES:
            return True
    return False


def normalize_style(style, *, strip_defaults=True):
    """Return a canonical validated copy of ``style`` (preserving backward-compatible keys)."""
    validate_style(style)
    out = dict(style)
    if "font_size" in out:
        fs = float(out["font_size"])
        out["font_size"] = int(round(fs)) if abs(fs - round(fs)) < 1e-9 else round(fs * 2.0) / 2.0
    for color_key in ("background", "text_color", "border_color",
                      *(f"border_{s}_color" for s in ALL_BORDER_SIDES)):
        if color_key in out and isinstance(out[color_key], str):
            out[color_key] = out[color_key].lower()
    if "fill" in out:
        fill = out["fill"]
        kind = fill["type"]
        if kind == "none":
            if strip_defaults:
                out.pop("fill")
            else:
                out["fill"] = {"type": "none"}
        elif kind == "pattern":
            if fill["pattern"] == "solid":
                out.pop("fill")
                if fill.get("fg_color"):
                    out["background"] = fill["fg_color"].lower()
            else:
                norm_fill = {"type": "pattern", "pattern": fill["pattern"]}
                if fill.get("fg_color") is not None:
                    norm_fill["fg_color"] = fill["fg_color"].lower()
                if fill.get("bg_color") is not None:
                    norm_fill["bg_color"] = fill["bg_color"].lower()
                out["fill"] = norm_fill
        elif kind == "gradient":
            norm_fill = {"type": "gradient", "gradient_type": fill["gradient_type"]}
            if fill["gradient_type"] == "linear":
                deg = float(fill.get("degree", 0.0))
                norm_fill["degree"] = int(deg) if deg.is_integer() else deg
            else:
                for coord in ("left", "right", "top", "bottom"):
                    if coord in fill:
                        norm_fill[coord] = float(fill[coord])
            norm_fill["stops"] = [
                {"position": float(s["position"]), "color": s["color"].lower()}
                for s in fill["stops"]
            ]
            out["fill"] = norm_fill
    if strip_defaults:
        if out.get("vertical_text") is False and "vertical_text" in out:
            out.pop("vertical_text")
        if out.get("rotation") == 0 and "rotation" in out:
            out.pop("rotation")
        if out.get("indent") == 0 and "indent" in out:
            out.pop("indent")
        if out.get("underline") == "none":
            out.pop("underline")
        if out.get("vert_align") == "baseline":
            out.pop("vert_align")
        if out.get("strike") is False:
            out.pop("strike")
        if out.get("shrink_to_fit") is False:
            out.pop("shrink_to_fit")
    for side in ALL_BORDER_SIDES:
        if out.get(f"border_{side}") == "none":
            out.pop(f"border_{side}_color", None)
    return out


def patch_style(base, patch, *, replace=False, preserve_resets=False):
    """Apply validated ``patch`` onto ``base`` style respecting mutual-exclusion and border rules."""
    validate_style(patch)
    if replace:
        return normalize_style(patch, strip_defaults=not preserve_resets)
    merged = dict(base or {})
    # Border shorthand resets cardinal edges (and color on border='none').
    if "border" in patch:
        for key in _CARDINAL_BORDER_KEYS:
            merged.pop(key, None)
        if patch["border"] == "none":
            merged.pop("border_color", None)
            for key in _CARDINAL_COLOR_KEYS:
                merged.pop(key, None)
    elif merged.get("border") == "none":
        if any(patch.get(k) not in (None, "none") for k in _CARDINAL_BORDER_KEYS):
            merged.pop("border", None)
    for side in ALL_BORDER_SIDES:
        if patch.get(f"border_{side}") == "none":
            merged.pop(f"border_{side}_color", None)
    # Fill vs background mutual exclusion.
    if "background" in patch:
        merged.pop("fill", None)
    if "fill" in patch:
        merged.pop("background", None)
        if patch["fill"].get("type") == "none" and not preserve_resets:
            merged.pop("fill", None)
    # Rotation vs vertical_text mutual exclusion.
    if patch.get("vertical_text") is True:
        merged.pop("rotation", None)
    if "rotation" in patch and patch["rotation"] != 0:
        merged.pop("vertical_text", None)
    # Custom number format vs named numeric format mutual exclusion.
    if patch.get("format") == "custom":
        for key in ("decimals", "grouping", "currency"):
            merged.pop(key, None)
    elif "format" in patch:
        merged.pop("number_format", None)
    elif merged.get("format") == "custom" and ({"decimals", "grouping", "currency"} & set(patch)):
        merged.pop("format", None)
        merged.pop("number_format", None)

    merged.update(patch)
    return normalize_style(merged, strip_defaults=not preserve_resets)


def merge_effective_style(col_style, row_style, cell_style):
    """Compute effective style: column default -> row default -> cell style."""
    if not col_style and not row_style:
        return normalize_style(cell_style, strip_defaults=True) if cell_style else {}
    effective = dict(col_style) if col_style else {}
    if row_style:
        effective = patch_style(effective, row_style, replace=False, preserve_resets=False)
    if cell_style:
        effective = patch_style(effective, cell_style, replace=False, preserve_resets=False)
    return effective


def _validate_style_ranges(ranges, maximum, palette_len, axis_label):
    _require(isinstance(ranges, list) and len(ranges) <= MAX_STYLE_RANGES,
             "LIMIT", f"At most {MAX_STYLE_RANGES:,} {axis_label} style ranges per sheet")
    prev_end = 0
    used = set()
    for item in ranges:
        _require(isinstance(item, list) and len(item) == 3,
                 "INVALID_FORMAT", f"{axis_label} style range must be [start, end, style_index]", 409)
        start, end, idx = item
        for val in (start, end, idx):
            _require(type(val) is int, "INVALID_FORMAT", "Style range entries must be integers", 409)
        _require(1 <= start <= end <= maximum,
                 "INVALID_FORMAT", f"{axis_label} style range out of grid bounds", 409)
        _require(start > prev_end,
                 "INVALID_FORMAT", f"{axis_label} style ranges must be strictly sorted and non-overlapping", 409)
        _require(0 <= idx < palette_len,
                 "INVALID_FORMAT", "Style range index out of palette bounds", 409)
        prev_end = end
        used.add(idx)
    return used


def validate_sheet_styles(value):
    """Validate a stored dh_objects(sheet_styles, defaults) payload."""
    _require(isinstance(value, dict) and set(value) == {"styles", "row_ranges", "column_ranges"},
             "INVALID_FORMAT", "Sheet styles must contain styles, row_ranges, and column_ranges", 409)
    styles_list = value["styles"]
    _require(isinstance(styles_list, list) and 1 <= len(styles_list) <= MAX_PALETTE_STYLES,
             "INVALID_FORMAT", f"Sheet styles palette must contain 1 to {MAX_PALETTE_STYLES:,} entries", 409)
    seen = set()
    for entry in styles_list:
        _require(isinstance(entry, dict) and len(entry) > 0,
                 "INVALID_FORMAT", "Sheet style palette entries must be non-empty style objects", 409)
        try:
            validate_style(entry)
        except Exception as error:
            from .engine import EngineError
            if isinstance(error, EngineError):
                raise EngineError("INVALID_FORMAT", error.body["message"], 409) from error
            raise
        key = _encoded(entry)
        _require(key not in seen, "INVALID_FORMAT", "Duplicate style entry in sheet styles palette", 409)
        seen.add(key)
    used = _validate_style_ranges(value["row_ranges"], MAX_ROWS, len(styles_list), "row")
    used |= _validate_style_ranges(value["column_ranges"], MAX_COLS, len(styles_list), "column")
    _require(len(value["row_ranges"]) + len(value["column_ranges"]) > 0,
             "INVALID_FORMAT", "Sheet styles payload cannot be empty", 409)
    _require(len(used) == len(styles_list),
             "INVALID_FORMAT", "Sheet styles palette contains unreferenced entries", 409)
    _require(len(_encoded(value).encode()) <= MAX_SHEET_STYLES_BYTES,
             "LIMIT", f"Sheet styles payload exceeds {MAX_SHEET_STYLES_BYTES // 1024} KiB")
    return value


def _compact_sheet_styles(row_intervals, col_intervals):
    """Build canonical deduplicated payload from [(start, end, style_dict), ...], or None if empty."""
    def coalesce(intervals):
        non_empty = [(s, e, st) for s, e, st in intervals if st]
        if not non_empty:
            return []
        non_empty.sort(key=lambda x: (x[0], x[1]))
        out = [[non_empty[0][0], non_empty[0][1], non_empty[0][2], _encoded(non_empty[0][2])]]
        for s, e, st in non_empty[1:]:
            key = _encoded(st)
            if s == out[-1][1] + 1 and key == out[-1][3]:
                out[-1][1] = e
            else:
                out.append([s, e, st, key])
        return out

    rows = coalesce(row_intervals)
    cols = coalesce(col_intervals)
    if not rows and not cols:
        return None
    _require(len(rows) <= MAX_STYLE_RANGES, "LIMIT", f"Row style ranges exceed {MAX_STYLE_RANGES:,}")
    _require(len(cols) <= MAX_STYLE_RANGES, "LIMIT", f"Column style ranges exceed {MAX_STYLE_RANGES:,}")
    palette = []
    index_by_key = {}

    def intern(st, key):
        idx = index_by_key.get(key)
        if idx is None:
            idx = len(palette)
            _require(idx < MAX_PALETTE_STYLES, "LIMIT", f"Sheet default styles exceed {MAX_PALETTE_STYLES:,} distinct styles")
            index_by_key[key] = idx
            palette.append(st)
        return idx

    row_ranges = [[s, e, intern(st, key)] for s, e, st, key in rows]
    col_ranges = [[s, e, intern(st, key)] for s, e, st, key in cols]
    payload = {"styles": palette, "row_ranges": row_ranges, "column_ranges": col_ranges}
    _require(len(_encoded(payload).encode()) <= MAX_SHEET_STYLES_BYTES,
             "LIMIT", f"Sheet styles payload exceeds {MAX_SHEET_STYLES_BYTES // 1024} KiB")
    return payload


def _coalesce_target_ranges(ranges, maximum):
    """Validate and coalesce input 1-based inclusive [[start, end], ...] ranges."""
    _require(isinstance(ranges, list) and 1 <= len(ranges) <= MAX_SET_RANGES,
             "INVALID_ARGUMENT", f"Provide 1 to {MAX_SET_RANGES:,} ranges")
    parsed = []
    for item in ranges:
        _require(isinstance(item, list) and len(item) == 2,
                 "INVALID_ARGUMENT", "Each range must be [start, end]")
        start, end = item
        _require(type(start) is int and type(end) is int and 1 <= start <= end <= maximum,
                 "INVALID_ARGUMENT", f"Range must be 1..{maximum} with start <= end")
        parsed.append((start, end))
    parsed.sort()
    merged = [list(parsed[0])]
    for s, e in parsed[1:]:
        if s <= merged[-1][1] + 1:
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def apply_sheet_styles_patch(current_payload, axis, ranges, style, *, replace_style=False):
    """Apply a style patch/replacement across 1-based inclusive ``ranges`` on ``axis`` ('row' or 'column')."""
    _require(axis in ("row", "column"), "INVALID_ARGUMENT", "axis must be 'row' or 'column'")
    _require(type(replace_style) is bool, "INVALID_ARGUMENT", "replace_style must be boolean")
    validate_style(style)
    maximum = MAX_ROWS if axis == "row" else MAX_COLS
    targets = _coalesce_target_ranges(ranges, maximum)

    palette = current_payload["styles"] if current_payload else []
    cur_rows = [(s, e, palette[i]) for s, e, i in (current_payload["row_ranges"] if current_payload else ())]
    cur_cols = [(s, e, palette[i]) for s, e, i in (current_payload["column_ranges"] if current_payload else ())]
    existing = cur_rows if axis == "row" else cur_cols

    # Collect all interval boundary points to sweep cleanly in O((E + T) log(E + T)).
    points = set()
    for s, e, _ in existing:
        points.add(s)
        points.add(e + 1)
    for s, e in targets:
        points.add(s)
        points.add(e + 1)
    cuts = sorted(points)

    ex_idx = 0
    tg_idx = 0
    updated = []
    for i in range(len(cuts) - 1):
        seg_s = cuts[i]
        seg_e = cuts[i + 1] - 1
        while ex_idx < len(existing) and existing[ex_idx][1] < seg_s:
            ex_idx += 1
        while tg_idx < len(targets) and targets[tg_idx][1] < seg_s:
            tg_idx += 1
        base = existing[ex_idx][2] if (ex_idx < len(existing) and existing[ex_idx][0] <= seg_s <= existing[ex_idx][1]) else None
        in_target = tg_idx < len(targets) and targets[tg_idx][0] <= seg_s <= targets[tg_idx][1]
        if in_target:
            new_style = patch_style(base, style, replace=replace_style, preserve_resets=(axis == "row" and bool(cur_cols)))
            if new_style:
                updated.append((seg_s, seg_e, new_style))
        elif base:
            updated.append((seg_s, seg_e, base))

    if axis == "row":
        return _compact_sheet_styles(updated, cur_cols)
    return _compact_sheet_styles(cur_rows, updated)


def _shift_interval_1based(start, end, edit_start, count, delete, maximum):
    """Shift a 1-based inclusive interval [start, end] under insert/delete at 1-based edit_start."""
    if not delete:
        if end < edit_start:
            return [(start, end)]
        if start >= edit_start:
            ns, ne = start + count, min(end + count, maximum)
            return [(ns, ne)] if ns <= maximum else []
        # Straddles insertion point: split so newly inserted rows/columns start unformatted.
        out = [(start, edit_start - 1)]
        ns, ne = edit_start + count, min(end + count, maximum)
        if ns <= maximum:
            out.append((ns, ne))
        return out
    edit_end = edit_start + count - 1
    if end < edit_start:
        return [(start, end)]
    if start > edit_end:
        return [(start - count, end - count)]
    if start >= edit_start and end <= edit_end:
        return []
    out = []
    if start < edit_start:
        out.append((start, edit_start - 1))
    if end > edit_end:
        out.append((edit_start, end - count))
    return out


def shift_sheet_styles(payload, axis, start, count, delete):
    """Shift row or column default styles under a structural row/column insert/delete.

    ``axis`` may be 'row', 'col', or 'column'. Returns ``(updated_payload_or_None, changed_bool)``.
    """
    if not payload:
        return None, False
    norm_axis = "row" if axis == "row" else "column"
    maximum = MAX_ROWS if norm_axis == "row" else MAX_COLS
    palette = payload["styles"]
    row_intervals = [(s, e, palette[i]) for s, e, i in payload["row_ranges"]]
    col_intervals = [(s, e, palette[i]) for s, e, i in payload["column_ranges"]]

    target_list = row_intervals if norm_axis == "row" else col_intervals
    shifted = []
    for s, e, st in target_list:
        for ns, ne in _shift_interval_1based(s, e, start, count, delete, maximum):
            shifted.append((ns, ne, st))

    updated = _compact_sheet_styles(shifted, col_intervals) if norm_axis == "row" else _compact_sheet_styles(row_intervals, shifted)
    return updated, (updated != payload)


class SheetStylesIndex:
    """O(log K) lookup over a sheet's RLE row and column default styles."""

    def __init__(self, payload=None):
        self.styles = payload["styles"] if payload else []
        self.row_ranges = payload["row_ranges"] if payload else []
        self.col_ranges = payload["column_ranges"] if payload else []
        self._row_starts = [r[0] for r in self.row_ranges]
        self._col_starts = [c[0] for c in self.col_ranges]

    def __bool__(self):
        return bool(self.row_ranges or self.col_ranges)

    def row_style(self, row_1based):
        if not self._row_starts:
            return None
        pos = bisect_right(self._row_starts, row_1based) - 1
        if pos >= 0:
            s, e, idx = self.row_ranges[pos]
            if s <= row_1based <= e:
                return self.styles[idx]
        return None

    def col_style(self, col_1based):
        if not self._col_starts:
            return None
        pos = bisect_right(self._col_starts, col_1based) - 1
        if pos >= 0:
            s, e, idx = self.col_ranges[pos]
            if s <= col_1based <= e:
                return self.styles[idx]
        return None

    def effective(self, row_1based, col_1based, cell_style):
        """Return ``(effective_style, has_default)`` for a cell coordinate."""
        r_style = self.row_style(row_1based)
        c_style = self.col_style(col_1based)
        if not r_style and not c_style:
            return (cell_style or {}), False
        return merge_effective_style(c_style, r_style, cell_style), True

    def slice_for_range(self, r1, c1, r2, c2, *, rows=None):
        """Return a compact viewport-scoped sheet_styles dict clipped to the requested rows/cols, or None."""
        if not self:
            return None
        clipped_rows = []
        if self.row_ranges:
            if rows is not None:
                for r in rows:
                    st = self.row_style(r)
                    if st:
                        clipped_rows.append((r, r, st))
            else:
                pos = bisect_right(self._row_starts, r1) - 1
                if pos < 0:
                    pos = 0
                for idx in range(pos, len(self.row_ranges)):
                    s, e, si = self.row_ranges[idx]
                    if s > r2:
                        break
                    if e < r1:
                        continue
                    clipped_rows.append((max(s, r1), min(e, r2), self.styles[si]))
        clipped_cols = []
        if self.col_ranges:
            pos = bisect_right(self._col_starts, c1) - 1
            if pos < 0:
                pos = 0
            for idx in range(pos, len(self.col_ranges)):
                s, e, si = self.col_ranges[idx]
                if s > c2:
                    break
                if e < c1:
                    continue
                clipped_cols.append((max(s, c1), min(e, c2), self.styles[si]))
        if not clipped_rows and not clipped_cols:
            return None
        return _compact_sheet_styles(clipped_rows, clipped_cols)


def load_sheet_styles(db, sheet_id):
    """Load the raw sheet_styles payload dict for ``sheet_id``, or None."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < FORMAT_VERSION:
        return None
    row = db.execute(
        "SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
        (SHEET_STYLES_NAMESPACE, sheet_id, SHEET_STYLES_ID),
    ).fetchone()
    return None if row is None else json.loads(row[0])


def sheet_styles_index(db, sheet_id):
    """Return a SheetStylesIndex for ``sheet_id``."""
    return SheetStylesIndex(load_sheet_styles(db, sheet_id))


def read_sheet_styles(book, sheet, args):
    """State-checked read of all row/column default styles for one sheet."""
    _require(isinstance(args, dict), "INVALID_ARGUMENT", "Sheet styles request must be a JSON object")
    extra = set(args) - {"sheet", "expected_state"}
    _require(not extra, "INVALID_ARGUMENT", f"Unsupported sheet-styles request field(s): {', '.join(sorted(extra))}")
    with book.lock:
        book.refresh()
        book.db.execute("BEGIN")
        try:
            book.refresh()
            if "expected_state" in args:
                _require(args.get("expected_state") == book.state(),
                         "STALE_STATE", "Refresh sheet styles before continuing", 409)
            sid = book.sheet(sheet)
            payload = load_sheet_styles(book.db, sid)
            result = {
                "state": book.state(),
                "sheet": sid,
                "styles": payload["styles"] if payload else [],
                "row_ranges": payload["row_ranges"] if payload else [],
                "column_ranges": payload["column_ranges"] if payload else [],
            }
            _require(len(_encoded(result).encode()) <= 4 * 1024 * 1024,
                     "READ_LIMIT", "Sheet styles response exceeds 4 MiB")
            return result
        finally:
            book.db.execute("ROLLBACK")


def mutate(book, request):
    """Execute ``sheet_styles_set`` inside a managed transaction."""
    from . import geometry
    action = request["action"]
    _require(action == "sheet_styles_set", "UNSUPPORTED_OPERATION", f"Unknown style action: {action}")
    extra = set(request) - {
        "operation_id", "expected_state", "action", "label",
        "sheet", "axis", "ranges", "style", "replace_style",
    }
    _require(not extra, "INVALID_ARGUMENT", f"Unsupported sheet_styles_set field(s): {', '.join(sorted(extra))}")
    sid = book.sheet(request.get("sheet", "Sheet1"))
    axis = request.get("axis")
    ranges = request.get("ranges")
    style = request.get("style", {})
    replace_style = request.get("replace_style", False)
    current = load_sheet_styles(book.db, sid)
    updated = apply_sheet_styles_patch(current, axis, ranges, style, replace_style=replace_style)
    geometry.store_object(
        book,
        SHEET_STYLES_NAMESPACE,
        sid,
        SHEET_STYLES_ID,
        updated,
        require_v10=False,
        require_v11=(updated is not None),
        require_v12=sheet_styles_needs_v12(updated),
    )
    return {
        "sheet": sid,
        "axis": axis,
        "row_ranges_count": len(updated["row_ranges"]) if updated else 0,
        "column_ranges_count": len(updated["column_ranges"]) if updated else 0,
        "styles_count": len(updated["styles"]) if updated else 0,
    }


def adjust_structure(book, target, axis, start, count, delete):
    """Shift ``sheet_styles`` on ``target`` during bounded or large structural row/col edits."""
    from . import geometry
    current = load_sheet_styles(book.db, target)
    if current is None:
        return False
    updated, changed = shift_sheet_styles(current, axis, start, count, delete)
    if not changed:
        return False
    geometry.store_object(
        book,
        SHEET_STYLES_NAMESPACE,
        target,
        SHEET_STYLES_ID,
        updated,
        require_v10=False,
        require_v11=(updated is not None),
        require_v12=sheet_styles_needs_v12(updated),
    )
    return True


def copy_sheet(book, target, new_id):
    """Copy ``sheet_styles`` from ``target`` to ``new_id`` during sheet duplication."""
    from . import geometry
    current = load_sheet_styles(book.db, target)
    if current is None:
        return
    geometry.store_object(
        book,
        SHEET_STYLES_NAMESPACE,
        new_id,
        SHEET_STYLES_ID,
        copy.deepcopy(current),
        require_v10=False,
        require_v11=True,
        require_v12=sheet_styles_needs_v12(current),
    )
