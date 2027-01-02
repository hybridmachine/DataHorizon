The **Python client SDK** (`datahorizon.client`) lets scripts, data pipelines, and AI agents work with workbooks through the same managed service the desktop app uses. Edits made through the SDK run the same calculations and Python rules as desktop edits. The SDK uses only the Python standard library.

Run the examples from the repository root with `PYTHONPATH=service`. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

## Quick Example (`LocalService`)

`LocalService` starts a private, authenticated service on the loopback interface, gives you a `Client`, and stops the service when the `with` block ends. The service runs with the same Python interpreter as your script, in isolated mode (`-I`).

<!-- doc-test: group=sdk-quick -->
```python
from datahorizon.client import LocalService

with LocalService() as client:
    with client.open("example.dhwb", create=True) as book:
        book.set(1, 1, "Item")
        book.set(1, 2, "Total")
        book.set(2, 1, "00123", kind="text")
        book.set(2, 2, "=SUM(7, 13.5)")
        rows = book.read(r1=1, c1=1, r2=2, c2=2)
        for cell in rows["cells"]:
            print(cell["row"], cell["col"], cell["value"])
```

`client.open(path)` expects an existing workbook; pass `create=True` to create one. It also accepts `readonly=True`, and `repair=True` for [relationship repair](@root/guide/relational/relationships-and-integrity.html).

`LocalService` options:

| Option | Effect |
| --- | --- |
| `LocalService(handler="rules.py")` | Activates a trusted [service handler](@root/guide/python/event-rules-and-hooks.html) for this service. |
| `approved_code=[activation_key, …]` | Approves workbook code for this service session (Option A below). |
| `owner_channel=True` | Lets this script approve code later with `svc.approve(key)` (Option B below). |

To connect to a service that is already running, pass its URL and token:

<!-- doc-test: skip reason="requires an already running service and its DATAHORIZON_TOKEN" -->
```python
import os
from datahorizon.client import Client

client = Client("http://127.0.0.1:PORT", os.environ["DATAHORIZON_TOKEN"])
with client.open("example.dhwb") as book:
    print(book.info["state"])
```

## Save a native copy

Use a new path on the service host. The original workbook stays open.
This example continues with the workbook created above.

<!-- doc-test: group=sdk-quick -->
```python
from datahorizon.client import LocalService

with LocalService() as client:
    with client.open("example.dhwb", readonly=True) as book:
        copy = book.snapshot("example-backup.dhwb")
    report = client.inspect_native(copy["path"])
    print(report["sqlite_integrity"], report["inputs"]["complete"])
```

The copy result contains `path` and `outcome`. A snapshot has no receipt. To
stop a long copy from another thread, give it an ID with
`book.snapshot(path, operation_id="…")` and call `book.cancel_operation("…")`.
`CANCELLED` then means that the unfinished file was removed, unless
`destination_requires_inspection` is true. If the SDK raises `SnapshotOutcomeUnknown`, preserve the file and use
`client.inspect_native(error.body["destination"])` to check it. Inspection
checks storage and a bounded set of inputs. Verify that the copy contains
the expected data before relying on it.

For spreadsheet, table and query exports to a local file, catch
`PublishedFileCleanupError` from `datahorizon.client` before a general
`OSError`. The export reached its destination but removing its temporary
link failed. Check `error.body["receipt"]` for the path and byte count
and `error.body["temporary_path"]` for the leftover name. Verify both
files before deciding what to keep. A report or export file has no
workbook operation ID.

## `WorkbookClient` and `Client` Methods

Read methods return the service's JSON as Python dictionaries. Write methods return a receipt with `outcome` and `operation_id`. The [Python SDK reference](@root/reference/python-sdk-reference.html) lists every method with its signature.

| Area | Methods |
| --- | --- |
| **Workbook handle** | `refresh()`, `snapshot()`, `close()`, `info`, `state` |
| **Cells, edits & calculation** | `read()`, `read_styles()`, `set()`, `set_localized()`, `apply()`, `calculate()`, `calculation_status()`, `wait_for_calculation()`, `find()`, `trace()`, `summary()`, `navigate()` |
| **Geometry, styles & formats** | `merges()`, `merge_cells()`, `unmerge_cells()`, `get_presentation()`, `set_presentation()`, `set_sheet_properties()`, `sheet_styles()`, `set_sheet_styles()` |
| **Cell attachments** | `attachments()`, `set_hyperlink()`, `add_comment()`, `set_rich_text()` |
| **Validation and formatting rules** | `validations()`, `set_validation()`, `audit_validations()`, `conditional_formats()`, `set_conditional_format()` |
| **Fixed arrays** | `set_fixed_array()`, `delete_fixed_array()` |
| **Excel sheet tables & AutoFilter** | `sheet_tables()`, `save_sheet_table()`, `delete_sheet_table()`, `set_auto_filter()`, `clear_auto_filter()` |
| **Structured tables** | `tables()`, `create_table()`, `drop_table()`, `preview_table()`, `promote_table()`, `preview_table_schema()`, `alter_table()`, `read_table()`, `insert_records()`, `update_records()`, `delete_records()`, `preview_record_edits()`, `apply_record_preview()`, `create_index()`, `drop_index()`, `export_table()` |
| **Relationships** | `create_relationship()`, `drop_relationship()`, `inspect_relationships()`, `preview_orphan_repair()`, `apply_orphan_repair()` |
| **[Managed SQL changes](../relational/sql-queries-and-views.html#preview-and-apply-a-change)** | `sql_preview()`, `sql_execute()` |
| **[Sheet sources for SQL](../relational/sql-queries-and-views.html#querying-sheet-data)** | `sources()`, `save_source()`, `delete_source()` |
| **[Saved views](../relational/sql-queries-and-views.html#saved-views)** | `views()`, `view_definition()`, `open_view()`, `start_view()`, `export_view()`, `preview_view()`, `save_view()`, `delete_view()`, `restore_view()`, `review_views()`, `view_steps()`, `preview_rows()`, `suggest_joins()`, `check_joins()` |
| **SQL queries & saved definitions** | `run_query()`, `query()` (status, pages, cancel, release), `preview_query()`, `save_query()`, `query_definition()`, `rename_query()`, `delete_query()`, `run_saved_query()`, `export_query()` |
| **Charts** | `charts()`, `suggest_chart()`, `create_chart()`, `update_chart()`, `delete_chart()`, `resolve_chart()`, `render_chart()` |
| **Python code, names & macros** | `code()`, `save_module()`, `delete_module()`, `names()`, `save_name()`, `delete_name()`, `save_binding()`, `delete_binding()`, `run_macro()` |
| **Interchange, jobs & outcomes** | `import_staged()`, `import_prepared()`, `export_spreadsheet()`, `export_spreadsheet_file()`, `create_job()`, `operation_job()`, `operation_status()`, `cancel_operation()`, `outcome()` |
| **`Client` (no workbook needed)** | `open()`, `capabilities()`, `functions()`, `inspect_native()`, `convert_value()`, `preview_number_format()`, `prepare_csv()`, `prepare_spreadsheet()`, `prepare_spreadsheet_file()` |

Structured-table reads return values keyed by column ID; see [Structured Tables & Records](@root/guide/relational/structured-tables.html). Query jobs run in the background; see [SQL Queries & Saved Views](@root/guide/relational/sql-queries-and-views.html) for polling and page reads.

## Approving & Running Workbook Macros

Workbook code runs only after its activation key is approved for the service session. You can approve it when the service starts (Option A), or while it runs over a private owner channel (Option B). No REST endpoint or request field can approve code.

These examples use the Supplies workbook from [Python Workspace & Macros](@root/guide/python/python-workspace.html). Create it first:

<!-- doc-test: group=sdk-approve -->
```sh
PYTHONPATH=service python3 examples/supplies_workspace.py create Supplies.dhwb
```

### Option A: approve at startup

Read the code and its activation key without running anything, review it, then start a service that approves that key:

<!-- doc-test: group=sdk-approve -->
```python
from datahorizon.client import LocalService

# 1. Inspect the stored code. Opening and reading never runs it.
with LocalService() as client, client.open("Supplies.dhwb") as book:
    code = book.code()
    for module in code["modules"]:
        print("module", module["name"])
        print(module["source"])
    for rule in code["bindings"]:
        print("rule", rule["event"], rule["reference"], "->", rule["module"] + "." + rule["function"])
    activation_key = code["activation_key"]

# 2. After reviewing it, start a service that approves exactly this code.
with LocalService(approved_code=[activation_key]) as client, client.open("Supplies.dhwb") as book:
    code = book.code()
    receipt = book.run_macro(
        "supplies",
        "restock_pens",
        fingerprint=code["fingerprint"],
        arguments={"extra": 2},
    )
    print(receipt["macro_result"], receipt["macro"]["logs"])
```

If the code changes after you read the key, the key no longer matches and `run_macro` fails with `CODE_NOT_APPROVED`. A fingerprint that no longer matches the stored code fails with `CODE_CHANGED`.

### Option B: approve over the owner channel

<!-- doc-test: group=sdk-approve -->
```python
import time
from datahorizon.client import LocalService

svc = LocalService(owner_channel=True)
with svc as client, client.open("Supplies.dhwb") as book:
    code = book.code()
    # Review code["modules"] and code["bindings"] before approving.
    svc.approve(code["activation_key"])
    while not book.code()["approved"]:
        time.sleep(0.02)
    receipt = book.run_macro("supplies", "restock_pens", fingerprint=code["fingerprint"], arguments={"extra": 2})
    print(receipt["macro_result"])
```

A failed macro raises `APIError`. Its `body` holds the error `code` (for example `MACRO_FAILED`, `MACRO_CONTEXT`, or `MACRO_TIMEOUT`) and a `macro` object with the traceback and printed output. See the [Python API reference](@root/reference/python-api.html) for the macro error codes.

## Error Handling & Receipts

A network or process failure can happen just after the service commits a write. The SDK never retries a write on its own; it tells you when the outcome is unknown:

- **`APIError`:** the service rejected or rolled back the request. `err.status` is the HTTP status and `err.body` holds `code`, `message`, and `outcome`. See [Error Codes](@root/reference/error-codes.html).
- **`UnknownOutcome`:** the acknowledgement of a write was lost. It carries `err.operation_id`, and further writes on that handle are blocked until you call `book.outcome(err.operation_id)` to learn whether the write committed or rolled back.
- **`MetadataRefreshError`:** the write's receipt confirmed the outcome, but refreshing the workbook information afterwards failed. `err.receipt` is valid; call `book.refresh()` to continue.
- **`CleanupError`:** the `with` block's body succeeded, but closing the handle or stopping the service failed. `err.body["last_operation"]` keeps the last confirmed receipt.
- **Proxies and redirects:** the SDK ignores `*_proxy` environment variables and rejects HTTP redirects, so the token and workbook data go only to the service you named.
