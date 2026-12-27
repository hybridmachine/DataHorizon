# SPDX-License-Identifier: GPL-3.0-only
"""Private SQLite snapshots and bounded disk-spooled read-only query results."""
from contextlib import closing,contextmanager
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from .engine import EngineError,encoded,require,integer,boolean,sql_deadline
from .relational import tables
from .query_sql import bindings,authorize,configure,execute,scalar
from .query_storage import create


@contextmanager
def owned(book,event,deadline):
    while not book.lock.acquire(timeout=.05):
        require(not event.is_set(),'CANCELLED','Query cancelled');require(time.monotonic()<=deadline,'TIMEOUT','The workbook was busy with something else for too long. Try again')
    try:
        require(not event.is_set(),'CANCELLED','Query cancelled');yield
    finally:book.lock.release()


class _Moved(Exception):
    """Something was written to the workbook, or its results changed, during a copy."""


class _Clock:
    """What one kind of work may take, however often a copy starts again."""
    def __init__(self,seconds,bound):self.left=seconds;self.bound=bound;self.deadline=math.inf;self.took=0
    def __enter__(self):self.started=time.monotonic();self.deadline=min(self.started+self.left-self.took,self.bound);return self
    def __exit__(self,*_):self.took+=time.monotonic()-self.started;self.deadline=math.inf


class _Stop:
    """Cancellation of a run outside the job store: its caller's event, or the manager stopping."""
    def __init__(self,jobs,event):self.jobs=jobs;self.event=event
    def is_set(self):return self.event.is_set() or self.jobs.stopping


# What the view wizard asks for with every step. A new request of one of these kinds ends the earlier one.
WIZARD=('preview','join_check','join_suggestions')
PREVIEW_ROWS=100
# A copy may take a fixed time, and more for a larger workbook: one second for each COPY_RATE bytes. That is about what a slow USB
# drive writes. A disk that is slower than this gives an error instead of a job that seems to hang.
COPY_SECONDS=10
COPY_RATE=10_000_000
VIEW_TRIES=5     # How often a read of a view starts when the workbook keeps changing before it is copied
COPY_PAGES=256  # SQLite holds the workbook for one step of this many pages, a few milliseconds. Whoever writes waits that long.


def copy_limit(size):
    """Return how many seconds the copy of a workbook with this many bytes may take."""
    return COPY_SECONDS+size/COPY_RATE


def look_limit(size):
    """The same for collecting the results that only memory holds, because that reads the sources too."""
    return COPY_SECONDS+size/COPY_RATE


class QueryJobs:
    """Query results by job ID. A job runs SQL, reads a view (``view`` in the request), or answers the view wizard.

    The result of SQL is current for one workbook state, and the next query replaces it. The rows of a view stay on the
    screen: they can be paged as long as someone does, and ``freshness`` says whether the view
    would return others.

    The requests of the wizard do not touch the results of SQL. They share one private copy of the workbook, because they
    come with every step and mostly read the same data."""
    def __init__(self,book):
        self.book=book;self.lock=threading.RLock();self.entries={};self.runs=set();self.generation=0;self.stopping=False
        self.seconds=60;self.busy_seconds=5;self.max_rows=100000;self.max_values=1000000;self.max_bytes=64*1024*1024;self.run_once_bytes=16*1024*1024;self.retention=300;self.max_views=8
        self.wizard_seconds=30;self.copy_seconds=60;self.copy=None;self.copying=threading.Lock()

    def _cleanup(self,entry):
        entry['directory'].cleanup()

    def _expire(self):
        for key,entry in list(self.entries.items()):
            if entry['finished'] is not None and time.monotonic()-entry['finished']>=self.retention:self.entries.pop(key);self._cleanup(entry)

    def start(self,request):
        job_id=request.get('job_id');require(isinstance(job_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',job_id),'INVALID_JOB','Query job_id needs 1–64 ASCII letters/digits/_/-')
        fingerprint=hashlib.sha256(encoded(request).encode()).hexdigest()
        kind='view' if 'view' in request else next((key for key in WIZARD if key in request),'sql');planned=None
        if kind=='preview':
            require(set(request)<={'job_id','expected_state','sql','preview'} and 'sql' in request,'INVALID_ARGUMENT','A preview needs sql, and has no parameters')
            if not boolean(request['preview'],'preview'):kind='sql'
        elif kind in WIZARD:
            require(set(request)<={'job_id','expected_state',kind},'INVALID_ARGUMENT',f'{kind} cannot be combined with other fields')
            from .view_joins import plan
            planned,sql=plan(self.book,kind,request)
        with self.book.lock:
            self.book.refresh();require(request.get('expected_state')==self.book.state() or 'view' in request and 'expected_state' not in request,'STALE_STATE','Refresh before running SQL',409)
            require(not self.book.repair,'REPAIR_SCOPE','Reopen normally before running queries',409)
            saved=reads=None;asked=request
            if 'view' in request:
                from .view_reads import prepare
                request,reads=prepare(self.book,request)
            elif 'query' in request:saved,request=self._saved(request)
            elif planned:request=dict(sql=sql)
            declarations,values=bindings(request.get('sql'),request.get('parameters',[]),request.get('values',{}))
            with self.lock:
                self._expire();require(not self.stopping,'SERVICE_STOPPING','Query manager is stopping',503)
                if job_id in self.entries:
                    entry=self.entries[job_id];require(entry['fingerprint']==fingerprint,'JOB_CONFLICT','Query ID has different inputs',409);return self._view(job_id,entry)
                alike=[e for e in self.entries.values() if e['kind']==kind]
                if kind in WIZARD:
                    for earlier in alike:self._cancel(earlier)
                    require(sum(e['status']=='running' for e in alike)<8,'JOB_BUSY','Earlier requests are still ending. Try again in a moment',409)
                else:require(not any(e['status']=='running' for e in alike),'JOB_BUSY','One query may execute at a time per workbook' if reads is None else 'Another view is being read. Try again in a moment',409)
                if kind=='sql':require(len(alike)<4,'JOB_LIMIT','Release a retained query job before starting another',409);self.generation+=1
                elif kind=='view':self._make_room()
                directory=create()
                entry=dict(status='running',phase='Snapshot queued',rows_processed=0,state=self.book.state(),generation=self.generation if kind!='preview' and not planned else None,kind=kind,plan=planned,fingerprint=fingerprint,
                    cancel=threading.Event(),finished=None,directory=directory,sql=request['sql'],parameters=declarations,values=values,saved=saved,reads=reads,request=asked)
                try:
                    worker=threading.Thread(target=self._run,args=(job_id,entry),daemon=True);entry['worker']=worker;self.entries[job_id]=entry;worker.start()
                except BaseException:self.entries.pop(job_id,None);self.generation-=kind=='sql';self._cleanup(entry);raise
                return self._view(job_id,entry)

    def _make_room(self):
        """Drop the rows of the views that nobody has looked at for longest. Whoever still shows one reads it again."""
        found=sorted((key for key,entry in self.entries.items() if entry['reads'] is not None),key=lambda key:self.entries[key]['finished'] or math.inf)
        for key in found[:max(0,len(found)-self.max_views+1)]:self._cleanup(self.entries.pop(key))

    def _saved(self,request):
        """Prepare a saved run under the book lock: stored SQL, unchanged shape/dependencies, defaults under request values."""
        require('sql' not in request and 'parameters' not in request,'INVALID_ARGUMENT','Saved query runs use the stored SQL and declarations')
        from .query_views import query,prepare,definition_digest
        saved=query(self.book.db,request['query'])
        require('definition_digest' not in request or request['definition_digest']==definition_digest(saved),'STALE_DEFINITION','Reload the changed saved definition before running it',409)
        declarations,deps,shape=prepare(self.book.db,saved['sql'],saved['parameters'],tables(self.book.db),time.monotonic()+2)
        require(shape==saved['shape'] and deps==saved['dependencies'],'QUERY_DEPENDENCY_CHANGED','Review the saved query dependencies and result shape',409)
        require(isinstance(request.get('values',{}),dict),'INVALID_PARAMETERS','Parameter values must be an object')
        return saved,{**request,'sql':saved['sql'],'parameters':declarations,'values':{**saved['defaults'],**request.get('values',{})}}

    def run_once(self,query_id,*,state,cancel_event,seconds,max_rows,deadline=None,view=False):
        """Run a saved query, or read a view, synchronously on a private snapshot, outside the job store; rows are held in memory.

        `deadline` (a time.monotonic() value) bounds the snapshot and the execution as well as their own budgets."""
        done=threading.Event();directory=None;bound=math.inf if deadline is None else deadline
        with self.lock:require(not self.stopping,'SERVICE_STOPPING','Query manager is stopping',503);self.runs.add(done)
        try:
            require(time.monotonic()<bound,'TIMEOUT','Query exceeded its time budget',409)
            # Closing the manager cancels this run as it cancels job workers. The wait for the workbook is
            # cancellable and bounded too: a long managed operation must not pin a cancelled or expired run.
            stop=_Stop(self,cancel_event)
            with owned(self.book,stop,min(bound,time.monotonic()+self.busy_seconds)):
                self.book.refresh();require(state==self.book.state(),'STALE_STATE','Refresh before running SQL',409)
                require(not self.book.repair,'REPAIR_SCOPE','Reopen normally before running queries',409)
                if view:
                    from .view_reads import prepare
                    saved,values=None,{};request,_=prepare(self.book,dict(view=query_id))
                else:
                    saved,request=self._saved(dict(query=query_id));require(saved['id']==query_id,'QUERY_NOT_FOUND','Saved query does not exist',404)
                    declarations,values=bindings(request['sql'],request['parameters'],request['values'])
            directory=create();entry=dict(state=state,cancel=stop,directory=directory,sql=request['sql'],values=values,saved=saved,deadline=bound)
            snapshot,registered,sources=self._snapshot(entry);deadline=min(time.monotonic()+seconds,bound);rows=[];size=0;max_rows=min(max_rows,self.max_rows)
            with closing(sqlite3.connect(snapshot,isolation_level=None)) as db:
                configure(db);dependencies,denied=authorize(db,registered,sources,lambda:self._checkpoint(entry,deadline))
                with self._executing(entry,db,deadline,denied),closing(self._results(entry,db,deadline,dependencies)) as results:
                    columns=[col['name'] for col in next(results)]
                    for row in results:
                        require(len(rows)<max_rows,'QUERY_LIMIT',f'Query exceeds {max_rows:,} rows',409);size+=len(encoded(row).encode())
                        require(size<=self.run_once_bytes,'QUERY_LIMIT','Query result exceeds 16 MiB in memory',409);rows.append(row)
                    self._checkpoint(entry,deadline)
            return dict(columns=columns,rows=rows)
        finally:
            if directory is not None:directory.cleanup()
            with self.lock:self.runs.discard(done)
            done.set()

    def _checkpoint(self,entry,deadline):
        require(not entry['cancel'].is_set(),'CANCELLED','Query cancelled; no workbook data changed',409)
        require(time.monotonic()<=deadline,'TIMEOUT','Query exceeded its time budget',409)

    @contextmanager
    def _copied(self,entry):
        """Yield a private copy of the workbook, its tables, what the SQL reads, and the errors counted so far in the copy."""
        if entry['kind'] not in WIZARD:
            snapshot,registered,used=self._snapshot(entry)
            try:yield snapshot,registered,used,{}
            finally:
                for path in (snapshot,Path(str(snapshot)+'-wal'),Path(str(snapshot)+'-shm')):
                    path.unlink(missing_ok=True)
            return
        copy,used=self._share(entry)
        try:yield copy['path'],copy['registered'],used,copy['errors']
        finally:
            with self.lock:
                copy['users']-=1;copy['used']=time.monotonic()
                if copy is not self.copy or self.stopping:self._drop(copy)
                elif not copy['timed']:copy['timed']=True;self._forget(copy)

    def _share(self,entry):
        """Return the copy that the requests of the wizard share, and what the SQL reads. Make a new one when the workbook changed, or
        when the SQL reads a source whose results the copy may lack."""
        from . import live_sources
        def ready():
            """Whether the copy has everything that the sources show now."""
            copy=self.copy
            # Results such as NOW() change without an edit, and then the marks do.
            return copy is not None and copy['state']==entry['state'] and copy['marks'] is self.book.data_marks and {item['id'] for item in used if 'target' in item}<=copy['sources']
        while not self.copying.acquire(timeout=.05):self._checkpoint(entry,math.inf)
        try:
            used=live_sources.prepare_query(self.book,entry['sql'],entry['cancel'],entry['state'],math.inf,wait=False)
            with owned(self.book,entry['cancel'],time.monotonic()+self.busy_seconds):
                self.book.refresh();require(self.book.state()==entry['state'],'STALE_STATE','Query source changed before snapshot',409)
                with self.lock:
                    if ready():self.copy['users']+=1;return self.copy,used
            directory=create();request=dict(entry,directory=directory)
            try:path,registered,used=self._snapshot(request)
            except BaseException:directory.cleanup();raise
            with self.lock:
                old,self.copy=self.copy,dict(directory=directory,path=path,registered=registered,sources={item['id'] for item in used if 'target' in item},state=entry['state'],marks=request['marks'],errors={},users=1,used=0,timed=False)
                if old is not None:self._drop(old)
                return self.copy,used
        finally:self.copying.release()

    @staticmethod
    def _drop(copy):
        """Delete a copy that nobody will use again, once the last request has finished."""
        if copy['users']==0:copy['directory'].cleanup()

    def _forget(self,copy):
        """Delete the copy when no request has used it for a while. Until then, look again."""
        with self.lock:
            if copy is not self.copy:return
            left=copy['used']+self.copy_seconds-time.monotonic()
            if copy['users']==0 and left<=0:self.copy=None;self._drop(copy);return
            timer=threading.Timer(max(left,.1),self._forget,(copy,));timer.daemon=True;timer.start()

    def _snapshot(self,entry):
        """Copy the workbook. Return the copy, the registered tables and the live sources the SQL reads.

        Nobody has to wait for a copy. The workbook is locked for moments only, and SQLite lets go of the file after each step, so
        others can write in between. What was copied counts only when nobody wrote anything from before the first look at the
        workbook until after the last step. An edit ends the copy with STALE_STATE at the next step. When the file or a result changed
        and the state did not, because another service stored results or somebody recalculated, the copy starts again. It then waits
        for the calculation, as before the first try."""
        from . import live_sources
        cancel=entry['cancel'];bound=entry.get('deadline',math.inf);destination=Path(entry['directory'].name)/'snapshot.sqlite'
        waiting=_Clock(live_sources.CALCULATION_SECONDS,bound);marks=None;tries=0
        with waiting:known=self.book.data_marks;used=live_sources.prepare_query(self.book,entry['sql'],cancel,entry['state'],waiting.deadline)
        self._checkpoint(entry,bound);self.book.verify_file();size=self.book.path.stat().st_size
        looks=_Clock(look_limit(size),bound);copying=_Clock(copy_limit(size),bound)
        def late(clock=looks):
            took=clock.took+time.monotonic()-clock.started;again='Try again when the computer or the disk is less busy'
            if tries>2:return EngineError('TIMEOUT',f'The results in the workbook changed {tries-1} times while DataHorizon copied it. DataHorizon stopped after {took:.0f} s. Try again when the changes pause',409)
            if clock is looks:return EngineError('TIMEOUT',f'DataHorizon could not collect the results of the formulas in time and stopped after {took:.0f} s. {again}',409)
            return EngineError('TIMEOUT',f'Copying the workbook ({size/1e6:,.1f} MB) took too long. DataHorizon stopped after {took:.0f} s. {again}',409,workbook_bytes=size,copy_seconds=round(took,1))
        def check(clock):
            require(not cancel.is_set(),'CANCELLED','Query cancelled; no workbook data changed',409)
            if time.monotonic()>clock.deadline:raise late(clock)
        @contextmanager
        def looking():
            """Lock the workbook for a moment, in the state that the job asked for and with the marks of the first look."""
            check(looks)
            with owned(self.book,cancel,min(looks.deadline,time.monotonic()+self.busy_seconds)):
                with self._in_time(self.book.db,min(looks.deadline,time.monotonic()+self.busy_seconds),entry,late) as until:
                    # Another program can have changed the file. To find out what it did can take seconds, and is not needed here.
                    require(self.book.same_inputs(self.book.data_version()),'STALE_STATE','Query source changed before snapshot',409)
                    self.book.refresh(deadline=until);require(self.book.state()==entry['state'],'STALE_STATE','Query source changed before snapshot',409)
                    if marks is not None and self.book.data_marks is not marks:raise _Moved
                    yield
        @contextmanager
        def reading():
            """This session stores no results meanwhile. The copy would start again."""
            self.book.copied_states.append(entry['state'])
            try:yield
            finally:self.book.copied_states.remove(entry['state'])
        try:
            with closing(sqlite3.connect(self.book.path.as_uri()+'?mode=ro',uri=True,isolation_level=None,timeout=0)) as source:
                def seen(clock):
                    """Return a number that is another one after every change that anyone else wrote to the file."""
                    while True:
                        check(clock)
                        try:return source.execute('PRAGMA data_version').fetchall()[0][0]
                        except sqlite3.OperationalError as error:
                            if getattr(error,'sqlite_errorcode',0)&255 not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
                        time.sleep(.001)  # Someone is writing at this moment.
                while True:
                    try:
                        tries+=1
                        with looks:
                            if tries>1:
                                with looking():pass  # Mostly the state is another one now, and this ends the copy.
                        if tries>1:
                            with waiting:known=self.book.data_marks;live_sources.wait_for_sources(self.book,used,cancel,entry['state'],waiting.deadline)
                            self._checkpoint(entry,bound)
                        with reading():
                            with looks:
                                version=seen(looks)  # First of all: whatever is read from here on belongs to the file as it is now.
                                with looking():
                                    registered,marks=tables(self.book.db),self.book.data_marks
                                    if entry.get('reads'):
                                        # The wait for calculation can have marked sources. The copy has what they hold now.
                                        from .view_reads import read_state
                                        entry['reads']={**entry['reads'],**read_state(self.book,entry['reads']['view'])}
                                try:overlay=live_sources.overlay(self.book,used,looking)
                                except EngineError as error:
                                    # Results that changed since the wait are calculated soon. Others would only be waited for in vain.
                                    if error.body['code']!='CALCULATION_PENDING' or self.book.data_marks is known or waiting.took>=waiting.left:raise
                                    raise _Moved from error
                            def progress(status,*_):
                                check(copying)
                                if status not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED) and seen(copying)!=version:raise _Moved
                            destination.unlink(missing_ok=True)  # What an earlier try left there can be damaged.
                            with copying,closing(sqlite3.connect(destination)) as target:
                                # Nobody needs this file after a crash.
                                target.execute('PRAGMA synchronous=OFF');target.execute('PRAGMA journal_mode=OFF').fetchall()
                                source.backup(target,pages=COPY_PAGES,progress=progress,sleep=.001)
                                if seen(copying)!=version:raise _Moved
                                self.book.verify_file()
                                if used:
                                    with self._in_time(target,copying.deadline,entry,lambda:late(copying)):live_sources.complete_snapshot(target,overlay)
                            entry['marks']=marks;return destination,registered,used
                    except _Moved:marks=None
                    except sqlite3.OperationalError as error:
                        # A program died while it wrote. Only a connection that can write puts the file in order, as the next look does.
                        if getattr(error,'sqlite_errorcode',0)!=sqlite3.SQLITE_READONLY_ROLLBACK or self.book.readonly:raise
                        marks=None
        except sqlite3.Error as error:
            full=getattr(error,'sqlite_errorcode',0)&255==sqlite3.SQLITE_FULL
            raise EngineError('QUERY_STORAGE_FAILED',f'There is not enough free space for a private copy of the workbook ({size/1e6:,.1f} MB) in {destination.parent.parent}' if full else f'The workbook could not be copied: {str(error)[:512]}',409) from error

    @staticmethod
    @contextmanager
    def _in_time(db,deadline,entry,late):
        """Like sql_deadline, with the error of ``late`` when the time is up."""
        try:
            with sql_deadline(db,deadline,cancel_event=entry['cancel']):yield deadline
        except EngineError as error:
            if error.body['code']=='TIMEOUT':raise late() from error
            raise

    @contextmanager
    def _executing(self,entry,db,deadline,denied):
        """Bound execution by the deadline and cancellation and translate SQLite failures."""
        with sql_deadline(db,deadline,cancel_event=entry['cancel']):
            try:yield
            except sqlite3.Error as error:
                self._checkpoint(entry,deadline)
                if denied:raise EngineError('SQL_DENIED','SQL attempted a forbidden operation, object or function',403) from error
                code=getattr(error,'sqlite_errorcode',0)&255
                raise EngineError('QUERY_LIMIT' if code in (sqlite3.SQLITE_FULL,sqlite3.SQLITE_TOOBIG,sqlite3.SQLITE_NOMEM) else 'QUERY_FAILED',str(error)[:512],409) from error

    def _results(self,entry,db,deadline,dependencies):
        """Yield the result columns, then each row of transport scalars, under the shared result checks."""
        # An open cursor, kept alive by a failure's traceback, holds the snapshot file open past the
        # connection's close. Windows then refuses to delete it and the cleanup error hides the failure.
        with closing(execute(db,entry['sql'],entry['values'])) as cursor:yield from self._rows(entry,cursor,deadline,dependencies)

    def _rows(self,entry,cursor,deadline,dependencies):
        require(cursor.description is not None,'SQL_DENIED','Only a read-only SELECT result is supported')
        columns=[dict(id=str(index),name=col[0]) for index,col in enumerate(cursor.description)]
        require(1<=len(columns)<=256,'QUERY_LIMIT','At most 256 result columns')
        require(all(len(col['name'].encode())<=1024 for col in columns) and sum(len(col['name'].encode()) for col in columns)<=65536,'QUERY_LIMIT','Result labels exceed 1 KiB each or 64 KiB total; use shorter explicit aliases')
        if entry['saved'] is not None:
            actual=[dict(table=key,columns=sorted(value)) for key,value in sorted(dependencies.items())]
            require(columns==entry['saved']['shape'] and actual==entry['saved']['dependencies'],'QUERY_DEPENDENCY_CHANGED','Saved query shape/dependencies changed; no result published',409)
        yield columns;count=0
        for row in cursor:
            self._checkpoint(entry,deadline);count+=1;require(count<=self.max_rows and count*len(columns)<=self.max_values,'QUERY_LIMIT','Query exceeds 100,000 rows or 1,000,000 values',409)
            yield [scalar(value) for value in row]

    def _execute(self,entry):
        with self.lock:entry['phase']='Copying private snapshot'
        started=time.monotonic()
        with self._copied(entry) as (snapshot,registered,sources,counted):
            snapshot_seconds=time.monotonic()-started;snapshot_bytes=snapshot.stat().st_size
            execution_started=time.monotonic();deadline=execution_started+(self.seconds if entry['kind'] not in WIZARD else self.wizard_seconds);spool=Path(entry['directory'].name)/'result.sqlite'
            if entry['plan']:return self._answer(entry,snapshot,registered,sources)
            with closing(sqlite3.connect(snapshot,isolation_level=None)) as db,closing(sqlite3.connect(spool)) as output:
                configure(db);dependencies,denied=authorize(db,registered,sources,lambda:self._checkpoint(entry,deadline))
                output.execute('PRAGMA page_size=4096');output.execute('PRAGMA cache_size=-2048');output.execute('PRAGMA max_page_count='+str(self.max_bytes//4096));output.execute('CREATE TABLE result(row_id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
                count=size=0;columns=[];more={}
                with self.lock:entry['phase']='Executing read-only SQL'
                with self._executing(entry,db,deadline,denied),closing(self._results(entry,db,deadline,dependencies)) as results:
                    columns=next(results)
                    if entry['kind']=='preview':more=dict(more=False)
                    for row in results:
                        if more and count==PREVIEW_ROWS:more=dict(more=True);break
                        count+=1;payload=encoded(row);size+=len(payload.encode());require(size<=self.max_bytes,'QUERY_LIMIT','Query result spool exceeds 64 MiB',409)
                        output.execute('INSERT INTO result VALUES(?,?)',(count-1,payload))
                        if count%128==0:
                            with self.lock:entry['rows_processed']=count
                    output.commit();self._checkpoint(entry,deadline)
                errors=[]
                if sources:
                    from .live_sources import error_counts
                    db.set_authorizer(None)
                    with self._executing(entry,db,deadline,denied):
                        for source in sources:
                            key=source['id'],frozenset(dependencies.get(source['id'],()))
                            if key not in counted:counted[key]=error_counts(db,[source],dependencies)
                            errors+=counted[key]
                disk=spool.stat().st_size;require(disk<=self.max_bytes,'QUERY_LIMIT','Query result file exceeds 64 MiB',409)
                return dict(columns=columns,row_count=count,value_count=count*len(columns),spool_bytes=disk,encoded_bytes=size,snapshot_bytes=snapshot_bytes,snapshot_seconds=snapshot_seconds,execution_seconds=time.monotonic()-execution_started,
                    dependencies=[dict(table=key,columns=sorted(value)) for key,value in sorted(dependencies.items())],source_errors=errors,**more,
                    report=['Read-only SQLite result; aliases do not imply declared types. Large integers use tagged decimal strings. No partial results are published.' if not more else f'The first {PREVIEW_ROWS} rows at most.'])

    def _answer(self,entry,snapshot,registered,sources):
        """Answer a question of the wizard about joins."""
        from .view_joins import CHECK_SECONDS,SUGGEST_SECONDS,run
        deadline=time.monotonic()+(CHECK_SECONDS if entry['kind']=='join_check' else SUGGEST_SECONDS)
        with self.lock:entry['phase']='Comparing the columns of the join'
        with closing(sqlite3.connect(snapshot,isolation_level=None)) as db:
            configure(db);_,denied=authorize(db,registered,sources,lambda:self._checkpoint(entry,deadline))
            def ask(sql):
                self._checkpoint(entry,deadline)
                with self._executing(entry,db,deadline,denied),closing(execute(db,sql)) as cursor:return cursor.fetchall()
            return run(entry['plan'],ask)

    def _read_view(self,entry):
        """Read a view. When the workbook changes before it is copied, start again from what the view reads now."""
        from .view_reads import prepare
        for attempt in range(VIEW_TRIES):
            try:return self._execute(entry)
            except EngineError as error:
                if error.body['code']!='STALE_STATE':raise
                if attempt==VIEW_TRIES-1:raise EngineError('STALE_STATE',f'The workbook changed {VIEW_TRIES} times while DataHorizon copied it to read the view. Try again when the changes pause',409) from error
            deadline=time.monotonic()+self.busy_seconds
            with owned(self.book,entry['cancel'],deadline):
                with sql_deadline(self.book.db,deadline,cancel_event=entry['cancel']):
                    self.book.refresh(deadline=deadline)
                    # By its ID, because another edit can have given the view a new name.
                    request,reads=prepare(self.book,{**entry['request'],'view':entry['reads']['view']})
                    entry.update(state=self.book.state(),sql=request['sql'],reads=reads)

    def _run(self,job_id,entry):
        try:
            result=self._execute(entry) if entry['reads'] is None else self._read_view(entry)
            publication_deadline=time.monotonic()+2
            with owned(self.book,entry['cancel'],publication_deadline):
                with sql_deadline(self.book.db,publication_deadline,cancel_event=entry['cancel']):
                    # The rows of a view are published with a note when they are no longer current.
                    self.book.refresh(deadline=publication_deadline);require(entry['reads'] is not None or self.book.state()==entry['state'],'STALE_STATE','Query source changed before publication',409)
                with self.lock:
                    self._checkpoint(entry,float('inf'));require(not self.stopping,'CANCELLED','Query manager closed')
                    entry.update(status='completed',phase='Complete frozen result',result=result,rows_processed=result.get('row_count',0))
        except EngineError as error:
            with self.lock:entry.update(status='cancelled' if error.body['code']=='CANCELLED' else 'stale' if error.body['code']=='STALE_STATE' else 'failed',phase='No result published',error=error.body)
        except Exception as error:
            with self.lock:entry.update(status='failed',phase='No result published',error=dict(code='QUERY_STORAGE_FAILED',message=str(error)[:512],outcome='rejected'))
        finally:
            with self.lock:
                entry['finished']=time.monotonic()
                if entry['status']!='completed' or self.stopping:self._cleanup(entry)

    @staticmethod
    def _view(job_id,entry):
        view={} if entry['reads'] is None else dict(view=dict(id=entry['reads']['view'],name=entry['reads']['name'],sort=entry['reads']['sort']))
        return dict(job_id=job_id,**{key:entry[key] for key in ('status','phase','rows_processed','state','generation','result','error') if entry.get(key) is not None},**view)

    def _cancel(self,entry):
        entry['cancel'].set()
        if entry['status']=='completed':entry.pop('result',None);entry.update(status='cancelled',phase='Discarded');self._cleanup(entry)

    def _outdated(self,entry):
        """Say why the rows of a view are no longer current, or return None. The caller holds the workbook lock."""
        from .view_reads import outdated
        now=self.book.state(),self.book.data_marks,self.book.arrays_calculated()
        if entry.get('checked',(None,))[0]!=now[0] or entry['checked'][1] is not now[1] or entry['checked'][2]!=now[2]:entry['checked']=(*now,outdated(self.book,entry['reads']))
        return entry['checked'][3]

    def access(self,job_id,action=None):
        if action in ('cancel','release'):
            with self.lock:
                self._expire();entry=self.entries.get(job_id);require(entry is not None,'JOB_NOT_FOUND','Query job expired or is unavailable after restart',404)
                if action=='cancel':self._cancel(entry)
                else:
                    require(entry['status']!='running','JOB_RUNNING','Cancel and wait before releasing query storage',409)
                    self.entries.pop(job_id);self._cleanup(entry);return dict(job_id=job_id,released=True)
                return self._view(job_id,entry)
        from .view_reads import freshness
        with self.book.lock:
            error=None
            try:self.book.refresh()
            except EngineError as failure:error=failure.body
            with self.lock:
                self._expire();entry=self.entries.get(job_id);require(entry is not None,'JOB_NOT_FOUND','Query job expired or is unavailable after restart',404)
                response=self._view(job_id,entry)
                if entry['reads'] is not None and error is None:
                    if response['status']=='completed':why=self._outdated(entry);response.update(freshness=freshness(why),out_of_date=why);entry['finished']=time.monotonic()
                elif error is not None or entry['state']!=self.book.state() or entry['generation'] not in (None,self.generation):
                    response.pop('result',None)
                    if response['status']=='completed':response['status']='stale';response['phase']='Source or query generation changed; rerun explicitly'
                    if error is not None:response['source_error']=error
                return response

    def page(self,job_id,args):
        deadline=time.monotonic()+2
        with self.book.lock:
            with sql_deadline(self.book.db,deadline):
                status=self.access(job_id);require(status['status']=='completed','STALE_RESULT' if status['status']=='stale' else 'QUERY_NOT_READY','Only complete, current query results can be paged',409)
                require('view' in status or args.get('expected_state')==status['state'],'STALE_STATE','Review this query result state',409)
                with self.lock:
                    entry=self.entries[job_id];result=entry['result'];require('columns' in result,'QUERY_NOT_READY','This job has no rows',409);known={col['id']:col for col in result['columns']};requested=args.get('columns',list(known)[:16])
                    require(isinstance(requested,list) and 1<=len(requested)<=256 and all(isinstance(key,str) and key in known for key in requested) and len(requested)==len(set(requested)),'INVALID_ARGUMENT','Choose unique result column ordinals')
                    limit=integer(args.get('limit',min(256,4096//len(requested))),1,min(256,4096//len(requested)),'limit');offset=integer(args.get('offset',0),0,result['row_count'],'offset');preview=boolean(args.get('preview',False),'preview')
                    rows=[];size=0
                    with closing(sqlite3.connect(Path(entry['directory'].name)/'result.sqlite')) as db:
                        with sql_deadline(db,deadline):
                            for row_id,payload in db.execute('SELECT row_id,payload FROM result WHERE row_id>=? ORDER BY row_id LIMIT ?',(offset,limit)):
                                stored=json.loads(payload);values=[];omitted=[]
                                for key in requested:
                                    value=stored[int(key)]
                                    if preview and isinstance(value,str) and len(value)>128:value=value[:128];omitted.append(key)
                                    values.append(value)
                                row=dict(row=row_id,values=values,omitted_columns=omitted);size+=len(encoded(row).encode());require(size<=3*1024*1024,'READ_LIMIT','Query page exceeds 3 MiB; reduce rows/columns');rows.append(row)
                    response=dict(job_id=job_id,state=status['state'],**({'generation':status['generation']} if 'generation' in status else {}),columns=[known[key] for key in requested],rows=rows,row_count=result['row_count'],next_offset=offset+len(rows) if offset+len(rows)<result['row_count'] else None)
                    if 'view' in status:response.update(freshness=status['freshness'],out_of_date=status['out_of_date'])
                    require(len(encoded(response).encode())<=4*1024*1024,'READ_LIMIT','Query response exceeds 4 MiB');return response

    def sample(self,job_id,limit):
        """Return the view, the column names and the first rows of a completed read of a view."""
        with self.book.lock:
            status=self.access(job_id);require(status['status']=='completed' and 'view' in status,'QUERY_NOT_READY','Choose the completed read of a view',409)
            with self.lock:
                entry=self.entries[job_id]
                with closing(sqlite3.connect(Path(entry['directory'].name)/'result.sqlite')) as db:
                    return status['view'],[column['name'] for column in entry['result']['columns']],[json.loads(payload) for (payload,) in db.execute('SELECT payload FROM result ORDER BY row_id LIMIT ?',(limit,))]

    def close(self):
        with self.lock:
            self.stopping=True;entries=list(self.entries.values());runs=list(self.runs)
            for entry in entries:entry['cancel'].set()
        for entry in entries:entry['worker'].join(timeout=2)
        for done in runs:done.wait(timeout=2)
        with self.lock:
            for key,entry in list(self.entries.items()):
                if not entry['worker'].is_alive():self.entries.pop(key);self._cleanup(entry)
            if self.copy is not None:copy,self.copy=self.copy,None;self._drop(copy)
