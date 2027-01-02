# Charts: desktop authoring and export

Status: **Draft 0.2** (November 15, 2026), approved by the owner on November
15, 2026. **Export is built** on branch `claude/charts-export` (not merged; see
[the status document](implementation-status.md#charts-export--november-15-2026)
and the [export plan](charts-export-plan.md)); the as-built rules are in
sections 6 and 7 and the [compatibility contract](compatibility-v0.md#charts).
**Authoring (sections 4 and 5) is built** on branch `claude/charts-authoring`
(November 15-16, 2026; not merged), from the [authoring plan](charts-authoring-plan.md)
and the signed-off [wireframes](charts-authoring-wireframes.md); see
[the status document](implementation-status.md#charts-desktop-authoring--november-16-2026).
The "As built" paragraphs at the end of sections 4 and 5 list where the build
departs from or adds to the text.
Marks: **Owner** is a decision the owner made; **Call** is the author's
proposal, open to correction; **Builder** is left to the implementation plans.

Read with the [charts design](charts-design.md) (Draft 0.6), the
[import and view-only design](charts-import-view-design.md), the
[compatibility contract](compatibility-v0.md#charts) and the
[native format](native-format-v1.md#charts-format-v8).

## 1. Intent

A person can make a chart in the application, change it afterwards, and get it
out to Excel and LibreOffice. Today none of the three is possible from the
desktop:

1. The desktop draws native charts but they ignore the mouse and keyboard.
   Creating or changing one takes a script, the CLI or REST.
2. XLSX and ODS export leave every chart out and say so. A chart imported from
   a file is lost on the way back out.

The engine side of authoring exists: `chart_create`, `chart_update`,
`chart_delete` and the suggest route are built, undoable and tested (charts
design, section 8). This block is the desktop half of charts stage 3 and the
export half of stage 4.

## 2. Goals, non-goals and anti-goals

**Goals**

- Select data, choose Insert → Chart, and a suggested chart appears on the
  sheet, selected, with a docked side panel open. **Owner**
- Everything about a chart that specification version 1 holds can be changed in
  that side panel. **Owner** (the side panel); **Call** (its contents, section 5)
- A chart can be selected, moved, resized, reordered and deleted on the sheet,
  with the mouse and with the keyboard.
- Every authoring action is one undoable managed operation, the same one a
  script would send.
- XLSX and ODS exports write every chart whose data comes from cell ranges as a
  live chart that follows its cells in the other application.
- A chart fed by a table column or a saved query is left out of the export and
  named in the report. **Owner**
- Import of an exported file gives back the same charts (section 7).

**Non-goals**

- Workbook-Python chart operations (charts design, section 10). **Call**: the
  owner asked for creating, editing and exporting; these stay open in stage 3.
- A type-picker dialog with a live preview, and the service route that would
  render an unsaved specification. **Owner** chose insert-at-once instead.
- Copy as image; a Charts entry in a workbook object browser (the desktop has
  no object browser). **Call**
- Cut, copy and paste of charts; multi-chart selection.
- New chart types or options. Specification version 1 is unchanged. Colours,
  data labels, gap width and the rest of the styling that import drops are not
  added, so they are not exported either.
- Chart sheets, combination charts, secondary axes.
- Exporting table- or query-sourced charts with frozen values. **Owner**
- CSV and other tabular formats, which hold no charts.
- Windows and Linux verification.

**Anti-goals**

- An export that fails, or loses cells, because of a chart.
- An exported chart that points at different cells than the native chart did.
- A chart left out of an export, or changed by it, without a report line.
- A desktop edit that bypasses the managed operations, or that is applied to
  the picture without being stored.
- An authoring action that cannot be done from the keyboard.

## 3. Approaches

**Authoring**

| Approach | Trade-off | |
| --- | --- | --- |
| Extend the existing overlays in `desktop/chartlayer.cpp`; add a right-hand dock to the main window | Keeps the placement, frozen-pane and render-job code that was reviewed and merged in PR 140. The overlays change from mouse-transparent to interactive | **Chosen (Owner)** |
| Replace the overlays with a drawing scene over the grid | Suits future shapes and images. Rewrites merged placement code for objects that do not exist | Not taken |
| Edit in a modal dialog | Ruled out by the owner's choice of a side panel | Not taken |

**Insert flow.** Two were shown as mockups. **Owner** chose insert-at-once
(Excel's behaviour) over a dialog with a live preview. Insert-at-once needs no
new service route.

**Export**

| Approach | Trade-off | |
| --- | --- | --- |
| Mirror the import: one shared step turns a native chart into an export draft and decides what is left out; one writer per format | The leave-out rules and report entries exist once. All export routes call the same step | **Chosen (Owner)** |
| Write each format straight from the native chart | Fewer files; the rules exist twice and can drift | Not taken |
| Write through a spreadsheet library | The service writes XLSX and ODS itself with the standard library | Not taken |

**Table- and query-sourced charts.** **Owner** chose leave out and report over
writing frozen values. Frozen values would look right in Excel but stop
following data, and the importer refuses literal chart data, so they would not
come back.

**Order.** **Owner**: one design, two implementation plans, two pull requests.
Export first (service only, smaller, gives a round trip to test against), then
authoring, whose acceptance run ends by exporting a chart made in the
application.

## 4. Authoring: on the sheet

**Insert.** A new Insert menu holds Chart. **Call**: a new menu, between Edit
and Format, because the owner asked for Excel's shape and no existing menu
fits. With one rectangular selection on a sheet:

1. The desktop asks the suggest route for a specification of the selection.
2. It sends `chart_create` with that specification. **Call**: the anchor is the
   selection's top row, one column right of the selection (or the selection's
   own top-left when no column is to the right); size and name are the engine
   defaults.
3. The new chart is selected and the side panel opens on it.

One Undo removes the chart. When suggest or create refuses (no numeric data, a
selection over 10,000 cells, the chart limit, a read-only workbook), the
service's message is shown and nothing is inserted; the desktop does not insert
an empty chart. **Call**. Insert → Chart is disabled with no workbook open, in
a read-only workbook and in a projected list view (charts are hidden there).
The grid's selection is always one rectangle.

**Select.** A click on a chart selects it and shows a frame with handles. A
click on the grid or Escape deselects. A chart takes mouse clicks over its
area, as in Excel; the wheel still scrolls the grid. One chart is selected at a
time.

**Move and resize.** Dragging the chart moves it; dragging a handle resizes it
within the engine's bounds (64x48 to 4096x4096). The overlay follows the
pointer during the drag and one `chart_update` is sent on release, with the
anchor cell under the chart's top-left corner and the offset inside that cell.
Escape during a drag cancels it. A refused update puts the chart back and shows
the reason.

**Delete and order.** Delete or Backspace removes the selected chart. A context
menu on a chart offers Edit Chart (opens the panel), Bring to Front, Send to
Back and Delete.

**Keyboard.** **Call**: commands Select Next Chart and Select Previous Chart
(in the Insert or Edit menu, shortcuts **Builder**) move focus to a chart on
the sheet. On a selected chart the arrow keys move it, Shift with arrows
resizes it, Delete removes it, Enter moves focus to the panel and Escape
returns to the grid. Each overlay has an accessible name ("Chart: Sales") and a
description built from the type, title and series count.

**States.** A chart with a broken source, over a size limit, with an
unsupported specification version, still drawing or stale shows what the
view-only layer shows today, and can still be selected, moved, deleted and
opened in the panel. The panel repeats the reason at its top.

**After any change** the desktop reads the chart catalog again and draws from
it, as the view-only layer does after any workbook change. Undo and Redo use
the existing Edit commands and the operations' own labels; when the selected
chart no longer exists, the selection clears.

**As built (November 16, 2026).** The plan's nine decisions for section 8 are
built as written, with the additions below (the panel's share is in section 5).

- Decision 1, whole `spec`: every panel change sends a whole `spec` in input
  form built from the catalog's chart, with sources by id; `spec_patch` is
  never sent.
- Decision 2, broken sources: see section 5.
- Decision 3, shortcuts: Insert → Chart `Alt+F1`, Select Next Chart
  `Ctrl+Alt+C`, Select Previous Chart `Ctrl+Alt+Shift+C` (`Ctrl+J` and
  `Ctrl+Shift+J` outside macOS since #237); on a selected chart
  the arrows move by 8 px, `Alt`+arrows by 1 px, `Shift`+arrows resize the
  right and bottom edges by 8 px, `Shift+Alt`+arrows by 1 px; `Delete` or
  `Backspace` deletes; `Enter` or `Return` opens the panel and focuses Name;
  `Escape` deselects and returns focus to the grid. The Menu key and
  `Shift+F10` open the context menu on a selected chart, also while the chart
  cannot be changed (busy or read-only), so Edit Chart stays reachable. The
  Insert menu sits between Edit and Format and holds Chart, a separator, Select
  Next Chart and Select Previous Chart. Select Next and Previous are suspended
  during the picks, with the other editing commands.
- Decision 4, handles: eight 8 px handles and a 2 px frame in the palette's
  highlight colour, inside the overlay's rectangle.
- Decision 5, drags across panes: a drag does not scroll the grid; on release
  the anchor is the cell under the top-left corner in whichever pane shows it,
  and a release over no cell sends nothing and puts the chart back. Two
  exceptions: the right, bottom and bottom-right resize handles keep the
  chart's stored anchor and offset and send only the new size (so resizing a
  chart whose corner is scrolled out of view does not re-anchor it), and a
  keyboard move of a chart whose top-left corner is scrolled out of its pane
  is worked out from that pane's cells, so the chart moves from its true
  position instead of being refused.
- Decision 6, no debounce: see section 5. While an operation is in flight the
  overlays take no drag and no editing key.
- Decision 7, stale state: nothing new in `submit`; see section 5 for the
  panel.
- Decision 8: the tests are in `tests/test_chart_authoring.cpp`, CTest name
  `chart_authoring`.
- Decision 9, picking: see section 5.
- Overlays take focus by click (`Qt::ClickFocus`), not by Tab; they are not Tab
  stops over the grid. Select Next and Previous Chart focus the chart they
  select, scrolling the grid first when it is out of view; a chart whose
  anchor is past the last shown row or column cannot be shown and is passed
  over, and when none can be shown nothing is selected and the status reads
  "The chart is not shown • Show its hidden rows or columns" (final fix wave).
- A chart holds the keyboard only while it is shown (final fix wave): a
  focused chart scrolled or moved out of view is deselected and the grid takes
  the focus, and a focused chart deleted by a relist or a sheet or workbook
  change gives the focus to the grid, never to the address box. A keyboard
  move that would leave nothing of the chart in view is refused with "The
  chart cannot move further". After Delete or Backspace deletes a chart, the
  held key's auto-repeats are swallowed until it is released, so they never
  reach the grid's Clear Contents.
- Existing desktop tests that asserted the view-only contract (overlays
  transparent to the mouse, taking no focus, found by a bare accessible name)
  were updated to the new contract (`Qt::ClickFocus`, mouse events, "Chart:
  <name>"): the plan said only one existing test would change, which was wrong,
  since this design reverses the view-only contract (build ruling 3).
- During the formula reference pick, the format painter and a Python pick,
  clicks pass through charts to the cells under them, overlays take no focus
  and no keys, and the grid takes the keyboard. A chart keeps its selection on
  a grid or header press only during a chart range pick (section 5); in every
  other mode a press on a grid pane or a header deselects and returns focus to
  the grid.
- A right-click, a press of any button, a lost focus, the window being
  deactivated or a pointer move without the left button during a drag cancels
  the drag and puts the chart back; so do Escape, the window becoming busy and
  a change of selection.
- A move or resize the service refuses (or that is not sent) puts the chart
  back where it is stored, and the service's message is shown in Issues.
  Keyboard steps past the limits show "The chart cannot move further" or "The
  chart cannot resize further" in the status bar.
- Insert: when the column right of the selection does not exist or is hidden,
  the anchor is the selection's top-left cell. After the insert the status
  reads "Chart inserted • Undo removes it", the panel opens and the new chart
  takes focus. A suggestion that arrives when the create can no longer be sent
  (the window became busy, read-only, projected or switched to the workbench)
  shows "The chart was not inserted • Insert again" in Issues; an answer for
  another workbook, sheet or state is dropped silently. Insert → Chart is also
  disabled while a suggestion is awaited.
- Binding a projected list view clears the selection.

## 5. Authoring: the side panel

A dock on the right of the main window, in the manner of the Issues dock at the
bottom. **Call**: it opens when a chart is inserted, on Edit Chart and on a
double-click; a plain click selects without opening it. It has a View menu
toggle, stays open while the selection changes, and reads "No chart selected"
with nothing selected.

| Group | Fields |
| --- | --- |
| Chart | Name; Bring to Front, Send to Back |
| Type | Column, bar, line, area, pie, scatter; grouping (clustered, stacked) where the type takes one |
| Title | Title text |
| Data | Categories source; per series: name (text or a cell), values source, and x source for scatter; add, remove and reorder series |
| Axes | Category axis title; value axis title, minimum and maximum (empty means automatic) |
| Legend | Right, bottom or none |

**Sources.** Each source field has a kind: Range, Table column or Query column.
**Call**: all three are offered because the engine holds all three and tables
and saved queries are what set the product apart. A range is typed as a
reference or picked on the grid. **Call**: picking is a new mode, because the
existing in-grid picker works only inside a formula draft and the reference
picker dialog excludes the current sheet. A pick button on the field starts it;
while it is active, selecting cells on any sheet fills the field and the chart
stays selected (the one exception to "a click on the grid deselects"); Enter
applies the pick and Escape cancels it. A table
column and a query column are chosen from lists of the workbook's tables and
saved queries. A series name takes text or a single cell only, as the engine
requires.

**Applying.** Every change is applied at once as one `chart_update`: choices on
change, text on Enter or when the field loses focus. There is no Apply button.
A change the engine refuses (a pie with two series, a source over a limit, an
unknown reference) leaves the chart as it was, puts the field back and shows
the service's message beside it. **Call**: the panel never drops data to make
a change fit; changing a two-series chart to a pie is refused with the reason,
not silently cut to one series.

**Call**: a change of type is one update that also carries the companion
changes the engine's rules require, none of which loses a source:

- Grouping becomes `clustered` when the new type takes a grouping and the old
  one had none, and none when the new type takes none.
- To scatter, the chart's categories source becomes the x source of every
  series; from scatter, the first series' x source becomes the categories. A
  chart with no categories cannot become a scatter until an x source is given,
  and the refusal says so.

Add Series adds a row to the panel only; the series is created in the chart
when its values source (and x source, for scatter) is filled in, because the
engine has no series without values.

The engine refuses `spec_patch` while a source is broken. **Builder**: send a
whole `spec` in that case, or always.

**Service changes.** None are expected. If one is needed (for example the
lists the source fields show), it goes through REST with an OpenAPI entry and
is reachable from the CLI and SDK, not a desktop-only path.

**Wireframes.** The project requires wireframes before desktop work. The
mockup the owner chose from (option A, kept outside version control under
`.superpowers/brainstorm/`) is the starting point; the authoring plan's first
task records the wireframes for sections 4 and 5 (every state included) in
`docs/design/` for the owner's sign-off before any desktop code.

**As built (November 16, 2026).** The [wireframes](charts-authoring-wireframes.md)
were signed off by the owner on November 15, 2026, before any desktop code. The
panel is a dock titled "Chart" on the right, hidden at start, with its toggle in
the View menu after the Issues toggle; it sits in a scroll area that is kept at
least as wide as the panel, so it never scrolls sideways. A double-click and
Edit Chart also focus Name. Departures and builder decisions:

- Decision 1, whole `spec`, always: built (section 4).
- Decision 2, broken sources: while a source is broken, the reason is at the
  top and only the Chart group and the Data group are enabled; source edits,
  Remove and Move are held in the panel, marked "Not applied yet", and one
  `chart_update` carries them once nothing is broken. A broken source shows a
  blank field with "This source no longer exists": the engine clears the old
  reference (and the name of a dropped table or query), so the old text the
  wireframe sketch shows cannot be shown. Name, placement and order are never
  blocked.
- Decision 6, no debounce: a choice applies on change, text on Enter or focus
  out and only when the person typed it and it differs from the stored value
  (passing focus through a field never sends what it shows). The panel is
  locked while an operation is in flight, and also whenever the chart layer
  has not listed the workbook, sheet and state the window is bound to,
  whatever caused the bind (this window's commit, another client's change
  found by the window, Refresh, an operation job, a stale read), so it never
  builds a whole `spec` from a catalog older than the workbook (final fix wave;
  before it, only this window's own commits locked it, and another client's
  change could be reverted by held text). Text typed into a field when the
  lock came is held (one field, the one that had focus) and applied only after
  that listing, if the same chart is shown with the specification the text was
  typed against (for Name, also the same name) and the text still differs;
  otherwise the field shows the chart as now stored. Focus returns to that field after
  the change only if the person pressed no key and no mouse button anywhere
  else in the application meanwhile.
- Decision 7, stale state: after a failed chart read, or a client
  reconfigure, the panel shows "No chart selected" (and stays locked) until a
  fresh listing; selecting the chart again before that does not show it. After
  a stale read or render the panel keeps its chart, locked, until the refresh
  that follows is listed (final fix wave).
- Decision 9, picking: a pick that ends (Enter or Escape) on another sheet
  first returns to the chart's sheet and finishes only once that sheet's charts
  are listed, so the panel's held edits are not lost to a stale read. While a
  pick is on, the panel keeps its chart by id across sheet changes and the
  chart is selected again when its sheet is shown. Any text field outside the
  panel taking focus (the formula bar, the address box, a cell editor, and
  also the Find dialog's and the Python editor's fields) cancels the pick and
  puts the field back; so do the window becoming busy, another workbook, a
  list view, the workbench, hiding the dock and a failed or stale read. Those
  cancellations do not return to the chart's sheet. Starting a pick does not
  fill the field from the existing selection; the first selection change
  does. A selection that cannot be applied shows its reason in the status bar
  and is not filled. Another field's Pick ends the current pick and starts one
  for that field.
- Minimum and Maximum accept a number in the C locale or the system locale and
  reject group separators: "1,500" is refused under English and C (it reads as
  1.5 under German). A whole number typed is sent as a JSON integer and shown
  exactly; other bounds pass through a double, so a stored integer beyond
  2^53 typed as a decimal, or carried as a float, loses precision (known
  limitation).
- Text limits: only the chart title keeps the service's 255-character limit
  in the field (and Name its 64); axis titles and a series name's text are not
  capped, as the service caps neither (final fix wave; the panel used to cut
  stored longer text to 255 and send it on a focus pass).
- Keyboard: every button and list of the panel is a Tab stop
  (`Qt::StrongFocus`) whatever the macOS keyboard-navigation setting, in the
  wireframes' focus order; the six type buttons are not in a `QButtonGroup`
  (Tab would pass over an exclusive group's unpressed buttons). The lists take
  no wheel unless their popup is open: the wheel scrolls the panel (final fix
  wave). Not verified on Mac hardware.
- The panel's lists are refilled after a refresh only when the sheets, tables
  or queries offered changed (one `setCatalog` pass at most for an ordinary
  edit's refresh, none when nothing changed).
- Saved-query column names are read on demand: the panel asks for a query's
  columns (one `/queries/read`) when that query is chosen or its column list is
  opened, not on every refresh; a failed read is reported in Issues ("The
  columns of a saved query could not be read: <error>") and asked again on the
  next choice. Only `/tables` is read per refresh. No service change was made.
- A refusal from the service puts back only the refused Data change: earlier
  held repairs and added series rows stay, and the message appears beside the
  refused field. A rename, move or order change of the chart keeps the held
  edits and added rows.
- Three panel texts were added during the build, listed in the wireframes'
  text table and not part of the original sign-off: "Enter a number or leave
  empty for automatic" (Minimum or Maximum), "Enter a cell range such as
  A2:A13" (a Range or Cell field) and "A series name takes one cell" (a series
  Name set to Cell). The table also records "Not applied yet" beneath the
  Values and X of a series added with Add Series.
- Service changes: none.

## 6. Export

**What is written.** A native chart is exported when every source it has is a
range source that the file format can express as one reference on an exported
sheet. It is written as a DrawingML chart in XLSX and a chart object in ODS,
anchored at its cell with its offset and size, in z order, with:

| Native | In the file |
| --- | --- |
| `column`, `bar`, `line`, `area`, `pie`, `scatter` | The matching chart type |
| `clustered`, `stacked` | The matching grouping |
| Title, axis titles | Literal text |
| Value axis `min`, `max` | Fixed minimum and maximum |
| Legend `right`, `bottom`, `none` | Legend position, or no legend |
| Series name by cell or by text | XLSX: a cell reference or literal text. ODS: a cell reference only (see the change below) |
| Values, categories, scatter x | Cell references by sheet name |
| Name, anchor, offset, size, z | Frame name, anchor, extent and drawing order |

This is the inverse of the "what an imported chart keeps" table in the
compatibility contract. Nothing native is approximated, because specification
version 1 holds nothing the two formats cannot express.

**Change made during the build (November 15, 2026).** ODS cannot carry a series
name given as text: it would need an embedded copy of the data in the chart
object, which the export does not write. The chart is still written, the export
reports `chart.converted` with detail `series_name` for it, and on import the
series is named "Series N". A series named by a cell reference round-trips in
both formats; XLSX keeps both kinds. The "Done when" tests use cell-reference
names for ODS and pin this difference in a test of its own.

**What is left out.** The whole chart is left out, never part of it, and the
report names it with one of these reasons. **Call** for the list beyond the
owner's table and query ruling:

| Reason | Meaning |
| --- | --- |
| `table_source` | A source is a table column |
| `query_source` | A source is a saved-query column |
| `view_source` | A source is a column of a saved view ([live views](live-views-design.md), stage 3) |
| `broken_source` | A source is broken |
| `source` | A range source the format cannot express as one reference, or one on a sheet that is not in the export; in a selection export, an anchor or a source outside the selection |
| `unsupported` | A stored specification this service cannot read: an unsupported specification version or an invalid specification inside a valid stored record; the export does not fail. A stored chart record that is itself malformed (not JSON, not an object, or a bad envelope) is refused when the workbook is opened or refreshed, before any export runs, as it was before chart export |
| `unwritable` | Writing the chart failed for an unexpected reason; the export continues |
| `size_limit` | (Inline exports) The chart was built, but the file or its response had no room for it within the size limits; the cells and the charts before it are exported |

The existing line "Charts are native-only and omitted from this export" goes
away; each export report instead says how many charts were written and lists
each chart left out with its sheet and reason. **Builder**: the entry names and
the report form, matching the import's `chart.*` vocabulary and each export
route's existing report shape.

**Changes made after the whole-branch review (November 15, 2026).** Collecting
the charts reads the table, query and sheet catalogs at most once per export (it
had looked the catalog up once per source, so 64 table-sourced charts could time
out an export that writes none of them), and a selection export collects only
its sheet's charts. A stored payload that is JSON but not an object is reported
`unsupported` instead of failing the export; that path is reached only when
charts are collected from a database the engine has not validated, because
through the service such a record is refused when the workbook is opened or
refreshed. ODS chart objects say their data
comes from the sheet (`xlink:href=".."` on `chart:chart`, the source ranges in
the plot area's `table:cell-range-address`), and each ODS frame carries
`draw:z-index`, which the importer orders a sheet's charts by, because frames
sit in their anchor cells and document order is anchor order. XLSX references
always quote the sheet name, and XLSX charts have square corners. If packaging
the built charts fails, the export continues without charts and reports each one
`unwritable` (one helper, `export_charts.package`, on every route). An ODS
scatter chart is not given LibreOffice's points-only marker settings: the
importer would report them as a dropped `markers` style. The details are in the
[compatibility contract](compatibility-v0.md#chart-export).

**Changes made in pull request review (November 15, 2026).** The owner decided
the size-limit question: an inline export whose cells fit never fails because of
its charts; the leading charts that fit are written and each other one is
reported `size_limit` (`export_charts.fit`, both formats). A bounded package may
hold 384 parts, so a bounded export with charts on many sheets reads back
through the bounded import. An ODS title of several lines is one paragraph with
`text:line-break`, which the importer reads back. The CLI names every chart
left out.

**Routes.** The whole-workbook exports, inline and streamed, write charts.
**Call**: a selection export writes a chart only when its anchor and every
source lie inside the selection; any other chart on the sheet is reported as
left out (`source`). A selection export keeps cells at their original
coordinates on a sheet named `Sheet1`, so the chart keeps its anchor and its
references name `Sheet1`. List and relational exports and CSV
never carry charts, as today.

**Cached values.** **Call**: charts follow the rule the exports already have
for formulas ("Formula caches are omitted; target recalculation is
requested"). The export runs no calculation and no chart resolve job for
charts. Where the export writes a cell's value, the builder may write it as the
chart's cached value too; where it writes only a formula, the chart has no
cache and shows its data once the other application recalculates on open.
That meets the acceptance in section 7.

**Bounds.** Writing charts is bounded by the limits the engine already
enforces (64 charts, 64 series). Chart writing checks cancellation and the
export deadline like the rest of the export. A chart that cannot be written
for an unexpected reason is reported and the export continues.

**Import report clean-up.** The status document records an inconsistency
awaiting an owner decision: an import whose charts all import still lists
`workbook.feature` `charts` and `sheet.feature` `drawings` as omitted.
**Call**: settle it in the export plan, because it makes a clean round trip
report noise. `charts` is no longer reported as an omitted workbook feature
(`chart.converted` and `chart.skipped` already account for every chart), and
`drawings` is reported only for a sheet whose drawing holds something other
than charts.

**Change made during the build (November 15, 2026).** Two cases the paragraph
above left out are part of the rule as built: `sheet.feature` `drawings` is also
reported for a sheet whose drawing was not read (so nothing was imported from
it), and the ODS `embedded_objects` count does not include an object that was
read as a chart. `chart_sheets` is unchanged.

## 7. Done when

**Export**

- For each of the six types, clustered and stacked where they apply, a native
  workbook exported to XLSX and to ODS and imported again holds charts equal to
  the originals in type, grouping, titles, axes, legend, sources, series names,
  name, anchor, offset, size and order. Any difference the formats force is
  listed in the compatibility contract, not hidden.
- **Call**: three differences come from the importer's own rules and are
  documented, not fixed, in this block: text over 255 characters is cut on
  import, duplicate chart names on a sheet are made unique, and an empty
  series name comes back as "Series N". The round-trip tests use charts inside
  those rules, and one test pins each difference. No engine limit is added.
- The repository's look-alike fixtures (`tests/fixtures/charts-two-sheets.xlsx`)
  imported and exported keep both charts. The owner's own sample
  `Column Chart_Complete.xlsx` is not committed; it is run by hand when it is
  on the reference Mac, and recorded as such.
- A workbook with a table-sourced chart, a query-sourced chart and a
  broken-source chart exports its cells and its range charts, and reports the
  three by name and reason.
- The exported files are opened in Excel and in LibreOffice and each chart
  shows its data. Where an application is not available on the reference Mac,
  the status document says "not verified" for it; openpyxl and odfpy reading
  the files is the automated check.
- The compatibility contract, the charts design, the status document and
  OpenAPI are updated; the stale "not merged" statements about the chart
  branches are corrected.

**Authoring** (status as of November 16, 2026, in brackets)

- The wireframes are signed off before desktop code. [Met: signed off
  November 15, 2026.]
- In the installed application, with the keyboard alone and with the mouse:
  insert a chart from a selection, change its type, title, a series source (a
  range, a table column and a query column), axis and legend, move it, resize
  it, reorder it, delete it, and undo and redo each step. [Not verified: the
  run by hand in the installed application was not made; the steps are
  covered only by the `chart_authoring` tests on the offscreen platform.]
- Every refusal named in sections 4 and 5 shows the service's reason and
  changes nothing. [Met in the `chart_authoring` tests.]
- A chart made in the application is exported and shows its data in the other
  application (same availability rule as above). [Not verified: the
  operations the desktop sends were exported and read back with the import
  previews, but neither Excel nor LibreOffice is installed on the reference
  Mac, so the chart was not seen showing its data in the other application.]
- Desktop tests cover selection, drag, resize, keyboard, the panel's fields
  and refusals; VoiceOver and physical-input acceptance are recorded as open if
  not run. [Met: the tests exist; VoiceOver and physical input are recorded
  as not verified.]

## 8. Left to the builder

- File layout on the service side (`export_charts.py` beside
  `import_charts.py` is the expected shape) and how the streamed writers take
  chart parts.
- XLSX anchor form, units and rounding; ODS frame and chart sub-document
  layout; sheet-name quoting in references.
- Shortcuts, handle count and look, drag behaviour across frozen panes, how
  the panel debounces edits and handles a stale workbook state.
- Whether the panel sends `spec_patch` or a whole `spec`.
- Test fixtures and the round-trip harness.
