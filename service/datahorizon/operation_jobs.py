# SPDX-License-Identifier: GPL-3.0-only
"""Disk-staged, explicitly reviewed jobs with durable per-batch receipts."""
from contextlib import closing,contextmanager
import csv
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from .calculation_wait import SnapshotStoredCalculator, wait_before_readonly_snapshot
from .engine import ANSWERS,operation_fingerprint,EngineError,encoded,require,integer,boolean,typed,edited,validate_style,rectangle,display,sql_deadline,list_sort_key
from .styles import sheet_styles_index
from .formula import FormulaError
from .temporal import Temporal,utc_clock
from .csv_import import preview_csv,ENCODINGS,COLUMN_TYPES
from .conversion import PROFILES
from .private_copy import busy

MAX_RESULT_BYTES = 64 * 1024 * 1024
PROGRESS_SECONDS = .25

JOURNAL='''CREATE TABLE meta(singleton INTEGER PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE cells(seq INTEGER PRIMARY KEY,row INTEGER,col INTEGER,payload TEXT NOT NULL,UNIQUE(row,col));
CREATE TABLE attempts(id TEXT PRIMARY KEY,start INTEGER,count INTEGER,request TEXT NOT NULL,result TEXT);
CREATE TABLE results(seq INTEGER PRIMARY KEY,payload TEXT NOT NULL,k0r,k0v,k1r,k1v,k2r,k2v,k3r,k3v,k4r,k4v,k5r,k5v,k6r,k6v,k7r,k7v);'''


class OperationJobs:
    def __init__(self,book):
        self.book=book;self.root=book.path.parent/('.'+book.path.name+'.dhjobs');self.lock=threading.RLock();self.active={};self.known={};self.stopping=False

    def path(self,identifier):
        require(isinstance(identifier,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',identifier),'INVALID_JOB','Job ID needs 1–64 ASCII letters/digits/_/-')
        return self.root/(identifier+'.sqlite')

    @contextmanager
    def journal(self,identifier):
        path=self.path(identifier);require(path.is_file(),'JOB_NOT_FOUND','Operation journal is unavailable',404)
        with closing(sqlite3.connect(path,timeout=1)) as db:
            meta=json.loads(db.execute('SELECT payload FROM meta WHERE singleton=1').fetchone()[0])
            require(type(meta.get('version')) is int and meta['version'] in (1,2) and meta.get('workbook')==self.book.id and meta.get('identity')==list(self.book.file_identity),'JOB_CONFLICT','Unsupported journal version or another native file',409)
            if meta['version']==2:
                require(isinstance(meta.get('execution_id'),str) and re.fullmatch('[0-9a-f]{32}',meta['execution_id']),'JOB_CONFLICT','Invalid journal execution identity',409)
            yield db,meta

    @staticmethod
    def save(db,meta):db.execute('UPDATE meta SET payload=? WHERE singleton=1',(encoded(meta),))

    def create(self,request):
        require(isinstance(request,dict) and len(encoded(request).encode())<=65536,'INVALID_JOB','Job options must be an object of at most 64 KiB')
        batch_size=integer(request.get('batch_size',1000),1,1000,'batch_size')
        if 'source_path' in request:
            require(isinstance(request['source_path'],str) and bool(request['source_path']),'INVALID_JOB','CSV source_path must be nonempty Text')
            integer(request.get('row',1),1,1048576,'row');integer(request.get('col',1),1,16384,'col');boolean(request.get('header',False),'header')
        identifier=request.get('job_id');path=self.path(identifier);kind=request.get('action','edit');mode=request.get('mode','atomic')
        require(kind in ('edit','find','list') and mode in ('atomic','batches'),'INVALID_JOB','Choose edit/find/list and atomic/batches')
        if 'source_path' in request:
            require(kind=='edit','INVALID_JOB','CSV source_path applies only to edit jobs')
            require(isinstance(request.get('encoding','utf-8-sig'),str) and request.get('encoding','utf-8-sig') in ENCODINGS,'INVALID_CSV_ENCODING','Unsupported CSV encoding')
            delimiter=request.get('delimiter',',');require(isinstance(delimiter,str) and len(delimiter)==1 and delimiter not in '\r\n\0"','INVALID_CSV','Invalid CSV delimiter')
            profile=request.get('locale','invariant');require(isinstance(profile,str) and profile in PROFILES,'INVALID_CONVERSION','Choose an explicit locale profile')
            types=request.get('column_types',{});require(isinstance(types,dict) and all(isinstance(c,str) and re.fullmatch('[1-9][0-9]{0,4}',c) and isinstance(t,str) and t in COLUMN_TYPES for c,t in types.items()),'INVALID_CSV_TYPES','Invalid explicit CSV column types')
        with self.book.lock:
            self.book.refresh();require(request.get('expected_state')==self.book.state(),'STALE_STATE','Review current job targets',409)
            sheet=self.book.sheet(request.get('sheet','Sheet1'));state=self.book.state()
        scope_count=0
        if kind!='edit':
            r1,c1,r2,c2=rectangle(request,100000);scope_count=(r2-r1+1)*(c2-c1+1);require(request.get('c2',request.get('c1',1))-request.get('c1',1)+1<=256,'LIMIT','Large read jobs support at most 256 source columns')
            boolean(request.get('header',False),'header')
            if kind=='find':
                require(isinstance(request.get('needle'),str) and bool(request['needle']),'INVALID_JOB','Find needs nonempty Text')
                require(request.get('field','source') in ('source','display'),'INVALID_JOB','Find field must be source/display')
            else:
                for name in ('sort','filters'):
                    items=request.get(name,[]);require(isinstance(items,list) and len(items)<=8,'INVALID_ARGUMENT','At most eight sort/filter criteria')
                    for item in items:
                        require(isinstance(item,dict),'INVALID_ARGUMENT','Criteria must be objects');integer(item.get('col'),c1,c2,'criteria column')
                        if name=='sort':boolean(item.get('descending',False),'descending')
                        else:
                            require(item.get('op') in ('=','<>','<','>','<=','>=','contains') and type(item.get('value')) in (str,int,float,bool,type(None)),'INVALID_ARGUMENT','Invalid filter comparison/value')
                            if 'value_kind' in item:
                                require(item['value_kind'] in ('date','time','datetime') and item['op']!='contains','INVALID_ARGUMENT','Invalid temporal filter')
                                try:Temporal(item.get('value'),item['value_kind'])
                                except ValueError as error:raise EngineError('INVALID_ARGUMENT',str(error)) from error
        fingerprint=hashlib.sha256(encoded(request).encode()).hexdigest()
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        with self.lock:
            require(not self.stopping,'SERVICE_STOPPING','Service is stopping',503)
            existing=path.exists()
            if existing:
                with self.journal(identifier) as (_,meta):require(meta['fingerprint']==fingerprint,'JOB_CONFLICT','Job ID has different inputs',409)
            else:
                require(len(list(self.root.glob('*.sqlite')))<4,'JOB_LIMIT','Release an old operation journal first',409)
                fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
                meta=dict(version=2,execution_id=uuid.uuid4().hex,job_id=identifier,workbook=self.book.id,identity=list(self.book.file_identity),fingerprint=fingerprint,action=kind,mode=mode,
                          sheet=sheet,expected_state=state,status='staging',phase='Staging',total=scope_count,bytes=0,next=0,committed_batches=0,attempt=0,plan_digest=None,
                          batch_size=batch_size,options=request,clock=utc_clock().isoformat(),processed=0,matches=0)
                with closing(sqlite3.connect(path)) as db,db:db.executescript(JOURNAL);db.execute('INSERT INTO meta VALUES(1,?)',(encoded(meta),))
        if existing:return self.view(identifier)
        if kind!='edit':return self.seal(identifier)
        if 'source_path' in request:self.launch(identifier,self.stage_csv)
        return self.view(identifier)

    def append(self,identifier,cells):
        require(isinstance(cells,list) and 0<len(cells)<=1000,'LIMIT','Upload 1–1,000 staged cells')
        prepared=[];size=0
        for item in cells:
            require(isinstance(item,dict) and not set(item)-{'row','col','source','kind','style','clear','clear_input','replace_style'},'INVALID_JOB','Unsupported staged edit field')
            integer(item.get('row'),1,1048576,'row');integer(item.get('col'),1,16384,'col')
            for flag in ('clear','clear_input','replace_style'):boolean(item.get(flag,False),flag)
            require(item.get('kind','auto') in ('auto','formula','text','number','boolean','null','error','date','time','datetime'),'INVALID_INPUT','Unknown staged input kind')
            if 'style' in item:validate_style(item['style'])
            if 'source' in item:typed(edited(None,{k:v for k,v in item.items() if k!='clear'}))
            payload=encoded(item);size+=len(payload.encode());prepared.append((item,payload))
        require(size<=1024*1024,'LIMIT','Upload chunks are at most 1 MiB')
        with self.lock,self.journal(identifier) as (db,meta),db:
            require(meta['status']=='staging' and meta['action']=='edit','JOB_SEALED','Only staging edit jobs accept data',409)
            require(meta['total']+len(cells)<= (10000 if meta['mode']=='atomic' else 100000) and meta['bytes']+size<=64*1024*1024,'LIMIT','Job exceeds its declared cell/64-MiB stage budget')
            try:
                db.executemany('INSERT INTO cells VALUES(?,?,?,?)',[(meta['total']+offset,item['row'],item['col'],payload) for offset,(item,payload) in enumerate(prepared)])
            except sqlite3.IntegrityError as error:raise EngineError('DUPLICATE_TARGET','Staged coordinates must be unique') from error
            meta['total']+=len(cells);meta['bytes']+=size;self.save(db,meta)
        return self.view(identifier)

    def seal(self,identifier):
        with self.lock,self.journal(identifier) as (db,meta),db:
            require(meta['status']=='staging','JOB_SEALED','Job is not staging',409)
            require('source_path' not in meta['options'] or meta.get('source_complete'),'JOB_STAGING','CSV staging must finish before review',409)
            require(meta['mode']=='atomic' or (meta['total']+meta['batch_size']-1)//meta['batch_size']<=1000,'LIMIT','At most 1,000 explicit batches per job')
            if meta['mode']=='atomic':require(meta['bytes']<=3*1024*1024,'LIMIT','Atomic job payload exceeds the ordinary request budget')
            digest=hashlib.sha256(encoded({k:meta[k] for k in ('action','mode','sheet','options','total')}).encode())
            for (payload,) in db.execute('SELECT payload FROM cells ORDER BY seq'):digest.update(payload.encode());digest.update(b'\n')
            meta.update(plan_digest=digest.hexdigest(),status='prepared',phase='Ready for explicit review');self.save(db,meta)
        return self.view(identifier)

    def view(self,identifier,offset=0,limit=100):
        integer(offset,0,100000,'offset');integer(limit,1,256,'limit')
        with self.lock:active=identifier in self.active;known=self.known.get(identifier)
        try:result=self.described(identifier,active,offset,limit)
        except sqlite3.OperationalError as error:
            # A job that saves to a slow disk locks its journal. It still runs, so its last answer holds.
            if known is None or not busy(error):raise
            return dict(known)
        with self.lock:
            if identifier in self.active and result['status'] in ('running','staging'):self.known[identifier]=dict(result)
        return result

    def described(self,identifier,active,offset,limit):
        with self.journal(identifier) as (db,meta):
            result={k:v for k,v in meta.items() if k not in ('options','fingerprint','identity')}
            if not active and (meta['status']=='running' or (meta['status']=='staging' and 'source_path' in meta['options'])):result['status']='interrupted'
            result['batches']=[dict(operation_id=i,start=s,count=c,receipt=json.loads(r) if r else None) for i,s,c,r in db.execute('SELECT id,start,count,result FROM attempts ORDER BY rowid')]
            result['plan']={k:v for k,v in meta['options'].items() if k not in ('job_id','expected_state')}
            result['preview']=[json.loads(p) for (p,) in db.execute('SELECT payload FROM cells ORDER BY seq LIMIT 8')]
            if meta['action']!='edit' and meta['status']=='completed':
                order=meta.get('order','seq')
                with sql_deadline(db,time.monotonic()+2):result['results']=[json.loads(p) for (p,) in db.execute('SELECT payload FROM results ORDER BY '+order+' LIMIT ? OFFSET ?',(limit,offset))]
                result['offset']=offset;result['has_more']=offset+limit<meta['matches']
            result['report']=['Staging never changes workbook inputs. Atomic edits use one ordinary transaction; explicit batches have separate durable receipts.',
                              'Cancellation retains committed batches. Unknown admitted writes are reconciled from native receipts, never automatically retried.',
                              'CSV stages default to Text unless explicit column types/profile were supplied. Read results are frozen snapshots with the recorded UTC clock.']
        if 'results' in result:
            with self.book.lock:
                require(not self.stopping,'SERVICE_STOPPING','Service is stopping',503)
                self.book.refresh();current=self.book.state()==meta['expected_state']
            if not current:result.pop('results');result.update(status='stale',phase='Input snapshot changed; results withheld')
        require(len(encoded(result).encode())<=4*1024*1024,'READ_LIMIT','Job page exceeds 4 MiB');return result

    def launch(self,identifier,function):
        with self.lock:
            require(not self.stopping and not any(t.is_alive() for _,t in self.active.values()),'JOB_BUSY','Another operation job is running',409)
            cancel=threading.Event()
            def run():
                try:function(identifier,cancel)
                except BaseException as error:
                    with self.journal(identifier) as (db,meta),db:
                        body=error.body if isinstance(error,EngineError) else dict(code='JOB_FAILED',message=str(error),outcome='rejected')
                        meta.update(status='cancelled' if body.get('code')=='CANCELLED' else 'failed',phase='Stopped; inspect batch receipts',error=body);self.save(db,meta)
                finally:
                    with self.lock:self.active.pop(identifier,None);self.known.pop(identifier,None)
            thread=threading.Thread(target=run,name='DataHorizonOperationJob',daemon=True);self.active[identifier]=(cancel,thread)
            try:self.view(identifier)  # Keeps this answer for a moment at which the journal is locked.
            except (EngineError,sqlite3.Error):pass
            thread.start()

    @staticmethod
    def checkpoint(cancel,deadline):
        require(not cancel.is_set(),'CANCELLED','Job cancellation confirmed; committed batches remain committed',409)
        require(time.monotonic()<=deadline,'TIMEOUT','Job exceeded its execution budget')

    def stage_csv(self,identifier,cancel):
        with self.journal(identifier) as (_,meta):options=meta['options']
        source=Path(options['source_path']).expanduser().resolve();require(source.is_file() and source.stat().st_size<=64*1024*1024,'LIMIT','CSV source must be a file of at most 64 MiB')
        encoding=options.get('encoding','utf-8-sig');require(encoding in ENCODINGS,'INVALID_CSV_ENCODING','Unsupported CSV encoding')
        delimiter=options.get('delimiter',',');require(isinstance(delimiter,str) and len(delimiter)==1 and delimiter not in '\r\n\0"','INVALID_CSV','Invalid CSV delimiter')
        deadline=time.monotonic()+300;total_bytes=0;row_offset=0;buffer=[];fields=0;width=None
        def flush():
            nonlocal row_offset,buffer,fields
            output=io.StringIO(newline='');csv.writer(output,delimiter=delimiter).writerows(buffer)
            text=output.getvalue();require(len(text.encode())<=1024*1024,'LIMIT','CSV staging row/chunk exceeds 1 MiB')
            preview=preview_csv({k:v for k,v in options.items() if k in ('column_types','locale') }|dict(csv=text,delimiter=delimiter,header=options.get('header',False) and row_offset==0))
            require(preview['can_import'],'INVALID_CONVERSION','CSV conversion failed at staged row '+str(row_offset+1)+': '+encoded(preview['conversion_issues'][:4]))
            inputs=preview.get('inputs',[[dict(source=value,kind='text') for value in row] for row in buffer])
            cells=[dict(item,row=options.get('row',1)+row_offset+r,col=options.get('col',1)+c) for r,row in enumerate(inputs) for c,item in enumerate(row)]
            self.append(identifier,cells);row_offset+=len(buffer);buffer=[];fields=0
        with source.open('r',encoding=encoding,newline='') as stream:
            def lines():
                nonlocal total_bytes
                while True:
                    self.checkpoint(cancel,deadline);line=stream.readline(1024*1024+1)
                    if not line:return
                    count=len(line.encode());total_bytes+=count;require(count<=1024*1024 and total_bytes<=64*1024*1024,'LIMIT','CSV decoded line/total exceeds 1/64 MiB');yield line
            for row in csv.reader(lines(),delimiter=delimiter,strict=True):
                if width is None:width=len(row)
                require(bool(width) and len(row)==width and width<=1000,'INVALID_CSV','Large CSV staging requires rectangular rows of at most 1,000 fields')
                if fields+len(row)>1000:flush()
                buffer.append(row);fields+=len(row)
                if fields==1000:flush()
            if buffer:flush()
        with self.journal(identifier) as (db,meta),db:meta['source_complete']=True;self.save(db,meta)
        self.seal(identifier)

    def recover(self,identifier,resolve_conflicts=False):
        with self.journal(identifier) as (db,meta),db:
            for operation,start,count,request in db.execute('SELECT id,start,count,request FROM attempts WHERE result IS NULL ORDER BY rowid').fetchall():
                try:receipt=self.book.recorded_operation(operation,operation_fingerprint(json.loads(request)))
                except EngineError as error:
                    receipt=error.body
                    if resolve_conflicts and error.body.get('code')=='OPERATION_ID_REUSED':
                        # Explicit reviewed resume can prove this request never owned
                        # an immutable native receipt. Preserve both images as evidence;
                        # this is not a rolled-back native operation.
                        self.book.verify_file();self.book.db.execute('BEGIN IMMEDIATE')
                        try:
                            original=self.book.db.execute('SELECT fingerprint,result FROM operations WHERE id=?',(operation,)).fetchone()
                            if original and original[0]!=operation_fingerprint(json.loads(request)):
                                conflict=dict(operation_id=operation,outcome='not_admitted',code='OPERATION_ID_REUSED',message='A different request owns this native receipt',original_receipt=json.loads(original[1]),original_fingerprint=original[0])
                                db.execute('UPDATE attempts SET result=? WHERE id=?',(encoded(conflict),operation))
                                continue
                        finally:self.book.db.execute('ROLLBACK')
                if receipt is None or receipt.get('outcome') not in ('committed','rolled_back') or receipt.get('operation_id')!=operation:meta.update(status='unknown',phase='Missing receipt is not proof of rollback',pending_operation=operation);self.save(db,meta);return False
                db.execute('UPDATE attempts SET result=? WHERE id=?',(encoded(receipt),operation))
                if receipt['outcome']=='committed':meta['next']=max(meta['next'],start+count);meta['committed_batches']+=1
            meta.pop('pending_operation',None)
            self.save(db,meta);return True

    def start(self,identifier,request,resume=False):
        # What the batch asked at which the job stopped, for example how its views change. Only that batch gets the answer.
        answers={key:request[key] for key in ANSWERS if key in request}
        require(resume or not answers,'INVALID_ARGUMENT','Only resume takes an answer: start the job, and answer when it asks')
        if 'view_review' in answers:
            from .saved_views import parse_fixes
            parse_fixes({},answers['view_review'])
        with self.lock:require(not self.stopping and not self.active,'JOB_BUSY','Wait for the active operation job to stop before execution',409)
        with self.book.lock:
            self.book.refresh()
            # Validate explicit review before recovery may classify a legacy collision.
            with self.journal(identifier) as (_,review):
                require('execution_id' not in request or (isinstance(request['execution_id'],str) and re.fullmatch('[0-9a-f]{32}',request['execution_id']) and request['execution_id']==review.get('execution_id')),'STALE_PLAN','Job execution identity changed; inspect again',409)
                require(review['action']!='edit' or not self.book.readonly,'READ_ONLY','Open the native file writable before executing an edit job',403)
                require(request.get('expected_state')==self.book.state() and request.get('plan_digest')==review['plan_digest'] and review['plan_digest'] is not None,'STALE_PLAN','Review the sealed plan and current workbook before execution',409)
            require(self.recover(identifier,resolve_conflicts=resume),'OUTCOME_UNKNOWN','Reconcile the pending native operation before resuming',409)
            with self.journal(identifier) as (db,meta),db:
                require(meta['action']!='edit' or not self.book.readonly,'READ_ONLY','Open the native file writable before executing an edit job',403)
                require(db.execute('SELECT count(*) FROM attempts').fetchone()[0]<1000,'LIMIT','Job has exhausted 1,000 admitted attempts')
                require(request.get('expected_state')==self.book.state() and request.get('plan_digest')==meta['plan_digest'] and meta['plan_digest'] is not None,'STALE_PLAN','Review the sealed plan and current workbook before execution',409)
                require(meta['status'] in (('prepared','cancelled','failed','interrupted','stale','running','unknown') if resume else ('prepared',)),'INVALID_JOB_STATE','Use explicit resume for partially executed jobs',409)
                require(resume or meta['expected_state']==self.book.state(),'STALE_STATE','Inputs changed during staging; review and explicitly resume',409)
                if meta['version']==1:meta.update(version=2,execution_id=uuid.uuid4().hex)
                require(meta['action']=='edit' or not answers,'INVALID_ARGUMENT','A job that reads asks nothing')
                previous=meta['status'];error=meta.pop('error',None);meta.update(status='running',phase='Executing',expected_state=self.book.state(),attempt=meta['attempt']+1);self.save(db,meta)
            try:self.launch(identifier,lambda identifier,cancel:self.execute(identifier,cancel,answers))
            except EngineError:
                with self.journal(identifier) as (db,meta),db:meta.update(status=previous,**({} if error is None else dict(error=error)));self.save(db,meta)
                raise
        return self.view(identifier)

    def committed(self,db,meta,operation,receipt,count):
        db.execute('UPDATE attempts SET result=? WHERE id=?',(encoded(receipt),operation));meta['next']+=count;meta['committed_batches']+=1;meta['expected_state']=receipt['state'];meta['processed']=meta['next'];self.save(db,meta)

    def execute(self,identifier,cancel,answers=None):
        with self.journal(identifier) as (_,meta):kind=meta['action']
        if kind!='edit':return self.read_job(identifier,cancel)
        deadline=time.monotonic()+300
        while True:
            with self.book.lock,self.journal(identifier) as (db,meta):
                if meta['next']>=meta['total']:
                    with db:meta.update(status='completed',phase='All declared batches committed');self.save(db,meta)
                    return
                self.checkpoint(cancel,deadline)
                self.book.refresh();require(meta['expected_state']==self.book.state(),'STALE_STATE','Inputs changed between batches; committed receipts are retained',409)
                count=meta['total'] if meta['mode']=='atomic' else meta['batch_size']
                cells=[json.loads(payload) for (payload,) in db.execute('SELECT payload FROM cells WHERE seq>=? ORDER BY seq LIMIT ?',(meta['next'],count))]
                require(db.execute('SELECT count(*) FROM attempts').fetchone()[0]<1000,'LIMIT','At most 1,000 admitted attempts per job')
                operation='job-'+meta['execution_id']+'-'+str(meta['next'])+'-'+str(meta['attempt'])
                request=dict(action='edit',operation_id=operation,expected_state=self.book.state(),sheet=meta['sheet'],cells=cells,label='Operation job '+identifier,**(answers or {}))
                answers=None
                self.checkpoint(cancel,deadline)
                with db:db.execute('INSERT INTO attempts VALUES(?,?,?,?,NULL)',(operation,meta['next'],len(cells),encoded(request)))
                try:receipt=self.book.mutate(request,cancel_event=cancel)
                except EngineError as error:
                    with db:
                        unknown=error.body.get('outcome')=='unknown'
                        if not unknown:db.execute('UPDATE attempts SET result=? WHERE id=?',(encoded({key:value for key,value in error.body.items() if key!='review'}),operation))  # The job's error has the review.
                        meta.update(status='unknown' if unknown else 'cancelled' if error.body.get('code')=='CANCELLED' else 'failed',error=error.body,phase='Stopped; committed batches retained');self.save(db,meta)
                    return
                with db:self.committed(db,meta,operation,receipt,len(cells))

    def read_job(self,identifier,cancel):
        with self.journal(identifier) as (_,meta):options=meta['options']
        r1,c1,r2,c2=rectangle(options,100000);keys=options.get('sort',[])
        require(isinstance(keys,list) and len(keys)<=8,'INVALID_ARGUMENT','At most eight sort keys')
        for key in keys:
            require(isinstance(key,dict),'INVALID_ARGUMENT','Sort keys must be objects');integer(key.get('col'),c1,c2,'sort column');boolean(key.get('descending',False),'descending')
        if meta['action']=='find':
            field=options.get('field','source');require(field in ('source','display'),'INVALID_JOB','Find field must be source/display')
        else:
            field='display'
        needs_values=(meta['action']=='list') or (field=='display')
        destination=self.root/(identifier+'.snapshot-'+uuid.uuid4().hex+'.dhwb')
        deadline=time.monotonic()+60;matches=processed=size=0;clock=datetime.fromisoformat(meta['clock']);saved=time.monotonic()

        def _run_read(source,db,meta,*,session_snap=None,unserved_snap=frozenset(),use_main_store=False,worker_idle=False):
            nonlocal size,matches,processed
            with db:db.execute('DELETE FROM results')
            def progress():
                # Nobody can read the journal during a commit, which waits for the disk. Leave time between two of them.
                nonlocal saved
                if time.monotonic()-saved<PROGRESS_SECONDS:return
                meta.update(processed=processed,matches=matches);self.save(db,meta);db.commit();saved=time.monotonic()
            def make_calc():
                if use_main_store:
                    return SnapshotStoredCalculator(
                        source,
                        pinned_state=source.state(),
                        session_snap=session_snap,
                        unserved_snap=unserved_snap,
                        use_main_store=True,
                        fallback_factory=lambda:source.calculator(seconds=2,clock=clock,transactional=True),
                        worker_idle=worker_idle,
                    )
                return source.calculator(seconds=2,clock=clock,transactional=True)
            def add(payload,values=()):
                nonlocal size,matches
                text=encoded(payload);size+=len(text.encode())
                columns=[]
                for value in values:
                    rank, scalar = list_sort_key(value)
                    # Include the hidden ordering fields in the logical spool budget.
                    size += 1 + (len(scalar.encode()) if isinstance(scalar, str) else 8)
                    columns.extend((rank, scalar))
                require(size<=MAX_RESULT_BYTES,'LIMIT','Read spool exceeds 64 MiB')
                columns.extend([None]*(16-len(columns)));db.execute('INSERT INTO results VALUES('+','.join('?' for _ in range(18))+')',(matches,text,*columns));matches+=1
            if meta['action']=='find':
                calc=make_calc()
                with sql_deadline(source.db,deadline,cancel_event=cancel):
                    if field=='display':
                        calc.ensure_spills(meta['sheet'])
                    find_style_idx=sheet_styles_index(source.db,meta['sheet']) if field=='display' else None
                    spilled_iter=[]
                    if field=='display' and calc.spilled_cells:
                        spilled_iter=[((sp_row,sp_col),sp_val) for (sp_sheet,sp_row,sp_col),(_,sp_val) in sorted(calc.spilled_cells.items())
                                      if sp_sheet==meta['sheet'] and r1<=sp_row<=r2 and c1<=sp_col<=c2]
                    sp_idx=0
                    def _emit_spills_before(limit_coord):
                        nonlocal sp_idx,processed
                        while sp_idx<len(spilled_iter) and (limit_coord is None or spilled_iter[sp_idx][0]<limit_coord):
                            (srow,scol),sval=spilled_iter[sp_idx];sp_idx+=1
                            self.checkpoint(cancel,deadline);processed+=1
                            sp_eff=find_style_idx.effective(srow,scol,{})[0] if find_style_idx is not None else {}
                            stext=sval.code if isinstance(sval,FormulaError) else display(sval,sp_eff)
                            if options['needle'] in stext:add(dict(row=srow,col=scol,text=stext[:256]))
                            if processed%256==0:progress()
                    for row,col,raw,kind,style in source.range_cells(meta['sheet'],range(r1,r2+1),c1,c2,deadline):
                        _emit_spills_before((row,col))
                        if sp_idx<len(spilled_iter) and spilled_iter[sp_idx][0]==(row,col):
                            sp_idx+=1
                        self.checkpoint(cancel,deadline);processed+=1
                        if processed%256==0:
                            if use_main_store:calc.reset_fallback()
                            else:calc=make_calc()
                        require(len(raw.encode())<=65536,'READ_LIMIT','Find source exceeds 64 KiB')
                        if field=='source':text=raw
                        else:
                            try:
                                cell_eff=find_style_idx.effective(row,col,json.loads(style))[0] if find_style_idx is not None else json.loads(style)
                                text=display(calc.cell(meta['sheet'],row,col),cell_eff)
                            except FormulaError as error:text=error.code
                        if options['needle'] in text:add(dict(row=row,col=col,text=text[:256]))
                        if processed%256==0:progress()
                    _emit_spills_before(None)
            else:
                from .geometry import check_list_sort
                # Validate the entire projection before chunking away the sort keys.
                check_list_sort(source.db, meta['sheet'], r1, c1, r2, c2, options.get('header', False), keys)
                first=r1+int(options.get('header',False));stride=max(1,1000//(c2-c1+1))
                shared_calc=make_calc() if use_main_store else None
                for start in range(first,r2+1,stride):
                    self.checkpoint(cancel,deadline)
                    if shared_calc is not None:
                        shared_calc.reset_fallback()
                        calc=shared_calc
                    else:
                        calc=make_calc()
                    scope={**options,'r1':start,'r2':min(start+stride-1,r2),'header':False,'sort':[]}
                    with sql_deadline(source.db,deadline,cancel_event=cancel):
                        result=source._list_rows(meta['sheet'],scope,calc,deadline)
                        for row in result['rows']:
                            self.checkpoint(cancel, deadline)
                            add(dict(row=row), (source._list_value(meta['sheet'], row, key['col'], calc) for key in keys))
                    processed+=scope['r2']-start+1;progress()
            order=','.join('k'+str(index)+suffix+(' DESC' if key.get('descending',False) else ' ASC') for index,key in enumerate(keys) for suffix in ('r','v'))
            if order:
                with sql_deadline(db,deadline,cancel_event=cancel):db.execute('CREATE INDEX IF NOT EXISTS result_order ON results('+order+',seq)')
            meta.update(status='completed',phase='Frozen read snapshot ready',processed=processed,matches=matches,order=(order+',' if order else '')+'seq');self.checkpoint(cancel,deadline)
            with db:self.save(db,meta)

        with wait_before_readonly_snapshot(
            self.book,
            [(meta['sheet'],r1,c1,r2,c2)] if needs_values else [],  # A search of stored sources needs no results.
            deadline=deadline,
            expected_state=meta['expected_state'],
            cancel_event=cancel,
            stale_message='Read inputs changed before or during the copy of the workbook',
            copy_to=destination,
        ) as (source,session_snap,unserved_snap,use_main_store,_,worker_idle),self.journal(identifier) as (db,meta):
            deadline+=source.copy_seconds  # The copy has a limit of its own.
            _run_read(source,db,meta,session_snap=session_snap,unserved_snap=unserved_snap,use_main_store=use_main_store,worker_idle=worker_idle)

    def cancel(self,identifier,request=None):
        with self.lock:
            if request is not None and 'execution_id' in request:
                meta=self.known.get(identifier)  # The identity of a running job does not change, and its journal can be locked.
                if meta is None:
                    with self.journal(identifier) as (_,meta):pass
                require(isinstance(request['execution_id'],str) and re.fullmatch('[0-9a-f]{32}',request['execution_id']) and request['execution_id']==meta.get('execution_id'),'STALE_PLAN','Job execution identity changed; inspect again',409)
            if identifier in self.active:self.active[identifier][0].set()
            else:
                with self.journal(identifier) as (db,meta),db:
                    if meta['status'] not in ('completed','unknown','running'):meta.update(status='cancelled',phase='Cancelled; committed receipts retained');self.save(db,meta)
        return self.view(identifier)

    def release(self,identifier):
        with self.lock:
            require(identifier not in self.active,'JOB_RUNNING','Cancel and wait before release',409)
            with self.journal(identifier) as (db,meta):require(meta['status'] not in ('running','unknown') and db.execute('SELECT count(*) FROM attempts WHERE result IS NULL').fetchone()[0]==0,'OUTCOME_UNKNOWN','Reconcile admitted operations before release',409)
            self.path(identifier).unlink()
            for file in self.root.glob(identifier+'.snapshot-*.dhwb*'):file.unlink()  # also -wal/-shm of a WAL copy
        return dict(released=True,job_id=identifier)

    def close(self):
        with self.lock:self.stopping=True;workers=list(self.active.values())
        for cancel,_ in workers:cancel.set()
        # A cancelled copy closes the workbook in a moment. Windows cannot move an open file.
        for _,thread in workers:thread.join(timeout=2 if self.book.copied_states else .1)
