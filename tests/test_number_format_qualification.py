# SPDX-License-Identifier: GPL-3.0-only
"""Automated qualification tests for Excel Fidelity Increment 4 (PR 4E)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from qualify_number_formats import (
    qualify_64k_custom_formats,
    qualify_direct_sqlite_and_sigkill,
    qualify_xlsx_ods_roundtrip_and_xml,
)


class NumberFormatQualificationTests(unittest.TestCase):
    def test_direct_sqlite_sigkill_and_streaming_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            res_crash = qualify_direct_sqlite_and_sigkill(work)
            self.assertTrue(res_crash["passed"])
            res_rt = qualify_xlsx_ods_roundtrip_and_xml(work)
            self.assertTrue(res_rt["passed"])

    def test_streaming_custom_format_table_smoke_1024(self):
        with tempfile.TemporaryDirectory() as td:
            res = qualify_64k_custom_formats(Path(td), style_count=1024)
            self.assertTrue(res["passed"])
            self.assertEqual(res["num_fmts"], 1024)
            self.assertEqual(res["cell_xfs"], 1025)


if __name__ == "__main__":
    unittest.main()
