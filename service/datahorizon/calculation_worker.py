# SPDX-License-Identifier: GPL-3.0-only
"""Recover missing stored results while a managed workbook is open."""
from contextlib import closing, contextmanager
import logging
from pathlib import Path
import sqlite3
import threading

from . import engine
from .calculation_freshness import missing_block_digests
from .calculation_results import StoreCalculator
from .calculation_store import BLOCK_ROWS, CalculationStore, blocks
from .formula import FormulaError

PAGE_CELLS = 1024
BATCH_RESULTS = 128


class _Restart(Exception):
    """An edit or shutdown superseded this pass."""


class _BatchFull(Exception):
    """Publish completed precedents and resume at the current formula."""


class _Reader(engine.CellReader):
    def __init__(self, db, private_store):
        self.db = db
        if private_store:
            db.execute("ATTACH DATABASE ? AS dhcalc", (private_store.as_uri() + "?mode=ro",))
        self.store = CalculationStore(db, "dhcalc" if private_store else "main")
        # The owner drains invalidation before each pass. Its state and SQLite
        # data_version guard every publication, including writes to a private store.
        self.distrusted = False
        self.unserved = frozenset()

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
    def __init__(self, reader, checkpoint, batch, staged, indexed_only):
        super().__init__(reader, seconds=float("inf"))
        self.checkpoint = checkpoint
        self.batch = batch
        self.staged = staged
        self.indexed_only = indexed_only

    def result(self, key):
        if key in self.staged:
            return self.staged[key]
        return super().result(key)

    def _input(self, sheet, row, col):
        item = super()._input(sheet, row, col)
        if self.indexed_only and item and item["kind"] == "formula":
            # An invalidated indexed formula retains its precedent rows. An
            # unindexed missing formula cannot be stored or safely cached by a reader.
            schema = self._store.schema
            indexed = self._book.db.execute(
                f"SELECT 1 FROM {schema}.dh_calc_precedents WHERE sheet="
                f"(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) "
                "AND row=? AND col=? LIMIT 1", (sheet, row, col)
            ).fetchone()
            if not indexed:
                self._unstorable.add((sheet, row, col))
                raise FormulaError("#LIMIT!", "Stored formula limit reached")
        return item

    def check(self):
        self.checkpoint()
        super().check()

    def remember(self, key, result):
        previous = len(self.batch)
        super().remember(key, result)
        if len(self.batch) > previous:
            self.staged[key] = result
            if len(self.batch) >= BATCH_RESULTS:
                raise _BatchFull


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


def evaluate_page(path, private_store, sheet, cursor, checkpoint, indexed_only=False):
    """Optimistic reads on a separate connection. No transaction spans a publication."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        def interrupt():
            try:
                checkpoint()
            except _Restart:
                return 1
            return 0
        db.set_progress_handler(interrupt, 2048)
        reader = _Reader(db, private_store)
        # Bound the number of *stored inputs* visited even on sheets without formulas.
        schema = reader.store.schema
        cells = db.execute(
            "SELECT row,col,CASE WHEN kind='formula' OR (kind='auto' AND substr(source,1,1)='=') "
            f"THEN NOT EXISTS (SELECT 1 FROM {schema}.dh_calc_results AS r WHERE r.sheet="
            f"(SELECT number FROM {schema}.dh_calc_sheets WHERE sheet_id=?) "
            "AND r.row=c.row AND r.col=c.col) ELSE 0 END "
            "FROM cells AS c WHERE sheet_id=? AND (row,col)>(?,?) ORDER BY row,col LIMIT ?",
            (sheet, sheet, *cursor, PAGE_CELLS),
        ).fetchall()
        batch, staged = [], {}
        for row, col, missing in cells:
            checkpoint()
            if missing and (sheet, row, col) not in staged:
                # Keep only publishable results across cells. Each independent
                # calculation gets its own input budget, cache and error state.
                calc = _Calculator(reader, checkpoint, batch, staged, indexed_only)
                try:
                    calc.cell(sheet, row, col)
                except _BatchFull:
                    if (sheet, row, col) in staged:
                        cursor = row, col
                    break
                except FormulaError:
                    # Storable errors are in the batch. Other errors retain the
                    # foreground evaluator's behavior during this worker milestone.
                    pass
                except engine.EngineError as error:
                    # Direct SQLite access can leave an invalid cell in an
                    # otherwise readable workbook. Its managed read reports
                    # the validation error; independent formulas can finish.
                    if error.body["code"] not in {"INVALID_INPUT", "INVALID_STYLE", "UNSUPPORTED_STYLE", "PRECISION"}:
                        raise
            cursor = row, col
        else:
            if len(cells) < PAGE_CELLS:
                cursor = None
        return cursor, batch, _prepare_digests(reader, batch, checkpoint)


class CalculationWorker:
    def __init__(self, book):
        self.book = book
        self.requested = threading.Event()
        self.stopped = threading.Event()
        self.reading = threading.Lock()
        self.thread = threading.Thread(target=self.run, name="DataHorizon recalculation", daemon=True)

    def start(self):
        self.wake()
        self.thread.start()

    def wake(self):
        self.requested.set()

    def close(self):
        self.stopped.set()
        self.wake()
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
        while True:
            with self.workbook_lock():
                self.check_state(state)
                skips = self.book.store_skips
                if self.book.flush_results(batch, prepared_digests=digests):
                    return True
                if self.book.store_skips == skips:
                    return False  # No admissible result at the index cap.
            # A pinned snapshot can prevent COMMIT in rollback-journal mode.
            # Retry this batch after releasing the workbook to foreground operations.
            self.requested.wait(retry_seconds)
            retry_seconds = min(retry_seconds * 2, 1)

    def calculate(self):
        book = self.book
        while True:
            self.checkpoint()
            with self.workbook_lock():
                # refresh settles one deletion slice. A workbook whose roots
                # are already clear can be scanned without loading its index.
                progress = book.refresh()
                if not book.distrusted and not book.unserved and not book.store.roots():
                    state = book.state(), book.version
                    indexed_only = book.index is not None and len(book.index) >= engine.STORED_FORMULA_LIMIT
                    sheets = [row[0] for row in book.db.execute("SELECT id FROM sheets ORDER BY position,id")]
                    private = Path(book._temp_store_dir) / "calc.sqlite" if book.store.schema == "dhcalc" else None
                    break
            if not progress:
                self.requested.wait(.01)
        for sheet in sheets:
            cursor = (0, 0)
            while cursor is not None:
                self.checkpoint()
                with self.reading:
                    self.checkpoint()
                    cursor, batch, digests = evaluate_page(book.path, private, sheet, cursor, self.checkpoint, indexed_only)
                if batch:
                    if not self.publish(state, batch, digests):
                        indexed_only = True
                else:
                    with self.workbook_lock():
                        self.check_state(state)

    def run(self):
        while self.requested.wait():
            self.requested.clear()
            if self.stopped.is_set():
                return
            try:
                self.calculate()
            except _Restart:
                self.wake()
            except sqlite3.OperationalError as error:
                if self.requested.is_set():
                    continue
                if "locked" in str(error).lower() or "busy" in str(error).lower():
                    self.stopped.wait(.05)
                    self.wake()
                else:
                    logging.getLogger(__name__).exception("Background calculation failed")
            except (engine.EngineError, sqlite3.Error, OSError, ValueError):
                logging.getLogger(__name__).exception("Background calculation failed")
