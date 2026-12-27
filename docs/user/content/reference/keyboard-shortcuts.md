Keyboard shortcuts in the DataHorizon desktop app on macOS, Windows, and Linux.

Many shortcuts are Qt *standard keys*, which Qt maps to each platform's convention. On Linux the mapping depends on the desktop environment: where GNOME and KDE Plasma differ, both are shown. On macOS, <kbd>⌘</kbd> is Command, <kbd>⌥</kbd> is Option, <kbd>⇧</kbd> is Shift, and <kbd>⌃</kbd> is Control. A dash (—) means there is no shortcut; use the menu item.

Where DataHorizon and Microsoft Excel have the same command, the keys are the same on each platform. [Differences from Excel](#differences-from-excel) lists what is different or missing.

## File and Application

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| New workbook | <kbd>⌘N</kbd> | <kbd>Ctrl+N</kbd> | <kbd>Ctrl+N</kbd> |
| Open… | <kbd>⌘O</kbd> | <kbd>Ctrl+O</kbd> | <kbd>Ctrl+O</kbd> |
| Save (on an untitled workbook, asks for a file name) | <kbd>⌘S</kbd> | <kbd>Ctrl+S</kbd> | <kbd>Ctrl+S</kbd> |
| Save a copy… | <kbd>⇧⌘S</kbd> | <kbd>Ctrl+Shift+S</kbd> or <kbd>F12</kbd> | <kbd>Ctrl+Shift+S</kbd> or <kbd>F12</kbd> |
| Close | <kbd>⌘W</kbd> | <kbd>Ctrl+W</kbd> or <kbd>Ctrl+F4</kbd> | <kbd>Ctrl+W</kbd> |
| Settings… (DataHorizon Settings) | <kbd>⌘,</kbd> | — | — (some desktop themes may add one) |
| Quick command palette… | <kbd>⇧⌘P</kbd> | <kbd>Ctrl+Shift+P</kbd> or <kbd>Alt+Q</kbd> | <kbd>Ctrl+Shift+P</kbd> or <kbd>Alt+Q</kbd> |
| Function helper | <kbd>⇧⌘A</kbd> | <kbd>Ctrl+Shift+A</kbd> | <kbd>Ctrl+Shift+A</kbd> |
| Formula functions… | <kbd>⇧F3</kbd> | <kbd>Shift+F3</kbd> | <kbd>Shift+F3</kbd> |
| Python workspace | <kbd>⌥F11</kbd> or <kbd>⌥F8</kbd> | <kbd>Alt+F11</kbd> or <kbd>Alt+F8</kbd> | <kbd>Alt+F11</kbd> or <kbd>Alt+F8</kbd> |
| Cycle Command Band density | <kbd>⇧⌘R</kbd> or <kbd>⌥⌘R</kbd> | <kbd>Ctrl+Shift+R</kbd> or <kbd>Ctrl+F1</kbd> | <kbd>Ctrl+Shift+R</kbd> or <kbd>Ctrl+F1</kbd> |
| Read current cell… | <kbd>⇧⌘I</kbd> | <kbd>Ctrl+Shift+I</kbd> | <kbd>Ctrl+Shift+I</kbd> |

## Editing

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Enter a [fixed array](@root/guide/spreadsheets/formulas-and-calculation.html#fixed-arrays) in the selected range | <kbd>⇧⌘Return</kbd> | <kbd>Ctrl+Shift+Enter</kbd> | <kbd>Ctrl+Shift+Enter</kbd> |
| Open the active cell’s validation list | <kbd>⌥↓</kbd> | <kbd>Alt+Down</kbd> | <kbd>Alt+Down</kbd> |
| Undo | <kbd>⌘Z</kbd> | <kbd>Ctrl+Z</kbd> (also <kbd>Alt+Backspace</kbd>) | <kbd>Ctrl+Z</kbd> |
| Redo | <kbd>⇧⌘Z</kbd> or <kbd>⌘Y</kbd> | <kbd>Ctrl+Y</kbd> or <kbd>Ctrl+Shift+Z</kbd> | <kbd>Ctrl+Y</kbd> or <kbd>Ctrl+Shift+Z</kbd> |
| Cut (moves cells and updates formulas that refer to them) | <kbd>⌘X</kbd> | <kbd>Ctrl+X</kbd> | <kbd>Ctrl+X</kbd> |
| Copy | <kbd>⌘C</kbd> | <kbd>Ctrl+C</kbd> | <kbd>Ctrl+C</kbd> |
| Paste | <kbd>⌘V</kbd> | <kbd>Ctrl+V</kbd> | <kbd>Ctrl+V</kbd> |
| Paste values only | <kbd>⇧⌘V</kbd> | <kbd>Ctrl+Shift+V</kbd> | <kbd>Ctrl+Shift+V</kbd> |
| Clear contents | <kbd>delete</kbd> or <kbd>fn+Delete</kbd> | <kbd>Delete</kbd> | <kbd>Delete</kbd> |
| Fill down | <kbd>⌘D</kbd> | <kbd>Ctrl+D</kbd> | <kbd>Ctrl+D</kbd> |
| Fill right | <kbd>⌘R</kbd> | <kbd>Ctrl+R</kbd> | <kbd>Ctrl+R</kbd> |
| Refresh stored data | <kbd>F5</kbd> | <kbd>F5</kbd> | <kbd>F5</kbd> |
| Insert or edit a link (**Insert → Link…**) | <kbd>⌘K</kbd> | <kbd>Ctrl+K</kbd> | <kbd>Ctrl+K</kbd> |
| Add or open a comment (**Insert → Comment**) | <kbd>⇧F2</kbd> or <kbd>⇧⌘F2</kbd> | <kbd>Shift+F2</kbd> or <kbd>Ctrl+Shift+F2</kbd> | <kbd>Shift+F2</kbd> or <kbd>Ctrl+Shift+F2</kbd> |
| Find in selection… | <kbd>⌘F</kbd> | <kbd>Ctrl+F</kbd> | <kbd>Ctrl+F</kbd> |
| Find next in results | <kbd>⌘G</kbd> | <kbd>F3</kbd> or <kbd>Shift+F4</kbd> | <kbd>F3</kbd> or <kbd>Shift+F4</kbd> |
| Find previous in results | <kbd>⇧⌘G</kbd> | <kbd>Ctrl+Shift+F4</kbd> or <kbd>Ctrl+Shift+G</kbd> | <kbd>Ctrl+Shift+F4</kbd> or <kbd>Ctrl+Shift+G</kbd> |
| Replace all in selection… | <kbd>⇧⌘H</kbd> | <kbd>Ctrl+H</kbd> | <kbd>Ctrl+H</kbd> |

On a Mac keyboard, <kbd>F5</kbd> and the other function keys may need <kbd>fn</kbd>, depending on your keyboard settings.

## Sheets, Rows, and Columns

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Add sheet… | <kbd>⇧F11</kbd> | <kbd>Shift+F11</kbd> | <kbd>Shift+F11</kbd> |
| Next sheet | <kbd>⌃Page Down</kbd> or <kbd>⌥→</kbd> | <kbd>Ctrl+Page Down</kbd> | <kbd>Ctrl+Page Down</kbd> |
| Previous sheet | <kbd>⌃Page Up</kbd> or <kbd>⌥←</kbd> | <kbd>Ctrl+Page Up</kbd> | <kbd>Ctrl+Page Up</kbd> |
| Insert rows or columns… | <kbd>⌃⇧=</kbd> | <kbd>Ctrl+Shift+=</kbd> | <kbd>Ctrl+Shift+=</kbd> |
| Delete rows or columns… | <kbd>⌘-</kbd> or <kbd>⌃-</kbd> | <kbd>Ctrl+-</kbd> | <kbd>Ctrl+-</kbd> |
| Hide selected rows | <kbd>⌃9</kbd> | <kbd>Ctrl+9</kbd> | <kbd>Ctrl+9</kbd> |
| Show all hidden rows | <kbd>⌃⇧9</kbd> | <kbd>Ctrl+Shift+9</kbd> | <kbd>Ctrl+Shift+9</kbd> |
| Hide selected columns | <kbd>⌃0</kbd> | <kbd>Ctrl+0</kbd> | <kbd>Ctrl+0</kbd> |
| Show all hidden columns | <kbd>⌃⇧0</kbd> | <kbd>Ctrl+Shift+0</kbd> | <kbd>Ctrl+Shift+0</kbd> |

When whole rows or columns are selected, the insert and delete keys act on them. Otherwise they ask whether you mean **Entire rows** or **Entire columns**.

Your system can use some of these keys itself. Windows can take <kbd>Ctrl+Shift+0</kbd> to change the keyboard layout, and macOS can take <kbd>⇧F11</kbd>. Use the **Sheet** menu, or change the key in the system settings.

## Tables, Filters, and Names

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Create or edit an [Excel sheet table](@root/guide/spreadsheets/lists-sort-and-filter.html#excel-sheet-tables) (**Insert → Table…**) | <kbd>⌘T</kbd> | <kbd>Ctrl+T</kbd> or <kbd>Ctrl+L</kbd> | <kbd>Ctrl+T</kbd> or <kbd>Ctrl+L</kbd> |
| AutoFilter on or off | <kbd>⇧⌘F</kbd> | <kbd>Ctrl+Shift+L</kbd> | <kbd>Ctrl+Shift+L</kbd> |
| Name manager… | <kbd>⌘F3</kbd> | <kbd>Ctrl+F3</kbd> | <kbd>Ctrl+F3</kbd> |

While you edit a formula on a Mac, <kbd>⌘T</kbd> changes the `$` signs of a reference instead, as in Excel.

## The Tab of a View

These keys work while a [saved view](@root/guide/relational/sql-queries-and-views.html#the-tab-of-a-view) is shown. The keys of the cell commands do nothing there.

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Refresh the view | <kbd>F5</kbd> | <kbd>F5</kbd> | <kbd>F5</kbd> |
| Copy the selected values | <kbd>⌘C</kbd> | <kbd>Ctrl+C</kbd> | <kbd>Ctrl+C</kbd> |
| All commands of the view | Context menu of the grid | <kbd>Shift+F10</kbd> | <kbd>Shift+F10</kbd> |
| Show the sheet or view of the focused tab | <kbd>Return</kbd> | <kbd>Enter</kbd> | <kbd>Enter</kbd> |

## The View Wizard

These keys work in the [wizard for views](@root/guide/relational/sql-queries-and-views.html#making-a-view-with-the-wizard).

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Next step / Previous step | <kbd>⌘Page Down</kbd> / <kbd>⌘Page Up</kbd> | <kbd>Ctrl+Page Down</kbd> / <kbd>Ctrl+Page Up</kbd> | <kbd>Ctrl+Page Down</kbd> / <kbd>Ctrl+Page Up</kbd> |
| Choose a step from the list | <kbd>↑</kbd> / <kbd>↓</kbd>, then <kbd>Return</kbd> to go into it | <kbd>↑</kbd> / <kbd>↓</kbd>, then <kbd>Enter</kbd> to go into it | <kbd>↑</kbd> / <kbd>↓</kbd>, then <kbd>Enter</kbd> to go into it |
| Use the selected data | <kbd>Return</kbd> | <kbd>Enter</kbd> | <kbd>Enter</kbd> |
| Show or hide the selected column | <kbd>Space</kbd> | <kbd>Space</kbd> | <kbd>Space</kbd> |
| Move the selected column up / down | <kbd>⌥↑</kbd> / <kbd>⌥↓</kbd> | <kbd>Alt+Up</kbd> / <kbd>Alt+Down</kbd> | <kbd>Alt+Up</kbd> / <kbd>Alt+Down</kbd> |
| Take back the last change of the view | <kbd>⌘Z</kbd> | <kbd>Ctrl+Z</kbd> | <kbd>Ctrl+Z</kbd> |
| Read the rows again | <kbd>F5</kbd> | <kbd>F5</kbd> | <kbd>F5</kbd> |
| Switch to Wizard / SQL | — | <kbd>Alt+W</kbd> / <kbd>Alt+Q</kbd> | <kbd>Alt+W</kbd> / <kbd>Alt+Q</kbd> |
| Save view… | <kbd>⌘Return</kbd> | <kbd>Ctrl+Enter</kbd> | <kbd>Ctrl+Enter</kbd> |

In a text field, <kbd>Ctrl+Z</kbd> (<kbd>⌘Z</kbd>) takes back what you typed in that field.

## Formatting

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Format Cells… | <kbd>⌘1</kbd> | <kbd>Ctrl+1</kbd> | <kbd>Ctrl+1</kbd> |
| Bold / Italic / Underline | <kbd>⌘B</kbd> / <kbd>⌘I</kbd> / <kbd>⌘U</kbd> | <kbd>Ctrl+B</kbd> / <kbd>Ctrl+I</kbd> / <kbd>Ctrl+U</kbd>, or <kbd>Ctrl+2</kbd> / <kbd>Ctrl+3</kbd> / <kbd>Ctrl+4</kbd> | <kbd>Ctrl+B</kbd> / <kbd>Ctrl+I</kbd> / <kbd>Ctrl+U</kbd>, or <kbd>Ctrl+2</kbd> / <kbd>Ctrl+3</kbd> / <kbd>Ctrl+4</kbd> |
| Strikethrough | <kbd>⇧⌘X</kbd> | <kbd>Ctrl+5</kbd> | <kbd>Ctrl+5</kbd> |
| Align left | <kbd>⌘L</kbd> | — | — |
| Align center | <kbd>⌘E</kbd> | — | — |
| Clear cell borders | <kbd>⌥⌘-</kbd> | <kbd>Ctrl+Shift+-</kbd> | <kbd>Ctrl+Shift+-</kbd> |
| Number format: General | <kbd>⌃⇧`</kbd> | <kbd>Ctrl+Shift+`</kbd> | <kbd>Ctrl+Shift+`</kbd> |
| Number format: Number, `1,234.00` | <kbd>⌃⇧1</kbd> | <kbd>Ctrl+Shift+1</kbd> | <kbd>Ctrl+Shift+1</kbd> |
| Number format: Time, 24 hour | <kbd>⌃⇧2</kbd> | <kbd>Ctrl+Shift+2</kbd> | <kbd>Ctrl+Shift+2</kbd> |
| Number format: Date, `YYYY-MM-DD` | <kbd>⌃⇧3</kbd> | <kbd>Ctrl+Shift+3</kbd> | <kbd>Ctrl+Shift+3</kbd> |
| Number format: Currency, `1,234.00 USD` | <kbd>⌃⇧4</kbd> | <kbd>Ctrl+Shift+4</kbd> | <kbd>Ctrl+Shift+4</kbd> |
| Number format: Percentage, `12%` | <kbd>⌃⇧5</kbd> | <kbd>Ctrl+Shift+5</kbd> | <kbd>Ctrl+Shift+5</kbd> |
| Number format: Scientific, `1.23E+03` | <kbd>⌃⇧6</kbd> | <kbd>Ctrl+Shift+6</kbd> | <kbd>Ctrl+Shift+6</kbd> |
| Cancel Format painter | <kbd>Esc</kbd> | <kbd>Esc</kbd> | <kbd>Esc</kbd> |

## Moving Around the Grid

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Move one cell | Arrow keys | Arrow keys | Arrow keys |
| Extend the selection | <kbd>⇧</kbd> + Arrow | <kbd>Shift</kbd> + Arrow | <kbd>Shift</kbd> + Arrow |
| Jump to data boundary (up, down, left, right) | <kbd>⌘</kbd> + Arrow | <kbd>Ctrl</kbd> + Arrow | <kbd>Ctrl</kbd> + Arrow |
| Extend to data boundary | <kbd>⇧⌘</kbd> + Arrow | <kbd>Ctrl+Shift</kbd> + Arrow | <kbd>Ctrl+Shift</kbd> + Arrow |
| Confirm a cell edit and move right / left | <kbd>Tab</kbd> / <kbd>⇧Tab</kbd> | <kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> | <kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> |
| Confirm a cell edit and move down / up | <kbd>Return</kbd> / <kbd>⇧Return</kbd> | <kbd>Enter</kbd> / <kbd>Shift+Enter</kbd> | <kbd>Enter</kbd> / <kbd>Shift+Enter</kbd> |
| Discard a cell edit, or cancel reference picking | <kbd>Esc</kbd> | <kbd>Esc</kbd> | <kbd>Esc</kbd> |
| Go to a cell, range, or Workbook Name (**Edit → Go to cell or name…**) | <kbd>⌃G</kbd>, type, <kbd>Return</kbd> | <kbd>Ctrl+G</kbd>, type, <kbd>Enter</kbd> | <kbd>Ctrl+G</kbd>, type, <kbd>Enter</kbd> |
| Go to the start of the sheet | <kbd>⌃Home</kbd> | <kbd>Ctrl+Home</kbd> | <kbd>Ctrl+Home</kbd> |
| Extend to the start of the sheet | <kbd>⌃⇧Home</kbd> | <kbd>Ctrl+Shift+Home</kbd> | <kbd>Ctrl+Shift+Home</kbd> |
| Select entire rows | <kbd>⇧Space</kbd> | <kbd>Shift+Space</kbd> | <kbd>Shift+Space</kbd> |
| Select entire columns | <kbd>⌃Space</kbd> | <kbd>Ctrl+Space</kbd> | <kbd>Ctrl+Space</kbd> |
| Open the context menu of the cell | <kbd>⇧F10</kbd> | <kbd>Shift+F10</kbd> or the Menu key | <kbd>Shift+F10</kbd> or the Menu key |
| Select all | <kbd>⌘A</kbd> | <kbd>Ctrl+A</kbd> | <kbd>Ctrl+A</kbd> |
| Scroll one page | <kbd>fn+↑</kbd> / <kbd>fn+↓</kbd> (Page Up / Page Down) | <kbd>PgUp</kbd> / <kbd>PgDn</kbd> | <kbd>PgUp</kbd> / <kbd>PgDn</kbd> |

The start of a sheet is `A1`, or the first cell that scrolls when panes are frozen. On a Mac keyboard without <kbd>Home</kbd>, press <kbd>fn+←</kbd>. macOS uses <kbd>⌃Space</kbd> to change the input source when you have more than one; use **View → Select entire columns** then.

The jump and extend commands are also in **View → Jump to data boundary** and **View → Extend to data boundary**. Select all and page scrolling come from Qt's standard table view.

## Formulas and the Function Helper

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Cycle `$A$1` → `A$1` → `$A1` → `A1` while editing a formula | <kbd>F4</kbd> (or <kbd>fn+F4</kbd>) or <kbd>⌘T</kbd> | <kbd>F4</kbd> | <kbd>F4</kbd> |
| Trace precedents… | <kbd>⌃[</kbd> | <kbd>Ctrl+[</kbd> | <kbd>Ctrl+[</kbd> |
| Trace dependents… | <kbd>⌃]</kbd> | <kbd>Ctrl+]</kbd> | <kbd>Ctrl+]</kbd> |
| Insert a cell or range reference | Click or drag on the grid while editing a formula | Same | Same |
| Show function autocomplete | <kbd>⌘Space</kbd> (if Spotlight does not take it) | <kbd>Ctrl+Space</kbd> | <kbd>Ctrl+Space</kbd> |
| Accept the highlighted autocomplete function | <kbd>Tab</kbd> or <kbd>Return</kbd> | <kbd>Tab</kbd> or <kbd>Enter</kbd> | <kbd>Tab</kbd> or <kbd>Enter</kbd> |
| Function Helper: next / previous parameter field | <kbd>Tab</kbd> / <kbd>⇧Tab</kbd> | <kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> | <kbd>Tab</kbd> / <kbd>Shift+Tab</kbd> |
| Function Helper: apply the parameters | <kbd>Return</kbd> | <kbd>Enter</kbd> | <kbd>Enter</kbd> |
| Function Helper: close without changes | <kbd>Esc</kbd> | <kbd>Esc</kbd> | <kbd>Esc</kbd> |

## Charts on the Sheet

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Insert a chart from the selection | <kbd>⌥F1</kbd> (or <kbd>fn+⌥F1</kbd>) | <kbd>Alt+F1</kbd> | <kbd>Alt+F1</kbd> |
| Select next chart | <kbd>⌥⌘C</kbd> | <kbd>Ctrl+Alt+C</kbd> | <kbd>Ctrl+Alt+C</kbd> |
| Select previous chart | <kbd>⇧⌥⌘C</kbd> | <kbd>Ctrl+Alt+Shift+C</kbd> | <kbd>Ctrl+Alt+Shift+C</kbd> |
| Open the Chart panel for the selected chart | <kbd>Return</kbd> | <kbd>Enter</kbd> | <kbd>Enter</kbd> |
| Deselect the chart | <kbd>Esc</kbd> | <kbd>Esc</kbd> | <kbd>Esc</kbd> |
| Move the selected chart 8 px / 1 px | Arrow / <kbd>⌥</kbd> + Arrow | Arrow / <kbd>Alt</kbd> + Arrow | Arrow / <kbd>Alt</kbd> + Arrow |
| Resize the selected chart 8 px / 1 px | <kbd>⇧</kbd> + Arrow / <kbd>⇧⌥</kbd> + Arrow | <kbd>Shift</kbd> + Arrow / <kbd>Shift+Alt</kbd> + Arrow | <kbd>Shift</kbd> + Arrow / <kbd>Shift+Alt</kbd> + Arrow |
| Open the chart's context menu | <kbd>⇧F10</kbd> | <kbd>Shift+F10</kbd> or the Menu key | <kbd>Shift+F10</kbd> or the Menu key |
| Delete the selected chart | <kbd>Delete</kbd> (Backspace) or <kbd>fn+Delete</kbd> | <kbd>Delete</kbd> or <kbd>Backspace</kbd> | <kbd>Delete</kbd> or <kbd>Backspace</kbd> |
| Apply / cancel a chart range pick | <kbd>Return</kbd> / <kbd>Esc</kbd> | <kbd>Enter</kbd> / <kbd>Esc</kbd> | <kbd>Enter</kbd> / <kbd>Esc</kbd> |

## Command Palette

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Open | <kbd>⇧⌘P</kbd> | <kbd>Ctrl+Shift+P</kbd> or <kbd>Alt+Q</kbd> | <kbd>Ctrl+Shift+P</kbd> or <kbd>Alt+Q</kbd> |
| Move one result / five results | <kbd>↑</kbd> <kbd>↓</kbd> / <kbd>fn+↑</kbd> <kbd>fn+↓</kbd> | <kbd>↑</kbd> <kbd>↓</kbd> / <kbd>PgUp</kbd> <kbd>PgDn</kbd> | <kbd>↑</kbd> <kbd>↓</kbd> / <kbd>PgUp</kbd> <kbd>PgDn</kbd> |
| Run the highlighted result | <kbd>Return</kbd> | <kbd>Enter</kbd> | <kbd>Enter</kbd> |
| Close | <kbd>Esc</kbd> | <kbd>Esc</kbd> | <kbd>Esc</kbd> |

The palette searches commands, sheets, structured tables, saved queries, and macros.

## Tables & SQL Workspace

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Run / Refresh a query in the query workbench | <kbd>⌘Return</kbd> | <kbd>Ctrl+Enter</kbd> | <kbd>Ctrl+Enter</kbd> |
| Edit cell… (records grid) | <kbd>Return</kbd> or <kbd>F2</kbd> | <kbd>Enter</kbd> or <kbd>F2</kbd> | <kbd>Enter</kbd> or <kbd>F2</kbd> |
| Copy values / Paste values… (records grid) | <kbd>⌘C</kbd> / <kbd>⌘V</kbd> | <kbd>Ctrl+C</kbd> / <kbd>Ctrl+V</kbd> | <kbd>Ctrl+C</kbd> / <kbd>Ctrl+V</kbd> |
| Clear cells… (records grid) | <kbd>fn+Delete</kbd> or <kbd>⌃D</kbd> | <kbd>Delete</kbd> | <kbd>Delete</kbd> |
| Undo / Redo record edits | <kbd>⌘Z</kbd> / <kbd>⇧⌘Z</kbd> | <kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Y</kbd> | <kbd>Ctrl+Z</kbd> / <kbd>Ctrl+Shift+Z</kbd> |

The query workbench shortcut uses the main <kbd>Return</kbd> / <kbd>Enter</kbd> key, not the numeric keypad's Enter.

## Python Workspace

| Action | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Save the module | <kbd>⌘S</kbd> | <kbd>Ctrl+S</kbd> | <kbd>Ctrl+S</kbd> |
| Find in the module | <kbd>⌘F</kbd> | <kbd>Ctrl+F</kbd> | <kbd>Ctrl+F</kbd> |
| Indent 4 spaces | <kbd>Tab</kbd> | <kbd>Tab</kbd> | <kbd>Tab</kbd> |
| Jump to the code for a traceback line in the output | <kbd>Return</kbd> on the line (or double-click) | <kbd>Enter</kbd> on the line (or double-click) | <kbd>Enter</kbd> on the line (or double-click) |
| Cancel Pick from sheet (in either window) | <kbd>Esc</kbd> | <kbd>Esc</kbd> | <kbd>Esc</kbd> |

## Differences from Excel

These keys do something else than in Excel, or act in a different way:

| Key | In Excel | In DataHorizon |
| --- | --- | --- |
| <kbd>F5</kbd> | Go To | Refresh stored data, as in a view. Go to is <kbd>Ctrl+G</kbd> (<kbd>⌃G</kbd> on macOS). |
| <kbd>F3</kbd> (Windows and Linux) | Paste a name | Find next in results |
| <kbd>F12</kbd> (Windows and Linux) | Save As, and continue in the new file | Save a copy, and continue in the original file |
| <kbd>⇧F2</kbd> / <kbd>Shift+F2</kbd> | Note | Comment, the same as <kbd>⇧⌘F2</kbd> / <kbd>Ctrl+Shift+F2</kbd> |
| <kbd>⌃[</kbd> <kbd>⌃]</kbd> / <kbd>Ctrl+[</kbd> <kbd>Ctrl+]</kbd> | Select the cells | Open the list of cells |
| <kbd>⌃⇧9</kbd> <kbd>⌃⇧0</kbd> / <kbd>Ctrl+Shift+9</kbd> <kbd>Ctrl+Shift+0</kbd> | Show the hidden rows or columns in the selection | Show all hidden rows or columns of the sheet |
| Number format keys | Formats of your region | The formats in the table under [Formatting](#formatting) |
| <kbd>⌥F11</kbd> <kbd>⌥F8</kbd> / <kbd>Alt+F11</kbd> <kbd>Alt+F8</kbd> | VBA editor, macros | Python workspace |

Excel for Mac has a second key with <kbd>⌃</kbd> for many commands, for example <kbd>⌃T</kbd> beside <kbd>⌘T</kbd>. DataHorizon uses the one with <kbd>⌘</kbd>.

These Excel keys have no command in DataHorizon:

- Go to the last used cell (<kbd>Ctrl+End</kbd>) and select the current region (<kbd>Ctrl+Shift+*</kbd>)
- AutoSum (<kbd>Alt+=</kbd>, <kbd>⇧⌘T</kbd>), and the current date or time (<kbd>Ctrl+;</kbd>, <kbd>Ctrl+Shift+:</kbd>). **Insert → Enter date/time…** is in the menu.
- Copy from the cell above (<kbd>Ctrl+'</kbd>), fill the selection while typing (<kbd>Ctrl+Enter</kbd>), and a line break in a cell (<kbd>Alt+Enter</kbd>)
- Show formulas (<kbd>Ctrl+`</kbd>) and outline border (<kbd>Ctrl+Shift+&</kbd>)
- Paste Special (<kbd>Ctrl+Alt+V</kbd>). Paste values only has a key, and Paste formats only is in the **Edit** menu.
- Recalculate (<kbd>F9</kbd>), chart sheets (<kbd>F11</kbd>), grouping, spelling, zoom, and printing

See also [Keyboard & Screen-Reader Accessibility](@root/guide/spreadsheets/accessibility.html).
