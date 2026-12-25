# SPDX-License-Identifier: GPL-3.0-only
"""Measure live sources: creating the first one, reading them, and what they add to an edit.

Structural edits are measured with more and more sources over the same large range, the worst case for their scans.

With --beside it measures edits of names, filters and sheet tables beside a source of three rows, while the workbook has
that many formulas. Background calculation is off there, so the times are those of the edits alone.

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
from datahorizon.formula import column_name  # noqa: E402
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


def structural_seconds(book, count):
    """Return the median seconds, or the error code, of edits that change the shape of the workbook."""
    result = {}
    for label, request in (("add a sheet", dict(action="sheet_add")), ("rename a sheet", dict(action="sheet_rename", sheet="People")),
                           ("insert a row in another sheet", dict(action="rows_insert", sheet="People", start=5, count=1)),
                           ("save a name", dict(action="name_save", reference="People!A1:B2"))):
        times = []
        for _ in range(count):
            named = {} if request["action"] == "rows_insert" else dict(name=f"N{uuid.uuid4().hex}"[:20])
            book.wait_for_calculation(timeout=30)
            started = time.perf_counter()
            try:
                mutate(book, **request, **named)
            except EngineError as error:
                times = error.body["code"]
                break
            times.append(time.perf_counter() - started)
            if request["action"] == "sheet_rename":
                mutate(book, action="sheet_rename", sheet=named["name"], name="People")
        result[label] = times if isinstance(times, str) else statistics.median(times)
    # An edit of this size needs the service's confirmed structural path.
    started = time.perf_counter()
    book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=book.state(), action="rows_insert", sheet="Sheet1", start=5, count=1),
                large_structure_progress=lambda _: None)
    result["insert a row in the sources"] = time.perf_counter() - started
    return result


def add_sources(book, wanted):
    """Add sources over the range of Orders. Return the seconds, or the error code, of creating the last one."""
    last = None
    while len(book.info()["sources"]) < wanted:
        started = time.perf_counter()
        try:
            mutate(book, action="source_save", name=f"More{len(book.info()['sources'])}", defined_name="Orders")
        except EngineError as error:
            return error.body["code"]
        last = time.perf_counter() - started
    return last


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
            shapes = {"0": structural_seconds(book, samples)}
            for name, reference in (("Orders", f"Sheet1!A1:H{rows + 2}"), ("Customers", "People!A1:B1001")):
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
            for wanted in (2, 8, 64):
                created = add_sources(book, wanted)
                shapes[str(wanted)] = {**({"create the last source": created} if created else {}), **structural_seconds(book, samples),
                                       "edit one cell": edit_seconds(book), "ready again": ready_seconds(path)}
            result["structural edits by number of sources"] = shapes
        result["file_bytes"] = path.stat().st_size
    return result


def measure_beside(formulas, samples):
    """Return the median seconds of edits without and with a small source, for formulas in different places."""
    result = {"formulas": formulas}
    for label, text in (("=ROUND(A1*1.2,2)", "=ROUND(A{0}*1.2,2)"), ("=A1*2", "=A{0}*2")):
        # Where the formulas start decides what a source must check: only an array above or left of it can fill its cells.
        for place, sheet, top, left in (("on another sheet", "People", 1, 1), ("right of the source", "Sheet1", 1, 1),
                                        ("above the source", "Sheet1", formulas + 5, 6)):
            col = 8 if place == "right of the source" else 3
            with tempfile.TemporaryDirectory(prefix="datahorizon-live-source-") as temp:
                path = Path(temp) / "beside.dhwb"
                with closing(Workbook(path, create=True)) as book:
                    mutate(book, action="sheet_add", name="People")
                    ids = dict(book.db.execute("SELECT name,id FROM sheets"))
                with closing(sqlite3.connect(path)) as db, db:
                    db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,?,?,?)", (
                        (ids["Sheet1"], row, at, value) for row in range(1, formulas + 1)
                        for at, value in ((col - 1, str(row)), (col, text.format(row)))))
                    db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,?,?,?)", (
                        (ids[sheet], top + row, left, value) for row, value in enumerate(("Total", "1", "2"))))
                first, last = f"{sheet}!{column_name(left)}{top}", f"{column_name(left)}{top + 2}"
                times = {}
                with closing(Workbook(path)) as book:
                    for step, source in (("without", False), ("with", True)):
                        if source:
                            times["create the source"] = timed(book, action="source_save", name="Small", reference=f"{first}:{last}")
                        for number in range(samples):
                            tag = f"{step}{number}x"
                            for edit, request in (
                                    ("save a name", dict(action="name_save", name=tag, reference=f"{first}:{last}")),
                                    ("save a sheet table", dict(action="sheet_table_save", sheet="People", name=tag + "t", r1=20 + 9 * number,
                                                                c1=20 + source, r2=22 + 9 * number, c2=20 + source)),
                                    ("undo it", dict(action="undo")),
                                    ("set a filter", dict(action="auto_filter_set", sheet="People", r1=90, c1=1, r2=92 + number, c2=2)),
                                    ("edit one cell", dict(action="edit", sheet=sheet, cells=[
                                        dict(row=top + 1, col=left, source=str(number), kind="auto")]))):
                                times.setdefault(edit, {}).setdefault(step, []).append(timed(book, **request))
                result.setdefault(label, {})[place] = {
                    edit: value if not isinstance(value, dict) else {step: middle(taken) for step, taken in value.items()}
                    for edit, value in times.items()}
    return result


def timed(book, **request):
    """Return the seconds that an edit took, or its error code."""
    started = time.perf_counter()
    try:
        mutate(book, **request)
    except EngineError as error:
        return error.body["code"]
    return time.perf_counter() - started


def middle(times):
    return next((value for value in times if isinstance(value, str)), None) or statistics.median(times)


def rounded(value):
    if isinstance(value, dict):
        return {key: rounded(item) for key, item in value.items()}
    return round(value, 3) if isinstance(value, float) else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, nargs="+", default=[10_000, 100_000])
    parser.add_argument("--beside", type=int, nargs="+", help="Measure edits beside a small source with this many formulas instead")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--literals", action="store_true", help="Use a literal instead of a formula in the Total column")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {"host": {"system": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
              "samples": args.samples}
    if args.beside:
        report["beside a small source"] = [rounded(measure_beside(count, args.samples)) for count in args.beside]
    else:
        report["runs"] = [rounded(measure(rows, not args.literals, args.samples)) for rows in args.rows]
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")


if __name__ == "__main__":
    main()
