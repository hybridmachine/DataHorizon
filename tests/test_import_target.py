# SPDX-License-Identifier: GPL-3.0-only
"""The reviewed destination and the writer use the same definition of an empty workbook."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from datahorizon.client import APIError, LocalService
from datahorizon.engine import EngineError, Workbook


CASES = {
    "tabs": dict(action="sheet_add", name="Notes"),
    "color": dict(action="sheet_properties_set", tab_color="#112233"),
    "dimensions": dict(action="metadata_set", namespace="presentation", id="view", payload={"frozen_rows":2}),
    "styles": dict(action="sheet_styles_set", axis="column", ranges=[[2, 3]], style={"bold":True}),
    "list": dict(action="list_declare", id="Catalog", spec={"r1":1,"c1":1,"r2":3,"c2":1,"header":True}),
    "distant": dict(action="edit", cells=[dict(row=1048576, col=16384, source="last")]),
}
SHEETS = [{"name":"Replacement", "cells":[]}]
PACKAGE = Path(__file__).resolve().parent/"fixtures"/"fidelity.xlsx"


class ImportTargetTests(unittest.TestCase):
    def test_replace_preserves_empty_looking_sheets_and_their_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            for key, command in CASES.items():
                with self.subTest(key=key), closing(Workbook(Path(temp)/(key+".dhwb"), create=True)) as book:
                    book.mutate(dict(command, sheet="Sheet1", operation_id="seed", expected_state=book.state()))
                    def stored():
                        return [book.db.execute("SELECT * FROM "+table).fetchall()
                                for table in ("sheets", "dh_objects", "cells")]
                    before = stored()
                    with self.assertRaises(EngineError) as raised:
                        book.mutate(dict(action="workbook_import", sheets=SHEETS, operation_id="replace",
                                         expected_state=book.state()))
                    self.assertEqual(raised.exception.body["code"], "DESTINATION_NOT_EMPTY")
                    self.assertEqual(book.operation("replace")["outcome"], "rolled_back")
                    self.assertEqual(stored(), before)

    def test_reopened_workbooks_get_the_same_reason_at_review_and_apply(self):
        with tempfile.TemporaryDirectory() as temp, LocalService() as client:
            for key, command in CASES.items():
                path = Path(temp)/(key+".dhwb")
                with client.open(path, create=True) as book: book.apply(**command)
                with self.subTest(key=key), client.open(path) as book:
                    self.assertFalse(book.info["undo"])
                    target = book.import_target()
                    self.assertEqual(target["state"], book.state)
                    self.assertFalse(target["replace_empty"])
                    self.assertTrue(target["reason"])
                    with self.assertRaises(APIError) as raised:
                        book.apply("workbook_import", sheets=SHEETS)
                    self.assertEqual(raised.exception.body["message"], target["reason"])

    def test_direct_write_after_review_invalidates_the_target_and_keeps_the_stage(self):
        with tempfile.TemporaryDirectory() as temp, LocalService() as client:
            path = Path(temp)/"direct.dhwb"
            with client.open(path, create=True) as book:
                review = client.prepare_spreadsheet_file(PACKAGE)
                state = book.state
                self.assertEqual(book.import_target(), dict(state=state, replace_empty=True, reason=""))
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("INSERT INTO cells(sheet_id,row,col,source) SELECT id,1048576,16384,'last' FROM sheets")
                for operation in (book.import_target, lambda: book.import_staged(review)):
                    with self.assertRaises(APIError) as raised: operation()
                    self.assertEqual(raised.exception.body["code"], "STALE_STATE")
                book.refresh()
                self.assertFalse(book.import_target()["replace_empty"])
                with self.assertRaises(APIError) as raised: book.import_staged(review)
                self.assertEqual(raised.exception.body["code"], "DESTINATION_NOT_EMPTY")
                self.assertEqual(book.import_staged(review, target="add_sheets")["imported"]["cells"], 49)
                self.assertEqual(book.read("Sheet1", 1048576, 16384, 1048576, 16384)["cells"][0]["source"], "last")

    def test_target_openapi_example_and_invalid_requests(self):
        with tempfile.TemporaryDirectory() as temp, LocalService() as client, client.open(Path(temp)/"book.dhwb", create=True) as book:
            spec = client.request("/openapi.json")
            route = spec["paths"]["/v1/workbooks/{workbook}/import/target"]["post"]
            request = route["requestBody"]["content"]["application/json"]["schema"]["$ref"]
            response = route["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
            schemas = spec["components"]["schemas"]
            body = dict(schemas[request.split("/")[-1]]["example"], expected_state=book.state)
            self.assertEqual(client.request(book.base+"/import/target", body),
                             dict(schemas[response.split("/")[-1]]["example"], state=book.state))
            for invalid in ({}, {"expected_state":1}, {**body,"target":"add_sheets"}):
                with self.assertRaises(APIError) as raised: client.request(book.base+"/import/target", invalid)
                self.assertEqual(raised.exception.body["code"], "INVALID_ARGUMENT")
            self.assertEqual(book.refresh()["state"], body["expected_state"])
