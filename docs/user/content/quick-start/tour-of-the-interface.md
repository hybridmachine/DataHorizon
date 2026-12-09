DataHorizon's desktop application is built natively with **Qt 6 Widgets (C++)** using a clean, light-first visual design that keeps your data, charts, and formulas in focus while putting structured tables, SQL, and Python one click away.

![DataHorizon main window anatomy showing Header Strip, Command Band, Workbook Navigator, Formula Bar, Grid, and Status Bar](@root/assets/img/workspace-supplies.png)

## 1. Unified Header Strip

Running across the top beneath the native OS menu bar:

- **Quick Access buttons:** Save, Undo, and Redo.
- **Workbook title & storage badge:** Displays the current `.dhwb` filename and `SQLite • Managed` status.
- **Task tabs:** Six primary tabs (**Home**, **Insert**, **Formulas**, **Data**, **Python**, **View**) plus two contextual tabs (**Chart Design** and **Table & SQL**).
- **Command Palette trigger (<kbd>⌘K</kbd> / <kbd>Ctrl+K</kbd>):** Search and invoke any desktop command from the keyboard without hunting through menus.
- **Workspace mode switcher (`Sheets | Tables & SQL`):** Flip instantly between the freeform spreadsheet grid and the relational table & SQL workbench.

## 2. The Command Band & Density Modes

Instead of a tall multi-tier ribbon, DataHorizon uses a compact, task-grouped **Command Band** with semantic color-coded icons:

| Tab | Domain Accent | Key Commands |
| --- | --- | --- |
| **Home** | Emerald / Neutral | Clipboard (Copy, Cut, Paste Values/Formats), Format Painter, Font (Bold, Italic, Underline, Strikethrough), Borders & Fill, Alignment, Wrap & Merge/Unmerge, Number Formats (`$`, `%`, `.00`), Fill/Clear, Sort & Filter, Find, quick Chart & Python launchers |
| **Insert** | Violet / Emerald | Insert Chart (`Alt+F1`), Table from Selection (SQLite), Insert Rows/Columns, Add Sheet, Define Name, Enter Date/Time |
| **Formulas** | Emerald | Function Catalog (`fx`), AutoSum, Name Manager (range, expression & `LAMBDA` names), Pick Reference, Trace Precedents/Dependents, Recalculate Selection, Calc Jobs |
| **Data** | Sapphire | Sort & Filter List, Named List Views, Clear List View, Tables & Queries, Relationships, SQL Workbench, Import/Export (XLSX/ODS/CSV), Refresh Stored Data, Operation Jobs |
| **Python** | Amber | Python Workspace, Run Macro, Event Rules badge, Review & Approve (with live fingerprint status), Workbook Names, Receipts & Logs, Rule Issues |
| **View** | Violet | Freeze Panes, Auto-Fit Columns, Show Hidden, Portable Views, Dock toggles (Workbook Navigator, Chart Panel, Issues), Band Density toggle |

### Contextual Tabs

- **Chart Design** *(violet tint)* appears automatically whenever a chart is selected on a sheet.
- **Table & SQL** *(sapphire tint)* appears whenever you switch to a native structured table or saved SQL query—and hides the sheet formula bar because structured tables store typed database records rather than sheet formulas.

### Three Density Modes

Click the collapse chevron on the right of the Command Band (or press <kbd>⇧⌘R</kbd> / <kbd>Ctrl+Shift+R</kbd>) to cycle between:
1. **Expanded** (~58 px, icon + label — default)
2. **Compact** (~36 px, single icon row for taller grid viewports)
3. **Focus / Auto-Hide** (header strip only; clicking any tab reveals commands transiently)

> [!TIP]
> The native OS menu bar (**File, Edit, Insert, Format, Sheet, Data, Tools, View, Help**) and the <kbd>⌘K</kbd> / <kbd>Ctrl+K</kbd> Command Palette always remain available alongside the Command Band for full keyboard/screen-reader accessibility and menu-only actions such as **Insert → Table…** (Excel sheet tables) and **Data → AutoFilter**.

## 3. Workbook Navigator Dock

Docked on the left (toggleable via **View → Workbook Navigator**), the **Workbook Navigator** provides a unified tree of every object inside the active `.dhwb` workbook:

- **Sheets** — click to switch sheets, rename, duplicate, add, hide/unhide, or assign colored sheet tabs.
- **Tables** — native SQLite structured tables with column counts.
- **Saved Queries** — parameterized read-only SQL views (opening a saved query shows its definition without auto-executing it).
- **Python Modules** — stored workbook code modules (always inert until explicitly approved).

## 4. Formula Bar, Address Box & Function Helper

Directly above the spreadsheet grid:

- **Address / Name Box:** Shows the active cell coordinate (e.g. `D6`). Type any A1 coordinate or defined **Workbook Name** (workbook- or sheet-scoped range name) and press <kbd>Enter</kbd> to jump straight there.
- **`fx` Button:** Opens the searchable Function Catalog.
- **Formula Bar:** Syntax-colored editor supporting up to 64 KiB UTF-8 cell source. While editing a formula, clicking cells or dragging ranges on the grid inserts references directly with color-matched highlights, and pressing <kbd>F4</kbd> cycles relative/absolute `$` anchors.
- **Inline Function Helper:** Appears right beneath the active cell whenever you type a function call (`=XLOOKUP(`), letting you fill parameters interactively while reading live catalog documentation.

## 5. Command Palette & Inline Banners

Press <kbd>⌘K</kbd> (macOS) or <kbd>Ctrl+K</kbd> (Windows/Linux) to open the **Command Palette** and fuzzy-search commands, sheets, and actions.

![Command Palette and active projected list filter banner](@root/assets/img/command-palette-filter.png)

Non-blocking **Inline Banners** appear cleanly above the grid whenever an operational mode is active—for example:
- **Projected List View** (blue banner with one-click **Clear list view**)
- **Python Reference Picking** (amber banner showing `Picking a reference for Python · Esc to cancel`)
- **Rule Rejections / External SQLite Refresh notices** (coral/amber banners linking directly to the **Issues** dock)

## 6. Side-by-Side Windows & Docks

- **Chart Panel (Dock):** Opens on the right when editing a chart so you can adjust chart type, title, categories, series sources, axes, and legend with live updates.
- **Issues Dock:** Collects broken references, Find/Replace matches, formula errors, and Python rule rejections with clickable cell coordinates.
- **Python Workspace (Separate Window):** Opened via **Tools → Python workspace** (or the **Python** tab). Runs as a separate top-level window you can place side-by-side with your sheet while sharing the exact same REST session, Undo stack, and live reference picking.
- **Status Bar:** Shows the active selection summary (sum/average/count), native error-literal details when an error cell is selected, and live stored-calculation status (`Verifying stored results…` or `Calculating… N cell(s)`) while the background calculation worker runs.
