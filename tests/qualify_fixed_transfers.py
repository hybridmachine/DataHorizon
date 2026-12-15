# SPDX-License-Identifier: GPL-3.0-only
"""Measure reviewed fixed array imports, last-child edits and both streamed writers via REST."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import sqlite3
import tempfile

from datahorizon.client import APIError
from datahorizon.formulas.arrays import MAX_SPILL_CELLS
from ods_builder import workbook_bytes as ods
from qualify_attachments import _check_sqlite_integrity, _start_service
from qualify_validations import finish
from xlsx_builder import workbook_bytes as xlsx


def fixture(path, n):
    """A stale result in every row. ODS uses a single repeated run, XLSX uses explicit cells."""
    if path.suffix == ".ods":
        data = ods({"Sheet1": f"""
          <table:table-row>
            <table:table-cell office:value-type="float" office:value="2"/>
            <table:table-cell table:formula="of:=SEQUENCE({n};1;[.A1])"
              table:number-matrix-columns-spanned="1" table:number-matrix-rows-spanned="{n}"
              office:value-type="float" office:value="-1"/>
            <table:table-cell table:formula="of:=[.B{n}]+1" office:value-type="float" office:value="0"/>
          </table:table-row>
          <table:table-row table:number-rows-repeated="{n-1}">
            <table:table-cell/><table:table-cell office:value-type="float" office:value="-1"/>
          </table:table-row>"""})
    else:
        first = (f'<row r="1"><c r="A1"><v>2</v></c>'
                 f'<c r="B1"><f t="array" ref="B1:B{n}">_xlfn.SEQUENCE({n},1,A1)</f><v>-1</v></c>'
                 f'<c r="C1"><f>B{n}+1</f><v>0</v></c></row>')
        data = xlsx({"Sheet1": first + "".join(
            f'<row r="{r}"><c r="B{r}"><v>-1</v></c></row>' for r in range(2, n+1))})
    path.write_bytes(data)


def check(book, n, expected):
    read = book.read(r1=n, r2=n, c1=2, c2=2)
    assert read["fixed_arrays"] == [[1, 2, n, 2]], read
    cell, = read["cells"]
    assert cell["value"] == expected and cell["calculation"] == "current", cell
    assert book.read(r1=1, r2=1, c1=3, c2=3)["cells"][0]["value"] == expected+1


def sample(root, fmt, n):
    source, native = root / f"source.{fmt}", root / "book.dhwb"
    fixture(source, n)
    result = dict(format=fmt, rows=n, input_bytes=source.stat().st_size)
    service = _start_service(root / "service", fmt)
    try:
        client = service.client
        with service.measure("prepare"):
            summary = client.prepare_spreadsheet_file(source, mode="mixed", local=True)
        assert summary["report_entries"] == [] and summary["stored_cells"] == 3, summary
        assert summary["sheets"][0]["fixed_arrays"] == [[1, 2, n, 2]]
        with closing(client.open(native, create=True)) as book:
            with service.measure("apply"):
                book.import_staged(summary)
            with service.measure("last_and_dependent"):
                check(book, n, n+1)
            with service.measure("edit_and_read"):
                book.set(1, 1, "4")
                check(book, n, n+3)
            for target in ("xlsx", "ods"):
                out = root / f"output.{target}"
                restored = root / f"return-{target}.dhwb"
                with service.measure("export_" + target):
                    book.export_spreadsheet_file(out)
                result[target + "_bytes"] = out.stat().st_size
                with service.measure("restore_" + target):
                    saved = client.prepare_spreadsheet_file(out, mode="formulas", local=True)
                    assert saved["report_entries"] == [] and saved["stored_cells"] == 3, saved
                    with closing(client.open(restored, create=True)) as new:
                        new.import_staged(saved)
                        check(new, n, n+3)
                _check_sqlite_integrity(restored)
        with closing(client.open(native, readonly=True)) as book:
            check(book, n, n+3)
        if n == MAX_SPILL_CELLS:
            bad = root / f"oversize.{fmt}"
            fixture(bad, n+1)
            try:
                client.prepare_spreadsheet_file(bad, mode="mixed", local=True)
            except APIError as err:
                assert err.body["code"] == "LIMIT", err.body
                result["one_over"] = err.body["code"]
            else:
                raise AssertionError("Accepted a matrix over the limit")
    finally:
        finish(service, result)
    _check_sqlite_integrity(native)
    with closing(sqlite3.connect(native)) as db:
        result["stored_inputs"] = db.execute("SELECT count(*) FROM cells").fetchone()[0]
        assert result["stored_inputs"] == 3
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-evidence", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    results = dict(platform=platform.platform(), python=platform.python_version(),
                   sqlite=sqlite3.sqlite_version, samples=[])
    for _ in range(args.repeats):
        for fmt in ("xlsx", "ods"):
            with tempfile.TemporaryDirectory() as tmp:
                results["samples"].append(sample(Path(tmp), fmt, MAX_SPILL_CELLS))
    data = json.dumps(results, indent=2) + "\n"
    if args.write_evidence:
        args.write_evidence.write_text(data, encoding="utf-8")
    print(data, end="")


if __name__ == "__main__":
    main()
