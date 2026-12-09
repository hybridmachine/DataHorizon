<!-- raw-html -->
<section class="hero">
  <div>
    <span class="hero-eyebrow">Local Development Preview · GPL-3.0-only</span>
    <h1>Spreadsheets backed by SQLite &amp; Python 3</h1>
    <p>Start with a familiar native desktop spreadsheet, then grow seamlessly into structured SQLite tables, read-only SQL queries, charts, and transactional Python automation—all powered by one shared REST execution engine.</p>
    <div class="hero-actions">
      <a class="btn btn-primary" href="@root/quick-start/first-workbook.html">Quick Start (10 min)</a>
      <a class="btn btn-secondary" href="@root/quick-start/installation.html">Build &amp; Launch</a>
      <a class="btn btn-secondary" href="@root/reference/functions.html">495 Formula Functions</a>
    </div>
  </div>
  <div class="hero-shot">
    <img src="@root/assets/img/workspace-supplies.png" width="2720" height="1560" alt="DataHorizon modernized desktop interface showing the Supplies workbook with Command Band, Workbook Navigator, and formatted spreadsheet grid">
  </div>
</section>
<!-- /raw-html -->

> [!NOTE]
> **Development Preview Notice:** DataHorizon is currently a working local development preview built from source (Qt 6.8+ C++ desktop + Python 3.11+ zero-dependency service). It is not yet a signed cross-platform release. See [Compatibility & Limits](@root/reference/compatibility-and-limits.html) for exact preview tiers and verified limits.

## Three Native Pillars, One Shared Engine

<!-- raw-html -->
<div class="card-grid">
  <a class="feature-card" href="@root/guide/spreadsheets/formulas-and-calculation.html">
    <span class="card-tag tag-emerald">Spreadsheets &amp; Formulas</span>
    <h3>Familiar Grid + 495 Excel Functions</h3>
    <p>Typed cells, clickable formula references, inline Function Helper, Dynamic Arrays, <code>LET</code>/<code>LAMBDA</code>, defined names, Excel tables &amp; structured references, AutoFilter, custom number formats, wider cell styles, sheet geometry, charts, and a native stored calculation engine.</p>
  </a>
  <a class="feature-card" href="@root/guide/relational/structured-tables.html">
    <span class="card-tag tag-sapphire">Tables &amp; SQL</span>
    <h3>Structured SQLite Tables &amp; Views</h3>
    <p>Promote sheet ranges to typed tables, enforce <code>RESTRICT</code> foreign keys, run parameterized SQLite <code>SELECT</code> queries, and keep direct SQLite access callback-free.</p>
  </a>
  <a class="feature-card" href="@root/guide/python/python-workspace.html">
    <span class="card-tag tag-amber">Python 3 &amp; APIs</span>
    <h3>Safe, Transactional Automation</h3>
    <p>Write macros and event rules in the side-by-side Python Workspace, approve exact code fingerprints explicitly, or automate via CLI, Python SDK, and OpenAPI REST.</p>
  </a>
</div>
<!-- /raw-html -->

## Where to Start

<!-- raw-html -->
<div class="card-grid two-col">
  <a class="feature-card" href="@root/quick-start/installation.html">
    <span class="card-tag tag-emerald">Step 1</span>
    <h3>Build &amp; Launch</h3>
    <p>Compile DataHorizon on macOS, Windows, or Linux with CMake, Qt 6.8+, and Python 3.11+—zero pip packages required.</p>
  </a>
  <a class="feature-card" href="@root/quick-start/first-workbook.html">
    <span class="card-tag tag-emerald">Step 2</span>
    <h3>Your First Workbook in 10 Minutes</h3>
    <p>Build <code>Supplies.dhwb</code> with typed numbers, formulas, formatting, a filtered list view, and an interactive chart.</p>
  </a>
  <a class="feature-card" href="@root/quick-start/tour-of-the-interface.html">
    <span class="card-tag tag-violet">Step 3</span>
    <h3>Tour of the Desktop Interface</h3>
    <p>Explore the modernized Command Band, Workbook Navigator, Function Helper, Chart Design tab, Table &amp; SQL workbench, and ⌘K Command Palette.</p>
  </a>
  <a class="feature-card" href="@root/quick-start/core-concepts.html">
    <span class="card-tag tag-sapphire">Step 4</span>
    <h3>How DataHorizon Works</h3>
    <p>Understand native <code>.dhwb</code> SQLite storage, Managed vs. Direct SQLite access, explicit cell typing, and inert-by-default Python approval.</p>
  </a>
</div>
<!-- /raw-html -->

## Quick Reference Jumps

<!-- raw-html -->
<div class="card-grid" data-ref-grid>
  <a class="feature-card" href="@root/reference/functions.html">
    <span class="card-tag tag-emerald">Auto-Generated</span>
    <h3>Formula Function Catalog (495)</h3>
    <p>Search and filter every implemented function across all 15 Excel categories, plus the 37-function exclusion appendix.</p>
  </a>
  <a class="feature-card" href="@root/reference/cli-reference.html">
    <span class="card-tag tag-petrol">Auto-Generated</span>
    <h3>CLI Command Reference</h3>
    <p>All 48 subcommands for managed file mode, attached service mode, geometry &amp; styles, sheet tables &amp; AutoFilter, custom format previews, JSON bulk scripting, charts, tables, and <code>direct-sql</code>.</p>
  </a>
  <a class="feature-card" href="@root/reference/rest-api-reference.html">
    <span class="card-tag tag-violet">Auto-Generated</span>
    <h3>REST API Reference</h3>
    <p>Static reference generated straight from DataHorizon's OpenAPI 3.0 specification, complementing the live <code>/docs</code> explorer.</p>
  </a>
<!-- dev-docs-card -->
</div>
<!-- /raw-html -->
