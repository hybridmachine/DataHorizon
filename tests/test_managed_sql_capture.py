# SPDX-License-Identifier: GPL-3.0-only
"""Snapshot-oracle and boundary tests independent of engine dispatch wiring."""
from contextlib import contextmanager, closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid

from datahorizon.engine import Workbook, EngineError
from datahorizon import relational, relational_rows, sql_capture, sql_mutations as sql


class ManagedSqlCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'sql.dhwb'
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.item = self.create('T', [dict(name='key', unique=True), dict(name='v', type='integer')])
        self.book.db.execute("INSERT INTO T(key,v) VALUES('a',10),('b',20),('c',30)")
        self.book.refresh()

    def create(self, name, columns):
        return self.book.mutate(dict(action='table_create', operation_id=str(uuid.uuid4()),
                                     expected_state=self.book.state(), name=name, columns=columns))['table']

    @contextmanager
    def transaction(self):
        book = self.book
        book.changes = {}
        book.pending_tables = {}
        book._table_change_count = 0
        book.table_record_keys = set()
        book.table_field_changes = set()
        book.change_bytes = 0
        book.deadline = time.monotonic() + 10
        book.cancel_event = None
        book.db.execute('BEGIN IMMEDIATE')
        try:
            yield
        finally:
            book.db.set_authorizer(None)
            book.db.set_progress_handler(None, 0)
            if book.db.in_transaction:
                book.db.execute('ROLLBACK')
            book.cancel_event = None

    def snapshot(self):
        return {('table', item['id'], str(row[0])):
                {col['id']: relational.from_sql(col, value) for col, value in zip(item['columns'], row[1:])}
                for item in relational.tables(self.book.db)
                for row in self.book.db.execute('SELECT * FROM ' + relational.quote(item['name']))}

    def oracle(self, statement, *, raw_events=None, **kwargs):
        with self.transaction():
            before = self.snapshot()
            result = sql.execute_dml(self.book, statement, **kwargs)
            after = self.snapshot()
            expected = {key: [before.get(key), after.get(key)] for key in before.keys() | after.keys()
                        if not relational_rows._same_image(before.get(key), after.get(key))}
            self.assertEqual(self.book.changes, expected)
            self.assertEqual(result['sql_summary']['net_rows'], len(expected))
            self.assertEqual(sum(t['net_rows'] for t in result['sql_summary']['tables']), len(expected))
            if raw_events is not None:
                self.assertEqual(result['sql_summary']['raw_events'], raw_events)
            self.assertEqual(self.book.db.execute('PRAGMA recursive_triggers').fetchone()[0], 0)
            return result

    def denied(self, statement, code='SQL_DENIED', **kwargs):
        with self.transaction():
            before = self.snapshot()
            with self.assertRaises(EngineError, msg=statement) as failure:
                sql.execute_dml(self.book, statement, **kwargs)
            self.assertEqual(failure.exception.body['code'], code, (statement, failure.exception.body))
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.book.changes, {})
            self.assertEqual(self.book.pending_tables, {})
            # Both callbacks must be removed even when admission/execution fails.
            self.book.db.execute('PRAGMA user_version')
            self.assertTrue(self.book.db.in_transaction)
            return failure.exception

    def test_snapshot_oracle_statement_matrix(self):
        cases = [
            ("INSERT INTO T(key,v) VALUES('d',40),('e',50)", 2),
            ("INSERT INTO T(key,v) SELECT key||'copy',v+1 FROM T", 3),
            ("UPDATE T SET v=v+10 WHERE key!='b'", 2),
            ("DELETE FROM T WHERE v>=20", 2),
            ("DELETE FROM T", 3),
            ("WITH picked(k,n) AS (SELECT 'd',40) INSERT INTO T(key,v) SELECT k,n FROM picked", 1),
            ("WITH picked AS (SELECT key FROM T WHERE v>=20) UPDATE T SET v=9 WHERE key IN picked", 2),
            ("WITH picked AS (SELECT key FROM T WHERE v>=20) DELETE FROM T WHERE key IN picked", 2),
            ("INSERT INTO T(key,v) VALUES('a',99) ON CONFLICT(key) DO UPDATE SET v=excluded.v", 1),
            ("INSERT INTO T(key,v) VALUES('d',99) ON CONFLICT(key) DO UPDATE SET v=excluded.v", 1),
            ("INSERT INTO T(key,v) VALUES('a',99) ON CONFLICT(key) DO NOTHING", 0),
            ("INSERT OR IGNORE INTO T(key,v) VALUES('a',99)", 0),
            ("INSERT OR REPLACE INTO T(key,v) VALUES('a',99)", 2),
            ("UPDATE OR REPLACE T SET key='b' WHERE key='a'", 2),
            ("UPDATE T SET v=v", 3),
        ]
        for statement, events in cases:
            with self.subTest(sql=statement):
                self.oracle(statement, raw_events=events)

    def test_replace_summary_accounts_for_deleted_identity(self):
        result = self.oracle("INSERT OR REPLACE INTO T(key,v) VALUES('a',99)", raw_events=2)
        summary = result['sql_summary']
        self.assertEqual((summary['inserted'], summary['updated'], summary['deleted']), (1, 0, 1))
        result = self.oracle("UPDATE OR REPLACE T SET key='b' WHERE key='a'", raw_events=2)
        self.assertEqual((result['sql_summary']['updated'], result['sql_summary']['deleted']), (1, 1))

    def test_statement_coalesces_multiple_upserts_to_one_row(self):
        result = self.oracle("INSERT INTO T(key,v) VALUES('a',11),('a',12),('a',13) "
                             "ON CONFLICT(key) DO UPDATE SET v=excluded.v", raw_events=3)
        self.assertEqual(result['sql_summary']['updated'], 1)
        result = self.oracle("INSERT INTO T(key,v) VALUES('a',11),('a',10) "
                             "ON CONFLICT(key) DO UPDATE SET v=excluded.v", raw_events=2)
        self.assertEqual(result['sql_summary']['net_rows'], 0)
        self.assertGreater(result['sql_summary']['charged_bytes'], 256)

    def test_insert_then_update_same_row_coalesces(self):
        result = self.oracle("INSERT INTO T(key,v) VALUES('d',11),('d',12) "
                             "ON CONFLICT(key) DO UPDATE SET v=excluded.v", raw_events=2)
        self.assertEqual(result['sql_summary']['inserted'], 1)
        self.assertEqual(result['sql_summary']['updated'], 0)

    def test_coalescing_across_statements_uses_shared_accumulator(self):
        with self.transaction():
            sql.execute_dml(self.book, "UPDATE T SET v=11 WHERE key='a'")
            sql.execute_dml(self.book, "UPDATE T SET v=10 WHERE key='a'")
            self.assertEqual(self.book.pending_tables, {})
            self.assertEqual(len(self.book.changes), 1)
            before, after = next(iter(self.book.changes.values()))
            self.assertEqual(before, after)

    def test_returning_is_projection_not_capture(self):
        result = self.oracle('UPDATE T SET v=v+1 RETURNING key,v', returning_limit=1, raw_events=3)
        self.assertEqual(result['returning'], dict(columns=['key', 'v'], rows=[['a', 11]], truncated=True))
        result = self.oracle('UPDATE T SET v=v+1 RETURNING key,v', returning_bytes=15, raw_events=3)
        self.assertTrue(result['returning']['truncated'])
        self.assertEqual(result['sql_summary']['updated'], 3)
        result = self.oracle('UPDATE T SET v=v+1 WHERE 0 RETURNING v', raw_events=0)
        self.assertEqual(result['returning'], dict(columns=['v'], rows=[], truncated=False))
        result = self.oracle('UPDATE T SET v=v+1 RETURNING v', returning_limit=0)
        self.assertEqual(result['returning']['rows'], [])
        self.assertTrue(result['returning']['truncated'])

    def test_returning_row_and_byte_defaults(self):
        with self.transaction():
            result = sql.execute_dml(self.book, 'WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<1001) '
                                      "INSERT INTO T(key,v) SELECT 'n'||x,x FROM n RETURNING v")
            self.assertEqual(result['sql_summary']['inserted'], 1001)
            self.assertEqual(len(result['returning']['rows']), 1000)
            self.assertTrue(result['returning']['truncated'])
        with self.transaction():
            result = sql.execute_dml(self.book, 'WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<100) '
                                      "INSERT INTO T(key,v) SELECT 'n'||x,x FROM n RETURNING printf('%20000s',key)")
            self.assertTrue(result['returning']['truncated'])
            self.assertLessEqual(len(result['returning']['rows']), 53)
            self.assertEqual(result['sql_summary']['inserted'], 100)

    def test_returning_width_and_unrepresentable_values_rollback(self):
        self.denied('UPDATE T SET v=v+1 RETURNING ' + ','.join('v AS c'+str(i) for i in range(257)), 'QUERY_LIMIT')
        self.denied("UPDATE T SET v=v+1 RETURNING x'00ff'", 'QUERY_VALUE')
        self.denied('UPDATE T SET v=v+1 RETURNING 1e999', 'QUERY_VALUE')

    def test_all_typed_columns_and_named_bindings(self):
        types = list(relational.TYPES)
        item = self.create('Typed', [dict(name='c'+str(i), type=kind) for i, kind in enumerate(types)])
        values = ['00123', 17, 1.25, True, '2024-02-29', '12:34:56', '2024-02-29T12:34:56']
        declarations = [dict(name='p'+str(i), type=kind) for i, kind in enumerate(types)]
        params = {'p'+str(i): value for i, value in enumerate(values)}
        with self.transaction():
            result = sql.execute_dml(self.book, 'INSERT INTO Typed('+','.join(c['name'] for c in item['columns'])+') VALUES('
                                     + ','.join(':'+d['name'] for d in declarations)+')', parameters=declarations, values=params)
            self.assertEqual(result['sql_summary']['inserted'], 1)
            after = next(iter(self.book.changes.values()))[1]
            self.assertEqual(list(after.values()), values)
            self.assertIs(type(after[item['columns'][3]['id']]), bool)
            self.assertIs(type(after[item['columns'][2]['id']]), float)

    def test_invalid_temporal_images_and_storage_values_rollback(self):
        self.create('Dates', [dict(name='d', type='date'), dict(name='t', type='time'), dict(name='dt', type='datetime')])
        for col, value in [('d', '2023-02-29'), ('d', 'tomorrow'), ('t', '25:00:00'), ('dt', '2024-02-30T01:00:00')]:
            with self.subTest(column=col, value=value):
                self.denied(f"INSERT INTO Dates({col}) VALUES('{value}')", 'INVALID_VALUE')
        for statement in ("UPDATE T SET key=x'00ff'", 'UPDATE T SET v=9007199254740992',
                          "UPDATE T SET key=printf('%65537s','x')", 'UPDATE T SET v=1e999'):
            with self.subTest(sql=statement):
                self.denied(statement, 'CONSTRAINT')

    def test_every_intermediate_after_image_is_validated(self):
        self.create('Dates', [dict(name='key', unique=True), dict(name='d', type='date')])
        self.book.db.execute("INSERT INTO Dates(key,d) VALUES('a','2024-01-01')")
        self.book.refresh()
        self.denied("INSERT INTO Dates(key,d) VALUES('a','2024-02-30'),('a','2024-01-01') "
                    'ON CONFLICT(key) DO UPDATE SET d=excluded.d', 'INVALID_VALUE')

    def test_denial_matrix(self):
        cases = [
            'SELECT * FROM T', 'WITH x AS (SELECT 1) SELECT * FROM x',
            'CREATE TABLE Bad(v)', 'CREATE TEMP TABLE Bad(v)', 'DROP TABLE T',
            'ALTER TABLE T ADD COLUMN z', 'CREATE INDEX bad ON T(v)',
            'CREATE VIEW bad AS SELECT * FROM T', 'PRAGMA foreign_keys=OFF',
            "ATTACH ':memory:' AS extra", 'DETACH main', 'VACUUM', 'REINDEX', 'ANALYZE',
            'BEGIN', 'COMMIT', 'ROLLBACK', 'SAVEPOINT x', 'RELEASE x',
            'UPDATE dh_meta SET revision=0', 'DELETE FROM dh_relational',
            'DELETE FROM cells', 'DELETE FROM sheets', 'DELETE FROM operations',
            'DELETE FROM sqlite_sequence', "INSERT INTO sqlite_sequence(name,seq) VALUES('T',100)",
            'UPDATE T SET _dh_row_id=4', 'UPDATE T SET rowid=4',
            'UPDATE T SET _rowid_=4', 'UPDATE T SET oid=4',
            "INSERT INTO T VALUES(9,'d',40)", "INSERT INTO T SELECT 9,'d',40",
            "INSERT INTO T(_dh_row_id,key,v) VALUES(9,'d',40)",
            "INSERT INTO T(rowid,key,v) VALUES(9,'d',40)",
            "INSERT INTO T(_rowid_,key,v) VALUES(9,'d',40)",
            "INSERT INTO T(oid,key,v) VALUES(9,'d',40)",
            "INSERT INTO main.'T' AS dest('_dh_row_id',key,v) VALUES(9,'d',40)",
            "INSERT INTO T(key,v) VALUES('a',99) ON CONFLICT(key) DO UPDATE SET rowid=9",
            "UPDATE T SET v=random()", "UPDATE T SET key=load_extension('x')",
            'UPDATE T SET v=(SELECT revision FROM dh_meta)',
            'UPDATE T SET v=(SELECT count(*) FROM sqlite_schema)',
            "UPDATE OR ROLLBACK T SET key='a'", "INSERT OR /* comment */ ROLLBACK INTO T(key) VALUES('a')",
        ]
        for statement in cases:
            with self.subTest(sql=statement):
                self.denied(statement)

    def test_admission_invalid_sql(self):
        cases = ['', ' ', '-- empty', '/* unfinished', "UPDATE T SET key='unterminated",
                 'UPDATE T SET v=1; SELECT * FROM T', 'UPDATE T SET v=1;;',
                 'UPDATE T SET v=?', 'UPDATE T SET v=?1', 'UPDATE T SET v=@v',
                 'UPDATE T SET v=$v', 'UPDATE T SET v=:_v', 'UPDATE T SET v=:',
                 'UPDATE T SET v=1\0', 'x'*65537, 'UPDATE T SET v=(1', '\ud800']
        for statement in cases:
            with self.subTest(sql=repr(statement[:80])):
                self.denied(statement, 'INVALID_SQL')
        with self.assertRaises(EngineError) as failure:
            sql.classify('INSERT INTO T(key) VALUES(1) ON CONFLICT ROLLBACK')
        self.assertEqual(failure.exception.body['code'], 'SQL_DENIED')

    def test_tokens_ignore_comments_literals_and_quoted_identifiers(self):
        self.oracle("/* ? @x $x ; OR ROLLBACK */ UPDATE T SET key=';?@$ OR ROLLBACK' WHERE key='a'; -- tail")
        for statement in ['SELECT 1;', 'WITH x AS (SELECT 1) SELECT * FROM x',
                          'WITH RECURSIVE x(n) AS NOT MATERIALIZED (VALUES(1)) SELECT n FROM x',
                          'WITH "update" AS (SELECT 1), y AS MATERIALIZED (SELECT * FROM "update") SELECT * FROM y']:
            self.assertEqual(sql.classify(statement), 'query')
        self.oracle('WITH "update" AS (SELECT 1) INSERT INTO main."T" AS dest (`key`,[v]) VALUES(\'d\',40);')

    def test_parameter_validation_and_conversion(self):
        self.oracle('UPDATE T SET v=:n WHERE key=:k',
                    parameters=[dict(name='n', type='integer'), dict(name='k')], values=dict(n='42', k='a'))
        invalid = [({}, []), (dict(n=1), []), (dict(n=1), [dict(name='n'), dict(name='n')]),
                   (dict(n=1), [dict(name='n', type='blob')]),
                   (dict(n=1, extra=2), [dict(name='n')]),
                   (dict(n=1), [dict(name='n', nullable=1)]),
                   (dict(n=1), [dict(name='n', extra=True)]),
                   (dict(n=1), [dict(name='_n')])]
        for values, parameters in invalid:
            with self.subTest(values=values, parameters=parameters):
                self.denied('UPDATE T SET v=:n', 'INVALID_PARAMETERS', values=values, parameters=parameters)
        self.denied('UPDATE T SET v=:n', 'REQUIRED_VALUE', values=dict(n=None), parameters=[dict(name='n', type='integer')])
        self.oracle('UPDATE T SET v=:n', values=dict(n=None), parameters=[dict(name='n', type='integer', nullable=True)])

    def test_statement_failure_rolls_back_or_fail_partial_writes(self):
        self.denied("UPDATE OR FAIL T SET key='same'", 'CONSTRAINT')
        self.denied("INSERT OR FAIL INTO T(key,v) VALUES('d',40),('a',90)", 'CONSTRAINT')
        self.denied('UPDATE T SET missing=1', 'INVALID_SQL')

    def test_raw_event_limit_counts_noops_and_rolls_back(self):
        with self.transaction():
            self.book.db.execute('WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<10000) '
                                  "INSERT INTO T(key,v) SELECT 'n'||x,x FROM n")
            before = self.snapshot()
            with self.assertRaises(EngineError) as failure:
                sql.execute_dml(self.book, 'UPDATE T SET v=v')
            self.assertEqual(failure.exception.body['code'], 'LIMIT')
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.book.changes, {})
            self.assertEqual(self.book.db.execute('PRAGMA recursive_triggers').fetchone()[0], 0)

    def test_exact_raw_event_limit_succeeds_for_noops(self):
        with self.transaction():
            self.book.db.execute('DELETE FROM T')
            self.book.db.execute('WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<10000) '
                                  "INSERT INTO T(key,v) SELECT 'n'||x,x FROM n")
            result = sql.execute_dml(self.book, 'UPDATE T SET v=v')
            self.assertEqual(result['sql_summary']['raw_events'], 10000)
            self.assertEqual(result['sql_summary']['net_rows'], 0)

    def test_raw_byte_limit_and_accumulator_budget_restore(self):
        self.create('Payload', [dict(name='v')])
        with self.transaction():
            self.book.db.executemany('INSERT INTO Payload(v) VALUES(?)', [('é'*32768,)] * 33)
            with self.assertRaises(EngineError) as failure:
                sql.execute_dml(self.book, 'UPDATE Payload SET v=v')
            self.assertEqual(failure.exception.body['code'], 'LIMIT')
            self.assertEqual(self.book.changes, {})
        with self.transaction():
            sql.execute_dml(self.book, "UPDATE T SET v=11 WHERE key='a'")
            saved = deepcopy((self.book.changes, self.book.pending_tables, self.book.table_field_changes))
            self.book.change_bytes = 8*1024*1024-1
            with self.assertRaises(EngineError) as failure:
                sql.execute_dml(self.book, 'UPDATE T SET v=v+1')
            self.assertEqual(failure.exception.body['code'], 'LIMIT')
            self.assertEqual((self.book.changes, self.book.pending_tables, self.book.table_field_changes), saved)
            self.assertEqual(self.book.change_bytes, 8*1024*1024-1)
            self.assertEqual(self.book.db.execute("SELECT v FROM T WHERE key='a'").fetchone()[0], 11)

    def test_sqlite_interrupt_preserves_cause_and_connection_recovery(self):
        statement = ('WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<100000000) '
                     'UPDATE T SET v=(SELECT sum(x) FROM n)')
        for reason in ('TIMEOUT', 'CANCELLED'):
            with self.subTest(reason=reason), self.transaction():
                timer = None
                if reason == 'TIMEOUT':
                    self.book.deadline = time.monotonic() + 0.08
                else:
                    self.book.cancel_event = threading.Event()
                    timer = threading.Timer(0.08, self.book.cancel_event.set)
                    timer.start()
                try:
                    with self.assertRaises(EngineError) as failure:
                        sql.execute_dml(self.book, statement)
                    self.assertEqual(failure.exception.body['code'], reason)
                    self.assertIsInstance(failure.exception.__cause__, sqlite3.Error)
                    self.assertEqual(failure.exception.__cause__.sqlite_errorcode & 255, sqlite3.SQLITE_INTERRUPT)
                    self.assertFalse(self.book.db.in_transaction)
                    self.assertEqual(self.book.changes, {})
                    self.book.db.execute('BEGIN IMMEDIATE')
                    self.book.db.execute('SAVEPOINT receipt')
                    self.book.db.execute('RELEASE receipt')
                    self.assertEqual(self.book.db.execute('SELECT sum(v) FROM T').fetchone()[0], 60)
                finally:
                    if timer:
                        timer.join()

    def test_preview_preserves_live_accumulators_and_state(self):
        book = self.book
        book.changes = {('sentinel',): ['old', 'new']}
        book.pending_tables = {('pending',): {'before': 1}}
        book.change_bytes = 123
        changes, pending = book.changes, book.pending_tables
        before = deepcopy((changes, pending, book.change_bytes, self.snapshot(), book.state()))
        # A preview must not attempt to import/run a configured hook.
        book.handler = '/does/not/exist.py'
        args = dict(expected_state=book.state(), sql='UPDATE T SET v=v+1 RETURNING v', sample_limit=2)
        result = sql.preview(book, args)
        self.assertEqual(set(result), {'state', 'can_apply', 'review_digest', 'hooks_executed', 'summary', 'samples', 'returning', 'report'})
        self.assertTrue(result['can_apply'])
        self.assertFalse(result['hooks_executed'])
        self.assertEqual(len(result['samples']), 2)
        self.assertEqual(result['summary']['updated'], 3)
        self.assertEqual(result['samples'][0]['op'], 'update')
        self.assertEqual((changes, pending, book.change_bytes, self.snapshot(), book.state()), before)
        self.assertIs(book.changes, changes)
        self.assertIs(book.pending_tables, pending)
        self.assertFalse(book.db.in_transaction)
        self.assertEqual(sql.preview(book, args)['review_digest'], result['review_digest'])

    def test_preview_digest_bound_to_sql_state_schema_and_typed_values(self):
        args = dict(expected_state=self.book.state(), sql='UPDATE T SET v=:n WHERE key=:k',
                    parameters=[dict(name='n', type='integer'), dict(name='k')], values=dict(n='42', k='a'))
        result = sql.preview(self.book, args)
        reverse = {**args, 'parameters': list(reversed(args['parameters'])), 'values': dict(k='a', n=42)}
        self.assertEqual(sql.preview(self.book, reverse)['review_digest'], result['review_digest'])
        with self.transaction():
            sql.execute_dml(self.book, args['sql'], parameters=args['parameters'], values=args['values'],
                            review_digest=result['review_digest'])
        for statement, values in [(args['sql']+' ', args['values']), (args['sql'], dict(n=43, k='a'))]:
            self.denied(statement, 'STALE_REVIEW', parameters=args['parameters'], values=values,
                        review_digest=result['review_digest'])
        self.book.db.execute('UPDATE dh_meta SET revision=revision+1')
        self.denied(args['sql'], 'STALE_REVIEW', parameters=args['parameters'], values=args['values'],
                    review_digest=result['review_digest'])

    def test_preview_bool_parameter_and_rejection_cleanup(self):
        self.create('Flags', [dict(name='active', type='boolean')])
        args = dict(expected_state=self.book.state(), sql='INSERT INTO Flags(active) VALUES(:flag)',
                    parameters=[dict(name='flag', type='boolean')], values=dict(flag=True))
        self.assertTrue(sql.preview(self.book, args)['can_apply'])
        for change, code in [({'sample_limit':101}, 'INVALID_ARGUMENT'), ({'sample_limit':True}, 'INVALID_ARGUMENT'),
                             ({'expected_state':'stale'}, 'STALE_STATE'), ({'extra':1}, 'INVALID_ARGUMENT'),
                             ({'sql':'SELECT 1', 'parameters':[], 'values':{}}, 'SQL_DENIED')]:
            with self.assertRaises(EngineError) as failure:
                sql.preview(self.book, {**args, **change})
            self.assertEqual(failure.exception.body['code'], code)
            self.assertFalse(self.book.db.in_transaction)
        self.book.repair = True
        with self.assertRaises(EngineError) as failure:
            sql.preview(self.book, args)
        self.assertEqual(failure.exception.body['code'], 'REPAIR_SCOPE')

    def test_high_water_mark_guards_identity_exhaustion(self):
        for mode in ('sequence', 'maximum'):
            with self.subTest(mode=mode), self.transaction():
                if mode == 'sequence':
                    self.book.db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='T'", (2**63-1,))
                else:
                    self.book.db.execute('UPDATE T SET _dh_row_id=? WHERE key=\'a\'', (2**63-1,))
                    self.book.db.execute("UPDATE sqlite_sequence SET seq=3 WHERE name='T'")
                with self.assertRaises(EngineError) as failure:
                    sql.execute_dml(self.book, "INSERT INTO T(key) VALUES('d')")
                self.assertEqual(failure.exception.body['code'], 'ROW_ID_LIMIT')

    def test_direct_sqlite_and_ordinary_engine_writes_are_uncaptured(self):
        db = self.book.db
        journal = sql_capture.Journal(db, relational.tables(db))
        self.assertEqual(list(journal.events()), [])
        with closing(sqlite3.connect(self.path)) as direct:
            direct.execute("UPDATE T SET v=88 WHERE key='a'")
            direct.commit()
            self.assertEqual(direct.execute('SELECT name FROM sqlite_temp_schema').fetchall(), [])
            self.assertEqual(direct.execute("SELECT name FROM sqlite_schema WHERE name GLOB '_dh_cap_*'").fetchall(), [])
        self.assertEqual(list(journal.events()), [])
        with self.transaction():
            sql.execute_dml(self.book, "UPDATE T SET v=89 WHERE key='a'")
            self.assertEqual(list(journal.events()), [])
            # A retained capture installation must be dormant for explicit edits.
            for _ in range(10):
                db.execute('UPDATE T SET v=v')
            self.assertEqual(journal.budget(), (0, 0))
            self.assertEqual(list(journal.events()), [])
        self.book.refresh()
        self.assertEqual(db.execute("SELECT v FROM T WHERE key='a'").fetchone()[0], 88)

    def test_journal_reuses_schema_and_recovers_catalog_rollback(self):
        db = self.book.db
        first = sql_capture.Journal(db, relational.tables(db))
        version = db.execute('PRAGMA temp.schema_version').fetchone()[0]
        sql_capture.Journal(db, relational.tables(db))
        self.assertEqual(db.execute('PRAGMA temp.schema_version').fetchone()[0], version)
        self.create('Other', [dict(name='x')])
        self.oracle("INSERT INTO Other(x) VALUES('value')", raw_events=1)
        # The first installation was restored by transaction rollback; next
        # installation must inspect TEMP state instead of a stale Python cache.
        self.oracle("INSERT INTO Other(x) VALUES('value')", raw_events=1)
        self.assertEqual(first.budget(), (0, 0))

    def test_physical_table_rebuild_reinstalls_capture_with_same_catalog(self):
        db = self.book.db
        sql_capture.Journal(db, relational.tables(db))
        # A relationship operation can replace a table with the same catalog
        # payload, dropping the associated TEMP triggers in the process.
        db.execute('DROP TABLE T')
        db.execute(relational.table_sql(self.item))
        db.execute("INSERT INTO T(key,v) VALUES('a',10)")
        self.oracle('UPDATE T SET v=v+1', raw_events=1)

    def test_capture_tables_cannot_be_accessed_by_user_sql(self):
        sql_capture.Journal(self.book.db, relational.tables(self.book.db))
        for statement in ['UPDATE temp._dh_cap_budget SET active=0',
                          'DELETE FROM temp._dh_cap_seq',
                          'UPDATE T SET v=(SELECT events FROM temp._dh_cap_budget)',
                          'INSERT INTO temp._dh_cap_seq(seq,table_idx) VALUES(1,0)']:
            with self.subTest(sql=statement):
                self.denied(statement)
        # The SQLite authorizer's source field also carries CTE names. Naming a
        # CTE like a trusted trigger must never grant access to the TEMP logs.
        for cte in ('_dh_cap_0_UPDATE', '"_dh_cap_0_UPDATE"', "'_dh_cap_0_UPDATE'"):
            self.denied(f'WITH {cte} AS (SELECT events FROM temp._dh_cap_budget) '
                        f'UPDATE T SET v=(SELECT events FROM {cte})')

    def test_maximum_width_table_and_scalar_budget(self):
        item = self.create('Wide', [dict(name='c'+str(i), type='integer') for i in range(256)])
        names = ','.join(col['name'] for col in item['columns'])
        result = self.oracle('INSERT INTO Wide('+names+') VALUES('+','.join('1' for _ in range(256))+')', raw_events=1)
        self.assertEqual(result['sql_summary']['inserted'], 1)
        with self.transaction():
            self.book.db.executemany('INSERT INTO Wide(c0) VALUES(?)', [(i,) for i in range(40)])
            before = self.snapshot()
            # Only 40 raw events, but 40*256 changed fields exceed the shared
            # operation budget. The statement and partial accumulator roll back.
            with self.assertRaises(EngineError) as failure:
                sql.execute_dml(self.book, 'UPDATE Wide SET '+','.join(col['name']+'=2' for col in item['columns']))
            self.assertEqual(failure.exception.body['code'], 'LIMIT')
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.book.changes, {})
            self.assertEqual(self.book.table_field_changes, set())

    def test_identity_aliases_remain_denied_when_shadowed_by_user_columns(self):
        self.create('Aliases', [dict(name='rowid', type='integer'), dict(name='oid', type='integer')])
        self.denied('UPDATE Aliases SET rowid=1')
        self.denied('UPDATE Aliases SET oid=1')

    def test_cte_constant_projection_and_query_identity_read(self):
        result = self.oracle("WITH n(x) AS (VALUES(1)) INSERT INTO T(key,v) SELECT 'd',7 FROM n", raw_events=1)
        self.assertEqual(result['sql_summary']['inserted'], 1)
        with self.transaction():
            result = sql.execute_broker_sql(self.book, dict(sql='WITH n(x) AS (VALUES(1),(2)) SELECT count(*) FROM n'))
            self.assertEqual(result['rows'], [[2]])
            result = sql.execute_broker_sql(self.book, dict(sql="SELECT rowid,_rowid_,oid,_dh_row_id FROM T WHERE key='a'"))
            self.assertEqual(result['rows'], [[1, 1, 1, 1]])

    def test_preview_failure_rolls_back_and_schema_changes_invalidate_review(self):
        args = dict(sql='UPDATE T SET v=v+1', expected_state=self.book.state())
        review = sql.preview(self.book, args)
        self.create('Extra', [dict(name='v')])
        self.denied(args['sql'], 'STALE_REVIEW', review_digest=review['review_digest'])
        before = self.snapshot()
        with self.assertRaises(EngineError):
            sql.preview(self.book, dict(sql="UPDATE OR FAIL T SET key='x'", expected_state=self.book.state()))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.book.db.in_transaction)

    def test_recursive_setting_restored_on_success_and_failure(self):
        self.book.db.execute('PRAGMA recursive_triggers=ON')
        with self.transaction():
            sql.execute_dml(self.book, 'UPDATE T SET v=v+1')
            self.assertEqual(self.book.db.execute('PRAGMA recursive_triggers').fetchone()[0], 1)
            with self.assertRaises(EngineError):
                sql.execute_dml(self.book, "UPDATE T SET key='collision'")
            self.assertEqual(self.book.db.execute('PRAGMA recursive_triggers').fetchone()[0], 1)

    def test_broker_reads_uncommitted_data_and_infers_values(self):
        with self.transaction():
            result = sql.execute_broker_sql(self.book, dict(sql='UPDATE T SET v=:v WHERE key=:k', params=dict(v=44, k='a')))
            self.assertEqual(result['mode'], 'execute')
            result = sql.execute_broker_sql(self.book, dict(sql='SELECT v,:flag,:nothing,:number FROM T WHERE key=:key',
                                                          params=dict(flag=True, nothing=None, number=1.25, key='a')))
            self.assertEqual(result['mode'], 'query')
            self.assertEqual(result['rows'], [[44, 1, None, 1.25]])
            self.assertEqual(len(self.book.changes), 1)
            self.assertTrue(self.book.db.in_transaction)

    def test_broker_query_limits_and_denials(self):
        with self.transaction():
            for statement, code in [
                ('SELECT * FROM dh_meta', 'SQL_DENIED'), ('SELECT random()', 'SQL_DENIED'),
                ('SELECT :missing', 'INVALID_PARAMETERS'),
                ('WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<1001) SELECT x FROM n', 'QUERY_LIMIT'),
                ("WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<100) SELECT printf('%6000s','x') FROM n", 'QUERY_LIMIT')]:
                with self.subTest(sql=statement), self.assertRaises(EngineError) as failure:
                    sql.execute_broker_sql(self.book, dict(sql=statement))
                self.assertEqual(failure.exception.body['code'], code)
                self.book.db.execute('PRAGMA user_version')
            with self.assertRaises(EngineError):
                sql.execute_broker_sql(self.book, dict(sql='SELECT :v', params=dict(v=[])))

    def test_broker_returning_bound_and_mutate_keys(self):
        with self.transaction():
            result = sql.execute_broker_sql(self.book, dict(sql='WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<201) '
                                                            "INSERT INTO T(key,v) SELECT 'n'||x,x FROM n RETURNING v"))
            self.assertEqual(len(result['returning']['rows']), 200)
            self.assertTrue(result['returning']['truncated'])
            self.assertEqual(result['summary']['inserted'], 201)
            result = sql.mutate(self.book, dict(action='sql_execute', sql="UPDATE T SET v=88 WHERE key='a'"))
            self.assertEqual(result['sql_summary']['updated'], 1)
            with self.assertRaises(EngineError) as failure:
                sql.mutate(self.book, dict(action='sql_execute', sql='DELETE FROM T', unsafe=True))
            self.assertEqual(failure.exception.body['code'], 'INVALID_ARGUMENT')


class RawJournalTests(unittest.TestCase):
    def test_lossless_sqlite_storage_classes_and_global_order(self):
        with closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
            # Deliberately affinity-free fixture: the native typed table CHECKs
            # would reject a BLOB before capture. This probes the transport itself.
            tables = [dict(id=name, name=name, columns=[dict(id='v', name='v')]) for name in ('A', 'B')]
            for item in tables:
                db.execute('CREATE TABLE '+item['name']+'(_dh_row_id INTEGER PRIMARY KEY, v)')
            journal = sql_capture.Journal(db, tables)
            db.execute('BEGIN')
            journal.start()
            values = [None, 1, 1.0, '1', b'\x00\xff', '\0é']
            for index, value in enumerate(values):
                db.execute('INSERT INTO '+('A' if index % 2 else 'B')+'(v) VALUES(?)', (value,))
            events = list(journal.events())
            self.assertEqual([event[0] for event in events], list(range(1, 7)))
            captured = [event[3][1] for event in events]
            self.assertEqual(captured, values)
            self.assertEqual(list(map(type, captured)), list(map(type, values)))
            for item in tables:
                db.execute('UPDATE '+item['name']+' SET v=v')
            self.assertEqual(journal.budget()[0], 12)
            for _, _, before, after in list(journal.events())[6:]:
                self.assertEqual(before, after)
                self.assertEqual(tuple(map(type, before)), tuple(map(type, after)))
            db.execute('ROLLBACK')
            self.assertEqual(list(journal.events()), [])

    def test_trigger_byte_charge_and_hard_boundary(self):
        with closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
            db.execute('CREATE TABLE A(_dh_row_id INTEGER PRIMARY KEY, v)')
            tables = [dict(id='A', name='A', columns=[dict(id='v', name='v')])]
            # 128 overhead + one byte identity + four UTF-8 bytes payload.
            journal = sql_capture.Journal(db, tables, max_bytes=133)
            journal.start()
            db.execute("INSERT INTO A(v) VALUES('éé')")
            self.assertEqual(journal.budget(), (1, 133))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO A(v) VALUES('x')")
            self.assertEqual(journal.budget(), (1, 133))
            self.assertEqual(db.execute('SELECT count(*) FROM A').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
