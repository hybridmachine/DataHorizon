# Live views over sheet data

Draft 0.2, December 23, 2026. Proposed design; nothing here is implemented.
The owner has decided the points in section 2. Everything else is a proposal
for review.

## 1. Purpose

Let people query ordinary sheet data with SQL, join it, and save the result as
a read-only view. People without SQL skills use a wizard. People with SQL
skills write SQL. Both work on the same query. Any SQLite tool can read the
saved views.

Today the SQL workbench reads only structured tables. Querying a sheet range
means copying it into a table first, and the copy does not follow later edits.
Joins, saved queries, export and charts from saved queries already work on
structured tables.

Not in scope: writing through a view, materialized views, and synchronizing a
sheet range with a structured table.

## 2. Owner decisions

1. Views are real SQLite `CREATE VIEW` objects, visible to every consumer of
   the file.
2. Views read the stored sheet cells directly. There is no synchronized copy.
   A speed penalty is acceptable in exchange for one source of truth.
3. Views are read-only and support joins.
4. When an edit changes the shape of data that a view uses, DataHorizon checks
   the affected views. If a view would break, the user updates it together with
   the data.
5. A wizard and a SQL editor work on the same query.
6. When a column is renamed, DataHorizon fixes the views that use it and tells
   the user. It does not ask first.

Decision 1 replaces the statement in
[native formats](native-format-v1.md) that a saved view is not SQLite `VIEW`
DDL. That document changes when the format is implemented.

## 3. Model

| Term | Meaning |
| --- | --- |
| Source | A sheet range made available to SQL. It has a SQL name and named columns. |
| Source view | The SQLite view DataHorizon generates for a source. It turns cells into rows and columns. |
| View | A named query the user saves. It reads sources, structured tables and other views. |
| Saved query | The existing feature. It keeps typed parameters, which a SQLite view cannot have. |

A source is one of:

- an Excel-style sheet table
- a defined name that refers to one rectangular range
- any other selected range, which first receives a defined name

Structured tables are already SQL tables and need no source.

Sources and views share one SQL namespace with structured tables. SQL names
follow the existing rule: 1–64 ASCII letters, digits or underscores, starting
with a letter. If a table or range name does not fit, the user chooses a SQL
name when creating the source. Column names keep the header text and are quoted
in SQL. Blank and duplicate headers follow the sheet-table rule (`Column3`,
`Amount2`).

## 4. Reading cells as rows

### 4.1 Typed cell value

A cell stores its input as text plus a kind. The kind `auto` means the type is
worked out from the text. Doing that on every read made the first prototype
slow (section 8).

Add a stored generated column to `cells`:

```sql
value GENERATED ALWAYS AS (<typed value of source and kind>) STORED
```

SQLite computes it on every write, including writes from outside tools. It uses
only built-in SQL functions, which keeps the rule in the
[data model](data-model.md) that storage must not depend on Python callbacks.
It cannot disagree with the input it is derived from.

| Cell | Value in SQL |
| --- | --- |
| Number | Integer or real |
| Text | Text, without a leading apostrophe marker |
| Boolean | `1` or `0` |
| Date, time, datetime | ISO text |
| Blank, null, error | `NULL` |
| Formula | `NULL` here; the source view reads the stored result |

The expression must agree with `typed()` in `engine.py`. A test compares the two
over every kind and over the number, sign, exponent and error edge cases.

### 4.2 Source view

For a sheet table `Sales` with columns Item, Qty and Total, the generated view
has this shape:

```sql
CREATE VIEW "Sales" AS
SELECT c.row AS "_row",
       max(CASE WHEN c.col = 1 THEN <value> END) AS "Item",
       max(CASE WHEN c.col = 2 THEN <value> END) AS "Qty",
       max(CASE WHEN c.col = 4 THEN <value> END) AS "Total"
FROM cells c
WHERE c.sheet_id = '<id>' AND c.row BETWEEN 2 AND 500
  AND c.col BETWEEN 1 AND 4
GROUP BY c.row
```

`<value>` is `c.value`, or the stored result from `dh_calc_results` when the
cell holds a formula.

- The header row and totals row are excluded.
- `_row` is the current sheet row. It is not a stable record identity.
- A row with no input in any source column is omitted.
- Rows hidden by a filter are included.
- A merged area supplies its value from its top-left cell only.
- An error becomes `NULL`. The source preview reports how many there are.

The view refers to the sheet by ID, so renaming a sheet does not affect it.

### 4.3 Formula results

DataHorizon calculates formulas; SQLite does not. An outside tool sees the last
result stored in the file.

A prototype showed the risk. After changing a quantity from 10 to 20, the view
returned the new quantity with the old total until DataHorizon recalculated.
A wrong number is worse than a missing one, so:

1. After a managed edit, a source view must not return a result that the edit
   made out of date. It returns `NULL` until the new result is stored.
2. DataHorizon recalculates the formulas used by sources straight after the
   edit, in the background.

The proposed mechanism uses `dh_calc_roots`, which already records pending
invalidation in the same commit as the edit. The source view returns formula
results only when that table is empty. This blanks more cells than necessary
for a short time but needs no extra work in the commit.

A small test supports this. In 20 edits to the input of a two-formula chain,
the file held outdated results straight after the edit, and `dh_calc_roots`
flagged them every time. New results were stored within about 0.1 seconds. The
test did not cover large dependency chains, bulk edits, Undo or a crash. Stage 1
must prove that no committed state exposes an outdated result in those cases.

Some results are never stored, including `NOW()`, `TODAY()`, `RAND()`,
`INDIRECT()`, `OFFSET()` and spilled array cells. Outside tools see `NULL`. The
source preview names the affected columns.

Queries run inside DataHorizon use a private snapshot. The service first
calculates the source formulas and writes their results into that snapshot, so
managed queries can include results that outside tools cannot see. A query that
cannot finish the calculation in time fails; it does not return partial totals.

## 5. Shape changes

### 5.1 Tracking use

Each saved view records the sources and columns it reads. DataHorizon works out
which ranges are in use from those records. It does not store a separate
attribute on the range, because the two could disagree. The user still sees the
result as an attribute: the Name Manager, the table options and the workbook
dock show "Used by 2 views".

Sheet-table columns have names but no stored identity. The source therefore
gives each column its own ID, and view dependencies use those IDs.

`SELECT *` is expanded to named columns when a view is saved. A column added
later does not appear until the user adds it.

### 5.2 What each edit does

| Edit | Result |
| --- | --- |
| Insert or delete rows | Source range adjusts. No prompt. |
| Insert a column | Source range and column positions adjust. No prompt. |
| Move the whole range, rename the sheet | Source adjusts. No prompt. |
| Delete or rename a column no view uses | Source adjusts. No prompt. |
| Rename a column a view uses | Views are fixed automatically. A notice names them. |
| Clear the header of a column a view uses | Prompt |
| Delete a column a view uses | Prompt |
| Delete the range, table, name or sheet of a used source | Prompt |
| Change ordinary cell values | No check |

Typing, pasting, filling, clearing, import and Python can all change a header
cell. The check belongs in the engine commit path, not in the individual
commands. It runs next to the existing structural maintenance for names, sheet
tables and charts.

For a rename, DataHorizon updates the column reference in each view and keeps
the view's own output column name. If `Region` becomes `Area`, a view that
selected `Region` now selects `"Area" AS "Region"`. Charts, other views and
outside tools that read the view keep working.

The service checks each rewritten view before the commit. It must read the same
column IDs and return the same output columns as before. If the check fails, or
the SQL cannot be rewritten safely, the edit uses the prompt instead. Comments
and formatting in hand-written SQL are preserved.

The notice does not block work: "Renamed Region to Area. 2 views updated." It
links to the views. One Undo restores the header and the views. REST, CLI, SDK
and Python callers do not resubmit; the receipt lists the updated views.

### 5.3 Prompt

```text
+----------------------------------------------------------------+
| Deleting "Region" affects 2 views                              |
|                                                                |
|  View               Problem                    Fix             |
|  Sales by region    Groups by Region           [Edit view...]  |
|  Open orders        Shows Region               [Remove column] |
|                                                                |
|  Your change is saved when every view is fixed.                |
|                                                                |
|                          [Cancel]  [Save changes]  (disabled)  |
+----------------------------------------------------------------+
```

- **Edit view** opens the wizard or SQL editor against the new shape.
- **Remove column** is offered when the column is only displayed, not used in a
  join, filter, grouping or calculation.
- **Delete view** is offered when the whole source is going away.
- Views that depend on a changed view are checked too and listed in order.
- Cancel leaves the data and the views unchanged.

The dialog is keyboard accessible and names each problem in text.

### 5.4 One transaction

The edit and the view changes commit together or not at all. The service
validates every affected view against the proposed shape before the commit.
Undo restores the data and the views in one step.

REST, CLI, SDK and Python callers cannot show a dialog. The service rejects the
edit with a structured error that lists the views, the problems and a review
digest. The caller resubmits the edit with a fix for each view. This follows the
existing pattern for merges that would discard data. There is no option that
silently leaves a view broken.

### 5.5 Changes made outside DataHorizon

An outside tool can change cells or views without a check. When DataHorizon
opens or refreshes the file, it validates each source and view. A broken view is
marked "needs attention" with its reason. It does not block the workbook from
opening, and it does not run until it is fixed.

If a view's DDL differs from the stored definition, DataHorizon reports it and
offers to restore the stored definition.

An outside edit to a formula's input leaves the stored result out of date until
DataHorizon next opens or refreshes the file. SQL alone cannot detect this. The
user guide must say so.

## 6. Wizard and SQL editor

One query has one SQL text. That text is what DataHorizon saves and runs. The
wizard is a way to write it.

```text
+--------------------------------------------------------------------+
| New view: Sales by region                       [Wizard | SQL]     |
+----------------------+---------------------------------------------+
| 1 Data               |  Sales  joined to  Customers                |
| 2 Join            *  |  Sales.CustomerId = Customers.Id            |
| 3 Columns            |  Keep: (o) matching rows only               |
| 4 Filter             |        ( ) all rows from Sales              |
| 5 Summarize          |  ! 3 customers appear twice. Totals may     |
| 6 Sort               |    count some sales more than once.         |
+----------------------+---------------------------------------------+
| Preview (first 100 rows)                                           |
| Region      Total                                                  |
| East        125.00                                                 |
+--------------------------------------------------------------------+
| SELECT c.Region, sum(s.Total) AS Total FROM Sales s JOIN ...       |
+--------------------------------------------------------------------+
|                                            [Cancel]  [Save view]   |
+--------------------------------------------------------------------+
```

- Steps can be visited in any order and edited later.
- Join suggestions come from existing relationships first, then from columns
  with the same name and compatible values. A suggestion is never applied
  without the user choosing it.
- The wizard warns when a join key repeats, because totals can be counted twice.
- The SQL pane always shows the statement the wizard produces.

Editing the SQL:

- If the statement still fits the wizard's steps, the steps update.
- If it does not fit, the wizard says which part it cannot show. The SQL stays
  exactly as written.
- In that case the user can choose **Build on this result**. The wizard starts a
  new view that reads the hand-written one.

The wizard supports one `SELECT` over joined sources with chosen columns, simple
expressions, filters, grouping, the common aggregates and sorting. Window
functions, CTEs, set operations and subqueries need the SQL editor. The service
decides whether SQL fits the wizard, so every client gives the same answer.

Entry points: **Data > New view**, **Data > Query this range** on a selection,
the sheet context menu, and **New view** in the workbook dock. The current
location, under Tables & SQL, was not found by the owner while looking for it.

An open view appears as a read-only grid tab beside the sheets. It supports
sorting, copying, export and charts through the existing result path. It
refreshes when opened, and is marked out of date when its data changes.

## 7. Storage, validation and access

### 7.1 Format

This needs a new native format version, v18 at the time of writing. The current
version rejects any file that contains a view with `SCHEMA_CHANGED`, so older
builds will refuse a v18 file.

- `cells` gains the generated column. SQLite cannot add a stored generated
  column to an existing table, so the upgrade rebuilds `cells` in one
  transaction. It runs when the first source is created, not on open.
- `dh_relational` gains the kinds `source` and `view`. They hold the
  definitions, column IDs, dependencies and result shape.
- Each source and view has one SQLite view generated from its definition.
- The schema check adds the expected views to the expected schema.

Outside tools need SQLite 3.31 or later, the first version with generated
columns. An older version cannot open the upgraded file.

### 7.2 View SQL

A view is one `SELECT` or `WITH ... SELECT`, using the existing function
allowlist and no parameters. It may read sources, structured tables and other
views. Cycles are rejected. The first limits are 64 views, 64 sources and a
nesting depth of 8, to be confirmed by measurement.

Schema changes to structured tables already refuse to break a dependent saved
query. The same rule extends to views, using the prompt in section 5.3.

### 7.3 Keeping internal tables private

Managed SQL must reach `cells` only through a source view. SQLite's authorizer
reports which view a read came from, but that name alone is not proof. In a
test, this statement passed a check based only on the view name:

```sql
WITH Sales AS (SELECT source FROM cells) SELECT * FROM Sales
```

The service must therefore reject a CTE whose name matches a source, view or
table before it applies the authorizer. Stage 1 includes tests for this and for
aliases, nested views and quoted names.

## 8. Measurements

Scratch benchmark, December 23, 2026: Windows 11, 8 logical CPUs, SQLite 3.50.4,
100,000 rows by 8 columns, one column of stored formula results, one run each.

| Operation | First prototype | With typed column |
| --- | --- | --- |
| Filter on one column | 9.8 s | 1.6 s |
| Total of one column | 8.1 s | 1.0 s |
| Join to 1,000 rows, grouped total | 8.2 s | 1.5 s |
| Load 800,000 cells | 2.4 s | 20 s |

These numbers guide the design and are not a qualification. The query times in
the first column come from a run on its own. The other figures come from a run
with four benchmark processes at once. The scripts were not kept, so stage 1
adds a benchmark to the repository. Managed snapshots, calculation and the
desktop grid were not measured.

An alternative using one lookup per column was faster for a single column but
did not finish the join within 10 seconds. It is not proposed.

The slower load is the main cost. The likely cause is working out the type of
`auto` cells in SQL. Stage 1 tests whether storing an explicit kind at entry
reduces it.

## 9. Delivery stages

Each stage is useful on its own.

| Stage | Delivers | Done when |
| --- | --- | --- |
| 1. Sources | Format v18, typed column, source views, sources in the existing SQL editor, benchmark | SQL results match the grid for every cell kind; no committed state exposes an outdated formula result; internal tables stay private; load and query limits are recorded |
| 2. Views and shape changes | Saved SQLite views, dependency tracking, the prompt, structured errors for other clients, "needs attention" state | Every edit in section 5.2 has a test through GUI and REST; edit and view fixes commit and undo together; a rename keeps every view's columns and results unchanged; plain SQLite reads every view |
| 3. View grid | Read-only view tab, charts and export from views, new entry points | A view opens, refreshes, exports and charts without the SQL editor |
| 4. Wizard | Steps, join suggestions, repeat warnings, round trip with SQL | Wizard output reopens in the wizard unchanged; SQL that does not fit is never altered |

XLSX and ODS cannot hold these views. Export writes the view's values if the
user asks for them and reports the lost definition.

## 10. Open questions

1. **Bulk load cost.** What slowdown is acceptable for large imports? If stage 1
   cannot reduce it, the upgrade could apply only to workbooks that use sources,
   as proposed, or the typed column could be dropped in favor of slower reads.
2. **Growing ranges.** A defined name has fixed edges, so rows typed below it are
   not included. Should creating a source from a range suggest making it a sheet
   table?
3. **Views created by outside tools.** The proposal keeps today's behavior and
   refuses unknown objects. Should DataHorizon offer to adopt them instead?
4. **Saved queries.** Should a saved query without parameters be offered for
   conversion to a view?
