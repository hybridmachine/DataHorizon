Python 3 fills the role that macros play in other spreadsheet applications. A workbook can store Python modules, typed macros, and event rules. Stored code is inert: DataHorizon never runs it until you review it and approve its exact fingerprint for the current session.

![Side-by-side Python Workspace showing module source, macro declaration, and approval status](@root/assets/img/python-workspace.png)

## Opening the Python Workspace

Choose **Tools → Python workspace**, or click **Python workspace** on the **Python** Command Band tab. The workspace opens as a separate window that you can place beside the sheet. Both windows work on the same open workbook and share its Undo history.

| Region | Contents |
| --- | --- |
| **Toolbar** | **Save**, **Review & approve**, **Declaration**, **Names**, **Pick from sheet**, **Find…** |
| **Modules** list | **New module…**, **Rename module…**, **Delete module…**, **Discard draft…**. A workbook holds up to 16 modules. |
| **Code editor** | The selected module's source, with line numbers and Python syntax highlighting. |
| **Side panel** | The module's **Macros** (**Add declaration…**, **Remove declaration**), or the workbook's names when **Names** is selected. |
| **Bottom tabs** | **Run** (choose a macro and enter its arguments), **Output** (result, log, and traceback), and **Events** (rules bound to edits; see [Event Rules & Service Handlers](@root/guide/python/event-rules-and-hooks.html)). |
| **Status bar** | Draft or saved state on the left; **Approved for this session** or **Not approved to run** on the right. |

## Walkthrough: A Restock Macro for the Supplies Workbook

This walkthrough uses the **Supplies** sheet from [First Workbook in 10 Minutes](@root/quick-start/first-workbook.html): the Pen quantity is in `B3` and the total is in `D6`.

### 1. Name the cells the macro uses

Python code refers to cells by text. Address text such as `"Supplies!B3"` inside your code is **not** updated when rows, columns, or sheets change, but a **Workbook Name** is. Define names first:

1. On the **Supplies** sheet, select `B3`.
2. In the Python workspace, click **Names** on the toolbar, then **New name from selection…**. Enter `PenQuantity`.
3. Select `D6` and create the name `Total` the same way.

You can also manage names with **Data → Name manager…**. A workbook can hold up to 1,024 names, scoped to the workbook or to one sheet. Names resolve in worksheet formulas, Python `ctx` calls, event rule scopes, and the address box.

### 2. Write the module

Click **New module…** and name it `supplies`. Write a top-level function whose first parameter is `ctx`, the transaction context:

```python
def restock_pens(ctx, extra):
    quantity = ctx.value("PenQuantity") + extra
    if quantity < 0:
        raise ValueError("Below zero")
    ctx.set("PenQuantity", quantity)
    return ctx.value("Total")
```

### 3. Declare the macro

In the side panel, click **Add declaration…**. Enter the **Function** (`restock_pens`), add an argument `extra` with type **Number**, and set the **Result type** to **Number**. Argument and result types are **Text**, **Integer**, **Number**, **Boolean**, **Date**, **Time**, and **Date and time**. **May be empty** allows an empty (`None`) value, and an argument can have a **Default**. If the module has no function with the declared name, DataHorizon adds a stub at the end of the source.

### 4. Save

Click **Save**. The module and its declarations are stored in the workbook as text; nothing is imported or run. Saving code clears the workbook's Undo history, and DataHorizon asks before it does.

### 5. Review and approve

1. Click **Review & approve**.
2. Read the modules and rules shown, and the **activation key**: the workbook ID and the SHA-256 fingerprint of its code and rules, in the form `<workbook-UUID>:<SHA256>`.
3. Click **Approve for this session**.

Approval lasts for the current service session only and is never saved in the `.dhwb` file. Anyone who opens the workbook, including you in a later session, reviews and approves it again. Changing a module or a rule changes the fingerprint, so the code needs a new approval.

Approved code runs with your own account's access to files and the network. It is not sandboxed, and Undo can't reverse effects outside the workbook. Approve only code you trust.

> [!WARNING]
> **Known issue on Windows:** approval sent to the service through its private owner channel currently makes macros fail with `MACRO_TIMEOUT` when run from the SDK (`LocalService(owner_channel=True)`). Desktop **Review & approve** uses the same channel and may be affected. As a workaround, start the service or CLI with `--approve-code <activation-key>`, as in the terminal example below. See [Troubleshooting](@root/guide/interop/troubleshooting.html).

### 6. Run

1. Open the **Run** tab, choose `restock_pens`, enter `2` for `extra`, and click **Run**.
2. The **Output** tab shows the result (`Committed · returned 20.5 · 1 cells changed` for the sample data), anything the macro printed, and a traceback if it failed. Double-click a traceback line, or press <kbd>Return</kbd> on it, to show that line in the editor.
3. In the workbook window, Undo (<kbd>⌘Z</kbd> / <kbd>Ctrl+Z</kbd>) reverts all of the macro's cell edits as one step.

A macro runs as one atomic operation. If it raises an exception, any of its `ctx` calls is rejected, or it runs longer than 2 seconds, every edit it made is rolled back. Only the last 8 KiB of printed output is kept.

## The `ctx` API

Macros and event rules receive `ctx`. Its calls run inside the operation's own SQLite transaction, so a read sees the macro's earlier writes.

| Call | Returns |
| --- | --- |
| `ctx.value(ref)` or `ctx.value(sheet, row, col)` | The calculated value of one cell: a number (as `float`), text, `True`/`False`, ISO date/time text, or `None` for a blank cell. Reading a cell whose value is an error, such as `#DIV/0!`, fails the call. |
| `ctx.get(ref)` or `ctx.get(sheet, row, col)` | The stored input `{"source", "kind", "style"}`, or `None` for a blank cell. |
| `ctx.values(ref)` | A list of rows of calculated values for a range of up to 4,096 cells. |
| `ctx.set(ref, source, kind="auto")` or `ctx.set(sheet, row, col, source, kind="auto")` | Writes one cell from `str`, `int`, `float`, or `bool`. Returns `None`. |
| `ctx.table_schema(table, phase="current")` | A structured table's `id`, `name`, and `columns`. |
| `ctx.table_get(table, row_id, columns=None)` | `{"row_id", "values"}`, with values keyed by column ID. |
| `ctx.table_set(table, row_id, values)` | Updates the given fields of one record. Returns `{"row_id"}`. |
| `ctx.table_insert(table, values)` | Inserts a record. Returns `{"row_id"}`. |
| `ctx.table_delete(table, row_id)` | Deletes a record. Returns `None`. |

> [!IMPORTANT]
> **A reference without `!` is looked up only as a Workbook Name.** `ctx.value("B3")` fails, and the macro reports `MACRO_CONTEXT` with `context_code` `REFERENCE_NOT_FOUND`. Write `ctx.value("Supplies!B3")`, use the `(sheet, row, col)` form, or define a name. Names that hold an expression or formula (rather than a range) are rejected.

If a `ctx` call is rejected, the whole operation fails, even if your code catches the exception. For every argument form, return shape, and limit, see the [Python API reference](@root/reference/python-api.html).

## Pick From Sheet

Put the cursor in the code editor and click **Pick from sheet**. In the workbook window, a banner reads **Picking a cell or range reference for Python · Click or drag cells · Esc to cancel**, and the status bar reads `Picking a reference for Python · Esc to cancel`. Click a cell or drag a range to insert its sheet-qualified address at the cursor. If a Workbook Name covers exactly that cell or range, the name is inserted instead. Picking stays on for more clicks until you press <kbd>Esc</kbd>, click **Cancel** on the banner, or click **Pick from sheet** again.

In the **Names** panel, double-click a name to insert it into the code.

## Try It From the Terminal

The repository includes the complete Supplies example: the sheet, the three names (`PenQuantity`, `Quantities` = `Supplies!B2:B4`, and `Total`), the `supplies` module, and an event rule. Run these commands from the repository root. On Windows, see [Build & Launch](@root/quick-start/installation.html) for PowerShell and Git Bash setup.

<!-- doc-test: group=supplies-cli -->
```sh
# Create the workbook. The JSON output includes "activation_key" and "approved": false.
PYTHONPATH=service python3 examples/supplies_workspace.py create Supplies.dhwb

# Inspect the names, the stored code, and the rules
PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb names read
PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb code read
PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb bindings read

# After reviewing the code, approve its activation key for one CLI run and call the macro
KEY=$(PYTHONPATH=service python3 -m datahorizon.cli Supplies.dhwb code read \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["activation_key"])')
printf '{"extra":2}' | PYTHONPATH=service python3 -m datahorizon.cli --approve-code "$KEY" \
  Supplies.dhwb macro supplies restock_pens --fingerprint "${KEY#*:}"
```

The `exercise` action approves the code over the owner channel, runs the macro, undoes it, and shows a rejected macro run and a rejected edit. It prints a JSON report:

<!-- doc-test: group=supplies-cli skip-os=windows reason="Owner-channel approval times out with MACRO_TIMEOUT on Windows (known issue)" -->
```sh
PYTHONPATH=service python3 examples/supplies_workspace.py exercise Supplies.dhwb
```

| Command | Purpose |
| --- | --- |
| `code read [MODULE]` | Show modules, macro declarations, rules, the fingerprint, the activation key, and whether the code is approved. |
| `code save [MODULE]` | Save a module from JSON on standard input (`name`, `source`, `macros`, `fingerprint`). |
| `code delete MODULE --fingerprint SHA256` | Delete a module. |
| `names read` / `names save --name NAME --reference REF` / `names delete NAME_ID` | List, create or update, and delete Workbook Names. |
| `bindings read\|save\|delete` | Manage event rules; see [Event Rules & Service Handlers](@root/guide/python/event-rules-and-hooks.html). |
| `macro MODULE NAME --fingerprint SHA256` | Run an approved macro with JSON arguments on standard input. Approve with `--approve-code KEY` before the file name. |

Changing code requires the current fingerprint, so a script can't overwrite code that changed after it last read it (`CODE_CHANGED`).
