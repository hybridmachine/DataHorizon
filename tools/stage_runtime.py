# SPDX-License-Identifier: GPL-3.0-only
"""Verify a pinned runtime archive before extracting it, and add the pinned SQLite; never executes downloads."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import tempfile

from build_sqlite import build as build_sqlite

PACKAGING = Path(__file__).resolve().parents[1] / 'packaging'
START_FILE = PACKAGING / 'sqlite/sitecustomize.py'


def stage(archive, destination, manifest, sqlite=None, cpython=None):
    metadata = json.loads(Path(manifest).read_text())
    with Path(archive).open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if digest != metadata['sha256']:
        raise ValueError('Python archive SHA-256 differs from the pinned release')
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('Runtime destination already exists; use a new staging directory')
    interpreter = 'python.exe' if metadata.get('platform') == 'windows-x64' else 'bin/python3'
    version = metadata.get('sqlite_version')  # Only for a runtime that gets another SQLite than the one of its archive.
    if version and not (sqlite and cpython):
        raise ValueError(f'The pinned runtime needs SQLite {version}. Give the source archives of SQLite and CPython')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='runtime-stage-', dir=destination.parent) as temp:
        with tarfile.open(archive, 'r:gz') as source:
            for member in source.getmembers():
                if not member.name.startswith('python/'):
                    raise ValueError('Unexpected runtime archive root')
            source.extractall(temp, filter='data')
        runtime = Path(temp) / 'python'
        if not (runtime / interpreter).is_file():
            raise ValueError(f'Runtime archive has no Python interpreter {interpreter}')
        for item in runtime.rglob('*'):
            if item.is_symlink() and not item.resolve().is_relative_to(runtime):
                raise ValueError('Runtime symlink escapes its installation')
        if version:
            built = build_sqlite(runtime, sqlite, cpython)['sqlite_version']
            if built != version:
                raise ValueError(f'The runtime needs SQLite {version}, but packaging/sqlite builds {built}')
            library = runtime / 'lib' / ('python' + metadata['python_version'].rpartition('.')[0])
            try:
                with (library / START_FILE.name).open('xb') as stream:  # In the standard library, so that a venv has it too.
                    stream.write(START_FILE.read_bytes())
            except FileExistsError:
                raise ValueError(f'The runtime archive already has a {START_FILE.name}') from None
        shutil.copyfile(manifest, runtime / 'DATAHORIZON-RUNTIME.json')
        runtime.rename(destination)
    return metadata


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--sqlite', type=Path, help='SQLite amalgamation archive, pinned in packaging/sqlite')
    parser.add_argument('--cpython', type=Path, help='CPython source archive, pinned in packaging/sqlite')
    parser.add_argument('--platform', choices=('macos-arm64', 'windows-x64'), default='macos-arm64', help='The pinned runtime to stage')
    parser.add_argument('--manifest', type=Path, help='Another manifest than the pinned one of the platform')
    args = parser.parse_args()
    manifest = args.manifest or PACKAGING / f'runtime-{args.platform}.json'
    print(json.dumps(stage(args.archive, args.destination, manifest, args.sqlite, args.cpython), indent=2))
