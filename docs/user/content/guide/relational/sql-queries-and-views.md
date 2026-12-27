Use **Run / Refresh** to read a structured table or **Run as Change…** to [review and apply a SQL change](#changing-records-with-sql). Both work in the **Read-only SQL** tab of **Tables & SQL**.

Run read-only SQLite `SELECT` queries, including CTEs (`WITH`), joins, aggregates, window functions, and typed named parameters, over the structured tables and [sheet sources](#querying-sheet-data) in a workbook. Each query runs as a cancellable background job on a private snapshot of the workbook, so a long query doesn't block edits and never sees an uncommitted change.

DataHorizon makes that copy first. In a large workbook it takes a few seconds, and you can go on editing. An edit during the copy ends a query, which you then run again. A view starts again by itself, up to five times. The copy may take 10 seconds, plus one second for each 10 MB of the file. If that isn't enough, the message says so: close other programs that use the disk, or make the workbook smaller.

> [!IMPORTANT]
> **A query reads structured tables, sheet sources and saved views.** It can use the [structured tables](@root/guide/relational/structured-tables.html) registered in the workbook (their columns and the `_dh_row_id` record ID) and any sheet range or Excel sheet table that you have given a name in SQL. It can't read other cells or DataHorizon's internal tables. Referring to anything else fails with `SQL_DENIED`.

> [!TIP]
> **New to views?** Start with [Join Sheets & Build Live Views](@root/guide/relational/join-sheets-and-build-views.html). It shows the most common tasks step by step, with pictures. This page is the reference.

## Querying Sheet Data

You can query ordinary sheet data without copying it. Give the range a name in SQL, and queries read the sheet as it is now. This is called a **source**.

1. Select the data, including the row of column names. For an Excel sheet table, select any cell in it.
2. Choose **Data → Query this range…**, or the same command in the context menu of the cells. Enter a **Name in SQL**, and choose **OK**. Creating a source clears Undo.
3. The [view wizard](#making-a-view-with-the-wizard) opens with this data and shows its first rows. Go on in steps, or choose **SQL** and write the query. You can also close it and use the name in **Tables & SQL → Read-only SQL**.

If the range or table already has a name in SQL, step 2 asks nothing and opens the wizard.

```sql
SELECT Region, SUM(Total) AS Revenue FROM Sales GROUP BY Region ORDER BY Revenue DESC
```

Sources appear in the schema list with **(sheet)** after the name. You can join them to each other and to structured tables. To remove one, right-click it there and choose **Stop querying…**. The sheet data stays.

| Topic | What a source does |
| --- | --- |
| Column names | Come from the first row, or from the sheet table. An empty name becomes `Column3`. A repeated name gets a number, such as `Total2`. So does a column called `True` or `False`, which SQLite can't use as a name in a view: write `True2`. A query that uses `"True"` for it is refused, and the message says what to write. A line break becomes a space. A name longer than 255 characters is cut off. If a formula makes the name, the column is called by the formula's text, such as `="Q"&1`, so type the name instead. |
| Edits | New values, renamed columns, and inserted or deleted rows and columns show up the next time you run a query. Undo also restores the columns of the source. A column inserted into a full source is left out, and the receipt says so. |
| New rows | A sheet table grows as you add rows to it. A plain range grows only when you insert rows inside it. |
| Formulas | Return their results. A query waits up to 30 seconds for them, then fails with `CALCULATION_PENDING`. A workbook with very many formulas, such as 150,000, can need longer after an edit. Run the query again then. |
| Errors | An error such as `#N/A` reads as `NULL`, so `SUM` skips it. After a query, the status line shows how many cells in the columns you used hold an error. The extra column `_errors` counts the errors in each row. Use `SELECT SUM(Total), SUM(_errors) FROM Sales` to see whether a total left something out. |
| Dates and text | Dates are ISO text such as `2026-11-05`. Text that looks like a number is a number, unless the cell is stored as text. |
| Row number | `_row` is the current sheet row. It changes when rows move, so don't use it as an ID. |
| Hidden rows | Are included, also when a filter hides them. |
| Limits | 64 sources in a workbook, 254 columns in a source, and 65,536 bytes of column names. DataHorizon stores the results of 140,000 formulas in a workbook. A query can read 16,384 more, and fails with `QUERY_LIMIT` beyond that. |

If you delete the range, the defined name or the sheet table behind a source, its queries fail with `SOURCE_BROKEN` and say what is missing. The same happens if you delete the row with the column names or every column that the source includes. DataHorizon doesn't take the first row of data as the new column names, because your totals would then miss that row.

The desktop shows a notice when a source needs attention, with a **Show…** button. To give a source another range:

1. Choose **Data → Change range of SQL source…**, or select the source in the schema list and choose **Actions for selected name… → Change range…**.
2. Type the range, or choose **Use selection**. The first row holds the column names.
3. Choose **Change range**. If DataHorizon refuses the range, the dialog comes back with the reason.

You can also point the source to another range with `sources save Sales --reference 'Sheet1!A1:D9'` in the CLI or `save_source(source="Sales", reference="Sheet1!A1:D9")` in the SDK, or remove it. If the source has a defined name, you can also give that name another range under **Data → Name manager…**. This works after you deleted the row with the column names too: the first row of the new range then holds them. Columns that have the same names stay the same columns, and the ones you left out stay left out. The order of the columns doesn't matter.

A source on a plain range creates a defined name, normally with the same name as the source. `Q1` and `TRUE` can't be defined names, so there it adds `_`. If you move the source to another range, this name moves too, and formulas and other sources that use it follow. This also works after you rename the source. The name keeps its own name.

A source never changes a name that you made. If your name already has the source's SQL name and refers to another range, moving the source fails with `NAME_DUPLICATE`, and the message says what to do. If you remove a source, the name it created stays and counts as yours from then on. You can create the source again under that name for the same range.

> [!NOTE]
> A saved query or a [SQL change](#changing-records-with-sql) can't read a source. Run the query without saving it, or save it as a [view](#saved-views). The first source upgrades the workbook to native format 18, which earlier DataHorizon versions can't open.

Other programs can read a source too. See [Reading Sheet Data by Name](@root/guide/interop/direct-sqlite-access.html#reading-sheet-data-by-name).

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=source-sdk -->
```python
import time
from datahorizon.client import LocalService

rows = [["Region", "Qty", "Price", "Total"], ["West", "10", "2.5", "=B2*C2"], ["East", "4", "30", "=B3*C3"]]
cells = [{"row": r, "col": c, "source": source, "kind": "auto"}
         for r, row in enumerate(rows, 1) for c, source in enumerate(row, 1)]

with LocalService() as client, client.open("sales-sdk.dhwb", create=True) as book:
    book.apply("edit", "Sheet1", cells=cells)
    book.save_source("Sales", "Sheet1!A1:D3")
    print([column["name"] for column in book.sources()[0]["columns"]])

    job = book.run_query("SELECT Region, SUM(Total) AS Revenue FROM Sales GROUP BY Region ORDER BY Region")
    while job["status"] == "running":
        time.sleep(0.05)
        job = book.query(job["job_id"])
    page = book.query(job["job_id"], "page")
    print([row["values"] for row in page["rows"]])
    book.query(job["job_id"], "release")
```
=== CLI
<!-- doc-test: group=source-cli -->
```sh
export PYTHONPATH=service
python3 -m datahorizon.cli sales-cli.dhwb create
python3 -m datahorizon.cli sales-cli.dhwb set A1 Region
python3 -m datahorizon.cli sales-cli.dhwb set B1 Qty
python3 -m datahorizon.cli sales-cli.dhwb set A2 West
python3 -m datahorizon.cli sales-cli.dhwb set B2 10
python3 -m datahorizon.cli sales-cli.dhwb sources save --name Sales --reference 'Sheet1!A1:B2'
python3 -m datahorizon.cli sales-cli.dhwb sources read
printf '{"sql":"SELECT Region, Qty FROM Sales"}' \
  | python3 -m datahorizon.cli sales-cli.dhwb query run
```
:::

## Running a Query in the Desktop App

![The Read-only SQL tab with the schema list, a query that joins two sheets, and its result](@root/assets/img/view-sql-editor.png)

1. Open the **Tables & SQL** workbench and switch to the **Read-only SQL** tab.
2. Write one `SELECT` or `WITH … SELECT` statement. Double-click a table or column in the **SQL schema — double-click to insert** tree to insert its name at the cursor.

```sql
SELECT
    c.Name,
    c.Region,
    COUNT(o.OrderId) AS OrderCount,
    ROUND(SUM(o.Amount), 2) AS TotalRevenue
FROM Customers c
JOIN Orders o ON o.CustomerId = c.CustomerId
WHERE o.OrderDate >= :since_date
GROUP BY c.Name, c.Region
ORDER BY TotalRevenue DESC
```

3. Declare each named parameter in the parameter table: **Name after colon** (`since_date`), **Type** (`date`), and whether it **Allow NULL**. Use **Add parameter** and **Remove parameter** to change the list.
4. Click **Run / Refresh**, or press <kbd>Ctrl+Enter</kbd> (<kbd>⌘Return</kbd> on macOS). Enter the parameter values in **Review bound SQL parameters** (for example `2026-11-01`). Values are bound separately from the SQL text: numbers use dot decimals, dates and times use ISO text, and `NULL` is explicit.
5. Page through the result with **Previous page** and **Next page**.

The result is a read-only, frozen copy. Column aliases don't imply a type, duplicate column labels are kept in order, and integers too large for a double are returned exactly as tagged decimal text.

| Control | What it does |
| --- | --- |
| **Displayed columns…** | Chooses which result columns the grid shows. |
| **Copy selected values** | Copies the selected result values. |
| **Export complete result…** | Exports the whole result to CSV, XLSX, or ODS, independent of the page shown. |
| **Cancel / Discard result** | Cancels a running query or discards the finished result. |
| **Refresh stored data** | Reloads stored data after an external change. Run the query again to see it. |

The tables use the Customers & Orders example from [Structured Tables & Records](@root/guide/relational/structured-tables.html).

## Changing Records with SQL

In the [Customers & Orders example](#sdk-cli-examples), order 3 has an amount of 125. To correct that amount in the desktop app, open the workbook for editing and enter this statement in **Tables & SQL → Read-only SQL**. Remove unused parameter declarations first.

```sql
UPDATE Orders SET Amount = 130 WHERE OrderId = 3 RETURNING OrderId, Amount
```

1. Choose **Run as Change…**. Check that the preview shows one updated row and that the amount changes from 125 to 130. **Cancel** leaves the workbook unchanged.
2. Choose **Apply Change**. The result grid shows order 3 and its new amount. Use **Undo** in the same session to restore 125.

The preview rolls back the statement and skips Python rules. Apply runs the statement and applicable rules in one transaction. A failing required rule rolls back the change. If the data or statement changed since review, refresh and preview again.

You can apply one `INSERT` with an explicit column list, `UPDATE` or `DELETE` to a registered structured table. Supported forms include `WITH`, `INSERT … SELECT`, `ON CONFLICT DO UPDATE` or `DO NOTHING`, and `INSERT OR REPLACE` or `UPDATE OR REPLACE`. Use the table editor for schema changes. Record IDs are read-only. DataHorizon owns the transaction.

The service captures up to 10,000 row changes and 4 MiB before combining repeated changes. Exceeding either limit rolls back the statement. `RETURNING` output has separate limits of 256 columns, 1,000 rows and 1 MiB. Check `returning.truncated` in the receipt. The number of rows shown can be smaller than the number changed.

## Query Rules and Limits

| Rule | Detail |
| --- | --- |
| Statement | One `SELECT`, or `WITH … SELECT`. Anything else fails with `SQL_DENIED`. |
| Writes | Use [Run as Change…](#changing-records-with-sql) for changes. Saved definitions and query jobs only read data. |
| Parameters | `:name` only (ASCII letters, digits, and underscores, starting with a letter). `?`, `@name`, and `$name` are rejected. At most 64 parameters. Each one is declared with a type, and every declared parameter needs a value. |
| SQL size | At most 64 KiB (65,536 bytes) of UTF-8. |
| Functions | An allowlist: core scalar and aggregate functions (`abs`, `coalesce`, `count`, `ifnull`, `iif`, `instr`, `length`, `lower`, `upper`, `max`, `min`, `round`, `substr`, `sum`, `total`, `trim`, `replace`, `printf`/`format`, `hex`, `unhex`, `typeof`, …), date and time functions (`date`, `time`, `datetime`, `julianday`, `strftime`, `unixepoch`, `timediff`), JSON functions (`json`, `json_extract`, `json_object`, `json_array`, `json_group_array`, …), and window functions (`row_number`, `rank`, `dense_rank`, `lag`, `lead`, `first_value`, `ntile`, …). Other functions, including `random()` and `randomblob()`, fail with `SQL_DENIED`. |
| BLOB values | A result can't contain BLOB values (`QUERY_VALUE`). Convert them in SQL, for example with `hex()`. On Windows, this preview can report the failure as `QUERY_STORAGE_FAILED` instead. |
| Result size | At most 100,000 rows, 1,000,000 values, and 64 MiB of result storage (`QUERY_LIMIT`). Text values are at most 64 KiB each. |
| Time | A query may run for up to 60 seconds. A finished result is kept for 5 minutes, then released. |

## Saved Query Definitions

A **saved query definition** stores SQL, its parameter declarations, optional default values, its table dependencies, and its result column shape in the `.dhwb` workbook.

- **Save definition…** saves the current SQL under its existing name. **Save as…** saves it under a new name. In the dialog, enter the **Name** and choose the **Parameter defaults**: **Keep existing saved defaults**, **Store current invocation values as defaults**, or **Clear saved defaults**. Values you enter only to run a query are not stored unless you choose to store them.
- **Review native saved query** shows the complete definition before Apply. Saving doesn't run the SQL, and it clears Undo/Redo.
- **Delete saved definition…** removes the definition. Table data is not affected.
- Opening a saved query from the **Workbook** dock loads its definition **without** running it. Choose **Run / Refresh** to get fresh results.
- A saved query definition is not a SQLite `CREATE VIEW`. It is a DataHorizon definition with typed parameters, and its results are never stored as an editable table. A [saved view](#saved-views) is a real SQLite view, but it has no parameters.

## Saved Views

A **saved view** is a query that the workbook file holds as a read-only SQLite view. It reads [sheet sources](#querying-sheet-data), structured tables, and other views as they are now. Any program that can read SQLite can read it by name, without running DataHorizon. You can use it in your own queries too, like a table.

The first view upgrades the workbook to native format 18, which earlier DataHorizon versions can't open. Saving, renaming, deleting or restoring a view clears Undo.

### Working with Views in the Desktop App

To make a view, choose **Data → New view…**. The same command is on the context menu of a sheet tab, in the **Workbook** dock and in the Command Palette. It opens the [wizard](#making-a-view-with-the-wizard). You need no SQL for it.

Views are in the **Workbook** dock and in the Command Palette. Open one there to see [its rows in a tab](#the-tab-of-a-view). They are also in the schema list of **Tables & SQL → Read-only SQL**, with **(view)** after the name.

| To | Do this |
| --- | --- |
| Make a view | Use the [wizard](#making-a-view-with-the-wizard). |
| Save a query from the SQL editor as a view | Write the query and run it once to see its rows. Choose **Save as view…** and enter a name. The dialog shows the columns, any warnings, and the SQL that is saved. Choose **Save view**. **Open in wizard…** takes the query to the wizard first. |
| Turn a saved query into a view | Open the saved query and choose **Save as view…**, or **Open in wizard…** to change it first. When you save, tick **Replace the saved query**. The query is deleted once the view is saved. Charts that read it then read the view. If someone changed the query meanwhile, DataHorizon says so and doesn't replace it before you have seen that. A query with parameters can't become a view. |
| Use a view | Read it like a table: `SELECT * FROM SalesByRegion`. Double-click its name in the list to insert it. |
| See the rows of a view | Open it from the **Workbook** dock or the Command Palette. In the SQL editor, choose **Open view**. |
| Change a view | Choose **Edit view…** in its tab or in the context menu of the dock. The wizard opens with its steps and its SQL. Change either and choose **Save view…**. In the schema list of the SQL editor, **Actions for selected name… → Edit SQL of … here** opens it in that editor. |
| Rename a view | Choose **Rename view…**. Views that read it follow the new name. |
| Delete a view | Choose **Delete view…**. The data it reads stays. The question names the charts that show the view. |
| See what uses a name | Select a table, source or view in the list. The text below the list says **Used by**, and names the views. The Name manager and the options of an Excel table show it too. |

If the SQL can't be saved as a view, the dialog says why. **Show in SQL** takes you to the place. **Use suggested SQL** replaces a `FULL JOIN` with SQL that gives the same rows and works in every supported version.

### Making a View with the Wizard

The wizard makes a view in six steps. You can do them in any order, skip the ones you don't need, and come back to each of them later. Below the steps you see the first 100 rows of the view, and the SQL that the steps write.

![The wizard with its six steps on the left, the choices of the step Summarize, the first rows of the view, and its SQL](@root/assets/img/view-wizard-summarize.png)

For a complete walk-through with pictures of each step, see [Join Two Sheets and Total the Result](@root/guide/relational/join-sheets-and-build-views.html#2-join-two-sheets-and-total-the-result).

This example shows the sales of each region. `Sales` has the columns `CustomerId`, `Item` and `Total`. `Customers` has `Id` and `Region`. Both are ranges that already [have a name in SQL](#querying-sheet-data).

1. Choose **Data → New view…**. In the step **Data**, select `Sales` and choose **Use this data**. Its rows appear at once.
2. Select `Customers` and choose **Add**. The step **Join** opens, because DataHorizon has to know which columns belong together. Choose `CustomerId (Sales)` on the left and `Id (Customers)` on the right. If DataHorizon shows these columns as a guess, you can choose **Use** instead.
3. Go to **Filter** and choose **Add condition**. Choose `Total (Sales)`, **is greater than**, and type `10`.
4. Go to **Summarize** and choose **Add column to group by**. Choose `Region (Customers)`. The view now has one row for each region, with the number of rows. Choose **Add total**, and then **Sum of** and `Total (Sales)`.
5. Go to **Sort**, choose **Add column to sort by**, and choose `Sum of Total` and **Z to A, 9 to 1**.
6. Choose **Save view…**, enter a name, and choose **Save view**. The view opens in [its tab](#the-tab-of-a-view).

| Step | What you do there |
| --- | --- |
| **Data** | Choose sheet data, tables and other views. A new view shows all their columns, until you choose the columns yourself. You can add the same data twice, for example to compare rows with each other. If nothing has a name yet, **Use the selected cells…** gives one to the cells that you selected on the sheet. |
| **Join** | Say which columns connect the data. Rows match when the columns are equal. Add another pair if one column isn't enough, such as year and month. **Keep** decides what happens to rows without a match. |
| **Columns** | Tick the columns that the view shows. Select one to change its name or what it shows. If you type a name, it stays. A name that DataHorizon made changes with what the column shows. **Add calculation** adds a column such as `Qty * Price`. |
| **Filter** | Keep only some rows. **Add group** holds conditions that belong together, such as: West or East. |
| **Summarize** | Make one row of many, like a pivot table. Without a column to group by, totals give a single row. |
| **Sort** | Choose the order of the rows, and how many of them the view shows. |

An exclamation mark beside a step says that something is missing there or needs a look. Parts that are not finished are left out until you complete them.

- **Suggestions for a join** come from relationships between structured tables, and from columns with the same name that share values. Each says why it is there. DataHorizon never uses one by itself. Choose **Use** if it is right.
- **Guesses for a join** come last and start with **Guess**. They connect columns with different names, such as `CustomerId` in `Orders` and `Id` in `Customers`. One column must be called like the other table, with a word such as `Id`, `No` or `Code`. The other column must have no value twice, and at least half of the first 1,000 values must be there. `Customer` alone is enough only if it holds text, because numbers in a column such as `Price` or `Order` often mean something else. A guess can be wrong, so look at the columns before you choose **Use**. DataHorizon only knows regular English plurals: `CustomerId` finds `Customers`, but `PersonId` doesn't find `People`. If the table has another name than the column, there is no guess.
- **No time.** In a large workbook, DataHorizon may not be able to compare all columns in 10 seconds. The wizard then says so. If the right columns are not among the suggestions, choose them yourself.
- **Row numbers.** If both sides only number their own rows, such as an `Id` in orders and an `Id` in customers, there is no suggestion. You can still choose these columns yourself.
- **Repeated rows.** If a value of the join appears more than once on the other side, rows appear more than once in the result, and totals count them again. The wizard says so with the numbers, in the step Join and beside the totals. The smallest and the largest value, and numbers of different values, stay the same, so nothing is said beside them. The wizard looks at all rows, before any filter. If it can't finish the check, it says that it doesn't know.
- **Fixed values.** Type numbers with a dot, and dates as `2026-12-31`. Write `'5` for the text 5, like in a cell. In a list of values, put commas between them, and quotation marks around a value that has a comma.
- **The rows** follow each change. Grey rows belong to the view as it was before the last change. When someone else changes the workbook, the rows turn grey too, and are read again after a few seconds. If a large workbook changes all the time, this takes longer. The first look at a workbook with 100,000 rows can take about 5 seconds, later ones less.
- **Undo** in the wizard takes back your last change there. It doesn't change the workbook.

**SQL** at the top shows the same query as text that you can edit. When you go back to **Wizard**, the steps show what you wrote.

- If you wrote the SQL yourself, it stays exactly as it is until you change a step. If that would remove comments, or replace a `*` with a list of columns, the wizard asks first. **Undo** brings your text back.
- The steps can show one `SELECT` with joins on equal columns. They can't show another `SELECT` inside it, `WITH`, `UNION` or window functions. The wizard then marks the parts it can't show and never changes the text. You can save it as SQL. To go on in steps, choose **Build on this result…**. It saves your SQL as a view and starts a new view that reads it. The first view stays in the workbook.

What you make isn't lost when something else happens. If the workbook changes meanwhile, the rows are read again. If someone changes the view or the saved query that you are working on, the wizard says so and keeps your text. The message stays, and the dialog that saves the view repeats it, because saving replaces that change. If the data gets another name or goes away, the step says what is missing. If the service stops, choose **Restart service** in the wizard and go on. If you close the wizard with changes, it asks first.

In a workbook that is open read-only, **Edit view…** and **Query this range…** still open the wizard. You can look at the steps and try changes, but you can't save.

### The Tab of a View

A view opens as a read-only grid beside the sheets. Its tab has an eye symbol.

![A view in its tab, with its commands above the rows and a note that it is out of date](@root/assets/img/view-out-of-date.png)

- **Rows load as you scroll.** The status line below the grid shows how many there are. It also shows how many cells with errors were read as empty.
- **Sort:** click a column name. The first click sorts ascending, the second descending, and the third returns to the order of the view. **Sort** in the tab does the same for the column of the current cell. DataHorizon reads the view again for each new order.
- **Copy:** select cells and press <kbd>Ctrl+C</kbd> (<kbd>⌘C</kbd>), at most 10,000 cells. Long text is copied completely. On a sheet, text stays text, also when it starts with `=`.
- **Create chart…** puts a [chart of the view](@root/guide/spreadsheets/charts.html#charts-of-a-view) on a sheet.
- **Export…** saves all rows as CSV, XLSX, or ODS, in the order of the tab. **File → Export…** does the same while a view is shown.
- **Edit view…** opens the view in the [wizard](#making-a-view-with-the-wizard), with its steps and its SQL.

In a narrow window these commands are shown as icons. Point to one to see its name.

A view is read when you open it. If its data may have changed after that, the tab says **Out of date** and names what changed. Choose **Refresh** or press <kbd>F5</kbd>. Until then you see the earlier rows. Edits that can't reach the view don't cause this note. Sometimes DataHorizon can't tell quickly. Then the note appears although the rows are still right. Results of functions such as `NOW()` and `RAND()` count as changed after every edit.

If the workbook has formulas that fill several cells, such as `SEQUENCE` or `FILTER`, DataHorizon first has to calculate which cells they fill after an edit. Until then nobody knows whether the rows of the view are current, and the tab says **Checking whether these rows are current…**. This message goes away by itself. You don't have to do anything. An export waits until DataHorizon knows, or reads the view again.

You can't change data in this tab. The commands for cells are off, and Undo works only on a sheet. To change something, edit the sheet or table that the view reads.

If a view [needs attention](#views-that-need-attention), its tab shows the reason instead of rows. **Repair…** goes to the source or view that has to be repaired first. If a view is deleted while its tab is open, the tab says so. When an Undo brings the view back, the tab shows its rows again.

Open tabs stay when the service restarts. DataHorizon doesn't remember them when you close the workbook.

A view with more than 100,000 rows or 1,000,000 values can't be shown, like any other [query result](#query-rules-and-limits). Filter or group it in another view.

### Views in the SDK and CLI

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=view-sdk -->
```python
from datahorizon.client import APIError, LocalService

rows = [["Region", "Qty", "Total"], ["West", "10", "25"], ["East", "4", "120"], ["West", "3", "9"]]
cells = [{"row": r, "col": c, "source": source, "kind": "auto"}
         for r, row in enumerate(rows, 1) for c, source in enumerate(row, 1)]

with LocalService() as client, client.open("views-sdk.dhwb", create=True) as book:
    book.apply("edit", "Sheet1", cells=cells)
    book.save_source("Sales", "Sheet1!A1:C4")
    book.save_view("ByRegion", "SELECT Region, SUM(Total) AS Total FROM Sales GROUP BY Region")

    # Read its rows. They are frozen. freshness says whether the view would return the same now, and out_of_date says why not.
    with book.open_view("ByRegion", sort=[{"column": "Total", "direction": "desc"}]) as job:
        print([row["values"] for row in book.query(job["job_id"], "page")["rows"]])
        book.set(2, 3, "30")
        status = book.query(job["job_id"])
        print(status["freshness"], status["out_of_date"])  # out_of_date Sales changed
    book.publish_export(book.export_view("ByRegion"), "by-region.csv", overwrite=True)

    # Renaming a column that a view uses updates the view.
    print(book.set(1, 1, "Area")["view_notice"])
    print(book.view_definition("ByRegion")["sql"])

    # Deleting that column asks for a fix first. Nothing has changed yet.
    try:
        book.apply("columns_delete", start=1)
    except APIError as error:
        review = error.body["review"]
    print([(view["name"], view["problem"], view["fixes"]) for view in review["views"]])

    fixes = [{"view": "ByRegion", "action": "edit", "sql": "SELECT SUM(Total) AS Total FROM Sales"}]
    if book.review_views(review["digest"], fixes)["complete"]:
        book.apply("columns_delete", start=1, view_review={"digest": review["digest"], "fixes": fixes})
    book.apply("undo")  # The column and the view come back together.
```
=== CLI
<!-- doc-test: group=view-cli -->
```sh
export PYTHONPATH=service
python3 -m datahorizon.cli views-cli.dhwb create
python3 -m datahorizon.cli views-cli.dhwb set A1 Region
python3 -m datahorizon.cli views-cli.dhwb set B1 Total
python3 -m datahorizon.cli views-cli.dhwb set A2 West
python3 -m datahorizon.cli views-cli.dhwb set B2 25
python3 -m datahorizon.cli views-cli.dhwb sources save --name Sales --reference 'Sheet1!A1:B2'
python3 -m datahorizon.cli views-cli.dhwb views preview --name ByRegion --sql 'SELECT Region, SUM(Total) AS Total FROM Sales GROUP BY Region'
python3 -m datahorizon.cli views-cli.dhwb views save --name ByRegion --sql 'SELECT Region, SUM(Total) AS Total FROM Sales GROUP BY Region'
python3 -m datahorizon.cli views-cli.dhwb views list
python3 -m datahorizon.cli views-cli.dhwb views read ByRegion
python3 -m datahorizon.cli views-cli.dhwb views rows ByRegion --sort Total:desc
python3 -m datahorizon.cli views-cli.dhwb views rows ByRegion --export csv --output by-region.csv --overwrite
```
:::

To convert a saved query without parameters, use `save_view("Name", query="My query")` or `views save --name Name --from-query 'My query'`. The saved query is deleted once the view is saved. Charts that read it then read the view.

To change the query on the way, pass `sql` too, with the `definition_digest` that `query_definition()` gave you. If the query has changed since you read it, the answer is `STALE_DEFINITION` and nothing is replaced. Read the query again, and decide.

Reading a view works like running a query. `start_view()` starts a read, and `query()` returns its state and its pages. The rows stay available for five minutes after you last asked for them, and up to eight results of views are kept at a time. 

Each answer has `freshness`:

| `freshness` | Meaning |
| --- | --- |
| `current` | The view would return the same rows now. |
| `checking` | After an edit, DataHorizon still calculates formulas that fill several cells. Until then nobody knows whether the rows changed. The answer becomes one of the other two by itself. |
| `out_of_date` | The view may return other rows now. `out_of_date` says what changed. |

Only `current` means that the rows are current. `out_of_date` holds a text in the other two states. An export of rows that are out of date is refused with `STALE_RESULT`. While they are being checked, it waits up to 2 seconds and is then refused with `CALCULATION_PENDING`.

`SELECT *` is replaced by the present columns when you save. A column added later doesn't appear until you add it. If a join repeats a name, the second one gets a number, such as `_row2`. A view also shows `_row` and `_errors` then, so name the columns if you don't want them.

### Building a View in Steps

Programs can build a view from steps instead of SQL, through REST, the SDK and the CLI. The steps are the data, the joins, the columns, the filters, the groups and the order. DataHorizon writes the SQL. Only the SQL is saved.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=view-steps-sdk -->
```python
from datahorizon.client import LocalService

rows = [["CustomerId", "Total", "", "Id", "Region"], ["101", "25", "", "101", "West"],
        ["102", "120", "", "102", "East"], ["101", "9", "", "102", "North"]]
cells = [{"row": r, "col": c, "source": source, "kind": "auto"}
         for r, row in enumerate(rows, 1) for c, source in enumerate(row, 1) if source]

with LocalService() as client, client.open("view-steps.dhwb", create=True) as book:
    book.apply("edit", "Sheet1", cells=cells)
    book.save_source("Sales", "Sheet1!A1:B4")
    book.save_source("Customers", "Sheet1!D1:E4")
    steps = {
        "data": [{"relation": "Sales", "alias": "s"}, {"relation": "Customers", "alias": "c"}],
        "joins": [{"keys": [{"left": {"of": "s", "column": "CustomerId"}, "right": {"of": "c", "column": "Id"}}]}],
        "columns": [{"value": {"of": "c", "column": "Region"}},
                    {"name": "Total", "value": {"total": "sum", "value": {"of": "s", "column": "Total"}}}],
        "summarize": {"group": [{"of": "c", "column": "Region"}]},
        "sort": [{"column": "Total", "direction": "desc"}],
    }
    found = book.view_steps(steps=steps)
    print(found["sql"])
    print(book.preview_rows(found["sql"])["rows"])  # At most the first 100

    # One customer is in the list twice, so its sales count twice.
    for warning in book.check_joins(found["steps"])[0]["warnings"]:
        print(warning["message"])
    book.save_view("ByRegion", found["sql"])

    # The way back: from SQL to steps.
    print(book.view_steps(book.view_definition("ByRegion")["sql"])["steps"] == found["steps"])  # True
    other = book.view_steps("SELECT Total, rank() OVER (ORDER BY Total) AS Place FROM Sales")
    print(other["fits"], other["problems"][0]["message"])
```
=== CLI
<!-- doc-test: group=view-cli -->
```sh
python3 -m datahorizon.cli views-cli.dhwb views steps ByRegion
python3 -m datahorizon.cli views-cli.dhwb views first-rows --sql 'SELECT Region, Total FROM Sales WHERE Total > 5'
```
:::

- **SQL that you wrote** also becomes steps if it fits: one `SELECT` over data that is joined on equal columns, without another `SELECT` inside and without window functions. Otherwise `problems` lists what doesn't fit, with its place in the text. Your SQL is never changed. `loses` says what is lost if you write it again from its steps, such as comments.
- **`suggest_joins()`** names columns that could connect two tables, and why. Relationships between structured tables come first, then columns that have the same name and share values. Guesses come last, with the `basis` `guess`: keys with different names, such as `CustomerId` and the `Id` of `Customers`. Columns such as `Id` are left out when they hold unique whole numbers in both tables, because each table then only numbers its own rows. `suggest_joins(data, details=True)` also returns `timed_out`. It is true when there was no time to compare all columns, so there can be others. The CLI always shows it.
- **`check_joins()`** says when a join repeats rows, so that totals count them more than once. It also says when a number on one side meets text on the other, because those never match. It looks at all rows, before any filter. If it can't finish in 10 seconds, it says that it doesn't know.
- **`totals` and `counts_rows`** in the answer say which columns hold a total, also inside a calculation, and whether repeated rows change one.
- In the CLI, `views steps`, `views check-joins` and `views suggest-joins` read steps as JSON from standard input.

### When You Change the Data

DataHorizon checks every view that reads a table, source or view whose columns change.

| Change | What happens |
| --- | --- |
| Change values; insert, delete or move rows; move the range; rename the sheet | The view shows the new data. |
| Rename a column, table, source or view | The views that use it are updated. The receipt names them. The columns of the view itself keep their names. |
| Give a source another range | Columns are matched by name, in any order. DataHorizon asks if a column that a view uses is missing. |
| Give a column the name that another column just had, for example by pasting the table again with its columns in another order | DataHorizon asks. See [Columns That Change Places](#columns-that-change-places). |
| Give every column of a source a new name in one edit, for example by pasting another table over it | DataHorizon asks. See [Columns That All Get New Names](#columns-that-all-get-new-names). |
| Insert, delete or rename a column that no view uses | Nothing, unless a name in a view would become ambiguous or mean something else. Then DataHorizon asks. |
| Clear the name of a column that a view uses, or delete the column | DataHorizon asks. |
| Delete the range, name, sheet table, sheet, structured table, source or view that a view reads | DataHorizon asks. |
| Give a column a name that no longer fits in its source | DataHorizon asks. You can leave the column out of the source, or cancel and choose a shorter name. |

**In the desktop app**, a notice says when views were updated, such as "Renamed Region to Area. 2 views updated." Choose **Open view** or **Show views…** in it to look at their rows.

When DataHorizon asks, it opens **Fix the affected views**. Nothing has changed yet. The dialog lists each view with its problem.

![The dialog after deleting a column, with two views that need a fix](@root/assets/img/view-fix-affected.png)

1. Choose a fix for each view:
   - **Match by name** keeps the SQL of the view. The view then reads the columns that have its names now. Use it after you [paste a newer export](#columns-that-change-places). **Match all by name** does this for every view that can use it.
   - **Follow new names** puts the new column names in the SQL of the view. Use it if you [only renamed the columns](#columns-that-all-get-new-names). **Follow new names in all** does this for every view that can use it.
   - **Edit view…** opens the SQL of the view next to the columns that will be left. Change it and choose **Use this SQL**.
   - **Remove column** takes the column out of the view. It is there when the view only shows the column.
   - **Delete view** is there when the table, source or view behind it goes away.
   - **Leave out column** is there when a new column name doesn't fit in a source.
2. A view that says **Waiting** reads another view in the list. Fix that one first.
3. When every view is fixed, choose **Save changes**. Your edit and the fixes are saved together.

**Undo fix** takes a fix back. **Cancel** leaves the data and the views as they were. If someone else changes the workbook meanwhile, nothing is saved. Make the edit again, and your fixes are filled in. The same happens if the service stops while the dialog is open: restart it, and what you typed into the cell and your fixes come back.

An operation job opens the same dialog when it stops at a batch that views can't follow, and goes on with your answer. After **Cancel**, choose **Answer and resume…** in the job window when you are ready. Batches that were saved before stay saved.

**In the SDK, the CLI and REST**, "asks" means that the edit fails with `VIEW_REVIEW_REQUIRED` and changes nothing. The error holds a `review`: each view with its problem in words, and the fixes it can have.

| Fix | When it is offered |
| --- | --- |
| `edit` with new `sql` | Always. |
| `remove_column` | The view only shows the column. |
| `match_names` | A name that the view uses now belongs to another column. The view keeps its SQL and reads the columns that have these names now. |
| `follow_renames` | Every column of a source has a new name. The view goes on with the columns in the same places, under their new names. The review lists the old and new names in `replaced`. |
| `delete` | Something the view reads goes away altogether. |
| `leave_out` (for a source) | A new column name doesn't fit. |

Send the same edit again with `view_review`: the `digest` of the review and one fix for each view. The edit and the fixes are saved together or not at all. `review_views()` tries fixes without changing anything. Repeat it until `complete` is true. A view with the status `waiting` reads another one that needs a fix first. In the CLI, put `view_review` into the JSON of the `apply` command. If an [operation job](@root/guide/interop/rest-api-guide.html#background-job-endpoints) stops with this error, `resume` it with `view_review`.

One Undo restores the data and the views. This includes inserting or deleting rows and columns, and renaming or deleting a sheet, on a sheet that a source reads. An edit that is too large for the Undo history asks you first, because it clears Undo. Changes to structured tables always clear Undo.

#### Columns That Change Places

If a header gets a new name and all other columns stay in their places, you renamed the column. Views follow it without a question, also when you rename several columns at once. At least one column must keep its name.

If the name of a column is **in another place** after the edit, DataHorizon can't know what you renamed and what you moved. This happens when you paste a new export over the old one and its columns have another order, or there is a new column inside. DataHorizon then asks:

- **For views that use a name that moved.** Choose **Match by name**, or `match_names` in the SDK, the CLI and REST. The view goes on reading `Region` from the column that is now called `Region`. After pasting, this is almost always what you want.
- **For views that use a name that is gone.** If the new export has `Discount` where `Code` was, DataHorizon doesn't show discounts as codes. Edit the view, or remove the column from it. If you really renamed the column, use its new name in the SQL. To avoid the question, rename the column in one edit and paste in the next.

You don't get this question when you insert or delete whole columns, or cut and move the whole range.

#### Columns That All Get New Names

If no column of a source keeps its name, you may have renamed all columns, or pasted another table in the same place. DataHorizon can't tell which, so it asks:

- **You only renamed the columns.** Check in the dialog that each new name belongs to the old one. Then choose **Follow new names**, or `follow_renames` in the SDK, the CLI and REST. The views show the same data as before.
- **It is another table.** Edit the views, or choose **Cancel** and paste the table somewhere else. If you chose **Follow new names**, a view would show the new table's data under its old column names.

Columns that you left out of the source count too. If one of them keeps its name, views follow the others without a question. A source with a single column is always followed.

### What a View Can Contain

A view is one `SELECT` or `WITH … SELECT`. It must run in every SQLite version from 3.31, so some newer SQL is refused with `VIEW_NOT_PORTABLE`. The message names the item, and what to use instead if there is something that gives the same result. A saved query can still use all of it.

| Not allowed in a view | Use instead |
| --- | --- |
| Parameters | A saved query |
| `RIGHT JOIN` | `LEFT JOIN` with the sides swapped |
| `FULL JOIN` | Two `LEFT JOIN`s with `UNION ALL`. For two sources or tables, the error has the SQL in `replacement`. |
| `NATURAL JOIN` | `JOIN … USING` with the names listed |
| `IS DISTINCT FROM`, `IS NOT DISTINCT FROM` | `IS NOT`, `IS` |
| `->>` | `json_extract()` with a full path |
| `iif()`, `sign()` | `CASE` |
| `substring()`, `format()` | `substr()`, `printf()` |
| `unixepoch(x)` | `CAST(strftime('%s', x) AS INTEGER)` |
| `->`, `unhex()`, `timediff()`, `ORDER BY` inside an aggregate | A saved query |
| Newer codes such as `strftime('%F', …)`, and dates that don't exist, such as `date('2023-02-29')` | `'%Y-%m-%d'`, and a real date |
| Joins in parentheses, `main.` before a name | Plain names, or a subquery with a name |
| A total only in `ORDER BY` or inside a window function, such as `rank() OVER (ORDER BY SUM(Qty))` | Add `GROUP BY` |
| `printf('%,.2f', …)` | `printf('%.2f', …)`. The comma works for whole numbers: `%,d` |
| `SELECT *` from a subquery with two columns of the same name | Give one another name with `AS` |

A workbook holds at most 64 views, nested at most 8 deep. Counting everything inside it, a view reads at most 256 tables. You can write 64 KiB of SQL, and it can grow to 256 KiB when `*` is replaced. A view has at most 256 columns.

### Results in Different SQLite Versions

Every view runs in every supported version. The same file also gives the same values for stored values and formula results, comparisons, joins, grouping, filters, `COUNT`, `MIN`, `MAX`, sums of whole numbers, and dates and times with up to three decimal places. Rows come in the same order only if `ORDER BY` decides it completely.

These can differ in the last digits, or in more:

- **Totals and averages of decimal numbers.** If a view compares, joins, groups or sorts by such a total, also in `CASE`, `DISTINCT`, `UNION` or a ranking, saving shows a warning, because other rows or values can appear. Rounding doesn't help. For exact totals, use whole numbers, such as cents.
- **Times finer than a millisecond** in date functions. Comparing the stored values is exact.
- Decimal numbers converted to text, and `round()`.
- Format codes, date changes and dates that come from a cell or an expression.
- JSON that is not strictly standard, such as `{a: 1}`.
- `localtime` and `utc`, which depend on the time zone of the computer.

### Views That Need Attention

Another program can change cells, or the views themselves, without a check. DataHorizon looks at every source and view when it opens or refreshes the file. A view that no longer works **needs attention**, and reading it fails with the reason. The workbook and all other views keep working.

The desktop shows a notice. Choose **Show…** to go to the name in the schema list. The reason is below the list. In the CLI, `views list` shows it under `attention`.

| Reason | What to do |
| --- | --- |
| A column that the view used is gone | Choose **Edit view…**, change the step or the SQL that names the column, and choose **Save view…**. You can also put the column name back. If the view still needs attention then, save it again. |
| Another program put the columns in another order | Select the view and choose **Check and save…** below the list. Check that the names mean the right columns, and choose **Save view**. The SQL can stay the same. In the CLI, use `views save VIEW --sql '…'` with the same SQL. |
| Another program changed or deleted the SQLite view | Select it, choose **Actions for selected name…**, and then the command that restores it. In the CLI, use `views restore NAME`, or `views restore --source NAME` for a source. |
| A source lost its range | [Give the source another range](#querying-sheet-data). The views that read it then work again if the columns they use are there. |

> [!WARNING]
> If another program changes a cell that a formula uses, the stored result of the formula stays out of date until DataHorizon next opens or refreshes the file. The same is true if it adds or resizes an array formula. A view then returns the old result, and SQL alone can't detect that.

## Exporting & Charting Query Results

- **Export:** export the complete result of a finished query to **CSV**, **XLSX**, or **ODS**, independent of the page shown. Exports are limited to 10,000 values (including the header row) and 4 MiB.
- **Views:** export or chart a saved view from [its tab](#the-tab-of-a-view). The same limits apply. The export report says how many cells with errors were left empty, and that the file doesn't contain the definition of the view.
- **Charts:** a saved view, or a saved query whose parameters all have saved defaults, can be a chart's data source (see [Charts & Visualizations](@root/guide/spreadsheets/charts.html)). Each chart refresh runs the view or saved query once on a private snapshot, without using your interactive query.

## SDK & CLI Examples

Each tab starts with a compact copy of the Customers & Orders setup in its own file. Run the commands from the repository root. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
from datahorizon.client import LocalService

# Setup: the Customers & Orders example
with LocalService() as client, client.open("store-sdk.dhwb", create=True) as book:
    book.create_table("Customers", [
        {"name": "CustomerId", "type": "integer", "required": True, "unique": True},
        {"name": "Name", "type": "text", "required": True},
        {"name": "Region", "type": "text"},
    ])
    book.create_table("Orders", [
        {"name": "OrderId", "type": "integer", "required": True, "unique": True},
        {"name": "CustomerId", "type": "integer", "required": True},
        {"name": "Amount", "type": "number", "required": True},
        {"name": "OrderDate", "type": "date", "required": True},
    ])
    book.insert_records("Customers", [
        {"CustomerId": 101, "Name": "Northwind Studio", "Region": "West"},
        {"CustomerId": 102, "Name": "Harbor Press", "Region": "East"},
        {"CustomerId": 103, "Name": "Summit Supply", "Region": "West"},
    ])
    book.insert_records("Orders", [
        {"OrderId": 1, "CustomerId": 101, "Amount": 250.0, "OrderDate": "2026-10-28"},
        {"OrderId": 2, "CustomerId": 101, "Amount": 480.5, "OrderDate": "2026-11-03"},
        {"OrderId": 3, "CustomerId": 102, "Amount": 125.0, "OrderDate": "2026-11-05"},
        {"OrderId": 4, "CustomerId": 103, "Amount": 610.0, "OrderDate": "2026-11-12"},
    ])
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
# Setup: the Customers & Orders example
PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb create
printf '[{"name":"CustomerId","type":"integer","required":true,"unique":true},{"name":"Name","type":"text","required":true},{"name":"Region","type":"text"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-create Customers
printf '[{"name":"OrderId","type":"integer","required":true,"unique":true},{"name":"CustomerId","type":"integer","required":true},{"name":"Amount","type":"number","required":true},{"name":"OrderDate","type":"date","required":true}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-create Orders
printf '[{"CustomerId":101,"Name":"Northwind Studio","Region":"West"},{"CustomerId":102,"Name":"Harbor Press","Region":"East"},{"CustomerId":103,"Name":"Summit Supply","Region":"West"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Customers insert
printf '[{"OrderId":1,"CustomerId":101,"Amount":250.0,"OrderDate":"2026-10-28"},{"OrderId":2,"CustomerId":101,"Amount":480.5,"OrderDate":"2026-11-03"},{"OrderId":3,"CustomerId":102,"Amount":125.0,"OrderDate":"2026-11-05"},{"OrderId":4,"CustomerId":103,"Amount":610.0,"OrderDate":"2026-11-12"}]' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb table-records Orders insert
```
:::

### Run a query and read its rows

A query job starts with status `"running"`. Poll it with `book.query(job_id)` until the status changes to `"completed"`, `"failed"`, `"cancelled"`, or `"stale"` (stored data changed during the run). Then read the rows one page at a time, and release the job when you're done. The CLI `query run` command does all of this and prints every row.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
import time
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    job = book.run_query(
        "SELECT c.Name, c.Region, ROUND(SUM(o.Amount), 2) AS TotalRevenue "
        "FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId "
        "WHERE o.OrderDate >= :since_date GROUP BY c.Name, c.Region ORDER BY TotalRevenue DESC",
        parameters=[{"name": "since_date", "type": "date"}],
        values={"since_date": "2026-11-01"},
    )
    while job["status"] == "running":
        time.sleep(0.05)
        job = book.query(job["job_id"])
    if job["status"] != "completed":
        raise RuntimeError(job.get("error"))

    columns = [column["id"] for column in job["result"]["columns"]]
    offset = 0
    while offset is not None:
        page = book.query(job["job_id"], "page", offset=offset, limit=64, columns=columns)
        for row in page["rows"]:
            print(row["values"])
        offset = page["next_offset"]
    book.query(job["job_id"], "release")
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
printf '{"sql":"SELECT c.Name, c.Region, ROUND(SUM(o.Amount), 2) AS TotalRevenue FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId WHERE o.OrderDate >= :since_date GROUP BY c.Name, c.Region ORDER BY TotalRevenue DESC","parameters":[{"name":"since_date","type":"date"}],"values":{"since_date":"2026-11-01"}}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb query run

# Export the complete result to a file instead
printf '{"sql":"SELECT Name, Region FROM Customers ORDER BY Name"}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb query run --export csv --output customers.csv
```
:::

> [!NOTE]
> `query run` rejects a write before starting the job. An accepted query can still fail during execution with exit code `0`. Check for `"status": "completed"` in the result.

### Save and run a saved query definition

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
import time
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    review = book.preview_query(
        "HighValueCustomers",
        "SELECT c.Name, SUM(o.Amount) AS Total "
        "FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId "
        "GROUP BY c.Name HAVING Total >= :min_total ORDER BY Total DESC",
        parameters=[{"name": "min_total", "type": "number"}],
        defaults={"min_total": 500},
    )
    book.save_query(review)

    job = book.run_saved_query("HighValueCustomers", values={"min_total": 300})
    while job["status"] == "running":
        time.sleep(0.05)
        job = book.query(job["job_id"])
    columns = [column["id"] for column in job["result"]["columns"]]
    page = book.query(job["job_id"], "page", offset=0, limit=64, columns=columns)
    print([row["values"] for row in page["rows"]])
    book.query(job["job_id"], "release")
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
printf '{"sql":"SELECT c.Name, SUM(o.Amount) AS Total FROM Customers c JOIN Orders o ON o.CustomerId = c.CustomerId GROUP BY c.Name HAVING Total >= :min_total ORDER BY Total DESC","parameters":[{"name":"min_total","type":"number"}],"defaults":{"min_total":500}}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb view save HighValueCustomers

PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb view list

# Run with a value; '{}' uses the saved defaults
printf '{"min_total":300}' \
  | PYTHONPATH=service python3 -m datahorizon.cli store-cli.dhwb query run --saved HighValueCustomers
```
:::

Other saved-definition operations: `view read NAME`, `view preview NAME` (review without saving), `view rename NAME --new-name NEW`, and `view delete NAME`. In the SDK: `query_definition()`, `rename_query()`, and `delete_query()`. Export a finished result with `book.export_query(job_id, "csv")` or `query run --export csv --output FILE`.

### Preview and apply a change

Run the setup for your tab above on a fresh workbook. These examples check the preview before changing order 3. The review digest ties the change to the statement, parameters and workbook data you reviewed. If you omit it, the service can apply a statement without a prior preview.

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=sql-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("store-sdk.dhwb") as book:
    sql = "UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount"
    args = dict(parameters=[{"name": "amount", "type": "number"}], values={"amount": 130})
    preview = book.sql_preview(sql, **args)
    if not preview["can_apply"] or preview["summary"]["updated"] != 1:
        raise RuntimeError(preview)
    receipt = book.sql_execute(sql, review_digest=preview["review_digest"], **args)
    print(receipt["outcome"], receipt["returning"]["rows"])
```
=== CLI
<!-- doc-test: group=sql-cli -->
```sh
export PYTHONPATH=service
sql="UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount"
python3 -m datahorizon.cli store-cli.dhwb sql exec --sql "$sql" \
  --param amount:number=130 --dry-run --json > preview.json
cat preview.json
```

Check that the preview allows Apply and shows the expected change to order 3. To commit it, run the following in the same shell.

<!-- doc-test: group=sql-cli -->
```sh
export PYTHONPATH=service
sql="UPDATE Orders SET Amount = :amount WHERE OrderId = 3 RETURNING OrderId, Amount"
digest=$(python3 -c 'import json; print(json.load(open("preview.json"))["review_digest"])')
python3 -m datahorizon.cli store-cli.dhwb sql exec --sql "$sql" \
  --param amount:number=130 --review-digest "$digest" --json
```
:::

Both examples return a committed receipt with order 3 and amount 130. The CLI starts a separate service for each file-mode command. To keep session history between commands, use [an attached service](@root/guide/interop/cli-guide.html#attached-service-mode-url).
