# SPDX-License-Identifier: GPL-3.0-only
"""Managed SQL four-path parity against a real LocalService (GH-194 Wave 2).

The same Customers + Orders workbook is driven through raw REST, the Python SDK,
the managed CLI (`sql exec`, attached with --url to the same service) and a
workbook macro calling ctx.sql(). A required table_change binding (module
`audit`) imports the sibling workbook module `validators`, rejects any order
whose qty exceeds 50 and writes the audit total SUM(qty) to Sheet1!D1. Because
the audit value is derived from table state, a single Undo/Redo restores it
exactly even though the binding also runs during Undo and Redo.

Code is approved at runtime through the service owner channel, never by a
request field. Nothing here is mocked.

Run: PYTHONPATH=service python3 -m unittest tests/test_managed_sql_parity.py -v
"""
from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

import datahorizon
from datahorizon.client import APIError, LocalService

SERVICE_DIR = str(Path(datahorizon.__file__).resolve().parents[1])
QTY_CAP = 50

SEED = [dict(code="O%03d" % i, cust_code="C1" if i <= 25 else "C2", qty=i % 10 + 1, status="open") for i in range(1, 51)]
BASELINE = {row["code"]: row["qty"] for row in SEED}
BASELINE_TOTAL = sum(BASELINE.values())  # 275

BUMP_SQL = "UPDATE Orders SET qty = qty + :delta WHERE cust_code = :cust RETURNING code, qty"
BUMP_PARAMETERS = [dict(name="delta", type="integer", nullable=False), dict(name="cust", type="text", nullable=False)]
BUMP_VALUES = dict(delta=2, cust="C1")
BUMP_CLI = ("--param", "delta:integer=2", "--param", "cust=C1")
BUMPED = {row["code"]: row["qty"] + (2 if row["cust_code"] == "C1" else 0) for row in SEED}
BUMPED_TOTAL = sum(BUMPED.values())  # 325
BUMP_RETURNING = sorted([row["code"], row["qty"] + 2] for row in SEED if row["cust_code"] == "C1")
BUMP_LABEL = "SQL change (25 rows)"

# Touches all 50 rows; exactly one (O050) breaks the qty cap.
SPIKE_SQL = "UPDATE Orders SET qty = CASE WHEN code = :bad THEN 99 ELSE qty + 1 END"
SPIKE_PARAMETERS = [dict(name="bad", type="text", nullable=False)]
SPIKE_VALUES = dict(bad="O050")

VALIDATORS_SOURCE = '''"""Shared order rule; the audit binding imports this sibling workbook module."""
QTY_CAP = 50


def check_orders(ctx):
    found = ctx.sql('SELECT code, qty FROM Orders WHERE qty > :cap ORDER BY code', {'cap': QTY_CAP})
    if found['rows']:
        raise ValueError('qty above %d: %s' % (QTY_CAP, ', '.join('%s=%s' % (code, qty) for code, qty in found['rows'])))
'''

AUDIT_SOURCE = '''from validators import check_orders


def on_orders(ctx, changes):
    check_orders(ctx)
    total = ctx.sql('SELECT COALESCE(SUM(qty), 0) AS total FROM Orders')['rows'][0][0]
    ctx.set('Sheet1!D1', total)
'''

OPS_SOURCE = '''import json

BUMP_SQL = %r
SPIKE_SQL = %r


def bump(ctx, delta, cust):
    result = ctx.sql(BUMP_SQL, {'delta': delta, 'cust': cust})
    return json.dumps(dict(mode=result['mode'], summary=result['summary'], returning=result['returning']), sort_keys=True)


def spike(ctx, bad):
    result = ctx.sql(SPIKE_SQL, {'bad': bad})
    return json.dumps(dict(mode=result['mode'], summary=result['summary']), sort_keys=True)


def partial_then_denied(ctx):
    ctx.sql('UPDATE Orders SET qty = qty + 1')
    ctx.sql('DELETE FROM dh_meta')
    return 'unreachable'
''' % (BUMP_SQL, SPIKE_SQL)

TEXT_RESULT = dict(type="text", nullable=False)
OPS_MACROS = [
    dict(name="bump", parameters=[dict(name="delta", type="integer", nullable=False), dict(name="cust", type="text", nullable=False)],
         result=TEXT_RESULT),
    dict(name="spike", parameters=[dict(name="bad", type="text", nullable=False)], result=TEXT_RESULT),
    dict(name="partial_then_denied", parameters=[], result=TEXT_RESULT),
]

QUERY_NAME = "Order totals"
QUERY_SQL = "SELECT cust_code, SUM(qty) AS total_qty, COUNT(*) AS order_count FROM Orders GROUP BY cust_code ORDER BY cust_code"
CHART_SPEC = {
    "spec_version": 1, "type": "column",
    "categories": {"source": {"kind": "table", "table": "Orders", "column": "code"}},
    "series": [{"name": {"text": "qty"}, "values": {"source": {"kind": "table", "table": "Orders", "column": "qty"}}}],
}


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def normalized(summary):
    """Table identities differ per workbook; every count and byte charge must match exactly."""
    return {**summary, "tables": [{key: value for key, value in table.items() if key != "table_id"} for table in summary["tables"]]}


def expected_totals(rows):
    sums = {}
    for row in SEED:
        entry = sums.setdefault(row["cust_code"], [0, 0])
        entry[0] += rows[row["code"]]
        entry[1] += 1
    return [[customer, total, count] for customer, (total, count) in sorted(sums.items())]


@dataclass
class Fixture:
    path: Path
    book: object
    orders_id: str
    chart_id: str


class ManagedSqlParityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        # The conflicting CLI replay deliberately leaves an unknown outcome.
        # Its handle stays open until service shutdown. On Windows the file
        # must be released before the temporary directory can be removed.
        self.service = LocalService(owner_channel=True)
        self.addCleanup(self.service.close)
        self.client = self.service.client

    # -- fixture -----------------------------------------------------------------------------------------------

    def make_workbook(self, name):
        path = self.temp / (name + ".dhwb")
        book = self.client.open(path, create=True)
        self.addCleanup(book.close)
        book.create_table("Customers", [dict(name="code", type="text", required=True, unique=True),
                                        dict(name="name", type="text", required=True)])
        orders_id = book.create_table("Orders", [dict(name="code", type="text", required=True, unique=True),
                                                 dict(name="cust_code", type="text", required=True),
                                                 dict(name="qty", type="integer", required=True),
                                                 dict(name="status", type="text", required=True)])["table"]["id"]
        book.create_relationship("orders_customer", "Customers", "code", "Orders", "cust_code")
        book.insert_records("Customers", [dict(code="C1", name="Acme"), dict(code="C2", name="Beta")])
        for module, source, macros in (("validators", VALIDATORS_SOURCE, []), ("audit", AUDIT_SOURCE, []), ("ops", OPS_SOURCE, OPS_MACROS)):
            book.save_module(module, source, macros, fingerprint=book.code()["fingerprint"])
        book.save_binding("table_change", dict(kind="table", table=orders_id), "audit", "on_orders",
                          fingerprint=book.code()["fingerprint"], required=True)
        self.service.approve(book.code()["activation_key"])
        self.assertTrue(wait_until(lambda: book.code()["approved"]), "Owner-channel approval did not reach the workbook")
        self.assertEqual(book.insert_records("Orders", SEED)["outcome"], "committed")
        self.assertEqual(self.d1(book), BASELINE_TOTAL, "The approved binding audits the seed insert")
        book.save_query(book.preview_query(QUERY_NAME, QUERY_SQL))
        chart_id = book.create_chart(CHART_SPEC, name="Order quantities")["chart_id"]
        fixture = Fixture(path, book, orders_id, chart_id)
        self.assertEqual(self.rows(fixture), BASELINE)
        return fixture

    # -- observation helpers -------------------------------------------------------------------------------------

    def rows(self, fixture):
        """Stored Orders rows read through an independent read-only SQLite connection."""
        with closing(sqlite3.connect(fixture.path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            return dict(db.execute('SELECT code, qty FROM "Orders"'))

    def d1(self, book):
        cells = book.read("Sheet1", 1, 4, 1, 4)["cells"]
        return cells[0]["value"] if cells else None

    def assert_untouched(self, fixture, state, rows=BASELINE, total=BASELINE_TOTAL):
        self.assertEqual(self.rows(fixture), rows)
        self.assertEqual(self.d1(fixture.book), total)
        self.assertEqual(fixture.book.refresh()["state"], state, "A refused or rolled-back operation never advances the state")

    def totals(self, book):
        book.refresh()
        job = book.run_saved_query(QUERY_NAME)
        deadline = time.monotonic() + 15
        while job["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.02)
            job = book.query(job["job_id"])
        self.assertEqual(job["status"], "completed", job)
        try:
            return [row["values"] for row in book.query(job["job_id"], "page")["rows"]]
        finally:
            book.query(job["job_id"], "release")

    def chart_points(self, fixture):
        fixture.book.refresh()
        resolved = fixture.book.resolve_chart(fixture.chart_id)["resolved"]
        self.assertEqual(len(resolved["series"]), 1)
        return dict(zip(resolved["categories"], resolved["series"][0]["values"]))

    def run_cli(self, fixture, *arguments):
        env = {**os.environ, "DATAHORIZON_TOKEN": self.client.token,
               "PYTHONPATH": SERVICE_DIR + os.pathsep + os.environ.get("PYTHONPATH", "")}
        return subprocess.run([sys.executable, "-m", "datahorizon.cli", "--url", self.client.url, str(fixture.path), *arguments],
                              env=env, capture_output=True, text=True, timeout=60)

    def cli_error(self, result):
        return json.loads(result.stderr.strip().splitlines()[-1])

    def rest_operation(self, book, **fields):
        return self.client.request(book.base + "/operations", dict(operation_id=str(uuid.uuid4()), **fields))

    def history(self, fixture, action, *, rest=False):
        book = fixture.book
        if rest:
            receipt = self.rest_operation(book, action=action, expected_state=book.refresh()["state"])
        else:
            book.refresh()
            receipt = book.apply(action)
        self.assertEqual(receipt["outcome"], "committed")
        return book.refresh()

    def assert_preview(self, fixture, preview, state):
        self.assertEqual(preview["state"], state)
        self.assertIs(preview["can_apply"], True)
        self.assertIs(preview["hooks_executed"], False)
        self.assertRegex(preview["review_digest"], r"^[0-9a-f]{64}$")
        summary = preview["summary"]
        self.assertEqual((summary["inserted"], summary["updated"], summary["deleted"], summary["net_rows"]), (0, 25, 0, 25))
        self.assertEqual(len(preview["samples"]), 5)
        self.assertEqual(sorted(preview["returning"]["rows"]), BUMP_RETURNING)
        # Preview ran no rule or binding and stored nothing.
        self.assert_untouched(fixture, state)

    # -- per-path apply ----------------------------------------------------------------------------------------

    def apply_rest(self, fixture):
        book = fixture.book
        state = book.refresh()["state"]
        preview = self.client.request(book.base + "/sql/preview", dict(expected_state=state, sql=BUMP_SQL, parameters=BUMP_PARAMETERS,
                                                                      values=BUMP_VALUES, sample_limit=5))
        self.assert_preview(fixture, preview, state)
        receipt = self.rest_operation(book, action="sql_execute", expected_state=state, sql=BUMP_SQL, parameters=BUMP_PARAMETERS,
                                      values=BUMP_VALUES, review_digest=preview["review_digest"])
        self.assertEqual(receipt["outcome"], "committed")
        return receipt["sql_summary"], receipt["returning"]

    def apply_sdk(self, fixture):
        book = fixture.book
        state = book.refresh()["state"]
        preview = book.sql_preview(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES, sample_limit=5)
        self.assert_preview(fixture, preview, state)
        receipt = book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES, review_digest=preview["review_digest"])
        self.assertEqual(receipt["outcome"], "committed")
        return receipt["sql_summary"], receipt["returning"]

    def apply_cli(self, fixture):
        state = fixture.book.refresh()["state"]
        dry = self.run_cli(fixture, "sql", "exec", "--sql", BUMP_SQL, *BUMP_CLI, "--dry-run", "--sample-limit", "5", "--json")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        preview = json.loads(dry.stdout)
        self.assert_preview(fixture, preview, state)
        done = self.run_cli(fixture, "sql", "exec", "--sql", BUMP_SQL, *BUMP_CLI, "--review-digest", preview["review_digest"],
                            "--operation-id", "cli-" + str(uuid.uuid4()), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        receipt = json.loads(done.stdout)
        self.assertEqual(receipt["outcome"], "committed")
        return receipt["sql_summary"], receipt["returning"]

    def apply_macro(self, fixture):
        book = fixture.book
        book.refresh()
        # ctx.sql has no preview: the same statement is reviewed through the SDK first, then run by the macro.
        preview = book.sql_preview(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES, sample_limit=5)
        self.assert_preview(fixture, preview, book.state)
        receipt = book.run_macro("ops", "bump", fingerprint=book.code()["fingerprint"], arguments=BUMP_VALUES)
        self.assertEqual(receipt["outcome"], "committed")
        result = json.loads(receipt["macro_result"])
        self.assertEqual(result["mode"], "execute")
        return result["summary"], result["returning"]

    def commit_cycle(self, fixture, path, apply):
        """Apply the bump through one path, then a single Undo and Redo; return a workbook-independent outcome."""
        book = fixture.book
        summary, returning = apply(fixture)
        label = "Macro ops.bump" if path == "macro" else BUMP_LABEL
        self.assertEqual(sorted(returning["rows"]), BUMP_RETURNING)
        self.assertEqual(self.rows(fixture), BUMPED)
        self.assertEqual(self.d1(book), BUMPED_TOTAL, "The binding wrote the audit total in the same operation")
        self.assertEqual(book.refresh()["undo"], label)
        # Undo/Redo through the same path; the CLI has no history command, so its Undo/Redo use the SDK.
        info = self.history(fixture, "undo", rest=path == "rest")
        self.assertEqual(self.rows(fixture), BASELINE)
        self.assertEqual(self.d1(book), BASELINE_TOTAL, "One Undo reverses the 25 rows and the generated Sheet1!D1 edit")
        self.assertEqual(info["redo"], label)
        self.assertNotEqual(info["undo"], label)
        info = self.history(fixture, "redo", rest=path == "rest")
        self.assertEqual(self.rows(fixture), BUMPED)
        self.assertEqual(self.d1(book), BUMPED_TOTAL)
        self.assertEqual(info["undo"], label)
        return dict(summary=normalized(summary), columns=returning["columns"], returning=sorted(returning["rows"]),
                    truncated=returning["truncated"])

    # -- tests -------------------------------------------------------------------------------------------------

    def test_committed_change_parity_across_rest_sdk_cli_and_macro(self):
        outcomes = {}
        for path, apply in (("rest", self.apply_rest), ("sdk", self.apply_sdk), ("cli", self.apply_cli), ("macro", self.apply_macro)):
            with self.subTest(path=path):
                fixture = self.make_workbook("commit-" + path)
                outcomes[path] = self.commit_cycle(fixture, path, apply)
                fixture.book.close()
        self.assertIn("rest", outcomes)
        self.assertEqual(outcomes["rest"]["columns"], ["code", "qty"])
        self.assertIs(outcomes["rest"]["truncated"], False)
        self.assertEqual((outcomes["rest"]["summary"]["updated"], outcomes["rest"]["summary"]["net_rows"]), (25, 25))
        self.assertEqual(outcomes["rest"]["summary"]["tables"],
                         [dict(table_name="Orders", inserted=0, updated=25, deleted=0, net_rows=25)])
        for path in ("sdk", "cli", "macro"):
            with self.subTest(compare=path):
                self.assertEqual(outcomes.get(path), outcomes["rest"])

    def test_rule_rollback_parity_leaves_all_50_rows_and_d1_untouched(self):
        fixture = self.make_workbook("rollback")
        book = fixture.book
        state = book.refresh()["state"]
        preview = book.sql_preview(SPIKE_SQL, parameters=SPIKE_PARAMETERS, values=SPIKE_VALUES)
        self.assertIs(preview["can_apply"], True, "Preview does not run rules, so it cannot see the violation")
        self.assertIs(preview["hooks_executed"], False)
        self.assertEqual((preview["summary"]["updated"], preview["summary"]["net_rows"]), (50, 50))
        self.assert_untouched(fixture, state)

        failures = {}
        body = dict(action="sql_execute", operation_id="rollback-rest", expected_state=state, sql=SPIKE_SQL,
                    parameters=SPIKE_PARAMETERS, values=SPIKE_VALUES)
        with self.assertRaises(APIError) as caught:
            self.client.request(book.base + "/operations", body)
        self.assertEqual(caught.exception.status, 409)
        failures["rest"] = caught.exception.body
        with self.assertRaises(APIError) as replayed:
            self.client.request(book.base + "/operations", body)
        self.assertEqual(replayed.exception.body, caught.exception.body, "A failed receipt replays without running the binding again")
        self.assert_untouched(fixture, state)

        with self.assertRaises(APIError) as caught:
            book.sql_execute(SPIKE_SQL, parameters=SPIKE_PARAMETERS, values=SPIKE_VALUES)
        self.assertEqual(caught.exception.status, 409)
        failures["sdk"] = caught.exception.body
        self.assert_untouched(fixture, state)

        result = self.run_cli(fixture, "sql", "exec", "--sql", SPIKE_SQL, "--param", "bad=O050", "--operation-id", "rollback-cli")
        self.assertEqual(result.returncode, 3, result.stderr)
        failures["cli"] = self.cli_error(result)
        self.assertEqual(failures["cli"]["operation_id"], "rollback-cli")
        self.assert_untouched(fixture, state)

        with self.assertRaises(APIError) as caught:
            book.run_macro("ops", "spike", fingerprint=book.code()["fingerprint"], arguments=SPIKE_VALUES)
        self.assertEqual(caught.exception.status, 409)
        failures["macro"] = caught.exception.body
        self.assert_untouched(fixture, state)

        for path, failure in failures.items():
            with self.subTest(path=path):
                self.assertEqual(failure["outcome"], "rolled_back")
                self.assertEqual(failure["code"], "BINDING_FAILED")
                self.assertIn("qty above 50: O050=99", failure["message"])
                self.assertEqual((failure["binding"]["module"], failure["binding"]["function"]), ("audit", "on_orders"))

        # A ctx.sql() context error after an earlier successful ctx.sql() write rolls back both.
        with self.assertRaises(APIError) as caught:
            book.run_macro("ops", "partial_then_denied", fingerprint=book.code()["fingerprint"], arguments={})
        self.assertEqual((caught.exception.body["code"], caught.exception.body["outcome"]), ("MACRO_CONTEXT", "rolled_back"))
        self.assert_untouched(fixture, state)
        self.assertNotIn("SQL change", str(book.refresh()["undo"]))

    def test_operation_id_replay_returns_stored_receipt_without_rerunning(self):
        fixture = self.make_workbook("replay")
        book = fixture.book
        expected = dict(BASELINE)

        def bumped():
            for row in SEED:
                if row["cust_code"] == "C1":
                    expected[row["code"]] += 2
            return dict(expected)

        # REST: the identical request (same operation_id and expected_state) returns the stored receipt.
        state = book.refresh()["state"]
        body = dict(action="sql_execute", operation_id="replay-rest", expected_state=state, sql=BUMP_SQL,
                    parameters=BUMP_PARAMETERS, values=BUMP_VALUES)
        first = self.client.request(book.base + "/operations", body)
        self.assertEqual(first["outcome"], "committed")
        second = self.client.request(book.base + "/operations", body)
        self.assertEqual(second, first)
        self.assertEqual(book.refresh()["state"], first["state"], "Replay did not commit again")
        self.assertEqual(self.rows(fixture), bumped(), "SQL applied once")
        self.assertEqual(self.d1(book), sum(expected.values()))
        self.assertEqual(book.outcome("replay-rest"), first)

        # SDK: resend the same request, including its original expected_state.
        book.refresh()
        state = book.state
        first = book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES, operation_id="replay-sdk")
        book.state = state
        second = book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES, operation_id="replay-sdk")
        self.assertEqual(second, first)
        self.assertEqual(book.refresh()["state"], first["state"])
        self.assertEqual(self.rows(fixture), bumped())
        self.assertEqual(self.d1(book), sum(expected.values()))

        # CLI: every invocation reads the current state, so the durable answer is `outcome`; resending the
        # same --operation-id against the newer state is refused and never applies the SQL a second time.
        done = self.run_cli(fixture, "sql", "exec", "--sql", BUMP_SQL, *BUMP_CLI, "--operation-id", "replay-cli", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        first = json.loads(done.stdout)
        self.assertEqual(first["outcome"], "committed")
        self.assertEqual(self.rows(fixture), bumped())
        lookup = self.run_cli(fixture, "outcome", "replay-cli")
        self.assertEqual(lookup.returncode, 0, lookup.stderr)
        self.assertEqual(json.loads(lookup.stdout), first)
        again = self.run_cli(fixture, "sql", "exec", "--sql", BUMP_SQL, *BUMP_CLI, "--operation-id", "replay-cli", "--json")
        self.assertEqual(again.returncode, 5, again.stderr)
        refused = self.cli_error(again)
        self.assertEqual((refused["outcome"], refused["operation_id"]), ("unknown", "replay-cli"))
        self.assertIn("different arguments", refused["message"])
        self.assert_untouched(fixture, first["state"], expected, sum(expected.values()))

    def test_stale_state_and_stale_review_reject_cleanly(self):
        fixture = self.make_workbook("stale")
        book = fixture.book
        old = book.refresh()["state"]
        review = book.sql_preview(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES)
        book.set(1, 5, "unrelated edit")  # Sheet1!E1; no binding scope covers it
        current = book.state
        self.assertNotEqual(current, old)
        refusals = {}

        def refused(name, call):
            with self.assertRaises(APIError) as caught:
                call()
            refusals[name] = (caught.exception.status, caught.exception.body["code"])

        sql = dict(sql=BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES)
        refused("rest stale state", lambda: self.rest_operation(book, action="sql_execute", expected_state=old,
                                                                review_digest=review["review_digest"], **sql))
        refused("rest stale review", lambda: self.rest_operation(book, action="sql_execute", expected_state=current,
                                                                 review_digest=review["review_digest"], **sql))
        refused("rest stale preview", lambda: self.client.request(book.base + "/sql/preview", dict(expected_state=old, **sql)))
        book.state = old
        refused("sdk stale state", lambda: book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES))
        book.refresh()
        book.state = old
        refused("sdk stale preview", lambda: book.sql_preview(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES))
        book.refresh()
        refused("sdk stale review", lambda: book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES,
                                                             review_digest=review["review_digest"]))
        self.assertEqual(refusals, {
            "rest stale state": (409, "STALE_STATE"), "rest stale review": (409, "STALE_REVIEW"),
            "rest stale preview": (409, "STALE_STATE"), "sdk stale state": (409, "STALE_STATE"),
            "sdk stale preview": (409, "STALE_STATE"), "sdk stale review": (409, "STALE_REVIEW")})
        self.assert_untouched(fixture, current)

        # The CLI always opens at the current state (it has no --expected-state); a stale --review-digest exits 4.
        dry = self.run_cli(fixture, "sql", "exec", "--sql", BUMP_SQL, *BUMP_CLI, "--dry-run", "--json")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        digest = json.loads(dry.stdout)["review_digest"]
        book.refresh()
        book.set(1, 5, "second unrelated edit")
        current = book.state
        stale = self.run_cli(fixture, "sql", "exec", "--sql", BUMP_SQL, *BUMP_CLI, "--review-digest", digest, "--operation-id", "stale-cli")
        self.assertEqual(stale.returncode, 4, stale.stderr)
        self.assertEqual(self.cli_error(stale)["code"], "STALE_REVIEW")
        self.assert_untouched(fixture, current)
        self.assertNotIn("SQL change", str(book.refresh()["undo"]))

    def test_saved_query_and_table_chart_reflect_sql_execute_without_stale_cache(self):
        fixture = self.make_workbook("invalidation")
        book = fixture.book
        self.assertEqual(self.totals(book), expected_totals(BASELINE))
        self.assertEqual(self.chart_points(fixture), BASELINE)

        book.refresh()
        book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES)
        self.assertEqual(self.totals(book), expected_totals(BUMPED))
        self.assertEqual(self.chart_points(fixture), BUMPED)

        self.history(fixture, "undo")
        self.assertEqual(self.totals(book), expected_totals(BASELINE))
        self.assertEqual(self.chart_points(fixture), BASELINE)

        # A raw REST commit from another client is seen by the next read as well.
        self.rest_operation(book, action="sql_execute", expected_state=book.refresh()["state"], sql=BUMP_SQL,
                            parameters=BUMP_PARAMETERS, values=BUMP_VALUES)
        self.assertEqual(self.totals(book), expected_totals(BUMPED))
        self.assertEqual(self.chart_points(fixture), BUMPED)

    def test_direct_sqlite_write_runs_no_handlers_and_is_never_replayed(self):
        fixture = self.make_workbook("direct")
        book = fixture.book
        book.refresh()
        book.sql_execute(BUMP_SQL, parameters=BUMP_PARAMETERS, values=BUMP_VALUES)
        self.assertEqual(self.d1(book), BUMPED_TOTAL)

        with closing(sqlite3.connect(fixture.path, timeout=5)) as db:
            leaked = db.execute("SELECT type, name FROM sqlite_master WHERE name GLOB '_dh_cap*'").fetchall()
            self.assertEqual(leaked, [], "Managed SQL capture objects are TEMP only")
            # 77 breaks the workbook rule; direct access bypasses it by design.
            db.execute("UPDATE \"Orders\" SET qty = 77 WHERE code = 'O001'")
            db.commit()
        expected = dict(BUMPED, O001=77)

        state = book.refresh()["state"]
        self.assertEqual(self.rows(fixture), expected, "Refresh reads the externally written row")
        self.assertEqual(self.d1(book), BUMPED_TOTAL, "No binding ran for the direct write")
        self.assertEqual(self.totals(book), expected_totals(expected))

        # A later unrelated managed edit commits without replaying the skipped table_change binding.
        book.set(1, 5, "after direct edit")
        self.assertNotEqual(book.state, state)
        self.assertEqual(self.d1(book), BUMPED_TOTAL)
        self.assertEqual(self.rows(fixture), expected)

        # Reopen: fresh session history, still no replay.
        book.close()
        reopened = self.client.open(fixture.path)
        self.addCleanup(reopened.close)
        self.assertIsNone(reopened.info["undo"])
        self.assertEqual(self.d1(reopened), BUMPED_TOTAL)
        self.assertEqual(self.rows(fixture), expected)
        self.assertTrue(reopened.code()["approved"])

        # Managed access still runs the workbook rule, which now sees the externally written value.
        before = reopened.refresh()["state"]
        with self.assertRaises(APIError) as caught:
            reopened.sql_execute("UPDATE Orders SET status = 'held' WHERE code = 'O002'")
        self.assertEqual((caught.exception.body["code"], caught.exception.body["outcome"]), ("BINDING_FAILED", "rolled_back"))
        self.assertIn("O001=77", caught.exception.body["message"])
        self.assertEqual(self.rows(fixture), expected)
        self.assertEqual(self.d1(reopened), BUMPED_TOTAL)
        self.assertEqual(reopened.refresh()["state"], before)

    def test_two_process_file_mode_cli_preview_and_apply(self):
        # Create a standalone workbook (no workbook code/bindings needed for file-mode CLI).
        path = self.temp / "file_mode_cli.dhwb"
        book = self.client.open(path, create=True)
        book.create_table("Items", [dict(name="code", type="text", required=True, unique=True),
                                    dict(name="qty", type="integer", required=True)])
        book.insert_records("Items", [dict(code="I1", qty=10), dict(code="I2", qty=20), dict(code="I3", qty=30)])
        book.close()

        env = {**os.environ, "PYTHONPATH": SERVICE_DIR + os.pathsep + os.environ.get("PYTHONPATH", "")}
        env.pop("DATAHORIZON_TOKEN", None)

        def run_file_cli(*arguments):
            return subprocess.run([sys.executable, "-m", "datahorizon.cli", str(path), *arguments],
                                  env=env, capture_output=True, text=True, timeout=60)

        stmt1 = "UPDATE Items SET qty = qty + 5 WHERE code = 'I1'"
        dry1 = run_file_cli("sql", "exec", "--dry-run", "--json", "--sql", stmt1)
        self.assertEqual(dry1.returncode, 0, dry1.stderr)
        preview1 = json.loads(dry1.stdout)
        self.assertTrue(preview1["can_apply"])
        self.assertEqual(preview1["summary"]["updated"], 1)

        # Second independent CLI process applies the digest from process 1 on the untouched file.
        apply1 = run_file_cli("sql", "exec", "--review-digest", preview1["review_digest"], "--json", "--sql", stmt1)
        self.assertEqual(apply1.returncode, 0, apply1.stderr)
        receipt1 = json.loads(apply1.stdout)
        self.assertEqual(receipt1["outcome"], "committed")
        self.assertEqual(receipt1["sql_summary"]["updated"], 1)
        with closing(sqlite3.connect(path, timeout=5)) as db:
            self.assertEqual(dict(db.execute('SELECT code, qty FROM "Items"')), {"I1": 15, "I2": 20, "I3": 30})

        # Direct SQLite edit between process 1 (preview) and process 2 (apply) must invalidate the digest.
        stmt2 = "UPDATE Items SET qty = qty + 7 WHERE code = 'I2'"
        dry2 = run_file_cli("sql", "exec", "--dry-run", "--json", "--sql", stmt2)
        self.assertEqual(dry2.returncode, 0, dry2.stderr)
        digest2 = json.loads(dry2.stdout)["review_digest"]

        with closing(sqlite3.connect(path, timeout=5)) as db:
            db.execute("UPDATE \"Items\" SET qty = 99 WHERE code = 'I3'")
            db.commit()

        stale = run_file_cli("sql", "exec", "--review-digest", digest2, "--json", "--sql", stmt2)
        self.assertEqual(stale.returncode, 4, (stale.returncode, stale.stdout, stale.stderr))
        self.assertEqual(self.cli_error(stale)["code"], "STALE_REVIEW")
        with closing(sqlite3.connect(path, timeout=5)) as db:
            self.assertEqual(dict(db.execute('SELECT code, qty FROM "Items"')), {"I1": 15, "I2": 20, "I3": 99})

        # Also verify WAL-mode uncheckpointed direct edits invalidate the digest across processes.
        with closing(sqlite3.connect(path, timeout=5)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("UPDATE \"Items\" SET qty = 100 WHERE code = 'I3'")
            db.commit()
            # Keep a reader open so SQLite retains the -wal file across the preview/edit/apply cycle.
            with closing(sqlite3.connect(path, timeout=5)) as holder:
                holder.execute("BEGIN")
                holder.execute('SELECT COUNT(*) FROM "Items"').fetchone()
                dry3 = run_file_cli("sql", "exec", "--dry-run", "--json", "--sql", stmt2)
                self.assertEqual(dry3.returncode, 0, dry3.stderr)
                digest3 = json.loads(dry3.stdout)["review_digest"]
                db.execute("UPDATE \"Items\" SET qty = 101 WHERE code = 'I3'")
                db.commit()
                stale_wal = run_file_cli("sql", "exec", "--review-digest", digest3, "--json", "--sql", stmt2)
                self.assertEqual(stale_wal.returncode, 4, (stale_wal.returncode, stale_wal.stdout, stale_wal.stderr))
                self.assertEqual(self.cli_error(stale_wal)["code"], "STALE_REVIEW")
                holder.rollback()
            db.execute("PRAGMA journal_mode=DELETE")


if __name__ == "__main__":
    unittest.main()
