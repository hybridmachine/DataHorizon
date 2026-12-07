# SPDX-License-Identifier: GPL-3.0-only
"""REST, OpenAPI, Python SDK, and Managed CLI parity tests for PR 2B (v10 sheet geometry)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from datahorizon.client import APIError, LocalService


class GeometryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "geom_api.dhwb"

    def _run_cli(self, *cli_args, url=None, token=None, handler=None, stdin_text=None):
        cmd = [sys.executable, "-m", "datahorizon.cli"]
        if url:
            cmd += ["--url", url]
        if handler:
            cmd += ["--handler", str(handler)]
        cmd += [str(self.path), *cli_args]
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "service")}
        if token:
            env["DATAHORIZON_TOKEN"] = token
        return subprocess.run(cmd, env=env, input=stdin_text, capture_output=True, text=True, timeout=20)

    def test_capabilities_and_openapi_schemas(self):
        with LocalService() as client:
            caps = client.request("/v1/capabilities")
            self.assertIs(caps["sheet_geometry"], True)
            self.assertEqual(caps["max_merges_per_sheet"], 10_000)
            self.assertEqual(caps["max_merges_per_workbook"], 65_536)
            self.assertEqual(caps["max_frozen_rows"], 64)
            self.assertEqual(caps["max_frozen_columns"], 26)
            self.assertTrue({"merge_cells", "unmerge_cells", "sheet_properties_set"} <= set(caps["operations"]))

            spec = client.request("/openapi.json")
            schemas = spec["components"]["schemas"]
            merges_route = spec["paths"]["/v1/workbooks/{workbook}/merges"]["post"]
            self.assertEqual(
                merges_route["requestBody"]["content"]["application/json"]["schema"]["$ref"],
                "#/components/schemas/MergesReadRequest",
            )
            self.assertEqual(
                merges_route["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
                "#/components/schemas/MergesCatalog",
            )
            for schema_name in ("MergeCellsOperation", "UnmergeCellsOperation", "SheetPropertiesSetOperation"):
                self.assertIn(schema_name, schemas)
                self.assertIs(schemas[schema_name]["additionalProperties"], False)
            self.assertIn("merges", schemas["PasteOperation"]["properties"])
            self.assertIn("confirm_discard", schemas["PasteOperation"]["properties"])
            self.assertIn("discard_count", schemas["Error"]["properties"])
            self.assertIn("samples", schemas["Error"]["properties"])

    def test_rest_and_sdk_merges_clipboard_sheet_properties_and_presentation(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            # Unknown field rejection on /merges and geometry mutations.
            with self.assertRaises(APIError) as err:
                client.request(book.base + "/merges", {"expected_state": book.state, "bogus": 1})
            self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")
            with self.assertRaises(APIError) as err:
                book.apply("merge_cells", "Sheet1", r1=1, c1=1, r2=1, c2=2, extra_bad=True)
            self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

            # Seed cells and test discard confirmation + center via SDK.
            book.set(1, 1, "Title")
            book.set(1, 2, "DropMe")
            with self.assertRaises(APIError) as err:
                book.merge_cells(1, 1, 2, 2)
            self.assertEqual(err.exception.status, 409)
            self.assertEqual(err.exception.body["code"], "MERGE_DISCARD_REQUIRED")
            self.assertEqual(err.exception.body["discard_count"], 1)

            receipt = book.merge_cells(1, 1, 2, 2, confirm_discard=True, center=True)
            self.assertEqual(receipt["merged_range"], [1, 1, 2, 2])
            self.assertEqual(receipt["discarded_count"], 1)
            self.assertEqual(book.merges()["ranges"], [[1, 1, 2, 2]])
            self.assertEqual(book.merges(r1=5, c1=5, r2=6, c2=6)["ranges"], [])

            # Stale expected_state on /merges returns 409 STALE_STATE.
            with self.assertRaises(APIError) as err:
                client.request(book.base + "/merges", {"expected_state": "stale:0", "sheet": "Sheet1"})
            self.assertEqual(err.exception.status, 409)
            self.assertEqual(err.exception.body["code"], "STALE_STATE")

            # /clipboard returns relative merges wholly inside the copied range, excluding partials.
            clip_full = client.request(book.base + "/clipboard", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 3})
            self.assertEqual(clip_full["merges"], [[0, 0, 1, 1]])
            clip_partial = client.request(book.base + "/clipboard", {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 1, "c2": 2})
            self.assertEqual(clip_partial["merges"], [])

            # Paste the clipboard matrix + merges onto an unmerged destination recreates the merge.
            book.apply(
                "paste", "Sheet1", row=5, col=1,
                rows=[[{"source": "Title", "input_kind": "text", "style": {"align": "center"}}, {}], [{}, {}]],
                merges=clip_full["merges"],
            )
            self.assertEqual(book.merges()["ranges"], [[1, 1, 2, 2], [5, 1, 6, 2]])
            book.unmerge_cells(5, 1, 6, 2)
            self.assertEqual(book.merges()["ranges"], [[1, 1, 2, 2]])

            # Sheet properties: add Sheet2, color + hide, check GET info, clear color, enforce LAST_VISIBLE_SHEET.
            book.apply("sheet_add", name="Sheet2")
            book.set_sheet_properties("Sheet2", visibility="hidden", tab_color="#336699")
            info = book.refresh()
            by_name = {s["name"]: s for s in info["sheets"]}
            self.assertTrue(by_name["Sheet2"]["hidden"])
            self.assertEqual(by_name["Sheet2"]["tab_color"], "#336699")
            with self.assertRaises(APIError) as err:
                book.set_sheet_properties("Sheet1", visibility="hidden")
            self.assertEqual(err.exception.body["code"], "LAST_VISIBLE_SHEET")
            book.set_sheet_properties("Sheet2", visibility="visible", tab_color=None)
            by_name = {s["name"]: s for s in book.refresh()["sheets"]}
            self.assertFalse(by_name["Sheet2"]["hidden"])
            self.assertIsNone(by_name["Sheet2"]["tab_color"])

            # Presentation get/set + live SUBTOTAL(109, ...) recalculation over HTTP.
            book.set(10, 1, "10")
            book.set(11, 1, "20")
            book.set(12, 1, "30")
            book.set(13, 1, "=SUBTOTAL(109,A10:A12)")
            self.assertEqual(book.read("Sheet1", 13, 1, 13, 1)["cells"][0]["value"], 60)
            pres = {"default_row_height": 28, "hidden_row_ranges": [[10, 10]], "frozen_rows": 20}
            book.set_presentation(pres)
            self.assertEqual(book.get_presentation(), pres)
            # Row 11 (0-based 10) is hidden -> 10 + 30 = 40.
            self.assertEqual(book.read("Sheet1", 13, 1, 13, 1)["cells"][0]["value"], 40)

    def test_cli_geometry_commands_local_and_remote_and_hook_rollback(self):
        # Local file mode: create, populate, merge (discard check + confirm + center), list read-only, unmerge.
        self.assertEqual(self._run_cli("create").returncode, 0)
        self.assertEqual(self._run_cli("set", "A1", "10").returncode, 0)
        self.assertEqual(self._run_cli("set", "A2", "20").returncode, 0)
        self.assertEqual(self._run_cli("set", "A3", "30").returncode, 0)
        self.assertEqual(self._run_cli("set", "A4", "=SUBTOTAL(109,A1:A3)").returncode, 0)
        self.assertEqual(self._run_cli("set", "B1", "Drop").returncode, 0)

        # Merge without --confirm-discard fails with structured MERGE_DISCARD_REQUIRED.
        rejected = self._run_cli("merge", "A1:B1")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(json.loads(rejected.stderr)["code"], "MERGE_DISCARD_REQUIRED")

        merged = self._run_cli("merge", "A1:B1", "--confirm-discard", "--center")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        self.assertEqual(json.loads(merged.stdout)["merged_range"], [1, 1, 1, 2])

        # Read-only merges listing works via CLI.
        listed = self._run_cli("merges", "--range", "A1:C5")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(json.loads(listed.stdout)["ranges"], [[1, 1, 1, 2]])

        unmerged = self._run_cli("unmerge", "A1:B1")
        self.assertEqual(unmerged.returncode, 0, unmerged.stderr)
        self.assertEqual(json.loads(unmerged.stdout)["removed_ranges"], [[1, 1, 1, 2]])

        # sheet-dimensions & sheet-freeze + SUBTOTAL(109) live check over --url remote service.
        with LocalService() as client:
            dims = self._run_cli(
                "sheet-dimensions",
                "--default-row-height", "30",
                "--default-column-width", "125",
                "--row-height", "2:44",
                "--column-width", "B:180",
                "--hide-rows", "2:2",
                url=client.url, token=client.token,
            )
            self.assertEqual(dims.returncode, 0, dims.stderr)
            freeze = self._run_cli("sheet-freeze", "--rows", "20", "--columns", "10", url=client.url, token=client.token)
            self.assertEqual(freeze.returncode, 0, freeze.stderr)
            # Row 2 hidden -> A1 + A3 = 40.
            subtotal = self._run_cli("read", "A4", url=client.url, token=client.token)
            self.assertEqual(subtotal.returncode, 0, subtotal.stderr)
            self.assertEqual(json.loads(subtotal.stdout)["cells"][0]["value"], 40)

            # sheet-tab-color, sheet-hide (refused on last visible sheet), add Sheet2, hide & unhide.
            color = self._run_cli("sheet-tab-color", "Sheet1", "#1a2b3c", url=client.url, token=client.token)
            self.assertEqual(color.returncode, 0, color.stderr)
            self.assertEqual(json.loads(color.stdout)["tab_color"], "#1A2B3C")

            hide_last = self._run_cli("sheet-hide", "Sheet1", url=client.url, token=client.token)
            self.assertNotEqual(hide_last.returncode, 0)
            self.assertEqual(json.loads(hide_last.stderr)["code"], "LAST_VISIBLE_SHEET")

            with client.open(self.path) as book:
                book.apply("sheet_add", name="Sheet2")
            self.assertEqual(self._run_cli("sheet-hide", "Sheet2", url=client.url, token=client.token).returncode, 0)
            self.assertEqual(self._run_cli("sheet-unhide", "Sheet2", url=client.url, token=client.token).returncode, 0)
            cleared = self._run_cli("sheet-tab-color", "Sheet1", "clear", url=client.url, token=client.token)
            self.assertEqual(cleared.returncode, 0, cleared.stderr)
            self.assertIsNone(json.loads(cleared.stdout)["tab_color"])

        # Hook rollback parity via CLI --handler.
        handler = Path(self.temp.name) / "block.py"
        handler.write_text("def on_change(context, event):\n    raise ValueError('no discard')\n", encoding="utf-8")
        self.assertEqual(self._run_cli("set", "B2", "KeepMe").returncode, 0)
        blocked = self._run_cli("merge", "A2:B2", "--confirm-discard", handler=handler)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertEqual(json.loads(blocked.stderr)["code"], "HOOK_FAILED")
        self.assertEqual(json.loads(self._run_cli("merges").stdout)["ranges"], [])


if __name__ == "__main__":
    unittest.main()
