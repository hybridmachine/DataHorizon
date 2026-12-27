In about ten minutes you will create a native `.dhwb` workbook named **Supplies**, enter typed data, write formulas with clickable cell references and the Function Helper, format numbers, filter a list without changing stored rows, insert a chart, and save the workbook to a file you choose.

> [!NOTE]
> **What you'll need:** a built DataHorizon desktop app and Python 3.11+. If you have not built it yet, follow [Build & Launch](installation.html) first. The steps below use macOS shortcuts first and Windows/Linux shortcuts second.

![DataHorizon workspace showing the finished Supplies workbook](@root/assets/img/workspace-supplies.png)

## 1. Start With a New Workbook

Launch DataHorizon. It opens an untitled native workbook. The storage badge in the header reads **SQLite · Draft**, which means the workbook is stored in DataHorizon's recovery folder until you save it to a location you choose.

> [!NOTE]
> DataHorizon writes every confirmed edit to the workbook's SQLite file as you work, so there is no unsaved state to lose. **File → Save** gives an untitled workbook a permanent file name (step 7).

## 2. Enter the Supplies Table

Click cell `A1` and enter the following headers and values. Leave **row 5** blank.

| Row | A | B | C | D |
| --- | --- | --- | --- | --- |
| **1** | `Item` | `Quantity` | `Unit price` | `Amount` |
| **2** | `Notebook` | `2` | `3.5` | `=B2*C2` |
| **3** | `Pen` | `4` | `1.25` | `=B3*C3` |
| **4** | `Folder` | `3` | `2` | `=B4*C4` |
| **6** | | | `Total` | *(step 3)* |

Tips as you type:

- <kbd>Tab</kbd> confirms a cell and moves right. <kbd>Enter</kbd> confirms and moves down; <kbd>Shift+Enter</kbd> confirms and moves up.
- <kbd>Esc</kbd> discards a cell edit you have not confirmed.
- While typing `=B2*C2` in `D2`, you can **click `B2`**, type `*`, and **click `C2`**. DataHorizon inserts each reference and highlights the referenced cell in a matching color.

**Check:** `D2`, `D3`, and `D4` show `7`, `5`, and `6`.

## 3. Use the Function Helper

In cell `D6`, type `=SUM(`. When you type the opening parenthesis (or accept `SUM` from the autocomplete list), the **Function Helper** opens below the cell.

![Function Helper showing the SUM parameters and documentation](@root/assets/img/function-helper.png)

1. Drag across **`D2:D4`** on the grid, or type `D2:D4` into the `number1` field. The parameter field and the formula bar show the same text as you edit.
2. The **DOCUMENTATION** section at the bottom shows the `SUM` signature, rules, and examples from DataHorizon's catalog of {{count:functions}} functions.
3. Press <kbd>Enter</kbd> (or click **Apply**) to finish `=SUM(D2:D4)`. If you were editing in the formula bar rather than the cell, press <kbd>Enter</kbd> again to confirm it.

**Check:** `D6` shows `18`.

The Function Helper also responds to these keys: <kbd>Tab</kbd> and <kbd>Shift+Tab</kbd> move between parameter fields, and <kbd>Esc</kbd> closes it without changing the formula.

> [!TIP]
> To type formulas without the Function Helper, clear **Show on function edit** at the bottom of the helper. You can turn it back on in **DataHorizon Settings → Formulas** (**Tools → Settings…**; on macOS, the application menu's Settings item).

## 4. Format the Amounts

1. Select **`D2:D6`**.
2. On the **Home** tab of the Command Band, click **Two decimal places** (also available as **Format → Two decimal places**).
3. **Check:** `D6` now shows `18.00`. Formatting changes only how the value is displayed; the stored value is still exactly `18`.
4. Change **`B3`** (the Pen quantity) from `4` to **`6`**. **Check:** `D3` shows `7.50` and `D6` shows `20.50`.
5. Undo the change with <kbd>⌘Z</kbd> (macOS) or <kbd>Ctrl+Z</kbd> (Windows/Linux). `B3` returns to `4` and `D6` to `18.00`. Redo it with <kbd>⇧⌘Z</kbd> (macOS) or <kbd>Ctrl+Y</kbd> (Windows/Linux).

> [!TIP]
> For US dollars, choose **Format → Number format → Currency** (<kbd>⌃⇧4</kbd> / <kbd>Ctrl+Shift+4</kbd>). For another currency, choose **Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>), open the **Number** tab, and pick **Currency**. DataHorizon shows the currency code after the number, for example `20.50 USD`. There is no currency button on the Command Band.

## 5. Filter a List Without Changing Stored Rows

Sorting and filtering a freeform range in DataHorizon creates a **projected list view**: the grid shows the matching rows in the chosen order, and the stored rows stay where they are.

1. Select **`A1:D4`**.
2. On the **Data** tab, click **Sort / filter selected list…** (or choose **Data → Sort / filter selected list…**). The **Sort and filter source rectangle** dialog opens.
3. Check **First row is a header**.
4. Under **Filters (AND, maximum 8)**, click **Add**. In the new row:
   - Set **Source column (A=1)** to `2` (column B, Quantity).
   - Set **Comparison** to `>`.
   - Change **Value type** from **Text** to **Number**.
   - Enter `2` in **Value**.
5. Click **OK**.

**Check:** the grid shows the header row plus **Pen** and **Folder**. Their row headers still read `3` and `4`, the rows where the values are stored, so an edit to a visible cell changes that stored cell.

A blue banner above the grid summarizes the criteria and offers **Edit Criteria…** and **Clear Filter**. Click **Clear Filter** (or choose **Data → Clear list view**) to show every row again.

## 6. Insert a Chart

1. Select **`A1:B4`** to plot quantity by item.
2. Choose **Insert → Chart**, press <kbd>⌥F1</kbd> (macOS) or <kbd>Alt+F1</kbd> (Windows/Linux), or click **Chart** on the **Insert** tab.
3. DataHorizon suggests a chart for the selection and places it to the right of the selected range. The new chart is selected, the violet **Chart Design** tab appears, and the **Chart** panel opens on the right. The status bar reads `Chart inserted • Undo removes it`.
4. In the **Chart** panel, type `Office Supplies` in the **Title** field and press <kbd>Enter</kbd>. To try another chart type, pick Column, Bar, Line, Area, Pie, or Scatter in the panel's **Type** section or on the **Chart Design** tab.
5. Drag the chart to move it, or drag one of its eight handles to resize it. A single Undo removes the inserted chart.

![Chart Design tab and Chart panel next to a rendered chart](@root/assets/img/chart-design.png)

## 7. Save the Workbook

Choose **File → Save** (<kbd>⌘S</kbd> / <kbd>Ctrl+S</kbd>). Because the workbook is untitled, DataHorizon asks where to save it. Name it `Supplies.dhwb`.

**Check:** the window now shows `Supplies.dhwb` and the storage badge reads **SQLite · Auto-saved**. From now on, every confirmed edit is written to that file; pressing **File → Save** again only confirms that your changes are stored.

To keep a separate snapshot, use **File → Save a copy…** (<kbd>⇧⌘S</kbd> on macOS, <kbd>Ctrl+Shift+S</kbd> on Windows and Linux). It writes a copy to the path you choose, and the window stays on the workbook you are editing. See [Opening, Saving & Sharing](@root/guide/interop/files-saving-and-sharing.html) for details.

## Bonus: Build the Same Workbook From a Script

The desktop app, the CLI, and the Python SDK all go through the same engine. From the repository root, this script creates a complete Supplies workbook, including a Python macro and an event rule:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=supplies-script -->
```sh
PYTHONPATH=service python3 examples/supplies_workspace.py create Supplies.dhwb
```
=== Windows (PowerShell)
<!-- doc-test: group=supplies-script -->
```powershell
$env:PYTHONPATH = "service"
python examples/supplies_workspace.py create Supplies.dhwb
```
:::

The output is JSON that includes the workbook's `activation_key` and `"approved": false`: the Python code is stored but does not run until you review and approve it. [Python Workspace & Macros](../guide/python/python-workspace.html) walks through reviewing, approving, and running that macro.

## Next Steps

- Take the [Tour of the Interface](tour-of-the-interface.html) to learn the Command Band, the Workbook dock, and the Command Palette (<kbd>⇧⌘P</kbd> / <kbd>Ctrl+Shift+P</kbd>).
- Read [How DataHorizon Works](core-concepts.html) to understand managed and direct SQLite access.
- Continue with [Structured Tables & Records](../guide/relational/structured-tables.html) or the [Python Workspace](../guide/python/python-workspace.html).
