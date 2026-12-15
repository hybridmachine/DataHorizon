# SPDX-License-Identifier: GPL-3.0-only
"""Measure the initial background check of a workbook with complete stored results."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import tempfile
import time
from unittest.mock import patch

from qualify_calculation import Workbook, _seed_clean_fixture
from datahorizon import calculation_worker
from calculation_fixture import expected_value


def sample(path, rows, readonly):
    calls = 0
    cpu = 0.0
    original = calculation_worker.evaluate_page

    def measured(*args, **kwargs):
        nonlocal calls, cpu
        calls += 1
        start = time.thread_time()
        try:
            return original(*args, **kwargs)
        finally:
            cpu += time.thread_time() - start

    with closing(Workbook(path, readonly=readonly)) as book:
        status = book.info()["calculation_status"]
        if not book.verified or status["pending_count"]:
            raise AssertionError(status)
        state = (book.state(), book.version)
        with patch.object(calculation_worker, "evaluate_page", measured):
            start = time.monotonic()
            book.start_calculation_worker()
            ready = time.monotonic()
            worker = book.worker
            worker.wait_until(lambda: worker.is_idle_for(state), ready + 30)
            idle = time.monotonic()
            if not worker.is_idle_for(state):
                raise AssertionError("Initial background verification did not finish")
        cell = book.read("Sheet1", dict(r1=rows, c1=10, r2=rows, c2=10, calculation="cached"))["cells"][0]
        if (cell["calculation"] != "current" or cell["value"] != expected_value(rows, "Sheet1", rows, 10)
                or book.calculation_status()["generation"] != status["generation"]):
            raise AssertionError("Clean scan changed a cached result or published a generation")
        return dict(calls=calls, cpu_ms=round(cpu*1000, 3), prepare_ms=round((ready-start)*1000, 3),
                    background_ms=round((idle-ready)*1000, 3))


def measure(rows, repeats):
    with tempfile.TemporaryDirectory(prefix="dh-scan-") as directory:
        path = Path(directory) / "cached.dhwb"
        meta = _seed_clean_fixture(path, rows=rows)
        result = dict(platform=platform.platform(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                      cells=rows*10+3, formulas=meta["formula_count"], os_cache="warm/uncontrolled")
        for readonly in (True, False):
            samples = [sample(path, rows, readonly) for _ in range(repeats)]
            result["readonly" if readonly else "writable"] = dict(
                samples=samples, median={key: statistics.median(s[key] for s in samples) for key in samples[0]})
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    args.output.write_text(json.dumps(measure(args.rows, args.repeats), indent=2) + "\n", encoding="utf-8")
