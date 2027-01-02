# DataHorizon design

Initial design: 2026-10-31. This directory captures the product direction and
access contract agreed during the initial discussion, followed by implementation
proposals. Implementation was authorized on October 31, 2026. The
[implementation status](implementation-status.md) distinguishes working local
behavior from the remaining plan; historical PDFs describe intended behavior.

## Vision

DataHorizon combines a familiar spreadsheet interface, SQLite storage, and an
embedded Python programming environment. People can start with a spreadsheet
and progressively introduce structure, relationships, queries, and automation
as their needs grow.

Users already build business processes around spreadsheets. DataHorizon gives
them reliable general-purpose data and programming capabilities while keeping
control of business behavior in their own code.

The desktop application runs natively on Windows, macOS, and Linux. The same
execution engine serves the GUI, command line, Python clients, external
applications, and AI agents through REST.

## Agreed decisions

1. **Spreadsheet-first interaction.** Familiar grid editing and spreadsheet
   functions are central. Excel function compatibility is a staged goal.
2. **SQLite storage.** The native workbook uses SQLite and remains accessible
   through ordinary SQLite tools.
3. **Python programmability.** Workbook code provides macros, custom functions,
   and event-driven behavior. External code can automate through the API.
4. **Generic application.** Users define workflows and business processes.
   DataHorizon provides the primitives and extension points.
5. **Shared managed execution.** GUI and REST operations participate in the same
   engine behavior and applicable Python hooks. Managed SQL does too.
6. **Explicit direct access.** Direct SQLite edits bypass the Python runtime and
   application recalculation. Skipped change handlers are not replayed later.
7. **Relational capabilities.** Support tables, joins, views, and SQL alongside
   spreadsheet operations.
8. **Interchange.** Support Excel and OpenDocument import/export with documented
   compatibility and export behavior for native-only features.
9. **Local and remote operation.** Bind REST to localhost by default, support
   opt-in network access with TLS, mTLS, and username/password authentication,
   and publish interactive API documentation.
10. **Qt Widgets/C++ desktop GUI.** Use Qt Widgets with C++ on Windows, macOS,
    and Linux.
11. **License.** All DataHorizon components use GPL-3.0-only, including the GUI,
    service, CLI and SDK. Dependencies retain their own licenses.
12. **Wireframes before implementation.** Everyday spreadsheet stories and
    wireframes preceded the explicit instruction to start implementation.
    Follow the plan and record evidence before claiming milestone completion.

## Document map

| Document | Contents |
| --- | --- |
| [Implementation status](implementation-status.md) | Current local evidence, milestone gaps and next dependencies |
| [Workbook compatibility matrix](compatibility-matrix.md) | Import, editing, export and reopen limits, [stable Calc checks](calc-stable-interchange.md) and [Excel acceptance on Windows](excel-interchange.md) |
| [Python automation plan](python-automation-plan.md) | Native modules, exact operator activation, atomic macros, clients and verification/review ledger |
| [Python automation guide](python-automation-guide.md) | Runnable example, module API, activation, cancellation, durable results and execution limits |
| [Calculation design](calculation-design.md) | Approved design for stored results and scaled recalculation (Excel fidelity increment 10): freshness by input digests, incremental recalculation, read contracts |
| [Calculation stage 1 plan](calculation-stage-1-plan.md) and [result](calculation-experiment.md) | The measurement stage: digests, dependency data and ordered evaluation on a 1,000,000-cell workbook, with the choices it fixes |
| [Calculation stage 2 plan](calculation-stage-2-plan.md) and [result](calculation-stage-2.md) | Iterative evaluation and streamed ranges in the service, behind today's contracts: tasks, tests, and what was measured (one target missed) |
| [Calculation stage 3 design](calculation-stage-3-design.md), [plan](calculation-stage-3-plan.md), [result](calculation-stage-3.md) and [evidence](evidence/calculation-stage-3.json) | Native v9 calculation store, sum-mode input digests, open/refresh verification, calculation version, interval-tree dependents index, pending roots with sliced deletion, job/read store filling, differential and crash tests, and fixed limits |
| [Calculation stage 4 work plan](calculation-stage-4-plan.md) | Recoverable background worker, priority scheduler, session overlay, stored read contract, wait-before-pin consumers, Qt generation-based refresh, and [final measurements](evidence/calculation-stage-4-final.json) |
| [Calculation stage 5 plan & results](calculation-stage-5-plan.md) | Full Increment 10 qualification on macOS: PR `#155` cleanup, production fixes (deep-chain continuation, scalar `XLOOKUP` spill filtering, cancel-while-opening, bounded XLSX temporal display), full-stack direct-edit & `SIGKILL` suites, [capacity](evidence/calculation-stage-5-capacity.json), [REST benchmark](evidence/calculation-stage-5-benchmark.json), [Excel cached-value parity](evidence/calculation-excel-parity.json), and [verification ledger](evidence/calculation-stage-5-verification.txt) |
| [Service efficiency plan](service-efficiency-plan.md) | Carried out, with results: 25 to 38% fewer instructions for recalculation, reads, list jobs and XLSX export with the same output, and a pinned SQLite 3.55.0 in the macOS app. The opening after a direct edit missed its target of 5 s |
| [Python workspace design](python-workspace-design.md) | Approved design for the desktop workspace, names, owner-channel approval and event bindings, with as-built rulings |
| [Python workspace guide](python-workspace-guide.md) | Supplies example, workspace window, picking, names, Review & approve, running, rules, SDK/CLI equivalents and known limits |
| [Structured tables and query workbench plan](relational-workbench-plan.md) | Implemented bounded first M8 batch: native tables, managed record edits, relationships, read-only SQL, saved views and verification evidence |
| [Managed SQL mutations & programmable SQL plan](managed-sql-plan.md) | Implemented M8 managed SQL DML (`sql_execute`, `/sql/preview`, stdlib TEMP trigger capture, bounded `RETURNING`), `ctx.sql()` in Python macros/hooks, workbook inter-module Python imports, Qt Query Workbench change mode, and [300k-record qualification evidence](evidence/managed-sql-qualification.json) |
| [Live views over sheet data](live-views-design.md) | Draft 1.0, stages 1 to 4 implemented: sheet ranges and Excel tables as SQL sources, real read-only SQLite views, the check when a column edit would break a view, and a wizard that shares one query with the SQL editor |
| [Table and query wireframes](relational-workbench-wireframes.md) | Qt object browser, table/schema review, record editing, relationships and query/result interactions |
| [Relational manual acceptance](relational-workbench-manual.md) | Installed Customers/Orders fixture, required Python rule, independent edits, repair and pending physical GUI/VoiceOver steps |
| [Preview qualification increments](preview-qualification-next-ten.md) | Authorized next ten tasks; revised macOS scope and per-task delivery evidence |
| [Native opening performance](native-opening-performance.md) | One-pass validation, page geometry and explicit legacy-copy guidance |
| [macOS capacity qualification](macos-capacity-qualification.md) | Cache provenance, workload/RSS/disk measurements and the administrator-dependent OS-cold gate |
| [Automatic viewport calculation](viewport-calculation.md) | Bounded background jobs, projected targets, stream isolation and stale/failure behavior |
| [macOS failure recovery](macos-failure-recovery.md) | Actual permissions, private-volume ENOSPC, process exits and native cancellation |
| [Project review](../project-review-2026-11-08.md) | November 8 findings, reproductions and correction priorities |
| [Review remediation plan](review-remediation-plan.md) | Dependency-ordered R1–R8 fixes, compatibility decisions and qualification gates |
| [Development guide](development.md) | Build/run, API, CLI, Python, Supplies and package smoke |
| [Initial contracts](initial-contracts.md) | M0 persistence, values, operations, budgets and explicit exclusions |
| [SQLite capture experiment](sqlite-capture-experiment.md) | M1 capture comparison, typed old/new evidence, limits and remaining managed SQL gates |
| [Native capture binding](native-capture-binding.md) | Optional APSW preupdate comparison, rollback controls, bounds and adoption gates |
| [Service/Python experiment](service-execution-experiment.md) | M1 HTTP arrangements, transactional worker containment and durable outcomes |
| [Native storage experiment](native-storage-experiment.md) | M1 input/derived separation, identity, external refresh and physical-layout comparison |
| [Qt frozen-row experiment](grid-frozen-row-experiment.md) | M1 shared-cache frozen-header display, geometry/input measurements and limits |
| [Toolchain/packaging baseline](toolchain-packaging-baseline.md) | M1 build/runtime records, minimum Python matrix, install scope and remaining qualification |
| [Next five qualification increments](qualification-next-five.md) | Native plugin checks, cache/RSS, HTTP/worker hardening and native capture binding |
| [Everyday spreadsheet increments](everyday-next-five.md) | Wrap, borders, sizing, hide/unhide and freeze |
| [Editing and CSV increments](editing-csv-next-five.md) | Sheet reference changes, CSV dialects and column types |
| [Charts design](charts-design.md) | Approved design, Draft 0.7: native chart object and specification, service-side resolve and SVG rendering (route confirmed with a pie point limit and a bundled font), storage, interfaces and stages; stage 1 and stage 2 are built, stage 2 complete including table and saved-query sources, with the as-built record and departures from Drafts 0.3 and 0.4; chart import and a view-only desktop display pulled ahead of stages 3 and 4; chart export to XLSX and ODS merged through PR #141; desktop authoring merged through PR #143 |
| [Charts stage 1 plan](charts-stage-1-plan.md) | Task-level plan for the renderer experiment: standard-library SVG renderer, Qt SVG probe, thresholds and evidence; executed |
| [Chart renderer experiment](chart-render-experiment.md) | Stage 1 result: measurements against the thresholds, two unmet (10,000-slice pie in Qt, text width under a wide substitute font), findings, limits and the owner's ruling to stay on the service SVG route |
| [Charts stage 2 plan](charts-stage-2-plan.md) | Task-level plan for the chart engine and interfaces over range sources: bundled font, format v8 storage, undoable operations, structural maintenance, resolve and render jobs, REST, CLI and SDK; executed for range sources (branch `claude/charts-stage-2`, merged through pull request 140) |
| [Charts stage 2 result](charts-stage-2-result.md) | Stage 2 result: what was built, the pie limit, capacity and font measurements, three defects found by the capacity run, the controller's decisions, known minor issues and what is open |
| [Charts table and saved-query sources plan](charts-table-query-sources-plan.md) | Task-level plan for the next charts block: `table` and `query` source kinds, breaking on drop, reading a table column, running a saved query once per chart job, suggest from a table; executed (branch `claude/charts-table-query-sources`, merged through pull request 140) |
| [Charts import and view-only display design](charts-import-view-design.md) | As built, November 15, 2026 (branch `claude/charts-import-view`, merged through pull request 140): charts in XLSX and ODS files become native charts on import through all three import paths, and the desktop draws every native chart over its sheet, view-only |
| [Charts import and view-only display plan](charts-import-view-plan.md) | Task-level plan, executed: conversion rules and report vocabulary, XLSX and ODS chart readers, stage and engine wiring, SDK and CLI, desktop chart layer |
| [Charts import verification](evidence/charts-import-view-verification.txt) | Commands and results of the final run, the owner's sample file imported through the service with each scope, and what was not verified |
| [Charts desktop authoring and export design](charts-authoring-export-design.md) | Draft 0.2, November 15, 2026: export to XLSX and ODS is merged through PR #141; desktop authoring (sections 4 and 5, with their as-built paragraphs) is merged through PR #143 |
| [Charts export plan](charts-export-plan.md) | Task-level plan for chart export, executed November 15, 2026: shared export step, XLSX and ODS chart writers, the three export routes, import report clean-up, round trip and evidence |
| [Charts export verification](evidence/charts-export-verification.txt) | Commands and results of the final run, the sample files written for the owner, and what was not verified (Excel, LibreOffice, the owner's sample file) |
| [Charts desktop authoring plan](charts-authoring-plan.md) | Task-level plan for desktop chart authoring, executed November 15-16, 2026: wireframes and sign-off, chart specification helpers, interactive overlays, Insert → Chart, move, resize, order and delete, the side panel, the Data group and range picking |
| [Charts desktop authoring wireframes](charts-authoring-wireframes.md) | Signed off by the owner on November 15, 2026: the Insert menu, the selected chart, the side panel and its source fields, range picking, the context menu, every state, keyboard and accessible names |
| [Charts desktop authoring verification](evidence/charts-authoring-verification.txt) | Commands and results of the final run, an export check of a chart made through the authoring operations, and what was not verified (the run by hand in the application, Excel, LibreOffice, VoiceOver, Windows and Linux) |
| [Excel fidelity programme](excel-fidelity-plan.md) | Approved design and ten-increment plan for native features and full XLSX data/formatting import and export; increment 1 as built (section 15) |
| [Excel function parity plan](excel-function-parity-plan.md) | Full 532-function catalog audit against Microsoft's Excel functions by category: Phase 0–6 plan for 442 new functions (495/532 = 93.0% target), existing function upgrades, 37-function Cannot Match register, and caveated/dependency-gated list |
| [Excel function parity swarm design](excel-function-parity-design.md) | Wave-based, conflict-free agent swarm design for all 442 functions: self-registering `service/datahorizon/formulas/` package contracts, parser/evaluator extensions, disjoint file ownership matrix, edge-case specs, ready-to-use worker briefs, and phase merge gates |
| [Excel function parity gaps & caveats](excel-function-parity-gaps.md) | Structured owner discussion document for the 37 unmatched ("Cannot Match") Excel functions across 10 groups and 10 caveated/dependency-gated implemented groups |
| [Excel fidelity increment 1 plan](excel-fidelity-increment-1-plan.md) | Task-level plan for import foundations: degrade instead of block, reference scanner, large staged import/export, clients, corpus and limits |
| [Excel fidelity increment 2 plan](excel-fidelity-increment-2-plan.md) | Completed design and execution plan for sheet geometry (native format v10, PRs `#163`–`#166` & PR 2E): merged cells, row/column sizes & defaults, hidden rows/cols & `SUBTOTAL`/`AGGREGATE` wiring, frozen panes (`64×26`), sheet visibility & tab colors, XLSX/ODS round-trip, and Qt desktop authoring |
| [Increment 2 verification](evidence/excel-fidelity-2-verification.txt) | Commands and results of the Increment 2 qualification run; capacity, direct-SQLite, `SIGKILL`, and XLSX/ODS round-trip evidence in [excel-fidelity-2-capacity.json](evidence/excel-fidelity-2-capacity.json), corpus in [excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json) |
| [Excel fidelity increment 3 plan](excel-fidelity-increment-3-plan.md) | Completed design and execution plan for wider cell styles (native format v11, PRs 3A–3E): half-point font sizes, underline/strike/super/subscript, 18 pattern & linear/path gradient fills, all 14 borders + per-edge colors + diagonals, vertical/extended alignments, indent, rotation, stacked text, shrink-to-fit, OOXML theme/indexed/named-style resolution, per-sheet RLE row/column default styles (`sheet_styles`), deduplicated 64k stylesheets, and Qt rendering/authoring |
| [Increment 3 verification](evidence/excel-fidelity-3-verification.txt) | Commands and results of the Increment 3 qualification run; capacity, 64k-style benchmark, direct-SQLite, `SIGKILL`, and XLSX/ODS round-trip evidence in [excel-fidelity-3-capacity.json](evidence/excel-fidelity-3-capacity.json), corpus in [excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json) |
| [Excel fidelity increment 4 plan](excel-fidelity-increment-4-plan.md) | Completed design and execution plan for the number-format engine (native format v12, PRs 4A–4E): `format: "custom"` + `number_format`, ECMA-376 built-ins `0–49`, section colors via `effective_style.text_color`, locale/uninterpreted-code preservation, `date_mode` (`native`/`serial`), ODS `<number:*-style>` mapping, `POST /v1/format/preview`, and Qt Format Cells Number tab with live preview |
| [Increment 4 verification](evidence/excel-fidelity-4-verification.txt) | Commands and results of the Increment 4 qualification run; capacity, 64k custom-format benchmark, direct-SQLite, `SIGKILL`, and XLSX/ODS round-trip evidence in [excel-fidelity-4-capacity.json](evidence/excel-fidelity-4-capacity.json), corpus in [excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json) |
| [Excel fidelity increment 5 plan](excel-fidelity-increment-5-plan.md) | Completed design and execution plan for cell attachments (native format v14, PRs 5A–5E): plain-SQLite `dh_cell_attachments` table for hyperlinks (`url`, `mailto`, internal `location`, stored-only `file`/UNC), unified comment threads (legacy notes + Excel 365 threaded comments + ODS annotations), and rich-text runs beside plain text, with bounded/streaming/selection-scope XLSX/ODS round-trip (`ImportStage` v6), REST/OpenAPI/SDK/CLI parity, and Qt rendering/authoring |
| [Increment 5 verification](evidence/excel-fidelity-5-verification.txt) | Commands and results of the Increment 5 qualification run; 100k-attachment bounds, 50k-cell streaming round-trip, 1M-cell `large_structure`, direct-SQLite clamping, `SIGKILL`, and XLSX/ODS round-trip evidence in [excel-fidelity-5-capacity.json](evidence/excel-fidelity-5-capacity.json), corpus in [excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json) |
| [Excel fidelity increment 6 plan](excel-fidelity-increment-6-plan.md) | Data validation in [v15](native-format-v1.md#data-validation-format-v15), managed enforcement, XLSX/ODS transfer, Qt authoring and audit. [Capacity measurements](evidence/excel-fidelity-6-capacity.json) and [verification](evidence/excel-fidelity-6-verification.txt). |
| [Excel fidelity increment 7 plan](excel-fidelity-increment-7-plan.md) | Conditional formatting in [v16](native-format-v1.md#conditional-formatting-format-v16), bounded range statistics, managed interfaces, XLSX/ODS transfer and Qt authoring. [Measurements](evidence/excel-fidelity-7-capacity.json) and [verification](evidence/excel-fidelity-7-verification.txt). |
| [Excel fidelity increment 8a plan](excel-fidelity-increment-8a-plan.md) | Completed design and execution plan for formula reach (native format v13, PRs 8a-A–8a-E): native error-literal cells (`kind="error"`), workbook- and sheet-scoped range & expression/`LAMBDA` defined names usable in formulas, Excel tables (`sheet_table`) + AutoFilter + ECMA-376 structured references, `CALCULATION_VERSION = 10` freshness/precedents, XLSX/ODS round-trip (`ImportStage` v5), and desktop authoring |
| [Increment 8a verification](evidence/excel-fidelity-8a-verification.txt) | Commands and results of the Increment 8a qualification run; capacity, 100k-row table, 1M-cell `large_structure`, direct-SQLite, `SIGKILL`, and XLSX/ODS round-trip evidence in [excel-fidelity-8a-capacity.json](evidence/excel-fidelity-8a-capacity.json), corpus in [excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json) |
| [Excel fidelity 8b design](excel-fidelity-increment-8b-design.md) and [execution record](excel-fidelity-increment-8b-plan.md) | Dynamic XLSX arrays, operator conversion, native fixed array ownership and managed edits. [Dynamic](evidence/excel-fidelity-8b-dynamic.json) and [fixed](evidence/excel-fidelity-8b-fixed.json) capacity runs |
| [Excel fidelity 8c](excel-fidelity-increment-8c-plan.md) | [Formula results](evidence/excel-fidelity-formulas.json), typed cache agreement and [verification](evidence/excel-fidelity-8c-verification.txt) |
| [LibreOffice Calc interchange](compatibility-v0.md#libreoffice-calc-interchange) | [30 application saves](../../tests/fixtures/corpus/README.md#libreoffice-calc-saves), [32 reopened exports](evidence/calc-reopen.json), [XLSX cache comparison](evidence/calc-xlsx-parity.json) and [verification](evidence/calc-interchange-verification.txt) |
| [Large structural edits](excel-fidelity-increment-9-plan.md) | November 17 project review, implementation contract and million-cell qualification for the six operations in Excel fidelity increment 9 |
| [SpreadsheetML specification coverage](excel-spec-coverage.md) | Every worksheet/workbook element, cell and formula attribute, style construct and related part, with today's status, report entry and owning increment |
| [Increment 1 verification](evidence/excel-fidelity-1-verification.txt) | Commands, commit and results of the final increment 1 run; capacity in [excel-fidelity-1-capacity.json](evidence/excel-fidelity-1-capacity.json), corpus in [excel-fidelity-scorecard.json](evidence/excel-fidelity-scorecard.json) |
| [Interchange and recovery increments](interchange-next-five.md) | Preparation jobs, XLSX/ODS fidelity stages and failure recovery |
| [Workbook compatibility, recovery and qualification](workbook-next-five.md) | Authorized next five increments and bounded whole-workbook contracts |
| [Next ten spreadsheet increments](spreadsheet-next-ten.md) | Formula, formatting, editing, navigation and selection-summary stages |
| [Excel keyboard shortcut audit](excel-shortcut-audit.md) | Every Excel shortcut for Windows and Mac beside DataHorizon: matched, added, different, missing or not applicable |
| [Editing and list usability](editing-lists-next-ten.md) | Authorized next ten tasks after PR #44 |
| [Editing and formatting usability](editing-formatting-next-ten.md) | Authorized ten tasks after PR #74 |
| [Formula coverage follow-on](formula-coverage-next-ten.md) | Additional ten authorized after the formula editing batch |
| [Formula editing and coverage](formula-next-ten.md) | Authorized ten tasks after PR #54 |
| [M3–M5 completion increments](m3-m5-next-ten.md) | Dependency/calculation, structural hooks, portable lists and qualification |
| [Date and time increments](date-time-next-ten.md) | Native types, UTC clock, arithmetic and CSV/XLSX/ODS date tiers |
| [Native formats v1–v18](native-format-v1.md) | Development schema and callback-free SQLite access. Covers v9 calculation store, v10 geometry, v11 styles, v12 custom number formats, v13 error literals, names, Excel tables and AutoFilter, v14 attachments, v15 validation, v16 conditional formatting and v17 fixed arrays |
| [Compatibility tier 0](compatibility-v0.md) | Implemented formulas, formatting, interchange and editing limits |
| [Architecture](architecture.md) | Components, execution paths, transactions, external edits, and recovery |
| [Data model](data-model.md) | Proposed sheets/tables/views model, identity, types, formulas, and native storage |
| [Python runtime](python-runtime.md) | Workbook code, event lifecycle, transaction context, batches, and failures |
| [Interfaces and interoperability](interfaces-and-interoperability.md) | GUI, REST, CLI, SQL, SDK, network access, and file interchange |
| [Static analysis remediation](static-analysis-remediation-plan.md) | Completed plan that tuned clang-tidy and cppcheck for Qt and brought their findings to zero |
| [Implementation plan](implementation-plan.md) | Dependency-ordered wireframe implementation increments, decision points, acceptance criteria, and verification |
| [Implementation plan (PDF)](../../output/pdf/datahorizon-implementation-plan.pdf) | Printable companion to the wireframes, from contract decisions through the cross-platform desktop preview |
| [Everyday spreadsheet user stories (PDF)](../../output/pdf/datahorizon-everyday-spreadsheet-user-stories.pdf) | 20 draft user stories, acceptance criteria, examples, and a sample session |
| [Desktop UI wireframes](ui-wireframes.md) | Interaction proposals, Qt Widgets mapping, review decisions, and story coverage |
| [Desktop UI wireframes (PDF)](../../output/pdf/datahorizon-ui-wireframes.pdf) | 18 landscape pages covering everyday editing, dialogs, storage/calculation states, and error recovery |
| [Modernized desktop UI storyboard](modern-ui-storyboard.md) | Clean light-first visual redesign: ribbon-inspired Command Band, semantic colored SVG iconography, Qt 6 Widgets mapping, and open review decisions |
| [Modernized desktop UI storyboard (PDF)](../../output/pdf/datahorizon-modern-ui-storyboard.pdf) | 10 landscape pages covering palette, 40 duotone icons, Command Band modes, everyday sheets, charts, SQL workbench, side-by-side Python, and operational states |
| [Modernized desktop UI swarm plan](modern-ui-implementation-plan.md) | Wave-based, conflict-free agent swarm implementation plan with disjoint file ownership, C++ header contracts, ready-to-use worker briefs, and verification gates |

## How to read this design

The agreed decisions above and the access boundary are requirements. Component
boundaries, event names, schema concepts, API examples, and milestones are
proposals unless explicitly identified as agreed. They should be refined through
small implementation experiments before they become stable public contracts.

In these documents:

- **Workbook** means the native DataHorizon document and its stored data, code,
  formulas, and metadata.
- **Managed operation** means an operation executed by the DataHorizon engine,
  including applicable Python behavior.
- **Direct operation** means an operation through an independent SQLite
  connection, outside the engine.
- **Macro** means an explicitly invoked Python entry point; **handler** means
  Python invoked for a registered event. Both are workbook code.
- **Derived state** includes calculated values, dependency information, and
  caches that can become stale after external edits.

## Scope boundaries

The initial architecture does not define business-specific entities or workflow
features. Examples in future documents must remain illustrations, not built-in
application requirements.

Qt Widgets/C++ is selected for the GUI. The detailed grid design, REST framework,
advanced physical schema and production service/Python arrangements remain
open. The development tier uses stdlib HTTP/sqlite3, spawned brokered workers,
a bounded QTableView model, and the documented experimental native format v1.
Concurrent multiuser editing and complete Excel feature parity are not initial
release promises. The architecture should leave room for future capabilities
without treating them as already designed.

- [macOS native interaction qualification](macos-native-interaction.md)

- [Accessible cell-state increment](macos-accessible-cell-state.md)

- [macOS distribution baseline](macos-distribution.md)
- [Windows package](windows-distribution.md)

- [macOS development disk image](macos-development-installer.md)
