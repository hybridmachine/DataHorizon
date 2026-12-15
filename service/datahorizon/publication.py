# SPDX-License-Identifier: GPL-3.0-only
"""Atomic client-side export publication with native alias and state checks."""
import base64
import os
from pathlib import Path
import tempfile

from .native_paths import check_destination


def publish(snapshot,path,native,*,current,overwrite=False):
    destination=Path(path).expanduser().absolute()
    check_destination(destination, overwrite, native)
    data=base64.b64decode(snapshot['file_base64'],validate=True)
    if not data:raise ValueError('Empty or invalid export response')
    descriptor,temporary=tempfile.mkstemp(prefix='.datahorizon-export-',dir=destination.parent)
    try:
        with os.fdopen(descriptor,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        current()
        check_destination(destination, overwrite, native)
        if overwrite:os.replace(temporary,destination)
        else:
            # Atomic no-clobber publication; a concurrent creator wins safely.
            os.link(temporary,destination);os.unlink(temporary)
        return dict(path=str(destination),bytes=len(data),state=snapshot['state'],outcome='committed')
    finally:
        try:os.unlink(temporary)
        except FileNotFoundError:pass
