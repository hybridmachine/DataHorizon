# SPDX-License-Identifier: GPL-3.0-only
"""Decides whether the calculator can evaluate an imported formula, and why not."""

import re

from .formula import SUPPORTED_FUNCTIONS, FormulaError, Parser, split_ref
from .formula_refs import RefRange, scan
from .formulas.refs import ADDRESS, DYNAMIC_REF_FUNCTIONS, split_sheet_prefix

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


def _is_valid_range_endpoint(node, env):
    kind = node[0]
    if kind == "ref":
        return True
    if kind == "call":
        return node[1] in DYNAMIC_REF_FUNCTIONS or node[1] in env
    if kind == "call_expr":
        return True
    if kind == "unary" and node[1] == "#":
        return True
    if kind == "name" and node[1].upper() in env:
        return True
    return False


def _walk(tree, sheets, body, spans):
    pending = [(tree, frozenset(), False)]
    while pending:
        item, env, in_call_arg = pending.pop()
        kind = item[0]
        if kind == "call":
            fn_name, args = item[1], item[2]
            if fn_name not in env and fn_name not in SUPPORTED_FUNCTIONS:
                return ("formula.unsupported_function", fn_name)
            if fn_name == "LET" and fn_name not in env and len(args) >= 3 and len(args) % 2 == 1:
                cur_env = env
                to_visit = []
                for idx in range(0, len(args) - 1, 2):
                    name_node, val_node = args[idx], args[idx + 1]
                    if name_node[0] != "name":
                        to_visit.append((name_node, cur_env, False))
                    to_visit.append((val_node, cur_env, True))
                    if name_node[0] == "name":
                        cur_env = cur_env | {name_node[1].upper()}
                to_visit.append((args[-1], cur_env, in_call_arg))
                pending.extend(reversed(to_visit))
            elif fn_name == "LAMBDA" and fn_name not in env and len(args) >= 1:
                param_names = set()
                to_visit = []
                for param in args[:-1]:
                    if param[0] == "name":
                        param_names.add(param[1].upper())
                    else:
                        to_visit.append((param, env, False))
                to_visit.append((args[-1], env | frozenset(param_names), False))
                pending.extend(reversed(to_visit))
            else:
                pending.extend((arg, env, True) for arg in reversed(args))
        elif kind == "call_expr":
            pending.extend((arg, env, True) for arg in reversed(item[2]))
            pending.append((item[1], env, False))
        elif kind == "missing":
            continue
        elif kind == "array":
            return ("formula.array", "")
        elif kind == "structured_ref":
            return ("formula.syntax", "")
        elif kind == "name":
            upper = item[1].upper()
            if upper in env or (in_call_arg and upper in SUPPORTED_FUNCTIONS):
                continue
            return ("formula.name", item[1])
        elif kind == "union":
            pending.extend((child, env, False) for child in reversed(item[2]))
        elif kind == "intersect":
            pending.append((item[3], env, False))
            pending.append((item[2], env, False))
        elif kind == "range":
            left_node, right_node = item[2], item[3]
            if left_node[0] == "ref" and right_node[0] == "ref":
                l_sheet, l_ext, l_3d, l_cell = _ref_sheet_info(left_node[1])
                r_sheet, r_ext, r_3d, r_cell = _ref_sheet_info(right_node[1])
                if l_ext or r_ext:
                    return ("formula.external_reference", "")
                if l_3d or r_3d or not (l_cell and r_cell):
                    begin, end = spans[id(item)]
                    return ("formula.unsupported_reference", body[begin:end])
                left, right = split_ref(left_node[1])[0], split_ref(right_node[1])[0]
                if right is not None and (left is None or _fold(left) != _fold(right)):
                    return ("formula.syntax", "range spans different sheets")
                pending.append((right_node, env, False))
                pending.append((left_node, env, False))
            elif _is_valid_range_endpoint(left_node, env) and _is_valid_range_endpoint(right_node, env):
                pending.append((right_node, env, False))
                pending.append((left_node, env, False))
            else:
                return ("formula.syntax", "range endpoints must be cell references")
        elif kind == "binary":
            pending.append((item[3], env, False))
            pending.append((item[2], env, False))
        elif kind == "unary":
            pending.append((item[2], env, False))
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
