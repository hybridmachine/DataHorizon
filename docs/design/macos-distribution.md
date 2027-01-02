# macOS runtime and distribution baseline

Task 9 applies the owner's GPL-3.0-only decision to all DataHorizon components.
The shared execution engine stays in the service. The existing standard-library
HTTP service remains a bounded localhost development service; this runtime
increment does not qualify external TLS/mTLS binding or close M8 hardening.

The initial distribution target is macOS 15+ on Apple Silicon. Qt 6.12.0 builds
set a 15.0 deployment target explicitly instead of inheriting the build host's
macOS version. Windows, Linux, Intel Macs and a universal binary are deferred.

Python is CPython 3.13.18, GIL enabled, from Astral python-build-standalone release
20261026. [Its documentation](https://docs.astral.sh/python-build-standalone/distributions/)
describes the relocatable install-only archive. The pinned manifest identifies
both install-only and full provenance archives. SHA-256 is verified before
extracting or executing the runtime. Staging refuses existing destinations and
escaping archive members/symlinks. The corresponding full archive supplies
Python build metadata and dependency license texts, retained with Qt source
attributions/SBOMs and source archive hashes in `packaging/`.

```sh
python3 tools/stage_runtime.py --archive /trusted/download.tar.gz --destination /new/runtime \
  --sqlite /trusted/sqlite-amalgamation-3550000.zip --cpython /trusted/Python-3.13.18.tar.xz
cmake -S . -B build -DCMAKE_PREFIX_PATH=/path/to/Qt/6.12.0/macos -DDATAHORIZON_RUNTIME_ROOT=/new/runtime -DCMAKE_INSTALL_PREFIX=/new/package
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure
cmake --install build
python3 tests/package_smoke.py /new/package
```

## SQLite

The app uses SQLite 3.55.0, although the Python download has 3.53.1 compiled into
its interpreter. `tools/build_sqlite.py` builds Python's own `_sqlite3` module from
the sources of CPython 3.13.18, with the SQLite source inside it, and writes it with
a small manifest to `lib/datahorizon-sqlite` in the runtime. `tools/stage_runtime.py`
runs this build and refuses to stage a runtime without it. The sources, checksums
and compile options are pinned in `packaging/sqlite/macos-arm64.json`.

- **Verified sources.** Both archives are compared with their SHA-256 before they are
  opened. Only the sources of the module and SQLite are extracted. Nothing from an
  archive or from the runtime is run.
- **The build.** ARM64, macOS 11.0 or later like the interpreter, and no library
  besides the one of the system. The same Xcode gives the same bytes. Another version of Xcode can
  give other bytes, because SQLite records the compiler.
- **One SQLite in a process.** Two running copies can break each other's file locks.
  Staging adds `packaging/sqlite/sitecustomize.py` to the standard library of the
  runtime. Python runs it at every start, also with `-I`, in workers and in a virtual
  environment. `import sqlite3` then uses the module, and the copy in the
  interpreter does not start. The module exports only its start function.
- **Checks when `datahorizon` is imported.** `datahorizon/__init__.py` calls
  `sqlite_runtime.install` first. It compares the module with the SHA-256 in its
  manifest and registers it if the start file did not run. That happens with `python -S`,
  or when another `sitecustomize` comes first on the path.
- **No other SQLite instead.** A module that is damaged or missing is an error. So is a
  missing folder in a runtime whose `DATAHORIZON-RUNTIME.json` names a SQLite version, and
  a program that loaded another copy first.
- **Limits for scripts** that use the Python of the app. The app itself is not affected.
  - A script that never imports `datahorizon` gets no checksum check. A script that
    imports `sqlite3` first loads the module before the check.
  - The start file does not run with `python -S`, or when another `sitecustomize` comes
    first on the path. A script that never imports `datahorizon` then gets the SQLite
    inside Python.
  - The start file hides a `sitecustomize.py` in `site-packages`, also in a virtual
    environment made from this Python.
- **Signing.** A signature changes the module. `tools/macos_candidate.py` signs it
  with the other binaries, and only if it still matches its manifest. It then writes the
  new checksum, before it signs the app that seals both files.

Any other interpreter keeps its own SQLite. That is so for everyone who
runs from source, and for the Linux package until it has a bundled Python. The
[Windows package](windows-distribution.md) has one, with SQLite 3.53.1.

SQLite 3.55 has the same Python API and features as 3.53.1, with these differences.
The limit of 100 on the depth of an expression now also counts nested subqueries and
chains of `WITH` queries. One statement can use at most 50,000 cursors when it has a
`WITH` query.

## The installed app

The app resolves its sibling `Resources/runtime/bin/python3` before external
Python. Its service starts with isolated mode and an explicit trusted launcher;
spawned hooks/calculations use that interpreter. `Contents/MacOS/datahorizon-cli`
provides the installed CLI with the same isolated runtime and relocated service
root. External SDK programs may still use their own supported Python to call
REST. Ordinary direct SQLite remains a separate explicitly bypassing path.

This is a development distribution baseline. The original Task 9 run had
no valid signing identity. On December 27, 2026 a local copy was signed with a
Developer ID. All 30 binaries were signed, the app loaded its own SQLite 3.55.0 with
the hardened runtime, and the package check passed. It was built before the correction
of the stop signal. That copy was not notarized and not tried on a clean Mac. Notarization
and actual clean-system acceptance remain pending. The artifact must include
exact DataHorizon source, and `SOURCES.md` must link to the exact source of every
bundled dependency next to the download.

The combined implementation passes 223 Qt checks, 464 Python tests (19 optional
skips), the resource-signature regression and installed GUI/managed CLI/SDK smoke
with bundled CPython 3.13.18 / SQLite 3.53.1 and developer PATH removed. The
initial runtime source passed all three hosted macOS jobs in [run 42555956850](https://github.com/hybridmachine/DataHorizon/actions/runs/42555956850);
downloaded JSON and screenshots were reviewed. The [source record](evidence/task9-verification.json)
distinguishes initial hosted and integrated local evidence. Task 9's documented
runtime/licensing baseline is complete; it does not close production or release
gates.

The integrated source also passes all three hosted macOS jobs in
[run 42559302708](https://github.com/hybridmachine/DataHorizon/actions/runs/42559302708),
including the bounded accessibility tier and bundle-signature regression.
