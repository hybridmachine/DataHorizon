# SPDX-License-Identifier: GPL-3.0-only
"""An installed app uses the SQLite in its runtime folder, in every process, and never next to the interpreter's own copy."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / 'service'
FOLDER = 'lib/datahorizon-sqlite'


def extension():
    """A `_sqlite3` file that this interpreter can load: the one of its runtime folder, or its own when that is a file."""
    suffix = sysconfig.get_config_var('EXT_SUFFIX') or ''
    for path in (Path(sys.base_prefix) / FOLDER / '_sqlite3.so', Path(sysconfig.get_path('platstdlib')) / 'lib-dynload' / ('_sqlite3' + suffix)):
        if path.is_file():
            return path
    return None


class InstallTests(unittest.TestCase):
    """Each case starts a new interpreter, whose prefix is a folder of the test, because this one has loaded `sqlite3`."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        # Python runs this file at every start, also in the workers that `multiprocessing` spawns.
        (self.root / 'sitecustomize.py').write_text(f'import sys\nsys.base_prefix = {str(self.root)!r}\n', encoding='utf-8')

    def run_code(self, code):
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(self.root), str(SERVICE))), PYTHONDONTWRITEBYTECODE='1')
        script = self.root / 'program.py'
        script.write_text(code, encoding='utf-8')
        return subprocess.run([sys.executable, str(script)], cwd=self.root, env=env, capture_output=True, text=True, timeout=60)

    def add_finder(self):
        """The start file of a staged runtime. Here it follows the line that sets the prefix."""
        with (self.root / 'sitecustomize.py').open('a', encoding='utf-8') as stream:
            stream.write((ROOT / 'packaging/sqlite/sitecustomize.py').read_text(encoding='utf-8'))

    def answer(self, code):
        result = self.run_code(code)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def refused(self, code, message):
        result = self.run_code(code)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('RuntimeError', result.stderr)
        self.assertRegex(result.stderr, message)

    def module(self, content=b'not a module', **manifest):
        """The folder of an installed runtime, with a manifest that fits unless the test says otherwise."""
        folder = self.root / FOLDER
        folder.mkdir(parents=True)
        path = folder / '_sqlite3.so'
        path.write_bytes(content)
        manifest = {'sqlite_version': '3.55.0', 'sha256': hashlib.sha256(content).hexdigest(), **manifest}
        (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        return path

    def real_module(self):
        source = extension()
        if source is None or os.name != 'posix':
            self.skipTest('This interpreter has no _sqlite3 file that another folder can use')
        version = self.answer('import importlib.util, json\n'
                              f'spec = importlib.util.spec_from_file_location("_sqlite3", {str(source)!r})\n'
                              'module = importlib.util.module_from_spec(spec)\nspec.loader.exec_module(module)\n'
                              'print(json.dumps(module.sqlite_version))\n')
        return self.module(source.read_bytes(), sqlite_version=version), version

    def test_an_interpreter_without_the_folder_keeps_its_own_sqlite(self):
        self.assertEqual(self.answer('import json, sys, datahorizon\nfrom datahorizon.sqlite_runtime import install\n'
                                     'before = "_sqlite3" in sys.modules\nvalue = install()\nimport sqlite3\n'
                                     'print(json.dumps([before, value, sqlite3.connect(":memory:").execute("SELECT 1").fetchone()]))\n'),
                         [False, None, [1]])

    def test_a_program_that_uses_sqlite_first_is_unaffected_without_the_folder(self):
        self.assertIsNone(self.answer('import json, sqlite3, datahorizon\nfrom datahorizon.sqlite_runtime import install\nprint(json.dumps(install()))\n'))

    def test_a_module_that_differs_from_its_manifest_is_refused(self):
        self.module(sha256='0' * 64)
        self.refused('import datahorizon\n', 'manifest')

    def test_an_incomplete_folder_is_refused(self):
        path = self.module()
        for name in ('manifest.json', '_sqlite3.so'):
            with self.subTest(missing=name):
                held = path.with_name(name + '.held')
                path.with_name(name).rename(held)
                self.refused('import datahorizon\n', 'incomplete')
                held.rename(path.with_name(name))
        for text in ('{', '[]', '{"sqlite_version": "3.55.0"}'):
            with self.subTest(manifest=text):
                path.with_name('manifest.json').write_text(text, encoding='utf-8')
                self.refused('import datahorizon\n', 'incomplete')

    def test_a_file_that_is_no_module_is_refused_and_does_not_fall_back(self):
        self.module()
        self.refused('import sys\ntry:\n    import datahorizon\nexcept RuntimeError:\n    print("_sqlite3" in sys.modules)\n    raise\n', 'cannot be loaded')

    def test_a_runtime_that_lost_the_folder_is_refused(self):
        record = self.root / 'DATAHORIZON-RUNTIME.json'
        record.write_text('{"sqlite_version": "3.55.0"}', encoding='utf-8')
        self.refused('import datahorizon\n', '3.55.0 .*Install the app again')
        record.write_text('{', encoding='utf-8')
        self.refused('import datahorizon\n', 'Install the app again')
        for text in ('{"python_version": "3.13.18"}', '[]'):  # A runtime staged before it had its own SQLite.
            with self.subTest(record=text):
                record.write_text(text, encoding='utf-8')
                self.assertIsNone(self.answer('import json, datahorizon.sqlite_runtime as runtime\nprint(json.dumps(runtime.install()))\n'))

    def test_a_script_can_import_sqlite_first_or_never_use_the_package(self):
        path, version = self.real_module()
        self.add_finder()
        look = 'print(json.dumps([_sqlite3.__file__, sqlite3.connect(":memory:").execute("SELECT sqlite_version()").fetchone()[0]]))\n'
        for name, code in (('first', 'import json, sqlite3, _sqlite3\nimport datahorizon\n'), ('never', 'import json, sqlite3, _sqlite3\n')):
            with self.subTest(package=name):
                self.assertEqual(self.answer(code + look), [str(path), version])

    def test_a_module_that_is_already_in_use_is_still_checked(self):
        path, _ = self.real_module()
        self.add_finder()
        manifest = path.with_name('manifest.json')
        manifest.write_text(json.dumps(dict(json.loads(manifest.read_text(encoding='utf-8')), sha256='0' * 64)), encoding='utf-8')
        self.refused('import sqlite3\nimport datahorizon\n', 'differs from its manifest')

    def test_a_missing_module_is_an_error_and_not_the_sqlite_of_python(self):
        self.add_finder()
        result = self.run_code('import sqlite3\n')
        self.assertNotEqual(result.returncode, 0)
        # Windows names the module that it cannot load, and not its file.
        self.assertRegex(result.stderr, 'ImportError.*(datahorizon-sqlite|DLL load failed while importing _sqlite3)')
        self.assertEqual(self.answer('import json\nprint(json.dumps("other programs run"))\n'), 'other programs run')

    def test_the_launchers_stop_with_one_line(self):
        self.module(sha256='0' * 64)
        for name in ('launch.py', 'launch_cli.py'):
            with self.subTest(launcher=name):
                # An isolated Python ignores PYTHONPATH, so the prefix is set in the program that starts the launcher.
                code = (f'import runpy, sys\nsys.base_prefix = {str(self.root)!r}\nsys.argv = ["launcher"]\n'
                        f'runpy.run_path({str(SERVICE / "datahorizon" / name)!r}, run_name="__main__")\n')
                result = subprocess.run([sys.executable, '-I', '-B', '-c', code], cwd=self.root, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr.strip(), 'The SQLite of this DataHorizon installation differs from its manifest. Install the app again.')

    def test_a_loaded_copy_of_sqlite_is_refused(self):
        self.real_module()
        self.refused('import sqlite3\nimport datahorizon\n', "already loaded another SQLite")

    def test_a_module_of_another_version_is_refused(self):
        path, _ = self.real_module()
        manifest = json.loads(path.with_name('manifest.json').read_text(encoding='utf-8'))
        path.with_name('manifest.json').write_text(json.dumps(dict(manifest, sqlite_version='3.0.0')), encoding='utf-8')
        self.refused('import datahorizon\n', '3.0.0.*Install the app again')

    def test_connect_uses_the_module_of_the_folder(self):
        path, version = self.real_module()
        self.assertEqual(self.answer('import json, sys, datahorizon\nimport sqlite3, _sqlite3\nfrom datahorizon.sqlite_runtime import install\n'
                                     'print(json.dumps([_sqlite3.__file__, install(), sqlite3.connect is _sqlite3.connect, sqlite3.connect(":memory:").execute("SELECT sqlite_version()").fetchone()[0]]))\n'),
                         [str(path), version, True, version])

    def test_a_python_handler_uses_it_too(self):
        """A spawned worker imports the package again, and workbook code can import `sqlite3` itself."""
        path, version = self.real_module()
        (self.root / 'handler.py').write_text('import sqlite3, _sqlite3\ndef on_change(context, changes):\n'
                                              '    context.set("A1", _sqlite3.__file__)\n'
                                              '    context.set("A2", sqlite3.connect(":memory:").execute("SELECT sqlite_version()").fetchone()[0])\n', encoding='utf-8')
        self.assertEqual(self.answer('import json, time\nfrom datahorizon import hooks\n'
                                     'if __name__ == "__main__":\n    found = []\n'
                                     '    hooks.invoke("handler.py", [], "1", lambda method, message: found.append(message["source"]), time.monotonic() + 30)\n'
                                     '    print(json.dumps(found))\n'), [str(path), version])


if __name__ == '__main__':
    unittest.main()
