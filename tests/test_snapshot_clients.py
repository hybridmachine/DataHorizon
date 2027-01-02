# SPDX-License-Identifier: GPL-3.0-only
"""Native copy ownership, acknowledgement and recovery across managed clients."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from datahorizon import client as sdk
from datahorizon.cli import emit_result
from datahorizon.engine import Workbook
from datahorizon.service import openapi


class SnapshotClients(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name).resolve() / "source.dhwb"
        self.destination = self.source.with_name("copy with spaces Ω.dhwb")

    def cli(self, *args, client=None):
        connection = ["--url", client.url] if client else []
        env = {**os.environ, "DATAHORIZON_TOKEN": client.token} if client else None
        return subprocess.run([sys.executable, "-m", "datahorizon.cli", *connection, *args],
                              env=env, text=True, capture_output=True, timeout=25)

    def test_read_only_sdk_snapshot_keeps_fixed_array_receipts_and_independent_data(self):
        with sdk.LocalService() as client:
            with client.open(self.source, create=True) as book:
                book.apply("edit", cells=[dict(row=r, col=1, source=str(r)) for r in (1, 2, 3)])
                receipt = book.set_fixed_array(1, 2, 3, 2, "=A1:A3*2")
            original = self.source.read_bytes()
            with client.open(self.source, readonly=True) as book:
                before = book.state
                result = book.snapshot(self.destination)
                self.assertEqual(result, dict(path=str(self.destination), outcome="committed"))
                self.assertEqual(book.state, before)
                self.assertIsNone(book.pending_operation)
                with self.assertRaises(sdk.APIError) as same_file:
                    book.snapshot(self.source)
                self.assertEqual(same_file.exception.body["code"], "SAME_FILE")
            self.assertEqual(self.source.read_bytes(), original)
            with self.assertRaises(ValueError):
                book.snapshot(self.source.with_name("closed.dhwb"))
            report = client.inspect_native(self.destination)
            self.assertTrue(report["inputs"]["inputs_valid"])
            self.assertEqual(report["format_version"], 17)
            with client.open(self.destination) as copied:
                self.assertEqual(copied.outcome(receipt["operation_id"]), receipt)
                self.assertEqual(copied.read(r2=3, c2=2)["fixed_arrays"], [[1, 2, 3, 2]])
                copied.set(3, 1, "8")
                self.assertEqual(copied.read(r1=3, r2=3, c1=2, c2=2)["cells"][0]["value"], 16)
            with client.open(self.source, readonly=True) as source:
                self.assertEqual(source.read(r1=3, r2=3, c1=2, c2=2)["cells"][0]["value"], 6)

    def test_cli_local_and_attached_copy_never_replace_a_destination(self):
        with sdk.LocalService() as client:
            with client.open(self.source, create=True) as book:
                book.set(1, 1, "7")
                attached = self.source.with_name("attached.dhwb")
                result = self.cli(self.source, "snapshot", attached, client=client)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), dict(path=str(attached), outcome="committed"))
                book.set(1, 1, "12")
                with client.open(attached, readonly=True) as copy:
                    self.assertEqual(copy.read()["cells"][0]["value"], 7)
            original = self.source.read_bytes()
            result = self.cli(self.source, "snapshot", self.destination)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), dict(path=str(self.destination), outcome="committed"))
            self.assertEqual(self.source.read_bytes(), original)
            saved = self.destination.read_bytes()
            conflict = self.cli(self.source, "snapshot", self.destination)
            self.assertNotEqual(conflict.returncode, 0)
            failure = json.loads(conflict.stderr)
            self.assertEqual(failure["copy_outcome"], "incomplete")
            self.assertTrue(failure["destination_requires_inspection"])
            self.assertEqual(self.destination.read_bytes(), saved)
            self.assertTrue(json.loads(self.cli(self.destination, "inspect").stdout)["inputs"]["inputs_valid"])

    @unittest.skipUnless(os.name == "posix", "Requires unprivileged link creation")
    def test_existing_dangling_link_is_not_a_new_snapshot_path(self):
        unrelated = self.source.with_name("unrelated.dhwb")
        self.destination.symlink_to(unrelated)
        with closing(Workbook(self.source, create=True)) as book:
            with self.assertRaises(FileExistsError):
                book.snapshot(self.destination)
        with sdk.LocalService() as client, client.open(self.source, readonly=True) as book:
            with self.assertRaises(sdk.APIError):
                book.snapshot(self.destination)
        self.assertTrue(self.destination.is_symlink())
        self.assertFalse(unrelated.exists())

    @unittest.skipUnless(os.name == "posix", "Requires unprivileged link creation")
    def test_create_does_not_follow_dangling_final_links_or_journals(self):
        target = self.source.with_name("missing.dhwb")
        self.destination.symlink_to(target)
        with self.assertRaises(FileExistsError):
            Workbook(self.destination, create=True).close()
        with sdk.LocalService() as client:
            with self.assertRaises(sdk.APIError):
                client.open(self.destination, create=True)
            journal = self.source.with_name(self.source.name + "-journal")
            journal.symlink_to(target)
            with self.assertRaises(sdk.APIError) as failure:
                client.open(self.source, create=True)
            self.assertEqual(failure.exception.body["code"], "SQLITE_FILE_CONFLICT")
        self.assertTrue(self.destination.is_symlink())
        self.assertTrue(journal.is_symlink())
        self.assertFalse(target.exists())
        self.assertFalse(self.source.exists())

    def test_native_destinations_cannot_take_another_workbooks_sidecar_names(self):
        with sdk.LocalService() as client, client.open(self.source, create=True) as book:
            book.set(1, 1, "13")
            for suffix in ("-journal", "-wal", "-shm"):
                target = self.source.with_name(self.source.name + suffix)
                with self.assertRaises(sdk.APIError) as copy:
                    book.snapshot(target)
                self.assertEqual(copy.exception.body["code"], "SQLITE_FILE_CONFLICT")
                self.assertEqual(copy.exception.status, 409)
                with self.assertRaises(sdk.APIError) as create:
                    client.open(target, create=True)
                self.assertEqual(create.exception.body["code"], "SQLITE_FILE_CONFLICT")
                self.assertFalse(target.exists())
            book.set(1, 1, "17")
            self.assertEqual(book.read(r2=1, c2=1)["cells"][0]["value"], 17)

    def test_cli_preserves_recovery_files_for_both_native_commands(self):
        Workbook(self.source, create=True).close()
        wal = self.destination.with_name(self.destination.name + "-wal")
        wal.write_bytes(b"external changes")
        for args in ((self.destination, "create"), (self.source, "snapshot", self.destination)):
            with self.subTest(command=args[1]):
                result = self.cli(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(json.loads(result.stderr)["code"], "SQLITE_FILE_CONFLICT")
                self.assertFalse(self.destination.exists())
                self.assertEqual(wal.read_bytes(), b"external changes")

    @unittest.skipUnless(os.name == "posix", "Requires unprivileged link creation")
    def test_existing_opens_and_parent_links_still_resolve(self):
        parent = self.source.parent / "alias"
        parent.symlink_to(self.source.parent, target_is_directory=True)
        alias = self.source.with_name("other.dhwb")
        with sdk.LocalService() as client:
            with client.open(parent / self.source.name, create=True) as book:
                book.set(1, 1, "3")
                result = book.snapshot(parent / self.destination.name)
                self.assertEqual(result["path"], str(self.destination))
            alias.symlink_to(self.destination)
            with client.open(alias, readonly=True) as book:
                self.assertEqual(book.info["path"], str(self.destination))
                self.assertEqual(book.read(r2=1, c2=1)["cells"][0]["value"], 3)

    def test_lost_response_retains_the_copy_for_inspection_without_reissuing(self):
        with sdk.LocalService() as client, client.open(self.source, create=True) as book:
            book.set(1, 1, "7")
            request = client.request

            def drop_response(*args, timeout):
                self.assertEqual(timeout, sdk.SAVE_SECONDS)
                request(*args, timeout=timeout)
                raise ConnectionResetError("Acknowledgement lost")

            with patch.object(client, "request", side_effect=drop_response) as send:
                with self.assertRaises(sdk.SnapshotOutcomeUnknown) as error:
                    book.snapshot(self.destination)
                send.assert_called_once()
            self.assertEqual(error.exception.body["copy_outcome"], "unknown")
            self.assertTrue(error.exception.body["destination_requires_inspection"])
            self.assertEqual(error.exception.body["destination"], str(self.destination))
            self.assertIsNone(book.pending_operation)
            self.assertTrue(client.inspect_native(self.destination)["inputs"]["inputs_valid"])

    def test_invalid_responses_and_pending_writes(self):
        with sdk.LocalService() as client, client.open(self.source, create=True) as book:
            with patch.object(client, "request") as send:
                book.pending_operation = "unresolved"
                try:
                    with self.assertRaises(sdk.UnknownOutcome):
                        book.snapshot(self.destination)
                finally:
                    book.pending_operation = None
                for invalid in ("", "bad\x00path"):
                    with self.assertRaises(ValueError):
                        book.snapshot(invalid)
                send.assert_not_called()
                for response in (None, {}, {"path": str(self.source), "outcome": "committed"},
                                 {"path": str(self.destination), "outcome": "unknown"}):
                    send.return_value = response
                    with self.assertRaises(sdk.SnapshotOutcomeUnknown):
                        book.snapshot(self.destination)
                self.assertEqual(send.call_count, 4)
                send.side_effect = sdk.APIError(500, {"code": "INTERNAL_ERROR", "outcome": "unknown"})
                with self.assertRaises(sdk.SnapshotOutcomeUnknown) as failure:
                    book.snapshot(self.destination)
                self.assertIs(failure.exception.__cause__, send.side_effect)

    def test_cli_output_failure_keeps_the_committed_path(self):
        receipt = dict(path=str(self.destination), outcome="committed")
        output, error = StringIO(), StringIO()
        output.close()
        with redirect_stdout(output), redirect_stderr(error), self.assertRaises(SystemExit):
            emit_result(json.dumps(receipt), receipt, "snapshot")
        self.assertEqual(json.loads(error.getvalue())["receipt"], receipt)

    def test_openapi_distinguishes_existing_inspection_source_from_new_destination(self):
        spec = openapi()
        snapshot = spec["paths"]["/v1/workbooks/{workbook}/snapshot"]["post"]
        inspect = spec["paths"]["/v1/recovery/inspect"]["post"]
        def ref(schema):
            return schema["content"]["application/json"]["schema"]["$ref"].split("/")[-1]

        self.assertEqual(ref(snapshot["requestBody"]), "SnapshotRequest")
        self.assertEqual(ref(inspect["requestBody"]), "InspectionRequest")
        self.assertEqual(ref(snapshot["responses"]["200"]), "SnapshotResult")
        schemas = spec["components"]["schemas"]
        for schema, field in (("OpenRequest", "create"), ("SnapshotRequest", "path")):
            self.assertIn("SQLITE_FILE_CONFLICT", schemas[schema]["properties"][field]["description"])
        self.assertEqual(set(schemas["SnapshotResult"]["required"]), {"outcome", "path"})
        self.assertIn("copy_outcome", schemas["Error"]["properties"])
