# SPDX-License-Identifier: GPL-3.0-only
"""Decides whether the calculator can evaluate an imported formula, and why not."""

import re

from .formula import SUPPORTED_FUNCTIONS, FormulaError, Parser, split_ref
from .formula_refs import RefRange, scan
from .formulas.refs import ADDRESS, split_sheet_prefix

_STRING = re.compile(r'"(?:[^"]|"")*"')
_CALL = re.compile(r"([A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_0-9]+)*)\s*\(")
_BOOLEAN = ("TRUE", "FALSE")


def _fold(name):
    # SQLite NOCASE is ASCII-only, unlike str.casefold().
    return name.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))


def status(source, sheet_names):
    """None when the calculator can evaluate ``source``; else ``(category, detail)``."""
    if any((ord(c) < 32 and c not in "\t\n\r") or ord(c) in (65534, 65535) for c in source):
        return ("formula.syntax", "")
    body = source[1:] if source.startswith("=") else source
    try:
        parser = Parser(body, track_spans=True)
        tree = parser.parse()
        found = _walk(tree, {_fold(n) for n in (sheet_names or ())}, body, parser.spans)
    except FormulaError:
        return _classify_failure(body)
    if found == ("formula.syntax", "range endpoints must be cell references"):
        # Fallback check for scanner-recognized unsupported references.
        return _unsupported_reference("=" + body, scan("=" + body) or []) or found
    return found


def _ref_sheet_info(ref_text):
    """Inspect a ref token's sheet prefix and body without raising on non-A1 bodies."""
    if "!" in ref_text:
        raw_prefix, body = ref_text.rsplit("!", 1)
    else:
        raw_prefix, body = None, ref_text
    sheet_first, sheet_last, _ = split_sheet_prefix(ref_text)
    is_external = raw_prefix is not None and "[" in raw_prefix
    is_3d = sheet_last is not None or (sheet_first is not None and ":" in sheet_first)
    is_cell = ADDRESS.fullmatch(body) is not None
    return sheet_first, is_external, is_3d, is_cell


def _walk(tree, sheets, body, spans):
    pending = [tree]
    while pending:
        item = pending.pop()
        kind = item[0]
        if kind == "call":
            if item[1] not in SUPPORTED_FUNCTIONS:
                return ("formula.unsupported_function", item[1])
            pending.extend(reversed(item[2]))
        elif kind == "array":
            return ("formula.array", "")
        elif kind == "name":
            return ("formula.name", item[1])
        elif kind in ("call_expr", "missing"):
            return ("formula.syntax", "")
        elif kind == "union":
            pending.extend(reversed(item[2]))
        elif kind == "intersect":
            pending.extend((item[3], item[2]))
        elif kind == "range":
            if not (item[2][0] == item[3][0] == "ref"):
                return ("formula.syntax", "range endpoints must be cell references")
            l_sheet, l_ext, l_3d, l_cell = _ref_sheet_info(item[2][1])
            r_sheet, r_ext, r_3d, r_cell = _ref_sheet_info(item[3][1])
            if l_ext or r_ext:
                return ("formula.external_reference", "")
            if l_3d or r_3d or not (l_cell and r_cell):
                begin, end = spans[id(item)]
                return ("formula.unsupported_reference", body[begin:end])
            left, right = split_ref(item[2][1])[0], split_ref(item[3][1])[0]
            if right is not None and (left is None or _fold(left) != _fold(right)):
                return ("formula.syntax", "range spans different sheets")
            pending.extend((item[3], item[2]))
        elif kind == "binary":
            pending.extend((item[3], item[2]))
        elif kind == "unary":
            if item[1] in ("@", "#"):
                return ("formula.syntax", "")
            pending.append(item[2])
        elif kind == "ref":
            name, is_ext, is_3d, is_cell = _ref_sheet_info(item[1])
            if is_ext:
                return ("formula.external_reference", "")
            if is_3d or not is_cell:
                return ("formula.unsupported_reference", item[1])
            if name is not None and _fold(name) not in sheets:
                return ("formula.missing_sheet", name)
    return None


def _endpoints(item):
    return (item.first, item.last) if isinstance(item, RefRange) else (item,)


def _unsupported_reference(source, items):
    """A whole-row, whole-column or 3D reference the calculator cannot read, as (category, reference text)."""
    for item in items:
        first, *_ignored = ends = _endpoints(item)
        if any(ref.kind != "cell" or ref.sheet_last is not None for ref in ends):
            return ("formula.unsupported_reference", source[first.prefix_start:ends[-1].end])
    return None


def _classify_failure(body):
    items = scan("=" + body) or []
    if any(ref.external for item in items for ref in _endpoints(item)):
        return ("formula.external_reference", "")
    bare = _STRING.sub('""', body)
    if "{" in bare:
        return ("formula.array", "")
    # An unavailable function is still the most useful thing to report on syntax failures.
    for call in _CALL.finditer(bare):
        if call[1].upper() not in SUPPORTED_FUNCTIONS:
            return ("formula.unsupported_function", call[1].upper())
    if (reference := _unsupported_reference("=" + body, items)):
        return reference
    try:
        tokens = Parser(body).tokens
    except FormulaError:
        return ("formula.syntax", "")
    for index, (kind, value) in enumerate(tokens):
        if kind == "name" and value.upper() not in _BOOLEAN and tokens[index + 1][1] != "(":
            return ("formula.name", value)
    return ("formula.syntax", "")
