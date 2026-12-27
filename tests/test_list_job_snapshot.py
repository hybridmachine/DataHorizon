# SPDX-License-Identifier: GPL-3.0-only
"""The private copy of a list job keeps its lock; the workbook of the user never does."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from datahorizon.calculation_wait import wait_before_readonly_snapshot
from datahorizon.engine import Workbook

ROWS = 20


def locking_mode(book):
    return book.db.execute('PRAGMA locking_mode').fetchone()[0]


class ListJobSnapshotTests(unittest.TestCase):
    @contextmanager
    def workbook(self, wal=False):
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp) / 'list.dhwb', create=True)) as book:
            book.mutate({'action': 'edit', 'operation_id': 'seed', 'expected_state': book.state(),
                         'cells': [{'row': row, 'col': 1, 'source': str(ROWS - row)} for row in range(1, ROWS + 1)]})
            if wal:  # Another SQLite tool may leave the file in WAL mode. The copy then has that mode too.
                book.db.execute('PRAGMA journal_mode=WAL').fetchall()
                book.refresh()
            yield book

    def prepare(self, book):
        jobs = book.operation_jobs()
        view = jobs.create({'job_id': 'list', 'action': 'list', 'expected_state': book.state(),
                            'r2': ROWS, 'c2': 1, 'sort': [{'col': 1}]})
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

    def test_cancel_while_copying_leaves_no_copy(self):
        with self.workbook() as book:
            jobs, request = self.prepare(book)
            real = Workbook.snapshot

            def snapshot(source, destination, **kwargs):
                jobs.cancel('list')
                return real(source, destination, **kwargs)

            with patch.object(Workbook, 'snapshot', snapshot):
                jobs.start('list', request)
                self.finish(jobs)
            self.assertEqual(self.status(jobs)[0], 'cancelled')
            self.assertEqual(list(jobs.root.glob('list.snapshot-*')), [])


if __name__ == '__main__':
    unittest.main()
