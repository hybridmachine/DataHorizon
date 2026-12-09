# End-User Documentation Review — December 9, 2026

Scope: the published user documentation at <https://hybridmachine.github.io/DataHorizon/>
(sources in `docs/user/`, built by `tools/build_docs.py`), reviewed at `main` @ `d68a07a`.
The live site matches the repository sources.

**Method**

- Read all 25 hand-written pages, plus the three generated reference pages (functions, CLI, REST).
- Checked GUI claims against the Qt desktop source (`desktop/`).
- Checked limits, formats and behaviour claims against `service/datahorizon/`, with live engine probes.
- Ran the CLI/SDK examples end to end on Windows 11 (Git Bash, Python 3.13 and 3.14).
- Built the site locally.

This document lists recommended changes only. Nothing in `docs/user/` has been edited.

Evidence citations are `path:line` in this commit. Line numbers in `docs/user/content/**` are
approximate. Quoted text is included so each spot can be found by search.

> **Corrections found during remediation (December 9, 2026).** Implementation re-verified
> the facts below against code and live runs. They supersede the matching statements in this
> review.
>
> - **Command Band buttons display their bound menu action's text** (`QToolButton::setDefaultAction`,
>   `desktop/commandband.cpp:925-945`), not the fallback labels in `commandband.cpp`. For
>   example, Home shows **Two decimal places** (not "0.00") and Data shows **Clear list view**.
>   **Clear Filter** appears only on the filter banner.
> - **Save a copy…** is Ctrl+Shift+S on Windows too (Qt 6.8 `SaveAs`). **File → Save** on an
>   untitled workbook switches the window to the new file; **Save a copy…** does not.
> - Excel **sheet-table and AutoFilter changes, sheet hide and tab colour are undoable**. They
>   aren't in the history-clearing `structural` set (`engine.py:3380-3388`).
> - `SNAPSHOT_BYTES` (2 GiB) limits whole-workbook export only. Save a copy is bounded by the
>   5-second budget and refuses to replace an existing file.
> - CSV locale column types are `date_locale` / `datetime_locale` (not `locale_date` /
>   `locale_datetime`).
> - Column IDs for index definitions come from the `tables` listing. `table-schema` only previews
>   schema changes.
> - Sheet rename, duplicate, move and delete live in the **Sheet** menu. Only tab colour and
>   hide/unhide are on the sheet-tab right-click menu.
> - A prev/next pager already exists (see §7.5).

---

## 1. Summary

The documentation is broad, well organised, and visually polished. Its main problems:

1. **Accuracy drift in the desktop UI descriptions.** Many menu, button and dialog names don't
   match the shipped labels. Several described controls don't exist: a Currency band button,
   Fill Up/Left, multi-stop gradients, a multi-line chart title, blank/non-blank filter rules,
   and an AutoSum button that is never shown. A first-time user following the Quick Start will
   hit some of these.
2. **Behavioural claims that are wrong in ways that matter.** Undo history, optional event
   bindings, hook execution order, the `#CYCLE!`/`#LIMIT!` storage rules, CSV bounds, and the
   default import mode are all misdescribed. The docs also present Excel *incompatibilities*
   (`-2^2 = -4`, case-sensitive `=`, strict mixed-type comparisons) as neutral features.
3. **Broken or incomplete examples.**
   - `relationship create` fails as written.
   - Several examples depend on tables or columns no earlier example creates (`Region`, `Orders`).
   - `import-spreadsheet` needs `--yes` when scripted.
   - The owner-channel SDK example and `examples/supplies_workspace.py exercise` time out on
     Windows (a product bug; see §3).
4. **Windows is effectively undocumented** for the CLI, SDK and service paths. Every example uses
   POSIX syntax (`PYTHONPATH=service python3 …`, `/tmp`, `printf |`, `<<<`, `export`).
5. **Audience mismatch.** End-user pages are dense with implementation detail: `dh_calc_*`,
   "64-row sum-mode SHA-256 input digests", `O(log K)`, RLE, `CALCULATION_VERSION = 10`,
   interval trees, "v2 durable sidecar journals", and per-feature format-version tags in headings.
   These obscure the task-level guidance.
6. **Gaps.** The docs have no task pages for opening, saving and sharing workbooks. They have no
   troubleshooting page, error-code reference, Python `ctx`/handler reference, or Undo rules.
   Nothing covers what happens when an older build opens a newer file, or when writing to an old
   file silently upgrades it.
7. **Generated references are thin.**
   - About half the CLI flag rows (113 of 225) have empty descriptions.
   - The REST reference lists summaries only, with no schemas.
   - The function catalog shows 19 engine categories while the prose talks about "15 Excel
     categories".
   - Headline counts (495, 37, 532, 93.0%, "8 of 15", 48) are hard-coded in about 20 places.

---

## 2. Priority overview

| Priority | Theme | Sections |
| --- | --- | --- |
| **P0** | Wrong instructions a user will follow and fail on: Quick Start UI names, broken examples, wrong shortcuts, wrong behavioural guarantees (Undo, bindings) | §4.1, §4.2, §5 |
| **P0** | Record product bugs found during review (separate from doc work) | §3 |
| **P1** | Windows instructions for CLI/SDK/service | §6.1 |
| **P1** | Missing reference material: `ctx` API, handler events, error codes, Undo rules, format upgrades | §6.2–§6.4 |
| **P1** | Excel-compatibility caveats stated plainly | §4.3 |
| **P2** | Audience and tone cleanup; move internals to developer docs | §7 |
| **P2** | Generator/test changes so numbers and labels can't drift | §8 |

---

## 3. Product bugs surfaced during the review (file separately, not doc fixes)

These turned up while verifying the docs. Decide for each whether to fix the code or document the
limitation. The docs should not keep describing the intended behaviour as if it works.

1. **Owner-channel macro execution times out on Windows.**
   - `LocalService(owner_channel=True)` + `svc.approve()` + `run_macro` fails every time with
     `MACRO_TIMEOUT` ("Python macro exceeded its two-second budget"), on both Python 3.13 and 3.14.
   - The same macro runs in about 320 ms via `--approve-code` or `LocalService(approved_code=[…])`.
   - Hypothesis (unproven): the service's stdin is a pipe with a pending blocking read, and that
     stalls spawning the macro worker on Windows.
   - This breaks `examples/supplies_workspace.py exercise`, the python-sdk.md "Option B" example,
     and possibly desktop **Review & approve** on Windows, which also uses the owner channel.
     Verify that on the Windows desktop build.
2. **`relationship create` CLI fails as documented.**
   - `cli.py:831` calls `book.create_relationship(args.name, **json.load(sys.stdin))`. A `"name"`
     key in the JSON raises "got multiple values for argument 'name'".
   - Either accept `name` from JSON or fix the docs (§4.2).
3. **Blank / mixed-type comparisons return `#VALUE!`.** Verified with the live CLI:
   - `=A20=""` on a blank cell gives `#VALUE!` ("Arithmetic requires numeric inputs"). Excel gives TRUE.
   - `="a"=1` gives `#VALUE!`. Excel gives FALSE.
   - `=1=TRUE` and `="1"+1` also give `#VALUE!` (`formulas/evaluator.py:956-978`).
   - `=IF(A1="",…)` is one of the most common spreadsheet idioms, and this breaks it.
4. **Base comparison operators are case-sensitive, but lookups and criteria are not.**
   - `="a"="A"` gives FALSE, while lookup and criteria functions `casefold` (`evaluator.py:882`).
   - Excel's `=` is case-insensitive.
5. **Operator precedence differs from Excel.** `=-2^2` gives `-4` (Excel: `4`) and `2^3^2` gives
   `512` (Excel: `64`). Imported XLSX formulas compute different values, and nothing reports it.
6. **`AutoSum` band button is defined but never bound**, so it stays hidden
   (`desktop/commandband.cpp:688`; no binding in `mainwindow.cpp:1870-1931`).
7. **`query run` with invalid SQL exits 0** with `status:"failed"` on stdout. Other CLI rejections
   exit 1 with JSON on stderr.
8. **Missing token gives an opaque error.** With `--url` and no `DATAHORIZON_TOKEN`, the CLI
   prints `"'DATAHORIZON_TOKEN'"` (a bare KeyError).
9. **`direct-sql` and `VACUUM`.** `direct-sql` doesn't block `VACUUM` with `UNSUPPORTED_DIRECT_SQL`
   as documented; it fails with a raw SQLite error (`cli.py:31-32`).
10. **Shortcut overlap on Linux.** `Fill right` (Ctrl+R) overlaps `QKeySequence::Replace` on KDE
    and the Refresh binding on some desktops (`mainwindow.cpp:891-906, 915-916`).
11. **`ERROR.TYPE` mismatch.** It returns `#N/A` for `#SPILL!`/`#CALC!`; Excel returns 9/14
    (`formulas/errors.py:18`).
12. **Desktop interpreter lookup can hit the Store stub on Windows.** It tries `python3` before
    `python` (`desktop/servicepaths.cpp:42-44`). On Windows, `python3` may be the Microsoft Store
    alias stub that opens the Store.

---

## 4. Accuracy corrections

### 4.1 Desktop UI (labels, menus, buttons, dialogs)

Verified against `desktop/`. "Actual" is the shipped label.

**Quick Start**

| Doc location | Doc says | Actual / fix | Evidence |
| --- | --- | --- | --- |
| first-workbook.md §4; tour §2 table (Home) | Home tab has **Currency** (`$`) button; Number Formats `$`, `%`, `.00` | No Currency band button. Band has **General**, **0.00**, **%**, **More Decimals**, **Fewer Decimals**. Currency is only in **Format Cells → Number → Currency** and displays `20.50 USD`. Rewrite step 4 to use **0.00**, or Format Cells for currency. | `commandband.cpp:622-630`; `formatcellsdialog.h:85,97` |
| first-workbook.md §1, §7; keyboard-shortcuts.md "Save / Save a Copy" | ⌘S/Ctrl+S = Save a copy | Ctrl+S is **File → Save**; on an untitled workbook it opens the save-a-copy dialog. **Save a copy…** is `QKeySequence::SaveAs`: ⇧⌘S (macOS), Ctrl+Shift+S (Linux), **no shortcut on Windows**. Explain both. | `mainwindow.cpp:861, 6779` |
| first-workbook.md §4.5; editing-and-types.md Undo; keyboard-shortcuts.md | Redo = Ctrl+Y on Windows/Linux | `QKeySequence::Redo`: Ctrl+Y on Windows, **Ctrl+Shift+Z on Linux**, ⇧⌘Z on macOS. Split the Windows/Linux column where they differ. | `mainwindow.cpp:878` |
| first-workbook.md §5; lists-sort-and-filter.md steps | "Confirm **First row is header**", "enable a numeric filter on **Quantity** (`> 2`)", "Click **Apply**" | Checkbox reads **First row is a header**. Columns are picked with a numeric **Source column (A=1)** spin box, not by header name. Value type defaults to **Text**, so `> 2` needs **Number** selected. The button is **OK**. Rewrite as exact steps. | `listcriteriadialog.h:28,32,57-61` |
| first-workbook.md §5; lists-sort-and-filter.md banner; tour §5 | Banner button **Clear list view** | Banner buttons are **Edit Criteria…** and **Clear Filter**. Data band: **Clear Filter**. Only the Data *menu* says **Clear list view**. | `mainwindow.cpp:7235-7236, 1082`; `commandband.cpp:734` |
| tour §1 | Storage badge `SQLite • Managed` | Shows **SQLite · Auto-saved**, **SQLite · Draft** (untitled/recovery), **SQLite · Read-only**, **SQLite · Repair**, or **Local SQLite** (no workbook). Document all states; they're useful signals. | `mainwindow.cpp:2295-2310` |
| tour §2 density modes | Third mode "Focus / Auto-Hide" | Code calls it **Hidden** (tab click reveals transiently, as documented). | `commandband.cpp:1107,1375` |
| tour §2 Formulas row | AutoSum | Not shown (unbound; §3 item 6). Remove until it ships. | `commandband.cpp:475-476,688,958` |
| tour §2 Data row | SQL Workbench, Refresh Stored Data, Operation Jobs | Labels are **Tables & SQL**, **Create Table**, **Save View**, **Apply View**, **Clear Filter**, **Refresh Stored**, **Jobs**. | `commandband.cpp:729-750` |
| tour §2 Python row | "Event Rules badge", "Receipts & Logs" | The badge shows **Python approval status**. The button is **Jobs & Logs**. | `commandband.cpp:771-775,783` |
| tour §2 Home row | Paste Values/Formats, Fill/Clear on Home | Home has Paste/Copy/Cut, Painter, **Fill Down**, **Clear** (contents). Paste values/formats, Fill numeric series, Clear all are in the **Edit** menu; Clear formatting is in **Format**. | `commandband.cpp:582-637`; `mainwindow.cpp:887-907,947` |
| tour §3; View toggle | "View → Workbook Navigator" | Dock title and toggle are **Workbook**. Decide on one name (code or doc) and use it everywhere. | `mainwindow.cpp:1738,1744` |
| tour §3 navigator bullets; sheets-and-structure.md intro | Navigator lets you rename, duplicate, hide/unhide, color sheets; section "Tables" | Navigator context menu offers **Open**, **Add sheet**, **New saved query** only. Section is **SQLite Tables (n)**. Hide/unhide and tab color are on the **sheet-tab right-click menu**. | `workbooknavigator.cpp:372,735-775`; `mainwindow.cpp:5393-5405` |
| tour §5 banners; python-workspace.md Pick from sheet | Banner text "Picking a reference for Python · Esc to cancel"; rule-rejection banner links to Issues; refresh banner links to Issues | Banner text is "Picking a cell or range reference for Python · Click or drag cells · Esc to cancel" (doc text is the status-bar text). Rule-rejection **Inspect Rule** opens the Python workspace. External-refresh banner has only **Dismiss**. | `mainwindow.cpp:4265-4269,1189,358-359,1196` |

**Spreadsheet guides**

| Doc location | Doc says | Actual / fix | Evidence |
| --- | --- | --- | --- |
| editing-and-types.md Fill | Fill Down / Right / **Up / Left** | Only **Fill down** (Ctrl+D), **Fill right** (Ctrl+R), **Fill from top-left**. Add the shortcuts. | `mainwindow.cpp:891-906` |
| editing-and-types.md Find & Replace; keyboard-shortcuts.md | "Edit → Find / Replace…" (⌘F) | Two items: **Find in selection…** (Ctrl+F) and **Replace all in selection…** (`QKeySequence::Replace`: Ctrl+H Windows/GNOME, Ctrl+R KDE, none on macOS). Also **Find next/previous** (F3/Shift+F3, Ctrl+G). | `mainwindow.cpp:916-918,925` |
| editing-and-types.md Clear | "Edit / Home → Clear" with three items | **Edit → Clear contents**, **Edit → Clear all (contents and formats)**, **Format → Clear formatting**. Home band has only **Clear** (contents). | `mainwindow.cpp:889-890,947` |
| keyboard-shortcuts.md Clear contents (macOS) | Delete / Backspace | Bound only to `Qt::Key_Delete`. The Mac "delete" key sends Backspace, so this likely doesn't work on a Mac keyboard without fn. Verify on hardware and fix the doc or add a Backspace binding. | `mainwindow.cpp:889` |
| formatting-and-layout.md Fill | Linear/Path gradients "(2–16 color stops)" | Dialog offers **Start** and **End** colours only. Say "two-colour gradients in the dialog; up to 16 stops preserved from XLSX/ODS or via API" (confirm the API part). | `formatcellsdialog.h:283-288` |
| formatting-and-layout.md Borders; compatibility v11 row | "All **14** Excel border line styles" | The list has 13; the 14th in code is `none`. Say "13 line styles (plus none)". | `formatcellsdialog.h:316-322`; `borders.py:10-25` |
| formatting-and-layout.md Freeze Panes | "View → Freeze Top Row / Freeze First Column / Freeze Panes" | **Freeze top row**, **Freeze first column**, **Freeze panes above and left of active cell**, **Unfreeze panes**. | `mainwindow.cpp:1479-1502` |
| formatting-and-layout.md App Settings | "App Settings"; General "general desktop options"; Appearance "density defaults and interface polish" | Dialog title is **DataHorizon Settings**. General shows only the preferences storage path. Appearance has no controls (it says density is managed from the View tab). Describe what exists. | `appsettings.cpp:259-283,405-418` |
| lists-sort-and-filter.md filter criteria | "exact matches, text filters, or blank/non-blank rules" | Operators are `=`, `<>`, `>`, `<`, `>=`, `<=`, `contains`; value types include **NULL**. No blank/non-blank rule. | `listcriteriadialog.h:57-61` |
| lists-sort-and-filter.md Named list views | "Data → Named list views" | **Apply named list view…** and **Delete named list view…**. | `mainwindow.cpp:1078-1079` |
| charts.md Inspector | "Multi-line chart title" | Single-line field, max 255 characters. | `chartpanel.cpp:212` |
| charts.md groupings | Line "Standard", Area "Standard, Stacked" | Panel offers **Clustered** / **Stacked** only. Confirm which groupings apply per type and use the UI's terms. | `chartpanel.cpp:206` |
| keyboard-shortcuts.md Function Helper | Dismiss only via × | **Esc** also closes it. Tab/Shift+Tab move between parameters; Enter applies. | `functionhelper.cpp:149,252,970-1004` |

**Relational, interop and recovery guides**

| Doc location | Doc says | Actual / fix | Evidence |
| --- | --- | --- | --- |
| structured-tables.md Option 1 | **New Table** | **Create empty table…** | `relationalworkbench.cpp:171` |
| structured-tables.md Option 2 | Insert tab **Table from Selection** | Insert band button is **Table**; menu item **Create table from selection…** | `commandband.cpp:663`; `mainwindow.cpp:833` |
| sql-queries-and-views.md | **SQL** tab, **Run Query**, **Run**, **Save View…** | **Read-only SQL** tab, **Run / Refresh** (Ctrl+Enter), **Save definition…** / **Save as…** | `relationalworkbench.cpp:167`; `queryworkbench.cpp:350-351,370,381` |
| relationships-and-integrity.md | **Inspect relationships** | **Inspect relationship violations…**; also **File → Open for relationship repair…** (undocumented). | `relationalworkbench.cpp:181`; `mainwindow.cpp:876` |
| direct-sqlite-access.md Refresh | "Refresh Stored Data" button | Band: **Refresh Stored**. Menu: **Edit → Refresh stored data** (F5 / ⌘R). | `commandband.cpp:749`; `mainwindow.cpp:915` |
| recovery-and-reliability.md | "File → New", "File → Recovery workbooks", "File → Inspect native workbook…" | **New workbook**, **Recovery workbooks…**, **Inspect native/recovery file…** | `mainwindow.cpp:847,866,871` |

### 4.2 CLI / SDK examples

| Doc location | Problem | Fix |
| --- | --- | --- |
| relationships-and-integrity.md CLI tab | `printf '{"name":"OrdersByCustomer",…}' \| … relationship create` fails ("got multiple values for argument 'name'") | Use `… relationship create OrdersByCustomer` with the JSON minus `name`, or fix the CLI (§3 item 2). |
| relationships-and-integrity.md step 1 | Says to run `relationship inspect` (no `--repair`) after an external orphan edit | Once orphans exist, every ordinary managed open is rejected with `DATA_REPAIR_REQUIRED`. Only `--repair … relationship inspect` works. Say so and show the error. |
| relationships-and-integrity.md step 3 | Preview & apply described, no command shown | Add the real command: `printf '{"mode":"delete","record_ids":["5"]}' \| … --repair FILE relationship repair OrdersByCustomer [--apply]`. Modes are `update` / `delete` (`relationships.py:129`). SDK: `preview_orphan_repair` / `apply_orphan_repair`. Show the desktop path (**File → Open for relationship repair…**). |
| relationships, SQL, CLI guide, direct-SQLite examples | Use `Customers.Region`, `Orders(OrderId, CustomerId, Amount, OrderDate)`, which no example creates | Add one canonical "Customers & Orders" setup snippet (CLI + SDK) on structured-tables.md and link to it from each page. Or drop `Region` from the queries. |
| structured-tables.md | SDK creates `Customers` in `/tmp/store.dhwb`; the CLI tab creates it again in the same file and collides | Use different file names per tab, or note the tabs are alternatives. |
| structured-tables.md Indexes | `table-index` / `create_index` mentioned without example; the obvious `{"columns":["OrderDate"]}` fails `INVALID_SCHEMA` | Document that columns are **column IDs** with direction: `{"table":"Orders","columns":[{"column":"<column-id>","direction":"asc"}]}` (`table_indexes.py:20`). Show how to get IDs (`table-schema`). Consider accepting names. |
| structured-tables.md | Not stated | `read_table` / `table-records read` return values **keyed by column ID**, not name. Say so and show how to map them. |
| sql-queries-and-views.md SDK tab | `run_saved_query` printed `status` is `"running"`; no way to get rows shown | Show polling/reading with `book.query(job_id)` / page reads. |
| cli-guide.md recipes | `merge A1:C1 --center` fails with `MERGE_DISCARD_REQUIRED` because the earlier `apply` example put data in B1 | Add `--confirm-discard`, or merge an empty range. |
| cli-guide.md format-preview | "without opening a workbook" but passes a path | Note that the positional file is required by argparse but never opened or created; any placeholder works. |
| import-and-export.md CLI | `import-spreadsheet` on a non-existent file | It fails with `NOT_FOUND`; run `create` first. In scripts it needs **`--yes`** (otherwise `CONFIRMATION_REQUIRED`, rc 2). |
| sheets-and-structure.md SDK tab | `client.open("/tmp/large.dhwb")` without `create=True` | Add `create=True`, or note it expects an existing workbook. |
| python-sdk.md Option A | `activation_key` used but never obtained | Show `book.code()["activation_key"]` (and the review step) before restarting with `approved_code=[…]`. |
| event-rules-and-hooks.md `--handler` example | Needs `/tmp/Automation.dhwb`, plus a key and fingerprint from nowhere; uses bash `<<<` | Prefix with `python examples/python_automation.py create /tmp/Automation.dhwb` and show where the key/fingerprint appear in its output. Use `printf … \|` or a here-doc. |
| cli-guide.md diagnostics | "Failures print structured JSON… scripts can branch deterministically" | Document exit codes: 0 success, 1 rejection (JSON on stderr), 2 confirmation required, plus the `query run` exit-0-on-failure exception (or fix it, §3 item 7). |
| installation.md "Selecting the Python Interpreter" | "interpreter discovered at CMake configure time" | True for development builds. Installed builds use the bundled `runtime/` if present, else `python3` then `python` on PATH (`desktop/servicepaths.cpp:29-47`). `DATAHORIZON_PYTHON` overrides all. |

### 4.3 Behaviour and limits

| Doc location | Doc says | Actual | Evidence |
| --- | --- | --- | --- |
| editing-and-types.md Undo; formatting-and-layout.md whole-row styles; sheets-and-structure.md | Only *large* structural changes clear Undo; implies row/column inserts are undoable | **Every** structural op clears Undo/Redo, regardless of size: row/column insert/delete; sheet add/rename/reorder/duplicate/delete; name save/delete; sheet table & AutoFilter changes; relational schema ops; module and binding save/delete. History is capped at **100 steps / 16 MiB** and cleared when external edits are detected. Undo is per workbook and **shared across all attached clients**. | `engine.py:3380-3388,3840-3856,1429`; `service.py:976-999` |
| editing-and-types.md Undo list | "approved atomic Python macros" undoable | True for the macro's data edits, but saving or deleting a *module* or *binding* clears history. Say both. | as above |
| event-rules-and-hooks.md "Required rules" | Implies only Required bindings fail edits | **Any** binding that raises fails the whole operation (`BINDING_FAILED`). *Optional* bindings are only skipped (with a notice) when unapproved or failing to load. `required` **defaults to true**. A required, unapproved binding blocks all edits in scope with `BINDING_NOT_APPROVED` (403). | `macro_runtime.py:158-168`; `bindings.py:127,200-207` |
| event-rules-and-hooks.md execution order | Cell handlers first, then table handlers | Each round runs external `--handler` `on_change`, then external `on_table_change`, then workbook bindings in **stored binding order** (cell and table interleaved). Max **16 rounds**, then `HOOK_RECURSION`. | `engine.py:3231-3254`; `bindings.py:163-180` |
| event-rules-and-hooks.md hook names | `on_table_change`, `on_table_structure`, `on_code_structure` | Also `on_change(ctx, changes)` (the base external hook, never named), `on_structure(ctx, event)` (sheet and row/column structure), and `on_name_structure`. Workbook binding events are `cell_change` / `table_change`. | `engine.py:3219-3226`; `names.py:526-539`; `bindings.py:14` |
| event-rules-and-hooks.md limits | Lists code-size limits only | Add timeouts: **2 s** per binding/hook invocation (`BINDING_TIMEOUT`), **2 s** per macro (`MACRO_TIMEOUT`), 2.5 s worker watchdog. Also 16 bindings/workbook, 1 MiB broker messages, 128 KiB macro arguments, 8 MiB change images. | `hooks.py:140`; `macro_runtime.py:180` |
| python-workspace.md `ctx` table | Lists value/get/set/values/table_* with ref-only signatures | 9 methods: `get`, `value`, `values`, `set(ref, source, kind="auto")` (or `sheet,row,col` forms), `table_schema`, `table_get(table,row_id,columns=None)`, `table_set`, `table_insert`, `table_delete`. A bare ref without `!` resolves **only as a defined name**: `ctx.value("B3")` fails with `REFERENCE_NOT_FOUND`. Expression names are rejected. | `hooks.py:66-100`; `references.py:15-21` |
| event-rules-and-hooks.md example | Uses `change["sheet"]` etc. without defining `changes` | Document the change item: `{sheet: <sheet id>, row, col, before, after, action}`, with `before`/`after` = `{source, kind, style}` or `None`. Note `sheet` is an **ID**, not a name. | `engine.py:3171,3236` |
| formulas-and-calculation.md session overlay | `#LIMIT!` and `#CYCLE!` evaluate in the overlay | `#CYCLE!` and deterministic `#LIMIT!` **are stored**. Only non-storable results (time-budget timeouts, the 8 MiB cache cap) use the overlay. The overlay also covers `SUBTOTAL`/`AGGREGATE`, D-functions, `@`/`#` operators and callable names; list them or say "including". | `calculation_results.py:11-12,256` |
| formulas-and-calculation.md operators table | `-2^2 = -4`, right-assoc `^`; case-sensitive text compare; "strict type rules" | Accurate for DataHorizon but **differs from Excel**. Add a clearly labelled "Differences from Excel" callout: precedence (`-2^2`, `2^3^2`), case-sensitive `=`/`<`, and mixed-type/blank comparisons returning `#VALUE!` (`=A1=""` on a blank). Link it from the Compatibility page. (Or fix the engine; §3.) | `parser.py:335-336,422`; `evaluator.py:956-978` |
| import-and-export.md CSV bounds; compatibility table | "10,000 records, 10,000 fields" | At most 10,000 records **and at most 10,000 cells total** (1,000×11 is rejected). Time typing is ISO-only (M-D-Y/D-M-Y apply to dates only). Locale-date, locale-datetime and `timestamp_utc` column types exist but aren't documented. | `csv_import.py:17,61-63` |
| import-and-export.md formula mode | `mixed` is the default | CLI default is `mixed`; **REST default is `formulas`**. State both. | `cli.py:460`; `interchange.py:70` |
| charts.md; compatibility limits | "up to 64 charts per import" | `LIMIT_CHARTS = 64` is a **workbook-wide** cap. | `charts.py:26,525` |
| recovery-and-reliability.md Save a copy | "verifying … within a 5-second cooperative budget" | The **entire** copy plus validation must finish in 5 s, or it fails with `TIMEOUT`. Files over 2 GiB can't be snapshotted or exported (`SNAPSHOT_BYTES`). Large workbooks therefore can't use Save a copy today. Say so, and point to a file-copy alternative while the workbook is closed. | `engine.py:55,4533-4548` |
| direct-sqlite-access.md direct-sql note | Rejects PRAGMA/ATTACH/DETACH/VACUUM/BEGIN/COMMIT with `UNSUPPORTED_DIRECT_SQL` | Authorizer blocks transactions, **savepoints**, PRAGMA, ATTACH, DETACH. `VACUUM` fails with a raw SQLite error. Output also includes `"mode":"direct"`. | `cli.py:31-32` |
| rest-api-guide.md lifecycle step 1 | `POST /v1/open` returns handle ID `workbook` | Key is **`id`** (also `workbook_id`). The startup line also includes `api_version`. | `service.py:999`; `client.py:376` |
| rest-api-guide.md | "OpenAPI 3.0" | Spec is 3.0.3. Fine; optionally say `3.0.3`. | — |
| compatibility-and-limits.md; core-concepts.md | Format upgrade path described only for v9→v13 | **Any managed write to a v1–v8 file silently upgrades it to v9+**, after which older builds can't open it. Opening a newer/unknown format fails with `FORMAT_VERSION` (409). Users need this before sharing files across builds. | `engine.py:1198-1200,3710-3711` |
| sql-queries-and-views.md | "standard SQLite SELECT … window functions" | Add the restrictions: function allowlist (`query_sql.py:10`), `:name` parameters only (max 64), SQL ≤ 64 KiB, BLOB results rejected (`QUERY_VALUE`). Queries see **only registered structured tables**, not sheet cells or `dh_*`; the last point is a common first question. | `query_sql.py` |

---

## 5. Keyboard shortcut reference: rebuild

`reference/keyboard-shortcuts.md` has the errors listed in §4.1 (Save, Redo, Clear on macOS,
Find/Replace, Function Helper Esc). It also omits many shortcuts that exist in code. Rebuild it from
the code, ideally generated from the `QAction` table; see §8. Shortcuts that exist but are
undocumented:

- **File:** New (Ctrl+N), Open (Ctrl+O), Close (`QKeySequence::Close`), Save a copy (⇧⌘S / Ctrl+Shift+S on Linux).
- **Edit:**
  - Paste values only (Ctrl+Shift+V), Fill down (Ctrl+D), Fill right (Ctrl+R).
  - Refresh stored data (F5 / ⌘R).
  - Find next/previous (F3 / Shift+F3, Ctrl+G), Replace (Ctrl+H on Windows).
- **Navigation:** Jump to data boundary (Ctrl+Arrow), Extend to data boundary (Ctrl+Shift+Arrow),
  plus Qt defaults F2, Ctrl+Home, Ctrl+A, PgUp/PgDn (verify each).
- **Accessibility:** Read current cell… (Ctrl+Shift+I).
- **Tools:** Function helper (Ctrl+Shift+A).
- **Query workbench:** Run (Ctrl+Enter).
- **Python workspace:** Save module (Ctrl+S); Return on a traceback line jumps to the code.
- **Command Palette:** ↑/↓/PgUp/PgDn. Note it also searches tables, queries and macros.

Platform columns: "Windows / Linux" is wrong wherever Qt standard keys differ (Redo, Replace, Save
As). Use three columns, or footnotes.

Sources: `mainwindow.cpp:812-930,1529-1534,2016`; `queryworkbench.cpp:381`;
`pythonworkspace.cpp:373,1438`; `commandpalette.cpp:550-566`.

---

## 6. Content gaps (new pages or sections)

### 6.1 Windows (and PowerShell) instructions — P1

Every CLI/SDK/service example is POSIX-only. On Windows:

- **Environment variables.** `PYTHONPATH=service python3 …` doesn't work in PowerShell or cmd. Use
  `$env:PYTHONPATH="service"`. The same applies to `export DATAHORIZON_TOKEN` and the
  `DATAHORIZON_PYTHON=… open ….app` example (macOS-only).
- **The `python3` name.** `python3` may be the Microsoft Store alias stub. Recommend `py -3` or `python`.
- **`/tmp` paths.**
  - Git Bash rewrites `/tmp/x` CLI arguments to `%TEMP%\x`.
  - Inside Python code and REST JSON bodies, `/tmp/x` means `C:\tmp\x`.
  - So a workbook created by a CLI example isn't found by the next SDK example. Where `C:\tmp`
    doesn't exist, you get `STORAGE_ERROR`.
  - Recommendation: use a relative path (`demo.dhwb`) or an explicit placeholder in all examples.
- **Shell syntax.** `printf … |`, `<<<`, `"$PWD/…"`, `$PORT` and `sqlite3` have no direct
  PowerShell/cmd equivalent (`sqlite3` isn't installed by default).
- **Quoting.** Single-quoted JSON arguments (`--style-json '{"bold":true}'`) are mangled by
  Windows PowerShell 5.1. They work in PowerShell 7. Recommend piping JSON via stdin or using
  PowerShell 7.
- **Attaching the desktop.** The `--connect` example only shows the macOS bundle path. Add
  `.\build\Release\DataHorizon.exe --connect …`.

**Recommendation:** extend the existing `:::tabs[sync=os]` mechanism to CLI blocks, with
bash/zsh and PowerShell 7 tabs. Or add a single "Using the CLI on Windows" section to
installation.md and cli-guide.md that sets `PYTHONPATH` once and maps the idioms.

### 6.2 Python reference — P1

The current pages are tutorials. Add a reference page, **Python API: `ctx`, macros & handlers**, covering:

- All 9 `ctx` methods with signatures, return shapes, accepted `kind` values, and reference
  resolution rules (bare ref = defined name only; quoting sheet names).
- **Change items:** `changes` item schema for `cell_change` and `table_change`, and the event
  payloads for `on_structure`, `on_table_structure`, `on_code_structure`, `on_name_structure`.
- **Ordering and limits:** execution order and the 16-round limit; the timeout table.
- **Macros:** the macro declaration schema (types, nullability, defaults, return type); what
  `print()` logging captures and its bound.
- **Required vs optional bindings:** the default and exact failure semantics (§4.3).
- **External-handler file contract:** which functions it may define, opt-in rules for table
  events, and how to load it on desktop vs service vs CLI vs SDK.
- **Imports:** what the worker's Python environment can import (stdlib only? `DATAHORIZON_PYTHON`
  environment?) and the `-I` isolated-mode implications for `sys.path`.

Also fix a teaching gap in python-workspace.md. The macro uses `ctx.value("PenQuantity")` and
`"Total"`, but no step defines those names. Add "Define Workbook Names `PenQuantity` = `Supplies!B3`
and `Total` = `Supplies!D6`" before the code.

### 6.3 Errors & troubleshooting — P1

- **Error-code reference.** Every failure is `{code, message, outcome: rejected | rolled_back |
  unknown, …}` (`engine.py:312-316`), but there is no list of codes. Generate one, like the
  function catalog, covering at least: `STALE_STATE` (409), `FORMAT_VERSION`,
  `DATA_REPAIR_REQUIRED`, `REPAIR_SCOPE`, `OPEN_MODE_CONFLICT`, `BINDING_FAILED`,
  `BINDING_NOT_APPROVED`, `HOOK_RECURSION`, `MACRO_TIMEOUT`, `MERGE_DISCARD_REQUIRED`,
  `CONFIRMATION_REQUIRED`, `UNSUPPORTED_DIRECT_SQL`, `QUERY_VALUE`, `TIMEOUT`, `INVALID_SCHEMA`,
  `REFERENCE_NOT_FOUND`, `NOT_FOUND`, `STORAGE_ERROR`. For each: meaning, outcome, what to do.
- **Troubleshooting page.** Cover:
  - Service won't start or wrong Python is picked up.
  - Store-alias `python3` on Windows.
  - "Workbook file does not exist".
  - `STALE_STATE` when two clients write.
  - `DATA_REPAIR_REQUIRED` after an external edit.
  - `FORMAT_VERSION` opening a newer file.
  - Macro timeouts.
  - Save a copy `TIMEOUT` on large files.
  - Where logs and recovery files live per OS.
  - How to reset settings.

### 6.4 Files, saving, sharing and versions — P1

The save model is unusual: auto-commit, Ctrl+S that is not "save", and Save a copy that switches
the window. It's spread across first-workbook.md, core-concepts.md and recovery-and-reliability.md.
Add a task page, **Opening, saving & sharing workbooks**:

- **Opening and saving:**
  - New, Open, **Open read-only…**, recent files (if any).
  - What Save does on titled vs untitled workbooks; Save a copy; where untitled recovery files
    live on each OS.
- **Format versions:**
  - Format-version upgrades on write (including the silent v1–v8 → v9 upgrade).
  - "Undo never downgrades".
  - Opening in an older build fails (`FORMAT_VERSION`).
- **Sharing:**
  - Python approval does **not** travel with the file; the recipient must review and approve.
  - Direct-SQLite edits by others; backups (copy the file while closed; the 5 s / 2 GiB
    Save-a-copy limits).
- **Concurrency:**
  - Two processes can open the same file. There is no lock, just a 1 s SQLite busy timeout and
    `data_version` change detection.
  - Several clients attached to one service share one engine, so they share Undo.
  - Read-only vs writable on the same path gives `OPEN_MODE_CONFLICT`.
  - Service caps: 128 handles, 8 open workbooks.

### 6.5 Other gaps

- **Installation.**
  - Minimum OS versions: macOS 15 is the CMake deployment target (`CMakeLists.txt:2-3`);
    Windows and Linux minimums are unstated.
  - The macOS development DMG / bundled Python runtime (`tools/macos_installer.py`,
    `tools/stage_runtime.py`, `DATAHORIZON_RUNTIME_ROOT`) and the installed `datahorizon-cli`
    launcher (`desktop/cli_main.cpp`) aren't mentioned. installation.md says "Python remains a
    separate host dependency", which isn't true for a runtime-staged macOS bundle.
  - Uninstall/cleanup: settings, recovery files, `job-*.json` locations.
- **Desktop features with no docs** (see §5 for shortcuts):
  - Open read-only…, Open for relationship repair…, Reconcile unknown operation.
  - Pick reference from another sheet….
  - Enter localized value…, Export list result values / Copy list result values.
  - Move sheet left (there is no "move right"; is that intentional?).
  - Help → Formula functions…, Preview capabilities.
  - Format menu quick items (General, Text, Percentage, Align top/middle/bottom, All/Clear borders).
  - The Formulas-tab calculation badge.
  - Relational workbench: Sort and filter…, Choose displayed columns…, Indexes…, Export complete
    table/filter…, record Copy/Paste values, record-level Undo.
  - Query workbench: Displayed columns…, Delete saved definition…, double-click the schema tree to insert.
  - Navigator header buttons and child nodes (columns, macros, rules).
- **CLI subcommands never mentioned in the guides** (20 of 48):
  - Python and names: `code`, `bindings`, `names`.
  - Sheet tables and AutoFilter: `sheet-tables`, `sheet-table-delete`, `auto-filter-clear`.
  - Sheet geometry: `unmerge`, `sheet-hide`, `sheet-unhide`, `sheet-freeze`, `sheet-dimensions`.
  - Structured tables: `table-export`, `table-drop`, `table-schema`, `table-browse`, `table-from-range`.
  - Operations and jobs: `operation-status`, `cancel-operation`, `calculate`, `job`.
  - At minimum, each guide page should show its CLI equivalent. Geometry (freeze, dimensions,
    hide) and table schema/export are the most useful.
- **SDK methods missing from the python-sdk.md capability table.**
  - Most useful: `preview_orphan_repair`, `apply_orphan_repair`, `drop_relationship`,
    `drop_index`, `rename_query`, `delete_query`, `query`, `export_table`, `operation_status`,
    `refresh`, `close`, `preview_record_edits`, `apply_record_preview`, `Client.capabilities`,
    `Client.functions`, `Client.inspect_native`, `Client.convert_value`, `Client.prepare_csv`.
  - Better: generate an SDK reference from docstrings (see §8).
- **REST reference.** It lists 92 operations with one-line summaries. It has no request/response
  schemas, no action catalog for `POST …/operations` (the most important endpoint), and no error
  responses. Render schemas from the OpenAPI spec, or at least document the operation `action`
  catalog with payload fields.
- **Capabilities.** `GET /v1/capabilities` reports the authoritative limits: `max_operation_cells`
  10,000, `max_viewport_cells` 4,096, query result 100k rows / 1M values / 64 MiB spool,
  `max_bindings` 16, `max_upload_bytes`, `max_import_cells`, and supported format versions.
  Mention it on the limits page as the machine-readable source, and add the missing rows.
- **Not-supported list.** Printing and page setup, comments, hyperlinks, data validation and
  conditional formatting are absent. The compatibility page lists some of these under "Not yet",
  but **printing** isn't mentioned anywhere. Spreadsheet users will look for it.
- **Glossary.** Add Activation key vs fingerprint (the docs use both), Binding (required/optional),
  Handle, Owner channel vs `--approve-code`, Projection, Repair mode, Session overlay, Staged job,
  and Storage badge states.
- **Accessibility.** The tour claims keyboard and screen-reader accessibility. A short page on
  Read current cell (Ctrl+Shift+I), keyboard-only chart manipulation, and VoiceOver/NVDA status
  would back that up.

---

## 7. Clarity, audience and structure

1. **Move implementation internals out of task pages** (into the Compatibility reference or the
   Doxygen developer docs). Examples:
   - `dh_calc_*`, "64-row sum-mode SHA-256 input digests", `sheets_digest`, interval-tree index,
     `CALCULATION_VERSION = 10`.
   - "three-tier preemptive background worker", "v2 durable sidecar journals",
     "`O(log K)` metadata", "compact RLE default styles (`sheet_styles`)".
   - "bounded formula-aware move contract", internal action names in GUI steps
     (`rows_insert` next to **Insert selected rows…**).

   A user needs "Formulas keep their last results when you reopen a file; DataHorizon detects
   external edits and recalculates what changed", not the digest algorithm. Keep one "How
   calculation storage works" section for the curious.
2. **Remove format-version tags from feature headings and labels**: "Custom (v12)", "Defined
   Names & Name Manager (v13)", "Structured table references (v13)", "Freeze Panes (`64 × 26`)".
   Users don't choose format versions. Keep version information on the Compatibility page and in
   one "file format versions" note.
3. **Tone.** Cut filler and superlatives. "cleanly" appears 23 times; with "seamlessly",
   "instantly", "crisp" and "perfect" there are 28 such words. There are also exclamation marks
   in tips. Several "never" guarantees are now known to be inaccurate (Undo, bindings), and
   absolute language makes those errors more damaging. Prefer precise, testable statements.
4. **Reduce repetition.** The "direct SQLite edits never replay handlers" explanation and its
   comparison table appear on core-concepts, direct-sqlite-access, event-rules-and-hooks,
   relationships and the glossary. Keep the full explanation in core-concepts and link to it
   elsewhere with one sentence. The same applies to the Supplies bonus script (first-workbook and
   python-workspace).
5. **Quick Start flow.** First Workbook currently assumes the build is done, and its steps have
   the UI-name problems in §4.1. After fixing them:
   - Add a "What you'll need" line linking Build & Launch.
   - Add expected screenshots or results per step.
   - *(Correction: a prev/next pager already exists. `tools/build_docs.py` renders
     `nav.page-pager`; the review only checked `templates/page.html`.)*
6. **Tour of the Interface uses the same screenshot as First Workbook** and labels regions it
   can't point to. Add an annotated screenshot (callout numbers matching the section numbers).
7. **Home page cards** list feature names ("wider cell styles", "sheet geometry", "native stored
   calculation engine") that mean nothing to a new user. Lead with outcomes.
8. **CLI guide intro.** "48 subcommands" is a count, not guidance. Replace it with "the CLI
   mirrors the desktop; every guide page shows its CLI equivalent". Add a short "CLI cheat sheet
   by task" table.
9. **Consistent terminology.**
   - "Workbook Names" vs "Defined Names".
   - "Saved query view" vs "Saved view" vs "Save View…" vs the UI's "Save definition…".
   - "Chart Inspector" vs "Chart panel" vs "View → Chart".
   - "Workbook Navigator" vs the UI's "Workbook".
   - "Structured table" vs "Excel sheet table": the glossary distinguishes them well, but the
     guides drift. Pick one term per concept, matching the UI, and add a terminology note to
     `docs/user/README.md`.
10. **Examples should be self-contained or explicitly sequential.** Each page's code tabs should
    either start from `create` or say "continues from …".

---

## 8. Generator, tests and process (prevent drift)

1. **Generate counts.** Replace literal 495 / 37 / 532 / 93.0% / "8 of 15" / 48 / format version
   / `CALCULATION_VERSION` with build-time tokens (e.g. `{{count:functions}}`) resolved from the
   live registry, `UNMATCHED_EXCEL_GROUPS`, the CLI parser and `CAPABILITIES`. Literals today:
   - `docs/user/site.json:30,75`; `templates/page.html:66`
   - `index.md` (5×), `glossary.md`, `first-workbook.md`, `formulas-and-calculation.md` (2×),
     `import-and-export.md` (3×), `compatibility-and-limits.md` (2×)
   - `tools/build_docs.py:6,644,715,731-732`

   `tests/test_docs_build.py` only guards the CLI count and format version.
2. **Fix the function-catalog categories.** Map the 19 engine categories (Numeric, Math, "Math and
   trigonometry", Aggregate, Conditional, Inspection, "Lookup and reference", Information (1), …)
   onto Excel's 15 published categories for the filter chips. Or drop the "15 categories" prose.
   The page currently contradicts itself.
3. **CLI reference.**
   - Add argparse `help=` for every argument; 113 of 225 rows are blank.
   - Several commands (`create`, `info`, `read`, `set`, `outcome`) have no description.
   - Add a test that fails on empty help.
   - Render an example per subcommand, from an examples table kept beside the parser.
4. **Generate limits from `CAPABILITIES`.** Most of compatibility-and-limits.md's budget table could
   be rendered from `service.py:46-90` plus named constants, and so stay correct.
5. **Execute the documented examples in CI.** Add a test that extracts the `sh`/`python` blocks
   from `docs/user/content/**` (tagged per page with a setup prelude) and runs them in a temp
   directory. This would have caught every §4.2 failure. Run it on Windows too; that would have
   caught the owner-channel timeout.
6. **Shortcut table from code.** Have `capture_doc_screenshots` (or a small Qt test) dump every
   `QAction` (menu path, text, `shortcut().toString(QKeySequence::NativeText)`) per platform to
   JSON, and render keyboard-shortcuts.md from it. A test can then check that every
   **bold menu label** in the guides matches a real action text, which catches §4.1-style drift.
7. **Version stamp.** Show the source commit and build date in the page footer, next to "Local
   Development Preview", so readers know which build the docs describe.
8. **Contributor note.** Add to `docs/user/README.md`: "When you rename a menu item or button,
   update the user docs in the same PR", plus the terminology list from §7.9.

---

## 9. Suggested implementation order (for the follow-up session)

1. **§3 triage.** Open issues for the product bugs. Decide which to fix in code and which to
   document as known differences: Excel comparison semantics, owner channel on Windows,
   `relationship create`.
2. **Quick Start corrections (§4.1).** First Workbook and Tour of the Interface, plus the
   shortcut fixes in §5. These are the highest-traffic pages.
3. **Example fixes (§4.2)** with the canonical Customers/Orders setup snippet. Add the
   example-execution test (§8.5) in the same PR so the fixes stay fixed.
4. **Behaviour corrections (§4.3):** Undo, bindings, hook order, overlay, CSV, Save a copy, and
   the "Differences from Excel" callout.
5. **New pages:**
   - Opening, saving & sharing (§6.4).
   - Python API reference (§6.2).
   - Errors & troubleshooting (§6.3).
   - Windows CLI tabs (§6.1).
6. **Generator work (§8.1–8.4, 8.6–8.7)** and the remaining reference gaps (§6.5).
7. **Clarity pass (§7)** across all pages once the content is correct.

Each step is independently shippable. Steps 2–4 touch only `docs/user/content/**`. Step 6 touches
`tools/build_docs.py`, `tests/test_docs_build.py`, `service/datahorizon/cli.py` (help strings) and
optionally `desktop/`.
