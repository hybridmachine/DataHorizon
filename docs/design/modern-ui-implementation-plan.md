# Modernized Desktop UI — Swarm Implementation Plan

Status: Draft 0.1, December 4, 2026. Ready for owner review and `/swarm` execution
once the five design decisions in [modern-ui-storyboard.md](modern-ui-storyboard.md)
are confirmed.

**Goal:** Deliver DataHorizon's modernized Qt 6 Widgets desktop UI—clean light-first
surfaces, 40 semantic duotone SVG icons, the ribbon-inspired **Command Band**
(Expanded / Compact / Focus modes + 2 contextual tabs), collapsible **Workbook
Navigator**, modernized grid/formula/status chrome, **`⌘K` Command Palette**, slim
**Inline Banners**, and visual upgrades to the **Chart Inspector**, **Relational/SQL
Workbench**, and **Python Workspace**—with zero service/REST changes and zero
regressions across all existing desktop and service test suites.

**Spec & Storyboard:**
- Design spec: [docs/design/modern-ui-storyboard.md](modern-ui-storyboard.md)
- Visual storyboard (10 pages): [output/pdf/datahorizon-modern-ui-storyboard.pdf](../../output/pdf/datahorizon-modern-ui-storyboard.pdf)

**Tech Stack:** C++17, Qt 6.8+ (`Qt6::Widgets`, `Qt6::Network`, `Qt6::Svg`, `Qt6::Test`),
CMake 3.24+. No service, REST, CLI, SDK, or native format changes.

---

## 1. Swarm Execution Topology

Because `desktop/mainwindow.cpp` is a single ~4,500-line integration file, parallel
workers editing `mainwindow.cpp` simultaneously would collide immediately. This plan
eliminates merge conflicts by decomposing every modernized UI surface into a
self-contained C++ module with explicit header contracts in Phase 0, running parallel
workers on **strictly disjoint files** in Phases 1–2, funneling `mainwindow.cpp` wiring
through a single dedicated integrator in Phase 3, and verifying in parallel in Phase 4.

```text
Phase 0 (Coordinator Gate)
  Lock 5 design decisions + header contracts + modern_ui_tests target
         │
         ▼
Phase 1 — Foundation Wave (2 parallel workers, workspace:"share")
  ┌──────────────────────────┐   ┌──────────────────────────┐
  │ theme-icons              │   │ banner-palette           │
  │ • desktop/icons/ui/*.svg │   │ • desktop/inlinebanner.* │
  │ • desktop/uiicons.*      │   │ • desktop/commandpalette.*│
  │ • desktop/uitheme.*      │   │ • tests/test_modern_ui*  │
  └────────────┬─────────────┘   └─────────────┬────────────┘
               └──────────────┬────────────────┘
                       Coordinator Merge
                              │
                              ▼
Phase 2 — Core Modular UI Wave (4 parallel workers, workspace:"share")
  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────────┐
  │ command-band │ │ workbook-nav │ │ grid-chrome  │ │ subsurfaces      │
  │ commandband* │ │ workbooknav* │ │ gridchrome*  │ │ chartpanel.*     │
  │ (6+2 tabs,   │ │ (Sheets/Tbls │ │ (Headers,    │ │ relationalwb.*   │
  │  3 densities)│ │  SQL/Python) │ │  formula bar,│ │ queryworkbench.* │
  │              │ │              │ │  status pill)│ │ pythonworkspace.*│
  └──────┬───────┘ └──────┬───────┘ └──────┬───────┘ └────────┬─────────┘
         └────────────────┴────────┬───────┴──────────────────┘
                            Coordinator Merge
                                   │
                                   ▼
Phase 3 — MainWindow Integration Wave (1 worker, workspace:"share")
  ┌─────────────────────────────────────────────────────────────────────┐
  │ integrator                                                          │
  │ • desktop/mainwindow.h/.cpp  • CMakeLists.txt                       │
  │ • Wires CommandBand, Navigator, Banners, ⌘K, GridChrome, view state │
  └──────────────────────────────────┬──────────────────────────────────┘
                             Coordinator Merge
                                     │
                                     ▼
Phase 4 — Verification & Hardening Wave (2 parallel workers, workspace:"inherit")
  ┌──────────────────────────────┐   ┌──────────────────────────────────┐
  │ test-verifier                │   │ ux-a11y-reviewer                 │
  │ • Full CTest + Python suite  │   │ • Keyboard, VoiceOver, objectName│
  │ • Benchmarks / RSS budget    │   │ • Narrow window (900px), busy/RO │
  │ • Screenshot evidence capture│   │ • SPDX headers & storyboard diff │
  └──────────────────────────────┘   └──────────────────────────────────┘
```

---

## 2. Global Invariants (Mandatory for Every Swarm Worker)

1. **No backend changes.** Do not modify `service/`, REST routes, OpenAPI specs, CLI,
   SDK, or native SQLite schemas. Every user action continues to run through existing
   `MainWindow::submit(...)` or existing workspace REST calls.
2. **Preserve all existing `objectName`s, menus, and shortcuts.** Existing suites
   (`tests/test_desktop.cpp`, `tests/test_chart_authoring.cpp`,
   `tests/test_python_workspace.cpp`) locate 350+ widgets and actions by `objectName`
   (including `workbookToolbar`, `address`, `source`, `grid`, `sheets`, `status`,
   `storageStatus`, `selectionSummary`, `showHiddenButton`, `listCriteriaSummary`,
   `formulaSyntaxCues`, `issuesDock`, `operationIssues`, `chartDock`, `chartPanel`,
   `chartType_*`, `relationalObjects`, `relationalPages`, `returnToSheets`, `querySql`,
   `queryParameters`, `queryResults`, `queryStatus`, `runQuery`, `pythonWorkspace`,
   `workspaceStatus`, `workspaceApproval`, and all `*Action` objects). Never remove or
   rename an existing `objectName`, shortcut, or `QMenuBar` entry.
3. **Action-sharing rule (`setDefaultAction`).** Every Command Band button binds to
   `MainWindow`'s existing `QAction*` via `QToolButton::setDefaultAction(action)` (or
   synchronized QAction wrappers). Enabled, disabled, checked, busy, read-only, and
   picking states stay automatically consistent between menus, shortcuts, and the band.
4. **Static-library Qt resource rule.** `datahorizon_desktop` is a `STATIC` library
   linked by `DataHorizon` and all test executables (`CMakeLists.txt`). Attach SVG icon
   resources to `datahorizon_desktop` via `qt_add_resources(datahorizon_desktop modern_ui_icons ...)`
   and call `Q_INIT_RESOURCE(modern_ui_icons)` inside `UiIcons::ensureResources()` so
   every test binary and the app bundle resolve `:/ui-icons/<name>.svg` cleanly.
5. **Isolated test executable for new UI tests.** `desktop_tests` already consumes ~444 s
   of its 600 s CI timeout. Put all new modernized UI tests in `tests/test_modern_ui.cpp`
   registered as CTest `modern_ui` (target `modern_ui_tests`, `QT_QPA_PLATFORM=offscreen`).
6. **License & compiler cleanliness.** Every new `.h` / `.cpp` begins with
   `// SPDX-License-Identifier: GPL-3.0-only`. Must compile warning-free under C++17
   with `-Wall -Wextra -Wpedantic` (Clang/GCC) and `/W4 /utf-8` (MSVC).
7. **Cross-platform restraint.** Keep the native `QMenuBar` intact on macOS, Windows,
   and Linux. Never hardcode macOS-only window chrome or non-portable fonts; use system
   UI font fallbacks with tabular numerals and crisp Qt palette/QSS tokens.
8. **Scope discipline.** Workers edit *only* the files listed in their ownership block.
   If a cross-module interface needs changing, post on the swarm board for the
   coordinator rather than touching another worker's files.

---

## 3. File Ownership Matrix (Zero Overlap Per Wave)

| Phase | Worker | Workspace | Owned / Modified Files |
| --- | --- | --- | --- |
| **0** | Coordinator | `inherit` | `docs/design/modern-ui-storyboard.md` (sign-off stamp), `CMakeLists.txt` (scaffold `modern_ui_tests`), shared header stubs if needed |
| **1** | `theme-icons` | `share` | `desktop/icons/ui/*.svg` (40 SVGs), `desktop/uiicons.h`, `desktop/uiicons.cpp`, `desktop/uitheme.h`, `desktop/uitheme.cpp`, `tests/test_modern_ui_theme.h` |
| **1** | `banner-palette` | `share` | `desktop/inlinebanner.h`, `desktop/inlinebanner.cpp`, `desktop/commandpalette.h`, `desktop/commandpalette.cpp`, `tests/test_modern_ui_overlays.h` |
| **2** | `command-band` | `share` | `desktop/commandband.h`, `desktop/commandband.cpp`, `tests/test_modern_ui_band.h` |
| **2** | `workbook-nav` | `share` | `desktop/workbooknavigator.h`, `desktop/workbooknavigator.cpp`, `tests/test_modern_ui_nav.h` |
| **2** | `grid-chrome` | `share` | `desktop/gridchrome.h`, `desktop/gridchrome.cpp`, `tests/test_modern_ui_grid.h` |
| **2** | `subsurfaces` | `share` | `desktop/chartpanel.h`, `desktop/chartpanel.cpp`, `desktop/relationalworkbench.h`, `desktop/relationalworkbench.cpp`, `desktop/queryworkbench.h`, `desktop/queryworkbench.cpp`, `desktop/pythonworkspace.h`, `desktop/pythonworkspace.cpp` |
| **3** | `integrator` | `share` | `desktop/mainwindow.h`, `desktop/mainwindow.cpp`, `CMakeLists.txt`, `tests/test_modern_ui.cpp` |
| **4** | `test-verifier` | `inherit` | Read/run only; writes evidence report to `docs/design/evidence/modern-ui-verification.txt` and screenshots to `docs/design/evidence/modern-ui-*.png` |
| **4** | `ux-a11y-reviewer` | `inherit` | Read/run only; posts structured audit findings to coordinator / `docs/design/evidence/modern-ui-a11y-review.txt` |

> **Why split tests into header shards in Phases 1–2?** Putting unit test cases in
> `tests/test_modern_ui_<module>.h` prevents Phase 1 and Phase 2 workers from colliding
> on a shared `tests/test_modern_ui.cpp`, while allowing each worker to compile and run
> its own cases against a tiny local harness or via the Phase 0 `tests/test_modern_ui.cpp`
> include list.

---

## 4. Phase 0: Coordinator Gate (Pre-Swarm Setup)

Before spawning Phase 1 workers, the coordinator resolves and records these defaults
(update [modern-ui-storyboard.md](modern-ui-storyboard.md) with owner sign-off):

### Default Decisions (Confirm or Override Before Starting)

1. **Default Command Band density:** **Expanded (58 px)** on first launch, with 1-click
   toggle (`⌃` chevron or `Shift+Ctrl+R` / `⇧⌘R`) cycling Expanded ↔ Compact (36 px)
   and a View-tab option for Focus/Auto-Hide. Persisted in local view-state `.ini`.
2. **Icon color intensity:** Duotone semantic palette as shown on Page 2 of the
   storyboard (1.7 px stroke + 16% pastel fill + contrasting accent detail).
3. **Workbook Navigator rail default:** **Collapsed** for brand-new single-sheet
   workbooks to maximize grid space, **automatically expanded** when opening a workbook
   that contains ≥2 sheets, any SQLite table, any saved query, or any Python module
   (respecting explicit user toggle per workbook).
4. **Top tab set & order:** Primary tabs `Home · Insert · Formulas · Data · Python · View`;
   contextual tabs `Chart Design` (violet) and `Table & SQL` (sapphire).
5. **Theme scope for this milestone:** **Light-first** only (tokens structured so Dark
   Mode can be added cleanly in a later milestone without refactoring widgets).

### Phase 0 Deliverables (Coordinator Commits on Working Branch)

- Confirm Qt 6 build works locally (`cmake -B build && cmake --build build --target datahorizon_desktop`).
- Add `modern_ui_tests` target scaffold (`tests/test_modern_ui.cpp`) to `CMakeLists.txt`
  with CTest name `modern_ui` and `QT_QPA_PLATFORM=offscreen`.
- Lock the C++ interface contracts below so Phase 1 and Phase 2 workers compile cleanly
  against each other on first merge.

---

## 5. Phase 1: Foundation Wave (2 Parallel Workers)

### Worker 1A: `theme-icons` (`workspace:"share"`)

**Owns:**
- `desktop/icons/ui/*.svg` (40 semantic duotone icons from Storyboard Page 2:
  `save`, `new_book`, `open_book`, `undo`, `redo`, `sheet`, `fx`, `autosum`, `recalc`,
  `trace_prec`, `trace_dep`, `names`, `pick`, `paste`, `copy`, `cut`, `painter`,
  `borders`, `fill_color`, `wrap`, `fill_series`, `search`, `sort_filter`, `table`,
  `relations`, `sql`, `import_file`, `export_file`, `jobs`, `python`, `run_macro`,
  `rules`, `approve`, `chart_col`, `chart_bar`, `chart_line`, `chart_area`, `chart_pie`,
  `chart_scatter`, `freeze`, `panels`, `eye`, `fit_cols`, `clear`, `issues`,
  `rows_cols`, `calendar`, `portable`, `density`, `stop`)
- `desktop/uiicons.h`, `desktop/uiicons.cpp`
- `desktop/uitheme.h`, `desktop/uitheme.cpp`
- `tests/test_modern_ui_theme.h`

**Public C++ Contract:**
```cpp
namespace UiIcons {
    void ensureResources(); // Calls Q_INIT_RESOURCE(modern_ui_icons) once
    QIcon icon(const QString &name); // Cached QIcon from :/ui-icons/<name>.svg
    QPixmap pixmap(const QString &name, int logicalPx, qreal dpr = 1.0);
    QStringList allIconNames();
}

namespace UiTheme {
    struct PaletteTokens {
        QColor petrolAnchor{"#0A3644"};
        QColor emerald{"#10B981"};
        QColor teal{"#0F766E"};
        QColor sapphire{"#2563EB"};
        QColor amber{"#D97706"};
        QColor violet{"#7C3AED"};
        QColor coral{"#E11D48"};
        QColor canvas{"#FFFFFF"};
        QColor bandSurface{"#F8FAFC"};
        QColor headerSurface{"#F1F5F9"};
        QColor hairline{"#E2E8F0"};
        QColor gridline{"#EDF2F7"};
        QColor inkPrimary{"#0F172A"};
        QColor inkSecondary{"#475569"};
        QColor inkMuted{"#64748B"};
    };
    const PaletteTokens &light();
    QString applicationStyleSheet(); // Scoped QSS for DataHorizon chrome & widgets
    void apply(QWidget *window);     // Applies palette + QSS cleanly
}
```

**Acceptance Criteria:**
- Every icon in `UiIcons::allIconNames()` (≥40 icons) loads non-null as `QIcon`, renders
  non-empty transparent-background pixmaps at `16`, `20`, `24` px at both `1.0` and `2.0`
  DPR without Qt SVG warnings.
- `UiTheme::applicationStyleSheet()` styles only named classes/objectNames (never breaks
  standard Qt dialogs, system scrollbars, or cell background colors painted by
  `SheetModel` / `CellDelegate`).
- Unit tests in `tests/test_modern_ui_theme.h` pass under `QT_QPA_PLATFORM=offscreen`.

**Ready-to-Use Swarm Brief (`theme-icons`):**
> Own the DataHorizon Modern UI icon library and light-first theme layer. Create the 40
> semantic duotone SVG icons in `desktop/icons/ui/` matching the color domains in
> `docs/design/modern-ui-storyboard.md` (Teal/Emerald for Grid & Formulas, Sapphire for
> Tables/SQL/Data, Amber for Python/Actions, Violet for Charts/Views, Coral for Alerts).
> Implement `desktop/uiicons.{h,cpp}` (with `Q_INIT_RESOURCE` support for static library
> linkage and `QIcon` caching) and `desktop/uitheme.{h,cpp}` (palette tokens + scoped
> QSS that respects `CellDelegate` cell colors and cross-platform fonts). Add unit tests
> in `tests/test_modern_ui_theme.h` verifying every SVG loads cleanly at 1x and 2x DPR
> with zero Qt warnings. Do not edit `mainwindow.cpp` or `CMakeLists.txt` (provide the
> exact `qt_add_resources` snippet in your completion note for the coordinator).

---

### Worker 1B: `banner-palette` (`workspace:"share"`)

**Owns:**
- `desktop/inlinebanner.h`, `desktop/inlinebanner.cpp`
- `desktop/commandpalette.h`, `desktop/commandpalette.cpp`
- `tests/test_modern_ui_overlays.h`

**Public C++ Contract:**
```cpp
class InlineBanner : public QFrame {
    Q_OBJECT
public:
    enum class Tone { Info, Filter, Picking, Warning, Error };
    struct ButtonSpec { QString id; QString text; QString objectName; };

    explicit InlineBanner(QWidget *parent = nullptr);
    void showBanner(Tone tone, const QString &iconName, const QString &message,
                    const QList<ButtonSpec> &buttons = {});
    void clearBanner();
    Tone tone() const;
    QString message() const;
signals:
    void buttonClicked(const QString &id);
    void dismissed();
};

class CommandPaletteDialog : public QDialog {
    Q_OBJECT
public:
    struct Entry {
        QString id;
        QString label;
        QString category;    // e.g. "Home", "Data", "Python", "Sheet", "Table"
        QString shortcutText;
        QIcon icon;
        QAction *action = nullptr; // optional direct action trigger
        std::function<void()> callback;
    };

    explicit CommandPaletteDialog(QWidget *parent = nullptr);
    void setEntries(const QList<Entry> &entries);
    void openPalette();
    static QList<Entry> filterEntries(const QList<Entry> &all, const QString &query);
signals:
    void entryTriggered(const QString &id);
};
```

**ObjectNames required:**
- `InlineBanner`: caller sets objectName (e.g. `activeFilterBanner`, `pickingBanner`,
  `ruleRejectionBanner`, `externalRefreshBanner`); message label `bannerMessage`.
- `CommandPaletteDialog`: dialog `commandPaletteDialog`, input `commandPaletteInput`,
  list `commandPaletteList`.

**Acceptance Criteria:**
- `InlineBanner` renders all 5 semantic tones with accessible text contrast (≥4.5:1),
  hides cleanly when `clearBanner()` is called, supports keyboard Tab to action buttons.
- `CommandPaletteDialog::filterEntries` performs case-insensitive substring + acronym
  matching, skips disabled `QAction*` items (or marks them unavailable cleanly without
  triggering), supports `Up`/`Down`/`Return`/`Escape`, and triggers the chosen entry
  exactly once.
- Unit tests in `tests/test_modern_ui_overlays.h` verify filtering, keyboard navigation,
  disabled-action guards, and banner state transitions.

**Ready-to-Use Swarm Brief (`banner-palette`):**
> Implement two reusable Modern UI widgets per `docs/design/modern-ui-storyboard.md`
> (Page 9): `desktop/inlinebanner.{h,cpp}` (slim semantic notification/filter/picking/
> rule-rejection bar with action buttons and accessible roles) and
> `desktop/commandpalette.{h,cpp}` (keyboard-first `⌘K` / `Ctrl+K` quick command
> palette supporting live filtering over `QAction*`s and workbook navigation entries,
> ↑/↓/Enter/Esc navigation, and category badges). Do not depend on `MainWindow`.
> Write thorough unit tests in `tests/test_modern_ui_overlays.h`.

---

## 6. Phase 2: Core Modular UI Wave (4 Parallel Workers)

*Starts after Coordinator merges Phase 1 (`theme-icons` + `banner-palette`) and confirms
the base build is green.*

### Worker 2A: `command-band` (`workspace:"share"`)

**Owns:**
- `desktop/commandband.h`, `desktop/commandband.cpp`
- `tests/test_modern_ui_band.h`

**Public C++ Contract:**
```cpp
class CommandBand : public QWidget {
    Q_OBJECT
public:
    enum class Density { Expanded, Compact, Hidden };
    enum class WorkspaceMode { Sheets, TablesAndSql };
    enum class PrimaryTab { Home, Insert, Formulas, Data, Python, View };
    enum class ContextTab { None, ChartDesign, TableAndSql };

    struct ActionSet {
        // Grouped QAction* pointers owned by MainWindow (null-safe; omitted if null)
        // Quick Access: save, undo, redo
        // Home: paste, copy, cut, painter, bold, italic, borders, fillColor,
        //       alignLeft, alignCenter, alignRight, wrap, generalFmt, fixed2,
        //       percent2, moreDecimals, fewerDecimals, fillDown, clearContents,
        //       sortFilter, find, insertChart, pythonWorkspace
        // Insert: insertChart, tableFromSelection, insertRows, insertCols,
        //         addSheet, nameManager, enterTemporal
        // Formulas: functionHelp, nameManager, pickReference, tracePrecedents,
        //           traceDependents, calculateSelection, operationJobs
        // Data: sortFilter, saveNamedView, applyNamedView, clearList,
        //       relationalWorkbench, tableFromSelection, importFile, exportFile,
        //       refreshStored, operationJobs
        // Python: pythonWorkspace, nameManager, operationJobs, issuesToggle
        // View: freezeTopRow, freezeFirstColumn, freezePanes, unfreezePanes,
        //       fitColumns, showHidden, savePortableView, loadPortableView,
        //       navigatorToggle, chartDockToggle, issuesDockToggle
        // Contextual Chart: editChart, chartToFront, chartToBack, deleteChart,
        //                   selectNextChart, selectPrevChart
        // Contextual Table/SQL: relationalWorkbench, exportFile, refreshStored
        QHash<QString, QAction *> byKey;
    };

    explicit CommandBand(QWidget *parent = nullptr);
    void bindActions(const ActionSet &actions);
    void setWorkbookInfo(const QString &title, const QString &storagePill, bool readOnly);
    void setWorkspaceMode(WorkspaceMode mode);
    void setContextTab(ContextTab ctx, bool autoSwitch = true);
    void setDensity(Density density);
    Density density() const;
    void cycleDensity();
    void setPythonApprovalBadge(const QString &text, bool approved);
    void setCalculationBadge(const QString &text, bool fresh);
    void setActiveTab(PrimaryTab tab);
signals:
    void workspaceModeRequested(WorkspaceMode mode);
    void commandPaletteRequested();
    void densityChanged(Density density);
    void chartTypeQuickRequested(const QString &type); // column, bar, line, area, pie, scatter
};
```

**ObjectNames required:** `commandBand`, `commandBandHeader`, `commandBandTabs`,
`commandBandStack`, `commandBandDensityButton`, `commandBandPaletteButton`,
`workspaceModeSheetsButton`, `workspaceModeSqlButton`, `workbookTitleLabel`,
`workbookStoragePill`.

**Acceptance Criteria:**
- Exact 6 primary tabs + 2 gentle contextual tabs (`Chart Design` violet pill,
  `Table & SQL` sapphire pill) with zero horizontal jump when contextual tabs show/hide.
- Expanded mode (~58 px band), Compact single-row mode (~36 px band), and Hidden mode
  (clicking a tab transiently reveals the band; clicking away or pressing Escape hides it).
- Responsive overflow at narrow widths (~900 px) via clean scroll/overflow without
  clipping tab labels or truncating controls awkwardly.
- Every button delegates directly to `QAction*` via `QToolButton::setDefaultAction`.
- Unit tests in `tests/test_modern_ui_band.h` verify tab switching, contextual tab
  lifecycle, density cycling, null-safe binding, and disabled/checked action mirroring.

**Ready-to-Use Swarm Brief (`command-band`):**
> Build `desktop/commandband.{h,cpp}` implementing the DataHorizon ribbon-inspired
> Command Band per `docs/design/modern-ui-storyboard.md` (Pages 3 & 5) using `UiIcons`
> and `UiTheme`. Include the 36 px Unified Header Strip (Quick Access, workbook title
> + SQLite pill, 6 primary pill tabs + 2 contextual tabs, `⌘K` search button, and
> `Sheets | Tables & SQL` mode switcher) and the `QStackedWidget` band supporting
> Expanded (58 px), Compact (36 px), and Hidden modes. Bind buttons strictly via
> `QToolButton::setDefaultAction` from `ActionSet::byKey` so `MainWindow` retains full
> action ownership. Add comprehensive unit tests in `tests/test_modern_ui_band.h`.

---

### Worker 2B: `workbook-nav` (`workspace:"share"`)

**Owns:**
- `desktop/workbooknavigator.h`, `desktop/workbooknavigator.cpp`
- `tests/test_modern_ui_nav.h`

**Public C++ Contract:**
```cpp
class WorkbookNavigator : public QWidget {
    Q_OBJECT
public:
    struct Snapshot {
        QJsonArray sheets;       // [{id, name}]
        QString activeSheetId;
        QJsonArray tables;       // [{id, name, columns: [{name, type, primary_key, foreign_key}]}]
        QJsonArray queries;      // [{id, name}]
        QJsonArray modules;      // [{name, approved, rules: [...], macros: [...]}]
        QString activeObjectKind; // "sheet", "table", "query", "module"
        QString activeObjectId;
    };

    explicit WorkbookNavigator(QWidget *parent = nullptr);
    void setSnapshot(const Snapshot &snapshot);
    void clear();
    bool hasRichObjects() const; // true if >=2 sheets, or any table/query/module
signals:
    void sheetActivated(const QString &sheetId);
    void tableActivated(const QString &tableId);
    void queryActivated(const QString &queryId);
    void pythonModuleActivated(const QString &moduleName);
    void addSheetRequested();
    void newQueryRequested();
    void collapseRequested();
};
```

**ObjectNames required:** `workbookNavigator`, `workbookNavigatorTree`,
`workbookNavigatorCollapseButton`.

**Acceptance Criteria:**
- Displays collapsible sections (`Sheets`, `SQLite Tables` with expandable typed column
  metadata `PK`/`FK`/type badges, `Saved Queries`, `Python Modules` with emerald/amber
  approval indicator and rule/macro counts) using `UiIcons`.
- Preserves tree expansion state across workbook refreshes (`setSnapshot`) so routine
  cell edits never collapse the user's open table schema!
- Full keyboard navigation (Up/Down/Enter activates selected item) and clear
  `accessibleName`s.
- Unit tests in `tests/test_modern_ui_nav.h` verify snapshot diffing, expansion
  preservation, `hasRichObjects()`, and activation signals.

**Ready-to-Use Swarm Brief (`workbook-nav`):**
> Build `desktop/workbooknavigator.{h,cpp}` per `docs/design/modern-ui-storyboard.md`
> (Pages 4 & 7). Render a clean collapsible sidebar tree unifying Sheets, SQLite Tables
> (with expandable column type/PK/FK metadata), Saved Queries, and Python Modules (with
> approval status indicator and rules/macros summary) using `UiIcons` and `UiTheme`.
> Preserve expansion state across repeated `setSnapshot()` calls and emit clean
> activation signals. Write unit tests in `tests/test_modern_ui_nav.h`.

---

### Worker 2C: `grid-chrome` (`workspace:"share"`)

**Owns:**
- `desktop/gridchrome.h`, `desktop/gridchrome.cpp`
- `tests/test_modern_ui_grid.h`

**Public C++ Contract:**
```cpp
namespace GridChrome {
    // Configures clean hairlines, 26px row heights, emerald selection accent,
    // and active row/column header highlight tracking on a QTableView.
    void styleGridView(QTableView *view);

    // Installs active row/column header highlight helper (returns owned QObject child)
    QObject *installActiveHeaderHighlight(QTableView *view);

    // Modern formula bar container wrapping existing address/source/pick widgets
    // WITHOUT reparenting away their objectNames.
    void styleFormulaBar(QWidget *container, QLineEdit *address, QLineEdit *source,
                         QToolButton *fxButton, QToolButton *pickBtn, QToolButton *otherSheetBtn);

    // Modern sheet tab bar + "+" add button styling
    void styleSheetTabBar(QTabBar *tabs, QToolButton *addButton = nullptr);

    // Truthful status bar pill helpers (styles existing QLabel*s in-place so
    // objectNames status / storageStatus / selectionSummary remain intact!)
    enum class PillTone { Neutral, Ok, Info, Warning, Error };
    void setPillTone(QLabel *label, PillTone tone);
}
```

**Acceptance Criteria:**
- Styling works strictly in-place on existing `QTableView`, `QLineEdit` (`address`,
  `source`), `QTabBar` (`sheets`), and `QLabel` (`status`, `storageStatus`,
  `selectionSummary`) widgets so every existing test locator continues working.
- Active column and row headers smoothly tint emerald (`#E6F7F4` / `#0F766E`) when the
  current index changes, including coordinated `FrozenPanes` views!
- Never interferes with `CellDelegate` custom backgrounds, borders, or formula
  reference dashed outlines.
- Unit tests in `tests/test_modern_ui_grid.h` verify header highlight updates, pill tone
  property changes, and `FrozenPanes`-compatible styling.

**Ready-to-Use Swarm Brief (`grid-chrome`):**
> Build `desktop/gridchrome.{h,cpp}` implementing the modernized grid, formula bar,
> sheet tab bar, and status bar pill styling from `docs/design/modern-ui-storyboard.md`
> (Page 4). Style existing Qt widgets in-place without changing their `objectName`s,
> breaking `CellDelegate` custom cell formatting, or interfering with `FrozenPanes`.
> Add active row/column header tint tracking and semantic status pill helpers. Write
> unit tests in `tests/test_modern_ui_grid.h`.

---

### Worker 2D: `subsurfaces` (`workspace:"share"`)

**Owns:**
- `desktop/chartpanel.h`, `desktop/chartpanel.cpp`
- `desktop/relationalworkbench.h`, `desktop/relationalworkbench.cpp`
- `desktop/queryworkbench.h`, `desktop/queryworkbench.cpp`
- `desktop/pythonworkspace.h`, `desktop/pythonworkspace.cpp`

**Key Requirements (preserving 100% of existing tests in `test_chart_authoring.cpp`,
`test_python_workspace.cpp`, and `test_desktop.cpp`!):**
1. **Chart Inspector (`chartpanel.{h,cpp}`):**
   - Attach colored duotone chart icons (`chart_col`, `chart_bar`, `chart_line`,
     `chart_area`, `chart_pie`, `chart_scatter`) to the 6 `chartType_*` toggle buttons
     arranged in a clean 3×2 visual grid, plus `pick` icons on range pick buttons and
     clean card-style collapsible group frames.
   - Keep EVERY existing `objectName` (`chartPanel`, `chartName`, `chartType_*`,
     `chartGrouping`, `categoriesSource*`, `series*`, `legendPosition`, etc.) and every
     signal/validation rule verbatim!
2. **Relational & SQL Workbench (`relationalworkbench.{h,cpp}`, `queryworkbench.{h,cpp}`):**
   - Apply sapphire-accented section headers, colored `UiIcons` on Run/Cancel/Save/
     Export/Schema/Relationship buttons, clean dark-slate SQL editor styling with
     lightweight SQL keyword syntax highlighting on `querySql`, clean typed parameter
     strip, and crisp result header strip.
   - Keep `relationalObjects`, `relationalPages`, `returnToSheets`, `querySql`,
     `queryParameters`, `queryResults`, `queryStatus`, `runQuery`, etc. intact.
3. **Python Workspace (`pythonworkspace.{h,cpp}`):**
   - Apply amber-accented workspace toolbar with colored `UiIcons` (`save`, `approve`,
     `run_macro`, `pick`), clean pill styling on `workspaceStatus` and
     `workspaceApproval` (distinct Saved/Draft and Approved/Unapproved pills), refined
     dark code editor palette matching Storyboard Page 8, and clean bottom Run / Output
     & Receipts / Event Bindings tabs.
   - Keep `pythonWorkspace`, `saveModuleAction`, `reviewApproveAction`, `runButton`,
     `pickFromSheetAction`, `moduleList`, `namesList`, `codeEditor`, `runOutput`, etc.
     intact.

**Acceptance Criteria:**
- `chart_authoring` and `python_workspace` CTest suites pass 100% unmodified!
- All three surfaces visually match Storyboard Pages 6, 7, and 8.

**Ready-to-Use Swarm Brief (`subsurfaces`):**
> Modernize the three secondary desktop surfaces in-place using `UiIcons` and `UiTheme`
> per `docs/design/modern-ui-storyboard.md` (Pages 6–8): (1) `desktop/chartpanel.{h,cpp}`
> with 3×2 colored chart-type icon buttons and clean card groups; (2)
> `desktop/relationalworkbench.{h,cpp}` and `desktop/queryworkbench.{h,cpp}` with
> sapphire headers, SQL keyword highlighting, and colored toolbar icons; and (3)
> `desktop/pythonworkspace.{h,cpp}` with amber toolbar icons, distinct Saved/Approved
> pills, and refined editor styling. CRITICAL: Do NOT rename or remove any existing
> `objectName`, signal, or behavior asserted by `tests/test_chart_authoring.cpp`,
> `tests/test_python_workspace.cpp`, or `tests/test_desktop.cpp`. Run `chart_authoring`
> and `python_workspace` CTest suites to confirm zero regressions.

---

## 7. Phase 3: MainWindow Integration Wave (1 Dedicated Integrator Worker)

*Starts after Coordinator merges all four Phase 2 workers and verifies compilation.*

### Worker 3: `integrator` (`workspace:"share"`)

**Owns:**
- `desktop/mainwindow.h`, `desktop/mainwindow.cpp`
- `CMakeLists.txt` (register all new `.h`/`.cpp` files and `modern_ui_icons` Qt resources on `datahorizon_desktop`)
- `tests/test_modern_ui.cpp` (include all Phase 1–2 unit test headers + end-to-end `MainWindow` integration tests)

**Integration Checklist:**
1. **Theme & Icons Bootstrap:** Call `UiIcons::ensureResources()` and `UiTheme::apply(this)`
   in `MainWindow` constructor; attach semantic `UiIcons` to all existing `QAction*`
   instances (`saveAction`, `undoAction`, `redoAction`, `pasteAction`, `formatPainterAction`,
   `insertChartAction`, `listCriteriaAction`, `relationalWorkbenchAction`,
   `pythonWorkspaceAction`, etc.).
2. **Command Band Hosting & Legacy Toolbar Compatibility:**
   - Mount `CommandBand` at the top of the central layout (above the formula bar).
   - Bind `CommandBand::ActionSet` to `MainWindow`'s existing `QAction*`s.
   - Keep `m_toolbar` (`objectName = "workbookToolbar"`) hidden by default (or wire its
     `toggleViewAction()` cleanly so any test querying `workbookToolbar` or toggling
     classic toolbar never crashes).
   - Connect `CommandBand::workspaceModeRequested` ↔ `showRelational(...)`, auto-hiding
     the formula bar whenever `TablesAndSql` mode is active.
   - Connect contextual tabs:
     - `ChartLayer` selection non-empty → `setContextTab(ContextTab::ChartDesign, true)`
     - `showRelational(true)` → `setContextTab(ContextTab::TableAndSql, true)`
     - Returning to ordinary sheet cell → `setContextTab(ContextTab::None)`
   - Connect `CommandBand::chartTypeQuickRequested` to `ChartPanel` / chart update path
     when a chart is selected, or `insertChart()` when no chart is selected.
3. **Workbook Navigator Dock:**
   - Add left `QDockWidget` (`objectName = "workbookNavigatorDock"`) hosting
     `WorkbookNavigator`, added to `View` menu toggle actions and `CommandBand` View tab.
   - Populate `WorkbookNavigator::Snapshot` from existing workbook info, table/query
     catalogs, and code/module metadata on workbook open/refresh.
   - Apply the Phase 0 default open/collapsed rule and persist explicit user toggles in
     local view-state `.ini` alongside `CommandBand::Density`.
4. **Inline Banners & `⌘K` Command Palette:**
   - Replace plain `m_listSummary` visual presentation (keeping `listCriteriaSummary`
     accessible/updated for tests!) with a slim sapphire `InlineBanner` offering Edit /
     Save View / Clear buttons.
   - Show slim amber `InlineBanner` during active Python external reference picking
     (with `Esc Cancel` button).
   - Show slim rose `InlineBanner` on required Python rule rejection (with `Inspect Rule`
     and `Dismiss` buttons, keeping Issues dock inspectable).
   - Show slim teal `InlineBanner` when external SQLite edits are detected on reopen/refresh.
   - Bind `Ctrl+K` (`⌘K` on macOS) and `CommandBand::commandPaletteRequested` to open
     `CommandPaletteDialog` populated dynamically from `MainWindow`'s enabled menu
     actions + open sheets/tables/queries/approved macros.
5. **Grid, Formula Bar & Status Bar Polish:**
   - Apply `GridChrome::styleGridView`, `installActiveHeaderHighlight`, `styleFormulaBar`,
     `styleSheetTabBar`, and semantic `GridChrome::setPillTone` updates whenever storage
     state, calculation freshness, or rule activity changes.
6. **End-to-End Integration Tests (`tests/test_modern_ui.cpp`):**
   - Command Band density cycling & persistence across restart.
   - Contextual `Chart Design` tab appears on chart selection and hides on Escape.
   - Mode switcher (`Sheets` ↔ `Tables & SQL`) hides/shows formula bar cleanly.
   - `⌘K` Command Palette filters & executes an action (`Add sheet` or `Toggle freeze`).
   - Workbook Navigator populates sheets/tables/queries/modules and navigates on click.
   - Inline banners appear & clear for list filter, Python reference pick, and rule rejection.
   - Narrow window (900×640) layout renders without overlap or zero-height grid.

**Ready-to-Use Swarm Brief (`integrator`):**
> Integrate all Phase 1 and Phase 2 Modern UI modules (`UiIcons`, `UiTheme`,
> `CommandBand`, `WorkbookNavigator`, `InlineBanner`, `CommandPaletteDialog`,
> `GridChrome`) into `desktop/mainwindow.{h,cpp}` and `CMakeLists.txt`. Preserve every
> existing `objectName`, `QMenuBar` item, shortcut, and managed REST operation path.
> Persist Command Band density and Navigator state in local view-state `.ini`. Assemble
> `tests/test_modern_ui.cpp` combining all module test headers plus end-to-end
> `MainWindow` integration tests, and confirm `modern_ui`, `chart_authoring`, and
> `python_workspace` pass before reporting done.

---

## 8. Phase 4: Verification & Hardening Wave (2 Parallel Workers)

*Starts after Coordinator merges Phase 3 (`integrator`). Both workers run in
`workspace:"inherit"` as read/run verifiers.*

### Worker 4A: `test-verifier` (`workspace:"inherit"`)

**Responsibilities:**
1. Run the full build and test matrix:
   ```bash
   cmake --build build --target DataHorizon modern_ui_tests chart_authoring_tests python_workspace_tests desktop_tests desktop_benchmark relational_desktop_benchmark
   ctest --test-dir build -R '^(modern_ui|chart_authoring|python_workspace|desktop|chart_svg_probe_smoke|development_bundle_signature)$' --output-on-failure
   PYTHONPATH=service python3 -m unittest discover -s tests
   ```
2. Run desktop performance/RSS checks (`desktop_benchmark`, `relational_desktop_benchmark`)
   to confirm SVG icon caching, QSS styling, and `WorkbookNavigator` add negligible RSS
   and frame-time overhead compared to baseline evidence in `docs/design/evidence/`.
3. Capture verification screenshots (offscreen/native) of:
   - `Supplies.dhwb` on `Home` tab (Expanded + Compact modes)
   - Selected chart with contextual `Chart Design` tab + Chart Inspector
   - `Tables & SQL` mode with `Table & SQL` contextual tab
   - Side-by-side Python Workspace with active picking banner
   - Active filter banner + `⌘K` Command Palette
4. Record commands, exit codes, and timings in
   `docs/design/evidence/modern-ui-verification.txt`.

### Worker 4B: `ux-a11y-reviewer` (`workspace:"inherit"`)

**Responsibilities:**
1. **Keyboard & Accessibility Audit:** Verify Tab/Shift+Tab focus order, `⌘K` / `Esc`
   round-trips, `⇧⌘R` band toggle, screen-reader `accessibleName` / `accessibleDescription`
   on every new button, tab, banner, and tree item.
2. **State & Guard Audit:** Verify read-only workbook, busy in-flight operation,
   no-workbook state, and filtered list view properly disable/enable Command Band
   actions without stale visual states.
3. **Storyboard Fidelity & Code Hygiene Audit:** Diff captured screenshots against
   [datahorizon-modern-ui-storyboard.pdf](../../output/pdf/datahorizon-modern-ui-storyboard.pdf),
   check narrow-window (900 px) ergonomics, verify `// SPDX-License-Identifier: GPL-3.0-only`
   on every new file, and verify zero stray changes in `service/` or unrelated files.
4. Post a concise pass/fail review report; any P0/P1 defect routes back to the owning
   worker before final coordinator sign-off.

---

## 9. Coordinator Merge Protocol & Risk Controls

1. **Sequential wave merges, parallel wave execution:** Merge Phase 1 branches into the
   feature branch and run `cmake --build build --target datahorizon_desktop` *before*
   spawning Phase 2 workers, so Phase 2 workers inherit finalized `UiIcons`, `UiTheme`,
   `InlineBanner`, and `CommandPaletteDialog`. Repeat between Phase 2 and Phase 3.
2. **Never kill a worker with unmerged edits:** Always merge a `workspace:"share"`
   worker's branch and confirm build/tests pass before calling `kill`.
3. **High-risk regressions to watch:**
   - *Hidden `QToolBar` breaking tests:* Ensure `workbookToolbar` still exists and holds
     expected actions or verify no test clicks geometry on `m_toolbar` directly.
   - *Global QSS bleeding into cell backgrounds:* Scope QSS strictly via class/objectName
     selectors (e.g., `QWidget#commandBand`, `QFrame#inlineBanner`)—never apply a blanket
     `QTableView::item { background: ... }` rule that overrides `Qt::BackgroundRole`!
   - *macOS bundle signature:* On macOS, re-run `development_bundle_signature` after
     adding Qt resources (`modern_ui_icons`) to confirm the signed app bundle verifies.
   - *CI test duration:* Keep `modern_ui` under 60 s offscreen; never add slow service
     spawns to `tests/test_desktop.cpp`.

## 10. Completion Criteria

The modernized UI milestone is complete only when:
- [ ] All 5 Phase 0 owner decisions are recorded in [modern-ui-storyboard.md](modern-ui-storyboard.md).
- [ ] All Phase 1–3 modules are merged with zero compiler warnings (`-Wall -Wextra -Wpedantic`).
- [ ] CTest passes 100%: `modern_ui`, `chart_authoring`, `python_workspace`, `desktop`,
      `chart_svg_probe_smoke`, and (on macOS) `development_bundle_signature`.
- [ ] Python service suite passes unchanged (`PYTHONPATH=service python3 -m unittest discover -s tests`).
- [ ] `desktop_benchmark` shows no material RSS or paint-latency regression.
- [ ] `ux-a11y-reviewer` signs off on keyboard navigation, accessibility names, read-only/busy
      guards, narrow-window layout, and storyboard visual fidelity.
- [ ] Verification evidence and screenshots are recorded under `docs/design/evidence/`.
