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
from datahorizon.client import Client, LocalService, write_file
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

    def write(self, kind, target, overwrite=False):
        if kind == "bounded":
            return publish(self.snapshot, target, self.native, current=lambda: None, overwrite=overwrite)
        if kind == "download":
            response = BytesIO(b"export")
            response.headers = {"Content-Length": "6"}
            client = Client("http://127.0.0.1:1", "test")
            with patch.object(client, "_open", return_value=nullcontext(response)):
                return client.download("test", target, native=self.native, overwrite=overwrite)
        return write_file(target, b"export", overwrite=overwrite)

    def test_completed_replace_never_removes_a_reused_temporary_name(self):
        replace = os.replace
        for kind in ("bounded", "download", "report"):
            with self.subTest(writer=kind):
                target = self.root / kind
                target.write_bytes(b"old")
                def reuse(temporary, destination):
                    replace(temporary, destination)
                    Path(temporary).write_bytes(b"external")
                with patch("os.replace", side_effect=reuse) as moved:
                    self.write(kind, target, overwrite=True)
                self.assertEqual(target.read_bytes(), b"export")
                self.assertEqual(Path(moved.call_args.args[0]).read_bytes(), b"external")

    def test_failed_unlink_after_link_retains_committed_outcome(self):
        for kind in ("bounded", "download", "report"):
            with self.subTest(writer=kind):
                target = self.root / kind
                with patch("os.unlink", side_effect=PermissionError("injected")) as unlink:
                    with self.assertRaises(OSError) as failure:
                        self.write(kind, target)
                self.assertEqual(target.read_bytes(), b"export")
                unlink.assert_called_once()
                body = failure.exception.body
                self.assertEqual(body["phase"], "cleanup")
                self.assertEqual(body["outcome"], "committed")
                self.assertEqual(body["receipt"]["bytes"], 6)
                self.assertEqual(body["path"], str(target))
                self.assertTrue(target.samefile(body["temporary_path"]))

    def test_replaced_stage_cannot_publish_or_delete_another_writers_data(self):
        target = self.root / "out.csv"
        def replace():
            temporary, = self.root.glob(".datahorizon-export-*")
            temporary.rename(self.root / "moved")
            temporary.write_bytes(b"external")
        with self.assertRaises(OSError):
            publish(self.snapshot, target, self.native, current=replace)
        self.assertFalse(target.exists())
        remaining, = self.root.glob(".datahorizon-export-*")
        self.assertEqual(remaining.read_bytes(), b"external")

    def test_cleanup_failure_preserves_primary_failure(self):
        target = self.root / "unchanged.csv"
        def changed():
            raise ValueError("stale source")
        with patch("os.unlink", side_effect=PermissionError("injected")):
            with self.assertRaisesRegex(ValueError, "stale source") as failure:
                publish(self.snapshot, target, self.native, current=changed)
        self.assertFalse(target.exists())
        temporary = Path(failure.exception.cleanup_errors[0]["temporary_path"])
        self.assertEqual(temporary.read_bytes(), b"export")

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions")
    def test_overwrite_copies_only_ordinary_permissions(self):
        target = self.root / "output.xlsx"
        target.write_bytes(b"old")
        target.chmod(0o7640)
        self.write("download", target, overwrite=True)
        self.assertEqual(target.stat().st_mode & 0o7777, 0o640)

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
