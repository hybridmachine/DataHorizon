DataHorizon charts are native workbook objects rendered to crisp SVG by the shared execution engine. They can plot **sheet cell ranges**, **structured SQLite table columns**, or **saved SQL query columns**, and round-trip cleanly with Excel (`.xlsx`) and OpenDocument (`.ods`).

## "Insert at Once, Then Adjust"

1. Select a rectangular data range on a sheet (for example `A1:D4` in `Supplies.dhwb`).
2. Press <kbd>Alt+F1</kbd> or choose **Insert → Chart**.
3. DataHorizon asks the service to suggest a chart specification from your selection, anchors the new chart one column to the right of your selection, selects it, and opens both:
   - The violet **Chart Design** contextual tab on the Command Band, and
   - The **Chart Inspector** side panel on the right.

![Chart Design contextual tab, rendered SVG chart overlay, and Chart Inspector side panel](@root/assets/img/chart-design.png)

> [!TIP]
> Creating, moving, resizing, editing, reordering, or deleting a chart is a single atomic operation—press <kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd> to undo any chart action cleanly.

## Supported Chart Types & Groupings

| Chart Type | Groupings | Typical Use |
| --- | --- | --- |
| **Column** | Clustered, Stacked | Comparing categories vertically across one or more series. |
| **Bar** | Clustered, Stacked | Horizontal category comparison (great for long labels). |
| **Line** | Standard | Trends over ordered categories or dates. |
| **Area** | Standard, Stacked | Cumulative volume and trend magnitude. |
| **Pie** | Single series | Proportions of a whole (subject to a dedicated pie-slice point cap). |
| **Scatter** | X / Y numeric pairs | Correlation between two numeric series (uses explicit X and Y sources per series). |

## Manipulating Charts on the Sheet

- **Select:** Click any chart on the sheet (or cycle through charts with <kbd>Ctrl+Alt+C</kbd> / <kbd>Ctrl+Alt+Shift+C</kbd>, scrolling offscreen charts into view automatically). Click the grid or press <kbd>Esc</kbd> to deselect.
- **Move:** Drag the chart body (or use Arrow keys for 8 px steps; <kbd>Alt</kbd> + Arrow keys for 1 px fine nudges).
- **Resize:** Drag any of the 8 selection handles (or use <kbd>Shift</kbd> + Arrow keys). Chart size is bounded between `64 × 48` px and `4096 × 4096` px.
- **Stacking order & delete:** Right-click a chart (or press <kbd>Shift+F10</kbd>) for **Edit Chart**, **Bring to Front**, **Send to Back**, and **Delete** (or press <kbd>Delete</kbd>/<kbd>Backspace</kbd>).
- **Overlay pass-through:** While picking references for a formula, Format Painter, or Python Workspace, mouse clicks pass straight through charts to the underlying cells.

## Editing in the Chart Inspector Panel

The docked **Chart** panel (toggleable via **View → Chart**) exposes every native chart property:

- **Chart:** Name, **Bring to Front**, **Send to Back**.
- **Type & Grouping:** Instant switcher across all 6 types and applicable groupings.
- **Title & Legend:** Multi-line chart title and legend position (`right`, `bottom`, or `none`).
- **Data (Categories & Series):** Add, remove, or reorder series; set series name (literal text or cell reference), values source, and scatter X source.
- **Axes:** Axis titles plus explicit numeric **Minimum** and **Maximum** bounds.

### Three Data Source Kinds

Each category, series value, or scatter X field can bind to:
1. **Sheet Range** — Type an A1 range (e.g. `Supplies!B2:B4`) or click **Pick** to drag across any sheet on the grid (<kbd>Enter</kbd> applies, <kbd>Esc</kbd> restores).
2. **Structured Table Column** — Pick any native SQLite table and column (read whole in stored row order).
3. **Saved Query Column** — Pick any saved SQL query (whose parameters all have saved defaults) and result column. Each resolve/render runs the query once on a private snapshot.

> [!IMPORTANT]
> **Keep categories and values aligned:** Take a chart's categories and values from the **same** sheet range orientation, the **same** table, or the **same** saved query—sources of different kinds line up by row position only.

### Broken Sources

If a referenced table, column, saved query, or sheet is deleted, the chart does not silently point at a different object. Instead, the source is marked **broken** (`SOURCE_BROKEN`), the chart displays a clear placeholder reason, and the Chart Inspector lets you repair all broken fields together in one atomic update.

## Automating Charts via CLI & Python SDK

:::tabs[sync=iface]
=== Python SDK
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("/tmp/charts.dhwb", create=True) as book:
    book.create_table("Sales", [{"name": "Month", "type": "text"}, {"name": "Units", "type": "integer"}])
    book.insert_records("Sales", [{"Month": "Jan", "Units": 120}, {"Month": "Feb", "Units": 145}])
    spec = book.suggest_chart(table="Sales", type="column")["spec"]
    chart_id = book.create_chart(spec, name="Monthly Units")["chart_id"]
    svg = book.render_chart(chart_id, 800, 500)["svg"]
    open("/tmp/monthly_units.svg", "w", encoding="utf-8").write(svg)
```
=== CLI
```sh
PYTHONPATH=service python3 -m datahorizon.cli /tmp/charts.dhwb charts suggest --table Sales --type column
PYTHONPATH=service python3 -m datahorizon.cli /tmp/charts.dhwb charts list
PYTHONPATH=service python3 -m datahorizon.cli /tmp/charts.dhwb charts render CHART_ID --width 800 --height 500 --svg-out /tmp/monthly_units.svg --overwrite
```
:::

## Excel (XLSX) & OpenDocument (ODS) Chart Interchange

- **Import:** XLSX and ODS imports automatically convert supported chart types into native DataHorizon charts (up to 64 charts per import, 64 series per chart, and up to 1,000 slices for pie charts) and itemize any dropped styling (custom colors, data labels, gridlines) in the Conversion Report.
- **Export:** Sheet-range charts export natively to XLSX DrawingML and ODS chart objects with full type, grouping, title, axes, legend, anchor, size, and z-order fidelity.
- **Table/Query-sourced charts:** Because XLSX and ODS chart parts require sheet cell ranges, table-sourced and query-sourced charts are skipped cleanly on export with `chart.skipped` (`table_source` / `query_source`) in the Conversion Report rather than failing the export.
