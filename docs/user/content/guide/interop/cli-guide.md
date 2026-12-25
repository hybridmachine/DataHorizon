Use the DataHorizon CLI to do from a terminal, a script, or a CI job what you do in the desktop app: create workbooks, enter values and formulas, apply many edits at once, import and export Excel and ODS files, query structured tables, apply SQL changes, and check what happened to a write. The CLI goes through the same managed engine as the desktop app, so Python rules, formulas, and Undo history behave the same way. Many guide pages also show the CLI command for the task they describe.

Most commands print one JSON result on `stdout`. Spreadsheet import and export print a conversion report and a summary. Use `--report-json` for a report file that a script can read. Errors print a JSON object on `stderr` and set a non-zero [exit code](#exit-codes). The CLI currently has {{count:cli_commands}} subcommands. The [CLI Reference](../../reference/cli-reference.html) lists every subcommand, flag, and default.

## Running the CLI

Run the CLI from the repository root with Python 3.11 or newer. Workbook paths are relative to the current directory, so `demo.dhwb` below is created in the repository root.

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=cli-basics -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb set A1 "Quarter"
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb set B1 "2026-11-07" --kind date
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb set B2 '=SUM(10, 25.5)'
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb read B2
```
=== Windows (PowerShell)
<!-- doc-test: group=cli-basics -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli demo.dhwb create
python -m datahorizon.cli demo.dhwb set A1 "Quarter"
python -m datahorizon.cli demo.dhwb set B1 "2026-11-07" --kind date
python -m datahorizon.cli demo.dhwb set B2 "=SUM(10, 25.5)"
python -m datahorizon.cli demo.dhwb read B2
```
:::

The `read` result reports the stored `source` (`=SUM(10, 25.5)`), the calculated `value` (`35.5`), and the `display` text.

> [!TIP]
> **On Windows**, run `python` or `py -3` rather than `python3`: `python3` can resolve to the Microsoft Store alias, which opens the Store instead of running Python. `$env:PYTHONPATH = "service"` lasts for the current PowerShell session. Windows PowerShell 5.1 removes the double quotes inside single-quoted JSON arguments such as `--style-json '{"bold":true}'`; pipe JSON on standard input instead (as the examples on this page do), or use PowerShell 7 (`pwsh`).

> [!NOTE]
> In Git Bash on Windows, a `/tmp/...` argument is rewritten to your `%TEMP%` folder, but the same `/tmp/...` text inside JSON or Python code means `C:\tmp\...`. Use relative workbook paths such as `demo.dhwb` so every shell and the Python SDK refer to the same file.

## CLI Cheat Sheet by Task

| Task | Command (after `python3 -m datahorizon.cli <workbook>`) |
| --- | --- |
| Create a new workbook | `create` |
| Show workbook state, sheets, and format version | `info` |
| Enter a value or formula | `set A1 "Quarter"`, `set B2 '=SUM(10, 25.5)'` |
| Read a cell | `read B2` |
| Apply many cell edits in one step | `apply` (operation JSON on stdin) |
| Check a file without changing it | `inspect` |
| Save a native copy to a new file | `snapshot backup.dhwb` |
| Import a whole `.xlsx` / `.ods` file | `import-spreadsheet input.xlsx --yes` |
| Export the whole workbook | `export-spreadsheet output.xlsx` |
| Merge cells, freeze panes, set sizes | `merge`, `unmerge`, `sheet-freeze`, `sheet-dimensions` |
| Hide, unhide, or color sheet tabs | `sheet-hide`, `sheet-unhide`, `sheet-tab-color` |
| Default row and column styles | `set-sheet-styles`, `sheet-styles` |
| Defined names | `names read`, `names save`, `names delete` |
| Excel sheet tables and AutoFilter | `sheet-table-save`, `sheet-tables`, `auto-filter-set`, `auto-filter-clear` |
| Structured tables and records | `tables`, `table-create`, `table-records`, `table-export` |
| Read-only SQL and saved query definitions | `query run`, `view` |
| [Preview and apply a SQL change](../relational/sql-queries-and-views.html#preview-and-apply-a-change) | `sql exec --sql SQL --dry-run --json`, then `sql exec --sql SQL --review-digest DIGEST --json` |
| Charts | `charts list`, `charts suggest`, `charts render` |
| Wait for calculation | `calculation status`, `calculation wait` |
| Check what happened to a write | `outcome <operation-id>`, `operation-status <operation-id>` |
| Query the SQLite file directly (no rules or formulas) | `direct-sql "SELECT …"` |

## Two Ways to Run Commands

### Managed file mode (default)

Pass a `.dhwb` path, as in the examples above. Each command starts a private local service, runs through the managed engine (including applicable Python rules and durable operation receipts), prints JSON, and stops the service.

### Attached service mode (`--url`)

Attach to a service that is already running, for example one shared with the desktop app so CLI edits appear in the same Undo history. Start the service as described in the [REST API guide](rest-api-guide.html#launching-the-service), then pass its URL and token:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="needs a running service and its token" -->
```sh
export DATAHORIZON_TOKEN="<token from the service startup line>"
PYTHONPATH=service python3 -m datahorizon.cli --url http://127.0.0.1:8765 demo.dhwb info
```
=== Windows (PowerShell)
<!-- doc-test: skip reason="needs a running service and its token" -->
```powershell
$env:PYTHONPATH = "service"
$env:DATAHORIZON_TOKEN = "<token from the service startup line>"
python -m datahorizon.cli --url http://127.0.0.1:8765 demo.dhwb info
```
:::

Replace `8765` with the port in the service's startup line. `--url` requires the `DATAHORIZON_TOKEN` environment variable. If it is missing, the CLI currently reports only `{"code": "CLIENT_ERROR", "message": "'DATAHORIZON_TOKEN'", …}`; set the variable and run the command again.

> [!IMPORTANT]
> `--approve-code` and `--handler` configure a service that the CLI starts itself. With `--url`, code approval and handlers belong to whoever started that service.

## Applying Many Edits with `apply`

Pipe one managed operation JSON object into `apply`. This example continues in `demo.dhwb` from [Running the CLI](#running-the-cli):

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=cli-basics -->
```sh
printf '{"action":"edit","sheet":"Sheet1","cells":[{"row":1,"col":1,"source":"Item"},{"row":1,"col":2,"source":"Qty"},{"row":2,"col":1,"source":"Pen"},{"row":2,"col":2,"source":"6"}]}' \
  | PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb apply
```
=== Windows (PowerShell)
<!-- doc-test: group=cli-basics -->
```powershell
$env:PYTHONPATH = "service"
'{"action":"edit","sheet":"Sheet1","cells":[{"row":1,"col":1,"source":"Item"},{"row":1,"col":2,"source":"Qty"},{"row":2,"col":1,"source":"Pen"},{"row":2,"col":2,"source":"6"}]}' |
  python -m datahorizon.cli demo.dhwb apply
```
:::

An ordinary operation can change up to 10,000 cells. Row, column, and sheet structure changes clear Undo and Redo, except on a sheet that a SQL source reads. Structure changes too large for one ordinary operation run in the background; the CLI rejects them with `LARGE_STRUCTURE_CONFIRMATION_REQUIRED` until you add `--confirm-large-structure`.

## Everyday Recipes

These recipes continue in `demo.dhwb`.

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=cli-basics -->
```sh
# Add a title in A4, then merge A4:C4 and center it
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb set A4 "Supplies summary"
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb merge A4:C4 --center

# Tab color, bold default style for columns A:B, frozen header row, wider column A
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb sheet-tab-color Sheet1 "#2563EB"
printf '{"bold":true,"background":"#f1f5f9"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb set-sheet-styles column A:B
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb sheet-freeze --rows 1
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb sheet-dimensions --column-width A:160

# Turn A1:B2 into an Excel sheet table and add an AutoFilter to F1:H10
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb sheet-table-save --sheet Sheet1 --name Sales --range A1:B2
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb auto-filter-set F1:H10 --sheet Sheet1

# Check calculation, and inspect the file without changing it
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb calculation wait --timeout 5
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb inspect
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb snapshot backup.dhwb
PYTHONPATH=service python3 -m datahorizon.cli backup.dhwb inspect
```
=== Windows (PowerShell)
<!-- doc-test: group=cli-basics -->
```powershell
$env:PYTHONPATH = "service"
# Add a title in A4, then merge A4:C4 and center it
python -m datahorizon.cli demo.dhwb set A4 "Supplies summary"
python -m datahorizon.cli demo.dhwb merge A4:C4 --center

# Tab color, bold default style for columns A:B, frozen header row, wider column A
python -m datahorizon.cli demo.dhwb sheet-tab-color Sheet1 "#2563EB"
'{"bold":true,"background":"#f1f5f9"}' | python -m datahorizon.cli demo.dhwb set-sheet-styles column A:B
python -m datahorizon.cli demo.dhwb sheet-freeze --rows 1
python -m datahorizon.cli demo.dhwb sheet-dimensions --column-width A:160

# Turn A1:B2 into an Excel sheet table and add an AutoFilter to F1:H10
python -m datahorizon.cli demo.dhwb sheet-table-save --sheet Sheet1 --name Sales --range A1:B2
python -m datahorizon.cli demo.dhwb auto-filter-set F1:H10 --sheet Sheet1

# Check calculation, and inspect the file without changing it
python -m datahorizon.cli demo.dhwb calculation wait --timeout 5
python -m datahorizon.cli demo.dhwb inspect
python -m datahorizon.cli demo.dhwb snapshot backup.dhwb
python -m datahorizon.cli backup.dhwb inspect
```
:::

> [!NOTE]
> `merge` keeps only the top-left cell's content. If other cells in the range hold data, the merge is rolled back with `MERGE_DISCARD_REQUIRED` and lists the cells it would discard. Rerun with `--confirm-discard` only if you want that data removed.

The `snapshot` command copies the stored workbook, including formulas, code
and native metadata. It opens the source read-only in managed file mode.
With `--url`, choose a destination on the service host and use `--readonly`
if the service already has the source open read-only. Existing files are
never replaced. If a response is lost, preserve the destination and use
`inspect` before deciding whether to make another copy at a new path.

### Previewing a number format

`format-preview` checks an Excel custom number format against a sample value:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=cli-format -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli any-name.dhwb format-preview --code '#,##0.00;[Red](#,##0.00)' --value -1234.5
```
=== Windows (PowerShell)
<!-- doc-test: group=cli-format -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli any-name.dhwb format-preview --code '#,##0.00;[Red](#,##0.00)' --value -1234.5
```
:::

The result shows `"display": "(1,234.50)"` and `"text_color": "#ff0000"`. The CLI requires a workbook path before every subcommand, but `format-preview` never opens or creates it, so any placeholder name works.

### Running a read-only SQL query

SQL queries read [structured tables](../relational/structured-tables.html), not sheet cells. This recipe creates a small `Customers` table in `store.dhwb` and exports a query result to XLSX:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=cli-query -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli store.dhwb create
printf '[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store.dhwb table-create Customers
printf '[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store.dhwb table-records Customers insert
printf '{"sql":"SELECT Name, Region FROM Customers ORDER BY Name"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store.dhwb query run --export xlsx --output customers.xlsx --overwrite
```
=== Windows (PowerShell)
<!-- doc-test: group=cli-query -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli store.dhwb create
'[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' |
  python -m datahorizon.cli store.dhwb table-create Customers
'[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"}]' |
  python -m datahorizon.cli store.dhwb table-records Customers insert
'{"sql":"SELECT Name, Region FROM Customers ORDER BY Name"}' |
  python -m datahorizon.cli store.dhwb query run --export xlsx --output customers.xlsx --overwrite
```
:::

Without `--export`, `query run` prints every result row in the JSON output.

### Checking what happened to a write

Every write returns an `operation_id`. Look it up later with `outcome`, or with `operation-status` for a large background structural edit:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=cli-query -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli store.dhwb set A1 "Checked" > receipt.json
OPERATION_ID=$(python3 -c "import json; print(json.load(open('receipt.json'))['operation_id'])")
PYTHONPATH=service python3 -m datahorizon.cli store.dhwb outcome "$OPERATION_ID"
PYTHONPATH=service python3 -m datahorizon.cli store.dhwb operation-status "$OPERATION_ID"
```
=== Windows (PowerShell)
<!-- doc-test: group=cli-query -->
```powershell
$env:PYTHONPATH = "service"
$receipt = python -m datahorizon.cli store.dhwb set A1 "Checked" | ConvertFrom-Json
python -m datahorizon.cli store.dhwb outcome $receipt.operation_id
python -m datahorizon.cli store.dhwb operation-status $receipt.operation_id
```
:::

See [Recovery, Receipts & Reliability](recovery-and-reliability.html#durable-operation-receipts-unknown-outcomes) for how to act on each outcome.

## Exit Codes

**SQL changes** use distinct exit codes. For `sql exec`, `0` means the preview permits Apply or the change committed, `1` means a client or service error, `2` means invalid input or rejection, `3` means rollback, `4` means stale data or review, and `5` means an unknown outcome. For `5`, check the operation ID with `outcome` before retrying. Use `--json` for the full preview or receipt.

The following table covers other commands.

| Exit code | Meaning | Where the details are |
| --- | --- | --- |
| `0` | Success. | Result on `stdout`. |
| `1` | The request was rejected, rolled back, or its outcome is unknown, or the CLI itself failed (for example `NOT_FOUND`, `STALE_STATE`, `OUTCOME_UNKNOWN`, `CLIENT_ERROR`). | One JSON object on `stderr` with `code`, `message`, and `outcome`. |
| `2` | Confirmation required: `import-spreadsheet` without `--yes` and with nothing to read on standard input (`CONFIRMATION_REQUIRED`). Also used by `argparse` for usage errors such as a missing argument. | JSON on `stderr`, or the usage message. |
| `128+N` | Interrupted by signal `N`, for example `143` for `SIGTERM`. | — |

> [!WARNING]
> **Known exception:** `query run` with SQL that passes the read-only check but fails while running (for example a missing table or column) exits `0`. Its `stdout` JSON has `"status": "failed"` and an `error` object such as `{"code": "QUERY_FAILED", …}`. Check `status` in scripts. SQL that is not a single read-only `SELECT` is rejected before it runs (`SQL_DENIED`, exit `1`).

Other diagnostics:

- **Error codes:** The [Error Codes](../../reference/error-codes.html) reference explains each `code` and what to do about it. Codes produced only by the CLI include `CLIENT_ERROR` (a local problem such as a missing file or environment variable), `INVALID_ADDRESS` (a malformed cell address), `CONFIRMATION_REQUIRED`, and `DECLINED` (you answered no to the import prompt).
- **Cleanup failures:** If a command succeeds but stopping its private service fails, the CLI still prints the result on `stdout`, exits `0`, and writes a separate `CLEANUP_FAILED` diagnostic on `stderr` that keeps the `operation_id` and `operation_outcome`.
- **An export file can be complete even after exit code 1.** Check for `outcome: committed` and the file `path` before retrying. `EXPORT_REPORT_FAILED` identifies the separate report path. `OUTPUT_FAILED` means the CLI could not print the result and can include a second failure under `report_error`. `EXPORT_FOLLOWUP_FAILED` identifies a later problem such as releasing a query. The file receipt includes its size in bytes. For a whole-workbook export it also includes a SHA-256 checksum.
- **Unknown outcomes:** If the reply to a write is lost, the CLI exits `1` with `OUTCOME_UNKNOWN` and the `operation_id`. Run `outcome <operation-id>` before retrying, so the write is not applied twice.
