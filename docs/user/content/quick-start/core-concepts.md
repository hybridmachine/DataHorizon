DataHorizon looks like a familiar desktop spreadsheet, but four deliberate design choices make it behave far more reliably than traditional file-based spreadsheets when your data grows into real applications and automated pipelines.

## 1. Native `.dhwb` Workbooks Are Standard SQLite Databases

Every DataHorizon workbook is a real **SQLite** database file (new workbooks start at **Native Format v9** and upgrade transactionally through **v10–v13** as geometry, wider styles, custom number formats, or formula-reach features are used). Inside one portable `.dhwb` file live:

{{svg:workbook-anatomy|Inside a native DataHorizon (.dhwb) SQLite workbook}}

- **Automatic durable storage:** Confirmed edits commit directly into SQLite transactions with durable **operation receipts**. You do not lose committed edits if the app closes unexpectedly.
- **Save a Copy:** Because changes commit durably, **File → Save a copy…** creates a validated consistent SQLite snapshot at a new path without overwriting an existing destination.
- **Distinct inputs vs. derived state:** Stored cell inputs, display styles, and derived calculated values live in separate tables. Cached formula results (in native v9+) can always be invalidated and recomputed without risking your source data.

## 2. Managed Access vs. Direct SQLite Access

DataHorizon defines **two intentional access paths** with clear, honest contracts:

{{svg:managed-vs-direct|Managed Access (shared REST engine) vs. Direct SQLite Access (callback-free)}}

| Aspect | Managed Access (Desktop GUI, REST, Managed CLI, Python SDK) | Direct SQLite Access (`sqlite3`, DB Browser, external scripts, CLI `direct-sql`) |
| --- | --- | --- |
| **Shared engine** | Always passes through the DataHorizon localhost REST engine. | Opens the `.dhwb` SQLite file directly; DataHorizon does not need to be running. |
| **Python hooks & rules** | Runs all configured workbook event rules and `--handler` hooks transactionally. | **Never runs** DataHorizon Python handlers—ordinary SQLite tools need zero custom extensions or callbacks. |
| **Formulas & digests** | Automatically updates 64-row input digests, marks stale dependents, and recalculates. | Does not recalculate formulas. When DataHorizon next opens or refreshes the file, digest verification detects changed blocks and invalidates stale results automatically. |
| **Skipped handler replay** | N/A (hooks run live in the transaction). | **Never replayed retrospectively.** Refreshing externally edited data refreshes stored values and recalculates formulas; it never tries to "catch up" skipped historical change handlers. |
| **Undo & receipts** | Participates in session Undo/Redo and durable operation receipts. | Outside DataHorizon session Undo/Redo history. |

> [!IMPORTANT]
> Think of direct SQLite access like editing an `.xlsx` file with a Python library outside Excel: it is an intentional interoperability strength, not a substitute for managed validation rules. If your workflow requires Python rules to enforce invariants, perform writes through the Desktop GUI, Managed CLI, Python SDK, or REST API.

## 3. Explicit Stored Value Types vs. Display Formatting

Traditional spreadsheets often silently convert `00123` into `123` or misparse `3-4` as March 4th. DataHorizon keeps **stored value kind** strictly separate from **display formatting**:

- **Leading-zero text stays Text:** Entering `'00123` or formatting/importing as Text preserves the exact string `"00123"`.
- **Dates and times are explicit:** Ordinary typing keeps date-looking strings as Text unless you enter an explicit ISO date/time/datetime via **Edit → Enter date/time…**, CSV column typing review, or the API/CLI `--kind date`.
- **NULL vs. empty text vs. absent cells:** DataHorizon distinguishes a missing cell, an explicit empty text cell `""`, and a database `NULL` value—essential when working with structured tables and SQL.
- **Formatting never mutates values:** Applying Two Decimal Places, Currency, or Percentage formats changes presentation while preserving full stored precision.

## 4. Inert-by-Default Python & Explicit Approval

A `.dhwb` workbook can carry embedded Python modules, typed macro declarations, workbook names, and event bindings—but **opening, reading, or copying a workbook never imports or executes a single line of Python**.

{{svg:python-approval-transaction|Inert-by-default Python approval and atomic transaction rollback}}

- **Cryptographic code fingerprint:** Every module + declaration + binding set produces a SHA-256 hash paired with the workbook UUID (`<workbook-UUID>:<SHA256>`), called the **activation key**.
- **Approvals never travel in the file:** You explicitly approve that exact key in the desktop **Review & approve** dialog (over a private owner channel) or via service startup `--approve-code`. Editing even one character of Python invalidates approval until you review and approve the new fingerprint.
- **Atomic rollback:** Approved macros and event rules run in a brokered worker inside the parent SQLite transaction. If a rule raises an error, hits a timeout, or exceeds recursion limits, **every cell and table edit in the operation rolls back atomically** and the failure is shown clearly—never silently bypassed.

> [!WARNING]
> Python workers are **transactional boundaries, not OS security sandboxes**. Only approve workbook Python code that you wrote or reviewed and trust, and avoid performing external network/filesystem side effects inside transactional hooks (since a database rollback cannot undo external side effects).
