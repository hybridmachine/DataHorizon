# SPDX-License-Identifier: GPL-3.0-only
"""Every third-party component in the macOS image links to its exact source."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('macos_installer', ROOT / 'tools/macos_installer.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

RECORDS = ('packaging/qt/6.12.0/sources.json', 'packaging/python/sources.json', 'packaging/python/PYTHON.json',
           'packaging/fonts/sources.json', 'packaging/sqlite/macos-arm64.json', 'packaging/runtime-macos-arm64.json')


class DistributionSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in RECORDS:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.root / name)

    def change(self, name, edit):
        path = self.root / name
        value = json.loads(path.read_text(encoding='utf-8'))
        edit(value)
        path.write_text(json.dumps(value), encoding='utf-8')

    def test_every_bundled_component_has_a_source(self):
        modules = {entry['module'] for entry in installer.third_party_sources(ROOT)}
        self.assertEqual(modules, {'qtbase', 'qtsvg', 'cpython', 'python-build-standalone', 'python-build-standalone build archive',
                                   'bzip2', 'openssl', 'expat', 'libffi', 'xz', 'mpdecimal', 'sqlite', 'uuid', 'tcl', 'tk',
                                   'sqlite amalgamation', 'dejavu-fonts'})

    def test_an_uncovered_linked_library_is_named(self):
        def link_new_library(value):
            next(iter(value['build_info']['extensions'].values()))[0].setdefault('links', []).append({'name': 'newlib'})
        self.change('packaging/python/PYTHON.json', link_new_library)
        with self.assertRaisesRegex(ValueError, 'newlib'):
            installer.third_party_sources(self.root)

    def test_removing_a_library_source_names_the_library(self):
        self.change('packaging/python/sources.json', lambda value: value.remove(next(e for e in value if e['module'] == 'sqlite')))
        with self.assertRaisesRegex(ValueError, 'sqlite3'):
            installer.third_party_sources(self.root)

    def test_every_required_component_must_be_listed(self):
        for name, module in (('packaging/qt/6.12.0/sources.json', 'qtbase'), ('packaging/qt/6.12.0/sources.json', 'qtsvg'),
                             ('packaging/fonts/sources.json', 'dejavu-fonts')):
            with self.subTest(module=module):
                shutil.copyfile(ROOT / name, self.root / name)
                self.change(name, lambda value: value.remove(next(e for e in value if e['module'] == module)))
                with self.assertRaisesRegex(ValueError, module):
                    installer.third_party_sources(self.root)
                shutil.copyfile(ROOT / name, self.root / name)

    def test_qt_sources_must_match_the_shipped_version(self):
        self.change('packaging/qt/6.12.0/sources.json', lambda value: value[0].update(version='6.11.0'))
        with self.assertRaisesRegex(ValueError, 'Qt 6.12.0'):
            installer.third_party_sources(self.root)

    def test_bundled_tcl_libraries_need_a_source_although_the_runtime_calls_them_system(self):
        for library in ('tcl9.0', 'tcl9tk9.0'):
            with self.subTest(library=library):
                shutil.copyfile(ROOT / 'packaging/python/sources.json', self.root / 'packaging/python/sources.json')
                self.change('packaging/python/sources.json',
                            lambda value: [e['libraries'].remove(library) for e in value if library in e.get('libraries', ())])
                with self.assertRaisesRegex(ValueError, library):
                    installer.third_party_sources(self.root)

    def test_incomplete_entries_are_refused(self):
        for name in ('packaging/qt/6.12.0/sources.json', 'packaging/python/sources.json'):
            for field, value in (('version', ''), ('url', ''), ('url', 'http://example.com/source.tar.gz'), ('sha256', ''), ('sha256', 'abc')):
                with self.subTest(file=name, field=field, value=value):
                    shutil.copyfile(ROOT / name, self.root / name)
                    self.change(name, lambda entries: entries[0].update({field: value}))
                    with self.assertRaisesRegex(ValueError, 'Incomplete source entry'):
                        installer.third_party_sources(self.root)

    def test_sources_must_match_the_pinned_runtime(self):
        for edit in ({'python_version': '3.13.19'}, {'release': '20270101'}):
            with self.subTest(edit=edit):
                shutil.copyfile(ROOT / RECORDS[-1], self.root / RECORDS[-1])
                self.change(RECORDS[-1], lambda value: value.update(edit))
                with self.assertRaisesRegex(ValueError, 'pinned runtime'):
                    installer.third_party_sources(self.root)

    def test_our_sqlite_must_match_the_pinned_runtime(self):
        for edit in ({'sqlite_version': '3.54.1'}, {'python_version': '3.13.17'}):
            with self.subTest(edit=edit):
                shutil.copyfile(ROOT / 'packaging/sqlite/macos-arm64.json', self.root / 'packaging/sqlite/macos-arm64.json')
                self.change('packaging/sqlite/macos-arm64.json', lambda value: value.update(edit))
                with self.assertRaisesRegex(ValueError, 'SQLite module'):
                    installer.third_party_sources(self.root)

    def test_release_files_link_to_sources_without_copying_them(self):
        head = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
        output = self.root / 'release'
        output.mkdir()
        installer.write_source_files(ROOT, head, output)
        self.assertEqual({p.name for p in output.iterdir()}, {'DataHorizon-source.tar.gz', 'SOURCES.md'})
        with tarfile.open(output / 'DataHorizon-source.tar.gz') as archive:
            self.assertIn('DataHorizon/COPYING', archive.getnames())
        document = (output / 'SOURCES.md').read_text(encoding='utf-8')
        self.assertIn(head, document)
        # We keep no copies, so the document must not promise one.
        self.assertIn('If a link stops working, report it to the DataHorizon project so it can be replaced.', document)
        self.assertNotIn('for a copy', document)
        for entry in installer.third_party_sources(ROOT):
            for value in (entry['module'], entry['version'], entry['url'], entry.get('sha256') or entry['commit']):
                self.assertIn(value, document)


if __name__ == '__main__':
    unittest.main()
