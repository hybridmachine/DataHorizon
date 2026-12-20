# Stable LibreOffice Calc interchange

On December 19, 2026, stable LibreOffice 26.8.3.1 on macOS 26.6.2
arm64 reproduced the [development build measurements](excel-fidelity-increment-8c-plan.md#calc-saves-and-reopening-exports).
The [comparison](evidence/calc-stable-interchange.json) includes both
build IDs. The same run before and after the writer changes below
produced identical comparison JSON. The initial service revision was
`1acee24` with Python 3.14.10.

## Paired saves and reopens

Calc saved XLSX and ODS directly from each of the [15 synthetic XLSX
examples](../../tests/fixtures/corpus/README.md#libreoffice-calc-saves).
The [driver](../../tests/qualify_calc_saves.py) compares fresh temporary
packages with the recorded development cohort by position, typed cache,
managed formula outcome and full import report.

| Check | Stable result | Difference from LibreOfficeDev 26.8.0.0.alpha0 |
| --- | --- | --- |
| Formulas and mixed, each | 124 evaluated, 122 matching caches across 20 files | None |
| Formulas, mixed and values, each | 13 clean and 17 degraded imports, zero known unreported features | None |
| [Strict XLSX suite](evidence/calc-xlsx-parity.json) with the 15 fresh XLSX saves | 47 files, 162 positions, 136 matches, 19 missing caches, 4 volatile skips, 2 unsupported skips, 1 mismatch | None |
| [32 reopens](evidence/calc-reopen.json) through both export paths and formats | 160 of 160 results matched, 152 changed from seed | None in any export record |

At Info!B13 in both formats Calc saved `#NAME?` for `ISOMITTED(A5)`.
DataHorizon evaluates a supplied cell reference as `FALSE`, including
when A5 is blank. The XLSX-only suite counts this once. Its strict
failure remains visible. The 32 reopens exclude that expression and
may reuse caches.

## Live edits in stable Calc

The [edit driver](../../tests/qualify_calc_edits.py) creates separate
streamed XLSX and ODS exports. It checks the same edits in DataHorizon
and calls Calc's `calculateAll()` before and after changing inputs in
the loaded Calc model.

| Cells | Edits | Before | After |
| --- | --- | --- | --- |
| C1:C3 fixed array | A1 from 1 to 4 and A2 from 3 to 7 | 2, 12, 30 | 8, 28, 30 |
| B7:B8 EDATE and EOMONTH | A4 from 2024 to 2023 | February 29, 2024 (45351) | February 28, 2023 (44985) |
| B12 ISBLANK | A5 from empty to 1 | TRUE in XLSX, 1 in ODS | FALSE in XLSX, 0 in ODS |
| B13 ISOMITTED | Same A5 edit | Calc `#NAME?`, DataHorizon FALSE | Calc `#NAME?`, DataHorizon FALSE |

## Visual checks

The two printed sheets below come from the same streamed example.
I inspected the pages rendered by stable Calc. Calc's invalid-data
command circled Other and 101 in red, leaving the three valid rows
unmarked. The Project site label was blue and underlined. Both PDF
link annotations targeted `https://example.com/`. No link was followed.
The count 6 was bold on pink, prices 10 to 30 ranged from white to
green and the labeled chart showed 2, 4 and 6 units.

| XLSX | ODS |
| --- | --- |
| ![XLSX validation, link, formatting and chart](evidence/calc-stable-xlsx-1.png) | ![ODS validation, link, formatting and chart](evidence/calc-stable-ods-1.png) |

Calc initially printed only the address for the hidden XLSX note.
Showing and hiding the note before printing made its text visible.
The [XLSX comments page](evidence/calc-stable-xlsx-2.png) shows
the legacy fallback with the author and the message. The
[ODS comments page](evidence/calc-stable-ods-2.png) shows the message
at A8. This checks printed output. Interactive validation prompts,
comment editing, thread behavior, other chart types, Microsoft Excel
and other platforms remain unverified here.

The original writer exposed three issues in both Calc builds.

* XLSX showed categories and a scale with an empty plot. A color scheme
  alone reproduced the problem. Chart workbooks now include a theme with
  the native accent colors and DrawingML format lists.
* ODS showed bars without category or numeric labels. Both chart axes
  now enable labels explicitly.
* ODS kept the rule but lost the greater-than highlight. Calc resolved
  the conditional style when placed in the named styles in `styles.xml`.
  Both writers now promote the referenced styles.

I checked the original and corrected charts and highlights by direct
PDF conversion in LibreOfficeDev too. Its headless executable did not
produce the application macro's results file, so the live edit and
annotation checks above cover the stable build only.

## Reproduction

Use a full Calc installation with Basic and an English locale. Both
drivers use fresh temporary profiles. The second installs its own
application macro in that temporary profile. It leaves the two PDFs
and `results.txt` in a new output directory. Set `SOFFICE` to the
executable under test.

```sh
export PYTHONPATH=service:tests NO_PROXY=127.0.0.1,localhost
python3.14 tests/qualify_calc_saves.py --soffice "$SOFFICE" --output build/calc-stable.json
cmp build/calc-stable.json docs/design/evidence/calc-stable-interchange.json
python3.14 tests/qualify_calc_edits.py --soffice "$SOFFICE" --output build/calc-prints
for fmt in ods xlsx; do
    pdfinfo -url "build/calc-prints/$fmt.pdf"
    pdftoppm -png -scale-to 1200 -x 60 -y 75 -W 490 -H 510 -f 1 -l 1 "build/calc-prints/$fmt.pdf" "build/calc-prints/$fmt"
    pdftoppm -png -scale-to 1200 -x 60 -y 75 -W 805 -H 160 -f 2 -l 2 "build/calc-prints/$fmt.pdf" "build/calc-prints/$fmt"
done
python3.14 -m unittest test_chart_export_paths test_conditional_formats_interchange \
    test_ods_chart_export test_xlsx_chart_export test_chart_round_trip \
    test_calc_interchange test_corpus test_formula_scorecard
```

The save driver exited 1 for the known strict mismatch. Exit 2 indicates
a changed measurement. The Python 3.14 suite ran 147 tests with 3 optional
reader skips and no failures. With the reference-maintenance changes
from `e1fec41` applied alongside these fixes, Python 3.12 ran 78 targeted
tests including the two openpyxl 3.1.5 checks. Only odfpy was unavailable.
