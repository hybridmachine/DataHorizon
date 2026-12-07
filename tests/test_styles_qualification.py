# SPDX-License-Identifier: GPL-3.0-only
"""End-to-end Increment 3 qualification tests: direct-SQLite, SIGKILL crash, large structure, hooks & round-trip."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "service") not in sys.path:
    sys.path.insert(0, str(ROOT / "service"))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from datahorizon.client import APIError, LocalService  # noqa: E402
import qualify_styles  # noqa: E402


class StylesQualificationTests(unittest.TestCase):
    def test_direct_sqlite_v11_styles_and_sheet_styles_coherence(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-direct-styles-") as tmp:
            result = qualify_styles._run_direct_sqlite_check(Path(tmp))
            self.assertTrue(result["passed"])

    def test_sigkill_preserves_v11_styles_and_sheet_styles(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-sigkill-styles-") as tmp:
            result = qualify_styles._run_sigkill_crash_check(Path(tmp))
            self.assertTrue(result["passed"])

    def test_xlsx_and_ods_v11_roundtrip_and_xml(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-rt-styles-") as tmp:
            result = qualify_styles._run_roundtrip_check(Path(tmp))
            self.assertTrue(result["passed"])
            self.assertTrue(result["formats"]["xlsx"]["streaming_roundtrip_passed"])
            self.assertTrue(result["formats"]["xlsx"]["xml_verified"])
            self.assertTrue(result["formats"]["ods"]["streaming_roundtrip_passed"])
            self.assertTrue(result["formats"]["ods"]["xml_verified"])

    def test_sheet_styles_set_does_not_fire_cell_change_hooks(self):
        """R3: sheet_styles_set is metadata-only and does not fire per-cell on_change hooks."""
        with tempfile.TemporaryDirectory(prefix="dh-test-hook-styles-") as tmp:
            path = Path(tmp) / "hook_styles.dhwb"
            local = LocalService(owner_channel=True)
            try:
                client = local.client
                book = client.open(path, create=True)
                try:
                    book.apply("edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "Hello"}])
                    code = book.code()
                    book.save_module(
                        "guard",
                        "def on_change(context, event):\n"
                        "    raise RuntimeError('should not fire for sheet_styles_set')\n",
                        [],
                        fingerprint=code["fingerprint"],
                    )
                    code2 = book.code()
                    book.save_binding(
                        "cell_change",
                        {"kind": "range", "reference": "'Sheet1'!A1:C5"},
                        "guard",
                        "on_change",
                        fingerprint=code2["fingerprint"],
                        required=True,
                    )
                    code3 = book.code()
                    local.approve(code3["activation_key"])

                    # sheet_styles_set commits cleanly without invoking cell_change hook.
                    res = book.set_sheet_styles("row", [[1, 3]], {"background": "#eef2ff", "bold": True}, sheet="Sheet1")
                    self.assertEqual(res["outcome"], "committed")
                    self.assertEqual(book.sheet_styles("Sheet1")["row_ranges"], [[1, 3, 0]])
                finally:
                    book.close()
            finally:
                local.close()

    def test_large_structural_insert_and_delete_preserves_sheet_styles(self):
        with tempfile.TemporaryDirectory(prefix="dh-test-large-struct-styles-") as tmp:
            path = Path(tmp) / "large_struct_styles.dhwb"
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
                    book.set_sheet_styles("row", [[10, 15]], {"background": "#e0f2fe"}, sheet="Sheet1")
                    with self.assertRaises(APIError) as need_confirm:
                        book.apply("rows_insert", sheet="Sheet1", start=5, count=3)
                    self.assertEqual(need_confirm.exception.body.get("code"), "LARGE_STRUCTURE_CONFIRMATION_REQUIRED")

                    res = book.apply("rows_insert", sheet="Sheet1", start=5, count=3, confirm_large_structure=True)
                    self.assertEqual(res["outcome"], "committed")
                    self.assertEqual(book.sheet_styles("Sheet1")["row_ranges"], [[13, 18, 0]])

                    res2 = book.apply("rows_delete", sheet="Sheet1", start=15, count=2, confirm_large_structure=True)
                    self.assertEqual(res2["outcome"], "committed")
                    self.assertEqual(book.sheet_styles("Sheet1")["row_ranges"], [[13, 16, 0]])
                finally:
                    book.close()


if __name__ == "__main__":
    unittest.main()
