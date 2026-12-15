# SPDX-License-Identifier: GPL-3.0-only
"""The CLI must distinguish a published export from later diagnostic failures."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from datahorizon import cli
from datahorizon.client import APIError, LocalService, WorkbookClient


class ExportOutcomeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "sample.dhwb"
        with LocalService() as client, client.open(self.source, create=True) as book:
            book.set(1, 1, "=6*7")
            book.create_table("Data", [dict(name="Amount", type="integer")])
            book.insert_records("Data", [dict(Amount=42)])
        self.cli = [sys.executable, "-m", "datahorizon.cli", self.source]

    def broken_pipe(self, *arguments, stdin=None):
        with subprocess.Popen([*self.cli, *arguments], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            proc.stdout.close()
            proc.stdout = None
            _, stderr = proc.communicate(input=stdin, timeout=30)
            self.assertEqual(proc.returncode, 1, stderr)
            return json.loads(stderr)

    def check_file(self, error, output):
        self.assertEqual(error["outcome"], "committed")
        self.assertEqual(error["path"], str(output))
        self.assertEqual(error["receipt"]["path"], str(output))
        self.assertEqual(error["receipt"]["bytes"], output.stat().st_size)
        self.assertNotIn("operation_id", error)

    def test_report_failure_keeps_the_workbook_receipt_and_printed_warnings(self):
        output = self.root / "complete.xlsx"
        report = self.root / "missing" / "report.json"
        run = subprocess.run([*self.cli, "export-spreadsheet", output, "--report-json", report],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 1)
        self.assertTrue(zipfile.is_zipfile(output))
        self.assertFalse(report.exists())
        self.assertIn("Conversion report", run.stdout)
        error = json.loads(run.stderr)
        self.assertEqual(error["code"], "EXPORT_REPORT_FAILED")
        self.assertEqual(error["phase"], "report")
        self.assertEqual(error["report_path"], str(report))
        self.check_file(error, output)
        self.assertEqual(error["receipt"]["sha256"], hashlib.sha256(output.read_bytes()).hexdigest())

    def test_closed_stdout_keeps_the_report_and_export(self):
        output, report = self.root / "complete.ods", self.root / "summary.json"
        error = self.broken_pipe("export-spreadsheet", output, "--report-json", report)
        self.assertEqual(error["code"], "OUTPUT_FAILED")
        self.check_file(error, output)
        self.assertEqual(error["receipt"]["report_path"], str(report))
        self.assertEqual(json.loads(report.read_text())["sha256"], error["receipt"]["sha256"])

    def test_both_follow_up_failures_share_one_diagnostic(self):
        output = self.root / "complete.xlsx"
        report = self.root / "missing" / "summary.json"
        error = self.broken_pipe("export-spreadsheet", output, "--report-json", report)
        self.check_file(error, output)
        self.assertEqual(error["code"], "OUTPUT_FAILED")
        self.assertEqual(error["report_error"]["code"], "EXPORT_REPORT_FAILED")
        self.assertEqual(error["report_error"]["report_path"], str(report))
        self.assertNotIn("report_path", error["receipt"])

    def test_closed_stdout_identifies_local_table_and_query_exports(self):
        for arguments, stdin in ((["table-export", "Data", "csv"], None),
                                 (["query", "run", "--export", "csv"], '{"sql":"SELECT Amount FROM Data"}')):
            with self.subTest(command=arguments[0]):
                output = self.root / (arguments[0] + ".csv")
                error = self.broken_pipe(*arguments, "--output", output, stdin=stdin)
                self.assertEqual(output.read_text(), "Amount\n42\n")
                self.assertEqual(error["code"], "OUTPUT_FAILED")
                self.check_file(error, output)

    def test_closed_stdout_identifies_saved_svg_without_echoing_it(self):
        output = self.root / "plot.svg"
        with LocalService() as client, client.open(self.source) as book:
            book.apply("edit", cells=[dict(row=r, col=c, source=value)
                                      for r, values in enumerate((("Name", "Price"), ("A", "7"), ("B", "5")), 1)
                                      for c, value in enumerate(values, 1)])
            spec = book.suggest_chart("Sheet1", r1=1, c1=1, r2=3, c2=2)["spec"]
            chart = book.create_chart(spec)["chart_id"]
        error = self.broken_pipe("charts", "render", chart, "--width", "320", "--height", "200", "--svg-out", output)
        self.assertIn("<svg", output.read_text())
        self.assertNotIn("<svg", json.dumps(error))
        self.assertEqual(error["code"], "OUTPUT_FAILED")
        self.check_file(error, output)

    def test_query_release_error_cannot_reject_an_already_published_file(self):
        output = self.root / "query.csv"
        query = WorkbookClient.query
        def release_failure(book, job_id, action=None, **page):
            if action == "release":
                raise APIError(503, {"code":"RELEASE_FAILED", "message":"Injected", "outcome":"rejected"})
            return query(book, job_id, action, **page)
        stderr = StringIO()
        argv = ["datahorizon.cli", str(self.source), "query", "run", "--export", "csv", "--output", str(output)]
        with patch.object(WorkbookClient, "query", release_failure), patch.object(sys, "argv", argv), \
                patch.object(sys, "stdin", StringIO('{"sql":"SELECT Amount FROM Data"}')), \
                redirect_stdout(StringIO()), redirect_stderr(stderr), self.assertRaises(SystemExit) as status:
            cli.main()
        self.assertEqual(status.exception.code, 1)
        error = json.loads(stderr.getvalue())
        self.assertEqual(error["code"], "EXPORT_FOLLOWUP_FAILED")
        self.assertEqual(error["cause"]["code"], "RELEASE_FAILED")
        self.assertEqual(error["cause"]["outcome"], "rejected")
        self.check_file(error, output)

    def test_unpublished_file_is_still_rejected(self):
        output = self.root / "missing" / "no.xlsx"
        run = subprocess.run([*self.cli, "export-spreadsheet", output], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 1)
        error = json.loads(run.stderr)
        self.assertEqual(error["outcome"], "rejected")
        self.assertNotIn("receipt", error)
        self.assertFalse(output.exists())

    def test_report_link_cleanup_distinguishes_export_and_import(self):
        unlink = os.unlink
        def deny_report_cleanup(path, **kwargs):
            if Path(path).name.startswith(".datahorizon-write-"):
                raise PermissionError("injected")
            return unlink(path, **kwargs)
        output = self.root / "written.xlsx"
        for command in ("export-spreadsheet", "import-spreadsheet"):
            report = self.root / (command + ".json")
            argv = ["datahorizon.cli", str(self.source), command, str(output), "--report-json", str(report)]
            if command == "import-spreadsheet":
                argv.extend(["--yes", "--add-sheets"])
            stderr = StringIO()
            with patch.object(sys, "argv", argv), patch("os.unlink", side_effect=deny_report_cleanup), \
                    redirect_stdout(StringIO()), redirect_stderr(stderr), self.assertRaises(SystemExit) as status:
                cli.main()
            self.assertEqual(status.exception.code, 1)
            error = json.loads(stderr.getvalue())
            self.assertEqual(error["code"], "CLEANUP_FAILED")
            if command == "export-spreadsheet":
                self.check_file(error, output)
                self.assertEqual(error["receipt"]["report_path"], str(report))
                detail = error["cause"]
            else:
                self.assertEqual(error["outcome"], "rejected")
                detail = error["report"]
            self.check_file(detail, report)
            self.assertTrue(report.samefile(detail["temporary_path"]))
        with LocalService() as client, client.open(self.source) as book:
            self.assertEqual(len(book.info["sheets"]), 1)

    def test_download_cleanup_failure_retains_verified_digest_and_state(self):
        output = self.root / "download.xlsx"
        with LocalService() as client, client.open(self.source) as book:
            with patch("os.unlink", side_effect=PermissionError("injected")), self.assertRaises(OSError) as failure:
                book.export_spreadsheet_file(output)
            error = failure.exception.body
            self.check_file(error, output)
            self.assertEqual(error["receipt"]["state"], book.state)
            self.assertEqual(error["receipt"]["sha256"], hashlib.sha256(output.read_bytes()).hexdigest())
            self.assertTrue(output.samefile(error["temporary_path"]))
