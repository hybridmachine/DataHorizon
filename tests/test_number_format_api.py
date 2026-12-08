# SPDX-License-Identifier: GPL-3.0-only
"""REST, OpenAPI, Python SDK, and Managed CLI tests for Increment 4 (PR 4B)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))

from datahorizon.client import APIError, LocalService
from datahorizon.service import CAPABILITIES, openapi

ROOT = Path(__file__).resolve().parents[1]


class NumberFormatApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "api-book.dhwb"

    def tearDown(self):
        self.tmp.cleanup()

    def test_openapi_and_capabilities_declare_v12_and_format_preview(self):
        self.assertGreaterEqual(CAPABILITIES["format_version"], 12)
        self.assertIn(12, CAPABILITIES["supported_format_versions"])
        self.assertTrue(CAPABILITIES["custom_number_formats"])
        self.assertEqual(CAPABILITIES["max_number_format_length"], 512)
        self.assertEqual(CAPABILITIES["import_date_modes"], ["native", "serial"])

        spec = openapi()
        self.assertIn("/v1/format/preview", spec["paths"])
        op = spec["paths"]["/v1/format/preview"]["post"]
        self.assertEqual(
            op["requestBody"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/FormatPreviewRequest",
        )
        self.assertEqual(
            op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/FormatPreviewResponse",
        )
        schemas = spec["components"]["schemas"]
        self.assertIn("custom", schemas["Style"]["properties"]["format"]["enum"])
        self.assertEqual(schemas["Style"]["properties"]["number_format"]["maxLength"], 512)
        self.assertEqual(schemas["XlsxUploadPreparation"]["properties"]["date_mode"]["enum"], ["native", "serial"])
        self.assertEqual(schemas["OdsUploadPreparation"]["properties"]["date_mode"]["enum"], ["native"])

    def test_format_preview_endpoint_sdk_and_rest_parity(self):
        with LocalService() as client:
            caps = client.request("/v1/capabilities")
            self.assertGreaterEqual(caps["format_version"], 12)
            self.assertTrue(caps["custom_number_formats"])

            # Colored negative number
            r1 = client.preview_number_format("#,##0.00;[Red]-#,##0.00", -1234.5)
            self.assertEqual(r1, {
                "valid": True,
                "display": "-1,234.50",
                "text_color": "#ff0000",
                "kind": "number",
                "locale_ignored": False,
                "error": None,
            })

            # Accounting repeat-space
            r2 = client.preview_number_format('_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)', 42.5)
            self.assertEqual(r2["display"], " $ 42.50 ")
            self.assertIsNone(r2["text_color"])

            # ISO Temporal date preview
            r3 = client.preview_number_format("mmm d, yyyy", "2026-12-07", value_kind="date")
            self.assertEqual(r3["display"], "Dec 7, 2026")
            self.assertEqual(r3["kind"], "date")

            # Locale currency tag
            r4 = client.preview_number_format("[$€-407]#,##0.00", 99.5)
            self.assertEqual(r4["display"], "€99.50")
            self.assertTrue(r4["locale_ignored"])

            # Uninterpreted code returns valid=False with General display fallback
            r5 = client.preview_number_format("[Bogus]0.00", 42.5)
            self.assertFalse(r5["valid"])
            self.assertEqual(r5["kind"], "uninterpreted")
            self.assertEqual(r5["display"], "42.5")
            self.assertIsNotNone(r5["error"])

            # Control character or empty code rejects with 400 INVALID_STYLE
            with self.assertRaises(APIError) as ctx:
                client.preview_number_format("", 1)
            self.assertEqual(ctx.exception.status, 400)
            self.assertEqual(ctx.exception.body["code"], "INVALID_STYLE")

            with self.assertRaises(APIError) as ctx2:
                client.preview_number_format("0.00", "not-a-date", value_kind="date")
            self.assertEqual(ctx2.exception.status, 400)
            self.assertEqual(ctx2.exception.body["code"], "INVALID_ARGUMENT")

            # End-to-end workbook custom format + section color via SDK
            with client.open(self.path, create=True) as book:
                book.apply(
                    "edit",
                    "Sheet1",
                    cells=[
                        {
                            "row": 1,
                            "col": 1,
                            "source": "-55.25",
                            "style": {"format": "custom", "number_format": "$#,##0.00;[Red]($#,##0.00)"},
                        }
                    ],
                )
                self.assertEqual(book.refresh()["format_version"], 12)
                view = book.read("Sheet1", 1, 1, 1, 1)
                cell = view["cells"][0]
                self.assertEqual(cell["display"], "($55.25)")
                self.assertEqual(cell["effective_style"]["text_color"], "#ff0000")

    def test_cli_format_preview_stateless(self):
        env = {**os.environ, "PYTHONPATH": str(ROOT / "service")}
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "datahorizon.cli",
                str(self.path),  # never opened by stateless format-preview
                "format-preview",
                "--code",
                "#,##0.00;[Red]-#,##0.00",
                "--value",
                "-42.5",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["valid"])
        self.assertEqual(data["display"], "-42.50")
        self.assertEqual(data["text_color"], "#ff0000")
        self.assertFalse(self.path.exists())

        proc_date = subprocess.run(
            [
                sys.executable,
                "-m",
                "datahorizon.cli",
                "-",
                "format-preview",
                "--code",
                "dddd, mmmm d, yyyy",
                "--value",
                "2026-12-07",
                "--kind",
                "date",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc_date.returncode, 0, msg=proc_date.stderr)
        self.assertEqual(json.loads(proc_date.stdout)["display"], "Monday, December 7, 2026")

    def test_import_date_mode_validation(self):
        with LocalService() as client:
            with self.assertRaises(APIError) as ctx_bad:
                client.prepare_spreadsheet(b"not-a-zip", format="xlsx", date_mode="bogus")
            self.assertEqual(ctx_bad.exception.body["code"], "INVALID_ARGUMENT")

            with self.assertRaises(APIError) as ctx_ods:
                client.prepare_spreadsheet(b"not-a-zip", format="ods", date_mode="serial")
            self.assertEqual(ctx_ods.exception.body["code"], "INVALID_ARGUMENT")

            # PR 4B review regressions:
            # 1. Huge int -> 400 INVALID_ARGUMENT (not 500 OverflowError).
            with self.assertRaises(APIError) as ctx_big:
                client.preview_number_format("0.00", 10**400)
            self.assertEqual(ctx_big.exception.status, 400)
            self.assertEqual(ctx_big.exception.body["code"], "INVALID_ARGUMENT")

            # 2. Oversize string value -> 400 INVALID_ARGUMENT; @ amplification safely bounded.
            with self.assertRaises(APIError) as ctx_long:
                client.preview_number_format("@", "A" * 70_000, value_kind="text")
            self.assertEqual(ctx_long.exception.status, 400)
            amp = client.preview_number_format("@" * 512, "A" * 1000, value_kind="text")
            self.assertEqual(amp["display"], "####")

            # 3. OpenAPI OdsPreparationRequest uses OdsInlinePreparation (only "native") and FormatPreviewRequest scalar oneOf.
            spec = client.request("/openapi.json")
            ods_refs = [item["$ref"] for item in spec["components"]["schemas"]["OdsPreparationRequest"]["oneOf"]]
            self.assertIn("#/components/schemas/OdsInlinePreparation", ods_refs)
            self.assertEqual(spec["components"]["schemas"]["OdsInlinePreparation"]["properties"]["date_mode"]["enum"], ["native"])
            self.assertIn("oneOf", spec["components"]["schemas"]["FormatPreviewRequest"]["properties"]["value"])

            # 4. CLI format-preview handles non-finite strings and blank validation cleanly.
            env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "service")}
            proc_nan = subprocess.run(
                [sys.executable, "-m", "datahorizon.cli", "-", "format-preview", "--code", '"T-"@', "--value", "NaN"],
                capture_output=True, text=True, env=env, timeout=30,
            )
            self.assertEqual(proc_nan.returncode, 0, msg=proc_nan.stderr)
            self.assertEqual(json.loads(proc_nan.stdout)["display"], "T-NaN")

            proc_blank = subprocess.run(
                [sys.executable, "-m", "datahorizon.cli", "-", "format-preview", "--code", "0", "--value", "hello", "--kind", "blank"],
                capture_output=True, text=True, env=env, timeout=30,
            )
            self.assertNotEqual(proc_blank.returncode, 0)


if __name__ == "__main__":
    unittest.main()
