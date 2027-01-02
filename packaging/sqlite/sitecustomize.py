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
        from importlib.machinery import ExtensionFileLoader
        from importlib.util import spec_from_file_location
        path = sys.base_prefix + '/lib/datahorizon-sqlite/_sqlite3.so'
        # A missing file makes the import fail. Python must not use its own SQLite instead. The loader is named because Python
        # finds none for a file name that is unusual on its platform, and then goes on to the next finder.
        return spec_from_file_location(name, path, loader=ExtensionFileLoader(name, path))


sys.meta_path.insert(0, _SQLiteFinder)
