# SPDX-License-Identifier: GPL-3.0-only
import base64
import io
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

from datahorizon import calculation_worker
from datahorizon.client import APIError, Client, LocalService
from datahorizon.engine import EngineError, Workbook
from datahorizon.service import Service


class CalculationConsumerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "consumers.dhwb")

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_book(self):
        book = Workbook(self.path, create=True)
        book.start_calculation_worker()
        book.mutate({
            "action": "edit",
            "operation_id": "seed",
            "expected_state": book.state(),
            "sheet": "Sheet1",
            "cells": [
                {"row": 1, "col": 1, "source": "Item"},
                {"row": 1, "col": 2, "source": "Amount"},
                {"row": 2, "col": 1, "source": "Alpha"},
                {"row": 2, "col": 2, "source": "10"},
                {"row": 3, "col": 1, "source": "Beta"},
                {"row": 3, "col": 2, "source": "=B2*2"},
                {"row": 4, "col": 1, "source": "Gamma"},
                {"row": 4, "col": 2, "source": "=B3+5"},
            ],
        })
        self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
        return book

    def _install_one_shot_edit_hook(self, book, new_b2: str):
        fired = {"count": 0}

        def hook():
            if fired["count"] == 0:
                fired["count"] += 1
                book.mutate({
                    "action": "edit",
                    "operation_id": f"barrier-{uuid.uuid4().hex}",
                    "expected_state": book.state(),
                    "sheet": "Sheet1",
                    "cells": [{"row": 2, "col": 2, "source": new_b2}],
                })

        book._before_pin_hook = hook
        return fired

    def test_barrier_retry_returns_coherent_post_edit_values_without_expected_state(self):
        book = self._seed_book()
        try:
            # 1. summary: B2 changes 10 -> 100 right between wait and pin (B3=200, B4=205, sum=505).
            fired = self._install_one_shot_edit_hook(book, "100")
            try:
                summary = book.summary("Sheet1", {"r1": 2, "c1": 2, "r2": 4, "c2": 2})
            finally:
                book._before_pin_hook = None
            self.assertEqual(fired["count"], 1)
            self.assertEqual(summary["sum"], 505.0)
            self.assertEqual(summary["numeric_count"], 3)

            # 2. list_view: B2 changes 100 -> 50 (B3=100, B4=105); filter >= 100 must match rows 3 and 4 only.
            fired = self._install_one_shot_edit_hook(book, "50")
            try:
                view = book.list_view("Sheet1", {
                    "r1": 1, "c1": 1, "r2": 4, "c2": 2, "header": True,
                    "filters": [{"col": 2, "op": ">=", "value": 100}],
                    "sort": [{"col": 2, "descending": True}],
                })
            finally:
                book._before_pin_hook = None
            self.assertEqual(fired["count"], 1)
            self.assertEqual(view["rows"], [1, 4, 3])

            # 3. find(field="display"): B2 changes 50 -> 30 (B3=60, B4=65); searching "65" finds B4.
            fired = self._install_one_shot_edit_hook(book, "30")
            try:
                found = book.find("Sheet1", {
                    "r1": 1, "c1": 1, "r2": 4, "c2": 2, "field": "display", "needle": "65",
                })
            finally:
                book._before_pin_hook = None
            self.assertEqual(fired["count"], 1)
            self.assertEqual([(m["row"], m["col"], m["text"]) for m in found["matches"]], [(4, 2, "65")])

            # 4. csv_export: B2 changes 30 -> 7 (B3=14, B4=19); CSV must contain 7, 14, 19 coherently.
            fired = self._install_one_shot_edit_hook(book, "7")
            try:
                exported = book.csv_export("Sheet1", {"r1": 2, "c1": 2, "r2": 4, "c2": 2})
            finally:
                book._before_pin_hook = None
            self.assertEqual(fired["count"], 1)
            self.assertEqual(exported["csv"].splitlines(), ["7", "14", "19"])

            # 5. read_workbook(require_values=True): B2 changes 7 -> 11 (B3=22, B4=27).
            fired = self._install_one_shot_edit_hook(book, "11")
            try:
                wb = book.read_workbook(require_values=True)
            finally:
                book._before_pin_hook = None
            self.assertEqual(fired["count"], 1)
            by_pos = {(c["row"], c["col"]): c for c in wb["sheets"][0]["cells"]}
            self.assertEqual((by_pos[(2, 2)]["value"], by_pos[(3, 2)]["value"], by_pos[(4, 2)]["value"]), (11, 22, 27))
        finally:
            book.close()

    def test_barrier_with_expected_state_reports_stale_across_consumers(self):
        book = self._seed_book()
        try:
            # 1. list_values with expected_state -> 409 STALE_STATE.
            st = book.state()
            self._install_one_shot_edit_hook(book, "20")
            try:
                with self.assertRaises(EngineError) as ctx:
                    book.list_values("Sheet1", {"r1": 1, "c1": 1, "r2": 4, "c2": 2, "expected_state": st})
                self.assertEqual(ctx.exception.status, 409)
                self.assertEqual(ctx.exception.body["code"], "STALE_STATE")
            finally:
                book._before_pin_hook = None

            # 2. find(field="display", expected_state=...) -> 409 STALE_STATE.
            st = book.state()
            self._install_one_shot_edit_hook(book, "21")
            try:
                with self.assertRaises(EngineError) as ctx:
                    book.find("Sheet1", {
                        "r1": 1, "c1": 1, "r2": 4, "c2": 2,
                        "field": "display", "needle": "21", "expected_state": st,
                    })
                self.assertEqual(ctx.exception.status, 409)
                self.assertEqual(ctx.exception.body["code"], "STALE_STATE")
            finally:
                book._before_pin_hook = None

            # 3. record_operations.copy -> 409 STALE_STATE.
            from datahorizon import record_operations
            book.mutate({
                "action": "list_declare",
                "operation_id": "decl-1",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "id": "items",
                "spec": {"r1": 1, "c1": 1, "r2": 4, "c2": 2, "header": True},
            })
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            st = book.state()
            self._install_one_shot_edit_hook(book, "22")
            try:
                with self.assertRaises(EngineError) as ctx:
                    record_operations.copy(book, {"sheet": "Sheet1", "id": "items", "expected_state": st, "mode": "values"})
                self.assertEqual(ctx.exception.status, 409)
                self.assertEqual(ctx.exception.body["code"], "STALE_STATE")
            finally:
                book._before_pin_hook = None

            # 4. CalculationJobs -> status == "stale" with result withheld.
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            st = book.state()
            self._install_one_shot_edit_hook(book, "23")
            try:
                jobs = book.calculation_jobs()
                started = jobs.start({"job_id": "calc-barrier", "expected_state": st, "r1": 1, "c1": 1, "r2": 4, "c2": 2})
                deadline = time.monotonic() + 5.0
                job = started
                while job["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.02)
                    job = jobs.access("calc-barrier")
                self.assertEqual(job["status"], "stale")
                self.assertNotIn("result", job)
            finally:
                book._before_pin_hook = None

            # 5. ChartJobs -> status == "stale" with result withheld.
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            chart_receipt = book.mutate({
                "action": "chart_create",
                "operation_id": "chart-1",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "spec": {
                    "spec_version": 1,
                    "type": "column",
                    "title": {"text": "Amounts"},
                    "categories": {"source": {"kind": "range", "sheet": "Sheet1", "ref": "A2:A4"}},
                    "series": [{"name": {"text": "Amt"}, "values": {"source": {"kind": "range", "sheet": "Sheet1", "ref": "B2:B4"}}}],
                },
            })
            chart_id = chart_receipt["chart_id"]
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            st = book.state()
            self._install_one_shot_edit_hook(book, "24")
            try:
                cjobs = book.chart_jobs()
                cjob = cjobs.start({"job_id": "chart-barrier", "expected_state": st, "chart_id": chart_id, "kind": "resolve"})
                deadline = time.monotonic() + 5.0
                while cjob["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.02)
                    cjob = cjobs.access("chart-barrier")
                self.assertEqual(cjob["status"], "stale")
                self.assertNotIn("result", cjob)
            finally:
                book._before_pin_hook = None
        finally:
            book.close()

    def test_blocked_worker_returns_409_calculation_pending_never_partial_or_blank(self):
        """When calculation cannot finish before the consumer deadline, every consumer raises
        409 CALCULATION_PENDING with calculation_status, while formulas export still succeeds."""
        service = Service(0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            with client.open(self.path, create=True) as book:
                engine_book = next(iter(service.workbooks.values()))
                book.apply("edit", "Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "Item"},
                    {"row": 1, "col": 2, "source": "Amount"},
                    {"row": 2, "col": 1, "source": "Alpha"},
                    {"row": 2, "col": 2, "source": "10"},
                    {"row": 3, "col": 1, "source": "Beta"},
                    {"row": 3, "col": 2, "source": "=B2*2"},
                ])
                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])

                release = threading.Event()
                orig_rect = calculation_worker.evaluate_rectangle
                orig_page = calculation_worker.evaluate_page

                def slow_rect(*args, **kwargs):
                    while not release.is_set() and not engine_book.worker.stopped.is_set():
                        release.wait(timeout=0.05)
                    return orig_rect(*args, **kwargs)

                def slow_page(*args, **kwargs):
                    while not release.is_set() and not engine_book.worker.stopped.is_set():
                        release.wait(timeout=0.05)
                    return orig_page(*args, **kwargs)

                # Shorten wait_and_pin deadline inside test by patching calculation_worker.wait_until to expire fast.
                orig_wait = engine_book.worker.wait_until

                def short_wait(predicate, deadline, cancel_event=None):
                    return orig_wait(predicate, min(deadline, time.monotonic() + 0.05), cancel_event=cancel_event)

                with (
                    mock.patch.object(calculation_worker, "evaluate_rectangle", side_effect=slow_rect),
                    mock.patch.object(calculation_worker, "evaluate_page", side_effect=slow_page),
                ):
                    try:
                        # Trigger invalidation on B3 (=B2*2).
                        book.apply("edit", "Sheet1", cells=[{"row": 2, "col": 2, "source": "99"}])

                        # Shorten deadlines in wait_and_pin by expiring time on second check via engine_book.worker.wait_until
                        # + using direct short deadline on CalculationWait for instant assertions, PLUS REST export routes.
                        from datahorizon.calculation_wait import wait_and_pin

                        def fast_wait_and_pin(b, scope=None, *, deadline, **kw):
                            return wait_and_pin(b, scope, deadline=min(deadline, time.monotonic() + 0.08), **kw)

                        with mock.patch("datahorizon.calculation_wait.wait_and_pin", side_effect=fast_wait_and_pin):
                            for path, payload in (
                                (book.base + "/summary", {"sheet": "Sheet1", "r1": 2, "c1": 2, "r2": 3, "c2": 2}),
                                (book.base + "/list", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 2, "header": True}),
                                (book.base + "/list/values", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 2, "expected_state": book.state}),
                                (book.base + "/list/export/csv", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 2, "expected_state": book.state}),
                                (book.base + "/find", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 2, "field": "display", "needle": "198"}),
                                (book.base + "/export/csv", {"sheet": "Sheet1", "r1": 2, "c1": 2, "r2": 3, "c2": 2}),
                                (book.base + "/export/xlsx", {"sheet": "Sheet1", "r1": 2, "c1": 2, "r2": 3, "c2": 2, "mode": "values"}),
                                (book.base + "/export/ods", {"sheet": "Sheet1", "r1": 2, "c1": 2, "r2": 3, "c2": 2, "mode": "values"}),
                                (book.base + "/export/xlsx", {"scope": "workbook", "mode": "values"}),
                                (book.base + "/export/ods", {"scope": "workbook", "mode": "values"}),
                            ):
                                with self.subTest(path=path, payload=payload):
                                    with self.assertRaises(APIError) as ctx:
                                        client.request(path, payload)
                                    self.assertEqual(ctx.exception.status, 409)
                                    self.assertEqual(ctx.exception.body["code"], "CALCULATION_PENDING")
                                    self.assertIn("calculation_status", ctx.exception.body)
                                    self.assertGreaterEqual(ctx.exception.body["calculation_status"]["pending_count"], 1)

                        # Source-only find and formulas-mode XLSX export still succeed without blocking on pending values!
                        src_find = client.request(book.base + "/find", {
                            "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 2, "field": "source", "needle": "=B2*2",
                        })
                        self.assertEqual(src_find["count"], 1)
                        formulas_xlsx = client.request(book.base + "/export/xlsx", {
                            "sheet": "Sheet1", "r1": 2, "c1": 2, "r2": 3, "c2": 2, "mode": "formulas",
                        })
                        self.assertIn("file_base64", formulas_xlsx)
                    finally:
                        release.set()

                # Once unblocked, values exports succeed with exact post-edit values (99 and 198).
                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
                csv_ok = client.request(book.base + "/export/csv", {"sheet": "Sheet1", "r1": 2, "c1": 2, "r2": 3, "c2": 2})
                self.assertEqual(csv_ok["csv"].splitlines(), ["99", "198"])
                xlsx_ok = client.request(book.base + "/export/xlsx", {"scope": "workbook", "mode": "values"})
                zf = zipfile.ZipFile(io.BytesIO(base64.b64decode(xlsx_ok["file_base64"])))
                sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn("198", sheet_xml)
        finally:
            service.shutdown()
            service.server_close()
            thread.join(timeout=5.0)

    def test_values_export_distinguishes_formula_error_from_pending_and_includes_spills(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", "Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "=SEQUENCE(3)"},
                    {"row": 1, "col": 2, "source": "=1/0"},
                ])
                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])

                # Spilled column A exports all 3 spilled values cleanly via CSV and XLSX values mode.
                csv_res = client.request(book.base + "/export/csv", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 1})
                self.assertEqual(csv_res["csv"].splitlines(), ["1", "2", "3"])
                summary_res = client.request(book.base + "/summary", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 1})
                self.assertEqual(summary_res["sum"], 6.0)
                self.assertEqual(summary_res["numeric_count"], 3)

                # Deterministic #DIV/0! in B1 returns 400 CALCULATION_ERROR (not 409 CALCULATION_PENDING).
                with self.assertRaises(APIError) as ctx:
                    client.request(book.base + "/export/xlsx", {"sheet": "Sheet1", "r1": 1, "c1": 2, "r2": 1, "c2": 2, "mode": "values"})
                self.assertEqual(ctx.exception.status, 400)
                self.assertEqual(ctx.exception.body["code"], "CALCULATION_ERROR")
                self.assertEqual(ctx.exception.body["cells"], ["B1"])

                # Values-only paste rejects pending clipboard cells cleanly.
                with self.assertRaises(APIError) as paste_err:
                    book.apply("paste", "Sheet1", row=5, col=1, mode="values", rows=[[
                        {"row": 1, "col": 1, "source": "=1+1", "kind": "formula", "input_kind": "formula", "value": None, "calculation": "pending"}
                    ]])
                self.assertEqual(paste_err.exception.status, 400)
                self.assertEqual(paste_err.exception.body["code"], "CALCULATION_ERROR")

    def test_spilled_cells_visible_in_list_values_find_display_and_record_copy(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", "Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "Val"},
                    {"row": 2, "col": 1, "source": "=SEQUENCE(3)"},
                ])
                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])

                # find(field="display") finds spilled cell A4 == "3".
                found = client.request(book.base + "/find", {
                    "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 4, "c2": 1, "field": "display", "needle": "3",
                })
                self.assertEqual([(m["row"], m["col"], m["text"]) for m in found["matches"]], [(4, 1, "3")])

                # list_values and list/export/csv include spilled values (never blank!).
                lv = client.request(book.base + "/list/values", {
                    "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 4, "c2": 1, "header": True,
                    "expected_state": book.state,
                })
                vals = [row[0]["value"] for row in lv["rows"]]
                self.assertEqual(vals, ["Val", 1, 2, 3])

                lexp = client.request(book.base + "/list/export/csv", {
                    "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 4, "c2": 1, "header": True,
                    "expected_state": book.state,
                })
                self.assertEqual(lexp["csv"].splitlines(), ["Val", "1", "2", "3"])

                # record_operations copy (mode="values") includes spilled values.
                book.apply("list_declare", "Sheet1", id="spilled_list", spec={
                    "r1": 1, "c1": 1, "r2": 4, "c2": 1, "header": True,
                })
                copied = client.request(book.base + "/records/copy", {
                    "sheet": "Sheet1", "id": "spilled_list", "expected_state": book.state, "mode": "values",
                })
                self.assertEqual([row[0]["value"] for row in copied["rows"]], [1, 2, 3])

    def test_results_only_commit_on_other_sheet_does_not_fail_chart_or_calc_jobs(self):
        book = Workbook(self.path, create=True)
        try:
            book.start_calculation_worker()
            book.mutate({
                "action": "sheet_add",
                "operation_id": "add-s2",
                "expected_state": book.state(),
                "name": "Sheet2",
            })
            book.mutate({
                "action": "edit",
                "operation_id": "seed-s1",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": [
                    {"row": 1, "col": 1, "source": "A"},
                    {"row": 1, "col": 2, "source": "=10+5"},
                    {"row": 2, "col": 1, "source": "B"},
                    {"row": 2, "col": 2, "source": "=20+5"},
                ],
            })
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            chart_receipt = book.mutate({
                "action": "chart_create",
                "operation_id": "chart-ro",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "spec": {
                    "spec_version": 1,
                    "type": "column",
                    "title": {"text": "T"},
                    "categories": {"source": {"kind": "range", "sheet": "Sheet1", "ref": "A1:A2"}},
                    "series": [{"name": {"text": "S"}, "values": {"source": {"kind": "range", "sheet": "Sheet1", "ref": "B1:B2"}}}],
                },
            })
            chart_id = chart_receipt["chart_id"]
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            s2_id = book.sheet("Sheet2")

            # Inject a results-only store commit on Sheet2 right after pin (before chart_resolve reads).
            orig_resolve = __import__("datahorizon.chart_resolve", fromlist=["resolve"]).resolve

            def resolve_with_results_only(snapshot, stored, state, checkpoint, run_query):
                with book.lock:
                    book.store_write(lambda: book.store.write([((s2_id, 1, 1), 999, ())]))
                return orig_resolve(snapshot, stored, state, checkpoint, run_query)

            with mock.patch("datahorizon.chart_resolve.resolve", side_effect=resolve_with_results_only):
                cjobs = book.chart_jobs()
                cjob = cjobs.start({"job_id": "chart-ro-job", "expected_state": book.state(), "chart_id": chart_id, "kind": "resolve"})
                deadline = time.monotonic() + 5.0
                while cjob["status"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.02)
                    cjob = cjobs.access("chart-ro-job")
                self.assertEqual(cjob["status"], "completed", cjob)
                self.assertEqual(cjob["result"]["resolved"]["series"][0]["values"], [15.0, 25.0])
        finally:
            book.close()

    def test_selection_ods_formulas_returns_409_pending_while_xlsx_formulas_does_not_block(self):
        service = Service(0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            with client.open(self.path, create=True) as book:
                engine_book = next(iter(service.workbooks.values()))
                release = threading.Event()
                orig_rect = calculation_worker.evaluate_rectangle
                orig_page = calculation_worker.evaluate_page

                def slow_rect(*args, **kwargs):
                    while not release.is_set() and not engine_book.worker.stopped.is_set():
                        release.wait(timeout=0.05)
                    return orig_rect(*args, **kwargs)

                def slow_page(*args, **kwargs):
                    while not release.is_set() and not engine_book.worker.stopped.is_set():
                        release.wait(timeout=0.05)
                    return orig_page(*args, **kwargs)

                with (
                    mock.patch.object(calculation_worker, "evaluate_rectangle", side_effect=slow_rect),
                    mock.patch.object(calculation_worker, "evaluate_page", side_effect=slow_page),
                ):
                    try:
                        book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 1, "source": "=1+2"}])
                        from datahorizon.calculation_wait import wait_and_pin

                        def fast_wait(b, scope=None, *, deadline, **kw):
                            return wait_and_pin(b, scope, deadline=min(deadline, time.monotonic() + 0.08), **kw)

                        with mock.patch("datahorizon.calculation_wait.wait_and_pin", side_effect=fast_wait):
                            # Selection ODS formulas mode requires cached values -> 409 CALCULATION_PENDING.
                            with self.assertRaises(APIError) as ods_err:
                                client.request(book.base + "/export/ods", {
                                    "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 1, "c2": 1, "mode": "formulas",
                                })
                            self.assertEqual(ods_err.exception.status, 409)
                            self.assertEqual(ods_err.exception.body["code"], "CALCULATION_PENDING")

                            # Whole-workbook and selection XLSX formulas mode do NOT block on pending calculation.
                            xlsx_whole = client.request(book.base + "/export/xlsx", {"scope": "workbook", "mode": "formulas"})
                            self.assertIn("file_base64", xlsx_whole)
                            xlsx_sel = client.request(book.base + "/export/xlsx", {
                                "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 1, "c2": 1, "mode": "formulas",
                            })
                            self.assertIn("file_base64", xlsx_sel)
                    finally:
                        release.set()
        finally:
            service.shutdown()
            service.server_close()
            thread.join(timeout=5.0)


if __name__ == "__main__":
    unittest.main()
