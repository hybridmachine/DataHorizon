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

    def _run_cli(self, *cli_args, url=None, token=None, handler=None, readonly=False, stdin_text=None):
        cmd = [sys.executable, "-m", "datahorizon.cli"]
        if url:
            cmd += ["--url", url]
        if handler:
            cmd += ["--handler", str(handler)]
        if readonly:
            cmd += ["--readonly"]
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
            self.assertEqual(
                schemas["SheetPropertiesSetOperation"]["anyOf"],
                [{"required": ["visibility"]}, {"required": ["tab_color"]}],
            )
            self.assertEqual(schemas["MergesCatalog"]["properties"]["ranges"]["maxItems"], 10_000)
            self.assertIn("sheet", schemas["Receipt"]["properties"])
            self.assertEqual(
                spec["paths"]["/v1/workbooks/{workbook}"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
                "#/components/schemas/WorkbookInfo",
            )
            self.assertIn("hidden", schemas["SheetSummary"]["properties"])
            self.assertIn("tab_color", schemas["SheetSummary"]["properties"])
            self.assertEqual(
                spec["paths"]["/v1/workbooks/{workbook}/clipboard"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
                "#/components/schemas/ClipboardResponse",
            )
            self.assertIn("merges", schemas["ClipboardResponse"]["properties"])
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

    def test_rest_validation_clipboard_modes_and_paste_formats_merges(self):
        with LocalService() as client, client.open(self.path, create=True) as book:
            # Omitted coordinates on merge_cells / unmerge_cells must reject (never default to 1,1).
            for action in ("merge_cells", "unmerge_cells"):
                with self.assertRaises(APIError) as err:
                    book.apply(action, "Sheet1", r1=1, c1=1, r2=2)
                self.assertEqual(err.exception.status, 400)
                self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

            # POST /merges rejects missing expected_state, partial coordinates, and unknown sheets.
            with self.assertRaises(APIError) as err:
                client.request(book.base + "/merges", {"sheet": "Sheet1"})
            self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

            with self.assertRaises(APIError) as err:
                client.request(book.base + "/merges", {"expected_state": book.state, "sheet": "Sheet1", "r1": 1, "c1": 1})
            self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

            with self.assertRaises(APIError) as err:
                client.request(book.base + "/merges", {"expected_state": book.state, "sheet": "NoSuchSheet"})
            self.assertEqual(err.exception.status, 404)
            self.assertEqual(err.exception.body["code"], "SHEET_NOT_FOUND")

            # /clipboard returns merges in cached mode and [] when projected rows are requested.
            book.merge_cells(1, 1, 2, 2)
            clip_cached = client.request(
                book.base + "/clipboard",
                {"sheet": "Sheet1", "r1": 1, "c1": 1, "r2": 3, "c2": 3, "calculation": "cached"},
            )
            self.assertEqual(clip_cached["merges"], [[0, 0, 1, 1]])
            clip_rows = client.request(
                book.base + "/clipboard",
                {"sheet": "Sheet1", "rows": [1, 2], "c1": 1, "c2": 3},
            )
            self.assertEqual(clip_rows["merges"], [])

            # paste(mode="formats") with merges still enforces MERGE_DISCARD_REQUIRED when covered cells have data.
            book.set(5, 1, "Anchor")
            book.set(5, 2, "Covered")
            with self.assertRaises(APIError) as err:
                book.apply(
                    "paste", "Sheet1", row=5, col=1, mode="formats",
                    rows=[[{"style": {"bold": True}}, {}], [{}, {}]],
                    merges=[[0, 0, 1, 1]],
                    confirm_discard=False,
                )
            self.assertEqual(err.exception.status, 409)
            self.assertEqual(err.exception.body["code"], "MERGE_DISCARD_REQUIRED")

            book.apply(
                "paste", "Sheet1", row=5, col=1, mode="formats",
                rows=[[{"style": {"bold": True}}, {}], [{}, {}]],
                merges=[[0, 0, 1, 1]],
                confirm_discard=True,
            )
            self.assertEqual(book.merges()["ranges"], [[1, 1, 2, 2], [5, 1, 6, 2]])
            self.assertEqual(book.read("Sheet1", 5, 2, 5, 2)["cells"], [])

    def test_sdk_guards_readonly_idempotency_and_partial_updates(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                # Partial merges() coords and empty set_sheet_properties() reject client-side.
                with self.assertRaises(ValueError):
                    book.merges(r1=1, c1=1)
                with self.assertRaises(ValueError):
                    book.set_sheet_properties("Sheet1")

                # Partial set_sheet_properties preserves the untouched field.
                book.apply("sheet_add", name="Sheet2")
                book.set_sheet_properties("Sheet2", visibility="hidden", tab_color="#112233")
                book.set_sheet_properties("Sheet2", visibility="visible")
                by_name = {s["name"]: s for s in book.refresh()["sheets"]}
                self.assertFalse(by_name["Sheet2"]["hidden"])
                self.assertEqual(by_name["Sheet2"]["tab_color"], "#112233")

                # operation_id idempotent retry on merge_cells, set_sheet_properties, set_presentation.
                st = book.state
                r1 = book.merge_cells(1, 1, 2, 2, operation_id="op-merge-1")
                book.state = st
                r2 = book.merge_cells(1, 1, 2, 2, operation_id="op-merge-1")
                self.assertEqual(r1["state"], r2["state"])

                st = book.state
                p1 = book.set_sheet_properties("Sheet2", tab_color="#445566", operation_id="op-props-1")
                book.state = st
                p2 = book.set_sheet_properties("Sheet2", tab_color="#445566", operation_id="op-props-1")
                self.assertEqual(p1["state"], p2["state"])

                st = book.state
                m1 = book.set_presentation({"frozen_rows": 4}, operation_id="op-pres-1")
                book.state = st
                m2 = book.set_presentation({"frozen_rows": 4}, operation_id="op-pres-1")
                self.assertEqual(m1["state"], m2["state"])

            # Closed workbook guards fire before argument validation.
            with self.assertRaisesRegex(ValueError, "closed"):
                book.set_sheet_properties("Sheet1")
            with self.assertRaisesRegex(ValueError, "closed"):
                book.merges()

            # Read-only handle refuses geometry writes with 403 READ_ONLY.
            with client.open(self.path, readonly=True) as ro_book:
                self.assertEqual(ro_book.merges()["ranges"], [[1, 1, 2, 2]])
                with self.assertRaises(APIError) as err:
                    ro_book.merge_cells(3, 1, 4, 2)
                self.assertEqual(err.exception.status, 403)
                self.assertEqual(err.exception.body["code"], "READ_ONLY")
                with self.assertRaises(APIError) as err:
                    ro_book.set_sheet_properties("Sheet2", visibility="hidden")
                self.assertEqual(err.exception.status, 403)
                self.assertEqual(err.exception.body["code"], "READ_ONLY")

    def test_cli_review_edge_cases_and_validation(self):
        self.assertEqual(self._run_cli("create").returncode, 0)
        self.assertEqual(self._run_cli("merge", "A1:B2").returncode, 0)

        # Remote merges over --url must NOT fail with OPEN_MODE_CONFLICT while a writable handle is open.
        with LocalService() as client, client.open(self.path) as book:
            remote_merges = self._run_cli("merges", "--range", "A1", url=client.url, token=client.token)
            self.assertEqual(remote_merges.returncode, 0, remote_merges.stderr)
            self.assertEqual(json.loads(remote_merges.stdout)["ranges"], [[1, 1, 2, 2]])
            # Seed legacy v3 rows + hidden_rows so we verify CLI preserves & updates them cleanly.
            book.set_presentation({"rows": {"1": 36}, "hidden_rows": [4], "hidden_columns": [2]})

        # Single-cell unmerge A1 removes the merge covering A1:B2.
        unmerged = self._run_cli("unmerge", "A1")
        self.assertEqual(unmerged.returncode, 0, unmerged.stderr)
        self.assertEqual(json.loads(unmerged.stdout)["removed_ranges"], [[1, 1, 2, 2]])

        # --unhide-rows, --hide-columns, --unhide-columns, updating legacy rows/hidden_rows, sheet-freeze --rows 0.
        dims = self._run_cli(
            "sheet-dimensions",
            "--row-height", "2:48",
            "--unhide-rows",
            "--unhide-columns",
            "--hide-columns", "A:B",
        )
        self.assertEqual(dims.returncode, 0, dims.stderr)
        freeze0 = self._run_cli("sheet-freeze", "--rows", "0")
        self.assertEqual(freeze0.returncode, 0, freeze0.stderr)
        with LocalService() as client, client.open(self.path, readonly=True) as ro:
            pres = ro.get_presentation()
            self.assertEqual(pres["row_ranges"], [[1, 1, 48]])
            self.assertNotIn("rows", pres)
            self.assertNotIn("hidden_rows", pres)
            self.assertNotIn("hidden_columns", pres)
            self.assertEqual(pres["hidden_column_ranges"], [[0, 1]])
            self.assertEqual(pres["frozen_rows"], 0)

        # --json-stdin applies raw presentation payload and rejects invalid JSON or mixed flags.
        from_stdin = self._run_cli("sheet-dimensions", "--json-stdin", stdin_text='{"default_row_height": 26}')
        self.assertEqual(from_stdin.returncode, 0, from_stdin.stderr)
        bad_json = self._run_cli("sheet-dimensions", "--json-stdin", stdin_text="{not-json")
        self.assertNotEqual(bad_json.returncode, 0)
        mixed = self._run_cli("sheet-dimensions", "--json-stdin", "--default-row-height", "26", stdin_text="{}")
        self.assertNotEqual(mixed.returncode, 0)

        # --readonly refuses geometry writes.
        ro_merge = self._run_cli("merge", "A1:B2", readonly=True)
        self.assertNotEqual(ro_merge.returncode, 0)
        self.assertEqual(json.loads(ro_merge.stderr)["code"], "READ_ONLY")

        # Pre-validated CLI bad inputs fail cleanly with exit 1.
        for bad_args in (
            ("merge", "B2:A1"),
            ("merge", "A1"),
            ("sheet-freeze",),
            ("sheet-dimensions",),
            ("sheet-dimensions", "--column-width", "ß:100"),
            ("sheet-dimensions", "--row-height", "0:24"),
            ("sheet-dimensions", "--column-width", "16385:100"),
            ("sheet-dimensions", "--row-height", "2:24.5"),
        ):
            res = self._run_cli(*bad_args)
            self.assertNotEqual(res.returncode, 0, f"expected failure for {bad_args!r}")


if __name__ == "__main__":
    unittest.main()
