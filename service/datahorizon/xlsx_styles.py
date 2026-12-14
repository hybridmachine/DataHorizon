# SPDX-License-Identifier: GPL-3.0-only
"""XLSX mapping for native format v11 styles: colors, named-style flattening, patterns, gradients, borders, alignment, and deduplicated export."""
import math
import re

from .borders import (
    ALL_BORDER_SIDES,
    BORDER_STYLE_TO_OOXML,
    DIAGONAL_SIDES,
    OOXML_TO_BORDER_STYLE,
    SIDES,
    border_edge_colors,
    border_edges,
    diagonal_edges,
)
from .conversion_report import ConversionReport
from .engine import EngineError, encoded, require, validate_style
from .format_codes import (
    BUILTIN_CODE_TO_ID,
    BUILTIN_NUM_FMTS,
    FormatCodeError,
    LOCALE_DEPENDENT_BUILTIN_IDS,
    parse_format_code,
)
from .formats import exact_named_number_style, number_format_code
from .interchange import R, S, TRANSITIONAL, node, read_xml
from .styles import (
    MAX_NUMBER_FORMAT_LENGTH,
    OOXML_TO_PATTERN,
    PATTERN_TO_OOXML,
    normalize_style,
)
from .xlsx_colors import ColorResolver, parse_indexed_colors


def enabled(item):
    return item is not None and item.get("val", "1") not in ("0", "false")


UNDEFINED_XF = "A cell style index that the stylesheet does not define is ignored."
UNDEFINED_STYLE_XF = "A named style index (xfId) that cellStyleXfs does not define is ignored; direct formatting is mapped."
MAX_IMPORT_TABLE_ENTRIES = 65_536
MAX_STYLES = 64_000  # Excel's 64,000 cell-format ceiling (measured in PR 3E)
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")

_OOXML_TO_ALIGN = {
    "left": "left",
    "center": "center",
    "right": "right",
    "justify": "justify",
    "fill": "fill",
    "distributed": "distributed",
    "centerContinuous": "center_across",
}
_ALIGN_TO_OOXML = {native: ooxml for ooxml, native in _OOXML_TO_ALIGN.items()}

_OOXML_TO_VALIGN = {
    "top": "top",
    "center": "middle",
    "bottom": "bottom",
    "justify": "justify",
    "distributed": "distributed",
}
_VALIGN_TO_OOXML = {native: ooxml for ooxml, native in _OOXML_TO_VALIGN.items()}

_KNOWN_ALIGNMENT_ATTRS = frozenset({
    "horizontal", "vertical", "wrapText", "shrinkToFit", "indent", "textRotation", "justifyLastLine",
})


def _parse_finite_float(text):
    if text is None:
        return None
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


class XlsxStyles:
    def __init__(self, archive, path="xl/styles.xml", report=None, ns=TRANSITIONAL, *, colors=None, relationships=None, budget=None):
        self.ns = ns
        self.cache = {}
        self.recorded = {}
        self.report = report if report is not None else ConversionReport()
        self._where = (None, None)
        self._current = []
        self.fonts = []
        self.fills = []
        self.borders = []
        self.formats = {}
        self.xfs = []
        self.style_xfs = []
        self.root = None
        if path not in archive.namelist():
            self.colors = colors if colors is not None else ColorResolver.from_archive(
                archive, relationships, ns, styles_root=None, budget=budget
            )
            return
        root = read_xml(archive, path, max_elements=1_000_000)
        self.root = root
        require(root.tag == f"{{{self.ns.main}}}styleSheet", "INVALID_SPREADSHEET", "Invalid stylesheet")
        for attr, tag in (
            ("fonts", "fonts"),
            ("fills", "fills"),
            ("borders", "borders"),
            ("xfs", "cellXfs"),
            ("style_xfs", "cellStyleXfs"),
        ):
            setattr(self, attr, root.findall(f"{{{self.ns.main}}}{tag}/*"))
            require(
                len(getattr(self, attr)) <= MAX_IMPORT_TABLE_ENTRIES,
                "LIMIT",
                f"Stylesheet {tag} table exceeds {MAX_IMPORT_TABLE_ENTRIES:,} entries",
            )
        self.formats = {
            item.get("numFmtId"): item.get("formatCode", "")
            for item in root.findall(f"{{{self.ns.main}}}numFmts/{{{self.ns.main}}}numFmt")
        }
        if colors is None:
            self.colors = ColorResolver.from_archive(
                archive, relationships, ns, styles_root=root, budget=budget
            )
        else:
            indexed = parse_indexed_colors(root, ns)
            self.colors = ColorResolver(theme_colors=colors.theme_colors, indexed_colors=indexed)

    def loss(self, category, detail, severity="omitted"):
        """Record one style loss for the cell being resolved (and for later cells sharing the style)."""
        entry = (category, severity, detail)
        if entry not in self._current:
            self._current.append(entry)
        self.report.add(category, severity, detail, sheet=self._where[0], cell=self._where[1])

    @staticmethod
    def index(value, table):
        require(
            isinstance(value, str) and re.fullmatch(r"[0-9]{1,8}", value) is not None and int(value) < len(table),
            "INVALID_SPREADSHEET",
            "Invalid stylesheet index",
        )
        return table[int(value)]

    def _resolve_color(self, element, *, system_fg_as_hex=False):
        """Resolve a CT_Color element to (lowercase_hex_or_None, unresolvable_bool)."""
        if element is None:
            return None, False
        if element.get("auto") in ("1", "true"):
            return None, False
        indexed = element.get("indexed")
        if indexed is not None and re.fullmatch(r"[0-9]{1,3}", indexed.strip()):
            idx = int(indexed.strip())
            if idx == 64:
                return ("#000000", False) if system_fg_as_hex else (None, False)
            if idx == 65:
                return "#ffffff", False
        resolved = self.colors.resolve(element)
        if resolved is not None:
            return resolved.lower(), False
        if self.colors.has_unresolvable_explicit_color(element):
            return None, True
        return None, False

    def _effective_xf_parts(self, xf):
        """Flatten cellStyleXfs inheritance onto a cellXfs entry per ECMA-376 §18.8.10."""
        base_xf = None
        xf_id = xf.get("xfId")
        if xf_id is not None:
            if re.fullmatch(r"[0-9]{1,8}", xf_id) and int(xf_id) < len(self.style_xfs):
                base_xf = self.style_xfs[int(xf_id)]
            elif xf_id != "0":
                self.loss("style.named_style", UNDEFINED_STYLE_XF)

        def pick(attr, apply_attr, default="0"):
            direct = xf.get(attr)
            if base_xf is not None and xf.get(apply_attr) in ("0", "false"):
                return base_xf.get(attr, default)
            if direct is not None:
                if base_xf is not None and direct == default and xf.get(apply_attr) is None and base_xf.get(attr, default) != default:
                    return base_xf.get(attr, default)
                return direct
            if base_xf is not None:
                return base_xf.get(attr, default)
            return default

        num_fmt_id = pick("numFmtId", "applyNumberFormat", "0")
        font_id = pick("fontId", "applyFont", "0")
        fill_id = pick("fillId", "applyFill", "0")
        border_id = pick("borderId", "applyBorder", "0")

        main = f"{{{self.ns.main}}}"
        base_align = base_xf.find(f"{main}alignment") if base_xf is not None else None
        cell_align = xf.find(f"{main}alignment")
        if xf.get("applyAlignment") in ("0", "false"):
            align_attrib = dict(base_align.attrib) if base_align is not None else None
        elif cell_align is not None and base_align is not None:
            align_attrib = {**base_align.attrib, **cell_align.attrib}
        elif cell_align is not None:
            align_attrib = dict(cell_align.attrib)
        elif base_align is not None:
            align_attrib = dict(base_align.attrib)
        else:
            align_attrib = None
        return num_fmt_id, font_id, fill_id, border_id, align_attrib

    def style(self, index="0", *, sheet=None, cell=None):
        """The native style for an xf index; its losses are reported once per cell that uses it."""
        if not self.xfs:
            require(index == "0", "INVALID_SPREADSHEET", "Cell references a missing stylesheet")
            return {}
        if isinstance(index, str) and re.fullmatch(r"[0-9]{1,8}", index) and int(index) >= len(self.xfs):
            # Some producers write indexes past the end of cellXfs; LibreOffice reads such a cell as unstyled.
            self.report.add("style.named_style", "omitted", UNDEFINED_XF, sheet=sheet, cell=cell)
            return {}
        if index in self.cache:
            for category, severity, detail in self.recorded[index]:
                self.report.add(category, severity, detail, sheet=sheet, cell=cell)
            return self.cache[index]
        self._where = (sheet, cell)
        self._current = []
        self.cache[index] = result = self._resolve(index)
        self.recorded[index] = self._current
        return result

    def peek_style(self, index="0"):
        """Resolve an xf index without emitting conversion report entries."""
        if not self.xfs:
            return {}
        if not (isinstance(index, str) and re.fullmatch(r"[0-9]{1,8}", index) and int(index) < len(self.xfs)):
            return {}
        if index in self.cache:
            return self.cache[index]
        from .conversion_report import ConversionReport
        saved_where = getattr(self, "_where", (None, None))
        saved_current = getattr(self, "_current", [])
        saved_report = self.report
        self.report = ConversionReport()
        self._where = (None, None)
        self._current = []
        try:
            result = self._resolve(index)
            self.cache[index] = result
            self.recorded[index] = self._current
            return result
        finally:
            self.report = saved_report
            self._where = saved_where
            self._current = saved_current

    def _resolve_font(self, font, result):
        main = f"{{{self.ns.main}}}"
        if enabled(font.find(f"{main}b")):
            result["bold"] = True
        if enabled(font.find(f"{main}i")):
            result["italic"] = True
        if enabled(font.find(f"{main}strike")):
            result["strike"] = True

        u_elem = font.find(f"{main}u")
        if u_elem is not None:
            u_val = u_elem.get("val", "single")
            if u_val == "single":
                result["underline"] = "single"
            elif u_val == "double":
                result["underline"] = "double"
            elif u_val == "singleAccounting":
                result["underline"] = "single"
                self.loss("style.font", "Accounting underline is approximated as single underline.", "approximated")
            elif u_val == "doubleAccounting":
                result["underline"] = "double"
                self.loss("style.font", "Accounting underline is approximated as double underline.", "approximated")
            elif u_val != "none":
                self.loss("style.font", f"Unsupported underline style ({u_val}) is omitted.")

        va_elem = font.find(f"{main}vertAlign")
        if va_elem is not None:
            va_val = va_elem.get("val", "baseline")
            if va_val in ("superscript", "subscript"):
                result["vert_align"] = va_val
            elif va_val != "baseline":
                self.loss("style.font", f"Unsupported font vertical alignment ({va_val}) is omitted.")

        name_elem = font.find(f"{main}name")
        if name_elem is not None:
            fam = name_elem.get("val", "")
            try:
                validate_style({"font_family": fam})
            except EngineError:
                self.loss("style.font", "Unsupported font_family is omitted.")
            else:
                result["font_family"] = fam

        sz_elem = font.find(f"{main}sz")
        if sz_elem is not None:
            raw_sz = _parse_finite_float(sz_elem.get("val"))
            if raw_sz is not None and 1.0 <= raw_sz <= 409.0 and abs(raw_sz * 2.0 - round(raw_sz * 2.0)) < 1e-6:
                val = int(round(raw_sz)) if abs(raw_sz - round(raw_sz)) < 1e-6 else round(raw_sz * 2.0) / 2.0
                result["font_size"] = val
            else:
                self.loss("style.font", "Unsupported font_size (outside 1–409pt in 0.5pt steps) is omitted.")

        color_elem = font.find(f"{main}color")
        if color_elem is not None:
            hex_color, unresolvable = self._resolve_color(color_elem)
            if hex_color is not None:
                result["text_color"] = hex_color
            elif unresolvable:
                self.loss("style.font", "Unresolvable font color is omitted.")

    def _resolve_fill(self, fill, result):
        main = f"{{{self.ns.main}}}"
        pattern = fill.find(f"{main}patternFill")
        if pattern is not None:
            ptype = pattern.get("patternType")
            if ptype in (None, "none"):
                return
            if ptype == "solid":
                fg_elem = pattern.find(f"{main}fgColor")
                fg_hex, fg_bad = self._resolve_color(fg_elem, system_fg_as_hex=True)
                if fg_hex is not None:
                    result["background"] = fg_hex
                elif fg_bad:
                    self.loss("style.fill", "Unresolvable solid fill color is omitted.")
                return
            native_pat = OOXML_TO_PATTERN.get(ptype)
            if native_pat is None:
                self.loss("style.fill", f"Unsupported pattern fill type ({ptype}) is omitted.")
                return
            fg_hex, fg_bad = self._resolve_color(pattern.find(f"{main}fgColor"), system_fg_as_hex=True)
            bg_hex, bg_bad = self._resolve_color(pattern.find(f"{main}bgColor"), system_fg_as_hex=True)
            if fg_bad or bg_bad:
                self.loss("style.fill", "Unresolvable pattern fill color is omitted.")
            fill_obj = {"type": "pattern", "pattern": native_pat}
            if fg_hex is not None:
                fill_obj["fg_color"] = fg_hex
            if bg_hex is not None:
                fill_obj["bg_color"] = bg_hex
            result["fill"] = fill_obj
            return

        grad = fill.find(f"{main}gradientFill")
        if grad is not None:
            gtype = grad.get("type", "linear")
            if gtype not in ("linear", "path"):
                self.loss("style.fill", f"Unsupported gradient fill type ({gtype}) is omitted.")
                return
            stops = []
            for stop_elem in grad.findall(f"{main}stop"):
                pos = _parse_finite_float(stop_elem.get("position"))
                color_hex, bad = self._resolve_color(stop_elem.find(f"{main}color"), system_fg_as_hex=True)
                if pos is None or not (0.0 <= pos <= 1.0) or color_hex is None or bad:
                    self.loss("style.fill", "Unsupported or unresolvable gradient fill stop is omitted.")
                    return
                stops.append({"position": pos, "color": color_hex})
            stops.sort(key=lambda s: s["position"])
            if not (2 <= len(stops) <= 16):
                self.loss("style.fill", "Gradient fill requires 2 to 16 stops and is omitted.")
                return
            grad_obj = {"type": "gradient", "gradient_type": gtype, "stops": stops}
            if gtype == "linear":
                deg = _parse_finite_float(grad.get("degree"))
                if deg is not None:
                    deg = deg % 360.0
                    grad_obj["degree"] = int(deg) if deg.is_integer() else deg
                else:
                    grad_obj["degree"] = 0
            else:
                for coord in ("left", "right", "top", "bottom"):
                    val = _parse_finite_float(grad.get(coord))
                    if val is not None and 0.0 <= val <= 1.0:
                        grad_obj[coord] = val
            try:
                validate_style({"fill": grad_obj})
            except EngineError:
                self.loss("style.fill", "Unsupported gradient fill specification is omitted.")
            else:
                result["fill"] = grad_obj

    def _resolve_border(self, border, result):
        main = f"{{{self.ns.main}}}"
        cardinal_styles = {}
        cardinal_colors = {}
        for side in SIDES:
            elem = border.find(f"{main}{side}")
            raw_style = elem.get("style") if elem is not None else None
            if raw_style in (None, "none"):
                cardinal_styles[side] = "none"
                cardinal_colors[side] = None
                continue
            mapped = OOXML_TO_BORDER_STYLE.get(raw_style)
            if mapped is None:
                self.loss("style.border", f"Unsupported border line style ({raw_style}) is omitted.")
                cardinal_styles[side] = "none"
                cardinal_colors[side] = None
                continue
            cardinal_styles[side] = mapped
            col_hex, col_bad = self._resolve_color(elem.find(f"{main}color"))
            if col_bad:
                self.loss("style.border", "Unresolvable border color maps to default color.", "approximated")
            cardinal_colors[side] = col_hex

        if all(cardinal_styles[s] == "thin" for s in SIDES) and len(set(cardinal_colors.values())) == 1:
            result["border"] = "box"
            shared_color = cardinal_colors["left"]
            if shared_color is not None:
                result["border_color"] = shared_color
        else:
            for side in SIDES:
                if cardinal_styles[side] != "none":
                    result[f"border_{side}"] = cardinal_styles[side]
                    if cardinal_colors[side] is not None:
                        result[f"border_{side}_color"] = cardinal_colors[side]

        diag_down = border.get("diagonalDown") in ("1", "true")
        diag_up = border.get("diagonalUp") in ("1", "true")
        diag_elem = border.find(f"{main}diagonal")
        if diag_elem is not None and (diag_down or diag_up):
            raw_diag = diag_elem.get("style")
            if raw_diag not in (None, "none"):
                mapped_diag = OOXML_TO_BORDER_STYLE.get(raw_diag)
                if mapped_diag is None:
                    self.loss("style.border", f"Unsupported diagonal border style ({raw_diag}) is omitted.")
                else:
                    d_color, d_bad = self._resolve_color(diag_elem.find(f"{main}color"))
                    if d_bad:
                        self.loss("style.border", "Unresolvable diagonal border color maps to default color.", "approximated")
                    if diag_down:
                        result["border_diagonal_down"] = mapped_diag
                        if d_color is not None:
                            result["border_diagonal_down_color"] = d_color
                    if diag_up:
                        result["border_diagonal_up"] = mapped_diag
                        if d_color is not None:
                            result["border_diagonal_up_color"] = d_color

        for edge in border:
            local_tag = edge.tag.rsplit("}", 1)[-1]
            if local_tag not in ("left", "right", "top", "bottom", "diagonal") and edge.get("style"):
                self.loss("style.border", f"Additional border edge ({local_tag}) is omitted.")

    def _resolve_alignment(self, alignment, result):
        if not alignment:
            return
        horizontal = alignment.get("horizontal")
        if horizontal in _OOXML_TO_ALIGN:
            result["align"] = _OOXML_TO_ALIGN[horizontal]
        elif horizontal not in (None, "general"):
            self.loss("style.alignment", f"Unsupported horizontal alignment ({horizontal}) is omitted.")

        vertical = alignment.get("vertical")
        if vertical in _OOXML_TO_VALIGN:
            result["valign"] = _OOXML_TO_VALIGN[vertical]
        elif vertical is not None:
            self.loss("style.alignment", f"Unsupported vertical alignment ({vertical}) is omitted.")

        if alignment.get("wrapText") in ("1", "true"):
            result["wrap"] = True
        if alignment.get("shrinkToFit") in ("1", "true"):
            result["shrink_to_fit"] = True

        raw_indent = alignment.get("indent")
        if raw_indent is not None:
            if re.fullmatch(r"[0-9]{1,4}", raw_indent) and 0 <= int(raw_indent) <= 250:
                iv = int(raw_indent)
                if iv > 0:
                    result["indent"] = iv
            else:
                self.loss("style.alignment", f"Unsupported indent ({raw_indent}) is omitted.")

        raw_rot = alignment.get("textRotation")
        if raw_rot is not None:
            if re.fullmatch(r"[0-9]{1,3}", raw_rot):
                rv = int(raw_rot)
                if rv == 255:
                    result["vertical_text"] = True
                elif 1 <= rv <= 90:
                    result["rotation"] = rv
                elif 91 <= rv <= 180:
                    result["rotation"] = 90 - rv
                elif rv != 0:
                    self.loss("style.alignment", f"Unsupported text rotation ({raw_rot}) is omitted.")
            else:
                self.loss("style.alignment", f"Unsupported text rotation ({raw_rot}) is omitted.")

        extra = [
            key for key in alignment
            if key not in _KNOWN_ALIGNMENT_ATTRS
            and not (key == "readingOrder" and alignment.get(key) in ("0", ""))
            and not (key == "relativeIndent" and alignment.get(key) in ("0", ""))
        ]
        if extra:
            self.loss("style.alignment", "Unsupported alignment attributes (e.g. readingOrder) are omitted.")

    def _resolve(self, index):
        xf = self.index(index, self.xfs)
        result = {}
        fmt, font_id, fill_id, border_id, alignment = self._effective_xf_parts(xf)
        custom = self.formats.get(fmt)
        locale_builtin = False
        if custom is not None:
            code = custom
        elif re.fullmatch(r"[0-9]{1,8}", fmt) and int(fmt) in BUILTIN_NUM_FMTS:
            num_id = int(fmt)
            code = BUILTIN_NUM_FMTS[num_id]
            locale_builtin = num_id in LOCALE_DEPENDENT_BUILTIN_IDS
        else:
            code = None

        if code is None:
            self.loss(
                "style.number_format",
                f"Number format {fmt} (undefined) is omitted; numeric inputs remain numbers, including date/time serials.",
            )
        elif code:
            mapped = exact_named_number_style(code)
            if mapped is not None:
                result.update(mapped)
                if locale_builtin:
                    self.loss(
                        "style.number_format",
                        f"Locale-dependent built-in number format {fmt} uses invariant fallback '{code}'.",
                        "approximated",
                    )
            elif len(code) > MAX_NUMBER_FORMAT_LENGTH or _CTRL_CHAR_RE.search(code) is not None:
                self.loss(
                    "style.number_format",
                    f"Number format {fmt} exceeds {MAX_NUMBER_FORMAT_LENGTH} characters or contains control characters and is omitted.",
                )
            else:
                result["format"] = "custom"
                result["number_format"] = code
                try:
                    parsed = parse_format_code(code)
                except FormatCodeError:
                    self.loss(
                        "style.number_format",
                        "Format code could not be interpreted; kept verbatim for export and displayed as General.",
                        "approximated",
                    )
                else:
                    if locale_builtin or parsed.has_locale_tag or parsed.has_dbnum:
                        self.loss(
                            "style.number_format",
                            "Locale or calendar tag in number format is ignored; display uses invariant English rules.",
                            "approximated",
                        )

        if self.fonts:
            self._resolve_font(self.index(font_id, self.fonts), result)
        if self.fills:
            self._resolve_fill(self.index(fill_id, self.fills), result)
        if self.borders:
            self._resolve_border(self.index(border_id, self.borders), result)
        self._resolve_alignment(alignment, result)
        return normalize_style(result)


class StyleTable:
    """Cell style indexes in first-use order, index 0 being the empty style; a streaming writer fills it cell by cell."""

    def __init__(self, report=None):
        self.styles = [{}]
        self.dxfs = {}
        self.mapping = {encoded({}): 0}
        self.report = report

    def index(self, style):
        key = encoded(style)
        if key not in self.mapping:
            require(len(self.styles) < MAX_STYLES, "LIMIT", f"XLSX export exceeds {MAX_STYLES:,} distinct native styles")
            self.mapping[key] = len(self.styles)
            self.styles.append(style)
        return self.mapping[key]


def export_styles(cells, *, extra_styles=(), report=None):
    table = StyleTable(report=report)
    for cell in cells:
        table.index(cell.get("style", {}))
    for style in extra_styles:
        if style:
            table.index(style)
    return stylesheet(table.styles, report=report), table.mapping


def _font_key(style):
    return (
        style.get("font_family"),
        style.get("font_size"),
        style.get("text_color", "").lower() if "text_color" in style else None,
        bool(style.get("bold")),
        bool(style.get("italic")),
        bool(style.get("strike")),
        style.get("underline", "none"),
        style.get("vert_align", "baseline"),
    )


def _fill_key(style):
    if "background" in style:
        return ("solid", style["background"].lower())
    if "fill" in style:
        return ("fill", encoded(style["fill"]))
    return ("none",)


def _border_key(style):
    edges = border_edges(style)
    diags = diagonal_edges(style)
    colors = border_edge_colors(style)
    return tuple(
        (side, edges[side] if side in SIDES else diags[side], (colors[side].lower() if colors[side] else None))
        for side in ALL_BORDER_SIDES
    )


def _write_font_element(parent, key):
    family, size, color, bold, italic, strike, underline, vert_align = key
    font = node(parent, "font")
    if bold:
        node(font, "b")
    if italic:
        node(font, "i")
    if strike:
        node(font, "strike")
    if underline in ("single", "double"):
        if underline == "single":
            node(font, "u")
        else:
            node(font, "u", val="double")
    if vert_align in ("superscript", "subscript"):
        node(font, "vertAlign", val=vert_align)
    if size is not None:
        node(font, "sz", val=str(size))
    if color is not None:
        node(font, "color", rgb="FF" + color[1:].upper())
    if family is not None:
        node(font, "name", val=family)


def _write_fill_element(parent, style):
    fill = node(parent, "fill")
    if "background" in style:
        pattern = node(fill, "patternFill", patternType="solid")
        node(pattern, "fgColor", rgb="FF" + style["background"][1:].upper())
        node(pattern, "bgColor", indexed="64")
        return
    f = style.get("fill")
    if not f or f.get("type") == "none":
        node(fill, "patternFill", patternType="none")
        return
    if f["type"] == "pattern":
        ooxml_pat = PATTERN_TO_OOXML.get(f["pattern"], "none")
        pattern = node(fill, "patternFill", patternType=ooxml_pat)
        if f.get("fg_color"):
            node(pattern, "fgColor", rgb="FF" + f["fg_color"][1:].upper())
        if f.get("bg_color"):
            node(pattern, "bgColor", rgb="FF" + f["bg_color"][1:].upper())
        return
    if f["type"] == "gradient":
        attrs = {"type": f["gradient_type"]}
        if f["gradient_type"] == "linear":
            attrs["degree"] = str(f.get("degree", 0))
        else:
            for coord in ("left", "right", "top", "bottom"):
                if coord in f:
                    attrs[coord] = str(f[coord])
        grad = node(fill, "gradientFill", **attrs)
        for stop in f["stops"]:
            s_elem = node(grad, "stop", position=str(stop["position"]))
            node(s_elem, "color", rgb="FF" + stop["color"][1:].upper())


def _write_border_element(parent, key, report=None):
    by_side = {side: (line, color) for side, line, color in key}
    dd_line, dd_color = by_side["diagonal_down"]
    du_line, du_color = by_side["diagonal_up"]
    b_attrs = {}
    if dd_line != "none":
        b_attrs["diagonalDown"] = "1"
    if du_line != "none":
        b_attrs["diagonalUp"] = "1"
    border = node(parent, "border", **b_attrs)
    for side in SIDES:
        line, color = by_side[side]
        edge = node(border, side)
        if line != "none":
            edge.set("style", BORDER_STYLE_TO_OOXML[line])
            if color is not None:
                node(edge, "color", rgb="FF" + color[1:].upper())
            else:
                node(edge, "color", auto="1")
    diag_edge = node(border, "diagonal")
    if dd_line != "none" or du_line != "none":
        if dd_line != "none" and du_line != "none" and (dd_line != du_line or dd_color != du_color) and report is not None:
            report.add(
                "style.border",
                "approximated",
                "XLSX supports one shared diagonal border style/color per cell; diagonal_down is written for both.",
            )
        chosen_line, chosen_color = (dd_line, dd_color) if dd_line != "none" else (du_line, du_color)
        diag_edge.set("style", BORDER_STYLE_TO_OOXML[chosen_line])
        if chosen_color is not None:
            node(diag_edge, "color", rgb="FF" + chosen_color[1:].upper())
        else:
            node(diag_edge, "color", auto="1")


def stylesheet(styles, *, report=None):
    """Build a deduplicated OOXML <styleSheet> for the table's native styles, in index order."""
    import xml.etree.ElementTree as ET
    root = ET.Element("styleSheet", xmlns=S)

    codes = {}
    for style in styles:
        code = number_format_code(style)
        if code not in BUILTIN_CODE_TO_ID and code not in codes:
            codes[code] = str(164 + len(codes))
    if codes:
        formats = node(root, "numFmts", count=str(len(codes)))
        for code, identifier in codes.items():
            node(formats, "numFmt", numFmtId=identifier, formatCode=code)

    # Deduplicate component tables (<fonts>, <fills>, <borders>).
    font_map = {}
    font_list = []
    fill_map = {("none",): 0}
    fill_list = []  # entries starting at index 2 (0=none, 1=gray125 are OOXML sentinels)
    border_map = {}
    border_list = []

    xf_refs = []
    for style in styles:
        fkey = _font_key(style)
        fid = font_map.get(fkey)
        if fid is None:
            fid = len(font_list)
            font_map[fkey] = fid
            font_list.append(fkey)

        flkey = _fill_key(style)
        flid = fill_map.get(flkey)
        if flid is None:
            flid = len(fill_list) + 2
            fill_map[flkey] = flid
            fill_list.append(style)

        bkey = _border_key(style)
        bid = border_map.get(bkey)
        if bid is None:
            bid = len(border_list)
            border_map[bkey] = bid
            border_list.append(bkey)

        xf_refs.append((fid, flid, bid))

    fonts_elem = node(root, "fonts", count=str(len(font_list)))
    for fkey in font_list:
        _write_font_element(fonts_elem, fkey)

    fills_elem = node(root, "fills", count=str(len(fill_list) + 2))
    node(node(fills_elem, "fill"), "patternFill", patternType="none")
    node(node(fills_elem, "fill"), "patternFill", patternType="gray125")
    for style in fill_list:
        _write_fill_element(fills_elem, style)

    borders_elem = node(root, "borders", count=str(len(border_list)))
    for bkey in border_list:
        _write_border_element(borders_elem, bkey, report=report)

    bases = node(root, "cellStyleXfs", count="1")
    node(bases, "xf", numFmtId="0", fontId="0", fillId="0", borderId="0")

    xfs = node(root, "cellXfs", count=str(len(styles)))
    for style, (fid, flid, bid) in zip(styles, xf_refs):
        fmt_code = number_format_code(style)
        builtin_id = BUILTIN_CODE_TO_ID.get(fmt_code)
        num_fmt_id = str(builtin_id) if builtin_id is not None else codes[fmt_code]
        xf = node(
            xfs, "xf",
            numFmtId=num_fmt_id,
            fontId=str(fid),
            fillId=str(flid),
            borderId=str(bid),
            xfId="0",
            applyFont="1",
            applyFill="1",
            applyBorder="1",
            applyNumberFormat="1",
            applyAlignment="1",
        )
        alignment = {}
        if "align" in style and style["align"] in _ALIGN_TO_OOXML:
            alignment["horizontal"] = _ALIGN_TO_OOXML[style["align"]]
        if "valign" in style and style["valign"] in _VALIGN_TO_OOXML:
            alignment["vertical"] = _VALIGN_TO_OOXML[style["valign"]]
        if style.get("wrap"):
            alignment["wrapText"] = "1"
        if style.get("shrink_to_fit"):
            alignment["shrinkToFit"] = "1"
        if style.get("indent", 0) > 0:
            alignment["indent"] = str(style["indent"])
        if style.get("vertical_text"):
            alignment["textRotation"] = "255"
        elif style.get("rotation", 0) != 0:
            rot = style["rotation"]
            alignment["textRotation"] = str(rot if rot > 0 else 90 - rot)
        if alignment:
            node(xf, "alignment", **alignment)

    names = node(root, "cellStyles", count="1")
    node(names, "cellStyle", name="Normal", xfId="0", builtinId="0")
    return root
