# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
import uuid
from datahorizon.engine import Workbook,EngineError
from datahorizon.record_operations import review,copy,export,projected_formula
from datahorizon.interchange import xlsx_preview
from datahorizon.ods import ods_preview
from datahorizon.client import LocalService, APIError


class RecordOperationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.book=Workbook(Path(self.temp.name)/'records.dhwb',create=True)
        self.apply(cells=[dict(row=r,col=c,source=source) for r,c,source in ((1,1,'Label'),(1,2,'Value'),(2,1,'A'),(2,2,'2'),(3,1,'Hidden'),(3,2,'1'),(4,1,'B'),(4,2,'4'),(2,3,'=B2*2'),(4,3,'=$B$4*2'))])
        self.apply('list_declare',id='Records',spec=dict(r2=4,c2=3,header=True))
    def tearDown(self):self.book.close();self.temp.cleanup()
    def apply(self,action='edit',**args):return self.book.mutate(dict(action=action,operation_id=str(uuid.uuid4()),expected_state=self.book.state(),**args))
    def request(self,**args):return dict(id='Records',expected_state=self.book.state(),filters=[dict(col=2,op='>',value=1)],**args)

    def test_filtered_bulk_clear_retains_hidden_records_and_undoes_once(self):
        targets=review(self.book,self.request())['records'];ids=[item['id'] for item in targets]
        self.assertEqual([item['row'] for item in targets],[2,4])
        self.apply('list_edit',id='Records',record_ids=ids,columns=[2],mode='clear',clear_scope='contents')
        cells=self.book.read('Sheet1',dict(r1=2,r2=4,c1=2,c2=2))['cells'];self.assertEqual([(c['row'],c['value']) for c in cells],[(3,1)])
        self.apply('undo');self.assertEqual([c['value'] for c in self.book.read('Sheet1',dict(r1=2,r2=4,c1=2,c2=2))['cells']],[2,1,4])

    def test_formula_copy_paste_uses_each_original_source_coordinate(self):
        copied=copy(self.book,self.request(columns=[3]));self.assertEqual(copied['source_rows'],[2,4])
        self.apply('paste',row=6,col=3,rows=copied['rows'],record_projection=True)
        cells=self.book.read('Sheet1',dict(r1=6,r2=7,c1=3,c2=3))['cells'];self.assertEqual([c['source'] for c in cells],['=B6*2','=$B$4*2'])

    def test_filtered_fixed_array_records_copy_and_export_as_values(self):
        self.apply(cells=[dict(row=r, col=3, clear=True) for r in (2, 4)])
        self.apply("fixed_array_set", r1=2, r2=4, c1=3, c2=3, formula="=B2:B4*2")
        with self.assertRaises(EngineError) as error:
            copy(self.book, self.request(columns=[3], exclude_rows=[2]))
        self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_EXPORT")
        self.assertEqual(copy(self.book, self.request(columns=[1]))["source_rows"], [2, 4])
        with self.assertRaises(EngineError) as error:
            export(self.book, "xlsx", self.request(mode="formulas"))
        self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_EXPORT")
        preview = xlsx_preview(export(self.book, "xlsx", self.request(mode="values")))
        self.assertEqual([float(c["source"]) for c in preview["cells"] if c["col"] == 3], [4, 8])
        copied = copy(self.book, self.request(columns=[3], mode="values"))
        self.assertTrue(all(row[0]["fixed_array_member"] for row in copied["rows"]))
        self.assertEqual(copied["rows"][0][0]["source"], "")
        ids = [item["id"] for item in copied["records"]]
        args = dict(id="Records", record_ids=ids, columns=[1], rows=copied["rows"])
        with self.assertRaises(EngineError) as error:
            self.apply("list_edit", mode="all", **args)
        self.assertEqual(error.exception.body["code"], "FIXED_ARRAY_CONFLICT")
        self.apply("list_edit", mode="values", **args)
        cells = self.book.read("Sheet1", dict(rows=[2, 4], c1=1, c2=1))["cells"]
        self.assertEqual([c["value"] for c in cells], [4, 8])

    def test_projection_formula_export_remaps_referents_and_rejects_excluded_targets(self):
        result=export(self.book,'xlsx',self.request(mode='formulas'));preview=xlsx_preview(result);self.assertTrue(preview['can_import'],preview)
        formulas=[c['source'] for c in preview['cells'] if c['kind']=='formula'];self.assertEqual(formulas,['=B2*2','=$B$3*2'])
        self.apply(cells=[dict(row=2,col=3,source='=B3')])
        with self.assertRaises(EngineError):export(self.book,'xlsx',self.request(mode='formulas'))
        self.assertTrue(xlsx_preview(export(self.book,'xlsx',self.request(mode='values')))['can_import'])
        with self.assertRaises(EngineError):projected_formula('=SUM(A2:A4)','Sheet1',{2:1,4:2},{1:1})

    def test_projection_remaps_nested_references_including_postfix_arguments(self):
        for original, expected in (
            ("=LAMBDA(x,x+$B$4)(B4)", "=LAMBDA(x,x+$B$3)(B3)"),
            ("=SUM((B2,B4))", "=SUM((B2,B3))"),
            ("=SUM(B4:B4 B4:B4)", "=SUM(B3:B3 B3:B3)"),
        ):
            with self.subTest(original=original):
                self.apply(cells=[dict(row=2, col=3, source=original)])
                result = xlsx_preview(export(self.book, "xlsx", self.request(mode="formulas")))
                self.assertTrue(result["can_import"], result)
                self.assertEqual(next(c["source"] for c in result["cells"]
                                      if (c["row"], c["col"]) == (2, 3)), expected)

    def test_projection_never_retargets_hidden_references_to_next_visible_record(self):
        for original, value in (
            ("=LAMBDA(x,x*2)(B3)", 2),
            ("=LAMBDA(x,B3+x)(2)", 3),
            ("=SUM((B2,B3))", 3),
            ("=SUM(B3:B3 B3:B3)", 1),
            ('=INDIRECT("B3")', 1),
            ("=OFFSET(B2,1,0)", 1),
        ):
            self.apply(cells=[dict(row=2, col=3, source=original)])
            before = self.book.state()
            for fmt, preview in (("xlsx", xlsx_preview), ("ods", ods_preview)):
                with self.subTest(original=original, fmt=fmt):
                    with self.assertRaises(EngineError) as error:
                        export(self.book, fmt, self.request(mode="formulas"))
                    self.assertEqual(error.exception.body["code"], "UNSUPPORTED_FORMULA")
                    self.assertIn("choose values", str(error.exception))
                    result = preview(export(self.book, fmt, self.request(mode="values")))
                    self.assertTrue(result["can_import"], result)
                    self.assertEqual(float(next(c["source"] for c in result["cells"]
                                                if (c["row"], c["col"]) == (2, 3))), value)
                    self.assertEqual(before, self.book.state())

    def test_projection_distinguishes_dynamic_targets_from_lexical_bindings(self):
        def project(source):
            return projected_formula(source, "Sheet1", {2: 1, 4: 2}, {2: 1})

        self.assertEqual(project("=LAMBDA(offset,offset(B4))(LAMBDA(x,x))"),
                         "=LAMBDA(offset,offset(A2))(LAMBDA(x,x))")
        self.assertEqual(project("=LET(indirect,5,indirect+B4)"), "=LET(indirect,5,indirect+A2)")
        for source in ('=LET(indirect,INDIRECT("B2"),indirect)', '=MAP(B2,INDIRECT)',
                       '=LAMBDA(offset,offset)(OFFSET(B2,1,0))', '=SUM((B2:B4,B4))'):
            with self.assertRaises(EngineError, msg=source) as error:
                project(source)
            self.assertEqual(error.exception.body["code"], "UNSUPPORTED_FORMULA")

    def test_projection_preserves_only_intact_dynamic_spills(self):
        self.apply(cells=[dict(row=4, col=3, clear=True), dict(row=2, col=3, source="=SEQUENCE(3)")])
        for fmt, preview in (("xlsx", xlsx_preview), ("ods", ods_preview)):
            for args, expected in ((dict(filters=[dict(col=2, op=">", value=1)]), [1, 3]),
                                   (dict(exclude_rows=[2]), [2, 3]), (dict(exclude_rows=[3, 4]), [1]),
                                   (dict(sort=[dict(col=2)]), [2, 1, 3])):
                with self.subTest(fmt=fmt, args=args):
                    request = dict(id="Records", expected_state=self.book.state(), **args)
                    with self.assertRaises(EngineError) as error:
                        export(self.book, fmt, request)
                    self.assertEqual(error.exception.body["code"], "UNSUPPORTED_FORMULA")
                    result = preview(export(self.book, fmt, {**request, "mode": "values"}))
                    self.assertEqual([float(c["source"]) for c in result["cells"] if c["col"] == 3], expected)
            # Moving the entire block up and left is safe, and unrelated columns remain available.
            whole = dict(id="Records", expected_state=self.book.state(), columns=[3], include_header=False)
            first = preview(export(self.book, fmt, whole))["cells"][0]
            self.assertEqual((first["row"], first["col"], first["kind"]), (1, 1, "formula"))
            self.assertIn("SEQUENCE", first["source"])
            self.assertTrue(preview(export(self.book, fmt, self.request(columns=[1])))["can_import"])

    def test_service_rejects_splitting_horizontal_spill_and_remaps_nested_formula(self):
        path = Path(self.temp.name) / "service.dhwb"
        with LocalService() as client, client.open(path, create=True) as book:
            book.apply("edit", cells=[dict(row=1, col=1, source="=SEQUENCE(1,3)"),
                                      dict(row=3, col=1, source="=LAMBDA(x,x+$C$3)(C3)"),
                                      dict(row=3, col=3, source="7")])
            book.apply("list_declare", id="Horizontal", spec=dict(r2=3, c2=3, header=False))
            self.assertTrue(book.wait_for_calculation(timeout=5)["completed"])
            for cols in ([1, 3], [2], [1, 3, 2]):
                with self.assertRaises(APIError) as error:
                    book.export_records("Horizontal", columns=cols, exclude_rows=[3])
                self.assertEqual(error.exception.body["code"], "UNSUPPORTED_FORMULA")
            exported = book.export_records("Horizontal", columns=[2], mode="values")
            self.assertIn("reviewed order", exported["scope_lines"][0])
            self.assertNotIn("original coordinates", " ".join(exported["report"]))
            self.assertEqual(exported["report"][:len(exported["scope_lines"])], exported["scope_lines"])
            self.assertEqual(len(exported["report"]), len(exported["scope_lines"]) + len(exported["report_entries"]))
            result = xlsx_preview(exported)
            self.assertEqual(float(result["cells"][0]["source"]), 2)
            result = xlsx_preview(book.export_records("Horizontal", exclude_rows=[2]))
            self.assertEqual([(c["row"], c["source"]) for c in result["cells"] if c["kind"]=="formula"],
                             [(1, "=SEQUENCE(1,3)"), (2, "=LAMBDA(x,x+$C$2)(C2)")])

    def test_criteria_formula_failure_is_structured_for_record_clients(self):
        path = Path(self.temp.name) / "failed-sort.dhwb"
        with LocalService() as client, client.open(path, create=True) as book:
            book.apply("edit", cells=[dict(row=1, col=1, source="=1/0")])
            book.apply("list_declare", id="Errors", spec=dict(r2=1, c2=1, header=False))
            before = book.state
            for method in (book.records, book.copy_records, book.export_records):
                for criteria in (dict(sort=[dict(col=1)]), dict(filters=[dict(col=1, op=">", value=0)])):
                    with self.subTest(method=method.__name__, criteria=criteria):
                        with self.assertRaises(APIError) as error:
                            method("Errors", **criteria)
                        self.assertEqual(error.exception.body["code"], "CALCULATION_ERROR")
                        self.assertIn("#DIV/0!", error.exception.body["message"])
                        self.assertEqual(book.state, before)

    def test_reviewed_ids_and_input_validation_reject_atomically(self):
        before=self.book.read_workbook()
        with self.assertRaises(EngineError):self.apply('list_edit',id='Records',record_ids=['missing'],columns=[2],mode='clear')
        self.assertEqual(self.book.read_workbook(),before)
        ids=[item['id'] for item in review(self.book,self.request())['records']]
        self.apply('list_edit',id='Records',record_ids=ids,columns=[2],mode='all',repeat=True,rows=[[dict(source='9',input_kind='number')]])
        self.assertEqual([c['value'] for c in self.book.read('Sheet1',dict(r1=2,r2=4,c1=2,c2=2))['cells']],[9,1,9])
