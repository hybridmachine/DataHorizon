# SPDX-License-Identifier: GPL-3.0-only
"""Bounded ODF 1.3 sheet interchange with explicit local formula/style translation."""
import base64
import io
import math
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import ChainMap
from dataclasses import dataclass

from .engine import EngineError, MAX_CELLS, MAX_COLS, encoded, integer, require, typed, validate_style
from .formula import CELL_ERRORS, Parser, FormulaError, address, column_name, split_ref, translate
from .formulas.refs import ADDRESS, parse_ref_endpoint
from .formulas.registry import NATIVE_TO_ODS, ODS_TO_NATIVE
from .borders import (
    ALL_BORDER_SIDES,
    DIAGONAL_SIDES,
    ODS_BORDERS,
    SIDES,
    border_edge_colors,
    border_edges,
    diagonal_edges,
    ods_border_value,
    parse_ods_border_edge,
)
from .ods_formats import ods_data_style_to_native, write_ods_custom_data_style
from .styles import SheetStylesIndex, normalize_style
from .formats import numeric_spec
from .temporal import Temporal, from_duration, to_duration, export_temporal_styles, import_temporal
from .conversion_report import ConversionReport
from .formula_admission import array_expression, status as formula_status
from .interchange import blocked_values, fold_name, MAX_SHEET_INDEX, MAX_SOURCE_BYTES, map_formula_functions, import_attachments, import_edits, local_formula, mode, native_only_report, node, package, read_xml, xml, preparation_scope, prepare_workbook, spreadsheet_export_scope, unmaintained_formula, validate_sheet_names

O="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
T="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
X="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
Y="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
F="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
N="urn:oasis:names:tc:opendocument:xmlns:datastyle:1.0"
M="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
OF="urn:oasis:names:tc:opendocument:xmlns:of:1.2"
DRAW_NS="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
CALCEXT_NS="urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0"
MIME="application/vnd.oasis.opendocument.spreadsheet"
for prefix,uri in (("office",O),("table",T),("text",X),("style",Y),("fo",F),("number",N),("manifest",M),("draw",DRAW_NS),("calcext",CALCEXT_NS)):
    ET.register_namespace(prefix,uri)


def q(uri,name): return f"{{{uri}}}{name}"


TEMPORAL_PARTS={
    "date_iso":("year","-","month","-","day"),
    "date_mdy":("month","/","day","/","year"),
    "date_dmy":("day","/","month","/","year"),
    "time24":("hours",":","minutes",":","seconds"),
    "datetime_iso":("year","-","month","-","day"," ","hours",":","minutes",":","seconds"),
}


def repeat(element,name,maximum):
    value=element.get(q(T,name),"1")
    require(re.fullmatch(r"[1-9][0-9]{0,6}",value) is not None and int(value)<=maximum,
            "LIMIT","Invalid or excessive repeated spreadsheet extent")
    return int(value)


# Calc can retain these Excel spellings when saving imported formulas as ODS.
# Keep the aliases import-only and leave unknown extension names intact.
_ODS_IMPORT_ALIASES = {
    "_XLFN." + name: name
    for name in ("ISO.CEILING", "ISOMITTED", "WORKDAY.INTL", "NETWORKDAYS.INTL")
}
ODS_FUNCTIONS = ChainMap(ODS_TO_NATIVE, _ODS_IMPORT_ALIASES)


def ods_to_native(source,sheet_names=None,*,strict=True):
    """Translate OpenFormula syntax; strict also demands functions and sheets DataHorizon can evaluate."""
    require(source.startswith("of:="),"UNSUPPORTED_FORMULA","Only the of:= OpenFormula prefix is supported")
    def parse_ep(value):
        match=re.fullmatch(r"(\$?(?:'(?:[^']|'')+'|[A-Za-z_][A-Za-z_0-9]*))?\.(\$?[A-Za-z]{1,3}\$?[1-9][0-9]*|\$?[A-Za-z]{1,3}|\$?[1-9][0-9]*)",value)
        require(match is not None,"UNSUPPORTED_FORMULA","Only bounded A1 OpenFormula references are supported")
        name=match[1]
        if name is not None: name=name.removeprefix("$")
        return name,match[2]
    def _unquote(name):
        if name.startswith("'") and name.endswith("'"): return name[1:-1].replace("''","'")
        return name
    def _quote_3d(s1,s2):
        u1,u2=_unquote(s1),_unquote(s2)
        if any(c in u1+u2 for c in " '![]+-*/=<>&^,;(){}:"):
            return "'"+u1.replace("'","''")+":"+u2.replace("'","''")+"'"
        return f"{u1}:{u2}"
    parts=[]; pos=0
    for match in re.finditer(r'"(?:[^"]|"")*"|\[[^\]]*\]|[^"\[]+',source[4:]):
        require(match.start()==pos,"UNSUPPORTED_FORMULA","Invalid OpenFormula quoting")
        part=match[0]; pos=match.end()
        if part.startswith('"'): parts.append(part)
        elif part.startswith("["):
            refs=part[1:-1].split(":")
            require(1<=len(refs)<=2,"UNSUPPORTED_FORMULA","Unsupported OpenFormula range")
            parsed=[parse_ep(value) for value in refs]
            if len(parsed)==1:
                s1,b1=parsed[0]
                parts.append(f"{s1}!{b1}" if s1 is not None else b1)
            else:
                (s1,b1),(s2,b2)=parsed
                if s1 is not None and s2 is not None and fold_name(_unquote(s1))!=fold_name(_unquote(s2)):
                    prefix=_quote_3d(s1,s2)
                    parts.append(f"{prefix}!{b1}" if b1==b2 and ADDRESS.fullmatch(b1) else f"{prefix}!{b1}:{b2}")
                else:
                    left=f"{s1}!{b1}" if s1 is not None else b1
                    right=f"{s2}!{b2}" if s2 is not None else b2
                    parts.append(f"{left}:{right}")
        else:
            require("^" not in part,"UNSUPPORTED_FORMULA","ODS power precedence is outside this formula tier")
            part=re.sub(r"\b(TRUE|FALSE)\(\)",lambda m:m[1].upper(),part,flags=re.I)
            parts.append(part.replace(";",",").replace("|",";"))
    require(pos==len(source)-4,"UNSUPPORTED_FORMULA","Invalid OpenFormula syntax")
    native=map_formula_functions("="+"".join(parts),ODS_FUNCTIONS)
    return local_formula(native,sheet_names=sheet_names) if strict else native


def native_to_ods(source,bounds=None,sheet_names=None,*,defined_names=None,sheet_tables=None,current_sheet=None,current_cell=None,report=None):
    local_formula(source,bounds,sheet_names,defined_names=defined_names,sheet_tables=sheet_tables,
                  current_sheet=current_sheet,current_cell=current_cell)
    def _sheet_prefix(name):
        return "$'"+name.replace("'","''")+"'" if name is not None else ""
    def reference(value,inherited=None):
        name,s2,_,_,_=parse_ref_endpoint(value)
        cell=value.rsplit("!",1)[-1]
        name=name if name is not None else inherited
        return _sheet_prefix(name)+"."+cell
    def render(item):
        kind=item[0]
        if kind=="literal":
            value=item[1]
            if isinstance(value,str): return '"'+value.replace('"','""')+'"'
            if type(value) is bool: return "TRUE()" if value else "FALSE()"
            return repr(value)
        if kind=="ref":
            s1,s2,_,_,_=parse_ref_endpoint(item[1])
            body=item[1].rsplit("!",1)[-1]
            if s2 is not None:
                return f"[{_sheet_prefix(s1)}.{body}:{_sheet_prefix(s2)}.{body}]"
            return "["+reference(item[1])+"]"
        if kind=="call": return NATIVE_TO_ODS.get(item[1],item[1])+"("+";".join(map(render,item[2]))+")"
        if kind=="binary":
            require(item[1]!="^","UNSUPPORTED_FORMULA","ODS power precedence is outside this formula tier")
            return "("+render(item[2])+item[1]+render(item[3])+")"
        if kind=="unary":
            require(item[1] not in ("@","#"),"UNSUPPORTED_FORMULA","Formula operator is outside ODS formula export")
            return "("+render(item[2])+"%)" if item[1]=="%" else "("+item[1]+render(item[2])+")"
        if kind=="missing": return ""
        if kind=="range":
            require(item[2][0]==item[3][0]=="ref","UNSUPPORTED_FORMULA","Only cell-reference range endpoints are supported")
            s1,s2,_,_,_=parse_ref_endpoint(item[2][1])
            b1=item[2][1].rsplit("!",1)[-1]
            b2=item[3][1].rsplit("!",1)[-1]
            if s2 is not None:
                return f"[{_sheet_prefix(s1)}.{b1}:{_sheet_prefix(s2)}.{b2}]"
            return "["+reference(item[2][1])+":"+reference(item[3][1],s1)+"]"
        if kind=="name":
            return item[1]
        if kind=="structured_ref":
            from .ods_tables import ods_resolve_structured_ref_to_a1
            resolved=ods_resolve_structured_ref_to_a1(item[1],item[2],sheet_tables,current_sheet,current_cell)
            require(resolved is not None,"UNSUPPORTED_FORMULA","Structured reference cannot be resolved for ODS export")
            sh,r1,c1,r2,c2,this_row=resolved
            if report is not None:
                report.add("formula.structured_reference","approximated",
                           "Structured reference converted to A1 coordinates that do not track table resizing",
                           sheet=current_sheet,cell=address(*current_cell) if current_cell else None)
            p=_sheet_prefix(sh)
            # A repeated rule must keep reading the same list on every row.
            # Only @ / #This Row depends on the row evaluating the formula.
            marker="" if this_row else "$"
            a1,a2=f"${column_name(c1)}{marker}{r1}",f"${column_name(c2)}{marker}{r2}"
            return f"[{p}.{a1}]" if (r1,c1)==(r2,c2) else f"[{p}.{a1}:{p}.{a2}]"
        if kind=="array":
            return "{"+"|".join(";".join(render(ch) for ch in row_items) for row_items in item[1])+"}"
        if kind=="error":
            return item[1]
        raise EngineError("UNSUPPORTED_FORMULA",f"Formula syntax is outside ODS formula export: {kind}")
    return "of:="+render(Parser(source[1:]).parse())


def ods_text(cell):
    # Calc can store the error code only in text:p alongside an empty string cache.
    value = cell.get(q(O,"string-value"))
    if value is not None and (value or cell.get(q(CALCEXT_NS,"value-type")) != "error"):
        return value
    def walk(item):
        yield False,item.text or ""
        for child in item:
            if child.tag==q(X,"s"):
                value=child.get(q(X,"c"),"1")
                require(re.fullmatch(r"[1-9][0-9]{0,4}",value) and int(value)<=65536,"LIMIT","Text space repetition exceeds a cell")
                yield True," "*int(value)
            elif child.tag==q(X,"tab"): yield True,"\t"
            elif child.tag==q(X,"line-break"): yield True,"\n"
            elif child.tag in (q(X,"span"),q(X,"a"),q(X,"meta"),q(X,"meta-field"),q(X,"ruby-base")):
                yield from walk(child)
            elif child.tag==q(X,"ruby"):
                for base in child.findall(q(X,"ruby-base")): yield from walk(base)
            yield False,child.tail or ""
    paragraphs=[]; total=0
    for paragraph in cell.findall(q(X,"p")):
        parts=[]; pending=False; started=False
        for explicit,value in walk(paragraph):
            total+=len(value.encode())
            require(total<=65536,"LIMIT","ODS text exceeds 64 KiB before whitespace normalization")
            if explicit:
                if pending and started: parts.append(" ")
                pending=False; parts.append(value); started=True
            else:
                for token in re.findall(r"[ \t\r\n]+|[^ \t\r\n]+",value):
                    if token[0] in " \t\r\n": pending=True
                    else:
                        if pending and started: parts.append(" ")
                        pending=False; parts.append(token); started=True
        paragraphs.append("".join(parts))
    value="\n".join(paragraphs)
    require(len(value.encode())<=65536,"LIMIT","ODS text exceeds 64 KiB")
    return value


DATA_STYLE_TAGS=tuple(q(N,tag) for tag in ("number-style","text-style","date-style","time-style","currency-style","percentage-style","boolean-style"))
# Every element OdsStyles.add can keep; the streaming reader collects these as whole records.
STYLE_DEFINITION_TAGS=frozenset((q(Y,"font-face"),q(Y,"style"),q(DRAW_NS,"gradient"),*DATA_STYLE_TAGS))
MAX_ODS_STYLE_TABLES=65_536

UNDEFINED_STYLE="An ODS cell style or parent style that the file does not define is ignored."
UNDEFINED_NUMBER_STYLE="An ODS number style that the file does not define is ignored; typed values are retained."


def external_cache_table(name):
    """Whether a table:table name is LibreOffice's cache of another document's sheet ('file:///other.ods'#Sheet1):
    stored after the sheets for external references, and not a sheet of this workbook. As LibreOffice decides it:
    a quoted URL with a known scheme, then # and a sheet name. Any other quoted name ('FY2025'#Actuals) is a sheet."""
    return re.fullmatch(r"'(?:file|https?|ftps?|sftp|smb|davs?|webdavs?|vnd\.sun\.star\.[a-z.]+):(?:[^']|'')*'#.+",name or "",re.S|re.I) is not None


class OdsStyles:
    def __init__(self,roots,report=None):
        self.styles={}; self.text_styles={}; self.formats={}; self.fonts={}; self.gradients={}; self.cache={}; self.recorded={}
        self._display_names = None
        self.report=report if report is not None else ConversionReport()
        self._where=(None,None); self._count=1; self._current=[]
        for root in roots:
            for item in root.iter(): self.add(item)
        require(len(self.styles)<=MAX_ODS_STYLE_TABLES and len(self.text_styles)<=MAX_ODS_STYLE_TABLES and len(self.formats)<=MAX_ODS_STYLE_TABLES and len(self.fonts)<=MAX_ODS_STYLE_TABLES and len(self.gradients)<=MAX_ODS_STYLE_TABLES,
                "LIMIT",f"ODS styles exceed {MAX_ODS_STYLE_TABLES:,} entries")

    def add(self,item):
        """Keep one font face, cell style, text style, gradient, or data style definition; return whether `item` is one."""
        if item.tag==q(Y,"font-face"):self.fonts[item.get(q(Y,"name"))]=item.get("{urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0}font-family","")
        elif item.tag==q(Y,"style") and item.get(q(Y,"family"))=="table-cell":
            self.styles[item.get(q(Y,"name"))]=item
            self._display_names = None
        elif item.tag==q(Y,"style") and item.get(q(Y,"family"))=="text": self.text_styles[item.get(q(Y,"name"))]=item
        elif item.tag==q(DRAW_NS,"gradient"): self.gradients[item.get(q(DRAW_NS,"name"))]=item
        elif item.tag in DATA_STYLE_TAGS: self.formats[item.get(q(Y,"name"))]=item
        else: return False
        return True

    def definitions(self):
        return len(self.styles)+len(self.text_styles)+len(self.formats)+len(self.fonts)+len(self.gradients)

    def conditional_style_name(self, name):
        """Calc extensions may refer to the display name of an encoded style."""
        if not name or name in self.styles:
            return name
        if self._display_names is None:
            self._display_names = {}
            for key, item in self.styles.items():
                alias = item.get(q(Y, "display-name"))
                if alias:
                    self._display_names[alias] = key if alias not in self._display_names else None
        return self._display_names.get(name)

    def loss(self,category,detail,severity="omitted"):
        """Record one style loss for the cell being resolved (and for later cells sharing the style)."""
        if (category,severity,detail) in self._current: return
        self._current.append((category,severity,detail))
        self.report.add(category,severity,detail,sheet=self._where[0],cell=self._where[1],count=self._count)

    def resolved(self,name):
        chain=[]; seen=set()
        while name is not None:
            require(name not in seen and len(chain)<32,"INVALID_SPREADSHEET","ODS style inheritance is cyclic or exceeds 32 levels")
            seen.add(name)
            item=self.styles.get(name)
            if item is None:
                # LibreOffice writes references to styles it leaves undefined (such as a parent named Default) and reads them as absent.
                self.loss("style.named_style",UNDEFINED_STYLE); break
            chain.append(item); name=item.get(q(Y,"parent-style-name"))
        result=ET.Element(q(Y,"style")); props={}
        for item in reversed(chain):
            result.attrib.update(item.attrib)
            for child in item:
                if child.tag not in props: props[child.tag]=ET.SubElement(result,child.tag)
                props[child.tag].attrib.update(child.attrib)
        return result

    def style(self,name,*,sheet=None,cell=None,count=1):
        """The native style for a cell style name; its losses are reported once per cell that uses it."""
        if name is None: return {}
        if name not in self.styles:
            # Reported and not cached: the names a file can leave undefined are not bounded by the style limits.
            self.report.add("style.named_style","omitted",UNDEFINED_STYLE,sheet=sheet,cell=cell,count=count)
            return {}
        if name in self.cache:
            for category,severity,detail in self.recorded[name]: self.report.add(category,severity,detail,sheet=sheet,cell=cell,count=count)
            return self.cache[name]
        self._where=(sheet,cell); self._count=count; self._current=[]
        self.cache[name]=result=self._resolve(name)
        self.recorded[name]=self._current
        return result

    def _resolve(self,name):
        item=self.resolved(name)
        result={}
        data_name=item.get(q(Y,"data-style-name"))
        fmt=self.formats.get(data_name) if data_name else None
        if data_name and fmt is None: self.loss("style.number_format",UNDEFINED_NUMBER_STYLE)
        elif data_name:
            mapped = ods_data_style_to_native(
                fmt,
                self.formats,
                on_approx=lambda msg: self.loss("style.number_format", msg, "approximated"),
            )
            if mapped is not None:
                result.update(mapped)
            else:
                self.loss("style.number_format","Unsupported ODS number/date/currency display formats are omitted; typed values are retained.")
        for prop in item:
            if prop.tag==q(Y,"text-properties"):
                if prop.get(q(F,"font-weight"))=="bold": result["bold"]=True
                if prop.get(q(F,"font-style"))=="italic": result["italic"]=True
                ul_style=prop.get(q(Y,"text-underline-style"))
                if ul_style and ul_style!="none":
                    result["underline"]="double" if prop.get(q(Y,"text-underline-type"))=="double" else "single"
                lt_style=prop.get(q(Y,"text-line-through-style"))
                if lt_style and lt_style!="none":
                    result["strike"]=True
                text_pos=prop.get(q(Y,"text-position"))
                if text_pos:
                    low_pos=text_pos.strip().lower()
                    if low_pos.startswith("super"): result["vert_align"]="superscript"
                    elif low_pos.startswith("sub"): result["vert_align"]="subscript"
                family=prop.get(q(F,"font-family"))
                if prop.get(q(Y,"font-name")) is not None:family=self.fonts.get(prop.get(q(Y,"font-name")),"")
                if family and len(family)>=2 and family[0]==family[-1] and family[0] in "\"'":family=family[1:-1]
                size=prop.get(q(F,"font-size"));color=prop.get(q(F,"color"))
                for key,value in (("font_family",family),("font_size",size),("text_color",color)):
                    if value is None:continue
                    if key=="font_size":
                        m=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)pt",value.strip())
                        if m:
                            try:
                                fval=float(m[1])
                                if math.isfinite(fval) and 1.0<=fval<=409.0:
                                    value=int(round(fval)) if abs(fval-round(fval))<1e-6 else round(fval*2.0)/2.0
                                else:
                                    value=None
                            except (ValueError,OverflowError):
                                value=None
                        else:
                            value=None
                    try:validate_style({key:value})
                    except EngineError:self.loss("style.font",f"Unsupported ODS {key} is omitted; only a single portable family, 1–409pt in 0.5pt steps and RGB color map.")
                    else:result[key]=value.lower() if key=="text_color" else value
            elif prop.tag==q(Y,"paragraph-properties"):
                align=prop.get(q(F,"text-align"))
                if align in ("left","center","right","start","end","justify"):
                    result["align"]={"start":"left","end":"right"}.get(align,align)
                elif align:
                    self.loss("style.alignment","Unsupported ODS alignment is omitted.")
                margin=prop.get(q(F,"margin-left"))
                if margin:
                    m=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(pt|in|cm|mm)",margin.strip())
                    if m:
                        try:
                            v,u=float(m[1]),m[2]
                            pt=v if u=="pt" else v*72.0 if u=="in" else v*(72.0/2.54) if u=="cm" else v*(72.0/25.4)
                            if math.isfinite(pt) and 0.0<=pt<=2505.0:
                                iv=int(round(pt/10.0))
                                if 1<=iv<=250: result["indent"]=iv
                        except (ValueError,OverflowError):
                            pass
            elif prop.tag==q(Y,"table-cell-properties"):
                draw_fill=prop.get(q(DRAW_NS,"fill"))
                if draw_fill=="gradient":
                    gname=prop.get(q(DRAW_NS,"fill-gradient-name"))
                    gel=self.gradients.get(gname) if gname else None
                    if gel is not None:
                        sc=gel.get(q(DRAW_NS,"start-color"),""); ec=gel.get(q(DRAW_NS,"end-color"),"")
                        if re.fullmatch(r"#[0-9a-fA-F]{6}",sc) and re.fullmatch(r"#[0-9a-fA-F]{6}",ec):
                            gstyle=gel.get(q(DRAW_NS,"style"),"linear")
                            if gstyle in ("linear","axial"):
                                raw_ang=gel.get(q(DRAW_NS,"angle"),"0").strip()
                                is_deg=raw_ang.endswith("deg")
                                raw_num=raw_ang[:-3] if is_deg else raw_ang
                                try:
                                    ang_f=float(raw_num)
                                    if not math.isfinite(ang_f): raise ValueError("non-finite")
                                    # ODF 1.2 §19.112: unitless draw:angle is in tenths of a degree; "deg" is degrees.
                                    ang=(ang_f if is_deg else ang_f/10.0)%360.0
                                except (ValueError,OverflowError):
                                    self.loss("style.fill","Unsupported ODS gradient fill is omitted.")
                                else:
                                    result["fill"]={"type":"gradient","gradient_type":"linear","degree":int(ang) if ang.is_integer() else ang,
                                                    "stops":[{"position":0.0,"color":sc.lower()},{"position":1.0,"color":ec.lower()}]}
                            else:
                                result["fill"]={"type":"gradient","gradient_type":"path","left":0.5,"right":0.5,"top":0.5,"bottom":0.5,
                                                "stops":[{"position":0.0,"color":sc.lower()},{"position":1.0,"color":ec.lower()}]}
                        else:
                            self.loss("style.fill","Unsupported ODS gradient fill is omitted.")
                    else:
                        self.loss("style.fill","Unsupported ODS gradient fill is omitted.")
                else:
                    color=prop.get(q(F,"background-color"))
                    if color and re.fullmatch(r"#[0-9a-fA-F]{6}",color): result["background"]=color.lower()
                    elif color not in (None,"transparent"): self.loss("style.fill","Unsupported ODS fill is omitted.")
                if prop.get(q(F,"wrap-option"))=="wrap": result["wrap"]=True
                if prop.get(q(Y,"shrink-to-fit"))=="true": result["shrink_to_fit"]=True
                valign=prop.get(q(Y,"vertical-align"))
                if valign in ("top","middle","bottom","justify","distributed"):
                    result["valign"]=valign
                elif valign not in (None,"automatic"):
                    self.loss("style.alignment","Unsupported ODS vertical alignment is omitted.")
                if prop.get(q(Y,"direction"))=="ttb":
                    result["vertical_text"]=True
                else:
                    raw_rot=prop.get(q(Y,"rotation-angle"))
                    if raw_rot is not None:
                        cleaned=raw_rot.strip()
                        if cleaned.endswith("deg"): cleaned=cleaned[:-3]
                        try:
                            rf=float(cleaned)
                            if not math.isfinite(rf): raise ValueError("non-finite")
                            deg=int(round(rf))%360
                        except (ValueError,OverflowError):
                            self.loss("style.alignment","Unsupported ODS text rotation is omitted.")
                        else:
                            if 1<=deg<=90: result["rotation"]=deg
                            elif 270<=deg<=359: result["rotation"]=deg-360
                            elif deg!=0: self.loss("style.alignment","Unsupported ODS text rotation is omitted.")
                base=prop.get(q(F,"border"))
                base_style,base_color,_=parse_ods_border_edge(base) if base is not None else ("none",None,False)
                if base is not None and base_style is None: self.loss("style.border","Unsupported ODS border thickness/pattern is omitted.")
                edges={side:base_style or "none" for side in SIDES}
                edge_colors={side:(base_color if base_color and base_color!="#000000" else None) for side in SIDES}
                for side in SIDES:
                    value=prop.get(q(F,"border-"+side))
                    if value is None: continue
                    mapped,col,_=parse_ods_border_edge(value)
                    if mapped is None: self.loss("style.border","Unsupported ODS border thickness/pattern is omitted.")
                    else:
                        edges[side]=mapped
                        edge_colors[side]=col if (mapped!="none" and col and col!="#000000") else None
                if all(v=="thin" for v in edges.values()) and len(set(edge_colors.values()))==1:
                    result["border"]="box"
                    if edge_colors["left"] is not None: result["border_color"]=edge_colors["left"]
                else:
                    for side in SIDES:
                        if edges[side]!="none":
                            result["border_"+side]=edges[side]
                            if edge_colors[side] is not None: result["border_"+side+"_color"]=edge_colors[side]
                for attr_name,side in (("diagonal-tl-br","diagonal_down"),("diagonal-bl-tr","diagonal_up")):
                    dval=prop.get(q(Y,attr_name))
                    if dval is None: continue
                    dmapped,dcol,_=parse_ods_border_edge(dval)
                    if dmapped is None: self.loss("style.border","Unsupported ODS diagonal border is omitted.")
                    elif dmapped!="none":
                        result["border_"+side]=dmapped
                        if dcol and dcol!="#000000": result["border_"+side+"_color"]=dcol
        return normalize_style(result)


ODS_ERRORS=("#N/A","#VALUE!","#REF!","#DIV/0!","#NUM!","#NAME?","#NULL!")
NUMERIC_TYPES=("float","percentage","currency")


class _Unusable(Exception):
    """A stored value that cannot become a native input; carries the report entry."""
    def __init__(self,category,detail=""):
        super().__init__(category)
        self.category,self.detail=category,detail


MATRIX_ROWS = "number-matrix-rows-spanned"
MATRIX_COLS = "number-matrix-columns-spanned"


class MatrixRanges:
    """Follow matrix spans in ODS row order without expanding repeated rows or cell runs."""
    def __init__(self, budget):
        self.budget = budget
        self.ranges = []
        self.ends = {}

    def covered(self, row, col, height, width, formula):
        if not self.ends:
            return False
        if width == 1:
            first = last = self.ends.get(col, 0)
        else:
            ends = [self.ends.get(c, 0) for c in range(col, col+width)]
            first, last = min(ends), max(ends)
        if last < row:
            return False
        require(formula is None, "INVALID_SPREADSHEET", "Formula overlaps an ODS matrix result")
        require(first >= row+height-1, "INVALID_SPREADSHEET",
                "Repeated ODS content crosses a matrix boundary")
        return True

    def reserve(self, cell, row, col, count):
        require(count == 1, "INVALID_SPREADSHEET", "Repeated ODS matrix anchors are ambiguous")
        height = repeat(cell, MATRIX_ROWS, 1048576)
        width = repeat(cell, MATRIX_COLS, 16384)
        bottom, right = row+height-1, col+width-1
        require(bottom <= 1048576 and right <= 16384, "LIMIT", "ODS matrix exceeds the native grid")
        self.budget.reserve_fixed(height * width)
        for c in range(col, right+1):
            require(self.ends.get(c, 0) < row, "INVALID_SPREADSHEET", "Overlapping ODS matrices")
            self.ends[c] = bottom
        self.ranges.append([row, col, bottom, right])

    def finish(self, geom):
        if self.ranges:
            from .fixed_arrays import import_bounds
            geom["fixed_arrays"] = import_bounds(self.ranges, geom.get("merges", []))


@dataclass
class OdsCellContext:
    """Everything one cell conversion needs; row, col and count place the cell being converted."""
    mode: str
    styles: object
    sheet_names: object
    sheet: str
    report: ConversionReport
    timezone_policy: str = "reject"
    shift: tuple = (0, 0)
    row: int = 1
    col: int = 1
    count: int = 1
    defined_names: object = None
    sheet_tables: object = None
    matrices: MatrixRanges | None = None
    repeats: int = 1


def _stored_value(cell,kind,formula,timezone_policy):
    """The native input a cell's own value (or a formula's cache) describes, and whether it is an error value."""
    if kind in NUMERIC_TYPES:
        value=cell.get(q(O,"value"))
        if not value: raise _Unusable("cell.invalid_value","missing value")
        return {"source":value,"kind":"number"},False
    if kind=="boolean":
        value=cell.get(q(O,"boolean-value"))
        if value not in ("true","false"): raise _Unusable("cell.invalid_value","boolean")
        return {"source":value.upper(),"kind":"boolean"},False
    if kind in ("date","time"):
        value=cell.get(q(O,"date-value") if kind=="date" else q(O,"time-value"))
        if value is None: raise _Unusable("cell.invalid_value","missing value")
        try: temporal=from_duration(value) if kind=="time" else import_temporal(value,"datetime" if "T" in value or " " in value else "date",timezone_policy)
        except (ValueError,OverflowError): raise _Unusable("cell.invalid_value","date/time") from None
        return {"source":str(temporal),"kind":temporal.kind},False
    if kind not in (None,"void","string"): raise _Unusable("cell.unsupported_type",kind[:32])
    marker=any(key.rsplit("}",1)[-1]=="value-type" and value=="error" for key,value in cell.attrib.items())
    if kind=="string" or ((formula is None or marker) and cell.findall(q(X,"p"))):
        try: text=ods_text(cell)
        except EngineError as error:
            if error.body["code"]!="LIMIT": raise
            raise _Unusable("cell.text_too_long") from None
        if kind is None and formula is None and text=="" and not marker:
            return {"source":"","kind":"auto"},False
        legacy_error = formula is not None and text in ODS_ERRORS and cell.get(q(CALCEXT_NS,"value-type")) is None
        return {"source":text,"kind":"text"},marker or legacy_error
    if formula is not None: raise _Unusable("cell.missing_cache")
    return {"source":"","kind":"auto"},False


def convert_ods_cell(cell,*,context):
    """Convert one stored table:table-cell to an edit, or None when it is skipped (with a report entry).

    context.row/col/count say where the cell sits and how many identical cells it stands for.
    Raises EngineError only when the package itself is malformed."""
    report,sheet,mode_,count=context.report,context.sheet,context.mode,context.count
    location=address(context.row,context.col)

    def skip(category,detail=""):
        report.add(category,"omitted",detail,sheet=sheet,cell=location,count=count)

    kind=cell.get(q(O,"value-type")); formula=cell.get(q(T,"formula"))
    if (context.matrices is not None and (formula is not None or kind not in (None, "void") or cell.find(q(X,"p")) is not None)
            and context.matrices.covered(context.row, context.col, context.repeats, count // context.repeats, formula)):
        style = context.styles.style(cell.get(q(T,"style-name")), sheet=sheet, cell=location, count=count)
        return dict(row=context.row, col=context.col, source="", kind="auto", style=style, replace_style=True)
    try: value,is_error=_stored_value(cell,kind,formula,context.timezone_policy); unusable=None
    except _Unusable as error: value=is_error=None; unusable=error
    cached=formula is not None and value is not None and not is_error
    noted=[]
    item=None
    fixed=False
    if formula is not None and mode_!="values":
        names=context.sheet_names
        matrix=any("matrix" in key for key in cell.attrib)
        problem=("formula.array","") if matrix else None
        try: native=ods_to_native(formula,names,strict=False)
        except EngineError:
            native=None
            if not matrix: problem=("formula.unsupported_syntax","")
        fixed = (matrix and context.matrices is not None and native is not None
                 and q(T, MATRIX_ROWS) in cell.attrib and q(T, MATRIX_COLS) in cell.attrib
                 and array_expression(native) is not None)
        if native is not None and (not matrix or fixed):
            problem=formula_status(native,names,defined_names=context.defined_names,sheet_tables=context.sheet_tables,
                                   current_sheet=sheet,current_cell=(context.row,context.col))
            fixed = fixed and problem is None
        if problem is not None and problem[0]=="formula.unsupported_syntax":
            # An untranslated OpenFormula string is not a native formula: keep it as readable text unless a value is usable.
            if cached and mode_!="formulas": noted.append((problem[0],"converted",problem[1]))
            else:
                item={"source":formula,"kind":"text"}
                noted.append((problem[0],"converted",problem[1]))
        elif cached and (native is None or (mode_=="mixed" and problem is not None)):
            noted.append((problem[0],"converted",problem[1]))
        elif native is None:
            skip(*problem); return None
        else:
            if problem is not None: noted.append((problem[0],"unevaluable",problem[1]))
            if context.shift!=(0,0):
                try: translate(native,*context.shift)
                except FormulaError:
                    # Neither the parser nor the reference scanner can read this source (formula.Unmaintainable),
                    # so import_edits could not move it; omit it here, where the report is still open.
                    skip("formula.untranslatable"); return None
            item={"source":native,"kind":"formula"}
    if item is None:
        if value is None: skip(unusable.category,unusable.detail); return None
        if is_error:
            code=value["source"].strip().upper()
            if code in CELL_ERRORS:
                item={"source":code,"kind":"error"}
            else:
                item=dict(value)
                noted.append(("cell.error_value","converted",""))
        else:
            item=dict(value)
    if item["kind"] in ("text","formula"):
        # Same limit typed() enforces on managed cell source.
        if len(item["source"].encode("utf-8","surrogatepass"))>MAX_SOURCE_BYTES:
            skip("cell.text_too_long","formula source" if item["kind"]=="formula" else ""); return None
        try: typed({**item,"style":{}})
        except EngineError: skip("cell.invalid_value","rejected by the engine"); return None
    elif item["kind"]=="number":
        try: typed({**item,"style":{}})
        except EngineError:
            item={"source":item["source"],"kind":"text"}
            noted.append(("cell.number_out_of_range","converted",""))
    style_name = cell.get(q(T,"style-name"))
    style = context.styles.style(style_name,sheet=sheet,cell=location,count=count)
    # Calc pads rows to XFD with repeated Default blanks. Materializing a
    # font on every such cell can exhaust the workbook limit in 62 rows.
    # Leave explicit fills, borders, number formats and interior runs alone.
    if (style_name == "Default" and style and len(cell) == 0
            and cell.attrib.keys() == {q(T,"style-name"), q(T,"number-columns-repeated")}
            and count // context.repeats > 1 and context.col + count // context.repeats - 1 == MAX_COLS
            and style.keys() <= {"font_family", "font_size", "valign"} and style.get("valign","bottom") == "bottom"):
        report.add("style.named_style", "approximated",
                   "Repeated Default blanks at the right edge use the sheet's inherited formatting.",
                   sheet=sheet, cell=location, count=count)
        return None
    item.update(style=style,replace_style=True)
    typed(item)
    if fixed:
        context.matrices.reserve(cell, context.row, context.col, count)
    for category,severity,detail in noted: report.add(category,severity,detail,sheet=sheet,cell=location,count=count)
    return {"row":context.row,"col":context.col,**item}


def _ods_preview(request,checkpoint=lambda completed,phase:None,*,sheet_names=None,chart_parts=None,merge_budget=None,workbook_context=None):
    selected=integer(request.get("sheet_index",1),1,MAX_SHEET_INDEX,"sheet_index"); selected_mode=mode(request)
    require(request.get("timezone_policy","reject") in ("reject","utc"),"INVALID_ARGUMENT","Choose reject or utc timestamp policy")
    require(request.get("date_mode","native") == "native","INVALID_ARGUMENT","ODS import supports only date_mode='native'")
    import_geometry=sheet_names is not None
    report=["Selected sheet stored cells only; absent cells leave the destination unchanged. Explicit input types and mapped direct/inherited cell styles replace destination inputs/styles.",
            "Other sheets are omitted and code never activates. Sheet and workbook features that are not imported (merged cells, sizes, validation, comments, names, conditional formatting and others) are listed below.",
            "Percentage/currency retain numeric magnitude. Number/percentage styles with 0–15 decimal places map; explicit three-letter currency suffix styles map; other display formats are omitted. Supported dates/datetimes and sub-day time durations restore native ISO types. Formula syntax is translated canonically; formulas in the published native function tier without powers evaluate, and any other formula is kept, replaced or omitted as listed below."]
    if selected_mode=="values": report.append("Formula caches become literal values with unverified freshness; formulas without a usable cache are omitted.")
    if selected_mode=="mixed": report.append("Formulas DataHorizon can evaluate stay formulas; those it cannot become their cached values when a usable cache exists. Cache freshness cannot be verified.")
    with package(request) as archive:
        try: require(archive.read("mimetype")==MIME.encode(),"INVALID_SPREADSHEET","Package is not an ODS spreadsheet")
        except KeyError as error: raise EngineError("INVALID_SPREADSHEET","Missing ODS mimetype") from error
        checkpoint(0,"Reading ODS")
        root=read_xml(archive,"content.xml")
        require(root.tag==q(O,"document-content"),"INVALID_SPREADSHEET","Invalid ODS content")
        sheets=[s for s in root.findall(f'{q(O,"body")}/{q(O,"spreadsheet")}/{q(T,"table")}') if not external_cache_table(s.get(q(T,"name")))]
        require(0<len(sheets) and selected<=len(sheets),"INVALID_SPREADSHEET","Choose an existing ODS sheet")
        roots=([read_xml(archive,"styles.xml",max_elements=1_000_000)] if "styles.xml" in archive.namelist() else [])+[root]
        conversions=ConversionReport()
        styles=OdsStyles(roots,conversions)
        from .ods_features import LayoutStyles, OdsSheetFeatures, OdsWorkbookFeatures, _repeats, mapped_styles, read_view_settings, report_unreadable_settings, scan_content, scan_table
        from .xlsx_tables import visible_names_for_sheet
        from .ods_tables import populate_ods_table_headers
        layout=LayoutStyles()
        for part in roots:
            for item in part.iter(q(Y,"style")): layout.add(item)
        workbook_features=OdsWorkbookFeatures(); scan_content(root,workbook_features)
        # Workbook features are reported once: here for a selection, by prepare_workbook for a whole workbook.
        from .xlsx_stream import _check_declaration
        def read_settings(archive,name):
            # As the streaming reader reads it: only UTF-8 declarations, so both readers agree on what is unreadable.
            with archive.open(name) as stream: _check_declaration(stream.read(65536))
            return read_xml(archive,name)
        panes_detail,settings_colors,readable=read_view_settings(archive,read_settings)
        panes={name:info[0] for name,info in panes_detail.items()}
        report.append("ISO shorthand normalizes to native seconds; explicit timezone_policy=utc normalizes offset timestamps to UTC civil values and omits the original offset.")
        scope=list(report)
        edits=[]; row=1; processed=0; staged_bytes=0
        shift=(integer(request.get("row",1),1,1048576,"row")-1,integer(request.get("col",1),1,16384,"col")-1)
        sheet_label=sheets[selected-1].get(q(T,"name"),"")
        names=sheet_names if sheet_names is not None else [s.get(q(T,"name"),"") for s in sheets]
        position=names.index(sheet_label) if sheet_names is not None else selected-1
        vis_names=visible_names_for_sheet(workbook_context.get("defined_names"),position) if workbook_context is not None else None
        table_map=workbook_context.get("table_map") if workbook_context is not None else None
        sheet_tables_list=[dict(t) for t in workbook_context.get("tables_by_pos",{}).get(position,())] if workbook_context is not None else []
        header_rows_needed={t["r1"] for t in sheet_tables_list if t.get("header_row",True)}
        header_cols_by_row={}
        for _t in sheet_tables_list:
            if _t.get("header_row",True):
                header_cols_by_row.setdefault(_t["r1"],[]).append((_t["c1"],_t["c2"]))
        header_cells={}
        vis_report=ConversionReport()
        table_style=sheets[selected-1].get(q(T,"style-name"))
        tab_color=layout.tab_colors.get(table_style) or settings_colors.get(sheet_label)
        tab_color_state="resolved" if tab_color is not None else ("invalid" if table_style in layout.invalid_tab_colors else None)
        geom_collector=None
        if import_geometry:
            from .ods_validations import OdsRules
            from .ods_conditional import Reader
            conditional = Reader(styles,sheet_label,conversions,merge_budget)
            rules = OdsRules(workbook_context["validations"], sheet_label, conversions, merge_budget)
            from .geometry_interchange import OdsSheetGeometryCollector, resolve_workbook_visibilities
            raw_states=["hidden" if s.get(q(T,"style-name")) in layout.hidden_tables else "visible" for s in sheets]
            visibilities=resolve_workbook_visibilities(names,raw_states,vis_report if position==0 else ConversionReport())
            geom_collector=OdsSheetGeometryCollector(sheet_label,layout,panes_detail.get(sheet_label),conversions,
                                                     merge_budget=merge_budget,visibility=visibilities[position],tab_color=tab_color,cell_styles=styles)
            def cols_iter(parent):
                for item in parent:
                    if item.tag==q(T,"table-column"): yield item
                    elif item.tag in (q(T,"table-column-group"),q(T,"table-header-columns"),q(T,"table-columns")): yield from cols_iter(item)
            for col_el in cols_iter(sheets[selected-1]):
                geom_collector.column(col_el.get(q(T,"style-name")),col_el.get(q(T,"visibility")),_repeats(col_el,"number-columns-repeated"),
                                      col_el.get(q(T,"default-cell-style-name")))
        from . import attachments as att_mod
        from .ods_attachments import extract_ods_cell_attachments
        att_cap=MAX_CELLS if sheet_names is None else att_mod.MAX_ATTACHMENTS_PER_SHEET
        sheet_attachments=[]; had_rich_in_comment=False; att_over_cap=0
        context=OdsCellContext(mode=selected_mode,styles=styles,sheet_names=sheet_names,sheet=sheet_label,report=conversions,
                               timezone_policy=request.get("timezone_policy","reject"),shift=shift,
                               defined_names=vis_names,sheet_tables=table_map)
        if import_geometry and selected_mode != "values":
            context.matrices = MatrixRanges(merge_budget)
        def rows(parent):
            for item in parent:
                if item.tag==q(T,"table-row"): yield item
                elif item.tag in (q(T,"table-row-group"),q(T,"table-header-rows"),q(T,"table-rows")): yield from rows(item)
        for record in rows(sheets[selected-1]):
            row_count=repeat(record,"number-rows-repeated",1048576)
            context.repeats = row_count
            if geom_collector is not None:
                geom_collector.row(row,row_count,record.get(q(T,"style-name")),record.get(q(T,"visibility")),
                                   record.get(q(T,"default-cell-style-name")))
            col=1; template=[]; att_template=[]
            for cell in record:
                if cell.tag not in (q(T,"table-cell"),q(T,"covered-table-cell")): continue
                count=repeat(cell,"number-columns-repeated",16384)
                if import_geometry:
                    rules.span(cell, row, col, row_count, count)
                    conditional.span(cell,row,col,row_count,count)
                processed+=1; checkpoint(processed,"Reading ODS cells")
                if geom_collector is not None and cell.tag==q(T,"table-cell"):
                    rs=_repeats(cell,"number-rows-spanned"); cs=_repeats(cell,"number-columns-spanned")
                    if rs>1 or cs>1:
                        geom_collector.merge_repeated(row,col,row_count,count,rs,cs)
                has_annotation=cell.tag==q(T,"table-cell") and cell.find(q(O,"annotation")) is not None
                meaningful=(cell.get(q(O,"value-type")) is not None or cell.get(q(T,"formula")) is not None
                            or cell.get(q(T,"style-name")) is not None or bool(cell.findall(q(X,"p"))))
                if cell.tag==q(T,"table-cell") and (meaningful or has_annotation):
                    require(row+row_count-1<=1048576,"LIMIT","ODS rows exceed the native grid")
                    require(col+count-1<=16384,"LIMIT","ODS columns exceed the native grid")
                edit=None
                if cell.tag==q(T,"table-cell") and meaningful:
                    context.row,context.col,context.count=row,col,row_count*count
                    edit=convert_ods_cell(cell,context=context)
                    if edit is not None and not (edit["kind"]=="auto" and edit["source"]=="" and not edit["style"]):
                        require(len(edits)+row_count*(len(template)+count)<=MAX_CELLS,"LIMIT","Repeated stored cells exceed 10,000")
                        staged_bytes+=row_count*count*(len(encoded(edit).encode())+40)
                        require(staged_bytes<=3*1024*1024,"READ_LIMIT","Repeated ODS input payload exceeds 3 MiB")
                        template.extend({**edit,"col":col+offset} for offset in range(count))
                        if header_rows_needed and any(row<=hr<row+row_count for hr in header_rows_needed):
                            from .sheet_tables import MAX_COLUMN_NAME_CHARS
                            src_text=str(edit.get("source",""))
                            if len(src_text)<=MAX_COLUMN_NAME_CHARS:
                                for hr in header_rows_needed:
                                    if row<=hr<row+row_count:
                                        spans=header_cols_by_row.get(hr,())
                                        for offset in range(count):
                                            c_idx=col+offset
                                            if any(c1<=c_idx<=c2 for c1,c2 in spans):
                                                header_cells[(hr,c_idx)]=src_text
                if cell.tag==q(T,"table-cell") and (meaningful or has_annotation):
                    is_text=bool(edit is not None and edit["kind"]=="text")
                    cell_atts,rich_cm=extract_ods_cell_attachments(
                        cell,styles,
                        plain_text=edit["source"] if is_text else None,
                        is_text_cell=is_text,
                        report=conversions,sheet=sheet_label,cell_addr=address(row,col),count=row_count*count,
                    )
                    if rich_cm: had_rich_in_comment=True
                    if cell_atts:
                        att_template.append((col,count,cell_atts))
                col+=count
            for offset in range(row_count if template else 0): edits.extend({**item,"row":row+offset} for item in template)
            if att_template:
                att_items=[]
                total_per_row=0
                for c_start,c_cnt,cell_atts in att_template:
                    kinds=[(ak,cell_atts[ak],len(encoded(cell_atts[ak]).encode("utf-8"))+48)
                           for ak in ("comment","hyperlink","rich_text") if ak in cell_atts]
                    if kinds:
                        att_items.append((c_start,c_cnt,kinds))
                        total_per_row+=c_cnt*len(kinds)
                total_in_row_run=row_count*total_per_row
                if len(sheet_attachments)>=att_cap or staged_bytes>=3*1024*1024:
                    att_over_cap+=total_in_row_run
                else:
                    emitted=0; exhausted=False
                    for r_off in range(row_count):
                        rr=row+r_off
                        for c_start,c_cnt,kinds in att_items:
                            for c_off in range(c_cnt):
                                cc=c_start+c_off
                                for akind,payload,item_bytes in kinds:
                                    if len(sheet_attachments)>=att_cap or staged_bytes+item_bytes>3*1024*1024:
                                        exhausted=True; break
                                    sheet_attachments.append({"row":rr,"col":cc,"kind":akind,"payload":payload})
                                    staged_bytes+=item_bytes; emitted+=1
                                if exhausted: break
                            if exhausted: break
                        if exhausted: break
                    if exhausted:
                        att_over_cap+=total_in_row_run-emitted
            row+=row_count
        if had_rich_in_comment:
            conversions.add("sheet.comment","approximated","rich_text_in_comments",sheet=sheet_label)
        if att_over_cap:
            conversions.add("sheet.attachment","omitted","Attachments exceed the per-sheet limit",sheet=sheet_label,count=att_over_cap)
        sheet_attachments.sort(key=lambda a:(a["row"],a["col"],a["kind"]))
        # A whole-workbook preparation carries the sheet's charts, read by the streaming reader's rules, against the
        # shared allowance and workbook limit. A selection reads this sheet's charts alone, then rebases and shifts them.
        # The frames are read before the sheet's features are scanned: a frame that is a chart is not a drawing left out.
        from .interchange import _apply_cells, fit_charts, selection_charts
        from .ods_charts import SheetFrames, sizes_declared, table_frames
        if chart_parts is None: chart_parts=selection_charts(names,position,shift,sheet_label,checkpoint)
        frames=SheetFrames(archive,position,sheet_label,chart_parts,conversions)
        for frame,cell,grouped in table_frames(sheets[selected-1]): frames.frame(frame,cell,grouped)
        def workbook_wide():
            # Read once the charts are: an object read as a chart is not an embedded object left out.
            wide=ConversionReport(); workbook_features.report(wide,layout,archive.namelist(),chart_parts.objects,import_geometry=import_geometry); report_unreadable_settings(wide,readable)
            wide.merge(vis_report)
            return wide
        if sheet_names is None: conversions.merge(workbook_wide())
        sheet_features=OdsSheetFeatures(layout,mapped_styles(styles.styles),panes.get(sheet_label),frames.charts,
                                        import_geometry=import_geometry,tab_color_state=tab_color_state,import_attachments=True)
        scan_table(sheets[selected-1],sheet_features)
        extra_feats=[]
        if import_geometry and workbook_context is not None:
            om_af=workbook_context.get("omitted_af_by_pos",{}).get(position,0)
            om_tbl=workbook_context.get("omitted_tbl_by_pos",{}).get(position,0)
            if om_af: extra_feats.append(("auto_filter",om_af))
            if om_tbl: extra_feats.append(("excel_tables",om_tbl))
        else:
            extra_feats=workbook_features.sheet_extra(sheet_label)
        geom=geom_collector.finish() if geom_collector is not None else {}
        if context.matrices is not None:
            context.matrices.finish(geom)
        if import_geometry:
            rules.finish(geom)
            for group in sheets[selected-1].iter(q(CALCEXT_NS,"conditional-format")):
                conditional.group(group)
            conditional.finish(geom,sheet_features)
        sheet_features.report(conversions,sheet_label,extra_feats)
        if import_geometry and workbook_context is not None:
            if sheet_tables_list:
                populate_ods_table_headers(sheet_tables_list,header_cells)
                geom["sheet_tables"]=sheet_tables_list
            af=workbook_context.get("af_by_pos",{}).get(position)
            if af is not None:
                geom["auto_filter"]=af
        records=[record for draft in frames.finish(sizes_declared(sheet_features)) if (record:=chart_parts.collector.add(draft,names,conversions)) is not None]
        lines=list(report)
        def build(charts):
            # The report is read after the charts are fitted, so it names each chart left out for room.
            built={"cells":edits,"stored_cells":len(edits),"can_import":bool(edits) or bool(sheet_attachments),"issues":[],"sheet":sheet_label,
                   "sheets":[s.get(q(T,"name"),"") for s in sheets],"report":lines+conversions.lines(),"scope_lines":scope,
                   "report_entries":conversions.entries(),"totals":conversions.totals()}
            if sheet_names is None:
                built["charts"]=charts
                if sheet_attachments:
                    built["attachments"]=sheet_attachments
            return built
        # A selection's records are already rebased to sheet 0, the selected sheet.
        result=fit_charts(build,records,[sheet_label],conversions,_apply_cells(edits,request)) if sheet_names is None else build(records)
        if result["can_import"]:
            dest_r=integer(request.get("row",1),1,1048576,"row")
            dest_c=integer(request.get("col",1),1,16384,"col")
            result["cells"]=import_edits(result,dest_r,dest_c)
            if sheet_names is None and result.get("attachments"):
                result["attachments"]=import_attachments(result["attachments"],dest_r,dest_c)
        require(len(encoded(result).encode())<=4*1024*1024,"READ_LIMIT","ODS preview exceeds 4 MiB")
        if sheet_names is not None:
            result["_conversions"]=conversions; result["_workbook"]=workbook_wide; result["_charts"]=records; result["_geometry"]=geom
            result["_attachments"]=sheet_attachments
        return result


MODERN_FUNCTIONS=NATIVE_TO_ODS
WHOLE_FORMULA_LINE="OpenFormula uses named sheet references and caches current results when available. Moving a formula between sheets can change its meaning."
TEMPORAL_EXPORT_LINE="Native dates/datetimes use ISO office:date-value; times use nonnegative sub-day office:time-value durations. Date/time formats map to invariant calendar styles; default temporal displays become ISO styles. Unsupported durations/offsets reject import. Target volatile clocks and serial-date arithmetic/type coercions can differ; choose values to freeze native results."
MODERN_FUNCTIONS_LINE="Known modern functions use COM.MICROSOFT extension identifiers; target support is required. Choose values for other targets."
MAX_EXPORT_STYLES=64_000


def uses_modern_function(source):
    """Whether exporting this formula source writes a COM.MICROSOFT extension identifier."""
    return map_formula_functions(source,MODERN_FUNCTIONS)!=source


def export_lines(head,catalog,modern_functions,charts=(),*,include_names=True):
    """The fixed report lines of an ODS export after its scope lines `head`, with its chart lines `charts`; the
    conversion report's lines follow them."""
    report=list(head)
    if catalog.get('native_omissions'):report.append('Native relational objects omitted from this sheet export: '+', '.join(catalog['native_omissions']))
    report.extend(native_only_report(catalog,charts,include_names=include_names))
    report.append(TEMPORAL_EXPORT_LINE)
    if modern_functions:report.append(MODERN_FUNCTIONS_LINE)
    return report


class OdsStyleTable:
    """The automatic styles of an ODS export, written into `automatic` as native styles are first named.

    Both ODS exporters name every cell style through one table, so the same cells in the same order get the
    same style names and data styles. More than MAX_EXPORT_STYLES distinct styles is LIMIT."""
    def __init__(self,automatic):
        self.conditional_names = set()
        self.automatic=automatic; self.ids={}; self.numeric={}; self.custom_formats={}; self.gradients={}; self.gradient_elements=[]
        number=node(automatic,q(N,"number-style"),**{q(Y,"name"):"N2"}); node(number,q(N,"number"),**{q(N,"decimal-places"):"2",q(N,"min-integer-digits"):"1"})
        textstyle=node(automatic,q(N,"text-style"),**{q(Y,"name"):"NT"}); node(textstyle,q(N,"text-content"))
        percentage=node(automatic,q(N,"percentage-style"),**{q(Y,"name"):"NP"})
        node(percentage,q(N,"number"),**{q(N,"decimal-places"):"2",q(N,"min-integer-digits"):"1"}); node(percentage,q(N,"text"),"%")

    @property
    def has_gradients(self):
        return bool(self.gradients)

    def common_styles(self):
        """Move conditional targets to styles.xml once all sheets have been written.

        Calc resolves apply-style-name only against named styles. Keep one definition
        even where ordinary cells use that same style. Number formats can refer to
        other formats through style:map, so move the whole set if needed.
        """
        if not self.conditional_names:
            return self.gradient_elements
        targets = [item for item in self.automatic if item.get(q(Y, "family")) == "table-cell"
                   and item.get(q(Y, "name")) in self.conditional_names]
        formats = []
        if any(q(Y, "data-style-name") in item.attrib for item in targets):
            formats = [item for item in self.automatic if item.tag in DATA_STYLE_TAGS]
        moved = set(targets + formats)
        self.automatic[:] = [item for item in self.automatic if item not in moved]
        return self.gradient_elements + formats + targets

    def name(self,style,*,report=None):
        """The style:name of native `style`, adding its definition on first use."""
        key=encoded(style)
        if key in self.ids: return self.ids[key]
        automatic,style_ids,numeric_ids=self.automatic,self.ids,self.numeric
        require(len(style_ids)<MAX_EXPORT_STYLES,"LIMIT",f"ODS export exceeds {MAX_EXPORT_STYLES:,} styles")
        name="S"+str(len(style_ids)); style_ids[key]=name
        attrs={q(Y,"name"):name,q(Y,"family"):"table-cell"}
        temporal_mode=style.get("format")
        if temporal_mode in TEMPORAL_PARTS:
            data_name="DT"+str(len(style_ids));fmt=node(automatic,q(N,"time-style" if temporal_mode=="time24" else "date-style"),**{q(Y,"name"):data_name})
            for part in TEMPORAL_PARTS[temporal_mode]:
                if part in ("-","/",":"," "):node(fmt,q(N,"text"),part)
                else:node(fmt,q(N,part),**{q(N,"style"):"long"})
            attrs[q(Y,"data-style-name")]=data_name
        if style.get("format") == "custom":
            nf_code = style["number_format"]
            if nf_code not in self.custom_formats:
                data_name = "NC" + str(len(self.custom_formats))
                self.custom_formats[nf_code] = write_ods_custom_data_style(automatic, data_name, nf_code, report=report)
            if self.custom_formats[nf_code] is not None:
                attrs[q(Y, "data-style-name")] = self.custom_formats[nf_code]
        if style.get("format") in ("fixed2","text","percent2"): attrs[q(Y,"data-style-name")]={"fixed2":"N2","text":"NT","percent2":"NP"}[style["format"]]
        spec=numeric_spec(style)
        if spec:
            if spec not in numeric_ids:
                mode_name,places,grouped,currency=spec; data_name="NF"+str(len(numeric_ids));numeric_ids[spec]=data_name
                fmt=node(automatic,q(N,"percentage-style" if mode_name=="percent" else "currency-style" if mode_name=="currency" else "number-style"),**{q(Y,"name"):data_name})
                node(fmt,q(N,"number"),**{q(N,"decimal-places"):str(places),q(N,"min-integer-digits"):"1",q(N,"grouping"):str(grouped).lower()})
                if mode_name=="percent": node(fmt,q(N,"text"),"%")
                elif currency: node(fmt,q(N,"text")," ");node(fmt,q(N,"currency-symbol"),currency)
            attrs[q(Y,"data-style-name")]=numeric_ids[spec]
        out=node(automatic,q(Y,"style"),**attrs)
        text={}; props={}; paragraph={}
        if "font_family" in style:text[q(F,"font-family")]=style["font_family"]
        if "font_size" in style:text[q(F,"font-size")]=str(style["font_size"])+"pt"
        if "text_color" in style:text[q(F,"color")]=style["text_color"]
        if style.get("bold"): text[q(F,"font-weight")]="bold"
        if style.get("italic"): text[q(F,"font-style")]="italic"
        if style.get("strike"): text[q(Y,"text-line-through-style")]="solid"
        if style.get("underline") in ("single","double"):
            text[q(Y,"text-underline-style")]="solid"
            text[q(Y,"text-underline-type")]=style["underline"]
        if style.get("vert_align") in ("superscript","subscript"):
            text[q(Y,"text-position")]="super 58%" if style["vert_align"]=="superscript" else "sub 58%"
        if "align" in style:
            a=style["align"]
            if a in ("left","center","right","justify"):
                paragraph[q(F,"text-align")]=a
            else:
                paragraph[q(F,"text-align")]={"center_across":"center","distributed":"justify","fill":"left"}[a]
                if report is not None:
                    report.add("style.alignment","approximated",f"ODS approximates horizontal alignment '{a}'.")
        if style.get("indent",0)>0:
            paragraph[q(F,"margin-left")]=f"{style['indent']*10}pt"
        if "valign" in style:
            props[q(Y,"vertical-align")]=style["valign"]
        if style.get("wrap"): props[q(F,"wrap-option")]="wrap"
        if style.get("shrink_to_fit"): props[q(Y,"shrink-to-fit")]="true"
        if style.get("vertical_text"):
            props[q(Y,"direction")]="ttb"
        elif style.get("rotation",0)!=0:
            rot=style["rotation"]
            props[q(Y,"rotation-angle")]=str(rot if rot>0 else 360+rot)
        if "background" in style:
            props[q(F,"background-color")]=style["background"]
        elif "fill" in style:
            f=style["fill"]
            if f.get("type")=="pattern":
                if report is not None:
                    report.add("style.fill","omitted","ODS does not support Excel pattern hatch fills; pattern fill is omitted.")
            elif f.get("type")=="gradient":
                stops=f["stops"]
                if len(stops)>2 and report is not None:
                    report.add("style.fill","approximated","ODS gradients support two color stops; first and last stops are written.")
                gtype="linear" if f["gradient_type"]=="linear" else "radial"
                ang_val=f.get("degree",0) if gtype=="linear" else 0
                ang=f"{ang_val}deg"
                gkey=(gtype,ang,stops[0]["color"].lower(),stops[-1]["color"].lower())
                gname=self.gradients.get(gkey)
                if gname is None:
                    gname=f"G{len(self.gradients)}"
                    self.gradients[gkey]=gname
                    self.gradient_elements.append(ET.Element(q(DRAW_NS,"gradient"),{
                        q(DRAW_NS,"name"):gname,q(DRAW_NS,"style"):gtype,
                        q(DRAW_NS,"start-color"):stops[0]["color"].lower(),
                        q(DRAW_NS,"end-color"):stops[-1]["color"].lower(),
                        q(DRAW_NS,"angle"):ang,
                    }))
                props[q(DRAW_NS,"fill")]="gradient"
                props[q(DRAW_NS,"fill-gradient-name")]=gname
        edge_colors=border_edge_colors(style)
        if "border" in style or any("border_"+side in style for side in SIDES):
            for side,value in border_edges(style).items():
                ods_val,approx=ods_border_value(value,edge_colors[side])
                props[q(F,"border-"+side)]=ods_val
                if approx and report is not None:
                    report.add("style.border","approximated",f"ODS approximates border style '{value}'.")
        diags=diagonal_edges(style)
        for side,attr_name in (("diagonal_down","diagonal-tl-br"),("diagonal_up","diagonal-bl-tr")):
            if diags[side]!="none":
                ods_val,approx=ods_border_value(diags[side],edge_colors[side])
                props[q(Y,attr_name)]=ods_val
                if approx and report is not None:
                    report.add("style.border","approximated",f"ODS approximates diagonal border style '{diags[side]}'.")
        if props: node(out,q(Y,"table-cell-properties"),**props)
        if paragraph: node(out,q(Y,"paragraph-properties"),**paragraph)
        if text: node(out,q(Y,"text-properties"),**text)
        return name


# Whole-workbook ODS export writes a formula native_to_ods cannot translate as its value, or as an empty cell: an
# XLSX-dialect source is not OpenFormula. A translated formula without a current value is written without a cache.
UNTRANSLATED_FORMULA="formula.unsupported_syntax"
UNTRANSLATED_DETAIL_VALUE="formula not representable in OpenFormula; its current value is written instead"
UNTRANSLATED_DETAIL_EMPTY="formula not representable in OpenFormula and without an error-free current value; the cell is written empty"
CACHE_CATEGORY="formula.cache_omitted"
CACHE_DETAIL="result not evaluated; written without a cached value, so the target must recalculate it"
CACHE_ERROR_DETAIL="no error-free current result; written without a cached value, so the target must recalculate it"


class MatrixWriter:
    def __init__(self, ranges, bounds=None):
        from .fixed_arrays import export_ranges
        self.pending = {(r, c): (b-r+1, d-c+1) for r, c, b, d in export_ranges(ranges, bounds)}
        self.origins = {address(r, c) for r, c in self.pending}

    def stamp(self, element, cell):
        span = self.pending.pop((cell["row"], cell["col"]), None)
        if span is None:
            return
        require(q(T, "formula") in element.attrib, "FIXED_ARRAY_EXPORT",
                "ODS cannot preserve this fixed formula. Export values or keep the native file", 409)
        element.set(q(T, MATRIX_ROWS), str(span[0]))
        element.set(q(T, MATRIX_COLS), str(span[1]))

    def finish(self):
        require(not self.pending, "FIXED_ARRAY_EXPORT", "Fixed array anchor missing from export", 409)


def export_ods_cell(cell,style_name,*,sheet,mode,report,whole,bounds=None,names=None,caches=True,defined_names=None,sheet_tables=None,text_styles=None,flags=None,matrices=None):
    """The table:table-cell element of one native cell with style `style_name`, and how many whitespace elements
    its text holds. Both ODS exporters write exactly this element.

    `whole` is whole-workbook scope, where `names` are the exported sheet names; a selection checks references against
    `bounds`. With caches, every cell needs a current value, which a formula carries as its cached result; without,
    a formula is written with no cached value (its result was not evaluated). At whole-workbook scope a formula that
    does not translate to OpenFormula is written as its current value, or empty without one (UNTRANSLATED_FORMULA),
    and a translated formula without a current value is written without a cache (CACHE_CATEGORY)."""
    out=ET.Element(q(T,"table-cell"),{q(T,"style-name"):style_name} if style_name is not None else {}); text_nodes=0
    hyperlink=cell.get("hyperlink")
    comment=cell.get("comment")
    rich_text=cell.get("rich_text") if cell.get("kind")=="text" else None
    if comment is not None:
        from .ods_attachments import append_ods_annotation
        if append_ods_annotation(out,comment,report=report,sheet=sheet,cell_addr=address(cell["row"],cell["col"])):
            if flags is not None: flags["dc"]=True
    matrix_cache = caches and matrices and cell.get("spill_origin") in matrices.origins
    if matrix_cache and cell.get("calculation") != "current":
        report.add(CACHE_CATEGORY, "approximated", CACHE_ERROR_DETAIL, sheet=sheet, cell=address(cell["row"],cell["col"]))
        matrix_cache = False
    if cell.get("kind")=="blank" or (cell.get("kind")=="spilled" and mode=="formulas" and not matrix_cache):
        if hyperlink is not None:
            from .ods_attachments import build_ods_text_paragraph
            p_el,ws,used_xlink=build_ods_text_paragraph("",hyperlink=hyperlink)
            out.append(p_el); text_nodes+=ws
            if used_xlink and flags is not None: flags["xlink"]=True
        return out,text_nodes
    if cell["kind"]=="error":
        out.set(q(O,"value-type"),"string")
        out.set(q(CALCEXT_NS,"value-type"),"error")
        if hyperlink is not None:
            from .ods_attachments import build_ods_text_paragraph
            p_el,ws,used_xlink=build_ods_text_paragraph(cell["source"],hyperlink=hyperlink)
            out.append(p_el); text_nodes+=ws
            if used_xlink and flags is not None: flags["xlink"]=True
        else:
            node(out,q(X,"p"),cell["source"])
        return out,text_nodes
    value=cell.get("value")
    current=cell.get("calculation")=="current"
    if cell["kind"]=="unmaintained" and mode=="formulas":
        # No cache: its value is the #REF! error, which ODS has no typed cell value for.
        out.set(q(T,"formula"),"of:"+unmaintained_formula(cell,sheet,report,whole))
    elif cell["kind"]=="formula" and mode=="formulas":
        try:
            formula=native_to_ods(
                cell["source"],None if whole else bounds,names if whole else None,
                defined_names=defined_names,sheet_tables=sheet_tables,
                current_sheet=sheet,current_cell=(cell["row"],cell["col"]),report=report,
            )
        except EngineError:
            if not whole: raise
            formula=None
        where={"sheet":sheet,"cell":address(cell["row"],cell["col"])}
        if formula is None:
            if caches and current: report.add(UNTRANSLATED_FORMULA,"converted",UNTRANSLATED_DETAIL_VALUE,**where)
            else:
                report.add(UNTRANSLATED_FORMULA,"omitted",UNTRANSLATED_DETAIL_EMPTY,**where)
                value=None
        else:
            out.set(q(T,"formula"),formula)
            if caches and not current:
                require(whole,"CALCULATION_ERROR","ODS export requires error-free current values")
                report.add(CACHE_CATEGORY,"approximated",CACHE_ERROR_DETAIL,**where)
                value=None
    else:
        require(current,"CALCULATION_ERROR","ODS export requires error-free current values")
    temporal_kind=cell.get("value_kind",cell.get("kind"))
    wrote_paragraph=False
    if isinstance(value,Temporal) or temporal_kind in ("date","time","datetime"):
        value=Temporal(str(value),value.kind if isinstance(value,Temporal) else temporal_kind)
        clock=value.kind=="time"
        out.set(q(O,"value-type"),"time" if clock else "date");out.set(q(O,"time-value") if clock else q(O,"date-value"),to_duration(value) if clock else str(value))
    elif type(value) is bool: out.set(q(O,"value-type"),"boolean"); out.set(q(O,"boolean-value"),str(value).lower())
    elif type(value) in (float,int):
        spec=numeric_spec(cell.get("style",{}));mode_name=spec[0] if spec else "number"
        out.set(q(O,"value-type"),{"percent":"percentage","currency":"currency"}.get(mode_name,"float"));out.set(q(O,"value"),str(value))
        if mode_name=="currency":out.set(q(O,"currency"),spec[3])
    elif value is not None:
        require(not any((ord(c)<32 and c not in "\t\n\r") or ord(c) in (65534,65535) for c in value),"UNSUPPORTED_CELL","ODS cannot represent this cell's XML control characters")
        out.set(q(O,"value-type"),"string"); out.set(q(O,"string-value"),value)
        if q(T, "formula") in out.attrib and value in ODS_ERRORS:
            # An unmarked cache with this spelling is ambiguous in older ODS files.
            out.set(q(CALCEXT_NS, "value-type"), "string")
        if rich_text is not None or hyperlink is not None:
            from .ods_attachments import build_ods_text_paragraph
            p_el,ws,used_xlink=build_ods_text_paragraph(value,rich_text=rich_text,hyperlink=hyperlink,text_styles=text_styles)
            if hyperlink is not None:
                # Calc takes office:string-value in preference to the link.
                # Use just the paragraph when its label is lossless. Never
                # remove a formula cache or trade label text for a link.
                if q(T, "formula") in out.attrib:
                    report.add("sheet.hyperlink", "approximated",
                               "Calc may show the saved formula result without its link.",
                               sheet=sheet, cell=address(cell["row"],cell["col"]))
                elif not len(p_el[0]) and (p_el[0].text or "") == value:
                    del out.attrib[q(O, "string-value")]
                else:
                    report.add("sheet.hyperlink", "approximated",
                               "Calc may show this formatted or whitespace-sensitive label as plain text without a link.",
                               sheet=sheet, cell=address(cell["row"],cell["col"]))
            out.append(p_el); text_nodes+=ws
            if used_xlink and flags is not None: flags["xlink"]=True
        else:
            paragraph=node(out,q(X,"p"))
            # Explicit whitespace elements preserve presentation as well as the typed value.
            for segment in re.split(r"([ \t\r\n]+)",value):
                if not segment: continue
                if segment[0] in " \t\r\n":
                    for run in re.findall(r" +|[^ ]",segment):
                        text_nodes+=1
                        if run[0]==" ": node(paragraph,q(X,"s"),**{q(X,"c"):str(len(run))})
                        elif run=="\t": node(paragraph,q(X,"tab"))
                        else: node(paragraph,q(X,"line-break"))
                else:
                    if len(paragraph): paragraph[-1].tail=(paragraph[-1].tail or "")+segment
                    else: paragraph.text=(paragraph.text or "")+segment
        wrote_paragraph=True
    if hyperlink is not None and not wrote_paragraph:
        from .ods_attachments import build_ods_text_paragraph
        label=hyperlink.get("display") if hyperlink.get("display") else (str(value) if value is not None else "")
        p_el,ws,used_xlink=build_ods_text_paragraph(label,hyperlink=hyperlink)
        out.append(p_el); text_nodes+=ws
        if used_xlink and flags is not None: flags["xlink"]=True
    return out,text_nodes


def package_parts(extra=(),manifest=(),*,common_styles=()):
    """The styles and manifest parts of an ODS export, after its mimetype and content.xml, then the `extra` (path,
    element) parts, whose manifest entries `manifest` lists as (full path, media type)."""
    styles=ET.Element(q(O,"document-styles"),{q(O,"version"):"1.3"}); styles_el=node(styles,q(O,"styles"))
    styles_el.extend(common_styles)
    listing=ET.Element(q(M,"manifest"),{q(M,"version"):"1.3"})
    for name,mime in (("/",MIME),("content.xml","text/xml"),("styles.xml","text/xml"),*manifest):
        node(listing,q(M,"file-entry"),**{q(M,"full-path"):name,q(M,"media-type"):mime})
    return [("styles.xml",styles),("META-INF/manifest.xml",listing),*extra]


def ods_export(snapshot,request):
    selected_mode=mode(request)
    require(selected_mode!="mixed","INVALID_ARGUMENT","mode mixed applies to import; export formulas or values")
    require(request.get("timezone_policy","reject") in ("reject","utc"),"INVALID_ARGUMENT","Choose reject or utc timestamp policy")
    whole="sheets" in snapshot
    snapshots=export_temporal_styles(snapshot["sheets"] if whole else [{**snapshot,"name":"Sheet1"}])
    names=validate_sheet_names([s["name"] for s in snapshots])
    if selected_mode=="values": blocked_values(snapshots,whole)
    head=spreadsheet_export_scope(whole, selected_mode, WHOLE_FORMULA_LINE if whole else
                                  "Supported cell formulas translate to OpenFormula with current results as cached values.")
    from .export_charts import fit, snapshot_charts
    from .ods_charts import chart_document
    found=ConversionReport()
    if snapshot.get("omitted_conditional_formats"):
        found.add("sheet.feature", "omitted", "conditional_formatting", sheet=snapshot["conditional_sheet"],
                  count=snapshot["omitted_conditional_formats"])
    if snapshot.get("omitted_validations"):
        found.add("sheet.feature", "omitted", "data_validation", sheet=snapshot["validation_sheet"],
                  count=snapshot["omitted_validations"])
    built,left_out=snapshot_charts(snapshot,chart_document,found)
    # Charts are written only as far as the file and its response stay within the size limits the cells are held to.
    return fit(built,lambda kept:_ods_file(snapshot,snapshots,names,selected_mode,whole,head,found,left_out,built,kept))


def _ods_file(snapshot,snapshots,names,selected_mode,whole,head,found,left_out,built,kept):
    """The export result holding the built charts `kept`; the other charts of `built` are reported as left out for size."""
    from .export_charts import lines as chart_lines, oversize, package as package_charts
    from .ods_charts import package as chart_package
    from .ods_features import DRAW, SVG, XLINK
    from .ods_tables import ods_database_ranges_element, ods_named_expressions_element
    conversions=ConversionReport(); conversions.merge(found)
    left_out+=oversize(built[len(kept):],conversions)
    (objects,entries,frames),written=package_charts(kept,chart_package,([],[],{}),conversions)
    left_out+=len(kept)-len(written)
    from .name_export import export_names
    defined_names=export_names(snapshot.get("defined_names"), names, conversions, "ods") if whole else []
    sheet_tables_map=snapshot.get("sheet_tables") or {} if whole else {}
    auto_filters_map=snapshot.get("auto_filters") or {} if whole else {}
    table_admission_map={fold_name(t["name"]):{**t,"sheet":sname} for sname,tbls in sheet_tables_map.items() for t in tbls} if whole else None
    wb_defined_set={fold_name(d["name"]) for d in defined_names if d.get("scope_sheet") is None}
    scoped_defined_map={}
    for d in defined_names:
        sc=d.get("scope_sheet")
        if sc is not None: scoped_defined_map.setdefault(fold_name(sc),set()).add(fold_name(d["name"]))
    report=export_lines(head,snapshot,selected_mode=="formulas" and any(uses_modern_function(c["source"]) for sheet in snapshots for c in sheet["cells"] if c["kind"]=="formula"),
                        chart_lines(len(written),left_out),include_names=not whole)
    from .geometry_interchange import (OdsLayoutStyles, OdsMergeTracker, OdsRowMetaHelper,
                                       ods_column_elements, ods_row_attrs, ods_settings_element)
    from .ods_attachments import OdsTextStyleTable
    # The chart frames carry prefixed names without declarations; the document declares their namespaces.
    root=ET.Element(q(O,"document-content"),{q(O,"version"):"1.3","xmlns:of":OF,**({"xmlns:draw":DRAW,"xmlns:svg":SVG,"xmlns:xlink":XLINK} if frames else {})})
    automatic=node(root,q(O,"automatic-styles"))
    style_table=OdsStyleTable(automatic)
    text_styles=OdsTextStyleTable(automatic)
    layout_styles=OdsLayoutStyles(automatic)
    export_flags={"xlink":False,"dc":False}
    geometries=[s.get("geometry") or {} for s in snapshots] if whole else [{} for _ in snapshots]
    body=node(root,q(O,"body")); spreadsheet=node(body,q(O,"spreadsheet")); text_nodes=0
    from .ods_validations import definitions
    defs, layouts = definitions(names, geometries, conversions,
        lambda name: wb_defined_set | scoped_defined_map.get(fold_name(name), set()), table_admission_map)
    if len(defs):
        spreadsheet.append(defs)
    for sheet,geom in zip(snapshots,geometries):
        matrices = MatrixWriter(sheet.get("fixed_arrays", ()) if selected_mode == "formulas" else (),
                                None if whole else sheet.get("range"))
        layout = layouts[sheet["name"]]
        def row_attrs(h, hidden, count, style):
            return ods_row_attrs(layout_styles, h, hidden, count, row_style=style, cell_styles=style_table, report=conversions)
        vis_names=(wb_defined_set | scoped_defined_map.get(fold_name(sheet["name"]),set())) if whole else None
        props=geom.get("properties") or {}
        pres=geom.get("presentation") or {}
        t_style=layout_styles.table_style(props.get("visibility","visible"),props.get("tab_color"))
        table_attrs={q(T,"name"):sheet["name"]}
        if t_style: table_attrs[q(T,"style-name")]=t_style
        table=node(spreadsheet,q(T,"table"),**table_attrs)
        for col_el in ods_column_elements(layout_styles,pres,sheet_styles=geom.get("sheet_styles"),cell_styles=style_table,report=conversions): table.append(col_el)
        row_meta=OdsRowMetaHelper(pres,geom.get("sheet_styles"))
        style_idx=SheetStylesIndex(geom.get("sheet_styles")) if whole else None
        merge_tracker=OdsMergeTracker(geom.get("merges"))
        # A chart frame sits in its anchor cell, which may hold no stored cell (or be on a sheet without cells).
        placed={}
        for row,col,frame in frames.get(sheet["name"],()): placed.setdefault((row,col),[]).append(frame)
        stored_by_row={}
        for cell in sheet["cells"]:
            if (selected_mode=="formulas" and cell.get("kind")=="spilled" and cell.get("spill_origin") not in matrices.origins
                    and not cell.get("style") and "hyperlink" not in cell and "comment" not in cell):
                continue
            stored_by_row.setdefault(cell["row"],{})[cell["col"]]=cell
        placed_by_row={}
        for (row,col),frs in placed.items():
            placed_by_row.setdefault(row,{})[col]=frs
        data_rows=sorted(stored_by_row.keys()|placed_by_row.keys())
        data_idx=0
        previous_row=0
        while data_idx<len(data_rows) or merge_tracker.has_pending():
            next_data=data_rows[data_idx] if data_idx<len(data_rows) else None
            next_merge=merge_tracker.next_row(previous_row)
            if next_data is None and next_merge is None: break
            row=next_data if next_merge is None else (next_merge if next_data is None else min(next_data,next_merge))
            if next_data==row: data_idx+=1
            if row>previous_row+1:
                table.extend(layout.gaps(previous_row+1, row-1, row_meta, row_attrs))
            layout.select(row)
            h_px,hid,r_st=row_meta.at(row)
            row_node=node(table,q(T,"table-row"),**ods_row_attrs(layout_styles,h_px,hid,row_style=r_st,cell_styles=style_table,report=conversions))
            previous_row=row
            anchors,covered=merge_tracker.row_events(row)
            row_stored=stored_by_row.get(row,{})
            row_placed=placed_by_row.get(row,{})
            # Build ordered events on this row: covered intervals vs active cells (stored/placed/anchors).
            def _in_covered(c):
                return any(cs<=c<=ce for cs,ce in covered)
            cell_cols=sorted(c for c in (row_stored.keys()|row_placed.keys()|anchors.keys()) if not _in_covered(c))
            ci=vi=0; previous_col=0
            while ci<len(cell_cols) or vi<len(covered):
                next_c=cell_cols[ci] if ci<len(cell_cols) else None
                next_v=covered[vi][0] if vi<len(covered) else None
                if next_c is not None and (next_v is None or next_c<next_v):
                    col=next_c; ci+=1
                    row_node.extend(layout.gap(previous_col+1, col-1))
                    previous_col=col
                    cell=row_stored.get(col)
                    if cell is None: out=ET.Element(q(T,"table-cell"))
                    else:
                        raw_style=cell.get("style",{})
                        dynamic_child = (cell.get("kind")=="spilled" and selected_mode=="formulas"
                                         and cell.get("spill_origin") not in matrices.origins)
                        if (cell.get("kind")=="blank" or dynamic_child) and not raw_style:
                            sname=None
                        elif not whole:
                            sname=style_table.name(cell.get("effective_style",raw_style),report=conversions)
                        elif style_idx:
                            r_def=style_idx.row_style(row); c_def=style_idx.col_style(col)
                            if not raw_style and not (r_def and c_def):
                                sname=None if (r_def or c_def) else style_table.name({},report=conversions)
                            else:
                                eff,_=style_idx.effective(row,col,raw_style)
                                sname=style_table.name(eff,report=conversions)
                        else:
                            sname=style_table.name(raw_style,report=conversions)
                        out,whitespace=export_ods_cell(cell,sname,sheet=sheet["name"],mode=selected_mode,report=conversions,
                                                       whole=whole,bounds=sheet.get("range"),names=names,
                                                       defined_names=vis_names,sheet_tables=table_admission_map,
                                                       text_styles=text_styles,flags=export_flags,matrices=matrices)
                        matrices.stamp(out, cell)
                        text_nodes+=whitespace
                        require(text_nodes<=50000,"LIMIT","ODS text structure exceeds 50,000 whitespace nodes")
                    if col in anchors:
                        rs,cs=anchors[col]
                        if cs>1: out.set(q(T,"number-columns-spanned"),str(cs))
                        if rs>1: out.set(q(T,"number-rows-spanned"),str(rs))
                    out.extend(row_placed.get(col,()))
                    row_node.append(layout.stamp(out, col))
                else:
                    cs,ce=covered[vi]; vi+=1
                    row_node.extend(layout.gap(previous_col+1, cs-1))
                    for cov_el in layout.covered(cs,ce,row_placed):
                        row_node.append(cov_el)
                    previous_col=ce
            row_node.extend(layout.gap(previous_col+1))
        matrices.finish()
        end = max(row_meta.max_row, layout.max_row)
        if end > previous_row:
            table.extend(layout.gaps(previous_row+1, end, row_meta, row_attrs))
        if whole:
            sh_ne=ods_named_expressions_element(
                defined_names,names,scope_sheet=sheet["name"],
                convert_formula=lambda f,vn=vis_names,sn=sheet["name"]:native_to_ods(f,None,names,defined_names=vn,sheet_tables=table_admission_map,current_sheet=sn,report=conversions),
            )
            if sh_ne is not None: table.append(sh_ne)
            from .ods_conditional import elements
            cf = elements(geom,style_table,sheet["name"],names,conversions,vis_names,table_admission_map)
            if len(cf): table.append(cf)
    if whole:
        wb_ne=ods_named_expressions_element(
            defined_names,names,scope_sheet=None,
            convert_formula=lambda f:native_to_ods(f,None,names,defined_names=wb_defined_set,sheet_tables=table_admission_map,report=conversions),
        )
        if wb_ne is not None: spreadsheet.append(wb_ne)
        db_el=ods_database_ranges_element(sheet_tables_map,auto_filters_map,names,conversions)
        if db_el is not None: spreadsheet.append(db_el)
    if export_flags["xlink"] and "xmlns:xlink" in root.attrib:
        # ElementTree emits xmlns:xlink automatically because Clark-notated {XLINK}href is present; avoid duplicate attribute.
        del root.attrib["xmlns:xlink"]
    extra_parts=list(objects); extra_manifest=list(entries)
    settings_el=ods_settings_element(names,geometries) if whole else None
    if settings_el is not None:
        extra_parts.append(("settings.xml",settings_el))
        extra_manifest.append(("settings.xml","text/xml"))
    output=io.BytesIO()
    common_styles = style_table.common_styles()
    with zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype",MIME,compress_type=zipfile.ZIP_STORED)
        # The chart objects count against the expanded size with every other part.
        parts=[(name,xml(part)) for name,part in [("content.xml",root),*package_parts(extra_parts,extra_manifest,common_styles=common_styles)]]
        require(sum(len(data) for _,data in parts)<=16*1024*1024,"LIMIT","Expanded ODS export exceeds 16 MiB")
        for name,data in parts: archive.writestr(name,data)
    result={"file_base64":base64.b64encode(output.getvalue()).decode(),"state":snapshot["state"],"report":report+conversions.lines(),
            "scope_lines":list(report),"report_entries":conversions.entries()}
    require(len(encoded(result).encode())<=4*1024*1024,"READ_LIMIT","ODS export exceeds 4 MiB")
    return result


WORKBOOK_IMPORT_LINE="Supported dates/datetimes and sub-day time durations restore native ISO types. Percentage/currency retain magnitudes; supported 0–15 decimal places, grouping and three-letter currency suffix styles map. Other currency/display metadata is omitted. Named sheet references replace sheet-relative movement semantics."


def ods_preview(request,checkpoint=lambda completed,phase:None):
    if preparation_scope(request)!="workbook": return _ods_preview(request,checkpoint)
    from .ods_tables import parse_ods_database_ranges, parse_ods_named_item
    from .conversion_report import WORKBOOK_FEATURE
    with package(request) as archive:
        root=read_xml(archive,"content.xml")
        spreadsheet=root.find(f'{q(O,"body")}/{q(O,"spreadsheet")}')
        tables=[s for s in (spreadsheet.findall(q(T,"table")) if spreadsheet is not None else []) if not external_cache_table(s.get(q(T,"name")))]
        names=[s.get(q(T,"name"),"") for s in tables]
        sheet_lookup={fold_name(n):i for i,n in enumerate(names)}
        wb_report=ConversionReport()
        defined_names=[]; seen=set(); omitted_names=0
        if spreadsheet is not None:
            wb_ne=spreadsheet.find(q(T,"named-expressions"))
            if wb_ne is not None:
                for child in wb_ne:
                    if child.tag in (q(T,"named-range"),q(T,"named-expression")):
                        rec=parse_ods_named_item(child,None,sheet_lookup,seen,len(defined_names))
                        if rec is not None: defined_names.append(rec)
                        else: omitted_names+=1
        for pos,tbl_el in enumerate(tables):
            sh_ne=tbl_el.find(q(T,"named-expressions"))
            if sh_ne is not None:
                for child in sh_ne:
                    if child.tag in (q(T,"named-range"),q(T,"named-expression")):
                        rec=parse_ods_named_item(child,pos,sheet_lookup,seen,len(defined_names))
                        if rec is not None: defined_names.append(rec)
                        else: omitted_names+=1
        if omitted_names:
            wb_report.add(WORKBOOK_FEATURE,"omitted","defined_names",count=omitted_names)
        db_els=[]
        if spreadsheet is not None:
            db_parent=spreadsheet.find(q(T,"database-ranges"))
            if db_parent is not None:
                db_els=[c for c in db_parent if c.tag==q(T,"database-range")]
        tables_by_pos,af_by_pos,omitted_af_by_pos,omitted_tbl_by_pos=parse_ods_database_ranges(db_els,names,defined_names,wb_report)
        table_map={fold_name(t["name"]):{**t,"sheet":names[pos]} for pos,tbls in tables_by_pos.items() for t in tbls}
        from .ods_validations import Definitions
        definitions = Definitions()
        for el in root.iter():
            definitions.add(el)
    wb_ctx={"validations":definitions,"defined_names":defined_names,"tables_by_pos":tables_by_pos,"af_by_pos":af_by_pos,
            "table_map":table_map,"omitted_af_by_pos":omitted_af_by_pos,"omitted_tbl_by_pos":omitted_tbl_by_pos}
    # The scope lines come first and one line per entry follows, as the streaming reader's summary has them.
    return prepare_workbook(request,checkpoint,names,_ods_preview,scope=[WORKBOOK_IMPORT_LINE],workbook_context=wb_ctx,extra_report=wb_report)
