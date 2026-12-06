# SPDX-License-Identifier: GPL-3.0-only
"""Compare thread and spawned-process page evaluation with the same service writer."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing, nullcontext
import json
import multiprocessing
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import uuid

from benchmark import peak_rss
from calculation_fixture import expected_value
from calculation_stage3_benchmark import _populate_fixture_store
from datahorizon.calculation_store import CalculationStore
from datahorizon.calculation_worker import evaluate_page
from datahorizon.engine import Workbook


def no_cancel():
    pass


def evaluate_in_child(path, private, sheet, cursor, indexed_only, spill_candidates=None, clock=None):
    return evaluate_page(path, private, sheet, cursor, no_cancel, indexed_only, spill_candidates=spill_candidates, clock=clock)


def measure(path, rows, mode):
    start_load = os.getloadavg() if hasattr(os, "getloadavg") else None
    first_page = threading.Event()
    with (ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
          if mode == "process" else nullcontext()) as pool:
        def evaluate(path, private, sheet, cursor, checkpoint, indexed_only, **kwargs):
            first_page.set()
            if pool:
                return pool.submit(
                    evaluate_in_child,
                    path,
                    private,
                    sheet,
                    cursor,
                    indexed_only,
                    kwargs.get("spill_candidates"),
                    kwargs.get("clock"),
                ).result()
            return evaluate_page(path, private, sheet, cursor, checkpoint, indexed_only, **kwargs)

        with patch("datahorizon.calculation_worker.evaluate_page", evaluate):
            start = time.monotonic()
            with closing(Workbook(path)) as book, closing(sqlite3.connect(path)) as reader:
                sheet = book.sheet("Sheet1")
                store = CalculationStore(reader, "main")
                final = expected_value(rows, "Sheet1", rows, 10)
                write_ms = []
                largest_batch = 0
                flush = book.flush_results
                def timed_flush(batch, *, prepared_digests):
                    nonlocal largest_batch
                    begin = time.monotonic()
                    committed = flush(batch, prepared_digests=prepared_digests)
                    if committed:
                        write_ms.append((time.monotonic()-begin)*1000)
                        largest_batch = max(largest_batch, len(batch))
                    return committed
                book.flush_results = timed_flush
                book.start_calculation_worker()
                opening = time.monotonic() - start
                open_verified = book.verified
                assert first_page.wait(10)
                ack = []
                def edit(value):
                    begin = time.monotonic()
                    with book.lock:
                        book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex,
                                         expected_state=book.state(), cells=[dict(row=1, col=1, source=value)]))
                    ack.append((time.monotonic()-begin)*1000)
                def wait(row, expected):
                    deadline = time.monotonic()+120
                    while store.result((sheet, row, 10)) != (True, expected):
                        if time.monotonic() > deadline:
                            raise TimeoutError(f"Missing result at row {row}")
                        time.sleep(.01)
                edit("10")
                wait(1, 10)
                start = time.monotonic()
                edit("21")
                wait(1, 21)
                first_current = time.monotonic()-start
                wait(rows, final+20)
                elapsed = time.monotonic()-start
                skips = book.store_skips
    return dict(executor=mode, rows=rows, start_load=start_load, open_s=opening, open_verified=open_verified, edit_ms=ack,
                first_row_s=first_current, last_row_s=elapsed, store_skips=skips,
                max_batch=largest_batch, median_publish_ms=statistics.median(write_ms), max_publish_ms=max(write_ms),
                parent_peak_bytes=peak_rss(), child_peak_bytes=peak_rss(children=True))


def recover(path, rows):
    child = Path(__file__).with_name("test_calculation_worker.py")
    killed = subprocess.run([sys.executable, str(child), "--child", str(path), "during"], timeout=120)
    if killed.returncode != 74:
        raise RuntimeError(f"Child did not exit at the worker publication boundary: {killed.returncode}")
    with closing(sqlite3.connect(path)) as db:
        store = CalculationStore(db, "main")
        sheet, = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()
        key = sheet, rows, 10
        assert store.result((sheet, 1, 10)) == (True, 10)
        assert not store.result(key)[0]
        partial = store.formula_count()
        start = time.monotonic()
        with closing(Workbook(path)) as book:
            book.start_calculation_worker()
            expected = expected_value(rows, "Sheet1", rows, 10) + 9
            while store.result(key) != (True, expected):
                if time.monotonic() - start > 120:
                    raise TimeoutError("Reopened worker did not finish the running total")
                time.sleep(.01)
            return dict(rows=rows, results_surviving_kill=partial, last_row_value=expected,
                        open_to_last_row_s=time.monotonic()-start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--measure", choices=("thread", "process"))
    parser.add_argument("--workbook", type=Path)
    args = parser.parse_args()
    if args.rows < 1 or args.repeats < 1:
        parser.error("--rows and --repeats must be positive")
    if args.measure:
        print(json.dumps(measure(args.workbook, args.rows, args.measure)))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)/"seed.dhwb"
            _populate_fixture_store(base, args.rows)
            results = []
            for repeat in range(args.repeats):
                order = ("thread", "process") if repeat % 2 == 0 else ("process", "thread")
                for executor in order:
                    target = Path(tmp)/f"{executor}.dhwb"
                    shutil.copyfile(base, target)
                    result = subprocess.check_output([sys.executable, __file__, "--rows", str(args.rows),
                                                      "--measure", executor, "--workbook", str(target)])
                    results.append(json.loads(result))
            restart = recover(base, args.rows) if args.rows > 128 else None
            print(json.dumps(dict(platform=platform.platform(), python=platform.python_version(),
                                  sqlite=sqlite3.sqlite_version, samples=results, restart=restart,
                                  end_load=os.getloadavg() if hasattr(os, "getloadavg") else None), indent=2))
