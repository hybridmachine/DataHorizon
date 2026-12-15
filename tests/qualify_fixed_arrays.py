# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the native fixed array bounds and recovery on disposable workbooks."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import sqlite3
import tempfile

from datahorizon import fixed_arrays
from datahorizon.client import APIError
from datahorizon.engine import Workbook, encoded
from datahorizon.recovery import inspect_native
from qualify_attachments import _check_sqlite_integrity, _start_service
from qualify_validations import finish


def check_error(book, expected, *args):
    state = book.state
    try:
        book.set_fixed_array(*args)
    except APIError as error:
        assert error.body["code"] == expected and error.body["outcome"] == "rolled_back", error.body
        assert state == book.state
        return error.body["code"]
    raise AssertionError(f"Expected {expected}")


def child(book, row, col):
    result = book.read(r1=row, r2=row, c1=col, c2=col)
    assert result.get("fixed_arrays"), result
    cell, = result["cells"]
    assert cell["calculation"] == "current", cell
    return cell["value"]


def projection(work):
    path = work / "capacity.dhwb"
    rows = fixed_arrays.MAX_SPILL_CELLS
    result = {"rows": rows}
    svc = _start_service(work / "projection", "projection")
    try:
        with closing(svc.client.open(path, create=True)) as book:
            book.set(1, 1, "3")
            book.set(1, 6, f"=SUM(B{rows}:E{rows})")
            for col in range(2, 6):
                with svc.measure(f"set_column_{col}"):
                    book.set_fixed_array(1, col, rows, col, f"=SEQUENCE({rows},1,A1)")
                with svc.measure(f"last_child_{col}"):
                    assert child(book, rows, col) == rows + 2
            with svc.measure("read_dependent"):
                assert book.read(r1=1, r2=1, c1=6, c2=6)["cells"][0]["value"] == 4 * (rows + 2)
            with svc.measure("last_child_clipboard"):
                clip = svc.client.request(book.base + "/clipboard", dict(r1=rows, r2=rows, c1=5, c2=5))
                assert clip["fixed_arrays"] == [[1, 5, rows, 5]]
                cell, = clip["cells"]
                assert cell["fixed_array_member"] and cell["value"] == rows + 2
            result["one_over_array"] = check_error(book, "LIMIT", 1, 7, rows + 1, 7, "=1")
            result["one_over_book"] = check_error(book, "LIMIT", 1, 7, 1, 7, "=1")
            with svc.measure("edit_and_read"):
                book.set(1, 1, "4")
                assert book.read(r1=1, r2=1, c1=6, c2=6)["cells"][0]["value"] == 4 * (rows + 3)
        with svc.measure("reopen_and_read"):
            with closing(svc.client.open(path, readonly=True)) as book:
                assert child(book, rows, 4) == rows + 3
    finally:
        finish(svc, result)
    _check_sqlite_integrity(path)
    assert inspect_native(path)["inputs"]["inputs_valid"]
    with closing(sqlite3.connect(path)) as db:
        result["stored_cells"] = db.execute("SELECT count(*) FROM cells").fetchone()[0]
        assert result["stored_cells"] == 6
    return result


def owners(work):
    path = work / "owners.dhwb"
    n = fixed_arrays.MAX_ARRAYS
    with closing(Workbook(path, create=True)) as book:
        sid = book.sheet("Sheet1")
        book.db.execute("BEGIN IMMEDIATE")
        book.ensure_v17()
        book.db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,1,?,'=SEQUENCE(3)')",
                            ((sid, col) for col in range(1, n + 1)))
        book.db.execute("INSERT INTO dh_objects VALUES(?,?,?,?)",
                        (fixed_arrays.NAMESPACE, fixed_arrays.ID, sid,
                         encoded({"ranges": [[1, col, 3, col] for col in range(1, n + 1)]})))
        book.db.execute("COMMIT")
    result = {"reservations": n}
    svc = _start_service(work / "catalog", "catalog")
    try:
        with svc.measure("open"):
            book = svc.client.open(path)
        with closing(book):
            with svc.measure("narrow_read"):
                assert child(book, 3, n) == 3
            with svc.measure("wide_read"):
                read = book.read(r1=3, r2=3, c1=1, c2=n)
                assert len(read["fixed_arrays"]) == len(read["cells"]) == n
                assert all(c["value"] == 3 for c in read["cells"])
            result["one_over_count"] = check_error(book, "LIMIT", 1, n+1, 1, n+1, "=42")
            with svc.measure("delete_restore_read"):
                book.delete_fixed_array(1, n, 3, n)
                book.apply("undo")
                assert child(book, 3, n) == 3
    finally:
        finish(svc, result)
    _check_sqlite_integrity(path)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-evidence", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    data = dict(platform=platform.platform(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                samples=[])
    for _ in range(args.repeats):
        with tempfile.TemporaryDirectory() as tmp:
            data["samples"].append(dict(projection=projection(Path(tmp)), catalog=owners(Path(tmp))))
    output = json.dumps(data, indent=2) + "\n"
    print(output, end="")
    if args.write_evidence:
        args.write_evidence.write_text(output, encoding="utf-8")


if __name__ == "__main__":
    main()
