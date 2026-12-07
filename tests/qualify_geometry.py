# SPDX-License-Identifier: GPL-3.0-only
"""Excel Fidelity Increment 2 (Sheet Geometry) capacity, crash-safety, direct-SQLite & round-trip qualification driver.

Drives real HTTP LocalService processes through the Python SDK (MeasuredService on macOS/Linux,
plain LocalService fallback on Windows) so wall time, opening budgets, and peak service RSS
(ru_maxrss + per-phase sampled RSS) reflect the production client/service stack.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import shutil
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

from datahorizon.client import LocalService  # noqa: E402
from datahorizon.engine import Workbook  # noqa: E402
from datahorizon.geometry import MAX_MERGES_PER_SHEET  # noqa: E402
from datahorizon.metadata import V10_MAX_FROZEN_COLUMNS, V10_MAX_FROZEN_ROWS, V10_MAX_RANGES  # noqa: E402
from qualify_large_interchange import (  # noqa: E402
    MeasuredService,
    OPENING_BUDGET_SECONDS,
    SERVICE_MEMORY_TARGET,
    maxrss_bytes,
)

XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
ODS_TABLE_NS = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
ODS_STYLE_NS = "urn:oasis:names:tc:opendocument:xmlns:style:1.0"
ODS_CONFIG_NS = "urn:oasis:names:tc:opendocument:xmlns:config:1.0"
_SUPPORTS_RSS = sys.platform == "darwin" or sys.platform.startswith("linux")


class _FallbackService:
    """Minimal LocalService wrapper for platforms without MeasuredService RSS sampling (e.g. Windows)."""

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


def _sampled_peak_bytes(svc) -> int:
    return max((p.get("peak_rss_bytes", 0) for p in getattr(svc, "phases", ())), default=0)


def _effective_peak_bytes(reaped_rss: int | None, svc) -> int | None:
    sampled = _sampled_peak_bytes(svc)
    if reaped_rss is None:
        return sampled if sampled > 0 else None
    return max(reaped_rss, sampled)


def _loadavg():
    try:
        return [round(v, 3) for v in os.getloadavg()]
    except OSError:
        return None


def _check_sqlite_integrity(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",), f"integrity_check failed for {path}"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None, f"foreign_key_check failed for {path}"


def _build_255_sheet_fixture(path: Path) -> dict:
    """Create a native v10 workbook with 255 sheets carrying merges, RLE presentation, tab colors, and 25 hidden sheets."""
    wb = Workbook(str(path), create=True)
    try:
        wb.ensure_v10()
        with wb.db:
            wb.db.execute("UPDATE dh_meta SET format_version=10")
            s1_id = wb.db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            sheet_ids = [(s1_id, "Sheet1", 0)]
            for idx in range(2, 256):
                sid = str(uuid.uuid4())
                name = f"Sheet{idx}"
                wb.db.execute("INSERT INTO sheets(id, name, position) VALUES(?,?,?)", (sid, name, idx - 1))
                sheet_ids.append((sid, name, idx - 1))

            hidden_count = 0
            merges_total = 0
            for idx, (sid, _name, _pos) in enumerate(sheet_ids):
                # 10 disjoint merges per sheet -> 2,550 workbook-wide merges.
                ranges = [[r * 2 + 1, 1, r * 2 + 1, 2] for r in range(10)]
                merges_total += len(ranges)
                wb.db.execute(
                    "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES('merges', 'ranges', ?, ?)",
                    (sid, json.dumps({"ranges": ranges}, separators=(",", ":"))),
                )
                pres = {
                    "default_row_height": 28,
                    "default_column_width": 120,
                    "frozen_rows": 2,
                    "frozen_columns": 1,
                    "row_ranges": [[0, 1, 34], [10, 29, 30]],
                    "column_ranges": [[0, 0, 150], [1, 4, 130]],
                    "hidden_row_ranges": [[40, 44]],
                    "hidden_column_ranges": [[8, 9]],
                }
                wb.db.execute(
                    "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES('presentation', 'view', ?, ?)",
                    (sid, json.dumps(pres, separators=(",", ":"))),
                )
                is_hidden = (idx >= 230)
                if is_hidden:
                    hidden_count += 1
                color = f"#{(30 + (idx * 7) % 200):02X}{(60 + (idx * 11) % 180):02X}{(90 + (idx * 13) % 150):02X}"
                props = {"visibility": "hidden" if is_hidden else "visible", "tab_color": color}
                wb.db.execute(
                    "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES('sheet_properties', 'sheet', ?, ?)",
                    (sid, json.dumps(props, separators=(",", ":"))),
                )
                wb.db.execute(
                    "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 1, ?, 'text', '{}')",
                    (sid, f"Header-{idx + 1}"),
                )
            dh_objects_count = wb.db.execute("SELECT COUNT(*) FROM dh_objects").fetchone()[0]
    finally:
        wb.close()
    _check_sqlite_integrity(path)
    return {
        "sheets": 255,
        "hidden_sheets": hidden_count,
        "merges_total": merges_total,
        "dh_objects_count": dh_objects_count,
        "file_bytes": path.stat().st_size,
    }


def _run_255_sheets_repeat(root: Path, template: Path, repeat_index: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix=f"sheets255-{repeat_index}-") as directory:
        path = Path(directory) / "sheets255.dhwb"
        shutil.copyfile(template, path)
        svc = _start_service(path.parent / "tmp", f"sheets255-{repeat_index}")
        start_load = _loadavg()
        try:
            with svc.measure("open"):
                t0 = time.perf_counter()
                book = svc.client.open(path)
                open_s = time.perf_counter() - t0
            sheets = book.info["sheets"]
            assert len(sheets) == 255, f"Expected 255 sheets, got {len(sheets)}"
            assert sum(1 for s in sheets if s.get("hidden")) == 25
            assert all(s.get("tab_color") for s in sheets)

            with svc.measure("read_geometry"):
                t1 = time.perf_counter()
                m1 = book.merges("Sheet1")["ranges"]
                m255 = book.merges("Sheet255")["ranges"]
                p1 = book.get_presentation("Sheet1")
                p255 = book.get_presentation("Sheet255")
                read_ms = (time.perf_counter() - t1) * 1000.0
            assert len(m1) == 10 and len(m255) == 10
            assert p1["frozen_rows"] == 2 and p255["default_row_height"] == 28
            book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        return {
            "repeat": repeat_index,
            "start_load": start_load,
            "open_s": round(open_s, 4),
            "read_geometry_ms": round(read_ms, 2),
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
        }


def _build_max_bounds_fixture(path: Path) -> dict:
    """Create a native v10 workbook at exact single-sheet geometry bounds: 10,000 merges + 16,384 RLE intervals."""
    wb = Workbook(str(path), create=True)
    try:
        wb.ensure_v10()
        # 10,000 disjoint 1x2 horizontal merges: 500 rows x 20 pairs (cols 1..40, rows 10..509).
        merges = [
            [row, col * 2 + 1, row, col * 2 + 2]
            for row in range(10, 510)
            for col in range(20)
        ]
        assert len(merges) == MAX_MERGES_PER_SHEET
        merges_payload = json.dumps({"ranges": merges}, separators=(",", ":"))

        # 16,384 non-adjacent row_ranges (0-based even rows 0, 2, ..., 32766) +
        # 16,384 non-adjacent hidden_row_ranges (0-based odd rows 1, 3, ..., 32767) + 256 column_ranges (~489 KiB <= 512 KiB).
        # 0-based odd rows 1, 3, 5 (1-based rows 2, 4, 6) are hidden for the SUBTOTAL/AGGREGATE test cells.
        row_ranges = [[i * 2, i * 2, 32] for i in range(V10_MAX_RANGES)]
        hidden_row_ranges = [[i * 2 + 1, i * 2 + 1] for i in range(V10_MAX_RANGES)]
        col_ranges = [[c * 2, c * 2, 130] for c in range(256)]
        pres = {
            "default_row_height": 26,
            "default_column_width": 110,
            "frozen_rows": V10_MAX_FROZEN_ROWS,
            "frozen_columns": V10_MAX_FROZEN_COLUMNS,
            "row_ranges": row_ranges,
            "column_ranges": col_ranges,
            "hidden_row_ranges": hidden_row_ranges,
        }
        pres_payload = json.dumps(pres, separators=(",", ":"))
        assert len(merges_payload.encode()) <= 512 * 1024, len(merges_payload.encode())
        assert len(pres_payload.encode()) <= 512 * 1024, len(pres_payload.encode())

        with wb.db:
            wb.db.execute("UPDATE dh_meta SET format_version=10")
            s1_id = wb.db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            wb.db.execute(
                "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES('merges', 'ranges', ?, ?)",
                (s1_id, merges_payload),
            )
            wb.db.execute(
                "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES('presentation', 'view', ?, ?)",
                (s1_id, pres_payload),
            )
            # Rows 1..6 in col 1 (1-based): values 10, 20, 30, 40, 50, 60.
            # Visible rows 1, 3, 5 sum to 10 + 30 + 50 = 90; all rows sum to 210.
            for r in range(1, 7):
                wb.db.execute(
                    "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, ?, 1, ?, 'number', '{}')",
                    (s1_id, r, str(r * 10)),
                )
            wb.db.execute(
                "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 2, '=SUBTOTAL(109,A1:A6)', 'formula', '{}')",
                (s1_id,),
            )
            wb.db.execute(
                "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 3, '=AGGREGATE(9,5,A1:A6)', 'formula', '{}')",
                (s1_id,),
            )
            wb.db.execute(
                "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 4, '=SUBTOTAL(9,A1:A6)', 'formula', '{}')",
                (s1_id,),
            )
    finally:
        wb.close()
    _check_sqlite_integrity(path)
    return {
        "merges_count": len(merges),
        "merges_payload_bytes": len(merges_payload.encode()),
        "row_ranges_count": len(row_ranges),
        "hidden_row_ranges_count": len(hidden_row_ranges),
        "column_ranges_count": len(col_ranges),
        "total_rle_intervals": len(row_ranges) + len(hidden_row_ranges) + len(col_ranges),
        "presentation_payload_bytes": len(pres_payload.encode()),
        "frozen_rows": V10_MAX_FROZEN_ROWS,
        "frozen_columns": V10_MAX_FROZEN_COLUMNS,
        "file_bytes": path.stat().st_size,
    }


def _run_max_bounds_repeat(root: Path, template: Path, repeat_index: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix=f"maxbounds-{repeat_index}-") as directory:
        path = Path(directory) / "maxbounds.dhwb"
        shutil.copyfile(template, path)
        svc = _start_service(path.parent / "tmp", f"maxbounds-{repeat_index}")
        start_load = _loadavg()
        try:
            with svc.measure("open"):
                t0 = time.perf_counter()
                book = svc.client.open(path)
                open_s = time.perf_counter() - t0
            with svc.measure("read_merges"):
                t1 = time.perf_counter()
                merges = book.merges("Sheet1")["ranges"]
                merges_ms = (time.perf_counter() - t1) * 1000.0
            assert len(merges) == MAX_MERGES_PER_SHEET
            with svc.measure("read_presentation"):
                t2 = time.perf_counter()
                pres = book.get_presentation("Sheet1")
                pres_ms = (time.perf_counter() - t2) * 1000.0
            assert len(pres["row_ranges"]) == V10_MAX_RANGES
            assert len(pres["hidden_row_ranges"]) == V10_MAX_RANGES
            assert pres["frozen_rows"] == V10_MAX_FROZEN_ROWS and pres["frozen_columns"] == V10_MAX_FROZEN_COLUMNS

            # Verify SUBTOTAL(109) and AGGREGATE(9,5) respect the 16,384-interval hidden_row_ranges.
            with svc.measure("calc_subtotal"):
                t3 = time.perf_counter()
                cells = {
                    c["col"]: c["value"]
                    for c in book.read("Sheet1", 1, 2, 1, 4, calculation="fresh")["cells"]
                }
                calc_ms = (time.perf_counter() - t3) * 1000.0
            assert cells == {2: 90, 3: 90, 4: 210}, f"Unexpected SUBTOTAL/AGGREGATE values: {cells}"

            # Exercise unmerge + re-merge + undo + redo at 10,000-merge scale (verification reads outside timer).
            with svc.measure("unmerge_remerge_undo"):
                t4 = time.perf_counter()
                book.unmerge_cells(10, 1, 10, 2, sheet="Sheet1")
                book.merge_cells(10, 1, 10, 2, sheet="Sheet1")
                book.apply("undo")
                book.apply("redo")
                mutate_ms = (time.perf_counter() - t4) * 1000.0
            assert len(book.merges("Sheet1")["ranges"]) == MAX_MERGES_PER_SHEET

            # Exercise rows_insert structural shift across 10,000 merges + 33,024 RLE intervals.
            with svc.measure("rows_insert_shift"):
                t5 = time.perf_counter()
                book.apply("rows_insert", sheet="Sheet1", start=10, count=2)
                shift_ms = (time.perf_counter() - t5) * 1000.0
            shifted_merges = book.merges("Sheet1")["ranges"]
            assert len(shifted_merges) == MAX_MERGES_PER_SHEET
            assert shifted_merges[0] == [12, 1, 12, 2], shifted_merges[0]
            book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        return {
            "repeat": repeat_index,
            "start_load": start_load,
            "open_s": round(open_s, 4),
            "read_merges_ms": round(merges_ms, 2),
            "read_presentation_ms": round(pres_ms, 2),
            "calc_subtotal_ms": round(calc_ms, 2),
            "unmerge_remerge_undo_ms": round(mutate_ms, 2),
            "rows_insert_shift_ms": round(shift_ms, 2),
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
        }


def _run_direct_sqlite_check(root: Path) -> dict:
    """Direct SQLite edits to covered cells and hidden rows while closed preserve invariants on reopen."""
    with tempfile.TemporaryDirectory(dir=root, prefix="direct-geom-") as directory:
        path = Path(directory) / "direct.dhwb"
        svc1 = _start_service(path.parent / "tmp1", "direct-setup")
        try:
            with svc1.measure("setup"):
                book = svc1.client.open(path, create=True)
                book.apply("edit", sheet="Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "Anchor"},
                    {"row": 1, "col": 4, "source": "10"},
                    {"row": 2, "col": 4, "source": "20"},
                    {"row": 3, "col": 4, "source": "30"},
                    {"row": 4, "col": 4, "source": "40"},
                    {"row": 1, "col": 5, "source": "=SUBTOTAL(109,D1:D4)"},
                    {"row": 2, "col": 5, "source": "=AGGREGATE(9,5,D1:D4)"},
                ])
                book.merge_cells(1, 1, 2, 2, sheet="Sheet1")
                before = {c["row"]: c["value"] for c in book.read("Sheet1", 1, 5, 2, 5, calculation="fresh")["cells"]}
                assert before == {1: 100, 2: 100}, before
                book.close()
        finally:
            setup_rss = _effective_peak_bytes(svc1.stop(), svc1)

        # External direct SQLite writer:
        # 1. Inserts an inert value into covered cell B1 (row 1, col 2) inside A1:B2.
        # 2. Writes hidden_row_ranges=[[1, 2]] (hiding 1-based rows 2 and 3 -> values 20 and 30).
        with closing(sqlite3.connect(path)) as db, db:
            sheet_id = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            db.execute(
                "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 2, 'DirectCovered', 'text', '{}')",
                (sheet_id,),
            )
            db.execute(
                "INSERT OR REPLACE INTO dh_objects(namespace, id, sheet_id, payload) VALUES('presentation', 'view', ?, ?)",
                (sheet_id, json.dumps({"hidden_row_ranges": [[1, 2]]}, separators=(",", ":"))),
            )

        svc2 = _start_service(path.parent / "tmp2", "direct-verify")
        try:
            with svc2.measure("verify"):
                book2 = svc2.client.open(path)
                # Reopened workbook reflects direct-edited hidden rows in SUBTOTAL/AGGREGATE (10 + 40 = 50).
                after = {c["row"]: c["value"] for c in book2.read("Sheet1", 1, 5, 2, 5, calculation="fresh")["cells"]}
                assert after == {1: 50, 2: 50}, after
                # Anchor cell A1 reads "Anchor"; covered cell B1 was NOT silently deleted by open/refresh.
                anchor = book2.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
                assert anchor["value"] == "Anchor", anchor
                with closing(sqlite3.connect(path)) as db:
                    sheet_id = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
                    covered_row = db.execute(
                        "SELECT source FROM cells WHERE sheet_id=? AND row=1 AND col=2", (sheet_id,)
                    ).fetchone()
                    assert covered_row == ("DirectCovered",), covered_row
                book2.close()
        finally:
            verify_rss = _effective_peak_bytes(svc2.stop(), svc2)

        _check_sqlite_integrity(path)
        rss_values = [r for r in (setup_rss, verify_rss) if r is not None]
        peak_rss = max(rss_values) if rss_values else None
        return {
            "passed": True,
            "covered_cell_preserved_inert": True,
            "subtotal_before_direct_hide": 100,
            "subtotal_after_direct_hide": 50,
            "aggregate_after_direct_hide": 50,
            "peak_rss_bytes": peak_rss,
            "peak_rss_mib": _mib(peak_rss),
        }


def _run_sigkill_crash_check(root: Path) -> dict:
    """SIGKILL a live LocalService after v10 geometry mutations; verify SQLite integrity and surviving state."""
    with tempfile.TemporaryDirectory(dir=root, prefix="sigkill-geom-") as directory:
        path = Path(directory) / "sigkill.dhwb"
        svc1 = _start_service(path.parent / "tmp1", "sigkill-victim")
        reaped_victim_rss: int | None = None
        try:
            with svc1.measure("mutations"):
                book = svc1.client.open(path, create=True)
                book.apply("sheet_add", name="HiddenTab")
                book.apply("edit", sheet="Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "Title"},
                    {"row": 3, "col": 1, "source": "10"},
                    {"row": 4, "col": 1, "source": "25"},
                    {"row": 5, "col": 1, "source": "40"},
                    {"row": 3, "col": 2, "source": "=SUBTOTAL(109,A3:A5)"},
                    {"row": 4, "col": 2, "source": "=AGGREGATE(9,5,A3:A5)"},
                ])
                book.merge_cells(1, 1, 1, 3, sheet="Sheet1", center=True)
                book.set_presentation(
                    {
                        "default_row_height": 30,
                        "default_column_width": 125,
                        "frozen_rows": 2,
                        "frozen_columns": 1,
                        "hidden_row_ranges": [[3, 3]],  # hides 1-based row 4 (value 25)
                    },
                    sheet="Sheet1",
                )
                book.set_sheet_properties(sheet="Sheet1", tab_color="#2563EB")
                book.set_sheet_properties(sheet="HiddenTab", visibility="hidden", tab_color="#DC2626")
            # Hard kill without close() — verifies SQLite atomic rollback-journal durability on abrupt exit.
            proc = svc1.local.process
            proc.kill()
            if _SUPPORTS_RSS:
                _, status, usage = os.wait4(proc.pid, 0)
                proc.returncode = os.waitstatus_to_exitcode(status)
                reaped_victim_rss = maxrss_bytes(usage)
            else:
                proc.wait(timeout=10)
        finally:
            stop_rss = svc1.stop()
            victim_rss = _effective_peak_bytes(reaped_victim_rss if reaped_victim_rss is not None else stop_rss, svc1)

        _check_sqlite_integrity(path)

        svc2 = _start_service(path.parent / "tmp2", "sigkill-recovery")
        try:
            with svc2.measure("reopen"):
                t0 = time.perf_counter()
                book2 = svc2.client.open(path)
                reopen_s = time.perf_counter() - t0
            assert book2.merges("Sheet1")["ranges"] == [[1, 1, 1, 3]]
            pres = book2.get_presentation("Sheet1")
            assert pres["default_row_height"] == 30 and pres["frozen_rows"] == 2
            assert pres["hidden_row_ranges"] == [[3, 3]]
            sheets_by_name = {s["name"]: s for s in book2.info["sheets"]}
            assert sheets_by_name["Sheet1"]["tab_color"] == "#2563EB"
            assert sheets_by_name["Sheet1"]["hidden"] is False
            assert sheets_by_name["HiddenTab"]["hidden"] is True
            assert sheets_by_name["HiddenTab"]["tab_color"] == "#DC2626"
            vals = {c["row"]: c["value"] for c in book2.read("Sheet1", 3, 2, 4, 2, calculation="fresh")["cells"]}
            assert vals == {3: 50, 4: 50}, vals
            book2.close()
        finally:
            recovery_rss = _effective_peak_bytes(svc2.stop(), svc2)

        return {
            "passed": True,
            "reopen_s": round(reopen_s, 4),
            "subtotal_after_recovery": 50,
            "victim_peak_rss_bytes": victim_rss,
            "victim_peak_rss_mib": _mib(victim_rss),
            "recovery_peak_rss_bytes": recovery_rss,
            "recovery_peak_rss_mib": _mib(recovery_rss),
        }


def _verify_xlsx_xml(xlsx_path: Path) -> dict:
    """Independent stdlib OOXML inspection (plus openpyxl when installed)."""
    with zipfile.ZipFile(xlsx_path) as zf:
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        s1_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        s2_root = ET.fromstring(zf.read("xl/worksheets/sheet2.xml"))
    sheets = wb_root.findall(f".//{{{XLSX_NS}}}sheet")
    sheet_states = {s.attrib.get("name"): s.attrib.get("state", "visible") for s in sheets}
    assert sheet_states.get("HiddenSheet") == "hidden", sheet_states

    merges = [m.attrib.get("ref") for m in s1_root.findall(f".//{{{XLSX_NS}}}mergeCell")]
    assert "A1:C1" in merges and "D2:E3" in merges, merges

    tab_color1 = s1_root.find(f".//{{{XLSX_NS}}}sheetPr/{{{XLSX_NS}}}tabColor")
    assert tab_color1 is not None and tab_color1.attrib.get("rgb", "").upper().endswith("1D4ED8"), tab_color1
    tab_color2 = s2_root.find(f".//{{{XLSX_NS}}}sheetPr/{{{XLSX_NS}}}tabColor")
    assert tab_color2 is not None and tab_color2.attrib.get("rgb", "").upper().endswith("059669"), tab_color2

    pane = s1_root.find(f".//{{{XLSX_NS}}}sheetViews/{{{XLSX_NS}}}sheetView/{{{XLSX_NS}}}pane")
    assert pane is not None and pane.attrib.get("state") == "frozen"
    assert pane.attrib.get("ySplit") == "3" and pane.attrib.get("xSplit") == "2"

    fmt_pr = s1_root.find(f".//{{{XLSX_NS}}}sheetFormatPr")
    assert fmt_pr is not None and "defaultRowHeight" in fmt_pr.attrib and "defaultColWidth" in fmt_pr.attrib

    cols = s1_root.findall(f".//{{{XLSX_NS}}}cols/{{{XLSX_NS}}}col")
    assert any(c.attrib.get("hidden") == "1" for c in cols), "Expected hidden column in XLSX"
    assert any(c.attrib.get("customWidth") == "1" for c in cols), "Expected customWidth column in XLSX"

    rows = s1_root.findall(f".//{{{XLSX_NS}}}sheetData/{{{XLSX_NS}}}row")
    assert any(r.attrib.get("hidden") == "1" for r in rows), "Expected hidden row in XLSX"
    assert any(r.attrib.get("customHeight") == "1" for r in rows), "Expected customHeight row in XLSX"

    openpyxl_verified = False
    try:
        import openpyxl  # type: ignore
        wb = openpyxl.load_workbook(xlsx_path)
        try:
            ws1 = wb["Summary"]
            ws2 = wb["HiddenSheet"]
            merged = {str(r) for r in ws1.merged_cells.ranges}
            assert {"A1:C1", "D2:E3"}.issubset(merged), merged
            assert ws1.freeze_panes == "C4", ws1.freeze_panes
            assert ws1.sheet_properties.tabColor.rgb.upper().endswith("1D4ED8")
            assert ws2.sheet_state == "hidden"
            assert ws2.sheet_properties.tabColor.rgb.upper().endswith("059669")
            assert ws1.row_dimensions[6].hidden is True
            assert ws1.column_dimensions["G"].hidden is True
            assert ws1.row_dimensions[1].height is not None and ws1.row_dimensions[1].height > 25
            assert ws1.column_dimensions["A"].width is not None and ws1.column_dimensions["A"].width > 15
            openpyxl_verified = True
        finally:
            wb.close()
    except ImportError:
        pass

    return {"xml_verified": True, "openpyxl_verified": openpyxl_verified, "merges": merges}


def _verify_ods_xml(ods_path: Path) -> dict:
    """Independent stdlib ODF inspection (plus odfpy when installed)."""
    with zipfile.ZipFile(ods_path) as zf:
        content = ET.fromstring(zf.read("content.xml"))
        settings = ET.fromstring(zf.read("settings.xml"))
    tables = content.findall(f".//{{{ODS_TABLE_NS}}}table")
    assert len(tables) == 2
    cells = tables[0].findall(f".//{{{ODS_TABLE_NS}}}table-cell")
    assert any(
        cell.attrib.get(f"{{{ODS_TABLE_NS}}}number-columns-spanned") == "3"
        for cell in cells
    ), "Expected 3-col span (A1:C1) in ODS"
    assert any(
        cell.attrib.get(f"{{{ODS_TABLE_NS}}}number-columns-spanned") == "2"
        and cell.attrib.get(f"{{{ODS_TABLE_NS}}}number-rows-spanned") == "2"
        for cell in cells
    ), "Expected 2x2 span (D2:E3) in ODS"
    assert tables[0].find(f".//{{{ODS_TABLE_NS}}}covered-table-cell") is not None
    assert any(
        row.attrib.get(f"{{{ODS_TABLE_NS}}}visibility") == "collapse"
        for row in tables[0].findall(f".//{{{ODS_TABLE_NS}}}table-row")
    ), "Expected collapsed hidden row in ODS"
    assert any(
        col.attrib.get(f"{{{ODS_TABLE_NS}}}visibility") == "collapse"
        for col in tables[0].findall(f".//{{{ODS_TABLE_NS}}}table-column")
    ), "Expected collapsed hidden col in ODS"

    # Custom row heights, column widths, hidden sheet style, and table:tab-color in content.xml.
    row_props = content.findall(f".//{{{ODS_STYLE_NS}}}table-row-properties")
    assert any(f"{{{ODS_STYLE_NS}}}row-height" in rp.attrib for rp in row_props), "Expected custom row-height in ODS"
    col_props = content.findall(f".//{{{ODS_STYLE_NS}}}table-column-properties")
    assert any(f"{{{ODS_STYLE_NS}}}column-width" in cp.attrib for cp in col_props), "Expected custom column-width in ODS"
    table_props = content.findall(f".//{{{ODS_STYLE_NS}}}table-properties")
    assert any(tp.attrib.get(f"{{{ODS_TABLE_NS}}}display") == "false" for tp in table_props), "Expected hidden table style in ODS"
    tab_colors = {tp.attrib.get(f"{{{ODS_TABLE_NS}}}tab-color") for tp in table_props} - {None}
    assert {"#1D4ED8", "#059669"}.issubset(tab_colors), tab_colors
    cfg_items = {
        el.attrib.get(f"{{{ODS_CONFIG_NS}}}name"): (el.text or "")
        for el in settings.findall(f".//{{{ODS_CONFIG_NS}}}config-item")
    }
    assert cfg_items.get("HorizontalSplitMode") == "2" and cfg_items.get("VerticalSplitMode") == "2", cfg_items
    assert cfg_items.get("HorizontalSplitPosition") == "2" and cfg_items.get("VerticalSplitPosition") == "3", cfg_items

    odfpy_verified = False
    try:
        from odf.opendocument import load as odf_load  # type: ignore
        from odf.table import Table, TableCell, TableColumn, TableRow  # type: ignore
        doc = odf_load(str(ods_path))
        odf_tables = doc.spreadsheet.getElementsByType(Table)
        names = [t.getAttribute("name") for t in odf_tables]
        assert names == ["Summary", "HiddenSheet"], names
        odf_cells = odf_tables[0].getElementsByType(TableCell)
        assert any(c.getAttribute("numbercolumnsspanned") == "3" for c in odf_cells)
        assert any(
            c.getAttribute("numbercolumnsspanned") == "2" and c.getAttribute("numberrowsspanned") == "2"
            for c in odf_cells
        )
        assert any(r.getAttribute("visibility") == "collapse" for r in odf_tables[0].getElementsByType(TableRow))
        assert any(c.getAttribute("visibility") == "collapse" for c in odf_tables[0].getElementsByType(TableColumn))
        odfpy_verified = True
    except ImportError:
        pass

    return {"xml_verified": True, "odfpy_verified": odfpy_verified}


def _assert_reimported_geometry(svc, out_file: Path, re_path: Path, fmt: str) -> dict:
    job = uuid.uuid4().hex
    try:
        prep = svc.client.prepare_spreadsheet_file(out_file, mode="formulas", local=True, job_id=job)
        report_entries = prep.get("report_entries", [])
        assert len(report_entries) == 0, f"Unexpected report entries on {fmt} re-import: {report_entries}"
        re_book = svc.client.open(re_path, create=True)
        try:
            re_book.import_staged(prep, target="replace_empty")
            re_book.refresh()
            assert re_book.merges("Summary")["ranges"] == [[1, 1, 1, 3], [2, 4, 3, 5]]
            re_pres = re_book.get_presentation("Summary")
            assert re_pres["frozen_rows"] == 3 and re_pres["frozen_columns"] == 2, re_pres
            assert re_pres.get("hidden_row_ranges") == [[5, 5]] or re_pres.get("hidden_rows") == [5], re_pres
            assert re_pres.get("hidden_column_ranges") == [[6, 6]] or re_pres.get("hidden_columns") == [6], re_pres
            assert abs(re_pres.get("default_row_height", 26) - 30) <= 2, re_pres
            assert abs(re_pres.get("default_column_width", 110) - 120) <= 6, re_pres

            # Verify custom row heights and column widths survived unit conversion across round-trip.
            row_heights = {int(k): v for k, v in re_pres.get("rows", {}).items()}
            for r1, r2, px in re_pres.get("row_ranges", []):
                for r in range(r1, r2 + 1):
                    row_heights[r] = px
            assert 0 in row_heights and abs(row_heights[0] - 44) <= 2, row_heights
            assert 4 in row_heights and abs(row_heights[4] - 36) <= 2, row_heights

            col_widths = {int(k): v for k, v in re_pres.get("columns", {}).items()}
            for c1, c2, px in re_pres.get("column_ranges", []):
                for c in range(c1, c2 + 1):
                    col_widths[c] = px
            assert 0 in col_widths and abs(col_widths[0] - 180) <= 8, col_widths
            assert 2 in col_widths and abs(col_widths[2] - 140) <= 8, col_widths

            re_sheets = {s["name"]: s for s in re_book.info["sheets"]}
            assert re_sheets["Summary"]["tab_color"] == "#1D4ED8"
            assert re_sheets["Summary"]["hidden"] is False
            assert re_sheets["HiddenSheet"]["hidden"] is True
            assert re_sheets["HiddenSheet"]["tab_color"] == "#059669"
            sub = re_book.read("Summary", 5, 2, 5, 2, calculation="fresh")["cells"][0]["value"]
            assert sub == 150, f"Expected SUBTOTAL(109)=150 after {fmt} round-trip, got {sub}"
        finally:
            re_book.close()
    finally:
        svc.client.discard_job(job)
    return {"report_entries": 0, "reimport_subtotal": 150, "roundtrip_passed": True}


def _run_roundtrip_check(root: Path) -> dict:
    """Full native -> bounded & streaming XLSX/ODS -> native round-trip + independent XML/library verification."""
    with tempfile.TemporaryDirectory(dir=root, prefix="roundtrip-geom-") as directory:
        base_dir = Path(directory)
        src_path = base_dir / "source.dhwb"
        svc = _start_service(base_dir / "tmp", "roundtrip")
        try:
            with svc.measure("roundtrip"):
                book = svc.client.open(src_path, create=True)
                book.apply("sheet_rename", sheet="Sheet1", name="Summary")
                book.apply("sheet_add", name="HiddenSheet")
                book.apply("edit", sheet="Summary", cells=[
                    {"row": 1, "col": 1, "source": "Quarterly Report"},
                    {"row": 2, "col": 4, "source": "Block"},
                    {"row": 5, "col": 1, "source": "100"},
                    {"row": 6, "col": 1, "source": "250"},
                    {"row": 7, "col": 1, "source": "50"},
                    {"row": 5, "col": 2, "source": "=SUBTOTAL(109,A5:A7)"},
                ])
                book.merge_cells(1, 1, 1, 3, sheet="Summary", center=True)
                book.merge_cells(2, 4, 3, 5, sheet="Summary")
                book.set_presentation(
                    {
                        "default_row_height": 30,
                        "default_column_width": 120,
                        "frozen_rows": 3,
                        "frozen_columns": 2,
                        "row_ranges": [[0, 0, 44], [4, 4, 36]],
                        "column_ranges": [[0, 0, 180], [2, 2, 140]],
                        "hidden_row_ranges": [[5, 5]],    # hides 1-based row 6 (250)
                        "hidden_column_ranges": [[6, 6]],  # hides 1-based col 7 (G)
                    },
                    sheet="Summary",
                )
                book.set_sheet_properties(sheet="Summary", tab_color="#1D4ED8")
                book.set_sheet_properties(sheet="HiddenSheet", visibility="hidden", tab_color="#059669")

                results = {}
                for fmt in ("xlsx", "ods"):
                    verify_xml = _verify_xlsx_xml if fmt == "xlsx" else _verify_ods_xml

                    # 1. Bounded export -> independent XML verify -> staged re-import verify.
                    exported = book.export_spreadsheet(fmt, scope="workbook", mode="formulas")
                    bounded_file = base_dir / f"exported-bounded.{fmt}"
                    bounded_file.write_bytes(base64.b64decode(exported["file_base64"]))
                    bounded_xml = verify_xml(bounded_file)
                    bounded_rt = _assert_reimported_geometry(
                        svc, bounded_file, base_dir / f"reimported-bounded-{fmt}.dhwb", f"{fmt}/bounded"
                    )

                    # 2. Streaming job export -> independent XML verify -> staged re-import verify.
                    stream_file = base_dir / f"exported-stream.{fmt}"
                    book.export_spreadsheet_file(stream_file, format=fmt, overwrite=True)
                    stream_xml = verify_xml(stream_file)
                    stream_rt = _assert_reimported_geometry(
                        svc, stream_file, base_dir / f"reimported-stream-{fmt}.dhwb", f"{fmt}/stream"
                    )

                    results[fmt] = {
                        **bounded_xml,
                        **bounded_rt,
                        "streaming_xml_verified": stream_xml["xml_verified"],
                        "streaming_roundtrip_passed": stream_rt["roundtrip_passed"],
                    }
                book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        return {
            "passed": True,
            "formats": results,
            "peak_rss_bytes": peak_rss,
            "peak_rss_mib": _mib(peak_rss),
        }


def run_qualification(*, repeats: int = 3) -> dict:
    with tempfile.TemporaryDirectory(prefix="dh-qualify-geom-") as raw_root:
        root = Path(raw_root)
        t255 = root / "template-255.dhwb"
        t255_meta = _build_255_sheet_fixture(t255)
        r255 = [_run_255_sheets_repeat(root, t255, i) for i in range(1, repeats + 1)]

        tmax = root / "template-max.dhwb"
        tmax_meta = _build_max_bounds_fixture(tmax)
        rmax = [_run_max_bounds_repeat(root, tmax, i) for i in range(1, repeats + 1)]

        direct = _run_direct_sqlite_check(root)
        sigkill = _run_sigkill_crash_check(root)
        roundtrip = _run_roundtrip_check(root)

    open255_median = round(statistics.median(r["open_s"] for r in r255), 4)
    open255_max = round(max(r["open_s"] for r in r255), 4)
    rss255_vals = [r["service_lifetime_peak_rss_bytes"] for r in r255 if r["service_lifetime_peak_rss_bytes"] is not None]
    rss255_max = max(rss255_vals) if rss255_vals else None

    openmax_median = round(statistics.median(r["open_s"] for r in rmax), 4)
    openmax_max = round(max(r["open_s"] for r in rmax), 4)
    rssmax_vals = [r["service_lifetime_peak_rss_bytes"] for r in rmax if r["service_lifetime_peak_rss_bytes"] is not None]
    rssmax_max = max(rssmax_vals) if rssmax_vals else None

    all_rss = [
        v
        for v in (
            rss255_max,
            rssmax_max,
            direct["peak_rss_bytes"],
            sigkill["victim_peak_rss_bytes"],
            sigkill["recovery_peak_rss_bytes"],
            roundtrip["peak_rss_bytes"],
        )
        if v is not None
    ]
    all_peak_bytes = max(all_rss) if all_rss else None

    gates = {
        "sheets_255_open_within_5s": open255_max <= OPENING_BUDGET_SECONDS,
        "max_bounds_open_within_5s": openmax_max <= OPENING_BUDGET_SECONDS,
        "peak_service_rss_within_256_mib": (all_peak_bytes is not None and all_peak_bytes <= SERVICE_MEMORY_TARGET)
        if _SUPPORTS_RSS
        else True,
        "direct_sqlite_passed": direct["passed"],
        "sigkill_crash_passed": sigkill["passed"],
        "roundtrip_xlsx_ods_passed": roundtrip["passed"],
    }

    return {
        "increment": "excel-fidelity-2",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "os_cache": "warm/uncontrolled",
        },
        "budgets": {
            "opening_seconds": OPENING_BUDGET_SECONDS,
            "service_memory_bytes": SERVICE_MEMORY_TARGET,
            "service_memory_mib": round(SERVICE_MEMORY_TARGET / (1024 * 1024), 2),
        },
        "workloads": {
            "sheets_255_opening": {
                "fixture": t255_meta,
                "repeats": r255,
                "summary": {
                    "open_s_median": open255_median,
                    "open_s_max": open255_max,
                    "peak_rss_mib_max": _mib(rss255_max),
                },
            },
            "max_bounds_10k_merges_16k_rle": {
                "fixture": tmax_meta,
                "repeats": rmax,
                "summary": {
                    "open_s_median": openmax_median,
                    "open_s_max": openmax_max,
                    "read_merges_ms_median": round(statistics.median(r["read_merges_ms"] for r in rmax), 2),
                    "read_presentation_ms_median": round(statistics.median(r["read_presentation_ms"] for r in rmax), 2),
                    "calc_subtotal_ms_median": round(statistics.median(r["calc_subtotal_ms"] for r in rmax), 2),
                    "unmerge_remerge_undo_ms_median": round(statistics.median(r["unmerge_remerge_undo_ms"] for r in rmax), 2),
                    "rows_insert_shift_ms_median": round(statistics.median(r["rows_insert_shift_ms"] for r in rmax), 2),
                    "peak_rss_mib_max": _mib(rssmax_max),
                },
            },
            "direct_sqlite_geometry_coherence": direct,
            "sigkill_crash_safety": sigkill,
            "roundtrip_xlsx_ods_fidelity": roundtrip,
        },
        "overall_peak_rss_bytes": all_peak_bytes,
        "overall_peak_rss_mib": _mib(all_peak_bytes),
        "gates": gates,
        "passed": all(gates.values()),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repeats", type=int, default=3, help="Repeats per capacity workload (default: 3)")
    parser.add_argument("--output", type=Path, help="Optional JSON path to write evidence")
    args = parser.parse_args(argv)

    report = run_qualification(repeats=args.repeats)
    rendered = json.dumps(report, indent=2, sort_keys=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
