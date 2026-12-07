# SPDX-License-Identifier: GPL-3.0-only
"""Excel Fidelity Increment 3 (Wider Cell Styles) capacity, 64k-style table, crash-safety, direct-SQLite & round-trip qualification driver.

Drives real HTTP LocalService processes through the Python SDK (MeasuredService on macOS/Linux,
plain LocalService fallback on Windows) so wall time, opening budgets, and peak service RSS
reflect the production client/service stack.
"""

from __future__ import annotations

import argparse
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
from datahorizon.styles import (  # noqa: E402
    MAX_PALETTE_STYLES,
    MAX_STYLE_RANGES,
    SHEET_STYLES_ID,
    SHEET_STYLES_NAMESPACE,
)
from datahorizon.xlsx_styles import MAX_STYLES  # noqa: E402
from qualify_large_interchange import (  # noqa: E402
    MeasuredService,
    OPENING_BUDGET_SECONDS,
    SERVICE_MEMORY_TARGET,
    maxrss_bytes,
)

XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
ODS_TABLE_NS = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
ODS_STYLE_NS = "urn:oasis:names:tc:opendocument:xmlns:style:1.0"
ODS_FO_NS = "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
ODS_DRAW_NS = "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
STYLE_TABLE_BUDGET_SECONDS = 300.0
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


def _build_255_sheet_styles_fixture(path: Path) -> dict:
    """Create a native v11 workbook with 255 sheets each carrying sheet_styles defaults + v11 cell styles."""
    wb = Workbook(str(path), create=True)
    try:
        wb.ensure_v11()
        with wb.db:
            wb.db.execute("UPDATE dh_meta SET format_version=11")
            s1_id = wb.db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            sheet_ids = [(s1_id, "Sheet1", 0)]
            for idx in range(2, 256):
                sid = str(uuid.uuid4())
                name = f"Sheet{idx}"
                wb.db.execute("INSERT INTO sheets(id, name, position) VALUES(?,?,?)", (sid, name, idx - 1))
                sheet_ids.append((sid, name, idx - 1))

            for idx, (sid, _name, _pos) in enumerate(sheet_ids):
                bg = f"#{(210 + (idx * 3) % 40):02x}{(220 + (idx * 5) % 30):02x}{(230 + (idx * 7) % 24):02x}"
                payload = {
                    "styles": [
                        {"background": bg, "bold": True, "valign": "middle"},
                        {"underline": "double", "font_size": 10.5, "border_bottom": "double", "border_bottom_color": "#1d4ed8"},
                    ],
                    "row_ranges": [[1, 2, 0], [10, 20, 1]],
                    "column_ranges": [[1, 3, 0]],
                }
                wb.db.execute(
                    "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES(?, ?, ?, ?)",
                    (SHEET_STYLES_NAMESPACE, SHEET_STYLES_ID, sid, json.dumps(payload, separators=(",", ":"))),
                )
                cell_style = {
                    "fill": {
                        "type": "gradient",
                        "gradient_type": "linear",
                        "degree": 45,
                        "stops": [{"position": 0.0, "color": "#dbeafe"}, {"position": 1.0, "color": "#93c5fd"}],
                    },
                    "border_diagonal_down": "thin",
                    "border_diagonal_down_color": "#1e40af",
                }
                wb.db.execute(
                    "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 1, ?, 'text', ?)",
                    (sid, f"Styled-{idx + 1}", json.dumps(cell_style, separators=(",", ":"))),
                )
            dh_objects_count = wb.db.execute("SELECT COUNT(*) FROM dh_objects").fetchone()[0]
    finally:
        wb.close()
    _check_sqlite_integrity(path)
    return {
        "sheets": 255,
        "dh_objects_count": dh_objects_count,
        "file_bytes": path.stat().st_size,
    }


def _run_255_sheets_repeat(root: Path, template: Path, repeat_index: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix=f"styles255-{repeat_index}-") as directory:
        path = Path(directory) / "styles255.dhwb"
        shutil.copyfile(template, path)
        svc = _start_service(path.parent / "tmp", f"styles255-{repeat_index}")
        start_load = _loadavg()
        try:
            with svc.measure("open"):
                t0 = time.perf_counter()
                book = svc.client.open(path)
                open_s = time.perf_counter() - t0
            assert len(book.info["sheets"]) == 255
            assert book.info["format_version"] == 11

            with svc.measure("read_sheet_styles"):
                t1 = time.perf_counter()
                ss1 = book.sheet_styles("Sheet1")
                ss255 = book.sheet_styles("Sheet255")
                r1 = book.read("Sheet1", 1, 1, 20, 4)
                r255 = book.read("Sheet255", 1, 1, 20, 4)
                read_ms = (time.perf_counter() - t1) * 1000.0
            assert len(ss1["row_ranges"]) == 2 and len(ss255["row_ranges"]) == 2
            assert "sheet_styles" in r1 and "sheet_styles" in r255
            assert r1["cells"][0]["effective_style"]["bold"] is True
            book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        return {
            "repeat": repeat_index,
            "start_load": start_load,
            "open_s": round(open_s, 4),
            "read_styles_ms": round(read_ms, 2),
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
        }


def _build_max_bounds_styles_fixture(path: Path) -> dict:
    """Create a native v11 workbook at exact single-sheet sheet_styles bounds: 16,384 RLE intervals & 4,096 palette entries."""
    wb = Workbook(str(path), create=True)
    try:
        wb.ensure_v11()
        # 4,096 distinct palette styles (exact MAX_PALETTE_STYLES) and 16,384 non-adjacent row intervals (exact MAX_STYLE_RANGES).
        palette = [
            {"background": f"#{(i >> 8) * 16:02x}{((i >> 4) & 0xF) * 16:02x}{(i & 0xF) * 16:02x}"}
            for i in range(MAX_PALETTE_STYLES)
        ]
        row_ranges = [[i * 2 + 1, i * 2 + 1, i % MAX_PALETTE_STYLES] for i in range(MAX_STYLE_RANGES)]
        col_ranges = [[c * 2 + 1, c * 2 + 1, c % 32] for c in range(256)]
        payload = {"styles": palette, "row_ranges": row_ranges, "column_ranges": col_ranges}
        encoded_payload = json.dumps(payload, separators=(",", ":"))
        assert len(encoded_payload.encode()) <= 512 * 1024, len(encoded_payload.encode())

        with wb.db:
            wb.db.execute("UPDATE dh_meta SET format_version=11")
            s1_id = wb.db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            wb.db.execute(
                "INSERT INTO dh_objects(namespace, id, sheet_id, payload) VALUES(?, ?, ?, ?)",
                (SHEET_STYLES_NAMESPACE, SHEET_STYLES_ID, s1_id, encoded_payload),
            )
            wb.db.execute(
                "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, 1, 1, 'Anchor', 'text', '{\"bold\":true}')",
                (s1_id,),
            )
    finally:
        wb.close()
    _check_sqlite_integrity(path)
    return {
        "palette_styles_count": len(palette),
        "row_ranges_count": len(row_ranges),
        "column_ranges_count": len(col_ranges),
        "payload_bytes": len(encoded_payload.encode()),
        "file_bytes": path.stat().st_size,
    }


def _run_max_bounds_repeat(root: Path, template: Path, repeat_index: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix=f"maxstyles-{repeat_index}-") as directory:
        path = Path(directory) / "maxstyles.dhwb"
        shutil.copyfile(template, path)
        svc = _start_service(path.parent / "tmp", f"maxstyles-{repeat_index}")
        start_load = _loadavg()
        try:
            with svc.measure("open"):
                t0 = time.perf_counter()
                book = svc.client.open(path)
                open_s = time.perf_counter() - t0
            with svc.measure("read_sheet_styles"):
                t1 = time.perf_counter()
                ss = book.sheet_styles("Sheet1")
                read_catalog_ms = (time.perf_counter() - t1) * 1000.0
            assert len(ss["styles"]) == MAX_PALETTE_STYLES
            assert len(ss["row_ranges"]) == MAX_STYLE_RANGES

            with svc.measure("read_viewport_range"):
                t2 = time.perf_counter()
                vp = book.read("Sheet1", 1, 1, 32, 16)
                viewport_ms = (time.perf_counter() - t2) * 1000.0
            assert "sheet_styles" in vp
            assert len(vp["sheet_styles"]["row_ranges"]) == 16
            assert vp["cells"][0]["effective_style"]["bold"] is True
            assert vp["cells"][0]["effective_style"]["background"] == "#000000"

            with svc.measure("sheet_styles_set_undo_and_shift"):
                t3 = time.perf_counter()
                book.set_sheet_styles("column", [[2, 2]], {"background": "#000000"}, sheet="Sheet1")
                assert len(book.sheet_styles("Sheet1")["column_ranges"]) == 256  # coalesced with col 1 (#000000)
                book.apply("undo")
                assert book.sheet_styles("Sheet1")["column_ranges"][0] == [1, 1, 0]
                book.apply("rows_insert", sheet="Sheet1", start=1, count=2)
                shifted = book.sheet_styles("Sheet1")
                assert shifted["row_ranges"][0][0] == 3
                shift_undo_ms = (time.perf_counter() - t3) * 1000.0
            book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        return {
            "repeat": repeat_index,
            "start_load": start_load,
            "open_s": round(open_s, 4),
            "read_catalog_ms": round(read_catalog_ms, 2),
            "viewport_ms": round(viewport_ms, 2),
            "shift_undo_ms": round(shift_undo_ms, 2),
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
        }


def _run_raised_style_table_benchmark(root: Path, style_count: int = MAX_STYLES - 1) -> dict:
    """Measure end-to-end streaming XLSX export & re-import with ``style_count`` distinct cell styles."""
    with tempfile.TemporaryDirectory(dir=root, prefix=f"styles-{style_count}-") as directory:
        dir_path = Path(directory)
        src_path = dir_path / "src.dhwb"
        xlsx_path = dir_path / "out.xlsx"
        re_path = dir_path / "reimported.dhwb"

        # Build a native v11 workbook with ``style_count`` distinct cell styles directly in SQLite.
        t_build = time.perf_counter()
        wb = Workbook(str(src_path), create=True)
        try:
            wb.ensure_v11()
            with wb.db:
                wb.db.execute("UPDATE dh_meta SET format_version=11")
                sid = wb.db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
                cols = 100
                rows_batch = []
                for idx in range(style_count):
                    r = idx // cols + 1
                    c = idx % cols + 1
                    # Unique #rrggbb background per cell -> forces unique fill + unique cellXf.
                    color = f"#{(idx >> 16) & 0xFF:02x}{(idx >> 8) & 0xFF:02x}{idx & 0xFF:02x}"
                    style_json = f'{{"background":"{color}"}}'
                    rows_batch.append((sid, r, c, str(idx), "number", style_json))
                wb.db.executemany(
                    "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, ?, ?, ?, ?, ?)",
                    rows_batch,
                )
        finally:
            wb.close()
        build_s = time.perf_counter() - t_build

        # Streaming XLSX export + streaming XLSX re-import through real HTTP LocalService.
        svc = _start_service(dir_path / "tmp", f"style-table-{style_count}")
        start_load = _loadavg()
        try:
            with svc.measure("open_source"):
                book = svc.client.open(src_path)
            with svc.measure("export_xlsx_streaming"):
                t_exp = time.perf_counter()
                book.export_spreadsheet_file(xlsx_path, format="xlsx")
                export_s = time.perf_counter() - t_exp
            book.close()

            # Inspect xl/styles.xml cellXfs count independently.
            with zipfile.ZipFile(xlsx_path) as zf:
                styles_root = ET.fromstring(zf.read("xl/styles.xml"))
            xfs_el = styles_root.find(f"{{{XLSX_NS}}}cellXfs")
            assert xfs_el is not None
            cell_xfs_count = int(xfs_el.attrib.get("count", str(len(list(xfs_el)))))
            # Default style (index 0) + distinct cell styles (up to MAX_STYLES - 1 or MAX_STYLES).
            assert cell_xfs_count >= min(style_count, MAX_STYLES), f"Expected >={style_count} cellXfs, got {cell_xfs_count}"

            with svc.measure("import_xlsx_streaming"):
                t_imp = time.perf_counter()
                job = uuid.uuid4().hex
                prep = svc.client.prepare_spreadsheet_file(xlsx_path, mode="formulas", local=True, job_id=job)
                re_book = svc.client.open(re_path, create=True)
                try:
                    re_book.import_staged(prep, target="replace_empty")
                    re_book.refresh()
                    import_s = time.perf_counter() - t_imp
                    # Spot-check first and last cells preserved their distinct colors cleanly.
                    c_first = re_book.read("Sheet1", 1, 1, 1, 1)["cells"][0]
                    last_r = (style_count - 1) // 100 + 1
                    last_c = (style_count - 1) % 100 + 1
                    c_last = re_book.read("Sheet1", last_r, last_c, last_r, last_c)["cells"][0]
                    assert c_first["style"]["background"] == "#000000", c_first
                    expected_last = f"#{((style_count - 1) >> 16) & 0xFF:02x}{((style_count - 1) >> 8) & 0xFF:02x}{(style_count - 1) & 0xFF:02x}"
                    assert c_last["style"]["background"] == expected_last, (c_last, expected_last)
                finally:
                    re_book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        _check_sqlite_integrity(re_path)
        total_s = export_s + import_s
        return {
            "style_count_requested": style_count,
            "max_styles_limit": MAX_STYLES,
            "cell_xfs_written": cell_xfs_count,
            "xlsx_bytes": xlsx_path.stat().st_size,
            "start_load": start_load,
            "build_s": round(build_s, 3),
            "export_s": round(export_s, 3),
            "import_s": round(import_s, 3),
            "total_s": round(total_s, 3),
            "budget_seconds": STYLE_TABLE_BUDGET_SECONDS,
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
            "memory_target_mib": SERVICE_MEMORY_TARGET // (1024 * 1024),
            "passed": total_s <= STYLE_TABLE_BUDGET_SECONDS and (peak_rss is None or peak_rss <= SERVICE_MEMORY_TARGET),
        }


def _run_direct_sqlite_check(root: Path) -> dict:
    """Verify direct SQLite writes to v11 cells.style & dh_objects(sheet_styles) remain coherent."""
    with tempfile.TemporaryDirectory(dir=root, prefix="direct-styles-") as directory:
        path = Path(directory) / "direct.dhwb"
        svc = _start_service(path.parent / "tmp", "direct-styles")
        try:
            book = svc.client.open(path, create=True)
            book.apply("edit", sheet="Sheet1", cells=[
                {"row": 1, "col": 1, "source": "00123", "kind": "text"},
                {"row": 2, "col": 1, "source": "42", "kind": "number"},
            ])
            book.set_sheet_styles("row", [[1, 1]], {"bold": True, "background": "#eef2ff"}, sheet="Sheet1")
            book.close()

            # Direct SQLite update outside DataHorizon (permitted direct path).
            with closing(sqlite3.connect(path)) as db, db:
                sid = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
                ext_payload = {
                    "styles": [{"background": "#fef3c7", "underline": "double", "font_size": 11.5}],
                    "row_ranges": [[1, 3, 0]],
                    "column_ranges": [],
                }
                db.execute(
                    "UPDATE dh_objects SET payload=? WHERE namespace=? AND id=? AND sheet_id=?",
                    (json.dumps(ext_payload, separators=(",", ":")), SHEET_STYLES_NAMESPACE, SHEET_STYLES_ID, sid),
                )
                db.execute(
                    "UPDATE cells SET style=? WHERE sheet_id=? AND row=2 AND col=1",
                    (json.dumps({"rotation": 30, "border_diagonal_down": "thin"}, separators=(",", ":")), sid),
                )

            reopened = svc.client.open(path)
            try:
                ss = reopened.sheet_styles("Sheet1")
                assert ss["row_ranges"] == [[1, 3, 0]]
                rng = reopened.read("Sheet1", 1, 1, 3, 1)
                by_row = {c["row"]: c for c in rng["cells"]}
                assert by_row[1]["effective_style"]["background"] == "#fef3c7"
                assert by_row[1]["effective_style"]["underline"] == "double"
                assert by_row[2]["effective_style"]["rotation"] == 30
                assert by_row[2]["effective_style"]["background"] == "#fef3c7"
            finally:
                reopened.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        _check_sqlite_integrity(path)
        return {
            "passed": True,
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
        }


def _run_sigkill_crash_check(root: Path) -> dict:
    """Kill the service mid-session with SIGKILL after committing v11 styles & verify crash recovery."""
    with tempfile.TemporaryDirectory(dir=root, prefix="sigkill-styles-") as directory:
        path = Path(directory) / "crash.dhwb"
        svc1 = _start_service(path.parent / "tmp1", "sigkill-victim")
        reaped_victim_rss: int | None = None
        try:
            book = svc1.client.open(path, create=True)
            book.apply("edit", sheet="Sheet1", cells=[
                {
                    "row": 1, "col": 1, "source": "CrashProof", "kind": "text",
                    "style": {
                        "font_size": 12.5,
                        "underline": "double",
                        "strike": True,
                        "border_diagonal_down": "double",
                        "border_diagonal_down_color": "#cc0000",
                        "fill": {
                            "type": "pattern", "pattern": "light_grid",
                            "fg_color": "#1d4ed8", "bg_color": "#eff6ff",
                        },
                    },
                },
            ])
            book.set_sheet_styles("column", [[1, 2]], {"valign": "top", "indent": 2}, sheet="Sheet1")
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
            assert book2.info["format_version"] == 11
            ss = book2.sheet_styles("Sheet1")
            assert ss["column_ranges"] == [[1, 2, 0]]
            cell = book2.read("Sheet1", 1, 1, 1, 1)["cells"][0]
            assert cell["style"]["font_size"] == 12.5
            assert cell["style"]["underline"] == "double"
            assert cell["style"]["border_diagonal_down"] == "double"
            assert cell["effective_style"]["indent"] == 2
            assert cell["effective_style"]["valign"] == "top"
            book2.close()
        finally:
            recovery_rss = _effective_peak_bytes(svc2.stop(), svc2)

        return {
            "passed": True,
            "reopen_s": round(reopen_s, 4),
            "victim_peak_rss_bytes": victim_rss,
            "victim_peak_rss_mib": _mib(victim_rss),
            "recovery_peak_rss_bytes": recovery_rss,
            "recovery_peak_rss_mib": _mib(recovery_rss),
        }


def _verify_xlsx_styles_xml(xlsx_path: Path) -> dict:
    with zipfile.ZipFile(xlsx_path) as zf:
        styles_xml = ET.fromstring(zf.read("xl/styles.xml"))
        sheet_xml = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    fonts = styles_xml.findall(f".//{{{XLSX_NS}}}fonts/{{{XLSX_NS}}}font")
    fills = styles_xml.findall(f".//{{{XLSX_NS}}}fills/{{{XLSX_NS}}}fill")
    borders = styles_xml.findall(f".//{{{XLSX_NS}}}borders/{{{XLSX_NS}}}border")
    assert any(f.find(f"{{{XLSX_NS}}}strike") is not None for f in fonts)
    assert any(f.find(f"{{{XLSX_NS}}}u") is not None for f in fonts)
    assert any(f.find(f"{{{XLSX_NS}}}gradientFill") is not None for f in fills)
    assert any(
        (pf := f.find(f"{{{XLSX_NS}}}patternFill")) is not None
        and pf.attrib.get("patternType") not in (None, "none", "solid", "gray125")
        for f in fills
    )
    assert any(b.attrib.get("diagonalDown") == "1" for b in borders)
    assert any(b.attrib.get("diagonalUp") == "1" for b in borders)
    cols = sheet_xml.findall(f".//{{{XLSX_NS}}}cols/{{{XLSX_NS}}}col")
    assert any("style" in c.attrib for c in cols), "Expected <col style=...> in XLSX"
    rows = sheet_xml.findall(f".//{{{XLSX_NS}}}sheetData/{{{XLSX_NS}}}row")
    assert any(r.attrib.get("customFormat") == "1" and "s" in r.attrib for r in rows), "Expected <row s=... customFormat=1>"
    return {
        "xml_verified": True,
        "fonts": len(fonts),
        "fills": len(fills),
        "borders": len(borders),
    }


def _verify_ods_styles_xml(ods_path: Path) -> dict:
    with zipfile.ZipFile(ods_path) as zf:
        styles_xml = ET.fromstring(zf.read("styles.xml"))
        content_xml = ET.fromstring(zf.read("content.xml"))
    gradients = styles_xml.findall(f".//{{{ODS_DRAW_NS}}}gradient")
    assert len(gradients) >= 1, "Expected <draw:gradient> in ODS styles.xml <office:styles>"
    assert all(g.attrib.get(f"{{{ODS_DRAW_NS}}}angle", "").endswith("deg") for g in gradients)
    cell_props = content_xml.findall(f".//{{{ODS_STYLE_NS}}}table-cell-properties")
    assert any(f"{{{ODS_STYLE_NS}}}diagonal-tl-br" in cp.attrib for cp in cell_props)
    assert any(f"{{{ODS_STYLE_NS}}}rotation-angle" in cp.attrib for cp in cell_props)
    cols = content_xml.findall(f".//{{{ODS_TABLE_NS}}}table-column")
    assert any(f"{{{ODS_TABLE_NS}}}default-cell-style-name" in c.attrib for c in cols)
    return {"xml_verified": True, "gradients": len(gradients)}


def _run_roundtrip_check(root: Path) -> dict:
    """Verify full v11 styles XLSX & ODS bounded + streaming round-trip and XML structure."""
    with tempfile.TemporaryDirectory(dir=root, prefix="rt-styles-") as directory:
        dir_path = Path(directory)
        src_path = dir_path / "src.dhwb"
        svc = _start_service(dir_path / "tmp", "rt-styles")
        try:
            book = svc.client.open(src_path, create=True)
            book.apply("edit", sheet="Sheet1", cells=[
                {
                    "row": 1, "col": 1, "source": "Header", "kind": "text",
                    "style": {
                        "bold": True, "font_size": 13.5, "underline": "double", "strike": True,
                        "vert_align": "superscript", "valign": "middle", "align": "center_across",
                        "fill": {
                            "type": "gradient", "gradient_type": "linear", "degree": 90,
                            "stops": [{"position": 0.0, "color": "#1e3a8a"}, {"position": 1.0, "color": "#3b82f6"}],
                        },
                        "text_color": "#ffffff",
                    },
                },
                {
                    "row": 2, "col": 1, "source": "Pattern", "kind": "text",
                    "style": {
                        "fill": {"type": "pattern", "pattern": "light_grid", "fg_color": "#2563eb", "bg_color": "#eff6ff"},
                        "border_left": "slant_dash_dot", "border_left_color": "#dc2626",
                        "border_right": "double", "border_right_color": "#16a34a",
                        "border_diagonal_down": "thin", "border_diagonal_down_color": "#7c3aed",
                    },
                },
                {
                    "row": 2, "col": 2, "source": "DiagUp", "kind": "text",
                    "style": {
                        "border_diagonal_up": "dashed", "border_diagonal_up_color": "#ea580c",
                    },
                },
                {
                    "row": 3, "col": 1, "source": "Rotated", "kind": "text",
                    "style": {"rotation": 45, "indent": 2, "shrink_to_fit": True, "valign": "top"},
                },
                {
                    "row": 4, "col": 1, "source": "STACK", "kind": "text",
                    "style": {"vertical_text": True, "align": "center"},
                },
            ])
            book.set_sheet_styles("row", [[6, 8]], {"background": "#f1f5f9", "italic": True}, sheet="Sheet1")
            book.set_sheet_styles("column", [[3, 4]], {"align": "right", "font_size": 9.5}, sheet="Sheet1")

            formats = {}
            for fmt in ("xlsx", "ods"):
                out_file = dir_path / f"export.{fmt}"
                book.export_spreadsheet_file(out_file, format=fmt)
                xml_info = _verify_xlsx_styles_xml(out_file) if fmt == "xlsx" else _verify_ods_styles_xml(out_file)

                # Streaming re-import
                job = uuid.uuid4().hex
                prep = svc.client.prepare_spreadsheet_file(out_file, mode="formulas", local=True, job_id=job)
                re_path = dir_path / f"re_{fmt}.dhwb"
                re_book = svc.client.open(re_path, create=True)
                try:
                    re_book.import_staged(prep, target="replace_empty")
                    re_book.refresh()
                    by_pos = {(c["row"], c["col"]): c for c in re_book.read("Sheet1", 1, 1, 6, 4)["cells"]}
                    assert by_pos[(1, 1)]["style"]["font_size"] == 13.5
                    assert by_pos[(1, 1)]["style"]["underline"] == "double"
                    assert by_pos[(1, 1)]["style"]["strike"] is True
                    assert by_pos[(1, 1)]["style"]["vert_align"] == "superscript"
                    assert by_pos[(1, 1)]["style"]["fill"]["type"] == "gradient"
                    assert by_pos[(2, 1)]["style"]["border_diagonal_down"] == "thin"
                    assert by_pos[(2, 2)]["style"]["border_diagonal_up"] == "dashed"
                    assert by_pos[(3, 1)]["style"]["rotation"] == 45
                    assert by_pos[(3, 1)]["style"]["indent"] == 2
                    assert by_pos[(3, 1)]["style"]["shrink_to_fit"] is True
                    if fmt == "xlsx":
                        assert by_pos[(1, 1)]["style"]["align"] == "center_across"
                        assert by_pos[(2, 1)]["style"]["fill"]["pattern"] == "light_grid"
                        assert by_pos[(2, 1)]["style"]["border_left"] == "slant_dash_dot"
                        assert by_pos[(4, 1)]["style"]["vertical_text"] is True
                        assert len(prep.get("report_entries", [])) == 0, prep.get("report_entries")
                    ss = re_book.sheet_styles("Sheet1")
                    assert len(ss["column_ranges"]) >= 1
                    if fmt == "xlsx":
                        assert len(ss["row_ranges"]) >= 1
                finally:
                    re_book.close()

                formats[fmt] = {
                    **xml_info,
                    "streaming_roundtrip_passed": True,
                    "report_entry_count": len(prep.get("report_entries", [])),
                }
            book.close()
        finally:
            peak_rss = _effective_peak_bytes(svc.stop(), svc)

        return {
            "passed": True,
            "formats": formats,
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": _mib(peak_rss),
        }


def run_qualification(repeats: int = 3, style_table_count: int = MAX_STYLES - 1) -> dict:
    with tempfile.TemporaryDirectory(prefix="dh-qualify-styles-") as tmp:
        root = Path(tmp)
        f255 = root / "template-255.dhwb"
        f255_info = _build_255_sheet_styles_fixture(f255)
        r255 = [_run_255_sheets_repeat(root, f255, i + 1) for i in range(repeats)]

        fmax = root / "template-max.dhwb"
        fmax_info = _build_max_bounds_styles_fixture(fmax)
        rmax = [_run_max_bounds_repeat(root, fmax, i + 1) for i in range(repeats)]

        table_bench = _run_raised_style_table_benchmark(root, style_count=style_table_count)
        direct = _run_direct_sqlite_check(root)
        sigkill = _run_sigkill_crash_check(root)
        roundtrip = _run_roundtrip_check(root)

    def _med(items, key):
        vals = [x[key] for x in items if x.get(key) is not None]
        return round(statistics.median(vals), 4) if vals else None

    def _max(items, key):
        vals = [x[key] for x in items if x.get(key) is not None]
        return max(vals) if vals else None

    s255_open_med = _med(r255, "open_s")
    s255_rss_max = _max(r255, "service_lifetime_peak_rss_bytes")
    smax_open_med = _med(rmax, "open_s")
    smax_rss_max = _max(rmax, "service_lifetime_peak_rss_bytes")

    all_passed = (
        s255_open_med is not None and s255_open_med <= OPENING_BUDGET_SECONDS
        and (s255_rss_max is None or s255_rss_max <= SERVICE_MEMORY_TARGET)
        and smax_open_med is not None and smax_open_med <= OPENING_BUDGET_SECONDS
        and (smax_rss_max is None or smax_rss_max <= SERVICE_MEMORY_TARGET)
        and table_bench["passed"]
        and direct["passed"]
        and sigkill["passed"]
        and roundtrip["passed"]
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "increment": "excel-fidelity-increment-3-wider-cell-styles",
        "format_version": 11,
        "environment": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
        },
        "budgets": {
            "opening_budget_seconds": OPENING_BUDGET_SECONDS,
            "service_memory_target_mib": SERVICE_MEMORY_TARGET // (1024 * 1024),
            "style_table_budget_seconds": STYLE_TABLE_BUDGET_SECONDS,
        },
        "scenarios": {
            "sheets_255": {
                "fixture": f255_info,
                "repeats": r255,
                "median_open_s": s255_open_med,
                "max_peak_rss_mib": _mib(s255_rss_max),
                "passed": s255_open_med <= OPENING_BUDGET_SECONDS and (s255_rss_max is None or s255_rss_max <= SERVICE_MEMORY_TARGET),
            },
            "max_bounds_single_sheet": {
                "fixture": fmax_info,
                "repeats": rmax,
                "median_open_s": smax_open_med,
                "median_viewport_ms": _med(rmax, "viewport_ms"),
                "median_shift_undo_ms": _med(rmax, "shift_undo_ms"),
                "max_peak_rss_mib": _mib(smax_rss_max),
                "passed": smax_open_med <= OPENING_BUDGET_SECONDS and (smax_rss_max is None or smax_rss_max <= SERVICE_MEMORY_TARGET),
            },
            "raised_style_table_benchmark": table_bench,
            "direct_sqlite_coherence": direct,
            "sigkill_crash_safety": sigkill,
            "xlsx_ods_roundtrip_and_xml": roundtrip,
        },
        "passed": all_passed,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Qualify Excel Fidelity Increment 3 (Wider Cell Styles)")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--style-table-count", type=int, default=MAX_STYLES - 1)
    parser.add_argument("--write-evidence", type=Path, default=None)
    args = parser.parse_args(argv)
    report = run_qualification(repeats=args.repeats, style_table_count=args.style_table_count)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.write_evidence:
        args.write_evidence.parent.mkdir(parents=True, exist_ok=True)
        args.write_evidence.write_text(text + "\n", encoding="utf-8")
        print(f"Wrote qualification evidence to {args.write_evidence}")
    else:
        print(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
