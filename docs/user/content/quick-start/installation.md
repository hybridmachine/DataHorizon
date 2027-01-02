DataHorizon is a **local development preview** that you build from source. It is not a signed or notarized release. The desktop app, service, CLI, and Python SDK need no third-party `pip` packages.

## Supported Platforms

| Platform | Status in this preview |
| --- | --- |
| **macOS** | macOS 15 or later. The build sets a macOS 15.0 deployment target (`CMakeLists.txt`). The development disk image (below) targets Apple Silicon (ARM64) only. |
| **Windows** | Windows 10 or 11, x64, with the Qt 6.8+ MSVC 2022 64-bit kit. DataHorizon declares no stricter minimum of its own. Optional CI builds run on Windows Server 2022. |
| **Linux** | A distribution where Qt 6.8+ and Python 3.11+ are available. DataHorizon declares no glibc or distribution minimum. Optional CI builds run on Ubuntu 24.04. |

> [!NOTE]
> Only the macOS build is checked on every change. Windows and Linux builds run in CI on request, and neither platform has release qualification yet. See [Compatibility & Limits](../reference/compatibility-and-limits.html) for the preview tiers.

## Prerequisites

| Dependency | Minimum version | Notes |
| --- | --- | --- |
| **Python** | 3.11+ (with the standard-library `sqlite3` module) | Runs the localhost REST service, CLI, Python SDK, and formula engine. No `pip` packages are needed. CI tests Python 3.11 and 3.13. |
| **Qt 6** | 6.8+ (`Widgets`, `Network`, `Svg`, `Test`) | Needed only for the desktop app. CI builds with Qt 6.8.3. |
| **CMake** | 3.24+ | Configures and builds the desktop app and its tests. |
| **C++ compiler** | C++17 (Apple Clang, MSVC 2022, or GCC) | Compiles the Qt Widgets desktop app. |

> [!TIP]
> **Only need the CLI, Python SDK, or REST service?** You do not need Qt, CMake, or a compiler. Python 3.11+ runs the service, CLI, and SDK directly from the repository's `service/` directory. See [Run the CLI](#run-the-cli-no-build-required).

## Build & Run the Desktop App

Run these commands from the repository root.

:::tabs[sync=os]
=== macOS
<!-- doc-test: skip reason="builds and launches the desktop app" -->
```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.8.3/macos" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
open build/DataHorizon.app
```
Replace `6.8.3` with the Qt 6.8+ version installed under `~/Qt`.
=== Windows
<!-- doc-test: skip reason="builds and launches the desktop app" -->
```powershell
cmake -S . -B build -DCMAKE_PREFIX_PATH="C:\Qt\6.8.3\msvc2022_64"
cmake --build build --config Release --parallel
ctest --test-dir build -C Release --output-on-failure
.\build\Release\DataHorizon.exe
```
If CMake picks the wrong Python, add `-DPython3_EXECUTABLE="C:\Path\To\python.exe"` to the first command. If Windows reports a missing `Qt6*.dll` when you start the app, add `C:\Qt\6.8.3\msvc2022_64\bin` to `PATH` or run Qt's `windeployqt` on the executable.
=== Linux
<!-- doc-test: skip reason="builds and launches the desktop app" -->
```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.8.3/gcc_64" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
./build/DataHorizon
```
On a headless Linux machine, run the GUI tests under `xvfb-run -a`.
:::

### Selecting the Python Interpreter

When the desktop app starts, it launches a private, authenticated localhost service with Python in isolated mode (`-I -B -X utf8`). It chooses the interpreter in this order:

1. **`DATAHORIZON_PYTHON`**, if set. This overrides every other choice.
2. **A bundled runtime** installed beside the service (`DataHorizon.app/Contents/Resources/runtime` in a runtime-staged macOS app, `share\datahorizon\runtime` in a runtime-staged Windows package).
3. **A development build** (the app runs from its `build` directory) uses the interpreter CMake found at configure time.
4. **Any other installed build** uses `python3` from `PATH`. On Windows only, it then tries `python`.

Set `DATAHORIZON_PYTHON` when your workbook macros import libraries from a particular Python environment:

:::tabs[sync=os]
=== macOS
<!-- doc-test: skip reason="launches the desktop app" -->
```sh
DATAHORIZON_PYTHON=/path/to/python3 ./build/DataHorizon.app/Contents/MacOS/DataHorizon
```
=== Windows
<!-- doc-test: skip reason="launches the desktop app" -->
```powershell
$env:DATAHORIZON_PYTHON = "C:\Path\To\python.exe"
.\build\Release\DataHorizon.exe
```
=== Linux
<!-- doc-test: skip reason="launches the desktop app" -->
```sh
DATAHORIZON_PYTHON=/path/to/python3 ./build/DataHorizon
```
:::

> [!WARNING]
> **Windows: avoid the Microsoft Store `python3` alias.** On many Windows systems, `python3` on `PATH` is an App Execution Alias that opens the Microsoft Store instead of running Python. An installed (non-development) build tries `python3` first and can pick up that alias. Set `DATAHORIZON_PYTHON` to a real `python.exe`, or turn off the `python3.exe` alias in the Windows Settings app (Apps, then Advanced app settings, then App execution aliases). At a prompt, use `py -3` or `python` rather than `python3`. See [Troubleshooting](@root/guide/interop/troubleshooting.html).

## Run the CLI (No Build Required)

From the repository root, run the managed CLI with Python 3.11+. These commands create `demo.dhwb` in the current directory, store a formula, and read it back:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: group=install-cli -->
```sh
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb set A1 '=SUM(7,13.5)'
PYTHONPATH=service python3 -m datahorizon.cli demo.dhwb read A1
```
=== Windows (PowerShell)
<!-- doc-test: group=install-cli -->
```powershell
$env:PYTHONPATH = "service"
python -m datahorizon.cli demo.dhwb create
python -m datahorizon.cli demo.dhwb set A1 '=SUM(7,13.5)'
python -m datahorizon.cli demo.dhwb read A1
```
:::

The `read` output includes `"display": "20.5"`.

In file mode, each CLI command starts its own localhost service, runs the command through the same managed engine as the desktop app, and stops the service when the command finishes.

### Using the CLI on Windows

- **Set `PYTHONPATH` once per session** with `$env:PYTHONPATH = "service"` (PowerShell) or `set PYTHONPATH=service` (Command Prompt). The bash form `PYTHONPATH=service python3 …` does not work in either shell.
- **Run Python as `python` or `py -3`.** `python3` may be the Microsoft Store alias described above.
- **Use PowerShell 7 (`pwsh`) for JSON arguments.** Windows PowerShell 5.1 strips the inner double quotes from single-quoted arguments such as `--style-json '{"bold":true}'`. PowerShell 7 passes them unchanged. Commands that read JSON from standard input, such as `apply`, work in both versions when you pipe the JSON to them.
- **Use relative or full Windows paths** such as `demo.dhwb` or `C:\Work\demo.dhwb`. Git Bash rewrites `/tmp/…` arguments to your temp folder, while Python code treats `/tmp/…` as `C:\tmp\…`, so the same `/tmp` path can name two different files.
- **Set other variables the same way:** `$env:DATAHORIZON_TOKEN = "<printed-token>"` and `$env:DATAHORIZON_PYTHON = "C:\Path\To\python.exe"`.

## Run a Standalone REST Service

You can start a long-running localhost REST service and attach the desktop app, the CLI, the Python SDK, or your own tools to it:

:::tabs[sync=shell]
=== macOS / Linux (bash)
<!-- doc-test: skip reason="starts a long-running service" -->
```sh
python3 -I -B -X utf8 "$PWD/service/datahorizon/launch.py"
```
=== Windows (PowerShell)
<!-- doc-test: skip reason="starts a long-running service" -->
```powershell
python -I -B -X utf8 "$PWD\service\datahorizon\launch.py"
```
:::

The first line the service prints is JSON with the localhost `url` (`http://127.0.0.1:<PORT>`), a bearer `token`, and the `api_version`. Keep the token private.

- Open `http://127.0.0.1:<PORT>/docs` in a browser for the interactive OpenAPI explorer.
- Attach the desktop app to the running service. Set the token first; the app reads it from `DATAHORIZON_TOKEN`:

:::tabs[sync=os]
=== macOS
<!-- doc-test: skip reason="needs a running service and launches the desktop app" -->
```sh
export DATAHORIZON_TOKEN="<printed-token>"
./build/DataHorizon.app/Contents/MacOS/DataHorizon --connect http://127.0.0.1:<PORT> demo.dhwb
```
=== Windows
<!-- doc-test: skip reason="needs a running service and launches the desktop app" -->
```powershell
$env:DATAHORIZON_TOKEN = "<printed-token>"
.\build\Release\DataHorizon.exe --connect http://127.0.0.1:<PORT> demo.dhwb
```
=== Linux
<!-- doc-test: skip reason="needs a running service and launches the desktop app" -->
```sh
export DATAHORIZON_TOKEN="<printed-token>"
./build/DataHorizon --connect http://127.0.0.1:<PORT> demo.dhwb
```
:::

> [!IMPORTANT]
> External network binding is not available in this preview. The service listens only on `127.0.0.1`. DataHorizon clients ignore HTTP proxy settings and refuse redirects so the token and workbook data stay on your machine.

## Local Install Package (Optional)

To stage a local development install (Qt libraries deployed beside the app, service Python sources copied in), give an **absolute** install prefix:

<!-- doc-test: skip reason="needs a completed desktop build" -->
```sh
cmake --install build --prefix "$PWD/build/package"
python3 tests/package_smoke.py build/package
```

On Linux, and on macOS and Windows unless you stage a runtime, the installed app still uses a Python 3.11+ that you install separately (see [Selecting the Python Interpreter](#selecting-the-python-interpreter)).

### Windows: Bundled Runtime

On Windows x64 you can build a package that carries its own Python 3.13.18. Download the archive that `packaging/runtime-windows-x64.json` names, then run from a PowerShell window in the repository:

<!-- doc-test: skip reason="Windows packaging; needs Qt and a trusted runtime archive" -->
```powershell
python tools/stage_runtime.py --platform windows-x64 --archive C:\trusted\download.tar.gz --destination C:\new\runtime
cmake -S . -B build -DCMAKE_PREFIX_PATH="C:\Qt\6.8.3\msvc2022_64" -DDATAHORIZON_RUNTIME_ROOT="C:\new\runtime" -DCMAKE_INSTALL_PREFIX="C:\new\package"
cmake --build build --config Release --parallel
cmake --install build --config Release
python tests/package_smoke.py C:\new\package
```

The package then needs no other Python, and `bin\datahorizon-cli.exe` runs the [CLI](#using-the-cli-on-windows). It has no installer and is not signed.

### macOS: Bundled Runtime and Development Disk Image

On macOS 15+ with Apple Silicon you can build an app that carries its own Python:

1. Stage the pinned, checksum-verified CPython runtime with `tools/stage_runtime.py`. It also builds the pinned SQLite 3.55.0 for that runtime, which needs the Xcode command line tools and two source archives. Their addresses and checksums are in `packaging/sqlite/macos-arm64.json`.
2. Pass its location to CMake with `-DDATAHORIZON_RUNTIME_ROOT=<runtime-dir>`, then build and install.
3. Optionally package the installed app as a development disk image with `tools/macos_installer.py`.

<!-- doc-test: skip reason="macOS packaging; needs Qt and a trusted runtime archive" -->
```sh
python3 tools/stage_runtime.py --archive /trusted/download.tar.gz --destination /new/runtime \
  --sqlite /trusted/sqlite-amalgamation-3550000.zip --cpython /trusted/Python-3.13.18.tar.xz
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.8.3/macos" -DDATAHORIZON_RUNTIME_ROOT=/new/runtime -DCMAKE_INSTALL_PREFIX=/new/package
cmake --build build --parallel
cmake --install build
python3 tools/macos_installer.py --prefix /new/package --output /new/artifacts
```

A runtime-staged app differs from a plain build in three ways:

- **No separate Python is needed.** The app uses `DataHorizon.app/Contents/Resources/runtime/bin/python3` unless `DATAHORIZON_PYTHON` is set.
- **It includes a CLI launcher.** `DataHorizon.app/Contents/MacOS/datahorizon-cli` runs the managed CLI with the bundled runtime. It takes the same arguments as `python3 -m datahorizon.cli`, for example `/Applications/DataHorizon.app/Contents/MacOS/datahorizon-cli demo.dhwb info`.
- **It is ad-hoc signed only.** The disk image is not Developer ID signed or notarized, so Gatekeeper may block the first launch. Install it by copying `DataHorizon.app` to `Applications`.

## Uninstall & Clean Up

DataHorizon has no system installer. To remove it:

1. **Remove the app.** Delete the `build` directory and any install prefix you created. If you installed from the disk image, delete `DataHorizon.app` from `Applications`. A Linux install also adds `share/applications/datahorizon.desktop` and icons under its prefix.
2. **Remove per-user data**, if you no longer need it. Close DataHorizon first.

| Data | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Desktop view state and **DataHorizon Settings** (`views.ini`, `views.ini.ui.ini`) | `~/Library/Preferences/DataHorizon/DataHorizon/` | `%LOCALAPPDATA%\DataHorizon\DataHorizon\` | `~/.config/DataHorizon/DataHorizon/` |
| Untitled and recovery workbooks (`untitled-*.dhwb`), unresolved-operation records (`operation-*.json`), and unresolved-job records (`job-*.json`) | `~/Library/Application Support/DataHorizon/DataHorizon/recovery/` | `%APPDATA%\DataHorizon\DataHorizon\recovery\` | `~/.local/share/DataHorizon/DataHorizon/recovery/` |

Two more kinds of files can remain:

- **Background job journals** live in a hidden folder beside the workbook, named `.<workbook file name>.dhjobs` (for example `.Supplies.dhwb.dhjobs`). Delete one only when you no longer need its job history.
- **Saved query results** are spooled to `datahorizon-query-*` folders in the system temporary directory. The service deletes them when it stops normally.

> [!CAUTION]
> The `recovery` folder can hold your only copy of work in an untitled workbook. Open anything you need with **File → Recovery workbooks…** and save it with **File → Save** before you delete the folder.

The Windows paths were checked on a Windows 11 development machine. The macOS and Linux paths follow Qt's standard locations for the `DataHorizon` organization and application names. To reset preferences without deleting files, use **Reset Defaults** in **DataHorizon Settings** (**Tools → Settings…**; on macOS the item moves to the application menu).
