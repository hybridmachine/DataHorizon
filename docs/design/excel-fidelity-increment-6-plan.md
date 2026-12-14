# Excel Fidelity Increment 6 — Data validation

**Merged through [#190](https://github.com/hybridmachine/DataHorizon/pull/190) · [Follow-up evidence](excel-fidelity-increment-7-plan.md#1-finish-validation-qualification) · Native format v15**

[Programme and dependencies](excel-fidelity-plan.md) · [Implementation status](implementation-status.md) · [Execution checklist](#51-next-block) · [Exit criteria](#6-verification-and-exit-criteria)

## 1. Goal and scope

A user opens a spreadsheet, chooses a value from a list, fixes an invalid
entry, and exports the workbook. On reopening, the same cells should accept
and reject the same values. The user must be able to tell which rules the
destination format could not preserve.

| Work | State | Evidence or deliverable |
| --- | --- | --- |
| 6A · Storage and execution | Merged in [#188](https://github.com/hybridmachine/DataHorizon/pull/188), `c68c511` | v15 rules, evaluation, enforcement, audit, history and structural maintenance |
| 6B · Managed interfaces | Merged in [#189](https://github.com/hybridmachine/DataHorizon/pull/189), `08f9a47` | REST, OpenAPI, SDK and managed CLI |
| 6C · Interchange | Merged in #190 | Whole-workbook XLSX and ODS round trips, selection reports and stage v7 |
| 6D · Qt Widgets | Merged in #190 | Authoring, dropdowns, prompts, clipboard, alerts and Circle Invalid Data |
| 6E · Qualification | [Local verification](evidence/excel-fidelity-6-verification.txt) | Measured limits, recovery, corpus, regression results and documentation |

Increments 1 and 8a supply the import infrastructure, names, tables and formula
context. The current baseline also includes the v14 attachment work. On
`08f9a47` the [52 focused tests](implementation-status.md) passed, including
the corpus checks. At that baseline two XLSX rules and one ODS rule were
omitted in each mode. The [current scorecard](evidence/excel-fidelity-scorecard.json)
covers 31 files, including four clean validation workbooks. The
[interchange tests](../../tests/test_validations_interchange.py) check the
stored rules, choices and edits after reopening. See the
[capacity measurements](evidence/excel-fidelity-6-capacity.json) for timings.

### Boundaries

- Existing invalid cells survive rule creation, workbook import and direct
  SQLite edits. Audit exposes them. Refresh never replays missed hooks.
- Enforce changed inputs and hook edits. If changing A1 makes an unchanged
  formula in B2 invalid, audit B2 without rejecting A1 for that reason.
- Selection interchange omits sheet rules and reports the loss. A destination
  rule still applies to the imported values. Native clipboard transfer is a
  separate operation.
- Do not execute foreign macros, add OS input-method switching, implement
  conditional formatting or add service runtime dependencies. Report loss of
  explicitly configured unsupported validation behavior.
- Qualification here is for the development preview. Record Windows, Linux,
  physical input and assistive technology evidence separately when available.

## 2. Design rulings

A1 requires atomic stop enforcement, A2 commits warnings and information, and A3 covers desktop interaction. Sections 3 and 4 describe the
merged contracts and identify unfinished integrations. Sections 5 and 6 give
the proposed implementation sequence and the evidence needed to close it.

| Ruling | Contract |
| --- | --- |
| R1 · Storage | One JSON object per sheet with rules. Upgrade on first write. No new v15 DDL or SQLite callbacks. |
| R2 · Bounds | Enforce the limits in §3 during open, recovery, authoring and import. Keep rules sparse. |
| R3 · Stop (A1) | Evaluate after hooks, before commit. A violation rejects the entire managed operation with HTTP 422. |
| R4 · Warning and information (A2) | Commit the operation and include sampled violations and the full count in its receipt. |
| R5 · Precedence | Managed authoring carves overlaps out of earlier rules. For externally overlapping rules the last matching rule wins. |
| R6 · Formula context | Evaluate relative to an explicit anchor using the shared calculator, operation clock and current transaction. |
| R7 · Calculation isolation | Rule-only changes leave stored results, input digests, worker scheduling and calculation version 10 unchanged. |
| R8 · Editing | Keep rule ranges, anchors, both operands and applicable history together across edits. See §4.2. |
| R9 · Interchange | Use common validation conversion code for both bounded and streaming paths. Report unsupported, omitted or transformed behavior. |
| R10 · Desktop (A3) | Qt provides authoring, dropdowns, accessible prompts, rejection and warning feedback, and bounded invalid-cell highlighting through REST. |

## 3. Native format v15

### 3.1 Storage and limits

`dh_objects` stores a row with the sheet UUID, `namespace = 'data_validation'`,
`id = 'rules'` and payload `{"rules": [...]}`. Remove the row when the last
rule is deleted. New files start at v9. `Workbook.ensure_v15()` performs
prior upgrades as needed in the same transaction. Undo leaves v15 in place.
A workbook below v15 with this namespace fails open with `409 INVALID_FORMAT`.
Validate identifiers, fields, sizes and the workbook-wide rule count without
evaluating each covered cell.

| Resource | Limit |
| --- | ---: |
| All v15 `dh_objects` rows and aggregate payload | 4,096 rows and 32 MiB |
| Rule payload per sheet | 512 KiB encoded |
| Rules per sheet / workbook | 1,024 / 8,192 |
| Disjoint rectangles per rule | 256 |
| Characters per operand / title / message | 8,192 / 64 / 1,024 |
| List source evaluation / dropdown response | 10,000 candidates / 1,000 choices |
| Samples per error or warning receipt | 100 |
| Violations per audit page / blank scan budget | 1,000 / 10,000 cells |

Use the constants in [validations.py](../../service/datahorizon/validations.py)
and [geometry.py](../../service/datahorizon/geometry.py). Count serialized
bytes for storage and Unicode characters for field lengths.

### 3.2 Stored rule example

```json
{
  "id": "11111111-2222-4333-8444-555555555555",
  "ranges": [[2, 1, 10, 1], [2, 3, 10, 3]],
  "anchor": [2, 1],
  "type": "whole",
  "operator": "between",
  "formula1": "0",
  "formula2": "100",
  "allow_blank": true,
  "show_dropdown": true,
  "show_input_message": true,
  "prompt_title": "Count",
  "prompt": "Enter a whole number from 0 to 100.",
  "show_error_message": true,
  "error_style": "stop",
  "error_title": "Invalid Count",
  "error": "Value must be a whole number between 0 and 100."
}
```

Stored rules contain all the fields shown above. Each operand is either null
or a nonempty string. Use a leading `=` for expressions, for example
`=Lists!$A$1:$A$20`, and double quotes around inline lists such as
`"Open,Closed,Pending"`. Normalize line endings and reject control characters
other than tabs and line breaks in operands.

The rule ID is a canonical lowercase UUID unique in the workbook. Each
rectangle is an inclusive, one-based `[r1,c1,r2,c2]` within 1,048,576 rows and
16,384 columns. Store a nonempty, sorted, disjoint list. Capture the top-left
of the **first supplied** rectangle as the default anchor before normalization.
An explicit anchor can sit outside the remaining ranges after a partial delete.

Unused operands and operators are null. Titles
and messages are optional. Reject control characters in titles, allow tabs
and line breaks in messages and normalize message line endings. The four
default flags, in order, are `allow_blank=true`, `show_dropdown=true`,
`show_input_message=false` and `show_error_message=true`. The default style is
`stop`. Hiding a message does not disable enforcement.

## 4. Behavior shared across clients

### 4.1 Evaluation

Resolve the governing rule once per target. Translate relative references in
each formula operand by the target minus the stored anchor using
`formulas.refs.translate`. Preserve absolute references and evaluate in the
target sheet's name scope. Use the uncommitted cell values, including those
written by hooks. Always restore the calculator's previous cell context.

| Type | Operand and acceptance test |
| --- | --- |
| `any` | No operands or operator. Always passes. Can carry an input message. |
| `whole` | A finite, integral number that satisfies the comparison. Booleans fail. |
| `decimal` | A finite number that satisfies the comparison. Booleans fail. |
| `date` | Compare whole days from native dates, datetimes or numeric serials against ISO, numeric or formula bounds. |
| `time` | Compare native times or finite serial values against ISO time, numeric or formula bounds. |
| `text_length` | Compare the character count of the evaluator's canonical display string. Cell formatting does not change this count. |
| `list` | One operand, no operator. Match a quoted comma-separated list or the result of a formula, range or name. |
| `custom` | One formula, no operator. Boolean true or a finite nonzero number passes. |

For the five comparison types, `between` and `not_between` require both
operands. Between includes both ends. Preserve their order, even for reversed
bounds. The single-bound operators are `equal`, `not_equal`, `less_than`,
`less_than_or_equal`, `greater_than` and `greater_than_or_equal`. Date and
time comparisons use a tolerance of `1e-9` days. Native temporal comparisons
use the **1900 scale**. The XLSX reader translates 1904 date bounds in native date mode.

- Missing cells, blank or null inputs, stored empty text and a formula result
  of null count as blank. A formula returning empty text yields a text value.
  Allowed blanks pass. Otherwise custom rules evaluate and other constrained
  types return `blank_not_allowed`.
- Preserve whitespace in inline choices. A range must be one contiguous row
  or column. Include spills and use sparse lookup for whole-axis sources.
  One-dimensional arrays and scalar formula results also work. Skip empty
  range values. Use the engine's case-insensitive display matching and typed
  comparisons. A failed source yields `invalid_list_source` during enforcement.
- Distinguish invalid inputs, unresolved formulas and operation timeouts.
  For example, an unmaintained formula can yield `formula_unresolvable`.
  A calculation timeout can abort the operation with `TIMEOUT`. Never
  retry a rejected operation with validation or hooks disabled.

### 4.2 Edits, structure and history

| Path | Expected behavior and checks |
| --- | --- |
| `edit`, `list_edit`, `replace_all`, `macro_run`, hook writes | Check final changed input signatures after hooks. Ignore style-only and unchanged inputs. A stop violation rolls back every change, including any earlier valid cells. |
| `validation_set` | Supplying an existing ID replaces the whole rule. A new rule carves its rectangles from earlier rules, retaining their anchors. Reject fragmentation over the limit atomically. |
| `validation_delete` | Delete by ID or carve a rectangle. Rule-only operations do not generate cell change events. |
| Paste all | 6A accepts an explicit `validations` array in destination coordinates and clips rules to the pasted area with fresh IDs. An absent field preserves destination rules. An empty array clears them. Qt sends clipped source rules in `clipboard_validations` together with `origin_row` and `origin_col`. The two rule fields are mutually exclusive. |
| Values / formats paste | Preserve destination rules. Enforce changed inputs for values. Style changes alone do not trigger validation. |
| Cut / move and fill | Move the affected rule slices or extend the source coverage. Check relative references, unaffected cells and final inputs. |
| Clear Contents / Clear All / Clear Formats | Explicit clearing to blank is permitted. Contents retains rules, All removes the affected rule coverage, Formats retains both inputs and rules. |
| Sort, projection and merges | Keep source coordinates distinct from display order. Check changed inputs on managed list edits. Skip covered non-anchor merge cells in enforcement and audit. |
| Selection import | Submit an `edit` to the existing sheet with destination rules intact. Verify both stop rollback and committed warnings. |
| `workbook_import` | Load existing values without retroactive enforcement. Check hook-generated writes. Apply imported rules in the same transaction. |
| Row and column insertion or deletion | Maintain bounds, anchors and both operands across sheets on the bounded and large paths. Clamp whole-axis ends at grid limits. Reject overflowing starts. Rebase from a surviving cell before deleting an anchor. |
| Rename, duplicate and delete sheets | Rewrite qualified operands. Duplicate with fresh rule IDs and retarget self-references. Remove deleted sheet rules and invalidate references to it. Test table renames too. |
| Undo / Redo | Restore cell and `dh_object` changes atomically. Validate reversed inputs against the restored rules. Retain the existing explicit history boundary for large structural changes. |
| Direct SQLite | No application enforcement, Python callbacks or history replay. Refresh, validate stored metadata and audit current values without repairing them. |

### 4.3 REST, Python and CLI

The service advertises `data_validation`, format 15, supported versions 1–15
and the rule limits. Use the [OpenAPI definitions](../../service/datahorizon/validations_api.py)
and [SDK](../../service/datahorizon/client.py) as the wire and argument
references. All paths below use POST under `/v1/workbooks/{id}/`.

| Route or operation | WorkbookClient method | Managed CLI | Contract |
| --- | --- | --- | --- |
| `validations` | `validations` | `validations` | Optional sheet with a cell or rectangle filter. Return rules in stored order with sheet identities and state. |
| `validations/choices` | `validation_choices` | `validation-choices` | Sheet, row, column and optional limit, default 256. Return rule ID, flags, typed choices, `truncated` and `source_error`. |
| `validations/audit` | `audit_validations` | `validation-audit` | Optional sheet, rectangle, rule ID, `after` cursor and limit, default 200. Return violations, checked count, continuation and truncation reason. |
| `operations` · `validation_set` | `set_validation` | `validation-set` | Supply ranges, type, operands, flags and messages. Optional anchor and rule ID. Returns the normalized rule. |
| `operations` · `validation_delete` | `delete_validation` | `validation-delete` | Supply either a rule ID or a complete rectangle on the sheet. |

All reads require `expected_state` and work on read-only handles. Choices and
audit wait for relevant calculations before pinning the snapshot. Handle
`STALE_STATE`, `CALCULATION_PENDING`, cancellation and `READ_LIMIT` explicitly.
Rule and choice reads are bounded to 4 MiB. Audit budgets 3 MiB of violation
entries inside the response envelope. Its cursor is `{sheet_id,row,col}`.
Calculation waiting and scanning have separate deadlines. Measure both and
the end-to-end request in 6E.

Writes use the existing operation ID, expected state and receipt protocol.
HTTP `422 VALIDATION_FAILED` carries `validation_errors` and `violation_count`.
A committed receipt may contain `validation_warnings` and
`validation_warning_count`. Each sample identifies the sheet, coordinates,
rule, type, style, title, message and reason. Audit adds the value and display.
Use the reported total, even if only a sample fits.

## 5. Pull request sequence

6A and 6B merged separately into `main`. The implementation combines 6C–6E
in one review so the interchange, desktop and qualification changes can be
tested together. Keep the Python and Qt suites green at each merge.
Record the tested commit and deviations. The paths below are
relative to the repository root, with Python service modules under
`service/datahorizon/`.

| Merged work to protect | Existing regression coverage |
| --- | --- |
| 6A · Native storage and transactional writes | [Engine tests](../../tests/test_data_validation.py) cover upgrade, recovery, type checks, hooks, audit, direct edits and calculation isolation. |
| 6A · Reference maintenance | [Structure tests](../../tests/test_validation_structure.py) cover axis edits, deleted anchors, moved slices, sheet and table renames, duplication, deletion and the large path. |
| 6B · Managed access | [Interface tests](../../tests/test_validations_api.py) exercise OpenAPI examples, read-only access, SDK and CLI parity, pending calculations, stale state, cancellation and response limits. |

### 5.1 Next block

Checked items indicate
implemented behavior with local verification. Unchecked items include the
remaining tests or review steps, even when the related code is in place.

A successful import report alone is insufficient. Check the stored rule, a permitted edit, a prohibited
edit and the result of reopening the exported file.

#### Review decisions

The December 12 plan review informed the tasks and implementation rules below.

- **H1 and M1.** Missing XLSX allow-blank and both message flags are false. Missing dropdown flag means visible. Keep quoted lists and numeric or ISO bounds literal. Prefix custom, named and other expression operands with `=`. Report ambiguous unquoted comma lists. Rebase any anchor that starts no rectangle. Write extensions last. Keep overlapping precedence by promoting later rules to x14 where needed. Count raw selection elements.
- **H2 and M2.** Survey individual ODS definitions in pass one. Capture spans before skipping empty cells. Clip empty runs at grid edges with a report. Use the first target when no base is given. Resolve base coordinates per sheet, preserve hidden messages and prompt-only rules, report sorted dropdowns, protect quoted choices and convert numeric dates against the document null date. Both writers include empty validation-only intervals.
- **H3 and M5.** Count intersecting rules once inside the native rectangle snapshot for XLSX and ODS selection reports. Projected list and record exports remain outside this rectangle contract. Retain the bounded 4 MiB snapshot ceiling and test streaming fallback. Add the Qt category in `conversionreportview.h`.
- **H4.** Reject ambiguous capacity losses in the destination transaction. Keep imported operands in the same scope as table and name rewrites.
- **H5 and L3.** Use a separate `clipboard_validations` field in source coordinates with the existing origin fields. Rebase directly to the first translated clipped rectangle. Reject unsafe shifts and unsupported projected or cross-workbook formula transfers. Never change an anchor on failed translation.
- **H6, M3 and M4.** Use receipt flags in both completion paths. Separate validation feedback from reference warnings. Cancel audits before writes, debounce refresh, restart stale pages once and retry pending calculations. Enable read-only inspection with write controls disabled. Use a no-focus viewport child, active-cell trigger beside filter buttons, and the merged visual rectangle.

#### Acceptance examples

| Case | Action | Required observation |
| --- | --- | --- |
| Existing [XLSX fixture](../../tests/fixtures/corpus/data-validation.xlsx) | Inspect Validation!A2 and B2, then edit B2 | Choices are Open, Closed, Pending in that order. B2 shows the Count prompt. 0 and 100 pass, 101 fails and leaves the previous value. Row 10 is covered, row 11 is free. |
| Existing [ODS fixture](../../tests/fixtures/corpus/data-validation.ods) | Edit Validation!A1 | Decimal between 0 and 100. Both endpoints pass, 101 fails with the Range alert. A2 stays unrestricted. |
| Relative custom rule | On B2:B5 set `=B2>A2`, remove B2, set A2 to 1 and A3 to 10 | B2 stays unrestricted. B3 rejects 5 and accepts 11 after both round trips. |
| Named list conflict | Import a new sheet using workbook name StatusList into a workbook with a different StatusList | Only choices from the imported list appear. The original name and a same-spelled sheet-local name keep their bindings. |
| Invalid stored value | Open an imported row containing 150 under a 0–100 stop rule | The value survives. Audit finds it. Correct to 80, confirm the circle clears, export and reopen. A new 150 fails. |
| Atomic selection | Import two cells into an existing sheet. A hook changes a third validated cell to an invalid value | All three inputs, rule metadata and history stay unchanged. The receipt identifies the failing cell. Repeat with warning severity and verify one committed operation. |

### 5.2 PR 6C — XLSX and ODS interchange

**Deliverable** — Bounded and streaming readers and writers use the same
rule conversion logic. No silent dropping of a rule, changing its target or
binding it to unrelated data.

#### 6C.1 Establish failing tests

- [x] Create `tests/test_validations_interchange.py`. Follow the bounded,
  staged and independent XML helpers in
  [test_attachments_interchange.py](../../tests/test_attachments_interchange.py).
  Exercise both fixtures in §5.1 with `formulas`, `mixed` and `values`.
  Cell formula mode must not remove validation expressions.
- [x] Compare normalized rule properties, coverage, effective choices and
  enforcement. Ignore generated UUID differences across file formats, check
  uniqueness on each native open and exact identity across native Undo/Redo.
- [x] Force each reader and writer independently on small inputs. Include
  bounded-to-streaming and streaming-to-bounded combinations. Inspect the
  packages with `zipfile` and `xml.etree.ElementTree` outside the product
  parsers. Add a rule whose entire target is empty.

#### 6C.2 Carry reviewed rules through apply

- [x] Normalize once with `validations.validate_rule`. Preserve source order
  and anchors. Assign fresh workbook-unique IDs at a defined boundary. Keep
  the reviewed payload stable through hashing and apply.
- [x] Extend `geometry_interchange.validate_import_geometry` and
  `read_sheet_geometry` with `data_validations`. Update the bounded preview,
  workbook import schema and export snapshots. In each stream, merge all
  geometry fields before calling `sheet_geometry` since a second write
  replaces the first payload.
- [x] Bump `import_stage.VERSION` from 6 to 7. Add
  `StageReader.has_v15_features()`. The digest already covers geometry.
  Change only a validation operand after review and expect `409 STALE_PLAN`.
  Reject a v6 stage with a reprepare instruction. Update exact version checks
  in `test_geometry_interchange.py`, `test_attachments_interchange.py` and
  `test_import_chart_paths.py` while retaining their earlier-version tests.
- [x] Revalidate inline and staged input in `Workbook.plan_import`. In
  `Workbook.import_workbook`, resolve sheets, tables and names, then install
  rules in bulk with `ensure_v15()` only when necessary. Do not author each
  imported rule through `validation_set`, which would carve earlier overlaps.
  Validate aggregate limits including the destination's existing metadata.
- [x] Reuse the scoped rename logic in `xlsx_tables.apply_imported_tables_and_names`
  for both operands. Preserve absolute references, string literals and
  locally shadowed names. Keep the original `409 SHEET_NAME_CONFLICT` for
  duplicate sheet names. A rule-only destination blocks `replace_empty`.
  Use the scoped rewrite helper before leaving the table/name import. Reject apply atomically if destination limits drop dependencies that might bind to existing objects. Recheck operand lengths, encoded payload and total counts after rewriting.
- [x] Verify rollback after late failure, cancellation, conflicting IDs,
  insufficient destination capacity and a rejecting structure hook. Check
  version, sheet catalog, cells, rules, history, receipt replay and integrity.
  Confirm no per-cell change events for whole-sheet loading.

#### 6C.3 XLSX

Implement `xlsx_validations.py` and use it in `interchange._xlsx_preview`,
`xlsx_stream._read_sheet` and both writers, including
`xlsx_stream._write_sheet`. Protect individual standard and x14 rule subtrees in the streaming reader, including depth-four operands. Never retain an entire extension list. Test an x14 container exceeding 1 MiB.

- [x] Read strict and transitional worksheet namespaces. Support standard
  `dataValidations/dataValidation` and `extLst/ext/x14:dataValidations`
  with `x14:formula1`, `x14:formula2`, nested `xm:f` and `xm:sqref`.
  Deduplicate equivalent fallback/extension pairs without collapsing rules
  with different prompts, flags or operands. Test mixed standard and extension
  rules for precedence.
- [x] Parse space-separated addresses and rectangles. Capture the first
  token's top-left before sorting and union. Map `none` or absent type to
  `any`, missing comparison operator to `between`, missing `allowBlank` to
  false and missing style to `stop`. Invert `showDropDown` on both paths.
  Test absent, numeric and textual boolean flags, including message visibility.
- [x] Keep quoted inline lists distinct from numeric literals and expressions.
  Translate future-function prefixes via `xlsx_future_functions`. Restore
  native leading `=` for expressions and remove it for XML. Preserve Unicode,
  quotes, newlines and absolute and mixed references in both operands.
- [x] Use `interchange.date_system` and `temporal` for numeric date bounds.
  For native dates, translate the source epoch through the calendar date.
  For serial mode, preserve the numeric comparison and existing epoch warning.
  Test both epochs, the 1900 serial-60 edge, fractional times, ISO literals
  and formula bounds. Report ambiguous or unrepresentable conversions.
- [x] Emit standard rules after conditional formatting and before hyperlinks,
  and cross-sheet formulas in the worksheet extension list using
  `{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}`. Preserve other extensions,
  drawings and attachments. Verify namespace declarations, counts and order.
- [x] Emit the range starting at the original anchor first when possible.
  If carving removed that start, translate both operands on an export copy
  to the new first cell. Report the changed representation. If translation
  is unsafe, report the lost rule. Never widen its coverage or silently emit
  an unshifted formula. Preserve inline lists over 255 characters verbatim
  with an `approximated` warning about compatibility.

#### 6C.4 ODS

Implement `ods_validations.py` for `ods._ods_preview`, `ods_stream._read_sheets`
and both writers, including `ods_stream._write_table`.

- [x] Index bounded `table:content-validations` by name. Resolve
  `table:content-validation-name` per sheet, including otherwise empty cells.
  Use `table:base-cell-address` for the anchor. Preserve help and error
  messages, visibility, allow-empty and display-list flags. Treat macro
  error actions as stop, record `approximated` and never run code.
- [x] Parse `of:` and `oooc:` conditions with nested expressions and quoted
  separators. Support whole, decimal, date and time predicates combined with
  comparisons or between/not-between. Map bare numeric comparisons and
  `cell-content-is-between(0;100)` to decimal. Cover text-length predicates,
  `cell-content-is-in-list` and `is-true-formula`. Translate OpenFormula
  ranges, quoted sheet names and relative references in both directions.
- [x] Treat repeated rows and columns as intervals. Merge adjacent compatible
  spans into disjoint rectangles within the rule budget. Bound intermediate
  fragments and distinct names. Test one million repeated rows, adjacent
  rules, unknown names, holes, mixed styles and merge-covered cells.
- [x] Emit deterministic `val1`, `val2`, … definitions before sheet data.
  Split repeated spans only at rule, value or other presentation boundaries.
  Preserve sparse gaps and compress empty runs. Where only one rule can be
  stored per cell, preserve the governing result and report any lost overlap.
  Inspect repeat counts, output bytes and memory as the covered area grows.

#### 6C.5 Reporting and merge checks

| Situation | Expected result |
| --- | --- |
| Supported workbook rule | No omission. Verify actual stored behavior. |
| Selection import or export | Report `sheet.feature` with detail `data_validation` for omitted source rules. Do not transfer or erase destination rules. |
| Unsupported, malformed or over-limit file rule | Report `sheet.data_validation` with `omitted`, retain independent valid rules and cells. Preserve hard package safety limits. |
| Lossy mapping or changed representation | Record `approximated` or `converted` with a bounded reason and location. Preserve source files. |
| Invalid native or reviewed payload, failed apply | Reject atomically. Never silently prune a reviewed operation to fit its destination. |

- [x] Reconcile counts in `xlsx_features.py` and `ods_features.py`. Count
  each loss once. Preserve saturated count reporting. Use `ConversionReport`
  bounds and make the category readable in the Qt conversion report.
- [x] Extend `test_xlsx_degrade.py` and `test_ods_degrade.py` with mixed
  supported and unsupported cases, selection offsets, oversize inputs and
  scanner limits. Keep explicit negative tests for silent loss.
- [x] After the behavior tests pass, remove the two newly supported fixture
  entries' `data_validation` flags from `tests/fixtures/corpus/provenance.json`.
  Regenerate the scorecard in 6C because `test_corpus` compares it byte for
  byte. Review the diff. Both fixtures must be clean in all three modes and
  `known_unreported` must stay empty across the corpus.

### 5.3 PR 6D — Qt Widgets

**Deliverable** — A user can author a rule, choose a valid value, recover a
rejected draft and locate invalid data without leaving the grid. Qt consumes
service decisions. Formula evaluation and reference rewriting stay in Python.

#### 6D.1 Load rules and bind them to the sheet

- [x] Add `desktop/datavalidation.{h,cpp}` and register it with
  `datahorizon_desktop`. Model `SheetValidationsIndex` on `SheetTablesIndex`.
  Keep ordered rectangles and a bounded set of invalid source coordinates.
  Resolve the last matching rule without allocating one record per cell.
- [x] Request `/validations` for the active sheet through `RestClient`.
  Key responses by service generation, workbook handle, sheet identity and
  expected state. Also check active cell for choices and a request generation
  for audit. Reset on close, switch, refresh or invalidation. A delayed reply
  must never restore a cleared overlay or write to the wrong sheet.
- [x] Honor capabilities, busy, read-only, unresolved draft and unknown
  outcome states. Permit read-only inspection and audit. Map displayed
  positions to source coordinates in projected views. Disable authoring when
  the selection cannot represent a single editable source rectangle.

#### 6D.2 Author and remove rules

- [x] Add **Data → Data Validation…**, **Circle Invalid Data** and
  **Clear Validation Circles** plus Data command band actions in
  `mainwindow.cpp` and `commandband.cpp`. Use existing draft resolution and
  target checks before showing the dialog and again before submitting.
- [x] Implement `DataValidationDialog` with these three tabs.

| Tab | Controls and behavior |
| --- | --- |
| Settings | Target range, eight types, applicable operators, contextual Source, Formula, Minimum and Maximum controls, Ignore blank, list dropdown toggle and Clear All. Hide inapplicable controls and omit stale values. |
| Input Message | Show when selected, title and multiline text. Display the field limits and expose accessible names. |
| Error Alert | Visibility, Stop / Warning / Information, title and message. Explain that Stop still blocks invalid edits with a hidden custom message. |

- [x] Prepopulate from the active cell. Show mixed coverage explicitly.
  Default to the selection. For a subset of a larger rule use a new ID and
  preserve the existing formula anchor when reusing operands. Only replace by
  ID when editing the entire rule. Show all affected ranges before replacing.
  Clear All in this dialog deletes validation coverage only. Cancel changes
  nothing. Keep the dialog draft on a service error.
- [x] Exercise CRUD for all types, both bound counts, reversed bounds,
  non-ASCII text, maximum lengths, hidden dropdowns, concurrent changes,
  partial clears and single-step Undo/Redo. Verify a one-cell change to a
  multi-range rule leaves the other ranges intact.

#### 6D.3 Grid interaction and clipboard

- [x] Use a 16 px viewport button for both painting and hit testing the trailing dropdown trigger in normal and
  frozen views. Click and Alt+Down request `/validations/choices`. Support
  Up, Down, Enter and Escape, focus return and a visible truncated/source
  error state. A failed request must not commit a value.
- [x] Submit one ordinary typed `edit` for the chosen value. Disable error
  entries. Preserve the value kind supplied by the choices endpoint.
- [x] Expand live popup tests to cover text such as `001` and `=A1`, booleans,
  numbers, temporal kinds, duplicate display strings, changed list sources
  and switching sheets while the popup is open.
- [x] Add `ValidationPromptCard` beside the active cell. Clamp it to the
  viewport without stealing focus or covering the editor. Reposition on
  scroll, resize and pane changes. Render workbook text literally. Combine
  tooltip and accessibility descriptions with comments, links and errors.
- [x] Complete full native copy/paste. The existing Qt payload carries rows
  and merges. Extend the managed `/clipboard` snapshot, OpenAPI, Qt MIME
  encoding and `ClipboardData` decoding together. Return clipped source
  coverage with its origin. Use service-side translation for targets, anchors
  and relative operands exactly once before `apply_paste_rules`. Keep the
  existing destination-coordinate API for direct callers. Preserve absent
  versus empty rule arrays. Reject oversized or malformed transfers before
  modifying the destination. Retain existing Cut restrictions and state checks.
- [x] Test same-sheet copy in Qt and cross-sheet copy, clipped relative
  rules, unsafe shifts, destination enforcement and Undo in the service.
- [x] Extend the Qt suite to overlapping Cut, external text, values-only
  and formats-only paste with active validation and a failing hook.

#### 6D.4 Receipts and Circle Invalid Data

- [x] Handle definitive results in `MainWindow::finishOperation` and the
  reconciliation path. On stop, present one modal alert with the first
  failing address, applicable title, message and total count. Retain rejected
  input in the formula bar. Include `show_error_message` on each service violation and in OpenAPI. Gate the top-level error text on that flag, including cross-sheet hook failures. Use generic feedback when the flag is false or unavailable.
  Never infer a rollback from a network failure.
- [x] Show committed warnings and information in `InlineBanner`. Offer Undo
  for warnings only while that operation remains the current undoable change.
  Invalidate the action after a newer edit, external refresh or workbook
  change.
- [x] Test a lost response followed by reconciliation and a later edit.
- [x] Page `/validations/audit` using the returned cursor and one expected
  state. Stop at 1,000 displayed cells, cancellation, a missing or repeated
  cursor, or exhaustion. Report partial coverage for `blank_scan_limit`
  even when `has_more` is false. Handle time and byte limits explicitly.
  Distinguish a completed clean audit from incomplete or failed work.
- [x] Draw 1.5 px red ovals in both body and frozen panes using theme-aware
  colors. Expose invalid state without color through accessible text.
  Refresh active circles after edits. Clear cancels pending work and removes
  the overlay.
- [x] Check the overlay across filtered rows, scrolling, dark palettes and keyboard use.
  The follow-up also exercises a larger grid font, adjusted row height and frozen panes.
- [ ] Check actual zoom and physical appearance. The preview has no dedicated grid zoom control.
  Physical keyboard and accessibility checks remain separate from Qt event simulation.
- [x] Add `tests/test_validations_desktop.cpp` as `validations_desktop`
  in `CMakeLists.txt` using the attachment suite's isolated view state and
  offscreen setup. Cover the §5.1 fixtures with the real service.
- [x] Test delayed audit replies, overlapping timer events, calculation retry,
  stale response state, paginated timeout, cancellation and close in Qt.
- [x] Exercise a second `STALE_STATE` after the automatic refresh in Qt.

### 5.4 PR 6E — Qualification and documentation

- [x] Build `tests/qualify_validations.py` on the measured-service approach in
  [qualify_attachments.py](../../tests/qualify_attachments.py). Add
  `tests/test_validations_qualification.py` for deterministic small cases.
  Keep full-scale workloads separately runnable. Use temporary workbooks.
- [x] Generate cross-sheet x14 lists, relative custom rules, dates and times,
  and multi-rule ODS fixtures with `generate_feature_workbooks.py`. Record
  producer, generator, hash and remaining gaps in provenance. Keep unsupported
  examples separate from the clean cases. Do not label generated packages as
  Excel- or Calc-saved evidence.
- [x] Repeat the §5.1 workflow through Qt, the SDK and CLI against a local
  service. Compare rejection details, warnings, Undo and visible audit results.
  Verify managed SQL and other supported clients keep their established
  operation boundaries. Do not claim parity for unimplemented write paths.
- [x] Run the matrix below. Record tested revision, commands, OS, CPU,
  Python, SQLite and Qt versions, cache state, repetitions, raw samples,
  median, maximum, peak service RSS and all skips or failures. Separate
  service read time from calculation wait and end-to-end latency.
- [x] Investigate audit latency under concurrent load. The first run with
  competing regression suites took up to 2.013 seconds end to end per page.
  The isolated maximum was 1.293 seconds. The [December 13 follow-up](evidence/excel-fidelity-6-audit-followup.json)
  caps the scan at 1.75 seconds and reserves 250 ms for delivery. Three
  runs per condition returned all 100 addresses in order exactly once.
  Isolated maximum 1.752 s, loaded maximum 1.754 s. Five or six pages
  per audit, 6.328–7.442 s total isolated and 8.239–10.042 s loaded.
  See [verification](evidence/excel-fidelity-7-verification.txt) for test conditions.
- [x] Document the native namespace and upgrade in [native-format-v1.md](native-format-v1.md).
  Update [compatibility](compatibility-v0.md), [coverage](excel-spec-coverage.md),
  [implementation status](implementation-status.md) and the [design index](README.md).
  Add the worked example, keyboard shortcuts, limitations, error codes and
  Python usage to `docs/user/content/`. Register new pages in `docs/user/site.json`.
  Verify the generated CLI, REST and SDK references and developer documentation.

## 6. Verification and exit criteria

### 6.1 Workloads and required outcomes

| Workload | Measurement and pass condition |
| --- | --- |
| Managed writes | Prove atomic stop rollback on edit, paste, fill, move, Replace All, selection import, Undo/Redo and hook writes. Verify warning and information counts, a batch over 100 violations, durable receipt replay and one-step history for ordinary edits. |
| Maximum catalog | 8,192 rules over 255 sheets, including 1,024 on Sheet1. Open ≤5 s, viewport read ≤150 ms, peak service RSS ≤256 MiB. Use sheet filters for latency and test READ_LIMIT on oversized unfiltered responses. Verify the first and last rule and one over-limit rejection for each cap. |
| 100,000 rows | List, numeric and relative custom rules with known violations near page boundaries. Edit acknowledgement ≤100 ms. Audit pages within 2 s, 3 MiB of entries and 4 MiB total on ready data. Verify exact addresses without skips or duplicates. XLSX streaming export plus staged re-import ≤300 s. Peak service RSS ≤256 MiB. |
| 1,000,000 cells | 50,000 × 20 with whole-column, interior and cross-sheet rules. Insert and delete rows and columns through the large structural path within existing budgets and ≤256 MiB RSS. Compare ranges, anchors and both operands to expected coordinates. Check cancellation and rollback. |
| Format fidelity | Both formats and both paths. Exercise all eight types, eight applicable operators, relative and absolute operands, overlapping and disjoint targets, blanks, dropdown inversion, messages, 1900/1904 source dates and selection reports. Independently verify XML and behavior with zero unexpected entries. |
| Direct edit and calculation | Change a stored input externally, refresh and audit without replaying hooks. Verify no silent repair. Compare calculation generation and `dh_calc_*` contents before and after rule-only commits. Check v15 open, recovery and rejection of invalid metadata. |
| Crash and retry | Terminate an isolated service with `SIGKILL` during an uncommitted write and after a committed write before acknowledgement. Reopen and check `PRAGMA integrity_check`, complete old or new state, receipt lookup and no duplicate application. A missing receipt remains unknown. |
| Corpus | Both existing and new supported validation fixtures clean in formulas, mixed and values modes. Zero `known_unreported` for every mode across the entire corpus. Check unsupported examples still report loss. |
| Desktop and service | All 14 expected macOS desktop checks plus the service CTest pass, zero compiler warnings, zero Python failures or errors and zero non-stdlib service dependencies. Record optional skips and any platform-specific differences. |

### 6.2 Commands and evidence

Run from the repository root with Python 3.14, localhost available and a
configured [development build](development.md). Ensure that both `python3`
and `python3.14` resolve to the development interpreter for Qt CLI subprocesses.

```sh
export NO_PROXY=127.0.0.1,localhost
export PYTHONPATH=service:tests

# 6A and 6B baseline
python3.14 -m unittest test_data_validation test_validation_structure test_validations_api test_corpus

# 6C
python3.14 -m unittest test_validations_interchange test_xlsx_degrade test_ods_degrade \
  test_import_stage test_stage_import test_geometry_interchange \
  test_attachments_interchange test_import_chart_paths
python3.14 tests/corpus_scorecard.py --check

# 6D
cmake --build build --parallel
ctest --test-dir build -R '^validations_desktop$' --output-on-failure

# 6E
python3.14 tests/fixtures/corpus/generate_feature_workbooks.py --check
python3.14 tests/corpus_scorecard.py --check
python3.14 -m unittest test_validations_qualification test_corpus test_docs_build
python3.14 tests/qualify_validations.py --repeats 3 \
  --write-evidence docs/design/evidence/excel-fidelity-6-capacity.json

# Before each merge
cmake --build build --parallel
ctest --test-dir build --output-on-failure
git diff --check
```

When fixture coverage changes, regenerate with `python3.14 tests/corpus_scorecard.py`
and inspect the diff before running `--check`. Record outcomes in
`docs/design/evidence/excel-fidelity-6-verification.txt` and link the capacity
JSON and scorecard. Keep unmet targets visible and the increment open until
the checks pass or a scope change is explicitly agreed.
