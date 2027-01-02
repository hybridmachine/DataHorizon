# SPDX-License-Identifier: GPL-3.0-only
"""Thin Python REST SDK. It never opens a workbook database."""

import hashlib
import json
import math
from http.client import HTTPException
from collections import deque
from contextlib import contextmanager
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from urllib.parse import quote
import uuid

from .csv_types import valid_csv_snapshot
from .native_paths import check_destination, native_path
from .publication import PublishedFileCleanupError, publish, publish_file, staged_file


class APIError(Exception):
    def __init__(self, status, body):
        super().__init__(body.get("message", str(body)))
        self.status, self.body = status, body

    @property
    def validation_errors(self):
        return self.body.get("validation_errors")

    @property
    def violation_count(self):
        return self.body.get("violation_count")


class UnknownOutcome(RuntimeError):
    def __init__(self, operation_id, message="Lost acknowledgement; look up this ID before sending another mutation"):
        super().__init__(message)
        self.operation_id=operation_id
        self.body={"code":"OUTCOME_UNKNOWN","message":message,"outcome":"unknown","operation_id":operation_id}


class SnapshotOutcomeUnknown(RuntimeError):
    """A native file copy has no operation ID to look up after a lost response."""

    def __init__(self, destination):
        super().__init__("Native copy was not acknowledged. Inspect the destination before retrying.")
        self.body = dict(code="SNAPSHOT_OUTCOME_UNKNOWN", message=str(self), outcome="unknown",
                         destination=destination, copy_outcome="unknown", destination_requires_inspection=True)


class CleanupError(RuntimeError):
    """Context cleanup failed; this does not reject earlier data operations."""

    def __init__(self, error, receipt=None):
        super().__init__(str(error))
        self.body={"code":"CLEANUP_FAILED","phase":"cleanup","message":str(error)}
        if receipt is not None:
            self.body["last_operation"]=dict(receipt)


class MetadataRefreshError(RuntimeError):
    """The operation outcome is known; workbook metadata still needs refresh."""

    def __init__(self, receipt, error):
        super().__init__("Confirmed operation outcome; workbook metadata refresh is required: "+str(error))
        self.receipt=dict(receipt)
        self.operation_id=receipt["operation_id"]
        self.body={"code":"REFRESH_FAILED","phase":"metadata_refresh","message":str(self),
                   "operation_id":self.operation_id,"outcome":receipt["outcome"],"receipt":self.receipt}


def _exit_context(owner, error):
    try:
        owner.close()
    except Exception as cleanup:
        if isinstance(cleanup,UnknownOutcome):
            if error is None:
                raise
            if isinstance(error,UnknownOutcome) and error.operation_id==cleanup.operation_id:
                return False
        failure=CleanupError(cleanup,getattr(owner,"_last_receipt",None))
        if error is None:
            raise failure from cleanup
        # Preserve the original exception and durable receipt, including its ID.
        error.add_note("Context cleanup also failed: "+str(cleanup))
        error.cleanup_errors=[*getattr(error,"cleanup_errors",[]),failure.body]
    return False


class IntegrityError(ValueError):
    """A transfer receipt is inconsistent or the bytes do not match it."""

    def __init__(self, message, **identifiers):
        super().__init__(message)
        self.body = {"code": "INTEGRITY_MISMATCH", "message": message, "outcome": "rejected", **identifiers}


# Ordinary requests keep a short timeout; transfers and a staged import's apply (up to 300 seconds) get their own.
REQUEST_SECONDS = 15
TRANSFER_SECONDS = 330
APPLY_SECONDS = 330
JOB_WAIT_SECONDS = 330
SOURCE_SECONDS = 150
QUERY_SECONDS = 90
COPYING = "Copying private snapshot"  # The phase of a query job until its private copy of the workbook is there
DOWNLOAD_CHUNK = 64 * 1024


def report_scope_lines(result):
    """The fixed scope statements of a preview, review summary or export result, which precede its one line per report
    entry: the service's scope_lines, or for an older service that omits them, the report lines before those entry lines."""
    if isinstance(result.get("scope_lines"), list): return list(result["scope_lines"])
    report, entries = result.get("report") or [], result.get("report_entries") or []
    return list(report[:len(report)-len(entries)])


def _valid_export_report(result):
    """Check every group a client will present before replacing the destination."""
    lines, entries, totals = (result.get(key) for key in ("report", "report_entries", "totals"))
    if not isinstance(lines, list) or not all(isinstance(line, str) for line in lines):
        return False
    if not isinstance(entries, list) or len(entries) > 200 or len(lines) <= len(entries):
        return False
    if "scope_lines" in result and result["scope_lines"] != lines[:len(lines)-len(entries)]:
        return False
    counts = dict.fromkeys(("unevaluable", "omitted", "approximated", "converted"), 0)
    for entry in entries:
        if not isinstance(entry, dict):
            return False
        severity, count, samples = (entry.get(key) for key in ("severity", "count", "samples"))
        if (not isinstance(severity, str) or severity not in counts or type(count) is not int or count < 1
                or not isinstance(entry.get("category"), str) or not entry["category"]
                or not isinstance(entry.get("detail"), str) or entry.get("at_least", True) is not True
                or not isinstance(samples, list) or len(samples) > 100):
            return False
        for sample in samples:
            if not isinstance(sample, dict) or any(sample.get(key) is not None and not isinstance(sample[key], str)
                                                   for key in ("sheet", "cell")):
                return False
        counts[severity] += count
    return (isinstance(totals, dict) and totals.keys() == counts.keys()
            and all(type(totals[key]) is int and totals[key] == count for key, count in counts.items()))


def spreadsheet_format(path):
    """xlsx or ods from a file name's extension."""
    suffix = Path(path).suffix.lower()
    if suffix not in (".xlsx", ".ods"): raise ValueError("Use a .xlsx or .ods file name, or name the format explicitly")
    return suffix[1:]


def write_file(path, data, *, overwrite=False, before_publish=None):
    """Write bytes through a temporary sibling and recheck before publishing."""
    target = Path(path).expanduser().absolute()
    check_destination(target, overwrite)
    receipt = dict(path=str(target), bytes=len(data))
    with staged_file(target, ".datahorizon-write-", receipt, overwrite=overwrite,
                     before_publish=before_publish, ordinary_mode=True) as output:
        output.write(data)


class _HashingReader:
    """A file-like request body that hashes and counts what is sent, stopping at the declared size."""

    def __init__(self, source, size):
        self.source, self.remaining, self.sent, self.digest = source, size, 0, hashlib.sha256()

    def read(self, size=-1):
        if self.remaining <= 0: return b""
        chunk = self.source.read(min(DOWNLOAD_CHUNK if size is None or size < 0 else size, self.remaining))
        self.digest.update(chunk); self.sent += len(chunk); self.remaining -= len(chunk)
        return chunk


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        return None


class Client:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token
        # Local bearer credentials and workbook payloads must stay on the
        # configured connection, independently of ambient proxy settings.
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def request(self, path, body=None, *, timeout=REQUEST_SECONDS):
        data = json.dumps(body, allow_nan=False).encode() if body is not None else None
        request = Request(self.url + path, data=data,
                          headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        with self._open(request, timeout) as response:
            return json.load(response)

    def _open(self, request, timeout):
        """Open a request on the configured connection; a structured error response raises APIError."""
        try:
            return self._opener.open(request, timeout=timeout)
        except HTTPError as error:
            try:
                if 300 <= error.code < 400:
                    raise ValueError("Service redirects are not allowed") from error
                body = json.load(error)
            finally:
                error.close()
            if not isinstance(body, dict):
                raise ValueError("Invalid JSON error response")
            raise APIError(error.code, body) from error

    def capabilities(self):
        return self.request("/v1/capabilities")

    def upload(self, path, upload_id=None):
        """Stream one spreadsheet package to the service's upload staging and return its receipt.

        The file is read in chunks while it is sent, never wholly; its SHA-256 is computed on the way and must equal
        the service's, otherwise the upload is released and IntegrityError is raised."""
        upload = upload_id or uuid.uuid4().hex
        with open(Path(path).expanduser(), "rb") as source:
            size = os.fstat(source.fileno()).st_size
            limit = self.capabilities().get("max_upload_bytes")
            if not size: raise ValueError("The spreadsheet file is empty; nothing was uploaded")
            if isinstance(limit, int) and size > limit:
                raise ValueError(f"The spreadsheet file is {size} bytes, more than the service's {limit}-byte upload limit; nothing was uploaded")
            reader = _HashingReader(source, size)
            request = Request(self.url + "/v1/uploads/" + quote(upload, safe=""), data=reader, method="PUT",
                              headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/octet-stream",
                                       "Content-Length": str(size)})
            with self._open(request, TRANSFER_SECONDS) as response:
                receipt = json.load(response)
        if (reader.sent != size or not isinstance(receipt, dict) or receipt.get("upload_id") != upload
                or receipt.get("bytes") != size or receipt.get("sha256") != reader.digest.hexdigest()):
            try: self.release_upload(upload, sha256=reader.digest.hexdigest())
            except (APIError, OSError, ValueError, HTTPException): pass
            raise IntegrityError("The upload receipt does not match the file or upload ID", upload_id=upload)
        return receipt

    def release_upload(self, upload_id, *, sha256=None):
        """Pass the receipt digest to preserve any replacement stored under this ID."""
        body = {} if sha256 is None else {"upload_sha256": sha256}
        return self.request("/v1/uploads/" + quote(upload_id, safe="") + "/release", body)

    def prepare_spreadsheet_file(self, path, *, format=None, mode="mixed", job_id=None, local=False, timezone_policy="reject", date_mode=None, progress=None):
        """Prepare a whole XLSX or ODS workbook file into an import stage and return the completed review summary.

        `mode` defaults to "mixed" here, as the desktop preselects it and the CLI defaults to it: formulas DataHorizon
        can evaluate stay formulas and the rest take their cached values. The REST preparation route itself defaults to
        "formulas" when no mode is sent; pass mode="formulas" to keep every formula. The file is uploaded (and the upload released afterwards, whatever happens), or with local=True named by its
        absolute path for a service on this machine to read. A failed or cancelled preparation raises APIError with
        the job's error (status None) after releasing the job; an interruption cancels the job."""
        source = Path(path).expanduser()
        format = format or spreadsheet_format(source)
        if format not in ("xlsx", "ods"): raise ValueError("Unsupported spreadsheet format")
        if date_mode is not None:
            if format == "ods" and date_mode != "native":
                raise ValueError("ODS import supports only date_mode='native'")
            if date_mode not in ("native", "serial"):
                raise ValueError("date_mode must be 'native' or 'serial'")
        job = job_id or uuid.uuid4().hex
        request = {"job_id": job, "scope": "workbook", "mode": mode, "timezone_policy": timezone_policy}
        if date_mode is not None:
            request["date_mode"] = date_mode
        upload = None
        try:
            if local:
                request["source_path"] = str(source.resolve())
            else:
                upload = self.upload(source)
                request.update(upload_id=upload["upload_id"], upload_sha256=upload["sha256"])
            view = self.start_job("/v1/import/" + format + "/jobs", request)
            return self.finish_job(view, progress, "Preparation")
        finally:
            if upload is not None:
                try: self.release_upload(upload["upload_id"], sha256=upload["sha256"])
                except (APIError, OSError, ValueError, HTTPException): pass  # Uploads expire after 15 minutes.

    @staticmethod
    def _check_job(view, job):
        if not isinstance(view, dict) or view.get("job_id") != job:
            raise IntegrityError("The service replied for a different job", job_id=job)
        if view.get("status") not in ("running", "completed", "failed", "cancelled"):
            raise IntegrityError("The service returned an invalid job status", job_id=job)

    def start_job(self, path, request):
        """Send a job-creating request. When it ends without the service's answer (a timeout, a lost connection or an
        interruption) the job may exist, so it is discarded; a structured refusal created nothing and discards nothing."""
        try:
            view = self.request(path, request)
            self._check_job(view, request["job_id"])
            return view
        except APIError:
            raise
        except BaseException:
            self.discard_job(request["job_id"])
            raise

    def finish_job(self, view, progress=None, label="Job"):
        """Poll a preparation-style job until it leaves running; return its result or raise its error. An interruption or
        an exhausted wait cancels the job and releases it once it has stopped."""
        job, deadline, pause = view["job_id"], time.monotonic() + JOB_WAIT_SECONDS, 0.02
        try:
            while True:
                self._check_job(view, job)
                if view["status"] != "running":
                    break
                if progress is not None: progress(view.get("completed", 0), view.get("phase", ""))
                if time.monotonic() > deadline:
                    raise TimeoutError(f"{label} job {job} did not finish within {JOB_WAIT_SECONDS} seconds; it was cancelled")
                time.sleep(pause); pause = min(pause * 2, 0.5)
                view = self.preparation(job)
            if progress is not None: progress(view.get("completed", 0), view.get("phase", ""))
            if view["status"] == "completed":
                if not isinstance(view.get("result"), dict):
                    raise IntegrityError("The completed job has no result", job_id=job)
                return view["result"]
        except BaseException:
            self.discard_job(job)
            raise
        self.discard_job(job)
        error = view.get("error") if isinstance(view.get("error"), dict) else {"code": "JOB_" + view["status"].upper(), "message": label + " did not complete", "outcome": "rejected"}
        raise APIError(None, {**error, "job_id": job})

    def discard_job(self, job):
        """Best-effort cancel and release of a job this client started; the service expires it otherwise."""
        try:
            view = self.preparation(job, "cancel")
            for _ in range(100):
                if view.get("status") != "running": break
                time.sleep(0.02); view = self.preparation(job)
            self.preparation(job, "release")
        except (APIError, OSError, ValueError, HTTPException): pass

    def download(self, export_id, destination, *, overwrite=False, expected=None, native=None):
        """Stream a completed export to `destination` through a temporary sibling file, then move it into place.

        An existing destination is refused unless overwrite. `expected` ({bytes, sha256}) is checked before the file is
        moved into place; a short or mismatched body raises and leaves no temporary file. Returns {path, bytes, sha256}."""
        target = Path(destination).expanduser().absolute()
        check_destination(target, overwrite, native)
        request = Request(self.url + "/v1/exports/" + quote(export_id, safe=""), method="GET",
                          headers={"Authorization": "Bearer " + self.token})
        receipt = {"path": str(target)}
        with staged_file(target, ".datahorizon-download-", receipt, overwrite=overwrite, ordinary_mode=True,
                         before_publish=lambda: check_destination(target, overwrite, native)) as output:
            digest, written = hashlib.sha256(), 0
            with self._open(request, TRANSFER_SECONDS) as response:
                length = response.headers.get("Content-Length")
                while chunk := response.read(DOWNLOAD_CHUNK):
                    digest.update(chunk); output.write(chunk); written += len(chunk)
            length = (length or "").strip(" \t")
            if not length.isascii() or not length.isdigit() or (length.lstrip("0") or "0") != str(written):
                raise IntegrityError("The download ended before its Content-Length", export_id=export_id)
            if expected is not None and (expected.get("bytes") != written or expected.get("sha256") != digest.hexdigest()):
                raise IntegrityError("The downloaded file does not match the export's size and SHA-256", export_id=export_id)
            receipt.update(bytes=written, sha256=digest.hexdigest())
        return receipt

    def release_export(self, export_id):
        return self.request("/v1/exports/" + quote(export_id, safe="") + "/release", {})

    def functions(self):
        return self.request("/v1/functions")

    def inspect_native(self, path):
        return self.request("/v1/recovery/inspect", {"path":str(Path(path).expanduser().resolve())})

    def convert_value(self,source,kind,locale='invariant',timezone_policy='reject'):
        return self.request('/v1/convert/value',dict(source=source,kind=kind,locale=locale,timezone_policy=timezone_policy))

    def preview_number_format(self, code, value=None, *, value_kind=None):
        """Validate and preview an Excel custom number format code against a sample value."""
        payload = {"code": code, "value": value}
        if value_kind is not None:
            payload["value_kind"] = value_kind
        return self.request("/v1/format/preview", payload)

    def prepare_csv(self, request, job_id=None):
        return self.request("/v1/import/csv/jobs", {**request,"job_id":job_id or str(uuid.uuid4())})

    def prepare_spreadsheet(self, data, *, format="xlsx", sheet_index=1, mode="formulas", scope="selection", job_id=None,
                            timezone_policy="reject", date_mode=None, row=1, col=1):
        """Prepare an inline package. For a selection, shift cells, charts and attachments to the one-based origin."""
        import base64
        if format not in ("xlsx","ods"): raise ValueError("Unsupported spreadsheet format")
        body = {"file_base64":base64.b64encode(data).decode(),
            "job_id":job_id or str(uuid.uuid4()),"sheet_index":sheet_index,"mode":mode,"scope":scope,"timezone_policy":timezone_policy}
        if type(row) is not int or type(col) is not int or not (1 <= row <= 1048576 and 1 <= col <= 16384):
            raise ValueError("Provide a one-based destination inside the grid")
        if (row, col) != (1, 1):
            if scope != "selection":
                raise ValueError("Only selection imports take a destination offset")
            body.update(row=row, col=col)
        if date_mode is not None:
            body["date_mode"] = date_mode
        return self.request("/v1/import/"+format+"/jobs", body)

    def preparation(self, job_id, action=None):
        path = "/v1/jobs/"+quote(job_id,safe="")
        return self.request(path+"/"+action, {}) if action in ("cancel","release") else self.request(path)

    def open(self, path, create=False, readonly=False,repair=False):
        info = self.request("/v1/open", {"path": str(native_path(path, create=create)), "create": create, "readonly": readonly,**({"repair":True} if repair else {})})
        return WorkbookClient(self, info)


_UNSET = object()


class WorkbookClient:
    def __init__(self, client, info):
        self.client, self.info = client, info
        self.base = "/v1/workbooks/" + info["id"]
        self.state = info["state"]
        self.pending_operation = None
        self._last_receipt = None
        self._refresh_receipt = None
        self._closed = False

    def _ensure_open(self):
        if self._closed:
            raise ValueError("Workbook client is closed; request was not sent. Open a new client handle.")

    def refresh(self):
        self._ensure_open()
        info = self.client.request(self.base)
        if (not isinstance(info,dict) or info.get("id")!=self.info["id"]
                or not isinstance(info.get("state"),str) or not info["state"]):
            raise ValueError("Invalid workbook metadata response")
        self.info, self.state = info, info["state"]
        if self._refresh_receipt is not None:
            self.pending_operation=None
            self._refresh_receipt=None
        return self.info

    def read(self, sheet="Sheet1", r1=1, c1=1, r2=32, c2=16, *, calculation='fresh', preview=False):
        self._ensure_open()
        body = {"sheet": sheet, "r1": r1, "c1": c1, "r2": r2, "c2": c2, 'calculation': calculation}
        if preview is not False:
            body["preview"] = preview
        return self.client.request(self.base + "/range", body)

    def snapshot(self, destination):
        """Save a consistent native copy at a new service-local path. The handle stays on the source."""
        self._ensure_open()
        if self.pending_operation:
            if self._refresh_receipt is not None:
                raise MetadataRefreshError(self._refresh_receipt, "Refresh before making a native copy")
            raise UnknownOutcome(self.pending_operation)
        name = os.fspath(destination)
        if not isinstance(name, str) or not name or "\x00" in name:
            raise ValueError("Provide a native copy destination path")
        path = str(native_path(name, create=True))
        path.encode("utf-8")
        try:
            result = self.client.request(self.base + "/snapshot", {"path": path})
        except APIError as error:
            if error.body.get("outcome") == "unknown" and "copy_outcome" not in error.body:
                raise SnapshotOutcomeUnknown(path) from error
            raise
        except (OSError, HTTPException, ValueError) as error:
            raise SnapshotOutcomeUnknown(path) from error
        if not isinstance(result, dict) or result.get("outcome") != "committed" or result.get("path") != path:
            raise SnapshotOutcomeUnknown(path)
        return result

    def read_styles(self,sheet="Sheet1",r1=1,c1=1,r2=1,c2=1):
        self._ensure_open()
        return self.client.request(self.base+"/styles",dict(sheet=sheet,r1=r1,c1=c1,r2=r2,c2=c2,expected_state=self.state))

    def calculation_status(self):
        self._ensure_open()
        return self.client.request(self.base + "/calculation/status")

    def wait_for_calculation(
        self,
        *,
        timeout=2.0,
        sheet=None,
        r1=None,
        c1=None,
        r2=None,
        c2=None,
        rows=None,
        expected_state=None,
        recalculate=False,
    ):
        self._ensure_open()
        body = {"timeout_seconds": timeout}
        if sheet is not None:
            body["sheet"] = sheet
        if r1 is not None:
            body["r1"] = r1
        if c1 is not None:
            body["c1"] = c1
        if r2 is not None:
            body["r2"] = r2
        if c2 is not None:
            body["c2"] = c2
        if rows is not None:
            body["rows"] = rows
        if expected_state is not None:
            body["expected_state"] = expected_state
        if recalculate is not False:
            body["recalculate"] = recalculate
        http_timeout = (
            max(REQUEST_SECONDS, min(max(float(timeout), 0.0), 30.0) + 5)
            if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout)
            else REQUEST_SECONDS
        )
        return self.client.request(self.base + "/calculation/wait", body, timeout=http_timeout)

    def calculate(self,sheet='Sheet1',job_id=None,**scope):
        self._ensure_open()
        return self.client.request(self.base+'/calculation/jobs',dict(sheet=sheet,job_id=job_id or str(uuid.uuid4()),expected_state=self.state,**scope))

    def create_job(self,action='edit',sheet='Sheet1',job_id=None,**options):
        self._ensure_open()
        return self.client.request(self.base+'/operation-jobs',dict(action=action,sheet=sheet,job_id=job_id or str(uuid.uuid4()),expected_state=self.state,**options))

    def operation_job(self,job_id,action='status',**arguments):
        self._ensure_open()
        if action not in ('status','append','seal','start','resume','cancel','release'):raise ValueError('Unknown job action')
        if action in ('start','resume') and self.pending_operation:
            if self._refresh_receipt is not None:raise MetadataRefreshError(self._refresh_receipt,'Refresh before executing a job')
            raise UnknownOutcome(self.pending_operation)
        # Job IDs survive transport errors; never automatically repeat start/resume.
        return self.client.request(self.base+'/operation-jobs/'+quote(job_id,safe='')+'/'+action,arguments)

    def declare_list(self,identifier,sheet='Sheet1',**spec):
        return self.apply('list_declare',sheet,id=identifier,spec=spec)

    def code(self,module=None):
        self._ensure_open()
        return self.client.request(self.base+'/code',dict(expected_state=self.state,**(dict(module=module) if module is not None else {})))

    def save_module(self,name,source,macros,*,fingerprint,module=None,operation_id=None):
        return self.apply('module_save',name=name,source=source,macros=macros,fingerprint=fingerprint,operation_id=operation_id,**(dict(module=module) if module is not None else {}))

    def delete_module(self,module,*,fingerprint,operation_id=None):
        return self.apply('module_delete',module=module,fingerprint=fingerprint,operation_id=operation_id)

    def names(self,name=None,*,scope_sheet=_UNSET,include_hidden=True):
        self._ensure_open()
        payload=dict(expected_state=self.state)
        if name is not None:payload['name']=name
        if scope_sheet is not _UNSET:payload['scope_sheet']=scope_sheet
        if include_hidden is not True:payload['include_hidden']=include_hidden
        return self.client.request(self.base+'/names',payload)

    def save_name(self,name,reference=None,*,name_id=None,kind=None,formula=None,scope_sheet=_UNSET,hidden=None,comment=_UNSET,base_sheet=_UNSET,base_row=_UNSET,base_col=_UNSET,operation_id=None):
        extras={}
        if reference is not None:extras['reference']=reference
        if name_id is not None:extras['name_id']=name_id
        if kind is not None:extras['kind']=kind
        if formula is not None:extras['formula']=formula
        if scope_sheet is not _UNSET:extras['scope_sheet']=scope_sheet
        if hidden is not None:extras['hidden']=hidden
        if comment is not _UNSET:extras['comment']=comment
        if base_sheet is not _UNSET:extras['base_sheet']=base_sheet
        if base_row is not _UNSET:extras['base_row']=base_row
        if base_col is not _UNSET:extras['base_col']=base_col
        return self.apply('name_save',name=name,operation_id=operation_id,**extras)

    def delete_name(self,name_id,*,operation_id=None):
        return self.apply('name_delete',name_id=name_id,operation_id=operation_id)

    def sources(self):
        """List the sheet ranges that SQL can read by name, with their columns."""
        return self.tables()['sources']

    def save_source(self,name=None,reference=None,*,defined_name=None,sheet_table=None,exclude=None,source=None,operation_id=None):
        """Let SQL read a range, a defined name or a sheet table by name. Pass source to change an existing one."""
        given=dict(name=name,reference=reference,defined_name=defined_name,sheet_table=sheet_table,exclude=exclude,source=source)
        return self.apply('source_save',operation_id=operation_id,request_timeout=SOURCE_SECONDS,**{key:value for key,value in given.items() if value is not None})

    def delete_source(self,source,*,operation_id=None):
        """Remove a source. The sheet data and its defined name stay."""
        return self.apply('source_delete',source=source,operation_id=operation_id)

    def views(self):
        """List the saved views with their columns and what they read."""
        return self.tables()['views']

    def view_definition(self,view):
        """Return one saved view with its SQL."""
        self._ensure_open()
        return self.client.request(self.base+'/views/read',dict(view=view,expected_state=self.state))['view']

    def preview_view(self,name=None,sql=None,*,view=None,query=None,definition_digest=None):
        """Check the SQL of a view without saving it. Pass view to try a change of an existing one."""
        self._ensure_open()
        given=dict(name=name,sql=sql,view=view,query=query,definition_digest=definition_digest)
        return self.client.request(self.base+'/views/preview',dict(expected_state=self.state,**{key:value for key,value in given.items() if value is not None}))

    def view_steps(self,sql=None,*,steps=None):
        """Return the steps of the view wizard for SQL, or the SQL for steps. Nothing is saved and the SQL is never changed.

        For SQL that the wizard cannot show, fits is False and problems says why."""
        if (sql is None)==(steps is None):raise ValueError('Give either sql or steps')
        self._ensure_open()
        return self.client.request(self.base+'/views/steps',dict(expected_state=self.state,**(dict(sql=sql) if steps is None else dict(steps=steps))))

    def preview_rows(self,sql,*,timeout=None):
        """Return the columns and at most the first 100 rows of a SELECT. more tells that there are others."""
        with self._wizard_job(timeout,'The preview did not finish',sql=sql,preview=True) as job:
            result=job['result'];columns=[column['name'] for column in result['columns']];rows=[]
            while len(rows)<result['row_count']:rows+=self.query(job['job_id'],'page',offset=len(rows),columns=[column['id'] for column in result['columns']])['rows']
            return dict(columns=columns,rows=[row['values'] for row in rows],more=result['more'],source_errors=result['source_errors'])

    def check_joins(self,steps,*,timeout=None):
        """Say for each join of the steps which rows it repeats, so that totals could count them twice."""
        with self._wizard_job(timeout,'The joins were not checked',join_check=steps) as job:return job['result']['joins']

    def suggest_joins(self,data,*,details=False,timeout=None):
        """Suggest columns that connect the last entry of data with those before it, such as [{'relation':'Sales'},{'relation':'Customers'}].

        The answer is a list. With details it is a dict of suggestions and timed_out, which is True when there was no time to compare all columns."""
        with self._wizard_job(timeout,'The joins were not compared',join_suggestions=dict(data=data)) as job:
            return {key:job['result'][key] for key in ('suggestions','timed_out')} if details else job['result']['suggestions']

    def _wizard_job(self,timeout,failure,**request):
        self._ensure_open()
        return self._finished(self.client.request(self.base+'/queries/jobs',dict(job_id=str(uuid.uuid4()),expected_state=self.state,**request)),timeout,failure)

    def save_view(self,name=None,sql=None,*,view=None,query=None,definition_digest=None,view_review=None,operation_id=None):
        """Save a query as a read-only SQLite view. Pass view to change an existing one, or query to convert a saved query, with its own SQL or sql.

        With sql, also pass the definition_digest from query_definition(). STALE_DEFINITION then says that the query has changed since you read it."""
        given=dict(name=name,sql=sql,view=view,query=query,definition_digest=definition_digest,view_review=view_review)
        return self.apply('view_save',operation_id=operation_id,request_timeout=SOURCE_SECONDS,**{key:value for key,value in given.items() if value is not None})

    def delete_view(self,view,*,view_review=None,operation_id=None):
        """Delete a view. The data it reads stays."""
        return self.apply('view_delete',operation_id=operation_id,view=view,**({} if view_review is None else dict(view_review=view_review)))

    def restore_view(self,view=None,*,source=None,operation_id=None):
        """Write the stored definition again after another program changed the SQLite view of a view or source."""
        return self.apply('view_restore',operation_id=operation_id,**({'view':view} if source is None else {'source':source}))

    def start_view(self,view,*,sort=(),job_id=None):
        """Start reading the rows of a view and return the job, for query(job_id). sort lists dict(column=, direction='asc' or 'desc')."""
        self._ensure_open()
        return self.client.request(self.base+'/queries/jobs',dict(view=view,job_id=job_id or str(uuid.uuid4()),**({'sort':list(sort)} if sort else {})))

    @contextmanager
    def open_view(self,view,*,sort=(),timeout=None):
        """Read a view and yield the completed job: with book.open_view('Sales') as job: book.query(job['job_id'],'page').

        The rows are frozen. query(job_id)['freshness'] says whether the view would return the same now: 'current', 'out_of_date', or
        'checking' while DataHorizon still calculates arrays and nobody knows. out_of_date says why, and is None only for current rows.
        """
        with self._finished(self.start_view(view,sort=sort),timeout,'The view was not read') as job:yield job

    @contextmanager
    def _finished(self,job,timeout,failure):
        """Wait for a job, yield it, and release it. Cancel it when the time is up.

        Without a timeout that is QUERY_SECONDS after the workbook was copied. The service limits the copy itself, by the size of the file."""
        job_id=job['job_id'];copy=timeout is None;timeout=QUERY_SECONDS if copy else timeout
        try:
            deadline=time.monotonic()+timeout
            while job['status']=='running':
                if copy and job.get('phase')==COPYING:deadline=time.monotonic()+timeout
                if time.monotonic()>=deadline:
                    self._stop_query(job_id);raise TimeoutError('%s within %s seconds'%(failure,timeout))
                time.sleep(.05);job=self.query(job_id)
            if job['status']!='completed':
                error=job.get('error') or {'code':'QUERY_'+str(job['status']).upper(),'message':failure,'outcome':'rejected'}
                raise APIError(409,error)
            yield job
        finally:
            try:self.query(job_id,'release')
            except (APIError,OSError):pass

    def _stop_query(self,job_id):
        """Cancel a job and wait until it can be released."""
        try:
            job=self.query(job_id,'cancel')
            for _ in range(100):
                if job.get('status')!='running':break
                time.sleep(.02);job=self.query(job_id)
        except (APIError,OSError):pass

    def export_view(self,view,format='csv',*,sort=(),timeout=None,**scope):
        """Export all rows of a view as CSV, XLSX or ODS. Save the result with publish_export().

        It never exports rows that may be old. CALCULATION_PENDING means that this is still being checked: try again."""
        with self.open_view(view,sort=sort,timeout=timeout) as job:return self.export_query(job['job_id'],format,**scope)

    def review_views(self,digest,fixes=()):
        """Check fixes for an edit that raised VIEW_REVIEW_REQUIRED, without changing anything.

        The error's body['review'] lists the views. When the result is complete, submit the edit again with
        view_review=dict(digest=digest,fixes=fixes).
        """
        self._ensure_open()
        return self.client.request(self.base+'/views/review',dict(digest=digest,fixes=list(fixes)))

    def sheet_tables(self,sheet=None,*,table_id=None,name=None):
        self._ensure_open()
        payload=dict(expected_state=self.state)
        if sheet is not None:payload['sheet']=sheet
        if table_id is not None:payload['table_id']=table_id
        if name is not None:payload['name']=name
        return self.client.request(self.base+'/sheet-tables',payload)

    def save_sheet_table(self,name=None,*,table_id=None,sheet=None,r1=None,c1=None,r2=None,c2=None,header_row=None,totals_row=None,columns=None,auto_filter=None,filters=None,style=_UNSET,operation_id=None):
        extras={}
        if table_id is not None:extras['table_id']=table_id
        if name is not None:extras['name']=name
        if r1 is not None:extras['r1']=r1
        if c1 is not None:extras['c1']=c1
        if r2 is not None:extras['r2']=r2
        if c2 is not None:extras['c2']=c2
        if header_row is not None:extras['header_row']=header_row
        if totals_row is not None:extras['totals_row']=totals_row
        if columns is not None:extras['columns']=columns
        if auto_filter is not None:extras['auto_filter']=auto_filter
        if filters is not None:extras['filters']=filters
        if style is not _UNSET:extras['style']=style
        target_sheet=sheet if sheet is not None else ('Sheet1' if table_id is None else None)
        return self.apply('sheet_table_save',target_sheet,operation_id,**extras)

    def delete_sheet_table(self,*,table_id=None,name=None,sheet=None,operation_id=None):
        extras={}
        if table_id is not None:extras['table_id']=table_id
        if name is not None:extras['name']=name
        return self.apply('sheet_table_delete',sheet,operation_id,**extras)

    def set_auto_filter(self,r1,c1,r2,c2,*,sheet='Sheet1',filters=None,operation_id=None):
        extras=dict(r1=r1,c1=c1,r2=r2,c2=c2)
        if filters is not None:extras['filters']=filters
        return self.apply('auto_filter_set',sheet,operation_id,**extras)

    def clear_auto_filter(self,sheet='Sheet1',*,operation_id=None):
        return self.apply('auto_filter_clear',sheet,operation_id)

    def attachments(self,sheet=None,*,kind=None,r1=None,c1=None,r2=None,c2=None,resolved=None,limit=200,after=None):
        self._ensure_open()
        payload=dict(expected_state=self.state)
        if sheet is not None:payload['sheet']=sheet
        if kind is not None:payload['kind']=kind
        coords=(r1,c1,r2,c2)
        if any(v is not None for v in coords):
            if None in coords:
                raise ValueError('attachments range filter requires all of r1, c1, r2 and c2')
            payload.update(r1=r1,c1=c1,r2=r2,c2=c2)
        if resolved is not None:payload['resolved']=resolved
        if limit is not None:payload['limit']=limit
        if after is not None:payload['after']=after
        return self.client.request(self.base+'/attachments',payload)

    def set_hyperlink(self,row,col,target,*,sheet='Sheet1',target_kind=None,display=None,tooltip=None,write_display_if_blank=False,operation_id=None):
        extras=dict(row=row,col=col,target=target)
        if target_kind is not None:extras['target_kind']=target_kind
        if display is not None:extras['display']=display
        if tooltip is not None:extras['tooltip']=tooltip
        if write_display_if_blank is not False:extras['write_display_if_blank']=write_display_if_blank
        return self.apply('hyperlink_set',sheet,operation_id,**extras)

    def delete_hyperlink(self,row,col,*,sheet='Sheet1',r2=None,c2=None,operation_id=None):
        if r2 is None and c2 is None:
            return self.apply('hyperlink_delete',sheet,operation_id,row=row,col=col)
        if r2 is None or c2 is None:
            raise ValueError('delete_hyperlink rectangular range requires both r2 and c2')
        return self.apply('hyperlink_delete',sheet,operation_id,r1=row,c1=col,r2=r2,c2=c2)

    def add_comment(self,row,col,text,*,sheet='Sheet1',author='',reply=False,created_at=None,operation_id=None):
        extras=dict(row=row,col=col,text=text,author=author)
        if reply is not False:extras['reply']=reply
        if created_at is not None:extras['created_at']=created_at
        return self.apply('comment_add',sheet,operation_id,**extras)

    def edit_comment(self,row,col,entry_id,text,*,sheet='Sheet1',operation_id=None):
        return self.apply('comment_edit',sheet,operation_id,row=row,col=col,entry_id=entry_id,text=text)

    def delete_comment(self,row,col,*,entry_id=None,sheet='Sheet1',operation_id=None):
        extras=dict(row=row,col=col)
        if entry_id is not None:extras['entry_id']=entry_id
        return self.apply('comment_delete',sheet,operation_id,**extras)

    def resolve_comment(self,row,col,resolved=True,*,sheet='Sheet1',operation_id=None):
        return self.apply('comment_resolve',sheet,operation_id,row=row,col=col,resolved=resolved)

    def set_rich_text(self,row,col,runs,*,sheet='Sheet1',operation_id=None):
        return self.apply('rich_text_set',sheet,operation_id,row=row,col=col,runs=runs)

    def clear_rich_text(self,row,col,*,sheet='Sheet1',r2=None,c2=None,operation_id=None):
        if r2 is None and c2 is None:
            return self.apply('rich_text_clear',sheet,operation_id,row=row,col=col)
        if r2 is None or c2 is None:
            raise ValueError('clear_rich_text rectangular range requires both r2 and c2')
        return self.apply('rich_text_clear',sheet,operation_id,r1=row,c1=col,r2=r2,c2=c2)

    def set_fixed_array(self, r1, c1, r2, c2, formula, *, sheet="Sheet1", operation_id=None):
        """Reserve blank cells or replace the formula of an exact fixed array."""
        return self.apply("fixed_array_set", sheet, operation_id, r1=r1, c1=c1, r2=r2, c2=c2, formula=formula)

    def delete_fixed_array(self, r1, c1, r2, c2, *, sheet="Sheet1", operation_id=None):
        """Clear a complete fixed array while preserving its cell styles."""
        return self.apply("fixed_array_delete", sheet, operation_id, r1=r1, c1=c1, r2=r2, c2=c2)

    def conditional_formats(self,sheet=None,*,row=None,col=None,r1=None,c1=None,r2=None,c2=None):
        """List ordered conditional formats for the current state."""
        self._ensure_open()
        body = dict(sheet=sheet,row=row,col=col,r1=r1,c1=c1,r2=r2,c2=c2,expected_state=self.state)
        return self.client.request(self.base+'/conditional-formats',{k:v for k,v in body.items() if v is not None})

    def set_conditional_format(self,ranges,rule_type,*,sheet="Sheet1",operation_id=None,**options):
        """Create a rule or update by id, retaining priority."""
        return self.apply("conditional_format_set",sheet,operation_id,ranges=ranges,type=rule_type,**options)

    def delete_conditional_format(self,*,sheet="Sheet1",operation_id=None,**target):
        """Delete by id or subtract a rectangle from every rule."""
        return self.apply("conditional_format_delete",sheet,operation_id,**target)

    def reorder_conditional_formats(self,ids,*,sheet="Sheet1",operation_id=None):
        """Set highest-first priority with the complete ordered list of IDs."""
        return self.apply("conditional_format_reorder",sheet,operation_id,ids=ids)

    def validations(self,sheet=None,*,row=None,col=None,r1=None,c1=None,r2=None,c2=None):
        """List data validation rules, optionally filtered by sheet, cell (row/col), or intersecting range."""
        self._ensure_open()
        payload=dict(expected_state=self.state)
        if sheet is not None:payload['sheet']=sheet
        cell_coords=(row,col)
        rect_coords=(r1,c1,r2,c2)
        has_cell=any(v is not None for v in cell_coords)
        has_rect=any(v is not None for v in rect_coords)
        if has_cell and has_rect:
            raise ValueError('validations accepts either row/col or r1/c1/r2/c2, not both')
        if has_cell:
            if None in cell_coords:
                raise ValueError('validations cell filter requires both row and col')
            payload.update(row=row,col=col)
        if has_rect:
            if None in rect_coords:
                raise ValueError('validations range filter requires all of r1, c1, r2 and c2')
            payload.update(r1=r1,c1=c1,r2=r2,c2=c2)
        return self.client.request(self.base+'/validations',payload)

    def validation_choices(self,row,col,*,sheet='Sheet1',limit=256):
        """Resolve dropdown choices for a validated cell (inline list, range, defined name, or formula)."""
        self._ensure_open()
        payload=dict(expected_state=self.state,sheet=sheet,row=row,col=col)
        if limit is not None:payload['limit']=limit
        return self.client.request(self.base+'/validations/choices',payload)

    def audit_validations(self,sheet=None,*,r1=None,c1=None,r2=None,c2=None,rule_id=None,after=None,limit=200):
        """Audit cells against data validation rules with bounded pagination and optional filters."""
        self._ensure_open()
        payload=dict(expected_state=self.state)
        if sheet is not None:payload['sheet']=sheet
        coords=(r1,c1,r2,c2)
        if any(v is not None for v in coords):
            if None in coords:
                raise ValueError('audit_validations range filter requires all of r1, c1, r2 and c2')
            payload.update(r1=r1,c1=c1,r2=r2,c2=c2)
        if rule_id is not None:payload['rule_id']=rule_id
        if after is not None:payload['after']=after
        if limit is not None:payload['limit']=limit
        return self.client.request(self.base+'/validations/audit',payload)

    def set_validation(self,ranges,rule_type,*,sheet='Sheet1',operator=None,formula1=None,formula2=None,anchor=None,allow_blank=True,show_dropdown=True,show_input_message=False,prompt_title=None,prompt=None,show_error_message=True,error_style='stop',error_title=None,error=None,rule_id=None,operation_id=None):
        """Create or update a native data validation rule on one or more 1-based cell rectangles."""
        extras=dict(
            ranges=ranges,
            type=rule_type,
            allow_blank=allow_blank,
            show_dropdown=show_dropdown,
            show_input_message=show_input_message,
            show_error_message=show_error_message,
            error_style=error_style,
        )
        if operator is not None:extras['operator']=operator
        if formula1 is not None:extras['formula1']=formula1
        if formula2 is not None:extras['formula2']=formula2
        if anchor is not None:extras['anchor']=anchor
        if prompt_title is not None:extras['prompt_title']=prompt_title
        if prompt is not None:extras['prompt']=prompt
        if error_title is not None:extras['error_title']=error_title
        if error is not None:extras['error']=error
        if rule_id is not None:extras['id']=rule_id
        return self.apply('validation_set',sheet,operation_id,**extras)

    def delete_validation(self,*,sheet='Sheet1',rule_id=None,r1=None,c1=None,r2=None,c2=None,operation_id=None):
        """Delete a data validation rule by UUID or clear validation from a 1-based cell rectangle."""
        coords=(r1,c1,r2,c2)
        has_rect=any(v is not None for v in coords)
        if rule_id is not None and has_rect:
            raise ValueError('delete_validation accepts either rule_id or r1/c1/r2/c2, not both')
        if rule_id is None and not has_rect:
            raise ValueError('delete_validation requires either rule_id or r1/c1/r2/c2')
        if has_rect:
            if None in coords:
                raise ValueError('delete_validation range requires all of r1, c1, r2 and c2')
            return self.apply('validation_delete',sheet,operation_id,r1=r1,c1=c1,r2=r2,c2=c2)
        return self.apply('validation_delete',sheet,operation_id,id=rule_id)

    def charts(self,sheet=None,chart_id=None):
        self._ensure_open()
        scope=dict(**(dict(sheet=sheet) if sheet is not None else {}),**(dict(chart_id=chart_id) if chart_id is not None else {}))
        return self.client.request(self.base+'/charts',dict(expected_state=self.state,**scope))['charts']

    def create_chart(self,spec,*,sheet='Sheet1',name=None,anchor=None,offset=None,size=None,operation_id=None):
        placement={key:value for key,value in (('name',name),('anchor',anchor),('offset',offset),('size',size)) if value is not None}
        return self.apply('chart_create',sheet,operation_id,spec=spec,**placement)

    def update_chart(self,chart_id,*,operation_id=None,**changes):
        return self.apply('chart_update',operation_id=operation_id,chart_id=chart_id,**changes)

    def delete_chart(self,chart_id,*,operation_id=None):
        return self.apply('chart_delete',operation_id=operation_id,chart_id=chart_id)

    def suggest_chart(self,sheet='Sheet1',*,r1=None,c1=None,r2=None,c2=None,table=None,view=None,type='column'):
        """Suggest a chart for a rectangle, a table or a view. create_chart() takes the spec of the answer."""
        self._ensure_open()
        if view is not None:
            with self.open_view(view) as job:return self.client.request(self.base+'/charts/suggest',dict(expected_state=self.state,job_id=job['job_id'],type=type))
        if table is not None:return self.client.request(self.base+'/charts/suggest',dict(expected_state=self.state,table=table,type=type))
        if None in (r1,c1,r2,c2):raise ValueError('suggest_chart requires table, view, or all of r1, c1, r2 and c2')
        return self.client.request(self.base+'/charts/suggest',dict(expected_state=self.state,sheet=sheet,r1=r1,c1=c1,r2=r2,c2=c2,type=type))

    def chart_job(self,chart_id,kind,*,width=None,height=None,job_id=None):
        self._ensure_open()
        size={key:value for key,value in (('width',width),('height',height)) if value is not None}
        return self.client.request(self.base+'/charts/jobs',dict(job_id=job_id or str(uuid.uuid4()),expected_state=self.state,chart_id=chart_id,kind=kind,**size))

    def chart_job_status(self,job_id,action=None):
        self._ensure_open()
        if action not in (None,'cancel','release'):raise ValueError('Unknown chart job action')
        return self.client.request(self.base+'/charts/jobs/'+quote(job_id,safe='')+('/'+action if action else ''),{} if action else None)

    def _chart_result(self,job,timeout):
        job_id=job['job_id']
        try:
            deadline=time.monotonic()+timeout
            while job['status']=='running':
                if time.monotonic()>=deadline:
                    # Cancel can return while the worker is still running, and a running job cannot be
                    # released: wait for it to stop so the release below frees its slot.
                    try:
                        job=self.chart_job_status(job_id,'cancel')
                        for _ in range(100):
                            if job.get('status')!='running':break
                            time.sleep(.02);job=self.chart_job_status(job_id)
                    except (APIError,OSError):pass
                    raise TimeoutError('Chart job did not finish within %s seconds'%timeout)
                time.sleep(.05)
                job=self.chart_job_status(job_id)
            if job['status']=='completed':return job['result']
            if job['status']=='stale':raise APIError(409,{'code':'STALE_STATE','message':'The workbook changed while the chart job ran; resolve or render again','outcome':'rejected'})
            error=job.get('error') or {'code':'CHART_JOB_'+str(job['status']).upper(),'message':'Chart job '+str(job['status']),'outcome':'rejected'}
            raise APIError(error.get('http_status',409),error)
        finally:
            try:self.chart_job_status(job_id,'release')
            except (APIError,OSError):pass

    def resolve_chart(self,chart_id,*,timeout=30):
        return self._chart_result(self.chart_job(chart_id,'resolve'),timeout)

    def render_chart(self,chart_id,width,height,*,timeout=30):
        return self._chart_result(self.chart_job(chart_id,'render',width=width,height=height),timeout)

    def save_binding(self,event,scope,module,function,*,fingerprint,required=True,binding_id=None,operation_id=None):
        return self.apply('binding_save',event=event,scope=scope,module=module,function=function,required=required,fingerprint=fingerprint,operation_id=operation_id,**(dict(binding_id=binding_id) if binding_id is not None else {}))

    def delete_binding(self,binding_id,*,fingerprint,operation_id=None):
        return self.apply('binding_delete',binding_id=binding_id,fingerprint=fingerprint,operation_id=operation_id)

    def run_macro(self,module,macro,*,fingerprint,arguments=None,operation_id=None):
        return self.apply('macro_run',module=module,macro=macro,fingerprint=fingerprint,arguments={} if arguments is None else arguments,operation_id=operation_id,label='Macro '+module+'.'+macro)

    def tables(self):
        self._ensure_open()
        return self.client.request(self.base+'/tables',dict(expected_state=self.state))

    def create_table(self,name,columns):
        return self.apply('table_create',name=name,columns=columns)

    def drop_table(self,table,*,allow_data_loss=False):
        return self.apply('table_drop',table=table,allow_data_loss=allow_data_loss)

    def preview_table_schema(self,table,columns,**options):
        self._ensure_open()
        return self.client.request(self.base+'/tables/schema-preview',dict(table=table,columns=columns,expected_state=self.state,**options))

    def alter_table(self,preview):
        if preview.get('can_apply') is not True:raise ValueError('Correct schema conversion issues before Apply')
        return self.apply('table_schema',**preview['source_request'],review_digest=preview['review_digest'],expected_state=preview['state'])

    def preview_table(self,name,sheet='Sheet1',**scope):
        self._ensure_open()
        return self.client.request(self.base+'/tables/preview',dict(name=name,sheet=sheet,expected_state=self.state,**scope))

    def promote_table(self,preview):
        if preview.get('can_create') is not True:raise ValueError('Correct table conversion issues before Apply')
        source=dict(preview['source_request']);sheet=source.pop('sheet')
        return self.apply('table_promote',sheet,**source,columns=preview['columns'],preview_clock=preview['preview_clock'],
                          review_digest=preview['review_digest'],expected_state=preview['state'])

    def read_table(self,table,**scope):
        self._ensure_open()
        return self.client.request(self.base+'/tables/read',dict(table=table,expected_state=self.state,**scope))

    def create_relationship(self,name,parent_table,parent_column,child_table,child_column,**rules):
        return self.apply('relationship_create',name=name,parent_table=parent_table,parent_column=parent_column,child_table=child_table,child_column=child_column,**rules)

    def drop_relationship(self,relationship):return self.apply('relationship_drop',relationship=relationship)

    def inspect_relationships(self):
        self._ensure_open()
        return self.client.request(self.base+'/relationships/inspect',dict(expected_state=self.state))

    def preview_orphan_repair(self,relationship,mode,**targets):
        self._ensure_open()
        return self.client.request(self.base+'/relationships/repair-preview',dict(relationship=relationship,mode=mode,expected_state=self.state,**targets))

    def apply_orphan_repair(self,preview):
        operation=dict(preview['operation']);operation.pop('action',None)
        return self.apply('table_repair',**operation,review_digest=preview['review_digest'],expected_state=preview['state'])

    def create_index(self,table,name,columns,*,unique=False):
        return self.apply('index_create',table=table,name=name,columns=columns,unique=unique)

    def drop_index(self,index):return self.apply('index_drop',index=index)

    def cancel_operation(self, operation, *, request_timeout=REQUEST_SECONDS):
        """Request cooperative cancellation; check status or the durable receipt for the final outcome."""
        self._ensure_open()
        return self.client.request(self.base+'/operations/'+quote(operation,safe='')+'/cancel',{},
                                   **({} if request_timeout == REQUEST_SECONDS else {"timeout": request_timeout}))

    def operation_status(self, operation_id, *, request_timeout=REQUEST_SECONDS):
        """Observe a large structural operation. Use outcome() to reconcile a pending write."""
        self._ensure_open()
        result = self.client.request(self.base + "/operations/" + quote(operation_id, safe="") + "/status",
                                     **({} if request_timeout == REQUEST_SECONDS else {"timeout": request_timeout}))
        self._validate_operation_status(result, operation_id)
        return result

    def insert_records(self,table,rows):
        return self.apply('table_insert',table=table,rows=rows,label='Insert records')

    def update_records(self,table,edits):
        return self.apply('table_update',table=table,edits=edits,label='Edit records')

    def delete_records(self,table,record_ids):
        return self.apply('table_delete',table=table,record_ids=record_ids,label='Delete records')

    def preview_record_edits(self,table,action,**options):
        self._ensure_open()
        return self.client.request(self.base+'/tables/edit-preview',dict(table=table,action=action,expected_state=self.state,**options))

    def apply_record_preview(self,preview):
        if preview.get('can_apply') is not True:raise ValueError('Correct record conversion errors before Apply')
        request=dict(preview['operation']);action=request.pop('action')
        return self.apply(action,**request,expected_state=preview['state'],review_digest=preview['review_digest'])

    def records(self,identifier,sheet='Sheet1',**criteria):
        self._ensure_open()
        return self.client.request(self.base+'/records/read',dict(id=identifier,sheet=sheet,expected_state=self.state,**criteria))

    def copy_records(self,identifier,sheet='Sheet1',**criteria):
        self._ensure_open()
        return self.client.request(self.base+'/records/copy',dict(id=identifier,sheet=sheet,expected_state=self.state,**criteria))

    def edit_records(self,identifier,record_ids,sheet='Sheet1',**arguments):
        return self.apply('list_edit',sheet,id=identifier,record_ids=record_ids,**arguments)

    def export_records(self,identifier,format='xlsx',sheet='Sheet1',**criteria):
        self._ensure_open()
        if format not in ('xlsx','ods'):raise ValueError('Choose XLSX or ODS')
        return self.client.request(self.base+'/records/export/'+format,dict(id=identifier,sheet=sheet,expected_state=self.state,**criteria))

    def reconcile_list(self,identifier,mode,sheet='Sheet1'):
        return self.apply('list_reconcile',sheet,id=identifier,mode=mode)

    def metadata(self,sheet='Sheet1'):
        self._ensure_open()
        return self.client.request(self.base+'/metadata/read',dict(sheet=sheet,expected_state=self.state))

    def set_metadata(self,namespace,identifier,payload,sheet='Sheet1',*,operation_id=None):
        return self.apply('metadata_set',sheet,operation_id,namespace=namespace,id=identifier,payload=payload)

    def merges(self,sheet='Sheet1',*,r1=None,c1=None,r2=None,c2=None):
        self._ensure_open()
        body=dict(sheet=sheet,expected_state=self.state)
        coords=(r1,c1,r2,c2)
        if any(v is not None for v in coords):
            if None in coords:
                raise ValueError('merges filter requires all of r1, c1, r2 and c2')
            body.update(r1=r1,c1=c1,r2=r2,c2=c2)
        return self.client.request(self.base+'/merges',body)

    def merge_cells(self,r1,c1,r2,c2,sheet='Sheet1',*,confirm_discard=False,center=False,operation_id=None):
        return self.apply('merge_cells',sheet,operation_id,r1=r1,c1=c1,r2=r2,c2=c2,confirm_discard=confirm_discard,center=center)

    def unmerge_cells(self,r1,c1,r2,c2,sheet='Sheet1',*,operation_id=None):
        return self.apply('unmerge_cells',sheet,operation_id,r1=r1,c1=c1,r2=r2,c2=c2)

    def set_sheet_properties(self,sheet,*,visibility=_UNSET,tab_color=_UNSET,operation_id=None):
        self._ensure_open()
        fields={}
        if visibility is not _UNSET:
            fields['visibility']=visibility
        if tab_color is not _UNSET:
            fields['tab_color']=tab_color
        if not fields:
            raise ValueError('set_sheet_properties requires visibility and/or tab_color')
        return self.apply('sheet_properties_set',sheet,operation_id,**fields)

    def get_presentation(self,sheet='Sheet1'):
        for item in self.metadata(sheet).get('objects',()):
            if item.get('namespace')=='presentation' and item.get('id')=='view':
                return dict(item['payload'])
        return {}

    def set_presentation(self,payload,sheet='Sheet1',*,operation_id=None):
        return self.set_metadata('presentation','view',payload,sheet,operation_id=operation_id)

    def sheet_styles(self,sheet='Sheet1'):
        self._ensure_open()
        return self.client.request(self.base+'/sheet-styles',dict(sheet=sheet,expected_state=self.state))

    def set_sheet_styles(self,axis,ranges,style=None,sheet='Sheet1',*,replace_style=False,operation_id=None):
        self._ensure_open()
        return self.apply('sheet_styles_set',sheet,operation_id,axis=axis,ranges=ranges,style=style or {},replace_style=replace_style)

    def calculation(self,job_id,action=None):
        self._ensure_open()
        if action not in (None,'cancel','release'):raise ValueError('Unknown calculation action')
        return self.client.request(self.base+'/calculation/jobs/'+quote(job_id,safe='')+('/'+action if action else ''),{} if action else None)

    def run_query(self,sql,*,parameters=None,values=None,job_id=None):
        self._ensure_open()
        return self.client.request(self.base+'/queries/jobs',dict(sql=sql,parameters=parameters or [],values=values or {},job_id=job_id or str(uuid.uuid4()),expected_state=self.state))

    def preview_query(self,name,sql,*,parameters=None,defaults=None,query=None):
        self._ensure_open()
        return self.client.request(self.base+'/queries/preview',dict(name=name,sql=sql,parameters=parameters or [],defaults=defaults or {},expected_state=self.state,**({'query':query} if query else {})))

    def sql_preview(self,sql,*,parameters=(),values=None,sample_limit=20):
        """Dry-run managed SQL DML inside a rolled-back savepoint.

        Never commits and never runs Python rules or event bindings; those run on
        sql_execute. Pass the returned review_digest to sql_execute to apply
        exactly the reviewed statement against the reviewed state.
        """
        self._ensure_open()
        return self.client.request(self.base+'/sql/preview',dict(expected_state=self.state,sql=sql,parameters=list(parameters),values=values or {},sample_limit=sample_limit))

    def sql_execute(self,sql,*,parameters=(),values=None,review_digest=None,operation_id=None,label=None):
        """Apply one managed SQL DML statement as an atomic, undoable operation."""
        extra={}
        if review_digest is not None:extra['review_digest']=review_digest
        if label is not None:extra['label']=label
        return self.apply('sql_execute',None,operation_id,sql=sql,parameters=list(parameters),values=values or {},**extra)

    def save_query(self,preview):return self.apply('query_save',**preview['source_request'],review_digest=preview['review_digest'],expected_state=preview['state'])

    def query_definition(self,query):
        self._ensure_open()
        return self.client.request(self.base+'/queries/read',dict(query=query,expected_state=self.state))

    def rename_query(self,query,name):return self.apply('query_rename',query=query,name=name)

    def delete_query(self,query):return self.apply('query_delete',query=query)

    def run_saved_query(self,query,*,values=None,job_id=None):
        self._ensure_open()
        return self.client.request(self.base+'/queries/jobs',dict(query=query,values=values or {},job_id=job_id or str(uuid.uuid4()),expected_state=self.state))

    def export_table(self,table,format='csv',**scope):
        self._ensure_open()
        if format not in ('csv','xlsx','ods'):raise ValueError('Choose CSV, XLSX or ODS')
        return self.client.request(self.base+'/tables/export/'+format,dict(table=table,expected_state=self.state,**scope))

    def export_query(self,job_id,format='csv',**scope):
        self._ensure_open()
        if format not in ('csv','xlsx','ods'):raise ValueError('Choose CSV, XLSX or ODS')
        return self.client.request(self.base+'/queries/jobs/'+quote(job_id,safe='')+'/export/'+format,dict(expected_state=self.state,**scope))

    def publish_export(self,snapshot,path,*,overwrite=False):
        def current():
            self.refresh()
            if self.state!=snapshot.get('state'):raise ValueError('Stored inputs changed; review a fresh export before publication')
        return publish(snapshot,path,self.info['path'],current=current,overwrite=overwrite)

    def query(self,job_id,action=None,**page):
        self._ensure_open()
        if action not in (None,'page','cancel','release'):raise ValueError('Unknown query action')
        body=dict(expected_state=self.state,**page) if action=='page' else {} if action else None
        return self.client.request(self.base+'/queries/jobs/'+quote(job_id,safe='')+('/'+action if action else ''),body)

    def trace(self,row,col,direction="precedents",sheet="Sheet1"):
        self._ensure_open()
        return self.client.request(self.base+"/trace",dict(sheet=sheet,row=row,col=col,direction=direction,expected_state=self.state))

    def find(self,needle,sheet="Sheet1",**scope):
        self._ensure_open()
        return self.client.request(self.base+"/find",{"sheet":sheet,"needle":needle,"expected_state":self.state,**scope})

    def _csv_snapshot(self, route, body):
        result = self.client.request(self.base+route, body)
        if not valid_csv_snapshot(result, self.state):
            raise IntegrityError("CSV snapshot, date/time companion or workbook state did not match. Refresh and export again.")
        return result

    def export_csv(self, sheet="Sheet1", **rectangle):
        """Read a checked values-only rectangle. Keep temporal_schema with the exact UTF-8 CSV when present."""
        self._ensure_open()
        return self._csv_snapshot("/export/csv", dict(sheet=sheet, **rectangle))

    def export_list(self,format="csv",sheet=None,**criteria):
        self._ensure_open()
        if format not in ("csv","xlsx","ods"):raise ValueError("Unsupported list export format")
        body={"expected_state":self.state,**criteria}
        if sheet is not None:body["sheet"]=sheet
        elif "table_id" not in criteria:body["sheet"]="Sheet1"
        if format == "csv":
            return self._csv_snapshot("/list/export/csv", body)
        return self.client.request(self.base+"/list/export/"+format,body)

    def list_values(self,sheet=None,**criteria):
        self._ensure_open()
        body={"expected_state":self.state,**criteria}
        if sheet is not None:body["sheet"]=sheet
        elif "table_id" not in criteria:body["sheet"]="Sheet1"
        return self.client.request(self.base+"/list/values",body)

    def navigate(self,row,col,direction,sheet="Sheet1",expected_state=None):
        self._ensure_open()
        return self.client.request(self.base+"/navigate",{"sheet":sheet,"row":row,"col":col,"direction":direction,"expected_state":self.state if expected_state is None else expected_state})

    def summary(self, sheet="Sheet1", **scope):
        self._ensure_open()
        return self.client.request(self.base+"/summary",{"sheet":sheet,**scope})

    def export_spreadsheet(self, format="xlsx", **scope):
        self._ensure_open()
        if format not in ("xlsx","ods"): raise ValueError("Unsupported spreadsheet format")
        return self.client.request(self.base+"/export/"+format,scope)

    def export_spreadsheet_file(self, destination, *, format=None, overwrite=False, progress=None):
        """Export the whole workbook (formulas) with an export job and stream it to `destination`.

        The file is downloaded to a temporary sibling, checked against the job's size and SHA-256, and moved into place;
        the export is released afterwards whatever happens. Returns {path, bytes, sha256, state, report, scope_lines, report_entries, totals}."""
        self._ensure_open()
        target = Path(destination).expanduser().absolute()
        format = format or spreadsheet_format(target)
        if format not in ("xlsx", "ods"): raise ValueError("Unsupported spreadsheet format")
        check_destination(target, overwrite, self.info.get("path"))
        job = uuid.uuid4().hex
        view = self.client.start_job(self.base + "/export/" + format + "/jobs", {"job_id": job, "mode": "formulas"})
        result = self.client.finish_job(view, progress, "Export")
        try:
            if (result.get("export_id") != job or type(result.get("bytes")) is not int or result["bytes"] <= 0
                    or not isinstance(result.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", result["sha256"])
                    or not isinstance(result.get("state"), str) or not result["state"] or not _valid_export_report(result)):
                raise IntegrityError("Incomplete or inconsistent export receipt", export_id=job)
            written = self.client.download(job, target, overwrite=overwrite, expected=result, native=self.info.get("path"))
        except PublishedFileCleanupError as error:
            error.body["receipt"]["state"] = result["state"]
            raise
        finally:
            try: self.client.release_export(job)
            except (APIError, OSError, ValueError, HTTPException): pass  # Exports expire five minutes after last use.
        return {**written, **{key: result[key] for key in ("state", "report", "report_entries", "totals")}, "scope_lines": report_scope_lines(result)}

    def import_target(self):
        """Review whether stored content permits replace_empty at this workbook state."""
        self._ensure_open()
        return self.client.request(self.base+"/import/target", {"expected_state":self.state})

    def import_staged(self, summary, *, target="replace_empty", operation_id=None):
        """Apply a prepared stage's review summary as one workbook_import operation and return the receipt."""
        if summary.get("can_import") is not True:
            raise ValueError("Correct import issues and review again before Apply")
        if not summary.get("stage_id") or not summary.get("stage_digest"):
            raise ValueError("This review summary has no import stage; use import_prepared")
        if target not in ("replace_empty", "add_sheets"): raise ValueError("Choose target replace_empty or add_sheets")
        return self.apply("workbook_import", operation_id=operation_id, request_timeout=APPLY_SECONDS, stage_id=summary["stage_id"],
                          stage_digest=summary["stage_digest"], target=target, label="Import workbook")

    def import_prepared(self, preview, sheet="Sheet1"):
        if preview.get("can_import") is not True:
            raise ValueError("Correct import issues and review again before Apply")
        if preview.get("stage_id"):
            return self.import_staged(preview)
        if preview.get("scope")=="workbook":
            # The reviewed charts and defined names travel with the reviewed sheets.
            extra={}
            if preview.get("workbook_charts"): extra["charts"]=preview["workbook_charts"]
            if preview.get("workbook_names"): extra["defined_names"]=preview["workbook_names"]
            return self.apply("workbook_import",sheets=preview["workbook_sheets"],label="Import workbook",**extra)
        # The selected sheet's charts and attachments are created in the same operation as its cells.
        if not isinstance(preview.get("cells"), list):
            raise ValueError("The selection preview must contain a list of cells")
        extra={}
        for field in ("charts", "attachments"):
            if field in preview:
                if not isinstance(preview[field], list):
                    raise ValueError(f"The selection preview's {field} must be a list")
                if preview[field]:
                    extra[field]=preview[field]
        return self.apply("edit",sheet,cells=preview["cells"],label="Import spreadsheet",**extra)

    def apply(self, action, sheet="Sheet1", operation_id=None, *, request_timeout=REQUEST_SECONDS,
              progress=None, cancel_on_interrupt=False, **arguments):
        """Apply one atomic operation and return its receipt.

        For a large structural edit, pass confirm_large_structure=True with the reviewed
        expected_state and operation_id. While it runs, progress receives status dictionaries.
        cancel_on_interrupt requests cancellation on Ctrl-C and waits for the final outcome.
        """
        self._ensure_open()
        if self.pending_operation:
            if self._refresh_receipt is not None:
                raise MetadataRefreshError(self._refresh_receipt,"Refresh before sending another mutation")
            raise UnknownOutcome(self.pending_operation)
        if self.info.get("readonly"):
            raise APIError(403,{"code":"READ_ONLY","message":"Workbook is open read-only; request was not sent","outcome":"rejected"})
        operation=str(uuid.uuid4()) if operation_id is None else operation_id
        if not isinstance(operation,str) or not operation or len(operation)>100:
            raise ValueError("operation_id must be 1-100 characters of text; request was not sent")
        try:
            operation.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("operation_id must be valid Unicode text; request was not sent") from error
        request = {"action": action, "operation_id": operation,
                   "expected_state": self.state, **arguments}
        if sheet is not None:
            request["sheet"] = sheet
        # Invalid local input has no unknown network outcome.
        if len(json.dumps(request,allow_nan=False).encode())>4*1024*1024:
            raise ValueError("Request exceeds the 4 MiB limit; request was not sent")
        self.pending_operation=request["operation_id"]
        try:
            # Only a longer-running action names its own timeout; ordinary calls are sent exactly as before.
            try:
                response = self.client.request(self.base + "/operations", request,
                                               **({} if request_timeout == REQUEST_SECONDS else {"timeout": request_timeout}))
                if isinstance(response, dict) and response.get("status") == "running":
                    response = self._poll_structure(response, operation, progress)
            except KeyboardInterrupt:
                if not cancel_on_interrupt or request.get("confirm_large_structure") is not True:
                    raise
                response = self._interrupt_structure(operation)
            self.validate_receipt(response, request["operation_id"], committed=True)
        except APIError as error:
            if (error.body.get("outcome") in ("rejected","rolled_back")
                    and isinstance(error.body.get("code"), str) and error.body["code"]
                    and isinstance(error.body.get("message"), str)
                    and error.body.get("operation_id") == request["operation_id"]):
                self.pending_operation=None
                self._last_receipt=dict(error.body)
                raise
            raise UnknownOutcome(request["operation_id"],str(error)) from error
        except (OSError, ValueError, HTTPException) as error:
            raise UnknownOutcome(request["operation_id"],str(error)) from error
        self.pending_operation=None
        self.state = response["state"]
        self._last_receipt=dict(response)
        return response

    def _poll_structure(self, view, operation, progress, *, deadline=None):
        self._validate_operation_status(view, operation)
        last_phase = None
        while view["status"] == "running":
            if progress is not None and view["phase"] != last_phase:
                progress(view.copy())
            last_phase = view["phase"]
            time.sleep(.05)
            if deadline is None:
                view = self.operation_status(operation)
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise UnknownOutcome(operation, "Cancellation has not reached a terminal outcome. Inspect the original operation ID.")
                view = self.operation_status(operation, request_timeout=remaining)
        if view["status"] == "failed":
            error = view["error"]
            raise APIError(error.get("http_status", 409), error)
        return view["receipt"]

    def _interrupt_structure(self, operation):
        deadline = time.monotonic() + 5
        try:
            view = self.operation_status(operation, request_timeout=2)
            if view["status"] == "running":
                self.cancel_operation(operation, request_timeout=2)
        except (APIError, OSError, ValueError, HTTPException, KeyboardInterrupt) as error:
            raise UnknownOutcome(operation, "Interrupted before admission or cancellation could be confirmed. Inspect the original operation ID.") from error
        try:
            return self._poll_structure(view, operation, None, deadline=deadline)
        except KeyboardInterrupt as error:
            raise UnknownOutcome(operation, "Interrupted while waiting for cancellation. Inspect the original operation ID.") from error

    def set_localized(self,row,col,source,kind,locale,sheet='Sheet1'):
        converted=self.client.convert_value(source,kind,locale)
        return self.set(row,col,converted['cell']['source'],sheet,converted['cell']['kind'])

    def set(self, row, col, source, sheet="Sheet1", kind="auto"):
        """Set an explicit kind; date/time/datetime require strict civil ISO strings."""
        return self.apply("edit", sheet, cells=[{"row": row, "col": col, "source": str(source), "kind": kind}])

    def outcome(self, operation_id):
        self._ensure_open()
        if operation_id==self.pending_operation and self._refresh_receipt is not None:
            receipt=dict(self._refresh_receipt)
        else:
            try:
                receipt=self.client.request(self.base + "/operations/" + quote(operation_id, safe=""))
                self.validate_receipt(receipt, operation_id)
            except (APIError, OSError, ValueError, HTTPException) as error:
                raise UnknownOutcome(operation_id, str(error)) from error
        self._last_receipt=dict(receipt)
        if operation_id==self.pending_operation and receipt.get("outcome") in ("committed","rejected","rolled_back"):
            self._refresh_receipt=dict(receipt)
            try:
                self.refresh()
            except Exception as error:
                raise MetadataRefreshError(receipt,error) from error
        return receipt

    @staticmethod
    def validate_receipt(receipt, operation_id, committed=False):
        if not isinstance(receipt, dict) or receipt.get("operation_id") != operation_id:
            raise ValueError("Invalid operation receipt or mismatched operation ID")
        if receipt.get("outcome") == "committed":
            if not isinstance(receipt.get("state"), str) or not receipt["state"] or type(receipt.get("changed_cells")) is not int or receipt["changed_cells"] < 0:
                raise ValueError("Invalid committed operation receipt")
        elif committed or receipt.get("outcome") not in ("rejected", "rolled_back") or not isinstance(receipt.get("code"), str) or not receipt["code"] or not isinstance(receipt.get("message"), str):
            raise ValueError("Invalid operation outcome")

    @classmethod
    def _validate_operation_status(cls, view, operation_id):
        if (not isinstance(view, dict) or view.get("operation_id") != operation_id
                or view.get("status") not in ("running", "completed", "failed")
                or not isinstance(view.get("phase"), str) or not view["phase"]):
            raise ValueError("Invalid operation status or mismatched operation ID")
        if view["status"] == "completed":
            cls.validate_receipt(view.get("receipt"), operation_id, committed=True)
        elif view["status"] == "failed":
            error = view.get("error")
            if (not isinstance(error, dict) or error.get("operation_id") != operation_id
                    or not isinstance(error.get("code"), str) or not error["code"]
                    or not isinstance(error.get("message"), str)
                    or type(error.get("http_status", 409)) is not int
                    or not 400 <= error.get("http_status", 409) <= 599):
                raise ValueError("Invalid operation status error")
            if error.get("outcome") != "unknown":
                cls.validate_receipt(error, operation_id)
                if error["outcome"] == "committed":
                    raise ValueError("Committed receipt cannot be a failed operation")

    def close(self):
        if self._closed:
            return {"closed":True}
        if self.pending_operation and self._refresh_receipt is None:
            raise UnknownOutcome(self.pending_operation)
        response=self.client.request(self.base + "/close", {})
        if not isinstance(response,dict) or response.get("closed") is not True:
            raise ValueError("Invalid workbook close acknowledgement")
        self.pending_operation=None
        self._refresh_receipt=None
        self._closed=True
        return response

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, _type, error, _traceback):
        return _exit_context(self,error)


class LocalService:
    """Owns only the child service it started; external services are never stopped.

    The service also stops by itself when your program ends without close(), even if it is killed. A child that your
    program made with os.fork keeps the service running until the child ends too."""

    def __init__(self, handler=None, *, approved_code=(), owner_channel=False, isolate_interrupts=False):
        command = [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve().with_name("launch.py"))]
        from .code_approval import validate_approvals
        for key in sorted(validate_approvals(approved_code)):command += ["--approve-code",key]
        if handler:
            command += ["--handler", str(handler)]
        self.owner_channel = bool(owner_channel)
        # With either option the service stops when its standard input ends, and that pipe ends with this process.
        command.append("--owner-channel" if self.owner_channel else "--stop-with-owner")
        process_group = {}
        if isolate_interrupts:
            # The owning CLI handles terminal interrupts while its service remains available for cancellation.
            process_group = {"creationflags":subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session":True}
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8", errors="replace", **process_group)
        self.diagnostics = deque(maxlen=40)
        # Its reference to self also keeps the pipe open for a program that holds only the client.
        self._diagnostics_thread=threading.Thread(target=lambda:self.diagnostics.extend(iter(self.process.stderr.readline,"")),daemon=True)
        self._diagnostics_thread.start()
        ready = queue.Queue()
        threading.Thread(target=lambda: ready.put(self.process.stdout.readline()), daemon=True).start()
        try:
            info = json.loads(ready.get(timeout=10))
            self.client = Client(info["url"], info["token"])
        except Exception:
            self.close()
            raise RuntimeError("Local service failed to start; inspect its diagnostics and configured Python interpreter") from None

    def approve(self, key):
        """Owner-only grant: the single private line to the child's standard input."""
        from .code_approval import validate_approvals
        if not self.owner_channel:raise RuntimeError("This service was started without an owner channel")
        validate_approvals([key])
        if self.process.poll() is not None or self.process.stdin is None or self.process.stdin.closed:raise RuntimeError("The service is not running")
        try:
            self.process.stdin.write(json.dumps({"approve":key})+"\n");self.process.stdin.flush()
        except (OSError,ValueError):raise RuntimeError("The service is not running") from None

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        # Only now: the end of this pipe is a stop request too, but the service notices it later than the signal.
        try:self.process.stdin.close()
        except (OSError,ValueError):pass
        self.process.stdout.close()
        self._diagnostics_thread.join(timeout=1)
        self.process.stderr.close()

    def __enter__(self):
        return self.client

    def __exit__(self, _type, error, _traceback):
        return _exit_context(self,error)
