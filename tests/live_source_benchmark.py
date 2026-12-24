# SPDX-License-Identifier: GPL-3.0-only
"""Measure live sources: creating the first one, reading them, and what they add to an edit.

Each row has six literal cells, one formula and one text key. The cells are written straight into a default-format file,
so the size does not depend on import time. "Outside" is a plain sqlite3 connection. "Managed" is a query job, which
copies the workbook first. Results are specific to the host; run it on an idle computer.
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "service")]
from datahorizon.engine import EngineError, Workbook  # noqa: E402
from datahorizon.query_jobs import QueryJobs  # noqa: E402

HEADERS = ["Id", "Customer", "Region", "Qty", "Price", "Discount", "Cost", "Total"]
QUERIES = {
    "total": "SELECT sum(Total) FROM Orders",
    "filter": "SELECT count(*) FROM Orders WHERE Qty=7",
    "join and group": "SELECT c.Name,sum(o.Total) FROM Orders o JOIN Customers c ON c.Id=o.Customer GROUP BY c.Name",
}


def mutate(book, **request):
    return book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=book.state(), **request))


def fill(path, rows, formulas):
    """Write the example data into a new default-format workbook, as an outside tool would."""
    with closing(Workbook(path, create=True)) as book:
        mutate(book, action="sheet_add", name="People")
        ids = dict(book.db.execute("SELECT name,id FROM sheets"))
    orders, people = ids["Sheet1"], ids["People"]

    def cells():
        for col, name in enumerate(HEADERS, 1):
            yield orders, 1, col, name, "auto", "{}"
        for row in range(2, rows + 2):
            total = f"=D{row}*E{row}" if formulas else str(row % 40 * 2.5)
            for col, source in enumerate((str(row), f"C{row % 1000}", ("West", "East", "North")[row % 3], str(row % 40), "2.5",
                                          "0", str(row % 17), total), 1):
                yield orders, row, col, source, "auto", "{}"
        for col, name in enumerate(("Id", "Name"), 1):
            yield people, 1, col, name, "auto", "{}"
        for number in range(1000):
            yield people, number + 2, 1, f"C{number}", "auto", "{}"
            yield people, number + 2, 2, f"Customer {number}", "auto", "{}"
    with closing(sqlite3.connect(path)) as db, db:
        db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind,style) VALUES(?,?,?,?,?,?)", cells())


def edit_seconds(book, count=9):
    """Return the median seconds of one-cell edits outside every source."""
    times = []
    for number in range(count):
        started = time.perf_counter()
        mutate(book, action="edit", sheet="Sheet1", cells=[dict(row=1, col=20, source=str(number), kind="auto")])
        times.append(time.perf_counter() - started)
    return statistics.median(times)


def ready_seconds(path, name="Orders", limit=300):
    started = time.perf_counter()
    while time.perf_counter() - started < limit:
        try:
            with closing(sqlite3.connect(path)) as db:
                db.execute(f"SELECT count(*),sum(_errors) FROM {name}").fetchone()  # Reads every row, unlike LIMIT 1.
            return time.perf_counter() - started
        except sqlite3.OperationalError:
            time.sleep(.02)
    return None


def managed_seconds(book, jobs, sql):
    started, job = time.perf_counter(), str(uuid.uuid4())
    jobs.start(dict(job_id=job, sql=sql, expected_state=book.state()))
    while (view := jobs.access(job))["status"] == "running":
        time.sleep(.005)
    seconds = time.perf_counter() - started
    jobs.access(job, "release")
    return seconds if view["status"] == "completed" else view["error"]["code"]


def measure(rows, formulas, samples):
    result = {"rows": rows, "cells": rows * len(HEADERS), "formulas": formulas}
    with tempfile.TemporaryDirectory(prefix="datahorizon-live-source-") as temp:
        path = Path(temp) / "source.dhwb"
        fill(path, rows, formulas)
        with closing(Workbook(path)) as book:
            book.start_calculation_worker()
            book.wait_for_calculation(timeout=30)
            result["edit_before"] = edit_seconds(book)
            for name, reference in (("Orders", f"Sheet1!A1:H{rows + 1}"), ("Customers", "People!A1:B1001")):
                started = time.perf_counter()
                try:
                    mutate(book, action="source_save", name=name, reference=reference)
                except EngineError as error:
                    result[f"create {name}"] = error.body["code"]
                    return result
                result[f"create {name}"] = time.perf_counter() - started
            result["ready_after_create"] = ready_seconds(path)
            result["edit_after"] = edit_seconds(book)
            result["ready_after_edit"] = ready_seconds(path)
            started = time.perf_counter()
            mutate(book, action="edit", sheet="Sheet1", cells=[dict(row=2, col=4, source="9", kind="auto")])
            result["edit_inside"] = time.perf_counter() - started
            result["ready_after_edit_inside"] = ready_seconds(path)
            result["outside"], result["managed"] = {}, {}
            with closing(sqlite3.connect(path)) as db:
                for label, sql in QUERIES.items():
                    times = []
                    for _ in range(samples):
                        started = time.perf_counter()
                        db.execute(sql).fetchall()
                        times.append(time.perf_counter() - started)
                    result["outside"][label] = statistics.median(times)
            jobs = QueryJobs(book)
            for label, sql in QUERIES.items():
                result["managed"][label] = managed_seconds(book, jobs, sql)
            jobs.close()
        result["file_bytes"] = path.stat().st_size
    return result


def rounded(value):
    if isinstance(value, dict):
        return {key: rounded(item) for key, item in value.items()}
    return round(value, 3) if isinstance(value, float) else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, nargs="+", default=[10_000, 100_000])
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--literals", action="store_true", help="Use a literal instead of a formula in the Total column")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {"host": {"system": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
              "samples": args.samples, "runs": [rounded(measure(rows, not args.literals, args.samples)) for rows in args.rows]}
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")


if __name__ == "__main__":
    main()
