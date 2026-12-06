# SPDX-License-Identifier: GPL-3.0-only
"""Safe, pure-Python XPath 1.0 evaluator over xml.etree.ElementTree.

Rejects DOCTYPE/ENTITY declarations (XXE/billion-laughs safety), bounds XML
input to 64 KiB, builds a parent/child/document-order index, and evaluates core
XPath 1.0 axes, predicates, operators, and functions while calling an optional
budget ``check()`` callback during traversal.
"""

from dataclasses import dataclass
import io
import math
import re
import xml.etree.ElementTree as ET


MAX_XML_BYTES = 65_536
MAX_XPATH_CHARS = 4_096
MAX_PARSE_DEPTH = 64

_DISALLOWED_DECL_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_XPATH_NUM_RE = re.compile(r"^\s*-(?:\d+(?:\.\d*)?|\.\d+)\s*$|^\s*(?:\d+(?:\.\d*)?|\.\d+)\s*$")
_ASCII_WS_RE = re.compile(r"[ \t\r\n]+")

_VALID_AXES = frozenset((
    "child",
    "descendant",
    "descendant-or-self",
    "parent",
    "ancestor",
    "ancestor-or-self",
    "following-sibling",
    "preceding-sibling",
    "following",
    "preceding",
    "self",
    "attribute",
))

_REVERSE_AXES = frozenset((
    "parent",
    "ancestor",
    "ancestor-or-self",
    "preceding-sibling",
    "preceding",
))

_NODE_TYPES = frozenset(("node", "text", "comment", "processing-instruction"))
_OPERATOR_WORDS = frozenset(("and", "or", "mod", "div"))
_NON_OP_PREV_PUNCT = frozenset(("@", "::", "(", "[", ","))


class XPathError(Exception):
    """Raised on malformed XML, disallowed DTD/entity declarations, or invalid XPath."""


class NodeSet(list):
    """Ordered list of XPath nodes in document order."""


@dataclass(frozen=True)
class RootNode:
    element: ET.Element


@dataclass(frozen=True)
class TextNode:
    parent: ET.Element
    text: str


@dataclass(frozen=True)
class AttrNode:
    parent: ET.Element
    qname: str
    local_name: str
    ns_uri: str
    value: str


def _split_clark(tag: str, uri_to_prefix: dict[str, str]) -> tuple[str, str, str]:
    """Split ElementTree Clark notation '{uri}local' into (qname, local_name, ns_uri)."""
    if tag.startswith("{"):
        end = tag.find("}")
        if end != -1:
            uri = tag[1:end]
            local = tag[end + 1 :]
            prefix = uri_to_prefix.get(uri, "")
            qname = f"{prefix}:{local}" if prefix else local
            return qname, local, uri
    return tag, tag, ""


class XPathDocument:
    """Indexed XML document supporting all XPath 1.0 axes and string-value rules."""

    def __init__(self, xml_text: str, *, check=None, max_xml_bytes: int = MAX_XML_BYTES):
        if not isinstance(xml_text, str) or not xml_text.strip():
            raise XPathError("XML input must be non-empty text")
        if len(xml_text.encode("utf-8")) > max_xml_bytes:
            raise XPathError(f"XML input exceeds {max_xml_bytes} bytes")
        if _DISALLOWED_DECL_RE.search(xml_text):
            raise XPathError("XML DOCTYPE and ENTITY declarations are disallowed")

        self.check = check
        uri_to_prefix: dict[str, str] = {}
        root_elem: ET.Element | None = None
        try:
            for event, item in ET.iterparse(io.StringIO(xml_text), events=("start-ns", "start")):
                if check is not None:
                    check()
                if event == "start-ns":
                    prefix, uri = item
                    if uri not in uri_to_prefix:
                        uri_to_prefix[uri] = prefix
                elif root_elem is None:
                    root_elem = item
        except ET.ParseError as error:
            raise XPathError(f"Malformed XML: {error}") from error
        if root_elem is None:
            raise XPathError("XML document has no root element")

        self.uri_to_prefix = uri_to_prefix

        # Build exact pre-order doc_order with interleaved TextNodes and Elements.
        self.root = RootNode(root_elem)
        self.parent_map: dict[int, object] = {id(self.root): None}
        self.children_map: dict[int, list] = {id(self.root): [root_elem]}
        self.attrs_map: dict[int, list[AttrNode]] = {}
        self.doc_order: dict[int, int] = {id(self.root): 0}
        self.all_nodes: list = [self.root]
        self.elem_meta: dict[int, tuple[str, str, str]] = {}

        order_counter = 1
        dfs_stack: list[tuple[object, object]] = [(root_elem, self.root)]
        while dfs_stack:
            node, parent = dfs_stack.pop()
            if check is not None and order_counter % 64 == 0:
                check()
            nid = id(node)
            self.parent_map[nid] = parent
            self.doc_order[nid] = order_counter
            order_counter += 1
            self.all_nodes.append(node)

            if isinstance(node, ET.Element):
                self.elem_meta[nid] = _split_clark(node.tag, uri_to_prefix)
                attrs: list[AttrNode] = []
                for attr_key, attr_val in node.attrib.items():
                    aqname, alocal, auri = _split_clark(attr_key, uri_to_prefix)
                    anode = AttrNode(node, aqname, alocal, auri, attr_val)
                    aid = id(anode)
                    self.parent_map[aid] = node
                    self.doc_order[aid] = order_counter
                    order_counter += 1
                    attrs.append(anode)
                self.attrs_map[nid] = attrs

                children: list = []
                if node.text:
                    children.append(TextNode(node, node.text))
                for child in node:
                    children.append(child)
                    if child.tail:
                        children.append(TextNode(node, child.tail))
                self.children_map[nid] = children
                for child_node in reversed(children):
                    dfs_stack.append((child_node, node))

    def string_value(self, node) -> str:
        if isinstance(node, RootNode):
            return "".join(node.element.itertext())
        if isinstance(node, ET.Element):
            return "".join(node.itertext())
        if isinstance(node, TextNode):
            return node.text
        if isinstance(node, AttrNode):
            return node.value
        return ""

    def node_qname(self, node) -> str:
        if isinstance(node, ET.Element):
            return self.elem_meta[id(node)][0]
        if isinstance(node, AttrNode):
            return node.qname
        return ""

    def node_local_name(self, node) -> str:
        if isinstance(node, ET.Element):
            return self.elem_meta[id(node)][1]
        if isinstance(node, AttrNode):
            return node.local_name
        return ""

    def node_ns_uri(self, node) -> str:
        if isinstance(node, ET.Element):
            return self.elem_meta[id(node)][2]
        if isinstance(node, AttrNode):
            return node.ns_uri
        return ""

    def sort_dedup(self, nodes) -> NodeSet:
        seen: set[int] = set()
        unique = []
        for node in nodes:
            nid = id(node)
            if nid not in seen:
                seen.add(nid)
                unique.append(node)
        unique.sort(key=lambda n: self.doc_order[id(n)])
        return NodeSet(unique)

    def descendants(self, node) -> list:
        out = []
        stack = list(reversed(self.children_map.get(id(node), ())))
        steps = 0
        while stack:
            steps += 1
            if self.check is not None and steps % 64 == 0:
                self.check()
            cur = stack.pop()
            out.append(cur)
            kids = self.children_map.get(id(cur))
            if kids:
                stack.extend(reversed(kids))
        return out

    def axis_nodes(self, axis: str, node) -> list:
        if self.check is not None:
            self.check()
        if axis == "self":
            return [node]
        if axis == "child":
            return list(self.children_map.get(id(node), ()))
        if axis == "attribute":
            return list(self.attrs_map.get(id(node), ()))
        if axis == "parent":
            p = self.parent_map.get(id(node))
            return [p] if p is not None else []
        if axis == "descendant":
            return self.descendants(node)
        if axis == "descendant-or-self":
            return [node] + self.descendants(node)
        if axis == "ancestor":
            out = []
            cur = self.parent_map.get(id(node))
            while cur is not None:
                out.append(cur)
                cur = self.parent_map.get(id(cur))
            return out
        if axis == "ancestor-or-self":
            out = [node]
            cur = self.parent_map.get(id(node))
            while cur is not None:
                out.append(cur)
                cur = self.parent_map.get(id(cur))
            return out
        if axis == "following-sibling":
            if isinstance(node, (RootNode, AttrNode)):
                return []
            parent = self.parent_map.get(id(node))
            if parent is None:
                return []
            sibs = self.children_map.get(id(parent), ())
            nid = id(node)
            for idx, sib in enumerate(sibs):
                if id(sib) == nid:
                    return list(sibs[idx + 1 :])
            return []
        if axis == "preceding-sibling":
            if isinstance(node, (RootNode, AttrNode)):
                return []
            parent = self.parent_map.get(id(node))
            if parent is None:
                return []
            sibs = self.children_map.get(id(parent), ())
            nid = id(node)
            for idx, sib in enumerate(sibs):
                if id(sib) == nid:
                    return list(reversed(sibs[:idx]))
            return []
        if axis == "following":
            # Anchor at parent element if starting from an attribute node.
            anchor = node.parent if isinstance(node, AttrNode) else node
            desc_ids = {id(d) for d in self.descendants(anchor)}
            desc_ids.add(id(anchor))
            anchor_ord = self.doc_order[id(anchor)]
            out = []
            for idx, cand in enumerate(self.all_nodes):
                if self.check is not None and idx % 64 == 0:
                    self.check()
                cid = id(cand)
                if self.doc_order[cid] > anchor_ord and cid not in desc_ids:
                    out.append(cand)
            return out
        if axis == "preceding":
            anchor = node.parent if isinstance(node, AttrNode) else node
            anc_ids = {id(anchor)}
            cur = self.parent_map.get(id(anchor))
            while cur is not None:
                anc_ids.add(id(cur))
                cur = self.parent_map.get(id(cur))
            anchor_ord = self.doc_order[id(anchor)]
            out = []
            for idx, cand in enumerate(self.all_nodes):
                if self.check is not None and idx % 64 == 0:
                    self.check()
                cid = id(cand)
                if self.doc_order[cid] < anchor_ord and cid not in anc_ids:
                    out.append(cand)
            out.reverse()
            return out
        raise XPathError(f"Unsupported XPath axis: {axis}")


# ---------------------------------------------------------------------------
# XPath 1.0 type conversions
# ---------------------------------------------------------------------------

def xpath_string(value, doc: XPathDocument) -> str:
    if isinstance(value, NodeSet):
        return doc.string_value(value[0]) if value else ""
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) in (int, float):
        fval = float(value)
        if math.isnan(fval):
            return "NaN"
        if fval == 0.0:
            return "0"
        if math.isinf(fval):
            return "Infinity" if fval > 0 else "-Infinity"
        if fval.is_integer() and abs(fval) < 1e20:
            return str(int(fval))
        text = repr(fval)
        if "e" not in text and "E" not in text:
            return text
        return f"{fval:.15f}".rstrip("0").rstrip(".")
    if isinstance(value, str):
        return value
    return ""


def xpath_number(value, doc: XPathDocument) -> float:
    if isinstance(value, NodeSet):
        return xpath_number(xpath_string(value, doc), doc)
    if type(value) is bool:
        return 1.0 if value else 0.0
    if type(value) in (int, float):
        return float(value)
    if isinstance(value, str):
        if _XPATH_NUM_RE.match(value):
            try:
                return float(value.strip())
            except ValueError:
                return float("nan")
        return float("nan")
    return float("nan")


def xpath_boolean(value, doc: XPathDocument) -> bool:
    if isinstance(value, NodeSet):
        return len(value) > 0
    if type(value) is bool:
        return value
    if type(value) in (int, float):
        return value != 0.0 and not math.isnan(value)
    if isinstance(value, str):
        return len(value) > 0
    return False


# ---------------------------------------------------------------------------
# Lexer (XPath 1.0 section 3.7 context-sensitive rules)
# ---------------------------------------------------------------------------

_NAME_START = r"[A-Za-z_]"
_NAME_CHAR = r"[A-Za-z0-9._-]"
_NCNAME_RE = re.compile(rf"{_NAME_START}{_NAME_CHAR}*")
_NUMBER_RE = re.compile(r"\d+(?:\.\d*)?|\.\d+")


def _tokenize(expr: str) -> list[tuple[str, object]]:
    if not isinstance(expr, str) or not expr.strip():
        raise XPathError("XPath expression must be non-empty")
    if len(expr) > MAX_XPATH_CHARS:
        raise XPathError(f"XPath expression exceeds {MAX_XPATH_CHARS} characters")

    tokens: list[tuple[str, object]] = []
    pos = 0
    n = len(expr)

    def in_operator_pos() -> bool:
        if not tokens:
            return False
        prev_kind, prev_val = tokens[-1]
        if prev_kind == "OP":
            return False
        if prev_kind == "PUNCT" and prev_val in _NON_OP_PREV_PUNCT:
            return False
        return True

    while pos < n:
        ch = expr[pos]
        if ch in " \t\r\n":
            pos += 1
            continue

        # String literals
        if ch in ("'", '"'):
            end = expr.find(ch, pos + 1)
            if end == -1:
                raise XPathError("Unterminated XPath string literal")
            tokens.append(("STR", expr[pos + 1 : end]))
            pos = end + 1
            continue

        # Two-character punctuation/operators
        two = expr[pos : pos + 2]
        if two in ("//", "!=", "<=", ">="):
            tokens.append(("OP", two))
            pos += 2
            continue
        if two in ("::", ".."):
            tokens.append(("PUNCT", two))
            pos += 2
            continue

        # Numbers (check '.' followed by digit before single '.')
        if ch.isdigit() or (ch == "." and pos + 1 < n and expr[pos + 1].isdigit()):
            m = _NUMBER_RE.match(expr, pos)
            assert m is not None
            tokens.append(("NUM", float(m.group(0))))
            pos = m.end()
            continue

        # Single-character punctuation/operators
        if ch in "()[],@.":
            tokens.append(("PUNCT", ch))
            pos += 1
            continue
        if ch in "/|+-=<>":
            tokens.append(("OP", ch))
            pos += 1
            continue
        if ch == "*":
            if in_operator_pos():
                tokens.append(("OP", "*"))
            else:
                tokens.append(("NAME", "*"))
            pos += 1
            continue

        # Names, QNames, prefix:*, axes, node types, functions, operator words
        m = _NCNAME_RE.match(expr, pos)
        if m is not None:
            word = m.group(0)
            end = m.end()
            if in_operator_pos() and word in _OPERATOR_WORDS:
                tokens.append(("OP", word))
                pos = end
                continue
            # Check QName prefix:local or prefix:* (but NOT axis::)
            if end < n and expr[end] == ":" and (end + 1 >= n or expr[end + 1] != ":"):
                if end + 1 < n and expr[end + 1] == "*":
                    word = word + ":*"
                    end += 2
                else:
                    m2 = _NCNAME_RE.match(expr, end + 1)
                    if m2 is None:
                        raise XPathError(f"Invalid QName near position {pos}")
                    word = word + ":" + m2.group(0)
                    end = m2.end()
            # Peek past whitespace for '(' to distinguish function / node-type calls
            peek = end
            while peek < n and expr[peek] in " \t\r\n":
                peek += 1
            if peek < n and expr[peek] == "(":
                if word in _NODE_TYPES:
                    tokens.append(("NODETYPE", word))
                else:
                    tokens.append(("FUNC", word))
            else:
                tokens.append(("NAME", word))
            pos = end
            continue

        raise XPathError(f"Unexpected character {ch!r} in XPath at position {pos}")

    return tokens


# ---------------------------------------------------------------------------
# Recursive-descent Parser
# ---------------------------------------------------------------------------

class _XPathParser:
    def __init__(self, tokens: list[tuple[str, object]]):
        self.tokens = tokens
        self.pos = 0
        self.depth = 0

    def peek(self, offset: int = 0) -> tuple[str, object] | None:
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else None

    def consume(self, expected_kind: str | None = None, expected_val=None) -> tuple[str, object]:
        tok = self.peek()
        if tok is None:
            raise XPathError("Unexpected end of XPath expression")
        if expected_kind is not None and tok[0] != expected_kind:
            raise XPathError(f"Expected {expected_kind}, got {tok!r}")
        if expected_val is not None and tok[1] != expected_val:
            raise XPathError(f"Expected {expected_val!r}, got {tok!r}")
        self.pos += 1
        return tok

    def _enter(self):
        self.depth += 1
        if self.depth > MAX_PARSE_DEPTH:
            raise XPathError("XPath expression nesting exceeds limit")

    def _leave(self):
        self.depth -= 1

    def parse(self):
        node = self.parse_expr()
        if self.peek() is not None:
            raise XPathError(f"Unexpected trailing token {self.peek()!r}")
        return node

    def parse_expr(self):
        return self.parse_or()

    def parse_or(self):
        self._enter()
        try:
            left = self.parse_and()
            while self.peek() == ("OP", "or"):
                self.consume()
                left = ("or", left, self.parse_and())
            return left
        finally:
            self._leave()

    def parse_and(self):
        self._enter()
        try:
            left = self.parse_equality()
            while self.peek() == ("OP", "and"):
                self.consume()
                left = ("and", left, self.parse_equality())
            return left
        finally:
            self._leave()

    def parse_equality(self):
        self._enter()
        try:
            left = self.parse_relational()
            while self.peek() in (("OP", "="), ("OP", "!=")):
                op = self.consume()[1]
                left = ("cmp", op, left, self.parse_relational())
            return left
        finally:
            self._leave()

    def parse_relational(self):
        self._enter()
        try:
            left = self.parse_additive()
            while self.peek() in (("OP", "<"), ("OP", "<="), ("OP", ">"), ("OP", ">=")):
                op = self.consume()[1]
                left = ("cmp", op, left, self.parse_additive())
            return left
        finally:
            self._leave()

    def parse_additive(self):
        self._enter()
        try:
            left = self.parse_multiplicative()
            while self.peek() in (("OP", "+"), ("OP", "-")):
                op = self.consume()[1]
                left = ("arith", op, left, self.parse_multiplicative())
            return left
        finally:
            self._leave()

    def parse_multiplicative(self):
        self._enter()
        try:
            left = self.parse_unary()
            while self.peek() in (("OP", "*"), ("OP", "div"), ("OP", "mod")):
                op = self.consume()[1]
                left = ("arith", op, left, self.parse_unary())
            return left
        finally:
            self._leave()

    def parse_unary(self):
        self._enter()
        try:
            if self.peek() == ("OP", "-"):
                self.consume()
                return ("neg", self.parse_unary())
            return self.parse_union()
        finally:
            self._leave()

    def parse_union(self):
        self._enter()
        try:
            parts = [self.parse_path()]
            while self.peek() == ("OP", "|"):
                self.consume()
                parts.append(self.parse_path())
            return parts[0] if len(parts) == 1 else ("union", parts)
        finally:
            self._leave()

    def parse_path(self):
        self._enter()
        try:
            tok = self.peek()
            if tok is None:
                raise XPathError("Expected XPath expression")

            # Absolute location path: '/' or '//'
            if tok == ("OP", "/"):
                self.consume()
                if self._starts_step(self.peek()):
                    steps = self.parse_relative_steps()
                    return ("path", True, steps)
                return ("path", True, [])
            if tok == ("OP", "//"):
                self.consume()
                steps = [("step", "descendant-or-self", ("node",), [])]
                steps.extend(self.parse_relative_steps())
                return ("path", True, steps)

            # Filter expression starting with literal, '(', or function call
            if tok[0] in ("STR", "NUM", "FUNC") or tok == ("PUNCT", "("):
                expr = self.parse_primary()
                preds = self.parse_predicates()
                if preds:
                    expr = ("filter", expr, preds)
                nxt = self.peek()
                if nxt in (("OP", "/"), ("OP", "//")):
                    op = self.consume()[1]
                    steps = []
                    if op == "//":
                        steps.append(("step", "descendant-or-self", ("node",), []))
                    steps.extend(self.parse_relative_steps())
                    return ("filter_path", expr, steps)
                return expr

            # Relative location path
            steps = self.parse_relative_steps()
            return ("path", False, steps)
        finally:
            self._leave()

    def _starts_step(self, tok) -> bool:
        if tok is None:
            return False
        kind, val = tok
        return (
            kind in ("NAME", "NODETYPE")
            or (kind == "PUNCT" and val in (".", "..", "@"))
        )

    def parse_relative_steps(self) -> list:
        steps = [self.parse_step()]
        while self.peek() in (("OP", "/"), ("OP", "//")):
            op = self.consume()[1]
            if op == "//":
                steps.append(("step", "descendant-or-self", ("node",), []))
            steps.append(self.parse_step())
        return steps

    def parse_step(self):
        tok = self.peek()
        if tok is None:
            raise XPathError("Expected location step")
        if tok == ("PUNCT", "."):
            self.consume()
            return ("step", "self", ("node",), self.parse_predicates())
        if tok == ("PUNCT", ".."):
            self.consume()
            return ("step", "parent", ("node",), self.parse_predicates())
        if tok == ("PUNCT", "@"):
            self.consume()
            test = self.parse_node_test()
            return ("step", "attribute", test, self.parse_predicates())
        if tok[0] == "NAME" and self.peek(1) == ("PUNCT", "::"):
            axis = self.consume()[1]
            self.consume("PUNCT", "::")
            if axis not in _VALID_AXES:
                raise XPathError(f"Unsupported XPath axis: {axis}")
            test = self.parse_node_test()
            return ("step", axis, test, self.parse_predicates())
        test = self.parse_node_test()
        return ("step", "child", test, self.parse_predicates())

    def parse_node_test(self):
        tok = self.peek()
        if tok is None:
            raise XPathError("Expected node test")
        if tok[0] == "NODETYPE":
            ntype = self.consume()[1]
            self.consume("PUNCT", "(")
            arg = None
            if ntype == "processing-instruction" and self.peek() is not None and self.peek()[0] == "STR":
                arg = self.consume()[1]
            self.consume("PUNCT", ")")
            return (ntype, arg) if ntype == "processing-instruction" else (ntype,)
        if tok[0] == "NAME":
            name = self.consume()[1]
            return ("name", name)
        raise XPathError(f"Invalid node test: {tok!r}")

    def parse_predicates(self) -> list:
        preds = []
        while self.peek() == ("PUNCT", "["):
            self.consume("PUNCT", "[")
            preds.append(self.parse_expr())
            self.consume("PUNCT", "]")
        return preds

    def parse_primary(self):
        tok = self.peek()
        if tok is None:
            raise XPathError("Expected primary expression")
        if tok[0] == "STR":
            return ("str", self.consume()[1])
        if tok[0] == "NUM":
            return ("num", self.consume()[1])
        if tok == ("PUNCT", "("):
            self.consume("PUNCT", "(")
            inner = self.parse_expr()
            self.consume("PUNCT", ")")
            return inner
        if tok[0] == "FUNC":
            fname = self.consume()[1]
            self.consume("PUNCT", "(")
            args = []
            if self.peek() != ("PUNCT", ")"):
                args.append(self.parse_expr())
                while self.peek() == ("PUNCT", ","):
                    self.consume("PUNCT", ",")
                    args.append(self.parse_expr())
            self.consume("PUNCT", ")")
            return ("call", fname, args)
        raise XPathError(f"Unexpected token {tok!r}")


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------

def _matches_node_test(node, axis: str, test, doc: XPathDocument) -> bool:
    tkind = test[0]
    if tkind == "node":
        return True
    if tkind == "text":
        return isinstance(node, TextNode)
    if tkind in ("comment", "processing-instruction"):
        return False
    if tkind == "name":
        target = test[1]
        if axis == "attribute":
            if not isinstance(node, AttrNode):
                return False
            if target == "*":
                return True
            if target.endswith(":*"):
                prefix = target[:-2]
                return node.qname.startswith(prefix + ":")
            return node.qname == target
        if not isinstance(node, ET.Element):
            return False
        if target == "*":
            return True
        qname = doc.node_qname(node)
        if target.endswith(":*"):
            prefix = target[:-2]
            return qname.startswith(prefix + ":")
        return qname == target
    return False


def _compare_scalars(op: str, left, right) -> bool:
    if op == "=":
        return left == right
    if op == "!=":
        return left != right
    if op == "<":
        return left < right
    if op == "<=":
        return left <= right
    if op == ">":
        return left > right
    if op == ">=":
        return left >= right
    raise XPathError(f"Unknown comparison operator: {op}")


def _eval_comparison(op: str, left, right, doc: XPathDocument) -> bool:
    l_ns = isinstance(left, NodeSet)
    r_ns = isinstance(right, NodeSet)
    ordered = op in ("<", "<=", ">", ">=")

    if l_ns and r_ns:
        l_vals = [xpath_number(doc.string_value(n), doc) if ordered else doc.string_value(n) for n in left]
        r_vals = [xpath_number(doc.string_value(n), doc) if ordered else doc.string_value(n) for n in right]
        steps = 0
        for lv in l_vals:
            for rv in r_vals:
                steps += 1
                if doc.check is not None and steps % 64 == 0:
                    doc.check()
                if _compare_scalars(op, lv, rv):
                    return True
        return False

    if l_ns or r_ns:
        ns, other = (left, right) if l_ns else (right, left)
        swapped = r_ns
        eff_op = op
        if swapped and ordered:
            eff_op = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}[op]
        if type(other) is bool:
            return _compare_scalars(eff_op, xpath_boolean(ns, doc), other)
        if type(other) in (int, float) or ordered:
            target = xpath_number(other, doc)
            for idx, node in enumerate(ns):
                if doc.check is not None and idx % 64 == 0:
                    doc.check()
                if _compare_scalars(eff_op, xpath_number(doc.string_value(node), doc), target):
                    return True
            return False
        target_s = xpath_string(other, doc)
        for idx, node in enumerate(ns):
            if doc.check is not None and idx % 64 == 0:
                doc.check()
            if _compare_scalars(eff_op, doc.string_value(node), target_s):
                return True
        return False

    # Neither operand is a NodeSet
    if ordered:
        return _compare_scalars(op, xpath_number(left, doc), xpath_number(right, doc))
    if type(left) is bool or type(right) is bool:
        return _compare_scalars(op, xpath_boolean(left, doc), xpath_boolean(right, doc))
    if type(left) in (int, float) or type(right) in (int, float):
        return _compare_scalars(op, xpath_number(left, doc), xpath_number(right, doc))
    return _compare_scalars(op, xpath_string(left, doc), xpath_string(right, doc))


def _xpath_round(val: float) -> float:
    """XPath 1.0 round(): rounds toward +infinity on exact halves."""
    if math.isnan(val) or math.isinf(val) or val == 0.0:
        return val
    if -0.5 <= val < 0.0:
        return -0.0
    return math.floor(val + 0.5)


class _XPathEvaluator:
    def __init__(self, doc: XPathDocument):
        self.doc = doc

    def eval(self, ast, ctx_node, ctx_pos: int, ctx_size: int):
        if self.doc.check is not None:
            self.doc.check()
        kind = ast[0]

        if kind == "str":
            return ast[1]
        if kind == "num":
            return ast[1]
        if kind == "neg":
            return -xpath_number(self.eval(ast[1], ctx_node, ctx_pos, ctx_size), self.doc)
        if kind == "or":
            if xpath_boolean(self.eval(ast[1], ctx_node, ctx_pos, ctx_size), self.doc):
                return True
            return xpath_boolean(self.eval(ast[2], ctx_node, ctx_pos, ctx_size), self.doc)
        if kind == "and":
            if not xpath_boolean(self.eval(ast[1], ctx_node, ctx_pos, ctx_size), self.doc):
                return False
            return xpath_boolean(self.eval(ast[2], ctx_node, ctx_pos, ctx_size), self.doc)
        if kind == "cmp":
            left = self.eval(ast[2], ctx_node, ctx_pos, ctx_size)
            right = self.eval(ast[3], ctx_node, ctx_pos, ctx_size)
            return _eval_comparison(ast[1], left, right, self.doc)
        if kind == "arith":
            op = ast[1]
            a = xpath_number(self.eval(ast[2], ctx_node, ctx_pos, ctx_size), self.doc)
            b = xpath_number(self.eval(ast[3], ctx_node, ctx_pos, ctx_size), self.doc)
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if op == "div":
                if math.isnan(a) or math.isnan(b):
                    return float("nan")
                if b == 0.0:
                    if a == 0.0:
                        return float("nan")
                    sign = -1 if math.copysign(1.0, a) * math.copysign(1.0, b) < 0 else 1
                    return float("-inf") if sign < 0 else float("inf")
                return a / b
            if op == "mod":
                if math.isnan(a) or math.isnan(b) or math.isinf(a) or b == 0.0:
                    return float("nan")
                if math.isinf(b):
                    return a
                return math.fmod(a, b)
            raise XPathError(f"Unknown arithmetic operator: {op}")
        if kind == "union":
            combined = []
            for part in ast[1]:
                val = self.eval(part, ctx_node, ctx_pos, ctx_size)
                if not isinstance(val, NodeSet):
                    raise XPathError("Union operator '|' requires node-sets")
                combined.extend(val)
            return self.doc.sort_dedup(combined)
        if kind == "path":
            is_abs, steps = ast[1], ast[2]
            current = NodeSet([self.doc.root if is_abs else ctx_node])
            return self._apply_steps(current, steps)
        if kind == "filter":
            base = self.eval(ast[1], ctx_node, ctx_pos, ctx_size)
            if not isinstance(base, NodeSet):
                raise XPathError("Predicate filter requires a node-set")
            return self._apply_predicates(base, ast[2])
        if kind == "filter_path":
            base = self.eval(ast[1], ctx_node, ctx_pos, ctx_size)
            if not isinstance(base, NodeSet):
                raise XPathError("Path step base must be a node-set")
            return self._apply_steps(base, ast[2])
        if kind == "call":
            return self._eval_function(ast[1], ast[2], ctx_node, ctx_pos, ctx_size)

        raise XPathError(f"Unknown XPath AST node: {kind}")

    def _apply_steps(self, nodes: NodeSet, steps: list) -> NodeSet:
        current = nodes
        for step in steps:
            _, axis, test, preds = step
            next_nodes = []
            for node in current:
                if self.doc.check is not None:
                    self.doc.check()
                candidates = [
                    cand
                    for cand in self.doc.axis_nodes(axis, node)
                    if _matches_node_test(cand, axis, test, self.doc)
                ]
                if preds:
                    # For reverse axes, proximity position is in reverse document order
                    # (already produced in reverse order by axis_nodes).
                    candidates = self._apply_predicates(candidates, preds)
                next_nodes.extend(candidates)
            current = self.doc.sort_dedup(next_nodes)
            if not current:
                break
        return current

    def _apply_predicates(self, nodes: list, preds: list) -> list:
        current = list(nodes)
        for pred in preds:
            size = len(current)
            filtered = []
            for idx, item in enumerate(current, 1):
                if self.doc.check is not None and idx % 32 == 0:
                    self.doc.check()
                val = self.eval(pred, item, idx, size)
                if type(val) in (int, float):
                    matched = val == idx
                else:
                    matched = xpath_boolean(val, self.doc)
                if matched:
                    filtered.append(item)
            current = filtered
            if not current:
                break
        return current

    def _eval_function(self, name: str, arg_asts: list, ctx_node, ctx_pos: int, ctx_size: int):
        argc = len(arg_asts)

        def ev(i):
            return self.eval(arg_asts[i], ctx_node, ctx_pos, ctx_size)

        # Node-set functions
        if name == "last":
            if argc != 0:
                raise XPathError("last() takes 0 arguments")
            return float(ctx_size)
        if name == "position":
            if argc != 0:
                raise XPathError("position() takes 0 arguments")
            return float(ctx_pos)
        if name == "count":
            if argc != 1:
                raise XPathError("count() takes 1 argument")
            val = ev(0)
            if not isinstance(val, NodeSet):
                raise XPathError("count() requires a node-set")
            return float(len(val))
        if name == "local-name":
            if argc > 1:
                raise XPathError("local-name() takes 0 or 1 arguments")
            if argc == 0:
                return self.doc.node_local_name(ctx_node)
            val = ev(0)
            if not isinstance(val, NodeSet):
                raise XPathError("local-name() requires a node-set")
            return self.doc.node_local_name(val[0]) if val else ""
        if name == "name":
            if argc > 1:
                raise XPathError("name() takes 0 or 1 arguments")
            if argc == 0:
                return self.doc.node_qname(ctx_node)
            val = ev(0)
            if not isinstance(val, NodeSet):
                raise XPathError("name() requires a node-set")
            return self.doc.node_qname(val[0]) if val else ""
        if name == "namespace-uri":
            if argc > 1:
                raise XPathError("namespace-uri() takes 0 or 1 arguments")
            if argc == 0:
                return self.doc.node_ns_uri(ctx_node)
            val = ev(0)
            if not isinstance(val, NodeSet):
                raise XPathError("namespace-uri() requires a node-set")
            return self.doc.node_ns_uri(val[0]) if val else ""

        # String functions
        if name == "string":
            if argc > 1:
                raise XPathError("string() takes 0 or 1 arguments")
            return self.doc.string_value(ctx_node) if argc == 0 else xpath_string(ev(0), self.doc)
        if name == "concat":
            if argc < 2:
                raise XPathError("concat() requires at least 2 arguments")
            return "".join(xpath_string(ev(i), self.doc) for i in range(argc))
        if name == "starts-with":
            if argc != 2:
                raise XPathError("starts-with() takes 2 arguments")
            return xpath_string(ev(0), self.doc).startswith(xpath_string(ev(1), self.doc))
        if name == "contains":
            if argc != 2:
                raise XPathError("contains() takes 2 arguments")
            return xpath_string(ev(1), self.doc) in xpath_string(ev(0), self.doc)
        if name == "substring-before":
            if argc != 2:
                raise XPathError("substring-before() takes 2 arguments")
            s = xpath_string(ev(0), self.doc)
            sub = xpath_string(ev(1), self.doc)
            idx = s.find(sub)
            return "" if idx < 0 else s[:idx]
        if name == "substring-after":
            if argc != 2:
                raise XPathError("substring-after() takes 2 arguments")
            s = xpath_string(ev(0), self.doc)
            sub = xpath_string(ev(1), self.doc)
            idx = s.find(sub)
            return "" if idx < 0 else s[idx + len(sub) :]
        if name == "substring":
            if argc not in (2, 3):
                raise XPathError("substring() takes 2 or 3 arguments")
            s = xpath_string(ev(0), self.doc)
            start = _xpath_round(xpath_number(ev(1), self.doc))
            if math.isnan(start):
                return ""
            if argc == 2:
                if start == float("inf"):
                    return ""
                if start == float("-inf"):
                    return s
                lo = max(1, int(start))
                return s[lo - 1 :]
            length = _xpath_round(xpath_number(ev(2), self.doc))
            if math.isnan(length) or length <= 0.0:
                return ""
            end = start + length
            if math.isnan(end):
                return ""
            lo = 1 if start == float("-inf") else (len(s) + 1 if start == float("inf") else max(1, int(start)))
            hi = len(s) + 1 if end == float("inf") else (1 if end == float("-inf") else min(len(s) + 1, int(end)))
            if hi <= lo:
                return ""
            return s[lo - 1 : hi - 1]
        if name == "string-length":
            if argc > 1:
                raise XPathError("string-length() takes 0 or 1 arguments")
            s = self.doc.string_value(ctx_node) if argc == 0 else xpath_string(ev(0), self.doc)
            return float(len(s))
        if name == "normalize-space":
            if argc > 1:
                raise XPathError("normalize-space() takes 0 or 1 arguments")
            s = self.doc.string_value(ctx_node) if argc == 0 else xpath_string(ev(0), self.doc)
            return _ASCII_WS_RE.sub(" ", s.strip(" \t\r\n"))
        if name == "translate":
            if argc != 3:
                raise XPathError("translate() takes 3 arguments")
            s = xpath_string(ev(0), self.doc)
            src = xpath_string(ev(1), self.doc)
            dst = xpath_string(ev(2), self.doc)
            mapping: dict[int, str | None] = {}
            for i, ch in enumerate(src):
                code = ord(ch)
                if code not in mapping:
                    mapping[code] = dst[i] if i < len(dst) else None
            return s.translate(mapping)

        # Boolean functions
        if name == "boolean":
            if argc != 1:
                raise XPathError("boolean() takes 1 argument")
            return xpath_boolean(ev(0), self.doc)
        if name == "not":
            if argc != 1:
                raise XPathError("not() takes 1 argument")
            return not xpath_boolean(ev(0), self.doc)
        if name == "true":
            if argc != 0:
                raise XPathError("true() takes 0 arguments")
            return True
        if name == "false":
            if argc != 0:
                raise XPathError("false() takes 0 arguments")
            return False

        # Number functions
        if name == "number":
            if argc > 1:
                raise XPathError("number() takes 0 or 1 arguments")
            return xpath_number(self.doc.string_value(ctx_node), self.doc) if argc == 0 else xpath_number(ev(0), self.doc)
        if name == "sum":
            if argc != 1:
                raise XPathError("sum() takes 1 argument")
            val = ev(0)
            if not isinstance(val, NodeSet):
                raise XPathError("sum() requires a node-set")
            total = 0.0
            for idx, node in enumerate(val):
                if self.doc.check is not None and idx % 64 == 0:
                    self.doc.check()
                total += xpath_number(self.doc.string_value(node), self.doc)
            return total
        if name == "floor":
            if argc != 1:
                raise XPathError("floor() takes 1 argument")
            v = xpath_number(ev(0), self.doc)
            return v if math.isnan(v) or math.isinf(v) else float(math.floor(v))
        if name == "ceiling":
            if argc != 1:
                raise XPathError("ceiling() takes 1 argument")
            v = xpath_number(ev(0), self.doc)
            return v if math.isnan(v) or math.isinf(v) else float(math.ceil(v))
        if name == "round":
            if argc != 1:
                raise XPathError("round() takes 1 argument")
            return _xpath_round(xpath_number(ev(0), self.doc))

        raise XPathError(f"Unsupported XPath function: {name}()")


def evaluate_xpath(
    xml_text: str,
    xpath_expr: str,
    *,
    check=None,
    max_xml_bytes: int = MAX_XML_BYTES,
):
    """Evaluate an XPath 1.0 expression against XML text.

    Returns ``list[str]`` (node string-values in document order) when the XPath
    evaluates to a node-set, or a scalar ``str`` / ``float`` / ``bool``.
    Raises ``XPathError`` on malformed XML, disallowed DTD/ENTITY declarations,
    oversized input, or invalid XPath syntax/semantics.
    """
    doc = XPathDocument(xml_text, check=check, max_xml_bytes=max_xml_bytes)
    tokens = _tokenize(xpath_expr)
    ast = _XPathParser(tokens).parse()
    evaluator = _XPathEvaluator(doc)
    result = evaluator.eval(ast, doc.root, 1, 1)
    if isinstance(result, NodeSet):
        return [doc.string_value(node) for node in result]
    return result
