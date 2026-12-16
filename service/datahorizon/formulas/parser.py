# SPDX-License-Identifier: GPL-3.0-only
"""Bounded Excel formula tokenizer and recursive-descent / Pratt parser."""

import re

from .errors import FormulaError
from .refs import is_cell_address, is_valid_col, is_valid_row

SHEET_PREFIX = r"(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z_0-9]*(?::[A-Za-z_][A-Za-z_0-9]*)?)!"
REF = rf"(?:{SHEET_PREFIX})?\$?[A-Za-z]{{1,3}}\$?[1-9][0-9]*"
COLREF = rf"(?:{SHEET_PREFIX})\$?[A-Za-z]{{1,3}}(?![A-Za-z_0-9.\\[]|\s*\()|\$[A-Za-z]{{1,3}}(?![A-Za-z_0-9.\\[]|\s*\()"
ROWREF = rf"(?:{SHEET_PREFIX})\$?[1-9][0-9]*(?![A-Za-z_0-9.])|\$[1-9][0-9]*(?![A-Za-z_0-9.])"
ERROR_TOKEN = r"(?i:#(?:REF!|DIV/0!|VALUE!|NAME\?|NUM!|N/A|NULL!|SPILL!|CALC!))"

TOKEN = re.compile(
    rf'\s*(?:'
    rf'(?P<ref>{REF})(?![A-Za-z_0-9.\\[]|\s*\()|'
    rf'(?P<colref>{COLREF})|'
    rf'(?P<rowref>{ROWREF})|'
    rf'(?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)|'
    rf'(?P<string>"(?:[^"]|"")*")|'
    rf'(?P<error>{ERROR_TOKEN})|'
    rf'(?P<name>[A-Za-z_\\][A-Za-z_0-9.\\]*)|'
    rf'(?P<op><=|>=|<>|[+*/%^&(),:=<>{{}};@#-]))'
)

_EXT_SHEET_AFTER_BRACKET = re.compile(r"[A-Za-z_][A-Za-z_0-9]*(?::[A-Za-z_][A-Za-z_0-9]*)?!")


def _match_balanced_brackets(source: str, pos: int) -> int | None:
    """Return index immediately after the balanced ``]`` matching ``source[pos] == '['``, or None."""
    depth = 0
    n = len(source)
    i = pos
    while i < n:
        ch = source[i]
        if ch == "'" and i + 1 < n:
            i += 2
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None

_PRECEDENCE = {
    "=": 5,
    "<>": 5,
    "<": 5,
    ">": 5,
    "<=": 5,
    ">=": 5,
    "&": 7,
    "+": 10,
    "-": 10,
    "*": 20,
    "/": 20,
    "^": 40,
    "%": 45,
    " ": 48,
    ":": 50,
    "#": 55,
}

_REF_END_KINDS = frozenset(("ref", "colref", "rowref", "structured_ref"))
_REF_START_KINDS = frozenset(("ref", "colref", "rowref", "structured_ref"))


def _is_unquoted_3d_cell_prefix(
    text: str,
    *,
    kind: str = "ref",
    adjacent_to_colon: bool = False,
) -> tuple[str, str] | None:
    """Disambiguate unquoted ``first:last!body`` when ``first`` is a range endpoint rather than a 3D sheet.

    Returns ``(endpoint_kind, first)`` when ``text`` should split before ``:last!body``, else ``None``.
    """
    if "!" not in text or text.startswith("'"):
        return None
    prefix, _ = text.rsplit("!", 1)
    if ":" not in prefix:
        return None
    first, _ = prefix.split(":", 1)
    if is_cell_address(first):
        return ("ref", first)
    if not adjacent_to_colon:
        if kind == "colref" and is_valid_col(first):
            return ("colref", first)
        if kind == "rowref" and is_valid_row(first):
            return ("rowref", first)
    return None


def scoped_nodes(tree, *, xlsx=False):
    """Yield every node with the visible LET/LAMBDA identifiers.

    Include each declaration in its own scope, but visit its initializer
    before binding it. Postfix call arguments belong to the outer scope.
    """
    pending = [(tree, frozenset())]
    while pending:
        node, env = pending.pop()
        kind = node[0]
        yield node, env
        if kind == "call":
            fn, args = node[1:]
            binder = fn.removeprefix("_XLFN.") if xlsx else fn
            if fn not in env and binder == "LET" and len(args) >= 3 and len(args) % 2:
                for name, value in zip(args[:-1:2], args[1::2]):
                    pending.append((value, env))
                    if name[0] == "name":
                        env = env | {name[1].upper()}
                    pending.append((name, env))
                pending.append((args[-1], env))
            elif fn not in env and binder == "LAMBDA" and args:
                env = env | {arg[1].upper() for arg in args[:-1] if arg[0] == "name"}
                pending.extend((arg, env) for arg in args)
            else:
                pending.extend((arg, env) for arg in args)
        elif kind in ("binary", "range", "intersect"):
            pending.extend((child, env) for child in node[2:])
        elif kind == "unary":
            pending.append((node[2], env))
        elif kind in ("union", "call_expr"):
            pending.extend((child, env) for child in node[2])
            if kind == "call_expr":
                pending.append((node[1], env))
        elif kind == "array":
            pending.extend((child, env) for row in node[1] for child in row)


def scoped_identifiers(tree, *, xlsx=False):
    """Yield just the identifiers from the lexical traversal."""
    for node, env in scoped_nodes(tree, xlsx=xlsx):
        if node[0] in ("name", "call"):
            yield node, env


def _is_callable_node(node) -> bool:
    """Return True when ``node`` can evaluate to a callable (LAMBDA, curried call_expr, or branch returning one)."""
    kind = node[0]
    if kind == "call_expr":
        return True
    if kind == "call":
        fn, args = node[1], node[2]
        if fn == "LAMBDA":
            return True
        if fn == "LET":
            return bool(args) and _is_callable_node(args[-1])
        if fn in ("IF", "CHOOSE"):
            return any(_is_callable_node(arg) for arg in args[1:])
        if fn in ("IFERROR", "IFNA"):
            return any(_is_callable_node(arg) for arg in args)
        if fn == "IFS":
            return any(_is_callable_node(arg) for arg in args[1::2])
        if fn == "SWITCH":
            return any(_is_callable_node(arg) for arg in args[2::2]) or (
                len(args) >= 4 and len(args) % 2 == 0 and _is_callable_node(args[-1])
            )
    return False


class Parser:
    def __init__(self, source, *, track_spans=False):
        # Optional reference/range offsets use node identity so repeated A1
        # occurrences stay distinct without changing the calculator's AST.
        self.spans = {} if track_spans else None
        self.token_spans = [] if track_spans else None
        # Complete token intervals for rewriting array operators and their
        # file-format function spellings, including grouped operands.
        self.operator_tokens = [] if track_spans else None
        self.call_tokens = [] if track_spans else None
        offset = len(source) - len(source.lstrip()) if track_spans else 0
        stripped = source.strip()

        raw: list[list] = []  # [kind, value, span_start, span_end, had_space]
        pos = 0
        n_stripped = len(stripped)
        while pos < n_stripped:
            ws_start = pos
            while pos < n_stripped and stripped[pos].isspace():
                pos += 1
            if pos >= n_stripped:
                break
            had_space = pos > ws_start
            # Bare structured reference `[...]` (excluding external workbook prefixes like `[1]Sheet1!A1`).
            if stripped[pos] == "[":
                br_end = _match_balanced_brackets(stripped, pos)
                if br_end is None:
                    raise FormulaError("#VALUE!", "Unbalanced brackets in structured reference")
                if _EXT_SHEET_AFTER_BRACKET.match(stripped, br_end):
                    raise FormulaError("#VALUE!", f"External workbook reference is unsupported near {stripped[pos:pos + 20]}")
                raw.append(["structured_ref", (None, stripped[pos + 1:br_end - 1]), offset + pos, offset + br_end, had_space])
                pos = br_end
                if len(raw) > 1024:
                    raise FormulaError("#LIMIT!", "Formula has too many tokens")
                continue

            match = TOKEN.match(stripped, pos)
            if not match:
                raise FormulaError("#VALUE!", f"Unsupported syntax near {stripped[pos:pos + 20]}")
            kind = match.lastgroup
            val = match[kind]
            tok_start = match.start(kind)
            tok_end = match.end(kind)

            # Table-qualified structured reference `TableName[...]` (no whitespace before `[`).
            if kind == "name" and tok_end < n_stripped and stripped[tok_end] == "[":
                br_end = _match_balanced_brackets(stripped, tok_end)
                if br_end is None:
                    raise FormulaError("#VALUE!", "Unbalanced brackets in structured reference")
                raw.append(["structured_ref", (val, stripped[tok_end + 1:br_end - 1]), offset + tok_start, offset + br_end, had_space])
                pos = br_end
                if len(raw) > 1024:
                    raise FormulaError("#LIMIT!", "Formula has too many tokens")
                continue

            # Disambiguate `A1:Other!B2` / `A:Sheet2!C` where unquoted `first:last!` looks like a 3D sheet prefix.
            if kind in ("ref", "colref", "rowref"):
                preceded_by_colon = bool(raw and raw[-1][0] == "op" and raw[-1][1] == ":")
                followed_by_colon = stripped[match.end():].lstrip().startswith(":")
                split = _is_unquoted_3d_cell_prefix(
                    val,
                    kind=kind,
                    adjacent_to_colon=preceded_by_colon or followed_by_colon,
                )
                if split is not None:
                    kind, val = split
                    tok_end = tok_start + len(val)
                    pos = tok_end
                else:
                    pos = match.end()
            else:
                pos = match.end()

            raw.append([kind, val, offset + tok_start, offset + tok_end, had_space])
            if len(raw) > 1024:
                raise FormulaError("#LIMIT!", "Formula has too many tokens")

        # Promote bare column (`A:C`) and row (`2:5`) range endpoints adjacent to `:`.
        for i in range(1, len(raw) - 1):
            if raw[i][0] == "op" and raw[i][1] == ":":
                left = raw[i - 1]
                right = raw[i + 1]
                left_is_col = left[0] == "colref" or (left[0] == "name" and is_valid_col(left[1]))
                right_is_col = right[0] == "colref" or (right[0] == "name" and is_valid_col(right[1]))
                if left_is_col and right_is_col:
                    left[0] = "colref"
                    right[0] = "colref"
                    continue
                left_is_row = left[0] == "rowref" or (left[0] == "number" and is_valid_row(left[1]))
                right_is_row = right[0] == "rowref" or (right[0] == "number" and is_valid_row(right[1]))
                if left_is_row and right_is_row:
                    left[0] = "rowref"
                    right[0] = "rowref"

        # Build final token list, inserting implicit space intersection tokens only
        # when whitespace separates two reference-capable expressions.
        self.tokens = []
        n = len(raw)
        for i, item in enumerate(raw):
            kind, val, s_start, s_end, had_space = item
            if i > 0 and had_space:
                prev_kind, prev_val = raw[i - 1][0], raw[i - 1][1]
                prev_ends_ref = (
                    prev_kind in _REF_END_KINDS
                    or (prev_kind == "name" and prev_val.upper() not in ("TRUE", "FALSE"))
                    or (prev_kind == "op" and prev_val in (")", "#"))
                )
                next_is_call = (
                    kind == "name"
                    and i + 1 < n
                    and raw[i + 1][0] == "op"
                    and raw[i + 1][1] == "("
                )
                curr_starts_ref = (
                    kind in _REF_START_KINDS
                    or (kind == "name" and val.upper() not in ("TRUE", "FALSE"))
                    or (kind == "op" and val == "(")
                    or next_is_call
                )
                if prev_ends_ref and curr_starts_ref and not (prev_kind == "name" and kind == "op" and val == "("):
                    self.tokens.append(("op", " "))
                    if track_spans:
                        self.token_spans.append((raw[i - 1][3], s_start))
                    if len(self.tokens) > 1024:
                        raise FormulaError("#LIMIT!", "Formula has too many tokens")
            self.tokens.append((kind, val))
            if track_spans:
                self.token_spans.append((s_start, s_end))
            if len(self.tokens) > 1024:
                raise FormulaError("#LIMIT!", "Formula has too many tokens")

        self.tokens.append(("end", ""))
        self.pos = 0

    def take(self):
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def require(self, value):
        if self.take()[1] != value:
            raise FormulaError("#VALUE!", f"Expected {value}")

    def _parse_arg_list(self, depth):
        args = []
        if self.tokens[self.pos][1] != ")":
            while True:
                if self.tokens[self.pos][1] in (",", ")"):
                    args.append(("missing",))
                else:
                    args.append(self.expression(depth=depth + 1))
                if self.tokens[self.pos][1] != ",":
                    break
                self.take()
        self.require(")")
        return args

    def _parse_array_element(self, depth):
        if depth > 128:
            raise FormulaError("#LIMIT!", "Formula nesting limit exceeded")
        kind, value = self.take()
        if kind == "number":
            return ("literal", float(value))
        if kind == "string":
            return ("literal", value[1:-1].replace('""', '"'))
        if kind == "error":
            return ("error", value.upper())
        if kind == "name" and value.upper() in ("TRUE", "FALSE"):
            return ("literal", value.upper() == "TRUE")
        if kind == "op" and value in ("+", "-"):
            nkind, nval = self.take()
            if nkind != "number":
                raise FormulaError("#VALUE!", "Array literal elements must be constants")
            num = float(nval)
            return ("literal", -num if value == "-" else num)
        raise FormulaError("#VALUE!", "Array literal elements must be constants")

    def _parse_array_literal(self, depth):
        rows = []
        while True:
            row = [self._parse_array_element(depth + 1)]
            while self.tokens[self.pos][1] == ",":
                self.take()
                row.append(self._parse_array_element(depth + 1))
            if rows and len(row) != len(rows[0]):
                raise FormulaError("#VALUE!", "Array literal rows must have equal length")
            rows.append(row)
            if self.tokens[self.pos][1] != ";":
                break
            self.take()
        self.require("}")
        return ("array", rows)

    def expression(self, minimum=0, depth=0):
        if depth > 128:
            raise FormulaError("#LIMIT!", "Formula nesting limit exceeded")
        start = self.pos
        kind, value = self.take()
        callable_primary = False
        if kind == "number":
            node = ("literal", float(value))
        elif kind == "string":
            node = ("literal", value[1:-1].replace('""', '"'))
        elif kind == "ref":
            node = ("ref", value)
            if self.spans is not None:
                self.spans[id(node)] = self.token_spans[start]
        elif kind == "colref":
            node = ("_colref", value)
            if self.spans is not None:
                self.spans[id(node)] = self.token_spans[start]
        elif kind == "rowref":
            node = ("_rowref", value)
            if self.spans is not None:
                self.spans[id(node)] = self.token_spans[start]
        elif kind == "error":
            node = ("error", value.upper())
        elif kind == "op" and value in ("+", "-"):
            node = ("unary", value, self.expression(30, depth + 1))
        elif kind == "op" and value == "@":
            node = ("unary", "@", self.expression(46, depth + 1))
            if self.operator_tokens is not None:
                self.operator_tokens.append(("@", start, self.pos - 1))
        elif kind == "op" and value == "{":
            node = self._parse_array_literal(depth + 1)
        elif kind == "op" and value == "(":
            first = self.expression(depth=depth + 1)
            if self.tokens[self.pos][1] == ",":
                items = [first]
                while self.tokens[self.pos][1] == ",":
                    self.take()
                    items.append(self.expression(depth=depth + 1))
                self.require(")")
                node = ("union", ",", items)
                if self.spans is not None:
                    self.spans[id(node)] = (self.token_spans[start][0], self.token_spans[self.pos - 1][1])
            else:
                self.require(")")
                node = first
                callable_primary = True
        elif kind == "structured_ref":
            node = ("structured_ref", value[0], value[1])
            if self.spans is not None:
                self.spans[id(node)] = self.token_spans[start]
        elif kind == "name":
            if value.upper() in ("TRUE", "FALSE") and self.tokens[self.pos][1] != "(":
                node = ("literal", value.upper() == "TRUE")
            elif self.tokens[self.pos][1] == "(":
                self.take()  # consume "("
                args = self._parse_arg_list(depth)
                node = ("call", value.upper(), args)
                if self.spans is not None:
                    self.spans[id(node)] = self.token_spans[start]
                    self.call_tokens.append((node, start, self.pos - 1))
                callable_primary = True
            else:
                node = ("name", value)
                if self.spans is not None:
                    self.spans[id(node)] = self.token_spans[start]
        else:
            raise FormulaError("#VALUE!", "Incomplete formula")

        postfix_depth = depth
        while True:
            next_kind, next_val = self.tokens[self.pos]
            # Postfix dynamic call: e.g. LAMBDA(x, x*2)(5), LAMBDA(x, x+1) (5), or (LAMBDA(x, x+1)) (5)
            is_direct_call = (
                next_kind == "op"
                and next_val == "("
                and (callable_primary or node[0] in ("call", "call_expr"))
            )
            is_spaced_call = (
                next_kind == "op"
                and next_val == " "
                and self.pos + 1 < len(self.tokens)
                and self.tokens[self.pos + 1] == ("op", "(")
                and _is_callable_node(node)
            )
            if is_direct_call or is_spaced_call:
                if 55 < minimum:
                    break
                postfix_depth += 1
                if postfix_depth > 128:
                    raise FormulaError("#LIMIT!", "Formula nesting limit exceeded")
                if is_spaced_call:
                    self.take()  # consume " "
                self.take()  # consume "("
                args = self._parse_arg_list(postfix_depth)
                node = ("call_expr", node, args)
                callable_primary = True
                continue
            if next_kind != "op" or next_val not in _PRECEDENCE:
                break
            op = next_val
            power = _PRECEDENCE[op]
            if power < minimum:
                break
            self.take()
            if op in ("%", "#"):
                postfix_depth += 1
                if postfix_depth > 128:
                    raise FormulaError("#LIMIT!", "Formula nesting limit exceeded")
                node = ("unary", op, node)
                if op == "#" and self.operator_tokens is not None:
                    self.operator_tokens.append(("#", start, self.pos - 1))
                callable_primary = False
                continue
            postfix_depth = depth
            callable_primary = False
            right = self.expression(power if op == "^" else power + 1, depth + 1)
            if op == ":":
                if node[0] in ("_colref", "_rowref") or right[0] in ("_colref", "_rowref"):
                    if node[0] != right[0]:
                        raise FormulaError("#REF!", "Range endpoints must have matching reference kinds")
                    left_ref = ("ref", node[1])
                    right_ref = ("ref", right[1])
                    if self.spans is not None:
                        self.spans[id(left_ref)] = self.spans.pop(id(node))
                        self.spans[id(right_ref)] = self.spans.pop(id(right))
                    node, right = left_ref, right_ref
                node = ("range", ":", node, right)
                if self.spans is not None:
                    # Include endpoint parentheses when replacing a whole range,
                    # but retain each leaf reference's own span for ordinary edits.
                    self.spans[id(node)] = (self.token_spans[start][0], self.token_spans[self.pos - 1][1])
            elif op == " ":
                node = ("intersect", " ", node, right)
                if self.spans is not None:
                    self.spans[id(node)] = (self.token_spans[start][0], self.token_spans[self.pos - 1][1])
            else:
                node = ("binary", op, node, right)

        if minimum <= 50 and node[0] in ("_colref", "_rowref"):
            raise FormulaError("#VALUE!", "Incomplete row or column reference")
        return node

    def parse(self):
        node = self.expression()
        if self.tokens[self.pos][0] != "end":
            raise FormulaError("#VALUE!", "Unexpected trailing input")
        return node
