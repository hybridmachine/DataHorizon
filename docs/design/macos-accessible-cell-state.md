# Accessible cell-state increment

## December 19, 2026 keyboard checks

[Issue 203](https://github.com/hybridmachine/DataHorizon/issues/203) remains open.
The Mac ran macOS 26.6.2 (25G83), arm64. The installed VoiceOver app's
Info.plist reported version 10, build 993. VoiceOver was neither launched
nor reconfigured. The [installed smoke results](macos-native-interaction.md#december-19-2026-installed-preview)
cover the original preview. These separate Qt tests used the matching
Release desktop library, the copied bundle's service and Python runtime,
and the updated Query Workbench object for the SQL regression. All inputs
were synthetic on Qt 6.12.0's offscreen plugin at scale requests 1 and 2.
Each scale passed all 11 managed SQL test methods, the two Python methods
below, the grid method below and the calculation status refresh test.
The latter exercises verifying, pending counts and completion using a
scripted service. The hosted Qt 6.8.3 configuration awaits CI.

| Qt test | Result |
| --- | --- |
| [keyboardReadsFormulaAndErrorBeyondFrozenRow](../../tests/test_calculation_desktop.cpp) | In a window requested at 560 × 440, navigation to A501 retained the frozen A1 heading. The accessible source was `=7*3` and the pane and Read current cell dialog reported 21. Escape preserved the grid as the window's focus target. B501 exposed `=1/0`, a division error and retained input. C501 was blank. Shift+Left exposed a two-cell selection summary. The workbook state stayed unchanged. |
| [keyboardReviewsMacroApproval](../../tests/test_python_workspace.cpp) | The approval dialog exposed the code fingerprint label. Cancel started focused and default. Tab reached approval, Space activated it, and the service confirmed approval for the session. |
| [bindRuleThenNegativeGridEditIsRejectedAndDraftKept](../../tests/test_python_workspace.cpp) | The Supplies quantity rule rejected −1, kept the draft over stored value 2, accepted a correction to 5 and restored 2 on Undo. |
| [liveMainWindowSqlChangeUndoRedo](../../tests/test_managed_sql_desktop.cpp) | Both review tables exposed names. Tab and Shift+Tab traversed both tables and both buttons. Arrows moved between columns. Space on Apply committed two updates with RETURNING. Undo and Redo restored the expected rows. |

**SQL review defect.** On the original desktop library, open Run as Change
for a two-row update and press Tab from Cancel. Focus stayed in the summary
table after 24 presses. Disabling cell-by-cell Tab navigation alone still
skipped Apply on entry into the button box. The [fix](../../desktop/queryworkbench.cpp)
uses arrow navigation inside both read-only tables and creates the default
Cancel button first. The updated object passed the regression. The installed
executable tested for smoke predates that change.

**Remaining physical checks.** On a rebuilt installed candidate, record
the build, OS, VoiceOver version, keyboard navigation settings, keys used,
focus position and actual spoken output. Repeat the scenarios above with
physical keys only, including opening the review dialogs. Listen for the
address, source, displayed value, pending calculation, error, blank, range
selection, rejected draft and correction. Repeat across frozen panes and
projected rows. Check focus and announcements after Escape, cancellation
and approval. Record and retest defects against the same fixture. A Qt
focus target after closing a dialog cannot establish OS activation or speech.

## Earlier evidence and scope

Task 8 gives grid accessible text/description an explicit source coordinate,
loading state, pending calculation state, blank value, computed result or error.
Pending and failed values say that the stored input is retained. Descriptions
bound values to 256 characters and errors to 512; they do not trigger full-source
reads or synchronous calculation. Projected rows name the original source row.

View → Read current cell (Command+Shift+I on macOS) presents the same bounded
text in an ordinary named, plain-text modal. It provides a keyboard-accessible
way to inspect the calculated result separately from the editable source field;
Escape/OK return without edits. The grid description also follows the current
cell. The modal is a snapshot, so a pending result requires reopening after
calculation completes. It does not announce later results over active typing.

Automated contracts verify loading → pending → computed descriptions, projected
coordinates, failure/input retention and a native-widget read-only dialog.
These checks do not certify spoken output, VoiceOver table navigation or an
accessible editing workflow. Qt's default full-sheet table accessibility also
needs an explicit bounded-enumeration audit: its conceptual row/column count is
much larger than a small materialized table. No screen-reader performance claim
is made from accessible names and extents alone.

The default Qt full-sheet table exposed a conceptual extent above 32-bit child
index capacity. Native automation acquired the installed app and opened Supplies
through the real OS dialog, then stalled after address navigation. The grid and
frozen panes now expose a bounded named keyboard pane and its viewport/editor,
rather than enumerating every conceptual table cell. Table-style screen-reader
row/column navigation is not provided by this tier; use the address/input
controls and result-inspection command. Grid keyboard editing and the stored
sheet extent are unchanged. A regression verifies the full conceptual extent
while the accessible pane exposes exactly one viewport child.

Actual VoiceOver use is pending. No VoiceOver settings were changed and no spoken
walkthrough was recorded. Task 8 and the screen-reader portion of M7 remain open. Validate
address navigation, source and result reading, blank/pending/error distinctions,
editing/cancellation, frozen/projected rows and dialog recovery in a usable Mac
session before closing that gate.

Local verification passes 223 Qt checks, 462 Python tests (19 optional skips) and
the Cocoa native probe. Hosted macOS [run 42556497940](https://github.com/hybridmachine/DataHorizon/actions/runs/42556497940)
passes all three jobs, Cocoa scales 1/2 and installed smoke. Downloaded JSON and
screenshots were inspected. The [source record](evidence/task8-verification.json)
keeps spoken output and full table navigation open.
