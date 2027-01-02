# SPDX-License-Identifier: GPL-3.0-only
"""A handler, rule or macro that fails looks the same through REST, the SDK and the CLI, and never leaves a part of the edit."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

from datahorizon.client import APIError, LocalService

CLI = [sys.executable, '-m', 'datahorizon.cli']
CODE = '''
import os

def fail(ctx, how):
    if how == 'raise':
        raise ValueError('Not allowed here')
    if how == 'timeout':
        while True: pass
    if how == 'exit':
        os._exit(7)
    if how == 'context':  # The service rejects this call. Catching the error does not help.
        try: ctx.value('Sheet1!ZZZZZ1')
        except RuntimeError: pass

def on_change(ctx, changes):
    ctx.set('Sheet1!D4', 'part of the edit')
    fail(ctx, ctx.value('Sheet1!B2'))

def macro(ctx, how):
    ctx.set('Sheet1!D4', 'part of the edit')
    fail(ctx, how)
    return 1
'''
# What fails: the code of the error and its HTTP status for a handler, a rule and a macro, and words of the message.
FAILURES = {'raise': ('HOOK_FAILED 409', 'BINDING_FAILED 409', 'MACRO_FAILED 409', 'Not allowed here'),
            'timeout': ('HOOK_FAILED 409', 'BINDING_TIMEOUT 408', 'MACRO_TIMEOUT 409', 'timed out|two-second budget'),
            'exit': ('HOOK_FAILED 409', 'BINDING_FAILED 409', 'MACRO_WORKER_FAILED 409', r'ended unexpectedly \(exit code 7\)'),
            'context': ('HOOK_FAILED 409', 'BINDING_FAILED 409', 'MACRO_CONTEXT 409', 'not a valid A1 address')}
# A rule that starts itself again is in test_binding_execution. A slow computer reaches the time limit before the 16 rounds.


class PythonFailureClientTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def check(self, kind, position):
        path, handler = self.folder / 'failures.dhwb', None
        with LocalService() as client, client.open(path, create=True) as book:
            if kind == 'handler':
                handler = self.folder / 'handler.py'
                handler.write_text(CODE, encoding='utf-8')
            else:
                macros = [dict(name='macro', parameters=[dict(name='how', type='text')], result=dict(type='integer'))]
                book.save_module('code', CODE, macros, fingerprint=book.code()['fingerprint'])
            if kind == 'rule':
                book.save_binding('cell_change', dict(kind='range', reference="'Sheet1'!B2"), 'code', 'on_change', fingerprint=book.code()['fingerprint'])
            code = book.code()
        digest = code['fingerprint']
        with LocalService(handler, approved_code=[] if handler else [code['activation_key']]) as client, client.open(path) as book:
            before = book.state, book.read()['cells']

            def rest(how):
                operation = dict(operation_id=str(uuid.uuid4()), expected_state=book.state)
                if kind == 'macro':
                    operation.update(action='macro_run', module='code', macro='macro', arguments=dict(how=how), fingerprint=digest)
                else:
                    operation.update(action='edit', sheet='Sheet1', cells=[dict(row=2, col=2, source=how)])
                with self.assertRaises(APIError) as caught:
                    client.request(book.base + '/operations', operation)
                # The receipt of a failed operation is kept, and sending the operation again returns it without running the code.
                self.assertEqual(client.request(f"{book.base}/operations/{operation['operation_id']}"), caught.exception.body)
                with self.assertRaises(APIError) as again:
                    client.request(book.base + '/operations', operation)
                self.assertEqual(again.exception.body, caught.exception.body)
                return caught.exception.status, caught.exception.body

            def sdk(how):
                with self.assertRaises(APIError) as caught:
                    if kind == 'macro':
                        book.run_macro('code', 'macro', fingerprint=digest, arguments=dict(how=how))
                    else:
                        book.set(2, 2, how)
                self.assertIsNone(book.pending_operation)
                return caught.exception.status, caught.exception.body

            def cli(how):
                arguments = ['macro', 'code', 'macro', '--fingerprint', digest] if kind == 'macro' else ['set', 'B2', how]
                done = subprocess.run([*CLI, '--url', client.url, str(path), *arguments], env={**os.environ, 'DATAHORIZON_TOKEN': client.token},
                                      input=json.dumps(dict(how=how)), capture_output=True, text=True)
                self.assertEqual((done.returncode, done.stdout), (1, ''), done.stderr)
                body = json.loads(done.stderr)
                return body['http_status'], body

            for how, expected in FAILURES.items():
                with self.subTest(kind=kind, how=how):
                    seen = []
                    for run in (rest, sdk, cli):
                        status, body = run(how)
                        self.assertEqual(f"{body['code']} {status}", expected[position], body)
                        self.assertEqual(body['outcome'], 'rolled_back')
                        self.assertRegex(body['message'], expected[3])
                        uuid.UUID(body.pop('operation_id'))
                        if 'macro' in body:
                            self.assertGreaterEqual(body['macro'].pop('elapsed_ms'), 0)
                        seen.append(body)
                        book.refresh()
                        self.assertEqual((book.state, book.read()['cells']), before, 'a failed operation left something behind')
                    self.assertEqual(seen[0], seen[1])
                    self.assertEqual(seen[0], seen[2])
            # The next operation that does not fail works, with the same code.
            self.assertEqual(book.run_macro('code', 'macro', fingerprint=digest, arguments=dict(how='fine'))['outcome'] if kind == 'macro'
                             else book.set(2, 2, 'fine')['outcome'], 'committed')
            self.assertIn('part of the edit', [cell['value'] for cell in book.read()['cells']])

    def test_handler(self):
        self.check('handler', 0)

    def test_rule(self):
        self.check('rule', 1)

    def test_macro(self):
        self.check('macro', 2)


if __name__ == '__main__':
    unittest.main()
