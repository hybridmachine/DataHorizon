# DataHorizon

DataHorizon is a native spreadsheet application in early development, combining
SQLite storage with Python 3 programmability. The desktop GUI uses Qt Widgets
with C++ on Windows, macOS, and Linux. GUI, managed CLI, Python SDK, and external
integrations share application behavior through a REST service.

The repository now includes a Qt Widgets/C++ desktop, SQLite engine, authenticated
localhost REST service, Python client and managed CLI. The local development
preview supports spreadsheet editing, bounded views, 495 Excel functions with a
stored calculation engine, native sheet geometry (merged cells, row/column sizes
and defaults, hidden rows/columns with `SUBTOTAL`/`AGGREGATE`, `64×26` frozen
panes, hidden sheets, and tab colors), wider cell styles (half-point sizes,
underline/strikethrough/super/subscript, 18 pattern and linear/path gradient
fills, all 14 border styles with colors and diagonals, rotation/stacked text,
and RLE row/column default styles), custom number-format codes (ECMA-376 built-ins
`0–49`, multi-section codes, section colors, and live preview), formula reach
(native error-literal cells, workbook/sheet-scoped range & expression/`LAMBDA`
defined names, Excel tables with ECMA-376 structured references, and AutoFilter),
range operations, Undo/Redo, charts, structured SQLite tables, read-only SQL views,
workbook Python modules/hooks, list projections, search, and XLSX/ODS/CSV
interchange. The full implementation plan is still in progress; comments/hyperlinks,
data validation, conditional formatting, legacy CSE / M365 dynamic-array
interchange, and cross-platform release qualification remain ahead.

## Build and run

With Qt installed in `~/Qt` on macOS:

```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.12.0/macos" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
open build/DataHorizon.app
```

Python 3.11+, CMake 3.24+ and Qt 6.8+ are required. No pip dependencies are needed.
See [development instructions](docs/design/development.md) for CLI, Python,
service operation, install smoke and the Supplies walkthrough.

## Start here

- [User documentation (HTML site & Quick Start)](docs/user/README.md)
- [Developer API documentation (Doxygen)](docs/dev/README.md)
- [Design overview and document map](docs/design/README.md)
- [Implementation plan](docs/design/implementation-plan.md)
- [Implementation status and evidence](docs/design/implementation-status.md)
- [Initial accepted contracts](docs/design/initial-contracts.md)
- [Development compatibility](docs/design/compatibility-v0.md)
- [Wireframe notes and interaction proposals](docs/design/ui-wireframes.md)
- [Contributor and agent guidance](AGENTS.md)

## PDF documents

- [Everyday spreadsheet user stories](output/pdf/datahorizon-everyday-spreadsheet-user-stories.pdf)
- [Desktop UI wireframes](output/pdf/datahorizon-ui-wireframes.pdf)
- [Implementation plan](output/pdf/datahorizon-implementation-plan.pdf)

## Access and programmability

Managed operations use the shared execution engine and applicable workbook
Python hooks. Independent SQLite tools can access native stored data directly;
they do not run DataHorizon's Python handlers or recalculation engine. Refreshing
externally edited data does not replay skipped change handlers.

DataHorizon provides general spreadsheet, relational, and programming capabilities.
Users define business workflows in their own code or external applications.

In the desktop application, Tools ▸ Python workspace opens a window beside the
sheet for writing workbook modules, picking cell references, naming cells,
approving code for the session, running macros and binding rules to edits. See
the [Python workspace guide](docs/design/python-workspace-guide.md); it is part
of the local development preview, not a qualified release.

## License direction

All DataHorizon components are licensed under GPLv3 only; see [COPYING](COPYING)
and [license scope and dependencies](LICENSES.md). Third-party dependencies retain
their own licenses. macOS runtime staging is documented in
[the distribution baseline](docs/design/macos-distribution.md).
