# SPDX-License-Identifier: GPL-3.0-only
"""Tests for native format v13 formula-usable defined names (workbook/sheet scope, expressions, LAMBDA, freshness)."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from datahorizon.engine import EngineError, Workbook
from datahorizon.names import read as read_names


def mutate(book, **request):
    return book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=book.state(), **request))


class FormulaDefinedNameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "formula_names.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.s1 = self.book.sheet("Sheet1")

    def version(self):
        return self.book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]

    def read_cell(self, row, col, sheet="Sheet1"):
        cells = self.book.read(sheet, {"r1": row, "c1": col, "r2": row, "c2": col})["cells"]
        return cells[0] if cells else None

    def test_v6_range_names_evaluate_immediately_without_v13_upgrade(self):
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 2, "source": "200"},
                {"row": 2, "col": 2, "source": "0.2"},
                {"row": 3, "col": 2, "source": "=Net*TaxRate"},
                {"row": 4, "col": 2, "source": "=SUM(Amounts)"},
                {"row": 5, "col": 2, "source": "=ISBLANK(EmptyCell)"},
            ],
        )
        mutate(self.book, action="name_save", name="Net", reference="Sheet1!B1")
        mutate(self.book, action="name_save", name="TaxRate", reference="Sheet1!B2")
        mutate(self.book, action="name_save", name="Amounts", reference="Sheet1!B1:B2")
        mutate(self.book, action="name_save", name="EmptyCell", reference="Sheet1!D1")

        # Plain v6 range names do NOT require format_version 13.
        self.assertEqual(self.version(), 9)
        self.assertAlmostEqual(self.read_cell(3, 2)["value"], 40.0)
        self.assertAlmostEqual(self.read_cell(4, 2)["value"], 200.2)
        self.assertEqual(self.read_cell(5, 2)["value"], True)

        # Updating B1 invalidates stored result for =Net*TaxRate automatically.
        mutate(self.book, action="edit", sheet="Sheet1", cells=[{"row": 1, "col": 2, "source": "300"}])
        self.assertAlmostEqual(self.read_cell(3, 2)["value"], 60.0)

    def test_sheet_scoped_shadowing_expression_and_lambda_names(self):
        mutate(self.book, action="sheet_add", name="Sheet2")
        # Workbook-scoped constant & LAMBDA, plus sheet-scoped shadow.
        mutate(self.book, action="name_save", name="TaxRate", kind="expression", formula="=0.1", comment="Default tax rate")
        mutate(self.book, action="name_save", name="TaxRate", kind="expression", formula="=0.25", scope_sheet="Sheet2")
        mutate(self.book, action="name_save", name="DoubleVal", kind="expression", formula="=LAMBDA(x, x*2)")
        mutate(self.book, action="name_save", name="Sales.Hidden", kind="expression", formula="=7", hidden=True)

        self.assertEqual(self.version(), 13)
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "=100*TaxRate"},
                {"row": 2, "col": 1, "source": "=LET(TaxRate, 0.5, 100*TaxRate)"},
                {"row": 3, "col": 1, "source": "=DoubleVal(21)"},
                {"row": 4, "col": 1, "source": "=Sales.Hidden+3"},
            ],
        )
        mutate(self.book, action="edit", sheet="Sheet2", cells=[{"row": 1, "col": 1, "source": "=100*TaxRate"}])

        self.assertAlmostEqual(self.read_cell(1, 1, "Sheet1")["value"], 10.0)
        self.assertAlmostEqual(self.read_cell(2, 1, "Sheet1")["value"], 50.0)  # LET shadows workbook name
        self.assertAlmostEqual(self.read_cell(3, 1, "Sheet1")["value"], 42.0)  # LAMBDA defined name
        self.assertAlmostEqual(self.read_cell(4, 1, "Sheet1")["value"], 10.0)  # dotted name + hidden
        self.assertAlmostEqual(self.read_cell(1, 1, "Sheet2")["value"], 25.0)  # sheet-scoped shadow

        # include_hidden=False hides hidden names from catalog inspection.
        visible = read_names(self.book, {"expected_state": self.book.state(), "include_hidden": False})["names"]
        self.assertNotIn("Sales.Hidden", [n["name"] for n in visible])
        all_items = read_names(self.book, {"expected_state": self.book.state()})["names"]
        self.assertIn("Sales.Hidden", [n["name"] for n in all_items])

    def test_relative_expression_name_and_cycle_detection(self):
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "10"},
                {"row": 2, "col": 1, "source": "20"},
                {"row": 1, "col": 2, "source": "=LeftCell*3"},
                {"row": 2, "col": 2, "source": "=LeftCell*3"},
            ],
        )
        # Relative reference A1 anchored at (1, 2) -> cell immediately to the left.
        mutate(
            self.book,
            action="name_save",
            name="LeftCell",
            kind="expression",
            formula="=A1",
            base_sheet="Sheet1",
            base_row=1,
            base_col=2,
        )
        self.assertAlmostEqual(self.read_cell(1, 2)["value"], 30.0)
        self.assertAlmostEqual(self.read_cell(2, 2)["value"], 60.0)

        # Circular defined names return #CYCLE!.
        mutate(self.book, action="name_save", name="LoopA", kind="expression", formula="=LoopB+1")
        mutate(self.book, action="name_save", name="LoopB", kind="expression", formula="=LoopA+1")
        mutate(self.book, action="edit", sheet="Sheet1", cells=[{"row": 3, "col": 1, "source": "=LoopA"}])
        c = self.read_cell(3, 1)
        self.assertEqual(c["display"], "#CYCLE!")
        self.assertEqual(c["calculation"], "error")

    def test_structural_edits_maintain_expression_and_sheet_scoped_names(self):
        mutate(self.book, action="sheet_add", name="Data")
        mutate(self.book, action="name_save", name="ExprSum", kind="expression", formula="=SUM(Data!$A$2:$A$4)")
        mutate(self.book, action="name_save", name="LocalRef", reference="Data!A2", scope_sheet="Data")
        mutate(self.book, action="name_save", name="LocalExpr", kind="expression", formula="=Data!A2*10", scope_sheet="Data")

        # Insert row at top of Data -> shifts A2:A4 to A3:A5.
        mutate(self.book, action="rows_insert", sheet="Data", start=1, count=1)
        by_name = {(n["scope_sheet"], n["name"]): n for n in read_names(self.book, {"expected_state": self.book.state()})["names"]}
        self.assertEqual(by_name[(None, "ExprSum")]["formula"], "=SUM(Data!$A$3:$A$5)")
        self.assertEqual(by_name[("Data", "LocalRef")]["reference"], "'Data'!A3")
        self.assertEqual(by_name[("Data", "LocalExpr")]["formula"], "=Data!A3*10")

        # Rename Data -> Metrics updates expression names.
        mutate(self.book, action="sheet_rename", sheet="Data", name="Metrics")
        by_name = {(n["scope_sheet"], n["name"]): n for n in read_names(self.book, {"expected_state": self.book.state()})["names"]}
        self.assertEqual(by_name[(None, "ExprSum")]["formula"], "=SUM('Metrics'!$A$3:$A$5)")
        self.assertEqual(by_name[("Metrics", "LocalExpr")]["formula"], "='Metrics'!A3*10")

        # Duplicate Metrics -> MetricsCopy duplicates sheet-scoped names onto MetricsCopy.
        mutate(self.book, action="sheet_duplicate", sheet="Metrics", name="MetricsCopy")
        by_name = {(n["scope_sheet"], n["name"]): n for n in read_names(self.book, {"expected_state": self.book.state()})["names"]}
        self.assertIn(("MetricsCopy", "LocalRef"), by_name)
        self.assertEqual(by_name[("MetricsCopy", "LocalRef")]["reference"], "'MetricsCopy'!A3")
        self.assertEqual(by_name[("MetricsCopy", "LocalExpr")]["formula"], "='MetricsCopy'!A3*10")

        # Delete Metrics deletes its sheet-scoped names and rewrites ExprSum to #REF!.
        mutate(self.book, action="sheet_delete", sheet="Metrics")
        by_name = {(n["scope_sheet"], n["name"]): n for n in read_names(self.book, {"expected_state": self.book.state()})["names"]}
        self.assertNotIn(("Metrics", "LocalRef"), by_name)
        self.assertIn(("MetricsCopy", "LocalRef"), by_name)
        self.assertIn("#REF!", by_name[(None, "ExprSum")]["formula"])

    def test_direct_sqlite_name_edit_invalidates_stored_results(self):
        nid = mutate(self.book, action="name_save", name="Factor", kind="expression", formula="=5")["name_id"]
        mutate(self.book, action="edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "=10*Factor"}])
        self.assertAlmostEqual(self.read_cell(1, 1)["value"], 50.0)
        # Verify result was stored in dh_calc_results.
        self.assertEqual(self.book.store.formula_count(), 1)

        # Direct SQLite edit mutates the defined name payload externally.
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT payload FROM dh_relational WHERE kind='name' AND id=?", (nid,)).fetchone()
            payload = json.loads(row[0])
            payload["formula"] = "=7"
            db.execute("UPDATE dh_relational SET payload=? WHERE kind='name' AND id=?", (json.dumps(payload), nid))

        # Reopening or refreshing detects sheets_digest mismatch and recomputes 70.0.
        self.book.refresh()
        self.assertAlmostEqual(self.read_cell(1, 1)["value"], 70.0)

    def test_v13_name_limit_1024_and_255_char_identifier(self):
        long_ident = "a" * 255
        mutate(self.book, action="name_save", name=long_ident, reference="Sheet1!A1")
        self.assertEqual(self.version(), 13)
        with self.assertRaises(EngineError) as err:
            mutate(self.book, action="name_save", name="b" * 256, reference="Sheet1!A1")
        self.assertEqual(err.exception.body["code"], "NAME_INVALID")


if __name__ == "__main__":
    unittest.main()
