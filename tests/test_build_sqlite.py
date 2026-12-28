# SPDX-License-Identifier: GPL-3.0-only
"""The build of our SQLite module uses only verified archives and never replaces a module."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import build_sqlite as builder  # noqa: E402

PINNED = json.loads(builder.MANIFEST.read_text(encoding='utf-8'))


class BuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = self.root / 'runtime'
        (self.runtime / 'include/python3.13').mkdir(parents=True)
        self.patchlevel('3.13.18')
        self.sqlite, self.cpython = self.root / 'sqlite.zip', self.root / 'cpython.tar.xz'
        self.archives()

    def patchlevel(self, version):
        (self.runtime / 'include/python3.13/patchlevel.h').write_text(f'#define PY_VERSION "{version}"\n', encoding='utf-8')

    def archives(self, sqlite_version='3.55.0', extra=()):
        with zipfile.ZipFile(self.sqlite, 'w') as archive:
            archive.writestr('sqlite-amalgamation-3550000/sqlite3.c', '')
            archive.writestr('sqlite-amalgamation-3550000/sqlite3.h', f'#define SQLITE_VERSION        "{sqlite_version}"\n')
            archive.writestr('sqlite-amalgamation-3550000/shell.c', '')
        with tarfile.open(self.cpython, 'w:xz') as archive:
            for name in ('Python-3.13.18/Modules/_sqlite/module.c', 'Python-3.13.18/Modules/_sqlite/clinic/module.c.h', 'Python-3.13.18/setup.py', *extra):
                archive.addfile(tarfile.TarInfo(name), io.BytesIO())
        self.manifest = self.root / 'pinned.json'
        self.pin()

    def pin(self, **change):
        value = json.loads(json.dumps(PINNED))
        value['sqlite']['sha256'], value['cpython']['sha256'] = builder.sha256(self.sqlite), builder.sha256(self.cpython)
        self.manifest.write_text(json.dumps({**value, **change}), encoding='utf-8')

    def build(self):
        return builder.build(self.runtime, self.sqlite, self.cpython, self.manifest)

    def compiler(self, seen=None):
        """Stand-in for clang: writes the output file and keeps the names of the sources."""
        def run(command, **options):
            output = Path(command[command.index('-o') + 1])
            output.write_bytes(b'module')
            if seen is not None:
                seen.update(command=command, options=options, files=sorted(p.name for p in output.parent.rglob('*') if p.is_file()))
            return subprocess.CompletedProcess(command, 0, '', '')
        return mock.patch.object(builder.subprocess, 'run', side_effect=run)

    def test_a_wrong_checksum_stops_before_extraction(self):
        for path in (self.sqlite, self.cpython):
            with self.subTest(archive=path.name):
                self.archives()
                path.write_bytes(path.read_bytes() + b'changed')
                with mock.patch.object(builder.zipfile, 'ZipFile') as opened, mock.patch.object(builder.tarfile, 'open') as untarred, \
                        self.compiler() as run, self.assertRaisesRegex(ValueError, 'SHA-256'):
                    self.build()
                self.assertFalse(opened.called or untarred.called or run.called)
                self.assertFalse((self.runtime / 'lib').exists())

    def test_an_existing_module_is_not_overwritten(self):
        folder = self.runtime / 'lib/datahorizon-sqlite'
        folder.mkdir(parents=True)
        (folder / '_sqlite3.so').write_bytes(b'earlier')
        with self.compiler() as run, self.assertRaisesRegex(ValueError, 'already'):
            self.build()
        self.assertFalse(run.called)
        self.assertEqual([(p.name, p.read_bytes()) for p in folder.iterdir()], [('_sqlite3.so', b'earlier')])

    def test_the_runtime_must_have_the_headers_of_the_pinned_python(self):
        self.patchlevel('3.13.19')
        with self.assertRaisesRegex(ValueError, '3.13.18'):
            self.build()
        (self.runtime / 'include/python3.13/patchlevel.h').unlink()
        with self.assertRaisesRegex(ValueError, '3.13.18'):
            self.build()

    def test_the_archive_must_hold_the_pinned_sqlite(self):
        self.archives(sqlite_version='3.54.1')
        with self.compiler() as run, self.assertRaisesRegex(ValueError, '3.55.0'):
            self.build()
        self.assertFalse(run.called)

    def test_a_member_cannot_leave_the_private_folder(self):
        self.archives(extra=('Python-3.13.18/Modules/_sqlite/../../../../escape.c',))
        with self.compiler() as run, self.assertRaises((ValueError, tarfile.FilterError)):
            self.build()
        self.assertFalse(run.called)
        self.assertFalse(list(self.root.rglob('escape.c')))

    def test_only_the_module_and_its_manifest_are_written(self):
        seen = {}
        with mock.patch.object(builder, 'check_module'), self.compiler(seen):
            result = self.build()
        folder = self.runtime / 'lib/datahorizon-sqlite'
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['_sqlite3.so', 'manifest.json'])
        self.assertEqual(result, {'sqlite_version': '3.55.0', 'sha256': hashlib.sha256(b'module').hexdigest()})
        self.assertEqual(json.loads((folder / 'manifest.json').read_text(encoding='utf-8')), result)
        self.assertEqual(seen['files'], ['_sqlite3.so', 'module.c', 'module.c.h', 'sqlite3.c', 'sqlite3.h'])
        for option in PINNED['options']:
            self.assertIn('-D' + option, seen['command'])
        # Settings of the person who builds, such as CPATH or CFLAGS, must not change the module.
        self.assertLessEqual(set(seen['options']['env']), {'PATH', 'DEVELOPER_DIR'})
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith('sqlite-build-')], [])

    def test_a_failed_build_leaves_no_folder(self):
        failed = subprocess.CompletedProcess([], 1, '', 'module.c: broken')
        with mock.patch.object(builder.subprocess, 'run', return_value=failed), self.assertRaisesRegex(RuntimeError, 'broken'):
            self.build()
        self.assertFalse((self.runtime / 'lib/datahorizon-sqlite').exists())

    def test_the_pinned_options_keep_every_feature_of_the_python_build(self):
        self.assertLessEqual({'SQLITE_THREADSAFE=1', *('SQLITE_ENABLE_' + name for name in (
            'FTS3', 'FTS3_PARENTHESIS', 'FTS4', 'FTS5', 'RTREE', 'GEOPOLY', 'DBSTAT_VTAB', 'PERCENTILE', 'MATH_FUNCTIONS'))}, set(PINNED['options']))

    def test_the_sources_are_the_ones_the_release_lists(self):
        listed = {(entry['module'], entry['version'], entry['url'], entry.get('sha256'))
                  for entry in json.loads((ROOT / 'packaging/python/sources.json').read_text(encoding='utf-8'))}
        self.assertIn(('cpython', PINNED['python_version'], PINNED['cpython']['url'], PINNED['cpython']['sha256']), listed)
        runtime = json.loads((ROOT / 'packaging/runtime-macos-arm64.json').read_text(encoding='utf-8'))
        self.assertEqual((runtime['python_version'], runtime['sqlite_version']), (PINNED['python_version'], PINNED['sqlite_version']))

    @unittest.skipUnless(sys.platform == 'darwin', 'otool and nm read macOS modules')
    def test_a_module_with_another_minimum_or_export_is_refused(self):
        source = self.root / 'module.c'
        source.write_text('int PyInit__sqlite3(void){return 0;}\nint sqlite3_open(void){return 0;}\n', encoding='utf-8')
        good = ['-arch', 'arm64', '-mmacosx-version-min=11.0', '-Wl,-exported_symbol,_PyInit__sqlite3']
        for arguments, message in ((good, None), ([*good[:2], '-mmacosx-version-min=12.0', good[3]], 'macOS'), (good[:3], 'exports'),
                                   (['-arch', 'x86_64', *good[2:]], 'arm64')):
            with self.subTest(arguments=arguments):
                module = self.root / '_sqlite3.so'
                subprocess.run(['clang', '-bundle', *arguments, str(source), '-o', str(module)], check=True, capture_output=True)
                if message is None:
                    builder.check_module(module, '11.0')
                else:
                    with self.assertRaisesRegex(ValueError, message):
                        builder.check_module(module, '11.0')


if __name__ == '__main__':
    unittest.main()
