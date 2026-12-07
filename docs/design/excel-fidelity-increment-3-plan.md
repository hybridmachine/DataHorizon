# Excel Fidelity Increment 3 — Wider Cell Styles: Design & Implementation Plan

**Status:** Complete (December 7, 2026; rulings R1–R9 and open items 1–3 approved by owner; PRs 3A–3E implemented and verified on stacked branches)
**Parent spec:** [excel-fidelity-plan.md](excel-fidelity-plan.md) (§4, §5, §8), [excel-spec-coverage.md](excel-spec-coverage.md)
**Precondition:** Branch from `main` at or after `d1cc509` (Excel Fidelity Increment 2, PR `#167`).

---

## 1. Goal & Scope

Give DataHorizon complete native storage, effective-style resolution, desktop rendering/authoring, REST/CLI/SDK parity, and lossless XLSX/ODS round-tripping for **wider cell styles**:

1. **Alignment** — vertical alignment (`top`, `middle`, `bottom`, `justify`, `distributed`), extended horizontal alignment (`justify`, `fill`, `distributed`, `center_across`), indent (`0..250`), text rotation (`-90..90` degrees) and vertical stacked text, and shrink-to-fit.
2. **Font effects** — underline (`none`, `single`, `double`, with Excel accounting variants mapped and reported as approximated), strikethrough, and superscript/subscript (`vert_align`).
3. **Borders** — per-edge border colors (plus `border_color` shorthand for `border: "box"`), diagonal borders (`diagonal_down`, `diagonal_up` with independent styles and colors), and all **14 ECMA-376 `ST_BorderStyle` line styles**.
4. **Fills** — solid RGB fills (`background`, unchanged shorthand), all **18 Excel pattern fills** (foreground + background color), and **linear / path gradient fills** (2–16 color stops).
5. **Colors & named-style inheritance (XLSX)** — resolve `rgb`, `theme` + `tint`, and `indexed` (including `<indexedColors>` overrides and system indices `64`/`65`) onto native RGB via [xlsx_colors.py](../../service/datahorizon/xlsx_colors.py); flatten `cellStyleXfs` inheritance onto each `cellXfs` entry using ECMA-376 `apply*` rules.
6. **Row & column default styles** — native per-sheet RLE default styles stored in `dh_objects` so formatting a column of 1,000,000 empty cells costs one entry; effective style cascades `column default → row default → cell style`; formatting whole rows or whole columns from the desktop writes the default rather than enumerating cell edits.
7. **Raised stylesheet limits** — deduplicate `<fonts>`, `<fills>`, and `<borders>` on XLSX export, raise import table limits from `4,096` to `65,536`, and raise export `MAX_STYLES` from `1,024` toward Excel's `64,000` (final bound backed by measured time/RSS evidence in PR 3E).

### Explicit Non-Goals (unchanged from `excel-fidelity-plan.md`)

- Persisting Excel theme parts (`xl/theme/*`) or native named-style definitions (`cellStyles`) — colors resolve to RGB and named styles flatten at import; export writes RGB and direct `cellXfs`.
- Custom number-format codes (`numFmts` beyond existing fixed tier) — deferred to **Increment 4**.
- Rich-text character runs inside cells — deferred to **Increment 5**.
- Differential formats (`dxfs`) and conditional formatting rules — deferred to **Increment 7** (which builds directly on Increment 3's style properties and delegate).
- Reading-order / RTL (`readingOrder`) and `relativeIndent` — remain reported view/alignment non-goals.
- Raising `MAX_CELLS = 10_000` for ordinary cell edits or introducing third-party runtime dependencies in `service/`.

---

## 2. Approved Design Rulings

| # | Area | Proposed Ruling |
|---|---|---|
| **R1** | Native format version & DDL | **Format v11, zero DDL change.** Reuse `cells.style` (additive JSON keys) and `dh_objects(namespace, id, sheet_id, payload)` with new namespace `sheet_styles` (`id = 'defaults'`). Auto-upgrade `v1–v10 → v11` transactionally on first managed write of a v11 style property or `sheet_styles`; never downgrade on Undo. Keep v10's `2,048` `dh_objects` row limit and `16 MiB` aggregate payload budget. |
| **R2** | Canonical `cells.style` schema & color casing | Keep all existing v1–v10 style keys and lowercase `#rrggbb` normalization on import (while `validate_style` continues accepting case-insensitive `#[0-9a-fA-F]{6}`). Widen `font_size` from integer `6..72` to **`1..409` pt in `0.5`-pt half-point steps** (`int` or `float` where `size * 2` is an integer in `2..818`; whole numbers canonicalized to `int` for backward compatibility, v11 gate for `< 6`, `> 72`, or `.5` values). Use `background` as canonical solid-fill shorthand and a structured `fill` object for non-solid patterns and gradients (mutually exclusive with `background`). Use separate `rotation` (`int` `-90..90`) and `vertical_text` (`bool`, mutually exclusive with non-zero `rotation`) to avoid JSON/OpenAPI union types. |
| **R3** | Row & column default styles (`sheet_styles`) | Store per-sheet defaults in `dh_objects(namespace='sheet_styles', id='defaults')` as a palette-deduplicated RLE object using **1-based inclusive** coordinates (`styles`, `row_ranges`, `column_ranges`). Mutate via dedicated `sheet_styles_set` action (and read via `POST /v1/workbooks/{id}/sheet-styles`). Writing a row/column default updates only metadata in $O(\log K)$ without rewriting `cells` rows or emitting per-cell `on_change` hooks (matching `presentation` and §8; existing explicit cell overrides keep winning per the cascade until cleared). |
| **R4** | Effective style cascade & sparse `/range` contract | Effective style merges property-by-property: `column default → row default → cell style` (with mutual-exclusion overrides for `background`/`fill`, `border` shorthand/`border_<side>`, and `rotation`/`vertical_text`). Keep `/range` `cells[]` **sparse** (never materialize empty cells). Every returned cell keeps stored `"style"` unchanged and gains `"effective_style"` whenever row/column defaults contribute (with service `display` computed from `effective_style`); `/range` also returns viewport-scoped `"sheet_styles"` when the requested range intersects any row/column defaults so clients render empty cells in $O(\log K)$ without extra requests. Typed entry (`kind="auto"`) honors effective `format: "text"` from row/column defaults. |
| **R5** | Border default color round-trip | Omit `border_color`/`border_<side>_color` when the border uses the automatic/default color. XLSX export writes `<color auto="1"/>` when no explicit edge color is set and `<color rgb="FFRRGGBB"/>` when explicit; XLSX import treats `auto="1"` as default (omitted) and explicit RGB/theme/indexed colors as `#rrggbb`. ODS import reads explicit border colors (preserving `#000000` only when non-default or explicit per §3.1 below). |
| **R6** | Diagonal borders | Support independent `border_diagonal_down`, `border_diagonal_down_color`, `border_diagonal_up`, and `border_diagonal_up_color` natively (covering both OOXML and ODS). On XLSX import, `<border diagonalDown="1" diagonalUp="1">` populates the active direction(s) from `<diagonal>`. On XLSX export, if both directions are set with different styles/colors, write `diagonal_down` and emit an `approximated` `style.border` report entry. |
| **R7** | Raised stylesheet caps with deduplication | Deduplicate `<fonts>`, `<fills>`, and `<borders>` tables in `xlsx_styles.stylesheet()` so distinct `cellXfs` share component tables. Raise import stylesheet table caps (`XlsxStyles`, `OdsStyles`) from `4,096` to `65,536`, and raise `xlsx_styles.MAX_STYLES` from `1,024` to `64,000` (subject to measured qualification under 300 s and 256 MiB RSS in PR 3E; lower to measured bound if needed). |
| **R8** | ODS style parity & approximations | Import/export all ODF 1.3 equivalents: `style:vertical-align`, `fo:margin-left` (indent), `style:rotation-angle` / `style:direction="ttb"`, `style:shrink-to-fit`, `style:text-underline-style` / `style:text-underline-type`, `style:text-line-through-style`, `style:text-position`, per-edge border colors, `style:diagonal-tl-br` / `style:diagonal-bl-tr`, double/dashed/dotted/hair/thick borders, `<draw:gradient>` fills, and `table:default-cell-style-name` on columns and rows. Report Excel hatch patterns (`style.fill`, `omitted`) and dash-dot border variants approximated to closest ODF border style (`style.border`, `approximated`). |
| **R9** | Qt rendering, `center_across` & whole-row/col UX | Extract cell painting into `desktop/cellpaint.{h,cpp}` called from `CellDelegate::paint()` (fills, 14 border styles + colors + diagonals, underline/strike/super/subscript, vertical/justify/fill/distributed/center-across alignment, indent, rotation/stacked, shrink-to-fit). `center_across` visually centers text across contiguous empty `center_across` cells to the right within the loaded viewport window (falling back to single-cell center in projected list views or when blocked by a non-empty cell). Add `desktop/sheetstyles.{h,cpp}` ($O(\log K)$ RLE default-style index on `SheetModel`). Route whole-row and whole-column selections (`c1..c2 == 1..16384` or `r1..r2 == 1..1048576`) in formatting commands (`FormatCellsDialog`, Command Band Bold/Italic/Underline/Strike/Align/Fill/Border/Clear Formats) to `sheet_styles_set` instead of hitting the 10,000-cell limit. |

---

## 3. Native Format v11 Specification

All storage remains plain SQLite + UTF-8 JSON with zero DDL changes, no triggers, no virtual tables, and no SQLite callbacks.

### 3.1 Extended `cells.style` JSON Properties

Existing v1–v10 keys (`format`, `decimals`, `grouping`, `currency`, `font_family`, `font_size`, `text_color`, `bold`, `italic`, `align`, `wrap`, `background`, `border`, `border_left`, `border_right`, `border_top`, `border_bottom`) remain valid and unchanged in meaning. Additive v11 keys and widened domains:

| Group | Key | Allowed Values / Bounds | v11 Gate |
|---|---|---|---|
| **Alignment** | `align` | Existing `left`, `center`, `right` + **`justify`**, **`fill`**, **`distributed`**, **`center_across`** | v11 for new values |
| | `valign` | `top`, `middle`, `bottom`, `justify`, `distributed` | v11 |
| | `indent` | `int` in `0..250` (`0` omitted in canonical form) | v11 |
| | `rotation` | `int` in `-90..90` (`0` omitted; mutually exclusive with `vertical_text: true`) | v11 |
| | `vertical_text` | `bool` (`true` = stacked top-to-bottom letters, OOXML `textRotation="255"`) | v11 |
| | `shrink_to_fit` | `bool` (ignored visually when `wrap: true`, matching Excel) | v11 |
| **Font** | `underline` | `none`, `single`, `double` | v11 |
| | `strike` | `bool` | v11 |
| | `vert_align` | `baseline`, `superscript`, `subscript` | v11 |
| **Borders** | `border_<side>` | All 14 `ST_BorderStyle`: `none`, `thin`, `medium`, `thick`, `dashed`, `dotted`, **`double`**, **`hair`**, **`medium_dashed`**, **`dash_dot`**, **`medium_dash_dot`**, **`dash_dot_dot`**, **`medium_dash_dot_dot`**, **`slant_dash_dot`**; `<side>` in `left`, `right`, `top`, `bottom`, **`diagonal_down`**, **`diagonal_up`** | v11 for new styles or diagonals |
| | `border_color` | `#RRGGBB` (shorthand default color for `border: "box"`, overridden by per-edge color) | v11 |
| | `border_<side>_color` | `#RRGGBB` for `<side>` in `left`, `right`, `top`, `bottom`, `diagonal_down`, `diagonal_up` | v11 |
| **Fills** | `fill` | Mutually exclusive with `background` (setting `fill` clears `background` on patch, and setting `background` clears `fill`). Two shapes:<br>1. **Pattern:** `{"type": "pattern", "pattern": <18 Excel patterns>, "fg_color": "#RRGGBB" \| null, "bg_color": "#RRGGBB" \| null}` (canonical `solid` pattern with `fg_color` normalizes to `background`; `none` normalizes to empty)<br>2. **Gradient:** `{"type": "gradient", "gradient_type": "linear" \| "path", "degree": float (0..360, linear), "left"\|"right"\|"top"\|"bottom": float (0..1, path), "stops": [{"position": float (0..1), "color": "#RRGGBB"}, ...]}` (`2..16` stops, non-decreasing positions) | v11 |

**Pattern names (18 ECMA-376 §18.18.55 non-none patterns, snake_case natively mapped 1:1 to OOXML camelCase):**
`solid` (canonicalizes to `background`), `dark_gray`, `medium_gray`, `light_gray`, `gray125`, `gray0625`, `dark_horizontal`, `dark_vertical`, `dark_down`, `dark_up`, `dark_grid`, `dark_trellis`, `light_horizontal`, `light_vertical`, `light_down`, `light_up`, `light_grid`, `light_trellis`.

**Style patch normalization rules (extending `engine.py` merge/patch logic):**
- Setting `border: "none"` clears `border`, `border_color`, and all 4 cardinal `border_<side>` + `border_<side>_color` keys (diagonals stay independent unless explicitly set to `"none"` or `replace_style=True`).
- Setting `border_<side>: "none"` clears `border_<side>_color`.
- Setting `background` removes `fill`; setting `fill` removes `background`. Setting `background: null` or `fill: null` in a patch clears fill without requiring `replace_style=True`.
- Setting `vertical_text: true` clears `rotation`; setting non-zero `rotation` clears `vertical_text`.

### 3.2 `dh_objects`: `namespace = 'sheet_styles'`, `id = 'defaults'` (v11)

```json
{
  "styles": [
    {"background": "#fff2cc", "bold": true},
    {"align": "right", "format": "fixed2"}
  ],
  "row_ranges": [[1, 1, 0], [5, 10, 0]],
  "column_ranges": [[2, 4, 1]]
}
```

- **Coordinates:** **1-based inclusive** integers (`1 <= r1 <= r2 <= 1_048_576`, `1 <= c1 <= c2 <= 16_384`), consistent with `cells` and `merges`.
- **Invariants (validated on open, refresh, and write):**
  - `styles`: non-empty list of distinct non-empty validated style dicts (`1..4_096` entries per sheet); every palette entry must be referenced by at least one range (garbage-collected on write).
  - `row_ranges` / `column_ranges`: strictly sorted, non-overlapping `[start, end, style_idx]` triples with adjacent identical `style_idx` coalesced; at most **`16_384` intervals per axis** per sheet.
  - Payload cap: **`512 KiB`** per `sheet_styles` object (and counted in the workbook's `2,048` rows / `16 MiB` `dh_objects` budget).
  - When both `row_ranges` and `column_ranges` are empty, the `dh_objects` row is deleted.
- **Direct SQLite invariant:** If an external SQLite writer edits `cells` without updating `sheet_styles`, effective styles remain coherent on reopen/refresh; if an external writer corrupts `sheet_styles` JSON/bounds/palette indices, open/refresh rejects with `INVALID_FORMAT` / `LIMIT` (no silent repair).

---

## 4. Behavioral Contracts Across Engine Operations

### 4.1 `sheet_styles_set` Action & Effective Style Resolution

- **Action payload:**
  ```json
  {
    "action": "sheet_styles_set",
    "sheet": "<id or name>",
    "axis": "row" | "column",
    "ranges": [[start, end], ...],
    "style": { ... },
    "replace_style": false
  }
  ```
  - Up to `1,024` target intervals per call (each `1 <= start <= end <= MAX_ROWS|MAX_COLS`).
  - When `replace_style=False` (default): patches each covered index's existing default style using the same style-patch rules as cell edits, splitting existing RLE intervals cleanly and coalescing identical neighbors.
  - When `replace_style=True`: replaces the default style across `ranges` (with `{}` clearing the default on those rows/columns).
  - Participates in single-step named **Undo/Redo** (`"Format rows"` / `"Format columns"` / `"Clear row formatting"` / `"Clear column formatting"`).
  - Emits **no** per-cell `on_change` hooks (metadata-only operation, matching `presentation`).
  - Does **not** invalidate `dh_calc_results` or bump `CALCULATION_VERSION` (calculation values are style-independent; `display` is computed at read time from `effective_style`).

- **Effective style merge (`merge_effective_style(col_style, row_style, cell_style)`):**
  - Precedence: `column default` (lowest) → `row default` → `cell style` (highest).
  - Each higher layer overlays its present keys onto the lower layer using the exact style-patch conflict rules (e.g., cell `background` replaces row `fill`, cell `border: "none"` clears inherited cardinal borders, cell `border_left` overrides inherited `border: "box"` on the left edge while keeping the other 3 edges).
  - On `edit` with `kind="auto"` and a non-empty `source`, if the cell has no explicit `format` key, `typed()` checks the effective `format` (from row/column defaults) so entering `00123` into a Text-formatted column stores it as `text`.

### 4.2 Structural Edits, Copy/Paste, Fill & Sort

| Operation | Behavior on `sheet_styles` & v11 Cell Styles |
|---|---|
| **`rows_insert` / `columns_insert`** (bounded & `large_structure.py`) | Shifts `row_ranges` (for row insert) or `column_ranges` (for col insert) using the exact `_shift_interval` semantics of `presentation`: intervals at/after `start` shift right/down; an interval straddling `start` splits so newly inserted rows/columns start unformatted (or inherit default if adjacent — **Decision:** split so newly inserted rows/columns start unformatted, matching `presentation` row heights and preventing unexpected formatting growth). Drops shifted intervals beyond grid max. |
| **`rows_delete` / `columns_delete`** (bounded & `large_structure.py`) | Removes deleted slice from `row_ranges` / `column_ranges`, shifts trailing ranges up/left, coalesces adjacent identical `style_idx`, and garbage-collects unreferenced palette entries. |
| **`sheet_duplicate`** (bounded & `large_structure.py`) | Deep-copies `dh_objects(sheet_styles, defaults)` onto the new sheet. |
| **`sheet_delete`** (bounded & `large_structure.py`) | `ON DELETE CASCADE` removes `sheet_styles` for the deleted sheet automatically. |
| **`paste` / `cut` / `fill` / Format Painter** | Carries all v11 `cells.style` keys cleanly. When copying a range, `clipboard` / `style_snapshot` returns stored cell style (and `paste` in `formats`/`all` mode writes cell styles). Merging with `center=True` continues setting `align: "center"` on the anchor without losing `valign`/borders/fills. |
| **`sort` (declared list)** | Moves each cell's stored `cells.style` (all v11 keys) with the cell; row/column defaults stay attached to their grid row/column coordinates (matching Excel). |

### 4.3 `/range` & `/sheet-styles` Read Contract

- **`POST /v1/workbooks/{id}/sheet-styles`**: Returns `{"state": ..., "sheet": ..., "styles": [...], "row_ranges": [...], "column_ranges": [...]}` (mirrors `/merges`; respects `READ_LIMIT = 4 MiB`).
- **`POST /v1/workbooks/{id}/range`**:
  - Keeps `cells[]` **sparse** (zero empty-cell materialization).
  - For each stored or spilled cell in `cells[]`:
    - `"style"`: the cell's stored style (100% backward compatible).
    - `"effective_style"`: included when row/column defaults exist for `(row, col)` (holds the merged effective style; `display` is formatted using `effective_style`).
  - Top-level `"sheet_styles"`: included when the requested range (or projected `rows`) intersects any row/column default styles, clipped to the requested rows/columns with a compact local palette.
- **Export (`xlsx_export`, `ods_export`, streaming & bounded):**
  - Whole-sheet / whole-workbook exports emit `<col style="..."/>` and `<row s="..." customFormat="1"/>` (XLSX) and `table:default-cell-style-name` on `<table:table-column>` / `<table:table-row>` (ODS) from `sheet_styles`, AND export stored cell styles (flattening effective style onto cells only when an explicit cell override exists or at selection scope where sheet-level defaults are omitted and reported).
  - Selection-scope exports carry all v11 cell-level styles (using effective style for cells inside the selection when row/column defaults exist, or reporting `sheet_styles` omission per §5.2).

---

## 5. Pull Request Split & Execution Plan

| PR | Group | Scope | Key Files |
|---|---|---|---|
| **PR 3A** | Native v11 Style Engine, `sheet_styles` & Effective Cascade | `styles.py` (canonical v11 validation, 18 patterns, gradients, 14 borders + diagonals + colors, `merge_effective_style`, `sheet_styles` RLE + palette GC + structural transforms), `borders.py` expansion, `engine.py` v11 gate + `sheet_styles_set` + `/range` effective styles + Undo, `large_structure.py` `sheet_styles` transforms, `tests/test_styles_engine.py` | `service/datahorizon/styles.py`, `borders.py`, `engine.py`, `large_structure.py`, `tests/test_styles_engine.py`, `tests/test_formatting.py` |
| **PR 3B** | REST, OpenAPI, Python SDK & Managed CLI | `styles_api.py`, `POST /v1/workbooks/{id}/sheet-styles`, `sheet_styles_set` action + updated OpenAPI style schemas, SDK `sheet_styles()` / `set_sheet_styles()`, CLI `sheet-styles` / `set-sheet-styles`, OpenAPI validator & parity tests | `service/datahorizon/styles_api.py`, `service.py`, `client.py`, `cli.py`, `tests/test_styles_api.py` |
| **PR 3C** | XLSX & ODS Style Interchange + Deduplicated Stylesheet | Wire `xlsx_colors.ColorResolver` into `XlsxStyles` (tree + streaming); `cellStyleXfs` inheritance flattening; all v11 font/align/border/fill mappings in `xlsx_styles.py` & `ods.py`/`ods_stream.py`; row/column default style import/export (`<col style>`, `<row s customFormat>`, `table:default-cell-style-name`); `ImportStage` v4 (`sheet_styles` per sheet); deduplicated `<fonts>`/`<fills>`/`<borders>` & raised `MAX_STYLES`; clean up `xlsx_features.py` & `ods_features.py` (`row_column_styles` no longer omitted) | `service/datahorizon/xlsx_styles.py`, `interchange.py`, `xlsx_stream.py`, `xlsx_features.py`, `ods.py`, `ods_stream.py`, `ods_features.py`, `import_stage.py`, `tests/test_styles_interchange.py`, `tests/test_xlsx_styles.py`, `tests/test_xlsx_degrade.py` |
| **PR 3D** | Qt Desktop Rendering, `SheetStyles` & Format Authoring | `desktop/cellpaint.{h,cpp}` + upgraded `cellborders.h` (patterns, gradients, 14 border styles + colors + diagonals, underline/strike/super/subscript, valign/justify/fill/distributed/center-across, indent, rotation/stacked, shrink-to-fit); `desktop/sheetstyles.{h,cpp}` ($O(\log K)$ RLE default styles on `SheetModel`); expanded `FormatCellsDialog` (all v11 controls); whole-row/whole-column selection routing to `sheet_styles_set`; Command Band controls (underline, strike, vertical align); Qt Test suite + native capture script | `desktop/cellpaint.{h,cpp}`, `desktop/cellborders.h`, `desktop/sheetstyles.{h,cpp}`, `desktop/sheetmodel.{h,cpp}`, `desktop/formatcellsdialog.h`, `desktop/commandband.cpp`, `desktop/mainwindow.{h,cpp}`, `CMakeLists.txt`, `tests/test_styles_desktop.cpp` |
| **PR 3E** | Qualification, 64k-Style Benchmarks, Corpus Scorecard & Docs | `tests/qualify_styles.py` + `tests/test_styles_qualification.py` (255-sheet `sheet_styles` open ≤ 5 s, 16,384 RLE row/col styles + 1M-cell sheet open/scroll/edit/structural shift, 16k–64k distinct styles XLSX export/re-import time & RSS ≤ 256 MiB, direct-SQLite & `SIGKILL` crash checks); add dedicated style-coverage corpus fixtures (patterns, gradients, borders, diagonals, rotation, row/col defaults); regenerate `excel-fidelity-scorecard.json`; update `native-format-v1.md`, `compatibility-v0.md`, `excel-spec-coverage.md`, `implementation-status.md` | `tests/qualify_styles.py`, `tests/test_styles_qualification.py`, `tests/fixtures/corpus/`, `docs/design/evidence/excel-fidelity-3-*.json`, design docs |

---

## 6. Verification & Exit Criteria

- [x] **Corpus scorecard:** `corpus_scorecard.py --check` passed (`12/12` `test_corpus.py` tests OK) with **0 `known_unreported`** and **0 style omissions** across all 26 corpus files (including new `wider-styles.xlsx` and `wider-styles.ods`) outside `style.number_format` ([excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json)).
- [x] **Round-trip fidelity:** XLSX and ODS `import → export → re-import` (bounded + streaming) plus independent stdlib XML verification preserve every v11 style property, resolved theme/indexed/tinted colors, flattened named styles, and row/column default styles (`0` report entries on XLSX and ODS streaming round-trips).
- [x] **Engine invariants:** Bounded and large structural transforms, Undo/Redo, hook non-interference (`sheet_styles_set` does not fire `cell_change` hooks), effective-style cascade, Text-column typed entry, direct-SQLite coherence, and `SIGKILL` crash recovery all passed (`tests/test_styles_engine.py`, `tests/test_styles_api.py`, `tests/test_styles_interchange.py`, `tests/test_styles_qualification.py`).
- [x] **Measured capacity & limits ([excel-fidelity-3-capacity.json](evidence/excel-fidelity-3-capacity.json)):**
  - 255-sheet styled workbook opened in `0.0314 s` median (`42.53 MiB` peak RSS) and 16,384-RLE / 4,096-palette single-sheet max-bounds workbook opened in `0.0643 s` median (`10.03 ms` viewport slice, `69.03 MiB` peak RSS) — both well within `5.0 s` and `256 MiB`.
  - Raised `MAX_STYLES = 64,000` (`63,999` custom styles + `1` default = `64,000` `cellXfs`) XLSX streaming export (`3.925 s`) + streaming re-import (`5.946 s`) completed in `9.872 s` total (≤ `300 s`) and `238.17 MiB` peak service RSS (≤ `256 MiB`).
- [x] **Desktop visual & interaction verification:** All `10/10` Qt desktop CTest suites (including `styles_desktop` with `9/9` tests) passed with 0 compiler warnings, and the rendered visual showcase PNG (`build/styles-showcase-offscreen.png`) verified all v11 features (patterns, linear/path gradients, 14 borders + colors + diagonals, underline/strike/super/subscript, alignments, indent, rotation/stacked, shrink-to-fit, `center_across`, and row/column defaults).
- [x] **Full test suites:** `2,597` passed, `0` failed, `28` skipped across the full Python service suite (`2,625` total), and `10/10` Qt desktop CTest suites passed ([excel-fidelity-3-verification.txt](evidence/excel-fidelity-3-verification.txt)).

---

## 7. Approved Open-Item Decisions (December 7, 2026)

1. **Font size bounds (R2):** Approved widening `font_size` to `1..409` pt in `0.5`-pt half-point steps (`int` for whole numbers, `float` for `.5`, v11 gate outside `6..72` integer).
2. **Whole-row/column formatting vs explicit cell styles (R3):** Confirmed default-only `dh_objects(sheet_styles, defaults)` update ($O(\log K)$, safe on 1M-cell sheets; existing explicit cell overrides keep winning until cleared).
3. **`center_across` rendering scope (R9):** Confirmed viewport-window rendering across contiguous empty `center_across` cells to the right, with single-cell center fallback in projected views or when blocked.
