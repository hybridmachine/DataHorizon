# SPDX-License-Identifier: GPL-3.0-only
"""Explicitly activated trusted hooks, isolated for timeout/crash containment."""

import multiprocessing
import json
import math
import os
import queue
from contextlib import redirect_stderr, redirect_stdout
import runpy
import signal
import time
import threading
import traceback
import ast
from pathlib import Path


class HookFailure(Exception):
    pass


MAX_BROKER_BYTES=1024*1024


def _send(pipe, message):
    payload=json.dumps(message,allow_nan=False,ensure_ascii=False).encode('utf-8')
    if len(payload)>MAX_BROKER_BYTES:
        raise HookFailure("Required Python handler broker message exceeds 1 MiB")
    pipe.send_bytes(payload)


def _receive(pipe):
    message=json.loads(pipe.recv_bytes(MAX_BROKER_BYTES),
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite broker JSON")))
    if not isinstance(message,dict): raise HookFailure("Invalid Python handler broker message")
    return message


def supports_structure(path):
    return supports_event(path,'on_structure')


def supports_event(path,event):
    """Explicit top-level opt-in without executing the trusted module in service."""
    try:
        with Path(path).open('rb') as source:data=source.read(1024*1024+1)
        if len(data)>1024*1024:return False
        return any(isinstance(node,ast.FunctionDef) and node.name==event for node in ast.parse(data).body)
    except (OSError,SyntaxError,ValueError):return False


def prepare_worker():
    """Set up a new worker process before any workbook code or handler runs.

    The token belongs to a service the user connects to, so workbook code must not see it. On POSIX the worker
    leads its own process group, and on Windows it has its own job, so stopping it also stops the programs it
    started. This is not a sandbox.
    """
    os.environ.pop('DATAHORIZON_TOKEN',None)
    if os.name=='posix':os.setsid()
    elif os.name=='nt':
        from . import windows_job
        windows_job.enter()


def _signal_group(pid,number):
    """Signal the group the worker leads. A worker that has not set up its group yet leads none, so nothing is sent."""
    try:os.killpg(pid,number)
    except OSError:pass  # No such group, or on macOS a group whose members have all exited.


def stop_worker(process,*,finished=False):
    """End and reap a worker. Programs it started end with it, unless it finished and reported its result.

    On Windows the worker's own job does that. See report().
    """
    if process.pid is None:return
    # Signal the group before reaping the worker, so its process ID still belongs to it.
    group=os.name=='posix' and not finished
    if group:_signal_group(process.pid,signal.SIGTERM)
    else:process.join(timeout=0.1)
    if process.is_alive():
        process.terminate()
        process.join(timeout=1)
    if group:_signal_group(process.pid,signal.SIGKILL)
    if process.is_alive():
        process.kill()
        process.join()


def why_silent(process,error):
    """Say why no more messages come from a worker: it ended without a result, or it sent something else."""
    if isinstance(error,(EOFError,ConnectionError)):
        process.join(timeout=.5)  # It closes its pipe a moment before it is gone.
        code=process.exitcode
        if code is not None:return 'ended unexpectedly ('+(f'signal {-code}' if code<0 else f'exit code {code}')+')'
    return 'broke its broker protocol: '+(str(error) or type(error).__name__)


def worker_expired():
    """End this worker and its programs, because it outlived its budget or because the service is gone."""
    if os.name=='posix' and os.getpgrp()==os.getpid():os.killpg(os.getpid(),signal.SIGKILL)
    if os.name=='nt':
        from . import windows_job
        windows_job.stop_programs_at_exit(True)
    os._exit(124)


def tell(pipe,message):
    """Send a message of the worker itself. The service reads until the worker is gone, so a closed pipe means that it was
    killed. Nobody else would then stop the worker's programs."""
    try:_send(pipe,message)
    except OSError:worker_expired()


def report(pipe,message):
    """Send the worker's last message. The programs it started may outlive it from now on.

    On POSIX the service decides that when it has the message. On Windows the worker has to, before the service can stop it.
    """
    if os.name=='nt':
        from . import windows_job
        windows_job.stop_programs_at_exit(False)
    tell(pipe,message)


def stop_watchdog(watchdog):
    """Cancel a worker's watchdog and wait for its thread to end.

    cancel() alone wakes the thread while the interpreter may already be shutting down. Crash reports with CPython
    3.13 are consistent with that wake-up ending the worker with SIGSEGV.
    """
    watchdog.cancel()
    watchdog.join()


class BrokerContext:
    def __init__(self,pipe,operation):
        self.pipe,self.operation_id=pipe,operation

    def request(self, method, **arguments):
        _send(self.pipe,{"method": method, **arguments})
        response = _receive(self.pipe)
        if "error" in response:
            raise RuntimeError(response["error"])
        return response.get("result")

    @staticmethod
    def _target(args):
        """One argument is a reference; three are (sheet, row, col)."""
        if len(args)==1:return dict(ref=args[0])
        if len(args)==3:return dict(sheet=args[0],row=args[1],col=args[2])
        raise TypeError("expected a reference or (sheet, row, col)")

    def get(self, *args):
        return self.request("get", **self._target(args))

    def value(self, *args):
        return self.request("value", **self._target(args))

    def values(self, ref):
        return self.request("values", ref=ref)

    def set(self, *args, kind="auto"):
        if len(args)==2:target,source=dict(ref=args[0]),args[1]
        elif len(args)in(4,5):
            # The legacy form also took the kind as a fifth positional argument.
            target,source=self._target(args[:3]),args[3]
            if len(args)==5:kind=args[4]
        else:raise TypeError("expected (reference, source) or (sheet, row, col, source)")
        # Types JSON cannot carry faithfully reach the service as a marker so the
        # rejection is a broker error that aborts the operation.
        if isinstance(source,float) and not math.isfinite(source) or not isinstance(source,(str,int,float)):
            source={"unsupported":type(source).__name__}
        return self.request("set", **target, source=source, kind=kind)

    def table_schema(self,table,phase='current'):return self.request('table_schema',table=table,phase=phase)

    def table_get(self,table,row_id,columns=None):return self.request('table_get',table=table,row_id=row_id,**({'columns':columns} if columns is not None else {}))

    def table_set(self,table,row_id,values):return self.request('table_set',table=table,row_id=row_id,values=values)

    def table_insert(self,table,values):return self.request('table_insert',table=table,values=values)

    def table_delete(self,table,row_id):return self.request('table_delete',table=table,row_id=row_id)

    def sql(self,statement,params=None,*,parameters=None):
        payload=dict(sql=statement)
        if params is not None:payload['params']=params
        if parameters is not None:payload['parameters']=list(parameters)
        return self.request('sql',**payload)


def _worker(pipe, path, changes, operation, event='on_change'):
    prepare_worker()

    class LogTail:
        def __init__(self):
            self.text=""

        def write(self, text):
            self.text=(self.text+text[-8192:])[-8192:]
            return len(text)

        def flush(self):
            pass

    logs=LogTail()
    # Also bound ordinary Python execution if the service is terminated before
    # its parent-side timeout can reap this worker. This is not a sandbox.
    watchdog=threading.Timer(2.5,worker_expired)
    watchdog.daemon=True
    watchdog.start()
    # Workbook print/logging cannot corrupt the parent's startup protocol or
    # block on its stdout pipe. The diagnostic tail is included on failure.
    with redirect_stdout(logs), redirect_stderr(logs):
        try:
            module = runpy.run_path(path)
            module[event](BrokerContext(pipe,operation), changes)
            report(pipe,{"method": "done"})
        except BaseException:
            try:
                report(pipe,{"method": "failed", "error": traceback.format_exc(limit=8)+logs.text})
            except (ValueError,HookFailure):
                pass  # The service still fails the operation, because the worker ends without a result.
        finally:
            try:stop_watchdog(watchdog)
            finally:pipe.close()


def invoke(path, changes, operation, dispatch, deadline, *, event='on_change'):
    # Charge startup to the same invocation budget, not a fresh post-spawn one.
    deadline = min(deadline, time.monotonic() + 2)
    parent=child=process=pump=None
    finished=False
    incoming,replies=queue.Queue(),queue.Queue()

    def broker_io():
        # Pipe frame reads and response writes can block after poll() says a
        # frame is ready. Keep both off the transaction-owning thread so its
        # deadline can still terminate/reap a stuck peer.
        try:
            while True:
                message=_receive(parent)
                method=message.get('method')
                incoming.put(message)
                if method in ('done','failed'): return
                reply=replies.get()
                if reply is None: return
                _send(parent,reply)
        except Exception as error:
            incoming.put(error)

    try:
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        arguments=(child,str(path),changes,operation)
        if event!='on_change':arguments+=(event,)
        process = context.Process(target=_worker, args=arguments, daemon=True)
        process.start()
        child.close()
        pump=threading.Thread(target=broker_io,name='DataHorizonHookBroker',daemon=True)
        pump.start()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HookFailure("Required Python handler timed out; operation rolled back")
            try:
                message=incoming.get(timeout=remaining)
            except queue.Empty as error:
                raise HookFailure("Required Python handler timed out; operation rolled back") from error
            if time.monotonic()>=deadline:
                raise HookFailure("Required Python handler timed out; operation rolled back")
            if isinstance(message,Exception):
                raise HookFailure("Required Python handler "+why_silent(process,message)) from message
            method = message.pop("method",None)
            if method == "done":
                if message: raise HookFailure("Invalid Python handler completion message")
                finished=True
                return
            if method == "failed":
                if set(message)!={'error'} or not isinstance(message['error'],str):
                    raise HookFailure("Invalid Python handler failure message")
                finished=True
                raise HookFailure(message["error"])
            if method not in ('get','value','values','set','table_schema','table_get','table_set','table_insert','table_delete','sql'):
                raise HookFailure("Unknown Python handler broker method")
            try:
                replies.put({"result": dispatch(method, message)})
            except Exception as error:
                # A broker validation error always fails the whole operation, even if
                # workbook code attempts to catch it and continue.
                raise HookFailure(str(error)) from error
    except HookFailure:
        raise
    except Exception as error:
        raise HookFailure("Required Python handler could not start or communicate: "+str(error)) from error
    finally:
        replies.put(None)
        try:
            if child is not None: child.close()
            if process is not None:
                try: stop_worker(process,finished=finished)
                finally: process.close()
        finally:
            started=pump is not None and pump.ident is not None
            if started: pump.join(timeout=1)
            if parent is not None: parent.close()
            # On Windows a worker ended before it took its pipe end leaves that end open in this process, so the
            # pump sees no end of file. Closing the parent end wakes it.
            if started: pump.join(timeout=1)
