# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the v17 contract through managed clients."""
import base64
from contextlib import closing
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from datahorizon.client import APIError, LocalService


class ArrayApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.dhwb"

    def test_sdk_receipts_and_read_ownership(self):
        with LocalService() as client, closing(client.open(self.path, create=True)) as book:
            caps = client.request("/v1/capabilities")
            self.assertEqual(caps["format_version"], 18)
            self.assertEqual(caps["max_fixed_array_cells"], 65536)
            self.assertTrue(caps["fixed_arrays"])
            schemas = client.request("/openapi.json")["components"]["schemas"]
            self.assertIn("fixed_arrays", schemas["RangeResponse"]["properties"])
            self.assertIn("fixed_array", schemas["Receipt"]["properties"])
            self.assertIn("formula", schemas["FixedArraySetOperation"]["required"])
            self.assertFalse(schemas["FixedArrayDeleteOperation"]["additionalProperties"])
            book.apply("edit", cells=[dict(row=r, col=c, source=str(2 * (r - 1) + c))
                                      for r in range(1, 4) for c in range(1, 3)])
            old = book.state
            receipt = book.set_fixed_array(1, 3, 3, 3, "=A1:A3*B1:B3")
            self.assertEqual(receipt, client.request(book.base + "/operations/" + receipt["operation_id"]))
            self.assertEqual(receipt["fixed_array"]["range"], [1, 3, 3, 3])
            child = book.read(r1=3, r2=3, c1=3, c2=3)
            self.assertEqual(child["fixed_arrays"], [[1, 3, 3, 3]])
            self.assertEqual(child["cells"][0]["value"], 30)
            with self.assertRaises(APIError) as err:
                client.request(book.base + "/operations", dict(action="fixed_array_delete", operation_id="stale",
                               expected_state=old, r1=1, c1=3, r2=3, c2=3))
            self.assertEqual(err.exception.body["code"], "STALE_STATE")
            with self.assertRaises(APIError) as err:
                book.set(3, 3, "7")
            self.assertEqual(err.exception.body["array_range"], [1, 3, 3, 3])
            book.set(3, 1, "10")
            self.assertEqual(book.read(r1=3, r2=3, c1=3, c2=3)["cells"][0]["value"], 60)
            book.set_fixed_array(1, 3, 3, 3, "=SEQUENCE(2)")
            self.assertEqual(book.read(r1=3, r2=3, c1=3, c2=3)["cells"][0]["display"], "#N/A")
            book.delete_fixed_array(1, 3, 3, 3)
            self.assertNotIn("fixed_arrays", book.read())
            book.apply("undo")
            self.assertEqual(book.read()["fixed_arrays"], [[1, 3, 3, 3]])
        with LocalService() as client, closing(client.open(self.path, readonly=True)) as book:
            self.assertEqual(book.read()["fixed_arrays"], [[1, 3, 3, 3]])
            with self.assertRaises(APIError) as err:
                book.delete_fixed_array(1, 3, 3, 3)
            self.assertEqual(err.exception.body["code"], "READ_ONLY")

    def test_export_and_clipboard_boundaries(self):
        with LocalService() as client, closing(client.open(self.path, create=True)) as book:
            book.set_fixed_array(1, 1, 3, 1, "=SEQUENCE(3)")
            clipboard = client.request(book.base + "/clipboard", dict(r1=1, r2=3, c1=1, c2=1))
            self.assertTrue(clipboard["cells"][0]["fixed_array_member"])
            self.assertTrue(clipboard["cells"][0]["source_omitted"])
            child = client.request(book.base + "/clipboard", dict(r1=3, r2=3, c1=1, c2=1))
            self.assertTrue(child["cells"][0]["fixed_array_member"])
            with self.assertRaises(APIError) as error:
                book.apply("paste", row=3, col=2, rows=[child["cells"]])
            self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_CONFLICT")
            matrix = [[cell] for cell in clipboard["cells"]]
            with self.assertRaises(APIError) as error:
                book.apply("paste", row=1, col=2, rows=matrix)
            self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_CONFLICT")
            book.apply("paste", mode="values", row=1, col=2, rows=matrix)
            self.assertEqual(book.read(r1=3, r2=3, c1=2, c2=2)["cells"][0]["value"], 3)
            for fmt in ("xlsx", "ods"):
                scopes = [dict(r1=2, r2=3, c1=1, c2=1), dict(r1=1, r2=2, c1=1, c2=1)]
                def check_formula(archive):
                    if fmt == "xlsx":
                        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                        self.assertEqual(sheet.find(".//{*}f").attrib, {"t":"array", "ref":"A1:A3"})
                        self.assertNotIn("xl/metadata.xml", archive.namelist())
                    else:
                        doc = ET.fromstring(archive.read("content.xml"))
                        first = doc.find(".//{*}table-cell")
                        ns = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
                        self.assertEqual(first.get(ns+"number-matrix-rows-spanned"), "3")
                        self.assertEqual(first.get(ns+"number-matrix-columns-spanned"), "1")
                        self.assertTrue(first.get(ns+"formula").startswith("of:="))
                for scope in (dict(scope="workbook"), dict(r1=1, r2=3, c1=1, c2=1)):
                    result = book.export_spreadsheet(fmt, mode="formulas", **scope)
                    with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["file_base64"]))) as archive:
                        check_formula(archive)
                for scope in scopes:
                    with self.assertRaises(APIError) as error:
                        book.export_spreadsheet(fmt, mode="formulas", **scope)
                    self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_EXPORT")
                data = book.export_spreadsheet(fmt, scope="workbook", mode="values")
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(data["file_base64"]))) as archive:
                    if fmt == "xlsx":
                        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                        self.assertEqual(float(sheet.find(".//{*}c[@r='A3']/{*}v").text), 3)
                    else:
                        doc = ET.fromstring(archive.read("content.xml"))
                        rows = doc.findall(".//{*}table-row")
                        value = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}value"
                        self.assertEqual(float(rows[2].find("{*}table-cell").get(value)), 3)
                path = self.path.with_suffix("." + fmt)
                book.export_spreadsheet_file(path)
                with zipfile.ZipFile(path) as archive:
                    check_formula(archive)

    def test_untranslatable_matrix_stops_ods_export_before_publication(self):
        with LocalService() as client, closing(client.open(self.path, create=True)) as book:
            book.set_fixed_array(1, 1, 2, 1, "=2^3")
            with self.assertRaises(APIError) as error:
                book.export_spreadsheet("ods", scope="workbook", mode="formulas")
            self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_EXPORT")
            path = self.path.with_suffix(".ods")
            with self.assertRaises(APIError) as error:
                book.export_spreadsheet_file(path)
            self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_EXPORT")
            self.assertFalse(path.exists())

    def test_cli_round_trip(self):
        with LocalService() as client:
            client.open(self.path, create=True).close()

        def run(*args):
            proc = subprocess.run([sys.executable, "-m", "datahorizon.cli", str(self.path), *args],
                                  text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        self.assertFalse(run("fixed-array-set", "D1:D3", "=SEQUENCE(3)")["fixed_array"]["deleted"])
        self.assertEqual(run("read", "D3")["fixed_arrays"], [[1, 4, 3, 4]])
        run("fixed-array-set", "E1", "=SUM(D1:D3)")
        with LocalService() as client, closing(client.open(self.path)) as book:
            self.assertEqual(book.read(r1=1, r2=1, c1=5, c2=5)["cells"][0]["value"], 6)
        self.assertTrue(run("fixed-array-delete", "D1:D3")["fixed_array"]["deleted"])
