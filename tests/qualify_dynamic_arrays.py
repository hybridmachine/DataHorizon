# SPDX-License-Identifier: GPL-3.0-only
"""Measure staged XLSX dynamic arrays and the last visible spill cell through REST."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
from statistics import median
import sqlite3
import tempfile
import time
import zipfile

from datahorizon.client import APIError
from datahorizon.formulas.arrays import MAX_SPILL_CELLS
from qualify_attachments import _check_sqlite_integrity, _start_service
from qualify_validations import finish

TEMPLATE = Path(__file__).parent / "fixtures" / "corpus" / "dynamic-arrays.xlsx"


def fixture(path, rows):
    """Produce every cache row explicitly, with an incorrect value."""
    sheet = "xl/worksheets/sheet1.xml"
    with zipfile.ZipFile(TEMPLATE) as src, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name in src.namelist():
            if name != sheet:
                out.writestr(name, src.read(name))
        head, tail = src.read(sheet).split(b"<sheetData>")
        with out.open(sheet, "w") as part:
            part.write(head + b"<sheetData>")
            part.write((f'<row r="1"><c r="A1"><v>{rows}</v></c>'
                        f'<c r="B1" cm="1"><f t="array" ref="B1:B{rows}">_xlfn.SEQUENCE(A1)</f>'
                        f'<v>-1</v></c><c r="C1"><f>B{rows}+1</f><v>0</v></c></row>').encode())
            for r in range(2, rows + 1):
                part.write(f'<row r="{r}"><c r="B{r}"><v>-1</v></c></row>'.encode())
            part.write(b"</sheetData>" + tail.split(b"</sheetData>")[1])


def sample(work, rows):
    path, native, out = work / "source.xlsx", work / "array.dhwb", work / "anchor.xlsx"
    fixture(path, rows)
    result = {"rows": rows, "input_bytes": path.stat().st_size}
    svc = _start_service(work / "service", "arrays")
    try:
        with svc.measure("stage"):
            summary = svc.client.prepare_spreadsheet_file(path, mode="mixed", local=True)
        assert summary["report_entries"] == [] and summary["stored_cells"] == 3, summary
        result["staged_inputs"] = summary["stored_cells"]
        with closing(svc.client.open(native, create=True)) as book:
            with svc.measure("apply"):
                book.import_staged(summary)
            for phase in ("first_last_cell", "repeat_last_cell"):
                with svc.measure(phase):
                    cell, = book.read(r1=rows, r2=rows, c1=2, c2=2)["cells"]
                assert cell["spill_origin"] == "B1" and cell["value"] == rows, cell
            for mode in ("cached", "fresh"):
                readings = []
                with svc.measure("warm_" + mode):
                    for _ in range(9):
                        start = time.perf_counter()
                        cell, = book.read(r1=rows, r2=rows, c1=2, c2=2, calculation=mode)["cells"]
                        readings.append(round(1000 * (time.perf_counter() - start), 3))
                        assert cell["spill_origin"] == "B1" and cell["value"] == rows, cell
                result[mode + "_ms"] = {"samples": readings, "median": median(readings), "max": max(readings)}
            assert book.read(r1=1, r2=1, c1=3, c2=3)["cells"][0]["value"] == rows + 1
            with svc.measure("stream_export"):
                book.export_spreadsheet_file(out)
            result["output_bytes"] = out.stat().st_size
            with svc.measure("shrink_and_read_dependent"):
                book.set(1, 1, "2")
                assert book.read(r1=1, r2=1, c1=3, c2=3)["cells"][0]["value"] == 1
                assert not book.read(r1=rows, r2=rows, c1=2, c2=2)["cells"]
        _check_sqlite_integrity(native)
        with closing(sqlite3.connect(native)) as db:
            assert db.execute("SELECT count(*) FROM cells").fetchone()[0] == 3
        with svc.measure("restage_and_read"):
            restored = svc.client.prepare_spreadsheet_file(out, mode="formulas", local=True)
            with closing(svc.client.open(work / "return.dhwb", create=True)) as book:
                book.import_staged(restored)
                assert book.read(r1=rows, r2=rows, c1=2, c2=2)["cells"][0]["value"] == rows
        if rows == MAX_SPILL_CELLS:
            too_large = work / "over-limit.xlsx"
            fixture(too_large, rows + 1)
            try:
                svc.client.prepare_spreadsheet_file(too_large, mode="formulas", local=True)
            except APIError as exc:
                assert exc.body["code"] == "LIMIT", exc.body
                result["one_over"] = exc.body["code"]
            else:
                raise AssertionError("Oversized spill extent was accepted")
    finally:
        finish(svc, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-evidence", type=Path)
    args = parser.parse_args()
    results = dict(platform=platform.platform(), python=platform.python_version(),
                   sqlite=sqlite3.sqlite_version, samples=[])
    for rows in (1_000, 10_000, MAX_SPILL_CELLS):
        with tempfile.TemporaryDirectory() as tmp:
            results["samples"].append(sample(Path(tmp), rows))
    data = json.dumps(results, indent=2) + "\n"
    print(data, end="")
    if args.write_evidence:
        args.write_evidence.write_text(data, encoding="utf-8")


if __name__ == "__main__":
    main()
