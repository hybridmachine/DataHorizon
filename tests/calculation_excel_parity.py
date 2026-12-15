# SPDX-License-Identifier: GPL-3.0-only
"""Compare DataHorizon's stored calculation results against cached formula values in XLSX workbooks."""

from __future__ import annotations

import argparse
from datetime import date, datetime, time as dt_time, timezone
import json
import math
from pathlib import Path
import platform
import re
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))

from datahorizon.client import LocalService
from datahorizon.formula import split_ref
from datahorizon.formula_admission import status as classify_formula
from datahorizon.formulas import VOLATILE_FUNCTIONS
from datahorizon.formulas.parser import Parser

MAIN_NS = (
    "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "http://purl.oclc.org/ooxml/spreadsheetml/main",
)
REL_NS = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "http://purl.oclc.org/ooxml/officeDocument/relationships",
)
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
WORKSHEET_REL_TYPES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/worksheet",
}
CELL_REF_RE = re.compile(r"^([A-Za-z]+)([1-9][0-9]*)$")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_child(elem: ET.Element, name: str) -> ET.Element | None:
    for child in elem:
        if _local(child.tag) == name:
            return child
    return None


def _get_rel_id(elem: ET.Element) -> str | None:
    for ns in REL_NS:
        val = elem.get(f"{{{ns}}}id")
        if val is not None:
            return val
    return elem.get("r:id") or elem.get("id")


def _resolve_zip_target(base_dir: str, target: str) -> str:
    target = target.replace("\\", "/")
    if target.startswith("/"):
        return target.lstrip("/")
    parts = [p for p in (base_dir + "/" + target).split("/") if p and p != "."]
    resolved: list[str] = []
    for part in parts:
        if part == "..":
            if resolved:
                resolved.pop()
        else:
            resolved.append(part)
    return "/".join(resolved)


def _col_index(letters: str) -> int:
    total = 0
    for ch in letters.upper():
        total = total * 26 + (ord(ch) - ord("A") + 1)
    return total


def _parse_cell_ref(ref: str) -> tuple[int, int]:
    match = CELL_REF_RE.fullmatch(ref.strip())
    if not match:
        raise ValueError(f"Invalid cell reference: {ref!r}")
    return int(match.group(2)), _col_index(match.group(1))


def _load_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    out: list[str] = []
    for si in root:
        if _local(si.tag) != "si":
            continue
        texts = [node.text or "" for node in si.iter() if _local(node.tag) == "t"]
        out.append("".join(texts))
    return out


def extract_xlsx_cached_formulas(path: Path, *, max_formulas: int | None = None) -> dict:
    """Parse an XLSX package and return its worksheet formula cells and cached values."""
    with zipfile.ZipFile(path) as archive:
        wb_root = ET.fromstring(archive.read("xl/workbook.xml"))
        wb_pr = _find_child(wb_root, "workbookPr")
        date1904 = bool(wb_pr is not None and wb_pr.get("date1904") in ("1", "true", "TRUE"))

        rels: dict[str, tuple[str, str]] = {}
        if "xl/_rels/workbook.xml.rels" in archive.namelist():
            rels_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            for rel in rels_root:
                if _local(rel.tag) != "Relationship":
                    continue
                rid = rel.get("Id")
                rtype = rel.get("Type", "")
                target = rel.get("Target", "")
                if rid and target:
                    rels[rid] = (rtype, _resolve_zip_target("xl", target))

        shared_strings = _load_shared_strings(archive)
        sheets_node = _find_child(wb_root, "sheets")
        worksheets: list[tuple[str, str]] = []
        if sheets_node is not None:
            for sheet_elem in sheets_node:
                if _local(sheet_elem.tag) != "sheet":
                    continue
                name = sheet_elem.get("name", "")
                rid = _get_rel_id(sheet_elem)
                if rid and rid in rels:
                    rtype, target = rels[rid]
                    if rtype in WORKSHEET_REL_TYPES and target in archive.namelist():
                        worksheets.append((name, target))

        formulas: list[dict] = []
        for sheet_name, target in worksheets:
            ws_root = ET.fromstring(archive.read(target))
            sheet_data = _find_child(ws_root, "sheetData")
            if sheet_data is None:
                continue
            for row_elem in sheet_data:
                if _local(row_elem.tag) != "row":
                    continue
                for cell_elem in row_elem:
                    if _local(cell_elem.tag) != "c":
                        continue
                    f_elem = _find_child(cell_elem, "f")
                    if f_elem is None:
                        continue
                    ref = cell_elem.get("r", "")
                    if max_formulas is not None and len(formulas) >= max_formulas:
                        raise ValueError("XLSX formulas exceed the corpus budget")
                    row, col = _parse_cell_ref(ref)
                    formula_type = f_elem.get("t", "normal")
                    v_elem = _find_child(cell_elem, "v")
                    cell_type = cell_elem.get("t", "n")
                    has_cache = False
                    cached_kind = None
                    cached_value = None
                    if v_elem is not None and (v_elem.text is not None or cell_type == "str"):
                        raw = v_elem.text or ""
                        has_cache = True
                        if cell_type == "b":
                            cached_kind = "boolean"
                            if raw.strip().lower() not in ("0", "1", "true", "false"):
                                raise ValueError(f"Invalid Boolean cache at {sheet_name}!{ref}")
                            cached_value = raw.strip().lower() in ("1", "true")
                        elif cell_type == "e":
                            cached_kind = "error"
                            cached_value = raw.strip().upper()
                        elif cell_type == "str":
                            cached_kind = "text"
                            cached_value = raw
                        elif cell_type == "s":
                            cached_kind = "text"
                            idx = int(raw)
                            if not 0 <= idx < len(shared_strings):
                                raise ValueError(f"Invalid shared string cache at {sheet_name}!{ref}")
                            cached_value = shared_strings[idx]
                        elif cell_type == "d":
                            cached_kind = "date_iso"
                            cached_value = raw.strip()
                        elif cell_type == "n":
                            cached_kind = "number"
                            num = float(raw)
                            cached_value = int(num) if num.is_integer() and abs(num) < (1 << 53) else num
                        else:
                            cached_kind = "unsupported"
                    formulas.append({
                        "sheet": sheet_name,
                        "row": row,
                        "col": col,
                        "cell": ref,
                        "formula_type": formula_type,
                        "has_cache": has_cache,
                        "cached_kind": cached_kind,
                        "cached_value": cached_value,
                    })
        return {"date1904": date1904, "sheets": [name for name, _ in worksheets], "formulas": formulas}


def _formula_ast_info(source: str, default_sheet: str) -> tuple[bool, list[tuple[str, int, int, int, int]]]:
    """Return ``(direct_volatile, referenced_rects)`` for ``source``."""
    if not source.startswith("="):
        return False, []
    try:
        tree = Parser(source[1:]).parse()
    except Exception:
        return False, []
    volatile = False
    rects: list[tuple[str, int, int, int, int]] = []
    pending = [tree]
    while pending:
        node = pending.pop()
        kind = node[0]
        if kind == "call":
            if node[1].upper() in VOLATILE_FUNCTIONS:
                volatile = True
            pending.extend(node[2])
        elif kind == "ref":
            try:
                s, r, c = split_ref(node[1])
                rects.append((s or default_sheet, r, c, r, c))
            except Exception:
                pass
        elif kind == "range" and node[2][0] == "ref" and node[3][0] == "ref":
            try:
                s1, r1, c1 = split_ref(node[2][1])
                s2, r2, c2 = split_ref(node[3][1])
                target = s1 or s2 or default_sheet
                rects.append((target, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)))
            except Exception:
                pending.extend(node[2:])
        elif kind == "binary":
            pending.extend(node[2:])
        elif kind == "unary":
            pending.append(node[2])
        elif kind == "range":
            pending.extend(node[2:])
        elif kind == "union":
            pending.extend(node[2])
        elif kind == "intersect":
            pending.extend(node[2:])
        elif kind == "array":
            for row_items in node[1]:
                pending.extend(row_items)
        elif kind == "call_expr":
            pending.append(node[1])
            pending.extend(node[2])
    return volatile, rects


def _transitive_volatiles(formula_sources: dict[tuple[str, int, int], str]) -> set[tuple[str, int, int]]:
    """Compute direct volatile formulas and all formula cells transitively depending on them."""
    vol: set[tuple[str, int, int]] = set()
    refs: dict[tuple[str, int, int], list[tuple[str, int, int, int, int]]] = {}
    for key, source in formula_sources.items():
        is_vol, rects = _formula_ast_info(source, key[0])
        if is_vol:
            vol.add(key)
        if rects:
            refs[key] = rects
    if not vol:
        return vol
    changed = True
    while changed:
        changed = False
        for key, rects in refs.items():
            if key in vol:
                continue
            for v_sheet, vr, vc in vol:
                if any(s.lower() == v_sheet.lower() and r1 <= vr <= r2 and c1 <= vc <= c2 for s, r1, c1, r2, c2 in rects):
                    vol.add(key)
                    changed = True
                    break
    return vol


def read_formula_cells(book, sheet_name: str, positions) -> dict[tuple[int, int], dict]:
    """Read sparse source coordinates in bounded grid tiles, pinning the managed state."""
    tiles = {}
    for row, col in positions:
        tiles.setdefault(((row - 1) // 32, (col - 1) // 16), set()).add((row, col))
    result = {}
    for tile in tiles.values():
        rows, cols = zip(*tile)
        response = book.read(sheet_name, min(rows), min(cols), max(rows), max(cols), calculation="fresh")
        if response["state"] != book.state:
            raise RuntimeError("Workbook changed during formula measurement")
        for cell in response["cells"]:
            key = cell["row"], cell["col"]
            if key in tile:
                if cell["calculation"] == "pending":
                    raise TimeoutError(f"Pending formula after calculation wait at {sheet_name}!{key}")
                result[key] = cell
    return result


def temporal_to_excel_serial(kind: str, iso_value: str, date1904: bool) -> float | None:
    try:
        if kind == "date":
            d = date.fromisoformat(iso_value)
            if date1904:
                return float((d - date(1904, 1, 1)).days)
            days = (d - date(1899, 12, 31)).days
            return float(days + 1 if d >= date(1900, 3, 1) else days)
        if kind == "time":
            t = dt_time.fromisoformat(iso_value)
            return (t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1_000_000) / 86400.0
        if kind == "datetime":
            dt = datetime.fromisoformat(iso_value)
            d_serial = temporal_to_excel_serial("date", dt.date().isoformat(), date1904)
            t_serial = temporal_to_excel_serial("time", dt.time().isoformat(), date1904)
            return (d_serial or 0.0) + (t_serial or 0.0)
    except ValueError:
        return None
    return None


def matches_cache(
    actual_cell: dict,
    cached_kind: str,
    cached_value,
    *,
    date1904: bool,
    rel_tol: float,
    abs_tol: float,
) -> bool:
    calc_state = actual_cell.get("calculation")
    if cached_kind == "error":
        return calc_state == "error" and str(actual_cell.get("display", "")).upper() == str(cached_value).upper()
    if calc_state != "current":
        return False

    actual_val = actual_cell.get("value")
    actual_kind = actual_cell.get("value_kind")

    if cached_kind == "boolean":
        return isinstance(actual_val, bool) and actual_val is cached_value
    if cached_kind == "text":
        return actual_kind not in ("date", "time", "datetime") and isinstance(actual_val, str) and actual_val == cached_value
    if cached_kind == "date_iso":
        if actual_kind in ("date", "time", "datetime") and isinstance(actual_val, str):
            return actual_val == cached_value
        if isinstance(actual_val, (int, float)) and not isinstance(actual_val, bool):
            iso_kind = "datetime" if "T" in cached_value else ("time" if ":" in cached_value else "date")
            serial = temporal_to_excel_serial(iso_kind, cached_value, date1904)
            if serial is not None:
                return math.isclose(float(actual_val), serial, rel_tol=rel_tol, abs_tol=abs_tol)
        return False
    if cached_kind == "number":
        if isinstance(actual_val, (int, float)) and not isinstance(actual_val, bool):
            return math.isclose(float(actual_val), float(cached_value), rel_tol=rel_tol, abs_tol=abs_tol)
        if actual_kind in ("date", "time", "datetime") and isinstance(actual_val, str):
            serial = temporal_to_excel_serial(actual_kind, actual_val, date1904)
            if serial is not None:
                return math.isclose(serial, float(cached_value), rel_tol=rel_tol, abs_tol=abs_tol)
        return False
    return False


def compare_workbook(
    client,
    xlsx_path: Path,
    *,
    provenance_entry: dict | None = None,
    rel_tol: float = 1e-9,
    abs_tol: float = 1e-9,
    wait_timeout: float = 30.0,
) -> dict:
    """Import one XLSX workbook in formulas mode and compare DataHorizon results to its cached values."""
    extracted = extract_xlsx_cached_formulas(xlsx_path)
    counts = {
        "total_formulas": len(extracted["formulas"]),
        "matched": 0,
        "mismatched": 0,
        "unevaluable_skipped": 0,
        "volatile_skipped": 0,
        "missing_cache": 0,
    }
    mismatches: list[dict] = []
    skipped_details: list[dict] = []

    if not extracted["formulas"]:
        return {
            "file": str(xlsx_path),
            "producer": provenance_entry.get("producer") if provenance_entry else "unknown",
            "hand_built": provenance_entry.get("hand_built") if provenance_entry else None,
            "counts": counts,
            "mismatches": mismatches,
            "skipped": skipped_details,
        }

    with tempfile.TemporaryDirectory(prefix="dh-excel-parity-") as tmp:
        dhwb_path = Path(tmp) / f"{xlsx_path.stem}.dhwb"
        summary = client.prepare_spreadsheet_file(xlsx_path, mode="formulas", local=True)
        with client.open(dhwb_path, create=True) as book:
            if not summary.get("can_import"):
                job_id = summary.get("job_id")
                if job_id:
                    try:
                        client.request(f"/v1/jobs/{job_id}/release", {})
                    except Exception:
                        pass
                return {
                    "file": str(xlsx_path),
                    "producer": provenance_entry.get("producer") if provenance_entry else "unknown",
                    "hand_built": provenance_entry.get("hand_built") if provenance_entry else None,
                    "import_skipped": True,
                    "counts": counts,
                    "mismatches": mismatches,
                    "skipped": skipped_details,
                }
            book.import_staged(summary)
            book.refresh()
            waited = book.wait_for_calculation(timeout=wait_timeout)
            if not waited.get("completed"):
                raise TimeoutError(f"Calculation did not complete for {xlsx_path} within {wait_timeout}s")

            sheet_names = [s["name"] for s in book.info["sheets"]]
            by_sheet: dict[str, list[dict]] = {}
            for item in extracted["formulas"]:
                by_sheet.setdefault(item["sheet"], []).append(item)

            actual_by_sheet: dict[str, dict[tuple[int, int], dict]] = {}
            formula_sources: dict[tuple[str, int, int], str] = {}
            for sheet_name, items in by_sheet.items():
                if sheet_name not in sheet_names:
                    continue
                actual_by_pos = read_formula_cells(book, sheet_name, ((i["row"], i["col"]) for i in items))
                actual_by_sheet[sheet_name] = actual_by_pos
                for item in items:
                    cell = actual_by_pos.get((item["row"], item["col"]))
                    if cell and isinstance(cell.get("source"), str):
                        formula_sources[(sheet_name, item["row"], item["col"])] = cell["source"]

            volatile_keys = _transitive_volatiles(formula_sources)
            names = book.names()["names"]
            tables = book.sheet_tables()["tables"]

            for sheet_name, items in by_sheet.items():
                actual_by_pos = actual_by_sheet.get(sheet_name, {})
                visible_names = [entry["name"] for entry in names
                                 if entry.get("scope_sheet") in (None, sheet_name)]

                for item in items:
                    if not item["has_cache"]:
                        counts["missing_cache"] += 1
                        continue
                    cell = actual_by_pos.get((item["row"], item["col"]))
                    source = cell.get("source", "") if cell else ""

                    # Array anchors now calculate. What-if data tables remain cached literals.
                    if item["formula_type"] == "dataTable":
                        counts["unevaluable_skipped"] += 1
                        skipped_details.append({
                            "sheet": sheet_name,
                            "cell": item["cell"],
                            "reason": f"formula.{item['formula_type']}",
                            "source": source,
                        })
                        continue

                    if cell is None or cell.get("kind") != "formula":
                        counts["unevaluable_skipped"] += 1
                        skipped_details.append({
                            "sheet": sheet_name,
                            "cell": item["cell"],
                            "reason": "cell.missing_or_converted",
                            "source": source,
                        })
                        continue

                    reason = classify_formula(source, sheet_names, defined_names=visible_names,
                                              sheet_tables=tables, current_sheet=sheet_name,
                                              current_cell=(item["row"], item["col"]))
                    if reason is not None:
                        counts["unevaluable_skipped"] += 1
                        skipped_details.append({
                            "sheet": sheet_name,
                            "cell": item["cell"],
                            "reason": f"{reason[0]}:{reason[1]}" if reason[1] else reason[0],
                            "source": source,
                        })
                        continue

                    if (sheet_name, item["row"], item["col"]) in volatile_keys:
                        counts["volatile_skipped"] += 1
                        skipped_details.append({
                            "sheet": sheet_name,
                            "cell": item["cell"],
                            "reason": "formula.volatile",
                            "source": source,
                        })
                        continue

                    if matches_cache(
                        cell,
                        item["cached_kind"],
                        item["cached_value"],
                        date1904=extracted["date1904"],
                        rel_tol=rel_tol,
                        abs_tol=abs_tol,
                    ):
                        counts["matched"] += 1
                    else:
                        counts["mismatched"] += 1
                        mismatches.append({
                            "sheet": sheet_name,
                            "cell": item["cell"],
                            "source": source,
                            "cached_kind": item["cached_kind"],
                            "cached_value": item["cached_value"],
                            "actual_calculation": cell.get("calculation"),
                            "actual_value": cell.get("value"),
                            "actual_value_kind": cell.get("value_kind"),
                            "actual_display": cell.get("display"),
                        })

    return {
        "file": str(xlsx_path),
        "producer": provenance_entry.get("producer") if provenance_entry else "unknown",
        "hand_built": provenance_entry.get("hand_built") if provenance_entry else None,
        "counts": counts,
        "mismatches": mismatches,
        "skipped": skipped_details,
    }


def _load_provenance(provenance_path: Path) -> dict[str, dict]:
    if not provenance_path.is_file():
        return {}
    entries = json.loads(provenance_path.read_text(encoding="utf-8"))
    by_rel: dict[str, dict] = {}
    for entry in entries:
        rel = entry.get("file")
        if rel:
            by_rel[str((ROOT / rel).resolve())] = entry
    return by_rel


def excel_status(reports):
    """Only actual Excel samples can contribute to Excel evidence."""
    if not reports:
        return "open_pending_owner_excel_corpus"
    if any(report["counts"]["mismatched"] for report in reports):
        return "mismatches_found"
    if any(report.get("import_skipped") for report in reports):
        return "incomplete"
    matched = sum(report["counts"]["matched"] for report in reports)
    total = sum(report["counts"]["total_formulas"] for report in reports)
    return "verified" if matched and matched == total else "incomplete"


def run_parity_suite(paths: list[Path], *, provenance_path: Path | None = None) -> dict:
    prov_map = _load_provenance(provenance_path) if provenance_path else {}
    totals = {
        "workbooks": 0,
        "total_formulas": 0,
        "matched": 0,
        "mismatched": 0,
        "unevaluable_skipped": 0,
        "volatile_skipped": 0,
        "missing_cache": 0,
    }
    reports: list[dict] = []
    excel_reports = []

    with LocalService() as client:
        for path in paths:
            resolved = path.resolve()
            prov = prov_map.get(str(resolved))
            rep = compare_workbook(client, resolved, provenance_entry=prov)
            if prov and prov.get("producer") == "Microsoft Excel" and prov.get("hand_built") is False:
                excel_reports.append(rep)
            try:
                rep["file"] = str(resolved.relative_to(ROOT))
            except ValueError:
                rep["file"] = str(resolved)
            reports.append(rep)
            totals["workbooks"] += 1
            for key in ("total_formulas", "matched", "mismatched", "unevaluable_skipped", "volatile_skipped", "missing_cache"):
                totals[key] += rep["counts"][key]

    return {
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "host": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        },
        "excel_saved_corpus_present": bool(excel_reports),
        "excel_saved_criterion_status": excel_status(excel_reports),
        "totals": totals,
        "workbooks": reports,
    }


def default_fixture_paths() -> list[Path]:
    paths: list[Path] = []
    for folder in (ROOT / "tests" / "fixtures", ROOT / "tests" / "fixtures" / "corpus"):
        if folder.is_dir():
            paths.extend(sorted(folder.glob("*.xlsx")))
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="XLSX files or directories to compare (defaults to committed test fixtures).",
    )
    parser.add_argument("--output", type=Path, help="Optional JSON scorecard output path.")
    args = parser.parse_args()

    targets: list[Path] = []
    if args.paths:
        for p in args.paths:
            if p.is_dir():
                targets.extend(sorted(p.glob("*.xlsx")))
            else:
                targets.append(p)
    else:
        targets = default_fixture_paths()

    result = run_parity_suite(targets, provenance_path=ROOT / "tests" / "fixtures" / "corpus" / "provenance.json")
    payload = json.dumps(result, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0 if result["totals"]["mismatched"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
