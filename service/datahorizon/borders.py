# SPDX-License-Identifier: GPL-3.0-only
"""Portable border edges, line styles (all 14 ECMA-376 ST_BorderStyle values), colors, and ODS mappings."""
import re

SIDES = ("left", "right", "top", "bottom")
DIAGONAL_SIDES = ("diagonal_down", "diagonal_up")
ALL_BORDER_SIDES = SIDES + DIAGONAL_SIDES

V1_BORDER_STYLES = ("none", "thin", "medium", "thick", "dashed", "dotted")
BORDER_STYLES = (
    "none",
    "thin",
    "medium",
    "thick",
    "dashed",
    "dotted",
    "double",
    "hair",
    "medium_dashed",
    "dash_dot",
    "medium_dash_dot",
    "dash_dot_dot",
    "medium_dash_dot_dot",
    "slant_dash_dot",
)
V11_BORDER_STYLES = frozenset(BORDER_STYLES) - frozenset(V1_BORDER_STYLES)

BORDER_STYLE_TO_OOXML = {
    "none": "none",
    "thin": "thin",
    "medium": "medium",
    "thick": "thick",
    "dashed": "dashed",
    "dotted": "dotted",
    "double": "double",
    "hair": "hair",
    "medium_dashed": "mediumDashed",
    "dash_dot": "dashDot",
    "medium_dash_dot": "mediumDashDot",
    "dash_dot_dot": "dashDotDot",
    "medium_dash_dot_dot": "mediumDashDotDot",
    "slant_dash_dot": "slantDashDot",
}
OOXML_TO_BORDER_STYLE = {ooxml: native for native, ooxml in BORDER_STYLE_TO_OOXML.items()}

# ODF XSL-FO border representation (width + style; color appended by ods_border_value).
# Dash-dot variants have no exact XSL-FO border-style equivalent and approximate to dashed/dotted with a report entry.
ODS_BORDER_SPECS = {
    "none": None,
    "hair": ("0.25pt", "solid", False),
    "thin": ("0.75pt", "solid", False),
    "medium": ("1.5pt", "solid", False),
    "thick": ("2.25pt", "solid", False),
    "double": ("2.25pt", "double", False),
    "dashed": ("0.75pt", "dashed", False),
    "dotted": ("0.75pt", "dotted", False),
    "medium_dashed": ("1.5pt", "dashed", False),
    "dash_dot": ("0.75pt", "dashed", True),
    "medium_dash_dot": ("1.5pt", "dashed", True),
    "dash_dot_dot": ("0.75pt", "dotted", True),
    "medium_dash_dot_dot": ("1.5pt", "dotted", True),
    "slant_dash_dot": ("1.5pt", "dashed", True),
}

ODS_BORDERS = {
    style: ("none" if spec is None else f"{spec[0]} {spec[1]} #000000")
    for style, spec in ODS_BORDER_SPECS.items()
}

_ODS_WIDTH_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)(pt|px|cm|mm|in)$")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def border_edges(style):
    """Cardinal border line styles (left/right/top/bottom)."""
    return {side: style.get("border_" + side, "thin" if style.get("border") == "box" else "none") for side in SIDES}


def diagonal_edges(style):
    """Diagonal border line styles (diagonal_down/diagonal_up)."""
    return {side: style.get("border_" + side, "none") for side in DIAGONAL_SIDES}


def all_border_edges(style):
    """All six border edges (cardinal + diagonal)."""
    edges = border_edges(style)
    edges.update(diagonal_edges(style))
    return edges


def border_edge_colors(style):
    """Per-edge explicit RGB colors (None means automatic/default color)."""
    cardinal = border_edges(style)
    fallback = style.get("border_color")
    colors = {}
    for side in SIDES:
        if cardinal[side] == "none":
            colors[side] = None
        else:
            colors[side] = style.get(f"border_{side}_color", fallback)
    for side in DIAGONAL_SIDES:
        if style.get("border_" + side, "none") == "none":
            colors[side] = None
        else:
            colors[side] = style.get(f"border_{side}_color")
    return colors


def ods_border_value(line_style, color=None):
    """Return (fo_border_string, approximated_bool) for an ODF border attribute."""
    spec = ODS_BORDER_SPECS.get(line_style)
    if spec is None:
        return "none", False
    width, pattern, approx = spec
    rgb = color.lower() if isinstance(color, str) and _HEX_RE.fullmatch(color) else "#000000"
    return f"{width} {pattern} {rgb}", approx


def _ods_width_to_pt(token):
    match = _ODS_WIDTH_RE.fullmatch(token or "")
    if not match:
        return None
    val, unit = float(match[1]), match[2]
    if unit == "pt":
        return val
    if unit == "px":
        return val * 0.75
    if unit == "in":
        return val * 72.0
    if unit == "cm":
        return val * (72.0 / 2.54)
    if unit == "mm":
        return val * (72.0 / 25.4)
    return None


def parse_ods_border_edge(value):
    """Parse an ODF border string into (line_style_or_None, color_or_None, approximated_bool).

    Returns ('none', None, False) for 'none'. Returns (None, None, False) if unparseable.
    """
    if value == "none":
        return "none", None, False
    if not isinstance(value, str):
        return None, None, False
    parts = value.strip().split()
    if len(parts) != 3:
        return None, None, False
    width_tok, pattern, color_tok = parts
    pt = _ods_width_to_pt(width_tok)
    if pt is None or not _HEX_RE.fullmatch(color_tok):
        return None, None, False
    color = color_tok.lower()
    if pattern == "double":
        return "double", color, False
    if pattern == "solid":
        if pt <= 0.4:
            return "hair", color, False
        if pt <= 1.1:
            return "thin", color, False
        if pt <= 1.9:
            return "medium", color, False
        return "thick", color, False
    if pattern == "dashed":
        if pt >= 1.25:
            return "medium_dashed", color, False
        return "dashed", color, False
    if pattern == "dotted":
        return "dotted", color, pt >= 1.25
    if pattern in ("dash-dot", "dot-dash"):
        return ("medium_dash_dot" if pt >= 1.25 else "dash_dot"), color, False
    if pattern in ("dash-dot-dot", "dot-dot-dash"):
        return ("medium_dash_dot_dot" if pt >= 1.25 else "dash_dot_dot"), color, False
    return None, None, False


def parse_ods_border(value):
    """Backward-compatible helper returning only the mapped border line style (or None)."""
    line, _, _ = parse_ods_border_edge(value)
    return line
