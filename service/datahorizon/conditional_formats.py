# SPDX-License-Identifier: GPL-3.0-only
"""Ordered conditional formats. Rules are data, never stored cell formatting."""
import json
import math
import re
import uuid

from . import geometry, validations as v
from .engine import EngineError, encoded, require, MAX_ROWS, MAX_COLS
from .formula import (FormulaError, Unmaintainable, transform_structure, move_references,
                      delete_sheet_references, rename_sheet_references)
from .formulas.refs import translate
from .styles import validate_style

NAMESPACE = "conditional_formatting"
ID = "rules"
MAX_RULES = 1024
MAX_BOOK = 8192
MAX_BYTES = 512 * 1024
MAX_AREAS = 256
ACTIONS = {"conditional_format_set", "conditional_format_delete", "conditional_format_reorder"}
VISUAL = {"colorScale", "dataBar", "iconSet"}
AGGREGATE = VISUAL | {"duplicateValues", "uniqueValues", "top10", "aboveAverage"}
TEXT = {"containsText", "notContainsText", "beginsWith", "endsWith"}
TYPES = AGGREGATE | TEXT | {"cellIs", "expression", "containsBlanks", "notContainsBlanks",
                            "containsErrors", "notContainsErrors", "timePeriod"}
OPERATORS = ("equal", "notEqual", "lessThan", "lessThanOrEqual", "greaterThan",
             "greaterThanOrEqual", "between", "notBetween")
PERIODS = ("today", "yesterday", "tomorrow", "last7Days", "thisWeek", "lastWeek",
           "nextWeek", "thisMonth", "lastMonth", "nextMonth")
ICONS = ("3Arrows", "3TrafficLights1", "3Flags", "3Symbols", "4Arrows", "5Arrows")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
COMMON = {"id", "type", "ranges", "anchor", "stop_if_true"}
FIELDS = {
    "cellIs": {"operator", "formula1", "formula2"}, "expression": {"formula1"},
    "timePeriod": {"period"}, "top10": {"rank", "percent", "bottom"},
    "aboveAverage": {"above", "equal_average"}, "colorScale": {"colors", "thresholds"},
    "iconSet": {"icon_set", "thresholds", "reverse", "show_value"},
    "dataBar": {"color", "thresholds", "show_value"},
    **{t: {"text"} for t in TEXT},
}


def check(condition, message="Invalid conditional formatting rule"):
    require(condition, "INVALID_CONDITIONAL_FORMAT", message)


def number(x):
    return type(x) in (int, float) and abs(x) <= 1.7976931348623157e308 and math.isfinite(x)


def rule(raw, *, stored=False):
    check(isinstance(raw, dict))
    kind = raw.get("type")
    check(isinstance(kind, str) and kind in TYPES, "Unsupported conditional format type")
    allowed = COMMON | FIELDS.get(kind, set()) | (set() if kind in VISUAL else {"style"})
    check(not set(raw) - allowed, "Unexpected conditional format property")
    out = dict(raw)
    if not stored:
        out.setdefault("id", str(uuid.uuid4()))
    check(isinstance(out.get("id"), str) and v._is_canonical_uuid(out["id"]), "Invalid rule UUID")
    boxes = raw.get("ranges")
    check(isinstance(boxes, list) and 1 <= len(boxes) <= MAX_AREAS, "Provide 1–256 target areas")
    boxes = [v._parse_range_item(b, stored=stored, code="INVALID_CONDITIONAL_FORMAT") for b in boxes]
    anchor = out.setdefault("anchor", boxes[0][:2])
    check(isinstance(anchor, list) and len(anchor) == 2)
    v._parse_range_item(anchor * 2, code="INVALID_CONDITIONAL_FORMAT")
    out["ranges"] = v.normalize_union_rects(boxes)
    require(len(out["ranges"]) <= MAX_AREAS, "LIMIT", "Too many conditional format areas")
    for name in allowed & {"stop_if_true", "percent", "bottom", "above", "equal_average", "reverse", "show_value"}:
        check(type(out.setdefault(name, name in ("above", "show_value"))) is bool)
    if kind not in VISUAL:
        validate_style(out.setdefault("style", {}))
    if kind in ("cellIs", "expression"):
        if kind == "cellIs":
            check(raw.get("operator") in OPERATORS, "Invalid comparison operator")
        pair = raw.get("operator") in ("between", "notBetween")
        check(("formula2" in raw) == pair, "Invalid operand count")
        for key in ("formula1", "formula2") if pair else ("formula1",):
            value = raw.get(key)
            check(isinstance(value, str) and 0 < len(value) <= 8192 and value.strip(" =") and "\x00" not in value,
                  "A formula or comparison operand is required")
            out[key] = value if value.startswith("=") else "=" + value
            check(len(out[key]) <= 8192)
    if kind in TEXT:
        check(isinstance(raw.get("text"), str) and 1 <= len(raw["text"]) <= 1024 and "\x00" not in raw["text"])
    if kind == "top10":
        rank = out.setdefault("rank", 10)
        check(type(rank) is int and 1 <= rank <= (100 if out["percent"] else 1000))
    if kind == "timePeriod":
        check(raw.get("period") in PERIODS)
    if kind in VISUAL:
        if kind == "colorScale":
            colors = out.setdefault("colors", ["#FFFFFF", "#63BE7B"])
            check(isinstance(colors, list) and len(colors) in (2, 3))
            check(all(isinstance(c, str) and COLOR.fullmatch(c) for c in colors))
            size = len(colors)
        elif kind == "iconSet":
            check(out.setdefault("icon_set", "3Arrows") in ICONS)
            size = int(out["icon_set"][0])
        else:
            color = out.setdefault("color", "#638EC6")
            check(isinstance(color, str) and COLOR.fullmatch(color))
            size = 2
        defaults = ([{"type": "percent", "value": int(100*i/size)} for i in range(size)]
                    if kind == "iconSet" else [{"type": "min"}] +
                    ([{"type": "percentile", "value": 50}] if size == 3 else []) + [{"type": "max"}])
        stops = out.setdefault("thresholds", defaults)
        check(isinstance(stops, list) and len(stops) == size)
        for i, stop in enumerate(stops):
            check(isinstance(stop, dict) and stop.get("type") in ("min", "max", "num", "percent", "percentile"))
            if stop["type"] in ("min", "max"):
                check(set(stop) == {"type"} and i == (0 if stop["type"] == "min" else size-1))
            else:
                check(set(stop) == {"type", "value"} and number(stop["value"]))
                check(stop["type"] == "num" or 0 <= stop["value"] <= 100)
    if stored:
        check(out == raw, "Noncanonical conditional format metadata")
    return out


def validate(payload, seen=None):
    check(isinstance(payload, dict) and set(payload) == {ID})
    rules = payload[ID]
    check(isinstance(rules, list) and rules)
    require(len(rules) <= MAX_RULES and len(encoded(payload).encode()) <= MAX_BYTES,
            "LIMIT", "Conditional formats exceed 1,024 rules or 512 KiB on one sheet")
    if seen is None:
        seen = set()
    for item in rules:
        rid = rule(item, stored=True)["id"]
        check(rid not in seen, "Duplicate conditional format ID")
        seen.add(rid)
    require(len(seen) <= MAX_BOOK, "LIMIT", "Workbook exceeds 8,192 conditional formats")
    return rules


def enabled(db):
    return db.execute("SELECT format_version FROM dh_meta").fetchone()[0] >= 16


def rules(db, sid):
    if not enabled(db):
        return []
    row = db.execute("SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
                     (NAMESPACE, sid, ID)).fetchone()
    return json.loads(row[0])[ID] if row else []


def store(book, sid, items):
    if items:
        validate({ID: items})
        book.ensure_v16()
        seen = {item["id"] for item in items}
        for payload, in book.db.execute("SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id<>?", (NAMESPACE, sid)):
            for other in json.loads(payload)[ID]:
                check(other["id"] not in seen, "Duplicate conditional format ID across sheets")
                seen.add(other["id"])
        require(len(seen) <= MAX_BOOK, "LIMIT", "Workbook exceeds 8,192 conditional formats")
    geometry.store_object(book, NAMESPACE, sid, ID, {ID: items} if items else None, require_v10=False)


def intersect(a, b):
    box = [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]
    return box if box[0] <= box[2] and box[1] <= box[3] else None


def mutate(book, req):
    sid = book.sheet(req.get("sheet", "Sheet1"))
    items = rules(book.db, sid)
    by_id = {r["id"]: r for r in items}
    params = {k: x for k, x in req.items() if k not in ("action", "sheet", "expected_state", "operation_id", "label")}
    result = {}
    if req["action"] == "conditional_format_set":
        new = rule(params)
        by_id[new["id"]] = new
        items = list(by_id.values())
        result["conditional_format"] = new
    elif req["action"] == "conditional_format_reorder":
        order = params.get("ids")
        check(set(params) == {"ids"} and isinstance(order, list) and all(isinstance(x, str) for x in order)
              and len(order) == len(items) and set(order) == by_id.keys(), "Supply every rule ID exactly once")
        items = [by_id[rid] for rid in order]
    elif set(params) == {"id"}:
        require(isinstance(params["id"], str) and params["id"] in by_id, "NOT_FOUND", "Rule not found", 404)
        del by_id[params["id"]]
        items = list(by_id.values())
    else:
        box = v._parse_range_item(params, code="INVALID_CONDITIONAL_FORMAT")
        items = v._carve_from_rules(items, [box])
    store(book, sid, items)
    return result


def mapped(item, transform):
    out = dict(item)
    for key in ("formula1", "formula2"):
        if key in item:
            try:
                result = transform(item[key])
                out[key] = result[0] if isinstance(result,tuple) else result
            except (FormulaError, Unmaintainable) as error:
                raise EngineError("INVALID_CONDITIONAL_FORMAT", "Cannot maintain rule references") from error
    return out


def reanchor(item, anchor):
    dr, dc = (a-b for a, b in zip(anchor, item["anchor"]))
    return dict(mapped(item, lambda src: translate(src, dr, dc, reject_out_of_grid=True)), anchor=anchor)


def clipboard(db, sid, box):
    result = []
    for item in rules(db, sid):
        areas = [cut for area in item["ranges"] if (cut := intersect(area, box))]
        if areas:
            result.append(dict(item, ranges=areas))
    return result


def paste(book, sid, target, incoming, origin):
    check(isinstance(incoming, list) and len(incoming) <= MAX_RULES)
    check(all(type(x) is int for x in origin) and 1 <= origin[0] <= MAX_ROWS and 1 <= origin[1] <= MAX_COLS)
    dr, dc = target[0]-origin[0], target[1]-origin[1]
    items = v._carve_from_rules(rules(book.db, sid), [target])
    for raw in incoming:
        item = rule(raw)
        boxes = [[a+dr, b+dc, c+dr, d+dc] for a,b,c,d in item["ranges"]]
        check(all(intersect(b, target) == b for b in boxes), "Rule outside clipboard")
        items.append(dict(reanchor(item, boxes[0][:2]), ranges=boxes, id=str(uuid.uuid4())))
    if items or enabled(book.db):
        store(book, sid, items)


def clear(book, sid, coords):
    items = rules(book.db, sid)
    if items and coords:
        store(book, sid, v._carve_from_rules(items, v.coalesce_rects([[r,c,r,c] for r,c in coords])))


def fill(book, sid, r1, c1, r2, c2, mode):
    items = rules(book.db, sid)
    if not items:
        return
    seed = [r1,c1,r2 if mode == "right" else r1,c2 if mode == "down" else c1]
    result = []
    for item in items:
        areas = []
        for box in item["ranges"]:
            areas.extend(v.subtract_rect(box, [r1,c1,r2,c2]))
            cut = intersect(box, seed)
            if cut:
                areas.append([cut[0],cut[1],cut[2] if mode == "right" else r2,cut[3] if mode == "down" else c2])
        if areas:
            result.append(dict(item, ranges=v.normalize_union_rects(areas)))
    store(book, sid, result)


def transform_all(book, fn):
    if not enabled(book.db):
        return
    rows = book.db.execute("SELECT s.id,s.name,o.payload FROM dh_objects o JOIN sheets s "
                           "ON s.id=o.sheet_id WHERE o.namespace=?", (NAMESPACE,)).fetchall()
    for sid, name, payload in rows:
        items = json.loads(payload)[ID]
        updated = [new for item in items for new in fn(sid, name, item)]
        if items != updated:
            store(book, sid, updated)


def adjust(book, target, axis, start, count, delete):
    if not enabled(book.db):
        return
    names = dict(book.db.execute("SELECT id,name FROM sheets ORDER BY position,id"))
    index = 0 if axis == "row" else 1
    maximum = MAX_ROWS if index == 0 else MAX_COLS

    def shift(sid, name, item):
        def rewrite(src):
            return transform_structure(src, name, names[target], axis, start, count,
                                       delete, target_id=target, sheet_order=list(names.values()))
        if sid == target:
            boxes = []
            for area in item["ranges"]:
                whole = area[index] == 1 and area[index+2] == maximum
                box = area if whole else v._shift_validation_rect(area, axis, start, count, delete)
                require(delete or box is not None, "LIMIT", "Conditional format would leave the grid")
                if box:
                    boxes.append(box)
            if not boxes:
                return []
            boxes = v.normalize_union_rects(boxes)
            anchor = boxes[0][:2]
            previous = anchor.copy()
            if previous[index] >= start:
                if delete:
                    previous[index] += count
                elif previous[index] >= start+count:
                    previous[index] -= count
                else:
                    # A whole axis still begins at 1. Follow the old first
                    # cell through insertion, then translate back to the new
                    # first cell so only absolute components stay shifted.
                    shifted = anchor.copy()
                    shifted[index] += count
                    updated = mapped(reanchor(item, previous), rewrite)
                    return [reanchor(dict(updated, ranges=boxes, anchor=shifted), anchor)]
            item = dict(reanchor(item, previous), ranges=boxes, anchor=anchor)
        return [mapped(item, rewrite)]
    transform_all(book, shift)


def duplicate(book, target, new_id, old_name, new_name, table_renames):
    from .sheet_tables import rewrite_structured_refs
    def rewrite(src):
        src = rename_sheet_references(src, old_name, new_name, target_id=target, new_id=new_id)
        if isinstance(src,tuple):
            src = src[0]
        for before, after in (table_renames or {}).items():
            src = rewrite_structured_refs(src, before, after)
        return src
    copies = [dict(mapped(r, rewrite), id=str(uuid.uuid4())) for r in rules(book.db, target)]
    if copies:
        store(book, new_id, copies)


def rename(book, target, old_name, new_name):
    transform_all(book, lambda sid, name, item: [mapped(item, lambda src:
                  rename_sheet_references(src, old_name, new_name, target_id=target))])


def remove_sheet(book, target):
    old = book.db.execute("SELECT name FROM sheets WHERE id=?", (target,)).fetchone()[0]
    transform_all(book, lambda sid, name, item: [item] if sid == target else [mapped(item, lambda src:
                  delete_sheet_references(src, name, old, target_id=target))])


def move(book, target, box, row, col):
    if not enabled(book.db):
        return
    names = dict(book.db.execute("SELECT id,name FROM sheets ORDER BY position,id"))
    dr, dc = row-box[0], col-box[1]
    dest = [row, col, box[2]+dr, box[3]+dc]
    def shift(sid, name, item):
        def rewrite(src, *, absolute_only=False):
            return move_references(src, name, names[target], box, dr, dc,
                                   target_id=target, sheet_order=list(names.values()), absolute_only=absolute_only)
        if sid != target:
            return [mapped(item, rewrite)]
        result = []
        for survivor in v._carve_from_rules([item], [box, dest]):
            if intersect(survivor["anchor"] * 2, box):
                survivor = reanchor(survivor, survivor["ranges"][0][:2])
            result.append(mapped(survivor, rewrite))
        cuts = [cut for b in item["ranges"] if (cut := intersect(box, b))]
        if cuts:
            areas = [[a+dr,b+dc,c+dr,d+dc] for a,b,c,d in cuts]
            # Test membership in the source box before translating the
            # relative parts of the formula to the destination.
            moved = reanchor(item, cuts[0][:2])
            moved = mapped(moved, lambda src: rewrite(src, absolute_only=True))
            result.append(dict(reanchor(moved, areas[0][:2]), ranges=areas,
                               id=str(uuid.uuid4()) if result else item["id"]))
        return result
    transform_all(book, shift)
