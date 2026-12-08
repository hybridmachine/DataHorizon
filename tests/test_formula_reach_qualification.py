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
        if not evidence.is_file():
            self.skipTest("Capacity evidence not yet generated")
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
        self.assertLessEqual(data["max_bounds_catalog"]["open_median_s"], 5.0)
        self.assertLessEqual(data["table_100k_benchmark"]["open_s"], 5.0)
        self.assertLessEqual(data["table_100k_benchmark"]["edit_ack_median_ms"], 100.0)
        self.assertLessEqual(data["table_100k_benchmark"]["roundtrip_total_s"], 300.0)


if __name__ == "__main__":
    unittest.main()
