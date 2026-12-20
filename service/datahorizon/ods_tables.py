# SPDX-License-Identifier: GPL-3.0-only
"""ODF 1.3 parsing and writing helpers for <table:named-expressions>, <table:database-ranges>, and error cells."""
import re
import uuid
import xml.etree.ElementTree as ET

from . import names as names_mod, sheet_tables as st_mod
from .conversion_report import SHEET_FEATURE, WORKBOOK_FEATURE
from .engine import EngineError, MAX_COLS, MAX_ROWS
from .formula import FormulaError, address, column_name, coordinates
from .formulas.registry import NATIVE_TO_ODS, ODS_TO_NATIVE
from .ods import O, T, X, q
from .ods_features import CALCEXT

_ODS_FILTER_OP_IMPORT = {
    "=": "=",
    "!=": "<>",
    "<>": "<>",
    "<": "<",
    "<=": "<=",
    ">": ">",
    ">=": ">=",
    "contains": "contains",
}
_ODS_FILTER_OP_EXPORT = {
    "=": "=",
    "<>": "!=",
    "<": "<",
    "<=": "<=",
    ">": ">",
    ">=": ">=",
    "contains": "contains",
}
_ODS_ENDPOINT = re.compile(r"(\$?(?:'(?:[^']|'')+'|[^.'\s:]+))?\.(\$?[A-Za-z]{1,3}\$?[1-9][0-9]*)\Z")


def _fold(text):
    return text.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))


def _quote_ods_sheet(sheet_name):
    return "$'" + sheet_name.replace("'", "''") + "'"


def _unquote_ods_sheet(raw):
    if raw is None:
        return None
    s = raw.removeprefix("$")
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1].replace("''", "'")
    return s


def parse_ods_range_address(addr, sheet_lookup, *, default_sheet_pos=None):
    """Parse an ODF cell-range-address (e.g. ``$Sheet1.$A$1:$Sheet1.$B$3`` or ``Sheet1.A1:.B3``).

    Returns ``(sheet_pos, r1, c1, r2, c2)`` or ``None``.
    """
    if not isinstance(addr, str) or not addr.strip():
        return None
    parts = addr.strip().split(":")
    if not (1 <= len(parts) <= 2):
        return None
    m1 = _ODS_ENDPOINT.fullmatch(parts[0].strip())
    if m1 is None:
        return None
    s1 = _unquote_ods_sheet(m1[1])
    pos = sheet_lookup.get(_fold(s1)) if s1 is not None else default_sheet_pos
    if pos is None:
        return None
    try:
        r1, c1 = coordinates(m1[2])
    except FormulaError:
        return None
    if len(parts) == 1:
        return pos, r1, c1, r1, c1
    m2 = _ODS_ENDPOINT.fullmatch(parts[1].strip())
    if m2 is None:
        return None
    s2 = _unquote_ods_sheet(m2[1])
    if s2 is not None and sheet_lookup.get(_fold(s2)) != pos:
        return None
    try:
        r2, c2 = coordinates(m2[2])
    except FormulaError:
        return None
    if r1 > r2:
        r1, r2 = r2, r1
    if c1 > c2:
        c1, c2 = c2, c1
    return pos, r1, c1, r2, c2


def _ods_expr_to_native(expr):
    """Translate an ODF named-expression formula string into native ``=...`` syntax, or ``None`` if unsupported."""
    from .ods import ods_to_native
    raw = (expr or "").strip()
    if not raw:
        return None
    if raw.startswith("of:="):
        candidate = raw
    elif raw.startswith("="):
        candidate = "of:" + raw
    else:
        candidate = "of:=" + raw
    try:
        return ods_to_native(candidate, strict=False)
    except EngineError:
        return None


_PURE_ABS_CELL = re.compile(r"\$[A-Za-z]{1,3}\$[1-9][0-9]*\Z")


def _ods_range_is_fully_absolute(addr):
    parts = (addr or "").strip().split(":")
    if not (1 <= len(parts) <= 2):
        return False
    for part in parts:
        m = _ODS_ENDPOINT.fullmatch(part.strip())
        if m is None or _PURE_ABS_CELL.fullmatch(m[2]) is None:
            return False
    return True


def _has_formula_control(text):
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def parse_ods_named_item(item, scope_pos, sheet_lookup, seen, count):
    """Parse one ``<table:named-range>`` or ``<table:named-expression>`` into an import-stage dict or ``None``."""
    raw_name = (item.get(q(T, "name")) or "").strip()
    if not names_mod.valid_name(raw_name, v13=True):
        return None
    key = (scope_pos, raw_name.lower())
    if key in seen or count >= names_mod.MAX_NAMES:
        return None
    base_pos = scope_pos
    base_row, base_col = 1, 1
    base_addr = item.get(q(T, "base-cell-address"))
    if base_addr:
        parsed_base = parse_ods_range_address(base_addr, sheet_lookup, default_sheet_pos=scope_pos)
        if parsed_base is not None:
            base_pos, base_row, base_col, _, _ = parsed_base
    if item.tag == q(T, "named-range"):
        addr = item.get(q(T, "cell-range-address"), "")
        parsed = parse_ods_range_address(addr, sheet_lookup, default_sheet_pos=base_pos)
        if parsed is not None:
            if _ods_range_is_fully_absolute(addr):
                sheet_pos, r1, c1, r2, c2 = parsed
                seen.add(key)
                return {
                    "name": raw_name,
                    "kind": "range",
                    "sheet_pos": sheet_pos,
                    "row1": r1,
                    "col1": c1,
                    "row2": r2,
                    "col2": c2,
                    "scope_sheet_pos": scope_pos,
                    "hidden": False,
                }
            # Relative ODF named range: preserve relative semantics as an expression name anchored at base-cell-address.
            native = _ods_expr_to_native(f"of:=[{addr.strip()}]")
            if native and len(native.encode("utf-8", "surrogatepass")) <= 8_192 and not _has_formula_control(native):
                seen.add(key)
                return {
                    "name": raw_name,
                    "kind": "expression",
                    "formula": native,
                    "scope_sheet_pos": scope_pos,
                    "base_sheet_pos": base_pos,
                    "base_row": base_row,
                    "base_col": base_col,
                    "hidden": False,
                }
        return None
    if item.tag == q(T, "named-expression"):
        expr = item.get(q(T, "expression"), "")
        native = _ods_expr_to_native(expr)
        if not native or len(native.encode("utf-8", "surrogatepass")) > 8_192 or _has_formula_control(native):
            return None
        seen.add(key)
        return {
            "name": raw_name,
            "kind": "expression",
            "formula": native,
            "scope_sheet_pos": scope_pos,
            "base_sheet_pos": base_pos,
            "base_row": base_row,
            "base_col": base_col,
            "hidden": False,
        }
    return None


def _parse_ods_scalar(val, data_type):
    if val is None:
        return None
    if data_type == "number":
        try:
            if re.fullmatch(r"[+-]?[0-9]+", val.strip()):
                return int(val.strip())
            num = float(val.strip())
            if num == num and abs(num) != float("inf"):
                return num
        except (ValueError, OverflowError):
            pass
    return val


def _parse_ods_filter_element(filter_el, c1, c2, report, sheet_label):
    if filter_el is None:
        return []
    filters = []
    approx = set()
    conds = []
    for child in filter_el:
        if child.tag == q(T, "filter-condition"):
            conds.append(child)
        elif child.tag == q(T, "filter-and"):
            for sub in child:
                if sub.tag == q(T, "filter-condition"):
                    conds.append(sub)
                else:
                    approx.add("Nested ODS filter group approximated")
        elif child.tag == q(T, "filter-or"):
            or_conds = [sub for sub in child if sub.tag == q(T, "filter-condition")]
            if or_conds:
                conds.append(or_conds[0])
            approx.add("OR ODS filter criteria approximated")
    for cond in conds:
        field_raw = cond.get(q(T, "field-number"), "")
        if not re.fullmatch(r"[0-9]{1,6}", field_raw):
            approx.add("Malformed ODS filter column omitted")
            continue
        col = c1 + int(field_raw)
        if not (c1 <= col <= c2):
            approx.add("Out-of-range ODS filter column omitted")
            continue
        raw_op = cond.get(q(T, "operator"), "=")
        raw_val = cond.get(q(T, "value"), "")
        dtype = cond.get(q(T, "data-type"), "text")
        if raw_op == "empty":
            op, scalar = "=", None
        elif raw_op == "!empty":
            op, scalar = "<>", None
        else:
            op = _ODS_FILTER_OP_IMPORT.get(raw_op)
            if op is None:
                approx.add(f"Unsupported ODS filter operator '{raw_op}' approximated")
                continue
            scalar = _parse_ods_scalar(raw_val, dtype)
        if len(filters) < st_mod.MAX_FILTER_CRITERIA:
            filters.append({"col": col, "op": op, "value": scalar})
        else:
            approx.add("ODS filter exceeds 64 criteria")
    for reason in sorted(approx):
        report.add("sheet.auto_filter", "approximated", reason, sheet=sheet_label)
    return filters


def parse_ods_database_ranges(db_range_elements, sheet_names, wb_defined_names, report):
    """Classify ODS ``<table:database-range>`` elements into ``(tables_by_pos, auto_filters_by_pos, omitted_by_pos)``.

    Named non-anonymous ranges become ``sheet_table`` entries (with placeholder ``Column1..N`` names until header
    cells are read); anonymous filter ranges (``__Anonymous_Sheet_DB__*``) with filter buttons/criteria become
    standalone ``auto_filter`` entries.
    """
    sheet_lookup = {_fold(n): i for i, n in enumerate(sheet_names)}
    wb_names = {_fold(d["name"]) for d in (wb_defined_names or ()) if d.get("scope_sheet_pos") is None}
    seen_tables = set()
    tables_by_pos = {}
    af_by_pos = {}
    rects_by_pos = {}
    total_tables = 0
    omitted_af_by_pos = {}
    omitted_tbl_by_pos = {}

    for item in db_range_elements:
        tname = (item.get(q(T, "name")) or "").strip()
        target_addr = item.get(q(T, "target-range-address"), "")
        has_buttons = item.get(q(T, "display-filter-buttons")) == "true"
        filter_el = item.find(q(T, "filter"))
        parsed = parse_ods_range_address(target_addr, sheet_lookup)
        if parsed is None:
            if has_buttons or filter_el is not None:
                report.add(SHEET_FEATURE, "omitted", "auto_filter")
            continue
        pos, r1, c1, r2, c2 = parsed
        sheet_label = sheet_names[pos]
        is_anonymous = not tname or tname.startswith("__Anonymous_Sheet_DB__")
        if is_anonymous:
            if has_buttons or filter_el is not None:
                if pos in af_by_pos:
                    omitted_af_by_pos[pos] = omitted_af_by_pos.get(pos, 0) + 1
                    continue
                filters = _parse_ods_filter_element(filter_el, c1, c2, report, sheet_label)
                try:
                    af = st_mod.validate_auto_filter({"r1": r1, "c1": c1, "r2": r2, "c2": c2, "filters": filters},
                                                     code="INVALID_ARGUMENT", status=400)
                except EngineError:
                    omitted_af_by_pos[pos] = omitted_af_by_pos.get(pos, 0) + 1
                    continue
                af_by_pos[pos] = af
            continue
        # Named database range -> sheet_table
        header_row = item.get(q(T, "contains-header"), "true") != "false"
        if not names_mod.valid_name(tname, v13=True) or total_tables >= st_mod.MAX_SHEET_TABLES:
            if has_buttons or filter_el is not None:
                omitted_af_by_pos[pos] = omitted_af_by_pos.get(pos, 0) + 1
            else:
                omitted_tbl_by_pos[pos] = omitted_tbl_by_pos.get(pos, 0) + 1
            continue
        folded = _fold(tname)
        if folded in seen_tables or folded in wb_names:
            omitted_tbl_by_pos[pos] = omitted_tbl_by_pos.get(pos, 0) + 1
            continue
        rect = (r1, c1, r2, c2)
        placed = rects_by_pos.setdefault(pos, [])
        if any(not (rect[2] < o[0] or rect[0] > o[2] or rect[3] < o[1] or rect[1] > o[3]) for o in placed):
            omitted_tbl_by_pos[pos] = omitted_tbl_by_pos.get(pos, 0) + 1
            continue
        filters = _parse_ods_filter_element(filter_el, c1, c2, report, sheet_label) if filter_el is not None else []
        width = c2 - c1 + 1
        cols = [{"name": f"Column{i}", "totals_function": None, "totals_formula": None, "calculated_formula": None}
                for i in range(1, width + 1)]
        candidate = {
            "id": str(uuid.uuid4()),
            "name": tname,
            "r1": r1,
            "c1": c1,
            "r2": r2,
            "c2": c2,
            "header_row": header_row,
            "totals_row": False,
            "columns": cols,
            "auto_filter": bool(has_buttons or filter_el is not None),
            "filters": filters,
            "style": None,
        }
        try:
            validated = st_mod.validate_sheet_table(candidate, code="INVALID_ARGUMENT", status=400)
        except EngineError:
            omitted_tbl_by_pos[pos] = omitted_tbl_by_pos.get(pos, 0) + 1
            continue
        validated.pop("id", None)
        placed.append(rect)
        seen_tables.add(folded)
        total_tables += 1
        tables_by_pos.setdefault(pos, []).append(validated)
    return tables_by_pos, af_by_pos, omitted_af_by_pos, omitted_tbl_by_pos


def populate_ods_table_headers(tables, header_cells):
    """Fill ODS ``sheet_table`` column names from captured ``(row, col) -> text`` header cells, deduplicating cleanly."""
    for tbl in tables or ():
        if not tbl.get("header_row", True):
            continue
        r1, c1, c2 = tbl["r1"], tbl["c1"], tbl["c2"]
        seen = set()
        new_cols = []
        for idx, col in enumerate(range(c1, c2 + 1), 1):
            raw = (header_cells.get((r1, col)) or "").strip()
            if not raw or len(raw) > st_mod.MAX_COLUMN_NAME_CHARS or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
                base = f"Column{idx}"
            else:
                base = raw
            cand = base
            suffix = 2
            while cand.lower() in seen:
                tag = f" {suffix}"
                cand = base[: st_mod.MAX_COLUMN_NAME_CHARS - len(tag)] + tag
                suffix += 1
            seen.add(cand.lower())
            new_cols.append({**tbl["columns"][idx - 1], "name": cand})
        tbl["columns"] = new_cols


# --- ODS Export Helpers ----------------------------------------------------------------------------------------


def ods_named_expressions_element(defined_names, sheet_names, *, scope_sheet=None, convert_formula=None):
    """Build ``<table:named-expressions>`` for workbook scope (``scope_sheet is None``) or one sheet."""
    items = [
        item for item in (defined_names or ())
        if (item.get("scope_sheet") is None if scope_sheet is None else (
            item.get("scope_sheet") is not None and _fold(item["scope_sheet"]) == _fold(scope_sheet)
        ))
    ]
    if not items:
        return None
    root = ET.Element(q(T, "named-expressions"))
    default_sheet = scope_sheet or (sheet_names[0] if sheet_names else "Sheet1")
    for item in items:
        if item.get("kind", "range") == "range" and not item.get("broken") and item.get("sheet") and item.get("row1"):
            sh = _quote_ods_sheet(item["sheet"])
            first = f"{sh}.${column_name(item['col1'])}${item['row1']}"
            last = f"{sh}.${column_name(item['col2'])}${item['row2']}"
            addr = first if (item["row1"], item["col1"]) == (item["row2"], item["col2"]) else f"{first}:{last}"
            ET.SubElement(
                root,
                q(T, "named-range"),
                {
                    q(T, "name"): item["name"],
                    q(T, "cell-range-address"): addr,
                    q(T, "base-cell-address"): f"{_quote_ods_sheet(default_sheet)}.$A$1",
                },
            )
        else:
            formula = item.get("formula") or "=#REF!"
            if convert_formula is not None:
                try:
                    expr = convert_formula(formula)
                except EngineError:
                    expr = "of:" + formula
            else:
                expr = "of:" + formula
            b_row = item.get("base_row", 1)
            b_col = item.get("base_col", 1)
            b_sheet = item.get("base_sheet") or default_sheet
            ET.SubElement(
                root,
                q(T, "named-expression"),
                {
                    q(T, "name"): item["name"],
                    q(T, "expression"): expr,
                    q(T, "base-cell-address"): f"{_quote_ods_sheet(b_sheet)}.${column_name(b_col)}${b_row}",
                },
            )
    return root if len(root) else None


def _ods_filter_element(filters, c1):
    if not filters:
        return None
    flt_el = ET.Element(q(T, "filter"))
    parent = ET.SubElement(flt_el, q(T, "filter-and")) if len(filters) > 1 else flt_el
    for flt in filters:
        op = flt["op"]
        val = flt["value"]
        attrs = {q(T, "field-number"): str(flt["col"] - c1)}
        if val is None and op in ("=", "<>"):
            attrs[q(T, "operator")] = "empty" if op == "=" else "!empty"
            attrs[q(T, "value")] = ""
            attrs[q(T, "data-type")] = "text"
        else:
            attrs[q(T, "operator")] = _ODS_FILTER_OP_EXPORT.get(op, "=")
            attrs[q(T, "value")] = str(val)
            attrs[q(T, "data-type")] = "number" if type(val) in (int, float) else "text"
        ET.SubElement(parent, q(T, "filter-condition"), attrs)
    return flt_el


def ods_database_ranges_element(tables_by_sheet, auto_filters_by_sheet, sheet_names, report):
    """Build ``<table:database-ranges>`` under ``<office:spreadsheet>``, or ``None`` if empty."""
    root = ET.Element(q(T, "database-ranges"))
    anon_idx = 0
    for sname in sheet_names:
        sh = _quote_ods_sheet(sname)
        for tbl in (tables_by_sheet or {}).get(sname) or ():
            r1, c1, r2, c2 = tbl["r1"], tbl["c1"], tbl["r2"], tbl["c2"]
            # Database ranges retain the grid but have no calculated-column
            # or totals definitions. Locate each omission at its column.
            for col, definition in enumerate(tbl["columns"], c1):
                for field in ("calculated_formula", "totals_formula", "totals_function"):
                    if definition.get(field) is not None:
                        report.add("sheet.table", "omitted", field, sheet=sname,
                                   cell=address(r1 if field == "calculated_formula" else r2, col))
            if tbl.get("totals_row"):
                report.add("sheet.table", "omitted", "totals_row", sheet=sname, cell=address(r2, c1))
            target = f"{sh}.{address(r1, c1)}:{sh}.{address(r2, c2)}"
            attrs = {
                q(T, "name"): tbl["name"],
                q(T, "target-range-address"): target,
                q(T, "contains-header"): "true" if tbl.get("header_row", True) else "false",
                q(T, "display-filter-buttons"): "true" if tbl.get("auto_filter", True) else "false",
            }
            el = ET.SubElement(root, q(T, "database-range"), attrs)
            flt_el = _ods_filter_element(tbl.get("filters"), c1)
            if flt_el is not None:
                el.append(flt_el)
        af = (auto_filters_by_sheet or {}).get(sname)
        if af is not None:
            r1, c1, r2, c2 = af["r1"], af["c1"], af["r2"], af["c2"]
            target = f"{sh}.{address(r1, c1)}:{sh}.{address(r2, c2)}"
            attrs = {
                q(T, "name"): f"__Anonymous_Sheet_DB__{anon_idx}",
                q(T, "target-range-address"): target,
                q(T, "contains-header"): "true",
                q(T, "display-filter-buttons"): "true",
            }
            anon_idx += 1
            el = ET.SubElement(root, q(T, "database-range"), attrs)
            flt_el = _ods_filter_element(af.get("filters"), c1)
            if flt_el is not None:
                el.append(flt_el)
    return root if len(root) else None


def ods_resolve_structured_ref_to_a1(table_name, spec_text, table_map, current_sheet, current_cell):
    """Resolve the bounds and whether the row varies with the evaluating cell."""
    if not table_map:
        return None
    tbl = None
    if table_name is not None:
        tbl = table_map.get(_fold(table_name))
    elif current_sheet is not None and current_cell is not None:
        cur_fold = _fold(current_sheet)
        r, c = current_cell
        for cand in table_map.values():
            if _fold(cand.get("sheet", "")) == cur_fold and cand["r1"] <= r <= cand["r2"] and cand["c1"] <= c <= cand["c2"]:
                tbl = cand
                break
    if tbl is None:
        return None
    cur_3tuple = None
    if current_cell is not None and current_sheet is not None and _fold(current_sheet) == _fold(tbl["sheet"]):
        cur_3tuple = (tbl["sheet"], current_cell[0], current_cell[1])
    try:
        _, r1, c1, r2, c2 = st_mod.resolve_structured_ref(
            {**tbl, "sheet_id": tbl["sheet"]}, spec_text, current_cell=cur_3tuple
        )
    except FormulaError:
        return None
    return tbl["sheet"], r1, c1, r2, c2, "this_row" in st_mod.parse_structured_spec(spec_text)[0]
