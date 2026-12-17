# SPDX-License-Identifier: GPL-3.0-only
"""Read and write ordinary and Office extension validation records."""
import re
from xml.etree import ElementTree as ET

from . import validations as v
from .engine import EngineError
from .formula import address, coordinates
from .temporal import from_serial
from .validation_interchange import CATEGORY, Collector, arguments

X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XM = "http://schemas.microsoft.com/office/excel/2006/main"
EXT_URI = "{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}"
TYPES = {"none":"any", "textLength":"text_length"}
OPS = {"notBetween":"not_between", "notEqual":"not_equal", "lessThan":"less_than",
       "greaterThan":"greater_than", "lessThanOrEqual":"less_than_or_equal",
       "greaterThanOrEqual":"greater_than_or_equal"}
TEXT = {"promptTitle":"prompt_title", "prompt":"prompt", "errorTitle":"error_title", "error":"error"}
FLAGS = {"allowBlank":"allow_blank", "showDropDown":"show_dropdown",
         "showInputMessage":"show_input_message", "showErrorMessage":"show_error_message"}


def rectangle(token):
    first, _, last = token.partition(":")
    return [*coordinates(first), *coordinates(last or first)]


class XlsxRules(Collector):
    def __init__(self, context, budget):
        super().__init__(context.sheet, context.report, budget)
        self.context = context
        self.main = "{" + context.ns.main + "}"

    def read_tree(self, root):
        for child in root:
            if child.tag == self.main + "dataValidations":
                for item in child:
                    self.end([root.tag, child.tag], item)
            elif child.tag == self.main + "extLst":
                for extension in child:
                    for container in extension:
                        for item in container:
                            self.end([root.tag, child.tag, extension.tag, container.tag], item)

    def end(self, tags, item):
        if item.tag == self.main + "dataValidation" and tags[1:] == [self.main + "dataValidations"]:
            self.accept(lambda: self.parse(item, False))
        elif item.tag == f"{{{X14}}}dataValidation" and tags[1:] == [
                self.main + "extLst", self.main + "ext", f"{{{X14}}}dataValidations"]:
            self.accept(lambda: self.parse(item, True), extension=True)
        elif (item.tag.rsplit("}", 1)[-1] == "dataValidation" and len(tags) in (2, 4)
              and tags[1] in (self.main + "dataValidations", self.main + "extLst")):
            self.note("Unsupported validation namespace or container")

    def operand(self, value, kind):
        from .interchange import xlsx_formula_to_native
        value = value.strip()
        if not value or len(value) > v.MAX_FORMULA_CHARS:
            raise ValueError()
        if kind == "list":
            if re.fullmatch(r'"(?:[^"]|"")*"', value):
                return value
            if "," in value and len(list(arguments(value, ","))) != 1:
                raise ValueError()
        elif kind != "custom":
            num = v._parse_numeric_literal(value)
            if num is not None:
                if kind == "date" and self.context.date_mode == "native":
                    return str(from_serial(num, "date", self.context.date_system))
                if kind == "date" and self.context.date_system == "1904":
                    self.note("1904 date validation retained as a serial", "approximated")
                return value
            if ((kind == "date" and v._parse_date_literal(value) is not None) or
                    (kind == "time" and v._parse_time_literal(value) is not None)):
                return value
        return xlsx_formula_to_native("=" + value.removeprefix("="))

    def parse(self, item, ext):
        sqref = item.findtext(f"{{{XM}}}sqref") if ext else item.get("sqref")
        refs = (sqref or "").split(None, v.MAX_RANGES_PER_RULE)
        if not refs or len(refs) > v.MAX_RANGES_PER_RULE:
            raise ValueError()
        kind = item.get("type", "none")
        kind = TYPES.get(kind, kind)
        rule = dict(type=kind, ranges=[rectangle(token) for token in refs], error_style=item.get("errorStyle", "stop"))
        if kind in v.OPERATOR_REQUIRED_TYPES:
            op = item.get("operator", "between")
            rule["operator"] = OPS.get(op, op)
        for key, native in FLAGS.items():
            flag = item.get(key, "0")
            if flag not in ("1","0","true","false"):
                raise ValueError()
            rule[native] = (flag in ("1","true")) != (key == "showDropDown")
        for key, native in TEXT.items():
            rule[native] = item.get(key)
        for k in ("formula1", "formula2"):
            source = item.findtext(f"{{{X14}}}{k}/{{{XM}}}f" if ext else self.main + k)
            # Calc pads unused second operands with zero. Keep real zero bounds.
            if (k == "formula2" and rule.get("operator") not in v.BINARY_OPERATORS
                    and source is not None and source.strip() == "0"):
                continue
            if source is not None:
                rule[k] = self.operand(source, kind)
        if item.get("imeMode", "noControl") != "noControl":
            self.note("IME mode is not preserved", "approximated")
        return rule


def elements(geom, name, report):
    from .interchange import map_formula_functions, FUTURE_PREFIX
    regular = ET.Element("dataValidations")
    extlist = ET.Element("extLst", {"xmlns:x14": X14, "xmlns:xm": XM})
    ext = ET.SubElement(ET.SubElement(extlist, "ext", uri=EXT_URI), "x14:dataValidations")
    for rule in geom.get("data_validations", ()):
        ranges = sorted(rule["ranges"], key=lambda box: box[:2] != rule["anchor"])
        first = ranges[0][:2]
        operands = (rule["formula1"], rule["formula2"])
        if first != rule["anchor"] and any((s or "").startswith("=") for s in operands):
            try:
                rule = v._reanchor_rule_formulas(rule, *first)
            except EngineError:
                report.add(CATEGORY, "omitted", "Validation anchor could not be translated", sheet=name)
                continue
            if operands != (rule["formula1"], rule["formula2"]):
                report.add(CATEGORY, "converted", "Validation anchor moved to first target", sheet=name)
        attrs = {"type":{"any":"none","text_length":"textLength"}.get(rule["type"], rule["type"]),
                 "errorStyle":rule["error_style"]}
        if rule["operator"]:
            attrs["operator"] = {n:k for k,n in OPS.items()}.get(rule["operator"], rule["operator"])
        for key, native in FLAGS.items():
            attrs[key] = str(int(rule[native] != (key == "showDropDown")))
        for key, native in TEXT.items():
            if rule[native] is not None:
                attrs[key] = rule[native]
        # Keep all subsequent rules in the extension once the first one requires
        # it, so the final worksheet extLst cannot reverse overlap precedence.
        extended = bool(len(ext)) or any(
            val and val.startswith("=") and any(ch in val for ch in "![#")
            for val in (rule["formula1"], rule["formula2"]))
        refs = " ".join(address(a,b) + (":" + address(c,d) if (a,b)!=(c,d) else "") for a,b,c,d in ranges)
        item = ET.SubElement(ext if extended else regular, "x14:dataValidation" if extended else "dataValidation", attrs)
        for k in ("formula1", "formula2"):
            val = rule[k]
            if val is None:
                continue
            if val.startswith("="):
                val = map_formula_functions(val[1:], FUTURE_PREFIX)
            elif rule["type"] == "list" and len(val)-2 > 255:
                report.add(CATEGORY, "approximated", "Inline list exceeds 255 characters", sheet=name)
            elif rule["type"] in ("date", "time"):
                parse = v._parse_date_literal if rule["type"] == "date" else v._parse_time_literal
                if parse(val) is not None:
                    val = str(parse(val))
            el = ET.SubElement(item, "x14:"+k if extended else k)
            if extended:
                el = ET.SubElement(el, "xm:f")
            el.text = val
        if extended:
            ET.SubElement(item, "xm:sqref").text = refs
        else:
            item.set("sqref", refs)
    regular.set("count", str(len(regular)))
    ext.set("count", str(len(ext)))
    return regular if len(regular) else None, extlist if len(ext) else None
