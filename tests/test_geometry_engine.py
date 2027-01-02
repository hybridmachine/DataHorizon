# SPDX-License-Identifier: GPL-3.0-only
"""Engine-level tests for Excel Fidelity Increment 2 (native format v10 sheet geometry & hidden-row subtotals)."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from datahorizon import geometry, metadata
from datahorizon.calculation_worker import CalculationWorker
from datahorizon.engine import EngineError, Workbook


def mutate(book, action, **args):
    return book.mutate({
        "action": action,
        "operation_id": str(uuid.uuid4()),
        "expected_state": book.state(),
        **args,
    })


def read_cell(book, sheet, row, col, *, mode="fresh"):
    cells = book.read(sheet, {"r1": row, "c1": col, "r2": row, "c2": col, "mode": mode})["cells"]
    return cells[0] if cells else None


class FormatV10GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "v10.dhwb"

    def test_new_workbook_starts_v9_and_upgrades_transactionally_to_v10(self):
        book = Workbook(self.path, create=True)
        self.addCleanup(book.close)
        self.assertEqual(book.info()["format_version"], 9)

        # Standard v3 presentation keeps format at v9.
        mutate(book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view", payload={"frozen_rows": 2})
        self.assertEqual(book.info()["format_version"], 9)

        # Merging cells upgrades to v10 and survives reopen; Undo never downgrades.
        receipt = mutate(book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2)
        self.assertEqual(receipt["merged_range"], [1, 1, 2, 2])
        self.assertEqual(book.info()["format_version"], 10)
        mutate(book, "undo")
        self.assertEqual(book.info()["format_version"], 10)
        self.assertEqual(geometry.list_merges(book, {"expected_state": book.state(), "sheet": "Sheet1"})["ranges"], [])

        book.close()
        reopened = Workbook(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.info()["format_version"], 10)

    def test_upgrade_from_v3_creates_v9_calc_tables_before_v10(self):
        # Downgrade a fresh workbook to v3 (drop v4/v9 tables) to verify v3 -> v9 -> v10 upgrade path.
        book = Workbook(self.path, create=True)
        book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            for tbl in (
                "dh_calc_roots", "dh_calc_digests", "dh_calc_precedents",
                "dh_calc_results", "dh_calc_sheets", "dh_calc_meta", "dh_relational",
            ):
                db.execute(f"DROP TABLE {tbl}")
            db.execute("UPDATE dh_meta SET format_version=3")

        book = Workbook(self.path)
        self.assertEqual(book.info()["format_version"], 3)
        mutate(book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=1, c2=3)
        self.assertEqual(book.info()["format_version"], 10)
        self.assertEqual(book.store.schema, "main")
        book.close()

        reopened = Workbook(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.info()["format_version"], 10)
        self.assertEqual(geometry.list_merges(reopened, {"expected_state": reopened.state()})["ranges"], [[1, 1, 1, 3]])

    def test_v10_objects_rejected_below_v10_and_v11_rejected(self):
        book = Workbook(self.path, create=True)
        sheet_id = book.sheet("Sheet1")
        book.close()

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO dh_objects VALUES('merges','ranges',?,?)",
                (sheet_id, json.dumps({"ranges": [[1, 1, 1, 2]]})),
            )
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM dh_objects")
            db.execute("UPDATE dh_meta SET format_version=19")
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "FORMAT_VERSION")

    def test_v10_allows_more_than_256_dh_objects(self):
        book = Workbook(self.path, create=True)
        self.addCleanup(book.close)
        # Upgrade to v10, then populate 260 distinct sheets with presentation + sheet_properties (>256 rows).
        mutate(book, "sheet_properties_set", sheet="Sheet1", tab_color="#112233")
        for i in range(1, 140):
            name = f"S{i}"
            mutate(book, "sheet_add", name=name)
            mutate(book, "sheet_properties_set", sheet=name, tab_color="#445566")
            mutate(book, "metadata_set", sheet=name, namespace="presentation", id="view", payload={"default_row_height": 30})
        count = book.db.execute("SELECT count(*) FROM dh_objects").fetchone()[0]
        self.assertGreater(count, 256)
        book.close()
        reopened = Workbook(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.info()["format_version"], 10)


class ExtendedPresentationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "pres.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def test_v10_presentation_defaults_rle_frozen_and_undo(self):
        payload = {
            "default_row_height": 28,
            "default_column_width": 120,
            "row_ranges": [[0, 4, 32], [10, 20, 44]],
            "column_ranges": [[0, 2, 150], [5, 5, 80]],
            "hidden_row_ranges": [[6, 8], [15, 16]],
            "hidden_column_ranges": [[3, 4]],
            "frozen_rows": 32,
            "frozen_columns": 20,
        }
        mutate(self.book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view", payload=payload)
        self.assertEqual(self.book.info()["format_version"], 10)
        stored = metadata.read(self.book, "Sheet1", {"expected_state": self.book.state()})["objects"][0]["payload"]
        self.assertEqual(stored, payload)

        # Undo restores absent presentation; Redo brings it back.
        mutate(self.book, "undo")
        self.assertEqual(metadata.read(self.book, "Sheet1", {"expected_state": self.book.state()})["objects"], [])
        mutate(self.book, "redo")
        self.assertEqual(metadata.read(self.book, "Sheet1", {"expected_state": self.book.state()})["objects"][0]["payload"], payload)

    def test_presentation_rejects_overlapping_legacy_and_rle_or_unsorted(self):
        for bad in (
            {"rows": {"2": 30}, "row_ranges": [[0, 4, 30]]},
            {"hidden_rows": [5], "hidden_row_ranges": [[4, 6]]},
            {"row_ranges": [[5, 8, 30], [2, 3, 30]]},
            {"hidden_row_ranges": [[1, 4], [4, 6]]},
            {"frozen_rows": 65},
            {"frozen_columns": 27},
            {"default_row_height": 10},
            {"default_column_width": 2500},
        ):
            with self.assertRaises(EngineError):
                mutate(self.book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view", payload=bad)

    def test_structural_insert_and_delete_shift_presentation_intervals(self):
        mutate(
            self.book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view",
            payload={"row_ranges": [[1, 3, 40]], "hidden_row_ranges": [[2, 4]]},
        )
        # Insert 2 rows at 1-based row 3 (0-based index 2): splits [1,3] into [1,1] and [4,5]; shifts [2,4] to [4,6].
        mutate(self.book, "rows_insert", sheet="Sheet1", start=3, count=2)
        pres = metadata.read(self.book, "Sheet1", {"expected_state": self.book.state()})["objects"][0]["payload"]
        self.assertEqual(pres["row_ranges"], [[1, 1, 40], [4, 5, 40]])
        self.assertEqual(pres["hidden_row_ranges"], [[4, 6]])

        # Delete 1-based rows 5..6 (0-based 4..5): removes [4,5] size and shrinks hidden [4,6] -> [4,4].
        mutate(self.book, "rows_delete", sheet="Sheet1", start=5, count=2)
        pres = metadata.read(self.book, "Sheet1", {"expected_state": self.book.state()})["objects"][0]["payload"]
        self.assertEqual(pres["row_ranges"], [[1, 1, 40]])
        self.assertEqual(pres["hidden_row_ranges"], [[4, 4]])


class MergedCellsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "merges.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def test_merge_discard_confirmation_center_unmerge_and_undo(self):
        mutate(
            self.book, "edit", sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "Keep"},
                {"row": 1, "col": 2, "source": "Drop1"},
                {"row": 2, "col": 1, "source": "Drop2"},
            ],
        )
        # First attempt without confirm_discard -> 409 MERGE_DISCARD_REQUIRED with samples.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(err.exception.body["code"], "MERGE_DISCARD_REQUIRED")
        self.assertEqual(err.exception.body["discard_count"], 2)
        self.assertEqual([s["cell"] for s in err.exception.body["samples"]], ["B1", "A2"])

        # Confirm discard + center -> clears B1/A2, centers A1, creates merge.
        receipt = mutate(
            self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2,
            confirm_discard=True, center=True,
        )
        self.assertEqual(receipt["discarded_count"], 2)
        self.assertEqual(receipt["merged_range"], [1, 1, 2, 2])
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 1, 1)["style"].get("align"), "center")
        self.assertIsNone(self.book.raw(self.book.sheet("Sheet1"), 1, 2))
        self.assertIsNone(self.book.raw(self.book.sheet("Sheet1"), 2, 1))

        # Single Undo restores cleared cells, un-centers A1, and removes merge.
        mutate(self.book, "undo")
        sid = self.book.sheet("Sheet1")
        self.assertEqual(self.book.raw(sid, 1, 2)["source"], "Drop1")
        self.assertEqual(self.book.raw(sid, 2, 1)["source"], "Drop2")
        self.assertEqual(self.book.raw(sid, 1, 1)["style"], {})
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [])

        # Redo re-applies; unmerge removes it cleanly.
        mutate(self.book, "redo")
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[1, 1, 2, 2]])
        unmerged = mutate(self.book, "unmerge_cells", sheet="Sheet1", r1=2, c1=2, r2=3, c2=3)
        self.assertEqual(unmerged["removed_ranges"], [[1, 1, 2, 2]])
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [])
        self.assertEqual(self.book.raw(sid, 1, 1)["source"], "Keep")

    def test_merge_overlap_and_1x1_and_viewport_filter(self):
        with self.assertRaises(EngineError):
            mutate(self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=1, c2=1)
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=2, c1=2, r2=4, c2=4)
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=10, c1=1, r2=11, c2=2)
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "merge_cells", sheet="Sheet1", r1=3, c1=3, r2=5, c2=5)
        self.assertEqual(err.exception.body["code"], "MERGE_OVERLAP")
        filtered = geometry.list_merges(
            self.book, {"expected_state": self.book.state(), "sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 5, "c2": 5}
        )
        self.assertEqual(filtered["ranges"], [[2, 2, 4, 4]])

    def test_merge_guards_edit_paste_move_fill_and_sort(self):
        mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "Header"}])
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2)

        # Edit covered cell rejected; anchor cell allowed.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 2, "source": "Bad"}])
        self.assertEqual(err.exception.body["code"], "MERGED_CELL_COVERED")
        mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "Header2"}])

        # 1x1 paste onto anchor allowed; onto covered cell rejected; multi-cell overlap rejected.
        mutate(
            self.book, "paste", sheet="Sheet1", row=1, col=1,
            rows=[[{"source": "Pasted", "input_kind": "text", "style": {}}]],
        )
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 1, 1)["source"], "Pasted")
        with self.assertRaises(EngineError) as err:
            mutate(
                self.book, "paste", sheet="Sheet1", row=2, col=2,
                rows=[[{"source": "Nope", "input_kind": "text", "style": {}}]],
            )
        self.assertEqual(err.exception.body["code"], "MERGED_CELL_COVERED")
        with self.assertRaises(EngineError) as err:
            mutate(
                self.book, "paste", sheet="Sheet1", row=2, col=1,
                rows=[[{"source": "X", "input_kind": "text"}, {"source": "Y", "input_kind": "text"}]],
            )
        self.assertEqual(err.exception.body["code"], "MERGE_PARTIAL")

        # Paste with relative merges onto unmerged destination recreates the merge.
        mutate(
            self.book, "paste", sheet="Sheet1", row=5, col=1,
            rows=[
                [{"source": "Copied", "input_kind": "text", "style": {}}, {}],
                [{}, {}],
            ],
            merges=[[0, 0, 1, 1]],
        )
        self.assertEqual(
            geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"],
            [[1, 1, 2, 2], [5, 1, 6, 2]],
        )

        # Cut/move: partial source rejected; whole merge moves cleanly & undoable.
        with self.assertRaises(EngineError) as err:
            mutate(
                self.book, "move", sheet="Sheet1", r1=5, c1=1, r2=5, c2=2,
                row=8, col=1, cut_state=self.book.state(),
            )
        self.assertEqual(err.exception.body["code"], "MERGE_PARTIAL")
        mutate(
            self.book, "move", sheet="Sheet1", r1=5, c1=1, r2=6, c2=2,
            row=8, col=4, cut_state=self.book.state(),
        )
        self.assertEqual(
            geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"],
            [[1, 1, 2, 2], [8, 4, 9, 5]],
        )
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 8, 4)["source"], "Copied")

        # Fill from merged seed: uneven fails, even tiles merges cleanly.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "fill", sheet="Sheet1", r1=8, c1=4, r2=10, c2=5, mode="down")
        self.assertEqual(err.exception.body["code"], "MERGE_PARTIAL")
        mutate(self.book, "fill", sheet="Sheet1", r1=8, c1=4, r2=11, c2=5, mode="down")
        self.assertEqual(
            geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"],
            [[1, 1, 2, 2], [8, 4, 9, 5], [10, 4, 11, 5]],
        )
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 10, 4)["source"], "Copied")

        # Sort list intersecting multi-row merge rejected with MERGE_IN_SORT.
        with self.assertRaises(EngineError) as err:
            self.book.list_view("Sheet1", {"r1": 1, "c1": 1, "r2": 4, "c2": 3, "sort": [{"col": 1}]})
        self.assertEqual(err.exception.body["code"], "MERGE_IN_SORT")

    def test_structural_transforms_r3_merge_split_grow_shrink_and_duplicate(self):
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=2, c1=2, r2=5, c2=4)
        # Insert 2 rows inside merge (at row 3) -> grows r2 from 5 to 7.
        mutate(self.book, "rows_insert", sheet="Sheet1", start=3, count=2)
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[2, 2, 7, 4]])

        # Insert 1 row before merge (at row 1) -> shifts to [3, 2, 8, 4].
        mutate(self.book, "rows_insert", sheet="Sheet1", start=1, count=1)
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[3, 2, 8, 4]])

        # R3: Deleting anchor row 3 while rows 4..8 remain -> MERGE_SPLIT!
        state_before = self.book.state()
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "rows_delete", sheet="Sheet1", start=3, count=2)
        self.assertEqual(err.exception.body["code"], "MERGE_SPLIT")
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[3, 2, 8, 4]])

        # R3: Deleting anchor col 2 while cols 3..4 remain -> MERGE_SPLIT!
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "columns_delete", sheet="Sheet1", start=2, count=1)
        self.assertEqual(err.exception.body["code"], "MERGE_SPLIT")

        # Deleting interior/trailing rows 6..8 (anchor row 3 survives) -> shrinks to [3, 2, 5, 4].
        mutate(self.book, "rows_delete", sheet="Sheet1", start=6, count=3)
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[3, 2, 5, 4]])

        # Duplicating sheet copies merges.
        mutate(self.book, "sheet_duplicate", sheet="Sheet1", name="Copy")
        self.assertEqual(
            geometry.list_merges(self.book, {"expected_state": self.book.state(), "sheet": "Copy"})["ranges"],
            [[3, 2, 5, 4]],
        )

        # Deleting entire range [3..5] removes merge cleanly.
        mutate(self.book, "rows_delete", sheet="Sheet1", start=3, count=3)
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state(), "sheet": "Sheet1"})["ranges"], [])

        # Shrinking a 1x2 merge down to 1x1 drops it cleanly.
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=1, c2=2)
        mutate(self.book, "columns_delete", sheet="Sheet1", start=2, count=1)
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state(), "sheet": "Sheet1"})["ranges"], [])

    def test_large_structural_edit_respects_merge_split_and_shifts_merges(self):
        # Seed >10,000 cells directly so rows_insert / rows_delete use large_structure.StagedEdit.
        sid = self.book.sheet("Sheet1")
        with self.book.db:
            self.book.db.execute("BEGIN")
            self.book.db.executemany(
                "INSERT INTO cells VALUES(?,?,?,?,?,?)",
                [(sid, r, 1, str(r), "number", "{}") for r in range(1, 10_050)],
            )
        self.book.refresh()
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=5, c1=2, r2=8, c2=3)

        # Confirmed large rows_delete hitting anchor row 5 rejects with MERGE_SPLIT without shifting cells!
        with self.assertRaises(EngineError) as err:
            self.book.mutate(
                {
                    "action": "rows_delete", "sheet": "Sheet1", "start": 5, "count": 2,
                    "operation_id": str(uuid.uuid4()), "expected_state": self.book.state(),
                    "confirm_large_structure": True,
                },
                large_structure_progress=lambda _: None,
            )
        self.assertEqual(err.exception.body["code"], "MERGE_SPLIT")
        self.assertEqual(self.book.raw(sid, 10_049, 1)["source"], "10049")

        # Confirmed large rows_insert above merge shifts cells AND merge atomically.
        receipt = self.book.mutate(
            {
                "action": "rows_insert", "sheet": "Sheet1", "start": 2, "count": 3,
                "operation_id": str(uuid.uuid4()), "expected_state": self.book.state(),
                "confirm_large_structure": True,
            },
            large_structure_progress=lambda _: None,
        )
        self.assertEqual(receipt["outcome"], "committed")
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[8, 2, 11, 3]])
        self.assertEqual(self.book.raw(sid, 10_052, 1)["source"], "10049")

    def test_validate_merges_fast_10k_sweep_and_direct_overlap_rejection(self):
        # 10,000 disjoint horizontal merges across 10,000 rows validate cleanly.
        big = [[r, 1, r, 2] for r in range(1, 10_001)]
        self.assertEqual(len(geometry.validate_merges({"ranges": big})["ranges"]), 10_000)
        # Overlapping vertical merges caught even when not adjacent in sorted order.
        with self.assertRaises(EngineError) as err:
            geometry.validate_merges({"ranges": [[1, 1, 5, 2], [2, 3, 2, 4], [3, 2, 4, 3]]})
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

    def test_merge_discard_hook_rollback_is_atomic(self):
        handler = Path(self.temp.name) / "reject.py"
        handler.write_text(
            "def on_change(context, event):\n"
            "    raise ValueError('blocked discard')\n",
            encoding="utf-8",
        )
        hook_path = Path(self.temp.name) / "hooked.dhwb"
        book = Workbook(hook_path, create=True)
        mutate(book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "A"}, {"row": 1, "col": 2, "source": "B"}])
        book.close()

        guarded = Workbook(hook_path, handler=str(handler))
        self.addCleanup(guarded.close)
        with self.assertRaises(EngineError):
            mutate(guarded, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=1, c2=2, confirm_discard=True)
        # Neither cell B1 nor the merge was committed.
        self.assertEqual(guarded.raw(guarded.sheet("Sheet1"), 1, 2)["source"], "B")
        self.assertEqual(geometry.list_merges(guarded, {"expected_state": guarded.state()})["ranges"], [])


class SheetPropertiesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "props.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def test_visibility_tab_color_last_visible_invariant_and_undo(self):
        # Cannot hide the sole sheet.
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "sheet_properties_set", sheet="Sheet1", visibility="hidden")
        self.assertEqual(err.exception.body["code"], "LAST_VISIBLE_SHEET")

        # Add Sheet2, color and hide it.
        mutate(self.book, "sheet_add", name="Sheet2")
        receipt = mutate(self.book, "sheet_properties_set", sheet="Sheet2", visibility="hidden", tab_color="#4472c4")
        self.assertEqual(receipt["visibility"], "hidden")
        self.assertEqual(receipt["tab_color"], "#4472C4")

        sheets = {s["name"]: s for s in self.book.info()["sheets"]}
        self.assertFalse(sheets["Sheet1"]["hidden"])
        self.assertIsNone(sheets["Sheet1"]["tab_color"])
        self.assertTrue(sheets["Sheet2"]["hidden"])
        self.assertEqual(sheets["Sheet2"]["tab_color"], "#4472C4")

        # Cannot hide or delete Sheet1 while Sheet2 is hidden!
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "sheet_properties_set", sheet="Sheet1", visibility="hidden")
        self.assertEqual(err.exception.body["code"], "LAST_VISIBLE_SHEET")
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "sheet_delete", sheet="Sheet1")
        self.assertEqual(err.exception.body["code"], "LAST_VISIBLE_SHEET")

        # Duplicating hidden Sheet2 creates a visible copy preserving tab_color.
        mutate(self.book, "sheet_duplicate", sheet="Sheet2", name="Sheet2Copy")
        sheets = {s["name"]: s for s in self.book.info()["sheets"]}
        self.assertFalse(sheets["Sheet2Copy"]["hidden"])
        self.assertEqual(sheets["Sheet2Copy"]["tab_color"], "#4472C4")

        # Undo/Redo works on sheet_properties_set (not structural).
        mutate(self.book, "sheet_properties_set", sheet="Sheet1", tab_color="#ff00aa")
        self.assertEqual({s["name"]: s["tab_color"] for s in self.book.info()["sheets"]}["Sheet1"], "#FF00AA")
        mutate(self.book, "undo")
        self.assertIsNone({s["name"]: s["tab_color"] for s in self.book.info()["sheets"]}["Sheet1"])
        mutate(self.book, "redo")
        self.assertEqual({s["name"]: s["tab_color"] for s in self.book.info()["sheets"]}["Sheet1"], "#FF00AA")

    def test_direct_sqlite_all_sheets_hidden_rejected_on_open(self):
        mutate(self.book, "sheet_properties_set", sheet="Sheet1", tab_color="#123456")
        sid = self.book.sheet("Sheet1")
        self.book.close()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE dh_objects SET payload=? WHERE namespace='sheet_properties' AND sheet_id=?",
                (json.dumps({"visibility": "hidden", "tab_color": "#123456"}), sid),
            )
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")


class HiddenRowSubtotalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "subtotal.dhwb"
        self.book = Workbook(self.path, create=True)
        self.worker = CalculationWorker(self.book)
        self.book.worker = self.worker
        self.worker.start()
        self.addCleanup(self.book.close)
        self.addCleanup(self.worker.close)

    def test_subtotal_and_aggregate_exclude_manually_hidden_rows_and_never_go_stale(self):
        mutate(
            self.book, "edit", sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "10"},
                {"row": 2, "col": 1, "source": "20"},
                {"row": 3, "col": 1, "source": "30"},
                {"row": 4, "col": 1, "source": "40"},
                {"row": 5, "col": 1, "source": "50"},
                # B1: SUBTOTAL(9) includes manually hidden rows; B2: SUBTOTAL(109) excludes them;
                # B3: AGGREGATE(9, 5) excludes manually hidden rows; B4: downstream dependent of B2.
                {"row": 1, "col": 2, "source": "=SUBTOTAL(9,A1:A5)"},
                {"row": 2, "col": 2, "source": "=SUBTOTAL(109,A1:A5)"},
                {"row": 3, "col": 2, "source": "=AGGREGATE(9,5,A1:A5)"},
                {"row": 4, "col": 2, "source": "=B2*2"},
            ],
        )
        self.assertEqual(read_cell(self.book, "Sheet1", 1, 2)["value"], 150)
        self.assertEqual(read_cell(self.book, "Sheet1", 2, 2)["value"], 150)
        self.assertEqual(read_cell(self.book, "Sheet1", 3, 2)["value"], 150)
        self.assertEqual(read_cell(self.book, "Sheet1", 4, 2)["value"], 300)

        # None of B1..B4 should be persisted in v9 dh_calc_results (session-local only).
        sid = self.book.sheet("Sheet1")
        for r in range(1, 5):
            self.assertEqual(self.book.store.result((sid, r, 2)), (False, None))

        # Hide 1-based rows 2 and 4 (0-based 1 and 3) via legacy hidden_rows.
        mutate(self.book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view", payload={"hidden_rows": [1, 3]})
        self.assertEqual(read_cell(self.book, "Sheet1", 1, 2)["value"], 150)  # SUBTOTAL(9) unchanged
        self.assertEqual(read_cell(self.book, "Sheet1", 2, 2)["value"], 90)   # 10 + 30 + 50
        self.assertEqual(read_cell(self.book, "Sheet1", 3, 2)["value"], 90)   # AGGREGATE(9, 5)
        self.assertEqual(read_cell(self.book, "Sheet1", 4, 2)["value"], 180)  # Dependent updated!

        # Switch to v10 hidden_row_ranges hiding rows 1..3 (0-based [0, 2]).
        mutate(
            self.book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view",
            payload={"hidden_row_ranges": [[0, 2]]},
        )
        self.assertEqual(read_cell(self.book, "Sheet1", 2, 2)["value"], 90)   # 40 + 50
        self.assertEqual(read_cell(self.book, "Sheet1", 4, 2)["value"], 180)

        # Undo restores previous hidden rows [1, 3] (also 90); Undo again restores all visible (150)!
        mutate(self.book, "undo")
        mutate(self.book, "undo")
        self.assertEqual(read_cell(self.book, "Sheet1", 2, 2)["value"], 150)
        self.assertEqual(read_cell(self.book, "Sheet1", 4, 2)["value"], 300)

        # Direct SQLite edit hiding row 5 (0-based 4) must immediately reflect on open refresh (no stale cache!).
        with closing(sqlite3.connect(self.path)) as ext, ext:
            ext.execute(
                "INSERT INTO dh_objects VALUES('presentation','view',?,?) "
                "ON CONFLICT(namespace,sheet_id,id) DO UPDATE SET payload=excluded.payload",
                (sid, json.dumps({"hidden_rows": [4]})),
            )
        self.assertEqual(read_cell(self.book, "Sheet1", 2, 2)["value"], 100)  # 10+20+30+40
        self.assertEqual(read_cell(self.book, "Sheet1", 4, 2)["value"], 200)


class ReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "regressions.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def test_declared_list_works_above_256_dh_objects_on_v10(self):
        mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "H"}, {"row": 2, "col": 1, "source": "1"}])
        mutate(self.book, "list_declare", sheet="Sheet1", id="Items", spec={"r1": 1, "c1": 1, "r2": 2, "c2": 1, "header": True})
        mutate(self.book, "sheet_properties_set", sheet="Sheet1", tab_color="#112233")
        for i in range(1, 140):
            name = f"S{i}"
            mutate(self.book, "sheet_add", name=name)
            mutate(self.book, "sheet_properties_set", sheet=name, tab_color="#445566")
            mutate(self.book, "metadata_set", sheet=name, namespace="presentation", id="view", payload={"default_row_height": 30})
        self.assertGreater(self.book.db.execute("SELECT count(*) FROM dh_objects").fetchone()[0], 256)
        # Ordinary edit triggers records.finish -> records.store(), which must honor the v10 2,048 cap.
        receipt = mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 2, "col": 1, "source": "2"}])
        self.assertEqual(receipt["outcome"], "committed")

    def test_paste_formats_jagged_values_and_bounding_dos_guard(self):
        sid = self.book.sheet("Sheet1")
        mutate(
            self.book, "edit", sheet="Sheet1",
            cells=[
                {"row": 1, "col": 1, "source": "Keep"},
                {"row": 1, "col": 2, "source": "CoveredVal"},
                {"row": 2, "col": 2, "source": "JaggedCovered"},
            ],
        )
        # mode="formats" with merges over populated covered cells requires confirm_discard.
        with self.assertRaises(EngineError) as err:
            mutate(
                self.book, "paste", sheet="Sheet1", row=1, col=1, mode="formats",
                rows=[[{"style": {"bold": True}}, {}], [{}, {}]],
                merges=[[0, 0, 1, 1]],
            )
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(err.exception.body["code"], "MERGE_DISCARD_REQUIRED")
        mutate(
            self.book, "paste", sheet="Sheet1", row=1, col=1, mode="formats", confirm_discard=True,
            rows=[[{"style": {"bold": True}}, {}], [{}, {}]],
            merges=[[0, 0, 1, 1]],
        )
        self.assertIsNone(self.book.raw(sid, 1, 2))
        self.assertIsNone(self.book.raw(sid, 2, 2))
        self.assertEqual(geometry.list_merges(self.book, {"expected_state": self.book.state()})["ranges"], [[1, 1, 2, 2]])

        # Jagged rows in mode="all" still clear unvisited covered cells inside pasted merge.
        mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 6, "col": 2, "source": "Buried"}])
        mutate(
            self.book, "paste", sheet="Sheet1", row=5, col=1, mode="all",
            rows=[[{"source": "Top", "input_kind": "text", "style": {}}, {}], [{"source": "Ignored", "input_kind": "text"}]],
            merges=[[0, 0, 1, 1]],
        )
        self.assertIsNone(self.book.raw(sid, 6, 2))
        self.assertEqual(self.book.raw(sid, 5, 1)["source"], "Top")

        # mode="values" does not create merges and writes all offsets normally.
        mutate(
            self.book, "paste", sheet="Sheet1", row=8, col=1, mode="values",
            rows=[[{"value": 10}, {"value": 20}]],
            merges=[[0, 0, 0, 1]],
        )
        self.assertEqual(self.book.raw(sid, 8, 2)["source"], "20")

        # Jagged bounding-box DoS (>10,000 bounding area) is rejected with LIMIT.
        with self.assertRaises(EngineError) as err:
            mutate(
                self.book, "paste", sheet="Sheet1", row=20, col=1,
                rows=[[{}] * 200] + [[] for _ in range(100)],
                merges=[[0, 0, 100, 199]],
            )
        self.assertEqual(err.exception.body["code"], "LIMIT")

    def test_fill_down_across_adjacent_column_rejected_and_wide_16384_merge_works(self):
        mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "X"}, {"row": 1, "col": 3, "source": "Y"}])
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=2, c2=2)
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "fill", sheet="Sheet1", r1=1, c1=1, r2=4, c2=4, mode="down")
        self.assertEqual(err.exception.body["code"], "MERGE_PARTIAL")
        self.assertEqual(self.book.raw(self.book.sheet("Sheet1"), 1, 3)["source"], "Y")

        # Full-row banner merge (16,384 cells > MAX_CELLS) can be merged, listed, and unmerged.
        mutate(self.book, "merge_cells", sheet="Sheet1", r1=10, c1=1, r2=10, c2=16384)
        listed = geometry.list_merges(
            self.book, {"expected_state": self.book.state(), "r1": 10, "c1": 1, "r2": 10, "c2": 16384}
        )
        self.assertEqual(listed["ranges"], [[10, 1, 10, 16384]])
        unmerged = mutate(self.book, "unmerge_cells", sheet="Sheet1", r1=10, c1=1, r2=10, c2=16384)
        self.assertEqual(unmerged["removed_ranges"], [[10, 1, 10, 16384]])

    def test_empty_text_triggers_discard_and_generation_advances_on_hidden_row_change(self):
        mutate(self.book, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 2, "source": "", "kind": "text"}])
        with self.assertRaises(EngineError) as err:
            mutate(self.book, "merge_cells", sheet="Sheet1", r1=1, c1=1, r2=1, c2=2)
        self.assertEqual(err.exception.body["code"], "MERGE_DISCARD_REQUIRED")
        self.assertEqual(err.exception.body["samples"][0]["preview"], "(empty text)")

        gen0 = self.book.calculation_generation()
        mutate(self.book, "metadata_set", sheet="Sheet1", namespace="presentation", id="view", payload={"hidden_rows": [1]})
        self.assertGreater(self.book.calculation_generation(), gen0)

    def test_validate_rejects_malformed_json_nan_and_hidden_row_helper_guards_non_dict(self):
        sid = self.book.sheet("Sheet1")
        mutate(self.book, "sheet_properties_set", sheet="Sheet1", tab_color="#123456")
        self.book.close()

        # Malformed JSON -> structured INVALID_FORMAT (409), not uncaught ValueError.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO dh_objects VALUES('presentation','view',?,'{bad')", (sid,))
        with self.assertRaises(EngineError) as err:
            Workbook(self.path)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

        # Non-dict JSON in presentation -> sheet_hidden_row_intervals raises structured EngineError.
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE dh_objects SET payload='[1,2,3]' WHERE namespace='presentation'")
        with closing(sqlite3.connect(self.path)) as db:
            with self.assertRaises(EngineError) as err:
                geometry.sheet_hidden_row_intervals(db, sid)
            self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")


if __name__ == "__main__":
    unittest.main()
