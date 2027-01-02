# macOS alpha review and draft release notes

**Decision — hold distribution.** The evidence below supports local testing on
Apple Silicon. A development image, a passing build and a signed application
each answer different questions. None establishes clean installation, actual
keyboard use or VoiceOver announcements. Windows and Linux desktop acceptance
remain separate. No release is published by this review.

**Updated January 2, 2027.** The images reviewed below are out of date. The
application now has features, limits and a SQLite version that they lack. Build a
new image for [#207](https://github.com/hybridmachine/DataHorizon/issues/207), and
repeat the checks on it. [What changed](#changes-since-the-reviewed-images) lists
what to test there. No result on this page describes that new image.

## Development candidate reviewed

The [development manifest](evidence/macos-preview-v17.json) identifies
[34365b8](https://github.com/hybridmachine/DataHorizon/commit/34365b80edfdae7f87d831458e14128c327d57f0)
from [#231](https://github.com/hybridmachine/DataHorizon/pull/231). This was
a clean Release build on macOS 26.6.2, arm64, with Qt 6.12.0 and the
[checksum-pinned runtime](../../packaging/runtime-macos-arm64.json)
(CPython 3.13.18, SQLite 3.53.1). The local development DMG was 76,595,530
bytes with SHA-256
`dabf1707237767cc0ff20d62b4f32d906bc0a1c82ba5cb21cd6348f7cecda33f`.
Subsequent keyboard and conversion fixes require a rebuilt image. The digest
identifies only this test image. Rebuilding a DMG can change its bytes.

The private read-only mount and installed prefix passed strict ad-hoc
signature and dependency checks for all 29 Mach-O files. The mounted copy
passed GUI, CLI, SDK, reviewed SQL, approved macro, Undo, snapshot, Supplies
and export tests on a system-only PATH. Removing its interpreter and then
its service launcher in separate negative tests produced startup errors.
The Supplies history was 18.00, 20.50, 18.00 and 20.50.

The [licensing inventory](../../LICENSES.md) and manifest cover six Qt
frameworks, eleven plugins, the pinned Python runtime and the chart font.
The installer matched 187 files to source. All 13 distinct extension notice
paths in PYTHON.json were present, as were pip's license directory and
the DejaVu license and matching font hash. The archive contained the
GPL-3.0-only project notice, COPYING, build and installation scripts and
dependency manifests. The six recorded sizes and digests were rechecked
against the local files. The [Qt source list](../../packaging/qt/6.12.0/sources.json)
covers QtBase and QtSvg. CPython source and the full runtime build archive
accompanied that image. Later images replace these archives with `SOURCES.md`,
which links to Qt, CPython, the runtime's build scripts, the ten libraries built
into the runtime and the chart font. The versions match those the pinned runtime
reports. The itcl and thread libraries are built from the Tcl archive. On
December 23, 2026 all 14 linked archives matched their recorded SHA-256 values,
and both pinned Git commits existed. DataHorizon keeps no copies of them. Since
then the list also has the SQLite 3.55.0 of the application. Repeat the check
before each public delivery, with open internet access:

```bash
python3 tools/check_sources.py
```

It reads the archives without saving them and ends with an error unless every
source is the same. On January 2, 2027 eight of the 15 archives matched. The
other seven and the two commits were not checked, because that computer could not
reach their hosts. A different checksum stops the release.
Replace a dead link with a source that has the same checksum. The owner makes the final licensing decision.

## Scope and evidence

Use the [original stories](../../output/pdf/datahorizon-everyday-spreadsheet-user-stories.pdf)
for the four criteria under each ID. The table names the automated checks and
the remaining user-visible limits. The
[baseline build](https://github.com/hybridmachine/DataHorizon/actions/runs/50455836282)
ran the full macOS suite at `1acee24`. The
[desktop tests](../../tests/test_desktop.cpp) and
[service tests](../../tests/test_engine.py) contain the named scenarios.
A passing test covers its fixture only. Repeat the physical steps on the exact
candidate for [#202](https://github.com/hybridmachine/DataHorizon/issues/202)
and the keyboard and VoiceOver steps for [#203](https://github.com/hybridmachine/DataHorizon/issues/203).

| DH-US | Tested behavior | Limits or outstanding checks |
| --- | --- | --- |
| 01 Create | `managedSupplies` starts a workbook, selects cells and enters data without a schema. | Check native Save destination, visible names and switching from an existing workbook. |
| 02 Open | File mode controls, service restart, read-only checks and [calculation state](../../tests/test_calculation_desktop.cpp) cover native reopen. | Check Finder launch and inaccessible files on a clean Mac. |
| 03 Import | CSV preview, typed columns, invalid conversions and [workbook review](../../tests/test_workbook_interchange.py) cover the supported inputs. | Preserve 00123 as text. Review changes and omissions before Apply. Excel acceptance remains open. |
| 04 Save | Draft discard confirmation, restart, [failure and receipt tests](macos-failure-recovery.md) distinguish committed data, pending work and failures. | Check closing with real active input and relaunch. A lost reply can leave an unknown outcome. |
| 05 Navigate | Grid accessibility, tile eviction, address editing and whole-axis commands cover bounded navigation. | Check pointer selection and rapid input across panes and scales. |
| 06 Edit | Explicit text, localized entry, cancelled drafts and clear operations distinguish input and presentation. | Confirm native focus after a rejected draft. |
| 07 Clipboard | Delayed Cut, special paste, size limits and [reference maintenance](https://github.com/hybridmachine/DataHorizon/pull/230) cover supported rectangles. | Check tab-separated exchange with another app. Some partial moves are refused. |
| 08 Fill | [Directional fill](../../tests/test_directional_fill.py) and Supplies cover formulas and repeated values. | Check series selection and preview on the installed desktop. Batch progress can outlive cancellation. |
| 09 Formulas | [Formula entry and display](../../tests/test_calculation_desktop.cpp) and Supplies check editable sources and totals. | The function catalog does not guarantee Excel semantics. Unsupported expressions can produce errors. |
| 10 Recalculate | Viewport tests discard stale completions. The calculation suite covers dependent changes and errors. | Verify pending, circular and corrected cells with VoiceOver. |
| 11 Structure | [Large structural edits](../../tests/test_large_structure_engine.py), deletion warnings and broken references cover shifts and refusal. | Structural edits can clear history. Review damage before deletion. |
| 12 Sheets | [Sheet tests](../../tests/test_sheets.py) cover identity, rename, duplicate, cross-sheet formulas and deletion. | Recheck tab order and destructive confirmation on the installed app. |
| 13 Format | [Style](../../tests/test_styles_desktop.cpp) and [number format](../../tests/test_number_format_desktop.cpp) tests distinguish stored values, rendering and clearing. | Check contrast in both appearances. Export can change display. |
| 14 Layout | [Geometry tests](../../tests/test_geometry_desktop.cpp) cover hidden sections, sizing and panes. | Check wrapping, scrolling and restored view at each actual display scale. |
| 15 Sort | [Ordering tests](m3-m5-next-ten.md) and projected row edits exercise key precedence and row identity. | Confirm header and scope review on the installed app. Preserve complete records. |
| 16 Filter | [Record operations](../../tests/test_record_operations.py) check edits by visible ID and preservation of hidden rows. | Check criteria, no matches, clearing and an edit that removes its row from view. |
| 17 Search | [Paged search](../../tests/test_find_pages.py) and Replace All preflight cover counts and rejection. | Check scope and displayed text versus formula source in the dialog. |
| 18 History | [Supplies](../../tests/qualify_supplies_interchange.py) checks Undo and Redo. Engine tests cover bounded history and rollback. | History is limited. External effects are irreversible through workbook Undo. |
| 19 Export | Supplies checks CSV, XLSX and ODS. Protected destination tests cover aliases, failed writes and digest mismatch. | Check loss reports before sharing. Vendor visual inspection remains incomplete. |
| 20 Rules | `managedRequiredHook` and [recovery tests](../../tests/test_failure_recovery_clients.py) cover rejection, rollback and direct edits. | Verify rejected drafts and post-commit warnings using physical controls and speech. |

The table predates these features. Map them to results from the new image too:

| Added since | Automated checks | Check on the new image |
| --- | --- | --- |
| Live views of sheet data, their grid, charts and exports | `views_desktop`, [view tests](../../tests/test_saved_views.py) | Save a view, change a cell it reads, and look at the view again. |
| The wizard that builds a view in steps | `view_wizard` | Join two sheets with pointer and keyboard, and with VoiceOver. |
| Keys as in Excel | `excel_shortcuts` | Try the [listed keys](excel-shortcut-audit.md) on a physical keyboard, also one that is not US English. |
| File ▸ Open Recent | `recent_workbooks` | Relaunch, open a recent file, and try one that was moved. |
| SQLite 3.55.0 of the application | Package check, `test_sqlite_runtime` | Repeat the [capacity limits](https://github.com/hybridmachine/DataHorizon/issues/205). |

## Changes since the reviewed images

Draft text for testers who used an earlier image:

- **Ask questions of your sheets with SQL.** Save the answer as a live view, which
  follows the sheet when its data changes. A wizard can build the view in steps,
  and shows the SQL. Chart or export a view from its own tab.
- **More keys work as in Excel**, for example `⌘T` for a table. Some old keys
  changed: `⌘R` only fills to the right, and refresh is `F5`.
- **Open Recent** in the File menu lists the last five workbooks.
- **Large workbooks wait less.** Saving a copy has more time. Sorting, filtering,
  searching and queries no longer hold up your edits. Editing meanwhile ends such a job. Start it again.
- **The file format changes with the first sheet source or view.** That workbook
  moves to format version 18, and older images cannot open it. Keep a copy before
  you try this. Undo does not take the upgrade back.
- **Very deep queries can fail.** The SQLite of the application refuses subqueries
  nested 100 deep and chains of 99 `WITH` queries.
- **Third-party source is linked** in `SOURCES.md` and no longer part of the
  download.

## Notes for preview testers

- **Install** only a verified test build on macOS 15 or later on Apple Silicon.
  Copy the application to Applications. Keep the previous version and a
  separate native backup before testing upgrades. Do not bypass Gatekeeper.
- **Save and recover** by choosing a native file at first Save. Later committed
  edits persist in SQLite. Keep a snapshot before changing formats. If a reply
  is lost, look up the original operation ID before retrying. Inspect incomplete
  copies separately. [Recovery guidance](macos-failure-recovery.md) describes
  when an outcome remains unknown.
- **Approve Python** only after inspecting trusted workbook code. The service
  runs it on the local machine. A transaction can roll back workbook changes
  but cannot undo external effects. Direct SQLite access bypasses handlers and
  calculation. Refresh invalidates derived state without replaying skipped events.
- **Exchange copies** while retaining the native original. CSV loses workbook
  structure. Formula caches can be stale or absent. Names, arrays, formatting,
  table definitions and charts may change in XLSX or ODS. Workbook Python
  does not transfer as executable Excel or Calc code.
- **Plan capacity** using the [measured workloads](macos-capacity-qualification.md).
  Keep space for a full extra workbook and job files. A small result can require
  a full snapshot. Check committed batches after cancellation.

## Release blockers

Before distribution, complete [source and image review](https://github.com/hybridmachine/DataHorizon/issues/206),
[Developer ID, notarization, Gatekeeper and clean installation](https://github.com/hybridmachine/DataHorizon/issues/207),
the physical checks above and the [capacity review](https://github.com/hybridmachine/DataHorizon/issues/205).
Rerun acceptance if either the source revision or final artifact digest changes.
