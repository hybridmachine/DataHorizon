DataHorizon stores every accepted edit in the workbook file as soon as it commits, records the result of each write, and gives you tools to check a file or an interrupted write without changing anything. This page covers what to do when something goes wrong. For everyday opening, saving, and sharing, see [Opening, Saving & Sharing Workbooks](files-saving-and-sharing.html).

## Untitled Workbooks and Recovery Files

- **New workbooks are stored immediately.** **File → New workbook** creates an untitled `.dhwb` file in your recovery folder (see [Troubleshooting](troubleshooting.html#where-datahorizon-keeps-files) for the location on each operating system). The storage badge shows **SQLite · Draft**. Every edit you submit commits to that file.
- **Giving an untitled workbook a name:** **File → Save** on an untitled workbook asks for a new file name, writes a validated copy there, and switches the window to the new file. The untitled file stays in the recovery folder.
- **Finding recovery files:** **File → Recovery workbooks…** opens the recovery folder so you can reopen an untitled workbook from an earlier session.

## Save a Copy: Time and Size Limits

**File → Save a copy…** writes a consistent copy of the open workbook to a new path, checks the copy's structure and integrity, and keeps the window on the original workbook.

- Choose a new path. A file or symbolic link already at that path prevents saving.
- If you see `SQLITE_FILE_CONFLICT`, keep the files together and choose another name. For example, `report.dhwb-wal` may hold changes to `report.dhwb` even when the main file is missing. New workbooks and native copies also protect files ending in `-journal` and `-shm`.
- The copy and its checks may take **10 seconds, and one more for each 10 MB** of the workbook, but at most 15 minutes. On `TIMEOUT`, DataHorizon preserves the original workbook and any file created at the destination.
- Other programs that use the same service can go on editing. The copy holds one complete state of the workbook. When somebody edits it meanwhile, the copy starts again. After three such starts DataHorizon holds the workbook for up to 5 seconds and copies it then.
- When the copy takes longer than a second, **Cancel copy** appears in the status bar. It stops the copy and removes the unfinished file. The workbook is not changed, and you can use the same name again.
- If you close the workbook during the copy, the copy ends. The file at the new path is then not a usable workbook.
- If the status says **Native copy unconfirmed**, the original workbook remains open. Even a complete copy can lose its confirmation. Use the path in the Issues dock to inspect the file and verify the expected data. Choose a new path for another attempt.
- Before you copy a workbook in the file manager instead, close all applications and services using it. If a journal, WAL or shared-memory file remains alongside it, preserve the full set and use a SQLite backup tool. Copying only the `.dhwb` file can omit changes.

Scripts can use the [CLI](cli-guide.html) command `snapshot backup.dhwb`
or the [Python SDK](../python/python-sdk.html) method `book.snapshot("backup.dhwb")`.
Both use the same native copy operation as the desktop. Whole-workbook XLSX
and ODS export reads native files up to 2 GiB (2,048 MiB). A larger file fails with `LIMIT`.

## Checking a File Without Changing It (`inspect`)

To check a `.dhwb` file's format version, structure, tables, Python code, and operation receipts without modifying it or running any Python code:

- **Desktop:** Choose **File → Inspect native/recovery file…**
- **CLI:**

<!-- doc-test: group=recovery-inspect -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli book.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli book.dhwb inspect
```

`inspect` is read-only: it never upgrades the format version, never repairs records, and never loads workbook Python code. It checks up to 10,000 stored cells (8 MiB) and reports whether the check was complete.

## Opening a Workbook Read-Only or for Repair

- **File → Open read-only…** opens a workbook without allowing edits. The badge shows **SQLite · Read-only**. Use it to look at a file you do not want to change, for example one written by a newer build or one another person is editing.
- **File → Open for relationship repair…** opens a workbook whose structured tables have orphan records (for example after an external SQLite edit). Ordinary opens of such a file reject edits with `DATA_REPAIR_REQUIRED`; the repair mode only allows the reviewed orphan repairs described in [Relationships & Orphan Repair](../relational/relationships-and-integrity.html). The badge shows **SQLite · Repair**.

A service holds each workbook in one mode at a time. Opening the same file read-only while it is open for editing (or the reverse) fails with `OPEN_MODE_CONFLICT`; close the other window or handle first.

## Restarting the Local Service

If the desktop app's local service stops unexpectedly, the status bar reads `Service stopped • Restart local service or close the window`. Then:

1. Choose **File → Restart local service**.
2. DataHorizon reopens your workbook from its stored data. If a write was waiting for a reply, it looks up that write's receipt without running Python rules again or repeating the write.
3. An unsubmitted edit in a cell or the formula bar is kept at its original sheet and cell, so you can compare it with the reopened workbook before you submit or discard it.

## Durable Operation Receipts & Unknown Outcomes

Every managed write has an `operation_id`. Its result (`committed`, `rejected`, or `rolled_back`) is stored in the `.dhwb` file, so you can look it up later from any client.

If a connection drops or a process exits after a write was sent but before the reply arrived, the outcome is **unknown**:

1. **Writes pause.** The desktop app and SDK refuse new writes on that workbook until the pending `operation_id` is resolved, so the same write is not sent twice.
2. **Look up the receipt:**
   - **Desktop:** Choose **Edit → Reconcile unknown operation**. If the service stops or you close the window first, DataHorizon writes a private `operation-*.json` record (workbook path and `operation_id`) to the recovery folder and shows its path, so you can look the ID up after reopening.
   - **CLI:** `outcome <operation-id>` reads the stored receipt. `operation-status <operation-id>` also reports the progress of a large background structural edit.
   - **SDK:** `book.outcome(operation_id)` or `book.operation_status(operation_id)`.
3. **Act on the result:**
   - **`committed`:** The write succeeded. Do not repeat it.
   - **`rejected` or `rolled_back`:** Nothing was changed. Fix the cause and retry with a new `operation_id`.
   - **No receipt (`OUTCOME_UNKNOWN`):** DataHorizon cannot tell whether the write happened. Check the data before deciding whether to retry; DataHorizon does not assume a rollback.

The CLI example below writes a cell, then reads that write's receipt with both commands:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=recovery-receipts -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli book.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli book.dhwb set A1 "Checked" > receipt.json
OPERATION_ID=$(python3 -c "import json; print(json.load(open('receipt.json'))['operation_id'])")
PYTHONPATH=service python3 -m datahorizon.cli book.dhwb outcome "$OPERATION_ID"
PYTHONPATH=service python3 -m datahorizon.cli book.dhwb operation-status "$OPERATION_ID"
```
=== Windows (PowerShell)
<!-- doc-test: group=recovery-receipts -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli book.dhwb create
$receipt = python -m datahorizon.cli book.dhwb set A1 "Checked" | ConvertFrom-Json
python -m datahorizon.cli book.dhwb outcome $receipt.operation_id
python -m datahorizon.cli book.dhwb operation-status $receipt.operation_id
```
:::

### Cancelling a running operation or job

- `cancel-operation <operation-id> --url <service-url> --handle <handle-id>` asks a running service to cancel a large background structural edit. It needs the service URL and the handle that started the edit, because it must not open the workbook again. Cancellation is cooperative: afterwards, check `outcome` to see whether the edit committed.
- `job` manages durable reviewed operation jobs (`create`, `append`, `seal`, `status`, `start`, `resume`, `cancel`, `release`). Batches that already committed stay committed when a job is cancelled. See the [CLI Reference](../../reference/cli-reference.html) for the arguments.

## Closing a Window While a Job Is Running

If you close the desktop window while a calculation, import, export, or operation job is running, DataHorizon asks the job to cancel, waits for it to confirm, and then releases the workbook and stops its own service. Batches that already committed stay committed. If cancellation or release cannot be confirmed, DataHorizon writes a private `job-*.json` record to the recovery folder with the workbook path, job ID, and last known status, and asks before closing. Inspect the job after reopening.
