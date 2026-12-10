A relationship links a column in a child table to a unique key in a parent table, so a managed edit can't leave an order pointing at a customer that doesn't exist. If a tool outside DataHorizon creates such orphan records, DataHorizon refuses ordinary access to the workbook until you repair them through a restricted, reviewed repair path.

## Defining a Relationship

A relationship connects a child column to a parent column:

- **Parent key:** a **Required** and **Unique** column.
- **Same type:** the child and parent columns have the same type, for example `integer` → `integer`.
- **Restrict:** deleting a parent record, or changing its key, is rejected while child records refer to it. Child records with a `NULL` key are allowed.
- **Not supported:** self-references and cycles. To rebuild a parent table (for example, to change its columns), remove its incoming relationships first.

Creating a relationship rebuilds the child table and adds a supporting index that the relationship owns. It's rejected if the child table already contains orphan keys. Creating or removing a relationship clears Undo/Redo.

In the desktop app, open the **Tables & SQL** workbench and click **Relationships…**, then **Create relationship…**. Choose the **Parent required UNIQUE key** and the **Child key (same type)**, and apply. **Remove selected relationship…** removes a relationship and its index and keeps the records.

### From the SDK or CLI

These examples use the Customers & Orders tables from [Structured Tables & Records](@root/guide/relational/structured-tables.html). Each tab starts with a compact copy of that setup, in its own file. Run the commands from the repository root. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=rel-sdk -->
```python
from datahorizon.client import LocalService

# Setup: the Customers & Orders example
with LocalService() as client, client.open("store-sdk.dhwb", create=True) as book:
    book.create_table("Customers", [
        {"name": "CustomerId", "type": "integer", "required": True, "unique": True},
        {"name": "Name", "type": "text", "required": True},
        {"name": "Region", "type": "text"},
    ])
    book.create_table("Orders", [
        {"name": "OrderId", "type": "integer", "required": True, "unique": True},
        {"name": "CustomerId", "type": "integer", "required": True},
        {"name": "Amount", "type": "number", "required": True},
        {"name": "OrderDate", "type": "date", "required": True},
    ])
    book.insert_records("Customers", [
        {"CustomerId": 101, "Name": "Northwind Studio", "Region": "West"},
        {"CustomerId": 102, "Name": "Harbor Press", "Region": "East"},
        {"CustomerId": 103, "Name": "Summit Supply", "Region": "West"},
    ])
    book.insert_records("Orders", [
        {"OrderId": 1, "CustomerId": 101, "Amount": 250.0, "OrderDate": "2026-10-28"},
        {"OrderId": 2, "CustomerId": 101, "Amount": 480.5, "OrderDate": "2026-11-03"},
        {"OrderId": 3, "CustomerId": 102, "Amount": 125.0, "OrderDate": "2026-11-05"},
        {"OrderId": 4, "CustomerId": 103, "Amount": 610.0, "OrderDate": "2026-11-12"},
    ])

    # Create the relationship and check the workbook
    book.create_relationship(
        "OrdersByCustomer",
        parent_table="Customers",
        parent_column="CustomerId",
        child_table="Orders",
        child_column="CustomerId",
    )
    report = book.inspect_relationships()
    print(len(report["relationships"]), "relationship,", len(report["orphans"]), "orphans")
```
=== CLI
<!-- doc-test: group=rel-cli -->
```sh
# Setup: the Customers & Orders example
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb create
printf '[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-create Customers
printf '[{"name":"OrderId","type":"integer","required":true,"unique":true},{"name":"CustomerId","type":"integer","required":true},{"name":"Amount","type":"number","required":true},{"name":"OrderDate","type":"date","required":true}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-create Orders
printf '[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"},{"CustomerId":103,"Name":"Summit Supply","Region":"West"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Customers insert
printf '[{"OrderId":1,"CustomerId":101,"Amount":250.0,"OrderDate":"2026-10-28"},{"OrderId":2,"CustomerId":101,"Amount":480.5,"OrderDate":"2026-11-03"},{"OrderId":3,"CustomerId":102,"Amount":125.0,"OrderDate":"2026-11-05"},{"OrderId":4,"CustomerId":103,"Amount":610.0,"OrderDate":"2026-11-12"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Orders insert

# Create the relationship. The name is a positional argument;
# the JSON on standard input must not contain "name".
printf '{"parent_table":"Customers","parent_column":"CustomerId","child_table":"Orders","child_column":"CustomerId"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb relationship create OrdersByCustomer

PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb relationship inspect
```
:::

Remove a relationship with `book.drop_relationship("OrdersByCustomer")` or `relationship drop OrdersByCustomer`.

## Repairing Orphans After a Direct SQLite Edit

[Direct SQLite access](@root/guide/interop/direct-sqlite-access.html) is an intentional capability: an external tool can change a `.dhwb` file without DataHorizon's checks. If that tool deletes a parent record, or inserts a child record whose key has no parent, the workbook now contains **orphans**. Repair does not replay skipped Python handlers; see [How DataHorizon Works](@root/quick-start/core-concepts.html) for the managed and direct access rules.

### 1. Ordinary opens are rejected

Once orphans exist, every ordinary managed open of the workbook fails with `DATA_REPAIR_REQUIRED`. This continues the examples above:

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=rel-sdk -->
```python
import sqlite3
from contextlib import closing
from datahorizon.client import APIError, LocalService

# An external tool inserts an order for customer 999, which doesn't exist.
with closing(sqlite3.connect("store-sdk.dhwb")) as db, db:
    db.execute("INSERT INTO Orders (OrderId, CustomerId, Amount, OrderDate) VALUES (5, 999, 75.0, '2026-11-20')")

with LocalService() as client:
    try:
        client.open("store-sdk.dhwb")
    except APIError as error:
        print(error.body["code"], "-", error.body["message"])
```
=== CLI
<!-- doc-test: group=rel-cli -->
```sh
# An external tool inserts an order for customer 999, which doesn't exist.
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb direct-sql \
  "INSERT INTO Orders (OrderId, CustomerId, Amount, OrderDate) VALUES (5, 999, 75.0, '2026-11-20')"
```

An ordinary open now fails with `DATA_REPAIR_REQUIRED` (exit code 1):

<!-- doc-test: group=rel-cli expect=1 expect-code=DATA_REPAIR_REQUIRED -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb relationship inspect
```
:::

### 2. Open for repair and inspect

A **repair handle** is a restricted way to open the workbook: it admits only reviewed orphan fixes. Sheets and other edits are unavailable through it.

- **Desktop:** choose **File → Open for relationship repair…** and select the workbook. The storage badge shows **SQLite · Repair**. In the **Tables & SQL** workbench, click **Inspect relationship violations…** to list each orphan record and its key.
- **SDK:** `client.open(path, repair=True)`.
- **CLI:** put `--repair` before the file name.

### 3. Preview and apply a repair

There are two repair modes:

- **`update`** replaces the orphan child key with a valid parent key. It changes only the relationship's child column.
- **`delete`** deletes the orphan child records.

Every target must be a current orphan of the chosen relationship (otherwise `REPAIR_SCOPE`), and the repair must leave no orphans in any relationship (otherwise `REPAIR_INCOMPLETE`). A preview returns a review digest; applying with a stale digest is rejected. Required workbook rules still run. Applying clears Undo/Redo.

In the desktop **Stored relationship violations** dialog, select an orphan, then click **Review keys for selected relationship…** (update) or **Delete its orphan records…** (delete). Review the values and apply. When the repair is done, reopen the workbook normally with **File → Open…**.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=rel-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb", repair=True) as book:
    for orphan in book.inspect_relationships()["orphans"]:
        print("record", orphan["row_id"], "has missing key", orphan["key_preview"])

    # Preview a delete (not applied here)
    print(book.preview_orphan_repair("OrdersByCustomer", "delete", record_ids=["5"])["can_apply"])

    # Preview and apply an update: reassign record 5 to customer 102
    review = book.preview_orphan_repair(
        "OrdersByCustomer", "update",
        edits=[{"row_id": "5", "values": {"CustomerId": 102}}],
    )
    book.apply_orphan_repair(review)

# The workbook opens normally again
with LocalService() as client, client.open("store-sdk.dhwb") as book:
    print(len(book.inspect_relationships()["orphans"]), "orphans")
```
=== CLI
<!-- doc-test: group=rel-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli --repair store-cli.dhwb relationship inspect

# Preview a delete (not applied here)
printf '{"mode":"delete","record_ids":["5"]}' \
  | PYTHONPATH=service python3 -m datahorizon.cli --repair store-cli.dhwb relationship repair OrdersByCustomer

# Preview, then apply, an update that reassigns record 5 to customer 102
printf '{"mode":"update","edits":[{"row_id":"5","values":{"CustomerId":102}}]}' \
  | PYTHONPATH=service python3 -m datahorizon.cli --repair store-cli.dhwb relationship repair OrdersByCustomer
printf '{"mode":"update","edits":[{"row_id":"5","values":{"CustomerId":102}}]}' \
  | PYTHONPATH=service python3 -m datahorizon.cli --repair store-cli.dhwb relationship repair OrdersByCustomer --apply

# The workbook opens normally again
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb relationship inspect
```
:::

With `--apply`, the CLI previews and applies in one command, so review the preview output first.

For the error codes on this page, see the [Error Codes](@root/reference/error-codes.html) reference.
