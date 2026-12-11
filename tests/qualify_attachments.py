# SPDX-License-Identifier: GPL-3.0-only
"""Excel Fidelity Increment 5 (Cell Attachments, Native Format v14) qualification driver.

Measures real HTTP LocalService processes (MeasuredService on macOS/Linux) across:
- Max-bounds attachments: 100,000 attachments across 3 sheets (65,536 on Sheet1 + 34,464 across Sheet2/Sheet3,
  mixing hyperlinks, comments, and rich-text runs; open <= 5.0 s, viewport /range <= 150 ms, paginated /attachments,
  RSS <= 256 MiB, format_version == 14)
- 50,000 attached cells streaming XLSX export + staged-apply re-import (total <= 300.0 s, RSS <= 256 MiB,
  0 re-import report entries, independent stdlib XML verification, PRAGMA integrity_check == ok)
- 1,000,000-cell sheet (50,000 x 20) with hyperlinks (including internal location targets), comments, and
  rich-text runs under large_structure.py rows_insert / rows_delete (RSS <= 256 MiB, exact shifted coordinates,
  exact rewritten internal location targets, PRAGMA integrity_check == ok)
- Direct SQLite tolerance (shortened rich-text source & overwritten numeric cell clamped/omitted on /range with
  zero silent DB repair), v13 + manual dh_cell_attachments rejected as 409 SCHEMA_CHANGED, zero calculation_generation
  / dh_calc_results invalidation on attachment-only edits, and real SIGKILL crash safety (os.wait4 victim RSS)
- Full XLSX & ODS feature matrix round-trip (url/mailto/location/file-UNC/tooltip/display hyperlinks, legacy note +
  multi-entry resolved threaded comment with fallback deduplication, <si> & <is> rich text with all 8 v11 font keys +
  bold: False override, blank cells with comment/hyperlink) + independent stdlib XML verification of both archives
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

from datahorizon import attachments as att_mod  # noqa: E402
from datahorizon.attachments import (  # noqa: E402
    MAX_ATTACHMENTS_PER_SHEET,
    MAX_ATTACHMENTS_PER_WORKBOOK,
)
from datahorizon.calculation_freshness import CALCULATION_VERSION  # noqa: E402
from datahorizon.client import APIError, LocalService  # noqa: E402
from datahorizon.engine import Workbook  # noqa: E402
from datahorizon.ods import F as ODS_FO_NS, O as ODS_OFFICE_NS, T as ODS_TABLE_NS, X as ODS_TEXT_NS, Y as ODS_STYLE_NS  # noqa: E402
from datahorizon.ods_attachments import DC as ODS_DC_NS  # noqa: E402
from datahorizon.ods_features import XLINK as ODS_XLINK_NS  # noqa: E402
from datahorizon.xlsx_attachments import (  # noqa: E402
    COMMENTS_CONTENT_TYPE,
    PERSON_CONTENT_TYPE,
    PERSON_REL_TYPE,
    THREADED_COMMENTS_CONTENT_TYPE,
    THREADED_NS,
    THREADED_REL_TYPE,
    VML_CONTENT_TYPE,
)
from qualify_large_interchange import (  # noqa: E402
    MeasuredService,
    OPENING_BUDGET_SECONDS,
    SERVICE_MEMORY_TARGET,
    maxrss_bytes,
)
import xlsx_builder  # noqa: E402

XLSX_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XLSX_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XLSX_PKG_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

VIEWPORT_READ_BUDGET_SECONDS = 0.150
ROUNDTRIP_BUDGET_SECONDS = 300.0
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


def _det_uuid(seq: int) -> str:
    return str(uuid.UUID(int=0x10000000_0000_4000_8000_000000000000 + seq))


def _json_compact(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Workload 1: Max-Bounds Attachments (100,000 across 3 sheets; 65,536 on Sheet1)
# ---------------------------------------------------------------------------


def _build_max_bounds_attachments(
    path: Path,
    *,
    sheet1_count: int = MAX_ATTACHMENTS_PER_SHEET,
    total_count: int = MAX_ATTACHMENTS_PER_WORKBOOK,
) -> dict:
    assert 3 <= sheet1_count <= total_count <= MAX_ATTACHMENTS_PER_WORKBOOK
    assert sheet1_count <= MAX_ATTACHMENTS_PER_SHEET
    rem = total_count - sheet1_count
    sheet2_count = rem // 2
    sheet3_count = rem - sheet2_count
    counts = (sheet1_count, sheet2_count, sheet3_count)

    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v14()
            s1_id = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            s2_id = str(uuid.uuid4())
            s3_id = str(uuid.uuid4())
            wb.db.executemany(
                "INSERT INTO sheets VALUES(?,?,?)",
                [(s2_id, "Sheet2", 1), (s3_id, "Sheet3", 2)],
            )

            seq = 0
            rich_payload = _json_compact({"runs": [{"start": 0, "end": 4, "style": {"bold": True}}]})
            for sid, sheet_idx, count in ((s1_id, 1, sheet1_count), (s2_id, 2, sheet2_count), (s3_id, 3, sheet3_count)):
                if count <= 0:
                    continue
                cell_batch: list[tuple] = []
                att_batch: list[tuple] = []
                # Place up to 3 attachments (hyperlink, comment, rich_text) on each row in column 1.
                num_rows = (count + 2) // 3
                for r in range(1, num_rows + 1):
                    cell_batch.append((sid, r, 1, f"Item S{sheet_idx}R{r}", "text", "{}"))
                    if len(cell_batch) >= 25_000:
                        wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", cell_batch)
                        cell_batch.clear()
                if cell_batch:
                    wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", cell_batch)

                for i in range(count):
                    row = (i // 3) + 1
                    mod = i % 3
                    seq += 1
                    if mod == 0:
                        payload = _json_compact({
                            "target": f"https://example.com/s{sheet_idx}/r{row}",
                            "target_kind": "url",
                        })
                        att_batch.append((sid, row, 1, "hyperlink", payload))
                    elif mod == 1:
                        payload = _json_compact({
                            "resolved": (row % 5 == 0),
                            "entries": [{
                                "id": _det_uuid(seq),
                                "author": "QA",
                                "created_at": "2026-12-09T12:00:00Z",
                                "updated_at": None,
                                "text": f"Note S{sheet_idx}R{row}",
                            }],
                        })
                        att_batch.append((sid, row, 1, "comment", payload))
                    else:
                        att_batch.append((sid, row, 1, "rich_text", rich_payload))
                    if len(att_batch) >= 25_000:
                        wb.db.executemany("INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)", att_batch)
                        att_batch.clear()
                if att_batch:
                    wb.db.executemany("INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)", att_batch)

            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    return {
        "sheets": 3,
        "sheet1_attachments": counts[0],
        "sheet2_attachments": counts[1],
        "sheet3_attachments": counts[2],
        "total_attachments": total_count,
        "file_bytes": path.stat().st_size,
    }


def qualify_max_bounds_attachments(
    work: Path,
    repeats: int = 3,
    *,
    sheet1_count: int = MAX_ATTACHMENTS_PER_SHEET,
    total_count: int = MAX_ATTACHMENTS_PER_WORKBOOK,
    enforce_timing: bool = True,
) -> dict:
    wb_path = work / f"att-max-bounds-{total_count}.dhwb"
    built = _build_max_bounds_attachments(wb_path, sheet1_count=sheet1_count, total_count=total_count)
    open_times: list[float] = []
    viewport_times: list[float] = []
    peak_bytes = 0

    for r in range(repeats):
        svc = _start_service(work / f"svc-att-max-{r}", "att-max-bounds")
        try:
            with svc.measure("open") as p_open:
                book = svc.client.open(wb_path)
            open_times.append(p_open["seconds"])
            assert book.info["format_version"] == 14, book.info

            with svc.measure("viewport_read") as p_vp:
                vp = book.read("Sheet1", 1, 1, 50, 10, preview=True)
            viewport_times.append(p_vp["seconds"])
            by_rc = {(c["row"], c["col"]): c for c in vp["cells"]}
            c11 = by_rc[(1, 1)]
            assert c11["hyperlink"]["target"] == "https://example.com/s1/r1", c11
            assert c11["comment"]["entry_count"] == 1 and "preview" in c11["comment"], c11
            assert c11["rich_text"]["runs"][0]["end"] == 4, c11

            # Verify paginated /attachments listing & filtering on the first repeat.
            if r == 0:
                page1 = book.attachments("Sheet1", limit=200)
                expected_page1 = min(200, sheet1_count)
                assert len(page1["items"]) == expected_page1, len(page1["items"])
                if sheet1_count > 200:
                    assert page1["has_more"] is True and page1["next_cursor"] is not None, page1
                    page2 = book.attachments("Sheet1", limit=200, after=page1["next_cursor"])
                    assert len(page2["items"]) > 0
                    last1 = page1["items"][-1]
                    first2 = page2["items"][0]
                    assert (last1["row"], last1["col"], last1["kind"]) < (first2["row"], first2["col"], first2["kind"])
                if built["sheet2_attachments"] >= 3:
                    s2_cm = book.attachments("Sheet2", kind="comment", limit=50)
                    assert len(s2_cm["items"]) > 0
                    assert all(it["kind"] == "comment" and it["sheet"] == "Sheet2" for it in s2_cm["items"])
            book.close()
        finally:
            peak = _effective_peak_bytes(svc.stop(), svc)
            if peak:
                peak_bytes = max(peak_bytes, peak)

    open_med = round(statistics.median(open_times), 4)
    vp_med = round(statistics.median(viewport_times), 4)
    if enforce_timing:
        assert open_med <= OPENING_BUDGET_SECONDS, f"Max attachments median open {open_med}s > {OPENING_BUDGET_SECONDS}s"
        assert vp_med <= VIEWPORT_READ_BUDGET_SECONDS, (
            f"Max attachments viewport /range median {vp_med}s > {VIEWPORT_READ_BUDGET_SECONDS}s"
        )
    _assert_rss_budget(peak_bytes, "max-bounds-attachments")
    return {
        **built,
        "open_median_s": open_med,
        "open_max_s": round(max(open_times), 4),
        "viewport_read_median_s": vp_med,
        "viewport_read_max_s": round(max(viewport_times), 4),
        "peak_rss_mib": _mib(peak_bytes) if peak_bytes else None,
        "passed": True,
    }


# ---------------------------------------------------------------------------
# Workload 2: Streaming XLSX Round-Trip (50,000 attached cells)
# ---------------------------------------------------------------------------


def _build_streaming_attached_workbook(path: Path, attached_cells: int = 50_000) -> dict:
    assert 3 <= attached_cells <= MAX_ATTACHMENTS_PER_SHEET
    hl_count = 0
    cm_count = 0
    rt_count = 0
    rich_payload = _json_compact({"runs": [{"start": 0, "end": 7, "style": {"bold": True, "text_color": "#1e40af"}}]})

    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v14()
            sid = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            cell_batch: list[tuple] = []
            att_batch: list[tuple] = []
            for idx in range(attached_cells):
                row = idx + 1
                cell_batch.append((sid, row, 1, f"RowText-{row}", "text", "{}"))
                mod = idx % 3
                if mod == 0:
                    hl_count += 1
                    payload = _json_compact({
                        "target": f"https://example.com/item/{row}",
                        "target_kind": "url",
                        "tooltip": f"Item {row}",
                    })
                    att_batch.append((sid, row, 1, "hyperlink", payload))
                elif mod == 1:
                    cm_count += 1
                    if cm_count == 1:
                        # Include a resolved 2-entry threaded comment alongside legacy notes.
                        payload = _json_compact({
                            "resolved": True,
                            "entries": [
                                {
                                    "id": _det_uuid(500_000 + row),
                                    "author": "Alice",
                                    "created_at": "2026-12-09T10:00:00Z",
                                    "updated_at": None,
                                    "text": f"Thread root {row}",
                                },
                                {
                                    "id": _det_uuid(600_000 + row),
                                    "author": "Bob",
                                    "created_at": "2026-12-09T11:00:00Z",
                                    "updated_at": None,
                                    "text": f"Thread reply {row}",
                                },
                            ],
                        })
                    else:
                        payload = _json_compact({
                            "resolved": False,
                            "entries": [{
                                "id": _det_uuid(500_000 + row),
                                "author": "QA",
                                "created_at": None,
                                "updated_at": None,
                                "text": f"Note {row}",
                            }],
                        })
                    att_batch.append((sid, row, 1, "comment", payload))
                else:
                    rt_count += 1
                    att_batch.append((sid, row, 1, "rich_text", rich_payload))

                if len(cell_batch) >= 20_000:
                    wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", cell_batch)
                    wb.db.executemany("INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)", att_batch)
                    cell_batch.clear()
                    att_batch.clear()
            if cell_batch:
                wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", cell_batch)
                wb.db.executemany("INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)", att_batch)
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    return {
        "attached_cells": attached_cells,
        "hyperlinks": hl_count,
        "comments": cm_count,
        "rich_text": rt_count,
        "file_bytes": path.stat().st_size,
    }


def _verify_streaming_xlsx_xml(xlsx_path: Path, *, expected_hl: int, expected_cm: int, expected_rt: int) -> dict:
    """Independent stdlib streaming XML verification of <hyperlinks>, xl/comments1.xml, and <r><rPr>."""
    hl_found = 0
    rpr_found = 0
    cm_found = 0
    with zipfile.ZipFile(xlsx_path) as zf:
        names = set(zf.namelist())
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/comments1.xml" in names
        assert "xl/drawings/vmlDrawing1.vml" in names
        assert "xl/threadedComments/threadedComment1.xml" in names
        assert "xl/persons/person.xml" in names

        hl_tag = f"{{{XLSX_NS}}}hyperlink"
        rpr_tag = f"{{{XLSX_NS}}}rPr"
        with zf.open("xl/worksheets/sheet1.xml") as f_sheet:
            for _ev, elem in ET.iterparse(f_sheet, events=("end",)):
                if elem.tag == hl_tag:
                    hl_found += 1
                    elem.clear()
                elif elem.tag == rpr_tag:
                    rpr_found += 1
                    elem.clear()
                elif elem.tag == f"{{{XLSX_NS}}}row":
                    elem.clear()

        cm_tag = f"{{{XLSX_NS}}}comment"
        with zf.open("xl/comments1.xml") as f_cm:
            for _ev, elem in ET.iterparse(f_cm, events=("end",)):
                if elem.tag == cm_tag:
                    cm_found += 1
                    elem.clear()

    assert hl_found == expected_hl, (hl_found, expected_hl)
    assert cm_found == expected_cm, (cm_found, expected_cm)
    assert rpr_found == expected_rt, (rpr_found, expected_rt)
    return {"xml_hyperlinks": hl_found, "xml_comments": cm_found, "xml_rich_runs": rpr_found}


def qualify_streaming_roundtrip_50k(work: Path, attached_cells: int = 50_000) -> dict:
    wb_path = work / f"att-stream-{attached_cells}.dhwb"
    xlsx_path = work / f"att-stream-{attached_cells}.xlsx"
    re_path = work / f"att-stream-{attached_cells}-reimported.dhwb"
    built = _build_streaming_attached_workbook(wb_path, attached_cells=attached_cells)

    svc = _start_service(work / f"svc-att-stream-{attached_cells}", "att-stream-50k")
    try:
        with svc.measure("open") as p_open:
            book = svc.client.open(wb_path)
        assert book.info["format_version"] == 14

        with svc.measure("export_xlsx") as p_exp:
            exp = book.export_spreadsheet_file(xlsx_path, overwrite=True)
        assert exp.get("report_entries", []) == [], exp.get("report_entries")
        book.close()

        xml_counts = _verify_streaming_xlsx_xml(
            xlsx_path,
            expected_hl=built["hyperlinks"],
            expected_cm=built["comments"],
            expected_rt=built["rich_text"],
        )

        with svc.measure("reimport_xlsx") as p_imp:
            summary = svc.client.prepare_spreadsheet_file(xlsx_path, mode="formulas", local=True)
            assert summary["report_entries"] == [], f"Unexpected re-import report entries: {summary['report_entries'][:5]}"
            re_book = svc.client.open(re_path, create=True)
            try:
                re_book.import_staged(summary, target="replace_empty")
                re_book.refresh()
                assert re_book.info["format_version"] == 14
                # Spot-check first 3 rows (hyperlink, threaded comment, rich text) and last row.
                top = {(c["row"], c["col"]): c for c in re_book.read("Sheet1", 1, 1, 3, 1)["cells"]}
                assert top[(1, 1)]["hyperlink"] == {
                    "target": "https://example.com/item/1",
                    "target_kind": "url",
                    "tooltip": "Item 1",
                }, top[(1, 1)]
                assert top[(2, 1)]["comment"]["resolved"] is True
                assert len(top[(2, 1)]["comment"]["entries"]) == 2
                assert top[(2, 1)]["comment"]["entries"][0]["author"] == "Alice"
                assert top[(2, 1)]["comment"]["entries"][1]["author"] == "Bob"
                assert top[(3, 1)]["rich_text"]["runs"] == [
                    {"start": 0, "end": 7, "style": {"bold": True, "text_color": "#1e40af"}}
                ], top[(3, 1)]
            finally:
                re_book.close()
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)

    _check_sqlite_integrity(re_path)
    with closing(sqlite3.connect(re_path)) as db:
        re_att_count = db.execute("SELECT count(*) FROM dh_cell_attachments").fetchone()[0]
    assert re_att_count == attached_cells, (re_att_count, attached_cells)

    total_rt_s = round(p_exp["seconds"] + p_imp["seconds"], 3)
    assert total_rt_s <= ROUNDTRIP_BUDGET_SECONDS, f"Streaming roundtrip {total_rt_s}s > {ROUNDTRIP_BUDGET_SECONDS}s"
    _assert_rss_budget(peak, f"streaming-roundtrip-{attached_cells}")
    return {
        **built,
        **xml_counts,
        "xlsx_bytes": xlsx_path.stat().st_size,
        "open_s": p_open["seconds"],
        "export_s": p_exp["seconds"],
        "reimport_s": p_imp["seconds"],
        "roundtrip_total_s": total_rt_s,
        "reimport_report_entries": len(summary["report_entries"]),
        "reimported_attachments": re_att_count,
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


# ---------------------------------------------------------------------------
# Workload 3: 1,000,000-Cell Sheet under large_structure.py rows_insert / rows_delete
# ---------------------------------------------------------------------------


def _build_large_structure_workbook(path: Path, *, rows: int = 50_000, cols: int = 20) -> dict:
    assert rows >= 25 and cols >= 3
    with closing(Workbook(path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        try:
            wb.ensure_v14()
            s1 = wb.db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
            s2 = str(uuid.uuid4())
            wb.db.execute("INSERT INTO sheets VALUES(?,?,?)", (s2, "Sheet2", 1))

            special_texts = {
                2: "HeaderLink",
                10: "RowTenText",
                13: "DeletedRow",
                20: "RowTwenty",
                rows: "LastRowText",
            }
            batch: list[tuple] = [(s2, 1, 1, "CrossSheetJump", "text", "{}")]
            for r in range(1, rows + 1):
                for c in range(1, cols + 1):
                    if c == 1 and r in special_texts:
                        batch.append((s1, r, c, special_texts[r], "text", "{}"))
                    else:
                        batch.append((s1, r, c, str((r + c) % 100), "number", "{}"))
                if len(batch) >= 50_000:
                    wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", batch)
                    batch.clear()
            if batch:
                wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,?,?)", batch)

            def cm(seq: int, text: str) -> str:
                return _json_compact({
                    "resolved": False,
                    "entries": [{
                        "id": _det_uuid(seq),
                        "author": "QA",
                        "created_at": "2026-12-09T12:00:00Z",
                        "updated_at": None,
                        "text": text,
                    }],
                })

            atts = [
                # Row 2 (above insert point 5): stays at row 2; internal target Sheet1!A10:B20 rewrites!
                (s1, 2, 1, "hyperlink", _json_compact({"target": "Sheet1!A10:B20", "target_kind": "location"})),
                (s1, 2, 1, "comment", cm(700_001, "Stay at row 2")),
                (s1, 2, 1, "rich_text", _json_compact({"runs": [{"start": 0, "end": 6, "style": {"bold": True}}]})),
                # Row 10 -> insert(5,2) -> row 12 -> delete(15,1) -> row 12; target Sheet1!C20 -> C22 -> C21
                (s1, 10, 1, "hyperlink", _json_compact({"target": "Sheet1!C20", "target_kind": "location"})),
                (s1, 10, 1, "comment", cm(700_002, "Originally row 10")),
                (s1, 10, 1, "rich_text", _json_compact({"runs": [{"start": 0, "end": 3, "style": {"italic": True}}]})),
                # Row 13 -> insert(5,2) -> row 15 -> delete(15,1) -> DELETED!
                (s1, 13, 1, "hyperlink", _json_compact({"target": "https://deleted.example/", "target_kind": "url"})),
                (s1, 13, 1, "comment", cm(700_003, "Will be deleted")),
                (s1, 13, 1, "rich_text", _json_compact({"runs": [{"start": 0, "end": 7, "style": {"strike": True}}]})),
                # Row 20 -> insert(5,2) -> row 22 -> delete(15,1) -> row 21; target Sheet1!$A$10:$B$20 -> $A$12:$B$22 -> $A$12:$B$21
                (s1, 20, 1, "hyperlink", _json_compact({"target": "Sheet1!$A$10:$B$20", "target_kind": "location"})),
                (s1, 20, 1, "comment", cm(700_004, "Originally row 20")),
                (s1, 20, 1, "rich_text", _json_compact({"runs": [{"start": 0, "end": 3, "style": {"underline": "single"}}]})),
                # Last row -> insert(5,2) -> rows+2 -> delete(15,1) -> rows+1
                (s1, rows, 1, "hyperlink", _json_compact({"target": "https://bottom.example/", "target_kind": "url"})),
                (s1, rows, 1, "comment", cm(700_005, "Bottom note")),
                (s1, rows, 1, "rich_text", _json_compact({"runs": [{"start": 0, "end": 4, "style": {"bold": True}}]})),
                # Cross-sheet internal link on Sheet2 -> Sheet1!$A$10:$C$20 -> $A$12:$C$22 -> $A$12:$C$21
                (s2, 1, 1, "hyperlink", _json_compact({"target": "Sheet1!$A$10:$C$20", "target_kind": "location"})),
            ]
            wb.db.executemany("INSERT INTO dh_cell_attachments VALUES(?,?,?,?,?)", atts)
            wb.db.execute("COMMIT")
        except BaseException:
            wb.db.execute("ROLLBACK")
            raise
    _check_sqlite_integrity(path)
    return {"initial_cells": rows * cols, "rows": rows, "cols": cols}


def qualify_large_structure_1m(work: Path, rows: int = 50_000, cols: int = 20) -> dict:
    wb_path = work / f"att-large-struct-{rows * cols}.dhwb"
    built = _build_large_structure_workbook(wb_path, rows=rows, cols=cols)

    svc = _start_service(work / f"svc-att-struct-{rows * cols}", "att-1m-struct")
    try:
        book = svc.client.open(wb_path)
        assert book.info["format_version"] == 14

        # Insert 2 rows at row 5.
        with svc.measure("rows_insert") as p_ins:
            book.apply("rows_insert", "Sheet1", start=5, count=2, confirm_large_structure=True)

        c2 = book.read("Sheet1", 2, 1, 2, 1)["cells"][0]
        assert c2["hyperlink"]["target"] == "Sheet1!A12:B22", c2
        assert c2["comment"]["entries"][0]["text"] == "Stay at row 2", c2
        assert c2["rich_text"]["runs"][0]["end"] == 6, c2

        c12 = book.read("Sheet1", 12, 1, 12, 1)["cells"][0]
        assert c12["hyperlink"]["target"] == "Sheet1!C22", c12
        assert c12["comment"]["entries"][0]["text"] == "Originally row 10", c12
        assert c12["rich_text"]["runs"][0]["style"] == {"italic": True}, c12

        c15 = book.read("Sheet1", 15, 1, 15, 1)["cells"][0]
        assert c15["comment"]["entries"][0]["text"] == "Will be deleted", c15
        assert c15["hyperlink"]["target"] == "https://deleted.example/", c15

        c22 = book.read("Sheet1", 22, 1, 22, 1)["cells"][0]
        assert c22["hyperlink"]["target"] == "Sheet1!$A$12:$B$22", c22
        assert c22["comment"]["entries"][0]["text"] == "Originally row 20", c22
        assert c22["rich_text"]["runs"][0]["style"] == {"underline": "single"}, c22

        c_last_ins = book.read("Sheet1", rows + 2, 1, rows + 2, 1)["cells"][0]
        assert c_last_ins["comment"]["entries"][0]["text"] == "Bottom note", c_last_ins
        assert c_last_ins["hyperlink"]["target"] == "https://bottom.example/", c_last_ins

        s2_c1 = book.read("Sheet2", 1, 1, 1, 1)["cells"][0]
        assert s2_c1["hyperlink"]["target"] == "Sheet1!$A$12:$C$22", s2_c1

        # Delete 1 row at row 15 (deletes shifted row 15; rows > 15 shift up by 1).
        with svc.measure("rows_delete") as p_del:
            book.apply("rows_delete", "Sheet1", start=15, count=1, confirm_large_structure=True)

        c2_d = book.read("Sheet1", 2, 1, 2, 1)["cells"][0]
        assert c2_d["hyperlink"]["target"] == "Sheet1!A12:B21", c2_d

        c12_d = book.read("Sheet1", 12, 1, 12, 1)["cells"][0]
        assert c12_d["hyperlink"]["target"] == "Sheet1!C21", c12_d
        assert c12_d["comment"]["entries"][0]["text"] == "Originally row 10", c12_d

        # Row 15 (old row 13) attachments must be gone!
        att_r15 = book.attachments("Sheet1", r1=15, c1=1, r2=15, c2=1)["items"]
        assert att_r15 == [], att_r15

        c21_d = book.read("Sheet1", 21, 1, 21, 1)["cells"][0]
        assert c21_d["hyperlink"]["target"] == "Sheet1!$A$12:$B$21", c21_d
        assert c21_d["comment"]["entries"][0]["text"] == "Originally row 20", c21_d
        assert c21_d["rich_text"]["runs"][0]["style"] == {"underline": "single"}, c21_d

        c_last_del = book.read("Sheet1", rows + 1, 1, rows + 1, 1)["cells"][0]
        assert c_last_del["comment"]["entries"][0]["text"] == "Bottom note", c_last_del
        assert c_last_del["hyperlink"]["target"] == "https://bottom.example/", c_last_del
        assert c_last_del["rich_text"]["runs"][0]["style"] == {"bold": True}, c_last_del

        s2_c1_d = book.read("Sheet2", 1, 1, 1, 1)["cells"][0]
        assert s2_c1_d["hyperlink"]["target"] == "Sheet1!$A$12:$C$21", s2_c1_d

        book.close()
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)

    _check_sqlite_integrity(wb_path)
    _assert_rss_budget(peak, "large-structure-1m")
    return {
        "initial_cells": built["initial_cells"],
        "rows_insert_s": p_ins["seconds"],
        "rows_delete_s": p_del["seconds"],
        "final_last_row": rows + 1,
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


# ---------------------------------------------------------------------------
# Workload 4: Direct SQLite Tolerance, v13 Reject, Zero Calc Invalidation & SIGKILL
# ---------------------------------------------------------------------------


def _snapshot_calc_tables(path: Path) -> tuple:
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA query_only = ON")
        meta = db.execute("SELECT * FROM dh_calc_meta").fetchall()
        results = db.execute("SELECT * FROM dh_calc_results ORDER BY sheet, row, col").fetchall()
        digests = db.execute("SELECT * FROM dh_calc_digests ORDER BY sheet, block").fetchall()
        roots = db.execute("SELECT * FROM dh_calc_roots").fetchall()
    return meta, results, digests, roots


def qualify_direct_sqlite_and_sigkill(work: Path) -> dict:
    # 1. Zero calculation-store invalidation on attachment-only edits + direct SQLite rich-text tolerance
    wb_path = work / "att-direct.dhwb"
    svc = _start_service(work / "svc-att-direct", "att-direct")
    try:
        book = svc.client.open(wb_path, create=True)
        book.apply("edit", "Sheet1", cells=[
            {"row": 1, "col": 1, "source": "Hello World"},
            {"row": 1, "col": 2, "source": "=LEN(A1)"},
            {"row": 2, "col": 1, "source": "NumericSoon"},
            {"row": 2, "col": 2, "source": "=10*5"},
            {"row": 3, "col": 1, "source": "PlainCell"},
        ])
        book.set_rich_text(1, 1, [
            {"start": 0, "end": 5, "style": {"bold": True}},
            {"start": 6, "end": 11, "style": {"italic": True}},
        ])
        book.set_rich_text(2, 1, [{"start": 0, "end": 7, "style": {"bold": True}}])
        assert book.refresh()["format_version"] == 14

        # Settle stored calculation results before testing attachment-only mutations.
        book.wait_for_calculation(timeout=10.0)
        b_vals = {(c["row"], c["col"]): c["value"] for c in book.read("Sheet1", 1, 2, 2, 2)["cells"]}
        assert b_vals[(1, 2)] == 11 and b_vals[(2, 2)] == 50, b_vals
        gen_before = book.calculation_status()["calculation_status"]["generation"]
        calc_before = _snapshot_calc_tables(wb_path)
        assert len(calc_before[1]) >= 2, "Expected stored dh_calc_results rows"

        # Attachment-only mutations MUST NOT bump calculation_generation or invalidate dh_calc_results!
        book.set_hyperlink(3, 1, "https://example.com/no-recalc")
        book.add_comment(3, 1, "Attachment-only comment", author="QA")
        book.set_rich_text(3, 1, [{"start": 0, "end": 5, "style": {"bold": True}}])

        gen_after = book.calculation_status()["calculation_status"]["generation"]
        calc_after = _snapshot_calc_tables(wb_path)
        assert gen_after == gen_before, f"Attachment-only edits bumped generation {gen_before} -> {gen_after}"
        assert calc_after == calc_before, "Attachment-only edits modified dh_calc_* tables"
        book.close()
    finally:
        direct_peak = _effective_peak_bytes(svc.stop(), svc)

    # Externally edit cells via direct SQLite:
    # - shorten A1 ("Hello World" -> "Hi", len 2)
    # - overwrite A2 with a number ("42", kind='number')
    with closing(sqlite3.connect(wb_path)) as db:
        sid = db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
        raw_before = db.execute(
            "SELECT row, col, kind, payload FROM dh_cell_attachments WHERE sheet_id=? AND row IN (1, 2) ORDER BY row, col, kind",
            (sid,),
        ).fetchall()
        db.execute("UPDATE cells SET source='Hi', kind='text' WHERE sheet_id=? AND row=1 AND col=1", (sid,))
        db.execute("UPDATE cells SET source='42', kind='number' WHERE sheet_id=? AND row=2 AND col=1", (sid,))
        db.commit()
    _check_sqlite_integrity(wb_path)

    svc2 = _start_service(work / "svc-att-direct-reopen", "att-direct-reopen")
    try:
        book2 = svc2.client.open(wb_path)
        assert book2.info["format_version"] == 14
        cells2 = {(c["row"], c["col"]): c for c in book2.read("Sheet1", 1, 1, 2, 1)["cells"]}
        # A1 runs clamped to len("Hi") == 2; second run [6, 11) dropped on read.
        assert cells2[(1, 1)]["value"] == "Hi", cells2[(1, 1)]
        assert cells2[(1, 1)]["rich_text"]["runs"] == [
            {"start": 0, "end": 2, "style": {"bold": True}}
        ], cells2[(1, 1)]
        # A2 overwritten with number: rich_text omitted cleanly on /range.
        assert cells2[(2, 1)]["kind"] == "number" and cells2[(2, 1)]["value"] == 42, cells2[(2, 1)]
        assert "rich_text" not in cells2[(2, 1)], cells2[(2, 1)]
        book2.close()
    finally:
        direct_reopen_peak = _effective_peak_bytes(svc2.stop(), svc2)

    # Verify zero silent DB repair: dh_cell_attachments rows are byte-for-byte untouched!
    with closing(sqlite3.connect(wb_path)) as db:
        sid = db.execute("SELECT id FROM sheets WHERE position=0").fetchone()[0]
        raw_after = db.execute(
            "SELECT row, col, kind, payload FROM dh_cell_attachments WHERE sheet_id=? AND row IN (1, 2) ORDER BY row, col, kind",
            (sid,),
        ).fetchall()
    assert raw_after == raw_before, "Direct SQLite rich-text rows were silently modified on reopen"
    _check_sqlite_integrity(wb_path)
    _assert_rss_budget(direct_peak, "direct-sqlite")
    _assert_rss_budget(direct_reopen_peak, "direct-sqlite-reopen")

    # 2. v13 workbook with manually injected dh_cell_attachments rejected with 409 SCHEMA_CHANGED
    bad_v13_path = work / "att-v13-injected.dhwb"
    with closing(Workbook(bad_v13_path, create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        wb.ensure_v13()
        wb.db.execute(att_mod.SCHEMA)
        wb.db.execute("COMMIT")
    svc_bad = _start_service(work / "svc-att-v13-reject", "att-v13-reject")
    try:
        rejected = False
        try:
            svc_bad.client.open(bad_v13_path)
        except APIError as exc:
            rejected = exc.status == 409 and exc.body.get("code") == "SCHEMA_CHANGED"
        assert rejected, "Expected v13 workbook with manual dh_cell_attachments to be rejected as 409 SCHEMA_CHANGED"
    finally:
        svc_bad.stop()

    # 3. Real SIGKILL crash safety test on a v14 workbook
    crash_path = work / "att-crash.dhwb"
    victim = _start_service(work / "svc-att-victim", "att-victim")
    reaped_victim_rss: int | None = None
    try:
        book = victim.client.open(crash_path, create=True)
        book.apply("edit", "Sheet1", cells=[
            {"row": 1, "col": 1, "source": "CrashProof Text"},
            {"row": 2, "col": 1, "source": "Link Target"},
        ])
        book.set_hyperlink(2, 1, "https://example.com/durable", tooltip="Durable")
        book.add_comment(1, 1, "Initial note", author="Alice")
        book.add_comment(1, 1, "Confirmed durable", author="Bob", reply=True)
        book.resolve_comment(1, 1, True)
        book.set_rich_text(1, 1, [{"start": 0, "end": 10, "style": {"bold": True, "text_color": "#1e40af"}}])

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
    rec = _start_service(work / "svc-att-recover", "att-recover")
    try:
        with rec.measure("reopen") as p_rec:
            rec_book = rec.client.open(crash_path)
        assert rec_book.info["format_version"] == 14
        r_cells = {(c["row"], c["col"]): c for c in rec_book.read("Sheet1", 1, 1, 2, 1)["cells"]}
        assert r_cells[(1, 1)]["comment"]["resolved"] is True
        assert len(r_cells[(1, 1)]["comment"]["entries"]) == 2
        assert r_cells[(1, 1)]["rich_text"]["runs"] == [
            {"start": 0, "end": 10, "style": {"bold": True, "text_color": "#1e40af"}}
        ]
        assert r_cells[(2, 1)]["hyperlink"] == {
            "target": "https://example.com/durable",
            "target_kind": "url",
            "tooltip": "Durable",
        }
        rec_book.close()
    finally:
        rec_peak = _effective_peak_bytes(rec.stop(), rec)
    _assert_rss_budget(rec_peak, "sigkill-recovery")

    return {
        "direct_sqlite_clamping_passed": True,
        "zero_silent_repair_passed": True,
        "v13_schema_reject_passed": True,
        "zero_calc_invalidation_passed": True,
        "direct_peak_rss_mib": _mib(direct_peak) if direct_peak else None,
        "sigkill_reopen_s": p_rec["seconds"],
        "sigkill_victim_rss_mib": _mib(victim_peak) if victim_peak else None,
        "sigkill_recovery_rss_mib": _mib(rec_peak) if rec_peak else None,
        "passed": True,
    }


# ---------------------------------------------------------------------------
# Workload 5: Full XLSX & ODS Feature Matrix Round-Trip + Independent XML Verification
# ---------------------------------------------------------------------------


def _build_full_matrix_source_xlsx(path: Path) -> None:
    """Build a deterministic XLSX exercising every Increment 5 attachment feature."""
    sst_xml = (
        f'<sst xmlns="{XLSX_NS}" count="2" uniqueCount="2">'
        '<si>'
        '<r><rPr><rFont val="Georgia"/><b/><i/><strike/><color rgb="FF1E40AF"/><sz val="13.5"/>'
        '<u val="double"/><vertAlign val="superscript"/></rPr><t>All8</t></r>'
        '<r><t xml:space="preserve"> Mid </t></r>'
        '<r><rPr><b val="0"/></rPr><t>Unbold</t></r>'
        '</si>'
        '<si><t>Docs Link</t></si>'
        '</sst>'
    )
    sheet1_rows = (
        '<row r="1">'
        '<c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="inlineStr"><is>'
        '<r><rPr><i/><u/><vertAlign val="subscript"/><color rgb="FF047857"/></rPr><t>Inline</t></r>'
        '<r><t xml:space="preserve"> </t></r>'
        '<r><rPr><b val="0"/></rPr><t>Plain</t></r>'
        '</is></c>'
        '<c r="C1" t="s"><v>1</v></c>'
        '<c r="D1" t="inlineStr"><is><t>Email QA</t></is></c>'
        '<c r="E1" t="inlineStr"><is><t>Jump Sheet2</t></is></c>'
        '<c r="F1" t="inlineStr"><is><t>UNC Report</t></is></c>'
        '</row>'
    )
    sheet2_rows = (
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Target</t></is></c><c r="B1"><v>99</v></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Second</t></is></c><c r="B2"><v>101</v></c></row>'
    )
    sheet1_after = (
        '<hyperlinks>'
        '<hyperlink ref="C1" r:id="rIdHl1" display="Docs Link" tooltip="Open documentation"/>'
        '<hyperlink ref="D1" r:id="rIdHl2" tooltip="Send mail"/>'
        '<hyperlink ref="E1" location="Sheet2!A1:B2" tooltip="Go to Sheet2"/>'
        '<hyperlink ref="F1" r:id="rIdHl3"/>'
        '<hyperlink ref="G5" location="SummaryTarget"/>'
        '</hyperlinks>'
        '<legacyDrawing r:id="rIdVml"/>'
    )
    sheet1_rels = (
        f'<Relationships xmlns="{XLSX_PKG_NS}">'
        f'<Relationship Id="rIdHl1" Type="{XLSX_REL_NS}/hyperlink" Target="https://example.com/docs" TargetMode="External"/>'
        f'<Relationship Id="rIdHl2" Type="{XLSX_REL_NS}/hyperlink" Target="mailto:qa@example.com" TargetMode="External"/>'
        f'<Relationship Id="rIdHl3" Type="{XLSX_REL_NS}/hyperlink" Target="\\\\fileserver\\share\\report.pdf" TargetMode="External"/>'
        f'<Relationship Id="rIdVml" Type="{XLSX_REL_NS}/vmlDrawing" Target="../drawings/vmlDrawing1.vml"/>'
        f'<Relationship Id="rIdCm" Type="{XLSX_REL_NS}/comments" Target="../comments1.xml"/>'
        f'<Relationship Id="rIdTc" Type="{THREADED_REL_TYPE}" Target="../threadedComments/threadedComment1.xml"/>'
        '</Relationships>'
    )
    persons_xml = (
        f'<personList xmlns="{THREADED_NS}">'
        '<person displayName="Alice" id="{11111111-1111-4111-8111-111111111111}" userId="alice" providerId="None"/>'
        '<person displayName="Bob" id="{22222222-2222-4222-8222-222222222222}" userId="bob" providerId="None"/>'
        '</personList>'
    )
    threaded_xml = (
        f'<ThreadedComments xmlns="{THREADED_NS}">'
        '<threadedComment ref="A1" dT="2026-12-09T10:00:00Z" '
        'personId="{11111111-1111-4111-8111-111111111111}" '
        'id="{AAAAAAAA-1111-4111-8111-111111111111}" done="1">'
        '<text>Initial thread entry</text></threadedComment>'
        '<threadedComment ref="A1" dT="2026-12-09T11:30:00Z" '
        'personId="{22222222-2222-4222-8222-222222222222}" '
        'id="{BBBBBBBB-2222-4222-8222-222222222222}" '
        'parentId="{AAAAAAAA-1111-4111-8111-111111111111}">'
        '<text>Follow-up verified</text></threadedComment>'
        '</ThreadedComments>'
    )
    comments_xml = (
        f'<comments xmlns="{XLSX_NS}"><authors><author>tc={{AAAAAAAA}}</author><author>Carol</author></authors>'
        '<commentList>'
        '<comment ref="A1" authorId="0"><text><t>[Threaded comment]\n\nSynthetic fallback</t></text></comment>'
        '<comment ref="B1" authorId="1"><text><r><t>Legacy single note</t></r></text></comment>'
        '<comment ref="H6" authorId="1"><text><r><t>Blank cell comment</t></r></text></comment>'
        '</commentList></comments>'
    )
    vml_xml = (
        '<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
        'xmlns:x="urn:schemas-microsoft-com:office:excel">'
        '<v:shape id="_x0000_s1025" type="#_x0000_t202" style="position:absolute;visibility:hidden">'
        '<x:ClientData ObjectType="Note"><x:Row>0</x:Row><x:Column>0</x:Column></x:ClientData></v:shape></xml>'
    )
    content_types = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Default Extension="vml" ContentType="{VML_CONTENT_TYPE}"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        f'<Override PartName="/xl/comments1.xml" ContentType="{COMMENTS_CONTENT_TYPE}"/>'
        f'<Override PartName="/xl/threadedComments/threadedComment1.xml" ContentType="{THREADED_COMMENTS_CONTENT_TYPE}"/>'
        f'<Override PartName="/xl/persons/person.xml" ContentType="{PERSON_CONTENT_TYPE}"/>'
        '</Types>'
    )
    root_rels = (
        f'<Relationships xmlns="{XLSX_PKG_NS}">'
        f'<Relationship Id="rId1" Type="{XLSX_REL_NS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    wb_rels = [
        f'<Relationship Id="rIdSst" Type="{XLSX_REL_NS}/sharedStrings" Target="sharedStrings.xml"/>',
        f'<Relationship Id="rIdPersons" Type="{PERSON_REL_TYPE}" Target="persons/person.xml"/>',
    ]
    data = xlsx_builder.workbook_bytes(
        {"Sheet1": sheet1_rows, "Sheet2": sheet2_rows},
        sheet_after={"Sheet1": sheet1_after},
        workbook_after_sheets='<definedNames><definedName name="SummaryTarget">Sheet2!$A$1</definedName></definedNames>',
        workbook_rels=wb_rels,
        extra_parts={
            "[Content_Types].xml": content_types,
            "_rels/.rels": root_rels,
            "xl/sharedStrings.xml": sst_xml,
            "xl/persons/person.xml": persons_xml,
            "xl/worksheets/_rels/sheet1.xml.rels": sheet1_rels,
            "xl/comments1.xml": comments_xml,
            "xl/threadedComments/threadedComment1.xml": threaded_xml,
            "xl/drawings/vmlDrawing1.vml": vml_xml,
        },
    )
    path.write_bytes(data)


def _assert_full_matrix_attachments(book, *, is_ods: bool) -> None:
    assert book.info["format_version"] == 14
    page = book.attachments("Sheet1", limit=200)
    by_key = {(it["row"], it["col"], it["kind"]): it["payload"] for it in page["items"]}

    # Rich text on A1 (<si> with all 8 v11 keys + bold: False override)
    assert by_key[(1, 1, "rich_text")]["runs"] == [
        {
            "start": 0,
            "end": 4,
            "style": {
                "font_family": "Georgia",
                "font_size": 13.5,
                "bold": True,
                "italic": True,
                "underline": "double",
                "strike": True,
                "text_color": "#1e40af",
                "vert_align": "superscript",
            },
        },
        {"start": 9, "end": 15, "style": {"bold": False}},
    ], by_key[(1, 1, "rich_text")]

    # Rich text on B1 (<is> with subscript, italic, underline, color + bold: False override)
    assert by_key[(1, 2, "rich_text")]["runs"] == [
        {
            "start": 0,
            "end": 6,
            "style": {
                "italic": True,
                "underline": "single",
                "vert_align": "subscript",
                "text_color": "#047857",
            },
        },
        {"start": 7, "end": 12, "style": {"bold": False}},
    ], by_key[(1, 2, "rich_text")]

    # Hyperlinks: url, mailto, location, file/UNC, and blank cell G5
    c1_hl = by_key[(1, 3, "hyperlink")]
    assert c1_hl["target"] == "https://example.com/docs" and c1_hl["target_kind"] == "url", c1_hl
    assert c1_hl["tooltip"] == "Open documentation", c1_hl
    if not is_ods:
        assert c1_hl.get("display") == "Docs Link", c1_hl
    assert by_key[(1, 4, "hyperlink")] == {
        "target": "mailto:qa@example.com",
        "target_kind": "mailto",
        "tooltip": "Send mail",
    }, by_key[(1, 4, "hyperlink")]
    assert by_key[(1, 5, "hyperlink")] == {
        "target": "Sheet2!A1:B2",
        "target_kind": "location",
        "tooltip": "Go to Sheet2",
    }, by_key[(1, 5, "hyperlink")]
    assert by_key[(1, 6, "hyperlink")] == {
        "target": "\\\\fileserver\\share\\report.pdf",
        "target_kind": "file",
    }, by_key[(1, 6, "hyperlink")]
    assert by_key[(5, 7, "hyperlink")] == {
        "target": "SummaryTarget",
        "target_kind": "location",
    }, by_key[(5, 7, "hyperlink")]

    # Comments: A1 resolved threaded comment (2 entries in XLSX, flattened 1 entry in ODS), B1 legacy note, H6 blank comment
    a1_cm = by_key[(1, 1, "comment")]
    assert a1_cm["resolved"] is True, a1_cm
    if not is_ods:
        assert len(a1_cm["entries"]) == 2, a1_cm
        assert a1_cm["entries"][0]["author"] == "Alice"
        assert a1_cm["entries"][0]["created_at"] == "2026-12-09T10:00:00Z"
        assert a1_cm["entries"][0]["text"] == "Initial thread entry"
        assert a1_cm["entries"][1]["author"] == "Bob"
        assert a1_cm["entries"][1]["created_at"] == "2026-12-09T11:30:00Z"
        assert a1_cm["entries"][1]["text"] == "Follow-up verified"
    else:
        assert len(a1_cm["entries"]) == 1, a1_cm
        assert a1_cm["entries"][0]["author"] == "Alice"
        assert "Initial thread entry" in a1_cm["entries"][0]["text"]
        assert "Follow-up verified" in a1_cm["entries"][0]["text"]

    b1_cm = by_key[(1, 2, "comment")]
    assert b1_cm["resolved"] is False and len(b1_cm["entries"]) == 1, b1_cm
    assert b1_cm["entries"][0]["author"] == "Carol"
    assert b1_cm["entries"][0]["text"] == "Legacy single note"

    h6_cm = by_key[(6, 8, "comment")]
    assert h6_cm["entries"][0]["author"] == "Carol"
    assert h6_cm["entries"][0]["text"] == "Blank cell comment"

    # Blank cells carrying attachments are visible on /range as kind == "blank".
    g5_cells = book.read("Sheet1", 5, 7, 5, 7)["cells"]
    assert len(g5_cells) == 1 and g5_cells[0]["kind"] == "blank" and "hyperlink" in g5_cells[0], g5_cells
    h6_cells = book.read("Sheet1", 6, 8, 6, 8)["cells"]
    assert len(h6_cells) == 1 and h6_cells[0]["kind"] == "blank" and "comment" in h6_cells[0], h6_cells


def _verify_full_xlsx_archive(xlsx_path: Path) -> None:
    with zipfile.ZipFile(xlsx_path) as zf:
        names = set(zf.namelist())
        for part in (
            "xl/worksheets/sheet1.xml",
            "xl/worksheets/_rels/sheet1.xml.rels",
            "xl/comments1.xml",
            "xl/drawings/vmlDrawing1.vml",
            "xl/threadedComments/threadedComment1.xml",
            "xl/persons/person.xml",
        ):
            assert part in names, f"Missing {part} in exported XLSX"

        s1_xml = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        hl_els = s1_xml.findall(f".//{{{XLSX_NS}}}hyperlink")
        assert len(hl_els) == 5, len(hl_els)
        rpr_els = s1_xml.findall(f".//{{{XLSX_NS}}}rPr")
        assert len(rpr_els) >= 4, len(rpr_els)
        # Verify explicit bold=False (<b val="0"/>) was emitted.
        b_false = [
            b for rpr in rpr_els for b in rpr.findall(f"{{{XLSX_NS}}}b")
            if b.get("val") in ("0", "false")
        ]
        assert len(b_false) >= 2, "Expected explicit <b val='0'/> runs in exported XLSX"
        assert s1_xml.find(f"{{{XLSX_NS}}}legacyDrawing") is not None

        rels_xml = ET.fromstring(zf.read("xl/worksheets/_rels/sheet1.xml.rels"))
        hl_targets = {
            r.get("Target") for r in rels_xml.findall(f"{{{XLSX_PKG_NS}}}Relationship")
            if (r.get("Type") or "").endswith("/hyperlink")
        }
        assert {"https://example.com/docs", "mailto:qa@example.com", "\\\\fileserver\\share\\report.pdf"} <= hl_targets, hl_targets

        cm_xml = ET.fromstring(zf.read("xl/comments1.xml"))
        assert len(cm_xml.findall(f".//{{{XLSX_NS}}}comment")) == 3

        tc_xml = ET.fromstring(zf.read("xl/threadedComments/threadedComment1.xml"))
        tc_items = tc_xml.findall(f".//{{{THREADED_NS}}}threadedComment")
        assert len(tc_items) == 2, len(tc_items)
        assert any(el.get("done") == "1" for el in tc_items)
        assert any(el.get("parentId") for el in tc_items)

        p_xml = ET.fromstring(zf.read("xl/persons/person.xml"))
        p_names = {el.get("displayName") for el in p_xml.findall(f".//{{{THREADED_NS}}}person")}
        assert {"Alice", "Bob"} <= p_names, p_names


def _verify_full_ods_archive(ods_path: Path) -> None:
    with zipfile.ZipFile(ods_path) as zf:
        root = ET.fromstring(zf.read("content.xml"))
        auto = root.find(f"{{{ODS_OFFICE_NS}}}automatic-styles")
        assert auto is not None
        text_styles = [
            el for el in auto
            if el.tag == f"{{{ODS_STYLE_NS}}}style" and el.get(f"{{{ODS_STYLE_NS}}}family") == "text"
        ]
        assert len(text_styles) >= 3, len(text_styles)
        # Verify explicit bold=False (fo:font-weight="normal") text style was emitted.
        has_normal_weight = any(
            tp.get(f"{{{ODS_FO_NS}}}font-weight") == "normal"
            for st in text_styles
            for tp in st.findall(f"{{{ODS_STYLE_NS}}}text-properties")
        )
        assert has_normal_weight, "Expected fo:font-weight='normal' in ODS automatic text styles"

        a_els = root.findall(f".//{{{ODS_TEXT_NS}}}a")
        hrefs = {el.get(f"{{{ODS_XLINK_NS}}}href") for el in a_els}
        assert {
            "https://example.com/docs",
            "mailto:qa@example.com",
            "#Sheet2.A1:B2",
            "\\\\fileserver\\share\\report.pdf",
            "#SummaryTarget",
        } <= hrefs, hrefs

        spans = root.findall(f".//{{{ODS_TEXT_NS}}}span")
        assert len(spans) >= 4, len(spans)

        anns = root.findall(f".//{{{ODS_OFFICE_NS}}}annotation")
        assert len(anns) == 3, len(anns)
        assert any(a.get(f"{{{ODS_OFFICE_NS}}}resolved") == "true" for a in anns)
        creators = {a.findtext(f"{{{ODS_DC_NS}}}creator") for a in anns}
        assert {"Alice", "Carol"} <= creators, creators


def qualify_xlsx_ods_full_roundtrip_and_xml(work: Path) -> dict:
    src_xlsx = work / "att-matrix-src.xlsx"
    wb_path = work / "att-matrix.dhwb"
    xlsx_out = work / "att-matrix-out.xlsx"
    ods_out = work / "att-matrix-out.ods"
    re_xlsx_path = work / "att-matrix-re-xlsx.dhwb"
    re_ods_path = work / "att-matrix-re-ods.dhwb"
    _build_full_matrix_source_xlsx(src_xlsx)

    svc = _start_service(work / "svc-att-rt", "att-full-rt")
    try:
        # Step 1: Import full-matrix source XLSX (verifying <si>/<is>, all 8 keys, bold: False, threaded fallback dedup).
        src_sum = svc.client.prepare_spreadsheet_file(src_xlsx, mode="formulas", local=True)
        assert src_sum["report_entries"] == [], src_sum["report_entries"]
        book = svc.client.open(wb_path, create=True)
        try:
            book.import_staged(src_sum, target="replace_empty")
            book.refresh()
            _assert_full_matrix_attachments(book, is_ods=False)

            # Step 2: Export to XLSX (0 report entries) and ODS (only expected sheet.comment flatten approximation).
            exp_xlsx = book.export_spreadsheet_file(xlsx_out, overwrite=True)
            assert exp_xlsx.get("report_entries", []) == [], exp_xlsx.get("report_entries")

            exp_ods = book.export_spreadsheet_file(ods_out, format="ods", overwrite=True)
            ods_exp_entries = exp_ods.get("report_entries", [])
            assert len(ods_exp_entries) == 1, ods_exp_entries
            assert ods_exp_entries[0]["category"] == "sheet.comment" and ods_exp_entries[0]["severity"] == "approximated", ods_exp_entries
        finally:
            book.close()

        # Step 3: Independent stdlib XML verification of both exported archives.
        _verify_full_xlsx_archive(xlsx_out)
        _verify_full_ods_archive(ods_out)

        # Step 4: Re-import exported XLSX (0 report entries) and assert full fidelity.
        sum_xlsx = svc.client.prepare_spreadsheet_file(xlsx_out, mode="formulas", local=True)
        assert sum_xlsx["report_entries"] == [], sum_xlsx["report_entries"]
        re_xlsx = svc.client.open(re_xlsx_path, create=True)
        try:
            re_xlsx.import_staged(sum_xlsx, target="replace_empty")
            re_xlsx.refresh()
            _assert_full_matrix_attachments(re_xlsx, is_ods=False)
        finally:
            re_xlsx.close()
        _check_sqlite_integrity(re_xlsx_path)

        # Step 5: Re-import exported ODS (0 report entries) and assert full fidelity.
        sum_ods = svc.client.prepare_spreadsheet_file(ods_out, mode="formulas", local=True)
        assert sum_ods["report_entries"] == [], sum_ods["report_entries"]
        re_ods = svc.client.open(re_ods_path, create=True)
        try:
            re_ods.import_staged(sum_ods, target="replace_empty")
            re_ods.refresh()
            _assert_full_matrix_attachments(re_ods, is_ods=True)
        finally:
            re_ods.close()
        _check_sqlite_integrity(re_ods_path)
    finally:
        peak = _effective_peak_bytes(svc.stop(), svc)

    _assert_rss_budget(peak, "xlsx-ods-full-roundtrip")
    return {
        "xlsx_export_report_entries": len(exp_xlsx.get("report_entries", [])),
        "xlsx_reimport_report_entries": len(sum_xlsx["report_entries"]),
        "ods_export_report_entries": len(ods_exp_entries),
        "ods_reimport_report_entries": len(sum_ods["report_entries"]),
        "peak_rss_mib": _mib(peak) if peak else None,
        "passed": True,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Excel Fidelity Increment 5 (v14 Cell Attachments) qualification driver")
    parser.add_argument("--repeats", type=int, default=3, help="Repeat count for max-bounds open/viewport benchmark")
    parser.add_argument(
        "--max-sheet1",
        type=int,
        default=MAX_ATTACHMENTS_PER_SHEET,
        help="Attachments placed on Sheet1 in max_bounds_attachments",
    )
    parser.add_argument(
        "--max-total",
        type=int,
        default=MAX_ATTACHMENTS_PER_WORKBOOK,
        help="Total attachments across 3 sheets in max_bounds_attachments",
    )
    parser.add_argument(
        "--stream-cells",
        type=int,
        default=50_000,
        help="Attached cells for XLSX streaming export + staged-apply re-import benchmark",
    )
    parser.add_argument(
        "--large-rows",
        type=int,
        default=50_000,
        help="Rows (x20 cols) for large_structure benchmark",
    )
    parser.add_argument(
        "--skip-timing-budgets",
        action="store_true",
        help="Skip strict wall-clock timing assertions (for single-sample CI smoke runs)",
    )
    parser.add_argument("--write-evidence", type=Path, help="Optional path to write JSON evidence report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="dh-qualify-5-") as td:
        work = Path(td)
        report = {
            "increment": "Excel Fidelity Increment 5 (Cell Attachments, Native Format v14)",
            "format_version": 14,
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
                "viewport_read_seconds": VIEWPORT_READ_BUDGET_SECONDS,
                "roundtrip_seconds": ROUNDTRIP_BUDGET_SECONDS,
                "service_rss_mib": round(SERVICE_MEMORY_TARGET / (1024 * 1024), 2),
            },
            "max_bounds_attachments": qualify_max_bounds_attachments(
                work,
                repeats=args.repeats,
                sheet1_count=args.max_sheet1,
                total_count=args.max_total,
                enforce_timing=not args.skip_timing_budgets,
            ),
            "streaming_roundtrip_50k": qualify_streaming_roundtrip_50k(work, attached_cells=args.stream_cells),
            "large_structure_1m": qualify_large_structure_1m(work, rows=args.large_rows, cols=20),
            "direct_sqlite_and_sigkill": qualify_direct_sqlite_and_sigkill(work),
            "xlsx_ods_full_roundtrip_and_xml": qualify_xlsx_ods_full_roundtrip_and_xml(work),
        }

    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.write_evidence:
        args.write_evidence.parent.mkdir(parents=True, exist_ok=True)
        args.write_evidence.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
