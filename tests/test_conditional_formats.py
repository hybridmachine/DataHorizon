# SPDX-License-Identifier: GPL-3.0-only
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from datetime import date

from datahorizon import conditional_formats as cf, conditional_display as display
from datahorizon.engine import Workbook, EngineError, encoded
from test_attachments_interchange import _op


class ConditionalEngine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"rules.dhwb"
        self.book = Workbook(self.path,create=True)
        self.addCleanup(self.book.close)

    def op(self, action, **params):
        return _op(self.book,action,sheet="Sheet1",**params)

    def add(self, kind, ranges=None, **opts):
        receipt = self.op("conditional_format_set",type=kind,ranges=ranges or [[1,1,3,1]],**opts)
        return receipt["conditional_format"]

    def read(self, row=1, col=1, **opts):
        return self.book.read("Sheet1",dict(r1=row,r2=row,c1=col,c2=col,**opts))["cells"][0]

    def rules(self):
        return cf.rules(self.book.db,self.book.sheet("Sheet1"))

    def test_overlaps_stop_history_and_storage(self):
        self.op("edit",cells=[dict(row=1,col=1,source="2",style={"italic":True})])
        first = self.add("cellIs",operator="greaterThan",formula1="1",style={"text_color":"#ff0000"})
        second = self.add("expression",formula1="=$A1=2",style={"bold":True,"text_color":"#0000ff"})
        self.assertEqual(self.book.info()["format_version"],16)
        cell = self.read()
        self.assertEqual(cell["style"],{"italic":True})
        self.assertEqual(cell["effective_style"],{"italic":True,"bold":True,"text_color":"#ff0000"})
        self.op("conditional_format_set",**dict(first,stop_if_true=True))
        self.assertNotIn("bold",self.read()["effective_style"])
        self.op("conditional_format_reorder",ids=[second["id"],first["id"]])
        self.assertEqual(self.read()["effective_style"]["text_color"],"#0000ff")
        self.op("undo")
        self.assertTrue(self.rules()[0]["stop_if_true"])
        self.op("redo")
        self.assertEqual(self.rules()[0]["id"],second["id"])
        before = self.book.state()
        with self.assertRaises(EngineError):
            self.op("conditional_format_reorder",ids=[first["id"],first["id"]])
        self.assertEqual(self.book.state(),before)
        with closing(Workbook(self.path)) as reopened:
            self.assertEqual(cf.rules(reopened.db,reopened.sheet("Sheet1")),self.rules())

    def test_scale_offscreen_and_external_refresh(self):
        self.op("edit",cells=[dict(row=i,col=1,source=str(i)) for i in (1,2,3)])
        self.add("colorScale")
        old = self.read(2)["effective_style"]
        self.assertEqual(old["background"],"#b1debd")
        self.op("edit",cells=[dict(row=3,col=1,source="2")])
        self.assertEqual(self.read(2)["effective_style"]["background"],"#63be7b")
        self.op("undo")
        self.assertEqual(self.read(2)["effective_style"],old)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE cells SET source='2' WHERE row=3")
            db.commit()
        self.assertEqual(self.read(2)["effective_style"]["background"],"#63be7b")

    def test_sparse_limits_projection_and_merge(self):
        self.add("containsBlanks",[[1,4,50000,4]],style={"bold":True})
        page = self.book.read("Sheet1",dict(rows=[30,2],c1=4,c2=4,calculation="cached",preview=True))
        self.assertEqual([x["row"] for x in page["cells"]],[2,30])
        self.assertTrue(self.read(3,4)["effective_style"]["bold"])
        self.assertEqual(self.book.db.execute("SELECT count(*) FROM cells").fetchone()[0],0)
        self.add("top10",[[1,4,display.MAX_SCAN+1,4]],style={"italic":True})
        self.assertEqual(self.read(3,4)["conditional_format"]["reason"],"scan_limit")
        self.op("edit",cells=[dict(row=3,col=4,clear=True)])
        self.assertEqual(self.book.read("Sheet1",dict(r1=3,c1=4,r2=3,c2=4))["cells"],[])

    def test_structure_clipboard_and_fill(self):
        self.add("expression",[[2,3,5,3],[2,5,5,5]],formula1="=$A2>10",style={"bold":True})
        self.op("conditional_format_delete",r1=2,c1=3,r2=2,c2=3)
        self.op("rows_insert",start=3,count=1)
        self.op("edit",cells=[dict(row=4,col=1,source="12")])
        self.assertTrue(self.read(4,3)["effective_style"]["bold"])
        self.assertTrue(self.read(4,5)["effective_style"]["bold"])
        clip = self.book.read("Sheet1",dict(r1=4,c1=3,r2=4,c2=3),include_merges=True)
        self.op("paste",row=6,col=4,origin_row=4,origin_col=3,rows=[[{}]],mode="formats",
                clipboard_conditional_formats=clip["clipboard_conditional_formats"])
        self.assertEqual(self.rules()[-1]["formula1"],"=$A6>10")
        self.op("fill",r1=6,c1=4,r2=8,c2=4,mode="down")
        self.assertEqual(self.rules()[-1]["ranges"],[[6,4,8,4]])
        self.op("rows_delete",start=6,count=1)
        self.assertEqual(self.rules()[-1]["formula1"],"=$A6>10")

    def test_all_types(self):
        today = date(2026,12,13)
        cases = {"expression":(1,dict(formula1="=TRUE")), "cellIs":(1,dict(operator="between",formula1="1",formula2="2")),
                 "containsBlanks":(None,{}),"notContainsBlanks":("x",{}),"containsErrors":(cf.FormulaError("#REF!"),{}),
                 "notContainsErrors":(2,{}),"timePeriod":(cf.v.Temporal(str(today),"date"),dict(period="today")),
                 "containsText":("ab",dict(text="A")),"beginsWith":("abc",dict(text="a")),
                 "endsWith":("abc",dict(text="C")),"notContainsText":("xy",dict(text="a")),
                 "uniqueValues":(1,{}),"duplicateValues":(2,{}),"top10":(3,dict(rank=1)),
                 "aboveAverage":(3,{}),"colorScale":(2,dict(colors=["#ff0000","#ffcc00","#00ff00"])),
                 "dataBar":(-1,{}),"iconSet":(2,{})}
        self.assertEqual(set(cases),cf.TYPES)
        for kind,(value,extra) in cases.items():
            with self.subTest(kind=kind):
                rule=cf.rule(dict(type=kind,ranges=[[1,1,4,1]],**extra))
                stats=display.aggregate(rule,[-1,1,2,2,3],{display.key(1):1,display.key(2):2}) if kind in cf.AGGREGATE else None
                patch=display.evaluate(rule,value,stats,lambda k:1 if k=="formula1" else 2,today)
                self.assertIsNotNone(patch)
                if kind=="dataBar":
                    self.assertLess(patch["data_bar"]["end"],patch["data_bar"]["zero"])
                if kind=="colorScale":
                    self.assertEqual(patch["background"],"#ffcc00")

    def test_randomized_ranks_and_duplicate_union(self):
        rng=random.Random(731)
        values=[rng.randrange(50) for _ in range(60)]
        self.op("edit",cells=[dict(row=i,col=1,source=str(n)) for i,n in enumerate(values,1)])
        self.add("duplicateValues",[[1,1,40,1],[20,1,60,1]],style={"bold":True})
        self.add("top10",[[1,1,60,1]],rank=12,percent=True,style={"italic":True})
        for i,n in enumerate(values,1):
            style=self.read(i).get("effective_style",{})
            self.assertEqual(bool(style.get("bold")),values.count(n)>1)
            self.assertEqual(bool(style.get("italic")),n>=sorted(values)[-8])

    def test_invalid_external_metadata(self):
        self.add("containsErrors",style={"bold":True})
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE dh_objects SET payload=? WHERE namespace=?",(encoded({"rules":[{}]}),cf.NAMESPACE))
            db.commit()
        with self.assertRaises(EngineError):
            self.book.refresh()
        with self.assertRaises(EngineError):
            Workbook(self.path)

    def test_sheet_and_table_lifecycle(self):
        self.op("edit",cells=[dict(row=1,col=1,source="Score"),dict(row=2,col=1,source="11")])
        self.op("sheet_table_save",name="Scores",r1=1,c1=1,r2=2,c2=1,header_row=True,columns=[dict(name="Score")])
        self.add("expression",[[2,3,2,3]],formula1="=SUM(Scores[Score])>10",style={"bold":True})
        self.add("expression",[[2,4,2,4]],formula1="=Sheet1!A2>10",style={"italic":True})
        self.assertTrue(self.read(2,3)["effective_style"]["bold"])
        self.op("sheet_duplicate",name="Copy")
        copies = cf.rules(self.book.db,self.book.sheet("Copy"))
        self.assertFalse({r["id"] for r in copies} & {r["id"] for r in self.rules()})
        self.assertIn("Copy",copies[1]["formula1"])
        self.assertNotEqual(copies[0]["formula1"],self.rules()[0]["formula1"])
        self.add("expression",[[2,5,2,5]],formula1="=Copy!A2>10",style={"bold":True})
        _op(self.book,"sheet_rename",sheet="Copy",name="Other")
        self.assertIn("Other",self.rules()[-1]["formula1"])
        _op(self.book,"sheet_delete",sheet="Other")
        self.assertIn("#REF!",self.rules()[-1]["formula1"])

    def test_overlap_limit_and_sparse_transitions(self):
        self.add("containsBlanks",style={"italic":True})
        self.op("edit",cells=[dict(row=2,col=1,source="text")])
        self.assertFalse(self.read(2).get("effective_style",{}).get("italic"))
        self.op("edit",cells=[dict(row=2,col=1,clear_input=True)])
        self.assertTrue(self.read(2)["effective_style"]["italic"])
        for i in range(display.MAX_OVERLAP-1):
            self.add("containsBlanks",[[1,1,1,1]],style={"bold":True})
        self.assertTrue(self.read()["effective_style"]["bold"])
        last = self.add("containsBlanks",[[1,1,1,1]],style={"bold":True})
        cell = self.read()
        self.assertEqual(cell["conditional_format"],
                         dict(reason="overlap_limit",status="not_evaluated",rule_id=last["id"]))
        self.assertFalse(cell.get("effective_style",{}).get("italic"))
        self.assertTrue(self.read(2)["effective_style"]["italic"])

    def test_paste_preservation_and_clear(self):
        self.add("dataBar")
        old = self.rules()
        for mode in ("values","formats","all"):
            self.op("paste",row=1,col=1,origin_row=3,origin_col=1,mode=mode,
                    rows=[[dict(source="4",value=4,input_kind="number",kind="number",style={})]])
            self.assertEqual(self.rules(),old)
        self.op("paste",row=2,col=1,origin_row=1,origin_col=1,mode="formats",
                rows=[[{}]],clipboard_conditional_formats=[])
        self.assertEqual(self.rules()[0]["ranges"],[[1,1,1,1],[3,1,3,1]])
        self.op("undo")
        self.assertEqual(self.rules(),old)

    def test_numeric_boundaries(self):
        r = cf.rule(dict(type="iconSet",ranges=[[1,1,3,1]]))
        self.assertEqual(display.visual(r,33,[0,33,67])["icon"]["index"],1)
        self.assertEqual(display.visual(r,67,[0,33,67])["icon"]["index"],2)
        self.assertEqual(display.fraction(5,5,5),0.5)
        self.assertIsNone(display.aggregate(r,[],{}))
        self.assertNotEqual(display.key(True),display.key(1))
        self.assertNotEqual(display.key("1"),display.key(1))
        self.assertEqual(display.key("Red"),display.key("RED"))
        self.assertTrue(display.period_match("lastWeek",date(2026,12,12),date(2026,12,13)))

    def test_style_precedence_and_merged_blanks(self):
        self.op("sheet_styles_set",axis="column",ranges=[[1,2]],style={"italic":True})
        self.op("sheet_styles_set",axis="row",ranges=[[1,1]],style={"bold":True})
        self.op("edit",cells=[dict(row=1,col=1,source="2",style={"bold":True})])
        self.add("cellIs",operator="equal",formula1="2",
                 style={"bold":False,"text_color":"#123456","format":"custom","number_format":"[Red]0.00"})
        cell = self.read()
        self.assertTrue(cell["style"]["bold"])
        self.assertFalse(cell["effective_style"].get("bold"))
        self.assertEqual(cell["effective_style"]["text_color"],"#123456")
        self.assertEqual(cell["display"],"2.00")
        self.op("merge_cells",r1=4,c1=1,r2=4,c2=2)
        self.op("comment_add",row=4,col=1,text="Empty input")
        self.add("containsBlanks",[[4,1,4,2]],style={"background":"#443322"})
        cells = self.book.read("Sheet1",dict(r1=4,c1=1,r2=4,c2=2))["cells"]
        styled = [c for c in cells if "background" in c.get("effective_style",{})]
        self.assertEqual([c["col"] for c in styled],[1])
        self.assertEqual(sum(c["col"]==1 for c in cells),1)
        self.op("sheet_styles_set",axis="row",ranges=[[4,4]],style={},replace_style=True)
        self.assertEqual(len(self.rules()),1)

    def test_name_spill_and_required_current(self):
        self.op("edit",cells=[dict(row=1,col=1,source="=SEQUENCE(3)"),dict(row=1,col=2,source="2")])
        _op(self.book,"name_save",name="Cutoff",reference="Sheet1!$B$1")
        self.add("expression",formula1="=A1>Cutoff",style={"bold":True})
        self.add("colorScale")
        request = dict(r1=1,c1=1,r2=3,c2=1)
        for required in (False,True):
            page = self.book.read("Sheet1",request,require_current=required)["cells"]
            self.assertEqual([c["value"] for c in page],[1,2,3])
            self.assertEqual([c["effective_style"]["background"] for c in page],["#ffffff","#b1debd","#63be7b"])
            self.assertEqual([c["row"] for c in page if c["effective_style"].get("bold")],[3])
        self.op("edit",cells=[dict(row=1,col=2,source="1")])
        self.assertTrue(self.read(2)["effective_style"]["bold"])

    def test_cancelled_scan_does_not_publish_partial_results(self):
        import threading
        from unittest.mock import patch
        from datahorizon.calculation_wait import StoredValueReader
        event = threading.Event()
        self.op("edit",cells=[dict(row=i,col=1,source=str(i)) for i in range(1,101)])
        self.add("colorScale",[[1,1,100,1]])
        original = StoredValueReader.cell
        def stop(reader,sid,r,c):
            if r==45:
                event.set()
            return original(reader,sid,r,c)
        with patch.object(StoredValueReader,"cell",stop), self.assertRaises(EngineError) as caught:
            self.book.read("Sheet1",dict(r1=1,r2=1,c1=1,c2=1),cancel_event=event)
        self.assertEqual(caught.exception.body["code"],"CANCELLED")
        self.assertFalse(self.book._format_stats)
        self.assertEqual(self.read(100)["effective_style"]["background"],"#63be7b")

    def test_capacity_rejections_are_atomic(self):
        from uuid import uuid4
        first = self.add("containsBlanks",style={"bold":True})
        _op(self.book,"sheet_add",name="Other")
        state = self.book.state()
        with self.assertRaises(EngineError):
            _op(self.book,"conditional_format_set",sheet="Other",**first)
        with self.assertRaises(EngineError):
            self.add("containsErrors",[[i,2,i,2] for i in range(1,515,2)])
        with self.assertRaises(EngineError):
            self.add("expression",formula1="="+"A"*8192)
        items = [cf.rule(dict(type="expression",id=str(uuid4()),formula1="="+"A"*8191,ranges=[[1,1,1,1]])) for _ in range(64)]
        with self.assertRaises(EngineError) as err:
            cf.store(self.book,self.book.sheet("Sheet1"),items)
        self.assertEqual(err.exception.body["code"],"LIMIT")
        self.assertEqual(self.book.state(),state)
        self.assertEqual(self.rules(),[first])

    def test_session_midnight_and_external_edit_during_scan(self):
        from datetime import datetime
        from unittest.mock import patch
        from datahorizon.calculation_wait import StoredValueReader
        clock = [datetime(2026,12,13,23,59)]
        self.book.close()
        # A WAL writer can commit while the original read snapshot remains pinned.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
        self.book = Workbook(self.path,clock_source=lambda:clock[0])
        self.addCleanup(self.book.close)
        self.op("edit",cells=[dict(row=1,col=2,source="2026-12-14T00:00:00",kind="datetime"),
                              *[dict(row=i,col=1,source=str(i)) for i in range(1,4)]])
        self.add("timePeriod",[[1,2,1,2]],period="today",style={"bold":True})
        self.add("colorScale")
        self.assertFalse(self.read(1,2).get("effective_style",{}).get("bold"))
        clock[0] = datetime(2026,12,14)
        self.book.session.advance_clock()
        self.assertTrue(self.read(1,2)["effective_style"]["bold"])
        original = StoredValueReader.cell
        def change(reader,sid,row,col):
            if row==2:
                with closing(sqlite3.connect(self.path,timeout=0.2)) as db:
                    db.execute("UPDATE cells SET source='2' WHERE row=3 AND col=1")
                    db.commit()
            return original(reader,sid,row,col)
        with patch.object(StoredValueReader,"cell",change):
            self.assertEqual(self.read(2)["effective_style"]["background"],"#b1debd")
        self.assertEqual(self.read(2)["effective_style"]["background"],"#63be7b")

    def test_move_and_fill_variants(self):
        rule = self.add("expression",[[1,1,10,1]],formula1="=A1>B1",style={"bold":True})
        self.op("move",r1=5,c1=1,r2=6,c2=1,row=1,col=3,cut_state=self.book.state())
        moved = next(r for r in self.rules() if r["id"]!=rule["id"])
        self.assertEqual((moved["formula1"],moved["anchor"],moved["ranges"]),("=C1>D1",[1,3],[[1,3,2,3]]))
        self.op("undo")
        self.assertEqual(self.rules(),[rule])
        self.op("edit",cells=[dict(row=1,col=1,source="1"),dict(row=2,col=1,source="2")])
        for mode in ("copy","right","series"):
            with self.subTest(mode=mode):
                self.op("fill",mode=mode,r1=1,c1=1,r2=1,c2=4)
                self.assertTrue(any(cf.intersect(b,[1,4,1,4]) for b in self.rules()[0]["ranges"]))
                self.op("undo")
                self.assertEqual(self.rules(),[rule])

    def test_hook_rejects_paste_without_leaking_rules(self):
        first = self.add("containsBlanks",style={"bold":True})
        self.book.handler = str(Path(__file__).parent/"fixtures"/"validation_hook.py")
        before = self.book.state()
        with self.assertRaises(EngineError) as err:
            self.op("paste",row=1,col=1,origin_row=1,origin_col=1,mode="all",
                    rows=[[dict(source="-2",kind="number",input_kind="number",style={})]],
                    clipboard_conditional_formats=[])
        self.assertEqual(err.exception.body["code"],"HOOK_FAILED")
        self.assertEqual(self.book.state(),before)
        self.assertEqual(self.rules(),[first])
        self.assertTrue(self.read()["effective_style"]["bold"])

    def test_insert_at_start_of_whole_axis(self):
        self.op("edit",cells=[dict(row=1,col=1,source="10"),dict(row=2,col=1,source="-5")])
        self.add("expression",[[1,1,cf.MAX_ROWS,1]],formula1="=A1>0",style={"bold":True})
        self.op("rows_insert",start=1,count=2)
        rule, = self.rules()
        self.assertEqual((rule["anchor"],rule["formula1"]),([1,1],"=A1>0"))
        self.assertTrue(self.read(3)["effective_style"]["bold"])
        self.assertFalse(self.read(4).get("effective_style",{}).get("bold"))
        self.add("cellIs",[[1,1,1,cf.MAX_COLS]],operator="between",
                 formula1="=A1+$A$1",formula2="=A$2+$A3",style={"italic":True})
        self.op("columns_insert",start=1,count=2)
        rule = self.rules()[1]
        self.assertEqual(rule["ranges"],[[1,1,1,cf.MAX_COLS]])
        self.assertEqual((rule["anchor"],rule["formula1"],rule["formula2"]),
                         ([1,1],"=A1+$C$1","=A$2+$C3"))

    def test_cut_rule_anchor_rebases_survivors(self):
        self.op("edit",cells=[dict(row=i,col=1,source=v) for i,v in enumerate(("10","20","-5"),1)])
        original = self.add("expression",formula1="=A1>0",style={"bold":True})
        self.op("move",r1=1,c1=1,r2=1,c2=1,row=5,col=1,cut_state=self.book.state())
        survivor, moved = self.rules()
        self.assertEqual((survivor["anchor"],survivor["formula1"]),([2,1],"=A2>0"))
        self.assertEqual((moved["anchor"],moved["formula1"]),([5,1],"=A5>0"))
        self.assertTrue(self.read(2)["effective_style"]["bold"])
        self.assertFalse(self.read(3).get("effective_style",{}).get("bold"))
        self.assertTrue(self.read(5)["effective_style"]["bold"])
        self.op("undo")
        self.assertEqual(self.rules(),[original])

    def test_cut_mixed_references_follow_moved_cells_once(self):
        self.op("edit",cells=[dict(row=1,col=1,source="10"),dict(row=1,col=2,source="20")])
        self.add("expression",formula1="=A1>$B$1",style={"bold":True})
        self.add("expression",formula1="=A1+$B1+B$1+$B$1+C1+$C$1>0",style={"italic":True})
        # Whole columns exercise the reference scanner fallback. Relative
        # columns move with the rule, while the absolute cell follows the cut.
        self.add("expression",formula1="=SUM(A:A)>$B$1",style={"italic":True})
        self.add("expression",formula1="=SUM(A1:A4)>$B$1",style={"italic":True})
        self.op("move",r1=1,c1=1,r2=3,c2=2,row=5,col=4,cut_state=self.book.state())
        first, second, scanned, partial = self.rules()
        self.assertEqual(first["formula1"],"=D5>$E$5")
        self.assertEqual(second["formula1"],"=D5+$E5+E$5+$E$5+F5+$C$1>0")
        self.assertEqual(scanned["formula1"],"=SUM(D:D)>$E$5")
        self.assertEqual(partial["formula1"],"=SUM(D5:D8)>$E$5")
        self.assertFalse(self.read(5,4).get("effective_style",{}).get("bold"))

    def test_typed_comparisons_and_blank_operands(self):
        def matches(value, op, *operands):
            rule = {"type":"cellIs","operator":op,"style":{"bold":True}}
            return display.evaluate(rule,value,None,lambda k:operands[int(k[-1])-1],date.today()) is not None
        self.assertFalse(matches("none","equal",None))
        self.assertTrue(matches(0,"equal",None))
        self.assertTrue(matches(False,"equal",None))
        self.assertFalse(matches(True,"lessThan",0))
        self.assertTrue(matches("abc","between",10,False))
        self.assertFalse(matches(1,"notEqual",cf.FormulaError("#REF!")))
        self.assertFalse(matches(1,"notBetween",0,cf.FormulaError("#N/A")))
        self.op("edit",cells=[dict(row=1,col=1,source="none"),dict(row=2,col=1,source="1"),
                              dict(row=2,col=2,kind="error",source="#REF!")])
        self.add("cellIs",operator="equal",formula1="=B1",style={"italic":True})
        self.add("notContainsBlanks",style={"bold":True})
        for row in (1,2):
            cell=self.read(row)
            self.assertNotIn("conditional_format",cell)
            self.assertEqual(cell["effective_style"],{"bold":True})

    def test_invalid_date_serial_keeps_other_matches(self):
        self.op("edit",cells=[dict(row=i,col=1,source=str(v)) for i,v in enumerate((-1000000,2958466,10000000),1)])
        self.add("notContainsBlanks",style={"bold":True})
        self.add("timePeriod",period="today",style={"background":"#ffff00"},stop_if_true=True)
        self.add("notContainsErrors",style={"italic":True})
        for row in range(1,4):
            cell = self.read(row)
            self.assertNotIn("conditional_format",cell)
            self.assertEqual(cell["effective_style"],{"bold":True,"italic":True})

    def test_invalid_thresholds_consume_one_scan(self):
        from unittest.mock import patch
        self.op("edit",cells=[dict(row=1,col=1,source="50"),dict(row=1,col=2,source="5")])
        self.add("dataBar",[[1,1,500,1]],thresholds=[dict(type="num",value=100),dict(type="num",value=10)])
        self.add("colorScale",[[1,2,500,2]])
        with patch.object(display,"aggregate",wraps=display.aggregate) as aggregate:
            cells = self.book.read("Sheet1",dict(r1=1,c1=1,r2=32,c2=2))["cells"]
        self.assertEqual(aggregate.call_count,2)
        self.assertEqual([c["conditional_format"]["reason"] for c in cells if c["col"]==1],["threshold_order"]*32)
        self.assertIn("background",next(c for c in cells if c["col"]==2)["effective_style"])
        self.assertTrue(all("conditional_format" not in c for c in cells if c["col"]==2))
