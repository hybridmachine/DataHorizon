# SPDX-License-Identifier: GPL-3.0-only
"""Use the SQLite that an installed app carries, before anything imports ``sqlite3``.

The Python of the app has SQLite compiled into it, and ``tools/build_sqlite.py`` adds a newer one as a module next to the
standard library. Two running copies in one process can break each other's file locks. So this one is registered first, and
Python then never starts its own. The package calls ``install`` before any other import, in the service, the CLI and workers.
The start file ``packaging/sqlite/sitecustomize.py`` does the same for programs that import ``sqlite3`` first, but it checks nothing.
"""
import os
import sys

FOLDER = os.path.join('lib', 'datahorizon-sqlite')


def _refuse(problem):
    return RuntimeError(f'The SQLite of this DataHorizon installation {problem}. Install the app again.')


def _named_version():
    """The SQLite version that the runtime of an app was staged with, or None for any other Python."""
    try:
        with open(os.path.join(sys.base_prefix, 'DATAHORIZON-RUNTIME.json'), encoding='utf-8') as stream:
            import json  # After the file was found, so that other programs do not pay for it.
            record = json.load(stream)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise _refuse('is incomplete') from error
    return record.get('sqlite_version') if isinstance(record, dict) else None


def install():
    """Register the module of this interpreter and return its SQLite version, or None if the interpreter has none.

    Raises RuntimeError instead of using another SQLite when the module is damaged, missing or came too late.
    """
    folder = os.path.join(sys.base_prefix, FOLDER)
    if not os.path.isdir(folder):
        named = _named_version()
        if named is None:
            return None
        raise _refuse(f'must be {named} and is missing')
    # Only an installed app gets here, so other programs do not pay for these imports.
    import hashlib
    import importlib.machinery
    import importlib.util
    import json
    path = os.path.join(folder, '_sqlite3.so')
    try:
        with open(os.path.join(folder, 'manifest.json'), encoding='utf-8') as stream:
            manifest = json.load(stream)
        version, expected = manifest['sqlite_version'], manifest['sha256']
        with open(path, 'rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise _refuse('is incomplete') from error
    if digest != expected:
        raise _refuse('differs from its manifest')
    module = sys.modules.get('_sqlite3')
    if module is None:
        # With its loader named, a file name that is unusual on this platform is an ImportError like any other bad file.
        spec = importlib.util.spec_from_file_location('_sqlite3', path, loader=importlib.machinery.ExtensionFileLoader('_sqlite3', path))
        try:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except ImportError as error:
            raise _refuse('cannot be loaded') from error
    elif os.path.realpath(getattr(module, '__file__', None) or '') != os.path.realpath(path):
        raise RuntimeError('Python has already loaded another SQLite. Import datahorizon before sqlite3.')
    if module.sqlite_version != version:
        raise _refuse(f'is {module.sqlite_version}, and its manifest names {version}')
    sys.modules['_sqlite3'] = module
    return version
