# SPDX-License-Identifier: GPL-3.0-only
"""Verification tests for DataHorizon's static HTML user documentation."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
SERVICE_DIR = REPO_ROOT / "service"

for p in (str(TOOLS_DIR), str(SERVICE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_docs  # noqa: E402
from datahorizon.functions import function_catalog  # noqa: E402
from datahorizon.service import openapi  # noqa: E402


class DocsBuildTests(unittest.TestCase):
    def test_full_site_builds_cleanly_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "site"
            result = build_docs.build_site(out_dir, validate=True)
            self.assertEqual(result["errors"], [], f"Site validation errors: {result['errors']}")
            self.assertGreaterEqual(result["pages_built"], 27)

            # Verify live 495-function parity catalog sync
            live_funcs = function_catalog()["functions"]
            self.assertEqual(result["functions_indexed"], len(live_funcs))
            fn_html = (out_dir / "reference" / "functions.html").read_text(encoding="utf-8")
            for sample in ("SUM", "XLOOKUP", "LAMBDA", "LET", "STDEV.S", "FILTER", "GROUPBY"):
                self.assertIn(f'id="fn-{build_docs.slugify(sample)}"', fn_html)

            # Verify live CLI subcommand extraction matches cli.py
            _, cli_cmds = build_docs.extract_cli_spec()
            self.assertGreaterEqual(len(cli_cmds), 30)
            cli_html = (out_dir / "reference" / "cli-reference.html").read_text(encoding="utf-8")
            for cmd in ("create", "apply", "charts", "query", "import-spreadsheet", "direct-sql"):
                self.assertIn(f'id="cli-{cmd}"', cli_html)

            # Verify live OpenAPI routes rendered
            spec = openapi()
            api_html = (out_dir / "reference" / "rest-api-reference.html").read_text(encoding="utf-8")
            self.assertIn("/v1/functions", api_html)
            self.assertIn("/v1/workbooks/{workbook}/operations", api_html)
            self.assertGreaterEqual(len(spec["paths"]), 80)

            # Verify dual search index (JSON + file://-friendly JS)
            search_json = json.loads((out_dir / "assets" / "search-index.json").read_text(encoding="utf-8"))
            search_js = (out_dir / "assets" / "search-index.js").read_text(encoding="utf-8")
            self.assertGreater(len(search_json), 550)
            self.assertTrue(search_js.startswith("window.DH_SEARCH_INDEX="))

            # Verify offline-ready assets exist
            self.assertTrue((out_dir / "assets" / "css" / "docs.css").exists())
            self.assertTrue((out_dir / "assets" / "js" / "docs.js").exists())
            self.assertTrue((out_dir / "assets" / "img" / "datahorizon-32.png").exists())


if __name__ == "__main__":
    unittest.main()
