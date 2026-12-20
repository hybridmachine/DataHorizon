# macOS filesystem and process failure qualification

## Native v17 recovery, issue #204

On December 19, 2026, all ten tests passed on Apple Silicon macOS 26.6.2
with both the installed preview built from `1acee24` (bundled Python 3.13.18,
SQLite 3.53.1, 65.994 s) and the working tree (Homebrew Python 3.14.10,
SQLite 3.54.1, 10.632 s). Earlier attempts during concurrent builds hit the
two-second hook deadline during fixture setup. The final runs used the same
deadline. Startup latency under load remains unqualified.

Run the [client tests](../../tests/test_failure_recovery_clients.py) with the
installed Python and service. The fault-injection child imports that same
service and controls cache spill, backup page size and exit timing. The remaining
managed sessions use the ordinary `LocalService` launcher. Use an unprivileged
account so that permission denials take effect.

```sh
resources="$PWD/build/p1/package/DataHorizon.app/Contents/Resources"
mkdir -p build/p1-recovery
PYTHONPATH=service:tests /opt/homebrew/bin/python3.14 -B -s -P \
  -m unittest -v test_failure_recovery_clients
PYTHONPATH="$resources/service:$PWD/tests" "$resources/runtime/bin/python3" \
  -B -s -P -m unittest -v test_failure_recovery_clients
cmake --build build/p1/cmake --target export_failure_probe --parallel 1
"$resources/runtime/bin/python3" -I -B tests/macos_filesystem_failures.py \
  --service "$resources/service" --probe build/p1/cmake/export_failure_probe \
  --output build/p1-recovery/enospc.json
```

The fixture starts with A1 = 7. A transactional change handler increments B1
to 1, C1 calculates twice A1, and D1:D2 contains the fixed array
`=SEQUENCE(2)` that upgrades the workbook from v9 to v17. Recovery checks
include the array bounds, cached values and complete operation receipts.

| Failure | Required evidence |
| --- | --- |
| Independent SQLite writer holds `BEGIN IMMEDIATE` or the directory cannot create a journal | The SDK retains the unresolved ID and blocks new writes even after the lock or denial ends. |
| Hook process exits during the first array edit or after incrementing B1 | The failed migration leaves v9 intact. On v17, the parent edit and counter roll back together. Replaying the failed request after restart returns the same `HOOK_FAILED` receipt. |
| Service exits after a write spills into a rollback journal | Reopening restores A1 = 7 and B1 = 1. A missing receipt stays unknown. |
| Service exits after commit and before replying | Pending calculation roots are on disk before reopen. The recovered service returns the exact receipt, recalculates C1 to 18 and leaves B1 = 2 after an identical retry. |
| A changed request reuses the committed ID | The service reports `OPERATION_ID_REUSED`. Looking up the original receipt clears the pending ID without rerunning the hook. |
| Independent edits while open and while closed | A conflicting managed edit records `STALE_STATE`. Refresh and reopen recalculate C1 without changing B1. The next managed edit increments it once. |
| Service exits between SQLite backup pages | The source bytes survive. The SDK identifies the unacknowledged destination, and read-only inspection rejects the incomplete file. A new backup restores the earlier data and receipts to a separate path after the source changes. |
| Truncated export and short upload | Closing the SDK response after 16 bytes preserves the previous export. A short HTTP PUT returns `INVALID_UPLOAD`. A complete retry uses the same upload ID and matches the export digest. |

## Original failure fixtures

Task 5 extends failure evidence through the SDK/REST service and the GUI's shared
export writer. It retains unknown outcomes when a native receipt cannot be made
durable, instead of inferring rollback from a lost reply or missing receipt.

The new managed-client checks use actual unprivileged directory permission
denials for native journaling and operation-job sidecars. Native inputs and
transactional handler-generated counters remain unchanged after failed writes;
the SDK retains its pending ID and blocks unreviewed mutations. Failed staging
retains an empty valid journal and allows a subsequent explicit reviewed run.
The Qt check exercises a real denied export directory while a real managed GUI
workbook and its handler effects remain unchanged.

A separate child HTTP service deliberately exits while a transaction has spilled
to a hot SQLite journal, or immediately after data/hook changes and their receipt
commit but before the response. Reopen recovers the former without historical
handler replay and reports its missing receipt as unknown. The latter exposes its
committed receipt and exactly one transactional counter increment. Neither SDK
silently resubmits the lost operation.

Cancellation now propagates into read-only worker opening, native validation,
integrity and read scans, and snapshot post-copy validation. Read-job cancellation
has its own lifetime token rather than retaining a completed write operation's
cancelled event. SQL-guard cleanup also preserves the original failure if the
connection owner has already closed/replaced a rejected file. Existing nested
guard/rollback/connection-reuse contracts remain in force. A cancelled snapshot
can leave a valid or incomplete destination for inspection; it never reports
successful publication solely because the backup phase finished.

## Real disk exhaustion

```sh
cmake --build build --parallel 2
python3 tests/macos_filesystem_failures.py --probe build/export_failure_probe --output build/filesystem-failures.json
```

The opt-in driver creates and mounts its own 64-MiB HFS+ image. Before writing
filler it checks the mount belongs to that image, has a different device from the
host directory and remains bounded in size. It never fills the host filesystem.
The shared protected Qt writer attempts a bounded opaque payload, while REST/SDK
attempt a supported large cell edit with an activated transactional counter.
After freeing filler, the driver checks original native bytes/inputs and pending
receipt semantics, closes its service and detaches the owned image. Failed
cleanup preserves the private work directory and fails qualification.

In the [v17 ENOSPC run](evidence/macos-v17-enospc.json), the 67,067,904-byte
image had 12,288 bytes free after filling. Qt reported `No space left on device`
and published no export. The source bytes stayed identical. The installed
service reopened the workbook with the original receipts, inputs, counter,
calculated value and fixed array. The missing `full-volume-edit` receipt
remained unknown. The image detached cleanly. Physical power loss and
APFS or SSD durability remain untested.
