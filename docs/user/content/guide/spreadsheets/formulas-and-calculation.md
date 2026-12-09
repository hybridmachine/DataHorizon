DataHorizon ships a zero-dependency formula engine implementing **495 / 532 (93.0%)** of Microsoft's published Excel worksheet function catalog—including 100% parity in 8 of 15 categories, workbook/sheet-scoped defined names (including callable `LAMBDA` names), Excel sheet tables with ECMA-376 structured references, Dynamic Arrays with spill ranges, `LET`/`LAMBDA`, matrix algebra, and a persistent v9+ stored calculation engine (`CALCULATION_VERSION = 10`).

## Writing Formulas Faster

### 1. Clickable Cell & Range References

Start a cell with `=` and click any cell or drag across a range on the current sheet (or another sheet) to insert its reference directly into your formula:

![Formula editing with color-coded cell reference highlights on the grid](@root/assets/img/formula-pointing.png)

- Each referenced cell or range is outlined on the grid with a matching syntax highlight color in the formula bar.
- Press <kbd>F4</kbd> while your cursor is on or adjacent to a cell reference to cycle through `A1` → `$A$1` → `A$1` → `$A1`.
- Clicks pass cleanly through floating chart overlays while formula reference pointing is active.

### 2. Inline Function Helper Dialog

Whenever you type a function name followed by `(` (for example `=XLOOKUP(` or `=SUM(`) or accept a function from autocomplete, the non-modal **Function Helper** dialog opens directly below the active cell:

![Inline Function Helper dialog showing synchronized parameter fields and catalog docs](@root/assets/img/function-helper.png)

- **Live synchronized parameter fields:** Type values into the parameter boxes or click/drag ranges on the grid—both the cell editor and the formula bar update live.
- **Built-in documentation pane:** Shows the function's signature, summary, coercion rules, and executable examples straight from the live `/v1/functions` catalog.
- **Dismiss or toggle anytime:** Click **×** (top right) to hide the helper for the current edit without cancelling your formula. Uncheck **Show on function edit** to disable auto-opening, or toggle it back on later in **App Settings → Formulas**.

### 3. Trace Precedents & Dependents

On the **Formulas** tab of the Command Band, click **Trace Precedents** or **Trace Dependents** to inspect which cells feed into (or depend on) the active cell, with clickable navigation through the dependency chain.

## Formula Syntax, Operators & References

| Feature | Syntax Examples | Notes |
| --- | --- | --- |
| **Arithmetic & power** | `+`, `-`, `*`, `/`, `^`, unary `+`/`-` | Power `^` is right-associative and binds tighter than unary minus (`-2^2` = `-4`). |
| **Postfix percent** | `=200*15%`, `=50%+25%` | Divides the preceding operand by 100 (`15%` → `0.15`). |
| **Text concatenation** | `=A2 & " (" & B2 & ")"` | Scalar text joining. |
| **Comparisons** | `=`, `<>`, `<`, `>`, `<=`, `>=` | Text comparisons are case-sensitive in base comparisons; strict type rules avoid silent text-to-number guesses. |
| **Cell & rectangle ranges** | `A1`, `$A$1`, `D2:D100`, `'Q1 Sales'!B2:C50` | Sheet names with spaces or apostrophes use single quotes (doubling internal `'`). |
| **Whole-column & whole-row** | `A:C`, `1:10` | Sparse streaming—only stored cells are scanned. |
| **3D sheet ranges** | `Sheet1:Sheet3!B2:B10` | Aggregates across consecutive sheets in sheet tab order. |
| **Unions & intersections** | `(A1:B2, C3:D4)`, `A1:C5 B2:D6` | Space intersection returns `#NULL!` when ranges are disjoint. |
| **Array constants** | `{1,2;3,4}` | Comma separates columns; semicolon separates rows. |
| **Defined names (v13)** | `=TaxRate * D2`, `=SUM(SalesData)`, `=DOUBLE(A2)` | Workbook- or sheet-scoped range, constant, expression, or callable `LAMBDA` names; sheet scope shadows workbook scope. |
| **Structured table references (v13)** | `=SUM(Sales[Amount])`, `=[@Qty]*[@Price]`, `=Sales[#Totals]` | ECMA-376 references over native Excel sheet tables (`[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`, column spans). |
| **Dynamic spill & `@`** | `=SORT(UNIQUE(A2:A100))`, `=SUM(E2#)`, `=@A1:A5` | `A1#` references an entire spill region; `@` forces implicit scalar intersection. |

## Defined Names & Name Manager (v13)

Open **Formulas → Name Manager** to create, inspect, and edit up to **1,024** defined names per workbook:

- **Range names:** Point to a cell or rectangular range (workbook-scoped or scoped to a specific sheet) and track structural row, column, and sheet edits automatically.
- **Expression & callable `LAMBDA` names:** Store reusable constants (`=0.0825`), relative-anchored expressions, or named `LAMBDA` functions (e.g. `DOUBLE` defined as `=LAMBDA(x, x*2)` and called as `=DOUBLE(B2)`).
- **Scoping, comments & visibility:** Sheet-scoped names shadow workbook-scoped names of the same identifier on that sheet. Each name supports an optional comment and `hidden` flag, and round-trips cleanly with XLSX (`<definedNames>`) and ODS (`<table:named-expressions>`).

## Dynamic Arrays, `LET` & `LAMBDA`

DataHorizon supports modern Excel array formulas and functional programming natively:

```formula
=LET(
  items, FILTER(A2:D100, B2:B100 > 2, "None"),
  SORTBY(items, INDEX(items, 0, 4), -1)
)
```

```formula
=MAP(B2:B10, C2:C10, LAMBDA(qty, price, qty * price))
```

- **Spill ranges:** Formulas returning multi-cell arrays spill into adjacent empty cells. If any destination cell is occupied or out of grid bounds, the formula reports `#SPILL!` without overwriting existing data.
- **Helper functions:** Full support for `FILTER`, `SORT`, `SORTBY`, `UNIQUE`, `SEQUENCE`, `RANDARRAY`, `TEXTSPLIT`, `HSTACK`, `VSTACK`, `TAKE`, `DROP`, `TOCOL`, `TOROW`, `WRAPROWS`, `WRAPCOLS`, `GROUPBY`, `PIVOTBY`, `MAP`, `BYROW`, `BYCOL`, `SCAN`, `REDUCE`, `MAKEARRAY`, `ISOMITTED`, and matrix math (`MMULT`, `MINVERSE`, `MDETERM`, `LINEST`).

Browse all **495 implemented functions** (with live search and category filters) in the [Formula Function Reference](../../reference/functions.html).

## Native Stored Calculation Engine & Freshness

DataHorizon persists storable formula results in `dh_calc_*` tables (`CALCULATION_VERSION = 10`, native format **v9–v13**) alongside **64-row sum-mode SHA-256 input digests** and a `sheets_digest` (covering sheet metadata, defined names, and Excel sheet tables) so workbooks reopen with cached values ready immediately and stay coherent even after direct external SQLite edits:

{{svg:calculation-store-flow|Stored calculation cache, digest delta updates, and background recalculation}}

- **Stored calculation mode & read contract:** Workbook metadata (`GET /v1/workbooks/{wb}` / `POST /v1/open`) reports `"calculation": "stored"`. Range reads (`POST /v1/workbooks/{wb}/range` and CLI `read --calculation`) choose `"cached"` (returns immediately and registers the visible range) or `"fresh"` (waits up to 2 s for fresh results). A three-tier preemptive background worker prioritizes fresh waiters → visible viewports → background sheet scans, while the desktop refreshes tiles in place as the calculation generation advances and shows live progress (`Verifying stored results…`, `Calculating… N cell(s)`) in the status bar.
- **Managed edits:** Commit an incremental digest delta in microseconds, mark pending invalidation roots in an interval-tree dependency index (up to 140,000 linked formulas with deterministic overflow handling), and wake the recoverable background calculation worker.
- **Direct SQLite edits:** On Open or Refresh, DataHorizon verifies 64-row block digests and `sheets_digest` and automatically clears stale results for any externally modified blocks, names, or sheet tables—no triggers or SQLite callbacks required.
- **Session-local overlay (never stored on disk):** Volatile functions (`CELL`, `INDIRECT`, `NOW`, `OFFSET`, `RAND`, `RANDARRAY`, `RANDBETWEEN`, `SHEET`, `SHEETS`, `TODAY`), dynamic-array spills, 3D references, `LAMBDA` closures, `#LIMIT!`, and `#CYCLE!` results evaluate fresh in a per-session overlay whose UTC clock advances on open, commit, or explicit recalculate.
- **Status, wait & explicit background jobs:** Automation clients can poll `GET /v1/workbooks/{wb}/calculation/status` or wait up to 30 s via `POST /v1/workbooks/{wb}/calculation/wait` (CLI `calculation status` / `calculation wait`, SDK `calculation_status()` / `wait_for_calculation()`). On the desktop, select any heavy formula range and click **Data / Formulas → Recalculate selection in background…** to evaluate large spans with cancellation support.

## Formula Error Codes

| Error | Meaning |
| --- | --- |
| `#DIV/0!` | Division by zero or modulo by zero. |
| `#VALUE!` | Wrong operand/argument type or invalid syntax/coercion. |
| `#REF!` | Deleted sheet, row, or column, or out-of-grid address. |
| `#NAME?` | Unrecognized function name, wrong arity, or unsupported identifier. |
| `#NUM!` | Non-finite numeric overflow, invalid domain (e.g. `SQRT(-1)`), or invalid Gregorian date (e.g. serial 60 / `1900-02-29`). |
| `#N/A` | Lookup found no match (e.g. `VLOOKUP`, `MATCH`, `XLOOKUP` without fallback). |
| `#NULL!` | Disjoint range intersection (space operator). |
| `#SPILL!` | Dynamic array spill area is blocked by existing cells or extends off-grid. |
| `#CALC!` | Empty array, nested array, or invalid `LAMBDA` evaluation. |
| `#CYCLE!` | Circular formula dependency detected. |
| `#LIMIT!` | Formula exceeded the read time budget, AST work cap, or 4,194,304 streamed-cell budget. |

> [!NOTE]
> Formula errors always keep your original editable formula source intact—they never replace your formula with an invented value. Note that values-only CSV/range exports block while selected cells contain formula errors so errors are not silently exported.
