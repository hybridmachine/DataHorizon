# SPDX-License-Identifier: GPL-3.0-only
"""Decides whether the calculator can evaluate an imported formula, and why not."""

import re

from .formula import SUPPORTED_FUNCTIONS, FormulaError, Parser
from .formula_refs import RefRange, scan
from .formulas.parser import scoped_identifiers
from .formulas.registry import REGISTRY
from .formulas.refs import ADDRESS, DYNAMIC_REF_FUNCTIONS, parse_ref_endpoint, split_sheet_prefix
from .sheet_tables import parse_structured_spec

_STRING = re.compile(r'"(?:[^"]|"")*"')
_CALL = re.compile(r"([A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_0-9]+)*)\s*\(")
_BOOLEAN = ("TRUE", "FALSE")


def _fold(name):
    # SQLite NOCASE is ASCII-only, unlike str.casefold().
    return name.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))


def array_expression(source):
    """Check syntax and known call arities before discarding any cached result."""
    try:
        parser = Parser(source.removeprefix("="), track_spans=True)
        tree = parser.parse()
    except (FormulaError, RecursionError):
        return None
    local_calls = set()
    for call, env in scoped_identifiers(tree):
        if call[0] != "call":
            continue
        if call[1] in env:
            local_calls.add(id(call))
            continue
        spec = REGISTRY.get(call[1])
        if spec and (len(call[2]) < spec.min_args or (spec.max_args is not None and len(call[2]) > spec.max_args)):
            return None
    return parser, tree, local_calls


def status(source, sheet_names, *, defined_names=None, sheet_tables=None, current_sheet=None, current_cell=None):
    """None when the calculator can evaluate ``source``; else ``(category, detail)``."""
    if any((ord(c) < 32 and c not in "\t\n\r") or ord(c) in (65534, 65535) for c in source):
        return ("formula.syntax", "")
    body = source[1:] if source.startswith("=") else source
    known_names = frozenset(_fold(n) for n in defined_names) if defined_names else frozenset()
    table_map = None
    if sheet_tables is not None:
        if isinstance(sheet_tables, dict):
            table_map = {_fold(k): v for k, v in sheet_tables.items()}
        else:
            table_map = {_fold(t["name"]): t for t in sheet_tables if isinstance(t, dict) and t.get("name")}
    cur_sheet_fold = _fold(current_sheet) if isinstance(current_sheet, str) else None
    try:
        parser = Parser(body, track_spans=True)
        tree = parser.parse()
        found = _walk(
            tree,
            {_fold(n) for n in (sheet_names or ())},
            body,
            parser.spans,
            known_names=known_names,
            table_map=table_map,
            current_sheet=cur_sheet_fold,
            current_cell=current_cell,
        )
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
    return sheet_first, sheet_last, is_external, is_3d, is_cell


def _is_valid_range_endpoint(node, env, known_names=frozenset(), table_map=None):
    kind = node[0]
    if kind == "ref":
        return True
    if kind == "structured_ref":
        return table_map is not None
    if kind == "call":
        return node[1] in DYNAMIC_REF_FUNCTIONS or node[1] in env or _fold(node[1]) in known_names
    if kind == "call_expr":
        return True
    if kind == "unary" and node[1] == "#":
        return True
    if kind == "name":
        folded = _fold(node[1])
        return node[1].upper() in env or folded in known_names or (table_map is not None and folded in table_map)
    return False


def _find_implicit_table(table_map, current_sheet, current_cell):
    if not table_map or current_sheet is None:
        return None
    for tbl in table_map.values():
        if not isinstance(tbl, dict):
            continue
        t_sheet = tbl.get("sheet")
        if t_sheet is not None and _fold(t_sheet) != current_sheet:
            continue
        if current_cell is None:
            return tbl
        r, c = current_cell
        if tbl.get("r1", 1) <= r <= tbl.get("r2", 0) and tbl.get("c1", 1) <= c <= tbl.get("c2", 0):
            return tbl
    return None


def _check_sheets(s1, s2, sheets):
    if s1 is not None and _fold(s1) not in sheets:
        return ("formula.missing_sheet", s1)
    if s2 is not None and _fold(s2) not in sheets:
        return ("formula.missing_sheet", s2)
    return None


def _walk(tree, sheets, body, spans, *, known_names=frozenset(), table_map=None, current_sheet=None, current_cell=None):
    pending = [(tree, frozenset(), False)]
    while pending:
        item, env, in_call_arg = pending.pop()
        kind = item[0]
        if kind == "call":
            fn_name, args = item[1], item[2]
            if fn_name not in env and fn_name not in SUPPORTED_FUNCTIONS and _fold(fn_name) not in known_names:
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
            for row_items in reversed(item[1]):
                pending.extend((child, env, False) for child in reversed(row_items))
        elif kind == "structured_ref":
            tname, spec_text = item[1], item[2]
            try:
                parse_structured_spec(spec_text)
            except FormulaError:
                return ("formula.syntax", "")
            if table_map is None:
                return ("formula.syntax", "")
            if tname is not None:
                if _fold(tname) not in table_map:
                    return ("formula.name", tname)
            else:
                if _find_implicit_table(table_map, current_sheet, current_cell) is None:
                    return ("formula.syntax", "")
        elif kind == "name":
            upper = item[1].upper()
            folded = _fold(item[1])
            if (
                upper in env
                or (in_call_arg and upper in SUPPORTED_FUNCTIONS)
                or folded in known_names
                or (table_map is not None and folded in table_map)
            ):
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
                _, _, l_ext, _, _ = _ref_sheet_info(left_node[1])
                _, _, r_ext, _, _ = _ref_sheet_info(right_node[1])
                if l_ext or r_ext:
                    return ("formula.external_reference", "")
                try:
                    l_s1, l_s2, l_kind, _, _ = parse_ref_endpoint(left_node[1])
                    r_s1, r_s2, r_kind, _, _ = parse_ref_endpoint(right_node[1])
                except FormulaError:
                    return ("formula.syntax", "")
                if l_kind != r_kind:
                    return ("formula.syntax", "range endpoints must have matching reference kinds")
                if r_s1 is not None and (
                    l_s1 is None
                    or _fold(l_s1) != _fold(r_s1)
                    or (l_s2 is None) != (r_s2 is None)
                    or (l_s2 is not None and _fold(l_s2) != _fold(r_s2))
                ):
                    return ("formula.syntax", "range spans different sheets")
                missing = _check_sheets(l_s1, l_s2, sheets)
                if missing is not None:
                    return missing
            elif _is_valid_range_endpoint(left_node, env, known_names, table_map) and _is_valid_range_endpoint(
                right_node, env, known_names, table_map
            ):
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
            _, _, is_ext, _, _ = _ref_sheet_info(item[1])
            if is_ext:
                return ("formula.external_reference", "")
            try:
                s1, s2, rkind, _, _ = parse_ref_endpoint(item[1])
            except FormulaError:
                return ("formula.syntax", "")
            if rkind != "cell":
                return ("formula.unsupported_reference", item[1])
            missing = _check_sheets(s1, s2, sheets)
            if missing is not None:
                return missing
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
