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
        self.assertEqual(CAPABILITIES["format_version"], 13)
        self.assertEqual(CAPABILITIES["supported_format_versions"], list(range(1, 14)))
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
            self.assertEqual(caps["format_version"], 13)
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


if __name__ == "__main__":
    unittest.main()
