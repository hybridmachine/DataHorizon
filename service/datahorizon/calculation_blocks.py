# SPDX-License-Identifier: GPL-3.0-only
"""Reads of single cells answered from blocks of 64 rows of one column, for the short life of one calculation reader."""
from collections import OrderedDict
from contextlib import closing
import sqlite3

from .calculation_store import BLOCK_ROWS

# Bytes that a block uses for a cell besides the characters of its text: the row number, the payload, the dictionary
# entry and the headers of three strings. Measured with tracemalloc on Python 3.14: at most 293.
CELL_BYTES = 304
SEEKS = ",".join("?" * BLOCK_ROWS)  # One seek for each row. A scan would also visit the columns beside the one read.


class Unloadable(Exception):
    """A row of the block cannot be read. Only a read of that one cell may report it."""


def block_rows(db, sql, parameters):
    """Yield (row, payload, size) for the rows of a statement that selects the row and three more columns.

    The size is the memory that the cached cell uses. The statement is closed when the generator is."""
    with closing(db.execute(sql, parameters)) as rows:
        try:
            for row, first, second, third in rows:
                size = CELL_BYTES
                for value in (first, second, third):
                    if type(value) is str:
                        size += len(value) if value.isascii() else 4 * len(value)
                    elif type(value) is bytes:
                        size += len(value)
                yield row, (first, second, third), size
        except sqlite3.OperationalError as error:
            # Text that is not UTF-8 fails in Python and has no SQLite code, unlike an interrupt or a lock.
            if hasattr(error, "sqlite_errorcode"):
                raise
            raise Unloadable from error


class BlockCache:
    """Payloads of cells by coordinate, loaded for BLOCK_ROWS rows of a column at the second read in those rows.

    What was loaded is never read again, so a cache must not live longer than one batch of the worker: the
    publication of a batch checks that nothing changed since before its reader was opened. ``load(sheet, col, first_row,
    last_row)`` is a generator of (row, payload, size). It is exhausted or closed before ``get`` returns, so no
    statement stays open while a formula is evaluated. When a block is over the limit, or was dropped for a block used
    later, its cells are read singly from then on: loading it for each few reads would cost more.

    A load costs about as much as 13 single reads. With ``enabled`` False every cell is read singly."""

    MAX_KNOWN = 8192  # Each takes about 120 bytes. One formula can read hundreds of blocks.

    def __init__(self, load, *, max_bytes=131_072, max_blocks=256):
        self._load, self._max_bytes, self._max_blocks = load, max_bytes, max_blocks
        self._blocks: OrderedDict[tuple, dict] = OrderedDict()  # The block used longest ago is first.
        self._loadable: dict[tuple, bool] = {}  # Blocks read before: whether the next read may load them
        self.enabled = True

    def get(self, sheet, row, col, single):
        """The payload of a cell, or None without one. ``single()`` reads just this cell."""
        if not self.enabled:
            return single()
        key = sheet, col, (row - 1) // BLOCK_ROWS
        cells = self._blocks.get(key)
        if cells is not None:
            self._blocks.move_to_end(key)
            return cells.get(row)
        loadable = self._loadable.get(key)
        if loadable is None and len(self._loadable) >= self.MAX_KNOWN:
            self._loadable.clear()  # At worst a block that was dropped is loaded again.
        self._loadable[key] = loadable is None
        if loadable:
            cells = self._read_block(*key)
            if cells is not None:
                self._blocks[key] = cells
                if len(self._blocks) > self._max_blocks:
                    self._blocks.popitem(last=False)
                return cells.get(row)
        return single()

    def release(self):
        """Forget all blocks and read every cell singly from now on."""
        self.enabled = False
        self._blocks.clear()
        self._loadable.clear()

    def _read_block(self, sheet, col, number):
        """The cells of a block, or None when it is over the limit or cannot be read as a whole."""
        cells, used = {}, 0
        first = number * BLOCK_ROWS + 1
        with closing(self._load(sheet, col, first, first + BLOCK_ROWS - 1)) as rows:
            try:
                for row, payload, size in rows:
                    used += size
                    if used > self._max_bytes:
                        return None
                    cells[row] = payload
            except Unloadable:
                return None
        return cells
