When a list on a freeform sheet outgrows ad-hoc cells, store it in a **structured table**: a native SQLite table inside the same `.dhwb` workbook. Structured tables have typed columns, optional `required` and `unique` constraints, stable record and column identities, custom indexes, relationships, and read-only SQL queries.

A structured table is different from an **Excel sheet table** (a formatted range on a sheet with structured references, covered in [Tables, AutoFilter, Sort & Filter](@root/guide/spreadsheets/lists-sort-and-filter.html)). Structured tables live outside the sheet grid.

![DataHorizon Table & SQL workbench showing structured tables and SQL query results](@root/assets/img/table-sql-workbench.png)

## Opening the Table & SQL Workbench

Use any of these:

- The **Tables & SQL** side of the `Sheets | Tables & SQL` mode switch in the header strip.
- **Data → Tables and queries…**, or the **Tables and queries…** button on the **Data** Command Band tab.
- A table or saved query in the **Workbook** dock.

The workbench has a **Tables** tab and a **Read-only SQL** tab, and the **Table & SQL** contextual tab appears on the Command Band. Click **Return to sheets** to go back to the grid.

## Creating a Table

### Option 1: Create an empty table

1. On the **Tables** tab, click **Create empty table…**.
2. Enter a table name and define columns. Each column has a type: `text`, `integer`, `number`, `boolean`, `date`, `time`, or `datetime`. Table and column names use ASCII letters, digits, and underscores, start with a letter, and are at most 64 characters.
3. Optionally mark columns **Required** (no `NULL`; empty Text `""` is a value, distinct from `NULL`) or **Unique** (case-sensitive for Text).

### Option 2: Create a table from a sheet selection

1. Select a rectangular range on a worksheet, for example `A1:D4`.
2. Choose **Data → Create table from selection…**. The same command is on the **Insert** and **Data** Command Band tabs.
3. In **Create table from selection**, enter the table name, choose whether **First selected row contains column names**, and pick a **Value conversion**: **Keep strict types** or **Convert using dot decimals and ISO dates**.
4. Review the column names and types, then review the values preview.
5. Click **Apply**. Apply is available only when the preview reports no conversion issues.

The new table receives a snapshot of the evaluated values: formula results become plain values, and the source cells and formulas stay on the sheet unchanged. Creating a table clears Undo/Redo history.

## Example: Customers & Orders

The relational guides share one example. It has two tables:

- `Customers(CustomerId, Name, Region)`
- `Orders(OrderId, CustomerId, Amount, OrderDate)`

The Python SDK and CLI tabs below are independent alternatives. They write different files (`store-sdk.dhwb` and `store-cli.dhwb`), so you can run both. Run the commands from the repository root. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=tables-sdk -->
```python
from datahorizon.client import LocalService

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
```
=== CLI
<!-- doc-test: group=tables-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb create

printf '[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-create Customers

printf '[{"name":"OrderId","type":"integer","required":true,"unique":true},{"name":"CustomerId","type":"integer","required":true},{"name":"Amount","type":"number","required":true},{"name":"OrderDate","type":"date","required":true}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-create Orders

printf '[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"},{"CustomerId":103,"Name":"Summit Supply","Region":"West"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Customers insert

printf '[{"OrderId":1,"CustomerId":101,"Amount":250.0,"OrderDate":"2026-10-28"},{"OrderId":2,"CustomerId":101,"Amount":480.5,"OrderDate":"2026-11-03"},{"OrderId":3,"CustomerId":102,"Amount":125.0,"OrderDate":"2026-11-05"},{"OrderId":4,"CustomerId":103,"Amount":610.0,"OrderDate":"2026-11-12"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Orders insert
```
:::

The other relational guides start with a compact copy of this setup so each page runs on its own.

## Reading Records: Values Are Keyed by Column ID

`read_table` and `table-records … read` return each record's values keyed by **column ID** (a UUID), not by column name. Column IDs stay the same when you rename a column. The response also includes the table's `columns` list, which maps each ID to its name and type. Each record has a stable `row_id` that is independent of display order.

Map IDs to names when you need named fields:

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=tables-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    page = book.read_table("Customers", limit=50)
    names = {column["id"]: column["name"] for column in page["columns"]}
    for record in page["records"]:
        named = {names[column_id]: value for column_id, value in record["values"].items()}
        print(record["row_id"], named)
```
=== CLI
<!-- doc-test: group=tables-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Customers read --limit 50 \
  | python3 -c 'import json, sys
page = json.load(sys.stdin)
names = {c["id"]: c["name"] for c in page["columns"]}
for r in page["records"]:
    print(r["row_id"], {names[k]: v for k, v in r["values"].items()})'
```
:::

When you **write** records (`insert_records`, `update_records`, `table-records … insert|update`), you can key values by column name or column ID.

A read returns at most 256 records and at most 4,096 values per page. Unless you choose `columns`, it returns the first 16 columns. To read the next page of an unsorted read, pass the response's `next_after` value as `after` (CLI: `--after`).

## Browsing, Editing & Exporting Records

The **Tables** tab shows one page of records at a time, with **Previous page** and **Next page**. The row header shows each record's stable ID.

| Button | What it does |
| --- | --- |
| **Sort and filter…** | Sorts the whole table (up to 8 keys) and filters it (up to 8 conditions: `=`, `<>`, `<`, `<=`, `>`, `>=`, `contains`, or `NULL` checks). The order applies to the full table, not only the current page. |
| **Choose displayed columns…** | Chooses which columns the grid shows. |
| **Indexes…** | Lists indexes and offers **Create index…** and **Drop selected user index…**. |
| **Export complete table/filter…** | Exports every record matching the current filter to CSV, XLSX, or ODS, independent of the page shown. |
| **Add record…**, **Edit cell…**, **Delete records…**, **Clear cells…** | Managed record edits. Each edit runs the workbook's table rules. |
| **Copy values**, **Paste values…** | Copies the selected values; pastes clipboard values into the displayed records, starting at the selected cell, after review. |
| **Undo**, **Redo** | Undo or redo the last workbook change. The button text names the step. |

Record edits are undoable. Schema changes (create, drop, column edits, indexes, relationships) clear Undo/Redo.

Exports are limited to 10,000 values (including the header row) and 4 MiB. Integers longer than 15 digits are exported as Text in XLSX and ODS so they keep every digit.

## Indexes

An index speeds up sorting, filtering, and joins on large tables. In the workbench, click **Indexes…**, then **Create index…**. You can also create one with the SDK or CLI.

The `columns` list takes **column IDs**, each with a `direction` of `"asc"` or `"desc"`. Column names are rejected with `INVALID_SCHEMA`. Get column IDs from `tables()` (SDK) or the `tables` command (CLI):

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=tables-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    orders = next(t for t in book.tables()["tables"] if t["name"] == "Orders")
    order_date = next(c["id"] for c in orders["columns"] if c["name"] == "OrderDate")
    book.create_index("Orders", "OrdersByDate", [{"column": order_date, "direction": "asc"}])
    print([index["name"] for index in book.tables()["indexes"]])
```
=== CLI
<!-- doc-test: group=tables-cli -->
```sh
ORDER_DATE=$(PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb tables \
  | python3 -c 'import json, sys
orders = next(t for t in json.load(sys.stdin)["tables"] if t["name"] == "Orders")
print(next(c["id"] for c in orders["columns"] if c["name"] == "OrderDate"))')

printf '{"table":"Orders","columns":[{"column":"%s","direction":"asc"}]}' "$ORDER_DATE" \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-index create OrdersByDate
```
:::

Drop an index with `book.drop_index("OrdersByDate")` or `table-index drop OrdersByDate`. An index that a relationship created can't be dropped on its own (`INDEX_OWNED`); remove the relationship instead.

## Changing Columns

Click **Edit table columns…** to:

- Rename the table or its columns.
- Add columns. New columns start nullable; mark them **Required** after they are filled.
- Remove columns, after an explicit data-loss review.
- Convert column types with **Keep strict types** or **Convert using dot decimals and ISO dates**.
- Add or remove **Required** and **Unique**.

DataHorizon previews the conversion and lists the record IDs of any value that doesn't convert or any duplicate key. **Apply** rebuilds the table in one step. Record IDs and the IDs of retained columns are preserved. Applying clears Undo/Redo.

From the SDK, pass the complete new column list. Retained columns keep their `id`; new columns have no `id`:

<!-- doc-test: group=tables-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    customers = next(t for t in book.tables()["tables"] if t["name"] == "Customers")
    review = book.preview_table_schema("Customers", customers["columns"] + [{"name": "Email", "type": "text"}])
    print(review["can_apply"], review["report"])
    book.alter_table(review)
```

The CLI equivalent is `table-schema TABLE`, which reads `{"columns": [...]}` from standard input and prints the preview. Add `--apply` to apply it. Removed columns must also be listed by ID in `"drop_columns"`.

## Dropping a Table

Click **Drop table…**. Dropping an empty table commits immediately. Dropping a populated table needs explicit data-loss confirmation: `allow_data_loss=True` in the SDK, `--allow-data-loss` in the CLI. Without it, the drop is rejected with `TABLE_NOT_EMPTY`. Charts that use the table as their source are marked broken and listed in the receipt's `broken_charts`.

## More CLI Commands

These continue the CLI example above:

<!-- doc-test: group=tables-cli -->
```sh
# Sorted, filtered page: Amount >= 200, largest first (column IDs again)
AMOUNT=$(PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb tables \
  | python3 -c 'import json, sys
orders = next(t for t in json.load(sys.stdin)["tables"] if t["name"] == "Orders")
print(next(c["id"] for c in orders["columns"] if c["name"] == "Amount"))')
printf '{"sort":[{"column":"%s","direction":"desc"}],"filters":[{"column":"%s","op":"ge","value":200}],"count":true}' "$AMOUNT" "$AMOUNT" \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-browse Orders

# Export the complete table to a CSV file
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-export Orders csv --output orders.csv

# Create a table from a sheet range: preview first, then --apply
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb set A1 Item
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb set B1 Price
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb set A2 Pen
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb set B2 1.25
printf '{"sheet":"Sheet1","r1":1,"c1":1,"r2":2,"c2":2,"header":true}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-from-range Products
printf '{"sheet":"Sheet1","r1":1,"c1":1,"r2":2,"c2":2,"header":true}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-from-range Products --apply

# Drop a populated table
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-drop Products --allow-data-loss
```

| Command | Purpose |
| --- | --- |
| `tables` | List table definitions, column IDs, indexes, relationships, and saved queries. |
| `table-create NAME` | Create a table from a column-definition array on standard input. |
| `table-records TABLE read\|insert\|update\|delete` | Read a page, or edit records from JSON on standard input. |
| `table-browse TABLE` | Read a sorted, filtered, or projected page. Filter operators: `eq`, `ne`, `lt`, `le`, `gt`, `ge`, `contains`, `is_null`, `not_null`. |
| `table-index create\|drop NAME` | Create an index from JSON on standard input, or drop one. |
| `table-schema TABLE [--apply]` | Preview or apply a column change. |
| `table-from-range NAME [--apply]` | Preview or create a table from a sheet range. |
| `table-export TABLE csv\|xlsx\|ods [--output FILE]` | Export the complete table or a filtered scope (`--scope-json`). |
| `table-drop TABLE [--allow-data-loss]` | Drop a table. |

See the [CLI Reference](@root/reference/cli-reference.html) for every flag, and the [Python SDK](@root/guide/python/python-sdk.html) page for the matching SDK methods.
