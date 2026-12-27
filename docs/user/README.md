# DataHorizon User Documentation

This directory holds the Markdown sources, HTML templates, CSS/JS assets, inline SVG diagrams, and high-DPI desktop screenshots for DataHorizon's self-contained online HTML documentation.

## Build the HTML Documentation

Requires **Python 3.11+** only (zero pip dependencies). From the repository root:

```sh
python3 tools/build_docs.py
```

By default, the static HTML site is written to `build/docs/` and automatically validated (checking for zero broken relative links, zero missing `#anchor` targets, zero missing images, and zero external CDN/script/font dependencies).

Use `--out` to build into a custom deployment folder, and `--with-dev-docs` (requires Doxygen on `PATH`, plus optional Graphviz `dot`) to bundle the Doxygen Developer API site under `dev/`:

```sh
python3 tools/build_docs.py --out dist/docs
python3 tools/build_docs.py --out dist/docs --with-dev-docs
```

## Preview Locally

Serve the built site with Python's built-in HTTP server:

```sh
python3 -m http.server --directory build/docs 8080
```

Then open `http://127.0.0.1:8080/` in your browser (and `/dev/` if built with `--with-dev-docs`). Because every link is strictly relative and the search index ships in both JSON and JS (`assets/search-index.js`), you can also open `build/docs/index.html` directly via `file://` for offline viewing.

## Hosting Online

The generated `build/docs/` folder is a 100% self-contained static website:

- **GitHub Pages:** `.github/workflows/docs.yml` builds and publishes both the User Documentation (at `/`) and the Doxygen Developer API Documentation (at `/dev/`) on pushes to `main`. All links are relative, so both root domains (`https://docs.example.com/`) and project subpaths (`https://<user>.github.io/DataHorizon/`) work without configuration changes.
- **Static Web Hosts / CDNs:** Upload `build/docs/` directly to Netlify, Cloudflare Pages, Amazon S3, Nginx, Apache, or Caddy.

## Refreshing Desktop Screenshots

To regenerate the high-DPI screenshots from the built Qt 6 desktop app:

```sh
cmake --build build --target doc_screenshots --parallel
QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=2 ./build/doc_screenshots docs/user/assets/img
```

Add `views` as a second argument to capture only the `view-*.png` pictures of [Join Sheets & Build Live Views](content/guide/relational/join-sheets-and-build-views.md). `tools/capture_view_screenshots.cpp` goes through the workflows of that page with the workbook from `examples/sales_report.py`, and stops if a step no longer works or shows other rows. Change the page, the driver and the example together.

## Running Documentation Verification Tests

```sh
PYTHONPATH=service python3 -m unittest tests.test_docs_build tests.test_docs_examples -v
```

`tests.test_docs_build` builds and validates the whole site and checks the generated references, build tokens, CLI help and examples, Excel category mapping, error-code page, and UI-label menu paths. `tests.test_docs_examples` runs the tagged CLI and Python examples (see below).

## Keeping Docs in Sync

> [!IMPORTANT]
> When you rename a menu item, button, dialog, dock, CLI subcommand or flag, REST field, or limit, update `docs/user/` **in the same pull request** and run `tests.test_docs_build` and `tests.test_docs_examples` before you push.

The tests catch most drift automatically:

- **Menu paths:** bold paths such as `**File → Save a copy…**` are checked against the `tr("…")` and `QStringLiteral("…")` labels in `desktop/*.cpp` and `desktop/*.h` (accelerator `&`, trailing `…`, and case are ignored). The first segment may also be a top-level menu (File, Edit, Insert, Format, Sheet, Data, Tools, View, Help) or the macOS `DataHorizon` application menu. Deliberate exceptions go in `UI_LABEL_ALLOWLIST` in `tools/build_docs.py`; keep that list short.
- **CLI:** every subcommand and argument in `service/datahorizon/cli.py` needs a `help=` string, and every subcommand needs an entry in `CLI_EXAMPLES` in `tools/build_docs.py`.
- **Counts and versions:** write them as build tokens (next section), never as literals.
- **Function categories:** a new engine `category` string must be mapped in `ENGINE_TO_EXCEL_CATEGORY`.
- **Error codes:** every `` `CODE` `` row in `reference/error-codes.md` must still exist in `service/datahorizon/`.

### Build tokens

Counts and versions that change with the code are written as tokens. The generator replaces them in Markdown pages, `site.json` titles and summaries, `templates/page.html`, and generated reference pages. An unknown or misspelled token fails the build, and validation rejects any token left in the HTML.

| Token | Value comes from |
| --- | --- |
| `{{count:functions}}` | Implemented formula functions (live function catalog) |
| `{{count:unmatched_functions}}` | Excel functions DataHorizon does not implement (`UNMATCHED_EXCEL_GROUPS`) |
| `{{count:excel_catalog}}` | Implemented plus unimplemented: Microsoft's Excel function catalog |
| `{{pct:excel_parity}}` | Implemented share of the Excel catalog, one decimal place with `%` |
| `{{count:full_parity_categories}}` | Excel categories with every function implemented |
| `{{count:excel_categories}}` | Microsoft's published Excel categories |
| `{{count:cli_commands}}` | CLI subcommands parsed from `cli.py` |
| `{{count:api_endpoints}}` | REST operations in `openapi()` |
| `{{format_version}}` | Current native format version (`CAPABILITIES["format_version"]`) |
| `{{new_file_format_version}}` | Format version written for new workbooks |
| `{{calculation_version}}` | `CALCULATION_VERSION` of the stored calculation engine |

Example: `DataHorizon implements {{count:functions}} of {{count:excel_catalog}} Excel functions ({{pct:excel_parity}}).` Token names are lower-case, so `{{svg:name|caption}}` diagram embeds are unaffected; avoid other `{{lower_case}}` text in Markdown.

### Runnable examples: `doc-test` directives

Standalone single-line HTML comments never render, so they can carry directives for `tests.test_docs_examples`:

````markdown
<!-- doc-test: group=structured-tables -->
```sh
python3 -m datahorizon.cli store.dhwb create
```
````

- The directive applies to the **next fenced block**, including a block inside a `:::tabs` panel.
- `<!-- doc-test: group=<name> expect=2 expect-code=CONFIRMATION_REQUIRED -->` asserts that the block exits with that non-zero status **and** prints that structured error code. A non-zero `expect` requires `expect-code`, so an unrelated failure with the same status (a traceback or usage error) can't pass.
- `skip-os=windows|posix reason="…"` skips one block on that OS family. The skip is reported in the test output while the rest of the group still runs.
- Blocks run in document order per group, in one fresh temporary directory per group. A group name is scoped to its page.
- Only `sh` (run with `bash`) and `python` blocks run. `powershell` blocks run only when `pwsh` is on `PATH`. Untagged blocks never run.
- The runner sets an absolute `PYTHONPATH` to `service/`, strips a leading `PYTHONPATH=service ` prefix, and maps `python3` to the test interpreter, so write examples exactly as a user copies them from the repository root. Use relative workbook names (`demo.dhwb`), never `/tmp/…`.

### Shell tabs

Show CLI and service commands for both shells in synced tabs so a reader's choice sticks across the page:

````markdown
:::tabs[sync=shell]
=== macOS / Linux (bash)
```sh
export PYTHONPATH=service
python3 -m datahorizon.cli demo.dhwb create
```
=== Windows (PowerShell)
```powershell
$env:PYTHONPATH = "service"
py -3 -m datahorizon.cli demo.dhwb create
```
:::
````

Use `:::tabs[sync=os]` with `=== macOS`, `=== Windows`, and `=== Linux` for build and install steps.

### Terminology

Use the label the application shows, in bold, and these names in prose:

| Use | Meaning and where it appears | Avoid |
| --- | --- | --- |
| **Workbook** dock ("Workbook dock" in prose) | The sheet/table/query tree; dock title and **View** toggle are **Workbook** | Workbook Navigator |
| **DataHorizon Settings** | The application settings dialog | App Settings, Preferences dialog |
| **Chart panel** | Chart editing panel, opened with **View → Chart** | Chart Inspector |
| **Workbook Names** | Defined names, managed in the **Name manager…** dialog | named ranges (alone) |
| saved query definition | A SQL query saved with **Save definition…** | saved view, Save View |
| view, or saved view | A read-only SQLite view made with **New view…** or **Save as view…** | live query, virtual table |
| source, or sheet source | A range or Excel sheet table that has a name in SQL, made with **Query this range…** | linked range |
| structured table | A SQLite table managed in **Tables & SQL** (the Table & SQL workbench) | database table, SQL table |
| Excel sheet table | A range formatted as a table with **Insert → Table…** | structured table, list |
| **Clear Filter** / **Clear list view** | **Clear Filter** is the Data band and banner button; **Clear list view** is the **Data** menu item. Both end a list view | Remove filter |

## License

All documentation sources, templates, build scripts, and generated HTML are licensed under **GPL-3.0-only**; see [COPYING](../../COPYING) and [LICENSES.md](../../LICENSES.md).
