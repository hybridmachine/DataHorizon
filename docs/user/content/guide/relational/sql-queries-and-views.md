Use **Run / Refresh** to read a structured table or **Run as Change…** to [review and apply a SQL change](#changing-records-with-sql). Both work in the **Read-only SQL** tab of **Tables & SQL**.

Run read-only SQLite `SELECT` queries, including CTEs (`WITH`), joins, aggregates, window functions, and typed named parameters, over the structured tables in a workbook. Each query runs as a cancellable background job on a private snapshot of the workbook, so a long query doesn't block edits and never sees an uncommitted change.

> [!IMPORTANT]
> **Queries see only structured tables.** A query can read the [structured tables](@root/guide/relational/structured-tables.html) registered in the workbook (their columns and the `_dh_row_id` record ID). It can't read sheet cells, Excel sheet tables, or DataHorizon's internal `dh_*` metadata tables. Referring to anything else fails with `SQL_DENIED`. To query a sheet range, first turn it into a structured table with **Data → Create table from selection…**.

## Running a Query in the Desktop App

1. Open the **Tables & SQL** workbench and switch to the **Read-only SQL** tab.
2. Write one `SELECT` or `WITH … SELECT` statement. Double-click a table or column in the **SQL schema — double-click to insert** tree to insert its name at the cursor.

```sql
SELECT
    c.Name,
    c.Region,
    COUNT(o.OrderId) AS OrderCount,
    ROUND(SUM(o.Amount), 2) AS TotalRevenue
FROM Customers c
JOIN Orders o ON o.CustomerId = c.CustomerId
WHERE o.OrderDate >= :since_date
GROUP BY c.Name, c.Region
ORDER BY TotalRevenue DESC
```

3. Declare each named parameter in the parameter table: **Name after colon** (`since_date`), **Type** (`date`), and whether it **Allow NULL**. Use **Add parameter** and **Remove parameter** to change the list.
4. Click **Run / Refresh**, or press <kbd>Ctrl+Enter</kbd> (<kbd>⌘Return</kbd> on macOS). Enter the parameter values in **Review bound SQL parameters** (for example `2026-11-01`). Values are bound separately from the SQL text: numbers use dot decimals, dates and times use ISO text, and `NULL` is explicit.
5. Page through the result with **Previous page** and **Next page**.

The result is a read-only, frozen copy. Column aliases don't imply a type, duplicate column labels are kept in order, and integers too large for a double are returned exactly as tagged decimal text.

| Control | What it does |
| --- | --- |
| **Displayed columns…** | Chooses which result columns the grid shows. |
| **Copy selected values** | Copies the selected result values. |
| **Export complete result…** | Exports the whole result to CSV, XLSX, or ODS, independent of the page shown. |
| **Cancel / Discard result** | Cancels a running query or discards the finished result. |
| **Refresh stored data** | Reloads stored data after an external change. Run the query again to see it. |

The tables use the Customers & Orders example from [Structured Tables & Records](@root/guide/relational/structured-tables.html).

## Changing Records with SQL

In the [Customers & Orders example](#sdk-cli-examples), order 3 has an amount of 125. To correct that amount in the desktop app, open the workbook for editing and enter this statement in **Tables & SQL → Read-only SQL**. Remove unused parameter declarations first.

```sql
UPDATE Orders SET Amount = 130 WHERE OrderId = 3 RETURNING OrderId, Amount
```

1. Choose **Run as Change…**. Check that the preview shows one updated row and that the amount changes from 125 to 130. **Cancel** leaves the workbook unchanged.
2. Choose **Apply Change**. The result grid shows order 3 and its new amount. Use **Undo** in the same session to restore 125.

The preview rolls back the statement and skips Python rules. Apply runs the statement and applicable rules in one transaction. A failing required rule rolls back the change. If the data or statement changed since review, refresh and preview again.

You can apply one `INSERT` with an explicit column list, `UPDATE` or `DELETE` to a registered structured table. Supported forms include `WITH`, `INSERT … SELECT`, `ON CONFLICT DO UPDATE` or `DO NOTHING`, and `INSERT OR REPLACE` or `UPDATE OR REPLACE`. Use the table editor for schema changes. Record IDs are read-only. DataHorizon owns the transaction.

The service captures up to 10,000 row changes and 4 MiB before combining repeated changes. Exceeding either limit rolls back the statement. `RETURNING` output has separate limits of 256 columns, 1,000 rows and 1 MiB. Check `returning.truncated` in the receipt. The number of rows shown can be smaller than the number changed.

## Query Rules and Limits

| Rule | Detail |
| --- | --- |
| Statement | One `SELECT`, or `WITH … SELECT`. Anything else fails with `SQL_DENIED`. |
| Writes | Use [Run as Change…](#changing-records-with-sql) for changes. Saved definitions and query jobs only read data. |
| Parameters | `:name` only (ASCII letters, digits, and underscores, starting with a letter). `?`, `@name`, and `$name` are rejected. At most 64 parameters. Each one is declared with a type, and every declared parameter needs a value. |
| SQL size | At most 64 KiB (65,536 bytes) of UTF-8. |
| Functions | An allowlist: core scalar and aggregate functions (`abs`, `coalesce`, `count`, `ifnull`, `iif`, `instr`, `length`, `lower`, `upper`, `max`, `min`, `round`, `substr`, `sum`, `total`, `trim`, `replace`, `printf`/`format`, `hex`, `unhex`, `typeof`, …), date and time functions (`date`, `time`, `datetime`, `julianday`, `strftime`, `unixepoch`, `timediff`), JSON functions (`json`, `json_extract`, `json_object`, `json_array`, `json_group_array`, …), and window functions (`row_number`, `rank`, `dense_rank`, `lag`, `lead`, `first_value`, `ntile`, …). Other functions, including `random()` and `randomblob()`, fail with `SQL_DENIED`. |
| BLOB values | A result can't contain BLOB values (`QUERY_VALUE`). Convert them in SQL, for example with `hex()`. On Windows, this preview can report the failure as `QUERY_STORAGE_FAILED` instead. |
| Result size | At most 100,000 rows, 1,000,000 values, and 64 MiB of result storage (`QUERY_LIMIT`). Text values are at most 64 KiB each. |
| Time | A query may run for up to 60 seconds. A finished result is kept for 5 minutes, then released. |

## Saved Query Definitions

A **saved query definition** stores SQL, its parameter declarations, optional default values, its table dependencies, and its result column shape in the `.dhwb` workbook.

- **Save definition…** saves the current SQL under its existing name. **Save as…** saves it under a new name. In the dialog, enter the **Name** and choose the **Parameter defaults**: **Keep existing saved defaults**, **Store current invocation values as defaults**, or **Clear saved defaults**. Values you enter only to run a query are not stored unless you choose to store them.
- **Review native saved query** shows the complete definition before Apply. Saving doesn't run the SQL, and it clears Undo/Redo.
- **Delete saved definition…** removes the definition. Table data is not affected.
- Opening a saved query from the **Workbook** dock loads its definition **without** running it. Choose **Run / Refresh** to get fresh results.
- A saved query definition is not a SQLite `CREATE VIEW`. It is a DataHorizon definition with typed parameters, and its results are never stored as an editable table.

## Exporting & Charting Query Results

- **Export:** export the complete result of a finished query to **CSV**, **XLSX**, or **ODS**, independent of the page shown. Exports are limited to 10,000 values (including the header row) and 4 MiB.
- **Charts:** a saved query whose parameters all have saved defaults can be a chart's data source (see [Charts & Visualizations](@root/guide/spreadsheets/charts.html)). Each chart refresh runs the saved query once on a private snapshot, without using your interactive query.

## SDK & CLI Examples

Each tab starts with a compact copy of the Customers & Orders setup in its own file. Run the commands from the repository root. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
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
```
=== CLI
<!-- doc-test: group=sql-cli -->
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
```
:::

### Run a query and read its rows

A query job starts with status `"running"`. Poll it with `book.query(job_id)` until the status changes to `"completed"`, `"failed"`, `"cancelled"`, or `"stale"` (stored data changed during the run). Then read the rows one page at a time, and release the job when you're done. The CLI `query run` command does all of this and prints every row.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
import time
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    job = book.run_query(
        "SELECT c.Name, c.Region, ROUND(SUM(o.Amount), 2) AS TotalRevenue "
        "FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId "
        "WHERE o.OrderDate >= :since_date GROUP BY c.Name, c.Region ORDER BY TotalRevenue DESC",
        parameters=[{"name": "since_date", "type": "date"}],
        values={"since_date": "2026-11-01"},
    )
    while job["status"] == "running":
        time.sleep(0.05)
        job = book.query(job["job_id"])
    if job["status"] != "completed":
        raise RuntimeError(job.get("error"))

    columns = [column["id"] for column in job["result"]["columns"]]
    offset = 0
    while offset is not None:
        page = book.query(job["job_id"], "page", offset=offset, limit=64, columns=columns)
        for row in page["rows"]:
            print(row["values"])
        offset = page["next_offset"]
    book.query(job["job_id"], "release")
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
printf '{"sql":"SELECT c.Name, c.Region, ROUND(SUM(o.Amount), 2) AS TotalRevenue FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId WHERE o.OrderDate >= :since_date GROUP BY c.Name, c.Region ORDER BY TotalRevenue DESC","parameters":[{"name":"since_date","type":"date"}],"values":{"since_date":"2026-11-01"}}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb query run

# Export the complete result to a file instead
printf '{"sql":"SELECT Name, Region FROM Customers ORDER BY Name"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb query run --export csv --output customers.csv
```
:::

> [!NOTE]
> `query run` rejects a write before starting the job. An accepted query can still fail during execution with exit code `0`. Check for `"status": "completed"` in the result.

### Save and run a saved query definition

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
import time
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    review = book.preview_query(
        "HighValueCustomers",
        "SELECT c.Name, SUM(o.Amount) AS Total "
        "FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId "
        "GROUP BY c.Name HAVING Total >= :min_total ORDER BY Total DESC",
        parameters=[{"name": "min_total", "type": "number"}],
        defaults={"min_total": 500},
    )
    book.save_query(review)

    job = book.run_saved_query("HighValueCustomers", values={"min_total": 300})
    while job["status"] == "running":
        time.sleep(0.05)
        job = book.query(job["job_id"])
    columns = [column["id"] for column in job["result"]["columns"]]
    page = book.query(job["job_id"], "page", offset=0, limit=64, columns=columns)
    print([row["values"] for row in page["rows"]])
    book.query(job["job_id"], "release")
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
printf '{"sql":"SELECT c.Name, SUM(o.Amount) AS Total FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId GROUP BY c.Name HAVING Total >= :min_total ORDER BY Total DESC","parameters":[{"name":"min_total","type":"number"}],"defaults":{"min_total":500}}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb view save HighValueCustomers

PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb view list

# Run with a value; '{}' uses the saved defaults
printf '{"min_total":300}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb query run --saved HighValueCustomers
```
:::

Other saved-definition operations: `view read NAME`, `view preview NAME` (review without saving), `view rename NAME --new-name NEW`, and `view delete NAME`. In the SDK: `query_definition()`, `rename_query()`, and `delete_query()`. Export a finished result with `book.export_query(job_id, "csv")` or `query run --export csv --output FILE`.

### Preview and apply a change

Run the setup for your tab above on a fresh workbook. These examples check the preview before changing order 3. The review digest ties the change to the statement, parameters and workbook data you reviewed. If you omit it, the service can apply a statement without a prior preview.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    sql = "UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount"
    args = dict(parameters=[{"name": "amount", "type": "number"}], values={"amount": 130})
    preview = book.sql_preview(sql, **args)
    if not preview["can_apply"] or preview["summary"]["updated"] != 1:
        raise RuntimeError(preview)
    receipt = book.sql_execute(sql, review_digest=preview["review_digest"], **args)
    print(receipt["outcome"], receipt["returning"]["rows"])
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
export PYTHONPATH=service
sql="UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount"
python3 -m datahorizon.cli store-cli.dhwb sql exec --sql "$sql" \
  --param amount:number=130 --dry-run --json > preview.json
cat preview.json
```

Check that the preview allows Apply and shows the expected change to order 3. To commit it, run the following in the same shell.

<!-- doc-test: group=sql-cli -->
```sh
export PYTHONPATH=service
sql="UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount"
digest=$(python3 -c 'import json; print(json.load(open("preview.json"))["review_digest"])')
python3 -m datahorizon.cli store-cli.dhwb sql exec --sql "$sql" \
  --param amount:number=130 --review-digest "$digest" --json
```
:::

Both examples return a committed receipt with order 3 and amount 130. The CLI starts a separate service for each file-mode command. To keep session history between commands, use [an attached service](@root/guide/interop/cli-guide.html#attached-service-mode-url).
