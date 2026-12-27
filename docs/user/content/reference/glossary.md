Definitions of the DataHorizon terms used in these guides and reference pages.

## A–D

- **Activation key:** The string `<workbook-ID>:<fingerprint>` that identifies one workbook together with one exact version of its Python code. You approve an activation key, not a file. Compare **Fingerprint**.
- **Binding (event binding, event rule):** A workbook setting that runs a Python function when a managed edit changes cells in a range (`cell_change`) or records in a structured table (`table_change`). A binding is **required** unless it is marked `required: false`:
  - A **required** binding that is not approved blocks edits in its scope with `BINDING_NOT_APPROVED`.
  - An **optional** binding is skipped, with a notice, only when it is unapproved or its code fails to load.
  - Once a binding runs, an uncaught exception rolls back the whole edit (`BINDING_FAILED`), whether the binding is required or optional.

  See [Event Rules & Service Handlers](../guide/python/event-rules-and-hooks.html).
- **Chart panel:** The **Chart** dock on the right of the main window (**View → Chart**) where you edit the selected chart's type, title, data, axes, and legend.
- **Command Band:** The tabbed command area below the header (**Home**, **Insert**, **Formulas**, **Data**, **Python**, **View**, plus the contextual **Chart Design** and **Table & SQL** tabs). It has three densities: Expanded, Compact, and Hidden.
- **Conversion Report:** The summary shown before an XLSX, ODS, or CSV import is applied (and after an export). It lists, by sheet and cell count, every feature that was converted, approximated, degraded, or omitted.
- **Derived state:** Values DataHorizon calculates from your inputs, such as formula results and dependency information. Derived state can be discarded and recalculated without losing any input.
- **Direct SQLite access:** Reading or editing a `.dhwb` file with an independent SQLite tool (`sqlite3`, DB Browser for SQLite, Python's `sqlite3` module, or CLI `direct-sql`) instead of through DataHorizon. Direct edits do not run Python handlers or recalculate formulas. See [Managed vs. Direct SQLite Access](../quick-start/core-concepts.html#2-managed-access-vs-direct-sqlite-access).

## E–H

- **Excel sheet table:** A named rectangular range on a worksheet with a header row, optional totals row, banded styling, optional AutoFilter buttons, and structured references such as `Table1[Column]` and `[@Column]`. Created with **Insert → Table…**. Not the same as a **Structured table**.
- **Fingerprint:** The SHA-256 hash of all of a workbook's Python modules, macro declarations, and bindings. Any change to the code changes the fingerprint. The fingerprint is the second half of the **Activation key**.
- **Function Helper:** The panel that opens below the active cell while you type a function call. It has a field for each parameter and shows the function's documentation from the catalog of {{count:functions}} functions.
- **Handle:** The ID a client receives when it opens a workbook through the REST API (`POST /v1/open` returns it as `id`). Later requests name the workbook by its handle. One service allows up to 128 open handles across up to 8 open workbooks.

## I–O

- **Macro:** A declared, top-level Python function in a workbook module (`def my_macro(ctx, …):`) that you run on request from the Python workspace, CLI, Python SDK, or REST API.
- **Managed operation:** A read or write made through DataHorizon's service (desktop app, managed CLI, Python SDK, or REST API). Managed operations recalculate formulas, take part in Undo and Redo, write operation receipts, and run applicable Python rules.
- **Operation receipt:** A record stored in the workbook, keyed by the caller's `operation_id`, that says whether a managed change committed or rolled back. Use it to find out what happened to a request whose reply was lost, without repeating the change.
- **Owner channel:** A private pipe between a program and the DataHorizon service it started (the desktop app, or `LocalService(owner_channel=True)` in the SDK). It lets that program approve an activation key during the session, as the desktop **Review & Approve** dialog does, without any HTTP approval endpoint. Compare `--approve-code`, which approves keys when a service starts (CLI `--approve-code`, SDK `LocalService(approved_code=[…])`).

## P–R

- **Projected list view (projection):** The result of **Data → Sort / filter selected list…** on a freeform range. The grid shows the matching rows in sorted order while the stored rows stay where they are, and row headers keep the stored row numbers.
- **Recovery workbook:** An untitled workbook, or a record of an unresolved operation, that DataHorizon keeps in your per-user application data folder so confirmed work survives a closed window or stopped service. Open one with **File → Recovery workbooks…**. Folder locations are listed under [Uninstall & Clean Up](../quick-start/installation.html#uninstall-clean-up).
- **Repair mode:** A restricted way of opening a workbook (**File → Open for relationship repair…**, CLI `--repair`, or SDK `open(…, repair=True)`) that allows only relationship inspection and orphan repair. You need it when an ordinary open fails with `DATA_REPAIR_REQUIRED`, usually after a direct SQLite edit left records that break a relationship. The storage badge reads **SQLite · Repair**.

## S–W

- **Saved query definition:** A named, parameterized, read-only SQLite `SELECT` stored in a workbook. Opening one shows its SQL without running it; running it reads a private snapshot of the workbook's structured tables.
- **Saved view:** A read-only table that a query makes from sheet data, structured tables, and other views, stored in the workbook as a SQLite view. It holds no copy of the data. See [Join Sheets & Build Live Views](../guide/relational/join-sheets-and-build-views.html).
- **Session overlay:** Formula results that DataHorizon keeps in memory for the current session instead of storing them in the workbook. This covers results it cannot store, such as calculations that ran out of time or exceeded the 8 MiB result cache, and some formula features, including dynamic arrays and `LET`/`LAMBDA`. Overlay results are recalculated when the workbook is opened again.
- **Source (sheet source):** A sheet range or an Excel sheet table that has a name in SQL, so that queries and views can read it. You make one with **Data → Query this range…**.
- **Staged job (operation job):** A large edit or import that DataHorizon prepares in steps and then applies in batches, keeping a journal beside the workbook so the job can be inspected, resumed, or cancelled. See **Data → Operation jobs…**.
- **State token (`expected_state`):** An opaque value that identifies a workbook's current committed state. A managed write that includes `expected_state` is rejected with `STALE_STATE` if another client changed the workbook first.
- **Storage badge:** The label next to the workbook title in the header: **SQLite · Auto-saved** (saved file), **SQLite · Draft** (untitled workbook), **SQLite · Read-only**, **SQLite · Repair**, or **Local SQLite** (no workbook open). See [Tour of the Interface](../quick-start/tour-of-the-interface.html#1-header-strip).
- **Structured reference:** A formula reference to an Excel sheet table by table and column name, such as `Sales[Amount]`, `Sales[@Qty]`, `[@Qty]`, or `Sales[#Totals]`. It follows the table when the table or its columns are renamed or moved.
- **Structured table:** A typed SQLite table that DataHorizon manages inside a workbook, with strict column types, `required` and `unique` constraints, stable row and column IDs, indexes, and optional `RESTRICT` relationships. You work with it in the Tables & SQL workspace. Not the same as an **Excel sheet table**.
- **Workbook (`.dhwb`):** One DataHorizon SQLite database file. It holds sheets, cells, formatting, Excel sheet tables, AutoFilters, structured tables, relationships, saved query definitions, charts, Workbook Names, Python code (inactive until approved), and operation receipts.
- **Workbook dock:** The **Workbook** panel on the left of the main window, which works as the workbook navigator. It lists sheets, SQLite tables, saved queries, views, and Python modules (**View → Workbook**).
- **Workbook Name (defined name):** A workbook- or sheet-scoped name for a cell or range reference, a constant, an expression, or a callable `LAMBDA`. Workbook Names follow structural edits and work in formulas, Python `ctx` calls, binding scopes, and the address box. Manage them with **Data → Name manager…**.
