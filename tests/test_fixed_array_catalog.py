# SPDX-License-Identifier: GPL-3.0-only
"""Native fixed-array experiments. Keep the public gate closed until managed edits are protected."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon import engine, fixed_arrays as fixed
from datahorizon.calculation_freshness import sheets_digest
from datahorizon.engine import EngineError, Workbook, encoded
from datahorizon.recovery import inspect_native


def op(book, action, **args):
    return book.mutate(dict(action=action, operation_id=uuid.uuid4().hex, expected_state=book.state(), **args))


def cell(book, row, col):
    cells = book.read("Sheet1", dict(r1=row, r2=row, c1=col, c2=col))["cells"]
    return cells[0] if cells else None


class FixedArrayCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "array.dhwb"
        self.enterContext(patch.object(engine, "MAX_NATIVE_FORMAT", 17))
        with closing(Workbook(self.path, create=True)) as book:
            self.sid = book.sheet("Sheet1")
            op(book, "edit", cells=[
                dict(row=r, col=c, source=str(2 * (r - 1) + c))
                for r in range(1, 4) for c in range(1, 3)
            ] + [
                dict(row=1, col=3, source="=A1:A3*B1:B3"),
                dict(row=2, col=3, source="", style={"bold": True}),
                dict(row=1, col=4, source="=SUM(C2:C3)"),
                dict(row=1, col=5, source="=SUM(A1:A3*B1:B3)", kind="formula"),
                dict(row=1, col=6, source="=E1+1"),
            ])
            self.revision = book.state().split(":")[-1]
            book.db.execute("BEGIN IMMEDIATE")
            fixed.store(book, self.sid, [[1, 3, 3, 3], [1, 5, 1, 5]])
            fixed.validate_workbook(book.db, time.monotonic() + 1)
            book.db.execute("COMMIT")

    def direct(self, sql, params=()):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(sql, params)
            db.commit()

    def set_ranges(self, ranges):
        self.direct("UPDATE dh_objects SET payload=? WHERE namespace='fixed_arrays'", (encoded({"ranges": ranges}),))


class CatalogTests(FixedArrayCase):
    def test_disabled_gate_and_downgraded_catalog(self):
        with patch.object(engine, "MAX_NATIVE_FORMAT", 16):
            with self.assertRaises(EngineError) as error:
                Workbook(self.path)
            self.assertEqual(error.exception.body["code"], "FORMAT_VERSION")
        self.direct("UPDATE dh_meta SET format_version=16")
        with self.assertRaises(EngineError) as error:
            Workbook(self.path)
        self.assertEqual(error.exception.body["code"], "INVALID_FORMAT")

    def test_migration_rolls_back(self):
        path = self.path.with_name("rollback.dhwb")
        with closing(Workbook(path, create=True)) as book:
            book.db.execute("BEGIN IMMEDIATE")
            try:
                fixed.store(book, book.sheet("Sheet1"), [[1, 1, 1, 1]])
                with self.assertRaises(EngineError):
                    fixed.validate_workbook(book.db, time.monotonic() + 1)
            finally:
                book.db.execute("ROLLBACK")
            self.assertEqual(book.info()["format_version"], 9)
            self.assertFalse(book.fixed_arrays)
            self.assertEqual(book.db.execute("SELECT count(*) FROM dh_objects").fetchone()[0], 0)
            self.assertFalse(book.db.execute("SELECT 1 FROM sqlite_schema WHERE name='dh_cell_attachments'").fetchone())

    def test_first_child_and_consumers(self):
        for kwargs in ({}, {"readonly": True}, {"store": False}):
            with self.subTest(kwargs=kwargs), closing(Workbook(self.path, **kwargs)) as book:
                self.assertEqual(cell(book, 3, 3)["value"], 30)
                self.assertEqual(cell(book, 1, 4)["value"], 42)
                self.assertEqual(cell(book, 1, 6)["value"], 45)
                self.assertTrue(cell(book, 2, 3)["style"]["bold"])
                self.assertEqual(book.calculator(transactional=True).cell(self.sid, 3, 3), 30)
                self.assertEqual(book.state().split(":")[-1], self.revision)
                if book.store:
                    for col in range(3, 7):
                        self.assertFalse(book.store.result((self.sid, 1, col))[0])

    def test_worker_recalculates_children_after_edit_and_history(self):
        with closing(Workbook(self.path)) as book:
            book.start_calculation_worker()
            self.assertEqual(cell(book, 3, 3)["value"], 30)
            self.assertEqual(cell(book, 1, 6)["value"], 45)
            op(book, "edit", cells=[dict(row=3, col=1, source="10")])
            self.assertEqual(cell(book, 1, 4)["value"], 72)
            self.assertEqual(cell(book, 3, 3)["value"], 60)
            self.assertEqual(cell(book, 1, 6)["value"], 75)
            op(book, "undo")
            self.assertEqual(cell(book, 3, 3)["value"], 30)
            op(book, "redo")
            self.assertEqual(cell(book, 1, 4)["value"], 72)
            self.assertEqual(book.session.result((self.sid, 1, 3)), (True, 2))
        with closing(Workbook(self.path)) as book:
            self.assertEqual(cell(book, 3, 3)["value"], 60)

    def test_direct_resize_and_invalid_child_refresh(self):
        calls = []
        with closing(Workbook(self.path, handler=lambda *args: calls.append(args))) as book:
            initial = sheets_digest(book.db)
            self.assertEqual(cell(book, 3, 3)["value"], 30)
            self.set_ranges([[1, 3, 2, 3], [1, 5, 1, 5]])
            book.refresh()
            self.assertNotEqual(initial, sheets_digest(book.db))
            self.assertIsNone(cell(book, 3, 3))
            self.assertEqual(cell(book, 1, 4)["value"], 12)
            self.direct("UPDATE cells SET source='42' WHERE row=2 AND col=3")
            with self.assertRaises(EngineError) as error:
                book.refresh()
            self.assertEqual(error.exception.body["code"], "INVALID_FORMAT")
            self.direct("UPDATE cells SET source='' WHERE row=2 AND col=3")
            self.assertEqual(cell(book, 2, 3)["value"], 12)
            self.assertEqual(book.state().split(":")[-1], self.revision)
            self.assertFalse(calls)

    def test_adding_only_metadata_invalidates_durable_scalar_results(self):
        self.direct("DELETE FROM dh_objects WHERE namespace='fixed_arrays'")
        with closing(Workbook(self.path)) as book:
            self.assertEqual(cell(book, 1, 4)["value"], 0)
            self.assertEqual(book.store.result((self.sid, 1, 4)), (True, 0))
        self.direct("INSERT INTO dh_objects VALUES('fixed_arrays','ranges',?,?)",
                    (self.sid, encoded({"ranges": [[1, 3, 3, 3]]})))
        with closing(Workbook(self.path)) as book:
            self.assertFalse(book.store.result((self.sid, 1, 4))[0])
            self.assertEqual(cell(book, 1, 4)["value"], 42)
            self.assertFalse(book.store.result((self.sid, 1, 4))[0])

    def test_fixed_target_blocks_dynamic_in_worker(self):
        self.direct("UPDATE cells SET source='=42' WHERE row=1 AND col=3")
        self.direct("UPDATE cells SET source='=SEQUENCE(1,2)' WHERE row=3 AND col=2")
        with closing(Workbook(self.path)) as book:
            book.start_calculation_worker()
            self.assertEqual(cell(book, 3, 2)["display"], "#SPILL!")
            self.assertEqual(cell(book, 3, 3)["value"], 42)

    def test_recovery_and_snapshot(self):
        target = self.path.with_name("copy.dhwb")
        with closing(Workbook(self.path)) as book:
            book.snapshot(target)
        self.assertTrue(inspect_native(target)["inputs"]["inputs_valid"])
        with closing(Workbook(target, readonly=True)) as book:
            self.assertEqual(cell(book, 3, 3)["value"], 30)
        self.direct("DELETE FROM cells WHERE row=1 AND col=3")
        with self.assertRaises(EngineError) as error:
            inspect_native(self.path)
        self.assertEqual(error.exception.body["code"], "INVALID_FORMAT")

    def test_tampered_cells_and_merge(self):
        sql = "UPDATE cells SET kind=?,source=? WHERE row=? AND col=3"
        for kind, source, row in (("text", "=1", 1), ("formula", "=(", 1), ("auto", "12", 1),
                                  ("null", "", 2), ("text", "", 2), ("formula", "=2", 2)):
            with self.subTest(kind=kind, row=row):
                self.direct(sql, (kind, source, row))
                with self.assertRaises(EngineError) as error:
                    Workbook(self.path)
                self.assertEqual(error.exception.body["code"], "INVALID_FORMAT")
                self.direct(sql, ("auto", "=1" if row == 1 else "", row))
        self.direct("INSERT INTO dh_objects VALUES('merges','ranges',?,?)",
                    (self.sid, encoded({"ranges": [[3, 2, 3, 4]]})))
        with self.assertRaisesRegex(EngineError, "merge"):
            Workbook(self.path)

    def test_invalid_catalog(self):
        for ranges in ([], [None], [[1, 3, 0, 3]], [[True, 3, 1, 3]], [[1, 3, 2, 16385]],
                       [[1, 3, 2, 3], [2, 3, 3, 3]], [[1, 5, 1, 5], [1, 3, 3, 3]],
                       [[1, 3, 1, 3]] * 2, [[1, 3, 1, 3, 1]]):
            with self.subTest(ranges=ranges):
                self.set_ranges(ranges)
                with self.assertRaises(EngineError) as error:
                    Workbook(self.path)
                self.assertEqual(error.exception.body["code"], "INVALID_FORMAT")
        self.direct("""UPDATE dh_objects SET payload='{"ranges":[],"ranges":[[1,3,1,3]]}'""")
        with self.assertRaisesRegex(EngineError, "Duplicate"):
            Workbook(self.path)

    def test_catalog_bounds(self):
        for ranges in ([[1, 3, 65537, 3]], [[1, c, 65536, c] for c in range(1, 6)],
                       [[1, c, 1, c] for c in range(1, fixed.MAX_ARRAYS + 2)]):
            self.set_ranges(ranges)
            with self.assertRaises(EngineError) as error:
                Workbook(self.path)
            self.assertEqual(error.exception.body["code"], "LIMIT")
