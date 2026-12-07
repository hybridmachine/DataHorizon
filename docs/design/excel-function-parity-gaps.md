# Excel Function Parity — Unmatched & Caveated Functions (Ready to Discuss)

Status: Draft 0.1 | December 5, 2026 | Ready for owner discussion after implementing all **495 / 532 (93.0%)** matchable functions from Microsoft's [Excel functions (by category)](https://support.microsoft.com/en-us/excel/excel-functions-by-category) catalog.

**Related documents:**
- [Excel function parity plan](excel-function-parity-plan.md)
- [Excel function parity swarm design](excel-function-parity-design.md)
- [Programmatic parity audit](evidence/excel-function-parity-audit.txt)
- [Verification evidence](evidence/excel-function-parity-verification.txt)
- [Compatibility tier 0](compatibility-v0.md)

---

## 1. Context & Degrade-Never-Block Guarantee

DataHorizon now implements **495** of the **532** unique worksheet functions listed on Microsoft's official category page (reaching **100.0% parity** in 8 of 15 categories: Compatibility, Database, Date & Time, Engineering, Financial, Logical, Math & Trigonometry, and Statistical).

For all **37** unimplemented functions below, DataHorizon's Increment 1 degrade-never-block contract ensures imported workbooks never lose data:

- Imported XLSX formulas calling any of the 37 functions are preserved verbatim with `_xlfn.` prefixes restored on export.
- Their cell references remain maintained through structural row/column edits, sheet renames, copy/fill, and cut/move.
- `mixed` import mode retains their Excel cached values, and every degraded formula is itemized in the conversion report.

---

## 2. Part A — 37 Cannot Match Functions (10 Groups)

| # | Group | Count | Functions | Core Blocker | Proposed Decision for Discussion |
| --- | --- | ---: | --- | --- | --- |
| **A1** | **OLAP Cubes** | 7 | `CUBEKPIMEMBER`, `CUBEMEMBER`, `CUBEMEMBERPROPERTY`, `CUBERANKEDMEMBER`, `CUBESET`, `CUBESETCOUNT`, `CUBEVALUE` | Requires a live SQL Server Analysis Services (SSAS) / Power Pivot OLAP Data Model executing MDX queries (explicit non-goal in [excel-fidelity-plan.md](excel-fidelity-plan.md) §2). | Confirm permanent non-goal; direct analytical workflows to SQLite views, saved SQL queries, and workbook Python macros. |
| **A2** | **Microsoft 365 Dot Functions** | 9 | `.GetFieldNames()`, `.GetFields()`, `.GetFieldValues()`, `.HasField()`, `.RemoveFields()`, `.SetEntityText()`, `.SetFields()`, `.SetIcon()`, `.SetNumberFormat()` | Operates on Microsoft 365's proprietary Rich Entity / Linked Data Type nested cell-object model (nested key-value records, icons, value-level formats in a single cell), which is a non-goal ([excel-fidelity-plan.md](excel-fidelity-plan.md) §2–§3) and incompatible with scalar SQLite cell storage. | Confirm permanent non-goal; structured SQLite tables and workbook Python helpers cover structured-record needs natively. |
| **A3** | **Rich Entities & Value-Attached Formatting** | 3 | `ENTITY`, `FIELDVALUE`, `FORMATNUMBER` | Core constructors and accessors for the same Microsoft 365 Rich Entity / Linked Data Type / value-level-format model as Group A2. | Confirm permanent non-goal alongside Group A2. |
| **A4** | **Cloud AI & Market Data APIs** | 3 | `STOCKHISTORY`, `DETECTLANGUAGE`, `TRANSLATE` | Requires live network calls to proprietary paid Microsoft 365 cloud services (Refinitiv/LSEG market data and Microsoft Translator); violates DataHorizon's offline, deterministic, zero-cloud-dependency calculation engine. | Confirm permanent non-goal in worksheet formulas; recommend approved workbook Python macros or external SDK scripts for live API fetches. |
| **A5** | **Live Outbound HTTP & Remote In-Cell Images** | 2 | `WEBSERVICE`, `IMAGE` | Makes outbound HTTPS requests during formula evaluation, violating DataHorizon's side-effect-free, bounded-deadline snapshot calculation contract; `IMAGE` also requires rich in-cell image rendering (non-goal). | Confirm `WEBSERVICE` as permanent non-goal (belongs in approved Python macros); decide whether `IMAGE` stays a permanent non-goal or could ever support local workbook-embedded assets. |
| **A6** | **Windows DLL / XLL / COM Automation** | 3 | `CALL`, `REGISTER.ID`, `RTD` | Loads/invokes native Windows DLL/XLL binaries (`CALL`, `REGISTER.ID`) or subscribes to Windows COM Automation push servers (`RTD`); Windows-only and breaks DataHorizon's cross-platform, inert-workbook security model. | Confirm permanent non-goal; custom Python UDFs (future increment) are DataHorizon's cross-platform, sandboxed equivalent. |
| **A7** | **PivotTable Report Query** | 1 | `GETPIVOTDATA` | Queries a native Excel PivotTable layout/cache object; PivotTables are an explicit non-goal ([excel-fidelity-plan.md](excel-fidelity-plan.md) §2). Formula-based `GROUPBY` and `PIVOTBY` are implemented. | Confirm permanent non-goal unless native PivotTables are ever added to scope. |
| **A8** | **Host OS / Excel Process Environment** | 1 | `INFO` | Reports host OS internals (`"pcdos"`/`"mac"`, Excel build `"release"`, active window `"origin"`, `"directory"`, memory stats); omitted even in Excel for the web and incompatible with DataHorizon's headless/remote client-agnostic service engine. | Confirm permanent non-goal. |
| **A9** | **East-Asian Phonetic Guides** | 1 | `PHONETIC` | Extracts Excel `<rPh>` furigana phonetic-guide runs attached to cells; DataHorizon cells store plain UTF-8 text without `<rPh>` metadata (deferred/unmodeled in [excel-fidelity-plan.md](excel-fidelity-plan.md) §3). | Confirm permanent non-goal (or defer unless rich text `<rPh>` storage is later added in Increment 5). |
| **A10** | **Locale-Dependent DBCS Byte Functions** | 7 | `FINDB`, `LEFTB`, `LENB`, `MIDB`, `REPLACEB`, `RIGHTB`, `SEARCHB` | In Excel, `*B` functions switch behavior based on the host OS/Office editing language: Shift-JIS/GBK/Big5/CP949 byte counting on DBCS installs vs identical to code-point functions (`FIND`/`LEFT`/…) on SBCS/English installs. DataHorizon is intentionally locale-independent UTF-8 with no host-codepage sniffing. | Confirm leaving unimplemented (avoids silently diverging from DBCS Excel), **or** decide whether to alias them to SBCS code-point or UTF-8 byte semantics with an explicit compatibility note. |

---

## 3. Part B — 10 Caveated / Dependency-Gated Groups (Implemented)

These functions **are implemented and passing tests**, with explicit parity boundaries or cross-increment hooks to confirm:

| # | Group | Implemented Functions | Current Behavior & Boundary | Decision / Follow-Up |
| --- | --- | --- | --- | --- |
| **B1** | **Cell Metadata Introspection** | `CELL` | Deterministic data/coordinate `info_type`s (`"address"`, `"col"`, `"row"`, `"contents"`, `"type"`) work and are marked volatile. UI/host-dependent types (`"width"`, `"filename"`, `"protect"`, `"prefix"`, `"format"`, `"color"`, `"parentheses"`) and omitted-ref without `current_cell` return `#VALUE!`. | Confirm whether `"format"` (after Increment 4) should be wired in, or keep the strict data-only boundary. |
| **B2** | **Hidden-Row & Filter Subtotals** | `SUBTOTAL`, `AGGREGATE` | All 11/19 function codes, error-ignoring options, nested `SUBTOTAL`/`AGGREGATE` skipping, and **manual hidden-row exclusion (`101–111`, options `1, 3, 5, 7`)** backed by native v10 `presentation` hidden rows are implemented and wired (**Increment 2**, `CALCULATION_VERSION = 9`, session-local with generation invalidation on hidden-row change). AutoFilter-row exclusion (`1–11`, `include_manual_hidden=False`) awaits AutoFilter (**Increment 8a**). | Wire `include_manual_hidden=False` to AutoFilter rows when Increment 8a lands. |
| **B3** | **Number-Format Engine** | `TEXT` (`service/datahorizon/format_codes.py`) | Pure-Python Excel format-code parser and renderer supporting 4 sections, conditionals, colors, numeric/scientific/fraction, invariant English date/time, elapsed `[h]/[m]/[s]`, and currency symbols. | Confirm reusing `format_codes.py` as the shared engine for Excel Fidelity Increment 4 (cell display formatting & Format Cells UI). |
| **B4** | **Locale-Invariant Parsing & Currency** | `DATEVALUE`, `TIMEVALUE`, `VALUE`, `DOLLAR` | Uses invariant English month names, `.` decimal, `,` grouping, `$` currency (`DOLLAR`), and ISO + standard US date/time formats rather than sniffing the host OS locale. | Confirm invariant-locale contract holds across desktop and remote REST services. |
| **B5** | **Fullwidth / Halfwidth Conversion** | `ASC`, `DBCS` | Applies deterministic Unicode fullwidth/halfwidth ASCII + Katakana conversion unconditionally (whereas Excel gates them on DBCS language installation). | Confirm unconditional deterministic Unicode conversion as the documented contract. |
| **B6** | **Regular Expressions** | `REGEXEXTRACT`, `REGEXREPLACE`, `REGEXTEST` | Backed by Python stdlib `re` (with pattern-length cap, ReDoS guard, and multi-match/capture-group array spill in Phase 6). Covers almost all PCRE2 syntax except Unicode property escapes (`\p{L}`) and niche PCRE2 backtracking verbs. | Confirm Python `re` parity is acceptable under the stdlib-only runtime rule. |
| **B7** | **XML / XPath Querying** | `FILTERXML` (`formulas/xpath1.py`) | Pure-Python XXE/entity-disabled XPath 1.0 evaluator over `xml.etree.ElementTree` with 64 KiB XML cap and multi-node array spill. | Confirm rejecting `<!DOCTYPE`/`<!ENTITY` and keeping the 64 KiB cap as permanent security invariants. |
| **B8** | **Interactive Hyperlinks** | `HYPERLINK` | Evaluates and returns `friendly_name` (or `link_location`) as display text with exact error propagation. Making formula cells clickable in the Qt grid and exported as active links awaits **Increment 5** (Hyperlinks). | Track formula-produced link metadata wiring as an acceptance item on Excel Fidelity Increment 5. |
| **B9** | **Exponential Smoothing Optimizer** | `FORECAST.ETS`, `FORECAST.ETS.CONFINT`, `FORECAST.ETS.SEASONALITY`, `FORECAST.ETS.STAT` | Implements exact Holt-Winters AAA equations, missing-point interpolation, duplicate aggregation, autocorrelation seasonality detection, and bounded Nelder-Mead optimization. Small numerical variance vs Excel can appear on noisy/ambiguous series where Microsoft's optimizer initialization/stopping rules are undocumented. | Accept documented optimizer tolerance for noisy/ambiguous series. |
| **B10** | **Calendar & Snapshot Clock** | All Date/Time & Bond functions (`DATE`, `DAYS`, `YEARFRAC`, `COUP*`, `PRICE*`, `YIELD*`, `TODAY`, `NOW`, …) | Preserves DataHorizon's real Gregorian calendar (serial 60 / `1900-02-29` returns `#NUM!`; exact parity with Excel for all dates ≥ `1900-03-01`) and UTC snapshot clock for `TODAY()`/`NOW()`. | Confirm preserving DataHorizon's existing Gregorian/UTC contract across all temporal and fixed-income functions. |
