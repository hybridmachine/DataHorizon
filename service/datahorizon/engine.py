# SPDX-License-Identifier: GPL-3.0-only
"""SQLite transaction owner. All managed clients enter through these operations."""

import copy
import csv
from collections import OrderedDict
from contextlib import closing, contextmanager
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import weakref

from .formula import CELL_ERRORS, Calculator, FormulaError, MAX_COLS, MAX_ROWS, Unmaintainable, address, has_sheet_reference, split_ref, translate, move_references, transform_structure, rename_sheet_references, delete_sheet_references
from .hooks import HookFailure, invoke, supports_structure
from .formats import numeric_display, numeric_spec, style_is_text_format, temporal_display, TEMPORAL_FORMATS
from .format_codes import format_cell_display
from .borders import SIDES, BORDER_STYLES
from .styles import (
    SHEET_STYLES_ID,
    SHEET_STYLES_NAMESPACE,
    patch_style,
    sheet_styles_index,
    sheet_styles_needs_v12,
    style_needs_v11,
    style_needs_v12,
    validate_sheet_styles,
    validate_style,
)
from .temporal import Temporal, utc_clock, temporal_key, KINDS as TEMPORAL_KINDS
from .csv_types import csv_snapshot
from .calculation_store import BLOCK_ROWS, CalculationStore, TABLES as CALC_TABLES
from .calculation_freshness import CALCULATION_VERSION, apply as apply_verdict, compare, missing_block_digests, sheets_digest, update_block_digest
from .calculation_index import DependentsIndex, STORED_FORMULA_LIMIT
from .calculation_results import StoreCalculator, TransactionalStoreCalculator, UnstorableCells
from .calculation_session import SessionCalculationStore
from .native_paths import companion_base, companion_paths, native_path
from . import cell_values

STORE_WRITE_SECONDS = 0.1  # fixed by stage 3 W1/W2: 4,096-formula flush takes ~26 ms; 100k-cell digest fill (~152 ms) defers
DELETE_SLICE = 2_000  # fixed by stage 3 E1: 100k-affected-formula edit acks in ~76.5 ms (<= 100 ms budget)

MAX_CELLS = 10_000
MAX_NATIVE_FORMAT = 18
# What a workbook remembers about its committed data. An operation can load or replace these from data it has not
# committed yet, so a rollback puts them back. Code that may run before a commit must replace them, not change them.
COMMITTED_CACHES = ("_spill_candidates", "_spill_candidates_loaded", "_source_formulas", "_names_cache", "_tables_cache",
                    "_fixed_arrays", "_hidden_rows_cache", "_total_formulas", "_stored_counts", "_stored_counts_gen",
                    "outside_checked", "outside_changes", "altered_views", "view_issues", "data_marks")
MAX_HISTORY_BYTES = 16*1024*1024
MAX_REVISION = 2**63-1
MAX_SHEET_POSITION = 2**63-1
SAVE_TRIES = 3                  # copies that edits may interrupt before Save a copy holds the workbook
SNAPSHOT_SECONDS = 5
# Bounds of the private copy a streamed whole-workbook read takes (Workbook.stream_workbook).
SNAPSHOT_BYTES = 2*1024**3     # largest native file copied
SNAPSHOT_RESERVE = 256*1024**2  # free space left on the copy's filesystem
SNAPSHOT_PAGES = 1024           # database pages copied between cancellation checks
# workbook_import from a prepared stage: the service puts the stage file's path in this request field (a client
# cannot), the operation may exceed MAX_CELLS, and it runs under STAGE_SECONDS loading STAGE_BATCH cells at a time.
STAGE_PATH = "_stage_path"
# One ordinary managed operation, its Python handlers included.
OPERATION_SECONDS = 5
STAGE_SECONDS = 300
SOURCE_UPGRADE_SECONDS = 120  # The first live source copies every cell into the format 18 table.
STAGE_BATCH = 10_000
NUMBER_SOURCE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
PERCENT_SOURCE = re.compile(r"([+-]?)(?:([0-9]+)(?:\.([0-9]*))?|\.([0-9]+))(?:[eE]([+-]?[0-9]+))?%\Z")
# Typed kinds whose value comes from the calculator; an unmaintained cell always yields its #REF! error.
EVALUATED = ("formula", "unmaintained")
_SPILL_REF_RE = re.compile(r"#(?![A-Za-z])")
_ALWAYS_SPILL_CANDIDATE_RE = re.compile(
    r"\{|#(?![A-Za-z])|\b(?:"
    r"SEQUENCE|FILTER|SORT|SORTBY|UNIQUE|RANDARRAY|HSTACK|VSTACK|TAKE|DROP|EXPAND|"
    r"TOCOL|TOROW|WRAPCOLS|WRAPROWS|CHOOSECOLS|CHOOSEROWS|TEXTSPLIT|TRIMRANGE|"
    r"MUNIT|MMULT|MINVERSE|TRANSPOSE|FREQUENCY|MODE\.MULT|LINEST|LOGEST|TREND|GROWTH|"
    r"MAP|REDUCE|SCAN|BYROW|BYCOL|MAKEARRAY|GROUPBY|PIVOTBY|"
    r"OFFSET|INDIRECT|CHOOSE|FILTERXML|LET|LAMBDA"
    r")\s*\(",
    re.IGNORECASE,
)
_SPILL_CANDIDATE_RE = re.compile(
    r"\{|#(?![A-Za-z])|\b(?:"
    r"SEQUENCE|FILTER|SORT|SORTBY|UNIQUE|RANDARRAY|HSTACK|VSTACK|TAKE|DROP|EXPAND|"
    r"TOCOL|TOROW|WRAPCOLS|WRAPROWS|CHOOSECOLS|CHOOSEROWS|TEXTSPLIT|TRIMRANGE|"
    r"MUNIT|MMULT|MINVERSE|TRANSPOSE|FREQUENCY|MODE\.MULT|LINEST|LOGEST|TREND|GROWTH|"
    r"MAP|REDUCE|SCAN|BYROW|BYCOL|MAKEARRAY|GROUPBY|PIVOTBY|"
    r"XLOOKUP|INDEX|OFFSET|INDIRECT|CHOOSE|REGEXEXTRACT|FILTERXML|LET|LAMBDA"
    r")\s*\(",
    re.IGNORECASE,
)


_SCALAR_RANGE_FUNCTIONS = frozenset({
    "SUM", "AVERAGE", "AVERAGEA", "COUNT", "COUNTA", "COUNTBLANK",
    "MIN", "MINA", "MAX", "MAXA", "MEDIAN", "MODE", "MODE.SNGL",
    "PRODUCT", "SUMPRODUCT", "SUMSQ", "GEOMEAN", "HARMEAN", "DEVSQ",
    "AVEDEV", "VAR", "VARA", "VAR.S", "VAR.P", "VARP", "VARPA",
    "STDEV", "STDEVA", "STDEV.S", "STDEV.P", "STDEVP", "STDEVPA",
    "SUMIF", "COUNTIF", "AVERAGEIF", "SUMIFS", "COUNTIFS", "AVERAGEIFS",
    "MAXIFS", "MINIFS", "VLOOKUP", "HLOOKUP", "MATCH", "XMATCH",
    "TEXTJOIN", "CONCAT", "CONCATENATE", "AND", "OR", "XOR",
    "NPV", "IRR", "MIRR", "XIRR", "XNPV", "CORREL", "COVAR",
    "COVARIANCE.P", "COVARIANCE.S", "PEARSON", "RSQ", "SLOPE", "INTERCEPT",
    "STEYX", "SKEW", "SKEW.P", "KURT", "PERCENTILE", "PERCENTILE.INC",
    "PERCENTILE.EXC", "QUARTILE", "QUARTILE.INC", "QUARTILE.EXC",
    "LARGE", "SMALL", "RANK", "RANK.EQ", "RANK.AVG", "SUBTOTAL", "AGGREGATE",
    "ROWS", "COLUMNS", "AREAS",
})


def _static_range_shape(node) -> tuple[int, int] | None:
    if node[0] == "ref":
        try:
            split_ref(node[1])
            return (1, 1)
        except FormulaError:
            return None
    if node[0] == "range" and node[2][0] == "ref" and node[3][0] == "ref":
        try:
            _, r1, c1 = split_ref(node[2][1])
            _, r2, c2 = split_ref(node[3][1])
            return (abs(r2 - r1) + 1, abs(c2 - c1) + 1)
        except FormulaError:
            return None
    return None


def _is_static_1d_range(node) -> bool:
    shape = _static_range_shape(node)
    return shape is not None and min(shape) == 1


_IDENT_TOKEN_RE = re.compile(r"[A-Za-z_\\][A-Za-z_0-9.\\]*")
# Only numbers, operators and cell addresses. Such a formula never spills: it has no call, array, name or table.
_PLAIN_FORMULA_RE = re.compile(r"=[^A-Za-z_\\({#\[]*(?:[A-Za-z]{1,2}\$?[1-9][0-9]{0,5}(?![A-Za-z_0-9.\\])[^A-Za-z_\\({#\[]*)*\Z")
_NON_CELL_CHANGE_KEYS = ("table", "table_step", "chart", "dh_object", "dh_relational", "dh_attachment", "row")
# How the caller answers a refusal. The operation itself never sees these fields.
ANSWERS = ("view_review", "confirm_large_structure")
# Errors that ask for an answer, or refuse one. Nothing was done, so the same operation ID can be used again.
QUESTIONS = ("VIEW_REVIEW_REQUIRED", "LARGE_STRUCTURE_CONFIRMATION_REQUIRED", "STALE_REVIEW", "INVALID_FIX")


class _LiteralError:
    __slots__ = ("code",)

    def __init__(self, code: str):
        self.code = code


def list_sort_key(value):
    """Comparable in both Python and the two SQLite columns per job sort key."""
    if isinstance(value, Temporal):
        family, micros = temporal_key(value)
        return (2 if family == "calendar" else 3), micros
    if isinstance(value, _LiteralError):
        return 6, value.code
    if value is None:
        return 7, ""
    if type(value) in (int, float):
        return 1, value
    if isinstance(value, str):
        return 4, value
    return 5, int(value)


def _node_may_spill(node, spill_names: frozenset[str] | None = None) -> bool:
    kind = node[0]
    if kind in ("literal", "error", "missing", "ref"):
        return False
    if kind == "name":
        return bool(spill_names and node[1].lower() in spill_names)
    if kind in ("range", "union", "intersect", "array", "call_expr", "structured_ref"):
        return True
    if kind == "unary":
        return node[1] == "#" or _node_may_spill(node[2], spill_names)
    if kind == "binary":
        return _node_may_spill(node[2], spill_names) or _node_may_spill(node[3], spill_names)
    if kind == "call":
        name, args = node[1], node[2]
        if name == "XLOOKUP":
            if len(args) >= 3:
                l_shape = _static_range_shape(args[1])
                r_shape = _static_range_shape(args[2])
                if (
                    l_shape is not None
                    and r_shape is not None
                    and min(l_shape) == 1
                    and min(r_shape) == 1
                    and not (l_shape == (1, 1) and r_shape != (1, 1))
                    and not _node_may_spill(args[0], spill_names)
                    and all(not _node_may_spill(a, spill_names) for a in args[3:])
                ):
                    return False
            return True
        if name == "REGEXEXTRACT":
            return not (len(args) == 2 and all(not _node_may_spill(a, spill_names) for a in args))
        if name == "INDEX":
            if len(args) == 2:
                if _is_static_1d_range(args[0]) and args[1][0] == "literal" and type(args[1][1]) in (int, float) and args[1][1] >= 1:
                    return False
            elif len(args) == 3:
                if all(a[0] == "literal" and type(a[1]) in (int, float) and a[1] >= 1 for a in args[1:]):
                    return False
            return True
        if name in _SCALAR_RANGE_FUNCTIONS:
            # Non-array-lifting range aggregates/lookups consume range args without spilling.
            return any(
                _node_may_spill(a, spill_names)
                for a in args
                if a[0] not in ("range", "union", "intersect", "structured_ref", "name")
            )
        return any(_node_may_spill(a, spill_names) for a in args)
    return True


def _source_may_spill(
    source: str,
    *,
    spill_names: frozenset[str] | None = None,
    has_tables: bool = False,
) -> bool:
    if not isinstance(source, str) or not source.startswith("=") or _PLAIN_FORMULA_RE.match(source):
        return False
    if _ALWAYS_SPILL_CANDIDATE_RE.search(source):
        return True
    needs_parse = bool(_SPILL_CANDIDATE_RE.search(source))
    if not needs_parse and has_tables and "[" in source:
        needs_parse = True
    if not needs_parse and spill_names:
        if any(m.group(0).lower() in spill_names for m in _IDENT_TOKEN_RE.finditer(source, 1)):
            needs_parse = True
    if not needs_parse:
        return False
    from .formulas.parser import Parser
    try:
        tree = Parser(source[1:]).parse()
    except FormulaError:
        return False
    return _node_may_spill(tree, spill_names)


def _spill_catalog(db) -> tuple[frozenset[str], bool]:
    """Return ``(lowercased_spill_names, has_sheet_tables)`` for bounded spill-candidate discovery."""
    row = db.execute("SELECT format_version FROM dh_meta").fetchone()
    if row is None or row[0] < 6:
        return frozenset(), False
    version = row[0]
    from . import names as names_mod
    spill_names: set[str] = set()
    expr_items: list[tuple[str, str]] = []
    for item in names_mod.names(db):
        if item.get("kind", "range") == "range":
            if item.get("row1") is not None and (item["row2"] > item["row1"] or item["col2"] > item["col1"]):
                spill_names.add(item["name"].lower())
        elif isinstance(item.get("formula"), str):
            expr_items.append((item["name"].lower(), item["formula"]))
    has_tables = False
    if version >= 13:
        from . import sheet_tables as st_mod
        for _sid, _tid, payload in st_mod.tables(db):
            has_tables = True
            spill_names.add(payload["name"].lower())
    changed = True
    while changed and expr_items:
        changed = False
        remaining = []
        frozen = frozenset(spill_names)
        for lname, formula in expr_items:
            if _source_may_spill(formula, spill_names=frozen, has_tables=has_tables):
                spill_names.add(lname)
                changed = True
            else:
                remaining.append((lname, formula))
        expr_items = remaining
    return frozenset(spill_names), has_tables


def _is_spill_candidate_item(item, *, spill_names: frozenset[str] | None = None, has_tables: bool = False) -> bool:
    if not item:
        return False
    if item.get("kind") not in ("formula", "auto"):
        return False
    return _source_may_spill(item.get("source"), spill_names=spill_names, has_tables=has_tables)


def scan_spill_candidates(db) -> dict[str, dict[tuple[int, int], bool]]:
    """Find dynamic producers and fixed anchors, including plain arithmetic."""
    from . import fixed_arrays
    spill_names, has_tables = _spill_catalog(db)
    candidates: dict[str, dict[tuple[int, int], bool]] = {}
    if spill_names or has_tables:
        sql = (
            "SELECT sheet_id,row,col,source FROM cells "
            "WHERE (kind='formula' OR (kind='auto' AND typeof(source)='text' AND substr(source,1,1)='='))"
        )
    else:
        sql = (
            "SELECT sheet_id,row,col,source FROM cells "
            "WHERE (kind='formula' OR (kind='auto' AND typeof(source)='text' AND substr(source,1,1)='=')) "
            "AND (instr(source,'(')>0 OR instr(source,'{')>0 OR instr(source,'#')>0)"
        )
    for sheet_id, row, col, source in db.execute(sql):
        if not _source_may_spill(source, spill_names=spill_names, has_tables=has_tables):
            continue
        candidates.setdefault(sheet_id, {})[(row, col)] = bool(_SPILL_REF_RE.search(source))
    for area in fixed_arrays.catalog(db):
        candidates.setdefault(area.sheet, {}).setdefault((area.r1, area.c1), False)
    return candidates
SCHEMA = """
CREATE TABLE dh_meta (singleton INTEGER PRIMARY KEY CHECK(singleton=1),
 format_version INTEGER NOT NULL, workbook_id TEXT NOT NULL, revision INTEGER NOT NULL);
CREATE TABLE sheets (id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
 position INTEGER NOT NULL);
CREATE TABLE cells (sheet_id TEXT NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
 row INTEGER NOT NULL CHECK(row BETWEEN 1 AND 1048576),
 col INTEGER NOT NULL CHECK(col BETWEEN 1 AND 16384),
 source TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'auto',
 style TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(sheet_id,row,col)) WITHOUT ROWID;
CREATE TABLE operations (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL);
"""


METADATA_SCHEMA="""
CREATE TABLE dh_objects (namespace TEXT NOT NULL, id TEXT NOT NULL,
 sheet_id TEXT NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
 payload TEXT NOT NULL, PRIMARY KEY(namespace,sheet_id,id)) WITHOUT ROWID;
"""


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def operation_fingerprint(request):
    # The stage location and confirmation control execution, not the edit's identity.
    return hashlib.sha256(encoded({key: value for key, value in request.items()
                                   if key not in (STAGE_PATH, "confirm_large_structure")}).encode()).hexdigest()


class EngineError(Exception):
    def __init__(self, code, message, status=400, outcome="rejected", **details):
        super().__init__(message)
        self.status = status
        self.body = {"code": code, "message": message, "outcome": outcome, **details}


def require(condition, code, message, status=400):
    if not condition:
        raise EngineError(code, message, status)


_sql_guards = threading.local()


@contextmanager
def sql_deadline(db, deadline, *, cancel_event=None):
    connections=getattr(_sql_guards,'connections',None)
    if connections is None:connections=_sql_guards.connections={}
    stack=connections.setdefault(db,[])
    reason=None
    def check():
        nonlocal reason
        for bound,event,_ in stack:
            if event is not None and event.is_set():reason='CANCELLED';return 1
            if time.monotonic()>bound:reason='TIMEOUT';return 1
        reason=None;return 0
    def failure():
        return EngineError(reason,'Cancellation confirmed before commit' if reason=='CANCELLED' else 'Operation exceeded its time budget',409 if reason=='CANCELLED' else 400)
    stack.append((deadline,cancel_event,check))
    db.set_progress_handler(check,1000)
    try:
        if check():raise failure()
        yield
        if check():raise failure()
    except sqlite3.Error as error:
        if reason:
            raise failure() from error
        raise
    finally:
        stack.pop()
        if not stack:connections.pop(db,None)
        try:
            # Rollback and durable receipt recording remain possible on timeout.
            db.set_progress_handler(stack[-1][2] if stack else None,1000 if stack else 0)
        except sqlite3.ProgrammingError:
            # The connection owner may already have closed a rejected/replaced
            # file. Guard cleanup must not mask the original failure or leak it.
            pass


def check_integrity(db,deadline):
    with sql_deadline(db,deadline):
        require(db.execute("PRAGMA quick_check").fetchone()[0]=="ok", "CORRUPT", "SQLite integrity check failed; preserve the file for recovery",409)


def valid_uuid(value):
    if not isinstance(value,str):
        return False
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False


def _check_sqlite_companions(path):
    # SQLite can consume an existing journal or WAL even when the database
    # itself is new. Also avoid creating a workbook at another file's journal.
    for candidate in (*companion_paths(path), companion_base(path)):
        if candidate is None:
            continue
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        raise EngineError("SQLITE_FILE_CONFLICT",
                          "This destination conflicts with an existing SQLite database or recovery file. "
                          "Preserve the files and choose another name.", 409)


def _reserve_destination(path):
    _check_sqlite_companions(path)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        created = os.fstat(fd)
        require(bool(created.st_ino),"FILE_IDENTITY_UNAVAILABLE","This filesystem cannot identify a reserved workbook destination; creation or copying is unavailable",409)
        _check_sqlite_companions(path)
        return (created.st_dev,created.st_ino)
    finally:
        os.close(fd)


def _verify_destination(path, identity):
    if identity is None:
        return
    try:
        current = path.lstat()
    except FileNotFoundError as error:
        raise EngineError("FILE_CHANGED","The native workbook path was removed; reopen the intended file",409) from error
    require((current.st_dev,current.st_ino)==identity,"FILE_CHANGED","The native workbook path was replaced; reopen the intended file",409)


@contextmanager
def _discarding(path, identity, keep_event):
    """Remove the file that ``_reserve_destination`` made when the work on it is cancelled, unless ``keep_event`` is set."""
    try:
        yield
    except EngineError as error:
        if error.body["code"]=="CANCELLED" and not (keep_event is not None and keep_event.is_set()):
            try:
                _verify_destination(path,identity)
                path.unlink()
                error.body["destination_removed"] = True
            except (EngineError,OSError):
                pass  # It is not our file any more, or somebody uses it. The error names it.
        raise


class _AnyEvent:
    """Is set when one of its events is set."""
    def __init__(self, *events):
        self.events = [event for event in events if event is not None]

    def is_set(self):
        return any(event.is_set() for event in self.events)


def integer(value, lower, upper, name):
    require(type(value) is int and lower <= value <= upper,
            "INVALID_ARGUMENT", f"{name} must be an integer from {lower} to {upper}")
    return value


def boolean(value, name):
    require(type(value) is bool, "INVALID_ARGUMENT", f"{name} must be boolean")
    return value


def rectangle(args, limit=MAX_CELLS):
    r1, c1 = integer(args.get("r1", 1), 1, MAX_ROWS, "r1"), integer(args.get("c1", 1), 1, MAX_COLS, "c1")
    r2, c2 = integer(args.get("r2", r1), r1, MAX_ROWS, "r2"), integer(args.get("c2", c1), c1, MAX_COLS, "c2")
    require((r2-r1+1)*(c2-c1+1) <= limit, "LIMIT", f"Range exceeds {limit} cells")
    return r1, c1, r2, c2


# Workbook.scan seeks row by row for rectangles of up to SEEK_ROWS rows, and for taller ones where sampled rows hold
# more than SEEK_GAIN stored cells outside the columns asked for: a statement per row costs about as much as
# stepping over a hundred unwanted cells (measured: about 6 µs a statement, 0.05 µs a cell stepped over).
SEEK_ROWS = 16
SEEK_GAIN = 128


def stored_item(raw):
    """The typed item of a (source, kind) pair from Workbook.scan, its style left unparsed (calculation does not
    use it)."""
    return typed({"source": raw[0], "kind": raw[1], "style": {}})


def stored_style(text):
    """The style of a stored cell as an object of its own. Most cells have none, and need no JSON parser."""
    return {} if text == "{}" else json.loads(text)


def typed(item):
    if item is None:
        return None
    source, kind, style = item["source"], item["kind"], item["style"]
    require(isinstance(source, str) and len(source.encode()) <= 65_536,
            "INVALID_INPUT", "Cell source must be text no larger than 64 KiB")
    require(kind in ("auto", "text", "number", "boolean", "null", "formula", "unmaintained", "error", *TEMPORAL_KINDS), "INVALID_INPUT", "Unknown input kind")
    if style or type(style) is not dict:
        validate_style(style)
    value = source
    if kind in TEMPORAL_KINDS:
        try:
            value = Temporal(source, kind)
        except ValueError as error:
            raise EngineError("INVALID_INPUT", str(error)) from error
    elif kind == "null":
        value = None
    elif kind == "unmaintained":
        # Never evaluated: the calculator gives it a #REF! error (formula.UNMAINTAINED_MESSAGE).
        require(source.startswith("="), "INVALID_INPUT", "Formula source must start with =")
        value = None
    elif kind == "error" or (kind == "auto" and source.upper() in CELL_ERRORS):
        upper = source.upper()
        require(upper in CELL_ERRORS, "INVALID_INPUT", f"Unsupported error literal: {source}")
        source, kind, value = upper, "error", None
    elif kind == "auto" and source == "":
        kind, value = "blank", None
    elif kind == "text":
        kind = "text"
    elif kind == "auto" and source.startswith("'"):
        kind, value = "text", source[1:]
    elif kind == "formula" or (kind == "auto" and source.startswith("=")):
        require(source.startswith("="), "INVALID_INPUT", "Formula source must start with =")
        kind, value = "formula", None
    elif kind == "boolean" or (kind == "auto" and source.upper() in ("TRUE", "FALSE")):
        require(source.upper() in ("TRUE", "FALSE"), "INVALID_INPUT", "Boolean source must be TRUE or FALSE")
        kind, value = "boolean", source.upper() == "TRUE"
    elif kind == "number" or (kind == "auto" and re.fullmatch(NUMBER_SOURCE, source)):
        require(re.fullmatch(NUMBER_SOURCE,source),"INVALID_INPUT","Numbers require invariant decimal notation without spaces or separators")
        try:
            value = float(source)
        except ValueError as error:
            raise EngineError("INVALID_INPUT", "Invalid number") from error
        require(math.isfinite(value), "INVALID_INPUT", "Numbers must be finite")
        if re.fullmatch(r"[+-]?\d+(?:\.0*)?(?:[eE][+-]?0+)?", source):
            require(abs(value) <= 9_007_199_254_740_991, "PRECISION", "Enter large integers as Text")
        kind = "number"
    else:
        kind, value = "text", source
    return {**item, "source": source, "kind": kind, "value": value}


BLANK_INPUT = {"source": "", "kind": "auto", "style": {}}


def parse_percent(source):
    """Parse an invariant percent-suffixed numeric entry (e.g. '6.99%') into (decimal_source, decimals)."""
    if not isinstance(source, str) or len(source) > 65_536 or not source.endswith("%"):
        return None
    match = PERCENT_SOURCE.fullmatch(source)
    if not match:
        return None
    sign, int_part, frac_after_dot, frac_only, exp_part = match.groups()
    prefix = "-" if sign == "-" else ""
    frac_part = frac_after_dot if frac_after_dot is not None else (frac_only or "")
    if exp_part is not None:
        exp_sign = -1 if exp_part.startswith("-") else 1
        exp_digits = exp_part.lstrip("+-").lstrip("0") or "0"
        mantissa_whole = (int_part or "").lstrip("0")
        mantissa_frac = frac_part.rstrip("0")
        if len(exp_digits) > 9:
            places = 0 if exp_sign > 0 else 15
            if not mantissa_whole and not mantissa_frac:
                return "0", places
            mantissa = (mantissa_whole or "0") + ("." + mantissa_frac if mantissa_frac else "")
            scaled = f"{prefix}{mantissa}e{exp_part}"
        else:
            exp_val = exp_sign * int(exp_digits)
            places = max(0, min(15, len(frac_part) - exp_val))
            if not mantissa_whole and not mantissa_frac:
                return "0", places
            mantissa = (mantissa_whole or "0") + ("." + mantissa_frac if mantissa_frac else "")
            new_exp = exp_val - 2
            scaled = f"{prefix}{mantissa}" if new_exp == 0 else f"{prefix}{mantissa}e{new_exp}"
        return scaled, places
    whole = (int_part or "").lstrip("0")
    frac = frac_part.rstrip("0")
    padded = "00" + whole
    new_whole = padded[:-2].lstrip("0") or "0"
    new_frac = (padded[-2:] + frac).rstrip("0")
    if new_whole == "0" and not new_frac:
        scaled = "0"
    else:
        scaled = f"{prefix}{new_whole}.{new_frac}" if new_frac else f"{prefix}{new_whole}"
    return scaled, min(len(frac_part), 15)


def edited(item, edit, *, preserve_inputs=False, copied=False, default_style=None):
    """The input a cell edit leaves in a cell currently holding item (None when empty), or None to clear it."""
    for flag in ("clear", "clear_input", "replace_style"):
        boolean(edit.get(flag, False), flag)
    if edit.get("clear"):
        return None
    item = dict(item or BLANK_INPUT)
    if edit.get("clear_input"):
        item.update(source="", kind="auto")
    if "source" in edit:
        require(copied or edit.get("kind") != "unmaintained", "INVALID_INPUT",
                "Only structural edits mark a formula unmaintained; re-enter the formula with another kind")
        item.update(source=edit["source"], kind=edit.get("kind", "auto"))
    if "style" in edit:
        style=validate_style(edit["style"])
        if ("decimals" in style or "grouping" in style) and "format" not in style and not edit.get("replace_style"):
            if "decimals" not in style:
                current=numeric_spec(item["style"]);style={**style,"decimals":current[1] if current else 2}
            style={**style,"format":"percent" if item["style"].get("format") in ("percent","percent2") else "currency" if item["style"].get("format")=="currency" else "number"}
        item["style"] = patch_style(item["style"], style, replace=bool(edit.get("replace_style")), preserve_resets=bool(default_style))
    eff_style = item["style"] if not default_style else patch_style(default_style, item["style"], replace=False)
    # Text format affects subsequent entry, never retypes an existing
    # number/formula merely because its presentation changed.
    if not preserve_inputs and "source" in edit and item["source"] != "" and item["kind"] == "auto" and style_is_text_format(eff_style):
        item["kind"] = "text"
    elif not preserve_inputs and "source" in edit and item["kind"] == "auto" and isinstance(item["source"], str) and item["source"].startswith("="):
        item["kind"] = "formula"
    elif not preserve_inputs and "source" in edit and item["kind"] == "auto" and isinstance(item["source"], str) and item["source"].upper() in CELL_ERRORS:
        item["source"] = item["source"].upper()
        item["kind"] = "error"
    elif "source" in edit and item["kind"] == "error" and isinstance(item["source"], str) and item["source"].upper() in CELL_ERRORS:
        item["source"] = item["source"].upper()
    elif not preserve_inputs and "source" in edit and item["kind"] == "auto":
        parsed = parse_percent(item["source"])
        if parsed is not None:
            item["source"], places = parsed
            explicit_number_format = "style" in edit and any(key in edit["style"] for key in ("format", "number_format", "decimals", "grouping", "currency"))
            if not explicit_number_format and numeric_spec(eff_style) is None and eff_style.get("format") not in ("text", "custom", *TEMPORAL_FORMATS):
                base_style = {key: value for key, value in item["style"].items() if key not in ("grouping", "currency")}
                item["style"] = {**base_style, "format": "percent", "decimals": places}
    return item


def stored_edit(edit):
    """What the per-cell path stores when this edit is applied to an empty cell: the validated input, or None when
    nothing is stored. A bulk loader that stores these rows matches a cell-by-cell import exactly."""
    item = edited(None, edit)
    if item is not None:
        typed(item)
    return None if item is None or item == BLANK_INPUT else item


def display_with_style(value, style):
    """Return ``(display_text, section_color_hex_or_none)`` for a cell value and effective style."""
    if value is None:
        return "", None
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE"), None
    if style and style.get("format") == "custom":
        return format_cell_display(value, style.get("number_format", "General"))
    if isinstance(value, Temporal) or (type(value) in (int, float) and style.get("format") in TEMPORAL_FORMATS):
        return temporal_display(value, style), None
    if isinstance(value, (float, int)):
        return numeric_display(value, style), None
    return str(value), None


def display(value, style):
    return display_with_style(value, style)[0]


class ReadSize:
    """The JSON size of a read response, whose `cells` grow inside the with block; READ_LIMIT above 4 MiB. Cells that
    join or replace others after it change `bytes` themselves.

    Encoding every cell by itself costs more than reading it, so the cells are encoded in blocks. A block is closed
    before its text can take much memory, and also when the read fails: had its cells been counted one by one, the
    limit would have been reported before that failure."""

    LIMIT = 4 * 1024 * 1024
    BLOCK = 128 * 1024  # characters; JSON takes up to 12 bytes for one
    CELL = 256  # stands for a cell's keys, numbers and style

    def __init__(self, response):
        self.cells = response["cells"]
        self.bytes = len(encoded(response))  # encoded() writes ASCII
        self.counted = self.waiting = 0
        self.check()

    def check(self):
        require(self.bytes <= self.LIMIT, "READ_LIMIT", "Read response exceeds 4 MiB; request a smaller range")

    def add(self, cell, attached):
        self.cells.append(cell)
        self.waiting += self.CELL + len(cell["source"]) + len(cell["display"])
        if isinstance(cell["value"], str):  # a number format can hide it from the display
            self.waiting += len(cell["value"])
        if "error" in cell:  # the message can repeat another cell's text
            self.waiting += len(cell["error"])
        # Links, comments and text runs can be long as well, and few cells have them.
        if attached or self.waiting >= self.BLOCK:
            self.count()

    def count(self):
        block = self.cells[self.counted:]
        if block:
            # The response already holds the list's brackets; a comma joins the block to the cells before it.
            self.bytes += len(encoded(block)) - 2 + bool(self.counted)
            self.counted, self.waiting = len(self.cells), 0
            self.check()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind is None or issubclass(kind, Exception):
            self.count()


def _apply_display(entry, value, eff_style, has_default):
    """Populate display, value, value_kind, and effective_style (including section text_color)."""
    text, section_color = display_with_style(value, eff_style)
    if section_color is not None:
        eff_out = dict(eff_style)
        eff_out["text_color"] = section_color
        entry["effective_style"] = eff_out
    elif has_default:
        entry["effective_style"] = eff_style
    entry.update(value=value, display=text, calculation="current")
    if isinstance(value, Temporal):
        entry["value_kind"] = value.kind


def interchange_text(value):
    if type(value) is float:
        return str(int(value)) if value.is_integer() and abs(value) <= 9_007_199_254_740_991 else repr(value)
    return display(value, {})


def copied_formula(source, rows, cols):
    """Copy/fill/paste offset; with none, even text no transform can read copies as is."""
    return translate(source, rows, cols) if rows or cols else source


def unmaintained(source, style):
    """A formula a structural edit could not read, marked so it is never calculated against moved cells."""
    return {"source": source, "kind": "unmaintained", "style": json.loads(style)}


def unmaintained_report(marked):
    """Receipt fields for the (sheet name, row, col) locations a structural edit marked unmaintained."""
    if not marked:
        return {}
    return {"unmaintained": [{"sheet": name, "cell": address(row, col)} for name, row, col in marked[:100]],
            "unmaintained_count": len(marked)}


def input_signature(item):
    if item is None or (item["kind"] == "auto" and item["source"] == ""):
        return None
    return item["kind"], item["source"]


def schema_signature(db):
    return [(row[0], row[1], row[2]) for row in db.execute(
        "SELECT type,name,sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name")]


def expected_schema(source=SCHEMA):
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(source)
        return schema_signature(db)
    finally:
        db.close()


EXPECTED_SCHEMA = expected_schema()
EXPECTED_SCHEMA3 = expected_schema(SCHEMA+METADATA_SCHEMA)
BASE_SCHEMA18 = cell_values.base_schema(SCHEMA+METADATA_SCHEMA)
EXPECTED_SCHEMA18 = expected_schema(BASE_SCHEMA18)


class WorkbookStream:
    """One workbook state read from a private snapshot (see Workbook.stream_workbook). Iterating yields each sheet's
    name and an iterator over its cells; `state` is the workbook state it holds and `native` the native catalog
    (names, bindings, other omitted objects) for the export report."""

    def __init__(self, db, state, catalog, native):
        self.db, self.state, self.catalog, self.native = db, state, catalog, native
        self._rows = weakref.WeakSet()  # one unfinished sheet's cursor would keep the snapshot file open
        from . import attachments, fixed_arrays
        self.fixed_arrays = fixed_arrays.catalog(db)
        from .geometry_interchange import read_sheet_geometry
        from .xlsx_tables import collect_export_catalog
        self.geometries = [read_sheet_geometry(db, identity) for identity, _ in catalog]
        self.export_catalog = collect_export_catalog(db, catalog)
        if attachments.has_table(db):
            att_sheets = {sid for (sid,) in db.execute("SELECT DISTINCT sheet_id FROM dh_cell_attachments")}
        else:
            att_sheets = set()
        self._att_sheets = att_sheets
        self.sheet_has_attachments = [identity in att_sheets for identity, _ in catalog]
        # Formulas store sheet identities; one search finds which of them a source mentions.
        self._identities = re.compile("|".join(re.escape(identity) for identity, _ in catalog))

    def close(self):
        """Release the cursors of sheets left half read, as a cancelled export leaves them."""
        for rows in list(self._rows): rows.close()

    def __iter__(self):
        for identity, name in self.catalog:
            yield name, self._cells(identity, name)

    def _iter_sheet_attachments_grouped(self, sheet):
        """Yield ((row, col), {kind: payload}) in ascending (row, col) order for one sheet."""
        cur_coord = None
        cur_map = {}
        for row, col, kind, payload in self.db.execute(
            "SELECT row, col, kind, payload FROM dh_cell_attachments WHERE sheet_id=? ORDER BY row, col, kind",
            (sheet,),
        ):
            coord = (row, col)
            if cur_coord is not None and coord != cur_coord:
                yield cur_coord, cur_map
                cur_map = {}
            cur_coord = coord
            cur_map[kind] = json.loads(payload)
        if cur_coord is not None:
            yield cur_coord, cur_map

    def _build_cell(self, row, col, source, kind, style):
        item = typed({"source": source, "kind": kind, "style": stored_style(style)})
        cell = {"row": row, "col": col, "source": source, "kind": item["kind"], "style": item["style"]}
        if item["kind"] == "formula":
            # Most formulas name no sheet; the rest are renamed exactly as read_workbook renames them.
            # A source no transform can read keeps the identity as stored; the exporter reports it as untokenizable.
            for identity, name in (self.catalog if self._identities.search(source) else ()):
                if identity not in cell["source"]: continue
                try: cell["source"] = rename_sheet_references(cell["source"], identity, name)
                except FormulaError: pass
        elif item["kind"] == "error":
            cell.update(value=None, display=item["source"], error=item["source"], calculation="current")
        elif item["kind"] not in EVALUATED:
            cell.update(value=item["value"], calculation="current")
            if isinstance(item["value"], Temporal): cell["value_kind"] = item["value"].kind
        return cell

    def _cells(self, sheet, sheet_name):
        rows = self.db.execute("SELECT row,col,source,kind,style FROM cells WHERE sheet_id=? ORDER BY row,col", (sheet,))
        self._rows.add(rows)
        if sheet not in self._att_sheets:
            for row, col, source, kind, style in rows:
                yield self._build_cell(row, col, source, kind, style)
            return
        from . import attachments
        att_iter = self._iter_sheet_attachments_grouped(sheet)
        next_att = next(att_iter, None)
        for row, col, source, kind, style in rows:
            coord = (row, col)
            while next_att is not None and next_att[0] < coord:
                att_coord, att_map = next_att
                blank_cell = {"row": att_coord[0], "col": att_coord[1], "source": "", "kind": "blank",
                              "style": {}, "value": None, "calculation": "current"}
                if attachments.attach_to_cell(blank_cell, att_map, preview=False, full_text_len=0):
                    yield blank_cell
                next_att = next(att_iter, None)
            cell = self._build_cell(row, col, source, kind, style)
            if next_att is not None and next_att[0] == coord:
                text_len = len(cell["value"]) if cell["kind"] == "text" and isinstance(cell.get("value"), str) else 0
                attachments.attach_to_cell(cell, next_att[1], preview=False, full_text_len=text_len)
                next_att = next(att_iter, None)
            yield cell
        while next_att is not None:
            att_coord, att_map = next_att
            blank_cell = {"row": att_coord[0], "col": att_coord[1], "source": "", "kind": "blank",
                          "style": {}, "value": None, "calculation": "current"}
            if attachments.attach_to_cell(blank_cell, att_map, preview=False, full_text_len=0):
                yield blank_cell
            next_att = next(att_iter, None)


_SKIP_SQLITE_CODES = {
    sqlite3.SQLITE_BUSY,
    sqlite3.SQLITE_LOCKED,
    sqlite3.SQLITE_READONLY,
    sqlite3.SQLITE_FULL,
}


def _is_skip_sqlite_error(error: sqlite3.Error) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        return (code & 255) in _SKIP_SQLITE_CODES
    text = str(error).lower()
    return any(word in text for word in ("locked", "busy", "readonly", "read-only", "full"))


class CellReader:
    """Cell and sheet lookups shared by a workbook and a calculation reader."""

    @property
    def fixed_arrays(self):
        if getattr(self, "_tx_fixed_arrays", None) is not None:
            return self._tx_fixed_arrays
        if getattr(self, "_fixed_arrays", None) is None:
            from .fixed_arrays import catalog
            self._fixed_arrays = catalog(self.db)
        return self._fixed_arrays

    def sheet(self, sheet):
        require(isinstance(sheet,str) and bool(sheet), "INVALID_ARGUMENT", "Sheet must be a nonempty name or ID")
        row = self.db.execute("SELECT id FROM sheets WHERE id=? OR name=? COLLATE NOCASE", (sheet, sheet)).fetchone()
        require(row is not None, "SHEET_NOT_FOUND", "Sheet does not exist", 404)
        return row[0]

    def sheet_order(self):
        return [(row[0], row[1]) for row in self.db.execute("SELECT id, name FROM sheets ORDER BY position, id")]

    def raw(self, sheet, row, col):
        data = self.db.execute("SELECT source,kind,style FROM cells WHERE sheet_id=? AND row=? AND col=?", (sheet, row, col)).fetchone()
        if data is None:
            return None
        try:
            return {"source": data[0], "kind": data[1], "style": stored_style(data[2])}
        except (ValueError, TypeError) as error:
            raise EngineError("INVALID_INPUT", "Invalid externally stored cell metadata") from error

    def is_row_hidden(self, sheet, row, *, include_manual_hidden=False):
        """Hidden-row visibility hook for SUBTOTAL (101–111) and AGGREGATE (options 1, 3, 5, 7)."""
        if not include_manual_hidden:
            return False
        from .geometry import is_row_manually_hidden, sheet_hidden_row_intervals
        if getattr(self, "_in_mutation", False):
            intervals = sheet_hidden_row_intervals(self.db, sheet)
        else:
            cache = getattr(self, "_hidden_rows_cache", None)
            if cache is None:
                cache = self._hidden_rows_cache = {}
            intervals = cache.get(sheet)
            if intervals is None:
                intervals = cache[sheet] = sheet_hidden_row_intervals(self.db, sheet)
        return is_row_manually_hidden(intervals, row)

    def resolve_name(self, ident, sheet_id):
        """Resolve a defined name (sheet-scoped on ``sheet_id`` first, then workbook-scoped)."""
        from .names import index_for_evaluation
        if getattr(self, "_in_mutation", False):
            index = index_for_evaluation(self.db)
        else:
            index = getattr(self, "_names_cache", None)
            if index is None:
                index = self._names_cache = index_for_evaluation(self.db)
        lowered = ident.lower()
        found = index.get((sheet_id, lowered))
        if found is not None:
            return found
        return index.get((None, lowered))

    def resolve_table(self, table_name, sheet_id, current_cell=None):
        """Resolve a ``sheet_table`` by name, or implicitly by ``current_cell`` when ``table_name is None``."""
        from .sheet_tables import index_for_evaluation
        if getattr(self, "_in_mutation", False):
            by_name, by_sheet = index_for_evaluation(self.db)
        else:
            cached = getattr(self, "_tables_cache", None)
            if cached is None:
                cached = self._tables_cache = index_for_evaluation(self.db)
            by_name, by_sheet = cached
        if table_name is not None:
            return by_name.get(table_name.lower())
        if current_cell is None:
            return None
        csheet, crow, ccol = current_cell
        for tbl in by_sheet.get(csheet, ()):
            if tbl["r1"] <= crow <= tbl["r2"] and tbl["c1"] <= ccol <= tbl["c2"]:
                return tbl
        return None


def _is_formula_item(item) -> bool:
    if item is None:
        return False
    kind = item.get("kind")
    if kind == "formula":
        return True
    if kind == "auto":
        src = item.get("source")
        return isinstance(src, str) and src.startswith("=")
    return False


class Workbook(CellReader):
    def __init__(self, path, create=False, readonly=False, handler=None, *, cancel_event=None, repair=False, approved_code=(), store=True, clock_source=None, opening_deadline=None):
        create, readonly, store = boolean(create, "create"), boolean(readonly, "readonly"), boolean(store, "store")
        from .workbook_code import approval_store
        self.approved_code=approval_store(approved_code)
        self.path = native_path(path, create=create)
        self.readonly, self.handler = readonly, handler
        self.repair=boolean(repair,'repair')
        self.store = None
        self._clock_source = clock_source
        self.session = SessionCalculationStore(clock_source=clock_source)
        self._total_formulas: int | None = 0 if create else None
        self._stored_counts: tuple[int, int] | None = (0, 0) if create else None
        self._stored_counts_gen: int = 0
        self._last_flush_partial: bool = False
        self._tx_structural: bool = False
        self._in_mutation: bool = False
        self._hidden_rows_cache: dict[str, tuple] = {}
        self._hidden_rows_changed: bool = False
        self._source_formulas = {}  # See live_sources._exposed
        # What other programs changed in sources and views since DataHorizon last committed. See saved_views.
        self.outside_checked, self.outside_changes = False, None
        self.altered_views, self.view_issues = frozenset(), None
        self.view_reviews, self.view_work = OrderedDict(), {}
        self.data_marks, self.commit_roots, self.large_edit = {}, None, False  # See view_reads.mark
        self.arrays_known = None  # The state for which every array has its size
        self._names_cache = None
        self._tables_cache = None
        self._catalog_changed: bool = False
        self._upgraded_calc: bool = False
        self.changes = {}
        self._cell_change_count = 0
        self.pending = {}
        self._temp_store_dir = None
        self.verified = False
        self.distrusted = False
        self.store_skips = 0
        self.copied_states = []  # The state that each running private copy reads. Such a copy starts again when the file changes.
        self._marks = None      # (revision, store generation, file change counter) while known to match self.version
        self._marks_at = None   # the connection's total_changes when _marks was last taken or found unavailable
        self.relational_issues=[]
        self.pending_tables={};self.table_record_keys=set();self.table_field_changes=set()
        self.table_schema_keys=set();self.relational_before={}
        self.lock = threading.RLock()
        self.undo, self.redo = [], []
        self.index = None
        self._needs_mark = False
        self.unserved = set()
        self._calculators = []
        self._spill_candidates: dict[str, dict[tuple[int, int], bool]] = {}
        self._spill_candidates_loaded = False
        self.unverified_records=set()
        self.worker = None
        self._calculation_jobs=None
        self._chart_jobs=None
        self._operation_jobs=None
        self._query_jobs=None
        self._scans=weakref.WeakSet()  # cursors handed to lazy readers; see _lazy
        self.cancel_event=None
        self.structure_before_image=None
        self._read_cancel_event=cancel_event
        self.epoch = str(uuid.uuid4())
        created_identity = None
        if create:
            # Exclusive creation never truncates an existing workbook.
            created_identity = _reserve_destination(self.path)
        require(self.path.is_file(), "NOT_FOUND", "Workbook file does not exist", 404)
        current=self.path.stat()
        require(bool(current.st_ino),"FILE_IDENTITY_UNAVAILABLE","This filesystem cannot identify an open native workbook",409)
        self.file_identity=(current.st_dev,current.st_ino)
        self._opening_deadline=time.monotonic()+5 if opening_deadline is None else opening_deadline
        self.db = None
        try:
            self.db = sqlite3.connect(self.path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"),
                                      uri=True, isolation_level=None, check_same_thread=False, timeout=1)
            _verify_destination(self.path,created_identity)
            if create:
                # Keep common 1-KiB Text records inline in WITHOUT ROWID leaves.
                # At SQLite's 4-KiB default these spill to an overflow page per
                # cell, multiplying file size and native validation reads.
                self.db.execute("PRAGMA page_size=8192")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA temp_store=FILE")
            if create:
                from . import relational
                # One transaction: outside of it, every table would wait for the disk four times.
                self.db.executescript("BEGIN IMMEDIATE;" + SCHEMA + METADATA_SCHEMA + relational.SCHEMA)
                CalculationStore.create(self.db, "main")
                self.db.execute("INSERT INTO dh_meta VALUES(1,9,?,0)", (str(uuid.uuid4()),))
                self.db.execute("INSERT INTO sheets VALUES(?,?,0)", (str(uuid.uuid4()), "Sheet1"))
                init_store = CalculationStore(self.db, "main")
                init_store.set_sheets_digest(sheets_digest(self.db))
                init_store.set_calculation_version(CALCULATION_VERSION)
                self.db.execute("COMMIT")
                if opening_deadline is None:
                    self._opening_deadline=time.monotonic()+5  # This limits the checks below, not a slow disk.
            self.verify_file()
            open_verdict = None
            version_mismatch = False
            self.db.execute("BEGIN")
            try:
                self.version = self.data_version()
                self.verify_file()
                with sql_deadline(self.db,self._opening_deadline,cancel_event=cancel_event):
                    self.validate()
                    if create:
                        self._spill_candidates = {}
                        self._spill_candidates_loaded = True
                    else:
                        self._spill_candidates = {}
                        self._spill_candidates_loaded = False
                    require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Operation cancelled", 409)
                    check_integrity(self.db,self._opening_deadline)
                    meta_row = self.db.execute("SELECT workbook_id,format_version FROM dh_meta").fetchone()
                    self.id, format_version = meta_row[0], meta_row[1]
                    self.verify_file()
                if store and format_version >= 9:
                    main_store = CalculationStore(self.db, "main")
                    version_mismatch = main_store.calculation_version() != CALCULATION_VERSION
                    open_verdict = compare(main_store, self.db, self._opening_deadline)
            finally:
                try: self.db.execute("ROLLBACK")
                except sqlite3.Error: pass
            del self._opening_deadline
            _verify_destination(self.path,created_identity)
            if store:
                if format_version >= 9:
                    if not self.readonly:
                        self.store = CalculationStore(self.db, "main")
                        if open_verdict is None:
                            def _empty_and_stamp():
                                self.store.empty()
                                self.store.set_calculation_version(CALCULATION_VERSION)
                            if not self.store_write(_empty_and_stamp):
                                self.distrusted = True
                        else:
                            self.verified = True
                            if version_mismatch or open_verdict.sheets_changed or open_verdict.changed:
                                def _repair_open():
                                    if open_verdict.sheets_changed or open_verdict.changed:
                                        apply_verdict(self.store, self.db, open_verdict)
                                    if version_mismatch:
                                        self.store.clear_results()
                                        self.store.set_calculation_version(CALCULATION_VERSION)
                                if not self.store_write(_repair_open):
                                    self.distrusted = True
                    else:
                        self._open_temp_store()
                        if open_verdict is not None:
                            self.verified = True
                            def _copy_and_apply():
                                for table in reversed(CALC_TABLES):
                                    self.db.execute(f"DELETE FROM dhcalc.{table}")
                                for table in CALC_TABLES:
                                    self.db.execute(f"INSERT INTO dhcalc.{table} SELECT * FROM main.{table}")
                                if open_verdict.sheets_changed or open_verdict.changed:
                                    apply_verdict(self.store, self.db, open_verdict)
                                if version_mismatch:
                                    self.store.clear_results()
                                    self.store.set_calculation_version(CALCULATION_VERSION)
                            if not self.store_write(_copy_and_apply):
                                self.distrusted = True
                else:
                    self._open_temp_store()
        except Exception:
            if self.db is not None:
                self.db.close()
            self._close_temp_store(detach=False)
            # A pathname check followed by unlink can race with replacement by
            # another process. Preserve failed destinations for inspection.
            raise

    def _open_temp_store(self):
        temp_dir = tempfile.mkdtemp(prefix="dhcalc-")
        self._temp_store_dir = temp_dir
        # A session dropped without close() still removes its directory, at collection or interpreter exit.
        self._temp_store_cleanup = weakref.finalize(self, shutil.rmtree, temp_dir, True)
        calc_path = Path(temp_dir) / "calc.sqlite"
        self.db.execute("ATTACH DATABASE ? AS dhcalc", (str(calc_path),))
        self.db.execute("BEGIN")
        try:
            CalculationStore.create(self.db, "dhcalc")
            temp_store = CalculationStore(self.db, "dhcalc")
            temp_store.set_sheets_digest(sheets_digest(self.db))
            temp_store.set_calculation_version(CALCULATION_VERSION)
            self.db.execute("COMMIT")
        except Exception:
            if self.db.in_transaction:
                try: self.db.execute("ROLLBACK")
                except sqlite3.Error: pass
            raise
        self.store = CalculationStore(self.db, "dhcalc")

    def _close_temp_store(self, *, detach=True):
        if self._temp_store_dir is not None:
            if self.worker is not None:
                self.worker.release_private_store()
            if detach and self.db is not None:
                try: self.db.execute("DETACH DATABASE dhcalc")
                except sqlite3.Error: pass
            self._temp_store_cleanup()
            self._temp_store_dir = None

    def upgrade_calculation(self):
        """Upgrade a writable workbook below format 9 to format 9 inside the current commit transaction."""
        from . import relational
        relational.ensure_version(self, 9)
        CalculationStore.create(self.db, "main")
        main_store = CalculationStore(self.db, "main")
        main_store.set_sheets_digest(sheets_digest(self.db))
        main_store.set_calculation_version(CALCULATION_VERSION)
        if self.store is not None:
            self.store = main_store
        self._upgraded_calc = True

    def ensure_v10(self):
        """Transactionally upgrade a writable workbook to native format 10 (creating v9 calc tables if < 9)."""
        version = self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        if version < 9:
            self.upgrade_calculation()
        if version < 10:
            self.db.execute("UPDATE dh_meta SET format_version=10")

    def ensure_v11(self):
        """Transactionally upgrade a writable workbook to native format 11 (wider cell styles & sheet_styles)."""
        version = self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        if version < 10:
            self.ensure_v10()
        if version < 11:
            self.db.execute("UPDATE dh_meta SET format_version=11")

    def ensure_v12(self):
        """Transactionally upgrade a writable workbook to native format 12 (custom number formats)."""
        version = self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        if version < 11:
            self.ensure_v11()
        if version < 12:
            self.db.execute("UPDATE dh_meta SET format_version=12")

    def ensure_v13(self):
        """Transactionally upgrade a writable workbook to native format 13 (error literals, formula names, sheet tables & AutoFilter)."""
        version = self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        if version < 12:
            self.ensure_v12()
        if version < 13:
            self.db.execute("UPDATE dh_meta SET format_version=13")

    def ensure_v14(self):
        """Transactionally upgrade a writable workbook to native format 14 (cell attachments: hyperlinks, comments, rich text)."""
        version = self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        if version < 13:
            self.ensure_v13()
        if version < 14:
            from . import attachments
            self.db.execute(attachments.SCHEMA)
            self.db.execute("UPDATE dh_meta SET format_version=14")

    def ensure_v15(self):
        """Transactionally upgrade a writable workbook to native format 15 (data validation rules in dh_objects)."""
        version = self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        if version < 14:
            self.ensure_v14()
        if version < 15:
            self.db.execute("UPDATE dh_meta SET format_version=15")

    def ensure_v16(self):
        self.ensure_v15()
        self.db.execute("UPDATE dh_meta SET format_version=16 WHERE format_version<16")

    def ensure_v17(self):
        self.ensure_v16()
        self.db.execute("UPDATE dh_meta SET format_version=17 WHERE format_version<17")

    def ensure_v18(self):
        """Transactionally upgrade a writable workbook to native format 18 (typed cell values for live views)."""
        self.ensure_v17()
        if self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 18:
            with sql_deadline(self.db, self.deadline, cancel_event=self.cancel_event):
                cell_values.upgrade(self.db)
            self.db.execute("UPDATE dh_meta SET format_version=18")

    def touched_blocks(self):
        """Set of (sheet_id, block) pairs touched by cell edits in the current mutation."""
        return {
            (key[0], (key[1] - 1) // BLOCK_ROWS)
            for key in self.changes
            if key[0] not in _NON_CELL_CHANGE_KEYS
        }

    def calculation_roots(self, cells):
        """Keep roots for stored readers and for edited entries to unlink after commit."""
        if self.worker is not None:
            if self.index is not None:
                sheets = {sheet for sheet, _, _ in cells}
                referenced = {sheet for sheet in sheets if self.index.has_readers_on(sheet)}
                cells = (key for key in cells if key[0] in referenced or key in self.index)
            elif not self.store.has_precedents():
                return []
        return [(sheet, row, col, row, col) for sheet, row, col in cells]

    def store_write(self, work) -> bool:
        """Run work in a non-waiting transaction against self.store; returns False if skipped."""
        if self.store is None:
            return False
        if self.db.in_transaction:
            self.store_skips += 1
            return False
        if self.store.schema != "main":
            # A temporary store is this session's own file: writing it leaves the workbook's marks as they were.
            tracked = self._marks_at == self.db.total_changes
            self.db.execute("BEGIN")
            try:
                if self.data_version() != self.version:
                    self.db.execute("ROLLBACK")
                    self.store_skips += 1
                    return False
                work()
                self.store.advance()
                self.db.execute("COMMIT")
                if tracked:
                    self._marks_at = self.db.total_changes
                return True
            except sqlite3.Error as error:
                if self.db.in_transaction:
                    try: self.db.execute("ROLLBACK")
                    except sqlite3.Error: pass
                if _is_skip_sqlite_error(error):
                    self.store_skips += 1
                    return False
                raise
            except Exception:
                if self.db.in_transaction:
                    try: self.db.execute("ROLLBACK")
                    except sqlite3.Error: pass
                raise
        if self.copied_states and self.state() in self.copied_states:
            self.store_skips += 1  # As with any other reader. The results are stored after the copy.
            return False
        # The marks follow this session's own results-only commit when they were current going in.
        tracked = self._marks is not None and self._marks_at == self.db.total_changes
        self.db.execute("PRAGMA busy_timeout=0")
        try:
            try:
                self.db.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as error:
                if _is_skip_sqlite_error(error):
                    self.store_skips += 1
                    return False
                raise
            try:
                if self.data_version() != self.version:
                    self.db.execute("ROLLBACK")
                    self.store_skips += 1
                    return False
                work()
                # Exactly one count per results-only commit: see _results_only.
                self.store.advance()
                self.db.execute("COMMIT")
                if tracked:
                    revision, generation, counter = self._marks
                    self._marks = revision, generation + 1, (counter + 1) % (1 << 32)
                    self._marks_at = self.db.total_changes
                return True
            except sqlite3.Error as error:
                if self.db.in_transaction:
                    try: self.db.execute("ROLLBACK")
                    except sqlite3.Error: pass
                if _is_skip_sqlite_error(error):
                    self.store_skips += 1
                    return False
                raise
            except Exception:
                if self.db.in_transaction:
                    try: self.db.execute("ROLLBACK")
                    except sqlite3.Error: pass
                raise
        finally:
            self.db.execute("PRAGMA busy_timeout=1000")

    def verify_file(self):
        _verify_destination(self.path,self.file_identity)

    def start_calculation_worker(self):
        from .calculation_worker import CalculationWorker
        with self.lock:
            if self.worker is None and self.store is not None:
                # Prepare verified writable workbooks before publishing the service
                # handle. Otherwise the first tile or first edit pays for every
                # stored dependency while holding the interactive request lock.
                if (self.index is None and self.verified and not self.readonly
                        and not self.distrusted and self.store.has_precedents()):
                    self.ready(settle=False)
                worker = CalculationWorker(self)
                worker.start()
                self.worker = worker

    def close(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None
        if self._query_jobs is not None:self._query_jobs.close()
        if self._operation_jobs is not None:self._operation_jobs.close()
        if self._calculation_jobs is not None:self._calculation_jobs.close()
        if self._chart_jobs is not None:self._chart_jobs.close()
        with self.lock:
            for cursor in list(self._scans):cursor.close()
            self._scans.clear()  # closing twice is allowed
            self.db.close()
            self._close_temp_store(detach=False)

    def ensure_metadata(self):
        if self.db.execute('SELECT format_version FROM dh_meta').fetchone()[0]<3:
            self.db.execute(METADATA_SCHEMA);self.db.execute('UPDATE dh_meta SET format_version=3')

    def calculation_jobs(self):
        if self._calculation_jobs is None:
            from .calculation_jobs import CalculationJobs
            self._calculation_jobs=CalculationJobs(self)
        return self._calculation_jobs

    def chart_jobs(self):
        with self.lock:
            if self._chart_jobs is None:
                from .chart_jobs import ChartJobs
                self._chart_jobs=ChartJobs(self)
            return self._chart_jobs

    def query_jobs(self):
        with self.lock:
            if self._query_jobs is None:
                from .query_jobs import QueryJobs
                self._query_jobs=QueryJobs(self)
            return self._query_jobs

    def operation_jobs(self):
        if self._operation_jobs is not None:return self._operation_jobs
        with self.lock:
            if self._operation_jobs is None:
                from .operation_jobs import OperationJobs
                self._operation_jobs=OperationJobs(self)
            return self._operation_jobs

    def check_operation(self):
        require(self.cancel_event is None or not self.cancel_event.is_set(),"CANCELLED","Cancellation confirmed before commit",409)
        require(time.monotonic()<=self.deadline,"TIMEOUT","Operation exceeded its time budget")

    def validate(self, db=None, *, deadline=None):
        db = self.db if db is None else db
        deadline = getattr(self,"_opening_deadline",time.monotonic()+5) if deadline is None else deadline
        with sql_deadline(db,deadline,cancel_event=self._read_cancel_event):
            signature=schema_signature(db)
            reserved=[row for row in signature if row[1] in {entry[1] for entry in EXPECTED_SCHEMA18}]
            require(signature in (EXPECTED_SCHEMA,EXPECTED_SCHEMA3) or reserved in (EXPECTED_SCHEMA3,EXPECTED_SCHEMA18),
                    "SCHEMA_CHANGED", "Unsupported schema. Reopen a compatible native workbook; no repair was attempted", 409)
            meta = db.execute("SELECT format_version,revision,workbook_id FROM dh_meta WHERE singleton=1").fetchall()
            require(len(meta) == 1 and meta[0][0] in range(1, MAX_NATIVE_FORMAT + 1) and type(meta[0][1]) is int and meta[0][1] >= 0,
                    "FORMAT_VERSION", "Unsupported or invalid native format", 409)
            if meta[0][0]>=4:
                from . import relational
                registered,altered=relational.validate_schema(db,signature,BASE_SCHEMA18 if meta[0][0]>=18 else SCHEMA+METADATA_SCHEMA)
                if db is self.db:self.altered_views=altered
                issues=relational.validate_data(db,registered,deadline,repair=self.repair)
                if db is self.db:self.relational_issues=issues  # A copy can be older than the open workbook.
            else:
                require(signature == (EXPECTED_SCHEMA3 if meta[0][0]==3 else EXPECTED_SCHEMA),"FORMAT_VERSION","Native schema/version mismatch",409)
            if meta[0][0]>=3:
                from . import geometry
                from .metadata import validate
                row_limit = geometry.MAX_DH_OBJECTS_V15 if meta[0][0] >= 15 else geometry.MAX_DH_OBJECTS_V10 if meta[0][0] >= 10 else geometry.MAX_DH_OBJECTS_V3
                byte_limit = geometry.MAX_DH_OBJECTS_BYTES_V15 if meta[0][0] >= 15 else geometry.MAX_DH_OBJECTS_BYTES
                record_count=record_cells=chart_count=merge_count=val_count=total_object_bytes=0;chart_ids=set();val_ids=set();cf_ids=set()
                def _reject_constant(token):
                    raise ValueError(f"Non-standard JSON constant: {token}")
                for count,(namespace,identifier,payload_type,raw_bytes,payload) in enumerate(db.execute(
                        "SELECT namespace,id,typeof(payload),length(CAST(payload AS BLOB)),substr(payload,1,1048577) FROM dh_objects"),1):
                    require(count<=row_limit and time.monotonic()<=deadline,"LIMIT","Native metadata exceeds validation bounds")
                    require(payload_type=="text","INVALID_FORMAT","Native metadata payload must be Text",409)
                    require(raw_bytes<=1024*1024,"LIMIT","Native metadata payload exceeds 1 MiB")
                    total_object_bytes+=raw_bytes
                    require(total_object_bytes<=byte_limit,"LIMIT",f"Native metadata exceeds {byte_limit // (1024 * 1024)} MiB")
                    try:
                        value=json.loads(payload,parse_constant=_reject_constant)
                    except (ValueError,TypeError,RecursionError) as error:
                        raise EngineError("INVALID_FORMAT","Invalid native metadata JSON",409) from error
                    if namespace in ("presentation","list"):validate(namespace,identifier,value,format_version=meta[0][0])
                    elif namespace=="chart":
                        require(meta[0][0]>=8,"INVALID_FORMAT","Charts require native format 8",409)
                        from .charts import validate_stored
                        validate_stored(value);require(isinstance(identifier,str) and identifier!="","INVALID_FORMAT","Invalid chart identity",409);chart_count+=1
                        # Managed operations address a chart by ID alone, so an ID must name one chart in the workbook.
                        require(identifier not in chart_ids,"INVALID_FORMAT","Chart identity is stored on more than one sheet",409);chart_ids.add(identifier)
                    elif namespace==geometry.MERGE_NAMESPACE:
                        require(meta[0][0]>=10,"INVALID_FORMAT","Merged cells require native format 10",409)
                        require(identifier==geometry.MERGE_ID,"INVALID_FORMAT","Invalid merged range object identity",409)
                        validated_merges=geometry.validate_merges(value)
                        merge_count+=len(validated_merges["ranges"])
                    elif namespace==geometry.SHEET_PROPS_NAMESPACE:
                        require(meta[0][0]>=10,"INVALID_FORMAT","Sheet properties require native format 10",409)
                        require(identifier==geometry.SHEET_PROPS_ID,"INVALID_FORMAT","Invalid sheet properties identity",409)
                        geometry.validate_sheet_properties(value)
                    elif namespace==SHEET_STYLES_NAMESPACE:
                        require(meta[0][0]>=11,"INVALID_FORMAT","Sheet default styles require native format 11",409)
                        require(identifier==SHEET_STYLES_ID,"INVALID_FORMAT","Invalid sheet styles identity",409)
                        validate_sheet_styles(value)
                        if sheet_styles_needs_v12(value):
                            require(meta[0][0]>=12,"INVALID_FORMAT","Custom number formats require native format 12",409)
                    elif namespace=="sheet_table":
                        require(meta[0][0]>=13,"INVALID_FORMAT","Sheet tables require native format 13",409)
                        from .sheet_tables import validate_sheet_table
                        validate_sheet_table(value,expected_id=identifier)
                    elif namespace=="auto_filter":
                        require(meta[0][0]>=13,"INVALID_FORMAT","AutoFilter requires native format 13",409)
                        from .sheet_tables import AUTO_FILTER_ID, validate_auto_filter
                        require(identifier==AUTO_FILTER_ID,"INVALID_FORMAT","Invalid AutoFilter identity",409)
                        validate_auto_filter(value)
                    elif namespace=="fixed_arrays":
                        from . import fixed_arrays
                        require(meta[0][0]>=fixed_arrays.FORMAT_VERSION and identifier==fixed_arrays.ID,
                                "INVALID_FORMAT","Invalid fixed array metadata",409)
                        # Validate geometry and inputs together after all merge objects are checked.
                    elif namespace=="conditional_formatting":
                        from . import conditional_formats as cf
                        require(meta[0][0]>=16 and identifier==cf.ID and raw_bytes<=cf.MAX_BYTES,
                                "INVALID_FORMAT","Invalid conditional format metadata",409)
                        try:
                            cf.validate(value, cf_ids)
                        except (EngineError, TypeError, ValueError) as error:
                            raise EngineError("INVALID_FORMAT","Invalid conditional format rules",409) from error
                    elif namespace=="data_validation":
                        require(meta[0][0]>=15,"INVALID_FORMAT","Data validation requires native format 15",409)
                        from . import validations
                        require(identifier==validations.OBJECT_ID,"INVALID_FORMAT","Invalid data validation identity",409)
                        require(raw_bytes<=validations.MAX_PAYLOAD_BYTES,"LIMIT","Sheet data validation metadata exceeds 512 KiB")
                        validated_val=validations.validate_sheet_payload(value,check_bytes=False)
                        for rule in validated_val["rules"]:
                            rid=rule["id"]
                            require(rid not in val_ids,"INVALID_FORMAT",f"Duplicate validation rule id across sheets: {rid}",409)
                            val_ids.add(rid)
                            val_count+=1
                            require(val_count<=validations.MAX_RULES_PER_WORKBOOK,"LIMIT",f"Workbook exceeds {validations.MAX_RULES_PER_WORKBOOK:,} data validation rules")
                    else:
                        require(namespace=="records","INVALID_FORMAT","Unknown native metadata")
                        from .records import validate as validate_records
                        validate_records(value)
                        from .metadata import name
                        name(identifier);record_count+=1;spec=value["spec"];record_cells+=(spec["r2"]-spec["r1"]+1)*(spec["c2"]-spec["c1"]+1)
                require(record_count<=16 and record_cells<=10000,"LIMIT","Declared record scopes exceed native bounds")
                require(chart_count<=64,"LIMIT","Stored charts exceed native bounds")
                require(merge_count<=geometry.MAX_MERGES_PER_WORKBOOK,"LIMIT","Stored merged ranges exceed native bounds")
                if meta[0][0] >= 13:
                    from .sheet_tables import validate_workbook_tables
                    validate_workbook_tables(db)
            require(valid_uuid(meta[0][2]) and (not hasattr(self,"id") or meta[0][2] == self.id),
                    "INVALID_FORMAT","Invalid or changed workbook identity",409)
            positions = set()
            for sheet_id,name,position in db.execute("SELECT id,name,position FROM sheets"):
                require(time.monotonic()<=deadline,"TIMEOUT","Workbook validation exceeded its time budget")
                require(valid_uuid(sheet_id) and type(position) is int and position>=0 and position not in positions,
                        "INVALID_FORMAT","Invalid sheet identity or display position",409)
                try:
                    self.check_name(name)
                except EngineError as error:
                    raise EngineError("INVALID_FORMAT","Invalid native sheet name",409) from error
                positions.add(position)
            require(bool(positions),"INVALID_FORMAT","Workbook must contain a sheet",409)
            if meta[0][0] >= 10:
                from . import geometry
                geometry.validate_visible_sheets(db)
            # Inspect stored cells once. Three independent scans of the native
            # WITHOUT ROWID table repeatedly fetched long-text overflow pages
            # even when no temporal inputs or invalid rows were present.
            if meta[0][0] < 12:
                rows=db.execute("""SELECT CASE WHEN kind IN ('date','time','datetime','unmaintained','error') THEN source END,kind,
                    CASE WHEN style<>'{}' AND (instr(style,'number_format')>0 OR instr(style,'custom')>0) THEN style END,
                    typeof(row)='integer' AND typeof(col)='integer'
                        AND row BETWEEN 1 AND ? AND col BETWEEN 1 AND ? AS coordinates_valid,
                    sheet_id IN (SELECT id FROM sheets) AS sheet_valid
                    FROM cells
                    WHERE kind IN ('date','time','datetime','unmaintained','error')
                        OR (style<>'{}' AND (instr(style,'number_format')>0 OR instr(style,'custom')>0))
                        OR typeof(row)<>'integer' OR typeof(col)<>'integer'
                        OR row NOT BETWEEN 1 AND ? OR col NOT BETWEEN 1 AND ?
                        OR sheet_id NOT IN (SELECT id FROM sheets)""",
                    (MAX_ROWS,MAX_COLS,MAX_ROWS,MAX_COLS))
            else:
                rows=db.execute("""SELECT CASE WHEN kind IN ('date','time','datetime','unmaintained','error') THEN source END,kind,NULL,
                    typeof(row)='integer' AND typeof(col)='integer'
                        AND row BETWEEN 1 AND ? AND col BETWEEN 1 AND ? AS coordinates_valid,
                    sheet_id IN (SELECT id FROM sheets) AS sheet_valid
                    FROM cells
                    WHERE kind IN ('date','time','datetime','unmaintained','error')
                        OR typeof(row)<>'integer' OR typeof(col)<>'integer'
                        OR row NOT BETWEEN 1 AND ? OR col NOT BETWEEN 1 AND ?
                        OR sheet_id NOT IN (SELECT id FROM sheets)""",
                    (MAX_ROWS,MAX_COLS,MAX_ROWS,MAX_COLS))
            for source,kind,cell_style,coordinates_valid,sheet_valid in rows:
                require(time.monotonic()<=deadline,"TIMEOUT","Workbook validation exceeded its time budget")
                require(coordinates_valid,"INVALID_FORMAT","Native cells require integer coordinates within the supported grid",409)
                require(sheet_valid,"INVALID_FORMAT","Native workbook contains orphaned cell references",409)
                if kind=="unmaintained":
                    require(meta[0][0]>=7,"INVALID_FORMAT","Unmaintained formulas require native format 7",409)
                    typed({"source":source,"kind":kind,"style":{}})
                elif kind=="error":
                    require(meta[0][0]>=13,"FORMAT_VERSION","Error-literal cells require native format 13",409)
                    require(isinstance(source,str) and source in CELL_ERRORS,"INVALID_FORMAT","Invalid stored error-literal value",409)
                elif kind in ("date","time","datetime"):
                    require(meta[0][0]>=2,"FORMAT_VERSION","Temporal inputs require native format 2",409)
                    typed({"source":source,"kind":kind,"style":{}})
                if cell_style is not None:
                    try:
                        parsed_style=json.loads(cell_style)
                    except (TypeError,ValueError) as error:
                        raise EngineError("INVALID_FORMAT","Invalid cell style JSON",409) from error
                    if isinstance(parsed_style,dict) and style_needs_v12(parsed_style):
                        require(meta[0][0]>=12,"INVALID_FORMAT","Custom number formats require native format 12",409)
            if meta[0][0]>=3:
                require(db.execute("PRAGMA foreign_key_check(dh_objects)").fetchone() is None,
                        "INVALID_FORMAT","Native metadata contains orphaned sheet references",409)
            if meta[0][0]>=14:
                from . import attachments
                attachments.validate_workbook(db,deadline)
            arrays = ()
            if meta[0][0] >= 17:
                from . import fixed_arrays
                arrays = fixed_arrays.validate_workbook(db, deadline)
            if db is self.db:
                self._fixed_arrays = arrays

    def data_version(self):
        return self.db.execute("PRAGMA data_version").fetchone()[0]

    def _calculation_marks(self):
        """(revision, store generation, file change counter) of a format 9 workbook, or None when they cannot be read.

        The caller holds a transaction; the SELECT takes its shared lock, so the header read that follows sees the
        same committed file. SQLite raises the change counter once for each committed transaction that changed the
        file, in the rollback-journal format this application writes; a file in another format gives None."""
        try:
            row = self.db.execute(
                "SELECT (SELECT revision FROM dh_meta), (SELECT generation FROM main.dh_calc_meta)").fetchone()
        except sqlite3.Error:
            return None
        if row is None or type(row[0]) is not int or type(row[1]) is not int:
            return None
        try:
            with open(self.path, "rb") as file:
                header = file.read(28)
        except OSError:
            return None
        if len(header) < 28 or header[18] != 1 or header[19] != 1:
            return None
        return row[0], row[1], int.from_bytes(header[24:28], "big")

    def _remember_marks(self):
        """Take the marks while the file is known to be as this session last saw it (data_version unmoved)."""
        self._marks, self._marks_at = None, self.db.total_changes
        try:
            self.db.execute("BEGIN")
            try:
                marks = self._calculation_marks()
                if marks is not None and self.data_version() == self.version:
                    self._marks = marks
            finally:
                self.db.execute("ROLLBACK")
        except sqlite3.Error:
            self._marks = None

    def _results_only(self, current):
        """True when every commit other sessions made since the marks were taken stored calculation results and
        nothing else: the revision is unmoved and the file changed exactly as many times as the store's generation
        rose. Such commits change no input, so the state token, Undo and validation stand. A managed commit moves the
        revision; a direct SQLite edit changes the file without raising the generation; either fails the test, as
        does anything this session wrote since the marks were taken."""
        base = self._marks
        if base is None or self._marks_at != self.db.total_changes:
            return False
        own = not self.db.in_transaction
        try:
            if own:
                self.db.execute("BEGIN")
            try:
                marks = self._calculation_marks()
                if marks is None or self.data_version() != current:
                    return False
                revision, generation, counter = marks
                risen = generation - base[1]
                if revision != base[0] or risen <= 0 or (counter - base[2]) % (1 << 32) != risen:
                    return False
                self._marks = marks
                return True
            finally:
                if own:
                    self.db.execute("ROLLBACK")
        except sqlite3.Error:
            return False

    def same_inputs(self, current):
        """Whether the file at this data_version has the inputs that this session knows. Nothing is validated for that.

        Another session can have stored results. The inputs are what they were: keep the state token and Undo, and read the
        store's rows again, since that session may have added, deleted or finished them."""
        if current == self.version:
            return True
        if not self._results_only(current):
            return False
        self.version = current
        if self.store is not None and self.store.schema == "main":
            self.reset_calculation()
        if self.worker is not None:
            self.worker.wake()
        return True

    def refresh(self, *, deadline=None, settle=True):
        self.verify_file()
        current = self.data_version()
        if current != self.version:
            self.same_inputs(current)
        elif self._marks_at != self.db.total_changes and not self.db.in_transaction:
            self._remember_marks()
        if current != self.version:
            self.validate(deadline=deadline)
            self._spill_candidates = {}
            self._spill_candidates_loaded = False
            self._hidden_rows_cache = {}
            self._source_formulas = {}
            self.outside_checked, self.outside_changes, self.view_issues = False, None, None
            self._names_cache = None
            self._tables_cache = None
            self.version, self.epoch = current, str(uuid.uuid4())
            self._total_formulas = None
            self._stored_counts = None
            self.session.reset(resample_clock=True)
            if self.worker is not None:
                self.worker.wake()
            self.undo.clear()
            self.redo.clear()
            self.reset_calculation()
            format_version = self.db.execute('SELECT format_version FROM dh_meta').fetchone()[0]
            if format_version >= 3:
                self.unverified_records.update((sheet,identifier) for sheet,identifier in self.db.execute("SELECT sheet_id,id FROM dh_objects WHERE namespace='records'"))
            if self.store is not None:
                if not self.readonly and self.store.schema != "main" and format_version >= 9:
                    self.store = CalculationStore(self.db, "main")
                    if not self.db.in_transaction:
                        self._close_temp_store(detach=True)
                if format_version >= 9:
                    scan_deadline = time.monotonic() + 2 if deadline is None else deadline
                    source_store = CalculationStore(self.db, "main") if self.readonly else self.store
                    verdict = compare(source_store, self.db, scan_deadline)
                    if verdict is None:
                        self.verified = False
                        if self.store_write(self.store.empty):
                            self.distrusted = False
                        else:
                            self.distrusted = True
                    else:
                        self.verified = True
                        if self.readonly:
                            def _sync_ro():
                                for table in reversed(CALC_TABLES):
                                    self.db.execute(f"DELETE FROM dhcalc.{table}")
                                for table in CALC_TABLES:
                                    self.db.execute(f"INSERT INTO dhcalc.{table} SELECT * FROM main.{table}")
                                if verdict.sheets_changed or verdict.changed:
                                    apply_verdict(self.store, self.db, verdict)
                            if self.store_write(_sync_ro):
                                self.distrusted = False
                            else:
                                self.distrusted = True
                        elif verdict.sheets_changed or verdict.changed:
                            if self.store_write(lambda: apply_verdict(self.store, self.db, verdict)):
                                self.distrusted = False
                            else:
                                self.distrusted = True
                        elif self.distrusted:
                            if self.store_write(self.store.empty):
                                self.distrusted = False
                else:
                    if self.store_write(self.store.empty):
                        self.distrusted = False
                    else:
                        self.distrusted = True
                self.reset_calculation()
        elif self.distrusted and self.store is not None:
            if self.store_write(self.store.empty):
                self.distrusted = False
                self.session.reset(resample_clock=False)
                self.reset_calculation()
                # The results are gone, and the state stays the same. What a query found out about them must not be used.
                self.arrays_known, self.data_marks = None, dict(self.data_marks)
        elif settle:
            return self.settle()

    def state(self):
        # Callers may fetch an expected state before taking the mutation lock.
        # Serialize the shared SQLite cursor with worker and transaction reads.
        with self.lock:
            revision = self.db.execute("SELECT revision FROM dh_meta").fetchone()[0]
            return f"{self.epoch}:{revision}"

    def info(self):
        with self.lock:
            self.refresh()
            from . import geometry
            from .relational import tables
            from .query_views import summaries
            from . import live_sources, saved_views
            props = geometry.all_sheet_properties(self.db)
            return {"id": self.id, "path": str(self.path), "state": self.state(), "readonly": self.readonly,
                    "tables":[dict(id=item['id'],name=item['name']) for item in tables(self.db)],"queries":summaries(self.db),"sources":live_sources.overview(self),"views":saved_views.overview(self),
                    "repair":self.repair,"relational_issues":self.relational_issues,
                    "sheets": [{"id": s, "name": n,
                                "hidden": props.get(s, {}).get("hidden", False),
                                "tab_color": props.get(s, {}).get("tab_color", None)}
                               for s, n in self.db.execute("SELECT id,name FROM sheets ORDER BY position,id")],
                    "undo": self.undo[-1][0] if self.undo else None, "redo": self.redo[-1][0] if self.redo else None,
                    "storage": "stored", "calculation": "stored", "calculation_status": self.calculation_status(_refresh=False),
                    "format_version": self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]}

    def ready(self, *, settle=True):
        if self.store is None:
            return
        if self.index is None:
            self.index = DependentsIndex(self.store.precedents())
            self._needs_mark = True
        if self._needs_mark:
            roots = self.store.roots()
            if roots:
                self._mark_roots(roots, settle=False)
            self._needs_mark = False
            if roots and settle and not self.db.in_transaction:
                self.settle()

    def _mark_roots(self, roots, *, settle=True):
        if roots:
            affected = self.index.affected(roots)
            self.unserved |= affected
            for sheet_id, r1, c1, r2, c2 in roots:
                if r1 == r2 and c1 == c2:
                    self.index.unlink((sheet_id, r1, c1))
            self.session.invalidate_rects(roots, extra_keys=affected)
        if settle:
            self.settle()

    def mark(self, roots=None):
        if self.store is None or self.distrusted:
            return
        if self.worker is not None:
            # The commit already recorded the roots. The worker or the next
            # managed reader must mark them before using a stored value.
            self._needs_mark = True
            return
        if self.index is None:
            self.ready(settle=True)
            return
        if roots is None:
            roots = self.store.roots()
        self._mark_roots(roots, settle=True)

    def settle(self):
        if self.store is None or self.distrusted or self.db.in_transaction:
            return
        if not self.unserved and not self.store.roots():
            return
        self.ready(settle=False)
        if not self.unserved:
            return self.store_write(self.store.clear_roots) if self.store.roots() else False
        if DELETE_SLICE <= 0:
            return
        batch = []
        for key in self.unserved:
            batch.append(key)
            if len(batch) >= DELETE_SLICE:
                break
        clear_roots = len(batch) == len(self.unserved)

        def _work():
            self.store.delete_results(batch)
            if clear_roots:
                self.store.clear_roots()

        if self.store_write(_work):
            self.unserved.difference_update(batch)
            self._stored_counts = None
            return True

    def reset_calculation(self):
        self.index = None
        self.unserved.clear()
        self._stored_counts = None

    def calculation_generation(self) -> int:
        store_gen = self.store.generation() if self.store is not None and not self.distrusted else 0
        return store_gen + self.session.generation

    def flush_session_results(self, session_batch, *, spills=None, spilled_cells=None, failed_spills=None):
        if self.distrusted:
            return False, set()
        session_batch = list(session_batch)
        published_keys = {key for key, *_ in session_batch}
        known = {origin: self.session.kept_spill_rect(origin) for origin in spills or ()}
        changed, invalidated = self.session.publish(
            session_batch,
            spills=spills,
            spilled_cells=spilled_cells,
            failed_spills=failed_spills,
        )
        grown = [(rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2) for origin, rect in (spills or {}).items()
                 if self.session.kept_spill_rect(origin) is not known[origin]]
        if grown:
            from . import view_reads
            view_reads.filled(self, grown, invalidated | (self.index.affected(grown) if self.index is not None else set()))
        spill_rects = []
        spill_origins = set()
        if spills:
            for origin, rect in spills.items():
                spill_origins.add(origin)
                spill_rects.append((rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2))
        if failed_spills:
            for origin, frect in failed_spills.items():
                spill_origins.add(origin)
                spill_rects.append(frect)
        if spill_rects and self.store is not None and not self.distrusted and not self.db.in_transaction:
            self.ready(settle=False)
            if self.index is not None:
                affected = self.index.affected(spill_rects) - spill_origins - published_keys
                if affected:
                    self.unserved |= affected
                    def _drop_spill_affected():
                        for k in affected:
                            self.store.delete_formula(k)
                    if self.store_write(_drop_spill_affected):
                        for k in affected:
                            self.index.unlink(k)
                        self.unserved.difference_update(affected)
                        self._stored_counts = None
                    invalidated.update(affected)
        return changed, invalidated

    def recalculate(self):
        """Advance the session UTC clock, recheck volatile formulas, and wake the worker."""
        from . import view_reads
        with self.lock:
            self.refresh()
            self.session.advance_clock(force_all_clock=True)
            view_reads.recalculated(self)
            if self.worker is not None:
                self.worker.wake()
            return self.calculation_status()

    def calculation_status(self, *, _refresh: bool = True) -> dict:
        """Return calculation status counters without scanning cells on steady-state polls."""
        with self.lock:
            if _refresh and not self.db.in_transaction:
                self.refresh(settle=False)
            if self._total_formulas is None:
                self._total_formulas = int(
                    self.db.execute(
                        "SELECT count(*) FROM cells WHERE kind='formula' "
                        "OR (kind='auto' AND typeof(source)='text' AND substr(source,1,1)='=')"
                    ).fetchone()[0]
                )
            total_formulas = self._total_formulas
            if self.store is None or self.distrusted:
                store_gen = 0
                stored_count = 0
                stored_limits = 0
                valid_stored = 0
                indexed_formulas = 0
                roots_pending = False
            else:
                roots_pending = bool(self.store.roots())
                if (self._needs_mark or (roots_pending and self.index is None)) and not self.db.in_transaction:
                    self.ready(settle=False)
                    roots_pending = bool(self.store.roots())
                store_gen = self.store.generation()
                if self._stored_counts is None or self._stored_counts_gen != store_gen:
                    self._stored_counts = self.store.counts()
                    self._stored_counts_gen = store_gen
                stored_count, stored_limits = self._stored_counts
                if stored_limits > 0 and self.unserved:
                    stored_limits = max(0, stored_limits - len(self.store.limit_keys() & self.unserved))
                valid_stored = max(0, stored_count - len(self.unserved))
                indexed_formulas = len(self.index) if self.index is not None else stored_count
            sess_resolved, sess_limits = self.session.counts()
            index_cap_reached = (indexed_formulas >= STORED_FORMULA_LIMIT) or (
                self.worker is not None and self.worker.cap_skipped()
            )
            state_pair = (self.state(), self.version)
            worker_idle = (
                self.worker is not None
                and self.worker.is_idle_for(state_pair)
                and not self.distrusted
                and not self.unserved
                and not roots_pending
                and not self.session.has_pending_clock()
            )
            if worker_idle:
                pending_count = 0
            else:
                pending_count = max(0, total_formulas - valid_stored - sess_resolved)
                if self.session.has_pending_clock():
                    pending_count = max(pending_count, len(self.session.pending_clock_keys()))
            return {
                "mode": "stored",
                "generation": store_gen + self.session.generation,
                "verifying": False,
                "pending_count": pending_count,
                "limit_count": stored_limits + sess_limits,
                "indexed_formulas": indexed_formulas,
                "index_cap_reached": bool(index_cap_reached),
                "clock": self.session.current_clock().isoformat(),
            }

    @staticmethod
    def _row_run_rects(sheet_id: str, rows, c1: int, c2: int, cap: int | None = None) -> list[tuple]:
        runs = []
        for row in rows:
            if runs and row == runs[-1][1] + 1:
                runs[-1][1] = row
            else:
                runs.append([row, row])
        if cap is not None:
            runs = runs[:cap]
        return [(sheet_id, rs, c1, re_row, c2) for rs, re_row in runs]

    def _rects_resolved_locked(self, target_rects: list[tuple]) -> bool:
        """True if every formula (and spill candidate) affecting target_rects has a verified result."""
        if not self._can_resolve_locked():
            return False
        seen_sheets = set()
        for rect in target_rects:
            # Check spill candidates on any targeted sheet first so spilled targets see current spills.
            if rect[0] not in seen_sheets:
                seen_sheets.add(rect[0])
                if not self._arrays_resolved_locked(rect[0], self._spill_candidates.get(rect[0], ())):
                    return False
            if not self._cells_resolved_locked(rect):
                return False
        return True

    def _can_resolve_locked(self) -> bool:
        """Whether results can be trusted. Then ``unserved`` and the spill candidates are up to date."""
        if self.store is None or self.distrusted:
            return False
        if self._needs_mark or (self.store.roots() and self.index is None):
            self.ready(settle=False)
        if not self._spill_candidates_loaded:
            self._reload_spill_candidates()
        return True

    def _arrays_resolved_locked(self, sheet: str, cells) -> bool:
        """Whether these spill candidates of a sheet have a result. Most results that can spill are in the session, which is
        much faster to ask than the file."""
        for key in ((sheet, *cell) for cell in cells):
            if key in self.unserved or not (self.session.result(key)[0] or self.store.result(key)[0]):
                return False
        return True

    def _unserved_in_locked(self, rect, *, arrays=False) -> bool:
        """Whether a result in rect has to be calculated again; with ``arrays``, or that of a spill candidate of its sheet."""
        sid, r1, c1, r2, c2 = rect
        candidates = self._spill_candidates.get(sid, ()) if arrays else ()
        return any(us == sid and (r1 <= ur <= r2 and c1 <= uc <= c2 or (ur, uc) in candidates) for us, ur, uc in self.unserved)

    def _cells_resolved_locked(self, rect, *, arrays=False) -> bool:
        if self._unserved_in_locked(rect, arrays=arrays):
            return False
        sid, r1, c1, r2, c2 = rect
        schema = self.store.schema
        cursor = self.db.execute(
            "SELECT row,col FROM cells AS c WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
            "AND (kind='formula' OR (kind='auto' AND substr(source,1,1)='=')) "
            f"AND NOT EXISTS (SELECT 1 FROM {schema}.dh_calc_results AS r WHERE r.sheet="
            f"(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) "
            "AND r.row=c.row AND r.col=c.col)",
            (sid, r1, r2, c1, c2, sid),
        )
        return all(self.session.result((sid, r, c))[0] for r, c in cursor)

    def arrays_calculated(self) -> bool:
        """Whether every array has the size that belongs to the present state. Until then it could still fill cells that
        other formulas read. The caller holds the lock."""
        state = self.state(), self.version
        if self.worker is None or self.arrays_known == state:
            return True
        if not self.worker.is_idle_for(state):
            # Calculation first looks for the arrays. With very many of them, asking for each costs more than waiting.
            if not self._spill_candidates_loaded or self._many_arrays() or self.store is None:
                return False
            if self._needs_mark or (self.store.roots() and self.index is None):
                self.ready(settle=False)
            if not all(self._arrays_resolved_locked(sheet, cells) for sheet, cells in self._spill_candidates.items()):
                return False
        self.arrays_known = state
        return True

    def _many_arrays(self) -> bool:
        return sum(map(len, self._spill_candidates.values())) > 1000

    def _prioritize_target_rects_locked(self, target_rects: list[tuple]) -> None:
        if self.worker is None:
            return
        if not self._spill_candidates_loaded:
            self._reload_spill_candidates()
        seen_sheets = set()
        for sid, *_ in target_rects:
            if sid in seen_sheets:
                continue
            seen_sheets.add(sid)
            self._prioritize_arrays_locked(sid, self._sheet_spill_candidates(sid, transactional=False))
        for rect in target_rects:
            self.worker.prioritize_fresh(rect)

    def _prioritize_arrays_locked(self, sid: str, cells) -> None:
        for sr, sc in cells:
            if self.store is None or self.distrusted or not self._arrays_resolved_locked(sid, ((sr, sc),)):
                self.worker.prioritize_fresh((sid, sr, sc, sr, sc))

    def wait_for_calculation(
        self,
        *,
        timeout: float = 2.0,
        sheet: str | None = None,
        r1: int | None = None,
        c1: int | None = None,
        r2: int | None = None,
        c2: int | None = None,
        rows: list[int] | None = None,
        expected_state: str | None = None,
        recalculate: bool = False,
        cancel_event=None,
    ) -> dict:
        """Prioritize and wait off-lock until target cells (or the whole workbook) finish calculating."""
        require(
            type(timeout) in (int, float) and math.isfinite(timeout) and 0 <= timeout <= 30,
            "INVALID_ARGUMENT",
            "timeout_seconds must be a finite number from 0 to 30",
        )
        require(type(recalculate) is bool, "INVALID_ARGUMENT", "recalculate must be boolean")
        if expected_state is not None:
            require(isinstance(expected_state, str) and bool(expected_state), "INVALID_ARGUMENT", "expected_state must be non-empty text")

        has_coords = any(v is not None for v in (r1, c1, r2, c2, rows))
        target_rects = None
        if rows is not None:
            require(isinstance(rows, list) and 0 < len(rows) <= 256, "LIMIT", "Provide 1-256 source rows")
            for row in rows:
                integer(row, 1, MAX_ROWS, "source row")
            col1 = integer(1 if c1 is None else c1, 1, MAX_COLS, "c1")
            col2 = integer(col1 if c2 is None else c2, col1, MAX_COLS, "c2")
            require(col2 >= col1 and len(rows) * (col2 - col1 + 1) <= 4096, "LIMIT", "Wait scope exceeds 4096 cells")
            parsed_rows = sorted(set(rows))
        elif has_coords:
            rect_args = {k: v for k, v in (("r1", r1), ("c1", c1), ("r2", r2), ("c2", c2)) if v is not None}
            pr1, pc1, pr2, pc2 = rectangle(rect_args, 4096)

        deadline = time.monotonic() + float(timeout)
        with self.lock:
            self.refresh(deadline=max(deadline, time.monotonic() + 2))
            if expected_state is not None:
                require(self.state() == expected_state, "STALE_STATE", "Workbook changed. Refresh before waiting on calculation", 409)
            if sheet is not None or has_coords:
                sid = self.sheet("Sheet1" if sheet is None else sheet)
                if rows is not None:
                    target_rects = self._row_run_rects(sid, parsed_rows, col1, col2)
                elif has_coords:
                    target_rects = [(sid, pr1, pc1, pr2, pc2)]
                else:
                    target_rects = [(sid, 1, 1, MAX_ROWS, MAX_COLS)]
            if recalculate:
                from . import view_reads
                self.session.advance_clock(force_all_clock=True)
                view_reads.recalculated(self)
                if self.worker is not None:
                    self.worker.wake()
            if self.worker is not None:
                if has_coords and target_rects is not None:
                    if not self._rects_resolved_locked(target_rects):
                        self._prioritize_target_rects_locked(target_rects)
                elif self.calculation_status(_refresh=False)["pending_count"] > 0:
                    self.worker.ensure_running()

        def _scope_completed_locked(status):
            if target_rects is None:
                return status["pending_count"] == 0
            if not has_coords:
                return status["pending_count"] == 0 or (
                    not status["index_cap_reached"] and self._rects_resolved_locked(target_rects)
                )
            return self._rects_resolved_locked(target_rects)

        if self.worker is not None:
            stale_moved = False

            def _is_ready():
                nonlocal stale_moved
                with self.lock:
                    self.refresh(deadline=max(deadline, time.monotonic() + 2))
                    if expected_state is not None and self.state() != expected_state:
                        stale_moved = True
                        return True
                    if target_rects is None:
                        return self.calculation_status(_refresh=False)["pending_count"] == 0
                    if not has_coords:
                        st = self.calculation_status(_refresh=False)
                        if st["pending_count"] == 0 or (
                            not st["index_cap_reached"] and self._rects_resolved_locked(target_rects)
                        ):
                            return True
                        return self.worker.is_idle_for((self.state(), self.version))
                    if self._rects_resolved_locked(target_rects):
                        return True
                    return self.worker.is_idle_for((self.state(), self.version))

            self.worker.wait_until(_is_ready, deadline, cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                return {"completed": False, "state": expected_state or "", "calculation_status": {}}
            with self.lock:
                self.refresh(deadline=max(deadline, time.monotonic() + 2))
                if stale_moved or (expected_state is not None and self.state() != expected_state):
                    raise EngineError("STALE_STATE", "Workbook changed while waiting on calculation", 409)
                status = self.calculation_status(_refresh=False)
                completed = _scope_completed_locked(status)
                return {"completed": completed, "state": self.state(), "calculation_status": status}

        # Synchronous fallback when no background worker thread is attached.
        with self.lock:
            self.refresh(deadline=max(deadline, time.monotonic() + 2))
            if expected_state is not None:
                require(self.state() == expected_state, "STALE_STATE", "Workbook changed. Refresh before waiting on calculation", 409)
            status = self.calculation_status(_refresh=False)
            if _scope_completed_locked(status):
                return {"completed": True, "state": self.state(), "calculation_status": status}
            if time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set()):
                return {"completed": False, "state": self.state(), "calculation_status": status}
            sheets_to_eval = (
                target_rects
                if target_rects is not None
                else [(row[0], 1, 1, MAX_ROWS, MAX_COLS) for row in self.db.execute("SELECT id FROM sheets ORDER BY position,id")]
            )
            timed_out = False
            calc = None
            self.db.execute("BEGIN")
            try:
                with sql_deadline(self.db, deadline, cancel_event=cancel_event):
                    remaining = max(0.0, deadline - time.monotonic())
                    if self.store is not None and not self.distrusted:
                        self.ready(settle=False)
                        calc = StoreCalculator(self, remaining, clock=self.session.current_clock(), use_session=True)
                    else:
                        calc = self.calculator(seconds=remaining, clock=self.session.current_clock())
                    # Evaluate pending clock keys first so recalculate=True updates volatile clock values.
                    for csid, cr, cc in self.session.pending_clock_keys():
                        if time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set()):
                            timed_out = True
                            break
                        try:
                            calc.cell(csid, cr, cc)
                        except FormulaError as err:
                            if getattr(err, "timeout", False):
                                timed_out = True
                                break
                    if not timed_out:
                        for sid, rr1, cc1, rr2, cc2 in sheets_to_eval:
                            if time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set()):
                                timed_out = True
                                break
                            calc.ensure_spills(sid)
                            coords = self.db.execute(
                                "SELECT row,col FROM cells WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
                                "AND (kind='formula' OR (kind='auto' AND substr(source,1,1)='=')) ORDER BY row,col",
                                (sid, rr1, rr2, cc1, cc2),
                            ).fetchall()
                            for r, c in coords:
                                if time.monotonic() >= deadline or (cancel_event is not None and cancel_event.is_set()):
                                    timed_out = True
                                    break
                                try:
                                    calc.cell(sid, r, c)
                                except FormulaError as err:
                                    if getattr(err, "timeout", False):
                                        timed_out = True
                                        break
                            if timed_out:
                                break
            except EngineError as err:
                if err.body.get("code") in ("TIMEOUT", "CANCELLED"):
                    timed_out = True
                else:
                    raise
            finally:
                self.db.execute("ROLLBACK")
                if calc is not None:
                    batch = list(getattr(calc, "batch", ()))
                    if batch:
                        for offset in range(0, len(batch), 128):
                            self.flush_results(batch=batch[offset:offset + 128])
                    sess_batch = list(getattr(calc, "session_batch", ()))
                    spills = getattr(calc, "spills", None)
                    spilled_cells = getattr(calc, "spilled_cells", None)
                    failed_spills = getattr(calc, "failed_spills", None)
                    if sess_batch or spills or spilled_cells or failed_spills:
                        self.flush_session_results(
                            sess_batch,
                            spills=spills,
                            spilled_cells=spilled_cells,
                            failed_spills=failed_spills,
                        )
            status = self.calculation_status(_refresh=False)
            completed = (not timed_out) and _scope_completed_locked(status)
            return {"completed": completed, "state": self.state(), "calculation_status": status}

    def _admit_results(self, items):
        # Results arrive in dependency order. A reader of an omitted formula
        # must also stay uncached because that formula's inputs are untracked.
        available = STORED_FORMULA_LIMIT - len(self.index)
        added = set()
        omitted = UnstorableCells()
        admitted = []
        for item in items:
            key, _, rects = item
            new = key not in self.index and key not in added
            if new and len(added) >= available:
                omitted.add(key)
                continue
            if any(omitted.intersects(*rect) for rect in rects):
                omitted.add(key)
                continue
            admitted.append(item)
            if new:
                added.add(key)
        return admitted

    def flush_results(self, batch=None, *, prepared_digests=None) -> bool:
        """Publish results under the index cap. A worker supplies a bounded batch
        and its digests after checking its input state under the workbook lock."""
        session_items = []
        spills = {}
        spilled_cells = {}
        failed_spills = {}
        if batch is None:
            calculators = self._calculators
            self._calculators = []
            items = []
            for calc in calculators:
                if calc.batch:
                    items.extend(calc.batch)
                    calc.batch.clear()
                if self.worker is not None:
                    if calc.session_batch:
                        session_items.extend(calc.session_batch)
                        calc.session_batch.clear()
                    if calc.spills:
                        spills.update(calc.spills)
                    if calc.spilled_cells:
                        spilled_cells.update(calc.spilled_cells)
                    if calc.failed_spills:
                        failed_spills.update(calc.failed_spills)
        else:
            items = list(batch)
        self._last_flush_partial = False
        if not items or self.store is None or self.distrusted:
            if not items and not self.distrusted and (session_items or spills or spilled_cells or failed_spills):
                sess_changed, sess_inv = self.flush_session_results(
                    session_items,
                    spills=spills,
                    spilled_cells=spilled_cells,
                    failed_spills=failed_spills,
                )
                if self.worker is not None:
                    if sess_inv:
                        self.worker.wake()
                    elif sess_changed:
                        self.worker.notify_progress()
            return False
        self.ready()
        if prepared_digests is None and STORE_WRITE_SECONDS <= 0:
            return False
        original_count = len(items)
        if len(self.index) + len(items) > STORED_FORMULA_LIMIT:
            items = self._admit_results(items)
            if not items:
                self._last_flush_partial = True
                return False
        deadline = time.monotonic() + STORE_WRITE_SECONDS
        written = []

        def _work():
            nonlocal written
            written = []
            if self.store.sheets_digest() is None:
                self.store.set_sheets_digest(sheets_digest(self.db))
            known_digests = {}
            to_write = []
            pending_digests = [] if prepared_digests is None else prepared_digests

            def _ensure_for_rect(sheet_id, r1, r2, item_digests, item_known):
                known = known_digests.setdefault(sheet_id, set())
                b1 = (r1 - 1) // BLOCK_ROWS
                b2 = (r2 - 1) // BLOCK_ROWS
                if b2 - b1 < 16:
                    missing = []
                    for blk in range(b1, b2 + 1):
                        if blk not in known and (sheet_id, blk) not in item_known:
                            if self.store.digest(sheet_id, blk) is not None:
                                known.add(blk)
                            else:
                                missing.append(blk)
                else:
                    known.update(self.store.digest_blocks(sheet_id, b1, b2))
                    missing = [
                        blk for blk in range(b1, b2 + 1)
                        if blk not in known and (sheet_id, blk) not in item_known
                    ]
                if not missing:
                    return True
                ok, computed = missing_block_digests(self.db, sheet_id, missing, deadline)
                if not ok:
                    return False
                if computed:
                    item_digests.extend(computed)
                for blk in missing:
                    item_known.add((sheet_id, blk))
                return True

            for key, value, rects in items:
                if prepared_digests is None and time.monotonic() >= deadline:
                    break
                if prepared_digests is None:
                    item_digests = []
                    item_known = set()
                    if not _ensure_for_rect(key[0], key[1], key[1], item_digests, item_known):
                        break
                    ok = True
                    for p_sheet, r1, _c1, r2, _c2 in rects:
                        if not _ensure_for_rect(p_sheet, r1, r2, item_digests, item_known):
                            ok = False
                            break
                    if not ok:
                        break
                    pending_digests.extend(item_digests)
                    for sid, blk in item_known:
                        known_digests.setdefault(sid, set()).add(blk)
                to_write.append((key, value, rects))
                written.append((key, rects))

            if pending_digests:
                self.store.set_digests(pending_digests)
            if to_write:
                self.store.write(to_write)

        try:
            committed = self.store_write(_work)
        except Exception:
            if prepared_digests is not None:
                raise
            self.store_skips += 1
            return False
        if not committed or not written:
            return False
        for key, rects in written:
            self.index.link(key, rects)
            self.unserved.discard(key)
        self._stored_counts = None
        self._last_flush_partial = len(written) < original_count
        if not self._last_flush_partial and (session_items or spills or spilled_cells or failed_spills):
            sess_changed, sess_inv = self.flush_session_results(
                session_items,
                spills=spills,
                spilled_cells=spilled_cells,
                failed_spills=failed_spills,
            )
            if self.worker is not None:
                if sess_inv:
                    self.worker.wake()
                elif sess_changed:
                    self.worker.notify_progress()
        return True

    def _reload_spill_candidates(self):
        if self._total_formulas == 0:
            self._spill_candidates = {}
            self._spill_candidates_loaded = True
            return
        self._spill_candidates = scan_spill_candidates(self.db)
        self._spill_candidates_loaded = True

    def _sheet_spill_candidates(self, sheet, *, transactional=False):
        """Return deterministic row-major (row, col) coordinates of formulas on ``sheet`` that may spill.

        Primary producers (without ``#`` spill refs) precede secondary formulas (with ``#``) so
        spill collision order is independent of observer placement. Maintained eagerly on open,
        external refresh, and commit so narrow reads perform zero extra cell scans.
        """
        if not transactional:
            if not self._spill_candidates_loaded:
                self._reload_spill_candidates()
            sheet_map = self._spill_candidates.get(sheet)
            if not sheet_map:
                return ()
            return tuple(
                coord
                for coord, _ in sorted(
                    sheet_map.items(),
                    key=lambda entry: (entry[1], entry[0][0], entry[0][1]),
                )
            )
        spill_names, has_tables = _spill_catalog(self.db)
        fixed = {(area.r1, area.c1) for area in self.fixed_arrays if area.sheet == sheet}
        primary = []
        secondary = []
        for row, col, source in self.db.execute(
            "SELECT row,col,source FROM cells "
            "WHERE sheet_id=? AND (kind='formula' OR (kind='auto' AND typeof(source)='text' AND substr(source,1,1)='=')) "
            "ORDER BY row,col",
            (sheet,),
        ):
            if (row, col) not in fixed and not _source_may_spill(source, spill_names=spill_names, has_tables=has_tables):
                continue
            if _SPILL_REF_RE.search(source):
                secondary.append((row, col))
            else:
                primary.append((row, col))
        return tuple(primary) + tuple(secondary)

    def _prepare_sheet_spills(self, calc, sheet, *, transactional=False):
        if sheet in calc._spills_prepared_sheets:
            return
        candidates = self._sheet_spill_candidates(sheet, transactional=transactional)
        calc._spills_prepared_sheets.add(sheet)
        if not candidates:
            return
        from .formulas.evaluator import Pending
        saved_count = calc.count
        try:
            for row, col in candidates:
                if time.monotonic() > calc.deadline:
                    break
                calc.count = 0
                calc.result((sheet, row, col))
        except Pending:
            calc._spills_prepared_sheets.discard(sheet)
            raise
        finally:
            calc.count = saved_count

    def calculator(self, seconds=0.25, *, clock=None, transactional=False):
        if transactional or self.store is None:
            if (
                transactional
                and self._in_mutation
                and self.store is not None
                and not self.distrusted
                and not self._tx_structural
                and self._tx_fixed_arrays is None
                and self.db.in_transaction
                and self.store.has_results()
            ):
                self.ready(settle=False)
                dirty_cells = []
                if self._in_mutation:
                    dirty_cells = [key for key in self.changes if key[0] not in _NON_CELL_CHANGE_KEYS]
                    if self.pending:
                        dirty_cells.extend(key for key in self.pending if key[0] not in _NON_CELL_CHANGE_KEYS)
                tx_unserved = set(self.unserved) | set(dirty_cells)
                if dirty_cells and self.index is not None:
                    tx_rects = [(s, r, c, r, c) for s, r, c in dirty_cells]
                    if not self._spill_candidates_loaded:
                        self._reload_spill_candidates()
                    spill_sheets = set(self._spill_candidates.keys())
                    tx_spill_names, tx_has_tables = _spill_catalog(self.db)
                    for key in dirty_cells:
                        pair = self.changes.get(key)
                        if pair and (
                            _is_spill_candidate_item(pair[0], spill_names=tx_spill_names, has_tables=tx_has_tables)
                            or _is_spill_candidate_item(pair[1], spill_names=tx_spill_names, has_tables=tx_has_tables)
                        ):
                            spill_sheets.add(key[0])
                    for sid in spill_sheets:
                        tx_rects.append((sid, 1, 1, MAX_ROWS, MAX_COLS))
                    tx_unserved |= self.index.affected(tx_rects)
                return TransactionalStoreCalculator(self, seconds, clock=clock, unserved=tx_unserved)
            def resolve(name):
                try:
                    return self.sheet(name)
                except EngineError as error:
                    raise FormulaError("#REF!", "Referenced sheet does not exist") from error
            read=lambda s,r,c: typed(self.raw(s,r,c))
            prepare = lambda c, s: self._prepare_sheet_spills(c, s, transactional=transactional)
            return Calculator(read,resolve,seconds,clock=clock,scan=self.scan,decode=stored_item,sheet_order=self.sheet_order,prepare_spills=prepare,fixed_arrays=self.fixed_arrays,is_row_hidden=self.is_row_hidden,resolve_name=self.resolve_name,resolve_table=self.resolve_table)
        self.ready()
        calc = StoreCalculator(self, seconds, clock=clock, use_session=(self.worker is not None))
        self._calculators.append(calc)
        return calc

    def _lazy(self, sql, args):
        """A cursor for a generator that may never be finished: a formula error keeps its traceback, and with it a
        half-read scan. An open cursor outlives db.close and keeps the file open, so Windows could not replace or
        delete a closed workbook. close() closes these first."""
        cursor = self.db.execute(sql, args)
        self._scans.add(cursor)
        return cursor

    def scan(self, sheet, r1, c1, r2, c2):
        """(row, col, (source, kind)) for the stored cells of a rectangle in row, then column order, undecoded: the
        calculator decodes a cell with stored_item when it reads it, so a cell it never reads is never validated.
        Uses this connection, so a hook sees uncommitted cells.

        The key is (sheet_id, row, col), so a statement over a range of rows steps over every stored cell of those
        rows, whatever columns were asked for. Where the rows hold many more cells than the rectangle is wide, each
        row is sought on its own instead; that costs a statement a row, so it is used only for a few rows or where
        sampled rows show it pays."""
        if r2-r1 < SEEK_ROWS or self._rows_are_wide(sheet, r1, c1, r2, c2):
            for row in range(r1, r2+1):
                for col, source, kind in self._lazy(
                        "SELECT col,source,kind FROM cells WHERE sheet_id=? AND row=? AND col BETWEEN ? AND ? ORDER BY col",
                        (sheet, row, c1, c2)):
                    yield row, col, (source, kind)
            return
        for row, col, source, kind in self._lazy(
                "SELECT row,col,source,kind FROM cells WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? ORDER BY row,col",
                (sheet, r1, r2, c1, c2)):
            yield row, col, (source, kind)

    def _rows_are_wide(self, sheet, r1, c1, r2, c2):
        """Whether the first, middle and last rows hold, on average, over SEEK_GAIN stored cells outside the columns."""
        rows = sorted({r1, (r1+r2)//2, r2}); outside = 0
        for row in rows:
            outside += self.db.execute("SELECT count(*) FROM cells WHERE sheet_id=? AND row=? AND col NOT BETWEEN ? AND ?",
                                       (sheet, row, c1, c2)).fetchone()[0]
        return outside > SEEK_GAIN*len(rows)

    def range_cells(self, sheet, rows, c1, c2, deadline):
        for row in rows:
            require(time.monotonic()<=deadline,"TIMEOUT","Range query exceeded its time budget")
            # Row equality lets the primary key bound the column scan as well.
            yield from self._lazy(
                "SELECT row,col,source,kind,style FROM cells WHERE sheet_id=? AND row=? AND col BETWEEN ? AND ? ORDER BY col",
                (sheet,row,c1,c2))

    def _selection_catalog(self, sid, r1, c1, r2, c2):
        from . import validations
        result = self.native_catalog()
        from . import conditional_formats as cf
        omitted = sum(any(cf.intersect(box, (r1,c1,r2,c2)) for box in item["ranges"]) for item in cf.rules(self.db,sid))
        if omitted:
            result["omitted_conditional_formats"] = omitted
            result["conditional_sheet"] = self.db.execute("SELECT name FROM sheets WHERE id=?", (sid,)).fetchone()[0]
        if validations.has_any_validations(self.db):
            count = sum(any(a <= r2 and b <= c2 and c >= r1 and d >= c1
                            for a,b,c,d in rule["ranges"]) for rule in validations.sheet_rules(self.db, sid))
            if count:
                result["omitted_validations"] = count
                result["validation_sheet"] = self.db.execute("SELECT name FROM sheets WHERE id=?", (sid,)).fetchone()[0]
        return result

    def read(self, sheet, args, *, limit=4096, native=False, cancel_event=None, require_current=False, include_merges=False):
        require(args.get('calculation','fresh') in ('fresh','cached'),'INVALID_ARGUMENT','calculation must be fresh or cached')
        from . import conditional_display, conditional_formats as cf, fixed_arrays
        preview=args.get("preview",False)
        require(type(preview) is bool, "INVALID_ARGUMENT", "preview must be boolean")
        if "rows" in args:
            selected = args["rows"]
            require(isinstance(selected, list) and 0 < len(selected) <= 256, "LIMIT", "Provide 1-256 source rows")
            for row in selected:
                integer(row, 1, MAX_ROWS, "source row")
            c1 = integer(args.get("c1",1),1,MAX_COLS,"c1")
            c2 = integer(args.get("c2",c1),c1,MAX_COLS,"c2")
            require(c2 >= c1 and len(selected)*(c2-c1+1) <= limit, "LIMIT", f"Read exceeds {limit} cells")
            r1, r2 = min(selected), max(selected)
            rows = sorted(set(selected))
        else:
            r1, c1, r2, c2 = rectangle(args, limit)
            rows = range(r1,r2+1)

        is_cached = args.get('calculation', 'fresh') == 'cached'
        effective_cancel = cancel_event if cancel_event is not None else self._read_cancel_event
        if require_current:
            from .calculation_wait import wait_and_pin

            deadline = time.monotonic() + 2
            scope = lambda b: (
                b._row_run_rects(b.sheet(sheet), rows, c1, c2)
                if "rows" in args
                else [(b.sheet(sheet), r1, c1, r2, c2)]
            )
            def read_scope(book):
                rects = scope(book)
                if native or include_merges:
                    return rects
                return conditional_display.scope(book, rects)
            with wait_and_pin(self, read_scope, deadline=deadline, cancel_event=effective_cancel) as calc:
                read_deadline = max(deadline, time.monotonic() + 2)
                with sql_deadline(self.db, read_deadline, cancel_event=effective_cancel):
                    sid = self.sheet(sheet)
                    allowed_rows = set(rows) if "rows" in args else None
                    calc.ensure_spills(sid, window=(r1, c1, r2, c2), allowed_rows=allowed_rows)
                    cells = []
                    response = {
                        "cells": cells,
                        "state": self.state(),
                        "sheet": sid,
                        "range": [r1, c1, r2, c2],
                        "calculation_generation": self.calculation_generation(),
                    }
                    fixed_members = fixed_arrays.describe(self, response, rows, clipboard=include_merges)
                    if native:
                        response.update(self._selection_catalog(sid, r1, c1, r2, c2))
                    if include_merges:
                        if "rows" in args:
                            response["merges"] = []
                        else:
                            from . import geometry
                            response["merges"] = geometry.relative_merges_in(self.db, sid, r1, c1, r2, c2)
                            from . import validations
                            response["clipboard_validations"] = validations.clipboard_rules(self.db, sid, r1, c1, r2, c2)
                            response["clipboard_conditional_formats"] = cf.clipboard(self.db, sid, (r1,c1,r2,c2))
                    style_idx = sheet_styles_index(self.db, sid)
                    if style_idx:
                        vp_styles = style_idx.slice_for_range(r1, c1, r2, c2, rows=rows if "rows" in args else None)
                        if vp_styles is not None:
                            response["sheet_styles"] = vp_styles
                    from . import attachments
                    att_map = attachments.cell_attachments_in(self.db, sid, rows, c1, c2, read_deadline)
                    with ReadSize(response) as size:
                        for row, col, source, kind, style in self.range_cells(sid, rows, c1, c2, read_deadline):
                            require(time.monotonic() <= read_deadline, "TIMEOUT", "Read exceeded its time budget")
                            item = typed({"source": source, "kind": kind, "style": stored_style(style)})
                            eff_style, has_default = style_idx.effective(row, col, item["style"])
                            result = {"row": row, "col": col, "source": source, "input_kind": kind, "kind": item["kind"], "style": item["style"]}
                            if include_merges and (row, col) in fixed_members:
                                # Clipboard data can transfer values and styles without flattening the formula.
                                result.update(source="", source_omitted=True, fixed_array_member=True)
                            if has_default:
                                result["effective_style"] = eff_style
                            try:
                                if item["kind"] == "error":
                                    result.update(value=None, display=item["source"], error=item["source"], calculation="current")
                                else:
                                    value = calc.cell(sid, row, col) if item["kind"] in EVALUATED else item["value"]
                                    _apply_display(result, value, eff_style, has_default)
                            except FormulaError as error:
                                result.update(value=None, display=error.code, error=str(error), calculation="error")
                            full_text_len = len(item["value"]) if item["kind"] == "text" else 0
                            if preview:
                                if len(result["source"]) > 128:
                                    result.update(source=source[:128], source_omitted=True)
                                if isinstance(result["value"], str):
                                    result.update(value=None, value_omitted=True)
                                for field in ("display", "error"):
                                    if field in result and len(result[field]) > 128:
                                        result[field] = result[field][:128] + "…"
                            cell_atts = att_map.pop((row, col), None)
                            if cell_atts:
                                attachments.attach_to_cell(result, cell_atts, preview=preview, full_text_len=full_text_len)
                            size.add(result, bool(cell_atts))
                    spilled_map = calc.spilled_cells
                    needs_sort = False
                    if spilled_map:
                        existing_by_coord = {(c["row"], c["col"]): idx for idx, c in enumerate(cells)}
                        for (sp_sheet, sp_row, sp_col), (origin_key, sp_val) in sorted(spilled_map.items()):
                            if sp_sheet != sid or not (c1 <= sp_col <= c2):
                                continue
                            if allowed_rows is not None:
                                if sp_row not in allowed_rows:
                                    continue
                            elif not (r1 <= sp_row <= r2):
                                continue
                            require(time.monotonic() <= read_deadline, "TIMEOUT", "Read exceeded its time budget")
                            _, ar, ac = origin_key
                            existing_idx = existing_by_coord.get((sp_row, sp_col))
                            if existing_idx is not None:
                                if cells[existing_idx]["kind"] not in ("blank", "null"):
                                    continue
                                sp_style = cells[existing_idx]["style"]
                            else:
                                sp_style = {}
                            sp_eff_style, sp_has_default = style_idx.effective(sp_row, sp_col, sp_style)
                            sp_entry = {
                                "row": sp_row,
                                "col": sp_col,
                                "source": "",
                                "input_kind": "spilled",
                                "kind": "spilled",
                                "style": sp_style,
                                "spill_origin": address(ar, ac),
                            }
                            if include_merges and (ar, ac) in fixed_members:
                                sp_entry["fixed_array_member"] = True
                            if sp_has_default:
                                sp_entry["effective_style"] = sp_eff_style
                            if isinstance(sp_val, FormulaError):
                                sp_entry.update(value=None, display=sp_val.code, error=str(sp_val), calculation="error")
                            else:
                                _apply_display(sp_entry, sp_val, sp_eff_style, sp_has_default)
                            if preview:
                                if isinstance(sp_entry["value"], str):
                                    sp_entry.update(value=None, value_omitted=True)
                                for field in ("display", "error"):
                                    if field in sp_entry and len(sp_entry[field]) > 128:
                                        sp_entry[field] = sp_entry[field][:128] + "…"
                            if existing_idx is not None:
                                for att_k in ("hyperlink", "comment"):
                                    if att_k in cells[existing_idx]:
                                        sp_entry[att_k] = cells[existing_idx][att_k]
                                old_size = len(encoded(cells[existing_idx]).encode())
                                new_size = len(encoded(sp_entry).encode())
                                size.bytes += new_size - old_size
                                size.check()
                                cells[existing_idx] = sp_entry
                            else:
                                sp_atts = att_map.pop((sp_row, sp_col), None)
                                if sp_atts:
                                    attachments.attach_to_cell(sp_entry, sp_atts, preview=preview, full_text_len=0)
                                size.bytes += len(encoded(sp_entry).encode()) + int(bool(cells))
                                size.check()
                                cells.append(sp_entry)
                                needs_sort = True
                    if att_map:
                        for (att_row, att_col), cell_atts in sorted(att_map.items()):
                            require(time.monotonic() <= read_deadline, "TIMEOUT", "Read exceeded its time budget")
                            eff_style, has_default = style_idx.effective(att_row, att_col, {})
                            blank_entry = {
                                "row": att_row,
                                "col": att_col,
                                "source": "",
                                "input_kind": "auto",
                                "kind": "blank",
                                "value": None,
                                "display": "",
                                "style": {},
                                "calculation": "current",
                            }
                            if has_default:
                                blank_entry["effective_style"] = eff_style
                            if attachments.attach_to_cell(blank_entry, cell_atts, preview=preview, full_text_len=0):
                                size.bytes += len(encoded(blank_entry).encode()) + int(bool(cells))
                                size.check()
                                cells.append(blank_entry)
                                needs_sort = True
                    if needs_sort:
                        cells.sort(key=lambda c: (c["row"], c["col"]))
                    if not native and not include_merges:
                        conditional_display.apply(self, response, sid, rows, c1, c2, style_idx, preview,
                                                  read_deadline, effective_cancel, required=True)
                    if native:
                        response.update(self.native_catalog(charts=True, chart_sheet=sid))
                    return response

        wait_deadline = time.monotonic() + 2

        # Stored calculation fresh read: prioritize requested cells on the worker and wait off-lock up to 2 s.
        if not is_cached and self.worker is not None:
            with self.lock:
                self.refresh(deadline=wait_deadline)
                target_sid = self.sheet(sheet)
                target_rects = (
                    self._row_run_rects(target_sid, rows, c1, c2)
                    if "rows" in args
                    else [(target_sid, r1, c1, r2, c2)]
                )
                from .calculation_wait import scope_resolved_locked, prioritize_scope_locked
                if not native and not include_merges:
                    target_rects = conditional_display.scope(self, target_rects)
                need_wait = not scope_resolved_locked(self, target_rects)
                if need_wait:
                    prioritize_scope_locked(self, target_rects)
            if need_wait:
                def _fresh_ready():
                    with self.lock:
                        self.refresh(deadline=max(wait_deadline, time.monotonic() + 2))
                        if scope_resolved_locked(self, target_rects):
                            return True
                        return self.worker.is_idle_for((self.state(), self.version))
                self.worker.wait_until(_fresh_ready, wait_deadline, cancel_event=effective_cancel)
                if effective_cancel is not None and effective_cancel.is_set():
                    raise EngineError("CANCELLED", "Read cancelled", 409)

        with self.lock:
            deadline = max(wait_deadline, time.monotonic() + 2)
            self.refresh(deadline=deadline)
            self.db.execute("BEGIN")
            ok = False
            try:
                # Refresh again after establishing the read snapshot.
                self.refresh(deadline=deadline)
                with sql_deadline(self.db,deadline,cancel_event=effective_cancel):
                    sheet = self.sheet(sheet)
                    remaining_calc = max(0.0, wait_deadline - time.monotonic())
                    if is_cached:
                        # Read-only snapshots and refreshed stores can serve clean
                        # tiles without building a workbook-wide dependency index.
                        # Outstanding invalidations must still precede cache lookup.
                        if self.store is not None and (self._needs_mark or (self.index is None and self.store.roots())):
                            self.ready(settle=False)
                        calc = None
                    else:
                        calc = self.calculator(seconds=remaining_calc)
                    had_pending = False
                    used_calc = False
                    if not is_cached and self.worker is None:
                        calc.ensure_spills(sheet)
                        used_calc = True
                    cells = []
                    response = {
                        "cells": cells,
                        "state": self.state(),
                        "sheet": sheet,
                        "range": [r1, c1, r2, c2],
                        "calculation_generation": self.calculation_generation(),
                    }
                    fixed_members = fixed_arrays.describe(self, response, rows, clipboard=include_merges)
                    if native: response.update(self._selection_catalog(sheet, r1, c1, r2, c2))
                    if include_merges:
                        if "rows" in args:
                            response["merges"] = []
                        else:
                            from . import geometry
                            response["merges"] = geometry.relative_merges_in(self.db, sheet, r1, c1, r2, c2)
                            from . import validations
                            response["clipboard_validations"] = validations.clipboard_rules(self.db, sheet, r1, c1, r2, c2)
                            response["clipboard_conditional_formats"] = cf.clipboard(self.db, sheet, (r1,c1,r2,c2))
                    style_idx = sheet_styles_index(self.db, sheet)
                    if style_idx:
                        vp_styles = style_idx.slice_for_range(r1, c1, r2, c2, rows=rows if "rows" in args else None)
                        if vp_styles is not None:
                            response["sheet_styles"] = vp_styles
                    from . import attachments
                    att_map = attachments.cell_attachments_in(self.db, sheet, rows, c1, c2, deadline)
                    worker_idle_now = (
                        self.worker is not None
                        and not self.distrusted
                        and (effective_cancel is None or not effective_cancel.is_set())
                        and self.worker.is_idle_for((self.state(), self.version))
                    )
                    with ReadSize(response) as size:
                        for row, col, source, kind, style in self.range_cells(sheet,rows,c1,c2,deadline):
                            require(time.monotonic()<=deadline,"TIMEOUT","Read exceeded its time budget")
                            item = typed({"source": source, "kind": kind, "style": stored_style(style)})
                            eff_style, has_default = style_idx.effective(row, col, item["style"])
                            result = {"row": row, "col": col, "source": source, "input_kind": kind, "kind": item["kind"], "style": item["style"]}
                            if include_merges and (row, col) in fixed_members:
                                # Clipboard data can transfer values and styles without flattening the formula.
                                result.update(source="", source_omitted=True, fixed_array_member=True)
                            if has_default:
                                result["effective_style"] = eff_style
                            try:
                                if item['kind'] == 'formula' and (is_cached or self.worker is not None):
                                    key = (sheet, row, col)
                                    if self.store is not None and not self.distrusted and key not in self.unserved:
                                        found, value = self.store.result(key)
                                        if not found:
                                            found, value = self.session.result(key)
                                    else:
                                        found, value = False, None
                                    if found:
                                        if isinstance(value, FormulaError):
                                            raise value
                                        _apply_display(result, value, eff_style, has_default)
                                    elif is_cached or time.monotonic() >= wait_deadline or not worker_idle_now:
                                        had_pending = True
                                        result.update(value=None, display='…', calculation='pending')
                                    else:
                                        # Worker is idle for this exact (state, version) yet left this cell missing
                                        # (e.g. direct-SQLite INVALID_INPUT or 8 MiB cumulative cache #LIMIT!).
                                        if not used_calc:
                                            calc.ensure_spills(sheet)
                                            used_calc = True
                                        value = calc.cell(sheet, row, col)
                                        _apply_display(result, value, eff_style, has_default)
                                elif item["kind"] == "error":
                                    result.update(value=None, display=item["source"], error=item["source"], calculation="current")
                                else:
                                    if item["kind"] in EVALUATED and calc is None:
                                        # Unmaintained inputs use the normal formula error path.
                                        calc = self.calculator(seconds=0.25)
                                    value = calc.cell(sheet, row, col) if item["kind"] in EVALUATED else item["value"]
                                    _apply_display(result, value, eff_style, has_default)
                            except FormulaError as error:
                                if not is_cached and self.worker is not None and getattr(error, "timeout", False):
                                    had_pending = True
                                    result.update(value=None, display='…', calculation='pending')
                                else:
                                    result.update(value=None, display=error.code, error=str(error), calculation="error")
                            full_text_len = len(item["value"]) if item["kind"] == "text" else 0
                            if preview:
                                if len(result["source"]) > 128:
                                    result.update(source=source[:128], source_omitted=True)
                                if isinstance(result["value"],str):
                                    result.update(value=None, value_omitted=True)
                                for field in ("display","error"):
                                    if field in result and len(result[field])>128:
                                        result[field]=result[field][:128]+"…"
                            cell_atts = att_map.pop((row, col), None)
                            if cell_atts:
                                attachments.attach_to_cell(result, cell_atts, preview=preview, full_text_len=full_text_len)
                            size.add(result, bool(cell_atts))
                    allowed_rows = set(rows) if "rows" in args else None
                    spilled_map = {}
                    if not self.distrusted and (is_cached or self.worker is not None):
                        spilled_map.update(self.session.spilled_in(sheet, r1, c1, r2, c2, allowed_rows=allowed_rows))
                    if used_calc and calc.spilled_cells:
                        spilled_map.update(calc.spilled_cells)
                    needs_sort = False
                    if spilled_map:
                        existing_by_coord = {(c["row"], c["col"]): idx for idx, c in enumerate(cells)}
                        for (sp_sheet, sp_row, sp_col), (origin_key, sp_val) in sorted(spilled_map.items()):
                            if sp_sheet != sheet or not (c1 <= sp_col <= c2):
                                continue
                            if allowed_rows is not None:
                                if sp_row not in allowed_rows:
                                    continue
                            elif not (r1 <= sp_row <= r2):
                                continue
                            require(time.monotonic() <= deadline, "TIMEOUT", "Read exceeded its time budget")
                            _, ar, ac = origin_key
                            existing_idx = existing_by_coord.get((sp_row, sp_col))
                            if existing_idx is not None:
                                if cells[existing_idx]["kind"] not in ("blank", "null"):
                                    continue
                                sp_style = cells[existing_idx]["style"]
                            else:
                                sp_style = {}
                            sp_eff_style, sp_has_default = style_idx.effective(sp_row, sp_col, sp_style)
                            sp_entry = {
                                "row": sp_row,
                                "col": sp_col,
                                "source": "",
                                "input_kind": "spilled",
                                "kind": "spilled",
                                "style": sp_style,
                                "spill_origin": address(ar, ac),
                            }
                            if include_merges and (ar, ac) in fixed_members:
                                sp_entry["fixed_array_member"] = True
                            if sp_has_default:
                                sp_entry["effective_style"] = sp_eff_style
                            if isinstance(sp_val, FormulaError):
                                sp_entry.update(value=None, display=sp_val.code, error=str(sp_val), calculation="error")
                            else:
                                _apply_display(sp_entry, sp_val, sp_eff_style, sp_has_default)
                            if preview:
                                if isinstance(sp_entry["value"], str):
                                    sp_entry.update(value=None, value_omitted=True)
                                for field in ("display", "error"):
                                    if field in sp_entry and len(sp_entry[field]) > 128:
                                        sp_entry[field] = sp_entry[field][:128] + "…"
                            if existing_idx is not None:
                                for att_k in ("hyperlink", "comment"):
                                    if att_k in cells[existing_idx]:
                                        sp_entry[att_k] = cells[existing_idx][att_k]
                                old_size = len(encoded(cells[existing_idx]).encode())
                                new_size = len(encoded(sp_entry).encode())
                                size.bytes += new_size - old_size
                                size.check()
                                cells[existing_idx] = sp_entry
                            else:
                                sp_atts = att_map.pop((sp_row, sp_col), None)
                                if sp_atts:
                                    attachments.attach_to_cell(sp_entry, sp_atts, preview=preview, full_text_len=0)
                                size.bytes += len(encoded(sp_entry).encode()) + int(bool(cells))
                                size.check()
                                cells.append(sp_entry)
                                needs_sort = True
                    if att_map:
                        for (att_row, att_col), cell_atts in sorted(att_map.items()):
                            require(time.monotonic() <= deadline, "TIMEOUT", "Read exceeded its time budget")
                            eff_style, has_default = style_idx.effective(att_row, att_col, {})
                            blank_entry = {
                                "row": att_row,
                                "col": att_col,
                                "source": "",
                                "input_kind": "auto",
                                "kind": "blank",
                                "value": None,
                                "display": "",
                                "style": {},
                                "calculation": "current",
                            }
                            if has_default:
                                blank_entry["effective_style"] = eff_style
                            if attachments.attach_to_cell(blank_entry, cell_atts, preview=preview, full_text_len=0):
                                size.bytes += len(encoded(blank_entry).encode()) + int(bool(cells))
                                size.check()
                                cells.append(blank_entry)
                                needs_sort = True
                    if needs_sort:
                        cells.sort(key=lambda c: (c["row"], c["col"]))
                    if not native and not include_merges:
                        conditional_display.apply(self, response, sheet, rows, c1, c2, style_idx, preview, deadline, effective_cancel)
                    # Register visible range only when this cached read actually encountered pending cells.
                    if is_cached and had_pending and self.worker is not None:
                        if "rows" in args:
                            for rect in self._row_run_rects(sheet, rows, c1, c2, cap=16):
                                self.worker.set_visible_range(rect)
                        else:
                            self.worker.set_visible_range((sheet, r1, c1, r2, c2))
                    # The stored charts are attached after the cells are sized: they never count against the read's limit.
                    if native: response.update(self.native_catalog(charts=True,chart_sheet=sheet))
                    ok = True
                    return response
            finally:
                self.db.execute("ROLLBACK")
                if ok:
                    self.flush_results()
                else:
                    self._calculators.clear()

    def read_styles(self, sheet, args):
        r1,c1,r2,c2=rectangle(args)
        expected=args.get("expected_state")
        require(isinstance(expected,str) and bool(expected),"INVALID_ARGUMENT","Style reads require expected_state")
        with self.lock:
            deadline=time.monotonic()+2;self.refresh(deadline=deadline);self.db.execute("BEGIN")
            try:
                self.refresh(deadline=deadline)
                require(expected==self.state(),"STALE_STATE","Workbook changed. Copy formatting again",409)
                sheet=self.sheet(sheet);rows=[];response={"state":self.state(),"sheet":sheet,"range":[r1,c1,r2,c2],"rows":rows}
                size=len(encoded(response).encode())
                with sql_deadline(self.db,deadline):
                    style_idx = sheet_styles_index(self.db, sheet)
                    for row in range(r1,r2+1):
                        require(time.monotonic()<=deadline,"TIMEOUT","Style read exceeded two seconds")
                        # Select only style metadata: large inputs and broken formulas are irrelevant.
                        stored={col:validate_style(json.loads(style)) for col,style in self.db.execute("SELECT col,style FROM cells WHERE sheet_id=? AND row=? AND col BETWEEN ? AND ? ORDER BY col",(sheet,row,c1,c2))}
                        if style_idx:
                            values=[style_idx.effective(row, col, stored.get(col, {}))[0] for col in range(c1,c2+1)]
                        else:
                            values=[stored.get(col,{}) for col in range(c1,c2+1)]
                        size+=len(encoded(values).encode())+int(bool(rows));require(size<=4*1024*1024,"READ_LIMIT","Style response exceeds 4 MiB; copy a smaller range")
                        rows.append(values)
                require(time.monotonic()<=deadline,"TIMEOUT","Style read exceeded two seconds")
                return response
            finally:self.db.execute("ROLLBACK")

    def navigate(self, sheet, args):
        row=integer(args.get("row"),1,MAX_ROWS,"row");col=integer(args.get("col"),1,MAX_COLS,"col")
        direction=args.get("direction")
        require(direction in ("up","down","left","right"),"INVALID_ARGUMENT","Direction must be up, down, left or right")
        expected=args.get("expected_state")
        require(isinstance(expected,str) and bool(expected),"INVALID_ARGUMENT","Navigation requires the reviewed expected_state")
        vertical=direction in ("up","down");step=-1 if direction in ("up","left") else 1
        moving,fixed=("row","col") if vertical else ("col","row")
        position=row if vertical else col;maximum=MAX_ROWS if vertical else MAX_COLS
        with self.lock:
            deadline=time.monotonic()+2;self.refresh(deadline=deadline);self.db.execute("BEGIN")
            try:
                self.refresh(deadline=deadline)
                require(expected==self.state(),"STALE_STATE","Workbook changed. Refresh before navigating",409)
                with sql_deadline(self.db,deadline):
                    identity=self.sheet(sheet);input_bytes=0
                    def occupied(item):
                        nonlocal input_bytes
                        if item is None:return False
                        input_bytes+=len(encoded(item).encode())
                        require(input_bytes<=4*1024*1024,"READ_LIMIT","Navigation inputs exceed 4 MiB; use a nearer address")
                        return typed(item)["kind"] not in ("blank","null")
                    current=occupied(self.raw(identity,row,col));target=position;mode=None
                    if 1<=position+step<=maximum:
                        operator,order=(">","ASC") if step>0 else ("<","DESC")
                        records=self.db.execute(f"SELECT row,col,source,kind,style FROM cells WHERE sheet_id=? AND {fixed}=? AND {moving}{operator}? ORDER BY {moving} {order} LIMIT ?",
                            (identity,col if vertical else row,position,MAX_CELLS+1))
                        for count,(r,c,source,kind,style) in enumerate(records,1):
                            require(time.monotonic()<=deadline,"TIMEOUT","Navigation exceeded its time budget")
                            require(count<=MAX_CELLS,"NAVIGATION_LIMIT","Boundary scan exceeds 10,000 stored cells; use a nearer address")
                            value=r if vertical else c
                            present=occupied({"source":source,"kind":kind,"style":json.loads(style)})
                            if mode is None:mode="block" if current and value==position+step and present else "seek"
                            if mode=="block":
                                if value!=target+step or not present:break
                                target=value
                            elif present:target=value;break
                        else:
                            if mode!="block":target=maximum if step>0 else 1
                    return {"state":self.state(),"sheet":identity,"row":target if vertical else row,"col":col if vertical else target,"basis":"stored_inputs"}
            finally:self.db.execute("ROLLBACK")

    def summary(self, sheet, args, *, cancel_event=None):
        """Stored selection, one read snapshot, no hooks/history/cache writes."""
        from .calculation_wait import wait_and_pin

        require("rows" not in args,"INVALID_ARGUMENT","Summary requires one rectangle, not projected rows")
        r1,c1,r2,c2=rectangle(args)
        deadline=time.monotonic()+2
        with wait_and_pin(
            self,
            lambda b: [(b.sheet(sheet), r1, c1, r2, c2)],
            deadline=deadline,
            cancel_event=cancel_event,
        ) as calc:
            read_deadline = max(deadline, time.monotonic() + 2)
            with sql_deadline(self.db, read_deadline, cancel_event=cancel_event):
                sid=self.sheet(sheet)
                calc.ensure_spills(sid)
                count=numeric_count=error_count=source_bytes=0
                total=0.0;numeric_error=None;errors=[]
                seen_coords=set()
                for row,col,source,kind,style in self.range_cells(sid,range(r1,r2+1),c1,c2,read_deadline):
                    require(time.monotonic()<=read_deadline,"TIMEOUT","Summary exceeded its time budget")
                    source_bytes+=len(source.encode())+len(style.encode())
                    require(source_bytes<=4*1024*1024,"READ_LIMIT","Summary inputs exceed 4 MiB; select a smaller rectangle")
                    item=typed({"source":source,"kind":kind,"style":json.loads(style)})
                    if item["kind"] in ("blank","null") and (sid,row,col) in calc.spilled_cells:
                        continue
                    seen_coords.add((row,col))
                    try:
                        if item["kind"] == "error":
                            count+=1;error_count+=1
                            if len(errors)<100:errors.append({"row":row,"col":col,"code":item["source"]})
                            continue
                        value=calc.cell(sid,row,col) if item["kind"] in EVALUATED else item["value"]
                    except FormulaError as error:
                        count+=1;error_count+=1
                        if len(errors)<100:errors.append({"row":row,"col":col,"code":error.code})
                        continue
                    if value is not None:count+=1
                    if type(value) in (int,float):
                        numeric_count+=1
                        if numeric_error is None:
                            total+=value
                            if not math.isfinite(total):numeric_error="#NUM!"
                if calc.spilled_cells:
                    added_spilled_errors=False
                    for (sp_sheet,sp_row,sp_col),(_,sp_val) in sorted(calc.spilled_cells.items()):
                        if sp_sheet!=sid or not (r1<=sp_row<=r2 and c1<=sp_col<=c2) or (sp_row,sp_col) in seen_coords:
                            continue
                        require(time.monotonic()<=read_deadline,"TIMEOUT","Summary exceeded its time budget")
                        if isinstance(sp_val,FormulaError):
                            count+=1;error_count+=1
                            errors.append({"row":sp_row,"col":sp_col,"code":sp_val.code})
                            added_spilled_errors=True
                            continue
                        if sp_val is not None:count+=1
                        if type(sp_val) in (int,float):
                            numeric_count+=1
                            if numeric_error is None:
                                total+=sp_val
                                if not math.isfinite(total):numeric_error="#NUM!"
                    if added_spilled_errors:
                        errors.sort(key=lambda e:(e["row"],e["col"]))
                        errors=errors[:100]
                available=not error_count and numeric_error is None
                return {"state":self.state(),"sheet":sid,"range":[r1,c1,r2,c2],
                        "selected_cells":(r2-r1+1)*(c2-c1+1),"count":count,"numeric_count":numeric_count,
                        "sum":total if available else None,
                        "average":total/numeric_count if available and numeric_count else None,
                        "error_count":error_count,"errors":errors,"errors_truncated":error_count>len(errors),"numeric_error":numeric_error}

    def native_catalog(self, *, omissions=False, charts=False, db=None, chart_sheet=None):
        """Names and binding labels (and optionally other native objects and charts) in the current read snapshot, for export reports.

        `charts` adds chart_entries (export_charts.collect) and chart_sheets (sheet id to name), which an export writes
        charts from; with `chart_sheet` (a selection export) only that sheet's charts are collected."""
        from .relational import objects
        from .bindings import label as binding_label
        db=self.db if db is None else db
        found=list(objects(db))
        result={'native_bindings':[binding_label(db,item) for kind,item in found if kind=='binding'],
                'native_names':[item['name'] for kind,item in found if kind=='name']}
        if omissions:result.update(native_omissions=[item['name'] for kind,item in found if kind not in ('name','binding')],native_views=[item['name'] for kind,item in found if kind=='view'])
        if charts:
            from .export_charts import collect
            result.update(chart_entries=collect(db,chart_sheet),chart_sheets=dict(db.execute("SELECT id,name FROM sheets")))
        return result

    def read_workbook(self, *, require_values=False, include_spills=True, fallback_seconds=2.0, cancel_event=None):
        """One bounded read transaction, including every sheet and formula dependency."""
        from .calculation_wait import StoredValueReader, wait_and_pin
        from .interchange import validate_sheet_names

        def _collect(calc, read_deadline):
            with sql_deadline(self.db, read_deadline, cancel_event=cancel_event):
                catalog = list(self.db.execute("SELECT id,name FROM sheets ORDER BY position,id LIMIT 65"))
                validate_sheet_names([name for _, name in catalog])
                rows = self.db.execute("SELECT sheet_id,row,col,source,kind,style FROM cells ORDER BY sheet_id,row,col LIMIT ?", (MAX_CELLS + 1,))
                result = {"state": self.state(), "sheets": [{"name": name, "cells": []} for _, name in catalog]}
                result.update(self.native_catalog(omissions=True))
                targets = {key: result["sheets"][index]["cells"] for index, (key, _) in enumerate(catalog)}
                size = 0
                if include_spills:
                    for sheet_id, _ in catalog:
                        calc.ensure_spills(sheet_id)
                for count, (sheet, row, col, source, kind, style) in enumerate(rows, 1):
                    require(count <= MAX_CELLS, "LIMIT", "Workbook export exceeds 10,000 stored cells")
                    require(time.monotonic() <= read_deadline, "TIMEOUT", "Workbook export exceeded its time budget")
                    item = typed({"source": source, "kind": kind, "style": json.loads(style)})
                    cell = {"row": row, "col": col, "source": source, "kind": item["kind"], "style": item["style"]}
                    try:
                        if item["kind"] == "error":
                            cell.update(value=None, display=item["source"], error=item["source"], calculation="current")
                        else:
                            value = calc.cell(sheet, row, col) if item["kind"] in EVALUATED else item["value"]
                            cell.update(value=value, calculation="current")
                            if isinstance(value, Temporal):
                                cell["value_kind"] = value.kind
                    except FormulaError as error:
                        if not require_values and not getattr(error, "storable", True) and error.code == "#LIMIT!":
                            cell.update(value=None, calculation="pending")
                        else:
                            cell.update(value=None, calculation="error", error=str(error))
                    if item["kind"] == "formula":
                        # As in WorkbookStream: a source no transform can read keeps the identity as stored.
                        for identity, name in catalog:
                            if identity in cell["source"]:
                                try:
                                    cell["source"] = rename_sheet_references(cell["source"], identity, name)
                                except FormulaError:
                                    pass
                    size += len(encoded(cell).encode())
                    require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                    targets[sheet].append(cell)
                if include_spills and calc.spilled_cells:
                    existing_by_sheet = {sid: {(c["row"], c["col"]): idx for idx, c in enumerate(cells_list)} for sid, cells_list in targets.items()}
                    dirty_sheets = set()
                    for (sp_sheet, sp_row, sp_col), (origin_key, sp_val) in sorted(calc.spilled_cells.items()):
                        if sp_sheet not in targets:
                            continue
                        require(time.monotonic() <= read_deadline, "TIMEOUT", "Workbook export exceeded its time budget")
                        _, ar, ac = origin_key
                        sheet_cells = targets[sp_sheet]
                        existing_idx = existing_by_sheet[sp_sheet].get((sp_row, sp_col))
                        if existing_idx is not None:
                            if sheet_cells[existing_idx]["kind"] not in ("blank", "null"):
                                continue
                            sp_style = sheet_cells[existing_idx]["style"]
                        else:
                            sp_style = {}
                        sp_entry = {
                            "row": sp_row,
                            "col": sp_col,
                            "source": "",
                            "kind": "spilled",
                            "style": sp_style,
                            "spill_origin": address(ar, ac),
                        }
                        if isinstance(sp_val, FormulaError):
                            sp_entry.update(value=None, calculation="error", error=str(sp_val))
                        else:
                            sp_entry.update(value=sp_val, calculation="current")
                            if isinstance(sp_val, Temporal):
                                sp_entry["value_kind"] = sp_val.kind
                        if existing_idx is not None:
                            size += len(encoded(sp_entry).encode()) - len(encoded(sheet_cells[existing_idx]).encode())
                            require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                            sheet_cells[existing_idx] = sp_entry
                        else:
                            size += len(encoded(sp_entry).encode())
                            require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                            sheet_cells.append(sp_entry)
                            dirty_sheets.add(sp_sheet)
                    for sp_sheet in dirty_sheets:
                        targets[sp_sheet].sort(key=lambda c: (c["row"], c["col"]))
                from . import attachments
                if attachments.has_table(self.db):
                    att_by_sheet = {}
                    for att_sid, att_r, att_c, att_k, att_raw in self.db.execute(
                        "SELECT sheet_id, row, col, kind, payload FROM dh_cell_attachments ORDER BY sheet_id, row, col, kind"
                    ):
                        require(time.monotonic() <= read_deadline, "TIMEOUT", "Workbook export exceeded its time budget")
                        if att_sid not in targets:
                            continue
                        att_by_sheet.setdefault(att_sid, {}).setdefault((att_r, att_c), {})[att_k] = json.loads(att_raw)
                    for att_sid, coord_map in att_by_sheet.items():
                        sheet_cells = targets[att_sid]
                        by_coord = {(c["row"], c["col"]): c for c in sheet_cells}
                        added_blank = False
                        for (att_r, att_c), cell_atts in sorted(coord_map.items()):
                            require(time.monotonic() <= read_deadline, "TIMEOUT", "Workbook export exceeded its time budget")
                            existing_cell = by_coord.get((att_r, att_c))
                            if existing_cell is not None:
                                old_len = len(encoded(existing_cell).encode())
                                text_len = len(existing_cell["value"]) if existing_cell["kind"] == "text" and isinstance(existing_cell.get("value"), str) else 0
                                attachments.attach_to_cell(existing_cell, cell_atts, preview=False, full_text_len=text_len)
                                size += len(encoded(existing_cell).encode()) - old_len
                                require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                            else:
                                blank_entry = {
                                    "row": att_r,
                                    "col": att_c,
                                    "source": "",
                                    "kind": "blank",
                                    "style": {},
                                    "value": None,
                                    "calculation": "current",
                                }
                                if attachments.attach_to_cell(blank_entry, cell_atts, preview=False, full_text_len=0):
                                    size += len(encoded(blank_entry).encode())
                                    require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                                    sheet_cells.append(blank_entry)
                                    added_blank = True
                        if added_blank:
                            sheet_cells.sort(key=lambda c: (c["row"], c["col"]))
                # As in read: the stored charts are attached after the cells are sized.
                result.update(self.native_catalog(charts=True))
                from .geometry_interchange import read_sheet_geometry
                from .xlsx_tables import collect_export_catalog
                from .fixed_arrays import ranges_on
                for sheet_entry, (sheet_id, _) in zip(result["sheets"], catalog):
                    if fixed := ranges_on(self, sheet_id):
                        size += len(encoded(fixed).encode())
                        require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                        sheet_entry["fixed_arrays"] = fixed
                    geom = read_sheet_geometry(self.db, sheet_id)
                    if geom:
                        size += len(encoded(geom).encode())
                        require(size <= 4 * 1024 * 1024, "READ_LIMIT", "Workbook snapshot exceeds 4 MiB")
                        sheet_entry["geometry"] = geom
                exp_cat = collect_export_catalog(self.db, catalog)
                result["defined_names"] = exp_cat["defined_names"]
                result["sheet_tables"] = exp_cat["sheet_tables"]
                result["auto_filters"] = exp_cat["auto_filters"]
                return result

        deadline = time.monotonic() + 5
        if require_values:
            with wait_and_pin(self, None, deadline=deadline, cancel_event=cancel_event) as calc:
                return _collect(calc, max(deadline, time.monotonic() + 5))

        with self.lock:
            self.refresh(deadline=deadline)
            self.db.execute("BEGIN")
            ok = False
            try:
                self.refresh(deadline=deadline)
                calc = StoredValueReader(
                    self,
                    deadline=deadline,
                    fallback_seconds=fallback_seconds,
                    allow_pending_error=False,
                    include_spills=include_spills,
                )
                result = _collect(calc, deadline)
                ok = True
                return result
            finally:
                self.db.execute("ROLLBACK")
                if ok:
                    self.flush_results()
                else:
                    self._calculators.clear()

    @contextmanager
    def stream_workbook(self, reserve=None, *, checkpoint=None):
        """Every sheet of one consistent workbook state, without the MAX_CELLS bound: a WorkbookStream yielding
        (sheet name, cells in row-major order) in display order.

        Under the workbook lock and inside one read transaction, the workbook is first checked against the export
        bounds (at most LARGE_CELLS cells and LARGE_SHEETS sheets, at most SNAPSHOT_BYTES of native file: LIMIT),
        and only then copied to a private snapshot file: `reserve()` returns a new empty private path for it (by
        default one in the system temporary directory), whose filesystem must keep SNAPSHOT_RESERVE bytes free after
        the copy (STORAGE_ERROR). The copy runs SNAPSHOT_PAGES pages at a time, calling checkpoint(0, phase) between
        steps; an exception it raises (cancellation, deadline) stops the copy. The cells are then read from the copy,
        so the long read neither holds the workbook lock nor keeps a read transaction open on the workbook, which
        would block its writers. The copy is deleted on exit. Cells are typed stored inputs as read_workbook returns
        them, except that formulas are not evaluated: a formula or unmaintained cell has no value or calculation."""
        from .xlsx_stream import LARGE_CELLS, LARGE_SHEETS
        checkpoint=checkpoint or (lambda completed,phase:None)
        snapshot=None
        try:
            # The lock is held for the whole copy: the copy's consistency rests on the read transaction of the
            # shared connection, which another thread holding the lock could otherwise end or write through.
            with self.lock:
                deadline=time.monotonic()+SNAPSHOT_SECONDS
                self.refresh(deadline=deadline)
                self.db.execute("BEGIN")
                try:
                    self.refresh(deadline=deadline)
                    with sql_deadline(self.db,deadline):
                        cells=self.db.execute("SELECT count(*) FROM (SELECT 1 FROM cells LIMIT ?)",(LARGE_CELLS+1,)).fetchone()[0]
                        require(cells<=LARGE_CELLS,"LIMIT",f"Whole-workbook export exceeds {LARGE_CELLS:,} stored cells")
                        sheets=self.db.execute("SELECT count(*) FROM sheets").fetchone()[0]
                        require(sheets<=LARGE_SHEETS,"LIMIT",f"Whole-workbook export exceeds {LARGE_SHEETS} sheets")
                        size=self.db.execute("PRAGMA page_count").fetchone()[0]*self.db.execute("PRAGMA page_size").fetchone()[0]
                        require(size<=SNAPSHOT_BYTES,"LIMIT",f"Whole-workbook export reads at most a {SNAPSHOT_BYTES//1024**2:,} MiB native file")
                        state=self.state()
                    if reserve is None:
                        descriptor,name=tempfile.mkstemp(prefix="snapshot-",suffix=".dhwb")
                        os.close(descriptor)
                        snapshot=Path(name)
                    else:
                        snapshot=Path(reserve())
                    require(size<=shutil.disk_usage(snapshot.parent).free-SNAPSHOT_RESERVE,"STORAGE_ERROR",
                            f"Not enough free disk space to copy the workbook for export: {size:,} bytes are needed, "
                            f"keeping {SNAPSHOT_RESERVE//1024**2} MiB free",409)
                    target=sqlite3.connect(snapshot)
                    try:
                        self.db.backup(target,pages=SNAPSHOT_PAGES,progress=lambda *_:checkpoint(0,"Copying workbook"),sleep=0.01)
                    finally:
                        target.close()
                finally:
                    self.db.execute("ROLLBACK")
            db=sqlite3.connect(snapshot.as_uri()+"?mode=ro",uri=True,isolation_level=None,check_same_thread=False)
            try:
                db.execute("BEGIN")
                catalog=list(db.execute("SELECT id,name FROM sheets ORDER BY position,id LIMIT ?",(LARGE_SHEETS+1,)))
                from .interchange import validate_sheet_names
                validate_sheet_names([name for _,name in catalog],LARGE_SHEETS)
                with closing(WorkbookStream(db,state,catalog,self.native_catalog(omissions=True,charts=True,db=db))) as stream:
                    yield stream
            finally:
                db.close()
        finally:
            if snapshot is not None:
                for path in (snapshot,snapshot.with_name(snapshot.name+"-journal")):
                    path.unlink(missing_ok=True)

    def plan_import(self,request):
        """Validate a workbook_import request before any change. Reviewed sheets come inline (at most 10,000 cells) or
        from a prepared stage, which is opened in one read snapshot and must still be what was reviewed: its content
        digest, and for a local file the source's recorded size and modification time."""
        from .interchange import validate_sheet_names
        from .fixed_arrays import check_import
        from .import_charts import check_records
        target=request.get("target","replace_empty")
        require(target in ("replace_empty","add_sheets"),"INVALID_ARGUMENT","target must be replace_empty or add_sheets")
        if "stage_id" not in request:
            require("stage_digest" not in request,"INVALID_ARGUMENT","stage_digest applies only with stage_id")
            sheets=request.get("sheets")
            require(isinstance(sheets,list) and all(isinstance(s,dict) for s in sheets),"INVALID_ARGUMENT","sheets must be an array of sheet objects")
            validate_sheet_names([s.get("name") for s in sheets])
            require(all(isinstance(s.get("cells"),list) for s in sheets),"INVALID_ARGUMENT","Each sheet needs cells")
            require(sum(len(s["cells"]) for s in sheets)<=MAX_CELLS,"LIMIT","Workbook import exceeds 10,000 stored cells")
            from . import attachments
            from .geometry_interchange import validate_import_geometry
            from .xlsx_tables import validate_import_defined_names
            geometries=[validate_import_geometry(s.get("geometry")) for s in sheets]
            check_import(geometries, sheets=sheets, existing=self.fixed_arrays, check=self.check_operation)
            defined_names=validate_import_defined_names(request.get("defined_names"),len(sheets))
            sheet_attachments=[]
            total_att=0
            for s in sheets:
                raw_atts=s.get("attachments") or []
                require(isinstance(raw_atts,list),"INVALID_ARGUMENT","Sheet attachments must be an array")
                require(len(raw_atts)<=attachments.MAX_ATTACHMENTS_PER_SHEET,"LIMIT",f"Sheet cell attachments exceed {attachments.MAX_ATTACHMENTS_PER_SHEET:,}")
                total_att+=len(raw_atts)
                require(total_att<=attachments.MAX_ATTACHMENTS_PER_WORKBOOK,"LIMIT",f"Workbook cell attachments exceed {attachments.MAX_ATTACHMENTS_PER_WORKBOOK:,}")
                norm_atts=[]
                for a in raw_atts:
                    require(isinstance(a,dict) and set(a)=={"row","col","kind","payload"},"INVALID_ARGUMENT","Each attachment must contain only row, col, kind, and payload")
                    ar=integer(a.get("row"),1,MAX_ROWS,"attachment row")
                    ac=integer(a.get("col"),1,MAX_COLS,"attachment col")
                    ak=a.get("kind")
                    ap=attachments.validate_attachment(ak,a.get("payload"))
                    norm_atts.append((ar,ac,ak,ap))
                sheet_attachments.append(norm_atts)
            # Reviewed chart records name their sheets by position among the imported sheets.
            charts=check_records(request.get("charts",[]),len(sheets))
            return {"target":target,"sheets":sheets,"stage":None,"names":[s["name"] for s in sheets],"counts":[len(s["cells"]) for s in sheets],"charts":charts,"geometries":geometries,"defined_names":defined_names,"attachments":sheet_attachments}
        require("sheets" not in request,"INVALID_ARGUMENT","Supply sheets or stage_id, not both")
        require("charts" not in request,"INVALID_ARGUMENT","charts come with sheets; a prepared stage holds its own")
        require("defined_names" not in request,"INVALID_ARGUMENT","defined_names come with sheets; a prepared stage holds its own")
        require(isinstance(request["stage_id"],str) and bool(request["stage_id"]),"INVALID_ARGUMENT","stage_id must be text")
        digest=request.get("stage_digest")
        require(isinstance(digest,str) and re.fullmatch(r"[0-9a-f]{64}",digest) is not None,"INVALID_ARGUMENT","stage_digest must be the reviewed SHA-256 digest")
        path=request.get(STAGE_PATH)
        require(isinstance(path,str),"JOB_NOT_FOUND","Import stage is unavailable; prepare the workbook again",404)
        from .import_stage import open_readonly
        from .xlsx_stream import LARGE_SHEETS
        stage=open_readonly(path)
        try:
            # Held until the last cell is loaded, so the cells loaded are the cells verified.
            stage.db.execute("BEGIN")
            with sql_deadline(stage.db,self.deadline,cancel_event=self.cancel_event):
                summary=stage.summary()
                # The recomputed digest must match both the review and the digest the stage was sealed with.
                require(stage.digest()==digest==summary.get("stage_digest"),"STALE_PLAN","The import stage is not the reviewed one; prepare the workbook again",409)
                source=summary.get("source")
                if isinstance(source,dict) and source.get("kind")=="path":
                    try: info=os.stat(source["path"])
                    except (OSError,KeyError,TypeError,ValueError) as error:
                        raise EngineError("STALE_PLAN","The source file is no longer available; prepare it again",409) from error
                    require((info.st_size,info.st_mtime_ns)==(source.get("size"),source.get("mtime_ns")),"STALE_PLAN",
                            "The source file changed after it was reviewed; prepare it again",409)
                names=stage.sheets(); counts=stage.sheet_counts(); temporal=stage.has_temporal(); charts=stage.chart_records(); geometries=stage.sheet_geometries(); defined_names=stage.defined_names()
            validate_sheet_names(names,limit=LARGE_SHEETS)
            check_records(charts,len(names))
            from .geometry_interchange import validate_import_geometry
            from .xlsx_tables import validate_import_defined_names
            geometries=[validate_import_geometry(g) for g in geometries]
            with sql_deadline(stage.db, self.deadline, cancel_event=self.cancel_event):
                check_import(geometries, stage=stage, existing=self.fixed_arrays, check=self.check_operation)
            defined_names=validate_import_defined_names(defined_names,len(names))
        except BaseException:
            stage.close()
            raise
        return {"target":target,"sheets":None,"stage":stage,"names":names,"counts":counts,"temporal":temporal,"charts":charts,"geometries":geometries,"defined_names":defined_names}

    @staticmethod
    def import_arguments(plan):
        """The structure event's description of an import: its target, each sheet's name and cell count, and its chart count."""
        return {"target":plan["target"],"sheets":[{"name":name,"cells":count} for name,count in zip(plan["names"],plan["counts"])],
                "charts":len(plan["charts"])}

    def _replacement_blocker(self):
        """Check stored content in the caller's snapshot, without loading cells or object payloads."""
        from . import attachments
        version=self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
        present=set()
        # Deleting sheets cascades to every namespace, including ones added in future versions.
        if version>=3:
            present.update(row[0] for row in self.db.execute("SELECT DISTINCT namespace FROM dh_objects"))
        if version>=4:
            present.update(row[0] for row in self.db.execute("SELECT DISTINCT kind FROM dh_relational"))
        if attachments.has_table(self.db) and self.db.execute("SELECT 1 FROM dh_cell_attachments LIMIT 1").fetchone():
            present.add("attachment")
        if present:
            labels={"table":"tables","query":"saved queries","relationship":"relationships","index":"indexes","source":"sheet sources",
                    "view":"saved views","name":"names","module":"Python modules","binding":"event bindings","chart":"charts",
                    "merges":"merged cells","sheet_table":"sheet tables","auto_filter":"auto-filters",
                    "attachment":"cell attachments","data_validation":"data validation rules",
                    "conditional_formatting":"conditional formatting","presentation":"sheet layout settings",
                    "list":"lists","records":"record identities","sheet_properties":"sheet properties",
                    "sheet_styles":"row or column styles","fixed_arrays":"fixed arrays"}
            found=[label for kind,label in labels.items() if kind in present]
            if present-labels.keys():found.append("other workbook metadata")
            listed=found[0] if len(found)==1 else ", ".join(found[:-1])+" or "+found[-1]
            return f"Whole-workbook import requires a destination without {listed}; create a new workbook"
        if self.db.execute("SELECT 1 FROM sheets LIMIT 1 OFFSET 1").fetchone():
            return "Whole-workbook import requires a single empty sheet; create a new workbook"
        if self.db.execute("SELECT 1 FROM cells LIMIT 1").fetchone():
            return "Whole-workbook import requires an empty destination; create a new workbook"
        return ""

    def import_target(self,args):
        """Review replacement eligibility. Apply checks again inside the write transaction."""
        expected=args.get("expected_state")
        require(set(args)=={"expected_state"} and isinstance(expected,str) and bool(expected),
                "INVALID_ARGUMENT","Import target review requires only expected_state")
        with self.lock:
            deadline=time.monotonic()+2
            self.refresh(deadline=deadline,settle=False)
            self.db.execute("BEGIN")
            try:
                self.refresh(deadline=deadline,settle=False)
                require(expected==self.state(),"STALE_STATE","Workbook changed. Review the import target again",409)
                with sql_deadline(self.db,deadline):
                    reason=self._replacement_blocker()
                return {"state":expected,"replace_empty":not reason,"reason":reason}
            finally:
                if self.db.in_transaction:self.db.execute("ROLLBACK")

    def import_workbook(self,plan):
        """Load a planned import in the open operation: replace an empty workbook's sheets, or add sheets after the existing ones."""
        from .interchange import fold_name
        names=plan["names"]
        if plan["target"]=="replace_empty":
            reason=self._replacement_blocker()
            require(not reason,"DESTINATION_NOT_EMPTY",reason)
            self.db.execute("DELETE FROM sheets")
            start=0
        else:
            existing={fold_name(name) for (name,) in self.db.execute("SELECT name FROM sheets")}
            conflicts=[name for name in names if fold_name(name) in existing]
            if conflicts:
                raise EngineError("SHEET_NAME_CONFLICT","Imported sheet names already exist in this workbook; rename them and import again",409,conflicts=conflicts)
            start=self.next_sheet_position()
            require(len(names)-1<=MAX_SHEET_POSITION-start,"POSITION_LIMIT","Reorder sheets before adding more; display positions are exhausted",409)
        identities=[str(uuid.uuid4()) for _ in names]
        if plan["stage"] is None:
            for index,(identity,sheet) in enumerate(zip(identities,plan["sheets"])):
                self.db.execute("INSERT INTO sheets VALUES(?,?,?)",(identity,sheet["name"],start+index))
                if sheet["cells"]: self.apply_edit(identity,sheet["cells"])
            plan_atts=plan.get("attachments") or ()
            if any(plan_atts):
                from . import attachments
                self.ensure_v14()
                for identity,norm_atts in zip(identities,plan_atts):
                    if not norm_atts: continue
                    rows_to_insert=[]
                    for ar,ac,ak,ap in norm_atts:
                        if ak=="rich_text":
                            dest_raw=self.raw(identity,ar,ac)
                            dest_typed=typed(dest_raw) if dest_raw is not None else None
                            require(dest_typed is not None and dest_typed["kind"]=="text",
                                    "INVALID_RICH_TEXT","Rich text requires a plain text cell")
                            ap=attachments.validate_rich_text(ap,max_len=len(dest_typed["value"]))
                        rows_to_insert.append((identity,ar,ac,ak,encoded(ap)))
                    self.db.executemany(
                        "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES (?,?,?,?,?) "
                        "ON CONFLICT(sheet_id, row, col, kind) DO UPDATE SET payload=excluded.payload",
                        rows_to_insert,
                    )
                    attachments.check_bounds(self.db,identity)
                attachments.check_bounds(self.db)
            # Imported cells are new structure, not edits: no change events, as for a staged import.
            fresh=set(identities)
            self.pending={key:change for key,change in self.pending.items() if key[0] not in fresh}
            marks=",".join("?"*len(identities))
            cells=self.db.execute(f"SELECT count(*) FROM cells WHERE sheet_id IN ({marks})",identities).fetchone()[0]
        else:
            cells=self.load_stage(plan["stage"],identities,names,start)
            if plan["temporal"]:self.db.execute("UPDATE dh_meta SET format_version=2 WHERE format_version=1")
        from .geometry_interchange import apply_sheet_geometries
        apply_sheet_geometries(self,identities,plan.get("geometries",()))
        from .xlsx_tables import apply_imported_tables_and_names
        reach=apply_imported_tables_and_names(self,identities,names,plan.get("geometries",()),plan.get("defined_names",()))
        if any(g.get("fixed_arrays") for g in plan["geometries"]):
            # Verify the actual destination after name and table rewrites, before after-structure handlers.
            from .fixed_arrays import validate_workbook
            with sql_deadline(self.db, self.deadline, cancel_event=self.cancel_event):
                validate_workbook(self.db, self.deadline)
        # Charts bind to the new sheets in this operation; past the workbook's chart limit they are left out and listed.
        from .import_charts import create
        made=create(self,plan["charts"],identities)
        result={"imported":{"sheets":len(names),"cells":cells,"charts":made["created"]}}
        if made["left_out"]:result["charts_left_out"]=made["left_out"]
        for extra_key in ("renamed_names","renamed_tables","names_left_out","tables_left_out"):
            if reach.get(extra_key):result[extra_key]=reach[extra_key]
        return result

    def load_stage(self,stage,identities,names,start):
        """Insert every staged cell straight into cells, in batches, without per-cell change images; the stage was
        validated when it was written. Deadline and cancellation are checked between batches and inside SQLite."""
        loaded=0;unmaintained=False;has_error=False
        with sql_deadline(self.db,self.deadline,cancel_event=self.cancel_event),sql_deadline(stage.db,self.deadline,cancel_event=self.cancel_event):
            for position,(identity,name) in enumerate(zip(identities,names)):
                self.db.execute("INSERT INTO sheets VALUES(?,?,?)",(identity,name,start+position))
                for rows in stage.iter_cells(position,batch=STAGE_BATCH):
                    self.check_operation()
                    self.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)",[(identity,*row) for row in rows])
                    loaded+=len(rows)
                    unmaintained=unmaintained or any(row[3]=="unmaintained" for row in rows)
                    has_error=has_error or any(row[3]=="error" for row in rows)
            self.check_operation()
        has_v14=stage.has_v14_features()
        if has_v14:
            from . import attachments
            self.ensure_v14()
            wb_att_count,wb_att_bytes=self.db.execute(
                "SELECT count(*), coalesce(sum(length(CAST(payload AS BLOB))), 0) FROM dh_cell_attachments"
            ).fetchone()
            with sql_deadline(self.db,self.deadline,cancel_event=self.cancel_event),sql_deadline(stage.db,self.deadline,cancel_event=self.cancel_event):
                for position,identity in enumerate(identities):
                    sheet_att_count=0
                    for rows in stage.iter_attachments(position,batch=STAGE_BATCH):
                        self.check_operation()
                        batch_bytes=sum(len(p.encode("utf-8")) for _,_,_,p in rows)
                        sheet_att_count+=len(rows)
                        wb_att_count+=len(rows)
                        wb_att_bytes+=batch_bytes
                        require(sheet_att_count<=attachments.MAX_ATTACHMENTS_PER_SHEET,"LIMIT",
                                f"Sheet cell attachments exceed {attachments.MAX_ATTACHMENTS_PER_SHEET:,}")
                        require(wb_att_count<=attachments.MAX_ATTACHMENTS_PER_WORKBOOK,"LIMIT",
                                f"Workbook cell attachments exceed {attachments.MAX_ATTACHMENTS_PER_WORKBOOK:,}")
                        require(wb_att_bytes<=attachments.MAX_ATTACHMENTS_TOTAL_BYTES,"LIMIT",
                                f"Workbook cell attachments exceed {attachments.MAX_ATTACHMENTS_TOTAL_BYTES//(1024*1024)} MiB")
                        self.db.executemany(
                            "INSERT INTO dh_cell_attachments(sheet_id, row, col, kind, payload) VALUES (?,?,?,?,?) "
                            "ON CONFLICT(sheet_id, row, col, kind) DO UPDATE SET payload=excluded.payload",
                            [(identity,r,c,k,p) for r,c,k,p in rows],
                        )
                    if sheet_att_count:
                        attachments.check_bounds(self.db,identity)
                attachments.check_bounds(self.db)
        elif has_error:
            self.ensure_v13()
        elif stage.has_v12_styles():
            self.ensure_v12()
        elif stage.has_v11_styles():
            self.ensure_v11()
        elif unmaintained:
            from .relational import ensure_version
            ensure_version(self,7)
        self.bulk_loaded=loaded
        return loaded

    def put(self, sheet, row, col, item, *, maintain_arrays=False):
        integer(row, 1, MAX_ROWS, "row")
        integer(col, 1, MAX_COLS, "col")
        if item is not None:
            typed(item)
            if item["kind"] in TEMPORAL_KINDS:
                self.db.execute("UPDATE dh_meta SET format_version=2 WHERE format_version=1")
            elif item["kind"] == "unmaintained" and self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 7:
                from .relational import ensure_version
                ensure_version(self,7)
            elif item["kind"] == "error":
                self.ensure_v13()
            if style_needs_v12(item["style"]):
                self.ensure_v12()
            elif style_needs_v11(item["style"]):
                self.ensure_v11()
            if item == BLANK_INPUT:
                item = None
        key = (sheet, row, col)
        before = self.raw(*key)
        self.check_operation()
        if before == item:
            return
        if not maintain_arrays and self.fixed_arrays and input_signature(before) != input_signature(item):
            from .fixed_arrays import check_target
            check_target(self.fixed_arrays, sheet, row, col, row, col)
        cell_change_count = self._cell_change_count
        require(cell_change_count + len(self.table_field_changes) + (key not in self.changes) <= MAX_CELLS,
                'LIMIT','Operation including generated edits exceeds 10,000 scalar fields')
        if key not in self.changes:
            require(cell_change_count < MAX_CELLS, "LIMIT", "Operation including Python edits exceeds 10,000 changed cells")
            self.changes[key] = [before, item]
            self._cell_change_count += 1
        else:
            self.changes[key][1] = item
        self.change_bytes += len(encoded([before, item]).encode())
        require(self.change_bytes <= 8 * 1024 * 1024, "LIMIT", "Operation before/after history exceeds 8 MiB")
        if item is None:
            self.db.execute("DELETE FROM cells WHERE sheet_id=? AND row=? AND col=?", key)
        else:
            self.db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?) ON CONFLICT(sheet_id,row,col) DO UPDATE SET source=excluded.source,kind=excluded.kind,style=excluded.style",
                            (*key, item["source"], item["kind"], encoded(item["style"])))
        if key in self.pending or input_signature(before) != input_signature(item):
            if key in self.pending:
                original = self.pending[key]["before"]
            elif self.structure_before_image is not None:
                original = self.structure_before_image(key, before)
            else:
                original = before
            if input_signature(original) == input_signature(item):
                self.pending.pop(key, None)
            else:
                self.pending[key] = {"sheet": sheet, "row": row, "col": col, "before": original, "after": item}

    def structural_put(self, key, item, origin=None):
        """A write made by a structural rewrite. Bindings skip it unless its content came from an earlier edit in this operation."""
        self.put(*key, item, maintain_arrays=True)
        self.structural_marks[key] = (origin or key) not in self.structure_touched

    def apply_edit(self, sheet, edits, *, preserve_inputs=False, copied=False, check_merges=True, attachment_mode="edit"):
        """copied: the edits paste cells read from the workbook, which may carry kind unmaintained."""
        require(isinstance(edits, list) and 0 < len(edits) <= MAX_CELLS, "LIMIT", "Provide 1 to 10,000 edits")
        coords = []
        for edit in edits:
            require(isinstance(edit, dict), "INVALID_ARGUMENT", "Each cell edit must be an object")
            row, col = edit.get("row"), edit.get("col")
            integer(row, 1, MAX_ROWS, "row")
            integer(col, 1, MAX_COLS, "col")
            if self.fixed_arrays and ("source" in edit or edit.get("clear") or edit.get("clear_input")):
                # An explicit clear of a projected child has no stored delta.
                from .fixed_arrays import check_target
                check_target(self.fixed_arrays, sheet, row, col, row, col)
            coords.append((row, col))
        if check_merges:
            from . import geometry
            geometry.check_cell_targets(self.db, sheet, coords)
        style_idx = sheet_styles_index(self.db, sheet)
        from . import attachments, validations
        has_att = attachment_mode != "none" and attachments.has_sheet_attachments(self.db, sheet)
        rich_text_cleared = 0
        clear_all_coords = []
        exempt_coords = getattr(self, "_validation_exempt_coords", None)
        for edit, (row, col) in zip(edits, coords):
            before_raw = self.raw(sheet, row, col)
            default_style = style_idx.effective(row, col, {})[0] if style_idx else None
            after_raw = edited(before_raw, edit, preserve_inputs=preserve_inputs, copied=copied, default_style=default_style)
            self.put(sheet, row, col, after_raw)
            if attachment_mode == "edit":
                if edit.get("clear"):
                    clear_all_coords.append((row, col))
                    if exempt_coords is not None:
                        exempt_coords.add((sheet, row, col))
                elif edit.get("clear_input"):
                    if exempt_coords is not None:
                        exempt_coords.add((sheet, row, col))
            if not has_att:
                continue
            if attachment_mode == "edit":
                if edit.get("clear"):
                    deleted = attachments.delete_for_cell(self, sheet, row, col, check_budget=False)
                    if "rich_text" in deleted:
                        rich_text_cleared += 1
                elif edit.get("clear_input"):
                    deleted = attachments.delete_for_cell(self, sheet, row, col, ("hyperlink", "rich_text"), check_budget=False)
                    if "rich_text" in deleted:
                        rich_text_cleared += 1
                elif "source" in edit:
                    before_typed = typed(before_raw) if before_raw is not None else None
                    after_typed = typed(after_raw) if after_raw is not None else None
                    after_is_text = after_typed is not None and after_typed["kind"] == "text"
                    before_is_text = before_typed is not None and before_typed["kind"] == "text"
                    if not after_is_text or not before_is_text or before_typed["value"] != after_typed["value"]:
                        if attachments.store(self, sheet, row, col, "rich_text", None, check_budget=False):
                            rich_text_cleared += 1
                elif edit.get("replace_style") and edit.get("style") == {}:
                    if attachments.store(self, sheet, row, col, "rich_text", None, check_budget=False):
                        rich_text_cleared += 1
            elif attachment_mode == "values":
                if edit.get("clear_input") or "source" in edit:
                    before_typed = typed(before_raw) if before_raw is not None else None
                    after_typed = typed(after_raw) if after_raw is not None else None
                    after_is_text = after_typed is not None and after_typed["kind"] == "text"
                    before_is_text = before_typed is not None and before_typed["kind"] == "text"
                    if not after_is_text or not before_is_text or before_typed["value"] != after_typed["value"]:
                        if attachments.store(self, sheet, row, col, "rich_text", None, check_budget=False):
                            rich_text_cleared += 1
        if attachment_mode == "edit":
            from . import conditional_formats as cf
            cleared = [coord for edit, coord in zip(edits, coords)
                       if edit.get("clear") or ("source" not in edit and not edit.get("clear_input")
                           and edit.get("replace_style") and edit.get("style")=={})]
            if cleared:
                cf.clear(self, sheet, cleared)
        if clear_all_coords:
            validations.clear_cells(self, sheet, clear_all_coords)
        return rich_text_cleared

    def _apply_paste_attachments(self, sheet, att_targets):
        """Copy/overwrite cell attachments for paste(mode='all') or list_edit(mode='all')."""
        from . import attachments
        sheet_has_att = attachments.has_sheet_attachments(self.db, sheet)
        any_incoming = any(
            any(value.get(k) is not None for k in attachments.KINDS)
            for _, _, value in att_targets
        )
        if not sheet_has_att and not any_incoming:
            return
        wrote_any = False
        for row, col, value in att_targets:
            raw_comment = value.get("comment")
            if isinstance(raw_comment, dict) and raw_comment.get("comment_omitted"):
                raise EngineError("INCOMPLETE_CLIPBOARD", "Use a full clipboard read, not a viewport comment preview")
            for att_kind in attachments.KINDS:
                raw_att = value.get(att_kind)
                if raw_att is not None:
                    if att_kind == "rich_text":
                        dest_raw = self.raw(sheet, row, col)
                        dest_typed = typed(dest_raw) if dest_raw is not None else None
                        if dest_typed is not None and dest_typed["kind"] == "text":
                            validated = attachments.validate_rich_text(raw_att, max_len=len(dest_typed["value"]))
                            attachments.store(self, sheet, row, col, "rich_text", validated, check_budget=False)
                            wrote_any = True
                        elif sheet_has_att or wrote_any:
                            attachments.store(self, sheet, row, col, "rich_text", None, check_budget=False)
                    else:
                        validated = attachments.validate_attachment(att_kind, raw_att)
                        attachments.store(self, sheet, row, col, att_kind, validated, check_budget=False)
                        wrote_any = True
                elif sheet_has_att or wrote_any:
                    attachments.store(self, sheet, row, col, att_kind, None, check_budget=False)
        if wrote_any:
            attachments.check_bounds(self.db, sheet)

    def hook_dispatch(self,method,args):
        if method=='sql':
            from . import sql_mutations
            return sql_mutations.execute_broker_sql(self,args)
        if method.startswith('table_'):
            from .relational_rows import dispatch
            return dispatch(self,method,args)
        from .references import resolve
        if method=='values':
            sheet,r1,c1,r2,c2=resolve(self,args['ref'],single=False);sheet=self.sheet(sheet)
            calculator=self.calculator(clock=self.operation_clock,transactional=True)
            return [[calculator.cell(sheet,row,col) for col in range(c1,c2+1)] for row in range(r1,r2+1)]
        if 'ref' in args:
            sheet,row,col,_,_=resolve(self,args['ref'],single=True);sheet=self.sheet(sheet)
        else:
            sheet=self.sheet(args['sheet']);row,col=args['row'],args['col'];integer(row,1,MAX_ROWS,'row');integer(col,1,MAX_COLS,'col')
        if method=='get':return self.raw(sheet,row,col)
        if method=='value':return self.calculator(clock=self.operation_clock,transactional=True).cell(sheet,row,col)
        require(method=='set','INVALID_HOOK','Unknown handler context method')
        source=args['source']
        require(type(source) in (str,int,float,bool) and (type(source) is not float or math.isfinite(source)),'CONTEXT_TYPE','set accepts text, a finite number or a boolean')
        if type(source) is bool:source='TRUE' if source else 'FALSE'
        elif type(source) is int:source=str(source)
        elif type(source) is float:source=interchange_text(source)
        self.apply_edit(sheet,[dict(row=row,col=col,source=source,kind=args.get('kind','auto'))])
        hook_coords = getattr(self, "_hook_edited_coords", None)
        if hook_coords is not None:
            hook_coords.add((sheet, row, col))

    def structure_hook(self,operation,request,phase,before,arguments=None):
        if not self.handler:return
        require(supports_structure(self.handler),'UNSUPPORTED_HOOK_SCOPE','Required handler must explicitly define top-level on_structure(context,event)')
        catalog=[dict(id=i,name=n,position=p) for i,n,p in self.db.execute('SELECT id,name,position FROM sheets ORDER BY position,id LIMIT 257')]
        require(len(catalog)<=256,'LIMIT','Structural events support at most 256 sheets')
        event=dict(phase=phase,action=request['action'],arguments=arguments if arguments is not None else {k:request[k] for k in ('sheet','name','start','count','order') if k in request},before=before if before is not None else catalog,after=catalog if phase=='after' else None)
        invoke(self.handler,event,operation,self.hook_dispatch,self.deadline,event='on_structure')
        return catalog

    def run_hooks(self, operation):
        from .bindings import admit,plan,skip,stored
        if not self.handler and not stored(self):
            return
        admission={}
        for round_index in range(16):
            if not self.pending and not self.pending_tables:
                return
            batch = [{**self.pending[key],"action":self.operation_action} for key in sorted(self.pending)]
            table_batch=[{**self.pending_tables[key],"operation_id":operation,"origin":"managed","action":self.operation_action,"round":round_index+1} for key in sorted(self.pending_tables,key=lambda key:(key[1],int(key[2])))]
            self.pending = {}
            self.pending_tables={}

            if self.handler:
                if batch:invoke(self.handler, batch, operation, self.hook_dispatch, self.deadline)
                if table_batch:
                    from .hooks import supports_event
                    require(supports_event(self.handler,'on_table_change'),'UNSUPPORTED_HOOK_SCOPE','Required handler must explicitly define on_table_change(context,changes)')
                    require(len(encoded(table_batch).encode())<=8*1024*1024,'LIMIT','Table hook change images exceed 8 MiB')
                    invoke(self.handler,table_batch,operation,self.hook_dispatch,self.deadline,event='on_table_change')
            # A handler may rewrite a structural record (same key, new content); only unchanged ones stay quiet.
            quiet=self.structural_records if round_index==0 else {}
            events=[change for change in batch if (key:=(change["sheet"],change["row"],change["col"])) not in quiet or quiet[key]!=change["after"]]
            calls=admit(self,plan(self,events,table_batch,include_previous_names=round_index == 0),admission)
            if calls:
                from .macro_runtime import invoke_bindings
                from .workbook_code import modules as code_modules
                sibling_modules={item['name']:item['source'] for item in code_modules(self.db)}
                skip(self,admission,invoke_bindings(calls,operation,self.hook_dispatch,self.deadline,workbook_modules=sibling_modules))
        require(not self.pending and not self.pending_tables, "HOOK_RECURSION", "Required handler or bindings exceeded 16 change rounds")

    def operation(self, operation_id):
        with self.lock:
            try: self.verify_file()
            except EngineError as error:
                error.body.update(outcome="unknown",operation_id=operation_id)
                raise
            row = self.db.execute("SELECT result FROM operations WHERE id=?", (operation_id,)).fetchone()
            if row is None:
                raise EngineError("OUTCOME_UNKNOWN", "No durable receipt. Do not assume rollback or repeat the operation",
                                  404,"unknown",operation_id=operation_id)
            return json.loads(row[0])

    def recorded_operation(self, operation, fingerprint):
        existing = self.db.execute("SELECT fingerprint,result FROM operations WHERE id=?", (operation,)).fetchone()
        if existing is None:
            return None
        require(existing[0] == fingerprint, "OPERATION_ID_REUSED", "Operation ID was used with different arguments", 409)
        receipt = json.loads(existing[1])
        if receipt["outcome"] != "committed":
            error = EngineError(receipt["code"],receipt["message"],receipt.get("http_status",409),receipt["outcome"])
            error.body=receipt
            raise error
        return receipt

    def mutate(self, request, **options):
        """Run one managed operation. See _mutate for the options."""
        try:
            return self._mutate(request, **options)
        except EngineError as error:
            review = error.body.get("review") or {}
            if not review.get("stale") or review["digest"] != request["view_review"].get("digest"):
                raise
        # The answer is right, but the service that asked has ended. Now this one knows the review too.
        return self._mutate(request, **options)

    def _mutate(self, request, *, cancel_event=None, on_commit=None, large_structure_progress=None):
        """on_commit is a service notification after a fresh commit, including when cache maintenance fails.
        It never runs for a receipt replay. Transactional workbook hooks run before commit.
        large_structure_progress is reserved for the service's confirmed structural worker."""
        require(isinstance(request, dict), "INVALID_ARGUMENT", "Operation must be an object")
        operation = request.get("operation_id")
        require(isinstance(operation, str) and len(operation) <= 100 and bool(operation), "OPERATION_ID", "An operation_id is required")
        try:
            operation.encode("utf-8")
        except UnicodeEncodeError as error:
            raise EngineError("OPERATION_ID","operation_id must be valid Unicode text") from error
        fingerprint = operation_fingerprint(request)
        staged = request.get("action")=="workbook_import" and "stage_id" in request
        large = large_structure_progress is not None
        if large:
            from . import large_structure
            require(request.get("action") in large_structure.ACTIONS, "INVALID_ARGUMENT", "Unsupported large structural action")
        from . import saved_views, structure_history
        # SQL that is new to this service compiles here, because SQLite can take long and must not hold the workbook.
        view_work = saved_views.prepare(self, request) if request.get("action") in saved_views.ACTIONS or "view_review" in request else {}
        answers = {key: request[key] for key in ANSWERS if key in request}
        request = {key: value for key, value in request.items() if key not in answers}
        with self.lock:
            self.cancel_event=cancel_event
            self.view_work = view_work
            try:
                self.verify_file()
                receipt = self.recorded_operation(operation, fingerprint)
                if receipt is not None:
                    return receipt
                # A released stage can only be answered from a stored receipt, as just tried. Nothing was admitted, so the
                # refusal names this operation and is rejected, as the engine's own request refusals are.
                if staged and not isinstance(request.get(STAGE_PATH),str):
                    raise EngineError("JOB_NOT_FOUND","Import stage is unavailable; prepare the workbook again",404,operation_id=operation)
                # Also before any transaction or write, after the stored receipts were consulted: rejected, naming the operation.
                if self.readonly: raise EngineError("READ_ONLY", "Workbook is open read-only", 403, operation_id=operation)
                if self.worker is not None:
                    # Release cursors on the worker's read connection before
                    # this operation needs SQLite's exclusive commit lock.
                    self.worker.wake()
                first_source = request.get("action") in ("source_save", "view_save") and self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 18
                self.deadline = time.monotonic() + (large_structure.SECONDS if large else STAGE_SECONDS if staged
                                                    else SOURCE_UPGRADE_SECONDS if first_source else OPERATION_SECONDS)
                self.bulk_loaded = 0
                self.refresh(deadline=self.deadline, settle=self.worker is None)
                self.changes, self.pending = {}, {}
                self._cell_change_count = 0
                self.pending_tables={};self.table_record_keys=set();self.table_field_changes=set();self._table_step_seq=self._table_change_count=0
                self.table_schema_keys=set();self.relational_before={}
                self.macro_diagnostics=None;self.binding_notices=[]
                self.structure_touched=set();self.structural_marks={};self.structural_records={}
                self.operation_clock = self._clock_source() if self._clock_source is not None else utc_clock()
                unverified_before=set(self.unverified_records)
                self.change_bytes = 0
                self.db.execute("BEGIN IMMEDIATE")
                # A different service may have committed this ID while we waited
                # for the writer lock. Replay outside new-operation rollback handling.
                receipt = self.recorded_operation(operation, fingerprint)
                if receipt is not None:
                    self.db.execute("ROLLBACK")
                    return receipt
            except Exception as error:
                if self.db.in_transaction:
                    try: self.db.execute("ROLLBACK")
                    except sqlite3.Error: pass
                if isinstance(error, EngineError):
                    if error.body.get("operation_id") != operation:
                        # A request refusal is not proof that another request
                        # using this ID cannot still commit.
                        error.body.update(outcome="unknown", operation_id=operation)
                    raise
                raise EngineError("OUTCOME_UNKNOWN", f"Operation admission was not confirmed: {error}. Reconcile the operation ID",
                                  409 if isinstance(error,(OSError,sqlite3.Error)) else 500,
                                  "unknown",operation_id=operation) from error
            in_transaction = True
            caches = {}
            import_plan = None
            store_before = self.store
            upgraded = False
            self._upgraded_calc = False
            self._hidden_rows_changed = False
            self._catalog_changed = False
            self._tx_fixed_arrays = None
            self._rehash = True
            self._validation_exempt_coords = set()
            self._hook_edited_coords = set()
            emptied_distrust = False
            cell_roots = []
            self.commit_roots, self.large_edit = None, large
            try:
                self.db.execute("SAVEPOINT operation_changes")
                if self.store is not None and (self.distrusted or self.data_version() != self.version):
                    self.store.empty()
                    self._rehash = False
                    emptied_distrust = True
                self.check_operation()
                # The writer lock closes the check/write race with independent tools.
                self.refresh(deadline=self.deadline, settle=self.worker is None)
                caches = {name: getattr(self, name) for name in COMMITTED_CACHES}
                require(request.get("expected_state") == self.state(), "STALE_STATE", "Workbook changed. Refresh and review the edit before retrying", 409)
                require(self.db.execute("SELECT revision FROM dh_meta").fetchone()[0]<MAX_REVISION,
                        "REVISION_LIMIT","Workbook revision limit reached; edits are unavailable without a format migration",409)
                try:
                    json.dumps(request,ensure_ascii=False,allow_nan=False).encode("utf-8")
                except UnicodeEncodeError as error:
                    raise EngineError("INVALID_ARGUMENT","Request text must be valid Unicode") from error
                require("label" not in request or isinstance(request["label"],str),"INVALID_ARGUMENT","Operation label must be text")
                kind = request.get("action")
                require(isinstance(kind,str),'INVALID_ARGUMENT','Operation action must be Text')
                if "error" in view_work:
                    raise view_work["error"]
                self.operation_action=kind
                require(not self.repair or kind=='table_repair','REPAIR_SCOPE','Repair handles admit only reviewed orphan repairs',409)
                require(not self.relational_issues or kind=='table_repair' and self.repair,'DATA_REPAIR_REQUIRED','Use the explicit restricted repair interface before ordinary mutations',409)
                from . import attachments, fixed_arrays, geometry, relational, validations, conditional_formats as cf
                sheet_structural = isinstance(kind, str) and kind in (
                    "sheet_add", "sheet_rename", "sheet_duplicate", "sheet_reorder", "sheet_delete",
                    "workbook_import", "rows_insert", "rows_delete", "columns_insert", "columns_delete",
                )
                table_structural = isinstance(kind, str) and kind in (
                    "sheet_table_save", "sheet_table_delete", "auto_filter_set", "auto_filter_clear",
                )
                structural=sheet_structural or kind in relational.STRUCTURAL or kind in ("module_save","module_delete","name_save","name_delete","binding_save","binding_delete","source_save","source_delete",*saved_views.ACTIONS)
                # Undo of an edit that moved a source puts back more than cells, so it counts as a structural edit itself.
                history = (self.undo if kind == "undo" else self.redo)[-1:] if kind in ("undo","redo") else ()
                restoring = bool(history) and history[0][3]
                structural = structural or restoring
                self._tx_structural = bool(structural)
                self._in_mutation = True
                from . import records
                outside_notices = saved_views.adopt(self)
                record_context={} if restoring else records.capture(self)  # The history entry holds the records too.
                recording = structure_history.Capture(self) if structural and not large and structure_history.affects_source(self, request) else None
                self.relational_before={item['id']:item for item in relational.tables(self.db)}
                import_plan=self.plan_import(request) if kind=="workbook_import" else None
                event_arguments=self.import_arguments(import_plan) if import_plan else None
                if large:
                    large_structure_progress("planning")
                    structure_plan = large_structure.plan(self, request)
                    self.check_operation()
                before_catalog=self.structure_hook(operation,request,'before',None,event_arguments) if (sheet_structural or table_structural) else None
                # Cells edited so far (by a before-structure handler) are not structural content when moved.
                self.structure_touched=set(self.changes)
                reference_report = {}
                sheet = self.sheet(request.get("sheet", "Sheet1")) if kind in ("edit", "paste", "move", "fill", "replace_all") else None
                if large:
                    structural_edit = large_structure.StagedEdit(self, structure_plan, large_structure_progress)
                    reference_report = structural_edit.apply()
                elif kind=="macro_run":
                    from .macros import run as run_macro
                    reference_report=run_macro(self,request)
                elif kind=="sql_execute":
                    from . import sql_mutations
                    reference_report=sql_mutations.mutate(self,request)
                elif kind in ("module_save","module_delete"):
                    from .workbook_code import mutate as mutate_code
                    reference_report=mutate_code(self,request)
                elif kind in ("binding_save","binding_delete"):
                    from .bindings import mutate as mutate_binding
                    reference_report=mutate_binding(self,request)
                elif kind in ("name_save","name_delete"):
                    from .names import mutate as mutate_name
                    reference_report=mutate_name(self,request)
                elif kind in ("source_save","source_delete"):
                    from .live_sources import mutate as mutate_source
                    reference_report=mutate_source(self,request)
                elif kind in saved_views.ACTIONS:
                    reference_report=saved_views.mutate(self,request)
                elif kind in ("chart_create","chart_update","chart_delete"):
                    from .charts import mutate as mutate_chart
                    reference_report=mutate_chart(self,request)
                elif kind in geometry.ACTIONS:
                    reference_report=geometry.mutate(self,request)
                elif kind in attachments.ACTIONS:
                    reference_report=attachments.mutate(self,request)
                elif kind in cf.ACTIONS:
                    reference_report=cf.mutate(self,request)
                elif kind in fixed_arrays.ACTIONS:
                    reference_report = fixed_arrays.mutate(self, request)
                elif kind in validations.ACTIONS:
                    reference_report=validations.mutate(self,request)
                elif kind == "sheet_styles_set":
                    from . import styles as sheet_styles_mod
                    reference_report=sheet_styles_mod.mutate(self,request)
                    if request.get("replace_style") and not request.get("style"):
                        sid = self.sheet(request.get("sheet","Sheet1"))
                        items = cf.rules(self.db,sid)
                        if items:
                            boxes = [[a,1,b,MAX_COLS] if request["axis"]=="row" else [1,a,MAX_ROWS,b]
                                     for a,b in request["ranges"]]
                            cf.store(self,sid,validations._carve_from_rules(items,boxes))
                elif kind in ("sheet_table_save", "sheet_table_delete", "auto_filter_set", "auto_filter_clear"):
                    from . import sheet_tables
                    reference_report=sheet_tables.mutate(self,request)
                elif kind in relational.ACTIONS:
                    reference_report=relational.mutate(self,request)
                elif kind=='list_edit':
                    from .record_operations import edit
                    reference_report=edit(self,request) or {}
                elif kind in ('list_declare','list_reconcile','list_forget'):
                    records.mutate(self,request)
                elif kind in ('metadata_set','metadata_delete'):
                    from .metadata import validate,name,presentation_needs_v10
                    identity=self.sheet(request.get('sheet','Sheet1'));namespace=request.get('namespace');identifier=name(request.get('id'))
                    require(namespace in ('presentation','list'),'INVALID_METADATA','Unsupported metadata namespace')
                    if kind=='metadata_set':
                        payload=validate(namespace,identifier,request.get('payload'),format_version=10)
                        need_v10=namespace=='presentation' and presentation_needs_v10(payload)
                        geometry.store_object(self,namespace,identity,identifier,payload,require_v10=need_v10)
                    else:
                        geometry.store_object(self,namespace,identity,identifier,None,require_v10=False)
                elif kind == "edit":
                    raw_cells = request.get("cells")
                    raw_atts = request.get("attachments")
                    if raw_atts is not None:
                        require(isinstance(raw_atts, list) and len(raw_atts) <= MAX_CELLS,
                                "LIMIT", "Attachments in edit must be an array of at most 10,000 items")
                    if raw_cells or raw_atts is None:
                        rt_cleared = self.apply_edit(sheet, raw_cells)
                        if rt_cleared:
                            reference_report["rich_text_cleared"] = rt_cleared
                    else:
                        require(isinstance(raw_cells, list) and len(raw_atts) > 0,
                                "LIMIT", "Provide 1 to 10,000 edits")
                    if raw_atts:
                        att_coords = []
                        att_parsed = []
                        for a in raw_atts:
                            require(isinstance(a, dict) and set(a) == {"row", "col", "kind", "payload"},
                                    "INVALID_ARGUMENT", "Each attachment must contain only row, col, kind, and payload")
                            ar = integer(a.get("row"), 1, MAX_ROWS, "row")
                            ac = integer(a.get("col"), 1, MAX_COLS, "col")
                            ak = a.get("kind")
                            att_coords.append((ar, ac))
                            att_parsed.append((ar, ac, ak, a.get("payload")))
                        geometry.check_cell_targets(self.db, sheet, att_coords)
                        for ar, ac, ak, ap in att_parsed:
                            if ak == "rich_text":
                                dest_raw = self.raw(sheet, ar, ac)
                                dest_typed = typed(dest_raw) if dest_raw is not None else None
                                require(dest_typed is not None and dest_typed["kind"] == "text",
                                        "INVALID_RICH_TEXT", "Rich text requires a plain text cell")
                                validated = attachments.validate_rich_text(ap, max_len=len(dest_typed["value"]))
                            else:
                                validated = attachments.validate_attachment(ak, ap)
                            attachments.store(self, sheet, ar, ac, ak, validated, check_budget=False)
                        attachments.check_bounds(self.db, sheet)
                    if "charts" in request:
                        # A one-sheet import's charts join the edit's operation: one undo step, one rollback.
                        from .import_charts import check_records, create
                        made = create(self, check_records(request["charts"], 1), [sheet])
                        if made["left_out"]: reference_report["charts_left_out"] = made["left_out"]
                elif kind == "paste":
                    rows = request.get("rows")
                    require(isinstance(rows, list) and len(rows) > 0 and all(isinstance(row, list) for row in rows), "INVALID_ARGUMENT", "Paste rows must be a nonempty matrix")
                    require(sum(len(row) for row in rows) <= MAX_CELLS, "LIMIT", "Paste exceeds 10,000 cells")
                    start_row = integer(request.get("row"), 1, MAX_ROWS, "row")
                    start_col = integer(request.get("col"), 1, MAX_COLS, "col")
                    origin_row=integer(request.get("origin_row",start_row),1,MAX_ROWS,"origin_row")
                    origin_col=integer(request.get("origin_col",start_col),1,MAX_COLS,"origin_col")
                    mode = request.get("mode", "all")
                    record_projection=boolean(request.get("record_projection",False),"record_projection")
                    require(mode in ("all", "values", "formats"), "INVALID_ARGUMENT", "Unknown paste mode")
                    paste_width = max((len(row) for row in rows), default=0)
                    confirm_discard = boolean(request.get("confirm_discard", False), "confirm_discard")
                    active_rel_merges, new_merges = geometry.prepare_paste_merges(
                        self, sheet, start_row, start_col, len(rows), max(1, paste_width), mode, request.get("merges"),
                    )
                    edits = []
                    att_targets = []
                    for dr, values in enumerate(rows):
                        for dc, value in enumerate(values):
                            require(isinstance(value, dict), "INVALID_ARGUMENT", "Paste cells must be objects")
                            row, col = start_row + dr, start_col + dc
                            if active_rel_merges and geometry.is_covered_offset(active_rel_merges, dr, dc):
                                continue
                            if mode == "all":
                                att_targets.append((row, col, value))
                            edit = {"row": row, "col": col}
                            require(mode != "all" or not value.get("fixed_array_member"), "FIXED_ARRAY_CONFLICT",
                                    "Copy fixed arrays as values or formats, or cut the complete array", 409)
                            require(mode != "all" or not value.get("source_omitted"), "INCOMPLETE_CLIPBOARD", "Use a full clipboard read, not a viewport source preview")
                            require(mode != "values" or not value.get("value_omitted"), "INCOMPLETE_CLIPBOARD", "Use calculated clipboard values, not viewport previews")
                            if not value or value.get("kind") == "blank":
                                if mode == "all":
                                    if not value:
                                        edits.append({**edit, "clear": True})
                                        continue
                                    edit["clear_input"] = True
                                elif mode == "values":
                                    edits.append({**edit, "clear_input": True})
                                    continue
                            if mode != "formats":
                                source = value.get("source", "")
                                if mode == "values":
                                    if value.get("kind") == "error":
                                        err_code = str(value.get("error") or value.get("source") or "").upper()
                                        require(err_code in CELL_ERRORS, "INVALID_ARGUMENT", "Invalid clipboard error literal")
                                        source, input_kind = err_code, "error"
                                    else:
                                        require("error" not in value and value.get("calculation") not in ("error", "pending"),
                                                "CALCULATION_ERROR", "Values-only paste cannot discard a formula error or pending result")
                                        require(value.get("kind") != "formula" or "value" in value,
                                                "CALCULATION_ERROR", "Formula clipboard cells require a calculated value")
                                        stored = value.get("value", source)
                                        require(isinstance(stored,(str,int,float,bool,type(None))),"INVALID_ARGUMENT","Clipboard values must be scalar")
                                        source = "" if stored is None else ("TRUE" if stored is True else "FALSE" if stored is False else str(stored))
                                        input_kind = value.get("value_kind") if value.get("value_kind") in TEMPORAL_KINDS else "null" if stored is None else "boolean" if type(stored) is bool else "number" if isinstance(stored, (int, float)) else "text"
                                else:
                                    require(isinstance(source,str),"INVALID_ARGUMENT","Clipboard source must be text")
                                    input_kind = value.get("input_kind", "text")
                                    if input_kind in ("auto", "formula") and source.startswith("="):
                                        source = copied_formula(source, row-integer(value.get("row"),1,MAX_ROWS,"source row"), col-integer(value.get("col"),1,MAX_COLS,"source column")) if record_projection else copied_formula(source, start_row-origin_row, start_col-origin_col)
                                if not edit.get("clear_input"):
                                    edit.update(source=source, kind=input_kind)
                            if mode != "values":
                                edit["style"] = value.get("style", {})
                                edit["replace_style"] = True
                            edits.append(edit)
                    if new_merges:
                        geometry.clear_paste_merge_covered(
                            self, sheet, new_merges,
                            require_confirm=(mode == "formats"), confirm_discard=confirm_discard,
                        )
                    if edits:
                        att_mode = "values" if mode == "values" else "none"
                        rt_cleared = self.apply_edit(sheet, edits, preserve_inputs=mode=="all", copied=True, check_merges=False, attachment_mode=att_mode)
                        if rt_cleared:
                            reference_report["rich_text_cleared"] = rt_cleared
                    if mode == "all" and att_targets:
                        self._apply_paste_attachments(sheet, att_targets)
                    if "clipboard_conditional_formats" in request:
                        require(mode in ("all","formats") and not record_projection and not request.get("list_values")
                                and paste_width and all(len(r)==paste_width for r in rows),
                                "INVALID_ARGUMENT","Conditional formats require rectangular paste")
                        cf.paste(self, sheet, [start_row,start_col,start_row+len(rows)-1,start_col+paste_width-1],
                                 request["clipboard_conditional_formats"], (origin_row,origin_col))
                    if "clipboard_validations" in request:
                        require("validations" not in request and mode == "all" and not record_projection
                                and not request.get("list_values") and "origin_row" in request and "origin_col" in request
                                and paste_width > 0 and all(len(r) == paste_width for r in rows),
                                "INVALID_ARGUMENT", "Validation clipboard requires a rectangular full paste with origin")
                        carried = validations.translate_clipboard(self, request["clipboard_validations"], origin_row,
                                                                 origin_col, start_row, start_col, len(rows), paste_width)
                        validations.apply_paste_rules(self, sheet, start_row, start_col, len(rows), paste_width, carried)
                    elif mode == "all" and "validations" in request:
                        validations.apply_paste_rules(self, sheet, start_row, start_col, len(rows), max(1, paste_width), request.get("validations"))
                    if new_merges:
                        geometry.apply_new_merges(self, sheet, new_merges)
                elif kind == "fill":
                    r1, c1, r2, c2 = rectangle(request)
                    fixed_arrays.check_target(self.fixed_arrays, sheet, r1, c1, r2, c2)
                    source = self.raw(sheet, r1, c1)
                    mode = request.get("mode", "copy")
                    require(mode in ("copy", "series", "down", "right"), "INVALID_ARGUMENT", "Fill mode must be copy, series, down or right")
                    merge_fill = geometry.plan_fill_merges(self.db, sheet, r1, c1, r2, c2, mode)
                    has_att = attachments.has_sheet_attachments(self.db, sheet)
                    wrote_att = False
                    if merge_fill is not None:
                        mh, mw, new_merges = merge_fill
                        seed_atts = attachments.stored_for_cell(self, sheet, r1, c1) if has_att else {}
                        seed_hl = seed_atts.get("hyperlink")
                        seed_rt = seed_atts.get("rich_text")
                        for tr in range(r1, r2 + 1, mh):
                            for tc in range(c1, c2 + 1, mw):
                                for r in range(tr, tr + mh):
                                    for c in range(tc, tc + mw):
                                        if r == tr and c == tc:
                                            if tr == r1 and tc == c1:
                                                continue
                                            item = copy.deepcopy(source) if source else None
                                            if item and typed(item)["kind"] == "formula":
                                                item["source"] = copied_formula(item["source"], tr - r1, tc - c1)
                                            self.put(sheet, r, c, item)
                                            if has_att:
                                                if seed_hl is not None:
                                                    attachments.store(self, sheet, r, c, "hyperlink", copy.deepcopy(seed_hl), check_budget=False)
                                                    wrote_att = True
                                                else:
                                                    attachments.store(self, sheet, r, c, "hyperlink", None, check_budget=False)
                                                if seed_rt is not None and item is not None and typed(item)["kind"] == "text":
                                                    attachments.store(self, sheet, r, c, "rich_text", copy.deepcopy(seed_rt), check_budget=False)
                                                    wrote_att = True
                                                else:
                                                    attachments.store(self, sheet, r, c, "rich_text", None, check_budget=False)
                                        else:
                                            self.put(sheet, r, c, None)
                                            if has_att:
                                                attachments.delete_for_cell(self, sheet, r, c, check_budget=False)
                        if wrote_att:
                            attachments.check_bounds(self.db, sheet)
                        geometry.apply_new_merges(self, sheet, new_merges)
                    else:
                        # Snapshot independent seeds before writing any destination.
                        seeds = {}
                        seed_atts = {}
                        seed_bytes = 0
                        for row, col in ([(r1,c) for c in range(c1,c2+1)] if mode=="down" else
                                         [(r,c1) for r in range(r1,r2+1)] if mode=="right" else [(r1,c1)]):
                            seeds[row,col] = self.raw(sheet,row,col)
                            seed_bytes += len(encoded(seeds[row,col]).encode())
                            if has_att:
                                atts = attachments.stored_for_cell(self, sheet, row, col)
                                if atts:
                                    seed_atts[row,col] = atts
                                    seed_bytes += len(encoded(atts).encode())
                            require(seed_bytes<=4*1024*1024,"LIMIT","Fill seeds exceed 4 MiB; select a smaller range")
                        if mode == "series":
                            seed = typed(source)
                            require(seed and seed["kind"] == "number", "INVALID_ARGUMENT", "Numeric series requires a numeric top-left seed")
                            step = request.get("step", 1)
                            require(type(step) in (int,float),"INVALID_ARGUMENT","Series step must be finite")
                            try:
                                step=float(step)
                            except OverflowError as error:
                                raise EngineError("INVALID_ARGUMENT","Series step must be finite") from error
                            require(math.isfinite(step), "INVALID_ARGUMENT", "Series step must be finite")
                        for row in range(r1, r2+1):
                            for col in range(c1, c2+1):
                                seed_row,seed_col = (r1,col) if mode=="down" else (row,c1) if mode=="right" else (r1,c1)
                                raw_seed = seeds[seed_row,seed_col]
                                item = dict(raw_seed) if raw_seed else None
                                if mode == "series":
                                    item["source"] = str(seed["value"] + step*((row-r1)*(c2-c1+1)+col-c1))
                                    item["kind"] = "number"
                                elif item and typed(item)["kind"] == "formula":
                                    item["source"] = copied_formula(item["source"], row-seed_row, col-seed_col)
                                self.put(sheet, row, col, item)
                                if has_att and (row, col) != (seed_row, seed_col):
                                    s_atts = seed_atts.get((seed_row, seed_col), {})
                                    s_hl = s_atts.get("hyperlink")
                                    s_rt = s_atts.get("rich_text")
                                    if s_hl is not None:
                                        attachments.store(self, sheet, row, col, "hyperlink", copy.deepcopy(s_hl), check_budget=False)
                                        wrote_att = True
                                    else:
                                        attachments.store(self, sheet, row, col, "hyperlink", None, check_budget=False)
                                    # Comments are NOT duplicated by fill (matching Excel).
                                    if mode != "series" and s_rt is not None and item is not None and typed(item)["kind"] == "text":
                                        attachments.store(self, sheet, row, col, "rich_text", copy.deepcopy(s_rt), check_budget=False)
                                        wrote_att = True
                                    else:
                                        attachments.store(self, sheet, row, col, "rich_text", None, check_budget=False)
                        if wrote_att:
                            attachments.check_bounds(self.db, sheet)
                    validations.fill_range(self, sheet, r1, c1, r2, c2, mode)
                    cf.fill(self, sheet, r1, c1, r2, c2, mode)
                elif kind == "move":
                    require(request.get("mode", "all") == "all", "UNSUPPORTED_PASTE_MODE", "Cut supports full paste only; use Copy for special paste")
                    r1, c1, r2, c2 = rectangle(request)
                    require(request.get("cut_state") == self.state(), "STALE_CUT", "Cut source changed. Copy or cut the range again", 409)
                    dest_row, dest_col = request.get("row"), request.get("col")
                    integer(dest_row, 1, MAX_ROWS-(r2-r1), "destination row")
                    integer(dest_col, 1, MAX_COLS-(c2-c1), "destination column")
                    reference_report = self.move_cells(sheet,(r1,c1,r2,c2),dest_row,dest_col)
                elif kind == "replace_all":
                    replacement = request.get("replacement")
                    require(isinstance(replacement, str), "INVALID_ARGUMENT", "Replacement must be text")
                    matches = self.matches(sheet, request, deadline=self.deadline, transactional=True)
                    geometry.check_cell_targets(self.db, sheet, [(m["row"], m["col"]) for m in matches])
                    needle = request["needle"]
                    needle_bytes, replacement_bytes = len(needle.encode()), len(replacement.encode())
                    replace_style_idx = sheet_styles_index(self.db, sheet) if request.get("field") == "display" else None
                    has_att = attachments.has_sheet_attachments(self.db, sheet)
                    rt_cleared = 0
                    for match in matches:
                        fixed_arrays.check_target(self.fixed_arrays, sheet, match["row"], match["col"], match["row"], match["col"])
                        item = self.raw(sheet, match["row"], match["col"])
                        source = match["text"] if request.get("field") == "display" else item["source"]
                        source_bytes = len(source.encode())+source.count(needle)*(replacement_bytes-needle_bytes)
                        if request.get("field") == "display" and item["kind"] == "auto" and item["source"].startswith("'"):
                            source_bytes += 1
                        require(source_bytes<=65536,"INVALID_INPUT","Cell source must be text no larger than 64 KiB")
                        # Validate expansion before allocating the replacement string.
                        replaced = source.replace(needle, replacement)
                        if replaced == source:
                            continue
                        if request.get("field") == "display":
                            item_typed = typed(item)
                            require(item_typed["kind"] == "text", "DISPLAY_REPLACEMENT_UNSUPPORTED", "Only text displays can be replaced without conversion. Search stored input for numbers, booleans or formulas")
                            eff_style = replace_style_idx.effective(match["row"], match["col"], item_typed["style"])[0] if replace_style_idx is not None else item_typed["style"]
                            require(display(item_typed["value"], eff_style) == item_typed["value"], "DISPLAY_REPLACEMENT_UNSUPPORTED", "Formatted text displays cannot be replaced without altering their source; search stored input instead")
                            if item["kind"] == "auto" and item["source"].startswith("'"):
                                replaced = "'"+replaced
                            else:
                                item["kind"] = "text"
                        item["source"] = replaced
                        self.put(sheet, match["row"], match["col"], item)
                        if has_att and attachments.store(self, sheet, match["row"], match["col"], "rich_text", None, check_budget=False):
                            rt_cleared += 1
                    if rt_cleared:
                        reference_report["rich_text_cleared"] = rt_cleared
                elif kind in ("undo", "redo"):
                    stack = self.undo if kind == "undo" else self.redo
                    require(bool(stack), "NO_HISTORY", f"Nothing to {kind}")
                    entries=list(stack[-1][1].items())
                    rows = [(key, *(reversed(pair) if kind == "undo" else pair)) for key, pair in entries if key[0] == "row"]
                    entries = [entry for entry in entries if entry[0][0] != "row"]
                    structure_history.restore_sheets(self, rows)
                    att_touched_sheets=set()
                    name_rewrites = []
                    check_tables = check_catalog = False
                    for key, (before, after) in (reversed(entries) if kind=='undo' else entries):
                        wanted, current = (before, after) if kind == "undo" else (after, before)
                        if key[0]=='table':
                            from .relational_rows import raw as row_raw,put as row_put
                            item=relational.table(self.db,key[1])
                            require(row_raw(self,item,key[2])==current,'HISTORY_CONFLICT','Undo record changed',409)
                            row_put(self,item,key[2],wanted)
                        elif key[0]=='table_step':
                            from .relational_rows import apply_step
                            item=relational.table(self.db,key[1])
                            apply_step(self,item,key[2],current,wanted)
                        elif key[0]=='chart':
                            from . import charts
                            require(charts.stored(self,key[1],key[2])==current,'HISTORY_CONFLICT','Undo chart changed',409)
                            charts.store(self,key[1],key[2],wanted)
                        elif key[0]=='dh_object':
                            from .metadata import presentation_needs_v10
                            from . import sheet_tables
                            _,ns,sid,ident=key
                            require(geometry.stored_object(self,ns,sid,ident)==current,'HISTORY_CONFLICT','Undo metadata changed',409)
                            need_v15=ns==validations.NAMESPACE and wanted is not None
                            need_v13=ns in (sheet_tables.SHEET_TABLE_NAMESPACE,sheet_tables.AUTO_FILTER_NAMESPACE) and wanted is not None
                            need_v12=ns==SHEET_STYLES_NAMESPACE and sheet_styles_needs_v12(wanted)
                            need_v11=ns==SHEET_STYLES_NAMESPACE and wanted is not None
                            need_v10=ns in (geometry.MERGE_NAMESPACE,geometry.SHEET_PROPS_NAMESPACE) or (ns=='presentation' and presentation_needs_v10(wanted))
                            if ns == cf.NAMESPACE:
                                cf.store(self, sid, wanted["rules"] if wanted else [])
                                continue
                            if ns == fixed_arrays.NAMESPACE:
                                fixed_arrays.store(self, sid, wanted["ranges"] if wanted else [])
                                continue
                            geometry.store_object(self,ns,sid,ident,wanted,require_v10=need_v10,require_v11=need_v11,require_v12=need_v12,require_v13=need_v13,require_v15=need_v15)
                            if ns==geometry.SHEET_PROPS_NAMESPACE:
                                geometry.validate_visible_sheets(self.db,code='LAST_VISIBLE_SHEET',status=400)
                            if ns in (sheet_tables.SHEET_TABLE_NAMESPACE,sheet_tables.AUTO_FILTER_NAMESPACE):
                                self._catalog_changed=True
                                if ns==sheet_tables.SHEET_TABLE_NAMESPACE:
                                    check_tables = True
                            if ns==validations.NAMESPACE and wanted is not None:
                                validations.validate_workbook(self.db)
                        elif key[0]=='dh_relational':
                            _,rkind,ident=key
                            require(relational.stored(self.db,rkind,ident)==current,'HISTORY_CONFLICT','Undo metadata changed',409)
                            if rkind == "name" and current is not None and wanted is not None:
                                name_rewrites.append((current, wanted))
                                continue
                            if rkind in ("source", "view"):
                                from .live_sources import store as store_definition
                                store_definition(self, wanted, rkind, ident, last=False)
                                check_catalog = True
                                continue
                            if wanted is None:
                                self.db.execute("DELETE FROM dh_relational WHERE kind=? AND id=?",(rkind,ident))
                            else:
                                relational.store(self,rkind,wanted)
                            self._catalog_changed=True
                        elif key[0]=='dh_attachment':
                            _,sid,arow,acol,akind=key
                            require(attachments.stored(self,sid,arow,acol,akind)==current,'HISTORY_CONFLICT','Undo attachment changed',409)
                            attachments.store(self,sid,arow,acol,akind,wanted,check_budget=False)
                            if wanted is not None:
                                att_touched_sheets.add(sid)
                        else:
                            require(self.raw(*key) == current, "HISTORY_CONFLICT", "Undo target changed", 409)
                            if restoring:self.structural_put(key, wanted)
                            else:self.put(*key, wanted, maintain_arrays=True)
                    if check_catalog:
                        relational.objects(self.db)
                    if restoring:
                        structure_history.restore_rows(self, rows)
                        structure_history.restore_sheets(self, rows, removed=True)
                    if name_rewrites:
                        from .names import apply_rewrites
                        apply_rewrites(self, name_rewrites)
                    if check_tables:
                        # A single cut can move several tables into one another's old positions.
                        sheet_tables.validate_workbook_tables(self.db)
                    for att_sid in att_touched_sheets:
                        attachments.check_bounds(self.db, att_sid)
                elif kind in ("rows_insert", "rows_delete", "columns_insert", "columns_delete"):
                    reference_report = self.change_structure(request)
                elif kind == "workbook_import":
                    reference_report=self.import_workbook(import_plan)
                elif kind == "sheet_add":
                    name = request.get("name", "Sheet")
                    self.check_name(name)
                    self.db.execute("INSERT INTO sheets VALUES(?,?,?)", (str(uuid.uuid4()), name, self.next_sheet_position()))
                elif kind == "sheet_rename":
                    target = self.sheet(request.get("sheet"))
                    self.check_name(request.get("name"))
                    reference_report = self.rename_references(target, request["name"])
                    self.db.execute("UPDATE sheets SET name=? WHERE id=?", (request["name"], target))
                elif kind == "sheet_duplicate":
                    target = self.sheet(request.get("sheet"))
                    self.check_name(request.get("name"))
                    reference_report = self.duplicate_sheet(target, request["name"])
                elif kind == "sheet_reorder":
                    order = request.get("order")
                    current = [row[0] for row in self.db.execute("SELECT id FROM sheets")]
                    require(isinstance(order, list) and all(isinstance(item,str) for item in order)
                            and len(order) == len(current) and set(order) == set(current), "INVALID_ARGUMENT", "Order must contain each sheet ID once")
                    self.db.executemany("UPDATE sheets SET position=? WHERE id=?", enumerate(order))
                elif kind == "sheet_delete":
                    target = self.sheet(request.get("sheet"))
                    require(self.db.execute("SELECT count(*) FROM sheets").fetchone()[0] > 1, "LAST_SHEET", "Cannot delete the last sheet")
                    geometry.check_sheet_delete(self.db, target)
                    reference_report = self.delete_sheet(target)
                else:
                    raise EngineError("UNSUPPORTED_OPERATION", f"Operation is not available: {kind}")
                # Inspect the final positions, including copied and bulk-shifted
                # anchors, before exposing any transformed records to after hooks.
                if sheet_structural or table_structural or kind == "move":
                    for area in self.fixed_arrays:
                        anchor = self.raw(*area.anchor)
                        require(anchor and anchor["kind"] in ("auto", "formula"), "REFERENCE_TRANSFORM_UNAVAILABLE",
                                "Cannot maintain a fixed array formula through this change", 409)
                # Records produced only by a structural rewrite are not cell-change events for bindings.
                self.structural_records={key:self.pending[key]['after'] for key,quiet in self.structural_marks.items() if quiet and key in self.pending}
                if large:
                    large_structure_progress("running_hooks")
                    self.check_operation()
                    self.structure_before_image = structural_edit.before_image
                try:
                    # Undo and Redo raise only the event after the change: an edit made before it could be in their way.
                    if sheet_structural or table_structural or restoring:self.structure_hook(operation,request,'after',before_catalog,event_arguments)
                finally:
                    self.structure_before_image = None
                if large:self.check_operation()
                self.run_hooks(operation)
                repaired_issues=None
                if kind=='table_repair':
                    from .relationships import finish_repair
                    finish_repair(self)
                    repaired_issues=relational.validate_data(self.db,relational.tables(self.db),self.deadline,repair=True)
                records.finish(self,request,record_context)
                # Undo of an edit of rows, columns or sheets returns cells that the user never typed again, so a rule that came
                # after them must not keep it from doing so. What a handler writes is checked like after any other edit.
                val_warnings, val_warning_count = validations.enforce_changes(
                    self,
                    action=None if restoring else kind,
                    exempt_coords=self._validation_exempt_coords,
                    hook_coords=self._hook_edited_coords,
                )
                if val_warning_count:
                    reference_report["validation_warnings"] = val_warnings
                    reference_report["validation_warning_count"] = val_warning_count
                self.check_operation()
                if large:
                    changed_cells = structural_edit.finish()
                    large_structure_progress("committing")
                if self.fixed_arrays or self._tx_fixed_arrays is not None:
                    with sql_deadline(self.db, self.deadline, cancel_event=self.cancel_event):
                        actual = fixed_arrays.validate_workbook(self.db, self.deadline)
                        require(actual == self.fixed_arrays, "FIXED_ARRAY_CONFLICT",
                                "Fixed array ownership changed outside the operation", 409)
                self.changes = {key: pair for key, pair in self.changes.items() if pair[0] != pair[1] or key in self.table_schema_keys}
                if self.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 9:
                    self.upgrade_calculation()
                upgraded = self._upgraded_calc
                # No formula can read a source. A name created for one can change results; live_sources then marks the catalog.
                resets_results = structural and kind not in ("source_save", "source_delete", *saved_views.ACTIONS)
                commit_spill_names, commit_has_tables = _spill_catalog(self.db)
                if self._rehash and self.store is not None:
                    if resets_results or self.table_record_keys or self._catalog_changed:
                        touched_sheets = {key[0] for key in self.changes if key[0] not in _NON_CELL_CHANGE_KEYS}
                        if large:
                            touched_sheets |= {sid for sid, _, _ in self.store.digests()}
                        elif sheet_structural:
                            if "sheet" in request:
                                try: touched_sheets.add(self.sheet(request["sheet"]))
                                except EngineError: pass
                            elif kind in ("rows_insert", "rows_delete", "columns_insert", "columns_delete"):
                                try: touched_sheets.add(self.sheet("Sheet1"))
                                except EngineError: pass
                            current_sheets = {row[0] for row in self.db.execute("SELECT id FROM sheets")}
                            touched_sheets |= {sid for sid, _, _ in self.store.digests() if sid not in current_sheets}
                        self.store.clear_results()
                        self.store.drop_digests(touched_sheets)
                        self.store.set_sheets_digest(sheets_digest(self.db))
                    else:
                        by_block = {}
                        cell_changes = []
                        for key, (before, after) in self.changes.items():
                            if key[0] in _NON_CELL_CHANGE_KEYS:
                                continue
                            cell_changes.append(key)
                            block_key = (key[0], (key[1] - 1) // BLOCK_ROWS)
                            by_block.setdefault(block_key, []).append((key[1], key[2], before, after))
                        digest_updates = []
                        for (sheet_id, block), block_changes in by_block.items():
                            existing = self.store.digest(sheet_id, block)
                            if existing is not None:
                                digest_updates.append((
                                    sheet_id,
                                    block,
                                    update_block_digest(self.db, sheet_id, block, existing, block_changes),
                                ))
                        if digest_updates:
                            self.store.set_digests(digest_updates)
                        if cell_changes and not upgraded:
                            cell_roots = self.calculation_roots(cell_changes)
                            spill_sheets = {
                                key[0]
                                for key in cell_changes
                                if _is_spill_candidate_item(
                                    self.changes[key][0], spill_names=commit_spill_names, has_tables=commit_has_tables
                                ) or _is_spill_candidate_item(
                                    self.changes[key][1], spill_names=commit_spill_names, has_tables=commit_has_tables
                                )
                            }
                            if spill_sheets and self.store.has_precedents():
                                for sid in sorted(spill_sheets):
                                    cell_roots.append((sid, 1, 1, MAX_ROWS, MAX_COLS))
                            if cell_roots:
                                self.store.add_roots(cell_roots)
                            for key in cell_changes:
                                self.store.delete_formula(key)
                        self.commit_roots = cell_roots
                from . import live_sources
                live_report = live_sources.finalize(self, restored=kind in ("undo", "redo"))
                if restoring:
                    from . import structure_history
                    structure_history.merge(self)
                for field in ("source_notices", "view_warnings", "broken_charts"):
                    notes = [*(outside_notices if field == "source_notices" else ()), *reference_report.get(field, ()), *live_report.get(field, ())]
                    if notes:
                        live_report[field] = notes
                reference_report.update(live_report)
                history = self.history_entry(kind, request, recording, structural and not restoring, reference_report)
                if history is not None and history[2] > MAX_HISTORY_BYTES and (
                        recording is not None or any(key[:2] in (("dh_relational", "source"), ("dh_relational", "view")) for key in history[1])):
                    if not answers.get("confirm_large_structure", False):
                        raise EngineError("LARGE_STRUCTURE_CONFIRMATION_REQUIRED", "This edit is too large for Undo and clears Undo and Redo. "
                                          "Confirm the reviewed edit to continue.", 409, expected_state=request["expected_state"], clears_history=True)
                    history = None
                    clears_history = True
                else:
                    clears_history = structural and recording is None and not restoring
                self.db.execute("UPDATE dh_meta SET revision=revision+1")
                result = {"operation_id": operation, "outcome": "committed", "state": self.state(), "changed_cells": changed_cells if large else sum(key[0] not in _NON_CELL_CHANGE_KEYS for key in self.changes)+self.bulk_loaded,
                          "changed_records":len({(key[1],key[2]) for key in self.changes if key[0] in ('table','table_step')}),"changed_charts":sum(key[0]=='chart' for key in self.changes)}
                if kind in ("edit", "undo", "redo"):
                    changed_attachments = sum(key[0] == "dh_attachment" for key in self.changes)
                    if changed_attachments:
                        result["changed_attachments"] = changed_attachments
                result.update(reference_report)
                if self.binding_notices:result["binding_notices"]=self.binding_notices
                self.db.execute("INSERT INTO operations VALUES(?,?,?)", (operation, fingerprint, encoded(result)))
                self.check_operation()
                self.verify_file()
                self.check_operation()
                self.db.execute("COMMIT")
                in_transaction = False
                if self._hidden_rows_changed:
                    self._hidden_rows_cache = {}
                if structural or self._catalog_changed or self.bulk_loaded:
                    self._names_cache = None
                    self._tables_cache = None
                    self._fixed_arrays = None
                if structural and kind not in live_sources.QUIET or self._catalog_changed or self.bulk_loaded:
                    self._spill_candidates, self._spill_candidates_loaded = {}, False
                elif self._spill_candidates_loaded:
                    fixed_anchors = {area.anchor for area in self.fixed_arrays}
                    for key, (_before, after) in self.changes.items():
                        if key[0] in _NON_CELL_CHANGE_KEYS:
                            continue
                        sheet_id, r, c = key
                        sheet_map = self._spill_candidates.get(sheet_id)
                        if (_is_spill_candidate_item(after, spill_names=commit_spill_names, has_tables=commit_has_tables)
                                or key in fixed_anchors):
                            if sheet_map is None:
                                sheet_map = {}
                                self._spill_candidates[sheet_id] = sheet_map
                            sheet_map[(r, c)] = bool(_SPILL_REF_RE.search(after["source"]))
                        elif sheet_map is not None:
                            sheet_map.pop((r, c), None)
                self._remember_marks()
                if emptied_distrust:
                    self.distrusted = False
                if upgraded:
                    self._close_temp_store(detach=True)
                if repaired_issues is not None:self.relational_issues=repaired_issues
                attachment_only = (
                    (bool(self.changes) or kind in attachments.ACTIONS)
                    and all(key[0] == "dh_attachment" for key in self.changes)
                    and not structural
                    and not self.table_record_keys
                    and not self._catalog_changed
                    and not self._hidden_rows_changed
                    and not self.bulk_loaded
                    and not upgraded
                    and not emptied_distrust
                )
                validation_only = (
                    (bool(self.changes) or kind in validations.ACTIONS or kind in cf.ACTIONS)
                    and all(
                        key[0] == "dh_object" and key[1] in (validations.NAMESPACE,cf.NAMESPACE)
                        for key in self.changes
                    )
                    and not structural
                    and not self.table_record_keys
                    and not self._catalog_changed
                    and not self._hidden_rows_changed
                    and not self.bulk_loaded
                    and not upgraded
                    and not emptied_distrust
                )
                if emptied_distrust or upgraded or not self._rehash or resets_results or self.table_record_keys or self._catalog_changed:
                    self._total_formulas = None
                    self.session.on_commit(structural=True, clock=self.operation_clock)
                    self.reset_calculation()
                elif not attachment_only and not validation_only:
                    committed_cell_keys = [key for key in self.changes if key[0] not in _NON_CELL_CHANGE_KEYS]
                    if self.bulk_loaded:
                        self._total_formulas = None
                    elif self._total_formulas is not None and committed_cell_keys:
                        self._total_formulas += sum(
                            int(_is_formula_item(self.changes[key][1])) - int(_is_formula_item(self.changes[key][0]))
                            for key in committed_cell_keys
                        )
                    self._stored_counts = None
                    committed_spill_sheets = {
                        key[0]
                        for key in committed_cell_keys
                        if _is_spill_candidate_item(
                            self.changes[key][0], spill_names=commit_spill_names, has_tables=commit_has_tables
                        ) or _is_spill_candidate_item(
                            self.changes[key][1], spill_names=commit_spill_names, has_tables=commit_has_tables
                        )
                    }
                    self.session.on_commit(
                        committed_cell_keys,
                        structural=self._hidden_rows_changed,
                        spill_sheets=committed_spill_sheets,
                        clock=self.operation_clock,
                    )
                    if cell_roots and self.store is not None:
                        self.mark(cell_roots)
                if self.worker is not None and not attachment_only and not validation_only:
                    self.worker.wake()
                if clears_history:
                    self.undo.clear()
                    self.redo.clear()
                elif kind == "undo":
                    self.undo.pop()
                    self.redo.append(history)
                elif kind == "redo":
                    self.redo.pop()
                    self.undo.append(history)
                elif history is not None:
                    self.redo.clear()
                    self.undo.append(history)
                    self.undo = self.undo[-100:]
                while sum(entry[2] for entry in self.undo + self.redo) > MAX_HISTORY_BYTES:
                    (self.undo if self.undo else self.redo).pop(0)
                return result
            except Exception as error:
                if not in_transaction:
                    raise EngineError("OUTCOME_UNKNOWN","Data may have committed; reconcile the durable receipt",500,"unknown",operation_id=operation) from error
                self.store = store_before
                for name, value in caches.items():
                    setattr(self, name, value)
                if not self.db.in_transaction:
                    # SQLITE_INTERRUPT during a write can roll back the whole
                    # transaction, including its savepoint. Reacquire ownership
                    # before reserving a failed receipt: another service may
                    # have acquired this ID after SQLite released our lock.
                    cause=error.__cause__
                    interrupted=(isinstance(error,EngineError) and error.body['code'] in ('CANCELLED','TIMEOUT')
                        and isinstance(cause,sqlite3.Error) and getattr(cause,'sqlite_errorcode',0)&255==sqlite3.SQLITE_INTERRUPT)
                    if not interrupted:raise EngineError("OUTCOME_UNKNOWN","Transaction outcome requires receipt lookup",500,"unknown",operation_id=operation) from error
                    try:
                        self.verify_file();self.db.execute('BEGIN IMMEDIATE')
                        receipt=self.recorded_operation(operation,fingerprint)
                        if receipt is not None:
                            self.db.execute('ROLLBACK');self.refresh();return receipt
                        self.db.execute('SAVEPOINT operation_changes')
                        self.reset_calculation()
                    except Exception as reacquire_error:
                        if self.db.in_transaction:self.db.execute('ROLLBACK')
                        if isinstance(reacquire_error,EngineError) and reacquire_error.body.get('operation_id')==operation:raise
                        raise EngineError('OUTCOME_UNKNOWN','SQLite confirmed interruption, but receipt ownership could not be reacquired; reconcile the operation ID',500,'unknown',operation_id=operation) from reacquire_error
                try:
                    # Keep the writer lock while reverting data and reserving
                    # this ID's failed outcome. Another service cannot steal it.
                    self.db.execute("ROLLBACK TO operation_changes")
                    self.db.execute("RELEASE operation_changes")
                    self.unverified_records=unverified_before
                except sqlite3.Error as rollback_error:
                    try:
                        if self.db.in_transaction: self.db.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise EngineError("OUTCOME_UNKNOWN","Rollback could not be confirmed; reconcile the operation ID",500,"unknown",operation_id=operation) from rollback_error
                try:
                    self.verify_file()
                except (EngineError,OSError) as changed:
                    # Do not publish a failed receipt into a detached file or
                    # leave its writer transaction open after a path failure.
                    try: self.db.execute("ROLLBACK")
                    except sqlite3.Error as rollback_error:
                        raise EngineError("OUTCOME_UNKNOWN","File identity and rollback require reconciliation",500,"unknown",operation_id=operation) from rollback_error
                    if isinstance(changed,EngineError):
                        changed.body.update(outcome="unknown",operation_id=operation)
                        raise changed
                    raise EngineError("OUTCOME_UNKNOWN","Native file identity could not be confirmed; retain the original file and reconcile its operation ID",409,"unknown",operation_id=operation) from changed
                if isinstance(error, EngineError) and (error.body["code"] in QUESTIONS or error is view_work.get("refused")):
                    # A question or a refused answer, not a result. The next try is the same edit, so the operation ID stays free.
                    self.db.execute("ROLLBACK")
                    error.body.update(outcome="rejected", operation_id=operation, expected_state=request["expected_state"])
                    raise error
                if isinstance(error, EngineError):
                    error.body.update(outcome="rolled_back", operation_id=operation)
                    failure=error
                elif isinstance(error, (HookFailure, FormulaError, sqlite3.Error)):
                    failure=EngineError("HOOK_FAILED" if isinstance(error, HookFailure) else "OPERATION_FAILED",
                                        str(error),409,"rolled_back",operation_id=operation)
                else:
                    logging.getLogger(__name__).exception("Managed operation failed before commit")
                    failure=EngineError("INTERNAL_ERROR","Operation rolled back; inspect service diagnostics",
                                        500,"rolled_back",operation_id=operation)
                if getattr(self,"macro_diagnostics",None) is not None:failure.body["macro"]=self.macro_diagnostics
                failure.body["http_status"]=failure.status
                try:
                    self.db.execute("INSERT INTO operations VALUES(?,?,?)",(operation,fingerprint,encoded(failure.body)))
                    self.db.execute("COMMIT")
                except sqlite3.Error as receipt_error:
                    try:
                        if self.db.in_transaction: self.db.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise EngineError("OUTCOME_UNKNOWN","Data changes were rolled back but the receipt could not be confirmed; reconcile the operation ID",500,"unknown",operation_id=operation) from receipt_error
                raise failure
            finally:
                self._tx_structural = False
                self._in_mutation = False
                self._tx_fixed_arrays = None
                if not in_transaction and on_commit is not None:
                    try: on_commit()
                    except Exception:
                        logging.getLogger(__name__).exception("Service notification failed after committing %s", operation)
                if import_plan is not None and import_plan["stage"] is not None:
                    try: import_plan["stage"].close()
                    except (OSError, sqlite3.Error):
                        logging.getLogger(__name__).exception("Could not close import stage for %s", operation)

    def history_entry(self, kind, request, recording, structural, report):
        """Return the ``(label, changes, cost, structural)`` that Undo or Redo of this operation needs, or None without one."""
        whole = recording is not None
        if kind == "undo":
            label, _, _, whole = self.undo[-1]
            changes = {key: [pair[1], pair[0]] for key, pair in reversed(list(self.changes.items()))}
        elif kind == "redo":
            (label, _, _, whole), changes = self.redo[-1], self.changes
        elif structural and recording is None:
            return None
        else:
            from . import attachments, structure_history, validations
            changes = self.changes if recording is None else recording.finish(self.changes)
            if not changes:
                return None
            sql_default_label = "SQL change"
            if kind == "sql_execute" and (net_rows := (report.get("sql_summary") or {}).get("net_rows", 0)):
                sql_default_label = f"SQL change ({net_rows} row{'' if net_rows == 1 else 's'})"
            label = request.get("label", sql_default_label if kind == "sql_execute" else {'table_insert':'Insert records','table_update':'Edit records','table_delete':'Delete records','chart_create':'Create chart','chart_update':'Edit chart','chart_delete':'Delete chart','merge_cells':'Merge cells','unmerge_cells':'Unmerge cells','sheet_properties_set':'Update sheet properties','sheet_styles_set':'Format rows or columns','metadata_set':'Update view settings','metadata_delete':'Reset view settings',**structure_history.LABELS,**attachments.UNDO_LABELS,**validations.UNDO_LABELS}.get(kind,kind.title()))
        return label, changes, self.history_cost(label, changes), whole

    @staticmethod
    def history_cost(label,changes):
        # Compute once per receipt; never serialize all prior history for each edit.
        return len(encoded([label,[[key, *values] for key, values in changes.items()]]).encode())

    def move_cells(self, sheet, rectangle, dest_row, dest_col):
        r1,c1,r2,c2=rectangle;dr,dc=dest_row-r1,dest_col-c1
        if dr==0 and dc==0:return {}
        from . import geometry, fixed_arrays
        moving_merges,staying_merges=geometry.check_move_merges(self.db,sheet,rectangle,dest_row,dest_col)
        fixed_arrays.move(self, sheet, rectangle, dr, dc)
        sources={};source_bytes=0;formulas={};scan_bytes=0;marked=[]
        target_name=self.db.execute("SELECT name FROM sheets WHERE id=?",(sheet,)).fetchone()[0]
        sheet_order = self.sheet_order()
        with sql_deadline(self.db,self.deadline):
            for row in range(r1,r2+1):
                for col in range(c1,c2+1):
                    item=self.raw(sheet,row,col);source_bytes+=len(encoded(item).encode())
                    require(source_bytes<=4*1024*1024,"LIMIT","Cut source exceeds 4 MiB; select a smaller range")
                    sources[row,col]=item
            for scanned,(identity,name,row,col,source,kind,style) in enumerate(self.db.execute(
                    "SELECT c.sheet_id,s.name,c.row,c.col,c.source,c.kind,c.style FROM cells c JOIN sheets s ON s.id=c.sheet_id "
                    "WHERE c.source LIKE '=%' AND c.kind IN ('auto','formula')"),1):
                require(time.monotonic()<=self.deadline,"TIMEOUT","Move exceeded its time budget")
                require(scanned<=MAX_CELLS,"LIMIT","Move reference scan exceeds 10,000 formulas")
                scan_bytes+=len(source.encode())+len(style.encode())+128
                require(scan_bytes<=8*1024*1024,"LIMIT","Move reference sources exceed 8 MiB")
                moving=identity==sheet and r1<=row<=r2 and c1<=col<=c2
                overwritten=identity==sheet and dest_row<=row<=dest_row+r2-r1 and dest_col<=col<=dest_col+c2-c1
                if overwritten and not moving:continue
                try:transformed=move_references(source,name,target_name,rectangle,dr,dc,target_id=sheet,sheet_order=sheet_order)
                except Unmaintainable:
                    if identity!=sheet and not has_sheet_reference(source):continue  # Cannot refer to the moved cells.
                    item=unmaintained(source,style)
                    if moving:sources[row,col]=item;marked.append((name,row+dr,col+dc))
                    else:formulas[identity,row,col]=item;marked.append((name,row,col))
                    continue
                except FormulaError as error:
                    raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE",f"Cannot safely move reference at {name}!{address(row,col)}: {error}") from error
                if transformed!=source:
                    item={"source":transformed,"kind":kind,"style":json.loads(style)};typed(item)
                    if moving:sources[row,col]=item
                    else:formulas[identity,row,col]=item
            from .names import move_targets
            move_targets(self, sheet, target_name, sheet_order, rectangle, dr, dc)
            for row,col in sources:self.put(sheet,row,col,None,maintain_arrays=True)
            for (row,col),item in sources.items():self.put(sheet,row+dr,col+dc,item,maintain_arrays=True)
            for key,item in formulas.items():self.put(*key,item,maintain_arrays=True)
            from . import attachments
            if attachments.has_sheet_attachments(self.db, sheet):
                src_atts = attachments.cell_attachments_in(self.db, sheet, range(r1, r2 + 1), c1, c2, self.deadline)
                dest_r2, dest_c2 = dest_row + (r2 - r1), dest_col + (c2 - c1)
                dest_atts = attachments.cell_attachments_in(self.db, sheet, range(dest_row, dest_r2 + 1), dest_col, dest_c2, self.deadline)
                for (ar, ac), atts in src_atts.items():
                    source_bytes += len(encoded(atts).encode())
                    require(source_bytes <= 4 * 1024 * 1024, "LIMIT", "Cut source exceeds 4 MiB; select a smaller range")
                clear_coords = set(src_atts) | set(dest_atts)
                for ar, ac in sorted(clear_coords):
                    attachments.delete_for_cell(self, sheet, ar, ac, check_budget=False)
                for (ar, ac), atts in sorted(src_atts.items()):
                    for akind, apayload in atts.items():
                        attachments.store(self, sheet, ar + dr, ac + dc, akind, copy.deepcopy(apayload), check_budget=False)
                if src_atts:
                    attachments.check_bounds(self.db, sheet)
            from .charts import adjust_move
            adjust_move(self,sheet,rectangle,dest_row,dest_col)
            geometry.apply_move_merges(self,sheet,moving_merges,staying_merges,dr,dc)
            from . import validations
            validations.move_range(self, sheet, rectangle, dest_row, dest_col)
            from . import conditional_formats as cf
            cf.move(self, sheet, rectangle, dest_row, dest_col)
            from . import sheet_tables
            sheet_tables.transform_column_references(self, sheet, lambda src, local, target, order:
                (move_references(src, local, target, rectangle, dr, dc, target_id=sheet, sheet_order=order), 0))
            sheet_tables.adjust_move(self, sheet, rectangle, dr, dc)
            from .live_sources import adjust_move as move_sources
            move_sources(self, sheet)
        return unmaintained_report(marked)

    def delete_sheet(self, target):
        target_name = self.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
        deleted, formulas, payload_bytes, warnings, locations, marked = [], [], 0, 0, [], []
        with sql_deadline(self.db,self.deadline):
            for row, col, source, style in self.db.execute(
                    "SELECT row,col,source,style FROM cells WHERE sheet_id=? LIMIT ?",(target,MAX_CELLS+1)):
                self.check_operation()
                require(len(deleted)<MAX_CELLS,"LIMIT","Sheet deletion exceeds 10,000 cells")
                payload_bytes += len(source.encode())+len(style.encode())+128
                require(payload_bytes<=8*1024*1024,"LIMIT","Sheet deletion sources exceed 8 MiB")
                deleted.append((target,row,col))
            for scanned, (sheet, name, row, col, source, kind, style) in enumerate(self.db.execute(
                    "SELECT c.sheet_id,s.name,c.row,c.col,c.source,c.kind,c.style FROM cells c JOIN sheets s ON s.id=c.sheet_id "
                    "WHERE c.sheet_id<>? AND c.source LIKE '=%' AND c.kind IN ('auto','formula')",(target,)),1):
                self.check_operation()
                require(scanned<=MAX_CELLS,"LIMIT","Sheet reference scan exceeds 10,000 formulas")
                payload_bytes += len(source.encode())+len(style.encode())+128
                require(payload_bytes<=8*1024*1024,"LIMIT","Sheet deletion sources exceed 8 MiB")
                try:
                    transformed, broken = delete_sheet_references(source,name,target_name,target_id=target)
                except Unmaintainable:
                    if has_sheet_reference(source):  # Only a qualified reference can name the deleted sheet.
                        formulas.append(((sheet,row,col),unmaintained(source,style)));marked.append((name,row,col))
                    continue
                except FormulaError as error:
                    raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE", f"Cannot safely transform {name}!{address(row,col)}: {error}") from error
                if transformed != source:
                    formulas.append(((sheet,row,col),{"source":transformed,"kind":kind,"style":json.loads(style)}))
                    warnings += broken
                    if len(locations)<100:
                        locations.append({"sheet":name,"row":row,"col":col})
            require(len(deleted)+len(formulas)<=MAX_CELLS,"LIMIT","Sheet deletion exceeds 10,000 affected cells")
            for key, item in formulas:
                self.structural_put(key,item)
            for key in deleted:
                self.structural_put(key,None)
            from .large_structure import delete_metadata
            metadata = delete_metadata(self, target)
            self.db.execute("DELETE FROM sheets WHERE id=?",(target,))
        return {"reference_warnings":warnings,"reference_issues":locations,**unmaintained_report(marked),**metadata}

    def duplicate_sheet(self, target, new_name):
        old_name = self.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
        new_id, cells, payload_bytes, marked = str(uuid.uuid4()), [], 0, []
        with sql_deadline(self.db, self.deadline):
            for row, col, source, kind, style in self.db.execute(
                    "SELECT row,col,source,kind,style FROM cells WHERE sheet_id=? LIMIT ?",(target,MAX_CELLS+1)):
                require(time.monotonic()<=self.deadline, "TIMEOUT", "Operation exceeded its time budget")
                require(len(cells)<MAX_CELLS, "LIMIT", "Sheet duplication exceeds 10,000 cells")
                payload_bytes += len(source.encode())+len(style.encode())+128
                require(payload_bytes<=8*1024*1024, "LIMIT", "Sheet duplication sources exceed 8 MiB")
                if kind in ("auto","formula") and source.startswith("="):
                    try:
                        source = rename_sheet_references(source, old_name, new_name, target_id=target, new_id=new_id)
                    except Unmaintainable:
                        if has_sheet_reference(source):  # The copy cannot retarget its own sheet's name.
                            kind = "unmaintained";marked.append((new_name,row,col))
                    except FormulaError as error:
                        raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE", f"Cannot safely copy {old_name}!{address(row,col)}: {error}") from error
                item = {"source":source,"kind":kind,"style":json.loads(style)}
                typed(item)
                cells.append((row,col,item))
            self.db.execute("INSERT INTO sheets VALUES(?,?,?)", (new_id,new_name,self.next_sheet_position()))
            for row, col, item in cells:
                self.structural_put((new_id,row,col),item,(target,row,col))
            from .large_structure import copy_metadata
            table_renames = copy_metadata(self, target, new_id, old_name=old_name, new_name=new_name)
            if table_renames:
                from .sheet_tables import rewrite_structured_refs
                for row, col, item in cells:
                    if item["kind"] in ("auto", "formula") and item["source"].startswith("="):
                        updated_src = item["source"]
                        for old_t, new_t in table_renames.items():
                            updated_src = rewrite_structured_refs(updated_src, old_t, new_t)
                        if updated_src != item["source"]:
                            self.structural_put((new_id, row, col), {**item, "source": updated_src}, (target, row, col))
        return unmaintained_report(marked)

    def rename_references(self, target, new_name):
        old_name = self.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
        formulas, payload_bytes, marked = [], 0, []
        with sql_deadline(self.db, self.deadline):
            for scanned, (sheet, name, row, col, source, kind, style) in enumerate(self.db.execute(
                    "SELECT c.sheet_id,s.name,c.row,c.col,c.source,c.kind,c.style FROM cells c JOIN sheets s ON s.id=c.sheet_id "
                    "WHERE c.source LIKE '=%' AND c.kind IN ('auto','formula')"), 1):
                require(time.monotonic()<=self.deadline, "TIMEOUT", "Operation exceeded its time budget")
                require(scanned<=MAX_CELLS, "LIMIT", "Sheet reference scan exceeds 10,000 formulas")
                payload_bytes += len(source.encode())+len(style.encode())+128
                require(payload_bytes<=8*1024*1024, "LIMIT", "Sheet reference sources exceed 8 MiB")
                try:
                    transformed = rename_sheet_references(source, old_name, new_name, target_id=target)
                except Unmaintainable:
                    if has_sheet_reference(source):  # Only a qualified reference can name the renamed sheet.
                        formulas.append(((sheet,row,col),unmaintained(source,style)))
                        marked.append((new_name if sheet==target else name,row,col))
                    continue
                except FormulaError as error:
                    raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE", f"Cannot safely transform {name}!{address(row,col)}: {error}") from error
                if transformed != source:
                    item = {"source":transformed,"kind":kind,"style":json.loads(style)}
                    typed(item)
                    formulas.append(((sheet,row,col),item))
            for key, item in formulas:
                self.structural_put(key,item)
            from . import attachments, names as names_mod, sheet_tables, validations
            names_mod.rename_sheet(self, target, old_name, new_name)
            sheet_tables.rename_sheet(self, target, new_name)
            attachments.rewrite_location_rename(self, old_name, new_name)
            validations.rename_sheet(self, target, old_name, new_name)
            from . import conditional_formats as cf
            cf.rename(self, target, old_name, new_name)
        return unmaintained_report(marked)

    def change_structure(self, request):
        """Bounded whole-row/column changes, including references on other sheets."""
        target = self.sheet(request.get("sheet", "Sheet1"))
        target_name = self.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
        sheet_order = self.sheet_order()
        axis = "row" if request["action"].startswith("rows_") else "col"
        maximum = MAX_ROWS if axis == "row" else MAX_COLS
        start = integer(request.get("start"), 1, maximum, "start")
        count = integer(request.get("count", 1), 1, maximum-start+1, "count")
        delete = request["action"].endswith("_delete")
        end = start+count-1
        from . import attachments, fixed_arrays, geometry, sheet_tables, validations
        fixed_arrays.shifted_ranges(self.fixed_arrays, target, axis, start, count, delete)
        geometry.preflight_axis_structure(self.db, target, axis, start, count, delete)
        sheet_tables.preflight_axis_structure(self.db, target, axis, start, count, delete)
        attachments.preflight_axis_structure(self.db, target, axis, start, count, delete)
        validations.preflight_axis_structure(self.db, target, axis, start, count, delete)
        moved, formulas, payload_bytes, warnings, locations, marked = {}, {}, 0, 0, [], []
        with sql_deadline(self.db, self.deadline):
            # Axis is selected internally. Stream sources so long cells cannot
            # allocate an unbounded fetchall before the ordinary-operation limit.
            for row, col, source, kind, style in self.db.execute(
                    f"SELECT row,col,source,kind,style FROM cells WHERE sheet_id=? AND {axis}>=? LIMIT ?",
                    (target, start, MAX_CELLS+1)):
                require(len(moved)<MAX_CELLS, "LIMIT", "Structure change exceeds 10,000 stored cells")
                payload_bytes += len(source.encode())+len(style.encode())+128
                require(payload_bytes<=8*1024*1024, "LIMIT", "Structure sources exceed 8 MiB")
                value = row if axis == "row" else col
                destination = None if delete and value<=end else value+(-count if delete else count)
                require(destination is None or destination<=maximum, "GRID_OVERFLOW", "Insertion would discard stored cells beyond the grid edge")
                key = (target,row,col)
                new_key = None if destination is None else (target, destination if axis == "row" else row, destination if axis == "col" else col)
                moved[key] = (new_key, {"source":source,"kind":kind,"style":json.loads(style)})
            scanned = 0
            for sheet, name, row, col, source, kind, style in self.db.execute(
                    "SELECT c.sheet_id,s.name,c.row,c.col,c.source,c.kind,c.style FROM cells c JOIN sheets s ON s.id=c.sheet_id "
                    "WHERE c.source LIKE '=%' AND c.kind IN ('auto','formula')"):
                scanned += 1
                self.check_operation()
                require(scanned<=MAX_CELLS, "LIMIT", "Structure reference scan exceeds 10,000 formulas; a large-job path is not available")
                key = (sheet,row,col)
                if key in moved and moved[key][0] is None:
                    continue
                payload_bytes += len(source.encode())+len(style.encode())+128
                require(payload_bytes<=8*1024*1024, "LIMIT", "Structure sources exceed 8 MiB")
                try:
                    transformed, broken = transform_structure(source,name,target_name,axis,start,count,delete,target_id=target,sheet_order=sheet_order)
                except Unmaintainable:
                    if sheet!=target and not has_sheet_reference(source):continue  # Cannot refer to the edited sheet.
                    destination = moved[key][0] if key in moved else key
                    marked.append((name,destination[1],destination[2]))
                    if key in moved:moved[key][1]["kind"] = "unmaintained"
                    else:formulas[key] = unmaintained(source,style)
                    continue
                except FormulaError as error:
                    raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE", f"Cannot safely transform {name}!{address(row,col)}: {error}") from error
                warnings += broken
                if broken and len(locations)<100:
                    destination = moved[key][0] if key in moved else key
                    locations.append({"sheet":name,"row":destination[1],"col":destination[2]})
                if key in moved:
                    moved[key][1]["source"] = transformed
                elif transformed != source:
                    formulas[key] = {"source":transformed,"kind":kind,"style":json.loads(style)}
            affected = set(moved) | {dest for dest, _ in moved.values() if dest is not None} | set(formulas)
            require(len(affected)<=MAX_CELLS, "LIMIT", "Structure change exceeds 10,000 affected coordinates")
            for key in moved:
                self.structural_put(key,None)
            for key, (destination, item) in moved.items():
                if destination is not None:
                    self.structural_put(destination,item,key)
            for key, item in formulas.items():
                self.structural_put(key,item)
            from .large_structure import axis_metadata
            metadata = axis_metadata(self, target, axis, start, count, delete)
        return {"reference_warnings":warnings,"reference_issues":locations,**unmaintained_report(marked),**metadata}

    @staticmethod
    def check_name(name):
        require(isinstance(name, str) and 0 < len(name) <= 31 and not re.search(r"[\[\]:*?/\\!\x00-\x1f]", name),
                "INVALID_NAME", "Sheet name must be 1-31 characters without []:*?/\\! or control characters")

    def next_sheet_position(self):
        with sql_deadline(self.db,self.deadline):
            position = self.db.execute("SELECT max(position) FROM sheets").fetchone()[0]
        require(type(position) is int and 0<=position<MAX_SHEET_POSITION,
                "POSITION_LIMIT","Reorder sheets before adding or duplicating another sheet; display positions are exhausted",409)
        # Check in Python before addition: SQLite promotes integer overflow to REAL.
        return position+1

    def _list_value(self, sheet, row, col, calc):
        # A stored error is sortable data. A failed calculation blocks a list.
        raw = self.raw(sheet, row, col)
        if raw is not None:
            # Direct SQLite edits can leave an error literal as automatic input.
            source = raw["source"]
            if raw["kind"] == "error" or (raw["kind"] == "auto" and isinstance(source, str)
                                           and source.startswith("#")):
                item = typed(raw)
                if item["kind"] == "error":
                    return _LiteralError(item["source"])
        try:
            return calc.cell(sheet, row, col)
        except FormulaError as error:
            raise EngineError("CALCULATION_ERROR", f"List evaluation blocked: {error}") from error

    def _list_rows(self, sheet, args, calc, deadline):
        r1, c1, r2, c2 = rectangle(args)
        criteria, keys = args.get("filters", []), args.get("sort", [])
        require(isinstance(criteria, list) and len(criteria) <= 64 and isinstance(keys, list) and len(keys) <= 8,
                "INVALID_ARGUMENT", "At most 64 filters and eight sort keys are supported")
        require(all(isinstance(item,dict) for item in criteria+keys),"INVALID_ARGUMENT","Each filter and sort key must be an object")
        for criterion in criteria:
            integer(criterion.get("col"), c1, c2, "filter column")
            require(criterion.get("op") in ("=", "<>", ">", "<", ">=", "<=", "contains"), "INVALID_ARGUMENT", "Unsupported filter comparison")
            require(isinstance(criterion.get("value"), (str, float, int, bool, type(None))), "INVALID_ARGUMENT", "Filter value must be scalar")
            require("value_kind" not in criterion or criterion["value_kind"] in TEMPORAL_KINDS,"INVALID_ARGUMENT","Unsupported filter value_kind")
            require(criterion.get("op")!="contains" or "value_kind" not in criterion,"INVALID_ARGUMENT","Contains requires Text")
        try:
            criteria=[{**item,"value":Temporal(item["value"],item["value_kind"])} if "value_kind" in item else item for item in criteria]
        except ValueError as error:raise EngineError("INVALID_ARGUMENT",str(error)) from error
        for key in keys:
            integer(key.get("col"), c1, c2, "sort column")
            require(type(key.get("descending", False)) is bool, "INVALID_ARGUMENT", "Sort direction must be boolean")
        require(type(args.get("header", False)) is bool, "INVALID_ARGUMENT", "Header must be explicit boolean")
        from . import geometry
        geometry.check_list_sort(self.db, sheet, r1, c1, r2, c2, args.get("header", False), keys)
        first = r1 + int(args.get("header", False))
        rows, cache, cache_bytes = [], {}, 0

        def value(row, col):
            nonlocal cache_bytes
            if (row, col) not in cache:
                scalar = self._list_value(sheet, row, col, calc)
                if isinstance(scalar, _LiteralError):
                    cache_bytes += len(scalar.code.encode()) + 16
                else:
                    cache_bytes += len(encoded(scalar).encode())
                require(cache_bytes<=4*1024*1024,"READ_LIMIT","List criteria values exceed 4 MiB")
                cache[row, col] = scalar
            return cache[row, col]

        def accepts(row, criterion):
            left, right, op = value(row, criterion["col"]), criterion.get("value"), criterion["op"]
            if isinstance(left, _LiteralError):
                return op == "<>"
            if op == "contains":
                return type(left) is str and type(right) is str and right in left
            if isinstance(left,Temporal) or isinstance(right,Temporal):
                if not isinstance(left,Temporal) or not isinstance(right,Temporal) or temporal_key(left)[0]!=temporal_key(right)[0]:return op=="<>"
                left,right=temporal_key(left)[1],temporal_key(right)[1]
            same_type = type(left) == type(right) or (type(left) in (int, float) and type(right) in (int, float))
            if not same_type:
                return op == "<>"
            if op in ("<", ">", "<=", ">=") and left is None:
                return False
            return {"=": lambda: left == right, "<>": lambda: left != right,
                    ">": lambda: left > right, "<": lambda: left < right,
                    ">=": lambda: left >= right, "<=": lambda: left <= right}[op]()

        if args.get("_empty_table_rows"):
            out_rows = [r1] if args.get("header") else []
            return {"rows": out_rows, "matching": 0, "total": 0, "state": self.state(),
                    "scope": [r1, c1, r2, c2], "semantics": "presentation_only; edits target original row coordinates"}
        for row in range(first, r2+1):
            require(time.monotonic()<=deadline,"TIMEOUT","List evaluation exceeded its time budget")
            if all(accepts(row, criterion) for criterion in criteria):
                rows.append(row)

        # Stable passes keep source order for ties, even for descending keys.
        # Evaluate every requested key on each matching row, as a read job does.
        for key in reversed(keys):
            def row_key(row):
                require(time.monotonic() <= deadline, "TIMEOUT", "List evaluation exceeded its time budget")
                return list_sort_key(value(row, key["col"]))

            rows.sort(key=row_key, reverse=key.get("descending", False))
            require(time.monotonic() <= deadline, "TIMEOUT", "List evaluation exceeded its time budget")
        count = len(rows)
        if args.get("header"):
            rows.insert(0, r1)
        return {"rows": rows, "matching": count, "total": max(0, r2-first+1), "state": self.state(),
                "scope": [r1, c1, r2, c2], "semantics": "presentation_only; edits target original row coordinates"}

    def _resolve_list_args(self, sheet, args):
        """Resolve optional ``table_id`` or ``auto_filter=True`` onto explicit list coordinates and defaults."""
        has_af = "auto_filter" in args
        af_flag = boolean(args["auto_filter"], "auto_filter") if has_af else False
        if "table_id" in args:
            require(isinstance(args["table_id"], str) and bool(args["table_id"]), "INVALID_ARGUMENT", "table_id must be a non-empty UUID string")
            require(not af_flag, "INVALID_ARGUMENT", "Specify either table_id or auto_filter, not both")
            for conflict in ("r1", "c1", "r2", "c2", "header"):
                require(conflict not in args, "INVALID_ARGUMENT", f"Cannot combine {conflict} with table_id")
            from . import sheet_tables
            found = next(((s, p) for s, tid, p in sheet_tables.tables(self.db) if tid == args["table_id"]), None)
            require(found is not None, "TABLE_NOT_FOUND", "Sheet table does not exist", 404)
            tsid, tbl = found
            if "sheet" in args and args["sheet"] is not None:
                require(self.sheet(args["sheet"]) == tsid, "INVALID_ARGUMENT", "table_id does not belong to the specified sheet")
            has_header = bool(tbl.get("header_row", True))
            data_r2 = tbl["r2"] - (1 if tbl.get("totals_row", False) else 0)
            empty_table = data_r2 < (tbl["r1"] + int(has_header))
            resolved = {
                "r1": tbl["r1"], "c1": tbl["c1"], "r2": max(tbl["r1"], data_r2), "c2": tbl["c2"],
                "header": has_header,
                "filters": args["filters"] if "filters" in args else list(tbl.get("filters", ())),
                **({"_empty_table_rows": True} if empty_table else {}),
                **{k: v for k, v in args.items() if k not in ("table_id", "auto_filter", "filters", "r1", "c1", "r2", "c2", "header", "sheet")},
            }
            return tsid, resolved
        if af_flag:
            for conflict in ("r1", "c1", "r2", "c2"):
                require(conflict not in args, "INVALID_ARGUMENT", f"Cannot combine {conflict} with auto_filter")
            from . import sheet_tables
            sid = self.sheet(sheet)
            found = sheet_tables.auto_filters(self.db, sid)
            require(bool(found), "AUTO_FILTER_NOT_FOUND", "Sheet has no standalone AutoFilter", 404)
            af = found[0][1]
            resolved = {
                "r1": af["r1"], "c1": af["c1"], "r2": af["r2"], "c2": af["c2"],
                "header": args.get("header", True),
                "filters": args["filters"] if "filters" in args else list(af.get("filters", ())),
                **{k: v for k, v in args.items() if k not in ("table_id", "auto_filter", "filters", "r1", "c1", "r2", "c2", "header", "sheet")},
            }
            return sid, resolved
        return self.sheet(sheet), args

    def list_view(self, sheet, args, *, cancel_event=None):
        """An explicit list is a presentation projection over stable source rows."""
        from .calculation_wait import wait_and_pin

        deadline = time.monotonic() + 2
        resolved_box = {}
        def _scope(b):
            sid, resolved = b._resolve_list_args(sheet, args)
            r1, c1, r2, c2 = rectangle(resolved)
            resolved_box["sid"] = sid
            resolved_box["args"] = resolved
            return [(sid, r1, c1, r2, c2)]
        try:
            with wait_and_pin(
                self,
                _scope,
                deadline=deadline,
                cancel_event=cancel_event,
            ) as calc:
                read_deadline = max(deadline, time.monotonic() + 2)
                with sql_deadline(self.db, read_deadline, cancel_event=cancel_event):
                    return self._list_rows(resolved_box["sid"], resolved_box["args"], calc, read_deadline)
        except FormulaError as error:
            raise EngineError("CALCULATION_ERROR", f"List evaluation blocked: {error}") from error

    def list_values(self, sheet, args, *, cancel_event=None):
        """Evaluate criteria and read displayed values in the same input snapshot."""
        from .calculation_wait import wait_and_pin

        expected=args.get("expected_state")
        require(isinstance(expected,str) and bool(expected),"INVALID_ARGUMENT","List values require expected_state")
        deadline=time.monotonic()+2
        resolved_box = {}
        def _scope(b):
            sid, resolved = b._resolve_list_args(sheet, args)
            r1, c1, r2, c2 = rectangle(resolved)
            resolved_box["sid"] = sid
            resolved_box["args"] = resolved
            resolved_box["rect"] = (r1, c1, r2, c2)
            return [(sid, r1, c1, r2, c2)]
        try:
            with wait_and_pin(
                self,
                _scope,
                deadline=deadline,
                expected_state=expected,
                cancel_event=cancel_event,
                stale_message="List inputs changed; refresh and review again",
            ) as calc:
                sid = resolved_box["sid"]
                resolved = resolved_box["args"]
                r1, c1, r2, c2 = resolved_box["rect"]
                excluded=[]
                for name,lower,upper in (("exclude_rows",r1,r2),("exclude_columns",c1,c2)):
                    items=resolved.get(name,[])
                    require(isinstance(items,list) and len(items)<=1024,"LIMIT","At most 1,024 excluded sections per axis")
                    excluded.append({integer(item,lower,upper,name) for item in items})
                left=integer(resolved.get("select_c1",c1),c1,c2,"select_c1")
                right=integer(resolved.get("select_c2",c2),left,c2,"select_c2")
                read_deadline = max(deadline, time.monotonic() + 2)
                with sql_deadline(self.db, read_deadline, cancel_event=cancel_event):
                    calc.ensure_spills(sid)
                    result=self._list_rows(sid,resolved,calc,read_deadline)
                    available=result.pop("rows")
                    first=integer(args.get("view_r1",1),1,max(1,len(available)),"view_r1")
                    last=integer(args.get("view_r2",len(available)),first if available else 0,len(available) if available else 0,"view_r2")
                    selected=[row for row in available[first-1:last] if row not in excluded[0]]
                    columns=[col for col in range(left,right+1) if col not in excluded[1]]
                    matrix=[[{} for col in columns] for row in selected]
                    result.update(sheet=sid,rows=matrix,source_rows=selected,source_columns=columns,
                                  formulas_as_values=0,excluded_rows=len(available[first-1:last])-len(selected),excluded_columns=right-left+1-len(columns))
                    rowmap={row:index for index,row in enumerate(selected)};colmap={col:index for index,col in enumerate(columns)}
                    size=len(encoded(result).encode())
                    list_style_idx=sheet_styles_index(self.db,sid)
                    from . import attachments
                    list_att_map=attachments.cell_attachments_in(self.db,sid,selected,left,right,read_deadline) if selected else {}
                    seen_stored={}
                    for row,col,source,kind,style in self.range_cells(sid,selected,left,right,read_deadline):
                        if col not in colmap:continue
                        item=typed({"source":source,"kind":kind,"style":json.loads(style)})
                        if item["kind"] in ("blank","null") and (sid,row,col) in calc.spilled_cells:
                            seen_stored[(row,col)]=item["style"]
                            continue
                        seen_stored[(row,col)]=None
                        if item["kind"] == "error":
                            cell={"source":item["source"],"input_kind":"error","kind":"error","value":None,"error":item["source"],"style":item["style"],"display":item["source"],"calculation":"current"}
                        else:
                            value=calc.cell(sid,row,col) if item["kind"] in EVALUATED else item["value"]
                            result["formulas_as_values"]+=int(item["kind"]=="formula")
                            scalar_kind=value.kind if isinstance(value,Temporal) else "null" if value is None else "boolean" if type(value) is bool else "number" if type(value) in (int,float) else "text"
                            scalar_source="NULL" if value is None else "TRUE" if value is True else "FALSE" if value is False else str(value)
                            if item["kind"]=="blank":scalar_kind,scalar_source="auto",""
                            eff_style=list_style_idx.effective(row,col,item["style"])[0]
                            cell={"source":scalar_source,"input_kind":scalar_kind,"kind":scalar_kind,"value":value,"style":item["style"],"display":display(value,eff_style),"calculation":"current"}
                            if isinstance(value,Temporal):cell["value_kind"]=value.kind
                        cell_atts=list_att_map.pop((row,col),None)
                        if cell_atts:
                            att_text_len=len(item["value"]) if item["kind"]=="text" else 0
                            attachments.attach_to_cell(cell,cell_atts,preview=False,full_text_len=att_text_len)
                        size+=len(encoded(cell).encode())
                        require(size<=4*1024*1024,"READ_LIMIT","List values exceed 4 MiB; narrow the scope")
                        matrix[rowmap[row]][colmap[col]]=cell
                    if calc.spilled_cells:
                        for (sp_sheet,sp_row,sp_col),(_,sp_val) in sorted(calc.spilled_cells.items()):
                            if sp_sheet!=sid or sp_row not in rowmap or sp_col not in colmap:
                                continue
                            if (sp_row,sp_col) in seen_stored and seen_stored[(sp_row,sp_col)] is None:
                                continue
                            if isinstance(sp_val,FormulaError):
                                raise sp_val
                            sp_style=seen_stored.get((sp_row,sp_col)) or {}
                            sp_eff=list_style_idx.effective(sp_row,sp_col,sp_style)[0]
                            scalar_kind=sp_val.kind if isinstance(sp_val,Temporal) else "null" if sp_val is None else "boolean" if type(sp_val) is bool else "number" if type(sp_val) in (int,float) else "text"
                            scalar_source="NULL" if sp_val is None else "TRUE" if sp_val is True else "FALSE" if sp_val is False else str(sp_val)
                            cell={"source":scalar_source,"input_kind":scalar_kind,"kind":scalar_kind,"value":sp_val,"style":sp_style,"display":display(sp_val,sp_eff),"calculation":"current"}
                            if isinstance(sp_val,Temporal):cell["value_kind"]=sp_val.kind
                            sp_atts=list_att_map.pop((sp_row,sp_col),None)
                            if sp_atts:
                                attachments.attach_to_cell(cell,sp_atts,preview=False,full_text_len=0)
                            size+=len(encoded(cell).encode())
                            require(size<=4*1024*1024,"READ_LIMIT","List values exceed 4 MiB; narrow the scope")
                            matrix[rowmap[sp_row]][colmap[sp_col]]=cell
                            result["formulas_as_values"]+=1
                    if list_att_map:
                        for (ar,ac),cell_atts in sorted(list_att_map.items()):
                            if ar not in rowmap or ac not in colmap:
                                continue
                            cell={"source":"","input_kind":"auto","kind":"blank","value":None,"style":{},"display":"","calculation":"current"}
                            if attachments.attach_to_cell(cell,cell_atts,preview=False,full_text_len=0):
                                size+=len(encoded(cell).encode())
                                require(size<=4*1024*1024,"READ_LIMIT","List values exceed 4 MiB; narrow the scope")
                                matrix[rowmap[ar]][colmap[ac]]=cell
                    require(time.monotonic()<=read_deadline,"TIMEOUT","List values exceeded their time budget")
                    require(len(encoded(result).encode())<=4*1024*1024,"READ_LIMIT","List values exceed 4 MiB")
                    return result
        except FormulaError as error:
            raise EngineError("CALCULATION_ERROR",f"List values blocked: {error}") from error

    def matches(self, sheet, args, *, deadline=None, transactional=False, calc=None, cancel_event=None):
        r1, c1, r2, c2 = rectangle(args)
        needle, field = args.get("needle"), args.get("field", "source")
        require(isinstance(needle, str) and bool(needle), "INVALID_ARGUMENT", "Find text must be nonempty")
        require(field in ("source", "display"), "INVALID_ARGUMENT", "Search field must be source or display")
        deadline = time.monotonic()+2 if deadline is None else deadline
        if calc is None:
            calc = self.calculator(seconds=min(2,max(0,deadline-time.monotonic())), transactional=transactional)
        matches, match_bytes = [], 0
        with sql_deadline(self.db,deadline,cancel_event=cancel_event):
            style_idx = sheet_styles_index(self.db, sheet) if field == "display" else None
            if field == "display":
                calc.ensure_spills(sheet)
            seen_coords = set() if (field == "display" and calc.spilled_cells) else None
            for row, col, source, kind, style in self.range_cells(sheet,range(r1,r2+1),c1,c2,deadline):
                require(time.monotonic()<=deadline,"TIMEOUT","Search exceeded its time budget")
                if seen_coords is not None:
                    seen_coords.add((row, col))
                text = source
                if field == "display":
                    try:
                        eff_style, _ = style_idx.effective(row, col, json.loads(style))
                        text = display(calc.cell(sheet, row, col), eff_style)
                    except FormulaError as error:
                        text = error.code
                if needle in text:
                    match_bytes += len(text.encode())
                    require(match_bytes <= 8*1024*1024, "LIMIT", "Matched source/display data exceeds 8 MiB; narrow the search scope")
                    matches.append({"row": row, "col": col, "address": address(row, col), "text": text})
            if seen_coords is not None:
                added_spilled = False
                for (sp_sheet, sp_row, sp_col), (_, sp_val) in sorted(calc.spilled_cells.items()):
                    if sp_sheet != sheet or not (r1 <= sp_row <= r2 and c1 <= sp_col <= c2) or (sp_row, sp_col) in seen_coords:
                        continue
                    require(time.monotonic() <= deadline, "TIMEOUT", "Search exceeded its time budget")
                    sp_eff_style, _ = style_idx.effective(sp_row, sp_col, {})
                    text = sp_val.code if isinstance(sp_val, FormulaError) else display(sp_val, sp_eff_style)
                    if needle in text:
                        match_bytes += len(text.encode())
                        require(match_bytes <= 8*1024*1024, "LIMIT", "Matched source/display data exceeds 8 MiB; narrow the search scope")
                        matches.append({"row": sp_row, "col": sp_col, "address": address(sp_row, sp_col), "text": text})
                        added_spilled = True
                if added_spilled:
                    matches.sort(key=lambda m: (m["row"], m["col"]))
        return matches

    def trace(self, sheet, args):
        from .tracing import trace
        return trace(self,sheet,args)

    def find(self, sheet, args, *, cancel_event=None):
        offset=integer(args.get("offset",0),0,MAX_CELLS,"offset")
        limit=integer(args.get("limit",500),1,500,"limit")
        expected=args.get("expected_state")
        require(expected is None or isinstance(expected,str) and bool(expected),"INVALID_ARGUMENT","expected_state must be nonempty text")
        require(not offset or expected is not None,"INVALID_ARGUMENT","Later Find pages require expected_state")
        r1, c1, r2, c2 = rectangle(args)
        needle, field = args.get("needle"), args.get("field", "source")
        require(isinstance(needle, str) and bool(needle), "INVALID_ARGUMENT", "Find text must be nonempty")
        require(field in ("source", "display"), "INVALID_ARGUMENT", "Search field must be source or display")
        deadline=time.monotonic()+2
        if field == "display":
            from .calculation_wait import wait_and_pin

            with wait_and_pin(
                self,
                lambda b: [(b.sheet(sheet), r1, c1, r2, c2)],
                deadline=deadline,
                expected_state=expected,
                cancel_event=cancel_event,
                stale_message="Find inputs changed; refresh and search again",
            ) as calc:
                read_deadline = max(deadline, time.monotonic() + 2)
                matches = self.matches(self.sheet(sheet), args, deadline=read_deadline, calc=calc, cancel_event=cancel_event)
                page = [{**match, "text": match["text"][:256]} for match in matches[offset:offset + limit]]
                require(time.monotonic() <= read_deadline, "TIMEOUT", "Search exceeded its time budget")
                more = offset + len(page) < len(matches)
                return {"matches": page, "count": len(matches), "state": self.state(), "offset": offset, "limit": limit,
                        "has_more": more, "next_offset": offset + len(page) if more else None, "truncated": len(matches) > len(page)}
        with self.lock:
            self.refresh(deadline=deadline);self.db.execute("BEGIN")
            ok = False
            try:
                self.refresh(deadline=deadline)
                require(expected is None or expected==self.state(),"STALE_STATE","Find inputs changed; refresh and search again",409)
                matches=self.matches(self.sheet(sheet),args,deadline=deadline,cancel_event=cancel_event)
                page=[{**match,"text":match["text"][:256]} for match in matches[offset:offset+limit]]
                require(time.monotonic()<=deadline,"TIMEOUT","Search exceeded its time budget")
                more=offset+len(page)<len(matches)
                ok = True
                return {"matches":page,"count":len(matches),"state":self.state(),"offset":offset,"limit":limit,
                        "has_more":more,"next_offset":offset+len(page) if more else None,"truncated":len(matches)>len(page)}
            finally:
                self.db.execute("ROLLBACK")
                if ok:
                    self.flush_results()
                else:
                    self._calculators.clear()

    def snapshot(self, path, *, cancel_event=None, discard_event=None):
        """Save a checked copy at a new path, while others can go on editing.

        The copy starts again when anything is written meanwhile. After SAVE_TRIES the workbook is held for a last, short try, so
        that a workbook that changes all the time can be saved too. Both events stop the copy. ``discard_event`` says that nobody
        wants it any more: then the unfinished file is removed. After ``cancel_event`` it stays."""
        from . import private_copy
        from .calculation_wait import _consumer_lock

        self.verify_file()
        destination = native_path(path, create=True)
        require(destination != self.path, "SAME_FILE", "Choose a different path")
        size = private_copy.stored_bytes(self.path)
        started = time.monotonic()
        deadline = started+min(private_copy.copy_limit(size),private_copy.SAVE_SECONDS)
        tries = 1
        stop = _AnyEvent(cancel_event,discard_event)

        def check():
            require(not stop.is_set(),"CANCELLED","The copy was cancelled",409)
            if time.monotonic()>deadline:
                raise private_copy.copy_timeout(size,time.monotonic()-started,1)

        # A copy that nobody wants any more is stopped below, where its file is removed.
        require(cancel_event is None or not cancel_event.is_set(),"CANCELLED","The copy was cancelled",409)
        identity = _reserve_destination(destination)
        with _discarding(destination,identity,cancel_event):
            target = sqlite3.connect(destination.as_uri()+"?mode=rw",uri=True)
            try:
                _verify_destination(destination,identity)
                while tries<=SAVE_TRIES:
                    try:
                        self._copy_unlocked(target,check,stop)
                        break
                    except private_copy.Moved:
                        tries += 1
                else:
                    with _consumer_lock(self,stop):
                        deadline = max(deadline,time.monotonic()+SNAPSHOT_SECONDS)
                        held = time.monotonic()+SNAPSHOT_SECONDS

                        def progress(*_):
                            check()
                            require(time.monotonic()<=held,"TIMEOUT",
                                    f"The workbook changed {SAVE_TRIES} times while DataHorizon copied it. Try again when the edits pause",409)

                        self.db.backup(target,pages=private_copy.COPY_PAGES,progress=progress,sleep=0.01)
                _verify_destination(destination,identity)
                try:
                    with sql_deadline(target,deadline,cancel_event=stop):
                        self.validate(target,deadline=deadline)
                        check_integrity(target,deadline)
                except EngineError as error:
                    if error.body["code"]=="TIMEOUT":
                        raise private_copy.copy_timeout(size,time.monotonic()-started,1) from error
                    raise
                self.verify_file()
                _verify_destination(destination,identity)
            finally:
                target.close()
            check()
        return {"path": str(destination), "outcome": "committed"}

    def _copy_unlocked(self, target, check, cancel_event):
        """Copy the stored workbook into ``target``. Only the first look needs its lock: no edit is half done then. Raise Moved
        when anything was written before the copy was complete."""
        from . import private_copy
        from .calculation_wait import _consumer_lock

        with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro",uri=True,isolation_level=None,timeout=0)) as source:
            try:
                while True:
                    check()
                    try:
                        with _consumer_lock(self,cancel_event):
                            version = source.execute("PRAGMA data_version").fetchone()[0]
                            state = self.state()
                            self.copied_states.append(state)  # This session keeps its new results back until the copy is there.
                        break
                    except sqlite3.OperationalError as error:
                        if not private_copy.busy(error):
                            raise
                    time.sleep(0.01)  # Another program is writing. Do not hold the workbook meanwhile.
                try:
                    private_copy.copy_pages(source,target,version,check,keep=True)
                finally:
                    self.copied_states.remove(state)
            except sqlite3.Error as error:
                if self.readonly or not private_copy.left_by_a_dead_writer(error):
                    raise
                with self.lock:
                    self.state()  # Only a connection that can write puts the file in order.
                raise private_copy.Moved from error

    def csv_export(self, sheet, args, *, cancel_event=None):
        from .calculation_wait import wait_and_pin

        r1, c1, r2, c2 = rectangle(args)
        deadline = time.monotonic() + 2
        try:
            with wait_and_pin(
                self,
                lambda b: [(b.sheet(sheet), r1, c1, r2, c2)],
                deadline=deadline,
                cancel_event=cancel_event,
            ) as calc:
                read_deadline = max(deadline, time.monotonic() + 2)
                with sql_deadline(self.db, read_deadline, cancel_event=cancel_event):
                    sid = self.sheet(sheet)
                    calc.ensure_spills(sid)
                    output = io.StringIO(newline="")
                    result = {"csv":"", "state":self.state(),
                              "report":["Values only; formulas, styles, code and native metadata are omitted.",
                                        "Blank, NULL and empty text all become empty CSV fields."]}
                    output_bytes = len(encoded(result).encode())
                    temporal_entries=[]
                    for row in range(r1, r2+1):
                        require(time.monotonic() <= read_deadline, "TIMEOUT", "CSV export exceeded its time budget")
                        # Values export uses canonical text, independent of number format.
                        row_output = io.StringIO(newline="")
                        values=[calc.cell(sid,row,col) for col in range(c1,c2+1)]
                        temporal_entries.extend({"row":row-r1+1,"col":col+1,"kind":value.kind} for col,value in enumerate(values) if isinstance(value,Temporal))
                        csv.writer(row_output).writerow([interchange_text(value) for value in values])
                        text = row_output.getvalue()
                        output_bytes += len(encoded(text).encode())-2  # Exclude each string's enclosing quotes.
                        require(output_bytes <= 4*1024*1024, "LIMIT", "CSV response exceeds 4 MiB; export a smaller selection")
                        output.write(text)
                    result.update(csv_snapshot(output.getvalue(), temporal_entries, r2-r1+1, c2-c1+1))
                    from .interchange import native_only_report
                    result["report"].extend(native_only_report(self.native_catalog()))
                    if temporal_entries:
                        result["report"].append("ISO date/time values require the companion temporal_schema to restore native kinds automatically; CSV alone is untyped.")
                    require(len(encoded(result).encode()) <= 4*1024*1024, "LIMIT", "CSV response exceeds 4 MiB; export a smaller selection")
                    return result
        except FormulaError as error:
            raise EngineError("CALCULATION_ERROR", f"Export blocked: {error}") from error
