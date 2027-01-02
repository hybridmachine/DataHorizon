# Implementation status

Execution started October 31, 2026 after the explicit instruction to execute the
plan. The design-only hold is superseded for this work. This is a working local
development preview, not completion of the full M0–M8 plan or a release.

## January 2, 2027 jobs on a slow disk

A slow disk was the cause of most failures in the full runs on Windows. So the service tests were also run on Linux with a wait of 30 ms added to every flush to the disk. This showed two cases where a job could not be asked for its status although it went on:

- **Another program writes to the workbook for more than a second.** The status of a running query, calculation or chart job failed with `database is locked`. These jobs now answer without the workbook. A job that is done still reports the lock, because nobody can tell at that moment whether its result is current.
- **A find or list job saves its own progress.** It did so after every 256 rows or 1,000 cells, and nobody can read its journal during a save. With a slow disk a search was locked almost all the time. It now saves at most every quarter of a second, and while the journal is locked, a running operation job gives its last known status. A search in 11,000 rows took 0.45 s instead of 5.7 s with the added wait, and 0.09 s instead of 0.17 s without it.

As its code is written, the desktop stops asking after one such error, and does not close a workbook whose job gave it.

**Limits.** The status of a running job can be a few moments old. Another service that has the same workbook open still gets the error while the journal is locked. One check of the speed of edits, 100 ms for an edit of a table, fails with the added wait, because an edit itself waits for the disk several times.

## January 2, 2027 new workbooks on a slow disk

In a full run on Windows, one new and empty workbook could not be created: "Operation exceeded its time budget". Creating a file made seven transactions, one for nearly every table, and waited for the disk 28 times. All tables are now made in one transaction, with 4 waits. A computer that stops in between no longer leaves a file with only some of the tables. On a Linux container a new workbook takes 4 ms instead of 8 ms.

The 5 seconds for opening limit how long the checks of a file may read. For a new workbook they now start after it was written, so a slow disk does not use them up. A test checks both.

## January 2, 2027 shorter full runs, and a valid API description

**The full run on Windows took three hours**, because one machine ran everything in turn: 66 minutes of desktop tests, then 113 minutes of service tests. The service tests need no build. They now have jobs of their own, which run at the same time as the desktop tests. On Windows each Python version is split into four parts.
Every one of the 3,844 service tests still runs once for Python 3.13 and once for 3.11. The machines are not shared, so the desktop tests do not become slower.

**Some tests had never run in CI**, because the packages in `tests/requirements-openapi.txt` and `tests/requirements-fidelity.txt` were not installed. The Python 3.13 jobs install them now. Nine of these tests failed, because the document at `/openapi.json` was not valid OpenAPI 3.0:

- `QueryExportRequest` and the `summarize` step had an empty list of required fields.
- `ViewStepsAnswer` described `reads` as one object. It is a list.
- Fields that can be null and hold another schema, such as `review` of a view preview, were described in a form that does not allow null.

Only the description was wrong. Requests and answers did not change.

**Verification.** All 3,844 service tests ran on Linux with these packages. One failed, because of the changed SQLite in that Python, and passed with another. The first [full run](https://github.com/hybridmachine/DataHorizon/actions/runs/53248137286) with the new jobs took 73 minutes. macOS and Linux were done after 45 and 34 minutes, and the Windows desktop job, now the longest, after 72. The service tests needed 12 to 61 minutes on each Windows machine. The run found one failure of DataHorizon, the [new workbook on a slow disk](#january-2-2027-new-workbooks-on-a-slow-disk), a desktop test on macOS with a race of its own, and a report whose expected time limits did not know the split desktop suite. All three are corrected.

The [next full run](https://github.com/hybridmachine/DataHorizon/actions/runs/53261176111) had these corrections and took 71 minutes. Everything passed on macOS and Linux, and all service tests on Windows. One desktop test failed on Windows: the new test for cancelling a copy expected the file of the copy one second after the request. It waits for the file now. The delay did not appear again with Windows Python under Wine or in the desktop on Linux, where the file is there after less than 0.2 seconds, so its cause is not proven.

The [third run](https://github.com/hybridmachine/DataHorizon/actions/runs/53270140970) passed on macOS and Linux and in the Windows desktop job. Two Windows service parts failed in three tests, all because of a slow disk. They are [corrected](#january-2-2027-jobs-on-a-slow-disk). The [fourth run](https://github.com/hybridmachine/DataHorizon/actions/runs/53280115465), of commit `38944e9`, passed all 18 jobs in 65 minutes: desktop, service with Python 3.13 and 3.11, and native capture on macOS, Linux and Windows. The correction of operation jobs came after it.

## January 2, 2027 programs of a stopped Python worker

Workbook code can start other programs. Two cases left them running after their worker was stopped (#216). Both are corrected for handlers, macros and rules.

- **Windows.** A worker now puts itself into a [job object](https://learn.microsoft.com/windows/win32/procthread/job-objects) before any workbook code runs. Its programs join that job. When the worker is stopped or crashes, Windows stops them as well. macOS and Linux already did this with process groups.
- **A service that was killed during a call, on every platform.** The worker notices it at its next message, even if the code catches the error. It then stops its programs and itself. Before, it ended and left them.

As before, programs keep running when the code returned or raised its own exception. The worker leaves them out of the job just before it reports that. If the report arrives after the time limit, the operation fails and, on Windows only, the programs keep running.

**Verification.** `test_worker_isolation` now runs on Windows too, and has new tests for rejected `ctx` calls, a service that is gone, and a program that leaves the job. They passed on Linux, and with Python 3.13 and 3.11 for Windows under Wine 9. Each new rule was taken out once, and the tests then failed. The 102 other test files that mention handlers, macros or rules passed on Linux (1,638 tests). The [full run](https://github.com/hybridmachine/DataHorizon/actions/runs/53248137286) then passed them on real Windows and macOS, with Python 3.13 and 3.11.
**Cost on Windows:** the worker has to load `ctypes`, which took about 70 ms under Wine, where one edit with a handler takes about 1.6 s. It was not measured on real Windows.

### Failures look the same everywhere

`test_python_failure_clients` makes a handler, a rule and a macro fail in four ways: an exception, the time limit, a process that ends, and a rejected `ctx` call. REST, the SDK and the CLI give the same code, message and HTTP status each time. Nothing of the edit remains, the receipt is kept, and sending the operation again does not run the code again. In the desktop, `failingHandlerLeavesTheGridAndTheDraft` checks a handler in the same four ways: the cell keeps its value, the text that was typed stays in the editor, and Issues names the reason.

A worker that ended without a result now says so, with its exit code or signal. Before, the message broke off after "broke its broker protocol: ".

## January 2, 2027 Save a copy of large workbooks

**Save a copy** had 5 seconds, whatever the size, and held the workbook during that time. On a slow disk a large workbook could never be copied, and edits by other programs waited.

- **The time grows with the file**, as for queries and list jobs: 10 seconds, and one more for each 10 MB, at most 15 minutes. The SDK, the CLI and the desktop wait that long for the answer. Before, they stopped after 15 seconds.
- **Nobody waits for the copy.** It uses the same code as the [copies of list jobs](#january-2-2027-list-jobs-on-large-workbooks), but SQLite protects this file against a crash. It always holds one complete state. After any write the copy starts again.
- **A workbook that changes all the time can be copied too.** After three interrupted tries the workbook is held for at most 5 seconds, as before.
- **Closing the workbook ends the copy.** Before, closing waited for it. The unfinished file cannot be opened as a workbook.

| Workbook of 340 MB, on a Linux container with 4 cores, three runs | Before | After |
| --- | --- | --- |
| An edit that starts 0.1 s after the copy | 0.55 to 0.57 s | 0.013 to 0.014 s |
| The copy and its checks, with that edit | 0.64 to 0.66 s | 0.80 to 0.87 s, because it starts again |

- **The copy can be cancelled.** After one second the desktop shows **Cancel copy** in the status bar. The request has an optional `operation_id` for this, which the existing route `/operations/{operation}/cancel` stops. Only then is the unfinished file removed, and only if it is still the file that the copy made. After an error, a closed workbook or a stopped service it stays, as before.

- **At most two copies run at once in one service**, as for uploads and downloads. Each one holds one of the 16 request slots, now for up to 15 minutes instead of 5 seconds. Another one gets `COPY_BUSY`.

**Limits.** The desktop shows no progress for the copy, and its window stays busy until the copy is complete or cancelled. The CLI has no way to cancel one. A slow disk was simulated in the tests, not measured.

**Verification**, on Linux with Python 3.13.18. New tests edit, write from another program, close the workbook, and keep changing it during a copy. They also copy a workbook with a WAL file and one whose last writer was killed. They passed with Python 3.11 for Windows under Wine 9 too.
The whole service suite, 3,838 tests, passed. Two tests that measure speed missed their limit while four suites and a build ran at the same time, and passed alone. Of the desktop, the 43 tests about copying, saving and closing passed. The [full run](https://github.com/hybridmachine/DataHorizon/actions/runs/53248137286) passed the service tests on macOS and real Windows too. How long a large copy takes there was not measured.

## January 2, 2027 letters that need AltGr on Windows

Windows reports AltGr as `Ctrl+Alt`. Two things went wrong with that (#237):

- **The chart keys took a letter.** With a chart on the sheet, AltGr+C, the Polish "ć", was Select Next Chart. On Windows and Linux the chart keys are now `Ctrl+J` and `Ctrl+Shift+J`. macOS keeps `⌥⌘C` and `⇧⌥⌘C`.
- **No such letter started an edit in the grid.** Tables of Qt ignore a key that has `Ctrl` or `Alt`, so "ć", and also "@" and "€" of a German keyboard, did nothing until the cell was already being edited.
  `desktop/altgrletters.h` now gives tables and lists the letter without these keys.

No other command of the main window or the Python workspace uses `Ctrl+Alt` outside macOS. A test looks for that.

**Verification.** `test_excel_shortcuts` sends nine such letters to the grid, the cell editor and a frozen row, with the modifiers that Windows reports. All nine failed before the change.
`native_acceptance` switches Windows to its Polish and German layouts, presses the keys with `SendInput`, and repeats the fault with the old key.
It [passed on Windows Server 2022](https://github.com/hybridmachine/DataHorizon/actions/runs/53244428448) at both screen scales: with the old key AltGr+C selected the chart and typed nothing. With the new keys "ć", "Ć", "ą", "@" and "€" reached the grid and the cell editor, and `Ctrl+J` selected the chart.

**Limits.** Dead keys and input methods were not tried. Neither was a physical keyboard.

## January 2, 2027 Python in the Windows package

The [Windows package](windows-distribution.md) can carry CPython 3.13.18, from the same release as the macOS app (#236). Before, it needed a Python that somebody installed separately.

- **Pinned and verified.** `tools/stage_runtime.py --platform windows-x64` compares the SHA-256 before it opens the archive. The package has the licenses and names the exact source of each library.
- **Its own CLI program.** `bin/datahorizon-cli.exe` uses only the bundled Python. Its pipes are UTF-8. When it is ended from outside, its service ends too.
- **A damaged runtime is explained.** Without `python.exe` or `python313.dll`, the app and the CLI say what is wrong. Windows does not open a dialog of its own.

**Limits.** SQLite is 3.53.1, and 3.55.0 in the macOS app. There is no installer and no signature, and no clean Windows machine was tried (#214).

**Verification.** [A hosted run](https://github.com/hybridmachine/DataHorizon/actions/runs/53237443343) on Windows Server 2022 built the package and passed the 16 short suites. The installed copy was moved, and passed the checks of the app, SDK,
CLI, a macro, the Supplies workbook and both kinds of damage without Python on `PATH`. It also kept UTF-8 text in a pipe, and ending the CLI program ended its service. Under Wine 9 the CLI also kept quotes, `%`, `&` and letters outside ASCII.
The long suites were not run on Windows with this change.

## January 2, 2027 list jobs on large workbooks

A job that sorts, filters or searches cells reads a private copy of the workbook. That copy and its checks had 5 seconds, also for a workbook of 335 MB, where a busy computer sometimes
needed longer. The workbook was locked meanwhile, so edits waited for the whole copy.

- **The time grows with the file:** 10 seconds, and one more for each 10 MB, as for queries. It does not count for the 60 seconds of the job.
- **Edits do not wait for a copy.** List jobs and queries now copy with the same code. An edit, or a write by another program, ends the job with `STALE_STATE`. Nothing is lost by that, because the results of
  a job were already withheld after any change. When another service only stores results, the copy starts again.
- **One check instead of two.** The copy is validated and its integrity is checked when it is opened. Before, the same was also done while the workbook was locked.
- **The reason is shown.** When the copy takes too long, the error has the size of the file and the seconds.

| Workbook of 340 MB, on a Linux container with 4 cores | Before | After |
| --- | --- | --- |
| Copy and checks, 4 and 3 jobs | 1.0 to 1.3 s | 0.5 to 0.9 s |
| An edit that starts 0.1 s after the job, 3 and 4 edits | 0.9 to 1.2 s | 0.004 to 0.14 s |
| Slowed down by 45 ms for each step: the job | `TIMEOUT` after 5.1 s | Completed, with a copy of 8.1 s |
| Slowed down: an edit during the copy | 5.1 s | 0.02 s |

**Limits.** Someone who edits a large workbook all the time has to start a list job again until a copy fits between two edits. **Save a copy** still had 5 seconds and held the workbook. That is corrected, see above.

**Verification**, on Linux with Python 3.13.18 and SQLite 3.55.0. The whole service suite, 3,820 tests, ran with 57 skipped and one failure. `test_sqlite_runtime` cannot hide the SQLite that is built into the Python of that container, and fails there without this change too. New tests edit, write from another program, store results from another
service, cancel, and close the workbook during a copy. One compares the rows and the results that jobs read with the state that was asked for, while another thread changes every cell.
`qualify_m3_m5.py` passed in seven runs, four of them at the same time. In those four its sort of 100,000 rows took 3.4 s, before 4.2 to 4.3 s, and the service needed at most 60 MiB. The old code passed its four runs there too, so only the slowed-down copy in the table shows the old failure. macOS, Windows and the desktop were not tested.

## December 27, 2026 service efficiency

The [service efficiency plan](service-efficiency-plan.md) is carried out. The service does the same work with fewer instructions. With the same SQLite, results, limits, REST answers and native files did not change. The SQLite 3.55.0 of the app has [two new limits](#december-27-2026-sqlite-3550-in-the-macos-app).

| Work | Fewer instructions |
| --- | ---: |
| Recalculate a chain of 10,000 formulas | 26% |
| 100 cached grid reads of 500 cells | 25% |
| Sort 10,000 rows in a list job | 33% |
| Export 100,000 cells to XLSX | 38% |

- **Recalculation** reads the cells of a column in blocks of 64 rows, reads each formula once and saves results in sets.
- **Grid reads** encode their cells once. **List jobs** lock their private copy once. **XLSX export** writes plain numbers directly.
- **Errors keep less memory.** A stored error such as `#N/A` also kept the cells that its formula had read. One test workbook took 791 MiB and now takes 180 MiB.
- **A stop signal always stops the service.** Before, it could be lost, and the service ran on.

**Known costs**

- Formulas that each read two cells above each other, in a block of cells that nothing else reads, cost about twice as much as before.
- With the SQLite 3.55.0 of the app, calls into SQLite need 3 to 7% more instructions, and writing a single row 11% more. With the Python of the app, the four kinds of work above still save 24 to 38%.
- Some workbooks need more memory. One with formulas that read long texts took 91 and 92 MiB, before 68 and 75. [The plan](service-efficiency-plan.md#known-costs) lists the smaller costs.

**Limits.** The private copy of a list job and its check have 5 seconds. For a workbook of 335 MB they took 1.1 to 4.6 s, depending on what else the Mac did, and such a job can fail. This limit is older than the plan. It is corrected, see above.

**Verification**, on an Apple M1 that other programs kept busy. [The plan](service-efficiency-plan.md#qualification) has the details.

- The whole service suite, 3,806 tests, ran with Python 3.14.10 and with the Python of the app. Four and six tests missed a time limit, and passed when repeated, one of them only the second time. Python 3.11 ran on GitHub and passed.
- All 20 desktop suites passed on this Mac. The last change came after that, and only the suite `desktop` ran again with it. On GitHub, one run of #266 ended with a crash in `python_workspace`, and another failed one test of `desktop`. #268 corrects the second. The crash most likely comes from the test, which read from an empty list. With #269 the test reports the reason instead of crashing, but why the list was empty on GitHub is not known. #269 is not part of the measured code.
- The four qualification tools stayed within their limits for memory and edits in every run that finished. One target was missed: opening the large workbook after a direct edit took 5.0 and 5.2 s, and the target is 5 s. Four full runs stopped at a time limit, all with the new code: three list jobs on the large workbook, and one check of stored results after a direct edit. Repeated in turn, both versions needed the same work for these steps, and the old code also missed the limit of the opening.
- The list job never stopped with the old code, in 11 runs. With the new code it stopped in 3 of 13. The copy and its check need the same CPU time in both, but the cause of the difference is not proven.
- The highest memory of a service was 246.9 MiB of 256, while it recovered 100,000 formulas after a kill. The old code reached 241.9 MiB in the same series.
- Windows and Linux were not measured.

## December 27, 2026 SQLite 3.55.0 in the macOS app

The macOS app has its own SQLite 3.55.0. Before, it used 3.53.1, which its Python contains. People who run from source, and the Windows and Linux packages, still use the SQLite of their Python.

- **One SQLite for the app.** The service, the CLI, Python handlers and workbook code all use it. A damaged or missing module is an error, and the app does not use the other copy.
- **Scripts that use the Python of the app** get it too, from a start file in that Python. A script that never imports `datahorizon` gets no checksum check, and one that imports `sqlite3` first loads the module before
  the check. With `python -S`, or with another `sitecustomize` earlier on the path, a script that never imports `datahorizon` gets the SQLite inside Python. The start file hides a `sitecustomize.py` in `site-packages`.
- **Staging needs two more archives**, the sources of SQLite and CPython. [The distribution document](macos-distribution.md#sqlite) has the design.

**Limits.** Subqueries nested 100 deep and chains of 99 `WITH` queries now fail in the app, also in a workbook that was saved earlier.

**Verification**, on an Apple Silicon Mac that other programs kept busy:

- The whole service suite ran once on the final runtime, in eight parts. Seven parts passed. In the other part, four tests missed a time limit. Each of them passed alone, two of them only when they were repeated.
- One test in those seven parts waited an hour for a service that did not stop, until that service was ended by hand. The service had lost its stop signal, a rare fault that is older than this change. It is corrected, see above.
- The package check passed on the installed app of a new build.
- It also passed on a local copy signed with Developer ID, all 30 binaries with the hardened runtime. The service, the CLI, a Python handler and a plain script used SQLite 3.55.0. It was built before the correction of the stop signal. That copy was not notarized and not tried on a clean Mac.

## December 27, 2026 Excel shortcuts and Open Recent

Issues #259 and #260. No change to the service or the file format.

- **Excel keys.** The commands that Excel has too now have its keys on Windows, macOS and Linux, for example `Ctrl+T` and `⌘T` for a sheet table. The [audit](excel-shortcut-audit.md) compares them one by one.
- **Keys that two commands shared.** `⌘R` and `Ctrl+R` only fill to the right. Refresh stored data is `F5` everywhere, and Replace is `Ctrl+H` or `⇧⌘H`. `Ctrl+G` goes to a cell, and
  `Shift+F3` opens the functions. Both were keys of Find on Windows and Linux.
- **New commands for keys.** Go to cell or name, next and previous sheet, start of the sheet, whole rows and columns, insert and delete rows or columns, and a submenu with six number formats. `Shift+F10` opens the menu of a cell.
- **File → Open Recent** has the five workbooks that were opened or saved last. The paths are in the settings file of the app. A file that is gone is removed with a message. Untitled workbooks are not listed.

**Limits.** Some Excel keys need features that do not exist yet, such as the last used cell, AutoSum and a Paste Special dialog. The chart keys with `Ctrl+Alt` changed later (#237).

**Verification**, on macOS with Qt 6.12.0. Two new desktop suites check both lists of keys, that no two commands share a key, the keys with a formula being edited and with a view shown, and the list of recent
workbooks. All desktop suites passed. In the real app, a sample of the keys and Open Recent were tried through the native menus. Windows, Linux and keyboards that are not US English were not tested.

## December 26, 2026 WITH queries and join checks with SQLite 3.54

With SQLite 3.54.0 and 3.54.1, every check of a join failed with "VIEWs and/or subqueries nested too deep", in the SDK, the CLI and the wizard. So did ordinary queries and views that read a `WITH` query many times.

- **Cause.** The service limits the depth of expressions to 100. These two versions also compare that limit with the number of cursors in the whole statement, as soon as it has a `WITH` query. SQLite copies
  such a query for every use, so the number grows quickly. 3.53 has no such rule, and 3.55 counts only what is really nested.
- **Correction.** Only for that error, and only in these versions, the statement is prepared again with the default limit of SQLite, 1,000. The first try has already refused expressions deeper than 100.
  The check of a join also reads each of its `WITH` queries less often, with the same answers.

**Limits.** With these two versions a statement with a `WITH` query can have at most 1,000 cursors. A join check reaches that at about 17 sources, or 8 views that each join two sources.

## December 26, 2026 queries on large workbooks

Every query, view, preview, join check and chart of a query reads a private copy of the workbook. That copy had 5 seconds, also for a workbook of 300 MB, where it often failed.
Edits that came during a copy waited for it, and failed when it took more than about two seconds.

- **The time grows with the file:** 10 seconds, and one more for each 10 MB. Waiting for a busy workbook still ends after 5 seconds, and a chart after its 30.
- **Edits do not wait for a copy.** SQLite lets go of the file after each small step. An edit, or a write by another program, ends the copy. A view then
  starts again, at most five times. A copy is used only when nothing was written from its first look at the workbook to its last step.
- **Recalculate during a query.** The query waits for the new results and starts over, instead of failing because they are still being calculated.
- **It is faster.** A source without formulas needs no search for results. A copy of 311 MB took 1.2 instead of 5.2 seconds on the test laptop.
- **The reason is shown.** When the copy takes too long, the message has the size of the file and the seconds. A busy workbook and results that could not be collected in time have messages of their own. The view tab, the SQL editor, the wizard and charts show it.
- **Python SDK.** The 90 seconds of `open_view()`, `preview_rows()` and the like start when the copy is there, unless the caller gives a `timeout`.

**Limits.** Someone who changes a workbook of more than 200 MB every second mostly gets a message instead of the rows of a view. A slower or busier computer reaches that point sooner. With 100,000 formulas in the source, a copy of 311 MB takes about
3 seconds. A single edit can take about a second while the disk is busy with a copy. [Measurements](live-views-design.md) are in section 8.

**Verification**, on Windows 11 with Python 3.14.10 and Qt 6.8.3. New service tests edit and write between the steps of a copy, compare copies with the state that was asked for
while two writers change every page, cancel each phase, and close the workbook during a copy. The rule for a finished copy was also tried with SQLite 3.31.1.
macOS, Linux and network drives were not tested.

## December 26, 2026 view wizard in the desktop

Stage 4 of [live views over sheet data](live-views-design.md) is implemented. All four stages are built.

- **The wizard.** A view is made and changed in six steps: Data, Join, Columns, Filter, Summarize and Sort. The first 100 rows and the SQL are
  always shown. The same query can be edited as SQL. New view, Query this range, Edit view and the SQL editor open it.
- **SQL that a person wrote** stays as it is until a step changes, and the user hears before what that loses. SQL that the steps cannot show is never changed. A
  new view can build on its result.
- **Joins** are suggested with a reason, and never made without the user. Keys with different names, such as `CustomerId` and `Id`, are offered as a guess. A join that repeats rows says so with the numbers, also beside the totals.
- **Being checked.** While arrays are calculated, the tab of a view says calmly that its rows are being checked, not that they are out of date.
- **Saved queries** can change on their way to a view.
- **Edits of others.** The wizard notices within about two seconds that someone changed the workbook, and reads the rows again without disturbing the user. It says
  when the view or the saved query has changed, keeps what the user made, and never replaces such a change without having said so.
- **After an independent review** these faults were corrected: naming a column could change which one the rows are sorted by; a header or a table column named `True`
  gave the word instead of values, or an error; a join of two unrelated `Id` columns was suggested; totals inside a calculation were not
  seen as totals; and hidden columns came back when data was added.

**Limits.** A total inside a calculation is edited in the step Columns, not in Summarize. When a table with a column `True` is added, a condition with the word `TRUE` has to
be written with `1`. For SQL that was opened, a name that is the same as an automatic one counts as made by DataHorizon. While someone edits a large workbook all the time, the
rows stay grey for longer, because the wizard rests between two reads. A list of values that has columns in it can only be changed in SQL. The desktop does not check that a decimal comma or another date
format was meant: numbers have a dot, and dates are ISO text. The wizard and its unsaved view are not kept when DataHorizon itself ends.

**Verification**, on Windows 11 with Python 3.14.10 and Qt 6.8.3. The new suite `view_wizard` runs against a real service. It makes a view in steps, saves it and
finds the same steps and the same text when it opens again. It loads SQL with every kind of part, reads each page again and compares the text. It keeps SQL that does not fit
byte by byte, holds answers back until newer ones are there, stops the service during a change and during the check before saving, changes, renames and deletes
what the view reads as another client, edits all the time while someone types, and uses the keyboard alone. The pages are also tested without a service, one key after another. Every step was looked at in a light and a dark theme, with large fonts, and in a window of 640 by 480.
macOS and screen readers were not tested.

**Complete run on Windows**, after all four stages, on the merged code (`db6e2ce`) from a clean build. All 29 parts of the desktop suites pass. The Python suite ran 3,646
tests, also those of the formulas. Two failed while six suites ran at the same time, because they measure time: staging 200,000 cells took 32.7 of 30 seconds, and reading five
million empty ODS cells 5.1 of 5. Alone they pass three times out of three, in about 20 and 3.5 seconds. The views did not change that code.

## December 25, 2026 service part of the view wizard

The service, REST, the SDK and the CLI offer what the wizard of [live views over sheet data](live-views-design.md) needs.

- **Steps.** SQL becomes steps and steps become SQL. SQL that does not fit is never changed, and the answer lists what does not fit.
- **Preview** of the first 100 rows, **suggestions** for a join, and **warnings** about rows that a join repeats.
- **Guesses** (added December 26, 2026). Keys with different names, such as `Orders.CustomerId` and `Customers.Id`, are suggested last and called a guess. The names
  and the values must both speak for it. The table must be called like the column, and only regular English plurals are known. On December 26 the check and the suggestions
  of a join were also corrected for saved views. They were refused before.
- **After an independent review** the guesses became stricter: a name such as `Price` or `Order` needs text, a reference has at most one guess for a table, and the values are
  compared as in the join. The answer and the wizard now say when there was no time to compare all columns. A column that cannot be read no longer hides the other suggestions.
- **Checking.** While arrays are calculated after an edit, the state of the rows of a view is `checking`, not out of date.

**Verification**, on Windows 11 with Python 3.14.10. A random test writes SQL in the way people do, reads the steps, writes
them again and compares the rows, names and types. It ran with 48,000 statements. About 37,700 were valid and 28,800 of
those fit. The committed test uses fewer, and also compares with SQLite 3.31.1. A second random test compares the numbers of the
join check with the rows that SQLite joins.

## December 25, 2026 view grid, charts and export of views

Stage 3 of [live views over sheet data](live-views-design.md) is implemented.

- **The tab of a view.** A view opens as a read-only grid beside the sheets. Rows load as they come into sight.
  It can be sorted, copied, exported and charted, and shows how many cells with errors were left empty.
- **Out of date.** The service gives each table and source a new mark when an edit can have changed its values,
  also through a formula or an array. The tab says when its rows are no longer current, names what changed, and has
  **Refresh**. Edits that cannot reach the view do not cause the note.
- **The sheet behind the tab** is safe: its menus, bars, fields and shortcuts are off, and the window sends no
  operation on cells, also no Undo.
- **Charts** can read a column of a view. They follow a column that only got another name. A chart whose view or
  column is gone says so, and the dialogs name such charts before an edit. A converted saved query passes its charts on to the view.
- **Export.** The rows of a view can be saved as CSV, XLSX and ODS from the tab, REST, the SDK and the CLI, within the
  limits of every relational export. The export of a workbook names the views and charts that it leaves out.
- **Ways to a view.** **Data > New view**, **Data > Query this range**, the context menus of cells and of sheet tabs, the workbook
  dock and the command palette.

**Limits.** An export has at most 10,000 values. A view with more than 100,000 rows cannot be shown. Sorting reads the
view again. Open tabs are not remembered when the workbook closes.

**Verification**, on Windows 11 with Python 3.14.10 and Qt 6.8.3. New service tests cover pages, sorting, the note,
charts and exports. The random test of views now also keeps rows that it read earlier: without a note they must be what the
view returns after the next step, in the same order. It compares the values of charts in the same way. The desktop
suite has 14 more tests against a real service. One sends every shortcut of the window and the keys that edit a sheet to an open
view, and checks that the workbook stays the same. Others close the tab during a slow read, hold an answer back until newer
rows are there, restart the service, and use the keyboard alone. The tab and its dialogs were looked at in a light and a dark
theme and in a narrow window. macOS was not tested. The full suites run in CI.

The review of this stage found rows that counted as current although an array had grown into cells that a formula of
the source reads. A second random test now changes arrays that no view names, and compares rows without a note
with a fresh read at every moment. New tests cover imports, large edits, jobs in batches, hidden rows, the note after a
restart, a sheet that shows a list, text typed for a chart, and a narrow window. One edit of a cell that 100,000 formulas
on another sheet read took 0.28 s with 60 sources, 1.28 s before, and 0.17 s with 3 sources, 0.25 s before.

**Keyboard on macOS.** Two tests of the keyboard failed on macOS until December 26, 2026 (CI run 51937587315, commit `8a8c644`). They had different causes.

- **The wizard was wrong.** On macOS, Return in a list of Qt edits the entry instead of activating it. So Return did nothing in the available data, in the
  steps, and in the names beside the SQL of the wizard and of the prompt. `activateOnReturn()` now does the same on every platform.
- **The view tab was right.** After a menu closes, the offscreen platform of Qt leaves no window active on macOS. With the real platform the grid keeps the
  focus. `ViewsDesktopTests::theTabWorksWithTheKeyboardAlone` now checks that the grid is still the target, and activates the window again.
- **Names of buttons.** Since Qt 6.11, a button drops the "…" of its action. The commands of the view tab keep it now.

Still open: with the default keyboard setting of macOS, Tab skips push buttons and tab bars, as in other Mac programs. In the wizard this includes the suggestions of
a join. "Keyboard navigation" in the system settings lets Tab reach them. Return in the list of comments still does not go to the cell on macOS.

## December 25, 2026 saved views and shape changes in the desktop

The desktop part of stage 2 of [live views over sheet data](live-views-design.md) is
implemented, which completes the stage.

- **The prompt.** An edit that a saved view cannot follow opens a dialog with each view, its
  problem and its fixes. Every choice is checked at once. Saving stores the edit and the fixes
  together, and one Undo takes both back, except for structured tables, whose changes still clear
  Undo. Cancel leaves the data and the views unchanged, and the
  cell shows its stored input again. This covers typing, paste, fill, clear, cut, Undo and Redo, edits
  of rows, columns, sheets, names, Excel tables, structured tables, sources and views, large
  edits that run in the background, and operation jobs, which stop and go on after the answer.
- **Match by name.** After a new export with another column order is pasted, a view can keep its
  SQL and read the columns that have its names now. One button does this for all views where it is
  possible. A view that another program broke this way is saved again with **Check and save…**.
- **Follow new names.** If an edit gives every column of a source a new name, it can be another table in
  the same place. The views ask, and one button says that the columns were only renamed.
- **The notice.** Views that follow a renamed column are named in a notice that opens them.
- **Undo.** Any edit that is too large for the Undo history asks before it clears Undo. The
  questions before structural edits say whether the edit can be undone.
- **Views in the SQL editor.** A query can be saved as a view, with its columns, warnings and stored
  SQL shown first. A saved query can become a view. Views can be opened, changed, renamed, deleted
  and restored. The schema list and the workbook dock show them, which views use a name, and what
  needs attention.
- **Sources.** A source can be given another range from the Data menu or the schema list.

Every command can be reached with the keyboard, and every state is said in words.

**Limits.** The desktop
has no command that renames a column of an Excel table. Typing over its header cell changes only the
cell. If an edit moves columns and also gives one a new name, the views that use the old name need new
SQL: there is no fix that says "this column was renamed". Views that another program broke are saved
again one by one.

**Verification**, on Windows 11 with Python 3.14.10 and Qt 6.8.3. A new suite of 24 tests drives the
window against a real service. It makes the edits of section 5.2 of the design, with Cancel, Save and one
Undo. It also covers dependent views, an outdated review, a workbook that changed meanwhile, a service that
stops, and the keyboard alone. Its test of a full history uses a service with a smaller limit, because
an ordinary edit cannot reach 16 MiB.
All 24 desktop suites ran while other programs kept the processors busy, which made them five to ten
times slower. 21 passed. In the other three, one or two tests per run exceeded a time limit, different
ones in each run, and the second part of the chart suite reached its limit of 10 minutes twice. All of
these tests pass alone. One of them, which jumps to the edge of data, fails now and then, also before
this change. The same 13 chart tests, twice, took 219 s, and 248 s with the version before. On Windows the largest suite now runs in six parts.
The new dialogs were looked at in a light and a dark theme, with long names and with 14 affected views.
macOS was not tested.

The suite has 28 tests with the later work on columns that change places. They paste a reordered export with
**Match by name** for one view and for all, with Cancel and one Undo, and an export that lost a column. They
save views again after another program moved their columns, and answer a job that stops. Only the tests that
this work affects ran on the computer. The full suites run in CI.

Eight more tests came with the review of this stage. In them the service keeps its answers back until the prompt,
its SQL editor, the dialog that saves a view or the prompt of a job is closed, stops while the user
chooses fixes, or fails to read the list of views several times. They also paste a table with other names over a source.
The use of a closed dialog does not always show in such a test, so one of them checks directly that a late
answer is dropped.

## December 25, 2026 saved views and shape changes, service part

The service part of stage 2 of [live views over sheet data](live-views-design.md) is
implemented, with REST, the SDK, the CLI and the user guide.

A query over sources, structured tables and other views can be saved as a real
SQLite view, also from a saved query. It accepts only SQL that SQLite 3.31 runs. Every
edit that changes a name or column compiles the affected views before and after the
change. A renamed column, table, source or view is followed. Any other change that a
view cannot follow is refused with a review: each view, its problem and the fixes it
can have. The edit commits together with the fixes. One Undo restores the data and the
views, now also for edits of rows, columns, sheets and names that a source reads. A view that another
program broke needs attention, and the rest of the workbook keeps working. An SQLite
view that another program changed can be restored.

A randomized test mixes edits, renames, structural edits, view changes, fixes, Undo,
Redo, reopening, changes by another program and commits that fail. After every step a
second connection reads every view. The expected rows come from the grid. A
longer run of 4,800 steps found no difference, and neither did 4,500 steps with the later rule for
renames, and 3,600 steps with new names for all columns at once. The test follows by itself what each column holds, also when columns change places, one is
lost in the same edit, or the source gets another range. Another test compares the results of views in SQLite 3.31.1 and
3.50.4.

**Limits.** Saved queries, charts, SQL changes and Python's `ctx.sql` cannot read a view.
The [design](live-views-design.md#9-delivery-stages) lists the differences from the plan,
the [interface for clients](live-views-design.md#56-interface-for-clients) and the
[measurements](live-views-design.md#8-measurements).

**Verification**, on Windows 11 with Python 3.14.10 and Qt 6.8.3. All Python test files
ran, 3,479 tests with 76 skipped, three processes at a time. For part of the run,
starting a program took seconds. 107 tests failed. Run one by one, 103 of them pass
at once. Two more pass on a later try: one with a time limit of 10 s, and one that
fails as often in the version before this change. One had found that the list of
documented operations lacked the new ones, which is fixed. One needs a real checkout
and passes there.
The desktop suites, built before this change, ran against the new service. 18 of 19
pass. The other reached its limit of 20 minutes without a failure, and its last test
passes alone. The OpenAPI schema checks were skipped because their validators are not
installed there. The SQLite 3.31.1 used for the comparison has no JSON functions, so
views that use them were not compared.

**Comparison with SQLite 3.31.** No CI job runs it. CI uses Python 3.11 and 3.13, which
have newer versions, and it would have to download an old one. Without SQLite 3.31,
`tests/test_view_portability.py` checks the views only with the present version. To run
the comparison, set `DATAHORIZON_SQLITE_331` to a Python of version 3.6 or later whose
`sqlite3.sqlite_version` is 3.31, such as Python 3.7 from Visual Studio 2019. Then run
`python -m unittest discover -s tests -p test_view_portability.py` with
`PYTHONPATH=service`. Do this after every change to `view_sql.py` and before a release.

**Review.** An independent review found that a view followed the place of a column when
columns changed places or a source got another range, and ten smaller points. They are
fixed, and the design describes the [rule for renames](live-views-design.md#52-what-each-edit-does).
Later the rule became stricter: a new column name counts as a rename only if no other column of the
source changes places in the same edit.

## December 23, 2026 sheet sources for SQL

Stage 1 of [live views over sheet data](live-views-design.md) is implemented. A
range, a defined name or a sheet table can be given a SQL name. The SQL editor,
REST, the SDK and the CLI query it, and the file holds it as a read-only SQLite
view for other programs. The first source upgrades the workbook to
[native format v18](native-format-v1.md#typed-cell-values-format-v18).

A read either gets complete values or fails with the reason, including after bulk
edits, Undo and a process that ends before recalculation. A randomized test edits
values, formulas and arrays while a second connection reads, and compares every
successful read with the grid. Another randomized test inserts, deletes and moves
rows and columns, uses Undo and Redo and reopens the file. It checks that every
column keeps its identity, its values and whether it is left out.

A review found that a failed commit could leave outdated information in memory, so
that other programs read old totals. It also found that deleting all columns of a
source made the workbook impossible to open. Both are fixed, with the smaller
findings of that review.

A second review found that one small source made edits of names, filters and sheet
tables look at every formula in the workbook. With 200,000 formulas such an edit
took 5 s and was refused. It now looks only at formulas that start above and left of
a source, and takes less than half a second. The same review led to three more
changes. A query that compiles slowly no longer holds the workbook and can be
cancelled. A source moves only the defined name that it created. Giving a name
another range repairs a source whose header row was deleted.

**Limits.** Saved queries, charts and SQL changes cannot read a source. Creating,
changing or removing a source clears Undo. The [design](live-views-design.md#9-delivery-stages) lists the
differences from the plan and the
[measurements](live-views-design.md#8-measurements). The wizard is a later stage.

**Verification**, on Windows 11 with Python 3.14.10 and Qt 6.8.3. All 251 Python
test files ran after the fixes of the second review, 3,428 tests with 73 skipped,
three files at a time. Other programs kept all processors busy. 55 files had
failures. One was a test helper that did not accept a new argument, which is
fixed. The others missed a time limit or could not start a process in time. Every
one of those tests passes when run alone, some only on a second or third try.
The 19 desktop suites passed before the review fixes,
which do not change the desktop code. The OpenAPI
schema checks were skipped because their validators are not installed there.

## December 23, 2026 hosted Linux run

[Run 51402359886](https://github.com/hybridmachine/DataHorizon/actions/runs/51402359886)
is the first hosted run to pass every Linux job. It used the new `linux`
choice for manual runs, on `3d25065`. All 16 CTest groups passed, including
`desktop`, which had failed in run 51271497301. The minimum Python suite
passed on 3.11.18. The measurement, native acceptance and installed-application
steps ran on Linux for the first time.

The environment was Ubuntu 24.04.5 x86-64 with Qt 6.8.3, Python 3.13.18 and
SQLite 3.45.1.

| Measurement | p95 | Target |
| --- | --- | --- |
| Scroll to a usable viewport | 8.3 ms | 150 ms |
| Distant jump to a usable viewport | 8.2 ms | 150 ms |
| Formula chains of 16 to 129 cells | 0.8 ms | 150 ms |

The longest event-loop gap was 29 ms against a 50 ms target. Peak service
memory was 47 MiB against 256 MiB while reading a 313 MiB workbook. Native
acceptance passed on X11 at scales 1 and 2, and the saved screenshots of the
grid and the Python workspace were inspected at scale 1, plus the grid at
scale 2.

**This does not qualify Linux.** Input was synthetic under Xvfb, the disk
cache was uncontrolled and each timing came from one run. The run used Qt 6.8.3
and an external Python, not a packaged application. Wayland, physical input,
screen readers and clean-machine installation remain unchecked. The Windows job
still fails one scheduler test, so #212 stays open.

## December 21, 2026 Python suite on Windows

The full Python suite ran on Windows 11 for the first time, with Python
3.14.10. The first run failed in 27 of the 216 files in `tests/`. After the
fixes, a run of all 243 files (3,311 tests, 65 skipped) in three parallel
lanes failed in five. Four were timing failures under load. The fifth was the sweep
defect below. All five files then passed with less load, on the final code.

Service defects found and fixed:

- A formula error, a refused query or a cancelled export could leave a cursor
  open after its connection closed. Windows then kept the file locked, so a
  closed workbook could not be moved and cleanup errors hid the real outcome.
- Stopping the service waited up to two minutes for a blocked upload and 30
  seconds for a blocked download. Windows wakes a blocked socket only when
  it is closed.
- Each table row change rescanned every earlier change in the operation. A
  10,000-row insert took 8 seconds against the five-second budget and now
  takes about 0.6. This affected every platform.
- A supplied staging directory was always refused, because Windows does not
  report POSIX permission bits.
- A starting service opened the owner markers of live services to look for
  leftovers. On Windows that brief read could make another service's query
  release fail. Live owners are now skipped by the process ID in the name.
- A Python handler that timed out before its worker had started left its
  broker thread running after the call returned.

Owner-channel macros work on Windows since #235. The user guide no longer
warns against them and its two examples run there. On Windows an upload cannot
be released while a job reads it. The service answers `JOB_CONFLICT`.

**Python worker startup remains slow on Windows.** A worker that loads the
engine took about 0.7 seconds on the idle test machine. Sixteen chained
rule rounds exceed the five-second operation budget, so the operation rolls
back with a timeout before it reaches `HOOK_RECURSION`. The product budget is
unchanged. The four tests of that limit use a longer one. Under heavy load a
single handler can exceed its two seconds.

On Windows CTest runs the suite in four parts of up to an hour each, and the
minimum Python job allows three hours. The hosted macOS run of `86ec7fb`
failed once in `exportCancelDuringDownloadWritesNoFile`. The test polled the
export by downloading it, which can block the release it waits for. It
now polls the job.

The first hosted three-platform run, of `edf5590`, failed on every platform
in test code only. Linux counted the test run's own memory against small
services, and one macOS test used an approval before it arrived. On Windows
one test file could not be imported by the split runner, and three tests
expected a zero-second budget to have expired before the clock had ticked.
These are fixed. Issue #212 records the hosted reruns.

## December 20, 2026 Windows preview

The local x64 Release build used Visual Studio 2022, Qt 6.8.3 and Python
3.14.10. The [Excel comparison](excel-interchange.md) records a live
edit and reopen in all three modes and two diagnostic fixture corrections.
Excel initially downgraded the I2 thread to a note. After correcting the
fallback author, all three modes preserved the thread and all 15 formula
anchors matched. A separate workbook retained two threads by the same
author and one reply. The Excel files remain local.

Windows installed builds now look for `python.exe` before `python3.exe`
when using external Python. This machine's `python3.exe` was a WindowsApps
alias. The CSV writer checks the target of a dangling symbolic link before
publishing a date companion. A focused Qt run passed all 11 checks,
including setup and cleanup, with real filesystem aliases.

The relocated preview passed the package smoke tests with external Python,
including the installed SDK's `inventory.double` macro under its original
two-second budget. On Windows the service now reads owner approvals from
a private duplicate of the pipe so a blocking read on standard input cannot
stall Python worker startup. All 125 focused Python tests passed, including
owner approval, macro lifecycle and rollback, managed SQL parity, attachment
handling and Excel interchange. The SQL replay and OpenAPI examples now
release their workbooks before temporary directories are removed.
The full Python suite was not run on Windows until December 21.

Windows offscreen Qt tests use the installed fonts and configured Python.
Trace review defers pending row and column presentation writes through
navigation validation. The chart panel keeps a partially selected query
when refresh temporarily disables the controls. It reads columns once per
workbook state, including after a chart change.

On Windows CTest divides the compiled desktop, Python workspace and chart
authoring test functions into three, two and two groups respectively. Each
has a separate log and view state. The desktop editor checks the formula
catalog in four batches. Chart import tests answer the review throughout
the preview wait. Individual operation deadlines remain unchanged.

All 19 native CTest groups passed across the Windows run and targeted
reruns. Comparing the compiled Qt function lists with the logs accounted
for all 479 functions in the three split suites exactly once. Those suites
had 700 passing cases excluding setup and cleanup. The existing POSIX
directory permission test skipped on Windows.

## December 19, 2026 verification

The [main build](https://github.com/hybridmachine/DataHorizon/actions/runs/50455836282)
and [documentation workflow](https://github.com/hybridmachine/DataHorizon/actions/runs/50455836208)
passed on [`1acee24`](https://github.com/hybridmachine/DataHorizon/commit/1acee24af89fd96313ba95f9c10e52101f241cf7).
See the [milestone ledger](#milestone-ledger) for current scope and
[the verification record](https://github.com/hybridmachine/DataHorizon/issues/201)
for inspected artifacts, optional skips and earlier failures. Counts below
are per run. Python totals include skips. The dated entries that follow
describe the builds tested at the time.

| Run | Result |
| --- | --- |
| [Hosted macOS Release](https://github.com/hybridmachine/DataHorizon/actions/runs/50455836282/job/155684073873) | All 17 CTest targets passed together, including the Python service suite. Qt 6.8.3 and Python 3.13.17. Both native display scales and relocated package smoke passed. |
| Local macOS Release | The source tree of `580be4e` matched `1acee24`. All 17 targets passed together with 796 Qt checks and 3,279 Python tests, including 46 optional skips. Relocated package smoke passed. |
| [Minimum Python 3.11.9](https://github.com/hybridmachine/DataHorizon/actions/runs/50455836282/job/155684073809) | Full discovery ran 3,279 tests with 37 optional skips and no failures. The nine additional local skips required PowerShell. |
| [SQLite capture](https://github.com/hybridmachine/DataHorizon/actions/runs/50455836282/job/155684073562) | The separate APSW job passed all 15 tests and compared native and TEMP capture. |

The hosted window was inactive and the installed package used external
Python. Windows and Linux desktop qualification, physical input, VoiceOver,
signed distribution and clean-machine acceptance remain open. Documentation
checks on Windows and Linux cover the guides and examples.

## M8 Managed SQL Mutations & Programmable SQL, December 17, 2026

The [managed SQL plan](managed-sql-plan.md) (`GH-194`) enables managed single-statement
SQL DML (`INSERT`, `INSERT…SELECT`, `UPDATE`, `DELETE`, `WITH` CTEs, `ON CONFLICT DO
UPDATE`/`DO NOTHING`, `INSERT`/`UPDATE OR REPLACE`, and bounded `RETURNING`) over
registered native relational tables without bumping the native format past v17 or
adding any non-stdlib runtime dependency (`0` non-stdlib imports in
`service/datahorizon/`). Change capture uses connection-local stdlib SQLite TEMP AFTER
triggers (`sql_capture.py`, `sql_mutations.py`) feeding a shared record-change
accumulator extracted in `relational_rows.py`, enforcing hard in-trigger raw limits
(10,000 raw events / 4 MiB), native semantic type validation (including canonical ISO
dates/times), `on_table_change` and workbook `table_change` bindings, session Undo/Redo,
saved-query/chart/calculation invalidation, and durable idempotent receipts.

`POST /v1/workbooks/{workbook}/sql/preview` runs read-only savepoint dry-runs returning
per-table summaries, sample diffs, and a `review_digest` (without running hooks), and
`POST /v1/workbooks/{workbook}/operations` accepts `action: "sql_execute"`, with
`CAPABILITIES["managed_sql"] = true`, `managed_sql_matrix`, Python SDK
(`sql_preview`/`sql_execute`), Managed CLI (`sql exec` with `--dry-run`, `--param`,
`--null-param`, `--file`, and structured outcome exit codes), and Qt Query Workbench
"Run as Change…" with a modal review dialog, `RETURNING` result display, and named
`SQL change (N rows)` Undo/Redo.

Two companion Python programmability upgrades landed in the same block with zero
format bump: `ctx.sql()` in the transaction broker (`hooks.py`, `macro_runtime.py`,
`engine.py`) for both bounded transactional SQL reads and managed DML inside macros and
event bindings, and sibling workbook module imports (`import <module>`) in spawned
macro/binding workers under the existing `<workbook_uuid>:<code_fingerprint>` operator
approval key without shadowing Python built-ins or the standard library.

The [300,000-row real `LocalService` qualification run](evidence/managed-sql-qualification.json)
passed on Apple Silicon macOS 26.6.2 (Python 3.14.10, SQLite 3.54.1, uncontrolled OS
caches): 20 small parameterized `sql_execute` UPDATEs measured `1.78 ms` p50 / `2.74 ms`
p95 / `4.37 ms` max with single Undo/Redo; a 10,000 scalar-field bulk UPDATE (2,500 rows
× 4 columns) completed in `70.00 ms`; a 1,000-row preview + reviewed execute took
`23.71 ms` / `27.60 ms`; cooperative REST cancellation completed in `2.87 ms` (target
`< 3,000 ms`) with complete rollback and `2.83 ms` same-handle recovery; peak service
RSS was `54.33 MiB` (target `<= 256 MiB`); all 300,000 rows, `PRAGMA integrity_check`,
and `0` `main` capture objects verified cleanly.

The [December 17 verification ledger](evidence/managed-sql-verification.txt)
records 78 passing focused Python tests, 13 Qt checks at each offscreen
scale, all 16 non-service CTest targets and a relocated macOS package smoke
test. Full Python discovery ran 3,275 tests with 3,226 passes, 46 skips and
three failures in CLI documentation and OpenAPI example checks. After
corrections, **only the documentation and service modules** were rerun.
Of 70 tests, 69 passed and one Doxygen check was skipped. The
[December 19 run](#december-19-2026-verification) supplies the full rerun.

## LibreOffice Calc checkpoint, December 15, 2026

On `3ddd94b`, the [interchange corpus](excel-fidelity-increment-8c-plan.md#calc-saves-and-reopening-exports)
includes 15 XLSX and 15 ODS saves from LibreOfficeDev 26.8.0.0.alpha0.
Both formula import modes evaluated all 124 Calc positions and matched
122 saved results. At Info!B13 in each format, Calc saved `#NAME?`
for `ISOMITTED(A5)`. DataHorizon returns `FALSE` for the supplied
reference. Values import retains the saved error. The strict XLSX
comparison still exits 1 on this difference.

The [compatibility notes](compatibility-v0.md#libreoffice-calc-interchange)
cover formula spellings, error caches, validation, conditional formatting,
links and repeated blank cells. One ODS example now stores 16 cells
instead of 180,218 and reports the inherited formatting on the blanks.
Calc reopened 32 DataHorizon exports and saved all 160 expected formula
results in the edited examples. Some results could come from caches.
Microsoft Excel and stable LibreOffice builds remain untested.

The [local regression and installation checks](evidence/calc-interchange-verification.txt)
ran 3,198 Python tests with ten skips and no failures. All 15 Release
CTest targets passed, including 781 Qt checks. Two timing checks that
exceeded their limits under concurrent load passed individually and
again in full discovery. The installed macOS preview reproduced both
scorecards, all 32 export checks and the [Supplies report](evidence/supplies-installed.json).
It still uses a separately installed Python 3.14.

## Morning checkpoint, December 15, 2026

The local macOS preview at `436c33a` passed the [relocated installation
checks](evidence/supplies-installed.json) using a separate Python 3.14
installation. The [Supplies walkthrough](evidence/workbook-export-review.txt)
covered first Save, a filtered CSV, reviewed XLSX and ODS files, charts
and recalculation after reopen. The [CSV checks](evidence/csv-companion-verification.txt)
also restored 10,000 timestamps from the installed application.

The [array work](excel-fidelity-increment-8b-plan.md) supports dynamic
XLSX imports and protected fixed ranges in the grid and managed clients.
The first fixed range upgrades its workbook to native v17. The
[formula scorecard](evidence/excel-fidelity-formulas.json) evaluated
118 of 120 cases across generated fixtures. INFO and an external
reference remain open. Vendor-saved workbooks are still needed.

The last full run before the final Supplies and CSV changes ran 3,168
Python tests with ten skips and passed all 15 other CTest targets.
On that revision, 157 focused tests passed together. The Calc checkpoint
above includes the subsequent full regression on the combined code.
Windows, Linux, physical interaction, accessibility,
clean installation and release signing remain open.

## M4 name collisions and table formulas, December 15, 2026

Adding sheets and renaming tables now [preserve name bindings](compatibility-v0.md#keeping-names-distinct-during-edits-and-imports)
when a generated name would collide with a sheet-local name or a
LET or LAMBDA binding. A table rename that changed 17 to 20 now
preserves 17. Table renames and sheet duplication maintain structured
references in calculated and totals formulas. Oversized replacements
roll back. The [local checks](evidence/worksheet-name-transfer-verification.txt)
ran 196 tests with three skips and 30 more under Python 3.12.

Calculated columns and totals also maintain A1 references across
sheet renames, axis edits, moves and sheet deletion. The receipt and
Issues dock identify tables with newly broken references. The final
focused service run covered 319 tests with eight skips. The Qt warning
passed at two offscreen scales.

Same-sheet Cut now [moves fixed name targets](editing-lists-next-ten.md#defined-names-during-cut)
in the transaction with their cells. The [original case](evidence/worksheet-name-transfer-verification.txt)
now keeps all three results at 14. A partial named range blocks the
move. Name-based Python rules see changed inputs in both locations.
Undo and Redo also retain expression changes made during a table rename.
The [checks](evidence/named-move-verification.txt) cover 1,024 names,
rollback at the history limit, hooks and the Qt clipboard at two scales.

Both whole-workbook writers now [preserve fixed references and relative
origins](compatibility-v0.md#defined-expression-origins-in-xlsx-and-ods)
where representable. The streaming ODS writer also accepts expression
names containing cell references. In the four-name example, XLSX
round-trips all four results. ODS retains three and reports that the
caller-dependent name uses the first sheet. Its result changes from
46 to 14. The [verification record](evidence/named-move-verification.txt)
includes 219 focused tests with five skips and 58 passing on Python
3.12. Full discovery **before the exporter changes** ran 3,046 tests,
with 43 skips and one timing failure. Staging 200,000 cells took 33.924
seconds against a 30-second target and passed in isolation in 15.759
seconds. Investigate the variation before claiming that budget.

Ordinary and confirmed large edits now [reject unsafe changes](initial-contracts.md)
to defined expressions. A row insert on the middle sheet of a 3D sum
previously changed 21 to 17 silently. The operation now rolls back and
identifies the name, including spans with sheet IDs. A 1,024-name insert
fell from 2.964 to 0.044 seconds in one local comparison. The
[structural checks](evidence/structural-name-verification.txt) ran 276
tests with three skips, including a 10,002-coordinate REST rollback.

## Import staging and M5 lists, December 15, 2026

Repeated flat styles on explicitly typed imports now reuse a bounded
per-batch cache. The [200,000-cell check](evidence/staging-sort-verification.txt)
fell from 14.128 seconds to 6.439–6.485 seconds in local probes with the
same digest and under 5.45 MiB traced growth. The original timing and
memory gates are unchanged. Python 3.12 passed 83 focused tests.
Full Python 3.14 discovery through this change ran 3,063 tests with
44 skips and no failures, including the staging check.

Ordinary lists and paged read jobs share [sorting rules](m3-m5-next-ten.md).
The 100,000-cell mixed-type job matched all 42,105 expected rows. Stored
errors sort by code. Formula failures in criteria now return a calculation
error across record reads, copies and exports. Hidden keys count toward
the job's 64 MiB logical spool budget.

Filtered record exports now remap nested references and refuse excluded
targets, dynamic references and partial spills in formula mode. The
[original example](evidence/staging-sort-verification.txt) would have
returned 8 instead of 2. Values mode preserves 2. Focused checks ran
360 tests with seven skips and five Qt flows at two offscreen scales.

The [M5 capacity check](evidence/m5-stored-results-qualification.json)
now tests stored results. Editing one input invalidated one of 1,000
results. The service sorted 100,000 rows in 3.76 seconds and verified
all 20,000 edits after cancellation and resume, with peak RSS of
74.22 MiB. The [opening recheck](evidence/m5-list-large-open.json)
completed 20 fresh opens with p95 of 1.32 seconds through first read.
OS caches were uncontrolled.

## M5 and M6 direct SQLite inputs, December 15, 2026

A lowercase error literal entered externally as automatic input now
sorts and filters like its displayed error code in ordinary lists and
read jobs. Text with the same spelling stays Text. Read-only inspection
flags extended cell styles stored under a pre-v11 format. Both checks
preserve the original inputs. The [focused run](evidence/staging-sort-verification.txt)
passed all 184 tests.

Shutdown now [drains recovery inspections](initial-contracts.md#persistence-and-outcomes)
including requests waiting for the same path. Interrupted native copies
preserve any destination for inspection. The [verification record](evidence/service-open-shutdown-verification.txt)
covers 231 service tests, five lifecycle repetitions, Python 3.12 and
Qt at two offscreen scales. Filesystem waits remain cooperative.

Native snapshots are available through the [CLI and SDK](initial-contracts.md#persistence-and-outcomes).
First Save now checks the destination and committed outcome before
switching workbooks. A lost reply keeps the recovery file open.
The [checks](evidence/native-copy-clients-verification.txt) cover a
v17 fixed array, independent edits, lost replies and existing paths.
Focused service and documentation checks ran 333 tests with 15 skips.
Qt passed 13 checks at each of two offscreen scales.

Full discovery through `9aa87da` ran 3,091 tests with 44 skips and no
failures. All 15 remaining CTest targets passed, including 678 Qt checks.
Python 3.12 passed 95 targeted checks and all eight skipped XLSX reader
checks. Two fixture leaks were fixed and their 72 tests rerun.

The [relocated macOS preview](evidence/native-copy-installed.json) passed
SDK and CLI copy, inspection and reopen with a separately installed
Python 3.14. Both [desktop smoke modes](development.md) now explain
detected startup failures. With Python 3.9 on PATH the original check
timed out silently. The updated check returned 4 in 1.49 seconds with
the runtime requirement. Targeted startup and recovery checks passed
at both offscreen scales. Bundled and clean-machine checks remain open
for this revision.

New workbooks and snapshots now [protect SQLite recovery files](initial-contracts.md#persistence-and-outcomes).
The original commands could erase an existing journal or WAL and
report success. A [process-exit test](evidence/native-copy-clients-verification.txt)
recovered an external commit present only in the preserved WAL.
The final run covered 239 tests with ten skips, 51 passes on Python
3.12 and 14 Qt checks per scale. The engine cannot prevent another
process changing directory entries after its checks.

The desktop, CLI and workbook SDK also [protect export destinations](initial-contracts.md#managed-export-destinations).
An original probe published six bytes to each SQLite companion name.
Checks now cover aliases and overwrite, including changes during
review or staging. The [export verification](evidence/export-destinations-verification.txt)
ran 161 Python tests with one skip, 62 passes on Python 3.12 including
that skip, and 23 Qt passes at each offscreen scale.

A CLI export now [retains the completed file receipt](initial-contracts.md#managed-export-destinations)
when the report file, standard output or a later query release fails.
Closing the output pipe previously caused exit 120 and reported a
rejected export even with a complete file. All seven new tests passed
and Python 3.12 passed 68 checks.

The Python writers now verify temporary file ownership before publishing
and cleaning up. They preserve a confirmed receipt if removal of a
temporary hard link fails. A reused name after replacement stays intact.
The [relocated app](evidence/export-destinations-installed.json) checked
XLSX and ODS digests and a failed report on macOS. Python 3.14 discovery
ran 3,117 tests with 44 skips and no failures. All 15 other CTest targets
passed, including 682 Qt checks. Python 3.12 passed 99 focused tests
and all eight optional XLSX reader checks.

## M6 import and export lifetime, December 15, 2026

Apply now [reserves a completed review](initial-contracts.md#staged-import-lifetime)
across expiry, file sweeps and competing requests. Cancellation by
operation ID rolls back and preserves the review. A committed stage
cannot be applied again even after cleanup fails. Replaying a receipt
leaves a newly reused ID intact. The [verification record](evidence/import-stage-lifetime-verification.txt)
covers shutdown, recovery and post-commit failures. Python 3.14 ran
205 tests with six skips and Python 3.12 ran 145 with 14 skips.
Qt passed 23 tests at each of two offscreen scales.

[Active downloads and uploads](initial-contracts.md#active-file-transfers)
now survive sweeps. Release and cancellation refuse a busy export.
Shutdown interrupts stalled transfers and drains file handles before
cleanup. The loopback CLI and SDK shared an open workbook over five
exports, and the CLI cancelled a staged SDK write by operation ID.
Python 3.12 ran 127 checks with one skip.

Through `940467c`, Python 3.14 discovery ran 3,134 tests with 44
skips and no failures. All 15 remaining CTest targets passed, including
682 Qt checks.

The [upload receipt](initial-contracts.md#active-file-transfers) now
protects preparation and cleanup. Reusing an ID previously changed a
queued review from 49 cells to a different 100 cells. That case now
returns `STALE_PLAN`. The SDK, CLI and desktop pass the digest on both
requests. Python 3.14 ran 162 focused tests with five skips. Python
3.12 ran 55 with one skip. Qt passed 29 checks per scale and the rebuilt
macOS preview passed both smoke modes.

The desktop now retains an unresolved import across a service session
change. A [held commit reply](evidence/import-session-verification.txt)
previously produced a false cancellation message. The recovery record
survived a failed lookup and the next lookup restored three sheets
without a second import. Qt passed 21 checks at both offscreen scales.

Review and Apply now [check the whole destination](initial-contracts.md#whole-workbook-import-destination).
Five original cases silently lost data, including a tab color, frozen
rows and extra blank sheets. All five now roll back. The desktop also
detects the last cell in the grid after reopening. A direct SQLite
edit invalidated a review and the same stage then added 49 cells
without removing the edit. Python 3.14 ran 121 checks and Python 3.12
ran 109, each with four skips. Qt passed 29 checks per scale. Both
offscreen macOS preview smoke modes passed.

Through `ed5d72d`, Python 3.14 discovery ran 3,146 tests with 44
skips and no failures. The other 15 CTest targets passed, including
693 Qt checks.

The [HTTP checks](evidence/import-http-verification.txt) now cover
oversized lengths and wrong transfer methods. The local API explorer
can upload binary files and save exports. The headless Chromium check
selected all 98 resources and verified both formats by digest. The
project's optional validators identified two invalid references to
a null type in the table style schemas. The OpenAPI 3.0.3 document
and 34 focused contract checks now pass.

The [report cap](evidence/import-http-verification.txt) now preserves severity
and lower bounds through merging, CLI and desktop display. A case that
reported exactly 65,543 omissions now shows three conversions, four
unevaluable formulas and at least 65,536 omissions. Python 3.14 ran
202 focused checks and both skips subsequently passed with independent
readers. Python 3.12 passed 98 checks. Qt passed 22 checks per scale.

[One-sheet imports](evidence/selection-import-verification.txt) now keep
links, comments and rich text in the managed edit. The desktop and SDK
check the same five files at D3, including two with no stored inputs.
Receipts count net attachment changes. A service session change dismisses
the inline review and stops preparation in the old session.

The [one-sheet review](evidence/selection-import-review.png) now groups
conversions just like whole-workbook review. An empty sheet disables
Apply. Return cancels by default. All 39 focused Qt checks passed at
both scales, along with both macOS preview smoke modes.

The [capacity recheck](evidence/interchange-capacity-recheck.txt)
reproduced all nine historical verdicts. The 500,000-cell ODS determined
both byte limits. The million-cell ODS still qualified only without
long text. New checks reject incomplete measurements, protect adjacent
files during cleanup and sample current RSS during export.

The [held transfer checks](evidence/selection-import-verification.txt)
found Cancel could release a different upload before the PUT receipt
arrived. Cleanup now requires a verified digest. Two picker tests still
expected the old Yes button and failed in the first desktop run. Both
passed after switching to Apply. The focused scale 2 run passed 22 tests.

At the [48 MiB packed limit](evidence/interchange-capacity-recheck.txt),
both Python runtimes verified all 1,674 XLSX and 1,672 ODS inputs after
import, export and a second import. At one byte over and at 64 MiB the
SDK refused upload and the local service returned `LIMIT`.

The [local regression run](evidence/selection-import-verification.txt)
covered 3,158 Python tests with ten skips for Doxygen and PowerShell.
Fourteen of the 15 native CTest targets passed on the first run. After
the picker fix the rebuilt desktop target passed all 328 cases on its
own. Across those runs 707 Qt cases passed. The new capacity checks
ran separately on Python 3.12 and 3.14.

The [transfer session tests](evidence/import-session-verification.txt)
reproduced five requests or cleanup sequences that could reach a
replacement service. Polling, release retries and modal progress updates
now stop when the session changes. All 38 focused Qt checks passed at
both scales.

[Workbook handle checks](evidence/import-session-verification.txt)
now cover session changes during Open, switching read-only mode and
final release. The desktop stops waiting without sending the old handle
to the replacement service. All 51 focused checks passed at both scales.
REST and SDK tests also confirmed that a conflicting operation ID preserves
the original receipt and leaves the unapplied stage available.

Changing sessions during a [bounded export](initial-contracts.md#managed-export-destinations)
now ends the read or dismisses the confirmation. The [five reproductions](evidence/import-session-verification.txt)
previously left Export disabled or let a stale review overwrite a file.
All 27 focused Qt checks passed at both scales.

The [regression checkpoint](evidence/import-session-verification.txt)
ran 3,162 Python tests with ten skips and no failures. All 15 native
CTest targets passed, including 727 Qt checks. The subsequent native
copy and ODS changes were checked separately.

First Save and Save a copy now [stop on a session change](initial-contracts.md#persistence-and-outcomes).
If the service already received the request, the desktop identifies the
unconfirmed copy and retains the source. Read-only inspection also ends
without losing a draft. All [31 focused checks](evidence/native-copy-clients-verification.txt)
passed at both Qt scales.

A [streamed ODS reimport](evidence/workbook-export-review.txt) kept
only the number when the sole formula was untranslatable. The scope
report now states that no cell formulas were written. The omission
entry identifies the affected cell. Python 3.14 passed 128 checks
and Python 3.12 passed 84.

The desktop now [reviews whole-workbook formula exports](initial-contracts.md#managed-export-destinations)
before replacing a file. The verified local copy survives release of
the server job while the user reviews omissions and sample locations.
All [30 Qt checks](evidence/workbook-export-review.txt) passed at both
offscreen scales.

The desktop and SDK now reject [inconsistent export receipts](evidence/workbook-export-review.txt)
before download. Missing report data previously caused SDK failures
after publication. The final progress callback also participates in job
cleanup. Python passed 87 checks and Qt passed 40 at each scale.

The [scope checks](evidence/workbook-export-review.txt) now distinguish
values from formula export. The ODS report counts unmaintained formulas
preserved verbatim. The API documents omissions and provides consistent
example reports. All 135 focused Python checks passed.

Table and query exports now end their wait when the service changes.
They share session handling with workbook and declared-record exports.
The [interruption checks](evidence/workbook-export-review.txt) passed
at both scales, including a final state reply held across a reconnect.
Python 3.12 passed 122 focused checks.

The [installed Supplies walkthrough](evidence/supplies-installed.json)
now runs in the relocation smoke test. The SDK reopened the native copy,
checked six typed CSV numbers and recovered all four formulas and the
chart in XLSX and ODS. Editing either import changed the total to 23.00
and the chart to 2, 8, 3. The original stayed at 20.50. The [file checks](evidence/workbook-export-review.txt)
include independent readers and the ODS cache warnings.

The [desktop walkthrough](evidence/workbook-export-review.txt) now
connects the filtered CSV, chart title, first Save, XLSX and ODS
reviews and edits after reopen. Both charts rendered again with
the new quantity. All 23 focused checks passed at both offscreen
scales. The preceding regression run covered 3,168 Python tests with
ten skips and all 15 other CTest targets, including 754 Qt checks.

Reconnecting now closes CSV, TSV and TXT import options before preview.
The [session tests](evidence/import-session-verification.txt) previously
left all three dialogs open. All 17 checks passed at both Qt scales
and the rebuilt application passed both smoke modes.

Selection and filtered CSV now carry [separate digests](initial-contracts.md#managed-export-destinations)
for the CSV and the date/time companion. The desktop and SDK reject
inconsistent responses before writing. All [14 altered responses](evidence/csv-companion-verification.txt)
previously replaced existing files. The desktop also stops on an empty
companion, refuses dangling CSV links for paired exports and names the
saved companion if CSV publication fails. Qt passed 51 checks per scale.
Python 3.14 passed 210 checks and Python 3.12 ran 199 with one skip.

**Remaining checks** — Check companion publication on Windows and Linux, particularly
permission changes between the two commits. The pair is not atomic.

## M3 XLSX formula transfer, December 15, 2026

Both XLSX readers and writers now translate [LET and LAMBDA parameters](compatibility-v0.md#let-and-lambda-in-xlsx)
in their lexical scope. They also handle single-cell dynamic metadata
on LAMBDA, REDUCE, SWITCH and XLOOKUP. The [XlsxWriter example](excel-fidelity-increment-8c-plan.md#xlsxwriter-parameters-and-single-cell-arrays)
keeps all twelve formulas through mixed import and recalculation.
Qt shows editable native formulas. The [checks](evidence/xlsx-lexical-verification.txt)
include the formula bar and Undo at two offscreen scales.

Full service discovery through this M3 change and M2 lifecycle work
ran 3,023 tests in 692.693 s with 43 skips and no failures.

## M2 service shutdown during open, December 15, 2026

An HTTP open could own a calculation thread and private SQLite store
before its handle appeared in the registry. Shutdown returned while
that open still held the resources. The service now waits for pending
reservations and rejects late publication. The [lifecycle tests](../../tests/test_service_open_lifecycle.py)
also cover shutdown before worker startup and retry after an index
read failure. The [shutdown contract](initial-contracts.md#persistence-and-outcomes)
and [verification record](evidence/service-open-shutdown-verification.txt)
cover the race and the remaining filesystem wait limitation.

The HTTP service also releases a new handle if it detects failure
writing the open response. Lost edit responses still permit receipt
lookup on the original handle. A successful socket write followed by
client loss remains undetectable. Handle expiry or an explicit client
acknowledgement would require a separate contract.

The final service changes passed 28 focused checks on Python 3.14 and
six lifecycle cases on Python 3.12. The desktop passed 17 offscreen
startup, close and handle-release checks.

## Excel fidelity 8c — Formula evaluation, December 15, 2026

The [formula scorecard](evidence/excel-fidelity-formulas.json) measures
source formulas after managed workbook import. In both formulas and mixed
modes, 118 of 120 positions evaluated and 100 of 101 source caches matched.
An external reference and INFO remain unsupported. The [four new examples](excel-fidelity-increment-8c-plan.md)
exercise 49 existing functions through edits, history, export and reimport.
Generated files leave Excel and LibreOffice comparisons open.

### Opening and first viewport

The service now builds the dependency index during verified writable
open. Clean read-only tiles can use stored results without loading it.
On the million-cell [baseline](evidence/excel-fidelity-8c-capacity.json)
and [repeat run](evidence/calculation-warm-open.json), median open
increased from 2.183 to 2.545 s while the first cached tile fell from
495 to 6 ms. The median sum of both requests fell from 2.681 to 2.551 s.
The first two edits still took 3 and 2 ms to acknowledge. Peak service
memory across the workloads was 238.53 MiB. These [local checks](evidence/calculation-warm-open-verification.txt)
use warm or uncontrolled OS caches on one Mac.

Full service discovery for 8c and first-viewport changes ran 2,998
tests in 707.074 s with 42 skips and no failures. The two additional
ODS temporal checks and multi-workbook smoke test passed separately.

The [M1 multi-workbook check](qualification-next-five.md#multiple-open-formula-workbooks-december-15-2026)
found a peak of 394.44 MiB with eight writable workbooks containing
100,003 formulas each. Sharing sparse lookup buckets and repeated
reference offsets [reduced the peak](evidence/calculation-compact-index-verification.txt)
to 242.14 MiB. The read-only run used 73.47 MiB. The [scale rerun](evidence/calculation-compact-index.json)
passed first-edit, recovery, direct-edit and overflow checks.

The [background scan](evidence/calculation-scan-verification.txt) now
checks 1,024 inputs at a time in SQLite and returns only missing formula
coordinates. It can check 16 clean pages per connection. For the seven
additional writable workbooks, median open fell from 3.879 to 2.622 s.
The [million-cell checks](evidence/calculation-bounded-scan.json)
passed with a median first viewport of 9 ms and edit acknowledgements
of 3 and 2 ms. The peak of 223.09 MiB during recovery is separate
from the eight-workbook peak of 241.69 MiB.
Full discovery with the compact index, scan and opening checks ran
3,009 tests in 792.478 s with 42 skips and no failures. It started
before the two M2 service changes above.

The [native opening benchmark](native-opening-performance.md#december-15-2026-recheck)
now copies its 270,000-row fixture without reading the whole file into
Python. All 15 opens passed, with 55.92 MiB peak driver RSS. This is
separate from the service measurement and leaves OS-cold checks open.

The [production pane benchmark](grid-frozen-row-experiment.md#production-panes-december-15-2026)
used two frozen rows and columns at offscreen scales 1 and 2. Across
100 moves per scale, p95 to current painted panes was 44.96 and 58.25 ms.
The frozen editor, dependent formulas, Undo and Redo passed at both scales.
Physical interaction and accessibility remain open.

## Excel fidelity 8b — Dynamic and fixed arrays, December 15, 2026

The [first local blocks](excel-fidelity-increment-8b-plan.md) handle supported
XLSX dynamic formulas, including cached spill cells, implicit intersection
and spill references. The new [generated example](../../tests/fixtures/corpus/dynamic-arrays.xlsx)
intentionally contains stale cached values. Managed reads after edits, Undo,
Redo and streamed export with reimport are covered by service tests.
Calculation version 11 adds computed array arguments such as
`FILTER(A1:B3,B1:B3>10)` without changing the native schema.

The [local measurements](evidence/excel-fidelity-8b-dynamic.json) include
a 65,536-cell spill and rejection of a 65,537-cell extent. See the
[compatibility limits](compatibility-v0.md#dynamic-arrays-in-xlsx)
and [verification record](evidence/excel-fidelity-8b-verification.txt).

The first managed fixed array upgrades a workbook to [native v17](excel-fidelity-increment-8b-design.md#local-v17-native-catalog).
REST, OpenAPI, the SDK and managed CLI support whole-array set and delete.
Reads report ownership even for a selection that contains only children.
Tests cover protected edits, hooks, structure, recovery and direct refresh.
At the 262,144-coordinate limit, the [local service measurements](evidence/excel-fidelity-8b-fixed.json)
peaked at 196 MiB after a worker lifetime fix. Bounded workbook imports
and the [v9 review stage](excel-fidelity-increment-8b-design.md#reviewed-import)
now validate and install fixed arrays.
Both XLSX and ODS workbook readers and writers now carry supported fixed
arrays through review, edits and reimport. In the legacy sample, C1:C3
recalculates to 2, 12 and 30. Only the what-if table retains a warning in
formulas and mixed modes. The [transfer measurements](evidence/excel-fidelity-8b-transfers.json)
cover 65,536 cells per format with explicit XLSX and repeated ODS caches.
The [Qt editor](../user/content/guide/spreadsheets/formulas-and-calculation.md#fixed-arrays)
now supports keyboard entry, whole-array selection, editing and clearing.
[Local regression qualification](excel-fidelity-increment-8b-plan.md#f--qualification)
covered 2,978 service tests with 41 skips and no failures on rerun.
All 15 desktop targets passed across the initial run and workspace
rerun. Two test fixes addressed pending results and the workspace CLI
interpreter. Vendor-saved files and cross-platform qualification remain open.

## Excel Fidelity Increment 7 — Conditional formatting, December 13, 2026

The [local implementation](excel-fidelity-increment-7-plan.md) adds [native v16](native-format-v1.md#conditional-formatting-format-v16)
rule catalogs, service evaluation, managed REST, OpenAPI, SDK and CLI operations,
XLSX and ODS transfer and a [Qt rule manager](../user/content/guide/spreadsheets/conditional-formatting.md).
New files start at v9. The first saved conditional rule upgrades the file.
The previous two omissions from `conditional-formatting.xlsx` now work in
all three modes. Stage v8 protects rule order and rejects earlier stages.

The [capacity run](evidence/excel-fidelity-7-capacity.json) measured a 61 ms
cold and 2 ms warm viewport for a dense 10,000-cell scale. At 100,000 cells
the service explicitly reported its scan limit. See the
[compatibility contract](compatibility-v0.md#conditional-formatting-in-native-format-16)
and [verification record](evidence/excel-fidelity-7-verification.txt) for
tested behavior, limitations and remaining qualification. Local macOS
measurements do not establish release readiness on other platforms.

## Excel Fidelity Increment 6 — Data validation, December 12, 2026

The v15 engine, enforcement, history and reference maintenance merged in
[6A](https://github.com/hybridmachine/DataHorizon/pull/188).
[6B](https://github.com/hybridmachine/DataHorizon/pull/189) added REST,
OpenAPI, SDK and managed CLI support. [6C–6E](https://github.com/hybridmachine/DataHorizon/pull/190)
merged as `477c428`. The [reviewed plan](excel-fidelity-increment-6-plan.md)
tracks the remaining qualification work.

- **6C** carries [v15 rules](native-format-v1.md#data-validation-format-v15)
  through bounded and streamed XLSX/ODS transfers, including x14 expressions
  and repeated ODS blank cells. Stage v7 protects reviewed rules in the digest.
  Selection interchange reports omissions. The four validation fixtures are
  clean in all three [corpus modes](evidence/excel-fidelity-scorecard.json).
- **6D** adds Data Validation, dropdowns, prompts, warning and stop feedback,
  invalid-cell circles and native copy/paste. The service translates clipped
  rules and rejects unsafe reference shifts. See the
  [user guide](../user/content/guide/spreadsheets/data-validation.md).
- **6E** includes [capacity results](evidence/excel-fidelity-6-capacity.json),
  [verification and limitations](evidence/excel-fidelity-6-verification.txt)
  and [compatibility notes](compatibility-v0.md#data-validation-in-native-format-15).
  All 14 macOS desktop checks and the service CTest passed across reruns.
  The isolated audit peaked at 1.293 s per page. A concurrent run reached
  2.013 s. The [six follow-up runs](evidence/excel-fidelity-6-audit-followup.json)
  with a response-time reserve all passed the two-second target. The
  maximum was 1.752 s in isolation and 1.754 s under competing suites.
  Qualification remains local to the macOS development preview. Windows,
  Linux, physical accessibility testing and Excel- or LibreOffice-saved
  validation workbooks remain outside this evidence.

## Excel Fidelity Increment 5 (Cell Attachments, Native Format v14) — December 10, 2026

Increment 5 ([plan & approved design rulings](excel-fidelity-increment-5-plan.md),
[native format v14 spec](native-format-v1.md#cell-attachments-format-v14),
[capacity, 100k-catalog & 1M-structure evidence](evidence/excel-fidelity-5-capacity.json),
[corpus scorecard](evidence/excel-fidelity-scorecard.json),
[verification ledger](evidence/excel-fidelity-5-verification.txt)) landed across
five sequentially reviewed local stacked branches (`excel-fidelity-5a-attachments-engine`
through `excel-fidelity-5e-attachments-qualification`, off `main` at `c166207`):

- **Native format v14 cell attachments engine, DDL, Undo & structural maintenance (5A, `a0f1fd7`):**
  Added plain SQLite `dh_cell_attachments(sheet_id, row, col, kind, payload)` (`WITHOUT ROWID`,
  `ON DELETE CASCADE`, `CHECK` constraints, zero triggers/virtual tables/secondary indexes/callbacks)
  with transactional `v1–v13 → v14` auto-upgrade (`Workbook.ensure_v14()`, never downgraded on Undo),
  strict `< v14` schema gating (`409 SCHEMA_CHANGED`), and single-pass opening/recovery validation
  (`64 KiB`/row, `65,536`/sheet, `100,000`/workbook, `32 MiB` total). Implemented `hyperlink`
  (`url`, `mailto`, internal `location` with automatic rename/structural rewriting, stored-only `file`/UNC,
  unsafe URI scheme rejection), unified `comment` threads (`resolved`, `1..100` UUID-keyed entries),
  and `rich_text` (`1..512` sorted non-overlapping `[start, end)` v11 character font runs; direct-SQLite
  out-of-range clamping without silent repair). Wired sparse `/range` delivery (including blank cells
  carrying attachments and bounded `preview=True` summaries), atomic `dh_attachment` Undo/Redo, the full
  edit/paste/cut/fill/clear/replace_all/merge/sort matrix, bounded + 1M-cell `large_structure.py`
  maintenance, and zero `dh_calc_*` invalidation (`CALCULATION_VERSION` stays `10`).
- **REST, OpenAPI v14, Python SDK & Managed CLI (5B, `48de0b6`):**
  Added `service/datahorizon/attachments_api.py`, `POST /v1/workbooks/{id}/attachments` (cursor-paginated
  filtering by sheet, kind, range, and resolved state), all 8 attachment operations (`hyperlink_set`,
  `hyperlink_delete`, `comment_add`, `comment_edit`, `comment_delete`, `comment_resolve`, `rich_text_set`,
  `rich_text_clear`), updated `CAPABILITIES` (`format_version: 14`), extended `WorkbookClient` (9 SDK
  methods + `read(preview=...)`) and Managed CLI (9 subcommands), and updated `tools/build_docs.py`.
- **XLSX & ODS interchange (`ImportStage` v6) & selection scope (5C, `cf48d1e`):**
  Added `service/datahorizon/xlsx_attachments.py` (hyperlinks + `.rels`, legacy `xl/comments*.xml` +
  minimal VML + Excel 365 `xl/threadedComments/` + `xl/persons/person.xml` with `[Threaded comment]`
  fallback deduplication, `<si>`/`<is>` rich-text runs via `xlsx_colors.ColorResolver`, DoS/zip-bomb
  bounds, per-sheet streaming flush) and `service/datahorizon/ods_attachments.py` (`<text:a>`,
  `<office:annotation>`, `<text:span>` text styles, ODF internal anchor translation); bumped
  `import_stage.py` to `VERSION = 6` (`attachments` table + `strings.runs` for $O(1)$-RAM streaming
  shared strings); wired bounded, streaming, and selection-scope import/export and `add_sheets` internal
  hyperlink rewriting across `interchange.py`, `xlsx_stream.py`, `ods.py`, `ods_stream.py`, and
  `engine.py`. Confirmed phonetic guides (`rPh`/`ph`) remain an explicit non-goal (`omitted`).
- **Qt desktop rendering, hyperlink safety, Comments panel & authoring (5D, `5554471`):**
  Added `desktop/cellattachments.{h,cpp}` (`HyperlinkDialog`, `CommentsPanel` dock with sheet listing,
  active-cell thread CRUD, resolve/filter, jump-to-cell, and external link confirmation + `file`/UNC
  safety notice); extended `desktop/cellpaint.{h,cpp}` (`QTextLayout` rich-text runs incl. UTF-16
  surrogates, double underline, superscript/subscript, hyperlink blue+underline defaults, and 6 px
  comment corner triangles across body & `FrozenPanes`) and `desktop/sheetmodel.cpp` (escaped tooltips
  & accessibility); wired Ctrl/Cmd+Click, viewport cell context menus, **Insert → Link…** (`Ctrl/Cmd+K`),
  **Insert → Comment** (`Shift+F2`), **View → Comments**, projected-view navigation/sync, and the
  rich-text edit confirmation guard into `desktop/mainwindow.{h,cpp}` and `desktop/commandband.cpp`;
  added `attachments_desktop` Qt Test suite (`tests/test_attachments_desktop.cpp`).
- **Qualification, benchmarks, corpus scorecard & docs (5E):**
  Added `tests/qualify_attachments.py`, `tests/test_attachments_qualification.py`,
  `tests/fixtures/corpus/attachments-rich-threaded.xlsx`, and `tests/fixtures/corpus/attachments.ods`;
  regenerated `excel-fidelity-scorecard.json` (`20` clean in `formulas`/`mixed`, `19` clean in `values`,
  `0` `known_unreported` across all `29` corpus files; `hyperlink-comment.xlsx` moved to `clean`);
  updated `native-format-v1.md`, `compatibility-v0.md`, `excel-spec-coverage.md`, `docs/design/README.md`,
  and verification evidence.

Measured end-to-end through `LocalService` on Apple Silicon (macOS 26.6.2, Python
3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache):
- **Max-bounds attachment catalog (`100,000` attachments across 3 sheets, `65,536` on Sheet1, `19.65 MB`):**
  open `1.378 s` median (max `1.395 s`, ≤ `5.0 s`), viewport read `3 ms` median (max `4 ms`, ≤ `150 ms`),
  peak RSS `46.08 MiB` (≤ `256 MiB`).
- **50,000 attached cells XLSX streaming round-trip (`16,667` hyperlinks, `16,667` comments, `16,666` rich text):**
  open `0.767 s`, XLSX streaming export `1.662 s`, staged-apply re-import `3.961 s`, total `5.623 s`
  (≤ `300 s`), `0` re-import report entries, peak RSS `134.94 MiB` (≤ `256 MiB`).
- **1,000,000-cell sheet (`50,000 × 20`) with attachments & internal `location` hyperlinks under `large_structure.py`:**
  `rows_insert` `8.079 s`, `rows_delete` `7.916 s`, peak RSS `62.14 MiB` (≤ `256 MiB`), exact shifted
  coordinates & rewritten internal targets verified.
- **Direct SQLite coherence, zero calc invalidation, `SIGKILL` crash safety, and XLSX/ODS full round-trip:**
  all passed (zero `calculation_generation` bump or `dh_calc_*` modification on attachment-only edits;
  direct-SQLite rich-text clamping with zero silent repair; v13 + `dh_cell_attachments` rejected with
  `409 SCHEMA_CHANGED`; `SIGKILL` reopen `0.008 s` / `42.52 MiB`; `0` XLSX export/re-import report
  entries and `0` ODS re-import entries; `PRAGMA integrity_check == ok`).

Qualification: **Full Python service suite `2,786` tests (`2,748` passed, `0` failures,
`0` errors, `38` skipped for optional third-party/platform checks; `0` non-stdlib imports
in `service/datahorizon/`)**; **all `13/13` Qt desktop CTest suites verified passing**
with `0` compiler warnings (`development_bundle_signature`, `chart_svg_probe_smoke`,
`desktop`, `calculation_desktop`, `python_workspace`, `chart_authoring`, `modern_ui`,
`function_helper`, `geometry_desktop`, `styles_desktop`, `number_format_desktop`,
`formula_reach_desktop`, and `attachments_desktop`).

## Excel Fidelity Increment 8a (Formula Reach, Native Format v13) — December 8, 2026

Increment 8a ([plan & design rulings](excel-fidelity-increment-8a-plan.md),
[native format v13 spec](native-format-v1.md#formula-reach-error-literals-extended-defined-names-excel-tables--autofilter-format-v13),
[capacity, 100k-table & 1M-structure evidence](evidence/excel-fidelity-8a-capacity.json),
[corpus scorecard](evidence/excel-fidelity-scorecard.json),
[verification ledger](evidence/excel-fidelity-8a-verification.txt)) landed across
five sequentially reviewed and squash-merged pull requests (`#174`–`#178`, off `main` at `cab33d5`):

- **Native format v13 engine, formula names, error literals, sheet tables & `CALCULATION_VERSION = 10` (PR `#174` / 8a-A, `65d39c3`):**
  Zero-DDL native format v13 (`cells.kind = "error"` for all 9 canonical Excel error
  literals; extended `dh_relational(kind='name')` with `MAX_NAMES = 1,024`,
  workbook/sheet scope shadowing, `kind: "range" | "expression"`, relative base
  anchoring, callable `LAMBDA` names, `comment`, `hidden`; `dh_objects(namespace='sheet_table')`
  up to `256` tables per workbook and `dh_objects(namespace='auto_filter')` per sheet).
  Added full ECMA-376 §18.2.3 structured-reference parsing & evaluation (`Table[Col]`,
  `Table[@Col]`, `[@Col]`, `[#All]`, `[#Data]`, `[#Headers]`, `[#Totals]`, `[#This Row]`,
  column spans), atomic structured-reference rewriting on table/column rename, bounded +
  1M-cell `large_structure.py` maintenance, and `CALCULATION_VERSION = 10` with
  `sheets_digest` covering names and sheet tables.
- **REST, OpenAPI v13, Python SDK & Managed CLI (PR `#175` / 8a-B, `fc4292a`):**
  Added `service/datahorizon/sheet_tables_api.py` and `POST /v1/workbooks/{id}/sheet-tables`,
  extended `names_api.py` and `CAPABILITIES` (`format_version: 13`), wired `table_id` /
  `auto_filter` list-projection resolution into `engine.py` / `service.py`, and extended
  the Python SDK (`names`, `save_name`, `sheet_tables`, `save_sheet_table`,
  `delete_sheet_table`, `set_auto_filter`, `clear_auto_filter`) and managed CLI.
- **XLSX & ODS interchange, `ImportStage` v5 & formula admission (PR `#176` / 8a-C, `0fe9103`):**
  Added `service/datahorizon/xlsx_tables.py` (`<definedNames>`, `xl/tables/table*.xml`,
  `.rels` chart+table merging, bounded streaming `XlsxAutoFilterCollector`, simultaneous
  `add_sheets` collision disambiguation & formula rewriting) and `service/datahorizon/ods_tables.py`
  (`<table:named-expressions>`, `<table:database-ranges>`, header capture, OpenFormula
  structured-ref A1 translation); updated `formula_admission.py`, `import_stage.py`
  (`VERSION = 5`), `ods.py`, `ods_stream.py`, `interchange.py`, and `xlsx_stream.py` to
  round-trip error literals, defined names, Excel tables, AutoFilter, 3D spans, whole-row/col
  refs, and inline array constants losslessly.
- **Qt desktop Name Manager v13, Insert Table, AutoFilter & error cells (PR `#177` / 8a-D, `2bd916b`):**
  Added `desktop/sheettables.{h,cpp}` (`SheetTablesIndex` + `TableDialog`), expanded
  `desktop/namemanager.h` with `NameDefinitionDialog` (scope, range/expression, comment,
  hidden) while preserving backward-compatible `python_workspace` controls, painted subtle
  table header/totals bands, alternating row/column stripes, and AutoFilter chevrons in
  `desktop/cellpaint.{h,cpp}` (including frozen panes and accessible light/dark selection contrast),
  wired **Insert → Table…**, table-aware **Data → AutoFilter**, and `kind="error"` tooltips/status/a11y
  into `desktop/mainwindow.{h,cpp}` and `desktop/sheetmodel.{h,cpp}`, and added
  `formula_reach_desktop` Qt Test suite (`tests/test_formula_reach_desktop.cpp`).
- **Qualification, 100k-table & 1M-structure benchmarks, corpus & docs (PR `#178` / 8a-E):**
  Added `tests/qualify_formula_reach.py`, `tests/test_formula_reach_qualification.py`, and
  `tests/fixtures/corpus/formula-reach.ods`; regenerated `excel-fidelity-scorecard.json`
  (`17` clean in `formulas`/`mixed`, `16` clean in `values`, `0` `known_unreported` across
  all 27 corpus files); updated design docs, format specification, and verification evidence.

Measured end-to-end through `LocalService` on Apple Silicon (macOS 26.6.2, Python
3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache, post-review merged engine/API/interchange):
- **Max-bounds catalog (`1,024` defined names + `256` sheet tables across `255` sheets):**
  open `0.180 s` median (max `0.200 s`, ≤ `5.0 s`), peak RSS `46.48 MiB` (≤ `256 MiB`).
- **100,000-row Excel table (`Sales`, structured-ref + named-constant + error-literal formulas):**
  open `2.867 s` (≤ `5.0 s`), edit ack `9.84 ms` median (≤ `100 ms`), XLSX streaming export
  `27.822 s`, staged-apply re-import `49.991 s`, total `77.813 s` (≤ `300 s`), peak RSS
  `70.47 MiB` (≤ `256 MiB`).
- **1,000,000-cell sheet (`50,000 × 20`) with `sheet_table`, `auto_filter`, and range/expression names under `large_structure.py`:**
  `rows_insert` `38.520 s`, `rows_delete` `36.488 s`, peak RSS `57.73 MiB` (≤ `256 MiB`),
  exact coordinate & formula-reference maintenance verified.
- **Direct SQLite coherence, `SIGKILL` crash safety, and XLSX/ODS streaming round-trip:**
  all passed (direct SQLite `dh_relational`/`dh_objects` edits invalidate cached results via
  `sheets_digest`; v12 `kind='error'` rejected with `409 FORMAT_VERSION`; `SIGKILL` reopen
  `0.032 s` / `42.62 MiB`; `0` re-import report entries on own XLSX and ODS full round-trips;
  `PRAGMA integrity_check == ok`).

Qualification: **Full Python service suite `2,689` tests (`2,661` passed, `0` failures,
`0` errors, `28` skipped for optional third-party/platform checks; `0` non-stdlib imports
in `service/datahorizon/`)**; **all `12/12` Qt desktop CTest suites verified passing**
with `0` compiler warnings (`development_bundle_signature`, `chart_svg_probe_smoke`,
`calculation_desktop`, `python_workspace`, `modern_ui`, `function_helper`,
`geometry_desktop`, `styles_desktop`, `number_format_desktop`, `formula_reach_desktop`,
`desktop`, and `chart_authoring`).

## Excel Fidelity Increment 4 (Number-Format Engine, Native Format v12) — December 7, 2026

Increment 4 ([plan & approved rulings](excel-fidelity-increment-4-plan.md),
[native format v12 spec](native-format-v1.md#custom-number-formats-format-v12),
[capacity & 64k custom-format evidence](evidence/excel-fidelity-4-capacity.json),
[corpus scorecard](evidence/excel-fidelity-scorecard.json),
[verification ledger](evidence/excel-fidelity-4-verification.txt)) landed across
five sequentially reviewed and squash-merged pull requests (`#169`–`#172` and PR 4E):

- **Number-format engine, Native Format v12 & display pipeline (PR `#169` / 4A):**
  Zero-DDL additive `format: "custom"` + `number_format` (`1..512` UTF-8 chars, no C0
  control chars, mutually exclusive with `decimals`/`grouping`/`currency`) in `cells.style`
  and `sheet_styles`, transactional `v1–v11 → v12` auto-upgrade (never downgraded on Undo),
  cell- and sheet-style v12 open/inspect gates, and full ECMA-376 §18.8.30 built-in catalog
  (`0–49` + CJK `27–36, 50–58`) in `service/datahorizon/format_codes.py` with LRU-cached
  parsing, bounded `@` text output, section-color resolution via `xlsx_colors.INDEXED_PALETTE`
  onto `effective_style.text_color` (overriding explicit `text_color` without mutating stored
  `style`), cell-display Accounting repeat-space handling (`* ` → space while preserving
  `TEXT()` formula output), negative/invalid date & elapsed `####`, uninterpreted-code
  verbatim preservation (General display), locale/DBNum tag telemetry, single-section
  text-format `kind="auto"` entry, `replace_all(display)` guard, and `sheet_styles` display
  resolution in bounded/async `find()`, `list_values()`, and `record_operations`.
- **REST, OpenAPI, Python SDK & Managed CLI (PR `#170` / 4B):**
  Added stateless `POST /v1/format/preview` (`styles_api.py`, `service.py`) with bounded
  preview input/output and finite-number guards, updated `CAPABILITIES` (`format_version: 12`,
  `custom_number_formats`, `max_number_format_length`, `import_date_modes`), OpenAPI `Style` /
  `FormatPreviewRequest` / `FormatPreviewResponse` / `OdsInlinePreparation` / import
  `date_mode` schemas, Python SDK `preview_number_format()` + pre-upload `date_mode`
  validation on `prepare_spreadsheet*`, and CLI `format-preview` + `--date-mode` on
  `import-spreadsheet`.
- **XLSX & ODS number-format interchange + `date_mode` (PR `#171` / 4C):**
  Created `service/datahorizon/ods_formats.py` for bidirectional ODF 1.3 `<number:*-style>`,
  `<number:boolean-style>`, `<style:map>`, and `fo:color` mapping; extended `xlsx_styles.py`,
  `interchange.py`, `xlsx_stream.py`, `temporal.py`, `ods.py`, and `ods_stream.py` for full
  built-in `0–49` (direct built-in IDs on export) and custom `numFmtId >= 164` round-trip,
  uninterpreted verbatim round-trip, non-reporting `peek_style` row/col default lookup,
  effective-style-aware `export_temporal_style()`, locale approximation reporting, and
  explicit XLSX `date_mode: "native" | "serial"` (default `"native"`, respecting `1900`/`1904`
  epochs, row/column default date formats, elapsed staying numeric, and
  `cell.serial_date_converted` / `workbook.date_system` reporting).
- **Qt desktop Format Cells Number tab, live preview & import `date_mode` (PR `#172` / 4D):**
  Expanded Tab 0 of `desktop/formatcellsdialog.h` with `Custom` category, 11 preset
  templates, custom format input, dirty-flag tracking (preserving untouched formats on
  multi-cell/Font/Clear All operations), and debounced live `POST /v1/format/preview` text +
  section-color preview (including `value_omitted` native Date/Time/Text cells) + syntax/locale
  inline note; mirrored v12 mutual exclusion in `desktop/sheetstyles.cpp`; wired `date_mode`
  selector (XLSX-only) and stale-plan retry preservation into `desktop/mainwindow.cpp`; added
  `number_format_desktop` Qt Test suite (`tests/test_number_format_desktop.cpp`).
- **Qualification, reference table, 64k custom-format benchmark, corpus & docs (PR 4E):**
  Added `tests/test_number_format_reference.py`, `tests/qualify_number_formats.py`, and
  `tests/test_number_format_qualification.py`; regenerated `excel-fidelity-scorecard.json`
  (`13` clean in `formulas`/`mixed`, `0` `known_unreported`, `0` `style.number_format`
  omissions across all 26 corpus files).

Measured end-to-end through `LocalService` on Apple Silicon (macOS 26.6.2, Python
3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache):
- **255-sheet custom-formatted workbook:** open `0.064 s` median (≤ `5.0 s`), peak RSS `42.94 MiB` (≤ `256 MiB`).
- **Single-sheet max bounds (`16,384` RLE row intervals, `4,096` custom-format palette styles, `256` col intervals):**
  open `0.172 s` median, viewport slice `38.57 ms`, peak RSS `49.95 MiB` (≤ `256 MiB`).
- **`63,999` distinct custom `<numFmt>` / `64,000` `cellXfs` XLSX streaming export & staged-apply re-import:**
  export `4.434 s`, stage+apply re-import `12.087 s`, total `16.521 s` (≤ `300 s`), peak RSS `184.77 MiB` (≤ `256 MiB`).
- **Direct SQLite coherence, `SIGKILL` crash safety, and XLSX/ODS streaming round-trip:**
  all passed (victim RSS `42.02 MiB`, recovery reopen `0.010 s` / `41.98 MiB`, `0` report entries on own XLSX and ODS full staged-apply round-trips; `PRAGMA integrity_check == ok`).

Qualification: **full Python service suite `2,648` total tests (`2,620` passed, `0` failed,
`28` skipped)**; **all `11/11` Qt desktop CTest suites passed** (including `number_format_desktop`,
`styles_desktop`, `geometry_desktop`, `desktop`, `chart_authoring`, `python_workspace`,
`calculation_desktop`, `modern_ui`, `function_helper`, `chart_svg_probe_smoke`,
`development_bundle_signature`).

## Excel Fidelity Increment 3 (Wider Cell Styles, Native Format v11) — December 7, 2026

Increment 3 ([plan & approved rulings](excel-fidelity-increment-3-plan.md),
[native format v11 spec](native-format-v1.md#wider-cell-styles-format-v11),
[capacity & 64k style evidence](evidence/excel-fidelity-3-capacity.json),
[corpus scorecard](evidence/excel-fidelity-scorecard.json),
[verification ledger](evidence/excel-fidelity-3-verification.txt)) landed across
five stacked local branches (`excel-fidelity-3a-styles-engine` through
`excel-fidelity-3e-styles-qualification`):

- **Native format v11 style engine & `sheet_styles` (PR 3A):**
  Zero-DDL additive `cells.style` keys and `dh_objects(namespace='sheet_styles', id='defaults')`
  RLE row/column default styles (`1..4,096` palette styles, `16,384` RLE intervals per axis,
  `512 KiB` per object). Widened `font_size` to `1..409` pt in `0.5`-pt half-point steps,
  added `underline`, `strike`, `vert_align`, `valign`, extended `align` (`justify`, `fill`,
  `distributed`, `center_across`), `indent`, `rotation` (`-90..90`°), `vertical_text`,
  `shrink_to_fit`, all 14 ECMA-376 border styles + per-edge colors + independent diagonals,
  and 18 Excel pattern fills + linear/path gradients. Transactional `v1–v10 → v11`
  auto-upgrade (never downgraded on Undo), `column → row → cell` effective-style cascade,
  sparse `/range` with `effective_style` and viewport-scoped `sheet_styles`, effective
  `format="text"` entry on `kind="auto"`, metadata-only `sheet_styles_set` (no per-cell
  `on_change` hooks), and bounded + large structural transforms.
- **REST, OpenAPI, Python SDK & Managed CLI (PR 3B):**
  Added `service/datahorizon/styles_api.py`, `POST /v1/workbooks/{id}/sheet-styles`,
  `sheet_styles_set` action, updated `CAPABILITIES` (`format_version: 11`,
  `wider_cell_styles`, `sheet_styles`), Python SDK `sheet_styles()`/`set_sheet_styles()`,
  and CLI `sheet-styles`/`set-sheet-styles`.
- **XLSX & ODS wider-style interchange & deduplicated stylesheet (PR 3C):**
  Wired `xlsx_colors.ColorResolver` into `XlsxStyles` (including theme-only archives
  without `xl/styles.xml`), flattened `cellStyleXfs` inheritance, added all v11 font/fill/
  border/alignment/row-column default mappings across bounded and streaming XLSX and ODS
  paths (`ImportStage` v4), deduplicated `<fonts>`/`<fills>`/`<borders>` on XLSX export,
  and raised import table caps to `65,536` and export `MAX_STYLES` to `64,000` (with
  `max_elements=1_000_000` on stylesheet XML reads).
- **Qt desktop rendering, `SheetStyles` & Format Cells authoring (PR 3D):**
  Added `desktop/sheetstyles.{h,cpp}` ($O(\log K)$ per-tile RLE default styles on
  `SheetModel`), `desktop/cellpaint.{h,cpp}`, and upgraded `desktop/cellborders.h`
  (all 18 patterns, linear/path gradients, all 14 border styles + per-edge colors +
  diagonals, double underline, strike, super/subscript, `valign`, `indent`, rotation,
  stacked vertical text, shrink-to-fit, and viewport-window `center_across`). Expanded
  `FormatCellsDialog` with all v11 controls, added Underline/Strikethrough to the Home
  Command Band and Format menu, and routed whole-row/whole-column selections directly
  to `sheet_styles_set`.
- **Qualification, 64k-style benchmark, corpus fixtures & docs (PR 3E):**
  Added `tests/qualify_styles.py`, `tests/test_styles_qualification.py`, and reproducible
  corpus fixtures `wider-styles.xlsx` & `wider-styles.ods`; regenerated
  `excel-fidelity-scorecard.json` (`12` clean in `formulas`/`mixed`, `0` `known_unreported`,
  `0` style omissions outside `style.number_format`).

Measured end-to-end through `LocalService` on Apple Silicon (macOS 26.6.2, Python
3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache):
- **255-sheet styled workbook:** open `0.0314 s` median (≤ `5.0 s`), peak RSS `42.53 MiB` (≤ `256 MiB`).
- **Single-sheet max bounds (`16,384` RLE row intervals, `4,096` palette styles, `256` col intervals):**
  open `0.0643 s` median, viewport slice `10.03 ms`, peak RSS `69.03 MiB` (≤ `256 MiB`).
- **`64,000` distinct `cellXfs` XLSX streaming export & re-import:** export `3.925 s`,
  re-import `5.946 s`, total `9.872 s` (≤ `300 s`), peak RSS `238.17 MiB` (≤ `256 MiB`).
- **Direct SQLite coherence, `SIGKILL` crash safety, and XLSX/ODS streaming round-trip:**
  all passed (`0` report entries on XLSX and ODS re-import; `PRAGMA integrity_check == ok`).

Qualification: **full Python service suite `2,625` total tests (`2,597` passed, `0` failed,
`28` skipped)**; **all `10/10` Qt desktop CTest suites passed** (including `styles_desktop`,
`geometry_desktop`, `desktop`, `chart_authoring`, `python_workspace`, `calculation_desktop`,
`modern_ui`, `function_helper`, `chart_svg_probe_smoke`, `development_bundle_signature`).

## Excel Fidelity Increment 2 (Sheet Geometry, Native Format v10) — December 7, 2026

Increment 2 ([plan & approved rulings](excel-fidelity-increment-2-plan.md),
[native format v10 spec](native-format-v1.md#sheet-geometry-format-v10),
[capacity & crash evidence](evidence/excel-fidelity-2-capacity.json),
[corpus scorecard](evidence/excel-fidelity-scorecard.json),
[verification ledger](evidence/excel-fidelity-2-verification.txt)) landed across
five stacked pull requests (`#163` engine & `SUBTOTAL` hook, `#164` REST/OpenAPI/SDK/CLI,
`#165` XLSX/ODS interchange & color resolver, `#166` Qt desktop spans/presentation/tab UX,
and PR 2E qualification & docs):

- **Native format v10 geometry engine & `SUBTOTAL`/`AGGREGATE` wiring (PR `#163`):**
  Zero-DDL `dh_objects` extensions (`merges`/`ranges`, `sheet_properties`/`sheet`,
  extended RLE `presentation`/`view` with `default_row_height`, `default_column_width`,
  `row_ranges`, `column_ranges`, `hidden_row_ranges`, `hidden_column_ranges`, and
  raised `64×26` frozen panes), workbook-wide `dh_objects` limit raised to `2,048`
  at v10, transactional `v1–v9 → v10` auto-upgrade (never downgraded on Undo),
  merge-aware `edit`/`format`/`paste`/`cut`/`fill`/`sort` and bounded + large
  structural transforms (`MERGE_OVERLAP`, `MERGE_DISCARD_REQUIRED`,
  `MERGED_CELL_COVERED`, `MERGE_PARTIAL`, `MERGE_IN_SORT`, `MERGE_SPLIT`,
  `LAST_VISIBLE_SHEET`), and `is_row_hidden(include_manual_hidden)` wired into
  `SUBTOTAL` (101–111) and `AGGREGATE` (options 1, 3, 5, 7) with session-local
  evaluation and `CALCULATION_VERSION = 9`.
- **REST, OpenAPI, Python SDK & Managed CLI (PR `#164`):**
  Added `POST /v1/workbooks/{id}/merges`, `merge_cells`/`unmerge_cells`/
  `sheet_properties_set` operations, `hidden`/`tab_color` fields on workbook
  `sheets` metadata, OpenAPI schemas, Python SDK methods, and CLI subcommands.
- **XLSX & ODS geometry interchange + reusable OOXML color resolver (PR `#165`):**
  Added `service/datahorizon/xlsx_colors.py` (ECMA-376 theme + tint + indexed +
  RGB resolution reusable by Increment 3), `geometry_interchange.py`, ImportStage v3,
  and full bounded + streaming XLSX/ODS round-tripping for merges, widths, heights,
  defaults, hidden rows/cols, frozen panes, sheet visibility, and tab colors.
- **Qt desktop spans, native-first presentation & sheet tab UX (PR `#166`):**
  Added `desktop/sheetgeometry.{h,cpp}` ($O(\log M)$ merge index and $O(\log K)$
  RLE presentation model), `QTableView::setSpan` synchronization across body and
  `FrozenPanes` (`64×26`), Merge & Center / Merge / Unmerge UX with
  `MERGE_DISCARD_REQUIRED` confirmation (for both merge and paste), covered-cell
  edit redirection and navigation, native-first `dh_objects(presentation, view)`
  sync with coalesced commits and read-only/`< v3` `QSettings` fallback,
  `SheetTabColorOverlay` tab color painting, Hide/Unhide sheet dialogs, and an
  $O(1)$ `_cell_change_count` fix in `Workbook.put()` (bringing 10,000-cell edits
  from >5 s timeout down to 0.44 s).
- **Qualification, capacity benchmarks & docs (PR 2E):**
  Added `tests/qualify_geometry.py` and `tests/test_geometry_qualification.py`,
  verified `corpus_scorecard.py --check` (`0` `known_unreported`, `0` geometry
  omissions across all 24 corpus files), and updated native format, compatibility,
  spec coverage, and parity-gap docs.

Measured end-to-end through `LocalService` on Apple M1 (macOS 26.6.2, Python
3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache):
- **255-sheet geometry workbook (`2,550` merges, `765` `dh_objects`, 25 hidden sheets, 255 tab colors):**
  open `0.0371 s` median (`0.0375 s` max ≤ `5.0 s`), peak service RSS `42.62 MiB` (≤ `256 MiB`).
- **Single-sheet max bounds (`10,000` merges + `33,024` RLE intervals: `16,384` `row_ranges`, `16,384` `hidden_row_ranges`, `256` `column_ranges` + `64×26` frozen panes):**
  open `0.0956 s` median (`0.1015 s` max ≤ `5.0 s`), read merges `22.71 ms`, read presentation `45.91 ms`,
  `SUBTOTAL(109)`/`AGGREGATE(9,5)` calc `1.92 ms`, unmerge/re-merge/undo/redo `192.59 ms`,
  `rows_insert` shift `302.89 ms`, peak service RSS `83.38 MiB` (≤ `256 MiB`).
- **Direct SQLite coherence, `SIGKILL` crash safety, and bounded + streaming XLSX/ODS round-trip:**
  all passed (`0` report entries on XLSX and ODS re-import; custom widths/heights/defaults/merges/frozen/hidden/tab colors/SUBTOTAL verified; independent stdlib OOXML/ODF XML verified; `SIGKILL` victim RSS `41.64 MiB`, recovery RSS `41.48 MiB`, `PRAGMA integrity_check == ok`).

Qualification: **full Python service suite `2,606` total tests (`2,578` passed, `0` failed, `28`
skipped)**; **all `9/9` Qt desktop CTest suites passed** (`417.37 s`, including
`geometry_desktop`, `desktop`, `chart_authoring`, `python_workspace`,
`calculation_desktop`, `modern_ui`, `function_helper`, `chart_svg_probe_smoke`,
`development_bundle_signature`). Open gates remain optional third-party
`openpyxl`/`odfpy` consumer runs in an environment with `requirements-fidelity.txt`,
owner-provided real Excel/LibreOffice workbooks, Windows/Linux runs, cold OS-cache
runs, and physical GUI/VoiceOver acceptance.

## Calculation stage 5 (full qualification, bug fixes & cleanup) — December 6, 2026

Stage 5 closes out Increment 10 ([stored results and scaled recalculation design](calculation-design.md),
[stage 5 plan & results](calculation-stage-5-plan.md),
[capacity evidence](evidence/calculation-stage-5-capacity.json),
[REST benchmark](evidence/calculation-stage-5-benchmark.json),
[Excel cached-value parity](evidence/calculation-excel-parity.json),
[verification ledger](evidence/calculation-stage-5-verification.txt)) on branch
`calculation-stage-5-qualification`:

- **Main-branch hygiene (PR `#155` regressions resolved):** Added lexical-scope
  tracking (`LET`/`LAMBDA` bindings and eta-reduced built-ins) to
  `interchange.local_formula` so unbound defined names are again rejected on
  strict selection export; updated `tests/test_export_unevaluable.py` (disjoint
  intersection `=A2:A3 4:4`), `tests/test_python_workspace.cpp` (`"OddLabel"`),
  and `tests/test_large_export.py` (`DETECTLANGUAGE` as permanently unsupported
  `_xlfn.` fixture).
- **Production defects caught and fixed during Stage 5 qualification:**
  - **Linear deep-chain continuation (`calculation_worker.py`):** Preserved
    `self.following` across `_BatchFull` boundaries via `_drain_continuation`
    for both priority rectangles and background pages, eliminating an
    $O(N^2 / 128)$ re-walk when scrolling to the tail of a 100,000-row chain
    (regression in `test_calculation_scheduler.py` passes in `0.55 s`).
  - **Scalar lookup spill filtering (`engine.py`):** Replaced top-level-only
    `_source_may_spill` check with recursive `_node_may_spill` so scalar
    wrappers like `=XLOOKUP(...)+1` are not misclassified as spill candidates.
  - **Cancel-while-opening deadlock (`calculation_jobs.py`, `engine.py`):**
    Signaled `cancel_event` off `book.lock` in `CalculationJobs.access` and
    checked `cancel_event` before `check_integrity` in `Workbook.__init__`.
  - **Bounded XLSX temporal display (`service.py`, `engine.py`,
    `calculation_wait.py`):** Replaced `skip_evaluation=True` on bounded
    whole-workbook XLSX `formulas` export with `include_spills=False` and a
    50 ms capped fallback (`fallback_seconds=0.05`, converting fallback timeout
    into `pending`), preserving temporal display styles without blocking or
    charging discarded spilled cells against the 4 MiB `READ_LIMIT`.
- **Qualification suites & drivers added:**
  - `tests/test_calculation_stage5_direct_edit.py` (9 full-stack `LocalService`
    + `CalculationWorker` direct-SQLite freshness tests, closed & open,
    including unaffected-block preservation, zero-precedent edits, sheet rename
    into `#REF!`, fallback deadline safety, read-only private store, and no
    handler replay).
  - `tests/test_calculation_crash.py` (expanded from 4 to 8 `SIGKILL` tests,
    adding real HTTP `Service` + `CalculationWorker` kills during publication,
    open verification, concurrent values export, and consecutive double-crash).
  - `tests/qualify_calculation.py` (reproducible `MeasuredService` driver
    covering 6 full-scale workloads) and `tests/calculation_excel_parity.py` /
    `tests/test_calculation_excel_parity.py` (stdlib-only XLSX cached-value
    parity harness: `9/9` evaluable cached formulas matched across 21 committed
    fixtures, `0` mismatches, `7` unevaluable skipped).

Measured end-to-end through `LocalService` on Apple M1 (macOS 26.6.2, Python
3.14.10, SQLite 3.54.1, Qt 6.12.0, warm OS cache):
- **1M-cell / 100k chained total (`+7.39 MiB` / `+10.58%` v9 growth):** warm
  open `2.92 s` median (`3/3` verified, ≤ `5.0 s`), edit ack `4.0 ms` (idle) /
  `2.0 ms` (worker active, ≤ `100 ms`), first visible `0.34 s`, whole chain
  `18.36 s`, peak service RSS `131.38 MiB` median (`133.81 MiB` max ≤ `256 MiB`).
- **1M-cell `SIGKILL` visible-tail recovery:** `26.81 s` (`102` surviving ->
  `4,799,784`, `0` stale current cells, `242.59 MiB` peak RSS).
- **1M-cell closed direct-SQLite edit (row 100,000):** reopen `3.32 s`,
  `20/20` sampled unaffected cells immediately current, affected recalc
  `1.71 s` (`104.11 MiB` RSS).
- **1M-cell confirmed `rows_insert` + recalc:** insert `17.37 s`, recalc
  `23.61 s` (`92.05 MiB` RSS); **2,000-row expanding-prefix `SUM`:** `13.83 s`
  (`49.11 MiB` RSS); **150,000-formula overflow (>140k cap):** `0` stuck
  pending, edit ack `4.0 ms` (`131.23 MiB` RSS).
- **REST `benchmark.py --samples 100`:** formula chains `0.54–0.56 ms` median /
  `0.81–1.00 ms` p95 (≤ `150 ms` target), `edit_and_fresh_read` `8.52 ms`
  median / `17.33 ms` p95, warm viewport `1.78 ms` median / `2.30 ms` p95, edit
  ack `1.72 ms` median / `4.46 ms` p95, peak service RSS `97.69 MiB`.

Qualification: **full service suite `2,561` tests passed, `0` failed, `28`
skipped** (`674.9 s`, fresh `TMPDIR`); **all `8/8` Qt desktop CTest suites
passed** (`512.6 s`, including `python_workspace` `72/72`, `calculation_desktop`,
`desktop`, `chart_authoring`, `modern_ui`, `function_helper`,
`chart_svg_probe_smoke`, `development_bundle_signature`). Open gates remain
owner-provided real Excel-saved workbooks (harness ready), Windows/Linux runs,
cold OS-cache runs, and physical GUI/VoiceOver acceptance.

## Calculation stage 4 (Parts 1–4 complete: incremental scheduler, stored read contract, consumers & desktop refresh) — December 6, 2026

All four parts of [calculation stage 4](calculation-stage-4-plan.md) are
implemented across stacked pull requests (`#158` priority scheduler & session
overlay, `#159` stored calculation read contract / status / wait, `#160`
wait-before-pin consumers & `409 CALCULATION_PENDING`, and PR 4D Qt desktop
generation-based refresh; [final evidence](evidence/calculation-stage-4-final.json)):

- **Priority scheduler & session overlay (PR `#158`):** Three-tier preemptive
  worker queue (fresh waiters → visible ranges most-recent-first → background
  sheet scan), session-local overlay (`SessionCalculationStore`) for volatiles,
  dynamic array spills, and session-clock dependents with UTC clock advancement
  on open/commit/recalculate, deterministic >140,000-formula overflow without
  permanent pending states, and transactional hook evaluation against
  uncommitted edits. Initial worker spill-candidate discovery runs off
  `book.lock` on a preemptible read-only SQLite connection.
- **Stored calculation read contract (PR `#159`):** Public workbook metadata
  reports `"calculation": "stored"` alongside `calculation_status` (`mode`,
  `generation`, `verifying`, `pending_count`, `limit_count`, `indexed_formulas`,
  `index_cap_reached`, `clock`). `/range` returns `calculation_generation`:
  cached reads return immediately and register visible ranges; fresh reads wait
  off-lock up to 2 s and return unfinished cells as `pending`. Added
  `GET /v1/workbooks/{id}/calculation/status` and
  `POST /v1/workbooks/{id}/calculation/wait` across REST, OpenAPI, Python SDK,
  and Managed CLI.
- **Value & snapshot consumers (PR `#160`):** Shared wait-before-pin
  coordinator (`service/datahorizon/calculation_wait.py`) migrates lists,
  `find(display)`, selection summary, record operations, charts, calculation
  jobs, operation jobs, and CSV/XLSX/ODS values exports onto the stored
  calculation contract, returning structured `409 CALCULATION_PENDING` with
  `calculation_status` on deadline while never substituting empty/obsolete
  values and preserving `expected_state` and formula-mode semantics.
- **Qt desktop generation-based refresh (PR 4D):** `SheetModel` uses cached
  reads and in-place generation-based tile refresh (evicting stale off-screen
  tiles on generation advance and retiring automatic per-tile
  `ViewportCalculations` jobs while preserving explicit `"Recalculate selection
  in background"`). `MainWindow` polls `/calculation/status` while
  verifying/pending, displays `"Verifying stored results…"` and
  `"Calculating… %n cell(s)"`, refreshes `selectionSummary` on completion, and
  discards late replies across workbook, sheet, projection, and service
  switches.

Measured on Apple M1 (macOS 26.6.2, Python 3.14.10, SQLite 3.54.1, Qt 6.12.0,
warm OS cache, medians of 3):
- **100,000-row chained total (1,000,003 cells, 100,003 formulas, 77.2 MiB):**
  open `2.90 s` (2/3 verified inside 5 s budget; 1/3 hit `5.03 s` under load
  `3.39` and fell back cleanly), edit acknowledgement `4.06 ms` / `1.74 ms`
  with worker active (vs `75.68 ms` Stage 3 baseline and `100 ms` budget),
  first visible current value `0.37 s` (vs `0.94 s` Nov 29), whole-chain
  completion `16.98 s`, `SIGKILL` recovery `19.67 s` (`102` surviving results
  recovering exact `4,799,784`), peak RSS `138.7 MiB` (vs `256 MiB` target).
- **Expanding-prefix `SUM` (2,000 rows, 4,003 formulas, measured separately):**
  open `0.064 s` (3/3 verified), edit acknowledgement `2.60 ms`, first visible
  current value `0.042 s`, whole-column completion `14.21 s`, peak RSS
  `53.4 MiB`.
- **Existing REST budgets (`tests/benchmark.py --samples 100`):** formula
  chains (16–129) `2.29–2.54 ms` median / `5.08–5.95 ms` p95 (vs `150 ms`
  target), `edit_and_fresh_read` `26.17 ms` median / `34.82 ms` p95, warm
  viewport `5.85 ms` median / `14.34 ms` p95, edit acknowledgement `5.49 ms`
  median / `13.46 ms` p95, peak service RSS `97.9 MiB`.

Qualification: all 7 Stage 4 service calculation suites (`corpus`, `crash`,
`differential`, `worker`, `scheduler`, `api`, `consumers`) and all Stage 4 Qt
desktop suites (`calculation_desktop` 3/3 repeats, `desktop`, `chart_authoring`,
`modern_ui`, `function_helper`, `chart_svg_probe_smoke`,
`development_bundle_signature`, plus 71/72 `python_workspace` with Python 3.14
on `PATH`, excluding 1 pre-existing PR `#155` `"Odd"` name collision on `main`)
passed. Stage 5 (full capacity, crash and direct-edit qualification),
Windows/Linux/cold-cache runs, and agreement with the owner-provided Excel
cached-value corpus remain open.

## Excel function parity (495 / 532 functions, Phases 0–6) — December 5, 2026

Phases 0 through 6 of the [Excel function parity plan](excel-function-parity-plan.md)
and [swarm design](excel-function-parity-design.md) are implemented across the
shared Python-stdlib-only formula package (`service/datahorizon/formulas/`, 25
registered manifest modules, 0 third-party runtime imports across all 123
service `.py` files, and `GPL-3.0-only` SPDX headers on all 70 new/migrated
formula and test files; [parity audit](evidence/excel-function-parity-audit.txt)).
Live coverage rises from the 53-function baseline to **495 / 532 (93.0%)** of
Microsoft's published Excel category catalog (**+442 new functions**, 0 missing,
0 extra, 505 executable catalog examples across `/v1/functions`), achieving
**100.0% parity in 8 of 15 categories** (Compatibility 41/41, Database 12/12,
Date and time 25/25, Engineering 54/54, Financial 55/55, Logical 19/19, Math
and trigonometry 81/81, Statistical 110/110) alongside Information (20/22),
Lookup and reference (37/42), Text (38/49), Add-in UDFs (1/3), and Web (2/3).

Key engine milestones delivered:
- **Phase 0 (modular engine & parser):** Self-registering `formulas/` registry
  with thin backward-compatible `formula.py` / `functions.py` facades; dotted
  function names, omitted arguments, all 9 Excel error literals, whole-row and
  whole-column sparse ranges, 3D sheet ranges, parenthesized unions, space range
  intersections, `ReferenceValue`, and `current_cell` / `sheet_order` hooks.
- **Phases 1–5 (401 scalar, lookup, statistical, financial & engineering
  functions):** Pure-Python special math (`formulas/special.py`), day-count
  engine (`formulas/daycount.py`), standalone Excel format-code parser/renderer
  (`service/datahorizon/format_codes.py`, reusable by Excel Fidelity Increment
  4), XXE-safe pure-Python XPath 1.0 (`formulas/xpath1.py`), full-parity
  upgrades to `ROUND`/`ROUNDUP`/`ROUNDDOWN`/`SUMIF`/`INDEX`/`MATCH`/`XLOOKUP`,
  and complete Database, Statistical, Compatibility, Financial, and Engineering
  coverage.
- **Phase 6 (41 dynamic-array, matrix & `LAMBDA`/`LET` functions):** 2D
  `ArrayValue` element-wise broadcasting/lifting, array constants `{...}`,
  implicit intersection `@`, spill geometry & `A1#` / `#SPILL!` / `#CALC!`
  runtime, lexical closures (`LET`/`LAMBDA`/`ISOMITTED`) with eta-reduced
  aggregators, matrix algebra (`MMULT`, `MINVERSE`, `MDETERM`, `LINEST`, etc.),
  modern dynamic array functions (`FILTER`, `SORT`, `UNIQUE`, `SEQUENCE`,
  `RANDARRAY`, `TEXTSPLIT`, etc.), and `GROUPBY`/`PIVOTBY`.
- **v9 store coherence & interchange:** `CALCULATION_VERSION = 8` pinned by
  SHA-256 `189c310fdee67b9c69653aed6149c43b0aea64d0cfcbdadcb730c76eb42b449e` in
  `tests/test_calculation_freshness.py`; 10 volatile functions (`CELL`,
  `INDIRECT`, `NOW`, `OFFSET`, `RAND`, `RANDARRAY`, `RANDBETWEEN`, `SHEET`,
  `SHEETS`, `TODAY`), 2 dynamic-precedent functions (`INDIRECT`, `OFFSET`),
  3D refs, and dynamic-array/spill/`LAMBDA` results remain unstorable on v9
  without schema churn; 162 implemented `_xlfn.`/`_xlfn._xlws.` entries (168
  total in `FUTURE`) and 27 `COM.MICROSOFT.*` OpenFormula mappings verified.

The 37 unimplemented functions (Cannot Match register) and 10 caveated /
dependency-gated function groups are itemized in the
[parity audit](evidence/excel-function-parity-audit.txt) for owner review;
see [compatibility-v0.md](compatibility-v0.md#excel-function-parity-update-december-5-2026)
for the updated formula surface contract.

## Calculation stage 4 — recoverable background worker, November 29, 2026

The first [stage 4 milestone](calculation-stage-4-plan.md) runs a service
thread for each managed workbook. Opening a workbook or committing an edit
wakes the worker. After invalidation, a missing result for a stored formula
input identifies unfinished work across process restarts, including when the
last invalidation root has already been cleared. This uses native format v9.
Managed readers must mark committed roots before serving a cached result.

The worker scans input coordinates in pages and uses stored precedents'
values during evaluation. It checks the workbook state and SQLite data version
before publishing completed results through the workbook's transaction owner.
Read-only and older-format sessions use the existing private calculation store.
A snapshot lock delays publication, and a superseding edit interrupts the
worker. Direct SQLite changes observed at refresh invalidate results through
the existing digest checks. Calculation writes preserve revision, history and
operation receipts.

This first milestone used stage 3's storable formula set and index cap.
Subsequent stage 4 work (Parts 2–4, completed December 6, 2026 above) delivered
fresh/visible-range prioritization, session-clock semantics, status and wait
across clients, snapshot-consumer coordination, generation-driven Qt refresh,
and the `"calculation": "stored"` public read contract.

## Calculation stage 3 (native v9 calculation store, freshness and serving) — November 24, 2026

Stage 3 of the [calculation design](calculation-design.md) is built across three
stacked local branches (`claude/calculation-stage-3-store`,
`claude/calculation-stage-3-freshness`, `claude/calculation-stage-3-serving`)
following the [stage 3 design](calculation-stage-3-design.md) and
[plan](calculation-stage-3-plan.md) ([result](calculation-stage-3.md),
[evidence](evidence/calculation-stage-3.json),
[digest evidence](evidence/calculation-stage-3-digest.json)). Native format v9
adds six reserved derived tables (`dh_calc_*`) with integer sheet numbers and
no triggers, virtual tables or secondary indexes; new workbooks start at v9,
older writable workbooks upgrade transactionally on their first managed commit
(never downgraded by Undo), and read-only or `< v9` opens use a private
temporary `dhcalc` database deleted on close without writing the workbook file.
64-row block digests use sum mode (sum mod $2^{256}$ of per-cell SHA-256
digests, excluding style) plus a `sheets` digest, updated by delta in managed
commits and verified on open (within 5 s) and refresh (within the caller's
deadline, default 2 s). `CALCULATION_VERSION = 1` clears stored results while
keeping digests on evaluator version changes, pinned by a SHA-256 test over
all 53 implemented functions. `DependentsIndex` replaces `dependencies.py` with
integer-packed keys and lazy centered interval trees; non-structural commits
record single-cell pending roots and delete stale results in slices of
`DELETE_SLICE = 2_000`; ordinary reads and finished calculation jobs fill the
store through non-waiting `store_write` (`PRAGMA busy_timeout=0`,
`STORE_WRITE_SECONDS = 0.1`, capped at `STORED_FORMULA_LIMIT = 140_000` linked
formulas) without changing `revision`, state token, Undo, receipts, or hooks.
REST, CLI, SDK, the read contract (`"calculation": "evaluated_on_read"`), and
`desktop/` are unchanged.

Measured on an Apple M1 (medians of five; warm OS cache; load averages 2.58–3.17
start, 3.89–10.71 end):
- Wide-sheet digest update (D1, medians of 101): sum mode takes `0.003 / 0.008 /
  0.015 ms` at 10 / 100 / 1,000 columns (vs `6.46 ms` for 64-row stream and
  `1.38 ms` for 64×16 seek at 100 columns; 1M-cell full scan `1.75 s`).
- Opening (O1, O2, V1): `0.917 s` on 270,000-row × 1-KiB text (316 MB, 5/5
  verified); `2.152 s` on the 1M-cell / 100,003-formula fixture (81.5 MB, 5/5
  verified; `0.562 s` lazy index load); `1.41 ms` at v9 vs `1.81 ms` at v1 on
  100 cells — all inside the 5 s budget.
- Edit acknowledgement (E1, `DELETE_SLICE = 2_000`): `1.19 ms` (1 affected),
  `2.75 ms` (1,000 affected), `75.68 ms` (100,000 affected: `1.68` commit +
  `60.52` mark + `13.36` first slice) — inside the 100 ms budget.
- Stored read reuse (R1): after a 2 s job stores `=SUM(Sheet1!A1:A100000)`
  (`0.386 s`), repeat default 0.25 s reads take `0.126 ms` and `0.307 ms` after
  reopen.
- Index, write cost and file growth (I1, I2, W1, W2, F1): `42.90 MiB` steady /
  `44.39 MiB` peak (`449.9 B/formula`) on 100,003 formulas; `2.76 ms` and
  `7,995` checks for 2,000 prefix sums over a formula column (vs `4.6 s` in
  stage 1); `0.41 / 1.83 / 26.27 ms` to flush 1 / 256 / 4,096 formulas;
  `+7.92 MiB` (`+11.34%`, `83.1 B/formula`) file growth.
- Refresh after direct edit (X1) and lock contention (S1): `0.021 s` (10k, 5/5
  survived), `0.199 s` (100k, 5/5 survived), `2.018 s` (1M, 4/5 survived, 1/5
  emptied past 2 s deadline); `95.1%` of tight foreground flushes skipped
  without waiting while concurrent tile snapshot jobs held shared locks.
- Existing budgets (`tests/benchmark.py`): formula chains `0.47–0.55 ms` median
  (`≤ 1.49 ms` p95), viewports `0.86–6.54 ms` median (`≤ 7.69 ms` p95), edit
  ack `1.20 ms` median (`2.53 ms` p95), service peak RSS `94.9 MiB` — none
  regressed.

Qualification: 20-seed differential suite (60 random steps each, plus
`DELETE_SLICE=1` and `STORE_WRITE_SECONDS=0`), 4 `SIGKILL` crash-recovery
points, unchanged 178-case characterization corpus, full service suite (fresh
`TMPDIR`), and all CTest suites (`desktop`, `python_workspace`,
`chart_authoring`, `development_bundle_signature`, `chart_svg_probe_smoke`).
Known limitations: 1M-cell refresh sits at the 2 s deadline, 140,000-formula
index cap, volatile/unparseable/`#LIMIT!`/`#CYCLE!` results not stored, desktop
still fills tiles via calculation jobs, and Windows/Linux/cold-cache/idle-host
verification remains open. Stages 4 and 5 (background worker and updated read
contract) are not built.

## Calculation stage 2 (evaluation in place and streamed ranges) — November 22, 2026

Stage 2 of the [calculation design](calculation-design.md) is built on branch
`claude/calculation-stage-2` and ships as one pull request ([plan](calculation-stage-2-plan.md),
[result](calculation-stage-2.md), [evidence](evidence/calculation-stage-2.json)
with two earlier runs kept beside it). The service evaluates a formula cell where
it is read, by ordinary recursion up to 128 nested formula cells, and moves the
cells being evaluated onto an explicit stack beyond that depth (or where Python's
own recursion limit comes first, at 124 through `SUMIFS`, `COUNTIF` and `XLOOKUP`, 111 through `AVERAGE` and `MATCH`, and 91 through `TEXTJOIN`).
Ranges are read as ordered streams in bands of 1,024 rows. The 128-cell chain
limit and the 10,000-cell range limit are gone. A formula may read up to
4,194,304 stored cells (the per-formula count, replacing the 10,000-step count);
the 0.25 s and 2 s time budgets and `#LIMIT!` behave as before. The dependency
cache records a range as one rectangle, keeps its bounds, spends at most 100,000
containment checks per invalidation and is conservative past that. REST, CLI,
SDK, the native format (v8) and the desktop are unchanged, and a 178-case
characterization corpus passes with nothing re-recorded. An earlier design that
evaluated a range's missing formulas ahead of the read was replaced after review
found three quadratic shapes of it; the history is in the result.

Measured on an Apple M1 (the final run's load average at its end was 2.7;
medians of five; figures to one significant digit):
- `=SUM` over 100,000 stored cells shows `#LIMIT!` in a default read (target
  0.25 s, **missed**); it takes 0.38 s with a 2 s budget (3.8 µs per cell).
- A chain is linear at about 30 µs per formula: a default read completes 8,192
  formulas and a 2 s read 32,768 (not 65,536). The first run found a quadratic
  walk in the dependency cache, fixed in this stage; the three runs are kept.
- A streamed cell costs 2.6 to 4.7 µs for stored values and 17.4 µs for formulas
  that must be evaluated, against the 2 µs the design assumed, so 4,194,304
  cells is about 11 to 20 s (stored) and about 73 s (formulas).
- `COUNTIF`, a three-criteria `SUMIFS` and an `XLOOKUP` over 100,000 rows take
  0.54, 1.77 and 0.79 s. A `SUM` over 1,000,000 cells added at most 32 KiB of
  peak memory.
- Invalidating with 4,096 cached range readers takes 2.2 ms for a small edit and
  3.1 ms when 2,098 readers contain it (8,190 checks; 8.6 million, 0.47 s, before
  the check budget). There is no spatial index.

Known limitations, in the [result](calculation-stage-2.md#known-limitations):
two costs the review of the final design accepted (a formula waiting on the
explicit stack rescans its range once for each too-deep precedent beneath it, so
a column total over many deep chains is quadratic in cells scanned, with 2,000
rows of 130-deep chains taking 25.7 s where `main` gives `#LIMIT!`; and within
`main`'s depth but beyond Python's stack a formula can be evaluated up to 1.99
times where `main` evaluates it once, 2.5% more in aggregate), the time and
counting limits, and the cache's conservative invalidation. Still true: nothing is
stored between reads, a 100,000-row running total shows `#LIMIT!` in a default
read, and a formula near a budget can pass on one read and fail on the next.
Stages 3 to 5 are not planned or built.

Suites on this Mac, run after the pull-request review's fixes (row seeks for
narrow ranges on wide sheets, cells decoded only when read, stored blanks
counted, and the benchmark's load average optional):
- Service suite: 1,862 tests, OK, 28 skipped, 388 s.
- Desktop suite (through `ctest`): 292 passed, 0 failed, 276 s.
- Python workspace and chart authoring suites, the chart probe smoke test and
  the bundle signature check (through `ctest`) were last run on the revision
  before those fixes (`03c180d`): all passed.
- Two earlier desktop runs, at `cbc1cc4`, had failures (a service start and two
  CSV review steps timing out). Both ran while the service files in the same
  tree were being edited or while other measurements were loading the machine,
  and the failing tests passed alone; those runs were discarded.
- One service test, `test_large_structure_service.LargeStructureServiceTests.test_owned_cli_group_interrupt_leaves_its_service_available_for_cancel`
  ("Required Python handler timed out"), failed in two whole-suite runs on a
  heavily loaded machine and passed alone, in the `ctest` run and in later
  whole-suite runs; it is treated as sensitive to load, and its cause was not
  investigated.
Not verified: Windows and Linux, a cold file cache, an idle machine.

## Calculation stage 1 (measurement) — November 18, 2026

The owner approved the [stored results and scaled recalculation design](calculation-design.md)
(increment 10 of the Excel fidelity programme) on November 18, 2026, with a
content fingerprint as the freshness rule. Its stage 1 is built on branch
`claude/calculation-stage-1` following the [plan](calculation-stage-1-plan.md):
isolated test code in `tests/` (a fixture, three prototypes, 28 tests and a
benchmark). No service or native format code changed, and no chart, formula
or workbook behaviour is different.

One desktop fix rides on the branch because the pull request's build exposed
it: "Recalculate selection in background" failed with "Another preparation
job is running" when a visible-formula job was still stopping, since the
service runs one calculation job per workbook. The command now asks again
with the same job ID for up to ten seconds, and Cancel takes effect before
the job exists: it stops a pending attempt and cancels a job that a request
already sent goes on to create. Covered by desktop tests that hold the place
with a slow job and that delay or refuse the start through a proxy.

Measured on the reference Mac on a 1,002,003-cell workbook with 102,003
formulas ([result](calculation-experiment.md),
[evidence](evidence/calculation-experiment.json)):
- Digests of every 64-row block (SHA-256) add 1.3 to 1.8 s to opening; a
  one-cell edit re-hashes its block in 0.73 to 0.83 ms on a 10-column sheet.
- The 100,000-row chained running total recalculates in 3.05 s. The affected
  set for an edit at its top is found in 0.057 s.
- A streamed `SUM` over 100,000 cells takes 0.196 s, against 1.1 to 1.8 s cell
  by cell.
- Two thresholds failed as first prototyped: dependency data needed 131.7 MiB
  (limit 64 MiB) and the derived tables grew the file by 57.5% (limit 25%).
  A compact integer-keyed structure and integer sheet numbers, measured as a
  probe and not as a tested implementation, give 45.7 MiB and 11.0%.
- Finding dependents by SQL query took 41.6 s as prototyped; the cost is its
  range join, and a better query was not measured.
- The passes are specific to the fixture: its ranges cover input columns only.
  A review probe with ranges over a formula column took 4.6 s to find
  dependents in memory. No measured option covers a million formulas.

Not verified: a cold file cache, sheets wider than 10 columns, long text cells
in the digest, Windows and Linux, and anything inside the service. Stages 2 to
5 are not planned or built; calculation in the product is unchanged
(`evaluated_on_read`, with today's limits).

## Large structural edits — November 17, 2026

Chart export and desktop authoring reached `main` in PRs #141 and #143.
Excel fidelity increment 9 adds confirmed background execution for inserting and
deleting whole rows and columns and duplicating and deleting sheets. Qt, REST,
the managed CLI and the SDK use the same operation ID and transaction. The
ordinary path keeps its existing limits. The large path stages coordinates on
disk, streams formula rewrites, maintains native objects and checks cancellation
before committing. [Plan and verification](excel-fidelity-increment-9-plan.md)

## Charts desktop authoring — November 16, 2026

The [authoring design](charts-authoring-export-design.md#4-authoring-on-the-sheet)
(sections 4 and 5), [plan](charts-authoring-plan.md) and signed-off
[wireframes](charts-authoring-wireframes.md) are executed on branch
`claude/charts-authoring`, built November 15-16, 2026 from `main` at 550cbe4
and merged through PR #143. The [verification evidence](evidence/charts-authoring-verification.txt)
records the commands and results. No service, REST, CLI or SDK code changed.
The rulings made during the build and every departure from the design are in
the "As built" paragraphs of design sections 4 and 5.

Built, and covered by the `chart_authoring` tests:
- Wireframes: recorded and signed off by the owner on November 15, 2026, with
  the nine plan decisions and the sixteen owner questions accepted as written,
  before any desktop code. Three panel texts and one field marker added during
  the build are listed in the wireframes' text table as not part of the
  sign-off.
- Chart specification helpers (`desktop/chartspec.*`): the stored form to the
  input form with sources by id, the type change with its companions (grouping;
  categories to and from scatter X sources), placement and resize arithmetic
  within 64x48 to 4096x4096, and the text of a range source.
- On the sheet (`desktop/chartlayer.*`): a chart takes clicks over its area and
  focus by click; one chart is selected at a time, with a 2 px frame and eight
  handles; a press on the grid or a header, or Escape, deselects. Drag to move
  and handle drag to resize, one `chart_update` on release; arrow keys move
  (8 px, 1 px with Alt) and Shift+arrows resize; Delete or Backspace deletes;
  Enter opens the panel; a context menu (Edit Chart, Bring to Front, Send to
  Back, Delete) from the right button, the Menu key or Shift+F10. A refused or
  unsent move or resize puts the chart back. Clicks pass through charts during
  the formula reference pick, the format painter and a Python pick. Accessible
  name "Chart: <name>" and a description from the type, title and series
  count, or the chart's state.
- Insert menu between Edit and Format: Chart (`Alt+F1`), Select Next Chart
  (`Ctrl+Alt+C`), Select Previous Chart (`Ctrl+Alt+Shift+C`). Insert asks the
  suggest route for the selection and sends one `chart_create` anchored one
  column right of the selection (its top-left cell when that column does not
  exist or is hidden); the chart is selected and focused and the panel opens.
  One Undo removes it. Disabled with no workbook, in a read-only workbook, a
  projected list view, the relational workbench, while busy and while a
  suggestion is awaited.
- The side panel (`desktop/chartpanel.*`, `desktop/chartsourcefield.*`), a
  dock titled "Chart" with a View menu toggle: Chart (Name, Bring to Front,
  Send to Back), Type (six types, Grouping), Title, Data (Categories; series
  with Name, Values and X for scatter; Add Series, Remove, Move Up, Move Down),
  Axes (titles, Minimum, Maximum) and Legend. Each source is a range (typed or
  picked on the grid), a table column or a query column. Every change is one
  `chart_update` with a whole `spec`, shown as "Edit chart" in Undo. Refusals
  show the service's message beside the field and put back only that change.
  A broken source holds source edits ("Not applied yet") until one update
  repairs it; an unreadable specification leaves only the Chart group enabled.
- Range picking on the grid: the field fills as the selection changes, on any
  sheet; Enter applies it as one update and Escape puts the field back; the
  chart stays selected; the window returns to the chart's sheet.

- Final fix wave (the whole-branch review, November 16, 2026, commit
  436d8fe): the panel is locked whenever the chart layer has not listed the
  state the window is bound to, whatever caused the bind, so another client's
  change can no longer be reverted by held text; Select Next and Previous
  scroll a chart into view before focusing it, and a chart that cannot be
  shown is passed over with a status; a focused chart scrolled or moved out of
  view, or deleted, gives the keyboard to the grid; a held Delete's repeats no
  longer clear cells once its chart is gone; stored axis titles and series
  names longer than 255 characters are kept whole and only typed text is sent;
  every panel button and list is a Tab stop in the wireframes' order and the
  lists ignore the wheel; whole-number bounds are sent as JSON integers.

Measured on the reference Mac (macOS, Darwin 25.6.0; Qt 6.12.0, as the build
directory's `Qt6_DIR` and QtTest report; system Python 3.14.6), on commit
436d8fe:
- `chart_authoring`: passed, 132 s; 222 passed, 0 failed, 0 skipped.
- `desktop`: passed, 274 s; 282 passed, 0 failed (the known unrelated flake
  `backgroundCalculationReportsSnapshotWithoutEdits` did not occur).
- `python_workspace`: passed, 81 s; 72 passed, 0 failed.
- Service suite: 1,716 tests, OK, 28 skipped, 327 s, with a fresh `TMPDIR`
  (no service code changed on the branch). A first run with the system
  temporary directory had one error, `test_sigint_also_stops_in_order`,
  because 8,203 leftover `datahorizon-<pid>-*` directories from earlier runs
  were there and one matched the new service's pid (see the evidence).
- Build: no compiler warnings.
- Export check: a throwaway SDK script (not committed) sent the operations the
  desktop sends for Insert → Chart over A1:C13 (`suggest_chart`, then
  `chart_create` anchored at D1), a whole-`spec` type change to bar, a
  whole-`spec` title change, a move (anchor F3, offset 12,7) and a resize
  (520x340); all five committed. The workbook was exported to XLSX and ODS
  (inline whole-workbook route, "Charts: 1 written." each) and read back with
  the import previews: in both formats the chart came back equal in name,
  type, grouping, title, legend, categories, series names and values sources,
  anchor, offset and size, with no chart or drawing entry in the import
  report. The two files are in `output/charts-authoring-samples/` (not
  tracked). This exercised the operations the desktop sends, not the desktop
  UI; the UI path is covered by the `chart_authoring` tests, which drive mouse
  and key events through Qt on the offscreen platform.

Known limitations:
- No object browser entry for charts, no type picker with a preview, no copy
  as image, cut, copy, paste or multi-selection, and no workbook Python chart
  operations.
- A broken source's old reference cannot be shown (the engine clears it); the
  field is blank with "This source no longer exists". A dropped table or query
  appears as a blank entry in its list.
- Saved-query column names are read on demand, one `/queries/read` per query
  chosen; the `/tables` catalog carries only a column count.
- Any text field outside the panel taking focus cancels a range pick,
  including the Find dialog's and the Python editor's fields; cancellations
  other than Enter and Escape do not return to the chart's sheet; starting a
  pick does not fill the field from the existing selection.
- The panel is locked and empty until a workbook's first chart listing, and
  stays locked whenever the chart layer has not listed the workbook, sheet and
  state the window is bound to, whatever caused the bind (this window's
  commit, another client's change, Refresh, an operation job, a stale read);
  if that listing fails, it stays locked until a later refresh lists them.
  Text held meanwhile is applied after the listing only when the chart's
  specification is the one it was typed against.
- Axis bounds: a whole number typed is sent as a JSON integer; other bounds,
  and bounds carried unchanged in a whole `spec`, pass through a double, so an
  integer bound beyond 2^53 can lose precision.
- While a change is awaited, any key or mouse press elsewhere in the
  application cancels the return of focus to the panel field.

Deferred minor notes from the build (kept for later work):
- `chartspec.cpp` wraps `tr()` in a helper that hides its strings from
  `lupdate` (there are no `.ts` files today).
- `ChartSpec::resized` does not clamp the axis not being dragged;
  `parseRange` rejects spaces around `:` and `!` and matches sheet names
  case-sensitively; `withType` can carry a stale grouping string;
  `sourceText` shows a raw id for an unknown sheet.
- The wireframe sketches' menu layout and object names were not checked
  against the built window (the object names are pinned by the tests).
- `rangeTextRoundTrips` lacks cases for a quoted sheet name containing `!`, a
  quoted unknown sheet and an unterminated quote.
- Remove's clearing of the series message is untested.
- A suggestion dropped because the window became busy is reported in Issues
  only, not in the status bar. Some negative assertions in the proxy tests use
  fixed waits of 100 to 300 ms.
- The application event filter and the remembered focus linger
  when the chart is gone for good (harmless).
- Pressing another Pick while busy ends the old pick and then shows the issue.
  `~MainWindow` disconnects `qApp` from the window broadly.
- The test helper `choose()` can leave a combo popup open offscreen.

Not verified:
- The acceptance run by hand in the built application with a physical mouse
  and keyboard (design section 7, plan Task 9 Step 2): not run. The automated
  tests drive Qt mouse and key events on the offscreen platform only.
- Opening the exported files in Excel and in LibreOffice: neither is
  installed on the reference Mac.
- VoiceOver; physical-input acceptance; Windows and Linux.
- macOS Option as Alt for the 1-pixel arrow steps on real hardware; `Alt+F1`
  may need the fn key on a Mac keyboard.
- Without a test of their own: the external Python pick's pass-through, the
  drag cancel on window deactivation, and the Shift+F10 shortcut override
  while the chart cannot be changed.
- macOS with the system's default keyboard setting ("Keyboard navigation"
  off): every panel button and list is given `Qt::StrongFocus` so Tab reaches
  it, and the Tab order is tested offscreen, but not checked on Mac hardware.
  The wheel over panel lists (which changed values on Windows and Linux) is
  tested offscreen on macOS, where Qt's combo box takes no wheel anyway.
- `Ctrl+Alt+C` (Select Next Chart) is AltGr+C on some Windows keyboard
  layouts (Polish "ć", for one), where typing that letter in the grid may
  select a chart instead. Changed on January 2, 2027 (#237).

## Charts export — November 15, 2026

The [export design](charts-authoring-export-design.md#6-export) and
[plan](charts-export-plan.md) are executed on branch `claude/charts-export`,
merged through PR #141 after the import and view-only work in PR #140.
The [verification evidence](evidence/charts-export-verification.txt) records
the commands and results. [Desktop authoring](#charts-desktop-authoring--november-16-2026)
followed in PR #143.

Built, and covered by service tests:
- XLSX and ODS exports write native charts: the inline whole-workbook and
  selection routes and the streamed whole-workbook export job. A shared step
  (`export_charts.py`) decides which charts can be written and builds one draft
  per chart; `xlsx_charts.py` and `ods_charts.py` write the DrawingML chart and
  the ODS chart object and package them. The six chart types and both groupings
  are written with titles, axis titles, value axis minimum and maximum, legend
  position, series names by cell reference, sources by sheet name, anchor,
  offset, size and drawing order. XLSX also writes literal series names.
- A chart is left out whole, with `chart.skipped` and one of seven reasons:
  `table_source`, `query_source`, `broken_source`, `source`, `unsupported` (a
  stored specification this service cannot read: an unsupported version or an
  invalid specification; a stored chart record that is itself malformed is
  refused when the workbook is opened or refreshed, before any export, as
  before) and `unwritable` (including every chart, when packaging the built
  charts fails; the export continues without them), and `size_limit` (inline
  exports: no room within the size limits). The report says
  `Charts: N written.` or `Charts: N written, M left out; each is listed below
  with its reason.`, and nothing when there are no charts. A selection export
  writes a chart only when its anchor and every source lie inside the
  selection.
- No cached values and no ODS local data table are written. In XLSX a chart
  shows its data once Excel fills the caches on load; in ODS the chart reads the
  sheet's cells directly. No markers or gridlines are written. ODS
  cannot carry a series name given as text: the chart is written, the export
  reports `chart.converted` / `series_name`, and the series comes back "Series
  N". XLSX stacked column and bar charts carry full overlap, and the importer no
  longer reports that case as a dropped `gap width` style.
- Changes after the whole-branch review: collecting charts reads each catalog
  (tables, saved queries, sheets) at most once per export, and a selection
  export collects only its sheet's charts, so table-sourced charts no longer
  time out an export (60 tables and 64 charts of 64 table-sourced series: a
  20-cell selection export went from failing after 2 s to about 0.05 s); a
  stored payload that is JSON but not an object is reported `unsupported`
  (reached only when charts are collected from a database the engine has not
  validated; through the service such a record is refused when the workbook is
  opened or refreshed); ODS
  chart objects say their data comes from the sheet (`xlink:href=".."`, the
  plot area's `table:cell-range-address`); each ODS frame carries
  `draw:z-index` and the importer orders a sheet's charts by it, so stacking
  order survives when anchors disagree with it; XLSX references always quote
  the sheet name; XLSX charts have square corners (`c:roundedCorners` 0); a
  packaging failure leaves every chart out instead of failing the export. An
  ODS scatter chart is not given LibreOffice's points-only marker settings,
  because the importer would report them as a dropped `markers` style.
- Changes in pull request review: chart parts still count against the inline
  exports' 16 MiB expanded and 4 MiB response limits, but an export whose cells
  fit no longer fails because of its charts: the leading charts that fit are
  written and each other one is reported `size_limit` (owner decision; 25 cells
  of 64 KiB of ampersands and 64 charts of 64 series now export to ODS with
  the charts that fit). A bounded package may hold 384 parts (was 128), so
  an XLSX export with one chart on each of 25 sheets (130 parts) reads back
  through the bounded import. An ODS title of several lines is written as one
  paragraph with `text:line-break` and read back. The CLI report names every
  chart left out.
- Import report clean-up: no `workbook.feature` `charts`; `sheet.feature`
  `drawings` only for a sheet whose drawing was not read, holds no chart frame,
  or holds something besides chart frames (an XLSX drawing root element that is
  not an anchor included); ODS `embedded_objects` does not count an object read as
  a chart; `chart_sheets` is unchanged.
- The rules are in the [compatibility contract](compatibility-v0.md#chart-export).
  The OpenAPI document (`openapi` in `service.py`) did not describe charts as
  omitted from export, so it is unchanged.

Measured on the reference Mac (system Python 3.14.6, no openpyxl or odfpy):
- `tests/test_chart_round_trip.py`: 8 tests, OK. Ten charts of every type and
  grouping on two sheets, exported and imported again through XLSX and ODS, the
  inline and the streamed routes, come back equal in type, grouping, title,
  axes, legend, sources, series names, name, anchor, offset, size and order,
  with no chart or drawing entry in the import report. The committed fixtures
  `charts-two-sheets.xlsx` and `charts-one-sheet.xlsx` import, export and import
  again with the same charts and cells. Three differences from the importer's
  own rules are pinned, one test each: text over 255 characters is cut, duplicate
  chart names on a sheet are made unique, and an empty series name comes back
  "Series N". The eighth: two charts whose anchor order is the reverse of their
  z order come back in z order in both formats and routes.
- The whole service suite, after the review fixes (run on commit 6c05e56):
  1,702 tests, OK, 28 skipped, 363 s. The chart modules: 482 tests, OK, 2
  skipped.
- The desktop suite (this branch changes no desktop code): passed, 255 s.
- Two sample files, `output/charts-export-samples/charts.xlsx` and `charts.ods`
  (not tracked by git), regenerated after the review fixes, hold seven charts
  each (the six types and a stacked column chart); every XML part of each
  parses and both import again with the seven charts.

Not verified:
- Opening the exports in Excel (not installed).
- Opening them in LibreOffice (not installed). The ODS chart data binding
  (`xlink:href=".."`, the plot area's `table:cell-range-address`) and
  `draw:z-index` were written from the format's documentation and LibreOffice's
  known output, and are unverified until a file is opened there.
- The owner's sample file `Column Chart_Complete.xlsx` (not on the machine).
  The two sample files are there for the owner to open.
- openpyxl and odfpy reading the files: neither is installed, so the tests that
  use them skipped. Windows and Linux. Desktop
authoring and workbook-Python chart operations are not built. (Desktop
authoring was built later, November 16, 2026:
[Charts desktop authoring](#charts-desktop-authoring--november-16-2026); its
wireframes were signed off November 15.)

## Charts import and view-only display — November 15, 2026

The [design](charts-import-view-design.md) and [plan](charts-import-view-plan.md)
are executed on branch `claude/charts-import-view`, merged to `main` through
pull request 140. They
pull chart import and a view-only desktop display ahead of charts stage 3
authoring and stage 4 export. The [verification evidence](evidence/charts-import-view-verification.txt)
records the commands and results.

Built, and covered by service and desktop tests:
- XLSX and ODS import reads chart parts into drafts and converts them to native
  charts (`import_charts.py`, `xlsx_charts.py`, `ods_charts.py`) through the
  staged whole-workbook path (stage format version 2 with a `charts` table in
  the digest), the inline whole-workbook path and the one-sheet path, where
  `edit` takes `charts`. Receipts report `imported.charts`, `changed_charts`
  and `charts_left_out`. The rules and the `chart.converted` and `chart.skipped`
  vocabulary are in the [compatibility contract](compatibility-v0.md#charts).
- Chart, drawing and relationship parts are read against their own 16 MiB
  allowance per import, each distinct part read and parsed once and only its
  extracted body kept, apart from the package budget; past it charts are
  reported `unreadable`, as is a part whose compressed data is corrupt. An XLSX
  worksheet's charts come only from the drawing its `<drawing r:id>` names. At
  most 256 chart frames are read per import, across all its sheets; once 64
  charts are held no further chart part is read; a draft keeps at most 65
  series. Both streaming readers check cancellation and the deadline for every
  frame. Tests bound this work by count (parts parsed, bodies extracted, drafts
  built) for repeated frames, shared drawings and many drawing relationships.
- Series names and axis titles are cut to 255 characters; a converted chart is
  at most 64 KiB as JSON (else `limit`) and one import's charts at most 1 MiB
  (else `workbook_limit`), and client-supplied records past either cap are
  refused, so a chart can no longer fail an import or push a preview past its
  4 MiB limit.
- Pixel sizes use default cell sizes (64x20 px); a sheet that declares custom
  sizes reports `size_approximate` (on ODS, any declared column-width style).
- The desktop lists a sheet's charts through the existing catalog read, renders
  them through chart jobs and shows the service's SVG in mouse-transparent
  overlays over the grid (`chartlayer.h`, `chartlayer.cpp`). A chart anchored
  in a frozen row or column is pinned in that frozen direction and may extend
  over the scrolling cells. Charts are hidden in a projected list view. A chart
  that cannot be drawn shows a placeholder with the reason. A failed chart list
  read is shown in the window's issue line and read again on the next refresh.
  The import dialog carries charts on "One sheet" and "All sheets" and shows the
  chart count in both reviews; the one-sheet import's status after the edit
  counts its changed cells and charts. A render that failed is rendered again
  when the window refreshes without a change. Qt SVG is now a required linked module (Widgets,
  Network, Svg, Test); [development.md](development.md) lists it.
- The service runs one chart job per workbook, so the layer opens one render
  job at a time (`MaxConcurrentRenders` is 1); a start refused because another
  client's chart job holds the slot backs off and tries again.

Measured through the real service on the reference Mac, with the owner's
sample file `Column Chart_Complete.xlsx` (two worksheets, one clustered and one
stacked column chart): the whole-workbook import and each one-sheet import
create the charts, and their resolved series equal the sheet cells. The chart
SVGs are 2,509 and 3,376 bytes. The whole-file conversion report holds seven
`chart.*` entries (dropped colours, data labels, gap width, gridlines and fonts;
`size_approximate`; one `legend_position`) among 18 entries, and still lists `workbook.feature` `charts` and
`sheet.feature` `drawings` as omitted. The full suite result is in the evidence
file.

The run above predates the owner's decision on the `workbook.feature` `charts`
and `sheet.feature` `drawings` entries, now built: an import no longer reports
`charts`, and reports a sheet's `drawings` only when its drawing held something
besides charts or was not read.

Not verified: the application window on the sample file (overlays over the
grid, the import dialog) was not driven in this run; LibreOffice was not
installed, so no cross-format check ran; Windows and Linux. Chart authoring
(Insert Chart, select, move, resize, delete, edit panel, object browser),
workbook-Python chart operations are not built. Chart export was built later
the same day ([below](#charts-export--november-15-2026)). The stage 3 wireframe session is still owed. (Authoring was built later,
November 16, 2026: [Charts desktop authoring](#charts-desktop-authoring--november-16-2026);
its wireframes were signed off November 15.) CLI one-sheet
import does not exist, so only the SDK and the desktop carry charts on that
path.

## Charts table and saved-query sources — November 13, 2026

The [table and saved-query sources plan](charts-table-query-sources-plan.md) is
executed on branch `claude/charts-table-query-sources`, merged to `main`
through pull request 140.
With it, charts stage 2 is complete. A chart's values, categories or x values
can now come from a column of a structured table (`{"kind": "table", "table",
"column"}`) or a column of a saved query's result (`{"kind": "query", "query",
"column"}`), as well as a range, through REST, the managed CLI and the SDK.
Tables, columns and saved queries are held by identity, a query column by
name. Dropping a table, removing a column or deleting a saved query marks the
chart sources that used them broken and lists the charts in the receipt's
`broken_charts`; nothing is repointed. A table is read whole in stored row
order; filtering and ordering go through a saved query. Each saved query a
chart reads runs once per chart job on a private snapshot copy, bounded by the
chart job's deadline and a 16 MiB in-memory cap, and takes no query job slot.
A table or result longer than the point limit is refused at resolve by name.
Suggest works from a table (`suggest_chart(table=...)`, `charts suggest
--table`); there is no suggestion from a saved query.

Measured on the reference Mac only, through the service:
- Over a 10,000-row table, a one-series line chart resolves in 0.12 s and
  renders in 0.18 s (1.18 MiB result); a four-series chart resolves 40,000
  points in 0.15 s.
- A column chart over a 100-row grouping query resolves and renders in about
  0.06 s. On the same workbook padded with 200,000 cells (0.70 MiB to
  13.3 MiB), it takes about 0.17 s; the query's snapshot copy itself grew from
  2 ms to 22 ms.

Also recorded: the engine's 8 MiB calculation input cap applies to a whole
chart job, because one calculator serves the job.

Open: the desktop, workbook-Python chart operations, XLSX and ODS chart
interchange, and Windows and Linux. See the
[result](charts-stage-2-result.md#table-and-saved-query-sources) and the
as-built [design](charts-design.md) (Draft 0.5).

## Charts stage 2 engine and interfaces (range sources) — November 12, 2026

The [stage 2 plan](charts-stage-2-plan.md) is executed for range sources on
branch `claude/charts-stage-2`. That branch was stacked on
`claude/charts-stage-1`; both were merged to `main` through pull request 140. Charts are a `chart` kind in
`dh_objects` at [native format v8](native-format-v1.md#charts-format-v8). They
are created, changed and deleted by undoable operation actions, follow row and
column edits, and are resolved and rendered to SVG by cancellable 30-second
jobs. They are reachable through REST, the managed CLI (`charts`) and the SDK.
The renderer lays text out against a metrics table for the bundled DejaVu Sans
font.

Measured on the reference Mac only:
- A pie of 1,000 slices loads and paints in 41 ms in Qt, so the pie limit is
  1,000.
- An eight-series line chart over 10,000 rows, four of its eight value columns
  formulas, resolves 80,000 points in 2.0 s.
- Column, bar, line, area and scatter charts each render 10,000 formula points
  in under 1 s, with results of 1.2 to 2.1 MiB.
- One render is limited to 10,000 values so that its result stays under the
  4 MiB job limit.

The capacity run found three defects, each fixed test-first: formula sources
plotted as error gaps, renders overflowing the result limit, and Qt SVG
ignoring the bundled font. The whole-branch review found seven more, also
fixed test-first, among them a formula chain across 1,000-cell slices plotting
as error gaps and an insert that could strand a chart past a size limit.

Open: table and query sources, the desktop, workbook-Python chart operations,
XLSX and ODS chart interchange, and Windows and Linux. See the
[result](charts-stage-2-result.md) and the as-built [design](charts-design.md),
which was Draft 0.4 on November 12. The current as-built design is Draft 0.5,
with table and saved-query sources, built on November 13.

## Charts stage 1 renderer experiment — November 11, 2026

The [charts design](charts-design.md) is approved and its stage 1
[experiment](chart-render-experiment.md) has run on branch
`claude/charts-stage-1`, following the
[stage 1 plan](charts-stage-1-plan.md). It is isolated test code: a
standard-library SVG chart renderer, an optional Qt SVG probe and a benchmark.
No chart feature exists in the service or the desktop.

The plan's thresholds were not all met. Qt takes 393 ms to load and paint a pie
of 10,000 slices (limit 150 ms); every other type passes at 10,000 points. Text
widths pass with a metrics table when the viewer's font is the measured one or
narrower, and overflow by up to 18% under a wide substitute font. By the plan's
rule the result is the QCustomPlot fallback; the result document explains why
the author recommended a pie point limit and a bundled font instead. On
November 12, 2026 the owner accepted both, so stage 2 proceeds on the service
SVG route and the fallback is not taken. Open: the stage 2 plan, including the
choice of font and the pie limit's value, and any measurement on Windows or
Linux.

Evidence: [measurements](evidence/chart-render-experiment.json),
[wide-font run](evidence/chart-render-experiment-verdana.json) and
[rendered charts](evidence/chart-render/).

## Excel fidelity increment 1 — November 11, 2026

Increment 1 of the [Excel fidelity programme](excel-fidelity-plan.md) is built
on local branches `claude/excel-fidelity-1a` to `1e` (not pushed), following the
[task plan](excel-fidelity-increment-1-plan.md). XLSX (transitional and strict)
and ODS imports degrade instead of blocking: unsupported cells and formulas are
kept, converted or left out, every worksheet and workbook feature that is not
imported has an entry, and the structured report reaches REST, the SDK, the CLI
and the desktop review. Import modes are `formulas`, `mixed` and `values`. A
lenient reference scanner keeps references maintained inside formulas DataHorizon
cannot evaluate, and the native `unmaintained` kind (format v7) marks the rest.
A large path streams whole workbooks of up to 1,000,000 cells through upload,
staged preparation, atomic apply (into an empty workbook or as additional sheets),
an export job and download, within limits measured on the reference Mac.

Evidence: [verification](evidence/excel-fidelity-1-verification.txt),
[capacity](evidence/excel-fidelity-1-capacity.json),
[corpus scorecard](evidence/excel-fidelity-scorecard.json),
[specification coverage](excel-spec-coverage.md),
[task 19](evidence/excel-fidelity-1-task19.json) and
[task 21](evidence/excel-fidelity-1-task21.json) records. Open: the corpus has no
Excel-saved or LibreOffice-saved workbook (hand-built approximations only), so
the increment's corpus criterion is not met; the rulings and known limitations,
and the default-detection heuristics, are in
[section 15 of the plan](excel-fidelity-plan.md#15-increment-1-as-built-rulings-and-known-limitations).

A final whole-branch review was fixed on `claude/excel-fidelity-1f`
([record](evidence/excel-fidelity-1-final-fixes.json)): the feature scanners'
accumulators are bounded (`LIMIT` for impossible counts, saturated `at_least`
counts otherwise); a workbook imported in `formulas` mode exports by every route
(XLSX writes formulas DataHorizon cannot evaluate as stored and counts them; ODS
writes the value or an empty cell for a formula OpenFormula cannot carry); the
service removes its staging directory on SIGTERM and SIGINT and sweeps marked
directories of dead services at startup; recovery inspection treats degraded
formulas as valid inputs; every result carries `scope_lines`; and `READ_ONLY`
refusals are `rejected`. The 1,000,000-cell XLSX capacity case was re-measured
with the bounded scanner (section 5.2 of the plan).

## November 8 review remediation

The [review remediation plan](review-remediation-plan.md) is implemented and
verified locally in nine ordered increments. The frozen code is on local branch
`codex/review-remediation`; its commit and exact source fingerprint are recorded
in the [verification record](evidence/review-remediation-verification.json).

Record/list/ordinary spreadsheet exports share a protected writer and recheck
native-file aliases after final review. Durable job sidecars use independent v2
execution identities with conservative legacy recovery. Narrow record/Find scans
use indexed probes and nested deadline/cancellation guards. GUI resume binds a
fresh reviewed state, and active-job close cancels, inspects terminal status and
releases the captured handle, retaining private recovery information when cleanup
is unresolved. Grid and record paste share bounded newline/native decoding.
Action-specific OpenAPI schemas/examples and corrected ODS compatibility reports
match the current supported tier.

[Final qualification](evidence/review-final-qualification.json) passes both CTest
suites: 205 Qt checks and 451 Python tests run (19 optional skips, all covered by
separate isolated validator/capture runs). The repaired workflows pass 23 Cocoa
checks at each scale, native accessibility/Tab checks, visually inspected native
screenshots, independent consumers, relocated installed-app/SDK/service smoke and
archive inventory. Native workflow automation uses Qt widget dialogs; a native
NSAlert automation stall is recorded, and physical/native OS dialog acceptance
remains a manual gate.

Measured cancellation is 6.46 ms for a no-output Find scan and 8.42 ms after a
committed batch on the 319.35-MiB large fixture; all 100,000 sorted rows verify and
service peak RSS is about 54.09 MiB for that workload. Fresh-process/warm viewport
measurements and exact scope are linked in the plan. These do not claim true
OS-cold behavior, universal capacity, or a relaxed large-file opening deadline.
Windows/Linux, screen readers, clean-machine runtime/distribution and the other
milestone/release gates below remain open.

## Current result

The [December 19 verification](#december-19-2026-verification) supersedes
the earlier [hosted baseline](evidence/task1-macos-qualification.json).
The batch summaries below keep their original measurements. See the
[milestone ledger](#milestone-ledger) for the features and limits in the
combined build.

The Qt Widgets/C++ desktop runs against an authenticated localhost Python REST
service. The shared engine owns SQLite transactions, source typing, formulas,
history, operation receipts and explicitly activated Python handlers. The CLI
and thin Python client use the same REST resources. The GUI has no SQLite access.

Native create/open/read-only, recovery files, automatic storage, first Save and
consistent snapshot copies are implemented. Range operations include paste
(all/values/formats), relative formula translation, bounded Cut/Paste, fill,
numeric series and cell history. Sheet add/rename/duplicate/reorder/delete are
available with documented reference and handler restrictions. Styles preserve
source and types. Bounded whole-row/column insertion/deletion moves stored inputs
and styles and adjusts references across sheets, including absolute components
and range expansion/contraction. The desktop confirms history clearing and
reports newly broken references with locations. Explicit list projections support multikey sorting and filters
over the entire declared scope, stable source-coordinate edits, counts and clear.
Scoped find/replace and UTF-8 CSV are implemented within the declared tier.
One File → Import… command detects supported extensions; File → Export… selects
CSV/XLSX/ODS in its file dialog's Format dropdown. Existing options, conversion
reviews and managed operation safeguards apply. [Unified-dialog verification](evidence/unified-dialogs-verification.txt)
passes 102 Qt checks and 257 Python tests (15 optional-binding skips), native
Cocoa scale-2 routing/overwrite flows and installed-app smoke; see [PR #29](https://github.com/hybridmachine/DataHorizon/pull/29).

The Supplies arithmetic is verified: amounts 7, 5, 6; total 18; Pen quantity 6
produces 7.5 and total 20.5. Quantity >2 returns Pen and Folder. Reopen retains
formula source; values export contains 20.5. Formatting renders 20.50.

Whole-workbook XLSX/ODS now preserve supported cross-sheet formulas, sheet names,
order and empty sheets. Import replaces an empty destination in one managed
operation; activated handlers must explicitly opt into the transactional structural
event contract. XLSX shared formulas and explicit ODS cell-style parent chains have
bounded expansion/resolution and independent producer/consumer fixtures. Shared
formulas expand only stored members, so an extent may span the grid; the
streaming reader bounds the groups open at once (65,536 per sheet), not the
sheet total. Read-only
recovery inspection reports bounded input/style/formula-syntax issues without
running code or repairs. The [preceding workbook batch](workbook-next-five.md) records scope,
local qualification/archive tooling and remaining platform/distribution gates.

The [ten spreadsheet increments](spreadsheet-next-ten.md) add thirteen shared
scalar functions (aggregate, logical, IFERROR and decimal rounding tiers), native
percentage formatting with XLSX/ODS mapping, atomic Clear Formatting/Clear All,
independent Fill Down/Right, bounded address ranges, scoped Find Next/Previous
and stored-selection count/sum/average through REST/SDK. Errors, exact input
kinds, transactional hooks and existing size limits remain explicit. Local batch
verification is recorded in [the final evidence](evidence/spreadsheet-batch-verification.txt);
Windows/Linux, accessibility, clean-machine/runtime and distribution gates remain open.

The [editing/list usability batch](editing-lists-next-ten.md) adds bounded
formula-aware Cut, canonical cross-pane selection, first-column and selected
prefix freezing (initially 16 rows/8 columns, now 64/26), stored-input boundary jumps, eight-key/
eight-filter typed editing, ordered filtered values copy/export, local named view
definitions and state-checked Find pages across the full bounded scope. These
remain shared-engine/REST operations and local presentation preferences, with
explicit formula/reference, snapshot, draft, visibility and late-reply limits.
[Batch verification](evidence/editing-batch-verification.txt) records the final
local candidate; this does not qualify Windows/Linux, screen readers, physical
interaction, clean-machine runtime or distribution.

The [formula editing and coverage batch](formula-next-ten.md) adds a shared
function catalog/help, source and cell completion/hints, draft reference picking,
reference/parenthesis cues, scalar text/substring/concatenation functions,
conditional aggregates, typed exact XLOOKUP and snapshot-checked direct syntactic
tracing. Shared resource, type, hook and XLSX/ODS compatibility contracts remain
explicit. [Local verification](evidence/formula-batch-verification.txt) records
this batch; broader formula parity and platform/release gates remain open.

The [follow-on formula coverage batch](formula-coverage-next-ten.md) adds scalar
type/error inspection, lazy IFNA, EXACT, SUBSTITUTE, REPLACE, FIND/SEARCH,
TEXTJOIN, aligned COUNTIFS/SUMIFS and scalar INDEX/exact MATCH. The native editor
executes every catalog example; package reimport recalculates the same examples,
with independent XLSX/ODS consumers and transactional hook rollback fixtures.
[Final local verification](evidence/formula-coverage-batch-verification.txt)
records the frozen candidate, installed relocation and archive. These remain
explicit bounded native tiers, with the full M0–M8 completion criteria unchanged.

The [editing and formatting usability batch](editing-formatting-next-ten.md)
adds F4 reference cycling, cross-sheet draft reference picking, trace navigation,
a unified Format Cells dialog, 0–15-place precision, invariant grouping, explicit
currency labels, portable fonts/RGB text color, individual border edges and a
one-shot range-pattern format painter. Style extensions preserve input types
and formula sources across shared managed edits/history and bounded XLSX/ODS
mappings with explicit loss reports. State-checked style-only REST/SDK snapshots
avoid input evaluation for painter copies. [Final local verification](evidence/editing-formatting-batch-verification.txt)
records the frozen candidate and package checks; all existing M0–M8 and platform/
manual/release completion gates remain open.

The [date/time batch](date-time-next-ten.md) adds strict native date/time/datetime
inputs with transactional v2 upgrades, explicit entry across managed clients,
invariant Format Cells categories, ten calendar/clock functions, a shared UTC
calculation clock, civil arithmetic and typed list ordering/filters. CSV companions
and bounded XLSX/ODS ISO/serial mappings preserve the documented temporal tier.
[Local qualification](evidence/date-time-batch-verification.txt) records this batch;
named-zone/DST parsing, wider Excel coercion/format parity and platform/release gates
remain open. Explicit deterministic locale profiles are covered by the following batch.

The [M3–M5 completion increments](m3-m5-next-ten.md), delivered as PRs #95–104,
add a bounded dependency/result cache, generation-bound background calculations,
opt-in transactional structural events, native v3 portable views and declared-record
UUIDs, reviewed filtered record edits/formula copy/export, explicit locale conversion
and durable cancellable jobs. Shared REST/SDK/CLI operations and Qt controls retain
the managed/direct boundary. [Consolidated evidence](evidence/m3-m5-batch-verification.txt)
records local qualification and measured limits; the milestone ledger below remains
a development-tier assessment, not cross-platform release acceptance.

## Relational feature batch

The ten tasks in the [structured tables and query workbench plan](relational-workbench-plan.md)
are implemented for the bounded local tier. Native v4 tables support reviewed
selection conversion, typed schema/constraints, stable record identities, atomic
managed edits and shared record/cell history. Full-table sort/filter uses indexed,
authenticated keyset pages; native RESTRICT relationships have explicit orphan
inspection/repair. Required transactional hooks run through REST, GUI, CLI and
SDK. Direct SQLite edits refresh without replaying historical handlers.

The Qt workbench includes a Sheets/Tables/Queries browser, typed record editors,
relationships/index review and a read-only SQL pane. SELECT/CTEs, joins,
aggregates and typed named bindings run on private snapshots with complete
bounded disk spools, cancellation and stale-result protection. Native saved
definitions retain explicit defaults/dependencies/shape without executing on
open. Complete table/filter and frozen query exports use protected publication;
the initial CSV/XLSX/ODS tier caps output at 10,000 values including headers and
rejects oversized output without truncation. The later [managed SQL batch](managed-sql-plan.md)
added a separate **Run as Change…** action to the same pane.

[Final integration evidence](evidence/relational-task10.json) records 232 Qt
checks and 571 Python tests (19 optional skips, covered by isolated validator and
capture runs). All 571 Python tests also pass using installed service code and
the pinned bundled CPython 3.13.18 runtime. Relocated installed GUI/CLI/SDK/service
checks cover Customers/Orders, required-rule rollback, generated edits/Undo,
independent edits, orphan repair and complete exports. CSV/openpyxl/odfpy verify
the two baseline records and total 56. Cocoa relational checks pass at scale
requests 1/2, with physical input and spoken accessibility still separate.

On an Apple M1/8-GiB host, the 343.17-MiB native fixture has 300,000 records,
exceeding the 256-MiB service target. All 37,504 filtered IDs match independent
SQLite over 147 pages; indexed REST pages take 3.85–5.17 ms. Native warm page
changes stay below 75 ms, input/heartbeat samples below 50 ms, and cancellation
below 180 ms. Managed edit samples take 1–3 ms with/without an executing query.
Service peak RSS is 48.41 MiB; GUI peaks without screenshots are 170.97/251.34 MiB
at actual Retina ratios 2/4. Capture-inclusive peak at ratio 4 is 332.39 MiB and
is not a pass for the ordinary GUI memory target. Full private snapshot disk
cost is 343.17 MiB per retained job in this workload, in addition to spool/temp
storage; the actual 64-MiB spool-limit probe rejects with no successful partial
result. These are fresh-process/warm-cache observations, not true OS-cold,
eight-workbook, worst-case temporary-disk or universal capacity qualification.

The [manual guide](relational-workbench-manual.md) and local handoff identify the
exact installed app, fixture, rule and artifact hashes. Owner GUI/VoiceOver,
Windows/Linux, clean-machine distribution and existing M1/M7/release gates remain
open; this batch does not close full M8.

## Workbook Python automation batch

The [six-increment automation plan](python-automation-plan.md) implements native
v5 source modules and explicit scalar macro declarations, service-local approval
of an exact workbook/code fingerprint, atomic macro execution, bounded diagnostics
and REST/OpenAPI/CLI/SDK support. Opening/inspection/copy never executes modules.
Required externally activated code/data handlers retain their transactional
contracts. Macro-generated sheet/table edits and hook-generated edits share
rollback and one supported Undo/Redo entry. Durable receipts preserve scalar
results and diagnostics without rerunning Python after an unknown response.

The worker uses ordinary Python module globals and a shared transaction broker;
its two-second spawn/import/execution/broker budget sits inside the five-second
operation budget. Cancellation reaches active writers without queuing behind
path locks. Attached CLI cancellation uses an existing lease rather than opening
a new handle. UTF-8 log tails/tracebacks, frames, typed arguments/results and
module catalogs have explicit bounds. Workers contain crashes/timeouts but are
not a secure sandbox; file/network effects cannot be undone by SQLite rollback.

The [guide](python-automation-guide.md) supplies a reviewed example, exact
operator activation, CLI/SDK usage and a shared-service GUI walkthrough. The
example exercises a required author-defined rule, generated edits, result
lookup, Undo/Redo and rejection with complete rollback. Final results and artifact
identity are in [the integration evidence](evidence/python-automation-task6.json).
Qt code editing, automatic workbook event bindings, custom formula functions,
package installation, durable external-effect jobs and production remote access
retain separate contracts. Physical GUI/VoiceOver and existing platform/release
gates remain open.

## Python workspace batch

The [workspace design](python-workspace-design.md) introduced native v6
names and event bindings. The initial 256 range names expanded to 1,024
defined names in v13, including sheet scopes and expressions.
Event bindings attach a top-level workbook function to
`cell_change` (sheet, range or name scope) or `table_change` (table scope),
up to 16, and are covered by the code fingerprint; a workbook without bindings
keeps its previous fingerprint. Approved bindings run inside every managed edit
in scope, after the external handler, and reject the whole edit with
`BINDING_FAILED`/`BINDING_TIMEOUT`; required bindings that cannot run reject with
`BINDING_NOT_APPROVED`/`BINDING_UNAVAILABLE`, optional ones are skipped with a
notice. Structural rewrites do not call them. The broker context accepts
sheet-qualified addresses and names (`get`, `value`, `set`, `values`). A
service started with `--owner-channel` accepts approval lines from its parent
over standard input only. Names and bindings have REST/OpenAPI, CLI and SDK
operations.

The desktop adds Tools ▸ Python workspace: a separate window with modules,
an editor with find and bounded completion, macro declarations, Pick from
sheet, a Names panel, Review & approve, Run/Output/Events tabs, and protected
local drafts. The address box shows and accepts names and Data ▸ Name manager…
manages them. Rejected grid edits keep their draft and name the rule.

The final fix wave (November 11, 2026) reports rules broken by a name delete,
a table drop, or a structural edit or sheet delete that breaks a name in the
receipt's `broken_bindings` and in Issues, and the name-delete confirmation
lists the rules scoped to the name. New R1C1-style names are rejected. Main
window commands that could change the workbook are disabled while Pick from
sheet is armed. Selection XLSX/ODS/CSV export reports list names and rules as
native-only omissions. The `name_save` schema no longer requires `reference`
for a rename.

[Task 16 evidence](evidence/python-workspace-task16.json) records 708 Python
tests (22 optional skips), 232 desktop and 70 workspace Qt checks, package
install and smoke, and the [Supplies example](python-workspace-guide.md) on
the installed bundled CPython 3.13.18 runtime: total 18 → 20.5, Undo to 18, a
`Below zero` rollback and a rejected -1 edit. A 13-step Cocoa scenario drives
the real workspace window through the storyboard at scale requests 1 and 2 with
synthetic QTest input. The full native acceptance run did not complete in that
session because its existing job-dialog activation check failed; the
storyboard has not been performed by a person in the installed application.

Formulas and [whole-workbook XLSX/ODS transfers](compatibility-v0.md#defined-expression-origins-in-xlsx-and-ods)
now support defined names within the documented limits. Open workspace
items include Python custom worksheet functions, package installation,
structure, workbook-open and code events for bindings, user-controllable
binding order, an approval diff, changed-cell highlighting, docking,
crash-persistent drafts, tables-view cancellation and a list of affected
rules in the table-drop confirmation.

## Milestone ledger

The [December 19 full run](#december-19-2026-verification) covers the
combined preview. The linked feature reports document their own workloads
and limits.

| Increment | Evidence and scope | Remaining before full milestone closure |
| --- | --- | --- |
| M0 | [Initial contracts](initial-contracts.md), [compatibility](compatibility-v0.md), keyboard and state rules, numeric budgets and [native formats v1–v18](native-format-v1.md). New files start at v9. Managed writes upgrade older files as needed. Undo keeps the newer format. | Resolve deferred cases at their named milestones. Historical PDFs describe the original plan. |
| M1 | Qt Widgets/C++17, service and worker experiments, [SQLite capture comparison](sqlite-capture-experiment.md), [capacity](macos-capacity-qualification.md), [opening](native-opening-performance.md) and [grid measurements](grid-frozen-row-experiment.md). The service uses standard-library TEMP triggers for managed SQL writes. APSW remains an experiment. | Production runtime and capture decisions, OS-cold measurements and platform performance acceptance. |
| M2 | GUI, CLI and SDK share authenticated REST operations, OpenAPI examples, transaction receipts, stale-state and read-only checks, restart and unknown-outcome recovery. Direct SQLite changes refresh without replaying skipped handlers. | Broader failure injection, service lifecycle hardening and clean-machine packaging. |
| M3 | Typed entries, 495 catalog functions, [stored results and background calculation](calculation-stage-5-plan.md), transactional hook reads, [range, expression and LAMBDA names](excel-fidelity-increment-8a-plan.md), structured references, [dynamic spills and fixed arrays](excel-fidelity-increment-8b-plan.md). | Broader Excel function, coercion, reference and array coverage, native usability and platform acceptance. |
| M4 | Formula-aware moves, fill, history and structural edits with opt-in structural hooks. Native geometry, styles, custom formats, portable views, [links, comments and rich text](excel-fidelity-increment-5-plan.md), [validation](excel-fidelity-increment-6-plan.md) and [conditional formatting](excel-fidelity-increment-7-plan.md). | Full reference transformations, wider presentation fidelity, platform conventions and screen-reader acceptance. |
| M5 | [Bounded lists and persistent record IDs](m3-m5-next-ten.md), external-edit reconciliation, reviewed bulk edits, formula-preserving filtered transfer, explicit locale conversion, durable atomic or batched jobs, sort and search paging, cancellation. | Wider locale, timezone and duration policies, larger scopes, production job scheduling, opening performance and manual acceptance. |
| M6 | Native snapshots, integrity checks, recovery and external refresh. CSV transfers tabular data. [Reviewed XLSX/ODS transfers](compatibility-v0.md) support defined names (v13), attachments (v14), validation (v15), conditional formatting (v16) and fixed arrays (v17). XLSX supports selected dynamic arrays. [Stable Calc](calc-stable-interchange.md) covers both formats and [Windows Excel](excel-interchange.md) covers selected XLSX examples. | Cleared Excel-saved corpus, [fidelity gaps](excel-spec-coverage.md), broader disk, permission and power-loss recovery and follow-up execution semantics. |
| M7 | Automated macOS Release tests, native scale requests 1 and 2 and relocated smoke using external Python. The [bundled runtime baseline](macos-distribution.md) has separate local evidence. DataHorizon components use GPL-3.0-only. | Windows/Linux desktop qualification, physical input, screen readers, high DPI, clean-machine installers, signing, notarization and distribution review. |
| M8 | Structured tables, indexes, relationships, saved read-only queries and [managed SQL writes](managed-sql-plan.md) with preview, hooks, Undo/Redo and receipts. [Workbook modules](python-automation-plan.md), sibling imports, atomic macros, `ctx.sql()`, approved cell/table bindings, [Python workspace](python-workspace-guide.md) and [defined names in formulas and interchange](compatibility-v0.md#defined-expression-origins-in-xlsx-and-ods). | Structure, open and code binding events, Python worksheet functions and packages, durable external effects, remote TLS/mTLS/password access, physical workspace and VoiceOver acceptance and remaining foundation gates. |

Later-stage facilities in this preview are bounded development slices. They do
not waive the dependencies or completion criteria in the implementation plan.

## Evidence

The original review used CMake 4.4.2, Apple Clang 17, Qt 6.12.0 and Python
3.14.6 on Apple Silicon running macOS 26.6.2. Tests exercise
actual REST and child processes; no substitute in-process GUI database path is
used. The automated suite includes:

- Atomic multi-cell validation, hook-generated edits, required load/timeout
  failures, rollback, no-op change coalescing, Undo/Redo and source retention.
- Durable operation deduplication/status, external source edits without handler
  replay, stale-write rejection, schema/trigger rejection, read-only access and
  consistent snapshot copies.
- Formula errors/recovery, lazy IF, absolute/cross-sheet references, bounded
  distant reads and long-text/calculation/export limits.
- Range offsets, overlapping moves, rejected Cut destination retaining its
  source, numeric series, sheet duplication/order, source-preserving styles,
  full list scope, projected targets and scoped Replace All.
- REST/SDK/CLI parity with the same required handler, authentication/origin
  rejection, CSV preview, headless file CLI and independent client handles.
- Qt model invariants on a bounded instance; actual Supplies edits, source-bar
  Save/Escape, Undo, formatted results, projected source targets, far-address
  navigation, required-hook rejection and a closable startup failure.

The original review regression evidence includes 127 Python tests and 68 Qt contract cases.
[Python test output](evidence/service-tests.txt),
[desktop test output](evidence/desktop-tests.txt),
[desktop process resources](evidence/desktop-resources.txt), and
[rendered Supplies window](evidence/desktop-supplies.png) are saved locally.
The [combined CTest result](evidence/verification.txt) and
[installed native-app smoke result](evidence/package-smoke.txt) are also recorded.
The screenshot uses Qt's offscreen platform and does not certify native platform
appearance. Qt warnings about offscreen size hints are expected test output.

[Benchmark JSON](evidence/local-benchmark.json) records a 390,001-cell dataset:
100k sparse cells, 10k dense cells and 280k one-KiB text cells. Its SQLite disk
size exceeds the declared 256 MiB service memory target. Warm/distant/dense/disk
viewports and edit acknowledgement use 100 authenticated REST requests each.
The report includes driver/service peak RSS and explicit missing measurements.
These results do not promise an unlimited workbook or every dense address-space
shape. The cache has both tile-count and estimated-byte limits; memory targets
apply to the measured workload, not all possible active workbook combinations.

`cmake --install build --prefix build/package` deploys Qt and service sources.
`python3 tests/package_smoke.py build/package` exercises a real installed native
application, managed edit and calculation using an ephemeral workbook. Python
remains separately installed. This is an install smoke, not clean-machine or
distribution qualification. The [build workflow](../../.github/workflows/build.yml)
defaults to macOS. A manual run can request all platforms. The historical
Windows/macOS/Linux matrix is recorded in
[PR #1](https://github.com/hybridmachine/DataHorizon/pull/1), following commit
08d1d81's absolute Qt deployment prefix correction.
The installed smoke uses the bundled native platform plugin (Cocoa here);
the optional Linux job uses Xvfb. Unit/interaction tests use offscreen Qt.

## Next dependencies

The [spreadsheet increments](spreadsheet-next-ten.md) through PR #44 and the
[editing/list usability batch](editing-lists-next-ten.md) through PR #54 are complete
within their declared development tiers, each with local verification and a
separate reviewed/merged PR. The [following M3–M5 batch](m3-m5-next-ten.md)
implements bounded dependency/background calculations, hook-aware structure, portable
views/record identity, filtered formula operations, explicit locale/temporal conversion
and durable large-operation jobs. Broader compatibility, scale and production models
remain in the ledger. Native keyboard/accessibility
and Windows/Linux qualification remain required before a cross-platform release.

The [workbook compatibility/recovery/qualification increments](workbook-next-five.md)
now add bounded whole-workbook XLSX/ODS with atomic empty-destination import and
consistent multi-sheet export, XLSX shared-formula expansion, ODS parent-cell-style
resolution and independent producer/consumer fixtures. Recovery inspection now
reports bounded input/style/formula-syntax issues; real SQLite capacity/read-only
and Qt atomic-save crash fixtures cover additional failures. The local qualification
driver adds native scale-1/2 automation, relocated install/missing-service checks and
an inventoried development archive. Windows/Linux/manual/clean-machine/signing and
runtime distribution gates remain open. The batch used local checks while
hosted Actions credits were exhausted.

The [next interchange/recovery increments](interchange-next-five.md) begin with
cancellable, bounded CSV preparation jobs, XLSX input/formula/style and ODS
interchange, plus bounded native integrity/inspection and process-crash recovery. Progress and result discard precede
an explicit atomic managed Apply; no chunked commits or larger limits are claimed. Each increment was locally
verified and reviewed before sequential merge. Hosted checks were unavailable
for that batch. [Final local verification](evidence/interchange-verification.txt)
passes 257 Python tests without optional-binding skips, 94 Qt checks, Cocoa
scales 1/2, native interchange/recovery flows and installed-app smoke. See the
conversion tiers and remaining gates in that ledger.


The next [five editing and CSV increments](editing-csv-next-five.md) continue
everyday features. Sheet rename now retargets parsed qualified name references
while preserving stable sheet identity, styles and literal Text. Unsupported
syntax, limits and active required handlers reject atomically; history clearing
and the remaining structure-event contract are explicit.
Sheet duplication now preserves other-sheet targets and retargets explicit
self-references, including stable UUID references, in the copy alone. It
preflights at most 10,000 stored cells/8 MiB before creating the new sheet.
Sheet deletion now atomically removes bounded stored cells and permanently
breaks surviving name/UUID references, reporting the affected formula locations.
Deleted and rewritten cells share the ordinary operation budget.
CSV import now offers strict encoding and delimiter controls with service-side
byte decoding and bounded parsed previews. Explicit Number/Boolean and date-to-ISO
Text column choices now support header preservation, conversion errors and
ambiguity reports. Reviewed typed imports use one managed edit with history and
required hooks; failed conversions disable Apply until corrected explicitly.
[Final local evidence](evidence/editing-csv-verification.txt) passes 227 Python
tests without skips in the optional-binding environment and 89 Qt checks, Cocoa
scales 1/2, native typing/correction flows and installed-app smoke. Hosted jobs
did not start for this batch.

The user prioritized [five everyday spreadsheet increments](everyday-next-five.md)
after PR #13. Text wrapping and all-cell borders now use native managed styles, with bounded loaded
viewport measurement. Row/column dimensions now have local per-workbook/sheet preferences, source-row
projection mapping, bounded visible-text fit and reset controls. Hide/unhide adds
local source-coordinate preferences, header gap markers, persistent recovery
controls and hidden-rectangle guards. Freeze top row adds an editable, shared-cache
row view with synchronized headers/columns, keyboard navigation and saved local
state; projected lists and hidden row 1 temporarily suspend it.
[Final local verification](evidence/everyday-verification.txt) passes 198 Python
tests in the optional-binding environment, 82 Qt checks, native Cocoa scales 1/2,
the existing grid benchmark and installed-app smoke. Native scale 1/2 keyboard, editor accessibility and modal
cancellation checks passed locally. Hosted results were pending for this batch.

The [five qualification increments](qualification-next-five.md) now implement
native-platform automation, cache/RSS measurement, HTTP admission, worker
lifecycle hardening and an optional native capture-binding comparison. Native Qt
acceptance now has an executable that checks the real REST-backed window at
scale factors 1/2 with keyboard/clipboard, accessible names/extent and geometry
checks. CI collects JSON and screenshots using Cocoa by default or
Cocoa, Windows and Xcb in the optional all-platform run.
Physical input, screen-reader navigation and native dialogs remain unqualified.
The cache/RSS increment adds 100 fresh-process and warm REST measurements over
a generated 1.27-GB workbook, per-process service peaks and GUI peak RSS. See
[the measured scope](qualification-next-five.md#cache-and-rss-evidence).
OS-cold caches remain unqualified. Hosted checks were unavailable at the time. Local verification and sequential
merges covered this batch.
HTTP admission now bounds handler concurrency, total slow-request reads and
aggregate headers, with real-socket saturation/recovery tests that preserve
durable operation outcomes. See [the contract](initial-contracts.md#jobs-limits-and-evidence).
Worker lifecycle hardening now closes process/pipe resources on startup and
protocol failures, bounds JSON broker messages, and keeps blocked pipe I/O off
the transaction thread. Repeated crash/recovery checks preserve hook rollback
and receipt semantics; [scope and limits](qualification-next-five.md#python-worker-lifecycle).
The optional [native capture comparison](native-capture-binding.md) adds APSW
preupdate images, bounded failure/rollback and direct-access evidence alongside
the TEMP journal. The preview keeps stdlib SQLite; managed SQL remains disabled.

The five bounded M1 experiment slices, including the
[toolchain/packaging baseline](toolchain-packaging-baseline.md), now have
repeatable evidence. Next are the remaining native-platform acceptance,
OS-cold cache and broader RSS qualification, plus production framework/runtime
and capture-binding adoption decisions. The bounded
[Qt grid/frozen-row display](grid-frozen-row-experiment.md),
[native storage](native-storage-experiment.md),
[SQLite capture](sqlite-capture-experiment.md) and
[service/Python execution](service-execution-experiment.md) comparisons are recorded below.
Finish the remaining M1 experiments and native platform acceptance. Extend the
bounded M4 structural tier to additional operations and hook-aware events only
with explicit contracts and destructive-operation fixtures. Then finish list/CSV typing and explicit jobs,
followed by independent XLSX/ODS fidelity stages and failure recovery. Full
desktop acceptance and licensing/runtime distribution decisions precede a
public preview. M8 remains a later set of independently designed increments.

## Foundation benchmarks and bounded structural editing

The new [formula-chain evidence](evidence/formula-benchmark.json) records 100
fresh REST reads per chain length: p95 0.664/1.169/1.800 ms at 16/64/128 cells,
with the 129-cell chain producing the declared #LIMIT! result. Editing a seed
and reading fresh results measured p95 2.813 ms. These are synchronous snapshot
calculations, not evidence for background calculation or a dependency index.

The [native Cocoa measurements](evidence/desktop-benchmark-native.json) record
100 scrolling viewports (p95 32.131 ms), 100 distant jumps (p95 30.278 ms), and a
14.674-ms maximum observed event-loop gap. Synthetic address input was dispatched
during reads. [Offscreen evidence](evidence/desktop-benchmark-offscreen.json) is
also retained for comparison with the CI harness. These runs do not qualify
screen readers, physical input/compositor latency, high DPI, cold OS caches,
memory on every workload or native Windows/Linux interaction. CI collects
formula and offscreen Qt JSON artifacts on all three supported systems.

The scroll harness reproduced a viewport that never finished loading beyond the
16-tile cache limit. Arbitrary-key eviction could repeatedly remove another
visible tile. Minimum per-tile charges now let QCache enforce both count and
byte limits with its LRU policy. The scrolling regression fails with the previous
policy and passes with the fix.

The row/column engine, REST schemas, SDK/CLI parity and four Sheet menu commands
share the [structural contract](initial-contracts.md). Verification covers
absolute/cross-sheet/UUID references, inherited and reversed ranges, NULL/Text
and styles, durable deduplication, unsupported syntax, grid overflow, deadlines,
injected write failure and confirmation-state races. The formula range tests
compare deletion shapes against independently enumerated surviving cells.
Current checks pass 146 Python tests and 71 Qt contract cases (73 Qt checks
including suite setup and cleanup), plus the installed native-app smoke.
Active required handlers and projected structural edits remain explicitly
unsupported; successful structural edits clear history. See the
[increment verification](evidence/foundation-verification.txt) for current
checks. M1 and M4 remain open for the ledger's remaining criteria.

The PR #3 review reproduced parenthesized range endpoints losing inherited sheet
scope on insertion and becoming broken scalars instead of contracting on deletion.
Structural transformation now walks the calculator's parsed ranges with optional
source offsets, retaining parentheses and spelling for surviving references and
replacing wholly broken ranges with one valid `#REF!` expression. Regressions
cover both axes, reversed and nested endpoints, sheet UUIDs, calculated totals,
warning counts and reopen; the deletion oracle covers 8,232 overlap/parenthesis
cases. Non-reference range endpoints reject with a durable rollback receipt.

Managed SQL support matrix for this tier: SELECT/DDL/DML/PRAGMA/ATTACH/transaction
control through an application SQL resource are all unavailable. No statement
is silently run outside hooks. Ordinary external SQLite cell changes are tested
and intentionally supported; reserved schema/metadata changes are rejected on
managed refresh. Proving capture for triggers/cascades/upsert/replace is still
required before the first managed SQL mutation can be exposed. The bounded
experiment below supplies initial capture evidence; engine integration remains
unqualified.

## M1 SQLite capture comparison — November 3, 2026

The [isolated experiment](sqlite-capture-experiment.md) compares explicit
known-target stdlib edits with a TEMP trigger journal. Its 18 SQL cases replay
typed old/new images against independent before/after snapshots, including
WITHOUT ROWID/composite keys, upsert/replacement, triggers, cascades and CTEs.
Sixteen contract tests verify atomic failure, deferred COMMIT failure,
cancellation, savepoints, event/byte limits, reserved-state protection and
callback-free independent access. Snapshot copies omit the connection-local
journal. [Local JSON evidence](evidence/sqlite-capture-benchmark.json) includes
100 warm in-memory samples, compile options and typed images; CI now collects
the same report on each platform. Hosted results remain uninspected.
[Full local verification](evidence/sqlite-capture-verification.txt) passes
162 Python tests and 73 Qt checks including suite setup/cleanup.

Executable negative controls show RETURNING/changes() missing cascade rows and
replacement deletes missing when recursive triggers are disabled. Keep explicit
engine operations for the preview. The journal is only a candidate for a
restricted SQL prototype; native preupdate/session bindings, arbitrary schemas,
Python hooks, history, receipts and result limits need separate qualification.
Managed SQL stays unavailable. M1 remains open.

## M1 service/Python execution comparison — November 4, 2026

The [second experiment](service-execution-experiment.md) sends identical bounded
engine operations through threaded HTTP and serial WSGI, and compares spawned
brokered workers with an inline fast-code baseline. Both transports commit
generated edits atomically and retain durable rollback receipts after handler
exceptions, process exit and timeout. Disconnect/reopen reconciles committed
receipts without rerunning hooks. Authentication rejects before mutation.
[Local timing/outcome evidence](evidence/service-execution-benchmark.json) is
repeatable in CI; [Python verification](evidence/service-execution-verification.txt)
includes three new contract tests. Keep the current threaded localhost service
and spawned broker for this development tier; inline cannot provide worker
containment. Public job cancellation and production framework/runtime choices
remain open. PR #4's capture artifacts were also inspected on all three hosted
platforms before its merge; its duplicate macOS suite timeout passed on retry.
The next PR reproduced that whole-suite macOS timeout without assertion
failures while an identical run passed. macOS now has the same 180-second
desktop suite budget as Windows; individual operation/hook deadlines are
unchanged. The Python suite passes all 165 tests locally.

## M1 native representation validation — November 4, 2026

The [storage experiment](native-storage-experiment.md) verifies typed inputs,
formula-source/derived separation, styled blanks, stable identities, snapshots,
external insertion/refresh without handler replay, durable stale-write rejection
and unsupported version/schema boundaries. Four 10,000-cell fixtures compare
native WITHOUT ROWID and isolated rowid layouts with sparse/dense addresses.
[Local JSON](evidence/native-storage-benchmark.json) records sizes, query plans
and 100 warm reads; the [Python suite](evidence/native-storage-verification.txt)
includes two new contract tests. Keep native format v1 unchanged. Advanced
storage, migration, cold-cache, RSS and production durability remain unqualified.
CI collects equivalent platform reports; PR #5's Linux/macOS worker failure and
receipt artifacts were inspected before its fully green merge.

## M1 Qt grid/frozen-row display experiment — November 4, 2026

The [grid experiment](grid-frozen-row-experiment.md) extends the existing Qt
harness with 100 frozen-header/body scroll samples, horizontal alignment,
column/row resizing, narrower windows, synthetic input and zero-edit checks.
It shares the real model/cache and reports live charges, request counts and
screenshots. The read-only probe remains outside the installed app; production
freeze interactions and persisted view state remain M4 work.

Screenshot inspection reproduced a display probe moving offscreen; a sibling
view and visibility regression correct it. A real-service input regression also
reproduced background tile replies overwriting the address being typed. The
desktop now preserves that focused draft until valid submission. The model,
visibility and input regressions accompany full-suite verification. See
[native](evidence/grid-benchmark-native.json),
[offscreen](evidence/grid-benchmark-offscreen.json) and
[verification](evidence/grid-experiment-verification.txt) evidence. M1 still
requires its toolchain baseline and remaining native/cold-cache qualification.

## M1 toolchain/packaging baseline — November 4, 2026

The [baseline](toolchain-packaging-baseline.md) records C++17/Qt Widgets, CMake
3.24+, Python 3.11+ and the current native build/test/install arrangement.
CMake emits actual compiler/generator/Qt/interpreter metadata; the report
verifies it against runtime/grid artifacts and generated test budgets. A
[local report](evidence/toolchain-benchmark.json) records the working host.
The original Python 3.11 jobs ran the complete Python suite on three hosted
systems and recorded runtime and SQLite versions. Desktop jobs used Qt
6.8.3 and Python 3.13. The current default platform is macOS. The first four PR cycles were reviewed, verified and merged;
their M1 evidence remains bounded and does not close native/release acceptance.
Python bundling and licensing were addressed in the [November 9 baseline](#november-9-macos-distribution-baseline). Clean-machine installers and signing
remain open. All PR #7 platform grid artifacts were inspected before merge.
The new explicit Windows interpreter path exposed C++ escape sequences when
embedded in the desktop launcher. Normalize native separators for the compiled
definition; keep the selected interpreter for CTest/SDK. A focused startup
contract now passes in six seconds. The remaining silent suite timeouts are
budgeted separately: a passing full Windows desktop suite took 171.77 seconds
after two 180-second timeouts, so its whole-suite limit is now 300 seconds.
Operation, hook and request deadlines remain unchanged; macOS/Linux suite
budgets are unchanged. Failure artifacts and the focused startup check remain.

## Review corrections — November 1, 2026

All 16 initial review findings have targeted fixes and regression coverage:
CSV previews capture and validate their original target; service crashes permit
restart/reconciliation or warned exit with a durable client record; editors
preserve long sources and drafts; Windows recovery paths normalize separators;
Cut rejects special paste modes; malformed/truncated receipts retain operation
IDs and block further writes; CLI apply accepts the JSON sheet; receipt paths
encode/decode opaque operation IDs; style-only changes preserve blank inputs
and coalesce events by input; clipboard blanks and formula errors retain their
semantics; CSV numbers round-trip; and blank comparisons remain cell-local.
Late mutation/lookup callbacks are associated with their captured operation ID,
and metadata refreshes cannot overwrite a reopened workbook's handle.

The next 11 review findings also have regression coverage: display replacement
preserves Text and rejects implicit numeric/formula conversion; the initial
command-line workbook opens once; restart preserves drafts at their original
coordinates for explicit review; empty lists have no editor target; Copy/Cut
supports 10,000 cells through a consistent clipboard resource; bounded viewport
previews and state-checked full-input reads keep long cells editable; invalid
CLI addresses produce JSON errors; sheet deletion checks the cell budget before
cascading; extreme references and range comparisons remain cell-local errors;
and the SDK parity test now verifies an actual HOOK_FAILED rollback after refresh.

Additional review cycle 1 addressed seven substantive findings. CSV export
rejects the current native workbook and its aliases; direct SQL honors explicit
read-only mode and returns structured storage errors; receipt deduplication is
rechecked under the writer lock without misclassifying an existing outcome;
new and duplicated sheets append after position gaps; list/search/export reads
refresh external state within their read transactions; CSV limits include the
serialized response and blank-record count. Regressions inject commits at the
receipt-lookup/writer-lock and initial-refresh/read-transaction boundaries.

Additional review cycle 2 published no inline issues, but its summary named
three unpublished concerns. All three were reproduced and fixed: GUI edits and
recovered drafts retain explicit Text typing; range/clipboard byte limits count
the complete JSON envelope and array separators; non-finite numeric literals
become #NUM! before scalar operations can consume them, while lazy IF retains
its selected-branch semantics. Boundary and editor regressions cover these cases.

Additional review cycle 3 also published no inline issues, but named omitted
concerns about overflow, pasted values and receipt consistency. Reproductions
confirmed three defects and targeted fixes: SUM rejects overflowing intermediate
totals before callers can hide them; full paste preserves stored input kinds
independently of Text formatting; failure receipts commit under the original
writer lock after savepoint rollback, preventing another service from claiming
the ID in between. Receipt-storage failure injection verifies an unknown outcome
and transaction cleanup. The first three-cycle limit was reached here; the user
subsequently authorized two more cycles with the same cosmetic-only stopping rule.

Additional review cycle 4 published no inline issues, but named moderate
concerns about asynchronous state, edit recovery and transport errors. Targeted
fixes discard callbacks from replaced transport sessions, retain rejected and
interrupted in-cell drafts for correction/review at their original coordinates,
preserve reviewed state/sheet preconditions through submission, and report HTTP
failures even when their JSON message is empty. Missing receipts return an
unknown outcome with the operation ID; failed SDK lookups retain the pending
operation. Delayed socket replies, HTTP failures, restart/rejection recovery and
stale reviewed-operation regressions exercise these paths.
The CI rerun encountered GitHub's macOS 14 retirement brownout before checkout;
the matrix now uses `macos-15`, following the
[runner retirement notice](https://github.com/actions/runner-images/issues/13518).
That image exposed the upstream
[slow reverse-DNS lookup](https://github.com/actions/setup-python/issues/1223)
in Python HTTPServer startup. The loopback service now binds numerically and
sets its fixed local server name without DNS; a regression denies hostname lookup
during construction. Startup and test timeouts are unchanged.

Additional review cycle 5 named a confirmation-target race despite posting no
inline issues. Desktop operations now capture workbook, sheet and state before
their dialogs and retain those preconditions through editor resolution and
submission. Sheet management, numeric fill, formatting, CSV export, list review
and recovered-draft confirmation use the captured context. A real two-service
regression removes the original sheet while its deletion dialog is open,
refreshes the desktop to another sheet, confirms the old dialog, and verifies
that no new deletion is submitted. This completes the two newly authorized
cycles; final fixes are validated without requesting another review.

The user authorized another two review/fix cycles after cycle 5. Cycle 6
returned four substantive findings. External and native clipboard payloads are
now bounded before matrix construction; the REST client rejects oversized
serialized requests locally with a known, asynchronous rejection. Direct SQL
encodes BLOB results as typed base64 JSON. Undo/Redo resolves targets from
recorded history without requiring a sheet named Sheet1. Formula tokenization
distinguishes digit-bearing function names from cell references during
evaluation and copying. Regressions cover each behavior.

Cycle 6 also includes a recovery regression for a draft whose original sheet was removed
while the service was stopped. Its input remains visible and modified after
reopening; submission cannot use the fallback sheet, and later edits require an
explicit discard. The draft stays available for copying until that choice.

Cycle 7 posted no new inline issues, but its summary raised a critical CSV
import-target race and editing/resource concerns. A two-service regression
reproduced a CSV import into another sheet after the original sheet was removed
while the file picker was open. Imports now capture workbook, sheet, state and
coordinates before draft resolution and file selection, validate them after
each modal step, and pass them explicitly through preview and submission.
An active in-cell draft is retained for Save/Discard/Cancel before import starts;
Cancel preserves its input without submitting an import. CSV file reads are
bounded during reading as well as by the initial size check. The reproduced
race now cancels with no mutation. This completes the two further authorized
cycles; final fixes are validated without requesting an eighth review.

The user then authorized two further cycles. Cycle 8 published no inline issues
but named omitted findings about reference detection, Enter navigation and
boolean validation. Confirmed fixes distinguish literal exclamation marks from
sheet references while retaining restrictions on real quoted references;
reject non-boolean open and clear/style flags without creating files or
partially editing cells; and move Enter/Shift+Enter selection only after a
confirmed commit. Save keeps its cell, rejection retains its target and draft,
and sorted-list navigation follows the originally intended next source row.
An independent regression also reproduced closing over an active in-cell draft
without a discard prompt. Open and Close now capture those drafts and preserve
them visibly when discard is declined. The regression suite covers both paths.

Cycle 9 posted no new inline issues but identified a critical retry/admission
race. A real two-service regression pauses the original transaction before
commit, makes an identical retry time out on the writer lock, and verifies that
the SDK stays pending until the original commit is reconciled. Unconfirmed
admission failures now return the operation ID with an unknown outcome and
release any acquired transaction. Desktop and SDK mutation errors need a
matching terminal operation ID before unlocking writes; a generic rejection is
insufficient. Local SDK read-only and size checks fail before transmission
without creating a pending write. Failure injection covers admission cleanup;
a Qt socket fixture checks generic-error recovery records and blocked editing.
This completes the two further authorized cycles. Final fixes are validated
without requesting another review.

The user authorized two further cycles. Cycle 10 published no inline issues but
identified validation paths that rolled back without durable failure receipts,
leaving the SDK pending indefinitely. Malformed styles, ordering, clipboard
sources/values/origins, series steps, labels, sheet identifiers and Unicode now
return explicit validation failures. Unexpected failures after admission also
record a durable rollback receipt after savepoint rollback; replay does not
execute the request again. Invalid operation IDs fail SDK preflight. Long
integer sources retain the exact numeric boundary without Python's integer-text
conversion limit. An independent Qt regression found that range actions could
commit before resolving an active cell draft. Common submission now captures
that draft first: Cancel submits nothing and leaves the input editable. The
long-input regression now exercises actual editor commit signals.

Cycle 11 posted no inline issues but raised service-launch security, formula
correctness and resource-lifecycle concerns. Marker-file regressions reproduced
owned services importing code from the working directory and ambient
PYTHONPATH before any handler activation. Desktop and SDK launch by absolute
trusted path in Python isolated mode; hostile-directory tests also verify
explicit required hooks still execute normally. Failed opens now publish no
unreturned handle and close a new engine if metadata loading fails; existing
leases remain valid. Runtime formula recursion is #LIMIT!, with unrelated cells
still calculated in the same viewport. Installed native smoke and the complete
suite verify the final behavior. This completes the two further authorized
cycles; final fixes are validated without requesting another review.

The user authorized two further cycles. Cycle 12 published no inline issues but
identified formula error literals being mistaken for cross-sheet references. A
copy/paste regression reproduced #REF! unexpectedly blocking sheet rename,
duplication and deletion. Reference detection now skips known formula error
literals while retaining restrictions for real sheet separators and unclassified
exclamation marks. The regression verifies all three operations preserve the
broken formula and its error. Additional cases cover errors inside expressions,
quoted names and actual sheet references adjacent to error literals.

Cycle 13 published no inline issues but raised proxy-mediated exposure of local
credentials and workbook contents. A capture-server regression confirmed the
SDK sent its bearer token through an ambient HTTP proxy. The SDK and managed
CLI now use a private proxy-disabled opener; Qt also explicitly disables proxies.
Redirect regressions reproduced SDK credential forwarding and Qt forwarding of
a redirected POST. Both transports now reject redirects, discard redirect bodies
as receipts and preserve pending mutation IDs. Tests cover SDK/CLI edits with
ambient proxies, HTTP redirect variants and a Qt redirect carrying a forged
rollback receipt. This completes the two further authorized cycles; final fixes
are validated without requesting another review.

The user authorized two further cycles. Cycle 14 published no inline issues but
identified unhandled HTTP failures, premature SQL output and incomplete API
operation schemas. A truncated real HTTP reply now produces a structured CLI
error. Direct SQL serializes within its transaction and prints rows only after
successful commit; a held SQLite read lock reproduces commit failure without
false success output, and serialization failure still rolls back. OpenAPI now
defines every action's arguments and required fields, typed POST bodies, bounds
and examples; the explorer selects action examples. Integration tests execute
all advertised operation examples with current IDs/state, and the specification
is checked with an OpenAPI validator.

Cycle 15 published one high-severity issue: WITH-prefixed direct SQL could commit
before serialization failed because Python did not implicitly open a transaction.
The CLI now explicitly owns the transaction through serialization and commit.
A SQLite authorizer rejects user transaction controls, savepoints, PRAGMA and
attachment commands; commands such as VACUUM that require autocommit fail in the
owned transaction. An external SQLite tool remains available for administration.
Regressions verify CTE failure rollback, successful CTE and DDL writes, rejected
transaction/administrative commands and the absence of created attachment or
VACUUM files. This completes the two further authorized cycles; final fixes are
validated without requesting another review.

The user authorized up to four further cycles, stopping early for cosmetic-only
feedback. Cycle 16 published no inline issues but raised post-commit cleanup
failures being reported as rejected mutations without operation IDs. A real HTTP
regression reproduced a committed CLI receipt followed by a contradictory error
from handle release. The CLI now preserves the completed result and successful
exit status while reporting cleanup separately with the mutation ID and outcome.
Regressions cover HTTP, malformed-JSON and truncated cleanup failures, plus lost
mutation acknowledgements that must retain an unknown outcome and nonzero exit.

Cycle 17 published no inline issues but identified SDK context cleanup masking
primary outcomes and shared registry locking stalling unrelated workbooks. SDK
context exits now preserve the primary exception and attach cleanup details;
cleanup-only failures use a separate error with the last confirmed receipt.
The service uses per-path access gates and brief registry updates, with reserved
engine/handle capacity during slow opens. Slow metadata, construction and close
regressions fail against the prior code and pass with independent reads kept
available. Parallel opens respect the engine cap and concurrent opens of one
file share one engine; releasing one handle preserves the other client.

Cycle 18 published no inline issues but identified metadata refresh after receipt
confirmation replacing a committed result with a generic rejection and clearing
its pending ID. The SDK now preserves the receipt in MetadataRefreshError and
blocks further writes until valid metadata refreshes. Retrying reconciliation
uses the already confirmed receipt; closing a handle after a known outcome is
safe. Regressions cover committed and rolled-back outcomes, HTTP and malformed
metadata failures, guarded writes, successful recovery and context cleanup.

Cycle 19 published no inline issues but identified a critical output failure
that could relabel a committed CLI write as rejected without its ID. Output is
now flushed within an explicit reporting phase; failures preserve the confirmed
receipt and ID on stderr and suppress a second interpreter-shutdown flush.
Broken-pipe regressions cover buffered/unbuffered output, simultaneous cleanup
failure and direct SQL commits. The review log also pointed to receipt lookup
bookkeeping and boolean arithmetic: queried receipts now remain available in SDK
cleanup diagnostics, and unary signs follow the documented numeric 0/1 coercion
instead of returning a boolean that SUM would ignore. Both have regressions.
This completes all four newly authorized cycles; final fixes are validated
without requesting another external review.

The user authorized up to four further cycles with the same cosmetic-only stop.
Cycle 20 published no inline issues, but identified a schema-validation bypass,
failed-create deletion, revision overflow, invalid list criteria and list focus.
The schema signature now excludes only the literal sqlite_ prefix, so user
triggers named sqliteX... cannot evade validation and bypass tracked writes.
Failed creation preserves the destination, and a changed file identity is checked
before schema initialization. Revision exhaustion rolls back with a durable
failure instead of storing a floating-point revision. List criteria reject
non-object members, and Save retains source row/column through a sorted-list
refresh. An independent SDK regression also fixes confirmed-close idempotence
and prevents requests or pending IDs after a client has closed.

Cycle 21 published no inline issues but found the same destructive cleanup
pattern in snapshot failures. Failed copies now preserve their destination.
Creation/copy share exclusive reservation and filesystem identity checks; copies
check the destination before and after backup and use existing-file mode when
opening it. Missing identities reject the operation before target initialization.
Creation also rechecks identity after initialization before returning its engine.
Regressions replace paths before backup, after backup and during a failed backup,
and verify foreign contents survive and a changed copy is not reported committed.

Cycle 22 published no inline issues but identified omitted history costs, an
unbounded duplication preflight under the writer lock, and failed-open handle
publication. History budgets now include serialized labels through Undo/Redo;
this is explicitly a payload budget rather than a Python RSS guarantee. Sheet
duplication stops counting after 10,001 cells before rejecting oversized sheets.
Open responses are assembled and checked for JSON serialization before handles
are published; malformed native metadata releases fresh engines and reservations
without consuming handles or closing an existing client engine. All three
regressions fail on the previous head and pass with these fixes, including a
100,000-cell fixture checked against a bounded SQLite instruction budget.

Cycle 23 published no inline issues but identified uninterruptible formula
preflight scans and native validation, copy, projected-read and numeric-input
risks. SQLite progress handlers now enforce formula-scan deadlines even when
queries return no rows; handlers are removed before rollback and receipt storage.
Validation checks workbook/sheet UUIDs, names, display positions and foreign-key
relationships, including external changes to an active workbook identity.
Snapshots use bounded backup steps with a busy-retry deadline and validate the
actual copied schema/catalog/relationships before acknowledging success. Failed
destinations remain available for inspection. Explicit projected reads default
to their requested starting column, like rectangular reads. Number entry uses
the invariant decimal grammar and applies integer precision checks to zero
decimal suffixes and zero exponents as well as plain integers; other floating
notation retains documented binary64 rounding. Regressions reproduce the old
failures and verify durable timeout rollback, real SQLite backup contention,
invalid external catalogs, incompatible copies and source-preserving rejection.
All four newly authorized cycles are complete. Final fixes are validated and
pushed without requesting a fifth external review.

The user authorized up to ten further review/fix cycles, stopping early when
feedback is clean or cosmetic. Cycle 24 identified sheet-position overflow in
Add Sheet and Duplicate Sheet: SQLite promoted the increment to REAL, allowing a
commit that failed native validation later. Both insertions now share a checked
Python integer increment under the writer lock and reject exhaustion with a
durable POSITION_LIMIT rollback receipt. The maximum signed position remains
valid; reordering compacts positions and permits appending again. The regression
reproduces the corruption on the previous head and verifies both operations,
receipt replay, unchanged data/catalog, valid reopening/copying and recovery.

During the next review, Windows CI exposed a whole-suite runner timeout: all
reported assertions passed, but the Python suite reached its 45-second CTest
limit. The duplicate run passed in 38.62 seconds; desktop suites took about
84 seconds against a 90-second limit. Windows now has 120/180-second Python/Qt
suite budgets, retaining per-operation, hook and request deadlines. Other
platforms retain their existing CTest limits; local reconfiguration confirms
90/45 seconds. The platform-specific settings are covered by the Windows CI job.

Cycle 25 published no inline issues but identified missing deadline checks before
commit and fractional native coordinates. The engine now budgets validation with
the parent operation, checks after hooks and immediately before COMMIT, and gives
Replace All the remaining budget for SQL/search evaluation. Standalone Find has
a two-second budget, including SQL scans that return no rows. Expiry rolls back
the data and provisional success receipt while preserving a durable timeout
receipt. Native validation checks coordinate storage types and bounds so REAL
coordinates accepted by SQLite affinity cannot become inaccessible grid cells.
Open, external refresh and copying reject these values without changing the
invalid external data. New regressions fail on the previous engine and pass for
post-hook expiry, expiry during receipt preparation, empty-match SQL scans and
fractional row/column values, alongside all existing rollback/copy tests.

Cycle 26 identified row-range queries scanning unrelated stored columns for
narrow viewports and searches. A shared iterator now uses primary-key probes
with row equality and bounded column ranges for each source row, retaining one
transaction and row-major ordering. Projected source rows remain sorted and
deduplicated. Reads have a two-second engine/SQL budget, including validation,
and timeouts release the read snapshot. A 60,000-cell wide-sheet regression
fits a bounded SQLite instruction budget for narrow reads, projected reads,
Find and Replace All, while the old scans exceed it. A concurrent WAL writer
used only in a regression commits between row probes: the current read remains
consistent and the next read refreshes its state and values. This does not add a
WAL sidecar portability claim to the native format.

Cycle 27 continued with user-authorized local review agents after the external
review provider exhausted its quota. Reviewers found two substantive issues.
Replace All previously allocated an expanded result before checking the source
limit; a 256-character replacement against a valid 64-KiB cell caused about
32 MiB of temporary allocations before rejection. It now preflights the UTF-8
result size from the match count, including the apostrophe text escape. The
regression caps traced transient allocations while verifying durable rollback,
unchanged inputs, exact UTF-8 boundaries and unchanged display replacements.
A delayed Cut response could also replace a newer Copy and restore a superseded
move source. Clipboard commands and observed clipboard changes now invalidate
older responses before payload, status or error handling. Eight Qt scenarios
cover both response orders and newer external/source-editor content, including
stale error responses. The interface reviewer found no substantive issues.

Cycle 28 local reviewers confirmed the prior fixes and found two further issues.
SQLite LIKE treated embedded NUL as a terminator, allowing a later cross-sheet
reference to bypass rename/delete/duplicate protection. A NUL-safe instr filter
now finds candidate separators before the existing parser classification, still
under its deadline. Tests cover managed/direct formula inputs, all three guarded
operations, durable failures and literal-only exclamations on either side of NUL.
An attached GUI could also submit edits after its server handle was released but
before the close acknowledgement arrived. Releasing now holds the central busy
lock across read completions; callbacks are fenced to their handle and service
URL. Cleanup errors still permit the requested exit, and an older release cannot
close a different newly opened handle. Six Qt cases cover delayed successful
release, newer-state metadata, range reads, failed/disconnected cleanup and an
in-flight Open, alongside existing draft and unknown-outcome close coverage.

Cycle 29 local reviewers found Boolean/number comparisons bypassing the declared
type rules and unmodified editor commits deleting native NULL cells. Formula
comparisons now require matching type categories, preserving the documented
blank/numeric/Boolean exception and explicit arithmetic conversion. Regressions
cover all six operators, 48 rejected mixed cases and 114 permitted cases. Both
GUI editor paths now preserve unchanged source and typing intent through durable
no-op edits; native NULL, absence, explicit types and automatic numbers with Text
formatting retain their inputs and do not run change handlers. Sixteen Qt
scenarios cover native kinds, actual values-only pasted NULL origins and hooks.
Linux CI also exposed a disconnect fixture that held a transport retry forever;
the proxy now simulates a persistent outage across retries while asserting one
logical cleanup completion. A subsequent raw socket probe verifies that behavior
on Qt versions that do not retry the initial request.

Cycle 30 found no new desktop or formula issues, but the interface reviewer
confirmed that unchanged-input no-op commits cleared Redo. Nonstructural history
now clears Redo only for actual stored-cell changes after coalescing and hooks.
The no-op still receives its durable receipt and one revision increment.
Regressions cover row/column-only input, identical source, coalesced writes and
a transactional hook restoring the original value, then verify Redo still
restores the prior result. Real input/style changes still invalidate Redo.

## November 9 macOS distribution baseline

All original components now use GPL-3.0-only. A checksum-pinned relocatable
CPython 3.13.18 runtime, isolated installed CLI, Qt/Python dependency materials
and explicit macOS 15+ ARM64 baseline are implemented and locally verified.
See [distribution evidence](macos-distribution.md). Historical external-Python
and undecided-license reports above retain their original context. Developer ID,
notarization, full distribution review, physical/VoiceOver input and actual
clean-Mac acceptance remain open; this is not a qualified release.
