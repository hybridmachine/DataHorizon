# SPDX-License-Identifier: GPL-3.0-only
"""PR 3B tests: REST, OpenAPI, Python SDK, and Managed CLI parity for v11 cell styles & sheet_styles."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from datahorizon import cli
from datahorizon.client import APIError, LocalService
from datahorizon.service import CAPABILITIES, openapi


class StylesOpenApiTests(unittest.TestCase):
    def test_capabilities_and_openapi_expose_v11_styles_and_sheet_styles(self):
        self.assertGreaterEqual(CAPABILITIES["format_version"], 11)
        self.assertIn(11, CAPABILITIES["supported_format_versions"])
        self.assertIn("sheet_styles_set", CAPABILITIES["operations"])
        self.assertTrue(CAPABILITIES["wider_cell_styles"])
        self.assertTrue(CAPABILITIES["sheet_styles"])

        spec = openapi()
        self.assertIn("/v1/workbooks/{workbook}/sheet-styles", spec["paths"])
        schemas = spec["components"]["schemas"]
        for name in (
            "Style", "Fill", "PatternFill", "GradientFill", "GradientStop",
            "SheetStylesReadRequest", "SheetStylesCatalog", "SheetStylesSetOperation",
        ):
            self.assertIn(name, schemas)
        style_props = schemas["Style"]["properties"]
        for key in (
            "valign", "indent", "rotation", "vertical_text", "shrink_to_fit",
            "underline", "strike", "vert_align", "fill", "border_color",
            "border_diagonal_down", "border_diagonal_down_color",
            "border_diagonal_up", "border_diagonal_up_color",
            "border_left_color", "border_right_color", "border_top_color", "border_bottom_color",
        ):
            self.assertIn(key, style_props)
        self.assertEqual(style_props["font_size"]["minimum"], 1)
        self.assertEqual(style_props["font_size"]["maximum"], 409)
        self.assertEqual(style_props["font_size"]["multipleOf"], 0.5)
        self.assertIn("center_across", style_props["align"]["enum"])
        self.assertIn("slant_dash_dot", style_props["border_left"]["enum"])
        self.assertFalse(schemas["SheetStylesSetOperation"]["additionalProperties"])


class StylesRestSdkCliTests(unittest.TestCase):
    def test_sdk_and_cli_parity_for_sheet_styles_and_v11_cell_styles(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "api_styles.dhwb"
            with LocalService() as client, client.open(path, create=True) as book:
                self.assertEqual(book.sheet_styles()["styles"], [])
                res = book.set_sheet_styles(
                    "column",
                    [[2, 4]],
                    {"format": "fixed2", "valign": "top", "background": "#eef5ff"},
                )
                self.assertEqual(res["outcome"], "committed")
                self.assertEqual(res["column_ranges_count"], 1)
                self.assertEqual(res["styles_count"], 1)

                # Edit B2 with v11 style (double underline, gradient fill overrides col background).
                grad = {
                    "type": "gradient",
                    "gradient_type": "linear",
                    "degree": 90,
                    "stops": [{"position": 0.0, "color": "#112233"}, {"position": 1.0, "color": "#ffffff"}],
                }
                book.apply("edit", cells=[{
                    "row": 2, "col": 2, "source": "42",
                    "style": {
                        "underline": "double",
                        "font_size": 10.5,
                        "border_diagonal_down": "medium_dash_dot",
                        "border_diagonal_down_color": "#cc0000",
                        "fill": grad,
                    },
                }])
                view = book.read("Sheet1", 1, 1, 4, 5)
                self.assertIn("sheet_styles", view)
                self.assertEqual(len(view["cells"]), 1)
                c = view["cells"][0]
                self.assertEqual(c["display"], "42.00")
                self.assertEqual(c["effective_style"]["valign"], "top")
                self.assertEqual(c["effective_style"]["fill"]["gradient_type"], "linear")
                self.assertNotIn("background", c["effective_style"])

                # Stale expected_state on /sheet-styles returns 409 STALE_STATE.
                with self.assertRaises(APIError) as err:
                    client.request(book.base + "/sheet-styles", {"sheet": "Sheet1", "expected_state": "stale"})
                self.assertEqual(err.exception.status, 409)
                self.assertEqual(err.exception.body["code"], "STALE_STATE")

                # Unknown fields are rejected on /sheet-styles and sheet_styles_set (additionalProperties: false).
                with self.assertRaises(APIError) as err:
                    client.request(book.base + "/sheet-styles", {"sheet": "Sheet1", "bogus": 1})
                self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")
                with self.assertRaises(APIError) as err:
                    book.apply("sheet_styles_set", sheet="Sheet1", axis="row", ranges=[[1, 1]], style={"bold": True}, replace=True)
                self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

                # Undo / Redo works through SDK.
                book.apply("undo")
                self.assertEqual(book.read("Sheet1", 1, 1, 4, 5)["cells"], [])
                book.apply("redo")
                self.assertEqual(len(book.read("Sheet1", 1, 1, 4, 5)["cells"]), 1)

            # Managed CLI parity: set-sheet-styles with column letters and sheet-styles read.
            def run_cli(argv, stdin_text=""):
                out = io.StringIO()
                err_out = io.StringIO()
                with patch("sys.argv", ["datahorizon", *argv]), patch("sys.stdout", out), patch("sys.stderr", err_out), patch("sys.stdin", io.StringIO(stdin_text)):
                    try:
                        code = cli.main() or 0
                    except SystemExit as exc:
                        code = exc.code if isinstance(exc.code, int) else 0
                raw = out.getvalue()
                return code, (json.loads(raw) if raw.strip() else {})

            code, set_res = run_cli([
                str(path), "set-sheet-styles", "column", "E:F",
                "--style-json", json.dumps({"align": "center_across", "strike": True}),
            ])
            self.assertEqual(code, 0)
            self.assertEqual(set_res["column_ranges_count"], 2)

            # Non-ASCII column tokens must be rejected, not mapped to bogus indices.
            bad_code, _ = run_cli([str(path), "set-sheet-styles", "column", "α", "--style-json", '{"bold":true}'])
            self.assertNotEqual(bad_code, 0)

            code, read_res = run_cli([str(path), "sheet-styles"])
            self.assertEqual(code, 0)
            self.assertEqual([(r[0], r[1]) for r in read_res["column_ranges"]], [(2, 4), (5, 6)])

            # Clear E:F via --replace with empty JSON on stdin.
            code, clear_res = run_cli([str(path), "set-sheet-styles", "column", "E:F", "--replace"], "{}")
            self.assertEqual(code, 0)
            self.assertEqual(clear_res["column_ranges_count"], 1)


if __name__ == "__main__":
    unittest.main()
