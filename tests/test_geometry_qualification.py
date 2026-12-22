# SPDX-License-Identifier: GPL-3.0-only
"""End-to-end Increment 2 qualification tests: direct-SQLite, SIGKILL crash, large structure, hooks & round-trip."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from datahorizon.client import APIError, LocalService  # noqa: E402
import qualify_geometry  # noqa: E402


class GeometryQualificationTests(unittest.TestCase):
    def test_direct_sqlite_covered_cell_and_hidden_row_subtotal_coherence(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-direct-geom-") as tmp:
            result = qualify_geometry._run_direct_sqlite_check(Path(tmp))
            self.assertTrue(result["passed"])
            self.assertEqual(result["subtotal_after_direct_hide"], 50)
            self.assertEqual(result["aggregate_after_direct_hide"], 50)

    def test_sigkill_mid_session_preserves_v10_geometry_and_integrity(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-sigkill-geom-") as tmp:
            result = qualify_geometry._run_sigkill_crash_check(Path(tmp))
            self.assertTrue(result["passed"])
            self.assertEqual(result["subtotal_after_recovery"], 50)

    def test_xlsx_and_ods_roundtrip_and_independent_xml_verification(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-rt-geom-") as tmp:
            result = qualify_geometry._run_roundtrip_check(Path(tmp))
            self.assertTrue(result["passed"])
            self.assertTrue(result["formats"]["xlsx"]["roundtrip_passed"])
            self.assertTrue(result["formats"]["xlsx"]["streaming_roundtrip_passed"])
            self.assertTrue(result["formats"]["ods"]["roundtrip_passed"])
            self.assertTrue(result["formats"]["ods"]["streaming_roundtrip_passed"])
            self.assertTrue(result["formats"]["xlsx"]["xml_verified"])
            self.assertTrue(result["formats"]["ods"]["xml_verified"])

    def test_merge_cells_hook_failure_rolls_back_cleared_cells_and_merge(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-hook-geom-") as tmp:
            path = Path(tmp) / "hook_rollback.dhwb"
            local = LocalService(owner_channel=True)
            try:
                client = local.client
                book = client.open(path, create=True)
                try:
                    book.apply("edit", sheet="Sheet1", cells=[
                        {"row": 1, "col": 1, "source": "Keep"},
                        {"row": 1, "col": 2, "source": "WillFailHook"},
                    ])
                    code = book.code()
                    book.save_module(
                        "guard",
                        "def on_change(context, event):\n"
                        "    raise RuntimeError('reject covered clear')\n",
                        [],
                        fingerprint=code["fingerprint"],
                    )
                    code2 = book.code()
                    book.save_binding(
                        "cell_change",
                        {"kind": "range", "reference": "'Sheet1'!A1:B2"},
                        "guard",
                        "on_change",
                        fingerprint=code2["fingerprint"],
                        required=True,
                    )
                    code3 = book.code()
                    local.approve(code3["activation_key"])
                    deadline = time.monotonic() + 5  # The owner channel delivers it in the background.
                    while not book.code()["approved"]:
                        self.assertLess(time.monotonic(), deadline, "Approval did not reach the workbook")
                        time.sleep(0.02)

                    with self.assertRaises(APIError) as raised:
                        book.merge_cells(1, 1, 1, 2, sheet="Sheet1", confirm_discard=True)
                    self.assertEqual(raised.exception.body.get("code"), "BINDING_FAILED")
                    self.assertIn("reject covered clear", raised.exception.body.get("message", ""))

                    # Both the merge and the cleared covered cell must be completely rolled back.
                    self.assertEqual(book.merges("Sheet1")["ranges"], [])
                    cells = {
                        (c["row"], c["col"]): c["value"]
                        for c in book.read("Sheet1", 1, 1, 1, 2, calculation="fresh")["cells"]
                    }
                    self.assertEqual(cells, {(1, 1): "Keep", (1, 2): "WillFailHook"})
                finally:
                    book.close()
            finally:
                local.close()

    def test_large_structural_insert_and_delete_preserves_merges_and_presentation(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-large-struct-geom-") as tmp:
            path = Path(tmp) / "large_struct.dhwb"
            with LocalService() as client:
                book = client.open(path, create=True)
                book.close()
                with closing(sqlite3.connect(path)) as db, db:
                    sid = db.execute("SELECT id FROM sheets WHERE name='Sheet1'").fetchone()[0]
                    db.executemany(
                        "INSERT INTO cells(sheet_id, row, col, source, kind, style) VALUES(?, ?, ?, '1', 'number', '{}')",
                        [(sid, r, c) for r in range(20, 1025) for c in range(1, 12)],
                    )
                book = client.open(path)
                try:
                    book.merge_cells(10, 1, 12, 2, sheet="Sheet1")
                    book.set_presentation(
                        {"row_ranges": [[10, 15, 36]], "hidden_row_ranges": [[12, 13]]},
                        sheet="Sheet1",
                    )
                    # Verify the large structural path is actually triggered before confirming.
                    with self.assertRaises(APIError) as need_confirm:
                        book.apply("rows_insert", sheet="Sheet1", start=5, count=3)
                    self.assertEqual(need_confirm.exception.body.get("code"), "LARGE_STRUCTURE_CONFIRMATION_REQUIRED")

                    # Large confirmed insert at row 5 shifts both merge and RLE presentation down by 3.
                    res = book.apply("rows_insert", sheet="Sheet1", start=5, count=3, confirm_large_structure=True)
                    self.assertEqual(res["outcome"], "committed")
                    self.assertEqual(book.merges("Sheet1")["ranges"], [[13, 1, 15, 2]])
                    pres = book.get_presentation("Sheet1")
                    self.assertEqual(pres["row_ranges"], [[13, 18, 36]])
                    self.assertEqual(pres["hidden_row_ranges"], [[15, 16]])

                    # Large confirmed delete of row 15 (trailing row of merge 13..15) shrinks merge to 13..14 (R3)
                    # and shrinks/shifts presentation row_ranges and hidden_row_ranges accordingly.
                    res2 = book.apply("rows_delete", sheet="Sheet1", start=15, count=1, confirm_large_structure=True)
                    self.assertEqual(res2["outcome"], "committed")
                    self.assertEqual(book.merges("Sheet1")["ranges"], [[13, 1, 14, 2]])
                    pres2 = book.get_presentation("Sheet1")
                    self.assertEqual(pres2["row_ranges"], [[13, 17, 36]])
                    self.assertEqual(pres2["hidden_row_ranges"], [[14, 15]])
                finally:
                    book.close()


if __name__ == "__main__":
    unittest.main()
