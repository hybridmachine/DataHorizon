# SPDX-License-Identifier: GPL-3.0-only
"""Measure managed evaluation of the small, versioned XLSX/ODS interchange corpus.

Run python3 tests/formula_scorecard.py [--check] from the repository root.
"""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time
import hashlib
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from corpus_scorecard import ROOT, REQUIRED_PRODUCERS, load_provenance, render
from datahorizon.client import LocalService
from datahorizon.formula import FormulaError, Parser, address
from datahorizon.formulas.parser import scoped_identifiers
from datahorizon.interchange import read_xml
from calculation_excel_parity import extract_xlsx_cached_formulas, matches_cache, read_formula_cells
from datahorizon.ods import CALCEXT_NS, O, T, X, q, repeat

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


def xlsx_positions(path):
    extracted = extract_xlsx_cached_formulas(path, max_formulas=MAX_POSITIONS)
    epoch = "1904" if extracted["date1904"] else "1900"
    for item in extracted["formulas"]:
        kind = item["cached_kind"] if item["has_cache"] else "absent"
        yield Position(item["sheet"], item["row"], item["col"], (kind, item["cached_value"]),
                       item["formula_type"] == "dataTable", epoch)


def ods_temporal(kind, source):
    """Read local ISO dates and sub-day ODF durations independently of the importer."""
    if not source:
        return "absent", None
    try:
        if kind == "date":
            if re.fullmatch(r"\d{4}-\d\d-\d\d", source):
                return "date", date.fromisoformat(source).isoformat()
            if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?", source):
                return "datetime", datetime.fromisoformat(source).isoformat()
        elif kind == "time":
            match = re.fullmatch(r"P(?:0D)?T(?:(\d{1,5})H)?(?:(\d{1,5})M)?(?:(\d{1,5})(?:\.(\d{1,6}))?S)?", source)
            if match and any(match.groups()):
                h, m, s, fraction = match.groups("0")
                minutes, seconds = divmod(int(s), 60)
                hours, minutes = divmod(int(m) + minutes, 60)
                return "time", time(int(h) + hours, minutes, seconds, int(fraction.ljust(6, "0"))).isoformat()
    except ValueError:
        pass  # Invalid dates and durations outside a clock day have no native counterpart.
    return "unsupported", None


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
                    if cell.get(q(CALCEXT_NS, "value-type")) == "error":
                        # Calc uses an empty office:string-value and a visible error code.
                        code = cell.get(q(O, "string-value")) or "".join(
                            "".join(p.itertext()) for p in cell.findall(q(X, "p"))).strip()
                        result = ("error", code) if code else ("unsupported", None)
                    elif kind in ("float", "currency", "percentage"):
                        result = cache("n", cell.get(q(O, "value")))
                    elif kind == "boolean":
                        result = cache("b", cell.get(q(O, "boolean-value")))
                    elif kind in ("date", "time"):
                        result = ods_temporal(kind, cell.get(q(O, kind + "-value")))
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
    if path.suffix == ".xlsx":
        source = xlsx_positions(path)
    else:
        with ZipFile(path) as archive:
            source = ods_positions(read_xml(archive, "content.xml"))
    for pos in source:
        key = pos.sheet, pos.row, pos.col
        if key in seen or len(seen) >= MAX_POSITIONS:
            raise ValueError(f"Duplicate formula or corpus budget exceeded at {key}")
        seen.add(key)
        positions.append(pos)
    return positions


def compare(expected, cell, epoch=None):
    """Return separate evaluation and cache outcomes. A cached literal cannot earn a match."""
    kind, value = expected
    if cell is None or cell.get("kind") != "formula":
        return ("missing" if cell is None else "converted"), (kind if kind in ("absent", "unsupported") else "uncomputed")
    status = cell["calculation"]
    if status not in ("current", "error"):
        raise AssertionError(f"Unsettled formula at {cell['row']}, {cell['col']}")
    if kind in ("date", "time", "datetime"):
        matches = status == "current" and cell.get("value_kind") == kind and cell.get("value") == value
    else:
        matches = matches_cache(cell, kind, value, date1904=epoch == "1904", rel_tol=1e-12, abs_tol=1e-12)
    if status == "error":
        outcome = "matched_error" if matches else "error"
    else:
        outcome = "current"
        if cell.get("value_kind") in ("time", "datetime", "date") and epoch is None and kind == "number":
            return outcome, "unsupported"
    comparison = kind if kind in ("absent", "unsupported") else "matched" if matches else "different"
    return outcome, comparison


def score(book, positions):
    info = book.refresh()
    sheets = {sheet["name"] for sheet in info["sheets"]}
    waited = book.wait_for_calculation(timeout=10, expected_state=book.state)
    if not waited["completed"]:
        raise AssertionError(f"Calculation did not complete: {waited}")
    counts, comparisons, functions, issues = Counter(), Counter(), Counter(), []
    by_sheet = {}
    for pos in positions:
        if not pos.data_table:
            by_sheet.setdefault(pos.sheet, []).append((pos.row, pos.col))
    read = {sheet: read_formula_cells(book, sheet, keys)
            for sheet, keys in by_sheet.items() if sheet in sheets}
    for pos in positions:
        if pos.data_table:
            continue
        cell = read.get(pos.sheet, {}).get((pos.row, pos.col))
        result, comparison = compare(pos.cache, cell, pos.epoch)
        counts[result] += 1
        comparisons[comparison] += 1
        if cell and cell["kind"] == "formula":
            try:
                tree = Parser(cell["source"][1:]).parse()
            except (FormulaError, RecursionError):
                pass  # External references can be retained as unsupported source.
            else:
                functions.update({node[1] for node, env in scoped_identifiers(tree)
                                  if node[0] == "call" and node[1] not in env})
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
