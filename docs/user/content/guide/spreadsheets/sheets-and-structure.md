DataHorizon manages sheets, rows, and columns transactionally—automatically updating formula references, chart ranges, and workbook names, and executing large Million-cell structural edits in the background without freezing the desktop.

## Working with Sheets

Use the **Sheet** menu, the **Insert** Command Band tab, or the **Workbook Navigator** on the left:

- **Add sheet:** Appends a new empty worksheet to the workbook.
- **Rename sheet:** Updates the sheet's display name and rewrites sheet-qualified formula references (including quoting sheet names containing spaces or apostrophes, e.g. `'Bob''s Sheet'!A1`).
- **Duplicate sheet:** Copies a sheet's cells, styles, merged ranges, geometry, row/column default styles, and formulas into a new sheet.
- **Delete sheet:** Removes the sheet after confirmation, marks any cross-sheet formulas referencing it as `#REF!`, and lists affected locations in the **Issues** dock.
- **Hide / Unhide sheet:** Right-click any sheet tab (or use **Sheet → Hide sheet / Unhide sheet…**) to hide worksheets while keeping their data and formulas active. At least one sheet must remain visible.
- **Sheet tab color:** Right-click a sheet tab and choose **Tab color…** (or **Clear tab color**) to color-code worksheet tabs; tab colors persist in `.dhwb` and round-trip through XLSX and ODS.

## Inserting & Deleting Rows and Columns

Select a span of rows or columns (either by dragging row/column headers or selecting cells spanning the rows/columns you want) and choose from the **Sheet** menu or **Insert** tab:

- **Insert selected rows…** (`rows_insert`) — inserts `N` blank rows before the start of your selection.
- **Delete selected rows…** (`rows_delete`) — deletes the entire selected row span.
- **Insert selected columns…** (`columns_insert`) — inserts `N` blank columns before the start of your selection.
- **Delete selected columns…** (`columns_delete`) — deletes the entire selected column span.

> [!NOTE]
> Even when only a few cells in a row or column are selected, row/column insert and delete operations always act on the **full row or column span**. Clear any active projected list view before performing structural row/column edits.

### Automatic Reference Maintenance

When you insert, delete, rename, or duplicate sheets, rows, or columns:
1. Both **relative** (`A1`) and **absolute** (`$A$1`) formula references across all sheets shift to keep pointing at the same logical cells.
2. Range endpoints expand when rows/columns are inserted inside the range and contract when interior members are deleted.
3. References pointing directly to deleted rows, columns, or sheets become `#REF!` and are reported with exact coordinates in the **Issues** dock.
4. **Merged cells, sheet geometry & row/column default styles** (`merges`, `presentation` row/column sizes & hidden spans, and `sheet_styles`) shift, expand, or contract automatically alongside the cells—on both bounded edits and large background structural jobs.
5. **Excel sheet tables, AutoFilter ranges, defined names & chart range sources** update automatically—including atomic rewriting of ECMA-376 structured references when tables or columns are renamed or shifted, even across 1,000,000-cell background structural jobs. (Remember: raw cell address strings inside Python code such as `"'Supplies'!B3"` are **not** rewritten—use Workbook Names in Python code if you want references to follow structural moves!)

## Large Structural Edits (Background Execution)

For very large workbooks (hundreds of thousands to millions of cells), inserting/deleting rows or columns or duplicating/deleting sheets automatically escalates to a **background structural job**:

1. DataHorizon displays a confirmation dialog explaining that the edit will run in the background and clear session Undo/Redo history on commit, offering **Run in Background**.
2. Progress phases (staging coordinates on disk, streaming formula rewrites, updating native objects, committing) appear cleanly with a **Cancel** button.
3. Cancelling before commit rolls back cleanly with zero partial changes.

:::tabs[sync=iface]
=== Python SDK
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("/tmp/large.dhwb") as book:
    # Ordinary or confirmed large structural edit
    receipt = book.apply(
        "rows_insert",
        sheet="Sheet1",
        start=3,
        count=2,
        confirm_large_structure=True,
        progress=lambda st: print(st["phase"]),
    )
    print(receipt["outcome"])
```
=== CLI
```sh
printf '{"action":"rows_insert","sheet":"Sheet1","start":3,"count":2}' \
  | PYTHONPATH=service python3 -m datahorizon.cli /tmp/large.dhwb apply --confirm-large-structure
```
:::

Pressing <kbd>Ctrl+C</kbd> during a confirmed CLI structural edit requests cooperative cancellation and looks up the original `operation_id` receipt so you always know whether the operation committed or rolled back.
