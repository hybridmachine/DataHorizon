# SPDX-License-Identifier: GPL-3.0-only
"""Path handling shared by managed native opens, creation and backup."""

import os
from pathlib import Path


SQLITE_COMPANIONS = ("-journal", "-wal", "-shm")


def native_path(path, *, create=False):
    requested = Path(path).expanduser()
    if not create:
        return requested.resolve()
    # Exclusive creation must see the actual final directory entry, including
    # a dangling link. Resolve only the parent for registry and reply matching.
    requested = requested.absolute()
    return requested.parent.resolve() / requested.name


def companion_paths(path):
    for suffix in SQLITE_COMPANIONS:
        yield path.parent / (path.name + suffix)


def companion_base(path):
    for suffix in SQLITE_COMPANIONS:
        if len(path.name) > len(suffix) and path.name.lower().endswith(suffix):
            return path.with_name(path.name[:-len(suffix)])
    return None


def _same_file(left, right):
    if left == right:
        return True
    try:
        return left.samefile(right)
    except FileNotFoundError:
        return False


def conflicts_with_native(destination, native):
    """Protect both the directory entry and the file an output link denotes."""
    target = native_path(destination, create=True)
    outputs = {target, target.resolve()}
    for source in {native_path(native, create=True), native_path(native)}:
        for entry in (source, *companion_paths(source)):
            if entry in outputs or _same_file(target, entry):
                return True
        # A missing journal has no inode. Compare its base to account for
        # alternative spellings on case-insensitive volumes and linked files.
        for output in outputs:
            base = companion_base(output)
            if base is not None and _same_file(base, source):
                return True
    return False


def check_destination(target, overwrite, native=None):
    if native is not None and conflicts_with_native(target, native):
        raise ValueError("Export destination identifies the native workbook or one of its SQLite recovery files")
    if os.path.lexists(target) and not overwrite:
        raise FileExistsError(f"Destination {target} exists; explicitly enable overwrite")
