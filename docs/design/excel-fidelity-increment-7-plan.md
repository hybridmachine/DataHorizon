# Excel Fidelity Increment 7 — Conditional formatting

**Local development preview · December 13, 2026 · Baseline `main` at `477c428`**

[Programme](excel-fidelity-plan.md#increment-7-conditional-formatting) ·
[Status](implementation-status.md) · [Compatibility](compatibility-v0.md)

The implementation follows the [approved order](excel-fidelity-plan.md#4-the-ten-increments).
See [verification](evidence/excel-fidelity-7-verification.txt), [capacity](evidence/excel-fidelity-7-capacity.json),
[the macOS dialog](evidence/excel-fidelity-7-macos.png) and [the guide](../user/content/guide/spreadsheets/conditional-formatting.md).
An open checkbox means part of the stated test matrix or scope remains unverified.
The validation audit passed on all six [follow-up samples](evidence/excel-fidelity-6-audit-followup.json).

**User outcome.** Open a workbook, see which values cross a threshold, edit a
value and watch the affected colors change across the sheet. Reorder rules,
undo the change, export and reopen. The rules must still respond to edits,
and the original cell styles must remain editable.

## 1. Finish validation qualification

Keep this as a separate review against v15. The [6E record](evidence/excel-fidelity-6-verification.txt)
measured a maximum audit page of 1.293 s in isolation and 2.013 s while the
service and desktop suites ran. The two-second end-to-end target still applies.

- [x] Reproduce both runs with [qualify_validations.py](../../tests/qualify_validations.py).
  Keep 100,000 rows, three rules, 20 violations per page and the same competing
  suites. Run the driver three times per condition. Its `--repeats` option
  repeats only the catalog. Save each sample separately, including failures.
- [x] Time wait and pin, candidate scan, rule evaluation, serialization and HTTP
  separately. Check the deadline in `validations_api.read_audit` and cursor
  handling in `validations._audit_workbook_pinned`. If scans consume the entire
  response budget, reserve time for delivery and resume from the last fully
  checked coordinate. Test a page with no violations, cancellation, a stale
  cursor and a violation on either side of a page boundary.
- [x] Require all 100 expected addresses exactly once, in order, at most 3 MiB
  of entries and 4 MiB per response, and every ready-data page ≤2 s in both
  runs. Report total audit time and page count too. Preserve the original
  measurements and record any remaining miss.
- [x] Extend automated coverage for the six [Qt scenarios](excel-fidelity-increment-6-plan.md#53-pr-6d--qt-widgets)
  in [test_validations_desktop.cpp](../../tests/test_validations_desktop.cpp).
  Cover rule editing and partial clears, typed choices and switching sheets,
  clipboard modes with hook failure, lost receipts followed by a later edit,
  circles in filtered and frozen views, and a second stale response after
  automatic refresh. Verify the second failure stops retries and clears stale
  circles.
- [ ] Record physical keyboard and appearance checks separately, including
  dedicated zoom behavior when the desktop provides that control.

Close the corresponding boxes in the Increment 6 plan only with evidence.
Keep unresolved checks visible in status until they pass or the scope changes
explicitly. The audit is a separate qualification issue from the dependencies
for conditional formatting.

## 2. Acceptance cases for Increment 7

Start with the [existing workbook](../../tests/fixtures/corpus/conditional-formatting.xlsx).
The 31-file baseline recorded six
stored cells and two omitted rules in each of `formulas`, `mixed` and `values`.
Use native rules for the first engine tests, then run the same cases through
both import paths, Qt and export/re-import.

| Case | Action | Required observation |
| --- | --- | --- |
| Threshold | Open Rules!A1:A3 containing 5, 50, 500. Change A2 to 101, then 100. | Only A3 starts bold with dark red text and pale red fill. A2 gains that appearance at 101 and loses it at 100. Stored styles stay unchanged. |
| Scale | B1:B3 contains 1, 2, 3. Read B2 alone, then change B3 to 2. | B1 starts white, B3 green and B2 between them. B2 becomes green even though B3 is outside the read. Undo restores the original shade. |
| Overlap | Apply a high-priority red font and a lower blue font plus bold. Toggle Stop If True, then reorder. | Red and bold combine initially. Stopping removes the lower bold. Moving blue first makes blue win. Undo restores order and flags. |
| Relative formula | Apply `=$A2>10` to C2:C5 and E2:E5. Remove C2 from coverage, then insert a row above row 3. | Each remaining cell still tests column A on its own source row, including in a filtered view and after export. |
| Sparse cells | Highlight blank D2:D50000. Read one tile, edit D3, clear its contents. | Empty cells render without stored placeholders. D3 loses and regains the highlight. SQLite contains no extra rows from reading. |
| Limits | Exceed the measured statistics limit by one cell and overlap a lower rule. | The read identifies the affected rule and reason. No sample or stale color is presented as an exact result. Independent cells still render. |

The [current scorecard](evidence/excel-fidelity-scorecard.json) covers 33 files.
The supported XLSX and ODS fixtures are clean in each mode. The unsupported
icon fixture retains its conversion warning.

## 3. Delivery sequence

| Review | Deliverable | Ready to merge when |
| --- | --- | --- |
| 7A | Rule model, evaluation experiment and reference transforms | In-memory tests cover the acceptance cases and establish measured tile limits. Helpers remain internal. |
| 7B | Native persistence, managed writes and viewport reads | All managed clients can create, inspect, reorder and remove working rules. History and failure tests pass. |
| 7C | XLSX and ODS interchange | Both formats preserve supported behavior and explicitly report loss on all paths. |
| 7D | Qt rendering and rule manager | A user can complete the acceptance cases in the desktop app. |
| 7E | Qualification, evidence and guides | The measured gates in §4 pass and remaining limitations are published. |

Keep each review independently testable. Introduce engine operations and their
REST, OpenAPI, SDK and CLI support together, as required by the
[client contract](excel-fidelity-plan.md#54-clients-and-display).

### 7A · Prove evaluation and cost

- [x] Add a focused service module and table-driven tests. Represent each rule
  with a workbook-unique UUID, one or more rectangles, explicit formula anchor,
  type, typed operands, stop flag and either a differential style or visual
  settings. Array order sets priority, highest first. Retain overlaps. The
  validation helper that carves older rules on insertion is unsuitable here.
- [x] Test clipping, translation and structural changes as pure transforms.
  Reuse the existing reference scanner. When an anchor disappears, rebase
  operands at a surviving cell before shifting. Check mixed absolute and
  relative references by evaluating the same surviving cells before and after.
- [x] Cover value comparisons including between, formulas, text contains,
  begins and ends, blanks, errors, duplicates, unique values, top and bottom
  counts or percentages, above and below average, date periods, two- and
  three-color scales, data bars and icon sets. Test negation where supported.
  Use typed values, the existing formula evaluator, names, table references
  and session clock. Reading must never activate workbook code.
- [x] Define fixtures for ties at rank boundaries, percent rounding, empty
  ranges, all-equal values, mixed types, error literals, dates at midnight,
  negative bars and inclusive icon thresholds. Compare overlapping areas as
  a union in source coordinates. Count a cell once per rule, including hidden
  rows. Check the optimized implementation against a simple full scan on
  small randomized sheets.
- [x] Resolve the base style using the existing cell, row and column precedence.
  First matching rule wins each explicitly supplied property, including
  explicit false. Combine independent attributes until a matching stop.
  Apply the resulting number format before generating display text. Explicit
  conditional text color wins over number-section color. Keep at most one
  visual per kind and reserve visual space independently of stored text.
- [x] Prototype a bounded index of intersecting rules and a byte-limited
  in-memory statistics cache. Measure 1k, 10k and 100k target cells, dense and
  sparse, on cold and warm 32 × 16 tiles. Stress distinct values, overlapping
  rules and disjoint ranges. Track cells scanned, time, memory and cancellation.
  Pick limits for scanned cells, distinct keys, overlaps and cache bytes from
  the largest passing cases. Never scan a whole column once per visible cell.
- [x] Invalidate on input state, rule, name, table, sheet or calculation
  changes, including offscreen precedents, direct refresh and session-clock
  changes. Start with conservative invalidation. Publish completed results
  only against the same snapshot. Test an edit during a scan and an aborted
  transaction. A limit yields `not_evaluated` with a reason. With uncertain
  precedence, retain the base style and report the affected cell.

### 7B · Store, edit and display through the service

- [x] Store one v16 `dh_objects` row per affected sheet under
  `conditional_formatting`, ID `rules`, with a JSON array named `rules`. Upgrade from
  v1–15 on the first committed use. Delete empty objects and retain v16 on
  Undo. Test version gates, copy, recovery, rollback and direct refresh.
  Start with the v15 catalog limits of 1,024 rules per sheet, 8,192 per book,
  256 rectangles per rule and 512 KiB per sheet. Recheck aggregate object
  budgets with validations present and reject excess atomically.
- [x] Add state-checked `POST /v1/workbooks/{id}/conditional-formats` with
  sheet and optional cell or range filters. Add `conditional_format_set`,
  `conditional_format_delete` and `conditional_format_reorder` through
  `/operations`. Reorder requires a complete permutation of the sheet's IDs.
  Publish capabilities, examples, schemas and matching SDK and managed CLI
  commands. Test read-only inspection, stale edits, duplicate IDs, lost
  acknowledgements, replay and one-step Undo/Redo.
- [x] Use one resolver in both branches of [Workbook.read](../../service/datahorizon/engine.py).
  Test cached, fresh and required-current reads, projected rows, merged anchors,
  spills and blanks carrying attachments. Return stored `style` separately
  from `effective_style`, plus bounded visual descriptors and diagnostics.
  Include styled empty cells once. Charge all fields to the 4 MiB response.
  Keep raw style snapshots and exports free of computed overlays.
- [x] Treat pending dependencies separately from permanent limits. Cached
  reads return pending formatting promptly, even for a literal depending on
  an offscreen formula. Queue relevant calculations and refresh on progress.
  Required-current reads wait before pinning and recheck state. Formatting
  alone must never change cell values, write calculated results, trigger
  cell-change hooks or reject a valid input because a condition failed.

| Change | Required behavior on both bounded and large paths where available |
| --- | --- |
| Edit, sort, Replace All, clear contents, merge/unmerge | Keep coverage at source coordinates. Re-evaluate after changes. Paint only the merged anchor. |
| Clear Formats or Clear All | Subtract the selection, preserve remaining formulas and relative order. Reject excess fragmentation atomically. |
| Full native copy or formats paste | Clip source coverage, translate once on the service, assign fresh IDs and preserve relative priority. Replace covered destination slices when supplied. An empty rule list clears them. An absent list preserves them. |
| Values paste, external text, selection import | Preserve destination rules. Never copy resolved highlights into base styles. |
| Cut and fill | Snapshot before overlap, move slices on Cut and extend seed coverage on fill. Test all fill directions and series. |
| Insert/delete axes, rename or duplicate sheets, remove sheets and tables | Transform targets, anchors and operands together in the ordinary and `large_structure.py` paths. Preserve whole axes. Duplicate with fresh IDs, retarget self-references and expose broken references. Reject unsafe shifts before writing. |
| Hooks, history and direct SQLite | Roll back rule and cell changes together on a hook veto. Preserve existing large-edit history boundaries. Refresh external changes without repair or replay. |

### 7C · Preserve live rules across file formats

- [x] Add normalized rules to sheet geometry, bump [ImportStage](../../service/datahorizon/import_stage.py)
  from v7 to v8 and include them in the reviewed digest. Reject stale stages
  and tampered priorities. Test bounded and staged create and add-sheets,
  name conflicts, cancellation and a structural hook veto.
- [x] Share XLSX mapping across readers and writers. Resolve `sqref`, priority,
  `stopIfTrue`, formulas, thresholds, themes and sparse `dxfs`. Deduplicate
  differential styles independently of cell styles. Preserve explicit false
  and the fixture's background-only fill. Emit rules before validations.
- [x] In [xlsx_stream.py](../../service/datahorizon/xlsx_stream.py), retain one
  complete `cfRule` with its children and capture the parent target separately.
  The depth-four parser would otherwise detach formulas and buffer a whole
  x14 container. Pair extension and fallback by ID once, including targets
  that arrive after the rule. Exercise oversized containers, conflicting
  twins and [bounded feature counts](../../tests/test_feature_bounds.py).
- [x] Map ODS `calcext:conditional-formats` and applicable `style:map`
  conditions. Survey style definitions before cells. Extend the streaming
  record set, retain repeated blank spans and avoid double counting a
  fallback. Write supported equivalents and report each transformation.
- [x] Keep rules live across all three cell import modes. Selection export
  counts intersecting rules once via `_selection_catalog`. Selection import
  reports excluded rules. Keep `sheet.feature / conditional_formatting` for
  omissions and approximations. Preserve diagnostics for unsupported rules
  in both feature collectors. Verify XML independently and inspect XLSX
  with openpyxl in tests. Compare behavior after edits across all bounded
  and streamed reader/writer combinations.

### 7D · Qt Widgets

- [x] Extend [SheetModel](../../desktop/sheetmodel.cpp) and [cell painting](../../desktop/cellpaint.cpp)
  for service-supplied styles, bars and icons in body and frozen panes.
  Include formatting-only pending tiles in generation refresh. Discard late
  replies after sheet, workbook or projection changes. Avoid retry loops on
  permanent limits. Provide accessible text for visual meaning and failures.
- [x] Add **Home → Conditional Formatting** with common presets, New Rule,
  Manage Rules and Clear Rules. The manager lists priority, description,
  preview, Applies to and Stop If True. Filter by selection or sheet.
  Support keyboard editing, move up/down, deletion, cancel, inspection on
  read-only handles and draft recovery after stale state.
- [x] Register `conditional_formats_desktop` in CMake and
  [toolchain verification](../../tests/toolchain_report.py). Exercise live REST,
  keyboard use, changed cell sizes, dark palettes, clipped bars, rich text, selection,
  validation circles and comment markers. Record a native macOS capture.
- [ ] Confirm contrast and zoom visually with platform accessibility tools.
  Automated paint checks cover rendering and accessible descriptions.

## 4. Qualification and handoff

| Workload | Pass condition |
| --- | --- |
| Maximum catalog and worst supported tile | Open ≤5 s, ready viewport ≤150 ms and peak service RSS ≤256 MiB. Report cold and warm runs separately and test one over each cap. |
| 100,000 rows | Edit acknowledgement ≤100 ms. A changed extremum updates every affected tile or gives the documented limit. Streaming XLSX export plus staged re-import ≤300 s. Check exact results at the supported statistics bound. |
| 1,000,000 cells, 50,000 × 20 | Insert and delete rows and columns under existing structural budgets. Verify targets, formulas, cancellation, rollback and ≤256 MiB service RSS. |
| Recovery | Kill the service before commit and after commit before acknowledgement. Reopen, verify integrity, old or new state and receipt reconciliation. Missing receipts remain unknown. |
| Formats and corpus | Existing XLSX and new supported XLSX/ODS cases clean in all modes, behavior verified after edits. Update provenance only after those assertions pass. Keep an unsupported fixture and zero `known_unreported` entries in every mode. |

Run from a configured [development build](development.md) with localhost
available. The first group can run on the baseline.

```sh
export PYTHONPATH=service:tests NO_PROXY=127.0.0.1,localhost
python3.14 tests/fixtures/corpus/generate_feature_workbooks.py --check
python3.14 tests/corpus_scorecard.py --check
python3.14 -m unittest test_corpus test_validations_qualification
ctest --test-dir build -R '^validations_desktop$' --output-on-failure

# After adding the Increment 7 tests and driver
python3.14 -m unittest test_conditional_formats test_conditional_formats_api \
  test_conditional_formats_interchange test_conditional_formats_qualification
python3.14 tests/qualify_conditional_formats.py --repeats 3 \
  --write-evidence docs/design/evidence/excel-fidelity-7-capacity.json
cmake --build build --parallel
ctest --test-dir build --output-on-failure
git diff --check
```

Record the tested revision, environment, raw timings, medians, maxima, RSS,
skips and failures in the capacity JSON and `evidence/excel-fidelity-7-verification.txt`.
Require all registered suites to pass and the production service to remain
standard-library only. Update native format, compatibility, spec coverage,
status, generated client references and the user guide. Distinguish generated
fixtures from Excel- and LibreOffice-saved files, and local macOS evidence
from Windows, Linux and physical accessibility results.
