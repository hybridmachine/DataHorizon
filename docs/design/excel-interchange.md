# Excel acceptance on Windows

## December 20, 2026 local comparison

On Windows 11 build 26300, Microsoft Excel 16.0.20625.20232 recalculated
the synthetic workbooks and saved new XLSX copies. The [local measurements](evidence/excel-windows.json)
record the build, service revision, file hashes, readings and exclusions.
The [compatibility matrix](compatibility-matrix.md) distinguishes this run
from the committed corpus.

| Test | Result |
| --- | --- |
| Managed handoff below | All 15 formula anchors in four Excel saves matched fresh DataHorizon calculations. The values-only save contained no formulas. |
| Live edit and reopen | For formulas and mixed, changing B2 from 4 to 7 in Excel changed both sums from 7 to 10, F2 from 8 to 14 and J2:J3 from 4,5 to 7,8. Values mode retained the source results. All three charts changed from 4,3 to 7,3. The results survived reopening. |
| Same 15 generated inputs as [stable Calc](calc-stable-interchange.md) | Excel opened 13. Of 59 formula positions, 57 matched, with OFFSET and INDIRECT skipped as volatile. Excel saved FALSE for Info!B13, matching DataHorizon where Calc saved #NAME?. |

The original seed's chart covered A1 and Excel displayed hashes for G2.
The revised seed moves the chart to A5 and widens G:H. The table, date,
link label, results and chart were visible in Excel. On the seed and all
four Excel saves, typing 11 into B2 triggered a validation alert and
Cancel restored 2 or 7. Pasting 11 on the seed did not trigger that
alert. The managed import reported date serial conversion, comment rich
text approximation and conversion of the chart gap width.

**Threaded comments now survive an Excel save.** In the first run Excel
converted I2 to a plain note before the managed import. The verifier checks
for a live thread separately from “Check quantity.” in the fallback text.
The [follow-up measurements](evidence/excel-windows-followup.json) compare
four variants of the same seed. Only the two with `tc={root GUID}` as the
fallback author survived as threads. Adding `xr:uid` and `shapeId` alone
did not help. The exporter now writes that marker per thread and keeps the
display name in the person record. Ordinary notes retain their author.

With the fix, I2 survived Excel's first save and all three managed exports
and Excel resaves. All 15 formula anchors matched again. A second workbook
had two threads by the same author and one reply. Excel's `CommentThreaded`
API returned both threads and the reply before and after saving in each
mode. The saved XML preserved their authors, text and reply linkage.

The broader comparison used `seed_bytes` from [qualify_calc_saves.py](../../tests/qualify_calc_saves.py).
Excel's ordinary automation open failed for the hand-built `excel-table.xlsx`
and `theme-colours.xlsx`. Both opened on a separate diagnostic pass. In
the table copy, D1 and D2 moved out of the fourth XML row into rows 1
and 2. Excel and DataHorizon then agreed on 12 for `SUM(Sales[Amount])`.
In the theme copy, the fixture's color scheme was placed inside a complete
theme from the Excel-saved source. It contains no formulas. These copies
remain separate from the baseline and the committed fixtures.

The committed fixtures have since been repaired. The generator now numbers
each row from its cells and refuses a cell in the wrong row. That check also
found misplaced cells in `array-data-table.xlsx` and
`external-3d-references.xlsx`, which were not part of the Excel comparison.
`theme-colours.xlsx` now has its own complete theme with font and format
schemes. DataHorizon's import scorecards did not change. **Excel has not yet
opened any of the four repaired files.** The recorded hashes and errors above
describe the earlier fixtures.

[Issue #209](https://github.com/hybridmachine/DataHorizon/issues/209) remains
open. The automated saves used full calculation rebuilds with alerts
suppressed. Separate read-only UI passes on the initial run opened the seed,
three exports and four Excel saves without an observed repair prompt. The
follow-up was automated and leaves the four manual inspections open. Excel files
remain local pending redistribution review.
The committed corpus scorecards still exclude them.

## Procedure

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
