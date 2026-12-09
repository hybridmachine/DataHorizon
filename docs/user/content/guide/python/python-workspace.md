DataHorizon embeds **Python 3** directly inside workbooks for macros and event-driven automation—filling the role VBA or Apps Script plays in other spreadsheets, while keeping stored code completely inert until you explicitly review and approve its cryptographic fingerprint.

![Side-by-side Python Workspace showing module source, macro declaration, and approval status](@root/assets/img/python-workspace.png)

## Opening the Python Workspace

Choose **Tools → Python workspace** (or click **Python Workspace** on the **Python** Command Band tab). The workspace opens as a separate top-level window you can place side-by-side with your sheet while sharing the exact same REST session, Undo history, and workbook state.

| Region | Purpose |
| --- | --- |
| **Toolbar** | Save, Review & approve, Declaration, Names, Pick from sheet |
| **Modules list** | Create (`New module…`), rename, delete, or discard drafts across workbook modules (up to 16 modules) |
| **Code editor** | Line numbers, Python syntax highlighting, find, 4-space Tab, and targeted completion after `ctx.` or workbook names inside quotes |
| **Side panel** | Typed macro declarations for the active module, or the **Names** panel |
| **Bottom tabs** | **Run** (interactive argument form), **Output** (result, logs, tracebacks), and **Events** (bound edit rules) |
| **Status bar** | Draft/Saved state on the left; Session approval status on the right |

## Writing a Module & Declaring a Macro

1. Click **New module…** and name it (for example `supplies`).
2. Write a top-level Python function whose first parameter is the transaction-aware context `ctx`:

```python
def restock_pens(ctx, extra):
    quantity = ctx.value("PenQuantity") + extra
    if quantity < 0:
        raise ValueError("Below zero")
    ctx.set("PenQuantity", quantity)
    return ctx.value("Total")
```

3. Click **Add declaration…** in the side panel to register `restock_pens` as a macro: specify each argument's name and scalar type (`Text`, `Integer`, `Number`, `Boolean`, `Date`, `Time`, or `Date and time`), optional nullability/default, and the return type. If the function doesn't exist yet, DataHorizon inserts a matching stub.
4. Click **Save** to store the module and declarations in the `.dhwb` workbook.

> [!NOTE]
> Saving a module stores it as inert text in SQLite—the editor never imports or executes your code while you type or save.

## The Transaction-Aware `ctx` API

Inside any macro or event handler, `ctx` operates directly in the parent SQLite transaction (never via loopback REST calls), so reads immediately see your macro's own earlier writes:

| Method | Behavior |
| --- | --- |
| `ctx.value(ref)` | Returns the calculated value of a single cell (`"Supplies!B3"`, `"'Bob''s Sheet'!B3"`, or a Workbook Name like `"Total"`). |
| `ctx.get(ref)` | Returns the stored cell record (`source`, `kind`, `style`) or `None`. |
| `ctx.set(ref, source)` | Writes one cell (`text`, `int`, `float`, or `bool`). |
| `ctx.values(ref)` | Returns a 2D list of rows of calculated values for a rectangle (`None` for blank cells; up to 4,096 cells). |
| `ctx.table_schema(table, phase='current')` | Inspects a structured table's schema (`'current'` by default, or `'before'` inside schema-change hooks). |
| `ctx.table_get / table_set / table_insert / table_delete` | Reads and mutates structured SQLite table records inside the same parent transaction. |

> [!TIP]
> **Prefer Workbook Names over raw A1 strings in Python:** Address strings like `"'Supplies'!B3"` inside Python source are **not** rewritten when rows or columns move. Define a **Workbook Name** (such as `PenQuantity` or `Total`) so your code tracks structural shifts automatically!

## Pick From Sheet & Workbook Names

- **Pick from sheet:** Place your cursor inside the Python editor and click **Pick from sheet**. Both windows show an amber banner (`Picking a reference for Python · Esc to cancel`). Click any cell or drag any range on the sheet to insert its quoted address—or its matching **Workbook Name** automatically if one matches that exact rectangle.
- **Workbook Names:** Open the **Names** panel (or **Formulas → Name Manager**) to define, rename, or delete up to 1,024 workbook- or sheet-scoped names pointing to cells, ranges, expressions, or callable `LAMBDA` formulas. Defined names resolve in **worksheet formulas**, Python `ctx.*`, event binding scopes, and the grid Address Box.

## Review & Approve, Then Run

Before a macro or event binding can execute in a session:

1. Click **Review & approve** on the workspace toolbar.
2. Inspect the exact workbook modules, bindings, and cryptographic **activation key** (`<workbook-UUID>:<SHA256>`).
3. Click **Approve for this session**. Approval is sent over a private owner channel to your owned local service—**never saved inside the `.dhwb` file**.
4. Switch to the **Run** tab, choose `restock_pens`, enter `extra = 2`, and click **Run**.
5. Check the **Output** tab for the return value, bounded `print()` logs, or tracebacks. Press <kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd> in the main window to Undo the entire macro atomically!

Try the complete Supplies workspace example from the terminal:

```sh
PYTHONPATH=service python3 examples/supplies_workspace.py create /tmp/Supplies.dhwb
PYTHONPATH=service python3 examples/supplies_workspace.py exercise /tmp/Supplies.dhwb
```
