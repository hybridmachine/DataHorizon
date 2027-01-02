# Excel keyboard shortcut audit

December 27, 2026, for [issue #259](https://github.com/hybridmachine/DataHorizon/issues/259).

This compares the keys of Microsoft Excel for Windows and for Mac with DataHorizon. The Excel keys come from the Microsoft page
[Keyboard shortcuts in Excel](https://support.microsoft.com/office/keyboard-shortcuts-in-excel-1798d9d5-842a-42b8-9c99-9b7213f0040f).
A few that the page does not list, for example `Ctrl+Y` for Redo and `Ctrl+H` for Replace on Windows, are marked with †. They were not tried in Excel for this audit.

[`desktop/excelkeys.h`](../../desktop/excelkeys.h) has the keys that differ by platform. `tests/test_excel_shortcuts.cpp` checks both lists and the commands behind them.
The [user reference](../user/content/reference/keyboard-shortcuts.md) lists all keys for users.

## Status

| Status | Meaning |
| --- | --- |
| Matched | The key was already the same as in Excel |
| Added | The command existed or needed only a small one, and the key was added for this issue |
| Adjusted | The key did something else, or two commands shared it. It was changed for this issue |
| Different | The key does something else than in Excel, on purpose |
| Missing | Could be added, but needs a feature that DataHorizon does not have |
| Not applicable | The command has no meaning in DataHorizon |

## Rules

1. **Command keys only, where Excel for Mac has two.** Excel for Mac has both `⌘T` and `⌃T` for many commands. DataHorizon uses `⌘`. The `⌃` keys are used where Excel has no `⌘` key.
2. **No `Ctrl+Alt` outside macOS.** Windows reports AltGr as `Ctrl+Alt`, so such a key can swallow a typed letter. Paste Special and zoom have such keys in Excel.
   Since [issue #237](https://github.com/hybridmachine/DataHorizon/issues/237) the chart keys are `Ctrl+J` and `Ctrl+Shift+J` there, which Excel does not use. A test looks for `Ctrl+Alt` in the whole main window and the Python workspace.
   Tables of Qt ignore a letter that arrives with `Ctrl+Alt`. `desktop/altgrletters.h` gives them the letter without these keys on Windows.
3. **One command for each key.** Qt runs neither command when two enabled ones share a key. A test looks for that in the whole main window.
4. **Text fields keep their keys.** While a formula is edited, `⌘T`, `F4`, undo and redo act on the text.
5. **A view is read-only.** While the tab of a view is shown, the keys of the sheet commands do nothing to the sheet behind it.
6. **Linux has the keys of Windows.** Before, some followed the desktop environment, so they differed between GNOME and KDE.

## Files and application

| Command in Excel | Windows | Mac | DataHorizon | Status |
| --- | --- | --- | --- | --- |
| New, Open, Save, Close | `Ctrl+N`† `O` `S` `W` | `⌘N` `O` `S` `W` | The same | Matched |
| Save As | `F12` | `⇧⌘S`, `F12` | Save a copy: `F12` and `Ctrl+Shift+S`, `⇧⌘S`. The original stays open. | Added, different |
| Command search | `Alt+Q` | — | Quick command palette, beside `Ctrl+Shift+P` | Added |
| Show or hide the ribbon | `Ctrl+F1` | `⌥⌘R` | Command Band density, beside `Ctrl+Shift+R`, `⇧⌘R` | Added |
| VBA editor, macros | `Alt+F11`, `Alt+F8` | `⌥F11`, `⌥F8` | Python workspace | Added |
| Print, spelling, zoom | `Ctrl+P`†, `F7`, `Ctrl+Alt+=` | `⌘P`, `F7`, — | — | Not applicable |

## Editing

| Command in Excel | Windows | Mac | DataHorizon | Status |
| --- | --- | --- | --- | --- |
| Undo, Cut, Copy, Paste | `Ctrl+Z` `X` `C` `V` | `⌘Z` `X` `C` `V` | The same | Matched |
| Redo | `Ctrl+Y`† | `⌘Y`, `⇧⌘Z` | The same, and `Ctrl+Shift+Z` | Added on Mac and Linux |
| Paste Special | `Ctrl+Alt+V` | `⌃⌘V` | No such dialog. Paste values only is `Ctrl+Shift+V`, `⇧⌘V`. | Missing |
| Clear contents | `Delete` | `Delete` | The same. The **delete** key of a Mac now works too. | Adjusted on Mac |
| Fill down | `Ctrl+D` | `⌘D` | The same | Matched |
| Fill right | `Ctrl+R`† | `⌘R` | The same. Refresh stored data had this key too on macOS and GNOME, and Replace on KDE. | Adjusted |
| Find | `Ctrl+F`† | `⌘F`† | Find in selection | Matched |
| Find next, previous | `Shift+F4`†, `Ctrl+Shift+F4`† | `⌘G`†, `⇧⌘G`† | The same, and `F3`, `Ctrl+Shift+G` on Windows and Linux | Added |
| Replace | `Ctrl+H`† | `⇧⌘H` | Replace all in selection | Added on Mac, adjusted on KDE |
| Go To | `Ctrl+G`†, `F5` | `⌃G`, `F5` | `Ctrl+G`, `⌃G` go to the address box. `Ctrl+G` was Find next on Windows and GNOME. | Adjusted |
| — | `F5` is Go To | `F5` is Go To | Refresh stored data everywhere, the same as in the tab of a view and in the wizard | Different |
| Refresh external data | `Ctrl+F5`, `Ctrl+Alt+F5` | — | `F5` | Different |
| Paste a name | `F3`† | — | Find next in results | Different |
| Edit the cell | `F2` | `F2`, `⌃U` | `F2` | Matched |
| Line break in a cell | `Alt+Enter` | `⌥Return` | The editor has one line | Missing |
| Fill the selection while typing | `Ctrl+Enter` | `⌘Return` | — | Missing |
| Copy value or formula from above | `Ctrl+Shift+"`, `Ctrl+'` | The same with `⌃` | — | Missing |
| Current date, time | `Ctrl+;`, `Ctrl+Shift+:` | `⌃;`, `⌘;` | Only the dialog Enter date/time | Missing |
| Link | `Ctrl+K` | `⌘K` | The same | Matched |
| Note, threaded comment | `Shift+F2`, `Ctrl+Shift+F2` | `⇧F2`, `⇧⌘F2` | Both open the comment. DataHorizon has one kind. | Added |

## Sheets, rows and columns

| Command in Excel | Windows | Mac | DataHorizon | Status |
| --- | --- | --- | --- | --- |
| New sheet | `Shift+F11` | `⇧F11` | The same. macOS can take the key. | Added |
| Next, previous sheet | `Ctrl+PgDn`, `Ctrl+PgUp` | `⌃PgDn`, `⌃PgUp`, `⌥→`, `⌥←` | The same. It stops at the last sheet. | Added |
| Insert cells | `Ctrl+Shift++` | `⌃⇧=` | Insert rows or columns. Cells cannot be shifted. | Added |
| Delete cells | `Ctrl+-` | `⌘-`, `⌃-` | Delete rows or columns | Added |
| Hide rows, columns | `Ctrl+9`, `Ctrl+0` | `⌃9`, `⌃0` | The same | Added |
| Unhide rows, columns | `Ctrl+Shift+9`†, `Ctrl+Shift+0`† | `⌃⇧(`, `⌃⇧)` | The same keys, but they show all hidden rows or columns of the sheet. Windows can take `Ctrl+Shift+0`. | Added, different |
| Group, ungroup | `Alt+Shift+→`†, `←`† | `⇧⌘K`, `⇧⌘J` | — | Not applicable |

## Tables, names and formulas

| Command in Excel | Windows | Mac | DataHorizon | Status |
| --- | --- | --- | --- | --- |
| Create table | `Ctrl+T`, `Ctrl+L` | `⌘T` | **Insert → Table…**, the sheet table. **Create table from selection…** makes an SQL table and has no key. | Added |
| AutoFilter | `Ctrl+Shift+L`† | `⇧⌘F` | The same | Added |
| Filter menu of a column | `Alt+↓`† | `⌥↓` | The key opens a validation list. The filter button needs the mouse. | Missing |
| Name Manager | `Ctrl+F3`† | `⌘F3` | The same | Added |
| Create names from the selection | `Ctrl+Shift+F3`† | `⇧⌘F3` | — | Missing |
| Insert function | `Shift+F3` | `⇧F3` | Formula functions. `Shift+F3` was Find previous on Windows and Linux. | Adjusted |
| Argument names | `Ctrl+Shift+A` | — | Function helper | Matched |
| Change `$` signs | `F4` | `⌘T`, `F4` | The same | Added on Mac |
| Array formula | `Ctrl+Shift+Enter`† | `⇧⌘Return` | Fixed array | Matched |
| Precedents, dependents | `Ctrl+[`†, `Ctrl+]`† | `⌃[`†, `⌃]` | The same. They open the list instead of selecting the cells. | Added, different |
| AutoSum | `Alt+=` | `⇧⌘T` | — | Missing |
| Show formulas | `` Ctrl+` `` | `` ⌃` `` | — | Missing |
| Calculate now | `F9` and others | `F9` and others | Formulas are always kept up to date. The background command works on the selection only. | Not applicable |
| Chart on the sheet | `Alt+F1` | — | The same, on Mac too | Matched |
| Chart sheet | `F11` | `F11` | — | Not applicable |

## Formatting

| Command in Excel | Windows | Mac | DataHorizon | Status |
| --- | --- | --- | --- | --- |
| Format Cells | `Ctrl+1` | `⌘1` | The same | Matched |
| Bold, italic, underline | `Ctrl+B` `I` `U`, `Ctrl+2` `3` `4` | `⌘B` `I` `U` | The same | Matched, digits added |
| Strikethrough | `Ctrl+5` | `⇧⌘X` | The same | Added |
| Align left, center | Only through the ribbon | `⌘L`, `⌘E` | The same | Added |
| General, number, time, date, currency, percentage, scientific | ``Ctrl+Shift+` `` `1` `2` `3` `4` `5` `6` | The same with `⌃⇧` | The same keys. Dates are `YYYY-MM-DD`, times have 24 hours, and currency is USD. | Added, different |
| Remove borders | `Ctrl+Shift+_` | `⌥⌘-` | The same | Added |
| Outline border | `Ctrl+Shift+&` | `⌥⌘0` | Only borders around every cell exist | Missing |

## Moving and selecting

| Command in Excel | Windows | Mac | DataHorizon | Status |
| --- | --- | --- | --- | --- |
| Edge of the data, and extend | `Ctrl+Arrow`, with `Shift` | `⌘Arrow`, with `⇧` | The same | Matched |
| Select all | `Ctrl+A` | `⌘A` | The same. The second key of Windows, `Ctrl+Shift+Space`, was not added. | Matched |
| Start of the sheet, and extend | `Ctrl+Home`, with `Shift` | `⌃Home`, with `⇧` | The same | Added |
| Last used cell, and extend | `Ctrl+End`, with `Shift` | `⌃End`, with `⇧` | Needs a query of the service for the used range | Missing |
| Whole row, whole column | `Shift+Space`, `Ctrl+Space` | `⇧Space`, `⌃Space` | The same. macOS can take `⌃Space`. | Added |
| Current region | `Ctrl+Shift+*` | The same with `⌃` | — | Missing |
| Context menu | `Shift+F10` | `⇧F10` | The same, and the Menu key | Added |
| Expand the formula bar | `Ctrl+Shift+U` | The same with `⌃` | The formula bar has one line | Not applicable |

## Not tested

The keys were tested with Qt's offscreen platform on macOS, and a sample of them in the real app. Keyboards that are not US English, Windows and Linux were not tested.
The list of keys for Windows was only checked for its contents and for keys that are used twice.
On other keyboards, the number format keys depend on which symbol the digit row gives.
