# SPDX-License-Identifier: GPL-3.0-only
"""Structural maintenance tests (bounded and 10k+ large_structure.py) for v15 data validation rules."""

from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon import large_structure, validations
from datahorizon.engine import MAX_COLS, MAX_ROWS, EngineError, Workbook


class DataValidationStructureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "struct.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def op(self, action, **kwargs):
        return self.book.mutate({
            "action": action,
            "operation_id": str(uuid.uuid4()),
            "expected_state": self.book.state(),
            **kwargs,
        })

    def test_axis_insert_delete_shifts_ranges_anchor_and_formulas(self):
        self.op("sheet_add", name="Lists")
        self.op(
            "edit",
            sheet="Lists",
            cells=[{"row": 2, "col": 1, "source": "Red"}, {"row": 3, "col": 1, "source": "Blue"}],
        )
        r_custom = self.op(
            "validation_set",
            ranges=[[5, 2, 10, 2]],
            type="custom",
            formula1="=B5>A5",
        )["validation"]
        r_list = self.op(
            "validation_set",
            ranges=[[2, 3, 4, 3]],
            type="list",
            formula1="=Lists!$A$2:$A$3",
        )["validation"]
        # Whole-column rule must clamp cleanly on rows_insert without GRID_OVERFLOW!
        r_whole = self.op(
            "validation_set",
            ranges=[[1, 4, MAX_ROWS, 4]],
            type="whole",
            operator="greater_than_or_equal",
            formula1="0",
        )["validation"]

        # Insert 3 rows at row 3 on Sheet1.
        self.op("rows_insert", sheet="Sheet1", start=3, count=3)
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_custom["id"]]["ranges"], [[8, 2, 13, 2]])
        self.assertEqual(by_id[r_custom["id"]]["anchor"], [8, 2])
        self.assertEqual(by_id[r_custom["id"]]["formula1"], "=B8>A8")
        # r_list grew from 2..4 to 2..7.
        self.assertEqual(by_id[r_list["id"]]["ranges"], [[2, 3, 7, 3]])
        # Whole-column rule stays clamped at [1..MAX_ROWS].
        self.assertEqual(by_id[r_whole["id"]]["ranges"], [[1, 4, MAX_ROWS, 4]])

        # Insert 1 row on Lists above row 2 -> cross-sheet list formula shifts to Lists!$A$3:$A$4!
        self.op("rows_insert", sheet="Lists", start=1, count=1)
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_list["id"]]["formula1"], "=Lists!$A$3:$A$4")

        # Delete rows 8..13 on Sheet1 -> r_custom vanishes completely.
        self.op("rows_delete", sheet="Sheet1", start=8, count=6)
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertNotIn(r_custom["id"], by_id)
        self.assertIn(r_list["id"], by_id)

        # Insert columns at col 2 shifts col 3 -> col 5 and col 4 -> col 6.
        self.op("columns_insert", sheet="Sheet1", start=2, count=2)
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_list["id"]]["ranges"], [[2, 5, 7, 5]])
        self.assertEqual(by_id[r_whole["id"]]["ranges"], [[1, 6, MAX_ROWS, 6]])

    def test_grid_overflow_preflight_on_interior_rule_start(self):
        self.op(
            "validation_set",
            ranges=[[MAX_ROWS - 1, 1, MAX_ROWS, 1]],
            type="whole",
            operator="greater_than",
            formula1="0",
        )
        with self.assertRaises(EngineError) as err:
            self.op("rows_insert", sheet="Sheet1", start=1, count=5)
        self.assertEqual(err.exception.body["code"], "GRID_OVERFLOW")

        # Whole-row rule starting at col 1 clamps safely on columns_insert.
        self.op(
            "validation_set",
            ranges=[[1, 1, 1, MAX_COLS]],
            type="decimal",
            operator="greater_than",
            formula1="0",
        )
        self.op("columns_insert", sheet="Sheet1", start=2, count=3)
        rules = validations.list_rules(self.book, sheet="Sheet1")["rules"]
        row_rule = next(r for r in rules if r["type"] == "decimal")
        self.assertEqual(row_rule["ranges"], [[1, 1, 1, MAX_COLS]])

    def test_sheet_rename_duplicate_delete_and_table_rename(self):
        self.op("sheet_add", name="RefSheet")
        self.op(
            "edit",
            sheet="RefSheet",
            cells=[
                {"row": 1, "col": 1, "source": "Status"},
                {"row": 2, "col": 1, "source": "Open"},
                {"row": 3, "col": 1, "source": "Closed"},
            ],
        )
        tbl_id = self.op(
            "sheet_table_save",
            sheet="RefSheet",
            name="Statuses",
            r1=1,
            c1=1,
            r2=3,
            c2=1,
            header_row=True,
            columns=[{"name": "Status"}],
        )["table_id"]

        r_ref = self.op(
            "validation_set",
            sheet="Sheet1",
            ranges=[[1, 1, 5, 1]],
            type="list",
            formula1="=RefSheet!$A$2:$A$3",
        )["validation"]
        r_tbl = self.op(
            "validation_set",
            sheet="Sheet1",
            ranges=[[1, 2, 5, 2]],
            type="list",
            formula1="=Statuses[Status]",
        )["validation"]

        # Rename RefSheet -> LookupSheet rewrites cross-sheet validation formula and stays evaluable.
        self.op("sheet_rename", sheet="RefSheet", name="LookupSheet")
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_ref["id"]]["formula1"], "='LookupSheet'!$A$2:$A$3")
        choices = validations.list_choices(self.book, "Sheet1", 1, 1)
        self.assertEqual([c["display"] for c in choices["choices"]], ["Open", "Closed"])

        # Rename table Statuses -> States and column Status -> State rewrites structured ref.
        self.op(
            "sheet_table_save",
            sheet="LookupSheet",
            table_id=tbl_id,
            name="States",
            r1=1,
            c1=1,
            r2=3,
            c2=1,
            header_row=True,
            columns=[{"name": "State"}],
        )
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_tbl["id"]]["formula1"], "=States[State]")

        # Duplicate Sheet1 -> Sheet1Copy copies rules with fresh UUIDs.
        self.op("sheet_duplicate", sheet="Sheet1", name="Sheet1Copy")
        copy_rules = validations.list_rules(self.book, sheet="Sheet1Copy")["rules"]
        orig_ids = {r["id"] for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(len(copy_rules), 2)
        self.assertTrue(all(r["id"] not in orig_ids for r in copy_rules))

        # Delete LookupSheet rewrites cross-sheet reference on Sheet1 and Sheet1Copy to #REF!.
        self.op("sheet_delete", sheet="LookupSheet")
        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertIn("#REF!", by_id[r_ref["id"]]["formula1"])

    def test_large_structure_path_maintains_validations(self):
        # Populate 10,500 cells directly via SQLite so rows_insert/rows_delete take large_structure.py!
        sid = self.book.sheet("Sheet1")
        self.book.db.executemany(
            "INSERT INTO cells VALUES(?, ?, 1, '1', 'number', '{}')",
            [(sid, r) for r in range(1, 10_501)],
        )
        self.book.db.commit()
        self.book.refresh()

        r_interior = self.op(
            "validation_set",
            sheet="Sheet1",
            ranges=[[100, 2, 200, 2]],
            type="custom",
            formula1="=B100>A100",
        )["validation"]
        r_whole = self.op(
            "validation_set",
            sheet="Sheet1",
            ranges=[[1, 3, MAX_ROWS, 3]],
            type="whole",
            operator="greater_than",
            formula1="0",
        )["validation"]

        req_ins = {"action": "rows_insert", "sheet": "Sheet1", "start": 10, "count": 5}
        self.assertTrue(large_structure.needs_large(self.book, req_ins))
        phases = []
        self.book.mutate({
            **req_ins,
            "operation_id": str(uuid.uuid4()),
            "expected_state": self.book.state(),
        }, large_structure_progress=phases.append)
        self.assertIn("updating_metadata", phases)

        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_interior["id"]]["ranges"], [[105, 2, 205, 2]])
        self.assertEqual(by_id[r_interior["id"]]["anchor"], [105, 2])
        self.assertEqual(by_id[r_interior["id"]]["formula1"], "=B105>A105")
        self.assertEqual(by_id[r_whole["id"]]["ranges"], [[1, 3, MAX_ROWS, 3]])

        req_del = {"action": "rows_delete", "sheet": "Sheet1", "start": 10, "count": 5}
        self.assertTrue(large_structure.needs_large(self.book, req_del))
        phases_del = []
        self.book.mutate({
            **req_del,
            "operation_id": str(uuid.uuid4()),
            "expected_state": self.book.state(),
        }, large_structure_progress=phases_del.append)
        self.assertIn("updating_metadata", phases_del)

        by_id = {r["id"]: r for r in validations.list_rules(self.book, sheet="Sheet1")["rules"]}
        self.assertEqual(by_id[r_interior["id"]]["ranges"], [[100, 2, 200, 2]])
        self.assertEqual(by_id[r_interior["id"]]["anchor"], [100, 2])
        self.assertEqual(by_id[r_interior["id"]]["formula1"], "=B100>A100")


if __name__ == "__main__":
    unittest.main()
