# Service efficiency plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

December 27, 2026. Status: approved by the owner on December 27, 2026, and being carried out one task at a time.

**Goal:** Make the service do the same work with clearly less CPU, and ship a SQLite version that we choose, without changing any result, error or file format.

**Approach:** Remove repeated work that profiling found. Recalculation reads cells in blocks instead of one at a time, reads each formula once and saves results in sets. Grid reads, list jobs and XLSX export each get one small change. The macOS app gets its own pinned SQLite 3.55.0 inside the existing Python runtime.

**Tools:** Python standard library, SQLite, clang for one extension module. No new Python packages.

**Spec:** This document. It builds on the [calculation design](calculation-design.md) and [distribution baseline](macos-distribution.md).

## Why, and what was measured

The owner wants the service to be as clean, efficient and stable as possible, with control over the SQLite version. Python stays the scripting language.

Each change was tried in a throwaway copy of the service at `cd5595b`. The table shows CPU time of the service process on an Apple M1 with Python 3.14.10 and SQLite 3.54.1. The workbook had 100,000 cells, 10,000 of them formulas in one chain. Recalculation used 8,000 rows.

| Work | Before | After | Saved | Output |
| --- | ---: | ---: | ---: | --- |
| Recalculate, per formula | 120 µs | 80 µs | 33% | Same final values |
| 100 cached grid reads of 500 cells | 0.62 s | 0.51 s | 18% | Identical |
| Sort 10,000 rows in a list job | 0.49 s | 0.33 s | 33% | First page identical |
| Export the workbook to XLSX | 2.67 s | 1.42 s | 47% | Identical package parts |

**Correction:** these CPU times came from a busy computer and are less exact than they look. Counted in instructions, the XLSX export saves about 33%, not 47%, so task 5 now asks for 30%. The numbers of the finished work will replace this table in task 7.

The formula evaluator alone needs about 17 µs per formula. Most of the cost is around it, which is why the design matters more than the language here.

With all four changes together, the full service suite ran 3,704 tests on a busy
machine: 51 were skipped and 3 failed. Rerun on its own, one of the three passed.
The other two failed in the same way on the unchanged service: one expects a read
to time out within a short time, and one has a limit of 60 seconds and took 66.
Task 7 must repeat the suite on a quiet machine.

## Approaches considered

| Approach | Trade-off | Decision |
| --- | --- | --- |
| Remove repeated work in Python | Small changes, tests stay valid, gains above | **Chosen** |
| Move calculation to Rust now | Higher ceiling, but a second language and build, and it would copy a design that repeats work | Later, see [after this plan](#after-this-plan) |
| Rewrite the service in Rust | About 96,000 lines and hundreds of test files that import the engine | Not planned |

Tried or considered, and left out for stability:

- **One calculator for a whole batch.** It saved another 14% but gave a wrong value next to a spilled array (10 instead of 12) and broke the input limit of single formulas. Each formula keeps its own calculator.
- **A read transaction around a whole batch.** A slow formula could then block an edit.
- **Skipping the second check of a private copy.** It costs 0.2 s for 113 MiB and catches a damaged copy.

## Global constraints

- Results, errors, limits, REST responses and native files do not change.
- The service keeps zero non-stdlib imports.
- Existing deadlines and budgets stay: 4 MiB for a read, 8 MiB of input per formula, 256 MiB of memory.
- No SQL statement stays open, and no transaction is held, while a formula is evaluated.
- Files opened by other SQLite tools keep working. The journal mode does not change.
- One pull request per task, from `main`. A separate reviewer checks each task before it is committed and merged. Ask the owner before each download.
- Run timings alone. Run the service suite in parallel parts with `tests/run_service_part.py`.

## Review focus

1. A very wide sheet, or very long text, gives the same results without loading it all into memory. Task 2.
2. An edit from the app or another program during a batch never leaves a result from old inputs. Task 2.
3. A cell with a damaged style written by another program (`[]`, `null`, broken JSON) is still refused. Task 3.
4. A read whose JSON passes 4 MiB only because of escaping is still refused. Task 3.
5. The app and workbook code never load two copies of SQLite in one process. Task 6.

---

### Task 1: Repeatable cost measurement

**Files:** create `tests/service_cost_benchmark.py` and `tests/test_service_cost_benchmark.py`.

**Interfaces**

- `measure(workload: str, rows: int, samples: int) -> dict` with `workload` one of `recalc`, `read`, `sort`, `export`. It returns `cpu_ms`, `wall_ms` and `instructions` lists (the last one is `None` where the machine does not count them: outside macOS, and in macOS virtual machines such as GitHub's runners), `output_sha256`, `python`, `sqlite` and `load_average` (`None` where the platform has none).
- Command line: `--workload` (default all), `--rows 10000`, `--samples 3`, `--service PATH` to measure another checkout, `--output FILE`.

It drives a `LocalService` over `calculation_fixture.create_fixture` and reads the CPU time of the child process. The digest covers the whole read responses, every sorted row, and the uncompressed package parts and report of an export. Only values that change by themselves, such as the workbook state, are left out. The workbook also has a small sheet with styles, booleans, dates, errors, a spilled array and escaped text. Equal digests mean equal output for these kinds of cells; the test suites cover the rest.

CPU time of the same code differed by up to 2.4 times on a busy Mac, because of other programs and the two kinds of cores. The number of executed instructions stayed within about 1%. Tasks 2 to 5 therefore apply their percentage to `instructions`, and also report CPU time from runs that alternate between the old and the new code.

- [ ] Write `test_small_run_reports_each_workload`: with 200 rows and one sample, every workload returns positive CPU time and a 64-character digest, and two runs give equal digests. Skip where the platform cannot report the CPU time of a child.
- [ ] Run it. Expect an import error. Implement, then expect a pass.
- [ ] Run all workloads on `main` and commit the result as `docs/design/evidence/service-efficiency-before.json`.

### Task 2: Recalculation that reads in blocks

**Files:** modify `calculation_worker.py`, `calculation_store.py`, `calculation_results.py` and `formulas/evaluator.py` in `service/datahorizon`. Create `calculation_blocks.py` there and `tests/test_calculation_blocks.py`. The leak fix below also changes `calculation_session.py`, `calculation_wait.py`, `engine.py` and the error handling in `formulas`.

**Interfaces**

- `BlockCache(load, *, max_bytes, max_blocks)` in `calculation_blocks.py`. The two limits together allow at most 32 MiB for each cache.
  - A block is 64 rows (`BLOCK_ROWS`) of **one column**.
  - `load(sheet, col, first_row, last_row)` yields `(row, payload, size)`.
  - `get(sheet, row, col, single)` returns the payload or `None`. `single()` is the existing read of one cell.
  - The first read in a block uses `single`. The second loads the block. A block over the limit, or one that was dropped, uses `single` from then on. The block used longest ago is dropped first.
  - **Changed while building:** the first design read 64 rows of every column. It saved only 14%, and formulas far apart that each read two neighboring cells cost 7 to 35 times more. Blocks of one column save 27%. One case still costs about twice as much as before: such formulas, when each reads two cells above each other and nothing else reads that block. Formulas that are filled down share blocks, so this is uncommon.
  - `enabled`, normally `True`: when it is `False`, every cell is read with `single`.
- `_Reader.raw` and the store of `_Reader` use one `BlockCache` each. Both are emptied when the batch ends, also when an error result stays in the session. Other users of `CalculationStore` do not change.
- `_Reader.expect(keys)` turns both caches off for a batch that covers fewer than 12 rows (`MIN_BLOCK_ROWS`), because a block would then serve only two or three reads.
- **Added while building: errors no longer keep memory.** An error that stayed in the session, such as `#N/A` from a formula with `TODAY()`, also kept the frames of the code that raised it, and with them every cell that code had read. In one test workbook the service grew to 791 MiB. Now the session store keeps errors without frames (`without_frames` in `formulas/errors.py`) and gives out copies. An array with errors is copied once per batch, and one without errors is not copied. Any new code that raises a kept error must raise a copy.
- `Calculator.trees: dict` holds a formula parsed by `CollectingCalculator._input` until `_evaluate_cell` takes it out.
- `Calculator.rng` becomes a property that creates `random.Random()` on first use.
- `CalculationStore.write(items)` keeps its signature and uses three `executemany` calls: results, old precedents, new precedents.

- [ ] Write the failing tests:
  - `test_second_read_loads_block`: three reads in one block call `single` once and `load` once.
  - `test_large_block_uses_single_reads`: with 2 MiB of text in a block, `load` stops at the limit and every value is right.
  - `test_scattered_reads_cost_no_more`: formulas that each read two neighboring cells in another block of rows load no block.
  - `test_formula_is_parsed_once`: a worker pass over 200 chained formulas parses each formula text once.
  - `test_chain_uses_few_statements`: with a trace callback on the reader's connection, 2,000 chained formulas need fewer than 1,000 statements.
  - `test_store_write_replaces_precedents`: writing a formula twice with other precedents leaves only the second set.
  - `test_random_functions_still_vary`: two `RAND()` cells differ, and a given `rng` is still used.
- [ ] Run them. Expect all but the last two to fail.
- [ ] Implement. Load each block with `fetchall` or a closed cursor, so no statement is open during evaluation.
- [ ] Add `test_edit_during_batch_discards_it`: change an input, once through the engine and once through a second SQLite connection, after evaluation and before publication. The final value must come from the new input.
- [ ] Add `test_wide_sheet_matches_full_evaluation`: 64 rows by 100 columns with formulas across the sheet give the same values as `book.calculator(transactional=True)`.
- [ ] Run every `test_calculation_*` module and `tests/formulas`. Pay attention to `test_spill_origin_served_from_session_preserves_spills_on_fresh_and_worker_dependents` and `test_each_worker_formula_gets_its_own_input_budget`, which caught the rejected design.
- [ ] Measure `recalc`. Accept with an equal digest and at least 25% fewer instructions than task 1.

### Task 3: Grid reads that encode cells once

**Files:** modify `service/datahorizon/engine.py`. Create `tests/test_read_cost.py`.

**Interfaces**

- `stored_style(text) -> dict` returns a new `{}` for the exact text `{}` and otherwise `json.loads(text)`. The cell paths of `raw`, `read` and `_build_cell` use it.
- `typed` skips `validate_style` only when `style == {}`.
- `Workbook.read` adds the length of each cell's source and display while it reads, and refuses the read when that alone passes 4 MiB. After the loop it encodes the cell list once for the exact size. Spilled cells and attachments that follow keep their own count.

- [ ] Write tests:
  - `test_damaged_styles_are_refused`: stored styles `[]`, `null`, `"x"` and `{` still raise the same error codes as on `main`.
  - `test_escaped_text_counts_in_full`: text whose JSON passes 4 MiB only through `\u` escapes raises `READ_LIMIT`, for a cached read and for `require_current=True`.
  - `test_read_just_below_limit_succeeds`: the same shape slightly below the limit is returned.
  - `test_cells_do_not_share_a_style`: changing the style of one returned cell leaves the others alone.
- [ ] Run them on `main` first. They describe today's behavior, so all must pass there.
- [ ] Add `test_read_encodes_cells_once`: a 500-cell read calls `encoded` fewer than 20 times. Expect it to fail.
- [ ] Implement, run `test_engine`, `test_data_navigation`, `test_list_values` and every `test_styles_*` module, then measure `read`. Accept with an equal digest and at least 12% fewer instructions.

### Task 4: List jobs that lock their private copy once

**Files:** modify `service/datahorizon/calculation_wait.py`. Create `tests/test_list_job_snapshot.py`.

A list job reads a private copy of the workbook that nothing else opens. SQLite still locks and unlocks that file for every row. `PRAGMA locking_mode=EXCLUSIVE` on that connection makes it keep the first lock. This applies only to the copy made for `copy_to`, never to the workbook of the user.

- [ ] Write `test_private_copy_keeps_its_lock`: the snapshot from `wait_before_readonly_snapshot(copy_to=...)` reports `exclusive`, and one without `copy_to` reports `normal`. Expect the first half to fail.
- [ ] Write `test_edit_during_list_job_succeeds`: an edit of the workbook commits while the job reads.
- [ ] Write `test_release_and_cancel_remove_the_copy`: after each, no snapshot or journal file is left. This matters most on Windows, where an open file cannot be deleted.
- [ ] Set the pragma right after the copy is opened. Run `test_operation_jobs`, `test_jobs`, `test_find_pages` and `test_failure_recovery_clients`, then measure `sort`. Accept with an equal digest and at least 20% fewer instructions.

### Task 5: XLSX export that writes plain numbers directly

**Files:** modify `service/datahorizon/xlsx_stream.py`. Create `tests/test_xlsx_plain_cells.py`.

**Interfaces**

- `plain_number(cell: dict, style: int | None) -> str | None` returns the finished `<c>` text for a cell of kind `number` with a `float` value and a style index, otherwise `None`. All other cells still go through `interchange.export_cell`.

- [ ] Write `test_plain_number_matches_export_cell`: for `0.0`, `-0.0`, `1.0`, `0.1`, `1e-300`, `1.7976931348623157e308` and `9007199254740991.0`, at `A1` and `XFD1048576`, the text equals `ET.tostring(export_cell(...), encoding="unicode")`.
- [ ] Write `test_other_cells_are_left_to_export_cell`: booleans, text, dates, errors, formulas, blanks and a style of `None` return `None`.
- [ ] Run them. Expect an import error. Implement and use it in `_write_sheet` before `export_cell`.
- [ ] Run every `test_xlsx_*` module, `test_large_export` and `verify_spreadsheet_consumers.py`, then measure `export`. Accept with an equal digest and at least 30% fewer instructions.

### Task 6: Our own SQLite 3.55.0 in the macOS app

**Files:** create `packaging/sqlite/macos-arm64.json`, `tools/build_sqlite.py`, `service/datahorizon/sqlite_runtime.py`, `tests/test_sqlite_runtime.py` and `tests/test_build_sqlite.py`. Modify `service/datahorizon/__init__.py`, `tools/stage_runtime.py`, `tests/package_smoke.py`, `LICENSES.md` and `docs/design/macos-distribution.md`.

**Today:** the app ships SQLite 3.53.1 because that is what the Python download contains. People who run from source get whatever their Python has. Versions 3.54.0 and 3.54.1 broke join checks.

**Design:** build Python's own `_sqlite3` module from the sources of CPython 3.13.18, with the SQLite 3.55.0 source compiled into it. Python code keeps using `import sqlite3`. The module is registered before anything imports `sqlite3`, so the copy inside the interpreter is never started. Two running copies in one process could break each other's file locks. A trial with another build of the module confirmed that a registered module is used first. The bundled runtime has the C headers that the build needs.

**Interfaces**

- `packaging/sqlite/macos-arm64.json`: `sqlite_version`, `python_version` (`3.13.18`), and `url` and `sha256` for both source archives, plus the list of compile options.
- `tools/build_sqlite.py --runtime DIR --sqlite ARCHIVE --cpython ARCHIVE` checks both checksums and writes `DIR/lib/datahorizon-sqlite/_sqlite3.so` and `manifest.json` with the version and the SHA-256 of the module.
- `sqlite_runtime.install() -> str | None` is called first in `datahorizon/__init__.py`, so service, CLI and Python workers all use it. It returns the version, or `None` when the interpreter has no such folder. It raises `RuntimeError` when the folder exists but the module does not match its manifest, or when `_sqlite3` is already loaded from elsewhere.

- [ ] Ask the owner to approve the downloads: SQLite 3.55.0 from sqlite.org and CPython 3.13.18 from python.org. Record their checksums from the publishers.
- [ ] Build by hand once and compare with the current module. **Stop and report** if the public API of `sqlite3` differs. Compile options must include every feature of today's build: FTS3, FTS4, FTS5, RTREE, GEOPOLY, DBSTAT, percentile and math functions, and `THREADSAFE=1`.
- [ ] Write the tests for `install`: no folder gives `None`, a wrong checksum raises, a loaded `_sqlite3` raises, and a good folder is used by `sqlite3.connect`.
- [ ] Write the tests for the build tool: a wrong checksum stops before extraction, and an existing module is not overwritten.
- [ ] Implement both. `stage_runtime.py` refuses a runtime without the module once the manifest names one.
- [ ] Extend `package_smoke.py`: the service, the installed CLI and a Python handler all report 3.55.0.
- [ ] Run the whole service suite with the staged runtime. Look closely at saved views and joins: 3.55 also counts nested subqueries against the depth limit of 100 and has a new limit for `WITH` queries.
- [ ] Keep the 3.54 correction in `query_sql.execute`, because people who run from source can still have that version.
- [ ] Sign and check a candidate with `tools/macos_candidate.py`. Update licenses, sources and the distribution document.

Windows and Linux packages get the same build when they get a bundled Python. Until then they use the SQLite of the installed Python.

### Task 7: Qualify the whole

- [ ] Run the service suite with Python 3.11, 3.14 and the staged runtime, and all desktop suites.
- [ ] Run `qualify_calculation.py`, `benchmark.py --samples 100`, `qualify_m3_m5.py` and `cache_rss_benchmark.py`, each alone. No existing budget may get worse.
- [ ] Repeat task 1 as `docs/design/evidence/service-efficiency-after.json` and put both results in this document.
- [ ] Update `implementation-status.md` and this plan with what was carried out.

## Order

Task 1 comes first. Tasks 2 to 6 do not depend on each other and touch different code, so they can be reviewed in any order. Suggested: 2, 5, 4, 3, 6. Task 7 comes last.

## After this plan

Decide about Rust from the new numbers. The question is whether recalculation is still too slow for the workbooks people use. If it is, a Rust worker in its own process can replace the page evaluation of task 2, which by then has a clear boundary: blocks of cells in, results and precedents out. Python macros and handlers would not change.
