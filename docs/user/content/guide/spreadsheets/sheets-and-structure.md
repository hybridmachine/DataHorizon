DataHorizon applies sheet, row, and column changes as single operations that either complete or leave the workbook unchanged. Formula references, chart ranges, and Workbook Names are updated to match, and very large changes run in the background so the desktop stays responsive.

> [!IMPORTANT]
> Every change on this page except hiding sheets and changing tab colors **clears Undo and Redo** for the workbook, whatever its size. The exception is a sheet that a [SQL source](../relational/sql-queries-and-views.html#querying-sheet-data) reads: there you can undo inserting and deleting rows and columns, and renaming and deleting the sheet, unless the edit is a large one. See [Undo & Redo](editing-and-types.html#undo-redo).

## Working with Sheets

Most sheet commands are on the **Sheet** menu. **Add sheet…** is also on the **Insert** tab of the Command Band, and the **Workbook** dock has an **Add sheet** button and context-menu item.

- **Sheet → Add sheet…** (<kbd>Shift+F11</kbd>): Adds a new empty sheet with the name you enter.
- **View → Next sheet** and **View → Previous sheet** (<kbd>⌃Page Down</kbd> / <kbd>⌃Page Up</kbd> on macOS, <kbd>Ctrl+Page Down</kbd> / <kbd>Ctrl+Page Up</kbd> on Windows and Linux): Show the visible sheet beside the active one.
- **Sheet → Rename sheet…:** Renames the active sheet and rewrites formulas that refer to it by name, quoting names that contain spaces or apostrophes (for example `'Bob''s Sheet'!A1`).
- **Sheet → Duplicate sheet…:** Copies the active sheet's cells, formulas, styles, merged ranges, row and column sizes, and row/column styles into a new sheet.
- **Sheet → Move sheet left:** Moves the active sheet one position to the left. There is no Move sheet right command; to move a sheet right, select the sheet to its right and choose **Move sheet left**.
- **Sheet → Delete sheet…:** Deletes the active sheet after confirmation. Formulas on other sheets that referred to it become `#REF!`, and the affected locations are listed in the **Issues** dock.

### Sheet Tab Menu: Colors and Hiding

Right-click a sheet tab to open its menu:

- **Tab color…** and **Clear tab color** color-code the tab. Tab colors are saved in the `.dhwb` file and kept in XLSX and ODS files.
- **Hide sheet** hides the sheet while its data and formulas keep working. At least one sheet must stay visible.
- **Unhide sheet…** lists hidden sheets so you can show one again.

The same four commands are also on the **Sheet** menu. Renaming, duplicating, moving, and deleting sheets are only on the **Sheet** menu. Hiding a sheet and changing its tab color can be undone.

## Inserting & Deleting Rows and Columns

Select the rows or columns to act on (drag across the row or column headers, or select cells that span them), then choose from the **Sheet** menu. **Insert selected rows…** and **Insert selected columns…** are also on the **Insert** tab.

- **Sheet → Insert selected rows…** inserts as many blank rows as you selected, above the first selected row.
- **Sheet → Delete selected rows…** deletes every selected row.
- **Sheet → Insert selected columns…** inserts as many blank columns as you selected, left of the first selected column.
- **Sheet → Delete selected columns…** deletes every selected column.
- **Sheet → Insert rows or columns…** (<kbd>⌃⇧=</kbd> / <kbd>Ctrl+Shift+=</kbd>) and **Sheet → Delete rows or columns…** (<kbd>⌘-</kbd> / <kbd>Ctrl+-</kbd>) act on the whole rows or columns that are selected. With only some cells selected, they ask whether you mean **Entire rows** or **Entire columns**.

> [!NOTE]
> Row and column commands always act on **whole rows or columns**, even when only a few cells are selected. Clear any active sort/filter list view (**Clear Filter**) before inserting or deleting rows or columns.

### How References Are Updated

When you insert, delete, rename, or duplicate sheets, rows, or columns:

1. Relative (`A1`) and absolute (`$A$1`) references on every sheet shift so they keep pointing at the same cells.
2. A range grows when rows or columns are inserted inside it and shrinks when rows or columns inside it are deleted.
3. A reference to a deleted row, column, or sheet becomes `#REF!`, and its location is listed in the **Issues** dock.
4. Merged cells, row heights and column widths, hidden rows and columns, and row/column styles move with the cells.
5. Excel sheet tables, AutoFilter ranges, Workbook Names, and chart ranges are updated too, including structured references such as `Sales[Amount]` when a table or column is renamed.

> [!WARNING]
> Cell addresses written as text inside Python code (for example `"'Supplies'!B3"`) are **not** rewritten. Refer to cells through a Workbook Name in Python code if the reference should follow row, column, and sheet changes.

## Large Structural Changes

On large sheets (hundreds of thousands to millions of cells), inserting or deleting rows or columns, or duplicating or deleting a sheet, can exceed the size limit for an immediate edit. DataHorizon then runs it as a **background structural job**:

1. A **Run large structural edit?** prompt explains that the edit will run in the background and that the workbook's Undo and Redo history will be cleared if it succeeds. Click **Run in Background** to continue.
2. Progress is shown in the status bar with a **Cancel edit** button.
3. Cancelling before the change is committed leaves the workbook unchanged.

The Python SDK and CLI must confirm such an edit explicitly. These examples are self-contained; `confirm_large_structure` / `--confirm-large-structure` is accepted for edits of any size and is required only when an edit runs as a background job.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=structure-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("structure.dhwb", create=True) as book:
    book.set(1, 1, "Header")
    book.set(3, 1, "=A1")
    # Insert two rows above row 3; the formula moves to row 5.
    receipt = book.apply(
        "rows_insert",
        sheet="Sheet1",
        start=3,
        count=2,
        confirm_large_structure=True,
        progress=lambda status: print(status["phase"]),
    )
    print(receipt["outcome"])
    print(book.read(r1=5, c1=1, r2=5, c2=1)["cells"][0]["source"])
```
=== CLI
<!-- doc-test: group=structure-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli structure.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli structure.dhwb set A3 "=A1"
printf '{"action":"rows_insert","sheet":"Sheet1","start":3,"count":2}' \
  | PYTHONPATH=service python3 -m datahorizon.cli structure.dhwb apply --confirm-large-structure
```
:::

Pressing <kbd>Ctrl+C</kbd> while the CLI runs a confirmed structural edit requests cancellation, then looks up the operation's receipt so you know whether it was committed or rolled back.

## Sheet Commands from the CLI

This example creates a workbook, adds a sheet, colors and hides it, and shows it again:

<!-- doc-test: group=sheets-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli sheets.dhwb create
printf '{"action":"sheet_add","name":"Archive"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli sheets.dhwb apply
PYTHONPATH=service python3 -m datahorizon.cli sheets.dhwb sheet-tab-color Archive '#4472C4'
PYTHONPATH=service python3 -m datahorizon.cli sheets.dhwb sheet-hide Archive
PYTHONPATH=service python3 -m datahorizon.cli sheets.dhwb sheet-unhide Archive
PYTHONPATH=service python3 -m datahorizon.cli sheets.dhwb info
```

Row heights, column widths, hidden rows and columns, frozen panes, and merges have their own commands (`sheet-dimensions`, `sheet-freeze`, `merge`, `unmerge`, `merges`); see [Layout from the CLI](formatting-and-layout.html#layout-from-the-cli). On Windows, see [Build & Launch](@root/quick-start/installation.html) for running these commands in PowerShell.
