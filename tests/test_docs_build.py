# SPDX-License-Identifier: GPL-3.0-only
"""Verification tests for DataHorizon's static HTML user documentation."""

from __future__ import annotations

import inspect
import json
import os
import re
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
from datahorizon import client as sdk_client  # noqa: E402
from datahorizon.calculation_freshness import CALCULATION_VERSION  # noqa: E402
from datahorizon.formulas import registry as formula_registry  # noqa: E402
from datahorizon.functions import function_catalog  # noqa: E402
from datahorizon.service import CAPABILITIES, openapi  # noqa: E402

CONTENT_DIR = build_docs.DOCS_USER_DIR / "content"

# Microsoft's "Excel functions (by category)" page, reconciled to 532 unique functions
# (docs/design/evidence/excel-function-parity-audit.txt).
MICROSOFT_CATEGORY_TOTALS = {
    "Compatibility": 41, "Cube": 7, "Database": 12, "Date and time": 25, "Dot functions": 9,
    "Engineering": 54, "Financial": 55, "Information": 22, "Logical": 19, "Lookup and reference": 42,
    "Math and trigonometry": 81, "Statistical": 110, "Text": 49, "User defined (add-in)": 3, "Web": 3,
}


def _renderer() -> build_docs.MarkdownRenderer:
    return build_docs.MarkdownRenderer("./", build_docs.DOCS_USER_DIR / "assets" / "svg", build_docs.DOCS_USER_DIR / "assets")


class DocsBuildTests(unittest.TestCase):
    def test_full_site_builds_cleanly_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "site"
            result = build_docs.build_site(out_dir, validate=True)
            self.assertEqual(result["errors"], [], f"Site validation errors: {result['errors']}")
            site_cfg = json.loads((build_docs.DOCS_USER_DIR / "site.json").read_text(encoding="utf-8"))
            page_count = sum(len(sec["pages"]) for sec in site_cfg["sections"])
            self.assertEqual(result["pages_built"], page_count + 1)
            self.assertGreaterEqual(result["pages_built"], 34)
            for slug in ("guide/spreadsheets/accessibility", "guide/interop/files-saving-and-sharing",
                         "guide/interop/troubleshooting", "reference/python-api",
                         "reference/python-sdk-reference", "reference/error-codes"):
                self.assertTrue((out_dir / f"{slug}.html").is_file(), slug)

            # Live function catalog sync
            live_funcs = function_catalog()["functions"]
            self.assertEqual(result["functions_indexed"], len(live_funcs))
            fn_html = (out_dir / "reference" / "functions.html").read_text(encoding="utf-8")
            for sample in ("SUM", "XLOOKUP", "LAMBDA", "LET", "STDEV.S", "FILTER", "GROUPBY"):
                self.assertIn(f'id="fn-{build_docs.slugify(sample)}"', fn_html)
            self.assertIn('id="category-parity"', fn_html)
            self.assertIn(f"Unimplemented Excel Functions ({build_docs.unmatched_function_count()})", fn_html)

            # Live CLI subcommand extraction, groups, and examples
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
            self.assertEqual(cli_html.count('class="cli-example-label"'), len(cli_cmds))
            self.assertIn('<span class="tok-var">$env:PYTHONPATH</span>', cli_html)
            jobs_cmds = {c["name"] for c in cli_cmds if build_docs._cli_group(c["name"]) == "Jobs & Recovery"}
            self.assertEqual(jobs_cmds, {"outcome", "operation-status", "cancel-operation", "job"})

            # Documented counts and versions come from live code through tokens
            index_html = (out_dir / "index.html").read_text(encoding="utf-8")
            compat_html = (out_dir / "reference" / "compatibility-and-limits.html").read_text(encoding="utf-8")
            self.assertIn(f"Subcommands ({len(cli_cmds)})", cli_html)
            self.assertIn(f"v{CAPABILITIES['format_version']}", compat_html)
            self.assertIn(f"Formula Functions ({len(live_funcs)})", index_html)

            # Live OpenAPI routes, schemas, and the operations action catalog
            spec = openapi()
            api_html = (out_dir / "reference" / "rest-api-reference.html").read_text(encoding="utf-8")
            self.assertIn("/v1/functions", api_html)
            self.assertIn("/v1/workbooks/{workbook}/operations", api_html)
            self.assertIn("/v1/format/preview", api_html)
            self.assertIn("/v1/workbooks/{workbook}/sheet-tables", api_html)
            self.assertIn('id="operations-catalog"', api_html)
            self.assertIn('id="api-error-envelope"', api_html)
            self.assertEqual(build_docs._api_domain("/v1/format/preview"), "Cells & Operations")
            self.assertEqual(build_docs._api_domain("/v1/workbooks/{workbook}/sheet-tables"), "Cells & Operations")
            self.assertGreaterEqual(len(spec["paths"]), 90)

            # Python SDK reference
            sdk_html = (out_dir / "reference" / "python-sdk-reference.html").read_text(encoding="utf-8")
            self.assertIn('id="sdk-workbookclient-read-table"', sdk_html)
            self.assertIn('id="sdk-unknownoutcome"', sdk_html)

            # Every generated page: no unresolved tokens, no rendered directives, no corrupted entities,
            # one h1, and a build stamp in the footer
            for html_file in out_dir.rglob("*.html"):
                body = html_file.read_text(encoding="utf-8")
                rel = html_file.relative_to(out_dir)
                self.assertEqual(build_docs.find_unresolved_tokens(body), [], f"Unresolved tokens in {rel}")
                self.assertNotIn("&lt;!--", body, f"HTML comment directive rendered as text in {rel}")
                self.assertNotIn("doc-test:", body, f"doc-test directive leaked into {rel}")
                self.assertNotIn('&<span class="tok-com">#x27;', body, f"Corrupted entity in {rel}")
                self.assertNotIn("<h1 class=\"sr-only\"", body, f"Duplicate h1 in {rel}")
                self.assertNotIn("\x00", body, f"NUL character in {rel}")
                self.assertIn('class="build-stamp"', body, f"Missing footer build stamp in {rel}")

            # Prev/next pager still renders on guide pages
            tour_html = (out_dir / "quick-start" / "tour-of-the-interface.html").read_text(encoding="utf-8")
            self.assertIn('<nav class="page-pager"', tour_html)
            self.assertIn('class="pager-card prev"', tour_html)
            self.assertIn('class="pager-card next"', tour_html)

            # <title> HTML-escapes ampersands
            charts_html = (out_dir / "guide" / "spreadsheets" / "charts.html").read_text(encoding="utf-8")
            self.assertIn("<title>Charts &amp; Visualizations", charts_html)

            # Dual search index (JSON + file://-friendly JS) and .nojekyll
            search_json = json.loads((out_dir / "assets" / "search-index.json").read_text(encoding="utf-8"))
            search_js = (out_dir / "assets" / "search-index.js").read_text(encoding="utf-8")
            self.assertGreater(len(search_json), 700)
            self.assertTrue(any(i["kind"] == "sdk" for i in search_json))
            self.assertTrue(any(i["url"].startswith("reference/rest-api-reference.html#op-") for i in search_json))
            self.assertEqual(build_docs.find_unresolved_tokens(json.dumps(search_json, ensure_ascii=False)), [])
            self.assertTrue(search_js.startswith("window.DH_SEARCH_INDEX="))
            self.assertTrue((out_dir / ".nojekyll").exists())

            # Offline-ready assets
            self.assertTrue((out_dir / "assets" / "css" / "docs.css").exists())
            self.assertTrue((out_dir / "assets" / "js" / "docs.js").exists())
            self.assertTrue((out_dir / "assets" / "img" / "datahorizon-32.png").exists())

    def test_site_json_pages_have_sources(self) -> None:
        site_cfg = json.loads((build_docs.DOCS_USER_DIR / "site.json").read_text(encoding="utf-8"))
        missing = [
            p["slug"] for sec in site_cfg["sections"] for p in sec["pages"]
            if not p.get("generated") and not (CONTENT_DIR / f"{p['slug']}.md").is_file()
        ]
        self.assertEqual(missing, [], "site.json pages without docs/user/content/<slug>.md")
        kinds = {p.get("generated") for sec in site_cfg["sections"] for p in sec["pages"]} - {None}
        self.assertEqual(kinds, {"functions", "cli", "openapi", "sdk"})
        interop = next(sec for sec in site_cfg["sections"] if sec["id"] == "interop")
        self.assertEqual(interop["pages"][0]["slug"], "guide/interop/files-saving-and-sharing")
        self.assertEqual(interop["pages"][-1]["slug"], "guide/interop/troubleshooting")

    def test_highlight_code_preserves_quotes_and_special_chars(self) -> None:
        sh_out = build_docs.highlight_code("printf '{\"a\":\"<1>\"}' # note", "sh")
        self.assertNotIn("&<span", sh_out)
        self.assertIn('<span class="tok-str">&#x27;{&quot;a&quot;:&quot;&lt;1&gt;&quot;}&#x27;</span>', sh_out)
        self.assertIn('<span class="tok-com"># note</span>', sh_out)

        py_out = build_docs.highlight_code("err = '#REF!' # error literal", "python")
        self.assertIn('<span class="tok-str">&#x27;#REF!&#x27;</span>', py_out)
        self.assertIn('<span class="tok-com"># error literal</span>', py_out)

    def test_highlight_powershell(self) -> None:
        code = (
            '$env:PYTHONPATH = "service"  # module path\n'
            "$body = '{\"sql\":\"SELECT 1\"}'\n"
            "Invoke-RestMethod -Uri \"http://127.0.0.1:$port/v1/capabilities\" | ConvertTo-Json\n"
            "py -3 -m datahorizon.cli demo.dhwb info\n"
            "<# block\ncomment #>"
        )
        out = build_docs.highlight_code(code, "powershell")
        self.assertIn('<span class="tok-var">$env:PYTHONPATH</span>', out)
        self.assertIn('<span class="tok-var">$body</span>', out)
        self.assertIn('<span class="tok-com"># module path</span>', out)
        self.assertIn('<span class="tok-fn">Invoke-RestMethod</span>', out)
        self.assertIn('<span class="tok-fn">ConvertTo-Json</span>', out)
        self.assertIn('<span class="tok-kw">py</span>', out)
        self.assertIn('<span class="tok-str">&#x27;{&quot;sql&quot;:&quot;SELECT 1&quot;}&#x27;</span>', out)
        self.assertIn('<span class="tok-com">&lt;# block\ncomment #&gt;</span>', out)
        self.assertNotIn('<span class="tok-fn">datahorizon', out)

    def test_markdown_nested_lists_ol_start_and_disallowed_schemes(self) -> None:
        r = _renderer()
        md = "1. First\n   - Sub A\n   - Sub B\n2. Second\n\n```sh\necho hi\n```\n\n3. Third\n"
        out = r.render(md)
        self.assertIn("<ul><li>Sub A</li><li>Sub B</li></ul>", out)
        self.assertIn('<ol start="3"><li>Third</li></ol>', out)

        with self.assertRaises(ValueError):
            r.render("[bad](javascript:alert(1))")

    def test_markdown_single_char_bold_and_inline_markup(self) -> None:
        out = _renderer().render("Click **×** to dismiss, then **Show on function edit**.")
        self.assertIn("Click <strong>×</strong>", out)
        self.assertIn("<strong>Show on function edit</strong>", out)
        self.assertNotIn("×**", out)

    def test_markdown_drops_comment_directives_but_keeps_raw_html(self) -> None:
        md = (
            "Intro paragraph\n"
            "<!-- doc-test: group=demo -->\n"
            "```sh\necho one\n```\n\n"
            "- item one\n"
            "<!-- doc-test: group=demo expect=2 -->\n\n"
            ":::tabs[sync=shell]\n"
            "=== macOS / Linux (bash)\n"
            "<!-- doc-test: group=demo -->\n"
            "```sh\necho two\n```\n"
            "=== Windows (PowerShell)\n"
            "<!-- doc-test: group=demo -->\n"
            "```powershell\nWrite-Output two\n```\n"
            ":::\n\n"
            "<!-- raw-html -->\n"
            "<div class=\"keep\"><!-- inner comment kept --></div>\n"
            "<!-- /raw-html -->\n"
        )
        out = _renderer().render(md)
        self.assertNotIn("doc-test", out)
        self.assertNotIn("&lt;!--", out)
        self.assertIn("<p>Intro paragraph</p>", out)
        self.assertIn("<li>item one</li>", out)
        self.assertIn('<div class="keep"><!-- inner comment kept --></div>', out)
        self.assertEqual(out.count('class="code-block"'), 3)
        self.assertIn('data-tab="Windows (PowerShell)"', out)
        self.assertTrue(build_docs.is_comment_line("<!-- doc-test: group=x expect=2 -->"))
        self.assertFalse(build_docs.is_comment_line("<!-- raw-html -->"))
        self.assertFalse(build_docs.is_comment_line("<!-- a --> text <!-- b -->"))

    def test_tokens_expand_from_live_code_and_reject_unknown_names(self) -> None:
        catalog = function_catalog()
        spec = openapi()
        tokens = build_docs.doc_tokens(catalog, spec)
        _, cli_cmds = build_docs.extract_cli_spec()
        n_funcs = len(catalog["functions"])
        n_unmatched = build_docs.unmatched_function_count()
        n_ops = sum(1 for methods in spec["paths"].values() for m in methods if m in ("get", "post", "put", "patch", "delete"))
        self.assertEqual(tokens["count:functions"], f"{n_funcs:,}")
        self.assertEqual(tokens["count:unmatched_functions"], str(n_unmatched))
        self.assertEqual(tokens["count:excel_catalog"], f"{n_funcs + n_unmatched:,}")
        self.assertEqual(tokens["pct:excel_parity"], f"{100.0 * n_funcs / (n_funcs + n_unmatched):.1f}%")
        self.assertEqual(tokens["count:excel_categories"], "15")
        self.assertEqual(tokens["count:cli_commands"], str(len(cli_cmds)))
        self.assertEqual(tokens["count:api_endpoints"], str(n_ops))
        self.assertEqual(tokens["format_version"], str(CAPABILITIES["format_version"]))
        self.assertEqual(tokens["new_file_format_version"], str(CAPABILITIES["new_file_format_version"]))
        self.assertEqual(tokens["calculation_version"], str(CALCULATION_VERSION))
        full = sum(1 for r in build_docs.excel_category_stats(catalog) if r["full_parity"])
        self.assertEqual(tokens["count:full_parity_categories"], str(full))

        text = "{{count:functions}} functions, v{{format_version}}, {{svg:diagram|Caption}}"
        expanded = build_docs.expand_tokens(text, tokens)
        self.assertEqual(expanded, f"{n_funcs:,} functions, v{CAPABILITIES['format_version']}, {{{{svg:diagram|Caption}}}}")
        with self.assertRaisesRegex(ValueError, "unknown documentation token"):
            build_docs.expand_tokens("{{count:functons}}", tokens, "test.md")
        self.assertEqual(build_docs.find_unresolved_tokens("a {{count:x}} b {{pct:y}} {{svg:ok}}"), ["{{count:x}}", "{{pct:y}}"])

    def test_validate_site_reports_unresolved_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.html").write_text("<!DOCTYPE html><p>{{count:functions}} functions</p>", encoding="utf-8")
            errs = build_docs.validate_site(root)
            self.assertTrue(any("unresolved documentation token {{count:functions}}" in e for e in errs), errs)

    def test_no_stale_hard_coded_counts_where_tokens_are_required(self) -> None:
        tokens = build_docs.doc_tokens()
        site_text = (build_docs.DOCS_USER_DIR / "site.json").read_text(encoding="utf-8")
        template = (build_docs.DOCS_USER_DIR / "templates" / "page.html").read_text(encoding="utf-8")
        for literal in (tokens["count:functions"], tokens["pct:excel_parity"], tokens["count:excel_catalog"]):
            self.assertNotIn(literal, site_text, f"site.json hard-codes {literal}; use a token")
            self.assertNotIn(literal, template, f"page.html hard-codes {literal}; use a token")
        src = (TOOLS_DIR / "build_docs.py").read_text(encoding="utf-8")
        for stale in ("93.0%", "532-function", "8 of 15", "Functions (37)", "(495"):
            self.assertNotIn(stale, src, f"build_docs.py hard-codes {stale!r}")

    def test_volatile_functions_come_from_live_registry(self) -> None:
        self.assertIs(build_docs.VOLATILE_FUNCTIONS, formula_registry.VOLATILE_FUNCTIONS)
        self.assertIn("TODAY", build_docs.VOLATILE_FUNCTIONS)

    def test_every_engine_category_maps_to_an_excel_category(self) -> None:
        catalog = function_catalog()
        unmapped = sorted({
            f.get("category") or "" for f in catalog["functions"]
            if f["name"] not in build_docs.EXCEL_CATEGORY_OVERRIDES
            and (f.get("category") or "") not in build_docs.ENGINE_TO_EXCEL_CATEGORY
        })
        self.assertEqual(unmapped, [], "Add these engine categories to ENGINE_TO_EXCEL_CATEGORY")
        self.assertEqual(set(build_docs.ENGINE_TO_EXCEL_CATEGORY.values()) - set(build_docs.EXCEL_CATEGORIES), set())
        self.assertEqual(len(build_docs.EXCEL_CATEGORIES), 15)

        unmatched = [fn for _, fns, _ in build_docs.UNMATCHED_EXCEL_GROUPS for fn in fns]
        self.assertEqual(sorted(unmatched), sorted(build_docs.UNMATCHED_EXCEL_CATEGORY))
        implemented = {f["name"] for f in catalog["functions"]}
        self.assertEqual(implemented & set(unmatched), set(), "Implemented functions still listed as unimplemented")

        rows = build_docs.excel_category_stats(catalog)
        self.assertEqual({r["category"]: r["total"] for r in rows}, MICROSOFT_CATEGORY_TOTALS)
        self.assertEqual(sum(r["total"] for r in rows), 532)
        with self.assertRaises(ValueError):
            build_docs.excel_category("NEWFN", "Brand-new engine group")

    def test_compatibility_matrix_accounts_for_each_catalog_gap_once(self) -> None:
        matrix = (REPO_ROOT / "docs/design/compatibility-matrix.md").read_text(encoding="utf-8")
        section = matrix.split("## All ", 1)[1].split("\n## ", 1)[0]
        listed = []
        for count, row in re.findall(r"^\| [^|]+ \| (\d+) \| (.*) \|$", section, re.MULTILINE):
            functions = re.findall(r"`([^`]+)`", row)
            self.assertEqual(int(count), len(functions), row)
            listed.extend(functions)
        self.assertCountEqual(listed, build_docs.UNMATCHED_EXCEL_CATEGORY.keys())
        self.assertTrue(section.startswith(f"{len(listed)} missing functions"))

    def test_functions_page_filters_use_excel_categories(self) -> None:
        body, _ = build_docs.generate_functions_page(function_catalog(), [])
        pills = set(re.findall(r'data-filter-cat="([^"]+)"', body)) - {"all"}
        cards = set(re.findall(r'class="fn-card"[^>]*data-cat="([^"]+)"', body))
        allowed = {c.lower() for c in build_docs.EXCEL_CATEGORIES}
        self.assertTrue(pills <= allowed, pills - allowed)
        self.assertEqual(cards, pills)

    def test_cli_subcommands_and_arguments_have_help(self) -> None:
        global_opts, commands = build_docs.extract_cli_spec()
        missing = [f"subcommand {c['name']}" for c in commands if not str(c["help"]).strip()]
        missing += [
            f"{c['name']} {'/'.join(a['names'])}" for c in commands for a in c["args"] if not str(a["help"]).strip()
        ]
        missing += [f"global {'/'.join(o['names'])}" for o in global_opts if not str(o["help"]).strip()]
        self.assertEqual(missing, [], f"{len(missing)} CLI subcommands/arguments without help= in service/datahorizon/cli.py")

    def test_cli_examples_cover_every_subcommand(self) -> None:
        _, commands = build_docs.extract_cli_spec()
        names = {c["name"] for c in commands}
        self.assertEqual(set(build_docs.CLI_EXAMPLES) - names, set(), "CLI_EXAMPLES for removed subcommands")
        self.assertEqual(names - set(build_docs.CLI_EXAMPLES), set(), "Subcommands without a CLI_EXAMPLES entry")
        for name, example in build_docs.CLI_EXAMPLES.items():
            self.assertRegex(example, rf"datahorizon\.cli .*\b{re.escape(name)}\b", name)
            self.assertNotIn("/tmp/", example, f"{name}: use relative workbook paths")

    def test_rest_reference_renders_schemas_and_operations_catalog(self) -> None:
        spec = openapi()
        items: list[dict] = []
        body, toc = build_docs.generate_openapi_page(spec, items)
        mapping = spec["components"]["schemas"]["OperationRequest"]["discriminator"]["mapping"]
        for action in mapping:
            self.assertIn(f'id="op-{build_docs.slugify(action)}"', body)
        self.assertEqual(len([i for i in items if i["url"].split("#")[1].startswith("op-")]), len(mapping))
        n_bodies = sum(1 for m in spec["paths"].values() for meta in m.values() if "requestBody" in meta)
        self.assertEqual(body.count("<summary>Request body"), n_bodies)
        n_ops = sum(1 for m in spec["paths"].values() for _ in m)
        self.assertEqual(body.count("<summary>Responses"), n_ops)
        # Field-level request schema ($ref resolved), enums, and the shared error envelope
        self.assertIn("<code>calculation</code>", body)
        self.assertIn("<code>&quot;fresh&quot;</code>", body)
        self.assertIn('<span class="req-yes">required</span>', body)
        self.assertIn('href="#api-error-envelope"', body)
        self.assertIn("operations-catalog", {t["id"] for t in toc})

    def test_sdk_reference_covers_public_client_api(self) -> None:
        items: list[dict] = []
        body, toc = build_docs.generate_sdk_page(openapi(), items)
        for cls in (sdk_client.LocalService, sdk_client.Client, sdk_client.WorkbookClient):
            for name, member in vars(cls).items():
                if name.startswith("_") or not callable(member if not isinstance(member, staticmethod) else member.__func__):
                    continue
                self.assertIn(f'id="sdk-{build_docs.slugify(cls.__name__ + "-" + name)}"', body, f"{cls.__name__}.{name}")
        for exc in ("UnknownOutcome", "MetadataRefreshError", "CleanupError"):
            self.assertIn(f'id="sdk-{build_docs.slugify(exc)}"', body)
        self.assertNotIn("<object object at", body)
        # Backtick spans in docstrings must render as their text, not as an empty control-byte span.
        self.assertIn("<code>Client</code>", body)
        self.assertIsNone(re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", body))
        self.assertIn('href="rest-api-reference.html#api-post-v1-workbooks-workbook-range"', body)
        self.assertTrue(all(i["url"].startswith("reference/python-sdk-reference.html#") for i in items))
        self.assertEqual([t["id"] for t in toc][:3], ["sdk-localservice", "sdk-client", "sdk-workbookclient"])
        documented = {k for k in build_docs.SDK_SUMMARIES}
        for key in documented:
            cls_name, meth = key.split(".", 1)
            self.assertTrue(hasattr(getattr(sdk_client, cls_name), meth), f"SDK_SUMMARIES lists missing {key}")

    def test_footer_build_stamp(self) -> None:
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "1796774400"}):
            stamp = build_docs.build_stamp()
        self.assertEqual(stamp["date"], "2026-12-09")
        self.assertRegex(stamp["sha"], r"^(?:[0-9a-f]{4,40}|unknown)$")
        with mock.patch.object(build_docs.subprocess, "run", side_effect=OSError("no git")), \
                mock.patch.dict(os.environ, {"GITHUB_SHA": ""}):
            self.assertEqual(build_docs.build_stamp()["sha"], "unknown")

    def test_ui_label_normalization_and_extraction(self) -> None:
        self.assertEqual(build_docs.normalize_ui_label("Save a &copy…"), "save a copy")
        self.assertEqual(build_docs.normalize_ui_label("F&ormat"), "format")
        self.assertEqual(build_docs.normalize_ui_label("Tables && Queries..."), "tables & queries")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "w.cpp").write_text(
                'add(file, tr("Save a &copy\\u2026"), {});\n'
                'auto *a = QStringLiteral("Clear Filter");\n'
                'label(QObject::tr("Pick %1 on the grid"));\n'
                'html(tr("<p>%1</p>"));\n'
                'pair(tr("%1 %2"));\n',
                encoding="utf-8",
            )
            exact, patterns = build_docs.extract_desktop_ui_labels(root)
            self.assertIn("save a copy", exact)
            self.assertIn("clear filter", exact)
            self.assertTrue(any(p.match("pick range on the grid") for p in patterns))
            # Bare "%1" / "%1 %2" literals must not become catch-all patterns.
            self.assertFalse(any(p.match("make coffee") for p in patterns))
            self.assertEqual(build_docs.normalize_ui_label("Add sheet…:"), "add sheet")
            content = root / "content"
            content.mkdir()
            (content / "a.md").write_text(
                "Choose **File → Save a copy…** then **Data → Clear Filter**.\n"
                "Then **Data → Make Coffee** and **Bold → not a path?** no arrow here **Plain**.\n"
                "```\n**File → Ignored in code**\n```\n",
                encoding="utf-8",
            )
            offenders = build_docs.lint_ui_label_paths(content, (exact, patterns))
            self.assertEqual(len(offenders), 3, offenders)
            self.assertTrue(offenders[0].startswith("a.md:2: 'Make Coffee'"), offenders)

    def test_documented_menu_paths_match_desktop_labels(self) -> None:
        offenders = build_docs.lint_ui_label_paths()
        self.assertEqual(
            offenders, [],
            "Bold menu paths whose segments are not desktop tr()/QStringLiteral labels "
            "(fix the doc, or add a deliberate exception to UI_LABEL_ALLOWLIST):\n  " + "\n  ".join(offenders),
        )

    def test_error_codes_page_documents_only_existing_codes(self) -> None:
        page = CONTENT_DIR / "reference" / "error-codes.md"
        if not page.is_file():
            self.skipTest("reference/error-codes.md not written yet")
        documented: dict[str, int] = {}
        for lineno, line in enumerate(page.read_text(encoding="utf-8").splitlines(), start=1):
            m = re.match(r"^\s*\|\s*`([A-Z][A-Z0-9_]{2,})`\s*\|", line)
            if m:
                documented.setdefault(m.group(1), lineno)
        self.assertTrue(documented, "error-codes.md has no `CODE` table rows")
        literals: set[str] = set()
        for py in (SERVICE_DIR / "datahorizon").rglob("*.py"):
            literals.update(re.findall(r"""["']([A-Z][A-Z0-9_]{2,})["']""", py.read_text(encoding="utf-8")))
        stale = [f"{code} (error-codes.md:{ln})" for code, ln in sorted(documented.items()) if code not in literals]
        self.assertEqual(stale, [], "error-codes.md documents codes that no longer exist in service/datahorizon")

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
