The **DataHorizon Python SDK** (`service/datahorizon/client.py`) lets external scripts, data pipelines, and AI agents automate workbooks using the exact same managed REST engine as the desktop app—requiring **zero third-party pip dependencies**.

## Quick Example (`LocalService`)

`LocalService` spawns a private, authenticated loopback service in isolated Python mode, yields a `Client`, and shuts the service down cleanly on exit:

```python
from datahorizon.client import LocalService

with LocalService() as client:
    with client.open("/tmp/example.dhwb", create=True) as book:
        book.set(1, 1, "Item")
        book.set(1, 2, "Total")
        book.set(2, 1, "00123", kind="text")
        book.set(2, 2, "=SUM(7, 13.5)")
        rows = book.read(r1=1, c1=1, r2=2, c2=2)
        print(rows)
```

To connect to an already-running local service instead of spawning one:

```python
import os
from datahorizon.client import Client

client = Client("http://127.0.0.1:PORT", os.environ["DATAHORIZON_TOKEN"])
with client.open("/tmp/example.dhwb") as book:
    print(book.info["state"])
```

## Key `WorkbookClient` & `Client` Capabilities

| Area | Representative Methods |
| --- | --- |
| **Cells, Edits & Calculation** | `read()`, `read_styles()`, `set()`, `set_localized()`, `apply()`, `calculate()`, `calculation_status()`, `wait_for_calculation()`, `find()`, `trace()`, `summary()`, `navigate()` |
| **Geometry, Styles & Formats** | `merges()`, `merge_cells()`, `unmerge_cells()`, `get_presentation()`, `set_presentation()`, `set_sheet_properties()`, `sheet_styles()`, `set_sheet_styles()`, `Client.preview_number_format()` |
| **Excel Sheet Tables & AutoFilter** | `sheet_tables()`, `save_sheet_table()`, `delete_sheet_table()`, `set_auto_filter()`, `clear_auto_filter()` |
| **Structured Tables & Relationships** | `tables()`, `create_table()`, `drop_table()`, `preview_table()`, `promote_table()`, `preview_table_schema()`, `alter_table()`, `read_table()`, `insert_records()`, `update_records()`, `delete_records()`, `create_relationship()`, `inspect_relationships()`, `create_index()` |
| **SQL Queries & Views** | `run_query()`, `preview_query()`, `save_query()`, `query_definition()`, `run_saved_query()`, `export_query()` |
| **Charts** | `charts()`, `suggest_chart()`, `create_chart()`, `update_chart()`, `delete_chart()`, `resolve_chart()`, `render_chart()` |
| **Python Code, Names & Macros** | `code()`, `save_module()`, `delete_module()`, `names()`, `save_name()` *(workbook/sheet scope, range/expression/`LAMBDA`)*, `delete_name()`, `save_binding()`, `delete_binding()`, `run_macro()` |
| **Interchange & Jobs** | `Client.prepare_spreadsheet()` / `prepare_spreadsheet_file()` *(with `date_mode`)*, `import_staged()`, `import_prepared()`, `export_spreadsheet()`, `export_spreadsheet_file()`, `create_job()`, `operation_job()`, `outcome()`, `cancel_operation()` |

## Approving & Running Workbook Macros

You can pass reviewed activation keys at startup or dynamically over the private **owner channel**:

```python
import time
from datahorizon.client import LocalService

# Option A: Startup grant
with LocalService(approved_code=[activation_key]) as client, client.open("/tmp/Supplies.dhwb") as book:
    code = book.code()
    receipt = book.run_macro(
        "supplies",
        "restock_pens",
        fingerprint=code["fingerprint"],
        arguments={"extra": 2},
    )
    print(receipt["macro_result"])

# Option B: Dynamic owner-channel grant (no HTTP endpoint can grant approval)
svc = LocalService(owner_channel=True)
with svc as client, client.open("/tmp/Supplies.dhwb") as book:
    code = book.code()
    # Review code["modules"] and code["bindings"] before approving!
    svc.approve(code["activation_key"])
    while not book.code()["approved"]:
        time.sleep(0.02)
    receipt = book.run_macro("supplies", "restock_pens", fingerprint=code["fingerprint"], arguments={"extra": 2})
    print(receipt["macro_result"])
```

## Safe Error Handling & Durable Receipts

Because network or process interruptions can happen right after a write commits on the server, the SDK never silently retries mutations. Instead, it enforces explicit reconciliation:

- **`UnknownOutcome`:** Raised if a mutation's acknowledgement is lost. Carries `err.operation_id` and blocks further writes on that handle until you call `book.outcome(err.operation_id)` to learn whether the operation committed or rolled back.
- **`MetadataRefreshError`:** Raised if the operation receipt confirmed, but refreshing the workbook header afterward failed. Your `err.receipt` remains valid—call `book.refresh()` or `book.outcome(op_id)` to resume.
- **`CleanupError`:** Raised if the body of a `with` block succeeded, then closing the handle or stopping the service failed (`err.body["last_operation"]` preserves your last confirmed receipt).
- **Proxy & redirect safety:** The SDK disables ambient HTTP proxies (`*_proxy`) and rejects HTTP redirects so bearer tokens and workbook data are never forwarded to another endpoint.
