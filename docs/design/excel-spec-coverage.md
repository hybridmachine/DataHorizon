# SpreadsheetML specification coverage

November 11, 2026 | Increment 1 of the [Excel fidelity programme](excel-fidelity-plan.md), section 6

This is the clause-by-clause check of the programme's gap table (plan section 3)
against ECMA-376 Part 1, fifth edition, section 18 (SpreadsheetML). It lists each
construct once, with what DataHorizon does with it today and which increment owns
it. It describes the standard in our own words; read the standard for the
definitions.

**Clause numbers.** Rows marked with a clause were checked against Microsoft's
Open XML SDK reference pages for `worksheet`, `workbook`, `c`, `f`, `styleSheet`
and `xf`, which cite ISO/IEC 29500-1 (the same SpreadsheetML
subclause numbering as ECMA-376 Part 1 section 18). A clause in *italics* (or marked *unverified*)
was written from knowledge and not checked against a source; the fifth-edition text
itself was not consulted. (The SDK page for `legacyDrawing` was read too, but it
gives only its parents' subclauses, so its own row stays unverified.)

**Status today** (after increment 1):

- *imported*: stored natively (possibly converted, with a report entry).
- *reported*: not imported; every occurrence produces a report entry named in the
  next column, before the user applies the import. Apart from the two rows marked
  **not reported** (a cell's `extLst` and the document core properties), nothing
  in a valid package is dropped without an entry (`tests/test_corpus.py` checks
  this for the corpus).
- *rejected*: a malformed or unsafe use rejects the package (`INVALID_SPREADSHEET`
  or `LIMIT`); valid use is imported or reported.
- *no content*: carries nothing to lose in the form found (for example a default
  value, or derived data DataHorizon recomputes); not reported, so a default file
  shows no noise.

`sheet.feature` and `workbook.feature` entries have severity `omitted`, the feature
id as detail and a count of items. Owner: the increment of the
[plan](excel-fidelity-plan.md#4-the-ten-increments) that adds the feature, or the
non-goal (NG) of plan section 2 that excludes it. **Call** marks an owner assigned
by this check (listed at the end of plan section 14).

## Worksheet (`worksheet`, §18.3.1.99), children in schema order

| Element | Clause | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- | --- |
| `sheetPr` | §18.3.1.82 | Tab colour, outline summary positions, fit-to-page flag, code name | **tab colour imported/exported** (theme, indexed, tint & RGB via `xlsx_colors.py`); fit-to-page reported (`page_setup`); no content otherwise | `sheet.feature` `page_setup`, `tab_colour` (only if unresolvable/invalid) | 2 (**implemented**, tab colour); NG print setup |
| `dimension` | §18.3.1.35 | The used range, derived from the cells | no content | — | — |
| `sheetViews` / `sheetView` / `pane` / `selection` | §18.3.1.88 | Window view: gridlines, zoom, right-to-left, frozen or split panes, selection | **frozen panes imported/exported** (clamped above 64×26); split panes and non-default view state reported; selection is no content | `sheet.geometry` `frozen_panes_clamped` (when >64×26); `sheet.feature` `split_panes`, `sheet_view` | 2 (**implemented**, frozen panes); **Call** NG (split panes, zoom, gridlines, right-to-left) |
| `sheetFormatPr` | §18.3.1.81 | Default row height and column width, zero-height rows | **default row height & column width imported/exported** onto native `presentation` (zero-height default still reported) | `sheet.geometry` `row_height_clamped` / `column_width_clamped` (when outside bounds); `sheet.feature` `sheet_format_defaults` (only for `zeroHeight`) | 2 (**implemented**) |
| `cols` / `col` | §18.3.1.17 | Column widths, hidden columns, outline level, column default style | **column widths, hidden columns & column default styles imported/exported** as RLE `presentation` and `sheet_styles` ranges (collapsed outline columns import as hidden); `outline` still reported | `sheet.geometry` `column_width_clamped`, `size_ranges_limit_exceeded`, `hidden_ranges_limit_exceeded` (when clamped/over cap); `sheet.feature` `outline` | 2 (**implemented**: sizes, hidden, outline as hidden); 3 (**implemented**: default style) |
| `sheetData` / `row` | §18.3.1.80, §18.3.1.73 | Rows and cells; row height, hidden, outline level, row default style | **cells, custom row heights, hidden rows & row default styles imported/exported** as RLE `presentation` and `sheet_styles` ranges (collapsed outline rows import as hidden); `outline` still reported | `sheet.geometry` `row_height_clamped`, `size_ranges_limit_exceeded`, `hidden_ranges_limit_exceeded` (when clamped/over cap); `sheet.feature` `outline` | 2 (**implemented**), 3 (**implemented**) |
| `sheetCalcPr` | §18.3.1.79 | Full recalculation on load | no content (DataHorizon recalculates) | — | — |
| `sheetProtection` | §18.3.1.85 | Sheet protection flags and password hash | reported when protection is on | `sheet_protection` | NG protection |
| `protectedRanges` | §18.3.1.72 | Ranges editable under protection | reported | `protected_ranges` | NG protection |
| `scenarios` | §18.3.1.76 | What-if scenarios | reported | `scenarios` | **Call** NG (what-if tools) |
| `autoFilter` | §18.3.1.2 | Filter buttons and criteria on a range | **imported/exported** onto native `dh_objects(auto_filter, sheet)` (and inside Excel tables via `sheet_table.auto_filter`); complex unsupported filter predicates reported | `sheet.auto_filter` (`approximated`, for unsupported criteria/predicates); `sheet.feature` `auto_filter` (only for omitted/unparseable/over-cap blocks) | **Call** 8a (**implemented**) |
| `sortState` | §18.3.1.92 | The last sort's keys | reported | `sort_state` | **Call** NG (sort is an operation, not stored state) |
| `dataConsolidate` | §18.3.1.29 | Consolidation settings | reported | `data_consolidation` | **Call** NG (what-if tools) |
| `customSheetViews` | §18.3.1.27 | Named custom views | reported | `custom_views` | **Call** NG (view state) |
| `mergeCells` / `mergeCell` | §18.3.1.55 | Merged ranges | **imported/exported** natively (`dh_objects(merges, ranges)`); invalid, overlapping, or over-cap ranges reported | `sheet.geometry` `invalid_merge_range`, `overlapping_merge_range`, `merges_limit_exceeded` (only when invalid/over cap) | 2 (**implemented**) |
| `phoneticPr` | §18.4.3 | Settings for phonetic guides | no content (the guides themselves are reported) | — | — |
| `conditionalFormatting` / `cfRule` | §18.3.1.18 | Conditional format rules | live supported rules, losses reported per rule | `conditional_formatting` | 7 |
| `dataValidations` / `dataValidation` | §18.3.1.33 | Validation rules | imported and exported for whole workbooks, including relative rules and list sources | `sheet.data_validation` for loss, `data_validation` for selections | 6 |
| `hyperlinks` / `hyperlink` | §18.3.1.48 | Links on cells | **imported/exported** onto native `dh_cell_attachments(kind='hyperlink')` (`url`, `mailto`, internal `location`, stored-only `file`/UNC, `display`, `tooltip`); unsafe schemes, malformed refs, or over-cap links omitted and reported | `sheet.hyperlink` (`omitted`, only for unsafe/invalid/over-cap links); `sheet.feature` `hyperlinks` (only when unimported) | 5 (**implemented**) |
| `printOptions` | §18.3.1.70 | Print gridlines, headings, centring | reported when any is on | `page_setup` | NG print setup |
| `pageMargins` | §18.3.1.62 | Page margins | reported unless Excel's, the older Excel/openpyxl or LibreOffice's default margins | `page_setup` | NG print setup |
| `pageSetup` | §18.3.1.63 | Orientation, scale, fit, paper | reported for print choices; paper size and resolution are no content | `page_setup` | NG print setup |
| `headerFooter` | §18.3.1.46 | Headers and footers | reported when a text goes beyond the stock LibreOffice texts (sheet name, page number) | `page_setup` | NG print setup |
| `rowBreaks`, `colBreaks` | §18.3.1.74, §18.3.1.14 | Manual page breaks | reported | `page_setup` | NG print setup |
| `customProperties` | §18.3.1.23 | Custom sheet properties | reported | `custom_properties` | **Call** NG |
| `cellWatches` | §18.3.1.9 | Watch window entries | reported | `cell_watches` | **Call** NG (view state) |
| `ignoredErrors` | §18.3.1.51 | Suppressed error indicators | reported per rule | `ignored_errors` | **Call** NG (no error indicators natively) |
| `smartTags` | §18.3.1.90 | Smart tags on cells | reported | `smart_tags` | **Call** NG (deprecated feature) |
| `drawing` | §18.3.1.36 | The sheet's DrawingML layer: shapes, pictures, charts | reported, except a drawing that held only imported or skipped charts | `drawings` | NG drawings, images (charts import) |
| `legacyDrawing` | *unverified* (§18.3.1) | VML layer: comment boxes, form controls | **minimal VML emitted on XLSX export for comments**; comment notes import via `xl/comments*` / `xl/threadedComments/*` (VML box geometry/styling omitted); non-comment VML drawings still reported as `legacy_drawings` | `legacy_drawings` (only when no comments part or non-comment VML) | 5 (**implemented**, comments); NG (shapes, controls, VML box styling) |
| `legacyDrawingHF` | *unverified* (§18.3.1) | VML pictures in headers and footers | reported | `page_setup` | NG print setup |
| `drawingHF` | §18.3.1.37 | DrawingML pictures in headers and footers | reported | `page_setup` | NG print setup |
| `picture` | §18.3.1.67 | Sheet background picture | reported | `background_image` | NG images |
| `oleObjects` | §18.3.1.60 | Embedded OLE objects | reported per object | `ole_objects` | NG |
| `controls` | §18.3.1.21 | Embedded ActiveX and form controls | reported per control | `form_controls` | NG (code-bearing) |
| `webPublishItems` | §18.3.1.98 | Web publishing items | reported | `web_publish` | **Call** NG (deprecated feature) |
| `tableParts` / `tablePart` | §18.3.1.95 | Excel tables on the sheet (`xl/tables`) | **imported/exported** onto native `dh_objects(sheet_table, <id>)` with columns, headers/totals, style options, AutoFilter, and ECMA-376 structured references | `sheet.feature` `excel_tables` (only for invalid/over-cap tables) | 8a (**implemented**) |
| `extLst` | §18.2.10 | Later-version data: x14 sparklines, conditional formats, validations, slicers | x14 validation rules imported and exported, equivalent fallback twins deduplicated. Conditional format fallbacks paired by ID. Other named items reported per item and unknown extensions once | `sparklines`, `conditional_formatting`, `data_validation`, `slicers`, `protected_ranges`, `ignored_errors`, `extensions` | 7, 6 (x14 rules); NG (sparklines, slicers) |
| foreign elements (`mc:AlternateContent`) | Part 3 | Markup-compatibility wrappers, usually around controls | reported | `extensions` | NG |

## Workbook (`workbook`), children in schema order

| Element | Clause | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- | --- |
| `fileVersion` | §18.2.13 | Application that wrote the file | no content | — | — |
| `fileSharing` | §18.2.12 | Read-only recommendation, reservation password | reported when present with settings | `workbook.feature` `file_sharing` | NG protection |
| `workbookPr` | §18.2.28 | 1900/1904 date system, code name, defaults | date system imported; rest no content | — | — |
| `workbookProtection` | §18.2.29 | Structure, window and revision locks | reported when a lock is on | `workbook_protection` | NG protection |
| `bookViews` | §18.2.1 | Window positions, active tab | no content (view state) | — | — |
| `sheets` / `sheet` | §18.2.20 | Sheet names, order, visibility | **names, order & visibility imported/exported** (`visible`/`hidden`); `veryHidden` maps to `hidden` and all-hidden promotes sheet 1 | `sheet.geometry` `very_hidden_sheet`, `all_sheets_hidden` (only when converted) | 2 (**implemented**) |
| `functionGroups` | §18.2.15 | Macro function categories | reported | `function_groups` | NG VBA and macro sheets |
| `externalReferences` | §18.2.9 | Links to other workbooks | reported per link; formulas that use them are kept and reported | `external_references`; `formula.external_reference` | NG external links |
| `definedNames` / `definedName` | §18.2.6 | Workbook and sheet-scoped names, print areas | **imported/exported** onto native `dh_relational(kind='name')` (workbook/sheet scope, range & expression/`LAMBDA` definitions, comments, hidden); `_xlnm.Print_Area` / `_xlnm.Print_Titles` reported under `page_setup`; colliding/external/over-cap names reported | `workbook.feature` `defined_names` (only when omitted/colliding); `page_setup` (for print areas/titles) | 8a (**implemented**) |
| `calcPr` | §18.2.2 | Calculation mode, iteration, precision as displayed | reported when manual, iterative or reduced precision | `calculation_settings` | **Call** 10 |
| `oleSize` | §18.2.16 | Size when embedded | no content | — | — |
| `customWorkbookViews` | §18.2.4 | Named custom views | reported per view | `custom_views` | **Call** NG (view state) |
| `pivotCaches` | §18.2.18 | Pivot caches | reported through the pivot table parts | `pivot_tables` | NG pivot tables |
| `smartTagPr`, `smartTagTypes` | §18.2.21, §18.2.23 | Smart tag settings | reported | `smart_tags` | **Call** NG |
| `webPublishing`, `webPublishObjects` | §18.2.24, §18.2.26 | Web publishing settings | reported | `web_publish` | **Call** NG |
| `fileRecoveryPr` | §18.2.11 | Recovery settings | no content | — | — |
| `extLst` | §18.2.10 | x15 workbook properties and calculation features (no content); slicer caches, timelines, data model | named items reported; Excel's default extensions are no content; others reported | `slicers`, `data_model`, `pivot_tables`, `extensions` | NG |
| foreign elements (`mc:AlternateContent` absolute path, `xr:revisionPtr`) | Part 3 | Where the file was saved, revision pointers | no content | — | — |

## Cell (`c`, §18.3.1.4)

| Attribute or child | Clause | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- | --- |
| `r` | §18.3.1.4 | Cell reference | imported; invalid or duplicate rejects | — | — |
| `s` | §18.3.1.4 | Index into `cellXfs` | imported through the style mapping; an invalid index rejects | `style.*` | 3, 4 |
| `t="n"` (default) | §18.18.11 | Number | imported; out-of-range numbers become text | `cell.number_out_of_range` | — |
| `t="s"` | §18.18.11 | Shared string index | imported; invalid index rejects | — | — |
| `t="str"` | §18.18.11 | Formula string result | imported | — | — |
| `t="inlineStr"` | §18.18.11 | Inline rich string (`is`, §18.3.1.53) | **text and `<r><rPr>` rich-text runs imported/exported** onto `cells.source` + `dh_cell_attachments(kind='rich_text')` (v11 character font keys & resolved theme/indexed/tinted colors) | `sheet.rich_text` / `style.font` (only for approximated/over-cap/invalid runs) | 5 (**implemented**) |
| `t="b"` | §18.18.11 | Boolean | imported; invalid value skipped | `cell.invalid_value` | — |
| `t="d"` | §18.18.11 | ISO 8601 date | imported as a native date/time | `cell.invalid_value` | — |
| `t="e"` | §18.18.11 | Error value | **imported/exported** natively as `cells.kind = "error"` (all 9 canonical Excel error literals) | `cell.error_value` (`converted`, unrecognized error token); `cell.invalid_value` (missing `<v>`) | 8a (**implemented**) |
| other `t` | — | Not in the standard | cell skipped | `cell.unsupported_type` | — |
| `v` | §18.3.1.96 | Value or formula cache | imported (values mode, mixed fallback) | — | — |
| `f` | §18.3.1.40 | Formula (next table) | imported or degraded | `formula.*` | 8 |
| `cm` | §18.3.1.4 | Cell metadata index (dynamic arrays) | resolve active XLDAPR metadata for [supported dynamic anchors](compatibility-v0.md#dynamic-arrays-in-xlsx) | `formula.array` | 8b |
| `vm` | §18.3.1.4 | Value metadata (rich values: pictures in cells, data types) | reported per cell; the cached value is imported | `sheet.feature` `rich_values` | **Call** NG (images); data types NG |
| `ph` | §18.3.1.4 | Show phonetic guide | reported per cell (phonetic guides confirmed explicit non-goal, Dec 9, 2026 owner ruling) | `sheet.feature` `phonetic` | NG (explicit non-goal, Dec 9 owner ruling) |
| `extLst` | §18.2.10 | Later-version cell data | **not reported** (the only unreported element in this table): the reader does not look inside a cell beyond `f`, `v` and `is`, and no corpus file has one | — | **Call** open: report it if an application-saved file shows one |

## Formula (`f`, §18.3.1.40)

| Attribute or type | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- |
| `t="normal"` | Ordinary formula | imported; unevaluable formulas kept and reported, or replaced by the cache in mixed mode | `formula.unsupported_function`, `formula.name`, `formula.missing_sheet`, `formula.external_reference`, `formula.unsupported_reference`, `formula.syntax` | 8 |
| `t="shared"`, `si`, `ref` | Shared formula group | expanded per stored member, any extent in the grid; a broken group rejects; large path keeps 65,536 groups open at once per sheet | — | — |
| `t="array"`, `ref`, `aca` | Array formula | supported dynamic anchors recalculate, [fixed extents](compatibility-v0.md#fixed-array-transfer) transfer at workbook scope, no separate `aca` policy | `formula.array` or formula issue | 8b |
| `t="dataTable"`, `dt2D`, `dtr`, `r1`, `r2`, `del1`, `del2` | What-if data table | caches used or omitted | `formula.data_table` | **Call** NG (what-if tools) |
| `ca` | Recalculate flag | no content (DataHorizon recalculates); invalid value rejects | — | — |
| `bx` | Formula assigns a name (macro sheets) | no content outside macro sheets | — | NG macro sheets |
| other `t` | Not in the standard | rejects | — | — |

## Styles (`styleSheet`), top-level collections and constructs

| Construct | Clause | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- | --- |
| `numFmts` / `numFmt` | §18.8.31, *§18.8.30* | Custom and built-in number format codes | **imported/exported** (built-ins `0–49`, custom `>= 164`, multi-section, conditionals, section colors, accounting, fractions, scientific, dates/times, elapsed `[h]/[m]/[s]`; uninterpreted codes `<= 512` chars preserved verbatim & displayed as General; locale/DBNum tags ignore locale & report approximated; explicit `date_mode="native"\|"serial"` for serial date conversion) | `style.number_format` (approximated/omitted only); `cell.serial_date_converted`; `workbook.date_system` | 4 (**implemented**) |
| `fonts` / `font` | §18.8.23, *§18.8.22* | Font family, size, colour, bold, italic, underline, strike, script | **imported/exported** (family, 1–409 pt in 0.5-pt steps, RGB/theme/indexed colour, bold, italic, single/double underline, strike, superscript/subscript); Excel accounting underlines mapped and reported as approximated | `style.font` (approximated/invalid only) | 3 (**implemented**) |
| `fills` / `fill` | §18.8.21, *§18.8.20* | Pattern and gradient fills | **imported/exported** (solid RGB, all 18 Excel patterns, linear & path gradients with 2–16 stops, resolved theme/indexed/tinted colours) | `style.fill` (invalid/unsupported only) | 3 (**implemented**) |
| `borders` / `border` | §18.8.5, *§18.8.4* | Edges, line styles, colours, diagonals | **imported/exported** (all 4 cardinal edges, independent diagonals, all 14 `ST_BorderStyle` styles, per-edge resolved RGB/theme/indexed colours, automatic default colour) | `style.border` (only when mixed dual diagonals approximated on XLSX export) | 3 (**implemented**) |
| `cellStyleXfs` | §18.8.9 | Named style formats | **imported** (flattened onto each `cellXfs` entry respecting ECMA-376 `apply*` rules; native named-style definitions remain a non-goal) | — | 3 (**implemented**) |
| `cellXfs` / `xf` | §18.8.10 | Cell formats referenced by `c/@s`; `applyX`, `quotePrefix`, `pivotButton` | **imported/exported** (deduplicated tables; import cap 65,536, measured export ceiling 64,000); `quotePrefix` no content (text stays text) | `style.*` (only for out-of-tier number formats/approximations) | 3 (**implemented**) |
| `alignment` | §18.8.1 | Horizontal, vertical, wrap, rotation, indent, shrink | **imported/exported** (all 7 horizontal alignments incl. `center_across`, 5 vertical alignments, wrap, indent 0–250, rotation -90..90°, stacked vertical text `255`, shrink-to-fit); `readingOrder` reported | `style.alignment` (only for RTL / unsupported attributes) | 3 (**implemented**) |
| `protection` | §18.8.33 | Cell locked and hidden flags | no content while sheet protection is not kept (protection itself is reported) | — | NG protection |
| `cellStyles` / `cellStyle` | §18.8.8, *§18.8.7* | Style names | flattened via `cellStyleXfs` onto cells (named style catalog itself is a non-goal) | — | 3 (**implemented**, flattened) |
| `dxfs` / `dxf` | §18.8.15, *§18.8.14* | Formats used by conditional formats and tables | supported differential styles resolved and deduplicated separately | `conditional_formatting` | 7 |
| `tableStyles` / `tableStyle` | §18.8.42, *§18.8.40* | Table styles | table style name & stripe/column flags preserved on `sheet_table.style`; custom user `tableStyle` DXF definitions remain a non-goal | — | 8a (**implemented**, metadata & stripes) |
| `colors` (indexed palette, MRU) | §18.8.11 | Custom indexed palette | **imported** (`<indexedColors>` overrides and standard/system indexed palette resolved via `xlsx_colors.py`) | — | 3 (**implemented**) |
| theme colours (`theme`, `tint` on colours) | *§20.1* (DrawingML theme) | Colours from the theme part | **imported** (resolved onto native RGB via `xlsx_colors.py` using `xl/theme/theme*.xml` and ECMA-376 tint formula) | — | 3 (**implemented**) |
| `extLst` | §18.2.10 | x14 slicer styles and later data | no content until the features that use them exist | — | NG slicers |

## Shared strings (`sst`)

| Construct | Clause | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- | --- |
| `si` with `t` | *§18.4.8* | Plain string | imported | — | — |
| `si` with `r` runs and `rPr` | *§18.4.4* | Rich text runs | **text and `<r><rPr>` rich-text runs imported/exported** onto `cells.source` + `dh_cell_attachments(kind='rich_text')` (including streaming `ImportStage` v6 `strings.runs` attachment in $O(1)$ RAM) | `sheet.rich_text` / `style.font` (only for approximated/over-cap/invalid runs) | 5 (**implemented**) |
| `rPh` (phonetic runs) | *§18.4.6* | Phonetic readings | text excluded; reported once per string (phonetic guides confirmed explicit non-goal, Dec 9, 2026 owner ruling) | `workbook.feature` `phonetic` | NG (explicit non-goal, Dec 9 owner ruling) |
| `phoneticPr` | §18.4.3 | Phonetic display settings | no content | — | — |

## Related parts

| Part | Holds | Status | Report entry | Owner |
| --- | --- | --- | --- | --- |
| Tables (`xl/tables/*`) | Excel table definitions | **imported/exported** onto native `sheet_table` objects; ECMA-376 structured references evaluated natively and rewritten on table/column rename | `excel_tables` (only for invalid/over-cap tables) | 8a (**implemented**) |
| Comments (`xl/comments*`) and threaded comments (`xl/threadedComments/*`, `xl/persons/person.xml`) | Notes and threads | **imported/exported** onto native `dh_cell_attachments(kind='comment')` (unified threads with `resolved`, authors, timestamps, deduplicating Excel's synthetic `[Threaded comment]` legacy fallback); rich formatting inside comments flattened to plain text | `sheet.comment` (`approximated` for `rich_text_in_comments`/truncation, `omitted` if over cap); `comments` (only when part is missing/unreadable) | 5 (**implemented**) |
| Sheet relationship parts (`xl/worksheets/_rels/*.rels`) | Links from a sheet to its comments, drawings, tables, hyperlink targets | read as a stream for the report; absent or empty declares nothing; unreadable is reported; a DTD or entity rejects | `relationships_unreadable` | — |
| Drawings and charts (`xl/drawings/*`, `xl/charts/*`, `xl/media/*`) | Shapes, pictures, charts | drawings reported per sheet unless they held only charts; chart parts are not itemized (each chart has a `chart.*` entry) | `drawings` | NG charts, drawings, images |
| Chart sheets, dialog sheets, macro sheets | Sheets that are not worksheets | reported, one entry per kind with the sheets as samples; no native sheet is created; choosing one at selection scope is `INVALID_ARGUMENT` | `workbook.feature` `chart_sheets`, `dialog_sheets`, `macro_sheets` | **Call** NG (charts, macro sheets) |
| Pivot tables and caches (`xl/pivotTables/*`, `xl/pivotCache/*`) | Pivot tables | reported per pivot table part | `pivot_tables` | NG pivot tables |
| External links (`xl/externalLinks/*`) | Linked workbooks and their cached values | reported per `externalReference` | `external_references` | NG external links |
| Defined-name scopes (`localSheetId`) | Sheet-scoped names | **imported/exported** onto `dh_relational(kind='name').scope_sheet_id` with Excel-compatible sheet shadowing | `defined_names` (only when omitted/colliding) | 8a (**implemented**) |
| Calculation chain (`xl/calcChain.xml`) | Excel's last calculation order | no content (derived; DataHorizon builds its own dependencies) | — | — |
| Theme (`xl/theme/*`) | Colours and fonts | **theme colour scheme imported** (resolved to RGB via `xlsx_colors.py`); theme part itself is not retained natively | — | 3 (**implemented**) |
| Custom XML (`customXml/item*.xml`) | Data islands | reported per item | `custom_xml` | NG |
| VBA (`xl/vbaProject.bin`) | Macro code | reported; never activates | `vba` | NG VBA |
| Connections and query tables (`xl/connections.xml`, `xl/queryTables/*`) | External data connections | reported | `connections`, `query_tables` | NG external data |
| Embeddings (`xl/embeddings/*`) | Embedded objects | reported per part | `embedded_objects` | NG |
| Slicers, timelines (`xl/slicers/*`, `xl/timelines/*`) | Slicer definitions | reported per part | `slicers` | NG slicers |
| Data model (`xl/model/*`) | Power Pivot model | reported | `data_model` | NG data model |
| Rich values and metadata (`xl/richData/*`, `xl/metadata.xml`) | Rich cell values, dynamic-array metadata | XLDAPR dynamic subset transferred, rich values reported through `vm` | `rich_values`, `formula.array` | NG / 8b |
| Custom document properties (`docProps/custom.xml`) | User-defined document properties | reported | `document_properties` | **Call** NG |
| Core and app properties (`docProps/core.xml`, `app.xml`) | Author, dates, application statistics | **not reported**: every file has them and they describe the file, not the workbook's content | — | **Call** open for the owner (section 14) |
| Printer settings (`xl/printerSettings/*`) | Printer driver data | no content (printer specific) | — | NG print setup |

## ODS counterparts

The ODS readers import and export all Increment 2 sheet geometry, Increment 3
wider cell styles, Increment 4 number formats, Increment 5 cell attachments, and
Increment 8a formula-reach
constructs natively (spanned/covered
merged ranges, column widths, row heights, sheet defaults, collapsed/hidden rows
and columns, frozen panes from `settings.xml`, hidden tables via
`table:display="false"`, sheet tab colours via `table:tab-color` / `settings.xml`
`TabColor`, half-point font sizes, underline, strikethrough, super/subscript,
vertical alignment, indent, rotation, vertical text, shrink-to-fit, per-edge
border colors and diagonals, `<draw:gradient>` fills,
`table:default-cell-style-name` column/row defaults, ODF 1.3
`<number:*-style>` data styles including `<style:map>` multi-section conditions
and `fo:color` section colors via `ods_formats.py`, `<text:a>` cell hyperlinks
with ODF `#Sheet.A1` internal-anchor translation, `<office:annotation>` comments
(flattening multi-entry threads into chronological paragraphs on ODS export),
`<text:span>` rich-text runs via `style:family="text"` styles (including spans
nested inside `<text:a>`) via `ods_attachments.py`, workbook- and sheet-scoped
`<table:named-range>` / `<table:named-expression>`, `<table:database-range>`
onto native `sheet_table` / `auto_filter`, `calcext:value-type="error"` error
literals, OpenFormula 3D / whole-row/column / inline-array formulas, and
structured-reference A1 translation on ODS export via `ods_tables.py`),
reporting conversions or
clamping under `sheet.geometry`, ODS style/number-format approximations (hatch
patterns, multi-stop gradients, dash-dot border mappings, Excel-only repeat/padding
modifiers, non-Gregorian calendars) under `style.*`, attachment approximations
or omissions (multiple links in one cell, unsafe hyperlink schemes, rich text
inside annotations, multi-entry comment flattening on export, over-cap items)
under `sheet.hyperlink`, `sheet.comment`, and `sheet.rich_text`, invalid tab colours as
`sheet.feature` `tab_colour`, and unreadable `settings.xml` as
`workbook.feature` `view_settings_unreadable`. ODS content validations transfer with supported conditions and repeated blank spans. See the [compatibility contract](compatibility-v0.md#data-validation-in-native-format-15). Remaining omissions include row and column groups (`outline`), missing or selection-only rules (`data_validation`), unsupported LibreOffice conditional formats or unsupported fallback
`style:map` conditions (`conditional_formatting`), unsupported database-range
filter predicates (`auto_filter`), protected tables (`sheet_protection`), print ranges
(`page_setup`), shapes and frames (`drawings`), scenarios, form controls, split
panes (`split_panes`); and for the workbook: colliding/invalid named expressions
(`defined_names`), DDE links and linked sheets (`external_references`),
structure protection (`workbook_protection`), iteration and
precision-as-shown (`calculation_settings`), tracked changes, label ranges,
consolidation, data pilot tables (`pivot_tables`), embedded objects and Basic
macros (`macros`). Not detected in ODS: page styles (master pages with headers
and footers), because LibreOffice writes page defaults in every file and
telling a chosen value from its default needs a reference to the producing
application's defaults (listed for the owner in plan section 14).
