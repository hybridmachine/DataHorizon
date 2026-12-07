DataHorizon supports importing and exporting **Excel (`.xlsx`)**, **OpenDocument Spreadsheet (`.ods`)**, and delimited text (**`.csv`**, **`.tsv`**, **`.txt`**) with explicit conversion previews so data is never silently dropped or misinterpreted.

{{svg:staged-job-lifecycle|Staged upload, conversion report review, explicit Apply, and durable receipt lifecycle}}

## Importing Files (`File → Import…`)

DataHorizon detects the format from the filename extension automatically and shows a review dialog before modifying your workbook.

### Excel (`.xlsx`) & OpenDocument (`.ods`)

1. **Choose scope:**
   - **One sheet** — imports into the active sheet starting at your selected cell (bounded inline path).
   - **All sheets** — streams the file to a staged upload, prepares a background job, and lets you choose either **Replace this empty workbook** (offered when the workbook is empty) or **Add as new sheets**.
2. **Choose formula mode:**
   - **Formulas where possible, values otherwise (`mixed`, default):** Keeps every formula DataHorizon can evaluate (all 495 implemented functions) and substitutes Excel's cached value for unsupported functions while preserving the formula report.
   - **Keep every formula (`formulas`):** Preserves all formulas verbatim (even the 37 unimplemented Excel functions, restoring `_xlfn.` prefixes on re-export).
   - **Values only (`values`):** Imports evaluated values without formulas.
3. **Review the Conversion Report:** Grouped by severity (*formulas kept but not calculated*, *left out*, *approximated*, *converted*) with exact sheet names and cell counts—click **Apply** once reviewed, or **Cancel** to release staged uploads cleanly without touching the workbook.

### Strict CSV / TSV / TXT Review

![Workbook Import Review dialog showing sheet summary, scope, and Conversion Report before Apply](@root/assets/img/import-review.png)

- **Encoding & delimiter:** Explicit **UTF-8** (optional BOM), **UTF-16** (required BOM), **Windows-1252**, or **Latin-1** decoding, with **Comma**, **Semicolon**, **Tab** (default for `.tsv`), or **Pipe** delimiters. Strict decoding errors stop the preview rather than silently inserting replacement characters.
- **Explicit column typing:** Text is the default (preserving leading zeros like `00123`). Per-column overrides let you choose **Number**, **Boolean**, or native **ISO / M-D-Y / D-M-Y Date / Time / Datetime**, plus a **First record is header** toggle.
- **Zero silent fallback:** If any cell fails conversion or is ambiguous, DataHorizon reports its exact location and keeps **Apply** disabled until you switch that column back to Text or fix the setting.
- **Bounds:** CSV previews support up to 10,000 records/fields, 3 MiB raw/decoded UTF-8, 64 KiB per cell, and 4 MiB JSON payloads.

## Exporting Files (`File → Export…`)

Choose **File → Export…** and pick **XLSX**, **ODS**, or **CSV** from the Format dropdown:

- **Whole workbook (XLSX / ODS):** Runs a streamed background export job with formulas, supported styles, and native sheet-range charts, then writes atomically after verifying size and SHA-256.
- **Selection export (CSV / XLSX / ODS):** Exports the selected cell rectangle. Values-only CSV exports block if any selected cell evaluates to a formula error so errors are never silently exported.
- **Overwrite protection:** Export never overwrites the currently open native `.dhwb` workbook (even through symlinks or filesystem aliases).

## Native-Only Omissions & Round-Trip Summary

| Feature | Native `.dhwb` | XLSX / ODS | CSV |
| --- | --- | --- | --- |
| Typed values & leading zeros | Preserved | Preserved | Untyped text; NULL/empty/blank collapse to empty field |
| Formulas (495 functions) | Preserved & calculated | Preserved (`_xlfn.` & OpenFormula mapped) | Evaluated values only |
| Supported direct & row/column styles | Preserved (format v11) | Full v11 round-trip (theme/indexed RGB resolved, named styles flattened, patterns/gradients, 14 borders + colors + diagonals, row/col defaults, up to `64,000` styles; ODS approximations reported) | Omitted |
| Sheet geometry (merges, row/col sizes, defaults, hidden rows/cols, frozen panes, hidden sheets, tab colors) | Preserved (format v10+) | Native XLSX & ODS round-trip | Omitted |
| Sheet-range charts (6 types) | Preserved | Native DrawingML / ODS charts | Omitted |
| Table/Query-sourced charts | Preserved | Skipped & listed in Conversion Report | Omitted |
| Python modules, bindings, names, tables, SQL views, relationships | Preserved | Omitted & itemized in Conversion Report (never executed on import) | Omitted |

## CLI Whole-Workbook Interchange

```sh
# Import an Excel workbook with conversion report confirmation
PYTHONPATH=service python3 -m datahorizon.cli /tmp/report.dhwb import-spreadsheet input.xlsx --mode mixed

# Export the whole workbook back to XLSX or ODS
PYTHONPATH=service python3 -m datahorizon.cli /tmp/report.dhwb export-spreadsheet output.xlsx --overwrite
```
