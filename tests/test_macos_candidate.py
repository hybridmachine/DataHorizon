# SPDX-License-Identifier: GPL-3.0-only
"""Candidate signing refuses ambiguous identities and mismatched builds, and never reveals the identity."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
import macos_candidate as candidate  # noqa: E402

FIRST, SECOND = 'A1' * 20, 'B2' * 20


def listing(*entries):
    lines = [f'  {i}) {digest} "{name}"' for i, (digest, name) in enumerate(entries, 1)]
    return '\n'.join(lines + [f'     {len(entries)} valid identities found'])


class CandidateTests(unittest.TestCase):
    def test_the_single_developer_id_is_selected(self):
        text = listing((SECOND, 'Apple Development: Example (TEAM)'), (FIRST, 'Developer ID Application: Example (TEAM)'))
        self.assertEqual(candidate.developer_id(text), FIRST)

    def test_missing_or_ambiguous_identities_are_refused_without_naming_them(self):
        for entries in ([], [(SECOND, 'Apple Development: Example (TEAM)')],
                        [(FIRST, 'Developer ID Application: Example (TEAM)'), (SECOND, 'Developer ID Application: Other (TEAM2)')]):
            with self.subTest(entries=entries), self.assertRaisesRegex(ValueError, 'exactly one') as raised:
                candidate.developer_id(listing(*entries))
            for secret in (FIRST, SECOND, 'Example', 'Other', 'TEAM'):
                self.assertNotIn(secret, str(raised.exception))

    def test_nested_code_is_signed_before_the_code_that_contains_it(self):
        app = Path('/x/DataHorizon.app')
        contents = app / 'Contents'
        main, framework = contents / 'MacOS/DataHorizon', contents / 'Frameworks/QtCore.framework'
        loose = [contents / 'Frameworks/libextra.dylib', contents / 'PlugIns/platforms/libqcocoa.dylib',
                 contents / 'Resources/runtime/bin/python3']
        order = candidate.signing_order(app, [main, framework / 'Versions/A/QtCore', *loose])
        self.assertEqual(set(order[:3]), set(loose))
        self.assertEqual(order[3:], [framework, app])

    def test_every_revision_must_match(self):
        candidate.check_revision('a', 'a', 'a')
        for values in (('b', 'a', 'a'), ('a', 'b', 'a'), ('a', 'a', 'b')):
            with self.subTest(values=values), self.assertRaisesRegex(ValueError, 'different source commits'):
                candidate.check_revision(*values)

    def test_messages_hide_the_identity(self):
        text = candidate.redact(f'{FIRST}: failed\nAuthority=Developer ID Application: Example (TEAM)\nTeamIdentifier=TEAM\n', FIRST)
        self.assertIn('failed', text)
        for secret in (FIRST, 'Example', 'TEAM'):
            self.assertNotIn(secret, text)

    @unittest.skipUnless(sys.platform == 'darwin', 'codesign is a macOS tool')
    def test_a_failed_signature_reports_the_file_and_not_the_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'example'
            path.write_bytes(b'not code')
            with self.assertRaisesRegex(RuntimeError, 'example') as raised:
                candidate.sign_path(path, FIRST)
        self.assertNotIn(FIRST, str(raised.exception))

    def test_a_missing_source_list_stops_signing_before_any_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'artifacts').mkdir()
            (root / 'artifacts/manifest.json').write_text('{}')
            with self.assertRaisesRegex(ValueError, 'SOURCES.md'):
                candidate.sign(root, root, root / 'artifacts', root / 'signed')
            self.assertFalse((root / 'signed').exists())

    def test_a_source_list_that_differs_from_the_manifest_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'SOURCES.md').write_text('edited')
            (root / 'manifest.json').write_text(json.dumps({'files': [{'name': 'SOURCES.md', 'sha256': '0' * 64}]}))
            with self.assertRaisesRegex(ValueError, 'SOURCES.md'):
                candidate._artifacts(root)
            digest = candidate.sha256(root / 'SOURCES.md')
            (root / 'manifest.json').write_text(json.dumps({'files': [{'name': 'SOURCES.md', 'sha256': digest}]}))
            self.assertEqual(candidate._artifacts(root)[1], root / 'SOURCES.md')

    def test_a_failed_check_removes_the_copied_app(self):
        with self.assertRaisesRegex(ValueError, 'check failed'):
            with candidate._workspace() as work:
                (work / 'installed').mkdir()
                raise ValueError('check failed')
        self.assertFalse(work.exists())

    def test_a_still_mounted_image_is_never_deleted(self):
        with mock.patch.object(Path, 'is_mount', return_value=True), contextlib.redirect_stderr(io.StringIO()) as errors:
            with candidate._workspace() as work:
                (work / 'mounted').mkdir()
        self.addCleanup(shutil.rmtree, work)
        self.assertTrue(work.exists())
        self.assertIn(str(work), errors.getvalue())


if __name__ == '__main__':
    unittest.main()
