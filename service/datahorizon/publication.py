# SPDX-License-Identifier: GPL-3.0-only
"""Atomic client-side export publication with native alias and state checks."""
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile

from .native_paths import check_destination


class PublishedFileCleanupError(OSError):
    """The destination was published, but its temporary hard link may remain."""

    def __init__(self, receipt, temporary, cause):
        super().__init__(f"File published. Could not remove its temporary link: {cause}")
        self.body = dict(code="CLEANUP_FAILED", phase="cleanup", message=str(self),
                         outcome="committed", path=receipt["path"], temporary_path=str(temporary),
                         receipt=dict(receipt, outcome="committed"))


def _file_mode(target, overwrite):
    if overwrite:
        try:
            # Preserve ordinary access permissions, never privilege bits.
            return target.stat().st_mode & 0o777
        except FileNotFoundError:
            pass
    # Let the OS apply the current umask without changing process-wide
    # permissions. An empty directory inside a private parent exposes the
    # masked read/write bits without creating another file to unlink.
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        probe = Path(directory) / "mode"
        probe.mkdir(mode=0o777)
        return probe.stat().st_mode & 0o666


def _remove_owned(temporary, identity):
    try:
        if os.path.samestat(temporary.lstat(), identity):
            temporary.unlink()
    except FileNotFoundError:
        pass


def publish_file(temporary, target, overwrite, *, ordinary_mode=True, receipt=None, expected=None):
    """Publish a completed temporary sibling. Never remove a reused name."""
    temporary, target = Path(temporary), Path(target)
    identity = temporary.lstat()
    if expected is not None and not os.path.samestat(identity, expected):
        raise OSError(f"The temporary export file was replaced at {temporary}")
    if ordinary_mode:
        temporary.chmod(_file_mode(target, overwrite))
    if overwrite:
        os.replace(temporary, target)
        # The name is free for immediate reuse by another writer.
        return
    try:
        os.link(temporary, target)
    except FileExistsError:
        raise FileExistsError(f"Destination {target} exists; explicitly enable overwrite") from None
    # The link has committed. Cleanup failures cannot reject the output.
    try:
        _remove_owned(temporary, identity)
    except OSError as cleanup:
        confirmed = receipt or dict(path=str(target), bytes=identity.st_size)
        raise PublishedFileCleanupError(confirmed, temporary, cleanup) from cleanup


@contextmanager
def staged_file(target, prefix, receipt, *, overwrite=False, before_publish=None, ordinary_mode=False):
    """Write a temporary sibling and publish only after validation and close."""
    descriptor, name = tempfile.mkstemp(prefix=prefix, dir=target.parent)
    temporary = Path(name)
    identity = None
    try:
        with os.fdopen(descriptor, "wb") as stream:
            identity = os.fstat(stream.fileno())
            if not identity.st_ino:
                raise OSError(f"Cannot identify the temporary export file at {temporary}")
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        if before_publish is not None:
            before_publish()
        publish_file(temporary, target, overwrite, ordinary_mode=ordinary_mode, receipt=receipt, expected=identity)
    except PublishedFileCleanupError:
        raise
    except BaseException as error:
        if identity is not None and identity.st_ino:
            try:
                _remove_owned(temporary, identity)
            except OSError as cleanup:
                error.cleanup_errors = [*getattr(error, "cleanup_errors", []),
                                        dict(code="CLEANUP_FAILED", phase="cleanup", message=str(cleanup),
                                             temporary_path=str(temporary))]
        raise


def publish(snapshot, path, native, *, current, overwrite=False):
    destination = Path(path).expanduser().absolute()
    check_destination(destination, overwrite, native)
    data = base64.b64decode(snapshot["file_base64"], validate=True)
    if not data:
        raise ValueError("Empty or invalid export response")
    receipt = dict(path=str(destination), bytes=len(data), state=snapshot["state"], outcome="committed")

    def check():
        current()
        check_destination(destination, overwrite, native)

    with staged_file(destination, ".datahorizon-export-", receipt, overwrite=overwrite, before_publish=check) as stream:
        stream.write(data)
    return receipt
