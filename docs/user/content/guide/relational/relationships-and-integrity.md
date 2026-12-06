Structured tables inside a `.dhwb` workbook support **native SQLite `RESTRICT` foreign-key relationships** so child records cannot accidentally point to nonexistent parent rows during managed edits—while still providing a clean, reviewed repair path if an external direct SQLite tool ever introduces orphan rows.

## Defining a Relationship

A relationship links a child table column to a `unique` (same-type) column on a parent table, with an owned supporting index managed automatically by DataHorizon.

- **Same-type enforcement:** Child and parent columns must have matching native types (for example `integer` → `integer`).
- **`RESTRICT` semantics:** Deleting a parent row or changing its referenced key is rejected while child rows reference it.
- **Graph safeguards:** Self-referencing relationships, cyclic relationship graphs, and rebuilding parent tables with active incoming relationships enforce explicit restrictions to preserve integrity.

:::tabs[sync=iface]
=== Python SDK
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("/tmp/store.dhwb") as book:
    book.create_relationship(
        "OrdersByCustomer",
        parent_table="Customers",
        parent_column="CustomerId",
        child_table="Orders",
        child_column="CustomerId",
    )
    print(book.inspect_relationships())
```
=== CLI
```sh
printf '{"name":"OrdersByCustomer","child_table":"Orders","child_column":"CustomerId","parent_table":"Customers","parent_column":"CustomerId"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb relationship create

PYTHONPATH=service python3 -m datahorizon.cli /tmp/store.dhwb relationship inspect
```
:::

## Inspecting Violations & Repairing Orphans After Direct SQLite Edits

Because DataHorizon deliberately permits [Direct SQLite Access](../interop/direct-sqlite-access.html), an external tool connecting without `PRAGMA foreign_keys = ON` could delete a parent record or insert a child record whose foreign key has no parent.

When DataHorizon reopens or refreshes the workbook:
1. **Inspect violations:** Choose **Inspect relationships** in the Table & SQL workbench (or CLI `relationship inspect`) to list every orphan child row and missing parent key.
2. **Open in restricted repair mode:** Repairing existing orphans uses an explicit restricted repair handle (`--repair` in CLI or `client.open(path, repair=True)` in SDK) that admits reviewed orphan fixes **without** replaying skipped historical change handlers.
3. **Preview & Apply repair:** Preview the exact orphan resolution (for example reassigning to a valid parent key or deleting orphaned child rows), inspect every affected row, and apply atomically.

```sh
PYTHONPATH=service python3 -m datahorizon.cli --repair /tmp/store.dhwb relationship inspect
```

> [!IMPORTANT]
> Repair mode never silently drops rows. Every orphan fix goes through an explicit preview digest and commits atomically once confirmed.
