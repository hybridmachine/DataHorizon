DataHorizon's desktop app is a native Qt Widgets application. This page walks through the main window. The numbers on the screenshot match the section numbers below.

<!-- raw-html -->
<figure class="annotated-shot">
  <img src="@root/assets/img/workspace-supplies.png" width="2720" height="1560" alt="DataHorizon main window with the Supplies workbook open. Numbered markers point to the header strip, the Command Band, the Workbook dock, the formula bar, the Command Palette button, and the status bar.">
  <ol class="shot-callouts">
    <li style="--x:34%;--y:4.8%"><span>1</span></li>
    <li style="--x:68.2%;--y:10.6%"><span>2</span></li>
    <li style="--x:13%;--y:18.4%"><span>3</span></li>
    <li style="--x:55%;--y:16.9%"><span>4</span></li>
    <li style="--x:75%;--y:4.8%"><span>5</span></li>
    <li style="--x:31%;--y:98.2%"><span>6</span></li>
  </ol>
  <figcaption>1 Header strip · 2 Command Band · 3 Workbook dock · 4 Formula bar · 5 Command Palette button · 6 Status bar</figcaption>
</figure>
<!-- /raw-html -->

## 1. Header Strip

The header strip runs across the top of the window, below the menu bar (**File, Edit, Insert, Format, Sheet, Data, Tools, View, Help**):

- **Quick access buttons:** Save, Undo, and Redo.
- **Workbook title and storage badge:** the file name, followed by a badge that tells you how the workbook is stored:

  | Badge | Meaning |
  | --- | --- |
  | **SQLite · Auto-saved** | A saved workbook. Every confirmed edit is written to its file. |
  | **SQLite · Draft** | An untitled workbook kept in DataHorizon's recovery folder. Use **File → Save** to give it a file name. |
  | **SQLite · Read-only** | Opened with **File → Open read-only…**. Edits are disabled. |
  | **SQLite · Repair** | Opened with **File → Open for relationship repair…**. Only relationship repair is allowed. |
  | **Local SQLite** | No workbook is open. |

- **Task tabs:** six tabs (**Home**, **Insert**, **Formulas**, **Data**, **Python**, **View**) plus two contextual tabs (**Chart Design** and **Table & SQL**) that appear when they apply.
- **Quick command button:** opens the Command Palette (section 5).
- **Workspace switcher (`Sheets | Tables & SQL`):** switches between the spreadsheet grid and the structured-table and SQL workspace.
- **Density chevron:** changes the Command Band density (see below).

## 2. The Command Band

The Command Band shows the commands for the selected tab. Each button runs the same command as the menu item with the same name.

| Tab | Commands |
| --- | --- |
| **Home** | Paste, Copy, Cut, Format painter · Bold, Italic, Underline, Strikethrough, All cell borders, Cell background · Align left, Align center, Align right, Wrap text, Merge & Center, Unmerge cells · General, Two decimal places, Percentage (two decimal places), More decimal places, Fewer decimal places · Fill down, Clear contents · Sort / filter selected list…, Find in selection…, Chart, Python workspace |
| **Insert** | Chart, Create table from selection…, Insert selected rows…, Insert selected columns…, Add sheet…, Name manager…, Enter date/time… |
| **Formulas** | Formula functions…, Name manager…, Pick formula reference, Trace precedents…, Trace dependents…, Recalculate selection in background…, Operation jobs…, and a calculation status badge |
| **Data** | Sort / filter selected list…, Save named list view…, Apply named list view…, Clear list view · Tables and queries…, Create table from selection…, Relationships · Import…, Export… · Refresh stored data, Operation jobs… |
| **Python** | Python workspace, Run Macro, Review & Approve, a Python approval status badge (**Python: Approved** or **Python: Approval required**), Name manager…, Operation jobs…, Issues |
| **View** | Freeze top row, Freeze first column, Freeze panes above and left of active cell, Unfreeze panes, Fit columns to visible text, Show Hidden · Save view in workbook, Load view from workbook · Workbook, Chart, Issues (show or hide those panels) · Band Density |

Some commands are only in the menus. For example: **Edit → Paste values only**, **Edit → Paste formats only**, **Edit → Fill right**, **Edit → Fill numeric series…**, **Edit → Clear all (contents and formats)**, **Format → Clear formatting**, **Insert → Table…** (Excel sheet tables), and **Data → AutoFilter**.

### Contextual Tabs

- **Chart Design** *(violet)* appears while a chart on the sheet is selected. It has the chart types (Column, Bar, Line, Area, Pie, Scatter), **Edit Chart**, **Bring to Front**, **Send to Back**, **Select Previous Chart**, **Select Next Chart**, and **Delete**.
- **Table & SQL** *(sapphire)* appears in the Tables & SQL workspace. It has **Tables and queries…**, **Relationships**, **Export…**, **Refresh stored data**, and **Operation jobs…**.

### Density

Click the chevron at the right end of the header, click **Band Density** on the **View** tab, or press <kbd>⇧⌘R</kbd> or <kbd>⌥⌘R</kbd> (macOS) / <kbd>Ctrl+Shift+R</kbd> or <kbd>Ctrl+F1</kbd> (Windows/Linux) to cycle through three densities:

1. **Expanded** (default): icons with labels.
2. **Compact:** a single row of smaller buttons, leaving more room for the grid.
3. **Hidden:** only the header strip shows. Clicking a tab shows its commands temporarily.

The menu bar and the Command Palette stay available in every density.

## 3. Workbook Dock

The **Workbook** dock on the left is the workbook navigator. It lists every object in the open workbook. Show or hide it with **View → Workbook** or the **Workbook** button on the **View** tab.

- **Header buttons:** **Add sheet**, **New saved query**, **New view**, and a button that collapses the dock.
- **Sheets (n):** click a sheet to open it. Hidden sheets are listed with `(hidden)` after the name.
- **SQLite Tables (n):** structured tables. Expand a table to see its columns.
- **Saved Queries (n):** saved query definitions. Opening one shows its SQL without running it.
- **Views (n):** [saved views](@root/guide/relational/sql-queries-and-views.html#saved-views), once the workbook has one. Opening one shows its rows in a tab beside the sheets.
- **Python Modules (n):** workbook Python modules, each marked **Approved** or **Unapproved**. Expand a module to see its event rules and macros.

Right-click an item for **Open**, **Add sheet**, **New saved query**, and **New view…**. To rename, duplicate, move, or delete a sheet, use the **Sheet** menu. To change a sheet's tab color or hide and unhide sheets, right-click its tab at the bottom of the grid (**Tab color…**, **Clear tab color**, **Hide sheet**, **Unhide sheet…**). See [Sheets, Rows & Columns](../guide/spreadsheets/sheets-and-structure.html).

## 4. Formula Bar and Function Helper

The formula bar sits directly above the grid:

- **Address box:** shows the active cell (for example `D6`), or its Workbook Name if it has one. Type a cell, a range such as `B2:D20`, or a Workbook Name and press <kbd>Enter</kbd> to go there.
- **`fx` button:** opens **Formula functions…**, the searchable function catalog.
- **Formula editor:** edits the cell's value or formula (up to 64 KiB of UTF-8 text). While you edit a formula, click a cell or drag a range on the grid to insert a reference. <kbd>F4</kbd> cycles a reference through `$A$1`, `A$1`, `$A1`, and `A1`.
- **Pick reference** and **Other sheet…:** insert a reference by clicking cells on this sheet or on another sheet.
- **Reference line:** below the editor, a line such as `References: D2:D4 • Matching parentheses at 5 and 11` describes the formula being edited.
- **Function Helper:** opens below the active cell when you type a function call such as `=XLOOKUP(`. Fill in parameters in its fields while reading the function's documentation.

## 5. Command Palette and Banners

Press <kbd>⇧⌘P</kbd> (macOS) or <kbd>Ctrl+Shift+P</kbd> or <kbd>Alt+Q</kbd> (Windows/Linux), click the **Quick command** button in the header, or choose **Tools → Quick command palette…**. Type to search commands, sheets, structured tables, saved queries, views, and macros. Use <kbd>↑</kbd>/<kbd>↓</kbd> to move one result, <kbd>PgUp</kbd>/<kbd>PgDn</kbd> to move five, <kbd>Enter</kbd> to run, and <kbd>Esc</kbd> to close.

![Command Palette and an active list filter banner](@root/assets/img/command-palette-filter.png)

Banners appear above the grid while something needs your attention. They do not block editing:

- **List filter:** summarizes the active sort and filter criteria, with **Edit Criteria…** and **Clear Filter**.
- **Python reference picking:** `Picking a cell or range reference for Python · Click or drag cells · Esc to cancel`, with **Cancel**.
- **Rule rejection:** shows why a Python event rule rejected an edit, with **Inspect Rule** (opens the Python workspace) and **Dismiss**.
- **External change:** `Independent changes detected in SQLite. Stored inputs refreshed; prior Undo history is unavailable.`, with **Dismiss**.

## 6. Panels, Windows, and the Status Bar

- **Chart panel:** opens on the right when you edit a chart (**View → Chart**). Change the chart type, title, categories, series, axes, and legend.
- **Issues dock:** lists operation and calculation issues, such as rejected edits and formula problems (**View → Issues**).
- **Python workspace:** a separate window (**Tools → Python workspace**, or **Python workspace** on the **Python** tab). Place it beside the grid; it works on the same open workbook and shares its Undo history.
- **Status bar:** the left side shows storage and calculation status, such as `Stored automatically • Visible formulas calculate in background`, `Verifying stored results…`, or `Calculating… 12 cells`. The right side summarizes the selection, for example `Count 1 • Sum 18 • Average 18`.

For keyboard-only use and screen readers, see [Keyboard & Screen-Reader Accessibility](@root/guide/spreadsheets/accessibility.html) and the [Keyboard Shortcuts](../reference/keyboard-shortcuts.html) reference.
