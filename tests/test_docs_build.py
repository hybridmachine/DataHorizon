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

            # Verify live CLI subcommand extraction matches cli.py and accurate flag descriptions
            _, cli_cmds = build_docs.extract_cli_spec()
            self.assertGreaterEqual(len(cli_cmds), 30)
            cli_html = (out_dir / "reference" / "cli-reference.html").read_text(encoding="utf-8")
            for cmd in ("create", "apply", "charts", "query", "import-spreadsheet", "direct-sql"):
                self.assertIn(f'id="cli-{cmd}"', cli_html)
            self.assertNotIn("<code>--readonly</code></td><td>Positional workbook file path", cli_html)
            self.assertIn("datahorizon.cli WORKBOOK macro module name --fingerprint", cli_html)

            # Verify live OpenAPI routes rendered
            spec = openapi()
            api_html = (out_dir / "reference" / "rest-api-reference.html").read_text(encoding="utf-8")
            self.assertIn("/v1/functions", api_html)
            self.assertIn("/v1/workbooks/{workbook}/operations", api_html)
            self.assertGreaterEqual(len(spec["paths"]), 80)

            # Verify no corrupted &#x27; shell comment spans in any generated HTML page
            for html_file in out_dir.rglob("*.html"):
                body = html_file.read_text(encoding="utf-8")
                self.assertNotIn('&<span class="tok-com">#x27;', body, f"Corrupted entity in {html_file}")
                self.assertNotIn("<h1 class=\"sr-only\"", body, f"Duplicate h1 in {html_file}")

            # Verify single-character bold **×** renders cleanly on formulas page
            formulas_html = (out_dir / "guide" / "spreadsheets" / "formulas-and-calculation.html").read_text(encoding="utf-8")
            self.assertIn("Click <strong>×</strong>", formulas_html)
            self.assertIn("<strong>Show on function edit</strong>", formulas_html)
            self.assertNotIn("×**", formulas_html)

            # Verify <title> HTML-escapes ampersands
            charts_html = (out_dir / "guide" / "spreadsheets" / "charts.html").read_text(encoding="utf-8")
            self.assertIn("<title>Charts &amp; Visualizations", charts_html)

            # Verify dual search index (JSON + file://-friendly JS) and .nojekyll
            search_json = json.loads((out_dir / "assets" / "search-index.json").read_text(encoding="utf-8"))
            search_js = (out_dir / "assets" / "search-index.js").read_text(encoding="utf-8")
            self.assertGreater(len(search_json), 550)
            self.assertTrue(search_js.startswith("window.DH_SEARCH_INDEX="))
            self.assertTrue((out_dir / ".nojekyll").exists())

            # Verify offline-ready assets exist
            self.assertTrue((out_dir / "assets" / "css" / "docs.css").exists())
            self.assertTrue((out_dir / "assets" / "js" / "docs.js").exists())
            self.assertTrue((out_dir / "assets" / "img" / "datahorizon-32.png").exists())

    def test_highlight_code_preserves_quotes_and_special_chars(self) -> None:
        sh_out = build_docs.highlight_code("printf '{\"a\":\"<1>\"}' # note", "sh")
        self.assertNotIn("&<span", sh_out)
        self.assertIn('<span class="tok-str">&#x27;{&quot;a&quot;:&quot;&lt;1&gt;&quot;}&#x27;</span>', sh_out)
        self.assertIn('<span class="tok-com"># note</span>', sh_out)

        py_out = build_docs.highlight_code("err = '#REF!' # error literal", "python")
        self.assertIn('<span class="tok-str">&#x27;#REF!&#x27;</span>', py_out)
        self.assertIn('<span class="tok-com"># error literal</span>', py_out)

    def test_markdown_nested_lists_ol_start_and_disallowed_schemes(self) -> None:
        r = build_docs.MarkdownRenderer("./", build_docs.DOCS_USER_DIR / "assets" / "svg", build_docs.DOCS_USER_DIR / "assets")
        md = "1. First\n   - Sub A\n   - Sub B\n2. Second\n\n```sh\necho hi\n```\n\n3. Third\n"
        out = r.render(md)
        self.assertIn("<ul><li>Sub A</li><li>Sub B</li></ul>", out)
        self.assertIn('<ol start="3"><li>Third</li></ol>', out)

        with self.assertRaises(ValueError):
            r.render("[bad](javascript:alert(1))")

    def test_validate_site_catches_cross_page_broken_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.html").write_text('<!DOCTYPE html><a href="b.html#does-not-exist">bad</a>', encoding="utf-8")
            (root / "b.html").write_text('<!DOCTYPE html><h1 id="real">B</h1>', encoding="utf-8")
            errs = build_docs.validate_site(root)
            self.assertTrue(any("broken anchor b.html#does-not-exist" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
