Every `.dhwb` workbook is a standard **SQLite 3** database file. Direct SQLite access is a first-class, intentional capability of DataHorizon—you can inspect, query, back up, or transform stored data with `sqlite3`, DB Browser for SQLite, DuckDB, Python's `sqlite3` module, or BI tools without installing any custom SQLite extension or Python callback.

{{svg:managed-vs-direct|Direct SQLite access runs outside the engine and never replays skipped Python handlers}}

## Reading or Editing with Standard SQLite Tools

```sh
sqlite3 /tmp/CustomersOrders.dhwb ".tables"
sqlite3 /tmp/CustomersOrders.dhwb "SELECT * FROM sqlite_master WHERE type='table';"
```

You can also use DataHorizon's explicit `direct-sql` CLI subcommand when you want structured JSON output from direct SQLite access:

```sh
PYTHONPATH=service python3 -m datahorizon.cli --readonly /tmp/CustomersOrders.dhwb \
  direct-sql "SELECT Name, Region FROM Customers ORDER BY Name"
```

The CLI output explicitly reports `"handlers": false` to remind callers that direct SQLite access bypasses managed rules and formulas.

> [!NOTE]
> The CLI `direct-sql` wrapper manages transactions automatically and intentionally rejects `PRAGMA`, `ATTACH`, `DETACH`, `VACUUM`, and manual `BEGIN`/`COMMIT` statements (`UNSUPPORTED_DIRECT_SQL`). Use ordinary `sqlite3` directly whenever you need those commands.

## What Direct Access Does—and Does Not—Promise

| Behavior | Direct SQLite Edit | Managed Edit (GUI / CLI / SDK / REST) |
| --- | --- | --- |
| **Zero callbacks required** | Yes — works with any SQLite client anywhere. | Managed via localhost REST service. |
| **Python validation rules & macros** | **Not executed** during direct edits, and **not replayed** later when DataHorizon refreshes. | Executed transactionally with atomic rollback. |
| **Foreign keys (`RESTRICT`)** | Depends on whether the external connection ran `PRAGMA foreign_keys = ON`. | Always enforced; orphans from external edits can be repaired via `--repair`. |
| **Formula freshness (v9+)** | Formulas are not recalculated during direct edits. When DataHorizon opens or refreshes the workbook, it verifies 64-row SHA-256 input digests and `sheets_digest` (covering sheets, defined names, and Excel sheet tables) and automatically invalidates stale cached results. | Updated incrementally inside the managed commit. |
| **Undo history & operation receipts** | Not recorded in session Undo. | Full session Undo and durable receipts. |

## Refreshing After External SQLite Edits

If a workbook is already open in the DataHorizon desktop app while an external script updates the `.dhwb` file:

1. Click **Refresh Stored Data** on the **Data** Command Band tab (or press refresh in the workbench).
2. DataHorizon checks the SQLite data version and verifies 64-row block digests (within a bounded deadline).
3. Any changed cells refresh cleanly in the grid and affected cached formula results clear and recalculate automatically—without replaying skipped change handlers.
4. If external edits introduced foreign-key orphans in structured tables, use [Relationships & Orphan Repair](../relational/relationships-and-integrity.html) to inspect and repair them cleanly.

> [!WARNING]
> **Avoid mutating internal `dh_*` metadata or `dh_calc_*` derived tables directly** unless you are intentionally following the documented native format specification (`docs/design/native-format-v1.md`). Read freely, and prefer managed operations whenever you need DataHorizon's validation, history, or formula-reference maintenance.
