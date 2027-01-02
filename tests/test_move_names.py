# SPDX-License-Identifier: GPL-3.0-only
"""Managed Cut maintains the fixed targets of range and expression names."""
from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from datahorizon import interchange, names, ods, relational
from datahorizon.engine import EngineError, Workbook
from test_sheet_tables import mutate


class MoveNamesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "move.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)

    def catalog(self):
        return {entry["name"]: entry for entry in names.names(self.book.db)}

    def save(self, name, **fields):
        if "formula" in fields:
            fields["kind"] = "expression"
        mutate(self.book, action="name_save", name=name, **fields)

    def move(self, **args):
        options = dict(sheet="Sheet1", r1=1, c1=1, r2=1, c2=1, row=2, col=2, cut_state=self.book.state())
        return mutate(self.book, action="move", **(options | args))

    def seed(self):
        self.save("UnitCost", reference="Sheet1!A1")
        self.save("DoubleCost", formula="=Sheet1!$A$1*2")
        mutate(self.book, action="edit", cells=[
            dict(row=1, col=col, source=source) for col, source in
            [(1, "7"), (3, "=UnitCost*2"), (4, "=DoubleCost"), (5, "=A1*2")]])

    def check_values(self, book, direct):
        cells = book.read("Sheet1", dict(r1=1, c1=3, r2=1, c2=5))["cells"]
        self.assertEqual([cell["source"] for cell in cells], ["=UnitCost*2", "=DoubleCost", direct])
        self.assertEqual([cell["value"] for cell in cells], [14, 14, 14])

    def test_retry_history_reopen_and_followup_edit(self):
        self.seed()
        before = self.catalog()
        self.check_values(self.book, "=A1*2")
        request = dict(action="move", operation_id="move", expected_state=self.book.state(),
                       cut_state=self.book.state(), r1=1, c1=1, row=2, col=2)
        receipt = self.book.mutate(request)
        self.assertEqual(receipt["changed_cells"], 3)
        self.assertEqual(self.book.mutate(request), receipt)
        after = self.catalog()
        self.assertEqual(after, {
            "UnitCost": dict(before["UnitCost"], row1=2, col1=2, row2=2, col2=2),
            "DoubleCost": dict(before["DoubleCost"], formula="=Sheet1!$B$2*2"),
        })
        self.check_values(self.book, "=B2*2")
        for action, wanted, direct in [("undo", before, "=A1*2"), ("redo", after, "=B2*2")]:
            mutate(self.book, action=action)
            self.assertEqual(self.catalog(), wanted)
            self.check_values(self.book, direct)
        with closing(Workbook(self.path)) as reopened:
            self.check_values(reopened, "=B2*2")
            mutate(reopened, action="edit", cells=[dict(row=2, col=2, source="8")])
            self.assertEqual([c["value"] for c in reopened.read("Sheet1", dict(r1=1, c1=3, r2=1, c2=5))["cells"]],
                             [16, 16, 16])

    def test_empty_cells_overlapping_source_and_scoped_metadata(self):
        mutate(self.book, action="sheet_add", name="Other")
        self.save("EmptyBox", reference="Sheet1!A1:B2", scope_sheet="Other", hidden=True, comment="same ID")
        self.save("Destination", reference="Sheet1!C3")
        self.save("Elsewhere", reference="Other!A1", scope_sheet="Sheet1")
        before = self.catalog()
        self.assertEqual(self.move(r2=2, c2=2)["changed_cells"], 0)
        after = dict(before, EmptyBox=dict(before["EmptyBox"], row1=2, col1=2, row2=3, col2=3))
        self.assertEqual(self.catalog(), after)
        mutate(self.book, action="undo")
        self.assertEqual(self.catalog(), before)
        mutate(self.book, action="redo")
        self.assertEqual(self.catalog(), after)

    def test_expression_sheet_selection_and_caller_templates(self):
        mutate(self.book, action="sheet_add", name="Other")
        sid = self.book.sheet("Sheet1")
        cases = [
            ("Scoped", "=A1*2", "=B2*2", dict(scope_sheet="Sheet1", base_sheet="Other")),
            ("Based", "=$A1+A$1", "=$B2+B$2", dict(base_sheet="Sheet1")),
            ("Caller", "=$A$1+Sheet1!A1", "=$A$1+Sheet1!B2", {}),
            ("Foreign", f"=A1+'{sid}'!A1", f"=A1+'{sid}'!B2", dict(scope_sheet="Other")),
            ("Template", "=A1+$A1+A$1+$A$1", "=A1+$A1+A$1+$B$2", dict(base_row=1, scope_sheet="Sheet1")),
            ("Varying", "=SUM($A$1:B2)", "=SUM($A$1:B2)", dict(base_col=1, base_sheet="Sheet1")),
            ("Scanned", '=Scoped+Sheet1!$A$1+Sheet1!A1+"Sheet1!A1"',
             '=Scoped+Sheet1!$B$2+Sheet1!A1+"Sheet1!A1"', dict(base_col=3, base_row=4)),
            ("Qualified", "=SUM('sHeEt1'!$A$1:$A$1)", "=SUM('sHeEt1'!$B$2:$B$2)", dict(base_col=1)),
        ]
        for name, source, _, fields in cases:
            self.save(name, formula=source, **fields)
        before = self.catalog()
        self.move()
        after = self.catalog()
        for name, _, expected, _ in cases:
            with self.subTest(name=name):
                self.assertEqual(after[name], dict(before[name], formula=expected))

    def test_partial_range_rejection_is_atomic(self):
        self.seed()
        for fields in [dict(reference="Sheet1!A1:B1"), dict(formula="=SUM(Sheet1!$A$1:$B$1)", base_row=1),
                       dict(formula="=UnitCost+SUM(Sheet1!A1:B1)")]:
            with self.subTest(fields=fields):
                self.save("Wide", **fields)
                before, state = self.catalog(), self.book.state()
                with self.assertRaises(EngineError) as caught:
                    self.move()
                self.assertEqual(caught.exception.body["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")
                self.assertIn("Wide", caught.exception.body["message"])
                self.assertEqual(self.book.state(), state)
                self.assertEqual(self.catalog(), before)
                self.check_values(self.book, "=A1*2")
                mutate(self.book, action="name_delete", name_id=before["Wide"]["id"])

    def test_oversize_rollback_and_stale_cut(self):
        self.seed()
        stale = self.book.state()
        self.save("LongName", formula="=Sheet1!A1".ljust(names.MAX_FORMULA_BYTES))
        before, state = self.catalog(), self.book.state()
        with self.assertRaises(EngineError):
            self.move(cut_state=stale)
        with self.assertRaises(EngineError) as caught:
            self.move(row=10)
        self.assertEqual(caught.exception.body["code"], "LIMIT")
        self.assertEqual(self.book.state(), state)
        self.assertEqual(self.catalog(), before)
        self.check_values(self.book, "=A1*2")

    def test_full_catalog_move_undo_redo_and_aggregate_limit(self):
        # Seed a full catalog directly to avoid 1,024 independent name-save operations.
        relational.ensure_version(self.book, 13)
        items = [dict(id=str(uuid.uuid4()), name=f"Label_{n}", kind="expression", formula="=Sheet1!$A$1")
                 for n in range(names.MAX_NAMES)]
        self.book.db.execute("BEGIN")
        self.book.db.executemany("INSERT INTO dh_relational VALUES('name',?,?)",
                                 [(item["id"], json.dumps(item)) for item in items])
        self.book.db.commit()
        self.move()
        for action, expected in [(None, "$B$2"), ("undo", "$A$1"), ("redo", "$B$2")]:
            if action:
                mutate(self.book, action=action)
            catalog = self.catalog()
            self.assertEqual(len(catalog), names.MAX_NAMES)
            self.assertEqual({item["formula"] for item in catalog.values()}, {"=Sheet1!" + expected})
        self.book.db.execute("BEGIN")
        self.book.db.executemany("UPDATE dh_relational SET payload=? WHERE kind='name' AND id=?",
                                 [(json.dumps(dict(item, formula=item["formula"].ljust(4200))), item["id"])
                                  for item in items])
        self.book.db.commit()
        before = self.book.state()
        with self.assertRaises(EngineError) as caught:
            self.move()
        self.assertEqual(caught.exception.body["code"], "LIMIT")
        self.assertEqual(self.book.state(), before)
        self.assertEqual({item["formula"].strip() for item in self.catalog().values()}, {"=Sheet1!$A$1"})

    def test_broken_name_stays_broken_and_3d_intersection_is_refused(self):
        self.save("Gone", reference="Sheet1!A1")
        mutate(self.book, action="rows_delete", sheet="Sheet1", start=1, count=1)
        before = self.catalog()["Gone"]
        self.assertIsNone(before["row1"])
        self.move()
        self.assertEqual(self.catalog()["Gone"], before)
        mutate(self.book, action="sheet_add", name="Other")
        self.save("Across", formula="=SUM(Sheet1:Other!$A$1)")
        with self.assertRaises(EngineError) as caught:
            self.move()
        self.assertEqual(caught.exception.body["code"], "REFERENCE_TRANSFORM_UNAVAILABLE")

    def test_fixed_names_through_formula_exports(self):
        self.seed()
        self.move()
        snapshot = self.book.read_workbook(require_values=True)
        for ext, export, preview in [("xlsx", interchange.xlsx_export, interchange.xlsx_preview),
                                     ("ods", ods.ods_export, ods.ods_preview)]:
            with self.subTest(ext=ext), closing(Workbook(self.path.with_name(ext + ".dhwb"), create=True)) as book:
                encoded = export(snapshot, {"mode": "formulas"})["file_base64"]
                imported = preview(dict(file_base64=encoded, scope="workbook", mode="formulas"))
                mutate(book, action="workbook_import", sheets=imported["workbook_sheets"],
                       defined_names=imported["workbook_names"])
                cells = book.read("Sheet1", dict(r1=1, c1=3, r2=1, c2=5))["cells"]
                # OpenFormula normalizes parentheses and numeric literals.
                for cell, target in zip(cells, ["UnitCost", "DoubleCost", "B2"], strict=True):
                    self.assertIn(target, cell["source"])
                    self.assertEqual(cell["value"], 14)
