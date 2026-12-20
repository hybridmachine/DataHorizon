# Excel acceptance on Windows

[Issue #209](https://github.com/hybridmachine/DataHorizon/issues/209) remains
open. No Microsoft Excel build, Excel-saved fixture or independent Excel
result has been verified here. The [compatibility matrix](compatibility-matrix.md)
separates local controls from vendor evidence.

The [handoff script](../../tests/qualify_excel_interchange.py) creates one
small synthetic workbook through the managed SDK. The source is the
`seed()` function in this repository, under GPL-3.0-only. All data is
invented. The example link points to example.com. Use only this fixture
and trusted resaves in the procedure. Keep the originals unchanged.

## Prepare the source

From the repository root in Windows PowerShell with Python 3.11 or newer,
use a fresh folder for each run.

```powershell
$env:PYTHONPATH = "service"
$run = "build/excel-windows"
py -3 tests/qualify_excel_interchange.py seed $run
git rev-parse HEAD | Set-Content "$run/revision.txt" -Encoding ascii
```

1. Use desktop Excel with dynamic array support. Record its full version
   and build, Windows version, save date and redistribution terms in the
   generated `observations.json`. Retain the seed digest. Use UTF-8 JSON.
2. Open `seed.xlsx` in Excel. Record any warning or repair dialog before
   proceeding. Keep its repair log and record the affected part or cell.
   If opening fails, retain that failure as evidence.
3. Recalculate the workbook with B2 at 2. Check the source column below,
   inspect the features and save a new copy as `excel-source.xlsx`.
   Close and reopen the copy in Excel. Check it again. The saved source
   supplies independent caches for the values import.
4. For `source` in the observations file, set `repair_prompt` to true if
   a repair prompt appeared, and `visual_check` to true only if all checks
   passed. Add the location, expected and observed behavior of each
   difference to `notes`. Leave incomplete checks null.

## Run the managed edit

```powershell
py -3 tests/qualify_excel_interchange.py transfer $run
```

The script imports the Excel save into three fresh native workbooks,
reads calculated results, changes B2 to 4 and writes streamed XLSX exports
named `formulas.xlsx`, `mixed.xlsx` and `values.xlsx`. Inspect
`transfers.json` for managed readings, conversion entries, export scope,
formula locations, package features and file digests. An exit status of
1 with discrepancies requires investigation. Preserve failures even when
the remaining modes can still be checked.

## Test live recalculation in Excel

Open each of the three exports in Excel. Record any repair prompts.
Recalculate and check the B2 = 4 column. Then change **only B2 to 7**,
recalculate and check the last column. The second edit distinguishes
live calculation from a cache that happened to match on open. Save a
new copy under `excel-formulas.xlsx`, `excel-mixed.xlsx` or
`excel-values.xlsx`. Close and reopen the saved copy, check the final
results and fill in its mode in `observations.json`.

| Sheet1 location | Check | Source B2 = 2 | Managed B2 = 4 | Excel B2 = 7 |
| --- | --- | --- | --- | --- |
| D2 | Sum of the name Quantities, B2:B3 | 5 | 7 | 10 |
| E2 | Sum of Sales[Qty] in table A1:B3 | 5 | 7 | 10 |
| F2:F3 | Fixed array doubles B2:B3 | 4, 6 | 8, 6 | 14, 6 |
| G2 and K2 | Leap day and DAY(G2) | 2024-02-29 and 29 | same | same |
| J2:J3 | SEQUENCE spill starting at B2 | 2, 3 | 4, 5 | 7, 8 |
| Chart | Column chart, Pen then Pad | 2, 3 | 4, 3 | 7, 3 |
| B2:B3 | Conditional bold above 3 | neither | B2 | B2 |

For **values** mode only, D2, E2, F2:F3, J2:J3 and K2 should retain
the **source** numbers at every step. These are literal cells. The chart
and conditional rule should still respond to B2. For every file check
bold A1, the date display in G2, the H2 label “Project site” and target
`https://example.com/`, the I2 comment “Check quantity.” and whole-number
validation from 0 through 10 on B2:B3. Try 11, cancel the rejected input
and confirm the original quantity. Record any lost, repaired or altered
feature, including changes without a warning.

```powershell
py -3 tests/qualify_excel_interchange.py verify $run
```

`verification.json` combines the recorded observations, managed checks
and XML inspection of all four Excel saves. Discrepancies identify stage,
feature and location. Missing observations, changed inputs, missing files,
unexpected producer metadata, missing formulas, stale numbers and failed
manual checks prevent a clean result. The XML checks assume the fixture's
one sheet and conventional package paths. Inspect any apparent discrepancy
against the actual package and Excel UI. Application metadata alone cannot
establish provenance or visual fidelity.

Retain the source revision, all digests, original and resaved files, reports
and any repair logs together. Before publishing, check document properties,
comments and author identities for personal data and confirm redistribution
rights. Record a cleared source in the [corpus manifest](../../tests/fixtures/corpus/provenance.json)
with the actual Excel producer, version, date, SHA-256, provenance, features
and remaining limitations. Regenerate and review both [corpus scorecards](../../tests/fixtures/corpus/README.md).
Do not promote synthetic caches to Excel evidence.
