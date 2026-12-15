# Editing and list usability: next ten increments

Authorized November 7, 2026 after PR #44. Execute sequentially: implement, verify
locally, commit/push, publish/review/fix/merge one PR before starting the next.
Hosted build credits are exhausted. Existing managed/direct, atomicity, storage
and release contracts remain in force.

1. Formula-aware same-sheet Cut/Paste.
2. Selection across frozen panes.
3. Freeze first column.
4. Freeze multiple rows/columns at the selected cell.
5. Data-aware Ctrl+Arrow/Ctrl+Shift+Arrow navigation.
6. Expanded multi-key sort/filter editor.
7. Copy filtered results in display order.
8. Export filtered results from a consistent snapshot.
9. Saved named sort/filter views after reopen.
10. Bounded, state-checked Find navigation beyond 500 matches.

## Formula-aware Cut

Same-sheet Cut moves exact source/kind/style records, including empty Text/NULL
and absent cells, with destination overwrite and overlap handled from a source
snapshot. All workbook scalar references into the original cut rectangle follow
the move, including absolute markers, names/UUID-qualified references and targets
that were absent. Moved formulas retain references to cells outside that rectangle;
Copy/Fill relative translation is separate. Fully contained referenced ranges move
as a whole; disjoint ranges remain unchanged. Partially intersecting ranges and mixed-sheet
ranges involving the cut sheet or unsupported syntax reject the entire move before writing. References to
overwritten destination cells still refer to those destination coordinates.

Source/destination footprints remain within grid bounds; zero-distance moves are
no-ops. Cut state must match the reviewed state. Cut stays within one sheet and
full paste only. The source snapshot is capped at 4 MiB; reference scans at 10,000
formulas/8 MiB; the existing five-second operation, 10,000 changed-coordinate and
8-MiB before/after budgets include moved/dependent/hook-generated changes. Hooks
see final coalesced inputs and may reject all changes; Undo/Redo includes moved
cells, rewritten references and generated changes. No structure-event bypass or
schema change is introduced. This is a declared scalar compatibility stage, not
complete Excel move semantics.

### Defined names during Cut

Use the original target, independent of the name's visibility or scope.
A whole named rectangle follows the source, including empty cells. Reject
a partial intersection. Preserve the name ID, scope, comment and visibility.
Broken and disjoint targets stay put. Names pointing to the destination
continue to point there.

For expression names, match the evaluator's choice of sheet. An explicit
qualifier fixes the sheet, otherwise use local scope, then the base sheet.
Without any of these the caller chooses the sheet, so leave unqualified
references alone. With a fixed sheet and no base coordinates, even plain A1
has a fixed target. With a base row or column, preserve the base and treat
relative and mixed references as caller-dependent templates. Move only
fully absolute references in those templates. Both endpoints of a range
must be fixed. Reject partial moves of fixed ranges and unsafe rewrites.
Addresses constructed from text stay literal.

Include changed definitions in the same history and transaction as the
cells. A cell-change binding on a name sees changes in the union of its
old and new rectangles, once per coordinate per round, including Undo
and Redo. Later edits use only the resulting rectangle. Literal range
scopes stay at their addresses. Automatic maintenance creates neither a
name-save event nor a cell event for an unchanged input.

## Cross-pane selection

Frozen panes and the body mirror one source-coordinate current cell and one
canonical rectangle. Plain/Shift arrows, Shift-click and left-button drag across
the visible top/body boundary use the same anchor; address ranges may include
the frozen row. Drag updates occur over visible cells (edge auto-scroll is not
introduced). Proxy selections show the rectangle's intersection without their
own cell caches. Body scrolling is retained when selecting the frozen header.
Hidden sections retain existing visibility/range-operation guards; list views
suspend freezing. Draft cancellation preserves the earlier rectangle and input.
Navigation produces no managed edits; range commands still use ordinary guards,
one atomic engine operation and Undo. Existing cell editors, headers, read-only
behavior, native geometry, resize synchronization and local preferences remain.

## Freeze first column

View → Freeze first column is independent of Freeze top row. Their intersection
has an editable corner pane. All panes forward source values, flags and edits
through the same REST-backed SheetModel cache and canonical selection. Scrolling,
source row/column dimensions, headers and keyboard focus are synchronized without
covering body cells. Sizing dialogs/fit/reset and header dragging update hidden
source sections and their visible panes, including saved custom dimensions.

The preference is local per workbook path/sheet, including read-only opens.
Projected lists suspend both edges; hiding column A suspends its edge until shown,
as hiding row 1 suspends the top edge. Draft capture/resolution and Save cover every pane. Automatic wrapping includes
frozen cells within the existing 64-row × 16-column loaded-preview measurement
budget, with one shared row height. Plain/Shift arrows and Enter cross panes;
The keyboard-navigation increment below completes Tab traversal across source columns.
There are no data/history/hook changes from freezing or navigation. The following increment extends
these panes to multiple rows/columns. Native automation and visual QA
cover layout, distant scrolling, selection, corner editing, persistence and guards;
physical input/screen-reader/cross-platform release acceptance remains open.

## Freeze selected panes

View → Freeze panes above and left of active cell freezes the source prefixes
before the active row/column (C3 freezes rows 1–2 and columns A–B). Prefixes are
limited to 16 rows and 8 columns and must leave at least a small scrolling body;
excessive counts, hidden prefix sections or insufficient room reject without
changing preferences. Unfreeze panes removes both edges while retaining custom
sizes and stored inputs. Top-row/first-column commands remain one-edge shortcuts.

Top, left and corner models resize their bounded source prefixes and retain the
canonical source selection, actual section sizes and one shared cache. Saved
counts use local preferences; old Boolean preferences migrate to one-row/column
settings, and malformed counts fall back safely. Projected/hidden prefixes suspend
edges. Saved multi-section prefixes that do not fit are suspended with an explicit
message; enlarge and reapply, or unfreeze. Draft resolution and workbook/sheet/state,
visibility, size and geometry checks protect the reviewed freeze request. Freezing
and navigation do not emit managed edits, hooks or history entries. The wrapping
measurement cap includes prefix cells and scrolling cells together.

## Data-aware navigation

Grid Ctrl+Arrow jumps within stored inputs: when the current and adjacent cells
are populated, jump to the end of that contiguous run; otherwise seek the next
populated cell or the grid edge. Formulas (including error/empty-result formulas),
Booleans and explicit empty Text are populated. Absent, native NULL and styled
empty auto cells are empty. Derived results are not evaluated. This is a source
input boundary, not a guessed record/list boundary.

`POST /v1/workbooks/{workbook}/navigate` and SDK `book.navigate(row,col,direction)`
use one read snapshot and a reviewed state precondition, with up to 10,000 candidate
stored cells plus the start cell, 4 MiB inputs and two seconds. Limits, invalid
inputs and stale states return structured errors without a partial target. No
hooks, receipts, recalculation cache/history writes or revision changes occur.
Vertical scans can hit the time budget on wide, unindexed workbooks; no unlimited
scan/index guarantee is introduced.

Ctrl+Shift+Arrow extends from the active cell at the beginning of a jump sequence;
repeated jump extensions retain that anchor. Other selection/navigation resets
the sequence. Large rectangles remain cheap selections; existing mutation/copy/
summary size and visibility guards still apply. Projected lists disable these
source commands; a hidden target is reported without moving the selection.

Shortcuts are scoped to the grid/pane itself and leave source-bar and in-cell
text editing keys alone. Drafts are resolved before a read. One navigation read
is outstanding at a time. Selection/state/connection changes and newly opened
editors or edited drafts fence off late replies. Frozen panes use the same source
coordinates and visible focus. Tab/Shift+Tab, including acknowledged editor commits,
traverse source columns across pane boundaries; source-grid edges stop traversal.
Unfrozen editor Tab behavior is retained. These are read/navigation primitives,
not managed edits or historical handler replay.

## Expanded criteria editor

Sort/filter now offers up to eight ordered keys and eight AND filters, matching
the existing REST tier. Add/remove and Move up/down preserve priority and typed
values. Filters explicitly choose Text, finite invariant Number, TRUE/FALSE
Boolean or NULL; empty Text stays distinct from NULL. Contains requires Text.
Invalid values stay in the dialog with an inline error; no request is sent until
valid acceptance. Text values are bounded to 64 KiB UTF-8 and are never silently
truncated. No sort keys retain source order. Header handling stays explicit.

The editor opens the original source scope when a list is already active and
prefills its criteria, including REST defaults. Cancel leaves the existing view
and data intact. A compact accessible banner identifies the active source scope,
header choice, ordered keys and filters; previews are capped in the tooltip,
with full values available in the editor. Pending evaluation does not label new
criteria active before acceptance. Workbook/sheet/state and service fences guard
reviewed requests and late replies. Evaluation failure returns to the source
sheet and reports the error, retaining stored inputs/history; state changes ask
for ordinary refresh. This remains a presentation projection without native
record identity or workflow semantics. Existing engine limits and type comparison
rules apply; no sorting/filtering is limited to the loaded viewport.

## Copy filtered values

Data → Copy list result values copies the whole visible projection. Grid Copy
copies one selected display rectangle inside the source columns. Both retain
explicit headers unless locally hidden, exclude locally hidden source sections,
and preserve displayed sort/filter order. Native clipboard data retains scalar
Text/Number/Boolean/NULL distinctions and supported styles. Formulas explicitly
become calculated values; formula-looking Text and leading-zero identifiers stay
Text. Plain text is quoted TSV using display formatting. Cut/paste into a list
remain unavailable; paste these values into an ordinary source sheet.

REST `POST /list/values` and SDK `list_values` evaluate criteria and read values
inside one read transaction with required expected_state. Optional display-row
slices, source-column slices and up to 1,024 source section exclusions are bounded
by the existing 10,000-cell source scope, two seconds and 4 MiB response/criteria
cache. GUI clipboard data plus TSV is capped at 4 MiB. No hooks, history, receipts
or revision writes occur. Formula errors, limits and empty results leave the GUI
clipboard unchanged. Clipboard generations, workbook/sheet/state/service and
criteria/visibility fences discard superseded replies. This is a values-copy
compatibility tier; source formula inputs remain in the native workbook.

## Export filtered values

File → Export in a list view and Data → Export list result values export the
whole visible result in display order, compressed to A1. CSV, XLSX and ODS reuse
the state-checked list-values snapshot. Explicit headers and local hidden-section
exclusions follow Copy. A review reports dimensions, exclusions and formula
conversion before an atomic destination write. Cancel, empty/error/stale results
and invalid packages retain the destination; native workbook paths and aliases
are rejected before preparation and again before writing.

REST `POST /list/export/{csv,xlsx,ods}` and SDK `export_list` are values only.
XLSX/ODS preserve supported scalar types/styles and percentages as unscaled
numbers; formula-looking Text stays literal in these packages. CSV uses canonical
unrounded scalar text and omits types/styles (blank, NULL and empty Text become
empty fields). Formula inputs, code and native metadata remain in the source.
No formulas are compressed or exported with misleading references. The list
snapshot limits and existing package/response limits apply, including a 4-MiB
JSON response cap. Package preparation uses only the captured values after the
read transaction ends; concurrent edits cannot mix its records. Local fixtures
and independent openpyxl/odfpy readers verify order, identifier Text, Boolean,
percentage values/styles and absence of formulas.

## Saved named list views

Data → Save named list view stores the active source rectangle, explicit header,
ordered sort keys and typed AND filters in local desktop preferences, per native
workbook path/identity and sheet. Apply named list view remains available after
reopen, including read-only opens, and reviews the source coordinates and full
criteria before evaluating current inputs. Cancel retains the current view.
Delete removes only the named definition; the current projection and data remain.
Replacing an existing name is explicit. Source inputs, revision/history/hooks and
native schema are unchanged by saving, applying or deleting definitions.

Names are case-sensitive, 1–64 printable characters. Each sheet retains at most
16 names/128 KiB of serialized criteria, within the existing bounded preferences
entry. Scope/column/grid limits, eight keys/eight scalar filters and 64-KiB filter
Text are validated on save and load. Malformed definitions are reported and
skipped without clamping. Oversize or duplicate saves retain earlier definitions.
Definitions contain no old service handle, state epoch or cached row results;
application uses the current reviewed state and connection. Local dimensions,
hiding and frozen preferences remain independent.

This is local convenience metadata, not a portable native saved-query format or
persistent record identity. Definitions use source addresses and do not transform
when rows/columns are inserted or deleted; review that rectangle when applying.
Moving/renaming the native file or using another computer does not carry these
preferences. Relational saved queries and native portable view metadata remain
later milestone work.

## Paged Find

Find Next/Previous now wrap over every match in the original bounded source or
display rectangle, retaining one page of at most 500 locations. Crossing a page
boundary re-runs the bounded search with offset/limit and requires the initial
input state. State/count/page/order/scope validation prevents mixing results;
source Text previews stay capped at 256 characters. The status shows the global
position and total, rather than asking users to narrow a 500-result truncation.

REST Find accepts offset 0–10,000 and limit 1–500. Later pages require
expected_state; any supplied state must match the read snapshot. SDK `find`
supplies its reviewed state. Each page uses a fresh read transaction, a shared
two-second budget, the existing 10,000-cell scope and 8-MiB matched-data limit.
No server result cache, retained transaction, hooks, history or revision writes
are introduced. Source and formatted-display searches remain case-sensitive
literal substrings. Replace All still evaluates its full scope atomically.

One page request is outstanding at a time; Find navigation is disabled during
that read. New searches, busy operations, model/workbook/sheet resets and service
reconfiguration invalidate pending pages. A moved selection, newly edited source
draft or open cell editor cancels a delayed jump. Save/Discard/Cancel and hidden
match guards remain. Stale/invalid pages clear navigation and ask for refresh and
search again. Cached current-page coordinates remain usable until a managed state
change or explicit external refresh invalidates them; direct SQLite edits are
not polled continuously. Paging is bounded re-evaluation, not an unlimited search
or a persistent cursor over externally changing records.

## Completed PRs

1. [Formula-aware Cut #45](https://github.com/hybridmachine/DataHorizon/pull/45): locally verified, self-reviewed and merged.

2. [Cross-pane selection #46](https://github.com/hybridmachine/DataHorizon/pull/46): locally verified, self-reviewed and merged.

3. [Freeze first column #47](https://github.com/hybridmachine/DataHorizon/pull/47): locally verified, self-reviewed and merged.

4. [Selected frozen panes #48](https://github.com/hybridmachine/DataHorizon/pull/48): locally verified, self-reviewed and merged.

5. [Data-aware navigation #49](https://github.com/hybridmachine/DataHorizon/pull/49): locally verified, self-reviewed and merged.

6. [Expanded criteria editor #50](https://github.com/hybridmachine/DataHorizon/pull/50): locally verified, self-reviewed and merged.

7. [Copy filtered values #51](https://github.com/hybridmachine/DataHorizon/pull/51): locally verified, self-reviewed and merged.

8. [Export filtered values #52](https://github.com/hybridmachine/DataHorizon/pull/52): locally verified, self-reviewed and merged.

9. [Saved named list views #53](https://github.com/hybridmachine/DataHorizon/pull/53): locally verified, self-reviewed and merged.

10. [Paged Find #54](https://github.com/hybridmachine/DataHorizon/pull/54): locally verified, self-reviewed and merged.

Final [batch verification](evidence/editing-batch-verification.txt) and [candidate report](evidence/editing-batch-qualification.json) record the local build/tests/native/install/archive evidence. Platform/manual/runtime/distribution gates remain open.
