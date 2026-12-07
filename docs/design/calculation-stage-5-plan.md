# Calculation stage 5 — full qualification and cleanup

Executed December 6, 2026 on branch `calculation-stage-5-qualification` against
`main` at `2a3addf`. Closes out Increment 10
([stored results and scaled recalculation design](calculation-design.md),
sections 10–12) on the reference macOS host, resolves pre-existing test
regressions from PR `#155`, fixes four production defects uncovered during
qualification, aligns the native-format and compatibility contracts with Stages
4–5, and records reproducible evidence under `docs/design/evidence/`.

## Scope delivered

1. **Main-branch hygiene (PR `#155` regressions):**
   - `service/datahorizon/interchange.py` (`local_formula`): added lexical-scope
     tracking for `LET`/`LAMBDA` bindings and eta-reduced function names so
     unbound defined names (e.g. `=Net*TaxRate`) are again rejected with
     `UNSUPPORTED_FORMULA` on strict selection export while valid `LET`/`LAMBDA`
     and eta-reduced calls remain accepted.
   - `tests/test_export_unevaluable.py`: updated the ODS empty-cell case to use
     disjoint range intersection (`=A2:A3 4:4` -> `#NULL!`) after PR `#155` made
     overlapping space intersection (`=A2:A3 2:2`) evaluable.
   - `tests/test_python_workspace.cpp`: renamed the fixture defined name from
     `"Odd"` to `"OddLabel"` after PR `#155` added `ODD()`.
   - `tests/test_large_export.py`: switched the unsupported `_xlfn.` fixture
     from `IFS` (implemented in PR `#155`) to `DETECTLANGUAGE` (permanently in
     the Cannot Match register).

2. **Production defects uncovered and fixed during Stage 5 qualification:**
   - **Quadratic re-walk on deep chains (`service/datahorizon/calculation_worker.py`):**
     The 100,000-row `SIGKILL` visible-tail recovery check exposed an
     $O(N^2 / 128)$ re-walk when a Tier-1/Tier-2 priority read (or background
     page) hit `_BatchFull` mid-chain and discarded the evaluator's `following`
     ancestor stack. Fixed by attaching `self.following` to `_BatchFull` and
     draining ancestor keys bottom-up across batches via `_drain_continuation`,
     keeping both priority rectangles and background pages linear in chain
     depth. Added a 4,000-row visible-tail regression in
     `tests/test_calculation_scheduler.py` (`0.55 s`).
   - **Scalar `XLOOKUP`/`INDEX`/`REGEXEXTRACT` spill misclassification
     (`service/datahorizon/engine.py`):** `_source_may_spill` checked only a
     top-level `call`, causing scalar wrappers such as `=XLOOKUP(...)+1` to be
     flagged as dynamic-array spill candidates and eagerly evaluated across
     entire sheets. Replaced with recursive `_node_may_spill`.
   - **Calculation job cancel-while-opening deadlock
     (`service/datahorizon/calculation_jobs.py`, `service/datahorizon/engine.py`):**
     `CalculationJobs.access(..., "cancel")` previously acquired `book.lock`
     before signaling `cancel_event`, blocking behind an in-flight snapshot open
     holding `book.lock`; `Workbook.__init__` also entered `check_integrity`
     without rechecking `cancel_event` after `validate()`. Cancellation now
     signals off `book.lock` immediately and aborts before `check_integrity`.
   - **Bounded XLSX formulas temporal display styles
     (`service/datahorizon/service.py`, `service/datahorizon/engine.py`, `service/datahorizon/calculation_wait.py`):**
     Replaced dead `skip_evaluation=True` on bounded whole-workbook XLSX
     `formulas` export with `include_spills=False` and a bounded 50 ms
     non-blocking fallback cap (`fallback_seconds=0.05`, clamping
     `StoredValueReader._get_fallback` to the remaining deadline and turning
     fallback time-budget expiry into `pending`), restoring temporal display
     styles for unformatted date formulas while never blocking with
     `409 CALCULATION_PENDING` or charging discarded spilled cells against the
     4 MiB `READ_LIMIT`.

3. **Full-stack direct-SQLite freshness suite
   (`tests/test_calculation_stage5_direct_edit.py`, 9 tests):**
   Exercises every direct-edit rule in [calculation-design.md §10–11](calculation-design.md#L566-L616)
   through `LocalService` + active `CalculationWorker` (closed and open):
   selective block preservation, empty-block insert and sole-cell delete,
   zero-precedent formula edits (`=1+1` -> `=3+4`), sheet rename into `#REF!`
   with subsequent managed edit tracking, full `dh_calc_*` deletion, older
   `calculation_version` replacement keeping digests, open-verification deadline
   fallback never releasing early-block stale values, read-only private-store
   recovery leaving file bytes untouched, and non-replay of activated
   `on_change` Python handlers.

4. **Extended `LocalService` `SIGKILL` crash-recovery suite
   (`tests/test_calculation_crash.py`, 8 tests):**
   Added 4 real HTTP `Service` + `CalculationWorker` `SIGKILL` boundaries on top
   of the 4 Stage 3 in-process boundaries: kill during active worker batch
   publication, kill during open verification repair after a direct edit, kill
   during a concurrent values export + worker publication, and consecutive
   double-`SIGKILL` recovery across worker batches, each verified with
   `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, immediate cached-read
   zero-staleness checks, and full oracle parity.

5. **Reproducible capacity qualification driver
   (`tests/qualify_calculation.py`):**
   Drives real `LocalService` child processes through `MeasuredService` (50 ms
   RSS sampling + `ru_maxrss`) across 6 workloads: 1M-cell / 100k chained
   running total (3 repeats), 1M-cell `SIGKILL` visible-tail recovery, 1M-cell
   closed direct-SQLite edit preserving unaffected blocks, 1M-cell confirmed
   `rows_insert` + full recalculation, 2,000-row expanding-prefix `SUM`, and
   150,000-formula overflow past `STORED_FORMULA_LIMIT = 140_000`.

6. **Excel cached-value parity harness
   (`tests/calculation_excel_parity.py`, `tests/test_calculation_excel_parity.py`):**
   Stdlib-only XLSX formula + cache extractor and `LocalService` evaluator
   supporting transitional and strict OOXML namespaces and 1900/1904 date
   systems. Verified against all 21 committed `.xlsx` fixtures (`9` evaluable
   cached formulas matched, `0` mismatches, `7` unevaluable skipped, `19`
   missing-cache openpyxl formulas; [scorecard](evidence/calculation-excel-parity.json)).

## Recorded measurements (Apple M1, macOS 26.6.2, Python 3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache)

Evidence files:
- Capacity driver: [calculation-stage-5-capacity.json](evidence/calculation-stage-5-capacity.json)
- REST latency benchmark: [calculation-stage-5-benchmark.json](evidence/calculation-stage-5-benchmark.json)
- Excel cached-value parity: [calculation-excel-parity.json](evidence/calculation-excel-parity.json)
- Full verification log: [calculation-stage-5-verification.txt](evidence/calculation-stage-5-verification.txt)

| Workload / metric | Stage 5 measured | Target / budget |
| --- | ---: | ---: |
| 1M-cell / 100k-formula v9 file overhead (`69.84 -> 77.23 MiB`) | `+7.39 MiB` (`+10.58%`) | ≤ 25% |
| 1M-cell warm open & verification (median of 3) | `2.92 s` (`3/3` verified) | ≤ 5.0 s |
| Edit ack, 100k affected formulas (idle / worker active) | `4.0 ms` / `2.0 ms` | ≤ 100 ms |
| 100k chained total — first visible current / whole-chain completion | `0.34 s` / `18.36 s` | — |
| 100k chained total — peak service RSS (median / max) | `131.38 MiB` / `133.81 MiB` | ≤ 256 MiB |
| 100k `SIGKILL` visible-tail recovery (`102` surviving -> `4,799,784`) | `26.81 s` (`242.59 MiB` peak RSS) | ≤ 256 MiB, 0 stale |
| 100k closed direct-SQLite edit (row 100,000; unaffected blocks preserved) | open `3.32 s`, affected recalc `1.71 s` (`104.11 MiB` RSS) | ≤ 5.0 s open, 0 unaffected recalc |
| 100k confirmed `rows_insert` + full recalculation | insert `17.37 s`, recalc `23.61 s` (`92.05 MiB` RSS) | ≤ 256 MiB |
| Expanding-prefix `SUM` (2,000 rows, 4,003 formulas, separate) | edit `3.0 ms`, first `0.052 s`, full `13.83 s` (`49.11 MiB` RSS) | Recorded throughput |
| Above-cap overflow (150,000 linked formulas > 140,000 cap) | `index_cap_reached=true`, `0` stuck pending, edit `4.0 ms` (`131.23 MiB` RSS) | ≤ 256 MiB, 0 stuck |
| REST `benchmark.py --samples 100` — formula chains (16–129) | `0.54–0.56 ms` median / `0.81–1.00 ms` p95 | ≤ 150 ms p95 |
| REST `benchmark.py --samples 100` — `edit_and_fresh_read` | `8.52 ms` median / `17.33 ms` p95 | — |
| REST `benchmark.py --samples 100` — warm viewport / edit ack p95 | `2.30 ms` / `4.46 ms` (`97.69 MiB` RSS) | ≤ 256 MiB |

## Qualification suites & remaining open items

- **Service suite:** `2,561` tests passed, `0` failed, `28` skipped (`674.9 s`, fresh `TMPDIR`, `NO_PROXY=127.0.0.1,localhost`).
- **Qt desktop CTest suites:** `8/8` passed (`100%`, `512.6 s`): `development_bundle_signature`, `chart_svg_probe_smoke`, `calculation_desktop`, `modern_ui`, `function_helper`, `python_workspace` (`72/72`), `desktop`, and `chart_authoring`.
- **Remaining open gates:** agreement with an owner-provided real Excel-saved workbook corpus (`excel_saved_corpus_present: false`; harness ready), cold OS-cache runs, physical GUI/VoiceOver acceptance, and Windows/Linux execution.
