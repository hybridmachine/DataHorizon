# SPDX-License-Identifier: GPL-3.0-only
"""Immutable 2D dynamic array values, conversion helpers, and Excel broadcasting."""

import math
from typing import Any, Callable, Iterable, Sequence

from .errors import CELL_ERRORS, FormulaError
from .refs import ReferenceValue, split_sheet_prefix

MAX_SPILL_CELLS = 65_536


class ArrayValue:
    """Immutable 2D spreadsheet array value wrapping a non-empty rectangular tuple of tuples."""

    __slots__ = ("rows",)

    def __init__(self, rows: Sequence[Sequence[Any]]):
        if not rows:
            raise FormulaError("#CALC!", "Empty array is not supported")
        materialized: list[tuple[Any, ...]] = []
        width: int | None = None
        for row in rows:
            row_tuple = tuple(row)
            if width is None:
                width = len(row_tuple)
                if width == 0:
                    raise FormulaError("#CALC!", "Empty array is not supported")
            elif len(row_tuple) != width:
                raise FormulaError("#VALUE!", "Array rows must have equal length")
            for elem in row_tuple:
                if isinstance(elem, ArrayValue):
                    raise FormulaError("#CALC!", "Nested arrays are not supported")
            materialized.append(row_tuple)
        height = len(materialized)
        assert width is not None
        if height * width > MAX_SPILL_CELLS:
            raise FormulaError(
                "#LIMIT!",
                f"Array size {height}x{width} exceeds maximum of {MAX_SPILL_CELLS:,} cells",
            )
        object.__setattr__(self, "rows", tuple(materialized))

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("ArrayValue is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("ArrayValue is immutable")

    @property
    def height(self) -> int:
        return len(self.rows)

    @property
    def width(self) -> int:
        return len(self.rows[0])

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.rows), len(self.rows[0]))

    @property
    def size(self) -> int:
        return len(self.rows) * len(self.rows[0])

    @property
    def is_scalar(self) -> bool:
        return len(self.rows) == 1 and len(self.rows[0]) == 1

    @property
    def top_left(self) -> Any:
        return self.rows[0][0]

    def iter_flat(self):
        for row in self.rows:
            yield from row

    def get(self, r: int, c: int) -> Any:
        return self.rows[r][c]

    def map_scalar(
        self,
        fn: Callable[[Any], Any],
        check: Callable[[], None] | None = None,
        *,
        pass_errors: bool = False,
    ) -> "ArrayValue":
        return broadcast_map((self,), lambda v: fn(v), check=check, pass_errors=pass_errors)

    def fit(self, height: int, width: int, *, check=None) -> "ArrayValue":
        """Project into a fixed result area, clipping excess and padding short axes."""
        broadcast_shapes(((height, width),))
        return _expand_array(self, height, width, check=check)

    def broadcast(
        self,
        other: Any,
        check: Callable[[], None] | None = None,
    ) -> tuple["ArrayValue", "ArrayValue"]:
        """Broadcast self and other (ArrayValue or scalar) to their common Excel broadcast shape."""
        right = other if isinstance(other, ArrayValue) else ArrayValue(((other,),))
        out_h, out_w = broadcast_shapes((self.shape, right.shape))
        left_out = _expand_array(self, out_h, out_w, check=check)
        right_out = _expand_array(right, out_h, out_w, check=check)
        return left_out, right_out

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ArrayValue):
            return NotImplemented
        return self.rows == other.rows

    def __repr__(self) -> str:
        return f"ArrayValue({self.rows!r})"


def _expand_array(
    arr: ArrayValue,
    out_h: int,
    out_w: int,
    *,
    check: Callable[[], None] | None = None,
) -> ArrayValue:
    h, w = arr.height, arr.width
    if h == out_h and w == out_w:
        return arr
    missing = FormulaError("#N/A")  # Not one for all calls: an error that is raised keeps the frames it passed.
    rows_out: list[tuple[Any, ...]] = []
    for r in range(out_h):
        if check is not None and r % 64 == 0:
            check()
        if h == 1:
            src_row = arr.rows[0]
        elif r < h:
            src_row = arr.rows[r]
        else:
            src_row = None
        if src_row is None:
            rows_out.append((missing,) * out_w)
        elif w == 1:
            rows_out.append((src_row[0],) * out_w)
        elif w >= out_w:
            rows_out.append(src_row[:out_w])
        else:
            rows_out.append(src_row + (missing,) * (out_w - w))
    return ArrayValue(rows_out)


def broadcast_shapes(shapes: Sequence[tuple[int, int]]) -> tuple[int, int]:
    """Compute Excel broadcast output shape (max_h, max_w), rejecting empty or oversized shapes."""
    if not shapes:
        raise FormulaError("#CALC!", "Empty array is not supported")
    out_h = 0
    out_w = 0
    for h, w in shapes:
        if h <= 0 or w <= 0:
            raise FormulaError("#CALC!", "Empty array is not supported")
        if h > out_h:
            out_h = h
        if w > out_w:
            out_w = w
    if out_h * out_w > MAX_SPILL_CELLS:
        raise FormulaError(
            "#LIMIT!",
            f"Broadcast array size {out_h}x{out_w} exceeds maximum of {MAX_SPILL_CELLS:,} cells",
        )
    return out_h, out_w


def broadcast_map(
    arrays: Sequence[ArrayValue],
    fn: Callable[..., Any],
    check: Callable[[], None] | None = None,
    *,
    pass_errors: bool = False,
) -> ArrayValue:
    """Broadcast arrays according to Excel rules and apply fn element-wise.

    Non-unit dimension mismatches fill FormulaError("#N/A") at out-of-bounds positions.
    When pass_errors is False (default), any CELL_ERRORS element propagates directly
    into the output cell without calling fn; #CYCLE! and #LIMIT! always raise.
    When pass_errors is True, CELL_ERRORS elements are passed to fn (needed by
    error-inspecting functions such as ISERROR, ISNA, IFERROR, and TYPE).
    """
    if not arrays:
        raise FormulaError("#CALC!", "Empty array is not supported")
    coerced = [a if isinstance(a, ArrayValue) else ArrayValue(((a,),)) for a in arrays]
    out_h, out_w = broadcast_shapes([a.shape for a in coerced])
    dims = [(a.height, a.width, a.rows) for a in coerced]

    missing = FormulaError("#N/A")
    out_rows: list[tuple[Any, ...]] = []
    steps = 0
    for r in range(out_h):
        row_vals: list[Any] = []
        for c in range(out_w):
            steps += 1
            if check is not None and steps % 64 == 1:
                check()
            args_at: list[Any] = []
            first_error: FormulaError | None = None
            for h, w, rows in dims:
                if h == 1:
                    rr = 0
                elif r < h:
                    rr = r
                else:
                    rr = -1
                if rr < 0:
                    elem: Any = missing
                elif w == 1:
                    elem = rows[rr][0]
                elif c < w:
                    elem = rows[rr][c]
                else:
                    elem = missing
                if isinstance(elem, FormulaError):
                    if elem.code not in CELL_ERRORS:
                        raise elem
                    if first_error is None:
                        first_error = elem
                args_at.append(elem)

            if not pass_errors and first_error is not None:
                row_vals.append(first_error)
                continue

            try:
                val = fn(*args_at)
            except OverflowError:
                val = FormulaError("#NUM!", "Numeric overflow")
            except FormulaError as err:
                if err.code not in CELL_ERRORS:
                    raise
                val = err

            if isinstance(val, ArrayValue):
                raise FormulaError("#CALC!", "Nested arrays are not supported")
            if type(val) is float:
                if not math.isfinite(val):
                    val = FormulaError("#NUM!", "Non-finite result")
                elif val == 0.0:
                    val = 0.0
            row_vals.append(val)
        out_rows.append(tuple(row_vals))
    return ArrayValue(out_rows)


def from_values_1d(values: Iterable[Any], horizontal: bool = False) -> ArrayValue:
    """Create a 1xN (horizontal=True) or Nx1 (horizontal=False) ArrayValue from a 1D iterable."""
    items = tuple(values)
    if not items:
        raise FormulaError("#CALC!", "Empty array is not supported")
    if horizontal:
        return ArrayValue((items,))
    return ArrayValue(tuple((v,) for v in items))


def _scope_to_array(calc, scope: tuple[str, int, int, int, int]) -> ArrayValue:
    """Materialize a rectangular range scope into an ArrayValue, preserving cell errors."""
    _, r1, c1, r2, c2 = scope
    height = r2 - r1 + 1
    width = c2 - c1 + 1
    if height <= 0 or width <= 0:
        raise FormulaError("#CALC!", "Empty array is not supported")
    if height * width > MAX_SPILL_CELLS:
        raise FormulaError(
            "#LIMIT!",
            f"Array size {height}x{width} exceeds maximum of {MAX_SPILL_CELLS:,} cells",
        )
    calc.check()
    grid: list[list[Any]] = [[None] * width for _ in range(height)]
    for found_row, found_col, val in calc.stored(scope, errors=True):
        grid[found_row - r1][found_col - c1] = val
    calc.check()
    return ArrayValue(tuple(tuple(row) for row in grid))


def value_to_array(calc, value: Any) -> ArrayValue:
    """Convert an ArrayValue, RangeValue, ReferenceValue, or scalar into an ArrayValue."""
    if isinstance(value, ArrayValue):
        return value
    if hasattr(value, "scope") and isinstance(value, list):
        return _scope_to_array(calc, value.scope)
    if isinstance(value, ReferenceValue):
        if len(value.areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area reference cannot be converted to an array")
        return _scope_to_array(calc, value.areas[0])
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return ArrayValue(((value,),))
    return ArrayValue(((value,),))


def to_array(calc, node: tuple, sheet: str) -> ArrayValue:
    """Evaluate an AST node into an ArrayValue, preserving per-cell errors in ranges."""
    calc.check()
    kind = node[0]
    # Propagate an explicit array argument through operators, e.g. the mask
    # in FILTER(data, B1:B3>10). Function calls still choose which arguments
    # are arrays. @ and # keep their reference semantics in the evaluator.
    if kind == "binary":
        left = to_array(calc, node[2], sheet)
        right = to_array(calc, node[3], sheet)
        return broadcast_map((left, right), lambda a, b: calc._apply_binary(node[1], a, b), check=calc.check)
    if kind == "unary" and node[1] in ("+", "-", "%"):
        operand = to_array(calc, node[2], sheet)
        return operand.map_scalar(lambda v: calc._apply_unary(node[1], v), check=calc.check)
    if kind in ("range", "union", "intersect"):
        areas = calc.resolve_areas(node, sheet)
        if len(areas) != 1:
            raise FormulaError("#VALUE!", "Multi-area reference cannot be converted to an array")
        return _scope_to_array(calc, areas[0])
    if kind == "ref":
        if split_sheet_prefix(node[1])[1] is not None:
            raise FormulaError("#VALUE!", "3D reference cannot be converted to an array")
        try:
            val = calc.cell(*calc.reference(node[1], sheet))
        except FormulaError as err:
            if err.code not in CELL_ERRORS:
                raise
            val = err
        return ArrayValue(((val,),))
    try:
        val = calc.evaluate(node, sheet)
    except FormulaError as err:
        if err.code not in CELL_ERRORS:
            raise
        return ArrayValue(((err,),))
    return value_to_array(calc, val)
