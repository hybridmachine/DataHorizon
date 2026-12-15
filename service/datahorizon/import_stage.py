# SPDX-License-Identifier: GPL-3.0-only
"""A prepared whole-workbook import held in a private SQLite file for review and a later atomic apply.

Everything in the file comes from an uploaded package and is data only. The writer is a sink for
xlsx_stream.read_workbook and ods_stream.read_workbook; once finished, the file is read-only and can be opened from any thread or process.
The file is throwaway: it is written with journal_mode=OFF and synchronous=OFF, so a crash mid-write leaves it
unusable and it must be discarded (it is never an input to anything until finish has committed it)."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import quote

from . import import_charts
from .conversion_report import ConversionReport
from .engine import EngineError, TEMPORAL_KINDS, encoded, require, stored_edit
from .xlsx_stream import LARGE_CELLS, LARGE_SHEETS, scope_lines

VERSION = 9  # Fixed array ownership participates in reviewed sheet geometry
SUMMARY_LIMIT = 1024*1024
# fit_summary measures compact JSON; the service's response encoding is not pinned here, so aim for 900 KiB to
# leave about 12% headroom for a more spacious serialisation.
SUMMARY_TARGET = 900*1024
MAX_EXTRA = 64*1024
SAMPLE_SOURCE = 256
SAMPLE_ENTRY_SAMPLES = 10
MAX_STYLES = 65_536
MAX_BATCH_STYLE_KEYS = 256
MAX_ROW, MAX_COL = 1_048_576, 16_384
SCHEMA = """CREATE TABLE meta(singleton INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE sheets(position INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE styles(id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE cells(sheet INTEGER NOT NULL, row INTEGER NOT NULL, col INTEGER NOT NULL, source TEXT NOT NULL,
                   kind TEXT NOT NULL, style_id INTEGER NOT NULL, PRIMARY KEY(sheet, row, col)) WITHOUT ROWID;
CREATE TABLE strings(idx INTEGER PRIMARY KEY, text TEXT NOT NULL, runs TEXT);
CREATE TABLE charts(position INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE sheet_geometry(sheet INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE defined_names(position INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE attachments(sheet INTEGER NOT NULL, row INTEGER NOT NULL, col INTEGER NOT NULL, kind TEXT NOT NULL,
                         payload TEXT NOT NULL, PRIMARY KEY(sheet, row, col, kind)) WITHOUT ROWID;"""
SELECT_CELLS = ("SELECT cells.row, cells.col, cells.source, cells.kind, styles.payload FROM cells "
                "JOIN styles ON styles.id = cells.style_id WHERE cells.sheet = ? ORDER BY cells.row, cells.col")
SELECT_ATTACHMENTS = "SELECT row, col, kind, payload FROM attachments WHERE sheet = ? ORDER BY row, col, kind"
ATTACHMENT_KINDS = ("hyperlink", "comment", "rich_text")
MAX_ATTACHMENT_PAYLOAD_BYTES = 64 * 1024
MAX_ATTACHMENTS_PER_WORKBOOK = 100_000
MAX_ATTACHMENTS_TOTAL_BYTES = 32 * 1024 * 1024


def _batch_style_key(cell):
    """Only explicit inputs have style normalization independent of their source."""
    style = cell.get("style")
    if (type(style) is not dict or "source" not in cell or cell.get("kind", "auto") == "auto"
            or "clear" in cell or "clear_input" in cell or type(cell.get("replace_style", False)) is not bool):
        return None
    # Keep True, 1 and 1.0 distinct. Never key on mutable style object
    # identity or retain nested fills supplied by a streaming reader.
    parts = [cell.get("replace_style", False)]
    for key, value in style.items():
        if type(value) not in (str, bool, int, float):
            return None
        parts.append((key, type(value), value))
    return tuple(parts)


class StageReader:
    """Read access to a stage; the writer inherits it so a finished stage can be inspected in place."""
    db: sqlite3.Connection

    def _meta(self):
        row = self.db.execute("SELECT payload FROM meta WHERE singleton = 1").fetchone()
        if row is None: return None
        meta = json.loads(row[0])
        if not isinstance(meta, dict) or not isinstance(meta.get("summary", {}), dict): raise ValueError("bad meta")
        return meta

    def summary(self):
        meta = self._meta()
        require(meta is not None, "JOB_CONFLICT", "The stage is not finished", 409)
        return meta["summary"]

    def sheets(self):
        return [name for (name,) in self.db.execute("SELECT name FROM sheets ORDER BY position")]

    def count(self):
        return self.db.execute("SELECT count(*) FROM cells").fetchone()[0]

    def sheet_counts(self):
        """Stored cells per sheet, in sheet order."""
        return [total for (total,) in self.db.execute(
            "SELECT count(cells.row) FROM sheets LEFT JOIN cells ON cells.sheet = sheets.position "
            "GROUP BY sheets.position ORDER BY sheets.position")]

    def chart_records(self):
        """The chart records (see import_charts) the import creates, in file order."""
        return [json.loads(payload) for (payload,) in self.db.execute("SELECT payload FROM charts ORDER BY position")]

    def sheet_geometries(self):
        """Per-sheet geometry including ordered conditional formats and fixed array bounds, in sheet order."""
        by_sheet = {pos: json.loads(payload) for pos, payload in self.db.execute("SELECT sheet, payload FROM sheet_geometry")}
        return [by_sheet.get(position, {}) for position in range(len(self.sheets()))]

    def defined_names(self):
        """Defined-name records (workbook & sheet-scoped) staged by the import, in file order."""
        return [json.loads(payload) for (payload,) in self.db.execute("SELECT payload FROM defined_names ORDER BY position")]

    def has_error_cells(self):
        return self.db.execute("SELECT 1 FROM cells WHERE kind = 'error' LIMIT 1").fetchone() is not None

    def has_v13_features(self):
        if self.has_error_cells():
            return True
        for geom in self.sheet_geometries():
            if geom.get("sheet_tables") or geom.get("auto_filter"):
                return True
        dnames = self.defined_names()
        if dnames:
            from . import names as names_mod
            if len(dnames) > names_mod.MAX_NAMES_V6:
                return True
            for item in dnames:
                if (
                    item.get("kind", "range") != "range"
                    or item.get("scope_sheet_pos") is not None
                    or item.get("hidden")
                    or item.get("comment")
                    or not names_mod.valid_name(item.get("name", ""), v13=False)
                ):
                    return True
        return False

    def has_temporal(self):
        marks = ",".join("?"*len(TEMPORAL_KINDS))
        return self.db.execute(f"SELECT 1 FROM cells WHERE kind IN ({marks}) LIMIT 1", tuple(TEMPORAL_KINDS)).fetchone() is not None

    def has_v11_styles(self):
        from .styles import style_needs_v11
        for (payload,) in self.db.execute("SELECT payload FROM styles"):
            if style_needs_v11(json.loads(payload)):
                return True
        return False

    def has_v12_styles(self):
        from .styles import style_needs_v12
        for (payload,) in self.db.execute("SELECT payload FROM styles"):
            if style_needs_v12(json.loads(payload)):
                return True
        return False

    def _flush_pending(self):
        """Hook overridden by ImportStage to flush buffered attachments before reads."""

    def has_v15_features(self):
        return any(g.get("data_validations") for g in self.sheet_geometries())

    def has_v14_features(self):
        self._flush_pending()
        return self.db.execute("SELECT 1 FROM attachments LIMIT 1").fetchone() is not None

    def iter_attachments(self, sheet_position, batch=10_000):
        """Yield lists of (row, col, kind, payload_json) for one sheet in primary-key order."""
        require(type(batch) is int and batch >= 1, "INVALID_ARGUMENT", "Batch size must be a positive integer")
        self._flush_pending()
        cursor = self.db.execute(SELECT_ATTACHMENTS, (sheet_position,))
        while rows := cursor.fetchmany(batch):
            yield rows

    def iter_cells(self, sheet_position, batch=10_000):
        """Yield lists of (row, col, source, kind, style_json) for one sheet in row-major order."""
        require(type(batch) is int and batch >= 1, "INVALID_ARGUMENT", "Batch size must be a positive integer")
        cursor = self.db.execute(SELECT_CELLS, (sheet_position,))
        while rows := cursor.fetchmany(batch):
            yield rows

    def digest(self):
        """SHA-256 over the sheet names in order, every cell in primary-key order, with resolved styles, chart records, sheet geometries, defined names, and cell attachments."""
        hasher = hashlib.sha256(encoded(self.sheets()).encode())
        encode_row = json.JSONEncoder(separators=(",", ":")).encode
        for position in range(len(self.sheets())):
            for rows in self.iter_cells(position):
                for row in rows:
                    hasher.update(b"\n"+encode_row([position, *row]).encode())
        hasher.update(b"\n"+encoded(self.chart_records()).encode())
        hasher.update(b"\n"+encoded(self.sheet_geometries()).encode())
        hasher.update(b"\n"+encoded(self.defined_names()).encode())
        for position in range(len(self.sheets())):
            for rows in self.iter_attachments(position):
                for row in rows:
                    hasher.update(b"\nA"+encode_row([position, *row]).encode())
        return hasher.hexdigest()

    def sample(self, per_sheet=100, *, source_limit=None):
        """The first `per_sheet` cells of each sheet in row-major order, with resolved styles."""
        source = "cells.source" if source_limit is None else f"substr(cells.source, 1, {int(source_limit)+1})"
        result = []
        for position, name in self.db.execute("SELECT position, name FROM sheets ORDER BY position").fetchall():
            cells = []
            for row, col, text, kind, style in self.db.execute(
                    f"SELECT cells.row, cells.col, {source}, cells.kind, styles.payload FROM cells "
                    "JOIN styles ON styles.id = cells.style_id WHERE cells.sheet = ? "
                    "ORDER BY cells.row, cells.col LIMIT ?", (position, per_sheet)):
                cell = {"row": row, "col": col, "source": text, "kind": kind, "style": json.loads(style)}
                if source_limit is not None and len(text) > source_limit:
                    cell["source"], cell["truncated"] = text[:source_limit], True
                cells.append(cell)
            result.append({"sheet": name, "cells": cells})
        return result

    def close(self):
        self.db.close()

    def __enter__(self): return self

    def __exit__(self, *exc): self.close()


class _ReadOnlyStage(StageReader):
    def __init__(self, path):
        require(Path(path).is_file(), "JOB_NOT_FOUND", "Import stage is unavailable", 404)
        db = None
        try:
            db = self.db = sqlite3.connect(f"file:{quote(str(Path(path).resolve()))}?mode=ro", uri=True, check_same_thread=False)
            meta = self._meta()
        except (sqlite3.Error, ValueError) as error:
            if db is not None: db.close()
            raise EngineError("INVALID_STAGE", "The import stage is not a readable stage database", 409) from error
        if meta is not None and isinstance(meta.get("version"), int) and 1 <= meta["version"] < VERSION:
            db.close()
            # Older reviews can lack metadata now needed to interpret stored inputs.
            raise EngineError("STALE_PLAN", "The import stage was prepared by an earlier version; prepare the workbook again", 409)
        if meta is None or meta.get("version") != VERSION:
            db.close()
            raise EngineError("JOB_CONFLICT", "The import stage is unfinished or of an unsupported version", 409)


def open_readonly(path):
    """Open a finished stage for reading only; safe from another thread or process."""
    return _ReadOnlyStage(path)


class _Strings:
    """The shared string table; entries (with optional rich-text runs JSON) are buffered and written in bulk."""
    def __init__(self, stage):
        self.stage, self.pending = stage, []
        self.has_runs = False

    def put(self, index, text, runs=None):
        self.stage._writable()
        runs_json = None if runs is None else (runs if isinstance(runs, str) else encoded(runs))
        if runs_json is not None:
            self.has_runs = True
        self.pending.append((index, text, runs_json))
        if len(self.pending) >= 1000: self.flush()

    def flush(self):
        if self.pending:
            self.stage._execute_many("INSERT INTO strings(idx, text, runs) VALUES (?, ?, ?)", self.pending)
            self.pending = []

    def get(self, index):
        return self.get_entry(index)[0]

    def get_entry(self, index):
        self.stage._writable()
        self.flush()
        row = self.stage.db.execute("SELECT text, runs FROM strings WHERE idx = ?", (index,)).fetchone()
        if row is None: raise IndexError(index)
        return row[0], row[1]

    def get_runs(self, index):
        return self.get_entry(index)[1]


class ImportStage(StageReader):
    """The sink for xlsx_stream.read_workbook: sheet(), cells(batch), charts(records) and strings.put/get."""

    def __init__(self, path):
        path = Path(path)
        require(path.is_file(), "JOB_NOT_FOUND", "Import stage is unavailable", 404)
        self.path, self.finished, self._failed = path, False, False
        db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        try:
            self.db = db
            db.execute("PRAGMA journal_mode = OFF")
            db.execute("PRAGMA synchronous = OFF")
            db.execute("PRAGMA cache_size = -16384")
            self._strings = _Strings(self)
            self._pending_attachments = []
            db.execute("BEGIN")
            if path.stat().st_size == 0:
                for statement in SCHEMA.split(";\n"):
                    db.execute(statement)
            else:
                self.finished = self._meta() is not None
            self._styles = {payload: ident for ident, payload in db.execute("SELECT id, payload FROM styles")}
            self._sheet_count = db.execute("SELECT count(*) FROM sheets").fetchone()[0]
            self._count = self.count()
            att_count, att_bytes = db.execute(
                "SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) FROM attachments"
            ).fetchone()
            self._attachment_count = att_count
            self._attachment_bytes = att_bytes
        except (sqlite3.Error, ValueError) as error:
            db.close()
            raise EngineError("INVALID_STAGE", "The file is not a usable import stage database", 409) from error
        except BaseException:
            db.close()
            raise

    open_readonly = staticmethod(open_readonly)

    @property
    def strings(self):
        return self._strings

    def _writable(self):
        require(not self.finished, "JOB_CONFLICT", "The import stage is finished and read-only", 409)
        require(not self._failed, "JOB_CONFLICT", "The import stage failed and must be discarded", 409)

    def _execute_many(self, statement, rows):
        try:
            self.db.executemany(statement, rows)
        except sqlite3.IntegrityError as error:
            self._failed = True
            raise EngineError("INVALID_SPREADSHEET", "Duplicate cell coordinates or string indexes in the workbook") from error

    def sheet(self, name):
        self._writable()
        require(isinstance(name, str) and name, "INVALID_SPREADSHEET", "Sheet names must be nonempty text")
        require(self._sheet_count < LARGE_SHEETS, "LIMIT", f"Whole-workbook import exceeds {LARGE_SHEETS} sheets")
        self.db.execute("INSERT INTO sheets(position, name) VALUES (?, ?)", (self._sheet_count, name))
        self._sheet_count += 1

    def cells(self, batch):
        """Store each cell exactly as the per-cell edit path would store it in an empty cell (see engine.stored_edit),
        so applying the stage is identical to applying the same cells as edits; a cell that would store nothing is skipped."""
        self._writable()
        require(self._sheet_count > 0, "INVALID_SPREADSHEET", "Cells arrived before any sheet")
        sheet, rows = self._sheet_count-1, []
        batch_styles = {}
        for cell in batch:
            row, col = cell["row"], cell["col"]
            require(type(row) is int and type(col) is int and 1 <= row <= MAX_ROW and 1 <= col <= MAX_COL,
                    "INVALID_SPREADSHEET", "Cell coordinates are outside the sheet")
            key = _batch_style_key(cell)
            style_id = batch_styles.get(key)
            # A hit already has the exact validated, normalized style ID.
            # Still run the engine's input conversion and validation on every cell.
            item = stored_edit(cell if style_id is None else {"source": cell["source"], "kind": cell["kind"]})
            if item is None: continue
            require(self._count+len(rows) < LARGE_CELLS, "LIMIT", f"Whole-workbook import exceeds {LARGE_CELLS:,} stored cells")
            if style_id is None:
                style = encoded(item["style"])
                style_id = self._styles.get(style)
                if style_id is None:
                    require(len(self._styles) < MAX_STYLES, "LIMIT", f"Whole-workbook import exceeds {MAX_STYLES:,} distinct styles")
                    style_id = self._styles[style] = len(self._styles)
                    self.db.execute("INSERT INTO styles(id, payload) VALUES (?, ?)", (style_id, style))
                if key is not None and len(batch_styles) < MAX_BATCH_STYLE_KEYS:
                    batch_styles[key] = style_id
            rows.append((sheet, row, col, item["source"], item["kind"], style_id))
        self._execute_many("INSERT INTO cells(sheet, row, col, source, kind, style_id) VALUES (?, ?, ?, ?, ?, ?)", rows)
        self._count += len(rows)

    def charts(self, records):
        """Store the import's chart records, once, after the last sheet."""
        self._writable()
        require(not self.chart_records(), "JOB_CONFLICT", "The import stage already holds its charts", 409)
        self.db.executemany("INSERT INTO charts(position, payload) VALUES (?, ?)",
                            [(position, encoded(record)) for position, record in enumerate(records)])

    def sheet_geometry(self, position, payload):
        """Store normalized geometry, including conditional formats and fixed arrays, for one sheet."""
        self._writable()
        require(type(position) is int and 0 <= position < self._sheet_count, "INVALID_SPREADSHEET", "Invalid sheet geometry position")
        if not payload:
            return
        self.db.execute(
            "INSERT INTO sheet_geometry(sheet, payload) VALUES (?, ?) "
            "ON CONFLICT(sheet) DO UPDATE SET payload = excluded.payload",
            (position, encoded(payload)),
        )

    def _flush_pending(self):
        if getattr(self, "_pending_attachments", None):
            self.db.executemany(
                "INSERT INTO attachments(sheet, row, col, kind, payload) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(sheet, row, col, kind) DO UPDATE SET payload = excluded.payload",
                self._pending_attachments,
            )
            self._pending_attachments = []

    def put_string(self, index, text, runs=None):
        """Write one shared-string entry (with optional rich-text runs payload) to the stage."""
        self._strings.put(index, text, runs=runs)

    def put_attachment(self, sheet, row, col, kind, payload):
        """Buffer one validated cell attachment (hyperlink, comment, or rich_text) for sheet `sheet`."""
        self._writable()
        require(type(sheet) is int and 0 <= sheet < self._sheet_count, "INVALID_SPREADSHEET", "Invalid attachment sheet position")
        require(type(row) is int and type(col) is int and 1 <= row <= MAX_ROW and 1 <= col <= MAX_COL,
                "INVALID_SPREADSHEET", "Attachment coordinates are outside the sheet")
        require(kind in ATTACHMENT_KINDS, "INVALID_SPREADSHEET", "Unsupported attachment kind")
        text = payload if isinstance(payload, str) else encoded(payload)
        payload_bytes = len(text.encode("utf-8"))
        require(payload_bytes <= MAX_ATTACHMENT_PAYLOAD_BYTES,
                "LIMIT", f"Cell attachment payload exceeds {MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB")
        require(self._attachment_count < MAX_ATTACHMENTS_PER_WORKBOOK,
                "LIMIT", f"Workbook cell attachments exceed {MAX_ATTACHMENTS_PER_WORKBOOK:,}")
        require(self._attachment_bytes + payload_bytes <= MAX_ATTACHMENTS_TOTAL_BYTES,
                "LIMIT", f"Workbook cell attachments exceed {MAX_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)} MiB")
        self._attachment_count += 1
        self._attachment_bytes += payload_bytes
        self._pending_attachments.append((sheet, row, col, kind, text))
        if len(self._pending_attachments) >= 1000:
            self._flush_pending()

    def put_defined_names(self, records):
        """Store the import's defined-name records, once."""
        self._writable()
        require(not self.defined_names(), "JOB_CONFLICT", "The import stage already holds its defined names", 409)
        if not records:
            return
        self.db.executemany(
            "INSERT INTO defined_names(position, payload) VALUES (?, ?)",
            [(position, encoded(record)) for position, record in enumerate(records)],
        )

    def finish(self, report: ConversionReport, extra: dict, *, scope: list[str] | None = None) -> dict:
        """Drop the string table, seal the stage and return the review summary (always under 1 MiB).

        `scope` is the reader's fixed report lines, which precede the conversion report's (by default the XLSX
        reader's). Nothing is dropped until the summary is built and validated; any failure marks the stage failed."""
        self._writable()
        try:
            self._strings.flush()
            self._flush_pending()
            fixed = scope_lines({}) if scope is None else list(scope)
            summary = {"scope": "workbook", "stage_id": self.stage_id(), "stage_digest": None, "sheets": [],
                       "stored_cells": self._count, "report": fixed+report.lines(), "scope_lines": fixed,
                       "report_entries": report.entries(), "totals": report.totals(), "sample": [], "charts": [],
                       # A package with no worksheets (only chart, dialog or macro sheets) stages nothing to apply.
                       "can_import": bool(self.sheets())}
            clash = set(extra) & set(summary)
            if clash: raise ValueError(f"extra must not override summary keys: {sorted(clash)}")
            require(len(encoded(extra).encode()) <= MAX_EXTRA, "LIMIT", "Import summary extras exceed 64 KiB")
            summary["stage_digest"] = self.digest()
            summary["sheets"] = [{"name": name, "stored_cells": total} for name, total in zip(self.sheets(), self.sheet_counts())]
            geometries = self.sheet_geometries()
            if any("fixed_arrays" in g for g in geometries):
                from .fixed_arrays import check_import
                from .geometry_interchange import validate_import_geometry
                for item, geom in zip(summary["sheets"], geometries):
                    if "fixed_arrays" in geom:
                        item["fixed_arrays"] = validate_import_geometry(geom)["fixed_arrays"]
                check_import(geometries, stage=self)
            summary["charts"] = import_charts.summary(self.chart_records(), self.sheets())
            summary.update(extra)
            summary["sample"] = self.sample(100, source_limit=SAMPLE_SOURCE)
            summary = fit_summary(summary)
            payload = json.dumps({"version": VERSION, "summary": summary})
            # No VACUUM and no in-memory temp store: either would rebuild the whole file in RAM.
            self.db.execute("DROP TABLE strings")
            self.db.execute("INSERT INTO meta(singleton, payload) VALUES (1, ?)", (payload,))
            self.db.execute("COMMIT")
        except BaseException:
            self._failed = True
            raise
        self.finished = True
        return summary

    def stage_id(self):
        stem = self.path.name.split(".")[0]
        return stem[len("stage-"):] if stem.startswith("stage-") else stem


def fit_summary(summary):
    """Trim the summary below SUMMARY_LIMIT: entry samples, then sampled cells. Totals and counts are kept."""
    def size(): return len(json.dumps(summary, separators=(",", ":")).encode())
    if size() <= SUMMARY_TARGET: return summary
    summary["report_entries"] = [{**entry, "samples": entry["samples"][:SAMPLE_ENTRY_SAMPLES]} for entry in summary["report_entries"]]
    keep = max((len(item["cells"]) for item in summary["sample"]), default=0)
    while size() > SUMMARY_TARGET and keep > 0:
        keep //= 2
        for item in summary["sample"]:
            item["cells"] = item["cells"][:keep]
    require(size() <= SUMMARY_TARGET, "LIMIT", "The review summary exceeds 1 MiB")
    return summary
