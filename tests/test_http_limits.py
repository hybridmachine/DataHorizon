# SPDX-License-Identifier: GPL-3.0-only
"""Real-socket admission, slow-input and operation-outcome regression checks."""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from datahorizon.client import APIError, Client, UnknownOutcome
from datahorizon.service import Service


@contextmanager
def running(**limits):
    with Service(**limits) as server:
        worker=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01},daemon=True)
        worker.start()
        try:
            yield server,Client(f'http://127.0.0.1:{server.server_port}',server.token)
        finally:
            server.shutdown(); worker.join(timeout=2)


def response(peer):
    peer.settimeout(2)
    chunks=[]
    try:
        while chunk:=peer.recv(8192): chunks.append(chunk)
    except (ConnectionResetError,ConnectionAbortedError):
        pass  # Some platforms reset when closing with unread peer bytes.
    return b''.join(chunks)


def wait_for_capacity(server):
    # Reading a complete HTTP response can precede the handler's bounded socket
    # teardown. Synchronize the fixture before expecting another admission;
    # SERVICE_BUSY remains valid while its single request slot is occupied.
    if not server._request_slots.acquire(timeout=2):
        raise AssertionError('Request capacity was not released after response')
    server._request_slots.release()


class HttpLimitsTests(unittest.TestCase):
    def test_overload_keeps_pending_id_and_preserves_admitted_commit(self):
        with tempfile.TemporaryDirectory() as temp,running(max_requests=1) as (server,client):
            path=Path(temp)/'capacity.dhwb'
            admitted=client.open(path,create=True); wait_for_capacity(server)
            excess=client.open(path); wait_for_capacity(server)
            entered,released=threading.Event(),threading.Event()
            dispatch=server.dispatch; results=[]
            def gated(method,path,body):
                if path.endswith('/operations'):
                    entered.set()
                    if not released.wait(3): raise RuntimeError('Test admission gate timed out')
                return dispatch(method,path,body)
            def write():
                try: results.append(admitted.set(1,1,'7'))
                except Exception as error: results.append(error)
            with patch.object(server,'dispatch',side_effect=gated):
                writer=threading.Thread(target=write,daemon=True); writer.start()
                try:
                    self.assertTrue(entered.wait(2))
                    with self.assertRaises(APIError) as busy: client.request('/v1/capabilities')
                    self.assertEqual(busy.exception.status,503)
                    self.assertEqual(busy.exception.body['code'],'SERVICE_BUSY')
                    self.assertEqual(busy.exception.body['outcome'],'unknown')
                    self.assertNotIn('operation_id',busy.exception.body)
                    with self.assertRaises(UnknownOutcome) as pending: excess.set(2,1,'wrong')
                    self.assertEqual(excess.pending_operation,pending.exception.operation_id)
                finally:
                    released.set(); writer.join(timeout=3)
            self.assertEqual(len(results),1)
            self.assertIsInstance(results[0],dict,results)
            self.assertEqual(results[0]['outcome'],'committed')
            wait_for_capacity(server)
            self.assertEqual(admitted.outcome(results[0]['operation_id']),results[0])
            wait_for_capacity(server)
            self.assertEqual(admitted.read(r2=2,c2=1)['cells'][0]['value'],7)
            wait_for_capacity(server)
            self.assertEqual(len(admitted.read(r2=2,c2=1)['cells']),1)
            wait_for_capacity(server)
            with self.assertRaises(UnknownOutcome): excess.outcome(pending.exception.operation_id)
            with self.assertRaises(UnknownOutcome): excess.set(2,1,'no automatic retry')

    def test_header_trickle_has_total_deadline_and_releases_capacity(self):
        with running(max_requests=1,read_seconds=.25) as (server,client):
            with socket.create_connection(server.server_address) as peer:
                started=time.monotonic()
                peer.sendall(b'GET /v1/capabilities HTTP/1.0\r\nHost: localhost\r\nX-Trickle: ')
                # More frequent than the timeout: an inactivity-only timer fails.
                for _ in range(20):
                    time.sleep(.04)
                    try: peer.sendall(b'x')
                    except OSError: break
                self.assertEqual(response(peer),b'')
                self.assertLess(time.monotonic()-started,1.5)
            wait_for_capacity(server)
            self.assertEqual(client.request('/v1/capabilities')['api_version'],1)

    def test_body_trickle_never_dispatches_and_can_recover(self):
        with tempfile.TemporaryDirectory() as temp,running(max_requests=1,read_seconds=.3) as (server,client):
            book=client.open(Path(temp)/'body.dhwb',create=True)
            wait_for_capacity(server)
            body=json.dumps({'operation_id':'incomplete','expected_state':book.state,'action':'edit',
                             'cells':[{'row':1,'col':1,'source':'wrong'}]}).encode()
            with socket.create_connection(server.server_address) as peer:
                started=time.monotonic()
                peer.sendall((f'POST {book.base}/operations HTTP/1.0\r\nHost: localhost\r\nAuthorization: Bearer {server.token}\r\nContent-Length: {len(body)}\r\n\r\n').encode())
                stopped=threading.Event()
                def trickle():
                    for byte in body[:20]:
                        if stopped.wait(.04): return
                        try: peer.sendall(bytes([byte]))
                        except OSError: return
                sender=threading.Thread(target=trickle,daemon=True);sender.start()
                try: raw=response(peer)
                finally: stopped.set();sender.join(timeout=2)
                self.assertFalse(sender.is_alive())
                self.assertLess(time.monotonic()-started,1.5)
                self.assertIn(b'408',raw.split(b'\r\n')[0])
                self.assertEqual(json.loads(raw.split(b'\r\n\r\n')[1])['code'],'REQUEST_TIMEOUT')
            wait_for_capacity(server)
            self.assertEqual(book.read(r2=1,c2=1)['cells'],[])
            wait_for_capacity(server)
            self.assertEqual(book.set(1,1,'8')['outcome'],'committed')

    def test_aggregate_headers_are_bounded_and_prefetched_body_is_preserved(self):
        with running(max_header_bytes=256) as (server,client):
            with socket.create_connection(server.server_address) as peer:
                peer.sendall(b'GET /docs HTTP/1.0\r\nHost: localhost\r\n'+b''.join(b'X-Test: '+b'x'*60+b'\r\n' for _ in range(5))+b'\r\n')
                self.assertIn(b'431',response(peer).split(b'\r\n')[0])
            # Headers and JSON fit together in the input buffer. Normal parsing
            # must not discard those prefetched body bytes.
            self.assertEqual(client.request('/v1/import/csv/preview',{'csv':'A,B\n1,2'})['rows'],[['A','B'],['1','2']])

    def test_json_post_keeps_its_four_mib_limit_beside_uploads(self):
        with running() as (server,client):
            self.assertTrue(client.request('/v1/capabilities')['uploads'])
            wait_for_capacity(server)
            with socket.create_connection(server.server_address) as peer:
                peer.sendall((f'POST /v1/import/csv/preview HTTP/1.0\r\nHost: localhost\r\nAuthorization: Bearer {server.token}\r\n'
                              f'Content-Type: application/json\r\nContent-Length: {5*1024*1024}\r\n\r\n').encode()+b'{"csv":"')
                raw=response(peer)
            self.assertIn(b'413',raw.split(b'\r\n')[0])
            self.assertEqual(json.loads(raw.split(b'\r\n\r\n')[1])['code'],'REQUEST_LIMIT')

    def send_headers(self, server, method, path, headers, body=b''):
        with socket.create_connection(server.server_address) as peer:
            content_type='application/json' if method=='POST' else 'application/octet-stream'
            request=(f'{method} {path} HTTP/1.0\r\nHost: localhost\r\n'
                     f'Authorization: Bearer {server.token}\r\nContent-Type: {content_type}\r\n')
            peer.sendall((request+headers+'\r\n').encode()+body)
            peer.settimeout(2)
            with http.client.HTTPResponse(peer) as reply:
                reply.begin()
                return reply.status, reply.getheader('Allow'), json.loads(reply.read())

    def test_decimal_lengths_are_checked_before_reading_or_dispatch(self):
        with running() as (server,client), patch.object(server,'dispatch',wraps=server.dispatch) as dispatch:
            initial=set(server.staging.root.iterdir())
            for method,path in [('POST','/v1/import/csv/preview'),('PUT','/v1/uploads/book')]:
                for label,headers,status in [
                    ('missing','',411),
                    ('multiple','Content-Length: 2\r\nContent-Length: 2\r\n',411),
                    ('chunked','Transfer-Encoding: chunked\r\nContent-Length: 2\r\n',411),
                    ('signed','Content-Length: +2\r\n',411),
                    ('separator','Content-Length: 1_0\r\n',411),
                    ('zero','Content-Length: 0\r\n',413),
                    ('huge','Content-Length: '+'9'*5000+'\r\n',413),
                ]:
                    with self.subTest(method=method,label=label):
                        got,_,error=self.send_headers(server,method,path,headers)
                        self.assertEqual((got,error['code'],error['outcome']),
                                         (status,'REQUEST_LIMIT' if status==413 else 'LENGTH_REQUIRED','rejected'))
            dispatch.assert_not_called()
            self.assertEqual(set(server.staging.root.iterdir()),initial)
            spec=client.request('/openapi.json')
            for methods in spec['paths'].values():
                for method,operation in methods.items():
                    if method in ('put','post'):
                        for status in ('411','413'):
                            self.assertEqual(operation['responses'][status]['content']['application/json']['schema']['$ref'],
                                             '#/components/schemas/Error')

    def test_large_leading_zero_prefix_counts_only_significant_digits(self):
        with running() as (server,_):
            for method,path,body in [('POST','/v1/import/csv/preview',b'{"csv":"x"}'),('PUT','/v1/uploads/book',b'abc')]:
                with self.subTest(method=method):
                    headers='Content-Length: '+'0'*5000+str(len(body))+'\r\n'
                    status,_,result=self.send_headers(server,method,path,headers,body)
                    self.assertEqual(status,200,result)
                    if method=='PUT': self.assertEqual(result['bytes'],3)
                    else: self.assertEqual(result['rows'],[['x']])

    def test_transfer_methods_advertise_the_allowed_verb_without_reading(self):
        with running() as (server,_):
            initial=set(server.staging.root.iterdir())
            for resource,allowed in [('uploads','PUT'),('exports','GET')]:
                for suffix,verb in [('',allowed),('/release','POST')]:
                    path='/v1/'+resource+'/book'+suffix
                    for method in ('GET','PUT','POST'):
                        if method==verb: continue
                        with self.subTest(path=path,method=method):
                            status,allow,error=self.send_headers(server,method,path,'Content-Length: 10\r\n')
                            self.assertEqual((status,allow,error['code'],error['outcome']),
                                             (405,verb,'METHOD_NOT_ALLOWED','rejected'))
            self.assertEqual(set(server.staging.root.iterdir()),initial)

    def test_thread_start_failure_returns_slot(self):
        with Service(max_requests=1) as server:
            with patch('threading.Thread.start',side_effect=RuntimeError('Cannot start handler')):
                with self.assertRaises(RuntimeError): server.process_request(None,None)
            self.assertTrue(server._request_slots.acquire(blocking=False))
            server._request_slots.release()

    def test_invalid_limits_fail_before_binding(self):
        for kwargs in ({'max_requests':0},{'max_requests':True},{'read_seconds':float('nan')},
                       {'read_seconds':float('inf')},{'read_seconds':0},{'max_header_bytes':0}):
            with self.subTest(kwargs=kwargs),self.assertRaises(ValueError): Service(**kwargs)
