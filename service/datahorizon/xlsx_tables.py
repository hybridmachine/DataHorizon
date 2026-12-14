# SPDX-License-Identifier: GPL-3.0-only
"""XLSX parsing/writing and shared native import/export helpers for v13 defined names, Excel tables, and AutoFilter."""
import copy
import posixpath
import re
import uuid
import xml.etree.ElementTree as ET

from . import geometry, names as names_mod, relational, sheet_tables as st_mod
from .conversion_report import SHEET_FEATURE, WORKBOOK_FEATURE
from .engine import EngineError, MAX_COLS, MAX_ROWS, encoded, integer, require
from .formula import FormulaError, address, column_name, coordinates, rename_sheet_references
from .formulas.refs import ADDRESS, parse_ref_endpoint
from .xlsx_features import local, relationships_path
from .xlsx_future_functions import PREFIX as FUTURE_PREFIX, strip_prefix

TABLE_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

_CUSTOM_OP_IMPORT = {
    None: "=",
    "equal": "=",
    "notEqual": "<>",
    "lessThan": "<",
    "lessThanOrEqual": "<=",
    "greaterThan": ">",
    "greaterThanOrEqual": ">=",
}
_CUSTOM_OP_EXPORT = {
    "=": "equal",
    "<>": "notEqual",
    "<": "lessThan",
    "<=": "lessThanOrEqual",
    ">": "greaterThan",
    ">=": "greaterThanOrEqual",
}
_PRINT_BUILTIN_NAMES = frozenset({"_xlnm.print_area", "_xlnm.print_titles"})
_FILTER_BUILTIN_NAME = "_xlnm._filterdatabase"
_MAX_FORMULA_BYTES = 8_192
_MAX_COMMENT_CHARS = 1_024
_PURE_ABS_ADDR = re.compile(r"\$([A-Za-z]{1,3})\$([1-9][0-9]*)\Z")


def _fold(text):
    return text.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))


def _has_control(text):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _has_formula_control(text):
    return any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) in (127, 65534, 65535) for ch in text)


def _parse_a1_rect(ref_text):
    if not isinstance(ref_text, str) or not ref_text:
        return None
    parts = ref_text.split(":")
    if len(parts) > 2:
        return None
    try:
        r1, c1 = coordinates(parts[0])
        r2, c2 = coordinates(parts[-1])
    except FormulaError:
        return None
    if r1 > r2:
        r1, r2 = r2, r1
    if c1 > c2:
        c1, c2 = c2, c1
    return r1, c1, r2, c2


def _parse_pure_absolute_range(body, sheet_lookup):
    """If ``body`` is a pure single-sheet fully-absolute A1 cell/range on an imported sheet, return (sheet_pos, r1, c1, r2, c2)."""
    if not body or "!" not in body:
        return None
    # Split range endpoints while respecting quoted sheet names, rejecting operators/delimiters only outside quotes.
    disallowed = frozenset((",", "(", ")", "[", "]", "+", "-", "*", "/", "=", "<", ">", "&", "^", '"', " "))
    pieces = []
    in_quote = False
    start = 0
    idx = 0
    while idx < len(body):
        ch = body[idx]
        if ch == "'":
            if in_quote and idx + 1 < len(body) and body[idx + 1] == "'":
                idx += 2
                continue
            in_quote = not in_quote
        elif not in_quote:
            if ch in disallowed:
                return None
            if ch == ":":
                pieces.append(body[start:idx])
                start = idx + 1
        idx += 1
    if in_quote:
        return None
    pieces.append(body[start:])
    if not (1 <= len(pieces) <= 2):
        return None
    try:
        s1, s1_last, k1, r1, c1 = parse_ref_endpoint(pieces[0])
    except FormulaError:
        return None
    if s1 is None or s1_last is not None or k1 != "cell":
        return None
    body1 = pieces[0].rsplit("!", 1)[1]
    if _PURE_ABS_ADDR.fullmatch(body1) is None:
        return None
    pos = sheet_lookup.get(_fold(s1))
    if pos is None:
        return None
    if len(pieces) == 1:
        return pos, r1, c1, r1, c1
    try:
        s2, s2_last, k2, r2, c2 = parse_ref_endpoint(pieces[1])
    except FormulaError:
        return None
    if s2_last is not None or k2 != "cell":
        return None
    if s2 is not None and _fold(s2) != _fold(s1):
        return None
    body2 = pieces[1].rsplit("!", 1)[-1]
    if _PURE_ABS_ADDR.fullmatch(body2) is None:
        return None
    if r1 > r2:
        r1, r2 = r2, r1
    if c1 > c2:
        c1, c2 = c2, c1
    return pos, r1, c1, r2, c2


def parse_xlsx_defined_names(workbook, ns, sheet_names, worksheet_index_map, report):
    """Parse ``<workbook>/<definedNames>`` into normalized import-stage records.

    ``worksheet_index_map`` maps 0-based OOXML ``<sheet>`` index -> 0-based imported worksheet position.
    Returns ``(records, omitted_count)``.
    """
    main = "{" + ns.main + "}"
    container = workbook.find(main + "definedNames")
    if container is None:
        return [], 0
    sheet_lookup = {_fold(name): pos for pos, name in enumerate(sheet_names)}
    records = []
    seen = set()
    omitted = 0
    for item in container:
        if item.tag != main + "definedName":
            continue
        raw_name = item.get("name", "")
        lowered = raw_name.lower()
        local_raw = item.get("localSheetId")
        scope_pos = None
        if local_raw is not None:
            if not re.fullmatch(r"[0-9]{1,8}", local_raw):
                omitted += 1
                continue
            scope_pos = worksheet_index_map.get(int(local_raw))
            if scope_pos is None:
                if lowered in _PRINT_BUILTIN_NAMES:
                    continue
                if lowered == _FILTER_BUILTIN_NAME:
                    continue
                omitted += 1
                continue
        if lowered in _PRINT_BUILTIN_NAMES:
            if scope_pos is not None:
                report.add(SHEET_FEATURE, "omitted", "page_setup", sheet=sheet_names[scope_pos])
            else:
                report.add(SHEET_FEATURE, "omitted", "page_setup")
            continue
        if lowered == _FILTER_BUILTIN_NAME:
            continue
        if lowered.startswith("_xlnm."):
            omitted += 1
            continue
        if not names_mod.valid_name(raw_name, v13=True):
            omitted += 1
            continue
        key = (scope_pos, lowered)
        if key in seen or len(records) >= names_mod.MAX_NAMES:
            omitted += 1
            continue
        body = (item.text or "").strip()
        if not body:
            omitted += 1
            continue
        if body.startswith("="):
            body = body[1:].strip()
        if not body:
            omitted += 1
            continue
        native_formula = strip_prefix("=" + body)
        native_body = native_formula[1:]
        hidden = item.get("hidden", "0") in ("1", "true")
        comment = item.get("comment")
        if comment is not None:
            if not isinstance(comment, str) or len(comment) > _MAX_COMMENT_CHARS or _has_control(comment):
                comment = None
            elif not comment:
                comment = None
        pure = _parse_pure_absolute_range(native_body, sheet_lookup)
        if pure is not None:
            sheet_pos, r1, c1, r2, c2 = pure
            rec = {
                "name": raw_name,
                "kind": "range",
                "sheet_pos": sheet_pos,
                "row1": r1,
                "col1": c1,
                "row2": r2,
                "col2": c2,
                "scope_sheet_pos": scope_pos,
                "hidden": hidden,
            }
            if comment is not None:
                rec["comment"] = comment
            records.append(rec)
            seen.add(key)
        else:
            if len(native_formula.encode("utf-8", "surrogatepass")) > _MAX_FORMULA_BYTES or _has_formula_control(native_formula):
                omitted += 1
                continue
            rec = {
                "name": raw_name,
                "kind": "expression",
                "formula": native_formula,
                "scope_sheet_pos": scope_pos,
                "base_sheet_pos": scope_pos,
                "base_row": 1,
                "base_col": 1,
                "hidden": hidden,
            }
            if comment is not None:
                rec["comment"] = comment
            records.append(rec)
            seen.add(key)
    if omitted:
        report.add(WORKBOOK_FEATURE, "omitted", "defined_names", count=omitted)
    return records, omitted


def visible_names_for_sheet(defined_names, sheet_pos):
    """Set of folded defined-name identifiers visible on ``sheet_pos``."""
    return frozenset(
        _fold(item["name"])
        for item in (defined_names or ())
        if item.get("scope_sheet_pos") in (None, sheet_pos)
    )


def _parse_filter_scalar(val):
    if val is None:
        return None
    if not isinstance(val, str):
        return val
    stripped = val.strip()
    if stripped == "":
        return ""
    try:
        if re.fullmatch(r"[+-]?[0-9]+", stripped):
            return int(stripped)
        num = float(stripped)
        if num == num and abs(num) != float("inf"):
            return num
    except (ValueError, OverflowError):
        pass
    return val


def parse_xlsx_auto_filter(af_el, ns, report, sheet_label):
    """Parse an OOXML ``<autoFilter>`` element into ``{r1, c1, r2, c2, filters}`` or ``None``."""
    if af_el is None:
        return None
    rect = _parse_a1_rect(af_el.get("ref", ""))
    if rect is None:
        return None
    r1, c1, r2, c2 = rect
    main = "{" + ns.main + "}"
    filters = []
    approx_reasons = set()
    for fc in af_el:
        if fc.tag != main + "filterColumn":
            if local(fc.tag) == "sortState":
                approx_reasons.add("AutoFilter sortState is approximated")
            continue
        col_id_raw = fc.get("colId", "")
        if not re.fullmatch(r"[0-9]{1,6}", col_id_raw):
            approx_reasons.add("Malformed AutoFilter column index omitted")
            continue
        col = c1 + int(col_id_raw)
        if not (c1 <= col <= c2):
            approx_reasons.add("Out-of-range AutoFilter column omitted")
            continue
        for child in fc:
            tag = local(child.tag)
            if tag == "filters":
                vals = [f.get("val") for f in child if local(f.tag) == "filter" and f.get("val") is not None]
                has_blank = child.get("blank") in ("1", "true")
                has_dates = any(local(f.tag) == "dateGroupItem" for f in child)
                if has_dates:
                    approx_reasons.add("AutoFilter date-group filter approximated")
                if len(vals) == 1 and not has_blank and not has_dates:
                    if len(filters) < st_mod.MAX_FILTER_CRITERIA:
                        filters.append({"col": col, "op": "=", "value": _parse_filter_scalar(vals[0])})
                elif len(vals) == 0 and has_blank and not has_dates:
                    if len(filters) < st_mod.MAX_FILTER_CRITERIA:
                        filters.append({"col": col, "op": "=", "value": None})
                elif vals or has_blank:
                    if vals and len(filters) < st_mod.MAX_FILTER_CRITERIA:
                        filters.append({"col": col, "op": "=", "value": _parse_filter_scalar(vals[0])})
                    approx_reasons.add("Multi-value AutoFilter criteria approximated")
            elif tag == "customFilters":
                is_and = child.get("and") in ("1", "true")
                cf_items = [c for c in child if local(c.tag) == "customFilter"]
                if len(cf_items) > 1 and not is_and:
                    approx_reasons.add("OR custom AutoFilter criteria approximated")
                    cf_items = cf_items[:1]
                for cf in cf_items:
                    raw_op = cf.get("operator")
                    raw_val = cf.get("val", "")
                    mapped_op = _CUSTOM_OP_IMPORT.get(raw_op)
                    if mapped_op is None:
                        approx_reasons.add(f"Unsupported AutoFilter operator '{raw_op}' approximated")
                        continue
                    scalar = raw_val
                    if mapped_op == "=" and isinstance(raw_val, str) and len(raw_val) >= 2 and raw_val.startswith("*") and raw_val.endswith("*"):
                        mapped_op = "contains"
                        scalar = raw_val[1:-1]
                    elif mapped_op in ("=", "<>") and raw_val == "":
                        scalar = None
                    else:
                        scalar = _parse_filter_scalar(raw_val)
                    if len(filters) < st_mod.MAX_FILTER_CRITERIA:
                        filters.append({"col": col, "op": mapped_op, "value": scalar})
                    else:
                        approx_reasons.add("AutoFilter exceeds 64 filter criteria")
            elif tag in ("top10", "dynamicFilter", "colorFilter", "iconFilter"):
                approx_reasons.add(f"Unsupported AutoFilter '{tag}' approximated")
    for reason in sorted(approx_reasons):
        report.add("sheet.auto_filter", "approximated", reason, sheet=sheet_label)
    try:
        return st_mod.validate_auto_filter({"r1": r1, "c1": c1, "r2": r2, "c2": c2, "filters": filters}, code="INVALID_ARGUMENT", status=400)
    except EngineError:
        return None


class XlsxAutoFilterCollector:
    """Streaming collector for a top-level worksheet ``<autoFilter>`` (compatible with ``read_part(..., record_depth=4)``)."""

    def __init__(self, ns):
        self.main = "{" + ns.main + "}"
        self._col_children = []
        self._columns = []
        self._saw_sort_state = False
        self.result = None

    def end(self, ancestors, item):
        depth = len(ancestors)
        if depth == 1 and item.tag == self.main + "autoFilter":
            # Reconstruct a lightweight <autoFilter> element with its captured <filterColumn> children.
            af = ET.Element(item.tag, dict(item.attrib))
            for fc in self._columns:
                af.append(fc)
            if self._saw_sort_state:
                ET.SubElement(af, self.main + "sortState")
            self.result = af
            self._columns = []
            self._col_children = []
            self._saw_sort_state = False
        elif depth == 2 and ancestors[1] == self.main + "autoFilter":
            if item.tag == self.main + "filterColumn":
                if len(self._columns) <= st_mod.MAX_FILTER_CRITERIA:
                    fc = ET.Element(item.tag, dict(item.attrib))
                    for child in self._col_children:
                        fc.append(child)
                    self._columns.append(fc)
                self._col_children = []
            elif local(item.tag) == "sortState":
                self._saw_sort_state = True
        elif depth == 3 and ancestors[1] == self.main + "autoFilter" and ancestors[2] == self.main + "filterColumn":
            if len(self._columns) <= st_mod.MAX_FILTER_CRITERIA and len(self._col_children) < 8:
                tag = local(item.tag)
                if tag == "filters":
                    shallow = ET.Element(item.tag, {k: v for k, v in item.attrib.items() if k == "blank"})
                    kept_vals = 0
                    saw_date = False
                    for child in item:
                        ctag = local(child.tag)
                        if ctag == "filter" and child.get("val") is not None:
                            if kept_vals < 2:
                                ET.SubElement(shallow, child.tag, {"val": child.get("val")})
                                kept_vals += 1
                        elif ctag == "dateGroupItem" and not saw_date:
                            ET.SubElement(shallow, child.tag)
                            saw_date = True
                    self._col_children.append(shallow)
                elif tag == "customFilters":
                    shallow = ET.Element(item.tag, {k: v for k, v in item.attrib.items() if k == "and"})
                    kept_cf = 0
                    for child in item:
                        if local(child.tag) == "customFilter" and kept_cf < 3:
                            attrs = {}
                            if child.get("operator") is not None:
                                attrs["operator"] = child.get("operator")
                            if child.get("val") is not None:
                                attrs["val"] = child.get("val")
                            ET.SubElement(shallow, child.tag, attrs)
                            kept_cf += 1
                    self._col_children.append(shallow)
                else:
                    self._col_children.append(ET.Element(item.tag))

    def finish(self, ns, report, sheet_label):
        if self.result is None:
            return None
        return parse_xlsx_auto_filter(self.result, ns, report, sheet_label)


def _parse_xlsx_table_part(root, ns, report, sheet_label):
    """Parse one ``xl/tables/table*.xml`` root element into a table dict (without ``id``) or ``None``."""
    main = "{" + ns.main + "}"
    if root.tag != main + "table":
        return None
    tname = (root.get("displayName") or root.get("name") or "").strip()
    if not names_mod.valid_name(tname, v13=True):
        return None
    rect = _parse_a1_rect(root.get("ref", ""))
    if rect is None:
        return None
    r1, c1, r2, c2 = rect
    header_row = root.get("headerRowCount", "1") not in ("0", "false")
    totals_raw = root.get("totalsRowCount", "0")
    totals_row = totals_raw not in ("0", "", "false")
    width = c2 - c1 + 1
    if r2 - r1 + 1 < int(header_row) + int(totals_row):
        return None
    cols_el = root.find(main + "tableColumns")
    columns = []
    if cols_el is not None:
        for col_el in cols_el:
            if col_el.tag != main + "tableColumn":
                continue
            cname = (col_el.get("name") or "").strip()
            if not cname:
                cname = f"Column{len(columns) + 1}"
            tfn = col_el.get("totalsRowFunction")
            if tfn in (None, "", "none"):
                tfn = None
            elif tfn not in st_mod.TOTALS_FUNCTIONS:
                tfn = None
            tform_el = col_el.find(main + "totalsRowFormula")
            tform = None
            if tform_el is not None and (tform_el.text or "").strip():
                raw = (tform_el.text or "").strip()
                tform = strip_prefix(raw if raw.startswith("=") else "=" + raw)
            cform_el = col_el.find(main + "calculatedColumnFormula")
            cform = None
            if cform_el is not None and (cform_el.text or "").strip():
                raw = (cform_el.text or "").strip()
                cform = strip_prefix(raw if raw.startswith("=") else "=" + raw)
            columns.append({
                "name": cname,
                "totals_function": tfn,
                "totals_formula": tform,
                "calculated_formula": cform,
            })
    if len(columns) != width:
        return None
    af_el = root.find(main + "autoFilter")
    auto_filter = af_el is not None
    filters = []
    if af_el is not None:
        parsed_af = parse_xlsx_auto_filter(af_el, ns, report, sheet_label)
        if parsed_af is not None:
            filters = [f for f in parsed_af["filters"] if c1 <= f["col"] <= c2]
    style_el = root.find(main + "tableStyleInfo")
    style = None
    if style_el is not None:
        sname = (style_el.get("name") or "").strip()
        has_show = any(
            style_el.get(attr) is not None
            for attr in ("showFirstColumn", "showLastColumn", "showRowStripes", "showColumnStripes")
        )
        if sname:
            if len(sname) <= st_mod.MAX_STYLE_NAME_CHARS and not _has_control(sname):
                style = {
                    "name": sname,
                    "show_first_column": style_el.get("showFirstColumn") in ("1", "true"),
                    "show_last_column": style_el.get("showLastColumn") in ("1", "true"),
                    "show_row_stripes": style_el.get("showRowStripes", "1") in ("1", "true"),
                    "show_column_stripes": style_el.get("showColumnStripes") in ("1", "true"),
                }
        elif has_show:
            style = {
                "show_first_column": style_el.get("showFirstColumn") in ("1", "true"),
                "show_last_column": style_el.get("showLastColumn") in ("1", "true"),
                "show_row_stripes": style_el.get("showRowStripes", "1") in ("1", "true"),
                "show_column_stripes": style_el.get("showColumnStripes") in ("1", "true"),
            }
    candidate = {
        "id": str(uuid.uuid4()),
        "name": tname,
        "r1": r1,
        "c1": c1,
        "r2": r2,
        "c2": c2,
        "header_row": header_row,
        "totals_row": totals_row,
        "columns": columns,
        "auto_filter": auto_filter,
        "filters": filters,
        "style": style,
    }
    try:
        validated = st_mod.validate_sheet_table(candidate, code="INVALID_ARGUMENT", status=400)
    except EngineError:
        return None
    validated.pop("id", None)
    return validated


def read_xlsx_workbook_tables(archive, sheet_parts, ns, budget, sheet_names, defined_names, report):
    """Pre-read every worksheet's ``xl/tables/table*.xml`` via its ``.rels`` under ``budget``.

    Returns ``(by_sheet_rid, table_map_for_admission)`` where:
    - ``by_sheet_rid`` maps ``sheet_pos -> {rId: validated_table_dict_without_id}``
    - ``table_map_for_admission`` maps ``folded_table_name -> {**table_dict, "sheet": sheet_name}``
    """
    from .xlsx_stream import _read_whole, read_part
    from .xlsx_features import _forbidden

    pkg_names = set(archive.namelist())
    wb_defined = {_fold(d["name"]) for d in (defined_names or ()) if d.get("scope_sheet_pos") is None}
    seen_tables = set()
    total_tables = 0
    by_sheet_rid = {}
    table_map = {}

    for pos, (part, sheet_label) in enumerate(zip(sheet_parts, sheet_names)):
        rel_path = relationships_path(part)
        if rel_path not in pkg_names or archive.getinfo(rel_path).file_size == 0:
            continue
        rel_targets = []
        try:
            for event, item in read_part(archive, rel_path, budget, record_depth=2):
                if event != "end" or local(item.tag) != "Relationship":
                    continue
                if item.get("TargetMode") == "External":
                    continue
                kind = item.get("Type", "").rstrip("/").rsplit("/", 1)[-1]
                if kind != "table":
                    continue
                rid = item.get("Id")
                target = item.get("Target", "")
                if not rid or not target:
                    continue
                norm = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(part), target))
                if norm.startswith("xl/") and "\\" not in norm and norm in pkg_names:
                    rel_targets.append((rid, norm))
        except EngineError as error:
            if error.body["code"] == "LIMIT" and "Expanded" in error.body["message"]:
                raise
            require(not _forbidden(archive, rel_path), "INVALID_SPREADSHEET", "UTF-8 XML without DTDs or entities is required")
            continue

        placed_rects = []
        sheet_rids = {}
        for rid, target_path in rel_targets:
            if total_tables >= st_mod.MAX_SHEET_TABLES:
                continue
            try:
                table_root = _read_whole(archive, target_path, budget, max_elements=100_000)
            except EngineError as error:
                if error.body["code"] == "LIMIT" and "Expanded" in error.body["message"]:
                    raise
                if "DTDs or entities" in error.body.get("message", ""):
                    raise
                continue
            parsed = _parse_xlsx_table_part(table_root, ns, report, sheet_label)
            if parsed is None:
                continue
            folded = _fold(parsed["name"])
            if folded in seen_tables or folded in wb_defined:
                continue
            rect = (parsed["r1"], parsed["c1"], parsed["r2"], parsed["c2"])
            if any(not (rect[2] < o[0] or rect[0] > o[2] or rect[3] < o[1] or rect[1] > o[3]) for o in placed_rects):
                continue
            placed_rects.append(rect)
            seen_tables.add(folded)
            total_tables += 1
            sheet_rids[rid] = parsed
            table_map[folded] = {**parsed, "sheet": sheet_label}
        if sheet_rids:
            by_sheet_rid[pos] = sheet_rids
    return by_sheet_rid, table_map


# --- XLSX Export Helpers ---------------------------------------------------------------------------------------


def xlsx_defined_names_element(defined_names, sheet_names):
    """Build ``<definedNames>`` Element for ``xl/workbook.xml``, or ``None`` if empty."""
    if not defined_names:
        return None
    from .interchange import map_formula_functions
    sheet_pos = {_fold(name): idx for idx, name in enumerate(sheet_names)}
    root = ET.Element("definedNames")
    for item in defined_names:
        attrs = {"name": item["name"]}
        scope = item.get("scope_sheet")
        if scope is not None:
            pos = sheet_pos.get(_fold(scope))
            if pos is None:
                continue
            attrs["localSheetId"] = str(pos)
        if item.get("hidden"):
            attrs["hidden"] = "1"
        if item.get("comment"):
            attrs["comment"] = item["comment"]
        if item.get("kind", "range") == "expression":
            formula = item.get("formula") or ""
            body = map_formula_functions(formula, FUTURE_PREFIX)
            if body.startswith("="):
                body = body[1:]
        else:
            if item.get("broken") or item.get("sheet") is None or item.get("row1") is None:
                body = "#REF!"
            else:
                sh = names_mod.quote_sheet(item["sheet"])
                first = f"${column_name(item['col1'])}${item['row1']}"
                last = f"${column_name(item['col2'])}${item['row2']}"
                body = f"{sh}!{first}" if first == last else f"{sh}!{first}:{last}"
        el = ET.SubElement(root, "definedName", attrs)
        el.text = body
    return root if len(root) else None


def xlsx_auto_filter_element(af_dict, *, ref_override=None):
    """Build OOXML ``<autoFilter>`` element from ``{r1, c1, r2, c2, filters}``."""
    r1, c1, r2, c2 = af_dict["r1"], af_dict["c1"], af_dict["r2"], af_dict["c2"]
    ref = ref_override or (f"{address(r1, c1)}:{address(r2, c2)}" if (r1, c1) != (r2, c2) else address(r1, c1))
    root = ET.Element("autoFilter", ref=ref)
    by_col = {}
    for flt in af_dict.get("filters") or ():
        by_col.setdefault(flt["col"], []).append(flt)
    for col in sorted(by_col):
        fc = ET.SubElement(root, "filterColumn", colId=str(col - c1))
        items = by_col[col]
        if len(items) == 1 and items[0]["op"] == "=":
            val = items[0]["value"]
            if val is None:
                ET.SubElement(fc, "filters", blank="1")
            else:
                flts = ET.SubElement(fc, "filters")
                ET.SubElement(flts, "filter", val=str(val))
        else:
            attrs = {"and": "1"} if len(items) > 1 else {}
            cf_parent = ET.SubElement(fc, "customFilters", attrs)
            for flt in items:
                op = flt["op"]
                val = flt["value"]
                if op == "contains":
                    ET.SubElement(cf_parent, "customFilter", operator="equal", val=f"*{val}*")
                else:
                    xml_op = _CUSTOM_OP_EXPORT.get(op, "equal")
                    xml_val = "" if val is None else str(val)
                    ET.SubElement(cf_parent, "customFilter", operator=xml_op, val=xml_val)
    return root


def xlsx_auto_filter_xml(af_dict):
    return ET.tostring(xlsx_auto_filter_element(af_dict), encoding="unicode")


def xlsx_table_element(table, table_num):
    """Build ``xl/tables/table{table_num}.xml`` root ``<table>`` element."""
    from .interchange import map_formula_functions
    r1, c1, r2, c2 = table["r1"], table["c1"], table["r2"], table["c2"]
    ref = f"{address(r1, c1)}:{address(r2, c2)}" if (r1, c1) != (r2, c2) else address(r1, c1)
    attrs = {
        "xmlns": S_NS,
        "id": str(table_num),
        "name": table["name"],
        "displayName": table["name"],
        "ref": ref,
    }
    if not table.get("header_row", True):
        attrs["headerRowCount"] = "0"
    if table.get("totals_row", False):
        attrs["totalsRowCount"] = "1"
    else:
        attrs["totalsRowShown"] = "0"
    root = ET.Element("table", attrs)
    if table.get("auto_filter", True):
        af_r2 = r2 - 1 if table.get("totals_row", False) and r2 > r1 else r2
        root.append(xlsx_auto_filter_element({"r1": r1, "c1": c1, "r2": af_r2, "c2": c2, "filters": table.get("filters") or []}))
    cols_el = ET.SubElement(root, "tableColumns", count=str(len(table["columns"])))
    for idx, col in enumerate(table["columns"], 1):
        cattrs = {"id": str(idx), "name": col["name"]}
        if col.get("totals_function"):
            cattrs["totalsRowFunction"] = col["totals_function"]
        col_el = ET.SubElement(cols_el, "tableColumn", cattrs)
        if col.get("calculated_formula"):
            cf = ET.SubElement(col_el, "calculatedColumnFormula")
            body = map_formula_functions(col["calculated_formula"], FUTURE_PREFIX)
            cf.text = body[1:] if body.startswith("=") else body
        if col.get("totals_formula"):
            tf = ET.SubElement(col_el, "totalsRowFormula")
            body = map_formula_functions(col["totals_formula"], FUTURE_PREFIX)
            tf.text = body[1:] if body.startswith("=") else body
    style = table.get("style")
    if style:
        style_attrs = {
            "showFirstColumn": "1" if style.get("show_first_column") else "0",
            "showLastColumn": "1" if style.get("show_last_column") else "0",
            "showRowStripes": "1" if style.get("show_row_stripes", True) else "0",
            "showColumnStripes": "1" if style.get("show_column_stripes") else "0",
        }
        if style.get("name"):
            style_attrs = {"name": style["name"], **style_attrs}
        ET.SubElement(root, "tableStyleInfo", style_attrs)
    return root


def xlsx_package_tables(tables_by_sheet, existing_parts, existing_overrides):
    """Package all ``sheet_table``s across sheets (1-based ``sheet_index -> [table, ...]``).

    Merges cleanly into any existing ``xl/worksheets/_rels/sheet{index}.xml.rels`` written by charts.
    Returns ``(new_parts, table_rids_by_sheet, new_overrides)``.
    """
    existing_rels = {
        part_name: el
        for part_name, el in existing_parts
        if part_name.startswith("xl/worksheets/_rels/sheet") and part_name.endswith(".xml.rels")
    }
    new_parts = []
    new_overrides = []
    table_rids_by_sheet = {}
    table_num = 0
    for sheet_index in sorted(tables_by_sheet):
        tables = tables_by_sheet[sheet_index]
        if not tables:
            continue
        rel_path = f"xl/worksheets/_rels/sheet{sheet_index}.xml.rels"
        rels_el = existing_rels.get(rel_path)
        if rels_el is None:
            rels_el = ET.Element("Relationships", xmlns=P_NS)
            new_parts.append((rel_path, rels_el))
            existing_rels[rel_path] = rels_el
        used_rids = {child.get("Id") for child in rels_el}
        next_rid = 1
        rids = []
        for tbl in tables:
            table_num += 1
            while f"rId{next_rid}" in used_rids:
                next_rid += 1
            rid = f"rId{next_rid}"
            used_rids.add(rid)
            next_rid += 1
            rids.append(rid)
            part_path = f"xl/tables/table{table_num}.xml"
            new_parts.append((part_path, xlsx_table_element(tbl, table_num)))
            new_overrides.append((part_path, TABLE_CONTENT_TYPE))
            ET.SubElement(
                rels_el,
                "Relationship",
                Id=rid,
                Type=R_NS + "/table",
                Target=f"../tables/table{table_num}.xml",
            )
        table_rids_by_sheet[sheet_index] = rids
    return new_parts, table_rids_by_sheet, new_overrides


def xlsx_table_parts_element(rids):
    if not rids:
        return None
    root = ET.Element("tableParts", count=str(len(rids)))
    for rid in rids:
        ET.SubElement(root, "tablePart", {"r:id": rid})
    return root


def xlsx_table_parts_xml(rids):
    if not rids:
        return ""
    items = "".join(f'<tablePart r:id="{rid}" />' for rid in rids)
    return f'<tableParts count="{len(rids)}">{items}</tableParts>'


# --- Shared Native Import / Export Helpers ---------------------------------------------------------------------


def validate_import_defined_names(raw, sheet_count):
    """Validate optional inline/staged defined-name records for ``workbook_import``."""
    if not raw:
        return []
    require(isinstance(raw, list), "INVALID_ARGUMENT", "defined_names must be an array")
    require(len(raw) <= names_mod.MAX_NAMES, "LIMIT", f"At most {names_mod.MAX_NAMES} defined names are supported")
    cleaned = []
    seen = set()
    for item in raw:
        require(isinstance(item, dict), "INVALID_ARGUMENT", "Each defined name must be an object")
        name = item.get("name")
        require(names_mod.valid_name(name, v13=True), "INVALID_ARGUMENT", "Invalid defined name")
        scope_pos = item.get("scope_sheet_pos")
        if scope_pos is not None:
            integer(scope_pos, 0, sheet_count - 1, "scope_sheet_pos")
        key = (scope_pos, name.lower())
        require(key not in seen, "INVALID_ARGUMENT", "Duplicate imported defined name")
        seen.add(key)
        kind = item.get("kind", "range")
        require(kind in ("range", "expression"), "INVALID_ARGUMENT", "Defined name kind must be range or expression")
        hidden = bool(item.get("hidden", False))
        comment = item.get("comment")
        if comment is not None:
            require(isinstance(comment, str) and len(comment) <= _MAX_COMMENT_CHARS and not _has_control(comment),
                    "INVALID_ARGUMENT", "Invalid defined name comment")
        if kind == "range":
            sheet_pos = item.get("sheet_pos")
            if sheet_pos is not None:
                integer(sheet_pos, 0, sheet_count - 1, "sheet_pos")
                r1 = integer(item.get("row1"), 1, MAX_ROWS, "row1")
                c1 = integer(item.get("col1"), 1, MAX_COLS, "col1")
                r2 = integer(item.get("row2"), 1, MAX_ROWS, "row2")
                c2 = integer(item.get("col2"), 1, MAX_COLS, "col2")
                require(r1 <= r2 and c1 <= c2, "INVALID_ARGUMENT", "Defined name range must be ordered")
            else:
                r1 = c1 = r2 = c2 = None
            rec = {
                "name": name,
                "kind": "range",
                "sheet_pos": sheet_pos,
                "row1": r1,
                "col1": c1,
                "row2": r2,
                "col2": c2,
                "scope_sheet_pos": scope_pos,
                "hidden": hidden,
            }
            if comment:
                rec["comment"] = comment
            cleaned.append(rec)
        else:
            formula = item.get("formula")
            require(
                isinstance(formula, str)
                and formula.startswith("=")
                and 2 <= len(formula.encode("utf-8", "surrogatepass")) <= _MAX_FORMULA_BYTES
                and not _has_formula_control(formula),
                "INVALID_ARGUMENT",
                "Invalid expression defined name formula",
            )
            base_pos = item.get("base_sheet_pos")
            if base_pos is not None:
                integer(base_pos, 0, sheet_count - 1, "base_sheet_pos")
            base_row = integer(item.get("base_row", 1), 1, MAX_ROWS, "base_row")
            base_col = integer(item.get("base_col", 1), 1, MAX_COLS, "base_col")
            rec = {
                "name": name,
                "kind": "expression",
                "formula": formula,
                "scope_sheet_pos": scope_pos,
                "base_sheet_pos": base_pos,
                "base_row": base_row,
                "base_col": base_col,
                "hidden": hidden,
            }
            if comment:
                rec["comment"] = comment
            cleaned.append(rec)
    return cleaned


def validate_import_sheet_tables(raw):
    """Validate optional ``sheet_tables`` list inside a sheet's import geometry."""
    if not raw:
        return []
    require(isinstance(raw, list), "INVALID_ARGUMENT", "sheet_tables must be an array")
    require(len(raw) <= st_mod.MAX_SHEET_TABLES, "LIMIT", f"At most {st_mod.MAX_SHEET_TABLES} sheet tables are supported")
    cleaned = []
    rects = []
    for item in raw:
        require(isinstance(item, dict), "INVALID_ARGUMENT", "Each sheet table must be an object")
        candidate = {**item, "id": str(uuid.uuid4())}
        validated = st_mod.validate_sheet_table(candidate, code="INVALID_ARGUMENT", status=400)
        validated.pop("id", None)
        rect = (validated["r1"], validated["c1"], validated["r2"], validated["c2"])
        for other in rects:
            require(
                rect[2] < other[0] or rect[0] > other[2] or rect[3] < other[1] or rect[1] > other[3],
                "INVALID_ARGUMENT",
                "Imported sheet tables cannot overlap on the same sheet",
            )
        rects.append(rect)
        cleaned.append(validated)
    return cleaned


def validate_import_auto_filter(raw):
    """Validate optional standalone ``auto_filter`` dict inside a sheet's import geometry."""
    if not raw:
        return None
    return st_mod.validate_auto_filter(raw, code="INVALID_ARGUMENT", status=400)


def _unique_identifier(base, used_lower):
    if base.lower() not in used_lower:
        return base
    suffix = 2
    while True:
        tag = f"_{suffix}"
        cand = base[: 255 - len(tag)] + tag
        if cand.lower() not in used_lower and names_mod.valid_name(cand, v13=True):
            return cand
        suffix += 1


def _rewrite_tables_in_formula(source, table_rename_map):
    """Simultaneously rewrite ``TableName[...]`` structured references using ``table_rename_map`` (lower -> new)."""
    if not table_rename_map or not isinstance(source, str) or not source.startswith("="):
        return source
    out = []
    pos = 0
    n = len(source)
    while pos < n:
        ch = source[pos]
        if ch == '"':
            m = st_mod._STRING_RE.match(source, pos)
            if not m:
                return source
            out.append(source[pos : m.end()])
            pos = m.end()
        elif ch == "'":
            m = st_mod._QUOTED_SHEET_RE.match(source, pos)
            if not m:
                out.append(ch)
                pos += 1
            else:
                out.append(source[pos : m.end()])
                pos = m.end()
        elif ch == "{":
            end = source.find("}", pos + 1)
            if end == -1:
                return source
            out.append(source[pos : end + 1])
            pos = end + 1
        elif (m := st_mod._IDENT_RE.match(source, pos)):
            ident = m.group(0)
            end = m.end()
            if end < n and source[end] == "[":
                br_end = st_mod._match_balanced_brackets(source, end)
                if br_end is not None:
                    replacement = table_rename_map.get(ident.lower())
                    if replacement is not None:
                        out.append(replacement + source[end:br_end])
                    else:
                        out.append(source[pos:br_end])
                    pos = br_end
                    continue
            out.append(ident)
            pos = end
        else:
            out.append(ch)
            pos += 1
    return "".join(out)


def _rewrite_names_in_formula(source, rename_map, *, forbidden=()):
    """Simultaneously rewrite bare identifier/call references in ``source`` using ``rename_map`` (folded -> new)."""
    if not (rename_map or forbidden) or not isinstance(source, str) or not source.startswith("="):
        return source
    from .formula import Parser
    try:
        parser = Parser(source[1:], track_spans=True)
        tree = parser.parse()
    except FormulaError:
        return source
    replacements = []
    pending = [(tree, frozenset())]
    while pending:
        node, env = pending.pop()
        kind = node[0]
        if kind == "name":
            if node[1].upper() not in env:
                require(_fold(node[1]) not in forbidden, "INVALID_VALIDATION",
                        f"Imported validation refers to destination-only name {node[1]}")
                new_name = rename_map.get(_fold(node[1]))
                if new_name is not None:
                    span = parser.spans.get(id(node))
                    if span is not None:
                        replacements.append((span[0] + 1, span[1] + 1, new_name))
        elif kind == "call":
            fn, args = node[1], node[2]
            fn_low = _fold(fn)
            require(fn in env or fn_low not in forbidden, "INVALID_VALIDATION",
                    f"Imported validation refers to destination-only name {fn}")
            if fn not in env and fn_low in rename_map:
                span = parser.spans.get(id(node))
                if span is not None and _fold(source[span[0] + 1 : span[1] + 1]) == fn_low:
                    replacements.append((span[0] + 1, span[1] + 1, rename_map[fn_low]))
            if fn == "LET" and fn not in env and len(args) >= 3 and len(args) % 2 == 1:
                cur_env = env
                for i in range(0, len(args) - 1, 2):
                    pending.append((args[i + 1], cur_env))
                    if args[i][0] == "name":
                        cur_env = cur_env | {args[i][1].upper()}
                pending.append((args[-1], cur_env))
            elif fn == "LAMBDA" and fn not in env and len(args) >= 1:
                pnames = {p[1].upper() for p in args[:-1] if p[0] == "name"}
                pending.append((args[-1], env | frozenset(pnames)))
            else:
                for arg in args:
                    pending.append((arg, env))
        elif kind in ("binary", "range", "intersect"):
            pending.append((node[2], env))
            pending.append((node[3], env))
        elif kind == "unary":
            pending.append((node[2], env))
        elif kind == "union":
            for ch in node[2]:
                pending.append((ch, env))
        elif kind == "array":
            for r_items in node[1]:
                for ch in r_items:
                    pending.append((ch, env))
        elif kind == "call_expr":
            pending.append((node[1], env))
            for arg in node[2]:
                pending.append((arg, env))
    if not replacements:
        return source
    out = source
    for start, end, repl in sorted(replacements, key=lambda r: r[0], reverse=True):
        out = out[:start] + repl + out[end:]
    return out


def apply_imported_tables_and_names(workbook, identities, sheet_names, geometries, defined_names):
    """Persist imported ``sheet_table``, ``auto_filter``, and ``defined_names`` inside ``workbook``'s open transaction.

    On ``add_sheets`` into a non-empty workbook, colliding workbook-scoped table or defined-name identifiers are
    disambiguated (``Name_2``) and references in the newly imported sheets' cells, table formulas, and expression names
    are rewritten in a single simultaneous pass.
    """
    existing_tables = st_mod.tables(workbook.db)
    existing_names = names_mod.names(workbook.db)
    used_wb_idents = {t["name"].lower() for _, _, t in existing_tables}
    used_wb_idents.update(n["name"].lower() for n in existing_names if n.get("scope_sheet_id") is None)

    has_tables = any(g.get("sheet_tables") for g in (geometries or ()))
    has_af = any(g.get("auto_filter") for g in (geometries or ()))
    has_names = bool(defined_names)

    has_rules = any(g.get("conditional_formats") or g.get("data_validations") for g in geometries or ())
    if not (has_tables or has_af or has_names or has_rules):
        return {"names": 0, "tables": 0, "auto_filters": 0}

    # Reserve all imported workbook-scoped table and name identifiers so disambiguated names never collide with another
    # imported identifier (avoiding chained renames like MyRate -> MyRate_2 colliding with imported MyRate_2).
    imported_wb_idents = set()
    for geom in geometries or ():
        if geom:
            for tbl in geom.get("sheet_tables") or ():
                imported_wb_idents.add(tbl["name"].lower())
    sheet_scoped_by_id = {}
    for item in defined_names or ():
        scope_pos = item.get("scope_sheet_pos")
        if scope_pos is None:
            imported_wb_idents.add(item["name"].lower())
        else:
            sheet_scoped_by_id.setdefault(identities[scope_pos], set()).add(_fold(item["name"]))

    # Plan final names for all imported tables and defined names before version upgrade and persistence.
    renamed_tables = []
    table_rename_map = {}
    tables_left_out = []
    pending_tables = []
    table_count = len(existing_tables)
    for sheet_id, geom in zip(identities, geometries or ()):
        if not geom:
            continue
        for tbl in geom.get("sheet_tables") or ():
            if table_count >= st_mod.MAX_SHEET_TABLES:
                tables_left_out.append(tbl["name"])
                continue
            orig_name = tbl["name"]
            if orig_name.lower() in used_wb_idents:
                final_name = _unique_identifier(orig_name, used_wb_idents | imported_wb_idents)
            else:
                final_name = orig_name
            used_wb_idents.add(final_name.lower())
            if final_name != orig_name:
                renamed_tables.append({"from": orig_name, "to": final_name})
                table_rename_map[orig_name.lower()] = final_name
            pending_tables.append((sheet_id, tbl, final_name))
            table_count += 1

    renamed_names = []
    name_rename_map = {}
    names_left_out = []
    pending_names = []
    name_count = len(existing_names)
    for item in defined_names or ():
        if name_count >= names_mod.MAX_NAMES:
            names_left_out.append(item["name"])
            continue
        orig_name = item["name"]
        scope_pos = item.get("scope_sheet_pos")
        if scope_pos is None:
            if orig_name.lower() in used_wb_idents:
                final_name = _unique_identifier(orig_name, used_wb_idents | imported_wb_idents)
            else:
                final_name = orig_name
            used_wb_idents.add(final_name.lower())
            if final_name != orig_name:
                renamed_names.append({"from": orig_name, "to": final_name})
                name_rename_map[_fold(orig_name)] = final_name
        else:
            final_name = orig_name
        pending_names.append((item, final_name))
        name_count += 1

    # Decide native format version after disambiguation so names that grew past v6 limits upgrade to v13.
    needs_v13 = bool(pending_tables) or has_af
    if pending_names and not needs_v13:
        if len(existing_names) + len(pending_names) > names_mod.MAX_NAMES_V6:
            needs_v13 = True
        else:
            for item, final_name in pending_names:
                if (
                    item.get("kind", "range") != "range"
                    or item.get("scope_sheet_pos") is not None
                    or item.get("hidden")
                    or item.get("comment")
                    or not names_mod.valid_name(final_name, v13=False)
                ):
                    needs_v13 = True
                    break
    if needs_v13:
        workbook.ensure_v13()
    elif pending_names:
        relational.ensure_version(workbook, 6)

    bare_rename_all = {**table_rename_map, **name_rename_map}

    def _effective_bare_map(sheet_id):
        if not bare_rename_all:
            return {}
        shadowed = sheet_scoped_by_id.get(sheet_id)
        if not shadowed:
            return bare_rename_all
        return {k: v for k, v in bare_rename_all.items() if k not in shadowed}

    def _rewrite_formula_for_sheet(formula, sheet_id, *, forbidden=()):
        updated = formula
        if table_rename_map:
            updated = _rewrite_tables_in_formula(updated, table_rename_map)
        eff = _effective_bare_map(sheet_id)
        if eff or forbidden:
            updated = _rewrite_names_in_formula(updated, eff, forbidden=forbidden)
        return updated

    created_af = 0
    for sheet_id, geom in zip(identities, geometries or ()):
        if not geom:
            continue
        af = geom.get("auto_filter")
        if af is not None:
            geometry.store_object(
                workbook,
                st_mod.AUTO_FILTER_NAMESPACE,
                sheet_id,
                st_mod.AUTO_FILTER_ID,
                af,
                require_v13=True,
            )
            created_af += 1

    created_tables = 0
    for sheet_id, tbl, final_name in pending_tables:
        tid = str(uuid.uuid4())
        cols = []
        for col in tbl["columns"]:
            c_copy = dict(col)
            if bare_rename_all:
                if c_copy.get("calculated_formula"):
                    rew = _rewrite_formula_for_sheet(c_copy["calculated_formula"], sheet_id)
                    if len(rew.encode("utf-8")) <= st_mod.MAX_COLUMN_FORMULA_BYTES:
                        c_copy["calculated_formula"] = rew
                if c_copy.get("totals_formula"):
                    rew = _rewrite_formula_for_sheet(c_copy["totals_formula"], sheet_id)
                    if len(rew.encode("utf-8")) <= st_mod.MAX_COLUMN_FORMULA_BYTES:
                        c_copy["totals_formula"] = rew
            cols.append(c_copy)
        payload = {**tbl, "id": tid, "name": final_name, "columns": cols}
        st_mod.validate_sheet_table(payload, expected_id=tid, code="INVALID_ARGUMENT", status=400)
        geometry.store_object(
            workbook,
            st_mod.SHEET_TABLE_NAMESPACE,
            sheet_id,
            tid,
            payload,
            require_v13=True,
        )
        created_tables += 1

    # Rewrite colliding table / defined-name references in newly imported formula cells in bounded keyset batches.
    if bare_rename_all:
        for sh_id in identities:
            eff_bare = _effective_bare_map(sh_id)
            if not table_rename_map and not eff_bare:
                continue
            last_row, last_col = 0, 0
            while True:
                workbook.check_operation()
                batch = workbook.db.execute(
                    "SELECT row, col, source FROM cells "
                    "WHERE sheet_id=? AND kind='formula' AND (row>? OR (row=? AND col>?)) "
                    "ORDER BY row, col LIMIT 1000",
                    (sh_id, last_row, last_row, last_col),
                ).fetchall()
                if not batch:
                    break
                updates = []
                for r, c, src in batch:
                    updated = src
                    if table_rename_map:
                        updated = _rewrite_tables_in_formula(updated, table_rename_map)
                    if eff_bare:
                        updated = _rewrite_names_in_formula(updated, eff_bare)
                    if updated != src:
                        require(len(updated.encode("utf-8")) <= 65_536, "LIMIT", "Rewritten formula exceeds 65,536 bytes")
                        updates.append((updated, sh_id, r, c))
                if updates:
                    workbook.db.executemany(
                        "UPDATE cells SET source=? WHERE sheet_id=? AND row=? AND col=?",
                        updates,
                    )
                last_row, last_col = batch[-1][0], batch[-1][1]

        # Rewrite internal location hyperlinks targeting disambiguated workbook-scoped defined names/tables.
        from . import attachments as att_mod
        if att_mod.has_table(workbook.db):
            import json as _json
            any_hl_updated = False
            for sh_id in identities:
                eff_bare = _effective_bare_map(sh_id)
                if not eff_bare:
                    continue
                last_row, last_col = 0, 0
                while True:
                    workbook.check_operation()
                    batch = workbook.db.execute(
                        "SELECT row, col, payload FROM dh_cell_attachments "
                        "WHERE sheet_id=? AND kind='hyperlink' AND (row>? OR (row=? AND col>?)) "
                        "ORDER BY row, col LIMIT 1000",
                        (sh_id, last_row, last_row, last_col),
                    ).fetchall()
                    if not batch:
                        break
                    hl_updates = []
                    for r, c, raw_payload in batch:
                        data = _json.loads(raw_payload)
                        if data.get("target_kind") != "location":
                            continue
                        target = data.get("target", "")
                        if "!" in target:
                            continue
                        mapped = eff_bare.get(_fold(target))
                        if mapped is not None and mapped != target:
                            require(
                                len(mapped) <= att_mod.MAX_HYPERLINK_TARGET_CHARS,
                                "INVALID_HYPERLINK",
                                f"Renamed hyperlink target exceeds {att_mod.MAX_HYPERLINK_TARGET_CHARS} characters",
                            )
                            data["target"] = mapped
                            text = encoded(data)
                            require(
                                len(text.encode("utf-8")) <= att_mod.MAX_ATTACHMENT_PAYLOAD_BYTES,
                                "LIMIT",
                                f"Renamed hyperlink payload exceeds {att_mod.MAX_ATTACHMENT_PAYLOAD_BYTES // 1024} KiB",
                            )
                            hl_updates.append((text, sh_id, r, c))
                    if hl_updates:
                        workbook.db.executemany(
                            "UPDATE dh_cell_attachments SET payload=? "
                            "WHERE sheet_id=? AND row=? AND col=? AND kind='hyperlink'",
                            hl_updates,
                        )
                        any_hl_updated = True
                    last_row, last_col = batch[-1][0], batch[-1][1]
            if any_hl_updated:
                att_mod.check_bounds(workbook.db)

    created_names = 0
    for item, final_name in pending_names:
        nid = str(uuid.uuid4())
        scope_pos = item.get("scope_sheet_pos")
        scope_sheet_id = identities[scope_pos] if scope_pos is not None else None
        kind = item.get("kind", "range")
        if kind == "range":
            sheet_pos = item.get("sheet_pos")
            payload = {
                "id": nid,
                "name": final_name,
                "sheet_id": identities[sheet_pos] if sheet_pos is not None else None,
                "row1": item["row1"],
                "col1": item["col1"],
                "row2": item["row2"],
                "col2": item["col2"],
            }
            if scope_sheet_id is not None:
                payload["scope_sheet_id"] = scope_sheet_id
            if item.get("hidden"):
                payload["hidden"] = True
            if item.get("comment"):
                payload["comment"] = item["comment"]
        else:
            formula = item["formula"]
            base_pos = item.get("base_sheet_pos")
            base_sheet_id = identities[base_pos] if base_pos is not None else None
            ctx_sheet_id = scope_sheet_id if scope_sheet_id is not None else base_sheet_id
            if bare_rename_all:
                rew = _rewrite_formula_for_sheet(formula, ctx_sheet_id)
                require(len(rew.encode("utf-8")) <= 8_192, "LIMIT", "Rewritten defined name formula exceeds 8,192 bytes")
                formula = rew
            payload = {
                "id": nid,
                "name": final_name,
                "kind": "expression",
                "formula": formula,
                "base_sheet_id": base_sheet_id,
                "base_row": item.get("base_row", 1),
                "base_col": item.get("base_col", 1),
            }
            if scope_sheet_id is not None:
                payload["scope_sheet_id"] = scope_sheet_id
            if item.get("hidden"):
                payload["hidden"] = True
            if item.get("comment"):
                payload["comment"] = item["comment"]
        relational.store(workbook, "name", payload)
        created_names += 1

    if has_rules:
        from . import validations
        # A dropped imported name (including indirect dependencies) must never
        # resolve to an unrelated destination object.
        if names_left_out or tables_left_out:
            require(not any((r.get(k) or "").startswith("=") for g in geometries
                            for r in [*g.get("data_validations", ()), *g.get("conditional_formats", ())] for k in ("formula1", "formula2")),
                    "LIMIT", "Cannot safely bind validation formulas when imported names or tables are omitted")
        # A source name may already have been dropped during preview. Never
        # bind a direct reference to an unrelated name in the destination.
        destination_only = {_fold(n["name"]) for n in existing_names if n.get("scope_sheet_id") is None}
        destination_only.difference_update(imported_wb_idents)
        for sid, geom in zip(identities, geometries):
            forbidden = destination_only.difference(sheet_scoped_by_id.get(sid, ()))
            if geom.get("conditional_formats"):
                from . import conditional_formats as cf
                formats = [cf.mapped(item, lambda src: _rewrite_formula_for_sheet(src,sid,forbidden=forbidden))
                           for item in geom["conditional_formats"]]
                cf.store(workbook,sid,formats)
            rules = []
            for raw in geom.get("data_validations", ()):
                rule = dict(raw)
                for key in ("formula1", "formula2"):
                    if (rule[key] or "").startswith("="):
                        rule[key] = _rewrite_formula_for_sheet(rule[key], sid, forbidden=forbidden)
                        require(len(rule[key]) <= validations.MAX_FORMULA_CHARS, "LIMIT",
                                f"Rewritten validation {key} exceeds {validations.MAX_FORMULA_CHARS} characters")
                rules.append(rule)
            if rules:
                validations._store_sheet_rules(workbook, sid, rules, check_workbook=False)
        validations.validate_workbook(workbook.db)

    workbook._catalog_changed = True
    out = {"names": created_names, "tables": created_tables, "auto_filters": created_af}
    if renamed_names:
        out["renamed_names"] = renamed_names
    if renamed_tables:
        out["renamed_tables"] = renamed_tables
    if names_left_out:
        out["names_left_out"] = names_left_out
    if tables_left_out:
        out["tables_left_out"] = tables_left_out
    return out


def collect_export_catalog(db, catalog):
    """Collect described defined names, per-sheet tables, and per-sheet AutoFilters from ``db`` for whole-workbook export."""
    sheet_names_by_id = dict(catalog)
    version = db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    described_names = []
    if version >= 6:
        for item in names_mod.names(db):
            desc = names_mod.describe(db, item)
            if desc.get("kind") == "expression" and desc.get("formula"):
                f = desc["formula"]
                for sid, sname in catalog:
                    if sid in f:
                        try:
                            f = rename_sheet_references(f, sid, sname)
                        except FormulaError:
                            pass
                desc["formula"] = f
            described_names.append(desc)
    tables_by_sheet = {}
    af_by_sheet = {}
    if version >= 13:
        for sid, _, tbl in st_mod.tables(db):
            sname = sheet_names_by_id.get(sid)
            if sname is not None:
                tables_by_sheet.setdefault(sname, []).append(copy.deepcopy(tbl))
        for sid, af in st_mod.auto_filters(db):
            sname = sheet_names_by_id.get(sid)
            if sname is not None:
                af_by_sheet[sname] = copy.deepcopy(af)
    return {
        "defined_names": described_names,
        "sheet_tables": tables_by_sheet,
        "auto_filters": af_by_sheet,
    }
