# SPDX-License-Identifier: GPL-3.0-only
"""Verification tests for DataHorizon's static HTML user documentation."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
SERVICE_DIR = REPO_ROOT / "service"

for p in (str(TOOLS_DIR), str(SERVICE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dev_docs  # noqa: E402
import build_docs  # noqa: E402
from datahorizon.functions import function_catalog  # noqa: E402
from datahorizon.service import CAPABILITIES, openapi  # noqa: E402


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

            # Verify live CLI subcommand extraction matches cli.py, groups, and documented counts
            _, cli_cmds = build_docs.extract_cli_spec()
            self.assertGreaterEqual(len(cli_cmds), 48)
            cli_html = (out_dir / "reference" / "cli-reference.html").read_text(encoding="utf-8")
            for cmd in ("create", "apply", "charts", "query", "import-spreadsheet", "direct-sql",
                        "format-preview", "sheet-tables", "sheet-table-save", "auto-filter-set", "calculation"):
                self.assertIn(f'id="cli-{cmd}"', cli_html)
            self.assertEqual(build_docs._cli_group("format-preview"), "Geometry & Styles")
            self.assertEqual(build_docs._cli_group("sheet-table-save"), "Sheet Tables & AutoFilter")
            self.assertEqual(build_docs._cli_group("auto-filter-set"), "Sheet Tables & AutoFilter")
            self.assertEqual(build_docs._cli_group("calculation"), "Workbooks & Cells")
            self.assertIn("--no-header-row", cli_html)
            self.assertNotIn("(default: [])", cli_html)
            self.assertNotIn("<code>--readonly</code></td><td>Positional workbook file path", cli_html)
            self.assertIn("datahorizon.cli WORKBOOK macro module name --fingerprint", cli_html)
            # Every CLI subcommand should belong to its intended group (only real job/receipt commands in Jobs & Recovery)
            jobs_cmds = {c["name"] for c in cli_cmds if build_docs._cli_group(c["name"]) == "Jobs & Recovery"}
            self.assertEqual(jobs_cmds, {"outcome", "operation-status", "cancel-operation", "job"})

            # Verify documented CLI count and format version stay in sync with live code
            index_html = (out_dir / "index.html").read_text(encoding="utf-8")
            cli_guide_html = (out_dir / "guide" / "interop" / "cli-guide.html").read_text(encoding="utf-8")
            compat_html = (out_dir / "reference" / "compatibility-and-limits.html").read_text(encoding="utf-8")
            self.assertIn(f"All {len(cli_cmds)} subcommands", index_html)
            self.assertIn(f"<strong>{len(cli_cmds)} subcommands</strong>", cli_guide_html)
            self.assertIn(f"v{CAPABILITIES['format_version']}", compat_html)

            # Verify live OpenAPI routes rendered and categorized cleanly
            spec = openapi()
            api_html = (out_dir / "reference" / "rest-api-reference.html").read_text(encoding="utf-8")
            self.assertIn("/v1/functions", api_html)
            self.assertIn("/v1/workbooks/{workbook}/operations", api_html)
            self.assertIn("/v1/format/preview", api_html)
            self.assertIn("/v1/workbooks/{workbook}/sheet-tables", api_html)
            self.assertEqual(build_docs._api_domain("/v1/format/preview"), "Cells & Operations")
            self.assertEqual(build_docs._api_domain("/v1/workbooks/{workbook}/sheet-tables"), "Cells & Operations")
            self.assertGreaterEqual(len(spec["paths"]), 90)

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

    def test_bundling_dev_docs_links_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_dev = tmp_path / "doxygen-html"
            fake_dev.mkdir()
            # Mirror Doxygen's search-widget javascript: href to verify validate_site skips internal Doxygen HTML
            (fake_dev / "index.html").write_text(
                '<!DOCTYPE html><html><body>'
                '<a id="MSearchClose" href="javascript:searchBox.CloseResultsWindow()">x</a>'
                '<h1>DataHorizon Developer API</h1></body></html>',
                encoding="utf-8",
            )
            out_dir = tmp_path / "site"
            result = build_docs.build_site(out_dir, validate=True, dev_docs_dir=fake_dev)
            self.assertEqual(result["errors"], [], f"Validation errors with dev docs: {result['errors']}")
            self.assertTrue(result["has_dev_docs"])
            self.assertTrue((out_dir / "dev" / "index.html").is_file())

            index_html = (out_dir / "index.html").read_text(encoding="utf-8")
            nested_html = (out_dir / "reference" / "cli-reference.html").read_text(encoding="utf-8")
            self.assertIn('href="./dev/index.html"', index_html)
            self.assertIn("Developer API Reference", index_html)
            self.assertIn('<div class="card-grid two-col">', index_html)
            self.assertIn('href="../dev/index.html"', nested_html)

    def test_dev_docs_dir_validation_and_overlap_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            empty_dev = tmp_path / "empty-dev"
            empty_dev.mkdir()
            with self.assertRaises(FileNotFoundError):
                build_docs.build_site(tmp_path / "out", validate=True, dev_docs_dir=empty_dev)

            # Nested dev_docs_dir inside out_dir must fail before rmtree deletes dev_docs_dir
            parent_out = tmp_path / "build"
            nested_dev = parent_out / "dev-docs" / "html"
            nested_dev.mkdir(parents=True)
            sentinel = nested_dev / "index.html"
            sentinel.write_text("<!DOCTYPE html><h1>Dev</h1>", encoding="utf-8")
            with self.assertRaises(ValueError):
                build_docs.build_site(parent_out, validate=True, dev_docs_dir=nested_dev)
            self.assertTrue(sentinel.is_file(), "Overlapping dev_docs_dir must not be deleted")

            # out_dir inside dev_docs_dir must also fail
            with self.assertRaises(ValueError):
                build_docs.build_site(nested_dev / "subout", validate=True, dev_docs_dir=nested_dev)

    def test_render_doxyfile_substitutes_all_cmake_variables(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rendered = build_dev_docs.render_doxyfile(tmp_path, dot_executable=None)
            for placeholder in (
                "@PROJECT_VERSION@",
                "@CMAKE_CURRENT_SOURCE_DIR@",
                "@CMAKE_CURRENT_BINARY_DIR@",
                "@DATAHORIZON_HAVE_DOT@",
                "@DATAHORIZON_DOT_PATH@",
            ):
                self.assertNotIn(placeholder, rendered)
            self.assertIn(f'PROJECT_NUMBER         = "{build_dev_docs.read_project_version()}"', rendered)
            self.assertIn("HAVE_DOT               = NO", rendered)
            self.assertNotIn("HTML_TIMESTAMP", rendered)
            self.assertNotIn("DOT_MULTI_TARGETS", rendered)

            fake_dot = tmp_path / "graphviz" / "bin" / "dot"
            rendered_dot = build_dev_docs.render_doxyfile(tmp_path, dot_executable=str(fake_dot))
            self.assertIn("HAVE_DOT               = YES", rendered_dot)
            self.assertIn(f'DOT_PATH               = "{fake_dot.resolve().parent.as_posix()}"', rendered_dot)

    def test_build_dev_docs_strict_fails_on_stderr_or_log_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dev-html"

            def fake_run(cmd, **_kwargs):
                doxy_dir = Path(cmd[1]).parent
                html_dir = doxy_dir / "dev-docs" / "html"
                html_dir.mkdir(parents=True, exist_ok=True)
                (html_dir / "index.html").write_text("<!DOCTYPE html><h1>API</h1>", encoding="utf-8")
                return mock.Mock(returncode=0, stdout="", stderr="warning: Tag 'FOO' has become obsolete.\n")

            with mock.patch.object(build_dev_docs.subprocess, "run", side_effect=fake_run):
                with self.assertRaises(RuntimeError) as ctx:
                    build_dev_docs.build_dev_docs(out_dir, doxygen_executable="doxygen", strict=True)
                self.assertIn("warning", str(ctx.exception).lower())

    @unittest.skipUnless(
        os.environ.get("DATAHORIZON_RUN_DOXYGEN_TESTS") == "1" and shutil.which("doxygen"),
        "set DATAHORIZON_RUN_DOXYGEN_TESTS=1 with doxygen on PATH to run full Doxygen build test",
    )
    def test_doxygen_builds_cleanly_with_zero_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "dev-html"
            res = build_dev_docs.build_dev_docs(out_dir, strict=True)
            self.assertEqual(res["warnings"], [])
            self.assertGreater(res["html_files"], 100)
            self.assertTrue((out_dir / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
