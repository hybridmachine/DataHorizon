# SPDX-License-Identifier: GPL-3.0-only
"""Dynamic array spill geometry, obstruction checks, and A1# spill reference resolution."""

from dataclasses import dataclass
from typing import Any

from .arrays import ArrayValue
from .errors import FormulaError
from .refs import MAX_COLS, MAX_ROWS


@dataclass(frozen=True)
class SpillRect:
    """Rectangular region occupied by a dynamic array formula anchored at (r1, c1)."""

    sheet: str
    r1: int
    c1: int
    r2: int
    c2: int
    array: ArrayValue

    def contains(self, sheet: str, row: int, col: int) -> bool:
        return self.sheet == sheet and self.r1 <= row <= self.r2 and self.c1 <= col <= self.c2

    def intersects(self, sheet: str, r1: int, c1: int, r2: int, c2: int) -> bool:
        return (
            self.sheet == sheet
            and self.r1 <= r2
            and r1 <= self.r2
            and self.c1 <= c2
            and c1 <= self.c2
        )

    def value_at(self, row: int, col: int) -> Any:
        return self.array.rows[row - self.r1][col - self.c1]


def _is_nonempty_cell(item: Any) -> bool:
    """Return True if a stored cell item holds non-empty content that blocks spilling."""
    if item is None:
        return False
    kind = item.get("kind")
    if kind in ("blank", "null"):
        return False
    if kind == "auto" and item.get("source", "") == "":
        return False
    return True


def compute_spill(
    calc,
    sheet: str,
    anchor_row: int,
    anchor_col: int,
    array: ArrayValue,
) -> SpillRect:
    """Validate bounds and obstruction for spilling ``array`` at ``(sheet, anchor_row, anchor_col)``."""
    h, w = array.height, array.width
    r2 = anchor_row + h - 1
    c2 = anchor_col + w - 1
    if r2 > MAX_ROWS or c2 > MAX_COLS:
        raise FormulaError("#SPILL!", "Spill range extends beyond the grid")

    anchor = (sheet, anchor_row, anchor_col)

    # Check stored cells in the destination rectangle excluding the anchor cell.
    if calc.scan is not None:
        seen = 0
        for row, col, stored in calc.scanned(sheet, anchor_row, anchor_col, r2, c2):
            seen += 1
            if seen % 64 == 0:
                calc.check()
            if row == anchor_row and col == anchor_col:
                continue
            item = calc.decode(stored)
            if _is_nonempty_cell(item):
                raise FormulaError("#SPILL!", "Spill range is obstructed")
    else:
        steps = 0
        for row in range(anchor_row, r2 + 1):
            for col in range(anchor_col, c2 + 1):
                steps += 1
                if steps % 64 == 0:
                    calc.check()
                if row == anchor_row and col == anchor_col:
                    continue
                item = calc.read(sheet, row, col)
                if _is_nonempty_cell(item):
                    raise FormulaError("#SPILL!", "Spill range is obstructed")

    # Check for conflicts with any existing recorded spills.
    for other_anchor, other_rect in calc.spills.items():
        if other_anchor == anchor:
            continue
        if other_rect.intersects(sheet, anchor_row, anchor_col, r2, c2):
            raise FormulaError("#SPILL!", "Spill range is obstructed")

    return SpillRect(sheet, anchor_row, anchor_col, r2, c2, array)


def resolve_spill_ref(calc, sheet: str, row: int, col: int) -> ArrayValue:
    """Evaluate ``(sheet, row, col)`` and return its spilled ArrayValue (or 1x1 scalar wrapper)."""
    val = calc.cell(sheet, row, col)
    rect = calc.spills.get((sheet, row, col))
    if rect is not None:
        return rect.array
    return ArrayValue(((val,),))
