DataHorizon looks like a desktop spreadsheet, but it makes four design choices that affect how your data is stored, edited, and automated. This page explains each one.

## 1. A Workbook Is a SQLite Database

Every DataHorizon workbook (`.dhwb`) is an ordinary **SQLite** database file. One file holds:

{{svg:workbook-anatomy|Inside a native DataHorizon (.dhwb) SQLite workbook}}

- **Edits are stored as you make them.** Each confirmed edit is committed to the file in a SQLite transaction, together with a durable **operation receipt**. If the app or the computer stops unexpectedly, committed edits are still in the file.
- **Save a copy makes a snapshot.** Because edits are already stored, **File → Save a copy…** writes a checked, consistent copy of the workbook to a new path. It never overwrites an existing file. See [Opening, Saving & Sharing](@root/guide/interop/files-saving-and-sharing.html).
- **Inputs and results are kept apart.** What you typed, how it is formatted, and the values DataHorizon calculates from it are stored separately. Calculated results can be discarded and recalculated at any time without touching your inputs.

### File Format Versions

Each workbook records a native format version. New workbooks start at format {{new_file_format_version}}. When you first use a feature that needs a newer format, such as custom number formats or Excel sheet tables, DataHorizon upgrades the workbook in the same transaction as the edit. This build reads and writes formats up to {{format_version}}.

> [!WARNING]
> **Editing an older workbook upgrades it.** Any managed edit to a workbook in format 1 through 8 (for example, from an earlier preview build) upgrades it to format 9 or later without asking. Undo does not reverse the upgrade. After that, builds that only understand the older format can no longer open the file.
>
> **Newer files do not open in older builds.** If a workbook uses a format newer than your build supports, opening it fails with the error code `FORMAT_VERSION` (HTTP `409`). Use a build at least as new as the one that last wrote the file.
>
> Before sharing a workbook with someone on a different build, keep a copy of the original. Version details are listed in [Compatibility & Limits](../reference/compatibility-and-limits.html).

## 2. Managed Access vs. Direct SQLite Access

DataHorizon has **two intentional ways** to reach a workbook's data:

{{svg:managed-vs-direct|Managed Access (shared REST engine) vs. Direct SQLite Access (callback-free)}}

| Aspect | Managed access (desktop app, REST API, managed CLI, Python SDK) | Direct SQLite access (`sqlite3`, DB Browser for SQLite, your own scripts, CLI `direct-sql`) |
| --- | --- | --- |
| **Shared engine** | Every read and write goes through the DataHorizon service on your machine. | Opens the `.dhwb` file directly. DataHorizon does not need to be running. |
| **Python rules and handlers** | Runs the workbook's approved event rules and any `--handler` hooks inside the edit's transaction. | **Never runs** DataHorizon Python code. Ordinary SQLite tools need no extensions or callbacks. |
| **Formulas** | Marks dependent formulas out of date and recalculates them. | Does not recalculate. When DataHorizon next opens or refreshes the file, it detects which stored inputs changed and recalculates the formulas that depend on them. |
| **Skipped handlers** | Not applicable: handlers run during the edit. | **Never replayed later.** Refreshing externally edited data reloads stored values and recalculates formulas. It does not try to run the change handlers that the external edit skipped. |
| **Undo and receipts** | Adds the edit to the workbook's Undo history and writes an operation receipt. | Not part of Undo history. When DataHorizon detects the external edit, it clears the existing Undo and Redo history. |

> [!IMPORTANT]
> Direct SQLite access is like editing an `.xlsx` file with a Python library while Excel is closed: it is a deliberate interoperability path, not a way around validation. If your workflow depends on Python rules to keep data valid, make those writes through the desktop app, the managed CLI, the Python SDK, or the REST API. See [Direct SQLite Access](../guide/interop/direct-sqlite-access.html).

### Undo and Redo

Undo history belongs to the open workbook in the service, not to one window:

- **It is shared.** Every client attached to the same service (desktop windows, the Python workspace, CLI commands with `--url`, SDK programs) sees and changes the same Undo and Redo history for that workbook.
- **It is bounded.** DataHorizon keeps up to 100 steps, and drops the oldest steps when the history grows past 16 MiB.
- **Structural changes clear it.** Undo and Redo history is cleared, regardless of size, after you:
  - insert or delete rows or columns;
  - add, rename, reorder, duplicate, or delete a sheet;
  - save or delete a Workbook Name;
  - create, change, or delete an Excel sheet table or AutoFilter;
  - create, change, or drop a structured table, index, or relationship, or run a relationship repair;
  - save, rename, or delete a saved query definition;
  - import an Excel or OpenDocument workbook's sheets;
  - save or delete a Python module or event binding.
- **External edits clear it.** When DataHorizon detects that another program changed the file, the history is cleared.

The cell and record edits made by an approved macro are undone together as one step.

## 3. Stored Value Types Are Separate From Formatting

Many spreadsheets turn `00123` into `123`, or read `3-4` as March 4. DataHorizon keeps the **stored value type** separate from the **display format**:

- **Leading zeros stay.** Entering `'00123`, or importing or formatting a column as Text, keeps the exact text `00123`.
- **Dates and times are explicit.** Typing a date-like string stores text. To store a date, time, or date-time, use **Edit → Enter date/time…**, choose a date type when you review a CSV import, or pass `--kind date` (and similar) in the CLI or API.
- **Missing, empty, and NULL differ.** DataHorizon distinguishes a cell with no value, a cell containing empty text `""`, and a database `NULL`. This matters when you work with structured tables and SQL.
- **Formatting does not change values.** Two decimal places, currency, and percentage formats change only the display. The stored number keeps its full precision.

## 4. Python Code Is Inert Until You Approve It

A workbook can contain Python modules, macro declarations, Workbook Names, and event bindings. **Opening, reading, or copying a workbook never imports or runs any of that Python code.**

{{svg:python-approval-transaction|Inert-by-default Python approval and atomic transaction rollback}}

- **Activation key:** DataHorizon computes a SHA-256 fingerprint of all the workbook's modules, declarations, and bindings and pairs it with the workbook's ID as `<workbook-ID>:<fingerprint>`. This is the **activation key**.
- **Approval stays on your machine.** You approve a specific activation key in the desktop **Review & Approve** dialog, or when starting a service with `--approve-code`. The approval is not stored in the workbook, so a workbook you send to someone else arrives unapproved. Changing even one character of the code produces a new key, which needs a new approval.
- **Failures roll back the whole edit.** Approved macros and event rules run inside the edit's SQLite transaction. If a rule raises an error, runs past its time limit, or recurses too deeply, every cell and table change in that operation is rolled back and the error is shown.

> [!WARNING]
> The Python worker provides transactions, not an operating-system security sandbox. Only approve code you wrote or have reviewed and trust. Avoid network calls and file writes inside event rules: a database rollback cannot undo them.

## Next Steps

- [Opening, Saving & Sharing Workbooks](@root/guide/interop/files-saving-and-sharing.html)
- [Python Workspace & Macros](../guide/python/python-workspace.html)
- [Glossary](../reference/glossary.html)
