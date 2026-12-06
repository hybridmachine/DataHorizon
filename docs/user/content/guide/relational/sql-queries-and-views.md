DataHorizon includes a **SQL Workbench** for running read-only SQLite `SELECT` queries—complete with CTEs (`WITH`), joins, aggregates, window functions, and typed named parameters—directly against your workbook's structured tables on an isolated private snapshot.

## Running Ad-Hoc SQL Queries

1. Open the **Table & SQL** workbench and switch to the **SQL** tab.
2. Write a standard SQLite `SELECT` statement over your structured tables:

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

3. Declare any named parameters (such as `:since_date` with type `date` and a value like `2026-11-01`).
4. Click **Run Query**. DataHorizon executes the query asynchronously in a cancellable background job against a private snapshot copy (so long queries never block edits or leak uncommitted state) and spools the complete bounded result into a paginated grid preserving column label order, duplicate labels, and exact large integers.

> [!NOTE]
> **Read-only SQL in this preview:** The SQL Workbench accepts read-only `SELECT` and `WITH ... SELECT` queries only. Managed SQL mutations (`INSERT`/`UPDATE`/`DELETE` via SQL) are not yet enabled; perform managed writes through the Table editor, Python macros, CLI `table-records`, or SDK record methods.

## Saved Query Views

Save reusable SQL definitions right inside the `.dhwb` workbook:

- Click **Save View…** to review the query text, parameter declarations, explicit default values, table dependencies, and result column shape, then commit it under a friendly name (for example `RevenueByCustomer`).
- **Safe opening:** Clicking a saved query in the Workbook Navigator opens its definition **without** automatically executing SQL—click **Run** when you want fresh results.
- **Not a SQLite `CREATE VIEW`:** Saved views are native DataHorizon query definitions with typed parameters and dependency metadata rather than SQLite `CREATE VIEW` objects or editable materialized tables.

## Exporting & Charting Query Results

- **Export:** Export the complete frozen result of any completed query job (independent of the current displayed page, within the 10,000-value / 4 MiB relational export tier) to **CSV**, **XLSX**, or **ODS**.
- **Charts:** Any saved query whose parameters all have saved defaults can serve directly as a **Chart data source** (see [Charts & Visualizations](../spreadsheets/charts.html)). Each chart resolve or render executes the saved query once on a private snapshot without consuming your interactive query job slot.

## CLI & Python SDK Examples

:::tabs[sync=iface]
=== Python SDK
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("/tmp/store.dhwb") as book:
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
    print(job["status"])
```
=== CLI
```sh
printf '{"sql":"SELECT Name, Region FROM Customers ORDER BY Name"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb query run

PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb view list
```
:::
