# SPDX-License-Identifier: GPL-3.0-only
"""REST, OpenAPI, Python SDK, and Managed CLI parity tests for Increment 8a (Native Format v13)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from datahorizon.client import LocalService
from datahorizon.service import CAPABILITIES, openapi


class FormulaReachOpenAPITests(unittest.TestCase):
    def test_capabilities_advertise_v13_formula_reach(self):
        self.assertGreaterEqual(CAPABILITIES["format_version"], 13)
        self.assertIn(13, CAPABILITIES["supported_format_versions"])
        self.assertEqual(CAPABILITIES["max_names"], 1024)
        self.assertEqual(CAPABILITIES["max_sheet_tables"], 256)
        for flag in (
            "error_literal_cells",
            "formula_defined_names",
            "sheet_scoped_names",
            "expression_names",
            "sheet_tables",
            "structured_references",
            "auto_filter",
        ):
            self.assertIs(CAPABILITIES[flag], True, flag)
        for op in ("sheet_table_save", "sheet_table_delete", "auto_filter_set", "auto_filter_clear"):
            self.assertIn(op, CAPABILITIES["operations"])

    def test_openapi_documents_v13_schemas_and_routes(self):
        spec = openapi()
        paths = spec["paths"]
        self.assertIn("/v1/workbooks/{workbook}/sheet-tables", paths)
        st_post = paths["/v1/workbooks/{workbook}/sheet-tables"]["post"]
        self.assertEqual(
            st_post["requestBody"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/SheetTablesReadRequest",
        )
        self.assertEqual(
            st_post["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/SheetTablesCatalog",
        )

        schemas = spec["components"]["schemas"]
        broken = schemas["Receipt"]["properties"]["broken_table_formulas"]
        self.assertEqual(broken["maxItems"], CAPABILITIES["max_sheet_tables"])
        self.assertEqual(broken["items"]["type"], "string")
        self.assertIn("error", schemas["CellEdit"]["properties"]["kind"]["enum"])
        for name in (
            "SheetTable",
            "SheetTableColumn",
            "SheetTableFilter",
            "SheetTableStyle",
            "AutoFilter",
            "SheetTablesReadRequest",
            "SheetTablesCatalog",
            "SheetTableSaveOperation",
            "SheetTableDeleteOperation",
            "AutoFilterSetOperation",
            "AutoFilterClearOperation",
        ):
            self.assertIn(name, schemas, name)
        # Extended WorkbookName & NameSaveOperation fields.
        wb_name_props = schemas["WorkbookName"]["properties"]
        for field in ("kind", "scope_sheet_id", "scope_sheet", "formula", "hidden", "comment"):
            self.assertIn(field, wb_name_props)
        save_name_props = schemas["NameSaveOperation"]["properties"]
        for field in ("kind", "formula", "scope_sheet", "hidden", "comment", "base_sheet", "base_row", "base_col"):
            self.assertIn(field, save_name_props)
        # ListRequest & ListValuesRequest accept table_id and auto_filter.
        self.assertIn("table_id", schemas["ListRequest"]["properties"])
        self.assertIn("auto_filter", schemas["ListRequest"]["properties"])
        self.assertIn("table_id", schemas["ListValuesRequest"]["properties"])
        self.assertIn("auto_filter", schemas["ListValuesRequest"]["properties"])


class FormulaReachRestSdkCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "api8a.dhwb"

    def _run_cli(self, *args, client=None, stdin_text=None):
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "service"), "NO_PROXY": "127.0.0.1,localhost"}
        cmd = [sys.executable, "-m", "datahorizon.cli"]
        if client is not None:
            cmd.extend(["--url", client.url])
            env["DATAHORIZON_TOKEN"] = client.token
        cmd.extend([str(self.path), *args])
        proc = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(proc.returncode, 0, f"CLI failed: {proc.stderr}\n{proc.stdout}")
        return json.loads(proc.stdout)

    def test_rest_sdk_and_list_projection_over_sheet_tables_and_autofilter(self):
        with LocalService() as client:
            caps = client.request("/v1/capabilities")
            self.assertGreaterEqual(caps["format_version"], 13)
            self.assertEqual(caps["max_names"], 1024)
            with client.open(self.path, create=True) as book:
                # 1. Error literals through SDK.
                book.apply("edit", cells=[
                    {"row": 1, "col": 1, "source": "Item"},
                    {"row": 1, "col": 2, "source": "Amount"},
                    {"row": 2, "col": 1, "source": "Pens"},
                    {"row": 2, "col": 2, "source": "10"},
                    {"row": 3, "col": 1, "source": "Ink"},
                    {"row": 3, "col": 2, "source": "25"},
                    {"row": 5, "col": 1, "source": "#N/A", "kind": "error"},
                    {"row": 5, "col": 2, "source": "=ISNA(A5)"},
                ])
                r = book.read(r1=5, c1=1, r2=5, c2=2)["cells"]
                self.assertEqual(r[0]["kind"], "error")
                self.assertEqual(r[0]["display"], "#N/A")
                self.assertEqual(r[1]["value"], True)

                # 2. Extended workbook & sheet-scoped expression names through SDK.
                book.apply("sheet_add", name="Rates")
                nid_wb = book.save_name("TaxFactor", kind="expression", formula="=0.1", comment="Standard")["name_id"]
                nid_local = book.save_name("TaxFactor", kind="expression", formula="=0.25", scope_sheet="Rates")["name_id"]
                nid_hidden = book.save_name("Internal.Flag", kind="expression", formula="=42", hidden=True)["name_id"]
                all_names = book.names()["names"]
                self.assertEqual(len(all_names), 3)
                visible_names = book.names(include_hidden=False)["names"]
                self.assertEqual(len(visible_names), 2)
                rates_names = book.names(scope_sheet="Rates")["names"]
                self.assertEqual([n["id"] for n in rates_names], [nid_local])
                self.assertIsNotNone(nid_wb)
                self.assertIsNotNone(nid_hidden)

                # 3. Sheet tables & structured references + direct list_view/list_values by table_id.
                tid = book.save_sheet_table(
                    "Sales",
                    sheet="Sheet1",
                    r1=1,
                    c1=1,
                    r2=3,
                    c2=2,
                    header_row=True,
                    filters=[{"col": 2, "op": ">", "value": 15}],
                    style={"name": "TableStyleMedium2", "show_row_stripes": True},
                )["table_id"]
                book.apply("edit", cells=[{"row": 1, "col": 4, "source": "=SUM(Sales[Amount])*TaxFactor"}])
                self.assertAlmostEqual(book.read(r1=1, c1=4, r2=1, c2=4)["cells"][0]["value"], 3.5)

                cat = book.sheet_tables(sheet="Sheet1")
                self.assertEqual(len(cat["tables"]), 1)
                self.assertEqual(cat["tables"][0]["id"], tid)

                # Direct list_view and list_values targeting table_id apply table's stored filter (>15 -> Ink only).
                proj = client.request(book.base + "/list", {"sheet": "Sheet1", "table_id": tid})
                self.assertEqual(proj["matching"], 1)
                self.assertEqual(proj["rows"], [1, 3])
                vals = client.request(book.base + "/list/values", {"sheet": "Sheet1", "table_id": tid, "expected_state": book.state})
                self.assertEqual(vals["rows"][1][0]["value"], "Ink")

                # 4. Standalone AutoFilter + direct list_view by auto_filter=True.
                book.set_auto_filter(1, 1, 3, 2, sheet="Sheet1", filters=[{"col": 2, "op": "<", "value": 15}])
                af_proj = client.request(book.base + "/list", {"sheet": "Sheet1", "auto_filter": True})
                self.assertEqual(af_proj["matching"], 1)
                self.assertEqual(af_proj["rows"], [1, 2])
                book.clear_auto_filter(sheet="Sheet1")
                self.assertEqual(book.sheet_tables(sheet="Sheet1")["auto_filters"], [])
                book.delete_sheet_table(table_id=tid)
                self.assertEqual(book.sheet_tables(sheet="Sheet1")["tables"], [])

    def test_cli_parity_for_extended_names_sheet_tables_and_autofilter(self):
        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("edit", cells=[
                    {"row": 1, "col": 1, "source": "Product"},
                    {"row": 1, "col": 2, "source": "Price"},
                    {"row": 2, "col": 1, "source": "Pen"},
                    {"row": 2, "col": 2, "source": "5"},
                ])
            # CLI: extended expression name save, read, exclude-hidden, delete.
            saved = self._run_cli(
                "names", "save", "--name", "Markup", "--formula", "=1.5", "--comment", "Margin", "--hidden",
                client=client,
            )
            nid = saved["name_id"]
            listed_all = self._run_cli("names", "read", client=client)["names"]
            self.assertEqual([n["name"] for n in listed_all], ["Markup"])
            self.assertEqual(listed_all[0]["formula"], "=1.5")
            listed_vis = self._run_cli("names", "read", "--exclude-hidden", client=client)["names"]
            self.assertEqual(listed_vis, [])
            self._run_cli("names", "delete", nid, client=client)

            # CLI: sheet-table-save, sheet-tables, auto-filter-set, auto-filter-clear, sheet-table-delete.
            st = self._run_cli("sheet-table-save", "--name", "Catalog", "--range", "A1:B2", client=client)
            tid = st["table_id"]
            cat = self._run_cli("sheet-tables", "--sheet", "Sheet1", client=client)
            self.assertEqual(len(cat["tables"]), 1)
            self.assertEqual(cat["tables"][0]["id"], tid)
            self.assertEqual([c["name"] for c in cat["tables"][0]["columns"]], ["Product", "Price"])

            self._run_cli(
                "auto-filter-set", "A1:B2", "--filters-json", '[{"col":2,"op":">","value":1}]',
                client=client,
            )
            cat2 = self._run_cli("sheet-tables", "--sheet", "Sheet1", client=client)
            self.assertEqual(len(cat2["auto_filters"]), 1)
            self._run_cli("auto-filter-clear", "--sheet", "Sheet1", client=client)
            self._run_cli("sheet-table-delete", "--name", "Catalog", client=client)
            cat3 = self._run_cli("sheet-tables", "--sheet", "Sheet1", client=client)
            self.assertEqual(cat3["tables"], [])
            self.assertEqual(cat3["auto_filters"], [])

    def test_pr8a_b_review_regressions(self):
        from datahorizon.client import APIError
        from datahorizon.service import openapi

        # 1. OpenAPI: table_id/auto_filter only on ListRequest/ListValuesRequest/ListExportRequest (not RecordRequest/ListJobRequest)
        spec = openapi()
        schemas = spec["components"]["schemas"]
        for name in ("ListRequest", "ListValuesRequest", "ListExportRequest"):
            self.assertIn("table_id", schemas[name]["properties"])
            self.assertIn("auto_filter", schemas[name]["properties"])
        self.assertNotIn("table_id", schemas["RecordRequest"]["properties"])
        self.assertNotIn("auto_filter", schemas["RecordRequest"]["properties"])
        self.assertNotIn("table_id", schemas["ListJobRequest"]["properties"])
        self.assertEqual(schemas["ListRequest"]["properties"]["filters"]["maxItems"], 64)
        self.assertEqual(schemas["SheetTableDeleteOperation"]["anyOf"], [{"required": ["table_id"]}, {"required": ["name"]}])

        with LocalService() as client:
            with client.open(self.path, create=True) as book:
                book.apply("sheet_add", name="Sheet2")
                book.apply("edit", "Sheet2", cells=[
                    {"row": 1, "col": 1, "source": "K"},
                    {"row": 1, "col": 2, "source": "V"},
                    {"row": 2, "col": 1, "source": "A"},
                    {"row": 2, "col": 2, "source": "5"},
                    {"row": 3, "col": 1, "source": "B"},
                    {"row": 3, "col": 2, "source": "10"},
                ])
                # 2. SDK save_sheet_table update by table_id on non-Sheet1 & style=None clearing
                tid = book.save_sheet_table(
                    "S2Table", sheet="Sheet2", r1=1, c1=1, r2=3, c2=2,
                    style={"name": "TableStyleMedium2", "show_row_stripes": True},
                    filters=[{"col": 2, "op": ">", "value": i} for i in range(10)],
                )["table_id"]
                book.save_sheet_table("S2Renamed", table_id=tid, style=None)
                tbl = book.sheet_tables(table_id=tid)["tables"][0]
                self.assertEqual(tbl["name"], "S2Renamed")
                self.assertNotIn("style", tbl)

                # 3. _resolve_list_args supports >8 filters from saved table (10 filters -> 0 rows > 9? wait: V=10 > 9 -> 1 row!)
                proj = book.list_values(table_id=tid)
                self.assertEqual(len(proj["rows"]), 2)  # header + row 3 (V=10 > 9)
                self.assertEqual(proj["rows"][1][0]["value"], "B")

                # 4. 1-row totals-only table returns 0 data rows (does not project totals row as data)
                book.apply("edit", "Sheet2", cells=[{"row": 10, "col": 1, "source": "Total"}])
                tot_tid = book.save_sheet_table("TotOnly", sheet="Sheet2", r1=10, c1=1, r2=10, c2=1, header_row=False, totals_row=True)["table_id"]
                tot_proj = client.request(book.base + "/list", {"table_id": tot_tid})
                self.assertEqual((tot_proj["rows"], tot_proj["matching"], tot_proj["total"]), ([], 0, 0))

                # 5. _resolve_list_args strict validation: non-bool auto_filter, wrong sheet, conflicting r1/header
                for bad_body in (
                    {"sheet": "Sheet2", "auto_filter": "false"},
                    {"table_id": None, "r1": 1, "c1": 1, "r2": 2, "c2": 1},
                    {"sheet": "Sheet1", "table_id": tid},
                    {"table_id": tid, "r1": 1},
                    {"table_id": tid, "header": False},
                ):
                    with self.assertRaises(APIError) as exc:
                        client.request(book.base + "/list", bad_body)
                    self.assertEqual(exc.exception.status, 400, bad_body)

                # 6. sheet_tables.read rejects non-string name/table_id and applies both when provided
                with self.assertRaises(APIError) as exc:
                    client.request(book.base + "/sheet-tables", {"expected_state": book.state, "name": None})
                self.assertEqual(exc.exception.status, 400)
                with self.assertRaises(APIError) as exc:
                    client.request(book.base + "/sheet-tables", {"expected_state": book.state, "table_id": tid, "name": "Wrong"})
                self.assertEqual(exc.exception.status, 404)

                # 7. SDK names(scope_sheet=None) filters workbook-only; save_name clears comment/base_row/base_col/scope_sheet
                nid_wb = book.save_name("WbOnly", kind="expression", formula="=1")["name_id"]
                nid_s2 = book.save_name(
                    "S2Scoped", kind="expression", formula="=A1",
                    scope_sheet="Sheet2", comment="note", base_sheet="Sheet2", base_row=5, base_col=3,
                )["name_id"]
                wb_only = book.names(scope_sheet=None)["names"]
                self.assertEqual([n["id"] for n in wb_only], [nid_wb])
                book.save_name("S2Scoped", name_id=nid_s2, scope_sheet=None, comment=None, base_sheet=None, base_row=None, base_col=None)
                updated = book.names("S2Scoped")["names"][0]
                self.assertIsNone(updated["scope_sheet_id"])
                self.assertIsNone(updated.get("comment"))
                self.assertIsNone(updated.get("base_row"))
                self.assertIsNone(updated.get("base_col"))

                # 8. name_delete rejects extra name_save fields
                with self.assertRaises(APIError) as exc:
                    book.apply("name_delete", name_id=nid_wb, formula="=2")
                self.assertEqual(exc.exception.status, 400)

                # 9. sheet_table_delete validates sheet match
                with self.assertRaises(APIError) as exc:
                    book.delete_sheet_table(table_id=tid, sheet="Sheet1")
                self.assertEqual(exc.exception.status, 400)

            # 10. CLI: set --kind error, names --no-hidden / --base-row, sheet-table-save --no-totals-row on non-Sheet1
            self._run_cli("set", "E1", "#N/A", "--kind", "error", "--sheet", "Sheet2", client=client)
            self._run_cli("sheet-table-save", "--table-id", tot_tid, "--no-totals-row", "--header-row", client=client)
            tot_after = self._run_cli("sheet-tables", "--table-id", tot_tid, client=client)["tables"][0]
            self.assertEqual((tot_after["header_row"], tot_after["totals_row"]), (True, False))
            self._run_cli("names", "save", nid_s2, "--name", "S2Scoped", "--hidden", "--base-sheet", "Sheet2", "--base-row", "2", "--base-col", "2", client=client)
            self._run_cli("names", "save", nid_s2, "--name", "S2Scoped", "--no-hidden", client=client)
            self.assertFalse(self._run_cli("names", "read", "--name", "S2Scoped", client=client)["names"][0]["hidden"])


if __name__ == "__main__":
    unittest.main()
