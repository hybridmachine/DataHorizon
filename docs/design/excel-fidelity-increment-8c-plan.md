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
match a native date. Time and datetime comparisons remain open.

Before adding the 8c examples, 17 of 34 files contained 59 formula
positions plus a what-if table marker. In both modes 55 formulas
returned current values and two produced the saved division errors.
Of 40 source caches, 39 matched. The sole different cache was the
unsupported external reference in First!A4. Formulas mode retained
the expression and returned an error. Mixed mode imported its cached
100 as a literal. Neither earned a match. INFO failed in both modes
and had no cache. The other 18 missing caches do not enter the
agreement rate. Neither vendor cohort has any results.
