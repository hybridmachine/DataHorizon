# SPDX-License-Identifier: GPL-3.0-only
"""Tests for native format v13 sheet_table, auto_filter, and ECMA-376 structured references."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from datahorizon.engine import EngineError, Workbook
from datahorizon.sheet_tables import read as read_tables, tables as load_tables


def mutate(book, **request):
    return book.mutate(dict(operation_id=str(uuid.uuid4()), expected_state=book.state(), **request))


class SheetTableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "tables.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.s1 = self.book.sheet("Sheet1")

    def version(self):
        return self.book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]

    def read_cell(self, row, col, sheet="Sheet1"):
        cells = self.book.read(sheet, {"r1": row, "c1": col, "r2": row, "c2": col})["cells"]
        return cells[0] if cells else None

    def seed_sales(self):
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "Item"},
                {"row": 1, "col": 2, "source": "Qty"},
                {"row": 1, "col": 3, "source": "Unit '[USD']"},
                {"row": 1, "col": 4, "source": "Total"},
                {"row": 2, "col": 1, "source": "Pens"},
                {"row": 2, "col": 2, "source": "3"},
                {"row": 2, "col": 3, "source": "4"},
                {"row": 2, "col": 4, "source": "=[@Qty]*[@[Unit ''[USD'']]]"},
                {"row": 3, "col": 1, "source": "Ink"},
                {"row": 3, "col": 2, "source": "5"},
                {"row": 3, "col": 3, "source": "2"},
                {"row": 3, "col": 4, "source": "=Sales[@Qty]*Sales[@[Unit ''[USD'']]]"},
                {"row": 4, "col": 1, "source": "Sum"},
                {"row": 4, "col": 4, "source": "=SUM(Sales[Total])"},
            ],
        )
        return mutate(
            self.book,
            action="sheet_table_save",
            sheet="Sheet1",
            name="Sales",
            r1=1,
            c1=1,
            r2=4,
            c2=4,
            header_row=True,
            totals_row=True,
            style={"name": "TableStyleMedium2", "show_row_stripes": True},
        )["table_id"]

    def test_unparseable_scope_cannot_partially_rename_tables(self):
        from datahorizon.sheet_tables import rewrite_structured_refs
        formula = "=LET(x, [1]Sheet1!A1, SUM(Sales) + SUM(Sales[Col]))"
        with self.assertRaises(EngineError) as caught:
            rewrite_structured_refs(formula, "Sales", "Revenue")
        self.assertEqual(caught.exception.body["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")
        self.assertEqual(rewrite_structured_refs(formula, "Other", "Revenue"), formula)

    def test_structured_references_all_ecma_forms(self):
        tid = self.seed_sales()
        self.assertEqual(self.version(), 13)
        cat = read_tables(self.book, {"expected_state": self.book.state()})
        self.assertEqual(len(cat["tables"]), 1)
        self.assertEqual([c["name"] for c in cat["tables"][0]["columns"]], ["Item", "Qty", "Unit '[USD']", "Total"])

        # Implicit [@Col] and explicit Sales[@Col] with escaped brackets.
        self.assertAlmostEqual(self.read_cell(2, 4)["value"], 12.0)
        self.assertAlmostEqual(self.read_cell(3, 4)["value"], 10.0)
        self.assertAlmostEqual(self.read_cell(4, 4)["value"], 22.0)

        # Compound item specifiers, column spans, bare table, and error cases.
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 6, "source": "=SUM(Sales[Qty])"},
                {"row": 2, "col": 6, "source": "=SUM(Sales[[#Data],[Qty]:[Total]])"},
                {"row": 3, "col": 6, "source": "=COUNTA(Sales[[#Headers],[Item]:[Total]])"},
                {"row": 4, "col": 6, "source": "=Sales[[#Totals],[Total]]"},
                {"row": 5, "col": 6, "source": "=ROWS(Sales[#All])"},
                {"row": 6, "col": 6, "source": "=ROWS(Sales[#Data])"},
                {"row": 7, "col": 6, "source": "=ROWS(Sales[[#Headers]:[#Data],[Item]])"},
                {"row": 8, "col": 6, "source": "=ROWS(Sales[[#Data]:[#Totals],[Item]])"},
                {"row": 9, "col": 6, "source": "=SUM(Sales)"},  # bare table -> #Data
                {"row": 10, "col": 6, "source": "=XLOOKUP(\"Ink\", Sales[Item], Sales[Total])"},
                {"row": 2, "col": 7, "source": "=Sales[@Qty]*10"},  # @ on same row outside table cols
                {"row": 12, "col": 6, "source": "=Sales[@Qty]"},  # @ outside table rows -> #VALUE!
                {"row": 13, "col": 6, "source": "=Sales[MissingCol]"},  # -> #REF!
                {"row": 14, "col": 6, "source": "=NoSuchTable[Qty]"},  # -> #NAME?
            ],
        )
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)
        self.assertAlmostEqual(self.read_cell(2, 6)["value"], 3 + 4 + 12 + 5 + 2 + 10)
        self.assertEqual(self.read_cell(3, 6)["value"], 4)
        self.assertAlmostEqual(self.read_cell(4, 6)["value"], 22.0)
        self.assertEqual(self.read_cell(5, 6)["value"], 4)
        self.assertEqual(self.read_cell(6, 6)["value"], 2)
        self.assertEqual(self.read_cell(7, 6)["value"], 3)
        self.assertEqual(self.read_cell(8, 6)["value"], 3)
        self.assertAlmostEqual(self.read_cell(9, 6)["value"], 3 + 4 + 12 + 5 + 2 + 10)
        self.assertAlmostEqual(self.read_cell(10, 6)["value"], 10.0)
        self.assertAlmostEqual(self.read_cell(2, 7)["value"], 30.0)
        self.assertEqual(self.read_cell(12, 6)["display"], "#VALUE!")
        self.assertEqual(self.read_cell(13, 6)["display"], "#REF!")
        self.assertEqual(self.read_cell(14, 6)["display"], "#NAME?")
        self.assertIsNotNone(tid)

    def test_rename_table_and_column_rewrites_formulas_and_supports_undo(self):
        tid = self.seed_sales()
        mutate(self.book, action="edit", sheet="Sheet1", cells=[{"row": 1, "col": 6, "source": "=SUM(Sales[Qty])"}])
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)

        mutate(
            self.book,
            action="sheet_table_save",
            table_id=tid,
            name="Orders",
            columns=["Item", "Quantity", "Unit '[USD']", "Total"],
        )
        self.assertEqual(self.book.raw(self.s1, 1, 6)["source"], "=SUM(Orders[Quantity])")
        self.assertEqual(self.book.raw(self.s1, 2, 4)["source"], "=[@Quantity]*[@[Unit ''[USD'']]]")
        self.assertEqual(self.book.raw(self.s1, 3, 4)["source"], "=Orders[@Quantity]*Orders[@[Unit ''[USD'']]]")
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)
        self.assertAlmostEqual(self.read_cell(4, 4)["value"], 22.0)

        # Undo atomically reverses BOTH the table rename and the rewritten formulas!
        mutate(self.book, action="undo")
        self.assertEqual(self.book.raw(self.s1, 1, 6)["source"], "=SUM(Sales[Qty])")
        self.assertEqual(self.book.raw(self.s1, 2, 4)["source"], "=[@Qty]*[@[Unit ''[USD'']]]")
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)

    def test_structural_edits_and_header_protection(self):
        self.seed_sales()
        # Deleting only the header row is rejected with TABLE_HEADER_CHANGE.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, action="rows_delete", sheet="Sheet1", start=1, count=1)
        self.assertEqual(err.exception.body["code"], "TABLE_HEADER_CHANGE")

        # Inserting a row inside the table expands r2 from 4 -> 5.
        mutate(self.book, action="rows_insert", sheet="Sheet1", start=3, count=1)
        t = load_tables(self.book.db, self.s1)[0][2]
        self.assertEqual((t["r1"], t["r2"]), (1, 5))

        # Inserting a column inside the table adds Column5 and shifts Total.
        mutate(self.book, action="columns_insert", sheet="Sheet1", start=3, count=1)
        t = load_tables(self.book.db, self.s1)[0][2]
        self.assertEqual((t["c1"], t["c2"]), (1, 5))
        self.assertEqual(len(t["columns"]), 5)
        self.assertEqual(t["columns"][2]["name"], "Column5")

        # Duplicating the sheet disambiguates table name to Sales_2 and rewrites formulas on the copy.
        mutate(self.book, action="sheet_duplicate", sheet="Sheet1", name="Copy")
        copy_id = self.book.sheet("Copy")
        copy_tbl = load_tables(self.book.db, copy_id)[0][2]
        self.assertEqual(copy_tbl["name"], "Sales_2")
        self.assertIn("Sales_2[Total]", self.book.raw(copy_id, 5, 5)["source"])

        # Deleting all rows of Copy's table deletes the table cleanly.
        mutate(self.book, action="rows_delete", sheet="Copy", start=1, count=5)
        self.assertEqual(load_tables(self.book.db, copy_id), [])

    def test_auto_filter_crud_overlap_collision_and_freshness(self):
        self.seed_sales()
        # Overlapping table rejected.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, action="sheet_table_save", sheet="Sheet1", name="Other", r1=2, c1=2, r2=6, c2=5)
        self.assertEqual(err.exception.body["code"], "TABLE_OVERLAP")

        # Workbook-scoped name colliding with table name rejected.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, action="name_save", name="sales", reference="Sheet1!F1")
        self.assertEqual(err.exception.body["code"], "NAME_DUPLICATE")

        # Standalone AutoFilter CRUD & Undo.
        mutate(
            self.book,
            action="auto_filter_set",
            sheet="Sheet1",
            r1=10,
            c1=1,
            r2=20,
            c2=3,
            filters=[{"col": 2, "op": ">", "value": 5}],
        )
        cat = read_tables(self.book, {"expected_state": self.book.state()})
        self.assertEqual(len(cat["auto_filters"]), 1)
        self.assertEqual(cat["auto_filters"][0]["filters"][0]["value"], 5)
        mutate(self.book, action="auto_filter_clear", sheet="Sheet1")
        self.assertEqual(read_tables(self.book, {"expected_state": self.book.state()})["auto_filters"], [])
        mutate(self.book, action="undo")
        self.assertEqual(len(read_tables(self.book, {"expected_state": self.book.state()})["auto_filters"]), 1)

        # Direct SQLite edit to sheet_table invalidates stored calculation results via sheets_digest.
        mutate(self.book, action="edit", sheet="Sheet1", cells=[{"row": 1, "col": 6, "source": "=SUM(Sales[Qty])"}])
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)
        self.assertGreater(self.book.store.formula_count(), 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute("SELECT id, payload FROM dh_objects WHERE namespace='sheet_table'").fetchone()
            payload = json.loads(row[1])
            payload["r2"] = 3
            payload["totals_row"] = False
            db.execute("UPDATE dh_objects SET payload=? WHERE namespace='sheet_table' AND id=?", (json.dumps(payload), row[0]))
        self.book.refresh()
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)

    def test_large_structure_path_maintains_tables_and_names(self):
        from unittest.mock import patch
        from datahorizon import large_structure

        self.seed_sales()
        mutate(self.book, action="name_save", name="LocalTotal", kind="expression", formula="=SUM(Sheet1!$D$2:$D$3)", scope_sheet="Sheet1")
        # Force the large_structure path via a low cell threshold (2 cells) and verify row insert, header block, and duplicate.
        with patch.object(large_structure, "MAX_CELLS", 2):
            with self.assertRaises(EngineError) as err:
                mutate(self.book, action="rows_delete", sheet="Sheet1", start=1, count=1)
            self.assertEqual(err.exception.body["code"], "TABLE_HEADER_CHANGE")

            # Use StagedEdit directly via large_structure_progress callback.
            self.book.mutate(
                dict(operation_id=str(uuid.uuid4()), expected_state=self.book.state(), action="rows_insert", sheet="Sheet1", start=3, count=1, confirm_large_structure=True),
                large_structure_progress=lambda _p: None,
            )
            t = load_tables(self.book.db, self.s1)[0][2]
            self.assertEqual((t["r1"], t["r2"]), (1, 5))

            self.book.mutate(
                dict(operation_id=str(uuid.uuid4()), expected_state=self.book.state(), action="sheet_duplicate", sheet="Sheet1", name="LargeCopy", confirm_large_structure=True),
                large_structure_progress=lambda _p: None,
            )
            copy_id = self.book.sheet("LargeCopy")
            copy_tbl = load_tables(self.book.db, copy_id)[0][2]
            self.assertEqual(copy_tbl["name"], "Sales_2")
            self.assertIn("Sales_2[Total]", self.book.raw(copy_id, 5, 4)["source"])

    def test_pr8a_a_review_regressions(self):
        from datahorizon import bindings, names as names_mod, references, sheet_tables as st_mod
        from datahorizon.formula import translate

        # 1. Whitespace-tolerant function call & translate
        self.seed_sales()
        mutate(self.book, action="edit", sheet="Sheet1", cells=[{"row": 1, "col": 6, "source": "=SUM (B2:B3)"}])
        self.assertAlmostEqual(self.read_cell(1, 6)["value"], 8.0)
        self.assertEqual(translate("=FOO10 (A1)", 1, 0), "=FOO10 (A2)")

        # 2. Spill discovery & rectangular spilling for expression names, range names, and structured refs
        mutate(self.book, action="name_save", name="Vector", kind="expression", formula="=SEQUENCE(3)")
        mutate(self.book, action="name_save", name="QtyRange", reference="'Sheet1'!$B$2:$B$3")
        mutate(
            self.book,
            action="edit",
            sheet="Sheet1",
            cells=[
                {"row": 1, "col": 8, "source": "=Vector"},
                {"row": 1, "col": 9, "source": "=QtyRange*2"},
                {"row": 1, "col": 10, "source": "=Sales[Qty]"},
                {"row": 1, "col": 11, "source": "=Sales[Qty]*3"},
            ],
        )
        # Read spilled child cell H2 BEFORE reading anchor H1!
        self.assertEqual(self.read_cell(2, 8)["value"], 2)
        self.assertEqual(self.read_cell(3, 8)["value"], 3)
        self.assertEqual(self.read_cell(1, 9)["value"], 6)
        self.assertEqual(self.read_cell(2, 9)["value"], 10)
        self.assertEqual(self.read_cell(1, 10)["value"], 3)
        self.assertEqual(self.read_cell(2, 10)["value"], 5)
        self.assertEqual(self.read_cell(1, 11)["value"], 9)
        self.assertEqual(self.read_cell(2, 11)["value"], 15)

        # 3. list_view sort with literal error: numbers < text < booleans < errors < blanks
        mutate(self.book, action="sheet_add", name="SortSheet")
        mutate(
            self.book,
            action="edit",
            sheet="SortSheet",
            cells=[
                {"row": 1, "col": 1, "source": "#N/A"},
                {"row": 2, "col": 1, "source": "TRUE"},
                {"row": 3, "col": 1, "source": "alpha"},
                {"row": 4, "col": 1, "source": "10"},
                # row 5 is blank
            ],
        )
        lv = self.book.list_view("SortSheet", {"r1": 1, "c1": 1, "r2": 5, "c2": 1, "sort": [{"col": 1}]})
        self.assertEqual(lv["rows"], [4, 3, 2, 1, 5])

        # 4. names.find with explicit scope_sheet_id does not fall back to another sheet
        s2 = self.book.sheet("SortSheet")
        mutate(self.book, action="name_save", name="OnlyS2", kind="expression", formula="=7", scope_sheet="SortSheet")
        self.assertIsNone(names_mod.find(self.book.db, "OnlyS2", scope_sheet_id=self.s1))
        self.assertIsNotNone(names_mod.find(self.book.db, "OnlyS2", scope_sheet_id=s2))

        # 5. Range-only paths reject expression names with structured errors
        with self.assertRaises(EngineError) as err:
            references.resolve(self.book, "Vector", single=False)
        self.assertEqual(err.exception.body["code"], "REFERENCE_INVALID")
        with self.assertRaises(EngineError) as err:
            bindings.scope_from(self.book, {"scope": {"kind": "name", "name": "Vector"}}, "cell_change")
        self.assertEqual(err.exception.body["code"], "BINDING_INVALID")

        # 6. Relative expression base_row moves with rows_insert
        mutate(
            self.book,
            action="name_save",
            name="LeftCell",
            kind="expression",
            formula="=A1",
            scope_sheet="SortSheet",
            base_sheet="SortSheet",
            base_row=1,
            base_col=2,
        )
        mutate(self.book, action="rows_insert", sheet="SortSheet", start=1, count=1)
        left_item = names_mod.find(self.book.db, "LeftCell", scope_sheet_id=s2)
        self.assertEqual(left_item["formula"], "=A2")
        self.assertEqual(left_item["base_row"], 2)

        # 7. Deleting base_sheet rewrites unqualified workbook name to #REF!
        mutate(self.book, action="sheet_add", name="TempBase")
        mutate(
            self.book,
            action="name_save",
            name="BaseAnchored",
            kind="expression",
            formula="=A1",
            base_sheet="TempBase",
            base_row=1,
            base_col=1,
        )
        mutate(self.book, action="sheet_delete", sheet="TempBase")
        self.assertEqual(names_mod.find(self.book.db, "BaseAnchored")["formula"], "=#REF!")

        # 8. rewrite_structured_refs leaves unrelated Other[Qty] untouched inside Sales
        self.assertEqual(
            st_mod.rewrite_structured_refs("=SUM(Other[Qty])+[@Qty]", "Sales", "Sales", {"Qty": "Quantity"}, rewrite_implicit=True),
            "=SUM(Other[Qty])+[@Quantity]",
        )

        # 9. Table rename rewrites expression name AND Undo restores both table and expression name
        mutate(self.book, action="name_save", name="SalesSum", kind="expression", formula="=SUM(Sales[Qty])")
        tid = load_tables(self.book.db, self.s1)[0][1]
        mutate(self.book, action="sheet_table_save", table_id=tid, name="Orders")
        self.assertEqual(names_mod.find(self.book.db, "SalesSum")["formula"], "=SUM(Orders[Qty])")
        mutate(self.book, action="undo")
        self.assertEqual(load_tables(self.book.db, self.s1)[0][2]["name"], "Sales")
        self.assertEqual(names_mod.find(self.book.db, "SalesSum")["formula"], "=SUM(Sales[Qty])")

        # 10. sheet_duplicate rewrites table references inside duplicated sheet-scoped expression names
        mutate(self.book, action="name_save", name="LocalSalesSum", kind="expression", formula="=SUM(Sales[Qty])", scope_sheet="Sheet1")
        mutate(self.book, action="sheet_duplicate", sheet="Sheet1", name="SalesCopy")
        copy_sid = self.book.sheet("SalesCopy")
        copied_name = names_mod.find(self.book.db, "LocalSalesSum", scope_sheet_id=copy_sid)
        self.assertEqual(copied_name["formula"], "=SUM(Sales_2[Qty])")

        # 11. on_structure hook runs and can reject sheet_table_save
        hook_path = Path(self.temp.name) / "reject_struct.py"
        hook_path.write_text(
            "def on_structure(ctx, event):\n"
            "    if event['action'] == 'auto_filter_set':\n"
            "        raise ValueError('blocked auto filter')\n",
            encoding="utf-8",
        )
        self.book.handler = hook_path
        try:
            with self.assertRaises(EngineError):
                mutate(self.book, action="auto_filter_set", sheet="SortSheet", r1=1, c1=1, r2=4, c2=1)
        finally:
            self.book.handler = None


if __name__ == "__main__":
    unittest.main()
