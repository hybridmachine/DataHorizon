# SPDX-License-Identifier: GPL-3.0-only
"""Stage 5 full-stack direct-SQLite freshness tests through LocalService and CalculationWorker."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from datahorizon.calculation_freshness import CALCULATION_VERSION, block_digest, sheets_digest
from datahorizon.calculation_store import CalculationStore, TABLES as CALC_TABLES
from datahorizon.client import Client, LocalService
from datahorizon.formula import FormulaError
from datahorizon.service import Service


def _direct_sql(path: Path, statements):
    with closing(sqlite3.connect(path)) as db, db:
        for sql, params in statements:
            db.execute(sql, params)


def _cell_map(response: dict) -> dict[tuple[int, int], dict]:
    return {(c["row"], c["col"]): c for c in response["cells"]}


class Stage5DirectEditFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dh-s5-direct-")
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "direct.dhwb"

    def _sheet_id(self, name: str) -> str:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT id FROM sheets WHERE name=?", (name,)).fetchone()
            self.assertIsNotNone(row, f"Sheet {name!r} not found")
            return row[0]

    def test_closed_and_open_direct_edit_preserves_unaffected_blocks(self):
        """Direct edit in block 0 invalidates only its dependents; unaffected blocks stay current."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=[
                {"row": 1, "col": 1, "source": "5"},
                {"row": 1, "col": 2, "source": "=A1*2"},
                # Block 2 (rows 129..192): completely independent of block 0.
                {"row": 130, "col": 1, "source": "10"},
                {"row": 130, "col": 2, "source": "=A130*3"},
                {"row": 130, "col": 3, "source": "=7+8"},
            ])
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            warm = _cell_map(book.read("Sheet1", 1, 1, 130, 3, calculation="cached"))
            self.assertEqual(warm[(1, 2)]["value"], 10)
            self.assertEqual(warm[(130, 2)]["value"], 30)
            self.assertEqual(warm[(130, 3)]["value"], 15)

        sheet_id = self._sheet_id("Sheet1")

        # 1. Direct SQLite edit while closed: change A1 from 5 to 9.
        _direct_sql(self.path, [("UPDATE cells SET source='9' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])

        with LocalService() as client, client.open(self.path) as book:
            # Unaffected block 2 results must remain stored and immediately current.
            unaffected = _cell_map(book.read("Sheet1", 130, 2, 130, 3, calculation="cached"))
            self.assertEqual(unaffected[(130, 2)]["calculation"], "current")
            self.assertEqual(unaffected[(130, 2)]["value"], 30)
            self.assertEqual(unaffected[(130, 3)]["calculation"], "current")
            self.assertEqual(unaffected[(130, 3)]["value"], 15)

            # Affected B1 must never be served as stale 10.
            affected_cached = _cell_map(book.read("Sheet1", 1, 2, 1, 2, calculation="cached"))[(1, 2)]
            if affected_cached["calculation"] == "current":
                self.assertEqual(affected_cached["value"], 18)
            else:
                self.assertEqual(affected_cached["calculation"], "pending")

            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            fresh = _cell_map(book.read("Sheet1", 1, 1, 130, 3, calculation="fresh"))
            self.assertEqual(fresh[(1, 2)]["value"], 18)
            self.assertEqual(fresh[(130, 2)]["value"], 30)
            self.assertEqual(fresh[(130, 3)]["value"], 15)

            # 2. Direct SQLite edit while open: change A1 from 9 to 12.
            _direct_sql(self.path, [("UPDATE cells SET source='12' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])
            book.refresh()

            unaffected_open = _cell_map(book.read("Sheet1", 130, 2, 130, 3, calculation="cached"))
            self.assertEqual(unaffected_open[(130, 2)]["calculation"], "current")
            self.assertEqual(unaffected_open[(130, 2)]["value"], 30)
            self.assertEqual(unaffected_open[(130, 3)]["calculation"], "current")
            self.assertEqual(unaffected_open[(130, 3)]["value"], 15)

            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            after_open = _cell_map(book.read("Sheet1", 1, 2, 1, 2, calculation="fresh"))
            self.assertEqual(after_open[(1, 2)]["value"], 24)

    def test_direct_insert_into_empty_block_and_delete_only_cell_of_block(self):
        """Adding a cell to an empty block and deleting the sole cell of a block both invalidate readers."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=[
                {"row": 1, "col": 1, "source": "5"},
                {"row": 100, "col": 2, "source": "=A1+1"},
                {"row": 100, "col": 3, "source": "=SUM(A193:A210)"},
            ])
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            warm = _cell_map(book.read("Sheet1", 100, 2, 100, 3, calculation="fresh"))
            self.assertEqual(warm[(100, 2)]["value"], 6)
            self.assertEqual(warm[(100, 3)]["value"], 0)

        sheet_id = self._sheet_id("Sheet1")
        # Closed direct edits: delete sole cell of block 0, insert into previously empty block 3.
        _direct_sql(self.path, [
            ("DELETE FROM cells WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,)),
            ("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,200,1,'17','number')", (sheet_id,)),
        ])

        with LocalService() as client, client.open(self.path) as book:
            cached = _cell_map(book.read("Sheet1", 100, 2, 100, 3, calculation="cached"))
            if cached[(100, 2)]["calculation"] == "current":
                self.assertEqual(cached[(100, 2)]["value"], 1)
            if cached[(100, 3)]["calculation"] == "current":
                self.assertEqual(cached[(100, 3)]["value"], 17)

            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            fresh = _cell_map(book.read("Sheet1", 100, 2, 100, 3, calculation="fresh"))
            self.assertEqual(fresh[(100, 2)]["value"], 1)
            self.assertEqual(fresh[(100, 3)]["value"], 17)

            # While open: delete the sole cell of block 3 again.
            _direct_sql(self.path, [("DELETE FROM cells WHERE sheet_id=? AND row=200 AND col=1", (sheet_id,))])
            book.refresh()
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            after = _cell_map(book.read("Sheet1", 100, 3, 100, 3, calculation="fresh"))
            self.assertEqual(after[(100, 3)]["value"], 0)

    def test_zero_precedent_formula_direct_edit_closed_and_open(self):
        """A formula with no precedents (=1+1 -> =3+4) recalculates after direct edits closed and open."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.set(1, 1, "=1+1")
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            self.assertEqual(book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]["value"], 2)

        sheet_id = self._sheet_id("Sheet1")
        _direct_sql(self.path, [("UPDATE cells SET source='=3+4' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])

        with LocalService() as client, client.open(self.path) as book:
            cached = book.read("Sheet1", 1, 1, 1, 1, calculation="cached")["cells"][0]
            if cached["calculation"] == "current":
                self.assertEqual(cached["value"], 7)
            else:
                self.assertEqual(cached["calculation"], "pending")
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            self.assertEqual(book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]["value"], 7)

            # Repeat while open.
            _direct_sql(self.path, [("UPDATE cells SET source='=10+20' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])
            book.refresh()
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            self.assertEqual(book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]["value"], 30)

    def test_sheet_rename_resolves_ref_and_subsequent_edit_reaches_reader(self):
        """Direct sheet rename re-extracts precedents so a formerly #REF! formula tracks later edits."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("sheet_add", name="Draft")
            book.set(1, 1, "11", sheet="Draft")
            book.set(1, 1, "=Budget!A1*2", sheet="Sheet1")
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            cell = book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
            self.assertEqual(cell["calculation"], "error")
            self.assertEqual(cell["display"], "#REF!")

        draft_id = self._sheet_id("Draft")
        _direct_sql(self.path, [("UPDATE sheets SET name='Budget' WHERE id=?", (draft_id,))])

        with LocalService() as client, client.open(self.path) as book:
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            resolved = book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
            self.assertEqual(resolved["calculation"], "current")
            self.assertEqual(resolved["value"], 22)

            # Now edit Budget!A1 through managed API: precedents must reach Sheet1!A1.
            book.set(1, 1, "50", sheet="Budget")
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            updated = book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
            self.assertEqual(updated["calculation"], "current")
            self.assertEqual(updated["value"], 100)

            # Direct sheet rename while open breaks the reference back to #REF!.
            _direct_sql(self.path, [("UPDATE sheets SET name='Archive' WHERE id=?", (draft_id,))])
            book.refresh()
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            broken = book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
            self.assertEqual(broken["calculation"], "error")
            self.assertEqual(broken["display"], "#REF!")

    def test_deleting_all_derived_tables_closed_and_open_recovers(self):
        """Deleting every row of dh_calc_* while closed or open recovers all results cleanly."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=[
                {"row": 1, "col": 1, "source": "4"},
                {"row": 1, "col": 2, "source": "=A1+6"},
                {"row": 1, "col": 3, "source": "=B1*3"},
            ])
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])

        # Closed deletion of all derived rows.
        _direct_sql(self.path, [(f"DELETE FROM {table}", ()) for table in CALC_TABLES])

        with LocalService() as client, client.open(self.path) as book:
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            fresh = _cell_map(book.read("Sheet1", 1, 1, 1, 3, calculation="fresh"))
            self.assertEqual(fresh[(1, 2)]["value"], 10)
            self.assertEqual(fresh[(1, 3)]["value"], 30)

            # Open deletion of all derived rows + input edit.
            sheet_id = self._sheet_id("Sheet1")
            _direct_sql(self.path, [
                *[(f"DELETE FROM {table}", ()) for table in CALC_TABLES],
                ("UPDATE cells SET source='9' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,)),
            ])
            book.refresh()
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            after = _cell_map(book.read("Sheet1", 1, 1, 1, 3, calculation="fresh"))
            self.assertEqual(after[(1, 2)]["value"], 15)
            self.assertEqual(after[(1, 3)]["value"], 45)

    def test_older_calculation_version_recalculates_keeping_digests(self):
        """A stored #NAME? from an older calculation_version is replaced on reopen while digests survive."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.set(1, 1, "=SUM(1,2,3)")
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])

        sheet_id = self._sheet_id("Sheet1")
        with closing(sqlite3.connect(self.path)) as db:
            store = CalculationStore(db, "main")
            digest_before = store.digest(sheet_id, 0)
            self.assertIsNotNone(digest_before)
            with db:
                store.write([((sheet_id, 1, 1), FormulaError("#NAME?", "Old version unsupported"), ())])
                db.execute("UPDATE dh_calc_meta SET calculation_version=0 WHERE singleton=1")

        with LocalService() as client, client.open(self.path) as book:
            cached = book.read("Sheet1", 1, 1, 1, 1, calculation="cached")["cells"][0]
            # Must never serve the stale #NAME? from calculation_version=0.
            if cached["calculation"] != "pending":
                self.assertEqual(cached["calculation"], "current")
                self.assertEqual(cached["value"], 6)
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            fresh = book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
            self.assertEqual(fresh["calculation"], "current")
            self.assertEqual(fresh["value"], 6)

        with closing(sqlite3.connect(self.path)) as db:
            store = CalculationStore(db, "main")
            self.assertEqual(store.calculation_version(), CALCULATION_VERSION)
            self.assertEqual(store.digest(sheet_id, 0), digest_before)
            self.assertEqual(store.sheets_digest(), sheets_digest(db))

    def test_open_verification_deadline_fallback_never_releases_early_block_stale_result(self):
        """When open verification exceeds its deadline, an early-block formula reading a late-block edit is never served stale."""
        service = Service(staging_root=Path(self.tmp.name) / "staging")
        thread = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()

        def stop():
            service.shutdown()
            thread.join(timeout=5)
            service.server_close()

        self.addCleanup(stop)
        client = Client(f"http://127.0.0.1:{service.server_port}", service.token)

        with client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=[
                {"row": 1, "col": 1, "source": "=A200*2"},
                {"row": 200, "col": 1, "source": "5"},
            ])
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            self.assertEqual(book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]["value"], 10)

        sheet_id = self._sheet_id("Sheet1")
        _direct_sql(self.path, [("UPDATE cells SET source='99' WHERE sheet_id=? AND row=200 AND col=1", (sheet_id,))])

        with patch("datahorizon.engine.compare", return_value=None):
            with client.open(self.path) as book:
                cached = book.read("Sheet1", 1, 1, 1, 1, calculation="cached")["cells"][0]
                if cached["calculation"] == "current":
                    self.assertEqual(cached["value"], 198)
                else:
                    self.assertEqual(cached["calculation"], "pending")
                self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
                fresh = book.read("Sheet1", 1, 1, 1, 1, calculation="fresh")["cells"][0]
                self.assertEqual(fresh["calculation"], "current")
                self.assertEqual(fresh["value"], 198)

    def test_readonly_open_after_direct_edit_does_not_modify_file(self):
        """Read-only open after a closed direct edit serves fresh values from dhcalc without touching the file."""
        with LocalService() as client, client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=[
                {"row": 1, "col": 1, "source": "3"},
                {"row": 1, "col": 2, "source": "=A1*4"},
            ])
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])

        sheet_id = self._sheet_id("Sheet1")
        _direct_sql(self.path, [("UPDATE cells SET source='10' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])
        before_bytes = self.path.read_bytes()

        with LocalService() as client, client.open(self.path, readonly=True) as book:
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            fresh = _cell_map(book.read("Sheet1", 1, 1, 1, 2, calculation="fresh"))
            self.assertEqual(fresh[(1, 2)]["value"], 40)

        self.assertEqual(self.path.read_bytes(), before_bytes)

    def test_direct_edit_does_not_replay_activated_change_handler(self):
        """Direct SQLite edits update calculated values on reopen/refresh without replaying on_change handlers."""
        module_source = (
            "def mark_edit(ctx, event):\n"
            "    ctx.set('Sheet1!Z1', 'HANDLER_RAN')\n"
        )
        local = LocalService(owner_channel=True)
        self.addCleanup(local.close)
        client = local.client
        with client.open(self.path, create=True) as book:
            book.apply("edit", "Sheet1", cells=[
                {"row": 1, "col": 1, "source": "5"},
                {"row": 1, "col": 2, "source": "=A1*2"},
            ])
            book.save_module("rules", module_source, [], fingerprint=book.code()["fingerprint"])
            book.save_binding(
                "cell_change",
                {"kind": "range", "reference": "Sheet1!A1:A1"},
                "rules",
                "mark_edit",
                required=True,
                fingerprint=book.code()["fingerprint"],
            )
            activation_key = book.code()["activation_key"]
            local.approve(activation_key)
            deadline = time.monotonic() + 5  # The owner channel delivers it in the background.
            while not book.code()["approved"]:
                self.assertLess(time.monotonic(), deadline, "Approval did not reach the workbook")
                time.sleep(0.02)

            # Confirm the handler runs on a normal managed edit to A1.
            book.set(1, 1, "6")
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            after_managed = _cell_map(book.read("Sheet1", 1, 1, 1, 26, calculation="fresh"))
            self.assertEqual(after_managed[(1, 2)]["value"], 12)
            self.assertEqual(after_managed[(1, 26)]["value"], "HANDLER_RAN")

            # Clear the marker cell via an edit outside A1:A1 so handler does not fire.
            book.apply("edit", "Sheet1", cells=[{"row": 1, "col": 26, "clear": True}])
            self.assertNotIn((1, 26), _cell_map(book.read("Sheet1", 1, 26, 1, 26, calculation="fresh")))

        local.close()

        # Closed direct SQLite edit to A1 -> 77: must recalculate B1 to 154 without replaying mark_edit.
        sheet_id = self._sheet_id("Sheet1")
        _direct_sql(self.path, [("UPDATE cells SET source='77' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])

        with LocalService(approved_code=[activation_key]) as client, client.open(self.path) as book:
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            reopened = _cell_map(book.read("Sheet1", 1, 1, 1, 26, calculation="fresh"))
            self.assertEqual(reopened[(1, 2)]["value"], 154)
            self.assertNotIn((1, 26), reopened)

            # Open direct SQLite edit to A1 -> 88: refresh recalculates B1 to 176 without replaying mark_edit.
            _direct_sql(self.path, [("UPDATE cells SET source='88' WHERE sheet_id=? AND row=1 AND col=1", (sheet_id,))])
            book.refresh()
            self.assertTrue(book.wait_for_calculation(timeout=5.0)["completed"])
            refreshed = _cell_map(book.read("Sheet1", 1, 1, 1, 26, calculation="fresh"))
            self.assertEqual(refreshed[(1, 2)]["value"], 176)
            self.assertNotIn((1, 26), refreshed)


if __name__ == "__main__":
    unittest.main()
