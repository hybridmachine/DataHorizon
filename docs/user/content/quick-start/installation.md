DataHorizon is currently distributed as a **local development preview** built from source. Both the C++ Qt 6 desktop application and the Python 3 service runtime require **zero third-party pip packages**.

## Prerequisites

| Dependency | Minimum Version | Notes |
| --- | --- | --- |
| **Python** | 3.11+ (with stdlib `sqlite3`) | Powers the shared localhost REST service, CLI, Python SDK, and formula engine. No `pip` packages needed. |
| **Qt 6** | 6.8+ (`Widgets`, `Network`, `Svg`, `Test`) | Powers the native cross-platform C++ desktop GUI. Verified locally with Qt 6.12.0 and in CI with Qt 6.8.3. |
| **CMake** | 3.24+ | Configures and builds the desktop executable and CTest suites. |
| **C++ Compiler** | C++17 (Apple Clang, MSVC, or GCC) | Compiles the Qt Widgets desktop target. |

> [!TIP]
> **Only need the CLI, Python SDK, or REST service?** You do not need Qt or CMake. Python 3.11+ alone runs the service, CLI, and Python client straight from the repository's `service/` directory.

## Build & Run the Desktop App

:::tabs[sync=os]
=== macOS
```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.12.0/macos" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
open build/DataHorizon.app
```
Replace `6.12.0` with your installed Qt 6.8+ version under `~/Qt`.
=== Windows
```powershell
cmake -S . -B build -DCMAKE_PREFIX_PATH="C:\Qt\6.8.3\msvc2022_64"
cmake --build build --config Release --parallel
ctest --test-dir build -C Release --output-on-failure
.\build\Release\DataHorizon.exe
```
Ensure Python 3.11+ is on `PATH` or pass `-DPython3_EXECUTABLE=...` to CMake.
=== Linux
```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.8.3/gcc_64" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
./build/DataHorizon
```
On headless Linux test environments, run GUI tests under `xvfb-run -a`.
:::

### Selecting the Python Interpreter

When launched normally, the desktop app starts a private, authenticated loopback service using the Python interpreter discovered at CMake configure time in isolated mode (`python3 -I -B -X utf8`). To override the interpreter at runtime (for example, to use an environment that contains libraries your own workbook Python macros import), set `DATAHORIZON_PYTHON`:

```sh
DATAHORIZON_PYTHON=/path/to/python3 open build/DataHorizon.app
```

## Run the CLI (No Build Required)

From the repository root, run the managed CLI directly with Python 3.11+:

```sh
PYTHONPATH=service python3 -m datahorizon.cli /tmp/example.dhwb create
PYTHONPATH=service python3 -m datahorizon.cli /tmp/example.dhwb set A1 '=SUM(7,13.5)'
PYTHONPATH=service python3 -m datahorizon.cli /tmp/example.dhwb read A1
```

In file mode, each CLI command automatically starts an owned loopback service, runs through the same managed REST engine as the desktop app, and shuts down cleanly when finished.

## Run a Standalone REST Service

You can also start a persistent loopback REST service and attach the desktop GUI, CLI, Python SDK, or your own tools to it:

```sh
python3 -I -B -X utf8 "$PWD/service/datahorizon/launch.py"
```

The first line printed to `stdout` contains JSON with the private loopback `url` (`http://127.0.0.1:<PORT>`) and bearer `token`. Keep the token private.

- Open `http://127.0.0.1:<PORT>/docs` in a browser for the interactive OpenAPI explorer.
- Attach the desktop GUI to a running service:

```sh
export DATAHORIZON_TOKEN="<printed-token>"
./build/DataHorizon.app/Contents/MacOS/DataHorizon --connect http://127.0.0.1:<PORT> /tmp/example.dhwb
```

> [!IMPORTANT]
> External network binding is disabled in the current local development preview. The service binds strictly to `127.0.0.1` (loopback) and clients disable HTTP proxies and reject redirects to protect tokens and workbook payloads.

## Local Install Package (Optional)

To stage a self-contained local development install (deploying Qt libraries and copying the service Python sources), provide an **absolute** install prefix:

```sh
cmake --install build --prefix "$PWD/build/package"
python3 tests/package_smoke.py build/package
```

Python remains a separate host dependency rather than a bundled runtime.
