# SPDX-License-Identifier: GPL-3.0-only
"""Measurement provenance must not turn denied cache eviction into cold evidence."""
import subprocess
import unittest
from unittest.mock import patch
from cache_rss_benchmark import measurements,purge_os_cache
from calculation_open_set import measure


class CacheMeasurementTests(unittest.TestCase):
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
