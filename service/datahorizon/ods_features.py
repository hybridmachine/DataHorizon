# SPDX-License-Identifier: GPL-3.0-only
"""Sheet and workbook features of an ODS package that DataHorizon does not import, as report entries.

The ODS counterpart of xlsx_features, with the same categories (sheet.feature, workbook.feature) and feature ids
where the formats share a feature. Both ODS readers feed the same scanners: the tree reader walks each parsed
table:table in document order and the streaming reader passes each element as its end event streams past, so the
entries agree without either holding a sheet. A scanner reads only the element that has just ended and the tags of
its ancestors.

Frozen and split panes are read from settings.xml (view settings, not content). Column widths are reported for the
columns whose width differs from the sheet's most common column width: LibreOffice writes a width for every column,
so only a departure from the width most columns share is a setting worth naming.

As in xlsx_features, nothing kept grows with the file beyond a named bound: layout styles stop at MAX_LAYOUT_STYLES
(LIMIT), distinct validation names saturate in a DistinctCount, auto-filtered ranges are kept per sheet for at most
LARGE_SHEETS short names, and merged or hyperlinked items beyond LARGE_CELLS reject the file with LIMIT.
"""
import re
import xml.etree.ElementTree as ET

from .conversion_report import SHEET_FEATURE, WORKBOOK_FEATURE
from .engine import require
from .ods import O, T, X, Y, q
from .xlsx_features import COUNTED_ITEMS, IMPORTED_SHEET_GEOMETRY, MAX_DISTINCT, MAX_FEATURE_ITEMS, SHEET_FEATURES, DistinctCount
from .xlsx_stream import LARGE_SHEETS

MAX_LAYOUT_STYLES = 65_536  # column, row and table styles kept by name
MAX_SHEET_NAME = 31  # characters, as Workbook.check_name allows: a longer name names no sheet
TABLE_STYLE_BYTES = 1024*1024  # style names of the sheets, kept to tell hidden sheets

CALCEXT = "urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0"
TABLEEXT = "urn:org:documentfoundation:names:experimental:table:xmlns:tableext:1.0"
TABLEOOO = "http://openoffice.org/2009/table"
_TAB_COLOR_ATTRS = (q(T, "tab-color"), q(CALCEXT, "tab-color"), q(TABLEEXT, "tab-color"), q(TABLEOOO, "tab-color"))
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
DRAW = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
CHART = "urn:oasis:names:tc:opendocument:xmlns:chart:1.0"
SVG = "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"
XLINK = "http://www.w3.org/1999/xlink"
FORM = "urn:oasis:names:tc:opendocument:xmlns:form:1.0"
CONFIG = "urn:oasis:names:tc:opendocument:xmlns:config:1.0"
ET.register_namespace("config", CONFIG)
DRAW_PREFIX = "{" + DRAW + "}"

TABLE, ROW, CELL, COVERED = q(T, "table"), q(T, "table-row"), q(T, "table-cell"), q(T, "covered-table-cell")
COLUMN = q(T, "table-column")
GROUPS = frozenset((q(T, "table-row-group"), q(T, "table-column-group")))
ANNOTATION, LINK, SPAN = q(O, "annotation"), q(X, "a"), q(X, "span")
CONDITIONAL = q(CALCEXT, "conditional-format")
SCENARIO, SHAPES, FORMS = q(T, "scenario"), q(T, "shapes"), q(O, "forms")
HIDDEN = ("collapse", "filter")
# Every non-drawing tag OdsSheetFeatures reads; a streaming caller passes only these (and draw:* elements).
SHEET_TAGS = frozenset((TABLE, ROW, CELL, COVERED, COLUMN, *GROUPS, ANNOTATION, LINK, SPAN, CONDITIONAL, SCENARIO,
                        q(FORM, "form")))

WORKBOOK_FEATURES = ("defined_names", "external_references", "hidden_sheets", "workbook_protection",
                     "calculation_settings", "tracked_changes", "label_ranges", "data_consolidation", "pivot_tables",
                     "embedded_objects", "macros")
NAMED = frozenset((q(T, "named-range"), q(T, "named-expression")))
DATABASE_RANGE, FILTER = q(T, "database-range"), q(T, "filter")
TABLE_SOURCE = q(T, "table-source")
# Every tag OdsWorkbookFeatures reads, wherever it appears in content.xml.
WORKBOOK_TAGS = frozenset((*NAMED, DATABASE_RANGE, q(T, "dde-link"), q(T, "table-source"), q(O, "spreadsheet"),
                           q(T, "iteration"), q(T, "calculation-settings"), q(T, "changed-region"), q(T, "label-range"),
                           q(T, "consolidation"), q(T, "data-pilot-table")))
OBJECT_DIRECTORY = re.compile(r"(Object [^/]+)/")
MACRO_DIRECTORY = re.compile(r"(?:Basic|Scripts)/")


class LayoutStyles:
    """Column, row and table styles by name: column width, custom row height, table visibility and tab color."""
    def __init__(self):
        self.widths, self.heights, self.row_heights, self.hidden_tables = {}, set(), {}, set()
        self.tab_colors, self.invalid_tab_colors = {}, set()
        self.names = set()  # every layout style name kept, for the MAX_LAYOUT_STYLES bound

    def add(self, item):
        """Keep a column, row or table style; return whether `item` is one."""
        if item.tag != q(Y, "style"): return False
        family, name = item.get(q(Y, "family")), item.get(q(Y, "name"))
        if family not in ("table-column", "table-row", "table"): return False
        if (family, name) not in self.names:
            require(len(self.names) < MAX_LAYOUT_STYLES, "LIMIT", f"ODS layout styles exceed {MAX_LAYOUT_STYLES:,} definitions")
            self.names.add((family, name))
        if family == "table-column":
            props = item.find(q(Y, "table-column-properties"))
            self.widths[name] = props.get(q(Y, "column-width")) if props is not None else None
        elif family == "table-row":
            props = item.find(q(Y, "table-row-properties"))
            height = props.get(q(Y, "row-height")) if props is not None else None
            custom = height is not None and props.get(q(Y, "use-optimal-row-height")) != "true"
            if custom:
                self.heights.add(name)
                self.row_heights[name] = height
            else:
                self.heights.discard(name)
                self.row_heights.pop(name, None)
        elif family == "table":
            props = item.find(q(Y, "table-properties"))
            if props is not None and props.get(q(T, "display")) == "false": self.hidden_tables.add(name)
            else: self.hidden_tables.discard(name)
            color = None
            saw_attr = False
            if props is not None:
                for attr in _TAB_COLOR_ATTRS:
                    raw = props.get(attr)
                    if raw is not None:
                        saw_attr = True
                        if _HEX_COLOR.fullmatch(raw.strip()):
                            color = raw.strip().upper()
                            break
            if color is not None:
                self.tab_colors[name] = color
                self.invalid_tab_colors.discard(name)
            else:
                self.tab_colors.pop(name, None)
                if saw_attr: self.invalid_tab_colors.add(name)
                else: self.invalid_tab_colors.discard(name)
        return True


def mapped_styles(cell_styles):
    """Names of the cell styles that carry conditions (style:map), from OdsStyles.styles."""
    return frozenset(name for name, item in cell_styles.items() if item.find(q(Y, "map")) is not None)


def _repeats(item, name):
    value = item.get(q(T, name), "1")
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,6}", value) else 1


class OdsSheetFeatures:
    """Counts the unimported features of one table:table as its elements end, then reports them."""
    def __init__(self, layout, mapped=frozenset(), pane=None, charts=None, *, import_geometry=False, tab_color_state=None, import_attachments=False):
        """`charts` is the set of frames the chart reading has found to be charts (ods_charts.SheetFrames.charts); a
        frame in it is not a drawing left out, and is removed from it as it is met."""
        self.layout, self.mapped, self.pane = layout, mapped, pane
        self.import_geometry = import_geometry
        self.import_attachments = import_attachments
        self.tab_color_state = tab_color_state  # "resolved", "invalid", or None
        self.charts = set() if charts is None else charts
        self.counts, self.widths = {}, {}  # widths: by layout width, so at most MAX_LAYOUT_STYLES+1 keys
        self.validations, self.mapped_used = DistinctCount(), set()
        self.rich_cell = False

    def add(self, feature, count=1):
        if count > 0:
            self.counts[feature] = total = self.counts.get(feature, 0) + count
            if feature in COUNTED_ITEMS:
                require(total <= MAX_FEATURE_ITEMS, "LIMIT", f"A sheet holds more than {MAX_FEATURE_ITEMS:,} {COUNTED_ITEMS[feature]}")

    def end(self, ancestors, item):
        """An element of the table that has ended; `ancestors` are the tags from the table:table down to its parent."""
        tag = item.tag
        if tag == CELL or tag == COVERED:
            if tag == CELL:
                if _repeats(item, "number-columns-spanned") > 1 or _repeats(item, "number-rows-spanned") > 1:
                    self.add("merged_cells", _repeats(item, "number-columns-repeated"))
                validation = item.get(q(T, "content-validation-name"))
                if validation: self.validations.add(validation)
                style = item.get(q(T, "style-name"))
                if style in self.mapped: self.mapped_used.add(style)
            if self.rich_cell: self.add("rich_text"); self.rich_cell = False
        elif tag == ROW:
            repeats = _repeats(item, "number-rows-repeated")
            if item.get(q(T, "visibility")) in HIDDEN: self.add("hidden_rows_columns", repeats)
            if item.get(q(T, "style-name")) in self.layout.heights: self.add("row_heights", repeats)
        elif tag == COLUMN:
            repeats = _repeats(item, "number-columns-repeated")
            if item.get(q(T, "visibility")) in HIDDEN: self.add("hidden_rows_columns", repeats)
            width = self.layout.widths.get(item.get(q(T, "style-name")))
            self.widths[width] = self.widths.get(width, 0) + repeats
            if item.get(q(T, "default-cell-style-name")) not in (None, "Default"): self.add("row_column_styles", repeats)
        elif tag in GROUPS: self.add("outline")
        elif tag == CONDITIONAL: self.add("conditional_formatting")
        elif tag == SCENARIO: self.add("scenarios")
        elif tag == TABLE and not ancestors:
            if item.get(q(T, "protected")) == "true": self.add("sheet_protection")
            if item.get(q(T, "print-ranges")): self.counts["page_setup"] = 1
        elif tag.startswith(DRAW_PREFIX):
            if ancestors and ancestors[-1] in (SHAPES, CELL):
                if item in self.charts: self.charts.discard(item)
                else: self.add("drawings")
        elif CELL in ancestors or COVERED in ancestors:
            inside_note = ANNOTATION in ancestors
            if tag == ANNOTATION: self.add("comments")
            elif tag == LINK and not inside_note: self.add("hyperlinks")
            elif tag == SPAN and not inside_note and item.get(q(X, "style-name")): self.rich_cell = True
        elif tag == q(FORM, "form") and ancestors and ancestors[-1] == FORMS: self.add("form_controls")

    def report(self, report, sheet, extra=()):
        """Add one omitted entry per feature found, in xlsx_features.SHEET_FEATURES order. `extra` holds
        (feature, count) pairs found outside the table (its auto-filter database ranges)."""
        if len(self.widths) > 1: self.add("column_widths", sum(self.widths.values()) - max(self.widths.values()))
        self.add("data_validation", len(self.validations))
        if "conditional_formatting" not in self.counts: self.add("conditional_formatting", len(self.mapped_used))
        if self.pane: self.add(self.pane)
        if self.tab_color_state in ("resolved", "invalid"): self.add("tab_colour")
        for feature, count in extra: self.add(feature, count)
        saturated = {"data_validation"} if self.validations.saturated else set()
        for feature in SHEET_FEATURES:
            if self.import_attachments and feature in ("hyperlinks", "comments", "rich_text"):
                continue
            if self.import_geometry:
                if feature in IMPORTED_SHEET_GEOMETRY: continue
                if feature == "tab_colour" and self.tab_color_state == "resolved": continue
            if feature in self.counts:
                report.add(SHEET_FEATURE, "omitted", feature, sheet=sheet, count=self.counts[feature], at_least=feature in saturated)


def scan_table(table, features):
    """Feed a parsed table:table to `features` in document order, as the streaming reader does."""
    ancestors = []
    def walk(item):
        ancestors.append(item.tag)
        for child in item: walk(child)
        ancestors.pop()
        features.end(ancestors, item)
    walk(table)


def _range_sheet(address):
    """The sheet of a cell range address such as Sheet1.A1:Sheet1.B3 or $'My sheet'.A1, or None."""
    match = re.match(r"\$?(?:'((?:[^']|'')*)'|([^.' ]+))\.", address or "")
    if match is None: return None
    return match[1].replace("''", "'") if match[1] is not None else match[2]


class OdsWorkbookFeatures:
    """Workbook-wide features of content.xml, read from elements in WORKBOOK_TAGS as they end, plus package parts."""
    def __init__(self):
        self.counts = {}
        # Sheet name -> auto-filtered database ranges, for at most LARGE_SHEETS names a sheet could have; ranges whose
        # sheet cannot be named, or beyond those names, are counted in `stray` and reported for the workbook.
        self.filters, self.stray = {}, 0
        self.tables = []   # (name, style) of each sheet, at most LARGE_SHEETS
        self.table_bytes = 0

    def add(self, feature, count=1):
        if count > 0: self.counts[feature] = self.counts.get(feature, 0) + count

    def table(self, item):
        """Record one table:table; return whether it is a sheet. An external-reference cache table is not: it is one
        external reference, and the caller keeps its own table:table-source away from end()."""
        from .ods import external_cache_table
        if external_cache_table(item.get(q(T, "name"))):
            self.add("external_references")
            return False
        require(len(self.tables) < LARGE_SHEETS, "LIMIT", f"Provide 1-{LARGE_SHEETS} sheets")
        name, style = item.get(q(T, "name"), ""), item.get(q(T, "style-name"))
        self.table_bytes += len(name)+len(style or "")
        require(self.table_bytes <= TABLE_STYLE_BYTES, "LIMIT", f"ODS sheet names and styles exceed {TABLE_STYLE_BYTES//(1024*1024)} MiB")
        self.tables.append((name, style))
        return True

    def end(self, item):
        tag = item.tag
        if tag in NAMED: self.add("defined_names")
        elif tag == DATABASE_RANGE:
            if item.get(q(T, "display-filter-buttons")) == "true" or item.find(FILTER) is not None:
                sheet = _range_sheet(item.get(q(T, "target-range-address")))
                if sheet in self.filters: self.filters[sheet] += 1
                elif sheet is not None and len(sheet) <= MAX_SHEET_NAME and len(self.filters) < LARGE_SHEETS: self.filters[sheet] = 1
                else: self.stray += 1
        elif tag in (q(T, "dde-link"), q(T, "table-source")): self.add("external_references")
        elif tag == q(O, "spreadsheet"):
            if item.get(q(T, "structure-protected")) == "true": self.add("workbook_protection")
        elif tag == q(T, "iteration"):
            if item.get(q(T, "status")) == "enable": self.counts["calculation_settings"] = 1
        elif tag == q(T, "calculation-settings"):
            if item.get(q(T, "precision-as-shown")) == "true": self.counts["calculation_settings"] = 1
        elif tag == q(T, "changed-region"): self.add("tracked_changes")
        elif tag == q(T, "label-range"): self.add("label_ranges")
        elif tag == q(T, "consolidation"): self.add("data_consolidation")
        elif tag == q(T, "data-pilot-table"): self.add("pivot_tables")

    def sheet_extra(self, sheet):
        """The (feature, count) pairs reported with a sheet's own features: its auto-filtered ranges."""
        count = self.filters.get(sheet, 0)
        return (("auto_filter", count),) if count else ()

    def report(self, report, layout, package_names, chart_objects=(), *, import_geometry=False):
        """`chart_objects` are the object parts the chart reading read as charts (ChartParts.objects): such an object
        is a chart, reported with the charts, not an embedded object left out."""
        charts = {part.rsplit("/", 1)[0] for part in chart_objects}
        hidden = [name for name, style in self.tables if style in layout.hidden_tables]
        if not import_geometry:
            self.add("hidden_sheets", len(hidden))
        self.add("embedded_objects", len({m[1] for m in (OBJECT_DIRECTORY.match(n) for n in package_names) if m} - charts))
        if any(MACRO_DIRECTORY.match(name) for name in package_names): self.add("macros")
        for feature in WORKBOOK_FEATURES:
            if import_geometry and feature == "defined_names": continue
            if feature in self.counts:
                report.add(WORKBOOK_FEATURE, "omitted", feature, count=self.counts[feature],
                           places=[(name, None) for name in hidden] if feature == "hidden_sheets" else None)
        if not import_geometry:
            names = {name for name, _ in self.tables}
            # A filtered range whose sheet cannot be named is reported for the workbook.
            stray = self.stray+sum(count for sheet, count in self.filters.items() if sheet not in names)
            if stray: report.add(SHEET_FEATURE, "omitted", "auto_filter", count=stray)


def scan_content(root, features):
    """Feed a parsed content.xml to `features`, as the streaming survey does."""
    counted = set()   # the sources of cache tables, each already counted with its table
    for table in root.findall(f'{q(O, "body")}/{q(O, "spreadsheet")}/{TABLE}'):
        if not features.table(table): counted.update(id(item) for item in table.iter(TABLE_SOURCE))
    for item in root.iter():
        if item.tag in WORKBOOK_TAGS and id(item) not in counted: features.end(item)


def read_panes(archive, read):
    """(pane modes, readable) from settings.xml, parsed by `read(archive, name)`. settings.xml holds only view
    state, so a part that cannot be read never rejects the package: pane detection is skipped and reported."""
    from .engine import EngineError
    if "settings.xml" not in archive.namelist(): return {}, True
    try: return pane_modes(read(archive, "settings.xml")), True
    except EngineError as error:
        if error.body["code"] == "LIMIT" and "Expanded" in error.body["message"]: raise
        return {}, False


def read_view_settings(archive, read):
    """(pane_details, tab_colors, readable) from settings.xml, parsed by `read(archive, name)`.

    pane_details maps sheet name -> ("frozen_panes", frozen_rows, frozen_cols) or ("split_panes", 0, 0).
    tab_colors maps sheet name -> "#RRGGBB" when LibreOffice wrote a numeric TabColor config-item.
    """
    from .engine import EngineError
    if "settings.xml" not in archive.namelist(): return {}, {}, True
    try:
        settings = read(archive, "settings.xml")
        return pane_details(settings), settings_tab_colors(settings), True
    except EngineError as error:
        if error.body["code"] == "LIMIT" and "Expanded" in error.body["message"]: raise
        return {}, {}, False


def report_unreadable_settings(report, readable):
    if not readable: report.add(WORKBOOK_FEATURE, "omitted", "view_settings_unreadable")


def _parse_nonneg_int(text):
    if text is None: return 0
    return int(text) if re.fullmatch(r"[0-9]{1,7}", text) else 0


def pane_details(settings):
    """Sheet name -> ('frozen_panes', frozen_rows, frozen_cols) or ('split_panes', 0, 0) from settings.xml."""
    details = {}
    if settings is None: return details
    for tables in settings.iter(q(CONFIG, "config-item-map-named")):
        if tables.get(q(CONFIG, "name")) != "Tables": continue
        for entry in tables.findall(q(CONFIG, "config-item-map-entry")):
            values = {item.get(q(CONFIG, "name")): (item.text or "").strip() for item in entry.findall(q(CONFIG, "config-item"))}
            h_mode, v_mode = values.get("HorizontalSplitMode"), values.get("VerticalSplitMode")
            name = entry.get(q(CONFIG, "name"), "")
            if "2" in (h_mode, v_mode):
                cols = _parse_nonneg_int(values.get("HorizontalSplitPosition")) if h_mode == "2" else 0
                rows = _parse_nonneg_int(values.get("VerticalSplitPosition")) if v_mode == "2" else 0
                details[name] = ("frozen_panes", rows, cols)
            elif "1" in (h_mode, v_mode):
                details[name] = ("split_panes", 0, 0)
    return details


def settings_tab_colors(settings):
    """Sheet name -> uppercase '#RRGGBB' from LibreOffice's TabColor config-item in settings.xml."""
    colors = {}
    if settings is None: return colors
    for tables in settings.iter(q(CONFIG, "config-item-map-named")):
        if tables.get(q(CONFIG, "name")) != "Tables": continue
        for entry in tables.findall(q(CONFIG, "config-item-map-entry")):
            name = entry.get(q(CONFIG, "name"), "")
            for item in entry.findall(q(CONFIG, "config-item")):
                if item.get(q(CONFIG, "name")) != "TabColor": continue
                text = (item.text or "").strip()
                if re.fullmatch(r"[0-9]{1,10}", text):
                    val = int(text)
                    if 0 <= val <= 0xFFFFFF:
                        colors[name] = f"#{val:06X}"
    return colors


def pane_modes(settings):
    """Sheet name -> "frozen_panes" or "split_panes", from a parsed settings.xml (None when absent)."""
    return {name: info[0] for name, info in pane_details(settings).items()}
