DataHorizon supports **Excel sheet tables and AutoFilter** for formula-friendly worksheet ranges, and **sort/filter list views** that reorder or hide rows on screen without moving or changing the stored rows.

> [!NOTE]
> An **Excel sheet table** is a named range on a worksheet, as in Excel. A **structured table** is a typed SQLite table with columns, constraints, and SQL access; see [Structured Tables & Records](../relational/structured-tables.html).

## Excel Sheet Tables

Select a rectangular range and choose **Insert → Table…** (<kbd>⌘T</kbd> on macOS, <kbd>Ctrl+T</kbd> on Windows and Linux). In the **Insert Table** dialog, enter a **Table name**, check **My table has headers**, and choose **Totals row**, **Filter buttons (AutoFilter)**, and **Banded rows** as needed, then click **Create Table**. A workbook can hold up to **256** sheet tables.

- **On the grid:** Header and optional totals rows, banded rows, table borders, and filter buttons on the header cells are drawn in both light and dark themes, including across frozen panes.
- **Structured references:** Formulas can refer to table columns and regions by name, for example `=SUM(Sales[Amount])`, `=[@Quantity]*[@UnitPrice]`, `=Sales[#Totals]`, or `=Sales[[#Headers],[Item]:[Amount]]`. Renaming a table or column rewrites these references across the workbook.
- **Editing:** With a cell inside the table selected, choose **Insert → Table…** again to open **Edit Table**, where you can rename the table, change its options, or click **Remove Table**.
- **XLSX and ODS:** Tables are saved as Excel tables in XLSX and as database ranges in ODS. Structured references are converted to ordinary A1 references in ODS formulas.

## AutoFilter

Choose **Data → AutoFilter** to turn filter buttons on or off:

- With a cell inside a sheet table selected, the command turns that table's filter buttons on or off.
- Outside a table, it sets or removes the sheet's standalone AutoFilter range (one per sheet) for the selected range.
- AutoFilter cannot be changed while a sort/filter list view is active; click **Clear Filter** first.

AutoFilter ranges and their filter criteria (from an imported file, or set with the CLI or API) are saved in the `.dhwb` file and written back to XLSX and ODS. To narrow the rows shown in the grid, use a sort/filter list view, described next. Adding, changing, or removing a sheet table or AutoFilter can be undone.

## Sort & Filter a Selected List

1. Select the rectangle that holds your records, including the header row (for example `A1:D4` in `Supplies.dhwb`).
2. Choose **Data → Sort / filter selected list…** (also on the **Home** and **Data** tabs of the Command Band).
3. In the **Sort and filter source rectangle** dialog, check **First row is a header** if the first row holds column names.
4. Under **Sort keys (maximum 8)**, click **Add** and set the **Source column (A=1)** number and the **Direction** (**Ascending** or **Descending**). Keys are applied top to bottom; use **Move up** and **Move down** to reorder them.
5. Under **Filters (AND, maximum 8)**, click **Add** for each condition and set:
   - **Source column (A=1):** the column number within the sheet (A is 1, B is 2, and so on).
   - **Comparison:** `=`, `<>`, `>`, `<`, `>=`, `<=`, or `contains`.
   - **Value type:** **Text** (the default), **Number**, **Boolean**, **NULL**, **Date (ISO)**, **Time (ISO)**, or **Date and time (ISO)**.
   - **Value:** the value to compare with.
6. Click **OK**.

For example, to show only rows whose Quantity (column B) is greater than 2, add a filter with **Source column (A=1)** `2`, **Comparison** `>`, **Value type** **Number**, and **Value** `2`.

An **ascending** sort puts numbers first, followed by dates and datetimes,
times, text, Boolean values, stored error codes, then blanks and NULL.
Empty text sorts with text. **Descending** reverses that order. Rows tied
on every key keep their original order. If a formula fails in a sort column
on a matching row, fix it before sorting.

How filters match:

- All filters must match (AND). With no sort keys, rows keep their original order.
- The **Value type** must match the cell's type. A Text value `2` does not match the number `2`; when the types differ, only `<>` matches.
- Text comparisons, including `contains`, are **case-sensitive**. `contains` requires the **Text** value type.
- To match blank cells, use `=` with the **NULL** value type (leave **Value** empty). Use `<>` with **NULL** to keep only non-blank cells.
- Date and time values use ISO form with seconds and no timezone offset, for example `2026-12-31` or `2026-12-31T09:30:00`.
- Cells that contain an error value match only `<>`.

A blue banner above the grid summarizes the active list view and offers **Edit Criteria…** and **Clear Filter**. You can also clear it with **Data → Clear list view** (also on the **Data** tab).

![Active sort/filter banner alongside the Command Palette](@root/assets/img/command-palette-filter.png)

## How List Views Behave

- **Original row numbers stay visible:** Row headers show each record's real row number (for example rows `3` and `4` after row `2` is filtered out).
- **Single-cell edits work:** Editing a visible cell changes the cell at its real location, and the filter is re-applied.
- **Range and structural commands pause:** Range paste, fill, freezing panes, chart overlays, and row or column insertion are unavailable while a list view is active. Click **Clear Filter** to return to the full sheet.
- **Charts are hidden during a list view** so they cannot appear over the wrong rows. They reappear when you clear the list view.

## Named List Views

Save sort and filter combinations in the workbook to reuse them:

1. Set up a list view.
2. Choose **Data → Save named list view…** (also on the **Data** tab) and enter a name, for example `LowStockItems`.
3. Choose **Data → Apply named list view…** (also on the **Data** tab) to apply a saved view, or **Data → Delete named list view…** to remove one.

## Copying & Exporting List Results

While a list view is active, you can share just the rows it shows:

- **Data → Copy list result values** copies the visible rows' values to the clipboard.
- **Data → Export list result values…** exports the visible rows' values as CSV, XLSX, or ODS.

Both export values only, without formulas.

## Declared List Records

For lists on a sheet that you want to treat as records:

- **Data → Declare selected list records…** declares the selected rectangle as a named record list.
- **Data → Work with declared records…** lets you inspect, copy values from, and export a declared list.

When you export formulas, DataHorizon adjusts references to the new row
and column positions. If a formula needs a filtered-out record, a reordered
range, or a reference built with `INDIRECT` or `OFFSET`, export **values**
to keep the current results. A spilled formula also needs its entire output
in the same order. To keep formulas that use the original layout, export
the whole workbook.

> [!TIP]
> If your list needs typed columns, `unique` or `required` constraints, relationships between tables, or SQL queries, convert it to a structured table with **Data → Create table from selection…** (see [Structured Tables & Records](../relational/structured-tables.html)).

## Sheet Tables & AutoFilter from the CLI

This self-contained example creates a sheet table, lists it, adds a standalone AutoFilter on another range, and removes both:

<!-- doc-test: group=sheet-tables-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb set A1 Item
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb set B1 Quantity
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb set A2 Pens
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb set B2 5
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb set A3 Tape
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb set B3 1
# Create an Excel sheet table over A1:B3 and list the sheet's tables and AutoFilter.
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb sheet-table-save --name Supplies --range A1:B3
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb sheet-tables
# A standalone AutoFilter on a range outside the table.
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb auto-filter-set D1:E10
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb auto-filter-clear
PYTHONPATH=service python3 -m datahorizon.cli lists.dhwb sheet-table-delete --name Supplies
```

On Windows, see [Build & Launch](@root/quick-start/installation.html) for running these commands in PowerShell.
