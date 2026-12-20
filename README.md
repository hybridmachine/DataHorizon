# DataHorizon

DataHorizon is a native spreadsheet that stores workbooks in SQLite and runs
Python 3 code. The Qt Widgets/C++ desktop, managed CLI and Python SDK use the
same authenticated localhost REST service.

This is a **development preview**. The [latest full verification](docs/design/implementation-status.md#december-19-2026-verification)
covers automated macOS checks. Windows and Linux are desktop targets.
Cross-platform release qualification, physical input, screen-reader testing
and clean-machine installation remain open.

## What you can do

- **Edit sheets** with range operations, Undo/Redo, merged cells, hidden rows and columns,
  frozen panes, cell styles, custom number formats, charts, search and filters.
  Add hyperlinks and threaded comments, and view rich text. Use data validation for
  entry rules and conditional formatting to highlight values.
- **Calculate** with 495 functions from the Excel catalog, stored results and
  background recalculation. Formulas can use workbook-scoped and sheet-scoped names for
  ranges, expressions and `LAMBDA`, structured references to Excel tables,
  dynamic spills and protected fixed arrays.
- **Work with records** in structured SQLite tables with relationships and
  indexes. Run and save read-only queries or [review a managed SQL change](docs/user/content/guide/relational/sql-queries-and-views.md#changing-records-with-sql)
  to insert, update or delete records. Workbook macros and event rules can
  use `ctx.sql()` in the same transaction as their other edits.
- **Exchange data** with XLSX, ODS and CSV. Whole-workbook XLSX and ODS
  transfers support fixed arrays and defined names where representable.
  XLSX also supports a subset of dynamic arrays. Review conversion reports
  for changed or omitted features.

New files start at native format v9. This build supports
[versions 1 through 17](docs/design/native-format-v1.md). Managed writes
can upgrade older files. Saving a fixed array requires v17, and Undo keeps
the newer format. See the [compatibility limits](docs/design/compatibility-v0.md)
before sharing workbooks with older builds.

## Build and run

On macOS with Qt 6.12.0 installed in `~/Qt`, run the following from the repository root.

```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/Qt/6.12.0/macos" -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel
ctest --test-dir build --output-on-failure
open build/DataHorizon.app
```

The application requires Python 3.11+, CMake 3.24+ and Qt 6.8+ to build.
The service uses the Python standard library. Some optional tests use extra packages.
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
Python hooks. Independent SQLite tools can access native stored data directly.
They do not run DataHorizon's Python handlers or recalculation engine. Refreshing
externally edited data does not replay skipped change handlers.

DataHorizon provides general spreadsheet, relational, and programming capabilities.
Users define business workflows in their own code or external applications.

In the desktop application, Tools ▸ Python workspace opens a window beside the
sheet for writing workbook modules, picking cell references, naming cells,
approving code for the session, running macros and binding rules to edits. See
the [Python workspace guide](docs/design/python-workspace-guide.md).

## License direction

All DataHorizon components are licensed under GPLv3 only; see [COPYING](COPYING)
and [license scope and dependencies](LICENSES.md). Third-party dependencies retain
their own licenses. macOS runtime staging is documented in
[the distribution baseline](docs/design/macos-distribution.md).
