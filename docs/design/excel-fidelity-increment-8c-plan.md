# Excel fidelity 8c — Formula results in the interchange corpus

The [programme](excel-fidelity-plan.md#11-increment-8-formula-reach) calls
for functions chosen from observed import gaps. All 22 functions named
as candidates are in the live 495-function registry. Registration alone
does not establish calculation fidelity. The [import scorecard](evidence/excel-fidelity-scorecard.json)
counts files and reports. It cannot say how many source formulas became
working formulas, or whether their results agree with saved caches.

## Measurement contract

Count worksheet positions with an XLSX formula element or ODS formula
attribute before importing. Include shared followers and repeated ODS
formula positions. Arrays count once at the anchor. Verify projected
children separately in the [8b tests](excel-fidelity-increment-8b-plan.md).
List what-if table positions separately, since a data-table marker is
outside the [formula scope](excel-fidelity-plan.md#2-goals-non-goals-and-anti-goals).

Apply a reviewed workbook through the local SDK in formulas and mixed
modes. Wait for completion and read the original positions at the same
managed state. A missing formula and an input converted to a cached value
remain in the denominator. A pending result fails verification. Count
current formulas and matching spreadsheet errors as evaluated. Report
other errors separately even when the source lacked a cache.

Compare typed results with source caches. Distinguish missing caches,
unsupported cache representations, mismatches and conversions. Keep
Boolean, numeric and text values distinct. Compare finite numbers with
relative and absolute tolerance of 1e-12. Report source file, sheet
and address for discrepancies. Separate the Microsoft Excel and
LibreOffice Calc cohorts using provenance. No cache comparisons means
no agreement rate. Generated files can detect regressions and do not
establish vendor parity.

## Work order

1. Count source formulas and compare managed results in the existing
   small corpus. Check deterministic evidence and exercise missing,
   converted, erroneous and mismatched results.
2. Extend the reproducible corpus in batches targeting the original
   candidate functions that lack an interchange example. Test formulas,
   cache agreement, edits and export with reimport. Fix any supported
   behavior that fails those checks.
3. Rerun the scorecards and relevant regressions. Keep the owner review
   for host-dependent INFO and other exclusions in the
   [parity audit](evidence/excel-function-parity-audit.txt). Keep the
   Excel-saved and LibreOffice-saved evidence gates open until genuine
   examples are available.

## Initial census, December 15

The [formula scorecard](evidence/excel-fidelity-formulas.json) uses the
[measurement driver](../../tests/formula_scorecard.py). Each function
count is the number of retained, parseable formula positions calling
that function, including calls the registry cannot evaluate. Formula
positions with multiple calls to the same function count once. XLSX
date results are compared as day numbers in the source workbook's
1900 or 1904 system. The fictitious day 60 in the 1900 system cannot
match a native date. XLSX times use fractional days.

For ODS, compare explicit local dates, datetimes and clock durations
against the matching native type. Normalize fractional seconds through
microseconds. Offsets, negative or multi-day durations and ambiguous
numeric serials remain unsupported. A managed ODS round trip checks
three typed caches and then changes the time formula. The clock and
dependent datetime must differ from the original caches while the date
still matches. This test uses a temporary file outside the corpus.

Before adding the 8c examples, 17 of 34 files contained 59 formula
positions plus a what-if table marker. In both modes 55 formulas
returned current values and two produced the saved division errors.
Of 40 source caches, 39 matched. The sole different cache was the
unsupported external reference in First!A4. Formulas mode retained
the expression and returned an error. Mixed mode imported its cached
100 as a literal. Neither earned a match. INFO failed in both modes
and had no cache. The other 18 missing caches do not enter the
agreement rate. Neither vendor cohort has any results.

## Four catalogue batches, December 15

The [examples](../../tests/fixtures/corpus/README.md#formula-results)
cover the 22 candidate functions, 13 information functions and 14
rounding functions in four generated workbooks. No additional function
registration was necessary. [Managed transfers](../../tests/test_formula_catalogue_interchange.py)
check recalculation after edits, Undo and Redo, values-only imports,
XLSX and ODS formula export, reimport and a second edit. The independent
reader checked both XLSX writers. The [verification record](evidence/excel-fidelity-8c-verification.txt)
includes intermediate failures.

| Measure | Formulas | Mixed |
| --- | ---: | ---: |
| Evaluated formula positions | 106 / 108 | 106 / 108 |
| Matched source caches | 88 / 89 | 88 / 89 |
| Positions without a cache | 19 | 19 |
| Files with no conversion warning | 31 / 38 | 31 / 38 |

Both exceptions from the initial census remain visible. The higher
fractions reflect added examples. No previous mismatch disappeared.

The [Stage 5 XLSX comparison](evidence/excel-fidelity-8c-xlsx.json) now
checks array anchors, defined names and table references. It shares
the independent XLSX cache reader, typed comparisons and state-checked
tile reads with the new scorecard. Stage 5 scans all XLSX fixtures
including chart samples. It skips volatile functions and unsupported
expressions. The 8c corpus includes ODS and counts errors and literal
fallbacks. OFFSET and INDIRECT use controlled fixed inputs in the
catalogue fixture. They participate in 8c and are skipped in Stage 5.
The Excel-only verification flag now requires actual nonempty, complete
Excel comparisons. No application-saved files were available.

## XlsxWriter parameters and single-cell arrays

The [twelve-formula example](../../tests/fixtures/generate_lexical.py)
uses a named LAMBDA, immediate invocation, closures, nested shadowing,
sequential LET bindings and function, workbook and sheet name collisions.
XlsxWriter marks seven expressions as one-cell arrays. Before the
[compatibility update](compatibility-v0.md#let-and-lambda-in-xlsx),
mixed mode could turn these into constants. Parameter markers also
appeared in editable source and were absent from newly authored exports.

The [tests](../../tests/test_xlsx_lexical.py) compare the XML of both
writers with the independent input. All twelve formulas recalculate
after edits. The function inventory excludes locally bound calls.
For example, this workbook uses a one-argument local function named
Filter and exercises no built-in FILTER call.

Across 39 files, formulas and mixed import each had 32 clean files.
Both modes evaluated 118 of 120 formula positions and matched 100 of
101 comparable caches. The two previously identified issues remain.
The separate Stage 5 check counted 100 positions across 31 XLSX files,
with 77 matches, 19 absent caches and four skips. The new example
supplies its expected results. See the [verification record](evidence/xlsx-lexical-verification.txt)
for the generation and independent reader checks.

## Scale check

The [million-cell rerun](evidence/excel-fidelity-8c-capacity.json) met
the existing opening, acknowledgement and memory budgets. Its first
cached viewport after opening took 495 ms at the median. The service
now prepares the dependency index during verified writable open and
uses the stored values directly for clean cached reads. In the
[repeat run](evidence/calculation-warm-open.json), the median open
grew from 2.183 to 2.545 s and the first viewport fell to 6 ms.
The median sum of both requests fell from 2.681 to 2.551 s. The
[verification record](evidence/calculation-warm-open-verification.txt)
includes first-edit checks and the limits of this comparison.
