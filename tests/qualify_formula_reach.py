# SPDX-License-Identifier: GPL-3.0-only
"""Excel Fidelity Increment 8a (Formula Reach, Native Format v13) qualification driver.

Measures real HTTP LocalService processes (MeasuredService on macOS/Linux) across:
- Max-bounds catalog: 1,024 defined names + 256 sheet tables across 255 sheets (open <= 5.0 s, RSS <= 256 MiB)
- 100,000-row Excel table with structured-reference & named-constant formulas (open <= 5.0 s,
  edit ack <= 100 ms, XLSX streaming export + staged-apply re-import <= 300 s, RSS <= 256 MiB)
- 1,000,000-cell sheet with sheet_table, auto_filter & defined names under large_structure.py
  rows_insert / rows_delete (exact coordinate & reference maintenance, RSS <= 256 MiB)
- Direct SQLite freshness coherence (sheets_digest invalidation, zero silent repair, integrity_check == ok)
  & SIGKILL crash safety on a v13 workbook
- Rich XLSX & ODS streaming round-trip + independent stdlib XML verification
"""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from datahorizon.calculation_freshness import CALCULATION_VERSION  # noqa: E402
from datahorizon.client import APIError, LocalService  # noqa: E402
from datahorizon.engine import Workbook  # noqa: E402
from datahorizon.names import MAX_NAMES  # noqa: E402
from datahorizon.sheet_tables import (  # noqa: E402
    AUTO_FILTER_ID,
    AUTO_FILTER_NAMESPACE,
    MAX_SHEET_TABLES,
    SHEET_TABLE_NAMESPACE,
)
from qualify_large_interchange import (  # noqa: E402
    MeasuredService,
    OPENING_BUDGET_SECONDS,
    SERVICE_MEMORY_TARGET,
    maxrss_bytes,
)

XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
ODS_TABLE_NS = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
ODS_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
ODS_CALCEXT_NS = "urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0"

ROUNDTRIP_BUDGET_SECONDS = 300.0
EDIT_ACK_BUDGET_MS = 100.0
_SUPPORTS_RSS = sys.platform == "darwin" or sys.platform.startswith("linux")


class _FallbackService:
    def __init__(self, temp: Path, role: str):
        self.role = role
        self.temp = Path(temp)
        self.temp.mkdir(parents=True, exist_ok=True)
        self.local = LocalService()
        self.client = self.local.client
        self.phases: list[dict] = []

    @contextmanager
    def measure(self, name: str):
        phase = {"name": name, "service": self.role, "peak_rss_bytes": 0, "samples": 0}
        started = time.perf_counter()
        try:
            yield phase
        finally:
            phase["seconds"] = round(time.perf_counter() - started, 4)
            self.phases.append(phase)

    def stop(self) -> int | None:
        self.local.close()
        return None


def _start_service(temp: Path, role: str):
    return MeasuredService(temp, role) if _SUPPORTS_RSS else _FallbackService(temp, role)


def _mib(rss_bytes: int | None) -> float | None:
    return round(rss_bytes / (1024 * 1024), 2) if rss_bytes is not None else None


def _effective_peak_bytes(reaped_rss: int | None, svc) -> int | None:
    sampled = max((p.get("peak_rss_bytes", 0) for p in getattr(svc, "phases", ())), default=0)
    if reaped_rss is None:
        return sampled if sampled > 0 else None
    return max(reaped_rss, sampled)


def _assert_rss_budget(peak_bytes: int | None, label: str) -> None:
    if _SUPPORTS_RSS:
        assert peak_bytes is not None and peak_bytes > 0, f"{label}: failed to measure service RSS"
    if peak_bytes:
        assert peak_bytes <= SERVICE_MEMORY_TARGET, f"{label} RSS {_mib(peak_bytes)} MiB > 256 MiB"


def _check_sqlite_integrity(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",), f"integrity_check failed for {path}"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None, f"foreign_key_check failed for {path}"


def _build_max_bounds_catalog(path: Path) -> dict:
    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v13()
            first_id = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            wb.db.execute("UPDATE sheets SET name='S1' WHERE id=?", (first_id,))
            sheet_ids = [first_id]
            for pos in range(1, 255):
                sid = str(uuid.uuid4())
                wb.db.execute("INSERT INTO sheets VALUES(?,?,?)", (sid, f"S{pos + 1}", pos))
                sheet_ids.append(sid)

            # 1,024 defined names:
            # - 255 workbook-scoped expression names (Rate1..Rate255)
            # - 255 workbook-scoped range names (Range1..Range255)
            # - 255 sheet-scoped expression names (LocalRate on each sheet)
            # - 259 workbook-scoped expression names (Extra1..Extra259)
            name_rows = []
            for idx, sid in enumerate(sheet_ids, start=1):
                nid = str(uuid.uuid4())
                name_rows.append((
                    "name", nid,
                    json.dumps({
                        "id": nid, "name": f"Rate{idx}", "kind": "expression",
                        "formula": f"={idx}", "scope_sheet_id": None, "hidden": False,
                    }, separators=(",", ":")),
                ))
                nid2 = str(uuid.uuid4())
                name_rows.append((
                    "name", nid2,
                    json.dumps({
                        "id": nid2, "name": f"Range{idx}", "kind": "range",
                        "sheet_id": sid, "row1": 2, "col1": 2, "row2": 3, "col2": 2,
                        "scope_sheet_id": None, "hidden": False,
                    }, separators=(",", ":")),
                ))
                nid3 = str(uuid.uuid4())
                name_rows.append((
                    "name", nid3,
                    json.dumps({
                        "id": nid3, "name": "LocalRate", "kind": "expression",
                        "formula": "=2", "scope_sheet_id": sid, "hidden": False,
                    }, separators=(",", ":")),
                ))
            for k in range(1, MAX_NAMES - len(name_rows) + 1):
                nid = str(uuid.uuid4())
                name_rows.append((
                    "name", nid,
                    json.dumps({
                        "id": nid, "name": f"Extra{k}", "kind": "expression",
                        "formula": f"={k}", "scope_sheet_id": None, "hidden": False,
                    }, separators=(",", ":")),
                ))
            assert len(name_rows) == MAX_NAMES
            wb.db.executemany("INSERT INTO dh_relational VALUES(?,?,?)", name_rows)

            # 256 sheet tables: 2 on S1 + 1 on each of S2..S255
            table_rows = []
            cell_rows = []
            table_num = 0
            for idx, sid in enumerate(sheet_ids):
                per_sheet = 2 if idx == 0 else 1
                for slot in range(per_sheet):
                    table_num += 1
                    tid = str(uuid.uuid4())
                    c1 = 1 + slot * 3
                    c2 = c1 + 1
                    payload = {
                        "id": tid,
                        "name": f"Table{table_num}",
                        "r1": 1, "c1": c1, "r2": 3, "c2": c2,
                        "header_row": True, "totals_row": False,
                        "columns": [{"name": "Item"}, {"name": "Val"}],
                        "auto_filter": True, "filters": [],
                        "style": {"name": "TableStyleMedium2", "show_row_stripes": True},
                    }
                    table_rows.append((SHEET_TABLE_NAMESPACE, tid, sid, json.dumps(payload, separators=(",", ":"))))
                    cell_rows.extend([
                        (sid, 1, c1, "Item", "text", "{}"),
                        (sid, 1, c2, "Val", "text", "{}"),
                        (sid, 2, c1, "A", "text", "{}"),
                        (sid, 2, c2, "3", "number", "{}"),
                        (sid, 3, c1, "B", "text", "{}"),
                        (sid, 3, c2, "7", "number", "{}"),
                    ])
            assert len(table_rows) == MAX_SHEET_TABLES
            wb.db.executemany("INSERT INTO dh_objects VALUES(?,?,?,?)", table_rows)
            # Formula on S255 referencing Table256, Rate255, LocalRate, Range255
            last_sid = sheet_ids[-1]
            cell_rows.append((last_sid, 1, 5, "=SUM(Table256[Val])*Rate255*LocalRate+SUM(Range255)", "formula", "{}"))
            wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", cell_rows)
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    return {
        "sheets": 255,
        "defined_names": MAX_NAMES,
        "sheet_tables": MAX_SHEET_TABLES,
        "file_bytes": path.stat().st_size,
    }


def qualify_max_bounds_catalog(work: Path, repeats: int = 3) -> dict:
    wb_path = work / "fr-max-catalog.dhwb"
    built = _build_max_bounds_catalog(wb_path)
    open_times: list[float] = []
    peak_bytes = 0
    for r in range(repeats):
        svc = _start_service(work / f"svc-cat-{r}", "fr-catalog")
        try:
            with svc.measure("open") as p:
                book = svc.client.open(wb_path)
            open_times.append(p["seconds"])
            assert book.info["format_version"] == 13
            names_resp = book.names()
            assert len(names_resp["names"]) == MAX_NAMES, len(names_resp["names"])
            tables_resp = book.sheet_tables()
            assert len(tables_resp["tables"]) == MAX_SHEET_TABLES, len(tables_resp["tables"])
            cell = book.read("S255", 1, 5, 1, 5)["cells"][0]
            # SUM(3,7)=10; 10*255*2 + 10 = 5110
            assert cell["value"] == 5110, cell
            book.close()
        finally:
            peak = _effective_peak_bytes(svc.stop(), svc)
            if peak:
                peak_bytes = max(peak_bytes, peak)
    med = round(statistics.median(open_times), 4)
    assert med <= OPENING_BUDGET_SECONDS, f"Max catalog median open {med}s > {OPENING_BUDGET_SECONDS}s"
    _assert_rss_budget(peak_bytes, "max-bounds-catalog")
    return {
        **built,
        "open_median_s": med,
        "open_max_s": round(max(open_times), 4),
        "peak_rss_mib": _mib(peak_bytes) if peak_bytes else None,
        "passed": True,
    }


def _build_100k_table_workbook(path: Path, rows: int) -> dict:
    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v13()
            sid = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            nid = str(uuid.uuid4())
            wb.db.execute(
                "INSERT INTO dh_relational VALUES(?,?,?)",
                (
                    "name", nid,
                    json.dumps({
                        "id": nid, "name": "TaxRate", "kind": "expression",
                        "formula": "=0.1", "scope_sheet_id": None, "hidden": False,
                    }, separators=(",", ":")),
                ),
            )
            tid = str(uuid.uuid4())
            table_payload = {
                "id": tid,
                "name": "Sales",
                "r1": 1, "c1": 1, "r2": rows + 1, "c2": 3,
                "header_row": True, "totals_row": False,
                "columns": [{"name": "Item"}, {"name": "Amount"}, {"name": "Region"}],
                "auto_filter": True, "filters": [],
                "style": {"name": "TableStyleMedium2", "show_row_stripes": True},
            }
            wb.db.execute(
                "INSERT INTO dh_objects VALUES(?,?,?,?)",
                (SHEET_TABLE_NAMESPACE, tid, sid, json.dumps(table_payload, separators=(",", ":"))),
            )
            wb.db.executemany(
                "INSERT INTO cells VALUES(?,?,?,?,?,?)",
                [
                    (sid, 1, 1, "Item", "text", "{}"),
                    (sid, 1, 2, "Amount", "text", "{}"),
                    (sid, 1, 3, "Region", "text", "{}"),
                    (sid, 1, 5, "=SUM(Sales[Amount])", "formula", "{}"),
                    (sid, 2, 5, "=SUM(Sales[Amount])*TaxRate", "formula", "{}"),
                    (sid, 3, 5, "=IFERROR(F1,42)", "formula", "{}"),
                    (sid, 1, 6, "#N/A", "error", "{}"),
                ],
            )
            batch = []
            regions = ("North", "South", "East", "West")
            for idx in range(1, rows + 1):
                r = idx + 1
                batch.append((sid, r, 1, f"SKU-{idx}", "text", "{}"))
                batch.append((sid, r, 2, str((idx % 10) + 1), "number", "{}"))
                batch.append((sid, r, 3, regions[idx & 3], "text", "{}"))
                if idx <= 100:
                    batch.append((sid, r, 4, "=Sales[@Amount]*TaxRate", "formula", "{}"))
                if len(batch) >= 30_000:
                    wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", batch)
                    batch.clear()
            if batch:
                wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", batch)
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    expected_sum = sum((idx % 10) + 1 for idx in range(1, rows + 1))
    return {"data_rows": rows, "expected_sum": expected_sum, "file_bytes": path.stat().st_size}


def qualify_table_100k(work: Path, rows: int = 100_000) -> dict:
    wb_path = work / f"fr-table-{rows}.dhwb"
    xlsx_path = work / f"fr-table-{rows}.xlsx"
    re_path = work / f"fr-table-{rows}-reimported.dhwb"
    built = _build_100k_table_workbook(wb_path, rows)

    svc = _start_service(work / f"svc-tbl-{rows}", "fr-table-100k")
    try:
        with svc.measure("open") as p_open:
            book = svc.client.open(wb_path)
        assert book.info["format_version"] == 13
        assert p_open["seconds"] <= OPENING_BUDGET_SECONDS, f"100k table open {p_open['seconds']}s > {OPENING_BUDGET_SECONDS}s"

        # Verify initial structured-ref + named-constant + error-literal evaluation
        book.wait_for_calculation(timeout=30.0)
        summary_view = book.read("Sheet1", 1, 5, 3, 6)
        by_rc = {(c["row"], c["col"]): c for c in summary_view["cells"]}
        assert by_rc[(1, 5)]["value"] == built["expected_sum"], by_rc[(1, 5)]
        assert abs(by_rc[(2, 5)]["value"] - built["expected_sum"] * 0.1) < 1e-6, by_rc[(2, 5)]
        assert by_rc[(3, 5)]["value"] == 42, by_rc[(3, 5)]
        assert by_rc[(1, 6)]["kind"] == "error" and by_rc[(1, 6)]["display"] == "#N/A", by_rc[(1, 6)]
        row2 = book.read("Sheet1", 2, 4, 2, 4)["cells"][0]
        assert abs(row2["value"] - 0.2) < 1e-9, row2  # row 2 Amount = (1%10)+1 = 2; * 0.1 = 0.2

        # Measure single-cell edit acknowledgement (median of 3 edits on B2; restore to 10 at end)
        ack_ms_samples: list[float] = []
        for new_val in ("12", "14", "10"):
            t0 = time.perf_counter()
            book.apply("edit", "Sheet1", cells=[{"row": 2, "col": 2, "source": new_val}])
            ack_ms_samples.append((time.perf_counter() - t0) * 1000.0)
        edit_ack_median_ms = round(statistics.median(ack_ms_samples), 2)
        assert edit_ack_median_ms <= EDIT_ACK_BUDGET_MS, (
            f"100k table edit ack {edit_ack_median_ms} ms > {EDIT_ACK_BUDGET_MS} ms"
        )
        updated_sum = built["expected_sum"] - 2 + 10
        book.wait_for_calculation(timeout=30.0)
        assert book.read("Sheet1", 1, 5, 1, 5)["cells"][0]["value"] == updated_sum

        with svc.measure("export_xlsx") as p_exp:
            exp_100k = book.export_spreadsheet_file(xlsx_path, overwrite=True)
            unexpected_100k_exp = [
                e for e in exp_100k.get("report_entries", [])
                if e.get("category") != "formula.display_not_evaluated"
            ]
            assert unexpected_100k_exp == [], unexpected_100k_exp
        book.close()

        # Independent stdlib XML check on exported 100k-row XLSX
        with zipfile.ZipFile(xlsx_path) as z:
            wb_xml = ET.fromstring(z.read("xl/workbook.xml"))
            dn_names = [el.get("name") for el in wb_xml.findall(f".//{{{XLSX_NS}}}definedName")]
            assert "TaxRate" in dn_names, dn_names
            tbl_xml = ET.fromstring(z.read("xl/tables/table1.xml"))
            assert tbl_xml.get("name") == "Sales"
            assert tbl_xml.get("ref") == f"A1:C{rows + 1}", tbl_xml.get("ref")
            assert tbl_xml.find(f"{{{XLSX_NS}}}autoFilter") is not None

        with svc.measure("reimport_xlsx") as p_imp:
            summary = svc.client.prepare_spreadsheet_file(xlsx_path, mode="formulas", local=True)
            assert summary["report_entries"] == [], f"Unexpected report entries: {summary['report_entries'][:5]}"
            re_book = svc.client.open(re_path, create=True)
            try:
                re_book.import_staged(summary, target="replace_empty")
                re_book.refresh()
                re_book.wait_for_calculation(timeout=30.0)
                assert re_book.info["format_version"] == 13
                assert len(re_book.sheet_tables()["tables"]) == 1
                assert len(re_book.names()["names"]) == 1
                re_e1 = re_book.read("Sheet1", 1, 5, 3, 6)
                re_rc = {(c["row"], c["col"]): c for c in re_e1["cells"]}
                assert re_rc[(1, 5)]["value"] == updated_sum, re_rc[(1, 5)]
                assert abs(re_rc[(2, 5)]["value"] - updated_sum * 0.1) < 1e-6, re_rc[(2, 5)]
                assert re_rc[(3, 5)]["value"] == 42, re_rc[(3, 5)]
                assert re_rc[(1, 6)]["kind"] == "error" and re_rc[(1, 6)]["display"] == "#N/A", re_rc[(1, 6)]
                re_d2 = re_book.read("Sheet1", 2, 4, 2, 4)["cells"][0]
                assert abs(re_d2["value"] - 1.0) < 1e-9, re_d2
            finally:
                re_book.close()
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)

    _check_sqlite_integrity(re_path)
    total_rt_s = round(p_exp["seconds"] + p_imp["seconds"], 3)
    assert total_rt_s <= ROUNDTRIP_BUDGET_SECONDS, f"100k table roundtrip {total_rt_s}s > {ROUNDTRIP_BUDGET_SECONDS}s"
    _assert_rss_budget(peak, f"table-{rows}")
    return {
        "data_rows": rows,
        "file_bytes": built["file_bytes"],
        "open_s": p_open["seconds"],
        "edit_ack_median_ms": edit_ack_median_ms,
        "export_s": p_exp["seconds"],
        "reimport_s": p_imp["seconds"],
        "roundtrip_total_s": total_rt_s,
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


def qualify_large_structure_1m(work: Path, rows: int = 50_000, cols: int = 20) -> dict:
    wb_path = work / f"fr-large-struct-{rows * cols}.dhwb"
    with closing(Workbook(wb_path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v13()
            sid = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            tid = str(uuid.uuid4())
            wb.db.execute(
                "INSERT INTO dh_objects VALUES(?,?,?,?)",
                (
                    SHEET_TABLE_NAMESPACE, tid, sid,
                    json.dumps({
                        "id": tid, "name": "BigTable",
                        "r1": 1, "c1": 1, "r2": rows, "c2": 5,
                        "header_row": True, "totals_row": False,
                        "columns": [{"name": f"C{i}"} for i in range(1, 6)],
                        "auto_filter": True, "filters": [],
                    }, separators=(",", ":")),
                ),
            )
            wb.db.execute(
                "INSERT INTO dh_objects VALUES(?,?,?,?)",
                (
                    AUTO_FILTER_NAMESPACE, AUTO_FILTER_ID, sid,
                    json.dumps({"r1": 1, "c1": 7, "r2": rows, "c2": 10, "filters": []}, separators=(",", ":")),
                ),
            )
            nid_ref = str(uuid.uuid4())
            nid_expr = str(uuid.uuid4())
            wb.db.executemany(
                "INSERT INTO dh_relational VALUES(?,?,?)",
                [
                    ("name", nid_ref, json.dumps({
                        "id": nid_ref, "name": "WindowRef", "kind": "range",
                        "sheet_id": sid, "row1": 10, "col1": 1, "row2": 20, "col2": 3,
                        "scope_sheet_id": None, "hidden": False,
                    }, separators=(",", ":"))),
                    ("name", nid_expr, json.dumps({
                        "id": nid_expr, "name": "WindowSum", "kind": "expression",
                        "formula": "=SUM(Sheet1!B10:B20)", "scope_sheet_id": None, "hidden": False,
                    }, separators=(",", ":"))),
                ],
            )
            batch = []
            for r in range(1, rows + 1):
                for c in range(1, cols + 1):
                    if r == 1 and c <= 5:
                        batch.append((sid, r, c, f"C{c}", "text", "{}"))
                    else:
                        batch.append((sid, r, c, str((r + c) % 100), "number", "{}"))
                if len(batch) >= 50_000:
                    wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", batch)
                    batch.clear()
            if batch:
                wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", batch)
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(wb_path)

    svc = _start_service(work / "svc-1m-struct", "fr-1m-struct")
    try:
        book = svc.client.open(wb_path)
        assert book.info["format_version"] == 13
        with svc.measure("rows_insert") as p_ins:
            book.apply("rows_insert", "Sheet1", start=5, count=2, confirm_large_structure=True)
        cat1 = book.sheet_tables("Sheet1")
        assert cat1["tables"][0]["r1"] == 1 and cat1["tables"][0]["r2"] == rows + 2, cat1["tables"][0]
        assert cat1["auto_filters"][0]["r1"] == 1 and cat1["auto_filters"][0]["r2"] == rows + 2, cat1["auto_filters"][0]
        names1 = {n["name"]: n for n in book.names()["names"]}
        assert (names1["WindowRef"]["row1"], names1["WindowRef"]["row2"]) == (12, 22), names1["WindowRef"]
        assert names1["WindowSum"]["formula"] == "=SUM(Sheet1!B12:B22)", names1["WindowSum"]

        with svc.measure("rows_delete") as p_del:
            book.apply("rows_delete", "Sheet1", start=15, count=1, confirm_large_structure=True)
        cat2 = book.sheet_tables("Sheet1")
        assert cat2["tables"][0]["r1"] == 1 and cat2["tables"][0]["r2"] == rows + 1, cat2["tables"][0]
        assert cat2["auto_filters"][0]["r1"] == 1 and cat2["auto_filters"][0]["r2"] == rows + 1, cat2["auto_filters"][0]
        names2 = {n["name"]: n for n in book.names()["names"]}
        assert (names2["WindowRef"]["row1"], names2["WindowRef"]["row2"]) == (12, 21), names2["WindowRef"]
        assert names2["WindowSum"]["formula"] == "=SUM(Sheet1!B12:B21)", names2["WindowSum"]
        book.close()
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)

    _check_sqlite_integrity(wb_path)
    _assert_rss_budget(peak, "large-structure-1m")
    return {
        "initial_cells": rows * cols,
        "rows_insert_s": p_ins["seconds"],
        "rows_delete_s": p_del["seconds"],
        "final_table_r2": rows + 1,
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


def qualify_direct_sqlite_and_sigkill(work: Path) -> dict:
    # 1. Direct SQLite edit coherence on v13 workbook (dh_relational + dh_objects freshness)
    wb_path = work / "fr-direct.dhwb"
    svc = _start_service(work / "svc-direct", "fr-direct")
    try:
        book = svc.client.open(wb_path, create=True)
        book.apply("edit", "Sheet1", cells=[
            {"row": 1, "col": 1, "source": "Item"},
            {"row": 1, "col": 2, "source": "Amt"},
            {"row": 2, "col": 1, "source": "A"},
            {"row": 2, "col": 2, "source": "10"},
            {"row": 3, "col": 1, "source": "B"},
            {"row": 3, "col": 2, "source": "20"},
            {"row": 4, "col": 1, "source": "C"},
            {"row": 4, "col": 2, "source": "30"},
        ])
        book.save_name("TaxRate", kind="expression", formula="=0.1")
        book.save_sheet_table("Sales", sheet="Sheet1", r1=1, c1=1, r2=3, c2=2)
        book.apply("edit", "Sheet1", cells=[
            {"row": 1, "col": 4, "source": "=100*TaxRate"},
            {"row": 2, "col": 4, "source": "=SUM(Sales[Amt])"},
        ])
        assert book.refresh()["format_version"] == 13
        v = {(c["row"], c["col"]): c["value"] for c in book.read("Sheet1", 1, 4, 2, 4)["cells"]}
        assert v[(1, 4)] == 10 and v[(2, 4)] == 30, v
        book.wait_for_calculation(timeout=5.0)
        book.close()
    finally:
        direct_peak = _effective_peak_bytes(svc.stop(), svc)

    # Externally edit dh_relational (TaxRate =0.1 -> =0.25) and dh_objects (Sales r2: 3 -> 4) via SQLite!
    with closing(sqlite3.connect(wb_path)) as db:
        nid, payload_s = db.execute("SELECT id, payload FROM dh_relational WHERE kind='name'").fetchone()
        payload = json.loads(payload_s)
        payload["formula"] = "=0.25"
        db.execute("UPDATE dh_relational SET payload=? WHERE kind='name' AND id=?", (json.dumps(payload), nid))

        tid, sid, tpayload_s = db.execute(
            "SELECT id, sheet_id, payload FROM dh_objects WHERE namespace=?", (SHEET_TABLE_NAMESPACE,)
        ).fetchone()
        tpayload = json.loads(tpayload_s)
        tpayload["r2"] = 4
        db.execute(
            "UPDATE dh_objects SET payload=? WHERE namespace=? AND id=? AND sheet_id=?",
            (json.dumps(tpayload), SHEET_TABLE_NAMESPACE, tid, sid),
        )
        db.commit()
    _check_sqlite_integrity(wb_path)

    svc2 = _start_service(work / "svc-direct-reopen", "fr-direct-reopen")
    try:
        book2 = svc2.client.open(wb_path)
        v2 = {(c["row"], c["col"]): c["value"] for c in book2.read("Sheet1", 1, 4, 2, 4)["cells"]}
        assert v2[(1, 4)] == 25, f"Stale cached result after direct SQLite name edit: {v2}"
        assert v2[(2, 4)] == 60, f"Stale cached result after direct SQLite table edit: {v2}"
        book2.close()
    finally:
        direct_reopen_peak = _effective_peak_bytes(svc2.stop(), svc2)
    _assert_rss_budget(direct_peak, "direct-sqlite")
    _assert_rss_budget(direct_reopen_peak, "direct-sqlite-reopen")

    # 2. Zero silent repair: v12 workbook containing an error literal cell must fail with 409 FORMAT_VERSION
    bad_path = work / "fr-v12-corrupt.dhwb"
    with closing(Workbook(bad_path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        wb.ensure_v12()
        sid = wb.db.execute("SELECT id FROM sheets LIMIT 1").fetchone()[0]
        wb.db.execute("INSERT INTO cells VALUES(?,?,?,?,?,?)", (sid, 1, 1, "#N/A", "error", "{}"))
        wb.db.execute("COMMIT")
    svc_bad = _start_service(work / "svc-bad", "fr-v12-reject")
    try:
        rejected = False
        try:
            svc_bad.client.open(bad_path)
        except APIError as exc:
            rejected = exc.status == 409 and exc.body.get("code") == "FORMAT_VERSION"
        assert rejected, "Expected v12 workbook with kind='error' cell to be rejected as 409 FORMAT_VERSION"
    finally:
        svc_bad.stop()

    # 3. SIGKILL crash safety on v13 workbook
    crash_path = work / "fr-crash.dhwb"
    victim = _start_service(work / "svc-victim", "fr-victim")
    reaped_victim_rss: int | None = None
    try:
        book = victim.client.open(crash_path, create=True)
        book.apply("edit", "Sheet1", cells=[
            {"row": 1, "col": 1, "source": "K"},
            {"row": 1, "col": 2, "source": "V"},
            {"row": 2, "col": 1, "source": "X"},
            {"row": 2, "col": 2, "source": "7"},
            {"row": 4, "col": 1, "source": "#REF!"},
        ])
        book.save_name("Factor", kind="expression", formula="=3")
        book.save_sheet_table("Data", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2)
        book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 4, "source": "=SUM(Data[V])*Factor"}])
        proc = getattr(victim, "process", None) or getattr(getattr(victim, "local", None), "process", None)
        assert proc is not None and hasattr(proc, "kill"), "Unable to locate service child process for SIGKILL"
        proc.kill()
        if _SUPPORTS_RSS:
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            reaped_victim_rss = maxrss_bytes(usage)
        else:
            proc.wait(timeout=5)
    finally:
        stop_rss = victim.stop()
        victim_peak = _effective_peak_bytes(reaped_victim_rss if reaped_victim_rss is not None else stop_rss, victim)
    _assert_rss_budget(victim_peak, "sigkill-victim")

    _check_sqlite_integrity(crash_path)
    rec = _start_service(work / "svc-recover", "fr-recover")
    try:
        with rec.measure("reopen") as p_rec:
            book = rec.client.open(crash_path)
        assert book.info["format_version"] == 13
        assert len(book.names()["names"]) == 1
        assert len(book.sheet_tables()["tables"]) == 1
        assert book.read("Sheet1", 1, 4, 1, 4)["cells"][0]["value"] == 21
        assert book.read("Sheet1", 4, 1, 4, 1)["cells"][0]["kind"] == "error"
        book.close()
    finally:
        rec_peak = _effective_peak_bytes(rec.stop(), rec)
    _assert_rss_budget(rec_peak, "sigkill-recovery")

    return {
        "direct_sqlite_passed": True,
        "v12_reject_passed": True,
        "direct_peak_rss_mib": _mib(direct_peak) if direct_peak else None,
        "sigkill_reopen_s": p_rec["seconds"],
        "sigkill_victim_rss_mib": _mib(victim_peak) if victim_peak else None,
        "sigkill_recovery_rss_mib": _mib(rec_peak) if rec_peak else None,
        "passed": True,
    }


def qualify_xlsx_ods_roundtrip_and_xml(work: Path) -> dict:
    wb_path = work / "fr-rt.dhwb"
    xlsx_out = work / "fr-rt.xlsx"
    ods_out = work / "fr-rt.ods"
    error_literals = ("#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#SPILL!", "#CALC!")

    svc = _start_service(work / "svc-rt", "fr-rt")
    try:
        book = svc.client.open(wb_path, create=True)
        book.apply("sheet_add", name="Sheet2")
        cells_s1 = [
            {"row": 1, "col": 1, "source": "Item"},
            {"row": 1, "col": 2, "source": "Amount"},
            {"row": 2, "col": 1, "source": "Pens"},
            {"row": 2, "col": 2, "source": "10"},
            {"row": 3, "col": 1, "source": "Ink"},
            {"row": 3, "col": 2, "source": "20"},
            {"row": 1, "col": 7, "source": "5"},
            {"row": 1, "col": 8, "source": "11"},
            {"row": 2, "col": 8, "source": "13"},
        ]
        for idx, err in enumerate(error_literals, start=1):
            cells_s1.append({"row": idx, "col": 10, "source": err})
        book.apply("edit", "Sheet1", cells=cells_s1)
        book.apply("edit", "Sheet2", cells=[
            {"row": 1, "col": 1, "source": "Key"},
            {"row": 1, "col": 2, "source": "Score"},
            {"row": 2, "col": 1, "source": "K1"},
            {"row": 2, "col": 2, "source": "7"},
            {"row": 1, "col": 7, "source": "15"},
        ])
        book.save_name("TaxRate", kind="expression", formula="=0.2")
        book.save_name("TaxRate", kind="expression", formula="=0.5", scope_sheet="Sheet2")
        book.save_name("Amounts", reference="'Sheet1'!$B$2:$B$3")
        book.save_name("DoubleIt", kind="expression", formula="=LAMBDA(x,x*2)")
        book.save_sheet_table(
            "Sales", sheet="Sheet1", r1=1, c1=1, r2=3, c2=2,
            header_row=True, totals_row=False, auto_filter=True,
            style={"name": "TableStyleMedium2", "show_row_stripes": True},
        )
        book.set_auto_filter(1, 1, 2, 2, sheet="Sheet2")
        book.apply("edit", "Sheet1", cells=[
            {"row": 1, "col": 4, "source": "=SUM(Sales[Amount])"},
            {"row": 2, "col": 4, "source": "=SUM(Amounts)*TaxRate"},
            {"row": 3, "col": 4, "source": "=DoubleIt(7)"},
            {"row": 4, "col": 4, "source": "=SUM(Sheet1:Sheet2!G1)"},
            {"row": 5, "col": 4, "source": "=SUM(H:H)"},
            {"row": 6, "col": 4, "source": "=SUM({1,2;3,4})"},
            {"row": 7, "col": 4, "source": "=IFERROR(J7,99)"},
        ])
        book.apply("edit", "Sheet2", cells=[{"row": 1, "col": 4, "source": "=10*TaxRate"}])

        # Verify native evaluations before export
        s1_res = {(c["row"], c["col"]): c for c in book.read("Sheet1", 1, 4, 7, 4)["cells"]}
        assert s1_res[(1, 4)]["value"] == 30, s1_res[(1, 4)]
        assert abs(s1_res[(2, 4)]["value"] - 6.0) < 1e-9, s1_res[(2, 4)]
        assert s1_res[(3, 4)]["value"] == 14, s1_res[(3, 4)]
        assert s1_res[(4, 4)]["value"] == 20, s1_res[(4, 4)]
        assert s1_res[(5, 4)]["value"] == 24, s1_res[(5, 4)]
        assert s1_res[(6, 4)]["value"] == 10, s1_res[(6, 4)]
        assert s1_res[(7, 4)]["value"] == 99, s1_res[(7, 4)]
        assert book.read("Sheet2", 1, 4, 1, 4)["cells"][0]["value"] == 5

        exp_xlsx = book.export_spreadsheet_file(xlsx_out, overwrite=True)
        unexpected_exp = [
            e for e in exp_xlsx.get("report_entries", [])
            if e.get("category") != "formula.display_not_evaluated"
        ]
        assert unexpected_exp == [], unexpected_exp
        exp_ods = book.export_spreadsheet_file(ods_out, format="ods", overwrite=True)
        allowed_ods_exp = {"formula.structured_reference", "formula.cache_omitted", "formula.display_not_evaluated"}
        unexpected_ods_exp = [
            e for e in exp_ods.get("report_entries", [])
            if e.get("category") not in allowed_ods_exp
        ]
        assert unexpected_ods_exp == [], unexpected_ods_exp
        book.close()

        # Independent stdlib XML verification: XLSX
        with zipfile.ZipFile(xlsx_out) as z:
            wb_xml = ET.fromstring(z.read("xl/workbook.xml"))
            dns = wb_xml.findall(f".//{{{XLSX_NS}}}definedName")
            assert len(dns) == 4, [e.get("name") for e in dns]
            scoped_tax = [e for e in dns if e.get("name") == "TaxRate" and e.get("localSheetId") == "1"]
            assert len(scoped_tax) == 1, [(e.get("name"), e.get("localSheetId")) for e in dns]
            tbl_xml = ET.fromstring(z.read("xl/tables/table1.xml"))
            assert tbl_xml.get("name") == "Sales"
            assert tbl_xml.find(f"{{{XLSX_NS}}}autoFilter") is not None
            s1_xml = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            err_cells = [c for c in s1_xml.findall(f".//{{{XLSX_NS}}}c") if c.get("t") == "e"]
            assert len(err_cells) == 9, [c.get("r") for c in err_cells]
            assert [c.findtext(f"{{{XLSX_NS}}}v") for c in err_cells] == list(error_literals)
            s2_xml = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
            assert s2_xml.find(f"{{{XLSX_NS}}}autoFilter") is not None

        # Independent stdlib XML verification: ODS
        with zipfile.ZipFile(ods_out) as z:
            ods_xml = ET.fromstring(z.read("content.xml"))
            ods_named = (
                ods_xml.findall(f".//{{{ODS_TABLE_NS}}}named-range")
                + ods_xml.findall(f".//{{{ODS_TABLE_NS}}}named-expression")
            )
            assert len(ods_named) == 4, len(ods_named)
            s2_tables = [
                t for t in ods_xml.findall(f".//{{{ODS_TABLE_NS}}}table")
                if t.get(f"{{{ODS_TABLE_NS}}}name") == "Sheet2"
            ]
            assert len(s2_tables) == 1
            s2_named = [
                el.get(f"{{{ODS_TABLE_NS}}}name")
                for el in s2_tables[0].findall(f".//{{{ODS_TABLE_NS}}}named-expression")
                + s2_tables[0].findall(f".//{{{ODS_TABLE_NS}}}named-range")
            ]
            assert "TaxRate" in s2_named, s2_named
            ods_dbs = ods_xml.findall(f".//{{{ODS_TABLE_NS}}}database-range")
            assert len(ods_dbs) == 2, len(ods_dbs)
            ods_errs = [
                c for c in ods_xml.findall(f".//{{{ODS_TABLE_NS}}}table-cell")
                if c.get(f"{{{ODS_CALCEXT_NS}}}value-type") == "error"
            ]
            assert len(ods_errs) == 9, len(ods_errs)
            assert [c.findtext(f"{{{ODS_TEXT_NS}}}p") for c in ods_errs] == list(error_literals)

        # Re-import XLSX via staged apply and verify 0 report entries & exact values
        sum_xlsx = svc.client.prepare_spreadsheet_file(xlsx_out, mode="formulas", local=True)
        assert sum_xlsx["report_entries"] == [], sum_xlsx["report_entries"]
        re_xlsx_path = work / "fr-rt-xlsx-re.dhwb"
        re_xlsx = svc.client.open(re_xlsx_path, create=True)
        try:
            re_xlsx.import_staged(sum_xlsx, target="replace_empty")
            re_xlsx.refresh()
            assert re_xlsx.info["format_version"] == 13
            assert len(re_xlsx.names()["names"]) == 4
            assert len(re_xlsx.sheet_tables()["tables"]) == 1
            assert len(re_xlsx.sheet_tables()["auto_filters"]) == 1
            rx1 = {(c["row"], c["col"]): c for c in re_xlsx.read("Sheet1", 1, 4, 7, 4)["cells"]}
            assert rx1[(1, 4)]["value"] == 30
            assert abs(rx1[(2, 4)]["value"] - 6.0) < 1e-9
            assert rx1[(3, 4)]["value"] == 14
            assert rx1[(4, 4)]["value"] == 20
            assert rx1[(5, 4)]["value"] == 24
            assert rx1[(6, 4)]["value"] == 10
            assert rx1[(7, 4)]["value"] == 99
            assert re_xlsx.read("Sheet2", 1, 4, 1, 4)["cells"][0]["value"] == 5
            rx_err = re_xlsx.read("Sheet1", 1, 10, 9, 10)["cells"]
            assert [c["display"] for c in rx_err] == list(error_literals)
            assert all(c["kind"] == "error" for c in rx_err)
        finally:
            re_xlsx.close()
        _check_sqlite_integrity(re_xlsx_path)

        # Re-import ODS via staged apply and verify exact values & error literals
        sum_ods = svc.client.prepare_spreadsheet_file(ods_out, mode="formulas", local=True)
        assert sum_ods["report_entries"] == [], sum_ods["report_entries"]
        re_ods_path = work / "fr-rt-ods-re.dhwb"
        re_ods = svc.client.open(re_ods_path, create=True)
        try:
            re_ods.import_staged(sum_ods, target="replace_empty")
            re_ods.refresh()
            assert re_ods.info["format_version"] == 13
            assert len(re_ods.names()["names"]) == 4
            ods_st = re_ods.sheet_tables()
            assert len(ods_st["tables"]) == 1, ods_st["tables"]
            assert ods_st["tables"][0]["name"] == "Sales"
            assert [c["name"] for c in ods_st["tables"][0]["columns"]] == ["Item", "Amount"]
            assert len(ods_st["auto_filters"]) == 1, ods_st["auto_filters"]
            ro1 = {(c["row"], c["col"]): c for c in re_ods.read("Sheet1", 1, 4, 7, 4)["cells"]}
            assert ro1[(1, 4)]["value"] == 30
            assert abs(ro1[(2, 4)]["value"] - 6.0) < 1e-9
            assert ro1[(3, 4)]["value"] == 14
            assert ro1[(4, 4)]["value"] == 20
            assert ro1[(5, 4)]["value"] == 24
            assert ro1[(6, 4)]["value"] == 10
            assert ro1[(7, 4)]["value"] == 99
            assert re_ods.read("Sheet2", 1, 4, 1, 4)["cells"][0]["value"] == 5
            ro_err = re_ods.read("Sheet1", 1, 10, 9, 10)["cells"]
            assert [c["display"] for c in ro_err] == list(error_literals)
            assert all(c["kind"] == "error" for c in ro_err)
        finally:
            re_ods.close()
        _check_sqlite_integrity(re_ods_path)
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)
    _assert_rss_budget(peak, "xlsx-ods-roundtrip")
    return {
        "error_literals_verified": len(error_literals),
        "xlsx_report_entries": len(sum_xlsx["report_entries"]),
        "ods_report_entries": len(sum_ods["report_entries"]),
        "ods_export_report_entries": len(exp_ods.get("report_entries", [])),
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Excel Fidelity Increment 8a (v13) qualification driver")
    parser.add_argument("--repeats", type=int, default=3, help="Repeat count for catalog open benchmark")
    parser.add_argument("--table-rows", type=int, default=100_000, help="Data rows for Excel table benchmark")
    parser.add_argument("--large-rows", type=int, default=50_000, help="Rows (x20 cols) for large_structure benchmark")
    parser.add_argument("--write-evidence", type=Path, help="Optional path to write JSON evidence report")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="dh-qualify-8a-") as td:
        work = Path(td)
        report = {
            "increment": "Excel Fidelity Increment 8a (Formula Reach, Native Format v13)",
            "format_version": 13,
            "calculation_version": CALCULATION_VERSION,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "host": {
                "platform": platform.platform(),
                "machine": platform.machine(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "rss_supported": _SUPPORTS_RSS,
            },
            "budgets": {
                "open_seconds": OPENING_BUDGET_SECONDS,
                "edit_ack_ms": EDIT_ACK_BUDGET_MS,
                "roundtrip_seconds": ROUNDTRIP_BUDGET_SECONDS,
                "service_rss_mib": round(SERVICE_MEMORY_TARGET / (1024 * 1024), 2),
            },
            "max_bounds_catalog": qualify_max_bounds_catalog(work, repeats=args.repeats),
            "table_100k_benchmark": qualify_table_100k(work, rows=args.table_rows),
            "large_structure_1m": qualify_large_structure_1m(work, rows=args.large_rows, cols=20),
            "direct_sqlite_and_sigkill": qualify_direct_sqlite_and_sigkill(work),
            "xlsx_ods_roundtrip_and_xml": qualify_xlsx_ods_roundtrip_and_xml(work),
        }

    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.write_evidence:
        args.write_evidence.parent.mkdir(parents=True, exist_ok=True)
        args.write_evidence.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
