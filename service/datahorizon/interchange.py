# SPDX-License-Identifier: GPL-3.0-only
"""Bounded spreadsheet packages; no extraction, external resolution or code activation."""
import base64
import binascii
import heapq
import io
import json
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from .engine import EngineError, MAX_CELLS, encoded, integer, require, typed
from .formula import CELL_ERRORS, SUPPORTED_FUNCTIONS, FormulaError, Parser, address, coordinates, split_ref, translate
from .formulas.refs import parse_ref_endpoint
from .temporal import Temporal, from_serial, export_temporal_styles, import_temporal
from .formats import TEMPORAL_FORMATS, style_temporal_kind
from .conversion_report import ConversionReport
from .formula_admission import array_expression, status as formula_status
from .xlsx_arrays import ArrayWriter, SpillCaches, dynamic_formula, dynamic_indexes
from .xlsx_future_functions import PREFIX as FUTURE_PREFIX, encode_operators, strip_prefix

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/package/2006/relationships"


@dataclass(frozen=True)
class Namespaces:
    """The OOXML namespace set of one workbook: transitional or strict (ISO 29500)."""
    main: str      # SpreadsheetML main
    rel: str       # r:id attribute namespace and base of relationship Type URIs
    doc_rel: str   # officeDocument relationships (identical to rel in both variants)


TRANSITIONAL = Namespaces(S, R, R)
STRICT = Namespaces("http://purl.oclc.org/ooxml/spreadsheetml/main",
                    "http://purl.oclc.org/ooxml/officeDocument/relationships",
                    "http://purl.oclc.org/ooxml/officeDocument/relationships")


def namespaces(workbook_root):
    """The namespace set named by the workbook root's tag; anything else is not a workbook."""
    for ns in (TRANSITIONAL, STRICT):
        if workbook_root.tag == f"{{{ns.main}}}workbook": return ns
    raise EngineError("INVALID_SPREADSHEET", "Workbook root is not a SpreadsheetML workbook (transitional or strict)")
MAX_PACKAGE = 3*1024*1024
MAX_EXPANDED = 16*1024*1024
MAX_SOURCE_BYTES = 65_536  # typed() limit on a managed cell source
# What a bounded package may hold.  This service's own bounded XLSX export of 64 sheets with 64 charts spread over
# them writes 325 entries (per sheet with a chart: the sheet, its relationships, a drawing and its relationships; one
# part per chart; five package parts), so a bounded export always reads back through the bounded import.
MAX_PARTS = 384
# A selection's sheet_index names any sheet of the package's workbook list (a bounded package holds at most
# MAX_PARTS parts); only worksheets count toward whole-workbook scope's 64-sheet limit.
MAX_SHEET_INDEX = 4096


def node(parent, tag, text=None, **attrs):
    item=ET.SubElement(parent,tag,attrs)
    item.text=text
    return item


def xml(root):
    if isinstance(root,(bytes,bytearray)):
        return bytes(root)
    return ET.tostring(root,encoding="utf-8",xml_declaration=True)


def mode(request):
    value=request.get("mode","formulas")
    require(value in ("formulas","mixed","values"),"INVALID_ARGUMENT","mode must be formulas, mixed or values")
    return value


def normalise_part_names(archive):
    """Some producers write part names with backslashes; LibreOffice and Excel read them as the forward-slash names."""
    for item in archive.infolist():
        if "\\" in item.filename:
            archive.NameToInfo.pop(item.filename,None)
            item.filename=item.filename.replace("\\","/")
            archive.NameToInfo[item.filename]=item


def package(request):
    value=request.get("file_base64")
    require(isinstance(value,str) and len(value)<=4*1024*1024,"LIMIT","Spreadsheet package must be at most 3 MiB")
    try:
        data=base64.b64decode(value,validate=True)
        require(len(data)<=MAX_PACKAGE,"LIMIT","Spreadsheet package exceeds 3 MiB")
        archive=zipfile.ZipFile(io.BytesIO(data))
        normalise_part_names(archive)
        items=archive.infolist()
        require(len(items)<=MAX_PARTS and len({i.filename for i in items})==len(items),"INVALID_SPREADSHEET","Package has too many or duplicate entries")
        require(sum(i.file_size for i in items)<=MAX_EXPANDED,"LIMIT","Expanded spreadsheet exceeds 16 MiB")
        require(all(not i.flag_bits & 1 and i.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED) for i in items),
                "INVALID_SPREADSHEET","Encrypted or unsupported package compression")
        return archive
    except (ValueError,binascii.Error,zipfile.BadZipFile) as error:
        raise EngineError("INVALID_SPREADSHEET","Invalid spreadsheet ZIP/base64 data") from error


def read_xml(archive,path,*,max_elements=100000):
    try:
        data=archive.read(path)
        # Deliberately support UTF-8 XML only; never permit declarations/entities.
        require(b"\0" not in data and b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper(),
                "INVALID_SPREADSHEET","UTF-8 XML without DTDs or entities is required")
        parser=ET.XMLPullParser(events=("start","end"))
        root=None; count=0; depth=0
        for offset in range(0,len(data),65536):
            parser.feed(data[offset:offset+65536])
            for event,item in parser.read_events():
                depth+=1 if event=="start" else -1
                if event=="start":
                    count+=1
                    require(count<=max_elements and depth<=64,"LIMIT","XML structure exceeds the supported bounds")
                    if root is None: root=item
        parser.close()
        return root
    except (KeyError,ET.ParseError,zipfile.BadZipFile,RuntimeError,NotImplementedError) as error:
        raise EngineError("INVALID_SPREADSHEET",f"Invalid or missing XML part: {path}") from error


def related_part(relationships,kind,ns=TRANSITIONAL):
    candidates=[item for item in relationships if item.get("Type")==ns.rel+"/"+kind]
    require(len(candidates)<=1,"INVALID_SPREADSHEET","Duplicate workbook part relationships")
    if not candidates: return None
    item=candidates[0]
    require(item.get("TargetMode")!="External","INVALID_SPREADSHEET","Workbook data parts must be local")
    target=item.get("Target","")
    path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
    require(path.startswith("xl/") and "\\" not in path,"INVALID_SPREADSHEET","Invalid workbook part target")
    return path


def _array_indexes(archive,book,selected_mode):
    if selected_mode=="values": return None
    path=related_part(book.relationships,"sheetMetadata",book.ns)
    return dynamic_indexes(read_xml(archive,path),book.ns) if path else None


def date_system(workbook,ns):
    properties=workbook.find(f"{{{ns.main}}}workbookPr")
    epoch=properties.get("date1904","0") if properties is not None else "0"
    require(epoch in ("0","1","false","true"),"INVALID_SPREADSHEET","Invalid XLSX date1904 flag")
    return "1904" if epoch in ("1","true") else "1900"


def worksheet_path(mapping,sheet,ns):
    """The local part of a workbook <sheet>, given the workbook relationships keyed by Id."""
    rel=mapping.get(sheet.get(f"{{{ns.rel}}}id"))
    require(rel is not None and rel.get("TargetMode")!="External" and rel.get("Type")==ns.rel+"/worksheet",
            "INVALID_SPREADSHEET","Selected sheet must have a local worksheet relationship")
    target=rel.get("Target","")
    path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/"+target)
    require(path.startswith("xl/") and "\\" not in path,"INVALID_SPREADSHEET","Invalid worksheet target")
    return path


def shared_strings_path(archive,relationships,ns):
    return related_part(relationships,"sharedStrings",ns) or ("xl/sharedStrings.xml" if "xl/sharedStrings.xml" in archive.namelist() else None)


def styles_path(archive,relationships,ns):
    path=related_part(relationships,"styles",ns)
    require(path is None or path in archive.namelist(),"INVALID_SPREADSHEET","Missing related stylesheet")
    return path or "xl/styles.xml"


FUNCTION_SPELLING=re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'|([A-Za-z_][A-Za-z_0-9.]*)(?=\s*\()')


def map_formula_functions(source,mapping):
    """Map function identifiers and XLSX operators outside strings and quoted sheet names."""
    if mapping is FUTURE_PREFIX:
        translated=encode_operators(source)
        if translated is not None: return translated
    return FUNCTION_SPELLING.sub(lambda match:mapping.get(match[1].upper(),match[0]) if match[1] else match[0],source)


def xlsx_formula_to_native(source):
    """Drop Excel's future-function prefixes; whether the calculator can evaluate the result is formula_admission's call."""
    return strip_prefix(source)


def native_formula_to_xlsx(source,bounds=None,sheet_names=None,*,defined_names=None,sheet_tables=None,current_sheet=None,current_cell=None):
    # A function the calculator lacks is stored verbatim, so it still exports; everything else stays strict.
    if (formula_status(source,sheet_names,defined_names=defined_names,sheet_tables=sheet_tables,
                       current_sheet=current_sheet,current_cell=current_cell) or ("",))[0]=="formula.unsupported_function":
        try:
            return map_formula_functions(
                local_formula(source,bounds,sheet_names,allow_unsupported_functions=True,
                              defined_names=defined_names,sheet_tables=sheet_tables,
                              current_sheet=current_sheet,current_cell=current_cell),
                FUTURE_PREFIX,
            )
        except EngineError:
            # A spelling the strict local checker cannot bounds-check (e.g. VLOOKUP with B:C): only whole-workbook export passes it through.
            if bounds is None: return map_formula_functions(source,FUTURE_PREFIX)
            raise
    return map_formula_functions(
        local_formula(source,bounds,sheet_names,defined_names=defined_names,sheet_tables=sheet_tables,
                      current_sheet=current_sheet,current_cell=current_cell),
        FUTURE_PREFIX,
    )


UNMAINTAINED_DETAIL="references were not maintained through a structural edit; the source is written unchanged"
# Whole-workbook export writes every stored formula. One entry per formula_admission category counts those
# DataHorizon cannot evaluate; one counts those whose references cannot even be read (the target judges them).
EXPORT_UNEVALUABLE_DETAIL="written as stored; DataHorizon cannot evaluate it"
EXPORT_UNTOKENIZABLE_DETAIL="written as stored; its references cannot be read, so the target application judges it"


def whole_formula_to_xlsx(cell,sheet,report,names,*,defined_names=None,sheet_tables=None):
    """The <f> text of a formula cell at whole-workbook scope, where `names` are the exported sheet names.

    A formula the calculator can evaluate is checked and written as native_formula_to_xlsx writes it. Any other is
    written as stored, with _xlfn. prefixes: counted as unevaluable under its formula_admission category when the
    reference scanner reads it, else as an approximated formula.syntax entry. Only characters spreadsheet XML cannot
    hold refuse the export, as for unmaintained cells."""
    from .formula_refs import scan
    source=cell["source"]
    require(not any((ord(c)<32 and c not in "\t\n\r") or ord(c) in (65534,65535) for c in source),
            "UNSUPPORTED_FORMULA","Formula contains characters unavailable in spreadsheet XML")
    cur_cell=(cell["row"],cell["col"])
    problem=formula_status(source,names,defined_names=defined_names,sheet_tables=sheet_tables,
                           current_sheet=sheet,current_cell=cur_cell)
    if problem is None:
        try:
            return native_formula_to_xlsx(source,None,names,defined_names=defined_names,sheet_tables=sheet_tables,
                                          current_sheet=sheet,current_cell=cur_cell)
        except EngineError: problem=("formula.syntax","")
    where={"sheet":sheet,"cell":address(cell["row"],cell["col"])}
    if scan(source) is None: report.add("formula.syntax","approximated",EXPORT_UNTOKENIZABLE_DETAIL,**where)
    else: report.add(problem[0],"unevaluable",EXPORT_UNEVALUABLE_DETAIL,**where)
    return map_formula_functions(source,FUTURE_PREFIX)


def unmaintained_formula(cell,sheet,report,whole):
    """Source text for an unmaintained cell, which no transform can read: write it as is and report the approximation.

    A selection export cannot check its references against the selection, so it refuses the cell.
    """
    source=cell["source"]
    require(whole,"UNSUPPORTED_FORMULA",f"Formula at {address(cell['row'],cell['col'])} cannot be checked against the selection: "
            "its references were not maintained through a structural edit. Export the whole workbook or choose values")
    require(not any((ord(c)<32 and c not in "\t\n\r") or ord(c) in (65534,65535) for c in source),
            "UNSUPPORTED_FORMULA","Formula contains characters unavailable in spreadsheet XML")
    report.add("formula.unmaintained","approximated",UNMAINTAINED_DETAIL,sheet=sheet,cell=address(cell["row"],cell["col"]))
    return source


def local_formula(source, bounds=None, sheet_names=None, *, allow_unsupported_functions=False,
                  defined_names=None, sheet_tables=None, current_sheet=None, current_cell=None):
    """Strict check for export: only implemented, local A1 formulas inside the selection (plus v13 names/tables/3D at workbook scope)."""
    require(not any((ord(c)<32 and c not in "\t\n\r") or ord(c) in (65534,65535) for c in source),
            "UNSUPPORTED_FORMULA","Formula contains characters unavailable in spreadsheet XML")
    allowed_sheets={fold_name(n) for n in sheet_names} if sheet_names is not None else None
    known_names=frozenset(fold_name(n) for n in defined_names) if (bounds is None and defined_names) else frozenset()
    table_map=None
    if bounds is None and sheet_tables is not None:
        table_map={fold_name(k):v for k,v in sheet_tables.items()} if isinstance(sheet_tables,dict) else {fold_name(t["name"]):t for t in sheet_tables if isinstance(t,dict) and t.get("name")}
    cur_sheet_fold=fold_name(current_sheet) if isinstance(current_sheet,str) else None
    try:
        pending=[(Parser(source[1:]).parse(), frozenset(), False)]
        while pending:
            item, env, in_call_arg=pending.pop()
            if item[0]=="call":
                fn_name, args = item[1], item[2]
                require(allow_unsupported_functions or fn_name in env or fn_name in SUPPORTED_FUNCTIONS or fold_name(fn_name) in known_names,
                        "UNSUPPORTED_FORMULA",f"Unsupported function: {fn_name}")
                if fn_name=="LET" and fn_name not in env and len(args)>=3 and len(args)%2==1:
                    cur_env=env
                    to_visit=[]
                    for idx in range(0, len(args)-1, 2):
                        name_node, val_node = args[idx], args[idx+1]
                        if name_node[0]!="name":
                            to_visit.append((name_node, cur_env, False))
                        to_visit.append((val_node, cur_env, True))
                        if name_node[0]=="name":
                            cur_env=cur_env|{name_node[1].upper()}
                    to_visit.append((args[-1], cur_env, in_call_arg))
                    pending.extend(reversed(to_visit))
                elif fn_name=="LAMBDA" and fn_name not in env and len(args)>=1:
                    param_names=set()
                    to_visit=[]
                    for param in args[:-1]:
                        if param[0]=="name":
                            param_names.add(param[1].upper())
                        else:
                            to_visit.append((param, env, False))
                    to_visit.append((args[-1], env|frozenset(param_names), False))
                    pending.extend(reversed(to_visit))
                else:
                    pending.extend((arg, env, True) for arg in reversed(args))
            elif item[0]=="binary":
                pending.extend((child, env, False) for child in item[2:])
            elif item[0]=="range":
                if item[2][0]==item[3][0]=="ref":
                    l1,l2,lkind,_,_=parse_ref_endpoint(item[2][1])
                    r1_,r2_,rkind,_,_=parse_ref_endpoint(item[3][1])
                    require(lkind==rkind,"UNSUPPORTED_FORMULA","Range endpoints must have matching reference kinds")
                    same_sheets=(r1_ is None) or (l1 is not None and fold_name(l1)==fold_name(r1_) and (l2 is None)==(r2_ is None) and (l2 is None or fold_name(l2)==fold_name(r2_)))
                    require(same_sheets,"UNSUPPORTED_FORMULA","Ranges spanning different sheets are unavailable")
                    if l2 is not None:
                        require(bounds is None,"UNSUPPORTED_FORMULA","3D references are unavailable in selection export; export the whole workbook or choose values")
                        require(allowed_sheets is not None and fold_name(l1) in allowed_sheets and fold_name(l2) in allowed_sheets,
                                "UNSUPPORTED_FORMULA","Reference requires a sheet in the imported/exported workbook")
                    if lkind!="cell":
                        require(bounds is None,"UNSUPPORTED_FORMULA","Whole-row or whole-column references are unavailable in selection export; export the whole workbook or choose values")
                        require(l1 is None or (allowed_sheets is not None and fold_name(l1) in allowed_sheets),
                                "UNSUPPORTED_FORMULA","Reference requires a sheet in the imported/exported workbook")
                    elif l2 is None:
                        pending.extend((child, env, False) for child in item[2:])
                else:
                    require(bounds is None,"UNSUPPORTED_FORMULA","Only cell-reference range endpoints are supported")
                    pending.extend((child, env, False) for child in item[2:])
            elif item[0]=="unary":
                if item[1]=="#":
                    require(bounds is None,"UNSUPPORTED_FORMULA","Spill references are unavailable in selection export; export the whole workbook or choose values")
                pending.append((item[2], env, False))
            elif item[0]=="ref":
                name,s2,rkind,row,col=parse_ref_endpoint(item[1])
                require(rkind=="cell","UNSUPPORTED_FORMULA","Expected an A1 address")
                if s2 is not None:
                    require(bounds is None,"UNSUPPORTED_FORMULA","3D references are unavailable in selection export; export the whole workbook or choose values")
                    require(allowed_sheets is not None and fold_name(name) in allowed_sheets and fold_name(s2) in allowed_sheets,
                            "UNSUPPORTED_FORMULA","Reference requires a sheet in the imported/exported workbook")
                else:
                    require(name is None or (allowed_sheets is not None and fold_name(name) in allowed_sheets),
                            "UNSUPPORTED_FORMULA","Reference requires a sheet in the imported/exported workbook")
                if bounds is not None:
                    r1,c1,r2,c2=bounds
                    require(r1<=row<=r2 and c1<=col<=c2,"UNSUPPORTED_FORMULA","Formula references cells outside the exported selection; expand it or choose values")
            elif item[0]=="structured_ref":
                require(bounds is None,"UNSUPPORTED_FORMULA","Structured references are unavailable in selection export; export the whole workbook or choose values")
                from .sheet_tables import parse_structured_spec
                tname,spec=item[1],item[2]
                parse_structured_spec(spec)
                require(table_map is not None,"UNSUPPORTED_FORMULA","Structured references require workbook table definitions")
                if tname is not None:
                    require(fold_name(tname) in table_map,"UNSUPPORTED_FORMULA",f"Unknown table: {tname}")
                else:
                    found_tbl=any(
                        (t.get("sheet") is None or fold_name(t["sheet"])==cur_sheet_fold)
                        and (current_cell is None or (t["r1"]<=current_cell[0]<=t["r2"] and t["c1"]<=current_cell[1]<=t["c2"]))
                        for t in table_map.values()
                    ) if cur_sheet_fold is not None else False
                    require(found_tbl,"UNSUPPORTED_FORMULA","Implicit structured reference outside table")
            elif item[0]=="union":
                pending.extend((child, env, False) for child in item[2])
            elif item[0]=="intersect":
                pending.extend((child, env, False) for child in item[2:])
            elif item[0]=="array":
                for row_items in item[1]:
                    pending.extend((child, env, False) for child in row_items)
            elif item[0]=="call_expr":
                pending.append((item[1], env, False))
                pending.extend((arg, env, True) for arg in item[2])
            elif item[0]=="name":
                upper=item[1].upper()
                folded=fold_name(item[1])
                require(upper in env or (in_call_arg and upper in SUPPORTED_FUNCTIONS)
                        or folded in known_names or (table_map is not None and folded in table_map),
                        "UNSUPPORTED_FORMULA",f"Unsupported defined name: {item[1]}")
            elif item[0] not in ("literal","error","missing"):
                raise EngineError("UNSUPPORTED_FORMULA",f"Formula syntax is outside this export tier: {item[0]}")
    except FormulaError as error:
        raise EngineError("UNSUPPORTED_FORMULA",str(error)) from error
    return source


def text_decode(value):
    text=re.sub(r"_x([0-9A-Fa-f]{4})_",lambda m:chr(int(m[1],16)),value)
    return text.encode("utf-16-le","surrogatepass").decode("utf-16-le")


def text_encode(value):
    value=re.sub(r"_x[0-9A-Fa-f]{4}_",lambda m:"_x005F_"+m[0][1:],value)
    return "".join(f"_x{ord(c):04X}_" if (ord(c)<32 and c not in "\t\n") or ord(c) in (65534,65535) else c for c in value)


def xlsx_text(item,ns=TRANSITIONAL):
    if item is None: return ""
    return text_decode("".join((child.text or "") if child.tag==f"{{{ns.main}}}t" else
                       (child.findtext(f"{{{ns.main}}}t") or "") if child.tag==f"{{{ns.main}}}r" else "" for child in item))


class SharedFormulas:
    """Expand only stored shared members, never a group's potentially empty rectangle.

    Per group only the master's origin, extent and source are kept, so an extent may be any rectangle of the grid that
    holds its master. A streaming reader registers masters as it meets them and passes `limit` (groups) and `budget`
    (UTF-8 bytes of master source kept) to bound the groups one sheet holds open at once. When a new master would exceed
    either, the groups whose extent ends above the highest master row met so far are released first; only groups still
    open beyond the bounds are LIMIT. Every file Excel writes stores rows in ascending order, so no later member lies
    inside a released group: one that names it fails as it did while the group was kept (`ended` remembers released
    keys), and one met in an earlier row than the release, which only out-of-order rows produce, is LIMIT. A group in
    `pinned` (members met before its master) is kept to the end of the sheet. Below the bounds nothing is released."""
    def __init__(self,cells=(),ns=TRANSITIONAL,*,limit=None,budget=None):
        self.ns=ns
        self.groups={}
        self.limit,self.budget,self.kept=limit,budget,0
        self.ends,self.pinned,self.ended,self.high,self.released=[],set(),None,0,0
        for cell in cells: self.register(cell)

    def gone(self,key):
        """Whether the group `key` was released (keys are compared as numbers once released)."""
        if self.ended is None or re.fullmatch(r"[0-9]{1,8}",key) is None: return False
        index=int(key)
        return bool(self.ended[index>>3]>>(index&7)&1)

    def release(self):
        while self.ends and self.ends[0][0]<self.high:
            key=heapq.heappop(self.ends)[1]
            self.kept-=len(self.groups.pop(key)[3].encode("utf-8","surrogatepass"))
            if self.ended is None: self.ended=bytearray(10**8//8)
            index=int(key); self.ended[index>>3]|=1<<(index&7)
            self.released=self.high

    def register(self,cell):
        """Record the group of a shared master; any other cell is ignored."""
        formula=cell.find(f"{{{self.ns.main}}}f")
        if formula is None or formula.get("t")!="shared" or not formula.text: return
        key=formula.get("si","")
        require(re.fullmatch(r"[0-9]{1,8}",key) is not None,"INVALID_SPREADSHEET","Invalid shared formula group")
        require(key not in self.groups and not self.gone(key),"INVALID_SPREADSHEET","Duplicate shared formula master")
        ends=formula.get("ref","").split(":")
        require(1<=len(ends)<=2,"INVALID_SPREADSHEET","Invalid shared formula extent")
        try:
            r1,c1=coordinates(ends[0]); r2,c2=coordinates(ends[-1]); row,col=coordinates(cell.get("r",""))
        except FormulaError as error: raise EngineError("INVALID_SPREADSHEET","Invalid shared formula coordinates") from error
        require(r1<=row<=r2 and c1<=col<=c2,"INVALID_SPREADSHEET","Shared formula extent must contain its master")
        source="="+formula.text
        if self.limit is not None:
            size=len(source.encode("utf-8","surrogatepass"))
            self.high=max(self.high,row)
            if len(self.groups)>=self.limit or self.kept+size>self.budget: self.release()
            self.kept+=size
            require(len(self.groups)<self.limit and self.kept<=self.budget,"LIMIT",
                    f"One sheet holds more than {self.limit:,} shared formula groups or {self.budget//(1024*1024)} MiB of shared formula text whose extents are open at once")
            if key not in self.pinned: heapq.heappush(self.ends,(r2,key))
        self.groups[key]=(row,col,(r1,c1,r2,c2),source)

    def source(self,cell,formula):
        kind=formula.get("t","normal")
        require(formula.get("ca","0") in ("0","1","false","true"),"INVALID_SPREADSHEET","Invalid formula calculation flag")
        if kind=="normal": return "="+(formula.text or "")
        require(kind=="shared","INVALID_SPREADSHEET","Unknown formula type")
        key=formula.get("si","")
        row,col=coordinates(cell.get("r",""))
        if key not in self.groups and self.gone(key):
            require(row>=self.released,"LIMIT",f"Shared formula member at row {row:,} arrives after row {self.released:,}, where groups whose extents had "
                    f"ended were released to keep at most {self.limit:,} open at once; a sheet with more must store its rows in ascending row order")
            raise EngineError("INVALID_SPREADSHEET","Shared formula member lies outside its master extent")
        require(key in self.groups,"INVALID_SPREADSHEET","Shared formula has no master")
        origin_row,origin_col,(r1,c1,r2,c2),source=self.groups[key]
        require(r1<=row<=r2 and c1<=col<=c2,"INVALID_SPREADSHEET","Shared formula member lies outside its master extent")
        require(formula.text or "ref" not in formula.attrib,"INVALID_SPREADSHEET","Only the shared master may declare an extent")
        return translate(source,row-origin_row,col-origin_col)


STYLE_SCOPE_LINES=[
    "Mapped direct cell styles replace destination styles: general/Text/number/percentage/explicit currency labels with 0–15 decimal places, portable font family/size/RGB color, bold/italic, alignment, wrapping, solid RGB fill and individual solid/dashed/dotted border edges.",
    "Rich-text runs, named-style inheritance, conditional formatting, row/column defaults and dimensions are omitted."]


@dataclass
class XlsxCellContext:
    """Everything one cell conversion needs; a streaming reader builds the same object."""
    mode: str
    shared_strings: list
    styles: object
    date_system: str
    sheet_names: object
    sheet: str
    report: ConversionReport
    shared_formulas: object = None
    timezone_policy: str = "reject"
    date_mode: str = "native"
    shift: tuple = (0, 0)
    ns: Namespaces = TRANSITIONAL
    seen: set | None = field(default_factory=set)  # None: duplicate coordinates are detected downstream
    default_style_lookup: object = None
    defined_names: object = None
    sheet_tables: object = None
    shared_string_runs: object = None
    color_resolver: object = None
    on_rich_text: object = None
    spill_caches: SpillCaches | None = None


class CellPositions:
    """Gives rows and cells written without their optional r attribute their position, as SpreadsheetML defines it:
    a row follows the previous row and a cell follows the previous cell of its row. Feed every row, then its cells.
    After a row index that is not a decimal number on the grid no position can be inferred, so a row or cell
    without its reference stays without one and rejects as an invalid reference does."""
    def __init__(self): self.row_number=0; self.col=0

    def row(self,element):
        value=element.get("r")
        if value is None:
            if self.row_number is not None:
                self.row_number+=1
                element.set("r",str(self.row_number))
        else:
            # An unsignedInt: leading zeros are valid, so the number is parsed rather than matched as written.
            number=int(value) if re.fullmatch(r"[0-9]{1,10}",value) else 0
            self.row_number=number if 1<=number<=1048576 else None
        self.col=0

    def cell(self,element):
        value=element.get("r")
        if value is None:
            self.col+=1
            # A position off the grid stays without a reference, which rejects as an invalid one does.
            if self.row_number is not None and 1<=self.row_number<=1048576 and self.col<=16384: element.set("r",address(self.row_number,self.col))
            return
        try: self.col=coordinates(value)[1]
        except FormulaError: pass


def convert_xlsx_cell(cell,*,context,deferred=False):
    """Convert one stored <c> to an edit, or None when it is skipped (with a report entry).

    Raises EngineError only when the package itself is malformed."""
    report,sheet,mode_=context.report,context.sheet,context.mode
    location=cell.get("r","")
    try: row,col=coordinates(location)
    except FormulaError as error: raise EngineError("INVALID_SPREADSHEET","Invalid cell reference") from error
    if context.seen is not None:
        require((row,col) not in context.seen,"INVALID_SPREADSHEET","Duplicate cell coordinates")
        context.seen.add((row,col))

    def skip(category,detail=""):
        report.add(category,"omitted",detail,sheet=sheet,cell=location)

    formula=cell.find(f"{{{context.ns.main}}}f")
    caches=context.spill_caches
    if caches is not None and not deferred and caches.observe(row,col,formula):
        # Emit a blank edit for each physical cache. It keeps styles and
        # clears that coordinate on import into an existing selection.
        style=context.styles.style(cell.get("s","0"),sheet=sheet,cell=location)
        return {"row":row,"col":col,"source":"","kind":"auto","style":style,"replace_style":True}
    array_ref=None
    fixed=False
    value=cell.findtext(f"{{{context.ns.main}}}v")
    kind=cell.get("t","n")
    # A usable cached result: an empty <v/> (as a writer leaves for a formula it never calculated) is one only for a
    # string result, where it is the empty string.
    cached=value is not None and kind!="e" and (kind=="str" or value.strip()!="")
    noted=[]
    item=None
    rich_text_payload=None
    if formula is not None:
        formula_type=formula.get("t","normal")
        require(formula_type in ("normal","shared","array","dataTable"),"INVALID_SPREADSHEET","Unknown formula type")
    if formula is not None and mode_!="values":
        native=None
        if formula_type in ("array","dataTable"):
            problem=("formula.array" if formula_type=="array" else "formula.data_table","")
            if formula.text: native=xlsx_formula_to_native("="+formula.text)
            if formula_type=="array" and native and caches is not None:
                ref = formula.get("ref", "")
                # An unresolved cell metadata index is ambiguous. Never
                # reinterpret it as a legacy CSE formula or drop its children.
                fixed = (caches.fixed_budget is not None and cell.get("cm") is None
                         and bool(ref) and array_expression(native) is not None)
                if fixed or (cell.get("cm") in caches.indexes
                             and dynamic_formula(native,single=ref in (location,location+":"+location))):
                    problem=formula_status(native,context.sheet_names,defined_names=context.defined_names,
                                           sheet_tables=context.sheet_tables,current_sheet=sheet,current_cell=(row,col))
                    if problem is None:
                        array_ref=ref
        else:
            try:
                native=xlsx_formula_to_native(context.shared_formulas.source(cell,formula))
                problem=formula_status(native,context.sheet_names,defined_names=context.defined_names,
                                       sheet_tables=context.sheet_tables,current_sheet=sheet,current_cell=(row,col))
            except FormulaError: problem=("formula.untranslatable","")
        if cached and (native is None or (mode_=="mixed" and problem is not None)):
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
        if mode_=="values" and formula is not None and not cached and kind not in ("inlineStr","e"):
            skip("cell.missing_cache"); return None
        try:
            if kind=="e":
                if value is None: skip("cell.invalid_value","missing value"); return None
                code=value.strip().upper()
                if code in CELL_ERRORS:
                    item={"source":code,"kind":"error"}
                else:
                    item={"source":value,"kind":"text"}
                    noted.append(("cell.error_value","converted",""))
            elif kind=="inlineStr":
                inline_el=cell.find(f"{{{context.ns.main}}}is")
                if context.on_rich_text is not None:
                    from .xlsx_attachments import parse_xlsx_rich_text
                    plain_text,rich_text_payload=parse_xlsx_rich_text(
                        inline_el,context.ns,context.color_resolver,
                        report=report,sheet=sheet,cell=location,
                    )
                    item={"source":plain_text,"kind":"text"}
                else:
                    item={"source":xlsx_text(inline_el,context.ns),"kind":"text"}
            elif kind=="s":
                require(value is not None and re.fullmatch(r"[0-9]+",value) is not None and int(value)<len(context.shared_strings),"INVALID_SPREADSHEET","Invalid shared string index")
                s_idx=int(value)
                get_entry=getattr(context.shared_strings,"get_entry",None)
                if get_entry is not None and context.on_rich_text is not None:
                    s_text,raw_rt=get_entry(s_idx)
                    item={"source":s_text,"kind":"text"}
                    if raw_rt is not None:
                        rich_text_payload=json.loads(raw_rt) if isinstance(raw_rt,str) else raw_rt
                else:
                    item={"source":context.shared_strings[s_idx],"kind":"text"}
                    if context.on_rich_text is not None and context.shared_string_runs is not None:
                        raw_rt=context.shared_string_runs[s_idx]
                        if raw_rt is not None:
                            rich_text_payload=json.loads(raw_rt) if isinstance(raw_rt,str) else raw_rt
            elif kind=="d":
                if value is None: skip("cell.invalid_value","missing value"); return None
                temporal=import_temporal(value,"datetime" if "T" in value or " " in value else "date" if "-" in value else "time",context.timezone_policy)
                item={"source":str(temporal),"kind":temporal.kind}
            elif kind=="str":
                if value is None: skip("cell.invalid_value","missing value"); return None
                item={"source":text_decode(value),"kind":"text"}
            elif kind=="b":
                if value not in ("0","1"): skip("cell.invalid_value","boolean"); return None
                item={"source":"TRUE" if value=="1" else "FALSE","kind":"boolean"}
            elif kind=="n": item={"source":value or "","kind":"number" if value else "auto"}
            else: skip("cell.unsupported_type",kind); return None
        except (ValueError,UnicodeError,OverflowError):
            skip("cell.invalid_value","date/time" if kind=="d" else "text encoding"); return None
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
    explicit_s = cell.get("s")
    style = context.styles.style(explicit_s if explicit_s is not None else "0", sheet=sheet, cell=location)
    eff_fmt_style = style
    if explicit_s is None and "format" not in style and context.default_style_lookup is not None:
        default_st = context.default_style_lookup(row, col)
        if default_st and "format" in default_st:
            eff_fmt_style = default_st
    temporal_kind = style_temporal_kind(eff_fmt_style)
    if item["kind"]=="number" and temporal_kind is not None:
        if context.date_mode == "native":
            try:
                serial_val = float(item["source"])
                if serial_val < 0 or serial_val >= 2958466:
                    raise ValueError("Excel serial outside supported range")
                temporal=from_serial(serial_val,temporal_kind,context.date_system)
                # A date display can conceal a non-midnight clock; retain it.
                if temporal_kind=="date":
                    complete=from_serial(serial_val,"datetime",context.date_system)
                    if complete.parsed().time().isoformat()!="00:00:00":temporal=complete
            except (ValueError,OverflowError):
                if eff_fmt_style is not style:
                    style={k:v for k,v in style.items() if k not in ("format","number_format","decimals","grouping","currency")}
                    style.update({"format":"custom","number_format":"General"})
                else:
                    style={k:v for k,v in style.items() if k not in ("format","number_format")}
                noted.append(("cell.date_conversion","approximated","date format dropped; the number is kept"))
            else:
                item.update(source=str(temporal),kind=temporal.kind)
                noted.append((
                    "cell.serial_date_converted",
                    "converted",
                    f"Excel date/time serials converted to native ISO dates ({context.date_system} epoch)",
                ))
        elif context.date_system == "1904":
            noted.append((
                "workbook.date_system",
                "approximated",
                "Workbook uses the 1904 date system; serial-mode date numbers display under the 1900 epoch.",
            ))
    item.update(style=style,replace_style=True)
    typed(item)
    if array_ref is not None:
        caches.reserve(array_ref,row,col,fixed=fixed)
    for category,severity,detail in noted: report.add(category,severity,detail,sheet=sheet,cell=location)
    if rich_text_payload is not None and item["kind"]=="text" and item["source"] and context.on_rich_text is not None:
        context.on_rich_text(row,col,rich_text_payload)
    return {"row":row,"col":col,**item}


@dataclass
class XlsxBook:
    """The workbook-wide parts of a bounded XLSX package: the workbook, its relationships, every <sheet> with its
    kind (None for a worksheet, else the feature id of a sheet kind that is not imported), the shared strings and
    the workbook.feature report."""
    workbook: object
    ns: Namespaces
    relationships: object
    mapping: dict
    sheets: list
    kinds: list
    shared: list
    report: ConversionReport
    shared_runs: list = field(default_factory=list)
    colors: object = None

    def worksheets(self):
        """(1-based sheet index, name) of each worksheet, in workbook order."""
        return [(index,sheet.get("name","")) for index,(sheet,kind) in enumerate(zip(self.sheets,self.kinds),1) if kind is None]

    def skipped(self):
        return [(sheet.get("name",""),kind) for sheet,kind in zip(self.sheets,self.kinds) if kind is not None]


def read_book(archive,*,import_geometry=False):
    from .xlsx_attachments import parse_xlsx_rich_text
    from .xlsx_colors import ColorResolver
    from .xlsx_features import StringFeatures, sheet_kinds, workbook_features
    workbook=read_xml(archive,"xl/workbook.xml")
    ns=namespaces(workbook)
    sheets=workbook.findall(f"{{{ns.main}}}sheets/{{{ns.main}}}sheet")
    relationships=read_xml(archive,"xl/_rels/workbook.xml.rels")
    mapping={item.get("Id"):item for item in relationships}
    kinds=sheet_kinds(sheets,mapping,ns)
    style_part=styles_path(archive,relationships,ns)
    styles_root=read_xml(archive,style_part,max_elements=1_000_000) if style_part in archive.namelist() else None
    colors=ColorResolver.from_archive(archive,relationships,ns,styles_root=styles_root)
    shared=[]
    shared_runs=[]
    strings=StringFeatures(ns)
    wb_report=ConversionReport()
    shared_path=shared_strings_path(archive,relationships,ns)
    if shared_path:
        table=read_xml(archive,shared_path)
        require(table.tag==f"{{{ns.main}}}sst","INVALID_SPREADSHEET","Shared strings part does not match the workbook's namespaces")
        for item in table:
            plain,rt=parse_xlsx_rich_text(item,ns,colors,report=wb_report)
            shared.append(plain)
            shared_runs.append(rt)
            strings.string(item)
            require(len(shared)<=MAX_CELLS,"LIMIT","Shared strings exceed 10,000 entries")
    book=XlsxBook(workbook,ns,relationships,mapping,sheets,kinds,shared,wb_report,shared_runs=shared_runs,colors=colors)
    workbook_features(book.report,workbook,ns,archive.namelist(),strings,book.skipped(),import_geometry=import_geometry,import_attachments=True)
    return book


def _xlsx_preview(request,checkpoint=lambda completed,phase:None,*,sheet_names=None,chart_parts=None,merge_budget=None,workbook_context=None):
    selected=integer(request.get("sheet_index",1),1,MAX_SHEET_INDEX,"sheet_index")
    selected_mode=mode(request)
    require(request.get("timezone_policy","reject") in ("reject","utc"),"INVALID_ARGUMENT","Choose reject or utc timestamp policy")
    require(request.get("date_mode","native") in ("native","serial"),"INVALID_ARGUMENT","Choose native or serial date_mode")
    import_geometry=sheet_names is not None
    report=["Only the selected sheet's stored cells are imported; absent cells do not clear the destination.",
            "Other sheets are omitted. Worksheet and workbook features that are not imported, and unsupported styles, are listed below; no external resources are fetched.",
            "Formulas recalculate with DataHorizon's declared compatibility tier; imported code is never activated."]
    if selected_mode=="values": report.append("Formula caches become literal values. Cache freshness cannot be verified; missing/error caches block import.")
    if selected_mode=="mixed": report.append("Formulas DataHorizon can evaluate stay formulas; those it cannot become their cached values when a usable cache exists. Cache freshness cannot be verified.")
    with package(request) as archive:
        checkpoint(0,"Reading workbook")
        book=read_book(archive,import_geometry=import_geometry)
        workbook,ns,relationships,mapping,sheets,shared=book.workbook,book.ns,book.relationships,book.mapping,book.sheets,book.shared
        system=date_system(workbook,ns)
        report.append("ISO shorthand is normalized to native seconds; timezone offsets require explicit timezone_policy=utc, which stores UTC civil values and omits the original offset.")
        report.append(f"Date/time serials with supported formats use the {system} epoch; serial 60 in the 1900 system is rejected. Formula numeric literals are not epoch-shifted; native formulas use the 1900 system.")
        require(0<len(sheets) and selected<=len(sheets),"INVALID_SPREADSHEET","Choose an existing sheet")
        from .xlsx_features import KIND_NAMES
        kind=book.kinds[selected-1]
        require(kind is None,"INVALID_ARGUMENT",f"Sheet {sheets[selected-1].get('name','')!r} is {KIND_NAMES.get(kind)} and cannot be imported; choose a worksheet")
        root=read_xml(archive,worksheet_path(mapping,sheets[selected-1],ns))
        require(root.tag==f"{{{ns.main}}}worksheet","INVALID_SPREADSHEET","Invalid worksheet")
        from .xlsx_attachments import (
            XlsxHyperlinkCollector,
            read_sheet_attachment_rels,
            read_sheet_comments,
            read_xlsx_persons,
            resolve_sheet_hyperlinks,
        )
        from . import attachments as att_mod
        from .xlsx_features import Relationships, SheetFeatures, scan_tree
        from .xlsx_stream import ByteBudget
        from .xlsx_styles import XlsxStyles
        from .xlsx_tables import XlsxAutoFilterCollector, visible_names_for_sheet
        # Workbook features are reported once: here for a selection, by prepare_workbook for a whole workbook.
        wide=book.report
        conversions=ConversionReport()
        if sheet_names is None: conversions.merge(wide)
        part=worksheet_path(mapping,sheets[selected-1],ns)
        styles=XlsxStyles(archive,styles_path(archive,relationships,ns),conversions,ns,colors=book.colors,relationships=relationships)
        att_cap=MAX_CELLS if sheet_names is None else att_mod.MAX_ATTACHMENTS_PER_SHEET
        hl_collector=XlsxHyperlinkCollector(ns,max_items=att_cap)
        hl_collector.feed_tree(root)
        att_budget=(workbook_context.get("budget") if workbook_context is not None else None) or ByteBudget(MAX_EXPANDED)
        rel_info=read_sheet_attachment_rels(archive,part,att_budget,hl_collector.needed_rids)
        sheet_features=SheetFeatures(
            ns,
            Relationships(comments=1 if rel_info.has_comments else 0,unreadable=rel_info.unreadable),
            import_geometry=import_geometry,
            import_attachments=True,
        )
        edits,issues=[],[]
        shift=(integer(request.get("row",1),1,1048576,"row")-1,integer(request.get("col",1),1,16384,"col")-1)
        sheet_label=sheets[selected-1].get("name","")
        names=sheet_names if sheet_names is not None else [name for _,name in book.worksheets()]
        position=names.index(sheet_label) if sheet_names is not None else [index for index,_ in book.worksheets()].index(selected)
        visible_names=None
        table_map=None
        if workbook_context is not None:
            visible_names=visible_names_for_sheet(workbook_context.get("defined_names"),position)
            table_map=workbook_context.get("table_map")
        count=0
        positions=CellPositions()
        for row_element in root.findall(f"{{{ns.main}}}sheetData/{{{ns.main}}}row"):
            positions.row(row_element)
            for cell in row_element.findall(f"{{{ns.main}}}c"): positions.cell(cell)
        stored=root.findall(f"{{{ns.main}}}sheetData/{{{ns.main}}}row/{{{ns.main}}}c")
        require(len(stored)<=MAX_CELLS,"LIMIT","Import exceeds 10,000 stored cells")
        # Shared-formula structure is package structure: a broken group rejects the file.
        shared_formulas=SharedFormulas(stored,ns) if selected_mode!="values" else None
        # Resolve lightweight row/col default style lookup for serial date classification (non-reporting peek).
        col_defaults = []
        row_defaults = {}
        if styles.xfs:
            for col_el in root.findall(f"{{{ns.main}}}cols/{{{ns.main}}}col"):
                c_style_attr = col_el.get("style")
                if c_style_attr is None or not re.fullmatch(r"[0-9]{1,8}", c_style_attr):
                    continue
                try:
                    cmin, cmax = int(col_el.get("min", "0")), int(col_el.get("max", "0"))
                except ValueError:
                    continue
                if 1 <= cmin <= cmax and int(c_style_attr) < len(styles.xfs):
                    st = styles.peek_style(c_style_attr)
                    col_defaults.append((cmin, cmax, st if (st and "format" in st) else None))
            for row_el in root.findall(f"{{{ns.main}}}sheetData/{{{ns.main}}}row"):
                r_style_attr = row_el.get("s")
                if row_el.get("customFormat") in ("1", "true") and r_style_attr is not None and re.fullmatch(r"[0-9]{1,8}", r_style_attr):
                    try:
                        rnum = int(row_el.get("r", "0"))
                    except ValueError:
                        continue
                    if rnum >= 1 and int(r_style_attr) < len(styles.xfs):
                        st = styles.peek_style(r_style_attr)
                        if st and "format" in st:
                            row_defaults[rnum] = st

        def _default_style_for(r_idx, c_idx):
            rst = row_defaults.get(r_idx)
            if rst is not None:
                return rst
            for cmin, cmax, cst in reversed(col_defaults):
                if cmin <= c_idx <= cmax:
                    return cst
            return None

        rich_text_by_coord={}
        indexes=(workbook_context["array_indexes"] if workbook_context is not None
                 else _array_indexes(archive,book,selected_mode))
        context=XlsxCellContext(mode=selected_mode,shared_strings=shared,styles=styles,date_system=system,
                                sheet_names=sheet_names,sheet=sheet_label,report=conversions,
                                shared_formulas=shared_formulas,timezone_policy=request.get("timezone_policy","reject"),
                                date_mode=request.get("date_mode","native"),shift=shift,ns=ns,
                                default_style_lookup=_default_style_for if (row_defaults or col_defaults) else None,
                                defined_names=visible_names,sheet_tables=table_map,
                                spill_caches=SpillCaches(indexes,merge_budget) if selected_mode!="values" else None,
                                shared_string_runs=book.shared_runs,color_resolver=styles.colors,
                                on_rich_text=lambda r,c,p:rich_text_by_coord.__setitem__((r,c),p))
        for cell in stored:
            count+=1; checkpoint(count,"Reading cells")
            require(count<=MAX_CELLS,"LIMIT","Import exceeds 10,000 stored cells")
            edit=convert_xlsx_cell(cell,context=context)
            if edit is not None: edits.append(edit)
        scan_tree(root,sheet_features)
        hyperlinks_by_coord=resolve_sheet_hyperlinks(
            hl_collector,rel_info.hyperlink_rels,sheet=sheet_label,report=conversions,max_attachments=att_cap,
        )
        sheet_features.hyperlinks_imported=True
        sheet_features.rich_text_imported=True
        comments_by_coord={}
        if rel_info.has_comments:
            persons=(workbook_context.get("persons") if workbook_context is not None else None)
            if persons is None:
                persons=read_xlsx_persons(archive,relationships,ns,att_budget)
            comments_by_coord,comments_ok,unreadable_cm=read_sheet_comments(
                archive,rel_info,persons,ns,att_budget,sheet=sheet_label,report=conversions,max_attachments=att_cap,
            )
            if comments_ok:
                sheet_features.comments_imported=True
            else:
                sheet_features.relationships.comments=max(1,unreadable_cm)
        sheet_attachments=[]
        for coord in sorted(hyperlinks_by_coord.keys() | comments_by_coord.keys() | rich_text_by_coord.keys()):
            r,c=coord
            for akind,amap in (("comment",comments_by_coord),("hyperlink",hyperlinks_by_coord),("rich_text",rich_text_by_coord)):
                if coord in amap:
                    if len(sheet_attachments)<att_cap:
                        sheet_attachments.append({"row":r,"col":c,"kind":akind,"payload":amap[coord]})
                    else:
                        conversions.add(f"sheet.{akind}","omitted","Attachments exceed the per-sheet limit",sheet=sheet_label)
        # A whole-workbook preparation carries the sheet's charts, read by the streaming reader's rules, against the
        # shared allowance and workbook limit. A selection reads this sheet's charts alone, then rebases and shifts them.
        from .xlsx_charts import worksheet_drafts
        geom={}
        if import_geometry:
            from .geometry_interchange import XlsxSheetGeometryCollector, feed_xlsx_tree, resolve_workbook_visibilities
            from .xlsx_colors import ColorResolver
            raw_states=[s.get("state","visible") for s,k in zip(book.sheets,book.kinds) if k is None]
            visibilities=resolve_workbook_visibilities(names,raw_states,wide if position==0 else ConversionReport())
            colors=styles.colors
            collector=XlsxSheetGeometryCollector(sheet_label,colors,conversions,merge_budget=merge_budget,visibility=visibilities[position],styles=styles)
            feed_xlsx_tree(root,ns,collector)
            sheet_features.tab_colour_resolved=collector.tab_color_resolved
            geom=collector.finish()
            if context.spill_caches is not None:
                context.spill_caches.finish(geom)
            from .xlsx_validations import XlsxRules
            rules = XlsxRules(context, merge_budget)
            rules.read_tree(root)
            rules.finish(geom)
            from .xlsx_conditional import Reader
            conditional = Reader(context,merge_budget)
            for group in root.findall(f"{{{ns.main}}}conditionalFormatting"):
                for item in group.findall(f"{{{ns.main}}}cfRule"):
                    conditional.accept(item,group.get("sqref"))
            for group in root.findall("{*}extLst/{*}ext/{*}conditionalFormattings/{*}conditionalFormatting"):
                conditional.extension(group)
            conditional.finish(geom,sheet_features)
            # Standalone worksheet <autoFilter>
            af_el=root.find(f"{{{ns.main}}}autoFilter")
            if af_el is not None:
                from .xlsx_tables import parse_xlsx_auto_filter
                af=parse_xlsx_auto_filter(af_el,ns,conversions,sheet_label)
                if af is not None:
                    geom["auto_filter"]=af
                    sheet_features.auto_filter_imported=True
            # Worksheet <tableParts> matched against pre-read xl/tables/table*.xml
            if workbook_context is not None and sheet_features.table_part_rids:
                by_rid=workbook_context.get("tables_by_sheet_rid",{}).get(position,{})
                imported_tables=[]
                seen_tbl_names=set()
                placed_rects=[]
                for rid in sheet_features.table_part_rids:
                    tbl=by_rid.get(rid)
                    if tbl is None: continue
                    tk=fold_name(tbl["name"])
                    rect=(tbl["r1"],tbl["c1"],tbl["r2"],tbl["c2"])
                    if tk in seen_tbl_names or any(not (rect[2]<o[0] or rect[0]>o[2] or rect[3]<o[1] or rect[1]>o[3]) for o in placed_rects):
                        continue
                    seen_tbl_names.add(tk)
                    placed_rects.append(rect)
                    imported_tables.append(tbl)
                if imported_tables:
                    geom["sheet_tables"]=imported_tables
                    sheet_features.imported_table_count=len(imported_tables)
        if chart_parts is None: chart_parts=selection_charts(names,position,shift,sheet_label,checkpoint)
        drafts=worksheet_drafts(archive,part,position,sheet_label,chart_parts,conversions,sheet_features)
        records=[record for draft in drafts if (record:=chart_parts.collector.add(draft,names,conversions)) is not None]
        sheet_features.report(conversions,sheet_label)  # after the charts: a drawing that held only charts is not reported
        if shared_formulas and shared_formulas.groups: report.append("Shared formulas expand to explicit per-cell sources with relative/absolute reference translation; caches are discarded.")
        report.extend(STYLE_SCOPE_LINES)
        scope=list(report)
        def build(charts):
            # The report is read after the charts are fitted, so it names each chart left out for room.
            built={"cells":edits,"can_import":bool(edits) or bool(sheet_attachments),"issues":issues,
                   "sheet":sheet_label,"sheets":[s.get("name","") for s in sheets],"report":scope+conversions.lines(),"scope_lines":scope,
                   "report_entries":conversions.entries(),"totals":conversions.totals(),"stored_cells":count}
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
        require(len(encoded(result).encode())<=4*1024*1024,"READ_LIMIT","Spreadsheet preview exceeds 4 MiB")
        if sheet_names is not None:
            result["_conversions"]=conversions; result["_workbook"]=wide; result["_charts"]=records; result["_geometry"]=geom
            result["_attachments"]=sheet_attachments
        return result


def native_only_report(snapshot,charts=(),*,include_names=True):
    """Report lines for native-only objects omitted from this export, then the export's own chart lines `charts`."""
    report=[]
    if snapshot.get('native_views'):report.append('Views left out, because this file format cannot hold their SQL: '+', '.join(snapshot['native_views'])+'. To export the rows of a view, open the view and export it.')
    if include_names and snapshot.get('native_names'):report.append('Workbook names are native-only and omitted from this export: '+', '.join(snapshot['native_names']))
    if snapshot.get('native_bindings'):report.append('Event bindings are native-only and omitted from this export: '+', '.join(snapshot['native_bindings']))
    report.extend(charts)
    return report


WHOLE_EXPORT_CACHES="XLSX cell formulas omit cached results and request recalculation when opened."


def spreadsheet_export_scope(whole, selected_mode, formula_line):
    """Keep export choices distinct from import instructions and the per-entry report."""
    if whole:
        lines = ["All sheets from one consistent workbook state, including supported names, formatting and layout.",
                 "Code, queries, relationships and edit history stay in the native workbook."]
    else:
        lines = ["Selected cells at their original coordinates from one consistent workbook state.",
                 "Cell styles are mapped. Other sheets, code, queries, relationships, history and view preferences stay in the native workbook."]
    lines.append("Cell formulas become calculated values." if selected_mode == "values" else formula_line)
    lines.append("Native NULL becomes an empty cell.")
    return lines
TEMPORAL_EXPORT_LINE=("Typed dates/times export as ISO XLSX date cells with native precision. Supported numeric date formats are interpreted as serials on import. "
                      "Target readers may reduce subsecond precision; volatile functions recalculate using the target clock/timezone. Native civil arithmetic and "
                      "pre-March-1900/typed comparisons may differ from target serial semantics; choose values to freeze results.")
FUTURE_FUNCTIONS_LINE="Known modern functions use their _xlfn identifiers; target function/version support is required. Choose values for older targets."


def uses_future_prefix(source):
    """Whether exporting this formula source writes an _xlfn identifier."""
    return map_formula_functions(source,FUTURE_PREFIX)!=source


def export_report(head,catalog,future_functions,charts=(),*,include_names=True):
    """The fixed report lines of an XLSX export after its scope lines `head`, with its chart lines `charts`; the
    conversion report's lines follow them."""
    report=list(head)
    if catalog.get('native_omissions'):report.append('Native relational objects omitted from this sheet export: '+', '.join(catalog['native_omissions']))
    report.extend(native_only_report(catalog,charts,include_names=include_names))
    report.append(TEMPORAL_EXPORT_LINE)
    if future_functions:report.append(FUTURE_FUNCTIONS_LINE)
    return report


def blocked_values(snapshots,whole):
    """Refuse a values export when a cell has no current, error-free value, naming the first 100 such cells."""
    blocked=[(f"{sheet['name']}!" if whole else "")+address(cell["row"],cell["col"])
             for sheet in snapshots for cell in sheet["cells"] if cell.get("calculation")!="current"]
    if blocked:
        shown=", ".join(blocked[:100])+(f" and {len(blocked)-100:,} more" if len(blocked)>100 else "")
        raise EngineError("CALCULATION_ERROR",f"Values export requires current, error-free values; {len(blocked):,} "
                          f"cell{'' if len(blocked)==1 else 's'} have none: {shown}. Correct them or export formulas",
                          cells=blocked[:100],blocked_count=len(blocked))


def export_cell(cell,style,*,sheet,mode,report,whole,bounds=None,names=None,defined_names=None,sheet_tables=None,arrays=None):
    """The <c> element of one native cell at style index `style` (or omitted when `style is None` to inherit row/col defaults). Both XLSX exporters write exactly this element.

    `whole` is whole-workbook scope, where `names` are the exported sheet names and every stored formula is written
    (whole_formula_to_xlsx); a selection checks references against `bounds`."""
    attrs={"r":address(cell["row"],cell["col"])}
    if style is not None:
        attrs["s"]=str(style)
    out=ET.Element("c",**attrs)
    if cell.get("kind")=="spilled" and mode=="formulas":
        return out
    if cell["kind"]=="unmaintained" and mode=="formulas":
        node(out,"f",unmaintained_formula(cell,sheet,report,whole)[1:])
    elif cell["kind"]=="formula" and mode=="formulas":
        formula=node(out,"f",(whole_formula_to_xlsx(cell,sheet,report,names,defined_names=defined_names,sheet_tables=sheet_tables) if whole else native_formula_to_xlsx(cell["source"],bounds))[1:])
        if arrays is not None: arrays.mark(out,formula,cell["source"])
    elif cell["kind"]=="error":
        out.set("t","e"); node(out,"v",cell["source"])
    else:
        require(cell.get("calculation")=="current","CALCULATION_ERROR","Values export requires current, error-free values")
        value=cell.get("value")
        temporal_kind=cell.get("value_kind",cell.get("kind"))
        if isinstance(value,Temporal) or temporal_kind in ("date","time","datetime"):
            value=Temporal(str(value),value.kind if isinstance(value,Temporal) else temporal_kind)
            out.set("t","d");node(out,"v",str(value))
        elif type(value) is bool: out.set("t","b"); node(out,"v","1" if value else "0")
        elif type(value) in (int,float): node(out,"v",str(value))
        elif value is not None:
            require(len(value.encode("utf-16-le"))//2<=32767,"LIMIT","XLSX text exceeds Excel's 32,767-character cell limit")
            out.set("t","inlineStr")
            rt=cell.get("rich_text") if cell.get("kind")=="text" else None
            if rt:
                from .xlsx_attachments import xlsx_inline_string_element
                out.append(xlsx_inline_string_element(value,rt))
            else:
                inline=node(out,"is")
                node(inline,"t",text_encode(value),**{"xml:space":"preserve"})
    return out


def package_parts(names,extra=(),overrides=(),*,hidden_sheets=None,defined_names=None,workbook_rels=(),default_types=()):
    """The content types, package relationships, workbook and workbook relationships of an export of sheets `names`,
    then the `extra` (name, element) parts, whose content types `overrides` lists as (part name, content type).

    Worksheets are xl/worksheets/sheet<N>.xml and the stylesheet xl/styles.xml; the workbook requests full recalculation on load."""
    workbook=ET.Element("workbook",xmlns=S,**{"xmlns:r":R})
    if hidden_sheets and hidden_sheets[0]:
        active=next((idx for idx,hid in enumerate(hidden_sheets) if not hid),0)
        node(node(workbook,"bookViews"),"workbookView",activeTab=str(active))
    sheets=node(workbook,"sheets")
    for index,name in enumerate(names,1):
        sheet_attrs={"name":name,"sheetId":str(index),"r:id":"rId"+str(index)}
        if hidden_sheets and index-1<len(hidden_sheets) and hidden_sheets[index-1]:
            sheet_attrs["state"]="hidden"
        node(sheets,"sheet",**sheet_attrs)
    if defined_names:
        from .xlsx_tables import xlsx_defined_names_element
        dn_el=xlsx_defined_names_element(defined_names,names)
        if dn_el is not None: workbook.append(dn_el)
    node(workbook,"calcPr",fullCalcOnLoad="1",forceFullCalc="1")
    relationships=ET.Element("Relationships",xmlns=P)
    for index in range(1,len(names)+1): node(relationships,"Relationship",Id="rId"+str(index),Type=R+"/worksheet",Target=f"worksheets/sheet{index}.xml")
    node(relationships,"Relationship",Id="styles",Type=R+"/styles",Target="styles.xml")
    from .xlsx_charts import CHART_TYPE, chart_theme
    if any(kind == CHART_TYPE for _, kind in overrides):
        extra = [*extra, ("xl/theme/theme1.xml", chart_theme())]
        overrides = [*overrides, ("xl/theme/theme1.xml", "application/vnd.openxmlformats-officedocument.theme+xml")]
        node(relationships,"Relationship",Id="theme",Type=R+"/theme",Target="theme/theme1.xml")
    for rid,rel_type,target in workbook_rels:
        node(relationships,"Relationship",Id=rid,Type=rel_type,Target=target)
    mainrels=ET.Element("Relationships",xmlns=P)
    node(mainrels,"Relationship",Id="rId1",Type=R+"/officeDocument",Target="xl/workbook.xml")
    types=ET.Element("Types",xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    node(types,"Default",Extension="rels",ContentType="application/vnd.openxmlformats-package.relationships+xml")
    node(types,"Default",Extension="xml",ContentType="application/xml")
    for ext,ctype in default_types:
        node(types,"Default",Extension=ext,ContentType=ctype)
    node(types,"Override",PartName="/xl/workbook.xml",ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml")
    for index in range(1,len(names)+1): node(types,"Override",PartName=f"/xl/worksheets/sheet{index}.xml",ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml")
    node(types,"Override",PartName="/xl/styles.xml",ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml")
    for name,kind in overrides: node(types,"Override",PartName="/"+name,ContentType=kind)
    return [("[Content_Types].xml",types),("_rels/.rels",mainrels),("xl/workbook.xml",workbook),("xl/_rels/workbook.xml.rels",relationships),*extra]


def xlsx_export(snapshot,request):
    selected_mode=mode(request)
    require(selected_mode!="mixed","INVALID_ARGUMENT","mode mixed applies to import; export formulas or values")
    whole="sheets" in snapshot
    snapshots=export_temporal_styles(snapshot["sheets"] if whole else [{**snapshot,"name":"Sheet1"}])
    names=validate_sheet_names([s["name"] for s in snapshots])
    if selected_mode=="values": blocked_values(snapshots,whole)
    head=spreadsheet_export_scope(whole, selected_mode, WHOLE_EXPORT_CACHES)
    from .export_charts import fit, snapshot_charts
    from .xlsx_charts import chart_part
    found=ConversionReport()
    if snapshot.get("omitted_conditional_formats"):
        found.add("sheet.feature", "omitted", "conditional_formatting", sheet=snapshot["conditional_sheet"],
                  count=snapshot["omitted_conditional_formats"])
    if snapshot.get("omitted_validations"):
        found.add("sheet.feature", "omitted", "data_validation", sheet=snapshot["validation_sheet"],
                  count=snapshot["omitted_validations"])
    built,left_out=snapshot_charts(snapshot,chart_part,found)
    # Charts are written only as far as the file and its response stay within the size limits the cells are held to.
    return fit(built,lambda kept:_xlsx_file(snapshot,snapshots,names,selected_mode,whole,head,found,left_out,built,kept))


def _xlsx_file(snapshot,snapshots,names,selected_mode,whole,head,found,left_out,built,kept):
    """The export result holding the built charts `kept`; the other charts of `built` are reported as left out for size."""
    from .export_charts import lines as chart_lines, oversize, package as package_charts
    from .xlsx_charts import package as chart_package
    from .xlsx_tables import xlsx_auto_filter_element, xlsx_package_tables, xlsx_table_parts_element
    conversions=ConversionReport(); conversions.merge(found)
    left_out+=oversize(built[len(kept):],conversions)
    (chart_parts,drawings,overrides),written=package_charts(kept,lambda pairs,notes:chart_package(pairs,names),([],{},[]),conversions)
    left_out+=len(kept)-len(written)
    from .name_export import export_names
    defined_names=export_names(snapshot.get("defined_names"), names, conversions, "xlsx") if whole else []
    sheet_tables_map=snapshot.get("sheet_tables") or {} if whole else {}
    auto_filters_map=snapshot.get("auto_filters") or {} if whole else {}
    tables_by_idx={idx:sheet_tables_map[sname] for idx,sname in enumerate(names,1) if sheet_tables_map.get(sname)}
    table_parts,table_rids,table_overrides=xlsx_package_tables(tables_by_idx,chart_parts,overrides) if whole else ([],{},[])
    all_extra=list(chart_parts)+table_parts
    all_overrides=list(overrides)+table_overrides
    table_admission_map={fold_name(t["name"]):{**t,"sheet":sname} for sname,tbls in sheet_tables_map.items() for t in tbls} if whole else None
    wb_defined_set={fold_name(d["name"]) for d in defined_names if d.get("scope_sheet") is None}
    scoped_defined_map={}
    for d in defined_names:
        sc=d.get("scope_sheet")
        if sc is not None: scoped_defined_map.setdefault(fold_name(sc),set()).add(fold_name(d["name"]))
    report=export_report(head,snapshot,selected_mode=="formulas" and any(uses_future_prefix(c["source"]) for sheet in snapshots for c in sheet["cells"] if c["kind"]=="formula"),
                         chart_lines(len(written),left_out),include_names=not whole)
    from .xlsx_attachments import XlsxAttachmentsWriter
    from .xlsx_styles import StyleTable, stylesheet
    from .styles import SheetStylesIndex
    from .geometry_interchange import xlsx_iter_row_meta, xlsx_merge_cells_element, xlsx_row_attrs, xlsx_sheet_prefix_elements
    style_table=StyleTable(report=conversions)
    att_writer=XlsxAttachmentsWriter(all_extra)
    arrays=ArrayWriter()
    geometries=[s.get("geometry") or {} for s in snapshots] if whole else [{} for _ in snapshots]
    hidden_sheets=[(g.get("properties") or {}).get("visibility")=="hidden" for g in geometries] if whole else None
    worksheets=[]
    estimated_row_bytes=0
    for index,(sheet,geom) in enumerate(zip(snapshots,geometries),1):
        if selected_mode == "formulas":
            arrays.begin_sheet(sheet.get("fixed_arrays", ()), None if whole else sheet.get("range"))
        sheet_hyperlinks=[]
        sheet_comments=[]
        for cell in sheet["cells"]:
            if "hyperlink" in cell: sheet_hyperlinks.append((cell["row"],cell["col"],cell["hyperlink"]))
            if "comment" in cell: sheet_comments.append((cell["row"],cell["col"],cell["comment"]))
        hl_el,legacy_rid=att_writer.finish_sheet(index,sheet_hyperlinks,sheet_comments)
        need_rel=(index in drawings or index in table_rids or legacy_rid is not None
                  or any(hl["target_kind"]!="location" for _,_,hl in sheet_hyperlinks))
        root=ET.Element("worksheet",xmlns=S,**({"xmlns:r":R} if need_rel else {}))
        for prefix_el in xlsx_sheet_prefix_elements(geom,style_table=style_table):
            root.append(prefix_el)
        data=node(root,"sheetData")
        meta_iter=iter(xlsx_iter_row_meta(geom.get("presentation"),geom.get("sheet_styles")))
        style_idx=SheetStylesIndex(geom.get("sheet_styles")) if whole else None
        vis_names=(wb_defined_set | scoped_defined_map.get(fold_name(sheet["name"]),set())) if whole else None
        next_meta=next(meta_iter,None)
        current=None
        row=None
        for cell in sheet["cells"]:
            if selected_mode=="formulas" and cell.get("kind")=="spilled" and not cell.get("style"):
                continue
            if cell.get("kind")=="blank" and not cell.get("style"):
                continue
            r=cell["row"]
            if r!=current:
                while next_meta is not None and next_meta[0]<r:
                    estimated_row_bytes+=28
                    require(estimated_row_bytes<=MAX_EXPANDED,"LIMIT","Expanded XLSX export exceeds 16 MiB")
                    node(data,"row",**xlsx_row_attrs(*next_meta,style_table=style_table))
                    next_meta=next(meta_iter,None)
                if next_meta is not None and next_meta[0]==r:
                    row_attrs=xlsx_row_attrs(*next_meta,style_table=style_table)
                    next_meta=next(meta_iter,None)
                else:
                    row_attrs={"r":str(r)}
                current=r; row=node(data,"row",**row_attrs)
            raw_style=cell.get("style",{})
            if not whole:
                cell_s=style_table.index(cell.get("effective_style",raw_style))
            elif style_idx:
                r_def=style_idx.row_style(r); c_def=style_idx.col_style(cell["col"])
                if not raw_style and not (r_def and c_def):
                    cell_s=None if (r_def or c_def) else 0
                else:
                    eff,_=style_idx.effective(r,cell["col"],raw_style)
                    cell_s=style_table.index(eff)
            else:
                cell_s=style_table.index(raw_style)
            row.append(export_cell(cell,cell_s,sheet=sheet["name"],mode=selected_mode,report=conversions,
                                   whole=whole,bounds=sheet.get("range"),names=names,
                                   defined_names=vis_names,sheet_tables=table_admission_map,arrays=arrays))
        arrays.finish_sheet()
        while next_meta is not None:
            estimated_row_bytes+=28
            require(estimated_row_bytes<=MAX_EXPANDED,"LIMIT","Expanded XLSX export exceeds 16 MiB")
            node(data,"row",**xlsx_row_attrs(*next_meta,style_table=style_table))
            next_meta=next(meta_iter,None)
        af=auto_filters_map.get(sheet["name"])
        if af is not None: root.append(xlsx_auto_filter_element(af))
        merge_el=xlsx_merge_cells_element(geom.get("merges"))
        if merge_el is not None: root.append(merge_el)
        from . import xlsx_conditional
        root.extend(xlsx_conditional.elements(geom,style_table,sheet["name"],conversions))
        from .xlsx_validations import elements
        regular, extensions = elements(geom, sheet["name"], conversions)
        if regular is not None: root.append(regular)
        if hl_el is not None: root.append(hl_el)
        if index in drawings: node(root,"drawing",**{"r:id":drawings[index]})
        if legacy_rid is not None: node(root,"legacyDrawing",**{"r:id":legacy_rid})
        tp_el=xlsx_table_parts_element(table_rids.get(index))
        if tp_el is not None: root.append(tp_el)
        if extensions is not None: root.append(extensions)
        worksheets.append(root)
    att_parts,att_overrides,wb_rels,default_types=att_writer.finalize()
    all_extra=all_extra+att_parts
    all_overrides=all_overrides+att_overrides
    arrays.append_parts(all_extra,all_overrides,wb_rels,S,R)
    styles=xlsx_conditional.stylesheet(stylesheet(style_table.styles,report=conversions),style_table)
    output=io.BytesIO()
    with zipfile.ZipFile(output,"w",compression=zipfile.ZIP_DEFLATED) as archive:
        # The chart, table and attachment parts count against the expanded size with every other part.
        parts=package_parts(names,all_extra,all_overrides,hidden_sheets=hidden_sheets,defined_names=defined_names,
                            workbook_rels=wb_rels,default_types=default_types)+[("xl/styles.xml",styles)]
        parts.extend((f"xl/worksheets/sheet{index}.xml",part) for index,part in enumerate(worksheets,1))
        payload=[(name,xml(part)) for name,part in parts]
        require(sum(len(data) for _,data in payload)<=MAX_EXPANDED,"LIMIT","Expanded XLSX export exceeds 16 MiB")
        for name,data in payload: archive.writestr(name,data)
    result={"file_base64":base64.b64encode(output.getvalue()).decode(),"state":snapshot["state"],"report":report+conversions.lines(),
            "scope_lines":list(report),"report_entries":conversions.entries()}
    require(len(encoded(result).encode())<=4*1024*1024,"READ_LIMIT","Export response exceeds 4 MiB")
    return result


def import_edits(preview,row=1,col=1):
    """Offset reviewed sparse inputs once; the caller submits one managed edit."""
    require(preview.get("can_import") is True,"IMPORT_BLOCKED","Correct import issues before Apply")
    edits=[]
    for original in preview["cells"]:
        item={**original,"row":original["row"]+row-1,"col":original["col"]+col-1}
        integer(item["row"],1,1048576,"destination row")
        integer(item["col"],1,16384,"destination column")
        if item["kind"]=="formula" and (row,col)!=(1,1):
            try: item["source"]=translate(item["source"],row-1,col-1)
            except FormulaError as error: raise EngineError("UNSUPPORTED_FORMULA",f"Formula at row {original['row']}, column {original['col']} cannot be moved to another destination: {error}") from error
        typed({**item,"style":{}})
        edits.append(item)
    return edits


def import_attachments(items,row=1,col=1):
    """Offset reviewed selection-scope attachments by (row-1, col-1), validating destination coordinates."""
    shifted=[]
    dr,dc=row-1,col-1
    for item in items:
        r=integer(item["row"]+dr,1,1048576,"destination row")
        c=integer(item["col"]+dc,1,16384,"destination column")
        shifted.append({**item,"row":r,"col":c})
    return shifted


def fold_name(name):
    # SQLite NOCASE is ASCII-only, unlike str.casefold().
    return name.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"))


def validate_sheet_names(names,limit=64):
    from .engine import Workbook
    require(0<len(names)<=limit,"LIMIT",f"Provide 1-{limit} sheets")
    for name in names:
        Workbook.check_name(name)
        require(not any(ord(c) in (65534,65535) for c in name),"INVALID_NAME","Sheet names contain characters unavailable in spreadsheet XML")
        require(name.strip() and not name.startswith("'") and not name.endswith("'"),"INVALID_NAME","Spreadsheet sheet names cannot be blank or start/end with apostrophes")
    require(len({fold_name(n) for n in names})==len(names),"INVALID_NAME","Duplicate sheet names are unavailable")
    return names


def workbook_report():
    return ["All sheets, names, stored inputs and mapped direct cell styles from one consistent workbook state.",
            "Whole-workbook import replaces sheets only in an empty destination, or adds them after the existing sheets when no name collides, as one atomic operation; history is cleared. Required handlers reject until structure events are defined.",
            "Code, queries, relationships, history, dimensions, view state and unsupported spreadsheet features are omitted. No code activates; retain the native/source file."]


def preparation_scope(request):
    value=request.get("scope","selection")
    require(value in ("selection","workbook"),"INVALID_ARGUMENT","scope must be selection or workbook")
    return value


# What a bounded preview keeps free of chart records for the report entries of the charts it leaves out.
CHART_REPORT_ROOM=64*1024


def chart_reader(names,checkpoint,accept=None):
    """The chart reading of one bounded preparation (import_charts.ChartParts) over its worksheet names, with its
    collector. `accept` is the collector's: what a one-sheet preview does to each record before it counts."""
    from .import_charts import ChartParts, Collector
    return ChartParts(collector=Collector(accept=accept),sheet_names=names,checkpoint=lambda:checkpoint(0,"Reading charts"))


def selection_charts(names,position,shift,sheet_label,checkpoint):
    """The chart reader of a one-sheet preview: each record is rebased to the selected sheet and shifted with the
    cells before it counts toward the chart limit, so a chart the selection drops takes no other chart's place."""
    from .import_charts import rebase
    return chart_reader(names,checkpoint,lambda record,report:rebase(record,position,shift[0]+1,shift[1]+1,sheet_label,report))


# What an apply request holds besides its cells and charts: action, sheet, operation id, expected state and label.
APPLY_ENVELOPE=4096


def _request_size(value):
    """The bytes `value` takes in a client's request: the SDK sends spaced, ASCII-escaped JSON, the largest form in use."""
    return len(json.dumps(value,allow_nan=False).encode())


def _apply_cells(edits,request):
    """The cells a one-sheet import sends for `edits`: offset to the request's destination, as import_edits offsets them."""
    if not edits: return []
    return import_edits({"can_import":True,"cells":edits},integer(request.get("row",1),1,1048576,"row"),integer(request.get("col",1),1,16384,"col"))


def fit_charts(build,records,sheet_names,conversions,apply_cells=None,limit=4*1024*1024):
    """`build(records)` with the leading chart records that fit beside everything else it holds. The cells and
    their report come first: a preview that fits without charts is never refused because of them. `apply_cells` are
    the cells a one-sheet import then sends with its charts in one request of the same limit; the charts must fit
    beside them too, so the reviewed import can be applied."""
    from .import_charts import fit
    if not records: return build(records)
    room=limit-len(encoded(build([])).encode())-CHART_REPORT_ROOM
    if apply_cells is not None: room=min(room,limit-_request_size(apply_cells)-APPLY_ENVELOPE)
    return build(fit(records,max(room,0),sheet_names,conversions,lambda record:_request_size(record)+2))


def prepare_workbook(request,checkpoint,names,prepare,indexes=None,scope=(),*,workbook_context=None,extra_report=None):
    """`indexes` are the sheet_index of each name (by default 1, 2, ...): a package's sheets that are not imported
    (XLSX chart, dialog and macro sheets) take no name but keep their place in the index. `scope` are the format's
    fixed report lines after workbook_report(); the result's report is those scope lines, then one line per entry.
    Each sheet's charts are converted against one workbook limit and read against one chart allowance, carried as
    workbook_charts and listed in charts."""
    from .import_charts import summary
    from .geometry_interchange import MergeBudget
    validate_sheet_names(names)
    require(request.get("row",1)==1 and request.get("col",1)==1,"INVALID_ARGUMENT","Whole-workbook import uses original coordinates")
    require(names,"INVALID_SPREADSHEET","Workbook has no sheets")
    result={"scope":"workbook","workbook_sheets":[],"stored_cells":0,"issues":[],"can_import":True,"workbook_charts":[]}
    defined_names=list(workbook_context.get("defined_names") or []) if workbook_context else []
    if defined_names:
        result["workbook_names"]=defined_names
    conversions=ConversionReport()
    if extra_report is not None: conversions.merge(extra_report)
    chart_parts=chart_reader(names,checkpoint)
    merge_budget=MergeBudget()
    size=0
    for index,name in enumerate(names,1):
        checkpoint(index-1,"Reading sheet "+name)
        kwargs={"sheet_names":names,"chart_parts":chart_parts,"merge_budget":merge_budget}
        if workbook_context is not None: kwargs["workbook_context"]=workbook_context
        part=prepare({**request,"scope":"selection","sheet_index":indexes[index-1] if indexes else index},checkpoint,**kwargs)
        result["workbook_charts"]+=part.pop("_charts")
        geom=part.pop("_geometry",{})
        sheet_atts=part.pop("_attachments",[])
        # Every sheet's preparation reads the same workbook features; they are reported once, first.
        wide=part.pop("_workbook")
        if index==1: first=wide
        conversions.merge(part.pop("_conversions"))
        result["stored_cells"]+=part["stored_cells"]
        require(result["stored_cells"]<=MAX_CELLS,"LIMIT","Whole-workbook import exceeds 10,000 stored cells")
        size+=(len(encoded(part["cells"]).encode())
               +(len(encoded(geom).encode()) if geom else 0)
               +(len(encoded(sheet_atts).encode()) if sheet_atts else 0))
        require(size<=3*1024*1024,"READ_LIMIT","Workbook input payload exceeds 3 MiB")
        sheet_entry={"name":name,"cells":part["cells"]}
        if geom: sheet_entry["geometry"]=geom
        if sheet_atts: sheet_entry["attachments"]=sheet_atts
        result["workbook_sheets"].append(sheet_entry)
    # An ODS preparation gives its workbook features as a function, read once every sheet's charts have been.
    conversions.merge(first() if callable(first) else first)
    # Sheets whose cells all degraded or were skipped are still created; their details are itemized here.
    result["scope_lines"]=workbook_report()+list(scope)
    def build(charts):
        return {**result,"workbook_charts":charts,"report":result["scope_lines"]+conversions.lines(),
                "report_entries":conversions.entries(),"totals":conversions.totals(),"charts":summary(charts,names)}
    result=fit_charts(build,result["workbook_charts"],names,conversions)
    require(len(encoded(result).encode())<=4*1024*1024,"READ_LIMIT","Workbook preview exceeds 4 MiB")
    return result


def xlsx_preview(request,checkpoint=lambda completed,phase:None):
    if preparation_scope(request)!="workbook": return _xlsx_preview(request,checkpoint)
    from .xlsx_stream import ByteBudget
    from .xlsx_tables import parse_xlsx_defined_names, read_xlsx_workbook_tables
    with package(request) as archive:
        book=read_book(archive,import_geometry=True)
        worksheets=book.worksheets()
        if book.sheets and not worksheets:
            # Only chart, dialog or macro sheets: nothing to import. As for any workbook without sheets, Apply is refused.
            result={"scope":"workbook","workbook_sheets":[],"stored_cells":0,"can_import":False,
                    "issues":["The workbook has no worksheets; its other sheets are not imported"],
                    "report":workbook_report()+book.report.lines(),"scope_lines":workbook_report(),"report_entries":book.report.entries(),"totals":book.report.totals(),
                    "charts":[],"workbook_charts":[]}
            return result
        array_indexes=_array_indexes(archive,book,mode(request))
        ws_names=[name for _,name in worksheets]
        ws_indexes=[index for index,_ in worksheets]
        ws_index_map={orig_idx:pos for pos,orig_idx in enumerate(i for i,k in enumerate(book.kinds) if k is None)}
        wb_report=ConversionReport()
        defined_names,_=parse_xlsx_defined_names(book.workbook,book.ns,ws_names,ws_index_map,wb_report)
        sheet_parts=[worksheet_path(book.mapping,book.sheets[index-1],book.ns) for index in ws_indexes]
        wb_budget=ByteBudget(MAX_EXPANDED)
        from .xlsx_attachments import read_xlsx_persons
        persons=read_xlsx_persons(archive,book.relationships,book.ns,wb_budget)
        tables_by_sheet_rid,table_map=read_xlsx_workbook_tables(
            archive,sheet_parts,book.ns,wb_budget,ws_names,defined_names,wb_report,
        )
    wb_ctx={"array_indexes":array_indexes,"defined_names":defined_names,"tables_by_sheet_rid":tables_by_sheet_rid,"table_map":table_map,"persons":persons,"budget":wb_budget}
    return prepare_workbook(request,checkpoint,ws_names,_xlsx_preview,ws_indexes,workbook_context=wb_ctx,extra_report=wb_report)
