# Interchange corpus

The corpus is the set of real and hand-built workbooks that the Excel-fidelity programme measures itself
against. `provenance.json` lists every corpus file; `tests/corpus_scorecard.py` imports each one in `formulas`,
`mixed` and `values` mode and writes `docs/design/evidence/excel-fidelity-scorecard.json`;
`tests/test_corpus.py` keeps the list, the files and the scorecard honest.

## Contents today

| Group | Files | Producer |
| --- | --- | --- |
| Existing fixtures (referenced in place, not copied) | `tests/fixtures/{fidelity,inputs,markup,unsupported}.xlsx`, `tests/fixtures/{fidelity,inputs}.ods` | openpyxl 3.1.5 / odfpy 1.4.1 |
| Calc saves | 15 matched pairs named `calc-*.ods` and `calc-*.xlsx` | LibreOfficeDev Calc 26.8.0.0.alpha0 on macOS arm64 |
| Parameter and single-cell array example | [lexical.xlsx](../lexical.xlsx) | XlsxWriter 3.3.5 |
| Hand-built feature workbooks | the 24 `.xlsx` and 8 `.ods` files in this directory | `generate_feature_workbooks.py` (DataHorizon test generator, standard library) |

The feature workbooks each exercise one feature area (merged cells, widths/heights/hidden/frozen, custom number
formats, conditional formatting, data validation, hyperlink and comment, defined names, array and data-table
formulas, an Excel table, theme/indexed colours with a named style, the strict namespace, shared formulas, error
values, 3D and external references, a chart sheet beside a worksheet; ODS: merged cells, number style, validation, repeated blank validation spans). The validation examples include cross-sheet x14 lists, date and time bounds and relative custom formulas. **They are hand-built
approximations** of what Excel or LibreOffice would write, kept minimal where the exact form was uncertain
(for example the theme repeats one plain fill and the comment drawing is a bare VML note). They await
replacement by application-saved files and are labelled `hand_built: true`. Their producer is the generator,
never an application.

In December 2026 four of them were repaired. Excel had refused `excel-table.xlsx`, where cells sat in the wrong
row, and `theme-colours.xlsx`, which had an incomplete theme. A scan found the same row mistake in
`array-data-table.xlsx` and `external-3d-references.xlsx`, which Excel had not been asked to open. The `calc-excel-table.*` and `calc-theme-colours.*` saves came from the earlier versions. Excel
has not yet opened the repaired files.

The `dynamic-arrays.xlsx` example intentionally stores 92 and 93 in B2:B3.
A formulas or mixed import must calculate 2 and 3 from the SEQUENCE anchor.
A values import must retain the two cached numbers. The separate
`array-data-table.xlsx` fixture covers legacy fixed arrays and what-if tables.
Whole-workbook formulas and mixed imports should calculate 2, 12 and 30
in C1:C3. Only the what-if data table at B8 still requires a report entry.

## Formula results

[The formula scorecard](../../../docs/design/evidence/excel-fidelity-formulas.json)
counts source positions, including shared followers and repeated ODS
formulas. Run `python3 tests/formula_scorecard.py --check` to compare
a fresh managed run with the evidence. The [measurement contract](../../../docs/design/excel-fidelity-increment-8c-plan.md)
explains typed caches, errors and missing vendor evidence.

The four catalogue fixtures contain 49 formula cells. The
[transfer tests](../../test_formula_catalogue_interchange.py) change
inputs, undo and redo edits, round-trip both writers for both formats
and change inputs again.

| File | Checks |
| --- | --- |
| `lookup-criteria.xlsx` | Exact lookups, criteria, blank counting and computed references |
| `math-dates.xlsx` | Text, arithmetic and dates across a leap year. Values mode reports two serial-to-date conversions. |
| `information.xlsx` | Boolean formula caches and inspection of blanks, references, errors and formulas |
| `rounding.xlsx` | Signed multiples, half values and modern CEILING and FLOOR spellings |

The [XlsxWriter generator](../generate_lexical.py) supplies the parameter
prefixes and twelve expected caches. XlsxWriter creates the package and
the single-cell dynamic metadata. Rebuild with
`python3 tests/fixtures/generate_lexical.py` in a build environment with
XlsxWriter 3.3.5. [Managed transfers](../../test_xlsx_lexical.py) check
the actual expressions after edits, history and reimport. The optional
openpyxl 3.1 test reads both outputs independently. Neither library
calculates the supplied answers.

## How to read the scorecard

Each file is imported in `formulas`, `mixed` and `values` mode and gets one status per mode:

- `clean`: the importer produced no report entry. **This is not a fidelity claim**: it says only that nothing
  was reported as changed or left out. Since increment 1, every worksheet and workbook feature the importer does
  not read is reported (category `sheet.feature` or `workbook.feature`, detail the feature id), so a file with
  such a feature is `degraded`, not `clean`. Fidelity is measured by what each entry says, not by the status.
- `degraded`: at least one report entry says something was changed, converted or not imported.
- `rejected`: the import failed; the error code and message are recorded. A rejection in `mixed` or `formulas`
  mode fails the test.

Each provenance entry lists `unsupported_features`: the features in that file DataHorizon does not yet import
(short stable ids such as `merged_cells`). `FEATURE_REPORTS` in `tests/corpus_scorecard.py` names, for each id,
the report entry that must be present for the feature to count as reported (for example `merged_cells` needs a
`sheet.feature` entry with detail `merged_cells`; `defined_names` needs `workbook.feature`/`defined_names` or a
`formula.name` entry; `theme_colours` needs a `style.font` or `style.fill` entry whose detail mentions theme).
`summary.known_unreported` lists, per mode and whatever the file's status, every (file, feature) whose required
entry is absent: the measure of silent loss. **It is empty for every mode**, and `tests/test_corpus.py` asserts
that it stays empty. In `values` mode the formula-only ids (`array_formulas`, `data_tables`, `3d_references`)
need no entry, because that mode replaces every formula by its cached value by request and says so in its scope
line. `summary.status_meaning` repeats these meanings in the data itself.

Two caveats. The `theme_colours` check accepts the importer's general font and fill messages, which name theme
colours among other causes, so it shows that the colour was reported, not that it was recognised as a theme
colour. And the check only covers the ids a file lists: a feature present in a file but missing from its
`unsupported_features` is not checked, so list every feature when adding a file.

To extend the check when adding a file with a feature not yet listed, add its id to the file's
`unsupported_features` and to `FEATURE_REPORTS` with the entry that reports it (and, for a formula-only
feature, to `FEATURE_REPORTS_VALUES_MODE`); `test_every_listed_feature_id_has_a_required_report` fails until
both are done.

## LibreOffice Calc saves

On December 15, 2026, headless Calc wrote 30 packages. Both formats
came directly from each XLSX input. The inputs contain synthetic data.
The existing generator supplies the same-named XLSX files without
the `calc-` prefix for 13 pairs. The two other inputs use its
`book`, `rows`, `n` and `f` helpers.

- `matrix.xlsx` contains the first three rows of `array_and_data_table()`
  on Arrays, ending at row 3 before the what-if example.
- `calendar.xlsx` has one Calendar sheet. A1:A3 hold 2026, 3 and −7.5.
  B1:B3 hold `NETWORKDAYS.INTL(DATE(A1,1,1),DATE(A1,1,5),1)`,
  `DAY(WORKDAY.INTL(DATE(A1,1,1),A2,1))` and `ISO.CEILING(A3,2)`
  with cached numbers 3, 6 and −6.

To make comparison files, place just these 15 inputs in a fresh
`seeds` directory and use separate input and output directories.

```sh
mkdir saved
soffice --headless --convert-to ods --outdir saved seeds/*.xlsx
soffice --headless --convert-to xlsx --outdir saved seeds/*.xlsx
```

Each output was renamed with the `calc-` prefix without editing the
archive. The saves contain application metadata and can vary between
runs. Compare semantics when refreshing them. Check for personal data
and verify the last saver in `meta.xml` or `docProps/app.xml` before
recording the new version and hashes. Run both scorecards. No office
suite is required for ordinary discovery. With Calc on PATH,
`PYTHONPATH=service python3 tests/qualify_calc_interchange.py` also
opens new DataHorizon exports using a temporary user profile.

The [results](../../../docs/design/excel-fidelity-increment-8c-plan.md#calc-saves-and-reopening-exports)
include the two disagreements at Info!B13 and the limitations of this
development build. Two ODS examples report the use of inherited
formatting on repeated blank cells at the right edge. The XLSX files
carry page margins outside the recognized defaults. The comment in
the XLSX link example loses rich formatting.

## Open gaps

**No Excel-saved files.** The owner has not supplied a file yet.
The Excel criterion in section 6 of the programme remains open until
at least one is added or the owner waives it in writing. Saving XLSX
from Calc does not satisfy that criterion.

## Adding a file saved by an application

1. Save the workbook in the real application (do not re-save it elsewhere; the last saver is the producer). It
   must be small (the whole corpus stays under 2 MiB) and contain no personal data.
2. Copy it into this directory.
3. Add an entry to `provenance.json` (a list, sorted by `file`):
   `file` (path from the repository root), `sha256` (`shasum -a 256 FILE`), `producer` (`Microsoft Excel` or
   `LibreOffice Calc`), `producer_version` (from the application's About box, or `docProps/app.xml`
   `AppVersion` for Excel), `saved_on` (`YYYY-MM-DD`), `exercises` (list of feature areas), `source` (who
   supplied it and how it was made), `format` (`xlsx` or `ods`) and `hand_built` (`false`).
4. Regenerate the scorecard: `PYTHONPATH=service python3 tests/corpus_scorecard.py`
   (`--check` verifies the checked-in file instead of writing it).
5. Run `PYTHONPATH=service python3 -m unittest discover -s tests -p test_corpus.py -v`.

A file the importer rejects in `mixed` or `formulas` mode is a finding to fix in the importer, never a reason to
leave the file out.

Regenerating the feature workbooks: `python3 tests/fixtures/corpus/generate_feature_workbooks.py`
(`--check` compares with the files on disk). Their ZIP times are fixed, so the output is byte-identical.
