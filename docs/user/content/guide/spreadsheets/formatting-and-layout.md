Formatting controls how values appear in the grid and in exported XLSX/ODS files without altering the underlying stored numbers, dates, or formulas.

## Number & Display Formats

Open **Format → Format Cells…** (<kbd>⌘1</kbd> / <kbd>Ctrl+1</kbd>) or use the quick format buttons on the **Home** tab of the Command Band:

| Format | Example Input | Displayed Output | Notes |
| --- | --- | --- | --- |
| **General / Auto** | `3.5` | `3.5` | Displays stored value cleanly without forced rounding. |
| **Two decimal places (`.00`)** | `18` | `18.00` | Preserves full binary64 precision for formulas and exports. |
| **More / Fewer decimals** | `3.14159` | `3.14` / `3.142` | Adjusts display decimal places step by step. |
| **Currency (`$`)** | `20.5` | `$20.50` | Displays monetary presentation; value stays numeric. |
| **Percentage (`%`)** | `0.125` | `12.50%` | Numeric fraction `0.125` renders as `12.50%` (and typing `12.5%` stores `0.125` automatically). |
| **Text** | `00123` | `00123` | Retains leading zeros and prevents numeric reinterpretation. |

## Fonts, Alignment, Wrap, Borders & Fill

- **Text styling:** Bold, italic, font sizing, text color, and cell background fill.
- **Alignment & Wrap:** Horizontal/vertical alignment and **Format → Wrap text** for multi-line text cells.
- **Borders:** Apply **All cell borders** (box grid), specific border edges via **Format Cells…**, or **Clear cell borders**.
- **Format Painter:** Click the **Format Painter** icon on the **Home** tab to copy styling from the active cell and click or drag across destination cells to apply it. (While Format Painter is active, clicks pass cleanly through chart overlays to reach cells underneath.)

## Row Heights, Column Widths & Hiding

Under the **Sheet** menu and **View** Command Band tab:

- **Row height… / Column width…:** Set explicit pixel dimensions for the selected rows or columns (or drag header dividers directly).
- **Fit columns to visible text:** Auto-sizes selected columns to fit visible cell contents.
- **Reset row and column sizes:** Restores default sheet geometry (`64 × 20` px default cell metrics).
- **Hide selected rows / Hide selected columns:** Hides rows or columns from display without deleting stored data.
- **Show all hidden rows / Show all hidden columns:** Restores hidden spans immediately.

## Freeze Panes

Keep headers or label columns visible while scrolling large sheets:

- Use **View → Freeze Panes** to lock top header rows and/or leading columns in place.
- Charts anchored inside a frozen row or column stay pinned in that frozen direction while scrolling cells pass beneath them.

## Portable Views vs. Local Preferences

DataHorizon distinguishes personal window layout from workbook-shared view preferences:

- **Local view state** (window geometry, active dock layout, Command Band density) is stored locally per workstation.
- **Portable view preferences** (column widths, row heights, hidden rows/columns, freeze panes, named list views) can be explicitly saved inside the `.dhwb` workbook using **View → Save view in workbook** and restored via **View → Load view from workbook**.

## App Settings

Open **Tools → Settings…** (on macOS, **DataHorizon → Settings…** / <kbd>⌘,</kbd>, or search `Settings` in the <kbd>⌘K</kbd> Command Palette) to configure desktop-wide preferences:

- **General:** Shows local settings storage location and general desktop options.
- **Formulas:**
  - **Show function helper on function edit** *(ON by default)* — controls whether the inline Function Helper opens automatically when you type a function call. Synced live with the checkbox inside the Function Helper dialog itself.
  - **Show compact signature tooltip when helper is off** — keeps a lightweight signature hint available if you prefer disabling the full Function Helper dialog.
- **Appearance:** Command Band density defaults and interface polish preferences.
