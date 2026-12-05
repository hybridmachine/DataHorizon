# SPDX-License-Identifier: GPL-3.0-only
"""Percentage formatting preserves numeric fractions, types, history and file values."""
from contextlib import closing
import io
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from datahorizon.engine import Workbook,display,EngineError,parse_percent
from datahorizon.interchange import xlsx_export,xlsx_preview
from datahorizon.ods import ods_export,ods_preview


class PercentageTests(unittest.TestCase):
    def test_finite_display_text_boolean_null_and_extremes(self):
        for value,expected in [(0.125,'12.50%'),(-0.125,'-12.50%'),(0,'0.00%'),('00123','00123'),(True,'TRUE'),(None,'')]:
            self.assertEqual(display(value,{'format':'percent2'}),expected)
        for value in (1e308,-1e308):
            shown=display(value,{'format':'percent2'})
            self.assertTrue(shown.endswith('.00%'));self.assertNotIn('inf',shown)
        from decimal import localcontext,Rounded
        with localcontext() as outer:
            outer.traps[Rounded]=True;outer.prec=2
            self.assertEqual(display(0.125,{'format':'percent2'}),'12.50%')

    def test_style_preserves_inputs_copy_history_reopen_and_csv_values(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'percentage.dhwb'
            with closing(Workbook(path,create=True)) as book:
                def apply(action='edit',**args): return book.mutate({'action':action,'operation_id':str(len(book.undo))+str(book.state()),'expected_state':book.state(),**args})
                apply(cells=[{'row':1,'col':1,'source':'0.125'},{'row':1,'col':2,'source':'=A1*2','kind':'formula'},{'row':1,'col':3,'source':'00123','kind':'text'}])
                apply(cells=[{'row':1,'col':c,'style':{'format':'percent2'}} for c in (1,2,3)])
                cells=book.read('Sheet1',{'r2':1,'c2':3})['cells']
                self.assertEqual([c['display'] for c in cells],['12.50%','25.00%','00123'])
                self.assertEqual([c['source'] for c in cells],['0.125','=A1*2','00123'])
                self.assertEqual(book.csv_export('Sheet1',{'r2':1,'c2':2})['csv'],'0.125,0.25\r\n')
                apply('undo');self.assertEqual(book.read('Sheet1',{})['cells'][0]['style'],{})
                apply('redo'); apply('paste',row=2,col=1,mode='formats',rows=[[cells[0]]])
                self.assertEqual(book.read('Sheet1',{'r1':2,'r2':2})['cells'][0]['kind'],'blank')
                with self.assertRaises(EngineError): apply(cells=[{'row':1,'col':1,'source':'9'},{'row':1,'col':2,'style':{'format':'percent0'}}])
                self.assertEqual(book.read('Sheet1',{})['cells'][0]['value'],0.125)
            with closing(Workbook(path)) as book:
                self.assertEqual(book.read('Sheet1',{})['cells'][0]['display'],'12.50%')

    def test_both_file_formats_preserve_style_and_unscaled_numeric_values(self):
        snapshot={'state':'s','range':[1,1,1,2],'cells':[{'row':1,'col':1,'source':'0.125','kind':'number','value':0.125,'calculation':'current','style':{'format':'percent2'}},{'row':1,'col':2,'source':'=A1*2','kind':'formula','value':0.25,'calculation':'current','style':{'format':'percent2'}}]}
        for export,preview in ((xlsx_export,xlsx_preview),(ods_export,ods_preview)):
            reviewed=preview(export(snapshot,{}));self.assertTrue(reviewed['can_import'],reviewed)
            self.assertEqual([c['style']['format'] for c in reviewed['cells']],['percent2','percent2'])
            self.assertEqual(float(reviewed['cells'][0]['source']),0.125)
            literal=preview(export(snapshot,{'mode':'values'}))
            self.assertEqual([float(c['source']) for c in literal['cells']],[0.125,0.25])

    def test_parse_percent_exact_decimal_scaling_and_non_matches(self):
        cases=[
            ('6.99%',('0.0699',2)),
            ('50%',('0.5',0)),
            ('100%',('1',0)),
            ('100.00%',('1',2)),
            ('-12.5%',('-0.125',1)),
            ('+6.99%',('0.0699',2)),
            ('.5%',('0.005',1)),
            ('0.5%',('0.005',1)),
            ('6.%',('0.06',0)),
            ('0%',('0',0)),
            ('-0%',('0',0)),
            ('0.00%',('0',2)),
            ('14.05%',('0.1405',2)),
            ('1234.56%',('12.3456',2)),
            ('0.1234567890123456789%',('0.001234567890123456789',15)),
            ('1.5e2%',('1.5',0)),
            ('1.5e-2%',('1.5e-4',3)),
            ('1e309%',('1e307',0)),
            ('-0e2%',('0',0)),
            ('-0e0%',('0',0)),
            ('-0.0e2%',('0',0)),
            ('-0e-2%',('0',2)),
            ('-0e1000000000%',('0',0)),
            ('-0e-1000000000%',('0',15)),
            ('0e1000000000%',('0',0)),
            ('1e-1000000000%',('1e-1000000000',15)),
            ('1.500e-2%',('1.5e-4',5)),
            ('1.'+'0'*65530+'e-9%',('1e-11',15)),
        ]
        for source,expected in cases:
            self.assertEqual(parse_percent(source),expected,source)
        for text in ('','%','6.99','6.99%%','6.99% off',' 6.99%','6.99 %',"'6.99%",'1,000%','abc%','NaN%','０%','-０%','５０%','٠%'):
            self.assertIsNone(parse_percent(text),text)

    def test_percent_entry_parses_number_formats_general_and_evaluates(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'percent-entry.dhwb'
            with closing(Workbook(path,create=True)) as book:
                def apply(action='edit',**args):
                    return book.mutate({'action':action,'operation_id':f'{len(book.undo)}-{book.state()}','expected_state':book.state(),**args})
                apply(cells=[
                    {'row':1,'col':1,'source':'6.99%'},
                    {'row':2,'col':1,'source':'50%'},
                    {'row':3,'col':1,'source':'-12.5%'},
                    {'row':4,'col':1,'source':'.5%'},
                    {'row':5,'col':1,'source':'6.995%'},
                    {'row':6,'col':1,'source':'14.05%'},
                    {'row':1,'col':2,'source':'=A1*100'},
                    {'row':2,'col':2,'source':'=SUM(A1:A2)'},
                ])
                cells={(c['row'],c['col']):c for c in book.read('Sheet1',{'r2':6,'c2':2})['cells']}
                self.assertEqual(cells[1,1]['kind'],'number')
                self.assertEqual(cells[1,1]['input_kind'],'auto')
                self.assertEqual(cells[1,1]['source'],'0.0699')
                self.assertAlmostEqual(cells[1,1]['value'],0.0699,places=12)
                self.assertEqual(cells[1,1]['display'],'6.99%')
                self.assertEqual(cells[1,1]['style'],{'format':'percent','decimals':2})
                self.assertEqual(cells[2,1]['display'],'50%')
                self.assertEqual(cells[2,1]['value'],0.5)
                self.assertEqual(cells[2,1]['style'],{'format':'percent','decimals':0})
                self.assertEqual(cells[3,1]['display'],'-12.5%')
                self.assertEqual(cells[3,1]['value'],-0.125)
                self.assertEqual(cells[4,1]['display'],'0.5%')
                self.assertEqual(cells[4,1]['value'],0.005)
                self.assertEqual(cells[5,1]['display'],'6.995%')
                self.assertEqual(cells[5,1]['value'],0.06995)
                self.assertEqual(cells[6,1]['source'],'0.1405')
                self.assertEqual(cells[6,1]['display'],'14.05%')
                self.assertAlmostEqual(cells[1,2]['value'],6.99,places=12)
                self.assertAlmostEqual(cells[2,2]['value'],0.5699,places=12)
                summary=book.summary('Sheet1',{'r1':1,'r2':2,'c1':1,'c2':1})
                self.assertEqual(summary['numeric_count'],2)
                self.assertAlmostEqual(summary['sum'],0.5699,places=12)
                self.assertEqual(book.csv_export('Sheet1',{'r1':1,'r2':2,'c1':1,'c2':1})['csv'],'0.0699\r\n0.5\r\n')
                # XLSX and ODS export round-trip value and percentage style.
                snap=book.read('Sheet1',{'r1':1,'r2':2,'c1':1,'c2':1})
                for export,preview in ((xlsx_export,xlsx_preview),(ods_export,ods_preview)):
                    reviewed=preview(export(snap,{}))
                    self.assertTrue(reviewed['can_import'],reviewed)
                    self.assertEqual([float(c['source']) for c in reviewed['cells']],[0.0699,0.5])
                    self.assertEqual([c['style']['format'] for c in reviewed['cells']],['percent2','percent'])
                    self.assertEqual(reviewed['cells'][1]['style']['decimals'],0)
                # Undo reverts both value and auto-applied style in one step.
                apply('undo')
                self.assertEqual(book.read('Sheet1',{'r2':6,'c2':2})['cells'],[])
                apply('redo')
            with closing(Workbook(path)) as book:
                cell=book.read('Sheet1',{'r1':1,'r2':1,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(cell['display'],'6.99%')
                self.assertEqual(cell['value'],0.0699)

    def test_percent_entry_respects_existing_and_explicit_styles_and_text_guards(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'percent-styles.dhwb'
            with closing(Workbook(path,create=True)) as book:
                def apply(action='edit',**args):
                    return book.mutate({'action':action,'operation_id':f'{len(book.undo)}-{book.state()}','expected_state':book.state(),**args})
                # Pre-formatted cells
                apply(cells=[
                    {'row':1,'col':1,'style':{'bold':True}},
                    {'row':2,'col':1,'style':{'format':'general','decimals':14,'grouping':True,'bold':True}},
                    {'row':3,'col':1,'style':{'format':'percent2'}},
                    {'row':4,'col':1,'style':{'format':'percent','decimals':3}},
                    {'row':5,'col':1,'style':{'format':'number','decimals':4}},
                    {'row':6,'col':1,'style':{'format':'text'}},
                    {'row':12,'col':1,'style':{'format':'currency','currency':'EUR'}},
                    {'row':13,'col':1,'style':{'format':'fixed2'}},
                    {'row':14,'col':1,'style':{'format':'date_iso'}},
                    {'row':15,'col':1,'style':{'format':'text'}},
                ])
                apply(cells=[
                    {'row':1,'col':1,'source':'6.99%'},
                    {'row':2,'col':1,'source':'1234.5%'},
                    {'row':3,'col':1,'source':'6.5%'},
                    {'row':4,'col':1,'source':'6.99%'},
                    {'row':5,'col':1,'source':'6.99%'},
                    {'row':6,'col':1,'source':'6.99%'},
                    {'row':7,'col':1,'source':"'6.99%"},
                    {'row':8,'col':1,'source':'6.99%','kind':'text'},
                    {'row':9,'col':1,'source':'6.99%','style':{'format':'general'}},
                    {'row':10,'col':1,'source':'6.99%','style':{'bold':True}},
                    {'row':11,'col':1,'source':'6.99%%'},
                    {'row':12,'col':1,'source':'6.99%'},
                    {'row':13,'col':1,'source':'6.99%'},
                    {'row':14,'col':1,'source':'50%'},
                    {'row':15,'col':1,'source':'6.99%','style':{},'replace_style':True},
                ])
                cells={c['row']:c for c in book.read('Sheet1',{'r2':15,'c2':1})['cells']}
                # General + bold keeps bold and applies percent
                self.assertEqual(cells[1]['style'],{'bold':True,'format':'percent','decimals':2})
                self.assertEqual(cells[1]['display'],'6.99%')
                # General with stale grouping/decimals drops stale grouping, uses typed decimals, keeps bold
                self.assertEqual(cells[2]['style'],{'bold':True,'format':'percent','decimals':1})
                self.assertEqual(cells[2]['display'],'1234.5%')
                # Existing percent2 preserved
                self.assertEqual(cells[3]['style'],{'format':'percent2'})
                self.assertEqual(cells[3]['display'],'6.50%')
                self.assertEqual(cells[3]['value'],0.065)
                # Existing percent(3) preserved
                self.assertEqual(cells[4]['style'],{'format':'percent','decimals':3})
                self.assertEqual(cells[4]['display'],'6.990%')
                # Existing number(4) preserved
                self.assertEqual(cells[5]['style'],{'format':'number','decimals':4})
                self.assertEqual(cells[5]['display'],'0.0699')
                self.assertEqual(cells[5]['value'],0.0699)
                # Text-formatted cell keeps literal text
                self.assertEqual(cells[6]['kind'],'text')
                self.assertEqual(cells[6]['source'],'6.99%')
                self.assertEqual(cells[6]['value'],'6.99%')
                # Leading apostrophe keeps text
                self.assertEqual(cells[7]['kind'],'text')
                self.assertEqual(cells[7]['value'],'6.99%')
                self.assertEqual(cells[7]['style'],{})
                # Explicit kind=text keeps text
                self.assertEqual(cells[8]['kind'],'text')
                self.assertEqual(cells[8]['value'],'6.99%')
                self.assertEqual(cells[8]['style'],{})
                # Explicit style format=general in same edit keeps general
                self.assertEqual(cells[9]['kind'],'number')
                self.assertEqual(cells[9]['value'],0.0699)
                self.assertEqual(cells[9]['style'],{'format':'general'})
                self.assertEqual(cells[9]['display'],'0.0699')
                # Non-format style patch (bold) in same edit still auto-applies percent
                self.assertEqual(cells[10]['style'],{'bold':True,'format':'percent','decimals':2})
                self.assertEqual(cells[10]['display'],'6.99%')
                # Non-matching text stays text
                self.assertEqual(cells[11]['kind'],'text')
                self.assertEqual(cells[11]['value'],'6.99%%')
                # Currency, fixed2, and temporal formats preserved while numeric fraction is stored
                self.assertEqual(cells[12]['style'],{'format':'currency','currency':'EUR'})
                self.assertEqual(cells[12]['value'],0.0699)
                self.assertEqual(cells[13]['style'],{'format':'fixed2'})
                self.assertEqual(cells[13]['value'],0.0699)
                self.assertEqual(cells[14]['style'],{'format':'date_iso'})
                self.assertEqual(cells[14]['value'],0.5)
                # replace_style with {} clears prior text format so 6.99% becomes a formatted percent number
                self.assertEqual(cells[15]['kind'],'number')
                self.assertEqual(cells[15]['value'],0.0699)
                self.assertEqual(cells[15]['style'],{'format':'percent','decimals':2})
                # Re-entering a new percent or plain fraction into an auto-formatted percent cell preserves its decimals
                apply(cells=[{'row':1,'col':1,'source':'7.5%'}])
                reentered=book.read('Sheet1',{'r1':1,'r2':1,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(reentered['value'],0.075)
                self.assertEqual(reentered['display'],'7.50%')
                self.assertEqual(reentered['style'],{'bold':True,'format':'percent','decimals':2})
                apply(cells=[{'row':1,'col':1,'source':'0.0825'}])
                plain=book.read('Sheet1',{'r1':1,'r2':1,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(plain['value'],0.0825)
                self.assertEqual(plain['display'],'8.25%')

    def test_percent_entry_limits_and_existing_stored_text_compatibility(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'percent-limits.dhwb'
            with closing(Workbook(path,create=True)) as book:
                seq=0
                def apply(action='edit',**args):
                    nonlocal seq; seq+=1
                    return book.mutate({'action':action,'operation_id':f'op-{seq}','expected_state':book.state(),**args})
                before=book.state()
                for bad,code in [('1e311%','INVALID_INPUT'),('1e999999999999%','INVALID_INPUT'),('900719925474099200%','PRECISION')]:
                    with self.assertRaises(EngineError) as failure:
                        apply(cells=[{'row':1,'col':1,'source':'6.99%'},{'row':1,'col':2,'source':bad}])
                    self.assertEqual(failure.exception.body['code'],code,bad)
                    self.assertEqual(book.state(),before)
                # Explicit kind=number rejects percent suffix
                with self.assertRaises(EngineError) as failure:
                    apply(cells=[{'row':1,'col':1,'source':'6.99%','kind':'number'}])
                self.assertEqual(failure.exception.body['code'],'INVALID_INPUT')
                self.assertEqual(book.state(),before)
                # Staged operation job validates overflow and kind=number at staging and applies valid percent edits
                job=book.operation_jobs().create({'action':'edit','job_id':'pct-job','expected_state':book.state(),'sheet':'Sheet1'})
                for invalid in ({'row':1,'col':1,'source':'1e311%'},{'row':1,'col':1,'source':'6.99%','kind':'number'}):
                    with self.assertRaises(EngineError) as failure:
                        book.operation_jobs().append(job['job_id'],[invalid])
                    self.assertEqual(failure.exception.body['code'],'INVALID_INPUT')
                book.operation_jobs().append(job['job_id'],[{'row':1,'col':1,'source':'6.99%'}])
                sealed=book.operation_jobs().seal(job['job_id'])
                book.operation_jobs().start(job['job_id'],{'expected_state':book.state(),'plan_digest':sealed['plan_digest']})
                # Wait for completion
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    status=book.operation_jobs().view(job['job_id'])
                    if status['status'] in ('completed','failed'): break
                    time.sleep(0.02)
                self.assertEqual(status['status'],'completed',status)
                cell=book.read('Sheet1',{'r1':1,'r2':1,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(cell['value'],0.0699)
                self.assertEqual(cell['display'],'6.99%')
                sheet_id=book.info()['sheets'][0]['id']
            # Direct/older workbook row containing raw ('6.99%', 'auto', '{}') stays Text on reopen and paste
            with closing(sqlite3.connect(path)) as direct, direct:
                direct.execute("INSERT INTO cells(sheet_id,row,col,source,kind,style) VALUES(?,2,1,'6.99%','auto','{}')",(sheet_id,))
            with closing(Workbook(path)) as book:
                old=book.read('Sheet1',{'r1':2,'r2':2,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(old['kind'],'text')
                self.assertEqual(old['value'],'6.99%')
                book.mutate({'action':'paste','operation_id':'paste-old','expected_state':book.state(),'row':3,'col':1,'mode':'all','rows':[[old]]})
                pasted=book.read('Sheet1',{'r1':3,'r2':3,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(pasted['kind'],'text')
                self.assertEqual(pasted['value'],'6.99%')

    def test_percent_entry_runs_consistently_with_python_hooks(self):
        with tempfile.TemporaryDirectory() as temp:
            hook=Path(temp)/'percent_hook.py'
            hook.write_text(
                'def on_change(context, changes):\n'
                '    for change in changes:\n'
                '        if (change["row"], change["col"]) == (1, 1):\n'
                '            after = change["after"]\n'
                '            assert after["source"] == "0.0699", after\n'
                '            assert after["style"] == {"format": "percent", "decimals": 2}, after\n'
                '            assert abs(context.value(change["sheet"], 1, 1) - 0.0699) < 1e-12\n'
                '            context.set(change["sheet"], 1, 2, "12.5%")\n'
            )
            path=Path(temp)/'percent-hook.dhwb'
            with closing(Workbook(path,create=True,handler=hook)) as book:
                book.mutate({'action':'edit','operation_id':'hook-1','expected_state':book.state(),
                             'cells':[{'row':1,'col':1,'source':'6.99%'}]})
                cells={c['col']:c for c in book.read('Sheet1',{'r1':1,'r2':1,'c1':1,'c2':2})['cells']}
                self.assertEqual(cells[1]['display'],'6.99%')
                self.assertAlmostEqual(cells[1]['value'],0.0699,places=12)
                self.assertEqual(cells[2]['display'],'12.5%')
                self.assertEqual(cells[2]['value'],0.125)
                self.assertEqual(cells[2]['style'],{'format':'percent','decimals':1})

    def test_percent_operator_in_formulas_precedence_transforms_and_interchange(self):
        from datahorizon.formula import (
            Parser,
            translate,
            transform_structure,
            move_references,
            rename_sheet_references,
            delete_sheet_references,
        )
        from datahorizon.ods import ods_to_native
        from datahorizon.record_operations import projected_formula
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'percent-formulas.dhwb'
            with closing(Workbook(path,create=True)) as book:
                def apply(action='edit',**args):
                    return book.mutate({'action':action,'operation_id':f'{len(book.undo)}-{book.state()}','expected_state':book.state(),**args})
                apply(cells=[
                    {'row':1,'col':1,'source':'340000'},
                    {'row':2,'col':1,'source':'6.99'},
                    {'row':3,'col':1,'source':'abc','kind':'text'},
                    {'row':1,'col':2,'source':'=6.99%'},
                    {'row':2,'col':2,'source':'=A1*6.99%'},
                    {'row':3,'col':2,'source':'=-6.99%'},
                    {'row':4,'col':2,'source':'=+6.99%'},
                    {'row':5,'col':2,'source':'=50%%'},
                    {'row':6,'col':2,'source':'=A2%'},
                    {'row':7,'col':2,'source':'=(6+0.99)%'},
                    {'row':8,'col':2,'source':'=SUM(10%,20%)'},
                    {'row':9,'col':2,'source':'=SUM(A1:A2)%'},
                    {'row':10,'col':2,'source':'=2^50%'},
                    {'row':11,'col':2,'source':'=50%^2'},
                    {'row':12,'col':2,'source':'=-50%^2'},
                    {'row':13,'col':2,'source':'=100+6.99%'},
                    {'row':14,'col':2,'source':'=TRUE%'},
                    {'row':15,'col':2,'source':'=Z1%'},
                    {'row':16,'col':2,'source':'=6.99 %'},
                    {'row':17,'col':2,'source':'=1e2%'},
                    {'row':18,'col':2,'source':'=1.5e-2%'},
                    {'row':19,'col':2,'source':'=.5%'},
                    {'row':20,'col':2,'source':'=6.%'},
                    {'row':21,'col':2,'source':'=1e308%'},
                    {'row':22,'col':2,'source':'=6.99%','style':{'format':'percent','decimals':2}},
                    {'row':23,'col':2,'source':'=6.99%','style':{'format':'text'}},
                    # Error cases
                    {'row':1,'col':3,'source':'=%'},
                    {'row':2,'col':3,'source':'=1+%'},
                    {'row':3,'col':3,'source':'=10%2'},
                    {'row':4,'col':3,'source':'=A3%'},
                    {'row':5,'col':3,'source':'=A1:A2%'},
                    {'row':6,'col':3,'source':'=DATE(2024,1,1)%'},
                    {'row':7,'col':3,'source':'=1'+'%'*129},
                    {'row':8,'col':3,'source':'=(1/0)%'},
                    {'row':9,'col':3,'source':'=#REF!%'},
                    {'row':10,'col':3,'source':'=1e309%'},
                ])
                cells={(c['row'],c['col']):c for c in book.read('Sheet1',{'r2':23,'c2':3})['cells']}
                # Core user case: =6.99% stays a formula and evaluates to 0.0699
                self.assertEqual(cells[1,2]['kind'],'formula')
                self.assertEqual(cells[1,2]['source'],'=6.99%')
                self.assertEqual(cells[1,2]['value'],0.0699)
                self.assertEqual(cells[1,2]['display'],'0.0699')
                self.assertEqual(cells[1,2]['style'],{})
                self.assertAlmostEqual(cells[2,2]['value'],23766.0,places=12)
                self.assertEqual(cells[3,2]['value'],-0.0699)
                self.assertEqual(cells[4,2]['value'],0.0699)
                self.assertAlmostEqual(cells[5,2]['value'],0.005,places=12)
                self.assertEqual(cells[6,2]['value'],0.0699)
                self.assertAlmostEqual(cells[7,2]['value'],0.0699,places=12)
                self.assertAlmostEqual(cells[8,2]['value'],0.3,places=12)
                self.assertAlmostEqual(cells[9,2]['value'],3400.0699,places=12)
                self.assertAlmostEqual(cells[10,2]['value'],2**0.5,places=12)
                self.assertAlmostEqual(cells[11,2]['value'],0.25,places=12)
                self.assertAlmostEqual(cells[12,2]['value'],-0.25,places=12)
                self.assertAlmostEqual(cells[13,2]['value'],100.0699,places=12)
                self.assertEqual(cells[14,2]['value'],0.01)
                self.assertEqual(cells[15,2]['value'],0.0)
                self.assertEqual(cells[16,2]['value'],0.0699)
                self.assertEqual(cells[17,2]['value'],1.0)
                self.assertAlmostEqual(cells[18,2]['value'],0.00015,places=12)
                self.assertEqual(cells[19,2]['value'],0.005)
                self.assertEqual(cells[20,2]['value'],0.06)
                self.assertEqual(cells[21,2]['value'],1e306)
                # Explicit percent style displays 6.99% while keeping formula source; text style keeps literal text
                self.assertEqual(cells[22,2]['kind'],'formula')
                self.assertEqual(cells[22,2]['source'],'=6.99%')
                self.assertEqual(cells[22,2]['value'],0.0699)
                self.assertEqual(cells[22,2]['display'],'6.99%')
                self.assertEqual(cells[23,2]['kind'],'text')
                self.assertEqual(cells[23,2]['value'],'=6.99%')
                # Errors
                for r,expected_err in [(1,'#VALUE!'),(2,'#VALUE!'),(3,'#VALUE!'),(4,'#VALUE!'),(5,'#VALUE!'),(6,'#VALUE!'),(7,'#LIMIT!'),(8,'#DIV/0!'),(9,'#REF!'),(10,'#NUM!')]:
                    self.assertEqual(cells[r,3]['display'],expected_err,f'C{r}')
                # Postfix % nesting depth stays scoped to each operand (does not leak into sibling RHS)
                Parser('1'+'%'*128).parse()
                Parser('1'+'%'*64+'+1'+'%'*64).parse()
                Parser('1'+'%'*64+'+'+'('*64+'2'+')'*64).parse()
                # Precedent invalidation: editing A2 updates cached =A2% in B6
                apply(cells=[{'row':2,'col':1,'source':'7.25'}])
                self.assertEqual(book.read('Sheet1',{'r1':6,'r2':6,'c1':2,'c2':2})['cells'][0]['value'],0.0725)
                apply(cells=[{'row':2,'col':1,'source':'6.99'}])
                # XLSX and ODS round-trip of formulas containing %
                snap=book.read('Sheet1',{'r1':1,'r2':6,'c1':1,'c2':2})
                for fmt,(export,preview) in (('xlsx',(xlsx_export,xlsx_preview)),('ods',(ods_export,ods_preview))):
                    reviewed=preview(export(snap,{}))
                    self.assertTrue(reviewed['can_import'],reviewed)
                    imported_by_pos={(c['row'],c['col']):c for c in reviewed['cells']}
                    for r in range(1,7):
                        self.assertEqual(imported_by_pos[r,2]['kind'],'formula',(fmt,r))
                    self.assertIn('6.99%',imported_by_pos[1,2]['source'])
                    self.assertIn('%',imported_by_pos[5,2]['source'])
                    with closing(Workbook(Path(temp)/f'roundtrip-{fmt}.dhwb',create=True)) as rebook:
                        rebook.mutate({'action':'edit','operation_id':'rt','expected_state':rebook.state(),
                                       'cells':[{'row':c['row'],'col':c['col'],'source':c['source'],'kind':c['kind']} for c in reviewed['cells']]})
                        recells={(c['row'],c['col']):c for c in rebook.read('Sheet1',{'r1':1,'r2':6,'c1':1,'c2':2})['cells']}
                        self.assertEqual(recells[1,2]['value'],0.0699)
                        self.assertAlmostEqual(recells[2,2]['value'],23766.0,places=12)
                        self.assertEqual(recells[3,2]['value'],-0.0699)
                        self.assertEqual(recells[4,2]['value'],0.0699)
                        self.assertAlmostEqual(recells[5,2]['value'],0.005,places=12)
                        self.assertEqual(recells[6,2]['value'],0.0699)
                # Unparenthesized Calc-style OpenFormula import
                self.assertEqual(ods_to_native('of:=6.99%'),'=6.99%')
                self.assertEqual(ods_to_native('of:=[.A1]*6.99%'),'=A1*6.99%')
                self.assertEqual(ods_to_native('of:=[.A1]%'),'=A1%')
                self.assertEqual(ods_to_native('of:=SUM(10%;20%)'),'=SUM(10%,20%)')
                # Formula reference transforms and projection preserve %
                self.assertEqual(translate('=A1*6.99%+B1%',1,2),'=C2*6.99%+D2%')
                self.assertEqual(transform_structure('=A1%+SUM(A1:A2)%','Sheet1','Sheet1','row',1,1),('=A2%+SUM(A2:A3)%',0))
                self.assertEqual(transform_structure('=A1:B2%','Sheet1','Sheet1','row',1,2,delete=True),('=#REF!%',1))
                self.assertEqual(transform_structure('=(A1:B2)%','Sheet1','Sheet1','row',1,2,delete=True),('=(#REF!)%',1))
                self.assertEqual(move_references('=A1%','Sheet1','Sheet1',(1,1,1,1),2,1),'=B3%')
                self.assertEqual(rename_sheet_references('=Rates!A1%','Rates','APR'),"='APR'!A1%")
                self.assertEqual(delete_sheet_references('=Rates!A1%','Sheet1','Rates'),('=#REF!%',1))
                self.assertEqual(projected_formula('=A1%','Sheet1',{1:2},{1:3}),'=C2%')

    def test_stale_v1_cached_percent_formula_error_recomputes_on_reopen(self):
        from datahorizon.calculation_freshness import CALCULATION_VERSION, ensure_digests
        from datahorizon.formula import FormulaError
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'stale-percent-formula.dhwb'
            with closing(Workbook(path,create=True)) as book:
                sheet=book.sheet('Sheet1')
                book.mutate({'action':'edit','operation_id':'seed','expected_state':book.state(),
                             'cells':[{'row':1,'col':1,'source':'=6.99%'}]})
                book.db.execute('BEGIN IMMEDIATE')
                ensure_digests(book.store,book.db,[(sheet,0)])
                book.store.write([((sheet,1,1),FormulaError('#VALUE!','Unsupported syntax near %'),())])
                book.db.execute('COMMIT')
                expected_digest=book.store.digest(sheet,0)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('UPDATE dh_calc_meta SET calculation_version=1 WHERE singleton=1')
            with closing(Workbook(path)) as reopened:
                self.assertEqual(reopened.store.digest(sheet,0),expected_digest)
                self.assertEqual(reopened.store.calculation_version(),CALCULATION_VERSION)
                self.assertEqual(reopened.store.result((sheet,1,1)),(False,None))
                cell=reopened.read('Sheet1',{'r1':1,'r2':1,'c1':1,'c2':1})['cells'][0]
                self.assertEqual(cell['source'],'=6.99%')
                self.assertEqual(cell['value'],0.0699)
                self.assertEqual(cell['display'],'0.0699')
