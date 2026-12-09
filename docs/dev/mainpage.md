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
| **Charts & Relational** | `charts.py`, `chart_resolve.py`, `chart_render.py`, `chart_sources.py`, `relational.py`, `relationships.py`, `query_sql.py`, `query_views.py`, `query_storage.py`, `query_jobs.py` |
| **External Clients** | `client.py` (Python SDK `LocalService`, `WorkbookClient`), `cli.py` (managed & direct CLI) |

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
