# SPDX-License-Identifier: GPL-3.0-only
"""Whole-workbook XLSX reading and writing as streams: no sheet or shared-string table is held in memory.

The tree reader in interchange parses each part whole and stays capped at 10,000 cells. This reader
applies the same package and XML safety rules, converts every cell with the same convert_xlsx_cell, and
hands prepared cells to a sink in bounded batches. Within the tree reader's limits both produce the same
sheets, cells and report entries.

The writer is the mirror of the bounded whole-workbook formulas export: every cell is written exactly as
interchange.export_cell writes it, straight to the archive as it is read.

The package and XML streaming pieces (open_package, read_part, ByteBudget, the progress counters and the LARGE_*
limits) are format-neutral; ods_stream uses them from here, so one patch of a limit here governs both formats.
"""
import hashlib
import os
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from math import isfinite
from pathlib import Path
from typing import BinaryIO, Callable, Iterator, Protocol

from .conversion_report import ConversionReport
from .engine import EngineError, encoded, require
from .xlsx_arrays import ArrayWriter, SpillCaches, dynamic_indexes
from .interchange import (CellPositions, related_part, normalise_part_names, MAX_EXPANDED, R, S, WHOLE_EXPORT_CACHES, SharedFormulas, XlsxCellContext, convert_xlsx_cell,
                          date_system, export_cell, export_report, mode, namespaces, package_parts, read_xml,
                          shared_strings_path, spreadsheet_export_scope, styles_path, uses_future_prefix, validate_sheet_names, workbook_report,
                          worksheet_path, xlsx_text, xml)
from .formula import FormulaError, address, coordinates
from .temporal import KINDS, export_temporal_style
from .xlsx_features import SheetFeatures, StringFeatures, relationship_summary, sheet_kinds, workbook_features
from .xlsx_styles import StyleTable, XlsxStyles, stylesheet

# Qualified on November 11, 2026 on the reference Mac (docs/design/evidence/excel-fidelity-1-capacity.json): 1,000,000 cells
# imported, reopened and exported through the SDK within 300 s per phase and under the 256-MiB service memory target.
# LARGE_PACKAGE is the measured largest qualifying package (31.2 MB) with 1.5x headroom, rounded up to 16 MiB.
LARGE_CELLS = 1_000_000
LARGE_EXPANDED = 256*1024*1024
LARGE_PACKAGE = 48*1024*1024
LARGE_SHEETS = 255
LARGE_PARTS = 4096
DEFERRED_MEMBERS = 10_000  # shared-formula members met before their master, per sheet
DEFERRED_BYTES = 16*1024*1024  # text kept for those members, per sheet
SHARED_GROUPS = 65_536  # shared-formula groups open at once (extent not yet passed), per sheet
SHARED_BYTES = 16*1024*1024  # master source text kept for them, per sheet
BATCH = 1000
CHUNK = 65536
SLICE = 4096  # bytes fed to the parser between bound checks
MAX_DEPTH = 64
# Elements attached to the tree at once: the open ancestors plus one unfinished record. A part within the
# tree reader's 100,000-node bound never reaches it; it stops one huge record from exhausting memory.
MAX_HELD = 100_000
# Raw XML bytes of one record (a <c>, an <si>, or any other element at the record depth), and of the text
# between two consecutive tags anywhere. Together they bound what the parser holds. Measured to within SLICE.
MAX_RECORD_BYTES = 1024*1024

_FORBIDDEN = (b"<!DOCTYPE", b"<!ENTITY")
_OVERLAP = max(len(item) for item in _FORBIDDEN)-1
_ENCODING = re.compile(rb"""\sencoding\s*=\s*(["'])(.*?)\1""", re.S)
_INVALID_XML = "UTF-8 XML without DTDs or entities is required"


class StringStore(Protocol):
    def put(self, index: int, text: str) -> None: ...
    def get(self, index: int) -> str: ...


class Sink(Protocol):
    """Receives one workbook: sheet() opens a sheet, cells() delivers at most 1,000 edits of the open sheet.

    The sink owns duplicate-coordinate detection (it must reject a repeated coordinate in a sheet with
    INVALID_SPREADSHEET) and spools the shared-string table through `strings`."""
    strings: StringStore
    def sheet(self, name: str) -> None: ...
    def cells(self, batch: list[dict]) -> None: ...
    def charts(self, records: list[dict]) -> None:
        """Called once, after the last sheet, with every chart record (see import_charts) the import carries."""


class ByteBudget:
    """Decompressed bytes actually produced, shared by every part read from one package."""
    def __init__(self, limit):
        self.limit = limit
        self.used = 0

    def charge(self, size):
        self.used += size
        require(self.used <= self.limit, "LIMIT", f"Expanded spreadsheet exceeds {self.limit:,} bytes")


def open_package(source: Path | BinaryIO) -> zipfile.ZipFile:
    """Open a package from disk with the entry, encryption and compression checks of interchange.package.

    `source` is a path or an open, seekable binary file; a file is read from its start and stays open
    (and owned by the caller) after the archive closes, so callers can parse exactly the bytes they checked."""
    opened = hasattr(source, "read")
    if not opened: source = Path(source)
    try: size = os.fstat(source.fileno()).st_size if opened else source.stat().st_size
    except OSError as error: raise EngineError("INVALID_SPREADSHEET", "Spreadsheet package cannot be read") from error
    require(size <= LARGE_PACKAGE, "LIMIT", f"Spreadsheet package exceeds {LARGE_PACKAGE//(1024*1024)} MiB")
    try:
        if opened: source.seek(0)
        archive = zipfile.ZipFile(source)
        normalise_part_names(archive)
    except OSError as error:
        raise EngineError("INVALID_SPREADSHEET", "Spreadsheet package cannot be read") from error
    except (ValueError, EOFError, zipfile.BadZipFile) as error:
        raise EngineError("INVALID_SPREADSHEET", "Invalid spreadsheet ZIP data") from error
    try:
        items = archive.infolist()
        require(len(items) <= LARGE_PARTS, "LIMIT", f"Package has more than {LARGE_PARTS:,} entries")
        require(len({i.filename for i in items}) == len(items), "INVALID_SPREADSHEET", "Package has duplicate entries")
        require(sum(i.file_size for i in items) <= LARGE_EXPANDED, "LIMIT",
                f"Expanded spreadsheet exceeds {LARGE_EXPANDED//(1024*1024)} MiB")
        require(all(not i.flag_bits & 1 and i.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for i in items),
                "INVALID_SPREADSHEET", "Encrypted or unsupported package compression")
    except BaseException:
        archive.close()
        raise
    return archive


def _check_declaration(chunk):
    data = chunk[3:] if chunk.startswith(b"\xef\xbb\xbf") else chunk
    if not data.startswith(b"<?xml"): return
    end = data.find(b"?>")
    require(end >= 0, "INVALID_SPREADSHEET", _INVALID_XML)
    match = _ENCODING.search(data, 0, end)
    require(match is None or match[2].lower() in (b"utf-8", b"utf8"), "INVALID_SPREADSHEET", _INVALID_XML)


def read_part(archive, name, budget: ByteBudget, *, record_depth=2, record_tags=None) -> Iterator[tuple[str, ET.Element]]:
    """Yield ("start"|"end", element) events of one part, read in 64-KiB chunks.

    The records are the elements at record_depth (the root is depth 1), or, given record_tags, the outermost
    elements whose tag is in record_tags, at any depth. Once its "end" event has been consumed, an element that
    is not inside a record (a record itself included) is detached from its parent, together with its subtree;
    elements inside a record stay attached until then, so a consumer sees each record complete. Hold a
    reference to keep one.

    A record longer than MAX_RECORD_BYTES of XML, or text longer than that between two tags, rejects the
    part with LIMIT, so the parser never holds more than about that much of one record's text."""
    try:
        with archive.open(name) as stream:
            parser = ET.XMLPullParser(events=("start", "end"))
            state = _PartState(record_depth, record_tags)
            tail = b""; first = True
            while chunk := stream.read(CHUNK):
                budget.charge(len(chunk))
                if first: _check_declaration(chunk); first = False
                window = (tail+chunk).upper()
                require(b"\0" not in chunk and not any(marker in window for marker in _FORBIDDEN),
                        "INVALID_SPREADSHEET", _INVALID_XML)
                tail = window[-_OVERLAP:]
                for offset in range(0, len(chunk), SLICE):
                    piece = chunk[offset:offset+SLICE]
                    parser.feed(piece)
                    state.fed += len(piece)
                    yield from state.events(parser)
                    state.check()
            parser.close()
            yield from state.events(parser)
    except (KeyError, ET.ParseError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as error:
        raise EngineError("INVALID_SPREADSHEET", f"Invalid or missing XML part: {name}") from error


_CELL_RECORDS = {"c": "a cell", "si": "a shared string", "table-cell": "a cell", "covered-table-cell": "a cell"}


class _PartState:
    """Open elements and the byte positions read_part bounds; positions are taken after each fed slice."""
    def __init__(self, record_depth, record_tags=None):
        self.record_depth = record_depth
        self.record_tags = record_tags
        self.stack = []
        self.held = 0
        self.fed = 0           # bytes fed to the parser so far
        self.last_tag = 0      # fed when the latest tag was reported
        self.record = None     # (fed when the open record began, its tag, its depth)

    def check(self):
        if self.record is not None and self.fed-self.record[0] > MAX_RECORD_BYTES:
            local = self.record[1].rsplit("}", 1)[-1]
            raise EngineError("LIMIT", "A single cell or shared string exceeds 1 MiB of XML" if local in _CELL_RECORDS
                              else f"A worksheet record <{local}> exceeds 1 MiB of XML")
        require(self.fed-self.last_tag <= MAX_RECORD_BYTES, "LIMIT", "Text between two XML tags exceeds 1 MiB")

    def events(self, parser):
        stack, tags = self.stack, self.record_tags
        for event, item in parser.read_events():
            self.last_tag = self.fed
            if event == "start":
                stack.append(item)
                self.held += 1
                require(len(stack) <= MAX_DEPTH, "LIMIT", "XML nesting exceeds 64 levels")
                if self.held > MAX_HELD:
                    local = self.record[1].rsplit("}", 1)[-1] if self.record else ""
                    where = _CELL_RECORDS.get(local, "another worksheet block")
                    raise EngineError("LIMIT", f"XML structure exceeds the supported bounds: {where} holds too many elements")
                start_record = len(stack) == self.record_depth if tags is None else item.tag in tags
                if tags is None and self.record_depth == 4:
                    # Keep a single validation subtree, including formulas. The
                    # x14 container itself can be much larger than one record.
                    if item.tag.endswith("}cfRule") and len(stack)==3:
                        start_record = True
                    elif item.tag.endswith("}conditionalFormattings") and len(stack)==4:
                        start_record = False
                    elif item.tag.endswith("}conditionalFormatting") and len(stack)==5:
                        start_record = True
                    elif item.tag.endswith("}dataValidation") and len(stack) in (3, 5):
                        start_record = True
                    elif item.tag.endswith("}dataValidations") and len(stack) == 4:
                        start_record = False
                if self.record is None and start_record:
                    self.record = (self.fed, item.tag, len(stack))
                yield event, item
            else:
                if self.record is not None and len(stack) == self.record[2]: self.record = None
                inside = self.record is not None
                stack.pop()
                yield event, item
                if stack and not inside:
                    stack[-1].remove(item)
                    self.held -= sum(1 for _ in item.iter())


def _admit_whole(archive, name, budget):
    """Charge and pre-check a small part (workbook, relationships, styles) that interchange.read_xml parses whole.

    read_xml does not check the XML declaration, so the streaming path applies read_part's UTF-8 rule here."""
    try:
        size = archive.getinfo(name).file_size
        # zipfile never yields more than the declared size, so this is the most the read can produce.
        require(size <= MAX_EXPANDED, "LIMIT", f"Workbook part exceeds {MAX_EXPANDED//(1024*1024)} MiB: {name}")
        budget.charge(size)
        with archive.open(name) as stream: _check_declaration(stream.read(CHUNK))
    except (KeyError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError) as error:
        raise EngineError("INVALID_SPREADSHEET", f"Invalid or missing XML part: {name}") from error


def _read_whole(archive, name, budget, *, max_elements=100000):
    _admit_whole(archive, name, budget)
    return read_xml(archive, name, max_elements=max_elements)


class _SpooledStrings:
    """The list interface convert_xlsx_cell indexes, backed by the sink's string store."""
    def __init__(self, store, count):
        self.store = store
        self.count = count

    def __len__(self): return self.count

    def __getitem__(self, index): return self.store.get(index)

    def get_entry(self, index):
        if not getattr(self.store, "has_runs", False):
            return self.store.get(index), None
        getter = getattr(self.store, "get_entry", None)
        if getter is not None:
            return getter(index)
        return self.store.get(index), None


class _Progress:
    """Stored cells read so far, and units of work (a cell read, or a deferred cell resolved) between checkpoints."""
    def __init__(self, checkpoint):
        self.checkpoint = checkpoint
        self.cells = 0
        self.work = 0

    def cell(self):
        self.cells += 1
        require(self.cells <= LARGE_CELLS, "LIMIT", f"Whole-workbook import exceeds {LARGE_CELLS:,} stored cells")

    def step(self, flush, phase):
        """Count one unit of work; every 1,000 units, flush pending edits to the sink and checkpoint."""
        self.work += 1
        if self.work % BATCH == 0:
            flush()
            self.checkpoint(self.cells, phase)


DEFERRED_OVERHEAD = 256  # bytes charged per deferred member besides the text it keeps


def _utf8(text):
    return len((text or "").encode("utf-8", "surrogatepass"))


def _deferred_copy(cell):
    """A small detached element with only what convert_xlsx_cell reads from a deferred member, and its size.

    convert_xlsx_cell reads the <c> attributes and the first <f>, <v> and <is>. An inline string is reduced to one
    <t> holding the undecoded text xlsx_text concatenates (phonetic runs excluded), so it converts identically.
    The size is the UTF-8 length of every key, value and text kept, plus DEFERRED_OVERHEAD."""
    main = cell.tag[:-len("c")]
    copy = ET.Element(cell.tag, dict(cell.attrib))
    size = DEFERRED_OVERHEAD+sum(_utf8(k)+_utf8(v) for k, v in cell.attrib.items())
    for local in ("f", "v"):
        child = cell.find(main+local)
        if child is None: continue
        kept = ET.SubElement(copy, child.tag, dict(child.attrib))
        kept.text = child.text
        size += _utf8(child.text)+sum(_utf8(k)+_utf8(v) for k, v in child.attrib.items())
    inline = cell.find(main+"is")
    if inline is not None:
        raw = "".join((child.text or "") if child.tag == main+"t" else (child.findtext(main+"t") or "") if child.tag == main+"r" else ""
                      for child in inline)
        ET.SubElement(ET.SubElement(copy, main+"is"), main+"t").text = raw
        size += _utf8(raw)
    return copy, size


def _read_shared_strings(archive, path, budget, ns, store, checkpoint, features, *, color_resolver=None, report=None):
    from .xlsx_attachments import parse_xlsx_rich_text
    count = depth = 0
    for event, item in read_part(archive, path, budget, record_depth=2):
        if event == "start":
            depth += 1
            if depth == 1: require(item.tag == f"{{{ns.main}}}sst", "INVALID_SPREADSHEET", "Shared strings part does not match the workbook's namespaces")
            continue
        depth -= 1
        if depth == 1:
            # Like the tree reader, every child of <sst> takes an index.
            require(count < LARGE_CELLS, "LIMIT", f"Shared strings exceed {LARGE_CELLS:,} entries")
            plain, rt = parse_xlsx_rich_text(item, ns, color_resolver, report=report)
            try:
                store.put(count, plain, runs=rt)
            except TypeError:
                store.put(count, plain)
            features.string(item)
            count += 1
            if count % BATCH == 0: checkpoint(0, "Reading shared strings")
    return count


def _read_sheet(archive, path, budget, context, sink, progress, features, geom_collector=None, af_collector=None, hl_collector=None, rules=None, conditional=None):
    """Convert one worksheet's cells into the sink; every other element ending is passed to `features` and `geom_collector`."""
    from .geometry_interchange import feed_xlsx_end
    ns = context.ns
    root, sheet_data, row, cell = (f"{{{ns.main}}}{tag}" for tag in ("worksheet", "sheetData", "row", "c"))
    shared = context.shared_formulas
    batch, deferred, tags = [], [], []
    deferred_bytes = 0
    positions = CellPositions()
    col_defaults = []
    cur_row_default = [None]
    col_tag = f"{{{ns.main}}}col"

    def _default_style_for(r_idx, c_idx):
        if cur_row_default[0] is not None:
            return cur_row_default[0]
        for cmin, cmax, cst in reversed(col_defaults):
            if cmin <= c_idx <= cmax:
                return cst
        return None

    context.default_style_lookup = _default_style_for

    def flush():
        if batch: sink.cells(batch[:]); batch.clear()

    def emit(item, *, deferred=False):
        edit = convert_xlsx_cell(item, context=context, deferred=deferred)
        if edit is None: return
        batch.append(edit)
        if len(batch) == BATCH: flush()

    for event, item in read_part(archive, path, budget, record_depth=4):
        if event == "start":
            if not tags: require(item.tag == root, "INVALID_SPREADSHEET", "Invalid worksheet")
            tags.append(item.tag)
            if conditional and len(tags)==2 and item.tag.endswith("}conditionalFormatting"):
                conditional.refs = item.get("sqref")
            if item.tag == row and len(tags) == 3 and tags[1] == sheet_data:
                positions.row(item)
                r_s = item.get("s")
                if context.styles.xfs and item.get("customFormat") in ("1", "true") and r_s is not None and re.fullmatch(r"[0-9]{1,8}", r_s) and int(r_s) < len(context.styles.xfs):
                    rst = context.styles.peek_style(r_s)
                    cur_row_default[0] = rst if (rst and "format" in rst) else None
                else:
                    cur_row_default[0] = None
            continue
        tags.pop()
        depth = len(tags)
        if depth < 2 or tags[1] != sheet_data:
            c_s = item.get("style") if item.tag == col_tag else None
            if context.styles.xfs and c_s is not None and re.fullmatch(r"[0-9]{1,8}", c_s) and int(c_s) < len(context.styles.xfs):
                try:
                    cmin, cmax = int(item.get("min", "0")), int(item.get("max", "0"))
                except ValueError:
                    cmin, cmax = 0, -1
                if 1 <= cmin <= cmax:
                    cst = context.styles.peek_style(c_s)
                    col_defaults.append((cmin, cmax, cst if (cst and "format" in cst) else None))
            features.end(tags, item)
            if geom_collector is not None: feed_xlsx_end(tags, item, ns, geom_collector)
            if af_collector is not None: af_collector.end(tags, item)
            if hl_collector is not None: hl_collector.end(tags, item)
            if rules is not None: rules.end(tags, item)
            if conditional and depth==2 and tags[1].endswith("}conditionalFormatting") and item.tag.endswith("}cfRule"):
                conditional.accept(item,conditional.refs)
            if conditional and depth==4 and tags[-1].endswith("}conditionalFormattings") and item.tag.endswith("}conditionalFormatting"):
                conditional.extension(item)
            continue
        if depth == 2:
            if item.tag == row:
                cur_row_default[0] = None
                features.row(item)
                if geom_collector is not None: geom_collector.row(item)
            continue
        if item.tag != cell or depth != 3 or tags[2] != row: continue
        positions.cell(item)
        features.cell(item)
        progress.cell()
        if shared is not None:
            shared.register(item)
            formula = item.find(f"{{{ns.main}}}f")
            key = None if formula is None or formula.get("t") != "shared" else formula.get("si", "")
            if key is not None and key not in shared.groups and not shared.gone(key):
                # Resolved once the sheet's masters are known; a group still without one rejects the file there.
                # Its group, once registered, is kept to the end of the sheet.
                require(len(deferred) < DEFERRED_MEMBERS, "LIMIT",
                        f"More than {DEFERRED_MEMBERS:,} shared formula members precede their master in one sheet")
                if context.spill_caches is not None:
                    try:
                        context.spill_caches.observe(*coordinates(item.get("r", "")), formula)
                    except FormulaError as error:
                        raise EngineError("INVALID_SPREADSHEET", "Invalid cell reference") from error
                kept, size = _deferred_copy(item)
                deferred_bytes += size
                require(deferred_bytes <= DEFERRED_BYTES, "LIMIT",
                        f"Shared formula members preceding their master hold more than {DEFERRED_BYTES//(1024*1024)} MiB of text in one sheet")
                deferred.append((kept, cur_row_default[0]))
                shared.pinned.add(key)
                progress.step(flush, "Reading cells")
                continue
        emit(item)
        progress.step(flush, "Reading cells")
    for item, saved_row_def in deferred:
        cur_row_default[0] = saved_row_def
        emit(item, deferred=True)
        progress.step(flush, "Resolving shared formulas")
    cur_row_default[0] = None
    flush()


def scope_lines(request) -> list[str]:
    """The fixed report lines of a whole-workbook import; the conversion report's lines follow them."""
    return workbook_report()


def read_workbook(path: Path | BinaryIO, request: dict, sink: Sink, checkpoint: Callable[[int, str], None]) -> ConversionReport:
    """Read every sheet of the package at `path` (or in an open binary file) into `sink` at original coordinates; return the report.

    Within the tree reader's limits, the sheets, cells and report entries agree with interchange.xlsx_preview at
    workbook scope, with one exception: a shared-formula member stored before its master is converted at the
    end of its sheet, so its cell reaches the sink after later cells, and the samples of the report entries it
    contributes (and the order of entries that tie when sorted) can differ from the tree reader's."""
    selected_mode = mode(request)
    policy = request.get("timezone_policy", "reject")
    require(policy in ("reject", "utc"), "INVALID_ARGUMENT", "Choose reject or utc timestamp policy")
    selected_date_mode = request.get("date_mode", "native")
    require(selected_date_mode in ("native", "serial"), "INVALID_ARGUMENT", "Choose native or serial date_mode")
    require(request.get("row", 1) == 1 and request.get("col", 1) == 1, "INVALID_ARGUMENT", "Whole-workbook import uses original coordinates")
    budget = ByteBudget(LARGE_EXPANDED)
    with open_package(path) as archive:
        checkpoint(0, "Reading workbook")
        workbook = _read_whole(archive, "xl/workbook.xml", budget)
        ns = namespaces(workbook)
        every = workbook.findall(f"{{{ns.main}}}sheets/{{{ns.main}}}sheet")
        # A package cannot hold more sheets than parts; only worksheets count toward the sheet limit, checked before
        # their names are kept.
        require(len(every) <= LARGE_PARTS, "LIMIT", f"Workbook declares more than {LARGE_PARTS:,} sheets")
        system = date_system(workbook, ns)
        relationships = _read_whole(archive, "xl/_rels/workbook.xml.rels", budget)
        mapping = {item.get("Id"): item for item in relationships}
        # Chart, dialog and macro sheets are not imported; they are reported with the workbook's features.
        kinds = sheet_kinds(every, mapping, ns)
        require(kinds.count(None) <= LARGE_SHEETS, "LIMIT", f"Provide 1-{LARGE_SHEETS} sheets")
        sheets = [sheet for sheet, kind in zip(every, kinds) if kind is None]
        skipped = [(sheet.get("name", ""), kind) for sheet, kind in zip(every, kinds) if kind is not None]
        names = [s.get("name", "") for s in sheets]
        if names or not skipped: names = validate_sheet_names(names, LARGE_SHEETS)
        style_path = styles_path(archive, relationships, ns)
        if style_path in archive.namelist(): _admit_whole(archive, style_path, budget)
        styles = XlsxStyles(archive, style_path, ConversionReport(), ns, relationships=relationships, budget=budget)
        conversions = ConversionReport()
        metadata_path = related_part(relationships, "sheetMetadata", ns) if selected_mode != "values" else None
        indexes = dynamic_indexes(_read_whole(archive, metadata_path, budget), ns) if metadata_path else None
        shared_path = shared_strings_path(archive, relationships, ns)
        string_features = StringFeatures(ns)
        count = (
            _read_shared_strings(
                archive, shared_path, budget, ns, sink.strings, checkpoint, string_features,
                color_resolver=styles.colors, report=conversions,
            )
            if shared_path else 0
        )
        strings = _SpooledStrings(sink.strings, count)
        workbook_features(conversions, workbook, ns, archive.namelist(), string_features, skipped,
                          import_geometry=True, import_attachments=True)
        from . import attachments as att_mod
        from .xlsx_attachments import (
            XlsxHyperlinkCollector,
            read_sheet_attachment_rels,
            read_sheet_comments,
            read_xlsx_persons,
            resolve_sheet_hyperlinks,
        )
        from .xlsx_features import Relationships
        from .xlsx_tables import (XlsxAutoFilterCollector, parse_xlsx_defined_names,
                                  read_xlsx_workbook_tables, visible_names_for_sheet)
        persons = read_xlsx_persons(archive, relationships, ns, budget)
        ws_index_map = {orig_idx: pos for pos, orig_idx in enumerate(i for i, k in enumerate(kinds) if k is None)}
        defined_names, _ = parse_xlsx_defined_names(workbook, ns, names, ws_index_map, conversions)
        sheet_parts = [worksheet_path(mapping, sheet, ns) for sheet in sheets]
        tables_by_sheet_rid, table_map = read_xlsx_workbook_tables(
            archive, sheet_parts, ns, budget, names, defined_names, conversions,
        )
        from .geometry_interchange import MergeBudget, XlsxSheetGeometryCollector, resolve_workbook_visibilities
        visibilities = resolve_workbook_visibilities(names, [s.get("state", "visible") for s in sheets], conversions)
        colors = styles.colors
        merge_budget = MergeBudget()
        progress = _Progress(checkpoint)
        from .import_charts import ChartParts, Collector
        from .xlsx_charts import worksheet_drafts
        charts = Collector()
        chart_parts = ChartParts(collector=charts, sheet_names=names, checkpoint=lambda: checkpoint(progress.cells, "Reading charts"))
        has_att_sink = hasattr(sink, "put_attachment")
        wb_att_count = 0
        wb_att_bytes = 0
        for position, (sheet, name, part) in enumerate(zip(sheets, names, sheet_parts)):
            checkpoint(progress.cells, "Reading sheet "+name)
            # One report per sheet, merged as the tree reader merges them; styles report into the open sheet.
            sheet_report = styles.report = ConversionReport()
            vis_names = visible_names_for_sheet(defined_names, position)
            sheet_att_count = [0]
            rt_over_cap = [0]

            def _emit_rich_text(r, c, payload):
                nonlocal wb_att_count, wb_att_bytes
                if not has_att_sink:
                    return
                pjson = encoded(payload)
                pbytes = len(pjson.encode("utf-8"))
                if (
                    sheet_att_count[0] >= att_mod.MAX_ATTACHMENTS_PER_SHEET
                    or wb_att_count >= att_mod.MAX_ATTACHMENTS_PER_WORKBOOK
                    or wb_att_bytes + pbytes > att_mod.MAX_ATTACHMENTS_TOTAL_BYTES
                ):
                    rt_over_cap[0] += 1
                    return
                sink.put_attachment(position, r, c, "rich_text", pjson)
                sheet_att_count[0] += 1
                wb_att_count += 1
                wb_att_bytes += pbytes

            context = XlsxCellContext(mode=selected_mode, shared_strings=strings, styles=styles, date_system=system,
                                      sheet_names=names, sheet=name, report=sheet_report,
                                      shared_formulas=SharedFormulas(ns=ns, limit=SHARED_GROUPS, budget=SHARED_BYTES) if selected_mode != "values" else None,
                                      timezone_policy=policy, date_mode=selected_date_mode, ns=ns, seen=None,
                                      defined_names=vis_names, sheet_tables=table_map,
                                      spill_caches=SpillCaches(indexes, merge_budget if hasattr(sink, "sheet_geometry") else None)
                                      if selected_mode != "values" else None,
                                      color_resolver=colors,
                                      on_rich_text=_emit_rich_text)
            features = SheetFeatures(ns, Relationships(), import_geometry=True, import_attachments=True)
            geom_collector = XlsxSheetGeometryCollector(name, colors, sheet_report, merge_budget=merge_budget, visibility=visibilities[position], styles=styles)
            af_collector = XlsxAutoFilterCollector(ns)
            hl_collector = XlsxHyperlinkCollector(ns)
            sink.sheet(name)
            from .xlsx_validations import XlsxRules
            rules = XlsxRules(context, merge_budget)
            from .xlsx_conditional import Reader
            conditional = Reader(context,merge_budget)
            _read_sheet(archive, part, budget, context, sink, progress, features, geom_collector, af_collector, hl_collector, rules, conditional)
            if rt_over_cap[0]:
                sheet_report.add("sheet.rich_text", "omitted", "Rich-text attachments exceed workbook/sheet limit",
                                 sheet=name, count=rt_over_cap[0])
            rel_info = read_sheet_attachment_rels(archive, part, budget, hl_collector.needed_rids)
            features.relationships = Relationships(comments=1 if rel_info.has_comments else 0, unreadable=rel_info.unreadable)
            hl_budget = max(0, min(att_mod.MAX_ATTACHMENTS_PER_SHEET - sheet_att_count[0], att_mod.MAX_ATTACHMENTS_PER_WORKBOOK - wb_att_count))
            hyperlinks_by_coord = resolve_sheet_hyperlinks(
                hl_collector, rel_info.hyperlink_rels, sheet=name, report=sheet_report, max_attachments=hl_budget,
            )
            if has_att_sink:
                hl_over_bytes = 0
                for (r, c), hl_payload in sorted(hyperlinks_by_coord.items()):
                    pjson = encoded(hl_payload)
                    pbytes = len(pjson.encode("utf-8"))
                    if wb_att_bytes + pbytes > att_mod.MAX_ATTACHMENTS_TOTAL_BYTES:
                        hl_over_bytes += 1
                        continue
                    sink.put_attachment(position, r, c, "hyperlink", pjson)
                    sheet_att_count[0] += 1
                    wb_att_count += 1
                    wb_att_bytes += pbytes
                if hl_over_bytes:
                    sheet_report.add("sheet.hyperlink", "omitted", "Hyperlinks exceed workbook attachment byte limit",
                                     sheet=name, count=hl_over_bytes)
            features.hyperlinks_imported = True
            features.rich_text_imported = True
            if rel_info.has_comments:
                cm_budget = max(0, min(att_mod.MAX_ATTACHMENTS_PER_SHEET - sheet_att_count[0], att_mod.MAX_ATTACHMENTS_PER_WORKBOOK - wb_att_count))
                comments_by_coord, comments_ok, unreadable_cm = read_sheet_comments(
                    archive, rel_info, persons, ns, budget, sheet=name, report=sheet_report, max_attachments=cm_budget,
                )
                if has_att_sink:
                    cm_over_bytes = 0
                    for (r, c), cm_payload in sorted(comments_by_coord.items()):
                        pjson = encoded(cm_payload)
                        pbytes = len(pjson.encode("utf-8"))
                        if wb_att_bytes + pbytes > att_mod.MAX_ATTACHMENTS_TOTAL_BYTES:
                            cm_over_bytes += 1
                            continue
                        sink.put_attachment(position, r, c, "comment", pjson)
                        sheet_att_count[0] += 1
                        wb_att_count += 1
                        wb_att_bytes += pbytes
                    if cm_over_bytes:
                        sheet_report.add("sheet.comment", "omitted", "Comments exceed workbook attachment byte limit",
                                         sheet=name, count=cm_over_bytes)
                if comments_ok:
                    features.comments_imported = True
                else:
                    features.relationships.comments = max(1, unreadable_cm)
            features.tab_colour_resolved = geom_collector.tab_color_resolved
            geom = geom_collector.finish()
            if context.spill_caches is not None:
                context.spill_caches.finish(geom)
            af = af_collector.finish(ns, sheet_report, name)
            if af is not None:
                geom["auto_filter"] = af
                features.auto_filter_imported = True
            if features.table_part_rids:
                by_rid = tables_by_sheet_rid.get(position, {})
                imported_tables = []
                seen_tbl_names = set()
                placed_rects = []
                for rid in features.table_part_rids:
                    tbl = by_rid.get(rid)
                    if tbl is None: continue
                    tk = tbl["name"].casefold()
                    rect = (tbl["r1"], tbl["c1"], tbl["r2"], tbl["c2"])
                    if tk in seen_tbl_names or any(not (rect[2] < o[0] or rect[0] > o[2] or rect[3] < o[1] or rect[1] > o[3]) for o in placed_rects):
                        continue
                    seen_tbl_names.add(tk)
                    placed_rects.append(rect)
                    imported_tables.append(tbl)
                if imported_tables:
                    geom["sheet_tables"] = imported_tables
                    features.imported_table_count = len(imported_tables)
            rules.finish(geom)
            conditional.finish(geom,features)
            if hasattr(sink, "sheet_geometry"):
                sink.sheet_geometry(position, geom)
            # Charts are read against their own allowance, never the cells' budget; one that cannot be read is reported.
            # The drawing's features are reported after, since a drawing that held only charts is not one.
            for draft in worksheet_drafts(archive, part, position, name, chart_parts, sheet_report, features):
                charts.add(draft, names, sheet_report)
            features.report(sheet_report, name)
            conversions.merge(sheet_report)
        sink.charts(charts.records)
        if defined_names and hasattr(sink, "put_defined_names"):
            sink.put_defined_names(defined_names)
        return conversions


# --- Writing ---------------------------------------------------------------------------------------------------

EXPORT_FLUSH = 65536  # characters of worksheet XML gathered before a write to the archive
_DECLARATION = b"<?xml version='1.0' encoding='utf-8'?>\n"  # as interchange.xml writes it
FORMULA_DISPLAY_LINE = ("Formula results are not evaluated during a large export, so a formula whose result is a date or time "
                        "takes no calendar display: give such cells a date/time number format, or use the bounded export.")
# Itemizes the cells FORMULA_DISPLAY_LINE is about: formulas without a number format, which the bounded export
# would give a calendar display when their result is temporal.
FORMULA_DISPLAY_CATEGORY = "formula.display_not_evaluated"
FORMULA_DISPLAY_DETAIL = "result not evaluated; a date or time result takes no calendar display"


def export_lines(native: dict, future_functions: bool, unevaluated_formulas: int, charts: int = 0, left_out: int = 0) -> list[str]:
    """The fixed report lines of a whole-workbook streamed export, with its chart line for `charts` written and
    `left_out` left out; the conversion report's lines follow them.
    The formula-display line appears only when an unformatted formula was written."""
    from .export_charts import lines as chart_lines
    head = spreadsheet_export_scope(True, "formulas", WHOLE_EXPORT_CACHES)
    if unevaluated_formulas: head.append(FORMULA_DISPLAY_LINE)
    return export_report(head, native, future_functions, chart_lines(charts, left_out), include_names=False)


class _Expanded:
    """Uncompressed bytes written to the package."""
    def __init__(self, label="XLSX"):
        self.used = 0
        self.label = label

    def charge(self, size):
        self.used += size
        require(self.used <= LARGE_EXPANDED, "LIMIT", f"Expanded {self.label} export exceeds {LARGE_EXPANDED//(1024*1024)} MiB")


def shows_as_stored(cell: dict) -> bool:
    """True for a float number without value_kind: its kind is then not temporal, so export_temporal_style returns it
    unchanged under every number format. Such cells skip that copy."""
    return cell["kind"] == "number" and type(cell.get("value")) is float and "value_kind" not in cell


def plain_number(cell: dict, style: int | None) -> str | None:
    """The text export_cell's element serializes to, for a current plain number with a style index, else None.

    Most cells of a large sheet are these, and nothing in them needs escaping, so no element is built. Anything
    export_cell could write differently, or refuse, is left to it."""
    value = cell.get("value")
    if (style is None or cell["kind"] != "number" or type(value) is not float or not isfinite(value)
            or cell.get("calculation") != "current" or cell.get("value_kind") in KINDS):
        return None
    return f'<c r="{address(cell["row"], cell["col"])}" s="{style}"><v>{value}</v></c>'


def _write_sheet(part, name, cells, context, expanded, progress, drawing=None, geom=None, *,
                 auto_filter=None, table_rids=None, visible_names=None, table_map=None,
                 sheet_index=1, att_writer=None, has_attachments=False, emit_att_part=None):
    """Write one worksheet part cell by cell; only a bounded buffer of XML text is held. `drawing` is the relationship
    id of the sheet's chart drawing, written after the cells as the bounded export writes it."""
    from .geometry_interchange import (xlsx_emit_merge_cells, xlsx_iter_row_meta,
                                       xlsx_row_open_tag, xlsx_sheet_prefix_xml)
    from .xlsx_tables import xlsx_auto_filter_xml, xlsx_table_parts_xml
    geom = geom or {}
    pending, size = [], 0

    def emit(text):
        nonlocal size
        pending.append(text)
        size += len(text)
        if size >= EXPORT_FLUSH: flush()

    def flush():
        nonlocal size
        if not pending: return
        data = "".join(pending).encode("utf-8")
        pending.clear(); size = 0
        expanded.charge(len(data))
        part.write(data)

    expanded.charge(len(_DECLARATION))
    part.write(_DECLARATION)
    emit(f'<worksheet xmlns="{S}" xmlns:r="{R}">' if (drawing or table_rids or has_attachments) else f'<worksheet xmlns="{S}">')
    prefix = xlsx_sheet_prefix_xml(geom, style_table=context["styles"])
    if prefix: emit(prefix)
    from .styles import SheetStylesIndex
    style_idx = SheetStylesIndex(geom.get("sheet_styles"))
    meta_iter = iter(xlsx_iter_row_meta(geom.get("presentation"), geom.get("sheet_styles")))
    next_meta = next(meta_iter, None)
    opened_data = False
    current = None
    empty_meta = 0
    sheet_hyperlinks = []
    sheet_comments = []

    def ensure_data():
        nonlocal opened_data
        if not opened_data:
            emit("<sheetData>")
            opened_data = True

    def emit_empty_meta(meta):
        nonlocal empty_meta
        emit(xlsx_row_open_tag(*meta, style_table=context["styles"], empty=True))
        empty_meta += 1
        if empty_meta % BATCH == 0:
            progress.checkpoint(progress.cells, "Writing sheet " + name)

    for cell in cells:
        if "hyperlink" in cell:
            sheet_hyperlinks.append((cell["row"], cell["col"], cell["hyperlink"]))
        if "comment" in cell:
            sheet_comments.append((cell["row"], cell["col"], cell["comment"]))
        if cell.get("kind") == "blank" and not cell.get("style"):
            continue
        progress.cell(name)
        eff_fmt = style_idx.effective(cell["row"], cell["col"], cell.get("style", {}))[0].get("format", "general") if style_idx else None
        if not shows_as_stored(cell): cell = export_temporal_style(cell, effective_format=eff_fmt)
        r = cell["row"]
        if r != current:
            if current is not None: emit("</row>")
            ensure_data()
            while next_meta is not None and next_meta[0] < r:
                emit_empty_meta(next_meta)
                next_meta = next(meta_iter, None)
            if next_meta is not None and next_meta[0] == r:
                emit(xlsx_row_open_tag(*next_meta, style_table=context["styles"], empty=False))
                next_meta = next(meta_iter, None)
            else:
                emit(f'<row r="{r}">')
            current = r
        if cell["kind"] == "formula":
            if not context["future"]: context["future"] = uses_future_prefix(cell["source"])
            if cell.get("style", {}).get("format", "general") == "general":
                context["report"].add(FORMULA_DISPLAY_CATEGORY, "approximated", FORMULA_DISPLAY_DETAIL,
                                      sheet=name, cell=address(cell["row"], cell["col"]))
                context["unevaluated"] += 1
        raw_style = cell.get("style", {})
        if style_idx:
            r_def = style_idx.row_style(r)
            c_def = style_idx.col_style(cell["col"])
            if not raw_style and not (r_def and c_def):
                cell_s = None if (r_def or c_def) else 0
            else:
                eff, _ = style_idx.effective(r, cell["col"], raw_style)
                cell_s = context["styles"].index(eff)
        else:
            # A StyleTable holds the empty style at index 0 from the start, so it needs no lookup.
            cell_s = 0 if raw_style == {} else context["styles"].index(raw_style)
        text = plain_number(cell, cell_s)
        if text is None:
            element = export_cell(cell, cell_s, sheet=name, mode="formulas",
                                  report=context["report"], whole=True, names=context["names"],
                                  defined_names=visible_names, sheet_tables=table_map, arrays=context["arrays"])
            text = ET.tostring(element, encoding="unicode")
        emit(text)
    if current is not None: emit("</row>")
    while next_meta is not None:
        ensure_data()
        emit_empty_meta(next_meta)
        next_meta = next(meta_iter, None)
    emit("</sheetData>" if opened_data else "<sheetData />")
    if auto_filter is not None: emit(xlsx_auto_filter_xml(auto_filter))
    xlsx_emit_merge_cells(emit, geom.get("merges"))
    hl_el, legacy_rid = (
        att_writer.finish_sheet(sheet_index, sheet_hyperlinks, sheet_comments, emit_part=emit_att_part)
        if att_writer is not None else (None, None)
    )
    from .xlsx_conditional import elements as conditional_elements
    for el in conditional_elements(geom,context["styles"],name,context["report"]):
        emit(ET.tostring(el,encoding="unicode"))
    from .xlsx_validations import elements
    regular, extensions = elements(geom, name, context["report"])
    if regular is not None: emit(ET.tostring(regular, encoding="unicode"))
    if hl_el is not None: emit(ET.tostring(hl_el, encoding="unicode"))
    if drawing: emit(f'<drawing r:id="{drawing}" />')
    if legacy_rid: emit(f'<legacyDrawing r:id="{legacy_rid}" />')
    if table_rids: emit(xlsx_table_parts_xml(table_rids))
    if extensions is not None: emit(ET.tostring(extensions, encoding="unicode"))
    emit("</worksheet>")
    flush()


class _WriteProgress:
    def __init__(self, checkpoint):
        self.checkpoint = checkpoint
        self.cells = 0

    def cell(self, name):
        self.cells += 1
        require(self.cells <= LARGE_CELLS, "LIMIT", f"Whole-workbook export exceeds {LARGE_CELLS:,} stored cells")
        if self.cells % BATCH == 0: self.checkpoint(self.cells, "Writing sheet "+name)


def write_workbook(path: Path, sheets, report: ConversionReport, checkpoint: Callable[[int, str], None], *, charts=()) -> dict:
    """Write a whole workbook as an XLSX package at `path`, formulas without cached values, cell by cell.

    `sheets` yields (sheet name, iterator of cells) as Workbook.stream_workbook does; only the pairs are taken up
    front, and each sheet's cells are read as they are written. Each cell is written as interchange.export_cell
    writes it (plain numbers by plain_number), exactly as the bounded whole-workbook formulas export does, with
    strings inline (no shared-string table).
    Worksheets are written first and the stylesheet last, so style indexes follow first use as in that export.
    Approximations go to `report`. More than LARGE_CELLS cells, LARGE_SHEETS sheets, LARGE_EXPANDED uncompressed
    bytes or 1,024 distinct styles is LIMIT. On any failure the partial file is removed.

    `charts` are the export drafts of the charts to write (export_charts.workbook_drafts). Each is built by
    xlsx_charts.chart_part after a checkpoint, before any sheet is written, and packaged as the bounded export packages
    its charts, so both write the same chart parts; a chart that cannot be built is reported (export_charts.build) and
    left out, and if packaging the built charts fails every one is reported and left out (export_charts.package).
    Chart parts count against LARGE_EXPANDED with every other part.

    Returns {"bytes", "sha256", "sheets", "cells", "future_functions", "unevaluated_formulas", "charts"}: the file's
    size and digest, the counts written, whether any formula uses an _xlfn identifier, how many formulas without a
    number format were written (each itemized in `report` as FORMULA_DISPLAY_CATEGORY, approximated) and how many
    charts were written."""
    path = Path(path)
    try:
        from .fixed_arrays import stream_ranges
        fixed_by_name = stream_ranges(sheets)
        geometries = getattr(sheets, "geometries", None)
        export_cat = getattr(sheets, "export_catalog", None) or {}
        sheet_has_att = getattr(sheets, "sheet_has_attachments", None)
        sheet_tables_map = export_cat.get("sheet_tables") or {}
        auto_filters_map = export_cat.get("auto_filters") or {}
        sheets = list(sheets)
        require(len(sheets) <= LARGE_SHEETS, "LIMIT", f"Whole-workbook export exceeds {LARGE_SHEETS} sheets")
        names = validate_sheet_names([name for name, _ in sheets], LARGE_SHEETS)
        from .name_export import export_names
        defined_names = export_names(export_cat.get("defined_names"), names, report, "xlsx")
        if geometries is None:
            geometries = [{} for _ in names]
        hidden_sheets = [(g.get("properties") or {}).get("visibility") == "hidden" for g in geometries]
        from .interchange import fold_name
        from .xlsx_attachments import XlsxAttachmentsWriter
        from .xlsx_tables import xlsx_package_tables
        table_admission_map = {fold_name(t["name"]): {**t, "sheet": sname} for sname, tbls in sheet_tables_map.items() for t in tbls}
        wb_defined_set = {fold_name(d["name"]) for d in defined_names if d.get("scope_sheet") is None}
        scoped_defined_map = {}
        for d in defined_names:
            sc = d.get("scope_sheet")
            if sc is not None:
                scoped_defined_map.setdefault(fold_name(sc), set()).add(fold_name(d["name"]))
        from . import xlsx_conditional
        context = {"arrays": ArrayWriter(), "styles": StyleTable(report=report), "report": report, "names": names, "future": False, "unevaluated": 0}
        expanded, progress = _Expanded(), _WriteProgress(checkpoint)
        flags = os.O_WRONLY|os.O_CREAT|os.O_TRUNC|getattr(os, "O_NOFOLLOW", 0)|getattr(os, "O_BINARY", 0)
        with open(os.open(path, flags, 0o600), "wb") as output:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                from .export_charts import build, package as package_charts
                from .xlsx_charts import chart_part, package as chart_package
                built = build(charts, chart_part, report, step=lambda: checkpoint(progress.cells, "Writing charts"))
                (chart_parts, drawings, overrides), built = package_charts(
                    built, lambda pairs, notes: chart_package(pairs, names), ([], {}, []), report)
                tables_by_idx = {idx: sheet_tables_map[sname] for idx, sname in enumerate(names, 1) if sheet_tables_map.get(sname)}
                table_parts, table_rids, table_overrides = xlsx_package_tables(tables_by_idx, chart_parts, overrides)
                all_extra = list(chart_parts) + table_parts
                all_overrides = list(overrides) + table_overrides
                att_writer = XlsxAttachmentsWriter(all_extra)
                for index, ((name, cells), geom) in enumerate(zip(sheets, geometries), 1):
                    context["arrays"].begin_sheet(fixed_by_name.get(name, ()))
                    vis_names = wb_defined_set | scoped_defined_map.get(fold_name(name), set())
                    if sheet_has_att is not None:
                        has_att = bool(sheet_has_att[index - 1])
                    elif isinstance(cells, list):
                        has_att = any("hyperlink" in c or "comment" in c for c in cells)
                    else:
                        has_att = True
                    pending_att_parts = []
                    with archive.open(f"xl/worksheets/sheet{index}.xml", "w") as part:
                        checkpoint(progress.cells, "Writing sheet "+name)
                        _write_sheet(
                            part, name, cells, context, expanded, progress, drawings.get(index), geom,
                            auto_filter=auto_filters_map.get(name),
                            table_rids=table_rids.get(index),
                            visible_names=vis_names,
                            table_map=table_admission_map,
                            sheet_index=index,
                            att_writer=att_writer,
                            has_attachments=has_att,
                            emit_att_part=lambda pname, pcontent: pending_att_parts.append((pname, pcontent)),
                        )
                    context["arrays"].finish_sheet()
                    for part_name, part_content in pending_att_parts:
                        data = part_content if isinstance(part_content, bytes) else xml(part_content)
                        expanded.charge(len(data))
                        archive.writestr(part_name, data)
                    pending_att_parts.clear()
                att_parts, att_overrides, wb_rels, default_types = att_writer.finalize()
                all_extra = all_extra + att_parts
                all_overrides = all_overrides + att_overrides
                context["arrays"].append_parts(all_extra, all_overrides, wb_rels, S, R)
                checkpoint(progress.cells, "Writing workbook")
                for part_name, root in package_parts(
                    names, all_extra, all_overrides, hidden_sheets=hidden_sheets, defined_names=defined_names,
                    workbook_rels=wb_rels, default_types=default_types,
                )+[("xl/styles.xml", xlsx_conditional.stylesheet(stylesheet(context["styles"].styles, report=report),context["styles"]))]:
                    data = xml(root)
                    expanded.charge(len(data))
                    archive.writestr(part_name, data)
        digest, size = hashlib.sha256(), 0
        with open(path, "rb") as written:
            while chunk := written.read(1024*1024):
                digest.update(chunk); size += len(chunk)
                checkpoint(progress.cells, "Checking export")
        return {"bytes": size, "sha256": digest.hexdigest(), "sheets": len(names), "cells": progress.cells,
                "future_functions": context["future"], "unevaluated_formulas": context["unevaluated"], "charts": len(built)}
    except BaseException:
        path.unlink(missing_ok=True)
        raise
