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
2. **Next.** Bind ownership to a validated native sheet catalog with version gating.
   Keep the formula in the cell. Include the catalog in freshness and
   candidate discovery, including the worker's read-only snapshot and
   transactional calculations. Validate the catalog, anchors, children,
   merge conflicts and bounds on open, refresh and recovery. A direct edit
   must never trigger a retrospective hook. Exercise migrations, rollback
   and tampering before admitting a new format.
3. Guard managed writes at the engine and validate the final transaction
   after hooks. Cover all content edits, paste, cut, clear, fill, sort,
   replace, structural changes and history. Partial changes must roll back
   the entire operation. Styling must remain possible. Coordinate ordinary
   and large structural paths before enabling import.
4. Expose whole-array replace and delete plus ownership on reads through
   REST, OpenAPI, SDK and managed CLI. Carry metadata through the reviewed
   import stage with a digest and version gate. Preserve the unsupported
   data-table report in the mixed legacy fixture when the CSE portion works.
