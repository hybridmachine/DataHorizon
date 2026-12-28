# SPDX-License-Identifier: GPL-3.0-only
"""Build Python's own _sqlite3 module with a newer SQLite, for the bundled macOS runtime.

Both source archives are verified before they are opened. Only the sources of the module and SQLite itself are
extracted and compiled. Nothing from the archives or the runtime is run.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

MANIFEST = Path(__file__).resolve().parents[1] / 'packaging/sqlite/macos-arm64.json'
FOLDER = Path('lib/datahorizon-sqlite')
MODULE = '_sqlite3.so'


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def record(folder, version):
    """Write the manifest that `datahorizon.sqlite_runtime` compares with the module at every start."""
    result = {'sqlite_version': version, 'sha256': sha256(folder / MODULE)}
    (folder / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result


def recorded(folder):
    """The manifest of a module that still has the recorded content."""
    result = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    if sha256(folder / MODULE) != result['sha256']:
        raise ValueError('The SQLite module differs from its manifest')
    return result


def _output(*command):
    return subprocess.run([str(part) for part in command], check=True, capture_output=True, text=True).stdout


def check_module(path, minimum):
    """Refuse a module that another Mac cannot load, or that shares symbols with the SQLite inside Python."""
    if _output('lipo', '-archs', path).split() != ['arm64']:
        raise ValueError('The SQLite module is not built for arm64')
    details = _output('otool', '-l', path)
    if re.findall(r'\bminos (\S+)', details) != [minimum] or 'LC_RPATH' in details:
        raise ValueError(f'The SQLite module needs another version of macOS than {minimum}, or has a search path')
    libraries = [line.split(' (compat')[0].strip() for line in _output('otool', '-L', path).splitlines()[1:]]
    if libraries != ['/usr/lib/libSystem.B.dylib']:
        raise ValueError('The SQLite module needs other libraries: ' + ', '.join(libraries))
    exports = [line.split()[-1] for line in _output('nm', '-gU', path).splitlines() if line.strip()]
    if exports != ['_PyInit__sqlite3']:
        raise ValueError('The SQLite module exports more than its start function: ' + ', '.join(exports[:5]))


def _headers(runtime, version):
    include = runtime / 'include' / ('python' + version.rpartition('.')[0])
    try:
        found = re.search(r'#define PY_VERSION\s+"([^"]+)"', (include / 'patchlevel.h').read_text(encoding='utf-8'))
    except OSError:
        found = None
    # The module uses internal structures of Python, which can change between patch releases.
    if not found or found[1] != version:
        raise ValueError(f'The runtime does not have the C headers of Python {version}')
    return include


def _extract(sqlite, cpython, pinned, work):
    with zipfile.ZipFile(sqlite) as archive:
        for name in ('sqlite3.c', 'sqlite3.h'):
            member = next((m for m in archive.namelist() if re.fullmatch(r'sqlite-amalgamation-\d+/' + re.escape(name), m)), None)
            if member is None:
                raise ValueError('The SQLite archive has no ' + name)
            (work / name).write_bytes(archive.read(member))
    version = re.search(r'#define SQLITE_VERSION\s+"([^"]+)"', (work / 'sqlite3.h').read_text(encoding='utf-8'))
    if not version or version[1] != pinned['sqlite_version']:
        raise ValueError(f"The SQLite archive does not hold version {pinned['sqlite_version']}")
    prefix = f"Python-{pinned['python_version']}/Modules/_sqlite/"
    with tarfile.open(cpython, 'r:xz') as archive:
        archive.extractall(work, members=[m for m in archive if m.name.startswith(prefix)], filter='data')
    return work / prefix


def build(runtime, sqlite, cpython, manifest=MANIFEST):
    pinned = json.loads(Path(manifest).read_text(encoding='utf-8'))
    runtime = Path(runtime).resolve()
    folder = runtime / FOLDER
    if folder.exists():
        raise ValueError('The runtime already has a SQLite module; use a newly staged runtime')
    include = _headers(runtime, pinned['python_version'])
    for name, archive in (('sqlite', sqlite), ('cpython', cpython)):
        if sha256(archive) != pinned[name]['sha256']:
            raise ValueError(f'The {name} archive differs from the pinned SHA-256')
    with tempfile.TemporaryDirectory(prefix='sqlite-build-', dir=runtime.parent) as temp:
        work = Path(temp)
        sources = _extract(sqlite, cpython, pinned, work)
        output = work / MODULE
        # The environment of the person who builds can add header folders and options, so clang does not get it.
        env = {'PATH': '/usr/bin:/bin', **{k: os.environ[k] for k in ('DEVELOPER_DIR',) if k in os.environ}}
        # -bundle_loader binds the Python functions to the interpreter, so a missing function stops the build. Only the
        # start function is exported: the SQLite in the module and the one in the interpreter cannot see each other.
        command = ['clang', '-bundle', '-bundle_loader', runtime / 'bin/python3', '-arch', 'arm64', f"-mmacosx-version-min={pinned['minimum_macos']}",
                   '-O3', '-fPIC', '-fno-strict-overflow', '-fvisibility=hidden', '-DNDEBUG', '-Werror=unguarded-availability-new',
                   *('-D' + option for option in pinned['options']), '-I', include, '-I', include / 'internal', '-I', sources, '-I', work,
                   *sorted(sources.glob('*.c')), work / 'sqlite3.c', '-Wl,-exported_symbol,_PyInit__sqlite3', '-o', output]
        result = subprocess.run([str(part) for part in command], cwd=work, env=env, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError('The SQLite module could not be built: ' + result.stderr[-2000:])
        check_module(output, pinned['minimum_macos'])
        if os.fsencode(work) in output.read_bytes():
            raise ValueError('The SQLite module holds a path of this Mac')
        staged = work / 'module'
        staged.mkdir()
        shutil.move(output, staged / MODULE)
        written = record(staged, pinned['sqlite_version'])
        folder.parent.mkdir(exist_ok=True)
        staged.rename(folder)
    return written


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--runtime', type=Path, required=True, help='runtime from tools/stage_runtime.py')
    parser.add_argument('--sqlite', type=Path, required=True, help='SQLite amalgamation archive')
    parser.add_argument('--cpython', type=Path, required=True, help='CPython source archive')
    parser.add_argument('--manifest', type=Path, default=MANIFEST)
    args = parser.parse_args()
    print(json.dumps(build(args.runtime, args.sqlite, args.cpython, args.manifest), indent=2))
