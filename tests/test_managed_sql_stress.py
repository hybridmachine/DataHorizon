# SPDX-License-Identifier: GPL-3.0-only
"""Fast transaction, hook-round and connection-recovery checks for managed SQL."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from datahorizon.engine import EngineError, Workbook
from datahorizon.workbook_code import activation, fingerprint


SLOW_SQL = (
    'WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<100000000) '
    'UPDATE Items SET qty=CASE WHEN _dh_row_id=1 THEN qty+1 '
    'ELSE (SELECT sum(x) FROM n) END'
)


class ManagedSqlStressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'stress.dhwb'
        self.book = Workbook(self.path, create=True)
        self.addCleanup(lambda: self.book.close())
        for table in ('Items', 'Derived'):
            self.apply('table_create', name=table, columns=[
                dict(name='key', type='text', required=True, unique=True),
                dict(name='qty', type='integer', required=True),
                dict(name='day', type='date'),
            ])
            self.apply('table_insert', table=table, rows=[
                dict(key='a', qty=1, day='2026-12-01'),
                dict(key='b', qty=2, day='2026-12-02'),
            ])

    def apply(self, action, **args):
        return self.book.mutate(dict(action=action, operation_id=uuid.uuid4().hex,
                                     expected_state=self.book.state(), **args))

    def snapshot(self):
        return {table: [tuple(row) for row in self.book.db.execute(
            f'SELECT * FROM "{table}" ORDER BY _dh_row_id')]
                for table in ('Items', 'Derived')}

    def cell(self, row=1):
        return self.book.raw(self.book.sheet('Sheet1'), row, 1)

    def bind(self, source, functions):
        self.apply('module_save', name='rules', source=source, macros=[],
                   fingerprint=fingerprint(self.book.db))
        for table, function in functions:
            self.apply('binding_save', event='table_change',
                       scope=dict(kind='table', table=table), module='rules',
                       function=function, required=True, fingerprint=fingerprint(self.book.db))
        self.book.approved_code = frozenset([activation(self.book)['activation_key']])

    def assert_clean_connection(self):
        self.assertFalse(self.book.db.in_transaction)
        self.assertEqual(self.book.db.execute('PRAGMA recursive_triggers').fetchone()[0], 0)
        self.assertEqual(self.book.db.execute('PRAGMA foreign_keys').fetchone()[0], 1)
        self.assertEqual(self.book.db.execute(
            "SELECT name FROM sqlite_master WHERE name GLOB '_dh_cap_*'").fetchall(), [])
        # Journal deliberately caches connection-local TEMP DDL. No row images,
        # charges or active capture flag may survive an operation.
        names = {row[0] for row in self.book.db.execute(
            "SELECT name FROM sqlite_temp_master WHERE type='table' AND name GLOB '_dh_cap_*'")}
        if '_dh_cap_budget' in names:
            self.assertEqual(self.book.db.execute(
                'SELECT events,bytes,active FROM temp._dh_cap_budget').fetchall(), [(0, 0, 0)])
        for name in names - {'_dh_cap_config', '_dh_cap_budget'}:
            self.assertEqual(self.book.db.execute(f'SELECT count(*) FROM temp."{name}"').fetchone()[0], 0)
        # Internal reads and transactional DDL would fail under a leaked authorizer.
        # A recursive query would fail under a leaked, already-cancelled progress handler.
        self.book.db.execute('SELECT revision FROM dh_meta').fetchone()
        self.assertEqual(self.book.db.execute(
            'WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<2000) '
            'SELECT sum(x) FROM n').fetchone()[0], 2001000)
        self.book.db.execute('SAVEPOINT recovery_probe')
        self.book.db.execute('CREATE TEMP TABLE recovery_probe(value)')
        self.book.db.execute('ROLLBACK TO recovery_probe')
        self.book.db.execute('RELEASE recovery_probe')

    def test_multiround_binding_sql_and_sheet_edits_share_single_undo(self):
        self.bind('''def first(ctx, changes):
    if changes[0]['action'] != 'sql_execute':
        return
    assert changes[0]['round'] == 1
    ctx.sql("UPDATE Derived SET qty=qty+10 WHERE key='a'")
    ctx.set('Sheet1!A1', 'first round')

def second(ctx, changes):
    if changes[0]['action'] != 'sql_execute':
        return
    assert changes[0]['round'] == 2
    assert ctx.sql("SELECT qty FROM Items WHERE key='a'")['rows'] == [[11]]
    assert ctx.sql("SELECT qty FROM Derived WHERE key='a'")['rows'] == [[11]]
    ctx.set('Sheet1!A1', 'second round')
''', [('Items', 'first'), ('Derived', 'second')])
        before, entries = self.snapshot(), len(self.book.undo)
        receipt = self.apply('sql_execute', sql="UPDATE Items SET qty=11 WHERE key='a'")
        self.assertEqual(receipt['outcome'], 'committed')
        self.assertEqual(self.snapshot()['Items'][0][2], 11)
        self.assertEqual(self.snapshot()['Derived'][0][2], 11)
        self.assertEqual(self.cell()['source'], 'second round')
        self.assertEqual(len(self.book.undo), entries + 1)
        after = self.snapshot()
        self.apply('undo')
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.cell())
        self.apply('redo')
        self.assertEqual(self.snapshot(), after)
        self.assertEqual(self.cell()['source'], 'second round')
        self.assert_clean_connection()

    def test_seventeenth_ctx_sql_round_rolls_back_all_changes(self):
        self.bind('''def recurse(ctx, changes):
    ctx.set('Sheet1!A1', changes[0]['round'])
    if changes[0]['round'] < 17:
        ctx.sql("UPDATE Items SET qty=qty+1 WHERE key='a'")
        ctx.sql("UPDATE Derived SET qty=qty+1 WHERE key='a'")
''', [('Items', 'recurse')])
        before, state, entries = self.snapshot(), self.book.state(), len(self.book.undo)
        # Each round starts a worker; 16 of them can outlast the ordinary budget on Windows.
        with patch('datahorizon.engine.OPERATION_SECONDS', 60), \
             patch.object(self.book, 'hook_dispatch', wraps=self.book.hook_dispatch) as dispatch:
            with self.assertRaises(EngineError) as caught:
                self.apply('sql_execute', sql="UPDATE Items SET qty=qty+1 WHERE key='a'")
        self.assertEqual(caught.exception.body['code'], 'HOOK_RECURSION')
        self.assertEqual(caught.exception.body['outcome'], 'rolled_back')
        self.assertEqual(sum(call.args[0] == 'sql' for call in dispatch.call_args_list), 32)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.book.state(), state)
        self.assertEqual(len(self.book.undo), entries)
        self.assertIsNone(self.cell())
        self.assert_clean_connection()

    def test_repeated_errors_restore_authorizer_progress_and_transaction_state(self):
        cases = [
            ('SQL_DENIED', 'UPDATE Items SET qty=(SELECT revision FROM dh_meta)'),
            ('LIMIT', 'WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<10001) '
                      "INSERT INTO Items(key,qty) SELECT 'new'||x,x FROM n"),
            # The integrated API calls SQLite integrity failures CONSTRAINT.
            ('CONSTRAINT', "UPDATE OR FAIL Items SET key='duplicate'"),
            ('INVALID_VALUE', "UPDATE Items SET day='not-a-date'"),
            ('CANCELLED', SLOW_SQL),
        ]
        for repeat in range(2):
            for code, sql in cases:
                with self.subTest(repeat=repeat, code=code):
                    before, state = self.snapshot(), self.book.state()
                    event, entered, timers = threading.Event(), threading.Event(), []
                    def trace(statement):
                        if code == 'CANCELLED' and statement == sql and not entered.is_set():
                            entered.set()
                            timer = threading.Timer(0.05, event.set)
                            timers.append(timer)
                            timer.start()
                    self.book.db.set_trace_callback(trace)
                    try:
                        with self.assertRaises(EngineError) as caught:
                            self.book.mutate(dict(action='sql_execute', sql=sql,
                                                  operation_id=uuid.uuid4().hex,
                                                  expected_state=state), cancel_event=event)
                    finally:
                        self.book.db.set_trace_callback(None)
                        for timer in timers:
                            timer.cancel()
                            timer.join()
                    self.assertEqual(caught.exception.body['code'], code)
                    self.assertEqual(caught.exception.body['outcome'], 'rolled_back')
                    if code == 'CANCELLED':
                        self.assertTrue(entered.is_set())
                        self.assertTrue(event.is_set())
                    self.assertEqual(self.snapshot(), before)
                    self.assertEqual(self.book.state(), state)
                    self.assert_clean_connection()
                    self.apply('sql_execute', sql="UPDATE Items SET qty=21 WHERE key='a'")
                    self.apply('table_update', table='Derived', edits=[dict(row_id='1', values=dict(qty=31))])
                    self.apply('edit', cells=[dict(row=1, col=1, source='recovered')])
                    for _ in range(3):
                        self.apply('undo')
                    self.assertEqual(self.snapshot(), before)
                    self.assertIsNone(self.cell())
                    self.assert_clean_connection()

    def test_external_write_has_no_capture_triggers_or_replayed_handlers(self):
        self.bind('''def audit(ctx, changes):
    ctx.set('Sheet1!A1', (ctx.value('Sheet1!A1') or 0) + 1)
''', [('Items', 'audit')])
        self.apply('sql_execute', sql="UPDATE Items SET qty=11 WHERE key='a'")
        self.assertEqual(self.cell()['source'], '1')
        self.assert_clean_connection()
        with closing(sqlite3.connect(self.path)) as direct:
            self.assertEqual(direct.execute(
                "SELECT name FROM sqlite_master WHERE name GLOB '_dh_cap_*'").fetchall(), [])
            direct.execute("UPDATE Items SET qty=99 WHERE key='a'")
            direct.commit()
        self.book.refresh()
        self.assertEqual(self.snapshot()['Items'][0][2], 99)
        self.assertEqual(self.cell()['source'], '1')
        approved = self.book.approved_code
        self.book.close()
        self.book = Workbook(self.path, approved_code=approved)
        self.book.refresh()
        self.assertEqual(self.cell()['source'], '1')
        self.assertEqual(self.snapshot()['Items'][0][2], 99)
        self.apply('sql_execute', sql="UPDATE Items SET qty=100 WHERE key='a'")
        self.assertEqual(self.cell()['source'], '2')
        self.assert_clean_connection()

    def test_reopen_preserves_success_failure_receipts_and_integrity(self):
        request = dict(action='sql_execute', sql="UPDATE Items SET qty=17 WHERE key='a'",
                       operation_id=uuid.uuid4().hex, expected_state=self.book.state())
        receipt = self.book.mutate(request)
        with self.assertRaises(EngineError) as caught:
            self.apply('sql_execute', sql="UPDATE Items SET key='same'")
        failure = caught.exception.body
        before = self.snapshot()
        self.book.close()
        self.book = Workbook(self.path)
        self.assertEqual(self.book.operation(receipt['operation_id']), receipt)
        self.assertEqual(self.book.operation(failure['operation_id'])['code'], 'CONSTRAINT')
        self.assertEqual(self.book.operation(failure['operation_id'])['outcome'], 'rolled_back')
        self.assertEqual(self.book.mutate(request), receipt)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.book.db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.assertEqual(self.book.db.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assert_clean_connection()


if __name__ == '__main__':
    unittest.main()
