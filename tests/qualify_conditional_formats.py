# SPDX-License-Identifier: GPL-3.0-only
"""Reproducible v16 service measurements on temporary workbooks."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import platform
import sqlite3
from statistics import median
import tempfile
import threading
import uuid

from datahorizon import conditional_formats as cf
from datahorizon.client import APIError
from datahorizon.engine import Workbook, EngineError, encoded
from qualify_validations import fixture, finish, crash_phases
from qualify_attachments import _check_sqlite_integrity, _start_service


def catalog(work, repeats):
    path = work/"catalog.dhwb"
    with closing(Workbook(path,create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        wb.ensure_v16()
        left = cf.MAX_BOOK
        for i in range(255):
            sid = wb.sheet("Sheet1") if i==0 else str(uuid.uuid4())
            if i:
                wb.db.execute("INSERT INTO sheets VALUES(?,?,?)",(sid,f"Sheet{i+1}",i))
            count = cf.MAX_RULES if i==0 else left//(255-i)
            items = [cf.rule(dict(type="containsBlanks",ranges=[[r,1,r,16]],style={"bold":True}))
                     for r in range(1,count+1)]
            wb.db.execute("INSERT INTO dh_objects VALUES(?,?,?,?)",(cf.NAMESPACE,cf.ID,sid,encoded({"rules":items})))
            left -= count
        assert not left
        wb.db.commit()
    samples = []
    for i in range(repeats):
        svc = _start_service(work/f"catalog{i}","catalog")
        sample = {}
        try:
            with svc.measure("open"):
                book = svc.client.open(path)
            with svc.measure("viewport"):
                cells = book.read(preview=True)["cells"]
            assert len(cells)==512 and all(c["effective_style"]["bold"] for c in cells)
            for sheet in ("Sheet1","Sheet255"):
                try:
                    book.set_conditional_format([[2000,1,2000,1]],"dataBar",sheet=sheet)
                except APIError as exc:
                    assert exc.body["code"]=="LIMIT",exc.body
                else:
                    raise AssertionError("Exceeded rule count")
            book.close()
        finally:
            finish(svc,sample)
        samples.append(sample)
    return samples


def scales(work, rows, sparse=False, transfer=False):
    label = f"scale-{rows}-{'sparse' if sparse else 'dense'}"
    path = work/(label+".dhwb")
    with closing(Workbook(path,create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        sid = wb.sheet("Sheet1")
        cf.store(wb,sid,[cf.rule(dict(type="colorScale",ranges=[[1,1,rows,1]]))])
        wb.db.executemany("INSERT INTO cells VALUES(?,?,1,?,'number','{}')",
                          ((sid,r,str(r)) for r in range(1,rows+1) if not sparse or r==1 or r%100==0))
        wb.db.commit()
    svc = _start_service(work/label,label)
    result = {"rows":rows,"sparse":sparse}
    try:
        book = svc.client.open(path)
        for mode in ("cold","warm"):
            with svc.measure(mode):
                cell = book.read(preview=True)["cells"][0]
            result[mode] = cell.get("conditional_format",{}).get("reason") or cell["effective_style"]["background"]
        with svc.measure("edit"):
            book.apply("edit",cells=[dict(row=rows,col=1,source=str(-rows))])
        current = book.read(preview=True)["cells"][0]
        result["after_edit"] = current.get("conditional_format",{}).get("reason") or current["effective_style"]["background"]
        if transfer:
            dest = work/"large.xlsx"
            with svc.measure("export"):
                assert not book.export_spreadsheet_file(dest)["report_entries"]
            with svc.measure("import"):
                summary = svc.client.prepare_spreadsheet_file(dest,mode="formulas",local=True)
                assert not summary["report_entries"]
                restored = svc.client.open(work/"returned.dhwb",create=True)
                restored.import_staged(summary)
            assert restored.conditional_formats()["rules"][0]["ranges"] == [[1,1,rows,1]]
            restored.close()
        book.close()
    finally:
        finish(svc,result)
    return result


def stress(work, case):
    """Measure the exact supported overlap, distinct-key and area boundaries."""
    path = work/(case+".dhwb")
    with closing(Workbook(path,create=True)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        sid = wb.sheet("Sheet1")
        if case=="overlap":
            rules = [cf.rule(dict(type="containsBlanks",ranges=[[1,1,32,16]],style={"bold":True}))
                     for _ in range(32)]
        elif case=="distinct":
            wb.db.executemany("INSERT INTO cells VALUES(?,?,1,?,'text','{}')",
                              ((sid,n,"key"+str(n)) for n in range(1,10001)))
            rules = [cf.rule(dict(type="uniqueValues",ranges=[[1,1,10000,1]],style={"bold":True}))]
        else:
            rules = [cf.rule(dict(type="containsBlanks",ranges=[[i,1,i,16] for i in range(1,513,2)],style={"bold":True}))]
        cf.store(wb,sid,rules)
        wb.db.commit()
    svc = _start_service(work/case,case)
    result = {"case":case,"rules":len(rules),"areas":len(rules[0]["ranges"])}
    try:
        book = svc.client.open(path)
        for mode in ("cold","warm"):
            with svc.measure(mode):
                cells = book.read(preview=True)["cells"]
            assert len(cells)=={"distinct":32,"overlap":512,"disjoint":256}[case]
            assert all(cell.get("effective_style",{}).get("bold") for cell in cells), (case,cells[-1])
        book.close()
    finally:
        finish(svc,result)
    return result


def structure(work,rows=50000):
    path = work/"structure.dhwb"
    fixture(path,rows,20)
    with closing(Workbook(path)) as wb:
        wb.db.execute("BEGIN IMMEDIATE")
        cf.store(wb,wb.sheet("Sheet1"),[
            cf.rule(dict(type="dataBar",ranges=[[1,1,1048576,1]])),
            cf.rule(dict(type="expression",ranges=[[10,6,20,6]],formula1="=F10>E10",style={"bold":True}))])
        cf.store(wb,wb.sheet("Lists"),[cf.rule(dict(type="expression",ranges=[[1,1,2,1]],
                                                    formula1="=Sheet1!$F$10>0",style={"italic":True}))])
        wb.db.commit()
    svc = _start_service(work/"struct","structure")
    result = {"cells":rows*20}
    try:
        book = svc.client.open(path)
        for action,r,c in [("rows_insert",12,6),("rows_delete",10,6),("columns_insert",10,8),("columns_delete",10,6)]:
            with svc.measure(action):
                book.apply(action,"Sheet1",start=5,count=2,confirm_large_structure=True)
            whole,interior = book.conditional_formats("Sheet1")["rules"]
            assert whole["ranges"]==[[1,1,1048576,1]]
            assert interior["ranges"]==[[r,c,r+10,c]] and interior["anchor"]==[r,c]
            col="F" if c==6 else "H"
            assert interior["formula1"]==f"={col}{r}>{chr(ord(col)-1)}{r}"
            assert book.conditional_formats("Lists")["rules"][0]["formula1"]==f"=Sheet1!${col}${r}>0"
        book.close()
    finally:
        finish(svc,result)
    with closing(Workbook(path)) as wb:
        target = wb.sheet("Sheet1")
        before = wb.state(),cf.rules(wb.db,target)
        event = threading.Event()
        try:
            wb.mutate(dict(action="rows_insert",sheet="Sheet1",start=1,count=2,expected_state=wb.state(),
                           operation_id=str(uuid.uuid4())),cancel_event=event,
                      large_structure_progress=lambda phase: event.set() if phase=="updating_metadata" else None)
        except EngineError as exc:
            assert exc.body["code"]=="CANCELLED"
        else:
            raise AssertionError("Cancelled structure change committed")
        assert (wb.state(),cf.rules(wb.db,target))==before
        result["cancelled_structure_rolled_back"] = True
    _check_sqlite_integrity(path)
    return result


def recovery(work):
    path=work/"recover.dhwb"
    with closing(Workbook(path,create=True)):
        pass
    crash_phases(path,work,"format")
    return {"before_and_after_commit":True,"receipt_replay":True}


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--repeats",type=int,default=3)
    parser.add_argument("--write-evidence",type=Path,required=True)
    args=parser.parse_args()
    if args.repeats<1:
        parser.error("Use positive repeats")
    results=dict(platform=platform.platform(),python=platform.python_version(),sqlite=sqlite3.sqlite_version,
                 cache="OS caches retained, new service for each sample")
    def record(name, data):
        results[name]=data
        print(name,data,flush=True)
        args.write_evidence.write_text(json.dumps(results,indent=2)+"\n")
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        record("catalog",catalog(root,args.repeats))
        record("catalog_summary",{field:{stat:fn(s["seconds"][field] for s in results["catalog"])
                                  for stat,fn in (("median",median),("max",max))}
                                  for field in ("open","viewport")})
        record("stress",[stress(root,name) for name in ("overlap","distinct","disjoint")])
        record("scales",[scales(root,n,sparse,n==100000 and not sparse)
                         for n in (1000,10000,100000) for sparse in (False,True)])
        record("structure",structure(root))
        record("recovery",recovery(root))
    for sample in results["catalog"] + results["stress"] + results["scales"] + [results["structure"]]:
        assert sample["peak_mib"] is not None and sample["peak_mib"]<=256, sample
        times=sample["seconds"]
        assert times.get("open",0)<=5 and times.get("edit",0)<=.1
        assert max(times.get(k,0) for k in ("cold","warm","viewport"))<=.15
        assert times.get("export",0)+times.get("import",0)<=300
    for sample in results["scales"]:
        if sample["rows"]<=10000:
            assert sample["cold"]==sample["warm"]=="#ffffff",sample
            assert sample["after_edit"].startswith("#") and sample["after_edit"]!="#ffffff",sample
        else:
            assert sample["cold"]==sample["warm"]==sample["after_edit"]=="scan_limit"
