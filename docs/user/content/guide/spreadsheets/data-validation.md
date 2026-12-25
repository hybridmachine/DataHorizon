Use a validation rule to offer a list, explain what to enter or check an edit before it is saved. Rules also apply to empty cells in the selected range.

## Create a list

1. Select A2 through A10. Choose **Data → Data Validation…**.
2. On **Settings**, set **Allow** to **List**. Enter `Open,Closed,Pending` as the source. Keep **In-cell dropdown** checked.
3. On **Input Message**, turn on the message and enter `Choose a status`. On **Error Alert**, choose **Stop** and enter `Choose a value from the list`. Select **OK**.
4. Select A2. Use the arrow or press <kbd>Alt+Down</kbd> (<kbd>⌥↓</kbd> on macOS). Pick **Open**. Try typing `Other`. The edit fails and the saved value stays **Open**.

For a list that changes over time, enter a formula such as `=Lists!$A$1:$A$10` or a defined name such as `=Statuses`. Use a range when an individual choice includes a comma. A list can evaluate up to 10,000 candidates. The desktop menu shows at most 1,000.

## Check numbers, dates and formulas

For B2 through B10, choose **Whole number**, **Between**, minimum `0` and maximum `100`. Both endpoints pass. A value of `101` fails. Clear **Ignore blank** to flag missing entries during audit. Explicit Clear Contents still works.

Other choices include decimal, date, time, text length and custom formula. Use ISO values such as `2026-12-12` and `12:30:00`. **Any value** lets you display a prompt without restricting the input.

To require C2 to exceed B2, select C2 through C10 and use **Custom** with `=C2>B2`. At C3 the test compares C3 to B3. Use `$B$2` for a fixed reference. Changes to B3 can make an existing C3 invalid. Run an audit to find it.

## Choose what happens on failure

- **Stop** rolls back the entire edit, including other cells in a paste and changes made by transactional Python handlers.
- **Warning** commits the change. The banner offers Undo while the same operation is current.
- **Information** commits the change and displays a notice.

Turning off custom alerts hides your title and message. The selected enforcement style still applies.

## Find and correct existing values

Adding a rule leaves existing values in place. If you delete a row, column or sheet with such a value and Undo brings it back, the value comes back too. For example, enter `150` before setting the 0–100 rule. Choose **Data → Circle Invalid Data** to mark the cell, then correct it to `80`. The marks refresh after edits. A partial audit can show up to 1,000 invalid cells. Use a narrower audit from the SDK for large ranges. **Data → Clear Validation Circles** hides the marks and keeps the rules.

To remove a rule from part of its range, select that part, open **Data Validation…** and click **Clear All**. The cell values survive. When a selection contains different rules, check the active cell's settings before applying them across the selection. Read-only workbooks allow inspection.

## Copy and exchange files

Full native copy and paste carries rules for the copied rectangle. It can replace rules in the destination, including when the copied cells have no rules. Paste values to keep the destination rules. Formula-based rules require the same workbook for native clipboard transfer.

Choose whole-workbook XLSX or ODS transfer to keep supported rules. Selection transfer reports omitted rules and checks pasted inputs against the destination rules. Read the Conversion Report for changes, including unsupported conditions, sorted dropdowns, macro alerts and overlapping ODS rules. External SQLite edits bypass validation. Refresh stored data and audit to check those values.

Saving the first rule upgrades a writable native workbook to format 15. Older builds may be unable to open it. Keep a copy if you need to use an older build.
