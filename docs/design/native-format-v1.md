# Development native formats v1 through v18

## Sheet geometry format v10

v10 reuses v9's exact SQLite DDL (zero schema change, no triggers, virtual
tables, or SQLite callbacks) and extends `dh_objects(namespace, id, sheet_id,
payload)` to store sheet geometry natively. A writable workbook below v10
upgrades transactionally on first write of any v10 geometry feature (creating
any earlier missing tables, including v9 `dh_calc_*` tables, and setting
`format_version = 10`); no operation lowers `format_version`, including Undo.
At `format_version >= 10`, the workbook-wide `dh_objects` row limit rises from
`256` to `2,048` while keeping the `16 MiB` total payload budget and `5 s`
opening validation budget.

Three `dh_objects` namespaces carry v10 geometry (all deleted automatically on
sheet drop via `ON DELETE CASCADE` from `sheets(id)`):

- **`namespace = 'merges'`, `id = 'ranges'`:** `{"ranges": [[r1, c1, r2, c2], ...]}`
  with 1-based inclusive coordinates spanning at least 2 cells, strictly sorted
  by `(r1, c1, r2, c2)` and pairwise disjoint (validated in $O(M \log M)$
  sweep-line on open, refresh, and write). Bounds: `10,000` merges per sheet,
  `65,536` per workbook, `512 KiB` per payload. Omitted/deleted when a sheet
  has zero merges.
- **`namespace = 'sheet_properties'`, `id = 'sheet'`:** `{"visibility": "visible" | "hidden", "tab_color": "#RRGGBB" | null}`
  where `tab_color` is uppercase 6-hex RGB or `null`. Omitted/deleted when
  `visibility == "visible"` and `tab_color is None`. Workbooks must keep at
  least one visible sheet (`LAST_VISIBLE_SHEET`).
- **`namespace = 'presentation'`, `id = 'view'` (extended from v3):** keeps
  100% compatibility with v3–v9 payloads (0-based section indices) and adds
  optional v10 fields: `default_row_height` (`18..1000` px),
  `default_column_width` (`30..2000` px), `row_ranges` (`[[r1, r2, px], ...]`),
  `column_ranges` (`[[c1, c2, px], ...]`), `hidden_row_ranges` (`[[r1, r2], ...]`),
  `hidden_column_ranges` (`[[c1, c2], ...]`) (each up to `16,384` sorted,
  non-overlapping intervals, `512 KiB` payload budget), and raised
  `frozen_rows` / `frozen_columns` bounds (`0..64` / `0..26`). Overlapping
  indices between legacy v3 keys and v10 `*_ranges` keys reject with
  `INVALID_METADATA`.

**Direct-access policy for v10 geometry:** an external SQLite writer may edit
`cells` or `dh_objects` directly without DataHorizon callbacks. Values written
directly into covered (non-anchor) cells of a merged range are not repaired or
deleted on open/refresh; managed viewport display shows the anchor cell while
direct-edited covered cells remain inert until unmerged or cleared by a managed
operation. Direct SQLite edits to `dh_objects(presentation, view)` hidden rows
take effect on reopen/refresh for `SUBTOTAL` (101–111) and `AGGREGATE`
(options 1, 3, 5, 7), which stay session-local (`CALCULATION_VERSION = 9`).

## Calculation store format v9

v9 adds six reserved derived tables to v8's schema so the service can persist
calculated formula results, their precedent rectangles, input block digests,
pending invalidation roots and store metadata inside the workbook file.
Workbooks created or imported by this service start at v9; a writable workbook
below v9 is upgraded in the transaction of its first committed managed
operation, creating any earlier missing tables (`dh_objects`, `dh_relational`)
along with the six derived tables and setting `format_version` to `9`. No
operation lowers the version, including Undo of the upgrading commit. Opening a
workbook below v9, or opening any workbook read-only, never writes the file;
the service keeps the same six tables in a private temporary SQLite database
deleted on close. Older services reject v9, and files below v9 must not contain
any `dh_calc_*` table.

No virtual tables, triggers or SQLite extensions are used. Every derived table
refers to a sheet by a compact integer from `dh_calc_sheets` and carries no
secondary index:

| Table | Primary key / layout | Columns |
| --- | --- | --- |
| `dh_calc_meta` | `singleton INTEGER PRIMARY KEY CHECK(singleton=1)` | `store_version INTEGER NOT NULL` (currently `1`), `calculation_version INTEGER` (evaluator version that produced stored results, or `NULL`), `sheets_digest BLOB` (SHA-256 over `(id, name)` of every sheet in `id` order, or `NULL`), `generation INTEGER NOT NULL DEFAULT 0` (raised by exactly one in every transaction that commits only derived calculation rows, so that another session can tell such a commit from a change to the workbook's data) |
| `dh_calc_sheets` | `number INTEGER PRIMARY KEY` | `sheet_id TEXT NOT NULL UNIQUE` (maps `sheets.id` to compact integer sheet numbers) |
| `dh_calc_results` | `PRIMARY KEY(sheet, row, col) WITHOUT ROWID` | `sheet INTEGER NOT NULL`, `row INTEGER NOT NULL`, `col INTEGER NOT NULL`, `kind INTEGER NOT NULL`, `value` (untyped), `message TEXT` |
| `dh_calc_precedents` | `PRIMARY KEY(sheet, row, col, p_sheet, r1, c1, r2, c2) WITHOUT ROWID` | `sheet`, `row`, `col` (formula cell) and `p_sheet`, `r1`, `c1`, `r2`, `c2` (1-based inclusive precedent rectangle; a single-cell reference has `r1=r2` and `c1=c2`). A formula with no precedents has a result row and no precedent rows. |
| `dh_calc_digests` | `PRIMARY KEY(sheet, block) WITHOUT ROWID` | `sheet INTEGER NOT NULL`, `block INTEGER NOT NULL` (`(row - 1) // 64`, covering rows `64*block+1` to `64*block+64`), `digest BLOB NOT NULL` (32-byte big-endian sum modulo 2^256 of per-cell SHA-256 digests over `row`, `col`, type-tagged length-prefixed `source` and `kind` for every stored cell in the block; `style` is excluded) |
| `dh_calc_roots` | `PRIMARY KEY(sheet, r1, c1, r2, c2) WITHOUT ROWID` | `sheet`, `r1`, `c1`, `r2`, `c2`: pending changed single-cell or block rectangles whose dependent results have not all been cleared yet |

`dh_calc_results` encodes each stored value's exact type through `kind`:

| `kind` | Type | `value` | `message` |
| --- | --- | --- | --- |
| `0` | Blank / `None` | `NULL` | `NULL` |
| `1` | Boolean | `INTEGER` (`0` = `FALSE`, `1` = `TRUE`) | `NULL` |
| `2` | Integer | `INTEGER` (or decimal `TEXT` outside signed 64-bit) | `NULL` |
| `3` | Float | `REAL` (IEEE 754 binary64, preserving `-0.0`) | `NULL` |
| `4` | Text | `TEXT` | `NULL` |
| `5` | Temporal `date` | Canonical ISO `TEXT` (`YYYY-MM-DD`) | `NULL` |
| `6` | Temporal `time` | Canonical ISO `TEXT` (`HH:MM:SS[.ffffff]`) | `NULL` |
| `7` | Temporal `datetime` | Canonical ISO `TEXT` (`YYYY-MM-DDTHH:MM:SS[.ffffff]`) | `NULL` |
| `8` | Storable error (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`, `#CYCLE!`, and deterministic `#LIMIT!`) | Error code `TEXT` | Human-readable error message `TEXT` |

Only values and storable errors from non-volatile, parseable, scalar formulas
whose inputs are themselves storable are written (up to `STORED_FORMULA_LIMIT`
= `140,000` linked formulas in the in-memory dependents index; further formulas
evaluate deterministically into the bounded session-local overlay without
leaving cells permanently pending). Volatile functions (`CELL`, `INDIRECT`,
`NOW`, `OFFSET`, `RAND`, `RANDARRAY`, `RANDBETWEEN`, `SHEET`, `SHEETS`,
`TODAY`), dynamic-precedent functions (`INDIRECT`, `OFFSET`, and the `D*`
database functions `DAVERAGE`, `DCOUNT`, `DCOUNTA`, `DGET`, `DMAX`, `DMIN`,
`DPRODUCT`, `DSTDEV`, `DSTDEVP`, `DSUM`, `DVAR`, `DVARP`), 3D sheet ranges,
dynamic-array/spill results (`#SPILL!`, `@`/`#`, `LAMBDA`), unparseable
formulas, non-deterministic caller time-budget errors, hidden-row-sensitive
`SUBTOTAL` / `AGGREGATE` calls, and anything reading
them stay session-local and are never persisted to `dh_calc_results`. Current
evaluator `CALCULATION_VERSION` is `11`. The [8b array argument changes](compatibility-v0.md#dynamic-arrays-in-xlsx)
invalidate earlier stored results on verification. Dynamic children stay
session-local and consume no native format upgrade. Writing derived tables changes neither
`revision`, the state token nor Undo, records no operation receipt and runs no
hook.

**Direct-access policy for v9 derived tables:** a direct SQLite reader may read
`dh_calc_results`, with the caveat that a stored result can be stale (it
reflects inputs as of the last managed calculation, or an external edit may
have changed inputs without updating the derived tables). A direct writer need
not touch any derived table: on open or refresh the service verifies block and
`sheets` digests and invalidates affected results. Deleting every row of the
derived tables is always safe and forces recalculation. Editing the derived
tables directly is not detected and is unsupported.

## Charts format v8

v8 reuses v7's schema and adds the `dh_objects` namespace `chart`. A workbook
enters v8 in the same transaction as the first chart write (`chart_create`, or
an undo or redo that writes a chart), upgrading v1-v3 to the v4 relational
catalog layout as v5 to v7 do. No operation lowers the version, including undo
of the operation that created the workbook's only chart. v1-v7 readers reject
v8, and a `chart` row in a file below v8 is rejected as `INVALID_FORMAT`.

A chart is one `dh_objects` row: `namespace` is `chart`, `id` is the chart's
identity (a UUID written by the service), `sheet_id` is the sheet the chart is
placed on, and `payload` is JSON. A chart identity names one chart in the
whole workbook: managed operations address a chart by identity alone, so the
same `id` stored on two sheets is rejected as `INVALID_FORMAT` on open and on
refresh, although the table's primary key would permit it. A workbook holds at
most 64 charts, each payload is at most 256 KiB, and charts share the catalog's existing budget of
256 rows and 16 MiB with presentation, list and record definitions.

The payload has exactly these keys:

| Key | Rule |
| --- | --- |
| `name` | 1 to 64 printable characters |
| `anchor` | `{"row": 1..1048576, "col": 1..16384}`, the cell the chart is placed over |
| `offset` | `{"x": 0..4096, "y": 0..4096}` in pixels from the anchor |
| `size` | `{"width": 64..4096, "height": 48..4096}` in pixels |
| `z` | integer from −1,000,000 to 1,000,000; higher draws above lower |
| `spec_version` | equal to `spec.spec_version` |
| `spec` | the specification, in stored form |

Specification version 1 has exactly these keys, all present in stored form:

| Key | Rule |
| --- | --- |
| `spec_version` | `1` |
| `type` | `column`, `bar`, `line`, `area`, `pie` or `scatter` |
| `grouping` | `clustered` or `stacked` for column, bar and area; `null` otherwise |
| `title` | `{"text": text or null}`, at most 255 characters |
| `categories` | `null` or `{"source": S}`; `null` for scatter |
| `series` | 1 to 64 items (exactly 1 for pie), each `{"name": {"text": text} or {"source": S}, "values": {"source": S}, "x": {"source": S} or null}`; `x` is required for scatter and `null` otherwise |
| `axes` | `{"category": {"title": text or null}, "value": {"title": text or null, "min": number or null, "max": number or null}}`, with `min` ≤ `max` when both are set |
| `legend` | `{"position": "right", "bottom" or "none"}` |

A stored source `S` is `{"kind": "range", "sheet_id", "row1", "col1",
"row2", "col2"}` with 1-based integer coordinates, the same field names as a
workbook name. A values, categories or x source is one row or one column of
at least one cell inside the grid; a name source is one cell. The service
accepts a new specification only when each values, categories or x source
holds at most 10,000 cells (1,000 for a pie's values and categories) and all
sources together hold at most 100,000 cells, but these size limits are not
part of the stored form: a row or column insert can grow a stored source past
one. Such a chart is still readable and is still maintained by structural
edits; resolve and render refuse it with the limit's code (`LIMIT_POINTS`,
`LIMIT_PIE_POINTS` or `LIMIT_CELLS`) until it fits again. Direct readers must
not assume a stored chart is within the size limits. A
source the service could not maintain through a structural edit is broken: its
four coordinates are `null`, and its `sheet_id` is `null` when its sheet was
deleted. A source is never silently repointed. REST and the SDK accept sources
as `{"kind": "range", "sheet", "ref"}` with A1 text and return both forms on
read; only the integer form is stored.

Two further source kinds are part of specification version 1; neither changes
the format version:

| Kind | Stored form | Broken form |
| --- | --- | --- |
| `table` | `{"kind": "table", "table_id": text, "column_id": text}`: one column of a structured table, by the table's and the column's identity in the relational catalog | both ids `null` (one `null` without the other is `INVALID_SPEC`) |
| `query` | `{"kind": "query", "query_id": text, "column": text}`: one column of a saved query's result, by the saved query's identity and the result column's name, non-empty | `query_id` `null`; `column` is kept |

A `table` or `query` source may be a values, categories or x source, never a
name source; a `table` or `query` name source is `INVALID_SPEC`. The managed
service breaks these sources, and never repoints them: dropping a table breaks
every source on it, a table schema change that removes a column breaks the
sources on that column, and deleting a saved query breaks every source on it.
A source `{"kind": "view", "view_id": text, "column": text}` names a column of a saved view (format v18). Deleting
the view, or the column, does not change the stored source. Such a source is broken while the view or the column is missing.
A new table or saved query of the same name does not repair a broken source.
Renaming a table, a column or a saved query, retyping a column and saving a
saved query again change no stored source. A saved query saved again without
the source's column keeps its stored `query_id`; the service reports the source
broken on read and refuses it at resolve. A table read is the whole column in
`_dh_row_id` order, and a query source is resolved by running the saved query;
neither result is stored. The size limits above are checked for these kinds
only when they are resolved.

Direct readers should treat a chart source's `kind` as open to these three
values, `range`, `table` and `query`, and should not assume a source carries
`sheet_id` or coordinates. A direct edit that drops a table, column or saved
query does not break chart sources; the service finds the target gone and
refuses the source with `SOURCE_BROKEN` when it resolves the chart.

Direct readers can rely on the payload keys above, on every specification key
being present in stored form, on sources being addressed by sheet, table,
column or saved-query identity so a rename changes nothing, and on resolved values and rendered output never
being stored. A chart's data is read from the cells, table columns or saved
query results its sources name.

A direct SQLite edit to a chart row is not validated until the workbook is next
opened, copied or refreshed. A payload whose envelope breaks the rules above
(missing or extra keys, values out of range, `spec_version` not matching) makes
the workbook `INVALID_FORMAT`, as for other catalog kinds. A specification the
service cannot read (`INVALID_SPEC`) or one with a newer `spec_version`
(`UNSUPPORTED_SPEC_VERSION`) does not block opening: the chart is listed with
that `issue`, and resolve and render refuse it with the same code. Its
specification is kept unchanged until a managed update replaces it, but
structural edits still move its anchor: a row or column insert or delete on
the chart's own sheet moves the anchor as it does for a readable chart. Nothing
replays or repairs a direct edit; chart writes raise no Python events.

## Unmaintained formulas format v7

v7 reuses v6's schema and adds the cell kind `unmaintained`. A workbook enters
v7 in the same transaction as the first cell written with that kind, upgrading
v1-v3 to the v4 relational catalog layout as v5 and v6 do; no operation lowers
the version, including undo of the edit that marked the cell. v1-v6 readers
reject v7, and an `unmaintained` row in a file below v7 is rejected as
`INVALID_FORMAT`.

An `unmaintained` cell holds a formula whose references a structural edit could
not maintain: neither the strict parser nor the lenient reference scanner can
read it (`formula.Unmaintainable`). Its `source` is the original formula text,
starting with `=`. It has no dependencies and is never evaluated; its value is
the error `#REF!` with the message "References in this formula were not
maintained through a structural edit. Re-enter the formula." A formula that
refers to it sees that error.

Row/column insert and delete, sheet rename, delete and duplicate, and move mark
a formula they scan for rewriting and cannot read, instead of rejecting the
operation. A formula on a sheet the operation does not change is marked only
when it contains an unclassified `!` (`has_sheet_reference`), since only a
qualified reference can reach another sheet; a duplicated sheet's copy is
marked, never its source. The marked cell keeps its style. The marking is part
of the operation's transaction, history and changed-cell limits, and follows
the event contract of other generated reference rewrites. The receipt adds
`unmaintained` (the first 100 `{sheet, cell}` locations after the operation)
and `unmaintained_count` when any cell was marked.

An edit request naming the kind is `INVALID_INPUT`, and operation-job staging
does not accept it. Full paste and record paste preserve the kind a clipboard
cell carries (the clipboard is client data), without translation; fill copies
it unchanged; values paste rejects its error. Editing the cell with any other
kind clears the state. `replace_all` on an `unmaintained` cell changes its
source and keeps the kind. Whole-workbook XLSX and ODS formula exports write the
source unchanged as the cell formula (ODS with the `of:` prefix and no cached
value) and report `formula.unmaintained` with severity `approximated`; the
source is written verbatim, without the sheet-identity-to-name conversion
applied to `formula` cells. A selection export in formulas mode cannot check
its references against the selection and is refused with `UNSUPPORTED_FORMULA`;
values exports reject it like other formula errors. The row is inert: a direct SQLite edit can change its
kind or source, and DataHorizon does not replay or repair it.

## Workbook names and bindings format v6

v6 reuses v4's `dh_relational(kind,id,payload)` schema and adds the catalog
kinds `name` and `binding`. A workbook enters v6 in the same transaction as the
first use of either kind; module saves never lower an existing v6 version.
v1-v5 readers reject v6, and a `name` or `binding` row in a file below v6 is
rejected as `INVALID_FORMAT`.

A `name` payload has exactly `id` (canonical UUID), `name`, `sheet_id`, `row1`,
`col1`, `row2` and `col2`. The name is a case-insensitively unique identifier of
at most 64 characters that is not a cell address, `TRUE`/`FALSE` or a function
name. The target is held by sheet identity. A broken name has `row1` through
`col2` set to null, and `sheet_id` null or the identity of a sheet whose cells
it no longer covers. A workbook holds at most 256 names.

A `binding` payload has exactly `id` and `module_id` (canonical UUIDs), `event`
(`cell_change` or `table_change`), `function` (a top-level function name),
`required` and `scope`. The scope is one of `{kind:"sheet", sheet_id}`,
`{kind:"range", range_id, sheet_id, row1, col1, row2, col2}`,
`{kind:"name", name_id}` for `cell_change`, or `{kind:"table", table_id}` for
`table_change`. A broken range scope has null coordinates. A sheet or range
scope whose sheet was deleted keeps that sheet's identity and is broken because
the sheet no longer exists; readers also accept a null `sheet_id`. A workbook holds at
most 16 bindings. The code fingerprint covers each binding without the range
coordinates, so a range scope that moves with row/column changes does not need
fresh approval; a workbook without bindings keeps its v5 fingerprint. Name and
binding rows are inert: opening, reading and copying never import or run code.

## Workbook code format v5

The first managed module save transactionally upgrades v1–v4 to v5 and reuses
v4's physical `dh_relational(kind,id,payload)` schema. The additional `module`
kind has a stable UUID, unique case-sensitive Python identifier name, source
and explicit scalar macro declarations. It belongs to the workbook rather than
a sheet. Static syntax/declaration validation never imports or executes source;
v4 readers reject module metadata. Empty code catalogs retain version 5.

Source is capped at 128 KiB, each serialized object at 256 KiB, and workbook code
at 16 modules/2 MiB within the existing 512-object/8-MiB catalog bounds. Managed
save/delete requires current state and reviewed code fingerprint, runs required
code-structure hooks and clears supported history on commit. DDL upgrades,
metadata and generated edits share rollback. Native copies preserve source and
declarations. Spreadsheet exports report executable source among native-only
omissions; whole-workbook import refuses a destination containing modules.

Execution permission is never stored in the native file. An executing service's
operator must grant the exact workbook UUID and SHA-256 of its canonical code
collection. Refresh after independent code edits recomputes the fingerprint;
changed source cannot reuse a previous grant. Normal data edits do not revoke
identical code. See the [automation guide](python-automation-guide.md).

## Structured table format v4

The first managed table creation upgrades v1/v2/v3 transactionally to v4. It adds
workbook-level `dh_relational(kind,id,payload)` metadata, independent of sheets,
plus catalog-registered ordinary SQLite user tables. Each table has stable table
and column UUIDs and `_dh_row_id INTEGER PRIMARY KEY AUTOINCREMENT` identity.
Independent SQLite inserts obtain identities without Python callbacks. API row
identities use decimal strings. Native copy/reopen validates the supported table
DDL against its catalog and streams type validation within the opening budget.
Unknown tables/triggers/schema changes remain rejected.

The first tier creates/inspects/drops empty tables through shared
managed operations, REST, CLI/SDK and Data → Tables and queries. Required handlers
must explicitly define `on_table_structure(context,event)`; hook failure rolls
back table DDL, metadata upgrades and generated cell edits together. Whole-workbook
imports reject relational destinations; sheet XLSX/ODS exports name omitted
relational objects. Selection promotion also populates a new table with reviewed
typed values and independent row identities. Record reads use bounded pages;
transactional table hooks can read/write records and participate in shared
cell/record history. Direct table formulas or sheet/table synchronization are
not introduced. Reviewed column-schema rebuilds now preserve identities and the
AUTOINCREMENT high-water mark, with atomic constraints/conversion and explicit
column loss. Populated drops require explicit loss review and run transactional
data hooks. Typed record insert/update/delete and shared history are now public.
Registered native indexes preserve column identity through rebuilds and block
dependent column/table removal. Unique column constraints retain their native
autoindex ownership. Full-table typed predicates and authenticated keyset cursors
run bounded reads; counts can explicitly be unavailable. Index builds observe
the operation deadline and cooperative cancellation. SQLite write interruption
may release the writer transaction; the engine reacquires it and checks receipt
ownership before recording the confirmed rollback.

Registered relationships now generate native same-type foreign keys to required
UNIQUE parent columns, with RESTRICT updates/deletes and catalog-owned child
indexes. No connection requires Python callbacks. This tier rejects self/cyclic
graphs and requires removing incoming relationships before rebuilding a parent.
Child rebuilds preserve outgoing constraints, indexes and identities atomically.

Ordinary open/refresh rejects external orphans. Explicit `repair:true` opens a
restricted handle: inspection reports up to 100 orphan locations; only reviewed
orphan child-key updates/deletions are admitted. Required hooks still participate,
and all relationship orphans must be resolved before commit. Repair clears
history; reopen normally afterward. Invalid scalar/schema corruption remains
separate from orphan repair. Read-only repair inspection is supported.
Read-only queries use private native snapshots and bounded, ephemeral result
spools. Saved definitions/defaults/dependencies/shape live in v4 metadata; opening
them does not execute SQL. See [saved definitions and export](#saved-definitions-and-relational-export)
and the [relational plan](relational-workbench-plan.md).

The sections below describe the earlier formats and their retained behavior.

New files use 8-KiB SQLite pages to keep common 1-KiB Text cells inline. Existing
files retain their page size; page geometry does not change the logical schema or
metadata version. See [opening performance](native-opening-performance.md) for
validation, measured capacity and explicit independent SQLite copy guidance.

Format v3 adds reserved `dh_objects(namespace,id,sheet_id,payload)` for portable
presentation and named list definitions. The first managed metadata write upgrades
transactionally; v1/v2 remain readable with their original exact schema. Older
clients reject v3. Metadata is bounded, validated on open/copy/refresh, and
independent SQLite cell access still needs no callbacks. See [the completion
contract](m3-m5-next-ten.md).

Format v2 adds explicit `date`, `time`, and `datetime` input kinds with strict ISO
sources defined in [the date/time contract](date-time-next-ten.md). The physical
schema is unchanged. New files start at v1; the first temporal write upgrades the
metadata to v2 in its parent transaction, including hook rollback. Undo does not
downgrade a file. This client reads v1/v2; older clients reject v2. Unknown versions
and v1 files containing temporal inputs are rejected without repair. Temporal
sources are checked on open, copy and external refresh within the opening budget.
Independent SQLite access still needs no callbacks and does not run hooks.

This format is experimental. No migration from future formats or production
durability qualification is claimed. SQLite foreign keys are enabled by the
engine; independent connections choose their own enforcement settings.

| Table | Purpose | Direct-access policy |
| --- | --- | --- |
| `cells` | Sparse source, input kind and style keyed by sheet ID, row and column | Ordinary SQLite reads/inserts/updates/deletes are intentional |
| `sheets` | UUID, case-insensitive name, display position | Read catalog; edit through managed operations |
| `dh_meta` | Singleton format version, workbook UUID, managed revision | Reserved |
| `operations` | Operation ID, request digest and committed receipt | Reserved |

Coordinates are one-based and constrained to 1,048,576 rows by 16,384 columns.
Managed validation also checks the stored SQLite types: INTEGER affinity and
BETWEEN constraints alone can admit fractional coordinates. Noninteger or
out-of-range coordinates are rejected on open, external refresh and copy
validation. No rounding, deletion or other automatic repair is performed.
Sheet IDs come from `sheets.id`; no Python callback is needed for cell insertion.
Name matching follows SQLite's ASCII NOCASE collation in this development tier.
`source` is UTF-8 text, limited by managed entry to 64 KiB. `kind` is `auto`,
`text`, `number`, `boolean`, `null` or `formula`. `auto` recognizes formula source
beginning `=`, finite decimal numbers, TRUE/FALSE and an apostrophe text prefix;
other source is text. `formula` preserves source beginning `=` independently of
subsequent display formatting. Explicit `text` preserves leading zeros and
empty strings. Explicit `null` has a null typed value; absence has no row.
The earlier CSV date tier stored normalized YYYY-MM-DD as `text`; those existing
inputs remain Text. See [the CSV typing contract](editing-csv-next-five.md#csv-column-typing).
`style` is a JSON object: format (`general`, `text`, `fixed2`, `percent2`,
`number`, `percent`, `currency`, `date_iso`, `date_mdy`, `date_dmy`, `time24`, `datetime_iso`), numeric precision/grouping/currency label,
font family/size/text color, wrap/bold/italic booleans, alignment, RGB fill and
legacy/per-edge borders. The additive property contracts are specified below. Applying a
format never retypes existing input. Text format changes subsequent auto entry.

For example, from an independent SQLite connection:

```sql
SELECT id, name FROM sheets;
INSERT INTO cells(sheet_id,row,col,source,kind)
SELECT id, 2, 1, '00123', 'text' FROM sheets WHERE name='Sheet1';
UPDATE cells SET source='42' WHERE sheet_id=(SELECT id FROM sheets WHERE name='Sheet1')
  AND row=2 AND col=1;
```

These changes run no DataHorizon hooks. They do not increment managed revision
or promise history. Refresh uses the long-lived connection's data_version to
rotate the state token and discard session Undo/Redo. Formula values are derived
within read snapshots rather than persisted, so reopening never trusts an old
calculation cache. There is no replay of historical changes.

For v1–v3, only the exact corresponding physical schema is accepted. Additional tables, schema edits, triggers,
metadata changes or newer versions require reopening a compatible file; the
preview does not attempt repair. User tables and managed SQL are later work.
Validation requires workbook/sheet UUIDs, valid sheet names, distinct nonnegative
integer display positions, and no orphaned cell references. External changes to
the workbook UUID are rejected by an existing engine. Independent connections
still choose foreign-key enforcement themselves; invalid stored relationships
are detected when managed access validates the workbook. Save a copy validates
the copied catalog, relationships and schema before acknowledging success.
The schema comparison deliberately restricts SQL rather than accepting writes
whose actual effects cannot yet be captured. Ordinary cell writes remain
independent of registering application functions or Python callbacks.
Only the literal `sqlite_` internal prefix is excluded from the signature;
similarly named user objects, such as `sqliteX...` triggers, are still rejected.
The managed revision remains an integer from 0 through 2^63−1. At the maximum,
new mutations roll back with `REVISION_LIMIT`; reads and snapshots remain usable.
Sheet display positions also remain signed 64-bit integers. When the maximum
position reaches 2^63−1, Add Sheet and Duplicate Sheet roll back with a durable
`POSITION_LIMIT` receipt. Reordering the current sheets compacts positions and
allows appending again. Existing data, reopening and snapshots remain usable.

Committed receipts share the data transaction. Recognized failures roll back
operation changes to a savepoint while retaining the original writer lock, then
commit the failure receipt before returning a rolled-back outcome. Another
service cannot claim the ID between data rollback and receipt storage. An
unconfirmed rollback or receipt-storage failure returns an unknown outcome.
Rejected requests before transaction admission need not have a receipt. Do not treat a missing
receipt as proof of rollback. The GUI locks further writes until a successful
lookup reconciles an unknown outcome. Session handles differ from workbook UUIDs
so a snapshot copy can be opened alongside its source.

One engine connection serializes operations for each open workbook. Engine
transactions use BEGIN IMMEDIATE and SQLite synchronous FULL with the default
rollback journal. No WAL sidecar portability claim is needed in this tier.
Snapshots use the SQLite backup API into an exclusively created destination.
The source is never overwritten by Save a copy. History is in service memory,
at most 100 operations and 16 MiB of serialized labels and cell changes across
Undo and Redo (excluding Python object overhead); it does not survive a service
restart or an external edit. Operation receipts remain in the file.

Cell borders use the native style `border: "box"` or `"none"`. The desktop
Format menu applies or clears all four edges on each selected cell using one
managed edit. Borders use the system text color with a two-logical-pixel stroke.
Per-edge patterns follow the additive edge-style tier documented below; border
color selection and merged-cell borders remain unavailable.

## Bounded recovery validation

Opening validates native schema/catalog/coordinates and SQLite quick_check in
one read transaction under a shared five-second cooperative deadline. Snapshots
include quick_check in their existing backup/validation budget. Open handles
retain filesystem identity and stop on observed path replacement/removal;
ordinary direct SQLite content edits still use the external-refresh contract.
A failed identity check around a mutation preserves its operation ID and unknown
outcome rather than claiming a receipt in a different file. Read-only inspection
through the common REST interface performs no repair, code activation or
recalculation. Process-crash fixtures and exact limits are documented in
[the recovery increment](interchange-next-five.md#native-recovery-and-failure-hardening).

Input inspection (`POST /v1/recovery/inspect`, `inputs`) checks stored inputs
without evaluating them and distinguishes three kinds of formula input:

- a `formula` cell the calculator can evaluate is valid;
- a `formula` cell it cannot evaluate but whose references the lenient scanner
  reads (an unknown function or name, a whole-row or 3D reference, an external
  reference, an array constant, as degraded imports store them), and any cell
  of kind `unmaintained`, are valid inputs. They are counted under
  `unevaluable_formulas` (each sample with its `reason`, a `formula.*` category)
  and `unmaintained_formulas`, each `{count, samples}` with up to 100
  `{sheet, row, col}` samples, and never as issues;
- a `formula` cell whose source the scanner cannot even read is an issue
  (`INVALID_FORMULA`), as before.

`inputs_valid` is true when inspection completed with no issue, so the first
two kinds leave it true.


`percent2` is an additive native-v1 style token: finite numeric fractions display
as two-decimal percentages without changing inputs/kinds. Older readers that do
not recognize it can reject that cell style; they must not rewrite the input or
silently substitute another format. See the [percentage tier](spreadsheet-next-ten.md#percentage-format-contract).

Configurable numeric display adds `format: number|percent` with optional integer
`decimals` from 0 to 15 (default 2). Precision without a format means Number;
General/Text ignore it and legacy fixed2/percent2 always remain two places.
Precision-only managed patches preserve percentage categories. This additive
style extension does not alter schema version 1, stored inputs or numeric types;
older services can reject the new properties instead of silently dropping them.

Numeric styles also accept boolean `grouping` (default false), with invariant
comma thousands and dot decimal separators. Grouping without a category means
Number; a managed grouping-only patch preserves percentage categories and their
effective precision. General/Text display ignores this metadata.

`format: currency` displays an explicit `currency` label after the numeric value.
The label is three uppercase ASCII letters, default USD; precision/grouping are
shared with Number. This metadata does not perform exchange conversion or
validate a currency registry. A precision/grouping-only patch preserves Currency.

Font styles add `font_family` (1–64 trimmed characters, no ASCII controls, comma,
quotes or backslash), `font_size` (integer 6–72pt) and `text_color` (`#RRGGBB`).
Unspecified properties use application defaults. Requested family names persist
when platform fallback renders them. These remain additive format-v1 metadata.

Per-edge styles add `border_left`, `border_right`, `border_top`, `border_bottom`:
none/thin/medium/thick/dashed/dotted. Missing edges inherit legacy box (thin),
otherwise none. Managed legacy border presets clear earlier edge overrides;
explicit new edge fields in that patch take precedence. Native metadata remains
exact; interchange can canonicalize all-thin edges to legacy box.

## Operation-job sidecars

Reviewed operation jobs use version-2 SQLite journals under
`.<native-filename>.dhjobs/`, separately from native format versions 1–3. They
retain sealed inputs, progress, admitted operation IDs and per-batch receipts.
They are bound to workbook ID and filesystem identity; copying a workbook does
not transfer an execution plan or authorize replay. Native snapshots, XLSX/ODS
and CSV exclude these journals. Explicit release removes staged data and frozen
read snapshots, while durable native operation receipts remain in `operations`.
Missing receipts do not prove rollback; unknown attempts block automatic execution
and release. See [job bounds and recovery](m3-m5-next-ten.md).

Each v2 journal stores a random `execution_id` independent of its friendly job
name; future batch IDs include that namespace. Releasing and recreating a name
does not reuse earlier native receipt IDs. Version-1 journals remain readable;
eligible journals reconcile old requests before transactional upgrade. Exact
admitted requests and IDs remain unchanged. Explicit reviewed legacy conflict
recovery retains the unrelated original receipt as `not_admitted` sidecar evidence,
without inventing a native rollback receipt. Missing receipts still block work.
This sidecar version does not change native schema versions 1–3; older services
reject v2 sidecars rather than silently downgrading them.

## Read-only SQL job tier

Query jobs do not add native schema objects. SQL accepts one SELECT/CTE over
registered user tables, named `:name` bindings and an explicit safe function
allowlist. Private snapshot connections enforce query-only authorization and
SQLite limits; reserved metadata, writes, DDL, transaction controls, attachments,
extensions and indirect pragma access are denied. SQL aliases preserve labels
and order, including duplicates; expression values retain SQLite scalar kinds.
Integers beyond the JSON exact range use `{type:integer,value:decimal-string}`.
BLOB, nonfinite and oversized Text results fail explicitly.

A snapshot may take 10 seconds, and one more for each 10 MB of the file; execution has sixty seconds. One query executes and
four jobs are retained per workbook, with five-minute lazy expiry. Result storage
is capped at 64 MiB, 100,000 rows, 1,000,000 values and 256 columns. Result labels
are bounded to 1 KiB each / 64 KiB total; Text values to 64 KiB. Pages have the
ordinary two-second / 4-MiB / 4,096-value bounds. Only complete current results
are published. New generations or managed/direct source changes make old results
stale. SQL ORDER BY controls order; otherwise order may differ across runs.
The native snapshot and SQLite temporary work disk are separate from result-spool
storage and are measured in final qualification. Table reads take no full copy.

Close cancels/releases query work. A new service has no previous query handles
and requires rerun; startup conservatively removes private directories only when
an ownership marker matches and its service process is proven dead. Unknown or
still-live owners are retained. The CLI `query run` reads all frozen ordinal pages
before returning, rather than presenting the visible page as a complete result.
Managed SQL mutations remain a later capture/behavior contract.

## Saved definitions and relational export

The v4 catalog's `query` kind stores ID/name, original SQL, typed parameter
declarations, explicit defaults, stable table/column dependencies and ordinal
result labels. Names may contain spaces. The catalog retains its 256-KiB object /
8-MiB aggregate bounds and a 64-query cap; catalog/info responses contain query
summaries, with definitions read separately. A saved query is a named read-only
result definition, not native SQLite VIEW DDL or a materialized table. A
[saved view](#typed-cell-values-format-v18) of format v18 is a SQLite view.

Definition review/open validation prepares authorized SQL with zero output rows;
outer LIMIT replacement preserves duplicate labels. No data rows or Python code
execute. Schema changes prepare affected SQL against an empty proposed schema to
catch SELECT-star expansion and new ambiguity, without rewriting stored SQL.
Referenced rename/drop/type changes block until the definition is revised or
removed. Run rechecks stored dependencies/shape and binds saved defaults only
when an invocation value is absent. GUI definition digests reject unreviewed
external definition changes. Invocation values remain session drafts unless
explicitly saved as ordinary workbook defaults. Definition mutations require
structural hook opt-in and clear history on commit; failures roll back generated
edits and catalog changes together. Structural events include the affected
object's before/after metadata as well as the retained table catalog contract.

Relational exports consume the entire table/filter or complete frozen spool,
not the loaded page. Initial CSV/XLSX/ODS export is capped at 10,000 values
including headers and the ordinary 4-MiB response. Oversize/incomplete/stale
output rejects without a partial file. Exact integers beyond 15 decimal digits
or tagged SQLite integers become explicitly reported Text. Table temporal and
Boolean values retain their kinds in XLSX/ODS; query aliases do not infer them.
CSV is UTF-8, untyped and collapses NULL/empty Text, with ISO temporal text and
no relational temporal companion. Reports list actual native-only object names.
Qt reuses QSaveFile publication and checks native aliases after final review;
the SDK/CLI use atomic protected client publication with a final state/alias
check and explicit overwrite. Native inputs and definitions remain intact.

## Wider cell styles (format v11)

Excel Fidelity Increment 3 introduces native format version `11` with **zero DDL changes**, reusing `cells.style` (additive JSON keys) and `dh_objects(namespace, id, sheet_id, payload)` with namespace `'sheet_styles'` and id `'defaults'`. Workbooks at v1–v10 auto-upgrade transactionally to v11 on the first managed write of a v11 cell style property or `sheet_styles` object; Undo never downgrades `format_version`. The v10 `dh_objects` budgets (`2,048` rows and `16 MiB` aggregate payload) are retained.

### Extended `cells.style` keys (v11)

Existing v1–v10 keys remain valid and unchanged in meaning. Additive keys and widened domains:

- **Font (`font_size`, `underline`, `strike`, `vert_align`):** `font_size` widens from integer `6..72` to `1..409` pt in `0.5`-pt half-point increments (whole values stored as integers; `< 6`, `> 72`, or `.5` values gate v11). `underline` is `"none" | "single" | "double"`; `strike` is boolean; `vert_align` is `"baseline" | "superscript" | "subscript"`.
- **Alignment (`align`, `valign`, `indent`, `rotation`, `vertical_text`, `shrink_to_fit`):** `align` adds `"justify"`, `"fill"`, `"distributed"`, and `"center_across"` alongside `"left"`, `"center"`, and `"right"`. `valign` is `"top" | "middle" | "bottom" | "justify" | "distributed"`. `indent` is an integer in `0..250`; `rotation` is an integer in `-90..90` (mutually exclusive with `vertical_text: true`); `shrink_to_fit` is boolean.
- **Borders (`border_<side>`, `border_color`, `border_<side>_color`):** All 14 ECMA-376 `ST_BorderStyle` values (`none`, `hair`, `thin`, `medium`, `thick`, `double`, `dashed`, `dotted`, `medium_dashed`, `dash_dot`, `medium_dash_dot`, `dash_dot_dot`, `medium_dash_dot_dot`, `slant_dash_dot`) are valid on cardinal sides (`left`, `right`, `top`, `bottom`) and independent diagonal sides (`diagonal_down`, `diagonal_up`). Explicit `#rrggbb` colors are stored on `border_color` (shorthand default) and `border_<side>_color`; automatic/default color is omitted.
- **Fills (`background`, `fill`):** `background` (`#rrggbb`) remains the canonical solid-fill shorthand and is mutually exclusive with `fill`. Structured `fill` holds either `{"type": "pattern", "pattern": <18 Excel patterns>, "fg_color": "#rrggbb" | null, "bg_color": "#rrggbb" | null}` (`solid` canonicalizes to `background`) or `{"type": "gradient", "gradient_type": "linear" | "path", "degree" | "left"|"right"|"top"|"bottom", "stops": [{"position": 0..1, "color": "#rrggbb"}, ...]}` (`2..16` non-decreasing stops).

### Per-sheet row and column default styles (`dh_objects(sheet_styles, defaults)`)

Each sheet with row or column default styles stores one JSON object in `dh_objects` (`namespace = 'sheet_styles'`, `id = 'defaults'`, `sheet_id = <sheet>`):

```json
{
  "styles": [{"background": "#f1f5f9", "bold": true}],
  "row_ranges": [[1, 1, 0], [5, 10, 0]],
  "column_ranges": [[1, 3, 0]]
}
```

- Coordinates are 1-based inclusive (`1..1,048,576` for rows; `1..16,384` for columns).
- `styles` holds `1..4,096` distinct, non-empty validated style objects referenced by at least one range (unreferenced palette entries are garbage-collected on write).
- `row_ranges` and `column_ranges` are strictly sorted, non-overlapping, coalesced `[start, end, style_index]` triples (at most `16,384` intervals per axis per sheet; `512 KiB` per object). When both range lists become empty, the `dh_objects` row is removed.
- Effective styles cascade property-by-property: `column default → row default → cell style`. `sheet_styles_set` updates defaults in $O(\log K)$ without rewriting `cells` rows, firing `on_change` cell hooks, or invalidating stored calculation results. Structural inserts/deletes/duplicates shift or copy `sheet_styles` cleanly across both bounded and large structural paths.
- See [excel-fidelity-increment-3-plan.md](excel-fidelity-increment-3-plan.md) and [excel-fidelity-3-capacity.json](evidence/excel-fidelity-3-capacity.json) for full contracts and measured bounds.

## Custom number formats (format v12)

Excel Fidelity Increment 4 introduces native format version `12` with **zero DDL changes**, adding verbatim Excel number-format codes to `cells.style` and `dh_objects(sheet_styles, defaults)`. Workbooks at v1–v11 auto-upgrade transactionally to v12 on the first managed write containing `format: "custom"` (or a `sheet_styles` palette entry containing `format: "custom"`); Undo never downgrades `format_version`. Workbooks at `< v12` containing `format: "custom"` or `number_format` are rejected as `INVALID_FORMAT` on open/copy/refresh without repair.

### `cells.style` and `sheet_styles` number-format contract (v12)

- Existing 12 named formats (`general`, `text`, `fixed2`, `percent2`, `number`, `percent`, `currency`, `date_iso`, `date_mdy`, `date_dmy`, `time24`, `datetime_iso`) remain valid and unchanged as backward-compatible aliases (no v12 upgrade required).
- `format: "custom"` requires `number_format`: a non-empty UTF-8 string of `1..512` characters containing no C0 control characters (`U+0000..U+001F`, `U+007F`).
- `number_format` is invalid unless `format == "custom"` and is mutually exclusive with `decimals`, `grouping`, and `currency`. Patching `format` away from `"custom"` removes `number_format`; patching `format: "custom"` removes `decimals`, `grouping`, and `currency`.
- Uninterpreted codes (passing length and control-character checks but not parsed by `format_codes`) remain valid to store verbatim so imported codes round-trip unchanged on export while rendering as `General`.
- Format-section colors (`[Black]`, `[Blue]`, `[Cyan]`, `[Green]`, `[Magenta]`, `[Red]`, `[White]`, `[Yellow]`, `[Color 1]`..`[Color 56]`) resolve via the OOXML indexed palette onto `effective_style.text_color` (overriding explicit cell/row/column `text_color` on `/range` responses without mutating stored `style`).
- Text-only custom formats (e.g. `@` or `""@`) trigger text-format entry semantics on `kind="auto"` edits just like `format: "text"`.
- Direct SQLite reads and writes remain callback-free; `PRAGMA integrity_check` and full style validation enforce the v12 contract on open and external refresh.
- See [excel-fidelity-increment-4-plan.md](excel-fidelity-increment-4-plan.md) and [excel-fidelity-4-capacity.json](evidence/excel-fidelity-4-capacity.json) for full contracts and measured bounds.

## Formula reach: error literals, extended defined names, Excel tables & AutoFilter (format v13)

Excel Fidelity Increment 8a introduces native format version `13` with **zero DDL changes**, reusing `cells.kind`, `dh_relational(kind='name')`, and `dh_objects(namespace='sheet_table' | 'auto_filter')`, alongside `CALCULATION_VERSION = 10`. Workbooks at v1–v12 auto-upgrade transactionally to v13 on the first managed write of an error-literal cell (`kind='error'`), an extended v13 defined-name field (`kind='expression'`, `scope_sheet_id`, `comment`, `hidden`, `base_*`, `> 256` names, or v13 ASCII identifiers up to `255` chars / containing `.` or `\`), a `sheet_table` object, or a standalone `auto_filter` object; Undo never downgrades `format_version`. Workbooks at `< v13` containing any v13 feature are rejected (`409 FORMAT_VERSION` / `INVALID_FORMAT`) on open/copy/refresh without silent repair.

### Error-literal cells (`cells.kind = 'error'`)

- Allowed `source` values are the 9 canonical Excel error codes: `#NULL!`, `#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`, `#NUM!`, `#N/A`, `#SPILL!`, `#CALC!`.
- On `kind="auto"` input, typing any of the 9 literals (unless the effective number format is text-only) stores `kind="error"` verbatim (case-normalized to canonical uppercase) without requiring a leading `=`.
- Evaluates to the corresponding spreadsheet `FormulaError` so `ISERROR`, `ISNA`, `ERROR.TYPE`, `IFERROR`, `IFNA`, and formula propagation behave identically to Excel.

### Extended defined names (`dh_relational`, `kind = 'name'`)

- Workbook-wide cap increases from `256` (v6–v12) to `1,024` names (`MAX_NAMES = 1_024`) at v13.
- Supports `kind: "range" | "expression"` (default `"range"` when omitted on pre-v13 payloads).
- Optional fields: `scope_sheet_id` (`null` for workbook scope, sheet UUID for sheet scope; sheet-scoped names shadow workbook-scoped names on their own sheet), `formula` (`=...`, `<= 8,192` UTF-8 bytes; required for `kind="expression"`, supports scalar constants, arbitrary formulas, relative expressions anchored at `base_sheet_id`/`base_row`/`base_col`, and `LAMBDA(...)` definitions), `comment` (`<= 1,024` chars), and `hidden` (`bool`).
- Uniqueness is case-insensitive within each `(scope_sheet_id, name.lower())` pair; workbook-scoped defined names are disjoint from workbook-unique Excel table names and Excel built-in function names/cell addresses.
- Deleting a sheet cascades deletion of names scoped to that sheet and breaks range names targeting it; structural inserts/deletes adjust both range coordinates and expression formula references across bounded and `large_structure.py` paths.

### Excel tables (`dh_objects`, `namespace = 'sheet_table'`) and standalone AutoFilter (`namespace = 'auto_filter'`)

- `dh_objects(namespace='sheet_table', id=<table_uuid>, sheet_id=<sheet_uuid>, payload=<JSON>)` stores up to `256` tables per workbook (`<= 256 KiB` per payload), disjoint in area on the same sheet and case-insensitively unique in `name` across the workbook (and disjoint from workbook-scoped defined names).
- Payload fields: `id`, `name`, `r1`, `c1`, `r2`, `c2` (1-based inclusive), `header_row` (`bool`), `totals_row` (`bool`), `columns` (1..16,384 objects with `name`, optional `totals_function`, `totals_formula`, `calculated_formula`), `auto_filter` (`bool`), `filters` (`<= 64` criteria), and optional `style` (`name`, `show_first_column`, `show_last_column`, `show_row_stripes`, `show_column_stripes`).
- `dh_objects(namespace='auto_filter', id='sheet', sheet_id=<sheet_uuid>, payload=<JSON>)` stores at most one standalone worksheet AutoFilter per sheet (`r1`, `c1`, `r2`, `c2`, `filters`; `<= 64 KiB`).
- ECMA-376 §18.2.3 structured references (`Table[Col]`, `Table[@Col]`, `[@Col]`, `[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, column spans, escaped names) resolve dynamically to sheet ranges; renaming a table or column atomically rewrites dependent formulas across the workbook.
- Stored calculation freshness bumps to `CALCULATION_VERSION = 10` and extends `sheets_digest` to cover `dh_relational(kind='name')` and `dh_objects(namespace IN ('sheet_table','auto_filter'))`, invalidating cached results automatically on direct SQLite edits while allowing static range/constant defined names and structured references to store & reuse verified precedents.
- See [excel-fidelity-increment-8a-plan.md](excel-fidelity-increment-8a-plan.md) and [excel-fidelity-8a-capacity.json](evidence/excel-fidelity-8a-capacity.json) for full contracts and measured bounds.

## Cell attachments (format v14)

Excel Fidelity Increment 5 introduces native format version `14`, adding one plain SQLite table (`dh_cell_attachments`) for per-cell **hyperlinks**, **comment threads**, and **rich-text runs** while preserving callback-free direct SQLite access (zero triggers, zero virtual tables, zero secondary indexes, and zero Python SQLite callbacks). New workbooks continue to start at v9; a writable workbook at v1–v13 upgrades transactionally to v14 via `Workbook.ensure_v14()` (upgrading through v13, creating `dh_cell_attachments`, and setting `format_version = 14`) on the first managed write of any cell attachment. Undo never downgrades `format_version`. Workbooks at `< v14` containing `dh_cell_attachments`, or v14 workbooks missing or altering `dh_cell_attachments`, reject on open/copy/refresh with `409 SCHEMA_CHANGED` (`relational.validate_schema`) without silent repair.

### SQLite table (`dh_cell_attachments`)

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

- Deleting a sheet cascades deletion of its attachments automatically via `REFERENCES sheets(id) ON DELETE CASCADE`.
- **Bounds & opening validation:** Single-pass SQL + JSON schema validation plus `PRAGMA foreign_key_check(dh_cell_attachments)` runs on open/refresh when `format_version >= 14` within the 5-second opening deadline (and under bounded `recovery.inspect_inputs` scans):
  - `64 KiB` (`65,536` UTF-8 bytes) maximum `payload` per row.
  - `65,536` maximum attachments per sheet.
  - `100,000` maximum attachments per workbook.
  - `32 MiB` (`33,554,432` UTF-8 bytes) maximum aggregate `payload` bytes per workbook.

### Attachment payload schemas (`payload` UTF-8 JSON)

- **`kind = 'hyperlink'`:** `{"target": <str>, "target_kind": "url" | "mailto" | "location" | "file", "display"?: <str>, "tooltip"?: <str>}`
  - `target`: `1..4,096` non-whitespace chars, no C0 controls (`url` requires `http://` or `https://` with non-empty host; `mailto` requires `mailto:`; `location` holds a canonical internal sheet/cell/range or defined-name target; `file` stores `file://`, relative, or UNC paths inertly). Unsafe URI schemes (`javascript:`, `vbscript:`, `data:`, etc.) are rejected (`INVALID_HYPERLINK`).
  - `display`: optional `0..4,096` chars (omitted when `null`). `tooltip`: optional `0..1,024` chars, no C0 controls (omitted when `null`).
  - Internal `location` targets rewrite automatically on `sheet_rename`, `sheet_duplicate`, and bounded/1M-cell `rows_*`/`columns_*` structural edits.
- **`kind = 'comment'`:** `{"resolved": <bool>, "entries": [{"id": <uuid>, "author": <str>, "created_at": <iso-utc|null>, "updated_at": <iso-utc|null>, "text": <str>}, ...]}`
  - One unified thread per `(sheet_id, row, col)` with `1..100` entries ordered oldest-to-newest and unique canonical lowercase UUID `id`s per thread.
  - `author`: `0..256` chars, no C0 controls; `text`: `0..16,384` chars (`\r\n`/`\r` normalized to `\n`, no other C0 controls except `\t`/`\n`); `created_at` / `updated_at`: ISO-8601 UTC string or `null`.
- **`kind = 'rich_text'`:** `{"runs": [{"start": <int>, "end": <int>, "style": {...}}, ...]}`
  - `1..512` strictly sorted, non-overlapping half-open Unicode codepoint spans (`0 <= start < end <= 65,536`, `runs[i].end <= runs[i+1].start`), stored beside plain text in `cells.source` so SQL queries, formulas, and search continue to read plain text unchanged.
  - Each `style` is a non-empty subset of v11 character font keys: `font_family`, `font_size` (`1..409` pt in `0.5`-pt steps), `bold`, `italic`, `underline` (`"single" | "double"`), `strike`, `text_color` (`"#rrggbb"`), and `vert_align` (`"superscript" | "subscript"`). Gaps between runs inherit the cell's effective font style.
  - Managed writes validate `end <= len(plain_text)` on text cells; managed text edits (`edit`, `replace_all`, values `paste`, `clear`) drop `rich_text` automatically (reversible via atomic Undo).

### Direct-SQLite policy & calculation store isolation

- **Direct-SQLite out-of-range rich-text clamping:** External SQLite tools may edit `cells.source` or `dh_cell_attachments` without DataHorizon callbacks. Invalid `dh_cell_attachments` schemas, out-of-grid coordinates, or unsafe hyperlink schemes are rejected on open without silent repair. Direct SQLite edits that shorten or change `cells.source` beneath an existing valid `rich_text` row are **never** silently repaired or rejected on open; at read/render time, runs are clamped/clipped safely to `len(display_text)`.
- **Zero `dh_calc_*` invalidation (`CALCULATION_VERSION` stays `10`):** Formulas read only `cells.source`, never `dh_cell_attachments`. Neither `dh_calc_digests` nor `sheets_digest` includes `dh_cell_attachments`, so creating, editing, or deleting hyperlinks, comments, or rich-text runs never invalidates stored formula results or wakes the calculation worker. (When `hyperlink_set` with `write_display_if_blank=true` writes text into a blank cell, that `cells` mutation invalidates dependents normally.)
- See [excel-fidelity-increment-5-plan.md](excel-fidelity-increment-5-plan.md) and [excel-fidelity-5-capacity.json](evidence/excel-fidelity-5-capacity.json) for full contracts and measured bounds.

## Data validation (format v15)

The first managed write that needs validation storage calls `Workbook.ensure_v15()`. A new file starts at v9. The writer performs earlier upgrades in the same transaction and advances `dh_meta.format_version` to 15. This step adds no table, index, trigger, virtual table or SQLite callback. Undo and deletion of the last rule leave the version in place.

Each participating sheet has one `dh_objects` row keyed by its sheet UUID, namespace `data_validation` and id `rules`. Its JSON payload is `{"rules":[…]}` in precedence order. The last covering rule applies. Managed replacement carves out the new coverage from older rules. An empty sheet catalog has no row. See the [canonical rule example](excel-fidelity-increment-6-plan.md#32-stored-rule-example) and [validator](../../service/datahorizon/validations.py).

- A rule has a workbook-unique lowercase UUID, one to 256 sorted, disjoint, inclusive rectangles in one-based row and column coordinates, and a separate two-coordinate anchor. Carving may leave the anchor outside the coverage. Relative references are translated from the anchor to the evaluated cell.
- Type, operator, two operand slots, blank and dropdown flags, input and alert visibility, titles, messages and severity are explicit. Unused operands are null. Limits are 8,192 characters per operand, 64 per title and 1,024 per message.
- Enforce 1,024 rules and 512 KiB of encoded payload per sheet and 8,192 rules per workbook. The shared v15 object limits are 4,096 rows and 32 MiB. Opening, refreshing or recovering a malformed catalog or finding this namespace below v15 fails validation. Never infer missing metadata from stored values.
- Rule-only edits leave calculation version 10 and stored calculation results unchanged. Existing values can violate a new rule. Audit them separately. Direct SQLite writes bypass application enforcement and Python handlers. Refresh does not replay changes.

Import staging introduced validation at stage version 7. The reviewed sheet geometry includes `data_validations` in its digest. Apply rechecks the rules, rewrites operands with the imported name and table mappings and stores them in the workbook transaction. Staging files are temporary and independent of the native format version.

## Conditional formatting (format v16)

The first managed write of a rule calls `Workbook.ensure_v16()` inside the write transaction. Earlier upgrades run there too. New files still start at v9. Version 16 adds no tables or SQLite functions. The shared `dh_objects` limits remain 4,096 rows and 32 MiB. Undo can remove the last rule without downgrading the file.

Each participating sheet stores one row with its sheet UUID, namespace `conditional_formatting`, id `rules` and payload `{"rules":[…]}`. Array order is priority, highest first. An empty catalog has no row. A valid stored example follows.

```json
{"rules":[{"id":"2b07f427-502d-4d1b-a641-9661e5259579","type":"cellIs","ranges":[[1,1,3,1]],"anchor":[1,1],"operator":"greaterThan","formula1":"=100","stop_if_true":false,"style":{"background":"#FFC7CE"}}]}
```

- Each rule has a unique canonical UUID across the workbook, 1–256 normalized inclusive one-based rectangles, a formula anchor, type, stop flag and type-specific fields. Separate rules may overlap. The anchor can lie outside the surviving rectangles.
- The [canonical validator](../../service/datahorizon/conditional_formats.py) limits each sheet to 1,024 rules and 512 KiB, and the workbook to 8,192 rules. It rejects malformed catalogs and version mismatches on open and refresh. Formula operands allow 8,192 characters including the leading equals sign.
- Nonvisual rules carry a sparse style patch. Visual rules carry thresholds, colors or an icon set. Results, statistics and visual positions are transient. Stored inputs, cell styles and calculation results remain independent. Direct edits run no hooks and refresh revalidates inputs without replay.
- Import stage v8 includes ordered `conditional_formats` in the geometry digest. Prepare earlier stages again. Applying a reviewed import installs rules in the same transaction as the sheets, names and cells.

## Fixed arrays (format v17)

The first successful `fixed_array_set` upgrades the workbook inside its
transaction. New workbooks still start at v9. Undo and deleting the final
array leave v17 in place. This version reuses the existing SQLite tables
and requires no triggers or callbacks. Older readers must reject v17.

Each sheet with one or more fixed arrays has one `dh_objects` row with
namespace `fixed_arrays`, id `ranges` and its sheet ID. For example,
`{"ranges":[[1,3,3,3],[1,5,1,5]]}` reserves C1:C3 and E1. Each element is
an inclusive, one-based rectangle in row, column, last row, last column
order. The list is strictly sorted and nonempty. A workbook holds at most
256 arrays and 262,144 reserved cells in total, with at most 65,536 cells
per array and 16 KiB per sheet catalog. Shared metadata limits still apply.

The upper left cell stores a parseable formula beginning with `=` in a
`formula` or `auto` input. Other cells are absent or empty `auto` inputs
with optional formatting. Explicit nulls, empty text, overlapping arrays
and overlapping merges are invalid. [Validation](../../service/datahorizon/fixed_arrays.py)
runs on open, refresh, backup validation and after managed hooks. A direct
edit never replays a change event. The calculation store includes these
objects in `sheets_digest` and keeps array projections in the session.
See [managed edits](excel-fidelity-increment-8b-design.md#managed-edits)
for moves, history and structural changes.

Whole-workbook imports carry these rectangles in each sheet's
`geometry.fixed_arrays`. The v9 review stage includes them in the
sheet geometry digest and lists the bounds in the review summary.
Prepare older stages again. The destination validates imported ownership
before structure events, and verifies the installed catalog in the
transaction after names and table references have been rewritten.

## Typed cell values (format v18)

Format 18 prepares a workbook for [live views over sheet data](live-views-design.md).
Creating the first source or the first saved view upgrades a workbook to it, also when
the view reads only structured tables. New files still start at v9.

- `cells` gains `value`, a stored generated column with the number or boolean of
  a literal cell. It is `NULL` for text, dates, times, formulas, errors and
  blanks. SQLite computes it on every write, including writes by outside tools.
  Writers must not supply it: use an explicit column list in `INSERT`.
- `dh_source_state(source_id, reason)` records whether outside readers can use a
  source. A `NULL` reason means they can. Otherwise it holds the message that
  the view raises.
- `dh_relational` gains the kind `source`, at most 1 MiB per object. It holds the
  SQL name, the defined name or sheet table it follows, the current sheet, rows
  and columns, and why it needs attention, if it does. `owns_name` is `true` if
  the source created its defined name. Only such a name moves when the source
  gets another range. `header_lost` is `true`
  after the row with the column names was deleted. A source that lost its range
  has no sheet and keeps its last known columns.
- `dh_relational` also gains the kind `view` for saved views, at most 1 MiB per
  object. `sql` holds the query with every `*` replaced, at most 256 KiB.
  `columns` holds the name of each result column, and whether it can be marked as
  JSON (`json`) or depends on a total of decimal numbers (`decimal_total`).
  `dependencies` lists each table, source and view that the SQL reads directly:
  its ID (`relation`), the IDs of the columns used, and how many `times` it is
  read. The ID of a view's column is its name in lower case. `problem` says why
  the view needs attention, or is `null`. `names` is `null` too unless there is a
  problem. Then it lists the columns that the names in the SQL meant before, each as
  `[relation, column ID, name]`, with the name in lower case. The view recovers only
  when they mean the same again. An empty list means that only the user can repair it.
- Each source and each saved view has one SQLite view of the same name.
  `saved_views.ddl` generates its text. A saved view names its result columns in
  `CREATE VIEW name(columns)`, so they do not depend on the reader. A view with a
  problem always fails with it.
- A view in the file that belongs to no definition makes the file fail to open with
  `SCHEMA_CHANGED`. A known view that is missing or has other text does not. It
  needs attention until the user restores it or its definition changes.

At most 64 views and 64 sources are stored. Views cannot read themselves. Builds
from before saved views reject a file that contains one with `INVALID_FORMAT`.

Every managed commit updates definitions, views and state in the same
transaction. Results that calculation stores later change the state without a
new revision.

SQLite cannot add a stored generated column to an existing table, so the upgrade
rebuilds `cells` in one transaction. The definition in `cell_values.py` is part
of the schema check, and a test pins its text. Changing it needs a new format
version. Files need SQLite 3.31 or later. Older DataHorizon versions reject v18.
