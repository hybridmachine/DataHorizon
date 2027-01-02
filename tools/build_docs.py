#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Zero-dependency static HTML documentation generator for DataHorizon.

Reads Markdown guides from ``docs/user/content/`` plus live codebase metadata
from ``service/datahorizon/`` (the live formula function catalog, CLI parser,
OpenAPI 3.0 specification, and Python client SDK) and emits a self-contained
static HTML site with relative links, client-side search, light/dark theme
support, and link/portability validation.

Counts and versions that would otherwise drift (function totals, CLI command
count, format versions, ...) are written as ``{{count:functions}}``-style build
tokens in Markdown, ``site.json`` and the page template; see ``doc_tokens()``.
"""

from __future__ import annotations

import argparse
import ast
import datetime
import html
import inspect
import json
import os
import re
import shutil
import string
import struct
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_USER_DIR = REPO_ROOT / "docs" / "user"
DEFAULT_OUT_DIR = REPO_ROOT / "build" / "docs"
SERVICE_DIR = REPO_ROOT / "service"
DESKTOP_DIR = REPO_ROOT / "desktop"

if str(SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICE_DIR))

# Live volatile-function registry (v9+ calculation store contract); never hand-copied.
from datahorizon.formulas import VOLATILE_FUNCTIONS  # noqa: E402

DYNAMIC_ARRAY_FUNCTIONS = frozenset({
    "FILTER", "SORT", "SORTBY", "UNIQUE", "SEQUENCE", "RANDARRAY",
    "TEXTSPLIT", "HSTACK", "VSTACK", "TOCOL", "TOROW", "WRAPCOLS",
    "WRAPROWS", "TAKE", "DROP", "CHOOSEROWS", "CHOOSECOLS", "EXPAND",
    "GROUPBY", "PIVOTBY", "FREQUENCY", "LINEST", "LOGEST", "TREND",
    "GROWTH", "MMULT", "MINVERSE", "MUNIT", "TRANSPOSE", "MAKEARRAY",
    "MAP", "BYROW", "BYCOL", "SCAN", "REDUCE", "REGEXEXTRACT", "FILTERXML",
})

UNMATCHED_EXCEL_GROUPS: list[tuple[str, list[str], str]] = [
    ("OLAP Cubes", ["CUBEKPIMEMBER", "CUBEMEMBER", "CUBEMEMBERPROPERTY", "CUBERANKEDMEMBER", "CUBESET", "CUBESETCOUNT", "CUBEVALUE"],
     "Requires an external SQL Server Analysis Services (SSAS) / Power Pivot OLAP Data Model. Use SQLite tables, saved SQL queries, and Python macros instead."),
    ("Microsoft 365 Dot Functions", [".GetFieldNames()", ".GetFields()", ".GetFieldValues()", ".HasField()", ".RemoveFields()", ".SetEntityText()", ".SetFields()", ".SetIcon()", ".SetNumberFormat()"],
     "Proprietary Microsoft 365 nested cell-entity model. Use structured SQLite tables and relationships in DataHorizon."),
    ("Rich Entities & Value Formatting", ["ENTITY", "FIELDVALUE", "FORMATNUMBER"],
     "Constructors and accessors for Microsoft 365 Rich Entities / Linked Data Types."),
    ("Cloud AI & Market APIs", ["STOCKHISTORY", "DETECTLANGUAGE", "TRANSLATE"],
     "Requires live proprietary Microsoft cloud services; DataHorizon's formula engine is intentionally offline and deterministic."),
    ("Outbound HTTP & Remote In-Cell Images", ["WEBSERVICE", "IMAGE"],
     "Performs network I/O during formula evaluation; use approved Python macros or SDK scripts for external requests."),
    ("Windows DLL / XLL / COM", ["CALL", "REGISTER.ID", "RTD"],
     "Windows-only native binary loading and COM push automation."),
    ("PivotTable Query", ["GETPIVOTDATA"],
     "Queries native Excel PivotTable cache objects. Use GROUPBY, PIVOTBY, or saved SQL queries instead."),
    ("Host OS / Excel Process Info", ["INFO"],
     "Reports local Excel process/OS internals incompatible with a client-agnostic REST service."),
    ("East-Asian Phonetic Guides", ["PHONETIC"],
     "Extracts Excel <rPh> furigana runs not stored in plain UTF-8 text cells."),
    ("Locale-Dependent DBCS Byte Functions", ["FINDB", "LEFTB", "LENB", "MIDB", "REPLACEB", "RIGHTB", "SEARCHB"],
     "Depends on host OS DBCS code-page sniffing; DataHorizon uses locale-independent UTF-8 code-point functions (FIND, LEFT, LEN, MID, REPLACE, RIGHT, SEARCH)."),
]

# ---------- Excel category mapping (docs only) ----------
#
# The engine's ``category`` strings stay unchanged because the desktop Function
# Helper displays them. The documentation maps them onto the 15 categories of
# Microsoft's "Excel functions (by category)" page so filter chips and parity
# prose agree. See docs/design/evidence/excel-function-parity-audit.txt.

EXCEL_CATEGORIES: tuple[str, ...] = (
    "Compatibility",
    "Cube",
    "Database",
    "Date and time",
    "Dot functions",
    "Engineering",
    "Financial",
    "Information",
    "Logical",
    "Lookup and reference",
    "Math and trigonometry",
    "Statistical",
    "Text",
    "User defined (add-in)",
    "Web",
)

ENGINE_TO_EXCEL_CATEGORY: dict[str, str] = {
    "Add-in": "User defined (add-in)",
    "Aggregate": "Math and trigonometry",
    "Compatibility": "Compatibility",
    "Conditional": "Math and trigonometry",
    "Database": "Database",
    "Date/time": "Date and time",
    "Engineering": "Engineering",
    "Financial": "Financial",
    "Information": "Information",
    "Inspection": "Information",
    "Logical": "Logical",
    "Lookup": "Lookup and reference",
    "Lookup and reference": "Lookup and reference",
    "Math": "Math and trigonometry",
    "Math and trigonometry": "Math and trigonometry",
    "Numeric": "Math and trigonometry",
    "Statistical": "Statistical",
    "Text": "Text",
    "Web": "Web",
}

# Per-function exceptions where Microsoft files a function differently from the
# engine group (Aggregate/Conditional mix Math and Statistical functions), or
# lists it in two categories (counted once, under Compatibility).
EXCEL_CATEGORY_OVERRIDES: dict[str, str] = {
    "AVERAGE": "Statistical",
    "COUNT": "Statistical",
    "COUNTA": "Statistical",
    "COUNTIF": "Statistical",
    "COUNTIFS": "Statistical",
    "MAX": "Statistical",
    "MIN": "Statistical",
    "CONCATENATE": "Compatibility",
    "FLOOR": "Compatibility",
    "FORECAST": "Compatibility",
}

# Microsoft category of every unimplemented function in UNMATCHED_EXCEL_GROUPS.
UNMATCHED_EXCEL_CATEGORY: dict[str, str] = {
    **{fn: "Cube" for fn in ("CUBEKPIMEMBER", "CUBEMEMBER", "CUBEMEMBERPROPERTY", "CUBERANKEDMEMBER",
                             "CUBESET", "CUBESETCOUNT", "CUBEVALUE")},
    **{fn: "Dot functions" for fn in (".GetFieldNames()", ".GetFields()", ".GetFieldValues()", ".HasField()",
                                      ".RemoveFields()", ".SetEntityText()", ".SetFields()", ".SetIcon()",
                                      ".SetNumberFormat()")},
    **{fn: "Text" for fn in ("FINDB", "LEFTB", "LENB", "MIDB", "REPLACEB", "RIGHTB", "SEARCHB",
                             "PHONETIC", "DETECTLANGUAGE", "TRANSLATE", "FORMATNUMBER")},
    **{fn: "Lookup and reference" for fn in ("FIELDVALUE", "GETPIVOTDATA", "IMAGE", "RTD", "STOCKHISTORY")},
    "ENTITY": "Information",
    "INFO": "Information",
    "CALL": "User defined (add-in)",
    "REGISTER.ID": "User defined (add-in)",
    "WEBSERVICE": "Web",
}


def excel_category(name: str, engine_category: str | None) -> str:
    """Map one live catalog function onto Microsoft's published Excel category."""
    if name in EXCEL_CATEGORY_OVERRIDES:
        return EXCEL_CATEGORY_OVERRIDES[name]
    cat = engine_category or ""
    if cat not in ENGINE_TO_EXCEL_CATEGORY:
        raise ValueError(
            f"Formula function {name!r} has engine category {cat!r} with no Excel category mapping; "
            "add it to ENGINE_TO_EXCEL_CATEGORY in tools/build_docs.py"
        )
    return ENGINE_TO_EXCEL_CATEGORY[cat]


def unmatched_function_count() -> int:
    return sum(len(fns) for _, fns, _ in UNMATCHED_EXCEL_GROUPS)


def excel_category_stats(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Implemented / unimplemented counts per Excel category, in EXCEL_CATEGORIES order."""
    stats = {c: {"category": c, "implemented": 0, "unmatched": 0} for c in EXCEL_CATEGORIES}
    for fn in catalog["functions"]:
        stats[excel_category(fn["name"], fn.get("category"))]["implemented"] += 1
    for _, fns, _ in UNMATCHED_EXCEL_GROUPS:
        for fn in fns:
            if fn not in UNMATCHED_EXCEL_CATEGORY:
                raise ValueError(f"Unimplemented Excel function {fn!r} has no Excel category in UNMATCHED_EXCEL_CATEGORY")
            stats[UNMATCHED_EXCEL_CATEGORY[fn]]["unmatched"] += 1
    rows = []
    for c in EXCEL_CATEGORIES:
        row = stats[c]
        row["total"] = row["implemented"] + row["unmatched"]
        row["full_parity"] = row["implemented"] > 0 and row["unmatched"] == 0
        rows.append(row)
    return rows


# ---------- Build-time documentation tokens ----------

# ``{{name}}`` or ``{{namespace:name}}`` (lower-case snake case). ``{{svg:…}}`` diagrams are
# handled by the Markdown renderer and never treated as value tokens.
TOKEN_RE = re.compile(r"\{\{([a-z][a-z_]*)(?::([a-z][a-z_]*))?\}\}")
UNRESOLVED_TOKEN_RE = re.compile(r"\{\{(?:[a-z][a-z_]*(?::[^{}\s|]*)?|(?:count|pct|table):[^{}]*)\}\}")


def doc_tokens(catalog: dict[str, Any] | None = None, spec: dict[str, Any] | None = None) -> dict[str, str]:
    """Compute every documentation token from live code (counts, percentages, versions)."""
    from datahorizon.calculation_freshness import CALCULATION_VERSION
    from datahorizon.service import CAPABILITIES

    if catalog is None or spec is None:
        live_catalog, live_spec = load_service_modules()
        catalog = catalog if catalog is not None else live_catalog
        spec = spec if spec is not None else live_spec
    functions = len(catalog["functions"])
    unmatched = unmatched_function_count()
    excel_total = functions + unmatched
    cat_rows = excel_category_stats(catalog)
    _, cli_commands = extract_cli_spec()
    api_ops = sum(
        1 for methods in spec.get("paths", {}).values() for m in methods
        if m.lower() in ("get", "post", "put", "patch", "delete")
    )
    return {
        "count:functions": f"{functions:,}",
        "count:unmatched_functions": f"{unmatched:,}",
        "count:excel_catalog": f"{excel_total:,}",
        "pct:excel_parity": f"{100.0 * functions / excel_total:.1f}%",
        "count:full_parity_categories": str(sum(1 for r in cat_rows if r["full_parity"])),
        "count:excel_categories": str(len(EXCEL_CATEGORIES)),
        "count:cli_commands": str(len(cli_commands)),
        "count:api_endpoints": str(api_ops),
        "format_version": str(CAPABILITIES["format_version"]),
        "new_file_format_version": str(CAPABILITIES["new_file_format_version"]),
        "calculation_version": str(CALCULATION_VERSION),
    }


def expand_tokens(text: str, tokens: dict[str, str], where: str = "documentation") -> str:
    """Replace ``{{…}}`` build tokens; unknown tokens fail the build (``{{svg:…}}`` is left alone)."""

    def repl(m: re.Match[str]) -> str:
        if m.group(1) == "svg":
            return m.group(0)
        key = m.group(1) if m.group(2) is None else f"{m.group(1)}:{m.group(2)}"
        if key not in tokens:
            known = ", ".join("{{" + k + "}}" for k in sorted(tokens))
            raise ValueError(f"{where}: unknown documentation token {m.group(0)} (known tokens: {known})")
        return tokens[key]

    return TOKEN_RE.sub(repl, text)


def expand_tokens_deep(value: Any, tokens: dict[str, str], where: str) -> Any:
    if isinstance(value, str):
        return expand_tokens(value, tokens, where)
    if isinstance(value, list):
        return [expand_tokens_deep(v, tokens, where) for v in value]
    if isinstance(value, dict):
        return {k: expand_tokens_deep(v, tokens, where) for k, v in value.items()}
    return value


def find_unresolved_tokens(text: str) -> list[str]:
    return [m.group(0) for m in UNRESOLVED_TOKEN_RE.finditer(text) if not m.group(0).startswith("{{svg:")]


# ---------- Build stamp ----------

def build_stamp() -> dict[str, str]:
    """Short git SHA (graceful fallback) and UTC build date for the footer."""
    sha = ""
    try:
        proc = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sha = ""
    if not re.fullmatch(r"[0-9a-f]{4,40}", sha):
        env_sha = os.environ.get("GITHUB_SHA", "")
        sha = env_sha[:7] if re.fullmatch(r"[0-9a-f]{7,40}", env_sha) else "unknown"
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "")
    if epoch.isdigit():
        when = datetime.datetime.fromtimestamp(int(epoch), tz=datetime.timezone.utc)
    else:
        when = datetime.datetime.now(tz=datetime.timezone.utc)
    return {"sha": sha, "date": when.strftime("%Y-%m-%d")}


# ---------- Static desktop UI-label lint ----------

# Top-level menus (and the macOS application menu) are always valid first segments.
UI_TOP_LEVEL_MENUS = frozenset({
    "file", "edit", "insert", "format", "sheet", "data", "tools", "view", "help", "datahorizon",
})
# Bold "A → B" segments that are deliberately not literal Qt labels (keep this list small).
UI_LABEL_ALLOWLIST = frozenset({
    "settings",      # macOS application menu item generated by Qt's PreferencesRole
    "preferences",   # same item on older macOS wording
    "right-click",   # gesture, not a label
    "right-click a sheet tab",
    "double-click",
})

_CPP_LABEL_RE = re.compile(
    r"""(?:\b(?:QObject::|QCoreApplication::)?tr|QStringLiteral|QLatin1String|QString::fromUtf8)\s*\(\s*"((?:[^"\\\n]|\\.)*)"(?:\s*\)|\s*,)"""
    r"""|QCoreApplication::translate\s*\(\s*"(?:[^"\\\n]|\\.)*"\s*,\s*"((?:[^"\\\n]|\\.)*)\""""
)


def _cpp_unescape(raw: str) -> str:
    def repl(m: re.Match[str]) -> str:
        s = m.group(0)
        if s.startswith(("\\u", "\\U")):
            return chr(int(s[2:], 16))
        if s.startswith("\\x"):
            return chr(int(s[2:], 16))
        return {"\\n": "\n", "\\t": "\t", '\\"': '"', "\\'": "'", "\\\\": "\\"}.get(s, s[1:])

    return re.sub(r"\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8}|\\x[0-9a-fA-F]{1,2}|\\.", repl, raw)


def normalize_ui_label(label: str) -> str:
    """Normalise a label for comparison: drop accelerators, trailing ellipses, shortcut hints, case."""
    s = label.replace("&&", "\x00").replace("&", "").replace("\x00", "&")
    s = s.split("\t", 1)[0]
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("`", "").replace("\u00a0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"(?:…|\.\.\.)?:?$", "", s).strip()
    s = re.sub(r"(?:…|\.\.\.)$", "", s).strip()
    return s.casefold()


def extract_desktop_ui_labels(desktop_dir: Path | None = None) -> tuple[set[str], list[re.Pattern[str]]]:
    """Collect normalised label literals from desktop/*.cpp|*.h (exact labels plus %N patterns)."""
    root = desktop_dir or DESKTOP_DIR
    exact: set[str] = set()
    patterns: list[re.Pattern[str]] = []
    for path in sorted(list(root.glob("*.cpp")) + list(root.glob("*.h"))):
        text = path.read_text(encoding="utf-8", errors="replace")
        for m in _CPP_LABEL_RE.finditer(text):
            raw = m.group(1) if m.group(1) is not None else m.group(2)
            label = normalize_ui_label(_cpp_unescape(raw))
            if not label:
                continue
            if re.search(r"%\d", label):
                pieces = re.split(r"%\d", label)
                # A literal such as "%1" or "%1 %2" would compile to a catch-all pattern that
                # matches any documented segment; only keep patterns with real fixed text.
                if len("".join(pieces).strip()) < 3:
                    continue
                patterns.append(re.compile("^" + ".+".join(re.escape(p) for p in pieces) + "$"))
            else:
                exact.add(label)
                # Labels such as "Freeze panes above and left of active cell (Ctrl+Alt+F)" or
                # "Workbook: name" also match on their leading part.
                for sep in (" (", ": "):
                    if sep in label:
                        exact.add(label.split(sep, 1)[0].strip())
    return exact, patterns


def lint_ui_label_paths(
    content_dir: Path | None = None,
    labels: tuple[set[str], list[re.Pattern[str]]] | None = None,
) -> list[str]:
    """Report bold menu paths (``**File → Save a copy…**``) whose segments are not desktop labels."""
    root = content_dir or (DOCS_USER_DIR / "content")
    exact, patterns = labels or extract_desktop_ui_labels()
    offenders: list[str] = []
    bold_re = re.compile(r"\*\*([^*\n]+?)\*\*")
    for md in sorted(root.rglob("*.md")):
        rel = md.relative_to(root).as_posix()
        in_fence = False
        for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), start=1):
            if re.match(r"^\s*(`{3,}|~{3,})", line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for m in bold_re.finditer(line):
                inner = m.group(1)
                if "→" not in inner:
                    continue
                segments = [seg for seg in (s.strip() for s in inner.split("→")) if seg]
                for pos, seg in enumerate(segments):
                    norm = normalize_ui_label(seg)
                    if not norm or norm in UI_LABEL_ALLOWLIST:
                        continue
                    if pos == 0 and norm in UI_TOP_LEVEL_MENUS:
                        continue
                    if norm in exact or any(p.match(norm) for p in patterns):
                        continue
                    offenders.append(f"{rel}:{lineno}: '{seg}' in **{inner}**")
    return offenders


def slugify(text: str) -> str:
    s = re.sub(r"<[^>]+>", "", text)
    s = html.unescape(s).strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-") or "section"


_RAW_HTML_MARKERS = frozenset({"<!-- raw-html -->", "<!-- /raw-html -->"})


def is_comment_line(stripped: str) -> bool:
    """True for a standalone single-line HTML comment other than the raw-html block markers."""
    return (
        stripped.startswith("<!--")
        and stripped.endswith("-->")
        and "-->" not in stripped[4:-3]
        and stripped not in _RAW_HTML_MARKERS
    )


def png_dimensions(path: Path) -> tuple[int, int] | None:
    """Read pixel width/height from a PNG header (stdlib-only) for CLS-free img sizing."""
    try:
        with path.open("rb") as fh:
            hdr = fh.read(24)
        if len(hdr) == 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
            return struct.unpack(">II", hdr[16:24])
    except OSError:
        return None
    return None


def rel_prefix_for(rel_html_path: str) -> str:
    depth = rel_html_path.count("/")
    return "./" if depth == 0 else "../" * depth


def highlight_code(code: str, lang: str) -> str:
    """Lightweight stdlib syntax highlighter operating on raw unescaped code."""
    lang = (lang or "").strip().lower()
    if lang in ("py", "python"):
        kws = (
            "False|None|True|and|as|assert|async|await|break|class|continue|def|del|"
            "elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|"
            "not|or|pass|raise|return|try|while|with|yield"
        )
        pattern = re.compile(
            r"(?P<com>#[^\n]*)"
            r"|(?P<str>'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\""
            r"|'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\")"
            r"|(?P<kw>\b(?:" + kws + r")\b)"
            r"|(?P<num>\b\d+(?:\.\d+)?\b)"
        )
    elif lang in ("sql", "sqlite"):
        kws = (
            "SELECT|FROM|WHERE|JOIN|LEFT|RIGHT|INNER|OUTER|ON|GROUP|BY|ORDER|ASC|DESC|"
            "HAVING|LIMIT|OFFSET|AS|AND|OR|NOT|IN|IS|NULL|WITH|UNION|ALL|DISTINCT|CASE|"
            "WHEN|THEN|ELSE|END|COUNT|SUM|AVG|MIN|MAX|CREATE|TABLE|INDEX|INSERT|INTO|"
            "VALUES|UPDATE|SET|DELETE|PRIMARY|KEY|FOREIGN|REFERENCES|UNIQUE|RESTRICT"
        )
        pattern = re.compile(
            r"(?P<com>--[^\n]*)"
            r"|(?P<str>'(?:''|[^'\n])*')"
            r"|(?P<kw>\b(?:" + kws + r")\b)"
            r"|(?P<num>\b\d+(?:\.\d+)?\b)",
            re.IGNORECASE,
        )
    elif lang == "json":
        pattern = re.compile(
            r"(?P<str>\"(?:\\.|[^\"\\\n])*\")"
            r"|(?P<kw>\b(?:true|false|null)\b)"
            r"|(?P<num>-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"
        )
    elif lang in ("powershell", "pwsh", "ps1", "ps"):
        kws = (
            "if|elseif|else|foreach|for|while|do|switch|function|param|return|try|catch|finally|"
            "throw|exit|in|begin|process|end"
        )
        pattern = re.compile(
            r"(?P<com><#[\s\S]*?#>|(?:^|(?<=\s))#[^\n]*)"
            r"|(?P<str>'(?:''|[^'])*'|\"(?:`.|\"\"|[^\"`])*\")"
            r"|(?P<var>\$(?:env:[A-Za-z_][A-Za-z0-9_]*|\{[^}\n]+\}|[A-Za-z_][A-Za-z0-9_]*(?::[A-Za-z_][A-Za-z0-9_]*)?|[?^$_]))"
            r"|(?P<fn>\b[A-Z][a-z]+[A-Za-z]*-[A-Z][A-Za-z0-9]+\b)"
            r"|(?P<kw>(?<![\w$.-])(?i:" + kws + r"|py|python3?|pwsh|cmake|ctest|git|curl\.exe|sqlite3|cd|ls)\b(?![\w-]))"
            r"|(?P<num>(?<![\w$.-])\d+(?:\.\d+)?\b)"
        )
    elif lang in ("sh", "bash", "shell", "zsh", "cmd"):
        pattern = re.compile(
            r"(?P<com>(?:^|(?<=\s))#[^\n]*)"
            r"|(?P<str>'[^'\n]*'|\"(?:\\.|[^\"\\\n])*\")"
            r"|(?P<kw>\b(?:cmake|ctest|python3|python|open|export|set|printf|echo|sqlite3|cd|ls|curl)\b)"
        )
    elif lang == "formula":
        pattern = re.compile(
            r"(?P<str>\"(?:\"\"|[^\"\n])*\")"
            r"|(?P<fn>\b[A-Z][A-Z0-9._]*(?=\())"
            r"|(?P<kw>#[A-Z0-9/]+[!?])"
            r"|(?P<num>\b\d+(?:\.\d+)?%?\b)"
        )
    else:
        return html.escape(code)

    parts: list[str] = []
    pos = 0
    for m in pattern.finditer(code):
        if m.start() > pos:
            parts.append(html.escape(code[pos:m.start()]))
        kind = m.lastgroup
        parts.append(f'<span class="tok-{kind}">{html.escape(m.group(0))}</span>')
        pos = m.end()
    if pos < len(code):
        parts.append(html.escape(code[pos:]))
    return "".join(parts)


class MarkdownRenderer:
    """Clean GFM-style Markdown renderer with tabs, alerts, TOC, and SVG embeds."""

    ALERT_MAP = {
        "NOTE": ("callout-note", "Note"),
        "TIP": ("callout-tip", "Tip"),
        "IMPORTANT": ("callout-important", "Important"),
        "WARNING": ("callout-warning", "Warning"),
        "CAUTION": ("callout-caution", "Caution"),
    }

    def __init__(self, root_prefix: str, svg_dir: Path, assets_dir: Path) -> None:
        self.root_prefix = root_prefix
        self.svg_dir = svg_dir
        self.assets_dir = assets_dir
        self.toc: list[dict[str, Any]] = []
        self._seen_ids: dict[str, int] = {}
        self._tab_group_seq = 0

    def _img_size_attrs(self, raw_src: str) -> str:
        if raw_src.startswith("@root/assets/"):
            local = self.assets_dir / raw_src[len("@root/assets/"):]
            dims = png_dimensions(local)
            if dims:
                return f' width="{dims[0]}" height="{dims[1]}"'
        return ""

    def _unique_id(self, text: str) -> str:
        base = slugify(text)
        count = self._seen_ids.get(base, 0)
        self._seen_ids[base] = count + 1
        return base if count == 0 else f"{base}-{count + 1}"

    def _resolve_url(self, url: str) -> str:
        url = url.strip()
        lower = url.lower()
        if lower.startswith(("javascript:", "vbscript:", "data:")):
            raise ValueError(f"Disallowed URL scheme in Markdown link/image: {url}")
        if url.startswith(("#", "http://", "https://", "mailto:")):
            return url
        if url.startswith("@root/"):
            return self.root_prefix + url[len("@root/"):]
        return url

    def render_inline(self, text: str) -> str:
        # Preserve inline code spans first
        tokens: list[str] = []
        plain_tokens: list[str] = []

        def stash(replacement: str, plain: str = "") -> str:
            idx = len(tokens)
            tokens.append(replacement)
            plain_tokens.append(plain)
            return f"\x00TOK{idx}\x00"

        # Inline code `...`
        text = re.sub(
            r"`([^`\n]+)`",
            lambda m: stash(f"<code>{html.escape(m.group(1))}</code>", m.group(1)),
            text,
        )
        # <kbd>...</kbd> passthrough
        text = re.sub(
            r"<kbd>([^<]+)</kbd>",
            lambda m: stash(f"<kbd>{html.escape(m.group(1))}</kbd>", m.group(1)),
            text,
        )
        # Escape remaining raw HTML characters
        text = html.escape(text, quote=False)

        # Images ![alt](src)
        def img_repl(m: re.Match[str]) -> str:
            raw_alt = m.group(1)
            for idx, plain_val in enumerate(plain_tokens):
                raw_alt = raw_alt.replace(f"\x00TOK{idx}\x00", plain_val)
            raw_alt = html.unescape(raw_alt)
            raw_src = html.unescape(m.group(2)).strip()
            src = self._resolve_url(raw_src)
            size_attrs = self._img_size_attrs(raw_src)
            return stash(
                f'<img src="{html.escape(src, quote=True)}" alt="{html.escape(raw_alt, quote=True)}"{size_attrs} loading="lazy" decoding="async">',
                raw_alt,
            )

        text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", img_repl, text)

        # Links [label](href)
        def link_repl(m: re.Match[str]) -> str:
            label = self.render_inline_plain(m.group(1))
            href = self._resolve_url(html.unescape(m.group(2)))
            attrs = ""
            if href.startswith(("http://", "https://")):
                attrs = ' target="_blank" rel="noopener noreferrer"'
            return stash(f'<a href="{html.escape(href, quote=True)}"{attrs}>{label}</a>')

        text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link_repl, text)

        # Bold, italic, strikethrough (lazy optional tail so 1-char **×** or *x* never over-consumes)
        text = re.sub(r"\*\*([^\n*](?:(?:(?!\*\*).)*?[^\n*])??)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"(?<!\*)\*([^\n*](?:[^*\n]*?[^\n*])??)\*(?!\*)", r"<em>\1</em>", text)
        text = re.sub(r"~~([^\n~]+?)~~", r"<del>\1</del>", text)

        for idx, val in enumerate(tokens):
            text = text.replace(f"\x00TOK{idx}\x00", val)
        return text

    def render_inline_plain(self, text: str) -> str:
        # Handle inline code or emphasis inside link labels
        text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
        text = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", text)
        return text

    def render(self, md: str) -> str:
        lines = md.replace("\r\n", "\n").split("\n")
        return self._render_blocks(lines)

    def _render_blocks(self, lines: list[str]) -> str:
        out: list[str] = []
        i = 0
        n = len(lines)

        while i < n:
            line = lines[i]
            stripped = line.strip()

            if not stripped:
                i += 1
                continue

            # Raw HTML block passthrough (<!-- raw-html --> ... <!-- /raw-html -->)
            if stripped == "<!-- raw-html -->":
                i += 1
                raw_lines = []
                while i < n and lines[i].strip() != "<!-- /raw-html -->":
                    raw_lines.append(lines[i].replace("@root/", self.root_prefix))
                    i += 1
                i += 1
                out.append("\n".join(raw_lines))
                continue

            # Standalone single-line HTML comments (e.g. <!-- doc-test: group=x -->) are directives
            # for tooling and never render.
            if is_comment_line(stripped):
                i += 1
                continue

            # Inline SVG embed {{svg:filename}}
            svg_m = re.fullmatch(r"\{\{svg:([a-zA-Z0-9_-]+)(?:\|([^}]+))?\}\}", stripped)
            if svg_m:
                svg_name = svg_m.group(1)
                caption = svg_m.group(2)
                svg_path = self.svg_dir / f"{svg_name}.svg"
                if not svg_path.exists():
                    raise FileNotFoundError(f"Missing SVG diagram: {svg_path}")
                svg_content = svg_path.read_text(encoding="utf-8").strip()
                cap_html = f"<figcaption>{self.render_inline(caption)}</figcaption>" if caption else ""
                out.append(f'<figure class="doc-figure svg-diagram">{svg_content}{cap_html}</figure>')
                i += 1
                continue

            # Standalone figure image: ![Caption](@root/assets/img/foo.png)
            fig_m = re.fullmatch(r"!\[([^\]]+)\]\(([^)]+)\)", stripped)
            if fig_m:
                alt = fig_m.group(1)
                raw_src = fig_m.group(2).strip()
                src = self._resolve_url(raw_src)
                size_attrs = self._img_size_attrs(raw_src)
                out.append(
                    f'<figure class="doc-figure">'
                    f'<img src="{html.escape(src, quote=True)}" alt="{html.escape(alt, quote=True)}"{size_attrs} loading="lazy" decoding="async">'
                    f"<figcaption>{self.render_inline(alt)}</figcaption>"
                    f"</figure>"
                )
                i += 1
                continue

            # Tabs block: :::tabs or :::tabs[sync=os]
            tabs_m = re.fullmatch(r":::tabs(?:\[sync=([a-zA-Z0-9_-]+)\])?", stripped)
            if tabs_m:
                sync_key = tabs_m.group(1) or ""
                i += 1
                tabs: list[tuple[str, list[str]]] = []
                cur_label: str | None = None
                cur_lines: list[str] = []
                while i < n and lines[i].strip() != ":::":
                    if lines[i].startswith("=== "):
                        if cur_label is not None:
                            tabs.append((cur_label, cur_lines))
                        cur_label = lines[i][4:].strip()
                        cur_lines = []
                    else:
                        cur_lines.append(lines[i])
                    i += 1
                if cur_label is not None:
                    tabs.append((cur_label, cur_lines))
                i += 1
                sync_attr = f' data-sync="{html.escape(sync_key, quote=True)}"' if sync_key else ""
                self._tab_group_seq += 1
                grp_num = self._tab_group_seq
                bar_btns = []
                panels = []
                for idx, (label, tab_lines) in enumerate(tabs):
                    sel = "true" if idx == 0 else "false"
                    tabindex = "0" if idx == 0 else "-1"
                    hid = "" if idx == 0 else " hidden"
                    btn_id = f"tab-{grp_num}-{idx}"
                    panel_id = f"tabpanel-{grp_num}-{idx}"
                    bar_btns.append(
                        f'<button type="button" class="tab-btn" role="tab" id="{btn_id}" '
                        f'aria-controls="{panel_id}" aria-selected="{sel}" tabindex="{tabindex}" '
                        f'data-tab="{html.escape(label, quote=True)}">{html.escape(label)}</button>'
                    )
                    inner = self._render_blocks(tab_lines)
                    panels.append(
                        f'<div class="tab-panel" role="tabpanel" id="{panel_id}" '
                        f'aria-labelledby="{btn_id}"{hid}>{inner}</div>'
                    )
                out.append(
                    f'<div class="tabs"{sync_attr}>'
                    f'<div class="tabs-bar" role="tablist">{"".join(bar_btns)}</div>'
                    f'{"".join(panels)}</div>'
                )
                continue

            # Fenced code block
            fence_m = re.match(r"^(`{3,})([a-zA-Z0-9_+-]*)\s*$", stripped)
            if fence_m:
                fence = fence_m.group(1)
                lang = fence_m.group(2)
                i += 1
                code_lines = []
                while i < n and not lines[i].strip().startswith(fence):
                    code_lines.append(lines[i])
                    i += 1
                i += 1
                code_text = "\n".join(code_lines)
                label = lang or "text"
                highlighted = highlight_code(code_text, lang)
                out.append(
                    f'<div class="code-block">'
                    f'<div class="code-block-header"><span>{html.escape(label)}</span>'
                    f'<button type="button" class="copy-btn">Copy</button></div>'
                    f"<pre><code>{highlighted}</code></pre></div>"
                )
                continue

            # Horizontal rule
            if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
                out.append("<hr>")
                i += 1
                continue

            # Headings
            head_m = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", stripped)
            if head_m:
                level = len(head_m.group(1))
                raw_title = head_m.group(2)
                hid = self._unique_id(raw_title)
                rendered_title = self.render_inline(raw_title)
                if level in (2, 3):
                    plain = re.sub(r"<[^>]+>", "", rendered_title)
                    self.toc.append({"level": level, "id": hid, "text": html.unescape(plain)})
                anchor = f' <a class="heading-anchor" href="#{hid}" aria-label="Link to section">#</a>' if level >= 2 else ""
                out.append(f'<h{level} id="{hid}">{rendered_title}{anchor}</h{level}>')
                i += 1
                continue

            # Blockquote or GitHub-style alert callout
            if stripped.startswith(">"):
                q_lines = []
                while i < n and lines[i].strip().startswith(">"):
                    q_lines.append(re.sub(r"^\s*>\s?", "", lines[i]))
                    i += 1
                alert_m = re.match(r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", q_lines[0].strip()) if q_lines else None
                if alert_m:
                    cls, title = self.ALERT_MAP[alert_m.group(1)]
                    body_html = self._render_blocks(q_lines[1:])
                    out.append(
                        f'<div class="callout {cls}" role="note">'
                        f'<div class="callout-title">{title}</div>'
                        f"{body_html}</div>"
                    )
                else:
                    body_html = self._render_blocks(q_lines)
                    out.append(f'<div class="callout callout-note">{body_html}</div>')
                continue

            # Pipe Table
            if "|" in line and i + 1 < n and re.fullmatch(r"\s*\|?[\s:|-]+\|[\s:|-]*\s*", lines[i + 1]):
                header_cells = self._split_table_row(line)
                i += 2
                rows = []
                while i < n and "|" in lines[i] and lines[i].strip():
                    rows.append(self._split_table_row(lines[i]))
                    i += 1
                ths = "".join(f"<th>{self.render_inline(c)}</th>" for c in header_cells)
                trs = []
                for row in rows:
                    padded = row + [""] * max(0, len(header_cells) - len(row))
                    tds = "".join(f"<td>{self.render_inline(c)}</td>" for c in padded[:len(header_cells)])
                    trs.append(f"<tr>{tds}</tr>")
                out.append(
                    f'<div class="table-wrap"><table><thead><tr>{ths}</tr></thead>'
                    f'<tbody>{"".join(trs)}</tbody></table></div>'
                )
                continue

            # Lists (unordered or ordered, preserving nested sub-lists and <ol start="N">)
            ul_m = re.match(r"^(\s*)[-*+]\s+(.+)$", line)
            ol_m = re.match(r"^(\s*)(\d+)\.\s+(.+)$", line)
            if ul_m or ol_m:
                is_ol = bool(ol_m)
                tag = "ol" if is_ol else "ul"
                base_indent = len((ol_m or ul_m).group(1))
                start_num = int(ol_m.group(2)) if ol_m else 1
                item_pat = (
                    re.compile(rf"^\s{{{base_indent}}}\d+\.\s+(.+)$")
                    if is_ol
                    else re.compile(rf"^\s{{{base_indent}}}[-*+]\s+(.+)$")
                )
                items: list[str] = []
                while i < n:
                    m = item_pat.match(lines[i])
                    if not m:
                        break
                    item_text = [m.group(1).strip()]
                    nested_lines: list[str] = []
                    i += 1
                    while i < n:
                        cur = lines[i]
                        if not cur.strip():
                            break
                        cur_indent = len(cur) - len(cur.lstrip(" "))
                        if cur_indent > base_indent and re.match(r"^\s*(?:[-*+]|\d+\.)\s+", cur):
                            while i < n and lines[i].strip():
                                sub = lines[i]
                                sub_indent = len(sub) - len(sub.lstrip(" "))
                                if sub_indent <= base_indent:
                                    break
                                nested_lines.append(sub[min(sub_indent, base_indent + 2):])
                                i += 1
                            continue
                        if item_pat.match(cur) or re.match(r"^(#{1,4}\s|```|:::|>|\s*[-*+]\s|\s*\d+\.\s)", cur):
                            break
                        if is_comment_line(cur.strip()):
                            break
                        item_text.append(cur.strip())
                        i += 1
                    nested_html = self._render_blocks(nested_lines) if nested_lines else ""
                    items.append(f"<li>{self.render_inline(' '.join(item_text))}{nested_html}</li>")
                open_tag = f'<ol start="{start_num}">' if (is_ol and start_num != 1) else f"<{tag}>"
                out.append(f"{open_tag}{''.join(items)}</{tag}>")
                continue

            # Paragraph
            p_lines = [stripped]
            i += 1
            while i < n:
                nxt = lines[i].strip()
                if (
                    not nxt
                    or nxt.startswith(("#", "```", ":::", ">", "<!-- raw-html -->", "{{svg:"))
                    or is_comment_line(nxt)
                    or re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", nxt)
                    or re.match(r"^[-*+]\s+", nxt)
                    or re.match(r"^\d+\.\s+", nxt)
                    or ("|" in lines[i] and i + 1 < n and re.fullmatch(r"\s*\|?[\s:|-]+\|[\s:|-]*\s*", lines[i + 1]))
                ):
                    break
                p_lines.append(nxt)
                i += 1
            out.append(f"<p>{self.render_inline(' '.join(p_lines))}</p>")

        return "\n".join(out)

    @staticmethod
    def _split_table_row(line: str) -> list[str]:
        s = line.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        # Split on unescaped pipes
        cells = re.split(r"(?<!\\)\|", s)
        return [c.replace("\\|", "|").strip() for c in cells]


def strip_html_text(fragment: str) -> str:
    txt = re.sub(r"<script[\s\S]*?</script>", " ", fragment)
    txt = re.sub(r"<style[\s\S]*?</style>", " ", txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


# ---------- Live Code Introspection Generators ----------

def load_service_modules() -> tuple[dict[str, Any], dict[str, Any]]:
    service_path = str(REPO_ROOT / "service")
    if service_path not in sys.path:
        sys.path.insert(0, service_path)
    from datahorizon.functions import function_catalog
    from datahorizon.service import openapi
    return function_catalog(), openapi()


def extract_cli_spec() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract global CLI options and subcommands directly from service/datahorizon/cli.py AST."""
    cli_path = REPO_ROOT / "service" / "datahorizon" / "cli.py"
    tree = ast.parse(cli_path.read_text(encoding="utf-8"), filename=str(cli_path))
    main_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")

    global_opts: list[dict[str, Any]] = []
    subparsers_by_var: dict[str, dict[str, Any]] = {}
    commands: list[dict[str, Any]] = []

    def literal(node: ast.AST | None) -> Any:
        if node is None:
            return None
        try:
            return ast.literal_eval(node)
        except Exception:
            if isinstance(node, ast.Name):
                return node.id
            return None

    def parse_add_argument(call: ast.Call) -> dict[str, Any]:
        names = [str(literal(a)) for a in call.args if literal(a) is not None]
        kw: dict[str, Any] = {}
        boolean_optional = False
        for k in call.keywords:
            if not k.arg:
                continue
            if k.arg == "action" and isinstance(k.value, ast.Attribute) and k.value.attr == "BooleanOptionalAction":
                boolean_optional = True
                kw[k.arg] = "BooleanOptionalAction"
            else:
                kw[k.arg] = literal(k.value)
        if boolean_optional:
            expanded: list[str] = []
            for n in names:
                expanded.append(n)
                if n.startswith("--") and not n.startswith("--no-"):
                    expanded.append(f"--no-{n[2:]}")
            names = expanded
        return {
            "names": names,
            "help": kw.get("help") or "",
            "choices": kw.get("choices"),
            "default": kw.get("default"),
            "required": bool(kw.get("required", False)),
            "nargs": kw.get("nargs"),
            "action": kw.get("action"),
        }

    global_vars = {"parser"}
    for stmt in main_fn.body:
        # Handle assignments like: code = commands.add_parser('code', help=...)
        # and argument groups: grp = cmd.add_mutually_exclusive_group(...) / add_argument_group(...)
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute):
                if call.func.attr == "add_parser":
                    cmd_name = str(literal(call.args[0]))
                    kw = {k.arg: literal(k.value) for k in call.keywords if k.arg}
                    entry = {"name": cmd_name, "help": kw.get("help") or "", "args": []}
                    commands.append(entry)
                    if stmt.targets and isinstance(stmt.targets[0], ast.Name):
                        subparsers_by_var[stmt.targets[0].id] = entry
                elif call.func.attr in ("add_mutually_exclusive_group", "add_argument_group"):
                    owner = call.func.value.id if isinstance(call.func.value, ast.Name) else None
                    if stmt.targets and isinstance(stmt.targets[0], ast.Name):
                        target_var = stmt.targets[0].id
                        if owner in subparsers_by_var:
                            subparsers_by_var[target_var] = subparsers_by_var[owner]
                        elif owner in global_vars:
                            global_vars.add(target_var)
        elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute):
                owner = call.func.value.id if isinstance(call.func.value, ast.Name) else None
                if call.func.attr == "add_parser" and owner == "commands":
                    cmd_name = str(literal(call.args[0]))
                    kw = {k.arg: literal(k.value) for k in call.keywords if k.arg}
                    commands.append({"name": cmd_name, "help": kw.get("help") or "", "args": []})
                elif call.func.attr == "add_argument":
                    arg_info = parse_add_argument(call)
                    if owner in global_vars:
                        global_opts.append(arg_info)
                    elif owner in subparsers_by_var:
                        subparsers_by_var[owner]["args"].append(arg_info)

    return global_opts, commands


def _heading(level: int, hid: str, text_html: str) -> str:
    return (
        f'<h{level} id="{hid}">{text_html} '
        f'<a class="heading-anchor" href="#{hid}" aria-label="Link to section">#</a></h{level}>'
    )


def generate_functions_page(catalog: dict[str, Any], search_items: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    funcs = catalog["functions"]
    notes = catalog.get("notes", [])
    cat_rows = excel_category_stats(catalog)
    unmatched_total = unmatched_function_count()
    excel_total = len(funcs) + unmatched_total
    parity_pct = f"{100.0 * len(funcs) / excel_total:.1f}%"
    full_parity = [r["category"] for r in cat_rows if r["full_parity"]]
    fn_cats = {fn["name"]: excel_category(fn["name"], fn.get("category")) for fn in funcs}
    shown_cats = [r for r in cat_rows if r["implemented"]]

    toc = [
        {"level": 2, "id": "catalog-explorer", "text": f"Implemented Functions ({len(funcs)})"},
        {"level": 2, "id": "category-parity", "text": "Parity by Excel Category"},
        {"level": 2, "id": "catalog-notes", "text": "Evaluation Notes & Budgets"},
        {"level": 2, "id": "not-implemented", "text": f"Unimplemented Excel Functions ({unmatched_total})"},
    ]

    pills = [f'<button type="button" class="filter-pill active" aria-pressed="true" data-filter-cat="all">All ({len(funcs)})</button>']
    for row in shown_cats:
        cat = row["category"]
        pills.append(
            f'<button type="button" class="filter-pill" aria-pressed="false" data-filter-cat="{html.escape(cat.lower(), quote=True)}">'
            f"{html.escape(cat)} ({row['implemented']})</button>"
        )

    cards_html: list[str] = []
    for fn in funcs:
        name = fn["name"]
        sig = fn.get("signature") or f"{name}()"
        engine_cat = fn.get("category") or ""
        cat = fn_cats[name]
        summary = fn.get("summary") or ""
        rules = fn.get("rules") or ""
        examples = fn.get("examples") or []
        fn_id = "fn-" + slugify(name)

        badges = [f'<span class="card-tag tag-emerald">{html.escape(cat)}</span>']
        if engine_cat and engine_cat.casefold() != cat.casefold():
            badges.append(
                f'<span class="card-tag tag-petrol" title="Group shown in the desktop Function Helper">'
                f"Helper: {html.escape(engine_cat)}</span>"
            )
        if name in VOLATILE_FUNCTIONS:
            badges.append('<span class="card-tag tag-amber">Volatile</span>')
        if name in DYNAMIC_ARRAY_FUNCTIONS:
            badges.append('<span class="card-tag tag-violet">Dynamic Array</span>')

        ex_html = ""
        if examples:
            ex_parts = []
            for ex in examples:
                formula = ex.get("formula", "")
                res = ex.get("result", "")
                ex_parts.append(
                    f'<span class="fn-example"><code>{html.escape(str(formula))}</code> → <strong>{html.escape(str(res))}</strong></span>'
                )
            ex_html = f'<div class="fn-examples">{"".join(ex_parts)}</div>'

        search_blob = f"{name} {sig} {cat} {engine_cat} {summary} {rules}"
        rules_html = f'<p class="fn-rules">{html.escape(rules)}</p>' if rules else ""
        cards_html.append(
            f'<article class="fn-card" id="{fn_id}" data-filter-item '
            f'data-cat="{html.escape(cat.lower(), quote=True)}" '
            f'data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="fn-head"><span class="fn-sig">{html.escape(sig)}</span>{"".join(badges)}</div>'
            f'<p class="fn-summary">{html.escape(summary)}</p>'
            f"{rules_html}"
            f"{ex_html}</article>"
        )

        search_items.append({
            "kind": "function",
            "title": name,
            "section": f"Function · {cat}",
            "summary": f"{sig} — {summary}",
            "text": search_blob,
            "url": f"reference/functions.html#{fn_id}",
        })

    parity_rows = []
    for row in cat_rows:
        pct = f"{100.0 * row['implemented'] / row['total']:.1f}%" if row["total"] else "—"
        mark = ' <span class="card-tag tag-emerald">Full parity</span>' if row["full_parity"] else ""
        parity_rows.append(
            f"<tr><td>{html.escape(row['category'])}{mark}</td><td>{row['implemented']}</td>"
            f"<td>{row['unmatched']}</td><td>{row['total']}</td><td>{pct}</td></tr>"
        )
    parity_rows.append(
        f"<tr><td><strong>Total</strong></td><td><strong>{len(funcs)}</strong></td><td><strong>{unmatched_total}</strong></td>"
        f"<td><strong>{excel_total}</strong></td><td><strong>{parity_pct}</strong></td></tr>"
    )

    unmatched_rows = []
    for grp, fns, reason in UNMATCHED_EXCEL_GROUPS:
        fn_list = ", ".join(f"<code>{html.escape(x)}</code>" for x in fns)
        grp_cats = sorted({UNMATCHED_EXCEL_CATEGORY[x] for x in fns}, key=EXCEL_CATEGORIES.index)
        unmatched_rows.append(
            f"<tr><td><strong>{html.escape(grp)}</strong></td><td>{html.escape(', '.join(grp_cats))}</td><td>{len(fns)}</td>"
            f"<td>{fn_list}</td><td>{html.escape(reason)}</td></tr>"
        )

    notes_li = "".join(f"<li>{html.escape(n)}</li>" for n in notes)
    full_parity_names = ", ".join(html.escape(c) for c in full_parity)

    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From Live Engine</div>
  <p>This page is generated directly from DataHorizon's live formula registry (<code>service/datahorizon/formulas/</code>):
  <strong>{len(funcs)}</strong> implemented worksheet functions, {parity_pct} of the {excel_total} unique functions on Microsoft's
  <em>Excel functions (by category)</em> page, with full parity in {len(full_parity)} of its {len(EXCEL_CATEGORIES)} categories.</p>
  <p>Filter chips use Microsoft's Excel categories. The desktop <strong>Function Helper</strong> groups functions by engine group; where that group differs it is shown on the card as <em>Helper: …</em>.</p>
</div>

{_heading(2, "catalog-explorer", f"Implemented Functions ({len(funcs)})")}
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter by function name, signature, or description (e.g. XLOOKUP, LAMBDA, IRR, STDEV)…" aria-label="Filter formula functions">
    <span class="filter-count" data-filter-count aria-live="polite">Showing {len(funcs)} of {len(funcs)}</span>
    <div class="pill-row">{"".join(pills)}</div>
  </div>
  {"".join(cards_html)}
</div>

{_heading(2, "category-parity", "Parity by Excel Category")}
<p>Counts per category of Microsoft's published catalog. Functions that Microsoft lists in two categories are counted once. Categories at full parity: {full_parity_names}.</p>
<div class="table-wrap">
  <table>
    <thead><tr><th>Excel category</th><th>Implemented</th><th>Not implemented</th><th>Total</th><th>Parity</th></tr></thead>
    <tbody>{"".join(parity_rows)}</tbody>
  </table>
</div>

{_heading(2, "catalog-notes", "Evaluation Notes &amp; Budgets")}
<ul>{notes_li}</ul>

{_heading(2, "not-implemented", f"Unimplemented Excel Functions ({unmatched_total})")}
<p>DataHorizon follows a <strong>degrade-never-block</strong> guarantee for XLSX import/export: workbooks containing any of the {unmatched_total} functions below still open cleanly, preserve formula text and cached values (in <code>mixed</code> mode), maintain cell references during structural edits, and itemize each function in the Conversion Report.</p>
<div class="table-wrap">
  <table>
    <thead><tr><th>Group</th><th>Excel category</th><th>Count</th><th>Functions</th><th>Reason &amp; DataHorizon Alternative</th></tr></thead>
    <tbody>{"".join(unmatched_rows)}</tbody>
  </table>
</div>
"""
    return body, toc


def _cli_group(name: str) -> str:
    if name in ("create", "info", "inspect", "snapshot", "read", "set", "apply", "calculate", "calculation"):
        return "Workbooks & Cells"
    if name in ("merge", "unmerge", "merges", "sheet-hide", "sheet-unhide", "sheet-tab-color",
                "sheet-freeze", "sheet-dimensions", "sheet-styles", "set-sheet-styles", "format-preview"):
        return "Geometry & Styles"
    if name in ("sheet-tables", "sheet-table-save", "sheet-table-delete",
                "auto-filter-set", "auto-filter-clear"):
        return "Sheet Tables & AutoFilter"
    if name in ("attachments", "hyperlink-set", "hyperlink-delete",
                "comment-add", "comment-edit", "comment-delete", "comment-resolve",
                "rich-text-set", "rich-text-clear"):
        return "Cell Attachments"
    if name.startswith("conditional-format"):
        return "Conditional Formatting"
    if name in ("validations", "validation-choices", "validation-audit",
                "validation-set", "validation-delete"):
        return "Data Validation"
    if name.startswith("table") or name in ("tables", "relationship", "query", "sources", "view", "views", "sql", "exec"):
        return "Tables & SQL"
    if name in ("code", "names", "bindings", "macro"):
        return "Python & Names"
    if name == "charts":
        return "Charts"
    if name in ("import-spreadsheet", "export-spreadsheet", "direct-sql"):
        return "Interchange & Direct SQL"
    return "Jobs & Recovery"


# Copy-pasteable example per CLI subcommand (POSIX shell form, run from the repository root
# with PYTHONPATH=service). ``<placeholders>`` stand for IDs printed by an earlier command.
_DH = "python3 -m datahorizon.cli"
CLI_EXAMPLES: dict[str, str] = {
    "create": f"{_DH} demo.dhwb create",
    "info": f"{_DH} demo.dhwb info",
    "code": f"{_DH} demo.dhwb code read",
    "sources": f"{_DH} demo.dhwb sources save --name Sales --reference 'Sheet1!A1:D10'\n{_DH} demo.dhwb sources read",
    "views": f"{_DH} demo.dhwb views save --name ByRegion --sql 'SELECT Region, SUM(Total) AS Total FROM Sales GROUP BY Region'\n{_DH} demo.dhwb views list",
    "names": f"{_DH} demo.dhwb names save --name TaxRate --reference 'Sheet1!$B$1'\n{_DH} demo.dhwb names read",
    "sheet-tables": f"{_DH} demo.dhwb sheet-tables --sheet Sheet1",
    "sheet-table-save": f"{_DH} demo.dhwb sheet-table-save --sheet Sheet1 --name Sales --range A1:D10",
    "sheet-table-delete": f"{_DH} demo.dhwb sheet-table-delete --name Sales",
    "auto-filter-set": f"{_DH} demo.dhwb auto-filter-set F1:H10 --sheet Sheet1",
    "auto-filter-clear": f"{_DH} demo.dhwb auto-filter-clear --sheet Sheet1",
    "attachments": f"{_DH} demo.dhwb attachments --sheet Sheet1 --kind comment --unresolved",
    "hyperlink-set": f"{_DH} demo.dhwb hyperlink-set A1 'https://example.com/' --display 'Project site' --write-display-if-blank",
    "hyperlink-delete": f"{_DH} demo.dhwb hyperlink-delete A1:C5 --sheet Sheet1",
    "comment-add": f"{_DH} demo.dhwb comment-add A1 'Verify this total.' --author Reviewer",
    "comment-edit": f"{_DH} demo.dhwb comment-edit A1 <entry-id> 'Verified total.'",
    "comment-delete": f"{_DH} demo.dhwb comment-delete A1 --entry-id <entry-id>",
    "comment-resolve": f"{_DH} demo.dhwb comment-resolve A1 --resolved",
    "rich-text-set": f"{_DH} demo.dhwb rich-text-set A1 --runs '[{{\"start\":0,\"end\":7,\"style\":{{\"bold\":true}}}}]'",
    "rich-text-clear": f"{_DH} demo.dhwb rich-text-clear A1:C5 --sheet Sheet1",
    "conditional-formats": f"{_DH} demo.dhwb conditional-formats --sheet Sheet1",
    "conditional-format-set": f"{_DH} demo.dhwb conditional-format-set --json-stdin < rule.json",
    "conditional-format-delete": f"{_DH} demo.dhwb conditional-format-delete --json-stdin < target.json",
    "conditional-format-reorder": f"{_DH} demo.dhwb conditional-format-reorder --json-stdin < order.json",
    "validations": f"{_DH} demo.dhwb validations --sheet Sheet1",
    "validation-choices": f"{_DH} demo.dhwb validation-choices B2 --sheet Sheet1",
    "validation-audit": f"{_DH} demo.dhwb validation-audit --sheet Sheet1 --limit 200",
    "validation-set": f"{_DH} demo.dhwb validation-set --sheet Sheet1 --range A2:A10 --type whole --operator between --formula1 0 --formula2 100",
    "validation-delete": f"{_DH} demo.dhwb validation-delete --sheet Sheet1 --range A2:A10",
    "charts": (
        f"{_DH} demo.dhwb charts suggest --sheet Sheet1 --r1 1 --c1 1 --r2 5 --c2 2 --type column\n"
        f"{_DH} demo.dhwb charts list"
    ),
    "bindings": f"{_DH} demo.dhwb bindings read",
    "merge": f"{_DH} demo.dhwb merge E1:G1 --center",
    "unmerge": f"{_DH} demo.dhwb unmerge E1:G1",
    "merges": f"{_DH} demo.dhwb merges --sheet Sheet1",
    "sheet-hide": f"{_DH} demo.dhwb sheet-hide Sheet2",
    "sheet-unhide": f"{_DH} demo.dhwb sheet-unhide Sheet2",
    "sheet-tab-color": f"{_DH} demo.dhwb sheet-tab-color Sheet1 '#2563EB'",
    "sheet-freeze": f"{_DH} demo.dhwb sheet-freeze --sheet Sheet1 --rows 1",
    "sheet-dimensions": f"{_DH} demo.dhwb sheet-dimensions --sheet Sheet1 --column-width B:160 --row-height 1:28",
    "sheet-styles": f"{_DH} demo.dhwb sheet-styles --sheet Sheet1",
    "set-sheet-styles": f"{_DH} demo.dhwb set-sheet-styles column A:B --style-json '{{\"bold\":true}}'",
    "format-preview": f"{_DH} demo.dhwb format-preview --code '#,##0.00;[Red](#,##0.00)' --value -1234.5",
    "macro": (
        "printf '{\"value\": 21}' \\\n"
        f"  | {_DH} --approve-code '<workbook-uuid>:<code-sha256>' demo.dhwb macro Tools double_value --fingerprint <fingerprint>"
    ),
    "query": (
        "printf '{\"sql\":\"SELECT Name FROM Customers ORDER BY Name\"}' \\\n"
        f"  | {_DH} demo.dhwb query run"
    ),
    "sql": (
        f"{_DH} demo.dhwb sql exec --sql 'UPDATE Orders SET status = :status WHERE total > :min_total' \\\n"
        "  --param status:text=flagged --param min_total:number=100 --dry-run"
    ),
    "exec": (
        f"{_DH} demo.dhwb sql exec --sql 'UPDATE Orders SET status = :status WHERE total > :min_total' \\\n"
        "  --param status:text=flagged --param min_total:number=100"
    ),
    "view": f"{_DH} demo.dhwb view list",
    "table-export": f"{_DH} demo.dhwb table-export Customers csv --output customers.csv --overwrite",
    "tables": f"{_DH} demo.dhwb tables",
    "table-create": (
        "printf '[{\"name\":\"CustomerId\",\"type\":\"integer\",\"required\":true,\"unique\":true},"
        "{\"name\":\"Name\",\"type\":\"text\",\"required\":true}]' \\\n"
        f"  | {_DH} demo.dhwb table-create Customers"
    ),
    "table-drop": f"{_DH} demo.dhwb table-drop Customers --allow-data-loss",
    "table-schema": (
        "printf '{\"columns\":[{\"id\":\"<column-id>\",\"name\":\"Name\",\"type\":\"text\"}]}' \\\n"
        f"  | {_DH} demo.dhwb table-schema Customers"
    ),
    "table-records": (
        "printf '[{\"CustomerId\":101,\"Name\":\"Northwind Studio\"}]' \\\n"
        f"  | {_DH} demo.dhwb table-records Customers insert\n"
        f"{_DH} demo.dhwb table-records Customers read --limit 50"
    ),
    "relationship": (
        "printf '{\"parent_table\":\"Customers\",\"parent_column\":\"CustomerId\",\"child_table\":\"Orders\",\"child_column\":\"CustomerId\"}' \\\n"
        f"  | {_DH} demo.dhwb relationship create OrdersByCustomer\n"
        f"{_DH} demo.dhwb relationship inspect"
    ),
    "table-browse": (
        "printf '{\"limit\":50}' \\\n"
        f"  | {_DH} demo.dhwb table-browse Customers"
    ),
    "table-index": (
        "printf '{\"table\":\"Customers\",\"columns\":[{\"column\":\"<column-id>\",\"direction\":\"asc\"}]}' \\\n"
        f"  | {_DH} demo.dhwb table-index create CustomersByName"
    ),
    "table-from-range": (
        "printf '{\"sheet\":\"Sheet1\",\"r1\":1,\"c1\":1,\"r2\":5,\"c2\":2,\"header\":true}' \\\n"
        f"  | {_DH} demo.dhwb table-from-range Prices --apply"
    ),
    "inspect": f"{_DH} demo.dhwb inspect",
    "snapshot": f"{_DH} demo.dhwb snapshot backup.dhwb",
    "read": f"{_DH} demo.dhwb read B2",
    "set": f"{_DH} demo.dhwb set B2 '=SUM(10, 25.5)'\n{_DH} demo.dhwb set C2 2026-11-07 --kind date",
    "apply": (
        "printf '{\"action\":\"edit\",\"cells\":[{\"row\":1,\"col\":1,\"source\":\"Item\"},{\"row\":1,\"col\":2,\"source\":\"Qty\"}]}' \\\n"
        f"  | {_DH} demo.dhwb apply"
    ),
    "outcome": f"{_DH} demo.dhwb outcome <operation-id>",
    "operation-status": f"{_DH} demo.dhwb operation-status <operation-id>",
    "cancel-operation": f"{_DH} --url http://127.0.0.1:<PORT> demo.dhwb cancel-operation <operation-id> --handle <handle-id>",
    "calculation": f"{_DH} demo.dhwb calculation wait --timeout 5",
    "calculate": f"{_DH} demo.dhwb calculate --sheet Sheet1 --r1 1 --c1 1 --r2 20 --c2 5",
    "job": f"{_DH} demo.dhwb job status --job-id <job-id>",
    "import-spreadsheet": f"{_DH} demo.dhwb import-spreadsheet input.xlsx --mode mixed --yes",
    "export-spreadsheet": f"{_DH} demo.dhwb export-spreadsheet demo.xlsx --overwrite",
    "direct-sql": f"{_DH} demo.dhwb direct-sql 'SELECT name, type FROM sqlite_master ORDER BY name'",
}


def _code_block(code: str, lang: str = "sh") -> str:
    return (
        f'<div class="code-block"><div class="code-block-header"><span>{html.escape(lang)}</span>'
        f'<button type="button" class="copy-btn">Copy</button></div>'
        f"<pre><code>{highlight_code(code, lang)}</code></pre></div>"
    )


def generate_cli_page(search_items: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    global_opts, commands = extract_cli_spec()
    groups = sorted({_cli_group(c["name"]) for c in commands})

    toc = [
        {"level": 2, "id": "invocation", "text": "Invocation & Global Flags"},
        {"level": 2, "id": "subcommands", "text": f"Subcommands ({len(commands)})"},
    ]

    global_fallbacks = {
        "--readonly": "Open the workbook read-only (refuses managed writes, format upgrades, and direct SQL mutations)",
        "file": "Positional workbook file path (.dhwb)",
    }
    g_rows = []
    for opt in global_opts:
        flag = ", ".join(f"<code>{html.escape(n)}</code>" for n in opt["names"])
        fallback = next((global_fallbacks[n] for n in opt["names"] if n in global_fallbacks), "")
        g_rows.append(f"<tr><td>{flag}</td><td>{html.escape(opt['help'] or fallback)}</td></tr>")

    pills = [f'<button type="button" class="filter-pill active" aria-pressed="true" data-filter-cat="all">All ({len(commands)})</button>']
    for grp in groups:
        cnt = sum(1 for c in commands if _cli_group(c["name"]) == grp)
        pills.append(
            f'<button type="button" class="filter-pill" aria-pressed="false" data-filter-cat="{html.escape(grp.lower(), quote=True)}">'
            f"{html.escape(grp)} ({cnt})</button>"
        )

    cards = []
    for cmd in commands:
        name = cmd["name"]
        grp = _cli_group(name)
        cid = "cli-" + slugify(name)
        arg_rows = []
        usage_parts = [f"datahorizon.cli WORKBOOK {name}"]
        for a in cmd["args"]:
            label = ", ".join(a["names"])
            if a["choices"]:
                label += f" {{{','.join(str(x) for x in a['choices'])}}}"
            is_optional = (label.startswith("-") and not a.get("required")) or a.get("nargs") == "?"
            usage_parts.append(f"[{label}]" if is_optional else label)
            desc = a["help"] or ""
            if a.get("required"):
                desc = (desc + " (required)").strip()
            if a.get("default") is not None and a.get("action") not in ("store_true", "store_false", "append"):
                desc = (desc + f" (default: {a['default']})").strip()
            arg_rows.append(f"<tr><td><code>{html.escape(label)}</code></td><td>{html.escape(desc)}</td></tr>")

        arg_table = (
            f'<div class="table-wrap"><table><thead><tr><th>Argument / Flag</th><th>Description</th></tr></thead>'
            f'<tbody>{"".join(arg_rows)}</tbody></table></div>'
            if arg_rows else ""
        )
        example = CLI_EXAMPLES.get(name, "")
        example_html = (
            f'<p class="cli-example-label">Example</p>{_code_block(example, "sh")}' if example else ""
        )
        search_blob = f"{name} {grp} {cmd['help']} " + " ".join(" ".join(a["names"]) for a in cmd["args"])
        help_html = f'<p class="fn-summary">{html.escape(cmd["help"])}</p>' if cmd["help"] else ""
        cards.append(
            f'<article class="cli-card" id="{cid}" data-filter-item '
            f'data-cat="{html.escape(grp.lower(), quote=True)}" '
            f'data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="api-head"><span class="fn-sig">{html.escape(name)}</span>'
            f'<span class="card-tag tag-petrol">{html.escape(grp)}</span></div>'
            f"{help_html}"
            f'<p class="fn-rules"><code>{html.escape(" ".join(usage_parts))}</code></p>'
            f"{arg_table}{example_html}</article>"
        )

        search_items.append({
            "kind": "cli",
            "title": f"cli {name}",
            "section": f"CLI · {grp}",
            "summary": cmd["help"] or f"DataHorizon CLI subcommand: {name}",
            "text": search_blob,
            "url": f"reference/cli-reference.html#{cid}",
        })

    invocation = _code_block(
        "PYTHONPATH=service python3 -m datahorizon.cli [GLOBAL FLAGS] <workbook.dhwb> <command> [ARGS]", "sh"
    )
    ps_setup = _code_block(
        '$env:PYTHONPATH = "service"\n'
        "py -3 -m datahorizon.cli demo.dhwb create\n"
        "'{\"sql\":\"SELECT 1 AS answer\"}' | py -3 -m datahorizon.cli demo.dhwb query run",
        "powershell",
    )

    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From Live CLI Parser</div>
  <p>Extracted directly from <code>service/datahorizon/cli.py</code> ({len(commands)} subcommands). See the <a href="../guide/interop/cli-guide.html">Command-Line Interface Guide</a> for workflow examples and scripting patterns.</p>
</div>

{_heading(2, "invocation", "Invocation &amp; Global Flags")}
{invocation}
<div class="table-wrap">
  <table>
    <thead><tr><th>Global Option</th><th>Purpose</th></tr></thead>
    <tbody>{"".join(g_rows)}</tbody>
  </table>
</div>
<p>Every example below uses the macOS / Linux shell form and a workbook named <code>demo.dhwb</code> in the current directory. Run them from the repository root after <code>export PYTHONPATH=service</code>. Values in <code>&lt;angle brackets&gt;</code> are IDs printed by an earlier command. Exit code <code>0</code> means success, <code>1</code> a rejected or failed request (structured JSON on stderr), and <code>2</code> a confirmation requirement or usage error.</p>
<div class="callout callout-note" role="note">
  <div class="callout-title">Windows PowerShell</div>
  <p>Set the module path with <code>$env:PYTHONPATH = "service"</code>, run <code>py -3</code> (or <code>python</code>) instead of <code>python3</code>, and pipe JSON with a single-quoted string instead of <code>printf</code>. Use PowerShell 7 (<code>pwsh</code>): Windows PowerShell 5.1 mangles double quotes inside native-command arguments such as <code>--style-json</code>.</p>
  {ps_setup}
</div>

{_heading(2, "subcommands", f"Subcommands ({len(commands)})")}
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter CLI subcommands and flags (e.g. import-spreadsheet, charts, query, macro)…" aria-label="Filter CLI subcommands">
    <span class="filter-count" data-filter-count aria-live="polite">Showing {len(commands)} of {len(commands)}</span>
    <div class="pill-row">{"".join(pills)}</div>
  </div>
  {"".join(cards)}
</div>
"""
    return body, toc


def _api_domain(path: str) -> str:
    if "/sheet-tables" in path or "/attachments" in path or "/validations" in path or "/format/preview" in path:
        return "Cells & Operations"
    if any(k in path for k in ("/tables", "/records", "/relationships")):
        return "Tables & Relationships"
    if "/queries" in path:
        return "SQL Queries"
    if "/charts" in path:
        return "Charts"
    if any(k in path for k in ("/code", "/names")):
        return "Python & Names"
    if any(k in path for k in ("/import/", "/export/", "/exports", "/uploads")):
        return "Import & Export"
    if any(k in path for k in ("/calculation/", "/functions", "/trace", "/convert/")):
        return "Formulas & Calculation"
    if any(k in path for k in ("/jobs", "/operation-jobs", "/recovery/")):
        return "Jobs & Recovery"
    if any(k in path for k in ("/range", "/styles", "/sheet-styles", "/merges", "/clipboard", "/find", "/list", "/navigate", "/summary", "/operations")):
        return "Cells & Operations"
    return "Workbooks & Service"


# --- OpenAPI schema rendering helpers (stdlib-only, $ref resolved against components.schemas) ---

_COMMON_OPERATION_FIELDS = ("operation_id", "expected_state", "label", "action")
_REQ_YES = '<span class="req-yes">required</span>'
_REQ_NO = '<span class="req-no">optional</span>'


def _ref_name(schema: dict[str, Any]) -> str | None:
    ref = schema.get("$ref") if isinstance(schema, dict) else None
    return ref.rsplit("/", 1)[-1] if isinstance(ref, str) else None


def _resolve_schema(spec: dict[str, Any], schema: Any) -> dict[str, Any]:
    seen: set[str] = set()
    while isinstance(schema, dict) and "$ref" in schema:
        name = _ref_name(schema) or ""
        if name in seen:
            break
        seen.add(name)
        target = spec.get("components", {}).get("schemas", {}).get(name)
        if target is None:
            raise ValueError(f"OpenAPI $ref target missing: {schema['$ref']}")
        extra = {k: v for k, v in schema.items() if k != "$ref"}
        schema = {**target, **extra} if extra else target
    return schema if isinstance(schema, dict) else {}


def _merged_object(spec: dict[str, Any], schema: Any) -> dict[str, Any]:
    """Resolve $ref and merge allOf members into a single object schema."""
    sch = _resolve_schema(spec, schema)
    if "allOf" not in sch:
        return sch
    merged: dict[str, Any] = {k: v for k, v in sch.items() if k != "allOf"}
    props: dict[str, Any] = dict(merged.get("properties", {}))
    required: list[str] = list(merged.get("required", []))
    for part in sch["allOf"]:
        sub = _merged_object(spec, part)
        props.update(sub.get("properties", {}))
        required.extend(r for r in sub.get("required", []) if r not in required)
        for k in ("description", "example", "type"):
            if k in sub and k not in merged:
                merged[k] = sub[k]
    if props:
        merged["properties"] = props
    if required:
        merged["required"] = required
    return merged


def _type_label(spec: dict[str, Any], schema: Any) -> str:
    if not isinstance(schema, dict):
        return "any"
    name = _ref_name(schema)
    if name:
        target = _resolve_schema(spec, schema)
        if target.get("type") in ("string", "integer", "number", "boolean") and "properties" not in target:
            return f"{target['type']} ({name})"
        return name
    if schema.get("enum") == [None]:
        return "null"
    if "oneOf" in schema or "anyOf" in schema:
        alts = schema.get("oneOf") or schema.get("anyOf") or []
        labels = [_type_label(spec, a) for a in alts if isinstance(a, dict) and ("$ref" in a or "type" in a)]
        if labels:
            return " | ".join(dict.fromkeys(labels))
    if "allOf" in schema:
        labels = [_type_label(spec, a) for a in schema["allOf"]]
        return " & ".join(lbl for lbl in labels if lbl != "any") or "object"
    typ = schema.get("type")
    if isinstance(typ, list):
        typ = " | ".join(str(t) for t in typ)
    if typ == "array":
        return f"array of {_type_label(spec, schema.get('items', {}))}"
    if typ is None:
        if "properties" in schema:
            return "object"
        if "enum" in schema:
            return "enum"
        return "any"
    if schema.get("nullable"):
        typ = f"{typ} | null"
    fmt = schema.get("format")
    return f"{typ} ({fmt})" if fmt else str(typ)


def _constraint_notes(schema: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    if "enum" in schema:
        notes.append("One of: " + ", ".join(f"<code>{html.escape(json.dumps(v))}</code>" for v in schema["enum"]))
    if "default" in schema:
        notes.append(f"Default: <code>{html.escape(json.dumps(schema['default'], ensure_ascii=False))}</code>")
    for lo_key, hi_key, label in (("minimum", "maximum", "Range"), ("minLength", "maxLength", "Length"),
                                  ("minItems", "maxItems", "Items")):
        lo, hi = schema.get(lo_key), schema.get(hi_key)
        if lo is not None and hi is not None:
            notes.append(f"{label}: {lo}–{hi}")
        elif lo is not None:
            notes.append(f"{label}: ≥ {lo}")
        elif hi is not None:
            notes.append(f"{label}: ≤ {hi}")
    if schema.get("pattern"):
        notes.append(f"Pattern: <code>{html.escape(json.dumps(schema['pattern'], ensure_ascii=False)[1:-1])}</code>")
    return notes


def _alternatives_note(schema: dict[str, Any]) -> str:
    """Describe constraint-only oneOf/anyOf branches (e.g. 'exactly one of sql or query')."""
    parts = []
    for key, verb in (("oneOf", "Exactly one of"), ("anyOf", "At least one of")):
        alts = schema.get(key) or []
        if alts and all(isinstance(a, dict) and "$ref" not in a and "properties" not in a for a in alts):
            options = []
            for a in alts:
                req = a.get("required") or []
                title = a.get("title")
                if req:
                    options.append(" + ".join(f"<code>{html.escape(r)}</code>" for r in req))
                elif title:
                    options.append(html.escape(title))
            if options:
                parts.append(f"{verb}: {' | '.join(options)}.")
    return " ".join(parts)


def _fields_table(spec: dict[str, Any], schema: Any, skip: tuple[str, ...] = ()) -> str:
    obj = _merged_object(spec, schema)
    props: dict[str, Any] = obj.get("properties") or {}
    required = set(obj.get("required") or [])
    rows = []
    for field, raw in props.items():
        if field in skip:
            continue
        fs = raw if isinstance(raw, dict) else {}
        resolved = _resolve_schema(spec, fs) if "$ref" in fs else fs
        desc_parts = []
        desc = fs.get("description") or (resolved.get("description") if "$ref" in fs else None)
        if desc:
            desc_parts.append(html.escape(str(desc)))
        desc_parts.extend(_constraint_notes(fs if "$ref" not in fs else {**resolved, **fs}))
        req_html = _REQ_YES if field in required else _REQ_NO
        rows.append(
            f"<tr><td><code>{html.escape(field)}</code></td>"
            f"<td><code>{html.escape(_type_label(spec, fs))}</code></td>"
            f"<td>{req_html}</td><td>{'<br>'.join(desc_parts)}</td></tr>"
        )
    if not rows:
        return ""
    return (
        '<div class="table-wrap"><table class="schema-table"><thead><tr><th>Field</th><th>Type</th>'
        f'<th>Required</th><th>Description</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def _schema_block(spec: dict[str, Any], schema: Any, depth: int = 0) -> str:
    """Field table for an object schema, or variant tables for $ref oneOf/anyOf compositions."""
    sch = _merged_object(spec, schema)
    parts: list[str] = []
    if sch.get("description") and depth == 0:
        parts.append(f'<p class="schema-desc">{html.escape(sch["description"])}</p>')
    table = _fields_table(spec, sch)
    if table:
        parts.append(table)
    note = _alternatives_note(sch)
    if note:
        parts.append(f'<p class="schema-note">{note}</p>')
    variants = [v for v in (sch.get("oneOf") or sch.get("anyOf") or []) if isinstance(v, dict) and ("$ref" in v or "properties" in v or "allOf" in v)]
    if variants and depth < 1:
        verb = "One of" if "oneOf" in sch else "Any of"
        parts.append(f'<p class="schema-note">{verb} {len(variants)} shapes:</p>')
        for idx, variant in enumerate(variants, start=1):
            title = _ref_name(variant) or _resolve_schema(spec, variant).get("title") or f"Variant {idx}"
            inner = _schema_block(spec, variant, depth + 1) or '<p class="schema-note">No fields.</p>'
            parts.append(f'<div class="schema-variant"><p class="schema-variant-title"><code>{html.escape(title)}</code></p>{inner}</div>')
    if not parts and sch.get("type") and sch.get("type") != "object":
        parts.append(f'<p class="schema-note">Body type: <code>{html.escape(_type_label(spec, sch))}</code>.</p>')
    return "".join(parts)


def _op_group(action: str) -> str:
    if action in ("edit", "paste", "fill", "move", "replace_all", "undo", "redo"):
        return "Cells & History"
    if action.startswith(("sheet_table", "auto_filter")):
        return "Sheet Tables & AutoFilter"
    if action.startswith(("hyperlink_", "comment_", "rich_text_")):
        return "Cell Attachments"
    if action.startswith("validation_"):
        return "Data Validation"
    if action.startswith(("sheet_", "rows_", "columns_", "merge", "unmerge")) or action == "workbook_import":
        return "Sheets & Structure"
    if action.startswith(("list_", "metadata_")):
        return "Lists & Metadata"
    if action.startswith(("table_", "index_", "relationship_")):
        return "Tables & Relationships"
    if action.startswith("query_"):
        return "Saved Queries"
    if action.startswith(("module_", "macro_", "binding_", "name_")):
        return "Python & Names"
    if action.startswith("chart_"):
        return "Charts"
    return "Other"


def _operations_catalog(spec: dict[str, Any], search_items: list[dict[str, Any]]) -> tuple[str, int]:
    schemas = spec.get("components", {}).get("schemas", {})
    op_req = schemas.get("OperationRequest") or {}
    mapping: dict[str, str] = (op_req.get("discriminator") or {}).get("mapping") or {}
    if not mapping:
        return "", 0
    groups = sorted({_op_group(a) for a in mapping})
    pills = [f'<button type="button" class="filter-pill active" aria-pressed="true" data-filter-cat="all">All ({len(mapping)})</button>']
    for grp in groups:
        cnt = sum(1 for a in mapping if _op_group(a) == grp)
        pills.append(
            f'<button type="button" class="filter-pill" aria-pressed="false" data-filter-cat="{html.escape(grp.lower(), quote=True)}">'
            f"{html.escape(grp)} ({cnt})</button>"
        )
    cards = []
    for action, ref in mapping.items():
        schema_name = ref.rsplit("/", 1)[-1]
        sch = _merged_object(spec, {"$ref": ref})
        grp = _op_group(action)
        oid = "op-" + slugify(action)
        req = [r for r in (sch.get("required") or []) if r not in _COMMON_OPERATION_FIELDS]
        props = sch.get("properties") or {}
        opt = [p for p in props if p not in req and p not in _COMMON_OPERATION_FIELDS]
        desc = sch.get("description") or ""
        example = sch.get("example")
        if example is None:
            for alt in sch.get("oneOf") or []:
                if isinstance(alt, dict) and "example" in alt:
                    example = alt["example"]
                    break
        req_html = ", ".join(f"<code>{html.escape(r)}</code>" for r in req) or "<em>none beyond the common fields</em>"
        opt_html = ", ".join(f"<code>{html.escape(o)}</code>" for o in opt) or "<em>none</em>"
        note = _alternatives_note(sch)
        example_html = _code_block(json.dumps(example, indent=2, ensure_ascii=False), "json") if example is not None else ""
        fields = _fields_table(spec, sch, skip=_COMMON_OPERATION_FIELDS)
        details = (
            f'<details class="api-details"><summary>Fields ({len(req) + len(opt)})</summary>{fields}</details>'
            if fields else ""
        )
        search_blob = f"{action} {schema_name} {grp} {desc} " + " ".join(props)
        cards.append(
            f'<article class="action-card" id="{oid}" data-filter-item '
            f'data-cat="{html.escape(grp.lower(), quote=True)}" data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="api-head"><span class="fn-sig">{html.escape(action)}</span>'
            f'<span class="card-tag tag-petrol">{html.escape(grp)}</span>'
            f'<span class="card-tag tag-sapphire">{html.escape(schema_name)}</span></div>'
            + (f'<p class="fn-summary">{html.escape(desc)}</p>' if desc else "")
            + f'<p class="fn-rules"><strong>Required:</strong> {req_html}<br><strong>Optional:</strong> {opt_html}</p>'
            + (f'<p class="schema-note">{note}</p>' if note else "")
            + f"{details}{example_html}</article>"
        )
        search_items.append({
            "kind": "api",
            "title": f"operation {action}",
            "section": f"REST · Operations · {grp}",
            "summary": desc or f"POST /v1/workbooks/{{workbook}}/operations with action \"{action}\"",
            "text": search_blob,
            "url": f"reference/rest-api-reference.html#{oid}",
        })
    first_ref = {"$ref": next(iter(mapping.values()))}
    first_props = _merged_object(spec, first_ref).get("properties") or {}
    common = _fields_table(spec, first_ref, skip=tuple(
        p for p in first_props if p not in _COMMON_OPERATION_FIELDS or p == "action"
    ))
    body = f"""
<p>Every managed edit is a <code>POST /v1/workbooks/{{workbook}}/operations</code> request whose required <code>action</code> field selects one of the {len(mapping)} operation shapes below (OpenAPI schema <code>OperationRequest</code>). These common fields apply to every action:</p>
{common}
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter operation actions and fields (e.g. edit, sheet_add, table_insert, chart)…" aria-label="Filter operation actions">
    <span class="filter-count" data-filter-count aria-live="polite">Showing {len(mapping)} of {len(mapping)}</span>
    <div class="pill-row">{"".join(pills)}</div>
  </div>
  {"".join(cards)}
</div>
"""
    return body, len(mapping)


def generate_openapi_page(spec: dict[str, Any], search_items: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    paths: dict[str, Any] = spec.get("paths", {})
    endpoints: list[dict[str, Any]] = []
    for path, methods in sorted(paths.items()):
        for method, meta in methods.items():
            if method.lower() not in ("get", "post", "put", "patch", "delete"):
                continue
            endpoints.append({
                "path": path,
                "method": method.upper(),
                "summary": meta.get("summary") or meta.get("description") or "",
                "description": meta.get("description") or "",
                "domain": _api_domain(path),
                "request_body": meta.get("requestBody"),
                "params": meta.get("parameters") or [],
                "responses": meta.get("responses") or {},
            })

    domains = sorted({e["domain"] for e in endpoints})
    toc = [
        {"level": 2, "id": "api-overview", "text": "Authentication & Live Explorer"},
        {"level": 2, "id": "api-error-envelope", "text": "Error Envelope"},
        {"level": 2, "id": "api-endpoints", "text": f"Endpoints ({len(endpoints)})"},
    ]

    pills = [f'<button type="button" class="filter-pill active" aria-pressed="true" data-filter-cat="all">All ({len(endpoints)})</button>']
    for dom in domains:
        cnt = sum(1 for e in endpoints if e["domain"] == dom)
        pills.append(
            f'<button type="button" class="filter-pill" aria-pressed="false" data-filter-cat="{html.escape(dom.lower(), quote=True)}">'
            f"{html.escape(dom)} ({cnt})</button>"
        )

    ops_path = "/v1/workbooks/{workbook}/operations"
    cards = []
    for ep in endpoints:
        eid = "api-" + slugify(f"{ep['method']}-{ep['path']}")
        m_cls = f"method-{ep['method'].lower()}"

        param_html = ""
        if ep["params"]:
            p_rows = []
            for p in ep["params"]:
                ps = p.get("schema") or {}
                notes = ([html.escape(p["description"])] if p.get("description") else []) + _constraint_notes(ps)
                p_rows.append(
                    f"<tr><td><code>{html.escape(p.get('name', ''))}</code></td><td>{html.escape(p.get('in', ''))}</td>"
                    f"<td><code>{html.escape(_type_label(spec, ps))}</code></td>"
                    f"<td>{_REQ_YES if p.get('required') else _REQ_NO}</td>"
                    f"<td>{'<br>'.join(notes)}</td></tr>"
                )
            param_html = (
                '<div class="table-wrap"><table class="schema-table"><thead><tr><th>Parameter</th><th>In</th><th>Type</th>'
                f'<th>Required</th><th>Description</th></tr></thead><tbody>{"".join(p_rows)}</tbody></table></div>'
            )

        body_html = ""
        body_tag = ""
        rb = ep["request_body"]
        if rb:
            content = rb.get("content") or {}
            blocks = []
            for ctype, cval in content.items():
                schema = cval.get("schema") or {}
                sname = _ref_name(schema)
                label = f"<code>{html.escape(ctype)}</code>" + (f" · <code>{html.escape(sname)}</code>" if sname else "")
                if ep["path"] == ops_path and sname == "OperationRequest":
                    inner = ('<p class="schema-note">One of the operation shapes listed in the '
                             '<a href="#operations-catalog">Operations Action Catalog</a>, selected by <code>action</code>.</p>')
                else:
                    inner = _schema_block(spec, schema)
                blocks.append(f'<p class="schema-variant-title">{label}</p>{inner}')
            req_word = "required" if rb.get("required") else "optional"
            body_html = (
                f'<details class="api-details"><summary>Request body ({req_word})</summary>{"".join(blocks)}</details>'
            )
            body_tag = '<span class="card-tag tag-sapphire">JSON body</span>' if "application/json" in content else (
                '<span class="card-tag tag-sapphire">Binary body</span>')

        resp_rows = []
        resp_details = []
        for status_code, resp in sorted(ep["responses"].items(), key=lambda kv: str(kv[0])):
            content = (resp or {}).get("content") or {}
            schema_labels = []
            for ctype, cval in content.items():
                schema = cval.get("schema") or {}
                sname = _ref_name(schema)
                if sname == "Error":
                    schema_labels.append('<a href="#api-error-envelope"><code>Error</code></a>')
                else:
                    schema_labels.append(f"<code>{html.escape(sname or _type_label(spec, schema))}</code>"
                                         + ("" if ctype == "application/json" else f" ({html.escape(ctype)})"))
                if str(status_code).startswith("2") and ctype == "application/json":
                    block = _schema_block(spec, schema)
                    if block:
                        resp_details.append(
                            f'<p class="schema-variant-title">{html.escape(str(status_code))} · '
                            f'<code>{html.escape(sname or "response")}</code></p>{block}'
                        )
            resp_rows.append(
                f"<tr><td><code>{html.escape(str(status_code))}</code></td>"
                f"<td>{html.escape((resp or {}).get('description', ''))}</td><td>{', '.join(schema_labels) or '—'}</td></tr>"
            )
        resp_html = ""
        if resp_rows:
            resp_html = (
                f'<details class="api-details"><summary>Responses ({len(resp_rows)})</summary>'
                '<div class="table-wrap"><table class="schema-table"><thead><tr><th>Status</th><th>Meaning</th><th>Schema</th></tr></thead>'
                f'<tbody>{"".join(resp_rows)}</tbody></table></div>{"".join(resp_details)}</details>'
            )

        search_blob = f"{ep['method']} {ep['path']} {ep['domain']} {ep['summary']} {ep['description']}"
        summary_html = f'<p class="fn-summary">{html.escape(ep["summary"])}</p>' if ep["summary"] else ""
        desc_html = (
            f'<p class="fn-rules">{html.escape(ep["description"])}</p>'
            if ep["description"] and ep["description"] != ep["summary"] else ""
        )
        ops_link = (
            '<p class="fn-rules">See the <a href="#operations-catalog">Operations Action Catalog</a> for every <code>action</code>.</p>'
            if ep["path"] == ops_path else ""
        )
        cards.append(
            f'<article class="api-card" id="{eid}" data-filter-item '
            f'data-cat="{html.escape(ep["domain"].lower(), quote=True)}" '
            f'data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="api-head">'
            f'<span class="http-method {m_cls}">{ep["method"]}</span>'
            f'<span class="fn-sig">{html.escape(ep["path"])}</span>'
            f'<span class="card-tag tag-petrol">{html.escape(ep["domain"])}</span>'
            f"{body_tag}</div>"
            f"{summary_html}{desc_html}{ops_link}"
            f"{param_html}{body_html}{resp_html}</article>"
        )

        search_items.append({
            "kind": "api",
            "title": f"{ep['method']} {ep['path']}",
            "section": f"REST · {ep['domain']}",
            "summary": ep["summary"] or ep["path"],
            "text": search_blob,
            "url": f"reference/rest-api-reference.html#{eid}",
        })

    ops_html, ops_count = _operations_catalog(spec, search_items)
    if ops_count:
        toc.append({"level": 2, "id": "operations-catalog", "text": f"Operations Action Catalog ({ops_count})"})
    error_schema = spec.get("components", {}).get("schemas", {}).get("Error")
    error_html = _schema_block(spec, {"$ref": "#/components/schemas/Error"}) if error_schema else ""

    info = spec.get("info", {})
    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From OpenAPI {html.escape(str(spec.get('openapi', '3.0')))} Spec</div>
  <p>Rendered directly from <code>datahorizon.service.openapi()</code> (<strong>{html.escape(info.get('title', 'DataHorizon API'))}</strong> v{html.escape(str(info.get('version', '0.1.0')))}, <strong>{len(endpoints)}</strong> operations across <strong>{len(paths)}</strong> routes). Expand <em>Request body</em> and <em>Responses</em> on any endpoint for field-level schemas. For interactive try-it-out calls, open <code>/docs</code> on a running local service.</p>
</div>

{_heading(2, "api-overview", "Authentication &amp; Live Explorer")}
<ul>
  <li><strong>Base URL:</strong> Loopback-only <code>http://127.0.0.1:&lt;PORT&gt;</code> printed on stdout at service launch.</li>
  <li><strong>Authentication:</strong> Send <code>Authorization: Bearer &lt;TOKEN&gt;</code> on every <code>/v1/*</code> request.</li>
  <li><strong>Interactive Docs:</strong> <code>GET /docs</code> (Swagger-style explorer) and <code>GET /openapi.json</code> (full JSON schema).</li>
</ul>

{_heading(2, "api-error-envelope", "Error Envelope")}
<p>Every non-2xx JSON response uses this <code>Error</code> shape. Check <code>outcome</code> before retrying: <code>rejected</code> and <code>rolled_back</code> mean nothing was committed; <code>unknown</code> means you must look up <code>operation_id</code> first. See <a href="error-codes.html">Error Codes</a> for every <code>code</code>.</p>
{error_html}

{_heading(2, "api-endpoints", f"Endpoints ({len(endpoints)})")}
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter REST routes by path, method, or topic (e.g. charts, operations, queries, export)…" aria-label="Filter REST API endpoints">
    <span class="filter-count" data-filter-count aria-live="polite">Showing {len(endpoints)} of {len(endpoints)}</span>
    <div class="pill-row">{"".join(pills)}</div>
  </div>
  {"".join(cards)}
</div>
"""
    if ops_count:
        body += f"""
{_heading(2, "operations-catalog", f"Operations Action Catalog ({ops_count})")}
{ops_html}
"""
    return body, toc


# ---------- Python SDK reference (introspected from service/datahorizon/client.py) ----------

SDK_CLASS_SUMMARIES: dict[str, str] = {
    "LocalService": "Starts a private local DataHorizon service as a child process for this script and stops it on close. Use it as a context manager: `with LocalService() as client:` yields a ready `Client`.",
    "Client": "Connection to a running service (URL plus bearer token). Service-wide calls live here; `open()` returns a `WorkbookClient` for one workbook handle.",
    "WorkbookClient": "One open workbook handle. Reads, managed operations, tables, queries, charts, code and jobs. `info` holds the open metadata and `state` the current state token sent as `expected_state`.",
}

# One-line summaries for public SDK members that have no docstring of their own.
SDK_SUMMARIES: dict[str, str] = {
    "LocalService.close": "Stop the child service this object started (external services are never stopped).",
    "Client.request": "Send one authenticated REST request (GET without a body, POST with a JSON body) and return the decoded JSON.",
    "Client.capabilities": "Return `GET /v1/capabilities`: format versions, limits, and supported operations.",
    "Client.release_upload": "Release a staged upload before it expires.",
    "Client.release_export": "Release a completed export snapshot on the service.",
    "Client.functions": "Return the live formula function catalog.",
    "Client.inspect_native": "Inspect a native workbook file read-only, without activating code or repairing it.",
    "Client.convert_value": "Convert a localized value (for example a German date or decimal) into a typed cell source.",
    "Client.prepare_csv": "Prepare CSV/TSV text for import and return the typed preview.",
    "Client.prepare_spreadsheet": "Prepare in-memory XLSX/ODS bytes for import and return the preview.",
    "Client.preparation": "Read, cancel, or release a preparation job by ID.",
    "Client.open": "Open (or with `create=True` create) a workbook and return a `WorkbookClient`. `readonly=True` refuses writes; `repair=True` opens the restricted relationship-repair handle.",
    "WorkbookClient.refresh": "Reload workbook metadata and the current state token after external changes or a refresh-required error.",
    "WorkbookClient.snapshot": "Save a native SQLite copy to a new path on the service host. Keep working in the original workbook.",
    "WorkbookClient.read": "Read a rectangular range of cells (inputs, values and display text).",
    "WorkbookClient.read_styles": "Read the effective styles of a range.",
    "WorkbookClient.calculation_status": "Return the stored-calculation status for the workbook.",
    "WorkbookClient.wait_for_calculation": "Wait (bounded) until stored calculation for the workbook or a range is current.",
    "WorkbookClient.calculate": "Start a background calculation job for one bounded range.",
    "WorkbookClient.create_job": "Create a durable reviewed operation job (staged bulk edits).",
    "WorkbookClient.operation_job": "Append to, seal, start, resume, cancel, release, or read the status of an operation job.",
    "WorkbookClient.declare_list": "Declare a sheet range as a list (`list_declare` operation).",
    "WorkbookClient.code": "Read workbook Python modules, bindings, and the activation key and fingerprint used for approval.",
    "WorkbookClient.save_module": "Create or replace a workbook Python module and its macro declarations.",
    "WorkbookClient.delete_module": "Delete a workbook Python module.",
    "WorkbookClient.names": "List defined names (Workbook Names), optionally one name or one scope.",
    "WorkbookClient.save_name": "Create or update a defined name (range or expression; workbook or sheet scope).",
    "WorkbookClient.delete_name": "Delete a defined name by ID.",
    "WorkbookClient.sheet_tables": "List Excel sheet tables and standalone AutoFilters.",
    "WorkbookClient.save_sheet_table": "Create, update or rename an Excel sheet table.",
    "WorkbookClient.delete_sheet_table": "Delete an Excel sheet table by ID or name.",
    "WorkbookClient.set_auto_filter": "Set or update a standalone worksheet AutoFilter range and criteria.",
    "WorkbookClient.clear_auto_filter": "Remove the standalone AutoFilter from a sheet.",
    "WorkbookClient.attachments": "List paginated cell attachments (hyperlinks, comment threads, rich text) with optional filters.",
    "WorkbookClient.set_hyperlink": "Set or update a hyperlink on a cell (optionally writing display text if blank).",
    "WorkbookClient.delete_hyperlink": "Delete hyperlinks on a single cell or bounded rectangle.",
    "WorkbookClient.add_comment": "Add a comment thread to a cell or append a reply (`reply=True`).",
    "WorkbookClient.edit_comment": "Edit the text of an existing comment entry by UUID.",
    "WorkbookClient.delete_comment": "Delete a single comment entry by UUID, or the entire thread when omitted.",
    "WorkbookClient.resolve_comment": "Mark a cell's comment thread as resolved or reopen it.",
    "WorkbookClient.set_rich_text": "Set character-level rich-text formatting runs on a plain text cell.",
    "WorkbookClient.clear_rich_text": "Clear rich-text formatting runs on a single cell or bounded rectangle.",
    "WorkbookClient.conditional_formats": "List ordered conditional formats for a sheet, cell or rectangle.",
    "WorkbookClient.set_conditional_format": "Create or update a conditional format by ID.",
    "WorkbookClient.delete_conditional_format": "Remove a rule or clear part of its coverage.",
    "WorkbookClient.reorder_conditional_formats": "Supply every rule ID in highest-first order.",
    "WorkbookClient.validations": "List state-checked data validation rules, optionally filtered by sheet, cell, or intersecting rectangle.",
    "WorkbookClient.validation_choices": "Resolve dropdown choices for a validated cell from an inline list, range, defined name, or formula.",
    "WorkbookClient.audit_validations": "Audit cells against data validation rules with bounded pagination and optional filters.",
    "WorkbookClient.set_validation": "Create or update a native data validation rule on one or more 1-based cell rectangles.",
    "WorkbookClient.delete_validation": "Delete a data validation rule by UUID or clear validation from a 1-based rectangle.",
    "WorkbookClient.charts": "List charts, optionally on one sheet or one chart ID.",
    "WorkbookClient.create_chart": "Create a chart from a chart spec.",
    "WorkbookClient.update_chart": "Change a chart's spec, name, anchor, offset or size.",
    "WorkbookClient.delete_chart": "Delete a chart.",
    "WorkbookClient.suggest_chart": "Suggest a chart spec for a range or structured table.",
    "WorkbookClient.chart_job": "Start a chart resolve or render job.",
    "WorkbookClient.chart_job_status": "Read, cancel or release a chart job.",
    "WorkbookClient.resolve_chart": "Resolve a chart's data series (waits for the job).",
    "WorkbookClient.render_chart": "Render a chart to SVG at the given size (waits for the job).",
    "WorkbookClient.save_binding": "Bind a workbook Python function to a cell or table change event.",
    "WorkbookClient.delete_binding": "Delete an event binding.",
    "WorkbookClient.run_macro": "Run one approved workbook macro atomically with JSON arguments.",
    "WorkbookClient.tables": "List structured tables, relationships, indexes and saved queries.",
    "WorkbookClient.create_table": "Create a structured table from column definitions.",
    "WorkbookClient.drop_table": "Drop a structured table (populated tables need `allow_data_loss=True`).",
    "WorkbookClient.preview_table_schema": "Preview a column change for a structured table; pass the result to `alter_table`.",
    "WorkbookClient.alter_table": "Apply a reviewed schema preview as one atomic rebuild.",
    "WorkbookClient.preview_table": "Preview creating a structured table from a sheet range; pass the result to `promote_table`.",
    "WorkbookClient.promote_table": "Create the reviewed table snapshot from a `preview_table` result.",
    "WorkbookClient.read_table": "Read a page of table records with optional sort, filters and column projection (values keyed by column ID).",
    "WorkbookClient.create_relationship": "Create a RESTRICT foreign-key relationship between two tables.",
    "WorkbookClient.drop_relationship": "Drop a relationship by name or ID.",
    "WorkbookClient.inspect_relationships": "List relationships and any orphaned child records.",
    "WorkbookClient.preview_orphan_repair": "Preview repairing orphans (`update` or `delete` mode); requires a repair handle.",
    "WorkbookClient.apply_orphan_repair": "Apply a reviewed orphan-repair preview.",
    "WorkbookClient.create_index": "Create a (optionally unique) index on table columns, given column IDs and directions.",
    "WorkbookClient.drop_index": "Drop an index by name or ID.",
    "WorkbookClient.insert_records": "Insert table records atomically.",
    "WorkbookClient.update_records": "Update table records atomically.",
    "WorkbookClient.delete_records": "Delete table records atomically.",
    "WorkbookClient.preview_record_edits": "Preview record edits with input conversion before applying them.",
    "WorkbookClient.apply_record_preview": "Apply a reviewed record-edit preview.",
    "WorkbookClient.records": "Read records of a declared sheet list.",
    "WorkbookClient.copy_records": "Copy records of a declared sheet list as clipboard data.",
    "WorkbookClient.edit_records": "Edit records of a declared sheet list (`list_edit` operation).",
    "WorkbookClient.export_records": "Export the records of a declared sheet list.",
    "WorkbookClient.reconcile_list": "Reconcile a declared list after its source range changed.",
    "WorkbookClient.metadata": "Read sheet metadata entries.",
    "WorkbookClient.set_metadata": "Write a sheet metadata entry in a namespace.",
    "WorkbookClient.merges": "List merged ranges, optionally intersecting a range.",
    "WorkbookClient.merge_cells": "Merge a range (`confirm_discard=True` clears populated covered cells).",
    "WorkbookClient.unmerge_cells": "Unmerge merged ranges intersecting a range.",
    "WorkbookClient.set_sheet_properties": "Set sheet visibility and/or tab colour.",
    "WorkbookClient.get_presentation": "Read a sheet's presentation (sizes, hidden rows/columns, frozen panes).",
    "WorkbookClient.set_presentation": "Replace a sheet's presentation.",
    "WorkbookClient.sheet_styles": "Read row and column default styles.",
    "WorkbookClient.set_sheet_styles": "Set or replace row/column default styles.",
    "WorkbookClient.calculation": "Read, cancel or release a calculation job.",
    "WorkbookClient.run_query": "Run a read-only SQL query as a job; poll with `query()`.",
    "WorkbookClient.preview_query": "Preview a saved query definition; pass the result to `save_query`.",
    "WorkbookClient.save_query": "Save a reviewed query definition in the workbook.",
    "WorkbookClient.query_definition": "Read a saved query definition.",
    "WorkbookClient.rename_query": "Rename a saved query.",
    "WorkbookClient.delete_query": "Delete a saved query definition.",
    "WorkbookClient.run_saved_query": "Run a saved query with parameter values as a job; poll with `query()`.",
    "WorkbookClient.export_table": "Export a complete table or filtered scope (bounded) to CSV, XLSX or ODS.",
    "WorkbookClient.export_query": "Export a completed query job's result.",
    "WorkbookClient.publish_export": "Write an export snapshot to a local file path.",
    "WorkbookClient.query": "Read a query job's status, or page/cancel/release it.",
    "WorkbookClient.trace": "Trace a cell's formula precedents or dependents.",
    "WorkbookClient.find": "Find text in a sheet or range.",
    "WorkbookClient.export_list": "Export list-view result values.",
    "WorkbookClient.list_values": "Read list-view result values.",
    "WorkbookClient.navigate": "Compute a Ctrl+Arrow style data-boundary move from a cell.",
    "WorkbookClient.summary": "Summarize a range (count, sum, average, minimum, maximum).",
    "WorkbookClient.export_spreadsheet": "Start a whole-workbook XLSX/ODS export job.",
    "WorkbookClient.import_prepared": "Import a prepared CSV/spreadsheet preview into a sheet.",
    "WorkbookClient.set_localized": "Set a cell from a localized value after conversion.",
    "WorkbookClient.outcome": "Look up the durable outcome of an operation ID (use after `UnknownOutcome`).",
    "WorkbookClient.validate_receipt": "Check that a receipt matches the operation ID (and optionally committed).",
    "WorkbookClient.close": "Close the workbook handle on the service.",
}

SDK_EXCEPTIONS: tuple[str, ...] = ("APIError", "UnknownOutcome", "MetadataRefreshError", "CleanupError", "IntegrityError")
SDK_EXCEPTION_SUMMARIES: dict[str, str] = {
    "APIError": "The service rejected a request. `status` is the HTTP status and `body` the structured error (`code`, `message`, `outcome`, …).",
    "UnknownOutcome": "The acknowledgement for a mutation was lost. `operation_id` identifies it; call `outcome(operation_id)` before sending another mutation. `body['code']` is `OUTCOME_UNKNOWN`.",
}

SDK_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("Cells & Operations", ("read", "read_styles", "set", "set_localized", "apply", "outcome", "validate_receipt",
                            "operation_status", "cancel_operation", "find", "trace", "navigate", "summary", "refresh", "close")),
    ("Calculation", ("calculation_status", "wait_for_calculation", "calculate", "calculation")),
    ("Sheets, Styles & Merges", ("merges", "merge_cells", "unmerge_cells", "set_sheet_properties", "get_presentation",
                                 "set_presentation", "sheet_styles", "set_sheet_styles", "metadata", "set_metadata")),
    ("Sheet Tables, AutoFilter & Lists", ("sheet_tables", "save_sheet_table", "delete_sheet_table", "set_auto_filter",
                                          "clear_auto_filter", "declare_list", "records", "copy_records", "edit_records",
                                          "export_records", "reconcile_list", "export_list", "list_values")),
    ("Cell Attachments", ("attachments", "set_hyperlink", "delete_hyperlink", "add_comment", "edit_comment",
                          "delete_comment", "resolve_comment", "set_rich_text", "clear_rich_text")),
    ("Conditional Formatting", ("conditional_formats", "set_conditional_format",
                                 "delete_conditional_format", "reorder_conditional_formats")),
    ("Data Validation", ("validations", "validation_choices", "audit_validations",
                         "set_validation", "delete_validation")),
    ("Structured Tables & Relationships", ("tables", "create_table", "drop_table", "preview_table_schema", "alter_table",
                                           "preview_table", "promote_table", "read_table", "insert_records", "update_records",
                                           "delete_records", "preview_record_edits", "apply_record_preview", "create_relationship",
                                           "drop_relationship", "inspect_relationships", "preview_orphan_repair",
                                           "apply_orphan_repair", "create_index", "drop_index", "export_table")),
    ("SQL Queries", ("run_query", "run_saved_query", "query", "preview_query", "save_query", "query_definition",
                     "rename_query", "delete_query", "export_query", "publish_export")),
    ("Charts", ("charts", "create_chart", "update_chart", "delete_chart", "suggest_chart", "chart_job", "chart_job_status",
                "resolve_chart", "render_chart")),
    ("Python Code, Names & Macros", ("code", "save_module", "delete_module", "save_binding", "delete_binding", "run_macro",
                                     "names", "save_name", "delete_name")),
    ("Import, Export & Jobs", ("export_spreadsheet", "export_spreadsheet_file", "import_staged", "import_prepared",
                               "create_job", "operation_job")),
]


def _inline_code_html(text: str) -> str:
    """HTML-escape plain text and render `backtick` spans as <code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text))


def _sdk_signature(fn: Any, owner: str, name: str) -> str:
    try:
        sig = str(inspect.signature(fn))
    except (TypeError, ValueError):
        sig = "(…)"
    sig = re.sub(r"<object object at 0x[0-9A-Fa-f]+>", "<unset>", sig)
    sig = re.sub(r"^\(self,\s*", "(", sig).replace("(self)", "()")
    if name == "__init__":
        return f"{owner}{sig}"
    return f"{name}{sig}"


def _own_doc(obj: Any) -> str:
    doc = getattr(obj, "__doc__", None)
    return inspect.cleandoc(doc) if isinstance(doc, str) and doc.strip() else ""


def _sdk_endpoints(fn: Any, spec: dict[str, Any]) -> tuple[list[tuple[str, str]], list[str]]:
    """Best-effort REST routes and operation actions a client method wraps (from its source)."""
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        return [], []
    paths = spec.get("paths", {})
    routes: list[tuple[str, str]] = []
    for m in re.finditer(r"self\.base\s*\+\s*['\"]([^'\"]+)['\"]", src):
        full = "/v1/workbooks/{workbook}" + m.group(1)
        if full in paths:
            method = next(iter(paths[full])).upper()
            if (method, full) not in routes:
                routes.append((method, full))
    for m in re.finditer(r"request\(\s*['\"](/v1/[^'\"]+)['\"]", src):
        if m.group(1) in paths:
            method = next(iter(paths[m.group(1)])).upper()
            if (method, m.group(1)) not in routes:
                routes.append((method, m.group(1)))
    actions = []
    for m in re.finditer(r"self\.apply\(\s*['\"]([a-z_]+)['\"]", src):
        if m.group(1) not in actions:
            actions.append(m.group(1))
    return routes, actions


def generate_sdk_page(spec: dict[str, Any], search_items: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    from datahorizon import client as sdk

    op_actions = set(((spec.get("components", {}).get("schemas", {}).get("OperationRequest") or {})
                      .get("discriminator") or {}).get("mapping") or {})
    toc: list[dict[str, Any]] = []
    sections: list[str] = []
    total_methods = 0

    def method_card(cls_name: str, name: str, fn: Any, cat: str) -> str:
        key = f"{cls_name}.{name}"
        mid = "sdk-" + slugify(f"{cls_name}-{name}")
        sig = _sdk_signature(fn, cls_name, name)
        doc = _own_doc(fn)
        summary = SDK_SUMMARIES.get(key, "")
        first = doc.split("\n\n", 1)[0].replace("\n", " ") if doc else ""
        text = first or summary
        routes, actions = _sdk_endpoints(fn, spec)
        wraps = []
        for method, path in routes:
            aid = "api-" + slugify(f"{method}-{path}")
            wraps.append(f'<a href="rest-api-reference.html#{aid}"><code>{html.escape(method)} {html.escape(path)}</code></a>')
        for action in actions:
            if action in op_actions:
                wraps.append(f'<a href="rest-api-reference.html#op-{slugify(action)}">operation <code>{html.escape(action)}</code></a>')
            else:
                wraps.append(f"operation <code>{html.escape(action)}</code>")
        wraps_html = f'<p class="fn-rules"><strong>Wraps:</strong> {", ".join(wraps)}</p>' if wraps else ""
        rest = doc.split("\n\n", 1)[1] if doc and "\n\n" in doc else ""
        rest_html = f'<p class="fn-rules">{_inline_code_html(rest)}</p>' if rest else ""
        search_blob = f"{cls_name} {name} {sig} {text} {cat}"
        search_items.append({
            "kind": "sdk",
            "title": f"{cls_name}.{name}" if name != "__init__" else cls_name,
            "section": f"Python SDK · {cat}",
            "summary": text or sig,
            "text": search_blob,
            "url": f"reference/python-sdk-reference.html#{mid}",
        })
        return (
            f'<article class="sdk-card" id="{mid}" data-filter-item data-cat="{html.escape(cat.lower(), quote=True)}" '
            f'data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="api-head"><span class="fn-sig">{html.escape(sig)}</span>'
            f'<span class="card-tag tag-amber">{html.escape(cls_name)}</span></div>'
            + (f'<p class="fn-summary">{_inline_code_html(text)}</p>' if text else "")
            + f"{rest_html}{wraps_html}</article>"
        )

    def public_methods(cls: type) -> list[tuple[str, Any]]:
        out = []
        for name, member in vars(cls).items():
            if name.startswith("_") and name != "__init__":
                continue
            if isinstance(member, (staticmethod, classmethod)):
                member = member.__func__
            if callable(member):
                out.append((name, member))
        return out

    # Classes: LocalService, Client (flat lists), WorkbookClient (grouped)
    for cls_name in ("LocalService", "Client", "WorkbookClient"):
        cls = getattr(sdk, cls_name)
        cid = "sdk-" + slugify(cls_name)
        toc.append({"level": 2, "id": cid, "text": cls_name})
        methods = public_methods(cls)
        total_methods += sum(1 for n, _ in methods if n != "__init__")
        intro = SDK_CLASS_SUMMARIES.get(cls_name, "") or _own_doc(cls)
        cards: list[str] = []
        if cls_name == "WorkbookClient":
            by_name = dict(methods)
            grouped: set[str] = set()
            group_html = []
            for grp, names in SDK_GROUPS:
                present = [n for n in names if n in by_name]
                grouped.update(present)
                if not present:
                    continue
                group_html.append(
                    f'<h3 class="sdk-group">{html.escape(grp)}</h3>'
                    + "".join(method_card(cls_name, n, by_name[n], grp) for n in present)
                )
            leftovers = [n for n, _ in methods if n not in grouped and n != "__init__"]
            if leftovers:
                group_html.append(
                    '<h3 class="sdk-group">Other</h3>'
                    + "".join(method_card(cls_name, n, by_name[n], "Other") for n in leftovers)
                )
            cards.extend(group_html)
        else:
            for name, fn in methods:
                if name == "__init__":
                    cards.insert(0, method_card(cls_name, name, fn, cls_name))
                else:
                    cards.append(method_card(cls_name, name, fn, cls_name))
        sections.append(
            f"{_heading(2, cid, html.escape(cls_name))}"
            f'<p>{_inline_code_html(intro)}</p>{"".join(cards)}'
        )

    # Exceptions
    exc_cards = []
    for exc_name in SDK_EXCEPTIONS:
        exc = getattr(sdk, exc_name, None)
        if exc is None:
            continue
        eid = "sdk-" + slugify(exc_name)
        base = exc.__mro__[1].__name__
        text = _own_doc(exc) or SDK_EXCEPTION_SUMMARIES.get(exc_name, "")
        sig = _sdk_signature(exc.__init__, exc_name, "__init__")
        search_blob = f"{exc_name} {base} exception {text}"
        search_items.append({
            "kind": "sdk",
            "title": exc_name,
            "section": "Python SDK · Exceptions",
            "summary": text or f"Exception derived from {base}",
            "text": search_blob,
            "url": f"reference/python-sdk-reference.html#{eid}",
        })
        exc_cards.append(
            f'<article class="sdk-card" id="{eid}" data-filter-item data-cat="exceptions" '
            f'data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="api-head"><span class="fn-sig">{html.escape(sig)}</span>'
            f'<span class="card-tag tag-violet">{html.escape(base)}</span></div>'
            + (f'<p class="fn-summary">{_inline_code_html(text)}</p>' if text else "")
            + "</article>"
        )
    toc.append({"level": 2, "id": "sdk-exceptions", "text": "Exceptions"})
    sections.append(
        f'{_heading(2, "sdk-exceptions", "Exceptions")}'
        "<p>Every SDK exception carries a structured <code>body</code> dictionary with a <code>code</code>, so scripts can branch without parsing messages.</p>"
        + "".join(exc_cards)
    )

    example = _code_block(
        "from datahorizon.client import LocalService\n\n"
        "with LocalService() as client:\n"
        '    with client.open("demo.dhwb", create=True) as book:\n'
        '        book.set(1, 1, "Item")\n'
        '        book.set(1, 2, "=SUM(10, 25.5)")\n'
        '        print(book.read("Sheet1", 1, 1, 1, 2))',
        "python",
    )
    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From The Python SDK</div>
  <p>Generated by introspecting <code>service/datahorizon/client.py</code> ({total_methods} public methods across <code>LocalService</code>, <code>Client</code> and <code>WorkbookClient</code>). Signatures come from <code>inspect.signature</code>; <em>Wraps</em> links show the REST route or managed operation each method calls. For task-oriented examples see the <a href="../guide/python/python-sdk.html">Python Client SDK guide</a>.</p>
</div>
<p>The SDK uses only the Python standard library. Run scripts from the repository root with <code>PYTHONPATH=service</code> (PowerShell: <code>$env:PYTHONPATH = "service"</code>).</p>
{example}
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter SDK methods (e.g. read_table, run_query, outcome, chart)…" aria-label="Filter Python SDK methods">
    <span class="filter-count" data-filter-count aria-live="polite"></span>
  </div>
  {"".join(sections)}
</div>
"""
    return body, toc


# ---------- Validation ----------

class _LinkAnchorCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.hrefs: list[str] = []
        self.srcs: list[str] = []
        self.ext_assets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = dict(attrs)
        if ad.get("id"):
            self.ids.add(ad["id"])
        if tag in ("a", "link") and ad.get("href"):
            href = ad["href"]
            self.hrefs.append(href)
            if tag == "link" and href.startswith(("http://", "https://")):
                self.ext_assets.append(href)
        if tag in ("img", "script") and ad.get("src"):
            src = ad["src"]
            self.srcs.append(src)
            if src.startswith(("http://", "https://")):
                self.ext_assets.append(src)


def validate_site(out_dir: Path, search_items: list[dict[str, Any]] | None = None) -> list[str]:
    """Verify zero broken relative links, missing anchors, missing images, or external assets."""
    errors: list[str] = []
    out_root = out_dir.resolve()
    dev_root = (out_root / "dev").resolve()
    html_files = sorted(
        f for f in out_root.rglob("*.html")
        if not f.resolve().is_relative_to(dev_root)
    )
    parsed: dict[Path, _LinkAnchorCollector] = {}

    for f in html_files:
        rf = f.resolve()
        col = _LinkAnchorCollector()
        page_text = rf.read_text(encoding="utf-8")
        col.feed(page_text)
        parsed[rf] = col
        for ext in col.ext_assets:
            errors.append(f"{rf.relative_to(out_root)}: external asset dependency not allowed: {ext}")
        for tok in find_unresolved_tokens(page_text):
            errors.append(f"{rf.relative_to(out_root)}: unresolved documentation token {tok}")
        ctrl = re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", page_text)
        if ctrl:
            errors.append(
                f"{rf.relative_to(out_root)}: control character U+{ord(ctrl.group(0)):04X} in generated HTML"
            )

    for rf, col in parsed.items():
        rel_f = rf.relative_to(out_root)
        for ref in col.hrefs + col.srcs:
            lower = ref.strip().lower()
            if lower.startswith(("javascript:", "vbscript:", "data:")):
                errors.append(f"{rel_f}: disallowed URL scheme: {ref}")
                continue
            if lower.startswith(("http://", "https://", "mailto:")):
                continue
            parts = urlsplit(ref)
            if parts.path == "":
                if parts.fragment and parts.fragment not in col.ids:
                    errors.append(f"{rel_f}: broken local anchor #{parts.fragment}")
                continue
            target = (rf.parent / parts.path).resolve()
            try:
                target.relative_to(out_root)
            except ValueError:
                errors.append(f"{rel_f}: link escapes site root: {ref}")
                continue
            if not target.exists():
                errors.append(f"{rel_f}: missing target {ref}")
            elif target.suffix == ".html" and parts.fragment and not target.is_relative_to(dev_root):
                tcol = parsed.get(target)
                if tcol is None or parts.fragment not in tcol.ids:
                    errors.append(f"{rel_f}: broken anchor {ref}")

    if search_items:
        for item in search_items:
            for field in ("title", "summary", "text"):
                for tok in find_unresolved_tokens(str(item.get(field, ""))):
                    errors.append(f"search-index: unresolved documentation token {tok} in {item.get('url', '')}")
            url = item.get("url", "")
            parts = urlsplit(url)
            target = (out_root / parts.path).resolve()
            if not target.exists():
                errors.append(f"search-index: missing target {url}")
            elif target.suffix == ".html" and parts.fragment and not target.is_relative_to(dev_root):
                tcol = parsed.get(target)
                if tcol is None or parts.fragment not in tcol.ids:
                    errors.append(f"search-index: broken anchor {url}")

    return errors


# ---------- Main Site Builder ----------

def build_site(
    out_dir: Path,
    validate: bool = True,
    dev_docs_dir: Path | None = None,
) -> dict[str, Any]:
    content_dir = DOCS_USER_DIR / "content"
    svg_dir = DOCS_USER_DIR / "assets" / "svg"

    # Load live service catalogs once and compute build tokens before touching the output dir
    catalog, openapi_spec = load_service_modules()
    tokens = doc_tokens(catalog, openapi_spec)
    site_cfg = expand_tokens_deep(
        json.loads((DOCS_USER_DIR / "site.json").read_text(encoding="utf-8")), tokens, "docs/user/site.json"
    )
    tmpl = string.Template(expand_tokens(
        (DOCS_USER_DIR / "templates" / "page.html").read_text(encoding="utf-8"), tokens, "docs/user/templates/page.html"
    ))
    stamp = build_stamp()

    missing_pages = [
        p["slug"] for sec in site_cfg["sections"] for p in sec["pages"]
        if not p.get("generated") and not (content_dir / f"{p['slug']}.md").is_file()
    ]
    if missing_pages:
        raise FileNotFoundError(
            "site.json lists pages without Markdown sources: "
            + ", ".join(f"docs/user/content/{slug}.md" for slug in missing_pages)
        )
    unknown_generated = [
        p["slug"] for sec in site_cfg["sections"] for p in sec["pages"]
        if p.get("generated") and p["generated"] not in ("functions", "cli", "openapi", "sdk")
    ]
    if unknown_generated:
        raise ValueError(f"site.json pages with unknown 'generated' kind: {', '.join(unknown_generated)}")

    out_resolved = out_dir.resolve()
    dev_src: Path | None = None
    if dev_docs_dir is not None:
        dev_src = dev_docs_dir.resolve()
        if not (dev_src / "index.html").is_file():
            raise FileNotFoundError(f"Doxygen HTML directory missing index.html: {dev_src}")
        if dev_src == out_resolved or dev_src.is_relative_to(out_resolved) or out_resolved.is_relative_to(dev_src):
            raise ValueError(
                f"Doxygen source directory ({dev_src}) must not overlap output directory ({out_resolved})"
            )

    if out_resolved.exists():
        shutil.rmtree(out_resolved)
    out_resolved.mkdir(parents=True, exist_ok=True)

    has_dev_docs = False
    if dev_src is not None:
        shutil.copytree(dev_src, out_resolved / "dev")
        has_dev_docs = True

    # Copy static assets (CSS, JS, images) + DataHorizon brand icons from desktop/icons/png
    assets_src = DOCS_USER_DIR / "assets"
    assets_dst = out_dir / "assets"
    for sub in ("css", "js", "img"):
        src_sub = assets_src / sub
        dst_sub = assets_dst / sub
        dst_sub.mkdir(parents=True, exist_ok=True)
        if src_sub.exists():
            for item in src_sub.iterdir():
                if item.is_file():
                    shutil.copy2(item, dst_sub / item.name)

    icons_src = REPO_ROOT / "desktop" / "icons" / "png"
    for icon_name in ("datahorizon-32.png", "datahorizon-64.png", "datahorizon-128.png"):
        icon_file = icons_src / icon_name
        if icon_file.exists():
            shutil.copy2(icon_file, assets_dst / "img" / icon_name)

    # Flatten ordered page list for prev/next pagination
    flat_pages: list[dict[str, Any]] = []
    for sec in site_cfg["sections"]:
        for p in sec["pages"]:
            flat_pages.append({**p, "section_id": sec["id"], "section_title": sec["title"], "domain": sec["domain"]})

    search_items: list[dict[str, Any]] = []

    def render_top_nav(root_prefix: str, active_section_id: str | None) -> str:
        links = []
        for sec in site_cfg["sections"]:
            first_slug = sec["pages"][0]["slug"]
            cur = ' aria-current="true"' if sec["id"] == active_section_id else ""
            label = sec.get("nav_title") or sec["title"]
            links.append(f'<a href="{root_prefix}{first_slug}.html"{cur}>{html.escape(label)}</a>')
        if has_dev_docs:
            links.append(f'<a href="{root_prefix}dev/index.html">Developer API</a>')
        return "\n        ".join(links)

    def render_sidebar(root_prefix: str, active_slug: str | None) -> str:
        blocks = []
        for sec in site_cfg["sections"]:
            dom = sec["domain"]
            lis = []
            for p in sec["pages"]:
                cur = ' aria-current="page"' if p["slug"] == active_slug else ""
                lis.append(f'<li><a href="{root_prefix}{p["slug"]}.html"{cur}>{html.escape(p["title"])}</a></li>')
            blocks.append(
                f'<section class="nav-section">'
                f'<h2 class="nav-section-title"><span class="domain-dot domain-{dom}" aria-hidden="true"></span>'
                f'{html.escape(sec["title"])}</h2>'
                f'<ul class="nav-list">{"".join(lis)}</ul></section>'
            )
        if has_dev_docs:
            blocks.append(
                f'<section class="nav-section">'
                f'<h2 class="nav-section-title"><span class="domain-dot domain-petrol" aria-hidden="true"></span>'
                f'Developer API</h2>'
                f'<ul class="nav-list"><li><a href="{root_prefix}dev/index.html">C++ &amp; Python API (Doxygen)</a></li></ul></section>'
            )
        return "\n".join(blocks)

    def render_footer(root_prefix: str) -> str:
        dev_link = (
            f' · <a href="{root_prefix}dev/index.html">Developer API (Doxygen)</a>'
            if has_dev_docs else ""
        )
        return (
            f'<footer class="site-footer">'
            f'<span>DataHorizon · {html.escape(site_cfg["version_label"])}'
            f' · <span class="build-stamp" title="Git commit and UTC build date">Build '
            f'<code>{html.escape(stamp["sha"])}</code> · {html.escape(stamp["date"])} UTC</span>{dev_link}</span>'
            f'<span>Licensed under {html.escape(site_cfg["license"])} · Self-contained offline-ready HTML</span>'
            f"</footer>"
        )

    # 1. Build Landing Page (index.html)
    index_md = (content_dir / "index.md").read_text(encoding="utf-8")
    dev_card_html = (
        '  <a class="feature-card" href="@root/dev/index.html">\n'
        '    <span class="card-tag tag-petrol">Doxygen API</span>\n'
        '    <h3>Developer API Reference</h3>\n'
        '    <p>Unified searchable C++17 / Qt Widgets desktop and Python 3 service, engine, SDK, and CLI documentation generated with Doxygen.</p>\n'
        '  </a>'
        if has_dev_docs else ""
    )
    index_md = expand_tokens(index_md, tokens, "docs/user/content/index.md")
    index_md = index_md.replace("<!-- dev-docs-card -->", dev_card_html)
    index_md = index_md.replace(
        '<div class="card-grid" data-ref-grid>',
        '<div class="card-grid two-col">' if has_dev_docs else '<div class="card-grid">',
    )
    idx_renderer = MarkdownRenderer("./", svg_dir, assets_src)
    idx_html = idx_renderer.render(index_md)
    idx_shell = (
        f'<div class="docs-shell is-landing">'
        f'<main id="main-content" class="landing-wrap">{idx_html}{render_footer("./")}</main>'
        f"</div>"
    )
    (out_dir / "index.html").write_text(
        tmpl.substitute(
            root_prefix="./",
            page_title=html.escape(site_cfg["title"]),
            meta_description=html.escape(site_cfg["tagline"], quote=True),
            version_label="Preview",
            top_nav_html=render_top_nav("./", None),
            sidebar_html=render_sidebar("./", None),
            body_shell_html=idx_shell,
        ),
        encoding="utf-8",
    )
    search_items.append({
        "kind": "page",
        "title": site_cfg["title"],
        "section": "Home",
        "summary": site_cfg["tagline"],
        "text": strip_html_text(idx_html)[:1500],
        "url": "index.html",
    })
    if has_dev_docs:
        search_items.append({
            "kind": "page",
            "title": "Developer API Reference (Doxygen)",
            "section": "Developer API",
            "summary": "Unified searchable C++17 / Qt Widgets desktop and Python 3 service, engine, SDK, and CLI API documentation.",
            "text": "Doxygen C++ Qt Widgets desktop Python service engine SDK CLI API developer documentation classes namespaces modules",
            "url": "dev/index.html",
        })

    # 2. Build All Guide & Reference Pages
    for idx, page in enumerate(flat_pages):
        slug = page["slug"]
        rel_html = f"{slug}.html"
        root_prefix = rel_prefix_for(rel_html)
        gen_kind = page.get("generated")
        is_wide = gen_kind in ("functions", "cli", "openapi")

        if gen_kind == "functions":
            body_html, toc = generate_functions_page(catalog, search_items)
        elif gen_kind == "cli":
            body_html, toc = generate_cli_page(search_items)
        elif gen_kind == "openapi":
            body_html, toc = generate_openapi_page(openapi_spec, search_items)
        elif gen_kind == "sdk":
            body_html, toc = generate_sdk_page(openapi_spec, search_items)
        else:
            md_path = content_dir / f"{slug}.md"
            md_text = expand_tokens(md_path.read_text(encoding="utf-8"), tokens, f"docs/user/content/{slug}.md")
            renderer = MarkdownRenderer(root_prefix, svg_dir, assets_src)
            body_html = renderer.render(md_text)
            toc = renderer.toc

        if gen_kind:
            body_html = expand_tokens(body_html, tokens, f"generated page {slug}")

        # Add page to search index
        search_items.append({
            "kind": "page",
            "title": page["title"],
            "section": page["section_title"],
            "summary": page["summary"],
            "text": strip_html_text(body_html)[:4000],
            "url": rel_html,
        })

        # Prev / Next pagination
        pager_parts = []
        if idx > 0:
            prev_p = flat_pages[idx - 1]
            pager_parts.append(
                f'<a class="pager-card prev" href="{root_prefix}{prev_p["slug"]}.html">'
                f'<span class="pager-dir">← Previous</span>'
                f'<span class="pager-title">{html.escape(prev_p["title"])}</span></a>'
            )
        if idx + 1 < len(flat_pages):
            next_p = flat_pages[idx + 1]
            pager_parts.append(
                f'<a class="pager-card next" href="{root_prefix}{next_p["slug"]}.html">'
                f'<span class="pager-dir">Next →</span>'
                f'<span class="pager-title">{html.escape(next_p["title"])}</span></a>'
            )
        pager_html = f'<nav class="page-pager" aria-label="Page pagination">{"".join(pager_parts)}</nav>' if pager_parts else ""

        toc_html = ""
        if not is_wide and toc:
            toc_items = "".join(
                f'<li class="toc-h{t["level"]}"><a href="#{t["id"]}">{html.escape(t["text"])}</a></li>'
                for t in toc
            )
            toc_html = (
                f'<aside class="toc-aside" aria-label="On this page">'
                f'<h2 class="toc-title">On this page</h2>'
                f'<ul class="toc-list">{toc_items}</ul></aside>'
            )

        dom = page["domain"]
        badge_cls = f"section-badge domain-{dom}-badge" if dom != "emerald" else "section-badge"
        shell_cls = "docs-shell is-wide" if is_wide else "docs-shell"
        sidebar_html = render_sidebar(root_prefix, slug)

        body_shell = f"""
<div class="{shell_cls}">
  <aside class="sidebar" aria-label="Documentation sections">
    {sidebar_html}
  </aside>
  <main id="main-content" class="main-content">
    <div class="article-wrap">
      <nav class="breadcrumbs" aria-label="Breadcrumb">
        <a href="{root_prefix}index.html">Home</a>
        <span aria-hidden="true">/</span>
        <span>{html.escape(page["section_title"])}</span>
        <span aria-hidden="true">/</span>
        <span aria-current="page">{html.escape(page["title"])}</span>
      </nav>
      <header class="article-header">
        <div class="{badge_cls}">{html.escape(page["section_title"])}</div>
        <h1>{html.escape(page["title"])}</h1>
        <p class="article-lead">{html.escape(page["summary"])}</p>
      </header>
      <article class="prose">
        {body_html}
      </article>
      {pager_html}
      {render_footer(root_prefix)}
    </div>
  </main>
  {toc_html}
</div>
"""
        out_path = out_dir / rel_html
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            tmpl.substitute(
                root_prefix=root_prefix,
                page_title=html.escape(f'{page["title"]} — {site_cfg["title"]}'),
                meta_description=html.escape(page["summary"], quote=True),
                version_label="Preview",
                top_nav_html=render_top_nav(root_prefix, page["section_id"]),
                sidebar_html=sidebar_html,
                body_shell_html=body_shell,
            ),
            encoding="utf-8",
        )

    # 3. Emit dual Search Index (JSON + JS for file:// portability) and .nojekyll
    index_json = json.dumps(search_items, ensure_ascii=False, separators=(",", ":"))
    safe_js_json = index_json.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    (assets_dst / "search-index.json").write_text(index_json, encoding="utf-8")
    (assets_dst / "search-index.js").write_text(f"window.DH_SEARCH_INDEX={safe_js_json};\n", encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    errors: list[str] = []
    if validate:
        errors = validate_site(out_dir, search_items)

    return {
        "out_dir": str(out_dir),
        "pages_built": len(flat_pages) + 1,
        "functions_indexed": len(catalog["functions"]),
        "search_entries": len(search_items),
        "has_dev_docs": has_dev_docs,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build DataHorizon static HTML user documentation.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Output directory (default: build/docs)")
    parser.add_argument("--no-validate", action="store_true", help="Skip link/anchor/portability checks")
    dev_grp = parser.add_mutually_exclusive_group()
    dev_grp.add_argument(
        "--with-dev-docs",
        action="store_true",
        help="Also generate Doxygen developer API docs (requires doxygen) and bundle them under <out>/dev/",
    )
    dev_grp.add_argument(
        "--dev-docs-dir",
        type=Path,
        default=None,
        help="Path to a prebuilt Doxygen HTML directory (containing index.html) to bundle under <out>/dev/",
    )
    parser.add_argument(
        "--strict-dev-docs",
        action="store_true",
        help="Fail the build if Doxygen emits any warnings (used with --with-dev-docs)",
    )
    args = parser.parse_args()
    if args.strict_dev_docs and not args.with_dev_docs:
        parser.error("--strict-dev-docs requires --with-dev-docs")

    try:
        if args.with_dev_docs:
            import tempfile
            tools_dir = str(Path(__file__).resolve().parent)
            if tools_dir not in sys.path:
                sys.path.insert(0, tools_dir)
            import build_dev_docs

            with tempfile.TemporaryDirectory(prefix="datahorizon-dev-docs-") as tmp_dev:
                dev_html = Path(tmp_dev) / "html"
                dev_res = build_dev_docs.build_dev_docs(dev_html, strict=args.strict_dev_docs)
                print(
                    f"Built Doxygen developer docs ({dev_res['html_files']} HTML files, "
                    f"dot={'yes' if dev_res['have_dot'] else 'no'}, warnings={len(dev_res['warnings'])})"
                )
                result = build_site(args.out, validate=not args.no_validate, dev_docs_dir=dev_html)
        else:
            result = build_site(args.out, validate=not args.no_validate, dev_docs_dir=args.dev_docs_dir)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Built {result['pages_built']} HTML pages "
        f"({result['functions_indexed']} formula functions, {result['search_entries']} search entries"
        f"{', + Doxygen /dev/' if result['has_dev_docs'] else ''}) -> {result['out_dir']}"
    )
    if result["errors"]:
        print(f"Validation failed with {len(result['errors'])} error(s):", file=sys.stderr)
        for err in result["errors"]:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("Validation passed: 0 broken links, 0 missing anchors, 0 external asset dependencies.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
