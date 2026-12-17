# SPDX-License-Identifier: GPL-3.0-only
"""Conditional formatting shared by the worksheet tree and streaming adapters."""
from xml.etree import ElementTree as ET

from . import conditional_formats as cf
from .engine import EngineError, encoded
from .formula import FormulaError, address
from .xlsx_validations import rectangle, X14
from .xlsx_styles import _write_border_element, _border_key, _write_fill_element

FEATURE = "conditional_formatting"
FLAGS = {"stopIfTrue":"stop_if_true","percent":"percent","bottom":"bottom",
         "aboveAverage":"above","equalAverage":"equal_average","showValue":"show_value","reverse":"reverse"}
FONT = {"b":"bold", "i":"italic", "strike":"strike"}
TRUE = ("1","true")


def color(styles, node):
    result, _ = styles._resolve_color(node)
    if not result:
        raise ValueError()
    return result


def differential(styles, element):
    style = {}
    for child in element:
        kind = child.tag.split("}")[-1]
        if kind == "font":
            styles._resolve_font(child,style)
            for tag,key in FONT.items():
                flag = child.find("{*}"+tag)
                if flag is not None:
                    style[key] = flag.get("val","1") in TRUE
        elif kind == "fill":
            pattern = child.find("{*}patternFill")
            if pattern is not None and pattern.get("patternType","solid") == "solid":
                swatch = pattern.find("{*}fgColor")
                if swatch is None:
                    swatch = pattern.find("{*}bgColor")
                style["background"] = color(styles,swatch)
            else:
                styles._resolve_fill(child,style)
        elif kind == "border":
            styles._resolve_border(child,style)
        elif kind == "numFmt":
            style.update(format="custom", number_format=child.get("formatCode"))
        elif kind == "alignment":
            styles._resolve_alignment(child,style)
        else:
            raise ValueError()
    return style


class Reader:
    def __init__(self, context, budget):
        self.styles, self.sheet, self.report = context.styles, context.sheet, context.report
        self.budget = budget
        self.items, self.twins = [], {}
        self.size = 16
        self.refs = ""
        self.dxfs = self.styles.root.findall("{*}dxfs/{*}dxf") if self.styles.root is not None else []

    def accept(self, node, refs):
        if len(self.items)>=cf.MAX_RULES or self.budget.conditional_count>=cf.MAX_BOOK:
            return
        try:
            kind = node.get("type")
            priority = int(node.get("priority","0"))
            if priority < 1 or node.get("stdDev","0")!="0" or not refs or len(refs)>32768:
                return
            raw = dict(type=kind, ranges=[rectangle(s.replace("$","")) for s in refs.split()])
            # Calc writes attributes for other rule types, including rank=0
            # and text="" on cellIs. Only read fields used by this type.
            fields = cf.COMMON | cf.FIELDS.get(kind, set())
            for k,dst in FLAGS.items():
                if k in node.attrib and dst in fields:
                    raw[dst] = node.get(k) in TRUE
            for k,dst in (("operator","operator"),("timePeriod","period"),("text","text"),("rank","rank")):
                if k in node.attrib and dst in fields:
                    raw[dst] = int(node.get(k)) if k=="rank" else node.get(k)
            if kind in ("cellIs","expression"):
                from .interchange import xlsx_formula_to_native
                fs = [el.text or "" for el in node if el.tag.split("}")[-1] in ("formula","f")]
                for i,f in enumerate(fs,1):
                    raw["formula"+str(i)] = xlsx_formula_to_native("=" + f.removeprefix("="))
            if kind in cf.VISUAL:
                visual = node.find("{*}"+kind)
                if visual is None:
                    return
                stops = []
                for el in visual.findall("{*}cfvo"):
                    t = el.get("type")
                    if el.get("gte","1") not in TRUE:
                        return
                    stop = {"type":t}
                    if t not in ("min","max"):
                        stop["value"] = float(el.get("val",el.findtext("{*}f")))
                    stops.append(stop)
                raw["thresholds"] = stops
                if kind=="colorScale":
                    raw["colors"] = [color(self.styles,el) for el in visual.findall("{*}color")]
                if kind=="dataBar":
                    raw["color"] = color(self.styles,visual.find("{*}color"))
                if kind=="iconSet":
                    raw["icon_set"] = visual.get("iconSet","3TrafficLights1")
                for k in ("showValue","reverse"):
                    if k in visual.attrib:
                        raw[FLAGS[k]] = visual.get(k) in TRUE
            elif "dxfId" in node.attrib:
                index = int(node.get("dxfId"))
                if index<0:
                    return
                raw["style"] = differential(self.styles,self.dxfs[index])
            elif node.find("{*}dxf") is not None:
                raw["style"] = differential(self.styles,node.find("{*}dxf"))
            rule = cf.rule(raw)
            size = len(encoded(rule).encode())+1
            if self.size+size > cf.MAX_BYTES:
                return
            if kind in cf.VISUAL:
                extra = set(visual.attrib) - {"showValue","reverse","iconSet"}
                if extra or any(el.tag.split("}")[-1] not in ("cfvo","color") for el in visual):
                    self.report.add("sheet.feature","approximated",FEATURE,sheet=self.sheet)
            self.size += size
            self.items.append((priority,rule))
            self.budget.conditional_count += 1
            for link in node.iter("{"+X14+"}id"):
                if link.text and len(link.text)<=128:
                    self.twins[link.text.strip()] = (kind,refs.split())
        except (EngineError, FormulaError, ValueError, TypeError, IndexError, OverflowError):
            return  # SheetFeatures reports every rule that did not make it into the catalog.

    def extension(self, element):
        for rule in element.findall("{*}cfRule"):
            if rule.get("id") in self.twins:
                kind, targets = self.twins[rule.get("id")]
                extension_targets = element.findtext("{*}sqref", "").split()
                if (len(rule) or rule.get("type",kind) != kind or
                        (extension_targets and extension_targets != targets)):
                    self.report.add("sheet.feature","approximated",FEATURE,sheet=self.sheet)
                continue
            self.accept(rule,element.findtext("{*}sqref"))

    def finish(self, geom, features):
        if self.items:
            geom["conditional_formats"] = [r for _,r in sorted(self.items,key=lambda pair:pair[0])]
            remaining = features.counts.get(FEATURE,0)-len(self.items)
            if remaining>0:
                features.counts[FEATURE] = remaining
            else:
                features.counts.pop(FEATURE,None)


def write_dxf(style, report, name):
    el = ET.Element("dxf")
    font = ET.Element("font")
    for tag,key in FONT.items():
        if key in style:
            ET.SubElement(font,tag,val=str(int(style[key])))
    if "text_color" in style:
        ET.SubElement(font,"color",rgb="FF"+style["text_color"][1:].upper())
    for key,tag in (("font_family","name"),("font_size","sz"),("underline","u")):
        if key in style:
            ET.SubElement(font,tag,val=str(style[key]))
    if len(font):
        el.append(font)
    if style.get("format")=="custom":
        ET.SubElement(el,"numFmt",numFmtId="0",formatCode=style["number_format"])
    if "background" in style:
        pattern = ET.SubElement(ET.SubElement(el,"fill"),"patternFill")
        ET.SubElement(pattern,"bgColor",rgb="FF"+style["background"][1:].upper())
    elif "fill" in style:
        _write_fill_element(el,style)
    if any(k.startswith("border") for k in style):
        _write_border_element(el,_border_key(style),report=report)
    supported = set(FONT.values()) | {"text_color","font_family","font_size","underline","background","fill","number_format"}
    if style.get("format")=="custom":
        supported.add("format")
    if any(not k.startswith("border") and k not in supported for k in style):
        report.add("sheet.feature","approximated",FEATURE,sheet=name)
    return el


def builtin_formula(item):
    """Emit the companion formula used by spreadsheet readers for built-in predicates."""
    kind = item["type"]
    ref = address(*item["anchor"])
    if kind in cf.TEXT:
        text = item["text"].replace('"','""')
        if kind in ("beginsWith","endsWith"):
            fn = "LEFT" if kind=="beginsWith" else "RIGHT"
            return f'{fn}({ref},LEN("{text}"))="{text}"'
        literal = text.replace("~","~~").replace("*","~*").replace("?","~?")
        search = f'ISERROR(SEARCH("{literal}",{ref}))'
        return search if kind=="notContainsText" else f"NOT({search})"
    if kind in ("containsErrors","notContainsErrors"):
        error = f"ISERROR({ref})"
        return error if kind=="containsErrors" else f"NOT({error})"
    if kind in ("containsBlanks","notContainsBlanks"):
        return f"LEN(TRIM({ref}))" + ("=0" if kind=="containsBlanks" else ">0")
    if kind=="timePeriod":
        period = item["period"]
        day = f"INT({ref})"
        if period=="last7Days":
            return f"AND({day}>=TODAY()-6,{day}<=TODAY())"
        delta = -1 if period.startswith("last") or period=="yesterday" else (
            1 if period.startswith("next") or period=="tomorrow" else 0)
        if period.endswith("Week"):
            return f"{day}-WEEKDAY({day})=TODAY()-WEEKDAY(TODAY()){delta*7:+d}"
        if period.endswith("Month"):
            return f"12*YEAR({day})+MONTH({day})=12*YEAR(TODAY())+MONTH(TODAY()){delta:+d}"
        return f"{day}=TODAY(){delta:+d}"
    return None


def elements(geom, table, name, report):
    from .interchange import map_formula_functions, FUTURE_PREFIX
    for priority,base in enumerate(geom.get("conditional_formats",()),1):
        try:
            item = cf.reanchor(base,base["ranges"][0][:2])
        except EngineError:
            report.add("sheet.feature","omitted",FEATURE,sheet=name)
            continue
        refs = " ".join(address(a,b)+":"+address(c,d) for a,b,c,d in item["ranges"])
        root = ET.Element("conditionalFormatting",sqref=refs)
        kind = item["type"]
        rule = ET.SubElement(root,"cfRule",type=kind,priority=str(priority))
        if item.get("style"):
            key = encoded(item["style"])
            if key not in table.dxfs:
                table.dxfs[key] = (len(table.dxfs),write_dxf(item["style"],report,name))
            rule.set("dxfId",str(table.dxfs[key][0]))
        for tag,prop in FLAGS.items():
            if prop in item and tag not in ("reverse","showValue"):
                rule.set(tag,str(int(item[prop])))
        for prop in ("operator","text","period","rank"):
            if prop in item:
                rule.set("timePeriod" if prop=="period" else prop,str(item[prop]))
        if kind in cf.TEXT:
            rule.set("operator","notContains" if kind=="notContainsText" else kind)
        companion = builtin_formula(item)
        if companion:
            ET.SubElement(rule,"formula").text = companion
        for prop in ("formula1","formula2"):
            if prop in item:
                ET.SubElement(rule,"formula").text = map_formula_functions(item[prop][1:],FUTURE_PREFIX)
        if kind in cf.VISUAL:
            visual = ET.SubElement(rule,kind)
            if kind=="iconSet":
                visual.set("iconSet",item["icon_set"])
            for attr in ("showValue","reverse"):
                if FLAGS[attr] in item:
                    visual.set(attr,str(int(item[FLAGS[attr]])))
            for stop in item["thresholds"]:
                point = ET.SubElement(visual,"cfvo",type=stop["type"])
                if "value" in stop:
                    point.set("val",str(stop["value"]))
            for swatch in item.get("colors", [item["color"]] if "color" in item else []):
                ET.SubElement(visual,"color",rgb="FF"+swatch[1:].upper())
        yield root


def stylesheet(root, table):
    if table.dxfs:
        group = ET.SubElement(root,"dxfs",count=str(len(table.dxfs)))
        group.extend(el for _,el in table.dxfs.values())
    return root
