# SPDX-License-Identifier: GPL-3.0-only
import unittest
import zipfile
from xml.etree import ElementTree as ET

import test_validations_interchange as transfer
from datahorizon import conditional_formats as cf
from test_attachments_interchange import _op


class ConditionalTransfers(unittest.TestCase):
    setUp = transfer.ValidationInterchange.setUp
    book = transfer.ValidationInterchange.book
    load = transfer.ValidationInterchange.load
    export = transfer.ValidationInterchange.export

    def verify(self, book):
        rules = cf.rules(book.db,book.sheet("Rules"))
        self.assertEqual([r["type"] for r in rules],["cellIs","colorScale"])
        cells = book.read("Rules",dict(r1=1,c1=1,r2=3,c2=2))["cells"]
        self.assertEqual(len(cells),6)
        self.assertEqual(cells[4]["effective_style"]["background"].lower(),"#ffc7ce")
        self.assertTrue(cells[4]["effective_style"]["bold"])
        self.assertEqual(cells[4]["effective_style"]["text_color"].lower(),"#9c0006")
        self.assertEqual(cells[5]["effective_style"]["background"],"#63be7b")
        self.assertFalse(any({"bold","background","text_color"} & c["style"].keys() for c in cells))

    def test_existing(self):
        for mode in ("formulas","values","mixed"):
            for streamed in (True,False):
                for fmt in ("xlsx","ods"):
                    self.verify(self.load(transfer.CORPUS/("conditional-formatting."+fmt),streamed,mode))

    def roundtrip(self,fmt):
        original = self.load(transfer.CORPUS/"conditional-formatting.xlsx",False)
        for writer in (False,True):
            path = self.export(original,fmt,writer)
            with zipfile.ZipFile(path) as package:
                root = ET.fromstring(package.read("content.xml" if fmt=="ods" else "xl/worksheets/sheet1.xml"))
                self.assertEqual(len(root.findall(".//{*}"+("conditional-format" if fmt=="ods" else "cfRule"))),2)
                if fmt=="xlsx":
                    styles = ET.fromstring(package.read("xl/styles.xml"))
                    self.assertEqual(len(styles.findall(".//{*}dxf")),1)
                else:
                    from datahorizon.ods import CALCEXT_NS, Y, q
                    styles = ET.fromstring(package.read("styles.xml"))
                    target = root.find(".//{*}condition").attrib[q(CALCEXT_NS, "apply-style-name")]
                    self.assertIn(target, [s.get(q(Y, "name")) for s in styles.findall("./{*}styles/{*}style")])
                    self.assertNotIn(target, [s.get(q(Y, "name")) for s in root.findall(".//{*}style")])
            for reader in (True,False):
                book = self.load(path,reader)
                self.verify(book)
                _op(book,"edit",sheet="Rules",cells=[dict(row=2,col=1,source="101"),dict(row=3,col=2,source="2")])
                cells = book.read("Rules",dict(r1=2,c1=1,r2=2,c2=2))["cells"]
                self.assertTrue(cells[0]["effective_style"]["bold"])
                self.assertEqual(cells[1]["effective_style"]["background"],"#63be7b")

    def test_xlsx(self):
        self.roundtrip("xlsx")

    def test_ods(self):
        self.roundtrip("ods")

    def test_openpyxl(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("Optional independent XLSX reader unavailable")
        book = self.load(transfer.CORPUS/"conditional-formatting.xlsx",False)
        for writer in (False,True):
            check = openpyxl.load_workbook(self.export(book,"xlsx",writer))
            try:
                formats = check["Rules"].conditional_formatting
                highlight, = formats["A1:A3"]
                scale, = formats["B1:B3"]
                self.assertEqual((highlight.type,highlight.priority,highlight.operator,highlight.formula),
                                 ("cellIs",1,"greaterThan",["100"]))
                self.assertTrue(highlight.dxf.font.bold)
                self.assertEqual(highlight.dxf.fill.bgColor.rgb[-6:],"FFC7CE")
                self.assertEqual([c.rgb[-6:] for c in scale.colorScale.color],["FFFFFF","63BE7B"])
            finally:
                check.close()

    def test_preserve_formula_and_order(self):
        book = self.book()
        _op(book,"conditional_format_set",sheet="Sheet1",ranges=[[2,3,5,3],[2,5,5,5]],
            type="expression",formula1="=$A2>10",style={"bold":True})
        _op(book,"conditional_format_set",sheet="Sheet1",ranges=[[2,3,5,3]],
            type="cellIs",operator="between",formula1="1",formula2="3",style={"italic":True})
        for fmt in ("xlsx","ods"):
            for streamed in (False,True):
                restored = self.load(self.export(book,fmt,streamed),not streamed)
                rules = cf.rules(restored.db,restored.sheet("Sheet1"))
                self.assertEqual([x["type"] for x in rules],["expression","cellIs"])
                _op(restored,"edit",sheet="Sheet1",cells=[dict(row=4,col=1,source="11"),dict(row=4,col=3,source="2")])
                cells = restored.read("Sheet1",dict(r1=4,r2=4,c1=3,c2=5))["cells"]
                self.assertEqual([x["col"] for x in cells],[3,5])
                self.assertTrue(all(c["effective_style"]["bold"] for c in cells))
                self.assertTrue(cells[0]["effective_style"]["italic"])

    def test_stage_rejects_changed_priority_and_v7(self):
        import json
        import sqlite3
        from contextlib import closing
        from datahorizon.import_stage import ImportStage, open_readonly
        from datahorizon.engine import STAGE_PATH, EngineError

        path = self.tmp/"review.sqlite"
        path.touch()
        with ImportStage(path) as stage:
            report = transfer.xlsx_stream.read_workbook(transfer.CORPUS/"conditional-formatting.xlsx",{},stage,lambda *_:None)
            summary = stage.finish(report,{"format":"xlsx","mode":"formulas"})
        wb = self.book()
        before = wb.state()
        with closing(sqlite3.connect(path)) as db:
            payload = json.loads(db.execute("SELECT payload FROM sheet_geometry WHERE sheet=0").fetchone()[0])
            payload["conditional_formats"].reverse()
            db.execute("UPDATE sheet_geometry SET payload=? WHERE sheet=0",(json.dumps(payload),))
            db.commit()
            with self.assertRaises(EngineError) as err:
                _op(wb,"workbook_import",target="replace_empty",stage_id=summary["stage_id"],
                    stage_digest=summary["stage_digest"],**{STAGE_PATH:str(path)})
            self.assertEqual(err.exception.body["code"],"STALE_PLAN")
            self.assertEqual(wb.state(),before)
            db.execute("UPDATE meta SET payload=?",(json.dumps({"version":7,"summary":summary}),))
            db.commit()
            with self.assertRaises(EngineError) as err:
                open_readonly(path)
            self.assertEqual(err.exception.body["code"],"STALE_PLAN")

    def test_add_sheets_and_selection(self):
        from test_attachments_interchange import _apply_preview_selection
        for fmt in ("xlsx","ods"):
            source = transfer.CORPUS/("conditional-formatting."+fmt)
            preview = transfer.FORMATS[fmt][0]
            for streaming in (True,False):
                book = self.book()
                if streaming:
                    transfer._stage_and_apply(book,source,fmt,self.tmp,target="add_sheets")
                else:
                    plan = preview(dict(scope="workbook",mode="values",file_base64=transfer.b64(source.read_bytes())))
                    transfer._apply_preview_workbook(book,plan,target="add_sheets")
                self.verify(book)
            book = self.book()
            _op(book,"conditional_format_set",sheet="Sheet1",ranges=[[1,1,3,1]],type="dataBar")
            old = cf.rules(book.db,book.sheet("Sheet1"))
            selection = preview(dict(scope="selection",mode="values",file_base64=transfer.b64(source.read_bytes())))
            self.assertIn("conditional_formatting",str(selection["report_entries"]))
            _apply_preview_selection(book,selection)
            self.assertEqual(cf.rules(book.db,book.sheet("Sheet1")),old)

    def test_import_rollback_after_install_and_hook_veto(self):
        import threading
        import uuid
        from datahorizon.engine import EngineError
        from unittest.mock import patch
        from test_stage_import import IMPORT_HOOK
        preview = transfer.xlsx_preview({"scope":"workbook","file_base64":transfer.b64((transfer.CORPUS/"conditional-formatting.xlsx").read_bytes())})
        sheets = preview["workbook_sheets"]
        for cancel in (False,True):
            wb = self.book()
            if not cancel:
                wb.handler = str(IMPORT_HOOK)
            sheets[0]["name"] = "Incoming" if cancel else "Veto"
            request = dict(action="workbook_import",target="add_sheets",sheets=sheets,
                           operation_id=str(uuid.uuid4()), expected_state=wb.state())
            event = threading.Event()
            store = cf.store
            def installed(*args, **kwargs):
                result = store(*args, **kwargs)
                if cancel:
                    event.set()
                return result
            with patch.object(cf,"store",side_effect=installed) as save:
                with self.assertRaises(EngineError) as err:
                    wb.mutate(request,cancel_event=event)
                save.assert_called_once()
            self.assertEqual(err.exception.body["code"], "CANCELLED" if cancel else "HOOK_FAILED")
            self.assertEqual(wb.state(),request["expected_state"])
            self.assertIsNone(wb.info()["undo"])
            self.assertEqual(wb.info()["format_version"],9)
            self.assertEqual(wb.db.execute("SELECT count(*) FROM cells").fetchone()[0],0)
            self.assertEqual(wb.db.execute("SELECT count(*) FROM sheets").fetchone()[0],1)
            self.assertEqual(wb.db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def all_xlsx_types(self):
        book = self.book()
        for n,kind in enumerate(sorted(cf.TYPES),1):
            fields = {}
            if kind=="expression":
                fields["formula1"]="=A1>1"
            elif kind=="cellIs":
                fields.update(operator="between",formula1="1",formula2="2")
            elif kind in cf.TEXT:
                fields["text"]='a*"~?'
            elif kind=="timePeriod":
                fields["period"]="nextWeek"
            elif kind=="top10":
                fields.update(rank=15,percent=True,bottom=True)
            elif kind=="aboveAverage":
                fields.update(above=False,equal_average=True)
            elif kind=="iconSet":
                fields.update(icon_set="4Arrows",reverse=True,show_value=False)
            elif kind=="dataBar":
                fields.update(color="#336699",show_value=False)
            elif kind=="colorScale":
                fields.update(colors=["#ff0000","#ffff00","#00ff00"])
            if kind not in cf.VISUAL:
                fields.update(style={"bold":False,"italic":True,"background":"#ffee00"},stop_if_true=True)
            _op(book,"conditional_format_set",sheet="Sheet1",type=kind,ranges=[[1,n,6,n]],**fields)
        return book

    def test_all_xlsx_rules_roundtrip(self):
        book = self.all_xlsx_types()
        def content(wb):
            return [{k:v for k,v in r.items() if k!="id"} for r in cf.rules(wb.db,wb.sheet("Sheet1"))]
        for writer in (True,False):
            path = self.export(book,"xlsx",writer)
            with zipfile.ZipFile(path) as archive:
                sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                styles = ET.fromstring(archive.read("xl/styles.xml"))
                self.assertEqual(len(styles.findall(".//{*}dxf")),1)
                self.assertTrue(sheet.find(".//{*}cfRule[@type='beginsWith']/{*}formula").text.startswith("LEFT("))
            for reader in (True,False):
                self.assertEqual(content(self.load(path,reader)),content(book))

    def test_x14_twin_conflict_uses_standard_and_reports(self):
        from datahorizon.xlsx_validations import X14
        fixture = transfer.CORPUS/"conditional-formatting.xlsx"
        path = self.tmp/"conflict.xlsx"
        ident = "{BB741014-F01D-4D6F-A817-74193F7C093E}"
        with zipfile.ZipFile(fixture) as src, zipfile.ZipFile(path,"w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name=="xl/worksheets/sheet1.xml":
                    root = ET.fromstring(data)
                    main = root.tag.split("}")[0]+"}"
                    standard = root.find(".//{*}cfRule")
                    link = ET.SubElement(ET.SubElement(standard,main+"extLst"),main+"ext",uri="rule")
                    ET.SubElement(link,"{"+X14+"}id").text = ident
                    ext = ET.SubElement(ET.SubElement(root,main+"extLst"),main+"ext",uri="extension")
                    groups = ET.SubElement(ext,"{"+X14+"}conditionalFormattings")
                    group = ET.SubElement(groups,"{"+X14+"}conditionalFormatting")
                    ET.SubElement(group,"{"+X14+"}cfRule",id=ident,type="dataBar")
                    ET.SubElement(group,"{http://schemas.microsoft.com/office/excel/2006/main}sqref").text = "Z1"
                    data = ET.tostring(root)
                dst.writestr(name,data)
        for reader in (True,False):
            book = self.book()
            if reader:
                result,_ = transfer._stage_and_apply(book,path,"xlsx",self.tmp)
            else:
                result = transfer.xlsx_preview(dict(scope="workbook",file_base64=transfer.b64(path.read_bytes())))
                transfer._apply_preview_workbook(book,result)
            self.verify(book)
            self.assertEqual([(e["severity"],e["count"]) for e in result["report_entries"]
                              if e["detail"]=="conditional_formatting"],[("approximated",1)])

    def test_ods_map_repeated_spans_with_extension(self):
        from datahorizon.ods import Y,T,q
        path = self.tmp/"maps.ods"
        with zipfile.ZipFile(transfer.CORPUS/"conditional-formatting.ods") as src, zipfile.ZipFile(path,"w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name=="content.xml":
                    root = ET.fromstring(data)
                    definitions = root.find(".//{*}automatic-styles")
                    style = ET.SubElement(definitions,q(Y,"style"),{q(Y,"name"):"Alert",q(Y,"family"):"table-cell"})
                    ET.SubElement(style,q(Y,"map"),{q(Y,"condition"):"of:cell-content()>100",q(Y,"apply-style-name"):"High"})
                    table = root.find(".//{*}table")
                    for row in table.findall(q(T,"table-row")):
                        row.find(q(T,"table-cell")).set(q(T,"style-name"),"Alert")
                    holes = ET.SubElement(definitions,q(Y,"style"),{q(Y,"name"):"Holes",q(Y,"family"):"table-cell"})
                    ET.SubElement(holes,q(Y,"map"),{q(Y,"condition"):"of:formula-is(1=1)",q(Y,"apply-style-name"):"High"})
                    row = ET.Element(q(T,"table-row"),{q(T,"number-rows-repeated"):"150"})
                    ET.SubElement(row,q(T,"table-cell"),{q(T,"style-name"):"Holes",q(T,"number-columns-repeated"):"10"})
                    table.insert(list(table).index(table.findall(q(T,"table-row"))[-1])+1,row)
                    data = ET.tostring(root)
                dst.writestr(name,data)
        for reader in (True,False):
            book = self.load(path,reader)
            rules = cf.rules(book.db,book.sheet("Rules"))
            self.assertEqual([r["type"] for r in rules],["cellIs","colorScale","expression"])
            self.assertEqual(rules[-1]["ranges"],[[4,1,153,10]])
            self.assertTrue(book.read("Rules",dict(r1=153,c1=10,r2=153,c2=10))["cells"][0]["effective_style"]["bold"])

    def test_selection_reports_each_rule_once(self):
        wb = self.book()
        _op(wb,"conditional_format_set",type="containsBlanks",ranges=[[1,1,5,1],[1,3,5,3]],style={"bold":True})
        _op(wb,"conditional_format_set",type="iconSet",ranges=[[1,4,5,4]])
        _op(wb,"edit",cells=[dict(row=1,col=1,source="x")])
        for _,export,_ in transfer.FORMATS.values():
            for required in (True,False):
                snap = wb.read("Sheet1",dict(r1=1,c1=1,r2=5,c2=3),native=True,require_current=required)
                self.assertEqual(len(snap["cells"]),1)
                result = export(snap,{"scope":"selection","mode":"formulas"})
                self.assertEqual([e["count"] for e in result["report_entries"]
                                  if e["detail"]=="conditional_formatting"],[1])
