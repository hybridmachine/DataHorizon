# SPDX-License-Identifier: GPL-3.0-only
"""DataHorizon managed service and Python REST client (development preview)."""
from .sqlite_runtime import install as _install_sqlite

_install_sqlite()  # Before any other module of the package, because most of them import sqlite3.

__version__ = "0.1.0"
