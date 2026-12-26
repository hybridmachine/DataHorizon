# SPDX-License-Identifier: GPL-3.0-only
"""The private copy behind queries and views: its limits, edits while it runs, and that it is never torn."""

from contextlib import closing, contextmanager
import random
import sqlite3
import threading
import time
import types
import unittest
from unittest import mock

from datahorizon import chart_sources, live_sources, query_jobs
from datahorizon.engine import EngineError, Workbook
from datahorizon.query_jobs import QueryJobs
from test_format_v9 import mutate
from test_view_joins import WizardCase, join

SOON = 1  # Seconds. What must happen in a fraction of one, with room for a busy test computer.


class CopyCase(WizardCase):
    """``self.step`` is called after every step of a copy, with the number of steps so far in this copy."""

    def setUp(self):
        super().setUp()
        self.step, self.steps, self.pragmas = lambda number: None, [], []
        case = self

        class Slow(sqlite3.Connection):
            def backup(self, target, *, progress, **options):
                case.steps.append(0)

                def counted(*status):
                    case.steps[-1] += 1
                    case.step(case.steps[-1])
                    progress(*status)
                for pragma in case.pragmas:
                    target.execute(pragma).fetchall()
                return super().backup(target, progress=counted, **options)
        self.patch(query_jobs, "sqlite3", types.SimpleNamespace(**{
            **vars(sqlite3), "connect": lambda *arguments, **options: sqlite3.connect(*arguments, **{"factory": Slow, **options})}))
        self.patch(query_jobs, "COPY_PAGES", 1, create=True)

    def patch(self, *arguments, **options):
        patcher = mock.patch.object(*arguments, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def wide(self, rows=60):
        """A sheet of many pages."""
        self.edit([["Code", "Text"], *([str(row), "x" * 2000] for row in range(rows))])
        self.source(reference=f"Sheet1!A1:B{rows + 1}")
        self.view("Codes", "SELECT Code FROM Sales")
        self.idle()

    def sql(self, text="SELECT count(*) FROM Sales", state=None):
        self.count += 1
        self.jobs.start(dict(job_id=f"s{self.count}", sql=text, expected_state=state or self.book.state()))
        return f"s{self.count}"

    def error(self, job):
        with self.assertRaises(EngineError):
            self.finish(job)
        return self.jobs.access(job)["error"]

    def hold(self, at=3):
        """Stop every copy after a step until the returned event is set. The first event says that a copy got there."""
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def step(number):
            if number == at:
                reached.set()
                go.wait(20)
        self.step = step
        return reached, go

    @contextmanager
    def quickly(self, seconds=SOON):
        started = time.monotonic()
        yield
        self.assertLess(time.monotonic() - started, seconds)


class EditTests(CopyCase):
    def test_an_edit_during_a_copy_is_saved_at_once_and_ends_the_copy(self):
        self.wide()
        reached, go = self.hold()
        job = self.sql()
        self.assertTrue(reached.wait(20))
        with self.quickly():
            self.edit([["y"]], 2, 2)
        go.set()
        self.assertEqual(self.error(job)["code"], "STALE_STATE")
        self.assertEqual(self.steps, [3])  # Not one step more, and no second copy.
        self.assertEqual(self.jobs.access(job)["status"], "stale")

    def test_an_edit_while_a_copy_goes_on_without_a_break(self):
        self.wide()
        self.step = lambda number: time.sleep(.005)
        job = self.sql()
        time.sleep(.1)
        with self.quickly():
            self.edit([["y"]], 2, 2)
        self.assertEqual(self.error(job)["code"], "STALE_STATE")

    def test_another_program_can_write_during_a_copy(self):
        self.wide()
        for turn, mode in enumerate(("DELETE", "WAL")):  # Another program can also change how the file keeps its journal.
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute(f"PRAGMA journal_mode={mode}").fetchone()[0], mode.lower())
            with self.book.lock:
                self.book.refresh()
            reached, go = self.hold()
            job = self.sql()
            self.assertTrue(reached.wait(20))
            with self.quickly(), closing(sqlite3.connect(self.path, timeout=SOON)) as db, db:
                db.execute("UPDATE cells SET source=? WHERE row=2 AND col=2", (mode,))  # This does not touch dh_meta.
            go.set()
            self.assertEqual(self.error(job)["code"], "STALE_STATE", mode)
            self.assertEqual(self.steps[turn:], [3], mode)

    def test_a_change_after_the_last_step_counts_too(self):
        self.wide()
        job = self.sql("SELECT 1 AS n")
        self.finish(job)
        last = self.steps[-1]
        self.step = lambda number: number == last and self.outside_edit()
        self.assertEqual(self.error(self.sql())["code"], "STALE_STATE")

    def outside_edit(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE cells SET source='z' WHERE row=2 AND col=2")

    def test_an_edit_during_the_copy_for_a_chart(self):
        self.wide()
        values = dict(source=dict(kind="view", view="Codes", column="Code"))
        chart = mutate(self.book, action="chart_create", spec=dict(spec_version=1, type="column", series=[dict(name=dict(text="Codes"), values=values)]))["chart_id"]
        reached, go = self.hold()
        jobs = self.book.chart_jobs()
        jobs.start(dict(job_id="chart", chart_id=chart, kind="resolve", expected_state=self.book.state()))
        self.assertTrue(reached.wait(20))
        with self.quickly():
            self.edit([["y"]], 2, 2)
        go.set()
        jobs.jobs.entries["chart"]["worker"].join(20)
        self.assertEqual((jobs.access("chart")["status"], self.steps), ("stale", [3]))

    def test_a_change_by_another_program_ends_the_copy_before_it_is_validated(self):
        """Validating a large workbook takes seconds, and edits wait for that."""
        self.wide()
        reached, go = self.hold()
        job = self.sql()
        self.assertTrue(reached.wait(20))
        self.outside_edit()
        with mock.patch.object(self.book, "validate", side_effect=AssertionError):
            go.set()
            self.jobs.entries[job]["worker"].join(20)
        self.assertEqual(self.jobs.entries[job]["status"], "stale")

    def test_a_view_is_read_again_and_somebody_who_never_stops_gets_a_clear_message(self):
        self.wide()

        def editing(times):
            """An edit during each of the first copies."""
            self.steps.clear()

            def step(number):
                if number == 2 and len(self.steps) <= times:
                    self.edit([[str(1000 + len(self.steps))]], 2, 1)
            self.step = step
        editing(query_jobs.VIEW_TRIES - 1)
        job = self.open("Codes")
        self.assertEqual(self.rows(job, limit=1), [(1000 + query_jobs.VIEW_TRIES - 1,)])
        self.assertEqual(self.steps[:-1], [2] * (query_jobs.VIEW_TRIES - 1))
        editing(1000)
        failure = self.error(self.start_read("Codes"))
        self.assertEqual(failure["code"], "STALE_STATE")
        self.assertIn("The workbook changed 5 times while DataHorizon copied it", failure["message"])
        self.assertEqual(self.steps, [2] * query_jobs.VIEW_TRIES)

    def test_results_that_are_stored_do_not_end_a_copy(self):
        self.wide()
        reached, go = self.hold()
        job = self.sql()
        self.assertTrue(reached.wait(20))
        with self.book.lock:  # This session waits with its results until the copy is there.
            self.assertFalse(self.book.store_write(lambda: None))
        go.set()
        self.finish(job)
        self.assertEqual(len(self.steps), 1)
        with self.book.lock:
            self.assertTrue(self.book.store_write(lambda: None))
        # Another service does not know of the copy. The state stays the same, so the copy starts again.
        with closing(Workbook(self.path)) as other:
            state, self.steps[:] = self.book.state(), []

            def step(number):
                if number == 3 and len(self.steps) == 1:
                    for _ in range(1000):  # It does not wait while this session reads.
                        other.refresh()
                        if other.store_write(lambda: None):
                            return
                    self.fail("The other service could not store its results")
            self.step = step
            self.finish(self.sql(state=state))
        self.assertEqual((len(self.steps), self.steps[0], self.book.state()), (2, 3, state))
        self.assertEqual(self.book.copied_states, [])

    def test_sources_with_formulas_are_read_in_parts(self):
        """An edit does not wait until all results of a large source were collected."""
        self.edit([["Code", "Twice"], *([str(row), f"=A{row + 2}*2"] for row in range(200))])
        self.source(reference="Sheet1!A1:B201")
        self.idle()
        self.patch(live_sources, "PART", 20)
        held, locks, real = [], [0], live_sources._unstored
        self.patch(live_sources, "_unstored", lambda book, runs: held.append((locks[0], runs)) or real(book, runs))

        @contextmanager
        def looking():
            locks[0] += 1
            with self.book.lock:
                yield
        live_sources.overlay(self.book, [self.definition()], looking)
        self.assertEqual((len(held), len({lock for lock, _ in held}), {len(runs) for _, runs in held}), (20, 20, {1}))
        job = self.finish(self.sql("SELECT sum(Twice) FROM Sales"))
        self.assertEqual(self.rows_of(job), [(sum(range(200)) * 2,)])

    def test_formulas_that_could_fill_other_cells_are_asked_for_once(self):
        """However many parts a source has. Each question can take 0.1 ms, and a sheet can have very many of these formulas."""
        self.edit([["Code", "Next"], *([str(row), f"=LET(x,A{row + 2},x+1)" if row < 50 else "1"] for row in range(200))])
        self.source(reference="Sheet1!A1:B201")
        self.source("Codes", "Sheet1!B1:B201")
        self.idle()
        self.patch(live_sources, "PART", 20)
        self.patch(live_sources, "ARRAYS_PART", 7)
        asked, real = [], self.book._arrays_resolved_locked
        self.patch(self.book, "_arrays_resolved_locked", lambda sheet, cells: asked.append(len(cells)) or real(sheet, cells))
        job = self.finish(self.sql("SELECT sum(Sales.Next) FROM Sales JOIN Codes USING (_row)"))
        self.assertEqual(self.rows_of(job), [(sum(range(1, 51)) + 150,)])
        self.assertEqual(sum(asked), 100)  # Before the copy, and for it.
        self.assertLessEqual(max(asked), 7)

    def test_an_edit_does_not_wait_for_formulas_that_have_to_be_calculated_first(self):
        self.edit([["Code", "Next"], *([str(row), f"=LET(x,A{row + 2},x+1)"] for row in range(100))])
        self.source(reference="Sheet1!A1:B101")
        self.idle()
        self.patch(live_sources, "ARRAYS_PART", 7)
        asked, real = [], self.book._prioritize_arrays_locked
        self.patch(self.book, "_prioritize_arrays_locked", lambda sheet, cells: asked.append(len(cells)) or real(sheet, cells))
        arrays, left = self.book.arrays_calculated, [40]

        def calculated():
            left[0] -= 1
            return left[0] < 0 and arrays()
        self.patch(self.book, "arrays_calculated", calculated)
        self.finish(self.sql("SELECT sum(Next) FROM Sales"))
        self.assertEqual((sum(asked), max(asked)), (100, 7))

    def test_a_source_without_formulas_needs_no_search_for_results(self):
        self.wide()
        with mock.patch.object(live_sources, "_unstored", side_effect=AssertionError):
            self.finish(self.sql())
        self.edit([["=1+1"]], 3, 1)  # From here on there is one.
        self.assertEqual(self.rows_of(self.finish(self.sql("SELECT Code FROM Sales LIMIT 2"))), [(0,), (2,)])
        self.edit([["=SEQUENCE(1,2)", ""]], 5, 1)
        self.assertEqual(self.rows_of(self.finish(self.sql("SELECT Code, Text FROM Sales WHERE _row=5"))), [(1, 2)])

    def rows_of(self, job):
        return [tuple(row["values"]) for row in self.jobs.page(job, dict(expected_state=self.book.state()))["rows"]]


class TornTests(CopyCase):
    def test_a_copy_is_the_state_that_was_asked_for(self):
        """Many cells on many pages hold the same number, and every change gives them all a new one."""
        rows, rnd = 40, random.Random(11)
        self.edit([["Code", "Text"], *(["0", "x" * 1500] for _ in range(rows))])
        self.source(reference=f"Sheet1!A1:B{rows + 1}")
        self.idle()
        stop, stamp, failures = threading.Event(), [0], []

        def write():
            rnd = random.Random(5)
            while not stop.is_set():
                stamp[0] += 1
                try:
                    if rnd.random() < .5:
                        self.edit([[str(stamp[0])] for _ in range(rows)], 2, 1)
                    else:
                        with closing(sqlite3.connect(self.path, timeout=20)) as db, db:
                            db.execute(f"UPDATE cells SET source='{stamp[0]}' WHERE col=1 AND row>1")
                            db.execute("UPDATE cells SET source=substr(source,1,?) WHERE col=2 AND row>1", (rnd.randint(300, 1500),))
                except EngineError as error:
                    if error.body["code"] != "STALE_STATE":  # The other half of this test can have changed the workbook just before.
                        failures.append(error)
                except Exception as error:
                    failures.append(error)
                stop.wait(rnd.choice((0, .002, .01, .05, .15)))
        copies, real = [], QueryJobs._snapshot

        def copied(jobs, entry):
            found = real(jobs, entry)
            with closing(sqlite3.connect(found[0])) as db:
                copies.append((entry["state"], db.execute("SELECT DISTINCT source FROM cells WHERE col=1 AND row>1").fetchall(),
                               db.execute("PRAGMA integrity_check").fetchall()))
            return found
        writer, stale = threading.Thread(target=write), 0
        asked = {}
        with mock.patch.object(QueryJobs, "_snapshot", copied):
            writer.start()
            try:
                until = time.monotonic() + 60
                while (len(copies) < 25 or stale < 25) and time.monotonic() < until:  # On a busy computer the numbers need longer.
                    query_jobs.COPY_PAGES = rnd.choice((1, 3, 10))
                    with self.book.lock:
                        self.book.refresh()
                        state = self.book.state()
                        found = self.book.db.execute("SELECT DISTINCT source FROM cells WHERE col=1 AND row>1").fetchall()
                        self.book.refresh()
                        if self.book.state() != state:  # The other program wrote between the two.
                            continue
                        asked[state] = found
                        try:
                            job = self.sql("SELECT 1 AS n FROM Sales", state)
                        except EngineError as error:
                            self.assertEqual(error.body["code"], "STALE_STATE")
                            continue
                    self.jobs.entries[job]["worker"].join(20)
                    status = self.jobs.access(job)
                    self.assertIn(status["status"], ("completed", "stale"), status)
                    self.assertEqual(status.get("error", {}).get("code", "STALE_STATE"), "STALE_STATE")
                    stale += status["status"] == "stale"
                    self.jobs.access(job, "release")
            finally:
                stop.set()
                writer.join(30)
        self.assertEqual(failures, [])
        for state, values, integrity in copies:
            self.assertEqual((len(values), values, integrity), (1, asked[state], [("ok",)]))
        self.assertGreater(len(copies), 5)
        self.assertGreater(stale, 5)


    def test_what_an_earlier_try_left_does_no_harm(self):
        self.wide()
        for left in (b"damaged" * 5000, self.path.read_bytes()[:30000]):
            destination = query_jobs.Path(self.temp.name) / "snapshot.sqlite"
            destination.write_bytes(left)
            self.jobs._snapshot(dict(state=self.book.state(), cancel=threading.Event(), sql="SELECT 1 AS n", directory=types.SimpleNamespace(name=self.temp.name)))
            with closing(sqlite3.connect(destination)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])


class LimitTests(CopyCase):
    def test_the_limit_grows_with_the_workbook(self):
        megabyte = 1_000_000
        self.assertEqual(query_jobs.copy_limit(0), query_jobs.COPY_SECONDS)
        self.assertEqual(query_jobs.copy_limit(300 * megabyte) - query_jobs.copy_limit(200 * megabyte), 100 * megabyte / query_jobs.COPY_RATE)
        self.wide()
        with mock.patch.object(query_jobs, "copy_limit", wraps=query_jobs.copy_limit) as asked:
            self.finish(self.sql())
        asked.assert_called_once_with(self.path.stat().st_size)

    def test_too_little_time_says_what_was_too_large_and_how_long_it_took(self):
        self.wide()
        self.step = lambda number: time.sleep(.02)
        self.patch(query_jobs, "copy_limit", lambda size: .5)
        for job in (self.sql(), self.start_read("Codes"), self.ask(preview=True, sql="SELECT Code FROM Sales")):
            failure = self.error(job)
            self.assertEqual(failure["code"], "TIMEOUT")
            self.assertRegex(failure["message"], r"^Copying the workbook \([0-9.]+ MB\) took too long\. DataHorizon stopped after [01] s\. ")
            self.assertEqual(failure["workbook_bytes"], self.path.stat().st_size)

    def test_a_busy_workbook_has_its_own_short_limit(self):
        self.wide()
        self.jobs.busy_seconds = .3
        entry = dict(state=self.book.state(), cancel=threading.Event(), sql="SELECT 1", directory=types.SimpleNamespace(name=self.temp.name))
        found = []

        def copy():
            try:
                self.jobs._snapshot(entry)
            except EngineError as error:
                found.append(error)
        with mock.patch.object(live_sources, "prepare_query", return_value=[]), self.book.lock, self.quickly():
            worker = threading.Thread(target=copy)
            worker.start()
            worker.join(20)
        self.assertEqual((found[0].body["code"], found[0].body["message"]),
                         ("TIMEOUT", "The workbook was busy with something else for too long. Try again"))

    def test_the_deadline_of_a_chart_stays_binding(self):
        self.wide()
        self.step = lambda number: time.sleep(.02)
        view = self.stored("Codes")["id"]
        with self.quickly(), self.assertRaises(EngineError) as caught:
            self.jobs.run_once(view, state=self.book.state(), cancel_event=threading.Event(), seconds=20, max_rows=10,
                               deadline=time.monotonic() + .3, view=True)
        self.assertEqual(caught.exception.body["code"], "TIMEOUT")

        # The chart says what took too long, and not that its sources could not be calculated.
        def run(identity, view):
            raise caught.exception
        with self.assertRaises(EngineError) as shown:
            chart_sources.run_query(run, dict(id=view, name="Codes"), view=True)
        self.assertEqual(shown.exception.body["code"], "TIMEOUT")
        self.assertIn("View Codes: Copying the workbook (", shown.exception.body["message"])

    def test_a_full_disk_is_named(self):
        self.wide()
        self.pragmas = ["PRAGMA max_page_count=4"]
        failure = self.error(self.sql())
        self.assertEqual(failure["code"], "QUERY_STORAGE_FAILED")
        self.assertRegex(failure["message"], r"^There is not enough free space for a private copy of the workbook \([0-9.]+ MB\) in .")


class CancelTests(CopyCase):
    @contextmanager
    def searching(self):
        """A copy that collects the results of its sources."""
        entered = threading.Event()

        def overlay(book, used, looking):
            entered.set()
            while True:
                with looking():
                    time.sleep(.01)
        with mock.patch.object(live_sources, "overlay", overlay):
            yield entered

    @contextmanager
    def waiting(self):
        """A copy that waits for the workbook."""
        entered, free, real = threading.Event(), threading.Event(), live_sources.prepare_query

        def hold():
            with self.book.lock:
                entered.set()
                free.wait(20)
        holder = threading.Thread(target=hold)

        def prepared(*arguments, **options):
            found = real(*arguments, **options)
            holder.start()
            entered.wait(20)
            return found
        with mock.patch.object(live_sources, "prepare_query", prepared):
            yield entered
        free.set()
        holder.join(20)

    @contextmanager
    def copying(self):
        entered = threading.Event()

        def step(number):
            entered.set()
            time.sleep(.01)
        self.step = step
        yield entered

    @contextmanager
    def writing(self):
        """Another program that writes for a long time, so that no step gets on."""
        entered, other = threading.Event(), sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)

        def step(number):
            if number == 3:
                other.execute("BEGIN EXCLUSIVE")
                entered.set()
        self.step = step
        yield entered
        other.close()

    @contextmanager
    def completing(self):
        """A copy that gets the results of its sources."""
        entered = threading.Event()

        def complete(db, values):
            entered.set()
            db.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT count(*) FROM n").fetchone()
        with mock.patch.object(live_sources, "complete_snapshot", complete):
            yield entered

    def test_every_phase_can_be_cancelled(self):
        self.wide(200)
        for phase in (self.waiting, self.searching, self.copying, self.writing, self.completing):
            with self.subTest(phase.__name__), phase() as entered:
                job = self.sql()
                self.assertTrue(entered.wait(20))
                time.sleep(.05)
                with self.quickly():
                    self.jobs.entries[job]["cancel"].set()
                    self.jobs.entries[job]["worker"].join(20)
                self.assertEqual(self.jobs.entries[job]["status"], "cancelled")
                self.assertEqual(self.book.copied_states, [])
            self.step = lambda number: None
            self.jobs.access(job, "release")

    def test_closing_the_workbook_ends_a_copy(self):
        self.wide(200)
        with self.copying() as entered:
            job, directory = self.sql(), None
            self.assertTrue(entered.wait(20))
            directory, worker = self.jobs.entries[job]["directory"].name, self.jobs.entries[job]["worker"]
            with self.quickly():
                self.jobs.close()
            self.assertFalse(worker.is_alive())
        self.assertFalse(query_jobs.Path(directory).exists())

    def test_the_wizard_shares_a_copy_that_an_edit_or_a_new_request_can_end(self):
        self.sheets()
        self.idle()
        reached, go = self.hold()
        first = self.ask(preview=True, sql="SELECT Item FROM Sales")
        self.assertTrue(reached.wait(20))
        check = self.ask(join_check=join("Sales", "Customers", ("CustomerId", "Id")))
        second = self.ask(preview=True, sql="SELECT Item FROM Sales")  # Ends the first one, and its copy.
        go.set()
        self.finish(check)
        self.finish(second)
        self.fails("CANCELLED", self.finish, first)
        self.assertLessEqual(len(self.steps), 3)
        reached, go = self.hold()
        self.edit([["8"]], 2, 3)
        preview, check = self.ask(preview=True, sql="SELECT Total FROM Sales"), self.ask(join_check=join("Sales", "Customers", ("CustomerId", "Id")))
        self.assertTrue(reached.wait(20))
        with self.quickly():
            self.edit([["9"]], 2, 3)
        go.set()
        for job in (preview, check):
            self.assertEqual(self.error(job)["code"], "STALE_STATE")
        self.assertEqual(self.rows_of(self.finish(self.ask(preview=True, sql="SELECT Total FROM Sales")))[0], (9,))

    def rows_of(self, job):
        return [tuple(row["values"]) for row in self.jobs.page(job, dict(expected_state=self.book.state()))["rows"]]


if __name__ == "__main__":
    unittest.main()
