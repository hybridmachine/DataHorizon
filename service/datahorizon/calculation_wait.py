# SPDX-License-Identifier: GPL-3.0-only
"""Wait-before-pin coordinator and stored-value readers for calculation consumers."""

from contextlib import closing, contextmanager, suppress
from pathlib import Path
import sqlite3
import time

from .calculation_store import CalculationStore
from .engine import EVALUATED, EngineError, Workbook, _reserve_destination, typed
from .formula import FormulaError, MAX_COLS, MAX_ROWS
from .formulas.errors import UNMAINTAINED_MESSAGE, without_frames
from .private_copy import Clock, Moved, copy_limit, copy_pages, copy_timeout, left_by_a_dead_writer, stored_bytes

PRIORITIZE_TILE_CELLS = 4_096
PRIORITIZE_SCOPE_LIMIT = 10_000


def scope_cell_count(rects) -> int:
    if not rects:
        return 0
    total = 0
    for _, r1, c1, r2, c2 in rects:
        total += max(0, r2 - r1 + 1) * max(0, c2 - c1 + 1)
    return total


def tile_rects(rects, max_cells: int = PRIORITIZE_TILE_CELLS) -> list[tuple]:
    """Split rectangles larger than ``max_cells`` into horizontal row stripes."""
    tiled = []
    for sid, r1, c1, r2, c2 in rects:
        width = max(1, c2 - c1 + 1)
        height = max(0, r2 - r1 + 1)
        if width * height <= max_cells:
            tiled.append((sid, r1, c1, r2, c2))
            continue
        stride = max(1, max_cells // width)
        row = r1
        while row <= r2:
            tiled.append((sid, row, c1, min(r2, row + stride - 1), c2))
            row += stride
    return tiled


def scope_resolved_locked(book, rects) -> bool:
    """True if every formula in ``rects`` (or the whole workbook when ``rects is None``) has a verified result."""
    if rects is None:
        return book.calculation_status(_refresh=False)["pending_count"] == 0
    if not rects:
        return True
    if scope_cell_count(rects) > PRIORITIZE_SCOPE_LIMIT:
        status = book.calculation_status(_refresh=False)
        if status["pending_count"] == 0:
            return True
        if status["index_cap_reached"]:
            return False
        return book._rects_resolved_locked(rects)
    return book._rects_resolved_locked(rects)


def prioritize_scope_locked(book, rects) -> None:
    """Boost ``rects`` on the calculation worker without ever enqueuing oversized priority rects."""
    if book.worker is None:
        return
    if rects is None or scope_cell_count(rects) > PRIORITIZE_SCOPE_LIMIT:
        book.worker.ensure_running()
    elif rects:
        book._prioritize_target_rects_locked(tile_rects(rects))


def _raise_pending(book, message=None):
    status = book.calculation_status(_refresh=False)
    raise EngineError(
        "CALCULATION_PENDING",
        message or "Calculation is still in progress; retry or wait for calculation",
        409,
        calculation_status=status,
    )


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise EngineError("CANCELLED", "Operation cancelled", 409)


@contextmanager
def _consumer_lock(book, cancel_event):
    # Closing the last handle cancels and joins jobs under this same lock.
    # A waiting consumer must be able to exit without acquiring it first.
    if cancel_event is None:
        with book.lock:
            yield
        return
    while not book.lock.acquire(timeout=0.05):
        _check_cancel(cancel_event)
    try:
        _check_cancel(cancel_event)
        yield
    finally:
        book.lock.release()


class StoredValueReader:
    """Calculator-compatible reader serving verified stored and session results inside a pinned snapshot."""

    def __init__(
        self,
        book,
        *,
        deadline: float,
        fallback_seconds: float | None = None,
        allow_pending_error: bool = True,
        include_spills: bool = True,
    ):
        self.book = book
        self.deadline = deadline
        self.fallback_seconds = fallback_seconds
        self.allow_pending_error = allow_pending_error
        self.include_spills = include_spills
        self._fallback = None
        self._spills_hydrated: set[str] = set()
        self.spilled_cells: dict[tuple, tuple] = {}
        self._worker_idle = (
            book.worker is not None
            and not book.distrusted
            and book.worker.is_idle_for((book.state(), book.version))
        )
        self._use_stored = (
            book.worker is not None
            and book.store is not None
            and not book.distrusted
        )

    def _get_fallback(self):
        if self._fallback is None:
            remaining = max(0.0, self.deadline - time.monotonic())
            secs = min(self.fallback_seconds, remaining) if self.fallback_seconds is not None else remaining
            self._fallback = self.book.calculator(seconds=secs)
        return self._fallback

    def ensure_spills(self, sheet: str, *, window=None, allowed_rows=None):
        """Hydrate once per sheet. A scoped reader must stay within its initial window."""
        if not self.include_spills or sheet in self._spills_hydrated:
            return
        self._spills_hydrated.add(sheet)
        if self._use_stored:
            bounds = window or (1, 1, MAX_ROWS, MAX_COLS)
            spilled = self.book.session.spilled_in(sheet, *bounds, allowed_rows=allowed_rows)
            if spilled:
                self.spilled_cells.update(spilled)
        else:
            calc = self._get_fallback()
            calc.ensure_spills(sheet)
            if calc.spilled_cells:
                self.spilled_cells.update(calc.spilled_cells)

    def cell(self, sheet: str, row: int, col: int):
        if not self._use_stored:
            calc = self._get_fallback()
            val = calc.cell(sheet, row, col)
            if calc.spilled_cells:
                self.spilled_cells.update(calc.spilled_cells)
            return val
        self.ensure_spills(sheet)
        key = (sheet, row, col)
        raw = self.book.raw(sheet, row, col)
        if raw is None:
            spilled = self.spilled_cells.get(key)
            if spilled is not None:
                val = spilled[1]
                if isinstance(val, FormulaError):
                    raise without_frames(val)
                return val
            return None
        item = typed(raw)
        if item["kind"] in ("blank", "null"):
            spilled = self.spilled_cells.get(key)
            if spilled is not None:
                val = spilled[1]
                if isinstance(val, FormulaError):
                    raise without_frames(val)
                return val
            return None
        if item["kind"] == "unmaintained":
            raise FormulaError("#REF!", UNMAINTAINED_MESSAGE)
        if item["kind"] not in EVALUATED:
            return item["value"]
        if key not in self.book.unserved:
            found, value = self.book.store.result(key)
            if not found:
                found, value = self.book.session.result(key)
            if found:
                if isinstance(value, FormulaError):
                    raise value
                return value
        if self._worker_idle:
            calc = self._get_fallback()
            calc.ensure_spills(sheet)
            val = calc.cell(sheet, row, col)
            if calc.spilled_cells:
                self.spilled_cells.update(calc.spilled_cells)
            return val
        if self.allow_pending_error:
            _raise_pending(self.book)
        calc = self._get_fallback()
        calc.ensure_spills(sheet)
        val = calc.cell(sheet, row, col)
        if calc.spilled_cells:
            self.spilled_cells.update(calc.spilled_cells)
        return val


class SnapshotStoredCalculator:
    """Calculator-compatible reader for a read-only background snapshot paired with a session snapshot."""

    def __init__(
        self,
        snapshot: Workbook,
        *,
        pinned_state: str,
        session_snap,
        unserved_snap: frozenset,
        use_main_store: bool,
        fallback_factory,
        worker_idle: bool = False,
    ):
        self.snapshot = snapshot
        self.pinned_epoch = snapshot.epoch
        self.pinned_state = pinned_state
        self.session_snap = session_snap
        self.unserved_snap = unserved_snap
        self.use_main_store = use_main_store
        self._fallback_factory = fallback_factory
        self._worker_idle = worker_idle
        self._fallback = None
        self._store = CalculationStore(snapshot.db, "main") if use_main_store else None
        self._spills_hydrated: set[str] = set()
        self.spilled_cells: dict[tuple, tuple] = {}
        self.batch = []
        self.session_batch = []
        self.spills = {}
        self.failed_spills = {}

    def _get_fallback(self):
        if self._fallback is None:
            self._fallback = self._fallback_factory()
        return self._fallback

    def reset_fallback(self):
        self._fallback = None

    def ensure_spills(self, sheet: str):
        if sheet in self._spills_hydrated:
            return
        self._spills_hydrated.add(sheet)
        if self.use_main_store and self.session_snap is not None:
            _, spilled_by_sheet = self.session_snap
            spilled = spilled_by_sheet.get(sheet)
            if spilled:
                self.spilled_cells.update(spilled)
        else:
            calc = self._get_fallback()
            calc.ensure_spills(sheet)
            if calc.spilled_cells:
                self.spilled_cells.update(calc.spilled_cells)

    def cell(self, sheet: str, row: int, col: int):
        if not self.use_main_store:
            calc = self._get_fallback()
            val = calc.cell(sheet, row, col)
            if calc.spilled_cells:
                self.spilled_cells.update(calc.spilled_cells)
            return val
        if self.snapshot.epoch != self.pinned_epoch:
            raise EngineError("STALE_STATE", "Workbook changed while reading snapshot", 409)
        self.ensure_spills(sheet)
        key = (sheet, row, col)
        raw = self.snapshot.raw(sheet, row, col)
        if raw is None:
            spilled = self.spilled_cells.get(key)
            if spilled is not None:
                val = spilled[1]
                if isinstance(val, FormulaError):
                    raise without_frames(val)
                return val
            return None
        item = typed(raw)
        if item["kind"] in ("blank", "null"):
            spilled = self.spilled_cells.get(key)
            if spilled is not None:
                val = spilled[1]
                if isinstance(val, FormulaError):
                    raise without_frames(val)
                return val
            return None
        if item["kind"] == "unmaintained":
            raise FormulaError("#REF!", UNMAINTAINED_MESSAGE)
        if item["kind"] not in EVALUATED:
            return item["value"]
        if key not in self.unserved_snap:
            found, value = self._store.result(key)
            if not found and self.session_snap is not None:
                session_results, _ = self.session_snap
                if key in session_results:
                    found, value = True, without_frames(session_results[key])
            if found:
                if isinstance(value, FormulaError):
                    raise value
                return value
        if self._worker_idle:
            calc = self._get_fallback()
            calc.ensure_spills(sheet)
            val = calc.cell(sheet, row, col)
            if calc.spilled_cells:
                self.spilled_cells.update(calc.spilled_cells)
            return val
        raise EngineError("CALCULATION_PENDING", "Calculation is still in progress; retry or wait for calculation", 409)


def _wait_off_lock(
    book,
    scope,
    *,
    deadline: float,
    expected_state: str | None = None,
    cancel_event=None,
    stale_message: str | None = None,
    pending_message: str | None = None,
):
    """Prioritize ``scope`` and wait off-lock until resolved, idle, moved, cancelled, or expired."""
    _check_cancel(cancel_event)
    if book.worker is None:
        return
    with _consumer_lock(book, cancel_event):
        book.refresh(deadline=max(deadline, time.monotonic() + 2))
        if expected_state is not None and book.state() != expected_state:
            raise EngineError("STALE_STATE", stale_message or "Workbook changed; refresh and try again", 409)
        rects = scope(book) if callable(scope) else scope
        if scope_resolved_locked(book, rects):
            return
        if time.monotonic() >= deadline:
            _raise_pending(book, pending_message)
        prioritize_scope_locked(book, rects)

    stale_moved = False

    def _is_ready():
        nonlocal stale_moved
        with _consumer_lock(book, cancel_event):
            book.refresh(deadline=max(deadline, time.monotonic() + 2))
            if expected_state is not None and book.state() != expected_state:
                stale_moved = True
                return True
            cur_rects = scope(book) if callable(scope) else scope
            if scope_resolved_locked(book, cur_rects):
                return True
            return book.worker.is_idle_for((book.state(), book.version))

    book.worker.wait_until(_is_ready, deadline, cancel_event=cancel_event)
    _check_cancel(cancel_event)
    if stale_moved:
        raise EngineError("STALE_STATE", stale_message or "Workbook changed; refresh and try again", 409)


@contextmanager
def wait_and_pin(
    book,
    scope=None,
    *,
    deadline: float,
    expected_state: str | None = None,
    cancel_event=None,
    stale_message: str | None = None,
    pending_message: str | None = None,
):
    """Wait off-lock for ``scope`` to resolve, pin a consistent ``BEGIN`` snapshot, verify inside it,
    and retry within ``deadline`` if a competing edit landed between wait and pin."""
    while True:
        _wait_off_lock(
            book,
            scope,
            deadline=deadline,
            expected_state=expected_state,
            cancel_event=cancel_event,
            stale_message=stale_message,
            pending_message=pending_message,
        )
        hook = getattr(book, "_before_pin_hook", None)
        if hook is not None:
            hook()
        _check_cancel(cancel_event)

        retry = False
        with _consumer_lock(book, cancel_event):
            book.refresh(deadline=max(deadline, time.monotonic() + 2))
            if expected_state is not None and book.state() != expected_state:
                raise EngineError("STALE_STATE", stale_message or "Workbook changed; refresh and try again", 409)
            book.db.execute("BEGIN")
            ok = False
            try:
                book.refresh(deadline=max(deadline, time.monotonic() + 2))
                if expected_state is not None and book.state() != expected_state:
                    raise EngineError("STALE_STATE", stale_message or "Workbook changed; refresh and try again", 409)
                rects = scope(book) if callable(scope) else scope
                if book.worker is not None:
                    resolved = scope_resolved_locked(book, rects)
                    worker_idle = (
                        not book.distrusted
                        and book.worker.is_idle_for((book.state(), book.version))
                    )
                    if not resolved and not worker_idle:
                        if time.monotonic() >= deadline:
                            _raise_pending(book, pending_message)
                        retry = True
                if not retry:
                    reader = StoredValueReader(book, deadline=deadline, fallback_seconds=2.0)
                    yield reader
                    ok = True
                    return
            finally:
                book.db.execute("ROLLBACK")
                if ok:
                    book.flush_results()
                else:
                    book._calculators.clear()
        if not retry:
            return


def _remove_copy(path):
    """Delete a private copy and what SQLite may leave beside it. A read-only WAL connection leaves -wal and -shm."""
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(path) + suffix).unlink(missing_ok=True)


def _pin_locked(book, scope, *, deadline, expected_state, stale_message, pending_message):
    """Look at the workbook, which the caller has locked.

    Return ``(session_snap, unserved_snap, use_main_store, state, worker_idle)``, or None while ``scope`` is still calculated."""
    book.refresh(deadline=max(deadline, time.monotonic() + 2))
    state = book.state()
    if expected_state is not None and state != expected_state:
        raise EngineError("STALE_STATE", stale_message or "Workbook changed; refresh and try again", 409)
    rects = scope(book) if callable(scope) else scope
    worker_idle = False
    if book.worker is not None:
        resolved = scope_resolved_locked(book, rects)
        worker_idle = (
            not book.distrusted
            and book.worker.is_idle_for((state, book.version))
        )
        if not resolved and not worker_idle:
            if time.monotonic() >= deadline:
                _raise_pending(book, pending_message)
            return None
    use_main_store = (
        book.worker is not None
        and book.store is not None
        and book.store.schema == "main"
        and not book.distrusted
    )
    session_snap = book.session.snapshot_for_consumer() if use_main_store else None
    unserved_snap = frozenset(book.unserved) if use_main_store else frozenset()
    return session_snap, unserved_snap, use_main_store, state, worker_idle


def _copy_off_lock(book, pin, copy_to, copying, size, tries, deadline, cancel_event):
    """Pin the workbook in one short look under its lock, copy it without the lock, and open the copy.

    Others can edit the workbook meanwhile. Return ``(pinned, copy)``, or ``(None, None)`` while the results that it needs are still
    calculated. Raise Moved when anything was written to the file. This session stores no results during a copy, but others can."""
    opened = state = None

    def check():
        _check_cancel(cancel_event)
        if time.monotonic() > copying.deadline:
            raise EngineError("TIMEOUT", "The private copy took too long", 409)

    try:
        with closing(sqlite3.connect(book.path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=1)) as source:
            with _consumer_lock(book, cancel_event):
                # This also puts the file in order if a program died while it wrote.
                book.refresh(deadline=max(deadline, time.monotonic() + 2))
                # Before the look: whatever is read from here on belongs to the file as it is now.
                version = source.execute("PRAGMA data_version").fetchone()[0]
                pinned = pin()
                if pinned is None:
                    return None, None
                state = pinned[3]
                book.copied_states.append(state)
            source.execute("PRAGMA busy_timeout=0")
            with copying:
                try:
                    _remove_copy(copy_to)
                    _reserve_destination(Path(copy_to))
                    with closing(sqlite3.connect(copy_to)) as target:
                        copy_pages(source, target, version, check)
                    book.verify_file()
                    # Opening validates the copy and checks its integrity.
                    opened = Workbook(copy_to, readonly=True, cancel_event=cancel_event, store=False,
                                      opening_deadline=copying.deadline)
                    # Saves a lock and unlock for every row. It is not protection: the header read in
                    # _remember_marks drops the OS lock on macOS and Linux, and SQLite does not ask
                    # for it again. Only this connection opens the copy. Never set this on book.db.
                    opened.db.execute("PRAGMA locking_mode=EXCLUSIVE").fetchall()
                    opened._remember_marks()
                except EngineError as error:
                    if error.body["code"] != "TIMEOUT" or time.monotonic() <= copying.deadline:
                        raise
                    took = copying.took + time.monotonic() - copying.started
                    raise copy_timeout(size, took, tries) from error
        return pinned, opened
    except BaseException as error:
        if opened is not None:  # Windows cannot delete an open file.
            with suppress(Exception):  # Keep the first error.
                opened.close()
        _remove_copy(copy_to)
        if left_by_a_dead_writer(error) and not book.readonly:
            raise Moved from error
        raise
    finally:
        if state is not None:
            book.copied_states.remove(state)


@contextmanager
def wait_before_readonly_snapshot(
    book,
    scope=None,
    *,
    deadline: float,
    expected_state: str | None = None,
    cancel_event=None,
    stale_message: str | None = None,
    pending_message: str | None = None,
    copy_to=None,
):
    """Wait off-lock for ``scope`` before pinning a read-only ``Workbook`` snapshot (or native copy).

    Yields ``(snapshot, session_snap, unserved_snap, use_main_store, state, worker_idle)``. With ``copy_to`` the workbook is copied
    without its lock, and the copy has a time limit of its own, by the size of the file. ``deadline`` does not count that time;
    ``snapshot.copy_seconds`` says how long it was.
    """
    snapshot = None
    tries = 1
    if copy_to is not None:
        book.verify_file()
        size = stored_bytes(book.path)
        copying = Clock(copy_limit(size))
    while snapshot is None:
        waiting = dict(
            deadline=deadline if copy_to is None else deadline + copying.took,
            expected_state=expected_state,
            stale_message=stale_message,
            pending_message=pending_message,
        )
        _wait_off_lock(book, scope, cancel_event=cancel_event, **waiting)
        hook = getattr(book, "_before_pin_hook", None)
        if hook is not None:
            hook()
        _check_cancel(cancel_event)

        def pin():
            return _pin_locked(book, scope, **waiting)

        if copy_to is not None:
            try:
                pinned, snapshot = _copy_off_lock(book, pin, copy_to, copying, size, tries, waiting["deadline"], cancel_event)
            except Moved:  # Mostly the state is another one now, and the next look says so.
                tries += 1
                continue
            if snapshot is not None:
                snapshot.copy_seconds = copying.took
        else:
            with _consumer_lock(book, cancel_event):
                pinned = pin()
                if pinned is not None:
                    snapshot = Workbook(book.path, readonly=True, cancel_event=cancel_event, store=False)
                    snapshot._remember_marks()

    session_snap, unserved_snap, use_main_store, state, worker_idle = pinned
    try:
        yield snapshot, session_snap, unserved_snap, use_main_store, state, worker_idle
    finally:
        if snapshot is not None:
            snapshot.close()
