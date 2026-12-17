DataHorizon imports and exports **Excel (`.xlsx`)**, **OpenDocument Spreadsheet (`.ods`)**, and delimited text (**`.csv`**, **`.tsv`**, **`.txt`**). Every import shows a review first, and the Conversion Report lists anything that is converted, approximated, or left out.

{{svg:staged-job-lifecycle|Staged upload, conversion report review, explicit Apply, and durable receipt lifecycle}}

## Importing Files

Choose **File → Import…**. DataHorizon picks the format from the file extension and shows a review before it changes your workbook.

### Excel (`.xlsx`) and OpenDocument (`.ods`)

1. **Choose which sheets to import:**
   - **One sheet at the selected cell** places the source sheet's A1 at the selected cell. Check the destination and the counts of cells, charts and attachments. Links and notes can come from otherwise blank cells. One **Undo** reverses the import.
   - **All sheets** prepares the whole file in the background. Choose **Replace this empty workbook** or **Add as new sheets**. Replace requires a single blank sheet with no saved settings, workbook objects, or Undo or Redo history. Even a tab color or a cell far outside the visible grid can block replacement. Choose Add to keep your existing sheets.
2. **Choose how to import formulas:**
   - **Formulas where possible, values otherwise** (`mixed`) keeps formulas DataHorizon can calculate using its {{count:functions}} implemented functions. For other formulas, it uses the result saved in the file when available. This is the default in the desktop app and the CLI.
   - **Keep every formula** (`formulas`) retains formulas, including calls to the {{count:unmatched_functions}} Excel functions DataHorizon does not implement yet. Unsupported functions show `#NAME?`. Function names and prefixes may change as DataHorizon translates between formats. This is the default for the REST API when a request omits `mode`.
   - **Values only** (`values`): imports the last calculated values without formulas.
3. **Choose how to import Excel serial dates** (XLSX only):
   - **Convert date-formatted serials to native dates** (`native`, the default): date- and time-formatted serial numbers become DataHorizon `date`, `time`, and `datetime` values. Both the `1900` and `1904` Excel date systems are handled. Elapsed durations such as `[h]:mm:ss` stay numeric.
   - **Keep numeric serials (display with format code)** (`serial`): keeps the serial numbers and their number formats.
4. **Review the Conversion Report.** Expand an entry to see examples of affected sheets or cells. The groups show formulas kept but not calculated, items left out, approximations and conversions. Open **Details** for the conversion rules. Choose **Apply** to import or **Cancel** to leave your workbook unchanged. Importing all sheets clears Undo history.

![Workbook Import Review dialog showing sheet summary, scope, and Conversion Report before Apply](@root/assets/img/import-review.png)

### CSV, TSV, and TXT

- **Encoding and delimiter:** Choose **UTF-8 (BOM accepted)**, **UTF-16 (BOM required)**, **Windows-1252**, or **Latin-1**, and a **Comma**, **Semicolon**, **Tab** (the default for `.tsv`), or **Pipe** delimiter. Bytes that are invalid for the chosen encoding stop the preview instead of being replaced.

**Column types:** Every column is Text by default, which keeps values such as `00123` exactly. In the **CSV column types** dialog, choose a type per column:

| Type in the dialog | Service name | Accepts |
| --- | --- | --- |
| Text (preserve exactly) | `text` | Anything (default) |
| Number (invariant decimal) | `number` | `1234.5` |
| Boolean (TRUE/FALSE) | `boolean` | `TRUE`, `FALSE` |
| Date YYYY-MM-DD → native date | `date_iso` | `2026-11-07` |
| Date M/D/YYYY → native date | `date_mdy` | `11/7/2026` |
| Date D/M/YYYY → native date | `date_dmy` | `7/11/2026` |
| Time HH:MM:SS | `time_iso` | `14:30:00` (ISO only) |
| Datetime YYYY-MM-DDTHH:MM:SS | `datetime_iso` | `2026-11-07T14:30:00` |
| Date in conversion profile | `date_locale` | A date in the selected profile's format |
| Datetime in conversion profile | `datetime_locale` | A date and time in the selected profile's format |
| Timestamp normalized to UTC | `timestamp_utc` | A date and time with an explicit offset (`Z` or `+02:00`), stored as UTC |

The month/day orders apply to dates only; times must use the ISO `HH:MM:SS` form. The profile types use the **Explicit conversion profile** setting (`invariant`, `en_US`, `de_DE`, or `fr_FR`). Check **First record is a header; keep it as Text** if the first row holds column names.

- **No silent fallback:** If any value fails conversion, the review shows where, and **Apply** stays disabled until you change that column back to Text or fix the setting.
- **Size limits:** A CSV import can have at most **10,000 records and at most 10,000 cells in total**. For example, 1,000 records with 11 fields each (11,000 cells) are rejected. Other limits: 3 MiB of raw and decoded text, 64 KiB per cell.

## Exporting Files

Choose **File → Export…** and pick the file type in the save dialog (Excel workbook `.xlsx`, OpenDocument spreadsheet `.ods`, or CSV):

- **Whole workbook with formulas (XLSX or ODS)** runs in the background. DataHorizon checks the size and SHA-256 checksum of the temporary file, then shows the Conversion Report. Expand an item to see affected cells. For example, an unsupported formula may survive in XLSX but leave an empty cell in ODS. Choose **Save export** to accept the changes or **Cancel** to keep the existing destination. Pressing Return cancels. Your native workbook stays unchanged.
- **Whole workbook with calculated values** saves current results in place of cell formulas. An error can block this choice. Correct the error or review the formula export.
- **Selection (CSV, XLSX, or ODS):** Exports the selected cells. A values-only CSV export stops if any selected cell has a formula error, so errors are not written out as text.
- **Overwrite protection** covers the open workbook and its SQLite recovery files. For example, when exporting from `report.dhwb`, keep `report.dhwb-journal`, `report.dhwb-wal` and `report.dhwb-shm` free for SQLite. The app rejects these destinations even when the files are absent. The same rule applies to CLI reports and SVG output, including with `--overwrite`.

### Keeping dates and times in CSV

When a selection or filtered list contains native dates or times,
DataHorizon saves a companion file beside the CSV. For example, keep
`orders.csv` and `orders.csv.dh-types.json` together. The companion
distinguishes a date from ordinary text that looks identical.
Leave **Restore date/time types from the companion file** selected on
import to restore those types. Editing the CSV can invalidate the match.

Choose a new filename if the companion already exists. DataHorizon
checks both files before saving and writes the companion first. If
the CSV cannot be saved, the error shows the companion's location.
Keep it separate from any older CSV and retry with a new filename.

## What Each Format Keeps

| Feature | Native `.dhwb` | XLSX / ODS | CSV |
| --- | --- | --- | --- |
| Typed values and leading zeros | Kept | Kept | Untyped text; empty values, NULL, and blanks all become an empty field |
| Formulas | Kept and calculated | Supported formulas are mapped to Excel or OpenFormula. Check the report for formulas left out or kept without calculation. | Values only |
| Error values, defined names, Excel sheet tables, AutoFilter | Kept | Kept (structured references become A1 references in ODS) | Values only |
| Cell styles, row and column default styles, custom number formats | Kept | Kept, with approximations reported (theme colors resolved, named styles flattened, patterns, gradients, 13 border line styles, diagonals, up to 64,000 styles) | Omitted |
| Sheet layout: merges, row and column sizes, hidden rows and columns, frozen panes, hidden sheets, tab colors | Kept | Kept | Omitted |
| Charts that use sheet ranges (6 types) | Kept | Kept as native Excel or ODS charts | Omitted |
| Charts that use a structured table or SQL query | Kept | Skipped and listed in the Conversion Report | Omitted |
| Python modules and rules, structured tables, SQL queries, relationships | Kept | Omitted and listed in the Conversion Report; imported files never run code | Omitted |

### Sharing workbooks with LibreOffice Calc

Choose **Formulas where possible, values otherwise** to keep supported
formulas editable. If B1 contains `=CEILING(A1,2)`, try changing A1
from 5.5 to 7.5 in a copy of the workbook.
The result should change from 6 to 8. Undo the edit after checking.

Choose **Values only** to import saved results without recalculating
formulas. Saved results can be out of date. A Calc file may contain `#NAME?` for
`=ISOMITTED(A5)`. When you keep the formula, DataHorizon returns
`FALSE` because the formula supplies a reference even when A5 is blank.

An ODS import can report thousands of formatting approximations on
an almost empty sheet. Calc sometimes repeats the default font across
blank cells to the last column, XFD. When DataHorizon skips that padding,
new entries can pick up a row or column's fill or number format, even
where Calc used the default style. Importing one sheet into an existing
range leaves the destination cells under that padding untouched.

Choose **All sheets** to keep supported validation and conditional
formatting rules. After import, check a drop-down list and edit a value
across a formatting threshold. For example, a rule for values greater
than 100 should change the appearance of a cell when you enter 101.

When exporting ODS, check the Conversion Report for hyperlink warnings.
Calc can show a formula result, a formatted label or a label with repeated
spaces as plain text without a link. It may show the URL for an empty
label. To keep the formula in your native workbook and share its text
as a link, try **Whole workbook with calculated values**. Use a simple
label such as `Project site` and check the link in Calc.

### Formula names

A named formula can refer to a fixed cell or use an offset from the
cell where you enter it. For example, a fixed `=Sheet1!A1*2` can appear
as `=Sheet1!$A$1*2` in the exported file. The native formula stays as
you wrote it.

Check the **Conversion Report** for names marked **approximated**.
Excel export can run out of room above or to the left of A1 when
converting offsets. In ODS, a workbook name that depends on which
sheet uses it can refer to the first sheet instead. If the name
should always use one sheet, include that sheet in the formula.

### Dynamic arrays in Excel files

Suppose B1 contains `=SEQUENCE(A1)` and A1 contains 3. With **Mixed** or
**Formulas**, a supported Excel dynamic array recalculates B1 through B3.
Changing A1 to 5 extends the result through B5. If B4 already contains data,
B1 shows `#SPILL!`. Move or clear the blocking value to let the result expand.
**Values** keeps the numbers last saved in the file, even if they are stale.

Use a whole-workbook formula export to keep references such as `=SUM(B1#)`.
The exported file asks Excel to recalculate when it opens. Check the
Conversion Report for unsupported expressions.

### Fixed arrays

Choose **whole workbook** when importing Excel Ctrl+Shift+Enter formulas
or ODS matrix formulas. Formulas and Mixed modes recalculate supported
arrays and keep their fixed size. Values mode keeps the results saved by
the source application, which may be out of date. A selected-sheet import
reports the conversion and does not create fixed arrays.

To export a formula, include the entire array and its inputs. Selecting
only part of an array stops the export with `FIXED_ARRAY_EXPORT`. ODS
also stops if it cannot translate a fixed formula. Export calculated values
to share just the results. Excel what-if data tables still use cached
results when available. Check the Conversion Report before relying on them.

See [Compatibility & Limits](../../reference/compatibility-and-limits.html) for format details and size limits.

## Importing and Exporting from the CLI

`import-spreadsheet` imports into an existing workbook, so run `create` first. Before importing, it prints the Conversion Report and asks for confirmation. In a script, pass `--yes`:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=interchange-cli -->
```sh
# Make a small workbook and export it to XLSX and ODS
PYTHONPATH=service python3 -m datahorizon.cli report.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli report.dhwb set A1 "Total"
PYTHONPATH=service python3 -m datahorizon.cli report.dhwb set B1 '=SUM(2,3)'
PYTHONPATH=service python3 -m datahorizon.cli report.dhwb export-spreadsheet report.xlsx --overwrite
PYTHONPATH=service python3 -m datahorizon.cli report.dhwb export-spreadsheet report.ods --overwrite

# Import the XLSX file into a new workbook without a prompt
PYTHONPATH=service python3 -m datahorizon.cli imported.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli imported.dhwb import-spreadsheet report.xlsx --mode mixed --date-mode native --yes
PYTHONPATH=service python3 -m datahorizon.cli imported.dhwb read B1
```
=== Windows (PowerShell)
<!-- doc-test: group=interchange-cli -->
```powershell
$env:PYTHONPATH = "service"
# Make a small workbook and export it to XLSX and ODS
python -m datahorizon.cli report.dhwb create
python -m datahorizon.cli report.dhwb set A1 "Total"
python -m datahorizon.cli report.dhwb set B1 "=SUM(2,3)"
python -m datahorizon.cli report.dhwb export-spreadsheet report.xlsx --overwrite
python -m datahorizon.cli report.dhwb export-spreadsheet report.ods --overwrite

# Import the XLSX file into a new workbook without a prompt
python -m datahorizon.cli imported.dhwb create
python -m datahorizon.cli imported.dhwb import-spreadsheet report.xlsx --mode mixed --date-mode native --yes
python -m datahorizon.cli imported.dhwb read B1
```
:::

Without `--yes`, the CLI asks `Import 2 cells into 1 sheet? [y/N]` on `stderr`. If standard input has no answer (as in most scripts), nothing is imported, the CLI prints `CONFIRMATION_REQUIRED` and exits with code `2`:

<!-- doc-test: group=interchange-cli expect=2 expect-code=CONFIRMATION_REQUIRED -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli imported.dhwb import-spreadsheet report.xlsx --add-sheets < /dev/null
```

Other `import-spreadsheet` options:

- `--add-sheets` adds the imported sheets after the existing ones instead of filling an empty workbook. Sheet names must not collide.
- `--report-json report.json` also writes the full Conversion Report as JSON.
- `--local` lets a service on the same computer read the source file by path instead of uploading it.

`import-spreadsheet` on a workbook path that does not exist fails with `NOT_FOUND` ("Workbook file does not exist"). The CLI does not import CSV files; use the desktop app or the REST CSV endpoints.
