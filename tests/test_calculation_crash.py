# SPDX-License-Identifier: GPL-3.0-only
"""Crash-recovery tests killing child Workbook and HTTP Service processes with SIGKILL at store/worker boundaries."""

from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from datahorizon import calculation_worker, engine
from datahorizon.calculation_store import CalculationStore
from datahorizon.calculation_worker import CalculationWorker
from datahorizon.client import Client, LocalService
from datahorizon.engine import Workbook
from datahorizon.service import Service
from test_calculation_differential import assert_book_matches_oracle


def _seed_crash_workbook(path: Path) -> str:
    """Create a workbook with chains, ranges, cross-sheet refs, and stored results."""
    book = Workbook(path, create=True)
    try:
        def apply(action="edit", **args):
            return book.mutate(dict(action=action, operation_id=str(uuid.uuid4()), expected_state=book.state(), **args))

        apply("sheet_add", name="Sheet2")
        apply(sheet="Sheet1", cells=[
            dict(row=1, col=1, source="2"),
            dict(row=2, col=1, source="3"),
            dict(row=3, col=1, source="4"),
            *[dict(row=row, col=2, source=f"=A1+{row}") for row in range(1, 11)],
            dict(row=1, col=3, source="=SUM(B1:B10)"),
            dict(row=65, col=1, source="=7+8"),
        ])
        apply(sheet="Sheet2", cells=[
            dict(row=1, col=1, source="=Sheet1!C1*2"),
            dict(row=2, col=1, source="=Sheet1!A65+1"),
        ])
        book.read("Sheet1", dict(r1=1, c1=1, r2=65, c2=3))
        book.read("Sheet2", dict(r1=1, c1=1, r2=2, c2=1))
        return book.sheet("Sheet1")
    finally:
        book.close()


def _run_child(point: str, path: Path) -> None:
    """Execute one crash point inside a child process and SIGKILL self at the named boundary."""
    assert hasattr(signal, "SIGKILL")
    sigkill = signal.SIGKILL

    if point == "before_commit":
        book = Workbook(path)
        real_verify = book.verify_file
        calls = 0

        def kill_before_commit():
            nonlocal calls
            real_verify()
            calls += 1
            # mutate calls verify_file at start, inside refresh, and right before COMMIT.
            # Trigger on the call when db is in an active write transaction with changes written.
            if book.db.in_transaction and book.changes:
                os.kill(os.getpid(), sigkill)

        book.verify_file = kill_before_commit
        book.mutate(dict(
            action="edit",
            operation_id=str(uuid.uuid4()),
            expected_state=book.state(),
            sheet="Sheet1",
            cells=[dict(row=1, col=1, source="99")],
        ))

    elif point == "during_result_write":
        book = Workbook(path)
        book.mutate(dict(
            action="edit",
            operation_id=str(uuid.uuid4()),
            expected_state=book.state(),
            sheet="Sheet1",
            cells=[dict(row=1, col=1, source="11")],
        ))
        real_write = CalculationStore.write

        def kill_during_write(store_self, items):
            real_write(store_self, items)
            os.kill(os.getpid(), sigkill)

        with patch.object(CalculationStore, "write", kill_during_write):
            book.read("Sheet1", dict(r1=1, c1=1, r2=10, c2=3))

    elif point == "between_slices":
        book = Workbook(path)
        with patch.object(engine, "DELETE_SLICE", 2):
            book.mutate(dict(
                action="edit",
                operation_id=str(uuid.uuid4()),
                expected_state=book.state(),
                sheet="Sheet1",
                cells=[dict(row=1, col=1, source="25")],
            ))
            # First slice committed (2 deleted), root and remaining dependents are on disk.
            # Kill during the second slice right after delete_results and before COMMIT.
            real_delete = CalculationStore.delete_results

            def kill_in_second_slice(store_self, keys):
                real_delete(store_self, keys)
                os.kill(os.getpid(), sigkill)

            with patch.object(CalculationStore, "delete_results", kill_in_second_slice):
                book.info()

    elif point == "during_open_compare":
        # Direct edit happened before this child started; kill mid-repair inside apply_verdict before COMMIT.
        real_apply = engine.apply_verdict

        def kill_in_apply(store, db, verdict):
            real_apply(store, db, verdict)
            os.kill(os.getpid(), sigkill)

        with patch.object(engine, "apply_verdict", kill_in_apply):
            Workbook(path)

    elif point in ("service_worker_publish", "service_worker_resume_publish", "service_concurrent_export"):
        with tempfile.TemporaryDirectory(prefix="dh-crash-svc-", dir=path.parent) as svc_tmp:
            service = Service(staging_root=Path(svc_tmp) / "staging")
            thread = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            real_publish = CalculationWorker.publish
            kill_after = int(os.environ.get("DH_KILL_AFTER_BATCHES", "1"))
            published = {"count": 0}
            export_entered = threading.Event()
            real_read_wb = Workbook.read_workbook

            def track_export(book_self, *args, **kwargs):
                export_entered.set()
                return real_read_wb(book_self, *args, **kwargs)

            def kill_on_publish(worker_self, state, batch, digests):
                ok = real_publish(worker_self, state, batch, digests)
                if ok and batch:
                    published["count"] += 1
                    if point == "service_concurrent_export":
                        export_entered.wait(timeout=2.0)
                    if published["count"] >= kill_after:
                        os.kill(os.getpid(), sigkill)
                return ok

            with (
                patch.object(calculation_worker, "BATCH_RESULTS", 32),
                patch.object(CalculationWorker, "publish", kill_on_publish),
                patch.object(Workbook, "read_workbook", track_export),
            ):
                book = client.open(path)
                if point == "service_worker_publish":
                    book.set(1, 1, os.environ.get("DH_NEW_A1", "100"))
                elif point == "service_concurrent_export":
                    book.set(1, 1, os.environ.get("DH_NEW_A1", "55"))

                    def run_export():
                        try:
                            book.export_spreadsheet("xlsx", scope="workbook", mode="values")
                        except Exception:
                            pass

                    threading.Thread(target=run_export, daemon=True).start()
                # Wait for the worker thread to hit SIGKILL.
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    time.sleep(0.05)

    elif point == "service_open_verify":
        with tempfile.TemporaryDirectory(prefix="dh-crash-svc-", dir=path.parent) as svc_tmp:
            service = Service(staging_root=Path(svc_tmp) / "staging")
            thread = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            real_apply = engine.apply_verdict

            def kill_in_apply(store, db, verdict):
                real_apply(store, db, verdict)
                os.kill(os.getpid(), sigkill)

            with patch.object(engine, "apply_verdict", kill_in_apply):
                client.open(path)

    else:
        raise ValueError(f"Unknown crash point: {point}")

    raise RuntimeError(f"Child did not hit crash point {point}")


def _seed_chain_workbook(path: Path, rows: int = 320) -> str:
    """Create a workbook with a multi-batch running total chain warmed via LocalService."""
    with LocalService() as client, client.open(path, create=True) as book:
        cells = [{"row": 1, "col": 1, "source": "1"}, {"row": 1, "col": 2, "source": "=A1"}]
        cells.extend({"row": r, "col": 2, "source": f"=B{r - 1}+1"} for r in range(2, rows + 1))
        book.apply("edit", "Sheet1", cells=cells)
        assert book.wait_for_calculation(timeout=15.0)["completed"]
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]


def _check_sqlite_integrity(test_case: unittest.TestCase, path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        test_case.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
        test_case.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())


@unittest.skipUnless(hasattr(signal, "SIGKILL"), "SIGKILL is unavailable on this platform")
class CalculationCrashTests(unittest.TestCase):
    def _spawn_crash_child(self, point: str, path: Path, extra_env: dict[str, str] | None = None) -> None:
        env = {
            **os.environ,
            "PYTHONPATH": f"{ROOT / 'service'}{os.pathsep}{ROOT / 'tests'}",
            "DH_CRASH_POINT": point,
            "DH_CRASH_PATH": str(path),
            **(extra_env or {}),
        }
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--child"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            -signal.SIGKILL,
            f"Expected SIGKILL for {point}, got rc={proc.returncode}, stderr={proc.stderr}",
        )

    def _verify_service_recovery(self, path: Path, rows: int, expected_a1: int, *, label: str) -> None:
        _check_sqlite_integrity(self, path)
        clock_dt = datetime(2025, 6, 15, 12, 0, 0)
        with LocalService() as client, client.open(path) as book:
            # Immediate cached read must never label a stale value as current.
            cached = book.read("Sheet1", 1, 2, rows, 2, calculation="cached")["cells"]
            for cell in cached:
                if cell["calculation"] == "current":
                    self.assertEqual(
                        cell["value"],
                        expected_a1 + cell["row"] - 1,
                        f"{label}: stale cached current value at row {cell['row']}",
                    )
            waited = book.wait_for_calculation(timeout=15.0)
            self.assertTrue(waited["completed"], f"{label}: worker did not complete recovery")
            fresh = book.read("Sheet1", 1, 2, rows, 2, calculation="fresh")["cells"]
            self.assertEqual(len(fresh), rows)
            self.assertEqual(fresh[-1]["value"], expected_a1 + rows - 1)
        reopened = Workbook(path)
        try:
            assert_book_matches_oracle(self, reopened, path, clock_dt, label=label)
        finally:
            reopened.close()

    def _exercise_crash(self, point: str, *, pre_direct_edit: bool = False):
        clock_dt = datetime(2025, 6, 15, 12, 0, 0)
        with tempfile.TemporaryDirectory(prefix=f"dh-crash-{point}-") as temp:
            path = Path(temp) / f"{point}.dhwb"
            sheet1 = _seed_crash_workbook(path)
            if pre_direct_edit:
                with closing(sqlite3.connect(path)) as direct, direct:
                    direct.execute("UPDATE cells SET source='77' WHERE sheet_id=? AND row=1 AND col=1", (sheet1,))

            self._spawn_crash_child(point, path)
            _check_sqlite_integrity(self, path)

            reopened = Workbook(path)
            try:
                assert_book_matches_oracle(self, reopened, path, clock_dt, label=f"crash={point}")
            finally:
                reopened.close()

    def test_kill_during_edit_before_commit(self):
        self._exercise_crash("before_commit")

    def test_kill_inside_result_write(self):
        self._exercise_crash("during_result_write")

    def test_kill_between_two_deletion_slices(self):
        self._exercise_crash("between_slices")

    def test_kill_during_opening_comparison(self):
        self._exercise_crash("during_open_compare", pre_direct_edit=True)

    def test_service_kill_during_active_worker_publication(self):
        rows = 320
        with tempfile.TemporaryDirectory(prefix="dh-crash-svc-worker-") as temp:
            path = Path(temp) / "worker.dhwb"
            _seed_chain_workbook(path, rows=rows)
            self._spawn_crash_child("service_worker_publish", path, {"DH_NEW_A1": "100", "DH_KILL_AFTER_BATCHES": "1"})
            self._verify_service_recovery(path, rows, 100, label="service_worker_publish")

    def test_service_kill_during_open_verification_after_direct_edit(self):
        rows = 160
        with tempfile.TemporaryDirectory(prefix="dh-crash-svc-open-") as temp:
            path = Path(temp) / "open_verify.dhwb"
            sheet_id = _seed_chain_workbook(path, rows=rows)
            with closing(sqlite3.connect(path)) as direct, direct:
                direct.execute("UPDATE cells SET source='77' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))
            self._spawn_crash_child("service_open_verify", path)
            self._verify_service_recovery(path, rows, 77, label="service_open_verify")

    def test_service_kill_during_concurrent_values_export_and_worker(self):
        rows = 320
        with tempfile.TemporaryDirectory(prefix="dh-crash-svc-export-") as temp:
            path = Path(temp) / "export_kill.dhwb"
            _seed_chain_workbook(path, rows=rows)
            self._spawn_crash_child("service_concurrent_export", path, {"DH_NEW_A1": "55", "DH_KILL_AFTER_BATCHES": "1"})
            self._verify_service_recovery(path, rows, 55, label="service_concurrent_export")
            with LocalService() as client, client.open(path) as book:
                self.assertTrue(book.wait_for_calculation(timeout=10.0)["completed"])
                exported = book.export_spreadsheet("xlsx", scope="workbook", mode="values")
                self.assertTrue(exported["file_base64"])

    def test_service_consecutive_double_kill_during_worker_recovery(self):
        rows = 320
        with tempfile.TemporaryDirectory(prefix="dh-crash-svc-double-") as temp:
            path = Path(temp) / "double_kill.dhwb"
            _seed_chain_workbook(path, rows=rows)
            # First SIGKILL after batch 1 of the edit's recalculation.
            self._spawn_crash_child("service_worker_publish", path, {"DH_NEW_A1": "200", "DH_KILL_AFTER_BATCHES": "1"})
            _check_sqlite_integrity(self, path)
            # Second SIGKILL during recovery after reopening with no new edits.
            self._spawn_crash_child("service_worker_resume_publish", path, {"DH_KILL_AFTER_BATCHES": "1"})
            self._verify_service_recovery(path, rows, 200, label="service_double_kill")


if __name__ == "__main__":
    if "--child" in sys.argv:
        _run_child(os.environ["DH_CRASH_POINT"], Path(os.environ["DH_CRASH_PATH"]))
    else:
        unittest.main()
