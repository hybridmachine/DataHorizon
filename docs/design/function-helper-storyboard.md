# Function Helper Dialog — Feature Storyboard

Status: Draft 0.1, December 5, 2026. Visual and interaction storyboard for review
and iteration. No desktop or service implementation code has been changed; Qt 6
Widgets with C++ remains the desktop GUI stack across Windows, macOS, and Linux.

This storyboard extends DataHorizon's modernized desktop visual language
([modern-ui-storyboard.md](modern-ui-storyboard.md)) and existing formula
editing controls (`desktop/formulaeditor.h`, `desktop/formulapoint.h`,
`desktop/functionhelp.h`).

The companion 8-page landscape pixel-accurate storyboard PDF lives at
[output/pdf/datahorizon-function-helper-storyboard.pdf](../../output/pdf/datahorizon-function-helper-storyboard.pdf).

---

## 1. Feature summary & goals

When a user starts typing a formula function (for example `=VLOOKUP(` or
accepting a function from autocomplete), a compact, non-modal **Function Helper**
dialog opens directly below the edited cell:

1. **Parameter fields (top section):** A structured list of the function's
   parameters with editable input fields that stay synchronized with the formula
   text in the cell and formula bar—and support point-and-click cell/range
   selection on the grid.
2. **Function documentation (bottom section):** Below the parameter fields, a
   scrollable documentation pane displaying the function's signature, summary,
   usage rules, and examples from the live `/v1/functions` catalog.
3. **Top-right close button (`X`):** Immediately dismisses the helper for the
   current edit without changing the user's preference or cancelling the active
   cell edit.
4. **Convenience toggle (`Show on function edit`):** A checkbox inside the
   dialog, **checked by default**. Unchecking it disables automatic display on
   all subsequent function edits.
5. **App Settings control:** Users can turn the feature off—or turn it back on
   after unchecking the inline box—in **App Settings**.

---

## 2. End-to-end user flow

```mermaid
flowchart TD
    A["User edits cell (in-cell or Formula Bar)"] --> B["Types '=' + function name + '(' or accepts autocomplete"]
    B --> C{"Setting: Show on function edit?"}
    C -- "OFF" --> D["No helper dialog opens; user continues typing normally"]
    C -- "ON (default)" --> E["Function Helper opens below active cell"]
    E --> F["User enters values in parameter fields or picks cells/ranges on grid"]
    F --> G["Cell & Formula Bar update live"]
    E --> H["User clicks 'X' (top right)"]
    H --> I["Helper closes; cell edit stays active; setting stays ON"]
    E --> J["User unchecks 'Show on function edit'"]
    J --> K["Setting saved as OFF; future function edits skip auto-open"]
    K --> L["Later: User opens App Settings -> Formulas"]
    L --> M["Checks 'Show function helper on function edit' -> ON"]
    G --> N["Presses Enter / Return"]
    N --> O["Formula commits to cell; helper closes"]
```

---

## 3. Storyboard scenes

**Sketch legend:** `[text]` = editable field or button, `[✓]` / `[ ]` =
checkbox, `(X)` = close button, `*` = required parameter indicator,
`<<A2:C10>>` = active grid point-pick highlight.

---

### Scene 1 — Starting a function (autocomplete → helper opens)

The user is in cell `D2` of `Supplies.dhwb` and starts typing `=VLO`. The
existing `FormulaLineEdit` function autocomplete popup appears first.

```text
+-----------------------------------------------------------------------------+
| [ D2   ] [ fx ] [ =VLO|                                                   ] |
+-----------------------------------------------------------------------------+
|     A          B          C          D                  E                   |
| 1  SKU        Item       Price      Lookup                                  |
| 2  00123      Pen        1.50      +------------+                           |
| 3  00456      Book       8.00      | =VLO|      |  <-- active cell editor   |
| 4  00789      Tape       3.25      +------------+                           |
| 5                                  | VLOOKUP  * |  <-- QCompleter popup     |
|                                    +------------+                           |
+-----------------------------------------------------------------------------+
```

The user presses `Tab` / `Enter` on `VLOOKUP` (or finishes typing `=VLOOKUP(`).
The autocomplete popup closes and the **Function Helper** dialog immediately
opens anchored directly below cell `D2`.

- While the Function Helper is visible, the legacy plain-text `m_hint` tooltip
  is suppressed so the two popups never overlap.
- Focus stays ready for immediate input: the user can either keep typing in the
  cell (live-syncing into parameter 1) or click/tab into the parameter fields.

---

### Scene 2 — Anatomy of the Function Helper Dialog

Anchored directly below the edited cell (`D2`), styled in DataHorizon's
light-first palette (`#FFFFFF` card, `#F8FAFC` header/footer strips, `#E2E8F0`
1 px border, `#0F766E` emerald/teal formula accent, subtle drop shadow).

```text
|     A          B          C          D                  E                   |
| 1  SKU        Item       Price      Lookup                                  |
| 2  00123      Pen        1.50      +--------------------------------------+ |
|                                    | =VLOOKUP(|                           | |
|                                    +--------------------------------------+ |
|                                    +--------------------------------------+ |
|                                    | [fx] VLOOKUP    [Lookup]         [X] | |  <-- Header + top-right X
|                                    +--------------------------------------+ |
|                                    | PARAMETERS                           | |
|                                    |                                      | |
|                                    | lookup_value *                       | |
|                                    | [ |                                ] | |  <-- Active parameter field
|                                    |                                      | |
|                                    | table_array *                        | |
|                                    | [                                  ] | |
|                                    |                                      | |
|                                    | col_index_num *                      | |
|                                    | [                                  ] | |
|                                    |                                      | |
|                                    | range_lookup  (optional)             | |
|                                    | [                                  ] | |
|                                    +--------------------------------------+ |
|                                    | DOCUMENTATION                        | |
|                                    | VLOOKUP(lookup_value, table_array,   | |
|                                    |   col_index_num[, range_lookup])     | |
|                                    |                                      | |
|                                    | Search the first column of a table   | |
|                                    | and return a value from the same     | |
|                                    | row.                                 | |
|                                    |                                      | |
|                                    | Rules: 3-4 arguments. col_index_num  | |
|                                    | truncates toward zero; <1 is #VALUE! | |
|                                    | range_lookup defaults to TRUE ...  v | |  <-- Scrollable doc area
|                                    +--------------------------------------+ |
|                                    | [✓] Show on function edit    [Apply] | |  <-- Footer toggle + action
|                                    +--------------------------------------+ |
```

#### Zone-by-zone breakdown

| Zone | Contents | Behavior |
| --- | --- | --- |
| **Header** | `fx` emerald icon, canonical function name (`VLOOKUP`), subtle category pill (`Lookup`), nested breadcrumb when inside a nested call, and top-right **`X`** button (`QToolButton`, accessible name `"Close function helper"`). | Dragging the header optionally lets the user reposition the helper if it covers cells they want to click. Clicking **`X`** closes the helper for the current edit only. |
| **Parameters** | Vertically stacked list of parameters inside a bounded `QScrollArea` (e.g., max ~220 px tall before scrolling). Each row shows the parameter name, required/optional cue, and a `QLineEdit` field. | Two-way synced with the active formula editor. `Tab` / `Shift+Tab` moves between parameter fields. Clicking or dragging on the sheet grid inserts a cell/range reference into the focused parameter field. |
| **Documentation** | Separated by a 1 px `#E2E8F0` hairline below the parameters. Bounded scrollable area (e.g., 120–160 px tall) displaying: signature (highlighting the active parameter in bold/teal), summary, behavioral rules, and formatted example(s). | Populated directly from `/v1/functions` catalog metadata. Read-only, selectable text, keyboard-scrollable, and screen-reader accessible. |
| **Footer** | Left: **`[✓] Show on function edit`** (`QCheckBox`, checked by default). Right: compact **`Apply`** button (or `Enter` commits, `Esc` dismisses helper). | Unchecking immediately persists `showOnFunctionEdit = false` so future function edits will not auto-open the helper. |

---

### Scene 3 — Entering parameter values & live formula sync (with grid picking)

The user enters `A2` into `lookup_value`, presses `Tab` into `table_array`, and
drags across `A2:C4` on the sheet.

```text
+-----------------------------------------------------------------------------+
| [ D2   ] [ fx ] [ =VLOOKUP(A2, A2:C4, 3, FALSE)                           ] |
+-----------------------------------------------------------------------------+
|     A          B          C          D                  E                   |
| 1  SKU        Item       Price      Lookup                                  |
| 2  <<00123    Pen        1.50>>    +--------------------------------------+ |
| 3  <<00456    Book       8.00>>    | =VLOOKUP(A2, A2:C4, 3, FALSE)        | |
| 4  <<00789    Tape       3.25>>    +--------------------------------------+ |
|                                    +--------------------------------------+ |
|                                    | [fx] VLOOKUP    [Lookup]         [X] | |
|                                    +--------------------------------------+ |
|                                    | PARAMETERS                           | |
|                                    | lookup_value *                       | |
|                                    | [ A2                               ] | |
|                                    | table_array *                        | |
|                                    | [ A2:C4                            ] | |
|                                    | col_index_num *                      | |
|                                    | [ 3                                ] | |
|                                    | range_lookup  (optional)             | |
|                                    | [ FALSE                            ] | |
|                                    +--------------------------------------+ |
|                                    | DOCUMENTATION                        | |
|                                    | VLOOKUP(lookup_value, table_array,   | |
|                                    |   col_index_num[, *range_lookup*])   | |
|                                    | Search the first column of a table...| |
|                                    +--------------------------------------+ |
|                                    | [✓] Show on function edit    [Apply] | |
|                                    +--------------------------------------+ |
```

#### Synchronization rules

- **Helper → Formula:** Every edit in a parameter field rewrites only the
  corresponding argument slice inside the current function call in the cell and
  formula bar.
  - Trailing blank optional parameters are omitted (so filling only the first 3
    parameters of `VLOOKUP` produces `=VLOOKUP(A2, A2:C4, 3)`).
  - Skipping an intermediate optional parameter emits a clean empty slot (e.g.,
    filling `XLOOKUP`'s 5th parameter while leaving `if_not_found` blank
    produces `=XLOOKUP(A2, A2:A4, C2:C4, , 2)`).
  - When the user enters a value into a parameter field and the formula does not
    yet have a closing `)`, the closing `)` is inserted automatically on `Apply`
    / `Enter` (or maintained live while editing via the helper).
- **Formula → Helper:** If the user clicks back into the cell or formula bar
  and types or moves the cursor across commas, the helper's parameter fields
  update to reflect the parsed arguments and highlight the parameter matching
  the cursor's current argument index.
- **Grid point-and-click picking:** Clicking or dragging cells on the sheet
  while a parameter field has focus uses DataHorizon's existing `FormulaPoint`
  behavior to insert or replace a reference in that parameter field without
  prematurely closing the cell editor.
- **Committing:** Pressing `Enter` inside a parameter field (or clicking
  **Apply**) commits the formula to the cell through the normal managed edit
  path and closes the helper.

---

### Scene 4 — Special function shapes

DataHorizon supports hundreds of Excel-compatible functions with varied
signatures. The parameter list adapts cleanly to three common cases:

#### 4a. Variadic functions (e.g., `SUM`, `AVERAGE`, `IFS`, `CONCAT`)

```text
+--------------------------------------+
| [fx] SUM             [Math]      [X] |
+--------------------------------------+
| PARAMETERS                           |
| number1 *                            |
| [ B2:B10                           ] |
| number2  (optional)                  |
| [ D2:D10                           ] |
| number3  (optional)                  |  <-- Auto-added when number2 is filled
| [                                  ] |
+--------------------------------------+
| DOCUMENTATION                        |
| SUM(number1[, number2, ...])         |
| Add numeric values and ranges.       |
+--------------------------------------+
| [✓] Show on function edit    [Apply] |
+--------------------------------------+
```

- Start with required parameters plus one extra optional slot.
- As soon as the user enters text in the last variadic slot, automatically
  append the next slot (`number3`, `number4`, …) up to the function's
  `max_args` (or a sensible UI cap if unbounded).
- For paired variadic functions like `IFS(test1, value1, ...)` or
  `SUMIFS(sum_range, criteria_range1, criteria1, ...)`, append the repeating
  pair together.

#### 4b. Zero-argument functions (e.g., `TODAY`, `NOW`, `PI`, `RAND`)

```text
+--------------------------------------+
| [fx] TODAY       [Date & Time]   [X] |
+--------------------------------------+
| This function takes no parameters.   |
+--------------------------------------+
| DOCUMENTATION                        |
| TODAY()                              |
| Return the current local calendar    |
| date (volatile).                     |
+--------------------------------------+
| [✓] Show on function edit    [Apply] |
+--------------------------------------+
```

#### 4c. Nested function calls (e.g., `=IF(SUM(B2:B5)>100, "High", "Low")`)

```text
+--------------------------------------+
| [fx] IF › SUM        [Math]      [X] |  <-- Clickable breadcrumb
+--------------------------------------+
| PARAMETERS (for SUM)                 |
| number1 *                            |
| [ B2:B5                            ] |
| number2  (optional)                  |
| [                                  ] |
+--------------------------------------+
```

- `formulaCursorContext` tracks the innermost function call enclosing the
  cursor.
- The header shows a lightweight breadcrumb (`IF › SUM`). Clicking `IF` moves
  context to the outer call so the user can edit `IF`'s arguments without
  closing the helper.

---

### Scene 5 — Closing (`X`) vs. turning off (`Show on function edit`)

These two controls have deliberately distinct semantics:

#### Case A: Clicking `X` (top right)

```text
User clicks [X]
  ├─ Function Helper closes immediately.
  ├─ Cell edit stays open with the current formula intact (e.g., =VLOOKUP(A2, )
  │  and cursor returns to the cell / formula bar.
  ├─ Setting "Show on function edit" remains ON.
  └─ Next time the user starts a function, the helper appears as usual.
```

#### Case B: Unchecking `Show on function edit`

```text
+--------------------------------------+
| ...                                  |
| DOCUMENTATION                        |
| ...                                  |
+--------------------------------------+
| [ ] Show on function edit    [Apply] |
| Auto-open turned off. Turn back on   |  <-- Inline confirmation note
| anytime in Settings -> Formulas.     |
+--------------------------------------+
```

- Unchecking immediately saves `formulaHelper/showOnFunctionEdit = false` in
  user preferences.
- **Proposed UX:** Keep the *currently open* helper visible until the user
  finishes this formula or clicks **`X`** (so they don't lose work mid-edit),
  and show a one-line muted hint telling them where to turn it back on.
- On the **next** function edit (e.g., typing `=SUM(` in another cell), the
  Function Helper dialog does **not** appear.
- If the user re-checks the box before closing the current dialog, the setting
  immediately flips back to ON.

---

### Scene 6 — Turning the feature off or back on in App Settings

DataHorizon does not yet have a dedicated App Settings dialog (UI preferences
are currently stored silently in `QSettings` via `viewSettingsPath() + ".ui.ini"`).
This feature introduces a clean, extensible **Settings** dialog accessible from:

- **macOS:** `DataHorizon → Settings…` (`⌘,`, via `QAction::PreferencesRole` in
  the native application menu)
- **Windows / Linux:** `Edit → Settings…` (`Ctrl+,`)
- **Command Palette (`⌘K` / `Ctrl+K`):** `"Settings…"` / `"Preferences…"`

```text
+-------------------------------------------------------------------+
| Settings                                                      [X] |
+-------------------+-----------------------------------------------+
| [ General       ] | Formulas                                      |
| [>Formulas      ] | --------------------------------------------- |
| [ Appearance    ] |                                               |
|                   | Function Helper                               |
|                   | [✓] Show function helper on function edit     |
|                   |     Automatically display parameter fields    |
|                   |     and documentation below the active cell   |
|                   |     when starting or editing a function.      |
|                   |                                               |
|                   |                                               |
|                   |                                               |
|                   |                                               |
+-------------------+-----------------------------------------------+
|                                          [Reset Defaults] [Close] |
+-------------------------------------------------------------------+
```

#### Settings behavior

- **Persistence:** Saved in user-level UI settings
  (`QSettings(viewSettingsPath() + ".ui.ini", QSettings::IniFormat)`), key
  `formulaHelper/showOnFunctionEdit`, default `true`.
- **Instant apply:** Toggling the checkbox takes effect immediately on the next
  function edit (no restart required).
- **Synchronized state:** Because both the inline `"Show on function edit"`
  checkbox and the App Settings checkbox read/write the same preference key,
  they are always in sync.
- **Extensible home:** Having a clean left-nav `Settings` dialog creates a
  natural place for existing and future desktop preferences (such as Command
  Band density or Navigator default visibility).

---

### Scene 7 — Positioning, edge cases, and keyboard/accessibility

#### Positioning relative to the cell

```text
Normal case (space below cell):       Near bottom of viewport (flip above):
  +--------+                            +--------------------------+
  | =SUM(  |  <-- cell D2               | [fx] SUM             [X] |
  +--------+                            | ...                      |
  +--------------------------+          +--------------------------+
  | [fx] SUM             [X] |          +--------+
  | ...                      |          | =SUM(  |  <-- cell D38
  +--------------------------+          +--------+
```

1. **Default anchor:** Directly below the active cell's left edge (`cellRect.bottomLeft() + QPoint(0, 4)`), clamped horizontally to the main window / screen available geometry.
2. **Bottom-edge flip:** If there is not enough vertical room below the cell to fit the helper without clipping, flip it **above** the cell (`cellRect.topLeft() - QPoint(0, helperHeight + 4)`).
3. **Editing in the Formula Bar:** Anchor below the active cell if the active cell is currently visible in the viewport; if the user scrolled the active cell out of view, anchor below the Formula Bar input instead.
4. **Frozen panes:** Compute the anchor rect from whichever grid pane (`m_grid` or a frozen pane view) owns the active cell editor.
5. **Read-only workbooks / busy state / relational mode:** Never opens when editing is disallowed (`!formulaAllowed()`).
6. **Workbook switch / sheet scroll:** If the user switches sheets during cross-sheet reference picking (`m_formulaCrossSheet`), keep the helper open (anchored cleanly below the formula bar while on the foreign sheet) so the user can finish picking the cross-sheet range into the active parameter field.

#### Keyboard & accessibility contract

| Key | Behavior while Function Helper is open |
| --- | --- |
| `Tab` / `Shift+Tab` | Move between parameter fields (and footer controls). |
| `Enter` / `Return` | Commit the formula to the cell and close the helper. |
| `Esc` | First press closes the Function Helper (same as `X`) and returns focus to the cell editor; second press cancels the cell edit as usual. |
| `F4` (in a parameter field) | Cycles relative/absolute reference (`A1` → `$A$1` → `A$1` → `$A1`), reusing `cycleFormulaReference`. |

- Every control gets a deterministic `objectName` and `accessibleName` (e.g.,
  `functionHelperDialog`, `functionHelperCloseButton`,
  `functionHelperShowOnEditCheckbox`, `functionHelperDocView`,
  `functionHelperParam_<index>`, `appSettingsDialog`,
  `settingsShowFunctionHelperCheckbox`) for VoiceOver / screen readers and
  automated Qt tests.

---

## 4. Qt 6 Widgets & backend catalog mapping

| Storyboard element | Candidate implementation | Notes |
| --- | --- | --- |
| Function Helper popup | Non-modal floating `QFrame` (`Qt::Tool \| Qt::FramelessWindowHint` or overlay child of `MainWindow`) | Must not steal window activation awkwardly; integrates with `CellDelegate::keepOpenOnFocusOut` so clicking inside the helper or picking cells on the grid keeps the cell editor open. |
| Top-right `X` button | `QToolButton` with close icon / `×` | Closes helper without modifying `formulaHelper/showOnFunctionEdit`. |
| Parameter rows | `QScrollArea` + `QFormLayout` / `QVBoxLayout` of `QLabel` + `QLineEdit` | Parses existing argument slices from the active function call; rewrites slices via `FormulaLineEdit::replaceSpanProgrammatically`. |
| Documentation pane | Read-only `QTextBrowser` or `QPlainTextEdit` inside fixed-max-height container | Displays `signature`, `summary`, `rules`, and `examples` from `/v1/functions`. |
| Inline toggle | `QCheckBox("Show on function edit")` | Bound to `formulaHelper/showOnFunctionEdit` in `QSettings`. |
| App Settings dialog | Modal `QDialog` (`AppSettingsDialog`) with category list + `QStackedWidget` | Exposed via `QAction::PreferencesRole` (`Settings…`, `QKeySequence::Preferences`). |
| Function catalog metadata | `/v1/functions` (`service/datahorizon/formulas/registry.py`) | Currently provides `name`, `signature`, `summary`, `rules`, `examples`, `category`. Parameter list can be parsed from `signature` initially, or optionally enriched in `registry.py` with structured `parameters` metadata (`name`, `optional`, `variadic`, `description`). Also lift the legacy `<= 256` catalog size check in `desktop/functionhelp.h` so full Excel-parity catalogs load cleanly. |

---

## 5. Open design decisions for review

Before writing an implementation plan, please weigh in on these choices:

1. **Trigger scope ("starts a function" vs. re-editing an existing function):**
   - **Option A (Recommended):** Open automatically both when starting a new
     function (`=VLOOKUP(`) **and** when double-clicking/editing an existing
     formula cell with the cursor inside a function call—matching the checkbox
     label `"Show on function edit"`.
   - **Option B:** Open *only* when typing `(` or completing a function from
     autocomplete, not when opening an existing formula to make a quick tweak.
2. **Immediate effect of unchecking `"Show on function edit"`:**
   - **Option A (Recommended):** Persist OFF immediately, keep the current
     helper open for the in-progress edit (showing a brief note `"Turn back on
     in Settings → Formulas"`), and suppress auto-open on all future edits.
   - **Option B:** Persist OFF and close the dialog immediately on uncheck.
3. **Fallback when disabled:**
   - When `"Show on function edit"` is OFF, should the lightweight one-line
     signature tooltip (`VLOOKUP(lookup_value, ...) • Argument 1`) still appear,
     or should *all* automatic function popups stay hidden?
4. **Manual summon shortcut when disabled:**
   - When auto-open is turned off, should users still be able to open the
     Function Helper on demand for a single edit (e.g., clicking the `fx`
     button in the formula bar while inside a function, or pressing `⇧⌘A` /
     `Ctrl+Shift+A`)?
5. **Apply button vs. pure live-sync:**
   - Keep an explicit **`Apply`** button in the footer alongside `Enter` to
     commit (helpful for mouse-first users), or omit `Apply` and rely solely on
     live-sync + `Enter`?
6. **Parameter descriptions in `/v1/functions`:**
   - Phase 1 can parse parameter names and required/optional/variadic markers
     from existing `signature` strings and show the full function `summary` +
     `rules` + `examples` below. Should we keep Phase 1 desktop-only (zero
     backend schema changes), or also enrich `/v1/functions` with structured
     per-parameter metadata?
