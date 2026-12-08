# SPDX-License-Identifier: GPL-3.0-only
"""Tests for native format v13 error-literal cell values (cells.kind = 'error')."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from datahorizon.engine import EngineError, Workbook
from datahorizon.formula import CELL_ERRORS
from datahorizon.recovery import inspect_native


def mutate(book, **request):
    return book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=book.state(), **request))


class ErrorLiteralTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "errors.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.sheet = self.book.sheet("Sheet1")

    def version(self):
        return self.book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]

    def cell(self, row, col, *, sheet="Sheet1"):
        cells = self.book.read(sheet, {"r1": row, "c1": col, "r2": row, "c2": col})["cells"]
        return cells[0] if cells else None

    def test_all_nine_error_literals_store_upgrade_v13_and_evaluate(self):
        self.assertEqual(self.version(), 9)
        ordered = sorted(CELL_ERRORS)
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[{"row": i, "col": 1, "source": code.lower(), "kind": "auto"} for i, code in enumerate(ordered, 1)],
        )
        self.assertEqual(self.version(), 13)
        for i, code in enumerate(ordered, 1):
            c = self.cell(i, 1)
            self.assertEqual(c["kind"], "error")
            self.assertEqual(c["input_kind"], "error")
            self.assertEqual(c["source"], code)
            self.assertEqual(c["display"], code)
            self.assertEqual(c["error"], code)
            self.assertIsNone(c["value"])
            self.assertEqual(c["calculation"], "current")

        # Undo restores empty cells without downgrading format_version below 13.
        mutate(self.book, action="undo")
        self.assertIsNone(self.cell(1, 1))
        self.assertEqual(self.version(), 13)
        mutate(self.book, action="redo")
        self.assertEqual(self.cell(1, 1)["kind"], "error")

    def test_text_format_and_apostrophe_keep_error_like_input_as_text(self):
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "style": {"format": "text"}},
                {"row": 2, "col": 1, "style": {"format": "custom", "number_format": "@"}},
                {"row": 3, "col": 1, "source": "'#N/A", "kind": "auto"},
            ],
        )
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "#N/A", "kind": "auto"},
                {"row": 2, "col": 1, "source": "#DIV/0!", "kind": "auto"},
            ],
        )
        self.assertEqual(self.cell(1, 1)["kind"], "text")
        self.assertEqual(self.cell(1, 1)["value"], "#N/A")
        self.assertEqual(self.cell(2, 1)["kind"], "text")
        self.assertEqual(self.cell(2, 1)["value"], "#DIV/0!")
        self.assertEqual(self.cell(3, 1)["kind"], "text")
        self.assertEqual(self.cell(3, 1)["value"], "#N/A")
        # Still v12 because no error-literal cell was written!
        self.assertEqual(self.version(), 12)

    def test_formula_predicates_propagation_and_stored_results(self):
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "#N/A", "kind": "error"},
                {"row": 2, "col": 1, "source": "#DIV/0!", "kind": "error"},
                {"row": 3, "col": 1, "source": "10", "kind": "auto"},
                {"row": 1, "col": 2, "source": "=ISERROR(A1)"},
                {"row": 2, "col": 2, "source": "=ISNA(A1)"},
                {"row": 3, "col": 2, "source": "=ISERR(A1)"},
                {"row": 4, "col": 2, "source": "=ISERR(A2)"},
                {"row": 5, "col": 2, "source": "=ERROR.TYPE(A1)"},
                {"row": 6, "col": 2, "source": "=ERROR.TYPE(A2)"},
                {"row": 7, "col": 2, "source": "=IFERROR(A2, 99)"},
                {"row": 8, "col": 2, "source": "=IFNA(A1, 42)"},
                {"row": 9, "col": 2, "source": "=A2+1"},
                {"row": 10, "col": 2, "source": "=SUM(A1:A3)"},
                {"row": 11, "col": 2, "source": "=COUNT(A1:A3)"},
                {"row": 12, "col": 2, "source": "=COUNTA(A1:A3)"},
            ],
        )
        self.assertEqual(self.cell(1, 2)["value"], True)
        self.assertEqual(self.cell(2, 2)["value"], True)
        self.assertEqual(self.cell(3, 2)["value"], False)
        self.assertEqual(self.cell(4, 2)["value"], True)
        self.assertEqual(self.cell(5, 2)["value"], 7)
        self.assertEqual(self.cell(6, 2)["value"], 2)
        self.assertEqual(self.cell(7, 2)["value"], 99)
        self.assertEqual(self.cell(8, 2)["value"], 42)
        self.assertEqual(self.cell(9, 2)["display"], "#DIV/0!")
        self.assertEqual(self.cell(9, 2)["calculation"], "error")
        self.assertEqual(self.cell(10, 2)["display"], "#N/A")
        self.assertEqual(self.cell(10, 2)["calculation"], "error")
        self.assertEqual(self.cell(11, 2)["value"], 1)
        self.assertEqual(self.cell(12, 2)["value"], 3)

        # Stored results in dh_calc_results survive reopen.
        self.book.close()
        reopened = Workbook(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.read("Sheet1", {"r1": 1, "c1": 2, "r2": 1, "c2": 2})["cells"][0]["value"], True)
        self.assertEqual(reopened.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]["kind"], "error")

    def test_paste_values_find_summary_and_direct_sqlite_gates(self):
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "#VALUE!", "kind": "error"},
                {"row": 2, "col": 1, "source": "5", "kind": "auto"},
            ],
        )
        # Summary counts literal error cells.
        summary = self.book.summary("Sheet1", {"r1": 1, "c1": 1, "r2": 2, "c2": 1})
        self.assertEqual(summary["error_count"], 1)
        self.assertEqual(summary["errors"][0]["code"], "#VALUE!")
        # Find in display matches literal error cells.
        found = self.book.matches(self.sheet, {"r1": 1, "c1": 1, "r2": 2, "c2": 1, "needle": "#VALUE!", "field": "display"})
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["address"], "A1")
        # Paste values preserves literal error cells.
        src = self.cell(1, 1)
        mutate(self.book, action="paste", sheet="Sheet1", row=1, col=3, mode="values", rows=[[src]])
        pasted = self.cell(1, 3)
        self.assertEqual(pasted["kind"], "error")
        self.assertEqual(pasted["source"], "#VALUE!")

        # Recovery inspect succeeds cleanly on valid v13 error cell.
        report = inspect_native(self.path)
        self.assertTrue(report["inputs"]["inputs_valid"])
        self.assertEqual(report["format_version"], 13)

        # Direct SQLite: invalid error string is rejected on open.
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='#BOGUS!' WHERE sheet_id=? AND row=1 AND col=1", (self.sheet,))
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

        # Direct SQLite: valid error literal on format_version < 13 is rejected with FORMAT_VERSION.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='#N/A' WHERE sheet_id=? AND row=1 AND col=1", (self.sheet,))
            db.execute("UPDATE dh_meta SET format_version=12")
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "FORMAT_VERSION")


if __name__ == "__main__":
    unittest.main()
