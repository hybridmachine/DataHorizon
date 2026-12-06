DataHorizon is designed so you never have to guess whether an edit saved, whether a background job committed, or whether an external tool damaged a workbook.

## Automatic Durable Saves & Recovery Workbooks

- **Untitled workbooks are recoverable:** Choosing **File → New** creates a recoverable untitled native `.dhwb` file in your application-data recovery directory. Every submitted edit commits directly to SQLite.
- **First Save & Save a Copy:** Choosing **File → Save a copy…** writes a validated SQLite snapshot (verifying catalog and relationship integrity within a 5-second cooperative budget) to a brand-new path. Existing destinations are never overwritten silently.
- **Finding recovery files:** Open **File → Recovery workbooks** to access untitled workbooks or retained recovery copies.

## Inspecting a Workbook Safely (`inspect`)

Need to check a `.dhwb` file's format version, schema integrity, tables, code presence, or receipts without modifying a single byte or activating Python code?

- **Desktop:** Choose **File → Inspect native workbook…**
- **CLI:**

```sh
PYTHONPATH=service python3 -m datahorizon.cli /path/to/book.dhwb inspect
```

`inspect` is strictly read-only: it never upgrades format versions, never repairs records, and never imports workbook Python.

## Restarting a Local Service & Unsubmitted Drafts

If the desktop's owned local service stops unexpectedly:

1. Choose **File → Restart local service**.
2. DataHorizon reopens your current workbook's stored inputs and looks up any pending `operation_id` receipt **without re-running hooks or replaying writes**.
3. Any unsubmitted in-cell or formula-bar draft survives at its original sheet and coordinates so you can review it against the reopened workbook before choosing whether to submit or discard it.

## Durable Operation Receipts & Unknown Outcomes

Every managed mutation carries a unique `operation_id` UUID whose terminal outcome (`committed` or `rejected` / rolled back) is stored durably inside the `.dhwb` workbook.

If a connection drops or a process exits after sending a write but before receiving the reply:

1. **Writes pause safely:** Desktop and SDK handles refuse new writes until the pending `operation_id` is reconciled—preventing accidental duplicate writes.
2. **Look up the receipt:**
   - **CLI:** `PYTHONPATH=service python3 -m datahorizon.cli /path/to/book.dhwb outcome <operation-uuid>`
   - **SDK:** `book.outcome(operation_id)`
   - **Desktop:** Closing a window with an unresolved operation saves a private `job-*.json` / recovery record containing the workbook path and `operation_id` so you can inspect it after reopening.
3. **Interpret honestly:**
   - **Committed receipt found:** Your edit succeeded—do not retry.
   - **Rejected receipt found:** Your edit rolled back cleanly—safe to fix and retry with a fresh `operation_id`.
   - **No receipt found:** The outcome remains genuinely unknown until you inspect the stored data; DataHorizon never fabricates a rollback claim.

## Closing a Window with an Active Background Job

If you close the desktop window while a calculation, import/export, or durable operation job is running, DataHorizon requests cooperative cancellation asynchronously, waits for terminal status confirmation, and only then releases its workbook handle and stops an owned service. Already-committed batches remain safely committed, and unresolved cancellations preserve a private recovery record for inspection.
