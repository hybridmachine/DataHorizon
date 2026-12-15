# Calculation stage 4 work plan

Proposed November 29, 2026 against `main` at `848a08d`. Stage 3 and its two follow-up fixes are merged. This block implements incremental recalculation from the [approved calculation design, sections 7–8 and 12](calculation-design.md). The first deliverable is a service that finishes a running total after an edit even when every client is idle.

## 1. Recover and schedule work

Start with a failing service test. Populate the [calculation fixture](../../tests/calculation_fixture.py), warm its results, edit the first input of its chained running total, and leave the workbook open without reading cells. Observe completion through test instrumentation. Repeat with a process kill after invalidation and before the last result write. Compare the final cell to a from-scratch calculation.

In stage 3, `Workbook.settle()` in [engine.py](../../service/datahorizon/engine.py) clears roots after the last stale result is *deleted*. The worker needs a recoverable account of what it still owes. Specify when a root can retire and how to discover formulas without results on first open, after a structural edit, or after direct SQLite edits. Cover a formula with no precedents and edits to a chain that is already partly calculated. Prefer the existing v9 tables where they can represent the recovery rule.

Measure a service thread and a child process on the same 100,000-row chained total. Record time to final value, edit acknowledgement during calculation, peak memory including the worker, and lock contention. Choose the executor and batch size from those measurements. The worker must release the workbook lock between batches and recheck the input state before publishing. An edit, refresh, Undo, close, or reopen during a batch must never publish a superseded result. Derived writes preserve the workbook state token, receipts and Undo history and run no hooks.

**Exit test.** With clients idle, the final value becomes current after an edit and after restart. Force a competing edit between evaluation and publication. Managed readers can see the new value or a pending cell, and can never see an obsolete result labelled current. Repeat with a snapshot reader holding a lock and verify that progress resumes when it releases the lock.

### Worker implementation

The first regression warmed a 512-row running total, changed A1 from 1 to 10, and terminated the writer after commit. On the stage 3 service the last result was still absent after five seconds with the workbook open and no cell reads. The independently computed total was 23,667.

The service starts one thread when it opens the first handle to a workbook. It scans up to 1,024 stored input coordinates per page in sheet display order and row-major order. Formulas reuse verified results, and the evaluator collects missing precedents in completion order. A batch publishes up to 128 results together with their precedents and required input digests. The thread uses a separate read-only SQLite connection for evaluation. Publication runs on the workbook connection under the managed lock, checks the input state and data version, and retries if another reader holds a snapshot. Closing the final handle cancels and joins the thread.

A committed root can retire once every stale result it covered has been deleted. The stored formula input survives that deletion. Scanning inputs for missing results therefore recovers both a formula that has never been read and a chain whose recalculation was interrupted. Formula inputs with no precedents follow the same rule. The [worker regressions](../../tests/test_calculation_worker.py) exercise process death with all roots retired, process death after the first worker batch, competing managed and direct writes, Undo, row insertion, hook rollback, read-only and pre-v9 workbooks, a locked store, invalid external inputs, and close during calculation.

On December 15 the background scan began seeking the final coordinate
of each 1,024-input page and reading only missing formula coordinates
from SQLite. The seek and filter share one read transaction. Its
snapshot ends before formula evaluation or the next page. A connection
can check up to 16 pages in one pass, stopping on the first page with
work. A foreground read, edit or close can interrupt inside SQLite or
at a page boundary. A preempted pass can repeat the clean pages. The
worker still checks state before accepting the cursor or publishing.
See the [scan profile](evidence/calculation-scan-verification.txt).

The [capacity driver](../../tests/calculation_worker_benchmark.py) seeds the million-cell fixture with stored values, makes two edits at the top of the chain, and observes the new first and last values through an independent SQLite connection. It compares thread and spawned-process evaluation on copies of the same file with the same service-side writer. It also terminates a child immediately after its first successful publication and checks that reopening finishes the remaining chain. Each wake currently scans the sheets again to find missing results. Targeted scheduling and the client-visible changes below remain open.

### Measurements and verification, November 29

The thread finished the chain in a median 16.05 s across three runs on this arm64 Mac. The process prototype took 22.34 s and used another 38–40 MiB for its child. The service uses the thread. At 1,024 inputs per page and a cap of 128 results, batches on this fixture contained at most 103 results. In the final recheck the thread spent a median 1.69 ms and a maximum 6.27 ms publishing a successful batch. Host load varied across runs. [Recorded measurements](evidence/calculation-stage-4-worker.json)

| Final million-cell recheck | Service thread | Process prototype |
| --- | ---: | ---: |
| Open, including successful verification | 2.20 s | 2.40 s |
| Acknowledgement of the two edits | 2.02 / 1.89 ms | 7.64 / 2.96 ms |
| Second edit to first current row | 0.94 s | 1.02 s |
| Second edit to current row 100,000 | 9.50 s | 23.12 s |
| Peak memory, workbook process plus separate child peak | 117.1 MiB | 108.8 MiB + 38.3 MiB |

The two full-size kill-and-reopen runs retained 102 results at process death. Both recovered the expected last value of 4,799,784 with clients idle, in 20.81 s and 39.66 s from opening. An initial fixture setup missed the five-second verification deadline. One measured process-prototype open took 5.11 s and used the existing fallback. The three-run comparison did not record the verification flag for its first thread sample.

An early run acknowledged a 100,000-dependent edit in 141 ms. Deferring the dependent walk until the worker or next managed reader needs it brought the measured edits under 100 ms. A separate REST first-viewport sample then took 127 ms after bulk literal edits on a sheet with no readers. The final implementation skips roots on such sheets when the index proves they are unnecessary. The repeated first viewport took 2.07 ms. Over 100 REST samples, warm viewport p95 was 2.12 ms, dense viewport p95 was 10.20 ms, edit acknowledgement p95 was 3.22 ms, and peak service RSS was 93.7 MiB.

Run these checks from the repository root with Python 3.11 or later.

```sh
PYTHONPATH=service:tests python3 tests/calculation_worker_benchmark.py
PYTHONPATH=service python3 tests/benchmark.py --samples 100
PYTHONPATH=service:tests python3 -m unittest test_calculation_worker test_calculation_differential
```

The standalone service suite ran 1,976 tests with zero failures and 28 skips. An earlier combined run hit CTest's 600-second service timeout. After the final root-filter change, 32 focused tests passed, including three 60-step differential sequences with the worker active. The desktop suite passed 292 tests, the Python workspace passed 72, and chart authoring passed 227. The chart probe and development bundle signature checks also passed. The Python workspace run needed Python 3.14 on the CLI subprocess path; a timing-sensitive history test passed on the final standalone run. Windows, Linux and cold-cache measurements remain open.

## 2. Complete evaluator and scheduler semantics

Process requests for fresh values first, visible ranges next, then remaining formulas in dependency order. Priorities apply to the precedents needed to finish the requested cells. Exercise a visible cell near the bottom of a long chain. Use the existing evaluator for actual branch reads, error propagation, and row-major range traversal. A possible reference in an untaken branch informs invalidation, while only a reference actually followed can produce a cycle.

Implement the approved session clock rule for `NOW` and `TODAY` at open, managed commit, and explicit recalculation. Keep volatile results and their dependents session-local. Cover unextractable references, actual cycles, and the distinction between a deterministic per-formula limit and a caller deadline. Hook reads must see their own uncommitted edits within the existing operation budget, including when the worker has older work pending. Rollback must discard those edits and their calculated values.

**Exit test.** Compare worker results with the existing formula corpus and differential suite, including false-branch self-reference, volatile dependencies with a fixed clock, rollback, and structural edits. Exercise read-only and pre-v9 sessions with private stores. Specify and test progress and reads above the 140,000-linked-formula cap before exposing the public contract. A cell must never be reported as queued forever solely because the index is full.

## 3. Switch managed readers to stored calculation

Expose current, error, and pending cells through REST. A cached request returns immediately and declares its visible range. A fresh request waits up to two seconds and returns any unfinished cells as pending. Workbook info reports calculation mode, generation, verification state, pending count and formula-limit count. Add the status and bounded wait operations to OpenAPI, CLI, and SDK with shared service semantics.

Move lists, find, record operations, charts, and values exports onto the same freshness contract. Snapshot jobs wait for needed values **before** pinning a snapshot, check again inside it, and release and retry within the original deadline if inputs moved. Preserve the existing calculation-job resource and expected-state behavior.

**Exit test.** Drive the same edit, cached read, fresh read and wait through REST, CLI, and SDK. Force an edit between wait and pin. The consumer must see one coherent input state, report stale when required by the expected-state contract, or return the documented `CALCULATION_PENDING` error on deadline. A values export must never substitute an empty or obsolete value.

## 4. Move the Qt grid to generation-based refresh

Use cached reads for visible tiles. While work is pending, show its count in the status bar, poll calculation progress, and refresh visible tiles when the generation advances. Retire automatic per-tile calculation jobs once this path works. Preserve explicit selection recalculation. Discard late replies after switching workbook, sheet, or projected view.

**Exit test.** Open the fixture in Qt, scroll to the running total, edit its first input, and observe the pending indicator resolve to the correct value without another user action. Cover scrolling, switching sheets and closing during calculation. Verify through the service request trace that automatic tile jobs have ceased.

## Measurement and handoff

Reuse the [stage 3 measurements](calculation-stage-3.md) for comparison. The reference Mac acknowledged an edit affecting 100,000 formulas in 75.68 ms, with a 100 ms budget. Repeat the measurement with the worker active. Recheck the five-second open budget, viewport latency and the 256 MiB service memory target on the million-cell fixture. Report first visible current value and whole-chain completion separately. The chained total is the acceptance workload. Measure the expanding-prefix `SUM` separately because it scans a different number of cells.

Run the service and CTest suites, the characterization corpus, differential tests and targeted crash tests before handing off. Record commands, fixture, host, timings, missed budgets and any unverified platform. Stage 5 owns full capacity, crash and direct-edit qualification. Agreement with Excel-saved cached values remains open pending the owner-provided corpus.

## Stage 4 completion and final measurements, December 6, 2026

Parts 2 through 4 are implemented across four stacked pull requests (`#158` priority scheduler & session overlay, `#159` stored calculation read contract / status / wait across REST, OpenAPI, SDK, and CLI, `#160` wait-before-pin snapshot & value consumers with `409 CALCULATION_PENDING`, and PR 4D Qt desktop generation-based refresh and final handoff). [Recorded final evidence](evidence/calculation-stage-4-final.json)

### Delivered behavior

- **Part 2 (PR `#158`):** Three-tier worker priority queue (Tier 1 fresh waiters, Tier 2 visible ranges most-recent-first, Tier 3 background sheet scan with preemption), session-local overlay (`SessionCalculationStore`) for volatiles, dynamic spills, and session-clock dependents with UTC clock advancement at open/commit/recalculate, deterministic >140,000 linked-formula overflow (unindexed cells evaluate via the session overlay and never report permanently pending), and transactional hook evaluation against uncommitted edits.
- **Part 3A (PR `#159`):** Public read contract switched to `"calculation": "stored"` with `calculation_generation` on `/range` and `calculation_status` on workbook info; cached reads return immediately and register visible ranges; fresh reads wait off-lock up to 2 s and return any unfinished cells as `pending`; added `GET /v1/workbooks/{id}/calculation/status` and `POST /v1/workbooks/{id}/calculation/wait` across REST, OpenAPI, Python SDK, and Managed CLI.
- **Part 3B (PR `#160`):** Shared wait-before-pin coordinator (`calculation_wait.py`) returning structured `409 CALCULATION_PENDING` with `calculation_status` on deadline; migrated lists, `find(display)`, selection summary, record operations, charts, calculation jobs, operation jobs, and CSV/XLSX/ODS values exports onto the stored calculation contract while preserving `expected_state` and formula-mode semantics.
- **Part 4 (PR 4D):** `SheetModel` uses cached reads and in-place generation-based visible tile refresh (evicting stale off-screen tiles on generation advance and retiring automatic per-tile `ViewportCalculations` jobs while keeping explicit `"Recalculate selection in background"`). `MainWindow` polls `/calculation/status` while pending/verifying, displays `"Verifying stored results…"` and `"Calculating… %n cell(s)"` without clobbering modal/pick/error/list-view/snapshot statuses, refreshes `selectionSummary` on completion, and discards late replies across workbook, sheet, projection, and service switches. During benchmarking, the worker's initial spill-candidate scan was moved off `book.lock` onto a preemptible read-only SQLite connection (`_load_spill_candidates_off_lock`).

### Final measurements (Apple M1, macOS 26.6.2, Python 3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache)

| Workload / metric | Stage 3 / Nov 29 baseline | Stage 4 final (median of 3) | Target |
| --- | ---: | ---: | ---: |
| 1M-cell open & verification (100,003 formulas, 77.2 MiB) | 2.15 s / 2.20 s | 2.90 s (2/3 verified; 1/3 5.03 s fallback under load 3.39) | ≤ 5.0 s |
| Edit ack, 100k affected formulas (worker active) | 75.68 ms | 4.06 ms (edit 1) / 1.74 ms (edit 2) | ≤ 100 ms |
| 100k chained total — first visible current value | 0.94 s | 0.37 s | — |
| 100k chained total — whole-chain completion | 16.05 s | 16.98 s | — |
| 100k chained total — `SIGKILL` recovery (102 surviving -> 4,799,784) | 20.81 s | 19.67 s | — |
| 100k chained total — peak RSS | 117.1 MiB | 138.7 MiB | ≤ 256 MiB |
| Expanding-prefix `SUM` (2,000 rows, 4,003 formulas) — edit ack | — | 2.60 ms | ≤ 100 ms |
| Expanding-prefix `SUM` — first visible / whole-column completion | — | 0.042 s / 14.21 s (peak RSS 53.4 MiB) | — |
| REST `benchmark.py --samples 100` — formula chains (16–129) p95 | ≤ 1.49 ms | 5.08–5.95 ms (median 2.29–2.54 ms) | ≤ 150 ms |
| REST `benchmark.py --samples 100` — `edit_and_fresh_read` | — | 26.17 ms median / 34.82 ms p95 | — |
| REST `benchmark.py --samples 100` — warm viewport / edit ack p95 | 2.12 / 3.22 ms | 14.34 / 13.46 ms (peak RSS 97.9 MiB) | ≤ 256 MiB |

### Qualification and remaining Stage 5 / open items

- **Service calculation qualification:** `test_calculation_corpus` (178 cases), `test_calculation_crash` (4 `SIGKILL` boundaries), `test_calculation_differential` (20 seeds × 60 steps + `DELETE_SLICE=1` + `STORE_WRITE_SECONDS=0`), `test_calculation_worker` (16), `test_calculation_scheduler` (12), `test_calculation_api` (13), and `test_calculation_consumers` (7) all passed.
- **Qt desktop CTest qualification:** `calculation_desktop` (6 Stage 4 tests, passed 3/3 repeats), `desktop`, `chart_authoring`, `modern_ui`, `function_helper`, `chart_svg_probe_smoke`, and `development_bundle_signature` all passed. `python_workspace` passed 71/72 with Python 3.14 on `PATH` (1 pre-existing failure on `main` in `workbookTextIsShownLiterally` naming a workbook name `"Odd"` after `ODD()` was added by PR `#155`; similarly `tests/test_export_unevaluable.py` has 2 pre-existing PR `#155` failures on `main`).
- **Unverified / deferred to Stage 5:** Windows, Linux, cold OS-cache runs, physical GUI/VoiceOver acceptance, full Stage 5 capacity/crash/direct-edit qualification, and agreement with the owner-provided Excel-saved cached-value corpus.
