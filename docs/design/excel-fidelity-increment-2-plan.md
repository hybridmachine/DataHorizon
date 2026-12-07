# Excel Fidelity Increment 2 — Sheet Geometry: Design & Implementation Plan

**Status:** Complete (December 7, 2026; merged through PRs `#163`, `#164`, `#165`, `#166`, and PR 2E)
**Parent spec:** [excel-fidelity-plan.md](excel-fidelity-plan.md) (§4, §5, §7), [excel-spec-coverage.md](excel-spec-coverage.md), [excel-function-parity-gaps.md](excel-function-parity-gaps.md) (§3 B2)
**Precondition:** Branch from `main` at or after `5a36562` (Calculation Stage 5, PR `#162`).

---

## 1. Goal & Scope

Give DataHorizon complete native support, desktop display/authoring, REST/CLI/SDK parity, and lossless XLSX/ODS round-tripping for **sheet geometry**:

1. **Merged cells** — non-overlapping merged ranges per sheet, anchor-holds-value semantics, explicit discard confirmation when merging populated non-anchor cells, merge-aware editing/paste/fill/cut/sort/structural transforms, Qt `QTableView::setSpan` rendering across scrolling and frozen panes, and XLSX/ODS round-trip.
2. **Row heights, column widths & sheet defaults** — extended native `presentation` metadata with sheet-level default row height and column width, run-length range storage, raised per-axis bounds, invertible XLSX/ODS unit conversions, and structural-edit shifting.
3. **Hidden rows/columns & `SUBTOTAL`/`AGGREGATE` wiring** — run-length native hidden rows/columns, XLSX/ODS round-trip (importing outline collapse as hidden state while keeping `outline` reported), and wiring `Calculator.is_row_hidden` into `SUBTOTAL` (101–111) and `AGGREGATE` (options 1, 3, 5, 7) with v9 cache coherence.
4. **Frozen panes** — XLSX/ODS round-trip onto native `presentation`, raising native limits where `FrozenPanes` supports them and clamping+reporting beyond.
5. **Sheet visibility & tab colors** — native `visibility` (`visible` / `hidden`) and `tab_color` (`#RRGGBB` or `null`), reusable OOXML theme/indexed/tint RGB resolver, last-visible-sheet invariant, XLSX/ODS round-trip (mapping `veryHidden` → `hidden` with conversion report), and desktop tab strip color/hide/unhide UX.
6. **Native-first desktop presentation** — auto-loading native `presentation` on sheet open and committing interactive resize/hide/freeze edits to native metadata on writable workbooks (local `QSettings` fallback for read-only and `< v3` files).

### Explicit Non-Goals (unchanged from `excel-fidelity-plan.md`)

- Native outline grouping hierarchy (`outlineLevel` / `table:table-row-group`): collapsed rows/cols import as hidden state, and `sheet.feature` `outline` remains `omitted`.
- Split panes (`state="split"`), zoom, gridlines, RTL, custom views, page setup/breaks (remain reported non-goals).
- Row/column default *cell styles* (`row_column_styles`) — deferred to Increment 3.
- AutoFilter hidden-row exclusion in `SUBTOTAL` (1–11) — deferred to Increment 8a (Increment 2 wires manually hidden rows; `include_manual_hidden=False` stays `False` until AutoFilter lands).
- Raising `MAX_CELLS = 10_000` for ordinary edits or introducing third-party runtime dependencies in `service/`.

---

## 2. Approved Design Rulings

| # | Area | Approved Ruling |
|---|---|---|
| **R1** | Desktop presentation sync | **Native-first:** opening a sheet auto-applies native `dh_objects(presentation, view)` when present; interactive resize (on release), hide/unhide, and freeze commit to native `presentation` on writable workbooks. Read-only and `< v3` workbooks fall back cleanly to local `QSettings`. Explicit *Load/Save portable view* remains compatible. |
| **R2** | `SUBTOTAL`/`AGGREGATE` hidden rows | **Wire in Increment 2:** attach `is_row_hidden(sheet, row, *, include_manual_hidden)` to `Calculator` backed by native `presentation` hidden rows. Keep `SUBTOTAL` and `AGGREGATE` session-local on v9 (never persisted to `dh_calc_results`), bump `CALCULATION_VERSION` `8 → 9`, and invalidate session overlay / bump calculation generation when hidden rows change. |
| **R3** | Partial deletion of a merged range | **`rows_delete` / `columns_delete`:** deleting the entire merged range drops the merge; deleting interior or trailing rows/columns (anchor survives) shrinks the range (and drops it if shrunk to 1×1); deleting the **anchor** row/column while leaving covered cells behind is **rejected with `MERGE_SPLIT`**. |
| **R4** | Native format version & DDL | **Format v10, zero DDL change.** Reuse `dh_objects(namespace, id, sheet_id, payload)` (keeping `sheets`, `cells`, `dh_meta`, `operations`, `dh_relational`, and `dh_calc_*` DDL identical to v9). Auto-upgrade `v1–v9 → v10` transactionally on first use of a v10 feature; never downgrade on Undo. |
| **R5** | `dh_objects` row bound | Raise workbook-wide `dh_objects` row limit from `256` to **`2_048`** at `format_version >= 10`, keeping the `16 MiB` total payload budget and 5 s opening validation budget. |
| **R6** | Reusable OOXML color resolver | Create `service/datahorizon/xlsx_colors.py` in Increment 2 to resolve `rgb`, standard 64-entry `indexed` palette (plus `<indexedColors>` override), and `theme`+`tint` from `xl/theme/theme1.xml` using ECMA-376 HSL tint math. Increment 3 reuses this module for cell styles. |
| **R7** | Frozen pane bounds | Raise native `frozen_rows` from `16 → 64` and `frozen_columns` from `8 → 26` with viewport-safe clamping in `FrozenPanes`. Imported panes exceeding `64 / 26` clamp and emit `sheet.geometry` `frozen_panes_clamped` (`approximated`). |
| **R8** | Last-visible-sheet invariant | A workbook must always have **at least one visible sheet**. Both hiding and deleting the last visible sheet reject with `LAST_VISIBLE_SHEET`. On import, if a file marks every worksheet hidden, sheet 1 is promoted to visible and reported (`converted`, `all_sheets_hidden`). |

---

## 3. Native Format v10 Specification

All new persistent state lives in `dh_objects` (`PRIMARY KEY(namespace, sheet_id, id)` with `ON DELETE CASCADE` from `sheets(id)`). No triggers, virtual tables, or SQLite callbacks are added.

### 3.1 `namespace = 'merges'`, `id = 'ranges'` (v10)

- **Payload:** `{"ranges": [[r1, c1, r2, c2], ...]}`
  - **1-based inclusive** integer coordinates (`1 <= r1 <= r2 <= 1048576`, `1 <= c1 <= c2 <= 16384`).
  - Each range spans **at least 2 cells** (`r2 > r1 or c2 > c1`).
  - Strictly **sorted** by `(r1, c1, r2, c2)` and **pairwise disjoint** (validated in $O(M \log M)$ sweep-line on open/refresh/write).
  - **Bounds:** up to **`10_000` merges per sheet**, **`65_536` merges per workbook**, and **`512 KiB`** per `merges` object payload. When a sheet has 0 merges, the row is deleted from `dh_objects`.
- **Direct SQLite invariant:** If an external SQLite writer inserts values into covered cells `(r, c)` inside a merged range, DataHorizon does **not** repair or delete them on open/refresh; viewport display shows the anchor cell `(r1, c1)`, and direct-edited covered cells remain inert until unmerged or cleared by a managed operation.

### 3.2 `namespace = 'sheet_properties'`, `id = 'sheet'` (v10)

- **Payload:** `{"visibility": "visible" | "hidden", "tab_color": "#RRGGBB" | null}`
  - `tab_color` is either `null` or uppercase 6-hex RGB (`^#[0-9A-F]{6}$`).
  - When `visibility == "visible"` and `tab_color is None`, the row is omitted/deleted from `dh_objects`.
  - Surfaced on `Workbook.info()` / `GET /v1/workbooks/{id}` as:
    `sheets: [{"id": ..., "name": ..., "hidden": bool, "tab_color": "#RRGGBB" | null}]`.

### 3.3 `namespace = 'presentation'`, `id = 'view'` (v3 base, extended in v10)

Preserves 100% compatibility with existing v3–v9 payloads (**0-based** section indices throughout `presentation`) and adds optional v10 fields:

| Key | Type & Bounds | Version Gate |
|---|---|---|
| `default_row_height` | `int` in `18..1000` (px; UI default `26`) | v10 |
| `default_column_width` | `int` in `30..2000` (px; UI default `110`) | v10 |
| `row_ranges` | `[[r1, r2, px], ...]` — sorted, non-overlapping 0-based inclusive intervals, `px` in `18..1000`, ≤ `16_384` intervals | v10 |
| `column_ranges` | `[[c1, c2, px], ...]` — sorted, non-overlapping 0-based inclusive intervals, `px` in `30..2000`, ≤ `16_384` intervals | v10 |
| `hidden_row_ranges` | `[[r1, r2], ...]` — sorted, non-overlapping 0-based inclusive intervals, ≤ `16_384` intervals | v10 |
| `hidden_column_ranges` | `[[c1, c2], ...]` — sorted, non-overlapping 0-based inclusive intervals, ≤ `16_384` intervals | v10 |
| `frozen_rows` / `frozen_columns` | Raised to `0..64` / `0..26` at v10 (`0..16` / `0..8` on `< v10`) | v10 if `> 16` or `> 8` |
| `rows`, `columns`, `hidden_rows`, `hidden_columns`, `freeze_*`, `named_views` | Existing v3 fields retained | v3+ |

Overlapping indices between legacy keys (`rows`/`columns`/`hidden_rows`/`hidden_columns`) and RLE keys (`*_ranges`) are rejected with `INVALID_METADATA`.

---

## 4. Behavioral Contracts Across Engine Operations

### 4.1 Merged-Cell Semantics Matrix

| Operation | Behavior | Error / Confirmation |
|---|---|---|
| **`merge_cells(sheet, r1, c1, r2, c2, confirm_discard=False, center=False)`** | Must span ≥ 2 cells. Rejects overlap with an existing merge (`MERGE_OVERLAP`). Inspects non-anchor cells `(r, c) != (r1, c1)` for non-blank content. If any exist and `confirm_discard=False`, rejects with `MERGE_DISCARD_REQUIRED` (status `409`) returning `discard_count` and up to 100 sample `{row, col, cell, preview}` entries. With `confirm_discard=True`, clears all covered cells atomically, optionally applies center horizontal alignment to anchor when `center=True`, records merge, updates Undo/Redo (single step), runs `on_change` hooks for cleared cells, and invalidates calculation dependents. | `MERGE_OVERLAP`, `MERGE_DISCARD_REQUIRED`, `LIMIT` |
| **`unmerge_cells(sheet, r1, c1, r2, c2)`** | Removes every merged range intersecting `[r1..r2, c1..c2]`. Anchor value/style stays intact. Single undoable step. | No-op (`removed_ranges: []`) if none intersect |
| **Cell `edit` / `format`** | Targeting a **covered** (non-anchor) cell inside a merge is rejected with `MERGED_CELL_COVERED` (naming the anchor cell). Targeting the anchor cell works normally. | `MERGED_CELL_COVERED` |
| **`paste` / `cut` / `fill`** | Rejects with `MERGE_PARTIAL` if a source (for `cut`) or destination rectangle partially intersects a merged range, or if paste destination overlaps an existing merge. Full-range `paste` of a single merged range onto an unmerged destination preserves anchor value/style and recreates the merge (when `mode` is `"all"` or `"formats"`). `fill` from a merged range tiles cleanly only when target extent is an exact multiple of merge span; otherwise rejects with `MERGE_PARTIAL`. | `MERGE_PARTIAL` |
| **`sort` (declared list)** | Rejects with `MERGE_IN_SORT` if list data rows intersect any multi-row merged range or a merged range crossing list boundaries. | `MERGE_IN_SORT` |
| **`rows_insert` / `columns_insert`** (bounded & large) | `start <= r1` shifts `r1, r2 += count`; `r1 < start <= r2` grows `r2 += count`; `start > r2` unchanged. Symmetric for columns. Checks `GRID_OVERFLOW`. | `GRID_OVERFLOW` |
| **`rows_delete` / `columns_delete`** (bounded & large) | Per **R3**: `end < r1` shifts `r1, r2 -= count`; `start > r2` unchanged; `start <= r1 and end >= r2` removes merge; `r1 < start <= r2` shrinks `r2` (drops if 1×1); `start <= r1 <= end < r2` rejects with `MERGE_SPLIT`. Symmetric for columns. | `MERGE_SPLIT` |
| **`sheet_duplicate`** (bounded & large) | Copies `merges`, `presentation`, and `sheet_properties` (`tab_color` preserved; duplicated sheet defaults to `visibility = "visible"`). | `LIMIT` |
| **`sheet_delete`** (bounded & large) | Refuses with `LAST_VISIBLE_SHEET` if deleting would leave zero visible sheets. Otherwise `ON DELETE CASCADE` removes all `dh_objects` for the deleted sheet. | `LAST_SHEET`, `LAST_VISIBLE_SHEET` |

### 4.2 Presentation Structural Transforms, Undo & Hooks

- `rows_insert` / `rows_delete` / `columns_insert` / `columns_delete` (both bounded and `large_structure.py`) shift custom size intervals and hidden intervals on the edited axis.
- `merge_cells`, `unmerge_cells`, `sheet_properties_set`, and `metadata_set` (`presentation`) participate in named Undo/Redo (bounded path).
- `merge_cells` raises `on_change` for cleared non-anchor cells (hook failure rolls back cleared cells and the merge together). `unmerge_cells`, `sheet_properties_set`, and `presentation` writes raise no cell `on_change` events.

### 4.3 `SUBTOTAL` / `AGGREGATE` Hidden-Row Hook & v9 Calculation Coherence

- Attach `is_row_hidden(sheet_id, row_1based, *, include_manual_hidden=False) -> bool` on `Calculator`, `StoreCalculator`, `TransactionalStoreCalculator`, and `CalculationWorker`.
- When `include_manual_hidden=False`, returns `False` (AutoFilter arrives in Increment 8a). When `include_manual_hidden=True`, queries cached per-sheet sorted hidden-row intervals ($O(\log K)$ via `bisect`).
- Mark `SUBTOTAL` and `AGGREGATE` non-storable (session-local) on v9 in `calculation_results.py`, bump `CALCULATION_VERSION` `8 → 9` in `calculation_freshness.py`, and invalidate session overlay / advance generation whenever hidden rows change.

---

## 5. Pull Request Split & Execution Plan

| PR | Group | Scope | Key Files |
|---|---|---|---|
| **PR 2A** | Native v10 Geometry Engine & `SUBTOTAL` Hook | Format v10 gate, `dh_objects` 2,048 cap, `geometry.py`, `merges` + `sheet_properties` + extended `presentation`, structural transforms (bounded + `large_structure.py`), paste/cut/fill/sort/edit guards, `SUBTOTAL`/`AGGREGATE` `is_row_hidden` hook + v9 session-locality (`CALCULATION_VERSION = 9`) | `service/datahorizon/geometry.py`, `metadata.py`, `engine.py`, `large_structure.py`, `calculation_results.py`, `calculation_freshness.py`, `calculation_worker.py`, `tests/test_geometry_engine.py` |
| **PR 2B** | REST, OpenAPI, Python SDK & Managed CLI | `geometry_api.py`, `/merges` read route, `merge_cells`/`unmerge_cells`/`sheet_properties_set` actions, `info()` sheet `hidden`/`tab_color`, SDK methods, CLI commands, OpenAPI validator & parity tests | `service/datahorizon/geometry_api.py`, `service.py`, `client.py`, `cli.py`, `tests/test_geometry_api.py` |
| **PR 2C** | XLSX & ODS Geometry Interchange + Color Resolver | `xlsx_colors.py`, `geometry_interchange.py`, `import_stage.py` v3, tree & streaming XLSX/ODS readers & writers, feature-scanner cleanup (`xlsx_features.py`, `ods_features.py`) | `service/datahorizon/xlsx_colors.py`, `geometry_interchange.py`, `import_stage.py`, `interchange.py`, `xlsx_stream.py`, `xlsx_features.py`, `ods.py`, `ods_stream.py`, `ods_features.py`, `tests/test_geometry_interchange.py` |
| **PR 2D** | Qt Desktop Geometry, Spans & Sheet Tab UX | `desktop/sheetgeometry.h/.cpp`, `QTableView::setSpan` across scrolling + `FrozenPanes`, merge-aware selection/navigation/editing, Merge & Center / Unmerge dialogs, native-first `presentation` sync, tab color painting, Hide/Unhide sheet dialogs, Command Band icons/actions, Qt Test suite | `desktop/sheetgeometry.h/.cpp`, `frozenpanes.h`, `paneselection.h`, `gridchrome.cpp`, `commandband.cpp`, `mainwindow.h/.cpp`, `tests/test_geometry_desktop.cpp` |
| **PR 2E** | Qualification, Benchmarks, Docs & Corpus Scorecard | Capacity & opening-budget benchmark (255 sheets, 10,000 merges, 16,384 RLE entries), direct-SQLite & `SIGKILL` crash checks, full corpus scorecard regeneration, design & status doc updates | `tests/qualify_geometry.py`, `tests/fixtures/corpus/provenance.json`, `tests/corpus_scorecard.py`, `docs/design/evidence/excel-fidelity-2-*.json`, design docs |

---

## 6. Verification & Exit Criteria

- [x] Corpus scorecard shows **0 `known_unreported`** and **0 geometry omissions** across all corpus files except `outline` ([excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json), verified via `corpus_scorecard.py --check`).
- [x] XLSX and ODS round-trip tests (`import → export → re-import` + independent stdlib OOXML/ODF XML verification, with optional `openpyxl`/`odfpy` assertions wired when installed) preserve merges, column widths, row heights, sheet defaults, hidden rows/cols, frozen panes, sheet visibility, and tab colors (`test_geometry_interchange.py`, `test_geometry_qualification.py`, `qualify_geometry.py`).
- [x] Bounded and large structural-edit, Undo/Redo, hook-rollback, and direct-SQLite/`SIGKILL` crash tests pass for merges, presentation, and `SUBTOTAL`/`AGGREGATE` hidden rows (`test_geometry_engine.py`, `test_geometry_qualification.py`, `qualify_geometry.py`).
- [x] Capacity evidence proves 255-sheet opening `0.0371 s` median / `0.0375 s` max (≤ `5 s`) and 10,000-merge / 16,384-RLE peak service RSS `83.38 MiB` (≤ `256 MiB`) on the reference Mac ([excel-fidelity-2-capacity.json](evidence/excel-fidelity-2-capacity.json)).
- [x] Full Python service suite (`2,606` total: `2,578` passed, `0` failed, `28` skipped) and all `9/9` Qt desktop CTest suites pass with 0 failures ([excel-fidelity-2-verification.txt](evidence/excel-fidelity-2-verification.txt)).
