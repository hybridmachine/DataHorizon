# Excel Fidelity Increment 5 — Cell Attachments (Hyperlinks, Comments & Rich Text): Design & Implementation Plan

**Status:** Implemented & Qualified (December 10, 2026 — local stacked branches excel-fidelity-5a through 5e)
**Parent spec:** [excel-fidelity-plan.md](excel-fidelity-plan.md) (§4, §5, §10), [excel-spec-coverage.md](excel-spec-coverage.md)
**Precondition:** Branch from `main` at or after `c166207` (Excel Fidelity Increment 8a + Windows build & docs remediation, PRs `#174`–`#182`).

---

## 1. Goal & Scope

Deliver **Increment 5** of the Excel Fidelity Programme — adding native per-cell attachments (**hyperlinks**, **comments / threaded comments**, and **rich-text runs**) in a dedicated plain-SQLite table (**Native Format v14**), with zero impact on plain cell reads, direct SQLite access, or v9 stored calculation freshness, full bounded + 1M-cell structural maintenance, selection-scope + whole-workbook XLSX/ODS round-tripping (`ImportStage` v6), REST/OpenAPI/SDK/CLI parity, and Qt desktop rendering and authoring:

1. **Native Hyperlinks (`kind = "hyperlink"`):** Per-cell hyperlink metadata supporting external web URLs (`http`/`https`), email links (`mailto`), internal workbook locations (`Sheet2!A1`, `'My Sheet'!B2:D5`, or defined names — rewritten on sheet rename and structural edits), and stored-only `file`/UNC targets (preserved faithfully on round-trip, never launched), plus optional `display` text and `tooltip`.
2. **Native Comment Threads (`kind = "comment"`):** Unified per-cell comment threads (`resolved` flag + ordered `entries` carrying stable `id`, `author`, `created_at`, `updated_at`, and plain `text`). Imports both Excel legacy notes (`xl/comments*.xml`) and Excel 365 threaded comments (`xl/threadedComments/threadedComment*.xml` + `xl/persons/person.xml`, deduplicating Excel's synthetic `[Threaded comment]` legacy fallback) as well as ODF `<office:annotation>`. Rich formatting inside comments is flattened to plain text and reported once per sheet as `approximated`.
3. **Native Rich-Text Runs (`kind = "rich_text"`):** Sorted, non-overlapping half-open `[start, end)` Unicode codepoint spans carrying v11 character-level font properties (`font_family`, `font_size`, `bold`, `italic`, `underline`, `strike`, `text_color`, `vert_align`) stored alongside plain text in `cells.source`, so SQL queries, formulas, search, and `dh_calc_*` continue to see plain text untouched. Rendered in the Qt grid via `QTextLayout`; managed text edits drop runs (with an explicit warning in the desktop), and direct SQLite edits to `cells.source` never break opening.
4. **Full Vertical Slice Across Clients & Interchange:** Dedicated attachment operations + paginated listing endpoint (`POST /v1/workbooks/{id}/attachments`), bounded `/range` inline attachment delivery (including blank cells carrying comments/hyperlinks and bounded `preview=True` summaries), selection-scope + bounded + streaming XLSX/ODS round-trip (`ImportStage` v6), and Qt desktop rendering + authoring (Ctrl/Cmd+Click + context menu for links with external confirmation dialog, corner triangle indicator + tooltip + **Comments** side panel, and rich-text edit guard).

### Explicit Non-Goals (confirmed with owner & `excel-fidelity-plan.md`)

- **Phonetic guides (`rPh` / `ph`, East Asian ruby furigana):** Explicitly kept out of scope (**Owner ruling, Dec 9, 2026**). Phonetic text continues to be excluded from plain cell strings and reported under `sheet.feature` / `workbook.feature` `phonetic` (`omitted`).
- **In-grid rich-text editing:** Editing individual character spans inside a cell is not in this increment ([excel-fidelity-plan.md](excel-fidelity-plan.md) §10). Editing a rich-text cell's text drops its runs with a clear warning; API/SDK/CLI still provide `rich_text_set` and `rich_text_clear` for programmatic authoring and testing.
- **Rich formatting inside comments, comment mentions (`<mentions>`), and comment box geometry/colors (VML styling):** Flattened to plain text and reported as `approximated`; minimal valid VML is emitted on XLSX export solely so Excel displays legacy comment notes properly.
- **Opening local `file://` / UNC hyperlink targets or unsafe URI schemes (`javascript:`, `data:`, `vbscript:`, etc.):** `file`/UNC targets are stored and round-tripped verbatim but **never** launched from the desktop; unsafe schemes are rejected on managed authoring and omitted/reported on import.
- **Rich values / cell data types (`vm`, pictures in cells), drawings, shapes, data validation (Increment 6), conditional formatting (Increment 7), and legacy CSE/dynamic-array interchange (Increment 8b):** Out of scope; remain owned by their respective increments or non-goals.
- **Third-party runtime dependencies in `service/`:** Pure Python standard library only (`openpyxl`/`odfpy` remain optional build/verification tools).

---

## 2. Design Rulings

| # | Area | Ruling |
|---|---|---|
| **R1** | Native format v14 & SQLite DDL | **Format v14 adds one plain SQLite table: `dh_cell_attachments`.** Keyed by `PRIMARY KEY(sheet_id, row, col, kind) WITHOUT ROWID` with `REFERENCES sheets(id) ON DELETE CASCADE`, `CHECK` constraints on `row`, `col`, and `kind IN ('hyperlink', 'comment', 'rich_text')`, no triggers, no virtual tables, no secondary indexes, and no Python callbacks. New workbooks keep starting at v9; `Workbook.ensure_v14()` transactionally upgrades `v1–v13 → v14` (creating `dh_cell_attachments` and setting `format_version = 14`) on first write of any attachment. Undo never downgrades `format_version`. Workbooks `< v14` must not contain `dh_cell_attachments` (enforced by `relational.validate_schema`, mirroring `dh_calc_*` at v9). |
| **R2** | Bounds & opening validation | **Measured, enforceable workbook/sheet bounds:** Per-attachment payload `<= 64 KiB` UTF-8 JSON; up to `65,536` attachments per sheet; up to `100,000` attachments per workbook; total attachment payload bytes `<= 32 MiB` per workbook (final ceilings validated in PR 5E against the `<= 5.0 s` open and `<= 256 MiB` RSS budgets). Single-pass SQL + JSON validation on open when `format_version >= 14` within the 5-second opening budget, checking integer coordinate bounds, `PRAGMA foreign_key_check(dh_cell_attachments)`, valid `kind`, payload size, and JSON schema conformance; `recovery.inspect_inputs` also inspects attachments under its bounded scan. |
| **R3** | Hyperlink target safety & internal rewrite | **`target_kind` ∈ `{"url", "mailto", "location", "file"}`.** `url` requires `http://` or `https://` with non-empty host; `mailto` requires `mailto:` scheme; `location` holds a canonical internal target (sheet-qualified A1 cell/range or workbook/sheet defined name); `file` stores `file://`, relative paths, or UNC paths (`\\...`) inertly. Unsafe schemes (`javascript:`, `vbscript:`, `data:`, etc.) reject with `INVALID_HYPERLINK` on managed writes and degrade as `omitted` (`sheet.hyperlink`) on import. Internal `location` targets rewrite automatically on `sheet_rename`, `rows_insert`/`delete`, `columns_insert`/`delete`, and `sheet_duplicate` (via `formula_refs`), and stay valid or report broken target gracefully on `sheet_delete`. |
| **R4** | Unified comment threads & XLSX deduplication | **One thread object per `(sheet_id, row, col)`** containing `resolved: bool` and `entries: [{id, author, created_at, updated_at, text}, ...]` (`1..100` entries, `text <= 16,384` chars, `author <= 256` chars). On XLSX import, when a sheet references both `xl/threadedComments/` (with `xl/persons/person.xml`) and legacy `xl/comments*.xml`, threaded comments take precedence per cell and Excel's synthetic `[Threaded comment]` fallback note on the same cell is skipped without duplicate entries; legacy-only notes on other cells still import as single-entry threads. Rich runs inside comment text flatten to plain text and report once per sheet under `sheet.comment` (`approximated`, `rich_text_in_comments`). |
| **R5** | Rich-text runs & direct-SQLite tolerance | **`runs`: `1..512` strictly sorted, non-overlapping `[start, end)` Unicode codepoint spans** (`0 <= start < end`), each with a non-empty subset of v11 character font keys (`font_family`, `font_size`, `bold`, `italic`, `underline` in `{"single", "double"}`, `strike`, `text_color`, `vert_align` in `{"superscript", "subscript"}`). Managed writes validate `end <= len(plain_text)` and require the target cell to hold plain text (`kind == "text"`, or `kind == "auto"` resolving to text). Managed text edits (`edit`, `replace_all`, values `paste`, `clear`) automatically drop `rich_text` and include `rich_text_cleared: int` in the receipt. Direct SQLite edits to `cells.source` are **never** repaired on open; at read/render time, runs are clamped/clipped to `len(display_text)` so external SQLite edits stay safe. |
| **R6** | Calculation store isolation | **Zero `CALCULATION_VERSION` churn.** Formulas read only `cells.source` (plain text), never `dh_cell_attachments`. Neither `dh_calc_digests` nor `sheets_digest` includes `dh_cell_attachments`, so adding/editing/deleting hyperlinks, comments, or rich-text runs never invalidates stored formula results or wakes the calculation worker. (If a `hyperlink_set` call also writes display text into a blank cell, that cell write updates `cells` and invalidates dependents normally.) |
| **R7** | `/range` delivery & blank cells with attachments | **Sparse, backward-compatible `/range` enrichment.** Unattached cells are byte-for-byte unchanged. Cells with attachments carry optional `"hyperlink"`, `"comment"`, and/or `"rich_text"` keys directly on the cell dict. Blank cells (no row in `cells`) that carry a `comment` or `hyperlink` emit a sparse `kind: "blank"` entry in `/range` so comments/hyperlinks on empty cells are always visible in the grid. Under `preview=True` (bounded desktop tiles), `comment` returns a compact preview (`entry_count`, `resolved`, first entry `author`, `created_at`, and `text` capped at 128 chars, plus `comment_omitted: true` when truncated), and `rich_text` runs are clamped to the preview length, keeping responses inside the 4 MiB `READ_LIMIT` and 14 MiB desktop tile budget. Full comment threads are read via `POST /v1/workbooks/{id}/attachments`. |
| **R8** | Structural edits, copy/paste, fill, clear, sort, Undo & hooks | **Full participation in every managed operation.** Add `"dh_attachment"` to `_NON_CELL_CHANGE_KEYS` in `engine.py` with key `("dh_attachment", sheet_id, row, col, kind)` so Undo/Redo atomically reverses attachment + cell mutations together. Both bounded (`engine.py`) and 1M-cell (`large_structure.py`) structural edits shift/delete/duplicate `dh_cell_attachments` (including `GRID_OVERFLOW` preflight for attachments on insert) and rewrite internal `location` hyperlinks. Dedicated attachment-only actions (`hyperlink_*`, `comment_*`, `rich_text_*`) do not fire per-cell `on_change` hooks unless they also mutate `cells` (e.g., writing text into a blank cell); if any `on_change` or `on_structure` hook rejects a parent operation (edit, paste, clear, structural edit), `dh_cell_attachments` rolls back inside the same SQLite transaction. |
| **R9** | XLSX/ODS interchange & `ImportStage` v6 | **Bidirectional bounded, streaming, and selection-scope interchange.** Bump `ImportStage` to **v6** (`attachments` table + nullable `runs` column on `strings` so streaming XLSX shared-string references attach rich-text runs in $O(1)$ RAM). Create `service/datahorizon/xlsx_attachments.py` and `service/datahorizon/ods_attachments.py`. Selection-scope import/export carries `hyperlink`, `comment`, and `rich_text` (offset-shifted on import, rectangle-clipped on export per [excel-fidelity-plan.md](excel-fidelity-plan.md) §5.2). On XLSX export, merge hyperlink, comment, threaded-comment, VML, table, and chart relationships cleanly in each sheet's `.rels` and `[Content_Types].xml`; write `xl/threadedComments/` + `xl/persons/person.xml` alongside legacy `xl/comments*.xml` + minimal VML when threads have >1 entry, timestamps, or `resolved=true` (and plain legacy `xl/comments*.xml` + minimal VML for simple notes). |
| **R10** | Qt desktop UX (**Owner rulings A2 & A3**) | **Hyperlinks (A2):** Default accessible blue + single underline when no explicit cell text color/underline is set; tooltip shows target/custom tooltip; plain click selects cell; **Ctrl+Click (Windows/Linux) / Cmd+Click (macOS)** and context menu **Open Link…** navigate directly for internal `location` targets, show an explicit target-confirmation dialog before launching external `http`/`https`/`mailto` URLs via `QDesktopServices::openUrl`, and display a "stored but not opened for safety" notice for `file`/UNC targets. **Comments (A3):** Subtle top-right corner triangle indicator (distinct styling for unresolved vs resolved, painted in both body and frozen panes) + hover tooltip preview + **Comments** `QDockWidget` side panel (`CommentsPanel`) showing active-sheet comment list, full thread for the selected cell, add/reply/edit/resolve/reopen/delete controls, and click-to-jump, plus **Insert → Comment** (`Shift+F2`). **Rich text:** `QTextLayout` per-run painting in `CellPaint` + explicit confirmation/warning before dropping runs on in-cell or formula-bar text edits. |

---

## 3. Native Format v14 Specification

All storage remains plain SQLite + UTF-8 JSON, with no triggers, no virtual tables, no secondary indexes, and no Python callbacks. Direct SQLite access stays completely independent of DataHorizon.

### 3.1 SQLite Table (`dh_cell_attachments`)

```sql
CREATE TABLE dh_cell_attachments (
    sheet_id TEXT NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
    row INTEGER NOT NULL CHECK(row BETWEEN 1 AND 1048576),
    col INTEGER NOT NULL CHECK(col BETWEEN 1 AND 16384),
    kind TEXT NOT NULL CHECK(kind IN ('hyperlink', 'comment', 'rich_text')),
    payload TEXT NOT NULL,
    PRIMARY KEY(sheet_id, row, col, kind)
) WITHOUT ROWID;
```

- **Schema gating (`relational.validate_schema`):** Included in `expected_schema` if and only if `format_version >= 14`. Older workbooks (`< 14`) with a `dh_cell_attachments` table reject with `SCHEMA_CHANGED` (`409`); v14 workbooks missing `dh_cell_attachments` reject with `SCHEMA_CHANGED` (`409`).
- **Auto-upgrade (`Workbook.ensure_v14()`):** Calls `ensure_v13()`, executes `CREATE TABLE dh_cell_attachments ...`, and sets `UPDATE dh_meta SET format_version = 14` inside the active mutation transaction. Undo never lowers `format_version`.
- **Bounds (`attachments.py`):**
  - `MAX_ATTACHMENT_PAYLOAD_BYTES = 64 * 1024` (64 KiB per row).
  - `MAX_ATTACHMENTS_PER_SHEET = 65_536`.
  - `MAX_ATTACHMENTS_PER_WORKBOOK = 100_000`.
  - `MAX_ATTACHMENTS_TOTAL_BYTES = 32 * 1024 * 1024` (32 MiB per workbook).
  - Single-pass validation on open/refresh inside the 5-second opening deadline (plus `PRAGMA foreign_key_check(dh_cell_attachments)`).

### 3.2 Attachment Payload Schemas

#### `kind = 'hyperlink'`
```json
{
  "target": "https://example.com/",
  "target_kind": "url",
  "display": "Project site",
  "tooltip": "Example"
}
```
| Field | Type & Bounds | Notes |
|---|---|---|
| `target` | UTF-8 `str`, `1..4096` chars, no C0 controls | Required. Canonical target URI, `mailto:...`, internal location (`'Sheet 2'!A1:B5` or defined name), or file/UNC path. |
| `target_kind` | `"url" \| "mailto" \| "location" \| "file"` | Required. Validated against `target` syntax; rejects `javascript:`, `vbscript:`, `data:`, etc. |
| `display` | UTF-8 `str \| null`, `0..4096` chars | Optional (omitted when `null`). Preserves OOXML `<hyperlink display="...">`. |
| `tooltip` | UTF-8 `str \| null`, `0..1024` chars, no C0 controls | Optional (omitted when `null`). Preserves OOXML `tooltip` / ODF `office:title`. |

#### `kind = 'comment'`
```json
{
  "resolved": false,
  "entries": [
    {
      "id": "11111111-2222-4333-8444-555555555555",
      "author": "Test author",
      "created_at": "2026-12-09T12:00:00Z",
      "updated_at": null,
      "text": "Check this value."
    }
  ]
}
```
| Field | Type & Bounds | Notes |
|---|---|---|
| `resolved` | `bool` | Default `false`. Maps to OOXML threaded-comment `done="1"` / LibreOffice `office:resolved`. |
| `entries` | non-empty `list`, `1..100` entries | Strictly ordered oldest-to-newest; unique canonical lowercase UUID `id` per thread. |
| `entries[].id` | canonical lowercase UUID `str` | Stable entry identity for `comment_edit` and `comment_delete`. |
| `entries[].author` | UTF-8 `str`, `0..256` chars, no C0 controls | Author display name (`""` permitted for anonymous/legacy notes). |
| `entries[].created_at` | ISO-8601 UTC timestamp `str \| null` | `null` permitted for legacy XLSX notes lacking timestamps; managed `comment_add` stamps UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`). |
| `entries[].updated_at` | ISO-8601 UTC timestamp `str \| null` | Stamped on `comment_edit`; `null` initially. |
| `entries[].text` | UTF-8 `str`, `0..16384` chars | `\r\n` / `\r` normalized to `\n`; no other C0 controls except `\t` and `\n`. |

#### `kind = 'rich_text'`
```json
{
  "runs": [
    {"start": 0, "end": 7, "style": {"bold": true, "text_color": "#1E40AF"}},
    {"start": 8, "end": 12, "style": {"italic": true, "underline": "single"}}
  ]
}
```
| Field | Type & Bounds | Notes |
|---|---|---|
| `runs` | non-empty `list`, `1..512` objects | Strictly sorted (`runs[i].end <= runs[i+1].start`), half-open Unicode codepoint indices `0 <= start < end <= 65536`. |
| `runs[].style` | non-empty `dict` | Allowed keys (exact v11 `styles.py` validation): `font_family`, `font_size` (`1..409` in `0.5`-pt steps), `bold`, `italic`, `underline` (`"single" \| "double"`), `strike`, `text_color` (`"#RRGGBB"`), `vert_align` (`"superscript" \| "subscript"`). Gaps between runs inherit the cell's effective font style. |

---

## 4. Behavioral Contracts Across Engine, Interchange & Clients

### 4.1 Read Contracts (`/range` & `/attachments`)

- **`POST /v1/workbooks/{id}/range` (`Workbook.read`):**
  - When `format_version >= 14`, queries `dh_cell_attachments` for `(sheet_id, rows, c1..c2)` inside the same read transaction and time budget as `cells`.
  - Attaches optional `"hyperlink"`, `"comment"`, `"rich_text"` keys onto matching cell dicts.
  - Blank cells (no row in `cells`) that hold an attachment produce a sparse entry (`source: ""`, `input_kind: "auto"`, `kind: "blank"`, `value: None`, `display: ""`, `style: {}`, `calculation: "current"`, plus attachment keys) sorted in `(row, col)` order alongside cells and spills.
  - When `preview=True`:
    - `hyperlink` is returned in full (capped by schema at `<= 4,096` chars; `display`/`tooltip` truncated to 128 chars if needed).
    - `comment` is returned as a compact summary: `{"resolved": bool, "entry_count": int, "author": str, "created_at": str | null, "preview": str (<= 128 chars), "comment_omitted": bool}` (full thread always available via `preview=False` or `POST /v1/workbooks/{id}/attachments`).
    - `rich_text` runs are clamped to `min(len(display_text), 128)` when `source_omitted` is true.
- **`POST /v1/workbooks/{id}/attachments`:**
  - Read endpoint (requires `expected_state`), optional filters: `sheet` (name/ID), `kind` (`"hyperlink" | "comment" | "rich_text"`), `r1`/`c1`/`r2`/`c2` rectangle, `resolved` (`bool`, for comments), `after` cursor (`{sheet_id, row, col, kind}`), `limit` (`1..1000`, default `200`).
  - Returns `{state, items: [{sheet_id, sheet, row, col, kind, payload}, ...], has_more, next_cursor}`, subject to the standard 4 MiB `READ_LIMIT` and 2-second read deadline. Powers the desktop **Comments** side panel (listing all comments on a sheet cleanly in one bounded call without scanning tiles!), CLI listing, and SDK queries.

### 4.2 Operation Matrix (Edits, Clipboard, Structure, Undo, Hooks & Direct SQLite)

| Operation | Hyperlinks | Comments | Rich-Text Runs |
|---|---|---|---|
| **`edit` (cell text/value)** | Preserved on cell unless cleared explicitly | Preserved on cell | **Dropped automatically** when stored text changes or cell becomes non-text/blank; receipt includes `rich_text_cleared` count |
| **`paste` (`mode="all"`)** | Copied with cells (`cut` moves them; target overwritten) | Copied with cells (`cut` moves them; target overwritten) | Copied with cells (`cut` moves them; target overwritten) |
| **`paste` (`mode="values"`)** | Not copied; existing destination hyperlinks preserved | Not copied; existing destination comments preserved | Not copied; existing destination `rich_text` **dropped** where text is overwritten |
| **`paste` (`mode="formats"`)** | Not copied; existing destination hyperlinks preserved | Not copied; existing destination comments preserved | Not copied; existing destination `rich_text` preserved |
| **`fill` (drag / formula fill)** | Copied to fill targets (matching source pattern) | **Not** duplicated by fill (matching Excel) | Copied when filling static rich-text cells; dropped on series/formula targets |
| **`clear` (`all` / `contents` / `formats`)** | `all` & `contents`: deleted; `formats`: preserved | `all`: deleted; `contents` & `formats`: preserved | `all`, `contents`, & `formats`: deleted |
| **`replace_all`** | Preserved | Preserved | **Dropped** on every modified cell (`rich_text_cleared` count in receipt) |
| **`merge_cells`** | Anchor preserved; covered-cell attachments deleted on confirmed discard (`MERGE_DISCARD_REQUIRED` accounts for covered attachments too!) | Anchor preserved; covered-cell comments deleted on confirmed discard | Anchor preserved; covered-cell runs deleted on confirmed discard |
| **`sort` (list / table)** | Moved with their source row | Moved with their source row | Moved with their source row |
| **`rows_insert` / `rows_delete` / `columns_*`** (bounded & `large_structure.py`) | Shifted/deleted with cells (`GRID_OVERFLOW` checked on insert); internal `location` targets across workbook rewritten | Shifted/deleted with cells (`GRID_OVERFLOW` checked on insert) | Shifted/deleted with cells (`GRID_OVERFLOW` checked on insert) |
| **`sheet_rename`** | Internal `location` targets referencing renamed sheet rewritten | Unaffected (`sheet_id`-keyed) | Unaffected (`sheet_id`-keyed) |
| **`sheet_duplicate`** | Copied to new sheet; same-sheet internal `location` targets retargeted to new sheet | Copied to new sheet (fresh entry UUIDs not required; same thread state preserved) | Copied to new sheet |
| **`sheet_delete`** | Deleted on dropped sheet via `ON DELETE CASCADE`; cross-sheet `location` targets pointing to deleted sheet stay stored and report broken target gracefully when clicked | Deleted via `ON DELETE CASCADE` | Deleted via `ON DELETE CASCADE` |
| **Undo / Redo** | Full atomic reversal via `("dh_attachment", sid, row, col, kind)` in `self.changes` (never downgrades `format_version`); cleared with confirmation on large structural edits | Full atomic reversal | Full atomic reversal (including restoring dropped runs on Undo of a cell edit!) |
| **Hooks (`on_change` / `on_structure`)** | Dedicated attachment ops do not trigger per-cell `on_change` unless writing blank cell text; parent-op hook rejection rolls back attachments atomically | Metadata-only (no `on_change`); rolls back atomically on parent-op hook rejection | Metadata-only (no `on_change`); rolls back atomically on parent-op hook rejection |
| **Direct SQLite access** | Plain JSON in `dh_cell_attachments`; invalid schema/coordinates/schemes rejected on open | Plain JSON in `dh_cell_attachments`; invalid schema rejected on open | Plain JSON; direct SQLite edits to `cells.source` never rejected on open — runs clamped safely to text length on read/render |

### 4.3 REST, OpenAPI, Python SDK & Managed CLI Contracts

1. **New OpenAPI & Route Module (`service/datahorizon/attachments_api.py`, `service.py`):**
   - `POST /v1/workbooks/{id}/attachments` — list/filter attachments (supports pagination cursor, sheet, kind, range, resolved filter).
   - Operations on `POST /v1/workbooks/{id}/operations`:
     - `hyperlink_set`: `{sheet, row, col, target, target_kind (optional, inferred if unambiguous), display (optional), tooltip (optional), write_display_if_blank (optional bool, default false)}`.
     - `hyperlink_delete`: `{sheet, row, col}` (or rectangular `{sheet, r1, c1, r2, c2}` bounded by `MAX_CELLS`).
     - `comment_add`: `{sheet, row, col, text, author (optional, default ""), created_at (optional UTC ISO), reply (optional bool: false creates/appends, true requires existing thread)}`.
     - `comment_edit`: `{sheet, row, col, entry_id, text}`.
     - `comment_delete`: `{sheet, row, col, entry_id (optional: omit to delete whole thread, provide to delete single entry; deleting last entry removes the thread)}`.
     - `comment_resolve`: `{sheet, row, col, resolved: bool}`.
     - `rich_text_set`: `{sheet, row, col, runs: [...]}` (validates against current plain text length & cell kind).
     - `rich_text_clear`: `{sheet, row, col}` (or bounded rectangle `{sheet, r1, c1, r2, c2}`).
   - Update `GET /v1/capabilities`:
     - `format_version: 14`, `supported_format_versions: [1..14]`, `cell_attachments: true`, `hyperlinks: true`, `comments: true`, `rich_text: true`, `max_attachments_per_sheet: 65536`, `max_attachments_per_workbook: 100000`.
2. **Python SDK (`service/datahorizon/client.py`):**
   - `attachments(sheet=None, *, kind=None, r1=None, c1=None, r2=None, c2=None, resolved=None, limit=200, after=None)`
   - `set_hyperlink(row, col, target, *, sheet='Sheet1', target_kind=None, display=None, tooltip=None, write_display_if_blank=False, operation_id=None)`
   - `delete_hyperlink(row, col, *, sheet='Sheet1', r2=None, c2=None, operation_id=None)`
   - `add_comment(row, col, text, *, sheet='Sheet1', author='', reply=False, operation_id=None)`
   - `edit_comment(row, col, entry_id, text, *, sheet='Sheet1', operation_id=None)`
   - `delete_comment(row, col, *, entry_id=None, sheet='Sheet1', operation_id=None)`
   - `resolve_comment(row, col, resolved=True, *, sheet='Sheet1', operation_id=None)`
   - `set_rich_text(row, col, runs, *, sheet='Sheet1', operation_id=None)` / `clear_rich_text(row, col, *, sheet='Sheet1', r2=None, c2=None, operation_id=None)`
3. **Managed CLI (`service/datahorizon/cli.py`):**
   - `attachments` (read-only eligible, filters `--sheet`, `--kind`, `--range`, `--resolved`, `--limit`)
   - `hyperlink-set`, `hyperlink-delete`
   - `comment-add`, `comment-edit`, `comment-delete`, `comment-resolve`
   - `rich-text-set`, `rich-text-clear`

### 4.4 XLSX & ODS Interchange (`ImportStage` v6)

- **Dedicated helper modules** (keeping `interchange.py`, `xlsx_stream.py`, `ods.py`, `ods_stream.py` maintainable per [excel-fidelity-plan.md](excel-fidelity-plan.md) §13):
  - `service/datahorizon/xlsx_attachments.py`:
    - **Import (bounded, streaming, and selection-scope):**
      - **Hyperlinks:** Parse `<hyperlinks><hyperlink ref="..." r:id="..." location="..." display="..." tooltip="..."/></hyperlinks>` combined with sheet `.rels` (`Type=.../hyperlink`, external vs internal). Expand multi-cell `ref` ranges (capped by bounds; report `sheet.hyperlink` if truncated or unsafe scheme omitted).
      - **Comments:** Parse `xl/persons/person.xml` (workbook-level) + sheet-referenced `xl/threadedComments/threadedComment*.xml` (grouping replies via `parentId`, preserving `dT` timestamps, `done` resolved flag, and author names from `personList`) AND legacy `xl/comments*.xml` (mapping `authorId` via `<authors>`, stripping Excel's synthetic `[Threaded comment]` fallback note when a threaded comment exists for the same cell, flattening `<r><rPr>` rich text inside comments with an `approximated` `sheet.comment` entry). Enforce package expanded-byte and XML security limits (no DTDs/entities, bounded streaming).
      - **Rich text:** Parse `<r><rPr>...</rPr><t>...</t></r>` in both shared strings (`xl/sharedStrings.xml`) and inline strings (`<is>`) using `xlsx_colors.ColorResolver` (`theme`, `tint`, `indexed`, `rgb`) and v11 font mappings (`b`, `i`, `u`, `strike`, `vertAlign`, `sz`, `rFont`/`name`, `color`). Store optional serialized runs on `ImportStage`'s `strings(idx, text, runs)` table so streaming `t="s"` cells materialize `rich_text` attachments in $O(1)$ memory! Report accounting underlines mapped to single/double as `style.font` (`approximated`), and continue ignoring/reporting `rPh`/`ph` as `phonetic` (`omitted`).
      - **Report cleanup (`xlsx_features.py`):** Stop emitting omitted `hyperlinks`, `comments`, and `rich_text` entries when imported natively (keeping them only for unimported/over-cap/selection-excluded edge cases or unreadable parts).
    - **Export (bounded, streaming, and selection-scope):**
      - Write `<is>` / `<si>` with `<r><rPr>...</rPr><t xml:space="preserve">...</t></r>` for cells carrying `rich_text` (splitting plain-text gaps into unstyled `<r><t>` runs so plain text stays exact!).
      - Write `<hyperlinks>` + external `TargetMode="External"` relationships in sheet `.rels` (merged cleanly alongside chart, table, and comment `.rels` without colliding `rId`s!).
      - Write legacy `xl/commentsN.xml` + minimal valid `xl/drawings/vmlDrawingN.vml` + `<legacyDrawing r:id="..."/>` for all comments; additionally emit `xl/threadedComments/threadedCommentN.xml` + workbook `xl/persons/person.xml` + `[Content_Types].xml` overrides whenever a sheet has threaded comments (>1 entry, timestamps, or `resolved=true`).
- **`service/datahorizon/ods_attachments.py`:**
  - **Import (bounded, streaming, and selection-scope):**
    - `<text:a xlink:href="..." office:title="...">` inside `<table:table-cell>/<text:p>` → `hyperlink` (mapping `#Sheet2.A1` / `#$'My Sheet'.A1:B2` internal ODF anchors ↔ canonical Excel-style `location`, external `http`/`https`/`mailto`, and stored-only `file` targets; reporting multi-link single-cell approximations under `sheet.hyperlink`).
    - `<office:annotation>` inside `<table:table-cell>` (`<dc:creator>`, `<dc:date>`, `<text:p>` paragraphs, optional `office:resolved`) → `comment` thread (stripping styled spans inside notes with `approximated` `sheet.comment` report).
    - `<text:span text:style-name="...">` inside `<table:table-cell>/<text:p>` → resolve ODF `style:family="text"` automatic/named styles (`fo:font-family`, `fo:font-size`, `fo:font-weight`, `fo:font-style`, `fo:color`, `style:text-underline-style`, `style:text-line-through-style`, `style:text-position`) → `rich_text` runs!
    - Update `ods_features.py` so natively imported `hyperlinks`, `comments`, and `rich_text` are no longer reported omitted.
  - **Export (bounded, streaming, and selection-scope):**
    - Emit `<office:annotation>` (`<dc:creator>`, `<dc:date>`, `<text:p>`) inside `<table:table-cell>` (flattening multi-entry threads with `Author (timestamp): text` paragraphs and emitting an `approximated` `sheet.comment` entry when >1 entry is flattened).
    - Emit `<text:a xlink:href="..." office:title="...">` wrapping cell text (translating internal `location` to ODF `#Sheet.A1` syntax) and `<text:span text:style-name="...">` with generated `style:family="text"` automatic styles for `rich_text` runs (and properly nesting `<text:span>` inside `<text:a>` when a cell has both a hyperlink and rich text!).
- **`ImportStage` v6 (`service/datahorizon/import_stage.py`):**
  - Bump `VERSION = 6`.
  - Add `attachments(sheet, row, col, kind, payload)` table and nullable `runs TEXT` column on `strings`.
  - Update `StageReader.digest()`, `StageReader.has_v14_features()`, `iter_attachments(sheet_position, batch=10_000)`, and atomic staged apply in `engine.py` (including `add_sheets` internal-hyperlink sheet-name collision rewriting when sheets are renamed on additional-sheets import!).

### 4.5 Qt Desktop Rendering & Authoring

- **New desktop module `desktop/cellattachments.{h,cpp}`:**
  - `HyperlinkDialog`: create/edit/remove hyperlink (`target_kind` selector: Web URL / Email / Sheet Location / File Path, target input, optional tooltip, optional cell text when target cell is blank; live validation feedback).
  - `CommentsPanel` (`QDockWidget`, toggleable via **View → Comments** and opened automatically on **Insert → Comment** / `Shift+F2` or context menu **View / Reply Comment…**):
    - Top list: all comments on the active sheet (`Cell`, `Author`, preview snippet, resolved badge, filter toggle "Show resolved"), clicking jumps straight to that cell (scrolling viewport if needed).
    - Active-cell thread view: full chronological thread with author, timestamp, plain text, **Resolve / Reopen**, per-entry **Edit** / **Delete**, **Delete Thread**, and a **Reply / Add Comment** composer.
    - Clean accessible names (`QAccessible`), keyboard navigation (`Ctrl/Cmd+Enter` submits reply), and workbook/sheet/readonly state fencing (disables mutations on read-only workbooks and discards stale replies on workbook/sheet switches).
- **Grid rendering (`desktop/cellpaint.{h,cpp}`, `desktop/sheetmodel.{h,cpp}`):**
  - **Rich text:** When a cell carries `rich_text` runs and no rotation/vertical-text override prevents it (or with rotation applied cleanly via `QPainter::rotate`), construct a `QTextLayout` with `QTextLayout::FormatRange` entries built from `CellPaint::buildCellFont` per run + run `text_color` + selection-contrast adjustment + vertical/horizontal alignment and wrapping/elision.
  - **Hyperlinks:** When a cell carries `hyperlink`, default its text ink to theme-aware accessible link blue and single underline unless the cell's explicit style overrides `text_color`/`underline`. Expose target/tooltip via `Qt::ToolTipRole` and accessible description.
  - **Comments:** Paint a crisp 6 px top-right corner triangle indicator (violet/indigo for open threads, muted slate/green for resolved threads, high-contrast in dark mode) in `CellPaint::paintCellContent` (automatically covering both main viewport and `FrozenPanes`!). Show comment preview in `Qt::ToolTipRole` (combined cleanly with hyperlink tooltip or error message when multiple exist).
- **Interactions (`desktop/mainwindow.{h,cpp}`):**
  - **Ctrl+Click (Windows/Linux) / Cmd+Click (macOS)** on a hyperlinked cell (plain click continues to select normally) + cell context menu **Open Link…**, **Insert / Edit Link…**, **Remove Link**:
    - `location`: resolves sheet/cell/range/defined name and jumps selection directly in the grid (or shows clear inline banner if target sheet/name no longer exists).
    - `url` / `mailto`: opens a confirmation dialog displaying the exact full target string before calling `QDesktopServices::openUrl`.
    - `file`: opens an informational dialog showing the stored path and stating clearly that local file and UNC targets are stored for fidelity but not opened automatically for safety.
  - **Insert → Link…** (`Ctrl+K` / `Cmd+K`), **Insert → Comment** (`Shift+F2`), **View → Comments** dock toggle, and cell context menu (**Add / View Comment…**, **Delete Comment**).
  - **Rich-text edit warning:** Before committing an in-cell or formula-bar text edit on a cell carrying `rich_text`, prompt a concise confirmation ("This cell contains rich-text formatting. Editing its text will remove character-level formatting. Continue?") — cancelling preserves the original text and runs intact; confirming commits the edit and drops runs cleanly (reversible via Undo!).

---

## 5. Pull Request Split & Execution Plan

Five sequentially reviewed, squash-merged pull requests off `main`, each leaving all Python and Qt test suites green:

| PR | Group | Scope & Key Deliverables | Key Files |
|---|---|---|---|
| **PR 5A** | Native Format v14 Engine, DDL, Undo & Structural Maintenance | Create `service/datahorizon/attachments.py` (`SCHEMA`, validation, CRUD, `hyperlink_*` / `comment_*` / `rich_text_*` mutations, internal `location` rewriter, coordinate shift helpers); wire `ensure_v14()`, `relational.validate_schema` v14 gating, single-pass open validation, `recovery.py` inspection, `/range` inline + blank-cell + `preview=True` support, `dh_attachment` Undo/Redo, edit/paste/cut/fill/clear/replace_all/merge/sort integration, and bounded (`engine.py`) + 1M-cell (`large_structure.py`) structural transforms; comprehensive engine/invariant/direct-SQLite/hook-rollback unit tests | `service/datahorizon/attachments.py`, `engine.py`, `relational.py`, `large_structure.py`, `recovery.py`, `geometry.py`, `record_operations.py`, `tests/test_cell_attachments.py`, `tests/test_attachments_structure.py` |
| **PR 5B** | REST, OpenAPI v14, Python SDK & Managed CLI | Create `service/datahorizon/attachments_api.py` (OpenAPI schemas for `Hyperlink`, `CommentThread`, `CommentEntry`, `RichText`, `AttachmentsReadRequest`, `AttachmentsPage`, and all 8 attachment operations); wire `POST /v1/workbooks/{id}/attachments` and `CAPABILITIES` (`format_version: 14`, attachment flags/limits) into `service.py`; extend `client.py` (SDK) and `cli.py` (CLI); OpenAPI validation & REST/SDK/CLI parity tests | `service/datahorizon/attachments_api.py`, `service.py`, `client.py`, `cli.py`, `tests/test_attachments_api.py` |
| **PR 5C** | XLSX & ODS Interchange (`ImportStage` v6) & Selection Scope | Create `service/datahorizon/xlsx_attachments.py` (hyperlinks + `.rels`, legacy + threaded comments + `xl/persons/person.xml` + minimal VML, `<si>`/`<is>` rich-text runs via `xlsx_colors.ColorResolver`) and `service/datahorizon/ods_attachments.py` (`<text:a>`, `<office:annotation>`, `<text:span>` text styles); bump `import_stage.py` to `VERSION = 6` (`attachments` table + `strings.runs`); wire bounded, streaming, and selection-scope import/export across `interchange.py`, `xlsx_stream.py`, `xlsx_features.py`, `ods.py`, `ods_stream.py`, `ods_features.py`, and `engine.py` (`add_sheets` internal-link rewriting); round-trip, deduplication, security-rejection, and degradation tests | `service/datahorizon/xlsx_attachments.py`, `ods_attachments.py`, `import_stage.py`, `interchange.py`, `xlsx_stream.py`, `xlsx_features.py`, `ods.py`, `ods_stream.py`, `ods_features.py`, `engine.py`, `tests/test_attachments_interchange.py`, `tests/test_xlsx_degrade.py` |
| **PR 5D** | Qt Desktop Rendering, Hyperlink Safety, Comments Panel & Authoring | Create `desktop/cellattachments.{h,cpp}` (`HyperlinkDialog` + `CommentsPanel` dock); extend `desktop/cellpaint.{h,cpp}` (`QTextLayout` rich-text runs, hyperlink default styling, comment corner triangle indicator across body & frozen panes) and `desktop/sheetmodel.{h,cpp}` (tooltips, attachment role helpers, rich-text preview clamping); wire Ctrl/Cmd+Click + confirmation dialog, **Insert → Link…**, **Insert → Comment**, **View → Comments**, context menu actions, and rich-text edit confirmation into `desktop/mainwindow.{h,cpp}` and `desktop/commandband.cpp`; add `attachments_desktop` Qt Test suite | `desktop/cellattachments.{h,cpp}`, `desktop/cellpaint.{h,cpp}`, `desktop/sheetmodel.{h,cpp}`, `desktop/mainwindow.{h,cpp}`, `desktop/commandband.cpp`, `CMakeLists.txt`, `tests/test_attachments_desktop.cpp` |
| **PR 5E** | Qualification, Benchmarks, Corpus Scorecard & Docs | Add `tests/qualify_attachments.py` & `tests/test_attachments_qualification.py` (100k-attachment workbook open `<= 5.0 s` & RSS `<= 256 MiB`, 50k-attached-cell XLSX/ODS streaming round-trip `<= 300 s`, 1M-cell `large_structure.py` row/col shift with attachments & internal hyperlinks, direct-SQLite coherence & out-of-range rich-text tolerance, `SIGKILL` crash safety, zero calculation-store invalidation check, independent XML verification); add corpus fixtures for threaded comments, rich text, and ODS attachments; regenerate `excel-fidelity-scorecard.json` (`hyperlink-comment.xlsx` + new fixtures **`clean`**, `0` `known_unreported`); update `native-format-v1.md`, `compatibility-v0.md`, `excel-spec-coverage.md`, `implementation-status.md`, `docs/design/README.md`, and user/developer docs | `tests/qualify_attachments.py`, `tests/test_attachments_qualification.py`, `tests/fixtures/corpus/`, `docs/design/evidence/excel-fidelity-5-*.json`, design & user docs |

---

## 6. Verification & Exit Criteria

- [x] **Corpus scorecard:** `corpus_scorecard.py --check` and `tests/test_corpus.py` pass with **`0` `known_unreported`** across all `29` corpus files (`20` clean / `9` degraded in `formulas` and `mixed`, `19` clean / `10` degraded in `values`; [`excel-fidelity-scorecard.json`](evidence/excel-fidelity-scorecard.json)), and **`hyperlink-comment.xlsx`**, **`attachments-rich-threaded.xlsx`**, and **`attachments.ods`** are **`clean`** in `formulas`, `mixed`, and `values` modes.
- [x] **Round-trip fidelity:** Bounded, streaming, and selection-scope XLSX and ODS `import → export → re-import` plus independent stdlib XML verification preserve hyperlinks (`url`, `mailto`, internal `location`, stored-only `file`/UNC, `display`, `tooltip`), comments (legacy notes, multi-entry threaded comments, authors, timestamps, `resolved` flag, fallback deduplication), and rich-text runs (all v11 character font keys + resolved theme/indexed/tinted colors) with `0` unexpected report entries (`0` XLSX export/re-import entries, `1` expected ODS multi-entry comment flattening entry on export, `0` ODS re-import entries; peak RSS `44.12 MiB`).
- [x] **Engine & direct-SQLite invariants:** Transactional `v1–v13 → v14` auto-upgrade (never downgraded on Undo), `< v14` schema rejection (`409 SCHEMA_CHANGED`), zero `dh_calc_*` invalidation on attachment-only edits (`CALCULATION_VERSION = 10`), exact copy/cut/paste/fill/clear/merge/sort/replace_all semantics, bounded + 1M-cell `large_structure.py` coordinate shifts & internal hyperlink rewrites, single-step atomic Undo/Redo, hook rollback atomicity, direct-SQLite out-of-range rich-text clamping (`zero_silent_repair_passed`), and `SIGKILL` crash safety (reopen `0.008 s`, peak RSS `42.92 MiB`) all pass.
- [x] **Measured capacity & limits ([`docs/design/evidence/excel-fidelity-5-capacity.json`](evidence/excel-fidelity-5-capacity.json)):**
  - Max-bounds attachment catalog (`100,000` attachments across `3` sheets, `65,536` on sheet 1, `19,652,608` bytes): open `1.378 s` median (max `1.395 s`, `<= 5.0 s`), viewport read `3 ms` median (max `4 ms`, `<= 150 ms`), peak service RSS `46.08 MiB` (`<= 256 MiB`).
  - Large XLSX streaming export + staged-apply re-import (`50,000` attached cells: `16,667` hyperlinks, `16,667` comments, `16,666` rich-text cells; open `0.767 s`): `5.623 s` total (`1.662 s` export + `3.961 s` re-import, `<= 300 s`), `0` re-import report entries, `50,000` re-imported attachments, exact independent XML counts (`16,667` / `16,667` / `16,666`), peak service RSS `134.94 MiB` (`<= 256 MiB`).
  - 1,000,000-cell sheet (`50,000 × 20`) with attachments & internal hyperlinks under `large_structure.py`: `rows_insert` `8.079 s`, `rows_delete` `7.916 s`, peak RSS `62.14 MiB` (`<= 256 MiB`), with exact shifted coordinates (`final_last_row = 50001`) and rewritten internal targets.
- [x] **Desktop verification:** New `attachments_desktop` CTest suite and all existing Qt CTest suites (`13/13`) pass with `0` compiler warnings on macOS, exercising `QTextLayout` rich-text painting, hyperlink confirmation & `file`/UNC safety guard, `CommentsPanel` CRUD/jump-to-cell, and rich-text edit warning + Undo.
- [x] **Full test suites:** Entire Python service suite (`2,786` tests: `2,748` passed, `0` failures, `0` errors, `38` skipped; `0` non-stdlib runtime imports in `service/datahorizon/`) and all Qt CTest suites (`13/13` desktop + `1/1` service = `14/14`) pass with `0` failures and `0` compiler warnings, recorded in [`docs/design/evidence/excel-fidelity-5-verification.txt`](evidence/excel-fidelity-5-verification.txt).
