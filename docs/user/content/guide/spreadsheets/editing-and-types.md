DataHorizon stores each cell's **value type** separately from its display formatting, so identifiers like `00123`, exact ISO dates, and database `NULL` values keep the type you entered.

## Explicit Value Types

| Kind | How to Enter | Stored Behavior |
| --- | --- | --- |
| **Text** | Type ordinary text, prefix with `'` (e.g. `'00123`), or format the cell as Text first | Keeps the exact string and leading zeros (up to 64 KiB of UTF-8 per cell). |
| **Number** | Type a finite decimal or scientific number (e.g. `42`, `3.14159`, `1.5e-3`) | Stored as a finite binary64 number. Non-finite inputs are rejected. |
| **Percent entry** | Type a number with a trailing `%` (e.g. `12.5%`) | Stored as the fraction (`0.125`) and displayed as a percentage (`12.50%`). Formulas see the full-precision fraction. |
| **Boolean** | Type `TRUE` or `FALSE` | Stored as a Boolean, distinct from the numbers `1` and `0`. |
| **Date / Time / Datetime** | Choose **Edit → Enter date/time…** (also on the **Insert** tab of the Command Band, or CLI `set --kind date\|time\|datetime`) | Explicit ISO values (`YYYY-MM-DD`, `HH:MM:SS[.ffffff]`, `YYYY-MM-DDTHH:MM:SS[.ffffff]`, no timezone offset). Ordinary typing keeps date-looking strings as Text. |
| **Error literal** | Enter an Excel error literal (`#DIV/0!`, `#N/A`, `#NAME?`, `#NULL!`, `#NUM!`, `#REF!`, `#VALUE!`, `#SPILL!`, `#CALC!`) or use CLI `set --kind error` | Stored as an error value. It propagates through formulas like an Excel error and shows a tooltip in the grid. |
| **Formula** | Start with `=` (e.g. `=SUM(D2:D4)`) | Keeps the editable formula source (up to 64 KiB) alongside its result. |
| **Blank vs. Empty Text vs. NULL** | Clear a cell for blank; store empty text with an explicit Text kind (for example CLI `set A1 "" --kind text`); set `NULL` through the API, CLI `set A1 "" --kind null`, or structured tables | Stored distinctly, so relational workflows and `ISBLANK` can tell them apart. |

> [!TIP]
> Confirming a cell edit **without changing it** keeps its existing type (including `NULL` vs. blank, and numbers in Text-formatted cells) and does not run input-change Python hooks.

### Entering Localized Values

Choose **Data → Enter localized value…** to convert a value typed in a regional format before it is stored:

1. Type the **Source value** (for example `1.234,5` or `31/12/2026`).
2. Pick the **Type** (`number`, `date`, `time`, `datetime`, or `timestamp_utc`) and the **Conversion profile** (`invariant`, `en_US`, `de_DE`, or `fr_FR`).
3. Click **OK**, then review the **Review value conversion** prompt, which shows the value and type that will be stored, and click **Yes**.

The CLI equivalent is `set <address> <value> --locale <profile> --kind <type>` (for `number`, `date`, `time`, and `datetime`).

## Editing Cells & Draft Safety

- Press <kbd>Enter</kbd> to submit a cell or formula-bar draft, or <kbd>Esc</kbd> to cancel it.
- Type an A1 address, range, or **Workbook Name** in the Address Box and press <kbd>Enter</kbd> to jump there.
- **Draft protection:** Switching cells or sheets with an unsubmitted draft asks whether to **Save**, **Discard**, or **Cancel**. Moving focus to another window keeps your draft.
- **Rejected edits:** If a required Python rule or validation check rejects an in-cell edit, DataHorizon restores your draft in the formula bar so you can correct and resubmit it.
- **Long cell inputs:** The grid shows a short preview first (with an ellipsis until loaded) and loads the full input (up to 64 KiB) before you can edit it.

## Copy, Cut & Paste

Select a rectangular range (up to **10,000 cells** and 4 MiB of data) for clipboard operations:

- **Copy (<kbd>⌘C</kbd> / <kbd>Ctrl+C</kbd>):** Keeps formulas and value types for pasting inside DataHorizon, and also places the displayed values on the system clipboard as tab-separated text for other applications. Copying a blank cell pastes a blank cell.
- **Cut (<kbd>⌘X</kbd> / <kbd>Ctrl+X</kbd>)** leaves the source cells in place until you **Paste**, then moves them in one operation on the same sheet. Direct references and named ranges follow the moved cells. If the selection cuts through a referenced range, include the whole range or use Copy. Cut supports a full paste only. Use Copy for values-only or formats-only paste.
- **Paste (<kbd>⌘V</kbd> / <kbd>Ctrl+V</kbd>):** Adjusts relative references (`A1`) and keeps absolute parts (`$A$1`, `$A1`, `A$1`) and text inside quotes unchanged.
- **Edit → Paste values only** (<kbd>⇧⌘V</kbd> / <kbd>Ctrl+Shift+V</kbd>): Pastes formula results while keeping the destination cell styles. It refuses to paste formula errors or results that are still calculating, so an error is not stored as plain text.
- **Edit → Paste formats only:** Copies display styles (number format, font, alignment, wrap, borders, fill) without changing stored values or formulas.

## Fill & Numeric Series

Select the range to fill, including the source cells, then use the **Edit** menu (**Fill down** is also on the **Home** tab):

| Command | Shortcut | What it does |
| --- | --- | --- |
| **Edit → Fill down** | <kbd>Ctrl+D</kbd> (<kbd>⌘D</kbd> on macOS) | Copies each cell in the top row of the selection down its column. |
| **Edit → Fill right** | <kbd>Ctrl+R</kbd> (<kbd>⌘R</kbd> on macOS) | Copies each cell in the first column of the selection across its row. |
| **Edit → Fill from top-left** | None | Copies the top-left cell into every cell of the selection. |
| **Edit → Fill numeric series…** | None | Starts from a numeric top-left cell and adds a **Step** you enter, filling the selection in row-major order (left to right, then down). |

Fills copy values, formulas, and cell formatting. Formulas are adjusted for their new position, as with Paste.

> [!NOTE]
> The Fill right key combination is shared with other commands on some platforms: with **Refresh stored data** on macOS (<kbd>⌘R</kbd>) and GNOME, and with **Replace all in selection…** on KDE. If the shortcut does not fill, choose **Edit → Fill right** from the menu. See [Keyboard Shortcuts](@root/reference/keyboard-shortcuts.html) for the bindings on each platform.

## Clear Commands

| Command | Removes | Keeps |
| --- | --- | --- |
| **Edit → Clear contents** (<kbd>Delete</kbd>; <kbd>fn+Delete</kbd> on a Mac keyboard), also on the **Home** tab | Stored values and formulas | Cell styles |
| **Edit → Clear all (contents and formats)** | Values, formulas, and cell styles | Nothing in the selected cells |
| **Format → Clear formatting** | Direct cell styles | Values and formulas |

## Find & Replace

Select the rectangle to search first. Both commands work only inside the current selection.

- **Edit → Find in selection…** (<kbd>⌘F</kbd> / <kbd>Ctrl+F</kbd>) asks for the text to find, then whether to search the **Stored input / formula source** or the **Displayed value**. Matching is **case-sensitive**.
- The match count and the first 500 matching addresses appear in the **Issues** dock, and the first match is selected.
- **Edit → Find next in results** and **Edit → Find previous in results** step through the matches (<kbd>F3</kbd> / <kbd>Shift+F3</kbd> on Windows, <kbd>⌘G</kbd> / <kbd>⇧⌘G</kbd> on macOS; Linux uses your desktop's standard Find Next keys).
- **Edit → Replace all in selection…** (<kbd>Ctrl+H</kbd> on Windows and GNOME, <kbd>Ctrl+R</kbd> on KDE, no default shortcut on macOS) runs the same search, asks for the **Replacement text**, and shows the number of matching cells in a **Review Replace All** prompt before it replaces them all in one operation.
- A required Python rule can reject the whole replacement. Replacing inside formula results is blocked; search the formula source to change a formula.
- Replacing displayed text keeps Text values as Text (including leading zeros). Every replacement is checked against the 64 KiB cell limit before anything is changed.

## Undo & Redo

Use **Edit → Undo** (<kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd>) and **Edit → Redo** (<kbd>⇧⌘Z</kbd> on macOS, <kbd>Ctrl+Y</kbd> on Windows, <kbd>Ctrl+Shift+Z</kbd> on Linux).

**Undoable steps** include cell edits, paste, fill, clear, Replace all, cell formatting (including whole-row and whole-column styles), merges, sheet tab colors and hiding, charts, Excel sheet tables and AutoFilter, structured table record edits, and the data edits made by an approved atomic Python macro (one step per macro run).

**Structural changes clear Undo and Redo**, whatever their size:

- inserting or deleting rows or columns;
- adding, renaming, moving, duplicating, or deleting a sheet, and importing a whole workbook;
- saving or deleting a Workbook Name;
- creating, changing, or dropping structured tables, indexes, and relationships, repairing orphans, and saving, renaming, or deleting saved queries;
- saving or deleting a Python module or event binding.

The exception is a sheet or name that a [SQL source](../relational/sql-queries-and-views.html#querying-sheet-data) reads. There you can undo changes of rows, columns, the sheet name, the sheet itself, and the name.

How history is kept:

- Up to **100 steps** and **16 MiB** of history are kept per workbook; the oldest steps are dropped first.
- History is cleared when DataHorizon detects that the file was changed outside DataHorizon (for example with `sqlite3`).
- History belongs to the workbook in the running service and is **shared by every client attached to that service**. An Undo sent from the CLI, the Python SDK, or another desktop window can undo the most recent edit made by someone else.
- History is not saved in the `.dhwb` file.
