# SPDX-License-Identifier: GPL-3.0-only
"""Session-local derived calculation store for volatile, dynamic, spill, and overflow results.

Results kept here live strictly in memory for the current workbook session and are
never written to the workbook SQLite file, preserving reopen freshness and keeping
native format v9 unchanged.
"""

from collections import OrderedDict
from dataclasses import replace
import threading

from .calculation_index import DependentsIndex
from .formula import FormulaError
from .formulas.arrays import ArrayValue
from .formulas.errors import without_frames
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


def _rows_equal(a, b) -> bool:
    """As a == b for the rows of two arrays, but errors are equal by value: a kept one is always a copy."""
    return a == b or len(a) == len(b) and all(
        len(left) == len(right) and all(
            x == y or isinstance(x, FormulaError) and _values_equal(x, y) for x, y in zip(left, right))
        for left, right in zip(a, b))


def _keeper():
    """without_frames for many values at once. Equal errors get the same copy: thousands may fill a large array.

    The caller must hold the values as long as it uses the function."""
    copies = {}

    def keep(value):
        if not isinstance(value, FormulaError):
            return value
        copy = copies.get(id(value))
        if copy is None:
            same = type(value), value.args, tuple(sorted(vars(value).items()))
            copy = copies.get(same)
            if copy is None:
                copy = copies[same] = without_frames(value)
            copies[id(value)] = copy
        return copy
    return keep


def _keep_entry(entry, keep):
    """(origin, value) of a spilled cell. Most are not errors and need no other tuple."""
    return (entry[0], keep(entry[1])) if isinstance(entry[1], FormulaError) else entry


def _spill_without_frames(rect, keep, copy_of=None):
    """A copy of a rectangle whose array contains errors."""
    array = ArrayValue([[keep(value) for value in row] for row in rect.array.rows])
    return replace(rect, array=array, errors=True, copy_of=copy_of)


def spill_to_read(rect):
    """A kept rectangle for a calculator, which may raise the errors in its array."""
    return _spill_without_frames(rect, _keeper(), copy_of=rect) if rect is not None and rect.errors else rect


class SessionCalculationStore:
    """In-memory session overlay paired with a Workbook's persistent CalculationStore.

    Results live until an edit or refresh, so errors go in and out as copies: neither the formula that raised one nor a
    reader that raises it again leaves its frames here. Only kept_spill_rect and snapshot_for_worker give the kept errors."""

    def __init__(self, clock_source=None):
        self._lock = threading.RLock()
        self._clock_source = utc_clock if clock_source is None else clock_source
        self.clock = self._clock_source()
        self.generation = 0

        # Primary session results: key -> value (for clock, volatile, dependent)
        self._results: dict[tuple, object] = {}
        self._results_by_sheet: dict[str, set[tuple]] = {}
        self._kinds: dict[tuple, str] = {}
        self._precedents: dict[tuple, tuple] = {}
        self._index = DependentsIndex()

        # Clock-volatile cells awaiting re-evaluation after a clock advance:
        # key -> previous value (used to skip dependent invalidation when value is unchanged,
        # e.g. TODAY() across commits on the same UTC day).
        self._clock_recheck: dict[tuple, object] = {}
        self._blocked_cache: frozenset[tuple] | None = None

        # Dynamic-array spill geometry and materialized spill cells per sheet.
        # sheet_id -> {origin_key: SpillRect}
        self._spills_by_sheet: dict[str, dict[tuple, object]] = {}
        # sheet_id -> {(sheet_id, row, col): (origin_key, value)}
        self._spilled_by_sheet: dict[str, dict[tuple, tuple]] = {}
        # Sheets whose spilled cells may contain errors. The cells of the others are handed out without looking at each.
        self._error_sheets: set[str] = set()
        # sheet_id -> {origin_key: (sheet, r1, c1, r2, c2)}
        self._failed_spills_by_sheet: dict[str, dict[tuple, tuple]] = {}

        # Bounded LRU for formulas past STORED_FORMULA_LIMIT.
        self._overflow: OrderedDict[tuple, object] = OrderedDict()
        self._overflow_by_sheet: dict[str, set[tuple]] = {}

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
            self._clear_overflow_locked()
            same_instant = (not force_all_clock) and (self.clock == previous_clock)
            if not same_instant:
                for key, kind in list(self._kinds.items()):
                    if kind == "clock" and key in self._results:
                        prev = self._results.pop(key)
                        self._untrack_result_sheet_locked(key)
                        self._clock_recheck[key] = prev
                        self._blocked_cache = None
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
            # Non-clock volatiles, dynamic refs, 3D refs, unparseable, spills, and overflow LRU
            # cannot be reliably tracked across commits (including cross-sheet spills); clear them.
            self._invalidate_non_clock_volatiles_locked()
            self._clear_spills_locked()
            self._clear_overflow_locked()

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
                        self._untrack_result_sheet_locked(key)
                        self._clock_recheck[key] = prev
                        self._blocked_cache = None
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
        self._error_sheets.clear()
        self._failed_spills_by_sheet.clear()

    def _clear_overflow_locked(self):
        self._overflow.clear()
        self._overflow_by_sheet.clear()

    def _untrack_result_sheet_locked(self, key):
        s = self._results_by_sheet.get(key[0])
        if s is not None:
            s.discard(key)
            if not s:
                self._results_by_sheet.pop(key[0], None)

    def _untrack_overflow_sheet_locked(self, key):
        s = self._overflow_by_sheet.get(key[0])
        if s is not None:
            s.discard(key)
            if not s:
                self._overflow_by_sheet.pop(key[0], None)

    def _prune_origin_spills_locked(self, origin):
        sheet_id = origin[0]
        spills = self._spills_by_sheet.get(sheet_id)
        if spills is not None:
            spills.pop(origin, None)
            if not spills:
                self._spills_by_sheet.pop(sheet_id, None)
        failed = self._failed_spills_by_sheet.get(sheet_id)
        if failed is not None:
            failed.pop(origin, None)
            if not failed:
                self._failed_spills_by_sheet.pop(sheet_id, None)
        spilled = self._spilled_by_sheet.get(sheet_id)
        if spilled is not None:
            stale = [coord for coord, (orig, _) in spilled.items() if orig == origin]
            for coord in stale:
                spilled.pop(coord, None)
            if not spilled:
                self._spilled_by_sheet.pop(sheet_id, None)
                self._error_sheets.discard(sheet_id)

    def _clear_all_locked(self):
        self._results.clear()
        self._results_by_sheet.clear()
        self._kinds.clear()
        self._precedents.clear()
        self._index = DependentsIndex()
        self._clock_recheck.clear()
        self._blocked_cache = None
        self._clear_spills_locked()
        self._clear_overflow_locked()
        self.generation += 1

    def invalidate_keys(self, keys) -> set[tuple]:
        """Invalidate session entries directly in ``keys`` or transitively depending on them."""
        if not keys:
            return set()
        rects = [(s, r, c, r, c) for s, r, c in keys]
        return self.invalidate_rects(rects, extra_keys=keys)

    def invalidate_rects(self, rects, *, extra_keys=(), exclude=()) -> set[tuple]:
        """Invalidate session entries whose precedents intersect ``rects`` or ``extra_keys``."""
        if not rects and not extra_keys:
            return set()
        excluded = set(exclude) if exclude else set()
        all_rects = list(rects)
        if extra_keys:
            all_rects.extend((s, r, c, r, c) for s, r, c in extra_keys)
        with self._lock:
            affected = self._index.affected(all_rects) if all_rects else set()
            for sheet_id, r1, c1, r2, c2 in rects:
                if r1 == r2 and c1 == c2:
                    affected.add((sheet_id, r1, c1))
                else:
                    # Also check any session keys physically inside the rectangle.
                    for key in list(self._results_by_sheet.get(sheet_id, ())):
                        if r1 <= key[1] <= r2 and c1 <= key[2] <= c2:
                            affected.add(key)
                    for key in list(self._overflow_by_sheet.get(sheet_id, ())):
                        if r1 <= key[1] <= r2 and c1 <= key[2] <= c2:
                            affected.add(key)
            affected.update(extra_keys)
            affected.difference_update(excluded)
            removed = set()
            for key in affected:
                if key in self._results or key in self._clock_recheck or key in self._kinds or key in self._overflow:
                    removed.add(key)
                self._remove_key_locked(key)
                if key in self._overflow:
                    self._overflow.pop(key, None)
                    self._untrack_overflow_sheet_locked(key)
            return removed

    def drop_clock_recheck(self, keys) -> set[tuple]:
        """Remove unresolvable clock-recheck keys (e.g. direct-SQLite invalid cell) and
        invalidate their dependents so the worker never spins."""
        if not keys:
            return set()
        with self._lock:
            removed = set()
            for key in keys:
                if key in self._clock_recheck:
                    self._clock_recheck.pop(key, None)
                    deps = self._index.affected([(key[0], key[1], key[2], key[1], key[2])])
                    deps.add(key)
                    for dep in deps:
                        self._remove_key_locked(dep)
                    removed.update(deps)
            if removed:
                self._blocked_cache = None
            return removed

    def _remove_key_locked(self, key):
        self._results.pop(key, None)
        self._untrack_result_sheet_locked(key)
        self._kinds.pop(key, None)
        self._precedents.pop(key, None)
        if key in self._clock_recheck:
            self._clock_recheck.pop(key, None)
        self._index.unlink(key)
        self._prune_origin_spills_locked(key)
        self._blocked_cache = None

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
        rechecked clock-volatile cell changed its value or classification, or because a
        spill overlapped existing session dependents.
        """
        with self._lock:
            changed = False
            invalidated: set[tuple] = set()
            entries = list(entries)
            published_keys = {key for key, *_ in entries}
            keep = _keeper()
            for key, value, rects, kind in entries:
                value = keep(value)
                if kind == "overflow":
                    # Never store overflow entries in the unbounded _results/_index maps.
                    if key in self._results or key in self._kinds or key in self._clock_recheck:
                        self._remove_key_locked(key)
                    self._overflow[key] = value
                    self._overflow.move_to_end(key)
                    self._overflow_by_sheet.setdefault(key[0], set()).add(key)
                    while len(self._overflow) > OVERFLOW_CACHE_LIMIT:
                        evicted_key, _ = self._overflow.popitem(last=False)
                        self._untrack_overflow_sheet_locked(evicted_key)
                    changed = True
                    continue

                if key in self._clock_recheck:
                    prev = self._clock_recheck.pop(key)
                    self._blocked_cache = None
                    if kind != "clock" or not _values_equal(prev, value):
                        deps = self._index.affected([(key[0], key[1], key[2], key[1], key[2])])
                        deps.discard(key)
                        for dep in deps:
                            self._remove_key_locked(dep)
                        invalidated.update(deps)

                # If this key previously spilled and is being republished, prune old spill cells first.
                self._prune_origin_spills_locked(key)
                if key in self._overflow:
                    self._overflow.pop(key, None)
                    self._untrack_overflow_sheet_locked(key)

                self._results[key] = value
                self._results_by_sheet.setdefault(key[0], set()).add(key)
                self._kinds[key] = kind
                self._precedents[key] = tuple(rects)
                self._index.link(key, rects)
                self._blocked_cache = None
                changed = True

            spill_origins = set()
            changed_spill_rects = []
            unchanged = set()
            if spills:
                for origin, rect in spills.items():
                    prev_rect = self._spills_by_sheet.get(origin[0], {}).get(origin)
                    same_rect = (
                        prev_rect is not None
                        and prev_rect.sheet == rect.sheet
                        and prev_rect.r1 == rect.r1
                        and prev_rect.c1 == rect.c1
                        and prev_rect.r2 == rect.r2
                        and prev_rect.c2 == rect.c2
                        and (rect.copy_of is prev_rect or _rows_equal(prev_rect.array.rows, rect.array.rows))
                    )
                    spill_origins.add(origin)
                    if same_rect:
                        unchanged.add(origin)
                    else:
                        self._prune_origin_spills_locked(origin)
                        if any(isinstance(value, FormulaError) for value in rect.array.iter_flat()):
                            rect = _spill_without_frames(rect, keep)
                        self._spills_by_sheet.setdefault(origin[0], {})[origin] = rect
                        changed_spill_rects.append((rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2))
                        changed = True
            if spilled_cells:
                for coord, entry in spilled_cells.items():
                    sheet_map = self._spilled_by_sheet.setdefault(coord[0], {})
                    kept = sheet_map.get(coord)
                    if kept is not None and kept[0] == entry[0] and entry[0] in unchanged:
                        continue  # As in the array that was compared above. An error here is another object.
                    if kept != entry and (kept is None or not _rows_equal((kept,), (entry,))):
                        sheet_map[coord] = _keep_entry(entry, keep)
                        if isinstance(entry[1], FormulaError):
                            self._error_sheets.add(coord[0])
                        changed = True
            if failed_spills:
                for origin, frect in failed_spills.items():
                    prev_frect = self._failed_spills_by_sheet.get(origin[0], {}).get(origin)
                    spill_origins.add(origin)
                    if prev_frect != frect:
                        self._prune_origin_spills_locked(origin)
                        self._failed_spills_by_sheet.setdefault(origin[0], {})[origin] = frect
                        changed_spill_rects.append(frect)
                        changed = True

            if changed_spill_rects:
                # Invalidate pre-existing session dependents whose precedents intersect new/changed spills,
                # never dropping entries just computed against these spills in this same publish batch.
                overlap_deps = self._index.affected(changed_spill_rects) - spill_origins - published_keys
                for dep in overlap_deps:
                    self._remove_key_locked(dep)
                invalidated.update(overlap_deps)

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

    def _blocked_set_locked(self) -> frozenset[tuple]:
        if not self._clock_recheck:
            return frozenset()
        if self._blocked_cache is None:
            rects = [(s, r, c, r, c) for s, r, c in self._clock_recheck]
            self._blocked_cache = frozenset(self._index.affected(rects) | set(self._clock_recheck))
        return self._blocked_cache

    def kept_spill_rect(self, origin):
        """The rectangle itself, to see whether it was replaced. Its errors must not be raised."""
        with self._lock:
            sheet_map = self._spills_by_sheet.get(origin[0])
            return None if sheet_map is None else sheet_map.get(origin)

    def spill_rect(self, origin):
        return spill_to_read(self.kept_spill_rect(origin))

    def failed_spill_rect(self, origin):
        with self._lock:
            sheet_map = self._failed_spills_by_sheet.get(origin[0])
            return None if sheet_map is None else sheet_map.get(origin)

    def affected_rects(self, rects) -> set[tuple]:
        if not rects:
            return set()
        with self._lock:
            return self._index.affected(rects)

    def result_with_kind(self, key) -> tuple[bool, object, str | None]:
        with self._lock:
            if key in self._blocked_set_locked():
                return False, None, None
            if key in self._results:
                return True, without_frames(self._results[key]), self._kinds.get(key, "dependent")
            if key in self._overflow:
                self._overflow.move_to_end(key)
                return True, without_frames(self._overflow[key]), "overflow"
            return False, None, None

    def result(self, key) -> tuple[bool, object]:
        found, value, _ = self.result_with_kind(key)
        return found, value

    def results_in_with_kind(self, rectangle) -> dict:
        sheet_id, r1, c1, r2, c2 = rectangle
        with self._lock:
            blocked = self._blocked_set_locked()
            out = {}
            for key in self._results_by_sheet.get(sheet_id, ()):
                if r1 <= key[1] <= r2 and c1 <= key[2] <= c2 and key not in blocked:
                    out[key] = (without_frames(self._results[key]), self._kinds.get(key, "dependent"))
            for key in self._overflow_by_sheet.get(sheet_id, ()):
                if r1 <= key[1] <= r2 and c1 <= key[2] <= c2 and key not in out:
                    out[key] = (without_frames(self._overflow[key]), "overflow")
            return out

    def results_in(self, rectangle) -> dict:
        return {k: v for k, (v, _kind) in self.results_in_with_kind(rectangle).items()}

    def spilled_in(self, sheet_id: str, r1: int, c1: int, r2: int, c2: int, allowed_rows=None) -> dict:
        """Return {(sheet, r, c): (origin_key, value)} for spilled cells in rectangle."""
        with self._lock:
            sheet_map = self._spilled_by_sheet.get(sheet_id)
            if not sheet_map:
                return {}
            # A viewport may cover one child of a 65,536-cell spill. Probe
            # the smaller set, including noncontiguous projected rows.
            rows = range(r1, r2 + 1) if allowed_rows is None else allowed_rows
            keep = _keeper() if sheet_id in self._error_sheets else None
            if len(rows) * (c2 - c1 + 1) < len(sheet_map):
                out = {}
                for row in rows:
                    for col in range(c1, c2 + 1):
                        coord = (sheet_id, row, col)
                        entry = sheet_map.get(coord)
                        if entry is not None:
                            out[coord] = entry if keep is None else _keep_entry(entry, keep)
                return out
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
                out[coord] = entry if keep is None else _keep_entry(entry, keep)
            return out

    def snapshot_for_worker(self) -> tuple[dict, dict, dict, object, dict, dict]:
        """Atomic copy of resolved session results, kinds, clock-recheck keys, clock, and spills."""
        with self._lock:
            blocked = self._blocked_set_locked()
            results = {}
            kinds = {}
            for key, value in self._results.items():
                if key not in blocked:
                    results[key] = value
                    kinds[key] = self._kinds.get(key, "dependent")
            for key, value in self._overflow.items():
                if key not in results:
                    results[key] = value
                    kinds[key] = "overflow"
            spills = {}
            for sheet_map in self._spills_by_sheet.values():
                spills.update(sheet_map)
            failed_spills = {}
            for sheet_map in self._failed_spills_by_sheet.values():
                failed_spills.update(sheet_map)
            return results, kinds, dict(self._clock_recheck), self.clock, spills, failed_spills

    def snapshot_for_consumer(self) -> tuple[dict, dict]:
        """Atomic copy of (resolved_results, {sheet_id: spilled_cells_map}) for read-only snapshot jobs."""
        with self._lock:
            blocked = self._blocked_set_locked()
            keep = _keeper()
            results = {key: keep(value) if isinstance(value, FormulaError) else value
                       for key, value in self._results.items() if key not in blocked}
            for key, value in self._overflow.items():
                if key not in results:
                    results[key] = keep(value)
            spilled_by_sheet = {sid: {coord: _keep_entry(entry, keep) for coord, entry in cells.items()}
                                if sid in self._error_sheets else dict(cells)
                                for sid, cells in self._spilled_by_sheet.items()}
            return results, spilled_by_sheet

    def counts(self) -> tuple[int, int]:
        """Return (resolved_count, limit_error_count) across session + overflow entries."""
        with self._lock:
            blocked = self._blocked_set_locked()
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
            for key, kind in self._kinds.items():
                if kind == "volatile":
                    out.add(key)
            out.update(self._overflow.keys())
            return out
