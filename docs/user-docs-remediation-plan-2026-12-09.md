# End-User Documentation Remediation Plan — December 9, 2026

**Status:** Draft plan — ready for execution.  
**Baseline review:** [user-docs-review-2026-12-09.md](user-docs-review-2026-12-09.md) (reviewed at `main` @ `d68a07a`).  
**Scope:** End-user documentation in `docs/user/`, static generator in `tools/build_docs.py`, verification tests in `tests/test_docs_build.py`, CI in `.github/workflows/docs.yml`, CLI help strings in `service/datahorizon/cli.py`, optional Qt metadata export in `tools/capture_doc_screenshots.cpp`, and upfront triage of the 12 product bugs surfaced during the review.

---

## 1. Goals, Boundaries & Key Repo Findings

### Outcome

Bring the published user documentation (<https://hybridmachine.github.io/DataHorizon/>) into exact alignment with the shipped DataHorizon preview across macOS, Windows, and Linux, fill the missing operational and reference guides, refocus task pages on user outcomes rather than engine internals, and add automated build/test guardrails so UI labels, counts, examples, and limits cannot drift again.

### Invariants & Boundaries

- **Document shipped reality, never aspirational behavior.** If a §3 product bug is deferred rather than fixed immediately, document the actual current behavior and workaround plainly.
- **Keep product fixes separate from doc PRs** except where CLI argparse help strings (`service/datahorizon/cli.py`) or screenshot/metadata export (`tools/capture_doc_screenshots.cpp`) directly feed the doc generator.
- **Zero third-party pip dependencies** remain required to build and test the documentation (`tools/build_docs.py` stays stdlib-only).
- **Offline portability and validation** remain mandatory: zero broken relative links, zero missing `#anchor` targets, zero missing images, and zero external CDN/font/script dependencies.

### Codebase Facts Verified Before Planning

Checking the generator and service sources surfaced four details that simplify execution:

1. **Prev/Next pager already exists (§7.5):** `tools/build_docs.py` (`L1258–L1275`) already renders `<nav class="page-pager">` inside `body_shell_html` and `docs/user/assets/css/docs.css` styles it (`templates/page.html` only hosts `${body_shell_html}`). Phase 7 should verify pager layout and Quick Start continuity rather than adding a second pager.
2. **OpenAPI schemas already exist in `service.py` (§6.5):** `service/datahorizon/service.py:openapi()` already defines `components.schemas`, including the full `OperationRequest` discriminated `oneOf` catalog (with per-action `required`, `properties`, `description`, and `example`). `tools/build_docs.py:generate_openapi_page()` simply ignores `requestBody`, `responses`, and `components.schemas` today.
3. **Volatile function set is duplicated:** `tools/build_docs.py:33` hard-codes `VOLATILE_FUNCTIONS`, whereas `service/datahorizon/formulas/registry.py` exposes live `VOLATILE_FUNCTIONS`. Phase 6 should import it directly.
4. **Synced tabs already exist (`:::tabs[sync=…]`):** `build_docs.py` and `docs/user/assets/js/docs.js` already synchronize tab groups sharing a `data-sync` key by matching `data-tab` labels. Use `sync=os` for 3-way OS build tabs (`macOS` / `Windows` / `Linux`) and `sync=shell` for 2-way CLI shell tabs (`macOS / Linux (bash/zsh)` / `Windows (PowerShell 7)`).

### Plan Review Amendments (December 9, 2026)

A second pass verified the plan against the sources before execution. These amendments take
precedence over the phase text below where they conflict:

1. **HTML comment directives need generator support.** `MarkdownRenderer._render_blocks()` only
   recognises `<!-- raw-html -->` and `<!-- dev-docs-card -->`. Any other `<!-- … -->` line renders
   as visible paragraph text. Phase 2B must first teach the renderer to drop standalone
   single-line HTML comments, everywhere including inside `:::tabs` panels.
2. **Doc-test directive contract (Phase 2B).** `<!-- doc-test: group=<name> -->` applies to the
   next fenced block, including inside a tab panel. `<!-- doc-test: group=<name> expect=2 -->`
   asserts a non-zero exit code.
   - Blocks run in document order per group, in one fresh temp directory per group.
     `group=<name>` with the same name on different pages shares the directory only within one page.
   - Only `sh` (run with `bash`) and `python` (run with `sys.executable`) blocks are executed.
     `powershell` blocks run only when `pwsh` is on `PATH`. Untagged blocks are never executed.
   - The runner sets an absolute `PYTHONPATH` to `service/`, strips a leading `PYTHONPATH=service `
     prefix, and maps `python3` to `sys.executable` (a bash function), so examples stay
     copy-pasteable from the repository root.
3. **CLI exit codes, verified:**
   - `0`: success.
   - `1`: rejected or failed, with structured JSON on stderr (`cli.py:915-929`).
   - `2`: confirmation required (`CONFIRMATION_REQUIRED`, `cli.py:244-247`) or an argparse usage error.
   - `128+N`: interrupted by signal N.
   - `query run` with invalid SQL is the known exception: exit `0` with `status:"failed"`.
4. **Phase 6F without a Qt build.** The docs CI job has no Qt toolchain, and a Qt `QAction` dump
   can't run there. Replace 6F's CI guard with a **static UI-label lint**.
   - Extract every `tr("…")` / `QStringLiteral` label literal from `desktop/*.cpp|*.h`.
   - Fail when a bold UI path segment in the guides (`**File → Save a copy…**`, `**Clear Filter**`)
     isn't a known label, with a small allowlist for non-label emphasis.
   - The Qt-instantiated `--dump-actions` inventory stays a deferred follow-up for desktop CI.
5. **Phase 6B keeps service categories unchanged.** `desktop/functionhelper.cpp` displays the
   engine `category` strings, so the 19 → 15 Excel-category mapping lives only in
   `tools/build_docs.py`. A test fails on any unmapped category.
6. **Phase 6E error-code guard is one-directional.** The service raises about 100 distinct codes.
   The test fails when `reference/error-codes.md` documents a code that no longer exists in
   `service/datahorizon/**`. It doesn't require every internal code to be documented.
7. **Phase 0 does not file GitHub issues automatically.** Filing is outward-facing and needs the
   owner's go-ahead. Decisions are recorded in the Phase 0 decision log below, and product fixes
   stay out of the docs change set. Where a defect affects documented behaviour, the docs
   describe current behaviour and the workaround.
8. **Phase 7.6 annotated Tour screenshot.** Implement as numbered HTML/CSS callouts over the
   existing `workspace-supplies.png` (no Qt rebuild needed). A regenerated, purpose-built
   screenshot remains optional.
9. **Execution model.** All phases land in one working tree for review, not separate PRs.
   Committing and opening PRs is left to the owner.

---

## 2. Delivery Sequence & Dependencies

Each phase is scoped as an independently reviewable, shippable PR (or small PR pair) with concrete verification criteria.

| Phase | Deliverable | Review Coverage | Primary Touched Areas | Predecessors |
| --- | --- | --- | --- | --- |
| **Phase 0** | Triage & decision record for 12 product bugs | §3 (items 1–12) | Issue tracker / decision log (code PRs separate) | None |
| **Phase 1** | Quick Start, desktop UI label accuracy & Keyboard Shortcuts rebuild | §4.1, §5 | `docs/user/content/quick-start/**`, `guide/**`, `reference/keyboard-shortcuts.md` | Phase 0 (items 6, 10, 12 decisions) |
| **Phase 2** | Runnable CLI/SDK examples, canonical Customers/Orders fixture & CI example runner | §4.2, §8.5 | `docs/user/content/guide/**`, `quick-start/installation.md`, `tests/test_docs_examples.py`, `.github/workflows/docs.yml` | Phase 0 (items 1, 2, 7 decisions) |
| **Phase 3** | Behavioral & limit accuracy + Excel differences callout | §4.3 | `docs/user/content/guide/**`, `reference/compatibility-and-limits.md`, `quick-start/core-concepts.md` | Phase 0 (items 3, 4, 5, 9, 11 decisions) |
| **Phase 4** | Windows / PowerShell CLI & service parity | §6.1 | `docs/user/content/**`, `tools/build_docs.py` (PowerShell highlight polish) | Phase 2 |
| **Phase 5** | New task & reference pages + missing feature coverage | §6.2, §6.3, §6.4, §6.5 | `docs/user/site.json`, 4–5 new `.md` pages, guide updates, `glossary.md` | Phases 1–4 |
| **Phase 6** | Generator hardening, live tokens, CLI help, OpenAPI schemas, categories & action-metadata automation | §8.1–§8.4, §8.6–§8.8, §6.5 (REST/CLI/SDK/Capabilities) | `tools/build_docs.py`, `service/datahorizon/cli.py`, `tools/capture_doc_screenshots.cpp`, `tests/test_docs_build.py`, `docs/user/README.md` | Phases 1, 3, 5 |
| **Phase 7** | Audience, tone, deduplication, terminology & visual polish pass | §7.1–§7.10 | `docs/user/content/**`, `docs/user/assets/img/**`, `docs/user/README.md` | Phases 1–6 |

---

## 3. Phase-by-Phase Plan

### Phase 0 — Product Bug Triage & Decision Gate (§3)

**Goal:** File and triage all 12 product defects found during the review before locking in prose that depends on them. Do not block doc work on long-running engine changes; instead, record an explicit **Fix now** vs. **Document current behavior now, fix later** decision for each item.

| # | Defect (from §3) | Code Location | Doc Dependency | Recommended Triage |
| --- | --- | --- | --- | --- |
| 1 | Owner-channel macro execution times out on Windows (`MACRO_TIMEOUT`); also verify desktop **Review & approve** on Windows | `service/datahorizon/service.py` / worker spawn & stdin pipe | `python-sdk.md` Option B, `first-workbook.md` `supplies_workspace.py exercise`, Windows CI example test | **Fix high priority** (breaks core Windows workflow); until fixed, add explicit Windows known-issue note and skip/xfail only the affected Windows test case with issue link |
| 2 | `relationship create` CLI fails when JSON includes `"name"` (`got multiple values for argument 'name'`) | `service/datahorizon/cli.py:831` | `relationships-and-integrity.md` CLI tab | **Fix docs in Phase 2** (pass name positionally, omit `"name"` from JSON) and optionally accept/validate matching `"name"` in CLI |
| 3 | Blank / mixed-type comparisons return `#VALUE!` (`=A20=""`, `="a"=1`, `=1=TRUE`, `="1"+1`) | `service/datahorizon/formulas/evaluator.py:956-978` | `formulas-and-calculation.md`, `compatibility-and-limits.md` | **Decide product contract:** if Excel parity is desired, schedule engine PR; in Phase 3 document current behavior clearly under "Differences from Excel" |
| 4 | Base `=`/`<` comparison is case-sensitive while lookups/criteria casefold | `service/datahorizon/formulas/evaluator.py:882` | `formulas-and-calculation.md`, `compatibility-and-limits.md` | Same as #3 |
| 5 | Operator precedence differs from Excel (`=-2^2` → `-4`; `2^3^2` → `512`) | `service/datahorizon/formulas/parser.py:335-336,422` | `formulas-and-calculation.md`, `compatibility-and-limits.md` | Same as #3 (also evaluate Conversion Report warning on XLSX import) |
| 6 | `AutoSum` Command Band button defined but never bound (stays hidden) | `desktop/commandband.cpp:688`; `desktop/mainwindow.cpp:1870-1931` | `tour-of-the-interface.md` | Remove AutoSum from docs in Phase 1 until wired and tested |
| 7 | `query run` with invalid SQL exits `0` with `status:"failed"` on stdout | `service/datahorizon/cli.py` | `cli-guide.md` exit-code table | File small CLI bug; document actual exit behavior in Phase 2 and update once fixed |
| 8 | `--url` without `DATAHORIZON_TOKEN` prints bare `KeyError` (`'DATAHORIZON_TOKEN'`) | `service/datahorizon/cli.py` | `cli-guide.md`, `troubleshooting.md` | File small CLI UX bug; document required env var clearly |
| 9 | `direct-sql` fails on `VACUUM` with raw SQLite error instead of `UNSUPPORTED_DIRECT_SQL` | `service/datahorizon/cli.py:31-32` | `direct-sqlite-access.md` | Document actual authorizer blocklist + `VACUUM` caveat in Phase 3; file small CLI consistency bug |
| 10 | Linux shortcut collision: `Fill right` (`Ctrl+R`) overlaps `QKeySequence::Replace` on KDE and Refresh | `desktop/mainwindow.cpp:891-906,915-916` | `keyboard-shortcuts.md`, `editing-and-types.md` | File desktop bug; document actual bindings per OS in Phase 1 |
| 11 | `ERROR.TYPE` returns `#N/A` for `#SPILL!`/`#CALC!` instead of `9`/`14` | `service/datahorizon/formulas/errors.py:18` | `formulas-and-calculation.md` / `functions.html` | File small formula bug; note caveat until fixed |
| 12 | Windows interpreter lookup tries `python3` before `python`, hitting Microsoft Store alias stub | `desktop/servicepaths.cpp:42-44` | `installation.md`, `troubleshooting.md` | File Windows desktop bug; document `py -3` / `python` / `DATAHORIZON_PYTHON` and Store-alias workaround in Phases 2 & 5 |

**Exit criteria:** Every item has an issue or explicit decision recorded; doc phases know whether to document current behavior or wait for a short fix.

#### Phase 0 decision log (December 9, 2026)

No product code changes in this change set. Every item is **Document current behaviour now, fix
later**. GitHub issues are to be filed by the owner, or on the owner's go-ahead.

| # | Decision | Doc treatment |
| --- | --- | --- |
| 1 | Fix later, high priority. | Windows known-issue note on python-sdk.md Option B and the Supplies `exercise` example; the doc-test is skipped on Windows only. Troubleshooting entry. |
| 2 | Fix later; docs pass the name positionally. | Corrected CLI example. |
| 3–5, 11 | Product contract decision pending (Excel parity vs current semantics). | "Differences from Excel" warning with verified workaround idioms. |
| 6 | Fix later. | AutoSum removed from docs. |
| 7 | Fix later. | Exit-code table notes the `query run` exception. |
| 8 | Fix later. | `DATAHORIZON_TOKEN` requirement stated plainly; troubleshooting entry. |
| 9 | Fix later. | `direct-sql` page lists the real blocklist and the `VACUUM` caveat. |
| 10 | Fix later. | Shortcut table documents actual per-OS bindings. |
| 12 | Fix later. | Install and troubleshooting pages recommend `py -3` / `DATAHORIZON_PYTHON` and warn about the Store alias. |

---

### Phase 1 — Desktop UI Label Accuracy & Keyboard Shortcuts Rebuild (§4.1, §5)

**Goal:** Fix every wrong button name, menu path, dialog label, badge state, and shortcut so a new user following Quick Start or any desktop guide succeeds on the first try.

#### 1A. Naming decisions (lock before editing)

Resolve the two UI-vs-doc naming mismatches explicitly (default recommendation: match shipped Qt labels unless a desktop rename PR lands first):
- Dock title: **`Workbook`** (currently called "Workbook Navigator" in docs; `mainwindow.cpp:1738,1744`).
- Settings dialog: **`DataHorizon Settings`** (currently "App Settings"; `appsettings.cpp:259`).
- Saved queries: **`Save definition…` / `Save as…`** in Query Workbench, **`Save View`** on Data band (`queryworkbench.cpp:350-351`, `commandband.cpp:732`).
- Chart panel: **`Chart`** panel (`View → Chart`) vs. "Chart Inspector" — pick one term matching the UI title.
- Names: **`Defined Names`** vs. **`Workbook Names`** — align with UI labels (`Name Manager` / `Workbook Names`) and document in the terminology table.

#### 1B. Quick Start fixes (`docs/user/content/quick-start/`)

- **`first-workbook.md`**:
  - §1 & §7: Distinguish **File → Save** (`⌘S` / `Ctrl+S`, opens Save a copy on untitled workbooks) vs. **File → Save a copy…** (`⇧⌘S` macOS, `Ctrl+Shift+S` Linux, no default shortcut on Windows).
  - §3: Update **App Settings → Formulas** to **DataHorizon Settings → Formulas**.
  - §4: Remove non-existent Home-band **Currency (`$`)** button; instruct clicking **0.00** (or **Format Cells → Number → Currency**, noting it displays `20.50 USD`).
  - §4.5: Fix Redo shortcuts per OS (`⇧⌘Z` macOS, `Ctrl+Y` Windows, `Ctrl+Shift+Z` Linux).
  - §5: Rewrite Sort & Filter steps to match `listcriteriadialog.h`: check **First row is a header**, set **Source column (A=1)** spin box to `2` (for Quantity), switch value type from **Text** to **Number**, enter `> 2`, click **OK**. Update banner button name to **Clear Filter** (and note **Edit Criteria…** on banner; **Data → Clear list view** in menu).
- **`tour-of-the-interface.md`**:
  - §1: Replace `SQLite • Managed` with all 5 shipped storage badge states (**SQLite · Auto-saved**, **SQLite · Draft**, **SQLite · Read-only**, **SQLite · Repair**, **Local SQLite**).
  - §2: Fix Command Band rows to match `commandband.cpp`:
    - Density 3rd mode: **Hidden** (not "Focus / Auto-Hide").
    - **Home**: Paste/Copy/Cut, Painter, **Fill Down**, **Clear** (contents), **General**, **0.00**, **%**, **More Decimals**, **Fewer Decimals**; note Paste values/formats, Fill numeric series, Clear all live in **Edit** menu and Clear formatting lives in **Format** menu.
    - **Formulas**: Remove unbound **AutoSum** until wired.
    - **Data**: **Tables & SQL**, **Create Table**, **Save View**, **Apply View**, **Clear Filter**, **Refresh Stored**, **Jobs**.
    - **Python**: **Python approval status** badge (not "Event Rules badge") and **Jobs & Logs** (not "Receipts & Logs").
  - §3: Update dock name/toggle to **Workbook** (per 1A), section title to **SQLite Tables (n)**, and context menu items to **Open**, **Add sheet**, **New saved query** only; clarify that sheet rename/duplicate/hide/unhide/tab color live on the **sheet-tab right-click menu**.
  - §5: Fix banner text (`Picking a cell or range reference for Python · Click or drag cells · Esc to cancel`), clarify **Inspect Rule** opens Python Workspace, and note external-refresh banner has only **Dismiss**.

#### 1C. Spreadsheet, Relational & Interop UI fixes (`docs/user/content/guide/`)

- **`guide/spreadsheets/editing-and-types.md`**:
  - Remove Fill Up / Fill Left; document **Fill down** (`Ctrl+D`), **Fill right** (`Ctrl+R`), **Fill from top-left**.
  - Fix Find & Replace to two actions: **Find in selection…** (`Ctrl+F`) and **Replace all in selection…** (`Ctrl+H` Windows/GNOME, `Ctrl+R` KDE, none macOS), plus **Find next / previous** (`F3`/`Shift+F3`, `Ctrl+G`).
  - Fix Clear paths: **Edit → Clear contents**, **Edit → Clear all (contents and formats)**, **Format → Clear formatting**, Home band **Clear** (contents).
  - Fix Redo per-OS shortcut.
- **`guide/spreadsheets/formatting-and-layout.md`**:
  - Gradients: clarify Format Cells dialog offers **Start** and **End** colors (2 stops); confirm and state multi-stop (up to 16 stops) preservation via XLSX/ODS/API.
  - Borders: change "All 14 Excel border line styles" to "13 line styles (plus `none`)" (also update `compatibility-and-limits.md` v11 row).
  - Freeze Panes: use exact menu labels (**Freeze top row**, **Freeze first column**, **Freeze panes above and left of active cell**, **Unfreeze panes**).
  - Settings: rename to **DataHorizon Settings**, accurately describe **General** (preferences storage path) and **Appearance** (notes density is controlled from the View tab).
- **`guide/spreadsheets/sheets-and-structure.md`**:
  - Move sheet hide/unhide/color/rename/duplicate attribution from Navigator to the **sheet-tab right-click menu**.
- **`guide/spreadsheets/lists-sort-and-filter.md`**:
  - Match `listcriteriadialog.h`: exact operators (`=`, `<>`, `>`, `<`, `>=`, `<=`, `contains`) and value types including **NULL**; remove "blank/non-blank rules".
  - Fix steps (**First row is a header**, numeric **Source column (A=1)**, **Number** type, **OK**), banner (**Edit Criteria…**, **Clear Filter**), and menu (**Apply named list view…**, **Delete named list view…**, **Clear list view**).
- **`guide/spreadsheets/charts.md`**:
  - Change "Multi-line chart title" to single-line field (max 255 characters).
  - Align chart grouping names with `chartpanel.cpp` (**Clustered** / **Stacked**) after confirming per-type applicability in code.
- **`guide/relational/structured-tables.md`**: **Create empty table…**; Insert band **Table** / menu **Create table from selection…**.
- **`guide/relational/sql-queries-and-views.md`**: **Read-only SQL** tab, **Run / Refresh** (`Ctrl+Enter`), **Save definition…** / **Save as…**.
- **`guide/relational/relationships-and-integrity.md`**: **Inspect relationship violations…** and **File → Open for relationship repair…**.
- **`guide/interop/direct-sqlite-access.md`**: Band **Refresh Stored**, menu **Edit → Refresh stored data** (`F5` / `⌘R`).
- **`guide/interop/recovery-and-reliability.md`**: **File → New workbook**, **File → Recovery workbooks…**, **File → Inspect native/recovery file…**.
- **`guide/python/python-workspace.md`**: Fix Pick-from-sheet banner text vs. status bar text.

#### 1D. Keyboard Shortcuts manual rebuild (`docs/user/content/reference/keyboard-shortcuts.md`)

- Split the two-column platform layout into **three columns: macOS | Windows | Linux** so Qt standard key divergences (`Redo`, `Replace`, `Save As`) are unambiguous.
- Fix all §4.1 errors (Save vs Save a copy, Redo, Find/Replace, Function Helper `Esc` / `Tab` / `Shift+Tab` / `Enter`).
- Verify macOS **Clear contents** (`Qt::Key_Delete` vs. Mac Backspace key in `mainwindow.cpp:889`): either add a Backspace binding (separate desktop PR) or document `fn+Delete` accurately.
- Add all undocumented shipped shortcuts from `mainwindow.cpp`, `queryworkbench.cpp`, `pythonworkspace.cpp`, `commandpalette.cpp`:
  - **File:** New (`⌘N`/`Ctrl+N`), Open (`⌘O`/`Ctrl+O`), Close (`QKeySequence::Close`), Save a copy (`⇧⌘S` macOS / `Ctrl+Shift+S` Linux / none Windows).
  - **Edit:** Paste values only (`⇧⌘V`/`Ctrl+Shift+V`), Fill down (`Ctrl+D`), Fill right (`Ctrl+R`), Refresh stored data (`⌘R`/`F5`), Find next/previous (`F3`/`Shift+F3`, `Ctrl+G`), Replace (`Ctrl+H` Windows / `Ctrl+R` KDE / none macOS).
  - **Navigation:** Jump to data boundary (`Ctrl+Arrow`/`⌘+Arrow`), Extend to data boundary (`Ctrl+Shift+Arrow`/`⇧⌘+Arrow`), plus verified Qt defaults (`F2`, `Ctrl+Home`, `Ctrl+A`, `PgUp`/`PgDn`).
  - **Accessibility:** Read current cell… (`Ctrl+Shift+I`).
  - **Tools:** Function helper (`Ctrl+Shift+A`).
  - **Query workbench:** Run / Refresh (`Ctrl+Enter`).
  - **Python workspace:** Save module (`⌘S`/`Ctrl+S`); `Return` on traceback line jumps to source.
  - **Command Palette:** `↑`/`↓`/`PgUp`/`PgDn`, plus note that it searches tables, queries, and macros.

**Verification:**
- `PYTHONPATH=service python -m unittest tests.test_docs_build -v` passes with 0 broken links/anchors.
- Manual spot-check of every modified UI label against the cited lines in `desktop/*.cpp` / `desktop/*.h`.

---

### Phase 2 — Runnable CLI/SDK Examples & CI Execution Harness (§4.2, §8.5)

**Goal:** Fix every broken or non-self-contained CLI/SDK example and add an automated test that executes documented examples in temp directories on both Linux and Windows so examples never bit-rot again.

#### 2A. Canonical shared fixture & example fixes

- **Canonical "Customers & Orders" fixture (`guide/relational/structured-tables.md`)**:
  - Add one canonical setup block (CLI + SDK) creating `Customers(CustomerId, Name, Region)` and `Orders(OrderId, CustomerId, Amount, OrderDate)` with sample rows in a fresh workbook (`store.dhwb`).
  - Use distinct filenames per tab (`store-sdk.dhwb` vs `store-cli.dhwb`) or clearly mark tabs as independent alternatives so running both never collides.
  - Link back to this fixture (or repeat a compact setup prelude) from `relationships-and-integrity.md`, `sql-queries-and-views.md`, `cli-guide.md`, and `direct-sqlite-access.md`.
- **`guide/relational/structured-tables.md`**:
  - Document that `read_table` / `table-records read` return rows **keyed by column ID** (not column name), with a concrete schema-mapping snippet.
  - Add working `table-index` / `create_index` example showing column IDs obtained via `table-schema` and required `"direction":"asc"` (`{"table":"Orders","columns":[{"column":"<column-id>","direction":"asc"}]}`).
- **`guide/relational/relationships-and-integrity.md`**:
  - Fix `relationship create` CLI command (`… relationship create OrdersByCustomer` with JSON excluding `"name"`, or aligned with Phase 0 decision #2).
  - Step 1 (after external orphan edit): show that ordinary managed open fails with `DATA_REPAIR_REQUIRED`, and use `--repair <file> relationship inspect`.
  - Step 3: add full preview & apply commands (`printf '{"mode":"delete","record_ids":["5"]}' | … --repair store.dhwb relationship repair OrdersByCustomer [--apply]`), document `update` vs `delete` modes, show SDK `preview_orphan_repair` / `apply_orphan_repair`, and show desktop **File → Open for relationship repair…**.
- **`guide/relational/sql-queries-and-views.md`**:
  - Extend SDK tab after `run_saved_query` to show polling `book.query(job_id)` and reading result pages.
- **`guide/interop/cli-guide.md`**:
  - Fix `merge A1:C1 --center` recipe (either add `--confirm-discard` or merge an empty range).
  - Clarify on `format-preview` that the positional workbook argument is required by argparse but never opened or created.
  - Add explicit CLI exit-code table (`0` success, `1` rejection with JSON on stderr, `2` confirmation required, plus `query run` caveat per Phase 0 #7).
- **`guide/interop/import-and-export.md`**:
  - Prefix `import-spreadsheet` with `create` on a new workbook and include `--yes` for non-interactive scripts (explaining `CONFIRMATION_REQUIRED`, exit code `2`).
- **`guide/spreadsheets/sheets-and-structure.md`**:
  - Add `create=True` to `client.open(..., create=True)` (or note it requires an existing file).
- **`guide/python/python-sdk.md`**:
  - Option A: show inspecting `book.code()["activation_key"]` (and reviewing code) before restarting `LocalService(approved_code=[activation_key])`.
  - Option B: align with Phase 0 #1 (fix or document Windows owner-channel status).
- **`guide/python/event-rules-and-hooks.md`**:
  - Prefix `--handler` example with `python examples/python_automation.py create automation.dhwb`, explain extracting the key/fingerprint from its JSON output, and replace bash-only `<<<` with portable stdin piping (`printf … |` / PowerShell equivalent in Phase 4).
- **`quick-start/installation.md`**:
  - Fix "Selecting the Python Interpreter" to match `desktop/servicepaths.cpp:29-47`: development builds use CMake-configured Python; installed builds use bundled `runtime/` if present, else `python3` then `python` on `PATH`; `DATAHORIZON_PYTHON` overrides all.
- **Replace `/tmp/*.dhwb` with relative paths** (e.g., `demo.dhwb`, `store.dhwb`, `Supplies.dhwb`) across all examples so bash, Git Bash, PowerShell, and Python agree on the same working-directory file (§6.1).

#### 2B. Automated doc-example execution test (§8.5)

- Add `tests/test_docs_examples.py`:
  - Parse fenced code blocks from `docs/user/content/**` using lightweight HTML comment directives (e.g., `<!-- doc-test: group=structured-tables-cli prelude=none -->` or `skip=<reason>` for purely illustrative/desktop-only snippets) so every runnable CLI and Python SDK example is explicitly accounted for.
  - Execute each group sequentially inside an isolated `tempfile.TemporaryDirectory()` with `PYTHONPATH=service` and the current `sys.executable`.
  - Verify exit codes (`0`, or expected `2` where explicitly demonstrating confirmation) and JSON/stdout invariants.
- Wire `tests.test_docs_examples` into `.github/workflows/docs.yml` (on `ubuntu-latest` AND add a `windows-latest` job or matrix leg for `test_docs_build` + `test_docs_examples` so Windows regressions like the owner-channel timeout are caught immediately).

**Verification:**
- `PYTHONPATH=service python -m unittest tests.test_docs_examples -v` passes on both POSIX and Windows.
- `PYTHONPATH=service python -m unittest tests.test_docs_build -v` passes cleanly.

---

### Phase 3 — Behavioral, Limit & Compatibility Corrections (§4.3)

**Goal:** Eliminate every inaccurate behavioral guarantee, missing limit, and unflagged Excel incompatibility.

#### 3A. Undo & History (`editing-and-types.md`, `formatting-and-layout.md`, `sheets-and-structure.md`)

- Correct the Undo contract everywhere it appears:
  - **Every** structural operation clears Undo/Redo regardless of size (row/column insert/delete; sheet add/rename/reorder/duplicate/delete; defined-name save/delete; sheet table & AutoFilter changes; relational schema ops; module and binding save/delete).
  - History budget: **100 steps / 16 MiB**, cleared on external SQLite edit detection.
  - Scope: per-workbook and **shared across all clients attached to the same service**.
  - Clarify Python automation: data edits made by an approved atomic macro are undoable as one step, whereas saving or deleting a module or binding clears history.

#### 3B. Python Event Rules, Hooks & `ctx` (`event-rules-and-hooks.md`, `python-workspace.md`)

- **Required vs. optional bindings (`event-rules-and-hooks.md`):**
  - Any binding that raises fails and rolls back the whole operation (`BINDING_FAILED`).
  - `required` defaults to **`true`**. A required unapproved binding blocks edits in scope with `BINDING_NOT_APPROVED` (HTTP `403`).
  - An `optional` (`required: false`) binding is skipped (with a notice) only when unapproved or failing to load — once approved and executing, an uncaught exception still rolls back the edit.
- **Execution order & recursion:** Each round executes external `--handler` `on_change` → external `on_table_change` → workbook bindings in **stored binding order** (cell and table interleaved), up to **16 rounds** (`HOOK_RECURSION`).
- **Complete hook/event names:** Document `on_change(ctx, changes)`, `on_structure(ctx, event)`, `on_name_structure`, `on_table_change`, `on_table_structure`, `on_code_structure`, and workbook binding event kinds `cell_change` / `table_change`.
- **Change-item schema:** `{sheet: <sheet_id>, row, col, before, after, action}` where `before`/`after` are `{source, kind, style}` or `None`, explicitly calling out that `sheet` is a **sheet ID**, not a sheet name.
- **Runtime timeouts & limits:** 2 s per binding/hook (`BINDING_TIMEOUT`), 2 s per macro (`MACRO_TIMEOUT`), 2.5 s worker watchdog, 16 bindings/workbook, 1 MiB broker message cap, 128 KiB macro arguments, 8 MiB change images.
- **`ctx` methods (`python-workspace.md`):** List all 9 methods (`get`, `value`, `values`, `set(ref, source, kind="auto")` + `(sheet, row, col)` forms, `table_schema`, `table_get(table, row_id, columns=None)`, `table_set`, `table_insert`, `table_delete`). Call out prominently that a bare ref without `!` resolves **only as a defined name** (`ctx.value("B3")` fails with `REFERENCE_NOT_FOUND`), and expression names are rejected. Also add the missing step defining `PenQuantity` (`Supplies!B3`) and `Total` (`Supplies!D6`) before the Supplies macro code (§6.2).

#### 3C. Formulas, Session Overlay & Excel Differences (`formulas-and-calculation.md`, `compatibility-and-limits.md`)

- **Session overlay accuracy:** State that `#CYCLE!` and deterministic `#LIMIT!` **are stored** on disk; the session overlay handles non-storable results (time-budget timeouts, 8 MiB cache cap) plus Dynamic Arrays, `LET`/`LAMBDA`, `SUBTOTAL`/`AGGREGATE`, D-functions, `@`/`#` operators, and callable names.
- **"Differences from Excel" callout:** Add a prominent `> [!WARNING]` callout on `formulas-and-calculation.md` and link to it from `compatibility-and-limits.md` covering (unless resolved in Phase 0):
  - Unary minus and exponent precedence: `=-2^2` evaluates to `-4` (Excel: `4`); `2^3^2` is right-associative `512` (Excel: `64`).
  - Case-sensitive base comparison operators (`="a"="A"` is `FALSE`, whereas lookup/criteria functions casefold).
  - Strict blank and mixed-type comparisons returning `#VALUE!` (`=A1=""` on a blank cell, `="a"=1`, `=1=TRUE`, `="1"+1`), with safe idioms such as `ISBLANK(A1)` / `LEN(A1)=0` where applicable (verify exact idiom against live engine before writing!).
  - `ERROR.TYPE` returning `#N/A` for `#SPILL!`/`#CALC!` (if not fixed in Phase 0).

#### 3D. Interchange, Charts, SQL, Recovery, REST & Format Upgrades

- **`import-and-export.md` & `compatibility-and-limits.md`**:
  - CSV bounds: max **10,000 records AND max 10,000 cells total** (give the concrete `1,000 × 11` rejected example). Clarify time typing is ISO-only (`M-D-Y`/`D-M-Y` apply to dates only) and document `locale_date`, `locale_datetime`, and `timestamp_utc` column types.
  - Import formula mode defaults: **CLI defaults to `mixed`; REST defaults to `formulas`**.
- **`charts.md` & `compatibility-and-limits.md`**: Clarify `LIMIT_CHARTS = 64` is a **workbook-wide** cap, not per-import.
- **`recovery-and-reliability.md`**: Clarify Save a copy's **5-second total budget** (copy + validation; exceeding it fails with `TIMEOUT`) and **2 GiB `SNAPSHOT_BYTES` cap**; recommend closing the workbook and copying the `.dhwb` file with OS tools for large files.
- **`direct-sqlite-access.md`**: List the exact `direct-sql` authorizer blocklist (transactions, **savepoints**, `PRAGMA`, `ATTACH`, `DETACH` → `UNSUPPORTED_DIRECT_SQL`), note the `VACUUM` raw SQLite error (or fixed behavior per Phase 0 #9), and mention `"mode": "direct"` in JSON output.
- **`rest-api-guide.md`**: Fix `POST /v1/open` handle field name to **`id`** (also `workbook_id`), note `api_version` in the startup JSON line, and update OpenAPI label to `3.0.3`.
- **`compatibility-and-limits.md` & `core-concepts.md`**: Warn prominently that **any managed write to a v1–v8 workbook silently upgrades it to v9+**, preventing older builds from opening it, and that opening a newer/unknown format fails with `FORMAT_VERSION` (HTTP `409`).
- **`sql-queries-and-views.md`**: Document read-only SQL restrictions: function allowlist (`query_sql.py`), `:name` parameters only (max 64), SQL ≤ 64 KiB, BLOB results rejected (`QUERY_VALUE`), and prominently state that queries see **only registered structured tables**, never sheet cells or `dh_*` metadata tables.

**Verification:**
- Re-probe any newly added formula workaround idioms (`ISBLANK`, etc.) against the live CLI.
- `tests.test_docs_build` and `tests.test_docs_examples` pass.

---

### Phase 4 — Windows & PowerShell Parity (§6.1)

**Goal:** Make every CLI, SDK, and standalone-service workflow first-class on Windows (PowerShell 7 and Command Prompt/Git Bash caveats).

#### Deliverables

1. **Shared Windows setup guide (`quick-start/installation.md` & `guide/interop/cli-guide.md`):**
   - Document PowerShell environment variables (`$env:PYTHONPATH = "service"`, `$env:DATAHORIZON_TOKEN = "..."`, `$env:DATAHORIZON_PYTHON = "..."`).
   - Recommend `py -3` or `python` on Windows and explicitly warn about the Microsoft Store `python3` alias stub.
   - Explain quoting differences: PowerShell 5.1 mangles single-quoted JSON arguments (`--style-json '{"bold":true}'`); recommend **PowerShell 7 (`pwsh`)** or piping JSON via stdin.
   - Add Windows desktop attach command: `.\build\Release\DataHorizon.exe --connect http://127.0.0.1:<PORT> demo.dhwb`.
   - Note that `sqlite3` is not preinstalled on Windows and show a one-line Python stdlib `sqlite3` alternative for `direct-sqlite-access.md`.
2. **Dual-shell tabs (`:::tabs[sync=shell]`):**
   - Convert key CLI/service blocks in `installation.md`, `cli-guide.md`, `rest-api-guide.md`, `direct-sqlite-access.md`, `import-and-export.md`, `structured-tables.md`, `relationships-and-integrity.md`, `sql-queries-and-views.md`, `event-rules-and-hooks.md`, and `first-workbook.md` to synced `macOS / Linux (bash/zsh)` and `Windows (PowerShell 7)` tabs using relative paths (no `/tmp`).
3. **Syntax highlighter polish (`tools/build_docs.py`):**
   - Extend `highlight_code()` for `powershell` (`$env:...`, `py`, `ConvertTo-Json`, `Invoke-RestMethod`, cmdlet tokens) so PowerShell blocks render cleanly.

**Verification:**
- Run the PowerShell tab snippets on Windows in `tests/test_docs_examples.py` (when `pwsh` is available on Windows CI).
- Verify `:::tabs[sync=shell]` synchronizes across blocks on the same page in a local browser check.

---

### Phase 5 — New Pages & Content Gap Closure (§6.2, §6.3, §6.4, §6.5)

**Goal:** Add the missing task and reference pages users need for real work and surface undocumented desktop/CLI/SDK capabilities.

#### 5A. New pages to add to `docs/user/site.json` and `docs/user/content/`

1. **`guide/interop/files-saving-and-sharing.md` — Opening, Saving & Sharing Workbooks (§6.4)**
   - Opening modes: **New workbook**, **Open**, **Open read-only…**, **Open for relationship repair…**.
   - Auto-commit save model: titled vs. untitled workbooks, what `Ctrl+S` / `⌘S` does vs. **Save a copy…** (window switch), and per-OS untitled recovery file locations.
   - Format versions: silent v1–v8 → v9+ upgrade on write, transactional v9→v13 upgrades, "Undo never downgrades", `FORMAT_VERSION` (409) in older builds.
   - Sharing & backups: Python code approvals never travel with `.dhwb` files; direct-SQLite edits by collaborators; safe offline backups (close first, OS copy) vs. Save a copy's 5 s / 2 GiB limits.
   - Concurrency & handles: multi-process behavior (no exclusive file lock, 1 s SQLite busy timeout, `data_version` change detection), shared Undo across clients on one service, `OPEN_MODE_CONFLICT` (read-only vs. writable), service caps (128 handles, 8 open workbooks).
2. **`reference/python-api.md` — Python API: `ctx`, Macros & Handlers (§6.2)**
   - Complete reference for all 9 `ctx` methods (signatures, parameter forms, return shapes, `kind` values, reference resolution rules, sheet-name quoting).
   - Change-item schema (`cell_change`, `table_change`) and structural event payloads (`on_structure`, `on_table_structure`, `on_code_structure`, `on_name_structure`).
   - Execution order, 16-round recursion cap, timeout & size-limit table.
   - Macro declaration schema (types, nullability, defaults, return type) and `print()` log capture bounds.
   - Required vs. optional bindings exact matrix.
   - External `--handler` file contract (allowed functions, opt-in for table events, loading across desktop, service, CLI, SDK).
   - Worker Python environment: `-I` isolated mode, `sys.path` effects, and configuring `DATAHORIZON_PYTHON` for third-party libraries.
3. **`reference/error-codes.md` — Error Codes Reference (§6.3)**
   - Document the universal error envelope `{code, message, outcome: "rejected" | "rolled_back" | "unknown", ...}`.
   - Authoritative catalog (generated or verified against `service/datahorizon/**` in Phase 6) covering `STALE_STATE`, `FORMAT_VERSION`, `DATA_REPAIR_REQUIRED`, `REPAIR_SCOPE`, `OPEN_MODE_CONFLICT`, `BINDING_FAILED`, `BINDING_NOT_APPROVED`, `HOOK_RECURSION`, `BINDING_TIMEOUT`, `MACRO_TIMEOUT`, `MERGE_DISCARD_REQUIRED`, `CONFIRMATION_REQUIRED`, `LARGE_STRUCTURE_CONFIRMATION_REQUIRED`, `UNSUPPORTED_DIRECT_SQL`, `QUERY_VALUE`, `TIMEOUT`, `INVALID_SCHEMA`, `REFERENCE_NOT_FOUND`, `NOT_FOUND`, `STORAGE_ERROR`, `CANCELLED`, etc., with HTTP status, outcome, cause, and recovery action.
4. **`guide/interop/troubleshooting.md` — Troubleshooting (§6.3)**
   - Service won't start / wrong Python picked up / Windows Store `python3` alias stub.
   - "Workbook file does not exist" (including `/tmp` Git Bash vs. Windows path pitfall).
   - `STALE_STATE` concurrent writes, `DATA_REPAIR_REQUIRED` after external SQLite edits, `FORMAT_VERSION` on newer files.
   - Macro timeouts (`MACRO_TIMEOUT`) and owner-channel diagnostics.
   - Save a copy `TIMEOUT` / >2 GiB workbooks.
   - Per-OS locations for logs, recovery files, `job-*.json` sidecars, and how to reset `DataHorizon Settings`.
5. **`guide/spreadsheets/accessibility.md` — Keyboard & Screen-Reader Accessibility (§6.5)** *(short focused page)*
   - **Read current cell…** (`Ctrl+Shift+I`), accessible cell-state announcements, keyboard-only chart authoring, Command Palette navigation, and current VoiceOver / NVDA / Orca qualification status.

#### 5B. Closing remaining §6.5 gaps in existing pages

- **`quick-start/installation.md`**:
  - State OS minimums (macOS 15 from `CMakeLists.txt:2-3`; document Windows 10/11 x64 and Linux glibc/Qt 6.8 baseline explicitly).
  - Document the macOS development DMG / bundled Python runtime (`tools/macos_installer.py`, `tools/stage_runtime.py`, `DATAHORIZON_RUNTIME_ROOT`) and the installed `datahorizon-cli` launcher (`desktop/cli_main.cpp`), correcting the blanket "Python remains a separate host dependency" line for runtime-staged bundles.
  - Add an **Uninstall & Cleanup** subsection listing settings, recovery workbooks, and `job-*.json` sidecar locations per OS.
- **Undocumented desktop features** — add concise coverage to their natural guides:
  - `recovery-and-reliability.md` / `files-saving-and-sharing.md`: **Open read-only…**, **Open for relationship repair…**, **Reconcile unknown operation**.
  - `python-workspace.md`: **Pick reference from another sheet…**.
  - `editing-and-types.md`: **Enter localized value…**.
  - `lists-sort-and-filter.md`: **Export list result values** / **Copy list result values**.
  - `sheets-and-structure.md`: **Move sheet left** (verify in code if Move sheet right is omitted intentionally; document accurately).
  - `formulas-and-calculation.md`: **Help → Formula functions…**, **Help → Preview capabilities**, Formulas-tab calculation badge.
  - `formatting-and-layout.md`: Format menu quick items (General, Text, Percentage, Align top/middle/bottom, All/Clear borders).
  - `structured-tables.md`: Relational workbench **Sort and filter…**, **Choose displayed columns…**, **Indexes…**, **Export complete table/filter…**, record Copy/Paste values, record-level Undo.
  - `sql-queries-and-views.md`: **Displayed columns…**, **Delete saved definition…**, double-clicking schema tree to insert identifiers.
  - `tour-of-the-interface.md`: Workbook dock header buttons and expandable child nodes (columns, macros, rules).
- **20 unmentioned CLI subcommands** — add concise CLI examples or cross-links in the owning guide pages:
  - `python-workspace.md` / `event-rules-and-hooks.md`: `code`, `bindings`, `names`.
  - `lists-sort-and-filter.md`: `sheet-tables`, `sheet-table-delete`, `auto-filter-clear`.
  - `sheets-and-structure.md` / `formatting-and-layout.md`: `unmerge`, `sheet-hide`, `sheet-unhide`, `sheet-freeze`, `sheet-dimensions`.
  - `structured-tables.md`: `table-export`, `table-drop`, `table-schema`, `table-browse`, `table-from-range`.
  - `recovery-and-reliability.md` / `formulas-and-calculation.md`: `operation-status`, `cancel-operation`, `calculate`, `job`.
- **`guide/python/python-sdk.md`**: Add all missing high-value methods (`preview_orphan_repair`, `apply_orphan_repair`, `drop_relationship`, `drop_index`, `rename_query`, `delete_query`, `query`, `export_table`, `operation_status`, `refresh`, `close`, `preview_record_edits`, `apply_record_preview`, `Client.capabilities`, `Client.functions`, `Client.inspect_native`, `Client.convert_value`, `Client.prepare_csv`) and link to the generated SDK reference (Phase 6).
- **`reference/compatibility-and-limits.md`**:
  - Document `GET /v1/capabilities` as the authoritative machine-readable limit source and add missing budget rows (`max_operation_cells`, `max_viewport_cells`, query result rows/values/spool, `max_bindings`, `max_upload_bytes`, `max_import_cells`, open handles/workbooks).
  - Add an explicit **Not Supported** subsection including **printing and page setup**, comments/notes, hyperlinks, data validation, and conditional formatting.
- **`reference/glossary.md`**: Add Activation key vs. fingerprint, Binding (required/optional), Handle, Owner channel vs. `--approve-code`, Projection, Repair mode, Session overlay, Staged job, and Storage badge states.

**Verification:**
- `build_docs.py` builds all new pages, includes them in sidebar/top-nav/search index, and validates 0 broken links/anchors.

---

### Phase 6 — Generator Hardening, Reference Enrichment & Drift Prevention (§8.1–§8.4, §8.6–§8.8, §6.5)

**Goal:** Eliminate hard-coded counts, thin generated references, and silent UI/CLI/limit drift by generating authoritative artifacts directly from code and guarding them in CI.

#### 6A. Dynamic build-time tokens (§8.1)

- Add a token expander in `tools/build_docs.py` applied across Markdown content, `site.json` titles/summaries, `templates/page.html`, and generated page intros:
  - `{{count:functions}}` (from `len(function_catalog()["functions"])`)
  - `{{count:unmatched_functions}}` (from `sum(len(fns) for _, fns, _ in UNMATCHED_EXCEL_GROUPS)`)
  - `{{count:excel_catalog}}` (`functions + unmatched_functions`)
  - `{{pct:excel_parity}}` (`100 * functions / excel_catalog` formatted to 1 decimal)
  - `{{count:full_parity_categories}}` / `{{count:excel_categories}}` (computed from the category mapping in 6B)
  - `{{count:cli_commands}}` (from `extract_cli_spec()`)
  - `{{count:api_endpoints}}` (from `openapi()`)
  - `{{format_version}}`, `{{new_file_format_version}}`, `{{calculation_version}}` (from `CAPABILITIES` / `calculation_results.CALCULATION_VERSION`)
- Replace all ~20 hard-coded occurrences in `docs/user/site.json`, `templates/page.html`, `index.md`, `glossary.md`, `first-workbook.md`, `formulas-and-calculation.md`, `import-and-export.md`, `compatibility-and-limits.md`, and `tools/build_docs.py`.
- Replace `tools/build_docs.py`'s hand-copied `VOLATILE_FUNCTIONS` with a live import from `datahorizon.formulas.registry.VOLATILE_FUNCTIONS`.
- Add a test in `tests/test_docs_build.py` verifying zero unresolved `{{...}}` tokens remain in generated HTML and that no raw stale literals remain where tokens are required.

#### 6B. Reconcile Function Catalog categories (§8.2)

- Audit the 19 distinct `category` strings in `service/datahorizon/formulas/**` (e.g., `Numeric`, `Math`, `Math and trigonometry`, `Aggregate`, `Conditional`, `Inspection`, `Lookup and reference`, `Information`, etc.).
- **Recommended path:** Define an explicit, tested mapping in `tools/build_docs.py` (or normalize directly in `service/datahorizon/formulas/**` if safe for desktop Function Helper — verify `desktop/functionhelper.cpp` first) onto Microsoft Excel's 15 canonical categories so filter chips and prose ("15 Excel categories") agree 100%, and compute `{{count:full_parity_categories}}` dynamically.
- Add a unit test failing if any registered function has an unmapped category.

#### 6C. CLI Reference completeness (§8.3)

- In `service/datahorizon/cli.py`:
  - Add concise `help=` strings to all ~113 arguments currently missing `help=` and to all subcommands missing descriptions (`create`, `info`, `read`, `set`, `outcome`, etc.).
- Add a companion `CLI_EXAMPLES` table (in `tools/build_docs.py` or a small data module beside `cli.py`) so `generate_cli_page()` renders a real copy-pasteable example per subcommand (with bash/PowerShell note).
- Add a test in `tests/test_docs_build.py` that fails if any CLI subcommand or argument has an empty description.

#### 6D. Enrich REST API Reference & SDK Reference (§6.5)

- **REST Reference (`tools/build_docs.py:generate_openapi_page`):**
  - Resolve `$ref` pointers into `spec["components"]["schemas"]` to render collapsible/structured **Request Body** (fields, types, required flags, enums, examples), **Parameters**, and **Responses / Error Codes** for every endpoint.
  - Render a dedicated, filterable **Operations Action Catalog** section for `POST /v1/workbooks/{workbook}/operations` straight from `components.schemas.OperationRequest.discriminator.mapping`, listing every action's required/optional payload fields, description, and JSON example.
- **SDK Reference (new generated page `reference/python-sdk-reference.md` or embedded section):**
  - Introspect `LocalService`, `Client`, and `WorkbookClient` public methods, signatures (`inspect.signature`), and docstrings from `service/datahorizon/client.py` so the SDK reference stays complete automatically.

#### 6E. Generate Limits & Error-Code Tables from Code (§8.4, §6.3)

- Render the core budget table in `compatibility-and-limits.md` (via a build-time placeholder like `{{table:capabilities_limits}}`) from `service.CAPABILITIES` plus imported constants (`MAX_CELLS`, `LIMIT_CHARTS`, `SNAPSHOT_BYTES`, `CSV` limits, `MAX_BINDINGS`, etc.).
- Verify `reference/error-codes.md` against an AST scan of `EngineError("...")` / `require(..., "...")` calls in `service/datahorizon/**` via a test in `tests/test_docs_build.py` (warning or failing if a new public error code is added without documentation).

#### 6F. Qt Action/Shortcut Metadata Export & UI-Label Drift Check (§8.6)

- Extend `tools/capture_doc_screenshots.cpp` (with a flag such as `--dump-actions <path.json>`) or add a tiny Qt test target (`dump_ui_metadata`) that instantiates `MainWindow`, `QueryWorkbench`, and `PythonWorkspace` offscreen and writes a deterministic JSON inventory of:
  - Every `QAction` (menu path, stripped text, `shortcut().toString(QKeySequence::NativeText)` per platform/standard key),
  - Command Band button labels and dock/dialog titles.
- Store committed per-platform snapshots (or a canonical schema verified in CI when Qt builds run) under `docs/user/data/ui-actions.json`.
- Render `reference/keyboard-shortcuts.md` from that JSON (or verify every documented shortcut against it) and add a lint test in `tests/test_docs_build.py` checking that bold menu/button paths in guides match real exported labels (with a small explicit allowlist for non-action UI terms).

#### 6G. Footer Build Stamp & Contributor Contract (§8.7, §8.8)

- In `tools/build_docs.py:render_footer()`: display the short git commit SHA (`git rev-parse --short HEAD`, with graceful fallback when `.git` is absent) and UTC build date next to `Local Development Preview`.
- In `docs/user/README.md`:
  - Add a prominent **Keeping Docs in Sync** contributor rule ("When you rename a menu item, button, CLI flag, or limit, update `docs/user/` in the same PR and run `tests.test_docs_build` + `tests.test_docs_examples`").
  - Publish the canonical terminology table from Phase 1A / Phase 7.

**Verification:**
- `PYTHONPATH=service python -m unittest tests.test_docs_build tests.test_docs_examples -v` passes with all new strict assertions enabled.
- `python tools/build_docs.py --out build/docs` prints 0 validation errors.

---

### Phase 7 — Clarity, Tone, Deduplication & Visual Polish (§7.1–§7.10)

**Goal:** Once every factual statement and reference page is accurate and guarded by tests, run a focused editorial and visual pass across all hand-written pages.

#### Deliverables

1. **Move engine internals out of task guides (§7.1):**
   - Strip `dh_calc_*`, "64-row sum-mode SHA-256 input digests", `sheets_digest`, interval-tree index, `CALCULATION_VERSION = 10`, "three-tier preemptive background worker", "v2 durable sidecar journals", `O(log K)`, RLE `sheet_styles`, "bounded formula-aware move contract", and internal REST action names (`rows_insert`, etc.) from task instructions.
   - Consolidate technical architecture summaries into one clearly labelled **"How calculation storage works"** / **"Technical details"** section on `compatibility-and-limits.md` (and link to Doxygen `/dev/` where appropriate).
2. **Strip format-version tags from headings (§7.2):**
   - Remove `(v10)`, `(v11)`, `(v12)`, `(v13)`, and `(`64 × 26`)` from feature headings across `formatting-and-layout.md`, `formulas-and-calculation.md`, `lists-sort-and-filter.md`, `sheets-and-structure.md`, etc. Keep format-version details exclusively in `compatibility-and-limits.md` and `files-saving-and-sharing.md`.
3. **Tone & precision pass (§7.3):**
   - Audit and remove filler superlatives ("cleanly", "seamlessly", "instantly", "crisp", "perfect") and exclamation marks inside tips.
   - Replace sweeping "never"/"always" claims with precise, testable statements (especially around Undo, bindings, and durability).
4. **Deduplicate repeated blocks (§7.4):**
   - Keep the full Managed vs. Direct SQLite comparison table and non-replay explanation in `quick-start/core-concepts.md`; replace duplicates on `direct-sqlite-access.md`, `event-rules-and-hooks.md`, `relationships-and-integrity.md`, and `glossary.md` with one concise sentence + anchor link.
   - Keep the Supplies bonus script walkthrough in `python-workspace.md` and replace the duplicate block in `first-workbook.md` with a short link.
5. **Quick Start flow & pager verification (§7.5):**
   - Add a "What you'll need" callout at the top of `first-workbook.md` linking to `installation.md`.
   - Add expected output/state checkpoints (and refreshed step screenshots where helpful) per step.
   - Verify the existing `build_docs.py` prev/next `<nav class="page-pager">` renders cleanly across all four Quick Start pages and doesn't need template changes.
6. **Annotated Tour screenshot (§7.6):**
   - Produce a dedicated annotated interface screenshot (e.g., `docs/user/assets/img/tour-annotated.png` or an inline SVG overlay over the clean screenshot) with numbered callouts matching §1–§6 of `tour-of-the-interface.md` so it no longer reuses `workspace-supplies.png` verbatim.
7. **Outcome-led Home & CLI intros (§7.7, §7.8):**
   - Rewrite `index.md` feature cards to lead with user outcomes ("Format numbers, dates, and layouts for reports", "Import large Excel and ODS files without losing formulas") rather than milestone labels ("wider cell styles", "sheet geometry").
   - Replace `cli-guide.md`'s "48 subcommands" lead with a task-oriented introduction plus a concise **"CLI cheat sheet by task"** table.
8. **Terminology & self-contained examples sweep (§7.9, §7.10):**
   - Enforce the canonical terminology table from `docs/user/README.md` across all 25+ Markdown files (Workbook Names / Defined Names, Saved query definition, Chart panel, Workbook dock, Structured table vs. Excel sheet table).
   - Ensure every multi-step code block either starts from `create` or states *"Continues from …"* with a link to the prerequisite snippet.

**Verification:**
- Grep check confirming banned filler words ("seamlessly", "instantly", "crisp", "perfect", excess "cleanly") and `(v12)`/`(v13)` feature headings are eliminated outside `compatibility-and-limits.md`.
- Full site build + `tests.test_docs_build` + `tests.test_docs_examples` + manual visual review in light and dark modes (desktop & mobile viewports).

---

## 4. Complete Traceability Matrix

| Review Section | Covered In |
| --- | --- |
| §3 Product bugs (1–12) | Phase 0 (triage & decisions); doc mitigations in Phases 1, 2, 3, 5 |
| §4.1 Desktop UI accuracy (Quick Start, Spreadsheets, Relational, Interop, Recovery) | Phase 1 (1A–1C) |
| §4.2 CLI / SDK examples (16 items) | Phase 2 (2A) |
| §4.3 Behaviour & limits (19 items) | Phase 3 (3A–3D) |
| §5 Keyboard shortcuts rebuild | Phase 1 (1D manual rebuild), Phase 6 (6F automated generation/lint) |
| §6.1 Windows & PowerShell instructions | Phase 2 (relative paths), Phase 4 (tabs & Windows CLI/service setup) |
| §6.2 Python API reference + `PenQuantity`/`Total` step | Phase 3 (3B `python-workspace.md` step), Phase 5 (5A `reference/python-api.md`) |
| §6.3 Error codes reference + Troubleshooting page | Phase 5 (5A), Phase 6 (6E code-scan guard) |
| §6.4 Opening, saving & sharing page | Phase 5 (5A `guide/interop/files-saving-and-sharing.md`) |
| §6.5 Other gaps (Install/DMG, desktop features, 20 CLI cmds, SDK methods, REST schemas, `/v1/capabilities`, Printing/Not-supported, Glossary, Accessibility) | Phase 5 (5A–5B), Phase 6 (6D–6E) |
| §7.1–§7.10 Clarity, internals, headings, tone, deduplication, Quick Start, annotated Tour, Home/CLI intros, terminology, sequential examples | Phase 7 (items 1–8) |
| §8.1–§8.8 Tokens, function categories, CLI help, generated limits, CI example runner, Qt action dump, footer stamp, contributor note | Phase 2 (2B = §8.5), Phase 6 (6A–6G = §8.1–§8.4, §8.6–§8.8) |

---

## 5. Execution & Verification Ledger

Update this table as each phase lands.

| Phase | Status | PR / Commit | Verification Command(s) & Result |
| --- | --- | --- | --- |
| Phase 0 — §3 Product bug triage | Decisions recorded; GitHub issues not yet filed (owner's call) | uncommitted working tree | Decision log above |
| Phase 1 — Desktop UI accuracy & shortcuts | Implemented | uncommitted | `tests.test_docs_build` OK; UI-label lint 0 offenders across 135 menu paths |
| Phase 2 — CLI/SDK examples & CI runner | Implemented | uncommitted | `tests.test_docs_examples` on Windows 11: 37 groups (29 posix + 8 pwsh) pass; 2 owner-channel blocks `skip-os=windows`. Linux leg runs in CI only |
| Phase 3 — Behaviour, limits & Excel caveats | Implemented | uncommitted | Excel workaround idioms probed live (see formulas page) |
| Phase 4 — Windows / PowerShell parity | Implemented (installation, first workbook, CLI, REST, direct SQLite, import/export) | uncommitted | pwsh 7.6 groups pass locally |
| Phase 5 — New pages & gap closure | Implemented: files-saving-and-sharing, troubleshooting, accessibility, python-api, error-codes (64 codes), generated python-sdk-reference | uncommitted | 34 pages, 0 broken links/anchors |
| Phase 6 — Generator hardening & drift guards | Implemented (6F as static source lint per Amendment 4; Qt `--dump-actions` deferred) | uncommitted | 27 build tests OK |
| Phase 7 — Clarity, tone & visual polish | Implemented (annotated tour via CSS callouts) | uncommitted | Filler-word and version-tag sweeps clean. Screenshots not regenerated (needs Qt build) |

**Product issues found during implementation (not fixed; add to Phase 0):**

- **Query rejections on Windows.** A query rejected mid-run (e.g. a BLOB result) comes back as
  `QUERY_STORAGE_FAILED` (WinError 32, locked `snapshot.sqlite`) instead of `QUERY_VALUE`.
- **Single `&` in band labels.** `tr("Review & Approve")` and `tr("Tables & SQL")` use a single
  `&`, which Qt treats as an accelerator, so the screenshot renders "Tables _SQL".
- **AutoFilter header chevrons.** They are painted, but no click handler was found; filtering is
  done through list views.
- **Stale Help dialog text.** The **Help → Preview capabilities** dialog text is stale.
- **CLI service startup timeout.** The 10-second startup occasionally fails under heavy machine
  load ("Local service failed to start").
