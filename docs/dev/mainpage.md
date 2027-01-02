# DataHorizon Developer API Documentation {#mainpage}

DataHorizon is a native, cross-platform spreadsheet application combining
**SQLite storage** with **Python 3 programmability**, licensed under
**GPL-3.0-only**.

This developer reference is generated directly from the C++17 / Qt Widgets
desktop codebase (`desktop/`) and the zero-dependency Python 3 service,
calculation engine, interchange layer, SDK, and managed CLI
(`service/datahorizon/`).

---

## Architecture at a Glance

```text
+-------------------------------------------------------------------+
|  Qt Widgets Desktop GUI (C++17, desktop/)                         |
|  MainWindow -> SheetModel / SheetGeometry / SheetStyles /         |
|                SheetTablesIndex / CellPaint / ChartLayer /        |
|                RelationalWorkbench / PythonWorkspace              |
|                              |                                    |
|                       RestClient (HTTP/JSON + bearer token)       |
+------------------------------|------------------------------------+
                               v
+-------------------------------------------------------------------+
|  Localhost REST Service & Engine (Python 3 stdlib,                |
|  service/datahorizon/)                                            |
|  service.py / *_api.py  -->  engine.py (SQLite workbook owner)    |
|                          |-> formulas/ (495 Excel functions)      |
|                          |-> calculation_*.py (stored calc v10)  |
|                          |-> xlsx_*.py / ods_*.py / csv_*.py      |
|                          +-> macro_runtime.py / hooks.py (broker) |
+-------------------------------------------------------------------+
                               |
                               v
                    Native SQLite Workbook (.dhwb)
```

### Access Contract

| Path | Behavior |
| --- | --- |
| **Managed** (GUI, REST, SDK, managed CLI) | All mutations and reads flow through the shared service engine, maintaining transactions, receipts, undo history, stored calculations, and approved Python hooks. The desktop GUI never opens SQLite directly. |
| **Direct SQLite** (`direct-sql` or external tools) | External tools operate directly on stored SQLite tables without running Python hooks or recalculation. Reopening/refreshing detects changes via block/sheet digests and invalidates stale cached results without replaying skipped change handlers. |

---

## C++ Desktop Modules

Use the **Modules** tab in the sidebar (or the links below) to browse the
documented Qt Widgets / C++17 subsystems:

- @ref desktop_core — Application shell, service lifecycle, path resolution, and authenticated REST client (`MainWindow`, `RestClient`, `ServicePaths`).
- @ref desktop_grid — Virtualized bounded-tile grid model, `O(log M)` merges and RLE row/column presentation, `O(log K)` default styles, Excel tables/AutoFilter, and v11–v13 cell painting (`SheetModel`, `SheetGeometry`, `SheetPresentation`, `SheetStyles`, `SheetTablesIndex`, `CellPaint`).
- @ref desktop_ui — Scoped light-first theme tokens, QSS, and responsive Command Band (`UiTheme`, `CommandBand`).
- @ref desktop_features — Chart specification/overlay rendering, relational SQL workbench, and workbook Python workspace (`ChartSpec`, `ChartOverlay`, `RelationalWorkbench`, `PythonWorkspace`).

---

## Python Service, Engine & SDK (service/datahorizon/)

Use the **Namespaces** or **Files** tabs to browse every Python module, class,
and function docstring in `service/datahorizon/`:

| Area | Key Modules |
| --- | --- |
| **Core Engine & Storage** | `engine.py`, `metadata.py`, `geometry.py`, `styles.py`, `format_codes.py`, `sheet_tables.py`, `names.py`, `large_structure.py`, `recovery.py`, `staging.py` |
| **Formula & Calculation Engine** | `formula.py`, `functions.py`, `formulas/*` (495 Excel functions), `calculation_store.py`, `calculation_index.py`, `calculation_freshness.py`, `calculation_worker.py`, `calculation_session.py`, `calculation_wait.py` |
| **REST Service & OpenAPI** | `launch.py`, `service.py` (REST router & OpenAPI/Swagger spec), `geometry_api.py`, `styles_api.py`, `names_api.py`, `sheet_tables_api.py`, `charts_api.py`, `code_api.py`, `bindings_api.py`, `relational_api.py`, `job_api.py` |
| **Interchange (XLSX / ODS / CSV)** | `interchange.py`, `import_stage.py`, `xlsx_stream.py`, `xlsx_styles.py`, `xlsx_colors.py`, `xlsx_tables.py`, `xlsx_charts.py`, `ods.py`, `ods_stream.py`, `ods_formats.py`, `ods_tables.py`, `csv_import.py`, `geometry_interchange.py` |
| **Python Programmability** | `macro_runtime.py`, `macros.py`, `workbook_code.py`, `hooks.py`, `code_approval.py`, `bindings.py` |
| **Charts & Relational** | `charts.py`, `chart_resolve.py`, `chart_render.py`, `chart_sources.py`, `relational.py`, `relationships.py`, `query_sql.py`, `query_views.py`, `query_storage.py`, `query_jobs.py`, `private_copy.py` |
| **External Clients** | `client.py` (Python SDK `LocalService`, `WorkbookClient`), `cli.py` (managed & direct CLI) |

---

## Checking XLSX and ODS transfers

When changing a format reader, test both the in-memory preview and the
staged whole-workbook import. For ODS, both paths call `convert_ods_cell`
in `ods.py`. It receives the total number of positions covered by the
cell and the row repeat count. Skipping repeated `Default` blanks at XFD
can expose row or column defaults. Count those positions in the
`style.named_style` report. Both ODS writers use `export_ods_cell`.
For linked text, check whether the output contains `table:formula`
before removing `office:string-value`. A source formula can become
literal text on export. For a retained formula, preserve its text cache
and report the potential link loss under `sheet.hyperlink`.

Keep file spellings separate from calculation behavior. Check
`xlsx_future_functions.py` for XLSX prefixes and the function registry
for OpenFormula names. The registry updates `ODS_TO_NATIVE` in place.
Keep import aliases behind the live registry so later registrations
take precedence. Test a formula by editing a precedent after
import. A matching saved value alone cannot establish that the formula
survived. Also test `values` mode with a saved error and literal text
that looks like an error.

When reading XLSX validation, use `validations.BINARY_OPERATORS` to
decide whether a zero in `formula2` supplies a bound. Calc also writes
zero in this field for rules that take no second operand. Test a real
zero upper bound alongside a single-bound rule.

Run these checks from the repository root. The fixtures include files
saved by LibreOffice Calc. These checks use those files without
launching an office suite.

```sh
export PYTHONPATH=service
python3 -m unittest discover -s tests -p test_calc_interchange.py -v
python3 tests/corpus_scorecard.py --check
python3 tests/formula_scorecard.py --check
```

The first scorecard checks import decisions in all three modes. The
second compares calculated results with typed caches in `mixed` and
`formulas` modes. A successful `--check` means the results match the
recorded evidence, including known differences. The separate
`tests/calculation_excel_parity.py` command exits with a failure for
any XLSX mismatch, including Calc's saved error for `ISOMITTED(A5)`.

With Calc installed, run `python3 tests/qualify_calc_interchange.py`
in the same shell. Use `--soffice PATH` to select an executable. This
check edits synthetic workbooks through the managed SDK, exports each
example through both writers and inspects XLSX copies saved by headless
Calc. Calc may reuse cached results. Record the producer version with
the results and keep Excel qualification separate.

---

## Building Developer Documentation

Doxygen can be built either through CMake (`dev-docs` target) or standalone with
Python 3.11+ (no Qt 6 or CMake required):

```sh
# Standalone (no Qt 6 required) -> build/dev-docs/html/index.html
python3 tools/build_dev_docs.py

# Or combined with the User Documentation site -> build/docs/ (Doxygen at /dev/)
python3 tools/build_docs.py --with-dev-docs

# Or via CMake when Qt 6 is configured
cmake -S . -B build -DCMAKE_PREFIX_PATH="/path/to/Qt/6.x/kit"
cmake --build build --target dev-docs
```

If Graphviz (`dot`) is installed on `PATH`, SVG class, collaboration, and include
graphs are enabled automatically.

---

## Related Documentation

- **User documentation & Quick Start**: [DataHorizon User Documentation](../index.html) *(available when served from GitHub Pages or a combined `tools/build_docs.py --with-dev-docs` site; source guide at `docs/user/README.md`)*
- **Design specifications & plans**: `docs/design/README.md`
- **Contributor & agent rules**: `AGENTS.md`
