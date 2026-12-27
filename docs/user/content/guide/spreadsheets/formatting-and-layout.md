Formatting and sheet layout control how values and sheets look in the desktop grid and in exported XLSX/ODS files. Changing a format does not change stored numbers, dates, or formulas.

## Number & Display Formats

Use the number format buttons on the **Home** tab of the Command Band (**General**, **Two decimal places**, **Percentage (two decimal places)**, **More decimal places**, **Fewer decimal places**), the same items on the **Format** menu, or **Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>) for every option:

| Format | Example Input | Displayed Output | Notes |
| --- | --- | --- | --- |
| **General** | `3.5` | `3.5` | Shows the stored value without forced rounding. |
| **Number / Two decimal places** | `18` | `18.00` | 0–15 decimal places and an optional thousands separator; the stored value keeps full precision. |
| **More / Fewer decimals** | `3.14159` | `3.14` / `3.142` | Starts from the active cell's precision and changes it by one place. Percentages stay percentages. |
| **Currency** | `20.5` | `20.50 USD` | A three-letter currency label; the value stays numeric. |
| **Percentage** | `0.125` | `12.50%` | Displays the fraction as a percentage. Typing `12.5%` stores `0.125`. |
| **Date & Time** | `2026-12-07` | `2026-12-07` | `YYYY-MM-DD`, `MM/DD/YYYY`, `DD/MM/YYYY`, 24-hour time, and ISO date-and-time display formats. |
| **Text** | `00123` | `00123` | Keeps leading zeros and stops new entries from being read as numbers (also when the Text format comes from a row or column style). |
| **Custom** | `-1234.5` with `#,##0.00;[Red](#,##0.00)` | `(1,234.50)` *(red)* | Excel built-in and custom number format codes up to 512 UTF-8 characters, with multiple sections and section colors. |

### Format Menu Quick Items

The **Format** menu applies common formats to the selection without opening the dialog. Most of these items are also buttons on the **Home** tab:

- Number formats: **General**, **Text**, **Two decimal places**, **Percentage (two decimal places)**, **More decimal places**, **Fewer decimal places**.
- **Number format** submenu: **Number**, **Currency** (USD), **Percentage**, **Scientific**, **Date**, and **Time**, with the [keys of Excel](@root/reference/keyboard-shortcuts.html#formatting). For another currency, use **Format Cells…**. These items are not on the **Home** tab.
- Font: **Bold**, **Italic**, **Underline**, **Strikethrough**.
- Alignment: **Align left**, **Align center**, **Align right**, **Align top**, **Align middle**, **Align bottom**, **Wrap text**.
- Borders and fill: **All cell borders** (thin borders on every cell edge), **Clear cell borders**, **Cell background…**.
- **Clear formatting**, **Format painter**, and the merge commands described below.

### Custom Number Formats & Live Preview

Choose **Custom** in the **Category** list on the **Number** tab of **Format → Format Cells…**:

- **Presets and free-form codes:** Pick one of 11 presets (red negatives, currency with red parentheses, accounting, short and long dates, 12-hour time, elapsed time `[h]:mm:ss`, fraction, scientific) or type any Excel format code up to 512 UTF-8 characters.
- **Live preview:** As you edit the code, the **Preview** shows the active cell's value formatted with it, the section color that applies (`[Red]`, `[Blue]`, `[Color10]`, and so on), and any syntax or locale notes.
- **Multi-section codes and section colors:** Up to four sections (`positive;negative;zero;text`) and conditions such as `[>=1000]#,##0"K"`. A section color changes only the displayed text color, not the cell's stored text color.
- **Text-only codes (`@`):** A text-only custom format keeps later entries such as `00123` as Text.
- **Preservation:** A code DataHorizon cannot render displays as General but is kept unchanged when you save to XLSX or ODS.

> [!TIP]
> A custom format code replaces the named options (decimal places, thousands separator, currency label); a cell uses one or the other. To test a code from a terminal, run `datahorizon.cli <file> format-preview --code '…' --value …`. The workbook argument is required by the command line but is not opened.

## Fonts, Fills, Borders & Alignment

**Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>) has five tabs: **Number**, **Font**, **Alignment**, **Fill**, and **Border**.

- **Font:** Portable font families, sizes from `1.0` to `409.0` pt in `0.5`-pt steps, **Bold** (<kbd>⌘B</kbd> / <kbd>Ctrl+B</kbd>), **Italic** (<kbd>⌘I</kbd> / <kbd>Ctrl+I</kbd>), **Underline** (single with <kbd>⌘U</kbd> / <kbd>Ctrl+U</kbd>, or double), **Strikethrough** (<kbd>⇧⌘X</kbd> / <kbd>Ctrl+5</kbd>), superscript or subscript, and an RGB text color.
- **Alignment:** Horizontal (`Left`, `Center`, `Right`, `Justify`, `Fill`, `Center across selection`, `Distributed`), vertical (`Top`, `Middle`, `Bottom`, `Justify`, `Distributed`), indent (`0–15` in the dialog; imported files can use up to `250`), rotation (`-90°` to `+90°`), stacked vertical text, **Wrap text**, and shrink to fit. `Center across selection` centers text across the empty cells to its right that use the same alignment, without merging them.
- **Fill:** A solid RGB color, one of 17 Excel pattern fills with foreground and background colors, or a gradient. In the dialog a gradient is **Linear** (with a **Linear angle** of `0°–360°`) or **Path (radial)**, defined by a **Start color** and an **End color**.
- **Borders:** Set each edge (left, right, top, bottom) and the **Diagonal down (\\)** and **Diagonal up (/)** lines to one of 13 Excel line styles (`hair`, `thin`, `medium`, `thick`, `double`, `dashed`, `dotted`, `medium_dashed`, `dash_dot`, `medium_dash_dot`, `dash_dot_dot`, `medium_dash_dot_dot`, `slant_dash_dot`) or **None**, with a shared **Border color**.
- **Format painter:** Choose **Format → Format painter** (also on the **Home** tab), then click a destination cell or drag across an exact multiple of the copied pattern. <kbd>Esc</kbd> cancels. While the painter is active, clicks on a chart go to the cells underneath.

> [!NOTE]
> Gradients imported from XLSX files, or set through the REST API and Python SDK, can have **2 to 16 color stops**. XLSX export keeps every stop. ODS supports only two-color gradients, so ODS export writes the first and last stops and lists the change in the Conversion Report. Editing a gradient in the Format Cells dialog sets a two-stop gradient.

## Whole-Row & Whole-Column Styles

Select one or more **whole rows** or **whole columns** (click or drag the row or column headers), then apply formatting with **Format Cells…**, the **Home** tab buttons, the **Format** menu, or **Clear formatting**. DataHorizon stores this as a default style for those rows or columns instead of editing each cell:

- It works on very large ranges, such as a 1,000,000-row column, and is not subject to the 10,000-cell limit for direct cell edits.
- Styles combine property by property: column style, then row style, then the cell's own style. A cell's own formatting wins until you clear it.
- Formatting a whole column as **Text** makes new entries like `00123` stay Text.
- Each change is a single **Undo** step and does not run per-cell Python change hooks.

## Merged Cells

Select a rectangle and choose **Format → Merge & Center**, **Format → Merge cells**, or **Format → Unmerge cells** (**Merge & Center** and **Unmerge cells** are also on the **Home** tab):

- **Data-loss protection:** If cells other than the top-left cell contain values or formulas, DataHorizon asks before discarding them.
- **Navigation and editing:** Clicking or typing in a merged area edits its top-left cell, and arrow and <kbd>Tab</kbd> keys move across the merged area as one cell.
- **Row and column changes:** Inserting or deleting rows and columns moves, expands, or shrinks merged areas to match. Merges are kept in XLSX and ODS files.

## Row Heights, Column Widths & Hiding

From the **Sheet** menu (the **View** tab has **Fit columns to visible text** and **Show Hidden**, which shows all hidden rows and columns):

- **Row height… / Column width…:** Set exact pixel sizes for the selected rows or columns, or drag the header dividers.
- **Default row height… / Default column width…:** Set the sheet-wide default sizes.
- **Fit columns to visible text:** Resize the selected columns to fit the text currently visible in them.
- **Reset row and column sizes:** Return to the default sizes.
- **Hide selected rows / Hide selected columns** and **Show all hidden rows / Show all hidden columns:** Hide rows or columns without deleting their data. `SUBTOTAL(101–111, …)` and `AGGREGATE(…, 5|7, …)` skip hidden rows.

## Freeze Panes

Keep header rows and label columns visible while you scroll. Use the **View** menu:

- **View → Freeze top row**
- **View → Freeze first column**
- **View → Freeze panes above and left of active cell** (up to **64 rows** and **26 columns**)
- **View → Unfreeze panes**

The same four commands are on the **View** tab of the Command Band. Freezing is unavailable while a sort/filter list view is active, and **Freeze top row** / **Freeze first column** need row 1 / column A to be visible.

Charts anchored in a frozen row or column stay in place in that direction while the other cells scroll. Merged cells and cell styles display across the frozen and scrolling areas.

## Layout Stored in the Workbook vs. Local Preferences

- **Stored in the workbook:** Column widths, row heights, sheet default sizes, hidden rows and columns, frozen panes, merged cells, sheet visibility, and tab colors are saved in the `.dhwb` file and kept in XLSX and ODS files.
- **Stored on this computer:** Window layout, dock positions, Command Band density, and layout changes made while a workbook is open read-only or uses an older file format.
- **View → Save view in workbook** and **View → Load view from workbook** copy named list views and portable view settings into or out of the workbook file, for example to share them with a colleague.

See [Opening, Saving & Sharing Workbooks](@root/guide/interop/files-saving-and-sharing.html) for how file format versions affect older workbooks.

## Layout from the CLI

The managed CLI can apply the same layout settings. This example is self-contained:

<!-- doc-test: group=layout-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb set A1 "Quarterly Report"
# Freeze the first row and first column.
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb sheet-freeze --rows 1 --columns 1
# Widen column A, set row 1 to 32 px, and hide column D.
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb sheet-dimensions --column-width A:220 --row-height 1:32 --hide-columns D
# Merge A1:C1 and center the title, then list merged ranges.
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb merge A1:C1 --center
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb merges
# Bold every cell in row 1 with a whole-row style.
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb set-sheet-styles row 1 --style-json '{"bold":true}'
# Remove the merge again.
PYTHONPATH=service python3 -m datahorizon.cli layout.dhwb unmerge A1:C1
```

Use `sheet-freeze --rows 0 --columns 0` to unfreeze. On Windows, see [Build & Launch](@root/quick-start/installation.html) for running these commands in PowerShell, including how to quote JSON arguments.

## DataHorizon Settings

Open **Tools → Settings…** (on macOS, **DataHorizon → Settings…** or <kbd>⌘,</kbd>), or search for `Settings` in the Command Palette (<kbd>⇧⌘P</kbd> / <kbd>Ctrl+Shift+P</kbd>). The **DataHorizon Settings** dialog has three pages. Changes apply immediately; **Reset Defaults** restores the defaults.

- **General:** Explains that preferences are saved automatically in a local settings file and shows the **Preferences Storage Path**.
- **Formulas:**
  - **Show function helper on function edit** *(on by default)* opens the Function Helper below the active cell when you start or edit a function call. It stays in sync with the **Show on function edit** checkbox in the Function Helper itself.
  - **Show compact 1-line argument signature tooltip when helper is off** keeps a one-line argument hint visible while you edit formulas with the Function Helper turned off.
- **Appearance:** Has no settings of its own. It notes that Command Band density and the Workbook dock layout are managed from the **View** tab.
