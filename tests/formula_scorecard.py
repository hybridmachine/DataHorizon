# SPDX-License-Identifier: GPL-3.0-only
"""Measure managed evaluation of the small, versioned XLSX/ODS interchange corpus.

Run python3 tests/formula_scorecard.py [--check] from the repository root.
"""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
import hashlib
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from corpus_scorecard import ROOT, REQUIRED_PRODUCERS, load_provenance, render
from datahorizon.client import LocalService
from datahorizon.formula import FormulaError, Parser, address, coordinates
from datahorizon.interchange import date_system, read_book, read_xml, worksheet_path
from datahorizon.ods import O, T, q, repeat

DEFAULT_OUT = ROOT / "docs/design/evidence/excel-fidelity-formulas.json"
MODES = ("formulas", "mixed")
MAX_POSITIONS = 10_000


@dataclass(frozen=True)
class Position:
    sheet: str
    row: int
    col: int
    cache: tuple
    data_table: bool = False
    epoch: str | None = None


def cache(kind, value):
    """Decode literal caches independently of formula translation and calculation."""
    if kind == "str" and value is not None:
        return "text", value
    if value is None or value == "":
        return "absent", None
    if kind == "n":
        number = float(value)
        if math.isfinite(number):
            return "number", number
    if kind == "e":
        return "error", value
    if kind == "b" and value in ("0", "1", "true", "false"):
        return "boolean", value in ("1", "true")
    return "unsupported", None


def xlsx_positions(archive):
    book = read_book(archive)
    ns = book.ns.main
    epoch = date_system(book.workbook, book.ns)
    for index, sheet in book.worksheets():
        path = worksheet_path(book.mapping, book.sheets[index-1], book.ns)
        root = read_xml(archive, path)
        for cell in root.iter(q(ns, "c")):
            formula = cell.find(q(ns, "f"))
            if formula is None:
                continue
            row, col = coordinates(cell.attrib["r"])
            kind = cell.get("t", "n")
            value = cell.findtext(q(ns, "v"))
            if kind == "s" and value:
                kind, value = "str", book.shared[int(value)]
            yield Position(sheet, row, col, cache(kind, value), formula.get("t") == "dataTable", epoch)


def ods_positions(root):
    spreadsheet = root.find(f"{q(O, 'body')}/{q(O, 'spreadsheet')}")
    for sheet in spreadsheet.findall(q(T, "table")):
        name = sheet.attrib[q(T, "name")]
        row = 1
        for line in sheet.iter(q(T, "table-row")):
            height = repeat(line, "number-rows-repeated", 1048576)
            col = 1
            for cell in line:
                if cell.tag not in (q(T, "table-cell"), q(T, "covered-table-cell")):
                    continue
                width = repeat(cell, "number-columns-repeated", 16384)
                if cell.get(q(T, "formula")) is not None:
                    if height * width > MAX_POSITIONS:
                        raise ValueError("Repeated formula exceeds the corpus budget")
                    kind = cell.get(q(O, "value-type"))
                    if kind in ("float", "currency", "percentage"):
                        result = cache("n", cell.get(q(O, "value")))
                    elif kind == "boolean":
                        result = cache("b", cell.get(q(O, "boolean-value")))
                    elif kind == "string" and q(O, "string-value") in cell.attrib:
                        result = cache("str", cell.get(q(O, "string-value")))
                    else:
                        result = ("unsupported" if kind else "absent", None)
                    for r in range(row, row + height):
                        for c in range(col, col + width):
                            yield Position(name, r, c, result)
                col += width
            row += height


def census(path):
    seen, positions = set(), []
    with ZipFile(path) as archive:
        source = xlsx_positions(archive) if path.suffix == ".xlsx" else ods_positions(read_xml(archive, "content.xml"))
        for pos in source:
            key = pos.sheet, pos.row, pos.col
            if key in seen or len(seen) >= MAX_POSITIONS:
                raise ValueError(f"Duplicate formula or corpus budget exceeded at {key}")
            seen.add(key)
            positions.append(pos)
    return positions


def excel_day(iso, epoch):
    """Compare an ISO date with an XLSX serial, leaving the fictitious day 60 unmatched."""
    day = date.fromisoformat(iso)
    if epoch == "1904":
        return (day - date(1904, 1, 1)).days
    if epoch == "1900":
        return (day - date(1899, 12, 31)).days + int(day >= date(1900, 3, 1))
    raise ValueError("Expected a workbook date system")


def compare(expected, cell, epoch=None):
    """Return separate evaluation and cache outcomes. A cached literal cannot earn a match."""
    kind, value = expected
    if cell is None or cell.get("kind") != "formula":
        return ("missing" if cell is None else "converted"), (kind if kind in ("absent", "unsupported") else "uncomputed")
    status = cell["calculation"]
    if status not in ("current", "error"):
        raise AssertionError(f"Unsettled formula at {cell['row']}, {cell['col']}")
    actual = cell["value"]
    if status == "error":
        matches = kind == "error" and value == cell["display"]
        outcome = "matched_error" if matches else "error"
    else:
        outcome = "current"
        if cell.get("value_kind") == "date" and epoch is not None:
            matches = kind == "number" and value == excel_day(actual, epoch)
        elif cell.get("value_kind") in ("time", "datetime", "date"):
            return outcome, "absent" if kind == "absent" else "unsupported"
        elif kind == "number":
            matches = type(actual) in (float, int) and math.isclose(value, actual, rel_tol=1e-12, abs_tol=1e-12)
        else:
            matches = kind in ("boolean", "text") and type(value) is type(actual) and value == actual
    comparison = kind if kind in ("absent", "unsupported") else "matched" if matches else "different"
    return outcome, comparison


def score(book, positions):
    info = book.refresh()
    sheets = {sheet["name"] for sheet in info["sheets"]}
    waited = book.wait_for_calculation(timeout=10, expected_state=book.state)
    if not waited["completed"]:
        raise AssertionError(f"Calculation did not complete: {waited}")
    counts, comparisons, functions, issues = Counter(), Counter(), Counter(), []
    for pos in positions:
        if pos.data_table:
            continue
        cell = None
        if pos.sheet in sheets:
            response = book.read(pos.sheet, pos.row, pos.col, pos.row, pos.col)
            if response["state"] != book.state:
                raise AssertionError("Workbook changed during measurement")
            if response["cells"]:
                cell, = response["cells"]
        result, comparison = compare(pos.cache, cell, pos.epoch)
        counts[result] += 1
        comparisons[comparison] += 1
        if cell and cell["kind"] == "formula":
            try:
                parser = Parser(cell["source"][1:], track_spans=True)
                parser.parse()
            except (FormulaError, RecursionError):
                pass  # External references can be retained as unsupported source.
            else:
                functions.update({call[1] for call, _, _ in parser.call_tokens})
        if result not in ("current", "matched_error") or comparison in ("different", "unsupported"):
            issues.append(dict(sheet=pos.sheet, cell=address(pos.row, pos.col), outcome=result, cache=comparison,
                               displayed=cell["display"] if cell else None, expected=pos.cache[1]))
    return dict(outcomes=dict(counts), caches=dict(comparisons), functions=dict(functions), issues=issues)


def rate(matches, total):
    return round(matches / total, 6) if total else None


def summarize(records, mode):
    results, caches, functions = Counter(), Counter(), Counter()
    for record in records:
        results.update(record[mode]["outcomes"])
        caches.update(record[mode]["caches"])
        functions.update(record[mode]["functions"])
    formulas = sum(results.values())
    evaluated = results["current"] + results["matched_error"]
    comparable = caches["matched"] + caches["different"] + caches["uncomputed"]
    return dict(formulas=formulas, evaluated=evaluated, evaluation_rate=rate(evaluated, formulas),
                outcomes=dict(results), caches=dict(caches), comparable=comparable,
                agreement_rate=rate(caches["matched"], comparable), functions=dict(functions))


def build():
    files = {}
    provenance = load_provenance()
    with TemporaryDirectory() as directory, LocalService() as client:
        for index, entry in enumerate(provenance):
            path = ROOT / entry["file"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
                raise ValueError(f"Corpus hash mismatch for {path.name}")
            positions = census(path)
            if not positions:
                continue
            record = dict(producer=entry["producer"], hand_built=entry["hand_built"],
                          data_tables=sum(p.data_table for p in positions))
            for mode in MODES:
                summary = client.prepare_spreadsheet_file(path, mode=mode, local=True)
                with closing(client.open(Path(directory) / f"{index}-{mode}.dhwb", create=True)) as book:
                    book.import_staged(summary)
                    record[mode] = score(book, positions)
            files[entry["file"]] = record
    vendors = {}
    for vendor, _ in REQUIRED_PRODUCERS:
        records = [r for r in files.values() if r["producer"] == vendor and not r["hand_built"]]
        vendors[vendor] = {mode: summarize(records, mode) for mode in MODES}
    return dict(files=files, scanned=len(provenance), formula_files=len(files),
                data_tables=sum(r["data_tables"] for r in files.values()), vendors=vendors,
                summary={mode: summarize(files.values(), mode) for mode in MODES})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = build()
    text = render(data)
    if args.check:
        if not args.out.is_file() or args.out.read_text(encoding="utf-8") != text:
            parser.error("Formula scorecard differs. Run tests/formula_scorecard.py to regenerate.")
    else:
        args.out.write_text(text, encoding="utf-8")
    print(render(data["summary"]), end="")


if __name__ == "__main__":
    main()
