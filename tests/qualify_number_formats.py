# SPDX-License-Identifier: GPL-3.0-only
"""Excel Fidelity Increment 4 (Number-Format Engine, Native Format v12) qualification driver.

Measures real HTTP LocalService processes (MeasuredService on macOS/Linux) across:
- 255-sheet custom number-format workbook open & RSS (<= 5.0 s, <= 256 MiB)
- Single-sheet max bounds (16,384 RLE row intervals + 4,096 distinct custom-format palette styles + 256 col intervals)
- 64,000 distinct custom number-format cellXfs XLSX streaming export & re-import (<= 300 s, <= 256 MiB)
- Direct SQLite coherence, SIGKILL crash safety, and XLSX/ODS streaming round-trip + XML verification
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
ODS_NUMBER_NS = "urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0"
ODS_STYLE_NS = "urn:oasis:names:tc:opendocument:xmlns:style:1.0"
ODS_FO_NS = "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
FORMAT_TABLE_BUDGET_SECONDS = 300.0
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


def _check_sqlite_integrity(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",), f"integrity_check failed for {path}"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None, f"foreign_key_check failed for {path}"


def _build_255_sheet_custom_formats(path: Path) -> dict:
    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v12()
            first_id = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            sheet_ids = [first_id]
            for pos in range(1, 255):
                sid = str(uuid.uuid4())
                wb.db.execute("INSERT INTO sheets VALUES(?,?,?)", (sid, f"Fmt{pos + 1}", pos))
                sheet_ids.append(sid)
            for idx, sid in enumerate(sheet_ids):
                code = f'#,##0.00;[Red](#,##0.00);"S{idx + 1}"'
                payload = {
                    "styles": [{"format": "custom", "number_format": code}],
                    "row_ranges": [[1, 10, 0]],
                    "column_ranges": [[1, 3, 0]],
                }
                wb.db.execute(
                    "INSERT INTO dh_objects VALUES(?,?,?,?)",
                    (SHEET_STYLES_NAMESPACE, SHEET_STYLES_ID, sid, json.dumps(payload, separators=(",", ":"))),
                )
                wb.db.execute(
                    "INSERT INTO cells VALUES(?,?,?,?,?,?)",
                    (sid, 1, 1, str(-(idx + 1.25)), "number", json.dumps({"format": "custom", "number_format": code})),
                )
                # Unstyled cell at (2, 1) must inherit sheet_styles default custom format!
                wb.db.execute(
                    "INSERT INTO cells VALUES(?,?,?,?,?,?)",
                    (sid, 2, 1, str(-(idx + 2.5)), "number", "{}"),
                )
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    return {"sheets": 255, "file_bytes": path.stat().st_size}


def _assert_rss_budget(peak_bytes: int | None, label: str) -> None:
    if _SUPPORTS_RSS:
        assert peak_bytes is not None and peak_bytes > 0, f"{label}: failed to measure service RSS"
    if peak_bytes:
        assert peak_bytes <= SERVICE_MEMORY_TARGET, f"{label} RSS {_mib(peak_bytes)} MiB > 256 MiB"


def qualify_255_sheets(work: Path, repeats: int = 3) -> dict:
    wb_path = work / "nf-255.dhwb"
    built = _build_255_sheet_custom_formats(wb_path)
    open_times: list[float] = []
    peak_bytes = 0
    for r in range(repeats):
        svc = _start_service(work / f"svc-255-{r}", "nf-255")
        try:
            with svc.measure("open") as p:
                book = svc.client.open(wb_path)
            open_times.append(p["seconds"])
            assert book.info["format_version"] == 12
            view = book.read("Fmt255", 1, 1, 2, 1)
            by_row = {c["row"]: c for c in view["cells"]}
            assert by_row[1]["display"] == "(255.25)"
            assert by_row[1]["effective_style"]["text_color"] == "#ff0000"
            assert by_row[2]["display"] == "(256.50)"
            assert by_row[2]["effective_style"]["text_color"] == "#ff0000"
            book.close()
        finally:
            peak = _effective_peak_bytes(svc.stop(), svc)
            if peak:
                peak_bytes = max(peak_bytes, peak)
    med = round(statistics.median(open_times), 4)
    assert med <= OPENING_BUDGET_SECONDS, f"255-sheet median open {med}s > {OPENING_BUDGET_SECONDS}s"
    _assert_rss_budget(peak_bytes, "255-sheet")
    return {
        "sheets": built["sheets"],
        "file_bytes": built["file_bytes"],
        "open_median_s": med,
        "open_max_s": round(max(open_times), 4),
        "peak_rss_mib": _mib(peak_bytes) if peak_bytes else None,
        "passed": True,
    }


def _build_max_bounds_single_sheet(path: Path) -> dict:
    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v12()
            sid = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            palette = [
                {"format": "custom", "number_format": '#,##0.00;[Red]-#,##0.00;"0"'}
                if i == 0
                else {"format": "custom", "number_format": f'0.0;"f{i}"'}
                for i in range(MAX_PALETTE_STYLES)
            ]
            row_ranges = [[r * 2 + 1, r * 2 + 1, r % MAX_PALETTE_STYLES] for r in range(MAX_STYLE_RANGES)]
            col_ranges = [[c * 2 + 1, c * 2 + 1, c % 32] for c in range(256)]
            payload = {"styles": palette, "row_ranges": row_ranges, "column_ranges": col_ranges}
            encoded = json.dumps(payload, separators=(",", ":"))
            assert len(encoded.encode("utf-8")) <= 512 * 1024, len(encoded.encode("utf-8"))
            wb.db.execute(
                "INSERT INTO dh_objects VALUES(?,?,?,?)",
                (SHEET_STYLES_NAMESPACE, SHEET_STYLES_ID, sid, encoded),
            )
            wb.db.executemany(
                "INSERT INTO cells VALUES(?,?,?,?,?,?)",
                [(sid, r, 1, str(-r * 1.5), "number", "{}") for r in range(1, 65)],
            )
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    return {"file_bytes": path.stat().st_size}


def qualify_max_bounds_single_sheet(work: Path, repeats: int = 3) -> dict:
    wb_path = work / "nf-max-bounds.dhwb"
    built = _build_max_bounds_single_sheet(wb_path)
    open_times: list[float] = []
    vp_times: list[float] = []
    peak_bytes = 0
    for r in range(repeats):
        svc = _start_service(work / f"svc-max-{r}", "nf-max")
        try:
            with svc.measure("open") as p_open:
                book = svc.client.open(wb_path)
            open_times.append(p_open["seconds"])
            with svc.measure("viewport"):
                t_vp = time.perf_counter()
                view = book.read("Sheet1", 1, 1, 32, 16)
                vp_times.append(time.perf_counter() - t_vp)
            assert len(view["cells"]) == 32
            assert view["cells"][0]["display"] == "-1.50"
            assert view["cells"][0]["effective_style"]["text_color"] == "#ff0000"
            book.close()
        finally:
            peak = _effective_peak_bytes(svc.stop(), svc)
            if peak:
                peak_bytes = max(peak_bytes, peak)
    med_open = round(statistics.median(open_times), 4)
    med_vp_ms = round(statistics.median(vp_times) * 1000.0, 2)
    assert med_open <= OPENING_BUDGET_SECONDS
    _assert_rss_budget(peak_bytes, "max-bounds")
    return {
        "row_intervals": MAX_STYLE_RANGES,
        "palette_styles": MAX_PALETTE_STYLES,
        "col_intervals": 256,
        "file_bytes": built["file_bytes"],
        "open_median_s": med_open,
        "viewport_median_ms": med_vp_ms,
        "peak_rss_mib": _mib(peak_bytes) if peak_bytes else None,
        "passed": True,
    }


def qualify_64k_custom_formats(work: Path, style_count: int = MAX_STYLES - 1) -> dict:
    wb_path = work / f"nf-{style_count}.dhwb"
    xlsx_path = work / f"nf-{style_count}.xlsx"
    with closing(Workbook(wb_path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v12()
            sid = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            rows = [
                (
                    sid,
                    i + 1,
                    1,
                    str(-(i + 0.5)),
                    "number",
                    json.dumps({"format": "custom", "number_format": f'#,##0.00;[Red]-#,##0.00;"F{i}"'}),
                )
                for i in range(style_count)
            ]
            wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", rows)
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise

    svc = _start_service(work / "svc-64k", "nf-64k")
    try:
        book = svc.client.open(wb_path)
        with svc.measure("export_xlsx") as p_exp:
            book.export_spreadsheet_file(xlsx_path, overwrite=True)
        book.close()

        with zipfile.ZipFile(xlsx_path) as z:
            styles_root = ET.fromstring(z.read("xl/styles.xml"))
        xfs_count = len(styles_root.findall(f"{{{XLSX_NS}}}cellXfs/{{{XLSX_NS}}}xf"))
        numfmts_count = len(styles_root.findall(f"{{{XLSX_NS}}}numFmts/{{{XLSX_NS}}}numFmt"))
        assert xfs_count == style_count + 1, f"Expected {style_count + 1} cellXfs, got {xfs_count}"
        assert numfmts_count == style_count, f"Expected {style_count} numFmts, got {numfmts_count}"

        re_path = work / f"nf-{style_count}-reimported.dhwb"
        with svc.measure("reimport_xlsx") as p_imp:
            summary = svc.client.prepare_spreadsheet_file(xlsx_path, mode="formulas", local=True)
            assert summary["stored_cells"] == style_count
            assert summary["report_entries"] == [], f"Unexpected report entries: {summary['report_entries'][:5]}"
            re_book = svc.client.open(re_path, create=True)
            try:
                re_book.import_staged(summary, target="replace_empty")
                re_book.refresh()
                assert re_book.info["format_version"] == 12
                c_first = re_book.read("Sheet1", 1, 1, 1, 1)["cells"][0]
                c_last = re_book.read("Sheet1", style_count, 1, style_count, 1)["cells"][0]
                assert c_first["style"]["number_format"] == '#,##0.00;[Red]-#,##0.00;"F0"', c_first
                assert c_first["display"] == "-0.50", c_first
                assert c_first["effective_style"]["text_color"] == "#ff0000", c_first
                assert c_last["style"]["number_format"] == f'#,##0.00;[Red]-#,##0.00;"F{style_count - 1}"', c_last
                assert c_last["effective_style"]["text_color"] == "#ff0000", c_last
            finally:
                re_book.close()
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)

    _check_sqlite_integrity(re_path)
    total_s = round(p_exp["seconds"] + p_imp["seconds"], 3)
    assert total_s <= FORMAT_TABLE_BUDGET_SECONDS, f"64k custom formats total {total_s}s > {FORMAT_TABLE_BUDGET_SECONDS}s"
    _assert_rss_budget(peak, "64k custom formats")
    return {
        "distinct_custom_formats": style_count,
        "cell_xfs": xfs_count,
        "num_fmts": numfmts_count,
        "export_s": p_exp["seconds"],
        "reimport_s": p_imp["seconds"],
        "total_s": total_s,
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


def qualify_direct_sqlite_and_sigkill(work: Path) -> dict:
    # 1. Direct SQLite edit coherence on v12 workbook
    wb_path = work / "nf-direct.dhwb"
    svc = _start_service(work / "svc-direct", "nf-direct")
    try:
        book = svc.client.open(wb_path, create=True)
        book.apply(
            "edit",
            "Sheet1",
            cells=[
                {
                    "row": 1,
                    "col": 1,
                    "source": "-100",
                    "style": {"format": "custom", "number_format": "$#,##0.00;[Red]($#,##0.00)"},
                }
            ],
        )
        assert book.refresh()["format_version"] == 12
        book.close()
    finally:
        direct_peak = _effective_peak_bytes(svc.stop(), svc)

    # External SQLite edit changes cell value from -100 to 250 without touching style.
    with closing(sqlite3.connect(wb_path)) as db:
        sid = db.execute("SELECT id FROM sheets LIMIT 1").fetchone()[0]
        db.execute("UPDATE cells SET source='250' WHERE sheet_id=? AND row=1 AND col=1", (sid,))
        db.commit()
    _check_sqlite_integrity(wb_path)

    svc2 = _start_service(work / "svc-direct-reopen", "nf-direct-reopen")
    try:
        book2 = svc2.client.open(wb_path)
        cell = book2.read("Sheet1", 1, 1, 1, 1)["cells"][0]
        assert cell["display"] == "$250.00"
        assert "effective_style" not in cell  # positive value -> no red section color!
        book2.close()
    finally:
        direct_reopen_peak = _effective_peak_bytes(svc2.stop(), svc2)
    _assert_rss_budget(direct_peak, "direct-sqlite")
    _assert_rss_budget(direct_reopen_peak, "direct-sqlite-reopen")

    # 2. SIGKILL crash safety on v12 workbook
    crash_path = work / "nf-crash.dhwb"
    victim = _start_service(work / "svc-victim", "nf-victim")
    reaped_victim_rss: int | None = None
    try:
        book = victim.client.open(crash_path, create=True)
        book.apply(
            "edit",
            "Sheet1",
            cells=[
                {
                    "row": 1,
                    "col": 1,
                    "source": "-42.5",
                    "style": {"format": "custom", "number_format": "#,##0.00;[Red]-#,##0.00"},
                }
            ],
        )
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
    rec = _start_service(work / "svc-recover", "nf-recover")
    try:
        with rec.measure("reopen") as p_rec:
            book = rec.client.open(crash_path)
        assert book.info["format_version"] == 12
        cell = book.read("Sheet1", 1, 1, 1, 1)["cells"][0]
        assert cell["display"] == "-42.50"
        assert cell["effective_style"]["text_color"] == "#ff0000"
        book.close()
    finally:
        rec_peak = _effective_peak_bytes(rec.stop(), rec)
    _assert_rss_budget(rec_peak, "sigkill-recovery")

    return {
        "direct_sqlite_passed": True,
        "direct_peak_rss_mib": _mib(direct_peak) if direct_peak else None,
        "sigkill_reopen_s": p_rec["seconds"],
        "sigkill_victim_rss_mib": _mib(victim_peak) if victim_peak else None,
        "sigkill_recovery_rss_mib": _mib(rec_peak) if rec_peak else None,
        "passed": True,
    }


def qualify_xlsx_ods_roundtrip_and_xml(work: Path) -> dict:
    wb_path = work / "nf-rt.dhwb"
    xlsx_out = work / "nf-rt.xlsx"
    ods_out = work / "nf-rt.ods"
    svc = _start_service(work / "svc-rt", "nf-rt")
    try:
        book = svc.client.open(wb_path, create=True)
        book.apply(
            "edit",
            "Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "-1234.5", "style": {"format": "custom", "number_format": "#,##0.00;[Red]-#,##0.00;0.00"}},
                {"row": 2, "col": 1, "source": "1.5", "style": {"format": "custom", "number_format": "# ?/?"}},
                {"row": 3, "col": 1, "source": "0.00125", "style": {"format": "custom", "number_format": "0.00E+00"}},
                {"row": 4, "col": 1, "source": "2024-03-15", "kind": "date", "style": {"format": "custom", "number_format": "d-mmm-yy"}},
                {"row": 5, "col": 1, "source": "1.5", "style": {"format": "custom", "number_format": "[h]:mm:ss"}},
                {"row": 6, "col": 1, "source": "00123", "kind": "text", "style": {"format": "custom", "number_format": '"ID-"@'}},
            ],
        )
        exp_xlsx = book.export_spreadsheet_file(xlsx_out, overwrite=True)
        exp_ods = book.export_spreadsheet_file(ods_out, overwrite=True)
        assert exp_xlsx.get("report_entries", []) == [], exp_xlsx
        assert exp_ods.get("report_entries", []) == [], exp_ods
        book.close()

        # Verify independent XML for both XLSX and ODS
        with zipfile.ZipFile(xlsx_out) as zx:
            sx = ET.fromstring(zx.read("xl/styles.xml"))
        xf_ids = {el.get("numFmtId") for el in sx.findall(f"{{{XLSX_NS}}}cellXfs/{{{XLSX_NS}}}xf")}
        numfmt_ids = {el.get("numFmtId") for el in sx.findall(f"{{{XLSX_NS}}}numFmts/{{{XLSX_NS}}}numFmt")}
        # Built-ins 11 (0.00E+00), 12 (# ?/?), 15 (d-mmm-yy), 46 ([h]:mm:ss) used directly without redundant <numFmt>!
        assert {"11", "12", "15", "46"} <= xf_ids, f"Missing built-in numFmtIds: {xf_ids}"
        assert {"11", "12", "15", "46"}.isdisjoint(numfmt_ids), f"Redundant built-in <numFmt>: {numfmt_ids}"
        assert all(int(nid) >= 164 for nid in numfmt_ids), f"Non-custom numFmtId in <numFmts>: {numfmt_ids}"

        with zipfile.ZipFile(ods_out) as zo:
            co = ET.fromstring(zo.read("content.xml"))
        ods_data_styles = [
            el.tag.rsplit("}", 1)[-1]
            for el in co.iter()
            if el.tag.startswith(f"{{{ODS_NUMBER_NS}}}") and el.tag.endswith("-style")
        ]
        assert "number-style" in ods_data_styles and "date-style" in ods_data_styles and "time-style" in ods_data_styles
        assert any(el.tag == f"{{{ODS_STYLE_NS}}}map" for el in co.iter()), "Missing <style:map> in ODS export"
        assert any(el.get(f"{{{ODS_FO_NS}}}color", "").lower() == "#ff0000" for el in co.iter()), "Missing red fo:color in ODS export"

        expected_cells = {
            1: ("#,##0.00;[Red]-#,##0.00;0.00", "-1,234.50", "#ff0000"),
            2: ("# ?/?", "1 1/2", None),
            3: ("0.00E+00", "1.25E-03", None),
            4: ("d-mmm-yy", "15-Mar-24", None),
            5: ("[h]:mm:ss", "36:00:00", None),
            6: ('"ID-"@', "ID-00123", None),
        }

        def _apply_and_verify_6(summary_obj, target_name: str):
            dst = work / target_name
            re_b = svc.client.open(dst, create=True)
            try:
                re_b.import_staged(summary_obj, target="replace_empty")
                re_b.refresh()
                assert re_b.info["format_version"] == 12
                rows = {c["row"]: c for c in re_b.read("Sheet1", 1, 1, 6, 1)["cells"]}
                assert len(rows) == 6
                for rnum, (exp_code, exp_disp, exp_col) in expected_cells.items():
                    c = rows[rnum]
                    assert c["style"]["number_format"] == exp_code, (target_name, rnum, c)
                    assert c["display"] == exp_disp, (target_name, rnum, c)
                    got_col = c.get("effective_style", {}).get("text_color")
                    assert got_col == exp_col, (target_name, rnum, got_col, exp_col)
            finally:
                re_b.close()
            _check_sqlite_integrity(dst)

        # Streaming XLSX re-import of our own export has 0 report entries and preserves all 6 cells!
        sum_xlsx_native = svc.client.prepare_spreadsheet_file(xlsx_out, mode="formulas", local=True, date_mode="native")
        assert sum_xlsx_native["stored_cells"] == 6
        assert sum_xlsx_native["report_entries"] == []
        _apply_and_verify_6(sum_xlsx_native, "rt-xlsx-native.dhwb")

        sum_xlsx_serial = svc.client.prepare_spreadsheet_file(xlsx_out, mode="formulas", local=True, date_mode="serial")
        assert sum_xlsx_serial["report_entries"] == []
        _apply_and_verify_6(sum_xlsx_serial, "rt-xlsx-serial.dhwb")

        # Real Excel fixture with numeric serial date: native mode converts & reports, serial mode preserves number
        corpus_nf = Path(__file__).resolve().parent / "fixtures" / "corpus" / "number-formats.xlsx"
        sum_ext_native = svc.client.prepare_spreadsheet_file(corpus_nf, mode="formulas", local=True, date_mode="native")
        assert [e for e in sum_ext_native["report_entries"] if e["category"] == "style.number_format"] == []
        assert any(e["category"] == "cell.serial_date_converted" and e["count"] == 1 for e in sum_ext_native["report_entries"])
        ext_nat_path = work / "rt-ext-native.dhwb"
        ext_nat = svc.client.open(ext_nat_path, create=True)
        try:
            ext_nat.import_staged(sum_ext_native, target="replace_empty")
            ext_nat.refresh()
            b1_nat = ext_nat.read("Formats", 1, 2, 1, 2)["cells"][0]
            assert b1_nat["kind"] == "date" and b1_nat["display"] == "2025-12-09", b1_nat
        finally:
            ext_nat.close()
        _check_sqlite_integrity(ext_nat_path)

        sum_ext_serial = svc.client.prepare_spreadsheet_file(corpus_nf, mode="formulas", local=True, date_mode="serial")
        assert [e for e in sum_ext_serial["report_entries"] if e["category"] == "cell.serial_date_converted"] == []
        ext_ser_path = work / "rt-ext-serial.dhwb"
        ext_ser = svc.client.open(ext_ser_path, create=True)
        try:
            ext_ser.import_staged(sum_ext_serial, target="replace_empty")
            ext_ser.refresh()
            b1_ser = ext_ser.read("Formats", 1, 2, 1, 2)["cells"][0]
            assert b1_ser["kind"] == "number" and b1_ser["source"] == "46000" and b1_ser["display"] == "2025-12-09", b1_ser
        finally:
            ext_ser.close()
        _check_sqlite_integrity(ext_ser_path)

        # Streaming ODS re-import has 0 report entries and preserves all 6 cells!
        sum_ods = svc.client.prepare_spreadsheet_file(ods_out, mode="formulas", local=True)
        assert sum_ods["stored_cells"] == 6
        assert sum_ods["report_entries"] == []
        _apply_and_verify_6(sum_ods, "rt-ods.dhwb")
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)
    _assert_rss_budget(peak, "xlsx-ods-roundtrip")

    return {
        "xlsx_builtin_ids_verified": ["11", "12", "15", "46"],
        "xlsx_serial_report_entries": 0,
        "ods_report_entries": 0,
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


def run_all(*, repeats: int = 3, style_count: int = MAX_STYLES - 1, write_evidence: Path | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix="dh-qualify-nf-") as td:
        work = Path(td)
        results = {
            "increment": "Excel Fidelity Increment 4 (Number-Format Engine, Native Format v12)",
            "format_version": 12,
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
                "service_rss_mib": round(SERVICE_MEMORY_TARGET / (1024 * 1024), 2),
                "format_table_seconds": FORMAT_TABLE_BUDGET_SECONDS,
            },
            "sheets_255": qualify_255_sheets(work, repeats=repeats),
            "max_bounds_single_sheet": qualify_max_bounds_single_sheet(work, repeats=repeats),
            "custom_formats_64k_benchmark": qualify_64k_custom_formats(work, style_count=style_count),
            "direct_sqlite_and_sigkill": qualify_direct_sqlite_and_sigkill(work),
            "xlsx_ods_roundtrip_and_xml": qualify_xlsx_ods_roundtrip_and_xml(work),
        }
    if write_evidence is not None:
        write_evidence.parent.mkdir(parents=True, exist_ok=True)
        write_evidence.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--style-count", type=int, default=MAX_STYLES - 1)
    parser.add_argument("--write-evidence", type=Path)
    args = parser.parse_args()
    out = run_all(repeats=args.repeats, style_count=args.style_count, write_evidence=args.write_evidence)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
