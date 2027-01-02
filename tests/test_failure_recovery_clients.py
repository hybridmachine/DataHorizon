# SPDX-License-Identifier: GPL-3.0-only
"""Real filesystem/process failures through managed clients and native checkpoints."""
from contextlib import closing, contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import datahorizon
from datahorizon.client import APIError, Client, IntegrityError, LocalService, SnapshotOutcomeUnknown, UnknownOutcome
from datahorizon.engine import EngineError,Workbook,check_integrity

COUNTER='''def on_change(ctx,changes):
    for change in changes:
        if (change['row'],change['col'])==(1,1):
            sheet=change['sheet']
            ctx.set(sheet,1,2,str((ctx.value(sheet,1,2) or 0)+1))
'''


def seed_v17(book):
    """A1 is editable, B1 counts managed changes, C1 depends on A1 and D1:D2 forces v17."""
    seed = book.apply("edit", operation_id="seed", cells=[
        dict(row=1, col=1, source="7"), dict(row=1, col=3, source="=A1*2")])
    array = book.set_fixed_array(1, 4, 2, 4, "=SEQUENCE(2)", operation_id="upgrade")
    if not book.wait_for_calculation(timeout=5)["completed"] or book.refresh()["format_version"] != 17:
        raise AssertionError("Expected a calculated v17 workbook")
    return seed, array


CRASH_SERVICE='''import json,os,sqlite3,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
if __name__=='__main__':
    from datahorizon.service import Service

    # Force a real in-progress SQLite backup to stop before its last page.
    class Connection(sqlite3.Connection):
        def backup(self,target,**kwargs):
            def interrupt(status,remaining,total):
                if 0 < remaining < total:
                    os._exit(73)
            super().backup(target,pages=1,progress=interrupt)

    class CrashService(Service):
        def dispatch(self,method,path,body):
            if method=='POST' and path.endswith('/operations') and body.get('operation_id')=='crash-before':
                book=self.workbooks[path.split('/')[3]]
                book.db.execute('PRAGMA cache_size=1');book.db.execute('PRAGMA cache_spill=ON')
                put=book.put
                def crash(*args):put(*args);os._exit(72)
                book.put=crash
            if method=='POST' and path.endswith('/operations') and body.get('operation_id')=='crash-after':
                # Hold the reentrant lock until exit so the worker cannot consume invalidations.
                with self.workbooks[path.split('/')[3]].lock:
                    super().dispatch(method,path,body)
                    os._exit(71)
            return super().dispatch(method,path,body)
    from functools import partial
    sqlite3.connect=partial(sqlite3.connect,factory=Connection)
    server=CrashService(handler=Path(sys.argv[2]),staging_root=Path(sys.argv[2]).parent/'staging')
    print(json.dumps(dict(url='http://127.0.0.1:'+str(server.server_port),token=server.token)),flush=True)
    try:server.serve_forever()
    finally:server.server_close()
'''


@contextmanager
def crash_service(hook):
    script = hook.with_name('crash-service.py')
    script.write_text(CRASH_SERVICE)
    # Use the imported service even when the fixture runs against a relocated app.
    service = Path(datahorizon.__file__).resolve().parents[1]
    with tempfile.TemporaryFile(mode='w+t') as diagnostics:
        child = subprocess.Popen([sys.executable, '-I', '-B', str(script), str(service), str(hook)],
                                 stdout=subprocess.PIPE, stderr=diagnostics, text=True)
        startup = queue.Queue()
        reader = threading.Thread(target=lambda: startup.put(child.stdout.readline()), daemon=True)
        reader.start()
        try:
            line = startup.get(timeout=10)
            if not line:
                diagnostics.seek(0)
                raise RuntimeError(diagnostics.read())
            info = json.loads(line)
            yield Client(info['url'], info['token']), child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            reader.join(timeout=1)
            child.stdout.close()


class FailureRecoveryClientTests(unittest.TestCase):
    def fixture(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        hook = root / "counter.py"
        hook.write_text(COUNTER)
        return root / "book.dhwb", hook

    def test_interrupted_snapshot_then_restore_to_a_new_path(self):
        path, hook = self.fixture()
        partial, backup, restored = (path.with_name(name) for name in ("partial", "backup", "restored"))
        with crash_service(hook) as (client, child):
            book = client.open(path, create=True)
            receipts = seed_v17(book)
            source = path.read_bytes()
            with self.assertRaises(SnapshotOutcomeUnknown) as error:
                book.snapshot(partial)
            self.assertEqual(error.exception.body["destination"], str(partial))
            self.assertTrue(error.exception.body["destination_requires_inspection"])
            self.assertEqual(child.wait(timeout=5), 73)
        self.assertEqual(path.read_bytes(), source)
        incomplete = partial.read_bytes()
        with LocalService(hook) as client:
            with self.assertRaises(APIError):
                client.inspect_native(partial)
            self.assertEqual(partial.read_bytes(), incomplete)
            with client.open(path) as book:
                self.check_book(book, 7, 1, receipts)
                self.assertEqual(book.snapshot(backup), {"outcome": "committed", "path": str(backup)})
                book.set(1, 1, "11")
                self.check_book(book, 11, 2, receipts)
            self.assertEqual(client.inspect_native(backup)["sqlite_integrity"], "ok")
            with client.open(backup, readonly=True) as saved:
                self.assertEqual(saved.snapshot(restored)["outcome"], "committed")
        with LocalService(hook) as client, client.open(restored) as book:
            self.check_book(book, 7, 1, receipts)

    def test_locked_writer_leaves_the_id_unresolved(self):
        path, hook = self.fixture()
        with LocalService(hook) as client:
            book = client.open(path, create=True)
            receipts = seed_v17(book)
            with closing(sqlite3.connect(path)) as db:
                db.execute("BEGIN IMMEDIATE")
                with self.assertRaises(UnknownOutcome) as error:
                    book.apply("edit", operation_id="locked", cells=[dict(row=1, col=1, source="9")])
                self.assertIn("locked", str(error.exception))
                self.assertEqual(error.exception.operation_id, "locked")
            with self.assertRaises(UnknownOutcome):
                book.outcome("locked")
            with self.assertRaises(UnknownOutcome):
                book.set(1, 1, "9")
            self.assertEqual(book.pending_operation, "locked")
            self.check_book(book, 7, 1, receipts)
            with self.assertRaises(UnknownOutcome):
                book.close()

    def test_interrupted_transfers_preserve_prior_destination_and_allow_retry(self):
        path, hook = self.fixture()
        target = path.with_suffix(".xlsx")
        target.write_bytes(b"prior export")
        with LocalService(hook) as client, client.open(path, create=True) as book:
            receipts = seed_v17(book)
            original = client._open

            def truncate(request, timeout):
                response = original(request, timeout)
                if "/v1/exports/" in request.full_url and request.get_method() == "GET":
                    read = response.read

                    def prefix(size):
                        chunk = read(16)
                        response.close()
                        return chunk

                    response.read = prefix
                return response

            with patch.object(client, "_open", truncate), self.assertRaises(IntegrityError):
                book.export_spreadsheet_file(target, overwrite=True)
            self.assertEqual(target.read_bytes(), b"prior export")
            self.assertFalse(list(path.parent.glob(".datahorizon-download-*")))
            exported = book.export_spreadsheet_file(target, overwrite=True)
            package = target.read_bytes()
            self.assertEqual(exported["sha256"], hashlib.sha256(package).hexdigest())

            address = urlsplit(client.url)
            with closing(http.client.HTTPConnection(address.hostname, address.port, timeout=5)) as conn:
                conn.request("PUT", "/v1/uploads/short", body=package[:16], headers={
                    "Content-Length": str(len(package)), "Content-Type": "application/octet-stream",
                    "Authorization": "Bearer " + client.token})
                conn.sock.shutdown(socket.SHUT_WR)
                with conn.getresponse() as reply:
                    self.assertEqual((reply.status, json.load(reply)["code"]), (400, "INVALID_UPLOAD"))
            upload = client.upload(target, upload_id="short")
            self.assertEqual(upload["sha256"], exported["sha256"])
            client.release_upload("short", sha256=upload["sha256"])
            self.check_book(book, 7, 1, receipts)

    def test_worker_exit_during_upgrade_and_after_transactional_counter(self):
        path, hook = self.fixture()
        hook.write_text(COUNTER + """
        if change['col'] == 5 or (change['col'] == 1 and ctx.value(change['sheet'], 1, 1) == 13):
            import os
            os._exit(13)
""")
        with LocalService(hook) as client, client.open(path, create=True) as book:
            self.assertEqual(book.info["format_version"], 9)
            with self.assertRaises(APIError) as failed:
                book.set_fixed_array(1, 5, 2, 5, "=SEQUENCE(2)", operation_id="failed-upgrade")
            migration = failed.exception.body
            self.assertEqual((migration["code"], migration["outcome"]), ("HOOK_FAILED", "rolled_back"))
            self.assertIn("handler ended unexpectedly", migration["message"])
            self.assertEqual(book.refresh()["format_version"], 9)
            self.assertNotIn("fixed_arrays", book.read())
            receipts = seed_v17(book)
            request = dict(operation_id="worker-exit", expected_state=book.state,
                           cells=[dict(row=1, col=1, source="13")])
            with self.assertRaises(APIError) as failed:
                book.apply("edit", **request)
            rollback = failed.exception.body
            self.assertEqual((rollback["code"], rollback["outcome"]), ("HOOK_FAILED", "rolled_back"))
            self.assertIn("handler ended unexpectedly", rollback["message"])
            receipts += (migration, rollback)
            self.check_book(book, 7, 1, receipts)
        with LocalService(hook) as client, client.open(path) as book:
            with self.assertRaises(APIError) as replay:
                book.apply("edit", **request)
            self.assertEqual(replay.exception.body, rollback)
            self.check_book(book, 7, 1, receipts)
            book.set(1, 1, "9")
            self.check_book(book, 9, 2, receipts)

    def test_external_conflict_refresh_and_restart_do_not_replay_changes(self):
        path, hook = self.fixture()

        def external(value):
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("UPDATE cells SET source=? WHERE row=1 AND col=1", (value,)).rowcount, 1)

        with LocalService(hook) as client, client.open(path, create=True) as book:
            receipts = seed_v17(book)
            external("11")
            with self.assertRaises(APIError) as stale:
                book.apply("edit", operation_id="conflict", cells=[dict(row=1, col=1, source="9")])
            conflict = stale.exception.body
            self.assertEqual((conflict["code"], conflict["outcome"]), ("STALE_STATE", "rolled_back"))
            receipts += (conflict,)
            self.check_book(book, 11, 1, receipts)
            external("12")
            self.check_book(book, 12, 1, receipts)
        external("13")
        with LocalService(hook) as client, client.open(path) as book:
            self.check_book(book, 13, 1, receipts)
            book.set(1, 1, "14")
            self.check_book(book, 14, 2, receipts)

    def test_native_open_and_snapshot_validation_observe_cancellation_without_publishing_success(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'source.dhwb'
            with closing(Workbook(path,create=True)) as book:
                book.mutate(dict(action='edit',operation_id='seed',expected_state=book.state(),cells=[dict(row=1,col=1,source='7')]))
            original=path.read_bytes();cancel=threading.Event();cancel.set()
            with self.assertRaises(EngineError) as failure:Workbook(path,readonly=True,cancel_event=cancel)
            self.assertEqual(failure.exception.body['code'],'CANCELLED');self.assertEqual(path.read_bytes(),original)
            cancel.clear();connect=sqlite3.connect;connections=[]
            def cancelling(*args,**kwargs):
                db=connect(*args,**kwargs);connections.append(db)
                db.set_trace_callback(lambda sql:cancel.set() if sql.startswith('PRAGMA quick_check') else None)
                return db
            with patch('datahorizon.engine.sqlite3.connect',side_effect=cancelling):
                with self.assertRaises(EngineError) as failure:Workbook(path,readonly=True,cancel_event=cancel)
            self.assertEqual(failure.exception.body['code'],'CANCELLED')
            with self.assertRaises(sqlite3.ProgrammingError):connections[0].execute('SELECT 1')
            cancel.clear()
            with closing(Workbook(path,readonly=True,cancel_event=cancel)) as book:
                cancel.set()
                with self.assertRaises(EngineError) as failure:book.read('Sheet1',{})
                self.assertEqual(failure.exception.body['code'],'CANCELLED');self.assertFalse(book.db.in_transaction)
                cancel.clear();self.assertEqual(book.read('Sheet1',{})['cells'][0]['value'],7)
            with closing(Workbook(path)) as book:
                before_snapshot=path.read_bytes()
                validate=book.validate
                def cancelled(*args,**kwargs):validate(*args,**kwargs);cancel.set()
                target=Path(temp)/'copy.dhwb'
                with patch.object(book,'validate',side_effect=cancelled):
                    with self.assertRaises(EngineError) as failure:book.snapshot(target,cancel_event=cancel)
                self.assertEqual(failure.exception.body['code'],'CANCELLED');self.assertTrue(target.exists())
            self.assertEqual(path.read_bytes(),before_snapshot)
            with closing(Workbook(target,readonly=True)) as copied:self.assertEqual(copied.read('Sheet1',{})['cells'][0]['value'],7)

    def test_calculation_cancel_during_open_skips_remaining_integrity_work(self):
        with tempfile.TemporaryDirectory() as temp,closing(Workbook(Path(temp)/'source.dhwb',create=True)) as book:
            entered,resume=threading.Event(),threading.Event();validate=Workbook.validate
            def blocked(target,*args,**kwargs):
                if target.readonly:entered.set();resume.wait(3)
                return validate(target,*args,**kwargs)
            jobs=book.calculation_jobs()
            with patch.object(Workbook,'validate',blocked),patch('datahorizon.engine.check_integrity',wraps=check_integrity) as integrity:
                job=jobs.start(dict(job_id='cancel-opening',expected_state=book.state()))
                self.assertTrue(entered.wait(2));jobs.access(job['job_id'],'cancel');resume.set()
                deadline=time.monotonic()+4
                while job['status']=='running' and time.monotonic()<deadline:time.sleep(.01);job=jobs.access(job['job_id'])
                self.assertEqual(job['status'],'cancelled');self.assertNotIn('result',job);self.assertEqual(integrity.call_count,0)

    @unittest.skipUnless(os.name=='posix' and os.geteuid()!=0,'Requires real unprivileged POSIX permission enforcement')
    def test_actual_directory_permission_loss_keeps_unknown_id_and_transactional_hook_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);directory=root/'native';directory.mkdir();path=directory/'book.dhwb';hook=root/'counter.py';hook.write_text(COUNTER)
            owner=LocalService(hook)
            try:
                book=owner.client.open(path,create=True);seed_v17(book);original=path.read_bytes();directory.chmod(0o500)
                try:
                    with self.assertRaises(UnknownOutcome):book.apply('edit',operation_id='permission-loss',cells=[dict(row=1,col=1,source='9')])
                finally:directory.chmod(0o700)
                self.assertEqual(book.pending_operation,'permission-loss');self.assertEqual(path.read_bytes(),original)
                self.assertEqual([cell['value'] for cell in book.read(c2=2)['cells']],[7,1])
                with self.assertRaises(UnknownOutcome):book.outcome('permission-loss')
                with self.assertRaises(UnknownOutcome):book.set(1,1,'unreviewed retry')
                self.assertEqual(book.pending_operation,'permission-loss')
            finally:directory.chmod(0o700);owner.close()

    @unittest.skipUnless(os.name=='posix' and os.geteuid()!=0,'Requires real unprivileged POSIX permission enforcement')
    def test_actual_sidecar_permission_loss_preserves_stage_and_allows_explicit_reviewed_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);path=root/'book.dhwb';hook=root/'counter.py';hook.write_text(COUNTER)
            with LocalService(hook) as client,client.open(path,create=True) as book:
                seed_v17(book);state=book.state;original=path.read_bytes();job=book.create_job(job_id='permission-stage')
                directory=root/('.'+path.name+'.dhjobs');directory.chmod(0o500)
                try:
                    with self.assertRaises(APIError) as failure:book.operation_job(job['job_id'],'append',cells=[dict(row=1,col=1,source='9')])
                    self.assertEqual(failure.exception.body['code'],'STORAGE_ERROR')
                finally:directory.chmod(0o700)
                current=book.operation_job(job['job_id']);self.assertEqual(current['status'],'staging');self.assertEqual(current['total'],0)
                self.assertEqual(book.state,state);self.assertEqual(path.read_bytes(),original)
                book.operation_job(job['job_id'],'append',cells=[dict(row=1,col=1,source='9')]);job=book.operation_job(job['job_id'],'seal')
                job=book.operation_job(job['job_id'],'start',plan_digest=job['plan_digest'],expected_state=book.state)
                deadline=time.monotonic()+4
                while job['status']=='running' and time.monotonic()<deadline:time.sleep(.01);job=book.operation_job(job['job_id'])
                self.assertEqual(job['status'],'completed');self.assertEqual([cell['value'] for cell in book.read(c2=2)['cells']],[9,2])
                book.operation_job(job['job_id'],'release')

    def test_service_process_death_before_and_after_commit_retains_truthful_client_outcomes(self):
        for moment in ('before','after'):
            with self.subTest(moment=moment):
                path, hook = self.fixture()
                with crash_service(hook) as (client, child):
                    book = client.open(path, create=True)
                    receipts = seed_v17(book)
                    before = moment == "before"
                    identifier = "crash-" + moment
                    request = dict(operation_id=identifier, expected_state=book.state,
                                   cells=[dict(row=1, col=1, source="x" * 60000 if before else "9")])
                    with self.assertRaises(UnknownOutcome):
                        book.apply("edit", **request)
                    self.assertEqual(book.pending_operation, identifier)
                    self.assertEqual(child.wait(timeout=5), 72 if before else 71)
                    with self.assertRaises(UnknownOutcome):
                        book.set(1, 1, "must not retry")
                if before:
                    self.assertGreater(Path(str(path) + "-journal").stat().st_size, 512)
                else:
                    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                        self.assertTrue(db.execute("SELECT 1 FROM dh_calc_roots").fetchone())
                        recorded = json.loads(db.execute("SELECT result FROM operations WHERE id=?",
                                                         (identifier,)).fetchone()[0])
                with LocalService(hook) as recovered, recovered.open(path) as reopened:
                    if before:
                        with self.assertRaises(UnknownOutcome):
                            reopened.outcome(identifier)
                        self.check_book(reopened, 7, 1, receipts)
                    else:
                        self.assertEqual((recorded["outcome"], recorded["changed_cells"]), ("committed", 2))
                        self.assertEqual(reopened.outcome(identifier), recorded)
                        self.assertEqual(reopened.apply("edit", **request), recorded)
                        with self.assertRaises(UnknownOutcome) as mismatch:
                            reopened.apply("edit", operation_id=identifier, cells=[dict(row=1, col=1, source="11")])
                        self.assertEqual(mismatch.exception.__cause__.body["code"], "OPERATION_ID_REUSED")
                        self.assertEqual(reopened.outcome(identifier), recorded)
                        self.assertIsNone(reopened.pending_operation)
                        self.check_book(reopened, 9, 2, receipts + (recorded,))

    def check_book(self, book, value, count, receipts):
        self.assertEqual(book.refresh()["format_version"], 17)
        self.assertTrue(book.wait_for_calculation(timeout=5)["completed"])
        self.assertEqual(book.calculation_status()["calculation_status"]["pending_count"], 0)
        grid = book.read(r2=2, c2=4, calculation="cached")
        self.assertEqual(grid["fixed_arrays"], [[1, 4, 2, 4]])
        self.assertEqual({(c["row"], c["col"]): c["value"] for c in grid["cells"]},
                         {(1, 1): value, (1, 2): count, (1, 3): value * 2, (1, 4): 1, (2, 4): 2})
        for receipt in receipts:
            self.assertEqual(book.outcome(receipt["operation_id"]), receipt)
