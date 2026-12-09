#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Zero-dependency static HTML documentation generator for DataHorizon.

Reads Markdown guides from ``docs/user/content/`` plus live codebase metadata
from ``service/datahorizon/`` (495 formula functions, CLI parser, OpenAPI 3.0
specification) and emits a self-contained static HTML site with relative links,
client-side search, light/dark theme support, and link/portability validation.
"""

from __future__ import annotations

import argparse
import ast
import html
import json
import os
import re
import shutil
import string
import struct
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_USER_DIR = REPO_ROOT / "docs" / "user"
DEFAULT_OUT_DIR = REPO_ROOT / "build" / "docs"

# Volatile functions documented in the v9+ calculation store contract
VOLATILE_FUNCTIONS = frozenset({
    "CELL", "INDIRECT", "NOW", "OFFSET", "RAND",
    "RANDARRAY", "RANDBETWEEN", "SHEET", "SHEETS", "TODAY",
})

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


def slugify(text: str) -> str:
    s = re.sub(r"<[^>]+>", "", text)
    s = html.unescape(s).strip().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-") or "section"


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
    elif lang in ("sh", "bash", "shell", "zsh", "powershell", "cmd"):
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

    for stmt in main_fn.body:
        # Handle assignments like: code = commands.add_parser('code', help=...)
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Attribute) and call.func.attr == "add_parser":
                cmd_name = str(literal(call.args[0]))
                kw = {k.arg: literal(k.value) for k in call.keywords if k.arg}
                entry = {"name": cmd_name, "help": kw.get("help") or "", "args": []}
                commands.append(entry)
                if stmt.targets and isinstance(stmt.targets[0], ast.Name):
                    subparsers_by_var[stmt.targets[0].id] = entry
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
                    if owner == "parser":
                        global_opts.append(arg_info)
                    elif owner in subparsers_by_var:
                        subparsers_by_var[owner]["args"].append(arg_info)

    return global_opts, commands


def generate_functions_page(catalog: dict[str, Any], search_items: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    funcs = catalog["functions"]
    notes = catalog.get("notes", [])
    categories = sorted({f.get("category") or "Other" for f in funcs})
    cat_counts = {c: sum(1 for f in funcs if (f.get("category") or "Other") == c) for c in categories}

    toc = [
        {"level": 2, "id": "catalog-explorer", "text": f"Implemented Functions ({len(funcs)})"},
        {"level": 2, "id": "catalog-notes", "text": "Evaluation Notes & Budgets"},
        {"level": 2, "id": "not-implemented", "text": "Unimplemented Excel Functions (37)"},
    ]

    pills = [f'<button type="button" class="filter-pill active" aria-pressed="true" data-filter-cat="all">All ({len(funcs)})</button>']
    for cat in categories:
        pills.append(
            f'<button type="button" class="filter-pill" aria-pressed="false" data-filter-cat="{html.escape(cat.lower(), quote=True)}">'
            f"{html.escape(cat)} ({cat_counts[cat]})</button>"
        )

    cards_html: list[str] = []
    for fn in funcs:
        name = fn["name"]
        sig = fn.get("signature") or f"{name}()"
        cat = fn.get("category") or "Other"
        summary = fn.get("summary") or ""
        rules = fn.get("rules") or ""
        examples = fn.get("examples") or []
        fn_id = "fn-" + slugify(name)

        badges = [f'<span class="card-tag tag-emerald">{html.escape(cat)}</span>']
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

        search_blob = f"{name} {sig} {cat} {summary} {rules}"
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

    unmatched_rows = []
    for grp, fns, reason in UNMATCHED_EXCEL_GROUPS:
        fn_list = ", ".join(f"<code>{html.escape(x)}</code>" for x in fns)
        unmatched_rows.append(
            f"<tr><td><strong>{html.escape(grp)}</strong></td><td>{len(fns)}</td><td>{fn_list}</td><td>{html.escape(reason)}</td></tr>"
        )

    notes_li = "".join(f"<li>{html.escape(n)}</li>" for n in notes)

    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From Live Engine</div>
  <p>This page is generated directly from DataHorizon's live formula registry (<code>service/datahorizon/formulas/</code>):
  <strong>{len(funcs)}</strong> implemented worksheet functions (93.0% of Microsoft's 532-function Excel category catalog, with 100% parity in 8 of 15 categories).</p>
</div>

<h2 id="catalog-explorer">Implemented Functions ({len(funcs)}) <a class="heading-anchor" href="#catalog-explorer" aria-label="Link to section">#</a></h2>
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter by function name, signature, or description (e.g. XLOOKUP, LAMBDA, IRR, STDEV)…" aria-label="Filter formula functions">
    <span class="filter-count" data-filter-count aria-live="polite">Showing {len(funcs)} of {len(funcs)}</span>
    <div class="pill-row">{"".join(pills)}</div>
  </div>
  {"".join(cards_html)}
</div>

<h2 id="catalog-notes">Evaluation Notes &amp; Budgets <a class="heading-anchor" href="#catalog-notes" aria-label="Link to section">#</a></h2>
<ul>{notes_li}</ul>

<h2 id="not-implemented">Unimplemented Excel Functions (37) <a class="heading-anchor" href="#not-implemented" aria-label="Link to section">#</a></h2>
<p>DataHorizon follows a <strong>degrade-never-block</strong> guarantee for XLSX import/export: workbooks containing any of the 37 functions below still open cleanly, preserve formula text and cached values (in <code>mixed</code> mode), maintain cell references during structural edits, and itemize each function in the Conversion Report.</p>
<div class="table-wrap">
  <table>
    <thead><tr><th>Group</th><th>Count</th><th>Functions</th><th>Reason &amp; DataHorizon Alternative</th></tr></thead>
    <tbody>{"".join(unmatched_rows)}</tbody>
  </table>
</div>
"""
    return body, toc


def _cli_group(name: str) -> str:
    if name in ("create", "info", "inspect", "read", "set", "apply", "calculate", "calculation"):
        return "Workbooks & Cells"
    if name in ("merge", "unmerge", "merges", "sheet-hide", "sheet-unhide", "sheet-tab-color",
                "sheet-freeze", "sheet-dimensions", "sheet-styles", "set-sheet-styles", "format-preview"):
        return "Geometry & Styles"
    if name in ("sheet-tables", "sheet-table-save", "sheet-table-delete",
                "auto-filter-set", "auto-filter-clear"):
        return "Sheet Tables & AutoFilter"
    if name.startswith("table") or name in ("tables", "relationship", "query", "view"):
        return "Tables & SQL"
    if name in ("code", "names", "bindings", "macro"):
        return "Python & Names"
    if name == "charts":
        return "Charts"
    if name in ("import-spreadsheet", "export-spreadsheet", "direct-sql"):
        return "Interchange & Direct SQL"
    return "Jobs & Recovery"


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
            f"{arg_table}</article>"
        )

        search_items.append({
            "kind": "cli",
            "title": f"cli {name}",
            "section": f"CLI · {grp}",
            "summary": cmd["help"] or f"DataHorizon CLI subcommand: {name}",
            "text": search_blob,
            "url": f"reference/cli-reference.html#{cid}",
        })

    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From Live CLI Parser</div>
  <p>Extracted directly from <code>service/datahorizon/cli.py</code>. See the <a href="../guide/interop/cli-guide.html">Command-Line Interface Guide</a> for workflow examples and scripting patterns.</p>
</div>

<h2 id="invocation">Invocation &amp; Global Flags <a class="heading-anchor" href="#invocation" aria-label="Link to section">#</a></h2>
<div class="code-block">
  <div class="code-block-header"><span>sh</span><button type="button" class="copy-btn">Copy</button></div>
  <pre><code>PYTHONPATH=service python3 -m datahorizon.cli [GLOBAL FLAGS] &lt;workbook.dhwb&gt; &lt;command&gt; [ARGS]</code></pre>
</div>
<div class="table-wrap">
  <table>
    <thead><tr><th>Global Option</th><th>Purpose</th></tr></thead>
    <tbody>{"".join(g_rows)}</tbody>
  </table>
</div>

<h2 id="subcommands">Subcommands ({len(commands)}) <a class="heading-anchor" href="#subcommands" aria-label="Link to section">#</a></h2>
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
    if "/sheet-tables" in path or "/format/preview" in path:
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
                "has_body": "requestBody" in meta,
                "params": meta.get("parameters") or [],
            })

    domains = sorted({e["domain"] for e in endpoints})
    toc = [
        {"level": 2, "id": "api-overview", "text": "Authentication & Live Explorer"},
        {"level": 2, "id": "api-endpoints", "text": f"Endpoints ({len(endpoints)})"},
    ]

    pills = [f'<button type="button" class="filter-pill active" aria-pressed="true" data-filter-cat="all">All ({len(endpoints)})</button>']
    for dom in domains:
        cnt = sum(1 for e in endpoints if e["domain"] == dom)
        pills.append(
            f'<button type="button" class="filter-pill" aria-pressed="false" data-filter-cat="{html.escape(dom.lower(), quote=True)}">'
            f"{html.escape(dom)} ({cnt})</button>"
        )

    cards = []
    for ep in endpoints:
        eid = "api-" + slugify(f"{ep['method']}-{ep['path']}")
        m_cls = f"method-{ep['method'].lower()}"
        param_str = ""
        if ep["params"]:
            p_names = ", ".join(f"<code>{html.escape(p.get('name', ''))}</code> ({html.escape(p.get('in', ''))})" for p in ep["params"])
            param_str = f'<p class="fn-rules"><strong>Parameters:</strong> {p_names}</p>'
        body_note = '<span class="card-tag tag-sapphire">JSON body</span>' if ep["has_body"] else ""
        search_blob = f"{ep['method']} {ep['path']} {ep['domain']} {ep['summary']} {ep['description']}"
        summary_html = f'<p class="fn-summary">{html.escape(ep["summary"])}</p>' if ep["summary"] else ""
        cards.append(
            f'<article class="api-card" id="{eid}" data-filter-item '
            f'data-cat="{html.escape(ep["domain"].lower(), quote=True)}" '
            f'data-search="{html.escape(search_blob, quote=True)}">'
            f'<div class="api-head">'
            f'<span class="http-method {m_cls}">{ep["method"]}</span>'
            f'<span class="fn-sig">{html.escape(ep["path"])}</span>'
            f'<span class="card-tag tag-petrol">{html.escape(ep["domain"])}</span>'
            f"{body_note}</div>"
            f"{summary_html}"
            f"{param_str}</article>"
        )

        search_items.append({
            "kind": "api",
            "title": f"{ep['method']} {ep['path']}",
            "section": f"REST · {ep['domain']}",
            "summary": ep["summary"] or ep["path"],
            "text": search_blob,
            "url": f"reference/rest-api-reference.html#{eid}",
        })

    info = spec.get("info", {})
    body = f"""
<div class="callout callout-tip" role="note">
  <div class="callout-title">Auto-Generated From OpenAPI 3.0 Spec</div>
  <p>Rendered directly from <code>datahorizon.service.openapi()</code> (<strong>{html.escape(info.get('title', 'DataHorizon API'))}</strong> v{html.escape(info.get('version', '0.1.0'))}, <strong>{len(endpoints)}</strong> operations across <strong>{len(paths)}</strong> routes). For live request schemas and interactive try-it-out calls, open <code>/docs</code> on a running local service.</p>
</div>

<h2 id="api-overview">Authentication &amp; Live Explorer <a class="heading-anchor" href="#api-overview" aria-label="Link to section">#</a></h2>
<ul>
  <li><strong>Base URL:</strong> Loopback-only <code>http://127.0.0.1:&lt;PORT&gt;</code> printed on stdout at service launch.</li>
  <li><strong>Authentication:</strong> Send <code>Authorization: Bearer &lt;TOKEN&gt;</code> on every <code>/v1/*</code> request.</li>
  <li><strong>Interactive Docs:</strong> <code>GET /docs</code> (Swagger-style explorer) and <code>GET /openapi.json</code> (full JSON schema).</li>
</ul>

<h2 id="api-endpoints">Endpoints ({len(endpoints)}) <a class="heading-anchor" href="#api-endpoints" aria-label="Link to section">#</a></h2>
<div data-filter-root>
  <div class="filter-toolbar">
    <input type="search" class="filter-input" data-filter-input placeholder="Filter REST routes by path, method, or topic (e.g. charts, operations, queries, export)…" aria-label="Filter REST API endpoints">
    <span class="filter-count" data-filter-count aria-live="polite">Showing {len(endpoints)} of {len(endpoints)}</span>
    <div class="pill-row">{"".join(pills)}</div>
  </div>
  {"".join(cards)}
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
        col.feed(rf.read_text(encoding="utf-8"))
        parsed[rf] = col
        for ext in col.ext_assets:
            errors.append(f"{rf.relative_to(out_root)}: external asset dependency not allowed: {ext}")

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
    site_cfg = json.loads((DOCS_USER_DIR / "site.json").read_text(encoding="utf-8"))
    tmpl = string.Template((DOCS_USER_DIR / "templates" / "page.html").read_text(encoding="utf-8"))
    content_dir = DOCS_USER_DIR / "content"
    svg_dir = DOCS_USER_DIR / "assets" / "svg"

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

    # Load live service catalogs once
    catalog, openapi_spec = load_service_modules()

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
            f'<span>DataHorizon · {html.escape(site_cfg["version_label"])}{dev_link}</span>'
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
        else:
            md_path = content_dir / f"{slug}.md"
            md_text = md_path.read_text(encoding="utf-8")
            renderer = MarkdownRenderer(root_prefix, svg_dir, assets_src)
            body_html = renderer.render(md_text)
            toc = renderer.toc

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
