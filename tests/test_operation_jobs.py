# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
from contextlib import closing
import json
import os
import subprocess
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon.engine import Workbook,EngineError,encoded
from datahorizon.client import LocalService,UnknownOutcome,MetadataRefreshError
from datahorizon.service import openapi,Service


class OperationJobTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'jobs.dhwb';self.book=Workbook(self.path,create=True);self.jobs=self.book.operation_jobs()
    def tearDown(self):self.book.close();self.temp.cleanup()
    def create(self,**kw):return self.jobs.create(dict(job_id=uuid.uuid4().hex,expected_state=self.book.state(),**kw))
    def stage(self,count=3,**kw):
        job=self.create(**kw);self.jobs.append(job['job_id'],[dict(row=i+1,col=1,source=str(i+1)) for i in range(count)]);return self.jobs.seal(job['job_id'])
    def start(self,job,resume=False):return self.jobs.start(job['job_id'],dict(plan_digest=job['plan_digest'],expected_state=self.book.state()),resume)
    def terminal(self,job,stage=False):
        deadline=time.monotonic()+60  # A slow disk can need seconds.
        while job['status'] in (('running','staging') if stage else ('running',)) and time.monotonic()<deadline:
            time.sleep(.01);job=self.jobs.view(job['job_id'])
        self.assertNotIn(job['status'],('running','staging'));return job
    def settled(self,identifier):
        for _ in range(400):
            with self.jobs.lock:active=identifier in self.jobs.active
            if not active:return
            time.sleep(.005)
        self.fail('worker did not stop')

    def test_staging_seal_digest_atomic_and_receipt_reopen(self):
        state=self.book.state();job=self.stage();self.assertEqual(job['status'],'prepared');self.assertEqual(self.book.state(),state)
        with self.assertRaises(EngineError):self.jobs.start(job['job_id'],dict(plan_digest='wrong',expected_state=state))
        job=self.terminal(self.start(job));self.assertEqual(job['status'],'completed');self.assertEqual(job['committed_batches'],1)
        self.settled(job['job_id']);self.book.close();self.book=Workbook(self.path);self.jobs=self.book.operation_jobs()
        recovered=self.jobs.view(job['job_id']);self.assertEqual(recovered['batches'][0]['receipt']['outcome'],'committed');self.assertEqual(self.book.read('Sheet1',dict(r2=3))['cells'][2]['value'],3)
        self.assertTrue(self.jobs.release(job['job_id'])['released'])

    def test_released_friendly_id_gets_new_durable_execution_identity(self):
        job=self.stage();identifier=job['job_id'];first=self.terminal(self.start(job));self.settled(identifier)
        receipt=first['batches'][0]['receipt'];self.jobs.release(identifier)
        self.jobs.create(dict(job_id=identifier,expected_state=self.book.state()))
        self.jobs.append(identifier,[dict(row=1,col=1,source='changed')]);second=self.jobs.seal(identifier)
        self.assertNotEqual(first['execution_id'],second['execution_id'])
        second=self.terminal(self.start(second));self.settled(identifier)
        self.assertEqual(second['status'],'completed');self.assertNotEqual(first['batches'][0]['operation_id'],second['batches'][0]['operation_id'])
        self.assertEqual(self.book.operation(receipt['operation_id']),receipt)
        self.assertLessEqual(len(second['batches'][0]['operation_id']),100);self.assertTrue(self.jobs.release(identifier)['released'])

    def test_a_batch_that_views_cannot_follow_waits_for_an_answer(self):
        def operate(**request):return self.book.mutate(dict(operation_id=uuid.uuid4().hex,expected_state=self.book.state(),**request))
        operate(action='edit',cells=[dict(row=r+1,col=c+1,source=text) for r,line in enumerate([['Code','Region','Qty'],['c1','West','2']]) for c,text in enumerate(line)])
        operate(action='source_save',name='Sales',reference='Sheet1!A1:C2')
        operate(action='view_save',name='V',sql='SELECT Region, Qty FROM Sales')
        job=self.create(mode='batches',batch_size=2);identifier=job['job_id']
        # The second and the third batch each take a column away that the view shows.
        self.jobs.append(identifier,[dict(row=20,col=1,source='x'),dict(row=21,col=1,source='y'),dict(row=1,col=2,source=''),dict(row=22,col=1,source='z'),dict(row=1,col=3,source=''),dict(row=23,col=1,source='w')])
        job=self.jobs.seal(identifier);job=self.terminal(self.start(job));self.settled(identifier)
        def resume(**answer):return self.jobs.start(identifier,dict(plan_digest=job['plan_digest'],expected_state=self.book.state(),**answer),True)
        def answer(job,**fix):return dict(view_review=dict(digest=job['error']['review']['digest'],fixes=[dict(view='V',**fix)]))
        self.assertEqual((job['status'],job['next'],job['error']['code']),('failed',2,'VIEW_REVIEW_REQUIRED'))
        self.assertEqual(job['error']['review']['views'][0]['problem'],'Shows Region')
        self.assertNotIn('review',job['batches'][-1]['receipt'])
        for request in (dict(answer(job,action='remove_column'),resume=False),dict(view_review=dict(digest=['x'],fixes=[])),dict(view_review=5)):
            with self.assertRaises(EngineError) as error:
                if request.pop('resume',True):resume(**request)
                else:self.jobs.start(identifier,dict(plan_digest=job['plan_digest'],expected_state=self.book.state(),**request))
            self.assertEqual(error.exception.body['code'],'INVALID_ARGUMENT')
        self.assertEqual(self.jobs.view(identifier)['error']['code'],'VIEW_REVIEW_REQUIRED')  # The question is still there.
        job=self.terminal(resume(**answer(job,action='delete')));self.settled(identifier)
        self.assertEqual((job['next'],job['error']['review']['views'][0]['error']['code']),(2,'INVALID_FIX'))
        job=self.terminal(resume(**answer(job,action='remove_column')));self.settled(identifier)
        self.assertEqual((job['status'],job['next'],job['error']['review']['views'][0]['problem']),('failed',4,'Shows Qty'))
        job=self.terminal(resume(**answer(job,action='edit',sql='SELECT Code FROM Sales')));self.settled(identifier)
        self.assertEqual((job['status'],job['committed_batches']),('completed',3));self.assertNotIn('error',job)
        self.assertTrue(self.jobs.release(identifier)['released'])

    def test_reviewed_execution_identity_cannot_retarget_a_recreated_job(self):
        job=self.stage();identifier=job['job_id'];self.jobs.release(identifier)
        self.jobs.create(dict(job_id=identifier,expected_state=self.book.state()));self.jobs.append(identifier,[dict(row=1,col=1,source='new')]);current=self.jobs.seal(identifier)
        with self.assertRaises(EngineError) as error:
            self.jobs.start(identifier,dict(plan_digest=current['plan_digest'],expected_state=self.book.state(),execution_id=job['execution_id']),True)
        self.assertEqual(error.exception.body['code'],'STALE_PLAN');self.assertEqual(self.jobs.view(identifier)['batches'],[])
        with self.assertRaises(EngineError):self.jobs.cancel(identifier,dict(execution_id=job['execution_id']))
        self.assertEqual(self.jobs.view(identifier)['status'],'prepared')

    def test_legacy_journal_upgrade_preserves_plan_and_completed_attempts(self):
        job=self.stage();identifier=job['job_id'];result=self.terminal(self.start(job));self.settled(identifier)
        with self.jobs.journal(identifier) as (db,meta),db:
            meta.update(version=1,status='cancelled');meta.pop('execution_id');self.jobs.save(db,meta)
        restored=self.terminal(self.start(job,True));self.settled(identifier)
        self.assertEqual(restored['version'],2);self.assertEqual(restored['plan_digest'],job['plan_digest'])
        self.assertEqual(restored['batches'],result['batches']);self.assertEqual(restored['committed_batches'],1)

    def test_explicit_legacy_collision_recovery_preserves_original_receipt(self):
        identifier='legacy';operation='job-legacy-0-1'
        original=self.book.mutate(dict(action='edit',operation_id=operation,expected_state=self.book.state(),cells=[dict(row=1,col=1,source='old')]))
        self.jobs.create(dict(job_id=identifier,expected_state=self.book.state()));self.jobs.append(identifier,[dict(row=1,col=1,source='new')]);job=self.jobs.seal(identifier)
        request=dict(action='edit',operation_id=operation,expected_state=self.book.state(),cells=[dict(row=1,col=1,source='new')])
        with self.jobs.journal(identifier) as (db,meta),db:
            meta.update(version=1,status='unknown');meta.pop('execution_id');self.jobs.save(db,meta)
            db.execute('INSERT INTO attempts VALUES(?,?,?,?,NULL)',(operation,0,1,encoded(request)))
        with self.assertRaises(EngineError):self.jobs.start(identifier,dict(plan_digest='wrong',expected_state=self.book.state()),True)
        with self.jobs.journal(identifier) as (db,_):self.assertIsNone(db.execute('SELECT result FROM attempts').fetchone()[0])
        result=self.terminal(self.start(job,True));self.settled(identifier)
        self.assertEqual(result['status'],'completed');self.assertEqual(result['batches'][0]['receipt']['outcome'],'not_admitted')
        self.assertEqual(result['batches'][0]['receipt']['original_receipt'],original);self.assertEqual(self.book.operation(operation),original)
        self.assertEqual(self.book.read('Sheet1',dict(r2=1))['cells'][0]['value'],'new');self.assertTrue(self.jobs.release(identifier)['released'])

    def test_unknown_journal_version_and_failed_migration_preserve_storage(self):
        job=self.stage();identifier=job['job_id']
        with self.jobs.journal(identifier) as (db,meta),db:meta.update(version=99);self.jobs.save(db,meta)
        with self.assertRaises(EngineError):self.jobs.view(identifier)
        # Restore directly to model an old journal. Fail the transactional migration
        # after recovery, before a batch can be admitted.
        import sqlite3
        with closing(sqlite3.connect(self.jobs.path(identifier))) as db,db:
            meta=json.loads(db.execute('SELECT payload FROM meta').fetchone()[0]);meta.update(version=1);meta.pop('execution_id');db.execute('UPDATE meta SET payload=?',(encoded(meta),))
        save=self.jobs.save
        def failing(db,meta):
            save(db,meta)
            if meta['version']==2:raise RuntimeError('migration interrupted')
        with patch.object(self.jobs,'save',failing):
            with self.assertRaises(RuntimeError):self.start(job,True)
        result=self.jobs.view(identifier);self.assertEqual(result['version'],1);self.assertEqual(result['batches'],[])
        self.assertEqual(self.book.read('Sheet1',dict(r2=3))['cells'],[])

    def test_sidecar_storage_failures_preserve_plan_and_recover_commit_without_hook_replay(self):
        job=self.create();identifier=job['job_id'];save=self.jobs.save
        with patch.object(self.jobs,'save',side_effect=sqlite3.OperationalError('database or disk is full')):
            with self.assertRaises(sqlite3.OperationalError):self.jobs.append(identifier,[dict(row=1,col=1,source='new')])
        staged=self.jobs.view(identifier);self.assertEqual(staged['total'],0);self.assertEqual(staged['preview'],[])
        handler=Path(self.temp.name)/'once.py';handler.write_text("def on_change(context, changes):\n    for change in changes:\n        if change['col']==1:\n            sheet=change['sheet']\n            count=context.value(sheet,1,2) or 0\n            context.set(sheet,1,2,str(count+1))\n")
        self.book.handler=handler;self.jobs.append(identifier,[dict(row=1,col=1,source='new')]);job=self.jobs.seal(identifier);failed=[False]
        def full_after_commit(db,meta):
            save(db,meta)
            if meta['next']>0 and not failed[0]:failed[0]=True;raise sqlite3.OperationalError('database or disk is full after native commit')
        with patch.object(self.jobs,'save',full_after_commit):job=self.terminal(self.start(job));self.settled(identifier)
        self.assertEqual(job['status'],'failed');self.assertIsNone(job['batches'][0]['receipt'])
        self.book.close();self.book=Workbook(self.path,handler=handler);self.jobs=self.book.operation_jobs()
        job=self.terminal(self.start(job,True));self.settled(identifier);self.assertEqual(job['status'],'completed');self.assertEqual(len(job['batches']),1)
        self.assertEqual(self.book.read('Sheet1',dict(r2=1,c1=2,c2=2))['cells'][0]['value'],1)
        self.assertEqual(self.book.operation(job['batches'][0]['operation_id'])['outcome'],'committed')

    def test_cancel_inside_atomic_rolls_back_and_after_last_commit_is_committed(self):
        job=self.stage();original=self.book.put
        def cancel_inside(*args):
            original(*args)
            if args[1]==1:
                with self.jobs.lock:self.jobs.active[job['job_id']][0].set()
        with patch.object(self.book,'put',cancel_inside):job=self.terminal(self.start(job))
        self.assertEqual(job['status'],'cancelled');self.assertEqual(job['batches'][0]['receipt']['outcome'],'rolled_back');self.assertEqual(self.book.read('Sheet1',dict(r2=3))['cells'],[])
        self.settled(job['job_id']);original_commit=self.jobs.committed
        def cancel_after(db,meta,*args):
            original_commit(db,meta,*args)
            with self.jobs.lock:self.jobs.active[job['job_id']][0].set()
        with patch.object(self.jobs,'committed',cancel_after):job=self.terminal(self.start(job,True))
        self.assertEqual(job['status'],'completed');self.assertEqual(job['committed_batches'],1)

    def test_batched_cancel_resume_and_crash_gap_never_replays_committed_batch(self):
        job=self.stage(mode='batches',batch_size=1);original=self.jobs.committed
        def stop_after_first(db,meta,*args):
            original(db,meta,*args)
            with self.jobs.lock:self.jobs.active[job['job_id']][0].set()
        with patch.object(self.jobs,'committed',stop_after_first):job=self.terminal(self.start(job))
        self.assertEqual((job['status'],job['next'],job['committed_batches']),('cancelled',1,1));self.settled(job['job_id'])
        def crash_gap(*args):raise RuntimeError('crash after native receipt before journal acknowledgement')
        with patch.object(self.jobs,'committed',crash_gap):job=self.terminal(self.start(job,True))
        self.assertEqual(job['status'],'failed');self.assertIsNone(job['batches'][-1]['receipt']);self.settled(job['job_id'])
        job=self.terminal(self.start(job,True));self.assertEqual(job['status'],'completed');self.assertEqual(job['committed_batches'],3);self.assertEqual(len(job['batches']),3)
        self.assertEqual(self.book.db.execute('SELECT revision FROM dh_meta').fetchone()[0],3)

    def test_missing_receipt_remains_unknown_and_cannot_release_or_cancel_away(self):
        job=self.stage();identifier=job['job_id']
        with self.jobs.journal(identifier) as (db,meta),db:
            request=dict(action='edit',operation_id='missing',expected_state=self.book.state(),cells=[])
            db.execute('INSERT INTO attempts VALUES(?,?,?,?,NULL)',('missing',0,3,json.dumps(request)));meta['status']='running';self.jobs.save(db,meta)
        with self.assertRaises(EngineError) as error:self.start(job,True)
        self.assertEqual(error.exception.body['code'],'OUTCOME_UNKNOWN');self.assertEqual(self.jobs.cancel(identifier)['status'],'unknown')
        with self.assertRaises(EngineError):self.jobs.release(identifier)
        self.assertEqual(self.book.db.execute('SELECT revision FROM dh_meta').fetchone()[0],0)

    def test_large_csv_stage_and_global_sorted_read_pages_stale_withholding(self):
        source=Path(self.temp.name)/'large.csv';source.write_text(''.join(str(i)+'\n' for i in range(11000,0,-1)))
        job=self.terminal(self.create(mode='batches',source_path=str(source),column_types={'1':'number'}),True)
        self.assertEqual((job['status'],job['total']),('prepared',11000));self.settled(job['job_id']);job=self.terminal(self.start(job));self.assertEqual(job['status'],'completed');self.settled(job['job_id']);self.jobs.release(job['job_id'])
        job=self.create(action='list',r2=11000,sort=[dict(col=1)]);job=self.terminal(self.start(job));self.assertEqual(job['matches'],11000);self.assertEqual([r['row'] for r in job['results'][:3]],[11000,10999,10998]);self.assertEqual(self.jobs.view(job['job_id'],100,2)['results'][0]['row'],10900)
        self.settled(job['job_id']);self.book.mutate(dict(action='edit',operation_id='changed',expected_state=self.book.state(),cells=[dict(row=1,col=1,source='0')]))
        stale=self.jobs.view(job['job_id']);self.assertEqual(stale['status'],'stale');self.assertNotIn('results',stale);self.jobs.release(job['job_id'])
        job=self.create(action='find',r2=11000,needle='10999');job=self.terminal(self.start(job));self.assertEqual(job['results'],[dict(row=2,col=1,text='10999')])

    def test_a_running_job_answers_while_its_journal_is_locked(self):
        self.book.mutate(dict(action="edit", operation_id="rows", expected_state=self.book.state(),
                              cells=[dict(row=row, col=1, source=str(row)) for row in range(1, 1001)]))
        reached, go_on, real = threading.Event(), threading.Event(), Workbook.range_cells

        def cells(source, *args):
            reached.set()
            self.assertTrue(go_on.wait(30))
            return real(source, *args)
        with patch.object(Workbook, "range_cells", cells):
            job = self.start(self.create(action="find", r2=1000, needle="1000"))
            identifier, path = job["job_id"], self.jobs.path(job["job_id"])
            try:
                self.assertTrue(reached.wait(30))
                with closing(sqlite3.connect(path, isolation_level=None)) as db:
                    db.execute("BEGIN EXCLUSIVE")  # Like a save that waits for a slow disk.
                    view = self.jobs.view(identifier)
                    self.assertEqual((view["status"], view["execution_id"]), ("running", job["execution_id"]))
                    with self.assertRaises(EngineError) as error:
                        self.jobs.cancel(identifier, dict(execution_id="0" * 32))
                    self.assertEqual(error.exception.body["code"], "STALE_PLAN")
                    self.assertFalse(self.jobs.active[identifier][0].is_set())
                    self.assertEqual(self.jobs.cancel(identifier, dict(execution_id=job["execution_id"]))["status"], "running")
                    db.execute("ROLLBACK")
            finally:
                go_on.set()
            self.assertEqual(self.terminal(self.jobs.view(identifier))["status"], "cancelled")
            self.settled(identifier)
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("BEGIN EXCLUSIVE")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):  # A job that has ended is only in its journal.
                self.jobs.view(identifier)
        self.assertEqual(self.jobs.known, {})

    def test_a_read_job_saves_its_progress_by_time_and_not_by_rows(self):
        self.book.mutate(dict(action="edit", operation_id="rows", expected_state=self.book.state(),
                              cells=[dict(row=row, col=1, source=str(row)) for row in range(1, 5001)]))
        for options in (dict(action="find", needle="5000"), dict(action="list", sort=[dict(col=1)])):
            for seconds in (0, 3600):
                with self.subTest(options=options, seconds=seconds):
                    saved, real = [], self.jobs.save
                    with patch("datahorizon.operation_jobs.PROGRESS_SECONDS", seconds), \
                            patch.object(self.jobs, "save", lambda db, meta: (saved.append(meta["processed"]), real(db, meta))):
                        job = self.terminal(self.start(self.create(r2=5000, **options)))
                        self.settled(job["job_id"])
                    self.assertEqual((job["status"], job["processed"]), ("completed", 5000))
                    if seconds:
                        self.assertEqual([number for number in saved if number], [5000])
                    else:
                        self.assertGreater(len(set(saved)), 4)
                    self.jobs.release(job["job_id"])

    def test_sorted_pages_match_ordinary_list_for_mixed_types_filters_and_stable_ties(self):
        values = [
            ("", "null"), ("#N/A", "error"), ("TRUE", "boolean"), ("str", "text"),
            ("12:30:00", "time"), ("2026-01-02", "date"), ("3", "number"),
            ("", "text"), ("2026-01-02T00:00:00", "datetime"), ("#DIV/0!", "error"),
            ("=6/2", "formula"), ("FALSE", "boolean"), None,
        ]
        cells = [dict(row=1, col=1, source="Value")]
        for row in range(2, 1102):
            item = values[(row-2) % len(values)]
            if item:
                cells.append(dict(row=row, col=1, source=item[0], kind=item[1]))
            cells.append(dict(row=row, col=2, source=str(row % 5)))
        self.book.mutate(dict(action="edit", operation_id="mixed", expected_state=self.book.state(), cells=cells))
        before = self.book.state()
        for descending in (False, True):
            args = dict(r2=1101, c2=2, header=True, filters=[dict(col=2, op=">", value=0)],
                        sort=[dict(col=1, descending=descending), dict(col=2, descending=not descending)])
            expected = self.book.list_view("Sheet1", args)["rows"][1:]
            job = self.terminal(self.start(self.create(action="list", **args)))
            self.assertEqual(job["status"], "completed", job.get("error"))
            self.assertEqual(job["matches"], len(expected))
            rows = []
            for offset in range(0, len(expected), 127):
                page = self.jobs.view(job["job_id"], offset, 127)
                rows.extend(item["row"] for item in page["results"])
                self.assertEqual(page["has_more"], len(rows) < len(expected))
            self.assertEqual(rows, expected)
            self.assertEqual(self.book.state(), before)
            self.settled(job["job_id"])
            self.jobs.release(job["job_id"])

    def test_blank_error_and_empty_text_order_is_explicit(self):
        self.book.mutate(dict(action="edit", operation_id="sort-types", expected_state=self.book.state(), cells=[
            dict(row=1, col=1, source="", kind="null"), dict(row=2, col=1, source="", kind="text"),
            dict(row=3, col=1, source="TRUE"), dict(row=4, col=1, source="#N/A", kind="error"),
            dict(row=5, col=1, source="4"), dict(row=6, col=1, source="09:00:00", kind="time"),
            dict(row=7, col=1, source="2026-01-01", kind="date")]))
        for descending, expected in [(False, [5, 7, 6, 2, 3, 4, 1, 8]), (True, [1, 8, 4, 3, 2, 6, 7, 5])]:
            args = dict(r2=8, sort=[dict(col=1, descending=descending)])
            self.assertEqual(self.book.list_view("Sheet1", args)["rows"], expected)
            job = self.terminal(self.start(self.create(action="list", **args)))
            self.assertEqual(job["status"], "completed", job.get("error"))
            self.assertEqual([item["row"] for item in job["results"]], expected)
            self.settled(job["job_id"])

    def test_external_auto_error_sorts_as_shown_without_rewriting_the_input(self):
        self.book.mutate(dict(action="edit", operation_id="seed-errors", expected_state=self.book.state(), cells=[
            dict(row=1, col=1, source="#N/A", kind="error"), dict(row=2, col=1, source="#REF!", kind="text"),
            dict(row=4, col=1, source="TRUE")]))
        sheet = self.book.sheet("Sheet1")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,3,1,'#ref!','auto')", (sheet,))
        self.book.refresh()
        options = dict(r2=5, sort=[dict(col=1)])
        values = self.book.list_values("Sheet1", dict(expected_state=self.book.state(), **options))
        self.assertEqual(values["source_rows"], [2, 4, 1, 3, 5])
        self.assertEqual(values["rows"][3][0]["error"], "#REF!")
        job = self.terminal(self.start(self.create(action="list", **options)))
        self.assertEqual(job["status"], "completed", job.get("error"))
        self.assertEqual([v["row"] for v in job["results"]], values["source_rows"])
        self.assertEqual(self.book.list_view("Sheet1", dict(r2=5, filters=[
            dict(col=1, op="=", value="#REF!")]))["rows"], [2])
        self.assertEqual(self.book.raw(sheet, 3, 1), dict(source="#ref!", kind="auto", style={}))

    def test_sort_checks_merged_rows_across_batches_before_publishing(self):
        self.book.mutate(dict(action="merge_cells", operation_id="merge", expected_state=self.book.state(),
                              r1=501, c1=2, r2=502, c2=2))
        args = dict(r2=1001, c2=2, header=True, sort=[dict(col=1)])
        with self.assertRaises(EngineError) as error:
            self.book.list_view("Sheet1", args)
        self.assertEqual(error.exception.body["code"], "MERGE_IN_SORT")
        job = self.terminal(self.start(self.create(action="list", **args)))
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["code"], "MERGE_IN_SORT")
        self.assertNotIn("results", job)

    def test_formula_error_is_not_a_literal_sort_key(self):
        self.book.mutate(dict(action="edit", operation_id="divide", expected_state=self.book.state(),
                              cells=[dict(row=1, col=1, source="=1/0"), dict(row=1, col=2, source="5")]))
        for options in (dict(r2=2, sort=[dict(col=1)]), dict(r2=1, sort=[dict(col=1)]),
                        dict(r2=2, sort=[dict(col=2), dict(col=1)])):
            with self.subTest(options=options):
                args = dict(c2=2, **options)
                with self.assertRaises(EngineError) as error:
                    self.book.list_view("Sheet1", args)
                self.assertEqual(error.exception.body["code"], "CALCULATION_ERROR")
                job = self.terminal(self.start(self.create(action="list", **args)))
                self.assertEqual(job["status"], "failed")
                self.assertEqual(job["error"]["code"], "CALCULATION_ERROR")
                self.assertNotIn("results", job)
                self.settled(job["job_id"])

    def test_spool_budget_counts_sort_text_even_when_pages_only_return_row_numbers(self):
        self.book.mutate(dict(action="edit", operation_id="text", expected_state=self.book.state(),
                              cells=[dict(row=r, col=1, source="é" * 64) for r in range(1, 4)]))
        with patch("datahorizon.operation_jobs.MAX_RESULT_BYTES", 300):
            job = self.terminal(self.start(self.create(action="list", r2=3, sort=[dict(col=1)])))
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["code"], "LIMIT")
        self.assertNotIn("results", job)

    def test_rest_cancellation_does_not_wait_for_writer_lock(self):
        with Service() as server:
            info=server.dispatch('POST','/v1/open',dict(path=str(Path(self.temp.name)/'cancel.dhwb'),create=True));engine=server.workbooks[info['id']];jobs=engine.operation_jobs();base='/v1/workbooks/'+info['id']+'/operation-jobs'
            job=jobs.create(dict(job_id='rest-cancel',expected_state=engine.state()));jobs.append(job['job_id'],[dict(row=1,col=1,source='1')]);job=jobs.seal(job['job_id'])
            entered=threading.Event();release=threading.Event();returned=threading.Event();original=engine.put
            def blocked(*args):entered.set();release.wait(2);return original(*args)
            def cancel():server.dispatch('POST',base+'/rest-cancel/cancel',{});returned.set()
            with patch.object(engine,'put',blocked):
                server.dispatch('POST',base+'/rest-cancel/start',dict(plan_digest=job['plan_digest'],expected_state=engine.state()));self.assertTrue(entered.wait(1));thread=threading.Thread(target=cancel);thread.start();timely=returned.wait(.25);release.set();thread.join(2)
            self.assertTrue(timely,'Cancel must signal the worker while its transaction owns the writer lock')
            for _ in range(200):
                result=jobs.view(job['job_id'])
                if result['status']!='running':break
                time.sleep(.005)
            self.assertEqual(result['status'],'cancelled');self.assertEqual(result['batches'][0]['receipt']['outcome'],'rolled_back')

    def test_find_no_output_scan_observes_cancellation(self):
        sheet=self.book.sheet('Sheet1')
        self.book.db.execute('BEGIN');self.book.db.executemany("INSERT INTO cells(sheet_id,row,col,source) VALUES(?,?,2,'unrelated')",[(sheet,r) for r in range(1,1001)]);self.book.db.commit()
        job=self.create(action='find',r2=1000,needle='absent');identifier=job['job_id'];original=Workbook.range_cells
        def cancelled(source,*args):
            if source.readonly:
                with self.jobs.lock:self.jobs.active[identifier][0].set()
            yield from original(source,*args)
        started=time.monotonic()
        with patch.object(Workbook,'range_cells',cancelled):job=self.terminal(self.start(job));self.settled(identifier)
        self.assertEqual(job['status'],'cancelled');self.assertEqual(job['matches'],0)
        self.assertLess(time.monotonic()-started,3);self.assertEqual(self.book.db.execute('SELECT count(*) FROM cells').fetchone()[0],1000)
        self.jobs.release(identifier)

    def test_close_cancels_worker_waiting_for_engine_without_post_close_write(self):
        job=self.stage()
        with self.book.lock:
            self.start(job);self.book.close()
        self.settled(job['job_id']);self.assertEqual(self.jobs.view(job['job_id'])['status'],'cancelled')
        self.book=Workbook(self.path);self.jobs=self.book.operation_jobs();self.assertEqual(self.book.read('Sheet1',dict(r2=3))['cells'],[])

    def test_atomic_mode_ignores_batch_count_and_readonly_refuses_before_admission(self):
        job=self.create(batch_size=1)
        self.jobs.append(job['job_id'],[dict(row=r,col=1,source='1') for r in range(1,1001)]);self.jobs.append(job['job_id'],[dict(row=1001,col=1,source='1')]);job=self.jobs.seal(job['job_id'])
        self.book.close();self.book=Workbook(self.path,readonly=True);self.jobs=self.book.operation_jobs()
        with self.assertRaises(EngineError) as error:self.start(job,True)
        self.assertEqual(error.exception.body['code'],'READ_ONLY');self.assertEqual(self.jobs.view(job['job_id'])['batches'],[]);self.assertTrue(self.jobs.release(job['job_id'])['released'])

    def test_sdk_job_execution_preserves_pending_operation_guard(self):
        with LocalService() as client,client.open(Path(self.temp.name)/'pending.dhwb',create=True) as book:
            book.pending_operation='retain-unknown-operation'
            try:
                with patch.object(client,'request',side_effect=AssertionError('Do not send a job execution before reconciliation')):
                    for action in ('start','resume'):
                        with self.assertRaises(UnknownOutcome) as error:book.operation_job('retained-job',action,plan_digest='reviewed',expected_state=book.state)
                        self.assertEqual(error.exception.operation_id,book.pending_operation)
                    book._refresh_receipt=dict(operation_id=book.pending_operation,outcome='committed')
                    with self.assertRaises(MetadataRefreshError):book.operation_job('retained-job','start')
            finally:book.pending_operation=None;book._refresh_receipt=None

    def test_cli_start_and_sdk_paging_follow_the_managed_list_order(self):
        path = Path(self.temp.name) / "mixed-list.dhwb"
        with LocalService() as client, client.open(path, create=True) as book:
            book.apply("edit", cells=[dict(row=1, col=1, source="Value"), dict(row=2, col=1, source="7"),
                                      dict(row=3, col=1, source="#N/A", kind="error"),
                                      dict(row=4, col=1, source="2"), dict(row=6, col=1, source="TRUE")])
            args = dict(header=True, r2=6, c2=1, sort=[dict(col=1)])
            rows = client.request(book.base + "/list", args)["rows"]
            self.assertEqual(rows, [1, 4, 2, 6, 3, 5])
            self.assertEqual(book.list_values(**args)["source_rows"], rows)
            job = book.create_job("list", **args)
            command = [sys.executable, "-m", "datahorizon.cli", "--url", client.url, str(path),
                       "job", "start", "--job-id", job["job_id"]]
            output = subprocess.run(command, input=json.dumps(dict(plan_digest=job["plan_digest"])),
                                    capture_output=True, text=True, env={**os.environ, "DATAHORIZON_TOKEN": client.token},
                                    timeout=15)
            self.assertEqual(output.returncode, 0, output.stderr)
            result = json.loads(output.stdout)
            self.assertEqual(result["status"], "completed", result.get("error"))
            self.assertEqual([item["row"] for item in result["results"]], rows[1:])
            page = book.operation_job(job["job_id"], offset=2, limit=2)
            self.assertEqual([item["row"] for item in page["results"]], [6, 3])
            book.set(2, 1, "8")
            self.assertEqual(book.operation_job(job["job_id"])["status"], "stale")

    def test_rest_sdk_cli_disk_staging_and_review(self):
        with LocalService() as client,client.open(Path(self.temp.name)/'rest.dhwb',create=True) as book:
            job=book.create_job();identifier=job['job_id'];book.operation_job(identifier,'append',cells=[dict(row=1,col=1,source='00123',kind='text')]);job=book.operation_job(identifier,'seal')
            command=[sys.executable,'-m','datahorizon.cli','--url',client.url,str(Path(self.temp.name)/'rest.dhwb'),'job','start','--job-id',identifier]
            output=subprocess.run(command,input=json.dumps(dict(plan_digest=job['plan_digest'])),capture_output=True,text=True,env={**os.environ,'DATAHORIZON_TOKEN':client.token},timeout=15)
            self.assertEqual(output.returncode,0,output.stderr);self.assertEqual(json.loads(output.stdout)['status'],'completed');self.assertEqual(book.read(r2=1,c2=1)['cells'][0]['value'],'00123')
        self.assertIn('/v1/workbooks/{workbook}/operation-jobs/{job}/resume',openapi()['paths'])
