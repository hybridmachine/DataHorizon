Every `.dhwb` workbook is an ordinary **SQLite 3** database file. You can inspect, query, back up, or transform stored data with the `sqlite3` shell, DB Browser for SQLite, DuckDB, Python's built-in `sqlite3` module, or BI tools, without installing a DataHorizon extension or registering Python callbacks.

{{svg:managed-vs-direct|Direct SQLite access runs outside the engine and never replays skipped Python handlers}}

Direct access works on stored data only: it does not run Python rules or macros (and DataHorizon does not replay them later), does not recalculate formulas or record Undo history, and enforces foreign keys only if your connection enables them. See [Managed Access vs. Direct SQLite Access](@root/quick-start/core-concepts.html) for the full comparison.

## Example Workbook

The examples on this page read a `Customers` [structured table](../relational/structured-tables.html). Create it in `store.dhwb` first:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=direct-sql -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli store.dhwb create
printf '[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store.dhwb table-create Customers
printf '[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store.dhwb table-records Customers insert
```
=== Windows (PowerShell)
<!-- doc-test: group=direct-sql -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli store.dhwb create
'[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' |
  python -m datahorizon.cli store.dhwb table-create Customers
'[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"}]' |
  python -m datahorizon.cli store.dhwb table-records Customers insert
```
:::

Each structured table is a real SQLite table with the same name, so external tools can query `Customers` directly.

## Reading with Standard SQLite Tools

The `sqlite3` command-line shell ships with macOS and most Linux distributions but is not installed on Windows. Python's standard library includes `sqlite3` on every platform, so the PowerShell tab uses a Python one-liner instead:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="requires the sqlite3 command-line shell" -->
```sh
sqlite3 store.dhwb ".tables"
sqlite3 store.dhwb "SELECT Name, Region FROM Customers ORDER BY Name;"
```
=== Windows (PowerShell)
<!-- doc-test: group=direct-sql -->
```powershell
python -c "import sqlite3; db = sqlite3.connect('file:store.dhwb?mode=ro', uri=True); print(db.execute('SELECT Name, Region FROM Customers ORDER BY Name').fetchall()); db.close()"
```
:::

The same read as a short Python script, which works on every platform:

<!-- doc-test: group=direct-sql -->
```python
import sqlite3
from contextlib import closing

with closing(sqlite3.connect("file:store.dhwb?mode=ro", uri=True)) as db:
    tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    print(tables)
    print(db.execute("SELECT Name, Region FROM Customers ORDER BY Name").fetchall())
```

Besides your structured tables, the file contains DataHorizon's own tables (`cells`, `sheets`, `operations`, and tables whose names start with `dh_`). Read them freely, but see the warning [below](#refreshing-after-external-sqlite-edits) before changing them.

## The `direct-sql` CLI Subcommand

`direct-sql` runs one SQL statement directly against the file and prints the rows as JSON. It does not start a DataHorizon service:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=direct-sql -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli --readonly store.dhwb \
  direct-sql "SELECT Name, Region FROM Customers ORDER BY Name"
```
=== Windows (PowerShell)
<!-- doc-test: group=direct-sql -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli --readonly store.dhwb direct-sql "SELECT Name, Region FROM Customers ORDER BY Name"
```
:::

The output is `{"mode": "direct", "handlers": false, "rows": [["Harbor Press", "East"], ["Northwind Studio", "West"]]}`. `"mode": "direct"` and `"handlers": false` record that the statement bypassed managed rules and formulas. `--readonly` opens the file read-only; without it, `direct-sql` can also run `INSERT`, `UPDATE`, `DELETE`, and DDL statements, committed in one transaction.

> [!NOTE]
> `direct-sql` owns its transaction, so it rejects these statements with `UNSUPPORTED_DIRECT_SQL` (exit code `1`):
>
> - transaction control (`BEGIN`, `COMMIT`, `ROLLBACK`)
> - savepoints (`SAVEPOINT`, `RELEASE`)
> - `PRAGMA`, `ATTACH`, and `DETACH`
>
> `VACUUM` is not in that list, but it cannot run inside a transaction. It currently fails with `CLIENT_ERROR` and SQLite's message `cannot VACUUM from within a transaction`. Run `VACUUM`, `PRAGMA`, and the other blocked commands with the `sqlite3` shell or Python's `sqlite3` module instead, ideally while no DataHorizon window or service has the workbook open.

## Refreshing After External SQLite Edits

If the workbook is open in the desktop app while another tool changes the `.dhwb` file:

1. Choose **Edit → Refresh stored data** (`F5` on Windows and Linux, `⌘R` on macOS), or click the same command, **Refresh stored data**, on the **Data** tab of the Command Band.
2. DataHorizon detects that the file changed, reloads the stored values, and recalculates formulas whose inputs changed. It does not run the Python rules that the external edit skipped.
3. If the external edit left structured-table records without a matching parent record, ordinary editing is blocked with `DATA_REPAIR_REQUIRED`. Use [Relationships & Orphan Repair](../relational/relationships-and-integrity.html) to inspect and repair them.

> [!WARNING]
> **Do not change DataHorizon's internal tables** (`cells`, `sheets`, `operations`, and tables whose names start with `dh_`) from an external tool unless you are following the native format specification in `docs/design/`. DataHorizon validates these tables when it opens a file, and unexpected changes can stop the workbook from opening. To change cell values, formulas, or formatting, use the desktop app, CLI, SDK, or REST API.
