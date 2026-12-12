# SPDX-License-Identifier: GPL-3.0-only
"""ODF content validations, including sparse repeated row and column spans."""
import heapq
import math
import re
from bisect import bisect_right
from datetime import date, timedelta
from xml.etree import ElementTree as ET

from . import validations as v
from .engine import EngineError, MAX_ROWS, MAX_COLS
from .formula import address, coordinates, FormulaError
from .ods import q, T, X, ods_to_native, native_to_ods
from .ods_tables import _quote_ods_sheet
from .temporal import from_serial
from .validation_interchange import CATEGORY, Collector
from .xlsx_features import DistinctCount

DEFINITION = q(T, "content-validation")
REF = q(T, "content-validation-name")
ROW = q(T, "table-row")
CELL = q(T, "table-cell")
TYPES = {"whole":"whole-number", "decimal":"decimal-number", "date":"date", "time":"time"}
OPS = {"=":"equal","!=":"not_equal","<":"less_than",">":"greater_than",
       "<=":"less_than_or_equal",">=":"greater_than_or_equal"}
EPOCH = date(1899, 12, 30)


def arguments(source):
    depth = 0
    quote = None
    start = 0
    for i, char in enumerate(source):
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ";" and depth == 0:
            yield source[start:i].strip()
            start = i + 1
    if quote or depth:
        raise ValueError()
    yield source[start:].strip()


def parse_condition(source, epoch):
    if not source:
        return {"type":"any"}
    expr = re.sub(r"^(of|oooc):=?", "", source.strip())
    def native(s):
        return ods_to_native("of:=" + s, strict=False)
    if expr.startswith("is-true-formula(") and expr.endswith(")"):
        return dict(type="custom", formula1=native(expr[16:-1]))
    if expr.startswith("cell-content-is-in-list(") and expr.endswith(")"):
        args = list(arguments(expr[24:-1]))
        if all(re.fullmatch(r'"(?:[^"]|"")*"', a) for a in args):
            values = [a[1:-1].replace('""','"') for a in args]
            if any(any(c in val for c in ',"\n') for val in values):
                formula = "={" + ",".join(args) + "}"
            else:
                formula = '"' + ",".join(values) + '"'
        elif len(args) == 1:
            formula = native(args[0])
        else:
            raise ValueError()
        return dict(type="list", formula1=formula)
    kind = "decimal"
    prefix = re.match(r"cell-content-is-(whole-number|decimal-number|date|time)\(\)\s+and\s+", expr)
    if prefix:
        kind = next(k for k, token in TYPES.items() if token == prefix[1])
        expr = expr[prefix.end():]
    if expr.startswith("cell-content-text-length"):
        kind = "text_length"
    stem = "cell-content-text-length" if kind == "text_length" else "cell-content"
    binary = re.fullmatch(stem + r"-is-(not-)?between\((.*)\)", expr, re.S)
    if binary:
        op = "not_between" if binary[1] else "between"
        a,b = arguments(binary[2])
        values = (a,b)
    else:
        match = re.fullmatch(stem + r"\(\)\s*(<=|>=|!=|<>|=|<|>)\s*(.+)", expr, re.S)
        if not match:
            raise ValueError()
        op = OPS[match[1].replace("<>", "!=")]
        values = (match[2],)
    rule = dict(type=kind, operator=op)
    for i, value in enumerate(values, 1):
        num = v._parse_numeric_literal(value)
        if num is None:
            value = native(value)
        elif kind == "date":
            if epoch is None:
                raise ValueError()
            value = (epoch + timedelta(days=math.floor(num))).isoformat()
        rule["formula"+str(i)] = value
    return rule


class Definitions:
    def __init__(self):
        self.items = {}
        self.size = 0
        self.epoch = EPOCH

    def add(self, el):
        if el.tag == q(T,"null-date"):
            try:
                self.epoch = date.fromisoformat(el.get(q(T,"date-value"), ""))
            except ValueError:
                self.epoch = None
        elif el.tag == DEFINITION:
            name = el.get(q(T,"name"))
            if not name or len(name) > 1024 or len(self.items) >= v.MAX_RULES_PER_WORKBOOK:
                return
            if name in self.items:
                # A reference to duplicate definitions is ambiguous.
                self.items[name] = None
                return
            self.size += len(ET.tostring(el))
            if self.size <= 32 * 1024 * 1024:
                self.items[name] = el

    def parse(self, key, ranges, note):
        el = self.items[key]
        if el is None:
            raise ValueError("Duplicate validation definition")
        def attr(field, default=None):
            return el.get(q(T,field), default)
        def boolean(text):
            if text not in ("true", "false", "1", "0"):
                raise ValueError("Invalid ODS boolean")
            return text in ("true", "1")
        rule = parse_condition(attr("condition"), self.epoch)
        rule["ranges"] = v.coalesce_rects(ranges)
        base = attr("base-cell-address")
        if base:
            rule["anchor"] = list(coordinates(base.rsplit(".",1)[-1]))
        rule["allow_blank"] = boolean(attr("allow-empty-cell","true"))
        display = attr("display-list","unsorted")
        if display not in ("no", "unsorted", "sort-ascending"):
            raise ValueError("Invalid ODS list display")
        rule["show_dropdown"] = display != "no"
        if display == "sort-ascending":
            note("List sorting is not preserved", "approximated")
        for tag, title, flag in (("help-message","prompt","show_input_message"),
                                 ("error-message","error","show_error_message")):
            message = el.find(q(T,tag))
            rule[flag] = message is not None and boolean(message.get(q(T,"display"),"true"))
            if message is not None:
                rule[title+"_title"] = message.get(q(T,"title"))
                rule[title] = "\n".join("".join(p.itertext()) for p in message.findall(q(X,"p"))) or None
                if title == "error":
                    rule["error_style"] = message.get(q(T,"message-type"),"stop")
        if el.find(q(T,"error-macro")) is not None or rule.get("error_style") == "macro":
            rule["error_style"] = "stop"
            note("Macro error action replaced by stop", "approximated")
        return rule


class OdsRules(Collector):
    def __init__(self, definitions, *args):
        super().__init__(*args)
        self.definitions = definitions
        self.boxes = {}
        self.missing = DistinctCount()

    def span(self, cell, row, col, rows, cols):
        key = cell.get(REF)
        if key is None:
            return
        if key not in self.definitions.items:
            self.missing.add(key)
            return
        r2, c2 = min(MAX_ROWS, row+rows-1), min(MAX_COLS, col+cols-1)
        if r2 < row or c2 < col:
            self.note("Validation outside grid")
            return
        if r2 < row+rows-1 or c2 < col+cols-1:
            self.note("Validation clipped to grid", "approximated")
        if key not in self.boxes and len(self.boxes) >= v.MAX_RULES_PER_SHEET:
            self.note("Too many ODS validations")
            return
        boxes = self.boxes.setdefault(key, [])
        if boxes is None:
            return
        if boxes and boxes[-1][0] == row and boxes[-1][2] == r2 and boxes[-1][3]+1 == col:
            boxes[-1][3] = c2
        elif boxes and boxes[-1][1] == col and boxes[-1][3] == c2 and boxes[-1][2]+1 == row:
            boxes[-1][2] = r2
        else:
            boxes.append([row,col,r2,c2])
            if len(boxes) > v.MAX_RANGES_PER_RULE * 2:
                boxes = self.boxes[key] = v.coalesce_rects(boxes)
                if len(boxes) > v.MAX_RANGES_PER_RULE:
                    self.note("Too many ODS validation ranges")
                    self.boxes[key] = None

    def finish(self, geom):
        if len(self.missing):
            self.report.add("sheet.feature", "omitted", "data_validation", sheet=self.sheet,
                            count=len(self.missing), at_least=self.missing.saturated)
        for key, boxes in self.boxes.items():
            if boxes:
                self.accept(lambda: self.definitions.parse(key, boxes, self.note))
        super().finish(geom)


def condition(rule, convert):
    kind = rule["type"]
    def value(key):
        val = rule[key]
        if val.startswith("="):
            return convert(val)[4:]
        if kind == "date":
            dt = from_serial(v._parse_date_literal(val), "date").parsed()
            return str((dt - EPOCH).days)
        if kind == "time":
            return str(v._parse_time_literal(val))
        return val
    if kind == "custom":
        return "of:is-true-formula(" + value("formula1") + ")"
    if kind == "list":
        source = rule["formula1"]
        if source.startswith("="):
            inner = value("formula1")
        else:
            inner = ";".join('"'+x.replace('"','""')+'"' for x in v._split_inline_list(source))
        return "of:cell-content-is-in-list(" + inner + ")"
    prefix = "of:"
    if kind in TYPES:
        prefix += "cell-content-is-" + TYPES[kind] + "() and "
    prefix += "cell-content-text-length" if kind == "text_length" else "cell-content"
    if rule["operator"] in v.BINARY_OPERATORS:
        return prefix + "-is-" + rule["operator"].replace("_","-") + "(" + value("formula1") + ";" + value("formula2") + ")"
    op = next(op for op, key in OPS.items() if key == rule["operator"])
    return prefix + "()" + op + value("formula1")


def definitions(names, geometries, report, visible, tables):
    root = ET.Element(q(T,"content-validations"))
    layouts = {}
    for name, geom in zip(names, geometries):
        specs = []
        for rule in geom.get("data_validations", ()):
            key = "val" + str(len(root)+1)
            attrs = {q(T,"name"):key, q(T,"base-cell-address"):_quote_ods_sheet(name)+"."+address(*rule["anchor"]),
                     q(T,"allow-empty-cell"):str(rule["allow_blank"]).lower(),
                     q(T,"display-list"):"unsorted" if rule["show_dropdown"] else "no"}
            if rule["type"] != "any":
                def convert(value):
                    return native_to_ods(value, None, names, defined_names=visible(name), sheet_tables=tables,
                                         current_sheet=name, current_cell=tuple(rule["anchor"]), report=report)
                try:
                    attrs[q(T,"condition")] = condition(rule, convert)
                except (ValueError, EngineError, FormulaError, RecursionError, OverflowError):
                    report.add(CATEGORY, "omitted", "Cannot translate validation to OpenFormula", sheet=name)
                    continue
            el = ET.SubElement(root, DEFINITION, attrs)
            for tag, field, flag in (("help-message","prompt","show_input_message"),
                                     ("error-message","error","show_error_message")):
                msg = ET.SubElement(el, q(T,tag), {q(T,"display"):str(rule[flag]).lower()})
                if field == "error":
                    msg.set(q(T,"message-type"), rule["error_style"])
                if rule[field+"_title"] is not None:
                    msg.set(q(T,"title"), rule[field+"_title"])
                if rule[field]:
                    for line in rule[field].split("\n"):
                        ET.SubElement(msg,q(X,"p")).text = line
            specs.extend((box,key) for box in rule["ranges"])
        layouts[name] = Layout(specs, name, report)
    return root, layouts


class Layout:
    """Split repeated row/column runs only at changes to validation coverage."""
    def __init__(self, specs, name, report):
        self.specs = specs
        self.edges = sorted({r for (a,b,c,d), key in specs for r in (a,c+1)})
        self.max_row = self.edges[-1]-1 if specs else 0
        self.band = -1
        self.name, self.report = name, report
        self.warned = False

    def select(self, row):
        band = bisect_right(self.edges, row)
        if band != self.band:
            self.band = band
            # Build disjoint column intervals once per row band. Higher rule
            # positions win. A million populated cells can reuse one band.
            events = {}
            for index, ((a,b,c,d), key) in enumerate(self.specs):
                if a <= row <= c:
                    events.setdefault(b, []).append((-index, d, key))
                    events.setdefault(d+1, [])
            self.cols = sorted(events)
            self.last = self.cols[-1]-1 if self.cols else 0
            self.keys = [None]
            heap = []
            for col in self.cols:
                for event in events[col]:
                    heapq.heappush(heap, event)
                while heap and heap[0][1] < col:
                    heapq.heappop(heap)
                self.keys.append(heap[0][2] if heap else None)
                if len(heap) > 1 and not self.warned and any(e[1] >= col for e in heap[1:]):
                    self.report.add(CATEGORY, "approximated", "Overlapping rules reduced to governing rule",
                                    sheet=self.name)
                    self.warned = True

    def stamp(self, el, col):
        key = self.keys[bisect_right(self.cols, col)]
        if key is not None:
            el.set(REF, key)
        return el

    def covered(self, start, end, placed):
        from .geometry_interchange import ods_covered_elements
        # Split covered runs at validation boundaries as well as chart frames.
        while start <= end:
            i = bisect_right(self.cols, start)
            stop = min(self.cols[i], end+1) if i < len(self.cols) else end+1
            for el in ods_covered_elements(start, stop-1, placed):
                yield self.stamp(el, start)
            start = stop

    def gap(self, start, end=None):
        if end is None:
            end = self.last
        while start <= end:
            i = bisect_right(self.cols, start)
            stop = min(self.cols[i],end+1) if i < len(self.cols) else end+1
            el = self.stamp(ET.Element(CELL),start)
            if stop-start > 1:
                el.set(q(T,"number-columns-repeated"), str(stop-start))
            yield el
            start = stop

    def gaps(self, start, end, meta, attrs):
        for n,h,hidden,style in meta.gap_runs(start,end,include_plain=True):
            limit = start+n
            while start < limit:
                self.select(start)
                stop = min(limit,self.edges[self.band]) if self.band < len(self.edges) else limit
                el = ET.Element(ROW, attrs(h,hidden,stop-start,style))
                el.extend(self.gap(1))
                yield el
                start = stop
