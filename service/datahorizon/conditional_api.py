# SPDX-License-Identifier: GPL-3.0-only
"""REST and OpenAPI contract for v16 formatting rules."""
import copy
import time

from . import conditional_formats as cf
from .engine import encoded, require


def listing(book, *, sheet, row, col, rect, deadline):
    target = book.sheet(sheet) if sheet else None
    if row is not None:
        rect = (row,col,row,col)
    result = {"state":book.state(), "rules":[]}
    size = 128
    for sid,name in book.db.execute("SELECT id,name FROM sheets ORDER BY position,id"):
        if target and sid != target:
            continue
        for i,item in enumerate(cf.rules(book.db,sid),1):
            require(time.monotonic() <= deadline,"TIMEOUT","Conditional formats read timed out")
            if rect and not any(cf.intersect(box,rect) for box in item["ranges"]):
                continue
            entry = dict(item, sheet=name, sheet_id=sid, priority=i)
            size += len(encoded(entry).encode()) + 1
            require(size <= 4*1024*1024, "READ_LIMIT", "Filter conditional formats by sheet or range")
            result["rules"].append(entry)
    return result


def install(schemas, actions):
    string = {"type":"string"}
    boolean = {"type":"boolean"}
    uid = dict(string,format="uuid")
    color = dict(string,pattern="^#[a-fA-F0-9]{6}$")
    ids = {"type":"array","items":uid,"maxItems":cf.MAX_RULES,"uniqueItems":True}
    ranges = {"type":"array","minItems":1,"maxItems":cf.MAX_AREAS,
              "items":{"$ref":"#/components/schemas/ValidationRange"}}
    props = {"id":uid, "type":dict(string,enum=sorted(cf.TYPES)), "ranges":ranges,
             "anchor":{"type":"array","minItems":2,"maxItems":2,"items":{"type":"integer","minimum":1}},
             "style":{"$ref":"#/components/schemas/Style"}, "operator":dict(string,enum=list(cf.OPERATORS)),
             "period":dict(string,enum=list(cf.PERIODS)), "icon_set":dict(string,enum=list(cf.ICONS)),
             "rank":{"type":"integer","minimum":1,"maximum":1000}, "color":color,
             "colors":{"type":"array","minItems":2,"maxItems":3,"items":color},
             "thresholds":{"type":"array","minItems":2,"maxItems":5,"items":{"type":"object",
                "required":["type"],"properties":{"type":dict(string,enum=["min","max","num","percent","percentile"]),
                                                 "value":{"type":"number"}}}},
             "text":dict(string,maxLength=1024),
             **{key:dict(string,maxLength=8192) for key in ("formula1","formula2")},
             **{key:boolean for key in ("stop_if_true","bottom","percent","above","equal_average","reverse","show_value")}}
    position = {"type":"number","minimum":0,"maximum":1}
    schemas["RangeResponse"] = {"type":"object","properties":{
        "state":string, "cells":{"type":"array","items":{"type":"object","properties":{
            "row":{"type":"integer"}, "col":{"type":"integer"},
            "style":{"$ref":"#/components/schemas/Style"},
            "effective_style":{"$ref":"#/components/schemas/Style"},
            "conditional_format":{"type":"object","required":["status","rule_id","reason"],
                "properties":{"status":dict(string,enum=["pending","not_evaluated"]),"rule_id":uid,"reason":string}},
            "conditional_visuals":{"type":"object","properties":{
                "data_bar":{"type":"object","properties":{"zero":position,"end":position,"color":color,"show_value":boolean}},
                "icon":{"type":"object","properties":{"set":dict(string,enum=list(cf.ICONS)),
                        "index":{"type":"integer","minimum":0,"maximum":4},"show_value":boolean}}}}}}}}}
    schemas["ConditionalFormat"] = {"type":"object","required":["type","ranges"],"properties":props}
    items = {"type":"array","maxItems":cf.MAX_RULES,"items":{"$ref":"#/components/schemas/ConditionalFormat"}}
    schemas["SheetGeometryImport"]["properties"]["conditional_formats"] = items
    schemas["ClipboardResponse"]["properties"]["clipboard_conditional_formats"] = items
    actions["paste"][1]["clipboard_conditional_formats"] = items
    schemas["ConditionalFormatsRequest"] = copy.deepcopy(schemas["ValidationsReadRequest"])
    schemas["ConditionalFormatsResponse"] = {"type":"object","required":["rules","state"],
        "properties":{"state":string, "rules":{"type":"array","items":{"type":"object",
        "properties":dict(props,sheet=string,sheet_id=uid,priority={"type":"integer"})}}}}
    example = dict(sheet="Sheet1",ranges=[[1,1,3,1]],type="cellIs",operator="greaterThan",
                   formula1="=100",style={"bold":True,"background":"#FFC7CE"})
    actions["conditional_format_set"] = (["type","ranges"],dict(props,sheet=string),example)
    coords = {k:{"type":"integer","minimum":1} for k in ("r1","c1","r2","c2")}
    actions["conditional_format_delete"] = ([],dict(coords,sheet=string,id=uid),dict(sheet="Sheet1",r1=1,c1=1,r2=3,c2=1))
    actions["conditional_format_reorder"] = (["ids"],dict(sheet=string,ids=ids),dict(sheet="Sheet1",ids=[]))
