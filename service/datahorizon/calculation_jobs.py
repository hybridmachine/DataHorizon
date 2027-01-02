# SPDX-License-Identifier: GPL-3.0-only
"""Read-only background calculations with input-state and generation guards."""
import hashlib
import re
from .calculation_results import CollectingCalculator
from .calculation_wait import SnapshotStoredCalculator, wait_before_readonly_snapshot
from .engine import EngineError,encoded,require,rectangle,stored_item,typed,MAX_CELLS
from .formula import FormulaError
from .jobs import PreparationJobs
from .private_copy import refreshed
from .temporal import utc_clock


class CalculationJobs:
    def __init__(self,book):
        self.book=book;self.jobs=PreparationJobs(seconds=10);self.generations={};self.metadata={}

    def offer(self, state: str, batch: list) -> bool:
        if not batch:
            return False
        with self.book.lock:
            try:
                self.book.refresh()
            except EngineError:
                return False
            if self.book.state() != state:
                return False
            return self.book.flush_results(batch=batch)

    def start(self,request):
        r1,c1,r2,c2=rectangle(request,MAX_CELLS)
        stream=request.get('stream_id','default')
        require(isinstance(stream,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',stream),'INVALID_ARGUMENT','Calculation stream_id needs 1–64 ASCII letters/digits/_/-')
        with self.book.lock:
            self.book.refresh();state=self.book.state()
            require(request.get('expected_state')==state,'STALE_STATE','Refresh before calculating',409)
            fingerprint=hashlib.sha256(encoded(request).encode()).hexdigest();job_id=request.get('job_id')
            with self.jobs.lock:
                self.metadata={key:value for key,value in self.metadata.items() if key in self.jobs.entries}
                if isinstance(job_id,str) and job_id in self.metadata:
                    require(self.metadata[job_id]['fingerprint']==fingerprint,'JOB_CONFLICT','Calculation ID has different inputs',409)
                    return self.access(job_id)
                retained={item['stream_id'] for item in self.metadata.values()}
            self.generations={key:value for key,value in self.generations.items() if key in retained or key==stream}
            previous=self.generations.get(stream,0);generation=previous+1;self.generations[stream]=generation
            clock=self.book.session.current_clock() if self.book.worker is not None else utc_clock()
            def calculate(payload,checkpoint):
                batch=[]
                sheet_name=payload.get('sheet','Sheet1')
                with wait_before_readonly_snapshot(
                    self.book,
                    lambda b:[(b.sheet(sheet_name),r1,c1,r2,c2)],
                    deadline=checkpoint.deadline,
                    expected_state=state,
                    cancel_event=checkpoint.cancel_event,
                    stale_message='Refresh before calculating',
                ) as (snapshot,session_snap,unserved_snap,use_main_store,_,worker_idle):
                    def make_collecting():
                        def resolve(name):
                            try:
                                return snapshot.sheet(name)
                            except EngineError as error:
                                raise FormulaError('#REF!','Referenced sheet does not exist') from error
                        c=CollectingCalculator(lambda s,r,c:typed(snapshot.raw(s,r,c)),resolve,seconds=2,clock=clock,scan=snapshot.scan,decode=stored_item,sheet_order=snapshot.sheet_order,resolve_name=snapshot.resolve_name,resolve_table=snapshot.resolve_table,
                                               fixed_arrays=snapshot.fixed_arrays,prepare_spills=snapshot._prepare_sheet_spills)
                        check=c.check
                        def checked():checkpoint(c.count,'Calculating');check()
                        c.check=checked
                        return c
                    if use_main_store:
                        calc=SnapshotStoredCalculator(
                            snapshot,
                            pinned_state=snapshot.state(),
                            session_snap=session_snap,
                            unserved_snap=unserved_snap,
                            use_main_store=True,
                            fallback_factory=make_collecting,
                            worker_idle=worker_idle,
                        )
                    else:
                        calc=make_collecting()
                    snapshot.calculator=lambda seconds=.25,**kwargs:calc
                    checkpoint(0,'Reading snapshot')
                    result=snapshot.read(sheet_name,{**payload,'preview':payload.get('preview',False),'calculation':'fresh'},limit=MAX_CELLS)
                    result.pop('calculation_generation',None)
                    result.update(state=state,generation=generation,clock=clock.isoformat(),calculation='error' if any(c['calculation']=='error' for c in result['cells']) else 'current')
                    if not use_main_store:
                        batch=list(calc.batch)
                if batch and not checkpoint.cancel_event.is_set():
                    # Storing is best effort: the job's result never depends on it.
                    try:self.offer(state,batch)
                    except Exception:pass
                return result
            with self.jobs.lock:
                try:
                    response=self.jobs.start(request,calculate,'calculation')
                except Exception:self.generations[stream]=previous;raise
                meta=dict(state=state,generation=generation,stream_id=stream,clock=clock.isoformat(),fingerprint=fingerprint)
                self.metadata[job_id]=meta
            return {**response,**{k:v for k,v in meta.items() if k!='fingerprint'},'calculation':'pending'}

    def access(self,job_id,action=None):
        if action=='cancel':
            # Signal cancellation under jobs.lock before touching book.lock so a snapshot open holding book.lock aborts immediately.
            with self.jobs.lock:
                response=self.jobs.access(job_id,'cancel')
                metadata=dict(self.metadata[job_id])
            if response['status']!='completed':
                response.update({k:v for k,v in metadata.items() if k!='fingerprint'})
                response['calculation']='pending' if response['status']=='running' else response['status']
                return response
            with self.book.lock:
                self.book.refresh()
                current=metadata['state']==self.book.state() and metadata['generation']==self.generations[metadata['stream_id']]
                if not current:
                    response.pop('result',None);response['status']='stale'
                response.update({k:v for k,v in metadata.items() if k!='fingerprint'})
                response['calculation']=response['result']['calculation'] if response['status']=='completed' else response['status']
                return response
        with self.book.lock:
            held=refreshed(self.book)
            with self.jobs.lock:
                response=self.jobs.access(job_id,action)
                if action=='release':self.metadata.pop(job_id,None);return response
                metadata=dict(self.metadata[job_id])
            changed=response['status']=='failed' and response.get('error',{}).get('code')=='STALE_STATE'
            if response['status']=='completed' or changed:
                if held is not None:raise held  # Nobody can tell now whether the result is current.
                if metadata['state']!=self.book.state() or metadata['generation']!=self.generations[metadata['stream_id']]:
                    response.pop('result',None);response['status']='stale'
            response.update({k:v for k,v in metadata.items() if k!='fingerprint'})
            response['calculation']=response['result']['calculation'] if response['status']=='completed' else 'pending' if response['status']=='running' else response['status']
            return response

    def close(self):self.jobs.close()
