# SPDX-License-Identifier: GPL-3.0-only
"""Bounded iterative/recursive spreadsheet formula evaluator."""

import math
import random
import sys
import time
from typing import Any

from ..temporal import Temporal, temporal_arithmetic, temporal_key, utc_clock
from .arrays import ArrayValue, broadcast_map, broadcast_shapes, to_array, value_to_array
from .coercion import MAX_TEXT_BYTES, MAX_TEXT_CHARACTERS, bounded_text, numeric, scalar_text
from .errors import CELL_ERRORS, FormulaError, UNMAINTAINED_MESSAGE
from .lambda_env import OMITTED, EtaFunctionValue, LambdaValue, invoke_callable, value_to_ast
from .parser import Parser
from .refs import (
    MAX_COLS,
    MAX_ROWS,
    ReferenceValue,
    _fold,
    parse_ref_endpoint,
    split_ref,
    split_sheet_prefix,
    translate,
)
from .registry import SUPPORTED_FUNCTIONS, get_function
from .spill import ArrayBounds, SpillRect, compute_spill, resolve_spill_ref


class Pending(Exception):
    """Raised when evaluating a formula cell where it is read would nest too deep: IN_PLACE_DEPTH cells, or as far as
    Python's recursion limit allows. Every evaluation between that read and Calculator.follow unwinds, keeping
    nothing and adding its cell to keys, so keys lists the cell refused and then each cell that was waiting for the
    one before. follow evaluates them in that order from a shallow stack."""

    @property
    def keys(self):
        return self.args[0]


class Unread:
    """What Calculator.aligned gives for a cell it has not read: a stored cell, undecoded, or without scan any
    coordinate (stored is then None). Calculator.taken reads it. A coordinate with no stored cell is None instead, so
    a stored blank is told apart from a gap."""

    __slots__ = ("key", "stored")

    def __init__(self, key, stored=None):
        self.key, self.stored = key, stored


class _SpilledCell:
    """Transient spilled cell entry yielded by aligned() so taken() charges and error-handles lazily."""

    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


FORMULA_CELL_LIMIT = 4_194_304  # stored cells (and text-size units) one evaluation of one formula may read
SCAN_ROWS = 1024  # rows per scan statement: the deadline is checked between them, and all 1,048,576 rows take 1,024
IN_PLACE_DEPTH = 128  # formula cells nested in one recursion, the outermost included: what the evaluator before stage 2 allowed


def _cell_limit() -> int:
    facade = sys.modules.get("datahorizon.formula")
    if facade is not None and getattr(facade, "FORMULA_CELL_LIMIT", FORMULA_CELL_LIMIT) != FORMULA_CELL_LIMIT:
        return facade.FORMULA_CELL_LIMIT
    return FORMULA_CELL_LIMIT


def _default_clock():
    facade = sys.modules.get("datahorizon.formula")
    if facade is not None and hasattr(facade, "utc_clock"):
        return facade.utc_clock()
    return utc_clock()


class RangeValue(list):
    """What a range evaluates to outside a range-aware function: no values, only its rectangle (a range_geometry
    tuple). Every scalar consumer sees a list and raises #VALUE!; SUM and argument_values fold the rectangle."""

    def __init__(self, scope):
        super().__init__()
        self.scope = scope


_NOT_FOUND = object()
MAX_NAME_DEPTH = 64


class Calculator:
    def __init__(
        self,
        read,
        resolve_sheet,
        seconds=0.25,
        *,
        clock=None,
        scan=None,
        decode=None,
        sheet_order=None,
        rng=None,
        prepare_spills=None,
        fixed_arrays=(),
        is_row_hidden=None,
        resolve_name=None,
        resolve_table=None,
    ):
        # scan(sheet, r1, c1, r2, c2) yields (row, col, stored) for the stored cells of a rectangle in row, then column
        # order; without it a range is read one coordinate at a time. decode(stored) gives the item as read gives it,
        # and is called only when a cell is read, so a cell a function never reads is never validated; without decode
        # scan yields such items itself.
        self.read, self.resolve_sheet, self.scan = read, resolve_sheet, scan
        self.decode = decode or (lambda stored: stored)
        self.clock = _default_clock() if clock is None else clock
        self.sheet_order = sheet_order
        self.is_row_hidden = is_row_hidden
        self.resolve_name = resolve_name
        self.resolve_table = resolve_table
        self._rng = rng
        self._prepare_spills = prepare_spills
        self._spills_prepared_sheets: set[str] = set()
        self.current_cell: tuple[str, int, int] | None = None
        self._array_anchor: tuple[str, int, int] | None = None
        # Only accept reservations from a validated catalog, never formula text.
        self.fixed_arrays: dict[tuple, ArrayBounds] = {area.anchor: area for area in fixed_arrays}
        # active holds every cell being evaluated: those of the current recursion, and those in following, the
        # explicit stack (outermost first) of cells whose evaluation unwound because something beneath them nested
        # too deep. nesting counts the cells of the current recursion beneath following[-1]. waiting keeps the stored
        # input and parsed tree of each formula in following, so that it is read, charged and parsed once.
        self.cache, self.active = {}, set()
        self.following, self.waiting, self.nesting = [], {}, 0
        self.deadline, self.count = time.monotonic() + seconds, 0
        self.bytes = 0
        self.env_stack: list[dict[str, Any]] = []
        self.lambda_depth = 0
        self._active_names: set[str] = set()
        self._name_depth = 0
        # The tree of the formula that read just returned, when read had to parse it (CollectingCalculator._input).
        self.trees: dict[tuple, tuple] = {}
        self.spills: dict[tuple, SpillRect] = {}
        self.spilled_cells: dict[tuple, tuple[tuple, Any]] = {}
        self.failed_spills: dict[tuple, tuple[str, int, int, int, int]] = {}

    @property
    def rng(self):
        """The random generator, created at its first use: seeding one costs more than most formulas."""
        if self._rng is None:
            self._rng = random.Random()
        return self._rng

    def ensure_spills(self, sheet: str) -> None:
        """Prepare deterministic spills for ``sheet`` once per calculator before reading it."""
        if self._prepare_spills is not None and sheet not in self._spills_prepared_sheets:
            self._prepare_spills(self, sheet)

    def dynamic_spill(self, key):
        """Fixed results participate in range reads but never expand an A1# reference."""
        return None if key in self.fixed_arrays else self.spills.get(key)

    def prepare_fixed_in(self, scope):
        """Materialize intersecting children even when a sparse scan misses the anchor."""
        for key, bounds in self.fixed_arrays.items():
            if key in self.spills or not bounds.intersects(*scope):
                continue
            if min(scope[3], bounds.r2) == bounds.r1 and min(scope[4], bounds.c2) == bounds.c1:
                continue  # Only the stored anchor, handled by the ordinary scan.
            result = self.result(key)
            if key not in self.spills:
                if isinstance(result, FormulaError):
                    raise result
                raise FormulaError("#REF!", "Missing fixed array result")

    def _record_spill(self, key: tuple, rect: SpillRect) -> None:
        self.spills[key] = rect
        sheet = rect.sheet
        for r_idx, row_vals in enumerate(rect.array.rows):
            r = rect.r1 + r_idx
            for c_idx, val in enumerate(row_vals):
                c = rect.c1 + c_idx
                if r == rect.r1 and c == rect.c1:
                    continue
                cell_key = (sheet, r, c)
                self.spilled_cells[cell_key] = (key, val)
                if self.cache.get(cell_key) is None:
                    self.cache.pop(cell_key, None)

    def _spilled_in_rect(self, target: str, r1: int, c1: int, r2: int, c2: int) -> list[tuple[int, int, Any]]:
        entries: list[tuple[int, int, Any]] = []
        for rect in self.spills.values():
            if not rect.intersects(target, r1, c1, r2, c2):
                continue
            lo_r, hi_r = max(r1, rect.r1), min(r2, rect.r2)
            lo_c, hi_c = max(c1, rect.c1), min(c2, rect.c2)
            for r in range(lo_r, hi_r + 1):
                for c in range(lo_c, hi_c + 1):
                    if r == rect.r1 and c == rect.c1:
                        continue
                    entries.append((r, c, rect.value_at(r, c)))
        entries.sort(key=lambda item: (item[0], item[1]))
        return entries

    def check(self):
        """Raise #LIMIT! past the deadline or when the formula being evaluated has read too many cells; callers that
        do work charge it to self.count first (cell reads, text_work); other calls only watch the deadline."""
        if time.monotonic() > self.deadline:
            raise FormulaError("#LIMIT!", "Calculation budget exceeded", storable=False, timeout=True)
        limit = _cell_limit()
        if self.count > limit:
            raise FormulaError("#LIMIT!", f"Formula reads more than {limit:,} cells")

    def charge(self, cells):
        """Count cells read by the formula being evaluated, enforcing its limit here as well as in check: a caller may
        replace check (chart jobs do)."""
        self.count += cells
        limit = _cell_limit()
        if self.count > limit:
            raise FormulaError("#LIMIT!", f"Formula reads more than {limit:,} cells")

    def cell(self, sheet, row, col):
        if not self.following:
            self.count = 0  # a read from outside starts afresh: the count belongs to one evaluation of one formula
        self.ensure_spills(sheet)
        self.charge(1)
        self.check()
        result = self.result((sheet, row, col))
        if isinstance(result, FormulaError):
            raise result
        return result

    def result(self, key):
        """key's value or its FormulaError, uncounted. A cell with neither is evaluated here, in place, when and only
        when it is read: marked active, evaluated, remembered, unmarked. A cell that is active is being evaluated
        further out, so the read is a cycle. The reader's count is not charged what key reads."""
        if key in self.active:
            return FormulaError("#CYCLE!", "Circular reference")
        if key not in self.cache:
            if not self.following:
                self.follow(key)
                return self.cache[key]
            count = self.count
            self.active.add(key)
            self.nesting += 1
            try:
                self.remember(key, self._evaluate_cell(key))
                self.active.discard(key)
            except Pending as need:  # raised here for key, or beneath it: key waits on the stack, still active
                # Safe however little stack is left: a deeper frame existed a moment ago (the one that raised), and
                # appending to a list enters no Python frame.
                need.keys.append(key)
                raise
            except RecursionError:
                # Python's stack ran out beneath this cell before IN_PLACE_DEPTH did: the same signal as Pending.
                # It may have run out inside remember, after the result was put in cache and before a subclass
                # finished recording it (IndexedCalculator.save): the half-kept result is dropped, and follow
                # evaluates and remembers the cell again from a shallow stack.
                self.cache.pop(key, None)
                raise Pending([key]) from None
            finally:
                self.nesting -= 1
                self.count = count
        return self.cache[key]

    def follow(self, key):
        """Evaluate key for a read from outside. Its precedents are evaluated in place (result). When one of them
        nests too deep, the evaluations between here and there unwind as Pending and their cells are pushed on
        following, the cell that was refused last; each is then evaluated from here, innermost first, with the whole
        depth beneath it again. A cell is pushed at most once and stays active until it completes, so a read of it
        from above is a cycle, as it was while it was being evaluated in place."""
        following = self.following
        following.append(key)
        self.active.add(key)
        try:
            while following:
                top = following[-1]
                try:
                    result = self._evaluate_cell(top)
                except Pending as need:
                    following.extend(reversed(need.keys))
                    continue
                except RecursionError:  # not from a precedent (result turns that into Pending): top's own expression
                    result = FormulaError("#LIMIT!", "Calculation nesting limit exceeded")
                following.pop()
                self.active.remove(top)
                self.remember(top, result)
        finally:
            self.active.clear()
            following.clear()
            self.waiting.clear()

    def remember(self, key, result):
        """Keep a cell's completed value or FormulaError; every cell whose evaluation completes passes here, once."""
        self.cache[key] = result

    def _evaluate_cell(self, key):
        """The cell's value, or its FormulaError (returned, not raised). A formula nested IN_PLACE_DEPTH cells deep
        raises Pending instead of being evaluated; whatever interrupts a formula leaves its input and tree in waiting."""
        sheet, row, col = key
        held = self.waiting.pop(key, None)
        prev_cell = self.current_cell
        self.current_cell = key
        try:
            if held:
                item, tree = held
            else:
                item = self.read(sheet, row, col)
                tree = self.trees.pop(key, None)
                if item:
                    self.bytes += len(item["source"].encode())
                    if self.bytes > 8 * 1024 * 1024:
                        raise FormulaError("#LIMIT!", "Calculation input cache exceeds 8 MiB", storable=False)
            if item is None or item["kind"] in ("blank", "null"):
                if self.fixed_arrays and key not in self.spilled_cells:
                    self.prepare_fixed_in((sheet, row, col, row, col))
                spilled = self.spilled_cells.get(key)
                if spilled is not None:
                    _, val = spilled
                    if isinstance(val, FormulaError):
                        raise val
                    if isinstance(val, str):
                        val = bounded_text(val)
                    result = val
                else:
                    result = None
            elif item["kind"] == "unmaintained":
                raise FormulaError("#REF!", UNMAINTAINED_MESSAGE)
            elif item["kind"] == "error":
                raise FormulaError(item["source"].upper())
            elif item["kind"] == "formula":
                try:
                    if self.nesting >= IN_PLACE_DEPTH:
                        raise Pending([])  # result adds key
                    if tree is None:
                        tree = Parser(item["source"][1:]).parse()
                    self.count = 0  # the count is per evaluation of a formula: one evaluated again starts from nothing
                    fixed = self.fixed_arrays.get(key)
                    if fixed is not None:
                        result = self.evaluate_fixed_array(tree, key, *fixed.shape)
                    else:
                        result = self.evaluate(tree, sheet)
                    if (
                        isinstance(result, ReferenceValue)
                        and not result.is_single_cell
                        and len(result.areas) == 1
                        and (
                            (tree[0] == "call" and not (tree[1] == "INDEX" and len(tree[2]) == 2))
                            or tree[0] in ("name", "structured_ref", "call_expr")
                        )
                    ):
                        result = value_to_array(self, result)
                except (Pending, RecursionError):
                    self.waiting[key] = item, tree
                    raise
                if result is OMITTED:
                    result = 0
                elif isinstance(result, EtaFunctionValue):
                    raise FormulaError("#NAME?", f"Unknown name: {result.name}")
                elif isinstance(result, LambdaValue):
                    raise FormulaError("#CALC!", "Lambda value cannot be a cell result")
                elif isinstance(result, ArrayValue):
                    if not result.is_scalar:
                        try:
                            rect = compute_spill(self, sheet, row, col, result)
                        except FormulaError as err:
                            if err.code == "#SPILL!":
                                self.failed_spills[key] = (
                                    sheet,
                                    row,
                                    col,
                                    min(MAX_ROWS, row + result.height - 1),
                                    min(MAX_COLS, col + result.width - 1),
                                )
                            raise
                        self._record_spill(key, rect)
                    scalar = result.rows[0][0]
                    if isinstance(scalar, FormulaError):
                        raise scalar
                    if isinstance(scalar, str):
                        scalar = bounded_text(scalar)
                    result = 0 if scalar is None else scalar
                else:
                    result = self.deref_scalar(result)
                    if isinstance(result, list):
                        raise FormulaError("#VALUE!", "Range cannot be a scalar result")
            else:
                result = item["value"]
            if isinstance(result, (int, float)) and not math.isfinite(result):
                raise FormulaError("#NUM!", "Non-finite result")
            return result
        except OverflowError:
            return FormulaError("#NUM!", "Numeric overflow")
        except FormulaError as error:
            return error
        finally:
            self.current_cell = prev_cell

    def deref_scalar(self, value, *, preserve_blank=False):
        """Automatically dereference a single-cell ReferenceValue to its cell value."""
        if isinstance(value, EtaFunctionValue):
            raise FormulaError("#NAME?", f"Unknown name: {value.name}")
        if isinstance(value, LambdaValue):
            raise FormulaError("#CALC!", "Lambda value cannot be used as a scalar")
        if isinstance(value, ReferenceValue):
            if value.is_single_cell:
                target, r, c, _, _ = value.areas[0]
                cell_val = self.cell(target, r, c)
                if isinstance(cell_val, str):
                    cell_val = bounded_text(cell_val)
                if cell_val is None and not preserve_blank:
                    return 0
                return cell_val
            raise FormulaError("#VALUE!", "Range cannot be a scalar result")
        return value

    def reference(self, ref, sheet):
        name, row, col = split_ref(ref)
        return self.resolve_sheet(name) if name is not None else sheet, row, col

    def resolve_3d_sheets(self, first_name: str, last_name: str) -> tuple[str, ...]:
        """Resolve a 3D sheet span (first_name:last_name) to an ordered tuple of sheet IDs."""
        if self.sheet_order is None:
            if _fold(first_name) == _fold(last_name):
                return (self.resolve_sheet(first_name),)
            raise FormulaError("#REF!", "3D references require workbook sheet order")
        order = self.sheet_order()
        f_fold, l_fold = _fold(first_name), _fold(last_name)
        idx1 = idx2 = None
        for idx, (sid, sname) in enumerate(order):
            if idx1 is None and (sid == first_name or _fold(sname) == f_fold):
                idx1 = idx
            if idx2 is None and (sid == last_name or _fold(sname) == l_fold):
                idx2 = idx
        if idx1 is None or idx2 is None:
            raise FormulaError("#REF!", "Referenced sheet does not exist")
        lo, hi = sorted((idx1, idx2))
        return tuple(order[i][0] for i in range(lo, hi + 1))

    def resolve_areas(self, node, sheet) -> tuple[tuple[str, int, int, int, int], ...]:
        """Resolve any reference expression (ref, range, union, intersect, 3D, or ReferenceValue call)
        to a tuple of (sheet_id, r1, c1, r2, c2) area tuples."""
        kind = node[0]
        if kind == "error":
            raise FormulaError(node[1])
        if kind == "structured_ref":
            return (self._resolve_structured_area(node[1], node[2], sheet),)
        if kind == "name":
            value = self.evaluate(node, sheet)
            if isinstance(value, ReferenceValue):
                return value.areas
            if isinstance(value, RangeValue):
                return (value.scope,)
            raise FormulaError("#VALUE!", "Expected a cell or rectangular range")
        if kind == "ref":
            s1, s2, rkind, row, col = parse_ref_endpoint(node[1])
            if rkind != "cell":
                raise FormulaError("#REF!", "Incomplete row or column reference")
            if s2 is not None:
                sids = self.resolve_3d_sheets(s1, s2)
                return tuple((sid, row, col, row, col) for sid in sids)
            target = self.resolve_sheet(s1) if s1 is not None else sheet
            return ((target, row, col, row, col),)
        if kind == "range":
            left, right = node[2], node[3]
            if left[0] == "ref" and right[0] == "ref":
                s1, s1_last, k1, r1, c1 = parse_ref_endpoint(left[1])
                s2, s2_last, k2, r2, c2 = parse_ref_endpoint(right[1])
                if k1 != k2:
                    raise FormulaError("#REF!", "Range endpoints must have matching reference kinds")
                if s1_last is not None:
                    if s2 is not None and (s2_last is None or _fold(s2) != _fold(s1) or _fold(s2_last) != _fold(s1_last)):
                        raise FormulaError("#REF!", "3D range endpoints span incompatible sheets")
                    sids = self.resolve_3d_sheets(s1, s1_last)
                else:
                    if s2_last is not None:
                        raise FormulaError("#REF!", "3D range endpoints span incompatible sheets")
                    t1 = self.resolve_sheet(s1) if s1 is not None else sheet
                    t2 = self.resolve_sheet(s2) if s2 is not None else t1
                    if t1 != t2:
                        raise FormulaError("#REF!", "3D ranges are unsupported")
                    sids = (t1,)
                if k1 == "cell":
                    ra, rb = sorted((r1, r2))
                    ca, cb = sorted((c1, c2))
                elif k1 == "column":
                    ra, rb = 1, MAX_ROWS
                    ca, cb = sorted((c1, c2))
                else:
                    ra, rb = sorted((r1, r2))
                    ca, cb = 1, MAX_COLS
                return tuple((sid, ra, ca, rb, cb) for sid in sids)
            # Dynamic `:` over ReferenceValue expressions (e.g. A1:INDEX(...))
            left_areas = self._endpoint_areas(left, sheet)
            right_areas = self._endpoint_areas(right, sheet)
            if len(left_areas) != 1 or len(right_areas) != 1:
                raise FormulaError("#REF!", "Range endpoints must be single-area references")
            ls, lr1, lc1, lr2, lc2 = left_areas[0]
            rs, rr1, rc1, rr2, rc2 = right_areas[0]
            if ls != rs:
                raise FormulaError("#REF!", "3D ranges are unsupported")
            return ((ls, min(lr1, rr1), min(lc1, rc1), max(lr2, rr2), max(lc2, rc2)),)
        if kind == "union":
            areas = []
            for item in node[2]:
                self.check()
                areas.extend(self.resolve_areas(item, sheet))
            return tuple(areas)
        if kind == "intersect":
            left_areas = self.resolve_areas(node[2], sheet)
            right_areas = self.resolve_areas(node[3], sheet)
            out = []
            for ls, lr1, lc1, lr2, lc2 in left_areas:
                for rs, rr1, rc1, rr2, rc2 in right_areas:
                    self.check()
                    if ls == rs:
                        ir1, ic1 = max(lr1, rr1), max(lc1, rc1)
                        ir2, ic2 = min(lr2, rr2), min(lc2, rc2)
                        if ir1 <= ir2 and ic1 <= ic2:
                            out.append((ls, ir1, ic1, ir2, ic2))
            if not out:
                raise FormulaError("#NULL!", "Ranges do not intersect")
            return tuple(out)
        if kind == "unary" and node[1] == "#":
            areas = self.resolve_areas(node[2], sheet)
            if len(areas) != 1:
                raise FormulaError("#REF!", "Spill reference requires a single cell")
            target, r1, c1, r2, c2 = areas[0]
            if r1 != r2 or c1 != c2:
                raise FormulaError("#REF!", "Spill reference requires a single cell")
            self.cell(target, r1, c1)
            rect = self.dynamic_spill((target, r1, c1))
            if rect is not None:
                return ((rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2),)
            return ((target, r1, c1, r1, c1),)
        # Dynamic reference-returning expression (e.g., INDEX, OFFSET, INDIRECT, CHOOSE)
        value = self.evaluate(node, sheet)
        if isinstance(value, ReferenceValue):
            return value.areas
        if isinstance(value, RangeValue):
            return (value.scope,)
        raise FormulaError("#VALUE!", "Expected a cell or rectangular range")

    def _endpoint_areas(self, node, sheet):
        if node[0] in ("ref", "range", "union", "intersect") or (node[0] == "unary" and node[1] == "#"):
            return self.resolve_areas(node, sheet)
        if node[0] == "error":
            raise FormulaError(node[1])
        value = self.evaluate(node, sheet)
        if isinstance(value, ReferenceValue):
            return value.areas
        if isinstance(value, RangeValue):
            return (value.scope,)
        raise FormulaError("#REF!", "Range endpoints must be cell references")

    def range_geometry(self, node, sheet):
        areas = self.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#REF!", "3D or multi-area ranges are unsupported here")
        return areas[0]

    def range_targets(self, node, sheet):
        target, r1, c1, r2, c2 = self.range_geometry(node, sheet)
        for row in range(r1, r2 + 1):
            for col in range(c1, c2 + 1):
                yield target, row, col

    def stored(self, scope, *, errors=False):
        """(row, col, value) for the stored cells of scope (a range_geometry tuple) in row, then column order; each
        counts one toward the formula's limit and none is added to cache. A formula cell's value is its result,
        evaluated in place if it has none when the caller reaches it. A cell error is raised, or with errors=True one
        in CELL_ERRORS is yielded as its FormulaError. Without scan every coordinate is read through cell()."""
        target, r1, c1, r2, c2 = scope
        self.ensure_spills(target)
        if self.fixed_arrays:
            self.prepare_fixed_in(scope)
        if self.scan is None:
            for row in range(r1, r2 + 1):
                for col in range(c1, c2 + 1):
                    try:
                        value = self.cell(target, row, col)
                    except FormulaError as error:
                        if not errors or error.code not in CELL_ERRORS:
                            raise
                        value = error
                    yield row, col, value
            return
        seen = 0
        spill_list = self._spilled_in_rect(target, r1, c1, r2, c2) if self.spills else None
        spill_count = len(self.spills)
        spill_idx = 0
        for row, col, stored in self.scanned(target, r1, c1, r2, c2):
            if spill_list is not None:
                while spill_idx < len(spill_list) and (spill_list[spill_idx][0], spill_list[spill_idx][1]) < (row, col):
                    sr, sc, sval = spill_list[spill_idx]
                    spill_idx += 1
                    seen += 1
                    if seen % 256 == 0:
                        self.check()
                    self.charge(1)
                    if isinstance(sval, FormulaError) and (not errors or sval.code not in CELL_ERRORS):
                        raise sval
                    yield sr, sc, sval
                if spill_idx < len(spill_list) and (spill_list[spill_idx][0], spill_list[spill_idx][1]) == (row, col):
                    spill_idx += 1
            seen += 1
            if seen % 256 == 0:
                self.check()
            self.charge(1)
            item = self.decode(stored)
            if item["kind"] == "formula":
                value = self.result((target, row, col))
                if len(self.spills) != spill_count:
                    spill_count = len(self.spills)
                    spill_list = [
                        entry
                        for entry in self._spilled_in_rect(target, r1, c1, r2, c2)
                        if (entry[0], entry[1]) > (row, col)
                    ]
                    spill_idx = 0
            elif item["kind"] == "unmaintained":
                value = FormulaError("#REF!", UNMAINTAINED_MESSAGE)
            elif item["kind"] == "error":
                value = FormulaError(item["source"].upper())
            elif item["kind"] in ("blank", "null") and (target, row, col) in self.spilled_cells:
                value = self.spilled_cells[(target, row, col)][1]
            else:
                value = item["value"]
            if isinstance(value, FormulaError) and (not errors or value.code not in CELL_ERRORS):
                raise value
            yield row, col, value
        if spill_list is not None:
            while spill_idx < len(spill_list):
                sr, sc, sval = spill_list[spill_idx]
                spill_idx += 1
                seen += 1
                if seen % 256 == 0:
                    self.check()
                self.charge(1)
                if isinstance(sval, FormulaError) and (not errors or sval.code not in CELL_ERRORS):
                    raise sval
                yield sr, sc, sval

    def scanned(self, target, r1, c1, r2, c2):
        """scan in bands of SCAN_ROWS rows, lazily, checking the deadline before each: SQLite visits every stored cell
        of a band's rows, including those outside the columns, within one statement."""
        for first in range(r1, r2 + 1, SCAN_ROWS):
            self.check()
            yield from self.scan(target, first, c1, min(first + SCAN_ROWS - 1, r2), c2)

    def aligned(self, scopes, *, bands=False):
        """For same-shaped scopes (range_geometry tuples), (index, values) in order, index the row-major position inside
        the shape and values one entry per scope, None where that scope has no stored cell. Only positions where some
        scope has a stored cell are yielded (without scan, every position). Nothing is read, decoded, evaluated,
        raised or counted here: a stored cell, or without scan any coordinate, is given as Unread, and a position is
        yielded before the scan moves past it. The caller passes each entry it reads to taken(), in the order a read
        of each cell in turn would have, so a cell it skips costs nothing and is never decoded or evaluated. The scopes
        are scanned together in bands of SCAN_ROWS rows, so a caller that stops leaves later bands unread; with
        bands=True, (end, None) follows each band, end the first index after it."""
        _, r1, c1, r2, c2 = scopes[0]
        for scope in scopes:
            self.ensure_spills(scope[0])
            if self.fixed_arrays:
                self.prepare_fixed_in(scope)
        height, width = r2 - r1 + 1, c2 - c1 + 1
        if self.scan is None:
            for index in range(height * width):
                row, col = divmod(index, width)
                yield index, [Unread((scope[0], scope[1] + row, scope[2] + col)) for scope in scopes]
            return
        seen = 0

        def band(scope, first, last):
            nonlocal seen
            target, top, left, _, right = scope
            band_top, band_bot = top + first, top + last
            spill_count = len(self.spills)
            spill_entries = self._spilled_in_rect(target, band_top, left, band_bot, right) if spill_count else None
            s_idx = 0
            last_coord = (0, 0)
            for row, col, stored in self.scan(target, band_top, left, band_bot, right):
                if len(self.spills) != spill_count:
                    spill_count = len(self.spills)
                    spill_entries = [
                        entry
                        for entry in self._spilled_in_rect(target, band_top, left, band_bot, right)
                        if (entry[0], entry[1]) > last_coord
                    ]
                    s_idx = 0
                if spill_entries is not None:
                    while s_idx < len(spill_entries) and (spill_entries[s_idx][0], spill_entries[s_idx][1]) < (row, col):
                        sr, sc, sval = spill_entries[s_idx]
                        s_idx += 1
                        seen += 1
                        if seen % 256 == 0:
                            self.check()
                        last_coord = (sr, sc)
                        yield (sr - top) * width + sc - left, _SpilledCell(sval)
                    if s_idx < len(spill_entries) and (spill_entries[s_idx][0], spill_entries[s_idx][1]) == (row, col):
                        s_idx += 1
                seen += 1
                if seen % 256 == 0:
                    self.check()
                last_coord = (row, col)
                yield (row - top) * width + col - left, Unread((target, row, col), stored)
            if len(self.spills) != spill_count:
                spill_count = len(self.spills)
                spill_entries = [
                    entry
                    for entry in self._spilled_in_rect(target, band_top, left, band_bot, right)
                    if (entry[0], entry[1]) > last_coord
                ]
                s_idx = 0
            if spill_entries is not None:
                while s_idx < len(spill_entries):
                    sr, sc, sval = spill_entries[s_idx]
                    s_idx += 1
                    seen += 1
                    if seen % 256 == 0:
                        self.check()
                    last_coord = (sr, sc)
                    yield (sr - top) * width + sc - left, _SpilledCell(sval)

        for first in range(0, height, SCAN_ROWS):
            self.check()
            last = min(first + SCAN_ROWS, height) - 1
            streams = [band(scope, first, last) for scope in scopes]
            heads = [next(stream, None) for stream in streams]
            while True:
                index = min((head[0] for head in heads if head is not None), default=None)
                if index is None:
                    break
                here = [k for k, head in enumerate(heads) if head is not None and head[0] == index]
                values = [None] * len(scopes)
                for k in here:
                    values[k] = heads[k][1]
                yield index, values
                for k in here:
                    heads[k] = next(streams[k], None)
            if bands:
                yield (last + 1) * width, None

    def taken(self, value, *, errors=False):
        """The value of an entry from aligned that the caller reads, counted toward the formula's limit (a stored cell,
        blank or not, or without scan any coordinate); the cell is decoded here, and a formula cell with no value yet
        is evaluated here, in place. A FormulaError is raised, as reading the cell would have, or with errors=True one
        in CELL_ERRORS is returned."""
        if isinstance(value, _SpilledCell):
            self.charge(1)
            value = value.value
        elif isinstance(value, Unread):
            if self.scan is None:
                try:
                    value = self.cell(*value.key)
                except FormulaError as error:
                    value = error
            else:
                self.charge(1)
                item = self.decode(value.stored)
                if item["kind"] == "formula":
                    value = self.result(value.key)
                elif item["kind"] == "unmaintained":
                    value = FormulaError("#REF!", UNMAINTAINED_MESSAGE)
                elif item["kind"] == "error":
                    value = FormulaError(item["source"].upper())
                elif item["kind"] in ("blank", "null") and value.key in self.spilled_cells:
                    value = self.spilled_cells[value.key][1]
                else:
                    value = item["value"]
        if isinstance(value, FormulaError) and (not errors or value.code not in CELL_ERRORS):
            raise value
        return value

    def range_values(self, scope, *, empty=False):
        """The values of scope for argument_values, cell errors as FormulaError values; with empty=True an empty
        coordinate is None in its place, otherwise only stored cells are given."""
        target, r1, c1, r2, c2 = scope
        row, col = r1, c1
        for found_row, found_col, value in self.stored(scope, errors=True):
            if empty:
                while (row, col) != (found_row, found_col):
                    self.check()
                    yield None
                    row, col = (row, col + 1) if col < c2 else (row + 1, c1)
                row, col = (row, col + 1) if col < c2 else (row + 1, c1)
            yield value
        if empty:
            while row <= r2:
                self.check()
                yield None
                row, col = (row, col + 1) if col < c2 else (row + 1, c1)

    def scalar_value(self, node, sheet):
        if node[0] in ("range", "union"):
            raise FormulaError("#VALUE!", "Scalar argument required")
        value = self.deref_scalar(self.evaluate(node, sheet))
        if isinstance(value, (list, ArrayValue)):
            raise FormulaError("#VALUE!", "Array arguments are unavailable")
        return value

    def text_argument(self, node, sheet):
        text = scalar_text(self.scalar_value(node, sheet))
        self.text_work(text)
        return text

    def integer_argument(self, node, sheet, minimum):
        value = numeric(self.scalar_value(node, sheet))
        if not math.isfinite(value):
            raise FormulaError("#NUM!", "Position/count must be finite")
        if value < minimum:
            raise FormulaError("#VALUE!", "Position/count is below its minimum")
        return int(value)

    def text_work(self, text):
        self.charge(max(1, (len(text) + 255) // 256))
        self.check()

    def concatenate_values(self, values):
        parts = []
        characters = 0
        size = 0
        for value in values:
            self.check()
            if isinstance(value, FormulaError):
                raise value
            text = scalar_text(value)
            self.text_work(text)
            characters += len(text)
            size += len(text.encode())
            if characters > MAX_TEXT_CHARACTERS or size > MAX_TEXT_BYTES:
                raise FormulaError("#LIMIT!", "Concatenation exceeds 32,767 characters or 64 KiB UTF-8")
            parts.append(text)
        self.check()
        return "".join(parts)

    def argument_values(self, args, sheet, *, empty=False):
        """Keep reference provenance and cell errors for range-aware functions. A range gives its stored cells;
        empty=True gives None for each of its empty coordinates as well."""
        for arg in args:
            if arg[0] in ("range", "union", "intersect") or (
                arg[0] == "ref" and split_sheet_prefix(arg[1])[1] is not None
            ):
                try:
                    areas = self.resolve_areas(arg, sheet)
                    for scope in areas:
                        for value in self.range_values(scope, empty=empty):
                            yield value, True
                except FormulaError as error:
                    if error.code not in CELL_ERRORS:
                        raise
                    yield error, True
            else:
                try:
                    value = self.evaluate(arg, sheet)
                except FormulaError as error:
                    if error.code not in CELL_ERRORS:
                        raise
                    value = error
                if isinstance(value, RangeValue):
                    for item in self.range_values(value.scope, empty=empty):
                        yield item, True
                elif isinstance(value, ReferenceValue):
                    for scope in value.areas:
                        for item in self.range_values(scope, empty=empty):
                            yield item, True
                elif isinstance(value, ArrayValue):
                    for row in value.rows:
                        for item in row:
                            self.check()
                            yield item, True
                else:
                    yield value, arg[0] == "ref"

    @staticmethod
    def logical_value(value):
        if value is None:
            return False
        if type(value) in (bool, int, float):
            return bool(value)
        if isinstance(value, str) and value.upper() in ("TRUE", "FALSE"):
            return value.upper() == "TRUE"
        raise FormulaError("#VALUE!", "Expected numeric, Boolean or TRUE/FALSE text")

    def wildcard_prefix(self, pattern, text, start):
        p = 0
        t = start
        star = -1
        retry = start
        steps = 0
        while True:
            steps += 1
            if steps % 64 == 1:
                self.check()
            if p == len(pattern):
                return True
            kind, value = pattern[p]
            if kind == "*":
                star = p
                retry = t
                p += 1
            elif t < len(text) and (kind == "?" or value == text[t]):
                p += 1
                t += 1
            elif star >= 0 and retry < len(text):
                retry += 1
                t = retry
                p = star + 1
            else:
                return False

    def exact_lookup_key(self, value):
        if isinstance(value, Temporal):
            return temporal_key(value)
        if isinstance(value, (list, ArrayValue)):
            raise FormulaError("#VALUE!", "Lookup value must be scalar")
        if value is None:
            return "blank", None
        if type(value) is bool:
            return "boolean", value
        if type(value) in (int, float):
            return "number", value
        self.text_work(value)
        return "text", value.casefold()

    def first_match(self, lookup, key, returns=None):
        """(index, value of returns there) for the first position of the vector lookup whose exact_lookup_key is key, or
        None. Each lookup cell is read in turn up to the match, so an error before it raises and nothing after it is
        read or evaluated; returns is read at the match only."""
        expected = 0
        blank = key == ("blank", None)
        for index, values in self.aligned([lookup] + ([returns] if returns else []), bands=True):
            if blank and index > expected:
                return expected, None  # the empty position at expected matches
            if values is None:
                continue
            expected = index + 1
            if self.exact_lookup_key(self.taken(values[0])) != key:
                continue
            return index, self.taken(values[1]) if returns else None
        area = (lookup[3] - lookup[1] + 1) * (lookup[4] - lookup[2] + 1)
        if blank and expected < area:
            return expected, None
        return None

    def criteria_total(self, pairs, sums, name):
        """The count of positions where every (scope, criterion) pair matches, or with a sums scope the sum of its
        numbers there, as a read of each position in turn gives it: every criteria cell is read, a cell error in
        one matches nothing, and the sum cell is read only where all match. Wholly empty positions are counted from
        the area."""
        scopes = [scope for scope, _ in pairs] + ([sums] if sums else [])
        total = 0
        visited = 0
        for _, values in self.aligned(scopes):
            visited += 1
            matched = True
            for value, (_, criterion) in zip(values, pairs):
                if not criterion.matches(self.taken(value, errors=True)):
                    matched = False
            if not matched:
                continue
            if sums is None:
                total += 1
                continue
            value = self.taken(values[-1])
            if type(value) in (int, float):
                total += value
                if not math.isfinite(total):
                    raise FormulaError("#NUM!", name + " subtotal exceeds the finite range")
        if sums is None and all([criterion.matches(None) for _, criterion in pairs]):
            _, r1, c1, r2, c2 = scopes[0]
            total += (r2 - r1 + 1) * (c2 - c1 + 1) - visited
        return total

    def _apply_unary(self, op: str, raw_val: Any) -> Any:
        value = numeric(self.deref_scalar(raw_val))
        if op == "%":
            result = value / 100
        elif op == "-":
            result = -value
        else:
            result = value
        if isinstance(result, (int, float)) and not math.isfinite(result):
            raise FormulaError("#NUM!")
        return 0.0 if type(result) is float and result == 0.0 else result

    def _apply_binary(self, op: str, left: Any, right: Any) -> Any:
        if isinstance(left, EtaFunctionValue):
            raise FormulaError("#NAME?", f"Unknown name: {left.name}")
        if isinstance(right, EtaFunctionValue):
            raise FormulaError("#NAME?", f"Unknown name: {right.name}")
        if isinstance(left, LambdaValue) or isinstance(right, LambdaValue):
            raise FormulaError("#CALC!", "Lambda value cannot be used in arithmetic")
        if isinstance(left, list) or isinstance(right, list):
            raise FormulaError("#VALUE!", "Array expressions are unsupported; use a range-aware function")
        if op == "&":
            return self.concatenate_values((left, right))
        if op in ("=", "<>", "<", ">", "<=", ">="):
            if isinstance(left, Temporal) or isinstance(right, Temporal):
                if (
                    not isinstance(left, Temporal)
                    or not isinstance(right, Temporal)
                    or temporal_key(left)[0] != temporal_key(right)[0]
                ):
                    raise FormulaError("#VALUE!", "Comparison types differ")
                left, right = temporal_key(left)[1], temporal_key(right)[1]
            if left is None or right is None:
                # Blank comparisons permit numeric/Boolean coercion only.
                left, right = numeric(left), numeric(right)
            if type(left) != type(right) and not (
                type(left) in (float, int) and type(right) in (float, int)
            ):
                raise FormulaError("#VALUE!", "Comparison types differ")
            return {
                "=": lambda: left == right,
                "<>": lambda: left != right,
                "<": lambda: left < right,
                ">": lambda: left > right,
                "<=": lambda: left <= right,
                ">=": lambda: left >= right,
            }[op]()
        if isinstance(left, Temporal) or isinstance(right, Temporal):
            try:
                return temporal_arithmetic(left, right, op)
            except TypeError as error:
                raise FormulaError("#VALUE!", str(error)) from error
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", str(error)) from error
        left, right = numeric(left), numeric(right)
        if op == "/" and right == 0:
            raise FormulaError("#DIV/0!")
        if op == "^" and (abs(right) > 1024 or (left == 0 and right < 0)):
            raise FormulaError("#NUM!", "Exponent exceeds the supported numeric range")
        result = {
            "+": lambda: left + right,
            "-": lambda: left - right,
            "*": lambda: left * right,
            "/": lambda: left / right,
            "^": lambda: left ** right,
        }[op]()
        if isinstance(result, complex) or not math.isfinite(result):
            raise FormulaError("#NUM!")
        return result

    def _eval_implicit_intersect(self, target_node: tuple, sheet: str) -> Any:
        kind = target_node[0]
        if kind in ("ref", "range", "union", "intersect") or (kind == "unary" and target_node[1] == "#"):
            areas = self.resolve_areas(target_node, sheet)
        else:
            val = self.evaluate(target_node, sheet)
            if isinstance(val, ReferenceValue):
                areas = val.areas
            elif isinstance(val, RangeValue):
                areas = (val.scope,)
            elif isinstance(val, ArrayValue):
                top_left = val.rows[0][0]
                if isinstance(top_left, FormulaError):
                    raise top_left
                return top_left
            else:
                return val
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "Implicit intersection requires a single-area reference")
        target, r1, c1, r2, c2 = areas[0]
        if r1 == r2 and c1 == c2:
            return self.cell(target, r1, c1)
        if self.current_cell is None:
            raise FormulaError("#VALUE!", "Implicit intersection requires a cell context")
        _, cur_row, cur_col = self.current_cell
        if c1 == c2:
            if r1 <= cur_row <= r2:
                return self.cell(target, cur_row, c1)
            raise FormulaError("#VALUE!", "Implicit intersection does not overlap current row")
        if r1 == r2:
            if c1 <= cur_col <= c2:
                return self.cell(target, r1, cur_col)
            raise FormulaError("#VALUE!", "Implicit intersection does not overlap current column")
        if r1 <= cur_row <= r2 and c1 <= cur_col <= c2:
            return self.cell(target, cur_row, cur_col)
        raise FormulaError("#VALUE!", "Implicit intersection is disjoint")

    def _eval_spill_ref(self, target_node: tuple, sheet: str) -> ArrayValue:
        areas = self.resolve_areas(target_node, sheet)
        if len(areas) != 1:
            raise FormulaError("#REF!", "Spill reference requires a single cell")
        target, r1, c1, r2, c2 = areas[0]
        if r1 != r2 or c1 != c2:
            raise FormulaError("#REF!", "Spill reference requires a single cell")
        return resolve_spill_ref(self, target, r1, c1)

    def _eval_sum(self, args: list, sheet: str) -> Any:
        total = 0
        for arg in args:
            is_ref_expr = arg[0] in ("range", "union", "intersect") or (
                arg[0] == "ref" and split_sheet_prefix(arg[1])[1] is not None
            )
            if is_ref_expr:
                areas = self.resolve_areas(arg, sheet)
                items = (item for scope in areas for _, _, item in self.stored(scope))
            else:
                value = self.evaluate(arg, sheet)
                if isinstance(value, RangeValue):
                    items = (item for _, _, item in self.stored(value.scope))
                elif isinstance(value, ReferenceValue):
                    items = (item for scope in value.areas for _, _, item in self.stored(scope))
                elif isinstance(value, ArrayValue):
                    items = value.iter_flat()
                else:
                    items = (value,)
            overflow = False
            for item in items:
                self.check()
                if isinstance(item, FormulaError):
                    raise item
                if not overflow and isinstance(item, (int, float)) and not isinstance(item, bool):
                    total += item
                    overflow = not math.isfinite(total)
            if overflow:
                raise FormulaError("#NUM!", "SUM exceeds the finite numeric range")
        return total

    def _eval_if(self, spec, args: list, sheet: str) -> Any:
        if args[0][0] in ("range", "union"):
            return spec.handler(self, args, sheet)
        cond_raw = self.evaluate(args[0], sheet)
        if not isinstance(cond_raw, ArrayValue):
            condition = self.deref_scalar(cond_raw)
            if not isinstance(condition, (int, float, bool, type(None))):
                raise FormulaError("#VALUE!", "IF condition must be numeric or boolean")
            if condition:
                return self.evaluate(args[1], sheet)
            return self.evaluate(args[2], sheet) if len(args) == 3 else False

        def _branch_array(node):
            if node[0] == "missing":
                return ArrayValue(((0,),))
            try:
                val = self.evaluate(node, sheet)
            except FormulaError as err:
                if err.code not in CELL_ERRORS:
                    raise
                return ArrayValue(((err,),))
            return value_to_array(self, val)

        true_arr = _branch_array(args[1])
        false_arr = _branch_array(args[2]) if len(args) == 3 else ArrayValue(((False,),))

        def _pick(c_val, t_val, f_val):
            if isinstance(c_val, FormulaError):
                raise c_val
            if not isinstance(c_val, (int, float, bool, type(None))):
                raise FormulaError("#VALUE!", "IF condition must be numeric or boolean")
            chosen = t_val if c_val else f_val
            if isinstance(chosen, FormulaError):
                raise chosen
            return chosen

        return broadcast_map((cond_raw, true_arr, false_arr), _pick, check=self.check, pass_errors=True)

    def _eval_if_error(self, spec, name: str, args: list, sheet: str) -> Any:
        if args[0][0] in ("range", "union"):
            return spec.handler(self, args, sheet)
        caught_codes = CELL_ERRORS if name == "IFERROR" else {"#N/A"}
        try:
            raw = self.evaluate(args[0], sheet)
        except FormulaError as error:
            if error.code not in caught_codes:
                raise
            value = self.deref_scalar(self.evaluate(args[1], sheet))
            if isinstance(value, list):
                raise FormulaError("#VALUE!", name + " array results are unavailable")
            return "" if value is None else value
        if not isinstance(raw, ArrayValue):
            value = self.deref_scalar(raw)
            if isinstance(value, list):
                raise FormulaError("#VALUE!", name + " array results are unavailable")
            return "" if value is None else value

        try:
            fb_raw = self.evaluate(args[1], sheet)
        except FormulaError as err:
            if err.code not in CELL_ERRORS:
                raise
            fb_arr = ArrayValue(((err,),))
        else:
            fb_arr = value_to_array(self, fb_raw)

        def _handle(v, fb):
            if isinstance(v, FormulaError):
                if v.code not in CELL_ERRORS:
                    raise v
                out = fb if v.code in caught_codes else v
            else:
                out = v
            if isinstance(out, FormulaError):
                raise out
            return "" if out is None else out

        return broadcast_map((raw, fb_arr), _handle, check=self.check, pass_errors=True)

    def _invoke_node_args(self, callee: Any, arg_nodes: list, sheet: str) -> Any:
        if isinstance(callee, EtaFunctionValue):
            return invoke_callable(self, callee, (), sheet, raw_arg_nodes=arg_nodes)
        arg_values = []
        for arg_node in arg_nodes:
            if arg_node[0] == "missing":
                arg_values.append(OMITTED)
            elif arg_node[0] in ("range", "union", "intersect"):
                arg_values.append(ReferenceValue(self.resolve_areas(arg_node, sheet)))
            else:
                try:
                    arg_values.append(self.evaluate(arg_node, sheet))
                except FormulaError as err:
                    if err.code not in CELL_ERRORS:
                        raise
                    arg_values.append(err)
        return invoke_callable(self, callee, arg_values, sheet, raw_arg_nodes=arg_nodes)

    def _call_function(self, name: str, args: list, sheet: str) -> Any:
        spec = get_function(name)
        if spec is None:
            raise FormulaError("#NAME?", f"Unsupported function or arity: {name}")
        if len(args) < spec.min_args or (spec.max_args is not None and len(args) > spec.max_args):
            raise FormulaError("#NAME?", f"Unsupported function or arity: {name}")
        if name == "SUM":
            return self._eval_sum(args, sheet)
        if name == "IF":
            return self._eval_if(spec, args, sheet)
        if name in ("IFERROR", "IFNA"):
            return self._eval_if_error(spec, name, args, sheet)
        if spec.array_lifting and not spec.takes_refs and args:
            # Evaluate non-range arguments once to detect ArrayValue inputs without double-evaluating volatives.
            evaluated: list[tuple[bool, Any]] = []
            has_array = False
            for arg in args:
                if (
                    arg[0] in ("missing", "range", "union")
                    or (arg[0] == "ref" and split_sheet_prefix(arg[1])[1] is not None)
                ):
                    evaluated.append((False, arg))
                    continue
                try:
                    val = self.evaluate(arg, sheet)
                except FormulaError as err:
                    if err.code not in CELL_ERRORS:
                        raise
                    val = err
                if isinstance(val, ArrayValue) or (
                    isinstance(val, ReferenceValue) and not val.is_single_cell and len(val.areas) == 1
                ):
                    has_array = True
                evaluated.append((True, val))

            if not has_array:
                synth_args = [value_to_ast(val) if is_eval else val for is_eval, val in evaluated]
                return spec.handler(self, synth_args, sheet)

            arr_args: list[ArrayValue] = []
            for is_eval, item in evaluated:
                if not is_eval:
                    if item[0] == "missing":
                        arr_args.append(ArrayValue(((OMITTED,),)))
                    else:
                        areas = self.resolve_areas(item, sheet)
                        arr_args.append(value_to_array(self, ReferenceValue(areas)))
                else:
                    arr_args.append(value_to_array(self, item))

            def _lifted(*elems):
                call_nodes = [value_to_ast(e) for e in elems]
                return spec.handler(self, call_nodes, sheet)

            return broadcast_map(arr_args, _lifted, check=self.check, pass_errors=True)
        return spec.handler(self, args, sheet)

    def _resolve_structured_area(self, table_name, spec_text, sheet):
        if self.resolve_table is None:
            raise FormulaError("#NAME?" if table_name else "#REF!", "Unknown structured reference")
        table = self.resolve_table(table_name, sheet, self.current_cell)
        if table is None:
            raise FormulaError(
                "#NAME?" if table_name else "#REF!",
                f"Unknown table: {table_name}" if table_name else "Structured reference is outside any table",
            )
        from ..sheet_tables import resolve_structured_ref
        return resolve_structured_ref(table, spec_text, self.current_cell)

    def _eval_defined_name(self, ident, sheet):
        if self.resolve_name is not None:
            entry = self.resolve_name(ident, sheet)
            if entry is not None:
                if entry.get("kind", "range") == "range":
                    if entry.get("sheet_id") is None or entry.get("row1") is None:
                        raise FormulaError("#REF!", f"Defined name {entry['name']} is broken")
                    return ReferenceValue(
                        ((entry["sheet_id"], entry["row1"], entry["col1"], entry["row2"], entry["col2"]),)
                    )
                name_id = entry["id"]
                if name_id in self._active_names:
                    raise FormulaError("#CYCLE!", f"Circular defined name: {entry['name']}")
                if self._name_depth >= MAX_NAME_DEPTH:
                    raise FormulaError("#LIMIT!", "Defined name nesting limit exceeded")
                formula_src = entry["formula"]
                eval_sheet = entry.get("scope_sheet_id") or entry.get("base_sheet_id") or sheet
                if self.current_cell is not None and (entry.get("base_row") is not None or entry.get("base_col") is not None):
                    dr = self.current_cell[1] - (entry.get("base_row") or 1)
                    dc = self.current_cell[2] - (entry.get("base_col") or 1)
                    if dr or dc:
                        formula_src = translate(formula_src, dr, dc)
                tree = Parser(formula_src[1:]).parse()
                self._active_names.add(name_id)
                self._name_depth += 1
                try:
                    return self.evaluate(tree, eval_sheet)
                finally:
                    self._active_names.discard(name_id)
                    self._name_depth -= 1
        if self.resolve_table is not None:
            table = self.resolve_table(ident, sheet, self.current_cell)
            if table is not None:
                from ..sheet_tables import resolve_structured_ref
                return ReferenceValue((resolve_structured_ref(table, "#Data", self.current_cell),))
        return _NOT_FOUND

    def evaluate_fixed_array(self, node, anchor, height, width):
        """Calculate a fixed result without reserving cells or publishing a spill."""
        broadcast_shapes(((height, width),))  # Reject oversized targets before reading inputs.
        previous = self.current_cell, self._array_anchor
        self.current_cell = self._array_anchor = anchor
        try:
            try:
                result = to_array(self, node, anchor[0])
            except FormulaError as error:
                if error.code not in CELL_ERRORS:
                    raise
                # Even a failed reference owns the complete fixed rectangle.
                result = ArrayValue(((error,),))
            if any(isinstance(v, (LambdaValue, EtaFunctionValue)) for v in result.iter_flat()):
                def cell_value(value):
                    if isinstance(value, (LambdaValue, EtaFunctionValue)):
                        return self.deref_scalar(value)
                    return value
                result = result.map_scalar(cell_value, check=self.check)
            return result.fit(height, width, check=self.check)
        finally:
            self.current_cell, self._array_anchor = previous

    def evaluate(self, node, sheet):
        self.check()
        kind = node[0]
        # An aggregate such as SUM(A1:A3*B1:B3) needs array arithmetic in
        # a fixed formula. Nested precedent cells keep their own semantics.
        if self._array_anchor is not None and self._array_anchor == self.current_cell:
            if kind == "binary" or (kind == "unary" and node[1] in ("+", "-", "%")):
                return to_array(self, node, sheet)
        if kind == "literal":
            if isinstance(node[1], (int, float)) and not math.isfinite(node[1]):
                raise FormulaError("#NUM!", "Numeric literal exceeds the finite range")
            return node[1]
        if kind == "_value":
            val = node[1]
            if isinstance(val, FormulaError):
                raise val
            return val
        if kind == "error":
            raise FormulaError(node[1])
        if kind == "missing":
            raise FormulaError("#VALUE!", "Missing argument")
        if kind == "structured_ref":
            area = self._resolve_structured_area(node[1], node[2], sheet)
            return ReferenceValue((area,))
        if kind == "name":
            ident = node[1]
            upper = ident.upper()
            for frame in reversed(self.env_stack):
                if upper in frame:
                    val = frame[upper]
                    if isinstance(val, FormulaError):
                        raise val
                    return val
            resolved = self._eval_defined_name(ident, sheet)
            if resolved is not _NOT_FOUND:
                return resolved
            if upper in SUPPORTED_FUNCTIONS:
                return EtaFunctionValue(upper)
            raise FormulaError("#NAME?", f"Unknown name: {ident}")
        if kind == "array":
            rows_ast = node[1]
            if not rows_ast or not rows_ast[0]:
                raise FormulaError("#CALC!", "Empty array is not supported")
            out_rows = []
            for row_ast in rows_ast:
                row_vals = []
                for elem_ast in row_ast:
                    self.check()
                    try:
                        elem_val = self.evaluate(elem_ast, sheet)
                    except FormulaError as err:
                        if err.code not in CELL_ERRORS:
                            raise
                        elem_val = err
                    if isinstance(elem_val, ArrayValue):
                        raise FormulaError("#CALC!", "Nested arrays are not supported")
                    row_vals.append(elem_val)
                out_rows.append(tuple(row_vals))
            return ArrayValue(out_rows)
        if kind == "call_expr":
            callee = self.evaluate(node[1], sheet)
            return self._invoke_node_args(callee, node[2], sheet)
        if kind == "structured_ref":
            return (self._resolve_structured_area(node[1], node[2], sheet),)
        if kind == "name":
            value = self.evaluate(node, sheet)
            if isinstance(value, ReferenceValue):
                return value.areas
            if isinstance(value, RangeValue):
                return (value.scope,)
            raise FormulaError("#VALUE!", "Expected a cell or rectangular range")
        if kind == "ref":
            if split_sheet_prefix(node[1])[1] is not None:
                return ReferenceValue(self.resolve_areas(node, sheet))
            return self.cell(*self.reference(node[1], sheet))
        if kind == "unary":
            op = node[1]
            if op == "@":
                return self._eval_implicit_intersect(node[2], sheet)
            if op == "#":
                return self._eval_spill_ref(node[2], sheet)
            raw = self.evaluate(node[2], sheet)
            if isinstance(raw, ReferenceValue) and not raw.is_single_cell and len(raw.areas) == 1:
                raw = value_to_array(self, raw)
            if isinstance(raw, ArrayValue):
                return raw.map_scalar(lambda v: self._apply_unary(op, v), check=self.check)
            return self._apply_unary(op, raw)
        if kind == "range":
            # Read for its first error, as when a list of the values was built, but give only the rectangle.
            areas = self.resolve_areas(node, sheet)
            for scope in areas:
                for _ in self.stored(scope):
                    pass
            return RangeValue(areas[0]) if len(areas) == 1 else ReferenceValue(areas)
        if kind in ("union", "intersect"):
            return ReferenceValue(self.resolve_areas(node, sheet))
        if kind == "call":
            name, args = node[1:]
            if self.env_stack:
                upper = name.upper()
                for frame in reversed(self.env_stack):
                    if upper in frame:
                        return self._invoke_node_args(frame[upper], args, sheet)
            if name.upper() not in SUPPORTED_FUNCTIONS and self.resolve_name is not None:
                callee = self._eval_defined_name(name, sheet)
                if callee is not _NOT_FOUND:
                    return self._invoke_node_args(callee, args, sheet)
            return self._call_function(name, args, sheet)
        if kind == "binary":
            op = node[1]
            left_raw = self.evaluate(node[2], sheet)
            right_raw = self.evaluate(node[3], sheet)
            left_is_arr = isinstance(left_raw, ArrayValue) or (
                isinstance(left_raw, ReferenceValue) and not left_raw.is_single_cell and len(left_raw.areas) == 1
            )
            right_is_arr = isinstance(right_raw, ArrayValue) or (
                isinstance(right_raw, ReferenceValue) and not right_raw.is_single_cell and len(right_raw.areas) == 1
            )
            if left_is_arr or right_is_arr:
                left_arr = value_to_array(self, left_raw)
                right_arr = value_to_array(self, right_raw)
                return broadcast_map(
                    (left_arr, right_arr),
                    lambda l, r: self._apply_binary(op, l, r),
                    check=self.check,
                )
            left = self.deref_scalar(left_raw)
            right = self.deref_scalar(right_raw)
            return self._apply_binary(op, left, right)
        raise FormulaError("#VALUE!")
