# References across edits and transfers

The [compatibility contract](compatibility-v0.md) and
[same-sheet Cut contract](editing-lists-next-ten.md#formula-aware-cut)
apply to managed edits. This note records the cases covered for
[issue 211](https://github.com/hybridmachine/DataHorizon/issues/211).
Direct SQLite edits still bypass these operations.

## Same-sheet Cut

- Moving a complete worksheet table keeps its ID, columns, filters and
  structured references. A standalone AutoFilter also moves with its
  complete range. Filter column numbers follow the horizontal offset.
  Undo and Redo validate the table layout after restoring all objects.
  This allows one table to occupy another moved table's former position.
- A cut within a single table's data rows keeps the table in place.
  A partial move across its boundary can change the table that supplies
  `[@Qty]`. The service refuses that move, a partial move of headers or
  totals, and a destination that would overwrite another table. A
  standalone filter allows data cells to cross its boundary, but protects
  the header.
- A chart range follows the complete source rectangle. A cut through only
  part of a range now fails, superseding the partial-overlap behavior in
  the [stage 2 plan](charts-stage-2-plan.md). Chart anchors stay in place.
  This check covers readable range sources. Relational and query sources
  use their own identities.
- A moved validation slice takes its relative template from the first
  covered source cell. Absolute components that refer into the cut follow
  those cells. Relative components shift once with the slice. A surviving
  rule whose anchor was cut uses its first remaining cell as the new
  origin. The service also updates references from rules on other sheets.
  For example, cutting A2:B3 to D6:E7 changes a validation on B2 with
  `=B2>$A$2` to `=E6>$D$6` on E6.

The service rejects a split chart source, a split fixed validation
range, an unsafe table move or an ambiguous validation transform with
`REFERENCE_TRANSFORM_UNAVAILABLE`. The managed operation rolls back the
cell and metadata changes together and records a failure receipt. Copy
remains available when the intent is to duplicate cells. Validation
rules store one expression per anchor. There is no per-cell expansion
of relative expressions into separate rules for every potential target.

## Transfer evidence and limits

The [integrated fixtures](../../tests/test_reference_maintenance.py) fill a
table column with `=[@Qty]+$A2`, sum it from another sheet with a local
name and an absolute reference, and check a chart and a validation list
against the same two records. The tests run row and column insertion and
deletion through both engine paths using the same small inputs. They also
cover Cut, history, native reopen, bounded and streaming workbook exports,
and reimport through the bounded readers. The
[large validation fixture](../../tests/test_validation_structure.py)
separately exercises the ordinary size threshold. Structural edits still
clear history.

XLSX retains the calculated column definition in this fixture. ODS uses
database ranges. Both ODS writers report omitted calculated formulas,
totals formulas, totals functions and totals-row metadata under
`sheet.table`. Cell content travels separately. Structured references
become A1 references with fixed columns and rows, except that `@` and
`#This Row` retain a relative row. This keeps the list source stable at
both ends of a validation range. The report records
`formula.structured_reference` because the resulting coordinates cannot
track a future table resize.

Selection transfer covers local A1 formulas in XLSX and ODS. Offsetting
the import translates only relative components. Use whole-workbook
export for names, structured references and cross-sheet formulas.
[Name moves](../../tests/test_move_names.py) and
[fixed-array moves](../../tests/test_fixed_array_edits.py) have separate
tests. The combined fixture does not establish compatibility for every
combination of arrays, names and rules, external workbook links, or
dynamic targets computed from strings. Desktop Excel and LibreOffice
have not been exercised against these fixtures.
