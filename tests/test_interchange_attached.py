# SPDX-License-Identifier: GPL-3.0-only
"""Independent CLI processes sharing an authenticated service with an SDK client."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from datahorizon.client import APIError, Client
from datahorizon.service import Service


FIXTURES = Path(__file__).resolve().parent/'fixtures'


class AttachedInterchangeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = Service(staging_root=self.root/'staging')
        self.addCleanup(self.service.server_close)
        worker = threading.Thread(target=self.service.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.service.shutdown)
        self.client = Client(f'http://127.0.0.1:{self.service.server_port}', self.service.token)
        self.path = self.root/'shared.dhwb'
        self.book = self.client.open(self.path, create=True)
        self.addCleanup(self.book.close)

    def cli(self, *args, status=0, answer=''):
        run = subprocess.run([sys.executable, '-m', 'datahorizon.cli', '--url', self.client.url,
                              str(self.path), *map(str, args)], env={**os.environ, 'DATAHORIZON_TOKEN': self.client.token},
                             capture_output=True, input=answer, text=True, timeout=30)
        self.assertEqual(run.returncode, status, (run.stderr, run.stdout))
        return run

    def check_idle(self):
        self.assertEqual(list(self.service.workbooks), [self.book.info['id']])
        self.assertFalse(self.service.jobs.entries)
        self.assertEqual(list(self.service.staging.root.iterdir()), [])

    def test_repeated_cli_import_and_export_leave_only_the_original_sdk_handle(self):
        source = FIXTURES/'fidelity.xlsx'
        self.cli('import-spreadsheet', source, answer='n\n', status=1)
        self.check_idle()
        self.cli('import-spreadsheet', source, '--yes')
        self.check_idle()
        self.book.refresh()
        self.assertEqual([s['name'] for s in self.book.info['sheets']], ['Inputs', 'Summary', 'Empty'])
        self.cli('import-spreadsheet', FIXTURES/'fidelity.ods', '--local', '--yes', status=1)
        self.check_idle()
        # More jobs than retained preparation slots exposes leaks across CLI invocations.
        for index, fmt in enumerate(('xlsx', 'ods', 'xlsx', 'ods', 'xlsx')):
            target = self.root/f'copy-{index}.{fmt}'
            report = self.root/f'report-{index}.json'
            self.cli('export-spreadsheet', target, '--report-json', report)
            result = json.loads(report.read_text())
            self.assertEqual(result['sha256'], hashlib.sha256(target.read_bytes()).hexdigest())
            self.assertEqual((result['state'], result['bytes']), (self.book.state, target.stat().st_size))
            self.check_idle()
            review = self.client.prepare_spreadsheet_file(target)
            self.assertEqual(review['stored_cells'], 49)
            self.client.discard_job(review['stage_id'])
            self.check_idle()

    def test_cli_cancels_sdk_apply_by_operation_id_and_reads_its_receipt(self):
        review = self.client.prepare_spreadsheet_file(FIXTURES/'fidelity.ods')
        handle = self.book.info['id']
        engine = self.service.workbooks[handle]
        original = engine.mutate
        admitted, proceed = threading.Event(), threading.Event()
        def held(*args, **kwargs):
            admitted.set()
            if not proceed.wait(15): raise AssertionError('Timed out waiting for CLI cancellation')
            return original(*args, **kwargs)
        with patch.object(engine, 'mutate', held), ThreadPoolExecutor(1) as executor:
            future = executor.submit(self.book.import_staged, review, operation_id='apply-ods')
            try:
                self.assertTrue(admitted.wait(5))
                self.client.discard_job(review['stage_id'])
                self.assertEqual(self.client.preparation(review['stage_id'])['status'], 'completed')
                run = self.cli('cancel-operation', 'apply-ods', '--handle', handle)
                self.assertTrue(json.loads(run.stdout)['cancel_requested'])
            finally:
                proceed.set()
            with self.assertRaises(APIError) as raised: future.result(timeout=5)
        self.assertEqual(raised.exception.body['code'], 'CANCELLED')
        receipt = json.loads(self.cli('outcome', 'apply-ods').stdout)
        self.assertEqual((receipt['code'], receipt['outcome']), ('CANCELLED', 'rolled_back'))
        self.book.refresh()
        self.assertEqual(self.book.import_staged(review, operation_id='retry-ods')['imported']['cells'], 49)
        self.check_idle()

    def test_queued_preparation_cannot_switch_to_a_reused_upload_id(self):
        original = self.service._open_package
        admitted, proceed = threading.Event(), threading.Event()
        def held(source):
            admitted.set()
            if not proceed.wait(10): raise AssertionError('Timed out waiting for upload replacement')
            return original(source)
        self.client.upload(FIXTURES/'fidelity.xlsx', 'same')
        with patch.object(self.service, '_open_package', held):
            try:
                view = self.client.start_job('/v1/import/xlsx/jobs',
                                             dict(job_id='review', scope='workbook', upload_id='same'))
                self.assertTrue(admitted.wait(5))
                self.client.release_upload('same')
                replacement = self.client.upload(FIXTURES/'inputs.xlsx', 'same')
            finally:
                proceed.set()
            with self.assertRaises(APIError) as raised: self.client.finish_job(view)
        self.assertEqual(raised.exception.body['code'], 'STALE_PLAN')
        view = self.client.start_job('/v1/import/xlsx/jobs', dict(job_id='new', scope='workbook', upload_id='same'))
        self.assertEqual(self.client.finish_job(view)['source']['sha256'], replacement['sha256'])
        self.client.discard_job('new')
        self.client.release_upload('same')
        self.check_idle()

    def test_changed_upload_is_refused_before_parsing_even_if_size_and_mtime_match(self):
        self.client.upload(FIXTURES/'fidelity.ods', 'changed')
        staged = self.service.staging.path('upload', 'changed')
        info = staged.stat()
        with staged.open('r+b') as output: output.write(b'XX')
        os.utime(staged, ns=(info.st_atime_ns, info.st_mtime_ns))
        with patch('datahorizon.service.ods_read_workbook', side_effect=AssertionError('read changed package')) as read:
            view = self.client.start_job('/v1/import/ods/jobs',
                                         dict(job_id='review', scope='workbook', upload_id='changed'))
            with self.assertRaises(APIError) as raised: self.client.finish_job(view)
            self.assertEqual(raised.exception.body['code'], 'STALE_PLAN')
            read.assert_not_called()
        self.client.release_upload('changed')
        self.check_idle()

    def test_unfinished_upload_left_by_failed_cleanup_has_no_receipt(self):
        path = self.service.staging.new('upload', 'leftover')
        path.write_bytes((FIXTURES/'fidelity.xlsx').read_bytes())
        with self.assertRaises(APIError) as raised:
            self.client.start_job('/v1/import/xlsx/jobs',
                                  dict(job_id='review', scope='workbook', upload_id='leftover'))
        self.assertEqual((raised.exception.status, raised.exception.body['code']), (404, 'JOB_NOT_FOUND'))
        self.service.staging.release('upload', 'leftover')
        self.check_idle()

    def test_sdk_prepare_and_cleanup_leave_a_replacement_upload_alone(self):
        original = self.client.start_job
        def replace(path, body):
            identifier = body['upload_id']
            self.client.release_upload(identifier)
            self.client.upload(FIXTURES/'inputs.xlsx', identifier)
            return original(path, body)
        with patch.object(self.client, 'start_job', side_effect=replace) as start:
            with self.assertRaises(APIError) as raised:
                self.client.prepare_spreadsheet_file(FIXTURES/'fidelity.xlsx')
        self.assertEqual((raised.exception.status, raised.exception.body['code']), (409, 'STALE_PLAN'))
        request = start.call_args.args[1]
        self.assertEqual(request['upload_sha256'], hashlib.sha256((FIXTURES/'fidelity.xlsx').read_bytes()).hexdigest())
        identifier = request['upload_id']
        self.assertEqual(self.service.staging.path('upload', identifier).read_bytes(),
                         (FIXTURES/'inputs.xlsx').read_bytes())
        self.client.release_upload(identifier)
        self.check_idle()

    def test_upload_digest_is_validated_for_prepare_and_release(self):
        upload = self.client.upload(FIXTURES/'fidelity.ods', 'selected')
        request = dict(job_id='import', scope='workbook', upload_id='selected')
        for value, code in ((None, 'INVALID_ARGUMENT'), ('1', 'INVALID_ARGUMENT'), ('0'*64, 'STALE_PLAN')):
            for path, body in (('/v1/import/ods/jobs', request), ('/v1/uploads/selected/release', {})):
                with self.subTest(path=path, value=value):
                    with self.assertRaises(APIError) as raised:
                        self.client.request(path, {**body, 'upload_sha256': value})
                    self.assertEqual(raised.exception.body['code'], code)
        with self.assertRaises(APIError) as raised:
            self.client.request('/v1/import/ods/jobs', dict(job_id='other', scope='workbook',
                                source_path=str(FIXTURES/'fidelity.ods'), upload_sha256=upload['sha256']))
        self.assertEqual(raised.exception.body['code'], 'INVALID_ARGUMENT')
        view = self.client.start_job('/v1/import/ods/jobs', {**request, 'upload_sha256': upload['sha256']})
        self.assertEqual(self.client.finish_job(view)['source']['sha256'], upload['sha256'])
        self.client.release_upload('selected', sha256=upload['sha256'])
        self.client.discard_job('import')
        self.check_idle()
