# SPDX-License-Identifier: GPL-3.0-only
"""Save a copy does not hold the workbook, and copies exactly one state of it."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from datahorizon import client as client_module, engine, private_copy, service as service_module
from datahorizon.engine import EngineError, Workbook
from datahorizon.service import Service

REAL_COPY = private_copy.copy_pages


def steps(hook):
    """Copy one page at a time and call ``hook(number)`` before each step. The numbers go on when the copy starts again."""
    count = iter(range(1, 1_000_000))

    def copy(source, target, version, check, pages=None, **options):
        def hooked():
            hook(next(count))
            check()
        return REAL_COPY(source, target, version, hooked, 1, **options)
    return mock.patch.object(private_copy, 'copy_pages', copy)


class SaveCopyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path, self.copy = self.root / 'book.dhwb', self.root / 'copy.dhwb'
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.number = 0
        self.edit('first')

    def edit(self, text):
        # Two cells in one operation: a copy with only one of them would be a mixture.
        self.number += 1
        self.book.mutate(dict(action='edit', operation_id=f'edit-{self.number}', expected_state=self.book.state(), sheet='Sheet1',
                              cells=[dict(row=1, col=1, source=text), dict(row=4000, col=1, source=text)]))

    def cells(self, path):
        with closing(Workbook(path, readonly=True)) as book:
            return [cell['value'] for row in (1, 4000) for cell in book.read('Sheet1', dict(r1=row, c1=1, r2=row, c2=1))['cells']]

    def test_an_edit_during_the_copy_does_not_wait_and_is_in_the_copy(self):
        waited = []

        def other_user():
            started = time.monotonic()
            self.edit('second')
            waited.append(time.monotonic() - started)

        def hook(number):
            if number == 3:
                thread = threading.Thread(target=other_user)
                thread.start()
                thread.join(10)  # It would never end if the copy held the workbook.
        with steps(hook):
            self.assertEqual(self.book.snapshot(self.copy)['outcome'], 'committed')
        self.assertEqual(len(waited), 1)
        self.assertEqual(self.cells(self.copy), ['second', 'second'])

    def test_a_write_by_another_program_starts_the_copy_again(self):
        def hook(number):
            if number == 3:
                with closing(sqlite3.connect(self.path)) as other, other:
                    other.execute("UPDATE cells SET source='outside'")
        with steps(hook):
            self.book.snapshot(self.copy)
        self.assertEqual(self.cells(self.copy), ['outside', 'outside'])

    def test_a_workbook_that_always_changes_is_held_for_the_last_try(self):
        edits = []

        def hook(number):
            edits.append(number)
            thread = threading.Thread(target=self.edit, args=(f'text {number}',))
            thread.start()
            thread.join(10)
        with steps(hook):
            self.book.snapshot(self.copy)
        self.assertGreaterEqual(len(edits), engine.SAVE_TRIES)
        last = f'text {edits[-1]}'
        self.assertEqual(self.cells(self.copy), [last, last])

    def test_the_last_try_is_short_and_says_why_it_stopped(self):
        with steps(lambda number: self.edit(f'text {number}')), mock.patch.object(engine, 'SNAPSHOT_SECONDS', -1):
            with self.assertRaises(EngineError) as failure:
                self.book.snapshot(self.copy)
        self.assertEqual(failure.exception.body['code'], 'TIMEOUT')
        self.assertIn('Try again when the edits pause', str(failure.exception))

    def test_the_time_grows_with_the_file(self):
        now = [time.monotonic()]
        with mock.patch.object(private_copy, 'stored_bytes', return_value=400_000_000), \
                mock.patch.object(engine.time, 'monotonic', side_effect=lambda: now[0]):
            def slow(number):
                now[0] += 49 if number == 2 else 0  # 10 seconds, and 40 for 400 MB.
            with steps(slow):
                self.assertEqual(self.book.snapshot(self.copy)['outcome'], 'committed')

            def slower(number):
                now[0] += 51 if number == 2 else 0
            with steps(slower), self.assertRaises(EngineError) as failure:
                self.book.snapshot(self.root / 'late.dhwb')
        self.assertEqual(failure.exception.body['code'], 'TIMEOUT')
        self.assertIn('400.0 MB', str(failure.exception))
        self.assertEqual(self.cells(self.copy), ['first', 'first'])

    def test_clients_wait_longer_than_the_service_copies(self):
        self.assertGreater(client_module.SAVE_SECONDS, private_copy.SAVE_SECONDS + engine.SNAPSHOT_SECONDS)
        # The desktop has the same number, in milliseconds.
        source = (Path(__file__).resolve().parent.parent / 'desktop/mainwindow.cpp')
        if source.is_file():
            self.assertIn(f'}}, true, {client_module.SAVE_SECONDS}000); // The service stops its copy', source.read_text(encoding='utf-8'))

    def test_new_results_of_this_session_do_not_disturb_the_copy(self):
        seen = []

        def hook(number):
            if number == 2:
                seen.extend(self.book.copied_states)
        with steps(hook):
            self.book.snapshot(self.copy)
        self.assertEqual(seen, [self.book.state()])
        self.assertEqual(self.book.copied_states, [])

    def test_the_copy_does_not_change_what_the_open_workbook_says_about_itself(self):
        issues = [dict(made='by a later edit')]
        self.book.relational_issues = issues
        self.book.snapshot(self.copy)
        self.assertIs(self.book.relational_issues, issues)

    def test_pages_of_a_wal_file_are_copied_and_no_side_files_stay(self):
        with closing(sqlite3.connect(self.path)) as other:
            self.assertEqual(other.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            with other:
                other.execute("UPDATE cells SET source='in the wal'")
            self.assertGreater(Path(str(self.path) + '-wal').stat().st_size, 0)
            self.book.snapshot(self.copy)
        self.assertEqual([path.name for path in self.root.glob('copy*')], ['copy.dhwb'])
        self.assertEqual(self.cells(self.copy), ['in the wal', 'in the wal'])

    def test_a_writer_that_died_is_undone_first(self):
        script = ("import os,sqlite3,sys\ndb=sqlite3.connect(sys.argv[1],isolation_level=None)\n"
                  "db.execute('PRAGMA cache_size=1');db.execute('PRAGMA cache_spill=ON');db.execute('BEGIN')\n"
                  "db.execute(\"UPDATE cells SET source='half'\")\n"
                  "db.execute(\"WITH n(i) AS (SELECT 5 UNION ALL SELECT i+1 FROM n WHERE i<3000) INSERT INTO cells(sheet_id,row,col,source) \"\n"
                  "           \"SELECT (SELECT id FROM sheets),i,2,hex(randomblob(200)) FROM n\")\nos._exit(3)\n")
        self.assertEqual(subprocess.run([sys.executable, '-c', script, str(self.path)]).returncode, 3)
        self.assertTrue(Path(str(self.path) + '-journal').exists())
        self.book.snapshot(self.copy)
        self.assertEqual(self.cells(self.copy), ['first', 'first'])

    def test_sqlite_protects_the_copy_but_not_a_private_one(self):
        for keep, expected in ((True, (2, 'delete')), (False, (0, 'off'))):
            with self.subTest(keep=keep), closing(sqlite3.connect(self.path)) as source, closing(sqlite3.connect(self.root / f'{keep}.db')) as target:
                version = private_copy.written(source, lambda: None)
                private_copy.copy_pages(source, target, version, lambda: None, keep=keep)
                self.assertEqual((target.execute('PRAGMA synchronous').fetchone()[0], target.execute('PRAGMA journal_mode').fetchone()[0]), expected)

    def service_copy(self, during, **extra):
        """Ask a service for a copy and call ``during(service, handle)`` in the middle of it. Return its answer or its error."""
        with Service() as service:
            handle = service.dispatch('POST', '/v1/open', dict(path=str(self.path)))['id']
            reached, go_on = threading.Event(), threading.Event()
            answer = []

            def hook(number):
                if number == 2:
                    reached.set()
                    go_on.wait(10)

            def ask():
                try:
                    answer.append(service.dispatch('POST', f'/v1/workbooks/{handle}/snapshot', dict(path=str(self.copy), **extra)))
                except EngineError as error:
                    answer.append(error)
            with steps(hook):
                thread = threading.Thread(target=ask)
                thread.start()
                self.assertTrue(reached.wait(10))
                try:
                    during(service, handle, go_on)
                finally:
                    go_on.set()
                    thread.join(20)
            self.assertFalse(thread.is_alive())
            service.server_close()
        return answer[0]

    def test_others_work_through_the_service_during_a_copy(self):
        self.book.close()

        def during(service, handle, go_on):
            at = f'/v1/workbooks/{handle}'
            state = service.dispatch('GET', at, {})['state']
            done = service.dispatch('POST', at + '/operations', dict(action='edit', operation_id='during', expected_state=state, sheet='Sheet1',
                                                                     cells=[dict(row=1, col=1, source='x'), dict(row=4000, col=1, source='x')]))
            self.assertEqual(done['outcome'], 'committed')
            read = service.dispatch('POST', at + '/range', dict(sheet='Sheet1', r1=1, c1=1, r2=1, c2=1))
            self.assertEqual(read['cells'][0]['value'], 'x')
        self.assertEqual(self.service_copy(during), dict(path=str(self.copy), outcome='committed'))
        self.assertEqual(self.cells(self.copy), ['x', 'x'])

    def test_closing_the_workbook_ends_the_copy_and_leaves_no_half_workbook(self):
        self.book.close()

        def during(service, handle, go_on):
            threading.Timer(.3, go_on.set).start()
            self.assertEqual(service.dispatch('POST', f'/v1/workbooks/{handle}/close', {}), dict(closed=True))
        error = self.service_copy(during)
        self.assertIsInstance(error, EngineError)
        self.assertEqual((error.status, error.body['copy_outcome'], error.body['destination']), (404, 'incomplete', str(self.copy)))
        self.assertTrue(error.body['destination_requires_inspection'])
        with self.assertRaises(EngineError):
            self.cells(self.copy)
        self.assertEqual(self.cells(self.path), ['first', 'first'])

    def test_cancelling_removes_the_unfinished_copy(self):
        self.book.close()
        seen = []

        def during(service, handle, go_on):
            at = f'/v1/workbooks/{handle}'
            self.assertTrue(self.copy.exists())
            seen.append(service.dispatch('POST', at + '/operations/another/cancel', {})['cancel_requested'])
            with self.assertRaises(EngineError) as error:
                service.dispatch('POST', at + '/snapshot', dict(path=str(self.root / 'other.dhwb'), operation_id='copy 1'))
            seen.append(error.exception.body['code'])
            seen.append(service.dispatch('POST', at + '/operations/copy%201/cancel', {})['cancel_requested'])
        error = self.service_copy(during, operation_id='copy 1')
        self.assertEqual(seen, [False, 'OPERATION_RUNNING', True])
        self.assertIsInstance(error, EngineError)
        self.assertEqual((error.status, error.body['code'], error.body['message']), (409, 'CANCELLED', 'The copy was cancelled'))
        self.assertEqual((error.body['copy_outcome'], error.body['destination_requires_inspection'], error.body['operation_id']),
                         ('incomplete', False, 'copy 1'))
        self.assertEqual([path.name for path in self.root.iterdir()], ['book.dhwb'])
        self.assertEqual(self.cells(self.path), ['first', 'first'])
        # The name is free again, and so is the ID.
        self.assertEqual(self.service_copy(lambda *_: None, operation_id='copy 1')['outcome'], 'committed')
        self.assertEqual(self.cells(self.copy), ['first', 'first'])

    def test_cancelling_before_the_copy_starts_leaves_nothing_and_touches_no_other_file(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(EngineError) as error:
            self.book.snapshot(self.copy, discard_event=cancelled)
        self.assertEqual((error.exception.body['code'], error.exception.body['destination_removed']), ('CANCELLED', True))
        self.assertFalse(self.copy.exists())
        self.copy.write_text('mine')
        with self.assertRaises(FileExistsError):
            self.book.snapshot(self.copy, discard_event=cancelled)
        self.assertEqual(self.copy.read_text(), 'mine')

    def test_cancelling_leaves_a_file_that_replaced_the_copy(self):
        self.book.close()
        mine = self.root / 'mine.txt'
        mine.write_text('mine')

        def during(service, handle, go_on):
            try:
                mine.replace(self.copy)
            except PermissionError:
                self.skipTest('Windows does not replace an open file')
            service.dispatch('POST', f'/v1/workbooks/{handle}/operations/copy/cancel', {})
        error = self.service_copy(during, operation_id='copy')
        self.assertEqual((error.body['code'], error.body['destination_requires_inspection']), ('CANCELLED', True))
        self.assertEqual(self.copy.read_text(), 'mine')

    def test_stopping_the_service_keeps_the_unfinished_copy(self):
        self.book.close()

        def during(service, handle, go_on):
            threading.Timer(.3, go_on.set).start()
            service.server_close()
        error = self.service_copy(during, operation_id='copy')
        self.assertEqual((error.body['code'], error.body['destination_requires_inspection']), ('SERVICE_STOPPING', True))
        self.assertTrue(self.copy.exists())

    def test_only_a_few_copies_run_at_once_and_others_still_work(self):
        self.book.close()
        reached, go_on, answers = threading.Semaphore(0), threading.Event(), []
        seen = threading.local()

        def hook(number):
            if not getattr(seen, 'copy', False):
                seen.copy = True
                reached.release()
                go_on.wait(20)
        with Service() as service, steps(hook):
            at = '/v1/workbooks/' + service.dispatch('POST', '/v1/open', dict(path=str(self.path)))['id']

            def ask(name):
                answers.append(service.dispatch('POST', at + '/snapshot', dict(path=str(self.root / name)))['outcome'])
            threads = [threading.Thread(target=ask, args=(f'{number}.dhwb',)) for number in range(service_module.MAX_COPIES)]
            for thread in threads:
                thread.start()
            try:
                for _ in threads:
                    self.assertTrue(reached.acquire(timeout=10))
                with self.assertRaises(EngineError) as error:
                    service.dispatch('POST', at + '/snapshot', dict(path=str(self.copy), operation_id='one too many'))
                self.assertEqual((error.exception.status, error.exception.body['code']), (409, 'COPY_BUSY'))
                self.assertNotIn('destination_requires_inspection', error.exception.body)
                self.assertFalse(self.copy.exists())
                self.assertEqual(service.dispatch('POST', at + '/range', dict(sheet='Sheet1', r1=1, c1=1, r2=1, c2=1))['cells'][0]['value'], 'first')
            finally:
                go_on.set()
                for thread in threads:
                    thread.join(20)
            self.assertEqual(answers, ['committed'] * service_module.MAX_COPIES)
            ask('copy.dhwb')
            self.assertEqual(service.dispatch('GET', '/v1/capabilities', {})['max_concurrent_copies'], service_module.MAX_COPIES)
            service.server_close()
        self.assertEqual(self.cells(self.copy), ['first', 'first'])

    def test_the_id_of_a_copy_has_to_be_valid(self):
        self.book.close()
        with Service() as service:
            at = '/v1/workbooks/' + service.dispatch('POST', '/v1/open', dict(path=str(self.path)))['id']
            for wrong in ('', 'x' * 101, 3, ['copy']):
                with self.subTest(wrong=wrong), self.assertRaises(EngineError) as error:
                    service.dispatch('POST', at + '/snapshot', dict(path=str(self.copy), operation_id=wrong))
                self.assertEqual(error.exception.body['code'], 'OPERATION_ID')
            self.assertFalse(self.copy.exists())
            service.server_close()

    def test_the_sdk_cancels_from_another_thread(self):
        with client_module.LocalService() as client, client.open(self.path) as book:
            answer, stop = [], threading.Event()

            def copies():
                number = 0
                while not stop.is_set():
                    number += 1
                    try:
                        book.snapshot(self.root / f'{number}.dhwb', operation_id='copy')
                    except client_module.APIError as error:
                        answer.append(error.body['code'])
                        return
            thread = threading.Thread(target=copies)
            thread.start()
            until = time.monotonic() + 20
            while thread.is_alive() and time.monotonic() < until:
                book.cancel_operation('copy')
            stop.set()
            thread.join(20)
        self.assertEqual(answer, ['CANCELLED'])


if __name__ == '__main__':
    unittest.main()
