# SPDX-License-Identifier: GPL-3.0-only
"""Whole-workbook ODS reading and writing as streams: no sheet or row of unbounded size is held in memory.

The tree reader in ods stays capped at 10,000 cells. This reader applies the package and XML safety rules of
xlsx_stream (whose open_package, read_part, ByteBudget, progress counters and LARGE_* limits it shares), converts every
cell with the same ods.convert_ods_cell, and hands prepared cells to a sink in batches of at most 1,000. It reads
content.xml twice: a first pass collects the sheet names (which formula conversion needs for every sheet) and the
style definitions wherever they appear, so cells convert exactly as the tree reader converts them; the second pass
converts the cells. Within the tree reader's limits both produce the same sheets, cells and report entries.

The writer is the mirror of the bounded whole-workbook ODS export: every cell goes through the same
ods.export_ods_cell and every style through the same ods.OdsStyleTable. Automatic styles precede the body in
content.xml but are only known once every cell has been written, so the body is written to a scratch file first and
content.xml is then assembled, header, automatic styles and the copied body, while it is streamed into the archive.
"""
import hashlib
import os
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from typing import BinaryIO, Callable

from . import xlsx_stream
from .conversion_report import ConversionReport
from .engine import EngineError, encoded, require
from .formula import address
from .interchange import fold_name, mode, spreadsheet_export_scope, validate_sheet_names, workbook_report, xml
from .ods import (CACHE_CATEGORY, CACHE_DETAIL, CALCEXT_NS, F, M, MIME, N, O, OF, STYLE_DEFINITION_TAGS, T, WORKBOOK_IMPORT_LINE, X, Y, MatrixRanges, MatrixWriter, OdsCellContext, external_cache_table,
                  OdsStyles, OdsStyleTable, convert_ods_cell, export_lines as ods_export_lines, export_ods_cell, native_to_ods, package_parts, q,
                  repeat, uses_modern_function)
from .ods_features import (DRAW, DRAW_PREFIX, SVG, XLINK, SHEET_TAGS, TABLE_SOURCE, WORKBOOK_TAGS, LayoutStyles, OdsSheetFeatures, OdsWorkbookFeatures,
                           _repeats, mapped_styles, read_view_settings, report_unreadable_settings)
from .temporal import export_temporal_style

MAX_ROW, MAX_COL = 1_048_576, 16_384
MAX_STYLE_DEFINITIONS = 65_536  # cell styles, data styles and font faces kept for conversion
STYLE_BYTES = 16*1024*1024  # text of the style and layout-style definitions kept, measured as in xlsx_stream._deferred_copy
STYLE_OVERHEAD = 64  # bytes charged per kept element besides its text
REPEATED_ROW_BYTES = 16*1024*1024  # stored input held to repeat one row, measured likewise
ELEMENTS_PER_CHECKPOINT = 10_000

DOCUMENT, BODY, SPREADSHEET, TABLE = q(O, "document-content"), q(O, "body"), q(O, "spreadsheet"), q(T, "table")
COLUMN, ROW, CELL, COVERED = q(T, "table-column"), q(T, "table-row"), q(T, "table-cell"), q(T, "covered-table-cell")
COL_GROUPS = frozenset((q(T, "table-column-group"), q(T, "table-header-columns"), q(T, "table-columns")))
ROW_GROUPS = frozenset((q(T, "table-row-group"), q(T, "table-header-rows"), q(T, "table-rows")))
NAMED_RANGE, NAMED_EXPR, DATABASE_RANGE = q(T, "named-range"), q(T, "named-expression"), q(T, "database-range")
RECORDS = STYLE_DEFINITION_TAGS | {q(CALCEXT_NS,"conditional-format"),q(T,"content-validation"), CELL, COVERED, NAMED_RANGE, NAMED_EXPR, DATABASE_RANGE}
SHEET_PATH = [DOCUMENT, BODY, SPREADSHEET, TABLE]
MANIFEST, ENCRYPTION = "META-INF/manifest.xml", q(M, "encryption-data")


def scope_lines(request) -> list[str]:
    """The fixed report lines of a whole-workbook ODS import; the conversion report's lines follow them."""
    return workbook_report()+[WORKBOOK_IMPORT_LINE]


def _check_package(archive, budget):
    """The ODS package rules: a mimetype entry holding exactly the spreadsheet type; no encrypted entries in the manifest.
    OpenDocument asks for that entry first and uncompressed, but LibreOffice reads and has written packages with it
    elsewhere or deflated, so its place and compression are not checked; its declared size is, before it is read."""
    try: item = archive.getinfo("mimetype")
    except KeyError as error: raise EngineError("INVALID_SPREADSHEET", "Package is not an ODS spreadsheet: it has no mimetype entry") from error
    require(item.file_size == len(MIME), "INVALID_SPREADSHEET", "Package is not an ODS spreadsheet")
    budget.charge(item.file_size)
    try: mimetype = archive.read("mimetype")
    except (zipfile.BadZipFile, OSError, EOFError) as error: raise EngineError("INVALID_SPREADSHEET", "Invalid ODS mimetype entry") from error
    require(mimetype == MIME.encode(), "INVALID_SPREADSHEET", "Package is not an ODS spreadsheet")
    names = archive.namelist()
    if MANIFEST in names:
        manifest = xlsx_stream._read_whole(archive, MANIFEST, budget)
        require(not any(item.tag == ENCRYPTION for item in manifest.iter()), "INVALID_SPREADSHEET",
                "Encrypted ODS packages are not supported")
    require("content.xml" in names, "INVALID_SPREADSHEET", "Invalid or missing XML part: content.xml")


def _size(item):
    """The UTF-8 size of an element's tags, attributes and text, plus STYLE_OVERHEAD per element."""
    utf8 = xlsx_stream._utf8
    return sum(STYLE_OVERHEAD+utf8(e.tag)+utf8(e.text)+utf8(e.tail)+sum(utf8(k)+utf8(v) for k, v in e.attrib.items()) for e in item.iter())


class _StyleCollector:
    """OdsStyles and LayoutStyles fed one definition at a time, within MAX_STYLE_DEFINITIONS (cell and data styles and
    font faces), ods_features.MAX_LAYOUT_STYLES (column, row and table styles) and STYLE_BYTES (both)."""
    def __init__(self):
        self.styles = OdsStyles([])
        self.layout = LayoutStyles()
        self.bytes = 0

    def add(self, item):
        kept = self.styles.add(item)
        if not (self.layout.add(item) or kept): return
        self.bytes += _size(item)
        require(self.styles.definitions() <= MAX_STYLE_DEFINITIONS, "LIMIT",
                f"ODS styles exceed {MAX_STYLE_DEFINITIONS:,} definitions")
        require(self.bytes <= STYLE_BYTES, "LIMIT", f"ODS style definitions exceed {STYLE_BYTES//(1024*1024)} MiB")


def _survey(archive, budget, checkpoint):
    """First pass over content.xml: the sheet names in order, every style definition (styles.xml first), the column,
    row and table styles, and the workbook-wide features."""
    collector, workbook = _StyleCollector(), OdsWorkbookFeatures()
    layout = collector.layout
    if "styles.xml" in archive.namelist():
        root = xlsx_stream._read_whole(archive, "styles.xml", budget, max_elements=1_000_000)
        for item in root.iter():
            if item.tag in STYLE_DEFINITION_TAGS: collector.add(item)
    names, tags, elements, cache = [], [], 0, False
    raw_named = []
    raw_db_ranges = []
    extra_named = 0
    extra_filtered_db = 0
    extra_named_db = 0
    current_table_pos = None
    from .sheet_tables import MAX_FILTER_CRITERIA
    filter_tag, cond_tag = q(T, "filter"), q(T, "filter-condition")
    and_tag, or_tag = q(T, "filter-and"), q(T, "filter-or")
    from .ods_validations import Definitions
    definitions = Definitions()
    for event, item in xlsx_stream.read_part(archive, "content.xml", budget, record_tags=RECORDS):
        if event == "start":
            if not tags: require(item.tag == DOCUMENT, "INVALID_SPREADSHEET", "Invalid ODS content")
            tags.append(item.tag)
            if item.tag == TABLE and tags == SHEET_PATH:
                # Bounded by the sheet limit (and the names' length) before the name is kept.
                cache = not workbook.table(item)
                if not cache:
                    names.append(item.get(q(T, "name"), ""))
                    current_table_pos = len(names) - 1
            elements += 1
            if elements % ELEMENTS_PER_CHECKPOINT == 0: checkpoint(0, "Reading styles and sheets")
            continue
        tags.pop()
        definitions.add(item)
        # Wherever it appears, as the tree reader collects them.
        if item.tag in STYLE_DEFINITION_TAGS: collector.add(item)
        elif item.tag == TABLE and tags == SHEET_PATH[:3]:
            cache = False
            current_table_pos = None
        else:
            if item.tag in (NAMED_RANGE, NAMED_EXPR) and not cache:
                if len(raw_named) < 4096:
                    raw_named.append((current_table_pos, ET.Element(item.tag, dict(item.attrib))))
                else:
                    extra_named += 1
            elif item.tag == DATABASE_RANGE:
                if len(raw_db_ranges) < 1024:
                    shallow = ET.Element(item.tag, dict(item.attrib))
                    flt = item.find(filter_tag)
                    if flt is not None:
                        s_flt = ET.SubElement(shallow, filter_tag, dict(flt.attrib))
                        kept = 0
                        limit = MAX_FILTER_CRITERIA + 1
                        for child in flt:
                            if kept >= limit:
                                break
                            if child.tag == cond_tag:
                                ET.SubElement(s_flt, cond_tag, dict(child.attrib))
                                kept += 1
                            elif child.tag in (and_tag, or_tag):
                                grp = ET.SubElement(s_flt, child.tag, dict(child.attrib))
                                for sub in child:
                                    if kept >= limit:
                                        break
                                    if sub.tag == cond_tag:
                                        ET.SubElement(grp, cond_tag, dict(sub.attrib))
                                        kept += 1
                                    else:
                                        ET.SubElement(grp, sub.tag)
                                        kept += 1
                    raw_db_ranges.append(shallow)
                else:
                    has_flt = item.get(q(T, "display-filter-buttons")) == "true" or item.find(filter_tag) is not None
                    tname = (item.get(q(T, "name")) or "").strip()
                    if has_flt:
                        extra_filtered_db += 1
                    elif tname and not tname.startswith("__Anonymous_Sheet_DB__"):
                        extra_named_db += 1
            # A cache table's own source was counted with the table.
            if item.tag in WORKBOOK_TAGS and not (cache and item.tag == TABLE_SOURCE): workbook.end(item)
    return names, collector.styles, layout, workbook, definitions, raw_named, raw_db_ranges, extra_named, extra_filtered_db, extra_named_db


class _SheetReader:
    """Converts the cells of one sheet as the tree reader does, emitting them to the sink in row-major order."""
    def __init__(self, sink, context, progress, geom_collector=None, header_cols_by_row=None, *, rules, sheet_pos=0, wb_att_state=None):
        self.rules = rules
        self.sink, self.context, self.progress, self.geom_collector = sink, context, progress, geom_collector
        self.header_cols_by_row = header_cols_by_row or {}
        self.header_cells = {}
        self.sheet_pos = sheet_pos
        self.has_att_sink = hasattr(sink, "put_attachment")
        self.wb_att_state = wb_att_state if wb_att_state is not None else [0, 0]
        self.sheet_att_count = 0
        self.att_over_cap = 0
        self.had_rich_in_comment = False
        self.batch = []
        self.row = 1

    def flush(self):
        if self.batch: self.sink.cells(self.batch[:]); self.batch.clear()

    def emit(self, edit):
        self.progress.cell()
        self.batch.append(edit)
        if len(self.batch) == xlsx_stream.BATCH: self.flush()
        self.progress.step(self.flush, "Reading cells")

    def _att_capacity_exhausted(self):
        from . import attachments as att_mod
        return (
            self.sheet_att_count >= att_mod.MAX_ATTACHMENTS_PER_SHEET
            or self.wb_att_state[0] >= att_mod.MAX_ATTACHMENTS_PER_WORKBOOK
            or self.wb_att_state[1] >= att_mod.MAX_ATTACHMENTS_TOTAL_BYTES
        )

    def _emit_attachments(self, r, c_start, c_cnt, serialized_items):
        if not self.has_att_sink:
            return True
        from . import attachments as att_mod
        total_items = c_cnt * len(serialized_items)
        if self._att_capacity_exhausted():
            self.att_over_cap += total_items
            return False
        emitted = 0
        for offset in range(c_cnt):
            cc = c_start + offset
            for akind, pjson, pbytes in serialized_items:
                if (
                    self.sheet_att_count >= att_mod.MAX_ATTACHMENTS_PER_SHEET
                    or self.wb_att_state[0] >= att_mod.MAX_ATTACHMENTS_PER_WORKBOOK
                    or self.wb_att_state[1] + pbytes > att_mod.MAX_ATTACHMENTS_TOTAL_BYTES
                ):
                    self.att_over_cap += total_items - emitted
                    return False
                self.sink.put_attachment(self.sheet_pos, r, cc, akind, pjson)
                self.sheet_att_count += 1
                self.wb_att_state[0] += 1
                self.wb_att_state[1] += pbytes
                emitted += 1
        return True

    def start_row(self, element):
        self.repeats = repeat(element, "number-rows-repeated", MAX_ROW)
        self.col, self.stored, self.before = 1, 0, self.progress.cells
        # The stored cells of a repeated row, as (first column, column count, edit) runs, and the input they hold.
        self.template, self.template_bytes = [], 0
        self.att_template = []
        if self.geom_collector is not None:
            self.geom_collector.row(self.row, self.repeats, element.get(q(T, "style-name")), element.get(q(T, "visibility")),
                                    element.get(q(T, "default-cell-style-name")))

    def cell(self, element):
        count = repeat(element, "number-columns-repeated", MAX_COL)
        col, self.col = self.col, self.col+count
        self.rules.span(element, self.row, col, self.repeats, count)
        self.conditional.span(element,self.row,col,self.repeats,count)
        if self.geom_collector is not None and element.tag == CELL:
            rs = _repeats(element, "number-rows-spanned")
            cs = _repeats(element, "number-columns-spanned")
            if rs > 1 or cs > 1:
                self.geom_collector.merge_repeated(self.row, col, self.repeats, count, rs, cs)
        has_annotation = element.tag == CELL and element.find(q(O, "annotation")) is not None
        meaningful = (element.get(q(O, "value-type")) is not None or element.get(q(T, "formula")) is not None
                      or element.get(q(T, "style-name")) is not None or element.find(q(X, "p")) is not None)
        if element.tag != CELL or (not meaningful and not has_annotation): return
        # Only a cell that may be stored must lie on the grid; empty runs past its edge store nothing.
        require(self.row+self.repeats-1 <= MAX_ROW, "LIMIT", "ODS rows exceed the native grid")
        require(col+count-1 <= MAX_COL, "LIMIT", "ODS columns exceed the native grid")
        context = self.context
        edit = None
        if meaningful:
            context.row, context.col, context.count = self.row, col, self.repeats*count
            context.repeats = self.repeats
            edit = convert_ods_cell(element, context=context)
            if edit is not None and not (edit["kind"] == "auto" and edit["source"] == "" and not edit["style"]):
                # Checked before any copy is made: a repeat is never materialised past the limit.
                require(self.before+self.repeats*(self.stored+count) <= xlsx_stream.LARGE_CELLS, "LIMIT",
                        f"Repeated ODS cells exceed {xlsx_stream.LARGE_CELLS:,} stored cells")
                self.stored += count
                if self.repeats > 1:
                    self.template.append((col, count, edit))
                    self.template_bytes += xlsx_stream.DEFERRED_OVERHEAD+xlsx_stream._utf8(edit["source"])
                    require(self.template_bytes <= REPEATED_ROW_BYTES, "LIMIT",
                            f"A repeated ODS row holds more than {REPEATED_ROW_BYTES//(1024*1024)} MiB of cell input")
                for offset in range(count): self.emit({**edit, "col": col+offset})
                if self.header_cols_by_row:
                    from .sheet_tables import MAX_COLUMN_NAME_CHARS
                    src_text = str(edit.get("source", ""))
                    if len(src_text) <= MAX_COLUMN_NAME_CHARS:
                        c_end = col + count - 1
                        for hr, spans in self.header_cols_by_row.items():
                            if self.row <= hr < self.row + self.repeats:
                                for c1, c2 in spans:
                                    lo = max(col, c1)
                                    hi = min(c_end, c2)
                                    if lo <= hi:
                                        for c_idx in range(lo, hi + 1):
                                            self.header_cells[(hr, c_idx)] = src_text
        from .ods_attachments import extract_ods_cell_attachments
        is_text = bool(edit is not None and edit["kind"] == "text")
        cell_atts, rich_cm = extract_ods_cell_attachments(
            element, context.styles,
            plain_text=edit["source"] if is_text else None,
            is_text_cell=is_text,
            report=context.report, sheet=context.sheet, cell_addr=address(self.row, col), count=self.repeats * count,
        )
        if rich_cm:
            self.had_rich_in_comment = True
        if cell_atts:
            ser = [
                (ak, pjson, len(pjson.encode("utf-8")))
                for ak in ("comment", "hyperlink", "rich_text")
                if ak in cell_atts
                for pjson in (encoded(cell_atts[ak]),)
            ]
            self._emit_attachments(self.row, col, count, ser)
            if self.repeats > 1:
                self.template_bytes += xlsx_stream.DEFERRED_OVERHEAD + sum(pb for _, _, pb in ser)
                require(self.template_bytes <= REPEATED_ROW_BYTES, "LIMIT",
                        f"A repeated ODS row holds more than {REPEATED_ROW_BYTES//(1024*1024)} MiB of cell input")
                self.att_template.append((col, count, ser))

    def end_row(self):
        for offset in range(1, self.repeats if self.template else 1):
            for col, count, edit in self.template:
                for column in range(col, col+count): self.emit({**edit, "row": self.row+offset, "col": column})
        if self.att_template and self.repeats > 1:
            total_per_row = sum(c_cnt * len(ser) for _, c_cnt, ser in self.att_template)
            exhausted = False
            for offset in range(1, self.repeats):
                if self._att_capacity_exhausted():
                    self.att_over_cap += (self.repeats - offset) * total_per_row
                    break
                rr = self.row + offset
                for idx, (col, count, ser) in enumerate(self.att_template):
                    if not self._emit_attachments(rr, col, count, ser):
                        rem_in_row = sum(c_cnt * len(s) for _, c_cnt, s in self.att_template[idx + 1:])
                        self.att_over_cap += rem_in_row + (self.repeats - offset - 1) * total_per_row
                        exhausted = True
                        break
                if exhausted:
                    break
        self.row += self.repeats


def _read_sheets(archive, names, styles, base, sink, progress, conversions, survey):
    """Second pass over content.xml: convert every sheet's cells into the sink and report each sheet's features; hand
    the sink every sheet's charts after the last sheet. Chart objects are read against their own allowance."""
    from .geometry_interchange import MergeBudget, OdsSheetGeometryCollector, resolve_workbook_visibilities
    from .import_charts import ChartParts, Collector
    from .ods_charts import FRAME, GROUP, OBJECT, SheetFrames, sizes_declared
    from .ods_tables import populate_ods_table_headers
    from .xlsx_tables import visible_names_for_sheet
    layout, workbook, definitions, panes_detail, settings_colors, defined_names, tables_by_pos, af_by_pos, table_map, omitted_af_by_pos, omitted_tbl_by_pos = survey
    mapped = mapped_styles(styles.styles)
    raw_states = ["hidden" if style in layout.hidden_tables else "visible" for _, style in workbook.tables]
    visibilities = resolve_workbook_visibilities(names, raw_states, conversions)
    merge_budget = MergeBudget()
    tags, stack, elements = [], [], 0
    sheet = reader = features = frames = geom_collector = None
    sheet_tables_list = []
    row_depth = None
    index = 0
    wb_att_state = [0, 0]
    charts = Collector()
    chart_parts = ChartParts(collector=charts, sheet_names=names, checkpoint=lambda: progress.checkpoint(progress.cells, "Reading charts"))
    budget = xlsx_stream.ByteBudget(xlsx_stream.LARGE_EXPANDED)  # the same bytes the first pass already bounded
    for event, item in xlsx_stream.read_part(archive, "content.xml", budget, record_tags=RECORDS):
        if event == "start":
            tags.append(item.tag)
            stack.append(item)
            elements += 1
            if elements % ELEMENTS_PER_CHECKPOINT == 0:
                if reader is not None: reader.flush()
                progress.checkpoint(progress.cells, "Reading cells")
            if item.tag == TABLE and tags == SHEET_PATH and not external_cache_table(item.get(q(T, "name"))):
                require(index < len(names), "INVALID_SPREADSHEET", "ODS content changed between reads")
                pos = index
                name = names[pos]; index += 1
                progress.checkpoint(progress.cells, "Reading sheet "+name)
                sheet = styles.report = ConversionReport()
                vis_names = visible_names_for_sheet(defined_names, pos)
                context = OdsCellContext(report=sheet, sheet=name, styles=styles, defined_names=vis_names, sheet_tables=table_map, **base)
                if context.mode != "values" and hasattr(sink, "sheet_geometry"):
                    context.matrices = MatrixRanges(merge_budget)
                sink.sheet(name)
                table_style = item.get(q(T, "style-name"))
                tab_color = layout.tab_colors.get(table_style) or settings_colors.get(name)
                tab_color_state = "resolved" if tab_color is not None else ("invalid" if table_style in layout.invalid_tab_colors else None)
                geom_collector = OdsSheetGeometryCollector(name, layout, panes_detail.get(name), sheet,
                                                           merge_budget=merge_budget, visibility=visibilities[pos], tab_color=tab_color, cell_styles=styles)
                sheet_tables_list = [dict(t) for t in tables_by_pos.get(pos, ())]
                header_cols = {}
                for _t in sheet_tables_list:
                    if _t.get("header_row", True):
                        header_cols.setdefault(_t["r1"], []).append((_t["c1"], _t["c2"]))
                from .ods_validations import OdsRules
                reader = _SheetReader(sink, context, progress, geom_collector, header_cols_by_row=header_cols,
                                      rules=OdsRules(definitions, name, sheet, merge_budget),
                                      sheet_pos=pos, wb_att_state=wb_att_state)
                from .ods_conditional import Reader
                reader.conditional = Reader(styles,name,sheet,merge_budget)
                frames = SheetFrames(archive, pos, name, chart_parts, sheet)
                pane_mode = panes_detail[name][0] if name in panes_detail else None
                features = OdsSheetFeatures(layout, mapped, pane_mode, frames.charts,
                                            import_geometry=True, tab_color_state=tab_color_state, import_attachments=True)
            elif (item.tag == COLUMN and geom_collector is not None and row_depth is None and len(tags) >= 5 and tags[:4] == SHEET_PATH
                  and all(tag in COL_GROUPS for tag in tags[4:-1])):
                geom_collector.column(item.get(q(T, "style-name")), item.get(q(T, "visibility")), _repeats(item, "number-columns-repeated"),
                                      item.get(q(T, "default-cell-style-name")))
            elif (item.tag == ROW and reader is not None and row_depth is None and len(tags) >= 5 and tags[:4] == SHEET_PATH
                  and all(tag in ROW_GROUPS for tag in tags[4:-1])):
                row_depth = len(tags)
                reader.start_row(item)
            continue
        tags.pop()
        stack.pop()
        if reader is not None and item.tag==q(CALCEXT_NS,"conditional-format"):
            reader.conditional.group(item)
        if item.tag == OBJECT and frames is not None and stack and stack[-1].tag == FRAME:
            # Read at the frame's first object: a frame outside a cell record no longer holds it once the frame ends.
            frame = stack[-1]
            if next(child for child in frame if child.tag == OBJECT) is item:
                in_cell = row_depth is not None and len(tags) > row_depth and tags[row_depth] in (CELL, COVERED)
                frames.frame(frame, (reader.row, reader.col) if in_cell else None, GROUP in tags[3:])
        if features is not None and (item.tag in SHEET_TAGS or item.tag.startswith(DRAW_PREFIX)) and len(tags) >= 3:
            features.end(tags[3:], item)
        if row_depth is not None:
            if len(tags) == row_depth and item.tag in (CELL, COVERED): reader.cell(item)
            elif len(tags) == row_depth-1:
                reader.end_row(); row_depth = None
        elif item.tag == TABLE and tags == SHEET_PATH[:3] and reader is not None:
            reader.flush()
            pos = index - 1
            if reader.had_rich_in_comment:
                sheet.add("sheet.comment", "approximated", "rich_text_in_comments", sheet=name)
            if reader.att_over_cap:
                sheet.add("sheet.attachment", "omitted", "Attachments exceed workbook/sheet limit", sheet=name, count=reader.att_over_cap)
            extra_feats = []
            if omitted_af_by_pos.get(pos): extra_feats.append(("auto_filter", omitted_af_by_pos[pos]))
            if omitted_tbl_by_pos.get(pos): extra_feats.append(("excel_tables", omitted_tbl_by_pos[pos]))
            geom = geom_collector.finish()
            if context.matrices is not None:
                context.matrices.finish(geom)
            reader.rules.finish(geom)
            reader.conditional.finish(geom,features)
            features.report(sheet, name, extra_feats)
            if sheet_tables_list:
                populate_ods_table_headers(sheet_tables_list, reader.header_cells)
                geom["sheet_tables"] = sheet_tables_list
            if pos in af_by_pos:
                geom["auto_filter"] = af_by_pos[pos]
            if hasattr(sink, "sheet_geometry"):
                sink.sheet_geometry(pos, geom)
            for draft in frames.finish(sizes_declared(features)):
                charts.add(draft, names, sheet)
            conversions.merge(sheet)
            reader = features = frames = geom_collector = None
            sheet_tables_list = []
    require(index == len(names), "INVALID_SPREADSHEET", "ODS content changed between reads")
    workbook.report(conversions, layout, archive.namelist(), chart_parts.objects, import_geometry=True)  # after the charts: they are not embedded objects
    sink.charts(charts.records)
    if defined_names and hasattr(sink, "put_defined_names"):
        sink.put_defined_names(defined_names)


def read_workbook(path: Path | BinaryIO, request: dict, sink, checkpoint: Callable[[int, str], None]) -> ConversionReport:
    """Read every sheet of the ODS package at `path` (or in an open binary file) into `sink` at original coordinates;
    return the report. `sink` is an xlsx_stream.Sink; ODS has no shared strings, so its string store is unused.

    Within the tree reader's limits, the sheets, cells and report entries agree with ods.ods_preview at workbook scope.
    Beyond them: up to LARGE_SHEETS sheets and LARGE_CELLS stored cells, and runs of empty rows or cells may extend past
    the native grid (a trailing empty row repeated 1,048,576 times costs nothing); a cell holding content or a style must
    lie on the grid with all its repeats (LIMIT)."""
    selected_mode = mode(request)
    policy = request.get("timezone_policy", "reject")
    require(policy in ("reject", "utc"), "INVALID_ARGUMENT", "Choose reject or utc timestamp policy")
    require(request.get("date_mode", "native") == "native", "INVALID_ARGUMENT", "ODS import supports only date_mode='native'")
    require(request.get("row", 1) == 1 and request.get("col", 1) == 1, "INVALID_ARGUMENT", "Whole-workbook import uses original coordinates")
    budget = xlsx_stream.ByteBudget(xlsx_stream.LARGE_EXPANDED)
    with xlsx_stream.open_package(path) as archive:
        checkpoint(0, "Reading workbook")
        _check_package(archive, budget)
        names, styles, layout, workbook, definitions, raw_named, raw_db_ranges, extra_named, extra_filtered_db, extra_named_db = _survey(archive, budget, checkpoint)
        names = validate_sheet_names(names, xlsx_stream.LARGE_SHEETS)
        panes_detail, settings_colors, readable = read_view_settings(archive, lambda archive, name: xlsx_stream._read_whole(archive, name, budget))
        progress = xlsx_stream._Progress(checkpoint)
        conversions = ConversionReport()
        report_unreadable_settings(conversions, readable)
        from .ods_tables import parse_ods_database_ranges, parse_ods_named_item
        from .conversion_report import SHEET_FEATURE, WORKBOOK_FEATURE
        sheet_lookup = {fold_name(n): i for i, n in enumerate(names)}
        defined_names, seen_names, omitted_names = [], set(), extra_named
        for scope_pos, el in raw_named:
            rec = parse_ods_named_item(el, scope_pos, sheet_lookup, seen_names, len(defined_names))
            if rec is not None: defined_names.append(rec)
            else: omitted_names += 1
        if omitted_names:
            conversions.add(WORKBOOK_FEATURE, "omitted", "defined_names", count=omitted_names)
        if extra_filtered_db:
            conversions.add(SHEET_FEATURE, "omitted", "auto_filter", count=extra_filtered_db)
        if extra_named_db:
            conversions.add(SHEET_FEATURE, "omitted", "excel_tables", count=extra_named_db)
        tables_by_pos, af_by_pos, omitted_af_by_pos, omitted_tbl_by_pos = parse_ods_database_ranges(
            raw_db_ranges, names, defined_names, conversions,
        )
        table_map = {fold_name(t["name"]): {**t, "sheet": names[pos]} for pos, tbls in tables_by_pos.items() for t in tbls}
        base = {"mode": selected_mode, "sheet_names": names, "timezone_policy": policy}
        _read_sheets(
            archive, names, styles, base, sink, progress, conversions,
            (layout, workbook, definitions, panes_detail, settings_colors, defined_names, tables_by_pos, af_by_pos, table_map, omitted_af_by_pos, omitted_tbl_by_pos),
        )
        return conversions


# --- Writing ---------------------------------------------------------------------------------------------------

FORMULA_LINE = ("Supported formulas use named sheet references in OpenFormula. Cell formulas carry no cached results "
                "and must recalculate when opened. Moving a formula between sheets can change its meaning.")
_ROOT = (f'<office:document-content xmlns:office="{O}" xmlns:style="{Y}" xmlns:text="{X}" xmlns:table="{T}" '
         f'xmlns:fo="{F}" xmlns:number="{N}" xmlns:of="{OF}" xmlns:calcext="{CALCEXT_NS}" office:version="1.3">')
# The chart frames carry prefixed names without declarations; a document with charts declares their namespaces.
_CHART_ROOT = _ROOT[:-len(' office:version="1.3">')]+f' xmlns:draw="{DRAW}" xmlns:svg="{SVG}" xmlns:xlink="{XLINK}" office:version="1.3">'
_WRAPPER = q(O, "wrapper")
_WRAPPER_END = "</office:wrapper>"


def export_lines(native: dict, modern_functions: bool, formulas: int, unevaluated_formulas: int, charts: int = 0,
                 left_out: int = 0) -> list[str]:
    """The fixed report lines of a whole-workbook streamed ODS export, with its chart line for `charts` written and
    `left_out` left out; the conversion report's lines follow them.
    Only describe formula recalculation when a cell formula was written."""
    from .export_charts import lines as chart_lines
    head = spreadsheet_export_scope(True, "formulas", FORMULA_LINE if formulas else "No cell formulas were written.")
    if unevaluated_formulas: head.append(xlsx_stream.FORMULA_DISPLAY_LINE)
    return ods_export_lines(head, native, modern_functions, chart_lines(charts, left_out), include_names=False)


def _markup(element):
    """`element` serialized exactly as it is inside a whole ElementTree document, without namespace declarations."""
    wrapper = ET.Element(_WRAPPER)
    wrapper.append(element)
    text = ET.tostring(wrapper, encoding="unicode")
    return text[text.index(">")+1:-len(_WRAPPER_END)]


class _Output:
    """Buffered UTF-8 text written to a binary file, every byte charged to the expanded budget."""
    def __init__(self, file, expanded):
        self.file, self.expanded = file, expanded
        self.pending, self.size = [], 0

    def emit(self, text):
        self.pending.append(text)
        self.size += len(text)
        if self.size >= xlsx_stream.EXPORT_FLUSH: self.flush()

    def flush(self):
        if not self.pending: return
        data = "".join(self.pending).encode("utf-8")
        self.pending.clear(); self.size = 0
        self.expanded.charge(len(data))
        self.file.write(data)


def _write_table(out, name, cells, context, progress, frames=(), geom=None, *, visible_names=None, table_map=None, sheet_named_el=None):
    """One table:table, cell by cell, laid out exactly as ods.ods_export lays it out.

    `frames` are the (anchor row, anchor col, draw:frame) of the sheet's charts (ods_charts.package): each is written
    inside its anchor cell, and an anchor without a stored cell gets an empty cell at exactly its row and column, so no
    stored cell moves. Only the anchors are held; the cells are still read as a stream."""
    from .geometry_interchange import OdsMergeTracker, OdsRowMetaHelper, ods_column_elements, ods_row_attrs
    geom = geom or {}
    props = geom.get("properties") or {}
    pres = geom.get("presentation") or {}
    layout_styles = context["layout_styles"]
    t_style = layout_styles.table_style(props.get("visibility", "visible"), props.get("tab_color"))
    table_attrs = {q(T, "name"): name}
    if t_style: table_attrs[q(T, "style-name")] = t_style
    opening = _markup(ET.Element(TABLE, table_attrs))
    col_elements = ods_column_elements(layout_styles, pres, sheet_styles=geom.get("sheet_styles"), cell_styles=context["styles"], report=context["report"])
    from .styles import SheetStylesIndex
    row_meta = OdsRowMetaHelper(pres, geom.get("sheet_styles"))
    style_idx = SheetStylesIndex(geom.get("sheet_styles"))
    merge_tracker = OdsMergeTracker(geom.get("merges"))

    placed = {}
    for row, col, frame in frames: placed.setdefault(row, {}).setdefault(col, []).append(frame)
    placed_rows = sorted(placed)
    placed_idx = 0

    table_opened = False
    previous_row = 0

    def open_table():
        nonlocal table_opened
        if not table_opened:
            out.emit(opening[:-len(" />")] + ">")
            for col_el in col_elements:
                out.emit(_markup(col_el))
            table_opened = True

    layout = context["layouts"][name]
    def emit_cells(start, end=None):
        for el in layout.gap(start, end):
            out.emit(_markup(el))

    def emit_gap(start_r, end_r):
        if end_r < start_r: return
        open_table()
        def attrs(h, hidden, count, style):
            return ods_row_attrs(layout_styles, h, hidden, count, row_style=style, cell_styles=context["styles"], report=context["report"])
        for el in layout.gaps(start_r, end_r, row_meta, attrs):
            out.emit(_markup(el))

    def emit_row_open(row):
        layout.select(row)
        open_table()
        h_px, hid, r_st = row_meta.at(row)
        tag = _markup(ET.Element(ROW, ods_row_attrs(layout_styles, h_px, hid, row_style=r_st, cell_styles=context["styles"], report=context["report"])))
        out.emit(tag[:-len(" />")] + ">")

    def emit_special_row(row):
        """Emit a row that has chart frames and/or merges, with no stored cells."""
        nonlocal previous_row
        emit_gap(previous_row + 1, row - 1)
        emit_row_open(row)
        previous_row = row
        anchors, covered = merge_tracker.row_events(row)
        row_placed = placed.get(row, {})
        def _in_cov(c): return any(cs <= c <= ce for cs, ce in covered)
        cols = sorted(c for c in (row_placed.keys() | anchors.keys()) if not _in_cov(c))
        ci = vi = 0; prev_col = 0
        while ci < len(cols) or vi < len(covered):
            nc = cols[ci] if ci < len(cols) else None
            nv = covered[vi][0] if vi < len(covered) else None
            if nc is not None and (nv is None or nc < nv):
                col = nc; ci += 1
                emit_cells(prev_col+1, col-1)
                prev_col = col
                el = ET.Element(CELL)
                if col in anchors:
                    rs, cs = anchors[col]
                    if cs > 1: el.set(q(T, "number-columns-spanned"), str(cs))
                    if rs > 1: el.set(q(T, "number-rows-spanned"), str(rs))
                el.extend(row_placed.get(col, ()))
                out.emit(_markup(layout.stamp(el, col)))
            else:
                cs, ce = covered[vi]; vi += 1
                emit_cells(prev_col+1, cs-1)
                for cov_el in layout.covered(cs, ce, row_placed):
                    out.emit(_markup(cov_el))
                prev_col = ce
        emit_cells(prev_col+1)
        out.emit("</table:table-row>")

    def flush_special_rows_before(limit_row):
        nonlocal placed_idx
        while True:
            while placed_idx < len(placed_rows) and placed_rows[placed_idx] <= previous_row:
                placed_idx += 1
            np = placed_rows[placed_idx] if placed_idx < len(placed_rows) else None
            nm = merge_tracker.next_row(previous_row)
            cand = np if nm is None else (nm if np is None else min(np, nm))
            if cand is None or (limit_row is not None and cand >= limit_row):
                break
            emit_special_row(cand)

    # Row-level streaming state for rows that have stored cells.
    open_row = None
    prev_col = 0
    row_anchors = {}
    row_covered = []
    row_placed = {}
    special_cols = []
    sc_idx = cov_idx = 0

    def _emit_row_specials_before(limit_col):
        nonlocal prev_col, sc_idx, cov_idx
        while True:
            ns = special_cols[sc_idx] if sc_idx < len(special_cols) else None
            nv = row_covered[cov_idx][0] if cov_idx < len(row_covered) else None
            if ns is not None and (nv is None or ns < nv):
                if limit_col is not None and ns >= limit_col: break
                sc_idx += 1
                emit_cells(prev_col+1, ns-1)
                prev_col = ns
                el = ET.Element(CELL)
                if ns in row_anchors:
                    rs, cs = row_anchors[ns]
                    if cs > 1: el.set(q(T, "number-columns-spanned"), str(cs))
                    if rs > 1: el.set(q(T, "number-rows-spanned"), str(rs))
                el.extend(row_placed.get(ns, ()))
                out.emit(_markup(layout.stamp(el, ns)))
            elif nv is not None:
                if limit_col is not None and nv >= limit_col: break
                cs, ce = row_covered[cov_idx]; cov_idx += 1
                emit_cells(prev_col+1, cs-1)
                for cov_el in layout.covered(cs, ce, row_placed):
                    out.emit(_markup(cov_el))
                prev_col = ce
            else:
                break

    def close_open_row():
        nonlocal open_row
        if open_row is None: return
        _emit_row_specials_before(None)
        emit_cells(prev_col+1)
        out.emit("</table:table-row>")
        open_row = None

    for cell in cells:
        eff_fmt = style_idx.effective(cell["row"], cell["col"], cell.get("style", {}))[0].get("format", "general") if style_idx else None
        cell = export_temporal_style(cell, effective_format=eff_fmt)
        row, col = cell["row"], cell["col"]
        if row != open_row:
            close_open_row()
            flush_special_rows_before(row)
            emit_gap(previous_row + 1, row - 1)
            emit_row_open(row)
            open_row = previous_row = row
            prev_col = 0
            row_anchors, row_covered = merge_tracker.row_events(row)
            row_placed = placed.get(row, {})
            special_cols = sorted(c for c in (row_placed.keys() | row_anchors.keys())
                                  if not any(cs <= c <= ce for cs, ce in row_covered))
            sc_idx = cov_idx = 0
        # Advance covered/anchor/frame events preceding `col`.
        _emit_row_specials_before(col)
        # Skip stored cells covered by a merge (ODF requires <table:covered-table-cell/> there).
        if any(cs <= col <= ce for cs, ce in row_covered):
            continue
        is_blank_carrier = cell.get("kind") == "blank" and not cell.get("style")
        if not is_blank_carrier:
            progress.cell(name)
        if sc_idx < len(special_cols) and special_cols[sc_idx] == col:
            sc_idx += 1
        raw_style = cell.get("style", {})
        if is_blank_carrier:
            sname = None
        elif style_idx:
            r_def = style_idx.row_style(row)
            c_def = style_idx.col_style(col)
            if not raw_style and not (r_def and c_def):
                sname = None if (r_def or c_def) else context["styles"].name({}, report=context["report"])
            else:
                eff, _ = style_idx.effective(row, col, raw_style)
                sname = context["styles"].name(eff, report=context["report"])
        else:
            sname = context["styles"].name(raw_style, report=context["report"])
        element, _ = export_ods_cell(cell, sname, sheet=name, mode="formulas",
                                     report=context["report"], whole=True, names=context["names"], caches=False,
                                     defined_names=visible_names, sheet_tables=table_map,
                                     text_styles=context["text_styles"], flags=context["flags"])
        context["matrices"].stamp(element, cell)
        # Count actual formula attributes, including verbatim unmaintained
        # sources. Only translated formulas participate in display analysis.
        written_formula = q(T, "formula") in element.attrib
        if written_formula:
            context["formulas"] += 1
        if written_formula and cell["kind"] == "formula":
            context["modern"] = context["modern"] or uses_modern_function(cell["source"])
            where = {"sheet": name, "cell": address(row, col)}
            context["report"].add(CACHE_CATEGORY, "approximated", CACHE_DETAIL, **where)
            if cell.get("style", {}).get("format", "general") == "general":
                context["report"].add(xlsx_stream.FORMULA_DISPLAY_CATEGORY, "approximated", xlsx_stream.FORMULA_DISPLAY_DETAIL, **where)
                context["unevaluated"] += 1
        if col in row_anchors:
            rs, cs = row_anchors[col]
            if cs > 1: element.set(q(T, "number-columns-spanned"), str(cs))
            if rs > 1: element.set(q(T, "number-rows-spanned"), str(rs))
        element.extend(row_placed.get(col, ()))
        emit_cells(prev_col+1, col-1)
        prev_col = col
        out.emit(_markup(layout.stamp(element, col)))

    close_open_row()
    flush_special_rows_before(None)
    end = max(row_meta.max_row, layout.max_row)
    if end > previous_row:
        emit_gap(previous_row + 1, end)
    if col_elements and not table_opened:
        open_table()
    if sheet_named_el is not None:
        open_table()
        out.emit(_markup(sheet_named_el))
    from .ods_conditional import elements
    cf = elements(geom or {},context["styles"],name,context["names"],context["report"],visible_names,table_map)
    if len(cf):
        open_table()
        out.emit(_markup(cf))
    out.emit("</table:table>" if table_opened else opening)


def write_workbook(path: Path, sheets, report: ConversionReport, checkpoint: Callable[[int, str], None], *,
                   scratch: Callable[[], Path] | None = None, charts=()) -> dict:
    """Write a whole workbook as an ODS package at `path`, formulas without cached values, cell by cell.

    `sheets` yields (sheet name, iterator of cells) as Workbook.stream_workbook does; only the pairs are taken up
    front, and each sheet's cells are read as they are written. Each cell is written by ods.export_ods_cell and each
    style named by ods.OdsStyleTable, exactly as the bounded whole-workbook export writes them, except that a formula
    carries no cached value (itemized in `report` as CACHE_CATEGORY, approximated) and an unformatted formula takes no
    calendar display (xlsx_stream.FORMULA_DISPLAY_CATEGORY, approximated). The body of content.xml is written to the
    file `scratch()` returns (an empty private file the caller owns and removes; by default a temporary file this call
    removes), then copied into the package after the automatic styles. More than LARGE_CELLS cells, LARGE_SHEETS sheets,
    LARGE_EXPANDED uncompressed bytes or 1,024 distinct styles is LIMIT. On any failure the partial file is removed and
    the scratch file emptied.

    `charts` are the export drafts of the charts to write (export_charts.workbook_drafts). Each is built by
    ods_charts.chart_document after a checkpoint, before any table is written, and packaged as the bounded export
    packages its charts, so both write the same chart objects; each frame is written in its anchor cell. A chart that
    cannot be built is reported (export_charts.build) and left out; if packaging the built charts fails, every
    one is reported and left out (export_charts.package). Chart objects count against LARGE_EXPANDED with
    every other part.

    Returns {"bytes", "sha256", "sheets", "cells", "formulas", "modern_functions", "unevaluated_formulas", "charts"}."""
    path = Path(path)
    body = None
    owned = scratch is None
    try:
        from .fixed_arrays import stream_ranges
        fixed_by_name = stream_ranges(sheets)
        geometries = getattr(sheets, "geometries", None)
        export_cat = getattr(sheets, "export_catalog", None) or {}
        sheet_tables_map = export_cat.get("sheet_tables") or {}
        auto_filters_map = export_cat.get("auto_filters") or {}
        sheets = list(sheets)
        require(len(sheets) <= xlsx_stream.LARGE_SHEETS, "LIMIT", f"Whole-workbook export exceeds {xlsx_stream.LARGE_SHEETS} sheets")
        names = validate_sheet_names([name for name, _ in sheets], xlsx_stream.LARGE_SHEETS)
        from .name_export import export_names
        defined_names = export_names(export_cat.get("defined_names"), names, report, "ods")
        if geometries is None:
            geometries = [{} for _ in names]
        from .geometry_interchange import OdsLayoutStyles, ods_settings_element
        from .ods_attachments import DC, OdsTextStyleTable
        from .ods_tables import ods_database_ranges_element, ods_named_expressions_element
        table_admission_map = {fold_name(t["name"]): {**t, "sheet": sname} for sname, tbls in sheet_tables_map.items() for t in tbls}
        wb_defined_set = {fold_name(d["name"]) for d in defined_names if d.get("scope_sheet") is None}
        scoped_defined_map = {}
        for d in defined_names:
            sc = d.get("scope_sheet")
            if sc is not None:
                scoped_defined_map.setdefault(fold_name(sc), set()).add(fold_name(d["name"]))
        automatic = ET.Element(q(O, "automatic-styles"))
        context = {"styles": OdsStyleTable(automatic), "layout_styles": OdsLayoutStyles(automatic),
                   "text_styles": OdsTextStyleTable(automatic), "flags": {"xlink": False, "dc": False},
                   "report": report, "names": names, "modern": False, "formulas": 0, "unevaluated": 0}
        expanded, progress = xlsx_stream._Expanded("ODS"), xlsx_stream._WriteProgress(checkpoint)
        from .export_charts import build, package as package_charts
        from .ods_charts import chart_document, package as chart_package
        built = build(charts, chart_document, report, step=lambda: checkpoint(progress.cells, "Writing charts"))
        (objects, entries, frames), built = package_charts(built, chart_package, ([], [], {}), report)
        if owned:
            descriptor, name = tempfile.mkstemp(prefix="ods-body-", suffix=".part")
            os.close(descriptor)
            body = Path(name)
        else:
            body = Path(scratch())
        flags = os.O_WRONLY|os.O_TRUNC|getattr(os, "O_NOFOLLOW", 0)|getattr(os, "O_BINARY", 0)
        with open(os.open(body, flags), "wb") as file:
            out = _Output(file, expanded)
            out.emit("<office:body><office:spreadsheet>")
            from .ods_validations import definitions
            defs, context["layouts"] = definitions(names, geometries, report,
                lambda name: wb_defined_set | scoped_defined_map.get(fold_name(name), set()), table_admission_map)
            if len(defs):
                out.emit(_markup(defs))
            for (name, cells), geom in zip(sheets, geometries):
                context["matrices"] = MatrixWriter(fixed_by_name.get(name, ()))
                checkpoint(progress.cells, "Writing sheet "+name)
                vis_names = wb_defined_set | scoped_defined_map.get(fold_name(name), set())
                sh_ne = ods_named_expressions_element(
                    defined_names, names, scope_sheet=name,
                    convert_formula=lambda f, vn=vis_names, sn=name: native_to_ods(
                        f, sheet_names=names, defined_names=vn, sheet_tables=table_admission_map, current_sheet=sn, report=report),
                )
                _write_table(out, name, cells, context, progress, frames.get(name, ()), geom,
                             visible_names=vis_names, table_map=table_admission_map, sheet_named_el=sh_ne)
                context["matrices"].finish()
            wb_ne = ods_named_expressions_element(
                defined_names, names, scope_sheet=None,
                convert_formula=lambda f: native_to_ods(
                    f, sheet_names=names, defined_names=wb_defined_set, sheet_tables=table_admission_map, report=report),
            )
            if wb_ne is not None: out.emit(_markup(wb_ne))
            db_el = ods_database_ranges_element(sheet_tables_map, auto_filters_map, names, report)
            if db_el is not None: out.emit(_markup(db_el))
            out.emit("</office:spreadsheet></office:body></office:document-content>")
            out.flush()
        checkpoint(progress.cells, "Writing workbook")
        root_tag = _CHART_ROOT if (frames or context["styles"].has_gradients) else _ROOT
        suffix = ' office:version="1.3">'
        extra_ns = ""
        if context["flags"]["xlink"] and "xmlns:xlink=" not in root_tag:
            extra_ns += f' xmlns:xlink="{XLINK}"'
        if context["flags"]["dc"] and "xmlns:dc=" not in root_tag:
            extra_ns += f' xmlns:dc="{DC}"'
        if extra_ns:
            root_tag = root_tag[:-len(suffix)] + extra_ns + suffix
        common_styles = context["styles"].common_styles()
        head = xlsx_stream._DECLARATION+(root_tag+_markup(automatic)).encode("utf-8")
        expanded.charge(len(head))
        extra_parts = list(objects); extra_manifest = list(entries)
        settings_el = ods_settings_element(names, geometries)
        if settings_el is not None:
            extra_parts.append(("settings.xml", settings_el))
            extra_manifest.append(("settings.xml", "text/xml"))
        flags = os.O_WRONLY|os.O_CREAT|os.O_TRUNC|getattr(os, "O_NOFOLLOW", 0)|getattr(os, "O_BINARY", 0)
        with open(os.open(path, flags, 0o600), "wb") as output:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("mimetype", MIME, compress_type=zipfile.ZIP_STORED)
                with archive.open("content.xml", "w") as part, open(body, "rb") as source:
                    part.write(head)
                    while chunk := source.read(1024*1024):
                        part.write(chunk)
                        checkpoint(progress.cells, "Writing workbook")
                for part_name, root in package_parts(extra_parts, extra_manifest, common_styles=common_styles):
                    data = xml(root)
                    expanded.charge(len(data))
                    archive.writestr(part_name, data)
        digest, size = hashlib.sha256(), 0
        with open(path, "rb") as written:
            while chunk := written.read(1024*1024):
                digest.update(chunk); size += len(chunk)
                checkpoint(progress.cells, "Checking export")
        return {"bytes": size, "sha256": digest.hexdigest(), "sheets": len(names), "cells": progress.cells,
                "formulas": context["formulas"], "modern_functions": context["modern"], "unevaluated_formulas": context["unevaluated"],
                "charts": len(built)}
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        if body is not None:
            if owned: body.unlink(missing_ok=True)
            else:
                try: os.truncate(body, 0)
                except OSError: pass
