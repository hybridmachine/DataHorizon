# Development compatibility tier 0

This is a narrow development surface, not Excel compatibility certification.
Native inputs, styles and (at native format v9) verified non-volatile formula
results survive reopen; managed workbooks run in stored calculation mode
(`"calculation": "stored"`), where an in-process background worker prioritizes
fresh waiters and visible ranges, keeps volatile and dynamic-spill results in a
session-local overlay with UTC clock rules, and serves cells above the 140,000
linked-formula index cap through the session overlay without stranding them as
pending. Cached `/range` reads return immediately (marking unfinished formulas
`pending`), fresh reads wait up to 2 s off-lock before returning any unfinished
cells as `pending`, `/calculation/status` and `/calculation/wait` expose
progress across REST, CLI, and SDK, and synchronous/snapshot value consumers
(lists, `find(display)`, summary, record operations, charts, and values exports)
wait before pinning and return `409 CALCULATION_PENDING` on deadline rather than
substituting empty or obsolete values. Transactional hooks evaluate against
their own uncommitted edits within the operation budget. Work remains before a
complete everyday preview.

## Structured table tier

Native v4 tables preserve typed values and stable table/column/record identities.
Reviewed selection creation freezes formula values and retains source sheets;
table values do not introduce worksheet formulas or structured references.
Atomic schema reviews support renaming, nullable-column addition, explicit column
deletion, deterministic type conversion and required/unique constraints. Required
means non-NULL; empty Text remains distinct. Text equality is case-sensitive.
Lossy/invalid conversion and duplicates block Apply with record locations.

Rebuilds preserve row identities and the AUTOINCREMENT high-water mark, and clear
session history only on commit. Data-affecting conversions dispatch transactional
table-change events alongside structural events; hooks can inspect the prior
schema with `context.table_schema(table, phase='before')`. Populated table drop
requires explicit data-loss review. Rebuild/drop operations retain the ordinary
10,000-field / 8-MiB before/after / five-second tier. Typed record operations share
cell/record hooks and Undo/Redo. Full-table typed sort/filter uses authenticated
keyset pages; registered indexes preserve dependencies. Relationships use native
same-type RESTRICT foreign keys and owned indexes. Self/cyclic graphs and parent
rebuilds with incoming relationships retain explicit restrictions. Restricted
repair handles admit reviewed orphan fixes without replaying skipped handlers.

Read-only SELECT/CTEs, joins, aggregates and named typed bindings run on private
snapshots. Complete bounded query spools preserve label order, duplicate labels
and exact large-integer tags. Saved definitions retain stable IDs, declarations,
explicit defaults, dependencies and result shape. Opening a definition does not
run it. Saved views are named definitions/results, not SQLite CREATE VIEW objects
or editable/materialized tables.

### Managed SQL mutations

Single parameterized DML statements (`INSERT`, `INSERT…SELECT`, `UPDATE`,
`DELETE`, `WITH` CTEs, `ON CONFLICT DO UPDATE` / `DO NOTHING`,
`INSERT OR REPLACE` / `UPDATE OR REPLACE`, and bounded `RETURNING`) execute
against registered native tables through `POST /v1/workbooks/{workbook}/operations`
(`action: "sql_execute"`) and preview inside a rolled-back savepoint via
`POST /v1/workbooks/{workbook}/sql/preview` (which returns a `review_digest`
without running hooks). Change capture uses connection-local stdlib SQLite
TEMP AFTER triggers (zero APSW dependency, zero native format bump past v17,
zero `main` schema triggers), preserving exact SQLite storage classes and
enforcing hard in-trigger raw limits (10,000 raw events / 4 MiB charged
payload) alongside the shared record-change accumulator's semantic validation
(including canonical ISO `date`/`time`/`datetime` checks), 10,000-field /
8-MiB history budgets, `on_table_change` and workbook `table_change` bindings,
session Undo/Redo, durable idempotent receipts, and saved-query / chart /
calculation invalidation. Bounded `RETURNING` is capped at 1,000 rows / 1 MiB /
256 columns and is strictly a result projection, never a capture mechanism.

Excluded statements reject cleanly with `SQL_DENIED` or `INVALID_SQL`: DDL,
writes to sparse sheet `cells` or internal `dh_*`/`sqlite_*` tables, direct
`_dh_row_id`/`rowid`/`_rowid_`/`oid` writes and positional `INSERT` without an
explicit column list, multi-statement scripts, transaction/savepoint control,
`PRAGMA`, `ATTACH`, `OR ROLLBACK` / `ON CONFLICT ROLLBACK`, user triggers,
cascading FKs beyond native `RESTRICT`, non-allowlisted SQL functions, and
non-`:name` placeholders. Direct SQLite access remains callback-free and never
replays skipped handlers on refresh or reopen. See
[the managed SQL plan](managed-sql-plan.md) and
[300k-record qualification evidence](evidence/managed-sql-qualification.json).

Table/filter and completed-query CSV/XLSX/ODS export reads the complete frozen
scope, independent of the displayed page. This first interchange tier allows
10,000 values including headers and a 4-MiB response; larger exports reject
without truncation. Exact integers with more than 15 decimal digits use reviewed
Text fallback. Tables retain Boolean/temporal kinds; SQL expressions retain raw
SQLite scalar kinds. CSV is untyped, collapses NULL/empty Text and has no temporal
companion in this relational tier. XLSX/ODS retain supported explicit values and
literal Text. Reports name actual omitted native objects. Native Save/copy keeps
definitions, keys, relationships, indexes and data.

The [integrated verification](evidence/relational-task10.json) covers the complete
Customers/Orders example through managed REST, GUI, CLI and SDK, including a
required fixture handler and explicit independent-edit/orphan repair. Independent
CSV, openpyxl and odfpy consumers verify the complete baseline export. This is a
qualified local automated tier; physical GUI/VoiceOver, Windows/Linux and
clean-machine release acceptance remain pending. See the
[manual guide](relational-workbench-manual.md) for reproducible steps.

## Workbook Python tier

Native v5 preserves bounded Python modules and explicit typed scalar macro
declarations. Stored code is inert on open/read/copy. Approved short atomic
macros execute through REST, CLI and SDK, with required handlers and supported
sheet/table Undo/Redo. The executing service grants exact code fingerprints;
permissions do not travel in workbook metadata. CSV/XLSX/ODS omit executable
source and report native-only omissions. The
[automation guide](python-automation-guide.md) specifies limits and the database
rollback boundary for trusted Python. Approved macros and event bindings may
import sibling workbook modules (`import <module>`) under the same
`<workbook_uuid>:<code_fingerprint>` operator approval key without shadowing
Python built-ins or the standard library, and may invoke `ctx.sql(statement,
params=..., parameters=...)` inside the parent transaction broker for both
bounded read-only queries (1,000 rows / 512 KiB) and managed SQL DML
participating in change capture, hook rounds, atomic rollback, and single
Undo/Redo. Custom worksheet functions, package installation and durable
external-effect execution remain separate increments.

Native v6 adds workbook names and event bindings; see the
[workspace guide](python-workspace-guide.md). Event bindings remain native-only
(omitted from CSV/XLSX/ODS exports and listed in the report as native-only
omissions). Starting with Increment 8a (native format v13; see below), defined
names resolve directly in formulas as well as Python, binding scopes, and the
address box, and round-trip cleanly with XLSX `<definedNames>` and ODS
`<table:named-expressions>` at workbook scope (selection-scope and CSV exports
still list workbook names as omitted). Table, query, declared-list and list-view
value exports do not list names or bindings. Names that look like R1C1 references
(`R1C1`, `R2`, `C3`) cannot be created, so a later formula or interchange
mapping cannot confuse them with cell references.

## Formula surface

`+ - * / ^`, scalar Text concatenation `&`, unary signs, parentheses and comparisons `= <> < > <= >=` are
supported. Power is right-associative and binds more tightly than unary signs
(`-2^2` is -4). Numbers use finite binary64. Overflow/nonreal results are #NUM!;
division by zero is #DIV/0!. Text is not implicitly converted to a number in
arithmetic; blanks become zero and booleans become 0/1. Numeric arithmetic
includes unary signs, so `+TRUE` is numeric 1 in this tier;
SUM can consume that number while still ignoring unconverted boolean arguments.
Comparisons of blank with
blank or numeric/boolean values use zero for the blank operand. Other mixed-type
comparisons are errors, including direct Boolean/number comparisons. Explicit
numeric conversion such as `+TRUE=1` is permitted. Text comparison is case-sensitive. Formatting an empty
auto cell does not turn it into empty Text; explicitly entered empty Text remains
distinct and retains text coercion rules.
Binary operations on ranges are #VALUE! because array expressions are outside
this tier. Overlong or out-of-grid reference rows are #REF!; these errors remain
local to the formula cell and do not fail the rest of a viewport.
Non-finite literals such as `1e9999` produce #NUM! when evaluated, including as
comparison operands or IF conditions. Lazy IF still skips unselected branches.
SUM rejects overflow as it accumulates, including when used inside a comparison
or condition; a caller cannot hide a non-finite subtotal behind a finite result.

References support A1, $A1, A$1 and $A$1, rectangles and quoted sheet names such
as `'Other sheet'!A1`. Quoted sheet names escape an apostrophe by doubling it.
Copy/paste and fill translate relative components, preserving absolute ones and
quoted string contents. Unsupported transformations reject before any commit.
Whole-row/column insertion/deletion adjusts both relative and absolute targets
across sheets. Ranges expand for inserted interior members and contract around
deleted members; deleted targets and overflowing references become #REF!.
Parenthesized range endpoints retain the same membership and sheet inheritance.
The [initial contracts](initial-contracts.md) define endpoints, identity, bounds
and source-preserving rejection for unsupported syntax.
Cross-sheet ranges must remain within one sheet. Whole-column ranges, named
ranges, structured references, external workbooks and 3D ranges are unsupported.

| Function | Signature and behavior |
| --- | --- |
| SUM | Zero or more scalar/range arguments; add numeric values, ignore text, blanks and booleans; propagate referenced formula errors |
| AVERAGE/MIN/MAX/COUNT/COUNTA | 1–255 arguments; numeric/reference coercions, error counting and bounded behavior follow the [new formula tier](spreadsheet-next-ten.md#aggregate-function-contract) |
| AND/OR/NOT | Numeric/Boolean logical evaluation, explicit Text/reference rules and eager aggregate errors; see the [logical tier](spreadsheet-next-ten.md#logical-function-contract) |
| IFERROR | Two scalar arguments; lazy fallback for ordinary spreadsheet errors, with cycle/resource failures kept visible; see the [IFERROR tier](spreadsheet-next-ten.md#iferror-contract) |
| ABS/ROUND/ROUNDUP/ROUNDDOWN | Scalar numeric operations, explicit decimal rounding and [-15,15] integer digit bounds; see the [numeric tier](spreadsheet-next-ten.md#numeric-function-contract) |
| LEN/TRIM/UPPER/LOWER | One scalar; explicit invariant text conversion, Unicode code-point length/casing, ASCII-only TRIM, 32,767-character/64-KiB results; see [text tier](formula-next-ten.md#scalar-text-cleanup-tier) |
| LEFT/RIGHT/MID | Unicode scalar substrings, optional LEFT/RIGHT count, 1-based MID start, explicit numeric count rules and bounded results; see [substring tier](formula-next-ten.md#substring-tier) |
| CONCAT | 1–253 scalar/range arguments, row-major flattening, invariant Text and bounded incremental results; see [concatenation tier](formula-next-ten.md#concatenation-tier) |
| ISBLANK/ISNUMBER/ISTEXT/ISLOGICAL/ISERROR/ISNA | Scalar type/error inspection without coercion; cycle/resource failures remain visible |
| INDEX/MATCH | Scalar bounded INDEX, typed forward exact MATCH with explicit mode 0; no arrays/approximate/reference-valued results |
| COUNTIFS/SUMIFS | 1–127 aligned AND criteria, strict same shapes, matching-only sum reads, shared work bounds |
| TEXTJOIN | Scalar delimiter/flag, row-major ranges, explicit empty fields and bounded output |
| SEARCH | Unicode-folded wildcard scalar Text search, original code-point positions and bounded matcher |
| FIND | Case-sensitive literal scalar Text search, 1-based Unicode positions |
| REPLACE | Positional Unicode scalar Text replacement/insertion, bounded output |
| SUBSTITUTE | Literal non-overlapping scalar Text replacement, optional 1-based occurrence, preflighted result bounds |
| EXACT | Case-sensitive invariant scalar Text equality, no Unicode normalization or formatting |
| IFNA | Two scalar expressions, lazy fallback only for #N/A; other errors/cycles/limits propagate |
| XLOOKUP | Typed exact forward first match, lazy scalar fallback, same-shaped vectors; see [lookup tier](formula-next-ten.md#exact-lookup-tier) |
| COUNTIF/SUMIF | Explicit bounded criteria, Unicode-folded/wildcard Text, numeric Text comparisons, aligned same-shape sums and lazy matching sum reads; see [conditional tier](formula-next-ten.md#conditional-aggregate-tier) |
| IF | Two or three arguments; numeric/boolean/blank condition; evaluate only the selected branch; omitted false branch is FALSE |

Double-quoted strings and TRUE/FALSE are supported. Unsupported function or
arity is #NAME?. Invalid syntax/coercion is #VALUE!; broken addresses are #REF!,
cycles are #CYCLE!, and resource exhaustion
is #LIMIT!, including runtime recursion exhaustion. Numeric overflow remains
#NUM!. Errors retain editable source and never become an invented value.
An export with any selected formula error is blocked. Evaluation budgets include
AST work and the stored cells a formula reads (at most 4,194,304 per formula) as
well as the read's time budget. A dependency chain has no fixed depth
([stage 2](calculation-stage-2.md)). At native format v9, managed workbooks run
in stored calculation mode (`"calculation": "stored"`): an in-process
background worker prioritizes fresh waiters, visible ranges (most-recent-first),
and background sheet scans while preserving ancestor continuation stacks across
batches so deep chains evaluate linearly even when read from the tail. Storable
values and errors (including `#CYCLE!` and deterministic `#LIMIT!`, up to
`140,000` linked formulas in memory, with deterministic session-LRU overflow
above the cap) persist beside 64-row sum-mode input digests verified on open and
refresh ([stage 3](calculation-stage-3.md), [stage 4](calculation-stage-4-plan.md),
[stage 5](calculation-stage-5-plan.md)). Volatile functions, dynamic-precedent
refs, 3D refs, and dynamic-array/spill/`LAMBDA` results stay session-local with
UTC clock advancement at open, commit, and explicit recalculate. Transactional
hooks reuse verified stored results for untouched formulas while evaluating
uncommitted edits on demand. Value and snapshot consumers wait before pinning
and return `409 CALCULATION_PENDING` on deadline rather than substituting stale
or empty values. The Qt desktop reads cached tiles and refreshes visible tiles
in place as `calculation_generation` advances, polling `/calculation/status`
while verifying or pending (automatic per-tile viewport calculation jobs are
retired; explicit selection recalculation remains).

### Excel function parity update (December 5, 2026)

The [Excel function parity programme](excel-function-parity-plan.md)
([swarm design](excel-function-parity-design.md),
[audit evidence](evidence/excel-function-parity-audit.txt)) expands the shared
Python-stdlib-only formula engine (`service/datahorizon/formulas/`) from the
53-function baseline above to **495 / 532 (93.0%)** of Microsoft's published
Excel worksheet function catalog across all 15 categories (**8 of 15 categories
at 100.0% parity**: Compatibility, Database, Date and time, Engineering,
Financial, Logical, Math and trigonometry, and Statistical). The remaining
**37** catalog functions are explicitly documented in the Cannot Match register
(OLAP Cubes, M365 Rich Entity / Dot functions, cloud AI/market APIs, live HTTP /
remote `IMAGE`, Windows DLL/COM, `GETPIVOTDATA`, `INFO`, `PHONETIC`, and
locale-dependent DBCS `*B` functions) and remain protected by Increment 1's
degrade-never-block XLSX import/export contract.

The [8c results](excel-fidelity-increment-8c-plan.md) measure actual
managed calculation and cache agreement separately from registration.
The current corpus is generated. Neither vendor cohort has samples.
The new examples exercise 49 functions through edits and transfers,
including Excel date serials, Boolean caches and dynamic references.

This tier supersedes the earlier baseline limitations in this section as follows:

- **Parser & reference surface:** Adds dotted function names (`STDEV.S`,
  `T.DIST.2T`, `FORECAST.ETS.CONFINT`), omitted arguments, all 9 Excel error
  literals (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`,
  `#SPILL!`, `#CALC!`), whole-column (`A:C`) and whole-row (`1:10`) sparse
  ranges, 3D sheet ranges (`Sheet1:Sheet3!A1:B5`), parenthesized multi-area
  unions `(A1:B2, C3:D4)`, space range intersections (`#NULL!` when disjoint),
  and reference-returning calls (`INDEX`, `OFFSET`, `INDIRECT`, `CHOOSE`).
  Named ranges, structured table references, and external workbooks remain
  outside this tier.
- **Dynamic arrays, spills & `LAMBDA`/`LET`:** Adds 2D `ArrayValue`
  element-wise broadcasting/lifting, array constants (`{1,2;3,4}`), implicit
  intersection (`@`), spill references (`A1#`), `#SPILL!` obstruction and
  out-of-grid detection, `#CALC!` empty/nested array errors, lexical closures
  for `LET`/`LAMBDA`/`ISOMITTED`, eta-reduced built-in aggregators, matrix
  algebra (`MMULT`, `MINVERSE`, `MDETERM`, `MUNIT`, `LINEST`, `LOGEST`,
  `TREND`, `GROWTH`), dynamic array shaping (`FILTER`, `SORT`, `SORTBY`,
  `UNIQUE`, `SEQUENCE`, `RANDARRAY`, `TEXTSPLIT`, `HSTACK`, `VSTACK`, etc.),
  and analytical `GROUPBY`/`PIVOTBY`.
- **Standalone format-code engine & XPath:** Adds pure-Python
  `service/datahorizon/format_codes.py` backing `TEXT`/`DOLLAR`/`FIXED`
  (reusable by Excel Fidelity Increment 4) and XXE-safe pure-Python XPath 1.0
  (`formulas/xpath1.py`) backing `FILTERXML`.
- **v9/v10 calculation store, freshness & interchange:** `CALCULATION_VERSION = 9`
  (SHA-256 function-set pin verified in `tests/test_calculation_freshness.py`).
  Volatile (`CELL`, `INDIRECT`, `NOW`, `OFFSET`, `RAND`, `RANDARRAY`,
  `RANDBETWEEN`, `SHEET`, `SHEETS`, `TODAY`), dynamic-precedent (`INDIRECT`,
  `OFFSET`), 3D-ref, `@`/`#`, dynamic-array/spill/`LAMBDA`, and hidden-row-
  sensitive `SUBTOTAL`/`AGGREGATE` results stay unstorable/session-local and
  evaluate against current sheet state (invalidating on hidden-row changes). All 162
  implemented `_xlfn.`/`_xlfn._xlws.` functions and 27 `COM.MICROSOFT.*`
  OpenFormula mappings are registry-driven and verified.
- **Documented parity caveats:** Invariant English/UTF-8 parsing and formatting
  (`DATEVALUE`, `TIMEVALUE`, `VALUE`, `DOLLAR`, `TEXT`), real Gregorian
  calendar (serial 60 / `1900-02-29` → `#NUM!`) and UTC snapshot clock
  (`TODAY`/`NOW`), deterministic `CELL` info types (`address`/`col`/`row`/
  `contents`/`type`), unconditional Unicode fullwidth/halfwidth `ASC`/`DBCS`,
  Python stdlib `re` for `REGEX*`, pure-Python Holt-Winters AAA for
  `FORECAST.ETS*`, manually hidden rows wired into `SUBTOTAL` (`101–111`) and
  `AGGREGATE` (options `1, 3, 5, 7`) in Increment 2 (AutoFilter row exclusion
  in `SUBTOTAL`/`AGGREGATE` remains deferred), and clickable `HYPERLINK`
  deferred to Increment 5.

### Excel Fidelity Increment 8a — Formula Reach update (December 8, 2026)

Increment 8a ([plan](excel-fidelity-increment-8a-plan.md), [native format v13](native-format-v1.md#formula-reach-error-literals-extended-defined-names-excel-tables--autofilter-format-v13))
closes the formula-reach gaps left open above while keeping legacy multi-cell CSE
array formulas (`t="array"`) and M365 `xl/metadata.xml` (`XLDAPR`) deferred to
Increment 8b and external workbook links as a non-goal:

- **Native error-literal cells (`cells.kind = "error"`):** All 9 canonical Excel
  error values (`#NULL!`, `#DIV/0!`, `#VALUE!`, `#REF!`, `#NAME?`, `#NUM!`, `#N/A`,
  `#SPILL!`, `#CALC!`) can be entered directly, stored natively, evaluated through
  `ISERROR`/`ISNA`/`ERROR.TYPE`/`IFERROR`/`IFNA`, and round-tripped cleanly via
  XLSX `<c t="e">` and ODS `calcext:value-type="error"`.
- **Workbook- and sheet-scoped defined names in formulas:** Extends
  `dh_relational(kind='name')` to up to `1,024` workbook- or sheet-scoped range,
  constant, formula, relative, and `LAMBDA` names usable directly in formulas
  (with sheet-scope shadowing and cycle detection), maintained across structural
  edits (`bounded` and `large_structure.py`), and round-tripped via XLSX
  `<definedNames>` and ODS `<table:named-expressions>`.
- **Excel tables, AutoFilter & ECMA-376 structured references:** Stores up to
  `256` Excel tables per workbook (`dh_objects(sheet_table)`) and per-sheet
  standalone AutoFilters (`dh_objects(auto_filter)`), evaluates ECMA-376 §18.2.3
  structured references (`Table[Col]`, `Table[@Col]`, `[@Col]`, `[#All]`,
  `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, column spans), rewrites
  formulas atomically on table/column rename, wires `table_id` / `auto_filter`
  into list projections, and round-trips via XLSX `xl/tables/table*.xml` /
  `<autoFilter>` and ODS `<table:database-ranges>` (translating structured
  references to A1 ranges on ODS export).
- **Formula admission & `CALCULATION_VERSION = 10`:** Admits defined names,
  callable `LAMBDA` names, valid structured references, 3D sheet spans with
  present endpoints, whole-row/column references, and inline array constants on
  XLSX/ODS import (`ImportStage` v5); extends `sheets_digest` to cover defined
  names and sheet tables so direct SQLite edits invalidate cached calculations
  reliably.

### Defined expression origins in XLSX and ODS

Both whole-workbook writers [prepare an export copy](../../service/datahorizon/name_export.py)
of each expression. In the native evaluator, A1 without a base row or
column stays fixed. The writers make that explicit with dollar signs.
For an expression with a base coordinate, XLSX export translates relative
components to the reader's A1 origin. A workbook name with an explicit
base sheet gains a sheet qualifier on unqualified cell references. A
single fully qualified absolute expression gets parentheses to keep
it distinct from a range name on reimport. ODS carries the base cell
and sheet directly. A sheet-local definition uses its scope first.
These checks concern direct references. Strings remain literal.

The conversion report uses `workbook.defined_name` for changed formulas.
It reports an approximation if XLSX rebasing would go outside the grid,
an adjusted expression exceeds 8,192 UTF-8 bytes or the scanner cannot
establish the reference boundaries. These cases keep the original
expression. ODS also reports an approximation when a workbook name
depends on the caller's sheet in a multi-sheet workbook. The exported
base is then the first sheet. Check such formulas in the destination.
The [tests](../../tests/test_name_export.py) cover XML operands, a
separate XLSX reader, bounded and streamed output, staged import and
recalculation. Desktop Excel and LibreOffice have not been qualified.

### Keeping names distinct during edits and imports

When adding sheets, generated table and workbook names avoid the
incoming sheet-scoped names. Original sheet-specific overrides still
apply. If the replacement would refer to a local LET or LAMBDA name
in a parseable formula, the service gives the local binding and its
uses a fresh suffix. The same rule applies to bare references on a
table rename. String literals keep their original text.

Calculated column and totals formulas travel separately from the
grid in an XLSX package. Renaming a table or column updates these
expressions too. Implicit column references belong to the containing
table. A sheet copy retargets explicit references to other copied
tables after planning all replacement names. When a rewritten table
formula exceeds 8,192 UTF-8 bytes, the import, rename or copy rolls
back. The same size limit applies to rewritten defined expressions.

For surviving calculated column and totals formulas, the service
adjusts A1 references on row and column changes, sheet rename or
deletion and bounded moves. A partial range move that cannot preserve
the reference rejects the operation. A deletion can produce `#REF!`.
The receipt lists affected table names once in `broken_table_formulas`.
The Issues dock displays these separately from grid cell addresses.
See the [import](../../tests/test_import_name_capture.py) and
[table tests](../../tests/test_sheet_table_formulas.py). The
[name tests](../../tests/test_move_names.py) cover fixed targets and
caller-relative templates. See [references across edits and transfers](reference-maintenance.md)
for Cut, chart and validation sources, worksheet tables and ODS conversion limits.

### LET and LAMBDA in XLSX

The XLSX formula path translates the [parameter notation](https://xlsxwriter.readthedocs.io/example_lambda.html)
in parseable LET and LAMBDA expressions. The formula bar shows ordinary
identifiers. Each LET initializer sees only earlier bindings and outer
names. LAMBDA parameters apply to the body, with invocation arguments
evaluated in the surrounding scope. Both writers restore `_xlpm.` on
declarations and local references, including calls to local functions.
Text, sheet references, table headers and free names keep their spelling.
If stripping the marker would produce a cell address, Boolean, reserved
prefix or conflicting reference, the reader retains it. This subset of
the [XLSX grammar](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-xlsx/3d025add-118d-4413-9856-ab65712ec1b0)
does not translate optional parameter markers.

### Dynamic arrays in XLSX

The [8b preview](excel-fidelity-increment-8b-plan.md) uses calculation
version 11. Array-taking functions can apply unary signs, percentages,
arithmetic and comparisons element by element to ranges. For example,
`FILTER(A1:B3,B1:B3>10)` computes its mask from B1:B3. Ordinary top-level
`=A1:A3*B1:B3` retains the earlier scalar error. A direct range used as
the argument of a scalar-only function still follows that function's rules.

Both XLSX readers recognize a local sheetMetadata relationship and a cell
metadata index resolving to an active XLDAPR record. For a supported
`t="array"` anchor they consume the declared cache in formulas and mixed
modes. Each physical child becomes a blank edit with its style, so importing
over a selection clears those stored inputs. Absent cells are untouched.
Values mode preserves saved values, even when stale. Each covered rectangle
is limited to 65,536 coordinates. The sum of multi-cell widths per worksheet
is limited to 1,000,000. After a multi-cell anchor the reader requires
row-major order. A preceding cache, conflicting formula, overlapping dynamic
rectangle or invalid anchor rejects the package.

[Recognized producers](../../service/datahorizon/xlsx_arrays.py) include
`SEQUENCE`, `FILTER`, `SORT`, `UNIQUE`, array constants, array arithmetic
on those results and spill references. The two XLSX writers use one metadata
record and an anchor-only initial extent with recalculation requested.
`@` and `#` map to `_xlfn.SINGLE` and `_xlfn.ANCHORARRAY` in parseable
expressions. Single-cell consumers may also carry this metadata. A selection
export still refuses references to variable spill extents.

The readers also accept XLDAPR references confined to the anchor for
`LAMBDA`, `REDUCE`, `SWITCH` and `XLOOKUP`. These calls alone cannot claim
adjacent cached cells. For multi-cell results the readers follow array
producers through LET bindings, immediate LAMBDA calls and conditional
branches. XLOOKUP with a vector of lookup keys can also claim its spill.
A locally bound function named `FILTER` or
`SEQUENCE` has no built-in array privileges.

Unrecognized metadata and array expressions outside this subset
retain the reported fallback (`formula.array` or a specific formula issue).
Formulas mode may leave a blocking cache in those cases. Mixed mode prefers
a usable cache for unsupported expressions. What-if data tables retain
their reported fallback. The tests use generated files.

### Fixed arrays in native workbooks

The [v17 catalog](native-format-v1.md#fixed-arrays-format-v17) reserves a
fixed result area. With `fixed_array_set`, `=A1:A3*B1:B3` can calculate
three products. A single-cell `=SUM(A1:A3*B1:B3)` can sum those products.
Results repeat unit axes, clip excess rows and columns and pad incomplete
non-unit axes with `#N/A`. The fixed formula does not resize. A reference
such as `C1#` to its anchor uses the scalar fallback. To read the whole
result use the original rectangle.

Use the shared operations endpoint to set or delete the entire array.
A new rectangle can retain an identical formula at its anchor. Other
stored inputs and merged ranges block creation. Structural changes that
cannot maintain a fixed formula fail before the after-hooks run.
Range reads return absolute `fixed_arrays` rectangles that intersect the
requested coordinates. Full clipboard transfer of a fixed formula is
unavailable. Use values, formats or a whole-array move.

In the desktop, use [fixed array entry](../user/content/guide/spreadsheets/formulas-and-calculation.md#fixed-arrays)
on a visible source rectangle. Use Edit → Select fixed array from any
result before editing in the formula bar or clearing the entire array.
List projections use the original sheet coordinates for ownership and
cannot change the array. Ordinary input editing stays disabled on members.

### Fixed array transfer

Whole-workbook XLSX and ODS imports preserve supported formulas and
rectangles in formulas and mixed modes. The v9 import stage carries the
same geometry as the bounded preview. XLSX requires an array formula
with an explicit `ref` starting at the anchor and no cell metadata index.
ODS requires both matrix dimensions. The readers retain child formatting
and discard the old result caches only for recognized formulas. Conflicting
formulas, overlapping reservations and ambiguous repeated ODS runs fail
preparation. Selected-sheet imports keep the reported fallback. Values
mode keeps the supplied caches without reserving cells.

Both XLSX writers emit the complete fixed extent and request recalculation.
Both ODS writers emit the matrix spans. The bounded ODS writer includes
available result caches and the streamed writer omits caches with a report.
Formula export refuses a partial reservation, a record projection containing
an array, or a fixed formula that ODS cannot translate. Values export uses
calculated results within existing snapshot limits. Desktop authoring and
qualification against vendor-saved workbooks remain open.

## Import and export

| Feature | Native v1/v2 | CSV import / export | XLSX | ODS |
| --- | --- | --- | --- | --- |
| Typed values | Preserved; temporal inputs upgrade to v2 | Native temporal column conversions; optional hash-bound type companion | Native ISO dates/times; supported formatted serials use 1900/1904 epochs | Native ISO dates/datetimes and sub-day clock durations |
| Leading-zero text | Preserved | Preserved as text; CSV receivers may infer types | Preserved as Text | Preserved as Text |
| Formula source | Preserved | Literal Text / evaluated values | Every formula kept (unevaluable ones reported) or replaced by caches by mode | As XLSX; canonical OpenFormula syntax; syntax it cannot translate (such as powers) is kept as text or replaced by the cache, and reported |
| Supported styles | Preserved | Destination styles retained / omitted | Native direct styles mapped; unsupported display reported | Native direct styles mapped; unsupported display reported |
| Sheets | Preserved | At selected cell / selected rectangle | One sheet at destination, or the whole workbook (bounded or large path) / one rectangle or the whole workbook | As XLSX |
| Code / queries / relationships | Planned metadata | No code activation / omitted | Omitted and reported; no code activation | Omitted and reported; no code activation |

CSV import supports explicitly selected UTF-8 (optional BOM), UTF-16 (required
BOM), Windows-1252 and Latin-1, with strict decoding. The GUI offers comma,
semicolon, tab and pipe delimiters; the API accepts one character excluding
quotes, NUL and line endings. Import preview is bounded by 10,000 cells/records,
3 MiB of raw bytes and decoded UTF-8, 64 KiB per cell and a 4-MiB complete JSON
request/response. Text is the default. Explicit per-column Number/Boolean uses
native strict conversion and precision rules; dates require YYYY-MM-DD,
M/D/YYYY or D/M/YYYY and normalize to native ISO dates. Explicit ISO time/datetime columns are supported. A header option retains the
first record as Text. Invalid conversions block Apply and never fall back to
Text; users can explicitly change the type and review again. See
[CSV controls](editing-csv-next-five.md#csv-encoding-and-delimiters) and
[typing details](editing-csv-next-five.md#csv-column-typing).
Exports use round-trip-safe numeric text rather than the grid's display rounding.
Empty text, NULL and absence all map to
an empty CSV field; this loss is inherent in the initial values-only tier.
Native snapshot copies preserve the distinction. TSV clipboard input currently
uses literal tab/newline separation; embedded delimiters require CSV import.

Percentage presentation now has an explicit [percent2 tier](spreadsheet-next-ten.md#percentage-format-contract), preserving numeric fractions and native input types through formatting, history and XLSX/ODS.

## Editing and presentation

Supported: typed entry, full/value/format paste, copy/fill reference offsets,
explicit numeric series, cell/range Undo/Redo, source-preserving styles, bounded
sheet duplication/reorder, and limited rename/delete. Cut is an atomic same-sheet
move with bounded reference retargeting; see the [move contract](editing-lists-next-ten.md#formula-aware-cut). Structure
operations clear Undo/Redo and are restricted with active required handlers.
Cut rejects values-only and formats-only paste; Copy supports both. Absent
clipboard cells clear inputs while values-only paste retains destination styles;
explicit empty Text remains text. Values-only paste rejects formula errors or
pending results atomically.
Full paste preserves stored input kinds independently of copied number formats;
a number displayed with Text formatting remains a number, and apostrophe-escaped
Text retains its escape and displayed value.
The grid and formula bar preserve explicitly typed Text during edits, including
CSV-imported identifiers and formula-looking text. Automatic entry remains
available for cells stored with automatic typing.
Sheet rename retargets qualified names across sheets while retaining stable UUID
references. The bounded parser, source/scan limits and required-hook exclusions
are recorded in [the editing contract](editing-csv-next-five.md#sheet-rename).
Sheet duplication retargets copied explicit self-references (names and UUIDs),
leaves unqualified references local to the copy, and preserves other-sheet
targets. Only the copied cells are scanned. The reference scanner maintains
supported references inside unevaluable formulas and reports unmaintained ones.
Sheet deletion replaces surviving references to the deleted sheet (including
UUIDs and inherited ranges) with permanent #REF! errors and reports locations.
Deleted inputs and rewritten formulas share the 10,000-cell ordinary edit limit.
See [the deletion contract](editing-csv-next-five.md#sheet-deletion).
Literal exclamation marks in strings
and formula error tokens such as #REF! are not sheet separators; copied broken
references retain their error without blocking these operations.
Row and column insertion and deletion are available from the Sheet menu and the
shared operation API. Inserting beyond the grid edge rejects any shift that
would discard a stored cell. A successful structural edit clears history.
Oversized row/column edits and sheet duplication/deletion require explicit
confirmation and run as atomic background jobs. Their receipts report affected
references. The same workbook state, structural hooks and native metadata rules
apply throughout the transaction. A confirmed job raises the structural event
and delivers no per-cell change events for the cells it moves; edits authored by
its handlers keep their ordinary change events. [Large structural edits](excel-fidelity-increment-9-plan.md)
Wrap/borders are native styles; sizing, hiding and freezing use local view state
as described below.

Lists are explicit presentation projections over source row coordinates, capped
by the 10,000-cell ordinary scope. The [criteria editor](editing-lists-next-ten.md#expanded-criteria-editor)
and [read jobs](m3-m5-next-ten.md) allow eight keys and eight AND filters.
Ordinary list evaluation supports up to 64 filters and eight keys.
Ascending order groups numbers, dates and datetimes, times, case-sensitive
Text, Booleans, stored errors by code, then blanks and NULL. Empty Text
stays in the Text group. Descending reverses the key order. Equal rows
retain source order. An automatic input such as `#ref!` stored by an
external writer in a v13 workbook sorts as the error `#REF!`. An explicit
Text input with the same spelling still sorts as Text.
A formula failure in any sort key of a matching row
blocks the result, even for a single match. A list header is explicit.
Filter edits can remove a record from the view. Clear restores the source
sheet. Declared lists support reviewed bulk edits by stable record ID.
Saving an edited cell keeps its source row and column selected through resorting
while that row remains visible. If a filter removes it, select the first
remaining row. Invalid non-object filter/sort criteria return a validation error.

Find supports case-sensitive literal substring search over source or display,
returning a full-scope count and state-checked pages of up to 500 locations in row-major order. Later pages require the initial state. Replace All runs
in one managed transaction. Display replacement supports Text only and preserves
its type and apostrophe escape. Unchanged replacements do not rewrite inputs.
Use source replacement for numbers, booleans and formulas; their displays may
be rounded or derived.
Regular expressions and case-folded replacement are not implemented.

Text wrapping is a stored boolean style. The GUI measures loaded visible preview
text within 64 rows × 16 columns and caps automatic row height at 260 pixels;
full text remains available in the source editor.

Row/column sizing, sheet defaults, hidden rows/columns, and frozen panes
persist **native-first** in `dh_objects(presentation, view)` (format v10, with
local desktop `QSettings` fallback for read-only and `< v3` files). Fit
measures only loaded visible previews; see
[the sizing limits](everyday-next-five.md#row-and-column-sizing).

Hide/unhide marks gaps with Show all controls and updates native `presentation`
hidden ranges (driving `SUBTOTAL` 101–111 and `AGGREGATE` options 1, 3, 5, 7).
GUI range operations intersecting hidden sections are blocked; CSV import
requires unhidden sections. Managed API coordinates are unchanged.

Freeze panes support editable frozen rows and columns with shared cached values,
merged-cell spans (`QTableView::setSpan`), synchronized headers, and native
persistence. Multiple frozen rows/columns are bounded to **64 rows × 26 columns**
at native format v10 (`16 × 8` on `< v10`); see
[Increment 2 plan](excel-fidelity-increment-2-plan.md). Merged cells, sheet tab
colors, and hidden sheets (`LAST_VISIBLE_SHEET` invariant) are native v10
features authored across Desktop, REST, CLI, SDK, and XLSX/ODS interchange.

### XLSX and ODS input tier

Increment 1 of the [Excel fidelity programme](excel-fidelity-plan.md) (built
November 11, 2026; [section 15](excel-fidelity-plan.md#15-increment-1-as-built-rulings-and-known-limitations)
records its rulings) replaces the earlier block-on-anything tier. This is the
current contract; the earlier stages are recorded in the
[interchange](interchange-next-five.md) and [workbook](workbook-next-five.md)
documents.

**Degrade, never block.** A valid package always prepares. Sheets DataHorizon
cannot hold (chart, dialog and macro sheets) are left out, each reported as
`workbook.feature` `chart_sheets`, `dialog_sheets` or `macro_sheets` with the
sheet as sample; formulas referring to one are references to a missing sheet.
Choosing such a sheet at selection scope is `INVALID_ARGUMENT`, and a package
with no worksheets at all prepares with nothing to apply (`can_import` false).
A cell or feature DataHorizon does not support is kept in another form, approximated or left out,
and each such item is itemized in the conversion report before Apply. Only a
malformed or unsafe package rejects: bad ZIP or XML, DTDs or entities, non-UTF-8
parts, encryption, broken relationships, duplicate cells, broken shared-formula
groups, invalid style or string indexes, or a bound exceeded (`LIMIT`).

**Modes.** `formulas` keeps every formula; one DataHorizon cannot evaluate is
stored as a formula that shows an error naming the reason and starts
calculating when the function is added. `mixed` (the desktop default) keeps the
formulas DataHorizon can evaluate and replaces the others by their cached value
when one exists. `values` keeps only cached values; cache freshness cannot be
verified. Export always writes formulas without cached values (the bounded
selection export can also write values).

**Exporting formulas.** A whole-workbook export in `formulas` mode, bounded or
large, writes every stored formula, so a workbook imported in `formulas` mode
always exports. To XLSX, a formula DataHorizon can evaluate is written as
before; any other is written as stored (with `_xlfn.` prefixes and sheet names
in place of sheet identities) and counted in one `unevaluable` entry per reason
(`formula.name`, `formula.external_reference`, `formula.unsupported_reference`,
`formula.unsupported_function`, `formula.array`, `formula.syntax`, …); one whose
references cannot even be read is written as stored with an `approximated`
`formula.syntax` entry, as `unmaintained` cells are. To ODS, a formula that
translates to OpenFormula is written as before; one that does not is not
written as a formula, since an XLSX-dialect source is not OpenFormula: the cell
takes its current value when the engine has an error-free one (bounded export;
`formula.unsupported_syntax`, `converted`), and is otherwise written empty
(`formula.unsupported_syntax`, `omitted`; always so in the large export, which
evaluates nothing). A translated formula without an error-free current value
is written without a cached value in the bounded export too
(`formula.cache_omitted`). Selection-scope export stays strict: it refuses a
formula it cannot check against the selection. A `values` export still needs a
current, error-free value in every cell; its `CALCULATION_ERROR` names the
first 100 blocking cells (`cells`, `blocked_count`).

If a streamed ODS export writes no cell formulas, its scope report says
so. For example, a workbook containing only a number and
`=DETECTLANGUAGE("hello")` retains the number and reports the formula
cell as omitted with its location. The native workbook keeps both
inputs. The XLSX writer retains the formula with its `_xlfn.` prefix
and reports that DataHorizon cannot evaluate it.

**Formats.** Transitional and strict (ISO/IEC 29500 strict namespaces) XLSX and
ODS 1.3. The 9 canonical Excel error-literal cells (`#NULL!`..`#CALC!`) import
and export natively as `cells.kind = "error"`; only unrecognized error tokens
convert to Text and report `cell.error_value`.
Formulas are read with a lenient reference scanner, so references inside
formulas DataHorizon cannot evaluate are still maintained by structural edits;
a formula the scanner cannot read becomes the `unmaintained` kind (native format
v7, see [native formats](native-format-v1.md#unmaintained-formulas-format-v7))
when a structural edit touches its sheet, and is exported unchanged with a
report entry. Recovery inspection counts the formulas a degraded import stores
(unevaluable but scannable, or `unmaintained`) as valid inputs under
`unevaluable_formulas` and `unmaintained_formulas`, not as issues; only a
formula source the scanner cannot read is an issue (see
[native formats](native-format-v1.md#bounded-recovery-validation)).

**XLSX packages LibreOffice reads.** Four leniencies follow LibreOffice, whose
own test files need them. A row or cell written without its optional `r`
attribute takes the next position: a row follows the previous row and a cell
the previous cell of its row. A row index is read as a decimal number (`0005`
is row 5); after one that is not a number on the grid, a row or cell without
its reference rejects. Part names written with backslashes
(`xl\workbook.xml`) are read as the forward-slash names. A cell style index
past the end of `cellXfs` is read as unstyled and reported
(`style.named_style`, `omitted`). A workbook `<sheet>` whose relationship id
names no relationship has no part: it is left out and reported as
`workbook.feature` `sheets_without_part`, like the sheet kinds above. A cell
reference that is present but not an A1 address, a cell off the grid and a
sheet relationship of an unknown type still reject.

**ODS packages LibreOffice reads.** Three leniencies follow LibreOffice, whose
own test files need them. The `mimetype` entry must exist and hold exactly the
spreadsheet type, but it may be compressed or stored after other entries. A
cell style, parent style or number style that the file references without
defining is ignored and reported (`style.named_style` or `style.number_format`,
`omitted`); `number:boolean-style` is a known data style. A `table:table`
named like `'file:///other.ods'#Sheet1` (a quoted URL with a known scheme, `#`
and a sheet name) is LibreOffice's cache of another document's sheet: it is not
imported as a sheet, takes no sheet index, and counts as one
`external_references` item together with its own `table:table-source`. Any
other quoted name, such as `'FY2025'#Actuals`, is a sheet. Encrypted packages, sheet names outside
the native rule (longer than 31 characters, or absent) and the size limits
still reject.

**The report.** Each entry has a category, a severity (`converted`,
`approximated`, `omitted`, `unevaluable`), a detail, a count and up to 100
samples (`{sheet, cell}`; a sample without a cell stands for a whole sheet,
one without a sheet for the workbook). The 200-entry cap includes
any `report.truncated` summaries. The report keeps the earliest details
and groups the remaining counts by severity at the end. Each severity
total includes its summary and is a lower bound when any of its entries
has `at_least: true`. The tree reader (bounded path) and the streaming reader
(large path) produce the same entries with the same counts; only the order of
samples (and of entries that tie when sorted) can differ, for shared-formula
members stored before their master, which the streaming reader converts at the
end of their sheet.

| Category | Meaning |
| --- | --- |
| `cell.*` | A cell value converted or skipped: `error_value`, `invalid_value`, `missing_cache`, `number_out_of_range`, `text_too_long`, `unsupported_type`, `date_conversion` |
| `formula.*` | A formula kept unevaluable, replaced by its cache or skipped: `unsupported_function`, `name`, `missing_sheet`, `external_reference`, `unsupported_reference`, `syntax`, `unsupported_syntax`, `array`, `data_table`, `untranslatable`, `unmaintained` (export), `cache_omitted` and `display_not_evaluated` (large export) |
| `style.*` | Formatting outside the native style tier: `number_format`, `font`, `fill`, `border`, `alignment`, `named_style` |
| `sheet.geometry` | A sheet-geometry conversion, clamp, or skipped invalid/over-cap item during import: `row_height_clamped`, `column_width_clamped`, `frozen_panes_clamped`, `very_hidden_sheet`, `all_sheets_hidden`, `invalid_merge_range`, `overlapping_merge_range`, `merges_limit_exceeded`, `size_ranges_limit_exceeded`, `hidden_ranges_limit_exceeded` |
| `sheet.auto_filter` | An AutoFilter criterion or predicate approximated on import (unsupported OOXML `top10`/`dynamicFilter`/`colorFilter`/`iconFilter`, `sortState`, multi-value or OR criteria, or > 64 criteria) |
| `sheet.hyperlink` | A cell hyperlink omitted (unsafe/unsupported URI scheme, malformed `ref`, unresolvable target, or over-cap) or approximated (multiple links in one ODS cell collapsed to the first link) |
| `sheet.comment` | A cell comment approximated (rich formatting inside comment flattened to plain text, truncated text/entries, or multi-entry comment thread flattened on ODS export) or omitted (over per-sheet attachment cap) |
| `sheet.rich_text` | Per-cell rich-text runs approximated or omitted (over-cap or invalid spans) |
| `sheet.feature` | A worksheet feature not imported; the detail is its feature id (`conditional_formatting`, `data_validation`, `hyperlinks` (only when unimported/over-cap), `comments` (only when unreadable/unimported), `excel_tables` (only when invalid/over-cap), `auto_filter` (only when omitted/unparseable/over-cap), `outline`, `row_column_styles`, `split_panes`, `sheet_view`, `tab_colour` (only when unresolved/invalid), `sheet_protection`, `page_setup`, `phonetic`, `drawings` (not reported for a drawing that held only charts; see [Charts](#charts)) and others); the count is items (ranges, rules, links, rows or columns) |
| `workbook.feature` | A workbook feature or package part not imported: `defined_names` (only when invalid/colliding/over-cap), `external_references`, `workbook_protection`, `calculation_settings`, `pivot_tables`, `vba`, `custom_xml`, `phonetic`, `rich_text` (only when unimported) and others |
| `chart.*` | A chart converted or skipped on import: `chart.converted` and `chart.skipped`, see [Charts](#charts) |
| `report.truncated` | Further items grouped into one summary per affected severity within the 200-entry cap |

The [specification coverage table](excel-spec-coverage.md) lists every
SpreadsheetML element with the entry it produces. Features in their default form
(Excel's, openpyxl's and LibreOffice's default margins, page setup and header
and footer, a view without panes, row heights and column widths that are not
custom, `dimension`) produce no entry. Auxiliary parts read only for the report
never reject a valid file. Any problem reading an ODS `settings.xml`, a DTD or
entity included, skips pane detection and is reported
(`view_settings_unreadable`). An unreadable XLSX sheet relationship part is
reported (`relationships_unreadable`), but one with a DTD or entity rejects the
file. A workbook relationship typed as a worksheet whose part is a chart sheet
is an inconsistent package and rejects.

A count no valid file can reach rejects with `LIMIT` (more `<col>` elements
than 16,384 columns, more rows than 1,048,576, more merged ranges, hyperlinks
or validation rules than 1,000,000 in a sheet); a count kept only for the
report that reaches a scanner bound saturates instead, and its entry carries
`at_least: true` and reads "at least N" (for example more than 65,536 distinct
ODS validation names in a sheet). Section 5.2 of the
[fidelity plan](excel-fidelity-plan.md#52-size) lists every bound.

**Two paths.**

| | Bounded path | Large path |
| --- | --- | --- |
| Scope | Selection (one sheet at an offset, or one rectangle) and whole workbook | Whole workbook only |
| Transport | base64 in a JSON body of at most 4 MiB | `PUT /v1/uploads/{upload}` raw body (or `source_path` on the same machine), staged preparation job, `GET /v1/exports/{export}` download |
| Limits | 10,000 stored cells, 64 worksheets for a whole workbook (chart, dialog and macro sheets do not count; a selection can name any worksheet), 3 MiB package, 16 MiB expanded, 384 parts (enough for this service's own bounded export of 64 sheets and 64 charts, 325 parts), 100,000 XML nodes per part | 1,000,000 stored cells, 255 worksheets, 48 MiB package, 256 MiB expanded, 4,096 parts, 1 MiB of XML per cell or record, 65,536 shared-formula groups open at once per sheet, 300 s per phase, 2 concurrent uploads and downloads, 1,024 distinct styles per export |
| Review | Every prepared cell | The report and a bounded sample; cells are staged on disk |
| Apply | One managed edit (selection) or one atomic `workbook_import` | One atomic `workbook_import` from the stage |

Whole-workbook import defaults to `target=replace_empty`. This requires
[one empty sheet](initial-contracts.md#whole-workbook-import-destination)
with no stored cells, sheet settings or workbook objects. Extra blank
tabs and saved formatting also block replacement. `target=add_sheets`
appends the sheets when no name collides (`SHEET_NAME_CONFLICT` otherwise).
Either mode runs in one transaction and clears history. It raises the
structural event and no per-cell change events. An activated required
handler that has not opted into structural events blocks the import
before any change. Export streams sheet by sheet from one read snapshot
of the native file.

Single-sheet import at a selection carries cell inputs and formatting,
supported charts, hyperlinks, comments and rich text. A blank cell can
carry a link or comment without gaining a stored input. Sheet geometry
stays with the destination. The selection applies as one managed edit
and participates in Undo and Redo. These three actions return an optional
`changed_attachments` count for net changes by coordinate and kind.
Replacing a link counts once. An unchanged set omits the field.

The large-path limits were measured on November 11, 2026 on an Apple M1
MacBook Air with 8 GB (macOS 26.6.2, Python 3.14.6, SQLite 3.53.4, warm cache)
and hold for that host only; see
[section 5.2 of the fidelity plan](excel-fidelity-plan.md#52-size) and the
[evidence](evidence/excel-fidelity-1-capacity.json). XLSX qualified at
1,000,000 cells (slowest phase 30.9 s, peak service RSS 93 MB). ODS qualified at
500,000 cells with the generated standard mix; at 1,000,000 cells it qualified
only for a mix without long text, because DataHorizon's ODS export of the
standard mix exceeds the 256-MiB expanded limit and is rejected with `LIMIT`.
On December 15 the [packed file checks](evidence/interchange-capacity-recheck.txt)
also exercised a single column of long text at exactly 48 MiB. Both
formats kept every input through export and reimport. At 48 MiB plus
one byte and at 64 MiB the SDK refused upload and the service rejected
local path preparation. OS-cold opening and other hosts remain unmeasured.

**Clients.** REST with OpenAPI; the SDK's `prepare_spreadsheet_file`,
`import_staged` and `export_spreadsheet_file`; the CLI's `import-spreadsheet`
and `export-spreadsheet`; the desktop's File import and export with a grouped
report review (see the [automation guide](python-automation-guide.md#importing-and-exporting-workbooks)).

**Evidence.** The [interchange scorecard](evidence/excel-fidelity-scorecard.json)
covers 69 files including 30 saved by LibreOfficeDev Calc. All three
import modes accepted every file and reported all listed unsupported
features. No Excel-saved files have been checked.

### LibreOffice Calc interchange

The [Calc examples](../../tests/fixtures/corpus/README.md#libreoffice-calc-saves)
use one headless development build. The following behavior applies
to both bounded and streaming transfers.

- XLSX export writes `ISO.CEILING`, `NETWORKDAYS.INTL` and `WORKDAY.INTL`
  without a prefix, following the [Microsoft formula grammar](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-xlsx/3d025add-118d-4413-9856-ab65712ec1b0).
  Import still reads older prefixed calls. Recognized prefixed functions
  use uppercase native names. ODS import and export map `CEILING` and
  `FLOOR` to `COM.MICROSOFT.CEILING` and `COM.MICROSOFT.FLOOR` so Calc
  uses the same rounding rules for negative inputs. ODS import also
  accepts legacy `_xlfn.` spellings of `ISO.CEILING`, `ISOMITTED`,
  `NETWORKDAYS.INTL` and `WORKDAY.INTL`. At Info!B13 formulas and
  mixed import calculate FALSE for a supplied blank reference. Values
  mode keeps Calc's saved `#NAME?`.
- A marked ODS error with an empty string attribute takes its code from
  the displayed paragraph. Explicit string results such as the text
  `#N/A` remain Text. For legacy unmarked formula caches the existing
  error-code heuristic still applies.
- Repeated empty ODS cells named `Default` ending at column XFD use
  inherited formatting when their only mapped properties are font family,
  size or bottom alignment. The report counts affected blanks under
  `style.named_style`. Where a row or column has a different
  `table:default-cell-style-name`, dropping the explicit `Default`
  reset can expose that row or column's fill or number format on future
  entries. A selected-sheet import leaves existing destination cells at
  the skipped positions untouched.
  Interior runs, cells with additional attributes or children, fills,
  borders and numeric formats retain the ordinary storage limits.
- Plain text links use their label directly in the ODS paragraph.
  This includes empty labels and formula results exported as text,
  whether requested as values or converted during a formula export.
  Calc can ignore a link when the cell also defines a string value.
  Labels with rich formatting, leading, trailing or repeated spaces,
  tabs or line breaks retain the explicit value and markup. The export
  report warns under `sheet.hyperlink` that Calc can lose the link.
  A retained formula with a text cache keeps the cache and reports
  that Calc may discard the hyperlink. Calc can display the destination
  URL for an empty label.
- XLSX validation ignores a zero placeholder in `formula2` for lists,
  custom formulas, unrestricted input and single-bound comparisons.
  A zero bound on `between` or `notBetween` remains part of the rule.
  Conditional formats read attributes applicable to each rule type.
  ODS extension rules can use an unambiguous style display name when
  the internal style name differs. Unknown styles still cause an omission
  report. The [reopen check](evidence/calc-reopen.json) inspects saved
  rules and results. Visual appearance remains unverified.

### Charts

Chart import was built on November 14-15, 2026 on branch `claude/charts-import-view`
(merged to `main` through pull request 140; the design is [charts-import-view-design.md](charts-import-view-design.md)).
The development preview imports charts from XLSX (DrawingML `c:chartSpace`
reached from a worksheet's drawing) and ODS (a `draw:frame` holding a
`draw:object` with a `chart:chart` sub-document) as native charts, and the
desktop draws them view-only ([status](implementation-status.md#charts-import-and-view-only-display--november-15-2026)).
Desktop chart authoring was built later, on November 15-16, 2026, on branch
`claude/charts-authoring` (not merged; [status](implementation-status.md#charts-desktop-authoring--november-16-2026)).
Chart export was built on November 15, 2026 on branch `claude/charts-export`
(not merged; the design is [charts-authoring-export-design.md](charts-authoring-export-design.md#6-export),
the record is the [status](implementation-status.md#charts-export--november-15-2026)
and the [evidence](evidence/charts-export-verification.txt)); see
[Chart export](#chart-export) below. Neither is a qualified cross-platform
release. CSV carries no charts.

Cached values in the file (`c:numCache`, `c:strCache`) are never used as data;
the chart reads the imported cells, so in `values` mode it reads the cached
cell values.

**What an imported chart keeps**

| In the file | Native result |
| --- | --- |
| Bar chart, vertical; bar chart, horizontal; line; area; pie; scatter | `column`; `bar`; `line`; `area`; `pie`; `scatter` |
| Clustered or standard grouping | `clustered` (`null` where the type takes none) |
| Stacked grouping | `stacked` |
| Chart title text (literal rich text) | `title.text`, cut to 255 characters |
| Category and value axis titles (literal) | `axes.category.title`, `axes.value.title`, each cut to 255 characters |
| Value axis fixed minimum and maximum | `axes.value.min`, `axes.value.max` (both dropped silently when minimum exceeds maximum) |
| Legend at right; at bottom; absent | `right`; `bottom`; `none` |
| Series name by cell reference; by literal | `name.source`; `name.text`, cut to 255 characters |
| Series values, categories, scatter x by one contiguous single-row or single-column reference | Range sources |
| Categories of the first series | The chart's `categories` |
| Frame name ("Chart 1") | Chart name, made unique on its sheet |
| Top-left anchor cell and offset | `anchor`, `offset` in pixels at 96 DPI, offset clamped to 0..4096 |
| Frame extent | `size` in pixels, clamped to 64x48..4096x4096 |
| Drawing order on the sheet | `z` |

**Converted (`chart.converted`; the chart is still imported).** Each entry
names the chart as its sample and the sheet; `count` counts charts.

| Detail | Meaning |
| --- | --- |
| `styling: <property>` | One entry per dropped property: `colours`, `data labels`, `gap width`, `markers`, `smoothing`, `gridlines`, `number formats`, `fonts` |
| `grouping` | A stacked grouping on a type that takes none (line, pie, scatter) became none |
| `percent_stacked` | Percent-stacked became `stacked` |
| `three_d` | A 3D variant became the 2D type |
| `doughnut` | A one-series doughnut became `pie` |
| `series_name` | A series name that could not be bound exactly was replaced by `Series N` |
| `legend_position` | A legend at top or left became `right` |
| `title_from_cell` | A title or axis title taken from a cell became that cell's cached text, no longer following the cell |
| `title_cut` | A chart or axis title over 255 characters was cut |
| `series_name_cut` | A literal series name over 255 characters was cut (one entry per chart) |
| `categories_differ` | Series with categories other than the first series' use the first series' |
| `size_approximate` | The size was computed from default cell sizes (64x20 px) because the sheet declares custom sizes; on ODS, any declared column-width style |
| `anchor_absolute` | An absolute anchor was placed at the nearest cell |
| `name` | A name over 64 characters, empty or unprintable was cut or replaced by `Chart` |

**Skipped (`chart.skipped`; no chart is created, the cells import).**

| Detail | Meaning |
| --- | --- |
| `type` | Any other chart type: radar, stock, surface, bubble, treemap, sunburst, waterfall, histogram, funnel, map, and Excel's extended (`cx:`) charts |
| `combination` | A plot area with more than one chart type |
| `secondary_axis` | A secondary axis |
| `pie_series` | A pie or doughnut with other than one series |
| `source` | A source that is not one contiguous single-row or single-column range on an imported worksheet: multi-area or multi-level reference, defined name, external workbook, literal array, a sheet that is not imported, table structured reference; also a chart with no series |
| `limit` | More than 64 series, a source over 10,000 cells (1,000 for a pie's values or categories), or over 100,000 source cells in all; a whole-column reference is over the source limit; or a converted chart over 64 KiB as JSON (after a one-sheet import's offset too) |
| `off_grid` | The anchor, or after a one-sheet import's offset any anchor or source, lies outside the grid |
| `workbook_limit` | More than 64 charts in the imported file, or charts that would take one import's charts past 1 MiB as JSON in all, or past the room a bounded preview's cells leave; the excess is left out in file order. Once 64 charts are held no further chart part is read, so a frame whose part was not yet read is reported `workbook_limit` without being checked (on ODS even when its object is not a chart). Charts that would pass 64 once the destination's own charts are counted (`add_sheets`, one-sheet) are decided at apply and named in the receipt's `charts_left_out` instead |
| `unreadable` | The chart or its drawing could not be parsed or read (a corrupt compressed part included), a chart part that would pass the chart allowance, a worksheet's second and later `<drawing>` elements (one entry with their count), or frames past the 256th of the import (one entry per sheet with their count) |
| `grouped` | The chart is inside a group shape |

Chart sheets keep their `workbook.feature` `chart_sheets` entry. A malformed
chart never fails the import.

**Limits and budgets.** Chart, drawing and relationship parts are read against
their own allowance of 16 MiB decompressed per import, separate from the
package's expanded budget, and each distinct part is read and parsed once; a
chart that would pass it is reported `unreadable`. An XLSX worksheet's charts
come only from the drawing its `<drawing r:id>` names. At most 256 chart frames
are read per import, across all its sheets; once 64 charts are held no further
chart part is read. A draft keeps at most 65 series, enough for the conversion
to skip the chart as `limit`. Series names and axis titles are cut to 255
characters like the title; a converted chart is at most 64 KiB as JSON and one
import's charts at most 1 MiB, and records a client sends (`charts` of
`workbook_import` and `edit`) are refused with `INVALID_ARGUMENT` past the same
two caps. A bounded preview answers within 4 MiB and its cells come first:
charts get the room the cells and their report leave, and on a one-sheet
import also the room the cells leave in the `edit` request that applies them,
so a preview that fits without charts is never refused because of them. The
charts that do not fit are left out in file order and reported as
`workbook_limit`. XML is read through the same entity-safe readers as the rest
of the package and relationship targets resolve inside the package only.

**Import paths.** All three apply shapes carry charts: the staged
whole-workbook import (stage format version 2 holds a `charts` table covered by
the stage digest; the review summary lists `charts` as name, sheet and type),
the inline whole-workbook import (the bounded preview returns
`workbook_charts`, the `workbook_import` request carries `charts`), and the
one-sheet import, where `edit` takes `charts` (see
[interfaces](interfaces-and-interoperability.md#chart-import-paths)). Receipts
report `imported.charts` (whole workbook) or `changed_charts` (one sheet), and
`charts_left_out` names charts past the workbook's chart limit. The CLI has no
one-sheet import, so only the SDK and the desktop carry charts on that path.

**Known limits and inconsistencies.**

- An import reports no `workbook.feature` `charts` entry, so chart parts
  that no drawing reaches (orphans) are not itemized. It reports a sheet's
  `drawings` unless that sheet's one drawing was read and held only chart
  frames (imported, or skipped with their own `chart.skipped` entry); a
  picture, shape, connector, group or other object keeps it, as does a drawing
  that was not read. On ODS the count is of the sheet's drawing items that are
  not charts read as such, and `embedded_objects` does not count an object
  directory read as a chart (imported, or skipped with a `chart.skipped` entry);
  a formula or OLE object, an object that could not be read and an object never
  reached because of a reading bound are still counted.
- Pixel sizes use default cell sizes (64x20 px); where the sheet declares
  custom sizes the chart is imported with `size_approximate` and its extent can
  differ from the file's.
- An imported chart keeps roughly its source pixel size, but because the import
  measures cells at 64x20 px while the desktop grid's default cells are larger,
  it covers fewer cells in the desktop than in the source.
- A one-sheet import skips a chart with a source on another sheet (`source`) and a chart
  pushed off the grid by the offset (`off_grid`), and takes only the selected worksheet's charts.
  A chart it skips this way does not count toward the 64-chart limit.
- Excel's colours, data labels, gap width, markers, smoothing, gridlines,
  number formats and fonts are not carried; specification version 1 has no
  place for them.
- Verified against fixtures built in code and one owner-supplied XLSX sample
  through the service; the evidence file lists what was not verified (the
  desktop window on that file, Windows, Linux, LibreOffice).
  See the [evidence](evidence/charts-import-view-verification.txt).

### Chart export

The whole-workbook XLSX and ODS exports (inline and the streamed export job) and
the selection export write each native chart whose data comes from cell ranges
as a live chart: a DrawingML chart in XLSX, a chart object in ODS, anchored at
its cell with its offset and size, in drawing order. List, relational and CSV
exports never carry charts.

**What is written**

| Native | In the file |
| --- | --- |
| `column`, `bar`, `line`, `area`, `pie`, `scatter` | The matching chart type |
| `clustered`, `stacked` | The matching grouping; XLSX stacked column and bar charts also carry full overlap (`c:overlap` 100) |
| Title, axis titles | Literal text; an empty title is written as no title |
| Value axis `min`, `max` | Fixed minimum and maximum |
| Legend `right`, `bottom`, `none` | Legend position, or no legend |
| Series name by cell reference | A cell reference, in XLSX and ODS |
| Series name by text | XLSX: literal text. ODS: not carried (see below) |
| Values, categories, scatter x | Cell references by sheet name |
| Name, anchor, offset, size, drawing order | Frame name, anchor, extent and drawing order |

No markers or gridlines are written (specification version 1 holds neither).
Characters XML 1.0 cannot hold are dropped from written text; a literal tab in a
title is written as is. A line break in an ODS chart or axis title is written as
`text:line-break` inside the title's one paragraph (ODF allows a title one
`text:p`, and LibreOffice joins the lines of a title written as several), and
the ODS importer reads `text:line-break` in a title as a line break.

**Format details.** XLSX references always quote the sheet name
(`'Sales'!$A$2:$A$13`, a `'` in the name doubled), so a sheet named `R`, `C`,
`TRUE` or `FALSE` cannot be read as something else, and the chart is written
with square corners (`c:roundedCorners` 0; Excel draws rounded corners when it
is absent). An ODS chart object says its data comes from the spreadsheet
(`xlink:href=".."` on `chart:chart`) and lists its source ranges, space-separated
and in the same order, in the plot area's `table:cell-range-address` (with
`chart:data-source-has-labels="none"`) and the frame's
`draw:notify-on-update-of-ranges`, as LibreOffice Calc writes them. The frame
sits in its anchor cell, so document order is anchor order; each frame carries
`draw:z-index`, its place in drawing order on its sheet. The importer orders a
sheet's ODS charts by `draw:z-index` when every chart frame on the sheet carries
one (document order breaks ties) and keeps document order otherwise, so files
from applications that write no `draw:z-index` read as before. An ODS scatter
chart carries no marker or line settings: LibreOffice's points-only form
(`chart:symbol-type` and `chart:lines`) would make the importer report a dropped
`markers` style, so how an application draws it by default is not controlled
(the XLSX scatter chart is markers only).

**ODS series named by text.** ODS cannot carry a series name given as text
without an embedded copy of the data. The chart is still written, the export
reports `chart.converted` with detail `series_name` for it, and on import the
series is named "Series N". A series named by a cell reference round-trips.

**No cached values.** The export writes no cached values for charts in either
format, as for formulas ("Formula caches are omitted; target recalculation is
requested"), and no ODS local data table. In XLSX a chart shows its data once
Excel fills the caches on load, when it recalculates on open. In ODS the chart
reads the sheet's cells directly.

**Left out.** A chart is left out whole, never in part, and reported
`chart.skipped` with one of eight reasons; a chart with several reasons is
reported under the first that applies, checked in the order `unsupported`,
`broken_source`, `table_source`, `query_source`, `view_source`, `source`.

| Reason | Meaning |
| --- | --- |
| `table_source` | A source is a table column |
| `query_source` | A source is a saved-query column |
| `view_source` | A source is a column of a saved view |
| `broken_source` | A source is broken |
| `source` | A range source the format cannot express as one reference, a source on a sheet that is not in the export, or (selection export) a chart whose anchor or a source lies outside the selection |
| `unsupported` | A stored specification this service cannot read: an unsupported specification version or an invalid specification inside a valid stored record; the export does not fail. A stored chart record that is itself malformed (not JSON, not an object, or a bad envelope) is refused when the workbook is opened or refreshed, before any export runs, as it was before chart export |
| `unwritable` | Writing the chart failed for an unexpected reason; the export continues. If packaging the built charts fails, every chart is left out with this reason and the export continues without charts |
| `size_limit` | (Inline exports) The chart was built, but the file or its response had no room for it within the size limits; the cells and the charts before it are exported |

**Report.** `Charts: N written.` or `Charts: N written, M left out; each is
listed below with its reason.`; no line when the workbook has no charts.
`ConversionReport` merges entries with the same reason: the chart names are in
an entry's `samples` and `count` counts charts. The CLI's report names every
chart of a `chart.skipped` entry, not only the first.

**Size limits.** Chart parts count against the inline exports' 16 MiB expanded
limit and 4 MiB response limit (64 charts of 64 series add about 1.8 MB expanded
and 100 KB compressed). Charts never fail an inline export that its cells alone
would pass: when the export with every chart is over a limit, the charts are
kept in order as far as they fit and each later one is left out and reported
`size_limit`. Cells that are over a limit on their own fail with `LIMIT` or
`READ_LIMIT`, as before charts were written. The limits themselves are
unchanged. Finding what fits assembles the export again (at most eight more
times for 64 charts), only in this case. The streamed export job counts chart
parts against its own, larger expanded budget and has no such fallback.

**Bounded import of a bounded export.** A bounded package may hold 384 parts
(it was 128): an XLSX export writes a drawing, two relationship parts and a
chart part per sheet with one chart, so charts spread over 25 sheets already
made 130 parts, which the bounded import refused.

**Selection export.** A chart is written only when its anchor and every source
lie inside the selection. The selection is written at its original coordinates
on a sheet named `Sheet1`, so the chart keeps its anchor and its references name
`Sheet1`. Charts on other sheets are not reported.

**Round trip.** Exported and imported again, a chart keeps its type, grouping,
title, axes, legend, sources, series names, name, anchor, offset, size and
order, in both formats and through both export routes
(`tests/test_chart_round_trip.py`). Three differences come from the importer's
own rules and are documented, not fixed: text over 255 characters (an axis
title or a series name given as text) is cut on import; duplicate chart names on
a sheet are made unique; an empty series name comes back as "Series N". The
fourth, an ODS series named by text, is above. An import reads XLSX stacked
column and bar charts written with full overlap without reporting a dropped
`gap width` style (only that exact case, stacked grouping with overlap 100).

**Not verified.** The files were not opened in Excel or LibreOffice (neither is
installed on the machine that ran the checks), and the owner's sample
`Column Chart_Complete.xlsx` was not exported. The ODS chart data binding and
`draw:z-index` were written from the format's documentation and LibreOffice's
known output and are unverified until a file is opened there. Two sample files are written for
the owner to open; see the [evidence](evidence/charts-export-verification.txt).

## Whole-workbook interchange

Both paths above support `scope=workbook` with all sheet names and order, empty
sheets, mapped inputs and styles and cross-sheet formulas. Stable native sheet
references become portable names on export. Code, queries, relationships,
history and view state are omitted and reported; imported code never
activates. Keep the native or source file for features outside this tier.

The [formula/style fidelity increment](workbook-next-five.md#formula-and-style-fidelity)
adds bounded XLSX shared-formula expansion and explicit ODS parent-cell-style
inheritance. Only stored shared-formula members expand, so a group's extent may
be any rectangle of the grid that holds its master. Unsupported arrays, data tables and default styles are kept or
reported as above (they no longer block); this does not widen the calculation function tier.


Selected-range status summaries follow the [snapshot summary contract](spreadsheet-next-ten.md#selection-summary-contract).
Find navigation, clear distinctions, independent directional fills and address
ranges follow the corresponding contracts in the same batch record. They do not
expand filtered-edit semantics, reference-transform promises or release status.

Filtered list values can be copied in display order with typed native clipboard styles; formulas become values. See [the editing/list contract](editing-lists-next-ten.md#copy-filtered-values) for visibility and snapshot limits.

Filtered CSV/XLSX/ODS export uses one ordered values snapshot compressed to A1, with review of formula conversion and hidden-section exclusions. See [the filtered export contract](editing-lists-next-ten.md#export-filtered-values).

Named sort/filter definitions persist locally per workbook/sheet and are reviewed
before re-applying after reopen, including read-only opens. View → Save/Load view
in workbook explicitly transfers the supported presentation/named-list tier to
native v3 metadata; standalone named list metadata is also available through
managed operations. Local preferences are not automatically portable. See
[saved-view limits](editing-lists-next-ten.md#saved-named-list-views) and
[portable native views](m3-m5-next-ten.md).

Configurable Number/Percentage display supports 0–15 decimal places, portable
through simple XLSX zero-placeholder formats and ODS decimal-place styles.
Two-place imports may use legacy native tokens; effective display and numeric
magnitude are retained. See [the contract](editing-formatting-next-ten.md#decimal-precision).

Numeric grouping maps to simple XLSX `#,##0[.zeros][%]` formats (including
built-ins 3/4) and ODS `number:grouping`. Explicit three-letter currency
suffixes map to XLSX quoted literals and ODS currency-symbol styles with
unscaled numeric values. See [explicit currency labels](editing-formatting-next-ten.md#explicit-currency-labels).

### Custom & built-in number formats (native format v12)

Excel Fidelity Increment 4 ([plan](excel-fidelity-increment-4-plan.md),
[capacity evidence](evidence/excel-fidelity-4-capacity.json)) adds verbatim
Excel number-format codes (`format: "custom"`, `number_format`, `1..512` UTF-8
chars) in `cells.style` and `sheet_styles` defaults alongside all 12 named
aliases (`general`, `text`, `fixed2`, `percent2`, `number`, `percent`,
`currency`, `date_iso`, `date_mdy`, `date_dmy`, `time24`, `datetime_iso`):

- **Engine & ECMA-376 built-ins:** Supports all ECMA-376 §18.8.30 built-in
  `numFmtId` `0–49` (and CJK built-in IDs `27–36`, `50–58`), up to 4 sections
  (positive; negative; zero; text), conditional predicates (`[>100]`, `[<=0]`),
  named and indexed section colors (`[Red]`, `[Color 1]`..`[Color 56]`,
  resolved onto `effective_style.text_color`), digit placeholders `0 # ?`,
  thousands scaling, percentages, scientific notation, fractions, literal
  text/escapes, padding (`_x` → space, `* ` → space in cell display), `@`,
  dates/times (`AM/PM`, fractional seconds), and elapsed durations (`[h]`,
  `[m]`, `[s]`). Negative/invalid date serials display as `####` (preserving
  section color). Locale/currency tags (`[$€-407]`, `[$-409]`, `[DBNum*]`)
  honor literal currency symbols, ignore host/tag locale (invariant English
  month/weekday names and `.`/`,` separators), and report `style.number_format`
  `approximated` on import. Uninterpreted codes (`<= 512` chars) are preserved
  verbatim, displayed as `General`, reported once per code on import, and
  exported unchanged.
- **XLSX & ODS interchange + `date_mode`:** Bounded and streaming XLSX import
  and export round-trip built-ins `0–49` (using built-in IDs without redundant
  `<numFmt>` definitions on export) and custom `numFmtId >= 164` up to the
  measured `64,000` `cellXfs` / `63,999` custom `<numFmt>` ceiling. XLSX import
  accepts explicit `date_mode: "native" | "serial"` (default `"native"`):
  `"native"` converts date/time/datetime-classified numeric serials (respecting
  `1900`/`1904` epochs and row/column default styles) to native ISO `Temporal`
  values and reports `cell.serial_date_converted`; `"serial"` keeps numeric
  serials (reporting `workbook.date_system` on `date1904="1"`); elapsed formats
  always stay numeric. ODS (`service/datahorizon/ods_formats.py`) maps ODF 1.3
  `<number:*-style>` elements, `<style:map>` multi-section conditions, and
  `fo:color` section colors bidirectionally (reporting unsupported ODF/Excel
  format approximations under `style.number_format`; ODS accepts only
  `date_mode="native"`).
- **Preview & desktop authoring:** Stateless `POST /v1/format/preview`
  (SDK `preview_number_format`, CLI `format-preview`) returns rendered display,
  resolved `text_color`, classification `kind`, and syntax/locale diagnostics,
  powering live preview in the Qt Format Cells Number tab; the desktop XLSX
  import review dialog exposes `date_mode`.

Explicit portable font families, `1..409` pt sizes in `0.5`-pt half-point increments,
bold/italic, underline (`single`/`double`; Excel accounting variants mapped with
an approximation report), strikethrough, superscript/subscript (`vert_align`), and
RGB text colors (including resolved OOXML theme + tint, indexed palette, and
`cellStyleXfs` inheritance) map to XLSX fonts and ODS text properties, including
ODS named font-face references. Fonts are not embedded; target fallback/layout
can differ.

Solid fills (`background`), all 18 Excel pattern fills, and linear/path gradient
fills (2–16 stops) round-trip through XLSX (`patternFill`/`gradientFill`) and ODS
(`<draw:gradient>` for 2-stop linear/radial gradients; multi-stop gradients and
Excel hatch patterns are explicitly reported on ODS export).

All 14 ECMA-376 border line styles (`hair`, `thin`, `medium`, `thick`, `double`,
`dashed`, `dotted`, `medium_dashed`, `dash_dot`, `medium_dash_dot`, `dash_dot_dot`,
`medium_dash_dot_dot`, `slant_dash_dot`), per-edge colors (with omitted default
color exporting `<color auto="1"/>` in XLSX), and independent diagonal borders
(`diagonal_down`, `diagonal_up`) map to XLSX and ODS (with ODS dash-dot
approximations and XLSX mixed dual-diagonal approximation explicitly reported).

Vertical alignment (`top`/`middle`/`bottom`/`justify`/`distributed`), extended
horizontal alignment (`justify`/`fill`/`distributed`/`center_across`), indent
(`0..250`), text rotation (`-90..90`°), stacked vertical text (`vertical_text`),
shrink-to-fit, and per-sheet RLE row/column default styles (`sheet_styles` via
`<col style>` / `<row s customFormat="1">` in XLSX and `table:default-cell-style-name`
in ODS) round-trip cleanly with deduplicated XLSX stylesheet tables up to the
measured `64,000` `cellXfs` export ceiling (`65,536` import table cap). Reading
order (RTL) remains reported as outside this tier.

### Cell attachments: hyperlinks, comments & rich text (native format v14)

Excel Fidelity Increment 5 ([plan](excel-fidelity-increment-5-plan.md),
[native format v14](native-format-v1.md#cell-attachments-format-v14),
[capacity evidence](evidence/excel-fidelity-5-capacity.json)) adds native
per-cell attachments in `dh_cell_attachments` (up to `65,536` per sheet,
`100,000` per workbook, `64 KiB` per row, `32 MiB` total) with bounded,
streaming (`ImportStage` v6), and selection-scope XLSX/ODS interchange, full
bounded and 1M-cell structural maintenance, atomic Undo/Redo, REST/OpenAPI/SDK/CLI
parity, and Qt desktop rendering and authoring, without changing
`CALCULATION_VERSION` (`10`) or invalidating `dh_calc_*` on attachment-only edits:

- **Hyperlinks (`kind = "hyperlink"`):** Supports external `http`/`https` URLs
  (`url`), `mailto:` (`mailto`), internal workbook references (`location`:
  sheet-qualified A1 cell/range or defined name, rewritten automatically on
  sheet rename/duplication and structural edits), and stored-only `file`/UNC
  paths (`file`), with optional `display` and `tooltip`. Round-trips via XLSX
  `<hyperlinks>` + sheet `.rels` and ODS `<text:a xlink:href="..." office:title="...">`
  (multiple links in a single ODS cell approximate to the first link and report
  `sheet.hyperlink` `approximated`).
  - **Security & safety rules:** Unsafe URI schemes (`javascript:`, `vbscript:`,
    `data:`, etc.) reject with `INVALID_HYPERLINK` on managed authoring and are
    omitted with a `sheet.hyperlink` report entry on import. `file://`, relative,
    and UNC targets are preserved verbatim on round-trip for fidelity but
    **never** launched from the desktop (showing an informational safety notice
    instead). In the Qt desktop, plain click selects the cell; **Ctrl+Click**
    (Windows/Linux) / **Cmd+Click** (macOS) or **Open Link…** jumps directly for
    internal `location` targets and requires an explicit full-target confirmation
    dialog before launching external `http`/`https`/`mailto` URLs.
- **Comments & threaded comments (`kind = "comment"`):** Stores one unified
  thread per cell (`resolved` flag + `1..100` entries with UUID `id`, `author`,
  `created_at`, `updated_at`, and plain `text`). Imports both Excel legacy notes
  (`xl/comments*.xml`) and Excel 365 threaded comments
  (`xl/threadedComments/threadedComment*.xml` + `xl/persons/person.xml`,
  deduplicating Excel's synthetic `[Threaded comment]` legacy fallback note) as
  well as ODS `<office:annotation>`. Rich formatting inside comments is
  flattened to plain text and reported as `sheet.comment` `approximated`
  (`rich_text_in_comments`); comment mentions and VML box geometry/colors are
  omitted. XLSX export writes
  legacy `xl/comments*.xml` + minimal VML for all comments and adds
  `xl/threadedComments/` + `xl/persons/person.xml` when a sheet has multi-entry,
  timestamped, or resolved threads. The fallback note for each threaded
  comment uses `tc={root GUID}` as its author so Excel can associate it
  with the thread on save. The display name stays in the person record.
  - **ODS multi-entry thread flattening:** Because ODF 1.3 `<office:annotation>`
    supports a single note body per cell, exporting a multi-entry comment thread
    to ODS flattens replies into chronological `Author (timestamp): text`
    paragraphs inside `<office:annotation>` and emits a `sheet.comment`
    `approximated` report entry.
- **Rich-text runs (`kind = "rich_text"`):** Stores `1..512` sorted,
  non-overlapping `[start, end)` Unicode codepoint spans carrying v11
  character-level font properties (`font_family`, `font_size`, `bold`, `italic`,
  `underline`, `strike`, `text_color`, `vert_align`) beside plain text in
  `cells.source`, preserving exact plain-text semantics for SQL, formulas, and
  search. Round-trips via XLSX `<si>`/`<is>` `<r><rPr><t>` (with theme/indexed/tinted
  color resolution) and ODS `<text:span>` text styles (including nested spans
  inside `<text:a>`). Rendered in the Qt grid via `QTextLayout`; in-grid
  character-span editing remains a non-goal (editing a rich-text cell's text
  prompts for confirmation before dropping runs, reversible via Undo), and
  direct SQLite edits to `cells.source` clamp runs safely on read/render without
  silent repair on open.
- **Explicit non-goal — phonetic guides (`rPh` / `ph`):** East Asian ruby
  phonetic guides remain explicitly out of scope (owner ruling, December 9, 2026);
  phonetic text continues to be excluded from cell strings and reported under
  `sheet.feature` / `workbook.feature` `phonetic` (`omitted`).

## Data validation in native format 15

The bounded and streaming whole-workbook paths share validation readers and writers. Rules survive formulas, mixed and values imports independently of the conversion of cell formulas. A rule can depend on a formula or name the calculator cannot evaluate. A clean conversion report alone does not establish that every such dependency will resolve.

| Transfer | Behavior |
| --- | --- |
| XLSX | Ordinary and x14 rules include any value, list, whole number, decimal, date, time, text length and custom formulas. Missing blank and message flags mean false. `showDropDown` hides the arrow when true. Use the workbook date system for native dates. Serial 60 in the 1900 system has no calendar date. |
| XLSX export | Put the anchor rectangle first when possible. Rebase expressions on an export copy if carving removed that start. Report conversion only when the operand changes. Use x14 for cross-sheet operands and preserve subsequent rule order. Warn about inline lists over 255 characters. |
| ODS | Resolve named content validations and base coordinates on the using sheet. Preserve repeated empty spans, prompts, error text and supported OpenFormula conditions. Keep prompts and errors hidden when their display flag is absent. Write comma-separated bounds and accept legacy semicolons too. Map numeric dates using the document null date. Sorting and executable error actions cannot be reproduced. Overlapping rules export as the last matching rule per cell. |
| Selection | Report omitted source validation as `sheet.feature` with detail `data_validation`. Count intersecting native rules once per rectangular export. Selection imports leave destination rules in force. |
| Native clipboard | Full rectangular paste can carry clipped source rules and the source workbook identity in `clipboard_validations`. Supply the source origin. The service translates coverage and relative expressions once. The separate `validations` field already uses destination coordinates. Supplying both fails. Cross-workbook formula transfer and projected rule transfer are unsupported. |

`sheet.data_validation` reports omitted malformed or excessive rules and changed representations. Missing ODS names retain the bounded `sheet.feature` count. Package safety limits can reject an entire file. An invalid reviewed payload fails atomically. If destination capacity drops imported names or tables, apply refuses expression-based validations to avoid accidentally binding to unrelated objects. When adding sheets, apply also rejects a parsed validation formula that directly references a workbook name found only in the destination. A renamed validation expression longer than 8,192 characters fails with `LIMIT`. Whole-workbook snapshots include rule metadata in the 4 MiB limit. Use streaming transfer for larger workbooks.

See the [increment 6 plan](excel-fidelity-increment-6-plan.md), [format contract](native-format-v1.md#data-validation-format-v15) and [corpus results](evidence/excel-fidelity-scorecard.json).

## Conditional formatting in native format 16

[Native contract](native-format-v1.md#conditional-formatting-format-v16) · [Guide](../user/content/guide/spreadsheets/conditional-formatting.md) · [Verification](evidence/excel-fidelity-7-verification.txt)

The service evaluates ordered rules at source coordinates. A matching rule wins individual style properties over lower priorities. Stop If True ends evaluation. The display can include one bar and one icon. Conditional text color wins over number-section color. Merged regions show the anchor. Clipboard and interchange use stored styles and rule definitions. Values paste and selection imports preserve destination rules. Native full or formats paste replaces covered slices when a catalog is supplied. An empty catalog clears coverage. Absent catalogs preserve it.

- Supported conditions include comparisons, formulas, text, blanks, errors, duplicate and unique values, top and bottom counts or percentages, means and date periods. Text uses Unicode case folding. Rank percentages round up and ties qualify. Statistics ignore blanks and errors. Scales interpolate RGB components. Equal endpoints use the midpoint. Bars include zero for automatic extremes. Icon thresholds are inclusive. Weeks start Sunday.
- Statistics scan at most 10,000 target coordinates per read across uncached rules. The in-memory cache charges an estimated 4 MiB per open workbook and invalidates on state, calculation generation or session clock change. There is a 110 ms evaluation budget and a 32-rule overlap bound per cell. A 4 MiB response limit still applies. The range response separates stored `style`, resolved `effective_style` and `conditional_visuals`. Uncertain precedence leaves the base appearance and reports `conditional_format` with a rule ID, reason and status `pending` or `not_evaluated`. Reducing the read may help with shared work budgets. A single aggregate over 10,000 coordinates always exceeds the scan limit.
- XLSX supports standard `cfRule`, disjoint `sqref`, differential styles, explicit flags, formula operands and numeric/min/max/percent/percentile thresholds. Supported icon sets are 3Arrows, 3TrafficLights1, 3Flags, 3Symbols, 4Arrows and 5Arrows. The desktop draws its own symbols. An x14 extension with a matching fallback uses the standard rule. Advanced bar options, formula thresholds, exclusive thresholds, standard-deviation conditions and unsupported icons have limited or no representation.
- ODS transfers a subset of LibreOffice conditions, including value and formula comparisons, duplicates, unique values, above/below average, errors and color scales. Conditional style maps serve as a fallback. ODS export reports unsupported conditions, bars and icons as omitted and stop behavior as approximated. Review `sheet.feature / conditional_formatting` for conversion loss. The [Calc check](#libreoffice-calc-interchange) covers one comparison and one two-color scale. Vendor rendering remains unqualified.
