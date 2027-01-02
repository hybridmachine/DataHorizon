# SPDX-License-Identifier: GPL-3.0-only
"""The private copy of a list job: its lock, edits while it is made, and its limits. The workbook of the user is never held."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon import calculation_wait, engine
from datahorizon.calculation_wait import wait_before_readonly_snapshot
from datahorizon.engine import Workbook

ROWS = 20
FIND = dict(action='find', field='source', needle='1', sort=[])


def locking_mode(book):
    return book.db.execute('PRAGMA locking_mode').fetchone()[0]


class ListJobCase(unittest.TestCase):
    @contextmanager
    def workbook(self, wal=False):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp) / 'list.dhwb', create=True)) as book:
            book.mutate({'action': 'edit', 'operation_id': 'seed', 'expected_state': book.state(),
                         'cells': [{'row': row, 'col': 1, 'source': str(ROWS - row)} for row in range(1, ROWS + 1)]})
            if wal:  # Another SQLite tool may leave the file in WAL mode. The copy then has that mode too.
                book.db.execute('PRAGMA journal_mode=WAL').fetchall()
                book.refresh()
            yield book

    def prepare(self, book, **options):
        jobs = book.operation_jobs()
        view = jobs.create({'job_id': 'list', 'action': 'list', 'expected_state': book.state(),
                            'r2': ROWS, 'c2': 1, 'sort': [{'col': 1}], **options})
        return jobs, {'expected_state': book.state(), 'plan_digest': view['plan_digest']}

    @contextmanager
    def paused_job(self, book):
        """A list job that waits inside its read of the private copy."""
        jobs, request = self.prepare(book)
        entered, proceed, sources = threading.Event(), threading.Event(), []
        real = Workbook._list_rows

        def list_rows(source, *args):
            sources.append(source)
            entered.set()
            proceed.wait(30)
            return real(source, *args)

        with patch.object(Workbook, '_list_rows', list_rows):
            jobs.start('list', request)
            thread = jobs.active['list'][1]
            try:
                self.assertTrue(entered.wait(30))
                yield jobs, sources[0], proceed
            finally:
                proceed.set()
                thread.join(30)
            self.assertFalse(thread.is_alive())

    def finish(self, jobs):
        for _, thread in list(jobs.active.values()):
            thread.join(30)
        self.assertEqual(jobs.active, {})

    def status(self, jobs):
        with jobs.journal('list') as (db, meta):
            return meta['status'], db.execute('SELECT count(*) FROM results').fetchone()[0]


class ListJobSnapshotTests(ListJobCase):
    def test_private_copy_keeps_its_lock(self):
        for wal in (False, True):
            # A read-only WAL connection keeps normal locking, so for WAL only the pragma value is checked.
            with self.subTest(wal=wal), self.workbook(wal) as book:
                for copy_to in (book.path.parent / 'copy.dhwb', None):
                    with wait_before_readonly_snapshot(book, deadline=time.monotonic() + 30,
                                                       copy_to=copy_to) as pinned:
                        snapshot = pinned[0]
                        self.assertEqual(locking_mode(snapshot), 'exclusive' if copy_to else 'normal')
                        for _ in range(2):
                            self.assertEqual(snapshot.raw(snapshot.sheet('Sheet1'), 1, 1)['source'], str(ROWS - 1))
                    self.assertEqual(locking_mode(book), 'normal')

    def test_edit_during_list_job_succeeds(self):
        with self.workbook() as book:
            with self.paused_job(book) as (jobs, source, _):
                self.assertNotEqual(source.path, book.path)
                self.assertEqual(locking_mode(book), 'normal')
                receipt = book.mutate({'action': 'edit', 'operation_id': 'during', 'expected_state': book.state(),
                                       'cells': [{'row': 1, 'col': 1, 'source': '99'}]})
                self.assertEqual(receipt['outcome'], 'committed')
                # An independent tool is not held off either.
                with closing(sqlite3.connect(book.path, timeout=0)) as other:
                    other.execute('BEGIN EXCLUSIVE')
                    other.rollback()
            self.assertEqual(self.status(jobs), ('completed', ROWS))

    def test_release_and_cancel_remove_the_copy(self):
        for wal in (False, True):
            with self.subTest(wal=wal), self.workbook(wal) as book:
                own = [Path(str(book.path) + suffix) for suffix in (('', '-wal', '-shm') if wal else ('',))]
                jobs, request = self.prepare(book)
                jobs.start('list', request)
                self.finish(jobs)
                self.assertEqual(self.status(jobs), ('completed', ROWS))
                self.assertEqual(len(list(jobs.root.glob('list.snapshot-*.dhwb'))), 1)
                jobs.release('list')
                self.assertEqual(list(jobs.root.iterdir()), [])

                with self.paused_job(book) as (jobs, source, _):
                    jobs.cancel('list')
                self.assertEqual(self.status(jobs)[0], 'cancelled')
                with self.assertRaises(sqlite3.ProgrammingError):  # Closed, so Windows can delete the file.
                    source.db.execute('SELECT 1')
                # The copy stays until release. Only a WAL copy has files beside it.
                beside = ('', '-shm', '-wal') if wal else ('',)
                self.assertEqual(sorted(path.name for path in jobs.root.glob('list.snapshot-*')),
                                 [source.path.name + suffix for suffix in beside])
                jobs.release('list')
                self.assertEqual(list(jobs.root.iterdir()), [])
                # The files of the workbook itself stay.
                self.assertEqual([path for path in own if not path.is_file()], [])

    def test_failure_after_opening_the_copy_closes_and_removes_it(self):
        for wal in (False, True):
            with self.subTest(wal=wal), self.workbook(wal) as book:
                copy_to = book.path.parent / 'copy.dhwb'
                real, opened = Workbook._remember_marks, []

                def remember_marks(source):
                    real(source)
                    if source.path != book.path:
                        opened.append(source)
                        raise RuntimeError('marks failed')

                with patch.object(Workbook, '_remember_marks', remember_marks):
                    with self.assertRaisesRegex(RuntimeError, 'marks failed'):
                        with wait_before_readonly_snapshot(book, deadline=time.monotonic() + 30, copy_to=copy_to):
                            self.fail('the snapshot must not be handed out')
                with self.assertRaises(sqlite3.ProgrammingError):
                    opened[0].db.execute('SELECT 1')
                self.assertEqual(list(copy_to.parent.glob('copy.dhwb*')), [])


class CopyCase(ListJobCase):
    """Copies go page by page. ``self.step`` is called in every copy, with the number of pages so far or a few more."""

    def setUp(self):
        self.step, self.steps = lambda number: None, []
        real = calculation_wait.copy_pages

        def copy_pages(source, target, version, check):
            self.steps.append(0)

            def stepped():
                self.steps[-1] += 1
                self.step(self.steps[-1])
                check()
            real(source, target, version, stepped, pages=1)
        self.patch(calculation_wait, 'copy_pages', copy_pages)

    def patch(self, *arguments, **options):
        patcher = patch.object(*arguments, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def in_copy(self, action, at=3):
        """Call ``action`` once, in the middle of the first copy."""
        def step(number):
            if number == at and len(self.steps) == 1:
                action()
        self.steps.clear()
        self.step = step

    def run_job(self, book, **options):
        """Run a job to its end. Return its metadata and the rows that it found."""
        jobs, request = self.prepare(book, **options)
        jobs.start('list', request)
        self.finish(jobs)
        with jobs.journal('list') as (db, meta):
            rows = [json.loads(payload) for (payload,) in db.execute(f"SELECT payload FROM results ORDER BY {meta.get('order', 'seq')}")]
        self.assertEqual(book.copied_states, [])
        copies = [path.name for path in jobs.root.glob('list.snapshot-*.dhwb')]
        self.assertEqual(len(copies), int(meta['status'] == 'completed'))
        jobs.release('list')
        self.assertEqual(list(jobs.root.iterdir()), [])
        return meta, rows

    def edit(self, book, source, row=1, col=1):
        return book.mutate({'action': 'edit', 'operation_id': uuid.uuid4().hex, 'expected_state': book.state(),
                            'cells': [{'row': row, 'col': col, 'source': source}]})


class CopyTests(CopyCase):
    def test_an_edit_during_the_copy_is_saved_at_once_and_ends_the_job(self):
        for options in ({}, FIND):  # A search of stored sources needs no results, and copies in the same way.
            with self.subTest(options=options), self.workbook() as book:
                took = []

                def edit():
                    def run():
                        started = time.monotonic()
                        self.edit(book, '99')
                        took.append(time.monotonic() - started)
                    thread = threading.Thread(target=run)
                    thread.start()
                    thread.join(20)  # The copy waits for the edit here. An edit that waits for the copy would never end.
                    self.assertFalse(thread.is_alive())
                self.in_copy(edit)
                meta, rows = self.run_job(book, **options)
                self.assertEqual((meta['status'], meta['error']['code'], rows), ('failed', 'STALE_STATE', []))
                self.assertEqual((len(took), len(self.steps)), (1, 1))  # No second copy.
                self.assertEqual(self.run_job(book, **options)[0]['status'], 'completed')

    def test_another_program_can_write_during_the_copy(self):
        for wal in (False, True):
            with self.subTest(wal=wal), self.workbook(wal) as book:
                def write():
                    with closing(sqlite3.connect(book.path, timeout=1)) as db, db:
                        db.execute("UPDATE cells SET source='77' WHERE row=1")  # This does not touch dh_meta.
                self.in_copy(write)
                meta, _ = self.run_job(book)
                self.assertEqual((meta['status'], meta['error']['code']), ('failed', 'STALE_STATE'))
                self.assertEqual(self.run_job(book)[1][-1], {'row': 1})

    def test_results_that_another_service_stores_start_the_copy_again(self):
        with self.workbook() as book:
            with book.lock:
                self.assertTrue(book.store_write(lambda: None))
            with closing(Workbook(book.path)) as other:
                def store():
                    with book.lock:  # This session waits with its own results until the copy is there.
                        self.assertFalse(book.store_write(lambda: None))
                    for _ in range(1000):  # The other one does not know of the copy.
                        other.refresh()
                        if other.store_write(lambda: None):
                            return
                    self.fail('The other service could not store its results')
                self.in_copy(store)
                state = book.state()
                meta, rows = self.run_job(book)
                self.assertEqual((meta['status'], rows), ('completed', [{'row': row} for row in range(ROWS, 0, -1)]))
                self.assertEqual((len(self.steps), book.state()), (2, state))

    def test_a_program_that_dies_while_it_writes_does_no_harm(self):
        writer = ("import os,sqlite3,sys\ndb=sqlite3.connect(sys.argv[1],isolation_level=None,timeout=20)\ndb.execute('PRAGMA cache_size=5')\n"
                  "db.execute('PRAGMA synchronous=OFF')\n"  # It writes in many steps. On a slow disk the copy would wait too long for it.
                  "db.execute('BEGIN IMMEDIATE')\ndb.execute(\"UPDATE cells SET source='999'||source\")\nos._exit(1)")
        with self.workbook() as book:
            book.mutate({'action': 'edit', 'operation_id': 'wide', 'expected_state': book.state(),
                         'cells': [{'row': row, 'col': 2, 'source': 'x' * 3000} for row in range(1, 201)]})
            journal = Path(str(book.path) + '-journal')

            def die():
                subprocess.run([sys.executable, '-c', writer, str(book.path)])
                self.assertTrue(journal.exists())
            self.in_copy(die)
            meta, _ = self.run_job(book)
            self.assertFalse(journal.exists())  # The file is in order again, but it can have changed for all that DataHorizon knows.
            self.assertEqual((meta['status'], meta['error']['code'], len(self.steps)), ('failed', 'STALE_STATE', 1))
            meta, rows = self.run_job(book)
            self.assertEqual((meta['status'], rows), ('completed', [{'row': row} for row in range(ROWS, 0, -1)]))

    def test_cancel_while_copying_leaves_no_copy(self):
        for options in ({}, FIND):
            with self.subTest(options=options), self.workbook() as book:
                self.in_copy(lambda: book.operation_jobs().cancel('list'))
                self.assertEqual(self.run_job(book, **options)[0]['status'], 'cancelled')

    def test_closing_the_workbook_ends_the_copy(self):
        with self.workbook() as book:
            reached, root = threading.Event(), None

            def step(number):
                reached.set()
                time.sleep(.02)
            self.step = step
            jobs, request = self.prepare(book)
            jobs.start('list', request)
            thread = jobs.active['list'][1]
            self.assertTrue(reached.wait(20))
            jobs.close()
            self.assertFalse(thread.is_alive())  # So nothing has the file open, which Windows needs.
            self.assertEqual(self.status(jobs)[0], 'cancelled')
            self.assertEqual(list(jobs.root.glob('list.snapshot-*')), [])

    @unittest.skipIf(os.name == 'nt', 'Windows has no permission bits')
    def test_only_the_user_can_read_the_copy(self):
        with self.workbook() as book, self.paused_job(book) as (_, source, __):
            self.assertEqual(source.path.stat().st_mode & 0o777, 0o600)

    def test_a_job_never_mixes_two_states(self):
        """All cells hold the same number, every edit gives them all a new one, and half of them are formulas."""
        rnd, numbers, stop, failures, length = random.Random(7), {}, threading.Event(), [], .1
        with self.workbook() as book:
            book.start_calculation_worker()

            def write(number):
                with book.lock:
                    book.mutate({'action': 'edit', 'operation_id': uuid.uuid4().hex, 'expected_state': book.state(), 'cells': [
                        cell for row in range(1, ROWS + 1) for cell in (
                            {'row': row, 'col': 1, 'source': str(number)}, {'row': row, 'col': 2, 'source': f'=A{row}*2'},
                            {'row': row, 'col': 3, 'source': 'x' * rnd.randint(1, 3000)})]})
                    numbers[book.state()] = number

            def writer():
                number = 1
                while not stop.is_set():
                    number += 1
                    try:
                        write(number)
                    except Exception as error:
                        failures.append(error)
                    stop.wait(rnd.choice((0, .1, .5, 2, 4)) * length)  # Some jobs finish and others don't, also on a slow disk.
            write(1)
            seen, real = [], Workbook._list_rows

            def list_rows(source, sheet, scope, calc, deadline):
                seen.append({calc.cell(sheet, row, 2) for row in range(1, ROWS + 1)} | {2 * int(source.raw(sheet, row, 1)['source']) for row in range(1, ROWS + 1)})
                return real(source, sheet, scope, calc, deadline)
            thread, done, stale, until = threading.Thread(target=writer), 0, 0, time.monotonic() + 40
            with patch.object(Workbook, '_list_rows', list_rows):
                thread.start()
                try:
                    while (done < 8 or stale < 8) and time.monotonic() < until:
                        with book.lock:
                            state = book.state()
                            jobs, request = self.prepare(book, c2=2)
                            seen.clear()
                            started = time.monotonic()
                            jobs.start('list', request)
                        self.finish(jobs)
                        length = max(length, time.monotonic() - started)
                        with jobs.journal('list') as (_, meta):
                            pass
                        jobs.release('list')
                        if meta['status'] == 'completed':
                            done += 1
                            self.assertEqual(seen, [{2 * numbers[state]}])
                        else:
                            stale += 1
                            self.assertEqual(meta['error']['code'], 'STALE_STATE', meta)
                finally:
                    stop.set()
                    thread.join(30)
            self.assertEqual(failures, [])
            self.assertGreater(min(done, stale), 2)


class LimitTests(CopyCase):
    def test_the_limit_grows_with_the_workbook(self):
        with self.workbook() as book:
            limit = self.patch(calculation_wait, 'copy_limit', wraps=calculation_wait.copy_limit)
            left = []
            real = calculation_wait.Workbook

            def opening(*arguments, opening_deadline=None, **options):
                left.append(opening_deadline - time.monotonic())
                return real(*arguments, opening_deadline=opening_deadline, **options)
            self.patch(calculation_wait, 'Workbook', opening)
            size = book.path.stat().st_size
            self.assertEqual(self.run_job(book)[0]['status'], 'completed')
            limit.assert_called_once_with(size)
            # Checking the copy has what is left of that time, and not the 5 seconds of any other opening.
            self.assertEqual(len(left), 1)
            self.assertGreater(left[0], 6)

    def test_pages_that_only_a_wal_file_holds_count_too(self):
        with self.workbook() as book:
            limit = self.patch(calculation_wait, 'copy_limit', wraps=calculation_wait.copy_limit)
            with closing(sqlite3.connect(book.path, isolation_level=None)) as other:
                other.execute('PRAGMA journal_mode=WAL').fetchall()
                other.execute('PRAGMA wal_autocheckpoint=0').fetchall()
                size = book.path.stat().st_size
                other.execute("UPDATE cells SET source='x' || source || hex(zeroblob(2000))")
                self.assertEqual(book.path.stat().st_size, size)
                book.refresh()
                meta = self.run_job(book)[0]
                self.assertEqual(meta['status'], 'completed', meta)
                wal = Path(f'{book.path}-wal').stat().st_size
            self.assertGreater(wal, size)
            limit.assert_called_once_with(size + wal)

    def test_too_little_time_says_what_was_too_large_and_how_long_it_took(self):
        real = engine.check_integrity

        def slow_check(db, deadline):
            if phase == 'checking' and '.snapshot-' in db.execute('PRAGMA database_list').fetchone()[2]:
                time.sleep(max(0, deadline - time.monotonic()) + .01)
            real(db, deadline)
        self.patch(engine, 'check_integrity', slow_check)
        for phase in ('copying', 'checking'):
            for options in ({}, FIND):
                with self.subTest(phase, options=options), self.workbook() as book:
                    self.patch(calculation_wait, 'copy_limit', lambda size: .3)
                    self.step = (lambda number: time.sleep(.05)) if phase == 'copying' else lambda number: None
                    size = book.path.stat().st_size
                    meta, _ = self.run_job(book, **options)
                    self.assertEqual((meta['status'], meta['error']['code']), ('failed', 'TIMEOUT'))
                    self.assertRegex(meta['error']['message'],
                                     r'^Copying the workbook \([0-9.]+ MB\) took too long\. DataHorizon stopped after \d+ s\. ')
                    self.assertEqual(meta['error']['workbook_bytes'], size)
                    self.assertGreaterEqual(meta['error']['copy_seconds'], .3)

    def test_the_time_of_the_copy_does_not_count_for_the_job(self):
        with self.workbook() as book:
            self.step = lambda number: time.sleep(.02)
            deadlines, real = [], Workbook._list_rows

            def list_rows(source, sheet, scope, calc, deadline):
                deadlines.append((deadline, source.copy_seconds))
                return real(source, sheet, scope, calc, deadline)
            before = time.monotonic()
            with patch.object(Workbook, '_list_rows', list_rows):
                self.assertEqual(self.run_job(book)[0]['status'], 'completed')
            (deadline, copied), = deadlines
            self.assertGreater(copied, .1)
            self.assertGreaterEqual(deadline, before + 60 + copied)

    def test_a_workbook_that_keeps_changing_gets_an_answer_in_time(self):
        with self.workbook() as book, closing(Workbook(book.path)) as other:
            self.patch(calculation_wait, 'copy_limit', lambda size: .5)

            def step(number):
                if number == 3:
                    for _ in range(1000):
                        other.refresh()
                        if other.store_write(lambda: None):
                            return
            self.step = step
            meta, _ = self.run_job(book)
            self.assertEqual((meta['status'], meta['error']['code']), ('failed', 'TIMEOUT'))
            self.assertRegex(meta['error']['message'], r'^The results in the workbook changed \d+ times while DataHorizon copied it\. ')


if __name__ == '__main__':
    unittest.main()
