# Excel Fidelity Increment 4 — Number-Format Engine: Design & Implementation Plan

**Status:** Complete (December 7, 2026; rulings R1–R9 implemented and qualified across stacked branches `excel-fidelity-4a-number-format-engine` through `excel-fidelity-4e-number-format-qualification`)
**Parent spec:** [excel-fidelity-plan.md](excel-fidelity-plan.md) (§4, §5, §9), [excel-spec-coverage.md](excel-spec-coverage.md)
**Precondition:** Branch from `main` at or after `a1d289d` (Excel Fidelity Increment 3, PR `#168`).

---

## 1. Goal & Scope

Give DataHorizon a complete native Excel number-format engine, effective-style section-color pipeline, live-preview desktop authoring, REST/CLI/SDK parity, and lossless XLSX/ODS round-tripping for **custom and built-in number formats**:

1. **Native custom number formats (`cells.style` & `sheet_styles`)** — Add `format: "custom"` paired with verbatim `number_format: "<code>"` in `cells.style` (and `sheet_styles` row/column defaults), upgrading workbooks transactionally to **native format v12** on first use while keeping all 12 existing named formats (`general`, `text`, `fixed2`, `percent2`, `number`, `percent`, `currency`, `date_iso`, `date_mdy`, `date_dmy`, `time24`, `datetime_iso`) unchanged as backward-compatible aliases.
2. **Service-side format-code parser & renderer** — Build directly on the pure-stdlib [format_codes.py](../../service/datahorizon/format_codes.py) engine (introduced for `TEXT()` in Excel Function Parity Phase 2), extending it with:
   - The full ECMA-376 §18.8.30 built-in `numFmtId` `0–49` catalog.
   - Up to 4 `;`-delimited sections (positive; negative; zero; text), conditional predicates (`[>100]`, `[<=0]`), named colors (`[Red]`, `[Blue]`, etc.), indexed colors (`[Color 1]`..`[Color 56]`), digit placeholders `0 # ?`, thousands scaling, percentages, scientific notation, fractions, literal text/escapes/padding (`_` and `*`), `@`, date/time tokens including `AM/PM`, elapsed `[h] [m] [s]`, and fractional seconds.
   - Locale/currency tag handling (`[$€-407]`, `[$-409]`, `[$-F800]`): honor currency symbol text, ignore host/tag locale (invariant English month/weekday names and `.` / `,` separators), and report ignored locales on import.
   - Uninterpreted format-code preservation: codes the parser cannot interpret are stored verbatim, rendered as `General`, reported on import, and exported unchanged.
3. **Section color via `effective_style`** — When the active format section specifies `[Red]` or `[Color 1..56]`, return the resolved `#rrggbb` color on `effective_style.text_color` without mutating stored `style.text_color`.
4. **Serial-date import classification & explicit `date_mode`** — Classify any format code into `date`, `time`, `datetime`, `elapsed`, or non-temporal via `format_codes`; add an explicit import option `date_mode: "native" | "serial"` (default `"native"`):
   - `"native"` converts date/time/datetime-formatted Excel serials using the workbook's `1900`/`1904` date system into native ISO `Temporal` values while keeping the exact format code for display, reporting the count converted.
   - `"serial"` preserves numeric serials and applies the format code for display (warning if the source workbook used `date1904="1"`).
   - Elapsed-time formats (`[h]`, `[m]`, `[s]`) always stay numeric in both modes.
5. **XLSX & ODS interchange** — Round-trip all ECMA-376 built-in IDs `0–49` and custom `numFmtId >= 164` across bounded and streaming XLSX paths; map ODS `<number:*-style>` elements (`number-style`, `currency-style`, `percentage-style`, `date-style`, `time-style`, `text-style`, `style:map` multi-section conditions, `fo:color` section colors, scientific, fraction, embedded text, and elapsed durations) to/from native format codes and report unsupported ODS format features.
6. **Desktop Format Cells Number tab & live preview** — Expand Tab 0 of [formatcellsdialog.h](../../desktop/formatcellsdialog.h) with common categories, preset templates, and a Custom code editor backed by a live service preview endpoint (`POST /v1/format/preview`) showing formatted text, section color, and syntax diagnostics; expose `date_mode` in the spreadsheet import review dialog.

### Explicit Non-Goals (unchanged from `excel-fidelity-plan.md`)

- Locale-specific number/date rendering (non-English month/weekday names, `,` decimal separators, non-Gregorian calendars such as Hijri/Buddhist/Japanese eras) — display stays invariant English (`.` decimal, `,` grouping) and ignored locale tags are reported.
- Column-width-filling repeat character expansion (`*x`) in C++ cell painting — `_x` emits a space, `* ` emits a single space in cell display, and other `*x` modifiers are omitted in display text (see R5).
- Persisting a per-workbook `1904` date-epoch setting on native workbooks — native dates are ISO `Temporal` values; numeric serials displayed through a date format use the standard 1900 serial epoch.
- Modifying `TEXT()` worksheet function output or bumping `CALCULATION_VERSION` unless a bug fix changes `TEXT()` evaluation.
- Conditional formatting (`dxfs`, `<conditionalFormatting>`) — deferred to **Increment 7**.
- Introducing third-party runtime dependencies in `service/` (`openpyxl`/`odfpy` remain optional build/test verification tools only).

---

## 2. Approved Design Rulings

| # | Area | Approved Ruling |
|---|---|---|
| **R1** | Native format version & DDL | **Format v12, zero DDL change.** Reuse `cells.style` and `dh_objects(sheet_styles, defaults)` with additive `format: "custom"` + `number_format: "<code>"`. Auto-upgrade `v1–v11 → v12` transactionally on first managed write of `format: "custom"` (on a cell or in `sheet_styles`); never downgrade on Undo. Workbooks using only existing v1–v11 named formats stay at their existing version. |
| **R2** | Stored `cells.style` schema & mutual exclusion | `format: "custom"` requires `number_format` (UTF-8 string, `1..512` chars, no C0 control characters `0x00–0x1f` or `0x7f`); `number_format` is forbidden unless `format == "custom"`. Mutually exclusive with `decimals`, `grouping`, and `currency` (valid only on named numeric formats). In `patch_style()`, setting `format: "custom"` clears `decimals`/`grouping`/`currency`, and setting any other `format` clears `number_format`. Uninterpreted format codes remain valid to store verbatim so imported codes round-trip without loss; `POST /v1/format/preview` reports syntax errors for authoring feedback. |
| **R3** | Named formats & exact alias canonicalization | Keep all 12 existing named formats (`general`, `text`, `fixed2`, `percent2`, `number`, `percent`, `currency`, `date_iso`, `date_mdy`, `date_dmy`, `time24`, `datetime_iso`) as first-class aliases with unchanged display semantics. On XLSX/ODS import, map **exact** matches of those aliases (e.g., `General`, `@`, `0.00`, `0.00%`, `#,##0.00`, `yyyy-mm-dd`, `mm/dd/yyyy`, `dd/mm/yyyy`, `hh:mm:ss`, `yyyy-mm-dd hh:mm:ss`) to their named format so simple workbooks stay compatible with v1–v11; remove the old lossy temporal aliases (`d-mmm-yy` → `date_iso`, `h:mm AM/PM` → `time24`, etc.) and import all other built-ins and custom codes losslessly as `format: "custom"` + exact `number_format`. |
| **R4** | Section color precedence & palette reuse | When a custom format's matched section specifies a color (`[Black]`, `[White]`, `[Red]`, `[Green]`, `[Blue]`, `[Yellow]`, `[Magenta]`, `[Cyan]`, or `[Color 1]`..`[Color 56]`), resolve it to lowercase `#rrggbb` using `xlsx_colors.INDEXED_PALETTE` (`Color n` → `INDEXED_PALETTE[n + 7]`; named colors → indices `1..8` of that same palette, or workbook-overridden RGB on import if resolved — **standardized:** native section colors resolve via the standard 56-color Excel palette). Emit the resolved color as `effective_style.text_color` on read (overriding any explicit cell/row/column `text_color`, matching Excel) while leaving stored `style.text_color` untouched. Emit `effective_style` on `/range` cells whenever a section color applies, even if no `sheet_styles` row/column defaults exist. |
| **R5** | Padding (`_x`) & repeat (`*x`) modifiers | Keep `format_codes.format_value()` (used by `TEXT()`) unchanged for formula parity. For **cell display** (`display_with_style`), render `_x` as a single space `" "`, render `* ` (repeat-space, used in Excel Accounting formats such as `_($* #,##0.00_)`) as a single space `" "` so currency symbols and digits stay cleanly separated, and omit other `*x` repeat modifiers. |
| **R6** | Uninterpreted codes, errors & locale tags | If `parse_format_code()` raises `FormatCodeError` for a stored `number_format`, cell display falls back to `General` (no error thrown on read) while preserving `number_format` verbatim on export. If a numeric value cannot be formatted by a date/time section (e.g., negative date serial or overflow, `FormatValueError`/`FormatRangeError`), cell display returns `"####"` (matching existing `temporal_display` and Excel). For locale/currency brackets (`[$<cur>-<locale>]` or `[$-<locale>]`) and `[DBNum*]`/`[NatNum*]`, honor `<cur>`, ignore `<locale>`/DBNum, and emit an `approximated` `style.number_format` report entry on import. |
| **R7** | Serial date classification & import `date_mode` | Add explicit `date_mode: "native" | "serial"` (default `"native"`) to XLSX import preparation (bounded `/v1/import/xlsx/preview`, `/v1/import/xlsx/jobs`, SDK `prepare_spreadsheet*`, CLI `import-spreadsheet`, and Desktop import review). Use `format_codes.classify_format_code()` (`date` / `time` / `datetime` / `elapsed` / `number` / `general` / `text`): in `"native"` mode, convert date/time/datetime-classified numeric cells via `from_serial(..., context.date_system)` into native `Temporal` values, keep the exact format code, and record a `converted` report entry with the count; in `"serial"` mode, keep numbers as numbers with the format code (reporting an `approximated` note if the source workbook used `date1904="1"`). Elapsed-time codes (`[h]`, `[m]`, `[s]`) always stay numeric in both modes. |
| **R8** | ODS number-format interchange | Parse ODF 1.3 `<number:number-style>`, `<number:currency-style>`, `<number:percentage-style>`, `<number:date-style>`, `<number:time-style>`, `<number:text-style>`, `<number:boolean-style>`, `<style:map>` conditional multi-section references, and `<style:text-properties fo:color>` section colors into canonical Excel format codes (including scientific, fraction, embedded text, AM/PM, and elapsed `number:truncate-on-overflow="false"` durations). Export custom formats back to equivalent ODF `<number:*-style>` elements (including multi-section `<style:map>` chains and section `fo:color`). Report any unsupported ODS format features (e.g., spell-out text, non-Gregorian calendars, uninterpreted custom codes on ODS export) under `style.number_format`. |
| **R9** | Preview API & Qt Desktop authoring | Add stateless `POST /v1/format/preview` (no workbook required, authenticated like other `/v1/*` routes) accepting `{code, value, value_kind}` and returning `{valid, display, text_color, kind, locale_ignored, error}` so all clients share one canonical preview oracle. Expand Tab 0 of `FormatCellsDialog` with category list (General, Number, Currency, Accounting, Date, Time, Percentage, Fraction, Scientific, Text, Custom), category-specific presets/controls, and a Custom code input with debounced live preview (formatted text + color swatch + inline warning for uninterpreted syntax). `SheetModel`/`CellPaint` already consume `effective_style.text_color`, so section-colored cells render automatically once `/range` emits `effective_style`. |

---

## 3. Native Format v12 Specification

All storage remains plain SQLite + UTF-8 JSON with zero DDL changes, no triggers, no virtual tables, and no SQLite callbacks.

### 3.1 Extended `cells.style` JSON Properties

Existing v1–v11 keys remain valid and unchanged. Additive v12 values/keys:

| Key | Allowed Values / Bounds | v12 Gate |
|---|---|---|
| `format` | Existing `general`, `text`, `fixed2`, `percent2`, `number`, `percent`, `currency`, `date_iso`, `date_mdy`, `date_dmy`, `time24`, `datetime_iso` + **`custom`** | v12 for `"custom"` |
| `number_format` | UTF-8 `str`, `1..512` chars, no control characters (`\x00-\x1f`, `\x7f`); required iff `format == "custom"`, forbidden otherwise | v12 |

**Validation & normalization rules (`styles.py`):**
- `format == "custom"` with missing/empty `number_format` → `INVALID_STYLE`.
- `number_format` present when `format != "custom"` → `INVALID_STYLE`.
- `format == "custom"` combined with `decimals`, `grouping`, or `currency` in one style dict → `INVALID_STYLE`.
- `normalize_style()`: preserves `number_format` verbatim (never strips spaces, quotes, or escapes).
- `patch_style(base, patch)`:
  - When `patch` sets `format: "custom"`, automatically removes inherited `decimals`, `grouping`, `currency` from `base`.
  - When `patch` sets `format` to any non-`"custom"` value, automatically removes inherited `number_format` from `base`.
  - Setting `number_format` alone without `format` in a patch is rejected (`INVALID_STYLE`) so partial patches remain unambiguous.
- `style_needs_v12(style)` returns `True` iff `style.get("format") == "custom"` or `"number_format" in style`.
- Both `cells.style` and `dh_objects(sheet_styles, defaults)` palette styles support `format: "custom"` + `number_format` and trigger transactional `v1–v11 → v12` upgrade on write.

### 3.2 Built-In OOXML Format ID Catalog (`0–49`)

`format_codes.py` defines the complete ECMA-376 Part 1 §18.8.30 table (`BUILTIN_NUM_FMTS`) plus `LOCALE_DEPENDENT_BUILTIN_IDS` (`14, 15, 16, 17, 18, 19, 20, 21, 22, 27..36, 50..58` when system-locale sensitive; specifically within `0–49`: IDs `14`–`22` use the standard invariant US/Excel patterns documented in ECMA-376, while IDs `27`–`36` are CJK locale-dependent built-ins mapped to standard date/time fallback codes and reported as locale-approximated on import):

| IDs | ECMA-376 Format Code(s) | Notes |
|---|---|---|
| `0` | `General` | Maps to `format: "general"` |
| `1`, `2`, `3`, `4` | `0`, `0.00`, `#,##0`, `#,##0.00` | Exact matches map to existing named formats (`number` / `fixed2`) |
| `5`, `6`, `7`, `8` | `$#,##0;($#,##0)`, `$#,##0;[Red]($#,##0)`, `$#,##0.00;($#,##0.00)`, `$#,##0.00;[Red]($#,##0.00)` | Legacy Excel currency built-ins (`format: "custom"`) |
| `9`, `10` | `0%`, `0.00%` | Exact matches map to `percent` / `percent2` |
| `11` | `0.00E+00` | Scientific (`format: "custom"`) |
| `12`, `13` | `# ?/?`, `# ??/??` | Fractions (`format: "custom"`) |
| `14`–`22` | `mm-dd-yy`, `d-mmm-yy`, `d-mmm`, `mmm-yy`, `h:mm AM/PM`, `h:mm:ss AM/PM`, `h:mm`, `h:mm:ss`, `m/d/yy h:mm` | Imported losslessly as `format: "custom"` (no longer forced onto `date_iso`/`time24`) |
| `37`–`40` | `#,##0 ;(#,##0)`, `#,##0 ;[Red](#,##0)`, `#,##0.00;(#,##0.00)`, `#,##0.00;[Red](#,##0.00)` | Parenthesized negative numbers (`format: "custom"`) |
| `41`–`44` | `_(* #,##0_);_(* (#,##0);_(* "-"_);_(@_)`, `_($* #,##0_);_($* (#,##0);_($* "-"_);_(@_)`, `_(* #,##0.00_);_(* (#,##0.00);_(* "-"??_);_(@_)`, `_($* #,##0.00_);_($* (#,##0.00);_($* "-"??_);_(@_)` | Accounting built-ins (`format: "custom"`) |
| `45`, `46`, `47` | `mm:ss`, `[h]:mm:ss`, `mmss.0` | Time & elapsed time (`46` classifies as `elapsed`, stays numeric!) |
| `48` | `##0.0E+0` | Engineering scientific (`format: "custom"`) |
| `49` | `@` | Maps to `format: "text"` |

On XLSX export, `number_format_code(style)` emits the exact built-in `numFmtId` (`0..49`) when the code matches a canonical built-in ID (avoiding redundant `<numFmt>` definitions), and allocates `numFmtId >= 164` in `<numFmts>` for all other custom codes.

### 3.3 Color Resolution Table

`format_codes.resolve_section_color(color_name)` maps section colors to lowercase `#rrggbb` using `xlsx_colors.INDEXED_PALETTE`:
- Named colors: `Black` (`#000000`), `White` (`#ffffff`), `Red` (`#ff0000`), `Green` (`#00ff00`), `Blue` (`#0000ff`), `Yellow` (`#ffff00`), `Magenta` (`#ff00ff`), `Cyan` (`#00ffff`) — matching `INDEXED_PALETTE[8..15]` (`Color 1..8`).
- Indexed colors: `Color1`..`Color56` → `INDEXED_PALETTE[idx + 7].lower()` (ECMA-376 §18.8.27 standard 56-color table).

### 3.4 `format_codes.py` Extensions Required

Reviewing [format_codes.py](../../service/datahorizon/format_codes.py), the parser/renderer is already ~90% complete. PR 4A adds these focused extensions without altering existing `TEXT()` behavior:
1. **`BUILTIN_NUM_FMTS` & `BUILTIN_CODE_TO_ID`**: Full `0–49` mapping (plus explicit handling of locale-dependent CJK IDs `27..36` / `50..58` on XLSX import).
2. **Locale & DBNum telemetry on `ParsedFormat`**: Track `has_locale_tag: bool` (true when `[$-<locale>]` or `[$<cur>-<locale>]` had a non-empty locale code) and `has_dbnum: bool` (true for `[DBNum*]`/`[NatNum*]`), so XLSX import can emit `style.number_format` (`approximated`, detail naming ignored locale/calendar tag) while still rendering the currency symbol and pattern cleanly.
3. **Repeat-space cell display option (`cell_display: bool = False`)**: In `format_value(value, code, *, cell_display=False)`, default `False` preserves exact `TEXT()` output; `True` renders `Token("repeat", " ")` (`* `) as `" "` so Excel Accounting built-ins (`41`–`44`) separate `$` and digits cleanly.
4. **Safe cell-display entry point (`format_cell_display(value, code) -> tuple[str, str | None]`)**:
   - Returns `(text, color_hex_or_none)`.
   - Catches `FormatCodeError` → falls back to General display with `color=None` (never crashes reads on uninterpreted stored codes).
   - Catches `FormatValueError` / `FormatRangeError` (e.g., negative date serial, serial 60, out-of-range year) → returns `("####", section_color_or_none)`.
   - Handles `Temporal` values across all date, time, datetime, numeric, and text sections cleanly (converting `Temporal` via `to_serial` when formatted by numeric codes, or directly rendering civil date/time components when formatted by date/time codes).
   - Handles plain `str` values through section 4 (or section 1 if it contains `@`), preserving section 4 color (e.g. `0;0;0;[Blue]@`).
5. **Format classification (`classify_format_code(code) -> str`)**: Returns `"date" | "time" | "datetime" | "elapsed" | "text" | "number" | "general" | "uninterpreted"` for import serial-date conversion and typed entry.
6. **LRU cache cap**: Keep `parse_format_code` bounded (`@lru_cache(maxsize=4096)`) so workbooks with up to `64,000` distinct formats stay comfortably inside the 256-MiB RSS budget.

---

## 4. Behavioral Contracts Across Engine Operations

### 4.1 Display, `effective_style` & Typed Entry

- **`engine.display_with_style(value, eff_style) -> tuple[str, str | None]`**:
  - When `eff_style.get("format") == "custom"`: calls `format_cell_display(value, eff_style["number_format"])`.
  - Otherwise: preserves existing named-format paths (`temporal_display`, `numeric_display`, `general`, `text`) with `color=None`.
  - Existing `engine.display(value, style) -> str` delegates to `display_with_style(...)[0]` so CSV export, `find(display)`, charts, selection summary, and all existing callers automatically format custom-formatted cells!
- **`/range` response (`engine.py` both live and stored-calc paths, stored cells and spilled cells):**
  - If `section_color` is not `None`, clone `eff_style`, set `eff_style["text_color"] = section_color`, and attach `result["effective_style"] = eff_style` (even when `has_default` is `False`). Stored `result["style"]` is never mutated.
- **Typed entry (`kind="auto"`):**
  - If a cell's effective format (from cell or `sheet_styles`) is `format == "text"` OR (`format == "custom"` and `classify_format_code(code) == "text"` — e.g. `@` or `"ID-"@`), non-empty auto entry stores as `text` (preserving leading zeros like `00123`).
- **Calculation freshness:**
  - Number formats are purely display-level and do **not** invalidate `dh_calc_results` or bump `CALCULATION_VERSION` (unless `format_codes.py` changes `TEXT()` output, which is a non-goal here).

### 4.2 Structural Edits, Copy/Paste, Fill, Sort, Undo & Hooks

| Operation | Behavior on `format: "custom"` & `number_format` |
|---|---|
| **`edit` / `format` / `sheet_styles_set`** | Full support; triggers v12 auto-upgrade transactionally; Undo reverses the edit/format cleanly without downgrading `format_version`. |
| **Hooks (`on_change`)** | Cell edits carrying custom formats follow ordinary transactional hook rules; `sheet_styles_set` remains metadata-only (no per-cell hooks). |
| **`paste` / `cut` / `fill` / Format Painter** | Carries `format: "custom"` + `number_format` in `all` and `formats` modes; preserves existing `values`-only semantics. |
| **`rows_insert` / `rows_delete` / `columns_*` / `sheet_*`** (bounded & `large_structure.py`) | `cells.style` and `sheet_styles` carry `number_format` automatically with zero extra schema work. |
| **`sort` (declared list)** | Sorts by underlying numeric/temporal/text values (never display strings), carrying `cells.style` (`number_format`) with each moved cell. |
| **`find(in="display")`, CSV export, Charts** | Automatically see custom-formatted display strings via `engine.display()`. |
| **Direct SQLite access** | Plain JSON in `cells.style` and `dh_objects(sheet_styles, defaults)`. Corrupt/invalid `number_format` (e.g., non-string, >512 chars, control chars, or missing with `format: "custom"`) is rejected on open/refresh/recovery inspection with `INVALID_STYLE` / `INVALID_FORMAT` (no silent repair). |

### 4.3 New & Extended REST / SDK / CLI Contracts

1. **`POST /v1/format/preview`** (new stateless endpoint):
   - Request: `{"code": "#,##0.00;[Red]-#,##0.00", "value": -1234.5, "value_kind": "number"}` (`value_kind` optional: `"number" | "text" | "boolean" | "date" | "time" | "datetime" | "blank"`, inferred from JSON type if omitted; `code` validated to `1..512` chars without control chars).
   - Response:
     ```json
     {
       "valid": true,
       "display": "-1,234.50",
       "text_color": "#ff0000",
       "kind": "number",
       "locale_ignored": false,
       "error": null
     }
     ```
     When `code` cannot be parsed by `format_codes`: returns `200 OK` with `"valid": false`, `"display": <General rendering>`, `"text_color": null`, `"kind": "uninterpreted"`, `"error": "<parse error detail>"` so UI/CLI callers can show a live warning while previewing the General fallback.
2. **Import `date_mode` option** on `/v1/import/xlsx/preview`, `/v1/import/xlsx/jobs`, `/v1/import/ods/preview`, `/v1/import/ods/jobs` (accepted on ODS as `"native"` default; `"serial"` on ODS either rejected with `INVALID_ARGUMENT` or documented as XLSX-only — **Ruling:** accept `"native" | "serial"` on XLSX import routes, and on ODS accept `"native"` or reject `"serial"` with clear `INVALID_ARGUMENT` since ODS stores typed ISO dates rather than serial numbers):
   - SDK: `client.preview_number_format(code, value, *, value_kind=None)`, `date_mode="native"` parameter on `prepare_spreadsheet()` and `prepare_spreadsheet_file()`.
   - CLI: `datahorizon format-preview --code ... --value ... [--kind ...]`, and `--date-mode native|serial` on `import-spreadsheet`.
3. **Capabilities (`GET /v1/capabilities`):**
   - `format_version: 12`, `supported_format_versions: [1..12]`, `custom_number_formats: true`, `max_number_format_length: 512`, `import_date_modes: ["native", "serial"]`.

### 4.4 XLSX & ODS Import / Export Report Semantics

- **XLSX import (`xlsx_styles.py`, `interchange.py`, `xlsx_stream.py`, `import_stage.py`):**
  - Built-ins `0..49` and `<numFmt numFmtId="..." formatCode="..."/>`:
    - Exact alias match (`General`, `@`, `0.00`, `0.00%`, `#,##0.00`, `yyyy-mm-dd`, `mm/dd/yyyy`, `dd/mm/yyyy`, `hh:mm:ss`, `yyyy-mm-dd hh:mm:ss`, etc.) → named format, **0 report entries**.
    - Valid interpretable code (including `d-mmm-yy`, `#,##0.00;[Red]-#,##0.00`, `# ?/?`, `"EUR" #,##0.00`, `_($* #,##0.00_)`, `[h]:mm:ss`, `0.00E+00`) → `{"format": "custom", "number_format": code}`, **0 report entries** unless a locale/DBNum tag was ignored (`style.number_format`, `approximated`).
    - Code exceeding `512` chars or containing control chars → omitted and reported (`style.number_format`, `omitted`).
    - Syntactically uninterpreted code (≤ `512` chars, no control chars) → stored verbatim as `{"format": "custom", "number_format": code}`, displayed as General, exported unchanged, and reported once per distinct code (`style.number_format`, `approximated`, detail: `"Format code could not be interpreted; kept verbatim for export and displayed as General."`).
  - Serial date conversion (`date_mode`):
    - Determined from the cell's **effective** number format (cell XF or row/column default style!).
    - In `"native"` mode: converts `date`/`time`/`datetime`-classified numeric cells using `date1904` epoch to native `Temporal`, keeps the custom/named format code, and adds `cell.serial_date_converted` (`converted`, count of converted cells) to the report. Elapsed formats stay numeric.
    - In `"serial"` mode: keeps numeric values as numbers; if `date1904="1"` and any date/time/datetime serial cells exist, records `workbook.date_system` (`approximated`, warning that 1904 serials render under the 1900 epoch in serial mode).
  - `ImportStage`: bump stage metadata if needed (carry `date_mode` in preparation metadata; cell style JSON already carries `format`/`number_format` with zero SQLite stage schema change!).
- **XLSX export (`xlsx_styles.py`, `interchange.py`, `xlsx_stream.py`):**
  - Uses `BUILTIN_CODE_TO_ID` to write built-in `numFmtId` `0..49` directly when exact, and deduplicates custom `<numFmt numFmtId="164+"/>` entries.
  - Exports uninterpreted codes verbatim unchanged.
  - Preserves `export_temporal_style()` fallback for unformatted `Temporal` cells (auto-assigns `date_iso` / `time24` / `datetime_iso` only when no temporal custom/named format is already present).
- **ODS import & export (`ods.py`, `ods_stream.py`):**
  - Extract dedicated helper `service/datahorizon/ods_formats.py` (keeping `ods.py` clean per §13):
    - **Import:** Parse ODF `<number:number-style>`, `<number:currency-style>`, `<number:percentage-style>`, `<number:date-style>`, `<number:time-style>`, `<number:text-style>`, `<number:boolean-style>`, `<number:scientific-number>`, `<number:fraction>`, `<number:currency-symbol>`, `<number:am-pm>`, `<number:text>`, `number:truncate-on-overflow="false"` (elapsed `[h]`/`[m]`/`[s]`), `fo:color` (map to named or closest `[Color n]` if representable, or report approximated color), and `<style:map>` multi-section conditions (`value()>=0`, `value()<0`, `value()==0`, arbitrary `<`/`<=`/`>`/`>=`/`=`/`!=`) into Excel format codes. Exact named aliases map to named formats; all others become `format: "custom"` + `number_format`. Unmapped ODF constructs (embedded text with exotic attributes, non-Gregorian calendars, `number:embedded-text`, arbitrary RGB section colors not in Excel's 56-color palette) report under `style.number_format`.
    - **Export:** Compile native `format: "custom"` codes (parsed via `format_codes.parse_format_code`) into ODF `<number:*-style>` elements, emitting `<style:map>` chains for multi-section/conditional codes and `<style:text-properties fo:color="..."/>` for section colors. Uninterpreted codes or Excel-only features with no ODF equivalent (e.g., `*x` repeat fill, `_x` character-width padding) degrade cleanly with `style.number_format` `approximated`/`omitted` report entries.

---

## 5. Pull Request Split & Execution Plan

| PR | Group | Scope & Key Deliverables | Key Files |
|---|---|---|---|
| **PR 4A** | Format-Code Engine, Native v12 Styles & Display Pipeline | Extend `format_codes.py` (built-in `0–49` catalog, `has_locale_tag`/`has_dbnum`, `resolve_section_color` via `xlsx_colors.INDEXED_PALETTE`, `cell_display` `* ` space, `format_cell_display`, `classify_format_code`); update `formats.py` (`exact` alias mapping, `number_format_code` for custom); update `styles.py` (v12 `FORMAT_VERSION = 12`, `format: "custom"` + `number_format` validation/patching/normalization, `style_needs_v12`); wire `display_with_style` + `effective_style.text_color` + text-format `typed()` + v12 auto-upgrade into `engine.py` and `recovery` inspection; unit tests for format engine, built-ins `0–49`, section colors, v12 upgrade/Undo, `sheet_styles`, and direct-SQLite validation | `service/datahorizon/format_codes.py`, `formats.py`, `styles.py`, `engine.py`, `tests/test_number_format_engine.py`, `tests/test_format_codes.py`, `tests/test_formatting.py` |
| **PR 4B** | REST, OpenAPI, Python SDK & Managed CLI | Add `POST /v1/format/preview` in `styles_api.py` & `service.py`; update OpenAPI `CellStyle` schema (`format: "custom"`, `number_format`), import schemas (`date_mode`), and `CAPABILITIES` (`format_version: 12`, `custom_number_formats`, `import_date_modes`); add SDK `preview_number_format()` + `date_mode` on `prepare_spreadsheet*`; add CLI `format-preview` + `--date-mode` on `import-spreadsheet`; OpenAPI schema validation & parity tests | `service/datahorizon/styles_api.py`, `service.py`, `client.py`, `cli.py`, `tests/test_number_format_api.py` |
| **PR 4C** | XLSX & ODS Number-Format Interchange + `date_mode` | Wire full built-in `0–49` + custom `numFmt` import/export (including locale-tag reporting and uninterpreted-code verbatim round-trip) into `xlsx_styles.py`, `interchange.py`, `xlsx_stream.py`; implement `date_mode` (`native` default vs `serial`, effective-style date classification, 1900/1904 epoch, elapsed stays numeric, conversion count report); add `service/datahorizon/ods_formats.py` and wire into `ods.py` & `ods_stream.py` for full ODF `<number:*-style>` round-trip; bounded + streaming round-trip & degradation tests | `service/datahorizon/xlsx_styles.py`, `interchange.py`, `xlsx_stream.py`, `ods_formats.py`, `ods.py`, `ods_stream.py`, `import_stage.py`, `tests/test_number_format_interchange.py`, `tests/test_xlsx_styles.py`, `tests/test_xlsx_degrade.py` |
| **PR 4D** | Qt Desktop Number Tab, Live Preview & Import `date_mode` UX | Expand Tab 0 of `FormatCellsDialog` with category list (General, Number, Currency, Accounting, Date, Time, Percentage, Fraction, Scientific, Text, Custom), preset list, custom code field, and live `POST /v1/format/preview` display + section-color swatch + syntax warning; initialize dialog from existing cell/row/column custom `number_format`; verify/test `SheetModel` & `CellPaint` section-color rendering (including over explicit `text_color` and on `sheet_styles` defaults); add `date_mode` selector (`Convert to native dates` vs `Keep Excel serial numbers`) to desktop XLSX import dialog (`mainwindow.cpp`); add `number_format_desktop` Qt Test suite + visual capture | `desktop/formatcellsdialog.h`, `desktop/mainwindow.{h,cpp}`, `desktop/sheetmodel.cpp`, `CMakeLists.txt`, `tests/test_number_format_desktop.cpp` |
| **PR 4E** | Qualification, Reference Table, Benchmarks, Corpus & Docs | Build comprehensive `(value, code, expected_text, expected_color)` reference suite covering all built-ins `0–49`, 4-section codes, conditions, colors, accounting, fractions, scientific, elapsed, dates/times, locales, and uninterpreted fallback (`tests/test_number_format_reference.py`); add `tests/qualify_number_formats.py` & `tests/test_number_format_qualification.py` (255-sheet & 16,384-RLE custom-formatted open ≤ 5 s & viewport latency, 64k custom formats XLSX streaming export + staged apply ≤ 300 s & RSS ≤ 256 MiB, direct-SQLite coherence & `SIGKILL` crash safety, independent XML verification); regenerate `excel-fidelity-scorecard.json` (0 `style.number_format` omissions across existing `number-formats.xlsx` / `number-format.ods` & all 26 corpus files, 0 `known_unreported`); update `native-format-v1.md`, `compatibility-v0.md`, `excel-spec-coverage.md`, `implementation-status.md` | `tests/test_number_format_reference.py`, `tests/qualify_number_formats.py`, `tests/test_number_format_qualification.py`, `tests/fixtures/corpus/provenance.json`, `docs/design/evidence/excel-fidelity-4-*.json`, design docs |

---

## 6. Verification & Exit Criteria

- [x] **Reference-table accuracy:** Every case in the `(value, code, expected_text, expected_color)` reference table (`tests/test_number_format_reference.py`) passes, covering ECMA-376 built-ins `0–49`, all 56 indexed palette colors, custom multi-section/conditional/colored codes, fractions, scientific, accounting, dates/times, elapsed `[h]/[m]/[s]`, fractional seconds, locale currency tags, negative-date `####`, and uninterpreted fallback — with zero regressions to existing `TEXT()` formula parity tests.
- [x] **Corpus scorecard:** `corpus_scorecard.py` and `tests/test_corpus.py` (`12/12`) pass with **0 `known_unreported`** and **0 `style.number_format` omissions** across all 26 corpus files (`number-format.ods` now `clean`; `number-formats.xlsx` `0` omitted, `1` `cell.serial_date_converted` in default `native` mode).
- [x] **Round-trip fidelity:** Bounded and streaming XLSX and ODS `import → export → re-import` plus independent XML verification preserve built-in (`0–49` emitted by built-in ID) and custom (`>= 164`) number formats, section colors, uninterpreted codes verbatim, and `date_mode="native"` vs `"serial"` semantics (`tests/test_number_format_interchange.py`, `tests/qualify_number_formats.py`).
- [x] **Engine invariants:** v12 transactional auto-upgrade (never downgraded on Undo), `patch_style` mutual-exclusion rules, `sheet_styles` RLE row/column custom format defaults, Text-format `kind="auto"` entry, `effective_style.text_color` override without mutating stored `style`, bounded + large structural edits, `find(display)` / CSV / chart display consistency, direct-SQLite validation, and `SIGKILL` crash safety all pass.
- [x] **Measured capacity & limits ([excel-fidelity-4-capacity.json](evidence/excel-fidelity-4-capacity.json)):**
  - 255-sheet custom-formatted workbook opens in `0.064 s` median (≤ `5.0 s`), peak RSS `42.94 MiB` (≤ `256 MiB`); max-bounds single-sheet (`16,384` RLE row intervals, `4,096` custom-format palette styles, `256` col intervals) opens in `0.172 s` median, viewport slice `38.57 ms`, peak RSS `49.95 MiB` (≤ `256 MiB`).
  - `64,000` distinct `cellXfs` / `63,999` custom `<numFmt>` XLSX streaming export (`4.434 s`) + staged-apply re-import (`12.087 s`) completes in `16.521 s` total (≤ `300 s`), peak service RSS `184.77 MiB` (≤ `256 MiB`).
- [x] **Desktop verification:** `number_format_desktop` (`7.56 s`) and all `11/11` Qt CTest suites pass with 0 compiler warnings, exercising the Format Cells Number tab (categories, presets, custom code, dirty-flag tracking, debounced live preview with section color, native Date/Text sample extraction, and syntax warning), grid section-color rendering, and XLSX import `date_mode` selection.
- [x] **Full test suites:** Entire Python service suite (`2,648` tests: `2,620` passed, `0` failed, `28` skipped) and all `11/11` Qt CTest suites pass cleanly, with verification ledger recorded in [excel-fidelity-4-verification.txt](evidence/excel-fidelity-4-verification.txt).

---

## 7. Approved Decisions Record (December 7, 2026)

1. **Stored schema shape (R1–R2):** Approved `{"format": "custom", "number_format": "<code>"}` (`1..512` chars, no control chars, mutually exclusive with `decimals`/`grouping`/`currency`, zero DDL, transactional v12 auto-upgrade never downgraded on Undo, uninterpreted codes preserved verbatim).
2. **Section color precedence (R4):** Approved resolving `[Red]` / `[Color 1..56]` via `xlsx_colors.INDEXED_PALETTE` onto `effective_style.text_color` (overriding cell/row/column `text_color`, never mutating stored `style`).
3. **Padding & repeat modifiers (R5):** Approved `_x` → `" "`, `* ` → `" "` in cell display (for readable Accounting formats), other `*x` omitted in display text, while keeping `TEXT()` formula output unchanged.
4. **Built-in alias canonicalization (R3):** Approved preserving exact matches for the 12 existing named aliases while removing old lossy temporal approximations so non-alias built-ins and custom codes import losslessly as `format: "custom"`.
5. **Import `date_mode` (R7):** Approved `date_mode: "native" | "serial"` (default `"native"`) driven by `format_codes` classification, with elapsed-time formats always staying numeric.
