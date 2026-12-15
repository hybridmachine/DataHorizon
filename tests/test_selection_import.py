# SPDX-License-Identifier: GPL-3.0-only
"""Review and apply shifted single-sheet metadata via the managed SDK and REST."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from datahorizon.client import APIError, LocalService

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def review(client, fixture, **where):
    source = FIXTURES / fixture
    job = client.prepare_spreadsheet(source.read_bytes(), format=source.suffix[1:], mode="mixed", **where)
    result = client.finish_job(job)
    client.preparation(job["job_id"], "release")
    return result


class SelectionImportTests(unittest.TestCase):
    def test_shifted_attachments_apply_roundtrip_and_share_history_with_inputs(self):
        with tempfile.TemporaryDirectory() as temp, LocalService() as client:
            for fixture, cells, attachments in [
                ("corpus/hyperlink-comment.xlsx", 2, 2), ("corpus/attachments-rich-threaded.xlsx", 7, 6),
                ("corpus/attachments.ods", 3, 5), ("link-only.xlsx", 0, 1), ("note-only.ods", 0, 1),
            ]:
                path = Path(temp) / (Path(fixture).stem + ".dhwb")
                with self.subTest(fixture=fixture), client.open(path, create=True) as book:
                    result = review(client, fixture, row=3, col=4)
                    self.assertTrue(result["can_import"])
                    self.assertEqual(len(result["attachments"]), attachments)
                    self.assertEqual(len(result["cells"]), cells)
                    self.assertEqual((result["attachments"][0]["row"], result["attachments"][0]["col"]), (3, 4))
                    receipt = book.import_prepared(result)
                    self.assertEqual(receipt["changed_cells"], cells)
                    self.assertEqual(receipt["changed_attachments"], attachments)
                    self.assertEqual(book.outcome(receipt["operation_id"]), receipt)
                    items = book.attachments()["items"]
                    self.assertEqual([{k: a[k] for k in ("row", "col", "kind", "payload")} for a in items],
                                     result["attachments"])
                    with closing(sqlite3.connect(path)) as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM cells").fetchone()[0], cells)
                        self.assertEqual(book.apply("undo")["changed_attachments"], attachments)
                        self.assertEqual(db.execute("SELECT count(*) FROM cells").fetchone()[0], 0)
                    self.assertFalse(book.attachments()["items"])
                    self.assertEqual(book.apply("redo")["changed_attachments"], attachments)
                    self.assertEqual(book.attachments()["items"], items)
                with client.open(path) as reopened:
                    self.assertEqual(reopened.attachments()["items"], items)

    def test_replacing_an_existing_hyperlink_counts_real_changes_and_restores_the_original(self):
        with tempfile.TemporaryDirectory() as temp, LocalService() as client, client.open(Path(temp)/"links.dhwb", create=True) as book:
            book.set_hyperlink(3, 4, "https://example.org/original")
            before = book.attachments()["items"]
            result = review(client, "link-only.xlsx", row=3, col=4)
            self.assertEqual(book.import_prepared(result)["changed_attachments"], 1)
            self.assertNotIn("changed_attachments", book.import_prepared(result))
            book.apply("undo")
            self.assertEqual(book.attachments()["items"], before)

    def test_failed_hook_rolls_back_cells_links_and_comments(self):
        with tempfile.TemporaryDirectory() as temp:
            handler = Path(temp) / "reject.py"
            handler.write_text("def on_change(context, changes):\n    raise ValueError('test refusal')\n", encoding="utf-8")
            with LocalService(handler=handler) as client, client.open(Path(temp)/"reject.dhwb", create=True) as book:
                result = review(client, "corpus/hyperlink-comment.xlsx", row=3, col=4)
                with self.assertRaises(APIError) as error:
                    book.import_prepared(result)
                self.assertEqual(error.exception.body["outcome"], "rolled_back")
                self.assertFalse(book.read()["cells"])
                self.assertFalse(book.attachments()["items"])

    def test_bad_origins_never_start_a_job(self):
        with LocalService() as client, patch.object(client, "request") as send:
            for where in ({"row":True}, {"row":0}, {"col":16385}, {"col":1.5}, {"scope":"workbook","row":2}):
                with self.subTest(where=where), self.assertRaises(ValueError):
                    client.prepare_spreadsheet(b"data", **where)
            send.assert_not_called()

    def test_malformed_attachment_collections_never_apply_only_the_cells(self):
        with tempfile.TemporaryDirectory() as temp, LocalService() as client, client.open(Path(temp)/"sheets.dhwb", create=True) as book:
            result = review(client, "corpus/hyperlink-comment.xlsx")
            for key in ("attachments", "charts"):
                for invalid in (None, {}, False, ""):
                    with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                        book.import_prepared({**result, key:invalid})
            self.assertFalse(book.read()["cells"])
            self.assertFalse(book.attachments()["items"])
