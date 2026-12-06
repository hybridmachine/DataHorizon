# SPDX-License-Identifier: GPL-3.0-only
"""Calculators that collect storable formula results and serve stored results."""

from .formula import CELL_ERRORS, Calculator, FormulaError, Parser
from .formulas.arrays import ArrayValue
from .formulas.lambda_env import OMITTED, EtaFunctionValue, LambdaValue
from .formulas.refs import split_sheet_prefix
from .formulas.registry import has_dynamic_precedents, is_volatile


class UnstorableCells:
    """Index omitted cells for both single-cell and rectangular dependency checks."""

    def __init__(self):
        self._keys: set[tuple] = set()
        self._rows: dict[str, dict[int, set[int]]] = {}
        self._cols: dict[str, dict[int, set[int]]] = {}

    def __contains__(self, key):
        return key in self._keys

    def add(self, key: tuple) -> None:
        if key in self._keys:
            return
        sheet, row, col = key
        self._keys.add(key)
        self._rows.setdefault(sheet, {}).setdefault(row, set()).add(col)
        self._cols.setdefault(sheet, {}).setdefault(col, set()).add(row)

    def intersects(self, sheet: str, r1: int, c1: int, r2: int, c2: int) -> bool:
        if r1 == r2 and c1 == c2:
            return (sheet, r1, c1) in self._keys
        rows = self._rows.get(sheet)
        if not rows:
            return False
        cols = self._cols[sheet]
        if min(r2 - r1 + 1, len(rows)) <= min(c2 - c1 + 1, len(cols)):
            lines, a, b, x, y = rows, r1, r2, c1, c2
        else:
            lines, a, b, x, y = cols, c1, c2, r1, r2
        for line in (range(a, b + 1) if b - a + 1 <= len(lines) else lines):
            others = lines.get(line) if a <= line <= b else None
            if not others:
                continue
            if y - x + 1 <= len(others):
                for other in range(x, y + 1):
                    if other in others:
                        return True
            else:
                for other in others:
                    if x <= other <= y:
                        return True
        return False


def _is_static_ref_expr(node) -> bool:
    """Return True if node is a purely static ref/range/union/intersect with no dynamic calls."""
    kind = node[0]
    if kind == "ref":
        return split_sheet_prefix(node[1])[1] is None
    if kind == "range":
        return node[2][0] == "ref" and node[3][0] == "ref" and _is_static_ref_expr(node[2]) and _is_static_ref_expr(node[3])
    if kind == "union":
        return all(_is_static_ref_expr(item) for item in node[2])
    if kind == "intersect":
        return _is_static_ref_expr(node[2]) and _is_static_ref_expr(node[3])
    return False


class CollectingCalculator(Calculator):
    """Calculator that extracts precedents and collects storable formula results in completion order.

    A formula may be stored when its result is a value or a CELL_ERRORS error, it is neither
    volatile nor dynamic-precedent nor unparseable, and no precedent rectangle of it contains a cell
    that this calculator evaluated and found not storable.
    """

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
    ):
        self._base_read = read
        self._formulas: set[tuple] = set()
        self._precedents: dict[tuple, tuple] = {}
        self.batch: list[tuple] = []
        self._unstorable = UnstorableCells()
        super().__init__(
            self._input,
            resolve_sheet,
            seconds,
            clock=clock,
            scan=scan,
            decode=decode,
            sheet_order=sheet_order,
            rng=rng,
            prepare_spills=prepare_spills,
        )

    def _input(self, sheet, row, col):
        item = self._base_read(sheet, row, col)
        key = (sheet, row, col)
        if item and item["kind"] == "formula":
            self._formulas.add(key)
            targets = set()
            volatile = False
            unsafe = False
            try:
                pending = [Parser(item["source"][1:]).parse()]
            except (FormulaError, RecursionError):
                pending = []
                unsafe = True
            while pending:
                # Outside the handlers below: the budget error belongs to the read, not to this formula's shape.
                self.check()
                node = pending.pop()
                kind = node[0]
                if kind in ("ref", "range"):
                    if not _is_static_ref_expr(node):
                        # 3D references (affected by sheet reorder) or dynamic range endpoints
                        # (e.g. A1:INDEX(...)) cannot be statically tracked in the v9 store.
                        unsafe = True
                        if kind == "range":
                            pending.extend(node[2:])
                    else:
                        try:
                            targets.add(self.range_geometry(node, sheet))
                        except FormulaError:
                            unsafe = True
                elif kind == "union":
                    pending.extend(node[2])
                elif kind == "intersect":
                    if _is_static_ref_expr(node):
                        try:
                            targets.update(self.resolve_areas(node, sheet))
                        except FormulaError:
                            unsafe = True
                    else:
                        unsafe = True
                        pending.extend(node[2:])
                elif kind == "call":
                    volatile = volatile or is_volatile(node[1]) or has_dynamic_precedents(node[1])
                    pending.extend(node[2])
                elif kind == "binary":
                    pending.extend(node[2:])
                elif kind == "unary":
                    if node[1] in ("@", "#"):
                        unsafe = True
                    pending.append(node[2])
                elif kind in ("array", "name", "call_expr"):
                    unsafe = True
                elif kind == "missing":
                    pass
            self._precedents[key] = tuple(targets)
            if volatile or unsafe:
                self._unstorable.add(key)
        return item

    def remember(self, key, result):
        super().remember(key, result)
        if key not in self._formulas:
            return
        if isinstance(result, (ArrayValue, LambdaValue, EtaFunctionValue)) or result is OMITTED:
            self._unstorable.add(key)
            return
        if key in self.spills or key in self.spilled_cells:
            self._unstorable.add(key)
            return
        if isinstance(result, FormulaError) and (result.code not in CELL_ERRORS or result.code == "#SPILL!"):
            self._unstorable.add(key)
            return
        if key in self._unstorable:
            return
        rects = self._precedents.get(key, ())
        if any(self._unstorable.intersects(*rect) for rect in rects):
            self._unstorable.add(key)
            return
        if self.spills and any(
            spill.intersects(*rect)
            for rect in rects
            for spill in self.spills.values()
        ):
            self._unstorable.add(key)
            return
        if self.failed_spills and any(
            fs_sheet == rs and fr1 <= rr2 and rr1 <= fr2 and fc1 <= rc2 and rc1 <= fc2
            for rs, rr1, rc1, rr2, rc2 in rects
            for fs_sheet, fr1, fc1, fr2, fc2 in self.failed_spills.values()
        ):
            self._unstorable.add(key)
            return
        self.batch.append((key, result, rects))


class StoreCalculator(CollectingCalculator):
    """CollectingCalculator that serves already-stored results from book.store.

    Streamed ranges fetch stored formula results of each 1,024-row band in one results_in call.
    Results taken from the store are never put into batch.
    """

    _PREFETCH_CAP = 16_384

    def __init__(self, book, seconds=0.25, clock=None):
        from .engine import EngineError, stored_item, typed

        self._book = book
        self._store = book.store
        self._unserved = book.unserved
        self._spill_unserved: set[tuple] = set()
        self._prefetched: dict[tuple, object] = {}

        def resolve(name):
            try:
                return book.sheet(name)
            except EngineError as error:
                raise FormulaError("#REF!", "Referenced sheet does not exist") from error

        read = lambda s, r, c: typed(book.raw(s, r, c))
        base_scan = book.scan

        def scan_with_store(target, r1, c1, r2, c2):
            if self._store is not None and not self._book.distrusted:
                stored_rows = self._store.results_in((target, r1, c1, r2, c2))
                if stored_rows:
                    if len(self._prefetched) + len(stored_rows) > self._PREFETCH_CAP:
                        self._prefetched.clear()
                    self._prefetched.update(stored_rows)
            yield from base_scan(target, r1, c1, r2, c2)

        sheet_order = getattr(book, "sheet_order", None)
        prepare_spills = getattr(book, "_prepare_sheet_spills", None)
        super().__init__(
            read,
            resolve,
            seconds,
            clock=clock,
            scan=scan_with_store,
            decode=stored_item,
            sheet_order=sheet_order,
            prepare_spills=prepare_spills,
        )

    def _record_spill(self, key, rect):
        super()._record_spill(key, rect)
        index = self._book.index
        if index is not None:
            affected = index.affected([(rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2)])
            if affected:
                self._spill_unserved.update(affected)
                for dep in affected:
                    self._prefetched.pop(dep, None)

    def remember(self, key, result):
        if key in self._spill_unserved:
            self._unstorable.add(key)
        super().remember(key, result)

    def _can_serve(self, key: tuple) -> bool:
        return (
            self._store is not None
            and not self._book.distrusted
            and key not in self._unserved
            and key not in self._spill_unserved
        )

    def result(self, key):
        if key in self.active:
            return FormulaError("#CYCLE!", "Circular reference")
        if key in self.cache:
            return self.cache[key]
        if self._can_serve(key):
            if key in self._prefetched:
                return self._prefetched[key]
            found, value = self._store.result(key)
            if found:
                self.cache[key] = value
                return value
        return super().result(key)
