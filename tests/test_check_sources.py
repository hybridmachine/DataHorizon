# SPDX-License-Identifier: GPL-3.0-only
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import check_sources as tool  # noqa: E402

ARCHIVE = b'source code' * 300_000  # More than one block.


class Host(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip('/')
        self.send_response({'gone': 404, 'busy': 503}.get(name, 200))
        body = ARCHIVE if name in ('good', 'changed', 'cut') else b'a page'
        # 'cut' promises more than it sends.
        self.send_header('Content-Length', str(len(body) + (10 if name == 'cut' else 0)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class CheckSourcesTests(unittest.TestCase):
    def setUp(self):
        host = HTTPServer(('127.0.0.1', 0), Host)
        thread = threading.Thread(target=host.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(host.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(host.shutdown)
        self.url = f'http://127.0.0.1:{host.server_port}/'

    def entry(self, name, **pin):
        return dict(module=name, version='1', url=self.url + name, **(pin or {'sha256': hashlib.sha256(ARCHIVE).hexdigest()}))

    def test_each_state_of_an_archive(self):
        self.assertEqual(tool.check(self.entry('good')), (tool.SAME, f'{len(ARCHIVE)} bytes'))
        state, detail = tool.check(self.entry('changed', sha256='0' * 64))
        self.assertEqual(state, tool.DIFFERENT)
        self.assertIn(hashlib.sha256(ARCHIVE).hexdigest(), detail)
        self.assertEqual(tool.check(self.entry('gone')), (tool.MISSING, 'HTTP 404'))

    def test_a_failed_download_is_not_called_a_different_source(self):
        self.assertEqual(tool.check(self.entry('busy')), (tool.UNKNOWN, 'HTTP 503'))
        self.assertEqual(tool.check(self.entry('cut'))[0], tool.UNKNOWN)
        unreachable = dict(self.entry('good'), url='http://127.0.0.1:1/')
        self.assertEqual(tool.check(unreachable, timeout=5)[0], tool.UNKNOWN)

    def test_the_page_of_a_commit_has_to_exist(self):
        self.assertEqual(tool.check(self.entry('tree', commit='a' * 40)), (tool.SAME, 'commit ' + 'a' * 12))
        self.assertEqual(tool.check(self.entry('gone', commit='a' * 40))[0], tool.MISSING)

    def test_only_a_complete_match_is_a_success(self):
        for names, code, summary in ((('good',), 0, '1 same'), (('good', 'busy'), 1, '1 same, 1 NOT CHECKED'), (('good', 'gone'), 1, '1 same, 1 MISSING')):
            with self.subTest(names=names), mock.patch.object(tool, 'third_party_sources', return_value=[self.entry(n) for n in names]), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(tool.main([]), code)
                self.assertEqual(output.getvalue().splitlines()[-1], summary)


if __name__ == '__main__':
    unittest.main()
