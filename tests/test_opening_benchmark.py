# SPDX-License-Identifier: GPL-3.0-only
"""Opening evidence covers metadata while keeping the database copy off the Python heap."""
from contextlib import closing
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from opening_benchmark import benchmark, fingerprint


class OpeningBenchmarkTests(unittest.TestCase):
    def test_fingerprint_covers_empty_tables_text_and_binary_in_key_order(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE cells (id TEXT PRIMARY KEY, payload)")
            db.executemany("INSERT INTO cells VALUES (?,?)", [("z", 2), ("a", 1)])
            initial = fingerprint(db)
            self.assertEqual(initial[1], 2)
            db.execute("DELETE FROM cells")
            db.executemany("INSERT INTO cells VALUES (?,?)", [("a", 1), ("z", 2)])
            self.assertEqual(fingerprint(db), initial)
            db.execute('CREATE TABLE "meta""data" ("block" INTEGER PRIMARY KEY, digest)')
            empty = fingerprint(db)
            self.assertNotEqual(empty, initial)
            db.execute('INSERT INTO "meta""data" VALUES (1, ?)', (b"\xff\x00",))
            binary = fingerprint(db)
            self.assertNotEqual(binary, empty)
            db.execute('UPDATE "meta""data" SET digest=?', ("ff00",))
            self.assertNotEqual(fingerprint(db), binary)

    def test_geometry_copy_does_not_buffer_a_whole_database(self):
        with patch.object(Path, "read_bytes", side_effect=AssertionError("whole file read")):
            result = benchmark(rows=130, samples=1)
        self.assertTrue(result["logical_content_preserved"])
        self.assertEqual(result["cells"], 130)
        self.assertEqual(result["digested_v9"]["verified_blocks"], 3)
        for name, size in (("legacy", 4096), ("optimized", 8192), ("digested_v9", 8192)):
            self.assertEqual(result[name]["page_bytes"], size)
            self.assertEqual(result[name]["failures"], [])
            self.assertEqual(result[name]["successful"]["samples"], 1)
