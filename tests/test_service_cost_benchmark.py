# SPDX-License-Identifier: GPL-3.0-only
"""The cost benchmark must measure every workload and give the same digest for the same output."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import service_cost_benchmark as benchmark
from service_cost_benchmark import WORKLOADS, measure, service_directory

ROOT = Path(__file__).resolve().parents[1]
CAN_MEASURE = sys.platform == "darwin" or sys.platform.startswith("linux")


def host_counts_instructions():
    """Read this test's own process, apart from the benchmark's reading. Virtual machines on macOS report zero."""
    if sys.platform != "darwin":
        return False
    words = (ctypes.c_uint64 * 64)()  # rusage_info_v4: two words of uuid, then ri_instructions as the 30th number
    system = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    if system.proc_pid_rusage(ctypes.c_int(os.getpid()), 4, ctypes.byref(words)):
        raise OSError(ctypes.get_errno(), "proc_pid_rusage failed")
    return words[31] > 0


class _UncountingSystem:
    """libSystem of a virtual machine: the call succeeds and leaves the instruction count at zero."""
    def proc_pid_rusage(self, pid, flavor, used):
        used._obj.user = 5_000
        return 0

    def mach_timebase_info(self, timebase):
        timebase._obj.numer = timebase._obj.denom = 1
        return 0


class ServiceCostBenchmarkTests(unittest.TestCase):
    @unittest.skipUnless(CAN_MEASURE, "No CPU time of a child process on this platform")
    def test_small_run_reports_each_workload(self):
        digests = {}
        benchmark.client_module(ROOT / "service")  # Imported once, before two threads ask for it.
        counts = host_counts_instructions()
        for workload in WORKLOADS:
            # Two runs at once, to save time: only their output is compared. Naming this checkout with service= must
            # not change it.
            with ThreadPoolExecutor(2) as pool:
                runs = [pool.submit(measure, workload, 200, 1, **named) for named in ({}, dict(service=ROOT))]
            first, second = (run.result() for run in runs)
            for result in (first, second):
                self.assertEqual(len(result["cpu_ms"]), 1)
                self.assertGreater(result["cpu_ms"][0], 0, workload)
                self.assertGreater(result["wall_ms"][0], 0, workload)
                if counts:
                    self.assertEqual(len(result["instructions"]), 1)
                    self.assertGreater(result["instructions"][0], 0, workload)
                else:
                    self.assertIsNone(result["instructions"])
                self.assertRegex(result["output_sha256"], "^[0-9a-f]{64}$")
                self.assertTrue(result["python"] and result["sqlite"])
            self.assertEqual(first["output_sha256"], second["output_sha256"], workload)
            digests[workload] = first["output_sha256"]
        self.assertEqual(len(set(digests.values())), len(WORKLOADS))

    def test_zero_instructions_mean_not_counted(self):
        with patch.object(benchmark.sys, "platform", "darwin"), \
                patch.object(benchmark.ctypes, "CDLL", lambda *args, **kwargs: _UncountingSystem()):
            seconds, instructions = benchmark.usage(1)
        self.assertEqual((seconds, instructions), (5e-6, None))
        self.assertIsNone(benchmark.difference(None, None))
        self.assertEqual(benchmark.difference(10, 25), 15)
        for before, after in ((None, 25), (10, None), (10, 10)):  # Never report a count of zero or half a reading.
            with self.assertRaises(RuntimeError):
                benchmark.difference(before, after)
        self.assertIsNone(benchmark.all_or_none([None, None]))
        self.assertEqual(benchmark.all_or_none([15, 16]), [15, 16])
        with self.assertRaises(RuntimeError):
            benchmark.all_or_none([15, None])

    def test_service_path_may_be_a_checkout_or_its_service_directory(self):
        root = ROOT
        self.assertEqual(service_directory(None), root / "service")
        self.assertEqual(service_directory(root), root / "service")
        self.assertEqual(service_directory(root / "service"), root / "service")
        with self.assertRaises(ValueError):
            service_directory(root / "docs")

    def test_digests_leave_out_only_what_changes_by_itself(self):
        response = dict(cells=[], range=[1, 1, 2, 2], omitted_validations=1, state="a", calculation_generation=3, sheet="id")
        self.assertEqual(benchmark.stable(response), dict(cells=[], range=[1, 1, 2, 2], omitted_validations=1))
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "x.zip"
            with zipfile.ZipFile(package, "w") as parts:
                parts.writestr("part", "text")
            receipt = dict(path="one", bytes=1, sha256="a", state="s", report=["line"], report_entries=[],
                           totals=dict(omitted=0), scope_lines=["line"])
            same = dict(receipt, path="two", bytes=2, sha256="b", state="t")
            self.assertEqual(benchmark.export_digest(package, receipt), benchmark.export_digest(package, same))
            for key, value in (("report", []), ("report_entries", [{}]), ("totals", {}), ("scope_lines", [])):
                changed = benchmark.export_digest(package, dict(receipt, **{key: value}))
                self.assertNotEqual(changed, benchmark.export_digest(package, receipt), key)

    def test_checkout_names_the_measured_commit(self):
        here = benchmark.checkout(ROOT / "service")
        self.assertRegex(here["commit"], "^[0-9a-f]{40}$")
        self.assertIn(here["service_uncommitted"], (True, False))
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(benchmark.checkout(Path(directory)), dict(commit=None, service_uncommitted=None))

    def test_digested_values_cover_mixed_cells_the_job_and_a_second_edit(self):
        rows = 20
        client = benchmark.client_module(ROOT / "service")
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            path = directory / "book.dhwb"
            benchmark.write_fixtures(ROOT / "service", path, rows, directory / "warmup.dhwb")
            with client.LocalService() as service, service.open(path) as book, \
                    patch.object(benchmark, "digest", lambda value: value):
                benchmark.calculated(book)
                mixed = benchmark.read(book, rows, directory)()[1][-1]["cells"]
                self.assertLessEqual({"number", "text", "boolean", "date", "error", "formula", "spilled", "null"},
                                     {cell["kind"] for cell in mixed})
                self.assertTrue(any("number_format" in cell["style"] for cell in mixed))
                summary, order = benchmark.sort(book, rows, directory)()
                self.assertEqual((summary["matches"], len(order)), (rows, rows))
                self.assertIn("report", summary)
                self.assertNotIn("job_id", summary)

                def middle():
                    return book.read("Sheet1", rows // 2 + 1, 1, rows // 2 + 1, 1)["cells"][0]["source"]
                before = middle()
                finish = benchmark.recalc(book, rows, directory)
                self.assertEqual(middle(), before)  # The second edit is outside the measured span.
                first, second = finish()
                self.assertNotEqual(middle(), before)
                self.assertNotEqual(first, second)

    def test_stop_signal_while_the_service_starts_leaves_no_child(self):
        client = benchmark.client_module(ROOT / "service")
        real_get, real_popen = queue.Queue.get, subprocess.Popen
        for number, stops in ((signal.SIGTERM, SystemExit), (signal.SIGINT, KeyboardInterrupt)):
            children, sent = [], []

            def popen(*args, **kwargs):
                children.append(real_popen(*args, **kwargs))
                return children[-1]

            def get(self, *args, **kwargs):
                value = real_get(self, *args, **kwargs)
                if not sent:  # LocalService's constructor is waiting for the new service here.
                    sent.append(number)
                    signal.raise_signal(number)
                return value

            previous = signal.signal(number, benchmark._terminate if number == signal.SIGTERM
                                     else signal.default_int_handler)
            try:
                with tempfile.TemporaryDirectory() as name:
                    empty = Path(name) / "empty"
                    empty.write_bytes(b"")
                    with patch.object(queue.Queue, "get", get), patch.object(client.subprocess, "Popen", popen), \
                            self.assertRaises(stops):
                        benchmark.sample(client, "sort", empty, empty, 1)
                self.assertEqual(len(children), 1)
                self.assertIsNotNone(children[0].poll(), f"signal {number} left the service running")
            finally:
                signal.signal(number, previous)
                for child in children:  # Started by this test.
                    if child.poll() is None:
                        child.kill()
                        child.wait()


if __name__ == "__main__":
    unittest.main()
