# Live views over sheet data

Draft 1.0, December 24, 2026. Stage 1 is implemented: sheet ranges and sheet
tables can be read by name from the SQL editor, REST, the SDK, the CLI and other
SQLite programs. Stage 2 is implemented: saved views, the check of shape changes,
the prompt in section 5.3, and Undo for structural edits. Stage 3 is implemented: the tab
of a view, its charts and its export, and the commands that lead to a view. Stage 4
is implemented: the wizard, its preview, join suggestions and repeat warnings.
[Section 9](#9-delivery-stages) lists what differs from the design.
This draft answers five design reviews of pull request 244.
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
   the user. It does not ask first. Section 5.2 says what counts as a rename.
7. A stored error such as `#N/A` does not make a query fail. SQL skips it, and
   DataHorizon shows how many errors there are.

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
`Amount2`). The generated names `_row` and `_errors` count as taken, so a header
named `_row` becomes `_row2`. So do `True` and `False`, because SQLite cannot name a column
of a view like that and would read `"True"` as a text. Any other SQL that reads such a source and uses `"True"` for a value is refused
too, with the right name in the message, unless a table in it has that column or a result is named like that. The stored name and the name SQL shows always agree.

`SELECT *` must work on every source, so a source stays within the limits for a
managed query result:

- At most 254 data columns. With `_row` and `_errors` that makes 256.
- At most 64 KiB (65,536 bytes) of column names in total. This counts the UTF-8
  bytes of the final names, after duplicates are renamed, including `_row` and
  `_errors`. Wide sources with long non-Latin headers can reach it.

Both are checked when the source is created, when it grows and when a header is
renamed.

| Over the limit after | Result |
| --- | --- |
| Creating a source | The user shortens names or leaves columns out |
| Inserting a column | The edit succeeds, the column is left out of the source and a notice says so |
| Renaming a header | Prompt to shorten the name or leave the column out |

## 4. Reading cells as rows

### 4.1 Typed cell value

A cell stores its input as text plus a kind. The kind `auto` means the type is
worked out from the text. Doing that on every read made the first prototype
slow (section 8).

Add a stored generated column to `cells`:

```sql
value GENERATED ALWAYS AS (<number or boolean, otherwise NULL>) STORED
```

The column holds only numbers and booleans. Recognizing a number is the slow
part, and storing text a second time would make files much larger. The source
view reads text, dates and times from the input itself.

SQLite computes it on every write, including writes from outside tools. It uses
only built-in SQL functions, which keeps the rule in the
[data model](data-model.md) that storage must not depend on Python callbacks.
It cannot disagree with the input it is derived from.

The source view combines the column and the input:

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

Two differences are accepted. SQLite and Python can round the last digit of a
decimal number differently; in the test this did not happen for everyday numbers
with up to six decimal places. The grid also reads digits from other scripts,
such as Arabic-Indic digits, as numbers. SQL sees them as text.

### 4.2 Source view

For a sheet table `Sales` with columns Item, Qty and Total, the generated view
has this shape:

```sql
CREATE VIEW "Sales" AS
SELECT c.row AS "_row",
       max(CASE WHEN c.col = 1 THEN <value> END) AS "Item",
       max(CASE WHEN c.col = 2 THEN <value> END) AS "Qty",
       max(CASE WHEN c.col = 4 THEN <value> END) AS "Total",
       sum(CASE WHEN <cell is an error in a source column>
                THEN 1 ELSE 0 END) AS "_errors"
FROM (<state check>) g CROSS JOIN cells c
WHERE g.ok = 1 AND c.sheet_id = '<id>'
  AND c.row BETWEEN 2 AND 500 AND c.col IN (1, 2, 4)
GROUP BY c.row
HAVING count(CASE WHEN NOT (c.kind = 'auto' AND c.source = '')
                  THEN 1 END) > 0
```

`<value>` is the typed value from section 4.1, or the stored formula result when
the cell holds a formula. Section 4.3 defines that and the state check.

The view scans only the source's own columns. An excluded column, here column 3,
cannot add a row or an error.

- The header row and totals row are excluded.
- `_row` is the current sheet row. It is not a stable record identity.
- A row appears when at least one source column has an input. A blank cell that
  only carries formatting is not an input. Explicit empty text, an explicit
  null, an error and a formula are inputs, whatever their value. This is the
  engine's own rule for a blank input.
- Rows hidden by a filter are included.
- A merged area supplies its value from its top-left cell only.
- A stored error such as `#N/A` becomes `NULL`, whether it was typed or is a
  formula result. SQL aggregates such as `SUM` skip it.

`_errors` is the number of errors in the row's source columns. It lets an
outside tool find out that a total skipped something:

```sql
SELECT sum(Total), sum(_errors) FROM Sales
```

It counts errors in every source column, so it can be above zero when the
queried column has none. DataHorizon shows the error count beside each source
and on each view that reads it. A saved view exposes `_errors` to outside tools
only if the user includes it. The wizard offers to add it.

The view refers to the sheet by ID, so renaming a sheet does not affect it.

### 4.3 Formula results

DataHorizon calculates formulas; SQLite does not. An outside tool sees the last
result stored in the file.

A prototype showed the risk. After changing a quantity from 10 to 20, the view
returned the new quantity with the old total until DataHorizon recalculated.
Returning `NULL` instead is not enough. `SUM` ignores `NULL`, so a total over
one missing and one ready result looks valid but is only partial. An empty
`dh_calc_roots` does not prove that results are ready either: the engine clears
it after removing invalid results, which can be before it stores new ones.

Spilled arrays have the same problem and are harder to see. A formula outside
the source can spill into it. In a test, `=SEQUENCE(1,2)` in A2 put 2 in B2.
Nothing is stored for B2, so a view over column B returned 10 instead of 12.

**Rule: a query on a source either gets complete, current values or fails. It
never gets a partial or outdated result.** This covers managed edits. Section
5.5 covers edits made by outside tools.

**State check.** A new derived table, `dh_source_state`, has one row per source.
An empty `reason` means the source is ready. Anything else is why it is not:

```sql
SELECT CASE WHEN count(*) = 1 AND max(reason) IS NULL THEN 1
            ELSE json_extract('{}', coalesce(max(reason),
                 'Source has no state; open it in DataHorizon'))
       END AS ok
FROM dh_source_state WHERE source_id = '<id>'
```

A SQLite view has no direct way to raise an error, so the expression calls a
built-in function with an invalid argument that carries the message. The reader
sees `bad JSON path: 'DataHorizon is recalculating Sales; retry'`.

The view reads the state before any cell. This matters: a check attached to the
cells never runs when the range has no stored cells, for example when all its
values are spilled. In a test of ten query shapes, including filters, `EXISTS`,
outer joins and aggregates over a saved view, every query failed while the
source was not ready.

**Setting the state.**

1. Every managed edit marks a source "recalculating" in its own commit when the
   source contains a formula, or when an array formula could spill into it. That
   is any array formula on the same sheet that starts at or above the source's
   last row and at or left of its last column. The edit may be on another sheet,
   because it can change the size of the array. A formula that cannot spill may
   count as an array formula. That costs a needless recalculation, never a wrong
   total. An edit stops looking after a fixed number of formulas and treats the
   rest as arrays, because it holds the workbook and may take 5 s.
2. The service then calculates the source's formulas and the extent of those
   arrays.
3. It marks the source ready only when no invalidation is pending, every formula
   in the source has a stored result and no spilled cell falls in its columns
   and rows.

A crash or an unfinished calculation leaves the source not ready. A source with
no formulas and no array in reach stays ready through every edit, unless very
many formulas are in reach.

As a second check, a formula cell without a stored result also raises an error.

- The error affects every query on the source, including ones that do not use
  the formula column.
- A reader that streams rows must discard any it received before an error, as
  with any failed query.
- The state is normally "recalculating" only briefly. In a small test, new
  results were stored within about 0.1 seconds.

**Values that are never stored.** Outside tools cannot read:

- results of `NOW()`, `TODAY()`, `RAND()`, `INDIRECT()`, `OFFSET()` and formulas
  past the engine's 140,000-formula limit. The message names that limit and does
  not ask the reader to retry.
- cells filled by a spilled or fixed array, wherever its formula is

When a source is created, DataHorizon lists such columns and leaves them out
unless the user keeps them. If the user keeps one, or one appears later, outside
queries on that source fail. DataHorizon marks the source "needs attention" and
names the column and the formula's cell. If an array's size depends on a value
such as `NOW()`, the source stays unavailable to outside tools while the array
could reach it.

**Queries run inside DataHorizon** use a private snapshot. The service first
calculates the source formulas and the arrays that reach the source. It writes
the formula results and the spilled cells into the snapshot and marks the source
ready there. The view then returns every value the grid shows. In the example
above the total is 12. A query that cannot finish the calculation in time fails.

**The copy holds nobody up.** SQLite copies the file in steps of 256 pages and lets
go of it after each one, so an edit or another program can write in between. A copy
counts only when nothing was written between the first look at the workbook and the
last step. One read-only connection makes the copy, and asks `PRAGMA data_version`
before it looks at anything, after each step and after the last. SQLite changes that
number with every commit of any other connection, also when a program does not touch
DataHorizon's own tables. The state, the list of tables and the results that only
memory holds are read after the first number. So with the same number at the end,
all of them belong to one state of the file. With another number the copy stops:

- The state is another one: the query ends with `STALE_STATE`. A view starts again, at
  most five times. Then the message says that the workbook kept changing.
- Only results were stored, by another DataHorizon service: the copy starts again.
  This service stores no results for the state that is being copied until the copy is
  there, as beside any other reader.
- A program died while it wrote. The next look puts the file in order, and the copy starts again.

Results that only memory holds can also change without a write, when somebody chooses
Recalculate. Their marks then change. A query never uses results with different marks. It waits
for the calculation again and starts over. A result that is still missing with the same marks ends the
query with `CALCULATION_PENDING`, as before.

The results are collected in parts, so that an edit waits for about 20 ms and not for all of them.
The formulas that could fill other cells, such as `LET` or `FILTER`, are asked for once before the cells. Every result
in the sheet can depend on their size. What was found out counts only for one state with the same marks. Results
that DataHorizon throws away because it cannot trust them give new marks too.

A copy may take 10 seconds, and one more for each 10 MB of the file. That is about
what a slow USB drive writes. A limit on time is used rather than on progress, so that
a very slow copy ends too. Collecting the results may take as long again. All waiting for calculation together
may take 30 seconds, and waiting for a busy workbook 5 seconds. Copies that start again share these
limits. The deadline of a chart still applies. The message says which of these took too long. Only that of the copy
has the size of the file and the seconds in `workbook_bytes` and `copy_seconds`. The copy is written without journal and sync, because nobody
needs it after a crash.

## 5. Shape changes

### 5.1 Tracking use

Each saved view records the sources and columns it reads. DataHorizon works out
which ranges are in use from those records. It does not store a separate
attribute on the range, because the two could disagree. The user still sees the
result as an attribute: the Name Manager, the table options and the workbook
dock show "Used by 2 views".

Sheet-table columns have names but no stored identity. The source therefore
gives each column its own ID, and view dependencies use those IDs.

SQLite does not report every column a view depends on. The keys of
`JOIN ... USING (Code)` are missing when the output does not show them. To find
the real list, the service gives each source column a placeholder name in turn.
The view uses the column if it no longer compiles or compiles to a different
program.

`SELECT *` is expanded to named columns when a view is saved, including inside
subqueries and CTEs. A column added later does not appear until the user adds
it. Expansion can make the SQL much longer; section 7.2 sets the limits.

### 5.2 What each edit does

| Edit | Result |
| --- | --- |
| Insert or delete rows | Source range adjusts. No prompt. |
| Move the whole range, rename the sheet | Source adjusts. No prompt. |
| Insert a column | Source adjusts. Views are checked. Prompt only if a check fails. |
| Delete or rename a column no view uses | Source adjusts. Views are checked. Prompt only if a check fails. |
| Rename a column a view uses | Views are fixed automatically and checked. A notice names them. Prompt if a check fails. |
| Clear the header of a column a view uses | Prompt |
| Give a header the name that another column of the source had, and a view uses either column | Prompt |
| Give a header a new name while another column of the source changes places | Prompt for the views that use the lost name |
| Give new names to all columns of a source with two or more columns in one edit | Prompt |
| Give the source another range | Columns are matched by name. Prompt if a used name is missing or a check fails. |
| Rename a header past the name limit in section 3 | Prompt |
| Delete a column a view uses | Prompt |
| Delete the range, table, name or sheet of a used source | Prompt |
| Change ordinary cell values | No check |

The check covers every view that reads the changed source, directly or through
another view, even when the changed column is not one it uses. A new
`Customers.Region` column makes a plain `Region` ambiguous in a view that joins
Sales to Customers. It can also take over an alias of the same name.

**One check for every shape change.** The service compiles the view twice, using
empty tables with the same columns in the same positions:

| Edit | Old shape has | New shape has |
| --- | --- | --- |
| Add a column | A placeholder name | The new name |
| Delete a column | The old name | A placeholder name |
| Rename a column | The old name | The new name |

A view passes when SQLite produces the same program for both and the output
names match. In tests this caught a new
column that made a name ambiguous, one that took over an alias, and one that
added a condition to a `NATURAL JOIN` without changing the columns SQLite
reports. It accepted harmless additions and renames.

A mismatch leads to a prompt, so a false alarm costs a question, not a wrong
result.

**What counts as a rename.** A header gets a new name, that is, one that no column of
the source had before the edit. All other columns stay in their places. Then the column
is renamed, and DataHorizon follows it. Several headers can get new names in one edit, as
long as at least one column of the source keeps its name.

As soon as the name of one column is in another place, nobody can tell a rename from
columns that changed places. This happens when two columns are exchanged, or when a new
export with another column order or a new column inside is pasted over the old one.
Following the place would then put quantities under `Region`. A new name in the same edit
is no rename either. An export can drop `Code`, have `Discount` in its place and move the
other columns. Views must not show discounts as codes. So:

1. The name decides which column is which. A column keeps its ID, and stays left out
   of the source, under its name. A column whose name another one took counts as new, and
   so does every column with a new name. It stays left out if the column at its place was.
2. Every view that uses a name that moved or is gone asks. The usual answer for a name
   that moved is `match_names` (section 5.6). It keeps the SQL, so nobody has to write it
   again. A name that is gone needs another fix, also when the user did rename the column.
3. When a source gets another range, only names count, for every source on that name or
   sheet table, however the range changed. This does not ask, because no column stayed
   in place.
4. Inserting or deleting whole columns, and cutting the whole range, move the columns
   themselves. DataHorizon knows which is which, so this neither asks nor matches names.
5. If another program made such a change, the view needs attention until the user saves
   it again. DataHorizon does not guess here either.
6. Each edit counts by itself. A new name in one edit and an exchange in the next one are
   a rename and a question.

**When no name is left.** If an edit leaves none of the names that a source had, it can be
another table in the same place, and views would show ages as quantities. Nobody can tell this
from new names for the same columns. So a source with two or more columns is not followed then.
Every view that uses one of the columns asks, and `follow_renames` (section 5.6) is one of its
answers: the user says that the columns were only renamed, and the view goes on with the columns
in the same places. The rule in detail:

- All columns in the range count, also those that are left out of the source.
- The name `Column3` of a blank header is no name that could be kept. A new name for one column
  beside blank headers is a rename.
- A column that only loses the number of a repeated name keeps its name.
- With one column there is nothing else that could stay, so its new name is followed.
- It applies wherever new names are followed: to every command, Python, imports, sheet tables and
  jobs. If another program did it, the views need attention, as in rule 5.

The header text counts, not the number that a repeated name gets: a column whose header
becomes `Region` is not renamed to `Region2`. A repeated header can also cause a question
when the other one changes. With two headers `Qty`, the second column is `Qty2`. After a
new name for the first one, the second is `Qty`, a name that another column just had.

Typing, pasting, filling, clearing, import and Python can all change a header
cell. The check belongs in the engine commit path, not in the individual
commands. It runs next to the existing structural maintenance for names, sheet
tables and charts.

For a rename, DataHorizon updates the column reference in each view and keeps
the view's own output column name. If `Region` becomes `Area`, a view that
selected `Region` now selects `"Area" AS "Region"`. Charts, other views and
outside tools that read the view keep working. Comments and formatting in
hand-written SQL are preserved.

A rename must keep the meaning of every reference, including references to
aliases. In this view, renaming `Qty` to `Area` makes `GROUP BY Area` mean the
quantity instead of the region, with the same columns read and the same output
names:

```sql
SELECT Region AS Area, SUM(Qty) AS Total FROM Sales GROUP BY Area
```

1. If the new name matches an alias in the view, the rewrite qualifies the
   affected references, here `GROUP BY Sales.Region`.
2. If the column is a `USING` key, the rewrite uses `ON` with both names.
3. The service runs the check above on the original and the rewritten SQL.
4. If the rewrite or the check fails, the edit uses the prompt.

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
- **Match by name** is offered when a name that the view uses now belongs to another
  column. The view keeps its SQL and reads the columns that have its names now. **Match all
  by name** does this for every view where it is offered.
- **Follow new names** is offered when every column of a source has a new name. The view goes on with
  the columns in the same places, and its SQL gets the new names. The prompt says which name takes
  the place of which. **Follow new names in all** does this for every view where it is offered.
- **Remove column** is offered when the column is only displayed, not used in a
  join, filter, grouping or calculation.
- **Delete view** is offered when the whole source is going away.
- Views that depend on a changed view are checked too and listed in order.
- Cancel leaves the data and the views unchanged.

The dialog is keyboard accessible and names each problem in text.

### 5.4 One transaction

The edit and the view changes commit together or not at all. The service
validates every affected view against the proposed shape before the commit.

**Undo.** Undo must restore the data and the views in one step. The engine
cannot do this today: every structural edit clears Undo and Redo. Stage 2 adds
history for structural edits that affect a source. An entry holds the removed
cells and their formatting, the changed names, tables and references, and the
previous source and view definitions.

An edit whose entry would not fit the 16 MiB history budget still works, but the
user must first confirm that it clears Undo and Redo. Large structural edits
already ask for this confirmation. Other clients receive the same confirmation
error.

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
DataHorizon next opens or refreshes the file. The same applies to an array
formula added or resized by an outside edit. SQL alone cannot detect this. The
user guide must say so.

### 5.6 Interface for clients

This is what the service offers for the prompt and for managing views. The OpenAPI
document has every field. Paths are below `/v1/workbooks/{workbook}`. SDK names are
in parentheses.

**Information.** `GET` on the workbook returns `views` and `sources` with `id`,
`name`, `external_ready` and `attention`. `attention` is `null`, or says why the
object cannot be read until it is repaired. `POST /tables` returns the full lists:

| Field | Content |
| --- | --- |
| `views` (`views()`) | Also `columns` (names), `reads` (`id`, `name`, `kind` of each table, source or view), `external_reason`, and `altered` when another program changed the SQLite view |
| `sources` (`sources()`) | Also `target`, `columns`, `excluded`, `external_reason`, `attention`, `altered` |
| `used_by` | For the ID of each table, source and view, the views that read it directly: `[{"id", "name"}]`. A name or a sheet table is used through the source whose `target.id` is its ID |

`POST /views/read` with `view` and `expected_state` (`view_definition()`) adds the
`sql`, and the columns used in `reads`.

**Trying SQL.** `POST /views/preview` (`preview_view()`) takes `expected_state`,
`name`, `sql` and, to change a view, `view`. It saves nothing. It returns the `sql`
with `*` replaced, `columns`, `reads`, `warnings`, and `review`: `null`, or what
happens to the views that read this one, in the form below. Errors:

| Code | Extra fields |
| --- | --- |
| `VIEW_NOT_PORTABLE` | `item`, `position` in characters, and `replacement` SQL for a simple `FULL JOIN`. The message names the version and the replacement |
| `INVALID_SQL` | `position`, when known |
| `VIEW_LIMIT`, `VIEW_CYCLE`, `VIEW_EXISTS`, `DUPLICATE_COLUMN`, `SQL_DENIED`, `SOURCE_BROKEN`, `VIEW_BROKEN` | |

**Operations**, sent to `POST /operations` like every other edit:

| Action | Fields |
| --- | --- |
| `view_save` (`save_view()`) | `name` and `sql` create a view. `view` with `name`, `sql` or both changes one. `query` converts a saved query, with its own SQL or with `sql`. `definition_digest` then says which definition the client has read, and `STALE_DEFINITION` refuses any other. The first view can take as long as the first source: allow 120 s |
| `view_delete` (`delete_view()`) | `view` |
| `view_restore` (`restore_view()`) | `view` or `source`, when `altered` is true |
| `source_save` (`save_source()`) | As in stage 1. `source` with `reference` chooses a new range |

The receipt has `view_id`, `view_warnings` and, for a conversion, `query_converted`
and `charts_converted`.

**An edit that views follow** commits at once. Its receipt has
`view_notice`, such as "Renamed Region to Area. 2 views updated.", and
`view_changes`: `[{"id", "name", "change"}]`. `change` is `updated`, `fixed`,
`deleted` or `healed`.

**An edit that needs an answer** fails with status 409. Nothing changed, and the
operation ID stays free:

```json
{"code": "VIEW_REVIEW_REQUIRED", "outcome": "rejected", "operation_id": "...",
 "expected_state": "...",
 "message": "Sales loses Region. This affects 3 views. 3 need a fix first",
 "review": {
  "digest": "77974b80...", "complete": false, "stale": false,
  "summary": "Sales loses Region. This affects 3 views",
  "changes": [{"id": "...", "name": "Sales", "kind": "source", "new_name": null,
   "unavailable": null, "removed": ["Region"], "added": [], "moved": [], "renamed": [], "replaced": [],
   "columns": ["_row", "Code", "Qty", "Total", "_errors"]}],
  "sources": [],
  "views": [
   {"view": "<id>", "name": "Lines", "status": "needs_fix",
    "problem": "Shows Region", "lost_columns": ["Region"],
    "fixes": ["edit", "remove_column"], "sql": "SELECT Code, Region FROM Sales"},
   {"view": "<id>", "name": "ByRegion", "status": "needs_fix",
    "problem": "Groups by Region and shows Region", "lost_columns": ["Region"],
    "fixes": ["edit"], "sql": "SELECT Region, sum(Total) AS Total FROM ..."},
   {"view": "<id>", "name": "Best", "status": "waiting",
    "problem": "It reads a view that must be fixed first", "fixes": []}]}}
```

- `changes` tells the editor the new shape: `columns` holds the names after the edit.
  When the whole source goes away, `unavailable` says why. `moved` lists names that
  another column has now. When every column has a new name, `removed` has the old names, `added`
  the new ones, and `replaced` lists `before` and `after` for each place.
- `views` come in the order of their fixes. `status` is `needs_fix`, `waiting`,
  `fixed`, `deleted`, `updated` (followed without a question) or `healed`.
- `sources` lists columns whose new name does not fit: `source`, `name`, `column`,
  `problem`, `status` and `fixes` with `leave_out`.

**Checking fixes.** `POST /views/review` (`review_views()`) takes the `digest` and
`fixes`, and returns the same review with the fixes applied. It changes nothing, does
not run handlers and does not hold the workbook. Call it after every choice. Save is
possible when `complete` is true. A fix is one of:

```json
{"view": "<id>", "action": "edit", "sql": "SELECT Code FROM Sales"}
{"view": "<id>", "action": "remove_column"}
{"view": "<id>", "action": "match_names"}
{"view": "<id>", "action": "follow_renames"}
{"view": "<id>", "action": "delete"}
{"source": "<id>", "action": "leave_out"}
```

`match_names` is offered when a name that the view uses now belongs to another column
(section 5.2). The view keeps its SQL and reads the columns that have these names now.
A column of another source that only got a new name is followed as usual. A dialog can
call it "Match by name". `edit` with the present `sql` does the same unless another
used column was renamed.

`follow_renames` is offered when no column of a source kept its name (section 5.2), and the view
means the same with the new names. It changes the SQL as for a rename. A dialog can call it "Follow
new names", and show `replaced` with it. A view that also uses a name that moved in another source
gets neither of the two fixes, because each answers only one of the questions.

A view with a fix that works has the status `fixed`, its new `sql`, `columns` and
`warnings`. One that does not work stays `needs_fix` and has an `error` with `code`,
`message` and, for SQL, `position`. A fix can give another view a problem, or end
the wait of one. After a restart of the service, or many other reviews, the digest is
no longer known and the answer is `STALE_REVIEW`. Submit the edit again then.

**Submitting.** Send the same edit with the same `expected_state` and
`"view_review": {"digest": ..., "fixes": [...]}`. Every action accepts it. If the
answer belongs to another review, the edit fails again with the present review and
`"stale": true`, or with `STALE_REVIEW` if it needs no fixes any more. An answer that is
refused, also with `INVALID_FIX` or because `view_review` is malformed, changes nothing and
leaves the operation ID free. Cancel needs
no request. A large structural edit runs in the background. Its review is in the `error` of
`GET /operations/{operation}/status`.

A job with several batches stops at a batch that needs an answer. Earlier batches stay
committed. The review is in the `error` of the job. Send the answer with `resume`, as
`view_review` or `confirm_large_structure`. Only the next batch gets it.

**Undo.** An edit too large for the history fails with
`LARGE_STRUCTURE_CONFIRMATION_REQUIRED`, `clears_history` and no receipt. Any action
can return it when it changes a source or view. Submit it again with
`confirm_large_structure: true`, and with the same `view_review` if it had one.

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
  with the same name and compatible values. Keys with different names, such as
  `CustomerId` and `Id`, come last and are called a guess. A suggestion is never
  applied without the user choosing it.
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
the sheet context menu, and **New view** in the workbook dock. The earlier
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
  column to an existing table, so the upgrade rebuilds `cells`.
- `dh_source_state` is a new derived table (section 4.3).
- `dh_relational` gains the kinds `source` and `view`. They hold the
  definitions, column IDs, dependencies and result shape.
- Each source and view has one SQLite view generated from its definition.
- The schema check adds the expected views to the expected schema.

The upgrade runs when the first source or the first view is created, whichever
comes first, and never on open. A view over structured tables needs it even when
the workbook has no sheet source. So does converting a saved query. The upgrade
and the new object commit together. If either fails, the file keeps its previous
version and content.

Outside tools need SQLite 3.31 or later, the first version with generated
columns. The reader must be built with JSON support, because the state check
uses it. JSON is included by default from 3.38, but a build can still leave it
out. A version before 3.31 cannot open the upgraded file. Section 7.2 limits saved views to
SQL that this version can run. The third design review ran the proposed SQL on a
build of SQLite 3.31.1 with JSON functions.

### 7.2 View SQL

A view is one `SELECT` or `WITH ... SELECT`, using the existing function
allowlist and no parameters. It may read sources, structured tables and other
views. Cycles are rejected. The first limits are 64 views, 64 sources and a
nesting depth of 8, to be confirmed by measurement.

**SQL size.** SQL that the user writes keeps the existing limit of 64 KiB. SQL
that DataHorizon expands or rewrites may be longer. For a source at both limits
in section 3, `SELECT *` expands from 15 bytes to about 65 KiB, or 131 KiB with
table prefixes and aliases. The saved definition also holds the column names and
IDs, so it reaches 271 to 401 KiB. That is over the present limit of 256 KiB for
one catalog object.

| Limit in v18 | Size |
| --- | --- |
| SQL written by the user | 64 KiB, unchanged |
| SQL after DataHorizon expands or rewrites it | 256 KiB |
| Catalog object of kind `source` or `view` | 1 MiB |
| Whole catalog | 16 MiB, unchanged |

The service checks all four before it saves. If one is exceeded, it refuses the
save, names the limit and suggests selecting fewer columns. An existing
definition stays as it was. If an automatic rename would exceed a limit, the
edit uses the prompt.

SQLite also applies a connection's SQL length limit while it loads the schema. A
new connection that sets the 64 KiB limit first cannot open a file with a longer
view. The service must load the schema first and then set the user limit.

**Portable SQL.** The design makes two separate promises about readers that meet
the minimum in section 7.1:

1. **Every saved view runs.** This holds for every view.
2. **Results match.** This holds only for the operations listed under "Matching
   results" below.

For the first promise, the service checks these when a view is saved:

- **Syntax**, against a list of what SQLite 3.31 supports.
- **Functions and their number of arguments.** `json_valid(x)` is accepted.
  `json_valid(x, 1)` is refused because it needs 3.45.
- **Literal format strings, date modifiers and dates.** `strftime('%F', d)` is
  refused because 3.31 returns `NULL` for `%F` without an error. `'%Y-%m-%d'` is
  accepted. `date('2023-02-29')` is refused because that day does not exist and
  versions disagree on the result.

A refusal names the item. It suggests a replacement only when that replacement
gives the same result:

| Not allowed in a saved view | Needs SQLite | Same result |
| --- | --- | --- |
| `RIGHT JOIN` | 3.39 | `LEFT JOIN` with the sides swapped. Earlier joins move into a subquery. |
| `FULL JOIN` | 3.39 | See below |
| `IS DISTINCT FROM`, `IS NOT DISTINCT FROM` | 3.39 | `IS NOT`, `IS` |
| `->>` | 3.38 | `json_extract()` with a full path such as `'$.name'` |
| `->` | 3.38 | None in general. It returns JSON, so a string keeps its quotes. |
| `iif()` | 3.32 | `CASE` |
| `substring()`, `format()` | 3.34, 3.38 | `substr()`, `printf()` |
| `unixepoch(x)` | 3.38 | `CAST(strftime('%s', x) AS INTEGER)` |
| `sign(x)` | 3.35 | `CASE`, for numbers only |
| `unhex()`, `timediff()` | 3.41, 3.43 | None |
| `MATERIALIZED` hints | 3.35 | Leave out the hint |
| `ORDER BY` inside an aggregate | 3.44 | None. Sorting the result rows does not reorder values already joined into one string. |
| `NATURAL JOIN` | Any | `JOIN ... USING` with the shared names listed |

A `FULL JOIN` needs both directions, with matched rows kept only once:

```sql
SELECT a.v, b.w FROM A a LEFT JOIN B b ON a.k = b.k
UNION ALL
SELECT a.v, b.w FROM B b LEFT JOIN A a ON a.k = b.k
WHERE a._row IS NULL
```

`_row` is never `NULL` in a source, so the last line keeps only unmatched rows.
A structured table uses `_dh_row_id`. Without that line, matched rows are counted
twice. The service offers this rewrite only for a single join of two sources or
tables.

Where there is no equivalent, the message explains the difference and offers a
saved query, which runs only inside DataHorizon.

`NATURAL JOIN` is refused because its conditions change when a table gains a
column. `sqlite_version()` is refused because its result depends on the reader.

**Matching results.** For the same file, every supported reader returns the same
values for:

- stored values and formula results, read without conversion
- comparing, joining, grouping and filtering on those values
- `COUNT`, `MIN` and `MAX`
- `SUM` over integers that stays within 64 bits
- dates and times that DataHorizon stores as those types, with the accepted
  functions and formats, when they have no more than three decimal places in the
  seconds

Row order matches only when `ORDER BY` decides it completely.

These can differ. The values come from the fourth and fifth design reviews,
which ran the same file on both versions:

| Operation | SQLite 3.31.1 | SQLite 3.50.4 | Rule |
| --- | --- | --- | --- |
| `SUM` of `1e15`, `0.01`, `-1e15` | `0.0` | `0.01` | Allowed. `SUM`, `TOTAL` and `AVG` over decimals can differ. |
| `SUM(Total) > 0` on the same values | `0` | `1` | Allowed with a warning, because it can change which rows appear |
| `json_array(doc)`, where another view builds `doc` with `json()` | `[[1,2]]` | `["[1,2]"]` | Refused. Write `json_array(json(doc))`. |
| `date('2023-02-29')` | `2023-02-29` | `2023-03-01` | Refused as a literal. Text cells that hold such dates can still differ. |
| `strftime('%f', dt)` for `12:34:56.9999` | `57.000` | `56.999` | Allowed. Times finer than a millisecond can differ, so a filter on the result can select different rows. |

Refusing decimal totals would make views useless for ordinary spreadsheets, so
the service allows them. When a view compares, joins, groups or sorts on a
decimal total, saving shows a warning. That includes `CASE`, `DISTINCT`, `UNION` and
the order or groups of a window function. Rounding does not remove the difference:
`round(SUM(Total), 2)` still gives `0.01` on 3.50.4, and `0.0` stays `0.0`. Exact
totals need whole numbers, such as cents.

DataHorizon stores times to the microsecond, but SQLite's date functions keep only
milliseconds, and versions round differently. Comparing the stored values
themselves is exact, because they are ISO text.

Other values known only at run time can also differ. Examples are a format
string built by an expression, decimal numbers converted to text, JSON5 text and
local time zones. The user guide must list these cases.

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

This applies only to a statement that reads a source. The service first compiles
a statement without access to any source. If that succeeds, the statement reads
only structured tables, and a CTE, an alias or a text may have the name of a
source. Otherwise creating a source named `Sales` would break saved queries that
use `Sales` for something else.

SQLite can take very long to compile a statement whose CTEs join each other. One
with 11 such CTEs, in 470 characters, took 13 s. The service therefore looks for
sources in an empty copy of the tables and views, without holding the workbook.
SQLite asks the authorizer about every table and column while it compiles. After
Cancel or the time limit, the authorizer refuses, which ends the compile.
Reviewing a saved query holds the workbook, so its limit is 2 s.

### 7.4 Rebuilding structured tables

Changing a structured table's columns drops the table and renames a rebuilt copy
into its place. During the rename, SQLite checks every view in the file. A valid
view that reads the table fails that check, because the table is briefly
missing. In a test, one broken view also blocked the rebuild of a table it had
nothing to do with.

A rebuild therefore does the following in one transaction:

1. Keep the definition of every view in the file, including source views and
   views marked "needs attention".
2. Drop the views, starting with those no other view reads.
3. Rebuild the table.
4. Recreate the views in dependency order.
5. Run the check in section 5.2 on views that read the table. Views that were
   already broken are restored as they were.

If any step fails, the table and all views return to their previous state. The
same steps apply to any later format change that rebuilds `cells`.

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

The table does not include the checks from section 4.3 or the row rule from
section 4.2. In a separate in-memory test of the same size, an earlier form of
the checks and the row rule raised query time by about 30% (0.41 s to 0.54 s,
median of three). The state check itself runs once per query. Finding the arrays
that could reach a source adds work to managed edits and was not measured.

**Stage 1 result for the typed column.** The slow load came from the first
version of the expression. It now recognizes plain digits, plain decimals and
words first, and stores only numbers and booleans. Median of three imports of a
generated XLSX file with 100,000 cells, on the same computer:

| Operation | Cells | Default format | Format v18 | Change |
| --- | --- | --- | --- | --- |
| Apply an import | 100,000 | 1.69 s | 1.87 s | +11% |
| Apply an import | 500,000 | 12.4 s | 14.9 s | +21% |
| File size | 500,000 | 138.1 MB | 141.2 MB | +2.3% |

Only applying writes the column. Preparing takes most of an import, 91 s for
500,000 cells, and does not depend on the format. Over a whole import the cost is
about 2%. Preparing the same file varied by up to 25% between runs, more than
the cost itself. The larger size has two samples per format.

Evidence: [100,000 cells](evidence/live-views-typed-column.json) and
[500,000 cells](evidence/live-views-typed-column-500k.json), from
`tests/live_view_benchmark.py`. Only a workbook with a source pays this cost.

**Stage 1 result for sources.** Rows have eight columns. Queries are medians of
three runs, except the ones in DataHorizon, which ran once. Everything with
formulas ran once too. Other programs kept all processors busy, so expect
better numbers on an idle computer.

| Operation | 10,000 rows, one formula column | 100,000 rows, no formulas | 200,000 rows, no formulas |
| --- | --- | --- | --- |
| Create the first source, with the upgrade | 0.43 s | 3.1 s | 10.4 s |
| Create a second, small source | 0.54 s | 0.34 s | 1.8 s |
| One-cell edit before any source | 0.04 s | 0.01 s | 0.01 s |
| One-cell edit with two sources | 0.03 s | 0.02 s | 0.02 s |
| From another program: total of one column | 0.51 s | 1.9 s | 5.3 s |
| From another program: filter on one column | 0.50 s | 2.0 s | 7.9 s |
| From another program: join to 1,000 rows, grouped total | 0.59 s | 2.0 s | 8.1 s |
| In DataHorizon: total of one column | 1.1 s | 3.8 s | Timed out |
| In DataHorizon: filter on one column | 1.9 s | 9.3 s | 14.4 s |
| In DataHorizon: join to 1,000 rows, grouped total | 1.6 s | 8.0 s | 11.2 s |

Structural edits look for formulas and arrays that they do not list. This table
has 100,000 rows without formulas. All sources but one read the same 800,000
cells, which is the worst case.

| Operation | No source | 2 sources | 8 sources | 64 sources |
| --- | --- | --- | --- | --- |
| Create the last source | | 0.34 s | 0.45 s | 0.29 s |
| Add a sheet | 0.01 s | 0.04 s | 0.02 s | 0.04 s |
| Rename a sheet | 0.22 s | 0.76 s | 0.43 s | 0.47 s |
| Save a name | 0.02 s | 0.37 s | 0.31 s | 0.21 s |
| Insert a row in another sheet | 0.27 s | 0.63 s | 0.61 s | 0.41 s |
| Insert a row in the sources | 25 s | 28 s | 20 s | 25 s |
| One-cell edit | 0.01 s | 0.02 s | 0.02 s | 0.08 s |

The next table has a source of three rows in a workbook with 200,000 formulas such
as `=ROUND(A1*1.2,2)`. "Before" is the same measurement when every such edit
looked at every formula in the workbook. An edit that takes 5 s is refused.

| Edit, by the place of the formulas | No source | With the source | Before |
| --- | --- | --- | --- |
| On another sheet: save a name | 0.02 s | 0.02 s | Refused |
| On another sheet: save a sheet table, or undo it | 0.02 s | 0.02 s | 4.4 to 4.9 s |
| On another sheet: set a filter | 0.01 s | 0.02 s | 4.6 s |
| Right of the source: the same edits | 0.02 s | 0.02 s | 4.6 to 4.9 s |
| Above and left of the source: the same edits | 0.02 s | 0.12 to 0.18 s | Refused |
| The same place, with formulas such as `=A1*2` | 0.02 s | 0.34 to 0.42 s | 2.8 to 3.4 s |
| Any place: one-cell edit | 0.03 s | 0.03 s | 0.02 s |

[Evidence](evidence/live-sources.json) comes from
`tests/live_source_benchmark.py`. What it shows:

- Query time grows in step with the rows, about 2 to 4 s per 100,000 rows of
  eight columns. The size of the result does not matter, because the view reads
  every included column. Leaving out unused columns makes every query faster.
- DataHorizon copies the workbook first, which about doubled the time. The
  copy could take 5 s then. One of the three queries on 1,600,000 cells timed out, most
  likely on that limit. See the next table for the copy as it is now.
- One-cell edits did not get measurably slower with two sources.
- An edit of names, filters, sheet tables or whole rows and columns reads the
  sheets of the sources at most twice: once for the formulas in sources that
  moved, and once for formulas that start above and left of a source. This does not
  depend on the number of sources, nor on formulas elsewhere.
- Such an edit judges at most 50,000 simple formulas, or 2,000 that it has to
  parse. If more are in reach, other programs wait for the calculation, even when
  no array exists.
- After such an edit, calculation finds the arrays of the whole workbook without
  holding it. Edits do not wait for that. A query on a source does.
- Inserting a row into a large range takes the confirmed path for large edits,
  which may take 300 s. Its time varied more between runs than with the number of
  sources.
- The first source copies every cell. An operation may normally take 5 s, so
  this one may take 120 s.
- A source on a plain range creates a name, and a new name makes DataHorizon
  calculate every formula again. With 10,000 formulas other programs waited 24 s.
  A source on an existing name or sheet table keeps the stored results.
- With 64 sources over the same 10,000 formulas, other programs waited 49 s after
  a structural edit, against 22 s with two sources. Each source checks its own
  formulas.

**The private copy** (December 26, 2026). The query reads two sources, which are all cells
of the sheet. "Before" held the workbook until the copy was finished. Each time is the
median of five copies, with the fastest and the slowest. During each of 12 copies one cell was edited.

| Workbook | Before: copy | After: copy | Before: edits | After: edits |
| --- | --- | --- | --- | --- |
| 75 MB, 100,000 rows x 5 columns | 1.4 s (1.1 to 1.8) | 0.3 s (0.3 to 0.4) | None failed, longest 1.5 s | None failed, longest 0.1 s |
| 228 MB, 300,000 x 5 | 3.6 s (3.5 to 4.8) | 0.9 s (0.7 to 1.3) | 4 failed, longest 3.6 s | None failed, longest 1.3 s |
| 311 MB, 100,000 x 20 | 5.2 s (4.4 to 7.1), 2 of 5 timed out | 1.2 s (1.0 to 1.4) | 8 failed, longest 5.9 s | None failed, longest 0.1 s |
| The same with 100,000 formulas | 5.3 s (4.6 to 8.3), 2 of 5 timed out | 2.9 s (2.7 to 3.5) | 6 failed, longest 4.2 s | None failed, longest 0.1 s |

- Before, about 3 of the 5 s at 311 MB went into looking for formulas without a stored
  result, twice, with the workbook locked. SQLite needed 2 s for the copy itself. A source
  that is known to have no formula, and that no array can reach, needs no search now.
  With formulas the search still takes about 1.7 s. It locks the workbook for 20,000 cells
  at a time.
- *Formulas that could fill other cells.* With 1,000 formulas such as `=LET(x,B2,x*2)` in the 311 MB
  workbook, the time until the copy was there is 2.7 to 3.2 s, and was 4.8 to 7.5 s before, when 2 of 4 queries
  timed out. The longest wait for the lock is 0.01 s, and was 2.1 to 3.5 s. With 20,000 of them in 73 MB the copy
  is there after 1.5 s. Before, every query timed out. Calculating them takes about 4 minutes, as before.
- After, the median edit took 0.02 to 0.04 s during a copy, and 0.01 s without one. In
  another run with 120 edits the longest wait for the lock was 0.07 s, and one edit took 1.1 s.
  In 120 edits for which SQLite did not wait for the disk, none took longer than 0.05 s. So a rare
  slow edit waits for the disk, which is busy with the copy.
- *Edits all the time.* With an edit every 2 s, a view of the 311 MB workbook was read in 3 to 8 s. With
  one every second, it ended after about 5 s with the message that the workbook kept changing. At 75 MB it
  was always read. This depends on the computer: a read succeeds when a copy fits between two edits. While
  other work ran, 3 of 5 reads failed with an edit every 2 s.
- After a change by another program, DataHorizon validates the workbook. That takes 2 to 4 s
  with or without a copy, and edits wait for it.
- A program that never waits for a lock can be refused at its commit during a copy, as
  beside any other reader. With a timeout, the commit took 0.01 to 0.02 s beside such a copy.

**Stage 2 result.** Every view reads all columns of the same source, which is the
worst case. Times are for one operation.

| Operation | No view | 8 views, 8 columns | 64 views, 8 columns | 64 views, 254 columns |
| --- | --- | --- | --- | --- |
| Save the last view | | 0.02 s | 0.04 s | 0.45 s |
| One-cell edit | 0.01 to 0.05 s | 0.02 s | 0.02 s | 0.05 s |
| Insert a row, or undo it | 0.02 s | 0.01 s | 0.02 s | 0.05 s |
| Rename a used column | | 0.03 s | 0.08 s | 1.4 s |
| Undo the rename | | 0.02 s | 0.04 s | 0.31 s |
| Ask before deleting a used column | | 0.02 s | 0.06 s | 0.95 s |
| Check every view after opening | | 0.04 s | 0.08 s | 1.0 s |

Reading from another program, with 100,000 rows of eight columns:

| Query | Time |
| --- | --- |
| Total of a source | 1.8 s |
| The same total through a view that shows every column | 1.9 s |
| Totals by region, from the source | 5.7 s |
| The same from a view, and from a view on that view | 2.8 s, 2.5 s |

[Evidence](evidence/saved-views.json) comes from `tests/saved_view_benchmark.py`.
What it shows:

- Views do not make ordinary edits measurably slower, except very many very wide ones.
- A view costs no more to read than its SQL. The spread between runs is larger than
  the difference.
- The first limits hold. The slowest check takes 1.4 s of the 5 s that an edit may
  take. On a busy computer the same check took up to 2.9 s.
- An outside change is accepted by the next edit, which checks every view once more.
  If that takes too long, a view that reads what changed needs attention instead of
  returning something nobody checked.
- Inserting a row above 8,000 cells of a source took 0.5 s with its history entry. An
  ordinary structural edit has at most 10,000 cells, and larger ones ask first.

SQLite 3.31.1 and 3.50.4 returned the same rows for 8,590 random statements that a view
accepts. The only differences were in statements with `LIMIT` whose `ORDER BY` did not
decide the order. A committed test repeats this with fewer statements.

## 9. Delivery stages

Each stage is useful on its own.

| Stage | Delivers | Done when |
| --- | --- | --- |
| 1. Sources | Format v18, typed column, source views, sources in the existing SQL editor, benchmark | SQL results match the grid for every cell kind; an aggregate read from a second connection between invalidation and recalculation fails instead of returning a partial total, including after bulk edits, Undo and a crash; formatted blanks add no rows; `_errors` matches the errors in the grid; an array that spills into a source from outside makes external reads fail and managed totals include it; changing an excluded column leaves the row count unchanged; `SELECT *` works at 254 data columns and at the name limit with multibyte headers, under the service's SQL limits; reserved names are tested; internal tables stay private; upgrade, import and query costs are recorded |
| 2. Views and shape changes | Saved SQLite views, dependency tracking, the prompt, structural Undo for sources, structured errors for other clients, "needs attention" state | Every edit in section 5.2 has a test through GUI and REST; deleting a used column, repairing its views and undoing restores everything in one step; an edit over the history budget asks first; a rename that would change a view's meaning prompts; adding a shared column name never changes a saved join; `USING` keys count as used; adding an unrelated column to a structured table works with nested views, and a failure while recreating them restores everything; a broken view does not block other tables; the first view upgrades a workbook with no sources, directly and by converting a saved query, with rollback and reopen; a SQLite 3.31 build runs representative views and returns the same values for every operation in the matching list; the version examples in section 7.2 behave as described, including `12:34:56.1235` and `12:34:56.9999`; a full-width `SELECT *` view saves and reopens on a new connection, which reads it with a short `SELECT *` and still refuses oversized user SQL, and one over a size limit is refused without changing the existing definition; `json_valid(x, 1)`, `strftime('%F', d)` and other SQL outside the portable set are refused |
| 3. View grid | Read-only view tab, charts and export from views, new entry points | A view opens, refreshes, exports and charts without the SQL editor |
| 4. Wizard | Steps, join suggestions, repeat warnings, round trip with SQL | Wizard output reopens in the wizard unchanged; SQL that does not fit is never altered |

**Stage 1 as built.** These points differ from the sections above:

- Section 4.3 says that creating a source lists columns that outside tools can
  never read and leaves them out. The source includes them. Outside reads then
  fail with a message that names the column and the formula's cell, and the user
  can leave the column out.
- DataHorizon shows the number of errors after each query, counted in the columns
  that the query used. It does not show a count beside each source.
- A new column that does not fit is left out with a notice. If an edit removes the
  range of a source that no view reads, the edit succeeds. The source needs
  attention and its queries say why.
- Creating a source from a range does not suggest a sheet table.
- Saved queries, chart sources and SQL changes cannot read a source. A chart can read a view
  over it since stage 3.
- Creating, changing or removing a source clears Undo. Other edits that can be
  undone record the source definition with the cells, so Undo and Redo restore
  column IDs and which columns are left out.
- Deleting the header row of a plain range makes the source need attention.
  Otherwise the first data row would become the column names, and totals would
  silently lose it. The user chooses the range again, or gives the defined name
  another range. Both accept the first row as the header. Saving the name with the
  same range does not. A sheet table already refuses this edit.
- Deleting every column that a source includes makes it need attention too. The
  columns that were left out are not brought back.
- A line break or tab in a header becomes a space, and a header is cut after 255
  characters. A header that is a formula gives the formula's text, because a
  column name must not change with a calculation. Sheet tables follow their own
  rule, which names such a column `Column3`.
- When a source is full, the columns it already has keep their place. A renamed
  header comes next, and a new column last.
- A source keeps its last known columns after it loses its range. A new range
  matches them by name, so a column keeps its ID and stays left out.
- A source on a plain range owns the defined name it created, and its definition
  records this. Choosing another range for the source moves that name, also after
  the source or the name was renamed. Renaming a source does not rename the name.
  Other sources on the name follow it, and the receipt says so. A source never
  changes a name it did not create, even one that has the SQL name of the source;
  the user gets an error that says what the name refers to. When a source is
  removed, its name stays and has no owner. A name such as `Q1` cannot be a defined name, so `_` is added.
- A query on formulas past the 140,000-formula limit can use 16,384 more results
  from memory. Beyond that it fails with `QUERY_LIMIT`.

**Stage 2 as built.** These points add to the sections above or differ from them:

- *One place in the desktop.* Every edit leaves the main window through one function, and
  large edits report through another. Both show the prompt, the notice and the question about
  Undo. No command has its own handling. Operation jobs, which run a prepared plan in
  batches, show the same prompt when a batch needs an answer, and then go on with it. After
  Cancel the job stays where it stopped. **Answer and resume…** asks again.
- *The prompt.* It has a status for each view and checks every choice at once. A chosen fix can
  be undone before saving. "Delete view" is offered when anything that the view reads goes
  away. Views that follow without a question are named below the list. "Edit view" opens a SQL
  editor that lists the columns after the change, and marks names that mean another column now.
- *Match by name.* "Match all by name" also takes views whose turn comes only when the view they
  read is fixed. It leaves fixes alone that the user chose before.
- *Follow new names.* The prompt names each old name with the new one in its place, because the user
  has to compare them. The keyboard starts on **Edit view**, not on this fix: the wrong answer would
  show other data under an old name. In the definition of the source, the columns keep their IDs by
  place. Until the user answers, the views treat them as columns that are gone. If the old names
  come back after another program replaced them, the views work again.
- *When the service stops during the prompt.* Text that was typed into a cell comes back after the
  restart as a recovered draft. The chosen fixes, and SQL that was typed and not used, are filled in
  when the user makes the edit again. A notice says so. The question about Undo keeps the text too.
- *Answers that come late.* A dialog can be closed while the service checks something for it. Its answer
  is dropped then, and closing the SQL editor during its check does not use the SQL.
- *Reading the list of views.* A read that fails because the service is busy is repeated a few times.
  After that, Issues says that the list is out of date.
- *Show, in the notice about attention,* starts with a view that can be repaired, not with one that only
  reads it.
- *A view that another program broke by moving columns.* **Check and save…** below the schema list
  opens the view and the dialog that saves it, with its columns. The SQL can stay the same. It is
  not offered for a view that only reads another one with a problem.
- *Cancel after typing.* The cell shows the stored input again. Other refused edits still bring
  the typed text back for correction.
- *A workbook that changed meanwhile.* Nothing is saved, and the user makes the edit again. The
  fixes are filled in and checked again, because the same edit can now mean other cells.
- *Where a name is used.* The schema list, the workbook dock, the Name manager and the options of
  an Excel table show it.
- *Column names in the file.* A view is stored as `CREATE VIEW name(columns) AS ...`, so
  its column names do not depend on the reader.
- *Star.* `SELECT *` over a source includes `_row` and `_errors`. When a star repeats a
  name, the second column gets a number, such as `_row2`. Two columns that the user
  gives the same name are refused. So is a star over a subquery that has two columns of
  the same name, because SQL cannot name the second one.
- *Refused as well.* `HAVING` without `GROUP BY` needs SQLite 3.39. SQLite 3.31 does not
  accept an aggregate that is only in `ORDER BY` or in a window function, unless the
  `SELECT` groups rows or shows another aggregate. `printf('%,.2f')` gives other text there,
  so `,` is accepted only for whole numbers. Joins in parentheses, functions
  used as tables, and `main.` before a name are refused to keep the parser small.
  `LIMIT` without `ORDER BY` gives a warning.
- *Size of a view.* A view reads at most 256 tables, counting everything inside a view or
  `WITH` query each time it is used. SQLite compiles that many quickly. The other
  first limits stay: 64 views, 8 levels.
- *New SQL and the lock.* SQL that the service has not seen, also in a fix, compiles
  before the operation takes the workbook. Only saved SQL compiles while the workbook
  is held.
- *Which columns a view uses.* The service finds them with its own parser. It then gives
  all other columns another name at once, and SQLite must compile the same program.
- *What is compiled for a check.* A view that reads a view is compiled with the whole
  inner view. A view that the user just changed counts as a table with its columns.
- *Clearing a header.* A cleared column counts as another column for views, so it asks.
  Its new name is `Column3`. A sheet table keeps its own column names, so clearing
  or typing over its header cell changes nothing there. Rename the table's column.
- *Names past the limit.* A source asks when a renamed column no longer fits, also when no
  view uses it. One `leave_out` covers all such columns of a source.
- *Structured tables.* Adding, renaming, deleting or converting a column, and dropping a
  table, use the same check and the same review. Changing the type of a column asks
  when a view compiles differently. These edits still clear Undo. A saved query still
  blocks them with `DEPENDENCY_BLOCKED`.
- *Names of tables, sources and views.* A new name is followed in every view.
- *Undo.* Edits of rows, columns, the sheet name and the sheet itself can be undone when a
  source reads that sheet, and so can changes of a defined name that a source uses.
  The entry holds every changed row of sheets, metadata, definitions and attachments,
  and the cells. Undo does not check the cells that it puts back against data validation,
  because a rule can be newer than they are. Other structural edits clear the history as before. So does saving,
  deleting or restoring a view. Fixes that are part of an edit are undone with it.
- *Handlers.* Undo and Redo of such an edit call `on_structure` once, after the change, with
  the action `undo` or `redo`. A view that follows another edit raises no event.
  Handlers run before the check, so their own edits are checked too, and they
  run again when the edit is submitted with its fixes.
- *Refusals.* An edit that needs fixes or a confirmation leaves no receipt. The answer may
  use the same operation ID.
- *Outside changes.* The service looks at them when it opens or refreshes the file and
  shows the result. The first edit after that stores it: new names are followed, a
  view that cannot follow gets its problem, and the receipt lists both. Undo does not
  bring these back. A view with a problem always fails with it in every program. It
  recovers by itself when every name in its SQL means its old column again. It does not
  when a name that it uses went to another column. Then the user saves it again.
- *Altered views.* A changed or missing SQLite view stays as it is until the user restores
  it, or until its definition changes. Then it is written again and the receipt
  says so. Queries in DataHorizon do not run it or anything that reads it.
- *Converting a saved query* deletes the query. Charts that read it then read the view.
- *Not possible.* Saved queries, SQL changes and `ctx.sql` in Python cannot read a
  view. Queries in the SQL editor, REST, the SDK and the CLI can. The number of
  errors is shown after a query, as for sources, not beside a view.

**Stage 3 as built.** These points add to section 6 or decide what it leaves open:

- *Reading a view.* `POST /queries/jobs` takes `view` and `sort` instead of `sql`. It uses the
  same private copy, the same file on disk and the same limits as a query: 100,000 rows,
  1,000,000 values, 64 MiB, 60 s. SQL and one view can be read at the same time. The rows of
  up to eight views are kept, each for 5 minutes after the last look. The desktop reads a view
  again when its rows are no longer kept.
- *Out of date.* The state of the workbook changes with every edit, so it cannot decide this. Every
  commit gives a new mark to each table and source whose values it can have changed. A read
  remembers the marks and the definitions of everything below the view. The answer to every
  look at the rows has `freshness`: `current`, `checking` or `out_of_date`. The text `out_of_date` says why, and is
  `null` only for current rows. The desktop decides nothing.
  - For cells, the rows and included columns of the source count. A changed format does not.
  - Formula results use the index with which calculation finds what to calculate again. That works
    when every result of the source was stored before the edit. Otherwise, and for names, sheet
    tables, hidden rows and whole sheets, every source with a formula gets a new mark.
  - An array fills cells that no formula names, and only calculation knows its size. When it does, it gives a
    new mark to each source that the array reaches, directly or through other formulas. Until every array has its
    size, nobody knows whether the rows of a view with formula results are current. This is `checking`, and not "out of
    date" (owner decision, December 2026). It becomes one of the other two states by itself. The text in `out_of_date` stays
    filled meanwhile, so that a client that knows only that field never takes the rows for current. A change that is
    known already counts as out of date at once. A read of a view or of SQL over sources waits for the arrays. An
    export waits up to 2 seconds, and is then refused with `CALCULATION_PENDING`.
  - The desktop says `checking` in the line below the rows at once. Only when it lasts longer than about half a second, a calm
    line above the rows says "Checking whether these rows are current…". It has no warning color and no **Refresh**. Copying works
    meanwhile. An export reads the view again first, as for rows that are out of date.
  - When the service does not answer, or reading the view again fails, the tab says that it is not known whether the rows are current.
  - Results that are not stored, such as `NOW()`, change with every edit and every recalculation.
  - A change by another program marks everything.
  - The marks are in memory. A failed commit puts the earlier ones back. After a restart nothing
    counts as current. The tab in front reads the view again and goes on asking every two seconds. A copy or an
    export that waited for the old service ends with a message in Issues.
- *An edit during a read.* Until the copy is there, the read starts again from the new data, at most five times. After it, the
  rows are shown with the note.
- *Rows that are out of date* stay on the screen, with the note and **Refresh**. They can be scrolled
  and copied. They cannot be exported: the desktop reads the view again first, and the service
  refuses with `STALE_RESULT`.
- *Sorting* reads the view again. The order is the order of SQLite: empty cells, numbers, text.
- *The tab.* The tabs of views are a second tab bar beside the sheet tabs. All code that knows
  sheet tabs keeps working with sheets only. A tab that is opened again is read again if it is out of
  date. Going to an open tab only shows the note.
- *The sheet behind the tab.* It is covered in the same way as by the table workbench: its menus,
  bars, fields and shortcuts are off, and the window refuses to send any operation on cells, also Undo.
  The keys that edit a sheet show why nothing happens. **File > Export** saves the view. The bar with the filter
  of the sheet is hidden too. Text that was typed for a chart is saved before the view appears. If the service
  refuses it, the sheet stays, with the reason beside the field.
- *A narrow tab* shows its commands as icons with tooltips, so that every command stays visible and can be reached with Tab.
- *Open tabs are not remembered* when the workbook closes. A view can take seconds to read, and
  opening a workbook should not wait for that. They stay open when the service restarts.
- *Charts* read a view by its ID and a column by its name, for each picture again, like a saved query. A view that is
  deleted, or loses the column, does not change the chart. The chart shows the reason, and works again when the
  view or the column is back, so Undo needs no rule of its own.
- *A renamed column of a view* is followed by its charts when the old name is gone, the new name is new, and
  SQLite compiles the old and the new SQL to the same program. So only the label changed. In
  every other case the chart says that the column is gone.
- *Before an edit*, the dialog that saves a view, the question before it is deleted, and each fix in the prompt
  name the charts that would lose what they show. They do not stop the edit, as for tables and saved queries.
  The receipt lists them in `broken_charts`.
- *A sheet that shows a sorted or filtered list* takes no chart. The dialog says so.
- *A suggested chart* looks at the first 1,000 rows, because a view declares no types.
- *Spreadsheet export.* XLSX and ODS cannot hold these views. The export of a workbook names the views and
  the charts that it leaves out (`view_source`). It does not write the values of views, because
  that would add sheets nobody asked for. The export from the tab, REST, the SDK or the CLI writes the values of one view, and its report says
  that the definition is not in the file and how many errors were left empty.
- *Export limits.* An export has at most 10,000 values and 4 MiB, like every relational export. A
  larger view is refused with that reason, never cut.
- *New view* opened the SQL editor in this stage, and opens the wizard since stage 4.
- *Query this range* uses the source that already reads the range or table, and only creates one if there is
  none. In a read-only workbook it works with an existing source.

**Stage 4 as built, the service part.** These points decide what section 6 leaves open. The module is `view_steps.py`,
with `view_joins.py` for the joins:

- *Steps and SQL.* `POST /views/steps` returns the steps of SQL, or the SQL of steps. It saves nothing and never changes
  the text. Only the SQL is stored. The steps are worked out again each time.
- *The steps* are data (each table, source or view with a short name), joins, columns, filters, summarize and sort, with
  "show equal rows once" and "show only the first rows". Every client gets them in one form. Reading the SQL that
  they give returns the same steps, and writing those returns the same text.
- *What fits:*

| Part | Fits | Does not fit |
| --- | --- | --- |
| Data | Tables, sources and views, also the same one twice | `SELECT` in `FROM`, `WITH`, `VALUES`, no `FROM` |
| Joins | `JOIN` and `LEFT JOIN` on one or more equal columns, with `ON` or `USING` | A comma or `JOIN` without a condition, `CROSS JOIN`, any other condition in `ON` |
| Columns | Any column, `*`, a total, any expression without `SELECT` or window function; `DISTINCT` | Window functions, subqueries |
| Filters | Every condition, with `AND`, `OR` and `NOT` at any depth | Subqueries, comparing several values at once |
| Summarize | `GROUP BY` any expression, a position or the name of a result; `HAVING` | |
| Sort | Results by name or position, any expression, `NULLS FIRST` and `LAST`; `LIMIT` with a whole number | `OFFSET`, a calculated `LIMIT`, sorting by a constant |
| Whole | One `SELECT` | `UNION`, `INTERSECT`, `EXCEPT` |

- *Expressions.* A column, a text, a number and the totals `sum`, `avg`, `min`, `max` and `count` have a form of their
  own. So have the usual tests, such as `BETWEEN`, `IN`, `IS NULL`, and "contains", "starts with" and "ends with" for the `LIKE`
  that looks for a text. Everything else is an expression with its text: `CASE`, dates, `group_concat()`, a total with `FILTER`. In
  the steps it names each column with its short name, so it keeps its meaning when the user adds more data. The SQL
  of a view with one table shows the plain names.
- *Certainty.* SQL fits only when SQLite compiles it and its rewritten form to the same program, over the real tables,
  sources and views, and the names of the result are the same. In a random test, that refused about 0.5% of the statements that
  passed every other rule. The answer then says that DataHorizon is not sure.
- *What a rewrite loses.* The answer says whether the text has comments, a `*`, or only another layout. The desktop
  can say so before the user changes a step.
- *What does not fit* is a list. Each entry has a sentence and its place in the text.
- *Names.* A column without a name in the steps gets one: that of the column, `Sum of Total`, or `Column3`. A number makes it
  unique, and also follows `True` and `False`, which a table can have as names and a view cannot. Steps without
  columns give every column except `_row`, `_errors` and `_dh_row_id`. The key of a join comes once.
- *`TRUE` and `FALSE` in steps* are the values. When a table with a column of that name is in the data, SQL reads the word as that
  column. Steps with the word are refused then, and the message says to write `1`, or the column with its table. So added data never changes
  what a condition means.
- *Totals.* The answer says which columns hold a total (`totals`), also inside a calculation, and whether a total changes when rows come
  twice (`counts_rows`). `min()`, `max()` and totals of different values do not.
- *Text* with half of a surrogate pair is refused with its place. JSON can hold it, and SQLite cannot.
- *Neither grouped nor summarized.* SQLite shows the value of any one row of the group for such a column. The answer warns
  about it. There is no warning when the only total is one `min()` or `max()`, because then SQLite takes that row.
- *The preview* is a query job with `preview`. It returns at most 100 rows and stops SQLite after them. It does not use
  `/views/preview`, which checks a definition and reads no rows. A new preview ends the earlier one. The results
  of the SQL editor stay as they are.
- *One copy.* The preview and the joins share one private copy of the workbook, as long as nothing changes. It is deleted
  one minute after its last use. So only the first request after an edit pays for the copy.
- *Suggestions* come from relationships between structured tables, then from columns with the same name of which at least one
  of the first 1,000 values is on the other side. The reason has the numbers. Guesses come last.
- *Guesses* are keys with different names, such as `Orders.CustomerId` and `Customers.Id`. Small whole numbers match almost anything, so the
  names and the values must both speak for it. One column names the other table with a word for a key, such as `CustomerId` or `customer_no`.
  The other one is the key of its own table: `Id`, `No`, `Key`, `Code` and the like, or `CustomerNo` in `Customers`.
  The key has no value twice, and at least half of the first 1,000 values that are not empty are in it. The new table can be on either side.
  The wizard writes "Guess" instead of "Suggestion", and the reason has the names and the numbers.
- *Names that only look like a reference.* The name of the table without a word for a key (`Customer`) counts only when all compared values are
  text. Numbers there are often an amount (`Price`), a place in an order (`Order`), a percentage, or `TRUE`. `Orders No` and `Orders #` say how many orders there are.
  `Code` is a word of its own in `CustomerCode` and `customer_code`, and not in `Barcode`.
- *The comparison is that of the join.* SQLite joins the first values with the whole key, with the sides in the same places as in the view. A guess is made only when
  none of these values finds two rows. So "all values are different" also holds for `1` beside the text `01`, and for columns that ignore the case.
- *One guess for a reference.* A column has at most one guess for each other table: the key with the most matches, and of equal ones the key that is called like
  it, so `RoomNo` finds `Number` before `Id`. It has none when a relationship or a column with the same name already connects it with that table.
- *Limits of a guess.* The table must be called like the column. Case, spaces and underscores do not count, and neither does the regular English
  plural (`Customers`, `Categories`, `Boxes`). `PersonId` does not find `People`, and `BuyerId` does not find `Customers`. `StatusNo` does not find a table `Status`,
  because it looks like a plural. `HouseNumber` finds `Houses.Id`, although it is mostly part of an address. At most 12 pairs are compared for guesses, and
  12 for equal names. The tables before the new one share them, so that the first one does not use them all. The answer does not say when pairs are left out.
- *No time.* After 10 seconds the answer has what was compared until then, and `timed_out`. The wizard then says that it had no time to compare all columns,
  also beside suggestions. A guess that was not compared is never shown.
- *Columns that cannot be read*, such as a calculation in a view that fails for one row, are left out. The other columns are then compared one by one.
- *No suggestion for row numbers.* `Orders(Id, CustomerId)` and `Customers(Id, Name)` share only `Id`, and nearly every value of one is in the
  other. That join means nothing. So a column with a general name (`Id`, `No`, `Key`, `Row ID` and the like) is not suggested when it has
  unique whole numbers on both sides. A name such as `CustomerId` says what it counts, so it is. Two tables that really have the same IDs
  can be joined by hand, or through a relationship.
- *Repeat warnings.* SQLite joins the distinct keys of both sides with the comparison of the view. So empty keys, errors,
  numbers against text, and collations count as in the view. The numbers belong to the data before any filter, because a
  filter can only remove rows. A right side with repeated keys always gives a warning. A repeated left side is normal,
  such as several sales of one customer, and gives one only when a total uses the right side and counts repeated rows. When no total of the view
  does, the warning says that rows repeat, and nothing about totals.
- *Numbers against text* get a warning when both sides have the same text, such as `101` and `'101'`. A structured
  table with a text column converts numbers, so there they match and nothing is said.
- *Not known.* A check has 10 seconds. After that its answer is that DataHorizon does not know. It is never "fine".
- *Build on this result.* The client saves the hand-written SQL as a view first, and then asks for steps with
  that view as data. A hidden view, or a view without a name, would be something in the file that the user never sees.
- *A star next to a result of the same name.* `SELECT *, 'x' AS Qty ... ORDER BY Qty` sorted by another column once the
  star was replaced. This was possible since stage 2. SQLite now compares both forms, and such SQL is refused.

Times in seconds, one run each, in a workbook without formulas on the computer of section 8. A source has eight columns:

| Request | 10,000 rows | 100,000 rows |
| --- | --- | --- |
| Steps to SQL, or SQL to steps | 0.02 | 0.02 |
| First preview after an edit: join and total | 0.30 | 5.2 |
| The same preview again | 0.16 | 1.7 |
| Preview of plain rows | 0.13 | 1.1 |
| Check a join with 1,000 rows | 0.16 | 1.6 |
| Check a join of two sources of this size | 0.41 | 4.3 |
| Suggestions with 1,000 other rows, one of them a guess | 0.21 | 1.9 |
| Suggestions for two sources that share eight names | 0.36 | 4.3 |
| Suggestions with a guess whose key has this many rows | 0.37 | 4.7 |
| Cancel | 0.01 | 0.01 |

The times for 100,000 rows varied by up to a factor of two between runs. The two rows with a guess are the middle of three runs. Without the
guess the same requests took 0.17 and 1.4 seconds, and 0.18 and 1.8 seconds, because a guess reads both tables once more.

**Stage 4 as built, the desktop part.** The dialog is `viewwizard.cpp`, its steps are in `wizardsteps.cpp`:

- *One window for both.* The wizard and the SQL of section 6 are one dialog. The switch at the top changes which part can be edited. The
  text is one editor, so it is never copied between two places. New view, Query this range, **Edit view** and **Open in wizard** in the
  SQL editor all open it. The dialog that repairs a view after a change of columns keeps its own SQL editor. So does the page
  Tables & SQL, for queries that are not views.
- *The dialog blocks the window behind it*, so no command can act on the sheet meanwhile. Other clients can still change the workbook.
- *No SQL in the desktop.* The wizard keeps the steps in the form of the service, and sends all of them with each change. It adds two marks
  of its own: a value without a column, and a value without text. Such unfinished parts are left out of what is sent, and each says what
  is missing. A page that the user is typing on keeps its fields. The form that the service gives the steps is taken over when the user leaves it.
- *Start.* The first data shows its rows and all usual columns at once. A second table opens the step Join. As long as the user has not
  chosen the columns, the columns of added data are shown too. The wizard compares the columns with those that the service would choose: a column that
  was hidden, moved or named by the user counts as a choice. The first column to group by turns the view into one row for each group with the number of
  rows, because the other columns would only show the value of any one row.
- *Names while they are typed.* A name can be that of another column for a moment, or empty. So the draft gives each column a number, and
  a step that sorts by it has the number too. The names and numbers are the same again when the service answers.
- *Names that DataHorizon made* are made again when the column shows something else. A name that the user typed stays. SQL that was
  opened does not say who made a name. There, a name counts as made when it is the one that DataHorizon would give, such as `Sum of Total`, `Column3`, or
  `Region2` beside `Region`. Another calculation in place of a calculation keeps `Column3`.
- *SQL that a person wrote* is shown until a step changes. If that loses comments or a `*`, a question comes first. **Undo** brings the text
  back as it was, also when it was typed. For the layout alone there is only a line above the text. A no-break space or
  another line end in stored SQL is kept, although the editor of Qt shows something else.
- *SQL that does not fit* opens as SQL. The places are marked in the text, and the reasons stand above it. **Build on this result** saves it as a view with the usual
  dialog, says that this view stays, and starts a new view that reads it. An unchanged view is not saved again.
- *Order of messages.* A problem stands beside its field. If another step has it, the line above the buttons names that step, and an
  exclamation mark stands in the list of steps. **Save view** goes to the first part that is not finished.
- *A total inside a calculation*, such as `round(sum(Total), 2)`, counts as a total for the warnings and when groups change. It is edited in the step Columns. Summarize
  lists only plain totals.
- *Joins.* A warning about repeated rows stands at the join, and beside the totals in Summarize and Columns when the view has any. It is
  removed as soon as the join or the totals change, until the service has looked again. If a check fails, the wizard says that it is not known.
- *Preview.* Rows are only shown in black when they were read for the present query and the present state of the workbook. Otherwise they are grey, with
  a sentence that says so. A preview starts a quarter of a second after the last change. Answers about earlier queries are dropped. The columns have the
  names that they get in the view, also when the SQL gives two of them the same one.
- *Edits of others.* While the wizard is visible and reads nothing, it asks every two seconds for the state of the workbook
  (`calculation/status`). That copies nothing and runs no query. Another state means that someone edited the workbook: the rows turn grey and are read again. The
  old ones stay until the new ones are there, so the selection, the keyboard and the layout do not change. Volatile
  results such as `NOW()` have no new state, so nothing is read again for them. When someone edits all the time, the wizard reads the workbook at most every two seconds, and rests twice as
  long as the last read of the rows took before it reads them again.
- *Nothing is lost.* After an edit elsewhere the wizard reads the workbook again and goes on. If the view or the saved query was changed there, the user's text
  stays, also when it came from the SQL editor and nobody has changed it since. A line says that saving replaces the change. It stays until that is no longer true, and the
  dialog that saves repeats it. Without changes of the user, the wizard shows the new text. If the view was deleted, saving makes a new view. If the service stops, the dialog stays, offers to restart it, and
  goes on with the workbook that is open again. Closing with changes asks first.
- *Saving* uses the dialog of stage 2, and the same prompt and question about Undo. After Cancel the wizard is there again.
- *A saved query with changed SQL.* `view_save` now takes `sql` together with `query`. The view gets the changed SQL and replaces the
  query. The check names the charts of the query that would lose a column. The wizard sends the digest of the definition that it has shown or
  reported to the user. If the service refuses it, the wizard reads the query again and says what happened, and the user can save again.
- *Read-only workbooks.* Edit view and Query this range open the wizard. Everything but saving works, and a line says why. New view is off, because
  it could not be saved.
- *Fixed values.* `5` is a number and `'5` a text, as in a cell. Dates are ISO text. Conditions that compare a list with columns can be seen
  and kept, and changed only in SQL.
- *A narrow window* breaks the fields of a line into two lines. The page of a step scrolls.

## 10. Settled in review

1. **Growing ranges.** Creating a source from a range suggests making it a sheet
   table. A fixed range stays available.
2. **Views created by outside tools.** DataHorizon keeps rejecting unknown schema
   objects. Adopting them would be a separate, reviewed operation.
3. **Saved queries.** A saved query without parameters can be converted to a
   view. The original stays until the conversion succeeds.

## 11. Open question

**Import slowdown budget.** Stage 1 measured 11 to 21% on applying an import and
about 2% on the whole import, only in workbooks that have a source. The owner
still has to accept this or set a lower limit. The typed column could be dropped
in favor of slower reads.
