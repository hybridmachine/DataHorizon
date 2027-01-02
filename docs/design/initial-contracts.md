# Initial implementation contracts

Accepted for the local development preview on October 31, 2026 in response to
the instruction to execute the implementation plan. These contracts take
precedence over earlier proposals. They do not certify a production release.

## Persistence and outcomes

Submitted operations store automatically in one SQLite transaction, including
transactional Python edits, history, and the operation receipt. Escape cancels
an editor draft. Committed work is reversed with Undo. Save submits a draft and
waits for acknowledgement; Save a copy uses SQLite backup, never a live-file
copy. Untitled workbooks live in the user's application-data recovery directory
until explicitly removed. First Save creates a permanent snapshot and continues
there; the recovery source remains available. Closing waits for pending writes.
An unknown outcome permits a warned exit only after preserving the workbook
path and operation ID in a client recovery record. Restart/reopen reconciles
receipts before any retry; a missing receipt remains unknown.
An unsubmitted formula-bar draft survives an owned-service restart at its original
sheet and coordinates. Reopening requires review against the current stored
input before applying it. A rejected draft remains available for correction.
This includes in-cell edits: rejection restores them in the formula bar, and
service interruption captures an active editor before reopening resets the grid.
An unresolved formula-bar draft prevents opening a second in-cell editor.
Managed GUI mutations capture and resolve an active in-cell draft before
transmission. Cancel preserves the draft and submits no range action.
Open and Close capture an active in-cell draft before deciding whether to
discard it. Declining discard keeps the input visible in the formula bar and
leaves the current workbook open.
An attached-service window locks editing and new workbook/sheet commands while its
handle is being released. Late read completions cannot unlock it, and a release
callback cannot close a different, newly opened handle. Cleanup failure still
permits the requested exit without treating stored work as rejected.
If the transport session changes while Open, a mode change or final
release is pending, the desktop stops waiting, reports the interruption
and leaves the window open. It only sends automatic handle releases on
the session that opened that handle. A repeated Close in a replacement
session can exit without sending the original handle there.
If the original sheet is unavailable, retain the input visibly as a draft and
reject applying it to another sheet. New edits require explicitly discarding the
unavailable-target draft first; Cancel retains it for copying.

Open publishes a handle after metadata loading succeeds. Failed opens close an
unreturned engine and consume no new handle. A native file whose creation has
already committed remains available for reopening after a metadata-load failure.
Failed creation also preserves its destination for inspection, even if it may be
incomplete. Automatic pathname deletion could remove another process's replacement.
Snapshots likewise preserve failed destinations. Creation and copy reserve a new
file exclusively and require a usable filesystem identity; copy verifies it
before and after SQLite backup and rejects detected replacement. A filesystem
that cannot identify the reserved file returns `FILE_IDENTITY_UNAVAILABLE`.

An admitted open reserves a handle while it constructs the workbook,
reads metadata and starts the calculation worker. Orderly service
shutdown rejects further publication with `SERVICE_STOPPING`. If
shutdown has begun by the end of metadata loading, the service skips
worker startup. If it begins during startup, the open closes the
unpublished engine and its private calculation store before releasing
the reservation. Shutdown waits for these reservations, releasing the
registry lock while waiting. A slow filesystem can still delay shutdown.
The wait covers resource cleanup and cannot guarantee delivery of the
final HTTP response to a disconnected client.

Recovery inspection uses a private read-only connection without a
registered workbook handle. Shutdown stops accepting inspections and
waits for admitted readers, including requests queued on a workbook
path. A queued inspection cannot open the file once shutdown starts.
An interrupted scan returns HTTP 503 `SERVICE_STOPPING` after releasing
the connection. Native copies also check for shutdown before reserving
a destination, during backup and through validation. An interrupted
copy may have a complete SQLite image, but the client must inspect it
before use. The service leaves the destination in place.

The managed CLI command `snapshot DESTINATION` and SDK method
`WorkbookClient.snapshot(destination)` use the desktop's
`POST /v1/workbooks/{workbook}/snapshot` route. In file mode the CLI
opens read-only. In attached mode the source open mode must match
the existing service handle. The destination is on the service host.
Exclusive creation rejects a dangling link as well as an existing file.

Managed creation and snapshots reserve only the final directory entry.
They resolve its parent and preserve the last component, including a
dangling link. Existing opens still follow links. Before and immediately
after exclusive creation, the engine checks for entries with the SQLite
suffixes `-journal`, `-wal` and `-shm`. It also checks for the corresponding
base file when a proposed name ends in one of these suffixes. Conflicts
return HTTP 409 `SQLITE_FILE_CONFLICT`. Keep the files together for
recovery. A late conflict can leave an empty reserved destination.
These checks cannot lock out an external process changing directory
entries after the check. Existing SQLite opens keep normal journal
handling. Explicit direct database access is unchanged.

The snapshot covers stored data, including workbook identity, native
metadata and durable operation receipts. A successful response names
the destination and reports `outcome=committed`. The service copies
the current SQLite state, which may include changes since the client's
last read. A snapshot does not allocate a new mutation ID. A client can
send its own `operation_id`, so that
`POST /v1/workbooks/{workbook}/operations/{operation}/cancel` can stop
the copy. Nothing is recorded under this ID. The error is then
`CANCELLED`, and `destination_requires_inspection` is false when the
unfinished file was removed. This is the only case in which the service
removes it, and only while it is still the file that it created. At most
two copies are in progress at once in one service, because each one holds
a request slot until it is complete. Another one gets HTTP 409
`COPY_BUSY` before a destination is reserved. The SDK
requires any unresolved write on its handle to be reconciled first.
If it loses the response or cannot match it to the destination, the
SDK raises `SnapshotOutcomeUnknown`. The CLI reports
`SNAPSHOT_OUTCOME_UNKNOWN` with the destination. Neither retries.
The desktop keeps the original workbook open when it lacks a valid
acknowledgement. First Save and Save a copy require a handle opened
in the current service session. A session change while choosing the
destination cancels the request before submission. After submission
the copy may already exist. The desktop identifies the destination
for inspection and never retries automatically. A session change also
ends a read-only inspection or dismisses its report, keeping the
editor draft. A successful inspection alone cannot prove the file
contains the particular version the caller intended.

When the HTTP writer reports failure sending a successful `POST /v1/open`
response, the service releases just the new handle through its normal
close path. An earlier handle on the same workbook remains valid. A
committed new file remains on disk. A local write that succeeds before
a later network loss cannot establish whether the caller received the
handle. There is no automatic expiry for that case. A failed mutation
response keeps its existing handle and durable operation receipt.

Each mutation requires a client-generated operation ID (UUID recommended,
1–100 characters of valid Unicode text) and an expected state token. The SDK
rejects invalid IDs before transmission or pending-write tracking.
Receipts deduplicate the entire committed operation. Reusing an ID for different
content is rejected. Receipt lookup is repeated under the SQLite writer lock
before validating a new operation, so concurrent retries preserve the recorded
outcome. Rejected and rolled-back responses are explicit. A lost
reply is outcome unknown: look up the ID before submitting any new write. A
missing receipt is not proof that an in-flight operation failed. Calculation is
evaluated against the current read transaction; no persisted cached result is
trusted on reopen. Follow-up side effects are unavailable in the initial tier.
Confirmed transaction failures roll back operation changes to a savepoint and
retain the writer lock until their failure receipt commits. This includes
invalid inputs and unexpected internal exceptions after admission; internal
details remain in service diagnostics. Receipt-storage or
unconfirmed-rollback failures return an unknown outcome requiring reconciliation.
Missing receipts and failed receipt lookups preserve the unknown outcome and
operation ID.
For transmitted mutations, only a terminal response with the matching operation
ID can clear a client's pending write. Generic request rejections and errors
before writer-lock admission leave the operation unknown: another request with
that ID may still commit. Admission failures retain the ID and release any
acquired transaction. A reused ID with different content requires receipt
lookup for the original operation. Local read-only and size checks reject before
transmission without creating a pending write.
Replacing a GUI transport session invalidates its earlier replies;
pending mutations are reconciled against the reopened service. Reviewed bulk
operations retain their original state and sheet preconditions through dialogs.
Workbook, sheet and state are captured before a confirmation or input dialog,
and checked again after any editor-draft resolution. A background refresh cannot
retarget a confirmed deletion, sheet change, fill, format or export. Changed
inputs require a new review rather than silently using the newly selected sheet.
CSV import captures its workbook, sheet, state and destination cell before
resolving an editor draft or opening the file picker. Those preconditions remain
explicit through preview, confirmation and submission; a changed target cancels.
An active in-cell draft must be resolved before import starts.
Reconnecting while choosing the encoding or delimiter for CSV, TSV
or TXT closes the options dialog. The desktop discards the selected
bytes before starting a preview on the replacement service.

## Values and references

JSON boolean request fields require `true` or `false`; strings, numbers and
null are rejected without coercion. Open validates its create/read-only flags
before creating a file or allocating a handle. Invalid cell clear/style flags
roll back their entire managed operation.

Addresses are one-based A1, at most 1,048,576 rows and 16,384 columns. Sparse
storage does not promise that every dense workbook within that address space is
practical. Raw input, typed value, formula, format, and display are distinct.
Auto entry recognizes finite decimal numbers and TRUE/FALSE; ISO dates remain
text. Text entry preserves 00123. Explicit empty text and NULL differ from an
absent cell. Numbers use finite IEEE-754 binary64 for calculation. Plain integer
spellings, including a zero decimal suffix or zero exponent, must fit the exact
JSON interoperability range. Other decimal/scientific inputs use binary64
rounding; identifiers requiring exact digits must use Text. Explicit Number
input uses the same invariant decimal grammar as auto entry, without spaces or
digit separators. Decimal/currency
accounting and Excel date serials are not supported. Entry uses an invariant
decimal point; CSV defaults to text and requires a deliberate typing choice.
GUI edits preserve explicitly typed Text, including leading-zero and
formula-looking inputs. Recovered formula-bar drafts retain their original Text
intent. Cells stored with automatic typing continue to infer types on entry.

The first formula tier is +, -, *, /, ^, unary signs, parentheses, comparisons,
cell and rectangular range references, quoted/unquoted cross-sheet references,
SUM and lazy IF. Absolute components survive copy/fill; relative components move.
SUM ignores text and blank cells and rejects non-finite intermediate totals;
scalar arithmetic accepts numbers, booleans
and blanks, and rejects text. Errors retain source. Cycles are errors. Evaluation
is bounded by cell, depth, range, and time budgets. Unsupported functions return
#NAME?; external links, names, arrays, volatile and Python functions are deferred.
An evaluated non-finite numeric literal is #NUM! before comparison, branching
or arithmetic can consume it; an unselected IF branch remains unevaluated.

Sheet rename, duplication and deletion use the bounded parsed reference
transformations in [the editing contract](editing-csv-next-five.md). Rename
retargets qualified names, copies retarget explicit self name/UUID references,
and deletion replaces surviving targets with permanent #REF! expressions and
reports affected formula locations. Unsupported syntax and required handlers
without structural opt-in reject atomically; successful structure changes clear
Undo/Redo history. Opted-in handlers follow the transactional before/after
[structure event contract](m3-m5-next-ten.md).

Defined expressions share the grid's sheet span resolution. Both
sheet names and exact IDs locate the endpoints in display order. A
row or column edit on one sheet of a 3D span can make the original
rectangle impossible to maintain. A grid cell can be marked
`unmaintained`. A defined expression or table column has no such
stored state, so the service rejects the edit with
`REFERENCE_TRANSFORM_UNAVAILABLE` and identifies the affected name
or table. Cut follows the same rule. A span disjoint from the edit
stays unchanged. Deleting a whole inner sheet removes it from the
sum, while deleting an endpoint breaks the span and reports it.

If a surviving name's expression cannot be scanned, refuse any
operation that needs to transform it. For example, an opaque
qualified formula can block a sheet rename. An unqualified
expression on another sheet cannot point directly to the edited
sheet, so it does not block the edit. A name local to a deleted
sheet disappears with the sheet. These checks apply to both
ordinary and confirmed large edits inside the parent transaction.

Same-sheet Cut follows the [bounded move/reference contract](editing-lists-next-ten.md#formula-aware-cut).
Whole-row/column insertion and deletion use the bounded reference transformer
described below. Sorting freeform cells with formulas is initially restricted;
record identity and reference-safe sorting require M5 evidence. Filtered paste
is disabled until stable-target semantics are implemented. These restrictions
are visible capability limits, not placeholder successful operations.
Exclamation marks inside formula string literals do not constitute sheet
references. Embedded NUL characters inside literals cannot hide a later
cross-sheet separator from structural guards. Quoted sheet names still retain
their following reference separator; incomplete quoted formulas are handled
conservatively.

Whole-row/column operations accept a 1-based `start` and positive `count`
(default 1). Insertion occurs before `start`; deletion removes that inclusive
span. Sheet UUIDs stay fixed; full stored cell inputs, kinds and styles move to
their new coordinates. This does not introduce persistent record identities.
References in all sheets follow the original target coordinates, including
references to absent cells. Both absolute and relative components adjust;
absolute markers only suppress copy/fill offsets. Insertion at a range's first
endpoint moves it, insertion inside a range expands it, and deletion contracts
the range around surviving members. Reversed endpoint order is preserved.
Deleted scalar targets, wholly deleted ranges and references shifted beyond
the grid become `#REF!`. String literals and typed formula-looking Text do not
change. Parentheses around either range endpoint preserve range membership and
sheet inheritance. Transformations use parsed ranges and retain source spelling
outside changed references; wholly broken ranges become one `#REF!` expression.
Ranges whose parsed endpoints are not cell references reject atomically.
Qualified ranges inherit their first endpoint's sheet. Sheet names use
SQLite's ASCII-only NOCASE matching, including quoted apostrophe escapes. Exact
quoted sheet UUIDs also follow the calculator's existing identity resolution.

Activated required handlers must explicitly implement the transactional structure
event contract; these operations never bypass an active handler. They clear Undo/Redo on
commit, and the desktop confirms that consequence before submission. A rejected
operation preserves the original cells, formulas and history. They reject
unsupported formula syntax instead of guessing at hidden references, and never
discard stored cells at the grid edge. The ordinary tier permits at most 10,000
affected coordinates, scans at most 10,000 workbook formulas, and bounds staged
source/style payloads to 8 MiB (moved formulas count in both scans). The existing
5-second operation and 8-MiB before/after budgets also apply. These are atomic
operations, with no chunked commits. Their receipts report newly broken
reference-expression counts and the first 100 affected formula locations after
the move. Projected list operations remain disabled; clear the list first.

## Undo, lists and code

Undo covers bounded cell/range inputs and formats, including generated edits.
Undo/Redo uses the sheet IDs recorded in history, independently of the request's
default sheet name or the current tab.
It is a new managed operation, runs applicable rules, and may be rejected
atomically. History is session-scoped, capped at 100 operations and 16 MiB of
serialized labels and cell changes across Undo and Redo; this is a payload
budget, not a bound on Python object overhead or process RSS. External edits or
unsupported structure changes invalidate it. Nonstructural operations clear Redo
only when stored cells actually change. No-op commits preserve Redo while still
receiving durable receipts and a new state.
External effects are never represented as undoable. Structure history, external
change gaps, and persistent history UI are deferred.

List operations require an explicit rectangular scope and explicit header flag;
they never guess a record boundary from the viewport. Blank cells are retained.
The first list implementation is a full-scope presentation projection over
source row coordinates. Single-cell edits retain those targets; range operations
require clearing the projection. Persistent record IDs remain M5/M8 work.
Full paste restores stored input kind and presentation independently; applying
a Text number format to a numeric source does not retype its copied value.
An empty projection has no editor target. Display replacement changes only Text,
preserves its typing/escape and skips identical replacements. Changing numeric,
boolean or formula displays requires editing their stored source instead.

Owned desktop/SDK services use an absolute trusted launcher in Python isolated
mode. Only the resolved service installation root joins the interpreter's paths;
ambient working-directory modules and `PYTHONPATH` cannot select service code.
Handler dependencies belong to the selected interpreter environment.
Only a service operator can explicitly activate a trusted Python file. Workbook
metadata and imports cannot activate code. A separate Python worker receives a
transaction-aware broker context; reads and edits join the parent transaction.
Actual changed inputs are processed in deterministic coordinate order, with
generated changes in subsequent rounds. No-op assignments produce no event.
Limits: 16 rounds, 10,000 changed cells, 2 seconds per worker invocation and
5 seconds total operation time. The worker budget starts before process startup;
checks between startup calls and broker messages enforce the remaining budget.
Pipe messages use bounded JSON frames (1 MiB), not worker-supplied pickle.
Pipe reads/writes run off the transaction thread so a stuck peer can still be
terminated at its deadline. Construction/start failure, malformed/oversized
messages, EOF and broker startup failure all fail the required handler. Cleanup
closes both pipes and the reaped Process object. Diagnostic output retains the
last 8,192 characters without concatenating the full write into that tail.
OS process startup/termination and cleanup are not hard real-time guarantees.
Failure to load, exception, timeout or recursion
limit rolls back. This is process containment, not a secure sandbox. Trusted
transactional code must avoid external effects. After-commit work is disabled.

## Jobs, limits and evidence

The localhost development HTTP server admits at most 16 concurrent handlers.
Excess connections receive HTTP 503 `SERVICE_BUSY` with an unknown operation
outcome and no operation ID: no body was parsed, so clients must keep their
pending ID and reconcile it before another write. Accepted operations retain
their existing transaction and durable receipt semantics. Request line/headers
and body share a ten-second total read deadline, including trickled bytes;
aggregate headers are at most 64 KiB (the request line is separately bounded by
the standard parser). Responses have a five-second socket-write timeout.
These bounds do not qualify the development server for production or remote
binding. See [admission evidence](qualification-next-five.md#http-admission).

JSON POST and binary PUT require one decimal `Content-Length` and
no `Transfer-Encoding`. Missing, multiple and nondecimal lengths
return HTTP 411 `LENGTH_REQUIRED`. Zero and oversized lengths return
413 `REQUEST_LIMIT`. The limit is 4 MiB for JSON and 48 MiB for file
uploads. The server checks significant digits before conversion or
a body read. The aggregate header limit still applies. For authenticated
GET, POST and PUT requests to a valid transfer path, using the wrong
method returns 405 `METHOD_NOT_ALLOWED` with the correct method in
`Allow`. Uploads use PUT, downloads use GET and both releases use POST.

Connection teardown half-closes the response, then discards at most 64 KiB of
unread request bytes for at most 100 ms before closing. This bounded grace helps
deliver error responses on Windows without parsing or admitting rejected input.

Ordinary operations are atomic, at most 10,000 target cells, 4 MiB request body,
64 KiB cell source and 5 seconds engine time. Formula preflight queries check
that deadline inside SQLite even when no matching cells are returned, and remove
the interrupt handler before rollback/receipt recording. Managed validation uses
the remaining operation budget. Checks after hooks and immediately before COMMIT
reject operations whose budget is already expired.
Replace All uses that same deadline for SQL and display evaluation; standalone
Find has a two-second search budget. Snapshot backup and validation have 10
seconds, and one more for each 10 MB, at most 900, including busy retries. The
copy does not hold the workbook and starts again after any write. After three
interrupted tries it holds the workbook for at most five seconds. Releasing the
last handle cancels it. A timed-out or cancelled copy preserves its destination
for inspection. These deadlines are cooperative
checks between SQLite instructions/backup steps, not hard cancellation of a
blocked operating-system I/O call. Ordinary operations and atomic jobs have no
chunked commits. Explicit [batched operation jobs](m3-m5-next-ten.md) commit each
batch separately and retain those receipts on cancellation. Before a commit,
confirmed cancellation rolls back that transaction; missing receipts remain
unknown. Native journal identity, reviewed resume and asynchronous close are
described in [the remediation contract](development.md#durable-job-recovery-and-close).
Desktop paste checks raw clipboard
bytes and cell counts before constructing its
matrix, and serialized REST requests over 4 MiB are rejected before transmission.
A viewport is at most 4,096 cells. Range/clipboard reads have a two-second engine
budget, including validation and SQL. Reads, Find and Replace All probe each
source row with indexed row-equality/column-range bounds instead of scanning
unrelated stored columns. All probes share one SQLite transaction and snapshot; results
retain row-major order, with projected source rows sorted and deduplicated.
The GUI retains at most 16 tiles of 32 by 16
cells. Its estimated cache budget is
14 MiB for tiles plus 2 MiB for complete editing inputs. GUI tiles request bounded
128-character source/display previews with explicit omitted-source/value flags.
An omitted input is loaded separately in full and must match the tile's state
before editing is enabled; preview inputs/values cannot be pasted as complete
data. Full reads remain the default for REST/SDK callers. Copy/Cut uses one
consistent clipboard read supporting 10,000 selected cells. Both range and
clipboard response payloads, including their JSON envelope and separators, are
limited to 4 MiB. Sheet deletion rejects more
than 10,000 stored cells before its cascade. Replace All checks each resulting
UTF-8 source size before allocating it, including any retained text-escape
prefix, so replacement expansion cannot bypass the 64-KiB cell limit.
Formula evaluation permits 4,194,304 stored cells read by one formula, no fixed
dependency depth, and 0.25 seconds per read (2 seconds for lists, find, export
and calculation jobs); a chain or range that does not finish in its time shows
`#LIMIT!`. See the [stage 2 result](calculation-stage-2.md).
CSV previews allow at most 10,000 records as well as 10,000 fields; blank records
count toward the record limit. The CSV export limit covers the complete encoded
JSON response, including escaped characters and metadata.

### Whole-workbook import destination

`POST /v1/workbooks/{workbook}/import/target` takes only `expected_state`
and returns `state`, `replace_empty` and `reason`. The reason is empty when
the content check passes. A stale state returns HTTP 409 `STALE_STATE`.
Review reads a snapshot. It neither reserves the workbook nor grants
write access. The desktop also protects local Undo and Redo history.
If a service cannot confirm the result, the desktop keeps Add available
and disables Replace.

Replacement requires one sheet with no stored cells, sheet metadata,
cell attachments or relational catalog entries. Even a tab color, a
saved list or a style at the last grid coordinate counts. The sheet
name alone does not prevent replacement. Both inline and staged Apply
repeat the check inside the write transaction before deleting any sheet.
`DESTINATION_NOT_EMPTY` rolls back the operation. An explicit
`add_sheets` import can keep the destination and append nonconflicting
sheets. Both successful import modes clear history.

### Staged import lifetime

Apply requires a completed XLSX or ODS preparation job and its sealed
stage. Five minutes after preparation the review can expire, including
on an Apply request with no intervening poll. A file left after a failed
cleanup cannot authorize another import. Apply still checks the reviewed
digest, source, target state and applicable hooks in the engine.

One writer reserves the review and file through Apply. Polling remains
available. Expiry and file sweeps skip this reservation. A second Apply
from another workbook, preparation cancellation and preparation release
return HTTP 409 `STAGE_IN_USE`. Cancel an active write through
`POST /v1/workbooks/{workbook}/operations/{operation}/cancel` and check
the operation receipt. A failed write returns the review for another
five minutes. A fresh commit consumes it. A replay returns the matching
durable receipt even when another import owns the reused stage ID.

Shutdown requests operation cancellation and waits for the reservation
before deleting staging. The service holds no job or staging lock during
database changes or hook execution. A service notification or stage
cleanup error is logged separately from the transaction result. A
post-commit calculation failure still requires receipt lookup. Cooperative
cancellation cannot bound delays in the filesystem.

### Active file transfers

The service reserves an upload from file creation through the final
write. A sweep cannot remove a partial upload. The upload ID remains
unavailable to release and preparation while the body arrives.

Only a completed PUT publishes a receipt. The service remembers its
SHA-256 until release, expiry or shutdown. Preparation captures that
digest when it accepts a job. The worker hashes the open package and
compares the result before parsing XLSX or ODS. A changed upload fails
with `STALE_PLAN`. An unclaimed file in the directory has no receipt
and returns `JOB_NOT_FOUND`. Release and reuse after hashing leave the
worker reading its original open descriptor on macOS.

An upload ID can change hands before the first preparation request
reaches the service. For this window, preparation and upload release
accept `upload_sha256` from the PUT receipt. A mismatch returns 409
`STALE_PLAN` and preserves the current upload. Without the optional
field, each request addresses the completed upload currently using
that ID. Two identical packages share the same digest. The SDK, CLI
and Qt pass the digest after verifying the receipt. If the desktop
cancels a PUT or cannot verify the receipt, it sends no release by ID
alone. Any completed upload in that case remains subject to expiry.

Desktop transfer callbacks, polling timers and release retries belong
to the session that started the transfer. The desktop checks again
after updating modal progress, which can process cancellation or a
session change. Changing sessions while a window waits for transfer
cleanup leaves the window open. The old service owns any remaining
temporary files until expiry or shutdown.

Up to two downloads can read one or more completed exports. A reader
holds the job and file until its descriptor closes. During a download
both release routes and job cancellation return HTTP 409 `JOB_CONFLICT`.
After the last reader leaves, the export has another five minutes of
retention. A failed or interrupted download frees its slot. Clients can
check the job's size and SHA-256 when they retry.

Service shutdown interrupts binary transfer sockets and waits for
handlers to release their files before removing the staging directory.
Cancellation and receipt delivery for workbook operations use separate
requests.

The desktop closes the import options and review when the service
session changes. Before submission the workbook is unchanged. After
submission a lost reply leaves the operation ID pending. The recovery
file records the workbook path and operation ID. A failed lookup keeps
the record and blocks edits. Reconciliation reads the terminal receipt
and refreshes the workbook without resubmitting the import.

### Managed export destinations

The desktop, managed CLI and workbook SDK check the destination against
the current workbook and its SQLite `-journal`, `-wal` and `-shm` files.
These names are protected even between transactions when the files
are absent. The check includes existing hard links and symbolic links.
CLI report and SVG files have the same restrictions, including with
`--overwrite`. The low-level SDK `Client.download` requires the caller
to supply `native` for this check. Workbook exports supply it automatically.

The desktop ties the sheet and visible-list export choices, snapshot
read and confirmation to the same service session. Reconnecting, even
at the same address, invalidates those choices. If the session changes
during the read or review, the desktop reports the interruption and
leaves the destination untouched. Export again to review a new snapshot.

Declared-record exports keep the reviewed source rows, filters, sheet
and session through the file picker and confirmation. Table and query
exports check the workbook again after confirmation. A session change
during either request or the confirmation ends the export and releases
the desktop controls. Old replies cannot complete it on a new session.

For whole-workbook formula export, the desktop holds the verified XLSX
or ODS download in a temporary file and requests release of the service
copy before review. The dialog shows the export scope even if there are
no conversion entries. Expand a category for sample locations. Save
export accepts the reported conversions and omissions and publishes
the verified file after another destination and workbook context check.
Cancel, Return, closing the review or window and changing sessions all
discard the temporary file. The native workbook remains the source.

The desktop, SDK and managed CLI check the whole-workbook export
job and file identifiers against the requested job before downloading.
They check the byte count, digest format, snapshot state, report lines,
entry types, sample bounds and severity totals. The desktop also matches
the state to the open workbook. An older service may omit `scope_lines`
if the readable report contains the scope followed by one line per
entry. A malformed receipt stops publication. The SDK raises
`IntegrityError` with code `INTEGRITY_MISMATCH`. Cleanup uses the
requested identifier even if the service replied with another one.

Writers check before writing and again before publishing a staged file.
They refuse a detected alias even if it appears during review or transfer.
These checks cannot prevent a separate process changing the directory
after the final check. They cover the source of the export. They do
not discover unrelated workbooks or control paths chosen independently
by a REST consumer. Direct SQLite access is unchanged.

For selection and visible-list CSV responses the desktop and Python
SDK require the current state, output dimensions, readable report and
two digest fields. `csv_sha256` covers the exact UTF-8 CSV including
CRLF. `temporal_sha256` is null without a date/time companion. Otherwise
it covers the compact version 1 JSON with alphabetically sorted keys.
This second digest detects moving a date marker between two identical
ISO strings even though the CSV bytes did not change. These are transfer
integrity checks. They do not authenticate files edited after export.
Older services without these fields must be updated with the clients.

The desktop checks both outputs before publishing. It refuses an
existing companion and a dangling CSV link when writing a pair.
Each file uses a separate atomic replacement. If the CSV commit fails
after the companion was saved, the diagnostic names that companion.
The pair cannot commit atomically. See the [temporal interchange contract](date-time-next-ten.md).

After a managed CLI export publishes a local file, `outcome=committed`
in a failure diagnostic refers to that file. The file receipt includes
its path and byte count. Whole-workbook exports also retain the verified
SHA-256 digest and source state. These receipts have no workbook operation
ID. A failed optional report returns `EXPORT_REPORT_FAILED`, while a
broken standard output returns `OUTPUT_FAILED` with any report failure
under `report_error`. Both exit 1. A later failure such as releasing
a query returns `EXPORT_FOLLOWUP_FAILED` and preserves the original
cause. An import report still precedes confirmation and Apply.

The Python writers stage bytes in a temporary sibling, flush them and
check the file identity before publishing. Replacement consumes the
temporary name. A successful no-clobber link publishes the file before
cleanup. Cleanup verifies identity before attempting to remove that
link. A failed unlink raises `PublishedFileCleanupError` with the file
receipt and temporary path. A cleanup failure before publication keeps
the original exception and adds `cleanup_errors`. These checks have
the same concurrent directory change limitation described above.
Downloads, reports and SVG outputs retain an overwritten file's
ordinary permission bits only.

M1 reference hardware is the available Apple Silicon macOS host, SSD, at least
8 GiB RAM; record actual OS/CPU in evidence. Target warm p95 viewport and distant
jump <150 ms, edit acknowledgement without a worker <100 ms, with worker <500
ms, cancellation/timeout rollback <3 seconds, GUI input stalls <50 ms. Initial
GUI cache budget 16 MiB, GUI RSS <256 MiB, service RSS <256 MiB on sparse tests.
Measure cold/warm 100 samples, 100k sparse cells, 10k dense cells, long text,
formula chains and a disk dataset larger than the cache. These are targets,
not achieved performance claims; missing measurements block milestone closure.

## Focus and unavailable states

Enter submits and advances one visible row only after acknowledgement;
Shift+Enter moves in the opposite direction, within the sheet boundary. Save
commits without moving. Rejection or an unknown outcome retains the original
cell and draft. In a sorted/filtered list, capture the next visible source row
before editing and select it after refresh if it remains visible. Escape
cancels the cell editor. The formula bar
shows source and returns focus to the grid after submission. The address field
validates before jumping. Native shortcuts use Qt standard key sequences.
Loading cells show an ellipsis and are not editable. Pending mutations lock
editing and file/sheet changes. Rejections retain an actionable issue message;
unknown outcomes lock writes until reconciled. Read-only opens permit browsing
and snapshot copies. Empty sheets show A1 selected. Issues have text and do not
depend on color. System palette, native dialog ordering and accessible control
names apply; screen-reader and narrow-window qualification remains M7 work.

## Compatibility

Native format v1 preserves supported inputs, formula sources, styles and sheets.
CSV values export is UTF-8 over one explicit rectangle. Import offers the strict
encoding/delimiter controls in [the CSV contract](editing-csv-next-five.md#csv-encoding-and-delimiters),
with Text as the default import type. Formula-looking imported text stays literal.
XLSX/ODS selection and workbook interchange are available within the independently
tested [compatibility tier](compatibility-v0.md); conversion reports distinguish
preserved, normalized and omitted features. Initial styles
are text/general/fixed two decimals, bold, italic, alignment, background and boolean text wrapping.
Additional style, frozen-pane and native v3 view tiers have separate bounded
contracts and evidence in the [implementation status](implementation-status.md).

## M1 experiment specification

Compare stdlib SQLite explicit engine mutations with SQL trigger/preupdate
capture. Verify direct writes, stale edits, rollback and backup. Managed SQL
writes remain unavailable until inserts, deletes, upserts, replacements,
triggers, cascades and old/new iteration are all proven for a declared surface.
The first bounded [capture comparison](sqlite-capture-experiment.md) now has
repeatable TEMP-journal evidence and negative controls. The optional
[native preupdate binding comparison](native-capture-binding.md) now exercises
APSW with the same typed-image oracle and bounded failure cases. Production
binding adoption and native session APIs remain separate decisions; SQL hook/history/receipt
integration remains unqualified and all public managed SQL stays unavailable.
Use stdlib localhost HTTP and a spawned Python worker for the first bounded
experiment; compare dependencies and transaction/cancellation costs before
calling either a production service choice. The bounded
[service/Python comparison](service-execution-experiment.md) retains that
development arrangement after real exception/crash/timeout and receipt tests;
it does not qualify a production framework or enable cancellable jobs.
Exercise QTableView tiles,
QNetworkAccessManager ordering and QAbstractItemModelTester. Record selected
toolchain, correctness tests, measurements and remaining blockers in
[implementation status](implementation-status.md).

Cell borders use the native style `border: "box"` or `"none"`. The desktop
Format menu applies or clears all four edges on each selected cell using one
managed edit. Borders use the system text color with a two-logical-pixel stroke.
Individual edges now support solid widths, dashed and dotted styles; see [the border edge contract](editing-formatting-next-ten.md#border-edges-and-line-styles). Color selection and merged-cell borders remain unavailable.

Numeric formatting extends the shared Style schema with Number/Percentage and
0–15 decimal places. It remains an ordinary bounded style edit, preserving typed
inputs, formula source, transaction ownership and history. See
[decimal precision](editing-formatting-next-ten.md#decimal-precision).

Style-only snapshots use state-checked REST `/styles` / SDK `read_styles`: one
dense rectangle, at most 10,000 cells / 4 MiB / two seconds, without formula
calculation, hooks or source/value payloads. Format painter copies exact style
patterns through ordinary edit/replace_style, preserving input types/formulas
and one operation's Undo. See [the painter contract](editing-formatting-next-ten.md#format-painter).
