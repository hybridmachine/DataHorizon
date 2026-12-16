# SPDX-License-Identifier: GPL-3.0-only
"""Compact in-memory dependents index with centered interval-tree range lookup."""

from .calculation_store import BLOCK_ROWS

STORED_FORMULA_LIMIT = 140_000  # fixed by stage 3 I1: ~453 B/formula (~60.5 MiB at cap, inside 64 MiB allowance)
_WIDE_COLS = 16  # ranges narrower than this are filed per column; wider ones per sheet

_COL_MASK = 0x7FFF
_ROW_SHIFT = 15
_ROW_MASK = 0x1FFFFF
_SHEET_SHIFT = 36


def _pack(snum: int, row: int, col: int) -> int:
    return (snum << _SHEET_SHIFT) | (row << _ROW_SHIFT) | col


def _unpack(packed: int) -> tuple[int, int, int]:
    return packed >> _SHEET_SHIFT, (packed >> _ROW_SHIFT) & _ROW_MASK, packed & _COL_MASK


class _PointOffsets:
    """Shared forward links for repeated point references in a filled column."""
    __slots__ = ("offsets",)

    def __init__(self, offsets):
        self.offsets = offsets


def _absolute_edges(reader, edges):
    if isinstance(edges, _PointOffsets):
        return tuple(reader + offset for offset in edges.offsets)
    return edges


class _IntervalNode:
    __slots__ = ("mid", "by_start", "by_end", "left", "right")

    def __init__(self, mid: int, by_start: list, by_end: list, left, right):
        self.mid = mid
        self.by_start = by_start
        self.by_end = by_end
        self.left = left
        self.right = right


def _build_interval_tree(items: list) -> _IntervalNode | None:
    """Build a centered interval tree from items = [(r1, r2, payload), ...]."""
    if not items:
        return None
    # Median of interval endpoints balances the tree.
    endpoints = []
    for r1, r2, _ in items:
        endpoints.append(r1)
        endpoints.append(r2)
    endpoints.sort()
    mid = endpoints[len(endpoints) // 2]

    left_items = []
    right_items = []
    center = []
    for item in items:
        if item[1] < mid:
            left_items.append(item)
        elif item[0] > mid:
            right_items.append(item)
        else:
            center.append(item)

    by_start = sorted(center, key=lambda x: x[0])
    by_end = sorted(center, key=lambda x: x[1], reverse=True)
    return _IntervalNode(
        mid,
        by_start,
        by_end,
        _build_interval_tree(left_items),
        _build_interval_tree(right_items),
    )


class _ColumnTree:
    """Intervals in one (sheet, col): dict[(r1, r2), set[packed_reader]] + lazy centered interval tree."""
    __slots__ = ("ranges", "tree")

    def __init__(self):
        self.ranges: dict[tuple[int, int], set[int]] = {}
        self.tree: _IntervalNode | None = None

    def add(self, r1: int, r2: int, reader: int) -> None:
        span = (r1, r2)
        readers = self.ranges.get(span)
        if readers is None:
            self.ranges[span] = {reader}
            self.tree = None
        else:
            readers.add(reader)

    def remove(self, r1: int, r2: int, reader: int) -> bool:
        span = (r1, r2)
        readers = self.ranges.get(span)
        if readers is not None:
            readers.discard(reader)
            if not readers:
                del self.ranges[span]
                self.tree = None
        return not self.ranges

    def ensure_tree(self) -> _IntervalNode | None:
        if self.tree is None and self.ranges:
            self.tree = _build_interval_tree([(r1, r2, readers) for (r1, r2), readers in self.ranges.items()])
        return self.tree


class _WideTree:
    """Wide rectangles (>= _WIDE_COLS columns) on one sheet, indexed by row interval."""
    __slots__ = ("ranges", "tree")

    def __init__(self):
        self.ranges: dict[tuple[int, int, int, int], set[int]] = {}
        self.tree: _IntervalNode | None = None

    def add(self, r1: int, c1: int, r2: int, c2: int, reader: int) -> None:
        rect = (r1, c1, r2, c2)
        readers = self.ranges.get(rect)
        if readers is None:
            self.ranges[rect] = {reader}
            self.tree = None
        else:
            readers.add(reader)

    def remove(self, r1: int, c1: int, r2: int, c2: int, reader: int) -> bool:
        rect = (r1, c1, r2, c2)
        readers = self.ranges.get(rect)
        if readers is not None:
            readers.discard(reader)
            if not readers:
                del self.ranges[rect]
                self.tree = None
        return not self.ranges

    def ensure_tree(self) -> _IntervalNode | None:
        if self.tree is None and self.ranges:
            self.tree = _build_interval_tree(
                [(r1, r2, (c1, c2, readers)) for (r1, c1, r2, c2), readers in self.ranges.items()]
            )
        return self.tree


class DependentsIndex:
    """In-memory reverse dependency index over integer-packed cell keys and interval trees."""

    def __init__(self, precedents=()):
        self._sheet_to_num: dict[str, int] = {}
        self._num_to_sheet: list[str] = []
        # packed formula key -> tuple of packed single-cell int or (p_snum, r1, c1, r2, c2)
        self._edges: dict[int, tuple | _PointOffsets] = {}
        self._last_points = _PointOffsets(())
        # snum -> row block -> packed target cell -> one reader or a set.
        # Point and rectangle queries share the same sparse buckets.
        self._single_by_block: dict[int, dict[int, dict[int, int | set[int]]]] = {}
        # snum -> col -> _ColumnTree
        self._col_trees: dict[int, dict[int, _ColumnTree]] = {}
        # snum -> _WideTree
        self._wide_trees: dict[int, _WideTree] = {}
        self.checks = 0

        if precedents:
            cur_key = None
            cur_rects = []
            for key, rect in precedents:
                if key == cur_key:
                    cur_rects.append(rect)
                else:
                    if cur_key is not None:
                        self._merge_link(cur_key, cur_rects)
                    cur_key = key
                    cur_rects = [rect]
            if cur_key is not None:
                self._merge_link(cur_key, cur_rects)

    def _remember(self, reader, edges):
        # Reuse just the last pattern. Irregular references keep the absolute
        # keys shared with the reverse buckets, without a second lookup table.
        if len(edges) == 2 and type(edges[0]) is int and type(edges[1]) is int:
            offsets = (edges[0] - reader, edges[1] - reader)
        elif len(edges) == 1 and type(edges[0]) is int:
            offsets = (edges[0] - reader,)
        else:
            self._edges[reader] = edges
            return
        if offsets == self._last_points.offsets:
            self._edges[reader] = self._last_points
        else:
            self._last_points = _PointOffsets(offsets)
            self._edges[reader] = edges

    def _merge_link(self, key, rectangles) -> None:
        """Fast path for bulk loading: link if unseen, otherwise append to existing rectangles."""
        snum = self._sheet_num(key[0])
        packed_key = _pack(snum, key[1], key[2])
        if packed_key not in self._edges:
            # Most stored formulas in a running total read one or two cells.
            # During initial load those readers have no old edges to unlink.
            # Keep the row for the block index instead of unpacking it again.
            if len(rectangles) <= 2 and all(r == end and c == right for _, r, c, end, right in rectangles):
                edges = []
                for sheet, row, col, _, _ in rectangles:
                    ps = self._sheet_num(sheet)
                    target = _pack(ps, row, col)
                    if target not in edges:
                        self._add_single(target, packed_key, ps, row)
                        edges.append(target)
                self._remember(packed_key, tuple(edges))
            else:
                self.link(key, rectangles)
            return
        # Unsorted input repeated an earlier key: reconstruct existing + new rectangles.
        existing = []
        for edge in _absolute_edges(packed_key, self._edges[packed_key]):
            if type(edge) is int:
                ps, r, c = _unpack(edge)
                existing.append((self._num_to_sheet[ps], r, c, r, c))
            else:
                ps, r1, c1, r2, c2 = edge
                existing.append((self._num_to_sheet[ps], r1, c1, r2, c2))
        existing.extend(rectangles)
        self.link(key, existing)

    def _sheet_num(self, sheet_id: str) -> int:
        num = self._sheet_to_num.get(sheet_id)
        if num is None:
            num = len(self._num_to_sheet)
            self._sheet_to_num[sheet_id] = num
            self._num_to_sheet.append(sheet_id)
        return num

    def _add_single(self, target: int, reader: int, p_snum: int, row: int) -> None:
        by_block = self._single_by_block.get(p_snum)
        if by_block is None:
            by_block = {}
            self._single_by_block[p_snum] = by_block
        blk = (row - 1) // BLOCK_ROWS
        bucket = by_block.get(blk)
        if bucket is None:
            by_block[blk] = {target: reader}
            return
        existing = bucket.get(target)
        if existing is None:
            bucket[target] = reader
        elif type(existing) is int:
            if existing != reader:
                bucket[target] = {existing, reader}
        else:
            existing.add(reader)

    def _remove_single(self, target: int, reader: int) -> None:
        p_snum, row, _ = _unpack(target)
        by_block = self._single_by_block[p_snum]
        blk = (row - 1) // BLOCK_ROWS
        bucket = by_block[blk]
        existing = bucket[target]
        if type(existing) is int:
            del bucket[target]
            if not bucket:
                del by_block[blk]
                if not by_block:
                    del self._single_by_block[p_snum]
        else:
            existing.remove(reader)
            if len(existing) == 1:
                bucket[target] = next(iter(existing))

    def link(self, key, rectangles) -> None:
        """Replace key's precedent rectangles."""
        snum = self._sheet_num(key[0])
        packed_key = _pack(snum, key[1], key[2])
        encoded = []
        seen = set()
        for p_sheet, r1, c1, r2, c2 in rectangles:
            p_snum = self._sheet_num(p_sheet)
            if r1 == r2 and c1 == c2:
                edge = _pack(p_snum, r1, c1)
            else:
                edge = (p_snum, r1, c1, r2, c2)
            if edge not in seen:
                seen.add(edge)
                encoded.append(edge)
        new_edges = tuple(encoded)
        old_edges = _absolute_edges(packed_key, self._edges.get(packed_key))
        if old_edges is not None:
            if old_edges == new_edges:
                return
            self._unlink_packed(packed_key, old_edges)
        self._remember(packed_key, new_edges)
        for edge in new_edges:
            if type(edge) is int:
                p_snum, row, _ = _unpack(edge)
                self._add_single(edge, packed_key, p_snum, row)
            else:
                p_snum, r1, c1, r2, c2 = edge
                if c2 - c1 < _WIDE_COLS:
                    cols = self._col_trees.get(p_snum)
                    if cols is None:
                        cols = {}
                        self._col_trees[p_snum] = cols
                    for col in range(c1, c2 + 1):
                        ct = cols.get(col)
                        if ct is None:
                            ct = _ColumnTree()
                            cols[col] = ct
                        ct.add(r1, r2, packed_key)
                else:
                    wt = self._wide_trees.get(p_snum)
                    if wt is None:
                        wt = _WideTree()
                        self._wide_trees[p_snum] = wt
                    wt.add(r1, c1, r2, c2, packed_key)

    def _unlink_packed(self, packed_key: int, old_edges: tuple) -> None:
        for edge in old_edges:
            if type(edge) is int:
                self._remove_single(edge, packed_key)
            else:
                p_snum, r1, c1, r2, c2 = edge
                if c2 - c1 < _WIDE_COLS:
                    cols = self._col_trees.get(p_snum)
                    if cols is not None:
                        for col in range(c1, c2 + 1):
                            ct = cols.get(col)
                            if ct is not None and ct.remove(r1, r2, packed_key):
                                del cols[col]
                        if not cols:
                            del self._col_trees[p_snum]
                else:
                    wt = self._wide_trees.get(p_snum)
                    if wt is not None and wt.remove(r1, c1, r2, c2, packed_key):
                        del self._wide_trees[p_snum]

    def unlink(self, key) -> None:
        snum = self._sheet_to_num.get(key[0])
        if snum is None:
            return
        packed_key = _pack(snum, key[1], key[2])
        old_edges = self._edges.pop(packed_key, None)
        if old_edges is not None:
            self._unlink_packed(packed_key, _absolute_edges(packed_key, old_edges))

    def __len__(self) -> int:
        return len(self._edges)

    def has_readers_on(self, sheet_id: str) -> bool:
        """Whether any indexed formula reads a cell or a range on this sheet."""
        sheet = self._sheet_to_num.get(sheet_id)
        return sheet in self._single_by_block or sheet in self._col_trees or sheet in self._wide_trees

    def __contains__(self, key) -> bool:
        snum = self._sheet_to_num.get(key[0])
        if snum is None:
            return False
        return _pack(snum, key[1], key[2]) in self._edges

    def _query_col_tree(self, root: _IntervalNode | None, q_r1: int, q_r2: int, left_done: dict, right_done: dict, emit) -> None:
        """Query a column's centered interval tree for [q_r1, q_r2], skipping intervals already emitted in this call."""
        stack = [root] if root is not None else []
        checks = 0
        while stack:
            node = stack.pop()
            checks += 1
            mid = node.mid
            if q_r1 <= mid <= q_r2:
                by_start = node.by_start
                start_idx = left_done.get(node, 0)
                n = len(by_start)
                if start_idx < n:
                    for i in range(start_idx, n):
                        checks += 1
                        emit(by_start[i][2])
                    left_done[node] = n
                    right_done[node] = n
                if node.left is not None:
                    stack.append(node.left)
                if node.right is not None:
                    stack.append(node.right)
            elif q_r2 < mid:
                by_start = node.by_start
                idx = left_done.get(node, 0)
                n = len(by_start)
                while idx < n:
                    checks += 1
                    item = by_start[idx]
                    if item[0] > q_r2:
                        break
                    emit(item[2])
                    idx += 1
                left_done[node] = idx
                if node.left is not None:
                    stack.append(node.left)
            else:
                # q_r1 > mid
                by_end = node.by_end
                idx = right_done.get(node, 0)
                n = len(by_end)
                while idx < n:
                    checks += 1
                    item = by_end[idx]
                    if item[1] < q_r1:
                        break
                    emit(item[2])
                    idx += 1
                right_done[node] = idx
                if node.right is not None:
                    stack.append(node.right)
        self.checks += checks

    def _query_wide_tree(self, root: _IntervalNode | None, q_r1: int, q_c1: int, q_r2: int, q_c2: int, emit) -> None:
        stack = [root] if root is not None else []
        checks = 0
        while stack:
            node = stack.pop()
            checks += 1
            mid = node.mid
            if q_r1 <= mid <= q_r2:
                for _, _, (c1, c2, readers) in node.by_start:
                    checks += 1
                    if c1 <= q_c2 and q_c1 <= c2:
                        emit(readers)
                if node.left is not None:
                    stack.append(node.left)
                if node.right is not None:
                    stack.append(node.right)
            elif q_r2 < mid:
                for r1, _, (c1, c2, readers) in node.by_start:
                    checks += 1
                    if r1 > q_r2:
                        break
                    if c1 <= q_c2 and q_c1 <= c2:
                        emit(readers)
                if node.left is not None:
                    stack.append(node.left)
            else:
                for _, r2, (c1, c2, readers) in node.by_end:
                    checks += 1
                    if r2 < q_r1:
                        break
                    if c1 <= q_c2 and q_c1 <= c2:
                        emit(readers)
                if node.right is not None:
                    stack.append(node.right)
        self.checks += checks

    def affected(self, rectangles) -> set:
        """Every formula with a precedent rectangle meeting one of rectangles, and their readers, transitively."""
        affected_packed: set[int] = set()
        frontier: list[int] = []
        left_done: dict[_IntervalNode, int] = {}
        right_done: dict[_IntervalNode, int] = {}

        def emit_readers(readers) -> None:
            if type(readers) is int:
                if readers not in affected_packed:
                    affected_packed.add(readers)
                    frontier.append(readers)
            else:
                for reader in readers:
                    if reader not in affected_packed:
                        affected_packed.add(reader)
                        frontier.append(reader)

        def query_rect(snum: int, r1: int, c1: int, r2: int, c2: int) -> None:
            # 1. Single-cell precedents
            by_block = self._single_by_block.get(snum)
            if by_block:
                b1 = (r1 - 1) // BLOCK_ROWS
                if r1 == r2 and c1 == c2:
                    bucket = by_block.get(b1)
                    if bucket:
                        readers = bucket.get(_pack(snum, r1, c1))
                        if readers is not None:
                            emit_readers(readers)
                else:
                    b2 = (r2 - 1) // BLOCK_ROWS
                    if b2 - b1 + 1 <= len(by_block):
                        blks = range(b1, b2 + 1)
                    else:
                        blks = [b for b in by_block if b1 <= b <= b2]
                    for blk in blks:
                        bucket = by_block.get(blk)
                        if not bucket:
                            continue
                        for target, readers in bucket.items():
                            _, tr, tc = _unpack(target)
                            if r1 <= tr <= r2 and c1 <= tc <= c2:
                                emit_readers(readers)

            # 2. Narrow per-column range trees
            cols = self._col_trees.get(snum)
            if cols:
                if c1 == c2:
                    ct = cols.get(c1)
                    if ct is not None:
                        self._query_col_tree(ct.ensure_tree(), r1, r2, left_done, right_done, emit_readers)
                else:
                    if c2 - c1 + 1 <= len(cols):
                        col_iter = range(c1, c2 + 1)
                    else:
                        col_iter = [col for col in cols if c1 <= col <= c2]
                    for col in col_iter:
                        ct = cols.get(col)
                        if ct is not None:
                            self._query_col_tree(ct.ensure_tree(), r1, r2, left_done, right_done, emit_readers)

            # 3. Wide per-sheet range tree
            wt = self._wide_trees.get(snum)
            if wt is not None:
                self._query_wide_tree(wt.ensure_tree(), r1, c1, r2, c2, emit_readers)

        for sheet_id, r1, c1, r2, c2 in rectangles:
            snum = self._sheet_to_num.get(sheet_id)
            if snum is None:
                continue
            query_rect(snum, r1, c1, r2, c2)

        single = self._single_by_block
        col_trees = self._col_trees
        wide_trees = self._wide_trees
        while frontier:
            cell = frontier.pop()
            snum = cell >> _SHEET_SHIFT
            row = (cell >> _ROW_SHIFT) & _ROW_MASK
            col = cell & _COL_MASK
            by_block = single.get(snum)
            if by_block:
                bucket = by_block.get((row - 1) // BLOCK_ROWS)
                if bucket:
                    readers = bucket.get(cell)
                    if readers is not None:
                        emit_readers(readers)
            cols = col_trees.get(snum)
            if cols is not None:
                ct = cols.get(col)
                if ct is not None:
                    self._query_col_tree(ct.ensure_tree(), row, row, left_done, right_done, emit_readers)
            wt = wide_trees.get(snum)
            if wt is not None:
                self._query_wide_tree(wt.ensure_tree(), row, col, row, col, emit_readers)

        num_to_sheet = self._num_to_sheet
        return {
            (num_to_sheet[p >> _SHEET_SHIFT], (p >> _ROW_SHIFT) & _ROW_MASK, p & _COL_MASK)
            for p in affected_packed
        }
