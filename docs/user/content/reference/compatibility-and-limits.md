This page lists what the **Local Development Preview** can read and write, its size and time limits, how it exchanges data with Excel, OpenDocument, and CSV, and what it does not support yet. For differences in formula results compared with Excel, see [Differences from Excel](@root/guide/spreadsheets/formulas-and-calculation.html#differences-from-excel).

## Native File Format Versions

This build reads and writes native format versions 1 through {{format_version}}. New workbooks start at version {{new_file_format_version}}. A workbook moves to a newer version on the first managed write that uses a feature that version introduced, as the table below shows. The upgrade happens inside that write's transaction, and Undo never moves a workbook back to an older version.

> [!WARNING]
> **Writing to an older workbook upgrades it without asking.** Any managed write (from the desktop app, CLI, SDK, or REST API) to a version 1–8 workbook upgrades it to version 9 or later. After that, builds that only support older versions cannot open it. Opening a workbook whose version this build does not support, for example one saved by a newer build, fails with `FORMAT_VERSION` (HTTP `409`). To look at a file without upgrading it, use **File → Open read-only…** or the CLI `inspect` command. See [Opening, Saving & Sharing Workbooks](@root/guide/interop/files-saving-and-sharing.html) before sharing files with people who use other builds.

| Version | What it adds |
| --- | --- |
| **1** | Typed cells, formulas, cell styles, sheets, operation receipts |
| **2** | Native ISO `date`, `time`, and `datetime` values |
| **3** | Declared lists and portable view settings |
| **4** | Structured tables, constraints, relationships, indexes, and saved query definitions |
| **5** | Stored Python modules and typed macro declarations |
| **6** | Workbook Names and Python event rules |
| **7** | Tracking for imported formulas DataHorizon cannot maintain |
| **8** | Charts (6 types, sheet/table/query sources) |
| **9** | Stored formula results, kept up to date between sessions |
| **10** | Sheet layout: merged cells, row and column sizes, hidden rows and columns, frozen panes, hidden sheets, tab colors |
| **11** | More cell styles (font sizes, underline and strike styles, pattern and gradient fills, 13 border line styles, per-edge border colors, diagonals, rotation, indent, shrink-to-fit) and default styles for whole rows and columns |
| **12** | Custom Excel number formats |
| **13** | Error values as cell inputs, extended defined names (sheet-scoped, expression, and `LAMBDA` names), Excel sheet tables with structured references, and AutoFilter |
| **14** | Cell hyperlinks, comment threads and rich text |
| **15** | Data validation |
| **16** | Conditional formatting |
| **17** | Fixed array formulas and their protected ranges |
| **18** | Sheet sources for SQL and saved views, as SQLite views that other programs can read |

## Limits

### Machine-readable limits: `GET /v1/capabilities`

A running service reports its limits and supported features at `GET /v1/capabilities`. That response is the authoritative source for scripts and integrations; the tables below describe the same values for this build. Key fields:

| Capability field | Value | Meaning |
| --- | --- | --- |
| `format_version` / `supported_format_versions` / `new_file_format_version` | {{format_version}} / 1–{{format_version}} / {{new_file_format_version}} | Native format versions written, read, and used for new files |
| `max_operation_cells` | 10,000 | Cells one ordinary operation can change |
| `max_viewport_cells` | 4,096 | Cells one `range` read returns |
| `max_clipboard_cells` | 10,000 | Cells one copy can read |
| `max_request_bytes` | 4 MiB | Largest JSON request body |
| `query_result_rows` / `query_result_values` / `query_spool_bytes` | 100,000 / 1,000,000 / 64 MiB | Largest SQL query result |
| `managed_sql` / `managed_sql_matrix` | `true` / statement types, limits and exclusions | [Managed SQL changes](@root/guide/relational/sql-queries-and-views.html#changing-records-with-sql) to registered structured tables |
| `max_bindings` | 16 | Python event rules per workbook |
| `macro_worker_seconds` | 2 | Time budget for one macro run |
| `max_names` | 1,024 | Defined names per workbook |
| `max_sheet_tables` | 256 | Excel sheet tables per workbook |
| `max_fixed_arrays` | 256 | Fixed arrays per workbook |
| `max_fixed_array_cells` / `max_fixed_array_cells_per_workbook` | 65,536 / 262,144 | Cells per fixed array and across all fixed arrays |
| `max_charts` | 64 | Charts per workbook |
| `max_upload_bytes` | 48 MiB | Largest uploaded XLSX/ODS file |
| `max_import_cells` / `max_export_cells` | 1,000,000 | Cells in one whole-workbook import or export |
| `max_open_workbooks` / `max_open_handles` | 8 / 128 | Workbooks and handles one service keeps open |
| `max_concurrent_copies` | 2 | Native copies (**Save a copy**) in progress at once in one service |
| `max_merges_per_sheet` / `max_merges_per_workbook` | 10,000 / 65,536 | Merged ranges |
| `max_frozen_rows` / `max_frozen_columns` | 64 / 26 | Frozen panes |

### Size and time limits

| Area | Limit |
| --- | --- |
| **Cell content** | Up to 64 KiB of UTF-8 text or formula per cell |
| **Formulas** | Up to 1,024 tokens and 128 levels of nesting; one formula can read up to 4,194,304 stored cells |
| **Sheet layout** | Up to 10,000 merges per sheet (65,536 per workbook); up to 64 frozen rows and 26 frozen columns |
| **Cell styles** | Up to 4,096 distinct styles and 16,384 row or column style ranges per sheet; XLSX export of up to 64,000 distinct cell formats |
| **Custom number formats** | Up to 512 characters per format code |
| **Defined names and sheet tables** | Up to 1,024 defined names and 256 Excel sheet tables per workbook |
| **SQL sources and saved views** | 64 sources with up to 254 columns each, and 64 views, nested up to 8 deep; 64 KiB of SQL per view, up to 256 KiB after `*` is replaced |
| **Clipboard** | Up to 10,000 cells and 4 MiB per copy or paste (3 MiB for pasted plain text) |
| **CSV import** | Up to 10,000 records **and** 10,000 cells in total (1,000 records × 11 fields is rejected); 3 MiB of text; 64 KiB per cell |
| **XLSX / ODS import and export** | Files up to 48 MiB to upload; up to 1,000,000 cells per whole-workbook import or export; whole-workbook export reads native files up to 2 GiB |
| **Charts** | 64 charts per **workbook** (not per import); 64 series per chart; 1,000 slices per pie chart; 64 × 48 to 4,096 × 4,096 pixels; 30 seconds to resolve or render |
| **Python code** | Up to 16 modules, 32 macros per module, 32 parameters per macro, 128 KiB of source per module, 2 MiB of code in total; 16 event rules; 2 seconds per macro or rule run; 128 KiB of macro arguments; 4,096 cells per `ctx.values()` call |
| **SQL queries** | SQL text up to 64 KiB; up to 64 `:name` parameters; results up to 100,000 rows, 1,000,000 values, and a 64 MiB result spool; the private copy of the workbook may take 10 seconds, plus one for each 10 MB of the file |
| **Jobs that list or search cells** | Up to 100,000 cells and a 64 MiB result spool per operation job; the private copy of the workbook may take 10 seconds, plus one for each 10 MB of the file, and the rest of the job 60 seconds; the job stops with `STALE_STATE` if the workbook changes during the copy |
| **Table and query export** | Up to 10,000 values (including headers) and 4 MiB per export |
| **Save a copy** | The copy and its checks may take 10 seconds, and one more for each 10 MB of the workbook, but at most 15 minutes. After that it fails with `TIMEOUT`. Others can go on editing meanwhile. |
| **Inline JSON requests** | 4 MiB per request; use the staged upload and export jobs for whole XLSX/ODS workbooks |

## Interchange Feature Matrix

| Feature | Native `.dhwb` | XLSX | ODS | CSV |
| --- | --- | --- | --- | --- |
| **{{count:functions}} implemented worksheet functions** | Calculated | Function names and prefixes translated | OpenFormula and supported Calc extensions translated | Values only |
| **{{count:unmatched_functions}} Excel functions not implemented yet** | Kept as written (`#NAME?` when calculated) | Mixed import uses a usable saved result when available | Check the report for formulas kept, converted or omitted | Values only |
| **Dynamic arrays and `LET` / `LAMBDA`** | Calculated each session; results are not stored in the file | Supported dynamic formulas use Excel array metadata and `_xlfn.` names | Mapped where supported; otherwise reported | Values only |
| **[Fixed arrays](@root/guide/interop/import-and-export.html#fixed-arrays)** | Protected ranges in v17 | Supported whole-workbook array formulas | Supported whole-workbook matrix formulas | Values only |
| **[Defined names](@root/guide/interop/import-and-export.html#formula-names)** | Up to 1,024 | Relative references can need approximation | Sheet-dependent names may refer to the first sheet | Values only |
| **Excel sheet tables, AutoFilter, error values** | Up to 256 tables | Supported features preserved | Structured references become A1 references | Values only |
| **Data validation and conditional formatting** | Rule definitions | Supported whole-workbook rules | Supported whole-workbook rules | Omitted |
| **Custom number formats and serial date import** | Full | Full round-trip (`native` or `serial` date import) | Full round-trip | Omitted |
| **Cell styles and row/column default styles** | Full | Theme colors resolved and named styles flattened | Some patterns, dash styles and trailing blank cells use approximations shown in the report | Omitted |
| **Hyperlinks, comments and rich text** | Kept | Check the report for lost formatting | Calc can display a formatted link label as plain text | Cell text only |
| **Sheet layout (merges, sizes, hidden rows/columns, frozen panes, tab colors)** | Full | Full round-trip | Full round-trip | Omitted |
| **Charts from sheet ranges** | Full (6 types) | Native Excel chart | Native ODS chart | Omitted |
| **Charts from tables, queries or views** | Full | Skipped and reported | Skipped and reported | Omitted |
| **Structured tables, relationships, saved query definitions, sheet sources, saved views** | Full | Omitted and reported | Omitted and reported | Omitted |
| **Python modules, macros, and event rules** | Full (inactive until approved) | Omitted and reported | Omitted and reported | Omitted |

## Known Differences and Preview Caveats

- **Formula semantics:** Some operators and comparisons behave differently from Excel (operator precedence, case-sensitive `=`, and blank or mixed-type comparisons). See [Differences from Excel](@root/guide/spreadsheets/formulas-and-calculation.html#differences-from-excel).
- **Calendar and clock:** DataHorizon uses the real Gregorian calendar, so serial 60 (`1900-02-29`, which Excel treats as a valid date) returns `#NUM!`; results match Excel for dates from `1900-03-01` on. `TODAY()` and `NOW()` use UTC. XLSX files that use the `1904` date system import correctly.
- **No locale guessing:** `DATEVALUE`, `TIMEVALUE`, `VALUE`, `DOLLAR`, and `TEXT` use invariant English formatting rather than your operating system's locale.

### LibreOffice Calc

Check the [Calc transfer guidance](@root/guide/interop/import-and-export.html#sharing-workbooks-with-libreoffice-calc)
when a saved result differs from a recalculated formula or an ODS file
shows many formatting warnings. The report counts affected positions.
For example, 11 rows with 16,382 trailing blanks each can produce
180,202 formatting approximations. Those blanks use inherited formatting
and do not count toward the stored-cell limit.

### Data validation

[Data Validation](@root/guide/spreadsheets/data-validation.html) supports up to 1,024 rules per sheet, 8,192 per workbook, 256 rectangles per rule and 512 KiB of encoded rules per sheet. Each operand allows 8,192 characters, a title 64 and a message 1,024. Use whole-workbook XLSX or ODS transfer to preserve rules. Review the conversion report for omitted or changed settings.

[Conditional Formatting](@root/guide/spreadsheets/conditional-formatting.html) supports 1,024 rules and 512 KiB per sheet, 8,192 rules per workbook, 256 areas per rule, 32 overlapping rules per cell and up to 10,000 cells of new statistics per read. Rules that exceed evaluation limits show a diagnostic.

### Arrays

XLSX dynamic arrays support a subset of expressions and up to 65,536
results per array. Create [fixed arrays](@root/guide/spreadsheets/formulas-and-calculation.html#fixed-arrays)
in the grid, managed CLI or SDK. Native format 17 stores their formulas and
bounds. Whole-workbook XLSX and ODS transfers preserve supported fixed
formulas. See [import and export](@root/guide/interop/import-and-export.html#fixed-arrays)
for selection and cache limits.

### Not supported

These features are not available in this preview:

- **Printing and page setup** (print areas, headers and footers, page breaks, print preview). Export to XLSX or ODS and print from another application.
- Custom Python worksheet functions (UDFs).
- Schema changes, transaction control and writes to sheet cells or internal metadata through managed SQL.
- Network access from other computers (TLS, mTLS, password authentication), several people editing at once over a network, and signed installers.

## Technical Details

This section describes how DataHorizon stores calculation results. You do not need it for everyday work.

- **Stored results (format version 9 and later):** Formula results are stored in derived tables whose names start with `dh_calc_`, together with calculation version {{calculation_version}}. When a workbook is opened or refreshed, DataHorizon compares 64-row SHA-256 digests of the stored inputs, and a `sheets_digest` that covers sheets, defined names, and Excel sheet tables, with the stored values. Results whose inputs changed, for example through a direct SQLite edit, are marked out of date and recalculated. Python rules skipped by the external edit are not run.
- **Background calculation:** A background worker recalculates out-of-date results and stores them. The calculation index tracks up to 140,000 linked formulas; formulas beyond that are calculated for the session when needed instead of being stored, and the calculation status reports `index_cap_reached`.
- **Session-only results:** Results that cannot be stored, such as dynamic arrays, `LET` / `LAMBDA`, formulas that exceed a time budget, and values over the 8 MiB result cache, are calculated for the current session only.
- **Read-only opens of older files:** Opening a version 1–8 workbook read-only uses a private temporary calculation store that is deleted when the workbook closes, so the file is not changed.
- **Layout and style storage:** Row and column sizes, hidden ranges, and default styles are stored as run-length ranges in `dh_objects`, which is limited to 2,048 rows and 16 MiB in total per workbook.
