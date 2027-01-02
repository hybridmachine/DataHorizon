# SPDX-License-Identifier: GPL-3.0-only
"""Resolve and render stored charts as cancellable read-only background jobs.

A job reads its chart from a private read-only snapshot, so it never writes the
workbook. A completed job whose starting state is no longer the workbook's
state is reported as ``stale`` and its result is withheld.
"""
from . import chart_render, chart_resolve, chart_sources, charts
from .calculation_wait import SnapshotStoredCalculator, wait_before_readonly_snapshot
from .engine import EngineError, require
from .jobs import PreparationJobs
from .private_copy import refreshed
from .temporal import utc_clock

JOB_SECONDS = 30
# The own budget of a saved query or a view; it is also bounded by the job's deadline.
QUERY_SECONDS = 20
KINDS = ("resolve", "render")
FIELDS = {"job_id", "expected_state", "chart_id", "kind", "width", "height"}
SIZE_LIMITS = {"width": (64, 4096), "height": (48, 4096)}


def _check_request(request):
    require(isinstance(request, dict), "INVALID_ARGUMENT", "A chart job request must be an object")
    unknown = sorted(set(request) - FIELDS)
    require(not unknown, "INVALID_ARGUMENT", f"Unsupported chart job field: {', '.join(map(str, unknown))}")
    require(isinstance(request.get("chart_id"), str), "INVALID_ARGUMENT", "A chart job needs chart_id as text")
    kind = request.get("kind")
    require(kind in KINDS, "INVALID_ARGUMENT", "kind must be 'resolve' or 'render'")
    for key, (low, high) in SIZE_LIMITS.items():
        if kind == "resolve":
            require(key not in request, "INVALID_ARGUMENT", f"A resolve job takes no {key}")
            continue
        value = request.get(key)
        valid = isinstance(value, int) and not isinstance(value, bool) and low <= value <= high
        require(valid, "INVALID_ARGUMENT", f"A render job needs an integer {key} from {low} to {high}")


class ChartJobs:
    def __init__(self, book):
        self.book = book
        self.jobs = PreparationJobs(seconds=JOB_SECONDS)
        self.metadata = {}

    def start(self, request):
        _check_request(request)
        with self.book.lock:
            self.book.refresh()
            state = self.book.state()
            require(request.get("expected_state") == state, "STALE_STATE", "Refresh before resolving the chart", 409)
            chart_id = request["chart_id"]
            charts.find(self.book, chart_id)
            kind = request["kind"]
            size = (request["width"], request["height"]) if kind == "render" else None
            self.metadata = {key: value for key, value in self.metadata.items() if key in self.jobs.entries}
            clock = utc_clock()
            # Fetched here, on the request thread that already holds the workbook lock, so the worker
            # never waits on that lock to reach the query manager.
            queries = self.book.query_jobs()

            def _chart_range_rects(book_arg):
                _, stored = charts.find(book_arg, chart_id)
                if charts.validate_stored(stored) is not None or charts.limit_error(stored["spec"]) is not None:
                    return []
                existing = {row[0] for row in book_arg.db.execute("SELECT id FROM sheets")}
                rects = []
                for src in charts._sources(stored["spec"]):
                    if charts.is_broken(src):
                        return []
                    if charts.source_kind(src) == "range":
                        if src["sheet_id"] not in existing:
                            return []
                        rects.append((src["sheet_id"], src["row1"], src["col1"], src["row2"], src["col2"]))
                return rects

            def compute(payload, checkpoint):
                def run_query(query_id, view=False):
                    # Runs on the live workbook, which must still be at the state the job started at,
                    # and stops at the job's own deadline.
                    return queries.run_once(
                        query_id, state=state, cancel_event=checkpoint.cancel_event, seconds=QUERY_SECONDS,
                        max_rows=chart_sources.QUERY_ROWS, deadline=checkpoint.deadline, view=view)

                checkpoint(0, "Waiting for calculation")
                with wait_before_readonly_snapshot(
                    self.book,
                    _chart_range_rects,
                    deadline=checkpoint.deadline,
                    expected_state=state,
                    cancel_event=checkpoint.cancel_event,
                    stale_message="Refresh before resolving the chart",
                ) as (snapshot, session_snap, unserved_snap, use_main_store, _, worker_idle):
                    base = snapshot.calculator
                    shared = []

                    # One calculator for the whole job: the snapshot is read-only and each read is
                    # state-checked, so its cache stays valid and a formula chain that crosses a
                    # slice reuses the cells already calculated.
                    def make_fallback():
                        calc = base(seconds=2, clock=clock, transactional=True)

                        # Not the calculator's own check: its time budget would turn a large source
                        # into #LIMIT! cells. The job's deadline and cancellation bound it instead,
                        # with each read's own two-second deadline. The per-formula cell limit still
                        # holds, because Calculator.charge enforces it where cells are counted.
                        def checked():
                            calc.count += 1
                            checkpoint(calc.count, "Calculating")

                        calc.check = checked
                        return calc

                    pinned_snapshot_state = snapshot.state()

                    def calculator(seconds=.25, **kwargs):
                        if shared:
                            return shared[0]
                        calc = SnapshotStoredCalculator(
                            snapshot,
                            pinned_state=pinned_snapshot_state,
                            session_snap=session_snap,
                            unserved_snap=unserved_snap,
                            use_main_store=use_main_store,
                            fallback_factory=make_fallback,
                            worker_idle=worker_idle,
                        )
                        shared.append(calc)
                        return calc

                    snapshot.calculator = calculator
                    checkpoint(0, "Reading snapshot")
                    snapshot.refresh()
                    if snapshot.state() != pinned_snapshot_state:
                        raise EngineError("STALE_STATE", "Refresh before resolving the chart", 409)
                    _, stored = charts.find(snapshot, chart_id)
                    # A snapshot has its own epoch. Its reads are checked against its own state;
                    # access() withholds the result when the workbook has moved on from `state`.
                    result = chart_resolve.resolve(snapshot, stored, pinned_snapshot_state, checkpoint, run_query)
                    result["state"] = state
                if size is not None:
                    checkpoint(result["counts"]["points"], "Rendering")
                    width, height = size
                    result.update(chart_render.render(result["resolved"], width, height), width=width, height=height)
                return result

            def run(payload, checkpoint):
                try:
                    return compute(payload, checkpoint)
                except EngineError as error:
                    # A failed job's error is its body; keep the status so a client can report it.
                    error.body["http_status"] = error.status
                    raise

            response = self.jobs.start(request, run, "chart")
            job_id = request["job_id"]
            self.metadata[job_id] = {"state": state, "chart_id": chart_id, "kind": kind}
            return {**response, **self.metadata[job_id]}

    def access(self, job_id, action=None):
        with self.book.lock:
            held = refreshed(self.book)
            response = self.jobs.access(job_id, action)
            if action == "release":
                self.metadata.pop(job_id, None)
                return response
            metadata = self.metadata.get(job_id)
            if metadata is None:
                raise EngineError("JOB_NOT_FOUND", "Chart job expired or is unavailable", 404)
            # A job that saw the workbook change part way through fails with STALE_STATE; once the
            # workbook has moved on, that job is stale too.
            changed = response["status"] == "failed" and response["error"]["code"] == "STALE_STATE"
            if response["status"] == "completed" or changed:
                if held is not None:
                    raise held  # Nobody can tell now whether the result is current.
                if metadata["state"] != self.book.state():
                    response.pop("result", None)
                    response["status"] = "stale"
            response.update(metadata)
            return response

    def close(self):
        self.jobs.close()
