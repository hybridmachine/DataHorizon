This page is the reference for the Python that runs inside DataHorizon: the `ctx` object, macros, event rules (bindings), and service handlers (`--handler`). For step-by-step guides, see [Python Workspace & Macros](@root/guide/python/python-workspace.html) and [Event Rules & Service Handlers](@root/guide/python/event-rules-and-hooks.html). For scripts that drive DataHorizon from outside, see the [Python Client SDK](@root/guide/python/python-sdk.html).

| Kind of code | Where it lives | Runs when | Needs approval |
| --- | --- | --- | --- |
| **Macro** | A declared function in a workbook module | You run it (desktop **Run** tab, `run_macro()`, CLI `macro`) | Yes |
| **Event rule** (binding) | A function in a workbook module, attached to a scope | A managed edit changes cells or records in its scope | Yes |
| **Service handler** | A trusted file passed with `--handler` | Any managed change in its categories, in every workbook the service opens | No; the person starting the service activates it |

## The `ctx` Object

Macros, rules, and handlers receive `ctx` as their first argument. Each call is sent to the service and runs inside the current operation's SQLite transaction, so a read sees earlier writes from the same operation.

### Cell methods

| Method | Returns |
| --- | --- |
| `ctx.value(ref)`, `ctx.value(sheet, row, col)` | The calculated value of one cell. |
| `ctx.get(ref)`, `ctx.get(sheet, row, col)` | The stored input of one cell: `{"source": str, "kind": str, "style": dict}`, or `None` for a blank cell. |
| `ctx.values(ref)` | Calculated values for a range, as a list of rows (each a list). At most 4,096 cells. |
| `ctx.set(ref, source, kind="auto")`, `ctx.set(sheet, row, col, source, kind="auto")` | Writes one cell and returns `None`. |

**Calculated values** (`value`, `values`):

| Cell contains | Python value |
| --- | --- |
| A number (including an integer) | `float`, for example `3.0` |
| Text | `str` |
| `TRUE` / `FALSE` | `bool` |
| A date, time, or date-time | ISO text, for example `"2026-11-10"` |
| Nothing | `None` |
| An error value such as `#DIV/0!` | The call fails, which fails the operation. |

**Writing** (`set`): `source` must be `str`, `int`, finite `float`, or `bool`. Numbers and booleans are converted to text (`TRUE`/`FALSE` for booleans) and then read according to `kind`:

| `kind` | Meaning |
| --- | --- |
| `"auto"` (default) | Read the text as typed input: a number, `TRUE`/`FALSE`, an error literal, or a formula if it starts with `=`; an empty string clears the cell; anything else, including date-like text, is text. |
| `"text"` | Store as text, even if it looks like a number (`"00123"`). |
| `"number"`, `"boolean"` | Store as that type. |
| `"date"`, `"time"`, `"datetime"` | ISO text, for example `"2026-11-10"`, `"13:30:00"`, `"2026-11-10T13:30:00"`. |
| `"formula"` | A formula. |
| `"error"` | An error literal such as `#N/A`. |
| `"null"` | An explicit `NULL` value. |

### Structured-table methods

| Method | Returns |
| --- | --- |
| `ctx.table_schema(table, phase="current")` | `{"id", "name", "columns": [{"id", "name", "type", "required", "unique"}]}`. With `phase="before"`, the table as it was before the current operation (`TABLE_NOT_FOUND` if it didn't exist). |
| `ctx.table_get(table, row_id, columns=None)` | `{"row_id": str, "values": {column_id: value}}`. `values` is `None` if the record doesn't exist. `columns` is an optional list of column **IDs**. |
| `ctx.table_set(table, row_id, values)` | Updates only the given fields; `values` is keyed by column name or ID. Returns `{"row_id": str}`. Fails with `RECORD_NOT_FOUND` if the record doesn't exist. |
| `ctx.table_insert(table, values)` | Inserts a record; omitted columns are `NULL`. Returns `{"row_id": str}` with the new record ID. |
| `ctx.table_delete(table, row_id)` | Deletes a record. Returns `None`. |

`table` is a table name (case-insensitive) or table ID. `row_id` is a record ID as decimal text, for example `"1"`. Values use the column type: `str` for text, `int` for integer, `float` for number, `bool` for boolean, and ISO text for date, time, and date-time.

### SQL inside a transaction

Use `ctx.sql(statement, params=None, *, parameters=None)` to query or change [structured tables](@root/guide/relational/sql-queries-and-views.html#changing-records-with-sql) in the current operation. Bind values by name. Pass `parameters` for explicit type declarations. A query returns `columns` and `rows` and fails if it exceeds 1,000 rows or 512 KiB. A change returns `summary` and optional `returning` data. Check `returning.truncated` for output beyond 200 rows or 256 KiB. Changes run immediately in the parent transaction and roll back with it.

For the Orders example, declare this macro with no arguments and an integer result. It changes order 3 and reads the new value before commit.

```python
def correct_order(ctx):
    result = ctx.sql("UPDATE Orders SET Amount = :amount WHERE OrderId = 3", {"amount": 130})
    check = ctx.sql("SELECT Amount FROM Orders WHERE OrderId = 3")
    if check["rows"] != [[130]]:
        raise ValueError("Order 3 was not updated")
    return result["summary"]["net_rows"]
```

Workbook code can import another module in the same workbook, for example `from pricing import total`. Built-in and standard library modules take precedence. Editing an imported module changes the code fingerprint and requires renewed approval.

### How references are resolved

| `ref` | Resolved as |
| --- | --- |
| Contains `!` | A sheet-qualified cell or range: `"Supplies!B3"`, `"Supplies!B2:B4"`, or `"'Bob''s Sheet'!B3"`. Quotes around the sheet name are optional; inside quotes, an apostrophe is doubled. The sheet can be a name (case-insensitive) or a sheet ID. |
| No `!` | **Only** a Workbook Name (case-insensitive) or a name ID. A workbook-scoped name is used first; otherwise a sheet-scoped name with that identifier. A bare address such as `"B3"` is not a name and fails with `REFERENCE_NOT_FOUND`. |
| `(sheet, row, col)` | `sheet` is a sheet name or ID; `row` (1 to 1,048,576) and `col` (1 to 16,384) are 1-based numbers. The `sheet` value in a change item is a sheet ID and works here. |

| Problem | Error code |
| --- | --- |
| No name, or no sheet, matches | `REFERENCE_NOT_FOUND` |
| The name holds an expression or formula, not a range; or the address is malformed | `REFERENCE_INVALID` |
| The name no longer refers to any cells | `NAME_BROKEN` |
| A single-cell method got a range | `REFERENCE_SHAPE` |
| The range has more than 4,096 cells | `REFERENCE_LIMIT` |

Address text in your code isn't updated when rows, columns, or sheets change. Workbook Names are, so prefer names for cells your code depends on.

### When a `ctx` call fails

A rejected `ctx` call fails the whole operation, **even if your code catches the exception**. Everything the operation changed rolls back. The error reports why:

- In a macro: `MACRO_CONTEXT`, with the underlying code in the error's `macro.context_code` (for example `REFERENCE_NOT_FOUND`).
- In a rule: `BINDING_FAILED`, with the underlying code in `binding.context_code`.
- In a service handler: `HOOK_FAILED`.

## Macros

A macro is a top-level `def` function in a workbook module, plus a **declaration** of its arguments and result. Its first parameter is `ctx`; the declared arguments follow as keyword arguments.

```python
def restock_pens(ctx, extra):
    quantity = ctx.value("PenQuantity") + extra
    ctx.set("PenQuantity", quantity)
    return ctx.value("Total")
```

### Declaration schema

This is the shape the SDK (`save_module()`), CLI (`code save`), and REST API accept. In the desktop, **Add declaration…** edits the same fields.

```json
{
  "name": "restock_pens",
  "parameters": [
    {"name": "extra", "type": "number", "nullable": false, "default": 1}
  ],
  "result": {"type": "number", "nullable": false}
}
```

| Field | Rules |
| --- | --- |
| `name` | The name of a top-level synchronous `def` in the module. ASCII letters, digits, and underscores, starting with a letter, at most 64 characters. Not a Python keyword; doesn't start with `__`. |
| `parameters` | Up to 32. Each `name` follows the same rules, is unique, and isn't `ctx`. |
| `type` | `text`, `integer`, `number`, `boolean`, `date`, `time`, or `datetime` (desktop: **Text**, **Integer**, **Number**, **Boolean**, **Date**, **Time**, **Date and time**). |
| `nullable` | Default `false`. When `true`, `None` is allowed (desktop: **May be empty**). |
| `default` | Optional. A value of the declared type, used when the caller omits the argument. |
| `result` | The type the function must return. |

Arguments arrive as Python values of the declared type: `str`, `int`, `float` (for `number`), `bool`, or ISO text for date and time types. The return value must match the result type.

A module holds up to 32 macro declarations. Module names follow the same identifier rules.

### Running a macro

A run needs the workbook's current code fingerprint, and the code must be approved for the service session. The run is one atomic operation: its cell and record edits (and any edits made by rules in response) commit together, and Undo reverts them as one step.

| Error code | HTTP | Cause |
| --- | --- | --- |
| `CODE_CHANGED` | 409 | The fingerprint you sent doesn't match the stored code. Read the code again. |
| `CODE_NOT_APPROVED` | 403 | The code isn't approved in this service session. |
| `MACRO_NOT_FOUND` | 404 | The module has no declaration with that name. |
| `MACRO_ARGUMENT` | 400 | An unknown or missing argument, a value of the wrong type, or arguments larger than 128 KiB. |
| `MACRO_FAILED` | 409 | The function raised an exception. The traceback is in `macro.traceback`. |
| `MACRO_CONTEXT` | 409 | A `ctx` call was rejected. See `macro.context_code`. |
| `MACRO_RESULT` | 409 | The return value doesn't match the declared result type, or isn't finite JSON. |
| `MACRO_TIMEOUT` | 409 | The run took longer than 2 seconds. |
| `MACRO_WORKER_FAILED` | 409 | The Python worker process exited or couldn't start. |

A receipt (success) or error (failure) includes a `macro` object: `module`, `name`, `fingerprint`, `execution` (`completed` or `failed`), `elapsed_ms`, `logs`, and, on failure, `traceback` and `context_code` where they apply. A successful receipt also has `macro_result`.

### Printed output

Anything a macro writes to standard output or standard error (for example with `print()`) is captured. The last 8 KiB is returned in `macro.logs`, on success and on failure. The desktop shows it on the **Output** tab.

## Event Rules (Bindings)

A rule attaches a module function to an event and a scope. The function has the signature `def name(ctx, changes)`.

| Event | Scope kinds | Desktop label |
| --- | --- | --- |
| `cell_change` | `range` (a sheet-qualified range), `name` (a range name), `sheet` (a whole sheet) | **cells change** |
| `table_change` | `table` (a structured table) | **table records change** |

A stored rule has `id`, `event`, `module_id`, `function`, `required`, and `scope`. `required` defaults to `true`. A workbook holds at most 16 rules (`BINDING_LIMIT`). Saving or deleting a rule changes the code fingerprint and clears Undo/Redo.

### Required and optional

| Situation | `required: true` (default) | `required: false` |
| --- | --- | --- |
| Code not approved in this session | Rejected: `BINDING_NOT_APPROVED` (403) | Skipped; listed in the receipt's `binding_notices` |
| The function isn't defined, or the module fails to load | Rejected: `BINDING_UNAVAILABLE` (409) | Skipped; listed in `binding_notices` |
| The function raises, or a `ctx` call is rejected | Rejected: `BINDING_FAILED` (409) | Rejected: `BINDING_FAILED` (409) |
| The round's worker exceeds 2 seconds | Rejected: `BINDING_TIMEOUT` (408) | Rejected: `BINDING_TIMEOUT` (408) |

A `binding_notices` entry is `{"binding_id", "function", "reason"}`, where `reason` is `BINDING_NOT_APPROVED` or `BINDING_UNAVAILABLE`. A skipped optional rule stays skipped for the rest of that operation. A rejection's `binding` object has `binding_id`, `module`, and `function`, and, where available, `traceback`, `logs` (the last 8 KiB of printed output), and `context_code`.

## Change Items

Rules and handlers receive `changes`, a list of change items.

**Cell change item** (`cell_change` rules, handler `on_change`):

| Key | Value |
| --- | --- |
| `sheet` | Sheet **ID** (a UUID string), not the sheet name. |
| `row`, `col` | 1-based coordinates. |
| `before`, `after` | `{"source": str, "kind": str, "style": dict}`, or `None` when the cell is blank. In the first round, `before` is the cell as it was before the operation; in later rounds, as it was at the end of the previous round. |
| `action` | The managed operation, for example `edit`, `macro_run`, `undo`, or `redo`. |

**Record change item** (`table_change` rules, handler `on_table_change`):

| Key | Value |
| --- | --- |
| `table` | Table ID. |
| `row_id` | Record ID (decimal text). |
| `before`, `after` | `{column_id: value}` for every column, or `None` (`before` is `None` for an insert, `after` is `None` for a delete). |
| `schema_changed` | `true` when the record was rewritten by a column change. |
| `operation_id`, `origin`, `action`, `round` | The operation ID, `"managed"`, the managed operation, and the 1-based round number. |

Items are sorted by sheet ID, row, and column, or by table ID and record ID. Each rule receives only the items inside its scope; a call is skipped when none are.

## Execution Order, Rounds, and Rollback

For each round, inside the operation's transaction:

1. Service handler `on_change`, with all cell changes.
2. Service handler `on_table_change`, with all record changes.
3. Workbook rules whose scope contains changes, one after another, in stored order. Stored order is sorted by rule ID, not by creation time. All rule calls in a round run in one worker process.

Changes made by `ctx` writes during a round become the next round's changes. The operation fails with `HOOK_RECURSION` if changes are still pending after 16 rounds. Cells rewritten only by a structural edit aren't reported to rules in the first round. Rules and handlers also run for Undo and Redo.

If any step fails, the operation and every generated edit roll back together, and the error's `outcome` is `rolled_back`.

## Structural Events (Service Handlers Only)

Structural events are delivered only to a service handler; workbook rules don't receive them. Each function is called twice per operation, first with `"phase": "before"` (before the change) and then with `"phase": "after"`. Raising in either call rejects the operation.

| Function | Actions | Event fields |
| --- | --- | --- |
| `on_structure(ctx, event)` | `sheet_add`, `sheet_rename`, `sheet_duplicate`, `sheet_reorder`, `sheet_delete`, `rows_insert`, `rows_delete`, `columns_insert`, `columns_delete`, `workbook_import`, `sheet_table_save`, `sheet_table_delete`, `auto_filter_set`, `auto_filter_clear`; `undo` and `redo` of such an edit, in the after phase only | `phase`, `action`, `arguments` (such as `sheet`, `name`, `start`, `count`, `order`), `before` and `after`: the sheet list `[{"id", "name", "position"}]` (`after` is `None` in the before phase). At most 256 sheets. |
| `on_table_structure(ctx, event)` | `table_create`, `table_drop`, `table_promote`, `table_schema`, `index_create`, `index_drop`, `relationship_create`, `relationship_drop`, `query_save`, `query_rename`, `query_delete`, `source_save`, `source_delete`, `view_save`, `view_delete` | `phase`, `action`, `origin`, `operation_id`, `arguments`, `object_before`, `object_after`, `before` and `after` (the list of table definitions). |
| `on_name_structure(ctx, event)` | `name_save`, `name_delete` | `phase`, `action`, `operation_id`, `before`, `after` (the name definition, or `None`). |
| `on_code_structure(ctx, event)` | `module_save`, `module_delete`, `binding_save`, `binding_delete` | `phase`, `action`, `operation_id`, `before`, `after` (the module or rule definition, or `None`). |

## Service Handler File Contract

A handler file is ordinary Python that defines some of these top-level functions:

```python
def on_change(ctx, changes): ...
def on_table_change(ctx, changes): ...
def on_structure(ctx, event): ...
def on_table_structure(ctx, event): ...
def on_name_structure(ctx, event): ...
def on_code_structure(ctx, event): ...
```

- **`on_change`** is called for every cell change. Define it if any managed operation can change cells; without it, those operations fail with `HOOK_FAILED`.
- **The other five are opt-in.** DataHorizon checks the file's source, without running it, for a top-level `def` with the exact name. If an operation needs a function the file doesn't define, it is rejected with `UNSUPPORTED_HOOK_SCOPE`. This check reads at most 1 MiB; a larger file is treated as defining none of them.
- Each call runs the whole file again in a new worker process, so module-level state doesn't carry over between calls.
- A failure or a call longer than 2 seconds rejects the operation with `HOOK_FAILED`. The error message includes the traceback and the last 8 KiB of printed output.
- Handlers don't need approval and run for every workbook the service opens.

| Client | How to load a handler |
| --- | --- |
| Desktop | Start the app with `--handler /absolute/path/rules.py`. The handler applies to the service the app starts. It doesn't apply when the app attaches to another service with `--connect`. |
| Standalone service | Pass `--handler PATH` to `launch.py` (see [Build & Launch](@root/quick-start/installation.html)). A relative path is resolved against the service's working directory. |
| CLI | `--handler PATH` before the workbook file. Ignored with `--url`, because the CLI then uses an existing service. |
| Python SDK | `LocalService(handler="rules.py")`, or `LocalService("rules.py")`. |

## Limits and Time Budgets

| Limit | Value | When exceeded |
| --- | --- | --- |
| Macro run, including starting its worker | 2 s | `MACRO_TIMEOUT` |
| One round of rule calls (one worker) | 2 s | `BINDING_TIMEOUT` (408) |
| One service handler call | 2 s | `HOOK_FAILED` |
| Worker watchdog | 2.5 s | The worker process exits on its own if the service hasn't stopped it. |
| Whole managed operation, all rounds included | 5 s for an ordinary operation | Timeout error; everything rolls back. |
| Change rounds per operation | 16 | `HOOK_RECURSION` |
| Rules per workbook | 16 | `BINDING_LIMIT` |
| Changed cells and record fields per operation, generated edits included | 10,000 | `LIMIT` |
| Records changed per operation | 10,000 | `LIMIT` |
| Before/after change images per operation | 8 MiB | `LIMIT` |
| One `ctx` request or reply between worker and service | 1 MiB | The call fails. |
| `ctx.values()` range | 4,096 cells | `REFERENCE_LIMIT` |
| Macro arguments (as JSON) | 128 KiB | `MACRO_ARGUMENT` |
| Printed output kept | Last 8 KiB | Older output is dropped. |
| Modules per workbook; declarations per module; parameters per declaration | 16; 32; 32 | `CODE_LIMIT` |
| Module source; module with declarations; all code | 128 KiB; 256 KiB; 2 MiB | `CODE_LIMIT` |

The time limits include starting a Python worker process, which typically takes a few hundred milliseconds.

## The Worker's Python Environment

- **Same interpreter as the service.** Macros, rules, and handlers run in Python worker processes started from the service's interpreter. Python 3.11 or newer is required.
  - Desktop: the bundled runtime if present, or the interpreter chosen when the app was built or found on `PATH`. Set `DATAHORIZON_PYTHON` to choose another (see [Build & Launch](@root/quick-start/installation.html)).
  - CLI and SDK (`LocalService`): the interpreter running the CLI or your script.
  - Standalone service: the interpreter you start `launch.py` with.
- **Isolated mode (`-I`).** The service and its workers ignore `PYTHONPATH` and other `PYTHON*` environment variables, and don't add your user site-packages directory to `sys.path`. The handler file's own directory isn't on `sys.path` either, so it can't import a module stored next to it.
- **Imports.** The standard library is always available. To use third-party packages, install them into the interpreter's own environment (for example, a virtual environment) and run DataHorizon with that interpreter.
- **Fresh process per run.** Each macro run, each round of rules, and each handler call starts a new worker and loads the code again. Nothing persists between runs except what you write to the workbook.
- **Environment variables.** Workers inherit the service's environment variables, except `DATAHORIZON_TOKEN`. Don't start DataHorizon with other secrets in its environment if workbook code shouldn't read them.
- **Programs your code starts.** If your code returns or raises its own exception, programs it started keep running. On macOS and Linux they also keep running after you stop DataHorizon, including with Ctrl+C or by closing its terminal, so stop them yourself when you no longer need them. If DataHorizon stops the worker, for example because it ran out of time, you canceled the operation, or a `ctx` call was rejected, or if the worker crashes, those programs are stopped too. The same happens when DataHorizon itself is killed during the run. A program that moves itself to another process group or session, or that you start with `CREATE_BREAKAWAY_FROM_JOB` on Windows, keeps running.
- **Not a sandbox.** Workers run with your account's access to files, other processes, and the network. Hiding the token and stopping programs don't change that, and a rollback can't undo effects outside the workbook.

Codes that reach a client are listed in [Error Codes](@root/reference/error-codes.html). Macro- and `ctx`-specific codes are described on this page. If a macro times out or the wrong interpreter starts, see [Troubleshooting](@root/guide/interop/troubleshooting.html).

## Data validation from the client SDK

Use a managed workbook client in an external Python program. This example adds a list and prints violations from each available page on Sheet1.

```python
book.set_validation([[2, 1, 10, 1]], "list", formula1="Open,Closed,Pending")
print(book.validation_choices(2, 1)["choices"])
cursor = None
while True:
    page = book.audit_validations("Sheet1", after=cursor)
    for item in page["violations"]:
        print(item["row"], item["col"], item["reason"])
    if not page["has_more"] or not page["next_cursor"]:
        if page["truncated_reason"]:
            print("Partial audit", page["truncated_reason"])
        break
    cursor = page["next_cursor"]
```

Use `book.validations("Sheet1")` to inspect rules and `book.delete_validation(r1=2, c1=1, r2=10, c2=1)` to clear the example. Restart the audit if workbook state changes. Handler edits made through the transaction context participate in validation with their parent operation.
