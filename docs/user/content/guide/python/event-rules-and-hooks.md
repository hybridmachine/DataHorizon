Event rules let your workbook enforce custom invariants, compute derived fields across cells and structured tables, or guard structural changes consistently across **every managed client** (Desktop GUI, CLI, Python SDK, and REST).

{{svg:python-approval-transaction|Approval, brokered worker execution, and atomic rollback for Python hooks}}

## Binding Workbook Rules (Events Tab)

In the **Python Workspace**, open the bottom **Events** tab to attach a Python function from any workbook module to a scope:

```python
def check_quantity(ctx, changes):
    for change in changes:
        if change["after"] is None:
            continue
        val = ctx.value(change["sheet"], change["row"], change["col"])
        if isinstance(val, (int, float)) and val < 0:
            raise ValueError("Quantity cannot be negative")
```

- **Target scope:** Bind to a specific cell, range, sheet, or **Workbook Name** (for example `Supplies!B2:B4`).
- **Required rules:** Mark a binding as **Required** when edits must fail visibly if code is unapproved or if the handler raises an error. DataHorizon **never** silently falls back to bypassing a required handler.
- **Same approval contract:** Editing an event binding changes the workbook's code fingerprint and requires a fresh **Review & approve**.

## Execution Order, Rounds & Atomic Rollback

When a managed operation commits cell or table edits:

1. **Same parent transaction:** Event handlers run in a spawned brokered Python worker connected to the parent SQLite transaction.
2. **Cell then table order:** Within each execution round, cell-change handlers run first and table-change handlers (`on_table_change`) run second.
3. **Generated edits:** A handler can call `ctx.set(...)` or `ctx.table_set(...)` to produce derived edits. Those generated edits trigger subsequent rounds up to the engine's recursion/round limit.
4. **All-or-nothing rollback:** If any required handler fails, raises an exception, times out, hits the recursion limit, or fails to load, **the entire parent edit and every generated edit roll back atomically**. In the Desktop GUI, the rejection appears in the **Issues** dock and your rejected cell draft is restored in the formula bar for correction.
5. **Structural hooks:** Table creations, schema rebuilds, and drops invoke `on_table_structure`; code edits invoke `on_code_structure` when an external service handler is configured.

## Service-Level Handlers (`--handler`)

For trusted automation enforced at the service level (outside any individual workbook's stored modules), start the desktop, service, CLI, or SDK with `--handler path/to/rules.py`:

```sh
PYTHONPATH=service python3 -m datahorizon.cli \
  --handler examples/automation_rules.py \
  --approve-code '<workbook-UUID>:<SHA256>' \
  /tmp/Automation.dhwb macro MeasurementsCode adjust --fingerprint '<SHA256>' <<< '{"delta":3}'
```

- Nothing inside a `.dhwb` file or CSV can activate `--handler`—only the operator launching the service can supply it.
- To opt into structured table events, an external handler implements `on_table_change(ctx, changes)` and `on_table_structure(ctx, event)`. A sheet-only handler refuses table mutations until it explicitly opts in so table writes never silently bypass validation.

## Direct SQLite Edits Never Replay Handlers

> [!IMPORTANT]
> If an external SQLite tool edits a `.dhwb` file directly, DataHorizon's Python hooks do **not** run during that edit and are **never replayed retrospectively** when DataHorizon later opens or refreshes the workbook. Refreshing updates stored data and recalculates stale formulas only.

## Execution Limits & Safety Boundaries

- **Limits per workbook:** Up to 16 modules, 32 macros per module, 32 parameters per macro; 128 KiB per module source, 256 KiB per serialized module, 2 MiB total code metadata.
- **Not a security sandbox:** Brokered workers provide transactional containment and timeouts, not OS isolation. Only approve trusted code.
- **Avoid external side effects:** Do not send emails, charge cards, or call mutating external HTTP APIs inside transactional rules—a SQLite rollback cannot undo external side effects.
