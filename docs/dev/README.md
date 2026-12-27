# Developer API Documentation

DataHorizon uses **Doxygen** to generate unified, searchable HTML developer
documentation across both the **Qt Widgets / C++17 desktop** (`desktop/`) and
the **Python 3 service, engine, SDK, and CLI** (`service/datahorizon/`).

For clang-tidy and cppcheck, see [static analysis](static-analysis.md).

## Prerequisites

- **Doxygen 1.9.3+** on `PATH` (optional for normal builds; required only for the
  `dev-docs` target).
- **Graphviz (`dot`)** *(optional)* — when present on `PATH`, CMake
  automatically enables interactive SVG class, collaboration, and include
  diagrams.

## Generating the docs

### Standalone (no Qt 6 or CMake required)

Requires **Python 3.11+** and **Doxygen 1.9.3+** on `PATH` (Graphviz `dot` is
detected automatically):

```sh
python3 tools/build_dev_docs.py --strict
```

To build the combined User Documentation + Doxygen Developer API site (matching
what is published to GitHub Pages, with Doxygen at `/dev/`):

```sh
python3 tools/build_docs.py --out build/docs --with-dev-docs --strict-dev-docs
```

### Via CMake

Configure CMake as usual, then build the `dev-docs` target:

```sh
cmake --build build --target dev-docs
```

The standalone and CMake builds write the HTML site to
`build/dev-docs/html/index.html` (gitignored); CMake writes any Doxygen
warnings to `build/dev-docs-warnings.log`.

- **Windows (PowerShell):** `Start-Process .\build\dev-docs\html\index.html`
- **macOS:** `open build/dev-docs/html/index.html`
- **Linux:** `xdg-open build/dev-docs/html/index.html`

## GitHub Pages Publishing

`.github/workflows/docs.yml` installs Doxygen and Graphviz on Ubuntu, builds
Doxygen via `tools/build_dev_docs.py --out build/dev-docs/html --strict`,
bundles it with the user docs via
`tools/build_docs.py --out build/docs --dev-docs-dir build/dev-docs/html`, and
publishes the combined static site to GitHub Pages (validating on pull requests
and deploying on pushes to `main`):

- **User documentation:** `/`
- **Developer API documentation (Doxygen):** `/dev/`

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
