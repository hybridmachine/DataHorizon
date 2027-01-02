# SPDX-License-Identifier: GPL-3.0-only
"""A service that belongs to the CLI or to an SDK program ends with it, also when that program is killed."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datahorizon import client as client_module
from datahorizon.client import Client, LocalService
from datahorizon.engine import Workbook

PACKAGE = Path(client_module.__file__).parent
# An owner that prints the address of its service and then waits.
OWNER = ("import sys\nsys.path.insert(0, sys.argv[1])\nfrom datahorizon.client import LocalService\n"
         "service = LocalService()\nprint(service.process.pid, service.client.url, service.client.token, flush=True)\nsys.stdin.read()\n")
# The edit cannot finish before the owner has been killed.
HANDLER = ("import pathlib\nimport time\n\n\ndef on_change(context, changes):\n    pathlib.Path({started!r}).touch()\n    time.sleep(1.5)\n"
           "    context.set('Sheet1!B1', 'from the handler')\n")


def wait_until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(.05)
    return False


def answers(url, token):
    try:
        Client(url, token).request('/health', None)
    except OSError:
        return False
    except Exception:  # Any answer is an answer.
        return True
    return True


class OwnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.staging = self.root / 'temporary'
        self.staging.mkdir()
        self.env = dict(os.environ, **{name: str(self.staging) for name in ('TMPDIR', 'TEMP', 'TMP')})

    def start(self, command, **options):
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=self.env, **options)

        def stop():
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()
        self.addCleanup(stop)
        return process

    def owner(self):
        process = self.start([sys.executable, '-c', OWNER, str(PACKAGE.parent)])
        _pid, url, token = process.stdout.readline().split()
        self.assertTrue(answers(url, token))
        return process, url, token

    def released(self, path):
        """Windows keeps a file in place while a process has it open. Move it, as soon as the service has let it go."""
        moved = path.with_name('moved-' + path.name)

        def move():
            try:
                path.rename(moved)
            except PermissionError:
                return False
            return True
        self.assertTrue(wait_until(move), 'the service still has the workbook open')
        return moved

    def test_the_service_of_a_killed_program_stops_in_order(self):
        for how in ('terminate', 'kill'):
            with self.subTest(how=how):
                process, url, token = self.owner()
                self.assertNotEqual(list(self.staging.iterdir()), [])
                getattr(process, how)()
                process.wait()
                self.assertTrue(wait_until(lambda: not answers(url, token)), 'the service still answers')
                # An orderly stop also removes the temporary folder of the service.
                self.assertTrue(wait_until(lambda: not list(self.staging.iterdir())), list(self.staging.iterdir()))

    def test_a_program_that_forgets_to_close_its_service_leaves_none(self):
        process, url, token = self.owner()
        process.stdin.close()  # The program ends normally.
        self.assertEqual(process.wait(timeout=20), 0)
        self.assertTrue(wait_until(lambda: not answers(url, token)), 'the service still answers')

    def test_an_edit_of_a_killed_cli_is_stored_whole_or_not_at_all(self):
        book, started, handler = self.root / 'book.dhwb', self.root / 'started', self.root / 'handler.py'
        with closing(Workbook(book, create=True)):
            pass
        handler.write_text(HANDLER.format(started=str(started)), encoding='utf-8')
        process = self.start([sys.executable, '-I', '-B', str(PACKAGE / 'launch_cli.py'), '--handler', str(handler), str(book), 'set', 'A1', 'from the CLI'])
        self.assertTrue(wait_until(started.exists, 30), 'the handler never ran')
        process.kill()
        process.wait()
        self.assertTrue(wait_until(lambda: not list(self.staging.iterdir()), 30), 'the service did not stop')
        book = self.released(book)
        with closing(sqlite3.connect(book)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            found = {row[0] for row in db.execute('SELECT source FROM cells')}
        self.assertIn(found, (set(), {'from the CLI', 'from the handler'}))

    def test_a_service_that_somebody_starts_directly_ignores_the_end_of_its_input(self):
        command = [sys.executable, '-I', '-B', str(PACKAGE / 'launch.py')]
        process = self.start(command)
        info = json.loads(process.stdout.readline())
        process.stdin.close()
        time.sleep(1.2)
        self.assertIsNone(process.poll())
        self.assertTrue(answers(info['url'], info['token']))

    def test_closing_a_service_does_not_wait_for_the_pipe(self):
        # The signal stops the service at once. The pipe alone can take half a second, and the CLI closes a service in every run.
        service = LocalService()
        order, terminate, close = [], service.process.terminate, service.process.stdin.close
        service.process.terminate = lambda: (order.append('signal'), terminate())
        service.process.stdin.close = lambda: (order.append('pipe'), close())
        service.close()
        self.assertEqual(order, ['signal', 'pipe'])

    def test_the_two_uses_of_the_input_exclude_each_other(self):
        result = subprocess.run([sys.executable, '-I', '-B', str(PACKAGE / 'launch.py'), '--owner-channel', '--stop-with-owner'],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('both need standard input', result.stderr)

    def test_a_service_without_its_pipe_does_not_start(self):
        script = ("import sys;sys.path.insert(0,sys.argv.pop(1));sys.stdin=None;"
                  "sys.argv=['service','--stop-with-owner'];from datahorizon.service import main;main()")
        result = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(PACKAGE.parent)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn('owner pipe on standard input is unavailable', result.stderr)


if __name__ == '__main__':
    unittest.main()
