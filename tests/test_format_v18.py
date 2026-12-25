# SPDX-License-Identifier: GPL-3.0-only
"""Native format 18: typed cell values computed by SQLite, and the upgrade that adds them."""

from contextlib import closing
import hashlib
import math
from pathlib import Path
import random
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from datahorizon import cell_values
from datahorizon.engine import EngineError, Workbook, typed
from test_format_v9 import make_workbook_at_level, mutate

SAMPLES = [
    "", "0", "007", "+5", "-5", "--5", "+-5", ".5", "5.", ".", "+", "-", "-.5e3", "1e5", "1E+05", "1e", "e5", "1e+",
    "1.2.3", "1,5", " 5", "5 ", "TRUE", "false", "tRuE", "True ", "trues", "'", "'5", "''x", "=", "=A1", "=1+1",
    "#N/A", "#n/a", "#DIV/0!", "#nope", "#", "1-2", "555-1234", "2026-01-01", "\u00e9", "0x10", "1_000", "inf", "nan",
    "-0", "9007199254740991", "1e22", "0.1", "a\nb", "1\n", "%", "*", "[a]", "?", "19.99", "-19.99", "1e-7",
]
TEMPORALS = {"date": ["2024-02-29"], "time": ["12:34:56", "12:34:56.123456"], "datetime": ["2024-02-29T12:34:56.5"]}


def upgrade(book):
    book.db.execute("BEGIN IMMEDIATE")
    try:
        book.deadline = time.monotonic() + 30
        book.ensure_v18()
        book.db.execute("UPDATE dh_meta SET revision=revision+1")
        book.db.execute("COMMIT")
    except BaseException:
        book.db.execute("ROLLBACK")
        raise


def values(path, columns="row,col," + cell_values.cell_sql()):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(f"SELECT {columns} FROM cells ORDER BY sheet_id,row,col").fetchall()


class TypedValueTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(f"CREATE TABLE c(source TEXT,kind TEXT,value GENERATED ALWAYS AS ({cell_values.VALUE_SQL}) STORED)")

    def stored(self, source, kind="auto"):
        self.db.execute("DELETE FROM c")
        self.db.execute("INSERT INTO c(source,kind) VALUES(?,?)", (source, kind))
        return self.db.execute(f"SELECT {cell_values.cell_sql('c')} FROM c").fetchone()[0]

    def check(self, source, kind="auto", *, digits=None):
        try:
            item = typed({"source": source, "kind": kind, "style": {}})
        except EngineError:
            return False
        want = str(item["value"]) if item["kind"] in TEMPORALS else item["value"]
        got = self.stored(source, kind)
        if type(want) is float and digits:
            self.assertTrue(math.isclose(want, got, rel_tol=10 ** -digits), (source, kind, want, got))
        else:
            self.assertEqual((want, isinstance(want, str)), (got, isinstance(got, str)), (source, kind))
        return True

    def test_every_kind_agrees_with_the_engine(self):
        kinds = ("auto", "text", "number", "boolean", "null", "error", "formula", "unmaintained")
        compared = sum(self.check(source, kind) for kind in kinds for source in SAMPLES)
        compared += sum(self.check(source, kind) for kind, sources in TEMPORALS.items() for source in sources)
        self.assertGreater(compared, 200)

    def test_random_inputs_agree_with_the_engine(self):
        rnd = random.Random(18)
        for _ in range(8000):
            self.check("".join(rnd.choice("0123456789.+-eE'=#tT aF") for _ in range(rnd.randint(1, 8))), digits=15)

    def test_everyday_decimals_match_exactly(self):
        rnd = random.Random(18)
        for places in range(0, 7):
            for _ in range(1000):
                self.check(f"{rnd.uniform(-1e6, 1e6):.{places}f}")

    def test_non_ascii_digits_are_a_documented_difference(self):
        self.assertEqual(typed({"source": "\u0663", "kind": "auto", "style": {}})["value"], 3.0)
        self.assertEqual(self.stored("\u0663"), "\u0663")


class FormatV18Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "v18.dhwb"

    def workbook(self):
        book = Workbook(self.path, create=True)
        self.addCleanup(book.close)
        mutate(book, action="edit", sheet="Sheet1", cells=[
            {"row": 1, "col": 1, "source": "Item"}, {"row": 1, "col": 2, "source": "Qty"},
            {"row": 2, "col": 1, "source": "Bolts", "style": {"bold": True}}, {"row": 2, "col": 2, "source": "10"},
            {"row": 3, "col": 1, "source": "'7"}, {"row": 3, "col": 2, "source": "=B2*2"}])
        return book

    def test_stored_definition_is_pinned(self):
        # Every version 18 file stores this text. Changing it makes existing files fail the schema check.
        digest = hashlib.sha256((cell_values.CELLS + cell_values.STATE).encode()).hexdigest()
        self.assertEqual(digest, "0747f74011bb14b05bc37a4392a8011a20f371ef682ed898b2828d0503eec750")

    def test_text_is_not_stored_twice(self):
        upgrade(self.workbook())
        self.assertEqual(values(self.path, "row,col,value"),
                         [(1, 1, None), (1, 2, None), (2, 1, None), (2, 2, 10), (3, 1, None), (3, 2, None)])

    def test_new_files_do_not_start_at_v18(self):
        self.assertEqual(self.workbook().info()["format_version"], 9)

    def test_upgrade_keeps_cells_and_reopens(self):
        book = self.workbook()
        before = values(self.path, "sheet_id,row,col,source,kind,style")
        upgrade(book)
        book.close()
        self.assertEqual(values(self.path, "sheet_id,row,col,source,kind,style"), before)
        self.assertEqual(values(self.path), [(1, 1, "Item"), (1, 2, "Qty"), (2, 1, "Bolts"), (2, 2, 10), (3, 1, "7"), (3, 2, None)])
        for readonly in (True, False):
            with closing(Workbook(self.path, readonly=readonly)) as again:
                self.assertEqual(again.info()["format_version"], 18)
                self.assertEqual([cell["value"] for cell in again.read("Sheet1", dict(r1=3, c1=1, r2=3, c2=2))["cells"]], ["7", 20])

    def test_upgrade_from_every_older_format(self):
        for level in range(1, 9):
            with self.subTest(level=level):
                path = Path(self.temp.name) / f"old{level}.dhwb"
                make_workbook_at_level(path, level)
                with closing(Workbook(path)) as book:
                    upgrade(book)
                with closing(Workbook(path)) as book:
                    self.assertEqual(book.info()["format_version"], 18)
                self.assertEqual(values(path), [(1, 1, 123)])

    def test_failed_upgrade_leaves_the_file_unchanged(self):
        book = self.workbook()
        before = values(self.path, "*")
        with mock.patch.object(cell_values, "STATE", "CREATE TABLE broken("), self.assertRaises(sqlite3.Error):
            upgrade(book)
        self.assertEqual(book.info()["format_version"], 9)
        self.assertEqual(values(self.path, "*"), before)
        mutate(book, action="edit", sheet="Sheet1", cells=[{"row": 4, "col": 1, "source": "after"}])

    def test_edits_undo_and_outside_writes_keep_values_current(self):
        book = self.workbook()
        upgrade(book)
        book.refresh()
        mutate(book, action="edit", sheet="Sheet1", cells=[{"row": 2, "col": 2, "source": "12.5"}])
        self.assertIn((2, 2, 12.5), values(self.path))
        mutate(book, action="undo")
        self.assertIn((2, 2, 10), values(self.path))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='40' WHERE row=2 AND col=2")
        self.assertIn((2, 2, 40), values(self.path))
        with self.assertRaises(sqlite3.Error), closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE cells SET value=1")

    def test_structural_edits_and_copies(self):
        book = self.workbook()
        upgrade(book)
        book.refresh()
        mutate(book, action="rows_insert", sheet="Sheet1", start=2, count=2)
        self.assertIn((4, 2, 10), values(self.path))
        mutate(book, action="columns_delete", sheet="Sheet1", start=1, count=1)
        self.assertEqual(values(self.path), [(1, 1, "Qty"), (4, 1, 10), (5, 1, None)])
        mutate(book, action="sheet_duplicate", sheet="Sheet1", name="Copy")
        self.assertEqual(len(values(self.path)), 6)
        copy = Path(self.temp.name) / "copy.dhwb"
        book.snapshot(str(copy))
        self.assertEqual(values(copy), values(self.path))

    def test_changed_definitions_are_refused(self):
        book = self.workbook()
        upgrade(book)
        book.close()
        for statement in ("DROP TABLE dh_source_state", "UPDATE dh_meta SET format_version=17",
                          "ALTER TABLE cells ADD COLUMN extra TEXT"):
            with self.subTest(statement=statement):
                path = Path(self.temp.name) / "changed.dhwb"
                path.write_bytes(self.path.read_bytes())
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(statement)
                with self.assertRaises(EngineError) as caught:
                    Workbook(path).close()
                self.assertEqual(caught.exception.body["code"], "SCHEMA_CHANGED")


if __name__ == "__main__":
    unittest.main()
