# macOS native interaction qualification

## December 19, 2026 installed preview

[Issue 202](https://github.com/hybridmachine/DataHorizon/issues/202) remains open.
An isolated copy of the installed 0.1.0 bundle at
`1acee24af89fd96313ba95f9c10e52101f241cf7` passed
`codesign --verify --deep --strict` on macOS 26.6.2 (25G83), arm64.
The original and copied main executables had SHA-256
`7baf963f5c4cd8cb1bce1a0b9e3ca7c6ec3fc7bf198b7a4b9323f13b0b813451`.

Both installed commands exited 0 with `QT_SCALE_FACTOR` set to 1 and 2.
The runs used temporary workbooks, isolated settings, the bundled Python
service and the matching Qt 6.12.0 SDK's offscreen platform plugin.
The installed package ships the Cocoa plugin. Offscreen runs isolate the
user's clipboard and desktop and cannot qualify Cocoa or real display scales.

| Installed command | Verified by the smoke mode |
| --- | --- |
| `DataHorizon --smoke-test` | Seven grid results including SUM, leap-day arithmetic, typed datetime and volatile date/time functions |
| `DataHorizon --relational-smoke-test` | Customers and Orders, a relationship, update and Undo, saved parameterized SQL, totals 35 and 21, complete CSV export and job release |

The [keyboard checks](macos-accessible-cell-state.md#december-19-2026-keyboard-checks)
exercise additional Qt controls separately. Retest the updated application
on the same candidate selected for distribution. Record the build, display,
appearance, expected result, actual result and defect link for each step.

1. Create Supplies through first Save. Enter quantities 2, 4, 3 and unit prices
   3.50, 1.25, 2.00. Verify the total 18.00. Change the second quantity to 6,
   verify 20.50, sort and filter the rows, chart the quantities, export and
   reopen. Compare the native original, exported data and conversion report.
2. On a disposable Orders fixture, test the required quantity rule. Review
   a SQL change, cancel once, then apply and undo it. Check the stored rows.
3. Exercise rapid typing, interchange with another app via the system
   clipboard, native open/save/overwrite and cancellation. Close with a
   draft, cancel closing, then save and relaunch. Check restored views.
4. Repeat with narrow windows, light and dark appearances and different
   physical display scales. Complete the VoiceOver checklist separately.

## Earlier evidence

Task 6 repairs the development bundle signature after executable or resource
updates, and verifies the full resource envelope during ordinary builds. This
is an ad-hoc development signature, not Developer ID signing or notarization.
An actual copied-bundle regression damages a sealed icon, requires rejection,
repairs the signature and verifies idempotent subsequent checks.

The native-plugin probe now distinguishes OS window activation from Tab focus.
It still requires both; inability to activate is a failure, not an excuse to
weaken acceptance. Hosted Cocoa checks remain synthetic Qt events and do not
replace physical keyboard, external clipboard or native file-dialog acceptance.

This desktop's native automation launch timed out for both the original bundle
and the repaired, strictly verified bundle. The original bundle failed codesign
verification; the repaired bundle passes. That fix did not establish UI launch
or manual acceptance. No successful physical interaction is claimed. A Supplies
fixture was prepared for the walkthrough but never edited through native input.

The local Qt 6.12 Cocoa probe now passes editing, clipboard paste, cancelled
modal navigation, native job activation/Tab order, frozen panes and screenshot
checks. Local suites pass 220 Qt checks and 462 Python tests (19 optional skips);
the repaired signing regression passes separately. These synthetic results do
not establish the native automation launch that timed out or physical input.

Pending: native automation launch on this desktop, the full Supplies walkthrough with
physical keyboard and external clipboard, native open/save/overwrite/cancel
flows, app lifecycle, appearance and multiple-monitor/high-DPI checks. Task 6
remains open until these results are recorded on a usable Mac session.

Hosted macOS [run 42555470085](https://github.com/hybridmachine/DataHorizon/actions/runs/42555470085)
passes all three jobs, including the signature regression, Cocoa scales 1/2 and
installed smoke. Downloaded native/toolchain JSON and screenshots were reviewed.
The [source record](evidence/task6-verification.json) retains the open manual gates.
A later self-contained task 9 bundle successfully opened Supplies through the
real native OS file dialog. Its subsequent address-navigation/AX observation timed
out, so this is partial native evidence only; the test app was quit normally
through Activity Monitor. No physical input or spoken-output pass is claimed.
