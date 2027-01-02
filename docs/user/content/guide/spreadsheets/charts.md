DataHorizon charts are workbook objects drawn as SVG by the DataHorizon service. A chart can plot **sheet cell ranges**, **structured table columns**, **saved query columns**, or **columns of a saved view**, and charts based on sheet ranges are kept when you save to Excel (`.xlsx`) or OpenDocument (`.ods`).

## Insert a Chart, Then Adjust It

1. Select a rectangular data range on a sheet (for example `A1:D4` in `Supplies.dhwb`).
2. Press <kbd>Alt+F1</kbd>, or choose **Insert → Chart** (also on the **Home** and **Insert** tabs).
3. DataHorizon suggests a chart for your selection, places it one column to the right of the selection, selects it, and opens:
   - the **Chart Design** contextual tab on the Command Band, and
   - the **Chart** panel on the right.

![Chart Design contextual tab, a chart on the sheet, and the Chart panel](@root/assets/img/chart-design.png)

> [!TIP]
> Creating, moving, resizing, editing, reordering, or deleting a chart is one step that you can undo with <kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd>.

## Charts of a View

A [saved view](@root/guide/relational/sql-queries-and-views.html#saved-views) can join and group data from sheets and tables. To chart one:

1. Open the view from the **Workbook** dock and choose **Create chart…** in its tab.
2. Choose the type and the sheet for the chart, and choose **Create chart**. A sheet that shows a sorted or filtered list can't take a chart. Choose **Clear Filter** above the sheet first.

DataHorizon uses the columns with numbers as series and the first other column as categories. You can choose other columns in the **Chart** panel, and remove a series that you don't need. The chart always shows the present rows, in the order of the view. Sorting its tab doesn't change the chart.

![A column chart of a view that joins two sheets, with the view's columns in the Chart panel](@root/assets/img/view-chart.png)

## Chart Types & Groupings

| Chart Type | Grouping | Typical Use |
| --- | --- | --- |
| **Column** | **Clustered** or **Stacked** | Comparing categories vertically across one or more series. |
| **Bar** | **Clustered** or **Stacked** | Comparing categories horizontally, useful for long labels. |
| **Area** | **Clustered** or **Stacked** | Showing volume and trend over ordered categories. |
| **Line** | None | Trends over ordered categories or dates. |
| **Pie** | None | Parts of a whole for one series (pie charts have their own limit on the number of slices). |
| **Scatter** | None | The relationship between two numeric series; each series has its own X values. |

The **Grouping** list in the Chart panel is available only for Column, Bar, and Area charts.

## Working with Charts on the Sheet

- **Select:** Click a chart, or cycle through charts with **Insert → Select Next Chart** (<kbd>Ctrl+J</kbd>, or <kbd>⌥⌘C</kbd> on macOS) and **Insert → Select Previous Chart** (<kbd>Ctrl+Shift+J</kbd>, or <kbd>⇧⌥⌘C</kbd>); a chart outside the visible area is scrolled into view. Click the grid or press <kbd>Esc</kbd> to deselect.
- **Move:** Drag the chart, or press the arrow keys to move it 8 px at a time (hold <kbd>Alt</kbd> for 1 px steps).
- **Resize:** Drag one of the eight handles, or press <kbd>Shift</kbd> + arrow keys. Charts can be from `64 × 48` px to `4096 × 4096` px.
- **Context menu:** Right-click a selected chart (or press <kbd>Shift+F10</kbd>) for **Edit Chart**, **Bring to Front**, **Send to Back**, and **Delete**. You can also press <kbd>Delete</kbd> or <kbd>Backspace</kbd> to delete the selected chart.
- **Clicking through charts:** While you pick references for a formula, use the Format Painter, or pick a cell for the Python Workspace, clicks on a chart go to the cells underneath.

## Editing in the Chart Panel

Show or hide the docked **Chart** panel with **View → Chart** (also on the **View** tab). Its sections are:

- **Chart:** The chart's name, plus **Bring to Front** and **Send to Back**.
- **Type:** Six type buttons and the **Grouping** list (**Clustered** or **Stacked**, for Column, Bar, and Area charts).
- **Title:** A single-line chart title of up to 255 characters.
- **Data:** **Categories**, then one card per series. Use **Add Series**, and **Remove**, **Move Up**, or **Move Down** on a series card. Each series has a name (text or a cell reference), a values source, and for scatter charts an X values source.
- **Axes:** **Category title**, **Value title**, and the value axis **Minimum** and **Maximum** (blank means **Automatic**).
- **Legend:** **Right**, **Bottom**, or **None**.

### Data Source Kinds

Categories, series values, and scatter X values can each come from:

1. **Range:** Type an A1 range (for example `Supplies!B2:B4`) or click **Pick** and drag across cells on any sheet. Press <kbd>Enter</kbd> to apply the pick or <kbd>Esc</kbd> to cancel it.
2. **Table column:** A column of a structured table, read in stored row order.
3. **Query column:** A result column of a saved query whose parameters all have saved defaults. The query runs once each time the chart's data is resolved or drawn.
4. **View column:** A column of a saved view. The view is read once each time the chart's data is resolved or drawn.

> [!IMPORTANT]
> **Keep categories and values aligned:** Take a chart's categories and values from the **same** range orientation, the **same** table, the **same** saved query, or the **same** view. Values from different source kinds are matched by row position only.

### Broken Sources

If a table, column, saved query, view, or sheet that a chart uses is deleted, the chart does not switch to a different object. The source is marked **broken** (`SOURCE_BROKEN`), the chart shows the reason in place of the plot, and the Chart panel lets you fix all broken fields in one update.

A chart follows a view and its columns when they only get another name. If you change what a column of the view calculates and also its name, the chart doesn't guess. It shows that the column is gone. The dialog that saves the view names such charts before you save. When the view has a column with that name again, for example after Undo, the chart works again.

If the view needs attention, the chart shows the reason.

## Charts from the Python SDK & CLI

These examples are self-contained. Each creates its own workbook, adds data, creates a chart from a suggestion, and writes the chart as an SVG file.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=charts-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("charts.dhwb", create=True) as book:
    book.create_table("Sales", [{"name": "Month", "type": "text"}, {"name": "Units", "type": "integer"}])
    book.insert_records("Sales", [{"Month": "Jan", "Units": 120}, {"Month": "Feb", "Units": 145}])
    spec = book.suggest_chart(table="Sales", type="column")["spec"]
    chart_id = book.create_chart(spec, name="Monthly Units")["chart_id"]
    svg = book.render_chart(chart_id, 800, 500)["svg"]
    with open("monthly_units.svg", "w", encoding="utf-8") as out:
        out.write(svg)
```
=== CLI
<!-- doc-test: group=charts-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb set A1 Month
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb set B1 Units
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb set A2 Jan
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb set B2 120
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb set A3 Feb
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb set B3 145
# The suggestion's JSON is the input that "charts create" reads from stdin.
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb charts suggest --r1 1 --c1 1 --r2 3 --c2 2 --type column \
  | PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb charts create > created.json
CHART_ID=$(python3 -c 'import json; print(json.load(open("created.json"))["chart_id"])')
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb charts list
PYTHONPATH=service python3 -m datahorizon.cli charts.dhwb charts render "$CHART_ID" --width 800 --height 500 --svg-out monthly_units.svg --overwrite
```
:::

On Windows, see [Build & Launch](@root/quick-start/installation.html) for running these commands in PowerShell.

## Excel (XLSX) & OpenDocument (ODS) Charts

- **Import:** Supported chart types in XLSX and ODS files become DataHorizon charts. A chart can have up to 64 series, and a pie chart up to 1,000 slices. Styling that DataHorizon does not keep (custom colors, data labels, gridlines) is listed in the Conversion Report.
- **Chart limit:** A workbook holds at most **64 charts** in total. This limit applies to the whole workbook, including charts you already have when you import a file.
- **Export:** Charts based on sheet ranges are written as Excel and ODS charts with their type, grouping, title, axes, legend, position, size, and stacking order.
- **Table, query and view charts:** XLSX and ODS charts must read sheet cell ranges, so charts based on structured tables, saved queries or views are left out of the exported file. Each one is listed in the Conversion Report as `chart.skipped` (`table_source`, `query_source` or `view_source`); the rest of the export continues.
