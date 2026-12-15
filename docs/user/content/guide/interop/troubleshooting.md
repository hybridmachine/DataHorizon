This page lists common problems, the message or error code you see, and how to fix each one. Error codes are explained in the [Error Codes](@root/reference/error-codes.html) reference.

## Where DataHorizon Keeps Files

The desktop app stores its own files in standard per-user folders. `DataHorizon/DataHorizon` is the organization and application name.

| What | macOS | Windows | Linux |
| --- | --- | --- | --- |
| **Recovery folder:** untitled workbooks (`untitled-*.dhwb`) and recovery records for unknown operations (`operation-*.json`) and unresolved jobs (`job-*.json`) | `~/Library/Application Support/DataHorizon/DataHorizon/recovery` | `%APPDATA%\DataHorizon\DataHorizon\recovery` | `~/.local/share/DataHorizon/DataHorizon/recovery` |
| **Desktop preferences:** window and view state (`views.ini`) and **DataHorizon Settings** (`views.ini.ui.ini`) | `~/Library/Preferences/DataHorizon/DataHorizon` | `%LOCALAPPDATA%\DataHorizon\DataHorizon` | `~/.config/DataHorizon/DataHorizon` |
| **Operation job journals** for large staged edits | A hidden `.<workbook name>.dhjobs` folder next to the workbook | Same | Same |

On Linux, `XDG_DATA_HOME` and `XDG_CONFIG_HOME` change the base folders. The `DATAHORIZON_VIEW_STATE` environment variable moves `views.ini` (and `views.ini.ui.ini` beside it) to another path. **File → Recovery workbooks…** opens the recovery folder directly.

**Logs:** DataHorizon does not write log files. The desktop app shows service errors and diagnostics in the **Issues** dock. A standalone service and the CLI write diagnostics to `stderr`; capture them with `2> service-errors.txt` if you need a file. Text that a Python macro prints appears in the macro's result in the Python Workspace.

### Resetting DataHorizon Settings

Quit DataHorizon, then delete or rename `views.ini` and `views.ini.ui.ini` in the desktop preferences folder above. The next start uses default settings and window layout. Workbooks and recovery files are not affected.

## The Desktop App Cannot Start Its Service

The desktop app starts a Python service when it opens. If that fails, the **Issues** dock shows one of these messages:

- `Python 3.11+ with SQLite is required. Install it or set DATAHORIZON_PYTHON to a trusted interpreter.`
- `Service startup failed: …`
- `Service installation is incomplete: datahorizon/launch.py is missing. Reinstall the application.`
- `The installed Python runtime is incomplete. Reinstall it or set DATAHORIZON_PYTHON to a trusted Python 3.11+ interpreter.`

The app chooses its Python interpreter in this order:

1. The `DATAHORIZON_PYTHON` environment variable, if set.
2. A bundled `runtime` folder installed next to the service, if present.
3. For a development build run from its build folder, the Python that CMake found when you configured the build.
4. Otherwise `python3` on your `PATH`, and on Windows then `python`.

To use a specific interpreter, set `DATAHORIZON_PYTHON` to its full path and start the app from the same terminal:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="launches the desktop app" -->
```sh
# macOS (open does not pass environment variables, so run the binary directly)
DATAHORIZON_PYTHON=/opt/homebrew/bin/python3 ./build/DataHorizon.app/Contents/MacOS/DataHorizon
# Linux
DATAHORIZON_PYTHON=/usr/bin/python3 ./build/DataHorizon
```
=== Windows (PowerShell)
<!-- doc-test: skip reason="launches the desktop app" -->
```powershell
py -3 -c "import sys; print(sys.executable)"
$env:DATAHORIZON_PYTHON = "C:\Users\you\AppData\Local\Programs\Python\Python313\python.exe"
.\build\Release\DataHorizon.exe
```
:::

> [!WARNING]
> **Windows: the Microsoft Store `python3` alias.** On many Windows installations `python3` is an alias that opens the Microsoft Store instead of running Python. Because the desktop app looks for `python3` before `python`, it can pick up that alias. Set `DATAHORIZON_PYTHON` to the full path of your `python.exe` (the `py -3` command above prints it), or turn off the `python3.exe` alias under "App execution aliases" in Windows Settings. On the command line, run `python` or `py -3` instead of `python3`.

## The CLI Reports `Local service failed to start`

The CLI starts a private service for each command and waits up to 10 seconds for it. `{"code": "CLIENT_ERROR", "message": "Local service failed to start; inspect its diagnostics and configured Python interpreter", …}` means it did not start in time. Check that:

- you run Python 3.11 or newer (`python3 --version`, or `python --version` on Windows);
- `PYTHONPATH` points to the repository's `service` folder (`PYTHONPATH=service` in bash, `$env:PYTHONPATH = "service"` in PowerShell) and you run the command from the repository root;
- the computer is not so busy that startup takes longer than 10 seconds. Retry the command if it is.

## `--url` Fails with `'DATAHORIZON_TOKEN'`

With `--url`, the CLI reads the service token from the `DATAHORIZON_TOKEN` environment variable. If the variable is not set, the CLI currently reports only `{"code": "CLIENT_ERROR", "message": "'DATAHORIZON_TOKEN'", …}`. Set it (`export DATAHORIZON_TOKEN=…` in bash, `$env:DATAHORIZON_TOKEN = "…"` in PowerShell) to the token from the service's startup line. A wrong token gives `UNAUTHORIZED` (HTTP `401`).

## "Workbook file does not exist" (`NOT_FOUND`)

- **The file has not been created yet.** Run `create` first (CLI), pass `create=True` (SDK), or send `"create": true` (REST). Commands such as `import-spreadsheet` do not create the workbook.
- **The path is relative to a different folder.** The CLI and SDK resolve relative paths against your current directory. A REST request is resolved against the **service's** working directory.
- **Git Bash and `/tmp`.** In Git Bash on Windows, a `/tmp/book.dhwb` command-line argument is rewritten to your `%TEMP%` folder, but the same text inside JSON or Python code means `C:\tmp\book.dhwb`. A file created by one example is then not found by the next, or creation fails with `STORAGE_ERROR` if `C:\tmp` does not exist. Use relative paths such as `book.dhwb`.

## Writes Are Rejected with `STALE_STATE`

Another client changed the workbook after the state your request was based on, for example the desktop app and a script writing at the same time. Nothing was changed. Read the workbook again (the desktop app refreshes automatically) and resubmit. In scripts, take `expected_state` from the most recent read or receipt.

## Edits Are Blocked with `DATA_REPAIR_REQUIRED`

Stored structured-table records break a relationship or table rule, usually because an external SQLite tool changed them. Ordinary edits stay blocked until the records are repaired. Open the workbook with **File → Open for relationship repair…** (CLI `--repair`), review the orphan records, and apply a repair. See [Relationships & Orphan Repair](@root/guide/relational/relationships-and-integrity.html).

## A Workbook Will Not Open: `FORMAT_VERSION`

The file uses a native format version this build does not support, usually because a newer build saved it. Open it with that newer build. Before sharing files between people who use different builds, check which format versions each build supports. See [Opening, Saving & Sharing Workbooks](files-saving-and-sharing.html#file-format-versions).

`SCHEMA_CHANGED` means DataHorizon's internal tables were changed outside DataHorizon. Restore a backup copy of the file.

## Macros Time Out

A macro has 2 seconds to run. All Python rule calls in one round share one worker and 2 seconds. Longer runs fail with `MACRO_TIMEOUT` or `BINDING_TIMEOUT`, and their changes are undone. Make the code do less work per run, for example by reading a range once with `ctx.values()` instead of cell by cell.

> [!WARNING]
> **Known issue on Windows:** Macros run through the owner-channel approval path (`LocalService(owner_channel=True)` followed by `approve()` in the SDK) currently fail with `MACRO_TIMEOUT` on Windows, even when the macro itself is fast. The desktop app's **Review & Approve** uses the same owner channel and may be affected. Workaround: start the service with the exact activation key instead, using the CLI's `--approve-code` or `LocalService(approved_code=[…])` in the SDK. See [Python Client SDK](@root/guide/python/python-sdk.html).

## Save a Copy Fails with `TIMEOUT` or `SNAPSHOT_FAILED`

- **`TIMEOUT` during Save a copy** means the service exceeded its 5-second budget. Preserve the destination for [inspection](recovery-and-reliability.html). To copy a large file manually, close the workbook in every application, stop any service using it and copy the `.dhwb` file to a new location.
- `SNAPSHOT_FAILED`: The copy could not be written, most often because the destination file already exists. Choose a new file name.

## Opening Fails with `OPEN_MODE_CONFLICT`

The service already has the file open in another mode, for example editable in one window and read-only in another, or in repair mode. Close the other window or handle (CLI scripts close theirs when each command ends) and open the file again.
