DataHorizon saves differently from most spreadsheet applications: every edit you submit is written to the workbook file as soon as it commits, so there is no unsaved state to lose. This page explains how to open workbooks, what **File → Save** and **File → Save a copy…** do, how file format versions affect sharing, and what happens when more than one program uses the same file.

## Opening Workbooks

| Command | Shortcut | What it does |
| --- | --- | --- |
| **File → New workbook** | `⌘N` / `Ctrl+N` | Creates an untitled workbook in your recovery folder. The storage badge shows **SQLite · Draft**. |
| **File → Open…** | `⌘O` / `Ctrl+O` | Opens a `.dhwb` file for editing. The badge shows **SQLite · Auto-saved**. |
| **File → Open Recent** | — | Lists the five workbooks that you opened or saved last, the newest first. See [Open Recent](#open-recent). |
| **File → Open read-only…** | — | Opens a file without allowing edits and without upgrading its format version. The badge shows **SQLite · Read-only**. |
| **File → Open for relationship repair…** | — | Opens a file whose structured tables have orphan records, allowing only reviewed repairs. The badge shows **SQLite · Repair**. See [Relationships & Orphan Repair](../relational/relationships-and-integrity.html). |
| **File → Recovery workbooks…** | — | Opens the recovery folder, where untitled workbooks are kept. |

The CLI and SDK open files the same way: the CLI uses `create` for a new file, `--readonly` for read-only access, and `--repair` for repair mode; the SDK uses `client.open(path, create=True)`, `readonly=True`, or `repair=True`.

### Open Recent

**File → Open Recent** opens a workbook for editing, like **File → Open…**. Point at a name to see its folder. When two names are the same, the menu shows the folder too.

- A workbook is added when you open it, in any mode, and when you use **Save** or **Save a copy…** to write a new file. Untitled workbooks are not added; they are in **File → Recovery workbooks…**.
- When a file was moved, renamed, or deleted, a message says so and the name is removed from the list.
- **Clear Recent** empties the list. It does not delete any workbook.

The list is stored with the settings of the app on this computer.

## Saving

Edits commit to the file immediately, so saving is about **naming** a workbook or **copying** it:

- **File → Save** (`⌘S` / `Ctrl+S`):
  - On a workbook that already has a file name, Save does not need to write anything. The status bar confirms `Stored automatically • Save confirmed`.
  - On an untitled workbook, Save asks for a file name, writes a validated copy there, and **switches the window to the new file**. Later edits go to the new file. The untitled file stays in the recovery folder.
- **File → Save a copy…** (`⇧⌘S` on macOS, `Ctrl+Shift+S` on Windows and Linux) writes a validated copy to a new path and **keeps the current workbook open**. Later edits continue to go to the original file, not the copy.

Both commands write the copy with the same rules:

- The destination must not exist yet. An existing file is never replaced; choosing one fails with `SNAPSHOT_FAILED`.
- The copy and its checks may take 10 seconds, and one more for each 10 MB of the workbook. If the service times out or confirmation is lost, the original stays open. Preserve the destination and [inspect the copy](recovery-and-reliability.html) before relying on it.

See [Troubleshooting](troubleshooting.html#where-datahorizon-keeps-files) for where the recovery folder is on each operating system, and [Keyboard Shortcuts](@root/reference/keyboard-shortcuts.html) for all shortcuts.

## File Format Versions

Each `.dhwb` file records a native format version. This build reads versions 1 through {{format_version}} and creates new files at version {{new_file_format_version}}.

- **Upgrades happen on write.** A workbook moves to a newer version the first time a managed write uses a feature that needs it, for example a merged cell, a custom number format, or an Excel sheet table. Undo does not move it back.
- **Old files upgrade silently.** Any managed write to a version 1–8 file upgrades it to version 9 or later, without a prompt.
- **Older builds cannot open newer files.** A build that does not support a file's version rejects it with `FORMAT_VERSION`. Opening a file read-only, or checking it with `inspect`, never upgrades it.

If you share workbooks with people who use an older build, open shared files read-only, or agree on a build first. [Compatibility & Limits](@root/reference/compatibility-and-limits.html#native-file-format-versions) lists what each version adds.

## Sharing Workbooks

- **Python approval does not travel with the file.** Approving workbook code approves an exact version of it for your own service only. When someone else opens the workbook, its Python code stays inactive until they review and approve it themselves (**Review & Approve** in the desktop app, or `--approve-code` for a service). Rules that are required and not approved block edits in their scope.
- **Other people's direct SQLite edits** are picked up when DataHorizon refreshes the file: it reloads the stored data and recalculates formulas, but it does not run the Python rules that the external edit skipped. See [Direct SQLite Access](direct-sqlite-access.html).
- **Backups:** Close the workbook first (and stop any service that has it open), then copy the `.dhwb` file. A copy taken while DataHorizon is writing can be inconsistent. **File → Save a copy…** takes a consistent copy of an open workbook, within the 5-second limit above.
- **Exchanging with Excel or LibreOffice:** Export to XLSX or ODS. Python code, structured tables, and queries are left out of the exported file; see [Excel, ODS & CSV Interchange](import-and-export.html).

## Using a Workbook from Several Programs

- **One service, several clients:** The desktop app, CLI (`--url`), and SDK can attach to the same service. They share one copy of the open workbook, so their edits go into **one shared Undo history**. Undo keeps up to 100 steps or 16 MiB per workbook; structural changes such as inserting rows or adding sheets clear it.
- **One mode at a time:** A service holds each file in one mode. Opening a file read-only while it is open for editing (or the reverse), or switching repair mode while other handles are open, fails with `OPEN_MODE_CONFLICT`.
- **Several services or processes:** DataHorizon does not lock the file exclusively, so two services, or a service and an external SQLite tool, can open the same file. SQLite lets only one of them write at a time, and DataHorizon waits up to 1 second for the write lock. When another process changes the file, DataHorizon notices on its next refresh, reloads the stored data, and clears its Undo history; the desktop app shows `Independent changes detected in SQLite. Stored inputs refreshed; prior Undo history is unavailable.`
- **Stale writes are rejected:** Each write carries the workbook state it was based on. If the workbook changed in the meantime, the write is rejected with `STALE_STATE` and nothing changes; refresh and submit it again.
- **Service limits:** One service keeps at most 8 workbooks and 128 handles open. Beyond that, opening fails with `WORKBOOK_LIMIT` or `HANDLE_LIMIT`; close workbooks or handles you no longer need.
