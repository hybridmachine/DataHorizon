# SPDX-License-Identifier: GPL-3.0-only
"""Automated qualification tests for Excel Fidelity Increment 8a (PR 8a-E)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "service"))
sys.path.insert(0, str(ROOT / "tests"))

from qualify_formula_reach import (  # noqa: E402
    qualify_direct_sqlite_and_sigkill,
    qualify_table_100k,
    qualify_xlsx_ods_roundtrip_and_xml,
)


class FormulaReachQualificationTests(unittest.TestCase):
    def test_direct_sqlite_sigkill_and_xlsx_ods_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            res_crash = qualify_direct_sqlite_and_sigkill(work)
            self.assertTrue(res_crash["passed"])
            self.assertTrue(res_crash["direct_sqlite_passed"])
            self.assertTrue(res_crash["v12_reject_passed"])

            res_rt = qualify_xlsx_ods_roundtrip_and_xml(work)
            self.assertTrue(res_rt["passed"])
            self.assertEqual(res_rt["error_literals_verified"], 9)
            self.assertEqual(res_rt["xlsx_report_entries"], 0)
            self.assertEqual(res_rt["ods_report_entries"], 0)

    def test_table_roundtrip_smoke_500_rows(self):
        with tempfile.TemporaryDirectory() as td:
            res = qualify_table_100k(Path(td), rows=500)
            self.assertTrue(res["passed"])
            self.assertEqual(res["data_rows"], 500)

    def test_capacity_evidence_file_meets_all_budgets(self):
        evidence = ROOT / "docs" / "design" / "evidence" / "excel-fidelity-8a-capacity.json"
        self.assertTrue(evidence.is_file(), f"Missing capacity evidence file: {evidence}")
        data = json.loads(evidence.read_text(encoding="utf-8"))
        self.assertEqual(data["format_version"], 13)
        self.assertEqual(data["calculation_version"], 10)
        for key in (
            "max_bounds_catalog",
            "table_100k_benchmark",
            "large_structure_1m",
            "direct_sqlite_and_sigkill",
            "xlsx_ods_roundtrip_and_xml",
        ):
            self.assertTrue(data[key]["passed"], key)
        # Scale counts
        self.assertEqual(data["max_bounds_catalog"]["defined_names"], 1024)
        self.assertEqual(data["max_bounds_catalog"]["sheet_tables"], 256)
        self.assertEqual(data["max_bounds_catalog"]["sheets"], 255)
        self.assertEqual(data["table_100k_benchmark"]["data_rows"], 100000)
        self.assertEqual(data["large_structure_1m"]["initial_cells"], 1000000)
        # Timing budgets
        self.assertLessEqual(data["max_bounds_catalog"]["open_median_s"], 5.0)
        self.assertLessEqual(data["table_100k_benchmark"]["open_s"], 5.0)
        self.assertLessEqual(data["table_100k_benchmark"]["edit_ack_median_ms"], 100.0)
        self.assertLessEqual(data["table_100k_benchmark"]["roundtrip_total_s"], 300.0)
        # RSS memory budgets (<= 256 MiB across every qualification phase)
        rss_limit = data["budgets"]["service_rss_mib"]
        self.assertEqual(rss_limit, 256.0)
        rss_samples = [
            ("max_bounds_catalog.peak_rss_mib", data["max_bounds_catalog"]["peak_rss_mib"]),
            ("table_100k_benchmark.peak_rss_mib", data["table_100k_benchmark"]["peak_rss_mib"]),
            ("large_structure_1m.peak_rss_mib", data["large_structure_1m"]["peak_rss_mib"]),
            ("direct_sqlite_and_sigkill.direct_peak_rss_mib", data["direct_sqlite_and_sigkill"]["direct_peak_rss_mib"]),
            ("direct_sqlite_and_sigkill.sigkill_victim_rss_mib", data["direct_sqlite_and_sigkill"]["sigkill_victim_rss_mib"]),
            ("direct_sqlite_and_sigkill.sigkill_recovery_rss_mib", data["direct_sqlite_and_sigkill"]["sigkill_recovery_rss_mib"]),
            ("xlsx_ods_roundtrip_and_xml.peak_rss_mib", data["xlsx_ods_roundtrip_and_xml"]["peak_rss_mib"]),
        ]
        for label, value in rss_samples:
            self.assertIsNotNone(value, label)
            self.assertGreater(value, 0.0, label)
            self.assertLessEqual(value, rss_limit, label)


if __name__ == "__main__":
    unittest.main()
