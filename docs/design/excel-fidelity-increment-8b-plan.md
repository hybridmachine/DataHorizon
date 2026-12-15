# Excel fidelity 8b — Execution record

See the [design](excel-fidelity-increment-8b-design.md). Base revision
`5acf9c5` includes Increment 7. Work proceeds locally in the following order.

- [x] A. Translate dynamic operators in both directions through the shared
  formula path. Verify nested expressions, selection guards and literal text.
- [x] B. Verify array arguments, session invalidation and reads
  outside the anchor. Cover edit, obstruct, unblock, reopen and direct refresh.
- [x] C. Implement bounded and streaming XLSX dynamic metadata, cache
  handling and export. Test mixed, values and formulas, styles and conflicts.
- [ ] D. Implement fixed array ownership, calculation and edit protection
  together. Include native format and calculation version gates, direct
  access, hooks, history, structural maintenance and managed clients.
- [ ] E. Transfer fixed arrays, qualify ODS behavior and expose ownership
  in Qt. Exercise keyboard edits, selection and accessible descriptions.
- [ ] F. Run capacity, recovery, corpus and full regression qualification.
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

**C boundaries.** The readers verify the XLDAPR chain. Unknown shapes and
legacy CSE retain reported fallback. Single-cell metadata on consumers of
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
   access still uses the earlier reported fallback for legacy CSE imports.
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
5. **D4b next.** Carry fixed bounds through reviewed import, bump the v8
   stage and cover the catalog with its digest. Verify stale, malformed,
   cancelled and tampered imports leave the target intact. When adding
   package support in E, preserve the data-table warning in the mixed
   legacy fixture and replace the temporary formula-export guard only
   for transfers that preserve ownership.

For D4b, the [stage digest](../../service/datahorizon/import_stage.py)
already covers each sheet's normalized geometry. Use the same bounds on
inline and staged workbook imports through [geometry validation and
application](../../service/datahorizon/geometry_interchange.py). Check
anchors, children and workbook totals against the destination transaction
before dispatching hooks. Exercise both replace-empty and add-sheets and
rerun the service suite after integration. The [D4a test record](evidence/excel-fidelity-8b-verification.txt)
includes two corrected fixture failures and the subsequent 349-test run.
