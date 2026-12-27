This page describes how to use DataHorizon from the keyboard and with a screen reader, and what has and has not been tested.

> [!IMPORTANT]
> **Screen-reader support has not been qualified.** DataHorizon's controls have accessible names and the grid announces the current cell, and automated tests check those names. No one has yet run an acceptance pass with VoiceOver (macOS), NVDA (Windows), or Orca (Linux). Expect gaps, and please report them.

## Working From the Keyboard

- **Every Command Band button is also a menu item.** The menu bar (**File, Edit, Insert, Format, Sheet, Data, Tools, View, Help**) reaches the same commands from the keyboard, plus some that are only in the menus.
- **The Command Palette finds commands by name.** Press <kbd>⇧⌘P</kbd> (macOS) or <kbd>Ctrl+Shift+P</kbd> (Windows/Linux), type part of a command, sheet, structured table, saved query, or macro name, move with <kbd>↑</kbd>/<kbd>↓</kbd> (or <kbd>PgUp</kbd>/<kbd>PgDn</kbd> for five at a time), and press <kbd>Enter</kbd>.
- **The address box moves you anywhere.** Click it, or tab to it, type a cell (`D6`), a range (`B2:D20`), or a Workbook Name, and press <kbd>Enter</kbd>.
- **Data boundaries work like other spreadsheets.** <kbd>Ctrl</kbd>+Arrow (<kbd>⌘</kbd>+Arrow on macOS) jumps to the edge of the data; add <kbd>Shift</kbd> to extend the selection.

The full list is in [Keyboard Shortcuts](../../reference/keyboard-shortcuts.html).

## Reading the Current Cell

The grid is not exposed to assistive technology as a table of cells, because a sheet can be far larger than what is on screen. Instead, use these:

- **View → Read current cell…** (<kbd>⇧⌘I</kbd> on macOS, <kbd>Ctrl+Shift+I</kbd> on Windows and Linux) opens a **Current cell** message with the cell's address and displayed value in plain text, for example `D6: 18.00`. It also reports:
  - `Blank` for an empty cell;
  - `Calculating stored formula; input retained` while a formula is being recalculated;
  - `Error value #DIV/0!` (or another error) for an error value;
  - the error message, when a formula cannot be evaluated.

  Values longer than 256 characters are shortened and marked `(value shortened)`.
- **The grid's accessible description** (named **Spreadsheet**) also gives the current cell's address and value, followed by a reminder to use the address box, the formula editor, or Read current cell.
- **The formula editor** (named **Cell input or formula**) holds what you typed into the cell, including the formula text. The line below it (named **Formula references and parentheses**) lists the references in the formula being edited.

## Named Controls

These controls have accessible names you can search for or jump to with your screen reader:

| Control | Accessible name |
| --- | --- |
| Address box | Cell address or name |
| Formula editor | Cell input or formula |
| In-cell editor | Cell *address* input, for example `Cell A1 input` |
| Sheet tabs | Worksheets |
| Tabs of open views | Open views |
| Storage badge | Workbook storage: *badge text* |
| Python approval badge | Python code approval status: *status* |
| Calculation badge | Calculation status: *status* |
| Status bar message | Storage and calculation status |
| Selection summary | Selection summary |
| Active filter summary | Active sort and filter criteria |
| Issues dock | Operation and calculation issues |
| Workbook dock tree | Workbook objects |

Items in the **Workbook** dock announce their type, for example `Sheet Supplies`, `SQLite table Orders, 4 columns`, or `Python module supplies, Unapproved`.

In the **Sort and filter source rectangle** dialog, each criterion field is named by its row and role, for example `Filter 1 source column`, `Filter 1 comparison`, `Filter 1 value type`, and `Filter 1 value`.

## Function Helper

The Function Helper opens below the active cell while you type a function call. Each parameter field is named by its position, parameter name, and whether it is required, for example `Parameter 1: number1 (required)`.

- <kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> move between parameter fields.
- <kbd>Enter</kbd> applies the parameters to the formula.
- <kbd>Esc</kbd> closes the helper without changing the formula.
- <kbd>F4</kbd> in a parameter field cycles a reference through `$A$1`, `A$1`, `$A1`, and `A1`.

To stop the helper from opening automatically, clear **Show on function edit** in the helper, or **Show function helper on function edit** in **DataHorizon Settings → Formulas**.

## Charts Without a Mouse

You can insert, select, move, resize, edit, and delete charts from the keyboard:

1. Select the data and press <kbd>Alt+F1</kbd> (<kbd>⌥F1</kbd> on macOS) to insert a chart. The new chart is selected and the **Chart** panel opens.
2. Press <kbd>Ctrl+Alt+C</kbd> (<kbd>⌥⌘C</kbd>) to select the next chart on the sheet, or <kbd>Ctrl+Alt+Shift+C</kbd> (<kbd>⇧⌥⌘C</kbd>) for the previous one.
3. With a chart selected:
   - Arrow keys move it 8 pixels; add <kbd>Alt</kbd> (<kbd>⌥</kbd>) to move 1 pixel.
   - <kbd>Shift</kbd>+Arrow resizes it; add <kbd>Alt</kbd> (<kbd>⌥</kbd>) for 1-pixel steps.
   - <kbd>Enter</kbd> opens the **Chart** panel with focus on the chart's name.
   - <kbd>Shift+F10</kbd> or the Menu key opens the chart's context menu (**Edit Chart**, **Bring to Front**, **Send to Back**, **Delete**).
   - <kbd>Delete</kbd> or <kbd>Backspace</kbd> deletes it; <kbd>Esc</kbd> deselects it.
4. In the **Chart** panel, fields are named by what they hold, such as **Name**, **Title**, **Grouping**, **Legend**, and `Series 1 Values`. While you pick a range for a field, <kbd>Enter</kbd> applies it and <kbd>Esc</kbd> cancels.

## Known Limitations

- **No qualified screen-reader pass yet**, as noted at the top of this page.
- **Grid cells are not a navigable accessibility table.** Use Read current cell, the address box, and the formula editor.
- **macOS Clear contents** is bound to Forward Delete (<kbd>fn+Delete</kbd>), not the **delete** key.
- **<kbd>⌘R</kbd> / <kbd>Ctrl+R</kbd>** is assigned to two commands on macOS and some Linux desktops and may do nothing; see [Keyboard Shortcuts](../../reference/keyboard-shortcuts.html).

If something cannot be done from the keyboard or is announced incorrectly, report it with your operating system, screen reader, and the steps you followed.
