# SPDX-License-Identifier: GPL-3.0-only
"""Managed Supplies walkthrough. Run with PYTHONPATH=service.

Uses only the public SDK and temporary files. A new service opens the first
native copy and each imported workbook, so cached client state cannot hide
a failure to persist data. This does not qualify physical desktop interactions.
"""
import argparse
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
from xml.etree import ElementTree
import zipfile

ROWS = [
    ("Item", "Quantity", "Unit price", "Amount"),
    ("Notebook", "2", "3.5", "=B2*C2"),
    ("Pen", "4", "1.25", "=B3*C3"),
    ("Folder", "3", "2", "=B4*C4"),
    (),
    ("", "", "Total", "=SUM(D2:D4)"),
]
NO_LOSSES = dict(approximated=0, converted=0, omitted=0, unevaluable=0)


def check(actual, expected):
    if actual != expected:
        raise AssertionError(f"Expected {expected!r}, got {actual!r}")


def cells(book):
    return {(item["row"], item["col"]): item for item in book.read(r2=6, c2=4)["cells"]}


def check_total(book, quantity, *, origin="native"):
    grid = cells(book)
    amounts = [7, 1.25 * quantity, 6]
    check([grid[1, c]["value"] for c in range(1, 5)], list(ROWS[0]))
    check([grid[r, 1]["value"] for r in (2, 3, 4)], ["Notebook", "Pen", "Folder"])
    check([grid[r, 2]["value"] for r in (2, 3, 4)], [2, quantity, 3])
    check([grid[r, 3]["value"] for r in (2, 3, 4)], [3.5, 1.25, 2])
    check(grid[5, 4]["style"]["format"], "fixed2")
    check(grid[6, 3]["value"], "Total")
    for r, amount in zip((2, 3, 4, 6), amounts + [sum(amounts)]):
        item = grid[r, 4]
        # The OpenFormula translator groups binary operations on reimport.
        expected = f"=(B{r}*C{r})" if origin == "ods" and r < 5 else ROWS[r-1][3]
        check(item["source"], expected)
        check((item["kind"], item["calculation"], item["value"], item["display"]),
              ("formula", "current", amount, f"{amount:.2f}"))
    return grid[6, 4]["display"]


def check_chart(book, quantity):
    chart, = book.charts()
    resolved = book.resolve_chart(chart["id"])["resolved"]
    check(resolved["title"], "Office Supplies")
    check(resolved["categories"], ["Notebook", "Pen", "Folder"])
    series, = resolved["series"]
    check(series["name"], "Quantity")
    check(series["values"], [2, quantity, 3])
    svg = ElementTree.fromstring(book.render_chart(chart["id"], 480, 300)["svg"])
    check(svg.tag, "{http://www.w3.org/2000/svg}svg")
    return series["values"]


def first_save(folder, service):
    native = folder/"Supplies.dhwb"
    recovery = folder/"recovery"
    recovery.mkdir()
    with service() as client, client.open(recovery/"untitled.dhwb", create=True) as book:
        book.apply("edit", cells=[dict(row=r, col=c, source=text) for r, row in enumerate(ROWS, 1)
                                  for c, text in enumerate(row, 1) if text])
        book.apply("edit", cells=[dict(row=r, col=4, style={"format": "fixed2"}) for r in range(2, 7)])
        history = [check_total(book, 4)]
        book.set(3, 2, "6")
        history.append(check_total(book, 6))
        book.apply("undo")
        history.append(check_total(book, 4))
        book.apply("redo")
        history.append(check_total(book, 6))
        spec = book.suggest_chart(r1=1, c1=1, r2=4, c2=2)["spec"]
        chart = book.create_chart(spec)["chart_id"]
        book.update_chart(chart, spec_patch={"title": {"text": "Office Supplies"}})
        check_chart(book, 6)
        check(book.snapshot(native), {"path": str(native.resolve()), "outcome": "committed"})
        book.set(3, 2, "4")
        check_total(book, 4)
    return history


def filtered_csv(client, book, folder):
    snapshot = book.export_list("csv", r2=4, c2=4, header=True, filters=[{"col": 2, "op": ">", "value": 2}])
    check(snapshot["source_rows"], [1, 3, 4])
    check(list(csv.reader(io.StringIO(snapshot["csv"]))),
          [list(ROWS[0]), ["Pen", "6", "1.25", "7.5"], ["Folder", "3", "2", "6"]])
    path = folder/"filtered.csv"
    path.write_bytes(snapshot["csv"].encode("utf-8"))
    job = client.prepare_csv({"csv": path.read_bytes().decode("utf-8"), "header": True,
                              "column_types": {"2": "number", "3": "number", "4": "number"}})
    preview = client.finish_job(job)
    try:
        check((preview["can_import"], preview["converted_cells"]), (True, 6))
        with client.open(folder/"filtered.dhwb", create=True) as imported:
            imported.apply("edit", cells=[dict(row=r, col=c, **item) for r, row in enumerate(preview["inputs"], 1)
                                          for c, item in enumerate(row, 1)])
            data = cells(imported)
            check([data[r, 1]["value"] for r in (2, 3)], ["Pen", "Folder"])
            for r, expected in enumerate(((6, 1.25, 7.5), (3, 2, 6)), 2):
                for c, value in enumerate(expected, 2):
                    check((data[r, c]["kind"], data[r, c]["value"]), ("number", value))
            check(imported.charts(), [])
    finally:
        client.preparation(job["job_id"], "release")
    return snapshot["source_rows"]


def round_trip(client, book, folder, fmt):
    package = folder/f"Supplies.{fmt}"
    result = book.export_spreadsheet_file(package)
    check(result["sha256"], sha256(package.read_bytes()).hexdigest())
    check(result["state"], book.state)
    check(result["totals"], dict(NO_LOSSES, approximated=4 if fmt == "ods" else 0))
    if fmt == "ods":
        entry, = result["report_entries"]
        check((entry["category"], entry["severity"], entry["count"]),
              ("formula.cache_omitted", "approximated", 4))
        check(entry["samples"], [dict(sheet="Sheet1", cell=f"D{r}") for r in (2, 3, 4, 6)])
    else:
        check(result["report_entries"], [])
    with zipfile.ZipFile(package) as archive:
        check(archive.testzip(), None)
        if fmt == "xlsx":
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            recalc = ElementTree.fromstring(archive.read("xl/workbook.xml")).find(ns+"calcPr")
            check(recalc.get("fullCalcOnLoad"), "1")
            sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            formulas = [cell for cell in sheet.iter(ns+"c") if cell.find(ns+"f") is not None]
            check([cell.get("r") for cell in formulas], ["D2", "D3", "D4", "D6"])
            check([cell.findtext(ns+"v") for cell in formulas], [None]*4)
        else:
            content = ElementTree.fromstring(archive.read("content.xml"))
            formulas = [e for e in content.iter() if "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}formula" in e.attrib]
            check([cell.get("{urn:oasis:names:tc:opendocument:xmlns:office:1.0}value") for cell in formulas], [None]*4)
        check(any("cached results" in line and "recalculat" in line for line in result["scope_lines"]), True)
    summary = client.prepare_spreadsheet_file(package, mode="mixed")
    check(summary["can_import"], True)
    check(summary["source"]["sha256"], result["sha256"])
    check(summary["totals"], NO_LOSSES)
    check(summary["stored_cells"], 19)  # Includes the formatted blank at D5.
    with client.open(folder/f"{fmt}.dhwb", create=True) as target:
        receipt = target.import_staged(summary)
        check(receipt["imported"], dict(sheets=1, cells=19, charts=1))
        check_total(target, 6, origin=fmt)
        check_chart(target, 6)
    return {"formulas": len(formulas), "export_counts": result["totals"], "import_counts": summary["totals"],
            "export_entries": result["report_entries"], "imported": receipt["imported"]}


def verify(folder, service):
    results = {"history": first_save(folder, service)}
    native = folder/"Supplies.dhwb"
    with service() as client, client.open(native, readonly=True) as book:
        state = book.state
        results["reopened_total"] = check_total(book, 6)
        results["chart_quantities"] = check_chart(book, 6)
        results["csv_source_rows"] = filtered_csv(client, book, folder)
        for fmt in ("xlsx", "ods"):
            results[fmt] = round_trip(client, book, folder, fmt)
        check(book.refresh()["state"], state)
    with service() as client:
        for fmt in ("xlsx", "ods"):
            with client.open(folder/f"{fmt}.dhwb") as book:
                check_total(book, 6, origin=fmt)
                book.set(3, 2, "8")
                results[fmt]["edited_total"] = check_total(book, 8, origin=fmt)
                results[fmt]["edited_chart"] = check_chart(book, 8)
        with client.open(native, readonly=True) as book:
            check_total(book, 6)
            check_chart(book, 6)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed-service", type=Path, help="Require the SDK from this installed service directory")
    installed = parser.parse_args().installed_service
    if installed:
        sys.path.insert(0, str(installed.resolve()))
    from datahorizon import client
    if installed and not Path(client.__file__).resolve().is_relative_to(installed.resolve()):
        raise RuntimeError("Supplies check loaded a client outside the installed service directory")
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(verify(Path(directory), client.LocalService), indent=2, sort_keys=True))
