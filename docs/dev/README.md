# Developer API Documentation

DataHorizon uses **Doxygen** to generate unified, searchable HTML developer
documentation across both the **Qt Widgets / C++17 desktop** (`desktop/`) and
the **Python 3 service, engine, SDK, and CLI** (`service/datahorizon/`).

## Prerequisites

- **Doxygen 1.9.3+** on `PATH` (optional for normal builds; required only for the
  `dev-docs` target).
- **Graphviz (`dot`)** *(optional)* — when present on `PATH`, CMake
  automatically enables interactive SVG class, collaboration, and include
  diagrams.

## Generating the docs

Configure CMake as usual, then build the `dev-docs` target:

```sh
cmake --build build --target dev-docs
```

The generated site is written to `build/dev-docs/html/index.html` (gitignored),
and any Doxygen warnings are written to `build/dev-docs-warnings.log`.

- **Windows (PowerShell):** `Start-Process .\build\dev-docs\html\index.html`
- **macOS:** `open build/dev-docs/html/index.html`
- **Linux:** `xdg-open build/dev-docs/html/index.html`

## Writing doc comments

- **C++ headers (`desktop/*.h`)**: Use standard `/** ... */` or `///` Doxygen
  comments with `@ingroup` (`desktop_core`, `desktop_grid`, `desktop_ui`,
  `desktop_features`) for public classes, structs, namespaces, signals, and
  non-trivial methods.
- **Python modules (`service/datahorizon/*.py`)**: Standard Python docstrings
  (`"""..."""`) are parsed natively via `PYTHON_DOCSTRING = YES`.
- Keep Doxygen warnings clean by checking `build/dev-docs-warnings.log` after
  updating comments or headers.

## Related documentation

- [Design documentation map](../design/README.md)
- [User documentation site](../user/README.md)
