# Windows package

The Windows package can carry its own Python, like the [macOS app](macos-distribution.md). An installer, signing and the check on a clean machine are not done yet
([#214](https://github.com/hybridmachine/DataHorizon/issues/214)).

## What is in it

| Path | Content |
| --- | --- |
| `bin/DataHorizon.exe` | The app, with the Qt libraries that the Qt deployment tool copies |
| `bin/datahorizon-cli.exe` | The CLI, with the bundled Python |
| `share/datahorizon/service` | The service, the SDK and the CLI in Python |
| `share/datahorizon/runtime` | CPython 3.13.18 for Windows x64 |
| `share/datahorizon/licenses` | Licenses, and the exact sources of Python and its libraries |

## The runtime

`packaging/runtime-windows-x64.json` pins the archive by address and SHA-256. It is from the same release of Astral python-build-standalone as the macOS runtime, in the variant without debug symbols, which saves 85 MB.
`tools/stage_runtime.py --platform windows-x64` compares the checksum before it opens the archive, and runs nothing from it. CMake accepts only a runtime that was staged from this pin.

- **SQLite 3.53.1.** The package uses the `sqlite3.dll` of the archive. The macOS app replaces its SQLite with 3.55.0. The differences are in the [macOS notes](macos-distribution.md#sqlite).
- **Sources.** `packaging/python-windows-x64/sources.json` names the source of each library. It differs from macOS: libffi is 3.4.2, and Tcl and Tk are 8.6.15 with Tix. `zlib1.dll` belongs to Tk and is zlib 1.3.1, while Python uses 1.3.2.
  `PYTHON.json` of the archive still has the file names of OpenSSL 1.1; the libraries are OpenSSL 3.5.9.

## The CLI

`datahorizon-cli.exe` starts the bundled Python with `-I -B -X utf8` and the installed `launch_cli.py`. It never looks for another Python. It passes the command line on unchanged, waits, and returns the exit code of the CLI.
When somebody ends it, the CLI, its service and its workers end too. After a normal end, a program that the code of a user started may stay.
Pipes are UTF-8, no matter which code page the computer has.

## A damaged runtime

- **No `python.exe`:** the app says that the installed Python runtime is incomplete. The CLI says the same and returns 127.
- **A DLL of Python is missing:** the app says that the service exited before startup and names the bundled interpreter. The CLI returns 127 with the same message as above.
  Both tell Windows not to open its own dialog, which would wait for somebody.

`tests/package_smoke.py` checks both, and the app, SDK, CLI, a macro and the Supplies workbook with no Python on `PATH`.
