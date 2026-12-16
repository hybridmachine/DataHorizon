# SPDX-License-Identifier: GPL-3.0-only
"""Reviewed fixed-array ownership across bounded and staged imports."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from datahorizon import fixed_arrays
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError, STAGE_PATH, Workbook
from datahorizon.import_stage import ImportStage, open_readonly
from datahorizon.service import openapi
from test_fixed_array_catalog import op


def example():
    return dict(name="Products", geometry=dict(fixed_arrays=[[1, 3, 3, 3], [1, 4, 1, 4]]),
                cells=[dict(row=r, col=c, source=str((r-1)*2+c)) for r in range(1, 4) for c in (1, 2)]
                      + [dict(row=1, col=3, source="=A1:A3*B1:B3", kind="formula"),
                         dict(row=2, col=3, style={"bold": True}),
                         dict(row=1, col=4, source="=SUM(A1:A3*B1:B3)")])


class FixedImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def book(self):
        book = Workbook(self.root / (uuid.uuid4().hex + ".dhwb"), create=True)
        self.addCleanup(book.close)
        return book

    def prepare(self, *sheets):
        path = self.root / (uuid.uuid4().hex + ".sqlite")
        path.touch()
        with ImportStage(path) as stage:
            for position, sheet in enumerate(sheets):
                stage.sheet(sheet["name"])
                stage.cells(sheet["cells"])
                stage.sheet_geometry(position, sheet["geometry"])
            summary = stage.finish(ConversionReport(), dict(format="xlsx", mode="formulas"))
        return dict(stage_id=summary["stage_id"], stage_digest=summary["stage_digest"], **{STAGE_PATH:str(path)})

    def test_inline_and_stage_preserve_ownership_on_both_targets(self):
        sheet = example()
        staged = self.prepare(sheet)
        with open_readonly(staged[STAGE_PATH]) as reader:
            self.assertEqual(reader.summary()["sheets"][0]["fixed_arrays"], sheet["geometry"]["fixed_arrays"])
            self.assertEqual(reader.digest(), staged["stage_digest"])
        for args in (dict(sheets=[sheet]), staged):
            for target in ("replace_empty", "add_sheets"):
                with self.subTest(target=target, staged="stage_id" in args):
                    book = self.book()
                    if target == "add_sheets":
                        op(book, "fixed_array_set", r1=1, c1=1, r2=2, c2=1, formula="=7")
                    receipt = op(book, "workbook_import", target=target, **args)
                    self.assertEqual(receipt["imported"]["cells"], 9)
                    self.assertEqual(book.info()["format_version"], 17)
                    self.assertFalse(book.undo)
                    self.assertFalse(book.redo)
                    if target == "add_sheets":
                        self.assertEqual(book.read("Sheet1", dict(r1=2,r2=2))["cells"][0]["value"], 7)
                    with closing(Workbook(book.path, readonly=True)) as reopened:
                        result = reopened.read("Products", dict(r1=1, c1=3, r2=3, c2=4))
                        self.assertEqual(result["fixed_arrays"], sheet["geometry"]["fixed_arrays"])
                        self.assertEqual([c["value"] for c in result["cells"]], [2, 44, 12, 30])
                        self.assertTrue(result["cells"][2]["style"]["bold"])

    def test_failed_review_before_structure_hooks(self):
        book = self.book()
        before = book.state()
        for geometry, extra in (
            ({"fixed_arrays": []}, []),
            ({"fixed_arrays": [[False, 3, 3, 3]]}, []),
            ({"fixed_arrays": [[1, 4, 1, 4], [1, 3, 3, 3]]}, []),
            ({"fixed_arrays": [[1, 3, 3, 3], [2, 3, 3, 3]]}, []),
            ({"fixed_arrays": [[1, 3, 3, 3]], "merges": [[3, 3, 3, 4]]}, []),
            ({"fixed_arrays": [[1, 5, 1, 5]]}, []),
            ({"fixed_arrays": [[1, 5, 1, 5]]}, [dict(row=1, col=5, source="=1+")]),
            ({"fixed_arrays": [[1, 3, 3, 3]]}, [dict(row=3, col=3, source="", kind="text")]),
        ):
            sheet = example()
            sheet["geometry"] = geometry
            sheet["cells"].extend(extra)
            with self.subTest(geometry=geometry, extra=extra), patch.object(book, "structure_hook") as hook:
                with self.assertRaises(EngineError) as err:
                    op(book, "workbook_import", sheets=[sheet])
                self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")
                hook.assert_not_called()
                self.assertEqual(book.state(), before)
                self.assertFalse(book.fixed_arrays)
                with self.assertRaises(EngineError):
                    self.prepare(sheet)

    def test_stale_version_and_tampered_bounds(self):
        book = self.book()
        before = book.state()
        args = self.prepare(example())
        with closing(sqlite3.connect(args[STAGE_PATH])) as db:
            geom = example()["geometry"]
            geom["fixed_arrays"][0][2] = 2
            db.execute("UPDATE sheet_geometry SET payload=?", (json.dumps(geom),))
            db.commit()
            with self.assertRaises(EngineError) as err:
                op(book, "workbook_import", **args)
            self.assertEqual(err.exception.body["code"], "STALE_PLAN")
            meta = json.loads(db.execute("SELECT payload FROM meta").fetchone()[0])
            self.assertEqual(meta["version"], 9)
            db.execute("UPDATE meta SET payload=?", (json.dumps(dict(meta, version=8)),))
            db.commit()
            with self.assertRaises(EngineError) as err:
                op(book, "workbook_import", **args)
            self.assertEqual(err.exception.body["code"], "STALE_PLAN")
        self.assertEqual(book.state(), before)
        self.assertEqual(book.info()["format_version"], 9)

    def test_add_sheets_counts_existing_reservations_before_hooks(self):
        book = self.book()
        op(book, "fixed_array_set", r1=1, c1=1, r2=1, c2=1, formula="=1")
        for n, height in ((256, 1), (4, 65536)):
            sheet = dict(name="Big", geometry=dict(fixed_arrays=[[1, i, height, i] for i in range(1, n+1)]),
                         cells=[dict(row=1, col=i, source="=1") for i in range(1, n+1)])
            for args in (dict(sheets=[sheet]), self.prepare(sheet)):
                with patch.object(book, "structure_hook") as hook, self.assertRaises(EngineError) as error:
                    op(book, "workbook_import", target="add_sheets", **args)
                self.assertEqual(error.exception.body["code"], "LIMIT")
                hook.assert_not_called()
                self.assertEqual(len(book.fixed_arrays), 1)

    def test_cancel_after_install_rolls_back_sheets_and_upgrade(self):
        book = self.book()
        before = book.state()
        args = self.prepare(example())
        cancel = threading.Event()
        store = fixed_arrays.store
        def install(*args):
            store(*args)
            self.assertEqual(len(book.fixed_arrays), 2)
            cancel.set()
        with patch.object(fixed_arrays, "store", side_effect=install), self.assertRaises(EngineError) as err:
            book.mutate(dict(action="workbook_import", expected_state=before, operation_id="cancel", **args),
                        cancel_event=cancel)
        self.assertEqual(err.exception.body["code"], "CANCELLED")
        self.assertEqual(book.operation("cancel")["outcome"], "rolled_back")
        self.assertEqual(book.state(), before)
        self.assertEqual(book.info()["format_version"], 9)
        self.assertFalse(book.fixed_arrays)
        self.assertEqual(book.read("Sheet1", {})["cells"], [])

    def test_after_structure_hook_reads_projection_and_cannot_overwrite_it(self):
        handler = self.root / "on_import.py"
        handler.write_text("""def on_structure(context, event):
    if event['phase'] == 'after':
        context.set('Products', 1, 6, context.value('Products', 3, 3))
        if event['arguments']['target'] == 'add_sheets':
            context.set('Products', 3, 3, 99)

def on_change(context, changes):
    assert all(c['col'] == 6 for c in changes)
""")
        for target in ("replace_empty", "add_sheets"):
            book = self.book()
            book.handler = handler
            if target == "add_sheets":
                with self.assertRaises(EngineError) as err:
                    op(book, "workbook_import", target=target, **self.prepare(example()))
                self.assertEqual(err.exception.body["code"], "HOOK_FAILED")
                self.assertIn("fixed array", err.exception.body["message"])
                self.assertFalse(book.fixed_arrays)
                self.assertEqual(book.info()["format_version"], 9)
            else:
                op(book, "workbook_import", target=target, **self.prepare(example()))
                self.assertEqual(book.read("Products", dict(c1=6,c2=6))["cells"][0]["value"], 30)

    def test_openapi_has_bounds_in_both_review_paths(self):
        schemas = openapi()["components"]["schemas"]
        inline = schemas["SheetGeometryImport"]["properties"]["fixed_arrays"]
        staged = schemas["StagedImportSummary"]["properties"]["sheets"]["items"]["properties"]["fixed_arrays"]
        self.assertEqual(inline, staged)
        self.assertEqual(inline["maxItems"], fixed_arrays.MAX_ARRAYS)
