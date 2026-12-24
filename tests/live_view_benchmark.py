# SPDX-License-Identifier: GPL-3.0-only
"""Measure what the typed cell column of native format 18 costs.

One generated XLSX file is imported through the SDK and a real LocalService into new workbooks of the current default
format and of format 18, alternating, so both see the same input and host load. The upgrade a workbook runs for its
first source or view is timed separately, on the workbooks imported in the default format. Raw inserts of the same cells
show the column's cost without the import around it. Results are specific to the host; the OS cache is not controlled.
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
sys.path[:0] = [str(ROOT / "service"), str(ROOT / "tests" / "fixtures")]
from datahorizon import cell_values, engine  # noqa: E402
from datahorizon.client import LocalService  # noqa: E402
from generate_large_xlsx import generate  # noqa: E402


def upgrade(path):
    """Upgrade one closed workbook to format 18; return the seconds the transaction took."""
    with closing(engine.Workbook(path)) as book:
        started = time.perf_counter()
        book.db.execute("BEGIN IMMEDIATE")
        book.deadline = time.monotonic() + 300
        book.ensure_v18()
        book.db.execute("UPDATE dh_meta SET revision=revision+1")
        book.db.execute("COMMIT")
        return time.perf_counter() - started


def imported(client, source, path, typed_column):
    client.open(path, create=True).close()
    if typed_column:
        upgrade(path)
    started = time.perf_counter()
    summary = client.prepare_spreadsheet_file(str(source))
    prepared = time.perf_counter()
    with client.open(path) as book:
        opened = time.perf_counter()
        book.import_staged(summary)
        applied = time.perf_counter()
    return {"prepare_seconds": prepared - started, "apply_seconds": applied - opened}


def raw_insert(path, typed_column):
    """Insert the cells of an imported workbook into an empty table, with and without the column."""
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute("SELECT sheet_id,row,col,source,kind,style FROM cells").fetchall()
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("CREATE TABLE sheets(id TEXT PRIMARY KEY);" + (cell_values.CELLS if typed_column else engine.SCHEMA[
            engine.SCHEMA.index("CREATE TABLE cells"):engine.SCHEMA.index("CREATE TABLE operations")]))
        started = time.perf_counter()
        db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind,style) VALUES(?,?,?,?,?,?)", rows)
        return time.perf_counter() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cells", type=int, default=200_000)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    runs = {"default": [], "typed": []}
    upgrades, raw, sizes = [], {"default": [], "typed": []}, {}
    with tempfile.TemporaryDirectory(prefix="datahorizon-live-view-") as temp:
        source = Path(temp) / "source.xlsx"
        generate(source, args.cells)
        with LocalService() as client:
            for sample in range(args.samples):
                for name in (("default", "typed"), ("typed", "default"))[sample % 2]:
                    path = Path(temp) / f"{name}-{sample}.dhwb"
                    runs[name].append(imported(client, source, path, name == "typed"))
                    sizes[name] = path.stat().st_size
        for sample in range(args.samples):
            path = Path(temp) / f"default-{sample}.dhwb"
            for name in raw:
                raw[name].append(raw_insert(path, name == "typed"))
            upgrades.append(upgrade(path))
    median = {name: {key: round(statistics.median(run[key] for run in values), 3) for key in values[0]}
              for name, values in runs.items()}
    prepare = statistics.median(run["prepare_seconds"] for name in runs for run in runs[name])
    report = {
        "host": {"system": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "cells": args.cells, "samples": args.samples, "import_median": median,
        # Preparing does not depend on the format, so both formats share its median and its noise stays out of the ratio.
        "import_slowdown": round((prepare + median["typed"]["apply_seconds"]) / (prepare + median["default"]["apply_seconds"]), 3),
        "apply_slowdown": round(median["typed"]["apply_seconds"] / median["default"]["apply_seconds"], 3),
        "raw_insert_median": {name: round(statistics.median(values), 3) for name, values in raw.items()},
        "first_upgrade_seconds": [round(value, 3) for value in upgrades],
        "file_bytes": sizes, "runs": runs,
    }
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
