# SPDX-License-Identifier: GPL-3.0-only
"""Measure the Python allocations of an isolated reverse dependency index."""
import argparse
import gc
import json
from pathlib import Path
import platform
import statistics
import time
import tracemalloc

from datahorizon.calculation_index import DependentsIndex


def precedents(rows):
    for row in range(1, rows + 1):
        key = ("Data", row, 10)
        if row > 1:
            yield key, ("Data", row-1, 10, row-1, 10)
        yield key, ("Data", row, 1, row, 1)
    yield ("Summary", 1, 1), ("Data", 1, 1, rows, 1)
    yield ("Summary", 2, 1), ("Data", rows, 10, rows, 10)
    yield ("Summary", 3, 1), ("Summary", 1, 1, 1, 1)
    yield ("Summary", 3, 1), ("Summary", 2, 1, 2, 1)


def measure(rows, repeats):
    gc.collect()
    tracemalloc.start()
    try:
        index = DependentsIndex(precedents(rows))
        size, peak = tracemalloc.get_traced_memory()
        sources = tracemalloc.take_snapshot().statistics("lineno")
    finally:
        tracemalloc.stop()
    del index
    top = [dict(line=item.traceback[0].lineno, bytes=item.size, allocations=item.count)
           for item in sources if item.traceback[0].filename.endswith("calculation_index.py")]
    build, mark = [], []
    for _ in range(repeats):
        gc.collect()
        start = time.perf_counter()
        index = DependentsIndex(precedents(rows))
        loaded = time.perf_counter()
        affected = index.affected([("Data", 1, 1, 1, 1)])
        marked = time.perf_counter()
        if len(affected) != rows + 3 or len(index) != rows + 3:
            raise AssertionError("Incomplete chain")
        build.append(round((loaded-start)*1000, 3))
        mark.append(round((marked-loaded)*1000, 3))
        del index, affected
    return dict(python=platform.python_version(), platform=platform.platform(), formulas=rows+3,
                traced_bytes=size, traced_peak_bytes=peak, largest_allocations=top[:8],
                load_ms=build, mark_ms=mark, load_median_ms=statistics.median(build),
                mark_median_ms=statistics.median(mark))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    data = measure(args.rows, args.repeats)
    args.output.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
