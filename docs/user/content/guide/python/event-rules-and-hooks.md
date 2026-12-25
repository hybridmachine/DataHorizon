Event rules run your Python code whenever a managed edit changes cells or structured-table records in a scope you choose. A rule can reject the edit, or make further edits of its own. Rules run the same way for every managed client: the desktop app, the CLI, the Python SDK, and the REST API.

{{svg:python-approval-transaction|Approval, brokered worker execution, and atomic rollback for Python hooks}}

Rules run only for edits made through DataHorizon. Edits made with an external SQLite tool don't run them, and DataHorizon doesn't run them later for those edits. See [How DataHorizon Works](@root/quick-start/core-concepts.html) for the managed and direct access rules.

## Adding a Rule

A rule (also called a binding) attaches a top-level function in a workbook module to an event and a scope.

1. In the Python workspace, save a module that defines the function. A rule function takes `ctx` and a list of changes:

```python
def check_quantity(ctx, changes):
    for change in changes:
        if change["after"] is None:
            continue  # the cell was cleared
        value = ctx.value(change["sheet"], change["row"], change["col"])
        if isinstance(value, (int, float)) and value < 0:
            raise ValueError("Quantity cannot be negative")
```

2. Open the **Events** tab at the bottom of the workspace.
3. Choose the event: **cells change** or **table records change**.
4. Enter the scope after **in**, or click **Pick** and select it on the sheet:
   - For **cells change**: a Workbook Name (for example `Quantities`), a sheet-qualified range (`'Supplies'!B2:B4`), or a sheet name for the whole sheet. A name scope must be a range name, not an expression.
   - For **table records change**: a structured table name.
5. Choose the function after **calls**, set **Required** (see below), and click **Add rule**.
6. **Review & approve** the code again. Adding, changing, or removing a rule changes the code fingerprint, and it also clears the workbook's Undo history.

A workbook holds up to 16 rules. A range scope moves and resizes when rows or columns are inserted or deleted. If its cells are deleted, the rule is shown as **Broken: its cells no longer exist**; remove it and add it again.

### What a rule receives

Each rule call receives only the changes inside its scope.

When you cut and paste a named range, a rule attached to the name receives
changed inputs from both the original and new locations. An overlapping
cell appears once per round. The same applies to Undo and Redo. During the
call, `ctx.values("Quantities")` reads the resulting range. Subsequent
edits use that location alone. A rule attached to a literal address
stays at that address during Cut.

For **cells change**, each item is:

| Key | Value |
| --- | --- |
| `sheet` | The sheet's **ID** (a UUID), not its name. `ctx` calls accept it in place of a sheet name. |
| `row`, `col` | 1-based cell coordinates. |
| `before`, `after` | The stored input `{"source", "kind", "style"}`, or `None` when the cell is blank. |
| `action` | The operation that made the change, for example `edit`, `macro_run`, `undo`, or `redo`. |

For **table records change**, each item has `table` (the table ID), `row_id`, `before` and `after` (record values keyed by column ID, or `None` for an insert or delete), `schema_changed`, `operation_id`, `origin`, `action`, and `round`.

Rules also run for Undo and Redo. Check `action` if a rule should behave differently then.

## Required and Optional Rules

**Required** is on by default. The setting only matters when the rule can't run:

| Situation | Required rule | Optional rule |
| --- | --- | --- |
| The workbook's code isn't approved in this session | Edits in its scope are rejected: `BINDING_NOT_APPROVED` (HTTP 403). | Skipped. The receipt lists it in `binding_notices`. |
| The module no longer defines the function, or fails to load | Edits in its scope are rejected: `BINDING_UNAVAILABLE`. | Skipped, with a notice. |
| The function raises an exception, or a `ctx` call is rejected | The edit is rejected: `BINDING_FAILED`. | The edit is rejected: `BINDING_FAILED`. |
| The round of rule calls runs longer than 2 seconds | The edit is rejected: `BINDING_TIMEOUT` (HTTP 408). | The edit is rejected: `BINDING_TIMEOUT`. |

Once an optional rule runs, a failure rejects the edit exactly as for a required rule. When a rule rejects an edit, the edit and every edit made by rules roll back together. In the desktop app the rejection appears in the **Issues** dock, and the cell input you typed is kept so you can correct it. The error's `binding` object names the rule (`binding_id`, `module`, `function`). When the function raised, it also includes the traceback and the last 8 KiB of the rule's printed output.

When unapproved required rules block a workbook, the desktop shows **This workbook has rules that are not approved.** Approve the code in the Python workspace to edit those cells.

## Execution Order and Rounds

When a managed operation changes cells or records, DataHorizon runs handlers in rounds, inside the operation's transaction:

1. An external service handler's `on_change` (cell changes), if a [service handler](#service-level-handlers-handler) is active.
2. The service handler's `on_table_change` (record changes).
3. The workbook's rules, each called with the changes in its scope. Rules run one after another in a fixed order (sorted by rule ID), not in the order you added them, and cell and table rules are interleaved. Don't make one rule depend on another running first.

Edits that handlers make with `ctx.set` or `ctx.table_*` start the next round, which reports only those new changes. After 16 rounds that still produce changes, the operation fails with `HOOK_RECURSION`.

Cells changed only because a structural edit moved or rewrote them (for example, references adjusted after rows are inserted) aren't reported to rules.

All rule calls in a round share one Python worker process, which gets 2 seconds. The whole operation, including all rounds, must also finish within the operation's time budget (5 seconds for an ordinary edit). For every limit, see the [Python API reference](@root/reference/python-api.html).

## Managing Rules From the CLI

This example uses the Supplies workbook from [Python Workspace & Macros](@root/guide/python/python-workspace.html). Run it from the repository root. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

<!-- doc-test: group=rules-cli -->
```sh
PYTHONPATH=service python3 examples/supplies_workspace.py create Supplies.dhwb

PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb bindings read

# Add an optional rule on the unit prices. Saving a rule needs the current code fingerprint.
FINGERPRINT=$(PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb code read \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["fingerprint"])')
printf '{"event":"cell_change","scope":{"kind":"range","reference":"Supplies!C2:C4"},"module":"supplies","function":"check_quantity","required":false,"fingerprint":"%s"}' "$FINGERPRINT" \
  | PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb bindings save
```

Scopes are `{"kind": "range", "reference": …}`, `{"kind": "name", "name": …}`, or `{"kind": "sheet", "sheet": …}` for `cell_change`, and `{"kind": "table", "table": …}` for `table_change`. Delete a rule with `bindings delete BINDING_ID --fingerprint SHA256`. The SDK equivalents are `book.save_binding(...)` and `book.delete_binding(...)`.

## Service-Level Handlers (`--handler`)

A service handler is a trusted Python file that the person starting the service activates with `--handler`. It applies to every workbook that service opens. It isn't stored in any workbook and doesn't need approval. Nothing inside a `.dhwb` file, CSV file, or request can activate one.

The handler file defines top-level functions:

| Function | Called for |
| --- | --- |
| `on_change(ctx, changes)` | Cell changes. Each item has the same shape a **cells change** rule receives. Define it whenever cells can change. |
| `on_table_change(ctx, changes)` | Structured-table record changes. |
| `on_structure(ctx, event)` | Sheet and row/column structure: sheets added, renamed, duplicated, reordered, or deleted; rows or columns inserted or deleted; whole-workbook import; Excel sheet tables and AutoFilters. |
| `on_table_structure(ctx, event)` | Structured tables, indexes, relationships, saved query definitions, sheet sources, and saved views created, changed, or removed. A view that DataHorizon updates because of another edit raises no event of its own. |
| `on_name_structure(ctx, event)` | Workbook Names saved or deleted. |
| `on_code_structure(ctx, event)` | Workbook modules and rules saved or deleted. |

Each function is opt-in. While a handler is active, an operation in one of these categories is rejected with `UNSUPPORTED_HOOK_SCOPE` if the file doesn't define the matching function, so table, structure, name, and code changes can't bypass a handler that hasn't been written for them. A handler that raises an exception or runs longer than 2 seconds fails the operation with `HOOK_FAILED`, and everything rolls back.

| Where | How to activate |
| --- | --- |
| Desktop | Start the app with `--handler /absolute/path/rules.py`. It applies to the service the app starts, not to a service attached with `--connect`. |
| Standalone service | `python3 -I -B -X utf8 "$PWD/service/datahorizon/launch.py" --handler /absolute/path/rules.py` |
| CLI | `--handler rules.py` before the file name. It has no effect with `--url`. |
| Python SDK | `LocalService(handler="rules.py")` |

### Example

The repository's `examples/automation_rules.py` handler rejects a negative `Value` in a `Measurements` table and writes `Validated` into `Sheet1!B1`. First, `examples/python_automation.py create` builds a workbook with that table and a `MeasurementsCode` module. Its JSON output includes the `activation_key` and `fingerprint` needed to approve and run the module's `adjust` macro:

<!-- doc-test: group=handler-cli -->
```sh
PYTHONPATH=service python3 examples/python_automation.py create automation.dhwb > automation.json

KEY=$(python3 -c 'import json; print(json.load(open("automation.json"))["activation_key"])')
FINGERPRINT=$(python3 -c 'import json; print(json.load(open("automation.json"))["fingerprint"])')

# Add 3 to record 1 (10 -> 13). The handler accepts it and writes "Validated" to B1.
printf '{"delta":3}' | PYTHONPATH=service python3 -m datahorizon.cli \
  --handler examples/automation_rules.py --approve-code "$KEY" \
  automation.dhwb macro MeasurementsCode adjust --fingerprint "$FINGERPRINT"
```

A change that the handler rejects rolls back with `HOOK_FAILED` (exit code 1):

<!-- doc-test: group=handler-cli expect=1 expect-code=HOOK_FAILED -->
```sh
KEY=$(python3 -c 'import json; print(json.load(open("automation.json"))["activation_key"])')
FINGERPRINT=$(python3 -c 'import json; print(json.load(open("automation.json"))["fingerprint"])')
printf '{"delta":-100}' | PYTHONPATH=service python3 -m datahorizon.cli \
  --handler examples/automation_rules.py --approve-code "$KEY" \
  automation.dhwb macro MeasurementsCode adjust --fingerprint "$FINGERPRINT"
```

The [Python API reference](@root/reference/python-api.html) lists each event's fields and the Python environment handlers run in.

## Safety

- **Not a sandbox.** Rules, macros, and handlers run as separate Python processes with your account's access. The worker process provides transactions and time limits, not isolation. Only approve code you trust.
- **External side effects can't be rolled back.** A rolled-back edit doesn't undo an email sent, a file written, or an HTTP call made by a rule. Keep rules to workbook data.
