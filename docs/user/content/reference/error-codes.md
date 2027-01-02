When DataHorizon refuses or cannot finish a request, it returns a structured error instead of free text. The desktop app shows the message in the **Issues** dock, the CLI prints the error as JSON on `stderr`, the Python SDK raises `APIError` with the same fields, and the REST API returns it as the response body with an HTTP status.

## Data validation

A `VALIDATION_FAILED` response (HTTP 422) rolls back the whole operation. Inspect `violation_count` and up to 100 entries in `validation_errors`. Correct the inputs before retrying. `INVALID_VALIDATION` indicates a malformed rule. Check its ranges, type, operator and operands. Warning and information rules commit changes and return `validation_warnings` and `validation_warning_count`.

## The Error Envelope

Service errors use these core fields. Client-side diagnostics can
include a separate file receipt or cleanup details.

```json
{"code": "STALE_STATE", "message": "Workbook changed. Refresh before …", "outcome": "rejected"}
```

| Field | Meaning |
| --- | --- |
| `code` | A stable, upper-case identifier. Branch on this, not on `message`. |
| `message` | A human-readable explanation. The wording can change between builds. |
| `outcome` | What happened to your data (see below). |
| `operation_id` | Present for writes: the ID under which the result is stored, so you can look it up later. |
| other fields | Some codes add details, for example `samples` (affected cells), `binding` (which Python rule failed), `expected_state`, or `http_status` in a stored receipt. |

`outcome` is one of:

- **`rejected`**: the request was refused before anything changed.
- **`rolled_back`**: a write started, failed, and was undone completely. The failure is stored as the receipt for its `operation_id`.
- **`unknown`** means DataHorizon cannot confirm whether the write committed. Look up the `operation_id` (CLI `outcome`, SDK `book.outcome()`, desktop **Edit → Reconcile unknown operation**) before retrying. For a native snapshot, inspect the destination instead. See [Recovery, Receipts & Reliability](@root/guide/interop/recovery-and-reliability.html).
- **`committed`** in a client diagnostic means the write succeeded before a later step failed. Check the receipt before repeating the command.

Any error from a submitted write, including validation failures such as `STALE_STATE` or `INVALID_INPUT`, is stored as that `operation_id`'s receipt with outcome `rolled_back`: the write started, failed, and nothing changed. `rejected` is used for reads and for requests refused before an operation starts, such as handle, authentication, and request-size errors, `LARGE_STRUCTURE_CONFIRMATION_REQUIRED`, and stale state in calculation or chart jobs. The tables below show the usual outcome.

## Files, Handles, and the Service

| Code | HTTP | Usual outcome | Cause | What to do |
| --- | --- | --- | --- | --- |
| `UNAUTHORIZED` | 401 | rejected | The bearer token is missing or wrong. | Send `Authorization: Bearer <token>` with the token from the service's startup line. |
| `NOT_FOUND` | 404 | rejected | The workbook file does not exist ("Workbook file does not exist"), or the handle is not open in this service. | Check the path (relative paths are resolved against the client's or, for REST, the service's working directory). Use `create` for a new file. Reopen a released handle. |
| `FORMAT_VERSION` | 409 | rejected | The file's native format version is not supported by this build, for example a file saved by a newer build, or the file is damaged. | Open it with a build that supports its version. See [File Format Versions](@root/guide/interop/files-saving-and-sharing.html#file-format-versions). |
| `SCHEMA_CHANGED` | 409 | rejected | DataHorizon's internal tables were changed outside DataHorizon. No repair was attempted. | Restore a backup, or undo the external change to the internal tables. |
| `OPEN_MODE_CONFLICT` | 409 | rejected | The file is already open in this service in another mode (read-only vs. writable, or repair mode). | Close the other window or handle, then open it again. |
| `FILE_EXISTS` | 409 | rejected | `create` was requested for a file that is already open. | Open it without `create`, or choose a new name. |
| `FILE_CHANGED` | 409 | rejected | The workbook file was removed or replaced while open. | Reopen the intended file. |
| `READ_ONLY` | 403 | rejected | The workbook was opened read-only. | Reopen it for editing. |
| `WORKBOOK_LIMIT` | 409 | rejected | The service already has 8 workbooks open. | Close workbooks you no longer need. |
| `HANDLE_LIMIT` | 409 | rejected | The service already has 128 handles open. | Close unused handles. |
| `STORAGE_ERROR` | 409 | rejected | The operating system or SQLite reported an error, for example the file already exists on `create`, the folder does not exist, permission was denied, the disk is full, or another program is writing to the workbook (`database is locked`). | Read `message`, fix the file system problem, and retry. When the workbook is locked, retry after the other program is done. The status of a running query, calculation, chart or operation job stays available meanwhile. |
| `SERVICE_STOPPING` | 503 | rejected | The service is shutting down. | Start the service again. |
| `SERVICE_BUSY` | 503 | unknown | The service had no free request slot, or could not start a background edit. | Reconcile any pending `operation_id`, then retry. |
| `REQUEST_LIMIT` | 413 | rejected | The JSON body is larger than 4 MiB, or an upload is larger than 48 MiB. | Split the request, or use a staged upload or operation job. |
| `REQUEST_TIMEOUT` | 408 | rejected | The service did not receive the whole request in time. | Retry; check the network client. |
| `INVALID_JSON` / `INVALID_ARGUMENT` | 400 | rejected | The request body is not a JSON object, or a field is missing or invalid. | Compare the request with the [REST API Reference](@root/reference/rest-api-reference.html). |
| `INTERNAL_ERROR` | 500 | rolled_back or unknown | An unexpected error in the service. | Look up the `operation_id`, check the service's error output, and report the problem. |

## Writes, Concurrency, and History

| Code | HTTP | Usual outcome | Cause | What to do |
| --- | --- | --- | --- | --- |
| `STALE_STATE` | 409 | rolled_back (writes); rejected (jobs) | The workbook changed after the state your request was based on (`expected_state`), for example because another client wrote to it. | Read the workbook again and resubmit. |
| `OUTCOME_UNKNOWN` | 404, 409, or 500 | unknown | No receipt exists for the `operation_id`, or the commit or rollback could not be confirmed. | Do not assume a rollback. Inspect the data before retrying with a new `operation_id`. |
| `OPERATION_ID_REUSED` | 409 | rejected | The `operation_id` was already used for a different request. | Generate a new UUID for each new write. |
| `LARGE_STRUCTURE_CONFIRMATION_REQUIRED` | 409 | rejected | A row, column, or sheet change is large enough to run in the background, or an edit of a source is too large for Undo. Either clears Undo and Redo. | Resubmit with `confirm_large_structure` (CLI `--confirm-large-structure`) if that is acceptable. |
| `MERGE_DISCARD_REQUIRED` | 409 | rolled_back | Merging would discard data in cells other than the top-left cell. `samples` lists them. | Move the data, or resubmit with `confirm_discard` (CLI `--confirm-discard`). |
| `LAST_VISIBLE_SHEET` | 400 | rolled_back | The change would hide or delete the last visible sheet. | Keep at least one sheet visible. |
| `NO_HISTORY` | 400 | rolled_back | There is nothing to undo or redo. | — |
| `HISTORY_CONFLICT` | 409 | rolled_back | The data an Undo step would restore has changed. | Undo is not available for that step; edit the data directly. |
| `LIMIT` | 400 | rolled_back (writes); rejected (reads) | A size limit was exceeded, for example more than 10,000 cells in one edit or a CSV larger than its limits. | Reduce the request; see [Compatibility & Limits](@root/reference/compatibility-and-limits.html). |
| `LIMIT_CHARTS` | 400 | rolled_back | The workbook already has 64 charts. | Delete charts you no longer need. |
| `INVALID_INPUT` | 400 | rolled_back | A cell value is invalid, for example larger than 64 KiB. | Correct the value. |
| `CANCELLED` | 409 | rejected or rolled_back | The operation or job was cancelled. | Check the outcome, then retry if needed. |
| `TIMEOUT` | 400, 408, or 409 | rejected or rolled_back | The operation ran past its time budget. For a query, a view, **Save a copy**, or a job that lists or searches cells in a large workbook, `workbook_bytes` and `copy_seconds` say how large the copy was and how long it took. | Retry with less work, or use a background job. For a large workbook, copy the closed file with your file manager. |
| `SNAPSHOT_FAILED` | 409 | rejected | Save a copy could not write the copy, for example because the destination already exists. | Choose a new path. Inspect any partial destination file. |
| `COPY_BUSY` | 409 | rejected | Two native copies are already in progress in this service. Nothing was written. | Try again when one of them is complete. |
| `SQLITE_FILE_CONFLICT` | 409 | rejected | The new file name conflicts with a database, journal, WAL or shared-memory file. | Keep the files together and choose another name. |
| `OPERATION_FAILED` | 409 | rolled_back | The write failed while running. | Read `message`, fix the cause, and retry. |

## Python Code and Rules

| Code | HTTP | Usual outcome | Cause | What to do |
| --- | --- | --- | --- | --- |
| `BINDING_NOT_APPROVED` | 403 | rolled_back | A required Python rule covers the edited cells or table, but the workbook code is not approved in this service. | Review and approve the code, or make the rule optional. |
| `BINDING_FAILED` | 409 | rolled_back | A Python rule raised an exception, or a `ctx` call it made failed. `binding` names the rule. | Fix the rule's code. The edit was undone. |
| `BINDING_UNAVAILABLE` | 409 | rolled_back | A required rule's module failed to load. Optional rules are skipped with a notice instead. | Fix the module so it imports. |
| `BINDING_TIMEOUT` | 408 | rolled_back | The rules in one round ran for more than 2 seconds in total. All rule calls in a round share one worker and one 2-second budget. | Make the rules do less work per round. |
| `HOOK_RECURSION` | 400 | rolled_back | Rules and handlers kept changing cells for more than 16 rounds. | Stop the rules from re-triggering each other. |
| `HOOK_FAILED` | 409 | rolled_back | An external `--handler` file raised an exception, has no `on_change` function, or ran longer than 2 seconds. | Fix the handler. |
| `MACRO_TIMEOUT` | 409 | rolled_back | A macro ran for more than 2 seconds. | Make the macro faster. See [Troubleshooting](@root/guide/interop/troubleshooting.html#macros-time-out). |
| `MACRO_FAILED` | 409 | rolled_back | A macro raised an exception. | Read the traceback in the macro log and fix the code. |
| `CODE_CHANGED` | 409 | rolled_back | The workbook code changed since you reviewed it. | Review the current code again. |

Errors from `ctx` calls inside a macro or rule don't reach the caller under their own code. They arrive as `MACRO_CONTEXT`, `BINDING_FAILED`, or `HOOK_FAILED`, with the underlying code in `macro.context_code` or `binding.context_code`. For example, `REFERENCE_NOT_FOUND` means a reference without `!` matched no Workbook Name, or the named sheet doesn't exist. The [Python API reference](@root/reference/python-api.html) lists these codes.

## Structured Tables, Relationships, and SQL

| Code | HTTP | Usual outcome | Cause | What to do |
| --- | --- | --- | --- | --- |
| `INVALID_SCHEMA` | 400 | rejected | A table or index definition is invalid, for example duplicate column names or an index that names columns instead of column IDs. | Correct the definition. |
| `DATA_REPAIR_REQUIRED` | 409 | rejected | Stored records break a relationship or table rule, usually after an external SQLite edit. Ordinary edits are blocked. | Open the file for relationship repair and repair the records. See [Relationships & Orphan Repair](@root/guide/relational/relationships-and-integrity.html). |
| `REPAIR_HANDLE_REQUIRED` | 409 | rejected | An orphan repair was requested on an ordinary handle. | Open the workbook with **File → Open for relationship repair…** or `--repair`. |
| `REPAIR_SCOPE` | 409 | rejected | A repair handle allows only reviewed orphan repairs. | Reopen the workbook normally for other work. |
| `FOREIGN_KEY_ORPHAN` | 409 | rejected | Child records have no matching parent, so the relationship cannot be created. | Correct the child keys first. |
| `SQL_DENIED` | 400 or 403 | rejected | A statement, table or function is forbidden for this operation. | Use a query for `SELECT` or [a managed change](@root/guide/relational/sql-queries-and-views.html#changing-records-with-sql) for `INSERT`, `UPDATE` or `DELETE` on a registered structured table. |
| `INVALID_SQL` | 400 or 409 | rejected | The SQL text is empty, too long (over 64 KiB), isn't valid Unicode, or uses unsupported parameter syntax. Or it uses `"True"` or `"False"` for a sheet column with that header, which has another name in SQL. | Use `:name` parameters and shorter SQL. For the column, write the name in the message, such as `True2`. |
| `QUERY_FAILED` | 409 | rejected | SQLite reported an error while running the query, for example a missing table or column. The CLI reports it inside `"status": "failed"` with exit code `0`. | Correct the query. |
| `QUERY_VALUE` | 409 | rejected | A result contains a BLOB or a non-finite number. | Convert the value in SQL, for example with `hex()`. |
| `QUERY_LIMIT` | 409 | rejected | The result exceeds the row, value, or size limit. | Narrow the query. |
| `CALCULATION_PENDING` | 409 | rejected | The answer needs values that DataHorizon is still calculating. An export of the rows of a view waits up to 2 seconds, and is refused while DataHorizon still checks whether they are current. | Try again in a moment. |
| `STALE_RESULT` | 409 | rejected | The result of a query, or the rows of a view, are no longer current. An export of them is refused. | Run the query or read the view again. |
| `STALE_DEFINITION` | 409 | rejected or rolled_back | The saved query has changed since you read its `definition_digest`. It wasn't run, changed, deleted or replaced by a view. | Read the query again, and repeat the request with its new digest. |
| `SOURCE_BROKEN`, `VIEW_BROKEN` | 409 | rejected | A sheet source or saved view needs attention. The message says why. | Repair it as described in [Views That Need Attention](@root/guide/relational/sql-queries-and-views.html#views-that-need-attention). |
| `INVALID_STEPS` | 409 | rejected | The steps of a view don't make sense, for example a join without columns, or `TRUE` as a value where a table has a column of that name. `path` says where in the steps, such as `/joins/0/keys`. | Correct that part. |
| `VIEW_NOT_PORTABLE` | 409 | rejected | The SQL of a view uses something that SQLite 3.31 doesn't have or reads differently. `item` and `position` say what and where. | Use the replacement in the message, or a saved query. |
| `VIEW_REVIEW_REQUIRED` | 409 | rejected | The edit would break saved views, or a new column name doesn't fit in a source. Nothing changed, and there is no receipt. `review` lists the views, their problems and the fixes. | Submit the same edit with `view_review`. See [When You Change the Data](@root/guide/relational/sql-queries-and-views.html#when-you-change-the-data). |
| `STALE_REVIEW` | 409 | rejected | The review you answered no longer matches. Nothing changed. | Submit the edit again without `view_review`, and answer the new review if there is one. You can use the same `operation_id`. |
| `INVALID_FIX` | 409 | rejected | A fix names a view that the review doesn't have, or the fix isn't possible for that view. Nothing changed. | Choose one of the `fixes` that the review lists. You can use the same `operation_id`. |
| `VIEW_LIMIT` | 409 | rejected | A view exceeds a limit on SQL size, columns, nesting, or tables read. | Select fewer columns or read fewer views. |
| `VIEW_CYCLE` | 409 | rejected | A view would read itself. | Read the tables or sources instead. |
| `EXPORT_LIMIT` | 409 | rejected | A table or query export exceeds 10,000 values. | Narrow the export. |

## Import

| Code | HTTP | Usual outcome | Cause | What to do |
| --- | --- | --- | --- | --- |
| `INVALID_CSV` | 400 | rejected | The CSV text, delimiter, or options are invalid. | Check the delimiter and quoting. |
| `INVALID_CSV_ENCODING` | 400 | rejected | The bytes are not valid in the chosen encoding, or UTF-16 lacks a byte-order mark. | Choose the correct encoding. |
| `DESTINATION_NOT_EMPTY` | 400 | rejected | A whole-workbook import was asked to replace a workbook that is not empty. | Import into a new workbook, or add the sheets instead (CLI `--add-sheets`). |

## CLI-Only Codes

The CLI adds these diagnostics for local problems. The SDK also reports some of them as exceptions. See [Exit Codes](@root/guide/interop/cli-guide.html#exit-codes).

| Code | Exit code | Cause | What to do |
| --- | --- | --- | --- |
| `CONFIRMATION_REQUIRED` | 2 | `import-spreadsheet` needed a yes/no answer, but standard input had none. Nothing was imported. | Pass `--yes` in scripts. |
| `DECLINED` | 1 | You answered no to the import prompt. Nothing was imported. | — |
| `CLIENT_ERROR` | 1 | A local error, for example a missing source file, invalid JSON on stdin, a missing `DATAHORIZON_TOKEN` with `--url`, or a service that failed to start. | Read `message`. |
| `INVALID_ADDRESS` | 1 | A cell address such as ZZZ0 is not valid A1 notation. | Correct the address. |
| `UNSUPPORTED_DIRECT_SQL` | 1 | `direct-sql` was given a transaction, savepoint, PRAGMA, ATTACH, or DETACH statement. | Use the `sqlite3` shell or Python's `sqlite3` module. |
| `CLEANUP_FAILED` | 0 or 1 | A service close failed after success (0), or removing a temporary export or report link failed (1). | Inspect the receipt and temporary path. An import can stop before Apply with a committed preview report. |
| `OUTPUT_FAILED` | 1 | The result could not be written to `stdout`, for example because a pipe closed. | Check the file receipt or look up the `operation_id` if one is included. |
| `EXPORT_REPORT_FAILED` | 1 | The spreadsheet reached disk but its JSON report could not be confirmed. | Check the file receipt and inspect `report_path`. |
| `EXPORT_FOLLOWUP_FAILED` | 1 | A later step such as releasing a query job failed after publication. | Check the file receipt and `cause`. |
| `SNAPSHOT_OUTCOME_UNKNOWN` | 1 | The native copy acknowledgement was lost or invalid. | Inspect the destination and verify the expected data. |
