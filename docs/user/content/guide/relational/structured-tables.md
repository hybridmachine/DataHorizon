When a list on a freeform sheet outgrows ad-hoc cells, DataHorizon lets you store it in a **native structured SQLite table** inside the same `.dhwb` workbook—with strict column types, `required` and `unique` constraints, stable row/column identities, keyset pagination, custom indexes, and SQL queries.

![DataHorizon Table & SQL workbench showing structured tables and SQL query results](@root/assets/img/table-sql-workbench.png)

## Opening the Table & SQL Workbench

Switch into relational mode using either:
- The **`Sheets | Tables & SQL`** mode switcher in the top header strip,
- **Data → Tables and queries…**, or
- Clicking any table or saved query in the **Workbook Navigator**.

In `Table & SQL` mode, the sapphire **Table & SQL** contextual tab appears and the sheet formula bar hides (structured tables store typed values rather than worksheet formulas).

## Creating a Table

### Option 1: Create an Empty Table
1. Click **New Table** in the Table & SQL workbench.
2. Name the table and define named columns with explicit types: `text`, `integer`, `number`, `boolean`, `date`, `time`, or `datetime`.
3. Optionally mark columns as **Required** (non-`NULL`; empty Text `""` remains distinct) or **Unique** (case-sensitive for Text).

### Option 2: Promote a Sheet Selection (`Create table from selection`)
1. Select a rectangular range on a worksheet (for example `A1:D4`).
2. Choose **Data → Create table from selection** (or click **Table from Selection** on the **Insert** tab).
3. Choose whether the first row contains column names, review column types and conversion policy (`strict` vs. `invariant` dot-decimal/ISO conversion), and preview the frozen values snapshot.
4. Click **Apply** once there are zero conversion errors. Promotion copies the evaluated values into a new structured table while leaving your original sheet and formulas untouched.

## Browsing, Editing & Exporting Records

- **Keyset-paginated browsing:** Large tables load in bounded keyset pages with full-table typed sorting, filtering, and column projection.
- **Managed record edits:** Insert, update, and delete records through the workbench grid, record editor dialog, CLI (`table-records`), or Python SDK (`insert_records`, `update_records`, `delete_records`). Record edits share cell/table Python hooks and Undo/Redo.
- **Indexes:** Create or drop named indexes on table columns (`table-index` CLI / `create_index` SDK) to keep large sorts and joins fast.
- **Table Export:** Export the complete table or filtered scope (independent of the currently displayed page, up to 10,000 values / 4 MiB) to CSV, XLSX, or ODS. Integers exceeding 15 decimal digits use reviewed Text fallback in spreadsheet exports to prevent binary64 precision loss.

## Evolving Table Schemas Atomically (`Edit table columns`)

Choose **Edit table columns** on any table to:
- Rename columns,
- Add new nullable columns (which can later be made `required` once populated),
- Explicitly remove columns (with explicit data-loss review),
- Convert column types deterministically (`strict` or `invariant`), and
- Add or remove `required` / `unique` constraints.

DataHorizon previews every conversion and reports exact record IDs for any invalid value or duplicate key before allowing **Apply**. Applying performs one atomic rebuild that preserves stable row and column IDs as well as the `AUTOINCREMENT` high-water mark.

## Dropping a Table

Dropping an empty table commits immediately; dropping a populated table requires explicit data-loss confirmation (SDK `allow_data_loss=True`, CLI `--allow-data-loss`). Any chart sourcing that table is marked broken and reported in the receipt's `broken_charts`.

## CLI & Python SDK Examples

:::tabs[sync=iface]
=== Python SDK
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("/tmp/store.dhwb", create=True) as book:
    book.create_table("Customers", [
        {"name": "CustomerId", "type": "integer", "required": True, "unique": True},
        {"name": "Name", "type": "text", "required": True},
        {"name": "Active", "type": "boolean"},
    ])
    book.insert_records("Customers", [
        {"CustomerId": 101, "Name": "Northwind Studio", "Active": True},
        {"CustomerId": 102, "Name": "Harbor Press", "Active": True},
    ])
    page = book.read_table("Customers", limit=50)
    print(len(page["records"]), "records")
```
=== CLI
```sh
printf '[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb table-create Customers

printf '[{"CustomerId":101,"Name":"Northwind Studio"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb table-records Customers insert

PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb table-records Customers read --limit 50
```
:::
