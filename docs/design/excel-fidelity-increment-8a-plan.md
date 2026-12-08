# Excel Fidelity Increment 8a — Formula Reach (Defined Names, Error Literals, Excel Tables & AutoFilter): Design & Implementation Plan

**Status:** Implemented & Qualified (December 8, 2026 — PRs `#174`–`#178` / 8a-A through 8a-E)
**Parent spec:** [excel-fidelity-plan.md](excel-fidelity-plan.md) (§4, §5, §11), [excel-spec-coverage.md](excel-spec-coverage.md)
**Precondition:** Branch from `main` at or after `cab33d5` (Excel Fidelity Increment 4, PR `#173`).

---

## 1. Goal & Scope

Deliver **Increment 8a** of the Excel Fidelity Programme — completing the formula-reach foundation that **Increment 6 (Data Validation)** and **Increment 7 (Conditional Formatting)** depend on — with zero SQLite DDL changes (**Native Format v13**), full v9 stored-calculation coherence (`CALCULATION_VERSION = 10`), bounded + 1M-cell structural maintenance, REST/OpenAPI/SDK/CLI parity, lossless XLSX & ODS round-tripping, and Qt desktop authoring:

1. **Native error-literal cell values (`cells.kind = "error"`)** — Promote the 9 Excel error codes (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`, `#SPILL!`, `#CALC!`) to a first-class stored cell kind in `cells`, matching Excel semantics in `ISERROR`, `ISERR`, `ISNA`, `ERROR.TYPE`, `IFERROR`, `IFNA`, arithmetic propagation, and aggregations while round-tripping cleanly with XLSX `<c t="e">` and ODS error cells.
2. **Defined names usable in formulas (workbook- & sheet-scoped; ranges, constants & expressions)** — Extend existing v6 `dh_relational(kind='name')` records with optional sheet scope (`scope_sheet_id`), expression/constant definitions (`kind: "expression"`, `formula: "=..."`), `hidden`, `comment`, and `base_sheet_id`/`base_row`/`base_col` for relative references. Wire resolution into the formula evaluator (including reference-valued names, relative-reference shifting, and callable `LAMBDA` names), structural edits (bounded + `large_structure.py`), v9 stored-result freshness, XLSX `<definedNames>`, and ODS `<table:named-expressions>`.
3. **Excel tables (`xl/tables`), standalone AutoFilter & structured references (`Table1[Column]`)** — Store Excel tables in `dh_objects(namespace='sheet_table')` (scaling to full 1,048,576-row sheets without `records`'s 10,000-cell cap) and standalone sheet AutoFilters in `dh_objects(namespace='auto_filter')`. Add full ECMA-376 §18.2.3 structured-reference parsing and evaluation (`Table[Col]`, `Table[@Col]`, `[@Col]`, `[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, column ranges `[Col1]:[Col2]`, bare table identifier), integrate with DataHorizon's list sort/filter projections, maintain through bounded + 1M-cell structural edits, and round-trip with XLSX `xl/tables/table*.xml` / `<autoFilter>` and ODS `<table:database-ranges>`.
4. **Formula-admission alignment for already-implemented Phase 0–6 capabilities** — Update [formula_admission.py](../../service/datahorizon/formula_admission.py) and [interchange.py](../../service/datahorizon/interchange.py) (`local_formula`) to admit known defined names, valid structured references, 3D sheet spans (`First:Last!A1:B2`), whole-row/column references (`A:A`, `1:1`), and inline array constants (`{1,2,3}`), all of which the Phase 0–6 formula evaluator already supports.

### Explicit Non-Goals (unchanged from `excel-fidelity-plan.md`)

- **Legacy multi-cell CSE array formulas (`t="array" ref="C1:C3"`) and Excel 365 dynamic-array metadata (`xl/metadata.xml` / `cm` / `XLDAPR`)** — Multi-cell CSE regions require dedicated covered-cell locking so cached cells (`C2:C3`) do not collide with `#SPILL!`; deferred to a focused **Increment 8b** follow-up. `array-data-table.xlsx` therefore remains `degraded` (`formula.array`, `formula.data_table`) in this increment.
- **External workbook links (`[1]Budget!$A$1`) and what-if data tables (`t="dataTable"`)** — Non-goals in [excel-fidelity-plan.md](excel-fidelity-plan.md#L66-L85); remain degraded and reported.
- **Print-area / print-title built-in names (`_xlnm.Print_Area`, `_xlnm.Print_Titles`)** — Print setup is a non-goal; these stay reported under `page_setup` rather than imported as user defined names.
- **Excel table styling themes beyond row-stripe/header visual cues** — `<tableStyleInfo>` attributes (`name`, `showFirstColumn`, `showLastColumn`, `showRowStripes`, `showColumnStripes`) are preserved verbatim for lossless XLSX round-trip; full Excel built-in TableStyle palette rendering (60+ named themes) is not a goal.
- **XML-mapped query tables (`xl/queryTables`), external data connections, and PivotTable sources** — Non-goals; remain reported.
- **Data validation rules (`<dataValidations>`) and conditional formatting (`<conditionalFormatting>`, `dxfs`)** — Deferred to **Increment 6** and **Increment 7** (both unblocked by this increment).
- **Third-party runtime dependencies in `service/`** — Pure Python standard library only (`openpyxl`/`odfpy` remain optional build/verification tools).

---

## 2. Proposed Design Rulings

| # | Area | Proposed Ruling |
|---|---|---|
| **R1** | Native format version & zero DDL | **Format v13, zero DDL change.** Gate all new features at `format_version >= 13`: `cells.kind = 'error'`, extended `dh_relational(kind='name')` v13 fields (or `> 256` names / `> 512` relational objects), and `dh_objects` namespaces `'sheet_table'` and `'auto_filter'`. Auto-upgrade `v1–v12 → v13` transactionally on first managed write of any v13 feature (never downgraded on Undo). Existing v1–v12 workbooks that do not write v13 features stay at their current version — and existing v6 range names immediately become evaluable in formulas without requiring a version bump. |
| **R2** | Error-literal cell kind (`kind = "error"`) | Admit `kind = "error"` in `cells` with canonical uppercase `source` in `CELL_ERRORS` (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`, `#SPILL!`, `#CALC!`). In `typed()` / `kind="auto"`, exact case-insensitive matches of `CELL_ERRORS` parse as `kind="error"` unless effective format is Text (`format == "text"` or `classify_format_code(code) == "text"`), where they stay `text`; leading `'` forces `text`. Evaluating a `kind="error"` cell yields `FormulaError(code, storable=True)` so dependent formulas remain storable in `dh_calc_results`. In `/range`, a literal error cell reports `kind="error"`, `value=None`, `error=code`, `display=code`, `calculation="current"`. In `values` export, literal error cells export as error values (`<c t="e">` in XLSX, error cell in ODS, display string in CSV); formula cells evaluating to errors keep blocking `values` export with `CALCULATION_ERROR`. |
| **R3** | Extended defined-name schema & bounds | Keep `dh_relational(kind='name')` backward-compatible with v6 `{id, name, sheet_id, row1, col1, row2, col2}`. At v13 add optional fields: `scope_sheet_id` (`UUID \| null`; `null`/absent = workbook scope), `kind` (`"range"` default \| `"expression"`), `formula` (required iff `kind == "expression"`, starts with `=`, `<= 8,192` UTF-8 bytes), `base_sheet_id` / `base_row` / `base_col` (optional origin for relative refs in expressions), `hidden` (`bool`, default `false`), and `comment` (`str`, `<= 1,024` UTF-8 chars, no C0 controls). Uniqueness is `(scope_sheet_id or "", name.lower())`. At v13 raise `MAX_NAMES` from `256` → **`1,024`**, `dh_relational` total catalog cap from `512` objects / `8 MiB` → **`2,048` objects / `16 MiB`**, and identifier syntax to Excel-compatible `[A-Za-z_\\][A-Za-z0-9_.\\]{0,254}` (still rejecting A1 addresses, R1C1 `R`/`C`/`R1C1`, `TRUE`/`FALSE`, and built-in function names). |
| **R4** | Defined-name evaluation & precedence | Resolution order inside a formula evaluated on `sheet` at `(row, col)`: (1) lexical `LET`/`LAMBDA` bindings (`env_stack`, innermost first); (2) sheet-scoped defined name on `sheet`; (3) workbook-scoped defined name; (4) bare `sheet_table` name (resolves to `Table[#Data]`); (5) eta-reduced built-in function in callable/argument position; (6) `#NAME?`. `LAMBDA`-valued defined names are directly callable (`=MyFn(x)`). Expression names with relative references shift by `(eval_row - base_row, eval_col - base_col)` (out-of-grid → `#REF!`). Active name evaluations are tracked on a per-evaluator stack (max depth `64`); re-entering an active name raises `#CYCLE!`. Deleting a sheet deletes names scoped to that sheet and breaks workbook-scoped range names targeting it (rewriting deleted-sheet refs in expression names to `#REF!`). |
| **R5** | Sheet tables & standalone AutoFilter storage | Store Excel tables in **`dh_objects(namespace='sheet_table')`** (`id` = table UUID, `sheet_id` = owning sheet UUID) rather than overloading `records` (`10,000`-cell / per-row-UUID cap) or `list` (untyped v3 metadata). Bounds: up to **`256` `sheet_table`s per workbook**, full-grid extent (`1,048,576 × 16,384`), `<= 16,384` columns (`len(columns) == c2 - c1 + 1`), workbook-unique case-insensitive names disjoint from workbook-scoped defined names, non-overlapping per sheet, unique case-insensitive column names per table, `<= 256 KiB` per payload. Store standalone worksheet AutoFilter in **`dh_objects(namespace='auto_filter', id='sheet')`** (at most 1 per sheet, `<= 64` filter columns, disjoint from table-internal `auto_filter`). Both share the existing v10 `2,048`-row / `16 MiB` `dh_objects` budget. |
| **R6** | Structured-reference grammar & semantics | Add AST node `("structured_ref", table_name_or_none, spec_text)` to `formulas/parser.py`, distinguishing `[...]` structured refs from external workbook prefixes (`[1]Sheet1!A1` / `'[Book]Sheet1'!A1`). Support full ECMA-376 §18.2.3 syntax: `Table[Col]`, `Table[@Col]`, `[@Col]` (implicit current table), `[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, combined `[[#Item],[Col1]:[Col2]]`, `[[#Headers]:[#Data],[Col]]`, `[[#Data]:[#Totals],[Col]]`, bare `Table` (= `Table[#Data]`), and `'` escapes (`''`, `'[`, `']`, `'#`, `'@`). Resolve directly to `(sheet_id, r1, c1, r2, c2)` `ReferenceValue` / `RangeValue` (single cell for `@`/`#This Row`). Unknown table → `#NAME?`; missing column, `#Headers` when `header_row=false`, `#Totals` when `totals_row=false`, or empty data region → `#REF!`; `@`/`#This Row` evaluated outside the table's rows → `#VALUE!`. |
| **R7** | Stored calculation freshness (`CALCULATION_VERSION = 10`) | Bump `CALCULATION_VERSION` from `9` → **`10`**. Fold a canonical SHA-256 digest of `dh_relational(kind='name')` and `dh_objects(namespace IN ('sheet_table', 'auto_filter'))` into `sheets_digest(db)` in `calculation_freshness.py` (cost `< 1 ms` at max bounds), guaranteeing that any direct-SQLite edit to names or sheet tables invalidates `dh_calc_results` on open/refresh. In `CollectingCalculator`, statically expand static range names, non-volatile/non-relative expression names, and static structured references into exact cell/rectangle precedents so formulas like `=A2*TaxRate` or `=SUM(Sales[Amount])` remain **fully storable** in `dh_calc_results`. Formulas using volatile/dynamic/relative/lambda/array names or 3D references remain in the session overlay (`session_batch`). Managed mutations (`name_*`, `sheet_table_*`, `auto_filter_*`) invalidate stored results and advance `calculation_generation`. |
| **R8** | Structural edits, table renames & hooks | Maintain extended names, `sheet_table`, and `auto_filter` identically across both bounded (`engine.py`) and 1M-cell (`large_structure.py`) structural operations (`rows_insert`, `rows_delete`, `columns_insert`, `columns_delete`, `sheet_rename`, `sheet_duplicate`, `sheet_delete`). Deleting only a `sheet_table`'s header row (without deleting the full table) rejects with `TABLE_HEADER_CHANGE` (matching `LIST_HEADER_CHANGE`). Renaming a `sheet_table` or one of its columns via `sheet_table_save` atomically rewrites structured references across workbook formulas and expression names. `name_save`/`name_delete` keep firing `on_name_structure`; `sheet_table_*` and `auto_filter_*` are metadata-level structural operations (Undoable in bounded path, cleared with confirmation on large structural edits, firing `on_structure` when an activated handler exists and checking `supports_event` consistently with existing metadata/structure rules). |
| **R9** | XLSX/ODS interchange, `ImportStage` v5 & formula admission | **XLSX:** Bidirectional bounded + streaming support for `<definedNames>`, `xl/tables/table*.xml` + `<tableParts>` + sheet `.rels`, standalone `<autoFilter>`, and `<c t="e">` error cells. Map `<filterColumn>` discrete `<filters>` and `<customFilters>` onto DataHorizon filter criteria; report unsupported OOXML filter types (`top10`, `dynamicFilter`, `colorFilter`, `iconFilter`) as `approximated` under `sheet.auto_filter`. Bump `ImportStage` to **v5** (adding `defined_names` table and `sheet_tables` / `auto_filter` in `sheet_geometry`). **ODS:** Bidirectional bounded + streaming support for `<table:named-expressions>` (workbook & sheet-local), `<table:database-ranges>` (named tables + filter buttons/criteria), and error cells (`calcext:value-type="error"` / error literal). **Formula admission:** Admit known defined names, valid structured refs, 3D refs (both endpoints present), whole-row/col refs, and inline array constants `{...}` in `formula_admission.py` and `interchange.local_formula`. |
| **R10** | Desktop authoring & visual cues | Extend `NameManagerDialog` / `NamesPanel` (`desktop/namemanager.h`) to view, create, and edit workbook- and sheet-scoped names, constant/formula expression names, and comments (removing the "not usable in formulas" disclaimer). Add subtle visual cues in `CellPaint` for `sheet_table` (subtle header band, optional alternating row stripes when no explicit cell/row/col fill applies, filter chevron icon in header cells) and `auto_filter` ranges. Add basic authoring actions: **Insert → Table…** (`TableDialog`: create/edit/rename/delete table, header/totals/AutoFilter/stripes toggles) and **Data → AutoFilter** toggle on selection. Support typing/editing error literals (`#N/A`, `#DIV/0!`, etc.) directly in `SheetModel` and formula bar. |

---

## 3. Native Format v13 Specification

All storage remains plain SQLite + UTF-8 JSON with **zero DDL changes**, no triggers, no virtual tables, and no SQLite callbacks. Direct SQLite access stays completely independent of Python.

### 3.1 Native Error-Literal Cells (`cells.kind = 'error'`)

- **Allowed `source` values:** Exact uppercase members of `CELL_ERRORS`:
  `#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`, `#SPILL!`, `#CALC!`.
- **Open & recovery validation (`engine.py`, `recovery.py`):**
  - Include `'error'` in the single-pass `cells` validation query.
  - Reject `kind = 'error'` on `format_version < 13` with `FORMAT_VERSION` (`409`).
  - Reject `kind = 'error'` with `source not in CELL_ERRORS` with `INVALID_FORMAT` (`409`).
- **Auto-upgrade:** Any managed write storing `kind = 'error'` upgrades `dh_meta.format_version` to `MAX(format_version, 13)` in the same transaction; Undo never downgrades `format_version`.

### 3.2 Extended Defined Names (`dh_relational(kind = 'name')`)

Existing v6 range-name payloads remain valid with zero changes:
```json
{
  "id": "<canonical-lowercase-uuid>",
  "name": "Net",
  "sheet_id": "<sheet-uuid>",
  "row1": 1, "col1": 2, "row2": 1, "col2": 2
}
```

Additive v13 fields (any presence requires `format_version >= 13`):

| Field | Type & Bounds | Notes |
|---|---|---|
| `kind` | `"range"` (default if absent) \| `"expression"` | `"range"` uses `sheet_id`/`row1..col2` (nullable when broken); `"expression"` requires `formula` and omits/nulls `row1..col2`. |
| `scope_sheet_id` | `UUID \| null` | Absent or `null` = workbook scope; UUID of an existing sheet = sheet-local scope. |
| `formula` | UTF-8 `str`, `2..8192` bytes, starts with `=` | Present iff `kind == "expression"`. Must tokenize via `formula_refs.scan` or parse via `Parser` (unevaluable formulas still allowed verbatim on degraded import, matching cell formula degradation). |
| `base_sheet_id` | `UUID \| null` | Optional on `"expression"`; sheet context for unqualified refs when workbook-scoped. |
| `base_row` / `base_col` | `int` (`1..MAX_ROWS` / `1..MAX_COLS`) | Optional origin for relative-reference shifting in `"expression"` names (default `1, 1`). |
| `hidden` | `bool` (default `false`) | Preserves OOXML `hidden="1"`. |
| `comment` | UTF-8 `str`, `0..1024` chars, no C0 controls | Preserves OOXML `comment="..."`. |

**Validation & bounds (`names.py`, `relational.py`):**
- At `format_version < 13`: `MAX_NAMES = 256`, `dh_relational` max `512` objects / `8 MiB`, strict v6 field set and 64-char ASCII identifier regex.
- At `format_version >= 13`: `MAX_NAMES = 1_024`, `dh_relational` max `2_048` objects / `16 MiB`, identifier up to `255` UTF-8 chars (`[A-Za-z_\\][A-Za-z0-9_.\\]{0,254}`), `scope_sheet_id` (when non-null) must reference an existing `sheets.id`, uniqueness enforced on `(scope_sheet_id or "", name.lower())`, and workbook-scoped names cannot collide case-insensitively with any `sheet_table` name.

### 3.3 Native Sheet Tables (`dh_objects(namespace = 'sheet_table')`)

One `dh_objects` row per Excel table: `namespace = 'sheet_table'`, `sheet_id = <owning sheet UUID>`, `id = <table UUID>`.

```json
{
  "id": "<canonical-lowercase-uuid>",
  "name": "Sales",
  "r1": 1, "c1": 1, "r2": 3, "c2": 2,
  "header_row": true,
  "totals_row": false,
  "columns": [
    {"name": "Item", "totals_function": null, "totals_formula": null, "calculated_formula": null},
    {"name": "Amount", "totals_function": null, "totals_formula": null, "calculated_formula": null}
  ],
  "auto_filter": true,
  "filters": [],
  "style": {
    "name": "TableStyleMedium2",
    "show_first_column": false,
    "show_last_column": false,
    "show_row_stripes": true,
    "show_column_stripes": false
  }
}
```

**Validation & bounds (`sheet_tables.py`):**
- Requires `format_version >= 13` (rejected on `< v13` with `INVALID_FORMAT`).
- Max `256` `sheet_table` objects per workbook; payload `<= 256 KiB`.
- `name`: valid table identifier (`1..255` chars, same rules as v13 defined names), unique case-insensitively across all `sheet_table`s and all workbook-scoped defined names.
- `1 <= r1 <= r2 <= MAX_ROWS`, `1 <= c1 <= c2 <= MAX_COLS`; `r2 - r1 + 1 >= int(header_row) + int(totals_row)`.
- No two `sheet_table`s on the same sheet may overlap.
- `columns`: list of length `c2 - c1 + 1`, each `name` `1..255` non-empty printable chars (no C0 controls), unique case-insensitively within the table.
  - `totals_function`: `null` or one of Excel's 9 built-ins (`average`, `count`, `countNums`, `max`, `min`, `stdDev`, `sum`, `var`, `custom`).
  - `totals_formula` / `calculated_formula`: `null` or `str` (`<= 8,192` bytes, starts with `=`).
- `filters`: up to `64` filter criteria objects using the exact `metadata.list_spec` filter schema (`col` within `c1..c2`, `op`, `value`, optional `value_kind`).
- `style`: optional dict with `name` (`<= 64` printable chars) and 4 booleans.

### 3.4 Standalone Sheet AutoFilter (`dh_objects(namespace = 'auto_filter')`)

At most one row per sheet: `namespace = 'auto_filter'`, `sheet_id = <sheet UUID>`, `id = 'sheet'`.

```json
{
  "r1": 1, "c1": 1, "r2": 100, "c2": 6,
  "filters": [
    {"col": 2, "op": ">", "value": 10}
  ]
}
```

- Requires `format_version >= 13`; payload `<= 64 KiB`; up to `64` filter criteria with `col` in `c1..c2`; valid full-grid rectangle (`r2 >= r1`).

---

## 4. Behavioral Contracts Across Engine, Calculation & Clients

### 4.1 Structured References & Defined Names in the Formula Engine

- **Parser (`service/datahorizon/formulas/parser.py`):**
  - Tokenize structured references cleanly:
    - `Identifier[...]` (with balanced brackets and `'` escaping) → `("structured_ref", identifier, inner_spec)` — only when NOT followed by `!` (ruling out external workbook refs).
    - Bare `[...]` → `("structured_ref", None, inner_spec)` when NOT followed by an unquoted sheet name + `!`.
  - Allow `\` and `.` in v13 name tokens (matching existing `[A-Za-z_][A-Za-z_0-9.]*` extended for `\`).
  - Preserve `track_spans=True` offsets on `("name", ...)` and `("structured_ref", ...)` so `formula_admission.py`, `formula_refs.py`, and formula renaming can locate exact spans.
- **Evaluator (`service/datahorizon/formulas/evaluator.py`):**
  - Accept optional `resolve_name(ident, sheet)` and `resolve_table(table_name_or_none, sheet, current_cell)` callbacks on `Calculator.__init__` (default `None` so isolated unit tests keep working without a workbook!).
  - **`resolve_areas(node, sheet)`:** handles `("name", ident)` (when it resolves to a `ReferenceValue` / `RangeValue` / single cell) and `("structured_ref", ...)` so range-accepting functions (`SUM`, `XLOOKUP`, `INDEX`, `OFFSET`, `ROWS`, `COLUMNS`, `COUNTA`, `COUNTIFS`, `SUBTOTAL`, etc.) and range operators (`:`, ` `, `,`) work seamlessly!
  - **Scalar vs range dereferencing:**
    - A single-cell defined name (`Net = Names!$B$1`) used in `=Net*TaxRate` dereferences to its scalar value (`200 * 0.2 = 40`).
    - A multi-cell range name (`Rates = Sheet1!$B$1:$B$3`) used inside an array-aware expression (`=Rates*2`) broadcasts/spills cleanly via `value_to_array` (matching Excel 365 dynamic arrays!), and inside `SUM(Rates)` streams via `resolve_areas`.
    - An `@` implicit intersection on a range name or structured reference (`=@Sales[Amount]`) applies standard implicit intersection at `current_cell`.
    - `Sales[@Amount]` / `[@Amount]` resolves directly to the single cell `(table.sheet_id, current_row, col)` when `current_row` is inside the table's data rows (or header/totals row as appropriate; `#VALUE!` outside the table's row span).
- **Reference scanner & rewriter (`service/datahorizon/formula_refs.py`, `formulas/refs.py`):**
  - Add `rename_structured_refs(source, old_table, new_table, col_map)` helper to atomically rewrite structured references when a table or column is renamed via `sheet_table_save` (respecting `'` escaping and case-insensitive matching).
  - Add `rewrite_name_references(source, sheet_id, ...)` helper to maintain A1 references inside `kind="expression"` defined names on structural edits and sheet renames/deletes/duplicates.

### 4.2 Calculation Store (`CALCULATION_VERSION = 10`) & Freshness

- **`calculation_freshness.py`:**
  - Bump `CALCULATION_VERSION = 10`.
  - Add `"error"` to `_KNOWN_KINDS`.
  - Extend `sheets_digest(db)` to mix in a deterministic SHA-256 over:
    1. `SELECT id, name FROM sheets ORDER BY id` (existing)
    2. When `format_version >= 6`: `SELECT id, payload FROM dh_relational WHERE kind='name' ORDER BY id`
    3. When `format_version >= 13`: `SELECT namespace, sheet_id, id, payload FROM dh_objects WHERE namespace IN ('sheet_table', 'auto_filter') ORDER BY namespace, sheet_id, id`
  - Measured overhead at max bounds (`1,024` names + `256` tables): `< 1 ms` on open/refresh.
- **`calculation_results.py` (`CollectingCalculator`):**
  - When analyzing a formula AST:
    - For `("name", ident)`: if `ident` is not in lexical `env`, resolve the name definition via `resolve_name`:
      - Broken or unknown name → storable (`#REF!` / `#NAME?`, invalidated if names change via `sheets_digest` / managed `name_save`).
      - Static range name → add its `(sheet_id, r1, c1, r2, c2)` directly to `targets` (**storable!**).
      - Pure expression name (no relative refs, no volatiles, no dynamic precedents, no `LAMBDA`/arrays/3D refs) → recursively inspect its AST (cycle-guarded) and collect its precedent rectangles (**storable!**).
      - Volatile, dynamic-precedent, relative-ref, `LAMBDA`, array, or 3D expression name → mark `clock` or `volatile` (**session overlay**).
    - For `("structured_ref", table_name, spec)`: resolve to static `(sheet_id, r1, c1, r2, c2)` rectangle and add to `targets` (**storable!**).
    - For `("ref", ...)` / `("range", ...)` with 3D sheet span → remains `unsafe = True` (**session overlay**, already handled cleanly by `calculation_results.py`).
  - Reading a `kind="error"` cell produces `FormulaError(code, storable=True)` → dependent formulas remain storable!
- **Managed invalidation (`engine.py`):**
  - Any committed `name_save`, `name_delete`, `sheet_table_save`, `sheet_table_delete`, `auto_filter_set`, or `auto_filter_clear` updates `sheets_digest`, clears stored calculation results (or marks affected roots), and bumps `calculation_generation` so open clients and background workers recompute cleanly.

### 4.3 Structural Edits, Copy/Paste, Fill, Sort, Undo & Hooks

| Operation | Error Literals | Extended Defined Names | Sheet Tables & AutoFilter |
|---|---|---|---|
| **`edit` / `paste` / `cut` / `fill`** | Carries `kind="error"` in `all` & `values` modes; `kind="auto"` respects Text format override | Unaffected; formula copy/fill shifts A1 refs while keeping defined-name identifiers intact | Structured refs keep table/column tokens across copy/fill (`[@Col]` automatically targets destination row!) |
| **`rows_insert` / `rows_delete` / `columns_*`** (bounded & `large_structure.py`) | Moves/deletes with cells | Range names adjust/break; expression names rewrite embedded A1 refs | Rectangles shift/grow/shrink; column insert adds column entry; column delete removes entry & shifts filter `col`; deleting all rows/cols deletes object; deleting only header row rejects with `TABLE_HEADER_CHANGE` |
| **`sheet_rename`** | Unaffected | Sheet-qualified refs in expression names rewrite; range names reference `sheet_id` directly | `sheet_id`-keyed; formulas referencing table stay valid |
| **`sheet_duplicate`** | Copied with cells | Sheet-scoped names copied onto new sheet (same-sheet refs retargeted) | Tables copied with unique names (`Sales_2`, same-sheet structured refs rewritten); `auto_filter` copied |
| **`sheet_delete`** | Deleted with sheet | Sheet-scoped names deleted; workbook-scoped range names broken; expression-name refs rewritten to `#REF!` | Tables & `auto_filter` on deleted sheet removed |
| **`sort` (declared list / table)** | Error cells sort after booleans (matching Excel sort order: numbers < text < booleans < errors < blanks) | Unaffected | Table `filters` & `columns` preserved; `list_rows` / `list_edit` can target a `sheet_table` or `auto_filter` directly |
| **Undo / Redo** | Full undo; never downgrades `format_version` | Full undo of `name_save`/`name_delete` (including v13 fields) | Full undo of `sheet_table_*` and `auto_filter_*` (including formula rewrites on rename); cleared on large structural edits with confirmation |
| **Hooks** | Normal `on_change` | `on_name_structure` (existing) | `on_structure` opt-in gate (consistent with structural metadata mutations; no per-cell `on_change` for metadata-only table/filter mutations) |
| **Direct SQLite access** | Plain `kind='error'` in `cells`; invalid error strings rejected on open/recovery | Plain JSON in `dh_relational`; corrupt payloads rejected on open; external edits flip `sheets_digest` | Plain JSON in `dh_objects`; overlapping tables or mismatched column counts rejected on open; external edits flip `sheets_digest` |

### 4.4 REST, OpenAPI, Python SDK & Managed CLI Contracts

1. **Extended Names API (`names_api.py`, `names.py`, `service.py`):**
   - `name_save` action accepts existing fields (`name`, `reference`, `name_id`, `sheet`) plus optional v13 fields: `kind` (`"range" | "expression"`), `formula`, `scope_sheet` (sheet name or ID; `null`/omitted = workbook scope), `hidden`, `comment`, `base_sheet`, `base_row`, `base_col`.
   - `WorkbookName` schema adds `kind`, `scope_sheet_id`, `scope_sheet`, `formula`, `hidden`, `comment` (preserving every existing v6 field for backward compatibility!).
   - `NamesReadRequest` supports optional `scope_sheet` and `include_hidden` (default `true` for API inspection).
2. **New Sheet Tables & AutoFilter API (`sheet_tables_api.py`, `sheet_tables.py`, `service.py`):**
   - `POST /v1/workbooks/{id}/sheet-tables` — read all `sheet_table`s and `auto_filter`s (optional `sheet` filter, requires `expected_state`).
   - Operations on `POST /v1/workbooks/{id}/operations`:
     - `sheet_table_save`: create or update (`table_id` optional for update/rename, `sheet`, `name`, `r1`, `c1`, `r2`, `c2`, `header_row`, `totals_row`, `columns`, `auto_filter`, `filters`, `style`). On create, omitting `columns` auto-derives names from header cells (falling back to `Column1`, `Column2`, …).
     - `sheet_table_delete`: delete by `table_id` (or `name`).
     - `auto_filter_set`: set or update standalone sheet AutoFilter (`sheet`, `r1`, `c1`, `r2`, `c2`, `filters`).
     - `auto_filter_clear`: remove standalone sheet AutoFilter on `sheet`.
   - Extend `list_rows` / `list_edit` (`POST /v1/workbooks/{id}/lists/rows` etc.) to accept optional `table_id` / `auto_filter: true` so clients can filter/sort an imported Excel table or AutoFilter directly without duplicating its coordinates.
3. **Capabilities (`GET /v1/capabilities`):**
   - `format_version: 13`, `supported_format_versions: [1..13]`, `error_literal_cells: true`, `formula_defined_names: true`, `sheet_scoped_names: true`, `expression_names: true`, `sheet_tables: true`, `structured_references: true`, `auto_filter: true`, `max_names: 1024`, `max_sheet_tables: 256`.
4. **Python SDK (`client.py`) & Managed CLI (`cli.py`):**
   - SDK: extend `save_name(...)` with `kind`, `formula`, `scope_sheet`, `hidden`, `comment`; add `sheet_tables(sheet=None)`, `save_sheet_table(...)`, `delete_sheet_table(table_id)`, `set_auto_filter(...)`, `clear_auto_filter(sheet)`.
   - CLI: extend `name-save` with `--kind`, `--formula`, `--scope-sheet`, `--hidden`, `--comment`; add `sheet-tables`, `sheet-table-save`, `sheet-table-delete`, `auto-filter-set`, `auto-filter-clear`.

### 4.5 XLSX & ODS Interchange (`ImportStage` v5)

- **XLSX (`interchange.py`, `xlsx_stream.py`, `xlsx_tables.py` [new], `xlsx_features.py`, `import_stage.py`):**
  - Extract dedicated helper `service/datahorizon/xlsx_tables.py` (keeping `interchange.py` & `xlsx_stream.py` clean per `excel-fidelity-plan.md` §13) for parsing and writing `xl/tables/table*.xml`, `<definedNames>`, and `<autoFilter>`.
  - **Import (bounded & streaming):**
    - `<definedNames>/<definedName>`: resolve `localSheetId` → sheet index; classify pure single-sheet A1 cell/range targets (`Sheet!$B$1`, `'My Sheet'!$A$1:$C$5`) as `kind="range"` and constants/formulas/unions (`5`, `Sheet!$A$1,Sheet!$B$2`, `OFFSET(...)`) as `kind="expression"` (prefixing `=`). Skip `_xlnm.Print_Area` / `_xlnm.Print_Titles` (keep reporting under `page_setup`) and `_xlnm._FilterDatabase` (paired with `autoFilter`). Report invalid/over-cap (>1,024) names under `workbook.feature` `defined_names` (`omitted`).
    - `<tableParts>/<tablePart r:id="..."/>` → follow sheet `.rels` → `xl/tables/table*.xml` (enforcing package byte/element security limits and XXE/DTD rejection): build `sheet_table` with `columns`, `header_row`, `totals_row`, `auto_filter`, mapped `filters`, and `style`. Report unsupported filter types (`top10`, `dynamicFilter`, `colorFilter`, `iconFilter`) as `approximated` under `sheet.auto_filter`; report over-cap/overlapping/unreadable tables under `sheet.feature` `excel_tables`.
    - Standalone `<autoFilter ref="...">`: map onto `dh_objects(namespace='auto_filter')` with discrete `<filters>` (`=` / multi-value) and `<customFilters>` (`=`, `<>`, `<`, `<=`, `>`, `>=`, wildcard `*text*` → `contains`); report unsupported filter constructs (`approximated`).
    - `<c t="e"><v>#DIV/0!</v></c>` (without `<f>`): import as native `kind="error"` (**0 report entries**). Unrecognized error tokens degrade to text with `cell.error_value` (`converted`).
    - `ImportStage` v5: add `defined_names` table + `sheet_tables` / `auto_filter` in `sheet_geometry` (or dedicated `sheet_tables` table), update `digest()`, `has_v13_features()`, and atomic staged apply (including additional-sheets import with name/table collision disambiguation + report entry when importing into a non-empty workbook!).
  - **Export (bounded & streaming):**
    - Write `<definedNames>` (workbook & sheet-scoped with `localSheetId`, `hidden`, `comment`), `xl/tables/tableN.xml` + `<tableParts>` + sheet `.rels` + `[Content_Types].xml`, standalone `<autoFilter>`, and `<c t="e"><v>...</v></c>`.
    - Update `local_formula` so selection-scope export still enforces strict boundary checks (rejecting defined names or structured references pointing outside the exported rectangle), while whole-workbook export writes them cleanly.
- **ODS (`ods.py`, `ods_stream.py`, `ods_features.py`):**
  - **Import:** `<table:named-expressions>` (`<table:named-range>`, `<table:named-expression>`) at workbook and sheet scope → native defined names (translating ODF `[.A$1:.B$2]` ↔ native `Sheet!$A$1:$B$2`); `<table:database-ranges>/<table:database-range>` → `sheet_table` (named non-anonymous ranges) or `auto_filter` (when filter buttons/criteria present, mapping `<table:filter-condition>`); error cells (`calcext:value-type="error"` or standalone error literal) → native `kind="error"`.
  - **Export:** Native defined names → `<table:named-expressions>` (workbook & per-sheet); `sheet_table` & `auto_filter` → `<table:database-ranges>`; `kind="error"` cells → `office:value-type="string" calcext:value-type="error"` with `<text:p>#...</text:p>` (and report structured-reference formula limitations on ODS export cleanly if OpenFormula lacks an exact equivalent, or translate table structured references to equivalent A1 references with an `approximated` report entry so ODS formulas still evaluate in LibreOffice!).

---

## 5. Pull Request Split & Execution Plan

| PR | Group | Scope & Key Deliverables | Key Files |
|---|---|---|---|
| **PR 8a-A** | Native Format v13 Engine, Evaluator & `CALCULATION_VERSION = 10` | Add `kind="error"` (`CELL_ERRORS`, `typed()`, `engine.py`, `recovery.py`, sort ordering); extend `names.py` & `relational.py` for v13 sheet-scoped/expression/hidden/comment names (`MAX_NAMES = 1,024`, `2,048` relational objects); create `service/datahorizon/sheet_tables.py` (`sheet_table` & `auto_filter` validation, CRUD, structured-ref resolution & rename rewriter); extend `formulas/parser.py`, `formulas/evaluator.py`, and `formula_refs.py` for defined-name evaluation, `LAMBDA` names, relative-ref shifting, cycle detection, and structured references; wire bounded (`engine.py`) + 1M-cell (`large_structure.py`) structural maintenance; bump `CALCULATION_VERSION = 10`, fold names + tables into `sheets_digest(db)` (`calculation_freshness.py`), and expand static names/structured refs into storable precedents in `calculation_results.py`; comprehensive unit & engine invariant tests | `service/datahorizon/engine.py`, `names.py`, `relational.py`, `sheet_tables.py`, `formulas/parser.py`, `formulas/evaluator.py`, `formula_refs.py`, `large_structure.py`, `calculation_freshness.py`, `calculation_results.py`, `tests/test_error_literals.py`, `tests/test_formula_names.py`, `tests/test_sheet_tables.py`, `tests/test_calculation_freshness.py` |
| **PR 8a-B** | REST, OpenAPI, Python SDK & Managed CLI | Extend `names_api.py` for v13 name fields; create `service/datahorizon/sheet_tables_api.py` (`POST /v1/workbooks/{id}/sheet-tables`, `sheet_table_save`, `sheet_table_delete`, `auto_filter_set`, `auto_filter_clear`, `list_rows`/`list_edit` table/filter integration); update `service.py` routes & `CAPABILITIES` (`format_version: 13`, capabilities flags); extend `client.py` (SDK) and `cli.py` (CLI); OpenAPI schema validation & REST/SDK/CLI parity tests | `service/datahorizon/names_api.py`, `sheet_tables_api.py`, `service.py`, `client.py`, `cli.py`, `tests/test_formula_reach_api.py` |
| **PR 8a-C** | XLSX & ODS Interchange (`ImportStage` v5) & Formula Admission | Create `service/datahorizon/xlsx_tables.py` for `<definedNames>`, `xl/tables/table*.xml`, and `<autoFilter>` parsing/writing; wire error-literal cells, defined names, Excel tables, and AutoFilter into `interchange.py`, `xlsx_stream.py`, `xlsx_features.py`, `ods.py`, `ods_stream.py`, `ods_features.py`, and `import_stage.py` (`VERSION = 5`); update `formula_admission.py` and `interchange.local_formula` (admit known names, valid structured refs, 3D refs, whole-row/col refs, inline array constants); bounded + streaming XLSX/ODS round-trip, additional-sheets collision, and degradation tests | `service/datahorizon/xlsx_tables.py`, `interchange.py`, `xlsx_stream.py`, `xlsx_features.py`, `ods.py`, `ods_stream.py`, `ods_features.py`, `import_stage.py`, `formula_admission.py`, `tests/test_formula_reach_interchange.py`, `tests/test_xlsx_degrade.py` |
| **PR 8a-D** | Qt Desktop Name Manager, Sheet Tables, AutoFilter & Error Cells | Expand `desktop/namemanager.h` (`NamesPanel` + `NameManagerDialog`) for workbook/sheet scope, range/expression definitions, comments, and live formula use; add `desktop/sheettables.{h,cpp}` (`TableDialog` + table/filter state index on `SheetModel`); paint subtle table header band, alternating row stripes, and AutoFilter chevrons in `desktop/cellpaint.cpp`; wire **Insert → Table…**, **Data → AutoFilter**, and `kind="error"` entry/display in `desktop/mainwindow.{h,cpp}` and `desktop/sheetmodel.cpp`; add `formula_reach_desktop` Qt Test suite | `desktop/namemanager.h`, `desktop/sheettables.{h,cpp}`, `desktop/cellpaint.{h,cpp}`, `desktop/sheetmodel.{h,cpp}`, `desktop/mainwindow.{h,cpp}`, `CMakeLists.txt`, `tests/test_formula_reach_desktop.cpp` |
| **PR 8a-E** | Qualification, Benchmarks, Corpus Scorecard & Docs | Add `tests/qualify_formula_reach.py` & `tests/test_formula_reach_qualification.py` (1,024-name + 256-table open `<= 5.0 s` & RSS `<= 256 MiB`, 100k-row Excel table with structured-ref & named-constant formulas open/recalc/XLSX streaming round-trip `<= 300 s`, 1M-cell `large_structure.py` row/col shift with names & tables, direct-SQLite freshness coherence & `SIGKILL` crash safety, independent XML verification); add ODS corpus fixture(s) for defined names + database ranges + error cells if needed; regenerate `excel-fidelity-scorecard.json` (`defined-names.xlsx`, `error-cells.xlsx`, and `excel-table.xlsx` move to `clean`, `external-3d-references.xlsx` drops `formula.unsupported_reference`, `0` `known_unreported`); update `native-format-v1.md`, `compatibility-v0.md`, `excel-spec-coverage.md`, `implementation-status.md`, and `README.md` | `tests/qualify_formula_reach.py`, `tests/test_formula_reach_qualification.py`, `tests/fixtures/corpus/provenance.json`, `docs/design/evidence/excel-fidelity-8a-*.json`, design docs |

---

## 6. Verification & Exit Criteria

- [x] **Corpus scorecard:** `corpus_scorecard.py --check` and `tests/test_corpus.py` pass with **`0` `known_unreported`**, and **`defined-names.xlsx`**, **`error-cells.xlsx`**, **`excel-table.xlsx`**, and **`formula-reach.ods`** are **`clean`** in `formulas` and `mixed` modes (and `external-3d-references.xlsx` evaluates `=SUM(First:Last!A1)` cleanly, leaving only its non-goal `external_references` entries).
- [x] **Formula accuracy:** Evaluated results match Excel cached values across all defined-name shapes (workbook/sheet scope, shadowing, range/constant/formula/relative/`LAMBDA`, cycles), all 9 error-literal kinds (`ISERROR`, `ISNA`, `ERROR.TYPE`, `IFERROR`, propagation), and all ECMA-376 structured-reference forms (`Table[Col]`, `Table[@Col]`, `[@Col]`, `[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, column spans, escaped column names).
- [x] **Round-trip fidelity:** Bounded and streaming XLSX and ODS `import → export → re-import` plus independent stdlib XML inspection preserve error-literal cells, workbook/sheet-scoped range & expression names, `sheet_table` definitions (columns, headers/totals, styles, AutoFilter), and standalone `auto_filter` with `0` unexpected report entries.
- [x] **Engine & calculation invariants:** Zero-DDL v13 transactional auto-upgrade (never downgraded on Undo), `CALCULATION_VERSION = 10` stored-result reuse for formulas referencing static names and structured refs, direct-SQLite edit detection via `sheets_digest` (no stale cached results), bounded + 1M-cell `large_structure.py` maintenance, table/column rename reference rewriting, `on_name_structure`/`on_structure` hook rollback, and `SIGKILL` crash safety all pass.
- [x] **Measured capacity & limits ([`docs/design/evidence/excel-fidelity-8a-capacity.json`](evidence/excel-fidelity-8a-capacity.json)):**
  - Max-bounds catalog (`1,024` defined names + `256` sheet tables across 255 sheets): open `0.180 s` median (max `0.200 s`, `<= 5.0 s`), peak service RSS `46.48 MiB` (`<= 256 MiB`).
  - 100,000-row Excel table with structured-reference and named-constant formulas: open `2.867 s` (`<= 5.0 s`), edit acknowledgement `9.84 ms` (`<= 100 ms`), XLSX streaming export + staged-apply re-import `77.813 s` (`27.822 s` export + `49.991 s` re-import, `<= 300 s`), peak service RSS `70.47 MiB` (`<= 256 MiB`).
  - 1,000,000-cell sheet with `sheet_table` and defined names under `large_structure.py` `rows_insert` (`38.520 s`) / `rows_delete` (`36.488 s`), peak RSS `57.73 MiB`, with exact coordinate & reference adjustments.
- [x] **Desktop verification:** New `formula_reach_desktop` CTest suite and all existing Qt CTest suites (`12/12`) pass with `0` compiler warnings, exercising the extended Name Manager, Insert Table / AutoFilter authoring, subtle table rendering, and error-literal editing.
- [x] **Full test suites:** Entire Python service suite and all Qt CTest suites pass with `0` failures, recorded in [`docs/design/evidence/excel-fidelity-8a-verification.txt`](evidence/excel-fidelity-8a-verification.txt).
