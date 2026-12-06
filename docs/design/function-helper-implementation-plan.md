# Function Helper Dialog & App Settings — Implementation Plan

Status: Draft 1.0, December 5, 2026. Ready for implementation following the signed-off
storyboard direction.

**Design & Visual References:**
- Storyboard spec: [docs/design/function-helper-storyboard.md](function-helper-storyboard.md)
- Visual storyboard (8 pages, 16:9): [output/pdf/datahorizon-function-helper-storyboard.pdf](../../output/pdf/datahorizon-function-helper-storyboard.pdf)
- Modern UI tokens & conventions: [docs/design/modern-ui-storyboard.md](modern-ui-storyboard.md)

**Goal:** Deliver DataHorizon's inline **Function Helper Dialog** (floating below the active
cell with live-synced parameter fields, grid range picking, scrollable `/v1/functions`
documentation, top-right `X` close, and `"Show on function edit"` default-ON checkbox)
plus DataHorizon's **App Settings** dialog (`Settings → Formulas`) so users can turn the
feature off or back on at any time—with zero backend schema changes, full C++17 / Qt 6
Widgets cross-platform support (macOS, Windows, Linux), and zero regressions across all
existing desktop and service test suites.

---

## 1. Scope, Defaults & Global Invariants

### 1.1 Confirmed Feature Contract
1. **Trigger:** When the user starts a function (e.g., types `=VLOOKUP(` or accepts a
   function from autocomplete) or edits an existing formula cell with the cursor inside a
   known catalog function call, the Function Helper opens 4 px below the edited cell—provided
   the user preference `formulaHelper/showOnFunctionEdit` is `true` (default).
2. **Contents (top to bottom):**
   - **Header (`36 px`):** Emerald `fx` icon badge, function name (with clickable nested
     call breadcrumb such as `IF › SUM`), category pill, and top-right **`X`** close button.
   - **Parameter Fields (`QScrollArea`, max `228 px`):** One editable `QLineEdit` per
     parameter with required (`*`) / `optional` markers, live two-way sync with the active
     formula editor, automatic variadic slot expansion, and click/drag grid range picking.
     Zero-argument functions (e.g., `TODAY()`) display a calm `"This function takes no
     parameters."` notice.
   - **Documentation (`QTextBrowser`, max `148 px`):** Below the parameters, displays the
     function's signature (with the currently focused parameter highlighted), summary,
     rules, and examples from `/v1/functions`.
   - **Footer (`40 px`):** Left-aligned **`Show on function edit`** checkbox (default **ON**)
     and right-aligned **`Apply`** button.
3. **Dismiss vs. Disable Semantics:**
   - Clicking **`X`** (or pressing `Esc` once) closes the helper **for the current edit
     only**; the cell edit stays active and `showOnFunctionEdit` stays **ON**.
   - Unchecking **`Show on function edit`** immediately persists
     `formulaHelper/showOnFunctionEdit = false` in `QSettings`, displays a brief inline
     confirmation (`"Auto-open turned off for future function edits. Re-enable anytime in
     Settings → Formulas."`), keeps the current dialog open until the user finishes or
     clicks `X`, and suppresses automatic display on all subsequent function edits.
4. **App Settings Integration:**
   - Dedicated **DataHorizon Settings** dialog (`Settings…`, `⌘,` on macOS via
     `QAction::PreferencesRole`, `Edit → Settings…` / `Ctrl+,` on Windows & Linux, and
     automatically indexed by `⌘K` Command Palette).
   - **Formulas** page exposes **`Show function helper on function edit`** (default ON),
     immediately synchronized with the inline checkbox.
   - Optional secondary setting (default ON): **`Show compact 1-line argument signature
     tooltip`** when the full helper is disabled, plus on-demand summon (`Ctrl+Shift+A` /
     `⇧⌘A` or clicking `fx` while editing a function) even when auto-open is off.

### 1.2 Prerequisite Discovery (Critical Live Catalog Bug Fix)
During codebase inspection, `service/datahorizon/formulas/fn_*.py` currently registers
**479 functions**, whereas `validFunctionCatalog()` in `desktop/functionhelp.h:17` rejects
any catalog with `catalog["functions"].toArray().size() > 256`.
- **Action:** Lift the upper sanity bound in `desktop/functionhelp.h` from `256` to `4096`
  in Phase 0 so both the existing `FunctionHelpDialog` and the new `FunctionHelperDialog`
  load the complete 479-function catalog cleanly.

### 1.3 Global Invariants
1. **No backend/service or format changes required.** Phase 1 consumes the existing
   `/v1/functions` JSON response (`name`, `signature`, `summary`, `rules`, `examples`,
   `category`). Managed REST edits, undo/redo, and Python hook execution remain untouched.
2. **Preserve all existing `objectName`s, shortcuts, and menu entries.** Existing suites
   (`desktop_tests`, `chart_authoring_tests`, `python_workspace_tests`, `modern_ui_tests`)
   must pass unmodified.
3. **Isolated CTest target.** Put all new unit and integration tests in a dedicated
   `function_helper_tests` target (`tests/test_function_helper.cpp`,
   `QT_QPA_PLATFORM=offscreen`, timeout 180 s) so `desktop_tests` (~444 s) stays safely
   under its 600 s CI limit.
4. **Build & license hygiene.** Every new `.h`/`.cpp` file begins with
   `// SPDX-License-Identifier: GPL-3.0-only` and compiles warning-free under C++17 with
   `-Wall -Wextra -Wpedantic` (Clang/GCC) and `/W4 /utf-8` (MSVC).
5. **Cross-platform Qt 6 restraint.** Implement `FunctionHelperDialog` as a **child
   overlay `QFrame` parented to `MainWindow`** rather than a top-level `Qt::Tool` window.
   Child-overlay positioning avoids macOS Space/activation quirks, Linux/Wayland top-level
   repositioning restrictions, Windows taskbar/focus stealing, and `offscreen` QPA window
   geometry inconsistencies while naturally participating in `MainWindow`'s z-order and
   coordinate space.

---

## 2. Architecture & File Map

```text
desktop/
├── functionsignature.h          [NEW] Header-only signature parser, active call parser,
│                                      nested call stack, and surgical argument rewriter
├── appsettings.h / .cpp         [NEW] QSettings wrapper (formulaHelper/*) + AppSettingsDialog
├── functionhelper.h / .cpp      [NEW] FunctionHelperDialog (QFrame overlay, dynamic param
│                                      fields, docs QTextBrowser, Show-on-edit toggle, F4/Tab/Esc)
├── functionhelp.h               [MOD] Lift legacy >256 catalog size cap to >4096
├── formulaeditor.h              [MOD] Add setTooltipSuppressed(bool) + expose catalog lookup
├── uitheme.cpp                  [MOD] Add scoped QSS for #functionHelperDialog & #appSettingsDialog
├── mainwindow.h / .cpp          [MOD] Wire Settings action, FunctionHelperDialog lifecycle,
│                                      keepOpenOnFocusOut companion, live two-way sync,
│                                      grid point-picking bridge, and anchor/flip positioning
CMakeLists.txt                   [MOD] Add new sources to datahorizon_desktop + function_helper_tests
tests/
└── test_function_helper.cpp     [NEW] Comprehensive unit + MainWindow integration test suite
```

---

## 3. Detailed Module Design

### 3.1 Module 1 — `desktop/functionsignature.h` (Pure Logic, Zero Widget Dependencies)

Verified against all **479** live signature strings in `service/datahorizon/formulas/fn_*.py`
(including `TODAY()`, `VLOOKUP(...)`, `XLOOKUP(value, lookup_range, return_range[,
if_not_found[, match_mode[, search_mode]]])`, `DCOUNT(database, [field], criteria)`,
`SUM(value, …)`, `MODE(number1[, number2, ...])`, `SUMIFS(sum_range, range1, criteria1[,
range2, criteria2, …])`, and `AGGREGATE(function_num, options, ref1[, ref2 / k, …])`).

#### Core Data Structures
```cpp
struct FunctionParamSpec {
    QString name;       // e.g. "lookup_value", "ref2 / k"
    bool optional = false;
    bool variadic = false;
};

struct FunctionSignatureSpec {
    QString functionName;              // Canonical uppercase, e.g. "VLOOKUP"
    QList<FunctionParamSpec> params;   // Concrete declared parameters (excluding literal "..."/"…")
    bool isVariadic = false;           // True if signature ends with "..." or "…"
    int variadicGroupSize = 1;         // 1 for SUM/CONCAT; 2 for IFS/COUNTIFS/SUMIFS/SWITCH
    int variadicSeedStart = -1;        // Index in params of first repeating template param
    QString rawSignature;

    // Returns display label for 0-based argument slot (synthesizes "number3", "range3"/"criteria3", etc.)
    FunctionParamSpec paramAt(int index) const;
};

struct FormulaArgSlice {
    int start = 0;      // Index in formula string of argument slice start (after '(' or ',')
    int length = 0;     // Raw slice length (trimmed value extracted separately)
    QString rawText;    // Raw text between delimiters
    QString trimmed;    // Trimmed argument expression for displaying in QLineEdit
};

struct FormulaCallSpan {
    QString functionName;        // Uppercase name, e.g. "SUM"
    int nameStart = -1;          // Index of first char of function name
    int openParen = -1;          // Index of '('
    int closeParen = -1;         // Index of matching ')', or -1 if currently unclosed
    int activeArgIndex = 0;      // 0-based argument index at cursor
    QList<FormulaArgSlice> args; // Existing argument slices (empty list if "FN(" or "FN()")
};

struct FormulaCallContext {
    QList<FormulaCallSpan> stack; // Outer-to-inner enclosing calls at cursor (for breadcrumb)
    bool inQuotes = false;
    bool valid() const { return !inQuotes && !stack.isEmpty(); }
    const FormulaCallSpan &innermost() const { return stack.constLast(); }
};
```

#### Parsing & Rewriting Algorithms
1. **`parseFunctionSignature(const QString &signature)`:**
   - Extract `functionName` before first `(` and inner parameter string before matching `)`.
   - If inner is empty/whitespace → return zero-arg spec (`params = {}`).
   - Walk character-by-character tracking `[` nesting depth (`bracketDepth`):
     - `,` splits tokens; `[` increments `bracketDepth`; `]` decrements `bracketDepth`.
     - Each non-empty token gets `optional = (bracketDepth > 0 || wrappedInBrackets)`.
     - Detect ellipsis token (`"..."` or Unicode `U+2026 "…"`): mark `isVariadic = true`.
     - **Variadic group detection:** Inspect the trailing parameter names before the
       ellipsis. If the last two parameters end in the same trailing digit (e.g.,
       `range2, criteria2` or `logical_test2, value_if_true2` or `value2, result2`), set
       `variadicGroupSize = 2` and `variadicSeedStart = params.size() - 2`; otherwise
       `variadicGroupSize = 1`, `variadicSeedStart = params.size() - 1`.
     - **`paramAt(index)` synthesis:** For `index >= params.size()` on a variadic function,
       map into the repeating template group and increment its trailing integer suffix (or
       append `2, 3, ...` if the seed had no numeric suffix, e.g., `SUM(value, …)` →
       `value`, `value2`, `value3`).
2. **`parseFormulaCallContext(const QString &formula, int cursor)`:**
   - Requires `formula.startsWith('=')` and `formula.size() <= 65536`.
   - Single-pass scanner handling:
     - Double-quoted string literals (`""` escapes), single-quoted sheet names (`''` escapes).
     - Nested parentheses `(` / `)` (distinguishing function calls from grouping parens) and
       array constant braces `{` / `}` (commas inside `{1,2;3,4}` do **not** split function
       arguments!).
   - Builds the complete outer-to-inner call stack enclosing `cursor`, then continues
     scanning forward from `cursor` to find each call's matching `closeParen` and full
     `args` list (so editing argument 1 of an already-populated `=VLOOKUP(A2, A2:C4, 3, FALSE)`
     knows all 4 arguments!).
3. **`rewriteFormulaCallArguments(...)`:**
   - Given `formula`, a target `FormulaCallSpan` (innermost or user-selected outer breadcrumb),
     and `QStringList fieldValues`:
     - Trim trailing empty values from `fieldValues` (never strip an explicit non-empty
       value; preserve intermediate empty strings so skipping an optional argument produces
       `=XLOOKUP(A2, B2:B10, C2:C10, , 2)`).
     - Join remaining values with `", "`.
     - Replace `[call.openParen + 1, endIndex)` where `endIndex` is `call.closeParen` if
       closed or `formula.size()` if unclosed.
     - If `ensureClosingParen && call.closeParen < 0`, append `")"`.
     - Return the updated formula string and the exact cursor offset at the end of the
       currently edited argument so `FormulaLineEdit` maintains a coherent caret and syntax
       underlines.
4. **`formatSignatureHtml(const FunctionSignatureSpec &spec, int activeArgIndex)`:**
   - Escapes all text via `QString::toHtmlEscaped()`.
   - Wraps the parameter matching `activeArgIndex` (clamping variadic indices onto the
     repeating parameter / ellipsis) in `<span style="background:#CCFBF1;color:#0A3644;font-weight:700;padding:0 3px;border-radius:3px;">...</span>`.

---

### 3.2 Module 2 — `desktop/appsettings.h` & `desktop/appsettings.cpp`

#### Persistence Contract (`AppSettings`)
Uses the exact same user-level INI file already established by `MainWindow::saveModernUiState()`
(`viewSettingsPath() + ".ui.ini"`):

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `formulaHelper/showOnFunctionEdit` | `bool` | `true` | Auto-open Function Helper dialog on function edit |
| `formulaHelper/showTooltipWhenOff` | `bool` | `true` | Keep compact 1-line `m_hint` tooltip when Function Helper is off |

```cpp
class AppSettings {
public:
    explicit AppSettings(const QString &uiSettingsPath);

    bool showFunctionHelperOnEdit() const;
    void setShowFunctionHelperOnEdit(bool enabled);

    bool showCompactTooltipWhenHelperOff() const;
    void setShowCompactTooltipWhenHelperOff(bool enabled);

    void resetFormulaHelperDefaults();
    QString settingsFilePath() const;
};
```

#### `AppSettingsDialog : public QDialog`
- `objectName`: `"appSettingsDialog"`, window title `"DataHorizon Settings"`, minimum size
  `660 × 420`.
- **Layout:**
  - Left category sidebar (`QListWidget#settingsCategoryList`, width `164 px`): `General`,
    `Formulas` (`fx` icon), `Appearance`.
  - Right content stack (`QStackedWidget#settingsPages`):
    - **General page:** Summary of local storage/view settings path (`views.ini.ui.ini`) so
      the category is clean and purposeful from day one.
    - **Formulas page (`#settingsFormulasPage`):**
      - Primary highlighted card containing `QCheckBox#settingsShowFunctionHelperCheckbox`:
        `"Show function helper on function edit"` + descriptive sub-label + `"Default: On"`
        pill + live sync caption noting the setting stays synchronized with the inline
        checkbox.
      - Secondary card containing `QCheckBox#settingsShowTooltipWhenOffCheckbox`:
        `"Show compact 1-line argument signature tooltip when helper is off"`.
    - **Appearance page:** Mirrors existing Command Band density preference (`Expanded` /
      `Compact` / `Hidden`) or links cleanly to View preferences, making Settings feel
      cohesive.
  - **Footer bar:** `QPushButton#settingsResetDefaultsButton` (`"Reset Defaults"`),
    `"Changes apply immediately"` status label, and `QPushButton#settingsCloseButton`
    (`"Close"`, default button).
- **Signals:**
  - `void showFunctionHelperChanged(bool enabled);`
  - `void showTooltipWhenOffChanged(bool enabled);`
- `openPage(Page page)` helper lets callers jump straight to `Formulas` (e.g., if the user
  clicks a future link or opens from formula context).

---

### 3.3 Module 3 — `desktop/functionhelper.h` & `desktop/functionhelper.cpp`

#### Class API (`FunctionHelperDialog : public QFrame`)
```cpp
class FunctionHelperDialog : public QFrame {
    Q_OBJECT
public:
    explicit FunctionHelperDialog(QWidget *parent = nullptr);

    void setFunctionContext(const QJsonObject &catalogEntry,
                            const FormulaCallContext &context,
                            int selectedStackIndex,
                            bool showOnEditPref);
    void updateParameterValues(const QStringList &values, int activeArgIndex);
    void setShowOnFunctionEdit(bool enabled, bool showInlineNotice = false);

    QString activeFunctionName() const;
    int selectedStackIndex() const;
    int focusedParameterIndex() const;
    QLineEdit *focusedParameterEdit() const;
    QStringList parameterValues() const;
    bool hasFieldFocus() const;

    // Positions 4 px below anchorRect (in parent/MainWindow coordinates),
    // flipping above anchorRect if insufficient room below, and clamping horizontally.
    void anchorToRect(const QRect &anchorRect, const QRect &viewportBounds);
    void resetUserDragOffset();

signals:
    void parametersEdited(int stackIndex, const QStringList &values, int activeArgIndex);
    void activeParameterChanged(int paramIndex);
    void breadcrumbSelected(int stackIndex);
    void applyRequested();
    void dismissRequested();                // Top-right X or Esc (current edit only)
    void showOnFunctionEditToggled(bool enabled);
    void parameterReferenceCycled(int paramIndex, const QString &newValue, int newCursor);
};
```

#### Widget Hierarchy & `objectName` Contract
- `QFrame#functionHelperDialog` (`width: 392 px`, clamped `[360, 440]` for narrow windows)
  - `QWidget#functionHelperHeader` (`fixedHeight: 36`)
    - `QLabel#functionHelperFxBadge` (`UiIcons::icon("fx")`)
    - `QHBoxLayout#functionHelperBreadcrumb` — clickable `QToolButton` segments for outer
      calls (`IF`) + `›` + bold `QLabel#functionHelperName` (`VLOOKUP`)
    - `QLabel#functionHelperCategory` (emerald pill, e.g. `Lookup`)
    - `QToolButton#functionHelperCloseButton` (`24×24`, accessible name `"Close function helper"`,
      tooltip `"Close for this edit (Esc)"`)
  - `QWidget#functionHelperParamsHeader` (`PARAMETERS` + `"3 required • 1 optional"`)
  - `QScrollArea#functionHelperParams` (`maximumHeight: 228`, `horizontalScrollBarPolicy: AlwaysOff`)
    - Dynamic parameter rows (`QWidget` per slot) OR `QFrame#functionHelperZeroArgNotice`
      (`"This function takes no parameters."`)
    - Each row: `QLabel` parameter name + `*` / `optional` pill + `QLineEdit#functionHelperParam_<index>`
      (`height: 26`, accessible name `"Parameter %1: %2 (%3)"`)
  - `QFrame#functionHelperDocContainer` (`border-top: 1px solid #E2E8F0`, `#F8FAFC`)
    - Header (`DOCUMENTATION` + `/v1/functions`)
    - `QTextBrowser#functionHelperDocView` (`maximumHeight: 148`, `openExternalLinks: false`,
      read-only, selectable, accessible name `"Function documentation"`)
  - `QWidget#functionHelperFooter` (`#F8FAFC`, `border-top: 1px solid #E2E8F0`)
    - `QCheckBox#functionHelperShowOnEdit` (`"Show on function edit"`, default checked)
    - `QPushButton#functionHelperApplyButton` (`"Apply"`)
    - `QLabel#functionHelperDisabledNote` (hidden by default; shown when unchecked:
      `"Auto-open turned off for future function edits. Re-enable anytime in Settings → Formulas."`)

#### Key Interactive Details
1. **Variadic Auto-Expansion:**
   - Initial visible slot count = `max(existingArgCount, spec.params.size())`.
   - For variadic functions, always keep at least one trailing empty group (e.g., for `SUM`,
     start with 2 slots; when slot 2 becomes non-empty, append slot 3; for `SUMIFS`, append
     `(rangeN, criteriaN)` together), capped at `32` fields in the UI (never truncating any
     arguments already present in the formula).
2. **Non-Destructive Re-Sync:**
   - When `setFunctionContext` is called for the **same function & stack depth**, reuse
     existing `QLineEdit` instances (updating text only where `line->text() != newVal` under
     `QSignalBlocker`) so keyboard focus, cursor position, and selection inside a parameter
     field are **never** lost during typing or range picking!
   - Rebuild the parameter row list only when the function name or slot count changes.
3. **Header Drag-to-Move:**
   - Clicking and dragging `#functionHelperHeader` moves the helper by a `m_userDragOffset`
     (clamped inside `MainWindow::rect()`), so if the helper covers cells the user wants to
     pick, they can slide it aside cleanly. `resetUserDragOffset()` clears the offset on the
     next cell edit.
4. **Keyboard Handling in Parameter Fields:**
   - `Tab` / `Shift+Tab`: moves focus sequentially through parameter `QLineEdit`s (without
     accidentally committing the cell editor!).
   - `Return` / `Enter`: emits `applyRequested()`.
   - `Escape`: emits `dismissRequested()`.
   - `F4`: invokes `cycleFormulaReference(line->text(), line->cursorPosition(), ...)` (with
     synthetic leading `=` stripped back off) so `A2` cycles to `$A$2` → `A$2` → `$A2`
     right inside the parameter field!

---

### 3.4 Module 4 — `FormulaLineEdit`, `FunctionHelpDialog` & `UiTheme` Updates

1. **`desktop/functionhelp.h`:**
   - Update line 17: change `catalog["functions"].toArray().size() > 256` to
     `catalog["functions"].toArray().size() > 4096`.
2. **`desktop/formulaeditor.h`:**
   - Add `bool m_suppressTooltip = false;` and `void setTooltipSuppressed(bool suppressed)`.
   - In `updateAssistance(bool suggestions)`: when `m_suppressTooltip` is `true`, keep
     `m_hint->hide()` (still preserving `formulaArgumentHint` property & accessible
     description so screen readers and any existing tests inspecting the property remain
     unaffected, OR explicitly verify `test_desktop.cpp` expectations — see Section 5).
   - Add `QJsonObject functionEntry(const QString &name) const` accessor.
3. **`desktop/uitheme.cpp`:**
   - Add strictly scoped QSS blocks for:
     - `QFrame#functionHelperDialog`, `#functionHelperHeader`, `#functionHelperCloseButton`,
       `#functionHelperCategory`, `#functionHelperParams`, `#functionHelperDocContainer`,
       `#functionHelperDocView`, `#functionHelperFooter`, `#functionHelperApplyButton`,
       `#functionHelperDisabledNote`.
     - `QDialog#appSettingsDialog`, `#settingsCategoryList`, `#settingsFormulasPage`,
       `#settingsPrimaryCard`, `#settingsCloseButton`, `#settingsResetDefaultsButton`.
   - Use exact storyboard tokens (`#FFFFFF`, `#F8FAFC`, `#E2E8F0`, `#CBD5E1`, `#0A3644`,
     `#0F766E`, `#10B981`, `#CCFBF1`, `#FFFBEB`, `#92400E`).

---

### 3.5 Module 5 — `MainWindow` Integration (`desktop/mainwindow.h` & `.cpp`)

#### A. New Members & Actions
- `QAction *m_settingsAction = nullptr;` (`objectName: "appSettingsAction"`,
  `QAction::PreferencesRole`, `QKeySequence::Preferences`, placed in `Edit` menu so macOS
  moves it to the Application menu as `DataHorizon → Settings… ⌘,` and Windows/Linux show
  `Edit → Settings… Ctrl+,`, while `showCommandPalette()` automatically lists it).
- `QAction *m_summonFunctionHelperAction = nullptr;` (`objectName: "functionHelperAction"`,
  shortcut `Ctrl+Shift+A` / `⇧⌘A`, allows manual summon even when auto-open is OFF).
- `FunctionHelperDialog *m_functionHelper = nullptr;`
- `bool m_showFunctionHelperOnEdit = true;`
- `bool m_showTooltipWhenHelperOff = true;`
- `bool m_helperDismissedForEdit = false;`
- `bool m_helperManuallySummoned = false;`
- `bool m_syncingFunctionHelper = false;`
- `int m_helperSelectedStackIndex = -1;`

#### B. Settings Persistence Lifecycle
- In `restoreModernUiState()`: read `AppSettings(viewSettingsPath() + ".ui.ini")` to
  initialize `m_showFunctionHelperOnEdit` and `m_showTooltipWhenHelperOff`; apply tooltip
  suppression to `m_source` and any active cell editor.
- On `m_functionHelper->showOnFunctionEditToggled(bool enabled)`:
  1. Write immediately via `AppSettings(...).setShowFunctionHelperOnEdit(enabled)`.
  2. Update `m_showFunctionHelperOnEdit = enabled`.
  3. Update tooltip policy on `FormulaLineEdit`s.
  4. Keep the currently visible helper open with the inline confirmation notice when
     unchecked (closing happens naturally when the user commits or clicks `X`).
- On `showAppSettings(AppSettingsDialog::Page)`:
  - Opens modal `AppSettingsDialog(viewSettingsPath() + ".ui.ini", this)`.
  - Connects `showFunctionHelperChanged` and `showTooltipWhenOffChanged` to live-update
    `m_showFunctionHelperOnEdit`, `m_showTooltipWhenHelperOff`, and `m_functionHelper`'s
    checkbox state.

#### C. Trigger, Live Sync & Positioning Pipeline (`syncFunctionHelperFromEditor`)
Called from `onFormulaEditorTextChanged`, `onFormulaEditorCursorChanged`, and
`delegate->editorCreated` (guarded by `if (m_syncingFunctionHelper) return;`):

1. **Eligibility gate:**
   - Must have `canPointFormula()` and non-null `FormulaLineEdit *editor = activeFormulaEditor(&inCell)`.
   - Must not be showing `editor->completionVisible()` (wait until user accepts function or
     types `(` so the autocomplete popup and Function Helper never overlap!).
   - Parse `const auto ctx = parseFormulaCallContext(editor->text(), editor->cursorPosition());`.
   - Look up `ctx.stack[idx].functionName` in `m_functionCatalog`.
   - If `!ctx.valid()` or function not found in catalog → hide `m_functionHelper`, reset
     `m_helperSelectedStackIndex = -1`, restore normal tooltip suppression state, return.
2. **Preference & dismiss gate:**
   - If `m_helperDismissedForEdit` → keep hidden, return.
   - If `!m_showFunctionHelperOnEdit && !m_helperManuallySummoned` → keep hidden; set
     `editor->setTooltipSuppressed(!m_showTooltipWhenHelperOff)`; return.
3. **Show & populate:**
   - Suppress legacy tooltip: `editor->setTooltipSuppressed(true)`.
   - Call `m_functionHelper->setFunctionContext(entry, ctx, chosenStackIndex, m_showFunctionHelperOnEdit)`.
   - Compute anchor rect in `MainWindow` coordinates (`computeFunctionHelperAnchorRect(inCell)`):
     - If `inCell` and active cell editor widget exists and is visible within its owning
       grid pane (`m_grid` or `m_frozenTop->views()`), map the editor's rect to `MainWindow`.
     - Else if `m_model` current cell is visible on the current sheet and `!m_formulaCrossSheet`,
       map `view->visualRect(currentIndex)` from `view->viewport()` to `MainWindow`.
     - Otherwise (scrolled off-screen or cross-sheet picking), map `m_source->rect()` to
       `MainWindow`.
   - Call `m_functionHelper->anchorToRect(anchorRect, rect())` and `m_functionHelper->show()`
     + `m_functionHelper->raise()`.

#### D. Helper → Formula Live Sync (`onFunctionHelperEdited`)
Connected to `m_functionHelper->parametersEdited(int stackIndex, const QStringList &values, int activeArgIndex)`:
1. Acquire `QScopedValueRollback<bool> guard(m_syncingFunctionHelper, true);`.
2. Locate active `FormulaLineEdit *editor = activeFormulaEditor(&inCell)`.
3. Parse current `FormulaCallContext` on `editor->text()`, target `stackIndex`.
4. Call `rewriteFormulaCallArguments(editor->text(), targetCall, values, /*ensureClosingParen=*/false, &newCursor)`.
5. Apply via `editor->replaceSpanProgrammatically(0, editor->text().size(), updatedFormula)`
   and `editor->setCursorPositionProgrammatically(newCursor)` (mirroring to `m_source` when
   `inCell` is true via `onFormulaEditorTextChanged`).
6. Refresh `updateFormulaReferences()` so live colored reference borders on the grid update
   as the user types in parameter fields!

#### E. Focus Safety & Grid Point-and-Click Picking Bridge
This is the highest-leverage integration seam in `MainWindow`:
1. **`shouldKeepCellEditorOnFocusOut` (`desktop/mainwindow.cpp:2633`):**
   - Extend `isCompanion(QWidget *w)` to return `true` when
     `m_functionHelper && m_functionHelper->isVisible() && (w == m_functionHelper || m_functionHelper->isAncestorOf(w))`.
   - Important: Check `isCompanion(next)` for `m_functionHelper` **before** checking
     `slot.valid()` so clicking into a parameter field or the `"Show on function edit"`
     checkbox always keeps the cell editor open even if the cursor isn't at an operand
     boundary!
2. **`activeFormulaEditor` & `applyFormulaPointCell` (`desktop/mainwindow.cpp:2552, 2836`):**
   - When `m_functionHelper && m_functionHelper->isVisible() && m_functionHelper->hasFieldFocus()`:
     - Let `QLineEdit *paramField = m_functionHelper->focusedParameterEdit()`.
     - In `formulaPointingEligible()` and `applyFormulaPointCell()`: compute the reference
       string (`A2`, `A2:C4`, `Vendors!A2:C4`) using the existing sheet/coordinate logic and
       insert/replace/extend it directly inside `paramField` (updating `m_pointSpan` relative
       to `paramField` or replacing the field's text/selection), then emit/invoke
       `onFunctionHelperEdited(...)` so the cell editor, formula bar, and dashed grid outline
       all update in lockstep!
     - Keep focus on `paramField` (do not steal focus back to the grid).
     - Cross-sheet picking (`m_formulaCrossSheet`) works identically: clicking another sheet
       tab while a parameter field is focused switches to that sheet, re-anchors the helper
       below the Formula Bar so it stays visible, and dragging a range writes
       `Vendors!A2:C4` straight into `paramField`!
3. **Commit (`applyRequested`) & Dismiss (`dismissRequested`):**
   - **`applyRequested`:**
     - Rewrite formula with `ensureClosingParen = true` if the call is still unclosed.
     - Hide `m_functionHelper` and reset `m_helperDismissedForEdit = false`,
       `m_helperManuallySummoned = false`.
     - Commit via the normal path: if in-cell, emit `commitData(cellEditor)` +
       `closeEditor(cellEditor, QAbstractItemDelegate::NoHint)` (matching `Key_Return` in
       `CellDelegate`); if in formula bar (`m_source`), invoke `m_source`'s return/commit
       handler.
   - **`dismissRequested` (`X` button or `Esc`):**
     - Set `m_helperDismissedForEdit = true`, `m_helperManuallySummoned = false`.
     - Hide `m_functionHelper`.
     - Return keyboard focus to the active cell editor (or `m_source`), restoring tooltip
       behavior according to `m_showTooltipWhenHelperOff`.
   - **Cleanup hooks:** Hide `m_functionHelper` and reset `m_helperDismissedForEdit = false`
     on `closeEditor`, `cancelCrossSheetFormula`, `m_model->modelAboutToBeReset`,
     `showRelational(true)`, and workbook open/close.
   - **Reposition hooks:** Re-run `anchorToRect(...)` on `MainWindow::resizeEvent` and on
     grid scrollbar `valueChanged` signals while `m_functionHelper->isVisible()`.

---

## 4. Phased Implementation Sequence

### Phase 0 — Catalog Limit Fix & Pure Signature/Call Engine
- **Files:** `desktop/functionhelp.h`, `desktop/functionsignature.h`, `CMakeLists.txt`
  (scaffold `function_helper_tests`), `tests/test_function_helper.cpp` (Phase 0 unit tests).
- **Tasks:**
  1. Lift `catalog["functions"].toArray().size() > 256` → `> 4096` in `desktop/functionhelp.h`.
  2. Implement `desktop/functionsignature.h` (`parseFunctionSignature`,
     `parseFormulaCallContext`, `rewriteFormulaCallArguments`, `formatSignatureHtml`).
  3. Add unit test that loads/validates representative patterns across all signature families
     (and a live-service or fixture check verifying all 479 functions parse with zero empty
     names and zero crashes).
- **Exit gate:** `ctest -R function_helper` passes; `FunctionHelpDialog` validates full 479-fn catalog.

### Phase 1 — App Settings Store & Dialog
- **Files:** `desktop/appsettings.h`, `desktop/appsettings.cpp`, `desktop/uitheme.cpp`
  (settings QSS), `CMakeLists.txt`, `tests/test_function_helper.cpp` (Phase 1 tests).
- **Tasks:**
  1. Implement `AppSettings` (`QSettings` wrapper on `<viewStatePath>.ui.ini`) with
     defaults (`showOnFunctionEdit = true`, `showTooltipWhenOff = true`) and
     `resetFormulaHelperDefaults()`.
  2. Implement `AppSettingsDialog` with `General`, `Formulas`, and `Appearance` categories,
     exact `objectName`s, accessible labels, instant-apply signals, and `Reset Defaults`.
  3. Add unit tests verifying default-ON behavior, round-trip persistence across `QSettings`
     instances, `Reset Defaults`, and signal emissions.
- **Exit gate:** `ctest -R function_helper` passes with zero compiler warnings.

### Phase 2 — `FunctionHelperDialog` Widget & Styling
- **Files:** `desktop/functionhelper.h`, `desktop/functionhelper.cpp`, `desktop/uitheme.cpp`
  (helper QSS), `CMakeLists.txt`, `tests/test_function_helper.cpp` (Phase 2 tests).
- **Tasks:**
  1. Build `FunctionHelperDialog` matching Page 3 of the storyboard: `36 px` header with
     `fx` badge, clickable nested breadcrumb, category pill, top-right `X`; bounded
     scrollable parameter rows (and zero-arg state); bounded scrollable `QTextBrowser` docs
     with active-parameter signature highlight; `40 px` footer with `"Show on function edit"`
     checkbox, `"Apply"` button, and disabled inline notice.
  2. Implement variadic auto-expansion (single & paired groups), non-destructive re-sync
     preserving active field focus/caret, header drag offset, `Tab`/`Shift+Tab`/`Enter`/`Esc`/`F4`
     keyboard handling, and `anchorToRect` (4 px below, auto-flip above, horizontal clamp).
  3. Add unit tests for every widget state (Pages 3, 5, 6 of the storyboard).
- **Exit gate:** All widget unit tests pass under `QT_QPA_PLATFORM=offscreen`.

### Phase 3 — `MainWindow` & `FormulaLineEdit` Integration
- **Files:** `desktop/formulaeditor.h`, `desktop/mainwindow.h`, `desktop/mainwindow.cpp`,
  `tests/test_function_helper.cpp` (Phase 3 end-to-end integration tests).
- **Tasks:**
  1. Add `setTooltipSuppressed(bool)` and `functionEntry(...)` to `FormulaLineEdit`.
  2. Add `m_settingsAction` (`PreferencesRole`, `QKeySequence::Preferences`) and
     `m_summonFunctionHelperAction` (`Ctrl+Shift+A`) in `MainWindow::buildUi()`.
  3. Wire `FunctionHelperDialog` lifecycle, `shouldKeepCellEditorOnFocusOut`, bidirectional
     formula sync, grid click/drag point-picking bridge (including cross-sheet picking),
     `Apply` commit, `X`/`Esc` dismiss, `"Show on function edit"` persistence, resize/scroll
     re-anchoring, and read-only/relational guards.
  4. Verify `showCommandPalette()` surfaces `"Settings…"` automatically.
- **Exit gate:** All end-to-end `MainWindow` scenarios pass in `function_helper_tests`.

### Phase 4 — Full Verification, Regression & Visual Evidence
- **Tasks:**
  1. Run full CTest targets:
     - `ctest --output-on-failure -R function_helper`
     - `ctest --output-on-failure -R modern_ui`
     - `ctest --output-on-failure -R desktop`
     - `ctest --output-on-failure -R chart_authoring`
     - `ctest --output-on-failure -R python_workspace`
     - `ctest --output-on-failure -R development_bundle_signature` (on macOS)
  2. Run a live desktop smoke check (including verifying zero regressions on existing
     `formulaArgumentHint` tests in `tests/test_desktop.cpp` — see Risk #1 below).
  3. Capture verification screenshots of the live Qt `FunctionHelperDialog` and
     `AppSettingsDialog` under `docs/design/evidence/` and update
     `docs/design/implementation-status.md`.

---

## 5. Verification & Test Plan (`tests/test_function_helper.cpp`)

| # | Test Case | Verifies |
| --- | --- | --- |
| 1 | `signatureParsingAllPatterns` | Zero-arg (`TODAY()`), trailing nested optionals (`XLOOKUP`), middle optional (`DCOUNT`), single variadic (`SUM`, `MODE`), paired variadic (`SUMIFS`, `IFS`), slash param (`AGGREGATE`), plus all 479 live signatures via service/catalog check. |
| 2 | `callContextAndRewriter` | Nested call stack (`=IF(SUM(B2:B5)>100, "High", "Low")`), quoted commas (`=CONCAT("a,b", C1)`), array braces (`=SUM({1,2;3,4}, A1)`), trailing optional omission, middle optional empty slot (`=XLOOKUP(A2, B2:B10, C2:C10, , 2)`), auto-closing `)` on Apply. |
| 3 | `appSettingsPersistence` | Default `showOnFunctionEdit == true`; toggling OFF persists across new `AppSettings` instance; toggling ON restores; `Reset Defaults` resets both keys. |
| 4 | `helperWidgetStatesAndKeys` | `VLOOKUP` 4 fields + docs highlight; `TODAY()` zero-arg notice; `SUM` variadic auto-adds `number3` on typing into `number2`; `SUMIFS` auto-adds `(range3, criteria3)` pair; `IF › SUM` breadcrumb switches context; `F4` cycles `A2` → `$A$2`; `Tab`/`Shift+Tab`, `Enter` → `applyRequested`, `Esc` / `X` → `dismissRequested`. |
| 5 | `helperAnchorAndBottomFlip` | Anchors 4 px below normal cell; flips 4 px above when cell is near bottom of window; clamps horizontally near right edge; honors header drag offset until reset. |
| 6 | `mainWindowTriggerAndLiveSync` | Typing `=VLOOKUP(` in cell `D2` opens `functionHelperDialog` below `D2` and suppresses `m_hint`; typing in helper fields updates cell editor and formula bar live; pressing `Enter` or clicking `Apply` commits formula and closes helper. |
| 7 | `mainWindowGridRangePicking` | Focusing `table_array` field in helper keeps cell editor open (`keepOpenOnFocusOut`) and clicking/dragging `A2:C4` on the grid populates `table_array` and live-updates `=VLOOKUP(A2, A2:C4, ...)` without closing the editor. |
| 8 | `mainWindowCloseXVsUncheckAndSettings` | Clicking top-right `X` closes helper while preserving active cell edit and keeping setting ON (next `=SUM(` opens helper again). Unchecking `"Show on function edit"` persists OFF and shows inline note; next `=SUM(` does **not** open helper. Opening `AppSettingsDialog` (`appSettingsAction`), re-checking `settingsShowFunctionHelperCheckbox`, and typing `=SUM(` opens helper again. |
| 9 | `mainWindowGuardsAndReadOnly` | Helper never opens in read-only workbooks, while `QCompleter` dropdown is visible, or in relational SQL mode; closes cleanly on workbook switch or `Esc`×2 cancel. |

---

## 6. Key Risks & Mitigations

1. **Existing `tests/test_desktop.cpp` expectations on `formulaArgumentHint` / `m_hint`:**
   - *Risk:* Existing tests in `tests/test_desktop.cpp` may test `FormulaLineEdit::argumentHint()`
     or `m_hint` visibility when typing `=SUM(`.
   - *Mitigation:* Before finalizing Phase 3, grep `tests/test_desktop.cpp` for
     `formulaArgumentHint` / `argumentHint`. Keep `setProperty("formulaArgumentHint", hint)`
     and `setAccessibleDescription(...)` populated even when `m_hint` visual popup is
     suppressed while `FunctionHelperDialog` is visible, so property-based tests keep passing
     unchanged.
2. **Focus loss / premature cell commit when clicking inside the helper:**
   - *Risk:* Qt's `QAbstractItemView` closes the cell delegate editor on `FocusOut` unless
     `CellDelegate::eventFilter` returns `false` from `keepOpenOnFocusOut`.
   - *Mitigation:* Check `isCompanion(next)` for `m_functionHelper` and all its children
     first in `shouldKeepCellEditorOnFocusOut`, and also guard `QApplication::widgetAt(QCursor::pos())`
     for mouse presses where `focusWidget()` hasn't transitioned yet (critical on macOS and
     `offscreen` QPA).
3. **Re-entrancy loops between `FormulaLineEdit` and `FunctionHelperDialog`:**
   - *Risk:* Editing a parameter field updates `FormulaLineEdit` → fires `textChanged` /
     `cursorPositionChanged` → re-updates `FunctionHelperDialog` → resets cursor/focus.
   - *Mitigation:* Guard all helper-initiated rewrites with `QScopedValueRollback<bool>`
     on `m_syncingFunctionHelper`, use `FormulaLineEdit::replaceSpanProgrammatically`, and
     reuse parameter `QLineEdit` widgets in-place whenever the function name hasn't changed.
4. **Frozen panes coordinate mapping:**
   - *Risk:* When editing a cell in a frozen top row or frozen first column, `m_grid->visualRect`
     may not match the visible pane rect.
   - *Mitigation:* Resolve the owning `QTableView *` directly from `activeCellEditor()`'s
     parent viewport (`editor->parentWidget()`) and map `editor->rect()` to `MainWindow`,
     which works identically across frozen corner, frozen row, frozen column, and body panes.
5. **Catalog size regression (`> 256` cap):**
   - *Risk:* Leaving `size() > 256` in `desktop/functionhelp.h` silently breaks `/v1/functions`
     loading for the entire desktop app since 479 functions are now registered.
   - *Mitigation:* Fix in Phase 0 and add an explicit test verifying catalogs with 500+
     entries pass `validFunctionCatalog()`.
