# SPDX-License-Identifier: GPL-3.0-only
import datetime
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from datahorizon import calculation_worker
from datahorizon.client import APIError, Client, LocalService
from datahorizon.engine import EngineError, Workbook
from datahorizon.service import openapi

try:
    from openapi_schema_validator import OAS30Validator
    from openapi_spec_validator import validate as validate_openapi
except ImportError:
    OAS30Validator = None
    validate_openapi = None


PYTHON = sys.executable
ROOT = Path(__file__).resolve().parents[1]


def _run_cli(args, *, env_extra=None):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "service")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [PYTHON, "-m", "datahorizon.cli", *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


class CalculationApiContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "api.dhwb")

    def tearDown(self):
        self.tmp.cleanup()

    def test_info_read_status_and_wait_parity_rest_and_sdk(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                info = book.info
                self.assertEqual(info["calculation"], "stored")
                self.assertIn("calculation_status", info)
                self.assertEqual(info["calculation_status"]["mode"], "stored")
                self.assertEqual(info["calculation_status"]["pending_count"], 0)
                self.assertEqual(info["calculation_status"]["verifying"], False)

                # Seed formulas via edit.
                edits = [{"row": 1, "col": 1, "source": "10"}]
                for r in range(2, 52):
                    edits.append({"row": r, "col": 1, "source": f"=A{r-1}+1"})
                book.apply("edit", "Sheet1", cells=edits)

                # Cached read returns calculation_generation immediately.
                cached = book.read("Sheet1", 1, 1, 51, 1, calculation="cached")
                self.assertIn("calculation_generation", cached)
                self.assertIsInstance(cached["calculation_generation"], int)

                # REST and SDK status endpoints match schema and shape.
                sdk_status = book.calculation_status()
                rest_status = client.request(book.base + "/calculation/status")
                self.assertEqual(sdk_status["state"], book.state)
                self.assertEqual(rest_status["state"], book.state)
                self.assertEqual(sdk_status["calculation_status"]["mode"], "stored")
                self.assertEqual(rest_status["calculation_status"]["mode"], "stored")

                # Scoped wait via SDK.
                scoped = book.wait_for_calculation(
                    timeout=5.0, sheet="Sheet1", r1=1, c1=1, r2=10, c2=1, expected_state=book.state
                )
                self.assertTrue(scoped["completed"])
                self.assertEqual(scoped["state"], book.state)

                # Whole-workbook wait via REST.
                waited = client.request(
                    book.base + "/calculation/wait",
                    {"timeout_seconds": 5.0, "expected_state": book.state},
                )
                self.assertTrue(waited["completed"])
                self.assertEqual(waited["calculation_status"]["pending_count"], 0)
                self.assertEqual(waited["calculation_status"]["indexed_formulas"], 50)
                self.assertFalse(waited["calculation_status"]["index_cap_reached"])

                # Fresh read returns current values and a generation matching status.
                fresh = book.read("Sheet1", 1, 1, 51, 1, calculation="fresh")
                self.assertEqual(fresh["calculation_generation"], waited["calculation_status"]["generation"])
                by_row = {c["row"]: c for c in fresh["cells"]}
                self.assertEqual(by_row[51]["value"], 60)
                self.assertEqual(by_row[51]["calculation"], "current")

    def test_cli_parity_read_calculation_and_status_wait(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", "Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "7"},
                    {"row": 2, "col": 1, "source": "=A1*6"},
                    {"row": 3, "col": 1, "source": "=RAND()"},
                ])
                env_extra = {"DATAHORIZON_TOKEN": client.token}
                common = ["--url", client.url, self.path]

                # CLI calculation status.
                res_status = _run_cli([*common, "calculation", "status"], env_extra=env_extra)
                self.assertEqual(res_status.returncode, 0, res_status.stderr)
                status_body = json.loads(res_status.stdout)
                self.assertEqual(status_body["calculation_status"]["mode"], "stored")

                # CLI calculation wait (whole workbook).
                res_wait = _run_cli([*common, "calculation", "wait", "--timeout", "5"], env_extra=env_extra)
                self.assertEqual(res_wait.returncode, 0, res_wait.stderr)
                wait_body = json.loads(res_wait.stdout)
                self.assertTrue(wait_body["completed"])
                self.assertEqual(wait_body["calculation_status"]["pending_count"], 0)

                # CLI read --calculation cached and --calculation fresh.
                res_cached = _run_cli([*common, "read", "A2", "--calculation", "cached"], env_extra=env_extra)
                self.assertEqual(res_cached.returncode, 0, res_cached.stderr)
                cached_body = json.loads(res_cached.stdout)
                self.assertIn("calculation_generation", cached_body)
                self.assertEqual(cached_body["cells"][0]["value"], 42)
                self.assertEqual(cached_body["cells"][0]["calculation"], "current")

                res_fresh = _run_cli([*common, "read", "A3", "--calculation", "fresh"], env_extra=env_extra)
                self.assertEqual(res_fresh.returncode, 0, res_fresh.stderr)
                rand_before = json.loads(res_fresh.stdout)["cells"][0]["value"]
                self.assertIsInstance(rand_before, float)

                # CLI calculation wait --recalculate refreshes volatile RAND().
                res_recalc = _run_cli(
                    [*common, "calculation", "wait", "--timeout", "5", "--recalculate", "--sheet", "Sheet1", "--r1", "3", "--c1", "1", "--r2", "3", "--c2", "1"],
                    env_extra=env_extra,
                )
                self.assertEqual(res_recalc.returncode, 0, res_recalc.stderr)
                recalc_body = json.loads(res_recalc.stdout)
                self.assertTrue(recalc_body["completed"])

                res_after = _run_cli([*common, "read", "A3", "--calculation", "fresh"], env_extra=env_extra)
                self.assertEqual(res_after.returncode, 0, res_after.stderr)
                rand_after = json.loads(res_after.stdout)["cells"][0]["value"]
                self.assertIsInstance(rand_after, float)
                self.assertNotEqual(rand_before, rand_after)

        # Also test standalone local-file CLI mode (no --url).
        res_local = _run_cli([self.path, "calculation", "wait", "--timeout", "5"])
        self.assertEqual(res_local.returncode, 0, res_local.stderr)
        self.assertTrue(json.loads(res_local.stdout)["completed"])

    def test_wait_validation_and_stale_state(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 1, "source": "=1+1"}])

                # Mismatched expected_state -> 409 STALE_STATE.
                with self.assertRaises(APIError) as ctx:
                    book.wait_for_calculation(timeout=1.0, expected_state="wrong:0")
                self.assertEqual(ctx.exception.status, 409)
                self.assertEqual(ctx.exception.body["code"], "STALE_STATE")

                # Unknown field -> 400 INVALID_ARGUMENT.
                with self.assertRaises(APIError) as ctx:
                    client.request(book.base + "/calculation/wait", {"bogus": 1})
                self.assertEqual(ctx.exception.status, 400)
                self.assertEqual(ctx.exception.body["code"], "INVALID_ARGUMENT")

                # Invalid timeout_seconds -> 400 INVALID_ARGUMENT.
                for bad_timeout in (-0.5, 31.0, True, "2"):
                    with self.assertRaises(APIError) as ctx:
                        client.request(book.base + "/calculation/wait", {"timeout_seconds": bad_timeout})
                    self.assertEqual(ctx.exception.status, 400)
                    self.assertEqual(ctx.exception.body["code"], "INVALID_ARGUMENT")

                # Invalid recalculate -> 400 INVALID_ARGUMENT.
                with self.assertRaises(APIError) as ctx:
                    client.request(book.base + "/calculation/wait", {"recalculate": "yes"})
                self.assertEqual(ctx.exception.status, 400)
                self.assertEqual(ctx.exception.body["code"], "INVALID_ARGUMENT")

                # Scoped wait over 4096 cells -> 400 LIMIT.
                with self.assertRaises(APIError) as ctx:
                    book.wait_for_calculation(timeout=1.0, sheet="Sheet1", r1=1, c1=1, r2=100, c2=50)
                self.assertEqual(ctx.exception.status, 400)
                self.assertEqual(ctx.exception.body["code"], "LIMIT")

    def test_fresh_read_timeout_returns_pending_not_limit_error(self):
        """A fresh read whose worker cannot finish within the 2s wait returns pending,
        while a deterministic #LIMIT! formula still returns calculation:'error', display:'#LIMIT!'."""
        book = Workbook(self.path, create=True)
        try:
            book.start_calculation_worker()
            book.mutate({
                "action": "edit",
                "operation_id": "seed",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": [
                    {"row": 1, "col": 1, "source": '=REPT("a", 40000)'},
                    {"row": 2, "col": 1, "source": "=1+2"},
                ],
            })
            # Wait for deterministic #LIMIT! and normal formula to finish first.
            waited = book.wait_for_calculation(timeout=5.0)
            self.assertTrue(waited["completed"])
            self.assertEqual(waited["calculation_status"]["limit_count"], 1)

            fresh_done = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 2, "c2": 1, "calculation": "fresh"})
            by_row = {c["row"]: c for c in fresh_done["cells"]}
            self.assertEqual(by_row[1]["calculation"], "error")
            self.assertEqual(by_row[1]["display"], "#LIMIT!")
            self.assertEqual(by_row[2]["calculation"], "current")
            self.assertEqual(by_row[2]["value"], 3)

            # Now simulate a blocked worker so the next fresh read times out.
            release = threading.Event()
            blocked = threading.Event()

            def slow(evaluate):
                def slow_eval(*args, **kwargs):
                    blocked.set()
                    release.wait(timeout=5.0)
                    return evaluate(*args, **kwargs)
                return slow_eval

            # The ordinary pass over the workbook can reach the new formula before the wait puts it first.
            with (
                mock.patch.object(calculation_worker, "evaluate_rectangle", side_effect=slow(calculation_worker.evaluate_rectangle)),
                mock.patch.object(calculation_worker, "evaluate_page", side_effect=slow(calculation_worker.evaluate_page)),
            ):
                try:
                    book.mutate({
                        "action": "edit",
                        "operation_id": "edit-slow",
                        "expected_state": book.state(),
                        "sheet": "Sheet1",
                        "cells": [{"row": 3, "col": 1, "source": "=2+2"}],
                    })
                    # Short wait times out and reports completed=False with pending_count >= 1.
                    timed = book.wait_for_calculation(timeout=0.05, sheet="Sheet1", r1=3, c1=1, r2=3, c2=1)
                    self.assertFalse(timed["completed"])
                    self.assertGreaterEqual(timed["calculation_status"]["pending_count"], 1)

                    # Fresh read past the 2-second wait deadline must return pending (NOT #LIMIT!).
                    res = book.read("Sheet1", {"r1": 3, "c1": 1, "r2": 3, "c2": 1, "calculation": "fresh"})
                    self.assertEqual(res["cells"][0]["calculation"], "pending")
                    self.assertIsNone(res["cells"][0]["value"])
                    self.assertEqual(res["cells"][0]["display"], "…")
                    self.assertNotIn("error", res["cells"][0])

                    # Concurrent edit during wait with expected_state raises 409 STALE_STATE.
                    start_state = book.state()
                    wait_exc = []

                    def do_wait():
                        try:
                            book.wait_for_calculation(timeout=5.0, expected_state=start_state)
                        except EngineError as err:
                            wait_exc.append(err)

                    t = threading.Thread(target=do_wait)
                    t.start()
                    time.sleep(0.05)
                    book.mutate({
                        "action": "edit",
                        "operation_id": "edit-during-wait",
                        "expected_state": start_state,
                        "sheet": "Sheet1",
                        "cells": [{"row": 4, "col": 1, "source": "99"}],
                    })
                    t.join(timeout=5.0)
                    self.assertFalse(t.is_alive())
                    self.assertEqual(len(wait_exc), 1)
                    self.assertEqual(wait_exc[0].status, 409)
                    self.assertEqual(wait_exc[0].body["code"], "STALE_STATE")
                finally:
                    release.set()

            # Once unblocked, wait finishes and fresh read returns 4.
            after = book.wait_for_calculation(timeout=5.0)
            self.assertTrue(after["completed"])
            res_after = book.read("Sheet1", {"r1": 3, "c1": 1, "r2": 3, "c2": 1, "calculation": "fresh"})
            self.assertEqual(res_after["cells"][0]["calculation"], "current")
            self.assertEqual(res_after["cells"][0]["value"], 4)
        finally:
            book.close()

    def test_wait_recalculate_advances_utc_clock(self):
        clock_val = [datetime.datetime(2026, 6, 1, 10, 0, 0)]

        book = Workbook(self.path, create=True)
        try:
            book.session._clock_source = lambda: clock_val[0]
            book.session.reset(resample_clock=True)
            book.start_calculation_worker()
            book.mutate({
                "action": "edit",
                "operation_id": "clock-seed",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": [{"row": 1, "col": 1, "source": "=NOW()"}],
            })
            first_wait = book.wait_for_calculation(timeout=5.0)
            self.assertTrue(first_wait["completed"])
            first_read = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1, "calculation": "fresh"})
            val1 = first_read["cells"][0]["value"]

            # Advance clock source and wait with recalculate=True.
            clock_val[0] = datetime.datetime(2026, 6, 1, 12, 30, 0)
            second_wait = book.wait_for_calculation(timeout=5.0, recalculate=True)
            self.assertTrue(second_wait["completed"])
            self.assertEqual(second_wait["calculation_status"]["clock"], clock_val[0].isoformat())
            second_read = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1, "calculation": "fresh"})
            val2 = second_read["cells"][0]["value"]
            self.assertNotEqual(val1, val2)
        finally:
            book.close()

    def test_openapi_documents_calculation_status_wait_and_error_fields(self):
        spec = openapi()
        if validate_openapi is not None:
            validate_openapi(spec)

        paths = spec["paths"]
        self.assertIn("/v1/workbooks/{workbook}/calculation/status", paths)
        self.assertIn("get", paths["/v1/workbooks/{workbook}/calculation/status"])
        self.assertIn("/v1/workbooks/{workbook}/calculation/wait", paths)
        self.assertIn("post", paths["/v1/workbooks/{workbook}/calculation/wait"])

        schemas = spec["components"]["schemas"]
        for name in (
            "CalculationStatus",
            "CalculationStatusResponse",
            "CalculationWaitRequest",
            "CalculationWaitResponse",
        ):
            self.assertIn(name, schemas)
        self.assertIn("calculation_status", schemas["Error"]["properties"])

        # Validate live REST responses against the OpenAPI schemas.
        with LocalService() as client:
            live_spec = client.request("/openapi.json")
            self.assertIn("/v1/workbooks/{workbook}/calculation/status", live_spec["paths"])
            self.assertIn("/v1/workbooks/{workbook}/calculation/wait", live_spec["paths"])
            with client.open(self.path, create=True) as book:
                book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 1, "source": "=1+1"}])
                status_resp = book.calculation_status()
                wait_resp = book.wait_for_calculation(timeout=5.0)
                if OAS30Validator is not None:
                    OAS30Validator({**schemas["CalculationStatusResponse"], "components": spec["components"]}).validate(status_resp)
                    OAS30Validator({**schemas["CalculationWaitResponse"], "components": spec["components"]}).validate(wait_resp)
                    OAS30Validator({**schemas["CalculationWaitRequest"], "components": spec["components"]}).validate(
                        schemas["CalculationWaitRequest"]["example"]
                    )
                for key in schemas["CalculationStatus"]["required"]:
                    self.assertIn(key, status_resp["calculation_status"])
                    self.assertIn(key, wait_resp["calculation_status"])
                for key in schemas["CalculationStatusResponse"]["required"]:
                    self.assertIn(key, status_resp)
                for key in schemas["CalculationWaitResponse"]["required"]:
                    self.assertIn(key, wait_resp)

    def test_charts_suggest_does_not_deadlock_on_pending_formulas(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", "Sheet1", cells=[
                    {"row": 1, "col": 1, "source": "Month"},
                    {"row": 1, "col": 2, "source": "Revenue"},
                    {"row": 2, "col": 1, "source": "Jan"},
                    {"row": 2, "col": 2, "source": "=10*10"},
                    {"row": 3, "col": 1, "source": "Feb"},
                    {"row": 3, "col": 2, "source": "=B2+50"},
                ])
                started = time.monotonic()
                suggestion = book.suggest_chart("Sheet1", r1=1, c1=1, r2=3, c2=2)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.5)
                self.assertEqual(suggestion["spec"]["type"], "column")
                self.assertEqual(len(suggestion["spec"]["series"]), 1)

    def test_concurrent_rest_operations_and_status_not_blocked_by_wait(self):
        """An in-flight POST /calculation/wait must not hold _path_access and block concurrent
        edits, cached reads, status polls, or close; a concurrent edit must trigger 409 STALE_STATE."""
        from datahorizon.service import Service

        service = Service(0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            with client.open(self.path, create=True) as book:
                engine_book = next(iter(service.workbooks.values()))
                release = threading.Event()
                orig_eval = calculation_worker.evaluate_page

                def slow_page(*args, **kwargs):
                    release.wait(timeout=5.0)
                    return orig_eval(*args, **kwargs)

                with mock.patch.object(calculation_worker, "evaluate_page", side_effect=slow_page):
                    try:
                        book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 1, "source": "=1+2"}])
                        initial_state = book.state
                        wait_err = []

                        def do_wait():
                            try:
                                client.request(
                                    book.base + "/calculation/wait",
                                    {"timeout_seconds": 10.0, "expected_state": initial_state},
                                    timeout=15,
                                )
                            except APIError as err:
                                wait_err.append(err)

                        waiter = threading.Thread(target=do_wait)
                        waiter.start()
                        time.sleep(0.1)

                        # Status poll and cached read must succeed immediately while wait is in flight.
                        t0 = time.monotonic()
                        st = book.calculation_status()
                        cached = book.read("Sheet1", 1, 1, 1, 1, calculation="cached")
                        self.assertLess(time.monotonic() - t0, 1.0)
                        self.assertEqual(st["calculation_status"]["mode"], "stored")
                        self.assertIn("calculation_generation", cached)

                        # Concurrent edit over REST must commit immediately and wake waiter with 409 STALE_STATE.
                        t1 = time.monotonic()
                        book.apply("edit", "Sheet1", cells=[{"row": 2, "col": 1, "source": "42"}])
                        self.assertLess(time.monotonic() - t1, 1.0)

                        waiter.join(timeout=3.0)
                        self.assertFalse(waiter.is_alive())
                        self.assertEqual(len(wait_err), 1)
                        self.assertEqual(wait_err[0].status, 409)
                        self.assertEqual(wait_err[0].body["code"], "STALE_STATE")
                    finally:
                        release.set()
        finally:
            service.shutdown()
            service.server_close()
            thread.join(timeout=5.0)

    def test_rows_over_16_noncontiguous_runs_resolve_and_wait_whole_sheet(self):
        book = Workbook(self.path, create=True)
        try:
            book.start_calculation_worker()
            # 20 non-contiguous formula rows (1, 3, 5, ..., 39) -> 20 distinct row runs (>16).
            target_rows = [2 * i + 1 for i in range(20)]
            edits = [{"row": r, "col": 1, "source": f"={r}*10"} for r in target_rows]
            book.mutate({
                "action": "edit",
                "operation_id": "seed-runs",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": edits,
            })
            waited = book.wait_for_calculation(timeout=5.0, sheet="Sheet1", rows=target_rows, c1=1, c2=1)
            self.assertTrue(waited["completed"])
            fresh = book.read("Sheet1", {"rows": target_rows, "c1": 1, "c2": 1, "calculation": "fresh"})
            by_row = {c["row"]: c for c in fresh["cells"]}
            self.assertEqual(len(by_row), 20)
            for r in target_rows:
                self.assertEqual(by_row[r]["calculation"], "current")
                self.assertEqual(by_row[r]["value"], r * 10)

            # Whole-sheet wait without coordinates completes cleanly via background scan.
            book.mutate({
                "action": "edit",
                "operation_id": "seed-whole-sheet",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": [{"row": 100, "col": 1, "source": "=A39+1"}],
            })
            sheet_wait = book.wait_for_calculation(timeout=5.0, sheet="Sheet1")
            self.assertTrue(sheet_wait["completed"])
            res100 = book.read("Sheet1", {"r1": 100, "c1": 1, "r2": 100, "c2": 1, "calculation": "fresh"})
            self.assertEqual(res100["cells"][0]["value"], 391)
        finally:
            book.close()

    def test_workerless_wait_fallback_handles_timeout_zero_and_volatiles(self):
        clock_val = [datetime.datetime(2026, 6, 2, 8, 0, 0)]
        book = Workbook(self.path, create=True)
        try:
            book.session._clock_source = lambda: clock_val[0]
            book.session.reset(resample_clock=True)
            # Empty workbook with timeout=0 must report completed=True.
            idle = book.wait_for_calculation(timeout=0)
            self.assertTrue(idle["completed"])

            book.mutate({
                "action": "edit",
                "operation_id": "workerless-seed",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": [
                    {"row": 1, "col": 1, "source": "=1+1"},
                    {"row": 2, "col": 1, "source": "=NOW()"},
                    {"row": 3, "col": 1, "source": "=SEQUENCE(3)"},
                ],
            })
            waited = book.wait_for_calculation(timeout=5.0)
            self.assertTrue(waited["completed"])
            self.assertEqual(waited["calculation_status"]["pending_count"], 0)

            # Already resolved -> timeout=0 returns completed=True.
            already = book.wait_for_calculation(timeout=0)
            self.assertTrue(already["completed"])

            # Recalculate updates volatile clock cleanly.
            clock_val[0] = datetime.datetime(2026, 6, 2, 9, 0, 0)
            recalc = book.wait_for_calculation(timeout=5.0, recalculate=True)
            self.assertTrue(recalc["completed"])
            self.assertEqual(recalc["calculation_status"]["clock"], clock_val[0].isoformat())
        finally:
            book.close()

    def test_cli_status_rejects_wait_only_flags(self):
        with LocalService() as client:
            with client.open(self.path, create=True):
                env_extra = {"DATAHORIZON_TOKEN": client.token}
                res = _run_cli(
                    ["--url", client.url, self.path, "calculation", "status", "--recalculate"],
                    env_extra=env_extra,
                )
                self.assertNotEqual(res.returncode, 0)
                err_body = json.loads(res.stderr)
                self.assertIn("--recalculate", err_body["message"])

    def test_workerless_snapshot_timeout_stays_limit_error_for_jobs_and_charts(self):
        from datahorizon.formulas.errors import FormulaError

        book = Workbook(self.path, create=True)
        try:
            book.mutate({
                "action": "edit",
                "operation_id": "snap-seed",
                "expected_state": book.state(),
                "sheet": "Sheet1",
                "cells": [{"row": 1, "col": 1, "source": "=1+1"}],
            })
            # Simulate a time-budget FormulaError on a workerless snapshot Workbook.
            orig_calc = book.calculator

            def timeout_calc(*args, **kwargs):
                c = orig_calc(*args, **kwargs)
                c.cell = lambda *a, **kw: (_ for _ in ()).throw(
                    FormulaError("#LIMIT!", "Calculation budget exceeded", storable=False, timeout=True)
                )
                return c

            with mock.patch.object(book, "calculator", side_effect=timeout_calc):
                res = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1, "calculation": "fresh"})
                self.assertEqual(res["cells"][0]["calculation"], "error")
                self.assertEqual(res["cells"][0]["display"], "#LIMIT!")
        finally:
            book.close()

    def test_close_cancels_inflight_calculation_wait_immediately(self):
        from datahorizon.service import Service

        service = Service(0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
            book = client.open(self.path, create=True)
            engine_book = next(iter(service.workbooks.values()))
            release = threading.Event()
            orig_eval = calculation_worker.evaluate_page

            def slow_page(*args, **kwargs):
                while not release.is_set() and not engine_book.worker.stopped.is_set():
                    release.wait(timeout=0.05)
                return orig_eval(*args, **kwargs)

            with mock.patch.object(calculation_worker, "evaluate_page", side_effect=slow_page):
                try:
                    book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 1, "source": "=1+2"}])
                    wait_err = []

                    def do_wait():
                        try:
                            client.request(book.base + "/calculation/wait", {"timeout_seconds": 15.0}, timeout=20)
                        except APIError as err:
                            wait_err.append(err)

                    waiter = threading.Thread(target=do_wait)
                    waiter.start()
                    time.sleep(0.1)

                    t0 = time.monotonic()
                    book.close()
                    self.assertLess(time.monotonic() - t0, 1.5)
                    waiter.join(timeout=2.0)
                    self.assertFalse(waiter.is_alive())
                    self.assertEqual(len(wait_err), 1)
                    self.assertEqual(wait_err[0].status, 404)
                finally:
                    release.set()
        finally:
            service.shutdown()
            service.server_close()
            thread.join(timeout=5.0)


if __name__ == "__main__":
    unittest.main()
