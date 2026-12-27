# SPDX-License-Identifier: GPL-3.0-only
"""CPU cost of the service for four workloads, with a digest that shows that the output stayed the same.

Run alone, for example: PYTHONPATH=service:tests python3 tests/service_cost_benchmark.py --output before.json
Instructions are counted on macOS, but not in a virtual machine there; where they are not counted they are None.
"""
import argparse
import ctypes
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WORKLOADS = ("recalc", "read", "sort", "export")
COLUMNS = 10  # calculation_fixture: inputs in A-I and the chained running total in J
WARMUP_ROWS = 60
# Kinds of cells that the calculation fixture lacks, so a change to how one of them is read or exported shows.
MIXED = [dict(row=row, col=col, source=source, kind=kind, **({"style": style} if style else {}))
         for row, col, source, kind, style in (
             (1, 1, "-12.5", "number", dict(bold=True, italic=True)),
             (1, 2, "0.000000000000000000001", "number", dict(format="custom", number_format="0.00E+00")),
             (1, 3, "1.5e300", "number", dict(format="percent")),
             (1, 4, "1234.5678", "number", dict(format="currency")),
             (1, 5, "9007199254740991", "number", None),
             (1, 6, "46095.5", "number", dict(format="custom", number_format="yyyy-mm-dd hh:mm")),
             (2, 1, "TRUE", "boolean", None),
             (2, 2, "FALSE", "boolean", dict(background="#ff0000")),
             (2, 3, "2026-03-14", "date", None),
             (2, 4, "#N/A", "error", None),
             (3, 1, '="total "&Sheet1!A1', "formula", None),
             (3, 2, "=SEQUENCE(3,2)", "formula", None),  # spills over B3:C5
             (3, 4, "=1/0", "formula", dict(text_color="#0000ff")),
             (6, 1, "", "null", dict(bold=True, background="#00ff00")),
             (7, 1, "<a & \"b\">'c' \\ \t line1\nline2 \u00e9 \u6f22 \U0001f600 ]]>  ", "text", None))]
# Top-level keys of a read, a job view and an export receipt that differ although the output is the same.
VOLATILE = frozenset((
    "state", "expected_state", "workbook", "sheet", "job_id", "execution_id", "plan_digest",  # ids and states of one copy
    "calculation_generation",  # counts how often the worker published results
    "clock",  # the time of the job
    "path", "bytes", "sha256",  # the temporary file, and a ZIP that carries times; its parts are digested instead
    "offset", "has_more", "results",  # one page of a job; all its rows are digested instead
))
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM)
FIXTURES = """import json, sys, uuid
sys.path[:0] = sys.argv[1:3]
import datahorizon, sqlite3
from calculation_fixture import create_fixture
from datahorizon.engine import Workbook
for path, rows in zip(sys.argv[4::2], sys.argv[5::2]):
    create_fixture(path, int(rows))
    book = Workbook(path)
    try:
        for change in (dict(action="sheet_add", name="Mixed"),
                       dict(action="edit", sheet="Mixed", cells=json.loads(sys.argv[3]))):
            book.mutate(dict(change, expected_state=book.state(), operation_id=uuid.uuid4().hex))
    finally:
        book.close()
print(sqlite3.sqlite_version)
"""


def service_directory(path):
    """The service directory of this checkout (None), of another checkout's root, or `path` itself."""
    if path is None:
        return ROOT / "service"
    path = Path(path).expanduser().resolve()
    for candidate in (path, path / "service"):
        if (candidate / "datahorizon" / "launch.py").is_file():
            return candidate
    raise ValueError(f"No DataHorizon service in {path}")


def client_module(service):
    """The SDK of that directory under its own name: its LocalService starts the service that lies next to it."""
    name = "datahorizon_measured_" + hashlib.sha256(str(service).encode()).hexdigest()[:12]
    if name not in sys.modules:
        package = service / "datahorizon"
        spec = importlib.util.spec_from_file_location(name, package / "__init__.py",
                                                      submodule_search_locations=[str(package)])
        sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[name])
    return importlib.import_module(name + ".client")


class _Usage(ctypes.Structure):
    """struct rusage_info_v4 of macOS; the two times are in Mach ticks."""
    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("user", ctypes.c_uint64), ("system", ctypes.c_uint64),
                ("skipped", ctypes.c_uint64 * 27), ("instructions", ctypes.c_uint64), ("rest", ctypes.c_uint64 * 5)]


class _Timebase(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


def usage(pid):
    """User and system CPU seconds of one running process, all its threads included, and its retired instructions.

    The instructions depend much less than the time on the load and the kind of core. They are None where they are not
    counted: outside macOS, and in macOS virtual machines, which report zero."""
    if sys.platform == "darwin":
        system, used, timebase = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True), _Usage(), _Timebase()
        if system.proc_pid_rusage(ctypes.c_int(pid), 4, ctypes.byref(used)):
            raise OSError(ctypes.get_errno(), "proc_pid_rusage failed")
        system.mach_timebase_info(ctypes.byref(timebase))
        return (used.user + used.system) * timebase.numer / timebase.denom / 1e9, used.instructions or None
    if sys.platform.startswith("linux"):
        # The process name may contain spaces, so count the fields from its closing parenthesis.
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), None
    raise RuntimeError("The CPU time of a child process can be read only on macOS and Linux")


def checkout(service):
    """The commit of the measured checkout and whether its service directory has changes; None without git."""
    def git(*args):
        return subprocess.run(["git", "-C", str(service), *args], check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True).stdout.strip()
    try:
        git("ls-files", "--error-unmatch", "datahorizon/launch.py")  # A copy inside another repository is not its commit.
        return dict(commit=git("rev-parse", "HEAD"), service_uncommitted=bool(git("status", "--porcelain", "--", ".")))
    except (OSError, subprocess.CalledProcessError):
        return dict(commit=None, service_uncommitted=None)


def difference(before, after):
    """Instructions between two readings of one process, or None where neither counted any."""
    if before is None and after is None:
        return None
    if before is None or after is None or after <= before:
        raise RuntimeError(f"The instruction count did not advance properly: from {before} to {after}")
    return after - before


def all_or_none(counts):
    """The instruction counts of all samples, or None where none was counted."""
    if all(count is None for count in counts):
        return None
    if None in counts:
        raise RuntimeError(f"Only some samples counted instructions: {counts}")
    return counts


def settle(pid):
    """Wait until the service is idle, so earlier work is not counted with the workload."""
    deadline, last = time.monotonic() + 30, usage(pid)[0]
    while time.monotonic() < deadline:
        time.sleep(0.25)
        now = usage(pid)[0]
        if now - last < 0.005:
            return
        last = now
    raise RuntimeError("The service did not become idle")


def calculated(book):
    for _ in range(20):
        if book.wait_for_calculation(timeout=30)["completed"]:
            return
    raise RuntimeError("Calculation did not finish")


def stable(response):
    return {key: value for key, value in response.items() if key not in VOLATILE}


def read_cells(book, sheet, r1, r2, columns, dense=True):
    """A cached read of a rectangle; an incomplete or outdated one must not reach a digest."""
    response = book.read(sheet, r1, 1, r2, columns, calculation="cached")
    cells = response["cells"]
    if ((dense and len(cells) != (r2 - r1 + 1) * columns)
            or any(cell.get("calculation", "current") == "pending" for cell in cells)):
        raise RuntimeError(f"Incomplete read of {sheet} rows {r1}-{r2}")
    return stable(response)


def all_cells(book, rows):
    pages = [read_cells(book, "Sheet1", r1, min(rows, r1 + 399), COLUMNS) for r1 in range(1, rows + 1, 400)]
    return pages + [read_cells(book, "Summary", 1, 3, 1), read_cells(book, "Mixed", 1, 8, 6, dense=False)]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def export_digest(path, receipt):
    """The export's report, and every part's name and uncompressed bytes; the ZIP headers around them carry times."""
    result = hashlib.sha256(digest(stable(receipt)).encode())
    with zipfile.ZipFile(path) as package:
        for name in sorted(package.namelist()):
            data = package.read(name)
            result.update(f"{name}\0{len(data)}\0".encode() + data)
    return result.hexdigest()


# Each workload does its measured work and returns a function that digests the output afterwards, outside the measurement.

def recalc(book, rows, directory):
    book.apply("edit", cells=[dict(row=1, col=1, source="1000")])  # A1 starts the chain in column J
    calculated(book)

    def finish():
        first = all_cells(book, rows)
        # A second edit, in the middle of the inputs: precedents that were stored wrongly leave old values behind.
        book.apply("edit", cells=[dict(row=rows // 2 + 1, col=1, source="5000")])
        calculated(book)
        return digest([first, all_cells(book, rows)])
    return finish


def read(book, rows, directory):
    height = min(50, rows)
    pages = []
    for index in range(100):
        first = 1 + index * (rows - height) // 99
        pages.append(read_cells(book, "Sheet1", first, first + height - 1, COLUMNS))
    return lambda: digest([pages, all_cells(book, rows)])


def sort(book, rows, directory):
    job = book.create_job("list", r1=1, c1=1, r2=rows, c2=COLUMNS,
                          sort=[dict(col=1), dict(col=COLUMNS, descending=True)])
    identifier = job["job_id"]
    job = book.operation_job(identifier, "start", plan_digest=job["plan_digest"], expected_state=book.state)
    deadline = time.monotonic() + 120
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.05)
        job = book.operation_job(identifier)
    ordered, summary = [], None
    while True:
        page = book.operation_job(identifier, offset=len(ordered), limit=256)
        if page["status"] != "completed":
            raise RuntimeError(f"Sort job is {page['status']}: {page.get('error')}")
        summary = summary or stable(page)
        ordered += [item["row"] for item in page["results"]]
        if not page["has_more"]:
            break
    if len(ordered) != rows:
        raise RuntimeError(f"Sort job returned {len(ordered)} of {rows} rows")

    def finish():
        book.operation_job(identifier, "release")
        return digest([summary, ordered])
    return finish


def export(book, rows, directory):
    target = directory / "export.xlsx"
    receipt = book.export_spreadsheet_file(target, overwrite=True)
    return lambda: export_digest(target, receipt)


def start_service(client):
    """A new LocalService. A stop signal waits until it exists: its constructor would leave the child running."""
    if threading.current_thread() is not threading.main_thread():
        return client.LocalService()  # Signals arrive in the main thread only.
    received = []
    previous = {number: signal.signal(number, lambda signum, frame: received.append(signum)) for number in STOP_SIGNALS}
    service = None
    try:
        service = client.LocalService()
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        if received:
            if service is not None:
                service.close()
            signal.raise_signal(received[0])
    return service


def sample(client, workload, template, warmup, rows):
    """One measurement on a fresh service and a fresh copy of the workbook, so every sample starts the same."""
    run = globals()[workload]
    with tempfile.TemporaryDirectory(prefix="datahorizon-cost-") as name:
        directory = Path(name)
        path, small = directory / "book.dhwb", directory / "warmup.dhwb"
        shutil.copyfile(template, path)
        shutil.copyfile(warmup, small)
        service = start_service(client)
        try:
            # The same work on a tiny workbook first, so loading modules is not part of the cost.
            with service.client.open(small) as book:
                calculated(book)
                run(book, WARMUP_ROWS, directory)()
            with service.client.open(path) as book:
                calculated(book)
                settle(service.process.pid)
                (cpu, count), wall = usage(service.process.pid), time.perf_counter()
                finish = run(book, rows, directory)
                wall, (cpu_after, count_after) = time.perf_counter() - wall, usage(service.process.pid)
                output = finish()
        finally:
            service.close()
    return round((cpu_after - cpu) * 1000, 1), round(wall * 1000, 1), difference(count, count_after), output


def write_fixtures(service, path, rows, warmup):
    """The workbook and the small warm-up one, written by the measured checkout; an older one may not open a newer
    format. Returns the SQLite version that it uses."""
    return subprocess.run([sys.executable, "-I", "-B", "-c", FIXTURES, str(service), str(ROOT / "tests"),
                           json.dumps(MIXED), str(path), str(rows), str(warmup), str(WARMUP_ROWS)],
                          check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def measure(workload, rows, samples, *, service=None):
    """CPU time, wall time and instructions of `samples` runs of one workload, and the digest of the output they all gave."""
    if workload not in WORKLOADS:
        raise ValueError("Unknown workload: " + workload)
    if rows < 1 or samples < 1:
        raise ValueError("rows and samples must be at least 1")
    service = service_directory(service)
    load = os.getloadavg() if hasattr(os, "getloadavg") else None
    client = client_module(service)
    with tempfile.TemporaryDirectory(prefix="datahorizon-cost-") as name:
        template, warmup = Path(name) / "template.dhwb", Path(name) / "warmup.dhwb"
        sqlite = write_fixtures(service, template, rows, warmup)
        results = [sample(client, workload, template, warmup, rows) for _ in range(samples)]
    cpu, wall, instructions, outputs = map(list, zip(*results))
    if len(set(outputs)) != 1:
        raise RuntimeError(f"{workload}: samples gave different output: {sorted(set(outputs))}")
    return dict(cpu_ms=cpu, wall_ms=wall, instructions=all_or_none(instructions),
                output_sha256=outputs[0], python=platform.python_version(),
                sqlite=sqlite, load_average=list(load) if load else None)


def _terminate(signum, frame):
    raise SystemExit(128 + signum)  # Unwind, so the service that this script started is stopped.


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workload", choices=("all", *WORKLOADS), default="all")
    parser.add_argument("--rows", type=int, default=10_000, help="rows of the fixture; a sort job takes at most 10,000")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--service", type=Path, metavar="PATH",
                        help="measure another checkout: its root directory or its service directory")
    parser.add_argument("--output", type=Path, metavar="FILE", help="write the results as JSON")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, _terminate)
    report = dict(rows=args.rows, samples=args.samples, **checkout(service_directory(args.service)), workloads={})
    for workload in WORKLOADS if args.workload == "all" else (args.workload,):
        result = measure(workload, args.rows, args.samples, service=args.service)
        report["workloads"][workload] = result
        counted = result["instructions"]
        counted = "not counted" if counted is None else f"{statistics.median(counted) / 1e6:.1f} M"
        print(f"{workload:7} CPU {statistics.median(result['cpu_ms']):8.1f} ms  "
              f"wall {statistics.median(result['wall_ms']):8.1f} ms  instructions {counted}  output {result['output_sha256'][:12]}", flush=True)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
