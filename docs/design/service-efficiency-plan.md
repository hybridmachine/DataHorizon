# Service efficiency plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

December 27, 2026. Status: approved by the owner and carried out on December 27, 2026. [Results](#results) has the numbers, and what differs from the plan.

**Goal:** Make the service do the same work with clearly less CPU, and ship a SQLite version that we choose, without changing any result, error or file format.

**Approach:** Remove repeated work that profiling found. Recalculation reads cells in blocks instead of one at a time, reads each formula once and saves results in sets. Grid reads, list jobs and XLSX export each get one small change. The macOS app gets its own pinned SQLite 3.55.0 inside the existing Python runtime.

**Tools:** Python standard library, SQLite, clang for one extension module. No new Python packages.

**Spec:** This document. It builds on the [calculation design](calculation-design.md) and [distribution baseline](macos-distribution.md).

## Why, and what was measured

The owner wants the service to be as clean, efficient and stable as possible, with control over the SQLite version. Python stays the scripting language.

Each change was first tried in a throwaway copy of the service at `cd5595b`, on an Apple M1 with Python 3.14.10 and SQLite 3.54.1. In CPU time that trial saved
33% for recalculation, 18% for grid reads, 33% for sorting and 47% for the XLSX export.

The formula evaluator alone needs about 17 µs per formula. Most of the cost is around it, which is why the design matters more than the language here.

## Results

Task 1's benchmark ran before the plan ([evidence](evidence/service-efficiency-before.json)) and with all changes together ([evidence](evidence/service-efficiency-after.json)), with the same
settings on the same Mac, Python 3.14.10 and SQLite 3.54.1. The workbook has 100,000 cells, 10,000 of them formulas in one chain. The numbers are executed instructions of the service process in millions, the median of
three samples. The output of all four was the same as before.

| Work | Before | After | Saved | Trial had shown | Accepted from |
| --- | ---: | ---: | ---: | ---: | ---: |
| Recalculate the chain of 10,000 formulas | 12,044 | 8,953 | 26% | 33% | 25% |
| 100 cached grid reads of 500 cells | 7,624 | 5,755 | 25% | 18% | 12% |
| Sort 10,000 rows in a list job | 7,740 | 5,148 | 33% | 33% | 20% |
| Export the workbook to XLSX | 25,335 | 15,640 | 38% | 47% | 30% |

**CPU time** depends on what else the Mac does, so the two files cannot be compared in it. Two pairs of runs, old and new code in turn, gave these medians in seconds:

| Work | Before | After |
| --- | ---: | ---: |
| Recalculate | 1.81 and 1.47 | 0.98 and 1.07 |
| Grid reads | 0.63 and 0.59 | 0.44 and 0.77 |
| Sort | 0.87 and 1.37 | 0.49 and 0.49 |
| Export | 2.49 and 2.67 | 1.58 and 1.62 |

The second pair of grid reads shows how unreliable CPU time is here: the new code took longer with 24% fewer instructions. In instructions, these pairs saved 27 to 28%, 24%, 35 to 36% and 38 to 39%.

**With the Python of the app** the saving is about the same. Before means SQLite 3.53.1 and the old service, after means our SQLite 3.55.0 and the new service
([evidence](evidence/service-efficiency-app-python.json)). These numbers cannot be compared with the first table, because Python is another version, 3.13.18.

| Work | Before | After | Saved |
| --- | ---: | ---: | ---: |
| Recalculate | 11,149 | 7,874 | 29% |
| Grid reads | 6,646 | 5,083 | 24% |
| Sort | 7,309 | 4,992 | 32% |
| Export | 23,553 | 14,620 | 38% |

### Where the result differs from the plan

- **Recalculation saves 26%, not 33%.** The first design, blocks of 64 rows over all columns, saved only 14% and made scattered formulas much slower. Blocks of one column replaced it.
- **The export saves less than the trial showed.** The 47% were CPU time on a busy Mac. Task 5 alone saved 33% of the instructions, and the cheaper grid read of task 3 helps the export too.
- **Sorting and reading saved more** than was asked for.
- **Grid reads** encode their cells in blocks of 128 Ki characters, not once at the end. One guard on the length of source and display would have missed long results that a format hides, and long error messages.
- **Errors kept memory** before this plan. Task 2 corrected that too, because its blocks would have made it worse.
- **List jobs** left `-wal` and `-shm` files of the private copy behind when the workbook used WAL. Task 4 removes them.
- **SQLite 3.55.0** is also used by plain scripts that run with the Python of the app, through a start file. The first version refused every program that imported `sqlite3` before `datahorizon`.
- **A lost stop signal** was found while testing. The service could ignore a stop and run on. That fault was older than the plan and has its own correction.

### Known costs

- **Two cells above each other.** Formulas that each read two vertically neighboring cells, in a block that nothing else reads, cost about twice as much as before. Formulas that are filled down share blocks, so this is uncommon.
- **Calls into our SQLite 3.55.0** need 3 to 7% more instructions than into the 3.53.1 of the Python download, and writing a single row needs 11% more. Most of that comes from the build: Python's own module is optimized with recorded profiles. The savings
  with the Python of the app already include this cost. The first table does not, because it was measured with another SQLite.
- **The start of a Python process** in the app takes longer, because it checks the checksum of our SQLite. Importing `datahorizon` took 4.0 ms with our SQLite and 1.5 ms without, and 9.2 instead of 1.5 ms when no other module was loaded yet. A call of a handler took 57 to 71 ms, before 54 to 59 ms.
- **Memory of some workbooks.** A test workbook with 128 rows of formulas that read long texts took 91 and 92 MiB, before 68 and 75.
- **Arrays with errors.** Recalculating formulas that read a large array needs 0.5% more instructions, and 1.2% more when half of its values are errors. A copy of 20,000 such results for a chart or another reader takes 3 ms instead of 0.1 ms.
- **Refused grid reads.** A read that is refused because its styles are too large can take 11.5 MiB for a moment, before 4.4 MiB.
- **Limits of SQLite 3.55.** Subqueries nested 100 deep and chains of 99 `WITH` queries fail now in the app.

### Qualification

Measured with Python 3.14.10 on a Mac that other programs kept busy, old and new code in turn ([evidence](evidence/service-efficiency-qualification.json)). Values of several runs are separated by commas.

| Check | Budget | Before | After |
| --- | ---: | ---: | ---: |
| `qualify_calculation.py`: open 1,000,003 cells, median | 5 s | 3.2, 3.4 s | 3.4, 3.8 s |
| First and second edit acknowledged, median | 100 ms | 9 and 2, 10 and 2 ms | 10 and 4, 10 and 4 ms |
| Recalculate the chain of 100,000 formulas | none | 16.2, 16.2 s | 11.3, 13.0 s |
| Highest memory of a service | 256 MiB | 237.5, 241.9 MiB | 246.9, 211.6 MiB |
| Instructions of all its services, in billions | none | 1,910, 1,892 | 1,561, 1,539 |
| `benchmark.py --samples 100`: slowest p95 of a formula chain | 150 ms | 1.2, 1.6, 0.8 ms | 5.3, 6.2, 3.4 ms |
| Memory | 256 MiB | 121, 118, 120 MiB | 119, 122, 117 MiB |
| Instructions, in billions | none | 79.7, 79.9, 79.9 | 73.3, 76.8, 76.5 |
| `qualify_m3_m5.py`: memory | 256 MiB | 71, 97 MiB | 83 MiB |
| Instructions, in billions | none | 107.6, 106.5 | 95.7 |
| `cache_rss_benchmark.py`: memory | 256 MiB | 82 MiB | 82 MiB |
| Instructions, in billions | none | 2,145 | 2,144 |

`cache_rss_benchmark.py` ran to the end once with each version. A second run with the new code was ended by hand to save time.

No limit for memory or edits was exceeded in a run that finished, and no tool needed more instructions than before. The opening after a direct edit missed its target. These results need an explanation:

- **`qualify_m3_m5.py` stopped in 3 of 13 runs** with the new code, and in none of 11 with the old. Two of the three are runs of the table, the third was a repeat under extra load, in a copy with one added line for a trace. A list job makes a private copy of the workbook, and copy and check have 5 seconds. The trace showed that this limit was passed. The first two had the same message and were not traced.
  The code of copy and check did not change. For the workbook of 335 MB it takes 10.7 to 12.0 billion instructions with both versions. They took 1.1 to 4.6 s, depending on what else the Mac did, and such a job can fail. In eight alternating samples of each version in the real service, the CPU time was the same, a median of 1.3 s.
  By the clock the new code took longer there, a median of 2.5 s, before 1.5 s. We found no cause in the code, and the Mac was busy. So the limit is tight for such a workbook. [Since January 2, 2027](implementation-status.md#january-2-2027-list-jobs-on-large-workbooks) it grows with the file.
- **`qualify_calculation.py` stopped in the third run** with the new code. After a direct edit in the closed file, the check of the stored results did not end in time when the workbook was opened, so they were calculated again.
  In the two complete runs this opening took 5.0 and 5.2 s, before 3.3 and 3.2 s. The target of stage 5 is 5 s, so it was missed. In the order of the tool, seven further runs of each version gave two failures each. Another of the seven new runs took 5.3 s. The longest complete one with the old code took 4.0 s.
  A complete opening takes 38 billion instructions with both versions. So the limit is tight on a busy Mac, and the new code does not do more work.
- **The recalculation after that direct edit** took 2.3 and 1.9 s in the full runs, before 1.1 and 1.0 s. In three repeats of each version it needed 9.9 to 10.0 billion instructions, before 10.6 to 10.7.
- **One of the six normal openings** with the new code took 5.4 s. The limit of 5 s applies to the median of three.
- **The second edit,** made while the service calculates, took 4 ms instead of 2. We did not look for the cause.
- **Formula chains** had a slower p95 in the three full runs with the new code, and an edit with a fresh read was slower too, with medians of 16.5, 9.5 and 5.7 ms, before 7.8, 6.9 and 4.7 ms. Ten pairs of `benchmark.py --formula-only` at a steady load showed no difference in either: the median of all four chains is 0.5 to 0.7 ms with both versions, and that of the edit with a fresh read 4.9 to 6.5 ms.
- **Memory while the chain is calculated** was 132 and 132 MiB, before 127 and 119. With more formulas than the index holds it was 152 and 150 MiB, before 144 and 137.
- **Single reads** in `cache_rss_benchmark.py` took 33 ms in a new process and 2.3 ms in a warm one, before 29 and 1.7 ms. The result pages of `qualify_m3_m5.py` had a p95 of 7.2 ms, before 5.0 and 3.8 ms. The table has only one complete run of each of these tools with the new code, and we did not look for a cause.

Some times recorded on earlier days are shorter, such as 2.6 s for the opening and 1.3 s from the start of a process to its first read. The old code did not reach these on this day either.

**Tests.** The whole service suite, 3,806 tests in eight parts, ran on Python 3.14.10 and on the staged runtime, with three test processes at once. All failures were missed time limits: four tests on 3.14 and six on the runtime. Each passed when it was repeated. The documentation
examples needed a second repeat on the runtime, because another example then passed the two seconds of a handler. Python 3.11 is not on this Mac. The job `minimum-python` on GitHub runs the suite with it, and passed for `d63e758` in pull request #266, whose files are the same as the measured ones. All 20 desktop suites passed on the build before the last change, and the
suite `desktop` again after it.

The commit in the evidence, `64425e3`, is a local merge of pull requests #265 to #268 into `a2a1c34`. Commit `013c1ea` on `main` has the same files.

## Approaches considered

| Approach | Trade-off | Decision |
| --- | --- | --- |
| Remove repeated work in Python | Small changes, tests stay valid, gains above | **Chosen** |
| Move calculation to Rust now | Higher ceiling, but a second language and build, and it would copy a design that repeats work | Later, see [after this plan](#after-this-plan) |
| Rewrite the service in Rust | About 96,000 lines and hundreds of test files that import the engine | Not planned |

Tried or considered, and left out for stability:

- **One calculator for a whole batch.** It saved another 14% but gave a wrong value next to a spilled array (10 instead of 12) and broke the input limit of single formulas. Each formula keeps its own calculator.
- **A read transaction around a whole batch.** A slow formula could then block an edit.
- **Skipping the second check of a private copy.** It costs 0.2 s for 113 MiB and catches a damaged copy. Since January 2, 2027 this is the only check of the copy of a list job: both did the same, and the first needed the workbook locked.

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

- [x] Write `test_small_run_reports_each_workload`: with 200 rows and one sample, every workload returns positive CPU time and a 64-character digest, and two runs give equal digests. Skip where the platform cannot report the CPU time of a child.
- [x] Run it. Expect an import error. Implement, then expect a pass.
- [x] Run all workloads on `main` and commit the result as `docs/design/evidence/service-efficiency-before.json`.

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

- [x] Write the failing tests:
  - `test_second_read_loads_block`: three reads in one block call `single` once and `load` once.
  - `test_large_block_uses_single_reads`: with 2 MiB of text in a block, `load` stops at the limit and every value is right.
  - `test_scattered_reads_cost_no_more`: formulas that each read two neighboring cells in another block of rows load no block.
  - `test_formula_is_parsed_once`: a worker pass over 200 chained formulas parses each formula text once.
  - `test_chain_uses_few_statements`: with a trace callback on the reader's connection, 2,000 chained formulas need fewer than 1,000 statements.
  - `test_store_write_replaces_precedents`: writing a formula twice with other precedents leaves only the second set.
  - `test_random_functions_still_vary`: two `RAND()` cells differ, and a given `rng` is still used.
- [x] Run them. Expect all but the last two to fail.
- [x] Implement. Load each block with `fetchall` or a closed cursor, so no statement is open during evaluation.
- [x] Add `test_edit_during_batch_discards_it`: change an input, once through the engine and once through a second SQLite connection, after evaluation and before publication. The final value must come from the new input.
- [x] Add `test_wide_sheet_matches_full_evaluation`: 64 rows by 100 columns with formulas across the sheet give the same values as `book.calculator(transactional=True)`.
- [x] Run every `test_calculation_*` module and `tests/formulas`. Pay attention to `test_spill_origin_served_from_session_preserves_spills_on_fresh_and_worker_dependents` and `test_each_worker_formula_gets_its_own_input_budget`, which caught the rejected design.
- [x] Measure `recalc`. Accept with an equal digest and at least 25% fewer instructions than task 1.

### Task 3: Grid reads that encode cells once

**Files:** modify `service/datahorizon/engine.py`. Create `tests/test_read_cost.py`.

**Interfaces**

- `stored_style(text) -> dict` returns a new `{}` for the exact text `{}` and otherwise `json.loads(text)`. The cell paths of `raw`, `read` and `_build_cell` use it.
- `typed` skips `validate_style` only when `style == {}`.
- `ReadSize` counts the JSON of a read. **Changed while building:** it adds up the length of each cell's source, display, text value and error message, and encodes the waiting cells as one list when that reaches 128 Ki. Each cell is still encoded once, and the sum is exact. Spilled cells and attachments that follow keep their own count.

- [x] Write tests:
  - `test_damaged_styles_are_refused`: stored styles `[]`, `null`, `"x"` and `{` still raise the same error codes as on `main`.
  - `test_escaped_text_counts_in_full`: text whose JSON passes 4 MiB only through `\u` escapes raises `READ_LIMIT`, for a cached read and for `require_current=True`.
  - `test_read_just_below_limit_succeeds`: the same shape slightly below the limit is returned.
  - `test_cells_do_not_share_a_style`: changing the style of one returned cell leaves the others alone.
- [x] Run them on `main` first. They describe today's behavior, so all must pass there.
- [x] Add `test_read_encodes_cells_once`: a 500-cell read calls `encoded` fewer than 20 times. Expect it to fail.
- [x] Implement, run `test_engine`, `test_data_navigation`, `test_list_values` and every `test_styles_*` module, then measure `read`. Accept with an equal digest and at least 12% fewer instructions.

### Task 4: List jobs that lock their private copy once

**Files:** modify `service/datahorizon/calculation_wait.py`. Create `tests/test_list_job_snapshot.py`.

A list job reads a private copy of the workbook that nothing else opens. SQLite still locks and unlocks that file for every row. `PRAGMA locking_mode=EXCLUSIVE` on that connection makes it keep the first lock. This applies only to the copy made for `copy_to`, never to the workbook of the user.

- [x] Write `test_private_copy_keeps_its_lock`: the snapshot from `wait_before_readonly_snapshot(copy_to=...)` reports `exclusive`, and one without `copy_to` reports `normal`. Expect the first half to fail.
- [x] Write `test_edit_during_list_job_succeeds`: an edit of the workbook commits while the job reads.
- [x] Write `test_release_and_cancel_remove_the_copy`: after each, no snapshot or journal file is left. This matters most on Windows, where an open file cannot be deleted.
- [x] Set the pragma right after the copy is opened. Run `test_operation_jobs`, `test_jobs`, `test_find_pages` and `test_failure_recovery_clients`, then measure `sort`. Accept with an equal digest and at least 20% fewer instructions.

### Task 5: XLSX export that writes plain numbers directly

**Files:** modify `service/datahorizon/xlsx_stream.py`. Create `tests/test_xlsx_plain_cells.py`.

**Interfaces**

- `plain_number(cell: dict, style: int | None) -> str | None` returns the finished `<c>` text for a cell of kind `number` with a `float` value and a style index, otherwise `None`. All other cells still go through `interchange.export_cell`.
- **Added while building:** `shows_as_stored(cell)` skips the date style for plain numbers, and the empty style is index 0 without a lookup. `plain_number` alone saved 24%.

- [x] Write `test_plain_number_matches_export_cell`: for `0.0`, `-0.0`, `1.0`, `0.1`, `1e-300`, `1.7976931348623157e308` and `9007199254740991.0`, at `A1` and `XFD1048576`, the text equals `ET.tostring(export_cell(...), encoding="unicode")`.
- [x] Write `test_other_cells_are_left_to_export_cell`: booleans, text, dates, errors, formulas, blanks and a style of `None` return `None`.
- [x] Run them. Expect an import error. Implement and use it in `_write_sheet` before `export_cell`.
- [x] Run every `test_xlsx_*` module and `test_large_export`, then measure `export`. Accept with an equal digest and at least 30% fewer instructions. `verify_spreadsheet_consumers.py` was **not run**: it needs `openpyxl`, which is not on this Mac.

### Task 6: Our own SQLite 3.55.0 in the macOS app

**Files:** create `packaging/sqlite/macos-arm64.json`, `tools/build_sqlite.py`, `service/datahorizon/sqlite_runtime.py`, `tests/test_sqlite_runtime.py` and `tests/test_build_sqlite.py`. Modify `service/datahorizon/__init__.py`, `tools/stage_runtime.py`, `tests/package_smoke.py`, `LICENSES.md` and `docs/design/macos-distribution.md`.

**Today:** the app ships SQLite 3.53.1 because that is what the Python download contains. People who run from source get whatever their Python has. Versions 3.54.0 and 3.54.1 broke join checks.

**Design:** build Python's own `_sqlite3` module from the sources of CPython 3.13.18, with the SQLite 3.55.0 source compiled into it. Python code keeps using `import sqlite3`. The module is registered before anything imports `sqlite3`, so the copy inside the interpreter is never started. Two running copies in one process could break each other's file locks. A trial with another build of the module confirmed that a registered module is used first. The bundled runtime has the C headers that the build needs.

**Interfaces**

- `packaging/sqlite/macos-arm64.json`: `sqlite_version`, `python_version` (`3.13.18`), and `url` and `sha256` for both source archives, plus the list of compile options.
- `tools/build_sqlite.py --runtime DIR --sqlite ARCHIVE --cpython ARCHIVE` checks both checksums and writes `DIR/lib/datahorizon-sqlite/_sqlite3.so` and `manifest.json` with the version and the SHA-256 of the module.
- `sqlite_runtime.install() -> str | None` is called first in `datahorizon/__init__.py`, so service, CLI and Python workers all use it. It returns the version, or `None` when the interpreter has no such folder. It raises `RuntimeError` when the folder exists but the module does not match its manifest, or when `_sqlite3` is already loaded from elsewhere. **Added while building:** it also raises when the runtime names a SQLite version and the folder is missing.
- **Added while building:** `packaging/sqlite/sitecustomize.py`, a start file in the runtime. It makes `import sqlite3` use the module in every program, also when `datahorizon` is imported later or never.

- [x] Ask the owner to approve the downloads: SQLite 3.55.0 from sqlite.org and CPython 3.13.18 from python.org. Record their checksums from the publishers.
- [x] Build by hand once and compare with the current module. **Stop and report** if the public API of `sqlite3` differs. Compile options must include every feature of today's build: FTS3, FTS4, FTS5, RTREE, GEOPOLY, DBSTAT, percentile and math functions, and `THREADSAFE=1`.
- [x] Write the tests for `install`: no folder gives `None`, a wrong checksum raises, a loaded `_sqlite3` raises, and a good folder is used by `sqlite3.connect`.
- [x] Write the tests for the build tool: a wrong checksum stops before extraction, and an existing module is not overwritten.
- [x] Implement both. `stage_runtime.py` refuses a runtime without the module once the manifest names one.
- [x] Extend `package_smoke.py`: the service, the installed CLI and a Python handler all report 3.55.0.
- [x] Run the whole service suite with the staged runtime. Look closely at saved views and joins: 3.55 also counts nested subqueries against the depth limit of 100 and has a new limit for `WITH` queries.
- [x] Keep the 3.54 correction in `query_sql.execute`, because people who run from source can still have that version.
- [x] Sign and check a candidate with `tools/macos_candidate.py`. Update licenses, sources and the distribution document. A local copy signed with Developer ID passed the package check with SQLite 3.55.0. It was not notarized and not tried on a clean Mac.

Windows and Linux packages get the same build when they get a bundled Python. Until then they use the SQLite of the installed Python.

### Task 7: Qualify the whole

- [x] Run the service suite with Python 3.14 and the staged runtime, and all desktop suites. Python 3.11 runs only on GitHub.
- [x] Run `qualify_calculation.py`, `benchmark.py --samples 100`, `qualify_m3_m5.py` and `cache_rss_benchmark.py`, each alone. No existing budget may get worse. All ran, but the opening after a direct edit missed its target of 5 s, and runs stopped. See [Qualification](#qualification).
- [x] Repeat task 1 as `docs/design/evidence/service-efficiency-after.json` and put both results in this document.
- [x] Update `implementation-status.md` and this plan with what was carried out.

## Order

Task 1 comes first. Tasks 2 to 6 do not depend on each other and touch different code, so they can be reviewed in any order. Suggested: 2, 5, 4, 3, 6. Task 7 comes last.

## After this plan

Decide about Rust from [the new numbers](#results). The question is whether recalculation is still too slow for the workbooks people use. If it is, a Rust worker in its own process can replace the page evaluation of task 2, which now has a clear boundary: blocks of cells in, results and precedents out. Python macros and handlers would not change.
