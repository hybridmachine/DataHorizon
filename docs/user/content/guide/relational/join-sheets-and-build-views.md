Your orders are on one sheet, your customers on another, and you need sales by region. In a spreadsheet you would add lookup columns and a pivot table, and repeat the work when the data changes. In DataHorizon you make a **view**: a read-only table that joins, filters and totals your sheets, and that you can refresh at any time. You can click it together in a wizard or write it in SQL. Your sheets stay as they are.

![The finished view SalesByRegion in its read-only tab, beside the sheets it reads](@root/assets/img/view-tab.png)

This guide goes through seven tasks with one small workbook. Do the first two in order. After that, pick what you need.

| Task | Use it to |
| --- | --- |
| [1. Give your data a name](#1-give-your-data-a-name) | Let views and SQL read a range or an Excel sheet table |
| [2. Join two sheets and total the result](#2-join-two-sheets-and-total-the-result) | Make a summary such as sales by region, without SQL |
| [3. Bring a view up to date](#3-bring-a-view-up-to-date) | See new values after you edit a sheet |
| [4. Find rows without a match](#4-find-rows-without-a-match) | List customers without orders, or orders with an unknown customer |
| [5. Read, write and save SQL](#5-read-write-and-save-sql) | Go further than the wizard's steps |
| [6. Chart or export a view](#6-chart-or-export-a-view) | Share the result |
| [7. Change columns that a view uses](#7-change-columns-that-a-view-uses) | Rename or delete columns without breaking your views |

For every rule and limit, see [SQL Queries & Saved Views](@root/guide/relational/sql-queries-and-views.html).

## Before You Start

Create the sample workbook from the repository root, then open `sales-report.dhwb` in the desktop app:

<!-- doc-test: group=sales-report -->
```sh
PYTHONPATH=service python3 examples/sales_report.py sales-report.dhwb
```

On Windows, see [Build & Launch](@root/quick-start/installation.html) for running this command in PowerShell.

You can also use your own data. You need two lists with column names in the first row, and a column in each that identifies the same thing, such as a customer number.

The sample has three sheets:

- **Orders** is a plain range, `A1:G13`. It has the columns `OrderId`, `OrderDate`, `CustomerId`, `Item`, `Qty`, `Price` and `Total`. `Total` is a formula.
- **Customers** is an Excel sheet table with the columns `Id`, `Name` and `Region`.
- **Report** is empty. You put a chart there later.

> [!NOTE]
> The first name in SQL upgrades the workbook to native format 18, which earlier DataHorizon versions can't open. Giving data a name and saving a view also clear Undo.

## 1. Give Your Data a Name

A view can only read data that has a name in SQL. You name each list once.

1. On the sheet **Customers**, select any cell in the table. Choose **Data → Query this range…**.
2. Keep the proposed name `Customers` and choose **OK**. The view wizard opens. Choose **Cancel** for now. The name stays.
3. On the sheet **Orders**, select `A1:G13`, including the row of column names. Choose **Data → Query this range…** again, keep the name `Orders`, and choose **OK**.

![Naming the selected range A1:G13 so that SQL can read it as Orders](@root/assets/img/view-query-range.png)

The wizard opens again, this time with `Orders` as its data. Leave it open for the next task.

![The wizard's Data step with Orders in the view and Customers available to add](@root/assets/img/view-wizard-data.png)

The wizard has the same three parts in every step: the choices at the top, the first rows of the result below them, and the SQL that your choices make at the bottom.

> [!TIP]
> **Will your list grow?** A sheet table includes the rows that you add to it. A plain range only grows when you insert rows inside it. For a list that gets new rows at the end, select it and choose **Insert → Table…** before you give it a name.

## 2. Join Two Sheets and Total the Result

The goal is one row for each region, with the number of orders and the sales since November 1, 2026. The region is only in `Customers`, and the sales are only in `Orders`, so the view has to join them.

### Connect the two lists

1. In the step **Data**, select `Customers` and choose **Add**. The step **Join** opens.
2. DataHorizon proposes to connect `CustomerId` in `Orders` with `Id` in `Customers`. It starts with **Guess**, because the columns have different names. Check that they mean the same, and choose **Use**. You can also choose both columns yourself in the two lists.

![The Join step with a guess that connects Orders.CustomerId to Customers.Id](@root/assets/img/view-wizard-join-guess.png)

The rows below now show each order with the name and region of its customer. Until you choose the columns, the rows are grey and the step has an exclamation mark.

### Keep the orders that count

3. Go to **Filter** and choose **Add condition**.
4. Choose `OrderDate (Orders)` and **is at least**, and type `2026-11-01`. Always type dates in this form. Ten of the twelve orders are left.

![The Filter step keeps the orders since November 1, 2026](@root/assets/img/view-wizard-filter.png)

### Make one row for each region

5. Go to **Summarize** and choose **Add column to group by**. Choose `Region (Customers)`. The view counts the orders of each region.
6. Choose **Add total**. Leave **Sum of** and choose `Total (Orders)`. You can type a better name in the field after **called**.

![The Summarize step groups by region, with the number of orders and the sum of their totals](@root/assets/img/view-wizard-summarize.png)

### Sort and save

7. Go to **Sort** and choose **Add column to sort by**. Choose `Sum of Total` and **Z to A, 9 to 1**, so the region with the most sales comes first.
8. Choose **Save view…**. Enter the name `SalesByRegion` and choose **Save view**.

![The dialog that saves the view, with its columns, a note about decimal totals, and the SQL](@root/assets/img/view-save.png)

The dialog warns that the view sorts by a total of decimal numbers. Other SQLite versions can round the last digit differently, which only matters if two regions have almost the same total. You can save the view.

It opens in a tab of its own, beside the sheets:

| Region | Count | Sum of Total |
| --- | --- | --- |
| East | 4 | 486.5 |
| West | 4 | 442 |
| Central | 2 | 249 |

You can sort and copy these rows, but not edit them. To change a number, edit the sheet it comes from. Views are also listed in the **Workbook** dock, where you can open them again.

> [!TIP]
> **More than two lists?** Go back to **Data** and add the next one. The step **Join** then has a section for each. You can join sheet ranges, sheet tables, [structured tables](@root/guide/relational/structured-tables.html) and other views in the same view.

## 3. Bring a View Up to Date

A view doesn't store a copy of your data. An open tab keeps the rows that it read, and tells you when they may have changed.

1. On the sheet **Orders**, change the quantity in `E9` from 2 to 6. The total of this order changes to 171.
2. Click the tab **SalesByRegion**. It says **Out of date** and names what changed.
3. Choose **Refresh**, or press <kbd>F5</kbd>.

![The tab of the view says that it is out of date because Orders changed](@root/assets/img/view-out-of-date.png)

West is now first, with 556. If you open a view from the **Workbook** dock, it is read again if its rows are out of date.

## 4. Find Rows Without a Match

A join normally leaves out rows that have no partner. To find those rows, keep them and filter for the empty side. This example lists the customers without an order.

1. Choose **Data → New view…**. Select `Customers` and choose **Use this data**. The order matters: start with the list whose rows you want to keep.
2. Select `Orders`, choose **Add**, and choose **Use** beside the proposed columns.
3. Under **Keep**, choose **All rows of Customers, also without a match**.

![The Join step keeps every customer, and says that customers with several orders appear more than once](@root/assets/img/view-wizard-keep-all.png)

The step says that customers match more than one order. That is right here, because a customer can have many orders. It matters when you add up a column of `Customers`: the total would then count a customer once for each order.

4. Go to **Filter**, choose **Add condition**, and choose `OrderId (Orders)` and **is empty**. Prairie Goods is the only row left.
5. Go to **Columns** and untick the columns of `Orders`. They are all empty.
6. Choose **Save view…** and save it as `CustomersWithoutOrders`.

![The Columns step shows only the columns of Customers, and Prairie Goods is the one customer without an order](@root/assets/img/view-wizard-columns.png)

To find orders with an unknown customer number, do it the other way round: start with `Orders`, add `Customers`, keep all rows of `Orders`, and filter for `Id (Customers)` **is empty**. This is a good check before you trust a total, because the join in task 2 leaves such orders out.

## 5. Read, Write and Save SQL

The wizard writes ordinary SQLite SQL. You can read it to learn, change it, or start from nothing.

### Change the SQL of a view

1. Open **SalesByRegion** and choose **Edit view…** in its tab.
2. Choose **SQL** at the top right. Edit the text. The rows below follow.
3. Choose **Save view…**, or go back to **Wizard** to see your changes as steps.

![The SQL of SalesByRegion in the wizard, with the names you can use on the left and the first rows below](@root/assets/img/view-wizard-sql.png)

```sql
SELECT Customers.Region, count(*) AS Count, sum(Orders.Total) AS "Sum of Total"
FROM Orders
JOIN Customers ON Orders.CustomerId = Customers.Id
WHERE Orders.OrderDate >= '2026-11-01'
GROUP BY Customers.Region
ORDER BY "Sum of Total" DESC
```

### Write a query from scratch

Some questions need SQL that has no step in the wizard. This query ranks the orders of each customer by size:

```sql
SELECT Customers.Name, Orders.Item, Orders.Total,
       rank() OVER (PARTITION BY Customers.Name ORDER BY Orders.Total DESC) AS Place
FROM Orders
JOIN Customers ON Orders.CustomerId = Customers.Id
```

1. Choose **Tables & SQL** at the top right of the window, and then the tab **Read-only SQL**.
2. Type the query. Double-click a name in the list on the left to insert it. Your sheet data is marked **(sheet)**, and views are marked **(view)**.
3. Choose **Run / Refresh** to see the rows.
4. To keep the query, choose **Save as view…** and enter a name.

![The SQL editor with a query that joins two sheets, and its result below](@root/assets/img/view-sql-editor.png)

A query here only reads data. It can't change your sheets.

### Which one should I save?

| You want to | Save it as |
| --- | --- |
| See, chart or export joined sheet data | A view |
| Read the result in another view, or in another program that opens SQLite files | A view |
| Ask for a value each time, such as a start date | A [saved query definition](@root/guide/relational/sql-queries-and-views.html#saved-query-definitions). It can have parameters, but it reads only structured tables and not sheet data. |

## 6. Chart or Export a View

### Chart it

1. On the sheet **Report**, select the cell where the chart should start.
2. Open **SalesByRegion** and choose **Create chart…**.
3. Choose the type **Column** and the sheet **Report**, and choose **Create chart**.
4. The chart shows both number columns. The number of orders is tiny beside the sales, so choose **Remove** under **Series 1** in the **Chart** panel.

![A column chart of SalesByRegion on the sheet Report, with the Chart panel on the right](@root/assets/img/view-chart.png)

The chart reads the view, so it follows your data. More about this in [Charts of a View](@root/guide/spreadsheets/charts.html#charts-of-a-view).

### Export it

Choose **Export…** in the tab of the view to save all its rows as CSV, XLSX or ODS. The file has the values, in the order of the tab. It doesn't have the view itself. An export holds up to 10,000 values.

## 7. Change Columns That a View Uses

You can go on working with your sheets. DataHorizon checks the views before it saves an edit.

**If you rename a column**, the views that use it follow, and a notice says how many were updated. The column of the view keeps its own name.

**If you delete a column that a view needs**, DataHorizon asks first. For example, delete the column `Region` on the sheet **Customers**:

![The dialog lists both views that use Region, with the problem and the possible fixes](@root/assets/img/view-fix-affected.png)

1. Fix each view in the list. **Remove column** takes the column out of a view that only shows it. **Edit view…** opens its SQL. Use it here for `SalesByRegion`, which groups by the region.
2. When every view is fixed, choose **Save changes**. Your edit and the fixes are saved together.

**Cancel** leaves the sheet and the views as they were.

If you paste a new export over your data and its columns are in another order, DataHorizon asks too. Choose **Match by name** to go on reading the columns that have the same names. See [Columns That Change Places](@root/guide/relational/sql-queries-and-views.html#columns-that-change-places).

## If Something Looks Wrong

| What you see | What to do |
| --- | --- |
| The new rows at the end of a list are missing | The name belongs to a plain range that doesn't include them. Choose **Data → Change range of SQL source…** and give it the larger range. |
| Nothing matches in a join | Numbers don't match text that looks different, such as `101` and `C-101`. Compare a few values of both columns in the preview. |
| A total is too high | The value of the join is more than once in the other list. The steps **Join** and **Summarize** say so. Remove the repeated rows, or add another pair of columns. |
| A total is too low | The join left out rows without a match. [Look for them](#4-find-rows-without-a-match). Cells with an error such as `#N/A` are read as empty, and the line below the rows of the view says how many there are. |
| **Out of date** stays after an edit | Choose **Refresh**. The tab never changes its rows while you read them. |
| A view **needs attention** | Something it reads has changed outside DataHorizon. Choose **Repair…** in its tab. See [Views That Need Attention](@root/guide/relational/sql-queries-and-views.html#views-that-need-attention). |

## The Same Steps in Python

A script can name the data and save the view too. This one uses a new copy of the sample workbook, and gives the same rows as task 2:

<!-- doc-test: group=sales-report -->
```sh
PYTHONPATH=service python3 examples/sales_report.py sales-report-sdk.dhwb
```

<!-- doc-test: group=sales-report -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("sales-report-sdk.dhwb") as book:
    customers = book.sheet_tables(name="Customers")["tables"][0]
    book.save_source("Customers", sheet_table=customers["id"])
    book.save_source("Orders", "Orders!A1:G13")
    book.save_view("SalesByRegion", """
        SELECT Customers.Region, count(*) AS Count, sum(Orders.Total) AS "Sum of Total"
        FROM Orders
        JOIN Customers ON Orders.CustomerId = Customers.Id
        WHERE Orders.OrderDate >= '2026-11-01'
        GROUP BY Customers.Region
        ORDER BY "Sum of Total" DESC
    """)
    with book.open_view("SalesByRegion") as job:
        rows = [row["values"] for row in book.query(job["job_id"], "page")["rows"]]
    print(rows)
    assert rows == [["East", 4, 486.5], ["West", 4, 442.0], ["Central", 2, 249.0]]
```

For the CLI, and for building a view from steps, see [Views in the SDK and CLI](@root/guide/relational/sql-queries-and-views.html#views-in-the-sdk-and-cli). Other programs can read your views directly from the file. See [Direct SQLite Access](@root/guide/interop/direct-sqlite-access.html#reading-sheet-data-by-name).
