# SPDX-License-Identifier: GPL-3.0-only
import base64
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from datahorizon import validations, ods_stream, xlsx_stream
from datahorizon.engine import Workbook, EngineError
from datahorizon.conversion_report import ConversionReport
from datahorizon.interchange import xlsx_preview, xlsx_export
from datahorizon.ods import ods_preview, ods_export
from test_attachments_interchange import _apply_preview_workbook, _stage_and_apply, _op, b64

FORMATS = {"xlsx": (xlsx_preview, xlsx_export, xlsx_stream), "ods": (ods_preview, ods_export, ods_stream)}
CORPUS = Path(__file__).parent / "fixtures" / "corpus"


class ValidationInterchange(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def book(self):
        book = Workbook(self.tmp / f"{uuid.uuid4()}.dhwb", create=True)
        self.addCleanup(book.close)
        return book

    def load(self, path, streaming, mode="formulas"):
        book = self.book()
        fmt = path.suffix[1:]
        if streaming:
            result, _ = _stage_and_apply(book, path, fmt, self.tmp, mode=mode)
        else:
            result = FORMATS[fmt][0]({"scope":"workbook", "file_base64":b64(path.read_bytes()), "mode":mode})
            _apply_preview_workbook(book, result)
        self.assertEqual(result["report_entries"], [])
        return book

    def export(self, book, fmt, streaming, converted=False):
        expected = ["converted"] if converted else []
        out = self.tmp / f"{uuid.uuid4()}.{fmt}"
        if streaming:
            report = ConversionReport()
            with book.stream_workbook() as source:
                FORMATS[fmt][2].write_workbook(out, source, report, lambda *_: None)
            self.assertEqual([e["severity"] for e in report.entries()], expected)
        else:
            result = FORMATS[fmt][1](book.read_workbook(), {"scope":"workbook","mode":"formulas"})
            out.write_bytes(base64.b64decode(result["file_base64"]))
            self.assertEqual([e["severity"] for e in result["report_entries"]], expected)
        return out

    def test_corpus_roundtrip(self):
        for fmt in FORMATS:
            for streaming in (False, True):
                with self.subTest(fmt=fmt, stream=streaming):
                    book = self.load(CORPUS / ("data-validation." + fmt), streaming)
                    rules = validations.list_rules(book)["rules"]
                    self.assertEqual(len(rules), 2 if fmt == "xlsx" else 1)
                    out = self.export(book, fmt, streaming)
                    with zipfile.ZipFile(out) as archive:
                        xml = ET.fromstring(archive.read("content.xml" if fmt == "ods" else "xl/worksheets/sheet1.xml"))
                        self.assertEqual(len(xml.findall(".//{*}" + ("dataValidation" if fmt == "xlsx" else "content-validation"))), len(rules))
                    for wb in (book, self.load(out, not streaming)):
                        if fmt == "xlsx":
                            self.assertEqual([v["display"] for v in validations.list_choices(wb,"Validation",2,1)["choices"]],
                                             ["Open","Closed","Pending"])
                            count = validations.list_rules(wb, row=2, col=2)["rules"][0]
                            self.assertFalse(count["show_error_message"])
                            self.assertEqual(count["prompt_title"], "Count")
                        i = 2 if fmt == "xlsx" else 1
                        for n in ("0","100"):
                            _op(wb,"edit",sheet="Validation",cells=[dict(row=i,col=i,source=n)])
                        with self.assertRaises(EngineError) as caught:
                            _op(wb,"edit",sheet="Validation",cells=[dict(row=i,col=i,source="101")])
                        self.assertEqual(caught.exception.body["code"], "VALIDATION_FAILED")

    def test_blank_spans_and_all_rule_types(self):
        src = self.book()
        for i, (kind, opts) in enumerate([
            ("any", dict(prompt="Check this", show_input_message=True)),
            ("whole", dict(operator="not_between",formula1="2",formula2="4")),
            ("decimal", dict(operator="greater_than_or_equal",formula1="0.25")),
            ("text_length", dict(operator="less_than",formula1="8")),
            ("date", dict(operator="greater_than",formula1="2025-01-01")),
            ("time", dict(operator="equal",formula1="12:00:00")),
            ("list", dict(formula1='"A,B"',show_dropdown=False)),
            ("custom",dict(formula1="=A2>0")),
        ],1):
            _op(src,"validation_set",type=kind,ranges=[[2,i,1048576,i]],show_error_message=False,
                error="hidden",error_style="warning",**opts)
        for fmt in FORMATS:
            for stream in (True,False):
                with self.subTest(fmt=fmt,stream=stream):
                    out = self.export(src,fmt,stream)
                    with zipfile.ZipFile(out) as z:
                        self.assertLess(sum(info.file_size for info in z.infolist()),100000)
                    book = self.load(out, not stream)
                    rules = validations.list_rules(book)["rules"]
                    self.assertEqual(len(rules),8)
                    self.assertEqual(rules[0]["prompt"],"Check this")
                    self.assertFalse(rules[6]["show_dropdown"])
                    for i, rule in enumerate(rules,1):
                        self.assertEqual(rule["ranges"],[[2,i,1048576,i]])
                        self.assertEqual(rule["error"],"hidden")
                        self.assertFalse(rule["show_error_message"])
                        self.assertEqual(rule["error_style"],"warning")

    def test_cross_sheet_extension_large_container(self):
        src = self.book()
        _op(src,"sheet_add",name="Lists")
        _op(src,"edit",sheet="Lists",cells=[dict(row=1,col=1,source="One")])
        _op(src,"validation_set",type="list",ranges=[[3,1,6,1]],formula1="=Lists!$A$1:$A$2")
        raw = self.export(src,"xlsx",True)
        path = self.tmp / "padded.xlsx"
        with zipfile.ZipFile(raw) as source, zipfile.ZipFile(path,"w") as target:
            for part in source.namelist():
                data = source.read(part)
                if part=="xl/worksheets/sheet1.xml":
                    self.assertIn(b"xm:sqref",data)
                    data = data.replace(b"<x14:dataValidation ", (b"<x14:dataValidation />"*51000) + b"<x14:dataValidation ")
                target.writestr(part,data)
        wb = self.book()
        summary,_ = _stage_and_apply(wb,path,"xlsx",self.tmp)
        self.assertEqual(validations.list_choices(wb,"Sheet1",4,1)["choices"][0]["display"],"One")
        self.assertTrue(any(e["severity"]=="omitted" for e in summary["report_entries"]))

    def test_selection_omissions(self):
        wb = self.book()
        _op(wb,"validation_set",type="any",ranges=[[1,1,5,1],[1,3,5,3]])
        _op(wb,"validation_set",type="any",ranges=[[1,4,5,4]])
        _op(wb,"edit",cells=[dict(row=1,col=1,source="x")])
        for fmt,(preview,export,_) in FORMATS.items():
            for fresh in (True,False):
                snap = wb.read("Sheet1",dict(r1=1,c1=1,r2=5,c2=3),native=True,require_current=fresh)
                result = export(snap,{"scope":"selection","mode":"formulas"})
                self.assertEqual([e["count"] for e in result["report_entries"] if e["detail"]=="data_validation"],[1])
            result = preview({"file_base64":b64((CORPUS/("data-validation."+fmt)).read_bytes()),"scope":"selection"})
            self.assertTrue(any(e["detail"]=="data_validation" for e in result["report_entries"]))

    def test_clipped_copy_to_a1_and_hidden_error_message(self):
        wb = self.book()
        _op(wb,"validation_set",ranges=[[5,2,6,2]],anchor=[1,1],type="custom",formula1="=A1>0",
            error="Hidden",show_error_message=False)
        copied = wb.read("Sheet1",dict(r1=5,c1=2,r2=6,c2=2),include_merges=True)["clipboard_validations"]
        args = dict(origin_row=5,origin_col=2,row=1,col=1,clipboard_validations=copied,
                    rows=[[{"source":"1","input_kind":"number"}]]*2)
        _op(wb,"paste",**args)
        rule = validations.list_rules(wb,row=1,col=1)["rules"][0]
        self.assertEqual((rule["ranges"],rule["anchor"],rule["formula1"]),([[1,1,2,1]],[1,1],"=A1>0"))
        with self.assertRaises(EngineError) as err:
            _op(wb,"edit",cells=[dict(row=2,col=1,source="-1")])
        self.assertNotIn("Hidden",err.exception.body["message"])
        self.assertFalse(err.exception.body["validation_errors"][0]["show_error_message"])
        with self.assertRaises(EngineError):
            _op(wb,"paste",**args,validations=[])
        with self.assertRaises(EngineError):
            _op(self.book(),"paste",**args)

    def test_generated_fixtures(self):
        for stream in (False, True):
            for name in ("validation-expressions.xlsx", "validation-spans.ods"):
                with self.subTest(stream=stream, name=name):
                    src = self.load(CORPUS / name, stream)
                    fmt = name.split(".")[-1]
                    wb = self.load(self.export(src, fmt, stream), not stream)
                    rules = validations.list_rules(wb, sheet="Validation")["rules"]
                    if fmt == "xlsx":
                        self.assertEqual(rules[0]["ranges"], [[2,2,5,2], [7,2,7,2]])
                        self.assertFalse(rules[0]["allow_blank"])
                        self.assertEqual(rules[1]["formula1"], "2025-01-01")
                        self.assertEqual(rules[2]["formula1"], "0.5")
                        self.assertEqual([c["display"] for c in validations.list_choices(
                            wb, "Validation", 2, 5)["choices"]], ["Open", "Closed"])
                    else:
                        self.assertEqual(rules[0]["prompt"], "Enter a count")
                        self.assertEqual(rules[2]["ranges"], [[1,3,5000,4]])
                        _op(wb, "edit", sheet="Validation", cells=[dict(row=2,col=1,source="10")])
                    with self.assertRaises(EngineError) as err:
                        _op(wb, "edit", sheet="Validation", cells=[dict(row=2,col=2,source="5")])
                    self.assertEqual(err.exception.body["code"], "VALIDATION_FAILED")
                    _op(wb, "edit", sheet="Validation", cells=[dict(row=2,col=2,source="11")])

    def test_carved_anchor(self):
        src = self.book()
        _op(src, "validation_set", ranges=[[2,2,5,2]], type="custom", formula1="=B2>$A2")
        _op(src, "validation_delete", r1=2,c1=2,r2=2,c2=2)
        _op(src, "edit", cells=[dict(row=2,col=1,source="1"),dict(row=3,col=1,source="10")])
        for fmt in FORMATS:
            for stream in (True, False):
                with self.subTest(fmt=fmt, stream=stream):
                    out = self.export(src, fmt, stream, converted=fmt=="xlsx")
                    wb = self.load(out, not stream)
                    _op(wb, "edit", cells=[dict(row=2,col=2,source="-1")])
                    with self.assertRaises(EngineError):
                        _op(wb, "edit", cells=[dict(row=3,col=2,source="5")])
                    _op(wb, "edit", cells=[dict(row=3,col=2,source="11")])

    def test_imported_names_keep_their_own_bindings(self):
        src = self.book()
        _op(src,"sheet_rename",sheet="Sheet1",name="Incoming")
        _op(src,"edit",sheet="Incoming",cells=[dict(row=1,col=1,source="New")])
        _op(src,"name_save",name="StatusList",reference="Incoming!$A$1")
        _op(src,"validation_set",sheet="Incoming",type="list",formula1="=StatusList",ranges=[[1,2,2,2]])
        _op(src,"sheet_add", name="Scoped")
        _op(src,"edit", sheet="Scoped", cells=[dict(row=1,col=1,source="Local")])
        _op(src,"name_save", name="StatusList", reference="Scoped!$A$1", scope_sheet="Scoped")
        _op(src,"validation_set",sheet="Scoped",type="list",formula1="=StatusList",ranges=[[1,2,2,2]])
        for stream in (False,True):
            path = self.export(src, "xlsx", stream)
            wb = self.book()
            _op(wb,"edit",cells=[dict(row=1,col=1,source="Old")])
            _op(wb,"name_save",name="StatusList",reference="Sheet1!$A$1")
            from unittest.mock import patch
            preview = xlsx_preview({"scope":"workbook","file_base64":b64(path.read_bytes())})
            before = wb.state()
            with patch("datahorizon.names.MAX_NAMES", 2), self.assertRaises(EngineError) as err:
                _apply_preview_workbook(wb,preview,target="add_sheets")
            self.assertEqual(err.exception.body["code"],"LIMIT")
            self.assertEqual(wb.state(),before)
            self.assertEqual(wb.db.execute("SELECT COUNT(*) FROM sheets").fetchone()[0],1)
            if stream:
                _stage_and_apply(wb, path, "xlsx", self.tmp, target="add_sheets")
            else:
                _apply_preview_workbook(wb,preview,target="add_sheets")
            self.assertEqual(validations.list_choices(wb,"Scoped",1,2)["choices"][0]["display"],"Local")
            self.assertEqual(validations.list_choices(wb,"Incoming",1,2)["choices"][0]["display"],"New")

    def test_selection_hook_rollback_and_warning(self):
        from test_attachments_interchange import _apply_preview_selection
        handler = self.tmp / "handler.py"
        handler.write_text("def on_change(context, changes):\n    context.set('Sheet1!C1', 999)\n")
        wb = Workbook(self.tmp / "hook.dhwb",create=True,handler=handler)
        self.addCleanup(wb.close)
        source = self.book()
        _op(source,"edit",cells=[dict(row=1,col=i,source=str(i)) for i in (1,2)])
        preview = ods_preview({"file_base64":b64(self.export(source,"ods",False).read_bytes()),"scope":"selection"})
        rule = dict(ranges=[[1,3,1,3]],type="whole",operator="less_than",formula1="100")
        _op(wb,"validation_set",**rule)
        before = wb.state()
        with self.assertRaises(EngineError) as err:
            _apply_preview_selection(wb,preview)
        self.assertEqual(err.exception.body["validation_errors"][0]["col"],3)
        self.assertEqual(wb.state(),before)
        self.assertFalse(wb.read("Sheet1",dict(r1=1,c1=1,r2=1,c2=3))["cells"])
        _op(wb,"validation_set",error_style="warning",**rule)
        committed = _apply_preview_selection(wb,preview)
        self.assertEqual(committed["validation_warning_count"],1)
        self.assertEqual(len(wb.read("Sheet1",dict(r1=1,c1=1,r2=1,c2=3))["cells"]),3)

    def test_ods_covered_cell_keeps_its_rule(self):
        src = self.book()
        _op(src, "merge_cells",r1=1,c1=1,r2=1,c2=4,confirm_discard=True)
        _op(src, "validation_set",ranges=[[1,2,1,3]],type="any",prompt="Covered")
        for stream in (True, False):
            wb = self.load(self.export(src,"ods",stream),not stream)
            self.assertEqual(validations.list_rules(wb)["rules"][0]["ranges"],[[1,2,1,3]])

    def test_large_rules_require_streaming_snapshot(self):
        from qualify_validations import rule, store
        wb = self.book()
        wb.db.execute("BEGIN IMMEDIATE")
        wb.ensure_v15()
        for i in range(10):
            sid = wb.sheet("Sheet1") if not i else str(uuid.uuid4())
            if i:
                wb.db.execute("INSERT INTO sheets VALUES(?,?,?)",(sid,f"Sheet{i+1}",i))
            store(wb.db, sid, [rule([r,1,r,1], "any", prompt="a"*990) for r in range(1,331)])
        wb.db.commit()
        with self.assertRaises(EngineError) as err:
            wb.read_workbook()
        self.assertEqual(err.exception.body["code"],"READ_LIMIT")
        out = self.export(wb, "xlsx", True)
        self.assertEqual(len(validations.list_rules(self.load(out, True),sheet="Sheet10")["rules"]),330)

    def test_batch_receipt_replay(self):
        wb = self.book()
        _op(wb, "validation_set", ranges=[[1,1,110,1]], type="whole", operator="equal",
            formula1="1", error_style="warning")
        cmd = dict(action="edit", expected_state=wb.state(), operation_id=str(uuid.uuid4()),
                   cells=[dict(row=r,col=1,source="2") for r in range(1,111)])
        receipt = wb.mutate(cmd)
        self.assertEqual(receipt["validation_warning_count"],110)
        self.assertEqual(len(receipt["validation_warnings"]),100)
        self.assertEqual(wb.mutate(cmd)["state"],receipt["state"])
        _op(wb,"undo")
        self.assertFalse(wb.read("Sheet1",dict(r1=1,c1=1,r2=110,c2=1))["cells"])

    def test_stage_rejects_rule_only_tampering_and_previous_version(self):
        import json
        import sqlite3
        from contextlib import closing
        from datahorizon.import_stage import ImportStage, open_readonly
        from datahorizon.engine import STAGE_PATH

        path = self.tmp / "review.sqlite"
        path.touch()
        with ImportStage(path) as stage:
            report = xlsx_stream.read_workbook(CORPUS / "data-validation.xlsx", {}, stage, lambda *_: None)
            summary = stage.finish(report, {"format":"xlsx","mode":"formulas"})
        with open_readonly(path) as reader:
            self.assertTrue(reader.has_v15_features())
        wb = self.book()
        before = wb.state()
        with closing(sqlite3.connect(path)) as db:
            payload = json.loads(db.execute("SELECT payload FROM sheet_geometry WHERE sheet=0").fetchone()[0])
            payload["data_validations"][1]["formula2"] = "105"
            db.execute("UPDATE sheet_geometry SET payload=? WHERE sheet=0", (json.dumps(payload),))
            db.commit()
            with self.assertRaises(EngineError) as err:
                _op(wb, "workbook_import", target="replace_empty", stage_id=summary["stage_id"],
                    stage_digest=summary["stage_digest"], **{STAGE_PATH:str(path)})
            self.assertEqual((err.exception.status,err.exception.body["code"]), (409,"STALE_PLAN"))
            self.assertEqual(wb.state(), before)
            self.assertEqual(wb.info()["format_version"], 9)
            db.execute("UPDATE meta SET payload=?", (json.dumps({"version":6,"summary":summary}),))
            db.commit()
            with self.assertRaises(EngineError) as err:
                open_readonly(path)
            self.assertEqual(err.exception.body["code"],"STALE_PLAN")
            self.assertIn("prepare", err.exception.body["message"])

    def test_1904_dates_and_duplicate_extension(self):
        import io
        from xlsx_builder import workbook_bytes
        xml = ('<dataValidations count="2">'
               '<dataValidation type="date" operator="equal" sqref="A1"><formula1>0</formula1></dataValidation>'
               '<dataValidation type="list" sqref="C2"><formula1>"One,Two"</formula1></dataValidation>'
               '</dataValidations><extLst xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main" '
               'xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main"><ext uri="validation">'
               '<x14:dataValidations count="2">'
               '<x14:dataValidation type="list"><x14:formula1><xm:f>"One,Two"</xm:f></x14:formula1>'
               '<xm:sqref>C2</xm:sqref></x14:dataValidation>'
               '<x14:dataValidation type="list"><x14:formula1><xm:f>"Three,Four"</xm:f></x14:formula1>'
               '<xm:sqref>C2</xm:sqref></x14:dataValidation>'
               '</x14:dataValidations></ext></extLst>')
        path = self.tmp / "epoch.xlsx"
        data = workbook_bytes({"Data":""}, sheet_after={"Data":xml})
        with zipfile.ZipFile(io.BytesIO(data)) as zin, zipfile.ZipFile(path,"w") as zout:
            for name in zin.namelist():
                content = zin.read(name)
                if name == "xl/workbook.xml":
                    content = content.replace(b"<sheets>",b'<workbookPr date1904="1"/><sheets>')
                zout.writestr(name,content)
        for stream in (True,False):
            wb = self.load(path,stream)
            rules = validations.list_rules(wb)["rules"]
            self.assertEqual(len(rules),3)
            self.assertEqual(rules[0]["formula1"],"1904-01-01")
            self.assertEqual(validations.list_choices(wb,"Data",2,3)["choices"][0]["display"],"Three")

    def test_origin_and_destination_are_distinct(self):
        wb = self.book()
        _op(wb,"sheet_add",name="Second")
        _op(wb,"validation_set",ranges=[[2,2,3,2]],type="whole",operator="between",
            formula1="=A2",formula2="=$A$1+100",allow_blank=True)
        copied = wb.read("Sheet1",dict(r1=2,c1=2,r2=3,c2=2),include_merges=True)["clipboard_validations"]
        args = dict(sheet="Second",origin_row=2,origin_col=2,rows=[[{"source":""}],[{"source":""}]],
                    clipboard_validations=copied)
        before = wb.state()
        with self.assertRaises(EngineError):
            _op(wb,"paste",row=1,col=1,**args)
        self.assertEqual(wb.state(),before)
        _op(wb,"paste",row=4,col=4,**args)
        rule = validations.list_rules(wb,sheet="Second")["rules"][0]
        self.assertEqual((rule["anchor"],rule["formula1"],rule["formula2"]),([4,4],"=C4","=$A$1+100"))
        _op(wb,"undo")
        self.assertFalse(validations.list_rules(wb,sheet="Second")["rules"])
        _op(wb,"redo")
        self.assertEqual(validations.list_rules(wb,sheet="Second")["rules"][0]["id"],rule["id"])

    def test_corrupt_reviewed_rules_are_atomic(self):
        import copy
        preview = xlsx_preview({"scope":"workbook","file_base64":b64((CORPUS/"data-validation.xlsx").read_bytes())})
        for field, bad in (("formula1","invalid number"),("formula2","3"*8193),("ranges",[[1,2,0,1]])):
            wb = self.book()
            before = wb.state()
            broken = copy.deepcopy(preview)
            broken["workbook_sheets"][0]["geometry"]["data_validations"][1][field] = bad
            with self.assertRaises(EngineError):
                _apply_preview_workbook(wb,broken)
            self.assertEqual(wb.state(), before)
            self.assertEqual(wb.info()["format_version"],9)
        sheet = copy.deepcopy(preview["workbook_sheets"][0])
        sheet["name"] = "Second"
        preview["workbook_sheets"].append(sheet)
        with self.assertRaises(EngineError) as err:
            _apply_preview_workbook(wb,preview)
        self.assertIn("Duplicate validation",err.exception.body["message"])
        self.assertEqual(wb.state(),before)
        self.assertEqual(wb.db.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_operator_matrix_and_modes(self):
        src = self.book()
        for i, op in enumerate(sorted(validations.OPERATORS), 1):
            args = dict(operator=op, formula1="=$A2")
            if op in validations.BINARY_OPERATORS:
                args["formula2"] = "=B$1"
            _op(src, "validation_set", type="decimal", ranges=[[2,i,6,i]], **args)
        for fmt in FORMATS:
            path = self.export(src, fmt, False)
            for mode in ("formulas","mixed","values"):
                for stream in (False,True):
                    wb = self.load(path,stream,mode)
                    rules = validations.list_rules(wb)["rules"]
                    self.assertEqual([r["operator"] for r in rules],sorted(validations.OPERATORS))
                    for r in rules:
                        self.assertEqual(r["formula1"],"=$A2")
                        self.assertEqual(r["formula2"],"=B$1" if r["operator"] in validations.BINARY_OPERATORS else None)
                    original = self.load(CORPUS/("data-validation."+fmt), stream, mode)
                    self.assertEqual(len(validations.list_rules(original)["rules"]),2 if fmt=="xlsx" else 1)

    def test_ods_repeated_blanks_and_quoted_list_items(self):
        from ods_builder import workbook_bytes
        from test_ods_degrade import feature_content
        definitions = ('<table:content-validations><table:content-validation table:name="options" '
                       'table:condition="of:cell-content-is-in-list(&quot;Smith, Alice&quot;;&quot;Jones, Bob&quot;)"/>'
                       '</table:content-validations>')
        table = ('<table:table table:name="Data"><table:table-row><table:table-cell/></table:table-row>'
                 '<table:table-row table:number-rows-repeated="1048576">'
                 '<table:table-cell table:content-validation-name="options"/>'
                 '</table:table-row></table:table>')
        path = self.tmp/"clipped.ods"
        path.write_bytes(workbook_bytes({},content=feature_content(table,before=definitions)))
        for stream in (False,True):
            wb = self.book()
            if stream:
                result,_ = _stage_and_apply(wb,path,"ods",self.tmp)
            else:
                result = ods_preview({"scope":"workbook","file_base64":b64(path.read_bytes())})
                _apply_preview_workbook(wb,result)
            self.assertEqual([e["severity"] for e in result["report_entries"]
                              if e["category"]=="sheet.data_validation"],["approximated"])
            self.assertEqual(validations.list_rules(wb)["rules"][0]["ranges"],[[2,1,1048576,1]])
            for subject in (wb, self.load(self.export(wb,"ods",stream),not stream)):
                self.assertEqual([choice["display"] for choice in validations.list_choices(
                    subject,"Data",2,1)["choices"]],["Smith, Alice","Jones, Bob"])

    def test_import_rollback_after_install_and_hook_veto(self):
        import threading
        from unittest.mock import patch
        from test_stage_import import IMPORT_HOOK
        preview = xlsx_preview({"scope":"workbook","file_base64":b64((CORPUS/"data-validation.xlsx").read_bytes())})
        sheets = preview["workbook_sheets"]
        for cancel in (False,True):
            wb = self.book()
            if not cancel:
                wb.handler = str(IMPORT_HOOK)
            sheets[0]["name"] = "Incoming" if cancel else "Veto"
            request = dict(action="workbook_import",target="add_sheets",sheets=sheets,
                           operation_id=str(uuid.uuid4()), expected_state=wb.state())
            event = threading.Event()
            store = validations._store_sheet_rules
            def installed(*args, **kwargs):
                result = store(*args, **kwargs)
                if cancel:
                    event.set()
                return result
            with patch.object(validations,"_store_sheet_rules",side_effect=installed) as save:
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
            self.assertEqual(wb.operation(request["operation_id"])["outcome"],"rolled_back")
            if not cancel:
                sheets[0]["name"] = "Accepted"
                result = _apply_preview_workbook(wb,preview,target="add_sheets")
                self.assertEqual(result["outcome"],"committed")
                self.assertEqual(len(validations.list_rules(wb,sheet="Accepted")["rules"]),2)

    def test_ods_bounds_hidden_messages_and_covered_cells(self):
        from ods_builder import workbook_bytes
        from test_ods_degrade import feature_content
        from datahorizon.ods_validations import arguments
        self.assertEqual(list(arguments('MAX(1;2),"A,B"', ",;")), ['MAX(1;2)', '"A,B"'])
        definitions = ('<table:content-validations><table:content-validation table:name="range" '
                       'table:condition="of:cell-content-is-between(0,100)">'
                       '<table:help-message><text:p>Hint</text:p></table:help-message>'
                       '<table:error-message><text:p>Alert</text:p></table:error-message>'
                       '</table:content-validation><table:content-validation table:name="length" '
                       'table:condition="of:cell-content-text-length-is-not-between(1,3)"/>'
                       '</table:content-validations>')
        table = ('<table:table table:name="Data"><table:table-row>'
                 '<table:table-cell table:content-validation-name="range"/>'
                 '<table:table-cell table:content-validation-name="length"/>'
                 '<table:table-cell table:number-columns-repeated="16382"/>'
                 '<table:covered-table-cell table:style-name="blank"/>'
                 '</table:table-row></table:table>')
        path = self.tmp/"bounds.ods"
        path.write_bytes(workbook_bytes({},content=feature_content(table,before=definitions)))
        for stream in (False,True):
            wb = self.load(path,stream)
            a,b = validations.list_rules(wb)["rules"]
            self.assertEqual((a["formula1"],a["formula2"]),("0","100"))
            self.assertEqual((a["prompt"],a["error"]),("Hint","Alert"))
            self.assertFalse(a["show_input_message"])
            self.assertFalse(a["show_error_message"])
            self.assertEqual((b["type"],b["operator"]),("text_length","not_between"))
            with zipfile.ZipFile(self.export(wb,"ods",stream)) as out:
                xml = out.read("content.xml")
                self.assertIn(b"cell-content-is-between(0,100)",xml)
                self.assertIn(b"cell-content-text-length-is-not-between(1,3)",xml)

    def test_calc_zero_placeholder_preserves_real_zero_bounds(self):
        from datahorizon.xlsx_validations import X14, XM
        from xlsx_builder import workbook_bytes
        xml = ('<dataValidations count="5">'
               '<dataValidation type="none" sqref="A1" prompt="Check"><formula2>0</formula2></dataValidation>'
               '<dataValidation type="custom" sqref="B1"><formula1>B1&gt;0</formula1><formula2>0</formula2></dataValidation>'
               '<dataValidation type="whole" operator="greaterThan" sqref="C1"><formula1>0</formula1>'
               '<formula2> 0 </formula2></dataValidation>'
               '<dataValidation type="whole" sqref="D1"><formula1>-2</formula1><formula2>0</formula2></dataValidation>'
               '<dataValidation type="decimal" operator="notBetween" sqref="E1"><formula1>-1</formula1>'
               '<formula2>0</formula2></dataValidation></dataValidations>'
               f'<extLst xmlns:x14="{X14}" xmlns:xm="{XM}"><ext uri="validation">'
               '<x14:dataValidations count="1"><x14:dataValidation type="textLength" operator="lessThan">'
               '<x14:formula1><xm:f>8</xm:f></x14:formula1><x14:formula2><xm:f>0</xm:f></x14:formula2>'
               '<xm:sqref>F1</xm:sqref></x14:dataValidation></x14:dataValidations></ext></extLst>')
        path = self.tmp / "calc-zero.xlsx"
        path.write_bytes(workbook_bytes({"Data": ""}, sheet_after={"Data": xml}))
        for stream in (False, True):
            book = self.load(path, stream)
            rules = validations.list_rules(book)["rules"]
            self.assertEqual([(r["type"], r["operator"], r["formula1"], r["formula2"]) for r in rules], [
                ("any", None, None, None), ("custom", None, "=B1>0", None),
                ("whole", "greater_than", "0", None), ("whole", "between", "-2", "0"),
                ("decimal", "not_between", "-1", "0"),
                ("text_length", "less_than", "8", None),
            ])
            with self.assertRaises(EngineError) as caught:
                _op(book, "edit", sheet="Data", cells=[dict(row=1, col=3, source="0")])
            self.assertEqual(caught.exception.body["code"], "VALIDATION_FAILED")

        bad = workbook_bytes({"Data": ""}, sheet_after={"Data": xml.replace("> 0 <", ">1<")})
        preview = xlsx_preview(dict(scope="workbook", file_base64=b64(bad)))
        entry, = preview["report_entries"]
        self.assertEqual((entry["category"], entry["severity"], entry["count"]),
                         ("sheet.data_validation", "omitted", 1))

    def test_xlsx_list_literals_and_expressions(self):
        from xlsx_builder import workbook_bytes
        xml = ('<dataValidations count="2">'
               '<dataValidation type="list" sqref="A1"><formula1>"A"&amp;","&amp;"B"</formula1></dataValidation>'
               '<dataValidation type="list" sqref="B1"><formula1>"A""A,B"</formula1></dataValidation>'
               '</dataValidations>')
        path = self.tmp/"lists.xlsx"
        path.write_bytes(workbook_bytes({"Data":""},sheet_after={"Data":xml}))
        for stream in (False,True):
            wb = self.load(path,stream)
            for subject in (wb,self.load(self.export(wb,"xlsx",stream),not stream)):
                a,b = validations.list_rules(subject)["rules"]
                self.assertEqual(a["formula1"],'="A"&","&"B"')
                self.assertEqual(b["formula1"],'"A""A,B"')

    def test_xlsx_unchanged_operands_after_carving(self):
        wb = self.book()
        for col, args in enumerate((dict(type="any"),dict(type="list",formula1='"A,B"'),
                                    dict(type="whole",operator="between",formula1="0",formula2="100"),
                                    dict(type="custom",formula1="=$A$1>0")),1):
            _op(wb,"validation_set",ranges=[[1,col,3,col]],**args)
        _op(wb,"validation_delete",r1=1,c1=1,r2=1,c2=4)
        for stream in (False,True):
            imported = self.load(self.export(wb,"xlsx",stream),not stream)
            self.assertEqual(len(validations.list_rules(imported)["rules"]),4)

    def test_validation_name_conflicts_rollback(self):
        from xlsx_builder import workbook_bytes
        for omitted in (True,False):
            name = "" if omitted else "Data!$A$1"
            names = f'<definedNames><definedName name="MyLimit">{name}</definedName></definedNames>'
            formula = "MyLimit" if omitted else "MyLimit" + " "*(validations.MAX_FORMULA_CHARS-10) + ">0"
            xml = ('<dataValidations count="1"><dataValidation type="custom" sqref="B1">'
                   f'<formula1>{formula}</formula1></dataValidation></dataValidations>')
            path = self.tmp/"limit.xlsx"
            path.write_bytes(workbook_bytes({"Data":""},sheet_after={"Data":xml},workbook_after_sheets=names))
            for stream in (False,True):
                wb = self.book()
                _op(wb,"name_save",name="MyLimit",reference="Sheet1!$A$1")
                before = wb.state()
                with self.subTest(stream=stream,omitted=omitted), self.assertRaises(EngineError) as err:
                    if stream:
                        _stage_and_apply(wb,path,"xlsx",self.tmp,target="add_sheets")
                    else:
                        preview = xlsx_preview({"scope":"workbook","file_base64":b64(path.read_bytes())})
                        _apply_preview_workbook(wb,preview,target="add_sheets")
                self.assertEqual(err.exception.body["code"],"INVALID_VALIDATION" if omitted else "LIMIT")
                self.assertEqual(wb.state(),before)
                self.assertEqual(wb.db.execute("SELECT COUNT(*) FROM sheets").fetchone()[0],1)
