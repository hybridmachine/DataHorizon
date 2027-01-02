# SPDX-License-Identifier: GPL-3.0-only
"""What a Python worker can see of the service, and what is left behind when it is stopped."""
from contextlib import closing
import json
import multiprocessing
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon import hooks, macro_runtime
from datahorizon.client import LocalService
from datahorizon.engine import EngineError, Workbook
from datahorizon.workbook_code import activation, fingerprint

KINDS = ('handler', 'macro', 'rule')
POSIX_ONLY = unittest.skipUnless(os.name == 'posix', 'process groups are POSIX only')

# Starts a program that outlives the test unless something stops it, and records its process ID.
START = '''
import os, subprocess, threading, time
def start(command={command!r}, **options):
    program = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    with open({pid!r}, 'w') as file:
        file.write(str(program.pid))
'''


def run(kind, folder, body, preamble=''):
    """Run body as a service handler, macro or workbook rule and return the operation's receipt."""
    code = '\n'.join('    ' + line for line in body.splitlines())
    source = preamble + {'handler': '\ndef on_change(ctx, changes):\n', 'macro': '\ndef code(ctx):\n',
                         'rule': '\ndef code(ctx, changes):\n'}[kind] + code + '\n    return 1\n'
    with closing(Workbook(Path(folder) / (uuid.uuid4().hex + '.dhwb'), create=True)) as book:
        def request(action, **args):
            return dict(action=action, operation_id=str(uuid.uuid4()), expected_state=book.state(), **args)
        edit = dict(action='edit', cells=[dict(row=1, col=1, source='1')])
        if kind == 'handler':
            book.handler = Path(folder) / 'handler.py'
            book.handler.write_text(source, encoding='utf-8')
        else:
            macros = [dict(name='code', parameters=[], result=dict(type='integer'))] if kind == 'macro' else []
            book.mutate(request('module_save', name='example', source=source, macros=macros, fingerprint=fingerprint(book.db)))
            if kind == 'rule':
                book.mutate(request('binding_save', event='cell_change', scope=dict(kind='range', reference="'Sheet1'!A1"),
                                    module='example', function='code', required=True, fingerprint=fingerprint(book.db)))
            else:
                edit = dict(action='macro_run', module='example', macro='code', fingerprint=fingerprint(book.db))
            book.approved_code = frozenset([activation(book)['activation_key']])
        try:
            return book.mutate(request(**edit))
        except EngineError as error:
            return error.body


def running(pid):
    if os.name == 'nt':  # os.kill(pid, 0) would send Ctrl+C there.
        import _winapi
        try:
            handle = _winapi.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        except OSError:
            return False
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def gone(pid, seconds=2):
    deadline = time.monotonic() + seconds
    while running(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(.02)
    return True


def ungrouped_worker(pipe):
    """A worker stopped before it could set up its own process group."""
    pipe.send_bytes(b'ready')
    time.sleep(30)


def expiring_worker(source):
    """A worker whose service is gone, so only its own watchdog can end it."""
    hooks.prepare_worker()
    namespace = {}
    exec(source, namespace)
    namespace['start']()
    hooks.worker_expired()


class WorkerIsolationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        self.pid_file = Path(temp.name) / 'program.pid'
        command = ('/bin/sleep', '60') if os.name == 'posix' else (sys.executable, '-c', 'import time; time.sleep(60)')
        self.start = START.format(pid=str(self.pid_file), command=command)

    def program(self):
        """The process ID the worker recorded. The program is always stopped after the test."""
        pid = int(self.pid_file.read_text())
        self.pid_file.unlink()
        self.addCleanup(lambda: running(pid) and os.kill(pid, getattr(signal, 'SIGKILL', signal.SIGTERM)))
        return pid

    def test_timeout_stops_programs_the_worker_started(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                result = run(kind, self.folder, 'start()\nwhile True: pass', self.start)
                self.assertTrue(gone(self.program()), 'the program is still running')
                self.assertEqual(result['outcome'], 'rolled_back', result)

    def test_crash_stops_programs_the_worker_started(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                result = run(kind, self.folder, 'start()\nos._exit(9)', self.start)
                self.assertTrue(gone(self.program()), 'the program is still running')
                self.assertEqual(result['outcome'], 'rolled_back', result)

    @POSIX_ONLY
    def test_program_that_ignores_terminate_is_still_stopped(self):
        body = '''start(('/bin/sh', '-c', 'trap "" TERM; while :; do sleep 1; done'))\ntime.sleep(30)'''
        run('handler', self.folder, body, self.start)
        self.assertTrue(gone(self.program()), 'the program is still running')

    def test_finished_worker_leaves_its_program_running(self):
        # The second worker reports success but is slow to exit, so the service has to stop it.
        for ending in ('', 'raise ValueError()', 'threading.Thread(target=time.sleep, args=(20,)).start()'):
            for kind in KINDS:
                with self.subTest(kind=kind, ending=ending):
                    result = run(kind, self.folder, 'start()\n' + ending, self.start)
                    self.assertEqual(result['outcome'], 'rolled_back' if 'raise' in ending else 'committed', result)
                    self.assertFalse(gone(self.program(), .3), 'the program was stopped')

    @POSIX_ONLY
    def test_worker_without_its_own_group_is_stopped_alone(self):
        context = multiprocessing.get_context('spawn')
        parent, child = context.Pipe()
        process = context.Process(target=ungrouped_worker, args=(child,), daemon=True)
        process.start()
        child.close()
        with closing(parent):
            self.assertTrue(parent.poll(10))
            self.assertEqual(os.getpgid(process.pid), os.getpgrp())
            # Signalling the shared group would end this test run too.
            hooks.stop_worker(process)
        self.assertFalse(process.is_alive())
        process.close()

    def test_expired_worker_stops_its_programs(self):
        process = multiprocessing.get_context('spawn').Process(target=expiring_worker, args=(self.start,), daemon=True)
        process.start()
        process.join(10)
        self.assertEqual(process.exitcode, -signal.SIGKILL if os.name == 'posix' else 124)
        self.assertTrue(gone(self.program()), 'the program is still running')
        process.close()

    def test_rejected_call_stops_programs_the_worker_started(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                result = run(kind, self.folder, "start()\ntry: ctx.value('no reference')\nexcept RuntimeError: pass", self.start)
                self.assertTrue(gone(self.program()), 'the program is still running')
                self.assertEqual(result['outcome'], 'rolled_back', result)

    def test_worker_stops_its_programs_when_the_service_is_gone(self):
        """The service was killed, so nobody stops the worker. It notices that at its next message."""
        for kind in KINDS:
            for ending in ('', '\n    except (EOFError, OSError): pass'):  # The code gives up, or goes on and returns.
                with self.subTest(kind=kind, caught=bool(ending)):
                    call = "    ctx.value('A1')" if not ending else "    try: ctx.value('A1')" + ending
                    source = self.start + '\ndef on_change(ctx, *changes):\n    start()\n' + call + '\n'
                    context = multiprocessing.get_context('spawn')
                    parent, child = context.Pipe()
                    if kind == 'handler':
                        handler = Path(self.folder) / 'gone.py'
                        handler.write_text(source, encoding='utf-8')
                        target, arguments = hooks._worker, (str(handler), [], 'operation')
                    elif kind == 'macro':
                        target, arguments = macro_runtime._worker, (source, 'example', 'on_change', {}, 'operation')
                    else:
                        call = dict(module_name='example', source=source, function='on_change', changes=[], required=True)
                        target, arguments = macro_runtime._binding_worker, ([call], 'operation')
                    process = context.Process(target=target, args=(child, *arguments), daemon=True)
                    process.start()
                    child.close()
                    with closing(parent):
                        message = {}
                        while message.get('method') != 'value':
                            self.assertTrue(parent.poll(10))
                            message = hooks._receive(parent)
                        program = self.program()
                        self.assertTrue(running(program))
                    self.assertTrue(gone(program), 'the program is still running')
                    process.join(10)
                    self.assertEqual(process.exitcode, -signal.SIGKILL if os.name == 'posix' else 124)
                    process.close()

    @unittest.skipUnless(os.name == 'nt', 'jobs are for Windows only')
    def test_program_can_leave_the_job_of_the_worker(self):
        run('handler', self.folder, 'start(creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB)\nwhile True: pass', self.start)
        self.assertFalse(gone(self.program(), .5), 'the program was stopped')

    def test_service_token_is_not_visible(self):
        for kind in KINDS:
            with self.subTest(kind=kind), patch.dict(os.environ, DATAHORIZON_TOKEN='secret', DATAHORIZON_UNRELATED='visible'):
                seen = Path(self.folder) / (kind + '.txt')
                body = ("with open(%r, 'w') as file:\n"
                        "    file.write(repr([os.environ.get('DATAHORIZON_TOKEN'), os.environ.get('DATAHORIZON_UNRELATED')]))" % str(seen))
                result = run(kind, self.folder, body, 'import os')
                self.assertEqual(result['outcome'], 'committed', result)
                self.assertEqual(seen.read_text(), "[None, 'visible']")
                self.assertEqual(os.environ['DATAHORIZON_TOKEN'], 'secret')

    def test_ambient_python_settings_do_not_reach_workers(self):
        """The settings that python reads from its environment, the folder of a handler and the current folder add no modules."""
        planted = Path(self.folder) / 'planted'
        planted.mkdir()
        for folder in (planted, Path(self.folder)):
            (folder / 'ambient_module.py').write_text('', encoding='utf-8')
        look = '''
import importlib.util, json, os, sys
def look():
    return json.dumps([sys.flags.isolated, sys.flags.no_user_site, sys.flags.dont_write_bytecode, importlib.util.find_spec('ambient_module') is None])
'''
        handler, seen = Path(self.folder) / 'handler.py', Path(self.folder) / 'seen.txt'
        handler.write_text(look + "def on_change(ctx, changes):\n    with open(%r, 'w') as file: file.write(look())\n" % str(seen), encoding='utf-8')
        path, here = Path(self.folder) / 'ambient.dhwb', os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(planted)
        with patch.dict(os.environ, PYTHONPATH=str(planted), PYTHONSTARTUP=str(planted / 'ambient_module.py'), PYTHONUSERBASE=str(planted)):
            with LocalService() as client, client.open(path, create=True) as book:
                macros = [dict(name='code', parameters=[], result=dict(type='text'))]
                book.save_module('example', look + 'def code(ctx):\n    return look()\n', macros, fingerprint=book.code()['fingerprint'])
                code = book.code()
            with LocalService(handler, approved_code=[code['activation_key']]) as client, client.open(path) as book:
                macro = book.run_macro('example', 'code', fingerprint=code['fingerprint'])['macro_result']
                book.set(1, 1, '1')
        os.chdir(here)
        self.assertEqual(json.loads(macro), [1, 1, 1, True])
        self.assertEqual(json.loads(seen.read_text()), [1, 1, 1, True])


if __name__ == '__main__':
    unittest.main()
