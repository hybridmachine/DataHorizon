# SPDX-License-Identifier: GPL-3.0-only
"""Excel matrix algebra and array statistics/regression functions (11 functions).

Matrix / Linear Algebra (5):
    MDETERM, MINVERSE, MMULT, MUNIT, TRANSPOSE

Array Statistics & Regression (6):
    FREQUENCY, MODE.MULT, LINEST, LOGEST, TREND, GROWTH
"""

from bisect import bisect_left
import math
from typing import Any

from ..temporal import Temporal, to_serial
from .arrays import MAX_SPILL_CELLS, ArrayValue, from_values_1d, to_array
from .coercion import iter_numbers, to_bool, to_number
from .errors import FormulaError
from .registry import register_function

_MAX_MATRIX_DIM = 256


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _finite(value: float, message: str = "Numeric overflow") -> float:
    if isinstance(value, complex) or not math.isfinite(value):
        raise FormulaError("#NUM!", message)
    return _clean_zero(value)


def _is_missing(node: tuple) -> bool:
    return node[0] == "missing"


def _strict_matrix_number(value: Any, context: str) -> float:
    """Convert an array/range cell to a finite float; reject blanks, Text, and Booleans with #VALUE!."""
    if isinstance(value, FormulaError):
        raise value
    if isinstance(value, Temporal):
        try:
            num = float(to_serial(value))
        except (ValueError, OverflowError) as error:
            raise FormulaError("#NUM!", str(error)) from error
        return _finite(num, f"{context} received a non-finite temporal serial")
    if value is None or type(value) is bool or isinstance(value, str):
        raise FormulaError("#VALUE!", f"{context} requires all cells to be numeric")
    if type(value) in (int, float):
        return _finite(float(value), f"{context} requires finite numeric inputs")
    raise FormulaError("#VALUE!", f"{context} requires all cells to be numeric")


def _extract_numeric_matrix(calc, node: tuple, sheet: str, context: str) -> list[list[float]]:
    """Evaluate a matrix argument into a 2D list of finite floats, propagating cell errors."""
    arr = to_array(calc, node, sheet)
    rows: list[list[float]] = []
    steps = 0
    for row in arr.rows:
        out_row: list[float] = []
        for val in row:
            steps += 1
            if (steps & 63) == 0:
                calc.check()
            out_row.append(_strict_matrix_number(val, context))
        rows.append(out_row)
    return rows


def _opt_bool(calc, args: list, index: int, sheet: str, default: bool) -> bool:
    if index >= len(args) or _is_missing(args[index]):
        return default
    return to_bool(calc.scalar_value(args[index], sheet))


# ---------------------------------------------------------------------------
# Matrix / Linear Algebra (5 functions)
# ---------------------------------------------------------------------------

_MATRIX_2X2_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 2, "source": "3"},
    {"row": 2, "col": 3, "source": "4"},
]

_MATRIX_DIAG_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 1, "col": 3, "source": "0"},
    {"row": 2, "col": 2, "source": "0"},
    {"row": 2, "col": 3, "source": "2"},
]

_MMULT_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 2, "source": "3"},
    {"row": 2, "col": 3, "source": "4"},
    {"row": 1, "col": 4, "source": "5"},
    {"row": 1, "col": 5, "source": "6"},
    {"row": 2, "col": 4, "source": "7"},
    {"row": 2, "col": 5, "source": "8"},
]

_TRANSPOSE_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 1, "col": 4, "source": "3"},
    {"row": 2, "col": 2, "source": "4"},
    {"row": 2, "col": 3, "source": "5"},
    {"row": 2, "col": 4, "source": "6"},
]


@register_function(
    "MDETERM",
    min_args=1,
    max_args=1,
    signature="MDETERM(array)",
    summary="Return the matrix determinant of a square numeric array.",
    rules=(
        "1 argument (square numeric range or array, up to 256x256). "
        "Computes the determinant via LU decomposition with partial pivoting. "
        "Non-square arrays or cells that are empty, Text, or Boolean return #VALUE!. "
        "Cell errors propagate; matrices exceeding 256x256 return #LIMIT!; non-finite results return #NUM!."
    ),
    category="Math and trigonometry",
    example=("=MDETERM(B1:C2)", -2, _MATRIX_2X2_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_mdeterm(calc, args, sheet):
    mat = _extract_numeric_matrix(calc, args[0], sheet, "MDETERM")
    n = len(mat)
    cols = len(mat[0])
    if n != cols:
        raise FormulaError("#VALUE!", "MDETERM requires a square matrix")
    if n > _MAX_MATRIX_DIM:
        raise FormulaError("#LIMIT!", f"MDETERM dimension {n} exceeds maximum {_MAX_MATRIX_DIM}")

    if n == 1:
        return _finite(mat[0][0], "MDETERM overflow")
    if n == 2:
        return _finite(mat[0][0] * mat[1][1] - mat[0][1] * mat[1][0], "MDETERM overflow")

    # LU decomposition with partial pivoting (in-place on copied mat)
    sign = 1.0
    for k in range(n):
        calc.check()
        pivot_row = k
        pivot_abs = abs(mat[k][k])
        for i in range(k + 1, n):
            v = abs(mat[i][k])
            if v > pivot_abs:
                pivot_abs = v
                pivot_row = i
        if pivot_abs == 0.0:
            return 0.0
        if pivot_row != k:
            mat[k], mat[pivot_row] = mat[pivot_row], mat[k]
            sign = -sign
        pivot = mat[k][k]
        row_k = mat[k]
        for i in range(k + 1, n):
            if (i & 31) == 0:
                calc.check()
            row_i = mat[i]
            factor = row_i[k] / pivot
            if factor == 0.0:
                continue
            for j in range(k + 1, n):
                row_i[j] -= factor * row_k[j]

    # Direct product first (exact for ordinary matrices); log-magnitude fallback avoids spurious intermediate overflow/underflow.
    prod = sign
    for k in range(n):
        d = mat[k][k]
        if d == 0.0:
            return 0.0
        prod *= d

    if math.isfinite(prod) and prod != 0.0:
        return _clean_zero(prod)

    log_abs = 0.0
    det_sign = sign
    for k in range(n):
        d = mat[k][k]
        if d == 0.0:
            return 0.0
        if d < 0.0:
            det_sign = -det_sign
            d = -d
        log_abs += math.log(d)
    if log_abs > 709.782712893384:
        raise FormulaError("#NUM!", "MDETERM result exceeds the finite numeric range")
    if log_abs < -745.1332191019412:
        return 0.0
    return _finite(det_sign * math.exp(log_abs), "MDETERM overflow")


@register_function(
    "MINVERSE",
    min_args=1,
    max_args=1,
    signature="MINVERSE(array)",
    summary="Return the inverse matrix of an invertible square numeric array.",
    rules=(
        "1 argument (square numeric range or array, up to 256x256). "
        "Computes the inverse via Gauss-Jordan elimination with row-scaled partial pivoting. "
        "Singular matrices return #NUM!. Non-square arrays or empty, Text, or Boolean cells return #VALUE!. "
        "Matrices exceeding 256x256 return #LIMIT!."
    ),
    category="Math and trigonometry",
    example=("=SUM(MINVERSE(B1:C2))", 1.5, _MATRIX_DIAG_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_minverse(calc, args, sheet):
    mat = _extract_numeric_matrix(calc, args[0], sheet, "MINVERSE")
    n = len(mat)
    cols = len(mat[0])
    if n != cols:
        raise FormulaError("#VALUE!", "MINVERSE requires a square matrix")
    if n > _MAX_MATRIX_DIM:
        raise FormulaError("#LIMIT!", f"MINVERSE dimension {n} exceeds maximum {_MAX_MATRIX_DIM}")

    if n == 1:
        v = mat[0][0]
        if v == 0.0:
            raise FormulaError("#NUM!", "Matrix is singular and cannot be inverted")
        return ArrayValue(((_finite(1.0 / v, "MINVERSE overflow"),),))

    # Row-equilibrated scales for numerically robust partial pivoting and singularity detection
    scales: list[float] = []
    for i in range(n):
        row_max = max(abs(x) for x in mat[i])
        if row_max == 0.0:
            raise FormulaError("#NUM!", "Matrix is singular and cannot be inverted")
        scales.append(row_max)

    inv: list[list[float]] = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    sing_tol = max(n, 1) * 1e-14

    for k in range(n):
        calc.check()
        pivot_row = k
        best_ratio = abs(mat[k][k]) / scales[k]
        for i in range(k + 1, n):
            ratio = abs(mat[i][k]) / scales[i]
            if ratio > best_ratio:
                best_ratio = ratio
                pivot_row = i

        if best_ratio <= sing_tol:
            raise FormulaError("#NUM!", "Matrix is singular and cannot be inverted")

        if pivot_row != k:
            mat[k], mat[pivot_row] = mat[pivot_row], mat[k]
            inv[k], inv[pivot_row] = inv[pivot_row], inv[k]
            scales[k], scales[pivot_row] = scales[pivot_row], scales[k]

        row_k = mat[k]
        inv_k = inv[k]
        pivot = row_k[k]
        inv_pivot = 1.0 / pivot
        row_k[k] = 1.0
        for j in range(k + 1, n):
            row_k[j] *= inv_pivot
        for j in range(n):
            inv_k[j] *= inv_pivot

        for i in range(n):
            if i == k:
                continue
            if (i & 15) == 0:
                calc.check()
            row_i = mat[i]
            factor = row_i[k]
            if factor == 0.0:
                continue
            row_i[k] = 0.0
            inv_i = inv[i]
            for j in range(k + 1, n):
                row_i[j] -= factor * row_k[j]
            for j in range(n):
                inv_i[j] -= factor * inv_k[j]

    out_rows = tuple(
        tuple(_finite(val, "MINVERSE result exceeds the finite numeric range") for val in row)
        for row in inv
    )
    return ArrayValue(out_rows)


@register_function(
    "MMULT",
    min_args=2,
    max_args=2,
    signature="MMULT(array1, array2)",
    summary="Return the matrix product of two numeric arrays.",
    rules=(
        "2 arguments: an (m x k) matrix and a (k x n) matrix, returning an (m x n) ArrayValue. "
        "Inner dimensions must match and all cells must be numeric (#VALUE! on mismatch or empty/Text/Boolean cells). "
        "Cell errors propagate; output size exceeding 65,536 cells returns #LIMIT!; overflow returns #NUM!."
    ),
    category="Math and trigonometry",
    example=("=SUM(MMULT(B1:C2,D1:E2))", 134, _MMULT_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_mmult(calc, args, sheet):
    mat_a = _extract_numeric_matrix(calc, args[0], sheet, "MMULT")
    mat_b = _extract_numeric_matrix(calc, args[1], sheet, "MMULT")
    m = len(mat_a)
    k1 = len(mat_a[0])
    k2 = len(mat_b)
    n = len(mat_b[0])
    if k1 != k2:
        raise FormulaError("#VALUE!", f"MMULT inner dimensions differ ({k1} vs {k2})")
    if m * n > MAX_SPILL_CELLS:
        raise FormulaError(
            "#LIMIT!",
            f"MMULT output size {m}x{n} exceeds maximum of {MAX_SPILL_CELLS:,} cells",
        )

    b_cols = [[mat_b[p][j] for p in range(k1)] for j in range(n)]
    out_rows: list[tuple[float, ...]] = []
    steps = 0
    for i in range(m):
        a_row = mat_a[i]
        row_out: list[float] = []
        for j in range(n):
            steps += 1
            if (steps & 15) == 0:
                calc.check()
            b_col = b_cols[j]
            dot = math.fsum(a_row[p] * b_col[p] for p in range(k1))
            row_out.append(_finite(dot, "MMULT result exceeds the finite numeric range"))
        out_rows.append(tuple(row_out))
    return ArrayValue(out_rows)


@register_function(
    "MUNIT",
    min_args=1,
    max_args=1,
    signature="MUNIT(dimension)",
    summary="Return the identity matrix of the specified dimension.",
    rules=(
        "1 scalar argument truncated toward zero to an integer dimension n. "
        "Returns an n x n ArrayValue with 1 on the main diagonal and 0 elsewhere. "
        "dimension < 1 or non-numeric input returns #VALUE!; n * n > 65,536 (n > 256) returns #LIMIT!."
    ),
    category="Math and trigonometry",
    example=("=SUM(MUNIT(3))", 3),
    takes_refs=False,
    array_lifting=False,
    xlfn="_xlfn.",
)
def fn_munit(calc, args, sheet):
    raw = calc.scalar_value(args[0], sheet)
    num = to_number(raw)
    dim = math.trunc(num)
    if dim < 1:
        raise FormulaError("#VALUE!", "MUNIT dimension must be at least 1")
    if dim * dim > MAX_SPILL_CELLS:
        raise FormulaError(
            "#LIMIT!",
            f"MUNIT({dim}) exceeds maximum array size of {MAX_SPILL_CELLS:,} cells",
        )

    rows: list[tuple[int, ...]] = []
    for i in range(dim):
        if (i & 31) == 0:
            calc.check()
        row = [0] * dim
        row[i] = 1
        rows.append(tuple(row))
    return ArrayValue(rows)


@register_function(
    "TRANSPOSE",
    min_args=1,
    max_args=1,
    signature="TRANSPOSE(array)",
    summary="Transpose rows and columns of a range or array.",
    rules=(
        "1 argument (r x c range or array), returning a (c x r) ArrayValue. "
        "Preserves numbers, Text, Booleans, Temporal values, and per-cell errors; empty cells become 0 "
        "consistent with Excel TRANSPOSE."
    ),
    category="Lookup and reference",
    example=("=SUM(TRANSPOSE(B1:D2))", 21, _TRANSPOSE_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_transpose(calc, args, sheet):
    arr = to_array(calc, args[0], sheet)
    height, width = arr.shape
    src = arr.rows
    out_rows: list[tuple[Any, ...]] = []
    steps = 0
    for c in range(width):
        row_out: list[Any] = []
        for r in range(height):
            steps += 1
            if (steps & 63) == 0:
                calc.check()
            val = src[r][c]
            row_out.append(0 if val is None else val)
        out_rows.append(tuple(row_out))
    return ArrayValue(out_rows)


# ---------------------------------------------------------------------------
# Array Statistics: FREQUENCY & MODE.MULT
# ---------------------------------------------------------------------------

_FREQUENCY_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 2, "col": 2, "source": "2"},
    {"row": 3, "col": 2, "source": "3"},
    {"row": 4, "col": 2, "source": "4"},
    {"row": 5, "col": 2, "source": "5"},
    {"row": 1, "col": 3, "source": "2"},
    {"row": 2, "col": 3, "source": "4"},
]

_MODE_MULT_EXAMPLE = [
    {"row": 1, "col": 2, "source": "1"},
    {"row": 2, "col": 2, "source": "2"},
    {"row": 3, "col": 2, "source": "2"},
    {"row": 4, "col": 2, "source": "3"},
    {"row": 5, "col": 2, "source": "3"},
]


def _iter_freq_numbers(calc, node: tuple, sheet: str):
    """Stream numeric/Temporal values for FREQUENCY, ignoring blanks/Text/Booleans and propagating errors."""
    steps = 0
    for val, _ in calc.argument_values([node], sheet):
        steps += 1
        if (steps & 63) == 0:
            calc.check()
        if isinstance(val, FormulaError):
            raise val
        if isinstance(val, Temporal):
            try:
                num = float(to_serial(val))
            except (ValueError, OverflowError) as error:
                raise FormulaError("#NUM!", str(error)) from error
            yield _finite(num, "Non-finite temporal serial")
            continue
        if val is None or type(val) is bool or isinstance(val, str):
            continue
        if type(val) in (int, float):
            yield _finite(float(val), "Non-finite numeric value")


@register_function(
    "FREQUENCY",
    min_args=2,
    max_args=2,
    signature="FREQUENCY(data_array, bins_array)",
    summary="Calculate how often numeric values occur within a set of bin thresholds.",
    rules=(
        "2 arguments. Returns a vertical (len(numeric_bins) + 1) x 1 ArrayValue counting numeric data values "
        "falling into each interval (<= bin_i and > all smaller bins), plus a final overflow count (> max bin). "
        "Blanks, Text, and Booleans are ignored in both arguments; errors propagate. Unsorted bins are supported "
        "by assigning each value to the smallest bin >= x and reporting counts in original bins_array order, "
        "with duplicate bin thresholds placing all ties in the first occurrence and 0 in later duplicates."
    ),
    category="Statistical",
    example=("=SUM(FREQUENCY(B1:B5,C1:C2))", 5, _FREQUENCY_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_frequency(calc, args, sheet):
    # Collect numeric bins preserving original order; duplicates route ties to first occurrence.
    bins_raw: list[float] = []
    first_index: dict[float, int] = {}
    for b in _iter_freq_numbers(calc, args[1], sheet):
        idx = len(bins_raw)
        if idx + 2 > MAX_SPILL_CELLS:
            raise FormulaError(
                "#LIMIT!",
                f"FREQUENCY output exceeds maximum array size of {MAX_SPILL_CELLS:,} cells",
            )
        bins_raw.append(b)
        if b not in first_index:
            first_index[b] = idx

    num_bins = len(bins_raw)
    counts = [0] * (num_bins + 1)

    if num_bins == 0:
        total = 0
        for _ in _iter_freq_numbers(calc, args[0], sheet):
            total += 1
        counts[0] = total
        return ArrayValue(((counts[0],),))

    unique_sorted = sorted(first_index.keys())
    target_indices = [first_index[val] for val in unique_sorted]
    num_unique = len(unique_sorted)

    for x in _iter_freq_numbers(calc, args[0], sheet):
        pos = bisect_left(unique_sorted, x)
        if pos < num_unique:
            counts[target_indices[pos]] += 1
        else:
            counts[num_bins] += 1

    return from_values_1d(counts, horizontal=False)


@register_function(
    "MODE.MULT",
    min_args=1,
    max_args=255,
    signature="MODE.MULT(number1[, number2, …])",
    summary="Return a vertical array of all most frequently occurring numeric values.",
    rules=(
        "1–255 numeric scalars, cell references, ranges, arrays, unions, or 3D references. "
        "Referenced blanks, Text, and Booleans are ignored; direct Booleans and numeric Text coerce to numbers. "
        "Returns a vertical ArrayValue of every value tied for the highest frequency (>= 2) in first-occurrence order. "
        "Returns #N/A when no numeric value repeats."
    ),
    category="Statistical",
    example=("=SUM(MODE.MULT(B1:B5))", 5, _MODE_MULT_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
    ods_name="COM.MICROSOFT.MODE.MULT",
    xlfn="_xlfn.",
)
def fn_mode_mult(calc, args, sheet):
    counts: dict[float, int] = {}
    max_count = 0
    for num in iter_numbers(calc, args, sheet):
        key = _clean_zero(num)
        c = counts.get(key, 0) + 1
        counts[key] = c
        if c > max_count:
            max_count = c

    if max_count < 2:
        raise FormulaError("#N/A", "MODE.MULT requires at least one repeated numeric value")

    modes = [val for val, c in counts.items() if c == max_count]
    return from_values_1d(modes, horizontal=False)


# ---------------------------------------------------------------------------
# Linear & Exponential Regression Engine (LINEST, LOGEST, TREND, GROWTH)
# ---------------------------------------------------------------------------

def _parse_regression_inputs(
    calc,
    y_node: tuple,
    x_node: tuple | None,
    sheet: str,
    context: str,
) -> tuple[list[float], list[list[float]], str, tuple[int, int]]:
    """Parse known_y's and optional known_x's into (y_vec, x_cols_forward, layout, y_shape).

    ``x_cols_forward`` has length k (predictors x_1 .. x_k in input order), each of length n.
    ``layout`` is one of:
        - "col": known_y's is n x 1 (each column of known_x's is a predictor)
        - "row": known_y's is 1 x n (each row of known_x's is a predictor)
        - "2d":  known_y's is ry x cy with ry > 1 and cy > 1 (single predictor k=1 flattened row-major)
    """
    y_mat = _extract_numeric_matrix(calc, y_node, sheet, context)
    ry = len(y_mat)
    cy = len(y_mat[0])

    if cy == 1 and ry > 1:
        layout = "col"
        y_vec = [y_mat[r][0] for r in range(ry)]
    elif ry == 1 and cy > 1:
        layout = "row"
        y_vec = list(y_mat[0])
    elif ry == 1 and cy == 1:
        layout = "col"
        y_vec = [y_mat[0][0]]
    else:
        layout = "2d"
        y_vec = [y_mat[r][c] for r in range(ry) for c in range(cy)]

    n = len(y_vec)

    if x_node is None or _is_missing(x_node):
        x_cols = [[float(i + 1) for i in range(n)]]
        return y_vec, x_cols, layout, (ry, cy)

    x_mat = _extract_numeric_matrix(calc, x_node, sheet, context)
    rx = len(x_mat)
    cx = len(x_mat[0])

    if layout == "col":
        if ry == 1 and cy == 1:
            if rx == 1 and cx == 1:
                x_cols = [[x_mat[0][0]]]
            elif rx == 1:
                # 1 observation with cx predictors
                x_cols = [[x_mat[0][c]] for c in range(cx)]
            else:
                raise FormulaError("#REF!", f"{context} known_x's dimensions do not match known_y's")
        else:
            if rx != n:
                raise FormulaError("#REF!", f"{context} known_x's row count must match known_y's")
            x_cols = [[x_mat[r][c] for r in range(n)] for c in range(cx)]
    elif layout == "row":
        if cx != n:
            raise FormulaError("#REF!", f"{context} known_x's column count must match known_y's")
        x_cols = [list(x_mat[r]) for r in range(rx)]
    else:
        if (rx, cx) != (ry, cy):
            raise FormulaError("#REF!", f"{context} 2D known_x's must have the same shape as known_y's")
        x_cols = [[x_mat[r][c] for r in range(ry) for c in range(cy)]]

    return y_vec, x_cols, layout, (ry, cy)


def _solve_ols(
    calc,
    y: list[float],
    x_cols_forward: list[list[float]],
    *,
    const: bool,
    want_stats: bool,
    context: str,
) -> tuple[list[float], float, list[list[Any]] | None, float, list[float]]:
    """Solve OLS regression via column-equilibrated Householder QR with column pivoting.

    Returns ``(slopes_rev, intercept, stats_rows, y_mean, x_means_forward)`` where ``slopes_rev``
    is in Excel's reversed predictor order ``[m_k, ..., m_1]``, ``intercept`` is ``b`` (0.0 when
    ``const=False``), ``stats_rows`` is the 4 extra rows (rows 2..5) when ``want_stats=True``
    else ``None``, and ``(y_mean, x_means_forward)`` support cancellation-free centered prediction.
    """
    n = len(y)
    k = len(x_cols_forward)
    if k > _MAX_MATRIX_DIM:
        raise FormulaError("#LIMIT!", f"{context} predictor count {k} exceeds maximum {_MAX_MATRIX_DIM}")

    # Reverse column order to Excel's [x_k, ..., x_1]
    x_cols = list(reversed(x_cols_forward))

    if const:
        y_mean = _finite(math.fsum(y) / n, f"{context} mean overflow")
        rhs = [yi - y_mean for yi in y]
        x_means = [_finite(math.fsum(col) / n, f"{context} mean overflow") for col in x_cols]
        m_cols = [[val - x_means[j] for val in x_cols[j]] for j in range(k)]
        ss_tot = _finite(math.fsum(r * r for r in rhs), f"{context} variance overflow")
    else:
        y_mean = 0.0
        rhs = list(y)
        x_means = [0.0] * k
        m_cols = [list(col) for col in x_cols]
        ss_tot = _finite(math.fsum(yi * yi for yi in y), f"{context} sum-of-squares overflow")

    # Column equilibration (unit L2 norm for every nonzero predictor column)
    init_norms: list[float] = []
    active_orig: list[int] = []
    for j in range(k):
        calc.check()
        col_j = m_cols[j]
        norm_sq = math.fsum(v * v for v in col_j)
        if not math.isfinite(norm_sq):
            raise FormulaError("#NUM!", f"{context} predictor norm overflow")
        norm_j = math.sqrt(norm_sq)
        init_norms.append(norm_j)
        if norm_j > 0.0:
            active_orig.append(j)

    ka = len(active_orig)
    u_cols: list[list[float]] = [
        [val / init_norms[orig_j] for val in m_cols[orig_j]]
        for orig_j in active_orig
    ]
    perm = list(active_orig)
    qtb = list(rhs)

    max_rank = min(n, ka)
    rank_tol = max(n, ka, 1) * 1e-12
    r_x = 0

    for j in range(max_rank):
        calc.check()
        best_c = j
        best_nsq = -1.0
        for c in range(j, ka):
            col_c = u_cols[c]
            nsq = math.fsum(col_c[i] * col_c[i] for i in range(j, n))
            if nsq > best_nsq:
                best_nsq = nsq
                best_c = c
        best_norm = math.sqrt(best_nsq) if best_nsq > 0.0 else 0.0
        if best_norm <= rank_tol:
            break

        if best_c != j:
            u_cols[j], u_cols[best_c] = u_cols[best_c], u_cols[j]
            perm[j], perm[best_c] = perm[best_c], perm[j]

        col_j = u_cols[j]
        x0 = col_j[j]
        alpha = -best_norm if x0 >= 0.0 else best_norm
        v0 = x0 - alpha
        tail_len = n - j - 1
        v_tail = col_j[j + 1 : n]
        v_norm_sq = v0 * v0 + math.fsum(val * val for val in v_tail)
        beta_h = 2.0 / v_norm_sq

        col_j[j] = alpha
        for i in range(j + 1, n):
            col_j[i] = 0.0

        for c in range(j + 1, ka):
            if (c & 15) == 0:
                calc.check()
            col_c = u_cols[c]
            dot = v0 * col_c[j] + math.fsum(v_tail[idx] * col_c[j + 1 + idx] for idx in range(tail_len))
            scale = beta_h * dot
            col_c[j] -= scale * v0
            for idx in range(tail_len):
                col_c[j + 1 + idx] -= scale * v_tail[idx]

        dot_y = v0 * qtb[j] + math.fsum(v_tail[idx] * qtb[j + 1 + idx] for idx in range(tail_len))
        scale_y = beta_h * dot_y
        qtb[j] -= scale_y * v0
        for idx in range(tail_len):
            qtb[j + 1 + idx] -= scale_y * v_tail[idx]

        r_x += 1

    # Back-substitution on R (r_x x r_x upper triangular stored in u_cols[col][row])
    z = [0.0] * r_x
    for i in range(r_x - 1, -1, -1):
        acc = qtb[i] - math.fsum(u_cols[c][i] * z[c] for c in range(i + 1, r_x))
        z[i] = _finite(acc / u_cols[i][i], f"{context} coefficient overflow")

    slopes_rev = [0.0] * k
    for i in range(r_x):
        orig_j = perm[i]
        slopes_rev[orig_j] = _finite(z[i] / init_norms[orig_j], f"{context} coefficient overflow")

    if const:
        intercept = _finite(
            y_mean - math.fsum(slopes_rev[j] * x_means[j] for j in range(k)),
            f"{context} intercept overflow",
        )
    else:
        intercept = 0.0

    x_means_forward = list(reversed(x_means))
    if not want_stats:
        return slopes_rev, intercept, None, y_mean, x_means_forward

    # Compute fitted values, residuals, and sums of squares (using centered form when const=True to avoid cancellation)
    y_hat: list[float] = []
    res_sq_terms: list[float] = []
    for i in range(n):
        if (i & 63) == 0:
            calc.check()
        if const:
            pred = _finite(
                y_mean + math.fsum(slopes_rev[j] * (x_cols[j][i] - x_means[j]) for j in range(k)),
                f"{context} fitted value overflow",
            )
        else:
            pred = _finite(
                math.fsum(slopes_rev[j] * x_cols[j][i] for j in range(k)),
                f"{context} fitted value overflow",
            )
        y_hat.append(pred)
        diff = y[i] - pred
        res_sq_terms.append(diff * diff)

    ss_resid = _finite(math.fsum(res_sq_terms), f"{context} residual sum of squares overflow")
    if ss_tot > 0.0 and ss_resid <= 1e-29 * ss_tot:
        ss_resid = 0.0
    elif ss_tot == 0.0 and ss_resid <= 1e-29 * (y_mean * y_mean * n + 1.0):
        ss_resid = 0.0

    if ss_resid == 0.0:
        ss_reg = ss_tot
    elif const:
        ss_reg = _finite(math.fsum((yh - y_mean) ** 2 for yh in y_hat), f"{context} SS_reg overflow")
    else:
        ss_reg = _finite(math.fsum(yh * yh for yh in y_hat), f"{context} SS_reg overflow")

    total_rank = r_x + (1 if const else 0)
    df = n - total_rank
    df_reg = r_x

    if ss_tot == 0.0:
        r2 = 1.0 if ss_resid == 0.0 else 0.0
    elif ss_resid == 0.0:
        r2 = 1.0
    else:
        r2 = _finite(min(1.0, max(0.0, ss_reg / ss_tot)), f"{context} R2 overflow")

    if df <= 0:
        sey: Any = FormulaError("#DIV/0!", "Degrees of freedom is zero")
        f_stat: Any = FormulaError("#NUM!", "F statistic requires positive degrees of freedom")
        se_rev: list[Any] = [0.0] * k
        for i in range(r_x):
            se_rev[perm[i]] = FormulaError("#DIV/0!", "Degrees of freedom is zero")
        se_b: Any = FormulaError("#DIV/0!", "Degrees of freedom is zero") if const else FormulaError("#N/A")
    else:
        mse = ss_resid / df
        sey = _finite(math.sqrt(max(0.0, mse)), f"{context} standard error overflow")
        if df_reg <= 0 or ss_resid == 0.0:
            f_stat = FormulaError("#NUM!", "F statistic is undefined for zero residual variance or zero predictors")
        else:
            f_val = (ss_reg / df_reg) / mse
            f_stat = _clean_zero(f_val) if math.isfinite(f_val) else FormulaError("#NUM!", "F statistic overflow")

        # Invert upper triangular R (r_x x r_x): S = R^{-1}
        s_inv = [[0.0] * r_x for _ in range(r_x)]
        for col in range(r_x):
            calc.check()
            s_inv[col][col] = _finite(1.0 / u_cols[col][col], f"{context} standard error overflow")
            for row in range(col - 1, -1, -1):
                acc = -math.fsum(u_cols[t][row] * s_inv[t][col] for t in range(row + 1, col + 1))
                s_inv[row][col] = _finite(acc / u_cols[row][row], f"{context} standard error overflow")

        se_rev = [0.0] * k
        for i in range(r_x):
            orig_j = perm[i]
            row_nsq = math.fsum(s_inv[i][t] * s_inv[i][t] for t in range(i, r_x))
            denom = init_norms[orig_j] * init_norms[orig_j]
            se_rev[orig_j] = _finite(math.sqrt(max(0.0, mse * row_nsq / denom)), f"{context} SE overflow")

        if const:
            mu_scaled = [x_means[perm[i]] / init_norms[perm[i]] for i in range(r_x)]
            st_mu_sq = 0.0
            for t in range(r_x):
                v = math.fsum(s_inv[i][t] * mu_scaled[i] for i in range(t + 1))
                st_mu_sq += v * v
            se_b = _finite(math.sqrt(max(0.0, mse * (1.0 / n + st_mu_sq))), f"{context} intercept SE overflow")
        else:
            se_b = FormulaError("#N/A")

    pad = [FormulaError("#N/A")] * max(0, k - 1)
    row2: list[Any] = [*se_rev, se_b]
    row3: list[Any] = [r2, sey, *pad]
    row4: list[Any] = [f_stat, float(df), *pad]
    row5: list[Any] = [ss_reg, ss_resid, *pad]
    return slopes_rev, intercept, [row2, row3, row4, row5], y_mean, x_means_forward


def _predict_new_x(
    calc,
    x_cols_forward: list[list[float]],
    layout: str,
    y_shape: tuple[int, int],
    new_x_node: tuple | None,
    sheet: str,
    slopes_forward: list[float],
    intercept: float,
    *,
    const: bool,
    y_mean: float,
    x_means_forward: list[float],
    exponentiate: bool,
    context: str,
) -> ArrayValue:
    """Evaluate linear or exponential predictions over new_x's (defaulting to known_x's)."""
    k = len(slopes_forward)

    def _eval_point(x_vec: list[float]) -> float:
        if const:
            lin = y_mean + math.fsum(slopes_forward[j] * (x_vec[j] - x_means_forward[j]) for j in range(k))
        else:
            lin = math.fsum(slopes_forward[j] * x_vec[j] for j in range(k)) + intercept
        if not exponentiate:
            return _finite(lin, f"{context} predicted value overflow")
        if lin > 709.782712893384:
            raise FormulaError("#NUM!", f"{context} predicted value overflow")
        if lin < -745.1332191019412:
            return 0.0
        return _finite(math.exp(lin), f"{context} predicted value overflow")

    # Default new_x's = known_x's -> output matches known_y's shape
    if new_x_node is None or _is_missing(new_x_node):
        n = len(x_cols_forward[0])
        preds: list[float] = []
        for i in range(n):
            if (i & 63) == 0:
                calc.check()
            preds.append(_eval_point([x_cols_forward[j][i] for j in range(k)]))
        ry, cy = y_shape
        if ry * cy > MAX_SPILL_CELLS:
            raise FormulaError("#LIMIT!", f"{context} output exceeds {MAX_SPILL_CELLS:,} cells")
        if layout == "col":
            return ArrayValue(tuple((preds[r],) for r in range(ry)))
        if layout == "row":
            return ArrayValue((tuple(preds),))
        return ArrayValue(tuple(tuple(preds[r * cy + c] for c in range(cy)) for r in range(ry)))

    new_mat = _extract_numeric_matrix(calc, new_x_node, sheet, context)
    rn = len(new_mat)
    cn = len(new_mat[0])

    # Single predictor (k == 1): predict element-wise preserving exact shape of new_x's
    if k == 1:
        if rn * cn > MAX_SPILL_CELLS:
            raise FormulaError("#LIMIT!", f"{context} output exceeds {MAX_SPILL_CELLS:,} cells")
        m1 = slopes_forward[0]
        xm0 = x_means_forward[0]
        out_rows: list[tuple[float, ...]] = []
        steps = 0
        for r in range(rn):
            row_out: list[float] = []
            for c in range(cn):
                steps += 1
                if (steps & 63) == 0:
                    calc.check()
                lin = (y_mean + m1 * (new_mat[r][c] - xm0)) if const else (m1 * new_mat[r][c] + intercept)
                if exponentiate:
                    if lin > 709.782712893384:
                        raise FormulaError("#NUM!", f"{context} predicted value overflow")
                    val = 0.0 if lin < -745.1332191019412 else _finite(math.exp(lin), f"{context} overflow")
                else:
                    val = _finite(lin, f"{context} overflow")
                row_out.append(val)
            out_rows.append(tuple(row_out))
        return ArrayValue(out_rows)

    # Multiple predictors (k > 1): orientation follows known_y's layout
    if layout == "col":
        if cn != k:
            raise FormulaError("#REF!", f"{context} new_x's must have {k} columns")
        if rn > MAX_SPILL_CELLS:
            raise FormulaError("#LIMIT!", f"{context} output exceeds {MAX_SPILL_CELLS:,} cells")
        col_out: list[tuple[float, ...]] = []
        for r in range(rn):
            if (r & 63) == 0:
                calc.check()
            col_out.append((_eval_point(new_mat[r]),))
        return ArrayValue(col_out)

    # layout == "row"
    if rn != k:
        raise FormulaError("#REF!", f"{context} new_x's must have {k} rows")
    if cn > MAX_SPILL_CELLS:
        raise FormulaError("#LIMIT!", f"{context} output exceeds {MAX_SPILL_CELLS:,} cells")
    row_vals: list[float] = []
    for c in range(cn):
        if (c & 63) == 0:
            calc.check()
        row_vals.append(_eval_point([new_mat[j][c] for j in range(k)]))
    return ArrayValue((tuple(row_vals),))


_LINEST_EXAMPLE = [
    {"row": 1, "col": 2, "source": "3"},
    {"row": 2, "col": 2, "source": "5"},
    {"row": 3, "col": 2, "source": "7"},
    {"row": 1, "col": 3, "source": "1"},
    {"row": 2, "col": 3, "source": "2"},
    {"row": 3, "col": 3, "source": "3"},
]

_LOGEST_EXAMPLE = [
    {"row": 1, "col": 2, "source": "2"},
    {"row": 2, "col": 2, "source": "4"},
    {"row": 3, "col": 2, "source": "8"},
    {"row": 1, "col": 3, "source": "1"},
    {"row": 2, "col": 3, "source": "2"},
    {"row": 3, "col": 3, "source": "3"},
]

_TREND_EXAMPLE = [
    *_LINEST_EXAMPLE,
    {"row": 1, "col": 4, "source": "4"},
    {"row": 2, "col": 4, "source": "5"},
]

_GROWTH_EXAMPLE = [
    *_LOGEST_EXAMPLE,
    {"row": 1, "col": 4, "source": "4"},
    {"row": 2, "col": 4, "source": "5"},
]


@register_function(
    "LINEST",
    min_args=1,
    max_args=4,
    signature="LINEST(known_y's[, known_x's[, const[, stats]]])",
    summary="Fit an ordinary least-squares linear model and return coefficients and optional regression statistics.",
    rules=(
        "1–4 arguments. Fits y = m_1*x_1 + … + m_k*x_k + b via column-equilibrated Householder QR with column pivoting. "
        "known_x's defaults to {1..n}; const defaults to TRUE (FALSE forces b = 0); stats defaults to FALSE. "
        "Row 1 returns [m_k, …, m_1, b] in reversed predictor order. When stats=TRUE, returns a 5-row ArrayValue: "
        "Row 2 [se_k, …, se_1, se_b (#N/A when const=FALSE)], Row 3 [R2, sey, #N/A…], Row 4 [F, df, #N/A…], "
        "Row 5 [ss_reg, ss_resid, #N/A…]. Non-numeric cells return #VALUE!; incompatible dimensions return #REF!."
    ),
    category="Statistical",
    example=("=SUM(LINEST(B1:B3,C1:C3))", 3, _LINEST_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_linest(calc, args, sheet):
    x_node = args[1] if len(args) >= 2 else None
    const = _opt_bool(calc, args, 2, sheet, True)
    want_stats = _opt_bool(calc, args, 3, sheet, False)

    y_vec, x_cols, _, _ = _parse_regression_inputs(calc, args[0], x_node, sheet, "LINEST")
    slopes_rev, intercept, stats_rows, _, _ = _solve_ols(
        calc,
        y_vec,
        x_cols,
        const=const,
        want_stats=want_stats,
        context="LINEST",
    )
    row1: tuple[Any, ...] = (*slopes_rev, intercept)
    if not want_stats:
        return ArrayValue((row1,))
    assert stats_rows is not None
    return ArrayValue((row1, *(tuple(r) for r in stats_rows)))


@register_function(
    "LOGEST",
    min_args=1,
    max_args=4,
    signature="LOGEST(known_y's[, known_x's[, const[, stats]]])",
    summary="Fit an exponential curve y = b * m_1^x_1 * … * m_k^x_k and return bases and optional statistics.",
    rules=(
        "1–4 arguments. Requires all known_y's > 0 (#NUM! otherwise). Fits ln(y) linearly against known_x's "
        "via Householder QR. Row 1 returns [m_k, …, m_1, b] where b = 1 when const=FALSE. "
        "When stats=TRUE, Rows 2–5 return log-space standard errors, R2, sey, F, df, ss_reg, and ss_resid "
        "matching Excel LOGEST. Non-numeric cells return #VALUE!; incompatible dimensions return #REF!."
    ),
    category="Statistical",
    example=("=ROUND(SUM(LOGEST(B1:B3,C1:C3)),6)", 3, _LOGEST_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_logest(calc, args, sheet):
    x_node = args[1] if len(args) >= 2 else None
    const = _opt_bool(calc, args, 2, sheet, True)
    want_stats = _opt_bool(calc, args, 3, sheet, False)

    y_vec, x_cols, _, _ = _parse_regression_inputs(calc, args[0], x_node, sheet, "LOGEST")
    ln_y: list[float] = []
    for yi in y_vec:
        if yi <= 0.0:
            raise FormulaError("#NUM!", "LOGEST requires all known_y's values to be strictly positive")
        ln_y.append(math.log(yi))

    log_slopes_rev, log_intercept, stats_rows, _, _ = _solve_ols(
        calc,
        ln_y,
        x_cols,
        const=const,
        want_stats=want_stats,
        context="LOGEST",
    )

    def _safe_exp(val: float) -> float:
        if val > 709.782712893384:
            raise FormulaError("#NUM!", "LOGEST coefficient exceeds the finite numeric range")
        if val < -745.1332191019412:
            return 0.0
        return _finite(math.exp(val), "LOGEST coefficient overflow")

    row1: tuple[Any, ...] = (*(_safe_exp(c) for c in log_slopes_rev), 1.0 if not const else _safe_exp(log_intercept))
    if not want_stats:
        return ArrayValue((row1,))
    assert stats_rows is not None
    return ArrayValue((row1, *(tuple(r) for r in stats_rows)))


@register_function(
    "TREND",
    min_args=1,
    max_args=4,
    signature="TREND(known_y's[, known_x's[, new_x's[, const]]])",
    summary="Return predicted values along a least-squares linear trend.",
    rules=(
        "1–4 arguments. Fits a linear model via LINEST over known_y's and known_x's (defaulting to {1..n}) "
        "with optional const (default TRUE; FALSE forces intercept b = 0), then predicts y for new_x's "
        "(defaulting to known_x's). Non-numeric cells return #VALUE!; incompatible dimensions return #REF!."
    ),
    category="Statistical",
    example=("=SUM(TREND(B1:B3,C1:C3,D1:D2))", 20, _TREND_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_trend(calc, args, sheet):
    x_node = args[1] if len(args) >= 2 else None
    new_x_node = args[2] if len(args) >= 3 else None
    const = _opt_bool(calc, args, 3, sheet, True)

    y_vec, x_cols, layout, y_shape = _parse_regression_inputs(calc, args[0], x_node, sheet, "TREND")
    slopes_rev, intercept, _, y_mean, x_means_forward = _solve_ols(
        calc,
        y_vec,
        x_cols,
        const=const,
        want_stats=False,
        context="TREND",
    )
    slopes_forward = list(reversed(slopes_rev))
    return _predict_new_x(
        calc,
        x_cols,
        layout,
        y_shape,
        new_x_node,
        sheet,
        slopes_forward,
        intercept,
        const=const,
        y_mean=y_mean,
        x_means_forward=x_means_forward,
        exponentiate=False,
        context="TREND",
    )


@register_function(
    "GROWTH",
    min_args=1,
    max_args=4,
    signature="GROWTH(known_y's[, known_x's[, new_x's[, const]]])",
    summary="Return predicted values along a least-squares exponential growth curve.",
    rules=(
        "1–4 arguments. Requires all known_y's > 0 (#NUM! otherwise). Fits an exponential model via LOGEST "
        "over known_y's and known_x's (defaulting to {1..n}) with optional const (default TRUE; FALSE forces b = 1), "
        "then predicts y for new_x's (defaulting to known_x's). Non-numeric cells return #VALUE!; "
        "incompatible dimensions return #REF!."
    ),
    category="Statistical",
    example=("=ROUND(SUM(GROWTH(B1:B3,C1:C3,D1:D2)),6)", 48, _GROWTH_EXAMPLE),
    takes_refs=True,
    array_lifting=False,
)
def fn_growth(calc, args, sheet):
    x_node = args[1] if len(args) >= 2 else None
    new_x_node = args[2] if len(args) >= 3 else None
    const = _opt_bool(calc, args, 3, sheet, True)

    y_vec, x_cols, layout, y_shape = _parse_regression_inputs(calc, args[0], x_node, sheet, "GROWTH")
    ln_y: list[float] = []
    for yi in y_vec:
        if yi <= 0.0:
            raise FormulaError("#NUM!", "GROWTH requires all known_y's values to be strictly positive")
        ln_y.append(math.log(yi))

    log_slopes_rev, log_intercept, _, y_mean, x_means_forward = _solve_ols(
        calc,
        ln_y,
        x_cols,
        const=const,
        want_stats=False,
        context="GROWTH",
    )
    log_slopes_forward = list(reversed(log_slopes_rev))
    return _predict_new_x(
        calc,
        x_cols,
        layout,
        y_shape,
        new_x_node,
        sheet,
        log_slopes_forward,
        log_intercept,
        const=const,
        y_mean=y_mean,
        x_means_forward=x_means_forward,
        exponentiate=True,
        context="GROWTH",
    )
