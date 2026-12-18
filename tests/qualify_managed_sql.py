# SPDX-License-Identifier: GPL-3.0-only
"""Qualify managed SQL over real HTTP/LocalService and an on-disk 300,000-row table.

Run with PYTHONPATH=service python tests/qualify_managed_sql.py --output PATH.
Exit 0 means HTTP correctness, cancellation and service RSS gates passed. Exit 1
means failure; exit 2 means localhost binding was denied. In that last case an
explicitly labelled in-process fallback is measured, never an HTTP qualification.
OS caches are uncontrolled. Small-update timings include SDK/HTTP/receipt handling;
fixture creation, independent SQLite verification and Undo/Redo are excluded.
"""
from contextlib import closing, nullcontext
from datetime import datetime, timezone
import argparse
import hashlib
import json
import math
from pathlib import Path
import platform
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from datahorizon import sql_mutations
from datahorizon.client import APIError
from datahorizon.engine import EngineError, Workbook
from qualify_large_interchange import MeasuredService

ROOT = Path(__file__).resolve().parents[1]
ROWS = 300_000
RSS_TARGET_MIB = 256
CANCEL_TARGET_SECONDS = 3.0
PARAMETERS = [dict(name='key', type='integer', nullable=False),
              dict(name='delta', type='integer', nullable=False)]
SMALL_SQL = 'UPDATE Records SET a=a+:delta WHERE lookup=:key'
SLOW_SQL = (
    'WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<100000000) '
    'UPDATE Records SET a=CASE WHEN lookup=1 THEN a+1 ELSE (SELECT sum(x) FROM n) END '
    'WHERE lookup<=2'
)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def timed(call):
    start = time.perf_counter()
    result = call()
    return result, round((time.perf_counter() - start) * 1000, 3)


def seed(path):
    """Register schema/index through the engine, close, bulk seed and reopen later."""
    with closing(Workbook(path, create=True)) as book:
        def apply(action, **args):
            return book.mutate(dict(action=action, operation_id=uuid.uuid4().hex,
                                    expected_state=book.state(), **args))
        created = apply('table_create', name='Records', columns=[
            dict(name=name, type='integer', required=True) for name in ('lookup', 'a', 'b', 'c', 'd')])
        lookup = created['table']['columns'][0]['id']
        apply('index_create', table='Records', name='lookup_idx',
              columns=[dict(column=lookup, direction='asc')], unique=True)
    with closing(sqlite3.connect(path)) as db:
        db.executemany('INSERT INTO Records(lookup,a,b,c,d) VALUES(?,0,0,0,0)',
                       ((i,) for i in range(1, ROWS + 1)))
        db.commit()
        count = db.execute('SELECT count(*) FROM Records').fetchone()[0]
        plan = [list(row) for row in db.execute(
            'EXPLAIN QUERY PLAN SELECT a FROM Records WHERE lookup=?', (ROWS,))]
        check(count == ROWS, 'Fixture row count differs')
        check(any('INDEX' in row[3] for row in plan), 'Lookup is not indexed')
    return dict(rows=count, file_size_bytes=path.stat().st_size, lookup_plan=plan,
                setup='Registered engine schema/index, closed, direct SQLite bulk seed, reopened')


def rows_at(path, low, high):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT lookup,a,b,c,d FROM Records WHERE lookup BETWEEN ? AND ? '
                          'ORDER BY lookup', (low, high)).fetchall()


def data_digest(path):
    digest = hashlib.sha256()
    with closing(sqlite3.connect(path)) as db:
        for row in db.execute('SELECT _dh_row_id,lookup,a,b,c,d FROM Records ORDER BY _dh_row_id'):
            digest.update((json.dumps(row, separators=(',', ':')) + '\n').encode())
    return digest.hexdigest()


class EngineOnlyClient:
    """Fallback adapter; explicitly bypasses HTTP and never supplies service RSS."""
    def __init__(self, path):
        self.book = Workbook(path)

    @property
    def state(self):
        return self.book.state()

    def apply(self, action, **args):
        return self.book.mutate(dict(action=action, operation_id=uuid.uuid4().hex,
                                     expected_state=self.state, **args))

    def sql_execute(self, sql, **args):
        return self.apply('sql_execute', sql=sql, **args)

    def sql_preview(self, sql, **args):
        return sql_mutations.preview(self.book, dict(sql=sql, expected_state=self.state, **args))

    def refresh(self):
        self.book.refresh()
        return self.state

    def close(self):
        self.book.close()


def cancel_http(book):
    operation, done, result = uuid.uuid4().hex, threading.Event(), {}
    def execute():
        try:
            result['receipt'] = book.sql_execute(SLOW_SQL, operation_id=operation)
        except APIError as error:
            result['receipt'] = error.body
        except Exception as error:
            result['unexpected'] = repr(error)
        finally:
            result['finished'] = time.perf_counter()
            done.set()
    worker = threading.Thread(target=execute, daemon=True)
    started = time.perf_counter()
    worker.start()
    try:
        check(not done.wait(0.15), 'Expensive SQL completed before cancellation was requested')
        requested = time.perf_counter()
        response = book.cancel_operation(operation, request_timeout=3)
        check(response['cancel_requested'], 'Service did not find an active operation to cancel')
        check(done.wait(CANCEL_TARGET_SECONDS), 'Cancellation did not complete within 3 seconds')
        check('unexpected' not in result, result.get('unexpected'))
        receipt = result['receipt']
        durable = book.client.request(book.base + '/operations/' + operation)
        check(durable['code'] == 'CANCELLED' and durable['outcome'] == 'rolled_back', durable)
        return dict(receipt=receipt, latency_ms=round((result['finished'] - requested) * 1000, 3),
                    total_ms=round((result['finished'] - started) * 1000, 3),
                    signal='REST cancel endpoint sets the active engine cancel_event',
                    durable_receipt_verified=True)
    finally:
        # Even a failed gate must not close a workbook with a writer still active.
        worker.join(timeout=6)


def cancel_engine(client):
    book, event, entered, timers, signal = client.book, threading.Event(), threading.Event(), [], {}
    def cancel():
        signal['time'] = time.perf_counter()
        event.set()
    def trace(statement):
        if statement == SLOW_SQL and not entered.is_set():
            entered.set()
            timer = threading.Timer(0.15, cancel)
            timers.append(timer)
            timer.start()
    book.db.set_trace_callback(trace)
    started = time.perf_counter()
    try:
        try:
            receipt = book.mutate(dict(action='sql_execute', sql=SLOW_SQL,
                                       operation_id=uuid.uuid4().hex, expected_state=book.state()),
                                  cancel_event=event)
        except EngineError as error:
            receipt = error.body
        finished = time.perf_counter()
        check(entered.is_set() and event.is_set(), 'Cancellation did not interrupt an executing statement')
        durable = book.operation(receipt['operation_id'])
        check(durable['code'] == 'CANCELLED' and durable['outcome'] == 'rolled_back', durable)
        return dict(receipt=receipt, latency_ms=round((finished - signal['time']) * 1000, 3),
                    total_ms=round((finished - started) * 1000, 3),
                    signal='threading.Event after SQLite trace confirms DML entry; no HTTP',
                    durable_receipt_verified=True)
    finally:
        book.db.set_trace_callback(None)
        for timer in timers:
            timer.cancel()
            timer.join()


def workloads(book, path, result, measure=lambda name: nullcontext()):
    samples = []
    with measure('20_parameterized_updates'):
        for i in range(20):
            receipt, ms = timed(lambda i=i: book.sql_execute(
                SMALL_SQL, parameters=PARAMETERS, values=dict(key=ROWS-i, delta=i+1)))
            samples.append(ms)
            check(receipt['outcome'] == 'committed', receipt)
            check(receipt['sql_summary']['updated'] == 1 and receipt['sql_summary']['net_rows'] == 1, receipt)
    expected = [(key, ROWS-key+1, 0, 0, 0) for key in range(ROWS-19, ROWS+1)]
    check(rows_at(path, ROWS-19, ROWS) == expected, 'Small update values differ')
    book.apply('undo')
    check(rows_at(path, ROWS-19, ROWS) == [(ROWS-19, 0, 0, 0, 0)] + expected[1:], 'Single Undo differs')
    book.apply('redo')
    check(rows_at(path, ROWS-19, ROWS) == expected, 'Single Redo differs')
    result['small_updates'] = dict(verdict='pass', samples_ms=samples, count=20,
                                 p50_ms=statistics.median(samples),
                                 p95_ms=sorted(samples)[math.ceil(.95 * len(samples))-1],
                                 max_ms=max(samples), percentile_method='nearest rank (p95)',
                                 exact_values=True, single_undo_redo=True)

    with measure('bulk_10000_scalar_fields'):
        receipt, ms = timed(lambda: book.sql_execute(
            'UPDATE Records SET a=a+1,b=b+2,c=c+3,d=d+4 WHERE lookup<=2500'))
    check(receipt['sql_summary']['updated'] == 2500 and receipt['sql_summary']['net_rows'] == 2500
          and receipt['sql_summary']['raw_events'] == 2500, receipt)
    check(rows_at(path, 1, 2501) == [(key, 1, 2, 3, 4) for key in range(1, 2501)]
          + [(2501, 0, 0, 0, 0)], 'Bulk values or untouched boundary differ')
    result['bulk_update'] = dict(verdict='pass', duration_ms=ms, rows=2500, scalar_fields=10000,
                                summary=receipt['sql_summary'], exact_values=True)

    preview_sql = 'UPDATE Records SET b=b+:delta WHERE lookup BETWEEN 10001 AND 11000'
    params = [dict(name='delta', type='integer', nullable=False)]
    values = dict(delta=7)
    state = book.state
    with measure('preview_1000_rows'):
        preview, preview_ms = timed(lambda: book.sql_preview(preview_sql, parameters=params, values=values))
    repeated = book.sql_preview(preview_sql, parameters=params, values=values)
    check(preview['can_apply'] and not preview['hooks_executed'], preview)
    check(preview['state'] == state and book.state == state, 'Preview advanced state')
    book.refresh()
    check(book.state == state, 'Preview changed the server state')
    check(preview['summary']['updated'] == 1000, preview)
    check(preview['review_digest'] == repeated['review_digest'], 'Identical reviews have different digests')
    check(rows_at(path, 10001, 11000) == [(key, 0, 0, 0, 0) for key in range(10001, 11001)],
          'Preview did not roll back')
    with measure('reviewed_execute_1000_rows'):
        receipt, execute_ms = timed(lambda: book.sql_execute(
            preview_sql, parameters=params, values=values, review_digest=preview['review_digest']))
    check(receipt['sql_summary'] == preview['summary'], 'Preview/execute summary mismatch')
    check(rows_at(path, 10001, 11000) == [(key, 0, 7, 0, 0) for key in range(10001, 11001)],
          'Reviewed execution values differ')
    result['reviewed_batch'] = dict(verdict='pass', rows=1000, preview_ms=preview_ms,
                                    execute_ms=execute_ms, digest=preview['review_digest'],
                                    repeated_digest_match=True, execute_digest_accepted=True,
                                    preview_rolled_back=True, exact_values=True)

    before, state = data_digest(path), book.state
    with measure('cooperative_cancellation'):
        cancelled = cancel_engine(book) if isinstance(book, EngineOnlyClient) else cancel_http(book)
    receipt = cancelled.pop('receipt')
    check(receipt['code'] == 'CANCELLED' and receipt['outcome'] == 'rolled_back', receipt)
    check(0 <= cancelled['latency_ms'] < CANCEL_TARGET_SECONDS * 1000, cancelled)
    check(data_digest(path) == before, 'Cancellation changed stored data')
    book.refresh()
    check(book.state == state, 'Cancellation advanced state')
    recovery, recovery_ms = timed(lambda: book.sql_execute('UPDATE Records SET d=9 WHERE lookup=30000'))
    check(recovery['outcome'] == 'committed', recovery)
    check(rows_at(path, 30000, 30000) == [(30000, 0, 0, 0, 9)], 'Same-handle recovery failed')
    result['cancellation'] = dict(verdict='pass', **cancelled, code=receipt['code'],
                                  outcome=receipt['outcome'], target_ms=3000,
                                  full_data_digest_unchanged=True, state_unchanged=True,
                                  same_handle_recovery=True, recovery_ms=recovery_ms)
    with closing(sqlite3.connect(path)) as db:
        count = 0
        for key, a, b, c, d in db.execute('SELECT lookup,a,b,c,d FROM Records ORDER BY lookup'):
            count += 1
            expected = (1, 2, 3, 4) if key <= 2500 else (0, 0, 0, 0)
            if 10001 <= key <= 11000:
                expected = (0, 7, 0, 0)
            if key == 30000:
                expected = (0, 0, 0, 9)
            if key > ROWS-20:
                expected = (ROWS-key+1, 0, 0, 0)
            check(key == count and (a, b, c, d) == expected, f'Final data mismatch at {key}')
        check(count == ROWS, 'Final record count differs')
        check(db.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'Integrity check failed')
        check(not db.execute('PRAGMA foreign_key_check').fetchall(), 'Foreign key check failed')
        check(not db.execute("SELECT name FROM sqlite_master WHERE name GLOB '_dh_cap_*'").fetchall(),
              'Capture objects leaked into main schema')
    result['final_verification'] = dict(verdict='pass', exact_rows_checked=count, integrity_check='ok',
                                        main_capture_objects=0, file_size_bytes=path.stat().st_size)


def run_http(work, result):
    path = work / 'http.dhwb'
    result['dataset'] = seed(path)
    svc = MeasuredService(work / 'service', 'managed_sql')
    try:
        with svc.measure('open_300000_rows'):
            book = svc.client.open(path)
        with closing(book):
            workloads(book, path, result, svc.measure)
    finally:
        peak = svc.stop()
        sampled = max((phase['peak_rss_bytes'] for phase in svc.phases), default=0)
        effective = max(peak or 0, sampled)
        result['phases'] = svc.phases
        result['service_memory'] = dict(peak_rss_mib=effective / 1024**2 if effective else None,
                                        ru_maxrss_bytes=peak, sampled_peak_bytes=sampled,
                                        target_mib=RSS_TARGET_MIB,
                                        method='LocalService child sampled every 50 ms plus wait4 ru_maxrss; driver excluded',
                                        verdict='pass' if 0 < effective <= RSS_TARGET_MIB * 1024**2 else 'fail')
    check(result['service_memory']['verdict'] == 'pass', result['service_memory'])
    result['verdict'] = 'pass'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    result = dict(schema_version=1, generated_at=datetime.now(timezone.utc).isoformat(),
                  host=dict(platform=platform.platform(), machine=platform.machine(),
                            python=platform.python_version(), executable=sys.executable,
                            sqlite=sqlite3.sqlite_version),
                  git_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                  driver_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  transport='real HTTP via LocalService; disk SQLite', verdict='fail',
                  limitations=['Single host; OS filesystem caches uncontrolled; no cross-platform release claim'])
    exit_code = 1
    try:
        with tempfile.TemporaryDirectory(prefix='managed-sql-qualification-') as temp:
            work = Path(temp)
            try:
                with socket.socket() as probe:
                    probe.bind(('127.0.0.1', 0))
            except PermissionError as error:
                result.update(verdict='blocked', blocker=f'Localhost bind denied: {error}')
                fallback = result['in_process_fallback'] = dict(transport='Workbook only; no HTTP', verdict='fail')
                path = work / 'fallback.dhwb'
                fallback['dataset'] = seed(path)
                try:
                    with closing(EngineOnlyClient(path)) as book:
                        workloads(book, path, fallback)
                    fallback['verdict'] = 'pass'
                except Exception as failure:
                    fallback['error'] = dict(type=type(failure).__name__, message=str(failure))
                result['service_memory'] = dict(verdict='not_measured', peak_rss_mib=None, target_mib=RSS_TARGET_MIB)
                exit_code = 2 if fallback['verdict'] == 'pass' else 1
            else:
                run_http(work, result)
                exit_code = 0
    except Exception as error:
        result['error'] = dict(type=type(error).__name__, message=str(error))
        result['verdict'] = 'fail'
    data = json.dumps(result, indent=2, allow_nan=False) + '\n'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(data, encoding='utf-8')
    print(data, end='')
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
