# SPDX-License-Identifier: GPL-3.0-only
"""Applying a prepared import stage as one workbook_import operation, replacing an empty workbook or adding sheets."""
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import copy
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from xlsx_builder import workbook_bytes

from datahorizon import engine as engine_module
from datahorizon import service as service_module
from datahorizon.client import APIError
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import STAGE_PATH, EngineError, Workbook
from datahorizon.import_stage import ImportStage, StageReader, open_readonly
from datahorizon.service import Service, openapi
from datahorizon.workbook_code import fingerprint

FIDELITY = Path(__file__).resolve().parent/'fixtures'/'fidelity.xlsx'
IMPORT_HOOK = Path(__file__).resolve().parent/'fixtures'/'import_hook.py'


def large_workbook(rows, cols=10):
    data = ''.join(f'<row r="{r}">' + ''.join(f'<c r="{chr(64+c)}{r}"><v>{r*c}</v></c>' for c in range(1, cols+1)) + '</row>'
                   for r in range(1, rows+1))
    return workbook_bytes({'Big': data})


def build_stage(path, sheets, source=None):
    """Write a finished stage directly: sheets is a list of (name, cells)."""
    Path(path).touch()
    stage = ImportStage(path)
    try:
        for name, cells in sheets:
            stage.sheet(name)
            if cells: stage.cells(cells)
        return stage.finish(ConversionReport(), {"source": source or {"kind": "upload", "upload_id": "test"}})
    finally:
        stage.close()


# Cells whose stored form differs from what the reader produced: the per-cell edit path drops an empty unstyled
# auto cell, resolves auto formulas, and stores text-formatted entries as text.
NORMALISED = [{"row": 1, "col": 1, "source": "", "kind": "auto", "style": {}},
              {"row": 1, "col": 2, "source": "=1+1", "kind": "auto", "style": {}},
              {"row": 1, "col": 3, "source": "12", "kind": "auto", "style": {"format": "text"}},
              {"row": 2, "col": 1, "source": "", "kind": "null", "style": {}},
              {"row": 2, "col": 2, "source": "", "kind": "auto", "style": {"bold": True}},
              {"row": 2, "col": 3, "source": "2024-02-29", "kind": "date", "style": {"format": "date_iso"}},
              {"row": 3, "col": 1, "source": "7", "kind": "auto", "style": {"decimals": 3}}]


def stored_rows(engine):
    with engine.lock:
        return engine.db.execute("SELECT sheets.name, row, col, source, kind, style FROM cells JOIN sheets ON sheets.id = cells.sheet_id "
                                 "ORDER BY sheets.name, row, col").fetchall()


def number_cells(count, start=1):
    return [{"row": row, "col": 1, "source": str(row), "kind": "number", "style": {}} for row in range(start, start+count)]


class ServiceStageImportTests(unittest.TestCase):
    """The REST path: the service resolves stage_id to its staging file and releases it after a successful apply."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.service = Service(staging_root=self.temp/'staging')
        worker = threading.Thread(target=self.service.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        def stop():
            self.service.shutdown(); worker.join(timeout=2); self.service.server_close()
        self.addCleanup(stop)
        self.book = self.open(self.temp/'book.dhwb', create=True)

    def request(self, method, path, body=None, content_type='application/json'):
        connection = http.client.HTTPConnection('127.0.0.1', self.service.server_port, timeout=120)
        try:
            data = body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode()
            connection.request(method, path, body=data if method != 'GET' else None,
                               headers={'Authorization': 'Bearer '+self.service.token, 'Content-Type': content_type})
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            connection.close()

    def call(self, path, body=None, method='POST'):
        status, result = self.request(method, path, body)
        if status != 200: raise APIError(status, result)
        return result

    def open(self, path, create=False):
        return self.call('/v1/open', {'path': str(path), 'create': create})['id']

    def info(self, book=None):
        return self.call(f'/v1/workbooks/{book or self.book}', method='GET')

    def state(self):
        return self.info()['state']

    def sheet_names(self):
        return [sheet['name'] for sheet in self.info()['sheets']]

    def operate(self, request, book=None):
        request = {'expected_state': self.info(book)['state'], **request}
        request.setdefault('operation_id', 'op-'+str(time.monotonic_ns()))
        return self.call(f'/v1/workbooks/{book or self.book}/operations', request)

    def cells(self, sheet, **area):
        return self.call(f'/v1/workbooks/{self.book}/range', {'sheet': sheet, **area})['cells']

    def wait(self, job_id):
        deadline = time.monotonic()+120
        while time.monotonic() < deadline:
            job = self.call('/v1/jobs/'+job_id, method='GET')
            if job['status'] != 'running':
                self.assertEqual(job['status'], 'completed', job)
                return job['result']
            time.sleep(.01)
        self.fail('Preparation did not finish')

    def prepare(self, data=FIDELITY, job_id='stage', **request):
        if isinstance(data, Path):
            request = {'source_path': str(data), **request}
        else:
            self.assertEqual(self.request('PUT', '/v1/uploads/'+job_id, data, 'application/octet-stream')[0], 200)
            request = {'upload_id': job_id, **request}
        self.call('/v1/import/xlsx/jobs', {'job_id': job_id, 'scope': 'workbook', **request})
        return self.wait(job_id)

    def apply(self, summary, target=None, book=None, **extra):
        request = {'action': 'workbook_import', 'stage_id': summary['stage_id'], 'stage_digest': summary['stage_digest'], **extra}
        if target is not None: request['target'] = target
        return self.operate(request, book)

    def prepare_cells(self, job_id, sheets):
        stage = self.service.staging.new('stage', job_id)
        self.service.jobs.start({'job_id': job_id}, lambda payload, checkpoint: build_stage(stage, sheets), 'xlsx',
                                on_discard=lambda: self.service.staging.release('stage', job_id))
        return self.wait(job_id)

    def stage_exists(self, stage_id):
        try: self.service.staging.path('stage', stage_id)
        except EngineError: return False
        return True

    @contextmanager
    def held_apply(self, summary, book=None):
        """Pause an admitted operation while another handler exercises the shared job."""
        book = book or self.book
        engine = self.service.workbooks[book]
        original = engine.mutate
        admitted, resume = threading.Event(), threading.Event()
        def held(*args, **kwargs):
            admitted.set()
            if not resume.wait(10): raise AssertionError("Timed out waiting for concurrent request")
            return original(*args, **kwargs)
        body = dict(action='workbook_import', stage_id=summary['stage_id'], stage_digest=summary['stage_digest'],
                    operation_id='held', expected_state=self.info(book)['state'])
        with patch.object(engine, 'mutate', held), ThreadPoolExecutor(1) as executor:
            future = executor.submit(self.request, 'POST', f'/v1/workbooks/{book}/operations', body)
            try:
                self.assertTrue(admitted.wait(5))
                yield future
            finally:
                resume.set()

    def age_review(self):
        with self.service.jobs.lock:
            self.service.jobs.entries['stage']['finished'] = time.monotonic()-3600

    def test_apply_holds_job_and_file_during_expiry_release_and_cancel(self):
        review = self.prepare()
        with self.held_apply(review) as future:
            self.age_review()
            self.assertEqual(self.call('/v1/jobs/stage', method='GET')['result'], review)
            for action in ('release', 'cancel'):
                status, error = self.request('POST', '/v1/jobs/stage/'+action)
                self.assertEqual((status, error['code']), (409, 'STAGE_IN_USE'))
            with patch.object(self.service.staging, 'retention', -1):
                self.assertEqual(self.service.staging.sweep(), 0)
            self.assertTrue(self.stage_exists('stage'))
            self.assertTrue(self.prepare(job_id='other')['can_import'])
        status, receipt = future.result()
        self.assertEqual((status, receipt['outcome']), (200, 'committed'))
        self.assertFalse(self.stage_exists('stage'))
        self.assertEqual(self.request('GET', '/v1/jobs/stage')[0], 404)
        self.assertTrue(self.stage_exists('other'))

    def test_second_workbook_cannot_consume_a_busy_stage(self):
        review = self.prepare()
        other = self.open(self.temp/'other.dhwb', create=True)
        with self.held_apply(review) as future:
            with self.assertRaises(APIError) as raised:
                self.apply(review, book=other, operation_id='second')
            error = raised.exception.body
            self.assertEqual((raised.exception.status, error['code'], error['operation_id'], error['outcome']),
                             (409, 'STAGE_IN_USE', 'second', 'rejected'))
            self.assertEqual(self.info(other)['sheets'][0]['name'], 'Sheet1')
        self.assertEqual(future.result()[1]['outcome'], 'committed')
        self.assertFalse(self.stage_exists('stage'))

    def test_cancel_operation_rolls_back_and_renews_stage_retention(self):
        review = self.prepare()
        path = f'/v1/workbooks/{self.book}/operations/held'
        with self.held_apply(review) as future:
            self.age_review()
            self.assertTrue(self.call(path+'/cancel')['cancel_requested'])
        error = future.result()[1]
        self.assertEqual((error['code'], error['outcome']), ('CANCELLED', 'rolled_back'))
        self.assertEqual(self.call(path, method='GET')['code'], 'CANCELLED')
        self.assertEqual(self.sheet_names(), ['Sheet1'])
        self.assertEqual(self.call('/v1/jobs/stage', method='GET')['result'], review)
        self.assertEqual(self.apply(review)['outcome'], 'committed')

    def test_shutdown_drains_apply_before_cleaning_review_storage(self):
        review = self.prepare()
        stage = self.service.staging.path('stage', 'stage')
        with ThreadPoolExecutor(1) as executor:
            with self.held_apply(review) as future:
                event = self.service.active_operations[self.service.workbooks[self.book], 'held']
                self.service.shutdown()
                closed = executor.submit(self.service.server_close)
                self.assertTrue(event.wait(3))
                deadline = time.monotonic()+3
                while not self.service.jobs.stopping and time.monotonic() < deadline:
                    time.sleep(.005)
                self.assertTrue(self.service.jobs.stopping)
                self.assertTrue(stage.is_file())
                self.assertFalse(closed.done())
            closed.result(timeout=5)
        self.assertFalse(self.service.staging.root.exists())
        self.assertEqual(future.result()[1]['code'], 'CANCELLED')
        with closing(Workbook(self.temp/'book.dhwb')) as reopened:
            self.assertEqual(reopened.operation('held')['outcome'], 'rolled_back')
            self.assertEqual([s['name'] for s in reopened.info()['sheets']], ['Sheet1'])

    def test_expired_review_cannot_apply_without_an_intervening_poll(self):
        review = self.prepare()
        self.age_review()
        with self.assertRaises(APIError) as raised: self.apply(review)
        self.assertEqual((raised.exception.status, raised.exception.body['code']), (404, 'JOB_NOT_FOUND'))
        self.assertFalse(self.stage_exists('stage'))
        self.assertEqual(self.sheet_names(), ['Sheet1'])

    def test_failed_stage_deletion_keeps_receipt_and_prevents_reuse(self):
        review = self.prepare()
        with patch.object(self.service.staging, 'release', side_effect=PermissionError('busy stage')), \
                patch.object(service_module, 'sys') as log:
            receipt = self.apply(review)
        self.assertTrue(log.stderr.write.called)
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertTrue(self.stage_exists('stage'))
        other = self.open(self.temp/'other.dhwb', create=True)
        with self.assertRaises(APIError) as raised: self.apply(review, book=other)
        self.assertEqual((raised.exception.status, raised.exception.body['code']), (404, 'JOB_NOT_FOUND'))
        with patch.object(self.service.staging, 'retention', -1):
            self.assertEqual(self.service.staging.sweep(), 1)

    def test_replay_during_another_apply_does_not_disturb_new_review(self):
        review = self.prepare()
        body = dict(action='workbook_import', stage_id='stage', stage_digest=review['stage_digest'],
                    operation_id='first', expected_state=self.state())
        path = f'/v1/workbooks/{self.book}/operations'
        receipt = self.call(path, body)
        other = self.open(self.temp/'other.dhwb', create=True)
        new = self.prepare(large_workbook(3))
        with self.held_apply(new, other) as future:
            self.assertEqual(self.call(path, body), receipt)
            self.assertEqual(self.call('/v1/jobs/stage', method='GET')['result'], new)
        self.assertEqual(future.result()[1]['outcome'], 'committed')
        self.assertFalse(self.stage_exists('stage'))

    def test_committed_stage_is_spent_even_when_calculation_reset_fails(self):
        review = self.prepare()
        engine = self.service.workbooks[self.book]
        with patch.object(engine.session, 'on_commit', side_effect=RuntimeError('cache failure')):
            with self.assertRaises(APIError) as raised: self.apply(review, operation_id='reconcile')
        self.assertEqual(raised.exception.body['outcome'], 'unknown')
        receipt = self.call(f'/v1/workbooks/{self.book}/operations/reconcile', method='GET')
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertFalse(self.stage_exists('stage'))
        self.assertEqual(self.request('GET', '/v1/jobs/stage')[0], 404)

    def test_stage_reader_close_error_preserves_the_recorded_result(self):
        review = self.prepare()
        original = StageReader.close
        def fail_close(reader):
            original(reader)
            raise sqlite3.OperationalError('stage close failed')
        with patch.object(StageReader, 'close', fail_close), self.assertLogs(engine_module.__name__, 'ERROR'):
            receipt = self.apply(review, operation_id='finished')
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertEqual(self.call(f'/v1/workbooks/{self.book}/operations/finished', method='GET'), receipt)
        self.assertFalse(self.stage_exists('stage'))

    def test_replacement_after_commit_is_left_alone(self):
        review = self.prepare()
        stage = self.service.staging.path('stage', 'stage')
        engine = self.service.workbooks[self.book]
        original = engine.mutate
        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            stage.rename(self.temp/'spent.stage')
            stage.write_bytes(b'other file')
            return result
        with patch.object(engine, 'mutate', replace):
            self.assertEqual(self.apply(review)['outcome'], 'committed')
        self.assertEqual(stage.read_bytes(), b'other file')
        self.assertEqual(self.request('GET', '/v1/jobs/stage')[0], 404)

    def test_stage_altered_after_review_is_refused(self):
        summary = self.prepare(FIDELITY)
        with closing(sqlite3.connect(self.service.staging.path('stage', summary['stage_id']))) as db, db:
            # The stage's cells table is WITHOUT ROWID, so the brief's rowid selector is spelled with the primary key.
            db.execute("UPDATE cells SET source='999' WHERE (sheet, row, col) IN (SELECT sheet, row, col FROM cells LIMIT 1)")
        with self.assertRaises(APIError) as raised: self.apply(summary)
        self.assertEqual(raised.exception.body['code'], 'STALE_PLAN')
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(self.sheet_names(), ['Sheet1'])
        self.assertTrue(self.stage_exists(summary['stage_id']), 'a refused apply keeps the stage for another try')

    def test_source_file_replaced_after_review_is_refused(self):
        source = self.temp/'source.xlsx'
        shutil.copyfile(FIDELITY, source)
        summary = self.prepare(source)
        before = self.state()
        info = source.stat()
        os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns+1_000_000_000))
        with self.assertRaises(APIError) as raised: self.apply(summary)
        self.assertEqual(raised.exception.body['code'], 'STALE_PLAN')
        self.assertEqual(self.sheet_names(), ['Sheet1'])
        self.assertEqual(self.cells('Sheet1'), [])
        self.assertEqual(self.state().split(':')[0], before.split(':')[0])
        source.unlink()
        with self.assertRaises(APIError) as raised: self.apply(summary)
        self.assertEqual(raised.exception.body['code'], 'STALE_PLAN')
        self.assertTrue(self.stage_exists(summary['stage_id']))

    def test_add_sheets_appends_and_keeps_existing_cells_and_modules(self):
        self.operate({'action': 'edit', 'sheet': 'Sheet1', 'cells': [{'row': 2, 'col': 3, 'source': '41'}]})
        self.operate({'action': 'sheet_add', 'name': 'Notes'})
        engine = self.service.workbooks[self.book]
        with engine.lock: code = fingerprint(engine.db)
        self.operate({'action': 'module_save', 'name': 'Rules', 'source': 'x = 1\n', 'macros': [], 'fingerprint': code})
        self.operate({'action': 'name_save', 'name': 'Answer', 'reference': 'Sheet1!C2'})
        before = self.info()
        summary = self.prepare(FIDELITY)
        receipt = self.apply(summary, 'add_sheets')
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertEqual(receipt['imported'], {'sheets': 3, 'cells': summary['stored_cells'], 'charts': 0})
        after = self.info()
        self.assertEqual([s['name'] for s in after['sheets']], ['Sheet1', 'Notes', 'Inputs', 'Summary', 'Empty'])
        self.assertEqual(after['sheets'][:2], before['sheets'][:2])
        self.assertIsNone(after['undo'])
        self.assertEqual(self.cells('Sheet1', r1=2, c1=3)[0]['value'], 41)
        code_view = self.call(f'/v1/workbooks/{self.book}/code', {'expected_state': after['state']})
        self.assertEqual([module['name'] for module in code_view['modules']], ['Rules'])
        names = self.call(f'/v1/workbooks/{self.book}/names', {'expected_state': after['state']})
        self.assertEqual([item['name'] for item in names['names']], ['Answer'])
        self.assertFalse(self.stage_exists(summary['stage_id']), 'a successful apply releases the stage')
        with self.assertRaises(APIError) as raised: self.call('/v1/jobs/'+summary['stage_id'], method='GET')
        self.assertEqual(raised.exception.body['code'], 'JOB_NOT_FOUND')

    def test_add_sheets_name_conflict_rejects_everything(self):
        self.operate({'action': 'sheet_add', 'name': 'inputs'})
        self.operate({'action': 'sheet_add', 'name': 'EMPTY'})
        self.operate({'action': 'edit', 'sheet': 'Sheet1', 'cells': [{'row': 1, 'col': 1, 'source': '1'}]})
        before = self.info()
        summary = self.prepare(FIDELITY)
        with self.assertRaises(APIError) as raised: self.apply(summary, 'add_sheets')
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(raised.exception.body['code'], 'SHEET_NAME_CONFLICT')
        self.assertEqual(raised.exception.body['conflicts'], ['Inputs', 'Empty'])
        after = self.info()
        self.assertEqual(after['sheets'], before['sheets'])
        self.assertEqual(after['state'].split(':')[1], before['state'].split(':')[1])
        self.assertTrue(self.stage_exists(summary['stage_id']))

    def test_replace_empty_keeps_the_existing_destination_rule(self):
        self.operate({'action': 'edit', 'sheet': 'Sheet1', 'cells': [{'row': 1, 'col': 1, 'source': '1'}]})
        summary = self.prepare(FIDELITY)
        with self.assertRaises(APIError) as raised: self.apply(summary)
        self.assertEqual(raised.exception.body['code'], 'DESTINATION_NOT_EMPTY')
        with self.assertRaises(APIError) as raised: self.apply(summary, 'sideways')
        self.assertEqual(raised.exception.body['code'], 'INVALID_ARGUMENT')
        self.assertEqual(self.sheet_names(), ['Sheet1'])

    def test_staged_import_equals_small_path_import(self):
        summary = self.prepare(FIDELITY)
        staged_receipt = self.apply(summary)
        inline = self.call('/v1/import/xlsx/jobs', {'job_id': 'inline', 'scope': 'workbook',
                                                   'file_base64': base64.b64encode(FIDELITY.read_bytes()).decode()})
        reviewed = self.wait(inline['job_id'])
        small = self.open(self.temp/'small.dhwb', create=True)
        small_receipt = self.operate({'action': 'workbook_import', 'sheets': reviewed['workbook_sheets']}, small)
        for key in ('changed_cells', 'changed_records', 'imported'):
            self.assertEqual(staged_receipt[key], small_receipt[key], key)
        exported = []
        for book in (self.book, small):
            engine = self.service.workbooks[book]
            snapshot = engine.read_workbook()
            snapshot.pop('state')
            snapshot.pop('chart_sheets')  # keyed by sheet id, which differs between workbooks
            exported.append(snapshot)
        self.assertEqual(exported[0], exported[1])
        self.assertEqual(sum(len(sheet['cells']) for sheet in exported[0]['sheets']), summary['stored_cells'])
        self.assertEqual(stored_rows(self.service.workbooks[self.book]), stored_rows(self.service.workbooks[small]))

    def test_staged_cells_are_stored_exactly_as_edits_would_store_them(self):
        summary = self.prepare_cells('normalised', [('Inputs', copy.deepcopy(NORMALISED))])
        self.assertEqual(summary['stored_cells'], len(NORMALISED)-1)
        staged_receipt = self.apply(summary)
        small = self.open(self.temp/'small.dhwb', create=True)
        small_receipt = self.operate({'action': 'workbook_import', 'sheets': [{'name': 'Inputs', 'cells': copy.deepcopy(NORMALISED)}]}, small)
        self.assertEqual(staged_receipt['imported'], {'sheets': 1, 'cells': len(NORMALISED)-1, 'charts': 0})
        self.assertEqual(small_receipt['imported'], staged_receipt['imported'])
        self.assertEqual(small_receipt['changed_cells'], staged_receipt['changed_cells'])
        staged_rows = stored_rows(self.service.workbooks[self.book])
        self.assertEqual(staged_rows, stored_rows(self.service.workbooks[small]))
        self.assertEqual([(row, col, kind) for _, row, col, _, kind, _ in staged_rows],
                         [(1, 2, 'formula'), (1, 3, 'text'), (2, 1, 'null'), (2, 2, 'auto'), (2, 3, 'date'), (3, 1, 'auto')])
        self.assertEqual(json.loads(staged_rows[-1][5]), {'decimals': 3, 'format': 'number'})
        self.assertEqual(self.cells('Inputs', r1=1, c1=3)[0]['value'], '12')

    def test_sixty_thousand_cells_apply_read_back_and_reopen(self):
        summary = self.prepare(large_workbook(6000))
        self.assertEqual(summary['stored_cells'], 60_000)
        before = self.state()
        receipt = self.apply(summary)
        self.assertEqual(receipt['imported'], {'sheets': 1, 'cells': 60_000, 'charts': 0})
        self.assertEqual(receipt['changed_cells'], 60_000)
        self.assertNotEqual(receipt['state'], before)
        self.assertEqual(self.state(), receipt['state'])
        self.assertEqual(self.sheet_names(), ['Big'])
        self.assertEqual(self.cells('Big', r1=1, c1=1)[0]['value'], 1)
        self.assertEqual(self.cells('Big', r1=6000, c1=10)[0]['value'], 60_000)
        self.assertEqual(self.cells('Big', r1=3001, c1=7)[0]['value'], 3001*7)
        path = self.temp/'book.dhwb'
        self.call(f'/v1/workbooks/{self.book}/close', {})
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cells').fetchone()[0], 60_000)
        with closing(Workbook(path)) as reopened:
            self.assertEqual([s['name'] for s in reopened.info()['sheets']], ['Big'])
            big = reopened.sheet('Big')
            self.assertEqual(reopened.read(big, {'r1': 6000, 'c1': 10})['cells'][0]['value'], 60_000)

    def test_retry_with_same_operation_returns_the_receipt_and_does_not_import_twice(self):
        summary = self.prepare(FIDELITY)
        request = {'action': 'workbook_import', 'stage_id': summary['stage_id'], 'stage_digest': summary['stage_digest'],
                   'operation_id': 'apply-once', 'expected_state': self.state()}
        first = self.call(f'/v1/workbooks/{self.book}/operations', request)
        self.assertFalse(self.stage_exists(summary['stage_id']))
        again = self.call(f'/v1/workbooks/{self.book}/operations', request)
        self.assertEqual(again, first)
        self.assertEqual(self.sheet_names(), ['Inputs', 'Summary', 'Empty'])
        self.assertEqual(self.state(), first['state'])
        with self.assertRaises(APIError) as raised:
            self.apply(summary, 'add_sheets')
        self.assertEqual((raised.exception.status, raised.exception.body['code']), (404, 'JOB_NOT_FOUND'))
        with self.assertRaises(APIError) as raised:
            self.call(f'/v1/workbooks/{self.book}/operations', {**request, 'target': 'add_sheets'})
        self.assertEqual(raised.exception.body['code'], 'OPERATION_ID_REUSED')
        self.assertEqual(raised.exception.body['outcome'], 'unknown')
        self.assertEqual(raised.exception.body['operation_id'], 'apply-once')
        self.assertEqual(self.call(f'/v1/workbooks/{self.book}/operations/apply-once', method='GET'), first)

    def replay_after_reusing_the_stage_id(self, hold_preparation):
        """Apply X from stage S, prepare a new workbook under job id S, then retry X after a lost response."""
        summary = self.prepare(FIDELITY, job_id='reused')
        request = {'action': 'workbook_import', 'stage_id': 'reused', 'stage_digest': summary['stage_digest'],
                   'operation_id': 'apply-x', 'expected_state': self.state()}
        first = self.call(f'/v1/workbooks/{self.book}/operations', request)
        self.assertFalse(self.stage_exists('reused'))
        release = threading.Event()
        original = service_module.read_workbook
        def held(*args):
            release.wait(30)
            return original(*args)
        with patch.object(service_module, 'read_workbook', held if hold_preparation else original):
            self.assertEqual(self.request('PUT', '/v1/uploads/reused', large_workbook(3), 'application/octet-stream')[0], 200)
            self.call('/v1/import/xlsx/jobs', {'job_id': 'reused', 'scope': 'workbook', 'upload_id': 'reused'})
            if hold_preparation:
                self.assertEqual(self.call('/v1/jobs/reused', method='GET')['status'], 'running')
            else:
                second = self.wait('reused')
            stage_file = self.service.staging.root/'stage-reused.stage'
            self.assertTrue(stage_file.exists())
            self.assertEqual(self.call(f'/v1/workbooks/{self.book}/operations', request), first)
            self.assertTrue(stage_file.exists(), 'a replayed receipt never releases a stage')
            self.assertEqual(self.sheet_names(), ['Inputs', 'Summary', 'Empty'])
            if hold_preparation:
                self.assertEqual(self.call('/v1/jobs/reused', method='GET')['status'], 'running')
                release.set()
                second = self.wait('reused')
        self.assertEqual(self.call('/v1/jobs/reused', method='GET')['result'], second)
        self.assertEqual(second['sheets'], [{'name': 'Big', 'stored_cells': 30}])
        other = self.open(self.temp/'other.dhwb', create=True)
        self.assertEqual(self.apply(second, book=other)['imported'], {'sheets': 1, 'cells': 30, 'charts': 0})
        self.assertFalse(self.stage_exists('reused'))

    def test_replayed_receipt_leaves_a_new_completed_stage_with_the_same_id(self):
        self.replay_after_reusing_the_stage_id(hold_preparation=False)

    def test_replayed_receipt_leaves_a_new_running_preparation_with_the_same_id(self):
        self.replay_after_reusing_the_stage_id(hold_preparation=True)

    def test_sheets_with_stage_and_client_supplied_stage_path_are_refused(self):
        summary = self.prepare(FIDELITY)
        with self.assertRaises(APIError) as raised:
            self.apply(summary, sheets=[{'name': 'Other', 'cells': []}])
        self.assertEqual(raised.exception.body['code'], 'INVALID_ARGUMENT')
        foreign = self.temp/'foreign.stage'
        build_stage(foreign, [('Foreign', number_cells(3))])
        for request in ({'action': 'workbook_import', 'stage_id': summary['stage_id'], 'stage_digest': summary['stage_digest'], STAGE_PATH: str(foreign)},
                        {'action': 'workbook_import', 'sheets': [{'name': 'A', 'cells': []}], STAGE_PATH: str(foreign)},
                        {'action': 'edit', 'cells': [{'row': 1, 'col': 1, 'source': '1'}], STAGE_PATH: None}):
            with self.assertRaises(APIError) as raised: self.operate(request)
            self.assertEqual(raised.exception.body['code'], 'INVALID_ARGUMENT')
        self.assertEqual(self.sheet_names(), ['Sheet1'])
        self.assertEqual(self.cells('Sheet1'), [])
        self.assertTrue(self.stage_exists(summary['stage_id']))
        with self.assertRaises(APIError) as raised:
            self.apply({'stage_id': 'missing', 'stage_digest': '0'*64})
        self.assertEqual(raised.exception.body['code'], 'JOB_NOT_FOUND')

    def test_temporal_kinds_raise_the_format_version(self):
        summary = self.prepare_cells('temporal', [('Dates', [{'row': 1, 'col': 1, 'source': '2024-02-29', 'kind': 'date', 'style': {'format': 'date_iso'}}])])
        self.assertEqual(self.info()['format_version'], 9)
        self.apply(summary)
        self.assertEqual(self.info()['format_version'], 9)
        self.assertEqual(self.cells('Dates')[0]['value_kind'], 'date')

    def test_openapi_staged_example_executes(self):
        spec = openapi(); schema = spec['components']['schemas']['WorkbookImportOperation']
        self.assertIn('STAGE_IN_USE', schema['description'])
        for action in ('cancel', 'release'):
            responses = spec['paths']['/v1/jobs/{job}/'+action]['post']['responses']
            self.assertIn('STAGE_IN_USE', responses['409']['description'])
        self.assertEqual(schema['properties']['target']['enum'], ['replace_empty', 'add_sheets'])
        self.assertNotIn(STAGE_PATH, schema['properties'])
        inline, staged = schema['oneOf']
        self.assertIn('sheets', inline['required']); self.assertEqual(staged['required'], ['stage_id', 'stage_digest'])
        summary = self.prepare(FIDELITY, job_id=staged['example']['stage_id'])
        request = {**copy.deepcopy(staged['example']), 'stage_digest': summary['stage_digest'], 'expected_state': self.state()}
        self.assertTrue(set(request).issubset(schema['properties']))
        receipt = self.call(f'/v1/workbooks/{self.book}/operations', request)
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertEqual(receipt['imported']['sheets'], 3)


class EngineStageImportTests(unittest.TestCase):
    """The engine is handed a stage path in the service-only field; these exercise rollback, hooks and cancellation."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.book = Workbook(self.temp/'book.dhwb', create=True)
        self.addCleanup(lambda: self.book.close())  # the reopen test replaces self.book

    def stage(self, sheets, name='book'):
        path = self.temp/(name+'.stage')
        return path, build_stage(path, sheets)

    def request(self, path, summary, **extra):
        return {'action': 'workbook_import', 'stage_id': summary['stage_id'], 'stage_digest': summary['stage_digest'],
                STAGE_PATH: str(path), 'operation_id': 'import', 'expected_state': self.book.state(), **extra}

    def catalog(self):
        return [(s['id'], s['name']) for s in self.book.info()['sheets']]

    def revision(self):
        return self.book.db.execute('SELECT revision FROM dh_meta').fetchone()[0]

    def test_failing_commit_notification_preserves_the_receipt_and_is_never_replayed(self):
        path, summary = self.stage([('One', number_cells(3))])
        request = self.request(path, summary)
        calls = []
        def notify():
            calls.append(self.book.db.in_transaction)
            raise OSError('notification failed')
        with self.assertLogs(engine_module.__name__, 'ERROR'):
            receipt = self.book.mutate(request, on_commit=notify)
        self.assertEqual(self.book.mutate(request, on_commit=notify), receipt)
        self.assertEqual(self.book.operation('import'), receipt)
        self.assertEqual(calls, [False])
        self.assertEqual(receipt['outcome'], 'committed')

    def test_failure_midway_rolls_back_sheets_cells_and_receipt(self):
        path, summary = self.stage([('One', number_cells(5)), ('Two', number_cells(5))])
        before, revision = self.catalog(), self.revision()
        original = StageReader.iter_cells
        def failing(stage, position, batch=10_000):
            if position == 1: raise EngineError('INJECTED', 'late failure')
            yield from original(stage, position, batch)
        with patch.object(StageReader, 'iter_cells', failing), self.assertRaises(EngineError) as failure:
            self.book.mutate(self.request(path, summary))
        self.assertEqual(failure.exception.body['outcome'], 'rolled_back')
        self.assertEqual(self.catalog(), before)
        self.assertEqual(self.revision(), revision)
        self.assertEqual(self.book.db.execute('SELECT count(*) FROM cells').fetchone()[0], 0)
        self.assertEqual(self.book.operation('import')['code'], 'INJECTED')
        self.assertEqual(self.book.operation('import')['outcome'], 'rolled_back')

    def test_rewritten_stage_matching_the_request_but_not_its_seal_is_refused(self):
        path, summary = self.stage([('One', number_cells(5))])
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE cells SET source='999' WHERE row=1")
        with closing(open_readonly(path)) as stage: rewritten = stage.digest()
        self.assertNotEqual(rewritten, summary['stage_digest'])
        with self.assertRaises(EngineError) as failure:
            self.book.mutate({**self.request(path, summary), 'stage_digest': rewritten})
        self.assertEqual(failure.exception.body['code'], 'STALE_PLAN')
        self.assertEqual([name for _, name in self.catalog()], ['Sheet1'])

    def test_cancel_during_load_leaves_the_workbook_as_before(self):
        path, summary = self.stage([('One', number_cells(50)), ('Two', number_cells(50))])
        self.book.mutate({'action': 'edit', 'operation_id': 'seed', 'expected_state': self.book.state(), 'cells': [{'row': 1, 'col': 1, 'source': '5'}]})
        before, state, revision = self.catalog(), self.book.state(), self.revision()
        cancel = threading.Event()
        original = StageReader.iter_cells
        batches = []
        def cancelling(stage, position, batch=10_000):
            for rows in original(stage, position, batch):
                if batch != 10: yield rows; continue  # the digest check, before loading
                batches.append(len(rows))
                if len(batches) == 3: cancel.set()
                yield rows
        with patch.object(engine_module, 'STAGE_BATCH', 10), patch.object(StageReader, 'iter_cells', cancelling), \
                self.assertRaises(EngineError) as failure:
            self.book.mutate(self.request(path, summary, target='add_sheets'), cancel_event=cancel)
        self.assertEqual(batches, [10, 10, 10])
        self.assertEqual((failure.exception.body['code'], failure.exception.body['outcome']), ('CANCELLED', 'rolled_back'))
        self.assertEqual(self.catalog(), before)
        self.assertEqual((self.book.state(), self.revision()), (state, revision))
        self.assertEqual(self.book.db.execute('SELECT count(*) FROM cells').fetchone()[0], 1)
        self.assertEqual(self.book.operation('import')['code'], 'CANCELLED')

    def test_required_handler_without_structure_opt_in_rejects_before_change(self):
        path, summary = self.stage([('One', number_cells(5))])
        self.book.handler = str(self.temp/'required.py')
        before = self.catalog()
        for target in ('replace_empty', 'add_sheets'):
            with self.assertRaises(EngineError) as failure:
                self.book.mutate(self.request(path, summary, target=target, operation_id='handler-'+target))
            self.assertEqual(failure.exception.body['code'], 'UNSUPPORTED_HOOK_SCOPE')
            self.assertEqual(self.catalog(), before)
        self.assertEqual(self.book.db.execute('SELECT count(*) FROM cells').fetchone()[0], 0)

    def test_structure_handler_sees_one_event_without_cell_changes_and_can_veto(self):
        self.book.handler = str(IMPORT_HOOK)
        path, summary = self.stage([('One', number_cells(30)), ('Two', number_cells(2))])
        receipt = self.book.mutate(self.request(path, summary, target='add_sheets'))
        self.assertEqual(receipt['imported'], {'sheets': 2, 'cells': 32, 'charts': 0})
        marker = self.book.raw(self.book.sheet('Sheet1'), 1, 30)
        self.assertEqual(json.loads(marker['source']), {'phases': ['before', 'after'], 'target': 'add_sheets',
                                                        'sheets': [{'name': 'One', 'cells': 30}, {'name': 'Two', 'cells': 2}], 'charts': 0})
        self.assertEqual([name for _, name in self.catalog()], ['Sheet1', 'One', 'Two'])
        veto_path, veto = self.stage([('Veto', number_cells(3))], 'veto')
        before, revision = self.catalog(), self.revision()
        with self.assertRaises(EngineError) as failure:
            self.book.mutate(self.request(veto_path, veto, target='add_sheets', operation_id='veto'))
        self.assertEqual((failure.exception.body['code'], failure.exception.body['outcome']), ('HOOK_FAILED', 'rolled_back'))
        self.assertEqual((self.catalog(), self.revision()), (before, revision))
        small = {'action': 'workbook_import', 'target': 'add_sheets', 'operation_id': 'small', 'expected_state': self.book.state(),
                 'sheets': [{'name': 'Three', 'cells': [{'row': 1, 'col': 1, 'source': '7'}]}]}
        self.assertEqual(self.book.mutate(small)['imported'], {'sheets': 1, 'cells': 1, 'charts': 0})
        marker = self.book.raw(self.book.sheet('Sheet1'), 1, 30)
        self.assertEqual(json.loads(marker['source'])['sheets'], [{'name': 'Three', 'cells': 1}])

    def test_reopen_after_staged_import_finds_the_data(self):
        path, summary = self.stage([('Data', number_cells(25)), ('Empty', [])])
        receipt = self.book.mutate(self.request(path, summary))
        self.assertEqual(receipt['imported'], {'sheets': 2, 'cells': 25, 'charts': 0})
        self.assertIsNone(self.book.info()['undo'])
        self.book.close()
        self.book = Workbook(self.temp/'book.dhwb')
        self.assertEqual([name for _, name in self.catalog()], ['Data', 'Empty'])
        self.assertEqual(self.book.read('Data', {'r1': 25, 'c1': 1})['cells'][0]['value'], 25)
        self.assertEqual(self.book.operation('import'), receipt)

    def test_missing_stage_path_is_not_found_unless_the_operation_was_recorded(self):
        path, summary = self.stage([('Data', number_cells(2))])
        request = self.request(path, summary)
        receipt = self.book.mutate(request)
        path.unlink()
        self.assertEqual(self.book.mutate({**request, STAGE_PATH: None}), receipt)
        with self.assertRaises(EngineError) as failure:
            self.book.mutate({**request, STAGE_PATH: None, 'operation_id': 'other'})
        self.assertEqual(failure.exception.body['code'], 'JOB_NOT_FOUND')


if __name__ == '__main__':
    unittest.main()
