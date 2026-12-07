This page summarizes DataHorizon's **Local Development Preview** compatibility surface, native SQLite format versions, measured budgets, and documented preview boundaries.

## Native SQLite Format Versions (v1 – v11)

New workbooks start at **native format v9** and upgrade transactionally to **v10** or **v11** on the first managed write that uses sheet geometry (v10) or wider cell styles / row-column default styles (v11). Undo never downgrades a format version. Read-only opens on older formats use a private temporary calculation store deleted on close without writing the file.

| Format Version | Capabilities Introduced |
| --- | --- |
| **v1** | Sparse typed cells, formulas, direct cell styles, sheets, durable operation receipts |
| **v2** | Native explicit ISO `date`, `time`, and `datetime` input kinds |
| **v3** | Declared list scopes and portable workbook view metadata (`dh_objects`) |
| **v4** | Structured SQLite tables, constraints, relationships, indexes, and saved read-only SQL views |
| **v5** | Stored inert Python modules and typed scalar macro declarations |
| **v6** | Workbook Names and Python event bindings |
| **v7** | Unmaintained cell-reference tracking for degraded imported formulas |
| **v8** | Native Chart objects (6 types, sheet/table/query sources, anchor/size/z-order) |
| **v9** | Persistent derived calculation store (`dh_calc_*`), 64-row sum-mode SHA-256 input digests, and recoverable background calculation worker |
| **v10** | Native sheet geometry in `dh_objects`: merged cells (`merges`), RLE row/column sizes, sheet defaults, hidden rows/columns (`SUBTOTAL`/`AGGREGATE`-aware), `64×26` frozen panes, sheet visibility, and tab colors |
| **v11** *(current)* | Wider cell styles (`1–409` pt half-point sizes, underline/strike/super/subscript, 18 pattern & linear/path gradient fills, all 14 border styles + per-edge colors + diagonals, extended alignments, indent, rotation, stacked text, shrink-to-fit) and per-sheet RLE row/column default styles (`sheet_styles`) |

## Documented Size & Execution Budgets

| Subsystem | Current Limit / Budget |
| --- | --- |
| **Single cell source (text or formula)** | Up to **64 KiB** UTF-8 |
| **Formula parser** | Up to **1,024 tokens** and **128** syntax nesting depth |
| **Formula evaluation** | Up to **4,194,304** stored cells read per formula; **8 MiB** one-at-a-time input budget; bounded by calling operation's time budget (`0.25 s` default read / `2 s` extended / background jobs) |
| **v9+ stored calculation index** | Up to **140,000** linked formulas in memory (`CALCULATION_VERSION = 9`) |
| **Sheet geometry (v10)** | Up to **10,000 merges/sheet** (**65,536/workbook**), **16,384** RLE size/hidden ranges per axis, **64 × 26** frozen panes, **2,048** `dh_objects` rows (**16 MiB** aggregate) |
| **Wider styles & `sheet_styles` (v11)** | Up to **4,096** distinct palette styles and **16,384** RLE style ranges per axis per sheet (**512 KiB** per object); **65,536** XLSX/ODS import style table entries; **64,000** distinct XLSX export `cellXfs` (measured under `10 s` and `256 MiB` RSS) |
| **Clipboard (Copy / Cut / Paste)** | Up to **10,000 cells** and **4 MiB** JSON payload (3 MiB plain-text record paste) |
| **CSV preview** | Up to **10,000 records**, **10,000 fields**, **3 MiB** raw/decoded UTF-8, **4 MiB** JSON payload |
| **Inline JSON requests / responses** | **4 MiB** maximum payload (use staged upload/export jobs for whole-workbook XLSX/ODS) |
| **Charts** | `64 × 48` px to `4096 × 4096` px; up to **64 charts** imported per workbook, **64 series** per chart, **1,000 slices** per pie chart, and **30 s** resolve/render job budget |
| **Python workbook code** | Up to **16 modules**, **32 macros** per module, **32 parameters** per macro; **128 KiB** per module source, **256 KiB** serialized module, **2 MiB** total code metadata; **4,096 cells** per `ctx.values()` call |
| **Relational table/query export** | Up to **10,000 values** (including headers) and **4 MiB** response in the initial relational export tier |

## Feature & Interchange Matrix

| Feature | Native `.dhwb` | XLSX | ODS | CSV |
| --- | --- | --- | --- | --- |
| **495 Excel worksheet functions** | Full | Full (`_xlfn.` mapped) | Mapped (`COM.MICROSOFT.*` / OpenFormula) | Values only |
| **37 unimplemented Excel functions** | Preserved verbatim (`#NAME?` if evaluated) | Preserved with `_xlfn.`; `mixed` keeps cached value | Preserved / cached by mode | Values only |
| **Dynamic Arrays & `LET`/`LAMBDA`** | Evaluated on read (unstorable in v9) | `_xlfn.` formula export | Mapped where supported; reported otherwise | Values only |
| **Wider cell styles & row/col defaults (v11)** | Full | Full round-trip (theme/indexed RGB resolved, named styles flattened) | Full ODF 1.3 equivalents (patterns/dash-dot approximations reported) | Omitted |
| **Sheet geometry (merges, sizes, hidden, frozen, tab colors, v10)** | Full | Full round-trip | Full round-trip | Omitted |
| **Charts (sheet ranges)** | Full (6 types) | Native DrawingML | Native ODS chart object | Omitted |
| **Charts (table / query sources)** | Full | Skipped (`chart.skipped`) | Skipped (`chart.skipped`) | Omitted |
| **Structured tables, relationships & SQL views** | Full | Omitted & reported | Omitted & reported | Omitted |
| **Python modules, macros, names & bindings** | Full (inert until approved) | Omitted & reported | Omitted & reported | Omitted |

## Explicit Preview Caveats & Open Roadmap

- **Excel calendar & UTC clock:** DataHorizon uses the real Gregorian calendar (serial 60 / `1900-02-29` returns `#NUM!`; exact parity with Excel for all dates ≥ `1900-03-01`) and a UTC snapshot clock for `TODAY()` / `NOW()`.
- **Locale-invariant parsing:** Formula functions (`DATEVALUE`, `TIMEVALUE`, `VALUE`, `DOLLAR`, `TEXT`) use invariant English / UTF-8 formatting rather than sniffing host OS locales.
- **Formulas & Workbook Names:** Workbook Names resolve in Python `ctx.*`, event binding scopes, and the grid Address Box; named ranges and structured table references inside worksheet formulas remain future work.
- **Not yet in this preview:** Custom Python worksheet functions (UDFs), managed SQL write statements (`INSERT`/`UPDATE`/`DELETE` via SQL), opt-in network binding (TLS/mTLS), multi-user concurrent editing, and signed cross-platform release installers.
