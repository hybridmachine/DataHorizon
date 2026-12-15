# SPDX-License-Identifier: GPL-3.0-only
"""Bounded read-only inspection; never repairs data, evaluates formulas or runs code."""
import json
import sqlite3
import time

from .engine import EngineError, Workbook, require, sql_deadline, typed
from .styles import style_needs_v11, style_needs_v12
from .formula import FormulaError
from .formula_admission import status as formula_status
from .formula_refs import scan

INSPECTION_CELLS = 10_000
INSPECTION_BYTES = 8*1024*1024
INSPECTION_SAMPLES = 100


def inspect_inputs(book, *, cancel_event=None):
    """Check stored inputs without evaluating them. A formula the calculator can evaluate is valid; one it cannot, but
    whose references the lenient scanner reads (as imports store by design), and a cell of kind unmaintained are valid
    inputs counted under unevaluable_formulas and unmaintained_formulas; a formula source that cannot even be scanned
    is an issue."""
    result={"checked_cells":0,"checked_attachments":0,"checked_bytes":0,"complete":True,"issue_count":0,"issues":[],
            "unevaluable_formulas":{"count":0,"samples":[]},"unmaintained_formulas":{"count":0,"samples":[]},
            "max_cells":INSPECTION_CELLS,"max_bytes":INSPECTION_BYTES,"formula_check":"syntax and evaluability only; no evaluation"}
    def issue(code,message,location=None):
        result["issue_count"]+=1
        if len(result["issues"])<100:
            result["issues"].append({**(location or {}),"code":code,"message":str(message)[:200]})
    def counted(key,location,**detail):
        found=result[key]; found["count"]+=1
        if len(found["samples"])<INSPECTION_SAMPLES: found["samples"].append({**location,**detail})
    def checkpoint():
        require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Inspection cancelled", 409)
        require(time.monotonic()<=deadline,"TIMEOUT","Input inspection exceeded five seconds")
    with book.lock:
        deadline=time.monotonic()+5
        checkpoint()
        book.refresh(deadline=deadline)
        book.db.execute("BEGIN")
        result["state"]=book.state()
        previous=book.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,1024*1024)
        try:
            book.refresh(deadline=deadline)
            result["state"]=book.state()
            with sql_deadline(book.db,deadline,cancel_event=cancel_event):
                format_version=book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
                # Stored formulas name sheets by identity; either spelling is a sheet of this workbook.
                sheet_catalog=list(book.db.execute("SELECT id,name FROM sheets"))
                sheet_id_to_name=dict(sheet_catalog)
                sheet_names=[value for row in sheet_catalog for value in row]
                from . import names as names_mod, sheet_tables as st_mod
                all_names=names_mod.names(book.db) if format_version>=6 else []
                wb_names={item["name"] for item in all_names if item.get("scope_sheet_id") is None}
                scoped_names={}
                for item in all_names:
                    sid=item.get("scope_sheet_id")
                    if sid is not None:
                        scoped_names.setdefault(sid,set()).add(item["name"])
                table_map={}
                if format_version>=13:
                    for sid,_,tbl in st_mod.tables(book.db):
                        sname=sheet_id_to_name.get(sid)
                        if sname is not None:
                            table_map[tbl["name"].lower()]={**tbl,"sheet":sname}
                rows=book.db.execute("SELECT s.id,s.name,c.row,c.col,c.source,c.kind,c.style FROM cells c JOIN sheets s ON s.id=c.sheet_id ORDER BY c.sheet_id,c.row,c.col LIMIT ?",(INSPECTION_CELLS+1,))
                for sheet_id,name,row,col,source,kind,style in rows:
                    if result["checked_cells"]>=INSPECTION_CELLS:
                        result.update(complete=False,stop_reason="cell_limit"); break
                    checkpoint()
                    size=sum(len(v.encode()) if isinstance(v,str) else len(v) if isinstance(v,bytes) else 8 for v in (source,kind,style))
                    if result["checked_bytes"]+size>INSPECTION_BYTES:
                        result.update(complete=False,stop_reason="byte_limit"); break
                    result["checked_cells"]+=1; result["checked_bytes"]+=size
                    location={"sheet":name,"row":row,"col":col}
                    try:
                        require(isinstance(style,str) and len(style.encode())<=65536,"INVALID_STYLE","Style JSON must be text no larger than 64 KiB")
                        value=typed({"source":source,"kind":kind,"style":json.loads(style)})
                        if value["kind"]=="error":
                            require(format_version>=13,"FORMAT_VERSION","Error-literal cells require native format 13",409)
                        if style_needs_v12(value["style"]):
                            require(format_version>=12,"INVALID_FORMAT","Custom number formats require native format 12",409)
                        elif format_version < 11:
                            require(not style_needs_v11(value["style"]), "INVALID_FORMAT",
                                    "Extended cell styles require native format 11", 409)
                        if value["kind"]=="unmaintained": counted("unmaintained_formulas",location)
                        elif value["kind"]=="formula" and (problem:=formula_status(
                            source,
                            sheet_names,
                            defined_names=wb_names | scoped_names.get(sheet_id,set()),
                            sheet_tables=table_map or None,
                            current_sheet=name,
                            current_cell=(row,col),
                        )) is not None:
                            if scan(source) is None: raise FormulaError("Formula source cannot be read: "+(problem[1] or problem[0]))
                            counted("unevaluable_formulas",location,reason=problem[0])
                    except (EngineError,FormulaError,ValueError,TypeError,UnicodeError,RecursionError) as error:
                        issue(error.body["code"] if isinstance(error,EngineError) else "INVALID_FORMULA" if isinstance(error,FormulaError) else "INVALID_INPUT",error,location)
                if result["complete"] and format_version>=14:
                    from . import attachments
                    def _reject_constant(token):
                        raise ValueError(f"Non-standard JSON constant: {token}")
                    att_limit=max(0,INSPECTION_CELLS-result["checked_cells"])+1
                    att_rows=book.db.execute(
                        "SELECT s.name,a.row,a.col,a.kind,a.payload FROM dh_cell_attachments a "
                        "JOIN sheets s ON s.id=a.sheet_id ORDER BY a.sheet_id,a.row,a.col,a.kind LIMIT ?",
                        (att_limit,),
                    )
                    for name,row,col,att_kind,payload in att_rows:
                        if result["checked_cells"]+result["checked_attachments"]>=INSPECTION_CELLS:
                            result.update(complete=False,stop_reason="cell_limit"); break
                        checkpoint()
                        size=sum(len(v.encode()) if isinstance(v,str) else len(v) if isinstance(v,bytes) else 8 for v in (att_kind,payload))
                        if result["checked_bytes"]+size>INSPECTION_BYTES:
                            result.update(complete=False,stop_reason="byte_limit"); break
                        result["checked_attachments"]+=1; result["checked_bytes"]+=size
                        location={"sheet":name,"row":row,"col":col,"attachment_kind":att_kind}
                        try:
                            require(isinstance(payload,str) and len(payload.encode())<=attachments.MAX_ATTACHMENT_PAYLOAD_BYTES,
                                    "INVALID_FORMAT","Attachment payload must be text no larger than 64 KiB",409)
                            parsed=json.loads(payload,parse_constant=_reject_constant)
                            attachments.validate_attachment(att_kind,parsed,stored=True)
                        except (EngineError,ValueError,TypeError,UnicodeError) as error:
                            issue(error.body["code"] if isinstance(error,EngineError) else "INVALID_FORMAT",error,location)
                if result["complete"] and format_version>=15:
                    from . import validations, fixed_arrays
                    def _reject_val_constant(token):
                        raise ValueError(f"Non-standard JSON constant: {token}")
                    seen_val_ids=set()
                    cf_ids=set()
                    from . import conditional_formats as cf
                    total_val_rules=0
                    val_rows=book.db.execute(
                        "SELECT s.name,o.id,o.payload,o.namespace FROM dh_objects o JOIN sheets s ON s.id=o.sheet_id "
                        "WHERE o.namespace IN (?,?,?) ORDER BY o.sheet_id,o.id",
                        (validations.NAMESPACE,cf.NAMESPACE,fixed_arrays.NAMESPACE),
                    )
                    for name,obj_id,payload,namespace in val_rows:
                        checkpoint()
                        size=sum(len(v.encode()) if isinstance(v,str) else len(v) if isinstance(v,bytes) else 8 for v in (obj_id,payload))
                        if result["checked_bytes"]+size>INSPECTION_BYTES:
                            result.update(complete=False,stop_reason="byte_limit"); break
                        result["checked_bytes"]+=size
                        location={"sheet":name,"object_id":obj_id,"namespace":namespace}
                        try:
                            if namespace==fixed_arrays.NAMESPACE:
                                # Workbook opening already verified anchors, children and merge conflicts.
                                fixed_arrays.decode(name,obj_id,payload)
                                continue
                            if namespace==cf.NAMESPACE:
                                require(format_version>=16 and obj_id==cf.ID and isinstance(payload,str)
                                        and len(payload.encode())<=cf.MAX_BYTES,"INVALID_FORMAT","Invalid conditional formats",409)
                                cf.validate(json.loads(payload,parse_constant=_reject_val_constant),cf_ids)
                                continue
                            require(obj_id==validations.OBJECT_ID,"INVALID_FORMAT","Invalid data validation identity",409)
                            require(isinstance(payload,str) and len(payload.encode())<=validations.MAX_PAYLOAD_BYTES,
                                    "INVALID_FORMAT","Data validation payload exceeds 512 KiB",409)
                            parsed=json.loads(payload,parse_constant=_reject_val_constant)
                            validated=validations.validate_sheet_payload(parsed,check_bytes=False)
                            for rule in validated["rules"]:
                                rid=rule["id"]
                                require(rid not in seen_val_ids,"INVALID_FORMAT",f"Duplicate validation rule id across sheets: {rid}",409)
                                seen_val_ids.add(rid)
                                total_val_rules+=1
                                require(total_val_rules<=validations.MAX_RULES_PER_WORKBOOK,"LIMIT",
                                        f"Workbook exceeds {validations.MAX_RULES_PER_WORKBOOK:,} data validation rules")
                        except (EngineError,ValueError,TypeError,UnicodeError) as error:
                            issue(error.body["code"] if isinstance(error,EngineError) else "INVALID_FORMAT",error,location)
            book.verify_file()
        except EngineError as error:
            if error.body["code"]!="TIMEOUT": raise
            result.update(complete=False,stop_reason="time_limit")
        except sqlite3.Error as error:
            result.update(complete=False,stop_reason="storage_read_limit_or_error")
            issue("INPUT_SCAN_FAILED",error)
        finally:
            book.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,previous)
            book.db.execute("ROLLBACK")
    result["inputs_valid"] = result["complete"] and not result["issue_count"]
    return result


def inspect_native(path, *, cancel_event=None):
    book=Workbook(path,readonly=True,store=False,cancel_event=cancel_event)
    try:
        # Tie the input scan to the state whose opening integrity checks passed.
        initial_state=book.state()
        inputs=inspect_inputs(book,cancel_event=cancel_event)
        require(cancel_event is None or not cancel_event.is_set(), "CANCELLED", "Inspection cancelled", 409)
        result=book.info()
        # Metadata cannot silently be presented as belonging to a newer state.
        require(result["state"]==inputs["state"]==initial_state,"STALE_STATE","Workbook changed during inspection; inspect again",409)
        return {"path":result["path"],"workbook_id":result["id"],"format_version":result["format_version"],
                "sheets":result["sheets"],"sqlite_integrity":"ok","readonly":True,"inputs":inputs,
                "report":["SQLite quick_check and native schema/catalog/coordinate validation passed within the opening budget.",
                          f'Input inspection checked {inputs["checked_cells"]} cells; {inputs["issue_count"]} issues; '+("complete." if inputs["complete"] else "incomplete: "+inputs["stop_reason"]+". Unchecked inputs are not validated."),
                          f'{inputs["unevaluable_formulas"]["count"]} stored formulas DataHorizon cannot evaluate and {inputs["unmaintained_formulas"]["count"]} '
                          "with unmaintained references are valid inputs (they calculate to an error naming the reason), not issues.",
                          "Input inspection is limited to 10,000 cells / 8 MiB / five seconds, with a 1-MiB SQLite record bound. Formula syntax is checked without evaluation or export-compatibility promises.",
                          "No code, change handlers, recalculation or repairs were run. Inspection opens no persistent client handle. Retain the original and inspect a native copy for further recovery work."]}
    finally:
        book.close()
