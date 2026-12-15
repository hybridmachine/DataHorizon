# SPDX-License-Identifier: GPL-3.0-only
"""Open requests own resources even before a workbook handle is published."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from datahorizon.client import APIError, Client
from datahorizon.engine import Workbook
from datahorizon.service import Service


class ServiceOpenLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "ready.dhwb"
        with closing(Workbook(self.path, create=True)) as book:
            book.mutate(dict(action="edit", operation_id="seed", expected_state=book.state(),
                             cells=[dict(row=1, col=1, source="4"), dict(row=1, col=2, source="=A1*3")]))
            self.assertEqual(book.read("Sheet1", dict(r1=1, c1=2, r2=1, c2=2))["cells"][0]["value"], 12)
        self.server = Service(staging_root=Path(temp.name) / "staging")
        self.client = Client(f"http://127.0.0.1:{self.server.server_port}", self.server.token)
        self.listener = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        self.listener.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.listener.join(5)
        self.server.server_close()

    def test_failed_index_preparation_releases_reservation_and_allows_reopen(self):
        with patch("datahorizon.engine.DependentsIndex", side_effect=sqlite3.OperationalError("read failed")):
            with self.assertRaises(APIError) as failure:
                self.client.open(self.path)
        self.assertEqual((failure.exception.status, failure.exception.body["code"]), (409, "STORAGE_ERROR"))
        self.assertFalse(self.server.workbooks)
        self.assertFalse(self.server._opening)
        self.assertFalse(self.server._path_locks)
        self.assertEqual(self.server._reserved_handles, 0)
        with closing(self.client.open(self.path)) as reopened:
            self.assertEqual(reopened.read(r1=1, c1=2, r2=1, c2=2)["cells"][0]["value"], 12)

    def test_shutdown_during_metadata_read_skips_worker_startup(self):
        entered, stopping = threading.Event(), threading.Event()
        info, close_jobs = Workbook.info, self.server.jobs.close

        def read_info(book):
            result = info(book)
            entered.set()
            if not stopping.wait(5):
                raise TimeoutError("Service never began shutdown")
            return result

        def drain_jobs():
            close_jobs()
            stopping.set()

        with (patch.object(Workbook, "info", read_info),
              patch.object(Workbook, "start_calculation_worker") as start,
              patch.object(self.server.jobs, "close", drain_jobs),
              ThreadPoolExecutor(1) as pool):
            opening = pool.submit(self.client.open, self.path)
            self.assertTrue(entered.wait(5))
            self.server.shutdown()
            self.server.server_close()
            with self.assertRaises(APIError) as failure:
                opening.result(timeout=5)
            self.assertEqual((failure.exception.status, failure.exception.body["code"]), (503, "SERVICE_STOPPING"))
            start.assert_not_called()
            self.assertFalse(self.server.workbooks)
            self.assertFalse(self.server._opening)
            self.assertEqual(self.server._reserved_handles, 0)

    def test_shutdown_waits_for_unpublished_worker_and_private_store_cleanup(self):
        entered, release, stopping = threading.Event(), threading.Event(), threading.Event()
        resources = []
        start = Workbook.start_calculation_worker
        close_jobs = self.server.jobs.close

        def pause(book):
            start(book)
            resources.append((book.db, book.worker.thread, Path(book._temp_store_dir)))
            entered.set()
            if not release.wait(10):
                raise TimeoutError("Open gate was never released")

        def drain_jobs():
            close_jobs()
            stopping.set()

        with (patch.object(Workbook, "start_calculation_worker", pause),
              patch.object(self.server.jobs, "close", drain_jobs),
              ThreadPoolExecutor(2) as pool):
            opening = pool.submit(self.client.open, self.path, readonly=True)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.server.workbooks, {})
                self.server.shutdown()
                closing_server = pool.submit(self.server.server_close)
                self.assertTrue(stopping.wait(5))
                with self.assertRaises(TimeoutError):
                    closing_server.result(timeout=.15)
            finally:
                release.set()
            closing_server.result(timeout=5)
            db, worker, store = resources[0]
            self.assertFalse(worker.is_alive())
            self.assertFalse(store.exists())
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")
            self.assertFalse(self.server._opening)
            self.assertEqual(self.server._reserved_handles, 0)
            self.assertFalse(self.server.workbooks)
            with self.assertRaises(APIError) as failure:
                opening.result(timeout=5)
            self.assertEqual((failure.exception.status, failure.exception.body["code"]), (503, "SERVICE_STOPPING"))
