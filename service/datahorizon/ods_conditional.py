# SPDX-License-Identifier: GPL-3.0-only
"""LibreOffice conditional formats and OpenDocument conditional style maps."""
import re
from xml.etree import ElementTree as ET

from . import conditional_formats as cf
from .engine import EngineError, encoded
from .formula import FormulaError, address
from .ods import CALCEXT_NS as C, Y, T, q, ods_to_native, native_to_ods
from .ods_tables import parse_ods_range_address, _quote_ods_sheet, _fold
from .validation_interchange import arguments

GROUP = q(C,"conditional-format")
OPS = {"<=":"lessThanOrEqual", ">=":"greaterThanOrEqual", "<>":"notEqual", "!=":"notEqual",
       "=":"equal","<":"lessThan",">":"greaterThan"}
KINDS = {"duplicate":"duplicateValues","unique":"uniqueValues","above-average":"aboveAverage",
         "below-average":"aboveAverage","is-error":"containsErrors","is-no-error":"notContainsErrors"}
STOPS = {"minimum":"min","maximum":"max","percent":"percent","percentile":"percentile","number":"num"}


def condition(s):
    s = re.sub(r"^(?:of:|oooc:)?(?:cell-content\(\)\s*)?", "", s.strip())
    if s in KINDS:
        return dict(type=KINDS[s],**({"above":s=="above-average"} if s.endswith("average") else {}))
    if s.startswith("formula-is(") and s.endswith(")"):
        return dict(type="expression",formula1=ods_to_native("of:="+s[11:-1],strict=False))
    pair = re.fullmatch(r"(?:cell-content-is-)?(not-)?between\((.*)\)",s,re.S)
    if pair:
        a,b = arguments(pair[2],",;")
        return dict(type="cellIs",operator="notBetween" if pair[1] else "between",
                    formula1=ods_to_native("of:="+a,strict=False),formula2=ods_to_native("of:="+b,strict=False))
    for token,op in OPS.items():
        if s.startswith(token):
            return dict(type="cellIs",operator=op,formula1=ods_to_native("of:="+s[len(token):].strip(),strict=False))
    raise ValueError()


class Reader:
    def __init__(self, styles, sheet, report, budget):
        self.styles, self.sheet, self.report, self.budget = styles,sheet,report,budget
        self.items, self.maps, self.groups, self.size = [],{},0,16

    def span(self, cell, row, col, height, width):
        name = cell.get(q(T,"style-name"))
        style = self.styles.styles.get(name)
        if style is not None and style.find(q(Y,"map")) is not None:
            boxes = self.maps.setdefault(name,[])
            if len(boxes)<=cf.MAX_AREAS:
                boxes.append([row,col,row+height-1,col+width-1])
                if len(boxes)>cf.MAX_AREAS:
                    self.maps[name] = cf.v.coalesce_rects(boxes)

    def area(self, text):
        area = parse_ods_range_address(text,{_fold(self.sheet):0},default_sheet_pos=0)
        if not area:
            raise ValueError()
        return list(area[1:])

    def accept(self, child, areas, ns=C):
        if child.tag==q(C,"color-scale"):
            raw = dict(type="colorScale",colors=[],thresholds=[])
            for el in child:
                raw["colors"].append(el.get(q(C,"color")))
                t = STOPS[el.get(q(C,"type"))]
                stop = {"type":t}
                if t not in ("min","max"):
                    stop["value"] = float(el.get(q(C,"value")))
                raw["thresholds"].append(stop)
        elif child.tag in (q(C,"condition"),q(Y,"map")):
            raw = condition(child.get(q(ns,"value" if ns==C else "condition"),""))
            style = child.get(q(ns,"apply-style-name"))
            if ns == C:
                style = self.styles.conditional_style_name(style)
            if not style or style not in self.styles.styles:
                raise ValueError()
            raw["style"] = self.styles.style(style,sheet=self.sheet)
            anchor = child.get(q(ns,"base-cell-address"))
            if anchor:
                raw["anchor"] = self.area(anchor)[:2]
        else:
            raise ValueError()
        item = cf.rule(dict(raw,ranges=areas))
        if ns==Y and self.groups:
            # A sheet can mix calcext groups with independent conditional styles.
            # Suppress a fallback only when the rule and coverage are equivalent.
            key = {k:v for k,v in item.items() if k!="id"}
            if encoded(key) in self.extensions:
                return
        if len(self.items)>=cf.MAX_RULES or self.budget.conditional_count>=cf.MAX_BOOK:
            raise ValueError()
        self.size += len(encoded(item).encode())+1
        if self.size>cf.MAX_BYTES:
            raise ValueError()
        self.items.append(item)
        self.budget.conditional_count += 1

    def group(self, el):
        self.groups += 1
        try:
            source = el.get(q(C,"target-range-address"),"")
            if len(source)>32768:
                raise ValueError()
            targets = [self.area(x) for x in re.findall(r"(?:'[^']*'|[^\s'])+",source)]
            if not len(el):
                raise ValueError()
            for child in el:
                try:
                    self.accept(child,targets)
                except (EngineError,FormulaError,KeyError,ValueError,TypeError,OverflowError):
                    self.loss()
        except (ValueError,FormulaError):
            self.loss()

    def loss(self):
        self.report.add("sheet.feature","omitted","conditional_formatting",sheet=self.sheet)

    def finish(self, geom, features):
        if self.groups:
            features.counts.pop("conditional_formatting",None)
            self.extensions = {encoded({k:v for k,v in r.items() if k!="id"}) for r in self.items}
        for name,boxes in self.maps.items():
            for child in self.styles.styles[name].findall(q(Y,"map")):
                try:
                    self.accept(child,boxes,Y)
                except (EngineError,FormulaError,KeyError,ValueError,TypeError,OverflowError):
                    self.loss()
        features.mapped_used.difference_update(self.maps)
        if self.items:
            geom["conditional_formats"] = self.items


def elements(geom, styles, name, names, report, visible, tables):
    root = ET.Element(q(C,"conditional-formats"))
    def addr(a,b):
        return _quote_ods_sheet(name)+"."+address(a,b)
    def value(src):
        return native_to_ods(src,None,names,defined_names=visible,sheet_tables=tables,
                             current_sheet=name,report=report)[4:]
    for item in geom.get("conditional_formats",()):
        kind = item["type"]
        targets = " ".join(addr(a,b)+":"+addr(c,d) for a,b,c,d in item["ranges"])
        group = ET.Element(GROUP,{q(C,"target-range-address"):targets})
        try:
            if kind=="colorScale":
                el = ET.SubElement(group,q(C,"color-scale"))
                for stop,color in zip(item["thresholds"],item["colors"]):
                    t = next(k for k,v in STOPS.items() if v==stop["type"])
                    ET.SubElement(el,q(C,"color-scale-entry"),{q(C,"type"):t,q(C,"color"):color,
                                  q(C,"value"):str(stop.get("value",0))})
            else:
                if kind=="cellIs":
                    op = item["operator"]
                    text = value(item["formula1"])
                    if "formula2" in item:
                        text = ("not-" if op=="notBetween" else "")+"between("+text+","+value(item["formula2"])+")"
                    else:
                        text = next(k for k,v in OPS.items() if v==op)+text
                elif kind=="expression":
                    text = "formula-is("+value(item["formula1"])+")"
                elif kind=="aboveAverage" and not item["equal_average"]:
                    text = "above-average" if item["above"] else "below-average"
                else:
                    text = next(k for k,v in KINDS.items() if v==kind and kind!="aboveAverage")
                style = styles.name(item["style"],report=report)
                styles.conditional_names.add(style)
                ET.SubElement(group,q(C,"condition"),{q(C,"value"):text,q(C,"apply-style-name"):style,
                              q(C,"base-cell-address"):addr(*item["anchor"])})
            root.append(group)
            if item["stop_if_true"]:
                report.add("sheet.feature","approximated","conditional_formatting",sheet=name)
        except (EngineError,FormulaError,ValueError,StopIteration):
            report.add("sheet.feature","omitted","conditional_formatting",sheet=name)
    return root
