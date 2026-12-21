# Workbook compatibility and formula coverage

The [catalog audit](evidence/excel-function-parity-audit.txt) counts 495
implemented names out of 532 unique functions. That count measures which
functions the engine recognizes. It gives no percentage for formula results,
round trips or appearance. This matrix covers the local development preview.

## Evidence by producer

| Producer | Evidence | What remains open |
| --- | --- | --- |
| Microsoft Excel | [Excel on Windows](excel-interchange.md) matched 15 handoff results and 57 additional formula positions. All three modes retained expected calculations after a live edit and reopen. The [follow-up](evidence/excel-windows-followup.json) preserved threads and a linked reply. | Two hand-built inputs required diagnostic changes to open and two volatile formulas were skipped. [#209](https://github.com/hybridmachine/DataHorizon/issues/209) still needs manual inspection of the corrected files and cleared fixtures for the [corpus scorecard](evidence/excel-fidelity-formulas.json). |
| LibreOfficeDev Calc 26.8.0.0.alpha0 | The [paired-save run](evidence/calc-interchange-verification.txt) matched 122 of 124 cached positions in each formula-preserving mode. Both differences were Info!B13, `ISOMITTED(A5)`. Calc saved `#NAME?` and DataHorizon returned FALSE for a supplied reference. [32 export reopens](evidence/calc-reopen.json) matched 160 saved results. | Reopened caches can agree without recalculation. |
| Stable LibreOffice Calc 26.8.3.1 | [Stable comparison and rendered pages](calc-stable-interchange.md) reproduce the 122/124 paired-save result and 160/160 results across 32 reopens. Live edits check arrays and leap dates. | The same ISOMITTED difference remains. Printed chart, link, validation, note and conditional style checks cover a single example. |
| Synthetic and library-produced files | [Corpus](../../tests/fixtures/corpus/README.md), [import reports](evidence/excel-fidelity-scorecard.json) and [three-mode transfer checks](../../tests/test_excel_interchange.py). | A clean entry means no reported difference for that case. The tests only cover the features they inspect. |

## Transfer matrix

The native workbook retains the original inputs. The table describes
whole-workbook XLSX and ODS routes unless a narrower scope is specified.
Review each operation's conversion report. For selections and structural
changes see [reference maintenance](https://github.com/hybridmachine/DataHorizon/pull/230)
and [the compatibility contract](compatibility-v0.md).

| Feature | Import | Managed editing | Export | Reopen and verification |
| --- | --- | --- | --- | --- |
| Values and types | Values mode uses saved results, including stale values. Missing caches can omit cells. CSV defaults to text with optional typed conversion. | A literal stays fixed when its former precedents change. | Values output drops formula logic. CSV carries tabular data only. | [Three-mode checks](../../tests/test_excel_interchange.py) confirm saved literals survive a second input value. [CSV controls](../../tests/test_locale_conversion.py) preserve leading zeros. |
| Dates and times | XLSX supports 1900 and 1904 epochs and an explicit serial option. In native conversion a fictitious 1900 leap day stays numeric with a warning. ODS accepts supported ISO values. | Civil dates follow the Gregorian calendar. The snapshot clock uses UTC. | Typed dates and date display are distinct. Check serial conversions and time precision. | [Temporal transfer tests](../../tests/test_temporal_interchange.py) cover both epochs, leap boundaries, types and displays. |
| Time zones | Offset timestamps are rejected by default. Explicit UTC conversion can move the calendar day. | Native datetime has no zone identity. Named-zone rules and DST resolution remain outside this tier. | The UTC-normalized civil value loses the source offset. Store the original as text if needed. | [Locale tests](../../tests/test_locale_conversion.py) check 23:30 at −06:00 becomes 05:30 on the following day. |
| Formulas | Formulas mode retains supported syntax and reports unevaluable expressions. Mixed can replace unsupported formulas with usable saved values. | Only retained formulas recalculate. Supported edits maintain references. Unsupported syntax can restrict moves. | Whole-workbook XLSX formula output requests recalculation and omits formula caches. ODS can replace an untranslatable formula with a current value or leave it empty and report the change. | [Reimport and edit tests](../../tests/test_formula_catalogue_interchange.py) change inputs again. [Export checks](../../tests/test_export_unevaluable.py) compare actual source and losses. |
| Names, sheet tables and filters | Supported scoped names, expressions and structured references enter the native catalog. | Binding collisions and unsafe changes can block edits. | XLSX relative origins can need approximation. ODS can resolve caller-relative names against the first sheet and translate structured references into A1 references. | [Name tests](../../tests/test_name_export.py) and [reference cases](../../tests/test_formula_reach_interchange.py) check bindings. Recalculate on each caller sheet. |
| Arrays | Whole-workbook formulas and mixed import support fixed ranges in both formats and selected XLSX dynamic formulas. | Fixed children are protected. Dynamic arrays can spill or return `#SPILL!`. | Entire fixed ranges and inputs are needed. A partial array can block export. What-if data tables have separate cache limits. | [Array fixtures](../../tests/fixtures/corpus/README.md) include deliberately stale spill children. Inspect anchors, extents and child results independently. |
| Styles, geometry and formatting | Supported formats, fonts, colors, geometry and defaults translate. Named styles and theme colors can flatten. | Conditional rules calculate display separately from stored styles. | Patterns, borders, inherited blank styles and colors can change. Read approximation entries. | [Styles](../../tests/test_styles_interchange.py) and [conditional rules](../../tests/test_conditional_formats_interchange.py) test stored and effective format after edits. Visual agreement needs the target app. |
| Validation, links and comments | Supported rules, ranges, hyperlink targets and comments import with limits. | Rules can reject entries. Link targets are distinct from labels. | Whole-workbook transfers retain supported rules. ODS link labels, comments and rich formatting may change. | [Validation](../../tests/test_validations_interchange.py) tests actual acceptance and rejection. [Attachment tests](../../tests/test_attachments_interchange.py) check package targets and bodies. |
| Charts | Supported chart types and range sources can become native charts. | Edits can change data or break sources. | Transfer supported range charts. Table and saved-query sources may be skipped with a report. | [Chart export tests](../../tests/test_chart_export_paths.py) check counts, sources, skip reasons and reimport. Inspect appearance separately. |
| Native objects | External sheets do not recreate structured SQLite tables, relationships or saved SQL definitions. | Native managed records and SQL participate in hooks, transactions and history. | Use native copies to retain objects. Export a table or query separately for a values snapshot. | [Table tests](../../tests/test_relational.py) check omission reports. Reopening tabular output cannot restore the native schema. |
| Python and other automation | Office macros are outside the workbook Python contract. | Native modules and required event rules need explicit approval. | Python code and bindings stay in the native file. Sheet output omits automation. | [Binding tests](../../tests/test_binding_clients.py) cover reports. Verify native code and approval after reopening a native copy. |
| Advanced Excel objects | External links, chart sheets and unsupported objects can produce omission or conversion reports. | No external workbook refresh, PivotTable engine or live proprietary data model. | A preserved expression may lack its external dependencies. | [Feature coverage](excel-spec-coverage.md) and [corpus checks](../../tests/test_corpus.py) enumerate measured omissions. Unlisted objects remain unqualified. |

## Conversion checks by location

[Managed tests](../../tests/test_excel_interchange.py) compare the report with
the resulting cells and exported XML, independently of the report status.

- **Data!B1 in unsupported.xlsx** contains `INFO("osversion")` with an empty
  cache. Formulas and mixed keep the source with `formula.unsupported_function`
  and an evaluation error. Values omits B1 with `cell.missing_cache`.
- **First!A4 in external-3d-references.xlsx** references another workbook.
  All three modes report omitted external workbook metadata. Formulas keeps
  the unevaluable reference. Mixed reports conversion to 100. Values also
  retains 100. After A1 changes to 7, the internal 3D sum at A3 changes
  from 3 to 9 only in formulas and mixed.
- **Sheet1!D2, E2, F2, J2 and K2 in the generated seed** are five formula
  anchors without caches. The values import reports and omits exactly
  those five anchors. Supplying synthetic caches preserves static values
  in values mode. With live formulas, changing B2 to 4 changes the two sums
  from 5 to 7. The streamed export marks those five formula displays
  `approximated` and preserves their formula locations.
- **Math!B7:B8 in math-dates.xlsx** produce two
  `cell.serial_date_converted` entries in values mode. [Typed checks](../../tests/test_formula_catalogue_interchange.py)
  confirm both leap-day values. For a separate ODS example, [export tests](../../tests/test_export_unevaluable.py)
  inspect the XML and confirm that an unsupported expression becomes the
  reported literal 25.

## All 37 missing functions

These are present limitations. Decisions about permanent exclusions remain
in the [function gap discussion](excel-function-parity-gaps.md). External
workbook references are a separate expression feature and add no catalog gap.

| Dependency | Count | Missing functions |
| --- | ---: | --- |
| OLAP data model | 7 | `CUBEKPIMEMBER`, `CUBEMEMBER`, `CUBEMEMBERPROPERTY`, `CUBERANKEDMEMBER`, `CUBESET`, `CUBESETCOUNT`, `CUBEVALUE` |
| Linked entity methods | 9 | `.GetFieldNames()`, `.GetFields()`, `.GetFieldValues()`, `.HasField()`, `.RemoveFields()`, `.SetEntityText()`, `.SetFields()`, `.SetIcon()`, `.SetNumberFormat()` |
| Rich entities and value formats | 3 | `ENTITY`, `FIELDVALUE`, `FORMATNUMBER` |
| Proprietary cloud data and language services | 3 | `STOCKHISTORY`, `DETECTLANGUAGE`, `TRANSLATE` |
| Outbound requests and images | 2 | `WEBSERVICE`, `IMAGE` |
| Native add-ins and COM | 3 | `CALL`, `REGISTER.ID`, `RTD` |
| PivotTable objects | 1 | `GETPIVOTDATA` |
| Excel process and operating system | 1 | `INFO` |
| Phonetic guide runs | 1 | `PHONETIC` |
| Editing-language byte semantics | 7 | `FINDB`, `LEFTB`, `LENB`, `MIDB`, `REPLACEB`, `RIGHTB`, `SEARCHB` |

## Implemented functions with limits

| Area | Boundary to test |
| --- | --- |
| `CELL` | Address and content inspection are supported. Host and UI attributes such as filename and width can return `#VALUE!`. |
| `SUBTOTAL`, `AGGREGATE` | Manual hidden rows affect the relevant function codes and options. The [visibility hook](../../service/datahorizon/engine.py) still returns false for filtered-only visibility. |
| `TEXT` | Supported Excel format sections use the native format parser. Compare displayed values separately from underlying numbers. |
| `DATEVALUE`, `TIMEVALUE`, `VALUE`, `DOLLAR` | Invariant parsing and currency conventions can differ from the Excel user's locale. |
| `ASC`, `DBCS` | Unicode width conversion is independent of the host editing language. |
| `REGEXEXTRACT`, `REGEXREPLACE`, `REGEXTEST` | Python regular expression syntax and resource limits differ from PCRE2. |
| `FILTERXML` | Bounded XPath subset, 64 KiB XML limit, no document type or entity declarations. |
| `HYPERLINK` | Test formula display and clickable attachment behavior separately. |
| `FORECAST.ETS`, `FORECAST.ETS.CONFINT`, `FORECAST.ETS.SEASONALITY`, `FORECAST.ETS.STAT` | Optimizer results can vary on noisy series. Compare numeric tolerances and seasonality. |
| `DATE`, `DAYS`, `YEARFRAC`, coupon, price and yield functions, `TODAY`, `NOW` | Gregorian dates, day-count conventions and UTC calculation snapshots need boundary cases. |

Also test [operator precedence, comparison case and type coercion](../user/content/guide/spreadsheets/formulas-and-calculation.md#differences-from-excel).
For example, a blank, zero and the text “0” can be treated differently.
An implemented function can still differ on an argument, an error branch,
a locale or a spilled result.
