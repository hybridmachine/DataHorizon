# Excel Function Parity — Detailed Agent Swarm Design

Status: Draft 0.1 | December 5, 2026 | Ready for `/swarm` execution.

**Parent plan:** [Excel function parity plan](excel-function-parity-plan.md)  
**Related contracts:** [Excel fidelity programme](excel-fidelity-plan.md), [Compatibility tier 0](compatibility-v0.md), [Calculation stage 3 design](calculation-stage-3-design.md), [Modernized desktop UI swarm plan](modern-ui-implementation-plan.md)

**Goal:** Implement **442 new Excel worksheet functions** (plus full-parity upgrades to existing baseline functions, bringing total coverage from **53 → 495 / 532 = 93.0%** of Microsoft's [Excel functions (by category)](https://support.microsoft.com/en-us/excel/excel-functions-by-category) catalog) using a conflict-free, wave-based agent swarm. Preserve DataHorizon's Python-stdlib-only service runtime, native v9 calculation store coherence, bounded evaluation budgets, and XLSX/ODS interchange contracts, with zero regressions across existing Python and CTest suites.

---

## 1. Swarm Execution Topology & Zero-Conflict Architecture

Today `service/datahorizon/formula.py` is a single 1,637-line file with a monolithic `if name == ...` dispatcher, `service/datahorizon/functions.py` holds all 53 catalog entries in one file, `calculation_results.py` hardcodes volatile functions (`("TODAY", "NOW")`), `ods.py` hardcodes OpenFormula mappings, and `tests/test_calculation_freshness.py` pins `CALCULATION_VERSION` + a SHA-256 of `SUPPORTED_FUNCTIONS`.

If parallel swarm workers edited those shared files directly, every wave would hit merge conflicts. **Phase 0 eliminates every shared-file choke point** by introducing a **self-registering package architecture (`service/datahorizon/formulas/`)**:

- Each domain worker owns **one disjoint module** (`service/datahorizon/formulas/fn_<domain>.py`, plus any domain-local helper) and **one disjoint test file** (`tests/formulas/test_<domain>.py`).
- Every function registers its **implementation, catalog metadata, executable examples, volatility flag, dynamic-precedent flag, and ODS name mapping** via `@register_function(...)` inside its own domain module.
- `functions.py`, `formula.py`, `calculation_results.py`, `formula_admission.py`, `ods.py`, and `xlsx_future_functions.py` consume the registry dynamically—**no Phase 1–5 worker ever edits them**.
- Only the **Coordinator** at each phase merge gate adds the wave's new module names to `service/datahorizon/formulas/_manifest.py`, bumps `CALCULATION_VERSION` once per phase, re-pins `tests/test_calculation_freshness.py`, and runs the verification gate.

```text
Phase 0 — Engine Foundation Wave (1 worker, workspace:"share")
  ┌─────────────────────────────────────────────────────────────────────────┐
  │ p0-foundation                                                           │
  │ • Split formula.py → service/datahorizon/formulas/ (registry, parser,   │
  │   evaluator, refs, coercion, criteria, fn_baseline)                     │
  │ • Dotted names, omitted args, all 9 error literals, whole-row/col,      │
  │   union/intersection, 3D refs, ReferenceValue, sheet_order/current_cell │
  │ • Wire functions.py, calculation_results.py, formula_admission.py,      │
  │   xlsx_future_functions.py, ods.py, engine/jobs/worker + test harness   │
  └────────────────────────────────────┬────────────────────────────────────┘
                               Coordinator Merge & Gate
                                       │
                                       ▼
Phase 1 — Core Math, Trig, Logical/Info & Aggregates (4 parallel workers, 87 fns)
  ┌────────────────┐ ┌────────────────┐ ┌────────────────┐ ┌────────────────┐
  │ p1-math-core   │ │ p1-trig        │ │ p1-logical-info│ │ p1-math-agg    │
  │ fn_math_core   │ │ fn_trig        │ │ fn_logical_info│ │ fn_math_agg    │
  │ (38 fns)       │ │ (23 fns)       │ │ (19 fns)       │ │ (7 fns)        │
  └───────┬────────┘ └───────┬────────┘ └───────┬────────┘ └───────┬────────┘
          └──────────────────┴─────────┬────────┴──────────────────┘
                            Coordinator Merge & Gate
                                       │
                                       ▼
Phase 2 — Date/Time, Format Engine, Text/Web & Database (4 parallel workers, 54 fns)
  ┌────────────────┐ ┌────────────────┐ ┌────────────────┐ ┌────────────────┐
  │ p2-datetime    │ │ p2-format-codes│ │ p2-text-web    │ │ p2-database    │
  │ daycount +     │ │ format_codes + │ │ xpath1 +       │ │ fn_database    │
  │ fn_datetime    │ │ fn_text_format │ │ fn_text_ext +  │ │ (12 fns)       │
  │ (15 fns)       │ │ (3 fns + eng)  │ │ fn_web_addin   │ │                │
  │                │ │                │ │ (24 fns)       │ │                │
  └───────┬────────┘ └───────┬────────┘ └───────┬────────┘ └───────┬────────┘
          └──────────────────┴─────────┬────────┴──────────────────┘
                            Coordinator Merge & Gate
                                       │
                                       ▼
Phase 3 — Classic Lookup & Reference + Existing Upgrades (2 parallel workers, 15 fns)
  ┌────────────────────────────────┐   ┌────────────────────────────────────┐
  │ p3-ref-introspect              │   │ p3-lookup-classic                  │
  │ fn_ref_info (8 fns)            │   │ fn_lookup (7 new + 3 upgraded)     │
  └───────────────┬────────────────┘   └─────────────────┬──────────────────┘
                  └───────────────────┬──────────────────┘
                            Coordinator Merge & Gate
                                      │
                                      ▼
Phase 4 — Statistics, Distributions & Compatibility (Stage A → 4 parallel Stage B, 136 fns)
  ┌─────────────────────────────────────────────────────────────────────────┐
  │ Stage 4A: p4-special-core (1 worker, workspace:"share")                 │
  │ • formulas/special.py (Gamma, inc. beta/gamma + inverses, normal, PMFs) │
  │ • formulas/stats_helpers.py (shared moments, quantiles, paired filters) │
  └────────────────────────────────────┬────────────────────────────────────┘
                               Coordinator Merge
                                       │
  ┌────────────────┐ ┌────────────────┐ ┌────────────────┐ ┌────────────────┐
  │ p4-stats-desc  │ │ p4-stats-reg   │ │ p4-stats-dist  │ │ p4-compat      │
  │ fn_stats_desc  │ │ fn_stats_reg   │ │ fn_stats_dist  │ │ fn_compat      │
  │ (40 fns)       │ │ (16 fns)       │ │ (42 fns)       │ │ (38 fns)       │
  └───────┬────────┘ └───────┬────────┘ └───────┬────────┘ └───────┬────────┘
          └──────────────────┴─────────┬────────┴──────────────────┘
                            Coordinator Merge & Gate
                                       │
                                       ▼
Phase 5 — Financial & Engineering (4 parallel workers, 109 fns)
  ┌────────────────┐ ┌────────────────┐ ┌────────────────┐ ┌────────────────┐
  │ p5-fin-tvm     │ │ p5-fin-bonds   │ │ p5-eng-base    │ │ p5-eng-complex │
  │ fn_fin_tvm     │ │ fn_fin_bonds   │ │ fn_eng_base    │ │ fn_eng_complex │
  │ (27 fns)       │ │ (28 fns)       │ │ (23 fns)       │ │ +convert+bessel│
  │                │ │ (uses daycount)│ │                │ │ (31 fns)       │
  └───────┬────────┘ └───────┬────────┘ └───────┬────────┘ └───────┬────────┘
          └──────────────────┴─────────┬────────┴──────────────────┘
                            Coordinator Merge & Gate
                                       │
                                       ▼
Phase 6 — Dynamic Arrays, Spill Engine, Matrix & LAMBDA/LET (Stage A → 3 Stage B, 41 fns)
  ┌─────────────────────────────────────────────────────────────────────────┐
  │ Stage 6A: p6-array-runtime (1 worker, workspace:"share")                │
  │ • formulas/arrays.py, spill.py, lambda_env.py; evaluator/store/engine   │
  │ • Broadcasting, #SPILL!, #CALC!, @, A1#, {1,2;3,4}, LET/LAMBDA closures │
  └────────────────────────────────────┬────────────────────────────────────┘
                               Coordinator Merge
                                       │
  ┌──────────────────────┐ ┌────────────────────────┐ ┌─────────────────────┐
  │ p6-matrix-stats      │ │ p6-dynamic-arrays      │ │ p6-lambda-pivot     │
  │ fn_matrix_stats (11) │ │ fn_dynamic_arrays (19) │ │ fn_lambda_pivot (11)│
  └──────────┬───────────┘ └───────────┬────────────┘ └──────────┬──────────┘
             └─────────────────────────┼─────────────────────────┘
                            Coordinator Merge & Gate
                                       │
                                       ▼
Phase 7 — Final Verification & Parity Audit (2 parallel workers, workspace:"inherit")
  ┌─────────────────────────────────┐   ┌───────────────────────────────────┐
  │ final-test-verifier             │   │ parity-auditor                    │
  │ • Full service + CTest + bench  │   │ • 532-fn accounting & SPDX check  │
  │ • Verification evidence report  │   │ • Docs sync & Cannot Match audit  │
  └─────────────────────────────────┘   └───────────────────────────────────┘
```

---

## 2. Global Invariants (Mandatory for Every Swarm Worker)

1. **Standard library + SQLite only in `service/`.** Never import third-party runtime packages (`numpy`, `scipy`, `lxml`, `openpyxl`, `mpmath`, etc.) in `service/datahorizon/`. All numerical, matrix, statistical, format-code, and XPath algorithms use Python stdlib only (`math`, `cmath`, `decimal`, `fractions`, `random`, `re`, `statistics`, `urllib.parse`, `xml.etree.ElementTree`).
2. **License header.** Every new Python file begins with `# SPDX-License-Identifier: GPL-3.0-only`.
3. **Bounded execution & safety.**
   - Call `calc.check()` inside every loop that can iterate more than 64 times (range scans, matrix loops, iterative solvers, regex scans, series expansions, XPath traversals).
   - Charge text/work appropriately (`calc.text_work(text)`, `calc.charge(...)`) and bound every text output with `bounded_text()` / `bounded_text_size()` (`MAX_TEXT_CHARACTERS = 32_767`, `MAX_TEXT_BYTES = 65_536`).
   - Bound every iterative root-finder (`RATE`, `IRR`, `XIRR`, `YIELD`, inverse CDFs) to at most 200 iterations; return `#NUM!` if it fails to converge.
   - Never allow catastrophic regex backtracking or XML entity expansion (XXE/billion laughs).
4. **Error discipline.**
   - Translate Python `ZeroDivisionError` → `#DIV/0!`, `OverflowError`/`ValueError` (math domain) → `#NUM!`, type/coercion mismatch → `#VALUE!`, bad reference → `#REF!`, missing lookup → `#N/A`, disjoint intersection → `#NULL!`.
   - `#CYCLE!` and `#LIMIT!` are **never** caught or masked by any function (including `IFERROR`, `IFNA`, `ISERROR`, `ISERR`, `ERROR.TYPE`, `AGGREGATE`, `COUNTIF*`, `SUMIF*`).
   - Check `math.isfinite(result)` on every numeric return (`#NUM!` if NaN/Inf) and normalize `-0.0` to `0.0`.
5. **DataHorizon temporal & locale contract.**
   - Keep real Gregorian calendar (serial 60 / `1900-02-29` is `#NUM!`; dates ≥ `1900-03-01` match Excel identically) and UTC snapshot clock for `TODAY()` / `NOW()`.
   - Keep invariant English/UTF-8 parsing & formatting (no host OS locale sniffing).
6. **Catalog completeness.** Every `@register_function` call must provide `signature`, `summary`, `rules`, `category`, and at least one deterministic executable `example` dict (using `inputs` if cells are needed) that passes `tests/test_function_catalog.py`. Volatile functions (`RAND`, `RANDBETWEEN`, `RANDARRAY`) use range-assertion examples like `=AND(RAND()>=0, RAND()<1)` → `True`.
7. **Strict file ownership.** Never edit `_manifest.py`, `calculation_freshness.py`, `tests/test_calculation_freshness.py`, `formula.py`, `functions.py`, or another worker's module during a parallel wave. Workers test their own module standalone via `formulas.registry.load_module("fn_<domain>")` inside their test file (or test helper), and the Coordinator registers the module in `_manifest.py` at the wave merge gate.
8. **Backward compatibility.** The existing 178-case characterization corpus (`tests/calculation_corpus.py`), all existing service tests, and all CTest desktop suites must remain green after every phase merge.

---

## 3. Phase 0: Detailed Python Contracts & Architecture

Phase 0 is executed by a single foundation worker (`p0-foundation`, `workspace:"share"`) and merged by the Coordinator before Phase 1 starts.

### 3.1 Package Layout (`service/datahorizon/formulas/`)

| Module | Responsibility |
| --- | --- |
| `service/datahorizon/formula.py` | Thin backward-compatible re-export facade preserving all 22 symbols imported across `service/` and `tests/` (`ADDRESS`, `CELL_ERRORS`, `Calculator`, `ERROR_LITERAL`, `FormulaError`, `MAX_COLS`, `MAX_ROWS`, `Parser`, `SUPPORTED_FUNCTIONS`, `Unmaintainable`, `UNMAINTAINED_MESSAGE`, `_fold`, `address`, `adjust_interval`, `column_name`, `coordinates`, `delete_sheet_references`, `has_sheet_reference`, `move_references`, `rename_sheet_references`, `split_ref`, `transform_structure`, `translate`). |
| `service/datahorizon/formulas/__init__.py` | Loads all modules in `_manifest.py` on import and exports core symbols. |
| `service/datahorizon/formulas/_manifest.py` | Declarative ordered tuple `MODULES = ("fn_baseline", ...)` — **edited only by the Coordinator at phase merge gates**. |
| `service/datahorizon/formulas/errors.py` | `FormulaError`, `Unmaintainable`, `UNMAINTAINED_MESSAGE`, `CELL_ERRORS` (`#REF!`, `#DIV/0!`, `#VALUE!`, `#NAME?`, `#NUM!`, `#N/A`, `#NULL!`, `#SPILL!`, `#CALC!`), `ERROR_CODES` map (`ERROR.TYPE` numbers 1–8). |
| `service/datahorizon/formulas/refs.py` | Coordinate math, `RefArea`, `MultiAreaRef`, `Ref3D`, sheet folding, and all reference transformation routines (`translate`, `transform_structure`, `move_references`, `rename_sheet_references`, `delete_sheet_references`). |
| `service/datahorizon/formulas/parser.py` | Extended `TOKEN` & `Parser` supporting dotted function names, all 9 error literals, omitted arguments, whole-row/column refs, 3D refs, parenthesized multi-area unions, space range intersection, `@` implicit intersection, `#` spill ref, array constants `{...}`, bare names, and `call_expr`. |
| `service/datahorizon/formulas/registry.py` | `FunctionSpec`, `@register_function`, `load_module()`, dynamic views `REGISTRY`, `CATALOG`, `SUPPORTED_FUNCTIONS`, `VOLATILE_FUNCTIONS`, `DYNAMIC_PRECEDENT_FUNCTIONS`, `ODS_TO_NATIVE`, `NATIVE_TO_ODS`. |
| `service/datahorizon/formulas/coercion.py` | Shared scalar/range coercion helpers (`numeric`, `to_number`, `to_int_trunc`, `to_bool`, `to_date_serial`, `to_time_serial`, `from_date_serial`, `scalar_text`, `bounded_text`, `bounded_text_size`, `iter_numbers`, `iter_numbers_a`, `extract_paired_numbers`). |
| `service/datahorizon/formulas/criteria.py` | `Criterion` class (wildcards, operators, numeric-text, temporal) + `match_db_criteria` shared by `COUNTIF*`/`SUMIF*`/`AVERAGEIF*`/`MAXIFS`/`MINIFS` and Phase 2D `D*` functions. |
| `service/datahorizon/formulas/evaluator.py` | `Calculator`, `RangeValue`, `ReferenceValue`, `Pending`, `Unread`, `FORMULA_CELL_LIMIT`, `SCAN_ROWS`, `IN_PLACE_DEPTH`, `current_cell` tracking, optional `sheet_order` callback, and registry-based call dispatch. |
| `service/datahorizon/formulas/fn_baseline.py` | The existing 53 functions extracted verbatim from `formula.py` + `functions.py`, registered via `@register_function` with zero behavior change. |

### 3.2 Exact Registry Contract (`formulas/registry.py`)

```python
# SPDX-License-Identifier: GPL-3.0-only
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class FunctionSpec:
    name: str                                         # Canonical uppercase Excel name (e.g. "STDEV.S")
    handler: Callable[["Calculator", list, str], Any] # (calc, ast_args, sheet) -> value
    min_args: int
    max_args: int | None                              # None = unbounded (up to Excel 255 cap)
    signature: str
    summary: str
    rules: str
    category: str
    examples: tuple[dict, ...]
    volatile: bool = False                            # True for TODAY, NOW, RAND, RANDBETWEEN, RANDARRAY, OFFSET, INDIRECT, CELL
    dynamic_precedents: bool = False                  # True for OFFSET, INDIRECT, dynamic INDEX
    takes_refs: bool = False                          # True if handler inspects raw AST ref/range/union/missing nodes
    array_lifting: bool = True                        # Phase 6 element-wise scalar lifting
    ods_name: str | None = None                       # Optional OpenFormula / COM.MICROSOFT.* export name
    xlfn: str | None = None                           # Optional "_xlfn." or "_xlfn._xlws."


def register_function(
    name: str,
    *,
    min_args: int,
    max_args: int | None,
    signature: str,
    summary: str,
    rules: str,
    category: str,
    example: tuple[str, Any] | dict | list[dict],
    volatile: bool = False,
    dynamic_precedents: bool = False,
    takes_refs: bool = False,
    array_lifting: bool = True,
    ods_name: str | None = None,
    xlfn: str | None = None,
    override: bool = False,
):
    """Decorator registering an Excel function implementation and catalog metadata."""
```

> **Note on `override=True`:** Used cleanly in Phase 3 (`p3-lookup-classic`) and Phase 1/6 when upgrading a baseline function (`XLOOKUP`, `MATCH`, `INDEX`, `ROUND`, `ROUNDUP`, `ROUNDDOWN`, `SUMIF`) without editing `fn_baseline.py` during a parallel wave. At the Coordinator merge gate, superseded baseline implementations are removed or replaced cleanly.

### 3.3 Extended AST Grammar (`formulas/parser.py`)

| Node Tuple | Syntax Example | Phase Evaluated |
| --- | --- | --- |
| `("literal", val)` | `42`, `"hi"`, `TRUE` | Baseline |
| `("error", code)` | `#DIV/0!`, `#N/A`, `#VALUE!`, `#NAME?`, `#NUM!`, `#REF!`, `#NULL!`, `#SPILL!`, `#CALC!` | Phase 0 |
| `("missing",)` | `=PV(0.05, 10, , 1000)` (arg 3 is `("missing",)`) | Phase 0 |
| `("ref", text)` | `A1`, `Sheet1!$B$2`, `A:C`, `2:10`, `Sheet1:Sheet3!A1` | Phase 0 |
| `("range", ":", left, right)` | `A1:B10`, `A1:INDEX(A1:A10, 5)` | Phase 0 (static) / Phase 3 (dynamic) |
| `("union", ",", [e1, e2, ...])` | `(A1:B2, C3:D4)` inside `INDEX`, `AREAS`, `SUM` | Phase 0 |
| `("intersect", " ", left, right)` | `A1:C3 B2:D4` (space between two ref expressions) | Phase 0 |
| `("unary", op, expr)` | `-A1`, `+A1`, `50%`, `@A1:A5`, `A1#` | Baseline (`+ - %`), Phase 6 (`@ #`) |
| `("binary", op, left, right)` | `+ - * / ^ & = <> < > <= >=` | Baseline |
| `("array", [[e1, e2], [e3, e4]])` | `{1,2;3,4}` | Parsed Phase 0, evaluated Phase 6 |
| `("call", upper_name, [arg, ...])` | `STDEV.S(A1:A10)`, `T.DIST.2T(2, 10)` | Phase 0 |
| `("name", ident)` | `x` inside `LET(x, 1, x+1)`, or `SUM` in `GROUPBY(..., SUM)` | Parsed Phase 0, evaluated Phase 6 (`#NAME?` outside scope) |
| `("call_expr", callee, [arg, ...])` | `LAMBDA(x, x*2)(5)` | Parsed Phase 0, evaluated Phase 6 |

**Tokenizer rules to lock in Phase 0:**
- Dotted names: `(?P<name>[A-Za-z_][A-Za-z_0-9.]*)` — matched only when NOT a cell reference (`REF` still precedes `name`, with negative lookahead `(?![A-Za-z_0-9.]|\s*\()` so `LOG10(` and `T.TEST(` always lex as `name`, never `ref`!).
- Whole-column (`\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}`) and whole-row (`\$?[1-9][0-9]*:\$?[1-9][0-9]*`) ranges: handled cleanly in parser (`range` over column/row endpoints) so `SUM(A:A)` and `SUM(1:5)` resolve to `(sheet, 1, c1, MAX_ROWS, c2)` / `(sheet, r1, 1, r2, MAX_COLS)` and stream sparse stored cells via `Calculator.scanned()`!
- Range intersection (space): whitespace between two primary/ref expressions (`ref`, `range`, `)`, `call`) emits an implicit space operator ONLY when the token immediately preceding and following whitespace can produce a reference; otherwise whitespace is ignored as before.
- Parenthesized unions: `(expr1, expr2, ...)` produces `("union", ",", [expr1, expr2, ...])` when commas appear inside grouping parens (distinct from function call argument lists).

### 3.4 `Calculator` Context Hooks (`formulas/evaluator.py`)

Add two lightweight, backward-compatible hooks to `Calculator.__init__`:

```python
class Calculator:
    def __init__(
        self,
        read,
        resolve_sheet,
        seconds=0.25,
        *,
        clock=None,
        scan=None,
        decode=None,
        sheet_order=None,   # Optional Callable[[], list[tuple[str, str]]] -> [(sheet_id, sheet_name), ...]
        rng=None,           # Optional random.Random for deterministic unit testing of RAND/RANDBETWEEN/RANDARRAY
    ):
```

- `self.current_cell: tuple[str, int, int] | None`: maintained as a save/restore stack inside `_evaluate_cell(key)` so `ROW()`, `COLUMN()`, `SHEET()`, and `CELL()` know the evaluating cell's `(sheet_id, row, col)` without changing `evaluate(node, sheet)`.
- `ReferenceValue(areas: tuple[tuple[str, int, int, int, int], ...])`: lightweight value returned by reference-returning calls (`INDEX`, `OFFSET`, `INDIRECT`, `CHOOSE`) when used as an argument to a ref-taking function or `:` range operator, and automatically dereferenced to a scalar (or `RangeValue`) when consumed by a value expression!
- Wire `sheet_order` in `engine.py`, `StoreCalculator`, `calculation_jobs.py`, and `calculation_worker.py` (using existing `sheets` table `ORDER BY position, id`).
- Update `calculation_results.py`:
  - `CollectingCalculator._input` walks all new AST nodes (`missing`, `union`, `intersect`, `array`, `name`, `call_expr`) and checks `is_volatile(node[1]) or has_dynamic_precedents(node[1])`.
  - Formulas calling `SHEET()` or `SHEETS()` are storable because `sheets_digest` already invalidates stored results on any sheet add/delete/rename/reorder (verify `sheets_digest` includes sheet `position` if reorder affects `SHEET()`, or mark `SHEET`/`SHEETS` volatile if `sheets_digest` omits `position`—**check and include `position` in `sheets_digest` or mark `SHEET` non-storable; marking `SHEET` volatile/non-storable avoids changing on-disk digest format**—**Call**: mark `SHEET` and `SHEETS` as `volatile=True` in Phase 1D so zero v9 digest format changes are needed!).

### 3.5 Shared Coercion & Test Harness Contracts

- **`formulas/coercion.py`:**
  - `to_number(value, *, allow_text=True)`: `None→0.0`, `bool→float(int(v))`, `Temporal→to_serial(v)`, `int/float→finite check`, numeric `str→float` when `allow_text=True` (matches Excel's scalar function argument coercion like `=ABS("-5")` and `=SIN("0")`, while arithmetic operators keep DataHorizon's existing strict `numeric()` contract until changed!).
  - `to_int_trunc(value, *, minimum=None, maximum=None)`: converts via `to_number`, checks finite, truncates toward zero via `math.trunc`, validates bounds (`#NUM!` if out of range).
  - `to_date_serial(value)`: accepts `Temporal` (`date`/`datetime`) or nonnegative finite numeric serial (rejecting serial 60 as `#NUM!`), returns integer day serial (`int(math.floor(s))`) and `datetime.date`.
  - `iter_numbers(calc, args, sheet, *, include_a=False)`: unified streaming iterator over scalar args, ranges, unions, and 3D ranges respecting `calc.check()` and `CELL_ERRORS` propagation (`include_a=True` for `AVERAGEA`/`MAXA`/`MINA`/`STDEVA`/`STDEVPA`/`VARA`/`VARPA`).
  - `extract_paired_numbers(calc, y_node, x_node, sheet)`: streams aligned pairs, keeping only positions where **both** `y` and `x` are numeric (propagating errors!).
- **`tests/formulas/helpers.py`:**
  - `eval_formula(source, cells=None, *, sheets=None, extra_modules=(), clock=None, rng_seed=None)`
  - `assert_excel_close(test_case, actual, expected, *, tier=1)` (`tier=0` exact, `tier=1` `rel_tol=1e-12, abs_tol=1e-15`, `tier=2` `rel_tol=1e-9, abs_tol=1e-12`)
  - `assert_formula_error(test_case, source, expected_code, cells=None)`
  - `verify_module_catalog(test_case, module_name)` — runs every catalog example registered by a worker's module through `Workbook` so workers verify their own catalog entries before handoff!

---

## 4. Master File Ownership Matrix (Zero Overlap Per Wave)

| Phase | Worker | Workspace | Owned / Modified Files | New Fns |
| --- | --- | --- | --- | ---: |
| **0** | `p0-foundation` | `share` | `service/datahorizon/formula.py`, `service/datahorizon/functions.py`, `service/datahorizon/formulas/{__init__,_manifest,errors,refs,parser,registry,coercion,criteria,evaluator,fn_baseline}.py`, `service/datahorizon/calculation_results.py`, `service/datahorizon/formula_admission.py`, `service/datahorizon/xlsx_future_functions.py`, `service/datahorizon/ods.py`, `service/datahorizon/engine.py`, `service/datahorizon/calculation_jobs.py`, `service/datahorizon/calculation_worker.py`, `tests/formulas/{__init__,helpers,test_phase0_foundation}.py` | 0 *(53 migrated)* |
| **1** | `p1-math-core` | `share` | `service/datahorizon/formulas/fn_math_core.py`, `tests/formulas/test_math_core.py` | 38 |
| **1** | `p1-trig` | `share` | `service/datahorizon/formulas/fn_trig.py`, `tests/formulas/test_trig.py` | 23 |
| **1** | `p1-logical-info` | `share` | `service/datahorizon/formulas/fn_logical_info.py`, `tests/formulas/test_logical_info.py` | 19 |
| **1** | `p1-math-agg` | `share` | `service/datahorizon/formulas/fn_math_agg.py`, `tests/formulas/test_math_agg.py` | 7 |
| **2** | `p2-datetime` | `share` | `service/datahorizon/formulas/daycount.py`, `service/datahorizon/formulas/fn_datetime.py`, `tests/formulas/test_datetime.py` | 15 |
| **2** | `p2-format-codes` | `share` | `service/datahorizon/format_codes.py`, `service/datahorizon/formulas/fn_text_format.py`, `tests/formulas/test_format_codes.py`, `tests/formulas/test_text_format.py` | 3 |
| **2** | `p2-text-web` | `share` | `service/datahorizon/formulas/xpath1.py`, `service/datahorizon/formulas/fn_text_ext.py`, `service/datahorizon/formulas/fn_web_addin.py`, `tests/formulas/test_text_ext.py`, `tests/formulas/test_web_addin.py` | 24 |
| **2** | `p2-database` | `share` | `service/datahorizon/formulas/fn_database.py`, `tests/formulas/test_database.py` | 12 |
| **3** | `p3-ref-introspect` | `share` | `service/datahorizon/formulas/fn_ref_info.py`, `tests/formulas/test_ref_info.py` | 8 |
| **3** | `p3-lookup-classic` | `share` | `service/datahorizon/formulas/fn_lookup.py`, `tests/formulas/test_lookup.py` | 7 *(+3 upgraded)* |
| **4A** | `p4-special-core` | `share` | `service/datahorizon/formulas/special.py`, `service/datahorizon/formulas/stats_helpers.py`, `tests/formulas/test_special.py` | 0 *(shared math)* |
| **4B** | `p4-stats-desc` | `share` | `service/datahorizon/formulas/fn_stats_desc.py`, `tests/formulas/test_stats_desc.py` | 40 |
| **4B** | `p4-stats-reg` | `share` | `service/datahorizon/formulas/fn_stats_reg.py`, `tests/formulas/test_stats_reg.py` | 16 |
| **4B** | `p4-stats-dist` | `share` | `service/datahorizon/formulas/fn_stats_dist.py`, `tests/formulas/test_stats_dist.py` | 42 |
| **4B** | `p4-compat` | `share` | `service/datahorizon/formulas/fn_compat.py`, `tests/formulas/test_compat.py` | 38 |
| **5** | `p5-fin-tvm` | `share` | `service/datahorizon/formulas/fn_fin_tvm.py`, `tests/formulas/test_fin_tvm.py` | 27 |
| **5** | `p5-fin-bonds` | `share` | `service/datahorizon/formulas/fn_fin_bonds.py`, `tests/formulas/test_fin_bonds.py` | 28 |
| **5** | `p5-eng-base` | `share` | `service/datahorizon/formulas/fn_eng_base.py`, `tests/formulas/test_eng_base.py` | 23 |
| **5** | `p5-eng-complex` | `share` | `service/datahorizon/formulas/fn_eng_complex.py`, `service/datahorizon/formulas/fn_eng_convert.py`, `service/datahorizon/formulas/fn_eng_bessel.py`, `tests/formulas/test_eng_complex_bessel.py` | 31 |
| **6A** | `p6-array-runtime` | `share` | `service/datahorizon/formulas/{arrays,spill,lambda_env}.py`, `service/datahorizon/formulas/evaluator.py`, `service/datahorizon/calculation_store.py`, `service/datahorizon/engine.py`, `service/datahorizon/formula_admission.py`, `tests/formulas/test_array_runtime.py` | 0 *(spill runtime)* |
| **6B** | `p6-matrix-stats` | `share` | `service/datahorizon/formulas/fn_matrix_stats.py`, `tests/formulas/test_matrix_stats.py` | 11 |
| **6B** | `p6-dynamic-arrays` | `share` | `service/datahorizon/formulas/fn_dynamic_arrays.py`, `tests/formulas/test_dynamic_arrays.py` | 19 |
| **6B** | `p6-lambda-pivot` | `share` | `service/datahorizon/formulas/fn_lambda_pivot.py`, `tests/formulas/test_lambda_pivot.py` | 11 |
| **Gate** | Coordinator (after each Phase) | `inherit` | `service/datahorizon/formulas/_manifest.py`, `service/datahorizon/calculation_freshness.py`, `tests/test_calculation_freshness.py`, `docs/design/compatibility-v0.md`, `docs/design/implementation-status.md` | — |
| **7** | `final-test-verifier` | `inherit` | Read/run only; writes `docs/design/evidence/excel-function-parity-verification.txt` | — |
| **7** | `parity-auditor` | `inherit` | Read/run only; writes `docs/design/evidence/excel-function-parity-audit.txt` | — |
| **Total** | | | **Zero overlapping files in any parallel wave** | **442** |

---

## 5. Worker Specifications & Ready-to-Use Swarm Briefs

### Phase 0: Foundation (`p0-foundation`, `workspace:"share"`)

**Key deliverables & edge cases:**
- Extract `formula.py` into `service/datahorizon/formulas/` with zero behavior change for all 53 baseline functions.
- Add parser support for dotted names (`STDEV.S`, `T.DIST.2T`, `FORECAST.ETS.CONFINT`), all 9 Excel error literals, omitted arguments (`("missing",)`), whole-column (`A:C`) and whole-row (`1:10`) refs, 3D sheet ranges (`Sheet1:Sheet3!A1:B5`), parenthesized unions `(A1:B2, C3:D4)`, space range intersections (`A1:C3 B2:D4` → `#NULL!` if disjoint), array literals `{1,2;3,4}`, `@`, `#`, `name`, and `call_expr`.
- Update `xlsx_future_functions.py` (`GROUPBY`, `PIVOTBY`, `TRIMRANGE`, `ISO.CEILING`, `PERCENTOF`, `DBCS`), `ods.py` (registry-driven `ODS_TO_NATIVE` / `NATIVE_TO_ODS`), `calculation_results.py` (registry-driven volatility/dynamic precedents + new AST nodes), `formula_admission.py`, and `engine.py`/`calculation_jobs.py`/`calculation_worker.py` (`sheet_order` wiring).
- Keep `CALCULATION_VERSION` unchanged if zero existing results change, or bump if parser behavior changes on previously rejected formulas (verify with `tests/test_calculation_freshness.py`).

**Ready-to-Use Brief (`p0-foundation`):**
> Implement Phase 0 of `docs/design/excel-function-parity-design.md` (§3). Refactor `service/datahorizon/formula.py` into the self-registering `service/datahorizon/formulas/` package while keeping `formula.py` and `functions.py` 100% backward-compatible for all existing imports. Extend `formulas/parser.py` for dotted function names, all 9 Excel error literals, omitted arguments, whole-row/column refs, 3D refs, parenthesized multi-area unions, space range intersections, array constants, `@`, `#`, bare names, and `call_expr`. Wire `sheet_order` and `current_cell` on `Calculator`, migrate `calculation_results.py`, `formula_admission.py`, `ods.py`, and `xlsx_future_functions.py` to consume `formulas.registry`, and create `tests/formulas/helpers.py` and `tests/formulas/test_phase0_foundation.py`. Done when every existing service test, `test_function_catalog.py`, `test_calculation_freshness.py`, and `test_phase0_foundation.py` pass with zero regressions.

---

### Phase 1: Core Scalar Math, Trig, Logical/Info & Aggregates (4 parallel workers)

#### Worker 1A: `p1-math-core` (38 functions)
- **Owns:** `service/datahorizon/formulas/fn_math_core.py`, `tests/formulas/test_math_core.py`
- **Functions (38):** `CEILING`, `CEILING.MATH`, `CEILING.PRECISE`, `COMBIN`, `COMBINA`, `EVEN`, `EXP`, `FACT`, `FACTDOUBLE`, `FLOOR`, `FLOOR.MATH`, `FLOOR.PRECISE`, `GCD`, `INT`, `ISO.CEILING`, `LCM`, `LN`, `LOG`, `LOG10`, `MOD`, `MROUND`, `MULTINOMIAL`, `ODD`, `PI`, `POWER`, `PRODUCT`, `QUOTIENT`, `RAND` *(volatile)*, `RANDBETWEEN` *(volatile)*, `SIGN`, `SQRT`, `SQRTPI`, `TRUNC`, `ARABIC`, `BASE`, `DECIMAL`, `ROMAN`, `SERIESSUM` *(plus upgraded `ROUND`, `ROUNDUP`, `ROUNDDOWN` with `override=True`)*
- **Critical Excel edge cases:**
  - `CEILING`/`FLOOR`: if `number > 0` and `significance < 0`, return `#NUM!`; if `number < 0` and `significance < 0`, round away from zero (`CEILING`) / toward zero (`FLOOR`). Contrast with `CEILING.MATH`/`FLOOR.MATH` (`mode` argument controls negative direction) and `CEILING.PRECISE`/`FLOOR.PRECISE`/`ISO.CEILING` (always ignore sign of significance, round toward $+\infty$ / $-\infty$).
  - `INT(-2.3) == -3` (floor) vs `TRUNC(-2.3) == -2` (toward zero); `QUOTIENT(-7, 2) == -3` (toward zero); `MOD(n, d)` has sign of `d` (`MOD(-3, 2) == 1`, `MOD(3, -2) == -1`), `#DIV/0!` on `d == 0`.
  - `MROUND(num, mult)`: `#NUM!` if signs differ; round half away from zero (`Decimal`).
  - `FACT(n)` truncates `n`, `0..170` (`>170` overflows → `#NUM!`); `FACTDOUBLE(-1) == 1`, `FACTDOUBLE(0) == 1`; `COMBIN(n, k)` & `COMBINA(n, k)` (`COMBINA(0, 0) == 1`); `GCD`/`LCM` reject negatives or values ≥ $2^{53}$ with `#NUM!`.
  - `ROMAN(num[, form])`: `0..3999` (`0` → `""`), all 5 conciseness forms `0..4` (`TRUE`→`0`, `FALSE`→`4`); `ARABIC`: case-insensitive, handles leading `-`, ignores spaces, `""`→`0`.
  - `BASE(num, radix[, min_len])` & `DECIMAL(text, radix)`: radix `2..36`, `num` in `0..2^53-1`, `min_len` `0..255`.
  - `RAND()` & `RANDBETWEEN(low, high)`: `volatile=True`, use `calc.rng` (defaults to `random.Random()`).
- **Brief (`p1-math-core`):**
  > Own `service/datahorizon/formulas/fn_math_core.py` and `tests/formulas/test_math_core.py`. Implement all 38 functions listed under Worker 1A in `docs/design/excel-function-parity-design.md` (plus upgraded `ROUND`/`ROUNDUP`/`ROUNDDOWN` with `override=True` supporting truncated fractional digits and full finite range). Follow every Excel sign/rounding/domain rule in §5 and Global Invariants in §2. Register every function via `@register_function` with runnable catalog examples. Do not edit `_manifest.py` or other shared files. Verify with `python3 -m unittest tests/formulas/test_math_core.py` including `verify_module_catalog`.

#### Worker 1B: `p1-trig` (23 functions)
- **Owns:** `service/datahorizon/formulas/fn_trig.py`, `tests/formulas/test_trig.py`
- **Functions (23):** `ACOS`, `ACOSH`, `ACOT`, `ACOTH`, `ASIN`, `ASINH`, `ATAN`, `ATAN2`, `ATANH`, `COS`, `COSH`, `COT`, `COTH`, `CSC`, `CSCH`, `DEGREES`, `RADIANS`, `SEC`, `SECH`, `SIN`, `SINH`, `TAN`, `TANH`
- **Critical Excel edge cases:**
  - `ATAN2(x_num, y_num)` — **note Excel's argument order is `(x, y)`**, opposite of Python's `math.atan2(y, x)`! `ATAN2(0, 0)` → `#DIV/0!`.
  - `ACOT(x)` returns principal value in $(0, \pi)$: `math.pi / 2 - math.atan(x)` (NOT `math.atan(1/x)`, which gives negative values for `x < 0`!).
  - `ACOTH(x)` requires $|x| > 1$ (`#NUM!` otherwise): `0.5 * math.log((x + 1) / (x - 1))`.
  - `COT(0)`, `COTH(0)`, `CSC(0)`, `CSCH(0)` → `#DIV/0!`; large `|x| >= 2^27` in Excel trig functions (`SIN`/`COS`/`TAN`/`COT`/`CSC`/`SEC`) — use exact stdlib `math` (and check `#NUM!` on non-finite results like `SINH(1000)`).
- **Brief (`p1-trig`):**
  > Own `service/datahorizon/formulas/fn_trig.py` and `tests/formulas/test_trig.py`. Implement all 23 trig/hyperbolic functions listed under Worker 1B in `docs/design/excel-function-parity-design.md`. Watch Excel's `ATAN2(x, y)` argument order and `ACOT(x)` $(0, \pi)$ range. Register via `@register_function` with executable examples and test domain errors, boundary points (`0`, `±1`, `±π/2`), and identities at Tier 1 precision (`1e-12`).

#### Worker 1C: `p1-logical-info` (19 functions)
- **Owns:** `service/datahorizon/formulas/fn_logical_info.py`, `tests/formulas/test_logical_info.py`
- **Functions (19):** `FALSE`, `TRUE`, `IFS`, `SWITCH`, `XOR`, `ERROR.TYPE`, `ISERR`, `ISEVEN`, `ISFORMULA`, `ISNONTEXT`, `ISODD`, `ISREF`, `N`, `NA`, `SHEET` *(volatile)*, `SHEETS` *(volatile)*, `TYPE`, `CELL` *(volatile, partial — see Plan §6)*, `SUMSQ`
- **Critical Excel edge cases:**
  - `IFS(c1, v1, ...)`: lazy evaluation—stop at first truthy condition; `#N/A` if none match; `#VALUE!` if odd number of args or non-boolean/non-numeric condition.
  - `SWITCH(expr, val1, res1, ..., [default])`: lazy evaluation of result branches; case-insensitive text comparison matching Excel `=`; `#N/A` if no match and no default.
  - `XOR`: parity of TRUE inputs across scalars/ranges (same reference-text/blank skipping as `AND`/`OR`; `#VALUE!` if zero logical inputs).
  - `ERROR.TYPE`: `#NULL!→1`, `#DIV/0!→2`, `#VALUE!→3`, `#REF!→4`, `#NAME?→5`, `#NUM!→6`, `#N/A→7`, `#SPILL!→#N/A` (Excel returns `#N/A` for non-error or unmapped error; never catch `#CYCLE!`/`#LIMIT!`).
  - `ISERR`: TRUE for any `CELL_ERRORS` **except** `#N/A`.
  - `ISEVEN`/`ISODD`: truncate toward zero; **reject Booleans** (`#VALUE!`, unlike arithmetic!).
  - `ISFORMULA(ref)`: `takes_refs=True`; checks `calc.read(...)["kind"] == "formula"`; `#VALUE!` if argument is not a reference.
  - `ISREF(val)`: `takes_refs=True`; TRUE for `ref`, `range`, `union`, `intersect`, or expression returning `ReferenceValue` (even if its value is an error, unless `#REF!` itself!).
  - `N(val)`: number→number, Temporal→serial, `TRUE→1`, `FALSE→0`, text/blank→`0`, error→propagates.
  - `TYPE(val)`: number/Temporal/blank→`1`, text→`2`, bool→`4`, error→`16`, array→`64` (never raises on `CELL_ERRORS`!).
  - `SHEET([value])` & `SHEETS([ref])`: use `calc.sheet_order()`; 1-based index; `SHEET("Name")` case-insensitive lookup (`#N/A` if unknown); `SHEETS()` returns total workbook sheets, `SHEETS(Sheet1:Sheet3!A1)` returns span count. Mark `volatile=True`.
  - `CELL(info_type[, ref])`: support deterministic `"address"`, `"col"`, `"row"`, `"contents"`, `"type"` (`"b"` blank, `"l"` text, `"v"` value); return `#VALUE!` with clear message for UI/OS-only types (`"width"`, `"filename"`, `"protect"`, `"prefix"`, `"format"`, `"color"`, `"parentheses"`) and omitted ref when `current_cell` is unavailable.
- **Brief (`p1-logical-info`):**
  > Own `service/datahorizon/formulas/fn_logical_info.py` and `tests/formulas/test_logical_info.py`. Implement all 19 functions listed under Worker 1C in `docs/design/excel-function-parity-design.md`. Enforce lazy branch evaluation in `IFS`/`SWITCH`, exact `ERROR.TYPE` and `TYPE` numeric codes, `ISFORMULA`/`ISREF` reference checks, and `SHEET`/`SHEETS`/`CELL` contracts (marked `volatile=True`). Verify with `unittest` and `verify_module_catalog`.

#### Worker 1D: `p1-math-agg` (7 functions)
- **Owns:** `service/datahorizon/formulas/fn_math_agg.py`, `tests/formulas/test_math_agg.py`
- **Functions (7):** `SUMPRODUCT`, `SUMX2MY2`, `SUMX2PY2`, `SUMXMY2`, `PERCENTOF`, `SUBTOTAL`, `AGGREGATE` *(plus upgraded `SUMIF` top-left resizing helper with `override=True`)*
- **Critical Excel edge cases:**
  - `SUMPRODUCT(array1, [array2], ...)`: all arrays must have identical `(rows, cols)` shape (`#VALUE!` otherwise); non-numeric entries in ranges (text, blank, bool) are treated as `0` (errors propagate!); streams via `calc.aligned()` so large ranges stay fast and bounded.
  - `SUMX2MY2`, `SUMX2PY2`, `SUMXMY2`: aligned paired numeric positions only (skip positions where either side is text/bool/blank; propagate errors; `#N/A` if shapes differ!).
  - `PERCENTOF(data_subset, data_all)`: `SUM(data_subset) / SUM(data_all)` (`#DIV/0!` if `SUM(data_all) == 0`).
  - `SUBTOTAL(function_num, ref1, ...)`: codes `1–11` and `101–111` (`1=AVERAGE, 2=COUNT, 3=COUNTA, 4=MAX, 5=MIN, 6=PRODUCT, 7=STDEV, 8=STDEVP, 9=SUM, 10=VAR, 11=VARP`). Inspect referenced formula cells' raw AST to skip cells whose top-level call is `SUBTOTAL` (avoiding double-counting!). Document hidden-row hook for Increment 2/8a.
  - `AGGREGATE(function_num, options, ref1, [ref2 / k])`: all 19 codes (`1–11` same as SUBTOTAL + `12=MEDIAN, 13=MODE.SNGL, 14=LARGE, 15=SMALL, 16=PERCENTILE.INC, 17=QUARTILE.INC, 18=PERCENTILE.EXC, 19=QUARTILE.EXC`) and options `0–7` (bit flags: ignore nested `SUBTOTAL`/`AGGREGATE`, ignore hidden rows hook, ignore error values).
- **Brief (`p1-math-agg`):**
  > Own `service/datahorizon/formulas/fn_math_agg.py` and `tests/formulas/test_math_agg.py`. Implement all 7 functions listed under Worker 1D in `docs/design/excel-function-parity-design.md` (plus upgraded `SUMIF` with Excel top-left resizing via `override=True`). Implement nested `SUBTOTAL`/`AGGREGATE` skipping via raw formula inspection and all 19 `AGGREGATE` codes + error-skipping options `0–7`. Stream ranges via `calc.aligned()` / `calc.stored()`.

---

### Phase 2: Date & Time, Format Engine, Text/Web & Database (4 parallel workers)

#### Worker 2A: `p2-datetime` (15 functions + shared `daycount.py`)
- **Owns:** `service/datahorizon/formulas/daycount.py`, `service/datahorizon/formulas/fn_datetime.py`, `tests/formulas/test_datetime.py`
- **Functions (15):** `DATEDIF`, `DATEVALUE`, `DAYS`, `DAYS360`, `EDATE`, `EOMONTH`, `ISOWEEKNUM`, `NETWORKDAYS`, `NETWORKDAYS.INTL`, `TIMEVALUE`, `WEEKDAY`, `WEEKNUM`, `WORKDAY`, `WORKDAY.INTL`, `YEARFRAC`
- **Shared module contract (`formulas/daycount.py` — reused directly by Phase 5B bonds!):**
  - `days360(d1: date, d2: date, method: bool = False) -> int` (US/NASD vs European 30/360)
  - `yearfrac(d1: date, d2: date, basis: int = 0) -> float` (exact Excel bases `0` US 30/360, `1` Actual/Actual, `2` Actual/360, `3` Actual/365, `4` European 30/360)
  - `add_months(d: date, months: int, *, eom: bool = False) -> date` (clamping to month end; `eom=True` preserves end-of-month for coupon schedules!)
  - `is_leap_year(y: int) -> bool`, `actual_days_in_year(d1: date, d2: date) -> float` (Excel's exact Basis-1 denominator rule!)
- **Brief (`p2-datetime`):**
  > Own `service/datahorizon/formulas/daycount.py`, `service/datahorizon/formulas/fn_datetime.py`, and `tests/formulas/test_datetime.py`. Build `daycount.py` cleanly so Phase 5B bond functions can import `yearfrac`, `days360`, and `add_months` directly. Implement all 15 remaining Date & Time functions (`DATEDIF` all 6 units, `WEEKNUM` all `return_type` systems, `ISOWEEKNUM`, `NETWORKDAYS(.INTL)` and `WORKDAY(.INTL)` with numeric & 7-char weekend masks + holiday ranges, invariant `DATEVALUE`/`TIMEVALUE`, `DAYS`, `DAYS360`, `EDATE`, `EOMONTH`, `WEEKDAY`, `YEARFRAC`). Follow DataHorizon's Gregorian calendar contract (serial 60 → `#NUM!`).

#### Worker 2B: `p2-format-codes` (3 functions + reusable Excel Format-Code Engine)
- **Owns:** `service/datahorizon/format_codes.py`, `service/datahorizon/formulas/fn_text_format.py`, `tests/formulas/test_format_codes.py`, `tests/formulas/test_text_format.py`
- **Functions (3):** `TEXT`, `DOLLAR`, `FIXED`
- **Public contract (`service/datahorizon/format_codes.py` — designed for direct reuse by Excel Fidelity Increment 4!):**
  ```python
  @dataclass(frozen=True)
  class FormatResult:
      text: str
      color: str | None = None          # e.g. "Red", "Color3" when a [Color] token matched
      kind: str = "general"             # "general" | "number" | "date" | "time" | "datetime" | "elapsed" | "text"

  def parse_format_code(code: str) -> ParsedFormat: ...
  def classify_format_code(code: str) -> str: ...
  def format_value(value: Any, code: str) -> FormatResult: ...
  ```
- **Critical Excel format-code features:**
  - Up to 4 `;`-separated sections (`positive;negative;zero;text`), respecting quoted `"..."` and backslash `\` escapes.
  - Conditional brackets (`[>100]`, `[<=0]`, `[=5]`), color tokens (`[Black]`, `[Red]`, `[Green]`, `[Blue]`, `[Yellow]`, `[Magenta]`, `[Cyan]`, `[White]`, `[Color1]`..`[Color56]`), locale/currency brackets (`[$€-407]` → honor currency symbol, ignore locale id).
  - Numeric formatting: `0`, `#`, `?`, `,` grouping & trailing `,` thousands scaling, `%`, `E+`/`E-`/`e+`/`e-`, fractions (`# ?/?`, `# ??/??`, `# ?/8`), literal escapes, `_x` space padding, `*x` repeat (literal in `TEXT()`), `General`, `@`.
  - Date/time tokens: `yy`, `yyyy`, `m`, `mm`, `mmm`, `mmmm`, `mmmmm`, `d`, `dd`, `ddd`, `dddd`, `h`, `hh`, `s`, `ss`, `.0`/`.00`/`.000`, `AM/PM`, `A/P`, elapsed `[h]`, `[m]`, `[s]`, and Excel's `m`/`mm` minute-vs-month disambiguation (minute when immediately following `h`/`hh` or preceding `s`/`ss`).
- **Brief (`p2-format-codes`):**
  > Own `service/datahorizon/format_codes.py`, `service/datahorizon/formulas/fn_text_format.py`, and their test files. Build the standalone pure-Python Excel number/date format-code parser and renderer (`parse_format_code`, `classify_format_code`, `format_value`) designed for reuse by Excel Fidelity Increment 4, then implement `TEXT`, `DOLLAR` (invariant `$`), and `FIXED` in `fn_text_format.py`. Keep results bounded to `MAX_TEXT_CHARACTERS`/`MAX_TEXT_BYTES` and test a comprehensive golden table of numeric, percentage, scientific, fraction, conditional, multi-section, date, time, and elapsed formats.

#### Worker 2C: `p2-text-web` (24 functions + pure-Python XPath 1.0)
- **Owns:** `service/datahorizon/formulas/xpath1.py`, `service/datahorizon/formulas/fn_text_ext.py`, `service/datahorizon/formulas/fn_web_addin.py`, `tests/formulas/test_text_ext.py`, `tests/formulas/test_web_addin.py`
- **Functions (24):**
  - Text (21): `ASC`, `BAHTTEXT`, `CHAR`, `CLEAN`, `CODE`, `CONCATENATE`, `DBCS`, `NUMBERVALUE`, `PROPER`, `REGEXEXTRACT` *(scalar mode 0 now; array modes 1/2 upgraded in Phase 6C)*, `REGEXREPLACE`, `REGEXTEST`, `REPT`, `T`, `TEXTAFTER`, `TEXTBEFORE`, `UNICHAR`, `UNICODE`, `VALUE`, `VALUETOTEXT`, `ARRAYTOTEXT`
  - Web & Add-in (3): `ENCODEURL`, `FILTERXML`, `EUROCONVERT`
- **Critical edge cases:**
  - `CHAR`/`CODE`: Windows-1252 (`cp1252` with Latin-1 fallback for undefined C1 bytes 129, 141, 143, 144, 157), valid `1..255`; `UNICHAR`/`UNICODE`: Unicode code points `1..0x10FFFF` (reject surrogates `0xD800..0xDFFF`).
  - `TEXTBEFORE`/`TEXTAFTER`: all 6 parameters (`text, delimiter, [instance_num], [match_mode], [match_end], [if_not_found]`), negative `instance_num` (from end), case-insensitive `match_mode=1`, `match_end=1`.
  - `PROPER`: capitalizes first letter after any non-letter character (Excel rule, NOT Python `str.title()`!).
  - `BAHTTEXT`: exact Thai Baht wording (`ศูนย์`, `เอ็ด`, `ยี่สิบ`, `ล้าน`, `บาทถ้วน`, `สตางค์`), range up to $999{,}999{,}999{,}999.99$.
  - `REGEX*`: cap pattern length (e.g. 1,024 chars), guard against nested-quantifier ReDoS patterns or enforce bounded step/time checks, map invalid regex syntax to `#VALUE!`.
  - `FILTERXML` (`xpath1.py`): reject any `<!DOCTYPE` or `<!ENTITY` (XXE safety!), cap XML size to 64 KiB, implement pure-Python XPath 1.0 over `xml.etree.ElementTree` (with parent map: `/`, `//`, `.`, `..`, `@attr`, `*`, predicates `[n]`, `[expr]`, axes `child`/`descendant`/`parent`/`ancestor`/`following-sibling`/`preceding-sibling`/`self`, boolean/comparison/arithmetic operators, core XPath 1.0 functions `text()`, `name()`, `position()`, `last()`, `count()`, `sum()`, `string()`, `number()`, `boolean()`, `not()`, `contains()`, `starts-with()`, `string-length()`, `substring()`, `normalize-space()`, `concat()`).
  - `EUROCONVERT`: all 20 Eurozone fixed conversion rates + `full_precision` & `triangulation_precision` (minimum 3) per EU Regulation 1103/97.
- **Brief (`p2-text-web`):**
  > Own `service/datahorizon/formulas/xpath1.py`, `fn_text_ext.py`, `fn_web_addin.py`, and their tests. Implement all 21 Text functions plus `ENCODEURL`, `FILTERXML` (with safe XXE-free pure-Python XPath 1.0 in `xpath1.py`), and `EUROCONVERT` (all 20 fixed Eurozone rates & triangulation rules). Respect all text bounds (`32,767` chars / `64 KiB`), `PROPER` non-letter word-break rules, `TEXTBEFORE`/`TEXTAFTER` 6-arg semantics, and `BAHTTEXT` exact Thai currency rules.

#### Worker 2D: `p2-database` (12 functions)
- **Owns:** `service/datahorizon/formulas/fn_database.py`, `tests/formulas/test_database.py`
- **Functions (12):** `DAVERAGE`, `DCOUNT`, `DCOUNTA`, `DGET`, `DMAX`, `DMIN`, `DPRODUCT`, `DSTDEV`, `DSTDEVP`, `DSUM`, `DVAR`, `DVARP`
- **Critical Excel edge cases:**
  - `database`: rectangle whose row 1 is headers; `field`: 1-based column index OR case-insensitive header string (or omitted for `DCOUNT`/`DCOUNTA`!).
  - `criteria`: rectangle whose row 1 is criterion headers, rows 2..N are OR-ed rows of AND-ed conditions!
  - **Computed criteria:** When a criteria header does NOT match any database column header (or is blank), Excel treats the criterion cell as a boolean formula condition (for pure cell references/values in `criteria`, evaluate matching semantics cleanly). Text criteria match as case-insensitive prefix (`"App"` matches `"Apple"`) unless prefixed with `"="` (`"=App"` exact), plus operators `<`, `>`, `<=`, `>=`, `<>` and wildcards `*`, `?`, `~`.
  - `DGET`: returns `#VALUE!` if 0 records match, `#NUM!` if >1 record matches!
- **Brief (`p2-database`):**
  > Own `service/datahorizon/formulas/fn_database.py` and `tests/formulas/test_database.py`. Implement all 12 Excel Database functions (`DAVERAGE`, `DCOUNT`, `DCOUNTA`, `DGET`, `DMAX`, `DMIN`, `DPRODUCT`, `DSTDEV`, `DSTDEVP`, `DSUM`, `DVAR`, `DVARP`) using a shared criteria-table matcher (AND across columns, OR across rows, prefix text matching vs `"="` exact, field by header name or 1-based index, `DGET` 0→`#VALUE!` / >1→`#NUM!`).

---

### Phase 3: Classic Lookup & Reference + Existing Upgrades (2 parallel workers)

#### Worker 3A: `p3-ref-introspect` (8 functions)
- **Owns:** `service/datahorizon/formulas/fn_ref_info.py`, `tests/formulas/test_ref_info.py`
- **Functions (8):** `ADDRESS`, `AREAS`, `COLUMN`, `COLUMNS`, `FORMULATEXT`, `ROW`, `ROWS`, `HYPERLINK`
- **Critical Excel edge cases:**
  - `ADDRESS(row_num, col_num, [abs_num=1], [a1=TRUE], [sheet_text])`: `abs_num` `1=$A$1`, `2=A$1`, `3=$A1`, `4=A1`; R1C1 mode (`a1=FALSE`): `R1C1`, `R1C[1]`, `R[1]C1`, `R[1]C[1]`; quote `sheet_text` if needed (spaces/special chars/escaping `'` as `''`).
  - `ROW([ref])` & `COLUMN([ref])`: omitted ref returns `calc.current_cell` row/col; multi-cell ref returns top-left row/col in scalar mode (array-enabled in Phase 6).
  - `AREAS(ref)`: counts areas in `union` / `ReferenceValue` (`AREAS((A1:B2, C3, D4:E5)) == 3`).
  - `FORMULATEXT(ref)`: returns `"=..."` string for formula cells, `#N/A` for non-formula cells (never evaluates the target formula's value!).
  - `HYPERLINK(link_location, [friendly_name])`: returns `friendly_name` (or `link_location` if omitted); propagates errors.
- **Brief (`p3-ref-introspect`):**
  > Own `service/datahorizon/formulas/fn_ref_info.py` and `tests/formulas/test_ref_info.py`. Implement `ADDRESS`, `AREAS`, `COLUMN`, `COLUMNS`, `FORMULATEXT`, `ROW`, `ROWS`, and `HYPERLINK` with full Excel A1/R1C1 quoting, multi-area `AREAS`, and `current_cell` omitted-ref support.

#### Worker 3B: `p3-lookup-classic` (7 new + 3 upgraded functions)
- **Owns:** `service/datahorizon/formulas/fn_lookup.py`, `tests/formulas/test_lookup.py`
- **Functions:**
  - New (7): `CHOOSE`, `HLOOKUP`, `INDIRECT` *(volatile + dynamic precedents)*, `LOOKUP`, `OFFSET` *(volatile + dynamic precedents)*, `VLOOKUP`, `XMATCH`
  - Upgraded (`override=True`, 3): `XLOOKUP`, `MATCH`, `INDEX`
- **Critical Excel edge cases:**
  - `VLOOKUP` & `HLOOKUP`: `range_lookup` defaults to `TRUE` (approximate sorted binary/linear search, type-sensitive: never cross-match numbers with text!); `FALSE` exact match supports `*`, `?`, `~` wildcards on text! `col_index_num < 1` → `#VALUE!`, `> width` → `#REF!`.
  - `LOOKUP`: both vector form `LOOKUP(val, lookup_vec[, result_vec])` and array form `LOOKUP(val, array)` (searches first row if `width > height`, else first column; returns from last row/col).
  - `OFFSET(ref, rows, cols, [height], [width])`: returns `ReferenceValue` (usable inside `SUM(OFFSET(...))` or `A1:OFFSET(...)`!), `#REF!` if shifted off-grid, `#VALUE!` if height/width ≤ 0. Marked `volatile=True, dynamic_precedents=True`.
  - `INDIRECT(ref_text, [a1=TRUE])`: parses A1 or R1C1 (relative to `calc.current_cell`!) cell/range references including quoted sheet names, returns `ReferenceValue`. Marked `volatile=True, dynamic_precedents=True`.
  - `CHOOSE(index, val1, ...)`: lazy evaluation of selected branch ONLY; can return `ReferenceValue` when chosen branch is a ref/range (so `SUM(CHOOSE(2, A1:A5, B1:B5))` works!).
  - `XMATCH` & upgraded `XLOOKUP`: full `match_mode` (`0` exact, `-1` exact-or-next-smaller, `1` exact-or-next-larger, `2` wildcard) and `search_mode` (`1` first-to-last, `-1` last-to-first, `2` ascending binary, `-2` descending binary), plus omitted optional args.
  - Upgraded `MATCH`: default `match_type=1`, approximate `1` (ascending) & `-1` (descending), wildcard support in `0`.
  - Upgraded `INDEX`: reference-returning `ReferenceValue`, multi-area `INDEX((A1:B2, C1:D2), r, c, area_num)`, and `0` row/col slice returning `ReferenceValue` for whole row/column (usable in `SUM(INDEX(A1:C5, 0, 2))` immediately and spilling in Phase 6!).
- **Brief (`p3-lookup-classic`):**
  > Own `service/datahorizon/formulas/fn_lookup.py` and `tests/formulas/test_lookup.py`. Implement `CHOOSE`, `HLOOKUP`, `INDIRECT`, `LOOKUP`, `OFFSET`, `VLOOKUP`, `XMATCH`, and full-parity upgrades (`override=True`) to `XLOOKUP`, `MATCH`, and `INDEX`. Ensure `OFFSET`, `INDIRECT`, `INDEX`, and `CHOOSE` return `ReferenceValue` when appropriate (so `SUM(OFFSET(...))`, `A1:INDEX(...)`, and `SUM(CHOOSE(...))` work) and mark `OFFSET`/`INDIRECT` as `volatile=True, dynamic_precedents=True`.

---

### Phase 4: Statistical Functions, Special Distributions & Compatibility (Stage 4A → 4 parallel Stage 4B workers)

#### Stage 4A: `p4-special-core` (Shared Numerical Core — merged before Stage 4B!)
- **Owns:** `service/datahorizon/formulas/special.py`, `service/datahorizon/formulas/stats_helpers.py`, `tests/formulas/test_special.py`
- **Public Contract (`formulas/special.py`):**
  - `gamma(x)`, `lgamma(x)` (Lanczos $g=7$, 9 coefficients + Euler reflection for $x < 0.5$; `#NUM!` at non-positive integers)
  - `reg_gamma_p(a, x)`, `reg_gamma_q(a, x)`, `reg_gamma_p_inv(a, p)` (series for $x < a + 1$, Lentz CF for $x \ge a + 1$; Wilson-Hilferty initial guess + Halley/Brent refinement to `1e-13`)
  - `reg_beta_i(x, a, b)`, `reg_beta_i_inv(p, a, b)` (symmetry flip $x > (a+1)/(a+b+2)$ + Lentz CF; Halley/Brent inverse to `1e-13`)
  - `norm_pdf(z)`, `norm_cdf(z)`, `norm_inv(p)` (Acklam rational approximation + 2 Halley steps to machine precision `~1e-15`)
  - `t_cdf(t, df)`, `t_pdf(t, df)`, `t_inv(p, df)`, `chisq_cdf(x, df)`, `chisq_pdf(x, df)`, `chisq_inv(p, df)`, `f_cdf(x, d1, d2)`, `f_pdf(x, d1, d2)`, `f_inv(p, d1, d2)`
  - Log-space discrete PMFs/CDFs: `binom_pmf`, `binom_cdf`, `poisson_pmf`, `poisson_cdf`, `hypergeom_pmf`, `hypergeom_cdf`, `negbinom_pmf`, `negbinom_cdf`
- **Public Contract (`formulas/stats_helpers.py`):**
  - `mean_var_stdev(values, sample: bool)`, `percentile(sorted_vals, k, inclusive: bool)`, `percentrank(sorted_vals, x, significance, inclusive: bool)`, `rank(x, values, ascending: bool, avg_ties: bool)`, `covariance(xs, ys, sample: bool)`, `ttest_pvalue(xs, ys, tails, kind)`, `ftest_pvalue(xs, ys)`, `chisq_test_pvalue(actual, expected)`
- **Brief (`p4-special-core`):**
  > Own `service/datahorizon/formulas/special.py`, `formulas/stats_helpers.py`, and `tests/formulas/test_special.py`. Implement the pure-Python stdlib numerical special functions and shared statistical helpers specified in §5 Stage 4A of `docs/design/excel-function-parity-design.md`. Verify every CDF/PDF/inverse identity (`cdf(inv(p)) == p` within `1e-11`, extreme tails `p = 1e-12` and `1 - 1e-12`, large `df` and large `n` without overflow) and ensure all loops respect an optional `check` callback.

#### Stage 4B (4 parallel workers — all depend ONLY on `special.py` + `stats_helpers.py`):

- **Worker 4B-1: `p4-stats-desc` (40 fns)** — `fn_stats_desc.py`, `test_stats_desc.py`:  
  `AVEDEV`, `AVERAGEA`, `AVERAGEIF`, `AVERAGEIFS`, `COUNTBLANK`, `DEVSQ`, `GEOMEAN`, `HARMEAN`, `KURT`, `LARGE`, `MAXA`, `MAXIFS`, `MEDIAN`, `MINA`, `MINIFS`, `MODE.SNGL`, `PERCENTILE.EXC`, `PERCENTILE.INC`, `PERCENTRANK.EXC`, `PERCENTRANK.INC`, `PERMUT`, `PERMUTATIONA`, `PROB`, `QUARTILE.EXC`, `QUARTILE.INC`, `RANK.AVG`, `RANK.EQ`, `SKEW`, `SKEW.P`, `SMALL`, `STANDARDIZE`, `STDEV.P`, `STDEV.S`, `STDEVA`, `STDEVPA`, `TRIMMEAN`, `VAR.P`, `VAR.S`, `VARA`, `VARPA`
- **Worker 4B-2: `p4-stats-reg` (16 fns)** — `fn_stats_reg.py`, `test_stats_reg.py`:  
  `CORREL`, `COVARIANCE.P`, `COVARIANCE.S`, `FISHER`, `FISHERINV`, `FORECAST`, `FORECAST.LINEAR`, `INTERCEPT`, `PEARSON`, `RSQ`, `SLOPE`, `STEYX`, `FORECAST.ETS`, `FORECAST.ETS.CONFINT`, `FORECAST.ETS.SEASONALITY`, `FORECAST.ETS.STAT`
- **Worker 4B-3: `p4-stats-dist` (42 fns)** — `fn_stats_dist.py`, `test_stats_dist.py`:  
  `BETA.DIST`, `BETA.INV`, `BINOM.DIST`, `BINOM.DIST.RANGE`, `BINOM.INV`, `CHISQ.DIST`, `CHISQ.DIST.RT`, `CHISQ.INV`, `CHISQ.INV.RT`, `CHISQ.TEST`, `CONFIDENCE.NORM`, `CONFIDENCE.T`, `EXPON.DIST`, `F.DIST`, `F.DIST.RT`, `F.INV`, `F.INV.RT`, `F.TEST`, `GAMMA`, `GAMMA.DIST`, `GAMMA.INV`, `GAMMALN`, `GAMMALN.PRECISE`, `GAUSS`, `HYPGEOM.DIST`, `LOGNORM.DIST`, `LOGNORM.INV`, `NEGBINOM.DIST`, `NORM.DIST`, `NORM.INV`, `NORM.S.DIST`, `NORM.S.INV`, `PHI`, `POISSON.DIST`, `T.DIST`, `T.DIST.2T`, `T.DIST.RT`, `T.INV`, `T.INV.2T`, `T.TEST`, `WEIBULL.DIST`, `Z.TEST`
- **Worker 4B-4: `p4-compat` (38 fns)** — `fn_compat.py`, `test_compat.py`:  
  `BETADIST`, `BETAINV`, `BINOMDIST`, `CHIDIST`, `CHIINV`, `CHITEST`, `CONFIDENCE`, `COVAR`, `CRITBINOM`, `EXPONDIST`, `FDIST`, `FINV`, `FTEST`, `GAMMADIST`, `GAMMAINV`, `HYPGEOMDIST`, `LOGINV`, `LOGNORMDIST`, `MODE`, `NEGBINOMDIST`, `NORMDIST`, `NORMINV`, `NORMSDIST`, `NORMSINV`, `PERCENTILE`, `PERCENTRANK`, `POISSON`, `QUARTILE`, `RANK`, `STDEV`, `STDEVP`, `TDIST`, `TINV`, `TTEST`, `VAR`, `VARP`, `WEIBULL`, `ZTEST`  
  *(Preserve every legacy signature quirk: `TDIST(x, df, tails)` with `x >= 0`; `TINV(prob, df)` is two-tailed; `FDIST`/`FINV`/`CHIDIST`/`CHIINV` are right-tailed; `LOGNORMDIST(x, mean, sd)` is always cumulative; `HYPGEOMDIST` is always PMF; `NEGBINOMDIST` is always PMF; `BETADIST`/`BETAINV` default `[A=0, B=1]`.)*

**Ready-to-Use Brief Template (Stage 4B workers):**
> Own `service/datahorizon/formulas/fn_<domain>.py` and `tests/formulas/test_<domain>.py`. Implement the exact functions assigned to `<worker>` in `docs/design/excel-function-parity-design.md` §5 Stage 4B, delegating special math and shared statistics to `formulas/special.py` and `formulas/stats_helpers.py`. Register every function via `@register_function` with executable examples, test exact Excel parameter semantics and boundary errors (`#DIV/0!`, `#NUM!`, `#N/A`, `#VALUE!`), and verify against Tier 1/2 tolerances. Do not edit `_manifest.py` or other workers' files.

---

### Phase 5: Financial & Engineering (4 parallel workers, 109 functions)

#### Worker 5A: `p5-fin-tvm` (27 functions)
- **Owns:** `service/datahorizon/formulas/fn_fin_tvm.py`, `tests/formulas/test_fin_tvm.py`
- **Functions (27):** `CUMIPMT`, `CUMPRINC`, `DB`, `DDB`, `DOLLARDE`, `DOLLARFR`, `EFFECT`, `FV`, `FVSCHEDULE`, `IPMT`, `IRR`, `ISPMT`, `MIRR`, `NOMINAL`, `NPER`, `NPV`, `PDURATION`, `PMT`, `PPMT`, `PV`, `RATE`, `RRI`, `SLN`, `SYD`, `VDB`, `XIRR`, `XNPV`
- **Critical Excel edge cases:**
  - `NPV(rate, v1, ...)` discounts `v1` at period `1` (NOT `0`!).
  - `IRR` / `RATE` / `XIRR`: Newton-Raphson from `guess` (default `0.1`), bounded to 200 iterations + bracketed Brent fallback on non-monotonic cash flows; `#NUM!` if no root converges; `XIRR`/`XNPV` use 365-day year exponent `(d_i - d_0) / 365.0`.
  - `DB`: rounds depreciation rate to **3 decimal places** (`round(1 - (salvage/cost)**(1/life), 3)`) per Excel spec, handles partial first/last years via `month` (default 12).
  - `VDB`: supports fractional `start_period`/`end_period` and `no_switch=FALSE` (default) switching to SLN when SLN > DDB.
  - `CUMIPMT`/`CUMPRINC`: `type` must be `0` or `1` (`#NUM!` otherwise); `start_period`/`end_period` truncated to int, `1 <= start <= end <= nper`.

#### Worker 5B: `p5-fin-bonds` (28 functions)
- **Owns:** `service/datahorizon/formulas/fn_fin_bonds.py`, `tests/formulas/test_fin_bonds.py`
- **Functions (28):** `ACCRINT`, `ACCRINTM`, `AMORDEGRC`, `AMORLINC`, `COUPDAYBS`, `COUPDAYS`, `COUPDAYSNC`, `COUPNCD`, `COUPNUM`, `COUPPCD`, `DISC`, `DURATION`, `INTRATE`, `MDURATION`, `ODDFPRICE`, `ODDFYIELD`, `ODDLPRICE`, `ODDLYIELD`, `PRICE`, `PRICEDISC`, `PRICEMAT`, `RECEIVED`, `TBILLEQ`, `TBILLPRICE`, `TBILLYIELD`, `YIELD`, `YIELDDISC`, `YIELDMAT`
- **Critical Excel edge cases:**
  - Reuse `formulas/daycount.py` (`yearfrac`, `days360`, `add_months`) for all `basis` `0–4`.
  - Coupon schedule rule: step backward from `maturity` by `12 // frequency` months (`frequency ∈ {1, 2, 4}`), preserving **End-of-Month (EOM)** whenever `maturity` is the last calendar day of its month!
  - `AMORDEGRC` depreciation coefficient by asset life (`1/rate`): `<3 → 1.0`, `3..4 → 1.5`, `5..6 → 2.0`, `>6 → 2.5`; rounds to integer per French accounting rule.
  - `YIELD`, `ODDFYIELD`, `ODDLYIELD`: solve via Newton-Raphson / Brent against `PRICE`, `ODDFPRICE`, `ODDLPRICE` to `1e-11` (single-coupon case uses exact closed form!).
  - `TBILLEQ`: Excel's special >182-day formula when `DSM > 182` (quadratic solution for semi-annual compounding).

#### Worker 5C: `p5-eng-base` (23 functions)
- **Owns:** `service/datahorizon/formulas/fn_eng_base.py`, `tests/formulas/test_eng_base.py`
- **Functions (23):** `BIN2DEC`, `BIN2HEX`, `BIN2OCT`, `BITAND`, `BITLSHIFT`, `BITOR`, `BITRSHIFT`, `BITXOR`, `DEC2BIN`, `DEC2HEX`, `DEC2OCT`, `DELTA`, `ERF`, `ERF.PRECISE`, `ERFC`, `ERFC.PRECISE`, `GESTEP`, `HEX2BIN`, `HEX2DEC`, `HEX2OCT`, `OCT2BIN`, `OCT2DEC`, `OCT2HEX`
- **Critical Excel edge cases:**
  - Radix conversions use **10-character two's-complement** representation: BIN (`-512..511`), OCT (`-536870912..536870911`), HEX (`-549755813888..549755813887`); `places` ignored for negative results, `#NUM!` if `places` is too small for positive results or `> 10`.
  - Bitwise functions: integers in `0 .. 2^48 - 1` (`#NUM!` outside); `BITLSHIFT`/`BITRSHIFT` allow shift `-53..53` (negative shift reverses direction; overflow past `2^48 - 1` → `#NUM!`).
  - `ERF(lower[, upper])`: 2-arg form returns `math.erf(upper) - math.erf(lower)`.

#### Worker 5D: `p5-eng-complex` (31 functions)
- **Owns:** `service/datahorizon/formulas/fn_eng_complex.py`, `fn_eng_convert.py`, `fn_eng_bessel.py`, `tests/formulas/test_eng_complex_bessel.py`
- **Functions (31):**
  - Complex (26): `COMPLEX`, `IMABS`, `IMAGINARY`, `IMARGUMENT`, `IMCONJUGATE`, `IMCOS`, `IMCOSH`, `IMCOT`, `IMCSC`, `IMCSCH`, `IMDIV`, `IMEXP`, `IMLN`, `IMLOG10`, `IMLOG2`, `IMPOWER`, `IMPRODUCT`, `IMREAL`, `IMSEC`, `IMSECH`, `IMSIN`, `IMSINH`, `IMSQRT`, `IMSUB`, `IMSUM`, `IMTAN`
  - Unit conversion (1): `CONVERT` (all 13 Excel unit categories + SI decimal prefixes `Y,Z,E,P,T,G,M,k,h,e,d,c,m,u,n,p,f,a,z,y` & binary IEC prefixes `Yi,Zi,Ei,Pi,Ti,Gi,Mi,ki` on bit/byte units)
  - Bessel (4): `BESSELI`, `BESSELJ`, `BESSELK`, `BESSELY` (Excel truncates non-integer `n` to `int(n)`; `n < 0` → `#NUM!`; `BESSELK`/`BESSELY` require `x > 0`; Miller downward recurrence for `J_n`/`I_n`, upward recurrence + Hankel asymptotic for `Y_n`/`K_n`).

**Ready-to-Use Brief Template (Phase 5 workers):**
> Own the files listed for `<worker>` in `docs/design/excel-function-parity-design.md` §4–§5. Implement every assigned function using Python stdlib only (`daycount.py` for bonds, `cmath` for complex), enforce exact Excel bounds/error codes and `calc.check()` in iterative loops, register with `@register_function` + runnable catalog examples, and verify against Tier 1/2 accuracy tolerances in your unit test module.

---

### Phase 6: Dynamic Arrays, Spill Engine, Matrix Math & `LAMBDA`/`LET` (Stage 6A → 3 parallel Stage 6B workers)

> **Pre-6A Coordinator Gate:** Before launching `p6-array-runtime`, write a concise 1-page design addendum (`docs/design/dynamic-arrays-contract.md`) confirming: (a) native format storage/transient policy for spill ranges (v9 transient spill vs v10 persisted spill table), (b) maximum spilled array dimensions (e.g., bounded by `FORMULA_CELL_LIMIT` and `65_536` cells per single spill), and (c) REST/desktop viewport rendering of spilled cells (`origin` coordinate, read-only ghost formula bar).

#### Stage 6A: `p6-array-runtime` (1 worker, `workspace:"share"`)
- **Owns:** `service/datahorizon/formulas/arrays.py`, `formulas/spill.py`, `formulas/lambda_env.py`, `formulas/evaluator.py`, `calculation_store.py`, `engine.py`, `formula_admission.py`, `tests/formulas/test_array_runtime.py`
- **Public Contracts:**
  - `ArrayValue(rows: tuple[tuple[Any, ...], ...])` with `.height`, `.width`, `.broadcast(other)`, `.map_scalar(fn, check)`.
  - `LambdaValue(params: tuple[str, ...], body_node, closure_env: dict[str, Any], sheet: str)` with `invoke(calc, args)` supporting `ISOMITTED` via `OMITTED` sentinel, lexical closure capture, recursion limit `1_024`, and eta-reduced function refs (`EtaFunctionValue(name)`).
  - Operator & function lifting: binary/unary ops and functions with `array_lifting=True` broadcast `ArrayValue` arguments element-wise; `@` performs Excel implicit intersection; `A1#` resolves anchor cell's spill rectangle; `#SPILL!` raised when any non-anchor target cell is non-empty or outside grid; `#CALC!` raised for empty/nested arrays.
  - Legacy CSE (`t="array"`) compatibility for imported XLSX array formulas.

#### Stage 6B (3 parallel workers — strictly disjoint files):

- **Worker 6B-1: `p6-matrix-stats` (11 fns)** — `fn_matrix_stats.py`, `test_matrix_stats.py`:  
  `FREQUENCY`, `GROWTH`, `LINEST` *(OLS via QR / Householder decomposition for numerical stability + full 5-row `stats=TRUE` table)*, `LOGEST`, `MDETERM` *(LU with partial pivoting)*, `MINVERSE` *(Gauss-Jordan with partial pivoting; singular → `#NUM!`)*, `MMULT`, `MODE.MULT`, `MUNIT`, `TRANSPOSE`, `TREND`
- **Worker 6B-2: `p6-dynamic-arrays` (19 fns + array-spill upgrades)** — `fn_dynamic_arrays.py`, `test_dynamic_arrays.py`:  
  `CHOOSECOLS`, `CHOOSEROWS`, `DROP`, `EXPAND`, `FILTER`, `HSTACK`, `RANDARRAY` *(volatile)*, `SEQUENCE`, `SORT`, `SORTBY`, `TAKE`, `TEXTSPLIT`, `TOCOL`, `TOROW`, `TRIMRANGE`, `UNIQUE`, `VSTACK`, `WRAPCOLS`, `WRAPROWS`  
  *(Plus array-returning overrides for `XLOOKUP` 2D return, `INDEX` `0`-slice spill, `REGEXEXTRACT` modes `1`/`2`, and multi-node `FILTERXML`.)*
- **Worker 6B-3: `p6-lambda-pivot` (11 fns)** — `fn_lambda_pivot.py`, `test_lambda_pivot.py`:  
  `ISOMITTED`, `LAMBDA`, `LET`, `BYCOL`, `BYROW`, `MAKEARRAY`, `MAP`, `REDUCE`, `SCAN`, `GROUPBY`, `PIVOTBY`  
  *(Support eta-reduced built-in aggregators in `BYCOL`, `BYROW`, `GROUPBY`, `PIVOTBY`, plus `GROUPBY`/`PIVOTBY` headers, totals/subtotals, sort order, and filter array.)*

---

## 6. Coordinator Merge & Verification Protocol (Every Phase Gate)

After all workers in a phase post completion on the swarm board, the Coordinator executes these steps in order before launching the next phase:

1. **Merge worker branches** (zero conflicts expected due to disjoint ownership).
2. **Register phase modules** in `service/datahorizon/formulas/_manifest.py` (and remove any superseded implementations in `fn_baseline.py` for upgraded functions).
3. **Bump `CALCULATION_VERSION`** by `+1` in `service/datahorizon/calculation_freshness.py` and update `RECORDED_VERSION` and `RECORDED_FUNCTION_SHA256` in `tests/test_calculation_freshness.py`.
4. **Run the Phase Verification Gate:**
   ```bash
   # 1. All new formula tests + catalog + freshness + admission + interchange
   PYTHONPATH=service python3 -m unittest discover -s tests/formulas -p "test_*.py"
   PYTHONPATH=service python3 -m unittest \
     tests/test_function_catalog.py \
     tests/test_calculation_freshness.py \
     tests/test_formula_admission.py \
     tests/test_calculation_store.py \
     tests/test_calculation_differential.py

   # 2. Full service test suite (fresh TMPDIR)
   TMPDIR=$(mktemp -d) PYTHONPATH=service python3 -m unittest discover -s tests -p "test_*.py"

   # 3. Desktop CTest verification (Phase 0, Phase 3, Phase 6, and Final)
   ctest --test-dir build --output-on-failure
   ```
5. **Update docs:** Record completed phase counts and evidence in [compatibility-v0.md](compatibility-v0.md) and [implementation-status.md](implementation-status.md).

---

## 7. Phase 7: Final Verification & Parity Audit (2 Parallel Workers, `workspace:"inherit"`)

- **`final-test-verifier`:** Runs the full service test suite, full `tests/formulas/` suite, `tests/benchmark.py` (confirming edit-ack, viewport, chain, and RSS budgets did not regress), and all CTest desktop targets. Writes `docs/design/evidence/excel-function-parity-verification.txt`.
- **`parity-auditor`:** Runs a programmatic audit verifying:
  1. Exactly **495** functions from Microsoft's 532-function catalog are registered in `SUPPORTED_FUNCTIONS` and `function_catalog()`.
  2. Exactly **37** functions remain in the documented Cannot Match register (zero accidental omissions).
  3. Zero third-party imports anywhere under `service/datahorizon/`.
  4. Every new file has `# SPDX-License-Identifier: GPL-3.0-only`.
  5. All `_xlfn.`/`_xlws.` and OpenFormula `ods.py` mappings round-trip cleanly.
  6. Writes `docs/design/evidence/excel-function-parity-audit.txt` and prepares the structured agenda for discussing the 37 Cannot Match and 10 Caveated function groups with the owner.
