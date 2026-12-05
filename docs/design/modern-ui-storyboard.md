# Modernized desktop UI storyboard

Status: Draft 0.1, December 4, 2026. Visual and interaction design proposal for
review. No desktop implementation code has been changed; Qt Widgets with C++
remains the selected GUI stack across Windows, macOS, and Linux.

The companion 10-page landscape storyboard PDF lives at
[output/pdf/datahorizon-modern-ui-storyboard.pdf](../../output/pdf/datahorizon-modern-ui-storyboard.pdf).
It builds on the historical [desktop UI wireframes](ui-wireframes.md),
[structured table and query wireframes](relational-workbench-wireframes.md),
[chart authoring wireframes](charts-authoring-wireframes.md), and
[Python workspace design](python-workspace-design.md), unifying them under a
cohesive, modern visual language.

## Design goals

1. **Clean, light-first canvas.** Replace heavy grey desktop chrome with crisp
   white and cool-slate surfaces (`#FFFFFF`, `#F8FAFC`) and subtle 1 px
   hairline dividers (`#E2E8F0`) so spreadsheet data, charts, and conditional
   formatting remain the visual focus.
2. **Color-coded semantic iconography.** Keep chrome neutral and put color
   purposefully into bundled duotone SVG icons (`24x24` grid rendered via
   `QSvgRenderer` at native 1x/2x DPI). Distinct silhouettes and labels ensure
   color enriches visual scanning without being the sole accessibility cue.
3. **Ribbon-inspired, not an Excel clone.** Borrow Excel's spatial,
   task-grouped discoverability via an airy **Command Band** (~58 px expanded,
   ~36 px compact, or auto-hidden for large datasets) rather than Excel's
   multi-tier boxed ribbon (~115 px). Keep the native OS menu bar intact.
4. **Elevate DataHorizon's three native pillars.** Freeform sheets, SQLite
   structured tables & SQL queries, and embedded Python automation sit as
   first-class tabs and workspace modes without cluttering everyday spreadsheet
   editing.
5. **100% Qt Widgets native.** Every proposed component maps directly to
   standard Qt 6 Widgets (`QMainWindow`, `QTabBar`, `QStackedWidget`,
   `QToolButton`, `QTableView`, `QDockWidget`, `QStatusBar`) with no webview
   dependencies.

## Storyboard page map

| PDF page | Surface | Summary |
| --- | --- | --- |
| 1 | Cover & design vision | Core pillars and modernized desktop preview |
| 2 | Visual language & iconography | Brand-derived palette tokens and 40-icon duotone specimen sheet |
| 3 | Command Band anatomy | Expanded (58 px), Compact (36 px), and Focus/Auto-Hide modes vs. Excel's ribbon |
| 4 | Everyday sheet workspace (`Home`) | `Supplies.dhwb` grid, syntax-colored formula chips, collapsible Workbook Navigator, status bar pills |
| 5 | Complete Command Band map | All 6 primary tabs (`Home`, `Insert`, `Formulas`, `Data`, `Python`, `View`) + 2 contextual tabs |
| 6 | Chart authoring (`Chart Design`) | Signed-off "Insert at once, then adjust" workflow with violet contextual tab and visual Chart Inspector |
| 7 | Relational tables & SQL (`Table & SQL`) | Schema tree, managed SQL editor with typed parameters, paginated result grid, auto-hidden formula bar |
| 8 | Side-by-side Python workspace (`Python`) | Separate top-level Python Workspace window paired with main sheet's amber picking banner and approval badge |
| 9 | Operational states & feedback | Active list filter banner, required rule rejection + Issues dock, background recalc / external SQLite refresh, `⌘K` Command Palette |
| 10 | Qt Widgets mapping & sign-off | Component mapping, macOS/Windows/Linux polish, and open owner review decisions |

## Color palette & semantic iconography

Derived directly from DataHorizon's application emblem
([desktop/icons/datahorizon.png](../../desktop/icons/datahorizon.png)):

| Domain | Primary token | Accent / tint | Used for |
| --- | --- | --- | --- |
| Brand anchor | `#0A3644` (Petrol) | `#F8FAFC` / `#E2E8F0` | Titles, active ink, neutral band surfaces & hairlines |
| Grid & formulas | `#0F766E` / `#10B981` (Emerald/Teal) | `#ECFDF5` / `#CCFBF1` | Active cell/header highlight, sheets, `fx`, AutoSum, recalc, stored state |
| Tables, SQL & data | `#2563EB` (Sapphire) | `#EFF6FF` / `#DBEAFE` | SQLite tables, SQL queries, relationships, sort/filter, import/export |
| Python & actions | `#D97706` / `#F59E0B` (Amber) | `#FFFBEB` / `#FEF3C7` | Python workspace, macros, event rules, reference picking, clipboard/painter |
| Charts & views | `#7C3AED` (Violet) | `#F5F3FF` / `#EDE9FE` | Chart authoring, Chart Design contextual tab, freeze panes, docks, borders |
| Alerts & destructive | `#E11D48` (Coral) | `#FFF1F2` / `#FFE4E6` | Clear, cut, cancel jobs, required rule rejections, Issues dock |

## Command Band & navigation architecture

- **Unified Header Strip (36 px):** Quick Access buttons (Save, Undo, Redo),
  workbook title and `.dhwb` storage badge (`SQLite • Managed`), pill-style
  task tabs, inline **`⌘K` Command Palette** search, and the
  **`Sheets | Tables & SQL`** mode switcher.
- **Primary tabs (6):**
  - **Home** — Clipboard & Format Painter, Font & Borders/Fill, Alignment &
    Wrap, Number formats (`$`, `%`, `.00`), Fill/Clear, Sort & Filter, Find,
    quick Chart & Python launchers.
  - **Insert** — Insert Chart (instant + type shortcuts), Table from Selection,
    Insert Rows/Columns, Add Sheet, Define Name, Date/Time.
  - **Formulas** — Function Catalog (`fx`), AutoSum, Name Manager, Pick
    Reference, Trace Precedents/Dependents, Recalculate Selection, Calc Jobs.
  - **Data** — Sort & Filter List, Named List Views, Clear List View, Tables &
    Queries, Relationships, SQL Workbench, Import/Export (XLSX/ODS/CSV),
    Refresh Stored Data, Operation Jobs.
  - **Python** — Python Workspace, Run Macro, Event Rules badge, Review &
    Approve (with live code-fingerprint approval status), Workbook Names,
    Receipts & Logs, Rule Issues.
  - **View** — Freeze Panes, Auto-Fit Columns, Show Hidden, Portable Views
    (Save/Load), Dock toggles (Workbook Navigator, Chart Panel, Issues), Band
    Density toggle.
- **Contextual tabs (2):**
  - **Chart Design** (soft violet tint) — appears when a chart is selected on a
    sheet.
  - **Table & SQL** (soft sapphire tint) — appears when inspecting a native
    SQLite table or saved query (with the sheet formula bar hidden per the
    relational contract).
- **Density modes:** Expanded (58 px, icon + label, default), Compact single
  row (36 px, `⇧⌘R` or collapse chevron), and Focus/Auto-Hide (header strip
  only; clicking a tab reveals commands transiently).

## Qt 6 Widgets mapping

| Modern UI element | Candidate Qt Widgets implementation | Notes |
| --- | --- | --- |
| Unified header & tabs | `QWidget`, `QTabBar`, `QToolButton` | Hosted in `QMainWindow`; native OS `QMenuBar` stays intact |
| Command Band | `QStackedWidget` per tab + `QToolButton` | Supports Expanded, Compact, and Hidden density states |
| Colored iconography | Bundled `.svg` Qt resources + `QIcon` | Crisp HiDPI rendering on Retina and Windows 125%/150%/200% scaling |
| Workbook Navigator | `QDockWidget` + `QTreeWidget` | Unifies Sheets, Tables, Queries, and Python modules; collapsible |
| Modernized grid | `QTableView` + `QStyledItemDelegate` | Active header tint, subtle hairlines, emerald focus frame, syntax reference borders |
| Inline banners & `⌘K` | Slim `QFrame` strips + frameless `QDialog` | Non-blocking feedback for filters, picking, rule rejections, external refresh, quick command search |

## Preserved architectural contracts

- GUI operations continue to go exclusively through the shared REST engine;
  direct SQLite edits remain supported without replaying skipped change
  handlers on reopen.
- The Python Workspace remains a separate top-level Qt window that can sit side
  by side with the spreadsheet while sharing the main window's REST session.
- Chart authoring preserves the signed-off "Insert at once, then adjust"
  workflow and service-side SVG rendering.
- Storage state, calculation freshness, active Python rules, required-rule
  rollbacks, and bounded selection summaries remain explicitly visible.

## Open decisions before implementation

1. **Default Command Band density:** Start in **Expanded (58 px)** with a
   one-click Compact toggle, or default straight to **Compact (36 px)**?
2. **Icon color intensity:** Confirm whether the proposed duotone semantic
   palette strikes the right clean-yet-colorful balance, or adjust saturation.
3. **Workbook Navigator rail default:** Open by default, or collapsed until a
   workbook contains tables, queries, or Python modules?
4. **Top tab set & order:** Confirm `Home · Insert · Formulas · Data · Python · View`
   plus contextual `Chart Design` and `Table & SQL`.
5. **Follow-up design passes:** Whether to storyboard a companion **Dark Mode**
   and modernized **key dialogs** (Format Cells, Create Table, Import/Export,
   Review & Approve) before beginning Qt implementation.
