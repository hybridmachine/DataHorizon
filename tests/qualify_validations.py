# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the v15 validation limits against a temporary local service."""
import argparse
from contextlib import closing
from unittest.mock import patch
import json
import os
from pathlib import Path
import platform
import signal
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from xml.etree import ElementTree as ET

from datahorizon import calculation_wait, validations as v, validations_api
from datahorizon.client import APIError
from datahorizon.engine import Workbook, EngineError, encoded
from qualify_attachments import (_start_service, _effective_peak_bytes, _snapshot_calc_tables,
                                 _check_sqlite_integrity, _mib)


def rule(box, kind="whole", **kwargs):
    return v.validate_rule(dict(ranges=[box], type=kind, **kwargs))


def store(db, sid, rules):
    db.execute("INSERT INTO dh_objects VALUES('data_validation','rules',?,?)",
               (sid,encoded(v.validate_sheet_payload({"rules":rules}))))


def finish(svc, result):
    result["peak_mib"] = _mib(_effective_peak_bytes(svc.stop(),svc))
    result["seconds"] = {p["name"]:p["seconds"] for p in svc.phases}


def catalog(work, repeats):
    path = work/"catalog.dhwb"
    with closing(Workbook(path,create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        wb.ensure_v15()
        left = 8192
        for i in range(255):
            sid = wb.sheet("Sheet1") if not i else str(uuid.uuid4())
            if i:
                wb.db.execute("INSERT INTO sheets VALUES(?,?,?)",(sid,"Sheet"+str(i+1),i))
            count = 1024 if not i else left//(255-i)
            rules = [rule([r,1,r,1],operator="greater_than",formula1="0",prompt="P"* (16 if not i else 160))
                     for r in range(1,count+1)]
            store(wb.db,sid,rules)
            left -= count
        assert left==0
        assert count > 0
        wb.db.commit()
    samples=[]
    for i in range(repeats):
        svc = _start_service(work/f"catalog-{i}","catalog")
        result = {}
        try:
            with svc.measure("open"):
                book = svc.client.open(path)
            with svc.measure("viewport"):
                book.read("Sheet1",1,1,50,10,preview=True)
            with svc.measure("filtered"):
                assert len(book.validations("Sheet1")["rules"]) == 1024
            last = book.validations("Sheet255")["rules"]
            assert len(last) == count and last[-1]["ranges"] == [[count, 1, count, 1]]
            try:
                book.validations()
            except APIError as err:
                assert err.body["code"] == "READ_LIMIT", err.body
            else:
                raise AssertionError("Oversized unfiltered catalog was returned")
            for sheet in ("Sheet1", "Sheet255"):
                try:
                    book.set_validation([[2000,1,2000,1]], "any", sheet=sheet)
                except APIError as err:
                    assert err.body["code"] == "LIMIT", err.body
                else:
                    raise AssertionError("Excess rule committed")
            result["catalog_limits_checked"] = True
            book.close()
        finally:
            finish(svc,result)
        samples.append(result)
    result = {"samples": samples}
    for label, aggregate in (("median", median), ("max", max)):
        result[label+"_seconds"] = {k: aggregate(s["seconds"][k] for s in samples)
                                    for k in ("open", "viewport", "filtered")}
    return result


def fixture(path, rows, cols):
    with closing(Workbook(path,create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        wb.ensure_v15()
        sid = wb.sheet("Sheet1")
        if cols==3:
            rules=[rule([1,1,rows,1],"list",formula1='"1,2"'),
                   rule([1,2,rows,2],operator="between",formula1="0",formula2="10"),
                   rule([1,3,rows,3],"custom",formula1="=C1>B1")]
        else:
            other = str(uuid.uuid4())
            wb.db.execute("INSERT INTO sheets VALUES(?,?,?)",(other,"Lists",1))
            store(wb.db,other,[rule([1,1,2,1],"list",formula1="=Sheet1!$F$10:$F$20")])
            rules=[rule([1,1,1048576,1],operator="greater_than",formula1="0"),
                   rule([10,6,20,6],"custom",formula1="=F10>E10"),
                   rule([10,7,20,7],operator="between",formula1="=$F10",formula2="=$F$20+5")]
        store(wb.db,sid,rules)
        wb.db.executemany("INSERT INTO cells VALUES(?,?,?,?,'number','{}')",
            ((sid,r,c,str(99 if c==1 and r%997==0 else c)) for r in range(1,rows+1) for c in range(1,cols+1)))
        wb.db.commit()


def streaming(work, rows=100000):
    path=work/"stream.dhwb"
    fixture(path,rows,3)
    svc=_start_service(work/"transfer","streaming")
    result={"rows":rows}
    try:
        book=svc.client.open(path)
        with svc.measure("edit"):
            book.apply("edit",cells=[{"row":1,"col":1,"source":"2"}])
        seen=[]
        checked = 0
        sizes=[]
        cursor=None
        while True:
            with svc.measure(f"audit_{len(sizes)}"):
                page=book.audit_validations("Sheet1",after=cursor,limit=20)
            checked += page["checked_cells"]
            assert len(encoded(page["violations"]).encode()) <= 3 * 1024 * 1024
            sizes.append(len(encoded(page).encode()))
            seen.extend((e["row"],e["col"]) for e in page["violations"])
            if not page["has_more"]:
                assert page["truncated_reason"] is None
                break
            assert page["next_cursor"] and cursor!=page["next_cursor"]
            cursor=page["next_cursor"]
        assert seen == [(r,1) for r in range(997,rows+1,997)], seen[:10]
        result.update(audit_sizes=sizes, violations=len(seen), checked_including_lookahead=checked,
                      page_limit=20)
        dest=work/"transfer.xlsx"
        with svc.measure("export"):
            assert not book.export_spreadsheet_file(dest)["report_entries"]
        book.close()
        with zipfile.ZipFile(dest) as z, z.open("xl/worksheets/sheet1.xml") as f:
            count=0
            for _,el in ET.iterparse(f):
                if el.tag.endswith("}dataValidation"):
                    count+=1
                el.clear()
            assert count==3
        with svc.measure("import"):
            summary=svc.client.prepare_spreadsheet_file(dest,mode="formulas",local=True)
            assert not summary["report_entries"]
            fresh=svc.client.open(work/"import.dhwb",create=True)
            fresh.import_staged(summary)
        assert len(fresh.validations("Sheet1")["rules"])==3
        assert fresh.read("Sheet1",rows,3,rows,3)["cells"][0]["value"]==3
        fresh.close()
    finally:
        finish(svc,result)
    # A second, independent first-page read separates readiness and scan
    # timing without instrumenting the HTTP process or changing its results.
    with closing(Workbook(path)) as wb:
        start = time.monotonic()
        with calculation_wait.wait_and_pin(
            wb, lambda b: validations_api._audit_scope(b, "Sheet1", None, None, None),
            deadline=start+2, expected_state=wb.state(),
        ):
            pinned = time.monotonic()
            evaluation = [0.0]
            original = v._evaluate_cell_with_value
            def measured(*args):
                before = time.monotonic()
                try:
                    return original(*args)
                finally:
                    evaluation[0] += time.monotonic() - before
            with patch.object(v, "_evaluate_cell_with_value", measured):
                page = v._audit_workbook_pinned(wb, sheet="Sheet1", limit=20,
                                                deadline=pinned+1.75, transactional=False)
            end = time.monotonic()
            encoded(page).encode()
            serialization = time.monotonic() - end
            found = [(e["row"], e["col"]) for e in page["violations"]]
            assert found == seen[:len(found)]
            assert len(found) == min(20, len(seen)) or page["truncated_reason"] == "time_limit"
        result["first_page_probe_seconds"] = {"wait_and_pin": round(pinned-start, 6),
                                              "scan": round(end-pinned, 6),
                                              "evaluation": round(evaluation[0], 6),
                                              "scan_other": round(end-pinned-evaluation[0], 6),
                                              "serialization": round(serialization, 6)}
        result["audit_total_seconds"] = sum(t for k,t in result["seconds"].items() if k.startswith("audit"))
    return result


def structure(work, rows=50000):
    path=work/"structure.dhwb"
    fixture(path,rows,20)
    svc=_start_service(work/"struct","structure")
    result={"cells":rows*20}
    try:
        book=svc.client.open(path)
        for action,r,c in [("rows_insert",12,6),("rows_delete",10,6),("columns_insert",10,8),("columns_delete",10,6)]:
            with svc.measure(action):
                book.apply(action,"Sheet1",start=5,count=2,confirm_large_structure=True)
            whole,interior,bounds=book.validations("Sheet1")["rules"]
            assert whole["ranges"]==[[1,1,1048576,1]], whole
            assert interior["ranges"]==[[r,c,r+10,c]] and interior["anchor"]==[r,c], interior
            col="F" if c==6 else "H"
            assert interior["formula1"]==f"={col}{r}>{chr(ord(col)-1)}{r}",interior
            assert bounds["ranges"] == [[r,c+1,r+10,c+1]] and bounds["anchor"] == [r,c+1]
            assert bounds["formula1"] == f"=${col}{r}" and bounds["formula2"] == f"=${col}${r+10}+5", bounds
            cross=book.validations("Lists")["rules"][0]
            assert cross["formula1"]==f"=Sheet1!${col}${r}:${col}${r+10}",cross
        book.close()
    finally:
        finish(svc,result)
    with closing(Workbook(path)) as wb:
        cancel = threading.Event()
        before = wb.state()
        original = v.list_rules(wb)["rules"]
        def progress(phase):
            if phase == "updating_metadata":
                cancel.set()
        try:
            wb.mutate(dict(action="rows_insert", sheet="Sheet1", start=1, count=2,
                           expected_state=before, operation_id=str(uuid.uuid4())),
                      cancel_event=cancel, large_structure_progress=progress)
        except EngineError as err:
            assert err.body["code"] == "CANCELLED", err.body
        else:
            raise AssertionError("The cancelled structure edit committed")
        assert wb.state() == before and v.list_rules(wb)["rules"] == original
        assert wb.db.execute("SELECT count(*) FROM cells WHERE row=1").fetchone()[0] == 20
        result["cancelled_structure_rolled_back"] = True
    _check_sqlite_integrity(path)
    return result


def recovery(work):
    path=work/"recovery.dhwb"
    with closing(Workbook(path,create=True)) as wb:
        wb.mutate(dict(action="edit",expected_state=wb.state(),operation_id=str(uuid.uuid4()),
                       cells=[dict(row=1,col=1,source="5")]))
        sid=wb.sheet("Sheet1")
        before=_snapshot_calc_tables(path)
        generation=wb.calculation_generation()
        wb.mutate(dict(action="validation_set",expected_state=wb.state(),operation_id=str(uuid.uuid4()),
                       type="whole",ranges=[[1,1,1,1]],operator="less_than",formula1="10"))
        assert before==_snapshot_calc_tables(path) and generation==wb.calculation_generation()
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE cells SET source='99' WHERE sheet_id=?",(sid,))
        db.commit()
    crash_phases(path,work,"validation")
    return {"direct_audit":True,"calculation_isolation":True,"sigkill_before_and_after_commit":True}


def crash_phases(path,work,mode):
    for phase in ("before","after"):
        op=str(uuid.uuid4())
        # In a disposable service intercept only the chosen edit, after the
        # receipt INSERT. A pre-commit failure must never yield a receipt.
        request_path = work / f"{op}.json"
        child=subprocess.run([sys.executable, "-c", """
import json, os, signal, sys, threading
from datahorizon.engine import Workbook
from datahorizon.service import Service
from datahorizon.client import Client

mutate = Workbook.mutate
def crash_on_receipt(self, request, **kwargs):
    if request.get("operation_id") != sys.argv[3]:
        return mutate(self, request, **kwargs)
    with open(sys.argv[4], "w") as saved:
        json.dump(request, saved)
    written = False
    def trace(sql):
        nonlocal written
        if sql.startswith("INSERT INTO operations") and sys.argv[3] in sql:
            written = True
        if written and sql == "COMMIT" and sys.argv[2] == "before":
            os.kill(os.getpid(), signal.SIGKILL)
    self.db.set_trace_callback(trace)
    result = mutate(self, request, **kwargs)
    assert written and sys.argv[2] == "after" and result["outcome"] == "committed"
    os.kill(os.getpid(), signal.SIGKILL)

Workbook.mutate = crash_on_receipt
service = Service()
threading.Thread(target=service.serve_forever, daemon=True).start()
client = Client(f"http://127.0.0.1:{service.server_port}", service.token)
book = client.open(sys.argv[1])
if sys.argv[5]=="format":
    book.set_conditional_format([[1,1,1,1]],"containsBlanks",style={"bold":True},operation_id=sys.argv[3])
else:
    book.apply("edit", operation_id=sys.argv[3], cells=[dict(row=1,col=1,source="7")])
""",str(path),phase,op,str(request_path),mode],timeout=30)
        assert child.returncode==-signal.SIGKILL
        _check_sqlite_integrity(path)
        with closing(Workbook(path)) as wb:
            if mode=="format":
                from datahorizon import conditional_formats as cf
                rules=cf.rules(wb.db,wb.sheet("Sheet1"))
                assert len(rules)==int(phase=="after")
                if rules:
                    assert rules[0]["style"]=={"bold":True}
            else:
                violations=v.audit_workbook(wb)["violations"]
            if phase=="before":
                if mode!="format": assert len(violations)==1 and violations[0]["display"]=="99"
                try:
                    wb.operation(op)
                except EngineError as e:
                    assert e.body["outcome"]=="unknown"
                else:
                    raise AssertionError("Unexpected receipt")
            else:
                receipt = wb.operation(op)
                assert (mode=="format" or not violations) and receipt["outcome"] == "committed"
                before_replay = wb.state()
                replay = wb.mutate(json.loads(request_path.read_text()))
                assert replay["state"] == receipt["state"] and wb.state() == before_replay


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--repeats",type=int,default=3)
    parser.add_argument("--write-evidence",type=Path)
    args=parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    results=dict(platform=platform.platform(), python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                 cpus=os.cpu_count(), cache="fresh service per catalog sample, OS caches retained")
    with tempfile.TemporaryDirectory() as tmp:
        for test in (catalog,streaming,structure,recovery):
            results[test.__name__]=test(Path(tmp),args.repeats) if test==catalog else test(Path(tmp))
            print(test.__name__,results[test.__name__],flush=True)
    if args.write_evidence:
        args.write_evidence.write_text(json.dumps(results,indent=2)+"\n")
    for sample in results["catalog"]["samples"]:
        assert sample["seconds"]["open"]<=5 and sample["seconds"]["viewport"]<=0.15
    for sample in results["catalog"]["samples"]+[results["streaming"],results["structure"]]:
        assert sample["peak_mib"] is None or sample["peak_mib"]<=256
    times=results["streaming"]["seconds"]
    assert times["edit"]<=.1 and times["export"]+times["import"]<=300
    assert max(t for k,t in times.items() if k.startswith("audit"))<=2
    assert max(results["streaming"]["audit_sizes"])<=4*1024*1024
