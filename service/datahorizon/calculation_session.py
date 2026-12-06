# SPDX-License-Identifier: GPL-3.0-only
"""Session-local derived calculation store for volatile, dynamic, spill, and overflow results.

Results kept here live strictly in memory for the current workbook session and are
never written to the workbook SQLite file, preserving reopen freshness and keeping
native format v9 unchanged.
"""

from collections import OrderedDict
import threading

from .calculation_index import DependentsIndex
from .formula import FormulaError
from .temporal import utc_clock

OVERFLOW_CACHE_LIMIT = 16_384

# Session result classifications:
# - "clock": directly invokes NOW()/TODAY() (and no non-clock volatile/dynamic/spill trait)
# - "volatile": invokes non-clock volatile (RAND, CELL, SHEET, etc.), dynamic precedents
#   (INDIRECT/OFFSET), 3D refs, unparseable syntax, or dynamic-array/spill output
# - "dependent": statically tracked formula whose precedent resolved from the session store
# - "overflow": statically tracked formula beyond STORED_FORMULA_LIMIT (kept in bounded LRU)
SESSION_KINDS = ("clock", "volatile", "dependent", "overflow")


def _values_equal(a, b) -> bool:
    """Exact spreadsheet value equality (distinguishing bool from int and FormulaError code/msg)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, FormulaError):
        return a.code == b.code and str(a) == str(b)
    return a == b


class SessionCalculationStore:
    """In-memory session overlay paired with a Workbook's persistent CalculationStore."""

    def __init__(self, clock_source=None):
        self._lock = threading.RLock()
        self._clock_source = utc_clock if clock_source is None else clock_source
        self.clock = self._clock_source()
        self.generation = 0

        # Primary session results: key -> value (for clock, volatile, dependent)
        self._results: dict[tuple, object] = {}
        self._kinds: dict[tuple, str] = {}
        self._precedents: dict[tuple, tuple] = {}
        self._index = DependentsIndex()

        # Clock-volatile cells awaiting re-evaluation after a clock advance:
        # key -> previous value (used to skip dependent invalidation when value is unchanged,
        # e.g. TODAY() across commits on the same UTC day).
        self._clock_recheck: dict[tuple, object] = {}

        # Dynamic-array spill geometry and materialized spill cells per sheet.
        # sheet_id -> {origin_key: SpillRect}
        self._spills_by_sheet: dict[str, dict[tuple, object]] = {}
        # sheet_id -> {(sheet_id, row, col): (origin_key, value)}
        self._spilled_by_sheet: dict[str, dict[tuple, tuple]] = {}
        # sheet_id -> {origin_key: (sheet, r1, c1, r2, c2)}
        self._failed_spills_by_sheet: dict[str, dict[tuple, tuple]] = {}

        # Bounded LRU for formulas past STORED_FORMULA_LIMIT.
        self._overflow: OrderedDict[tuple, object] = OrderedDict()

    # ------------------------------------------------------------------
    # Clock & lifecycle
    # ------------------------------------------------------------------

    def current_clock(self):
        with self._lock:
            return self.clock

    def advance_clock(self, *, force_all_clock: bool = False):
        """Sample the session UTC clock. Marks clock-volatile formulas for recheck without
        eagerly discarding their dependents until a value actually changes."""
        with self._lock:
            previous_clock = self.clock
            self.clock = self._clock_source()
            self._invalidate_non_clock_volatiles_locked()
            self._clear_spills_locked()
            self._overflow.clear()
            same_instant = (not force_all_clock) and (self.clock == previous_clock)
            if not same_instant:
                for key, kind in list(self._kinds.items()):
                    if kind == "clock":
                        prev = self._results.pop(key, None)
                        self._clock_recheck[key] = prev
            return self.clock

    def on_commit(self, changed_keys=(), *, structural: bool = False, spill_sheets=(), clock=None):
        """Update session state after a managed commit. Advances session UTC clock."""
        with self._lock:
            new_clock = self._clock_source() if clock is None else clock
            if structural:
                self.clock = new_clock
                self._clear_all_locked()
                return self.clock
            previous_clock = self.clock
            self.clock = new_clock
            # Non-clock volatiles, dynamic refs, 3D refs, unparseable, and overflow LRU
            # cannot be reliably tracked across commits; drop them and their dependents.
            self._invalidate_non_clock_volatiles_locked()
            self._overflow.clear()

            # Drop spills on sheets touched by commit (or all sheets if spill candidates changed).
            touched_sheets = {key[0] for key in changed_keys} | set(spill_sheets)
            if touched_sheets:
                for sheet_id in touched_sheets:
                    self._spills_by_sheet.pop(sheet_id, None)
                    self._spilled_by_sheet.pop(sheet_id, None)
                    self._failed_spills_by_sheet.pop(sheet_id, None)

            # Invalidate session entries whose precedents intersect changed cells,
            # plus the changed cells themselves.
            if changed_keys:
                rects = [(s, r, c, r, c) for s, r, c in changed_keys]
                affected = self._index.affected(rects)
                affected.update(changed_keys)
                for key in affected:
                    self._remove_key_locked(key)

            # Sampled clock: mark surviving clock-volatile cells for recheck.
            # Their dependents stay valid unless re-evaluation produces a different value.
            if self.clock != previous_clock:
                for key, kind in list(self._kinds.items()):
                    if kind == "clock" and key in self._results:
                        prev = self._results.pop(key)
                        self._clock_recheck[key] = prev
            return self.clock

    def reset(self, *, resample_clock: bool = False):
        """Clear all session results (e.g. external refresh, distrust, or structural change)."""
        with self._lock:
            if resample_clock:
                self.clock = self._clock_source()
            self._clear_all_locked()

    def _clear_spills_locked(self):
        self._spills_by_sheet.clear()
        self._spilled_by_sheet.clear()
        self._failed_spills_by_sheet.clear()

    def _clear_all_locked(self):
        self._results.clear()
        self._kinds.clear()
        self._precedents.clear()
        self._index = DependentsIndex()
        self._clock_recheck.clear()
        self._clear_spills_locked()
        self._overflow.clear()

    def invalidate_keys(self, keys) -> set[tuple]:
        """Invalidate session entries directly in ``keys`` or transitively depending on them."""
        if not keys:
            return set()
        with self._lock:
            rects = [(s, r, c, r, c) for s, r, c in keys]
            affected = self._index.affected(rects)
            affected.update(keys)
            removed = set()
            for key in affected:
                if key in self._results or key in self._clock_recheck or key in self._kinds:
                    removed.add(key)
                self._remove_key_locked(key)
                self._overflow.pop(key, None)
            return removed

    def _remove_key_locked(self, key):
        self._results.pop(key, None)
        self._kinds.pop(key, None)
        self._precedents.pop(key, None)
        self._clock_recheck.pop(key, None)
        self._index.unlink(key)

    def _invalidate_non_clock_volatiles_locked(self):
        seeds = [key for key, kind in self._kinds.items() if kind == "volatile"]
        if not seeds:
            return
        rects = [(s, r, c, r, c) for s, r, c in seeds]
        affected = self._index.affected(rects)
        affected.update(seeds)
        for key in affected:
            self._remove_key_locked(key)

    # ------------------------------------------------------------------
    # Publishing
    # ------------------------------------------------------------------

    def publish(self, entries, *, spills=None, spilled_cells=None, failed_spills=None) -> tuple[bool, set]:
        """Publish session entries and optional spill geometry.

        ``entries`` is an iterable of ``(key, value, rects, kind)``.
        Returns ``(changed_generation, invalidated_dependents)`` where
        ``invalidated_dependents`` is the set of session keys invalidated because a
        rechecked clock-volatile cell changed its value.
        """
        with self._lock:
            changed = False
            invalidated: set[tuple] = set()
            for key, value, rects, kind in entries:
                if kind == "overflow":
                    self._overflow[key] = value
                    self._overflow.move_to_end(key)
                    while len(self._overflow) > OVERFLOW_CACHE_LIMIT:
                        self._overflow.popitem(last=False)
                    changed = True
                    continue
                if kind == "clock" and key in self._clock_recheck:
                    prev = self._clock_recheck.pop(key)
                    if not _values_equal(prev, value):
                        deps = self._index.affected([(key[0], key[1], key[2], key[1], key[2])])
                        deps.discard(key)
                        for dep in deps:
                            self._remove_key_locked(dep)
                        invalidated.update(deps)
                else:
                    self._clock_recheck.pop(key, None)
                self._results[key] = value
                self._kinds[key] = kind
                self._precedents[key] = tuple(rects)
                self._index.link(key, rects)
                changed = True

            if spills:
                for origin, rect in spills.items():
                    self._spills_by_sheet.setdefault(origin[0], {})[origin] = rect
                changed = True
            if spilled_cells:
                for coord, entry in spilled_cells.items():
                    self._spilled_by_sheet.setdefault(coord[0], {})[coord] = entry
                changed = True
            if failed_spills:
                for origin, rect in failed_spills.items():
                    self._failed_spills_by_sheet.setdefault(origin[0], {})[origin] = rect
                changed = True

            if changed:
                self.generation += 1
            return changed, invalidated

    # ------------------------------------------------------------------
    # Reading & inspection
    # ------------------------------------------------------------------

    def pending_clock_keys(self) -> list[tuple]:
        with self._lock:
            return list(self._clock_recheck.keys())

    def has_pending_clock(self) -> bool:
        with self._lock:
            return bool(self._clock_recheck)

    def _blocked_by_clock_recheck_locked(self, key) -> bool:
        if not self._clock_recheck:
            return False
        if key in self._clock_recheck:
            return True
        # If any pending clock cell could reach key via session_index, treat key as pending
        # until that clock cell finishes rechecking.
        rects = [(s, r, c, r, c) for s, r, c in self._clock_recheck]
        return key in self._index.affected(rects)

    def result_with_kind(self, key) -> tuple[bool, object, str | None]:
        with self._lock:
            if self._blocked_by_clock_recheck_locked(key):
                return False, None, None
            if key in self._results:
                return True, self._results[key], self._kinds.get(key, "dependent")
            if key in self._overflow:
                self._overflow.move_to_end(key)
                return True, self._overflow[key], "overflow"
            return False, None, None

    def result(self, key) -> tuple[bool, object]:
        found, value, _ = self.result_with_kind(key)
        return found, value

    def results_in_with_kind(self, rectangle) -> dict:
        sheet_id, r1, c1, r2, c2 = rectangle
        with self._lock:
            blocked = set()
            if self._clock_recheck:
                rects = [(s, r, c, r, c) for s, r, c in self._clock_recheck]
                blocked = self._index.affected(rects) | set(self._clock_recheck)
            out = {}
            for key, value in self._results.items():
                if key[0] == sheet_id and r1 <= key[1] <= r2 and c1 <= key[2] <= c2 and key not in blocked:
                    out[key] = (value, self._kinds.get(key, "dependent"))
            for key, value in self._overflow.items():
                if key[0] == sheet_id and r1 <= key[1] <= r2 and c1 <= key[2] <= c2 and key not in out:
                    out[key] = (value, "overflow")
            return out

    def results_in(self, rectangle) -> dict:
        return {k: v for k, (v, _kind) in self.results_in_with_kind(rectangle).items()}

    def spilled_in(self, sheet_id: str, r1: int, c1: int, r2: int, c2: int, allowed_rows=None) -> dict:
        """Return {(sheet, r, c): (origin_key, value)} for spilled cells in rectangle."""
        with self._lock:
            sheet_map = self._spilled_by_sheet.get(sheet_id)
            if not sheet_map:
                return {}
            out = {}
            for coord, entry in sheet_map.items():
                _, row, col = coord
                if not (c1 <= col <= c2):
                    continue
                if allowed_rows is not None:
                    if row not in allowed_rows:
                        continue
                elif not (r1 <= row <= r2):
                    continue
                out[coord] = entry
            return out

    def resolved_keys(self) -> set[tuple]:
        with self._lock:
            blocked = set()
            if self._clock_recheck:
                rects = [(s, r, c, r, c) for s, r, c in self._clock_recheck]
                blocked = self._index.affected(rects) | set(self._clock_recheck)
            return (set(self._results) - blocked) | set(self._overflow)

    def snapshot_for_worker(self) -> tuple[dict, dict, object]:
        """Lightweight copy of resolved session results, clock-recheck keys, and clock for worker reads."""
        with self._lock:
            blocked = set()
            if self._clock_recheck:
                rects = [(s, r, c, r, c) for s, r, c in self._clock_recheck]
                blocked = self._index.affected(rects) | set(self._clock_recheck)
            results = {k: v for k, v in self._results.items() if k not in blocked}
            results.update(self._overflow)
            return results, dict(self._clock_recheck), self.clock

    def counts(self) -> tuple[int, int]:
        """Return (resolved_count, limit_error_count) across session + overflow entries."""
        with self._lock:
            blocked = set()
            if self._clock_recheck:
                rects = [(s, r, c, r, c) for s, r, c in self._clock_recheck]
                blocked = self._index.affected(rects) | set(self._clock_recheck)
            resolved = 0
            limits = 0
            for key, value in self._results.items():
                if key in blocked:
                    continue
                resolved += 1
                if isinstance(value, FormulaError) and value.code == "#LIMIT!":
                    limits += 1
            for key, value in self._overflow.items():
                if key in self._results and key not in blocked:
                    continue
                resolved += 1
                if isinstance(value, FormulaError) and value.code == "#LIMIT!":
                    limits += 1
            return resolved, limits

    def affected_by(self, dirty_keys) -> set[tuple]:
        """Return session keys affected by a set of uncommitted/edited keys."""
        if not dirty_keys:
            return set()
        with self._lock:
            rects = [(s, r, c, r, c) for s, r, c in dirty_keys]
            out = self._index.affected(rects)
            out.update(dirty_keys)
            # Non-clock volatile/dynamic/spill/overflow keys are conservatively affected by any edit.
            for key, kind in self._kinds.items():
                if kind == "volatile":
                    out.add(key)
            out.update(self._overflow.keys())
            return out
