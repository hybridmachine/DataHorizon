# SPDX-License-Identifier: GPL-3.0-only
"""Measure cumulative service peak RSS while keeping several cached workbooks open."""
import argparse
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
import sqlite3
import tempfile
import time

from cache_rss_benchmark import cold_copy, measured_service, resident_pages
from calculation_fixture import expected_value
from qualify_calculation import _seed_clean_fixture


def check_tile(book, rows):
    cells = book.read("Sheet1", rows, 10, rows, 10, calculation="cached")["cells"]
    expected = expected_value(rows, "Sheet1", rows, 10)
    if len(cells) != 1 or cells[0]["calculation"] != "current" or cells[0]["value"] != expected:
        raise AssertionError(f"Incorrect stored tail at J{rows}: {cells}")


def sample(paths, rows, readonly, cold_template=None):
    with measured_service() as client, ExitStack() as handles:
        def peak():
            return client.request("/benchmark/memory")["peak_rss_bytes"]

        baseline = peak()
        samples = []
        books = []
        for path in paths:
            if cold_template is not None:
                pages = cold_copy(cold_template, path)
            started = time.monotonic()
            book = handles.enter_context(closing(client.open(path, readonly=readonly)))
            opened = time.monotonic()
            status = book.info["calculation_status"]
            if status["verifying"] or status["pending_count"]:
                raise AssertionError(f"Expected verified current workbook at path {len(books)+1}, "
                                     f"readonly={readonly}, open={opened-started:.3f}s: {status}")
            check_tile(book, rows)
            read = time.monotonic()
            if cold_template is not None and not resident_pages(path)[0]:
                raise RuntimeError("No resident workbook pages detected after reading")
            books.append(book)
            primary = peak()
            with closing(client.open(path, readonly=readonly)) as second:
                check_tile(second, rows)
            samples.append(dict(workbooks=len(books), open_ms=round((opened-started)*1000, 3),
                                first_tail_ms=round((read-opened)*1000, 3),
                                peak_bytes=primary, after_shared_handle_peak_bytes=peak()))
            if cold_template is not None:
                samples[-1].update(pages_checked=pages, resident_before_open=0)
        for book in books:
            check_tile(book, rows)
        return dict(startup_peak_bytes=baseline, samples=samples, final_peak_bytes=peak())


def measure(rows=100_000, count=8, *, cold_workbook=False):
    if not 1 <= count <= 8 or not 1 <= rows <= 100_000:
        raise ValueError("Use 1–8 workbooks and 1–100,000 rows per workbook")
    with tempfile.TemporaryDirectory(prefix="dh-open-set-") as directory:
        root = Path(directory)
        template = root / "template.dhwb"
        meta = _seed_clean_fixture(template, rows=rows)
        paths = [root / f"copy-{i}.dhwb" for i in range(count)]
        if not cold_workbook:
            for path in paths:
                shutil.copyfile(template, path)
        def run(readonly):
            if not cold_workbook:
                return sample(paths, rows, readonly)
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                return sample([Path(tmp) / p.name for p in paths], rows, readonly, template)
        return dict(recorded_at_utc=datetime.now(timezone.utc).isoformat(),
                    platform=platform.platform(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                    workload=("Separate paths copied from one verified workbook. Cached reads only. " +
                              ("Cold workbook pages via F_NOCACHE, fsync and mincore. Other caches uncontrolled."
                               if cold_workbook else "OS cache uncontrolled.")),
                    metric="Process lifetime maximum RSS in bytes. One new service per mode.",
                    cells_per_book=10*rows+3, formulas_per_book=meta["formula_count"],
                    bytes_per_book=template.stat().st_size, readonly=run(True), writable=run(False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--cold-workbook", action="store_true", help="Require cold workbook pages on macOS")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.rows, args.count, cold_workbook=args.cold_workbook)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
