# Excel fidelity 8b — Array formulas

Working design, December 14–15, 2026. Follows [the programme, §11](excel-fidelity-plan.md#11-increment-8-formula-reach)
and the [8a deferrals](excel-fidelity-increment-8a-plan.md). This note separates
existing behavior from proposed changes. The preview remains local.

## Two kinds of ownership

The calculator already evaluates array constants, lifted operators, dynamic
functions, implicit intersection and spill references. A dynamic anchor is a
normal stored formula. Its rectangle belongs to the calculation session.
Only the upper left input is durable. Destination cells can have styles.
A stored value blocks growth with `#SPILL!`. A change of shape must remove
the old projection and refresh readers of both rectangles, even if the reader
only references a child. This must work across reopen, direct SQLite refresh,
the background worker, a transaction and a viewport that excludes the anchor.
Keep the 65,536 element bound. Never persist spill results as ordinary inputs.

A legacy Ctrl+Shift+Enter (CSE) formula owns a fixed rectangle until the user
removes or replaces the entire array. A single-cell CSE can still evaluate an
array expression. Clipping, repeating scalar results and padding short arrays
need tests independent of dynamic resizing. The local v17 representation
is a versioned sheet object with bounds and an ordinary formula at its top left.
The object reserves all its cells, including blanks. Reject partial managed
content edits, hook writes, overlapping arrays, merges and structural splits
atomically. Allow styling. Moving or deleting a whole array must maintain
history, references and derived state in the same transaction. Invalid external
edits must be visible on refresh without repair or replay. Keep unsupported formulas and selection import
losses visible in the conversion report.

## File boundary

Use the shared parser's token boundaries to convert Excel's
[operator spellings](https://xlsxwriter.readthedocs.io/working_with_formulas.html#dynamic-arrays-the-spilled-range-operator)
for `@` and `#`. Preserve precedence, text, quoted sheets, structured
references and error literals. Selection checks run on native expressions.

For a dynamic XLSX array resolve the workbook sheetMetadata relationship,
the cell's one-based cm index, metadata type and future block, and the
[XLDAPR dynamic flag](https://github.com/jmcnamara/XlsxWriter/blob/main/xlsxwriter/metadata.py).
A formula name or cm attribute alone is insufficient. In formulas and mixed
modes, consume covered caches only for an admitted, correctly anchored
rectangle. Preserve styles. In values mode keep the file's cached results.
Conflicting formulas or ambiguous ownership must never silently discard
inputs. Respect package, worksheet, array and source limits in both readers.
What-if data tables keep the existing reported fallback.

Both XLSX writers should describe dynamic anchors using one shared metadata
part and request target recalculation. A one-cell initial reference allows
streaming without evaluating the workbook. Values exports need current results
and must include projected children. Verify generated XML separately from
round trips. Track ODS matrix coverage and report unsupported conversions.

### Fixed workbook transfer

For a supported XLSX array formula with an explicit reference and no
cell metadata index, use the full reference as fixed bounds. Require
the formula at the top left. Write the same reference without dynamic
metadata even if the formula uses SEQUENCE. Keep unknown metadata on
the reported fallback path. For ODS require both matrix dimensions.
Reject repeated anchors, conflicting formulas and runs crossing an
ownership boundary. Preserve styles when replacing cached child values
with calculated results. Values imports retain file caches.

Formula exports can include complete arrays subject to the usual
reference checks. Refuse partial arrays, record projections with fixed
ownership and untranslatable matrix anchors. Bounded ODS can include
current results. Streamed ODS reports omitted caches. The target must
recalculate. Selection imports cannot install reservations and report
fallback in formulas and mixed modes.

## Acceptance

Use focused parser tests, XLSX examples with deliberately stale caches,
downstream edits, worker and managed-read tests, and negative cases for
malformed packages. Qualify fixed arrays with partial and whole edits,
Undo/Redo, cancellation, crash recovery, structural work at scale, REST
clients and Qt. Record corpus changes only after behavioral assertions.
Keep synthetic evidence separate from vendor-saved workbooks.

## Fixed evaluation boundary

The calculator accepts a parsed expression, the current
anchor and a target shape. The caller owns the reservation. Evaluate
operators inside that formula as array expressions, including products
inside SUM. Do not pass array context into an ordinary precedent cell.
Restore context on errors and interrupted evaluation. The service checks
the existing array size limit before evaluation. The local projection
repeats unit axes, clips larger axes and pads missing coordinates of
non-unit axes with `#N/A`. Check this behavior against vendor-saved files
before claiming parity. The [editing rules](https://support.microsoft.com/en-us/excel/rules-for-changing-array-formulas)
require whole-array operations. The local service enforces those guards
for managed writes. Workbook import uses the reviewed transfer path below.

The isolated calculator accepts prevalidated `ArrayBounds` at construction.
The reservation blocks a dynamic spill before the fixed anchor runs.
For a read of a projected cell or a sparse range that intersects children,
the calculator resolves the owner through its normal dependency stack.
Fixed and dynamic results share the rectangle and child indexes. Only
dynamic results expand a spill reference. A fixed cell follows the
existing scalar fallback for `#`. The 256-owner cap bounds linear scans.
Worker and transactional readers restore projections along with cached
anchors. Pinned clipboard reads probe only requested rows and columns
in the session index.

## Local v17 native catalog

Use one `dh_objects` row per participating sheet with namespace
`fixed_arrays`, id `ranges` and payload such as
`{"ranges":[[1,3,3,3],[1,5,1,5]]}`. Coordinates are inclusive, one-based
and strictly sorted. Delete the object when the last rectangle goes away.
Reserve at most 256 rectangles and 262,144 coordinates across the workbook,
with at most 65,536 per rectangle and 16 KiB of metadata per sheet. These
initial limits bound linear reservation searches and projection memory.
Keep sheet IDs in the existing foreign key. Validate the formula syntax at
each anchor and refuse any overlapping merge or second reservation. Only
absent cells and empty auto inputs may be children. Explicit null and empty
text are user content. The existing sheet digest includes catalog identity
and payload so a direct resize invalidates old results on reopen or refresh.

The workbook validates the full catalog inside its existing read budget.
Worker snapshots load the same bounds. Single-cell fixed formulas and
formulas whose static precedents intersect a reservation stay in the
calculation session. This prevents a durable scalar result from outliving
the array that supplied it. Calculation version 11 already covers the
array operators. Files with no reservations retain their existing digest.
The D2 and D3 tests first exercised v17 with the public ceiling held at
16. The local service now accepts v17. Formula writers reject a transfer
that would lose fixed ownership.

## Managed edits

Use `fixed_array_set` to create a reservation or replace its formula at
the same bounds. Use `fixed_array_delete` to remove the full reservation
and anchor input. Both operations require inclusive coordinates and the
normal managed state token. The receipt records the rectangle and deletion
flag. A read reports intersecting rectangles in `fixed_arrays` in absolute
sheet coordinates, even if the anchor is outside the requested rows.
Clipboard reads omit the anchor source and mark both anchors and children
with `fixed_array_member`. Values and styles remain available.

## Desktop editing

Each cached tile keeps intersecting rectangles in source coordinates.
A child on another tile can describe its owner even while calculation
is pending. Tooltips and accessible text identify the range and anchor.
The delegate refuses ordinary edits to members. Select fixed array
sets the current cell to the anchor and selects the full rectangle.
Only this exact selection enables replacement in the formula bar.
Clear contents removes the reservation and formula in one operation.

Ctrl+Shift+Enter in either editor submits a formula against the visible
source selection. On macOS use Command+Shift+Return. The top left anchors
the formula regardless of the active corner. The service permits an
unchanged formula there and checks all other inputs and merges even
outside the viewport. A draft for an existing array retains the origin
sheet and both corners while pointing elsewhere. Restore those bounds
when correcting a rejected draft. The array ceiling of 65,536 applies
to this path. General address entry retains its 10,000-cell
limit. List projections permit inspection only.

## Reviewed import

Use the same `geometry.fixed_arrays` rectangles on a bounded workbook
and in the v9 review stage. Stage summaries include the full bounds
even when the sample omits the anchor. Stage validation checks the
top-left formula, empty child inputs, merge intersections and limits.
The digest already includes sheet geometry and stored inputs. On apply,
verify it inside a pinned read transaction, then count the destination's
existing reservations against the workbook budget. Fail invalid plans
before the before-structure event. Install bounds in the same transaction
as cells, validate again after name rewrites and expose projections to
the after-structure handler. A rejected hook rolls back the entire import
and any format upgrade. Structural import resets history as before.

## Protected edits

Reject explicit content edits, including clearing an absent child, before
hook dispatch. Check the actual input change at the shared cell writer as
well. Format changes preserve the input. Hook writes enter through ordinary
edit validation. A conflicting handler fails its parent transaction with
the normal hook error. Recheck catalog, formulas, children and merges after
hooks and before the revision advances. Failed operations retain a durable
rollback receipt and leave history unchanged.

A cut can enclose one or more complete arrays and may overlap its source.
Reject a partial cut or a destination touching a stationary reservation.
Move the catalog with the cells and let the shared reference transformer
maintain dependents. Replay catalog and cell changes together for Undo and
Redo. A list sort only reorders displayed row IDs. It reads projected
values and never moves the inputs. Axis edits translate the bounds, remove
fully deleted arrays, or reject a split or overflow, even at an unstored
edge cell. Both structural paths share those rules. Sheet copies get their
own reservations. As with other structural edits, success resets history.
