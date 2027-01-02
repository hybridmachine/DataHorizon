# SPDX-License-Identifier: GPL-3.0-only
"""Pinned archives must be verified before they can alter a runtime destination."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
import stage_runtime as staging  # noqa: E402


class RuntimeStagingTests(unittest.TestCase):
    def test_wrong_digest_leaves_destination_absent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); archive = root / 'archive'; archive.write_bytes(b'not a tar')
            manifest = root / 'manifest'; manifest.write_text(json.dumps({'sha256':'0'*64}))
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                staging.stage(archive, root / 'runtime', manifest)
            self.assertFalse((root / 'runtime').exists())

    def test_archive_cannot_write_outside_its_runtime(self):
        for name, link in [('python/../../escape', None), ('python/escape', '../../escape')]:
            with self.subTest(name=name, link=link), tempfile.TemporaryDirectory() as temp:
                root = Path(temp); archive = root / 'archive.tar.gz'
                with tarfile.open(archive, 'w:gz') as output:
                    entry = tarfile.TarInfo(name)
                    if link:
                        entry.type = tarfile.SYMTYPE; entry.linkname = link
                        output.addfile(entry)
                    else:
                        entry.size = 6; output.addfile(entry, io.BytesIO(b'escape'))
                manifest = root / 'manifest'; manifest.write_text(json.dumps({'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}))
                with self.assertRaises((ValueError, tarfile.FilterError)):
                    staging.stage(archive, root / 'runtime', manifest)
                self.assertFalse((root / 'escape').exists())
                self.assertFalse((root / 'runtime').exists())

    def test_a_windows_runtime_keeps_the_sqlite_of_its_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, manifest = self.runtime_archive(root, 'python.exe', 'DLLs/sqlite3.dll', platform='windows-x64', included_sqlite_version='3.53.1')
            with mock.patch.object(staging, 'build_sqlite', side_effect=AssertionError('nothing is built for Windows')):
                staging.stage(archive, root / 'runtime', manifest)
            self.assertTrue((root / 'runtime/python.exe').is_file())
            self.assertEqual((root / 'runtime/DATAHORIZON-RUNTIME.json').read_bytes(), manifest.read_bytes())
            self.assertFalse(list((root / 'runtime').rglob('sitecustomize.py')))

    def test_an_archive_of_another_platform_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, manifest = self.runtime_archive(root, platform='windows-x64')
            with self.assertRaisesRegex(ValueError, 'python.exe'):
                staging.stage(archive, root / 'runtime', manifest)
            self.assertFalse((root / 'runtime').exists())

    def runtime_archive(self, root, *names, **metadata):
        archive = root / 'archive.tar.gz'
        with tarfile.open(archive, 'w:gz') as output:
            for name in ('bin/python3', 'lib/python3.13/os.py', *names):
                output.addfile(tarfile.TarInfo('python/' + name), io.BytesIO())
        manifest = root / 'manifest'
        manifest.write_text(json.dumps({'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), **metadata}))
        return archive, manifest

    def test_a_runtime_without_its_named_sqlite_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, manifest = self.runtime_archive(root, sqlite_version='3.55.0')
            for sources in ({}, {'sqlite': archive}, {'cpython': archive}):
                with self.subTest(sources=list(sources)), self.assertRaisesRegex(ValueError, 'SQLite 3.55.0'):
                    staging.stage(archive, root / 'runtime', manifest, **sources)
            with mock.patch.object(staging, 'build_sqlite', return_value={'sqlite_version': '3.54.1'}), self.assertRaisesRegex(ValueError, '3.54.1'):
                staging.stage(archive, root / 'runtime', manifest, sqlite=archive, cpython=archive)
            with self.assertRaisesRegex(ValueError, 'C headers'):  # A failed build leaves no runtime behind.
                staging.stage(archive, root / 'runtime', manifest, sqlite=archive, cpython=archive)
            self.assertFalse((root / 'runtime').exists())

    def test_an_existing_start_file_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, manifest = self.runtime_archive(root, 'lib/python3.13/sitecustomize.py', python_version='3.13.18', sqlite_version='3.55.0')
            with mock.patch.object(staging, 'build_sqlite', return_value={'sqlite_version': '3.55.0'}), self.assertRaisesRegex(ValueError, 'sitecustomize'):
                staging.stage(archive, root / 'runtime', manifest, sqlite='one', cpython='two')
            self.assertFalse((root / 'runtime').exists())

    def test_the_named_sqlite_is_built_before_the_runtime_appears(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive, manifest = self.runtime_archive(root, python_version='3.13.18', sqlite_version='3.55.0')

            def build(runtime, sqlite, cpython):
                self.assertFalse((root / 'runtime').exists())
                self.assertEqual((sqlite, cpython), ('one', 'two'))
                (runtime / 'module').touch()
                return {'sqlite_version': '3.55.0'}
            with mock.patch.object(staging, 'build_sqlite', side_effect=build):
                staging.stage(archive, root / 'runtime', manifest, sqlite='one', cpython='two')
            self.assertTrue((root / 'runtime/module').is_file())
            self.assertEqual((root / 'runtime/lib/python3.13/sitecustomize.py').read_bytes(), (TOOLS.parent / 'packaging/sqlite/sitecustomize.py').read_bytes())


if __name__ == '__main__':
    unittest.main()
