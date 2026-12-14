Use **Home → Conditional Formatting** or **Format → Conditional Formatting…** to highlight cells when a condition is true. Editing a value can change its appearance and the appearance of other cells. To restrict what people can enter, use [Data Validation](data-validation.html).

## Highlight values over 100

1. Type `5`, `50` and `500` into A1 through A3. Select A1:A3 and open **Conditional Formatting**.
2. Choose **New Rule**. Check that **Applies to** says `A1:A3`.
3. Choose **Cell value**, then **Greater than**. Enter `100` and use `#FFC7CE` for **Highlight color**. For dark red numbers, enter `#9C0006` under **Text** and check **Bold**.
4. Click **Save**. Only A3 turns pink. Change A2 to `101` to highlight it, then to `100` to bring back its original formatting.

To compare cells across columns, apply **Formula is true** to `C2:C50, E2:E50` and enter `=$A2>100`. The dollar sign holds column A fixed. Each row checks its own value in A. Use `=$A$2>100` to check A2 everywhere.

## Compare a group of values

Enter 1, 2 and 3 in B1:B3. Select them and add a **Color scale**. With the white-to-green preset, 1 is white and 3 is green. Changing B3 to 2 makes both 2s green. Other choices include data bars, icons, duplicates, top or bottom values, averages and dates. **Show cell value** controls whether a bar or icon shares the cell with its text.

## Manage competing rules

The manager lists rules in priority order. Choose **Current selection** to find rules that intersect the selected area. Choose **This sheet** to see the entire order. Select a rule to edit it. **Move Up** and **Move Down** change priority. The first matching rule wins for each style property. A lower rule can add bold to a higher rule's color. **Stop if true** prevents lower rules from applying.

**Delete** removes the selected rule everywhere. **Clear Selection** removes all rules from the selected cells and preserves coverage elsewhere. **Clear Contents** keeps the rules. Use **Undo** to reverse a change. Escape cancels a draft. On a read-only workbook you can inspect rules. Return to the sheet from a filtered list to edit rules.

## Automate a highlight

With an open Python SDK workbook named `book`, use one-based row and column numbers. Each area contains the first row, first column, last row and last column.

```python
receipt = book.set_conditional_format(
    [[1, 1, 3, 1]], "cellIs", operator="greaterThan", formula1="100",
    style={"background": "#ffc7ce", "bold": True})
rule_id = receipt["conditional_format"]["id"]
rules = book.conditional_formats("Sheet1")["rules"]
book.delete_conditional_format(id=rule_id)
```

The managed CLI provides `conditional-formats`, `conditional-format-set`, `conditional-format-reorder` and `conditional-format-delete`. Send mutation fields with `--json-stdin`. REST clients can list rules with `POST /v1/workbooks/{workbook}/conditional-formats` and submit edits to `/operations`.

## Limits and file exchange

The first saved rule upgrades the workbook to native version 16. Whole-workbook XLSX and ODS transfers preserve supported rules. Check the Conversion Report for changes, especially ODS bars, icons and stopping behavior. Selection exports omit rules. Native copy and formats paste carry rules. Pasting values preserves the destination rules.

A read can scan up to 10,000 target cells for uncached statistics, including blanks. Up to 32 rules may overlap at a cell. If the grid shows a calculation in progress, wait for the result. If a rule could not be evaluated, check the formula, narrow its range or reduce overlap. Narrowing a range also changes the group used for comparisons. See [Compatibility and Limits](@root/reference/compatibility-and-limits.html).
