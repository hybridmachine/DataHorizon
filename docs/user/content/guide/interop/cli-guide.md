The DataHorizon CLI (`python3 -m datahorizon.cli`) exposes **48 subcommands** emitting structured JSON on `stdout`—designed equally for people at the terminal, shell scripts, CI pipelines, and AI agents.

## Two Operating Modes

### 1. Managed File Mode (Default)
Pass any `.dhwb` file path directly. The CLI spawns a private loopback service, runs your command through the shared REST engine (firing applicable hooks and recording durable receipts), prints JSON, and shuts the service down cleanly:

```sh
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb set A1 "Quarter"
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb set B1 "2026-11-07" --kind date
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb set B2 '=SUM(10, 25.5)'
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb read B2
```

### 2. Attached Service Mode (`--url` + `DATAHORIZON_TOKEN`)
Attach to an already-running local service (for example, one shared with the desktop GUI so CLI actions appear in the GUI's Undo/Redo stack):

```sh
export DATAHORIZON_TOKEN="<token-from-service-stdout>"
PYTHONPATH=service python3 -m datahorizon.cli --url http://127.0.0.1:<PORT> /tmp/demo.dhwb info
```

> [!IMPORTANT]
> `--approve-code` and `--handler` configure an **owned** local service only. When attaching via `--url`, approval and handler policies belong to the operator who launched that service.

## Bulk Scripting with `apply`

Pipe any managed operation JSON object into `apply` on `stdin`:

```sh
printf '{"action":"edit","sheet":"Sheet1","cells":[{"row":1,"col":1,"source":"Item"},{"row":1,"col":2,"source":"Qty"},{"row":2,"col":1,"source":"Pen"},{"row":2,"col":2,"source":"6"}]}' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb apply
```

For large structural edits (`rows_insert`, `rows_delete`, `columns_insert`, `columns_delete`, sheet duplicate/delete), pass `--confirm-large-structure` to approve background execution and clearing session history.

## Common Everyday Recipes

```sh
# Read-only integrity & metadata inspection (never activates code or repairs)
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb inspect

# Run a read-only SQL query and export results to XLSX
printf '{"sql":"SELECT Name, Region FROM Customers"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb query run --export xlsx --output /tmp/customers.xlsx --overwrite

# Render a native chart to SVG
PYTHONPATH=service python3 -m datahorizon.cli /tmp/charts.dhwb charts render CHART_ID --width 800 --height 500 --svg-out /tmp/chart.svg --overwrite

# Merge cells, set tab color, and format whole columns/rows with default styles
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb merge A1:C1 --center
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb sheet-tab-color Sheet1 "#2563EB"
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb set-sheet-styles column A:B --style-json '{"bold":true,"background":"#f1f5f9"}'
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb sheet-styles --sheet Sheet1

# Preview a custom Excel number format without opening a workbook
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb format-preview --code '#,##0.00;[Red](#,##0.00)' --value -1234.5

# Define a native Excel sheet table, a standalone AutoFilter on another range, and check stored calculation status
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb sheet-table-save --sheet Sheet1 --name Sales --range A1:D10
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb auto-filter-set F1:H10 --sheet Sheet1
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb calculation status
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb calculation wait --timeout 5

# Reconcile an operation receipt by ID
PYTHONPATH=service python3 -m datahorizon.cli /tmp/demo.dhwb outcome <operation-uuid>
```

## Diagnostics, Exit Codes & Recovery

- **Structured errors:** Failures print structured JSON diagnostics so scripts can branch deterministically without fragile text scraping.
- **Cleanup separation:** Once a command has a confirmed result, a subsequent cleanup error does **not** erase the result—the CLI returns the original JSON result on `stdout` and emits a separate `CLEANUP_FAILED` diagnostic on `stderr` retaining `operation_id` and `operation_outcome`.
- **Unknown outcomes:** If a mutation reply is interrupted before acknowledgement, the CLI exits nonzero with the `operation_id`. Reconcile with `outcome <operation_id>` before retrying so scripts never double-apply a write.

See the auto-generated [CLI Command Reference](../../reference/cli-reference.html) for every subcommand, flag, and default.
