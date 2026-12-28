# SPDX-License-Identifier: GPL-3.0-only
"""Calculators that collect storable formula results and serve stored/session results."""

from .formula import CELL_ERRORS, Calculator, FormulaError, Parser
from .formulas.arrays import ArrayValue
from .formulas.lambda_env import OMITTED, EtaFunctionValue, LambdaValue
from .formulas.refs import split_sheet_prefix
from .formulas.registry import has_dynamic_precedents, is_volatile

CLOCK_VOLATILES = frozenset({"NOW", "TODAY"})
VISIBILITY_DEPENDENT = frozenset({"SUBTOTAL", "AGGREGATE"})
STORABLE_ERRORS = (CELL_ERRORS - {"#SPILL!"}) | {"#CYCLE!", "#LIMIT!"}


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
    """Calculator that extracts precedents and collects storable and session-local formula results.

    A formula may be stored in v9 ``dh_calc_results`` when its result is a value or a storable
    error (``STORABLE_ERRORS`` with ``storable=True``), it is neither volatile nor dynamic-precedent
    nor unparseable nor spill-related, and no precedent rectangle contains an unstorable cell.
    Volatile, dynamic, 3D, unparseable, spill-related, and session-dependent formulas are
    collected into ``session_batch`` for the in-memory session overlay.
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
        fixed_arrays=(),
        is_row_hidden=None,
        resolve_name=None,
        resolve_table=None,
    ):
        self._base_read = read
        self._formulas: set[tuple] = set()
        self._precedents: dict[tuple, tuple] = {}
        self._cell_class: dict[tuple, str] = {}
        self.batch: list[tuple] = []
        self.session_batch: list[tuple] = []
        self._unstorable = UnstorableCells()
        self._hard_volatile = UnstorableCells()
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
            fixed_arrays=fixed_arrays,
            is_row_hidden=is_row_hidden,
            resolve_name=resolve_name,
            resolve_table=resolve_table,
        )

    def _input(self, sheet, row, col):
        # Functions such as FORMULATEXT read a formula without evaluating it. Its tree must not stay until the cell
        # has another source, and trees must not collect.
        self.trees.clear()
        item = self._base_read(sheet, row, col)
        key = (sheet, row, col)
        if item and item["kind"] == "formula":
            self._formulas.add(key)
            targets = set()
            clock_volatile = False
            hard_volatile = False
            unsafe = key in self.fixed_arrays
            seen_names: set[str] = set()
            try:
                tree = self.trees[key] = Parser(item["source"][1:]).parse()
                pending = [(tree, sheet)]
            except (FormulaError, RecursionError):
                pending = []
                unsafe = True
            while pending:
                # Outside the handlers below: the budget error belongs to the read, not to this formula's shape.
                self.check()
                node, eval_sheet = pending.pop()
                kind = node[0]
                if kind in ("ref", "range"):
                    if not _is_static_ref_expr(node):
                        # 3D references (affected by sheet reorder) or dynamic range endpoints
                        # (e.g. A1:INDEX(...)) cannot be statically tracked in the v9 store.
                        unsafe = True
                        if kind == "range":
                            pending.extend((child, eval_sheet) for child in node[2:])
                    else:
                        try:
                            targets.add(self.range_geometry(node, eval_sheet))
                        except FormulaError:
                            unsafe = True
                elif kind == "union":
                    pending.extend((child, eval_sheet) for child in node[2])
                elif kind == "intersect":
                    if _is_static_ref_expr(node):
                        try:
                            targets.update(self.resolve_areas(node, eval_sheet))
                        except FormulaError:
                            unsafe = True
                    else:
                        unsafe = True
                        pending.extend((child, eval_sheet) for child in node[2:])
                elif kind == "call":
                    fn_name = node[1].upper()
                    if fn_name in ("LET", "LAMBDA"):
                        unsafe = True
                    elif has_dynamic_precedents(fn_name) or fn_name in VISIBILITY_DEPENDENT:
                        hard_volatile = True
                    elif is_volatile(fn_name):
                        if fn_name in CLOCK_VOLATILES:
                            clock_volatile = True
                        else:
                            hard_volatile = True
                    elif self.resolve_name is not None and self.resolve_name(fn_name, eval_sheet) is not None:
                        # Callable defined name (e.g. workbook LAMBDA) stays in session overlay.
                        unsafe = True
                    pending.extend((child, eval_sheet) for child in node[2])
                elif kind == "binary":
                    pending.extend((child, eval_sheet) for child in node[2:])
                elif kind == "unary":
                    if node[1] in ("@", "#"):
                        unsafe = True
                    pending.append((node[2], eval_sheet))
                elif kind == "structured_ref":
                    if self.resolve_table is None:
                        unsafe = True
                    else:
                        tbl = self.resolve_table(node[1], eval_sheet, key)
                        if tbl is not None:
                            from .sheet_tables import resolve_structured_ref
                            try:
                                targets.add(resolve_structured_ref(tbl, node[2], key))
                            except FormulaError:
                                pass
                elif kind == "name":
                    if self.resolve_name is None and self.resolve_table is None:
                        unsafe = True
                    else:
                        entry = self.resolve_name(node[1], eval_sheet) if self.resolve_name is not None else None
                        if entry is not None:
                            if entry.get("kind", "range") == "range":
                                if entry.get("sheet_id") is not None and entry.get("row1") is not None:
                                    targets.add(
                                        (entry["sheet_id"], entry["row1"], entry["col1"], entry["row2"], entry["col2"])
                                    )
                            else:
                                nid = entry["id"]
                                if (
                                    nid in seen_names
                                    or len(seen_names) >= 64
                                    or "base_row" in entry
                                    or "base_col" in entry
                                ):
                                    unsafe = True
                                else:
                                    seen_names.add(nid)
                                    name_sheet = entry.get("scope_sheet_id") or entry.get("base_sheet_id") or eval_sheet
                                    try:
                                        pending.append((Parser(entry["formula"][1:]).parse(), name_sheet))
                                    except (FormulaError, RecursionError):
                                        unsafe = True
                        elif self.resolve_table is not None:
                            tbl = self.resolve_table(node[1], eval_sheet, key)
                            if tbl is not None:
                                from .sheet_tables import resolve_structured_ref
                                try:
                                    targets.add(resolve_structured_ref(tbl, "#Data", key))
                                except FormulaError:
                                    pass
                elif kind in ("array", "call_expr"):
                    unsafe = True
                elif kind == "missing":
                    pass
            self._precedents[key] = tuple(targets)
            if self.fixed_arrays and not unsafe:
                unsafe = any(area.intersects(*target) for target in targets for area in self.fixed_arrays.values())
            if hard_volatile or unsafe:
                self._cell_class[key] = "volatile"
                self._unstorable.add(key)
                self._hard_volatile.add(key)
            elif clock_volatile:
                self._cell_class[key] = "clock"
                self._unstorable.add(key)
        return item

    def remember(self, key, result):
        super().remember(key, result)
        if key not in self._formulas:
            return
        if isinstance(result, (ArrayValue, LambdaValue, EtaFunctionValue)) or result is OMITTED:
            self._unstorable.add(key)
            self._hard_volatile.add(key)
            return
        # Non-storable errors (e.g. caller time-budget timeouts, worker cap sentinel) are never kept.
        if isinstance(result, FormulaError) and not getattr(result, "storable", True):
            self._unstorable.add(key)
            self._hard_volatile.add(key)
            return

        rects = self._precedents.get(key, ())
        is_spill_error = isinstance(result, FormulaError) and result.code == "#SPILL!"
        is_spill_related = key in self.spills or key in self.spilled_cells or is_spill_error
        if is_spill_related:
            self._unstorable.add(key)
            self._hard_volatile.add(key)
            self.session_batch.append((key, result, rects, "volatile"))
            return

        if isinstance(result, FormulaError) and result.code not in STORABLE_ERRORS:
            self._unstorable.add(key)
            self._hard_volatile.add(key)
            return

        has_spill_dep = bool(
            self.spills and any(spill.intersects(*rect) for rect in rects for spill in self.spills.values())
        ) or bool(
            self.failed_spills
            and any(
                fs_sheet == rs and fr1 <= rr2 and rr1 <= fr2 and fc1 <= rc2 and rc1 <= fc2
                for rs, rr1, rc1, rr2, rc2 in rects
                for fs_sheet, fr1, fc1, fr2, fc2 in self.failed_spills.values()
            )
        )
        if has_spill_dep:
            self._unstorable.add(key)
            self._hard_volatile.add(key)
            self.session_batch.append((key, result, rects, "volatile"))
            return

        if key in self._unstorable or any(self._unstorable.intersects(*rect) for rect in rects):
            self._unstorable.add(key)
            own_class = self._cell_class.get(key)
            if own_class == "volatile" or any(self._hard_volatile.intersects(*rect) for rect in rects):
                kind = "volatile"
                self._hard_volatile.add(key)
            elif own_class == "clock":
                kind = "clock"
            else:
                kind = "dependent"
            self.session_batch.append((key, result, rects, kind))
            return

        self.batch.append((key, result, rects))


class StoreCalculator(CollectingCalculator):
    """CollectingCalculator that serves already-stored and session-local results.

    Streamed ranges fetch stored formula results of each 1,024-row band in one results_in call.
    Results taken from the store or session overlay are never put into batch.
    """

    _PREFETCH_CAP = 16_384

    def __init__(self, book, seconds=0.25, clock=None, *, use_session=True):
        from .engine import EngineError, stored_item, typed

        self._book = book
        self._store = book.store
        self._session = getattr(book, "session", None) if use_session else None
        self._unserved = book.unserved
        self._spill_unserved: set[tuple] = set()
        self._prefetched: dict[tuple, object] = {}

        if clock is None and self._session is not None:
            clock = self._session.current_clock()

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
            if self._session is not None and not self._book.distrusted:
                sess_rows = self._session.results_in_with_kind((target, r1, c1, r2, c2))
                if sess_rows:
                    if len(self._prefetched) + len(sess_rows) > self._PREFETCH_CAP:
                        self._prefetched.clear()
                    for skey, (sval, skind) in sess_rows.items():
                        self._prefetched[skey] = sval
                        self._unstorable.add(skey)
                        if skind in ("volatile", "overflow"):
                            self._hard_volatile.add(skey)
                        self._hydrate_session_spill(skey)
            yield from base_scan(target, r1, c1, r2, c2)

        sheet_order = getattr(book, "sheet_order", None)
        prepare_spills = getattr(book, "_prepare_sheet_spills", None)
        is_row_hidden = getattr(book, "is_row_hidden", None)
        resolve_name = getattr(book, "resolve_name", None)
        resolve_table = getattr(book, "resolve_table", None)
        super().__init__(
            read,
            resolve,
            seconds,
            clock=clock,
            scan=scan_with_store,
            decode=stored_item,
            sheet_order=sheet_order,
            prepare_spills=prepare_spills,
            fixed_arrays=getattr(book, "fixed_arrays", ()),
            is_row_hidden=is_row_hidden,
            resolve_name=resolve_name,
            resolve_table=resolve_table,
        )

    def _hydrate_session_spill(self, key):
        if self._session is None:
            return
        if key not in self.spills:
            srect = self._session.spill_rect(key)
            if srect is not None:
                self._record_spill(key, srect)
        if key not in self.failed_spills:
            frect = self._session.failed_spill_rect(key)
            if frect is not None:
                self.failed_spills[key] = frect

    def _record_spill(self, key, rect):
        super()._record_spill(key, rect)
        bounds = [(rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2)]
        affected = set()
        index = self._book.index
        if index is not None:
            affected.update(index.affected(bounds))
        if self._session is not None:
            affected.update(self._session.affected_rects(bounds))
        affected.discard(key)
        if affected:
            self._spill_unserved.update(affected)
            for dep in affected:
                self._prefetched.pop(dep, None)

    def remember(self, key, result):
        if key in self._spill_unserved:
            self._unstorable.add(key)
            self._hard_volatile.add(key)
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
            if self._session is not None:
                found, value, skind = self._session.result_with_kind(key)
                if found:
                    self._unstorable.add(key)
                    if skind in ("volatile", "overflow"):
                        self._hard_volatile.add(key)
                    self._hydrate_session_spill(key)
                    self.cache[key] = value
                    return value
        return super().result(key)


class TransactionalStoreCalculator(Calculator):
    """Calculator for transactional hook/macro reads that reuses verified stored results
    for formulas untouched by the transaction's uncommitted edits, and evaluates affected
    or pending formulas on demand without writing back to the store."""

    def __init__(self, book, seconds=0.25, *, clock=None, unserved=frozenset()):
        from .engine import EngineError, stored_item, typed

        self._store = book.store
        self._unserved = unserved
        self._spill_unserved: set[tuple] = set()
        self._book_index = book.index

        def resolve(name):
            try:
                return book.sheet(name)
            except EngineError as error:
                raise FormulaError("#REF!", "Referenced sheet does not exist") from error

        read = lambda s, r, c: typed(book.raw(s, r, c))
        prepare = lambda c, s: book._prepare_sheet_spills(c, s, transactional=True)
        super().__init__(
            read,
            resolve,
            seconds,
            clock=clock,
            scan=book.scan,
            decode=stored_item,
            sheet_order=book.sheet_order,
            prepare_spills=prepare,
            fixed_arrays=book.fixed_arrays,
            is_row_hidden=getattr(book, "is_row_hidden", None),
            resolve_name=getattr(book, "resolve_name", None),
            resolve_table=getattr(book, "resolve_table", None),
        )

    def _record_spill(self, key, rect):
        super()._record_spill(key, rect)
        if self._book_index is not None:
            affected = self._book_index.affected([(rect.sheet, rect.r1, rect.c1, rect.r2, rect.c2)])
            if affected:
                self._spill_unserved.update(affected)

    def result(self, key):
        if key in self.active:
            return FormulaError("#CYCLE!", "Circular reference")
        if key in self.cache:
            return self.cache[key]
        if key not in self._unserved and key not in self._spill_unserved:
            found, value = self._store.result(key)
            if found:
                self.cache[key] = value
                return value
        return super().result(key)
