# Static analysis remediation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

December 26, 2026. Status: done.

**As carried out:** Main added code during the work. Before task 4 there were 84
clang-tidy and 14 cppcheck findings, and task 4 cleared those 98. The counts
below are the ones that were planned.

**Goal:** Reach zero clang-tidy and cppcheck findings without changing what the application does, so that a new finding stands out.

**Approach:** Turn off or tune the checks that misread Qt code. Then fix what remains, or mark it as a false alarm with a reason. Work in this order because tuning removes 86% of the findings, and most of those "fixes" would add churn or risk.

**Tools:** clang-tidy 23.1.6, cppcheck 2.23.0, Qt 6.12.0, C++17.

**Spec:** [Static analysis](../dev/static-analysis.md), baseline commit `51bbb67`.

## What the baseline contains

| Stage | clang-tidy | cppcheck | Total |
| --- | ---: | ---: | ---: |
| Baseline | 734 | 534 | 1,268 |
| After task 1 (tuning) | 137 | 36 | 173 |
| After task 2 (desktop pointers and initializers) | 126 | 19 | 145 |
| After task 3 (desktop conversions and copies) | 75 | 14 | 89 |
| After task 4 (tests and tools) | 0 | 0 | 0 |

The task 1 row was measured, except for the 12 `clang-analyzer` findings, which
come from the baseline run because tuning does not affect them. The later rows
subtract the findings that each task lists.

Review of the code behind the serious findings found no confirmed defect in the
application:

- **Null `m_frozenTop`** (`mainwindow.cpp`): the constructor always creates it.
  Two redundant null checks make the tools assume that it can be null.
- **Division by zero** (`formatpainter.h:14`): `validStylePattern` rejects a zero
  size first.
- **Uninitialized value** (`chartspec.cpp:206`): `split` always returns a part.
- **Leaks** (`relationalworkbench.cpp:395`, `wizardsteps.cpp:740`): the Qt parent
  owns the object.
- **Integer overflow** (5 widening findings): the operands are limited to pages of
  2,048 values or to 10,000 cells.

One finding is a real weakness in a test: `test_views_desktop.cpp:326` ignores a
wait that timed out, then reads an old result.

## Global constraints

- Do not change application behavior, text, REST requests or stored data.
- Do not run `clang-tidy --fix`. A by-value copy can be deliberate: an object can
  be destroyed while a dialog or callback runs. For example, the copy at
  `commandpalette.cpp:629` must outlive the dialog that owns the original.
- Keep each finding's fix on the lines that it names. Do not reformat or
  restructure the code around it.
- Every suppression names its check and gives a reason. Put it on the line before
  the finding: `// NOLINTNEXTLINE(check): reason` or
  `// cppcheck-suppress check ; reason`.
- One branch and pull request for each task. CI must pass before the next task.

## Review focus

- A callback that deletes its owner or replaces the data that it was given: the
  callback still completes. Existing cover: `modern_ui` (command palette) and
  `views_desktop` (save and rename a view). Checked in task 3.
- A service session that changes during a request: the caller still gets
  `SERVICE_CHANGED`. No desktop test covers this. Task 3 adds one.
- A wait in a test that times out: the test fails there. Fixed in task 4.
- A frozen pane, chart pick or reference pick that is active when the sheet
  resets: no crash. Existing cover: `desktop`, `chart_authoring` and
  `python_workspace`. Checked in task 2.

## Verification for every task

Configure once, then build:

```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.12.0/macos" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
```

While you work, check only the files that you changed:

```sh
python3 tools/static_analysis.py --build build desktop/chartspec.cpp
```

Before the pull request, run everything. The suites run in parallel:

```sh
ctest --test-dir build --output-on-failure -j4
cmake --build build --target static-analysis
```

Expected: all tests pass, and the counts match the table above.
`test_docs_examples.py` (part of the `service` test) failed on SQLite 3.54.1
before this work. Pull request 251 fixed it.

## Task 1: Commit the setup and tune the checks

**Files:** Modify `.clang-tidy`, `.cppcheck-suppressions`,
`docs/dev/static-analysis.md`. Commit with the setup files that are not yet
committed: `CMakeLists.txt`, `tools/static_analysis.py`,
`tests/test_static_analysis.py`, `docs/dev/README.md`, `docs/design/development.md`.

- [ ] **Step 1: Turn off these clang-tidy checks** in `.clang-tidy`.

| Check | Findings | Reason |
| --- | ---: | --- |
| `performance-use-std-move` | 50 | Copying a Qt value type copies a pointer |
| `bugprone-assignment-in-if-condition` | 24 | Used on purpose in `QTRY_VERIFY`. The compiler still reports `if(a=b)` |
| `bugprone-throwing-static-initialization` | 20 | Only running out of memory at startup can throw |
| `bugprone-signed-bitwise` | 18 | Reports shifts by constants and Qt flags |
| `performance-implicit-conversion-in-loop` | 18 | The normal way to loop over a `QJsonArray` |
| `performance-no-automatic-move` | 8 | Same as `performance-use-std-move` |
| `bugprone-exception-escape` | 7 | Qt does not report errors with exceptions |
| `bugprone-assignment-in-selection-statement` | 5 | Same as `bugprone-assignment-in-if-condition` |
| `clang-diagnostic-variadic-macro-arguments-omitted` | 4 | Allowed in C++20 and by every compiler used here |
| `bugprone-branch-clone` | 2 | The repeated branches are deliberate |

- [ ] **Step 2: Add these options** to `.clang-tidy`. They remove 441 findings.

```yaml
CheckOptions:
  bugprone-implicit-widening-of-multiplication-result.IgnoreConstantIntExpr: true
  # Qt sizes are 64-bit, but models and widgets take int.
  bugprone-narrowing-conversions.IgnoreConversionFromTypes: 'qsizetype;size_type'
  # Copying these types copies a pointer. The copy also protects callbacks.
  performance-unnecessary-copy-initialization.AllowedTypes: '^Q'
  performance-unnecessary-value-param.AllowedTypes: '^Q(String|StringList|ByteArray|Variant|Url|List|Map|Hash|Set|Json(Object|Array|Value|Document)|Pointer|ModelIndex|Pixmap|Image|Font|Color|Brush|Pen|Icon)$'
```

- [ ] **Step 3: Add these checks** to `.cppcheck-suppressions`, with a comment for
  each group. They remove 498 findings.

| Reason | Checks |
| --- | --- |
| cppcheck does not know that slots, lambdas and event loops change values | `knownConditionTrueFalse`, `knownArgument`, `duplicateExpression`, `unreadVariable`, `redundantAssignment` |
| clang-tidy does this better, with the Qt types excluded | `passedByValue`, `returnByReference` |
| Style, not defects | `shadowFunction`, `shadowMember`, `constVariablePointer`, `constVariableReference`, `constParameterPointer`, `constParameterReference`, `functionStatic`, `variableScope`, `useInitializationList` |

- [ ] **Step 4: Record the reasons** in the "Change the checks" section of
  `docs/dev/static-analysis.md`.
- [ ] **Step 5: Verify.** `clang-tidy --verify-config` reports no errors. The full
  run reports 137 and 36.
- [ ] **Step 6: Commit** as `Add clang-tidy and cppcheck with checks tuned for Qt`.

## Task 2: Desktop pointers and initializers (28 findings)

**Files:** Modify the files named below, all in `desktop/`.

- [ ] **Step 1: Give members initial values** (13 findings): `={}` or `=nullptr` for
  pointers, `=0` for integers and `=false` for `bool`. Members: `commandband.cpp:865-866`,
  `formulaeditor.h:27`, `pythonworkspace.h:128-129`, `referencecycle.h:11`,
  `viewportcalculations.h:16`, `viewwizard.h:90`, `wizardsteps.h:285`. In
  `chartspec.cpp`, change to `int rows[2]={},cols[2]={};` (1 finding).
- [ ] **Step 2: Make the `m_frozenTop` checks consistent** (4 findings). At
  `mainwindow.cpp:1439` (with its `else`) and `:3445`, remove the null check and keep
  the call. At `:8243` and `:8251`, add `m_frozenTop &&` to the condition, because event filters
  are installed before the constructor creates it.
- [ ] **Step 3: Make the guards visible** (4 findings). In `formatPainterEdits`, test
  `height<1 || width<1 ||` before `validStylePattern`. In `WizardRow::stops`, start
  with `if(!widget)return {};`. In `SheetModel::data`, add `default: break;` to
  `switch (role)` (2 findings).
- [ ] **Step 4: Prevent copies of `ImportReview`** with `Q_DISABLE_COPY_MOVE(ImportReview)`
  (2 findings, `mainwindow.cpp:8434`).
- [ ] **Step 5: Mark four false alarms.** Leaks at `relationalworkbench.cpp:395` and
  `wizardsteps.cpp:740`: `the Qt parent owns it`. Null calls at
  `wizardsteps.cpp:588` and `:598`: `m_rows holds no null rows`.
- [ ] **Step 6: Verify.** Counts are 126 and 19. If a guard from step 3 does not
  clear its finding, keep the original code and mark it with the reason above.
- [ ] **Step 7: Commit** as `Initialize members and make null checks consistent`.

## Task 3: Desktop conversions and copies (56 findings)

**Files:** Modify the files named below in `desktop/`. Test: `tests/test_desktop.cpp`.

- [ ] **Step 1: Write the conversions out** (11 findings). Use `int(...)` for Qt
  alignment flags at `cellpaint.cpp:209, 215, 854, 874`; `float(...)` at
  `cellpaint.cpp:657-659, 709`; `int(text.size())` in `qBound` at `formulaeditor.h:27`
  and `formulapoint.h:124`; `double(qint64(number))` at `macrodeclarationpanel.h:104`.
- [ ] **Step 2: Multiply in 64 bits** (5 findings). Start the product with
  `qint64(...)` at `csvexport.h:35`, `queryworkbench.cpp:425`,
  `relationalworkbench.cpp:341` and `:367` (two products).
- [ ] **Step 3: Test a session change first** in `tests/test_desktop.cpp`, because
  step 4 edits this function. The test passes before and after the edit.

```cpp
void sessionChangeCompletesTheWaitingRequestOnce() {
    QTcpServer silent;QVERIFY(silent.listen(QHostAddress::LocalHost));
    const auto url=QString("http://127.0.0.1:%1").arg(silent.serverPort());
    RestClient client;client.configure(url,"first");QStringList codes;
    const RestClient::Callback record=[&](QJsonObject result,QString){codes.append(result["code"].toString());};
    // Each request must hold its own copy of the handler.
    auto handler=record;client.requestInSession("/v1/open",{},handler);handler=nullptr;
    QTRY_VERIFY(silent.hasPendingConnections());
    auto *peer=silent.nextPendingConnection();QVERIFY(peer);
    peer->write("HTTP/1.1 200 OK\r\nContent-Length: 19\r\nConnection: close\r\n\r\n{\"code\":\"ANSWERED\"}");
    QTRY_COMPARE(codes,QStringList{"ANSWERED"});
    handler=record;client.requestInSession("/v1/open",{},handler);handler=nullptr;
    QTRY_VERIFY(silent.hasPendingConnections());
    client.configure(url,"second");  // Completes the waiting request, and not the answered one.
    QTRY_COMPARE(codes,QStringList({"ANSWERED","SERVICE_CHANGED"}));
    client.configure(url,"third");  // Neither another change nor a late reply completes it again.
    peer=silent.nextPendingConnection();QVERIFY(peer);
    peer->write("HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}");
    QTest::qWait(200);QCOMPARE(codes.size(),2);
}
```

- [ ] **Step 4: Pass callbacks by reference** (32 findings at 18 lines). Change only
  the named parameter to `const T &`, or `const auto &` in a generic lambda. A
  lambda that runs later must still capture its own copy.
  - `mainwindow.cpp`: 924, 7537, 8526, 8677, 8693, 8707, 8841, 9146
  - `queryviews.cpp`: 85
  - `restclient.cpp`: 145, 157, 176, 214
  - `relationalexport.h`: 16
  - `viewdialogs.cpp`: 264
  - `viewtab.cpp`: 64, 82
  - `wizardsteps.cpp`: 490
- [ ] **Step 5: Pass `ViewDraft` by reference** in `QueryWorkbench::saveViewDraft`
  (`queryviews.cpp:184`, 1 finding). Both callers pass a local variable.
- [ ] **Step 6: Keep the copy** at `commandpalette.cpp:629`. Mark it: `the entry must
  outlive the dialog`.
- [ ] **Step 7: Clean up** (6 findings). Make the `ListCriteriaDialog` constructor
  `explicit` (reported by both tools). Rename the inner `delegate` at
  `mainwindow.cpp:1515` and `:6416` to `paneDelegate`, and the inner `entry` at
  `relationalworkbench.cpp:321` to `column`. Put parentheses around
  `modifiers&Qt::AltModifier` at `chartlayer.cpp:383`.
- [ ] **Step 8: Verify.** Counts are 75 and 14.
- [ ] **Step 9: Commit** as `Make conversions explicit and pass callbacks by reference`.

## Task 4: Tests and tools (89 findings)

**Files:** Modify the files named below in `tests/`, and
`tools/capture_doc_screenshots.cpp`.

- [ ] **Step 1: Fail when a wait times out** (7 findings). At
  `test_views_desktop.cpp:326`, return `false` when `QTest::qWaitFor` does. At
  `:490`, return `false` from the step, so that the dialog stays open and
  `steps.finished()` reports it. The other five check the result on the next line
  or return it: `test_views_desktop.cpp:317, 1009`, `test_view_wizard.cpp:23`,
  `view_bench.h:198, 322`. Write `(void)` before those calls.
- [ ] **Step 2: Initialize `Wizard::failure`** as `QString failure{};` at
  `test_view_wizard.cpp:18`. This clears 35 findings.
- [ ] **Step 3: Initialize the members of `Step`** at `test_chart_authoring.cpp:1005`
  (4 findings).
- [ ] **Step 4: Fix `view_bench.h`** (5 findings). Remove its anonymous namespace.
  Mark its functions and non-`constexpr` constants `inline`.
- [ ] **Step 5: Write the conversions out** (21 findings). Narrowing:
  `benchmark_desktop.cpp:119, 131, 136, 173, 227, 246, 257, 261, 300, 312`,
  `benchmark_relational_desktop.cpp:32-34, 37` (two) `, 38`,
  `chart_svg_probe.cpp:54, 69`. Use `/2.0` at `test_chart_authoring.cpp:580` and
  `:1786` (two).
- [ ] **Step 6: Clean up** (10 findings). Add `explicit` at `test_desktop.cpp:270` and
  `:321` (reported by both tools). Pass the callback by reference at
  `test_number_format_desktop.cpp:44`. Remove the unused `draft` at
  `test_view_wizard.cpp:126` and the unused first values at
  `test_views_desktop.cpp:575` and `:844` (`:852` clears with it). Rename the inner
  `bench` at `test_views_desktop.cpp:1158`.
- [ ] **Step 7: Mark seven false alarms.** `test_desktop.cpp:1281`: `hides commit() to
  make it fail`. `test_desktop.cpp:5522, 5678` (two), `test_validations_desktop.cpp:372`
  and `test_views_desktop.cpp:447`: `checked on an earlier line`.
  `capture_doc_screenshots.cpp:88`: `a failure must stop the tool`.
- [ ] **Step 8: Verify.** Both counts are 0, and
  `python3 tools/static_analysis.py --build build --strict` returns 0. Run
  `views_desktop` and `view_wizard` three times, because step 1 changes how they
  wait.
- [ ] **Step 9: Commit** as `Fail on timed-out waits and clear test findings`.

## Decision for later: CI

After task 4, `--strict` can keep the count at zero in CI. It is not part of this
plan. Decide these points first:

- **Time:** a full clang-tidy run used about 23 minutes of processor time on the
  development Mac. A hosted runner has fewer cores. Checking only changed files is
  faster but can miss findings that a header change causes.
- **Versions:** Homebrew installs the newest tools. A new version can report new
  findings on unchanged code, so CI needs fixed versions.
