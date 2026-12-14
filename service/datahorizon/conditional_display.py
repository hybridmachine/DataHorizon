# SPDX-License-Identifier: GPL-3.0-only
"""Bounded overlays for a single viewport. No generated styles enter cells or history."""
from collections import Counter
from datetime import date, timedelta
import math
import time

from . import conditional_formats as cf, validations as v, geometry
from .engine import EngineError, FormulaError, require, encoded, display_with_style
from .styles import patch_style
from .temporal import Temporal, to_serial

MAX_SCAN = 10_000
MAX_OVERLAP = 32
CACHE_BYTES = 4 * 1024 * 1024


class Unavailable(Exception):
    pass


def numeric(value):
    if isinstance(value, Temporal):
        return to_serial(value)
    return value if cf.number(value) else None


def key(value):
    """Typed comparison order for nonblank, non-error scalars."""
    if isinstance(value, bool):
        return (2, value)
    n = numeric(value)
    if n is not None:
        return (0, n)
    if isinstance(value, str):
        return (1, value.casefold())
    return None


def comparison_bound(operand, name, value_key):
    try:
        bound = operand(name)
    except FormulaError as exc:
        if exc.timeout or not exc.storable or exc.code == "#LIMIT!":
            raise
        return None
    if bound is None:
        # A reference to an empty cell takes the type of the other operand.
        rank = value_key[0]
        return (rank, (0, "", False)[rank])
    return key(bound)


def period_match(period, day, today):
    offset = (day-today).days
    if period.endswith("Month"):
        offset = (day.year-today.year)*12 + day.month-today.month
    elif period.endswith("Week"):
        offset = (offset + (today.weekday()+1)%7)//7
    if period == "last7Days":
        return -6 <= offset <= 0
    return offset == (-1 if period.startswith("last") or period == "yesterday" else
                      1 if period.startswith("next") or period == "tomorrow" else 0)


def threshold(stop, values):
    t, x = stop["type"], stop.get("value", 0)
    if t == "min":
        return values[0]
    if t == "max":
        return values[-1]
    if t == "num":
        return x
    if t == "percent":
        return values[0]*(1-x/100) + values[-1]*(x/100)
    pos = (len(values)-1)*x/100
    f = pos-int(pos)
    return values[int(pos)]*(1-f) + values[math.ceil(pos)]*f


def fraction(x, lo, hi):
    if lo == hi:
        return 0.5
    scale = max(abs(hi), abs(lo), 1)
    return min(1, max(0, (x/scale-lo/scale)/(hi/scale-lo/scale)))


def aggregate(rule, values, counts):
    kind = rule["type"]
    if kind in ("duplicateValues", "uniqueValues"):
        return counts
    if not values:
        return None
    values.sort()
    if kind == "top10":
        n = rule["rank"]
        n = math.ceil(n*len(values)/100) if rule["percent"] else min(n, len(values))
        return values[n-1 if rule["bottom"] else -n]
    if kind == "aboveAverage":
        return math.fsum(x/len(values) for x in values)
    stops = [threshold(s, values) for s in rule["thresholds"]]
    if stops != sorted(stops):
        raise Unavailable("threshold_order")
    return stops


def visual(rule, x, stops):
    kind = rule["type"]
    if kind == "colorScale":
        i = int(len(stops) == 3 and x > stops[1])
        f = fraction(x, *stops[i:i+2])
        a,b = rule["colors"][i:i+2]
        color = "#" + "".join(f"{round(int(a[k:k+2],16)*(1-f)+int(b[k:k+2],16)*f):02x}" for k in (1,3,5))
        return {"background": color}
    if kind == "dataBar":
        lo, hi = stops
        if rule["thresholds"][0]["type"] == "min":
            lo = min(0, lo)
        if rule["thresholds"][-1]["type"] == "max":
            hi = max(0, hi)
        return {"data_bar": {"zero": fraction(0,lo,hi), "end": fraction(x,lo,hi),
                             "color": rule["color"], "show_value": rule["show_value"]}}
    index = sum(x >= t for t in stops[1:])
    return {"icon": {"set": rule["icon_set"], "index": len(stops)-1-index if rule["reverse"] else index,
                     "show_value": rule["show_value"]}}


def evaluate(rule, value, stats, operand, today):
    t = rule["type"]
    error = isinstance(value, FormulaError)
    blank = value is None or value == ""
    if t == "expression":
        result = operand("formula1")
        match = isinstance(result, (bool, int, float)) and bool(result)
    elif t in ("containsErrors", "notContainsErrors"):
        match = error == (t == "containsErrors")
    elif t in ("containsBlanks", "notContainsBlanks"):
        match = (blank or (isinstance(value, str) and not value.strip())) == (t == "containsBlanks")
    elif error or blank:
        return None
    elif t == "cellIs":
        a = key(value)
        if a is None:
            return None
        b = comparison_bound(operand, "formula1", a)
        if b is None:
            return None
        op = rule["operator"]
        if op in ("between", "notBetween"):
            c = comparison_bound(operand, "formula2", a)
            if c is None:
                return None
            match = (min(b,c) <= a <= max(b,c)) == (op == "between")
        else:
            match = {"equal": a==b, "notEqual": a!=b, "greaterThan": a>b, "lessThan": a<b,
                     "greaterThanOrEqual": a>=b, "lessThanOrEqual": a<=b}[op]
    elif t in cf.TEXT:
        s,part = str(value).casefold(),rule["text"].casefold()
        match = {"containsText": part in s, "notContainsText": part not in s,
                 "beginsWith": s.startswith(part), "endsWith": s.endswith(part)}[t]
    elif t in ("duplicateValues", "uniqueValues"):
        match = stats[key(value)] == 1 if t == "uniqueValues" else stats[key(value)] > 1
    else:
        x = numeric(value)
        if x is None:
            return None
        if t == "timePeriod":
            # Reject numbers outside the 1900 date system before constructing
            # a timedelta. They can still match other, non-date rules.
            if not 0 <= x < 2958466 or 60 <= x < 61:
                return None
            day = date(1899,12,30) + timedelta(days=math.floor(x)+(x < 60))
            match = period_match(rule["period"], day, today)
        elif stats is None:
            return None
        elif t == "top10":
            match = x <= stats if rule["bottom"] else x >= stats
        elif t == "aboveAverage":
            match = rule["equal_average"] if x == stats else (x > stats) == rule["above"]
        else:
            return visual(rule, x, stats)
    return rule["style"] if match else None


def scope(book, rects):
    """Include offscreen inputs before pinning a required-current display read."""
    if not rects:
        return rects
    sid = rects[0][0]
    result = list(rects)
    for item in cf.rules(book.db, sid):
        if not any(cf.intersect(box, rect[1:]) for box in item["ranges"] for rect in rects):
            continue
        if "formula1" in item:
            return None  # Arbitrary formula and name dependencies require a whole-book wait.
        if item["type"] in cf.AGGREGATE:
            if sum((c-a+1)*(d-b+1) for a,b,c,d in item["ranges"]) <= MAX_SCAN:
                result.extend((sid,*box) for box in item["ranges"])
        if len(result) > 1024:
            return None
    return result


def apply(book, response, sid, rows, c1, c2, styles, preview, deadline, cancel, *, required=False):
    items = cf.rules(book.db, sid)
    if not items:
        return
    from .calculation_wait import StoredValueReader
    clock = book.session.current_clock()
    stamp = (response["state"], response["calculation_generation"], clock)
    if getattr(book, "_format_stamp", None) != stamp:
        book._format_stamp, book._format_stats, book._format_bytes = stamp, {}, 0
    cache = book._format_stats
    entries = {(c["row"], c["col"]): c for c in response["cells"]}
    merges = geometry.sheet_merges(book.db, sid)
    # Index only clipped row spans. A projected read may have widely spaced rows.
    from bisect import bisect_left, bisect_right
    spans = {}
    work = 0
    for item in items:
        for top,left,bottom,right in item["ranges"]:
            if left > c2 or right < c1:
                continue
            for row in rows[bisect_left(rows,top):bisect_right(rows,bottom)]:
                work += 1
                require(work <= 131072, "READ_LIMIT", "Too many rule intersections. Request a smaller range")
                spans.setdefault(row, []).append((max(c1,left), min(c2,right), item))
    if not spans:
        return
    end = min(deadline, time.monotonic()+0.11)
    reader = StoredValueReader(book, deadline=deadline)
    calc = book.calculator(seconds=max(0.001,end-time.monotonic()), clock=clock, transactional=True)
    # Resolve references through the pinned reader, including stored offscreen
    # formula dependencies. Do not publish calculation results from display work.
    def read(sheet, row, col):
        value = reader.cell(sheet,row,col)
        if value is None:
            return None
        return {"kind": "boolean" if isinstance(value,bool) else "number" if cf.number(value)
                else value.kind if isinstance(value,Temporal) else "text", "source": str(value), "value": value}
    calc.read, calc.scan, calc._prepare_spills = read, None, None
    if not reader._use_stored:
        # A private calculator avoids flushing a formatting-only fallback batch.
        reader._fallback = book.calculator(seconds=max(0.001,end-time.monotonic()),clock=clock,transactional=True)
    scanned = 0
    def budget():
        require(cancel is None or not cancel.is_set(), "CANCELLED", "Operation cancelled", 409)
        if time.monotonic() > end:
            raise Unavailable("time_limit")

    def statistics(item):
        nonlocal scanned
        rid = item["id"]
        if rid in cache:
            return cache[rid]
        count = sum((c-a+1)*(d-b+1) for a,b,c,d in item["ranges"])
        if count + scanned > MAX_SCAN:
            raise Unavailable("scan_limit")
        scanned += count
        counts, values, size = Counter(), [], 256
        duplicates = item["type"] in ("uniqueValues", "duplicateValues")
        reader.ensure_spills(sid)
        for a,b,c,d in item["ranges"]:
            for r in range(a,c+1):
                budget()
                for col in range(b,d+1):
                    if col % 128 == 0:
                        budget()
                    try:
                        val = reader.cell(sid,r,col)
                    except FormulaError:
                        continue
                    if val is None or val == "":
                        continue
                    if duplicates:
                        k = key(val)
                        if k not in counts:
                            size += 256 + 4*len(str(k[1]))
                            if size > CACHE_BYTES:
                                raise Unavailable("distinct_limit")
                        counts[k] += 1
                    else:
                        x = numeric(val)
                        if x is not None:
                            values.append(x)
        result = aggregate(item, values, counts)
        if book._format_bytes + size > CACHE_BYTES:
            cache.clear()
            book._format_bytes = 0
        cache[rid] = result
        book._format_bytes += size
        return result

    failures = {}
    for row, intervals in spans.items():
        for col in range(c1, c2+1):
            matching = []
            for left,right,rule in intervals:
                if left <= col <= right:
                    matching.append(rule)
                    if len(matching)>MAX_OVERLAP:
                        break
            if not matching or v._is_covered_merge_cell(merges,row,col):
                continue
            cell = entries.get((row,col))
            if cell is None:
                cell = dict(row=row,col=col,style={},source="",input_kind="auto",kind="blank",
                            value=None,display="",calculation="current")
            if cell.get("calculation") == "pending":
                continue
            value = cell.get("value")
            if "error" in cell:
                value = FormulaError(cell["display"])
            patches, visuals = [], {}
            rule = matching[-1]
            try:
                if len(matching)>MAX_OVERLAP:
                    raise Unavailable("overlap_limit")
                if cell.get("value_omitted"):
                    value = reader.cell(sid,row,col)
                for rule in matching:
                    budget()
                    if rule["id"] in failures:
                        raise Unavailable(failures[rule["id"]])
                    stats = statistics(rule) if rule["type"] in cf.AGGREGATE else None
                    patch = evaluate(rule, value, stats, lambda k: v._eval_rule_expr(
                        calc,rule[k],sid,rule["anchor"],row,col), clock.date())
                    if patch is None:
                        continue
                    if rule["type"] in ("dataBar", "iconSet"):
                        for k,x in patch.items():
                            visuals.setdefault(k,x)
                    else:
                        patches.append(patch)
                    if rule["stop_if_true"]:
                        break
                if not patches and not visuals:
                    continue
                effective = styles.effective(row,col,cell["style"])[0]
                for patch in reversed(patches):
                    effective = patch_style(effective, patch, preserve_resets=True)
                if not isinstance(value, FormulaError):
                    text, color = display_with_style(value, effective)
                    if color and not any("text_color" in p for p in patches):
                        effective = dict(effective, text_color=color)
                    cell["display"] = text[:128]+"…" if preview and len(text)>128 else text
                cell["effective_style"] = effective
                if visuals:
                    cell["conditional_visuals"] = visuals
            except (Unavailable, FormulaError, EngineError, ArithmeticError, ValueError) as exc:
                reason = str(exc) if isinstance(exc, Unavailable) else "formula_error"
                if isinstance(exc, EngineError):
                    if exc.body["code"] != "CALCULATION_PENDING" or required:
                        raise
                    reason = "pending"
                    if book.worker:
                        book.worker.ensure_running()
                if reason in ("scan_limit","distinct_limit","time_limit","pending","threshold_order") and rule["type"] in cf.AGGREGATE:
                    failures[rule["id"]] = reason
                cell["conditional_format"] = {"rule_id": rule["id"], "reason": reason,
                                               "status": "pending" if reason=="pending" else "not_evaluated"}
            entries[row,col] = cell
    response["cells"] = [entries[k] for k in sorted(entries)]
    require(len(encoded(response).encode()) <= 4*1024*1024, "READ_LIMIT", "Read response exceeds 4 MiB")
