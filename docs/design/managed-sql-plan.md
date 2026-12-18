# M8 Managed SQL Mutations & Programmable SQL — Design & Execution Plan

Status: Approved Wave 0 contract (`GH-194`, December 17, 2026).  
Lead: Antigravity (`SilverPeak`) · Workers: Codex (`CobaltBay`), Claude (`AmberFox`).

## 1. Goal & Architectural Invariants

Enable managed SQL DML (`INSERT`, `INSERT…SELECT`, `UPDATE`, `DELETE`, `WITH` CTEs, `UPSERT` / `ON CONFLICT DO UPDATE`, and bounded `RETURNING`) over registered native relational tables through DataHorizon's single shared execution engine, paired with two zero-schema-bump Python programmability upgrades:

1. **Managed SQL Mutations (`sql_execute` + `/sql/preview`)** — full parity across Engine, REST/OpenAPI, Managed CLI, Python SDK, and Qt Query Workbench.
2. **Add-On A — `ctx.sql()` in Workbook Python Macros & Hooks** — parameterized SQL reads and managed SQL writes inside the parent transaction broker.
3. **Add-On B — Workbook Inter-Module Python Imports** — sibling module `import` support inside spawned macro and binding workers under the existing `<workbook_uuid>:<code_fingerprint>` operator approval key.
4. **Add-On C — Bounded `RETURNING` on `sql_execute`** — capped `RETURNING` rows included in the receipt while change capture remains strictly TEMP-trigger-backed.

### Non-Negotiable Invariants
- **Python standard library & SQLite only in `service/`.** No APSW or third-party runtime dependency.
- **Zero native format bump.** Remains at native format v17; TEMP capture tables and triggers are strictly connection-local and never persisted to `main`.
- **Direct SQLite access unchanged.** Independent SQLite tools read/write stored tables with zero Python callbacks and zero historical event replay on reopen/refresh.
- **Single transaction owner.** `Workbook.mutate()` owns `BEGIN IMMEDIATE`, savepoints, durable receipts, hooks, and `COMMIT`/`ROLLBACK`. SQL authorizers and progress handlers are unconditionally cleared in `finally` before rollback or receipt persistence.
- **All managed access paths share one contract.** GUI, REST, CLI, SDK, and `ctx.sql()` execute the exact same capture, semantic validation, hook rounds, Undo/Redo recording, and invalidation.

---

## 2. Managed SQL Support Matrix & Denial Policy

| Statement / Feature | Status | Rule / Error Code |
| --- | --- | --- |
| `INSERT INTO <table> (...) VALUES ...` | Supported | Target must be a registered native table in `main`. |
| `INSERT INTO <table> (...) SELECT ...` | Supported | Source tables must be registered native tables in `main`. |
| `UPDATE <table> SET ... [WHERE ...]` | Supported | Only registered native tables; `_dh_row_id` immutable. |
| `DELETE FROM <table> [WHERE ...]` | Supported | Only registered native tables; RESTRICT FKs enforced. |
| `WITH [RECURSIVE] ... INSERT/UPDATE/DELETE` | Supported | Leading CTE allowed if final statement is supported DML. |
| `INSERT ... ON CONFLICT (...) DO UPDATE / DO NOTHING` | Supported | Requires TEMP capture; `PRAGMA recursive_triggers=ON` active during statement. |
| `INSERT OR REPLACE` / `UPDATE OR REPLACE` | Supported (gated by capture oracle) | Requires `PRAGMA recursive_triggers=ON` so replaced rows emit DELETE + INSERT capture events. |
| `RETURNING ...` | Supported (bounded) | Capped at `MAX_RETURNING_ROWS = 1,000`, `MAX_RETURNING_BYTES = 1 MiB`, `<= 256` columns; never used for capture. |
| `SELECT` / read-only `WITH ... SELECT` in `sql_execute` | Rejected | `SQL_DENIED` (use read-only Query Jobs or `ctx.sql()` read mode). |
| Multi-statement scripts (`; SELECT ...`) | Rejected | `INVALID_SQL` (`sqlite3.complete_statement` + strict single-statement token check). |
| `OR ROLLBACK` / `ON CONFLICT ROLLBACK` | Rejected | `SQL_DENIED` (preserves engine savepoint & durable failed-receipt semantics). |
| Writes to `dh_*`, `sheets`, `cells`, `operations`, `sqlite_*` | Rejected | `SQL_DENIED` via `set_authorizer`. |
| Direct mutation of `_dh_row_id` or `rowid`/`_rowid_`/`oid` | Rejected | `SQL_DENIED` (explicit `_dh_row_id` column updates/inserts forbidden; SQLite allocates new `_dh_row_id` automatically). |
| DDL (`CREATE`/`ALTER`/`DROP`), `PRAGMA`, `ATTACH`/`DETACH`, `VACUUM`, `REINDEX`, `ANALYZE`, `BEGIN`/`COMMIT`/`ROLLBACK`/`SAVEPOINT` | Rejected | `SQL_DENIED` via `set_authorizer` + token admission. |
| Non-allowlisted SQL functions | Rejected | `SQL_DENIED` (reuses `query_sql.FUNCTIONS` allowlist). |
| Parameter syntax | `:name` only | `INVALID_SQL` / `INVALID_PARAMETERS` (reuses `query_sql` typed `:name` declarations; `?`, `@`, `$` rejected). |

### Frozen `_dh_row_id` & Identity Policy
1. Users **cannot** write `_dh_row_id` (nor `rowid`/`_rowid_`/`oid`) in `INSERT` column lists, positional `INSERT INTO t VALUES (...)` without an explicit column list when column count includes `_dh_row_id`, `UPDATE SET`, or `ON CONFLICT DO UPDATE SET`.
2. Specifically:
   - `UPDATE` touching `_dh_row_id` is blocked by `set_authorizer` (`SQLITE_UPDATE` where `column.lower() == '_dh_row_id'`).
   - `INSERT` must not supply an explicit `_dh_row_id` value. Because SQLite's `SQLITE_INSERT` authorizer does not pass column names, `sql_mutations.py` enforces this via **both** (a) lexical column-list check (rejecting explicit `_dh_row_id`/`rowid`/`_rowid_`/`oid` in `INSERT` target columns and rejecting positional `INSERT INTO t VALUES (...)` without a column list, which would otherwise bind position 0 to `_dh_row_id`!) and (b) checking `sqlite_sequence` / `max("_dh_row_id")` high-water invariant before execution so `_dh_row_id` cannot overflow `2**63 - 1`.
3. `INSERT OR REPLACE` / `UPDATE OR REPLACE`: when a `UNIQUE` conflict replaces an existing row, `PRAGMA recursive_triggers = ON` guarantees SQLite fires the TEMP `AFTER DELETE` trigger for the replaced row (with its old `_dh_row_id`) and the TEMP `AFTER INSERT` trigger for the new row (with its newly allocated `_dh_row_id`). Both events are captured and accumulated in order, and Undo reverses both accurately!

---

## 3. Shared Record-Change Accumulator Seam (`service/datahorizon/relational_rows.py`)

Extracted in Wave 0 so explicit edits (`put()`) and captured SQL changes (`sql_mutations.py`) share one authoritative implementation:

```python
def record_change(book, item, row_id, before, after, *, enforce_limits=True):
    """Validate, budget, and record one logical table-row transition (before -> after)
    that has already been applied (or is being applied) in the active transaction.

    - Validates `after` against `item['columns']` via `relational.value()` when `after is not None`.
    - Coalesces identical `before == after` (including exact Python types: bool vs int vs float).
    - Enforces 8 MiB `book.change_bytes`, 10,000 scalar fields (`book.table_field_changes`),
      and 10,000 records (`book.table_record_keys`) when `enforce_limits=True`.
    - Updates `book.changes[('table', item['id'], row_id)]` and `book.pending_tables[...]`.
    - Returns True if a net change was recorded, False if coalesced as a no-op.
    """
```

`relational_rows.put()` retains its preflight check before writing to SQLite, then delegates post-write accounting to `record_change()`. `sql_mutations.py` decodes captured TEMP journal events into typed Python row dicts (`from_sql` + `relational.value` semantic checks, including canonical ISO `date`/`time`/`datetime` validation!), coalesces per `(table_id, row_id)` within the SQL statement, and passes each net transition into `record_change()`.

---

## 4. TEMP Trigger Capture & Budget Protocol (`service/datahorizon/sql_capture.py`)

- **Connection-local TEMP schema** installed on demand per `Workbook` connection (re-installed cleanly if table catalog changed, keyed by a catalog schema digest):
  - `temp._dh_cap_budget(events INTEGER, bytes INTEGER)`
  - `temp._dh_cap_log(seq INTEGER PRIMARY KEY, table_id TEXT, op TEXT, row_id INTEGER, old_json TEXT, new_json TEXT)` — wait: **CRITICAL TYPING RULE!** JSON loses `INTEGER` vs `REAL` distinction or BLOB safety if constructed loosely, OR we can store typed JSON arrays using SQLite's `json_array(typeof(col), col, ...)` OR per-table TEMP shadow tables with untyped columns!
  - **Contract Decision (exact SQLite type preservation):** Use per-table untyped TEMP log tables `temp."_dh_cap_t_<index>"(seq INTEGER PRIMARY KEY, op TEXT, old_rowid, new_rowid, o0, ..., n0, ...)` PLUS a shared ordered sequence table `temp._dh_cap_seq(seq INTEGER PRIMARY KEY AUTOINCREMENT, table_idx INTEGER, op TEXT)` (or single sequence counter via `temp._dh_cap_budget`) so **SQLite storage classes (`NULL`, `INTEGER`, `REAL`, `TEXT`, `BLOB`) are preserved losslessly with zero affinity coercion**, matching [sqlite-capture-experiment.md](sqlite-capture-experiment.md)!
- **In-trigger hard raw limits** (enforced *inside* every TEMP trigger before row insertion):
  - `MAX_RAW_EVENTS = 10_000` (raises `ABORT, 'CAPTURE_ROW_LIMIT'` -> `EngineError('LIMIT', ..., 409)`)
  - `MAX_RAW_BYTES = 4 * 1024 * 1024` (charges `128 + sum(coalesce(length(CAST(val AS BLOB)), 0))` per event; raises `ABORT, 'CAPTURE_BYTE_LIMIT'` -> `EngineError('LIMIT', ..., 409)`)
  - Raw no-op updates still consume raw capture budget even though `record_change()` coalesces them to zero logical changes.
- **Lifecycle safety:**
  - `PRAGMA recursive_triggers = ON` is enabled before user SQL executes and restored to its previous value in `finally`.
  - `db.set_authorizer(None)` and `db.set_progress_handler(None, 0)` run unconditionally in `finally` before reading `temp` logs, running rollback, or writing durable receipts.
  - `temp._dh_cap_*` tables are cleared before every statement and in `finally`.
  - Authorizer allows writes to `temp._dh_cap_*` **only** when `trigger` starts with `_dh_cap_` (matching `sqlite_capture_experiment.py`).
  - Native table `CHECK` constraints enforce storage types, while `sql_mutations.py` runs `relational.from_sql()` + `relational.value()` on every captured `new` row so invalid ISO `date`/`time`/`datetime` strings, oversized text, out-of-range integers, `NaN`/`Inf`, or `BLOB`s are rejected and rolled back before commit!

---

## 5. REST API, OpenAPI, CLI & SDK Contracts

### 5.1 Dry-Run Preview (`POST /v1/workbooks/{workbook}/sql/preview`)
Read-only savepoint execution (acquires `book.lock`, checks `expected_state`, executes inside `BEGIN IMMEDIATE` + `ROLLBACK` — **never commits, never runs hooks**).

**Request JSON:**
```json
{
  "expected_state": "<state-token>",
  "sql": "UPDATE Orders SET status = :status WHERE total > :min_total",
  "parameters": [
    {"name": "status", "type": "text", "nullable": false},
    {"name": "min_total", "type": "number", "nullable": false}
  ],
  "values": {"status": "flagged", "min_total": 100.0},
  "sample_limit": 20
}
```
*(Optional `parameters` defaults to `[]`, `values` defaults to `{}`, `sample_limit` defaults to `20`, max `100`.)*

**Response JSON (`200 OK`):**
```json
{
  "state": "<state-token>",
  "can_apply": true,
  "review_digest": "<sha256-hex>",
  "hooks_executed": false,
  "summary": {
    "raw_events": 3,
    "charged_bytes": 512,
    "inserted": 0,
    "updated": 3,
    "deleted": 0,
    "net_rows": 3,
    "tables": [
      {"table_id": "<uuid>", "table_name": "Orders", "inserted": 0, "updated": 3, "deleted": 0, "net_rows": 3}
    ]
  },
  "samples": [
    {"table_id": "<uuid>", "table_name": "Orders", "row_id": "42", "op": "update", "before": {"<col_id>": "..."}, "after": {"<col_id>": "..."}}
  ],
  "returning": null,
  "report": [
    "Preview ran inside a rolled-back savepoint. Required Python rules and event bindings do not run during preview and will run on Apply."
  ]
}
```
*(When the SQL statement has a `RETURNING` clause, `returning` is `{"columns": [...], "rows": [...], "truncated": false}`.)*

### 5.2 Managed SQL Execution (`POST /v1/workbooks/{workbook}/operations`)
Uses the existing managed operation endpoint with `action: "sql_execute"`.

**Request JSON:**
```json
{
  "action": "sql_execute",
  "operation_id": "<uuid-or-id>",
  "expected_state": "<state-token>",
  "sql": "UPDATE Orders SET status = :status WHERE total > :min_total",
  "parameters": [...],
  "values": {...},
  "review_digest": "<optional-sha256-from-preview>",
  "label": "Optional custom Undo label"
}
```
**Receipt extensions (merged into standard durable operation receipt):**
```json
{
  "outcome": "committed",
  "operation_id": "...",
  "state": "<new-state-token>",
  "sql_summary": {
    "raw_events": 3,
    "charged_bytes": 512,
    "inserted": 0,
    "updated": 3,
    "deleted": 0,
    "net_rows": 3,
    "tables": [{"table_id": "...", "table_name": "Orders", "inserted": 0, "updated": 3, "deleted": 0, "net_rows": 3}]
  },
  "returning": null
}
```
- Default Undo label: `"SQL change (N rows)"` (or `"SQL change (1 row)"` / `"SQL change"` when 0 net rows; no-op preserves Redo per existing `Workbook.mutate` contract).
- Capabilities update in `service/datahorizon/service.py`:
  - `"managed_sql": True`
  - `"operations"` includes `"sql_execute"`
  - `"managed_sql_matrix"` detailing supported DML, limits (`max_raw_events: 10000`, `max_raw_bytes: 4194304`, `max_returning_rows: 1000`, `max_returning_bytes: 1048576`), and explicit exclusions.
  - `"python_sql": True`, `"workbook_module_imports": True`.

### 5.3 Managed CLI & Python SDK
- **SDK (`service/datahorizon/client.py`):**
  - `WorkbookClient.sql_preview(sql, *, parameters=(), values=None, sample_limit=20)`
  - `WorkbookClient.sql_execute(sql, *, parameters=(), values=None, review_digest=None, operation_id=None, label=None)`
- **CLI (`service/datahorizon/cli.py`):**
  - `sql exec WORKBOOK (--sql TEXT | --file PATH) [--param NAME:TYPE=VALUE ...] [--dry-run] [--operation-id ID] [--review-digest HEX] [--label TEXT]`
  - Exit codes align with existing CLI outcome contract (`0` committed / dry-run ok, `2` invalid input / rejected, `3` rolled back / hook/constraint failure, `4` stale / conflict, `5` unknown outcome).

### 5.4 Qt Desktop Query Workbench (`desktop/queryworkbench.{h,cpp}`)
- Mode toggle / second primary action in Query Workbench: **Run Query** (read-only SELECT/CTE job) and **Run as Change…** (managed SQL DML).
- Clicking **Run as Change…** runs `POST /v1/workbooks/{id}/sql/preview` first (showing busy state, honoring workbook lock / read-only mode), then displays a **Review SQL Change** dialog showing:
  - Per-table summary (`table_name`, inserted / updated / deleted / net rows)
  - Sample before/after diff table (up to 20 rows)
  - Explicit notice that required Python rules and bindings run on Apply
  - **Apply Change** / **Cancel** buttons
- Confirming emits `submitRequested(operation)` with `action: "sql_execute"`, `sql`, `parameters`, `values`, and `review_digest`.
- On receipt: updates status banner, displays any `returning` rows in the result grid, emits `refreshRequested()` so open tables / saved queries / charts / grid recalculate & refresh, and enables Undo (`Undo SQL change (N rows)`). On rejection/rollback: surfaces the structured rule/SQL error via `issue(...)` without altering stored state.
- Update `SqlSyntaxHighlighter` keywords to include `INSERT`, `INTO`, `UPDATE`, `SET`, `DELETE`, `CONFLICT`, `DO`, `NOTHING`, `REPLACE`, `RETURNING`, `EXCLUDED`.

---

## 6. Bold Add-Ons Contract

### 6.1 Add-On A — `ctx.sql()` in Workbook Python Macros & Hooks
- Exposed on `BrokerContext` in `service/datahorizon/hooks.py`:
  ```python
  ctx.sql(statement, params=None, *, parameters=None)
  ```
  - **Parameter convenience:** If `parameters` is omitted and `params` is a dict of Python values (`str`, `int`, `float`, `bool`, `None`), types are inferred deterministically (`bool -> boolean`, `int -> integer`, `float -> number`, `str -> text`; `None` requires explicit `parameters` declaration or defaults to nullable `text`). Explicit `parameters=[{"name": ..., "type": ..., "nullable": ...}]` is also supported for `date`/`time`/`datetime` exact typing!
  - **Read mode (`SELECT` / `WITH ... SELECT`):** Runs synchronously inside the active parent transaction against the current uncommitted state (using `query_sql.authorize` + read-only authorizer, capped at `1,000` rows / `512 KiB` per call to fit the 1 MiB broker frame). Returns `{"mode": "query", "columns": [...], "rows": [...]}`.
  - **Write mode (`INSERT`/`UPDATE`/`DELETE`/`WITH ... DML`):** Runs through `sql_mutations.execute()` inside the active parent transaction! Captured row changes feed `record_change()` → `book.changes` + `book.pending_tables`, participating in subsequent `run_hooks()` rounds, shared 10k-field / 8 MiB budgets, atomic rollback, and Undo! Returns `{"mode": "execute", "summary": {...}, "returning": ...}`.
  - Added to broker allowlists in `hooks.py` (`invoke`) and `macro_runtime.py` (`invoke` + `CONTEXT_METHODS`).

### 6.2 Add-On B — Workbook Inter-Module Python Imports
- In `service/datahorizon/macro_runtime.py`:
  - Pass the workbook's stored modules snapshot `{name: source}` into `_worker` and `_binding_worker` (already bounded to ≤ 16 modules / 2 MiB by `workbook_code.modules()`).
  - Install a lightweight `sys.meta_path` `MetaPathFinder` + `Loader` (`_WorkbookModuleFinder`) inside the worker before executing the entry module.
  - When workbook code executes `import helpers` or `from helpers import calc_tax`, if `"helpers"` matches a stored workbook module name (and does not shadow a stdlib module? **Rule:** check workbook modules ONLY if `fullname in workbook_modules` and NOT in `sys.builtin_module_names`, placing the finder at the **end** of `sys.meta_path` — OR before `PathFinder`? **Decision:** Place `_WorkbookModuleFinder` **before** `PathFinder` but skip `sys.builtin_module_names` and standard-library top-level module names in `sys.stdlib_module_names`, so workbook modules reliably resolve sibling workbook modules without ever hijacking Python stdlib imports like `math`, `json`, `re`, `datetime`!).
  - Covered automatically by the existing `<workbook_uuid>:<code_fingerprint>` operator approval key because `workbook_code.fingerprint()` hashes ALL stored modules!
  - Circular imports behave like standard Python (`sys.modules[name] = module` registered before `exec`).
  - Documented clearly: workbook modules remain inert on open/inspect; imports execute only inside an operator-approved spawned worker.

---

## 7. Disjoint File Ownership & Wave Plan

| Agent | Exclusive Files (Wave 1) |
| --- | --- |
| **SilverPeak (Lead)** | `docs/design/managed-sql-plan.md`, `service/datahorizon/relational_rows.py`, `service/datahorizon/engine.py`, `service/datahorizon/service.py`, `service/datahorizon/hooks.py`, `service/datahorizon/macro_runtime.py`, `service/datahorizon/macros.py`, `service/datahorizon/bindings.py`, `service/datahorizon/workbook_code.py`, `CMakeLists.txt`, `tests/test_managed_sql_engine.py`, `tests/test_python_sql_and_imports.py` |
| **CobaltBay (Codex)** | `service/datahorizon/sql_capture.py`, `service/datahorizon/sql_mutations.py`, `tests/test_managed_sql_capture.py` |
| **AmberFox (Claude)** | `desktop/queryworkbench.h`, `desktop/queryworkbench.cpp`, `service/datahorizon/client.py`, `service/datahorizon/cli.py`, `tests/test_managed_sql_desktop.cpp`, `tests/test_managed_sql_clients.py` |

### Gates
- **G0 (Wave 0):** `managed-sql-plan.md` committed, `relational_rows.record_change()` extracted, existing relational tests green, worker worktrees synced, `[DECISION]` posted on `GH-194`.
- **G1 (Wave 1 merge):** CobaltBay capture oracle + authorizer denial matrix green; SilverPeak engine/service/OpenAPI/`ctx.sql()`/inter-module imports green; AmberFox CLI/SDK + Qt Query Workbench fixture tests green; zero merge conflicts.
- **G2 (Wave 2 parity & integration):** End-to-end 4-path parity (GUI/REST/CLI/SDK) with required `on_table_change` + `table_change` bindings, single Undo/Redo, lost-reply idempotency, stale `expected_state`, direct SQLite no-replay; full `unittest` discovery + `cmake --build build && ctest --test-dir build --output-on-failure` green.
- **G3 (Wave 3 qualification & docs):** 10k-row UPDATE benchmark on 300k-record fixture (p95, cancellation < 3s, RSS ≤ 256 MiB), Python 3.12/3.14 checks, installed macOS `package_smoke.py` + Cocoa scale 1 & 2, updated `implementation-status.md` / `compatibility-v0.md` / `docs/design/README.md`, clean GitHub summary posted on `GH-194`.
