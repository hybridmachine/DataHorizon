In ten minutes you will create a native `.dhwb` workbook (**Supplies**), enter typed data, write formulas with clickable cell references and the inline Function Helper, apply number formatting, sort and filter a list non-destructively, insert a chart, and save a permanent copy.

![DataHorizon workspace showing the finished Supplies workbook](@root/assets/img/workspace-supplies.png)

## 1. Create a New Workbook

Launch DataHorizon. It opens with a recoverable untitled native `.dhwb` workbook ready for editing.

> [!NOTE]
> DataHorizon commits every confirmed edit automatically to SQLite—there is no risk of losing confirmed cells if you forget to press Save. When you are ready to give an untitled workbook a permanent path, choose **File → Save a copy…** (or press <kbd>⌘S</kbd> / <kbd>Ctrl+S</kbd>).

## 2. Enter the Supplies Table

Click cell `A1` and enter the following headers and values (leave **row 5** blank):

| Row | A | B | C | D |
| --- | --- | --- | --- | --- |
| **1** | `Item` | `Quantity` | `Unit price` | `Amount` |
| **2** | `Notebook` | `2` | `3.5` | `=B2*C2` |
| **3** | `Pen` | `4` | `1.25` | `=B3*C3` |
| **4** | `Folder` | `3` | `2` | `=B4*C4` |
| **6** | | | `Total` | `=SUM(D2:D4)` |

Tips as you type:
- Press <kbd>Tab</kbd> to move across columns and <kbd>Enter</kbd> to confirm a cell edit.
- Press <kbd>Esc</kbd> at any time to discard an unsubmitted draft.
- When typing `=B2*C2` in `D2`, you can **click `B2`**, type `*`, and **click `C2`**—DataHorizon highlights each referenced cell in color on the grid.

## 3. Use the Inline Function Helper

In cell `D6`, type `=SUM(`. As soon as you open the parenthesis (or accept `SUM` from autocomplete), the **Function Helper** dialog opens directly below cell `D6`.

![Inline Function Helper dialog showing live parameters and function documentation](@root/assets/img/function-helper.png)

1. Drag across **`D2:D4`** on the grid (or type `D2:D4` into the `number1` parameter field). Both the parameter field and the formula bar stay synchronized in real time.
2. Notice the documentation pane at the bottom of the dialog showing `SUM`'s signature, rules, and examples pulled directly from the engine's 495-function catalog.
3. Press <kbd>Enter</kbd> to commit `=SUM(D2:D4)`. Cell `D6` evaluates to **`18`**.

> [!TIP]
> If you prefer typing formulas without the popup, uncheck **Show on function edit** at the bottom of the dialog. You can re-enable it anytime under **App Settings → Formulas**.

## 4. Format Currency / Decimal Places

1. Select **`D2:D6`**.
2. On the **Home** tab of the Command Band (or via **Format**), click **Two decimal places** (`.00`) or **Currency** (`$`).
3. `D6` now displays **`18.00`** while its underlying numeric value remains exact binary64.
4. Change **`B3`** (Pen quantity) from `4` to **`6`**. `D3` recalculates to **`7.50`** and `D6` updates immediately to **`20.50`**.
5. Press <kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd> to Undo back to `4` (and `18.00`), or <kbd>⇧⌘Z</kbd> / <kbd>Ctrl+Y</kbd> to Redo.

## 5. Sort & Filter Without Mutating Stored Rows

DataHorizon treats sorting and filtering on freeform sheets as a **non-destructive projection** rather than scrambling your stored rows:

1. Select **`A1:D4`**.
2. Open the **Data** tab on the Command Band and click **Sort / filter selected list** (or **Data → Sort / filter selected list**).
3. Confirm **First row is header**, enable a numeric filter on **Quantity** (`> 2`), and apply.
4. The grid projects only **Pen** and **Folder**—notice the row headers keep their original source row numbers (`3`, `4`) so single-cell edits still target the exact stored coordinates.
5. Click **Clear list view** on the inline filter banner (or in the **Data** tab) to restore all rows.

## 6. Insert an Interactive Chart

1. Select **`A1:D4`** (or **`A1:B4`** to plot quantities by item).
2. Switch to the **Insert** tab and click **Chart** (or press <kbd>Alt+F1</kbd>).
3. DataHorizon immediately suggests a chart specification, anchors the chart beside your selection, selects it, and opens both the violet **Chart Design** contextual tab and the **Chart Inspector** side panel.
4. In the Chart panel, set the **Title** to `Office Supplies` or switch the chart type between Column, Bar, Line, Area, Pie, and Scatter.
5. Drag the chart to reposition it or drag its 8 handles to resize. One Undo removes the chart cleanly.

![Chart Design contextual tab and Chart Inspector panel next to a rendered chart](@root/assets/img/chart-design.png)

## 7. Save Your Workbook

Choose **File → Save a copy…** and save as `Supplies.dhwb`. Your first save on an untitled workbook switches the window to that permanent SQLite file.

## Bonus: Build the Exact Same Workbook from Python or CLI

Everything you just did in the desktop GUI uses the same shared engine available to scripts. From the repository root, you can generate and exercise the complete Supplies workbook (including a workbook Python macro and validation rule):

```sh
PYTHONPATH=service python3 examples/supplies_workspace.py create /tmp/Supplies.dhwb
PYTHONPATH=service python3 examples/supplies_workspace.py exercise /tmp/Supplies.dhwb
```

## Next Steps

- Take a [Tour of the Interface](tour-of-the-interface.html) to learn the modernized Command Band, Workbook Navigator, and `⌘K` Command Palette.
- Read [How DataHorizon Works](core-concepts.html) to understand Managed vs. Direct SQLite access.
- Jump into [Structured Tables & Records](../guide/relational/structured-tables.html) or the [Python Workspace](../guide/python/python-workspace.html).
