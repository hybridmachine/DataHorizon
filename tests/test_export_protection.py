# SPDX-License-Identifier: GPL-3.0-only
"""SQLite companion files must never become managed export destinations."""

from contextlib import nullcontext
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from datahorizon import cli
from datahorizon.client import Client, LocalService
from datahorizon.publication import publish


class ExportProtectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.native = self.root / "accounts.dhwb"
        self.native.write_bytes(b"stand-in")
        self.snapshot = {"file_base64": "ZXhwb3J0", "state": "unchanged"}

    def assert_protected(self, target):
        for overwrite in (False, True):
            with self.subTest(path=target, overwrite=overwrite):
                with self.assertRaisesRegex(ValueError, "native workbook"):
                    publish(self.snapshot, target, self.native, current=lambda: None, overwrite=overwrite)
                with self.assertRaisesRegex(ValueError, "native workbook"):
                    cli.check_output_path("--svg-out", target, overwrite, native_workbook=self.native)
                client = Client("http://127.0.0.1:1", "test")
                with patch.object(client, "_open", side_effect=AssertionError("started download")):
                    with self.assertRaisesRegex(ValueError, "native workbook"):
                        client.download("unused", target, native=self.native, overwrite=overwrite)

    def test_existing_absent_and_hard_linked_companions(self):
        for suffix in ("-journal", "-wal", "-shm"):
            companion = self.root / (self.native.name + suffix)
            self.assert_protected(companion)
            self.assertFalse(companion.exists())
            companion.write_bytes(b"recovery")
            alias = self.root / ("alias" + suffix + ".csv")
            os.link(companion, alias)
            self.assert_protected(companion)
            self.assert_protected(alias)
            self.assertTrue(companion.samefile(alias))
            self.assertEqual(companion.read_bytes(), b"recovery")
        unrelated = self.root / "unrelated-wal"
        publish(self.snapshot, unrelated, self.native, current=lambda: None)
        self.assertEqual(unrelated.read_bytes(), b"export")

    @unittest.skipUnless(os.name == "posix", "Uses unprivileged symbolic links")
    def test_missing_companion_through_directory_and_dangling_links(self):
        parent = self.root / "other"
        parent.symlink_to(self.root, target_is_directory=True)
        companion = self.root / (self.native.name + "-journal")
        alias = self.root / "link.csv"
        alias.symlink_to(companion.name)
        self.assert_protected(parent / companion.name)
        self.assert_protected(alias)
        self.assertTrue(alias.is_symlink())
        self.assertFalse(companion.exists())

    def test_late_alias_rejected_before_replacing_bounded_or_streamed_output(self):
        companion = self.root / (self.native.name + "-wal")
        companion.write_bytes(b"old")
        target = self.root / "export.csv"
        def swapped():
            os.link(companion, target)
        with self.assertRaisesRegex(ValueError, "native workbook"):
            publish(self.snapshot, target, self.native, current=swapped, overwrite=True)
        self.assertTrue(companion.samefile(target))
        target.unlink()
        def during_download(*args):
            swapped()
            response = BytesIO(b"data")
            response.headers = {"Content-Length": "4"}
            return nullcontext(response)
        client = Client("http://127.0.0.1:1", "test")
        with patch.object(client, "_open", side_effect=during_download):
            with self.assertRaisesRegex(ValueError, "native workbook"):
                client.download("test", target, native=self.native, overwrite=True)
        self.assertTrue(companion.samefile(target))
        self.assertEqual(companion.read_bytes(), b"old")
        self.assertEqual(list(self.root.glob(".datahorizon-*")), [])

    def test_report_and_svg_recheck_when_a_link_appears_during_write(self):
        companion = self.root / (self.native.name + "-shm")
        companion.write_bytes(b"shared memory")
        for option in ("--report-json", "--svg-out"):
            with self.subTest(option=option):
                target = self.root / option
                with patch("datahorizon.client.os.fsync", side_effect=lambda fd: os.link(companion, target)):
                    with self.assertRaisesRegex(ValueError, "native workbook"):
                        cli.write_output(option, target, b"data", True, native_workbook=self.native)
                self.assertTrue(target.samefile(companion))
                self.assertEqual(companion.read_bytes(), b"shared memory")
                self.assertEqual(list(self.root.glob(".datahorizon-*")), [])

    def test_real_workbook_refuses_before_export_job_or_cli_report(self):
        source = self.root / "actual.dhwb"
        companion = source.with_name(source.name + "-journal")
        with LocalService() as client, client.open(source, create=True) as book:
            book.set(1, 1, "13")
            with patch.object(client, "start_job", side_effect=AssertionError("started job")):
                with self.assertRaisesRegex(ValueError, "native workbook"):
                    book.export_spreadsheet_file(companion, format="xlsx", overwrite=True)
            self.assertEqual(book.read(r2=1, c2=1)["cells"][0]["value"], 13)
        before = source.read_bytes()
        output = self.root / "out.xlsx"
        for command in (("export-spreadsheet", output), ("import-spreadsheet", output, "--yes")):
            result = subprocess.run([sys.executable, "-m", "datahorizon.cli", source, *command,
                                     "--report-json", companion, "--overwrite"],
                                    text=True, capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("native workbook", json.loads(result.stderr)["message"])
            self.assertFalse(output.exists())
            self.assertFalse(companion.exists())
            self.assertEqual(source.read_bytes(), before)
