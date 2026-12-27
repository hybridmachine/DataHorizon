<!-- raw-html -->
<section class="hero">
  <div>
    <span class="hero-eyebrow">Local Development Preview · GPL-3.0-only</span>
    <h1>Spreadsheets backed by SQLite &amp; Python 3</h1>
    <p>Work in a familiar desktop spreadsheet whose workbooks are SQLite files. When a sheet outgrows the grid, move its data into typed tables, query it with SQL, and automate it with Python. The desktop app, CLI, Python SDK, and REST API all use the same engine, so a change behaves the same way wherever it comes from.</p>
    <div class="hero-actions">
      <a class="btn btn-primary" href="@root/quick-start/first-workbook.html">Quick Start (10 min)</a>
      <a class="btn btn-secondary" href="@root/quick-start/installation.html">Build &amp; Launch</a>
      <a class="btn btn-secondary" href="@root/reference/functions.html">{{count:functions}} Formula Functions</a>
    </div>
  </div>
  <div class="hero-shot">
    <img src="@root/assets/img/workspace-supplies.png" width="2720" height="1560" alt="DataHorizon desktop app showing the Supplies workbook, with the Command Band at the top, the Workbook dock on the left, and the spreadsheet grid">
  </div>
</section>
<!-- /raw-html -->

> [!NOTE]
> **Development preview:** DataHorizon is a local development preview that you build from source (a Qt 6.8+ C++ desktop app and a Python 3.11+ service with no third-party packages). It is not a signed release. [Compatibility & Limits](@root/reference/compatibility-and-limits.html) lists what this preview supports and its measured limits.

## What You Can Do

<!-- raw-html -->
<div class="card-grid">
  <a class="feature-card" href="@root/guide/spreadsheets/formulas-and-calculation.html">
    <span class="card-tag tag-emerald">Spreadsheets &amp; Formulas</span>
    <h3>Build spreadsheets with familiar formulas</h3>
    <p>Enter typed data, write formulas with {{count:functions}} Excel-compatible functions, name ranges, filter lists without reordering stored rows, and chart the results.</p>
  </a>
  <a class="feature-card" href="@root/guide/relational/structured-tables.html">
    <span class="card-tag tag-sapphire">Tables &amp; SQL</span>
    <h3>Turn a sheet into a real database table</h3>
    <p>Promote a range to a typed table, link tables with relationships that reject orphan records, and answer questions with read-only SQL queries you can save and rerun.</p>
  </a>
  <a class="feature-card" href="@root/guide/relational/join-sheets-and-build-views.html">
    <span class="card-tag tag-sapphire">Tables &amp; SQL</span>
    <h3>Join sheets into live views</h3>
    <p>Combine ranges and tables from different sheets, filter and total them in a wizard or in SQL, and get a read-only view that you can refresh, chart, and export.</p>
  </a>
  <a class="feature-card" href="@root/guide/python/python-workspace.html">
    <span class="card-tag tag-amber">Python 3 &amp; APIs</span>
    <h3>Automate with Python you approve</h3>
    <p>Write macros and validation rules in the Python workspace. Code runs only after you approve it, and a failing rule rolls back the whole edit. Scripts can drive the same workbook through the CLI, SDK, or REST API.</p>
  </a>
</div>
<!-- /raw-html -->

## Where to Start

<!-- raw-html -->
<div class="card-grid two-col">
  <a class="feature-card" href="@root/quick-start/installation.html">
    <span class="card-tag tag-emerald">Step 1</span>
    <h3>Build &amp; Launch</h3>
    <p>Build the desktop app on macOS, Windows, or Linux with CMake, Qt 6.8+, and Python 3.11+, or run the CLI with Python alone.</p>
  </a>
  <a class="feature-card" href="@root/quick-start/first-workbook.html">
    <span class="card-tag tag-emerald">Step 2</span>
    <h3>Your First Workbook in 10 Minutes</h3>
    <p>Create <code>Supplies.dhwb</code>: enter data, add formulas, format numbers, filter a list, and insert a chart.</p>
  </a>
  <a class="feature-card" href="@root/quick-start/tour-of-the-interface.html">
    <span class="card-tag tag-violet">Step 3</span>
    <h3>Tour of the Interface</h3>
    <p>Find your way around the Command Band, the Workbook dock, the formula bar and Function Helper, the Chart panel, and the Command Palette.</p>
  </a>
  <a class="feature-card" href="@root/quick-start/core-concepts.html">
    <span class="card-tag tag-sapphire">Step 4</span>
    <h3>How DataHorizon Works</h3>
    <p>Learn how workbooks are stored, how DataHorizon differs from editing the SQLite file directly, how Undo works, and why Python code stays off until you approve it.</p>
  </a>
</div>
<!-- /raw-html -->

## Reference

<!-- raw-html -->
<div class="card-grid" data-ref-grid>
  <a class="feature-card" href="@root/reference/functions.html">
    <span class="card-tag tag-emerald">Generated</span>
    <h3>Formula Functions</h3>
    <p>Search all {{count:functions}} implemented functions by name or category, and see which {{count:unmatched_functions}} Excel functions are not available yet.</p>
  </a>
  <a class="feature-card" href="@root/reference/cli-reference.html">
    <span class="card-tag tag-petrol">Generated</span>
    <h3>CLI Reference</h3>
    <p>Every command and option for scripting workbooks from a terminal, with or without a running service.</p>
  </a>
  <a class="feature-card" href="@root/reference/rest-api-reference.html">
    <span class="card-tag tag-violet">Generated</span>
    <h3>REST API Reference</h3>
    <p>The {{count:api_endpoints}} REST endpoints, generated from DataHorizon's OpenAPI specification. A running service also serves an interactive explorer at <code>/docs</code>.</p>
  </a>
  <a class="feature-card" href="@root/reference/keyboard-shortcuts.html">
    <span class="card-tag tag-petrol">Reference</span>
    <h3>Keyboard Shortcuts</h3>
    <p>Shortcuts for macOS, Windows, and Linux, including the ones that differ between platforms.</p>
  </a>
  <a class="feature-card" href="@root/reference/error-codes.html">
    <span class="card-tag tag-petrol">Reference</span>
    <h3>Error Codes</h3>
    <p>What each error code means, whether your change was applied, and what to do next.</p>
  </a>
  <a class="feature-card" href="@root/guide/interop/troubleshooting.html">
    <span class="card-tag tag-petrol">Help</span>
    <h3>Troubleshooting</h3>
    <p>Fixes for common problems: the wrong Python, files that will not open, timeouts, and where DataHorizon keeps its files.</p>
  </a>
<!-- dev-docs-card -->
</div>
<!-- /raw-html -->
