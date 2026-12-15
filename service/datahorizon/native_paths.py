# SPDX-License-Identifier: GPL-3.0-only
"""Path handling shared by managed native opens, creation and backup."""

from pathlib import Path


def native_path(path, *, create=False):
    requested = Path(path).expanduser()
    if not create:
        return requested.resolve()
    # Exclusive creation must see the actual final directory entry, including
    # a dangling link. Resolve only the parent for registry and reply matching.
    requested = requested.absolute()
    return requested.parent.resolve() / requested.name
