# SPDX-License-Identifier: GPL-3.0-only
"""A service that a program started stops by itself, in order, when that program is gone, however it ended.

Each test gives its processes a temporary directory of their own. A service keeps its staging directory there, named
after its process ID, and removes it only in its orderly shutdown."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from datahorizon.client import Client, LocalService
from datahorizon.query_storage import alive

PACKAGE = Path(sys.modules["datahorizon.client"].__file__).resolve().parent
STOP_LIMIT = 10  # seconds. The service needs about one. Before it followed its owner, it never stopped
# Windows has one way to end another process, and send_signal(SIGTERM) uses it there.
SIGNALS = ("SIGTERM",) if os.name == "nt" else ("SIGTERM", "SIGKILL")

# An SDK program. After {then} it waits for its standard input to end, and then ends without closing anything.
PROGRAM = """
import gc, sys, time
sys.path.insert(0, sys.argv[1])
from datahorizon.client import LocalService
service = LocalService({options})
book = service.client.open(sys.argv[2], create=True)
{then}
print("ready", flush=True)
sys.stdin.read()
"""


def wait_until(check, seconds=STOP_LIMIT):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        if check(): return True
        time.sleep(.05)
    return bool(check())


def running(pid):
    """Whether the process still runs. On Linux one that has ended can stay in the process list for a while."""
    try: return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except (OSError, IndexError): return alive(pid)


class OwnerTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.staging = self.root/"staging"; self.staging.mkdir()
        self.path = self.root/"book.dhwb"
        self.addCleanup(self.end_services)

    def services(self):
        return [int(directory.name.split("-")[1]) for directory in self.staging.glob("datahorizon-[0-9]*")]

    def end_services(self):
        """Only a failed test leaves one running."""
        for pid in self.services():
            if running(pid): os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))

    def start(self, *command, **options):
        streams = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.PIPE)
        process = subprocess.Popen([sys.executable, "-I", "-B", *map(str, command)], text=True,
                                   env={**os.environ, "TMPDIR": str(self.staging)}, **{**streams, **options})
        def end():
            if process.poll() is None: process.kill()
            process.communicate()
        self.addCleanup(end)
        return process

    def service_of(self, owner):
        """The process ID of the service that the owner has started."""
        self.assertTrue(wait_until(lambda: self.services() or owner.poll() is not None, 30), "no service started")
        self.assertIsNone(owner.poll(), "the owner has ended too early")
        (pid,) = self.services()
        return pid

    def end(self, owner, ending):
        if ending == "exit": owner.stdin.close(); owner.stdin = None
        else: owner.send_signal(getattr(signal, ending))
        owner.wait(timeout=STOP_LIMIT)

    def assert_stopped_in_order(self, pid):
        self.assertTrue(wait_until(lambda: not running(pid)), "the service outlived its owner")
        self.assertEqual(list(self.staging.iterdir()), [], "the service skipped its orderly shutdown")
        self.assertEqual(list(self.root.glob(self.path.name+"-*")), [], "the service did not close the workbook")

    def first_row(self):
        """What another service reads from the workbook."""
        with LocalService() as client:
            self.assertEqual(client.inspect_native(self.path)["sqlite_integrity"], "ok")
            with client.open(self.path, readonly=True) as book:
                return {cell["col"]: cell["value"] for cell in book.read(r1=1, c1=1, r2=1, c2=9)["cells"]}


class OwnerEndTests(OwnerTestCase):
    def program(self, then="", options=""):
        program = self.start("-c", PROGRAM.format(then=then, options=options), PACKAGE.parent, self.path)
        return program, self.service_of(program)

    def test_the_service_of_a_killed_cli_stops(self):
        with LocalService() as client, client.open(self.path, create=True): pass
        # Both commands open the workbook and wait for JSON. Only apply gives its service a process group of its own.
        for command in ("charts", "create"), ("apply",):
            for ending in SIGNALS:
                with self.subTest(command=command, ending=ending):
                    cli = self.start(PACKAGE/"launch_cli.py", self.path, *command)
                    pid = self.service_of(cli)
                    time.sleep(.5)  # for the CLI to open the workbook
                    self.assertIsNone(cli.poll()); self.assertTrue(running(pid))
                    self.end(cli, ending)
                    self.assert_stopped_in_order(pid)

    def test_the_service_of_an_sdk_program_stops_with_it_and_keeps_its_edits(self):
        for options in "", "owner_channel=True":
            for ending in (*SIGNALS, "exit"):
                with self.subTest(options=options, ending=ending):
                    self.path = self.root/f"book-{options}-{ending}.dhwb"
                    program, pid = self.program("book.set(1, 1, 'kept')", options)
                    self.assertEqual(program.stdout.readline(), "ready\n")
                    self.end(program, ending)
                    self.assert_stopped_in_order(pid)
                    self.assertEqual(self.first_row(), {1: "kept"})

    def test_an_edit_that_is_running_is_stored_as_a_whole_or_not_at_all(self):
        entered, rule = self.root/"entered", self.root/"rule.py"
        rule.write_text("import pathlib, time\n\n\ndef on_change(context, changes):\n"
                        "    context.set('Sheet1!B1', 'from the rule')\n"
                        f"    pathlib.Path({str(entered)!r}).touch()\n"
                        "    time.sleep(1)\n"
                        "    context.set('Sheet1!C1', 'from the rule')\n", encoding="utf-8")
        program, pid = self.program("book.set(1, 1, 'edit')", f"{str(rule)!r}")
        self.assertTrue(wait_until(entered.exists, 30))
        self.end(program, SIGNALS[-1])
        self.assert_stopped_in_order(pid)
        self.assertIn(self.first_row(), ({}, {1: "edit", 2: "from the rule", 3: "from the rule"}))

    def test_a_program_that_keeps_only_the_client_keeps_its_service(self):
        # A LocalService that Python discards would close the pipe, and the service would take that for the program's end.
        program, pid = self.program("client = service.client\ndel service, book\ngc.collect()\ntime.sleep(1.5)\n"
                                    "client.request('/v1/capabilities')")
        self.assertEqual(program.stdout.readline(), "ready\n")
        self.end(program, "exit")
        self.assert_stopped_in_order(pid)


class ServiceInputTests(OwnerTestCase):
    def test_a_service_started_directly_runs_on_without_input(self):
        cases = dict(empty=dict(stdin=subprocess.DEVNULL), ended=dict())
        if os.name != "nt": cases["closed"] = dict(stdin=None, preexec_fn=lambda: os.close(0))
        services = {name: self.start(PACKAGE/"launch.py", **options) for name, options in cases.items()}
        services["ended"].stdin.close(); services["ended"].stdin = None
        ready = {name: json.loads(service.stdout.readline()) for name, service in services.items()}
        time.sleep(1.5)  # A service that is asked to stop notices within half a second.
        for name, service in services.items():
            with self.subTest(name):
                self.assertIsNone(service.poll())
                Client(ready[name]["url"], ready[name]["token"]).request("/v1/capabilities")

    def test_an_owner_that_is_gone_before_the_service_is_ready(self):
        for option in "--stop-with-owner", "--owner-channel":
            with self.subTest(option, reader=True):
                service = self.start(PACKAGE/"launch.py", option, stdin=subprocess.DEVNULL)
                output, errors = service.communicate(timeout=30)
                self.assertIn("url", json.loads(output))
                self.assertEqual((service.returncode, errors), (0, ""))
                self.assertEqual(list(self.staging.iterdir()), [])
            with self.subTest(option, reader=False):  # Nobody can read the ready line either.
                reading, writing = os.pipe(); os.close(reading)
                try: service = self.start(PACKAGE/"launch.py", option, stdin=subprocess.DEVNULL, stdout=writing)
                finally: os.close(writing)
                service.communicate(timeout=30)
                self.assertEqual(list(self.staging.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "Windows workers do not inherit the standard input of the service")
    def test_a_program_that_a_rule_starts_finds_an_empty_standard_input(self):
        # With the owner's pipe it would wait for the owner until the rule's time is over.
        rule = self.root/"rule.py"
        rule.write_text("import subprocess\n\n\ndef on_change(context, changes):\n"
                        "    context.set('Sheet1!B1', subprocess.run(['cat'], capture_output=True, check=True).stdout.decode() + 'end')\n",
                        encoding="utf-8")
        for channel in False, True:
            with self.subTest(owner_channel=channel), LocalService(rule, owner_channel=channel) as client, \
                    client.open(self.root/f"{channel}.dhwb", create=True) as book:
                book.set(1, 1, "edit")
                self.assertEqual(book.read(r1=1, c1=2, r2=1, c2=2)["cells"][0]["value"], "end")


if __name__ == "__main__":
    unittest.main()
