DataHorizon's formula engine implements **{{count:functions}} of {{count:excel_catalog}}** ({{pct:excel_parity}}) functions in Microsoft's published Excel worksheet function list, with every function implemented in {{count:full_parity_categories}} of {{count:excel_categories}} categories. It supports Workbook Names (including callable `LAMBDA` names), Excel sheet tables with structured references, Dynamic Arrays with spill ranges, `LET`/`LAMBDA`, and matrix functions. Formula results are saved in the workbook so files reopen with their last results.

> [!WARNING]
> A few operators behave differently from Excel, and the differences can change results in imported workbooks. Read [Differences from Excel](#differences-from-excel) before relying on `-x^2`, text comparisons, or comparisons with blank cells.

## Writing Formulas Faster

### Clickable Cell & Range References

Start a cell with `=`, then click a cell or drag across a range on the current sheet or another sheet to insert its reference into your formula:

![Formula editing with color-coded cell reference highlights on the grid](@root/assets/img/formula-pointing.png)

- Each referenced cell or range is outlined on the grid in the same color as its reference in the formula bar.
- Press <kbd>F4</kbd> with the cursor on or next to a reference to cycle through `A1` → `$A$1` → `A$1` → `$A1`.
- While you are pointing at references, clicks on a chart go to the cells underneath.

### Function Helper

When you type a function name followed by `(` (for example `=XLOOKUP(` or `=SUM(`), or accept a function from autocomplete, the **Function Helper** opens below the active cell. You can also open it with **Tools → Function helper** (<kbd>Ctrl+Shift+A</kbd>) or the **fx** button beside the Address Box.

![Function Helper showing parameter fields and function documentation](@root/assets/img/function-helper.png)

- **Parameter fields:** Type values into the parameter boxes or click and drag ranges on the grid. The cell editor and the formula bar update as you type.
- **Documentation:** The helper shows the function's signature, summary, type rules, and examples from the service's function catalog.
- **Closing and turning it off:** Click **×** to close the helper for the current edit without cancelling your formula. Clear **Show on function edit** to stop it opening automatically; turn it back on in **DataHorizon Settings → Formulas** (see [DataHorizon Settings](formatting-and-layout.html#datahorizon-settings)).

To browse every function, choose **Help → Formula functions…**, which opens a searchable list of implemented functions with signatures, rules, and examples. The same list is published as the [Formula Function Reference](@root/reference/functions.html).

### Trace Precedents & Dependents

Choose **Edit → Trace precedents…** or **Edit → Trace dependents…** (also on the **Formulas** tab) to list the cells that the active cell uses, or the cells that use it. Choose an entry in the list to go to that cell.

## Formula Syntax, Operators & References

| Feature | Syntax Examples | Notes |
| --- | --- | --- |
| **Arithmetic & power** | `+`, `-`, `*`, `/`, `^`, unary `+`/`-` | `^` binds tighter than unary minus and groups right to left. See [Differences from Excel](#differences-from-excel). |
| **Postfix percent** | `=200*15%`, `=50%+25%` | Divides the value before it by 100 (`15%` → `0.15`). |
| **Text concatenation** | `=A2 & " (" & B2 & ")"` | Joins text. |
| **Comparisons** | `=`, `<>`, `<`, `>`, `<=`, `>=` | Text comparisons are case-sensitive, and comparing values of different types returns `#VALUE!`. See [Differences from Excel](#differences-from-excel). |
| **Cell & rectangle ranges** | `A1`, `$A$1`, `D2:D100`, `'Q1 Sales'!B2:C50` | Quote sheet names that contain spaces or apostrophes, and double any apostrophe inside the name. |
| **Whole columns & rows** | `A:C`, `1:10` | Only cells that contain data are read. |
| **3D sheet ranges** | `Sheet1:Sheet3!B2:B10` | Covers the sheets between the two names, in sheet tab order. |
| **Unions & intersections** | `(A1:B2, C3:D4)`, `A1:C5 B2:D6` | A space intersects two ranges; it returns `#NULL!` when they do not overlap. |
| **Array constants** | `{1,2;3,4}` | Commas separate columns; semicolons separate rows. |
| **Workbook Names** | `=TaxRate * D2`, `=SUM(SalesData)`, `=DOUBLE(A2)` | Range, constant, formula, or callable `LAMBDA` names, scoped to the workbook or one sheet. A sheet-scoped name hides a workbook-scoped name with the same name on that sheet. |
| **Structured table references** | `=SUM(Sales[Amount])`, `=[@Qty]*[@Price]`, `=Sales[#Totals]` | References to Excel sheet tables (`[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, and column ranges). |
| **Dynamic spill & `@`** | `=SORT(UNIQUE(A2:A100))`, `=SUM(E2#)`, `=@A1:A5` | `A1#` refers to the whole spill range of `A1`; `@` returns a single value from a range. |

## Workbook Names & the Name Manager

Choose **Data → Name manager…** (also on the **Insert**, **Formulas**, and **Python** tabs) to open the **Name manager** dialog. A workbook can hold up to **1,024** names.

- **Range names** point to a cell or rectangle, scoped to the workbook or to one sheet, and follow row, column, and sheet changes.
- **Formula and `LAMBDA` names** store constants (`=0.0825`), formulas with relative references, or functions such as `DOUBLE` defined as `=LAMBDA(x, x*2)` and called as `=DOUBLE(B2)`.
- **Comments and hidden names:** Each name can have a comment and can be hidden. Names are kept in XLSX and ODS files.

Saving or deleting a name clears Undo and Redo, unless a [SQL source](../relational/sql-queries-and-views.html#querying-sheet-data) reads the name. Then you can undo it.

When you **Cut** and **Paste** a whole named range on its sheet, the name
follows it. Undo restores the cells and the name together. A formula name
with a specific sheet and a fixed address also follows the move. For
example, moving A1 to B2 changes `=Sheet1!$A$1*2` to `=Sheet1!$B$2*2`.
References that depend on the caller's sheet or position keep their
original meaning. Text such as the address in `INDIRECT("A1")` stays as typed.

A name such as `=SUM(Jan:Mar!A1)` uses A1 on every sheet from Jan
through Mar. Inserting a row above A1 on Feb would move just one
of those cells. DataHorizon stops that edit and tells you which name
would change. If the sheets need different layouts, use separate
references such as `=SUM(Jan!A1,Feb!A1,Mar!A1)` before inserting the row.

After deleting a sheet, row or column, check **Issues** for table
names as well as cell addresses. A table can have a calculated column
or totals formula with a broken reference even when no visible grid
cell shows `#REF!`.

## Dynamic Arrays, `LET` & `LAMBDA`

In the formula bar, use ordinary names such as `qty` and `price` for
local variables and parameters. DataHorizon handles the `_xlpm.`
prefix used in XLSX files. If adding sheets or renaming a table would
give a local variable and a table the same name, you may see a suffix
such as `_2` on the variable. Its references change with it.

```formula
=LET(
  items, FILTER(A2:D100, B2:B100 > 2, "None"),
  SORTBY(items, INDEX(items, 0, 4), -1)
)
```

```formula
=MAP(B2:B10, C2:C10, LAMBDA(qty, price, qty * price))
```

If column B contains numbers, `=FILTER(A1:B3,B1:B3>10,"None")` keeps the
rows where column B exceeds 10. Enter it in D1 with space below and to the
right. Use `=ROWS(D1#)` in G1 to count the result rows. When no row matches,
the fallback text occupies one cell. Use `=@B1:B3` in G2 to read the value
from the same row of column B.

- **Spill ranges:** A formula that returns several values fills the empty cells next to it. If any of those cells is occupied or the result would extend past the edge of the sheet, the formula shows `#SPILL!` and no existing data is overwritten.
- **Array functions:** `FILTER`, `SORT`, `SORTBY`, `UNIQUE`, `SEQUENCE`, `RANDARRAY`, `TEXTSPLIT`, `HSTACK`, `VSTACK`, `TAKE`, `DROP`, `TOCOL`, `TOROW`, `WRAPROWS`, `WRAPCOLS`, `GROUPBY`, `PIVOTBY`, `MAP`, `BYROW`, `BYCOL`, `SCAN`, `REDUCE`, `MAKEARRAY`, `ISOMITTED`, and matrix functions (`MMULT`, `MINVERSE`, `MDETERM`, `LINEST`).

Browse all {{count:functions}} implemented functions, with search and category filters, in the [Formula Function Reference](@root/reference/functions.html).

## Fixed arrays

Use a fixed array when a formula should always occupy the same cells.
The first fixed array upgrades the file to native format 17. Keep a copy
before upgrading if you also use an older DataHorizon build.

1. Enter 1, 3 and 5 in A1:A3 and 2, 4 and 6 in B1:B3.
2. Select the blank range C1:C3 starting at C1. Use a visible rectangle
   without merged cells on the source sheet. Clear any list view first.
3. Type `=A1:A3*B1:B3` in the formula bar. Press **Ctrl+Shift+Enter**
   (**Command+Shift+Return** on macOS). C1:C3 shows 2, 12 and 30.
4. Enter `=SUM(C1:C3)` in D1 and press Enter. The result is 44.

The formula goes in the top-left cell even if you finish selecting at
another corner. If that cell already contains the formula, select the
range, open the formula at the top left and use the same shortcut
without changing it. The other cells must have no stored inputs.

To change the formula, choose any result and use **Edit → Select fixed
array**. Edit the formula in the formula bar and press Enter. To remove
the array, select it the same way and choose **Edit → Clear contents**.
Formatting stays in place. You can style individual cells, but changing
one result or inserting a row through the middle of the array will fail.
The tooltip and **View → Read current cell…** identify the whole range.

In the managed CLI use `fixed-array-set C1:C3 '=A1:A3*B1:B3'` or
`fixed-array-delete C1:C3`. In the Python SDK use
`book.set_fixed_array(1, 3, 3, 3, "=A1:A3*B1:B3")` or
`book.delete_fixed_array(1, 3, 3, 3)`.

If a result is larger than the reserved area, only the part that fits is
shown. A single row or column repeats to fill that direction. When several
rows or columns still fall short, the remaining cells show `#N/A`.

## Recalculation & Stored Results

### How Stored Results Work

DataHorizon saves formula results in the workbook file, so a workbook shows its last results as soon as it opens. When you edit a cell, DataHorizon marks the formulas that depend on it and recalculates them in the background, starting with the cells you can see. When a workbook is opened or refreshed after another program changed it directly with SQLite, DataHorizon detects which parts changed and recalculates the affected formulas; it does not rely on triggers inside the file. For the technical details, see [Compatibility & Limits](@root/reference/compatibility-and-limits.html).

Some results are calculated for your session only and are not saved in the file:

- volatile functions (`CELL`, `INDIRECT`, `NOW`, `OFFSET`, `RAND`, `RANDARRAY`, `RANDBETWEEN`, `SHEET`, `SHEETS`, `TODAY`);
- `SUBTOTAL` and `AGGREGATE`, whose results depend on which rows are hidden;
- database functions (`DSUM`, `DCOUNT`, `DGET`, and the others in that group), whose ranges are decided while the formula runs;
- Dynamic Array results and their spill ranges (including `#SPILL!`), formulas that use `LET` or `LAMBDA`, callable `LAMBDA` names, and the `@` and `#` operators;
- results that could not be finished, such as a formula that ran out of time while you were reading it.

Circular references (`#CYCLE!`) and formulas that always exceed a fixed work limit (`#LIMIT!`) **are** saved like other results. The session clock used by `NOW` and `TODAY` advances when you open the workbook, when an edit is committed, and when you ask for a recalculation.

### Calculation Status on the Desktop

The **Formulas** tab shows a calculation badge:

| Badge | Meaning |
| --- | --- |
| **Calc: Background** | Results are calculated in the background as needed. |
| **Calculating…** | An operation is in progress. |
| **Reconcile needed** | The result of an earlier operation is unknown; use **Edit → Reconcile unknown operation**. |

While results are being checked or calculated, the status bar shows progress such as `Verifying stored results…` or `Calculating… N cell(s)`, and visible cells update as results arrive.

To calculate a large range ahead of time, select it and choose **Data → Recalculate selection in background…** (also on the **Formulas** tab). The job can be cancelled; **Data → Operation jobs…** (also on the **Formulas** and **Data** tabs) lists running jobs. **Help → Preview capabilities** shows a short summary of this development preview.

### Calculation from the CLI & Python SDK

Reads can return stored results immediately (`cached`) or wait up to 2 seconds for current results (`fresh`). Scripts can check calculation status, wait up to 30 seconds for pending work, or run an explicit background calculation. These examples are self-contained:

:::tabs[sync=iface]
=== Python SDK
<!-- doc-test: group=calc-sdk -->
```python
from datahorizon.client import LocalService

with LocalService() as client, client.open("calc.dhwb", create=True) as book:
    book.set(1, 1, "40")
    book.set(2, 1, "2")
    book.set(3, 1, "=A1+A2")
    print(book.calculation_status())
    book.wait_for_calculation()
    print(book.read(r1=3, c1=1, r2=3, c2=1, calculation="fresh")["cells"][0]["display"])
```
=== CLI
<!-- doc-test: group=calc-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb set A1 40
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb set A2 2
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb set A3 "=A1+A2"
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb calculation status
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb calculation wait --timeout 10
# Calculate rows 1-3 of column A as a background job and wait for it.
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb calculate --r1 1 --c1 1 --r2 3 --c2 1
PYTHONPATH=service python3 -m datahorizon.cli calc.dhwb read A3 --calculation fresh
```
:::

`calculation wait --recalculate` also advances the session clock and rechecks volatile formulas. On Windows, see [Build & Launch](@root/quick-start/installation.html) for running these commands in PowerShell.

## Differences from Excel

> [!WARNING]
> **These operators and functions do not behave like Excel today.** Formulas typed in DataHorizon and formulas imported from XLSX or ODS files are evaluated with the rules below, and the Conversion Report does not flag them. Use the alternatives in the table when you need Excel's result.
>
> | Formula | DataHorizon | Excel | Alternative that works in DataHorizon |
> | --- | --- | --- | --- |
> | `=-2^2` | `-4` (`^` is applied before unary minus) | `4` | `=(-2)^2` gives `4` |
> | `=2^3^2` | `512` (`^` groups right to left) | `64` | `=(2^3)^2` gives `64` |
> | `="a"="A"` | `FALSE` (`=`, `<>`, `<`, `>` compare text case-sensitively) | `TRUE` | `=LOWER(A2)=LOWER("ABC")` for a case-insensitive test; `=EXACT(A2,"abc")` for an explicit case-sensitive test |
> | `=A1=""` with `A1` blank | `#VALUE!` | `TRUE` | `=LEN(A1)=0` (TRUE for blank cells and empty text) or `=ISBLANK(A1)` (TRUE only for blank cells) |
> | `=IF(A1="","empty","has")` | `#VALUE!` | `"empty"` | `=IF(LEN(A1)=0,"empty","has")` or `=IF(ISBLANK(A1),"empty","has")` |
> | `="a"=1`, `=1=TRUE`, `=A2=5` with text in `A2` | `#VALUE!` (values of different types cannot be compared) | `FALSE` | `=IF(ISNUMBER(A2),A2=5,FALSE)` or `=IFERROR(A2=5,FALSE)` |
> | `="1"+1` | `#VALUE!` (text is not converted to a number) | `2` | `=VALUE("1")+1` gives `2` |
> | `=ERROR.TYPE(x)` where `x` is `#SPILL!` or `#CALC!` | `#N/A` | `9` / `14` | Test with `=ISERROR(x)` or `=ISERR(x)`, which return `TRUE` for these errors |
>
> Lookup and criteria functions such as `MATCH`, `XLOOKUP`, and `COUNTIF` compare text case-insensitively, as Excel does. Comparing a blank cell with a number treats the blank as `0` (`=A1=0` is `TRUE`). `AND` evaluates all of its arguments, so `=AND(ISNUMBER(A2),A2=5)` still returns `#VALUE!` when `A2` holds text; use `IF` as shown above.

## Formula Error Values

| Error | Meaning |
| --- | --- |
| `#DIV/0!` | Division or `MOD` by zero. |
| `#VALUE!` | An operand or argument has the wrong type, or a value cannot be converted. |
| `#REF!` | A deleted sheet, row, or column, or an address outside the grid. |
| `#NAME?` | An unknown function or name, the wrong number of arguments, or an unsupported identifier. |
| `#NUM!` | A number too large to represent, an invalid input (for example `SQRT(-1)`), or an invalid date (for example serial 60, `1900-02-29`). |
| `#N/A` | A lookup found no match (for example `VLOOKUP`, `MATCH`, or `XLOOKUP` without a fallback). |
| `#NULL!` | Two ranges joined with the space (intersection) operator do not overlap. |
| `#SPILL!` | A Dynamic Array result is blocked by existing cells or would extend past the edge of the sheet. |
| `#CALC!` | An empty array, a nested array, or an invalid `LAMBDA` call. |
| `#CYCLE!` | The formula depends on itself (a circular reference). |
| `#LIMIT!` | The formula exceeded the time limit for a read, the formula work limit, or the 4,194,304-cell limit for cells read by one formula. |

> [!NOTE]
> A formula that returns an error keeps its formula text, so you can correct it. Values-only CSV and range exports stop when the selected cells contain formula errors, so errors are not exported as plain text. For errors returned by the service, CLI, and API (such as `STALE_STATE`), see [Error Codes](@root/reference/error-codes.html).
