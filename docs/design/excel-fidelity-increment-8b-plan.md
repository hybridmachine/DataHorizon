# Excel fidelity 8b — Execution record

See the [design](excel-fidelity-increment-8b-design.md). Base revision
`5acf9c5` includes Increment 7. Work proceeds locally in the following order.

- [x] A. Translate dynamic operators in both directions through the shared
  formula path. Verify nested expressions, selection guards and literal text.
- [x] B. Verify array arguments, session invalidation and reads
  outside the anchor. Cover edit, obstruct, unblock, reopen and direct refresh.
- [x] C. Implement bounded and streaming XLSX dynamic metadata, cache
  handling and export. Test mixed, values and formulas, styles and conflicts.
- [x] D. Implement fixed array ownership, calculation and edit protection
  together. Include native format and calculation version gates, direct
  access, hooks, history, structural maintenance and managed clients.
- [x] E. Transfer fixed arrays, qualify ODS behavior and expose ownership
  in Qt. Exercise keyboard edits, selection and accessible descriptions.
- [x] F. Run capacity, recovery, corpus and full regression qualification.
  Update spec coverage, compatibility, user guide and evidence with limits.

## December 15 checkpoint

[Verification](evidence/excel-fidelity-8b-verification.txt) covers the local
dynamic subset. The [benchmark](evidence/excel-fidelity-8b-dynamic.json)
uses a new service for each size. The [scorecard](evidence/excel-fidelity-scorecard.json)
adds one generated XLSX file. None of the previous files changed status.

**B scope correction.** Reading the anchor itself reproduced `#VALUE!` for
`=A1:A3*B1:B3`. This is an explicit compatibility case in
`formulas.test_array_runtime` and the calculation corpus. Candidate discovery
alone could not fix it. Calculation version 11 now evaluates operators on
range operands when a function requests an array argument. It also preserves
individual error elements. The scalar contract outside this context remains
in force. The new dynamic XLSX reader limits cache consumption to supported
shapes. Top-level array arithmetic on ordinary ranges requires explicit
array context in D.

**C boundaries.** The readers verify the XLDAPR chain. At this point unknown shapes and
legacy CSE retained reported fallback. Single-cell metadata on consumers of
`@` and `#` is supported, including XlsxWriter output. Formula export requests
recalculation using a one-cell initial reference. See the [contract](compatibility-v0.md#dynamic-arrays-in-xlsx)
for extent, ordering and selection restrictions. The service continues to
use the standard library only.

## D — Fixed arrays

1. **Calculator experiment complete.** The [isolated tests](../../tests/formulas/test_fixed_arrays.py)
   reproduce the product in `array-data-table.xlsx` C1:C3 as 2, 12 and 30
   and its single-cell SUM as 44. They cover short and oversized results,
   error elements, a 65,536-cell target, child-first reads, cycles, sparse
   aggregates, cross-sheet references and a dynamic spill blocked by an
   unevaluated reservation. The tests inject bounds in memory. Workbook
   access at this point used the earlier reported fallback for legacy CSE.
2. **Native experiment complete.** The
   [catalog tests](../../tests/test_fixed_array_catalog.py) initially raised
   the ceiling only in their process. They exercise rollback from v17 to v9, open,
   recovery, snapshots, direct edits, cache invalidation, plain arithmetic
   with no producer function, worker and transactional reads.
3. **Protected edits complete locally.** [Engine tests](../../tests/test_fixed_array_edits.py)
   cover atomic rollback, style-only edits, sort projections, move and
   reference history, merges, hooks, ordinary and staged structure including
   a 10,001-row shift. Structure retains the existing history reset.
4. **D4a complete locally.** The service now accepts v17 without a test
   override. [Client tests](../../tests/test_fixed_array_api.py) exercise
   whole-array set, replacement, deletion and ownership through REST,
   OpenAPI, SDK and managed CLI. Crash tests cover both sides of commit.
   [Capacity runs](evidence/excel-fidelity-8b-fixed.json) cover 256 owners
   and 262,144 reserved coordinates in separate workbooks. A worker fix
   releases per-formula calculators before cyclic garbage collection.
5. **D4b complete locally.** The [v9 stage](../../service/datahorizon/import_stage.py)
   lists fixed bounds and includes them in its geometry digest. [Import tests](../../tests/test_fixed_array_import.py)
   cover both targets, inline and staged payloads, stale and tampered
   plans, malformed input, workbook budgets, cancellation, hook reads
   and rollback. [Verification](evidence/excel-fidelity-8b-verification.txt)
   includes the corrected D4a fixtures and D4b integration run.

## E — Package transfer and Qt

1. **E1 complete locally.** The [XLSX tests](../../tests/test_xlsx_fixed_arrays.py)
   cover both readers and writers, metadata separation, edits and history.
   The [scorecard](evidence/excel-fidelity-scorecard.json) now records 15
   stored inputs instead of 17 for the mixed legacy fixture in formulas
   and mixed modes. The what-if table at B8 retains its warning. The clean
   file counts are unchanged.
2. **E2 complete locally.** The [ODS tests](../../tests/test_ods_fixed_arrays.py)
   cover matrix dimensions, repeated runs, collisions, styles and failed
   conversion. [Transfer measurements](evidence/excel-fidelity-8b-transfers.json)
   exercise the 65,536-cell limit and both streamed round trips. These
   are synthetic examples. Excel and Calc verification remain open.
3. **E3 complete locally.** The [Qt test](../../tests/test_formula_reach_desktop.cpp)
   uses the formula bar and in-cell editor, a 40-row reservation, partial
   edit and clear protection, whole-array replacement and removal, Undo,
   projected rows, accessible descriptions and correction of a rejected
   two-dimensional draft. The grid also rejects 65,537 cells and handles
   entry, selection and clearing at 65,536.

## F — Qualification

The [first regression](evidence/excel-fidelity-8b-verification.txt) had
one failure among 2,978 tests. The differential test compared a pending
result with a number. The [fresh read contract](calculation-stage-4-plan.md)
allows unfinished results after two seconds. The test now checks every
published result before a bounded wait at the same state and then checks
the complete grid. The four differential tests and blocked-worker
contract passed. The reason for the original delay remains unknown.

The desktop regression passed 14 targets. Two workspace CLI tests
picked Xcode Python 3.9 instead of CMake's 3.14. The workspace now
uses the same interpreter resolver as the service and all 72 checks
passed on rerun. Final service discovery ran 2,978 tests in 701.753 s
with 41 skips and no failures. This completes the local 8b checks.
Physical input, accessibility, Windows, Linux and vendor comparisons
remain outside this evidence.

### Roadmap after local qualification

For 8c, measure formula evaluation coverage separately from the number
of files without warnings. The live registry contains all 22 explicitly
named candidates in the original 8c list and 495 functions in total.
The only unsupported function in the current scorecard is INFO in
`unsupported.xlsx`. The [parity audit](evidence/excel-function-parity-audit.txt)
lists INFO under host-dependent functions awaiting an owner decision.
The other unevaluable case is an external reference. Keep both reports.
The scorecard has no Excel-saved or LibreOffice-saved files, so it cannot
yet establish vendor agreement.
