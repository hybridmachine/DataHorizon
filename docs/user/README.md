# DataHorizon User Documentation

This directory holds the Markdown sources, HTML templates, CSS/JS assets, inline SVG diagrams, and high-DPI desktop screenshots for DataHorizon's self-contained online HTML documentation.

## Build the HTML Documentation

Requires **Python 3.11+** only (zero pip dependencies). From the repository root:

```sh
python3 tools/build_docs.py
```

By default, the static HTML site is written to `build/docs/` and automatically validated (checking for zero broken relative links, zero missing `#anchor` targets, zero missing images, and zero external CDN/script/font dependencies).

Use `--out` to build into a custom deployment folder, and `--with-dev-docs` (requires Doxygen on `PATH`, plus optional Graphviz `dot`) to bundle the Doxygen Developer API site under `dev/`:

```sh
python3 tools/build_docs.py --out dist/docs
python3 tools/build_docs.py --out dist/docs --with-dev-docs
```

## Preview Locally

Serve the built site with Python's built-in HTTP server:

```sh
python3 -m http.server --directory build/docs 8080
```

Then open `http://127.0.0.1:8080/` in your browser (and `/dev/` if built with `--with-dev-docs`). Because every link is strictly relative and the search index ships in both JSON and JS (`assets/search-index.js`), you can also open `build/docs/index.html` directly via `file://` for offline viewing.

## Hosting Online

The generated `build/docs/` folder is a 100% self-contained static website:

- **GitHub Pages:** `.github/workflows/docs.yml` builds and publishes both the User Documentation (at `/`) and the Doxygen Developer API Documentation (at `/dev/`) on pushes to `main`. All links are relative, so both root domains (`https://docs.example.com/`) and project subpaths (`https://<user>.github.io/DataHorizon/`) work without configuration changes.
- **Static Web Hosts / CDNs:** Upload `build/docs/` directly to Netlify, Cloudflare Pages, Amazon S3, Nginx, Apache, or Caddy.

## Refreshing Desktop Screenshots

To regenerate the 8 high-DPI screenshots from the built Qt 6 desktop app:

```sh
cmake --build build --target doc_screenshots --parallel
QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=2 ./build/doc_screenshots docs/user/assets/img
```

## Running Documentation Verification Tests

```sh
PYTHONPATH=service python3 -m unittest tests.test_docs_build -v
```

## License

All documentation sources, templates, build scripts, and generated HTML are licensed under **GPL-3.0-only**; see [COPYING](../../COPYING) and [LICENSES.md](../../LICENSES.md).
