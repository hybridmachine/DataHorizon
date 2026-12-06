# Excel function parity plan

Draft 0.2 | December 5, 2026 | Status: approved (**Owner**); detailed agent-swarm execution design written in [excel-function-parity-design.md](excel-function-parity-design.md).

**Source baseline:** [Excel functions (by category)](https://support.microsoft.com/en-us/excel/excel-functions-by-category) (Microsoft Support, fetched December 5, 2026)  
**Related documents:** [Excel function parity swarm design](excel-function-parity-design.md), [Excel fidelity programme](excel-fidelity-plan.md), [Compatibility tier 0](compatibility-v0.md), [Calculation stage 3 design](calculation-stage-3-design.md), [Formula coverage follow-on](formula-coverage-next-ten.md)

This document plans DataHorizon's path to Excel worksheet-function parity across every function published on Microsoft's official category catalog. Functions that cannot match Excel parity are explicitly documented in Section 5 for review after the matchable set is implemented. Decisions marked **Owner** were settled by the owner; **Call** marks a proposal open to reversal.

---

## 1. Executive Summary & Inventory Reconciliation

Microsoft's **Excel functions (by category)** reference lists **529 table rows** across **15 categories** (excluding the top "Our 10 featured functions" callout, which duplicates entries in the category tables). Reconciling that page into unique worksheet functions yields **532 unique functions**:

- **+7 paired DBCS rows** in Text functions (`FIND, FINDB`, `LEFT, LEFTB`, `LEN, LENB`, `MID, MIDB`, `REPLACE, REPLACEB`, `RIGHT, RIGHTB`, `SEARCH, SEARCHB`) split into individual functions.
- **−4 cross-category duplicates** on Microsoft's page (`CONCATENATE` in Compatibility & Text; `FLOOR` in Compatibility & Math; `FORECAST` in Compatibility & Statistical; `LET` in Logical & Math).
- **1 typo on Microsoft's page:** Math row 57 reads `RANDARRA (2021)`, tracked here under its real Excel name `RANDARRAY`.

| Bucket | Count | Share | Notes |
| --- | ---: | ---: | --- |
| **Already implemented** | 53 | 10.0% | Live in `service/datahorizon/functions.py`; includes 7 partial-tier functions scheduled for full Excel parity upgrades |
| **Matchable & planned (Phases 1–6)** | 442 | 83.1% | Pure-Python stdlib implementations across 6 dependency-ordered phases (21 PR-sized sub-waves) |
| **Target implemented total** | **495** | **93.0%** | **8 of 15 Microsoft categories reach 100% parity** |
| **Cannot match (documented for discussion)** | 37 | 7.0% | OLAP cubes, M365 rich entities/dot methods, cloud/network APIs, Windows DLL/COM, PivotTable, host OS info, furigana, locale-dependent DBCS `*B` |
| **Total unique Excel functions** | **532** | **100.0%** | Every function on Microsoft's page accounted for with zero overlaps or omissions |

### Parity Breakdown by Microsoft Category

| Microsoft Category | Total Unique | Implemented | Planned (Phases 1–6) | Cannot Match | Target Parity |
| --- | ---: | ---: | ---: | ---: | ---: |
| Compatibility | 41 | 0 | 41 | 0 | **100.0%** |
| Cubes | 7 | 0 | 0 | 7 | 0.0% |
| Database functions | 12 | 0 | 12 | 0 | **100.0%** |
| Date and time functions | 25 | 10 | 15 | 0 | **100.0%** |
| Dot functions | 9 | 0 | 0 | 9 | 0.0% |
| Engineering functions | 54 | 0 | 54 | 0 | **100.0%** |
| Financial functions | 55 | 0 | 55 | 0 | **100.0%** |
| Information functions | 22 | 6 | 14 | 2 | **90.9%** |
| Logical functions | 19 | 6 | 13 | 0 | **100.0%** |
| Lookup and reference functions | 42 | 3 | 34 | 5 | **88.1%** |
| Math and trigonometry functions | 81 | 7 | 74 | 0 | **100.0%** |
| Statistical functions | 110 | 7 | 103 | 0 | **100.0%** |
| Text functions | 49 | 14 | 24 | 11 | **77.6%** |
| Add-in UDFs (`CALL`, `EUROCONVERT`, `REGISTER.ID`) | 3 | 0 | 1 | 2 | **33.3%** |
| Web functions | 3 | 0 | 2 | 1 | **66.7%** |
| **Total** | **532** | **53** | **442** | **37** | **93.0%** |

---

## 2. Architectural Constraints & Phase Dependencies

All work preserves DataHorizon's agreed architecture:

1. **Python standard library and SQLite only in `service/`** ([excel-fidelity-plan.md](excel-fidelity-plan.md) §2, [calculation-stage-3-design.md](calculation-stage-3-design.md) §3). No `scipy`, `numpy`, or `lxml` runtime dependencies — numerical special functions, matrix algebra, financial solvers, format-code parsing, and XPath 1.0 are implemented in pure Python using `math`, `cmath`, `decimal`, `statistics`, `re`, `urllib.parse`, and `xml.etree.ElementTree`.
2. **Single shared engine** across desktop GUI, REST (`/v1/functions`, `/v1/capabilities`), managed CLI, Python SDK, and workbook Python hooks/macros.
3. **Native format v9 calculation store coherence** (`service/datahorizon/calculation_store.py`, `calculation_freshness.py`, `calculation_results.py`):
   - Every merged wave increments `CALCULATION_VERSION` and updates the SHA-256 function-set pin in `tests/test_calculation_freshness.py` so stale stored results clear cleanly on open.
   - Volatile functions (`TODAY`, `NOW`, `RAND`, `RANDBETWEEN`, `RANDARRAY`, `OFFSET`, `INDIRECT`, `CELL`) and dynamic-precedent formulas are tracked via a centralized volatile/dynamic registry in `calculation_results.py` so they are never falsely cached as static.
4. **Bounded execution & safety:** All new functions respect `Calculator.check()` / `charge()` (`FORMULA_CELL_LIMIT = 4,194,304`, 0.25 s / 2 s deadlines), 32,767-char / 64 KiB UTF-8 text caps, bounded iteration counts for root-finders and series, ReDoS-safe regex guards, and XXE/entity-free XML parsing.
5. **Interchange parity:** Every new function is registered in `service/datahorizon/functions.py` (with executable catalog examples verified by `tests/test_function_catalog.py`), mapped for XLSX `_xlfn.` / `_xlws.` prefixes in `xlsx_future_functions.py`, and mapped for OpenFormula / `COM.MICROSOFT.*` in `ods.py`.

**Phase order:** Phase 0 → Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 5 → Phase 6 (scalar/non-spill coverage first, followed by the dynamic-array/spill engine in Phase 6). **Owner** (December 5, 2026)

```mermaid
flowchart TD
    P0["Phase 0: Engine Modularization, Parser & Store Foundations"]
    P1["Phase 1: Core Math, Trig, Logical, Info & Aggregates (87)"]
    P2["Phase 2: Date/Time, Text, Pure Web/Add-in & Database (54)"]
    P3["Phase 3: Classic Lookup & Reference + Existing Upgrades (15)"]
    P4["Phase 4: Statistical, Distributions & Compatibility (136)"]
    P5["Phase 5: Financial & Engineering (109)"]
    P6["Phase 6: Dynamic Arrays, Spill Engine, Matrix & LAMBDA/LET (41)"]

    I2["Excel Fidelity Inc. 2/8a (Hidden Rows & AutoFilter)"]
    I4["Excel Fidelity Inc. 4 (Number-Format Engine)"]
    I5["Excel Fidelity Inc. 5 (Hyperlinks Attachment)"]
    I8a["Excel Fidelity Inc. 8a (Defined Names & Error Literals)"]

    P0 --> P1
    P0 --> P2
    P0 --> P3
    P1 --> P4
    P2 --> P5
    P1 --> P5
    P3 --> P6
    P4 --> P6
    P0 --> P6

    P2 -. "reusable format_codes.py accelerates" .-> I4
    I2 -. "hidden-row SUBTOTAL/AGGREGATE" .-> P1
    I5 -. "clickable HYPERLINK()" .-> P3
    I8a -. "names in LAMBDA/LET & refs" .-> P6
```

---

## 3. Baseline Audit: Already Implemented Functions (53) & Parity Upgrades

All 53 functions currently in `service/datahorizon/functions.py` map to Microsoft's catalog:

- **Date/time (10):** `DATE`, `DAY`, `HOUR`, `MINUTE`, `MONTH`, `NOW`, `SECOND`, `TIME`, `TODAY`, `YEAR`
- **Aggregate / Math / Stats (14):** `ABS`, `AVERAGE`, `COUNT`, `COUNTA`, `COUNTIF`, `COUNTIFS`, `MAX`, `MIN`, `ROUND`, `ROUNDDOWN`, `ROUNDUP`, `SUM`, `SUMIF`, `SUMIFS`
- **Logical (6):** `AND`, `IF`, `IFERROR`, `IFNA`, `NOT`, `OR`
- **Text (14):** `CONCAT`, `EXACT`, `FIND`, `LEFT`, `LEN`, `LOWER`, `MID`, `REPLACE`, `RIGHT`, `SEARCH`, `SUBSTITUTE`, `TEXTJOIN`, `TRIM`, `UPPER`
- **Lookup (3):** `INDEX`, `MATCH`, `XLOOKUP`
- **Information (6):** `ISBLANK`, `ISERROR`, `ISLOGICAL`, `ISNA`, `ISNUMBER`, `ISTEXT`

### Parity-Gap Upgrades Required on Existing 53 Functions

| Function(s) | Current Tier Limitation | Planned Upgrade (Phase) |
| --- | --- | --- |
| `XLOOKUP` | Only `match_mode=0`, `search_mode=1`, scalar return, no omitted optional args | Full `match_mode` (`-1`, `0`, `1`, `2` wildcard), `search_mode` (`1`, `-1`, `2`, `-2` binary), omitted args (Phase 3); 2D multi-column/row array return spill (Phase 6) |
| `MATCH` | Requires explicit `match_type=0`, literal text only (no wildcards) | Optional `match_type` (default `1`), approximate ascending (`1`) & descending (`-1`), wildcard support (`*`, `?`, `~`) in mode `0` (Phase 3) |
| `INDEX` | Scalar only; no `0` whole-row/column slice; no multi-area `area_num`; cannot return reference | Reference-returning `INDEX` usable with `:` and `OFFSET`, multi-area `(r1, r2)` + `area_num` (Phase 3); `row=0`/`col=0` array slices (Phase 6) |
| `ROUND`, `ROUNDUP`, `ROUNDDOWN` | Rejects fractional `num_digits` and digits outside `[-15, 15]` | Truncate fractional `num_digits` toward zero and support full finite binary64 digit range (Phase 1A) |
| `SUMIF` | Rejects `sum_range` shapes differing from `criteria_range` | Support Excel's top-left anchor resizing rule when `sum_range` shape differs (Phase 1E) |
| All scalar functions | No element-wise array lifting or spill | Element-wise broadcasting/lifting & implicit intersection `@` (Phase 6A) |

---

## 4. Detailed Phase-by-Phase Implementation Plan

### Phase 0: Formula Engine Foundations & Parser Prerequisites

`service/datahorizon/formula.py` is currently 1,637 lines with a monolithic `if name == ...` dispatcher and a narrow tokenizer that cannot parse dotted names (`STDEV.S`, `T.DIST.2T`), omitted arguments (`INDEX(A1:C3, , 2)`), or non-`#REF!` error literals. Scaling cleanly to 495 functions requires this foundation first.

- **0.1 Modular Package Split (`service/datahorizon/formulas/`):**
  - Keep `service/datahorizon/formula.py` as a thin backward-compatible re-export module so existing imports continue working untouched.
  - Split into `formulas/parser.py`, `formulas/refs.py`, `formulas/evaluator.py`, `formulas/coercion.py`, `formulas/criteria.py`, `formulas/registry.py`, and domain modules (`fn_math.py`, `fn_trig.py`, `fn_logical.py`, `fn_info.py`, `fn_datetime.py`, `fn_text.py`, `fn_database.py`, `fn_lookup.py`, `fn_stats.py`, `fn_distributions.py`, `fn_financial.py`, `fn_engineering.py`, `fn_web.py`, `fn_arrays.py`, `fn_lambda.py`, `fn_compat.py`).
  - Replace the `if/elif` call chain with a decorator/table-driven registry carrying `(handler, min_args, max_args, volatile, dynamic_precedents, takes_refs, array_lifting, catalog_meta)`.
- **0.2 Parser & Evaluator Syntax Upgrades:**
  - **Dotted identifiers** in `TOKEN` (`[A-Za-z_][A-Za-z_0-9.]*`) so all `.`-names (`FLOOR.MATH`, `WORKDAY.INTL`, `CHISQ.DIST.RT`, `FORECAST.ETS.CONFINT`, `ERROR.TYPE`, `ISO.CEILING`) lex and parse natively.
  - **All Excel error literals** in `TOKEN` and `CELL_ERRORS`: `#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`, plus `#SPILL!` and `#CALC!` for Phase 6.
  - **Omitted arguments** (`("missing",)` AST node) for calls like `=PV(0.05, 10, , 1000)` or `=XLOOKUP(A1, B1:B9, C1:C9, , 2)`.
  - **Whole-column (`A:C`) and whole-row (`1:10`) references** wired into `range_geometry` / `scanned` (already scanned by `formula_refs.py`, bounded cleanly by sparse SQLite scans so `=SUM(A:A)` only visits stored cells).
  - **Reference operators:** Multi-area union `(A1:B2, C3:D4)`, range intersection (space operator `A1:C3 B2:D4` returning `#NULL!` when disjoint), and reference-valued range expressions (`A1:INDEX(A1:A10, 5)`).
  - **3D sheet references (`Sheet1:Sheet3!A1:B5`)** resolved via workbook sheet display order for 3D-compatible aggregates.
- **0.3 Volatile & Dynamic-Precedent Calculation Store Integration:**
  - Replace the hardcoded `node[1] in ("TODAY", "NOW")` check in `service/datahorizon/calculation_results.py` with `registry.is_volatile(name)` and `registry.has_dynamic_precedents(name)` (`OFFSET`, `INDIRECT`, dynamic `INDEX`).
  - Update `formula_admission.py` to recognize dotted function names, omitted args, whole-row/column refs, and union/intersection operators as evaluable as each wave lands.
- **0.4 Interchange Prefix Audit (`xlsx_future_functions.py` & `ods.py`):**
  - Add missing Microsoft `_xlfn.` / `_xlws.` entries (`GROUPBY`, `PIVOTBY`, `TRIMRANGE`, `ISO.CEILING`, `PERCENTOF`, `DBCS`) and expand `ods.py` OpenFormula function mapping table.
- **0.5 Parity Test Harness:**
  - Add `tests/formulas/` with per-wave unit suites, catalog example tests, XLSX/ODS round-trip tests, and a golden-value differential runner with documented tolerance classes:
    - **Tier 0 (Exact):** integers, Booleans, strings, error codes, date/time components.
    - **Tier 1 (`<= 1e-12` relative):** elementary math, trig, linear algebra, descriptive stats, TVM financial formulas.
    - **Tier 2 (`<= 1e-9` relative):** special probability distributions, inverse CDFs, Bessel functions, iterative bond/IRR solvers.

---

### Phase 1: Core Scalar Math, Trig, Logical, Information & Range Aggregates (87 new functions)

Zero array-spill dependency; delivers the highest everyday formula coverage immediately.

- **Wave 1A — Core Math, Rounding & Combinatorics (33):**  
  `CEILING`, `CEILING.MATH`, `CEILING.PRECISE`, `COMBIN`, `COMBINA`, `EVEN`, `EXP`, `FACT`, `FACTDOUBLE`, `FLOOR`, `FLOOR.MATH`, `FLOOR.PRECISE`, `GCD`, `INT`, `ISO.CEILING`, `LCM`, `LN`, `LOG`, `LOG10`, `MOD`, `MROUND`, `MULTINOMIAL`, `ODD`, `PI`, `POWER`, `PRODUCT`, `QUOTIENT`, `RAND` *(volatile)*, `RANDBETWEEN` *(volatile)*, `SIGN`, `SQRT`, `SQRTPI`, `TRUNC`  
  *(Plus parity upgrade to existing `ROUND`, `ROUNDUP`, `ROUNDDOWN`.)*
- **Wave 1B — Trigonometry & Hyperbolics (23):**  
  `ACOS`, `ACOSH`, `ACOT`, `ACOTH`, `ASIN`, `ASINH`, `ATAN`, `ATAN2`, `ATANH`, `COS`, `COSH`, `COT`, `COTH`, `CSC`, `CSCH`, `DEGREES`, `RADIANS`, `SEC`, `SECH`, `SIN`, `SINH`, `TAN`, `TANH`
- **Wave 1C — Number Bases, Roman Numerals & Power Series (5):**  
  `ARABIC`, `BASE`, `DECIMAL`, `ROMAN` *(all 5 conciseness forms `0–4`)*, `SERIESSUM`
- **Wave 1D — Logical, Inspection & Metadata Scalars (19):**  
  `FALSE`, `TRUE`, `IFS`, `SWITCH`, `XOR`, `ERROR.TYPE`, `ISERR`, `ISEVEN`, `ISFORMULA`, `ISNONTEXT`, `ISODD`, `ISREF`, `N`, `NA`, `SHEET`, `SHEETS`, `TYPE`, `CELL` *(partial — see §6)*, `SUMSQ`
- **Wave 1E — Range Pairwise Products & Subtotals (7):**  
  `SUMPRODUCT`, `SUMX2MY2`, `SUMX2PY2`, `SUMXMY2`, `PERCENTOF`, `SUBTOTAL` *(nested-subtotal skip immediately; hidden/filtered-row skip hooks into Increment 2/8a)*, `AGGREGATE` *(all 19 function codes & error-skip options; hidden-row skip hooks into Increment 2/8a)*  
  *(Plus `SUMIF` top-left resizing upgrade.)*

---

### Phase 2: Date & Time, Text, Offline Web/Add-in & Database (54 new functions)

Completes 100% of Date & Time and Database categories and all non-spill Text functions.

- **Wave 2A — Date & Time Completion (15 → 25/25 = 100%):**  
  `DATEDIF` *(all 6 unit codes `"Y"`, `"M"`, `"D"`, `"MD"`, `"YM"`, `"YD"`, noting Excel's documented `"MD"` quirks)*, `DATEVALUE` *(invariant date parsing — see §6)*, `DAYS`, `DAYS360` *(US/NASD & European methods)*, `EDATE`, `EOMONTH`, `ISOWEEKNUM`, `NETWORKDAYS`, `NETWORKDAYS.INTL` *(numeric weekend codes & 7-char `"0000011"` mask + holiday ranges)*, `TIMEVALUE`, `WEEKDAY` *(return types `1–3`, `11–17`)*, `WEEKNUM` *(all `return_type` systems including `21` ISO)*, `WORKDAY`, `WORKDAY.INTL`, `YEARFRAC` *(shared day-count basis engine `0–4`, reused directly by Phase 5B bond functions)*
- **Wave 2B — Text, Formatting & Regex (24):**  
  `ASC`, `BAHTTEXT` *(deterministic Thai Baht wording)*, `CHAR` *(Windows-1252 / Latin-1 1–255)*, `CLEAN` *(strips ASCII 0–31)*, `CODE`, `CONCATENATE`, `DBCS`, `DOLLAR` *(invariant `$` — see §6)*, `FIXED`, `NUMBERVALUE`, `PROPER`, `REGEXEXTRACT` *(scalar `return_mode=0` here; array modes `1`/`2` enabled in Phase 6)*, `REGEXREPLACE`, `REGEXTEST`, `REPT`, `T`, `TEXT` *(**Call:** backed by a standalone pure-Python Excel format-code parser/renderer `service/datahorizon/format_codes.py` that requires no schema/UI/XLSX style churn and is directly reused by Excel Fidelity Increment 4)*, `TEXTAFTER`, `TEXTBEFORE`, `UNICHAR`, `UNICODE`, `VALUE`, `VALUETOTEXT`, `ARRAYTOTEXT`
- **Wave 2C — Offline Web & Deterministic Add-in Functions (3):**  
  `ENCODEURL` *(RFC 3986 percent-encoding)*, `FILTERXML` *(safe XXE-free pure-Python XPath 1.0 evaluator over `xml.etree.ElementTree` — scalar first-node here, multi-node spill in Phase 6)*, `EUROCONVERT` *(fixed EU Council triangulation & rounding rates for all 20 Eurozone member currencies)*
- **Wave 2D — Database Functions (12 → 12/12 = 100%):**  
  Shared criteria-table matcher (AND across columns, OR across rows, computed criteria headers) powering:  
  `DAVERAGE`, `DCOUNT`, `DCOUNTA`, `DGET`, `DMAX`, `DMIN`, `DPRODUCT`, `DSTDEV`, `DSTDEVP`, `DSUM`, `DVAR`, `DVARP`

---

### Phase 3: Classic Lookup & Reference (15 new functions + 3 existing upgrades)

Completes every non-spill lookup and reference function and upgrades the 3 already-implemented lookup functions to full Excel parity.

- **Wave 3A — Reference Construction, Introspection & Dynamic References (8):**  
  `ADDRESS` *(A1 & R1C1 modes, abs_num `1–4`, sheet_text quoting)*, `AREAS` *(multi-area unions)*, `COLUMN`, `COLUMNS`, `FORMULATEXT`, `ROW`, `ROWS`, `HYPERLINK` *(returns friendly text immediately; interactive link attachment hooks into Increment 5)*
- **Wave 3B — Classic & Dynamic Lookups + Dynamic References (7 + 3 upgrades):**  
  `CHOOSE`, `HLOOKUP`, `INDIRECT` *(A1 & R1C1 parsing, volatile + dynamic precedents)*, `LOOKUP` *(vector & array forms)*, `OFFSET` *(reference-returning, volatile + dynamic precedents)*, `VLOOKUP` *(exact + sorted approximate + wildcard)*, `XMATCH` *(all `match_mode` & `search_mode` values)*  
  **Upgrades:** Full Excel parity for `XLOOKUP`, `MATCH`, and `INDEX` (approximate/wildcard/reverse/binary modes, multi-area `INDEX`, reference-returning `INDEX`).

---

### Phase 4: Statistical Functions, Special Distributions & Compatibility Aliases (136 new functions)

Completes **100% of Compatibility (41/41)** and **all 103 non-array Statistical functions** (the remaining 6 array-returning statistical functions — `FREQUENCY`, `GROWTH`, `LINEST`, `LOGEST`, `MODE.MULT`, `TREND` — land in Phase 6B).

- **Wave 4A — Pure-Python Special Math & Numerical Core (`formulas/special.py`):**
  - Lanczos/Spouge $\Gamma(x)$ and `math.lgamma` with reflection formula for negative non-integers.
  - Regularized incomplete gamma $P(a, x)$ (series) and $Q(a, x)$ (Lentz continued fraction) + Halley/Brent inverse.
  - Regularized incomplete beta $I_x(a, b)$ (Lentz continued fraction with symmetry transformation) + Newton/Halley/Brent inverse.
  - High-precision normal CDF/PDF (`math.erfc`), Acklam rational approximation + Halley refinement for $\Phi^{-1}(p)$.
  - Log-space binomial, Poisson, hypergeometric, and negative binomial PMFs/CDFs to prevent overflow for large $n$.
- **Wave 4B — Descriptive, Conditional & Order Statistics (40):**  
  `AVEDEV`, `AVERAGEA`, `AVERAGEIF`, `AVERAGEIFS`, `COUNTBLANK`, `DEVSQ`, `GEOMEAN`, `HARMEAN`, `KURT`, `LARGE`, `MAXA`, `MAXIFS`, `MEDIAN`, `MINA`, `MINIFS`, `MODE.SNGL`, `PERCENTILE.EXC`, `PERCENTILE.INC`, `PERCENTRANK.EXC`, `PERCENTRANK.INC`, `PERMUT`, `PERMUTATIONA`, `PROB`, `QUARTILE.EXC`, `QUARTILE.INC`, `RANK.AVG`, `RANK.EQ`, `SKEW`, `SKEW.P`, `SMALL`, `STANDARDIZE`, `STDEV.P`, `STDEV.S`, `STDEVA`, `STDEVPA`, `TRIMMEAN`, `VAR.P`, `VAR.S`, `VARA`, `VARPA`
- **Wave 4C — Correlation, Linear Regression & Exponential Smoothing (16):**  
  `CORREL`, `COVARIANCE.P`, `COVARIANCE.S`, `FISHER`, `FISHERINV`, `FORECAST`, `FORECAST.LINEAR`, `INTERCEPT`, `PEARSON`, `RSQ`, `SLOPE`, `STEYX`, `FORECAST.ETS`, `FORECAST.ETS.CONFINT`, `FORECAST.ETS.SEASONALITY`, `FORECAST.ETS.STAT` *(Holt-Winters AAA with autocorrelation seasonality detection and bounded Nelder-Mead optimization — see §6 caveat)*
- **Wave 4D — Modern Probability Distributions & Hypothesis Tests (42):**  
  `BETA.DIST`, `BETA.INV`, `BINOM.DIST`, `BINOM.DIST.RANGE`, `BINOM.INV`, `CHISQ.DIST`, `CHISQ.DIST.RT`, `CHISQ.INV`, `CHISQ.INV.RT`, `CHISQ.TEST`, `CONFIDENCE.NORM`, `CONFIDENCE.T`, `EXPON.DIST`, `F.DIST`, `F.DIST.RT`, `F.INV`, `F.INV.RT`, `F.TEST`, `GAMMA`, `GAMMA.DIST`, `GAMMA.INV`, `GAMMALN`, `GAMMALN.PRECISE`, `GAUSS`, `HYPGEOM.DIST`, `LOGNORM.DIST`, `LOGNORM.INV`, `NEGBINOM.DIST`, `NORM.DIST`, `NORM.INV`, `NORM.S.DIST`, `NORM.S.INV`, `PHI`, `POISSON.DIST`, `T.DIST`, `T.DIST.2T`, `T.DIST.RT`, `T.INV`, `T.INV.2T`, `T.TEST`, `WEIBULL.DIST`, `Z.TEST`
- **Wave 4E — Compatibility Category Legacy Functions (38 remaining → 41/41 = 100%):**  
  `BETADIST`, `BETAINV`, `BINOMDIST`, `CHIDIST`, `CHIINV`, `CHITEST`, `CONFIDENCE`, `COVAR`, `CRITBINOM`, `EXPONDIST`, `FDIST`, `FINV`, `FTEST`, `GAMMADIST`, `GAMMAINV`, `HYPGEOMDIST`, `LOGINV`, `LOGNORMDIST`, `MODE`, `NEGBINOMDIST`, `NORMDIST`, `NORMINV`, `NORMSDIST`, `NORMSINV`, `PERCENTILE`, `PERCENTRANK`, `POISSON`, `QUARTILE`, `RANK`, `STDEV`, `STDEVP`, `TDIST`, `TINV`, `TTEST`, `VAR`, `VARP`, `WEIBULL`, `ZTEST`  
  *(Each maps cleanly onto Wave 4B/4D engines while preserving exact legacy parameter order, defaults, and tail conventions — e.g., `TDIST` right/two-tailed signature, `BETADIST` optional `[A, B]` defaults, `LOGNORMDIST` always cumulative.)*

---

### Phase 5: Financial & Engineering Functions (109 new functions)

Completes **100% of Financial (55/55)** and **100% of Engineering (54/54)**.

- **Wave 5A — Financial: Time Value of Money, Cash Flows & Depreciation (27):**  
  `CUMIPMT`, `CUMPRINC`, `DB`, `DDB`, `DOLLARDE`, `DOLLARFR`, `EFFECT`, `FV`, `FVSCHEDULE`, `IPMT`, `IRR` *(bounded Newton-Raphson + secant/Brent fallback)*, `ISPMT`, `MIRR`, `NOMINAL`, `NPER`, `NPV`, `PDURATION`, `PMT`, `PPMT`, `PV`, `RATE`, `RRI`, `SLN`, `SYD`, `VDB`, `XIRR`, `XNPV`
- **Wave 5B — Financial: Fixed-Income Securities, Coupons & Treasury Bills (28 → 55/55 = 100%):**  
  Shared coupon-schedule & day-count basis module (`0–4`) built alongside `YEARFRAC`:  
  `ACCRINT`, `ACCRINTM`, `AMORDEGRC`, `AMORLINC`, `COUPDAYBS`, `COUPDAYS`, `COUPDAYSNC`, `COUPNCD`, `COUPNUM`, `COUPPCD`, `DISC`, `DURATION`, `INTRATE`, `MDURATION`, `ODDFPRICE`, `ODDFYIELD`, `ODDLPRICE`, `ODDLYIELD`, `PRICE`, `PRICEDISC`, `PRICEMAT`, `RECEIVED`, `TBILLEQ`, `TBILLPRICE`, `TBILLYIELD`, `YIELD`, `YIELDDISC`, `YIELDMAT`
- **Wave 5C — Engineering: Radix Conversions, Bitwise, Error Functions & Thresholds (23):**  
  `BIN2DEC`, `BIN2HEX`, `BIN2OCT`, `BITAND`, `BITLSHIFT`, `BITOR`, `BITRSHIFT`, `BITXOR` *(48-bit unsigned bounds per Excel spec)*, `DEC2BIN`, `DEC2HEX`, `DEC2OCT` *(10-bit two's-complement signed bounds)*, `DELTA`, `ERF`, `ERF.PRECISE`, `ERFC`, `ERFC.PRECISE`, `GESTEP`, `HEX2BIN`, `HEX2DEC`, `HEX2OCT`, `OCT2BIN`, `OCT2DEC`, `OCT2HEX`
- **Wave 5D — Engineering: Complex Numbers, Unit Conversion & Bessel Functions (31 → 54/54 = 100%):**  
  - **Complex (26):** Shared Excel complex parser/formatter (`"a+bi"` / `"a+bj"`) over stdlib `cmath`:  
    `COMPLEX`, `IMABS`, `IMAGINARY`, `IMARGUMENT`, `IMCONJUGATE`, `IMCOS`, `IMCOSH`, `IMCOT`, `IMCSC`, `IMCSCH`, `IMDIV`, `IMEXP`, `IMLN`, `IMLOG10`, `IMLOG2`, `IMPOWER`, `IMPRODUCT`, `IMREAL`, `IMSEC`, `IMSECH`, `IMSIN`, `IMSINH`, `IMSQRT`, `IMSUB`, `IMSUM`, `IMTAN`
  - **Unit Conversion (1):** `CONVERT` (complete Excel unit table across all 13 measurement groups + SI decimal prefixes `Y`–`y` & binary IEC prefixes `Yi`–`ki`).
  - **Bessel Functions (4):** `BESSELI`, `BESSELJ`, `BESSELK`, `BESSELY` (pure-Python power series, Miller downward recurrence, Hankel asymptotic expansions, and Wronskian checks for integer order $n \ge 0$).

---

### Phase 6: Dynamic Arrays, Spill Engine, Matrix Math & `LAMBDA`/`LET` (41 new functions)

Aligns directly with **Excel Fidelity Increment 8b** ([excel-fidelity-plan.md](excel-fidelity-plan.md) §11). Because dynamic arrays change the calculation model (one formula cell producing a spilled rectangle of values), **Wave 6A** starts with a short dedicated design note before implementation.

- **Wave 6A — Dynamic Array, Spill & Lexical Scope Engine:**
  - `ArrayValue` 2D container with shape bounds (governed by `FORMULA_CELL_LIMIT` and memory caps), element-wise broadcasting/lifting for unary/binary operators and scalar functions, and `#CALC!` for empty/nested arrays.
  - Spill engine: anchor-to-spill rectangle tracking in `dh_calc_*` (native format upgrade if persisted), `#SPILL!` obstruction detection, spill reference operator (`A1#`), implicit intersection operator (`@`), array constant literals (`{1,2;3,4}`), and legacy CSE (`t="array"`) compatibility.
  - Lexical environment frames for `LET` / `LAMBDA` (with recursion depth limits and eta-reduced function references like `SUM` / `AVERAGE` passed directly as arguments to `BYROW`/`GROUPBY`/`PIVOTBY`).
- **Wave 6B — Matrix Algebra & Array Statistics (11 → 100% Statistical & Math):**  
  `FREQUENCY`, `GROWTH`, `LINEST`, `LOGEST`, `MDETERM` *(LU decomposition with partial pivoting)*, `MINVERSE` *(Gauss-Jordan with partial pivoting)*, `MMULT`, `MODE.MULT`, `MUNIT`, `TRANSPOSE`, `TREND`
- **Wave 6C — Modern Dynamic Array Shaping, Filtering & Sorting (19):**  
  `CHOOSECOLS`, `CHOOSEROWS`, `DROP`, `EXPAND`, `FILTER`, `HSTACK`, `RANDARRAY` *(volatile)*, `SEQUENCE`, `SORT`, `SORTBY`, `TAKE`, `TEXTSPLIT`, `TOCOL`, `TOROW`, `TRIMRANGE`, `UNIQUE`, `VSTACK`, `WRAPCOLS`, `WRAPROWS`  
  *(Also activates multi-column/row array spill for `XLOOKUP`, `INDEX(rng, 0, c)`, `REGEXEXTRACT` modes 1/2, and multi-node `FILTERXML`.)*
- **Wave 6D — Functional Programming & Analytical Pivoting (11 → 100% Logical):**  
  `ISOMITTED`, `LAMBDA`, `LET`, `BYCOL`, `BYROW`, `MAKEARRAY`, `MAP`, `REDUCE`, `SCAN`, `GROUPBY`, `PIVOTBY`

---

## 5. Cannot Match Register (37 Functions — Documented for Post-Implementation Discussion)

Every function on Microsoft's page that cannot match Excel parity in DataHorizon is documented below with its exact technical/architectural reason for review after Phases 0–6 are implemented.

| # | Group / Category | Functions (37 total) | Reason Cannot Match Excel Parity |
| --- | --- | --- | --- |
| 1 | **Cubes (7)** | `CUBEKPIMEMBER`, `CUBEMEMBER`, `CUBEMEMBERPROPERTY`, `CUBERANKEDMEMBER`, `CUBESET`, `CUBESETCOUNT`, `CUBEVALUE` | Require a live SQL Server Analysis Services (SSAS) / Power Pivot OLAP Data Model connection executing MDX queries. OLAP/Power Pivot Data Models are explicit non-goals in [excel-fidelity-plan.md](excel-fidelity-plan.md) §2. |
| 2 | **Dot Functions (9)** | `.GetFieldNames()`, `.GetFields()`, `.GetFieldValues()`, `.HasField()`, `.RemoveFields()`, `.SetEntityText()`, `.SetFields()`, `.SetIcon()`, `.SetNumberFormat()` | Operate on Microsoft 365's proprietary **Rich Entity / Linked Data Type** cell value model (nested structured objects, icons, and value-level attached number formats inside a single cell), which is an explicit non-goal ([excel-fidelity-plan.md](excel-fidelity-plan.md) §2–§3) and incompatible with SQLite scalar cell storage without a new rich-object value model. |
| 3 | **Rich Entities & Value Formatting (3)** | `ENTITY`, `FIELDVALUE`, `FORMATNUMBER` | Core constructors/accessors for the same Microsoft 365 Rich Entity / Linked Data Type / value-level formatted number system as the Dot functions above. |
| 4 | **Cloud AI & Market Data APIs (3)** | `STOCKHISTORY`, `DETECTLANGUAGE`, `TRANSLATE` | Require live network calls to proprietary paid Microsoft 365 cloud services (Refinitiv/LSEG market data and Microsoft Translator). Violates DataHorizon's offline, deterministic, zero-cloud-dependency calculation engine. |
| 5 | **Live Outbound HTTP & In-Cell Remote Images (2)** | `WEBSERVICE`, `IMAGE` | Make outbound HTTPS requests during formula evaluation (`IMAGE` also renders a rich image value inside a cell). Violates DataHorizon's side-effect-free, deterministic, bounded-deadline snapshot calculation contract; external HTTP belongs in explicitly approved workbook Python macros/handlers. |
| 6 | **Windows DLL / XLL / COM Automation (3)** | `CALL`, `REGISTER.ID`, `RTD` | Load/invoke arbitrary native Windows DLL/XLL binaries (`CALL`/`REGISTER.ID`) or subscribe to Windows COM Automation push servers (`RTD`). Platform-specific to Windows/COM and incompatible with DataHorizon's cross-platform, inert-workbook security model. |
| 7 | **PivotTable Report Query (1)** | `GETPIVOTDATA` | Queries a native Excel PivotTable cache/layout object; PivotTables are an explicit non-goal ([excel-fidelity-plan.md](excel-fidelity-plan.md) §2). *(Formula-based `GROUPBY` and `PIVOTBY` are included in Phase 6D.)* |
| 8 | **Host OS / Excel Process Environment (1)** | `INFO` | Reports host OS internals (`"pcdos"`/`"mac"`, Excel build `"release"`, active window `"origin"`, `"directory"`, memory stats). Even Microsoft's own page notes *"not available in Excel for the web."* Incompatible with DataHorizon's headless/remote client-agnostic service engine. |
| 9 | **East-Asian Phonetic Guides (1)** | `PHONETIC` | Extracts Excel `<rPh>` furigana phonetic-guide runs attached to cells; DataHorizon cells store plain UTF-8 text without `<rPh>` metadata (deferred/unmodeled in [excel-fidelity-plan.md](excel-fidelity-plan.md) §3). |
| 10 | **Locale-Dependent DBCS Byte Functions (7)** | `FINDB`, `LEFTB`, `LENB`, `MIDB`, `REPLACEB`, `RIGHTB`, `SEARCHB` | In Excel, `*B` functions switch behavior based on the host OS/Office editing language: counting Shift-JIS/GBK/Big5/CP949 bytes on DBCS installs, or acting identically to code-point functions on SBCS/English installs. DataHorizon's calculation engine is intentionally **locale-independent UTF-8/Unicode** with no host-codepage sniffing, so exact Excel parity is ill-defined without introducing locale/codepage state. |

Even for these 37 functions, DataHorizon's Increment 1 degrade-never-block contract ensures imported XLSX formulas using them are never lost: they remain stored verbatim with `_xlfn.` prefixes preserved on export, structural edits maintain their cell references, and `mixed` import mode preserves their Excel cached values.

---

## 6. Partial / Caveated / Dependency-Gated Functions Register

The following functions **are included in Phases 1–6**, but carry explicit parity nuances or cross-increment dependencies kept visible for post-implementation review:

| Function(s) | Planned Phase | Exact Caveat / Dependency |
| --- | --- | --- |
| `CELL` | Phase 1D | Deterministic data/coordinate `info_type`s (`"address"`, `"col"`, `"row"`, `"contents"`, `"type"`) match Excel. UI/host-dependent types (`"width"`, `"filename"`, `"protect"`, `"prefix"`, `"format"`, `"color"`, `"parentheses"`) and omitted-reference ("last changed cell") depend on local desktop preferences, host paths, or non-goal sheet protection, and will return structured errors or documented invariants. |
| `SUBTOTAL`, `AGGREGATE` | Phase 1E | All math/stat function codes, error-ignoring options, and nested `SUBTOTAL`/`AGGREGATE` skipping work immediately. **Hidden-row and AutoFilter-row exclusion** depends on native hidden rows (**Excel Fidelity Increment 2**) and AutoFilter (**Increment 8a**) moving out of local desktop preferences into workbook state. |
| `TEXT` | Phase 2B | Uses the standalone pure-Python format-code parser/renderer (`service/datahorizon/format_codes.py`) proposed for Phase 2B (**Call**), shared with **Excel Fidelity Increment 4** (invariant English month/day names per [excel-fidelity-plan.md](excel-fidelity-plan.md) §2). |
| `DATEVALUE`, `TIMEVALUE`, `VALUE`, `DOLLAR` | Phase 2A / 2B | Excel parses/formats using the host OS locale. Per [excel-fidelity-plan.md](excel-fidelity-plan.md) §2, DataHorizon stays **locale-independent** (invariant English month names, `.` decimal, `,` grouping, `$` currency for `DOLLAR`, ISO + standard US date/time patterns). |
| `ASC`, `DBCS` | Phase 2B | Excel treats `ASC`/`DBCS` as no-ops on non-DBCS language installs and converts fullwidth/halfwidth ASCII + Katakana on DBCS installs. DataHorizon applies deterministic Unicode fullwidth/halfwidth conversion unconditionally (locale-independent). |
| `REGEXEXTRACT`, `REGEXREPLACE`, `REGEXTEST` | Phase 2B / 6C | Excel uses PCRE2; Python stdlib `re` matches nearly all patterns (including possessive quantifiers & atomic groups in Python 3.11+), but lacks PCRE2 Unicode property escapes (`\p{L}`) and a few niche PCRE2 verbs. Bounded execution protects against catastrophic backtracking (ReDoS). |
| `FILTERXML` | Phase 2C | Pure-Python safe (XXE/entity-disabled) XPath 1.0 evaluator over `xml.etree.ElementTree`. Covers full XPath 1.0 core axes/predicates/functions, though subtle MSXML-specific quirks may exist on malformed XML. |
| `HYPERLINK` | Phase 3A | Scalar display text (`friendly_name` or `link_location`) works immediately. Making a formula cell clickable in the Qt grid and exported as an active link depends on **Excel Fidelity Increment 5** (Hyperlinks) + formula-produced link metadata. |
| `FORECAST.ETS`, `FORECAST.ETS.CONFINT`, `FORECAST.ETS.SEASONALITY`, `FORECAST.ETS.STAT` | Phase 4C | Exact Holt-Winters AAA equations, missing-point interpolation, duplicate aggregation, and seasonality detection are implementable in pure Python, but Microsoft's internal parameter optimizer starting points/stopping criteria are undocumented, so small numerical differences vs Excel can appear on noisy/ambiguous series. |
| Date/time & Bond functions (`DATE`, `DAYS`, `YEARFRAC`, `COUP*`, `PRICE*`, `YIELD*`, `TODAY`, `NOW`, etc.) | Baseline / 2A / 5B | Follow DataHorizon's existing documented contracts: **real Gregorian calendar** (no fake `1900-02-29` / serial 60 — exact parity with Excel for all dates ≥ `1900-03-01`) and **UTC snapshot clock** for `TODAY`/`NOW` (no host timezone dependency). |

---

## 7. Execution Cadence & Verification Gates

Every sub-wave (e.g., Wave 1A, Wave 1B, …) is delivered as a clean, reviewable PR against `main` meeting these gates:

1. **Function implementation + catalog metadata:** Registered in `formulas/registry.py` and `functions.py` with executable examples covering normal, boundary, and error cases.
2. **Parser / admission / interchange sync:** `formula_admission.py`, `xlsx_future_functions.py`, `ods.py`, and `calculation_results.py` (volatile/dynamic flags) updated in the same PR.
3. **Calculation store version bump:** `CALCULATION_VERSION` incremented and `tests/test_calculation_freshness.py` SHA-256 pin updated; v9 store & crash-recovery tests green.
4. **Verification suite:**
   - Unit tests for every function (happy paths, edge values, coercion rules, all error conditions `#VALUE!`, `#NUM!`, `#DIV/0!`, `#N/A`, `#REF!`).
   - Full `tests/test_function_catalog.py` (exercises every catalog example end-to-end through `Workbook` + REST `/v1/functions`).
   - XLSX & ODS round-trip tests (including `_xlfn.` / `_xlws.` prefix handling).
   - Resource/budget tests (confirming large ranges, iterative solvers, and regexes stay inside deadlines and never leak memory or hang).
   - Full Python service suite + CTest desktop suite green.
5. **Documentation sync:** Update [compatibility-v0.md](compatibility-v0.md) and [implementation-status.md](implementation-status.md) at the completion of each major phase.

---

## 8. Decision Record

1. **Phase ordering (`Phase 0 → 1 → 2 → 3 → 4 → 5 → 6`):** Approved. **Owner** (December 5, 2026)
2. **`TEXT()` format-code engine (`service/datahorizon/format_codes.py`):** Approved: build the standalone pure-Python format-code parser and renderer during Phase 2B so `TEXT()` ships with full parity without throwaway work, while keeping native schema, XLSX/ODS style integration, and desktop Format Cells UI in Excel Fidelity Increment 4. **Owner** (December 5, 2026)
3. **Design document location:** Recorded at `docs/design/excel-function-parity-plan.md` with detailed swarm execution design at [docs/design/excel-function-parity-design.md](excel-function-parity-design.md), both linked from [docs/design/README.md](README.md). **Owner** (December 5, 2026)
