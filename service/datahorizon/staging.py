# SPDX-License-Identifier: GPL-3.0-only
"""A private directory for uploads, import stages, exports, the workbook snapshots exports read and the parts they
assemble, with per-kind capacity and age-based expiry.

A directory the service creates is `datahorizon-<pid>-<random>` in the system temporary directory and holds an owner
marker (MARKER: a fixed magic string, the pid and the creation time). The service removes it on an orderly stop,
SIGTERM included; sweep_terminated removes, at the next start, only such directories whose marker names a process
that is no longer running. A directory without the marker, a caller-supplied root and anything whose owner is in
doubt are never touched."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading
import time

from .engine import require

# A "part" is the body of an ODS export's content.xml, written before it is assembled into the export file.
SUFFIXES = {"upload": ".upload", "stage": ".stage", "export": ".export", "snapshot": ".snapshot", "part": ".part"}
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}")
SIDE_FILES = ("-journal", "-wal", "-shm")
MARKER = ".datahorizon-staging"
MAGIC = "datahorizon-staging-v1"
MARKER_BYTES = 4096
# tempfile.mkdtemp names: the prefix, then its random part of lower-case letters, digits and underscores.
OWNED_NAME = re.compile(r"datahorizon-([1-9][0-9]{0,9})-[a-z0-9_]{1,32}")


def _write_marker(root):
    record = json.dumps({"magic": MAGIC, "pid": os.getpid(), "created": time.time()}).encode()
    descriptor = os.open(root/MARKER, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as marker: marker.write(record)


def _owner(directory, pid):
    """The marker of `directory` when it is this project's and records `pid`, else None (never raises)."""
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid()): return None
        marker = directory/MARKER
        details = marker.lstat()
        if not stat.S_ISREG(details.st_mode) or details.st_size > MARKER_BYTES: return None
        owner = json.loads(marker.read_bytes())
    except (OSError, ValueError):
        return None
    if (not isinstance(owner, dict) or owner.get("magic") != MAGIC or type(owner.get("pid")) is not int or owner["pid"] != pid
            or type(owner.get("created")) not in (int, float)): return None
    return owner


def sweep_terminated(root=None):
    """Remove the staging directories that services no longer running left in `root` (by default the system temporary
    directory); return how many were removed.

    Only a directory named like one Staging creates, owned by this user, holding this project's marker for the pid in
    its name, whose process is not running is removed. A live pid is left even if it now belongs to another program:
    when the owner is in doubt, the directory stays."""
    from .query_storage import alive
    base = Path(root) if root is not None else Path(tempfile.gettempdir())
    removed = 0
    try: candidates = list(base.glob("datahorizon-*"))
    except OSError: return 0
    for directory in candidates:
        match = OWNED_NAME.fullmatch(directory.name)
        if match is None: continue
        pid = int(match[1])
        if pid == os.getpid(): continue
        try:
            # Leave a live service's marker unopened: on Windows even a brief read makes its own cleanup fail.
            if alive(pid) or _owner(directory, pid) is None: continue
            shutil.rmtree(directory)
            removed += 1
        except OSError:
            continue
    return removed


class Staging:
    """Retention counts from last access: `path()` and `touch()` refresh an entry's modification time, so an
    entry in use is not swept. Files are named `<kind>-<identifier><suffix>`; the identifier is the only caller-controlled path part."""

    def __init__(self, root=None, *, capacity=4, retention=900):
        require(type(capacity) is int and capacity >= 1, "INVALID_ARGUMENT", "Staging capacity must be a positive integer")
        self.capacity, self.retention = capacity, retention
        self._lock = threading.RLock()
        if root is None:
            self.root = Path(tempfile.mkdtemp(prefix=f"datahorizon-{os.getpid()}-"))
            self._owned = True
            try: _write_marker(self.root)
            except BaseException:
                shutil.rmtree(self.root, ignore_errors=True)
                raise
        else:
            self.root = Path(root)
            self._owned = not self.root.exists()
            if self._owned:
                self.root.mkdir(mode=0o700, parents=True)
            else:
                info = self.root.lstat()
                if (not stat.S_ISDIR(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid())
                        or (os.name != "nt" and info.st_mode & 0o022)):  # Windows reports no access rights here
                    raise ValueError("A supplied staging root must be a directory owned by the current user "
                                     "and not group- or world-writable")
        if self._owned:
            os.chmod(self.root, 0o700)
        # Only live reservations belong to this service. A completed upload
        # also records the SHA-256 returned by PUT for subsequent preparation.
        self._created = {}
        self._pinned = {}
        self._closed = False

    def _file(self, kind, identifier):
        require(kind in SUFFIXES, "INVALID_ARGUMENT", "Staging kind must be upload, stage, export, snapshot or part")
        require(isinstance(identifier, str) and IDENTIFIER.fullmatch(identifier), "INVALID_JOB",
                "Identifier needs 1–64 ASCII letters, digits, _ or -")
        return self.root/f"{kind}-{identifier}{SUFFIXES[kind]}"

    def _entries(self, kind):
        prefix, suffix = kind+"-", SUFFIXES[kind]
        return [p for p in self.root.iterdir() if p.name.startswith(prefix) and p.name.endswith(suffix)]

    def new(self, kind, identifier):
        """Reserve `identifier` by creating an empty private file; return its path."""
        with self._lock:
            # A late handler must not create a file in a directory that is being removed.
            require(not self._closed, "SERVICE_STOPPING", "The service is stopping; nothing more can be staged", 503)
            path = self._file(kind, identifier)
            self.sweep()
            require(not path.exists() and not path.is_symlink(), "JOB_CONFLICT", "That staging entry already exists", 409)
            require(len(self._entries(kind)) < self.capacity, "JOB_LIMIT",
                    f"At most {self.capacity} {kind} entries can be staged at once; release one first", 409)
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            self._created[path.name] = None
            return path

    def finish_upload(self, identifier, digest):
        """Publish a complete transfer only after its output file has closed successfully."""
        with self._lock:
            path = self._file("upload", identifier)
            require(path in self._pinned and path.name in self._created,
                    "JOB_NOT_FOUND", "Upload reservation is unavailable", 404)
            self._created[path.name] = digest

    def completed_upload(self, identifier):
        with self._lock:
            path = self._file("upload", identifier)
            digest = self._created.get(path.name)
            require(digest is not None, "JOB_NOT_FOUND", "No completed upload has that ID", 404)
            return self.path("upload", identifier), digest

    def path(self, kind, identifier):
        with self._lock:
            path = self._file(kind, identifier)
            require(path.is_file() and not path.is_symlink(), "JOB_NOT_FOUND", "Staging entry is unavailable", 404)
            self._touch(path)
            return path

    def touch(self, kind, identifier):
        """Mark an entry as in use, restarting its retention period."""
        with self._lock:
            path = self._file(kind, identifier)
            require(path.is_file() and not path.is_symlink(), "JOB_NOT_FOUND", "Staging entry is unavailable", 404)
            self._touch(path)

    @contextmanager
    def pin(self, kind, identifier, *, create=False):
        """Exclude a file from sweeps through the last concurrent use."""
        with self._lock:
            path = self.new(kind, identifier) if create else self.path(kind, identifier)
            self._pinned[path] = self._pinned.get(path, 0)+1
        try:
            yield path
        finally:
            with self._lock:
                self._pinned[path] -= 1
                if not self._pinned[path]: del self._pinned[path]

    def _touch(self, path):
        # Only Apply uses mtime to detect a replacement before cleanup.
        if path.suffix == SUFFIXES["stage"] and path in self._pinned: return
        try: os.utime(path)
        except FileNotFoundError: pass

    def release(self, kind, identifier):
        with self._lock:
            path = self._file(kind, identifier)
            try: self._remove(path)
            except PermissionError:
                # Windows does not delete a file that is still being read; elsewhere the reader keeps its bytes.
                require(os.name != "nt", "JOB_CONFLICT", "That staging entry is still in use; retry when its job finishes", 409)
                raise

    def _remove(self, path):
        path.unlink(missing_ok=True)
        self._created.pop(path.name, None)
        for side in SIDE_FILES:
            path.with_name(path.name+side).unlink(missing_ok=True)

    def sweep(self):
        """Delete entries whose modification time is older than the retention; return how many were removed."""
        removed, cutoff = 0, time.time()-self.retention
        with self._lock:
            for kind in SUFFIXES:
                for path in self._entries(kind):
                    try:
                        if path not in self._pinned and path.lstat().st_mtime < cutoff:
                            if path.name in self._created:
                                self._remove(path)
                            else:
                                path.unlink()
                            removed += 1
                    except FileNotFoundError:
                        pass
        return removed

    def close(self):
        with self._lock:
            if self._closed: return
            self._closed = True
            if self._owned:
                shutil.rmtree(self.root, ignore_errors=True)
            else:
                for name in self._created:
                    for side in ("", *SIDE_FILES):
                        (self.root/(name+side)).unlink(missing_ok=True)

    def __enter__(self): return self

    def __exit__(self, *exc): self.close()
