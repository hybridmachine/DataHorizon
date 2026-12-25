# SPDX-License-Identifier: GPL-3.0-only
"""Measure saved views: what they add to edits, what a change of names or columns costs, Undo, opening, and reading them.

Every view reads the same source, which is the worst case for an edit of that source. The rows of --rows are written straight
into the file. Results are specific to the host; run it on an idle computer.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "service"), str(ROOT / "tests")]
from datahorizon.engine import Workbook  # noqa: E402
from datahorizon.formula import column_name  # noqa: E402
from live_source_benchmark import fill, mutate, rounded, timed  # noqa: E402


def definitions(count, columns):
    """Measure ``count`` views that each show every one of ``columns`` columns."""
    result = {"views": count, "columns": columns}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "views.dhwb"
        with closing(Workbook(path, create=True)) as book:
            names = [f"Column name {col:03}" for col in range(columns)]
            mutate(book, action="edit", sheet="Sheet1", cells=[
                dict(row=row, col=col, source=source if row == 1 else "1", kind="auto") for row in (1, 2) for col, source in enumerate(names, 1)])
            mutate(book, action="source_save", name="Wide", reference=f"Sheet1!A1:{column_name(columns)}2")

            def median(*requests):
                times = [timed(book, **request) for request in requests]
                return next((value for value in times if isinstance(value, str)), None) or statistics.median(times)
            cell = [dict(action="edit", sheet="Sheet1", cells=[dict(row=9, col=300, source=str(value), kind="auto")]) for value in range(5)]
            result["one-cell edit without views"] = median(*cell)
            result["row insert and Undo without views"] = median(dict(action="rows_insert", sheet="Sheet1", start=9), dict(action="undo"))
            for number in range(count):
                result["save the last view"] = timed(book, action="view_save", name=f"V{number}", sql="SELECT * FROM Wide")
            result["one-cell edit"] = median(*cell)
            result["row insert and Undo"] = median(dict(action="rows_insert", sheet="Sheet1", start=9), dict(action="undo"))
            header = dict(action="edit", sheet="Sheet1", cells=[dict(row=1, col=2, source="Fresh", kind="auto")])
            result["rename a used column"] = timed(book, **header)
            result["undo the rename"] = timed(book, action="undo")
            started = time.perf_counter()
            code = timed(book, action="columns_delete", sheet="Sheet1", start=2)
            result["ask before deleting a used column"] = time.perf_counter() - started if code == "VIEW_REVIEW_REQUIRED" else code
        started = time.perf_counter()
        with closing(Workbook(path)) as book:
            result["open"] = time.perf_counter() - started
            started = time.perf_counter()
            book.info()
            result["check every view after opening"] = time.perf_counter() - started
    return result


def reading(rows):
    """Compare a view with the source it reads, from another program."""
    result = {"rows": rows}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "rows.dhwb"
        fill(path, rows, False)
        with closing(Workbook(path)) as book:
            mutate(book, action="source_save", name="Orders", reference=f"Sheet1!A1:H{rows + 1}")
            mutate(book, action="view_save", name="Plain", sql="SELECT * FROM Orders")
            mutate(book, action="view_save", name="Regions", sql="SELECT Region, sum(Total) AS Total FROM Orders GROUP BY Region")
            mutate(book, action="view_save", name="Best", sql="SELECT Region FROM Regions ORDER BY Total DESC LIMIT 1")
            result["insert a row in the source"] = timed(book, action="rows_insert", sheet="Sheet1", start=5)
        for label, sql in {"total of the source": "SELECT sum(Total) FROM Orders", "total of a view that shows it": "SELECT sum(Total) FROM Plain",
                           "grouped total": "SELECT Region,sum(Total) FROM Orders GROUP BY Region", "view with the grouped total": "SELECT * FROM Regions",
                           "view on that view": "SELECT * FROM Best"}.items():
            times = []
            for _ in range(3):
                with closing(sqlite3.connect(path)) as db:
                    started = time.perf_counter()
                    db.execute(sql).fetchall()
                    times.append(time.perf_counter() - started)
            result[label] = statistics.median(times)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--views", type=int, nargs="+", default=[1, 8, 64])
    parser.add_argument("--columns", type=int, nargs="+", default=[8, 254])
    parser.add_argument("--rows", type=int, nargs="*", default=[1_000, 100_000])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {"host": {"system": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
              "definitions": [rounded(definitions(count, columns)) for columns in args.columns for count in args.views],
              "reading": [rounded(reading(rows)) for rows in args.rows]}
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8", newline="\n")
    print(text, end="")


if __name__ == "__main__":
    main()
