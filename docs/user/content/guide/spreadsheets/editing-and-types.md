DataHorizon keeps your **stored cell value types** explicit and separate from display formatting, so identifiers like `00123`, exact ISO dates, and database `NULL` values are never silently mangled.

## Explicit Value Types

| Kind | How to Enter | Stored Behavior |
| --- | --- | --- |
| **Text** | Type ordinary text, prefix with `'` (e.g. `'00123`), or pre-format a cell as Text | Preserves exact UTF-8 string and leading zeros (up to 64 KiB UTF-8 per cell). |
| **Number** | Type a finite decimal or scientific number (e.g. `42`, `3.14159`, `1.5e-3`) | Stored as finite binary64. Non-finite inputs are rejected. |
| **Percent entry** | Type a number with a trailing `%` (e.g. `12.5%`) | Stored numerically as the fraction (`0.125`) with percentage presentation (`12.50%`), preserving full precision in formulas. |
| **Boolean** | Type `TRUE` or `FALSE` | Stored as native Boolean; distinct from numbers `1`/`0` in strict comparisons. |
| **Date / Time / Datetime** | Choose **Edit → Enter date/time…** (or CLI `--kind date\|time\|datetime`) | Explicit ISO values (`YYYY-MM-DD`, `HH:MM:SS[.ffffff]`, `YYYY-MM-DDTHH:MM:SS[.ffffff]`, no timezone offset). Ordinary typing keeps date-looking strings as Text. |
| **Error literal** | Enter a canonical Excel error literal (`#DIV/0!`, `#N/A`, `#NAME?`, `#NULL!`, `#NUM!`, `#REF!`, `#VALUE!`, `#SPILL!`, `#CALC!`) or CLI `--kind error` | Stored natively as `kind = "error"` (native format v13), propagates through formulas like Excel error values, and displays contextual tooltips/status hints in the grid. |
| **Formula** | Start with `=` (e.g. `=SUM(D2:D4)`) | Preserves editable formula source (up to 64 KiB) alongside evaluated value. |
| **Blank vs. Empty Text vs. NULL** | Clear a cell for absent/blank; enter explicit `""` for empty text; set `NULL` via API/tables | Stored distinctly so relational workflows and `ISBLANK` behave predictably. |

> [!TIP]
> Confirming an **unchanged** cell edit preserves its existing native kind (including `NULL` vs. absent and automatic numbers with Text formatting) and does **not** fire input-change Python hooks.

## Editing Cells & Draft Safety

- Press <kbd>Enter</kbd> to submit a cell or formula-bar draft, or <kbd>Esc</kbd> to cancel it.
- Type an A1 address or **Workbook Name** in the Address Box and press <kbd>Enter</kbd> to jump directly there.
- **Draft protection:** Switching cells or sheets with an unsubmitted draft asks whether to **Save**, **Discard**, or **Cancel**; simply losing window focus keeps your draft intact.
- **Rejected edits:** If a required Python rule or validation check rejects an in-cell edit, DataHorizon restores your draft in the formula bar so you can fix and resubmit it without retyping.
- **Long cell inputs:** The grid fetches bounded display previews first (showing an ellipsis until loaded) and loads full long inputs (up to 64 KiB) before enabling editing.

## Copy, Cut & Paste

Select any rectangular range (up to **10,000 cells** within the 4 MiB response limit) for clipboard operations:

- **Copy (<kbd>⌘C</kbd> / <kbd>Ctrl+C</kbd>):** Retains formulas and native types in DataHorizon's internal clipboard while also exporting displayed TSV to external applications. Copying an absent cell preserves blank semantics.
- **Cut (<kbd>⌘X</kbd> / <kbd>Ctrl+X</kbd>):** Keeps the source cells intact until you commit an atomic **Paste**. Same-sheet formula references targeting the moved block follow the bounded formula-aware move contract. Cut supports full paste only; use Copy for values-only or formats-only paste.
- **Paste (<kbd>⌘V</kbd> / <kbd>Ctrl+V</kbd>):** Translates relative cell references (`A1`) while preserving absolute components (`$A$1`, `$A1`, `A$1`) and string literals.
- **Paste Values:** Pastes evaluated values while keeping destination cell styles. Refuses to paste formula errors or pending calculations so errors are never silently frozen as text.
- **Paste Formats:** Copies only display styles (number format, font, alignment, wrap, borders, fill) without altering stored values or formulas.

## Directional Fill & Numeric Series

- **Fill Down / Fill Right / Fill Up / Fill Left:** Replicates values, styles, and offset-translated formulas across a selected rectangle.
- **Numeric Series:** Generate arithmetic step sequences across a selected span explicitly from the **Edit / Home** fill controls.

## Clear Commands

Under **Edit / Home → Clear**:
- **Clear contents:** Removes stored values/formulas while keeping cell styles.
- **Clear formatting:** Removes direct styles while keeping values/formulas.
- **Clear all:** Removes both contents and formatting.

## Find & Replace

Open **Edit → Find / Replace…** (<kbd>⌘F</kbd> / <kbd>Ctrl+F</kbd>):
- Searches **case-sensitively** within the selected rectangle against either **stored source** or **displayed values**.
- Match counts and clickable locations appear in the **Issues** dock.
- Display replacement preserves Text typing and leading zeros; numeric, boolean, and formula edits use stored-source replacement.
- Every replacement is preflight-checked against the 64 KiB UTF-8 cell limit before committing.

## Undo & Redo

- Ordinary cell edits, formatting, copy/paste, fills, chart edits, structured table record edits, and approved atomic Python macros all participate in session **Undo (<kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd>)** and **Redo (<kbd>⇧⌘Z</kbd> / <kbd>Ctrl+Y</kbd>)**.
- Large structural changes (whole-row/column insert/delete, sheet duplication/deletion, whole-workbook import, and table schema rebuilds) explicitly warn before clearing session history on commit.
