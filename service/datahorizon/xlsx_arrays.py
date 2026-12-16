# SPDX-License-Identifier: GPL-3.0-only
"""XLSX dynamic metadata, fixed rectangles and bounded ownership of cached results."""
import re
import xml.etree.ElementTree as ET

from .engine import EngineError, require
from .formulas.arrays import MAX_SPILL_CELLS
from .formulas.errors import FormulaError
from .formula_admission import array_expression
from .fixed_arrays import export_ranges
from .formulas.refs import address, coordinates
from .formulas.registry import REGISTRY

DYNAMIC_NS = "http://schemas.microsoft.com/office/spreadsheetml/2017/dynamicarray"
EXTENSION = "{bdbb8cdc-fa1e-496e-a857-3c3f30c029c3}"
CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheetMetadata+xml"
# Admit explicit array producers. The engine's broader candidate scan also
# catches scalar consumers, volatile functions and legacy range expressions.
_PRODUCERS = frozenset("""
    SEQUENCE FILTER SORT SORTBY UNIQUE RANDARRAY HSTACK VSTACK TAKE DROP EXPAND
    TOCOL TOROW WRAPCOLS WRAPROWS CHOOSECOLS CHOOSEROWS TEXTSPLIT TRIMRANGE
    MUNIT MMULT MINVERSE TRANSPOSE FREQUENCY MODE.MULT LINEST LOGEST TREND GROWTH
    MAP SCAN BYROW BYCOL MAKEARRAY GROUPBY PIVOTBY
""".split())
# XlsxWriter also tags these calls when their result is scalar. Only
# accept that extra evidence for a reference confined to the anchor.
_SINGLE_CELL = _PRODUCERS | {"LAMBDA", "REDUCE", "SWITCH", "XLOOKUP"}
_POSSIBLE = re.compile(r"[{#@]|\b(?:" + "|".join(map(re.escape, sorted(_SINGLE_CELL))) + r")\s*\(", re.I)


def dynamic_formula(source, *, single=False):
    """Recognize array producers and single-cell consumers with dynamic syntax."""
    if not _POSSIBLE.search(source):
        return False
    parsed = array_expression(source)
    if parsed is None:
        return False
    parser, tree, local_calls = parsed
    pending = [(tree, {})]
    # XlsxWriter also marks scalar consumers such as SUM(B1#) and @B1:B3.
    # Never use that alone as authority to drop *other* cells' caches.
    if single and (parser.operator_tokens or any(
            node[1] in _SINGLE_CELL and id(node) not in local_calls for node, _, _ in parser.call_tokens)):
        return True
    # Follow only bindings that reach the result. Each initializer sees
    # earlier bindings, while arguments to a lambda see the caller's scope.
    visited = set()
    while pending:
        node, scope = pending.pop()
        if id(node) in visited or id(node) in local_calls:
            continue
        visited.add(id(node))
        kind = node[0]
        if kind == "array" or (kind == "call" and node[1] in _PRODUCERS):
            return True
        if kind == "name":
            binding = scope.get(node[1].upper())
            if binding:
                pending.append(binding)
        elif kind == "unary":
            if node[1] == "#":
                return True
            if node[1] != "@":
                pending.append((node[2], scope))
        elif kind == "binary":
            pending.extend((arg, scope) for arg in node[2:])
        elif kind == "call_expr":
            callee, args = node[1:]
            if callee[:2] != ("call", "LAMBDA") or id(callee) in local_calls:
                continue
            params = callee[2]
            if len(params) != len(args) + 1 or any(p[0] != "name" for p in params[:-1]):
                continue
            local = {p[1].upper(): (arg, scope) for p, arg in zip(params, args)}
            pending.append((params[-1], scope | local))
        elif kind == "call":
            name, args = node[1:]
            spec = REGISTRY.get(name)
            if name == "LET" and len(args) % 2:
                for param, value in zip(args[:-1:2], args[1::2]):
                    if param[0] != "name":
                        return False
                    scope = scope | {param[1].upper(): (value, scope)}
                pending.append((args[-1], scope))
            elif name == "XLOOKUP":
                # Lookup and return ranges alone are normal scalar usage.
                key = args[0]
                if key[0] == "range" and key[2] != key[3]:
                    return True
                pending.append((key, scope))
            elif name in ("IF", "IFERROR", "IFNA", "IFS", "SWITCH", "CHOOSE") or (
                    spec and spec.array_lifting and not spec.takes_refs):
                pending.extend((arg, scope) for arg in args)
    return False


def dynamic_indexes(root, ns):
    """Resolve cm -> cellMetadata bk -> rc type and futureMetadata block."""
    main = "{" + ns.main + "}"
    if root.tag != main + "metadata":
        return frozenset()
    types = root.findall(main + "metadataTypes/" + main + "metadataType")
    type_ids = {str(i) for i, item in enumerate(types, 1) if item.get("name") == "XLDAPR"}
    future = root.findall(main + "futureMetadata[@name='XLDAPR']")
    if not type_ids or len(future) != 1:
        return frozenset()
    dynamic = set()
    for i, block in enumerate(future[0].findall(main + "bk")):
        for ext in block.findall(main + "extLst/" + main + "ext"):
            props = ext.find(f"{{{DYNAMIC_NS}}}dynamicArrayProperties")
            if (ext.get("uri", "").lower() == EXTENSION and props is not None
                    and props.get("fDynamic") in ("1", "true")):
                dynamic.add(str(i))
    indexes = set()
    for i, block in enumerate(root.findall(main + "cellMetadata/" + main + "bk"), 1):
        if any(rc.get("t") in type_ids and rc.get("v") in dynamic for rc in block.findall(main + "rc")):
            indexes.add(str(i))
    return frozenset(indexes)


class SpillCaches:
    """One end row per column, independent of the size of the spilled rectangles.

    Excel writes cells in row-major order. Refuse ambiguous ordering once a
    multi-cell extent needs tracking, including a cache preceding its anchor.
    """
    def __init__(self, indexes, fixed_budget=None):
        self.indexes = indexes or ()
        self.fixed_budget = fixed_budget
        self.fixed = []
        self.high = (0, 0)
        self.ends = {}
        self.columns = 0

    def observe(self, row, col, formula):
        if self.ends:
            require((row, col) > self.high, "INVALID_SPREADSHEET",
                    "Array caches require cells in row and column order")
        self.high = max(self.high, (row, col))
        covered = self.ends.get(col, 0) >= row
        require(not covered or formula is None, "INVALID_SPREADSHEET",
                "A formula overlaps an array cache")
        return covered

    def reserve(self, ref, row, col, *, fixed=False):
        ends = ref.split(":")
        try:
            first = coordinates(ends[0])
            bottom, right = coordinates(ends[-1])
        except FormulaError as exc:
            raise EngineError("INVALID_SPREADSHEET", "Invalid array address") from exc
        require(len(ends) <= 2 and first == (row, col) and bottom >= row and right >= col,
                "INVALID_SPREADSHEET", "Array must start at its anchor")
        if fixed:
            self.fixed_budget.reserve_fixed((bottom - row + 1) * (right - col + 1))
            self.fixed.append([row, col, bottom, right])
        if (row, col) == (bottom, right):
            return
        require(self.high == (row, col), "INVALID_SPREADSHEET", "Array follows its cache")
        self.columns += right - col + 1
        require(self.columns <= 1_000_000 and (bottom - row + 1) * (right - col + 1) <= MAX_SPILL_CELLS,
                "LIMIT", "Array cache exceeds worksheet or array bounds")
        for c in range(col, right + 1):
            require(self.ends.get(c, 0) < row, "INVALID_SPREADSHEET", "Overlapping arrays")
            self.ends[c] = bottom

    def finish(self, geometry):
        if self.fixed:
            from .fixed_arrays import import_bounds
            geometry["fixed_arrays"] = import_bounds(sorted(self.fixed), geometry.get("merges", []))


class ArrayWriter:
    """Emit fixed extents per sheet and share one XLDAPR descriptor for dynamic anchors."""
    def __init__(self):
        self.used = False
        self.fixed = {}

    def begin_sheet(self, ranges, bounds=None):
        for r, c, bottom, right in export_ranges(ranges, bounds):
            anchor = address(r, c)
            self.fixed[anchor] = anchor if (r, c) == (bottom, right) else anchor + ":" + address(bottom, right)

    def finish_sheet(self):
        require(not self.fixed, "FIXED_ARRAY_EXPORT", "Fixed array anchor missing from export", 409)

    def mark(self, cell, formula, source):
        ref = self.fixed.pop(cell.get("r"), None)
        if ref is not None:
            formula.set("t", "array")
            formula.set("ref", ref)
        elif dynamic_formula(source, single=True):
            self.used = True
            cell.set("cm", "1")
            formula.set("t", "array")
            formula.set("ref", cell.get("r"))

    def append_parts(self, parts, overrides, relationships, main, rel):
        if not self.used:
            return
        root = ET.Element("metadata", xmlns=main, **{"xmlns:xda": DYNAMIC_NS})
        types = ET.SubElement(root, "metadataTypes", count="1")
        flags = "cellMeta copy pasteAll pasteValues merge splitFirst rowColShift clearFormats clearComments assign coerce"
        ET.SubElement(types, "metadataType", name="XLDAPR", minSupportedVersion="120000",
                      **dict.fromkeys(flags.split(), "1"))
        future = ET.SubElement(root, "futureMetadata", name="XLDAPR", count="1")
        extensions = ET.SubElement(ET.SubElement(future, "bk"), "extLst")
        extension = ET.SubElement(extensions, "ext", uri=EXTENSION)
        ET.SubElement(extension, "xda:dynamicArrayProperties", fDynamic="1", fCollapsed="0")
        blocks = ET.SubElement(root, "cellMetadata", count="1")
        ET.SubElement(ET.SubElement(blocks, "bk"), "rc", t="1", v="0")
        parts.append(("xl/metadata.xml", root))
        overrides.append(("xl/metadata.xml", CONTENT_TYPE))
        relationships.append(("metadata", rel + "/sheetMetadata", "metadata.xml"))
