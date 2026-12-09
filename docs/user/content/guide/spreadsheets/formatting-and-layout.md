Formatting and sheet geometry control how values and sheets appear in the desktop grid and in exported XLSX/ODS files without altering the underlying stored numbers, dates, or formulas.

## Number & Display Formats

Open **Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>) or use the quick format buttons on the **Home** tab of the Command Band:

| Format | Example Input | Displayed Output | Notes |
| --- | --- | --- | --- |
| **General / Auto** | `3.5` | `3.5` | Displays stored value cleanly without forced rounding. |
| **Number / Two decimal places (`.00`)** | `18` | `18.00` | Supports 0–15 decimal places and thousands separator while preserving full binary64 precision. |
| **More / Fewer decimals** | `3.14159` | `3.14` / `3.142` | Adjusts display decimal places step by step. |
| **Currency (`USD`, `EUR`, …)** | `20.5` | `20.50 USD` | Explicit 3-letter currency label; value stays numeric. |
| **Percentage (`%`)** | `0.125` | `12.50%` | Numeric fraction `0.125` renders as `12.50%` (and typing `12.5%` stores `0.125` automatically). |
| **Date & Time** | `2026-12-07` | `2026-12-07` | ISO, `MM/DD/YYYY`, `DD/MM/YYYY`, 24-hour time, and ISO datetime display formats. |
| **Text** | `00123` | `00123` | Retains leading zeros and prevents numeric reinterpretation (including when inherited from a column/row default style). |
| **Custom (v12)** | `-1234.5` with `#,##0.00;[Red](#,##0.00)` | `(1,234.50)` *(red)* | Full Excel ECMA-376 built-in (`0–49` + CJK) and custom format codes up to 512 UTF-8 chars with multi-section rules and section colors. |

### Custom Number Formats & Live Preview (v12)

Select **Custom** on the **Number** tab of **Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>) to author or pick custom Excel number-format codes:

- **11 built-in presets & freeform editor:** Choose from common accounting, currency, signed/red-negative, date/time, elapsed-time (`[h]:mm:ss`), scientific, and fraction templates, or enter any ECMA-376 format code up to `512` UTF-8 characters.
- **Debounced live preview:** As you edit the format code, the dialog calls `POST /v1/format/preview` on the active cell's value and shows the live formatted output, resolved section color (`[Red]`, `[Blue]`, `[Color10]`, etc.), and any syntax or locale approximation notes.
- **Multi-section codes & section colors:** Supports up to four sections (`positive;negative;zero;text`) and conditional brackets (e.g. `[>=1000]#,##0"K"`). Section colors override the effective display text color without mutating the cell's stored `text_color`.
- **Single-section text codes (`@`):** Applying a text-only custom format keeps subsequent auto-typed entries (like `00123`) as Text.
- **Lossless preservation:** Unrecognized custom format codes display cleanly as General while remaining preserved verbatim on XLSX/ODS round-trips.

> [!TIP]
> Custom number formats (`format: "custom"` + `number_format`) are mutually exclusive with named format options (`decimals`, `grouping`, `currency`). You can also test codes from the terminal with `datahorizon.cli <file> format-preview --code '...' --value ...`.

## Fonts, Fills, Borders & Alignment

**Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>) exposes five tabs (**Number**, **Font**, **Alignment**, **Fill**, **Border**):

- **Font:** Portable font families, half-point font sizes (`1.0` to `409.0` pt in `0.5`-pt increments), **Bold** (<kbd>⌘B</kbd> / <kbd>Ctrl+B</kbd>), **Italic** (<kbd>⌘I</kbd> / <kbd>Ctrl+I</kbd>), **Underline** (`Single` via <kbd>⌘U</kbd> / <kbd>Ctrl+U</kbd>, or `Double`), **Strikethrough**, **Superscript / Subscript**, and RGB text color.
- **Alignment:** Horizontal (`Left`, `Center`, `Right`, `Justify`, `Fill`, `Center across selection`, `Distributed`), vertical (`Top`, `Middle`, `Bottom`, `Justify`, `Distributed`), **Indent** (`0–250` levels; `0–15` in the dialog), **Rotation** (`-90°` to `+90°`), **Stacked vertical text**, **Wrap text**, and **Shrink to fit**. `Center across selection` visually centers text across contiguous empty `Center across selection` cells to the right within the viewport without merging cells.
- **Fill:** Solid RGB background fills, all **18 Excel pattern fills** (`light_grid`, `dark_down`, `light_trellis`, `gray125`, etc. with foreground/background colors), and **Linear** (`0°–360°`) or **Path (radial)** gradient fills (2–16 color stops).
- **Borders:** All **14 Excel border line styles** (`hair`, `thin`, `medium`, `thick`, `double`, `dashed`, `dotted`, `medium_dashed`, `dash_dot`, `medium_dash_dot`, `dash_dot_dot`, `medium_dash_dot_dot`, `slant_dash_dot`), per-edge and shared RGB border colors, and independent **diagonal down (`\`)** and **diagonal up (`/`)** borders.
- **Format Painter:** Click **Format Painter** on the **Home** tab to copy styling from a cell or range and click or drag across an exact multiple to apply it. (While Format Painter is active, clicks pass cleanly through chart overlays to reach cells underneath.)

## Whole-Row & Whole-Column Default Styles

When you select one or more **whole rows** or **whole columns** (by clicking or dragging row/column headers) and apply formatting—via **Format Cells…**, Command Band **Bold / Italic / Underline / Strikethrough / Fill / Borders**, or **Clear formatting**—DataHorizon updates the sheet's compact RLE default styles (`sheet_styles`) in `O(log K)` metadata rather than enumerating individual cell edits.

- Safe and instant even on 1,000,000-row columns (never blocked by the 10,000-cell direct edit limit).
- Effective styles cascade property-by-property: **column default → row default → explicit cell style**. Existing cell-level overrides continue to win until cleared.
- Formatting a whole column as **Text** ensures new auto-typed entries like `00123` are stored as text automatically.
- Participates in single-step **Undo / Redo** without firing per-cell `on_change` Python hooks.

## Merged Cells

Select a contiguous rectangle and use **Format → Merge & Center**, **Format → Merge cells**, or **Format → Unmerge cells** (also on the **Home** Command Band tab):

- **Data-loss protection:** If non-anchor cells in the rectangle contain values or formulas, DataHorizon asks for explicit confirmation before discarding them.
- **Navigation & editing:** Clicking or typing on a merged area targets the top-left anchor cell; arrow/Tab navigation steps cleanly across the span.
- **Structural safety:** Inserting or deleting rows/columns shifts, expands, or shrinks merges automatically and preserves merge integrity across Undo/Redo and XLSX/ODS round-trips.

## Row Heights, Column Widths, Defaults & Hiding

Under the **Sheet** menu and **View** Command Band tab:

- **Row height… / Column width…:** Set explicit pixel dimensions for selected rows or columns (or drag header dividers directly).
- **Default row height… / Default column width…:** Configure sheet-wide baseline cell dimensions.
- **Fit columns to visible text:** Auto-sizes selected columns to fit visible cell contents.
- **Reset row and column sizes:** Restores default sheet geometry.
- **Hide / Show rows and columns:** Hides rows or columns without deleting stored data. Hidden rows are respected automatically by `SUBTOTAL(101–111, ...)` and `AGGREGATE(..., 5|7, ...)`.

## Freeze Panes (`64 × 26`)

Keep header rows and leading label columns visible while scrolling large sheets:

- Use **View → Freeze Top Row**, **View → Freeze First Column**, or **View → Freeze Panes** (at the current cell, up to **64 frozen rows** and **26 frozen columns**).
- Charts anchored inside a frozen row or column stay pinned in that frozen direction while scrolling cells pass beneath them.
- Merged cells and wider cell styles render seamlessly across frozen and scrollable panes.

## Native Sheet Geometry vs. Local Preferences

DataHorizon automatically persists sheet geometry (column widths, row heights, sheet defaults, hidden rows/columns, frozen panes, merged cells, sheet visibility, and tab colors) inside the `.dhwb` workbook on writable v10+ workbooks:

- **Workbook-stored geometry & styles** travel with the `.dhwb` file and round-trip through XLSX and ODS automatically.
- **Local view state** (window geometry, active dock layout, Command Band density, and presentation overrides on read-only or legacy workbooks) stays stored locally per workstation.
- **View → Save view in workbook / Load view from workbook** remains available for explicitly transferring named list views and portable view state on legacy files.

## App Settings

Open **Tools → Settings…** (on macOS, **DataHorizon → Settings…** / <kbd>⌘,</kbd>, or search `Settings` in the <kbd>⌘K</kbd> Command Palette) to configure desktop-wide preferences:

- **General:** Shows local settings storage location and general desktop options.
- **Formulas:**
  - **Show function helper on function edit** *(ON by default)* — controls whether the inline Function Helper opens automatically when you type a function call. Synced live with the checkbox inside the Function Helper dialog itself.
  - **Show compact signature tooltip when helper is off** — keeps a lightweight signature hint available if you prefer disabling the full Function Helper dialog.
- **Appearance:** Command Band density defaults and interface polish preferences.
