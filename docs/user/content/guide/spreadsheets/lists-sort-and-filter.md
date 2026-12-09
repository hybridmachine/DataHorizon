DataHorizon supports both **native Excel sheet tables & AutoFilter** (format v13) for formula-rich worksheet ranges and **non-destructive projected list views** so sorting and filtering never permanently scramble your stored rows.

## Excel Sheet Tables (`Insert → Table…`)

Select a rectangular range on a worksheet and choose **Insert → Table…** to define a native Excel-style sheet table (up to **256** tables per workbook):

- **Visual cues on the grid:** Renders subtle header and optional totals bands, alternating row or column stripes, table borders, and AutoFilter dropdown chevrons (including across frozen panes and dark/light themes).
- **Structured references in formulas:** Reference table columns and regions by name using standard ECMA-376 syntax—for example `=SUM(Sales[Amount])`, `=[@Quantity]*[@UnitPrice]`, `=Sales[#Totals]`, or `=Sales[[#Headers],[Item]:[Amount]]`. Renaming a table or column atomically rewrites every structured reference across the workbook.
- **XLSX & ODS round-trip:** Exports natively as `xl/tables/table*.xml` in XLSX and `<table:database-ranges>` in ODS (with structured references translated to A1 OpenFormula for ODS compatibility).

## AutoFilter (`Data → AutoFilter`)

Toggle **Data → AutoFilter** on a sheet selection or inside an Excel sheet table to attach filter chevrons to the header row:

- Clicking **Data → AutoFilter** inside a sheet table operates on that table's filter configuration; outside a table it manages the sheet's standalone AutoFilter range.
- Filtering integrates cleanly with DataHorizon's non-destructive projected view contract and persists inside the `.dhwb` workbook as well as exported XLSX/ODS files.

## Sort & Filter a Selected List (Projected Views)

1. Select a rectangular range containing your records (for example `A1:D4` in `Supplies.dhwb`).
2. Choose **Data → Sort / filter selected list…** (or click **Sort & Filter** on the **Home** or **Data** Command Band tab).
3. Confirm whether the **First row is a header**.
4. Add one or more **Sort** keys (ascending/descending) and **Filter** criteria (numeric comparisons such as `> 2`, `<= 100`, exact matches, text filters, or blank/non-blank rules).
5. Click **Apply**.

An inline blue **List View Banner** appears above the grid showing the active sort/filter summary and a one-click **Clear list view** button.

![Active projected list filter banner alongside the Command Palette](@root/assets/img/command-palette-filter.png)

## How Projected Views Behave

- **Original row numbers remain visible:** Row headers display each record's true stored row coordinate (for example rows `3` and `4` after filtering out row `2`).
- **Single-cell edits work directly:** Editing a visible cell writes to its real stored coordinate and immediately re-evaluates the active filter.
- **Range and structural operations pause:** Bulk range paste, fill, chart overlays, and row/column insertions are disabled while a projection is active—click **Clear list view** first to restore the full sheet.
- **Charts stay hidden during projection** so floating overlays never misalign against filtered row indices, and reappear automatically when you clear the list view.

## Named List Views

Save frequently used sort and filter combinations inside the workbook so you can switch back to them with one click:

1. Configure a projected list view.
2. Choose **Data → Save named list view…** and enter a descriptive name (e.g. `LowStockItems`).
3. Recall saved projections anytime from **Data → Named list views**, or remove them when no longer needed.

## Declared List Records

For list ranges that need record-oriented workflows on a freeform sheet:
- **Data → Declare selected list records…** declares a structured record scope over the selected sheet rectangle.
- **Data → Work with declared records…** lets you inspect, copy values, and export declared list scopes cleanly.

> [!TIP]
> If your list needs strict column types, `unique`/`required` constraints, foreign-key relationships, or SQL queries, promote it to a native SQLite table using **Data → Create table from selection** (see [Structured Tables & Records](../relational/structured-tables.html)).

## Exporting Filtered Lists

While a projected list view is active, you can copy or export **only the visible projected rows** as values-only CSV, XLSX, or ODS—perfect for sharing filtered subsets without duplicating sheets.
