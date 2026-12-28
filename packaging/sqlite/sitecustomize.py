# SPDX-License-Identifier: GPL-3.0-only
"""Give each program that uses the Python of the DataHorizon app the SQLite of the app, not the one inside Python.

tools/stage_runtime.py copies this file into the standard library of the runtime. Python runs it at every start.
"""
import sys


class _SQLiteFinder:
    @staticmethod
    def find_spec(name, path=None, target=None):
        if name != '_sqlite3':
            return None
        from importlib.util import spec_from_file_location
        # A missing file makes the import fail. Python must not use its own SQLite instead.
        return spec_from_file_location(name, sys.base_prefix + '/lib/datahorizon-sqlite/_sqlite3.so')


sys.meta_path.insert(0, _SQLiteFinder)
