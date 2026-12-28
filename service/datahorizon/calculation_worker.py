# SPDX-License-Identifier: GPL-3.0-only
"""Recover and prioritize missing stored and session-local formula results in the background."""
from collections import deque
from contextlib import closing, contextmanager
from functools import partial
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time

from . import engine, live_sources
from .calculation_blocks import SEEKS, BlockCache, block_rows
from .calculation_freshness import missing_block_digests
from .calculation_results import CollectingCalculator, StoreCalculator
from .calculation_session import spill_to_read
from .calculation_store import BLOCK_ROWS, CalculationStore, blocks
from .formula import FormulaError
from .formulas.arrays import ArrayValue
from .formulas.errors import without_frames
from .formulas.lambda_env import OMITTED, EtaFunctionValue, LambdaValue

PAGE_CELLS = 1024
CLEAN_PAGES_PER_CONNECTION = 16
BATCH_RESULTS = 128
MAX_VISIBLE_RANGES = 16
# A batch over fewer rows reads too few cells of each column to pay for loading blocks: with 60 columns of formulas it
# covers three rows. Measured on sheets of 6 to 60 columns: blocks save from 13 to 16 rows on and cost more below 10.
MIN_BLOCK_ROWS = 12


class _Restart(Exception):
    """An edit, refresh, clock change, or shutdown superseded this pass."""


class _Preempt(Exception):
    """A higher-priority fresh or visible request preempted lower-priority work."""


class _BatchFull(Exception):
    """Publish completed precedents and resume at the current formula."""

    def __init__(self, following=None):
        super().__init__()
        self.following = list(following) if following else []


class _SessionSnapshot:
    """Read-only view of resolved session entries and spills for one optimistic worker pass.

    Errors are handed out as copies, as SessionCalculationStore does. Every formula has its own calculator and each asks
    for the arrays, so an array with errors is copied once and the copy is used until release."""

    def __init__(self, results, kinds, clock, spills=None, failed_spills=None):
        self._results = results
        self._kinds = kinds
        self._clock = clock
        self._spills = spills or {}
        self._failed_spills = failed_spills or {}
        self._copies = {}

    def release(self):
        """Forget the copies when a batch ends: its formulas may have raised errors in them, which hold their frames."""
        self._copies.clear()

    def current_clock(self):
        return self._clock

    def spill_rect(self, origin):
        rect = self._spills.get(origin)
        if rect is None or not rect.errors:
            return rect
        if origin not in self._copies:
            self._copies[origin] = spill_to_read(rect)
        return self._copies[origin]

    def failed_spill_rect(self, origin):
        return self._failed_spills.get(origin)

    def affected_rects(self, rects):
        return set()

    def result_with_kind(self, key):
        if key in self._results:
            return True, without_frames(self._results[key]), self._kinds.get(key, "dependent")
        return False, None, None

    def result(self, key):
        if key in self._results:
            return True, without_frames(self._results[key])
        return False, None

    def results_in_with_kind(self, rectangle):
        sheet_id, r1, c1, r2, c2 = rectangle
        out = {}
        for key, value in self._results.items():
            if key[0] == sheet_id and r1 <= key[1] <= r2 and c1 <= key[2] <= c2:
                out[key] = (without_frames(value), self._kinds.get(key, "dependent"))
        return out

    def results_in(self, rectangle):
        return {k: v for k, (v, _) in self.results_in_with_kind(rectangle).items()}


# The loaders take no reader: a cache that referred to its own reader would keep up to 32 MiB until cyclic GC runs.
def _load_cells(db, sheet, col, first_row, last_row):
    return block_rows(db, "SELECT row,source,kind,nullif(style,'{}') FROM cells "
                      f"WHERE sheet_id=? AND col=? AND row IN ({SEEKS})", (sheet, col, *range(first_row, last_row + 1)))


def _load_results(db, schema, sheet, col, first_row, last_row):
    return block_rows(
        db,
        f"SELECT row,kind,value,message FROM {schema}.dh_calc_results "
        f"WHERE sheet=(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) AND col=? AND row IN ({SEEKS})",
        (sheet, col, *range(first_row, last_row + 1)),
    )


class _BlockStore(CalculationStore):
    """The store as one reader sees it: single results come from blocks. Results of its batch are in _Calculator.staged."""

    def __init__(self, db, schema):
        super().__init__(db, schema)
        self.blocks = BlockCache(partial(_load_results, db, schema))

    def _stored(self, key):
        return self.blocks.get(*key, lambda: super(_BlockStore, self)._stored(key))


class _Reader(engine.CellReader):
    """Reads of one batch. Whatever it caches is discarded with the batch when anything changed since the reader was
    opened: CalculationWorker.check_state and Workbook.store_write compare the state taken before that."""

    def __init__(self, db, private_store, session_snapshot=None, spill_candidates=None):
        self.db = db
        if private_store:
            db.execute("ATTACH DATABASE ? AS dhcalc", (private_store.as_uri() + "?mode=ro",))
        self.store = _BlockStore(db, "dhcalc" if private_store else "main")
        self._blocks = BlockCache(partial(_load_cells, db))
        self.session = session_snapshot
        self.index = None
        self._spill_candidates = spill_candidates or {}
        # The owner drains invalidation before each pass. Its state and SQLite
        # data_version guard every publication, including writes to a private store.
        self.distrusted = False
        self.unserved = frozenset()

    def sheet_order(self):
        return [(row[0], row[1]) for row in self.db.execute("SELECT id,name FROM sheets ORDER BY position,id")]

    def expect(self, keys):
        """Read in blocks only when the next batch of these formulas covers enough rows."""
        enabled = len({key[:2] for key in keys[:BATCH_RESULTS]}) >= MIN_BLOCK_ROWS
        self._blocks.enabled = self.store.blocks.enabled = enabled

    def release(self):
        """Forget blocks and copies when the batch ends. An error among its results can refer to this reader."""
        self._blocks.release()
        self.store.blocks.release()
        if self.session is not None:
            self.session.release()

    def raw(self, sheet, row, col):
        """As CellReader.raw. A block keeps the stored text, so only a cell that is read can be found invalid.
        Most cells have no style: SQLite gives NULL for it, which a column that is NOT NULL cannot hold otherwise."""
        data = self._blocks.get(sheet, row, col, lambda: self.db.execute(
            "SELECT source,kind,nullif(style,'{}') FROM cells WHERE sheet_id=? AND row=? AND col=?",
            (sheet, row, col)).fetchone())
        if data is None:
            return None
        try:
            return {"source": data[0], "kind": data[1], "style": {} if data[2] is None else json.loads(data[2])}
        except (ValueError, TypeError) as error:
            raise engine.EngineError("INVALID_INPUT", "Invalid externally stored cell metadata") from error

    def _prepare_sheet_spills(self, calc, sheet):
        if sheet in calc._spills_prepared_sheets:
            return
        candidates = self._spill_candidates.get(sheet, ())
        calc._spills_prepared_sheets.add(sheet)
        if not candidates:
            return
        from .formulas.evaluator import Pending
        saved_count = calc.count
        try:
            for row, col in candidates:
                calc.check()
                calc.count = 0
                calc.result((sheet, row, col))
        except Pending:
            calc._spills_prepared_sheets.discard(sheet)
            raise
        finally:
            calc.count = saved_count

    def scan(self, sheet, r1, c1, r2, c2):
        # Release each SQL statement before evaluating a formula from its
        # rows. A slow nested formula must not pin a reader against an edit.
        cursor = (r1, c1 - 1)
        while True:
            rows = self.db.execute(
                "SELECT row,col,source,kind FROM cells WHERE sheet_id=? "
                "AND (row,col)>(?,?) AND row<=? AND col BETWEEN ? AND ? "
                "ORDER BY row,col LIMIT ?",
                (sheet, *cursor, r2, c1, c2, BATCH_RESULTS),
            ).fetchall()
            for row, col, source, kind in rows:
                yield row, col, (source, kind)
            if len(rows) < BATCH_RESULTS:
                return
            cursor = rows[-1][:2]


class _Calculator(StoreCalculator):
    def __init__(
        self,
        reader,
        checkpoint,
        batch,
        staged,
        indexed_only,
        *,
        session_batch=None,
        staged_session=None,
        staged_spills=None,
        staged_failed_spills=None,
        overflow_mode=False,
        clock=None,
    ):
        super().__init__(reader, seconds=float("inf"), clock=clock)
        self.checkpoint = checkpoint
        self.batch = batch
        self.staged = staged
        self.indexed_only = indexed_only
        self.session_batch = [] if session_batch is None else session_batch
        self.staged_session = {} if staged_session is None else staged_session
        self.staged_spills = {} if staged_spills is None else staged_spills
        self.staged_failed_spills = {} if staged_failed_spills is None else staged_failed_spills
        self.overflow_mode = overflow_mode

    def _hydrate_staged_spill(self, key):
        if key not in self.spills and key in self.staged_spills:
            self._record_spill(key, self.staged_spills[key])
        if key not in self.failed_spills and key in self.staged_failed_spills:
            self.failed_spills[key] = self.staged_failed_spills[key]

    def result(self, key):
        if key in self.staged:
            return self.staged[key]
        if key in self.staged_session:
            self._unstorable.add(key)
            val, kind = self.staged_session[key]
            if kind in ("volatile", "overflow"):
                self._hard_volatile.add(key)
            self._hydrate_staged_spill(key)
            return val
        return super().result(key)

    def _input(self, sheet, row, col):
        item = super()._input(sheet, row, col)
        if self.indexed_only and item and item["kind"] == "formula":
            key = (sheet, row, col)
            # Volatile/dynamic formulas belong to the session overlay, not the v9 index.
            if key not in self._unstorable:
                schema = self._store.schema
                indexed = self._book.db.execute(
                    f"SELECT 1 FROM {schema}.dh_calc_precedents WHERE sheet="
                    f"(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) "
                    "AND row=? AND col=? LIMIT 1",
                    (sheet, row, col),
                ).fetchone()
                if not indexed:
                    if self.overflow_mode:
                        # Priority readers at cap evaluate overflow cells into the bounded session LRU.
                        self._cell_class[key] = "overflow"
                        self._unstorable.add(key)
                        self._hard_volatile.add(key)
                    else:
                        self._unstorable.add(key)
                        self._hard_volatile.add(key)
                        raise FormulaError("#LIMIT!", "Stored formula limit reached", storable=False)
        return item

    def check(self):
        self.checkpoint()
        super().check()

    def _check_batch_full(self):
        if len(self.batch) + len(self.session_batch) >= BATCH_RESULTS:
            raise _BatchFull(self.following)

    def remember(self, key, result):
        prev_batch = len(self.batch)
        prev_session = len(self.session_batch)
        if self.overflow_mode and self._cell_class.get(key) == "overflow":
            # Bypass CollectingCalculator.remember so overflow cells never leak into session._results/_index.
            super(CollectingCalculator, self).remember(key, result)
            if key not in self._formulas:
                return
            if isinstance(result, (ArrayValue, LambdaValue, EtaFunctionValue)) or result is OMITTED:
                return
            if isinstance(result, FormulaError) and not getattr(result, "storable", True):
                return
            is_spill_err = isinstance(result, FormulaError) and result.code == "#SPILL!"
            if key in self.spills or key in self.spilled_cells or is_spill_err:
                rects = self._precedents.get(key, ())
                self.session_batch.append((key, result, rects, "volatile"))
                self.staged_session[key] = (result, "volatile")
            else:
                self.session_batch.append((key, result, (), "overflow"))
                self.staged_session[key] = (result, "overflow")
            self._check_batch_full()
            return
        super().remember(key, result)
        if len(self.batch) > prev_batch:
            self.staged[key] = result
            self._check_batch_full()
        elif len(self.session_batch) > prev_session:
            _, val, _, kind = self.session_batch[-1]
            self.staged_session[key] = (val, kind)
            self._check_batch_full()


def _prepare_digests(reader, batch, checkpoint):
    needed = {}
    for (sheet, row, _), _, rectangles in batch:
        needed.setdefault(sheet, set()).add((row - 1) // BLOCK_ROWS)
        for target, first, _, last, _ in rectangles:
            needed.setdefault(target, set()).update(blocks(first, last))
    digests = []
    for sheet, required in needed.items():
        known = reader.store.digest_blocks(sheet, min(required), max(required))
        missing = required - known
        if missing:
            checkpoint()
            _, computed = missing_block_digests(reader.db, sheet, missing, float("inf"))
            digests.extend(computed)
    return digests


def _evaluate_keys(
    db,
    reader,
    coords,
    checkpoint,
    indexed_only,
    *,
    overflow_mode=False,
    clock=None,
    session_resolved=None,
    force_keys=None,
):
    """Evaluate a sequence of (sheet, row, col) formula coordinates up to BATCH_RESULTS.

    Returns ``(completed_all, last_coord, stop_idx, batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap, following)``.
    """
    batch, staged = [], {}
    session_batch, staged_session = [], {}
    spills, spilled_cells, failed_spills = {}, {}, {}
    skipped_cap = False
    last_coord = None
    session_resolved = session_resolved or {}
    force_keys = force_keys or set()

    for idx, key in enumerate(coords):
        checkpoint()
        sheet, row, col = key
        if key not in staged and key not in staged_session and (key in force_keys or key not in session_resolved):
            calc = _Calculator(
                reader,
                checkpoint,
                batch,
                staged,
                indexed_only,
                session_batch=session_batch,
                staged_session=staged_session,
                staged_spills=spills,
                staged_failed_spills=failed_spills,
                overflow_mode=overflow_mode,
                clock=clock,
            )
            following = None
            try:
                calc.cell(sheet, row, col)
            except _BatchFull as full:
                following = full.following
            except FormulaError as err:
                if not getattr(err, "storable", True) and err.code == "#LIMIT!":
                    skipped_cap = True
            except engine.EngineError as error:
                if error.body["code"] not in {"INVALID_INPUT", "INVALID_STYLE", "UNSUPPORTED_STYLE", "PRECISION"}:
                    raise
            finally:
                # Each key owns a short-lived calculator. Its bound input method
                # and scan closure otherwise retain the calculator, session
                # snapshot and large spill maps until cyclic GC runs.
                calc.read = calc.scan = None
            if calc.spills:
                spills.update(calc.spills)
            if calc.spilled_cells:
                if not spilled_cells:
                    spilled_cells = calc.spilled_cells
                else:
                    spilled_cells.update(calc.spilled_cells)
                calc.spilled_cells = {}
            if calc.failed_spills:
                failed_spills.update(calc.failed_spills)
            if following is not None:
                resolved_current = key in staged or key in staged_session
                if resolved_current:
                    last_coord = (row, col)
                return False, last_coord, idx, resolved_current, batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap, following
        last_coord = (row, col)
    return True, last_coord, len(coords), True, batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap, []


def _drain_continuation(
    db,
    reader,
    continuation,
    checkpoint,
    indexed_only,
    *,
    overflow_mode=False,
    clock=None,
    session_resolved=None,
):
    """Evaluate up to BATCH_RESULTS unresolved ancestor keys popped bottom-up from ``continuation``.

    Returns ``(result_tuple_or_None, skipped_cap)``. When ``chunk`` makes zero publishable progress,
    clears ``continuation`` and returns ``(None, skipped_cap)`` so callers immediately fall through
    to their SQL scan rather than abandoning remaining targets in the rectangle or page.
    """
    session_resolved = session_resolved or {}
    reader.expect(continuation[-BATCH_RESULTS:])
    chunk = []
    while continuation and len(chunk) < BATCH_RESULTS:
        checkpoint()
        key = continuation.pop()
        if key not in session_resolved and not reader.store.result(key)[0]:
            chunk.append(key)
    if not chunk:
        return None, False
    reader.expect(chunk)  # Of the keys above, those that are resolved are not evaluated.
    done, _, stop_idx, resolved_current, batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap, sub_following = _evaluate_keys(
        db,
        reader,
        chunk,
        checkpoint,
        indexed_only,
        overflow_mode=overflow_mode,
        clock=clock,
        session_resolved=session_resolved,
    )
    if not done:
        if stop_idx + 1 < len(chunk):
            continuation.extend(reversed(chunk[stop_idx + 1:]))
        if not resolved_current and (not sub_following or sub_following[0] != chunk[stop_idx]):
            continuation.append(chunk[stop_idx])
        if sub_following:
            continuation.extend(sub_following)
    if not batch and not session_batch and not spills and not spilled_cells and not failed_spills:
        continuation.clear()
        return None, skipped_cap
    return (batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap), skipped_cap


def _missing_page(db, schema, sheet, cursor):
    """Return only the missing formulas within the next page of stored coordinates."""
    # The seek and the filter must see the same inputs even if an external
    # writer inserts or deletes a cell at the boundary. Release the snapshot
    # before doing any evaluation or advancing to another page.
    with db:
        db.execute("BEGIN")
        last = db.execute(
            "SELECT row,col FROM cells WHERE sheet_id=? AND (row,col)>(?,?) "
            "ORDER BY row,col LIMIT 1 OFFSET ?",
            (sheet, *cursor, PAGE_CELLS - 1),
        ).fetchone()
        upper = "AND (row,col)<=(?,?) " if last else ""
        missing = db.execute(
            "SELECT row,col FROM cells AS c WHERE sheet_id=? AND (row,col)>(?,?) "
            f"{upper}AND (kind='formula' OR (kind='auto' AND substr(source,1,1)='=')) "
            f"AND NOT EXISTS (SELECT 1 FROM {schema}.dh_calc_results AS r WHERE r.sheet="
            f"(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) "
            "AND r.row=c.row AND r.col=c.col) ORDER BY row,col LIMIT ?",
            (sheet, *cursor, *(last or ()), sheet, PAGE_CELLS),
        ).fetchall()
    return last, [(sheet, row, col) for row, col in missing]


def evaluate_page(
    path,
    private_store,
    sheet,
    cursor,
    checkpoint,
    indexed_only=False,
    *,
    session_snapshot=None,
    spill_candidates=None,
    clock=None,
    continuation=None,
):
    """Optimistic reads on a separate connection. No transaction spans a publication."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        def interrupt():
            try:
                checkpoint()
            except (_Restart, _Preempt):
                return 1
            return 0
        db.set_progress_handler(interrupt, 2048)
        reader = None
        try:
            reader = _Reader(db, private_store, session_snapshot=session_snapshot, spill_candidates=spill_candidates)
            session_resolved = session_snapshot._results if session_snapshot is not None else {}
            cont_skipped_cap = False
            if continuation:
                drained, cont_skipped_cap = _drain_continuation(
                    db,
                    reader,
                    continuation,
                    checkpoint,
                    indexed_only,
                    overflow_mode=False,
                    clock=clock,
                    session_resolved=session_resolved,
                )
                if drained is not None:
                    batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap = drained
                    digests = _prepare_digests(reader, batch, checkpoint) if batch else []
                    return cursor, batch, digests, session_batch, spills, spilled_cells, failed_spills, skipped_cap
            # Amortize connection and attachment setup on fully cached sheets.
            # Stop at the first page with work. Cancellation and priority
            # requests still interrupt at each page and within SQLite.
            for _ in range(CLEAN_PAGES_PER_CONNECTION):
                checkpoint()
                last, missing_coords = _missing_page(db, reader.store.schema, sheet, cursor)
                if missing_coords or last is None:
                    break
                cursor = last
            if missing_coords:
                reader.expect([key for key in missing_coords if key not in session_resolved])
                done, last_coord, _, _, batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap, following = _evaluate_keys(
                    db,
                    reader,
                    missing_coords,
                    checkpoint,
                    indexed_only,
                    overflow_mode=False,
                    clock=clock,
                    session_resolved=session_resolved,
                )
                skipped_cap = skipped_cap or cont_skipped_cap
                if not done and continuation is not None and following:
                    continuation.extend(following)
                if done:
                    cursor = last
                elif last_coord is not None:
                    cursor = last_coord
            else:
                batch, session_batch, spills, spilled_cells, failed_spills, skipped_cap = [], [], {}, {}, {}, cont_skipped_cap
                cursor = last
            digests = _prepare_digests(reader, batch, checkpoint) if batch else []
            return cursor, batch, digests, session_batch, spills, spilled_cells, failed_spills, skipped_cap
        except sqlite3.OperationalError as err:
            if "interrupted" in str(err).lower():
                checkpoint()
            raise
        finally:
            if reader is not None:
                reader.release()


def evaluate_rectangle(
    path,
    private_store,
    rect,
    checkpoint,
    indexed_only=False,
    *,
    session_snapshot=None,
    spill_candidates=None,
    clock=None,
    continuation=None,
):
    """Evaluate missing formula cells in one priority rectangle (sheet, r1, c1, r2, c2)."""
    sheet, r1, c1, r2, c2 = rect
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        def interrupt():
            try:
                checkpoint()
            except (_Restart, _Preempt):
                return 1
            return 0
        db.set_progress_handler(interrupt, 2048)
        reader = None
        try:
            reader = _Reader(db, private_store, session_snapshot=session_snapshot, spill_candidates=spill_candidates)
            session_resolved = session_snapshot._results if session_snapshot is not None else {}
            if continuation:
                drained, _ = _drain_continuation(
                    db,
                    reader,
                    continuation,
                    checkpoint,
                    indexed_only,
                    overflow_mode=indexed_only,
                    clock=clock,
                    session_resolved=session_resolved,
                )
                if drained is not None:
                    batch, session_batch, spills, spilled_cells, failed_spills, _ = drained
                    digests = _prepare_digests(reader, batch, checkpoint) if batch else []
                    return False, batch, digests, session_batch, spills, spilled_cells, failed_spills
            schema = reader.store.schema
            rows = db.execute(
                "SELECT row,col FROM cells AS c WHERE sheet_id=? AND row BETWEEN ? AND ? AND col BETWEEN ? AND ? "
                "AND (kind='formula' OR (kind='auto' AND substr(source,1,1)='=')) "
                f"AND NOT EXISTS (SELECT 1 FROM {schema}.dh_calc_results AS r WHERE r.sheet="
                f"(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) "
                "AND r.row=c.row AND r.col=c.col) ORDER BY row,col",
                (sheet, r1, r2, c1, c2, sheet),
            ).fetchall()
            coords = [(sheet, r, c) for r, c in rows if (sheet, r, c) not in session_resolved]
            if not coords:
                return True, [], [], [], {}, {}, {}
            reader.expect(coords)
            done, _, _, _, batch, session_batch, spills, spilled_cells, failed_spills, _, following = _evaluate_keys(
                db,
                reader,
                coords,
                checkpoint,
                indexed_only,
                overflow_mode=indexed_only,
                clock=clock,
                session_resolved=session_resolved,
            )
            if not done and continuation is not None and following:
                continuation.extend(following)
            digests = _prepare_digests(reader, batch, checkpoint) if batch else []
            return done, batch, digests, session_batch, spills, spilled_cells, failed_spills
        except sqlite3.OperationalError as err:
            if "interrupted" in str(err).lower():
                checkpoint()
            raise
        finally:
            if reader is not None:
                reader.release()


def evaluate_clock_keys(
    path,
    private_store,
    keys,
    checkpoint,
    indexed_only=False,
    *,
    session_snapshot=None,
    spill_candidates=None,
    clock=None,
):
    """Re-evaluate clock-volatile cells after a session clock advance."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        def interrupt():
            try:
                checkpoint()
            except _Restart:
                return 1
            return 0
        db.set_progress_handler(interrupt, 2048)
        reader = None
        try:
            reader = _Reader(db, private_store, session_snapshot=session_snapshot, spill_candidates=spill_candidates)
            reader.expect(keys)
            done, _, _, _, batch, session_batch, spills, spilled_cells, failed_spills, _, _ = _evaluate_keys(
                db,
                reader,
                keys,
                checkpoint,
                indexed_only,
                overflow_mode=indexed_only,
                clock=clock,
                force_keys=set(keys),
            )
            digests = _prepare_digests(reader, batch, checkpoint) if batch else []
            return done, batch, digests, session_batch, spills, spilled_cells, failed_spills
        except sqlite3.OperationalError as err:
            if "interrupted" in str(err).lower():
                checkpoint()
            raise
        finally:
            if reader is not None:
                reader.release()


class CalculationWorker:
    def __init__(self, book):
        self.book = book
        self.requested = threading.Event()
        self.stopped = threading.Event()
        self.reading = threading.Lock()
        self._sched_lock = threading.Lock()
        self._progress_cond = threading.Condition(self._sched_lock)
        self._progress_seq = 0
        self._fresh_queue: deque[tuple] = deque()
        self._visible_ranges: deque[tuple] = deque(maxlen=MAX_VISIBLE_RANGES)
        self._priority_event = threading.Event()
        self._scan_state = None
        self._scan_sheets: list[str] = []
        self._scan_sheet_idx = 0
        self._scan_cursor = (0, 0)
        self._scan_continuation: list[tuple] = []
        self._idle_state = None
        self._working = False
        self._cap_skipped = False
        self._last_publish_partial = False
        self.thread = threading.Thread(target=self.run, name="DataHorizon recalculation", daemon=True)

    def start(self):
        self.wake()
        self.thread.start()

    def wake(self):
        """Wake worker and restart background pass (used on open, commit, refresh, recalc)."""
        with self._sched_lock:
            self._idle_state = None
            self._scan_state = None
            self._cap_skipped = False
            self.requested.set()
            self._progress_seq += 1
            self._progress_cond.notify_all()

    def ensure_running(self):
        """Wake the worker if idle/sleeping without aborting an active pass or resetting scan cursor."""
        with self._sched_lock:
            if self._working:
                return
            self._idle_state = None
            self.requested.set()
            self._progress_cond.notify_all()

    def prioritize_fresh(self, rect: tuple) -> None:
        """Enqueue a Tier-1 fresh waiter rectangle and preempt lower-priority work."""
        with self._sched_lock:
            self._idle_state = None
            if rect not in self._fresh_queue:
                self._fresh_queue.append(rect)
            self._priority_event.set()
            self._progress_seq += 1
            self._progress_cond.notify_all()

    def set_visible_range(self, rect: tuple) -> None:
        """Register a Tier-2 visible rectangle (most-recent-first) and preempt background scanning."""
        with self._sched_lock:
            self._idle_state = None
            try:
                self._visible_ranges.remove(rect)
            except ValueError:
                pass
            self._visible_ranges.append(rect)
            self._priority_event.set()
            self._progress_seq += 1
            self._progress_cond.notify_all()

    def _requeue_priority(self, tier: str, rect: tuple) -> None:
        with self._sched_lock:
            if tier == "fresh":
                if rect not in self._fresh_queue:
                    self._fresh_queue.appendleft(rect)
            else:
                try:
                    self._visible_ranges.remove(rect)
                except ValueError:
                    pass
                self._visible_ranges.append(rect)
            self._priority_event.set()

    def is_idle_for(self, state_pair) -> bool:
        with self._sched_lock:
            return (
                self._idle_state == state_pair
                and not self._fresh_queue
                and not self._visible_ranges
                and not self.requested.is_set()
            )

    def cap_skipped(self) -> bool:
        with self._sched_lock:
            return self._cap_skipped

    def wait_until(self, predicate, deadline: float, cancel_event=None) -> bool:
        """Wait on progress notifications until predicate() returns True, deadline expires, or cancelled."""
        while True:
            with self._progress_cond:
                seq = self._progress_seq
            if predicate():
                return True
            if self.stopped.is_set():
                return predicate()
            if cancel_event is not None and cancel_event.is_set():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return predicate()
            with self._progress_cond:
                if self._progress_seq == seq and not self.stopped.is_set():
                    self._progress_cond.wait(timeout=min(remaining, 0.05))

    def notify_progress(self):
        with self._progress_cond:
            self._progress_seq += 1
            self._progress_cond.notify_all()

    def close(self):
        with self._sched_lock:
            self.stopped.set()
            self.requested.set()
            self._priority_event.set()
            self._progress_seq += 1
            self._progress_cond.notify_all()
        self.thread.join()

    def release_private_store(self):
        # The caller holds book.lock: a subsequent pass cannot capture the
        # retiring filename. Wait for the current page to release its handle.
        self.wake()
        with self.reading:
            pass

    def checkpoint(self):
        if self.requested.is_set() or self.stopped.is_set():
            raise _Restart

    def _visible_checkpoint(self):
        self.checkpoint()
        with self._sched_lock:
            if self._fresh_queue:
                raise _Preempt

    def _background_checkpoint(self):
        self.checkpoint()
        if self._priority_event.is_set():
            raise _Preempt

    @contextmanager
    def workbook_lock(self):
        # A caller may close the workbook while holding its reentrant lock.
        # Cancellation must reach a worker waiting to publish or drain roots.
        while not self.book.lock.acquire(timeout=.025):
            self.checkpoint()
        try:
            self.checkpoint()
            yield
        finally:
            self.book.lock.release()

    def check_state(self, state):
        self.checkpoint()
        self.book.verify_file()
        if (self.book.state(), self.book.data_version()) != state:
            raise _Restart

    def publish(self, state, batch, digests):
        retry_seconds = .025
        self._last_publish_partial = False
        while True:
            with self.workbook_lock():
                self.check_state(state)
                skips = self.book.store_skips
                if self.book.flush_results(batch, prepared_digests=digests):
                    self._last_publish_partial = bool(getattr(self.book, "_last_flush_partial", False))
                    self.notify_progress()
                    return True
                if self.book.store_skips == skips:
                    self._last_publish_partial = True
                    return False  # No admissible result at the index cap.
            # A pinned snapshot can prevent COMMIT in rollback-journal mode.
            # Retry this batch after releasing the workbook to foreground operations.
            self.requested.wait(retry_seconds)
            retry_seconds = min(retry_seconds * 2, 1)

    def publish_session(self, state, session_batch, spills=None, spilled_cells=None, failed_spills=None):
        if not session_batch and not spills and not spilled_cells and not failed_spills:
            return False, False
        with self.workbook_lock():
            self.check_state(state)
            changed, invalidated = self.book.flush_session_results(
                session_batch,
                spills=spills,
                spilled_cells=spilled_cells,
                failed_spills=failed_spills,
            )
            if changed:
                self.notify_progress()
            if invalidated:
                with self._sched_lock:
                    self._idle_state = None
                    self._scan_state = None
                    self._scan_sheet_idx = 0
                    self._scan_cursor = (0, 0)
                    self._scan_continuation.clear()
            return changed, bool(invalidated)

    def _snapshot_context(self):
        book = self.book
        sess_results, sess_kinds, sess_recheck, clock, spills, failed_spills = book.session.snapshot_for_worker()
        snapshot = _SessionSnapshot(sess_results, sess_kinds, clock, spills=spills, failed_spills=failed_spills)
        if not book._spill_candidates_loaded:
            with engine.sql_deadline(book.db, time.monotonic() + 5, cancel_event=self.stopped):
                book._reload_spill_candidates()
        spill_candidates = {
            sid: book._sheet_spill_candidates(sid, transactional=False)
            for sid in book._spill_candidates
        }
        return snapshot, list(sess_recheck.keys()), clock, spill_candidates

    def _pop_priority(self):
        with self._sched_lock:
            if self._fresh_queue:
                return "fresh", self._fresh_queue.popleft()
            if self._visible_ranges:
                return "visible", self._visible_ranges.pop()
            self._priority_event.clear()
            return None, None

    def _load_spill_candidates_off_lock(self, state):
        book = self.book
        with self.reading:
            self.checkpoint()
            with closing(sqlite3.connect(book.path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
                def interrupt():
                    try:
                        self.checkpoint()
                    except _Restart:
                        return 1
                    return 0
                db.set_progress_handler(interrupt, 2048)
                try:
                    candidates = engine.scan_spill_candidates(db)
                except sqlite3.OperationalError as exc:
                    if "interrupted" in str(exc).lower():
                        raise _Restart from exc
                    raise
                finally:
                    db.set_progress_handler(None, 0)
        with self.workbook_lock():
            self.check_state(state)
            if not book._spill_candidates_loaded:
                book._spill_candidates = candidates
                book._spill_candidates_loaded = True

    def _drain_ready(self):
        book = self.book
        while True:
            self.checkpoint()
            need_spill_scan = None
            with self.workbook_lock():
                progress = book.refresh()
                if not book.distrusted and not book.unserved and not book.store.roots():
                    state = book.state(), book.version
                    if not book._spill_candidates_loaded:
                        if book._total_formulas == 0:
                            book._spill_candidates = {}
                            book._spill_candidates_loaded = True
                        else:
                            need_spill_scan = state
                    if need_spill_scan is None:
                        indexed_only = book.index is not None and len(book.index) >= engine.STORED_FORMULA_LIMIT
                        sheets = [row[0] for row in book.db.execute("SELECT id FROM sheets ORDER BY position,id")]
                        private = Path(book._temp_store_dir) / "calc.sqlite" if book.store.schema == "dhcalc" else None
                        session_snap, clock_keys, clock, spill_candidates = self._snapshot_context()
                        return state, indexed_only, sheets, private, session_snap, clock_keys, clock, spill_candidates
            if need_spill_scan is not None:
                self._load_spill_candidates_off_lock(need_spill_scan)
                continue
            if not progress:
                self.requested.wait(.01)

    def _run_clock_rechecks(self, state, indexed_only, private, session_snap, clock_keys, clock, spill_candidates):
        if not clock_keys:
            return False
        remaining = list(clock_keys)
        while remaining:
            self.checkpoint()
            with self.reading:
                self.checkpoint()
                done, batch, digests, sess_batch, spills, spilled_cells, failed_spills = evaluate_clock_keys(
                    self.book.path,
                    private,
                    remaining,
                    self.checkpoint,
                    indexed_only,
                    session_snapshot=session_snap,
                    spill_candidates=spill_candidates,
                    clock=clock,
                )
            batch_ok = True
            if batch:
                batch_ok = self.publish(state, batch, digests) and not self._last_publish_partial
            if batch_ok and (sess_batch or spills or spilled_cells or failed_spills):
                self.publish_session(state, sess_batch, spills, spilled_cells, failed_spills)
            if not batch_ok and not indexed_only:
                indexed_only = True
                with self._sched_lock:
                    self._cap_skipped = True
                with self.workbook_lock():
                    self.check_state(state)
                    session_snap, remaining, clock, spill_candidates = self._snapshot_context()
                continue
            with self.workbook_lock():
                self.check_state(state)
                next_remaining = self.book.session.pending_clock_keys()
                if not batch and not sess_batch and next_remaining:
                    # Unresolvable clock key (e.g. direct-SQLite invalid cell): drop it to avoid spinning.
                    self.book.session.drop_clock_recheck(next_remaining)
                    self.notify_progress()
                    break
                if done or not next_remaining:
                    if next_remaining:
                        self.book.session.drop_clock_recheck(next_remaining)
                        self.notify_progress()
                    break
                session_snap, remaining, clock, spill_candidates = self._snapshot_context()
        return True

    def _run_priority_rect(self, state, indexed_only, private, rect, session_snap, clock, spill_candidates, *, tier="fresh"):
        cp = self._visible_checkpoint if tier == "visible" else self.checkpoint
        continuation: list[tuple] = []
        try:
            while True:
                cp()
                with self.reading:
                    cp()
                    done, batch, digests, sess_batch, spills, spilled_cells, failed_spills = evaluate_rectangle(
                        self.book.path,
                        private,
                        rect,
                        cp,
                        indexed_only,
                        session_snapshot=session_snap,
                        spill_candidates=spill_candidates,
                        clock=clock,
                        continuation=continuation,
                    )
                published_any = False
                batch_full = True
                if batch:
                    admitted = self.publish(state, batch, digests)
                    if not admitted or self._last_publish_partial:
                        indexed_only = True
                        batch_full = False
                        continuation.clear()
                        with self._sched_lock:
                            self._cap_skipped = True
                    if admitted:
                        published_any = True
                if batch_full and (sess_batch or spills or spilled_cells or failed_spills):
                    self.publish_session(state, sess_batch, spills, spilled_cells, failed_spills)
                    published_any = True
                if not batch_full:
                    # Cap was hit (zero or partial admission): retry immediately with overflow_mode=True.
                    with self.workbook_lock():
                        self.check_state(state)
                        session_snap, _, clock, spill_candidates = self._snapshot_context()
                    continue
                if done or not published_any:
                    break
                if tier == "visible":
                    with self._sched_lock:
                        if self._fresh_queue:
                            self._visible_ranges.append(rect)
                            break
                with self.workbook_lock():
                    self.check_state(state)
                    session_snap, _, clock, spill_candidates = self._snapshot_context()
        except _Preempt:
            self._requeue_priority(tier, rect)
            return indexed_only
        except (_Restart, sqlite3.OperationalError):
            self._requeue_priority(tier, rect)
            raise
        return indexed_only

    def calculate(self):
        book = self.book
        (
            state,
            indexed_only,
            sheets,
            private,
            session_snap,
            clock_keys,
            clock,
            spill_candidates,
        ) = self._drain_ready()

        # 0. Recheck clock-volatile cells first so same-day TODAY() dependents stay valid.
        if clock_keys:
            self._run_clock_rechecks(state, indexed_only, private, session_snap, clock_keys, clock, spill_candidates)
            with self.workbook_lock():
                self.check_state(state)
                session_snap, _, clock, spill_candidates = self._snapshot_context()

        # Reset resumable cursor only when state changed since last scan.
        with self._sched_lock:
            if self._scan_state != state:
                self._scan_state = state
                self._scan_sheets = list(sheets)
                self._scan_sheet_idx = 0
                self._scan_cursor = (0, 0)
                self._scan_continuation.clear()
                self._cap_skipped = False

        while True:
            self.checkpoint()
            # 1 & 2. Drain Tier-1 fresh waiters, then Tier-2 visible ranges.
            tier, rect = self._pop_priority()
            while rect is not None:
                with self.workbook_lock():
                    self.check_state(state)
                    session_snap, _, clock, spill_candidates = self._snapshot_context()
                indexed_only = self._run_priority_rect(
                    state, indexed_only, private, rect, session_snap, clock, spill_candidates, tier=tier
                )
                tier, rect = self._pop_priority()

            # 3. Resume background sheet scan until finished or preempted.
            with self._sched_lock:
                sheet_idx = self._scan_sheet_idx
                cursor = self._scan_cursor
                scan_sheets = self._scan_sheets
            if sheet_idx >= len(scan_sheets):
                with self.workbook_lock():
                    self.check_state(state)
                    has_clock = book.session.has_pending_clock()
                    # Outside readers may use a source again only once its results are in the file.
                    settled = has_clock or live_sources.settle(book)
                if not settled:
                    self.requested.wait(.05)
                    self.checkpoint()
                    continue
                if has_clock:
                    with self.workbook_lock():
                        self.check_state(state)
                        session_snap, clock_keys, clock, spill_candidates = self._snapshot_context()
                    self._run_clock_rechecks(
                        state, indexed_only, private, session_snap, clock_keys, clock, spill_candidates
                    )
                    continue
                with self._sched_lock:
                    if not self._fresh_queue and not self._visible_ranges and not self.requested.is_set():
                        self._idle_state = state
                        self._progress_seq += 1
                        self._progress_cond.notify_all()
                        return
                continue

            sheet = scan_sheets[sheet_idx]
            with self._sched_lock:
                work_continuation = list(self._scan_continuation)
            with self.workbook_lock():
                self.check_state(state)
                session_snap, _, clock, spill_candidates = self._snapshot_context()
            try:
                with self.reading:
                    self._background_checkpoint()
                    (
                        next_cursor,
                        batch,
                        digests,
                        sess_batch,
                        spills,
                        spilled_cells,
                        failed_spills,
                        skipped_cap,
                    ) = evaluate_page(
                        book.path,
                        private,
                        sheet,
                        cursor,
                        self._background_checkpoint,
                        indexed_only,
                        session_snapshot=session_snap,
                        spill_candidates=spill_candidates,
                        clock=clock,
                        continuation=work_continuation,
                    )
            except _Preempt:
                # Yield immediately to Tier-1/Tier-2; cursor and continuation stay intact to resume later.
                continue

            if skipped_cap:
                with self._sched_lock:
                    self._cap_skipped = True
            retry_page_indexed = False
            rescan_invalidated = False
            batch_full = True
            if batch:
                admitted = self.publish(state, batch, digests)
                if not admitted or self._last_publish_partial:
                    if not indexed_only:
                        retry_page_indexed = True
                    indexed_only = True
                    batch_full = False
                    with self._sched_lock:
                        self._cap_skipped = True
            if batch_full and (sess_batch or spills or spilled_cells or failed_spills):
                _, rescan_invalidated = self.publish_session(state, sess_batch, spills, spilled_cells, failed_spills)
            if not batch and not sess_batch:
                with self.workbook_lock():
                    self.check_state(state)

            if rescan_invalidated:
                with self._sched_lock:
                    self._scan_state = state
                    self._scan_sheet_idx = 0
                    self._scan_cursor = (0, 0)
                    self._scan_continuation.clear()
            elif retry_page_indexed:
                with self._sched_lock:
                    self._scan_continuation.clear()
            else:
                with self._sched_lock:
                    if next_cursor is None:
                        self._scan_sheet_idx = sheet_idx + 1
                        self._scan_cursor = (0, 0)
                        self._scan_continuation.clear()
                    else:
                        self._scan_cursor = next_cursor
                        self._scan_continuation = work_continuation

    def run(self):
        while True:
            if not self.requested.is_set() and not self._priority_event.is_set() and not self.stopped.is_set():
                with self._progress_cond:
                    if not self.requested.is_set() and not self._priority_event.is_set() and not self.stopped.is_set():
                        self._progress_cond.wait(timeout=0.5)
            if self.stopped.is_set():
                return
            if not self.requested.is_set() and not self._priority_event.is_set():
                continue
            self.requested.clear()
            if self.stopped.is_set():
                return
            with self._sched_lock:
                self._working = True
            try:
                self.calculate()
            except _Restart:
                self.requested.set()
            except sqlite3.OperationalError as error:
                if "locked" in str(error).lower() or "busy" in str(error).lower():
                    self.stopped.wait(.05)
                    self.requested.set()
                elif self.requested.is_set() or self._priority_event.is_set():
                    continue
                else:
                    logging.getLogger(__name__).exception("Background calculation failed")
            except (engine.EngineError, sqlite3.Error, OSError, ValueError):
                if self.stopped.is_set():
                    return
                logging.getLogger(__name__).exception("Background calculation failed")
            finally:
                with self._sched_lock:
                    self._working = False
