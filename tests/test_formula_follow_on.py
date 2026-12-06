# SPDX-License-Identifier: GPL-3.0-only
"""Typed follow-on formula stages, bounded failures and package recalculation."""
from contextlib import closing
from pathlib import Path
import tempfile
import itertools
import re
import unittest
from unittest.mock import patch
from datahorizon import formula as formula_module
from datahorizon.formula import FormulaError,Parser,split_ref
from datahorizon.functions import function_catalog
from datahorizon.engine import EngineError,Workbook
from datahorizon.client import LocalService,APIError
from datahorizon.interchange import xlsx_export,xlsx_preview
from datahorizon.ods import ods_export,ods_preview
from test_text_functions import calculate
from test_conditional_functions import cell

class FollowOnTests(unittest.TestCase):
    def errors(self,cases,values=None):
        for formula,code in cases:
            with self.subTest(formula=formula),self.assertRaises(FormulaError) as error:calculate(formula,values)
            self.assertEqual(error.exception.code,code)

    def test_inspection_exact_types_errors_and_cycles(self):
        for name,value,expected in [('ISBLANK',None,True),('ISBLANK','',False),('ISNUMBER','00123',False),('ISNUMBER',True,False),('ISNUMBER',123,True),('ISTEXT','',True),('ISLOGICAL',True,True),('ISLOGICAL',1,False)]:
            self.assertIs(calculate('='+name+'(B1)',{(1,2):cell(value)}),expected)
        self.assertIs(calculate('=ISERROR(1/0)'),True);self.assertIs(calculate('=ISNA(1/0)'),False)
        self.assertIs(calculate('=ISNA(XLOOKUP(9,B1,C1))'),True)
        self.assertIs(calculate('=ISNUMBER(1/0)'),False)
        self.errors([('=ISERROR(A1)','#CYCLE!'),('=ISERROR(B1:B2)','#VALUE!'),('=ISBLANK()','#NAME?')])
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([('=ISNA(SUM(B1:B10001))','#LIMIT!')])  # 10,001 coordinates read one at a time

    def test_ifna_only_missing_and_lazy_fallback(self):
        self.assertEqual(calculate('=IFNA(XLOOKUP(9,B1,C1),"missing")'),'missing')
        self.assertEqual(calculate('=IFNA("00123",1/0)'),'00123');self.assertEqual(calculate('=IFNA(B1,1/0)'),'')
        self.errors([('=IFNA(1/0,7)','#DIV/0!'),('=IFNA(A1,7)','#CYCLE!'),('=IFNA(B1:B2,7)','#VALUE!'),('=IFNA(7)','#NAME?'),('=IFNA(XLOOKUP(9,B1,C1),1/0)','#DIV/0!')])
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([('=IFNA(SUM(B1:B10001),7)','#LIMIT!')])  # 10,001 coordinates read one at a time

    def test_exact_case_sensitive_unicode_and_scalar_spelling(self):
        for formula,expected in [('=EXACT("Data","data")',False),('=EXACT("00123",123)',False),('=EXACT(123,"123")',True),('=EXACT(TRUE,"TRUE")',True),('=EXACT(B1,"")',True),('=EXACT("é","é")',False),('=EXACT("x ","x")',False),('=EXACT("😀","😀")',True)]:self.assertIs(calculate(formula),expected)
        self.errors([('=EXACT(B1:B2,1)','#VALUE!'),('=EXACT(1/0,"x")','#DIV/0!'),('=EXACT(A1,"x")','#CYCLE!'),('=EXACT(1)','#NAME?')])
        self.assertTrue(calculate('=EXACT(B1,B1)',{(1,2):cell('x'*60000)}))

    def test_substitute_literals_occurrences_and_preflight_limits(self):
        for formula,expected in [('=SUBSTITUTE("aaaa","aa","x")','xx'),('=SUBSTITUTE("aAa","a","x",2)','aAx'),('=SUBSTITUTE("00123","0","")','123'),('=SUBSTITUTE("abc","","x")','abc'),('=SUBSTITUTE("abc","b","x",99)','abc'),('=SUBSTITUTE("😀-😀","😀","X",2.9)','😀-X')]:self.assertEqual(calculate(formula),expected)
        self.errors([('=SUBSTITUTE("a","a","x",0)','#VALUE!'),('=SUBSTITUTE("a","a","x","1")','#VALUE!'),('=SUBSTITUTE(B1:B2,"a","x")','#VALUE!'),('=SUBSTITUTE(A1,"a","x")','#CYCLE!'),('=SUBSTITUTE("a","b")','#NAME?')])
        self.errors([('=IFERROR(SUBSTITUTE(B1,"x",C1),"hidden")','#LIMIT!')],{(1,2):cell('x'*3000),(1,3):cell('😀'*1000)})
        self.errors([('=SUBSTITUTE(B1,"missing","")','#LIMIT!')],{(1,2):cell('x'*40000)})

    def test_replace_codepoints_insert_append_counts_and_limits(self):
        for formula,expected in [('=REPLACE("00123",3,2,"AB")','00AB3'),('=REPLACE("abc",2,0,"X")','aXbc'),('=REPLACE("abc",99,999,"X")','abcX'),('=REPLACE("😀áz",2,2,"X")','😀Xz'),('=REPLACE("abc",2.9,1.9,TRUE)','aTRUEc'),('=REPLACE("abc",1,1e300,"")','')]:self.assertEqual(calculate(formula),expected)
        self.errors([('=REPLACE("a",0,1,"x")','#VALUE!'),('=REPLACE("a",1,-0.1,"x")','#VALUE!'),('=REPLACE("a","1",1,"x")','#VALUE!'),('=REPLACE(B1:B2,1,1,"x")','#VALUE!'),('=REPLACE(A1,1,1,"x")','#CYCLE!'),('=REPLACE("a",1,1)','#NAME?')])
        self.errors([('=IFERROR(REPLACE(B1,1,0,C1),"hidden")','#LIMIT!')],{(1,2):cell('x'*20000),(1,3):cell('x'*20000)})
        self.assertEqual(calculate('=REPLACE(B1,1,40000,"ok")',{(1,2):cell('x'*40000)}),'ok')

    def test_find_literal_case_unicode_empty_and_start_errors(self):
        for formula,expected in [('=FIND("a","Data")',2),('=FIND("a","Data",3)',4),('=FIND("*","a*b")',2),('=FIND("a","😀á")',2),('=FIND("","abc",4)',4),('=FIND("",B1)',1),('=FIND(23,"00123")',4),('=FIND("b","abc",2.9)',2)]:self.assertEqual(calculate(formula),expected)
        self.errors([('=FIND("A","Data")','#VALUE!'),('=FIND("x","abc",0)','#VALUE!'),('=FIND("","abc",5)','#VALUE!'),('=FIND("a","abc","1")','#VALUE!'),('=FIND(B1:B2,"x")','#VALUE!'),('=FIND(A1,"x")','#CYCLE!'),('=FIND("a")','#NAME?'),('=FIND("é","é")','#VALUE!')])
        self.assertEqual(calculate('=FIND("z",B1)',{(1,2):cell('x'*50000+'z')}),50001)

    def test_search_wildcards_unicode_mapping_and_budgets(self):
        for formula,expected in [('=SEARCH("A","Data")',2),('=SEARCH("H*","Data Horizon")',6),('=SEARCH("~*","a*b")',2),('=SEARCH("~?","a?b")',2),('=SEARCH("~","a~b")',2),('=SEARCH("sa","ßa")',1),('=SEARCH("a","😀A")',2),('=SEARCH("s","xß",2)',2),('=SEARCH("??","ß")',1),('=SEARCH("","abc",4)',4)]:self.assertEqual(calculate(formula),expected)
        self.errors([('=SEARCH("z","abc")','#VALUE!'),('=SEARCH("a","abc",0)','#VALUE!'),('=SEARCH(B1:B2,"x")','#VALUE!'),('=SEARCH(A1,"x")','#CYCLE!'),('=SEARCH("a")','#NAME?'),('=SEARCH("a","abc","1")','#VALUE!'),('=SEARCH("'+'a'*256+'","x")','#LIMIT!')])
        self.errors([('=IFERROR(SEARCH("*'+'a'*200+'b",B1),"hidden")','#LIMIT!')],{(1,2):cell('a'*10000)})
        self.assertEqual(calculate('=SEARCH("Z",B1)',{(1,2):cell('x'*50000+'z')}),50001)

    def test_search_small_wildcard_language_against_independent_regex(self):
        for length in range(5):
            for chars in itertools.product('ab',repeat=length):
                text=''.join(chars)
                for pattern in ('','*','?','*a','a*','a?','a*b','*b*a','**b','?a?'):
                    regex=''.join('.*' if ch=='*' else '.' if ch=='?' else re.escape(ch) for ch in pattern)
                    match=re.search(regex,text)
                    formula='=SEARCH("'+pattern+'","'+text+'")'
                    if match:self.assertEqual(calculate(formula),match.start()+1,(pattern,text))
                    else:self.errors([(formula,'#VALUE!')])

    def test_textjoin_row_major_empty_fields_scalar_types_and_limits(self):
        values={(1,2):cell('00123'),(1,3):cell(''),(2,2):cell(None),(2,3):cell(True)}
        self.assertEqual(calculate('=TEXTJOIN("|",TRUE,B1:C2)',values),'00123|TRUE')
        self.assertEqual(calculate('=TEXTJOIN("|",FALSE,B1:C2)',values),'00123|||TRUE')
        self.assertEqual(calculate('=TEXTJOIN("",TRUE,1,FALSE,"=1+1")'),'1FALSE=1+1')
        self.assertEqual(calculate('=TEXTJOIN("-",TRUE,B1)',{}),'')
        self.errors([('=TEXTJOIN("-","TRUE",1)','#VALUE!'),('=TEXTJOIN(B1:B2,TRUE,1)','#VALUE!'),('=TEXTJOIN("-",TRUE,A1)','#CYCLE!'),('=TEXTJOIN("-",TRUE,1/0)','#DIV/0!'),('=TEXTJOIN("-",TRUE)','#NAME?')])
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([('=TEXTJOIN("-",TRUE,B1:B10001)','#LIMIT!')])  # 10,001 coordinates read one at a time
        self.errors([('=IFERROR(TEXTJOIN(B1,FALSE,"x","y"),"hidden")','#LIMIT!')],{(1,2):cell('😀'*16384)})

    def test_multiple_criteria_alignment_types_and_matching_sums(self):
        values={(r,2):cell(label) for r,label in enumerate(('Pen','Book','pen','00123'),1)}
        values.update({(r,3):cell(value) for r,value in enumerate((2,5,3,'04'),1)})
        self.assertEqual(calculate('=COUNTIFS(B1:B4,"p*",C1:C4,">2")',values),1)
        self.assertEqual(calculate('=SUMIFS(C1:C4,B1:B4,"PEN",C1:C4,">0")',values),5)
        self.assertEqual(calculate('=COUNTIFS(C1:C4,4)',values),1)
        self.assertEqual(calculate('=SUMIFS(C1:C4,C1:C4,4)',values),0)
        values[2,3]=dict(source='=1/0',kind='formula',value=None)
        self.assertEqual(calculate('=SUMIFS(C1:C4,B1:B4,"Pen")',values),5)
        self.errors([('=SUMIFS(C1:C4,B1:B4,"Book")','#DIV/0!')],values)

    def test_multiple_criteria_errors_shapes_cycles_and_work(self):
        self.errors([('=COUNTIFS(B1,1,C1)','#NAME?'),('=SUMIFS(B1,C1)','#NAME?'),('=COUNTIFS(B1:B2,1,C1:D1,1)','#VALUE!'),('=SUMIFS(D1:D3,B1:B2,1)','#VALUE!'),('=COUNTIFS(#REF!,1)','#REF!'),('=COUNTIFS(B1,1,C1,1/0)','#DIV/0!')])
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([('=COUNTIFS(B1:B10001,1)','#LIMIT!')])  # 10,001 coordinates read one at a time
        self.errors([('=COUNTIFS(B1,"no match",C1,1)','#CYCLE!')],{(1,2):cell('x'),(1,3):dict(source='=A1',kind='formula',value=None)})
        self.errors([('=SUMIFS(B1:B2,C1:C2,1)','#NUM!')],{(1,2):cell(1e308),(2,2):cell(1e308),(1,3):cell(1),(2,3):cell(1)})
        formula='=COUNTIFS('+','.join(['B1:B1000,1']*20)+')'
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([(formula,'#LIMIT!')])  # 20,000 reads in one formula

    def test_multiple_criteria_required_hook_rolls_back_parent_and_generated_edits(self):
        with tempfile.TemporaryDirectory() as temp:
            handler=Path(temp)/'handler.py';handler.write_text('def on_change(context, changes):\n for change in changes:\n  if (change["row"],change["col"])==(1,1):\n   total=context.value(change["sheet"],1,1)\n   context.set(change["sheet"],1,4,str(total))\n   if total>10: raise ValueError("total too large")\n')
            with LocalService(handler=handler) as client,client.open(Path(temp)/'hook.dhwb',create=True) as book:
                book.apply('edit',cells=[dict(row=1,col=2,source='Pen',kind='text'),dict(row=1,col=3,source='2'),dict(row=1,col=1,source='=SUMIFS(C1,B1,"Pen")')]);before=book.read(r2=1,c2=4)
                with self.assertRaises(APIError):book.apply('edit',cells=[dict(row=1,col=1,source='=SUMIFS(C1,B1,"Pen")*10')])
                after=book.read(r2=1,c2=4);self.assertEqual(after['state'],before['state']);self.assertEqual(after['cells'],before['cells'])

    def test_index_match_typed_first_keys_vectors_and_selected_returns(self):
        values={(r,2):cell(value) for r,value in enumerate(('00123',123,'Pen','pEN',True,'*',''),1)}
        values.update({(r,3):cell(value) for r,value in enumerate(('id','number','first','second','bool','star','empty'),1)})
        for key,position in [('"00123"',1),('123',2),('"PEN"',3),('TRUE',5),('"~*"',6),('""',7)]:self.assertEqual(calculate('=MATCH('+key+',B1:B7,0)',values),position)
        self.assertEqual(calculate('=INDEX(C1:C7,MATCH("00123",B1:B7,0))',values),'id')
        self.assertEqual(calculate('=INDEX(B2:C2,2)',values),'number');self.assertEqual(calculate('=INDEX(B1:C2,2,2)',values),'number')
        self.assertEqual(calculate('=INDEX(D1,1)'),0);self.assertEqual(calculate('=INDEX(D1,1)',{(1,4):cell('')}),'');self.assertEqual(calculate('=MATCH(D1,B1:B8,0)',values),8);self.assertEqual(calculate('=INDEX(C7,1)',values),'empty')
        values[2,3]=dict(source='=1/0',kind='formula',value=None)
        self.assertEqual(calculate('=INDEX(C1:C2,1)',values),'id')
        self.errors([('=INDEX(C1:C2,2)','#DIV/0!')],values)

    def test_index_match_modes_shapes_positions_errors_and_limits(self):
        self.errors([('=MATCH(1,B1:B2)','#N/A'),('=MATCH(1,B1:B2,1)','#N/A'),('=MATCH(1,B1:B2,FALSE)','#N/A'),('=MATCH(1,B1:C2,0)','#VALUE!'),('=MATCH(1,B1:B2,0)','#N/A'),('=MATCH(1,A1:A2,0)','#CYCLE!'),('=INDEX(B1:C2,1)','#VALUE!'),('=INDEX(B1:B2,0)','#VALUE!'),('=INDEX(B1:B2,-1)','#VALUE!'),('=INDEX(B1:B2,"bad")','#VALUE!'),('=INDEX(B1:B2,3)','#REF!'),('=INDEX(B1:B2,1e300)','#REF!'),('=INDEX(#REF!,1)','#REF!'),('=INDEX(A1,1)','#CYCLE!')])
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([('=MATCH(1,B1:B10001,0)','#LIMIT!')])  # 10,001 coordinates read one at a time
        # INDEX reads one cell of a range however large; the #LIMIT! it passes on is that cell's.
        with patch.object(formula_module,'FORMULA_CELL_LIMIT',10_000):self.errors([('=INDEX(B1:B10001,1)','#LIMIT!')],{(1,2):dict(source='=SUM(C1:C10001)',kind='formula',value=None)})
        self.errors([('=IFERROR(INDEX(B1,1),"hidden")','#LIMIT!')],{(1,2):cell('x'*40000)})
        self.assertEqual(calculate('=INDEX(B1:B2,1.9)',{(1,2):cell('00123')}),'00123')

    def test_index_match_cross_sheet_sdk_history_reopen_readonly(self):
        with tempfile.TemporaryDirectory() as temp,LocalService() as client:
            path=Path(temp)/'lookup.dhwb'
            with client.open(path,create=True) as book:
                book.apply('sheet_add',name='Other');book.apply('edit',sheet='Other',cells=[dict(row=1,col=2,source='00123',kind='text'),dict(row=2,col=2,source='00456',kind='text'),dict(row=1,col=3,source='Pen',kind='text'),dict(row=2,col=3,source='Book',kind='text')])
                book.apply('edit',cells=[dict(row=1,col=1,source='=INDEX(Other!C1:C2,MATCH("00123",Other!B1:B2,0))')]);self.assertEqual(book.read(r2=1,c2=1)['cells'][0]['value'],'Pen')
                book.apply('edit',cells=[dict(row=1,col=1,source='=INDEX(Other!C1:C2,2)')]);self.assertEqual(book.read(r2=1,c2=1)['cells'][0]['value'],'Book')
                book.apply('undo');self.assertEqual(book.read(r2=1,c2=1)['cells'][0]['value'],'Pen');book.apply('redo')
            with client.open(path,readonly=True) as book:self.assertEqual(book.read(r2=1,c2=1)['cells'][0]['value'],'Book')

    def test_catalog_formulas_recalculate_after_native_package_reimport(self):
        def extent(example):
            rows=[4,*(c['row'] for c in example.get('inputs',[]))]
            cols=[4,*(c['col'] for c in example.get('inputs',[]))]
            pending=[Parser(example['formula'][1:]).parse()]
            while pending:
                node=pending.pop();kind=node[0]
                if kind=='ref': _,r,c=split_ref(node[1]);rows.append(r);cols.append(c)
                elif kind in ('call','union'): pending.extend(node[2])
                elif kind in ('binary','range','intersect'): pending.extend(node[2:])
                elif kind=='unary': pending.append(node[2])
                elif kind=='call_expr': pending.append(node[1]);pending.extend(node[2])
                elif kind=='array': pending.extend(elem for row in node[1] for elem in row)
            return max(rows),max(cols)

        with tempfile.TemporaryDirectory() as temp:
            for index,item in enumerate(function_catalog()['functions']):
                example=item['examples'][0]
                r2,c2=extent(example)
                with closing(Workbook(Path(temp)/(str(index)+'.dhwb'),create=True)) as book:
                    book.mutate(dict(action='edit',operation_id='seed',expected_state=book.state(),cells=[*example.get('inputs',[]),dict(row=1,col=1,source=example['formula'])]))
                    snapshot=book.read('Sheet1',dict(r2=r2,c2=c2))
                    for export,preview in ((xlsx_export,xlsx_preview),(ods_export,ods_preview)):
                        try:
                            exported=export(snapshot,dict(mode='formulas'))
                        except EngineError as error:
                            if export is ods_export and error.body['code'] in ('UNSUPPORTED_FORMULA','CALCULATION_ERROR'):
                                continue
                            raise
                        data=preview(dict(file_base64=exported['file_base64'],mode='formulas'));self.assertTrue(data['can_import'],data['issues'])
                        with closing(Workbook(Path(temp)/(str(index)+export.__name__+'.dhwb'),create=True)) as imported:
                            imported.mutate(dict(action='edit',operation_id='import',expected_state=imported.state(),cells=data['cells']))
                            value=imported.read('Sheet1',dict(r2=1,c2=1))['cells'][0];self.assertEqual(value['calculation'],'current',example['formula'])
                            if export is ods_export and item['name']=='FORMULATEXT':
                                self.assertEqual(value['value'],'=(1.0+2.0)',example['formula'])
                            else:
                                self.assertEqual(value['value'],example['result'],example['formula'])
