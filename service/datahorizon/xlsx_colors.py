# SPDX-License-Identifier: GPL-3.0-only
"""Reusable OOXML color resolver (ECMA-376 Part 1 §18.8.3, §18.8.27, §20.1.6.2).

Resolves SpreadsheetML CT_Color elements (tabColor, font color, fill fgColor/bgColor,
border color) from direct ARGB/RGB, theme index + xl/theme/theme1.xml + HSL tint,
or the 64-entry indexed palette (with optional xl/styles.xml <indexedColors> override)
into canonical uppercase #RRGGBB strings.
"""
import colorsys
import math
import re

from .engine import EngineError
from .interchange import TRANSITIONAL, read_xml, related_part

# SpreadsheetML CT_Color/@theme index mapping (0..11).
# Note: SpreadsheetML swaps lt1/dk1 (0/1) and lt2/dk2 (2/3) relative to DrawingML's
# <a:clrScheme> element order (dk1, lt1, dk2, lt2).
THEME_SLOTS = (
    "lt1", "dk1", "lt2", "dk2",
    "accent1", "accent2", "accent3", "accent4", "accent5", "accent6",
    "hlink", "folHlink",
)

# Standard Microsoft Office default theme palette corresponding to THEME_SLOTS.
OFFICE_THEME_DEFAULTS = (
    "#FFFFFF",  # 0: lt1 (window)
    "#000000",  # 1: dk1 (windowText)
    "#EEECE1",  # 2: lt2
    "#1F497D",  # 3: dk2
    "#4F81BD",  # 4: accent1
    "#C0504D",  # 5: accent2
    "#9BBB59",  # 6: accent3
    "#8064A2",  # 7: accent4
    "#4BACC6",  # 8: accent5
    "#F79646",  # 9: accent6
    "#0000FF",  # 10: hlink
    "#800080",  # 11: folHlink
)

# Standard ECMA-376 §18.8.27 64-entry indexed color palette (indices 0..63).
INDEXED_PALETTE = (
    "#000000", "#FFFFFF", "#FF0000", "#00FF00", "#0000FF", "#FFFF00", "#FF00FF", "#00FFFF",  # 0..7
    "#000000", "#FFFFFF", "#FF0000", "#00FF00", "#0000FF", "#FFFF00", "#FF00FF", "#00FFFF",  # 8..15
    "#800000", "#008000", "#000080", "#808000", "#800080", "#008080", "#C0C0C0", "#808080",  # 16..23
    "#9999FF", "#993366", "#FFFFCC", "#CCFFFF", "#660066", "#FF8080", "#0066CC", "#CCCCFF",  # 24..31
    "#000080", "#FF00FF", "#FFFF00", "#00FFFF", "#800080", "#800000", "#008080", "#0000FF",  # 32..39
    "#00CCFF", "#CCFFFF", "#CCFFCC", "#FFFF99", "#99CCFF", "#FF99CC", "#CC99FF", "#FFCC99",  # 40..47
    "#3366FF", "#33CCCC", "#99CC00", "#FFCC00", "#FF9900", "#FF6600", "#666699", "#969696",  # 48..55
    "#003366", "#339966", "#003300", "#333300", "#993300", "#993366", "#333399", "#333333",  # 56..63
)

_SYS_CLR_FALLBACKS = {
    "window": "#FFFFFF",
    "windowText": "#000000",
    "btnFace": "#F0F0F0",
    "btnText": "#000000",
    "highlight": "#3399FF",
    "highlightText": "#FFFFFF",
    "grayText": "#808080",
    "infoBk": "#FFFFE1",
    "infoText": "#000000",
}

_HEX8 = re.compile(r"^[0-9A-Fa-f]{8}$")
_HEX6 = re.compile(r"^[0-9A-Fa-f]{6}$")
_TRUE = ("1", "true")
_MAX_INDEXED_OVERRIDE = 256


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def normalize_rgb(value):
    """Parse an OOXML AARRGGBB or RRGGBB hex string (optional leading '#') to uppercase '#RRGGBB', or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith("#"):
        text = text[1:]
    if _HEX8.fullmatch(text):
        return "#" + text[2:].upper()
    if _HEX6.fullmatch(text):
        return "#" + text.upper()
    return None


def apply_tint(rgb_hex, tint):
    """Apply an ECMA-376 §18.8.3 HSL luminance tint (-1.0..1.0) to '#RRGGBB' and return uppercase '#RRGGBB'."""
    base = normalize_rgb(rgb_hex)
    if base is None:
        raise ValueError(f"Expected #RRGGBB color, got {rgb_hex!r}")
    if tint is None:
        return base
    try:
        t = float(tint)
    except (TypeError, ValueError):
        return base
    if not math.isfinite(t) or t == 0.0:
        return base
    t = max(-1.0, min(1.0, t))
    r = int(base[1:3], 16) / 255.0
    g = int(base[3:5], 16) / 255.0
    b = int(base[5:7], 16) / 255.0
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if t < 0.0:
        l = l * (1.0 + t)
    else:
        l = l * (1.0 - t) + t
    l = max(0.0, min(1.0, l))
    nr, ng, nb = colorsys.hls_to_rgb(h, l, s)
    ri = max(0, min(255, int(round(nr * 255.0))))
    gi = max(0, min(255, int(round(ng * 255.0))))
    bi = max(0, min(255, int(round(nb * 255.0))))
    return f"#{ri:02X}{gi:02X}{bi:02X}"


def parse_theme_colors(theme_root):
    """Extract the 12-entry SpreadsheetML theme palette from a parsed <a:theme> root element."""
    palette = list(OFFICE_THEME_DEFAULTS)
    if theme_root is None:
        return tuple(palette)
    clr_scheme = None
    for elem in theme_root.iter():
        if _local(elem.tag) == "clrScheme":
            clr_scheme = elem
            break
    if clr_scheme is None:
        return tuple(palette)
    by_slot = {}
    for child in clr_scheme:
        slot = _local(child.tag)
        if slot not in THEME_SLOTS:
            continue
        resolved = None
        for color_node in child:
            kind = _local(color_node.tag)
            if kind == "srgbClr":
                resolved = normalize_rgb(color_node.get("val"))
            elif kind == "sysClr":
                resolved = normalize_rgb(color_node.get("lastClr")) or _SYS_CLR_FALLBACKS.get(color_node.get("val", ""))
            if resolved is not None:
                break
        if resolved is not None:
            by_slot[slot] = resolved
    for idx, slot in enumerate(THEME_SLOTS):
        if slot in by_slot:
            palette[idx] = by_slot[slot]
    return tuple(palette)


def parse_indexed_colors(styles_root, ns=TRANSITIONAL):
    """Parse optional <colors><indexedColors> overrides (indices 0..63) from xl/styles.xml onto INDEXED_PALETTE."""
    palette = list(INDEXED_PALETTE)
    if styles_root is None:
        return tuple(palette)
    main = f"{{{ns.main}}}"
    indexed = styles_root.find(f"{main}colors/{main}indexedColors")
    if indexed is None:
        return tuple(palette)
    idx = 0
    for child in indexed:
        if _local(child.tag) != "rgbColor":
            continue
        if idx >= len(palette):
            break
        color = normalize_rgb(child.get("rgb"))
        if color is not None:
            palette[idx] = color
        idx += 1
    return tuple(palette)


def theme_path(archive, relationships, ns=TRANSITIONAL):
    """Locate the workbook's theme part via workbook relationships or conventional xl/theme/theme1.xml."""
    path = None
    if relationships is not None:
        try:
            path = related_part(relationships, "theme", ns)
        except EngineError:
            path = None
    names = archive.namelist()
    if path and path in names:
        return path
    if "xl/theme/theme1.xml" in names:
        return "xl/theme/theme1.xml"
    return None


class ColorResolver:
    """Resolves OOXML CT_Color attributes/elements to canonical uppercase '#RRGGBB'."""

    def __init__(self, theme_colors=OFFICE_THEME_DEFAULTS, indexed_colors=INDEXED_PALETTE):
        self.theme_colors = tuple(theme_colors)
        self.indexed_colors = tuple(indexed_colors)

    @classmethod
    def from_archive(cls, archive, relationships=None, ns=TRANSITIONAL, *, styles_root=None, budget=None):
        """Build a ColorResolver from an open XLSX archive, charging `budget` if supplied.

        DTD/entity violations and expanded-size LIMIT errors propagate; any other unreadable
        theme part falls back gracefully to OFFICE_THEME_DEFAULTS.
        """
        theme_colors = OFFICE_THEME_DEFAULTS
        path = theme_path(archive, relationships, ns)
        if path is not None:
            try:
                from .xlsx_stream import CHUNK, _admit_whole, _check_declaration
                if budget is not None:
                    _admit_whole(archive, path, budget)
                else:
                    with archive.open(path) as stream:
                        _check_declaration(stream.read(CHUNK))
                theme_root = read_xml(archive, path)
                theme_colors = parse_theme_colors(theme_root)
            except EngineError as error:
                code = error.body.get("code")
                msg = error.body.get("message", "")
                if (code == "LIMIT" and "Expanded" in msg) or "DTD" in msg or "UTF-8 XML" in msg:
                    raise
                theme_colors = OFFICE_THEME_DEFAULTS
        indexed_colors = parse_indexed_colors(styles_root, ns)
        return cls(theme_colors=theme_colors, indexed_colors=indexed_colors)

    def resolve_attrs(self, *, rgb=None, theme=None, indexed=None, tint=None, auto=None):
        """Resolve CT_Color attributes to uppercase '#RRGGBB' or None."""
        if auto in _TRUE:
            return None
        base = None
        if rgb is not None:
            base = normalize_rgb(rgb)
        elif theme is not None:
            if isinstance(theme, str) and re.fullmatch(r"[0-9]{1,3}", theme.strip()):
                idx = int(theme.strip())
                if 0 <= idx < len(self.theme_colors):
                    base = self.theme_colors[idx]
            elif isinstance(theme, int) and not isinstance(theme, bool) and 0 <= theme < len(self.theme_colors):
                base = self.theme_colors[theme]
        elif indexed is not None:
            if isinstance(indexed, str) and re.fullmatch(r"[0-9]{1,3}", indexed.strip()):
                idx = int(indexed.strip())
                if 0 <= idx < len(self.indexed_colors):
                    base = self.indexed_colors[idx]
            elif isinstance(indexed, int) and not isinstance(indexed, bool) and 0 <= indexed < len(self.indexed_colors):
                base = self.indexed_colors[indexed]
        if base is None:
            return None
        return apply_tint(base, tint)

    def resolve(self, element):
        """Resolve an ElementTree CT_Color element to uppercase '#RRGGBB' or None."""
        if element is None:
            return None
        return self.resolve_attrs(
            rgb=element.get("rgb"),
            theme=element.get("theme"),
            indexed=element.get("indexed"),
            tint=element.get("tint"),
            auto=element.get("auto"),
        )

    def has_unresolvable_explicit_color(self, element):
        """True when `element` declares an explicit non-auto color that could not be resolved."""
        if element is None:
            return False
        if element.get("auto") in _TRUE:
            return False
        if not any(element.get(k) is not None for k in ("rgb", "theme", "indexed")):
            return False
        return self.resolve(element) is None
