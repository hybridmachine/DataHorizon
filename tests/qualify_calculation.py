# SPDX-License-Identifier: GPL-3.0-only
"""Stage 5 calculation capacity, crash-recovery, direct-edit, and overflow qualification driver.

Drives real HTTP LocalService processes through the Python SDK (MeasuredService) so wall time,
edit acknowledgement latency, peak service RSS (sampled + ru_maxrss), and file sizes reflect the
production client/service stack. Modeled on tests/qualify_large_structure.py.
"""

from __future__ import annotations

import argparse
from contextlib import closing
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from calculation_fixture import expected_value
from calculation_stage3_benchmark import _populate_fixture_store
from datahorizon.calculation_store import CalculationStore
from datahorizon.engine import STORED_FORMULA_LIMIT, Workbook
from qualify_large_interchange import MeasuredService, OPENING_BUDGET_SECONDS, SERVICE_MEMORY_TARGET

EDIT_ACK_BUDGET_MS = 100.0


def _loadavg():
    try:
        return [round(v, 3) for v in os.getloadavg()]
    except OSError:
        return None


def _check_sqlite_integrity(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",), f"integrity_check failed for {path}"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None, f"foreign_key_check failed for {path}"


def _seed_clean_fixture(path: Path, *, rows: int, prefix_rows: int = 0) -> dict:
    """Populate a fixture with complete verified results, precedents, digests, and zero pending roots."""
    meta = _populate_fixture_store(path, rows=rows, prefix_rows=prefix_rows)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM dh_calc_roots")
    meta["after_store_bytes"] = path.stat().st_size
    return meta


def _wait_until_complete(book, *, total_timeout: float = 240.0, **kwargs) -> dict:
    """Wait for calculation completion across bounded 25s /calculation/wait slices."""
    deadline = time.monotonic() + total_timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Calculation did not complete within {total_timeout}s")
        res = book.wait_for_calculation(timeout=min(25.0, remaining), **kwargs)
        if res.get("completed"):
            return res


def _run_chained_repeat(root: Path, template: Path, rows: int, repeat_index: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix=f"chained-{repeat_index}-") as directory:
        path = Path(directory) / "chained.dhwb"
        shutil.copyfile(template, path)
        svc = MeasuredService(path.parent / "tmp", f"chained-{repeat_index}")
        start_load = _loadavg()
        try:
            with svc.measure("open") as open_m:
                book = svc.client.open(path)
            calc_status = book.info["calculation_status"]
            open_verified = (not calc_status["verifying"]) and calc_status["pending_count"] == 0

            # Warm cached viewport must return stored values immediately without recalculation.
            with svc.measure("warm_cached_viewport") as warm_m:
                warm = book.read("Sheet1", 1, 1, min(rows, 32), 10, calculation="cached")
            warm_j = [c for c in warm["cells"] if c["col"] == 10]
            assert len(warm_j) == min(rows, 32), f"Expected {min(rows, 32)} col J cells, got {len(warm_j)}"
            if open_verified:
                for c in warm_j:
                    assert c["calculation"] == "current", f"Warm cached cell J{c['row']} not current: {c}"
                    assert c["value"] == expected_value(rows, "Sheet1", c["row"], 10)

            # Edit 1: top of running total (A1: 1 -> 10) while worker is idle.
            with svc.measure("edit1_ack") as edit1_m:
                book.set(1, 1, "10")
            edit1_ack_ms = edit1_m["seconds"] * 1000.0

            # Wait briefly for row 1 to be current so worker is actively working down the chain.
            wait_r1 = book.wait_for_calculation(timeout=30.0, sheet="Sheet1", r1=1, c1=10, r2=1, c2=10)
            assert wait_r1["completed"], wait_r1
            r1_cell = book.read("Sheet1", 1, 10, 1, 10, calculation="fresh")["cells"][0]
            assert r1_cell["value"] == 10, r1_cell

            # Edit 2: top of running total (A1: 10 -> 21) while worker is active.
            t_edit2 = time.monotonic()
            with svc.measure("edit2_ack") as edit2_m:
                book.set(1, 1, "21")
            edit2_ack_ms = edit2_m["seconds"] * 1000.0

            # First visible current value (J1 == 21).
            with svc.measure("first_visible") as first_m:
                w1 = book.wait_for_calculation(timeout=30.0, sheet="Sheet1", r1=1, c1=10, r2=1, c2=10)
                assert w1["completed"], w1
                j1 = book.read("Sheet1", 1, 10, 1, 10, calculation="fresh")["cells"][0]
                assert j1["calculation"] == "current" and j1["value"] == 21, j1
            first_visible_s = time.monotonic() - t_edit2

            # Whole-chain completion (J{rows} and Summary!A1:A3).
            with svc.measure("whole_chain") as chain_m:
                waited = _wait_until_complete(book, total_timeout=240.0)
                assert waited["completed"], waited
            whole_chain_s = time.monotonic() - t_edit2

            final_j = book.read("Sheet1", rows, 10, rows, 10, calculation="fresh")["cells"][0]
            expected_final = expected_value(rows, "Sheet1", rows, 10) + 20
            assert final_j["calculation"] == "current" and final_j["value"] == expected_final, (final_j, expected_final)

            summary = book.read("Summary", 1, 1, 3, 1, calculation="fresh")["cells"]
            by_row = {c["row"]: c["value"] for c in summary}
            assert by_row == {1: expected_final, 2: expected_final, 3: 0}, by_row

            book.close()
        finally:
            peak_rss_bytes = svc.stop()

        return {
            "repeat": repeat_index,
            "start_load": start_load,
            "open_s": round(open_m["seconds"], 4),
            "open_verified": open_verified,
            "warm_cached_viewport_ms": round(warm_m["seconds"] * 1000.0, 3),
            "edit1_ack_ms": round(edit1_ack_ms, 3),
            "edit2_ack_ms": round(edit2_ack_ms, 3),
            "first_visible_current_s": round(first_visible_s, 4),
            "whole_chain_completion_s": round(whole_chain_s, 4),
            "expected_final_j": expected_final,
            "service_lifetime_peak_rss_bytes": peak_rss_bytes,
            "service_lifetime_peak_rss_mib": round(peak_rss_bytes / (1024 * 1024), 2),
        }


def _run_sigkill_recovery(root: Path, template: Path, rows: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix="sigkill-") as directory:
        path = Path(directory) / "sigkill.dhwb"
        shutil.copyfile(template, path)

        # Start service 1, edit A1 -> 10, wait until worker commits >= 1 batch (J1==10) while J{rows} is still missing, then SIGKILL.
        svc1 = MeasuredService(path.parent / "tmp1", "sigkill-victim")
        try:
            book = svc1.client.open(path)
            book.set(1, 1, "10")
            with closing(sqlite3.connect(path)) as reader:
                store = CalculationStore(reader, "main")
                sheet_id = reader.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
                deadline = time.monotonic() + 60.0
                while time.monotonic() < deadline:
                    if store.result((sheet_id, 1, 10)) == (True, 10):
                        break
                    time.sleep(0.005)
                else:
                    raise TimeoutError("Worker did not publish first batch before SIGKILL")
            svc1.local.process.kill()
            svc1.local.process.wait(timeout=10)
        finally:
            victim_peak_rss = svc1.stop()

        _check_sqlite_integrity(path)
        with closing(sqlite3.connect(path)) as db:
            store = CalculationStore(db, "main")
            sheet_id = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            surviving = store.formula_count()
            last_done_before_reopen = store.result((sheet_id, rows, 10))[0]

        # Reopen in fresh service 2: assert zero stale current values on immediate cached read, then wait for completion.
        expected_base = expected_value(rows, "Sheet1", rows, 10)
        expected_final = expected_base + 9
        svc2 = MeasuredService(path.parent / "tmp2", "sigkill-recovery")
        try:
            t0 = time.monotonic()
            with svc2.measure("reopen") as reopen_m:
                book2 = svc2.client.open(path)
            top_cached = book2.read("Sheet1", 1, 10, min(rows, 32), 10, calculation="cached")["cells"]
            for c in top_cached:
                if c["calculation"] == "current":
                    assert c["value"] == expected_value(rows, "Sheet1", c["row"], 10) + 9, f"Stale top cell: {c}"
            tail_start = max(1, rows - 15)
            tail_cached = book2.read("Sheet1", tail_start, 10, rows, 10, calculation="cached")["cells"]
            for c in tail_cached:
                if c["calculation"] == "current":
                    assert c["value"] == expected_value(rows, "Sheet1", c["row"], 10) + 9, f"Stale tail cell: {c}"

            with svc2.measure("recover_complete"):
                waited = _wait_until_complete(book2, total_timeout=240.0)
                assert waited["completed"], waited
            open_to_complete_s = time.monotonic() - t0

            final_j = book2.read("Sheet1", rows, 10, rows, 10, calculation="fresh")["cells"][0]
            assert final_j["calculation"] == "current" and final_j["value"] == expected_final, (final_j, expected_final)
            summary = {c["row"]: c["value"] for c in book2.read("Summary", 1, 1, 3, 1, calculation="fresh")["cells"]}
            assert summary == {1: expected_final, 2: expected_final, 3: 0}, summary
            book2.close()
        finally:
            recovery_peak_rss = svc2.stop()

        return {
            "rows": rows,
            "results_surviving_kill": surviving,
            "last_row_already_done_before_reopen": last_done_before_reopen,
            "reopen_s": round(reopen_m["seconds"], 4),
            "open_to_complete_s": round(open_to_complete_s, 4),
            "last_row_value": expected_final,
            "victim_peak_rss_bytes": victim_peak_rss,
            "recovery_peak_rss_bytes": recovery_peak_rss,
            "recovery_peak_rss_mib": round(recovery_peak_rss / (1024 * 1024), 2),
        }


def _run_direct_edit_1m(root: Path, template: Path, rows: int) -> dict:
    """Direct SQLite edit to the final block (A{rows}) while closed: unaffected blocks stay current."""
    with tempfile.TemporaryDirectory(dir=root, prefix="direct1m-") as directory:
        path = Path(directory) / "direct1m.dhwb"
        shutil.copyfile(template, path)

        old_a_last = rows % 97
        delta = 50
        new_a_last = old_a_last + delta
        with closing(sqlite3.connect(path)) as db, db:
            sheet_id = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
            db.execute("UPDATE cells SET source=? WHERE sheet_id=? AND row=? AND col=1", (str(new_a_last), sheet_id, rows))

        svc = MeasuredService(path.parent / "tmp", "direct1m")
        try:
            with svc.measure("reopen") as reopen_m:
                book = svc.client.open(path)
            # Check unaffected early and middle blocks are immediately current (not invalidated).
            unaffected_checked = 0
            sample_rows = [1]
            if rows > 200:
                sample_rows.append(rows // 2)
            for start_r in sample_rows:
                end_r = min(start_r + 9, max(1, rows - 64))
                if end_r < start_r:
                    continue
                cached = book.read("Sheet1", start_r, 10, end_r, 10, calculation="cached")["cells"]
                for c in cached:
                    assert c["calculation"] == "current", f"Unaffected block cell J{c['row']} was invalidated: {c}"
                    assert c["value"] == expected_value(rows, "Sheet1", c["row"], 10), c
                    unaffected_checked += 1

            # Affected last cell must not serve stale old value as current.
            last_cached = book.read("Sheet1", rows, 10, rows, 10, calculation="cached")["cells"][0]
            expected_final = expected_value(rows, "Sheet1", rows, 10) + delta
            if last_cached["calculation"] == "current":
                assert last_cached["value"] == expected_final, f"Stale last cell served current: {last_cached}"

            with svc.measure("wait_affected") as wait_m:
                waited = _wait_until_complete(book, total_timeout=60.0)
                assert waited["completed"], waited

            final_j = book.read("Sheet1", rows, 10, rows, 10, calculation="fresh")["cells"][0]
            assert final_j["calculation"] == "current" and final_j["value"] == expected_final, (final_j, expected_final)
            summary = {c["row"]: c["value"] for c in book.read("Summary", 1, 1, 3, 1, calculation="fresh")["cells"]}
            assert summary == {1: expected_final, 2: expected_final, 3: 0}, summary
            book.close()
        finally:
            peak_rss = svc.stop()

        return {
            "rows": rows,
            "edited_row": rows,
            "reopen_s": round(reopen_m["seconds"], 4),
            "wait_affected_s": round(wait_m["seconds"], 4),
            "unaffected_cells_verified_current": unaffected_checked,
            "expected_final_j": expected_final,
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": round(peak_rss / (1024 * 1024), 2),
        }


def _run_structural_recalc(root: Path, template: Path, rows: int) -> dict:
    """Insert 1 row at row 2 (using large structural path if required) and verify full background recalc."""
    with tempfile.TemporaryDirectory(dir=root, prefix="struct-") as directory:
        path = Path(directory) / "struct.dhwb"
        shutil.copyfile(template, path)
        svc = MeasuredService(path.parent / "tmp", "structural-recalc")
        try:
            book = svc.client.open(path)
            with svc.measure("rows_insert") as insert_m:
                receipt = book.apply("rows_insert", "Sheet1", start=2, count=1, confirm_large_structure=True)
            assert receipt["outcome"] == "committed", receipt

            with svc.measure("wait_recalc") as recalc_m:
                waited = _wait_until_complete(book, total_timeout=240.0)
                assert waited["completed"], waited

            expected_final = expected_value(rows, "Sheet1", rows, 10)
            final_j = book.read("Sheet1", rows + 1, 10, rows + 1, 10, calculation="fresh")["cells"][0]
            assert final_j["calculation"] == "current" and final_j["value"] == expected_final, (final_j, expected_final)
            summary = {c["row"]: c["value"] for c in book.read("Summary", 1, 1, 3, 1, calculation="fresh")["cells"]}
            assert summary == {1: expected_final, 2: expected_final, 3: 0}, summary
            book.close()
        finally:
            peak_rss = svc.stop()

        return {
            "rows": rows,
            "rows_insert_s": round(insert_m["seconds"], 4),
            "recalc_completion_s": round(recalc_m["seconds"], 4),
            "expected_final_j": expected_final,
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": round(peak_rss / (1024 * 1024), 2),
        }


def _run_prefix_sum(root: Path, prefix_rows: int) -> dict:
    with tempfile.TemporaryDirectory(dir=root, prefix="prefix-") as directory:
        path = Path(directory) / "prefix.dhwb"
        meta = _seed_clean_fixture(path, rows=prefix_rows, prefix_rows=prefix_rows)
        svc = MeasuredService(path.parent / "tmp", "prefix-sum")
        try:
            with svc.measure("open") as open_m:
                book = svc.client.open(path)
            t_edit = time.monotonic()
            with svc.measure("edit_ack") as edit_m:
                book.set(1, 1, "10")
            with svc.measure("first_visible"):
                w1 = book.wait_for_calculation(timeout=30.0, sheet="Sheet1", r1=1, c1=11, r2=1, c2=11)
                assert w1["completed"], w1
            first_visible_s = time.monotonic() - t_edit
            with svc.measure("whole_column"):
                waited = _wait_until_complete(book, total_timeout=240.0)
                assert waited["completed"], waited
            whole_s = time.monotonic() - t_edit

            expected_last = expected_value(prefix_rows, "Sheet1", prefix_rows, 11) + 9
            last_k = book.read("Sheet1", prefix_rows, 11, prefix_rows, 11, calculation="fresh")["cells"][0]
            assert last_k["calculation"] == "current" and last_k["value"] == expected_last, (last_k, expected_last)
            book.close()
        finally:
            peak_rss = svc.stop()

        return {
            "rows": prefix_rows,
            "formula_count": meta["formula_count"],
            "file_bytes": meta["after_store_bytes"],
            "open_s": round(open_m["seconds"], 4),
            "edit_ack_ms": round(edit_m["seconds"] * 1000.0, 3),
            "first_visible_current_s": round(first_visible_s, 4),
            "whole_column_completion_s": round(whole_s, 4),
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": round(peak_rss / (1024 * 1024), 2),
        }


def _run_overflow_workload(root: Path, overflow_rows: int) -> dict:
    """Exercise >STORED_FORMULA_LIMIT linked formulas through LocalService with zero stuck pending cells."""
    with tempfile.TemporaryDirectory(dir=root, prefix="overflow-") as directory:
        path = Path(directory) / "overflow.dhwb"
        book_init = Workbook(path, create=True)
        try:
            sheet_id = book_init.sheet("Sheet1")
            book_init.db.execute("BEGIN")
            book_init.db.execute(
                "INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,1,1,'7','number')",
                (sheet_id,),
            )
            book_init.db.executemany(
                "INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,2,?,'formula')",
                ((sheet_id, row, f"=A1+{row}") for row in range(1, overflow_rows + 1)),
            )
            book_init.db.execute("COMMIT")
        finally:
            book_init.close()

        svc = MeasuredService(path.parent / "tmp", "overflow")
        try:
            with svc.measure("open") as open_m:
                book = svc.client.open(path)
            with svc.measure("initial_wait") as wait1_m:
                w1 = _wait_until_complete(book, total_timeout=240.0)
            assert w1["completed"], w1
            st1 = w1["calculation_status"]
            assert st1["pending_count"] == 0, st1
            if overflow_rows > STORED_FORMULA_LIMIT:
                assert st1["index_cap_reached"] is True, st1

            # Read an indexed cell and an overflow cell past STORED_FORMULA_LIMIT.
            low = book.read("Sheet1", 10, 2, 10, 2, calculation="fresh")["cells"][0]
            high = book.read("Sheet1", overflow_rows, 2, overflow_rows, 2, calculation="fresh")["cells"][0]
            assert low["calculation"] == "current" and low["value"] == 17, low
            assert high["calculation"] == "current" and high["value"] == 7 + overflow_rows, high

            # Edit A1 -> 20 and verify both indexed and overflow cells update cleanly.
            with svc.measure("edit_ack") as edit_m:
                book.set(1, 1, "20")
            with svc.measure("post_edit_wait") as wait2_m:
                w2 = _wait_until_complete(book, total_timeout=240.0)
            assert w2["completed"], w2
            assert w2["calculation_status"]["pending_count"] == 0, w2

            low2 = book.read("Sheet1", 10, 2, 10, 2, calculation="fresh")["cells"][0]
            high2 = book.read("Sheet1", overflow_rows, 2, overflow_rows, 2, calculation="fresh")["cells"][0]
            assert low2["calculation"] == "current" and low2["value"] == 30, low2
            assert high2["calculation"] == "current" and high2["value"] == 20 + overflow_rows, high2
            book.close()
        finally:
            peak_rss = svc.stop()

        return {
            "formulas": overflow_rows,
            "stored_formula_limit": STORED_FORMULA_LIMIT,
            "index_cap_reached": st1["index_cap_reached"],
            "indexed_formulas": st1["indexed_formulas"],
            "open_s": round(open_m["seconds"], 4),
            "initial_wait_s": round(wait1_m["seconds"], 4),
            "edit_ack_ms": round(edit_m["seconds"] * 1000.0, 3),
            "post_edit_wait_s": round(wait2_m["seconds"], 4),
            "service_lifetime_peak_rss_bytes": peak_rss,
            "service_lifetime_peak_rss_mib": round(peak_rss / (1024 * 1024), 2),
        }


def run_qualification(*, rows: int, repeats: int, prefix_rows: int, overflow_rows: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="dh-qualify-calc-") as tmp_str:
        root = Path(tmp_str)
        template = root / "template.dhwb"
        seed_start = time.monotonic()
        seed_meta = _seed_clean_fixture(template, rows=rows, prefix_rows=0)
        seed_s = time.monotonic() - seed_start
        v9_growth_bytes = seed_meta["after_store_bytes"] - seed_meta["before_store_bytes"]
        v9_growth_pct = (v9_growth_bytes / seed_meta["before_store_bytes"] * 100.0) if seed_meta["before_store_bytes"] else 0.0

        chained_samples = [_run_chained_repeat(root, template, rows, idx + 1) for idx in range(repeats)]
        sigkill_result = _run_sigkill_recovery(root, template, rows)
        direct_result = _run_direct_edit_1m(root, template, rows)
        structural_result = _run_structural_recalc(root, template, rows)
        prefix_result = _run_prefix_sum(root, prefix_rows)
        overflow_result = _run_overflow_workload(root, overflow_rows)

        chained_summary = {
            "repeats": repeats,
            "open_verified_passes": sum(1 for s in chained_samples if s["open_verified"]),
            "open_s_median": round(statistics.median(s["open_s"] for s in chained_samples), 4),
            "warm_cached_viewport_ms_median": round(statistics.median(s["warm_cached_viewport_ms"] for s in chained_samples), 3),
            "edit1_ack_ms_median": round(statistics.median(s["edit1_ack_ms"] for s in chained_samples), 3),
            "edit2_ack_ms_median": round(statistics.median(s["edit2_ack_ms"] for s in chained_samples), 3),
            "first_visible_current_s_median": round(statistics.median(s["first_visible_current_s"] for s in chained_samples), 4),
            "whole_chain_completion_s_median": round(statistics.median(s["whole_chain_completion_s"] for s in chained_samples), 4),
            "service_peak_rss_mib_median": round(statistics.median(s["service_lifetime_peak_rss_mib"] for s in chained_samples), 2),
            "service_peak_rss_mib_max": max(s["service_lifetime_peak_rss_mib"] for s in chained_samples),
        }

        all_rss_bytes = [
            *(s["service_lifetime_peak_rss_bytes"] for s in chained_samples),
            sigkill_result["recovery_peak_rss_bytes"],
            direct_result["service_lifetime_peak_rss_bytes"],
            structural_result["service_lifetime_peak_rss_bytes"],
            prefix_result["service_lifetime_peak_rss_bytes"],
            overflow_result["service_lifetime_peak_rss_bytes"],
        ]
        budgets = {
            "open_budget_s": OPENING_BUDGET_SECONDS,
            "open_within_budget": chained_summary["open_s_median"] <= OPENING_BUDGET_SECONDS,
            "edit_ack_budget_ms": EDIT_ACK_BUDGET_MS,
            "edit1_within_budget": chained_summary["edit1_ack_ms_median"] <= EDIT_ACK_BUDGET_MS,
            "edit2_within_budget": chained_summary["edit2_ack_ms_median"] <= EDIT_ACK_BUDGET_MS,
            "service_rss_budget_mib": SERVICE_MEMORY_TARGET / (1024 * 1024),
            "max_service_rss_mib": round(max(all_rss_bytes) / (1024 * 1024), 2),
            "all_rss_within_budget": max(all_rss_bytes) <= SERVICE_MEMORY_TARGET,
        }

        return {
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "milestone": "Calculation Stage 5 (Full Qualification)",
            "host": {
                "platform": platform.platform(),
                "machine": platform.machine(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "end_load": _loadavg(),
                "os_cache_state": "warm/uncontrolled",
            },
            "fixture": {
                "rows": rows,
                "cells": rows * 10 + 3,
                "formula_count": seed_meta["formula_count"],
                "before_store_bytes": seed_meta["before_store_bytes"],
                "after_store_bytes": seed_meta["after_store_bytes"],
                "v9_growth_bytes": v9_growth_bytes,
                "v9_growth_pct": round(v9_growth_pct, 2),
                "seed_s": round(seed_s, 3),
            },
            "budgets": budgets,
            "chained_acceptance": {"summary": chained_summary, "samples": chained_samples},
            "sigkill_recovery": sigkill_result,
            "direct_edit_closed": direct_result,
            "structural_recalc": structural_result,
            "expanding_prefix_sum": prefix_result,
            "overflow_above_cap": overflow_result,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--prefix-rows", type=int, default=2_000)
    parser.add_argument("--overflow-rows", type=int, default=150_000)
    parser.add_argument("--output", type=Path, help="Optional JSON evidence output path.")
    args = parser.parse_args()
    if args.rows < 10 or args.repeats < 1 or args.prefix_rows < 10 or args.overflow_rows < 10:
        parser.error("Counts must be positive (>=10 for row counts, >=1 for repeats)")

    result = run_qualification(
        rows=args.rows,
        repeats=args.repeats,
        prefix_rows=args.prefix_rows,
        overflow_rows=args.overflow_rows,
    )
    payload = json.dumps(result, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)

    budgets = result["budgets"]
    ok = (
        budgets["open_within_budget"]
        and budgets["edit1_within_budget"]
        and budgets["edit2_within_budget"]
        and budgets["all_rss_within_budget"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
