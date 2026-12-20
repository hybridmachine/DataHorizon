# SPDX-License-Identifier: GPL-3.0-only
"""Measurement provenance must not turn denied cache eviction into cold evidence."""
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from cache_rss_benchmark import measurements,purge_os_cache
from calculation_open_set import measure
from datahorizon.engine import Workbook
from qualify_m3_m5 import committed_batch_ids, verify_calculation_store


class CacheMeasurementTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "uses Darwin F_NOCACHE")
    def test_cold_workbook_fails_when_a_page_is_resident(self):
        with patch("cache_rss_benchmark.resident_pages", return_value=(1, 10)):
            with self.assertRaisesRegex(RuntimeError, "1/10 pages resident"):
                measurements(1, 10, sparse_rows=10, cold_workbook=True)

    def test_cold_workbook_is_separate_from_global_purge(self):
        with self.assertRaises(ValueError):
            measurements(1, 10, purge=purge_os_cache, cold_workbook=True)

    def test_empty_residency_after_read_invalidates_cold_result(self):
        with patch("cache_rss_benchmark.cold_copy", side_effect=self._copy_fixture), \
             patch("cache_rss_benchmark.resident_pages", return_value=(0, 10)):
            with self.assertRaisesRegex(RuntimeError, "No resident"):
                measurements(1, 10, sparse_rows=10, cold_workbook=True)

    def test_open_set_prepares_independent_copies_for_both_modes(self):
        with patch("calculation_open_set.cold_copy", side_effect=self._copy_fixture) as copy, \
             patch("calculation_open_set.resident_pages", return_value=(2, 10)):
            report = measure(rows=12, count=2, cold_workbook=True)
        self.assertEqual(len({call.args[1] for call in copy.call_args_list}), 4)
        for mode in ("readonly", "writable"):
            for sample in report[mode]["samples"]:
                self.assertEqual((sample["pages_checked"], sample["resident_before_open"]), (10, 0))

    @staticmethod
    def _copy_fixture(source, destination):
        destination.write_bytes(source.read_bytes())
        return 10

    def test_job_benchmark_measures_stored_reuse_and_selective_invalidation(self):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp)/"probe.dhwb", create=True)) as book:
            cells = []
            for row in range(1, 5):
                cells.extend([dict(row=row, col=1, source=str(100001 - row)),
                              dict(row=row, col=2, source=f"=A{row}*2")])
            book.mutate(dict(action="edit", operation_id="seed", expected_state=book.state(), cells=cells))
            measured = verify_calculation_store(book, 4)
            self.assertEqual(measured, dict(stored_results=4, precedent_rectangles=4, cached_reads=4,
                                            invalidated_results=1, retained_results=3, refreshed_first=400002))

    def test_job_benchmark_checks_receipt_identity_and_contiguous_progress(self):
        def batch(identifier, start, outcome="committed"):
            return dict(operation_id=identifier, start=start, count=2,
                        receipt=dict(operation_id=identifier, outcome=outcome))

        job = dict(next=4, committed_batches=2, batches=[batch("a", 0), batch("b", 2, "rolled_back"), batch("c", 2)])
        self.assertEqual(committed_batch_ids(job, 2), ["a", "c"])
        for replacement in (batch("a", 2), batch("c", 4), batch("c", 2, "rolled_back"),
                            {**batch("c", 2), "operation_id": "other"}):
            with self.assertRaises(AssertionError):
                committed_batch_ids({**job, "batches": [batch("a", 0), replacement]}, 2)

    def test_multiple_open_workbooks_have_independent_process_peaks_by_mode(self):
        result = measure(rows=12, count=2)
        self.assertEqual((result["cells_per_book"], result["formulas_per_book"]), (123, 15))
        for mode in ("readonly", "writable"):
            data = result[mode]
            self.assertEqual([sample["workbooks"] for sample in data["samples"]], [1, 2])
            peaks = [data["startup_peak_bytes"]]
            for sample in data["samples"]:
                peaks.extend([sample["peak_bytes"], sample["after_shared_handle_peak_bytes"]])
            peaks.append(data["final_peak_bytes"])
            self.assertGreater(peaks[0], 0)
            self.assertEqual(peaks, sorted(peaks))
        for rows, count in ((0, 1), (100001, 1), (1, 0), (1, 9)):
            with self.assertRaises(ValueError):
                measure(rows=rows, count=count)

    def test_denied_purge_fails_before_any_measured_service_is_started(self):
        with patch('cache_rss_benchmark.sys.platform','darwin'),patch('cache_rss_benchmark.subprocess.run',return_value=subprocess.CompletedProcess([],1,'','password is required')):
            with self.assertRaisesRegex(RuntimeError,'password is required'):purge_os_cache()

    def test_purge_runs_once_after_fixture_creation_before_first_sample(self):
        calls=[]
        def unavailable():calls.append('purge');raise RuntimeError('eviction unavailable')
        with self.assertRaisesRegex(RuntimeError,'eviction unavailable'):
            measurements(2,10,sparse_rows=10,purge=unavailable)
        self.assertEqual(calls,['purge'])
