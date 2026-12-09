Clear definitions of core DataHorizon concepts used throughout the guides and reference pages.

## A–D

- **Activation key:** A cryptographic string formatted as `<workbook-UUID>:<SHA256>` that uniquely identifies a workbook together with the exact hash of all its stored Python modules, macro declarations, and event bindings. Approving this key permits the local service to execute that exact snapshot of workbook code for the current session.
- **Command Band:** DataHorizon's compact, task-grouped top command surface (`Home`, `Insert`, `Formulas`, `Data`, `Python`, `View`, plus contextual `Chart Design` and `Table & SQL` tabs) with Expanded, Compact, and Focus/Auto-Hide density modes.
- **Conversion Report:** A severity-grouped summary returned before applying an XLSX, ODS, or CSV import (and after exports) listing every converted, approximated, degraded, or omitted feature by sheet and cell count.
- **Derived state:** Calculated formula values, dependency indexes, and caches (such as the v9+ `dh_calc_*` tables) that can be invalidated and recomputed from stored inputs without losing user data.
- **Direct SQLite access (Direct operation):** Opening and reading or editing a `.dhwb` file using an independent SQLite tool (`sqlite3`, DB Browser, Python's `sqlite3`, or CLI `direct-sql`) outside DataHorizon's managed engine. Direct edits never execute Python handlers and never trigger retrospective handler replay.

## E–M

- **Event binding (Rule / Handler):** A Python function attached to a workbook event (such as cell changes on a range or table mutations) that runs transactionally whenever a managed operation touches that scope.
- **Excel sheet table (`sheet_table`):** A named rectangular range on a worksheet (native format v13) with header/totals rows, visual striping, optional AutoFilter chevrons, and ECMA-376 structured references (`Table1[Column]`, `[@Column]`) usable directly in worksheet formulas. Distinct from a **Structured table** (a strict relational SQLite table in the Table & SQL workbench).
- **Function Helper:** The compact, non-modal dialog that opens directly below an active cell when editing a formula function, combining live-synchronized parameter inputs with documentation from the 495-function catalog.
- **Macro:** An explicitly declared, top-level Python function inside a workbook module (`def my_macro(ctx, ...):`) invoked on demand through the Python Workspace, CLI, Python SDK, or REST API.
- **Managed operation:** Any read or write executed through DataHorizon's shared localhost REST engine (via Desktop GUI, Managed CLI, Python SDK, or REST API), participating in calculation freshness, Undo/Redo, durable receipts, and applicable Python hooks.

## N–R

- **Operation receipt:** A durable record stored inside the `.dhwb` workbook keyed by a caller-supplied `operation_id` UUID confirming whether a managed mutation committed or rolled back—used to reconcile lost replies safely without duplicate writes.
- **Owner channel:** A private stdin pipe (`--owner-channel`) between a process that launched an owned DataHorizon service (such as the Desktop GUI or `LocalService(owner_channel=True)`) and that service, allowing explicit code approvals without exposing any HTTP approval endpoint.
- **Projected list view:** A non-destructive sort and filter overlay on a freeform sheet that displays matching rows in sorted order while leaving stored cell rows untouched and keeping original row numbers on row headers.
- **Recovery workbook:** An automatically managed untitled `.dhwb` file or preserved recovery record stored in your application-data directory so confirmed work is never lost if a window or service closes unexpectedly.

## S–W

- **Saved query view:** A named, parameterized, read-only SQLite `SELECT` definition stored inside a `.dhwb` workbook. Opening a saved query displays its definition without executing it; running it executes on a private snapshot.
- **State token (`expected_state`):** An opaque revision token representing the current committed state of a workbook. Managed writes check `expected_state` to prevent blind overwrites when multiple clients share a service.
- **Structured reference:** An ECMA-376 formula reference targeting an Excel sheet table by table and column name (for example `Sales[Amount]`, `Sales[@Qty]`, `[@Qty]`, or `Sales[#Totals]`) that automatically updates when tables or columns are renamed or shifted.
- **Structured table:** A native typed SQLite table managed by DataHorizon inside a `.dhwb` workbook with strict column types, `required`/`unique` constraints, stable row/column IDs, indexes, and optional `RESTRICT` foreign-key relationships.
- **Workbook (`.dhwb`):** A single native DataHorizon SQLite database file holding sheets, cells, styles, custom number formats, Excel sheet tables, AutoFilters, structured SQLite tables, relationships, saved SQL queries, native charts, defined names, inert Python code, operation receipts, and v9+ derived calculation caches.
- **Workbook Name (Defined Name):** A workbook- or sheet-scoped identifier (native format v6/v13) defining a cell/range reference, constant, expression, or callable `LAMBDA` that automatically tracks structural edits and resolves in worksheet formulas, Python `ctx.*`, event binding scopes, and the grid Address Box.
