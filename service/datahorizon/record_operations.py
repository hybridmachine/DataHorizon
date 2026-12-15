# SPDX-License-Identifier: GPL-3.0-only
"""Snapshot-reviewed record bulk editing and referent-preserving projection export."""
from contextlib import contextmanager
import json
import time
from .calculation_wait import wait_and_pin
from .engine import EVALUATED,copied_formula,require,integer,encoded,typed,display,EngineError,sql_deadline
from .styles import sheet_styles_index
from . import records
from .formula import CELL_ERRORS,Parser,ADDRESS,split_ref,address,FormulaError
from .formulas.parser import scoped_nodes
from .temporal import Temporal,KINDS


def _declared_scope(book,request):
    sheet=book.sheet(request.get('sheet','Sheet1'));identifier=request.get('id')
    payload=next((p for s,i,p in records.objects(book) if (s,i)==(sheet,identifier)),None)
    require(payload is not None,'LIST_NOT_FOUND','Declared list is unavailable',404)
    spec=payload['spec']
    return [(sheet,spec['r1'],spec['c1'],spec['r2'],spec['c2'])]


@contextmanager
def snapshot(book,request,*,cancel_event=None):
    deadline=time.monotonic()+2
    with wait_and_pin(
        book,
        lambda b:_declared_scope(b,request),
        deadline=deadline,
        expected_state=request.get('expected_state'),
        cancel_event=cancel_event,
        stale_message='Review current record targets',
    ) as calc:
        yield calc,max(deadline,time.monotonic()+2)


def projection(book,request,*,calc=None,deadline=None):
    sheet=book.sheet(request.get('sheet','Sheet1'));identifier=request.get('id')
    payload=next((p for s,i,p in records.objects(book) if (s,i)==(sheet,identifier)),None)
    require(payload is not None,'LIST_NOT_FOUND','Declared list is unavailable',404)
    spec={**payload['spec'],**{key:request[key] for key in ('sort','filters') if key in request}}
    calc=book.calculator(seconds=2) if calc is None else calc
    deadline=time.monotonic()+2 if deadline is None else deadline
    result=book._list_rows(sheet,spec,calc,deadline)
    excluded=request.get('exclude_rows',[]);require(isinstance(excluded,list) and len(excluded)<=1024,'LIMIT','At most 1,024 excluded rows')
    for row in excluded:integer(row,1,1048576,'excluded row')
    selected=set(result['rows'])-set(excluded);lookup={item['row']:item for item in payload['rows']}
    result.update(state=book.state(),sheet=sheet,sheet_name=book.db.execute('SELECT name FROM sheets WHERE id=?',(sheet,)).fetchone()[0],id=identifier,spec=spec,verified=payload['fingerprint']==records.digest(book,sheet,payload['spec']) and (sheet,identifier) not in book.unverified_records,
                  records=[lookup[row] for row in result['rows'] if row in selected and row in lookup])
    return result


def review(book,request,*,cancel_event=None):
    with snapshot(book,request,cancel_event=cancel_event) as (calc,deadline):
        with sql_deadline(book.db,deadline,cancel_event=cancel_event):
            result=projection(book,request,calc=calc,deadline=deadline);require(len(encoded(result).encode())<=4*1024*1024,'READ_LIMIT','Record review exceeds 4 MiB');return result


def columns(spec,request):
    result=request.get('columns',list(range(spec['c1'],spec['c2']+1)))
    require(isinstance(result,list) and result and all(type(c) is int for c in result) and len(set(result))==len(result),'INVALID_ARGUMENT','Choose unique source columns')
    for col in result:integer(col,spec['c1'],spec['c2'],'source column')
    return result


def _check_projected_spills(sheet, rows, cols, spilled_cells):
    """Formula writers omit spill children. Their offsets must survive compression."""
    rowmap = {r: i for i, r in enumerate(rows)}
    colmap = {c: i for i, c in enumerate(cols)}
    for (sid, r, c), ((_, ar, ac), _) in spilled_cells.items():
        if sid != sheet:
            continue
        anchor = ar in rowmap and ac in colmap
        child = r in rowmap and c in colmap
        if anchor or child:
            require(anchor and child and rowmap[r] - rowmap[ar] == r - ar
                    and colmap[c] - colmap[ac] == c - ac, "UNSUPPORTED_FORMULA",
                    f"Projection splits or reorders the spill at {address(ar, ac)}; choose values")


def copy(book,request,*,cancel_event=None,export_mode=None):
    with snapshot(book,request,cancel_event=cancel_event) as (calc,deadline):
        with sql_deadline(book.db,deadline,cancel_event=cancel_event):
            result=projection(book,request,calc=calc,deadline=deadline);require(result['verified'],'UNVERIFIED_RECORDS','Reconcile declared records before copying',409)
            cols=columns(result['spec'],request);rows=[item['row'] for item in result['records']]
            if request.get('include_header',False) and result['spec']['header']:rows.insert(0,result['spec']['r1'])
            mode=request.get('mode','all');require(mode in ('all','values','formats'),'INVALID_ARGUMENT','Unsupported record copy mode')
            fixed_anchors = {(area.r1, area.c1) for area in book.fixed_arrays
                             if area.sheet == result["sheet"] and any(area.r1 <= r <= area.r2 for r in rows)
                             and any(area.c1 <= c <= area.c2 for c in cols)}
            require(mode != "all" or export_mode == "values" or not fixed_anchors, "FIXED_ARRAY_EXPORT",
                    "Copy fixed array records as values or formats", 409)
            if mode!='formats':
                calc.ensure_spills(result['sheet'])
            rec_style_idx=sheet_styles_index(book.db,result['sheet']) if mode!='formats' else None
            from . import attachments
            att_map=attachments.cell_attachments_in(book.db,result['sheet'],rows,min(cols),max(cols),deadline) if (mode=='all' and rows and cols) else {}
            matrix=[];size=len(encoded(result).encode())
            for row in rows:
                line=[]
                for col in cols:
                    require(time.monotonic()<=deadline,'TIMEOUT','Record copy exceeded its budget')
                    raw=book.raw(result['sheet'],row,col)
                    spilled=calc.spilled_cells.get((result['sheet'],row,col)) if mode!='formats' else None
                    cell_atts=att_map.get((row,col)) if mode=='all' else None
                    if raw is None:
                        if spilled is not None:
                            _,ar,ac=spilled[0];sp_val=spilled[1]
                            cell=dict(row=row,col=col,source='',input_kind='spilled',kind='spilled',style={},spill_origin=address(ar,ac))
                            if isinstance(sp_val,FormulaError):
                                require(mode!='values','CALCULATION_ERROR','Values copy cannot discard formula errors')
                                cell.update(value=None,display=sp_val.code,calculation='error')
                            else:
                                sp_eff=rec_style_idx.effective(row,col,{})[0] if rec_style_idx is not None else {}
                                cell.update(value=sp_val,display=display(sp_val,sp_eff),calculation='current')
                                if isinstance(sp_val,Temporal):cell['value_kind']=sp_val.kind
                            if cell_atts:
                                attachments.attach_to_cell(cell,cell_atts,preview=False,full_text_len=0)
                        elif cell_atts:
                            cell=dict(row=row,col=col,source='',input_kind='auto',kind='blank',style={},value=None,display='',calculation='current')
                            if not attachments.attach_to_cell(cell,cell_atts,preview=False,full_text_len=0):
                                cell={}
                        else:
                            cell={}
                    else:
                        item=typed(raw);cell=dict(row=row,col=col,source=raw['source'],input_kind=raw['kind'],kind=item['kind'],style=item['style'])
                        if mode!='formats':
                            eff_style=rec_style_idx.effective(row,col,item['style'])[0] if rec_style_idx is not None else item['style']
                            if item['kind'] in ('blank','null') and spilled is not None:
                                _,ar,ac=spilled[0];sp_val=spilled[1]
                                cell.update(source='',input_kind='spilled',kind='spilled',spill_origin=address(ar,ac))
                                if isinstance(sp_val,FormulaError):
                                    require(mode!='values','CALCULATION_ERROR','Values copy cannot discard formula errors')
                                    cell.update(value=None,display=sp_val.code,calculation='error')
                                else:
                                    cell.update(value=sp_val,display=display(sp_val,eff_style),calculation='current')
                                    if isinstance(sp_val,Temporal):cell['value_kind']=sp_val.kind
                            elif item['kind']=='error':
                                cell.update(value=None,display=item['source'],error=item['source'],calculation='current')
                            else:
                                try:
                                    value=calc.cell(result['sheet'],row,col) if item['kind'] in EVALUATED else item['value']
                                    cell.update(value=value,display=display(value,eff_style),calculation='current')
                                    if isinstance(value,Temporal):cell['value_kind']=value.kind
                                except FormulaError as error:
                                    require(mode!='values','CALCULATION_ERROR','Values copy cannot discard formula errors')
                                    cell.update(value=None,display=error.code,calculation='error')
                        if cell_atts:
                            full_len=len(item['value']) if item['kind']=='text' else 0
                            attachments.attach_to_cell(cell,cell_atts,preview=False,full_text_len=full_len)
                    if fixed_anchors and export_mode != "values":
                        if (row, col) in fixed_anchors:
                            cell.update(source="", source_omitted=True, fixed_array_member=True)
                        elif spilled and spilled[0][1:] in fixed_anchors:
                            cell["fixed_array_member"] = True
                    size+=len(encoded(cell).encode());require(size<=4*1024*1024,'READ_LIMIT','Record copy exceeds 4 MiB');line.append(cell)
                matrix.append(line)
            if export_mode == "formulas":
                _check_projected_spills(result["sheet"], rows, cols, calc.spilled_cells)
            result.update(rows=matrix,source_rows=rows,source_columns=cols)
            require(len(encoded(result).encode())<=4*1024*1024,'READ_LIMIT','Record snapshot exceeds 4 MiB');return result


def edit(book,request):
    sheet=book.sheet(request.get('sheet','Sheet1'));identifier=request.get('id')
    payload=next((p for s,i,p in records.objects(book) if (s,i)==(sheet,identifier)),None)
    require(payload is not None,'LIST_NOT_FOUND','Declared list is unavailable',404)
    require(payload['fingerprint']==records.digest(book,sheet,payload['spec'],book.deadline,cancel_event=book.cancel_event) and (sheet,identifier) not in book.unverified_records,'UNVERIFIED_RECORDS','Reconcile records before editing',409)
    ids=request.get('record_ids');require(isinstance(ids,list) and ids and all(isinstance(i,str) for i in ids) and len(set(ids))==len(ids),'INVALID_ARGUMENT','Provide reviewed unique record IDs')
    lookup={item['id']:item['row'] for item in payload['rows']};require(all(i in lookup for i in ids),'STALE_RECORDS','A reviewed record no longer exists',409)
    cols=columns(payload['spec'],request);require(len(ids)*len(cols)<=10000,'LIMIT','Record edit exceeds 10,000 cells')
    mode=request.get('mode','all');require(mode in ('all','values','formats','clear'),'INVALID_ARGUMENT','Unsupported record edit mode')
    matrix=request.get('rows',[]);repeat=request.get('repeat',False);require(type(repeat) is bool,'INVALID_ARGUMENT','repeat must be Boolean')
    if mode!='clear':require(isinstance(matrix,list) and len(matrix)==(1 if repeat else len(ids)) and all(isinstance(row,list) and len(row)==len(cols) for row in matrix),'INVALID_ARGUMENT','Clipboard dimensions must match reviewed records/columns')
    edits=[]
    att_targets=[]
    for index,identifier in enumerate(ids):
        row=lookup[identifier]
        for offset,col in enumerate(cols):
            cell=dict(row=row,col=col)
            if mode=='clear':
                scope=request.get('clear_scope','contents');require(scope in ('contents','formats','all'),'INVALID_ARGUMENT','Unsupported clear scope')
                cell.update({'clear':True} if scope=='all' else {'style':{},'replace_style':True} if scope=='formats' else {'clear_input':True})
            else:
                value=matrix[0 if repeat else index][offset];require(isinstance(value,dict),'INVALID_ARGUMENT','Clipboard cells must be objects')
                if mode=='all':
                    require(not value.get("fixed_array_member"), "FIXED_ARRAY_CONFLICT",
                            "Copy fixed array records as values or formats", 409)
                    att_targets.append((row,col,value))
                if mode=='all' and not value:cell['clear']=True
                elif mode=='values' and (not value or value.get('kind')=='blank'):cell['clear_input']=True
                else:
                    if mode!='formats':
                        require(not value.get('value_omitted') and (mode=='values' or not value.get('source_omitted')),
                                'INCOMPLETE_CLIPBOARD','Full source/value cells are required')
                        source=value.get('source','');kind=value.get('input_kind',value.get('kind','text'))
                        if mode=='values':
                            require(value.get('calculation')=='current' and 'value' in value,'CALCULATION_ERROR','Values paste requires calculated current values')
                            if value.get('kind')=='error' or value.get('input_kind')=='error':
                                err_code=value.get('error',value.get('source'))
                                require(isinstance(err_code,str) and err_code.upper() in CELL_ERRORS,'INVALID_ARGUMENT','Invalid error value in clipboard')
                                kind='error';source=err_code.upper()
                            else:
                                scalar=value['value'];require(isinstance(scalar,(str,int,float,bool,type(None))),'INVALID_ARGUMENT','Values must be scalar');kind=value.get('value_kind') if value.get('value_kind') in KINDS else 'null' if scalar is None else 'boolean' if type(scalar) is bool else 'number' if type(scalar) in (int,float) else 'text'
                                source='' if scalar is None else 'TRUE' if scalar is True else 'FALSE' if scalar is False else str(scalar)
                        elif kind in ('auto','formula') and isinstance(source,str) and source.startswith('='):
                            origin_row=integer(value.get('row',row),1,1048576,'origin row');origin_col=integer(value.get('col',col),1,16384,'origin column')
                            source=copied_formula(source,row-origin_row,col-origin_col)
                        if value.get('kind')=='blank' or kind=='blank':cell['clear_input']=True
                        else:cell.update(source=source,kind=kind)
                    if mode!='values':cell.update(style=value.get('style',{}),replace_style=True)
            edits.append(cell)
    att_mode='edit' if mode=='clear' else 'values' if mode=='values' else 'none'
    rt_cleared=book.apply_edit(sheet,edits,preserve_inputs=True,copied=True,attachment_mode=att_mode)
    if mode=='all' and att_targets:
        book._apply_paste_attachments(sheet,att_targets)
    return {'rich_text_cleared':rt_cleared} if rt_cleared else {}


def _projected_formula(source,sheet,rows,cols,sheet_id=None):
    parser = Parser(source[1:], track_spans=True)
    changes = []
    for node, env in scoped_nodes(parser.parse()):
        if node[0] in ("call", "name"):
            # Even an unchanged address string or displacement can now point
            # to a different record. Include callbacks passed as bare names.
            fn = node[1].upper()
            require(fn in env or fn not in ("INDIRECT", "OFFSET"), "UNSUPPORTED_FORMULA",
                    f"Cannot preserve dynamic {fn} references in a record projection; choose values")
        elif node[0]=='range':
            require(node[2][0]==node[3][0]=='ref','UNSUPPORTED_FORMULA','Projection needs ordinary rectangular ranges')
            _,r1,c1=split_ref(node[2][1]);_,r2,c2=split_ref(node[3][1]);r1,r2=sorted((r1,r2));c1,c2=sorted((c1,c2))
            require(all(r in rows for r in range(r1,r2+1)) and all(c in cols for c in range(c1,c2+1)),'UNSUPPORTED_FORMULA','A referenced range includes excluded records/columns; choose values')
            require(all(rows[r]==rows[r1]+r-r1 for r in range(r1,r2+1)) and all(cols[c]==cols[c1]+c-c1 for c in range(c1,c2+1)),'UNSUPPORTED_FORMULA','Projection would change referenced range order; choose values')
        elif node[0]=='ref':
            name,row,col=split_ref(node[1]);require(name is None or name==sheet_id or name.translate(str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'))==sheet.translate(str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')),'UNSUPPORTED_FORMULA','Cross-sheet referents are outside this projection')
            require(row in rows and col in cols,'UNSUPPORTED_FORMULA','A formula references an excluded cell; choose values')
            parts=ADDRESS.fullmatch(node[1].rsplit('!',1)[-1]);new=f'{parts[1]}{address(rows[row],cols[col])}'
            if parts[3]:new=new[:-len(str(rows[row]))]+'$'+str(rows[row])
            begin,end=parser.spans[id(node)];changes.append((begin+1,end+1,new))
    for begin,end,new in sorted(changes,reverse=True):source=source[:begin]+new+source[end:]
    return source


def projected_formula(source,sheet,rows,cols,sheet_id=None):
    try:return _projected_formula(source,sheet,rows,cols,sheet_id)
    except FormulaError as error:raise EngineError('UNSUPPORTED_FORMULA',str(error)) from error


def export(book,format,request,*,cancel_event=None):
    from .interchange import xlsx_export
    from .ods import ods_export
    require(format in ('xlsx','ods'),'INVALID_ARGUMENT','Record formula export supports XLSX/ODS')
    mode=request.get('mode','formulas');require(mode in ('formulas','values'),'INVALID_ARGUMENT','Choose formulas or values')
    result=copy(book,{**request,'mode':'all','include_header':request.get('include_header',True)},
                cancel_event=cancel_event,export_mode=mode)
    rowmap={row:i for i,row in enumerate(result['source_rows'],1)};colmap={col:i for i,col in enumerate(result['source_columns'],1)}
    sheet=result['sheet_name'];cells=[]
    for r,line in enumerate(result['rows'],1):
        for c,original in enumerate(line,1):
            if not original:continue
            cell={**original,'row':r,'col':c}
            if mode=='formulas' and cell['kind']=='formula':cell['source']=projected_formula(cell['source'],sheet,rowmap,colmap,result['sheet'])
            cells.append(cell)
    snapshot=dict(state=result['state'],range=[1,1,len(rowmap),len(colmap)],cells=cells)
    require(bool(rowmap),'NO_RESULTS','No records to export')
    exported=(xlsx_export if format=='xlsx' else ods_export)(snapshot,dict(mode=mode))
    scope = 'Declared records exported in reviewed order. Native record IDs remain in the source.'
    if mode == 'formulas':
        scope += ' Unsupported or excluded references block formula export.'
    exported['scope_lines'][0] = exported['report'][0] = scope
    return exported
