# SPDX-License-Identifier: GPL-3.0-only
"""The large interchange limits the service declares are the measured ones, and the measurement script still runs."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from datahorizon.client import Client
from datahorizon.service import MAX_DOWNLOADS, MAX_UPLOADS, Service, openapi
from datahorizon.xlsx_stream import LARGE_CELLS, LARGE_EXPANDED, LARGE_PACKAGE

try:
    import resource
except ImportError:
    resource = None

EVIDENCE = Path(__file__).resolve().parents[1]/"docs"/"design"/"evidence"/"excel-fidelity-1-capacity.json"


def run_with_limit(call, seconds):
    """call() in a daemon thread, so that a call that never returns fails the test instead of blocking the run."""
    outcome = []
    def run():
        try: outcome.append((call(), None))
        except Exception as error: outcome.append((None, error))
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if not outcome: raise AssertionError(f"no result within {seconds} seconds")
    result, error = outcome[0]
    if error is not None: raise error
    return result


class DeclaredLimitTests(unittest.TestCase):
    def test_qualification_pins_the_upload_even_when_job_creation_fails(self):
        import qualify_large_interchange as qualification

        client = Mock(spec=Client)
        client.upload.return_value = {"upload_id": "source", "sha256": "a" * 64}
        client.start_job.side_effect = ValueError("refused")
        job, prepare = qualification.prepare(client, "input.xlsx", "xlsx")
        with self.assertRaisesRegex(ValueError, "refused"):
            prepare()
        request = client.start_job.call_args.args[1]
        self.assertEqual(request["job_id"], job)
        self.assertEqual(request["upload_id"], "source")
        self.assertEqual(request["upload_sha256"], "a" * 64)
        client.release_upload.assert_called_once_with("source", sha256="a" * 64)

    def test_declared_limits_match_capabilities(self):
        with tempfile.TemporaryDirectory() as temp, Service(staging_root=Path(temp)/"staging") as server:
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
            worker.start()
            try:
                capabilities = Client(f"http://127.0.0.1:{server.server_port}", server.token).capabilities()
            finally:
                server.shutdown(); worker.join(timeout=2)
        self.assertEqual(capabilities["max_upload_bytes"], LARGE_PACKAGE)
        self.assertEqual(capabilities["max_import_cells"], LARGE_CELLS)
        self.assertEqual(capabilities["max_export_cells"], LARGE_CELLS)
        self.assertEqual(capabilities["max_concurrent_uploads"], MAX_UPLOADS)
        self.assertEqual(capabilities["max_concurrent_downloads"], MAX_DOWNLOADS)
        upload = openapi()["paths"]["/v1/uploads/{upload}"]["put"]["requestBody"]["content"]["application/octet-stream"]["schema"]
        self.assertEqual(upload["maxLength"], LARGE_PACKAGE)

    def test_declared_limits_are_within_the_recorded_measurement(self):
        import qualify_large_interchange as qualification

        evidence = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        decision = evidence["decision"]
        passed = []
        for name, run in evidence["runs"].items():
            with self.subTest(run=name):
                measured = {(case["cells"], case["format"]) for case in run["cases"]}
                self.assertEqual(measured, {(n, fmt) for n in run["sizes"] for fmt in run["formats"]})
                verdict = qualification.decide(run["cases"], run["formats"])
                self.assertEqual(verdict, run["decision"])
                if name == "final_review_xlsx_1000000":
                    for field in ("qualifies", "slowest_phase", "peak_service_rss_bytes", "arithmetic"):
                        self.assertEqual(verdict["cases"][0][field], decision[name][field])
                else:
                    self.assertEqual(verdict, decision[name])
                for case, result in zip(run["cases"], verdict["cases"], strict=True):
                    if result["qualifies"]:
                        passed.append(case)

        # A million ODS cells qualified only with the shorter text mix.
        standard = decision["standard_mix"]["formats"]
        self.assertEqual(standard["xlsx"]["largest_qualifying_cells"], LARGE_CELLS)
        self.assertEqual(standard["ods"]["largest_qualifying_cells"], 500_000)
        self.assertEqual(standard["ods"]["not_qualified"], [1_000_000])
        self.assertEqual(decision["without_long_text"]["largest_qualifying_cells_all_formats"], LARGE_CELLS)
        self.assertEqual(decision["largest_qualifying_cells_all_formats"], LARGE_CELLS)
        self.assertEqual(decision["cells"]["LARGE_CELLS"], LARGE_CELLS)

        # The headroom applies to the largest passing file across *all* sizes.
        # Here the standard 500,000-cell ODS exceeds each million-cell package.
        def largest(key, cases):
            return max(file[key] for case in cases for file in (case["source"], case["files"]["export"]))

        at_limit = [case for case in passed if case["cells"] == LARGE_CELLS]
        self.assertEqual({case["format"] for case in at_limit}, {"xlsx", "ods"})
        chunk = 16 * 1024 * 1024
        for key, setting, limit in (("package_bytes", "LARGE_PACKAGE", LARGE_PACKAGE),
                                    ("expanded_bytes", "LARGE_EXPANDED", LARGE_EXPANDED)):
            provisional = evidence["runs"]["standard_mix"]["limits_in_force"][setting]
            peak = largest(key, passed)
            self.assertEqual(peak, decision["bytes"]["largest_qualifying_" + key])
            self.assertEqual(largest(key, at_limit), decision["measured_at_that_size"]["max_" + key])
            rounded = ((3 * peak + 2 * chunk - 1) // (2 * chunk)) * chunk
            self.assertEqual(limit, min(provisional, rounded))
            self.assertEqual(limit, decision["bytes"][setting])

    def test_missing_or_invalid_phase_evidence_cannot_qualify(self):
        import qualify_large_interchange as qualification

        run = json.loads(EVIDENCE.read_text(encoding="utf-8"))["runs"]["without_long_text"]
        original = run["cases"][0]
        for label, damage in (
            ("missing download", lambda c: c["phases"].pop(8)),
            ("missing reimport", lambda c: c.update(phases=c["phases"][:9])),
            ("failed phase", lambda c: c["phases"][3].update(failed=True)),
            ("missing samples", lambda c: c["phases"][0].update(samples=0)),
            ("missing time", lambda c: c["phases"][0].pop("seconds")),
            ("missing RSS", lambda c: c["phases"][0].pop("peak_rss_bytes")),
            ("zero RSS", lambda c: c["phases"][0].update(peak_rss_bytes=0)),
            ("missing exit", lambda c: c["services"][1].update(ru_maxrss_at_exit_bytes=None)),
            ("slow reimport create", lambda c: c["phases"][11].update(seconds=301)),
            ("wrong reimport count", lambda c: c["counts"].update(reimported=1)),
            ("missing reimport comparison", lambda c: c["counts"].pop("reimport_matches")),
        ):
            with self.subTest(case=label):
                case = deepcopy(original)
                damage(case)
                self.assertFalse(qualification.judge(case)["qualifies"])
        case = deepcopy(original)
        case["phases"] = case["phases"][:9]
        del case["counts"]["reimport_matches"], case["counts"]["reimported"]
        self.assertTrue(qualification.judge(case)["qualifies"])  # optional below the largest size
        self.assertFalse(qualification.decide([case], ["xlsx"])["cases"][0]["qualifies"])

    def test_only_sizes_measured_in_every_format_can_qualify_together(self):
        import qualify_large_interchange as qualification

        run = json.loads(EVIDENCE.read_text(encoding="utf-8"))["runs"]["standard_mix"]
        cases = [c for c in run["cases"] if (c["format"], c["cells"]) in {("xlsx", 1_000_000), ("ods", 500_000)}]
        result = qualification.decide(cases, ["xlsx", "ods"])
        self.assertIsNone(result["largest_qualifying_cells_all_formats"])
        self.assertIsNone(result["measured_at_that_size"]["max_package_bytes"])


@unittest.skipIf(resource is None or not (sys.platform == "darwin" or sys.platform.startswith("linux")),
                 "Service RSS sampling needs resource and macOS or Linux")
class QualificationScriptSmokeTests(unittest.TestCase):
    def test_a_service_that_ignores_the_stop_is_killed_and_reported(self):
        import qualify_large_interchange as qualification
        with tempfile.TemporaryDirectory() as temp:
            service = qualification.MeasuredService(temp, "hangs")
            process = service.local.process
            process.send_signal(signal.SIGSTOP)  # a stopped process leaves SIGTERM pending
            try:
                with patch.object(qualification, "STOP_SECONDS", .5, create=True), \
                     self.assertRaisesRegex(RuntimeError, "hangs service.*did not stop within 0.5 seconds.*killed"):
                    run_with_limit(service.stop, 60)  # far above the patched limit, so a busy computer does not fail the test
                self.assertEqual(process.returncode, -signal.SIGKILL)
                self.assertTrue(process.stdout.closed)
            finally:
                if process.returncode is None: process.send_signal(signal.SIGKILL)

    def test_a_service_that_stops_reports_its_peak_memory(self):
        import qualify_large_interchange as qualification
        with tempfile.TemporaryDirectory() as temp:
            service = qualification.MeasuredService(temp, "stops")
            self.assertGreaterEqual(service.stop(), service.baseline)
            self.assertEqual(service.local.process.returncode, 0)

    def test_a_small_workbook_runs_every_phase_of_both_formats(self):
        import qualify_large_interchange as qualification
        args = argparse.Namespace(sheets=2, formula_share=.05, long_text_share=.05, strings="shared")
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as temp:
            unrelated = Path(temp)/"report-5000.txt"
            unrelated.write_bytes(b"retained")
            report = qualification.qualify([5000], ["xlsx", "ods"], Path(temp).resolve(), args, log=lambda text: None)
            self.assertEqual(list(Path(temp).iterdir()), [unrelated])
            self.assertEqual(unrelated.read_bytes(), b"retained")
        self.assertLess(time.monotonic()-started, 20)
        expected = ["upload", "prepare", "create_workbook", "apply", "close", "open", "first_viewport", "export", "download",
                    "reimport_upload", "reimport_prepare", "reimport_create_workbook", "reimport_apply"]
        for case in report["cases"]:
            with self.subTest(case["format"]):
                self.assertNotIn("error", case)
                self.assertEqual([phase["name"] for phase in case["phases"]], expected)
                self.assertTrue(all(phase["peak_rss_bytes"] > 0 and phase["samples"] >= 1 for phase in case["phases"]))
                self.assertTrue(all(service["ru_maxrss_at_exit_bytes"] > 0 for service in case["services"]))
                self.assertEqual(case["counts"]["imported"], 5000)
                self.assertTrue(case["counts"]["reimport_matches"])
                self.assertGreater(case["files"]["native_bytes"], 0)
        self.assertTrue(all(verdict["qualifies"] for verdict in report["decision"]["cases"]))
        self.assertEqual(report["decision"]["largest_qualifying_cells_all_formats"], 5000)
        self.assertEqual(report["limits_in_force"]["LARGE_CELLS"], LARGE_CELLS)


if __name__ == "__main__":
    unittest.main()
