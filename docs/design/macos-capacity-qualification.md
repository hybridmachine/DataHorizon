# macOS capacity qualification

## December 19, 2026 preview measurements

See the [macOS release review](macos-alpha-readiness.md) for installation,
story coverage and the decision to hold distribution.

[Results and workload definitions](evidence/macos-capacity-p1.json) cover the
service from [1acee24](https://github.com/hybridmachine/DataHorizon/commit/1acee24af89fd96313ba95f9c10e52101f241cf7)
on an eight-core Apple M1 with 8 GiB RAM, macOS 26.6.2, bundled CPython
3.13.18 and SQLite 3.53.1. Timestamps in the report use UTC. The first
series ran alongside other work. The retest repeated the failed workloads
with less contention. These samples describe one machine.

### Cold workbook data, fresh processes and warm reads

The new macOS option writes a separate private workbook with `F_NOCACHE`,
flushes it and calls `fsync`. Immediately before timing, `mincore` must find
zero resident pages across the entire workbook. After the read it must find
at least one. Both checks fail closed. File preparation is outside the timer.
These checks leave executable pages, filesystem metadata, controller caches
and unrelated applications alone. The older machine-wide purge test below
remains outstanding.

Run from the repository root with the pinned Python on PATH.

```sh
export PYTHONPATH=service:tests
python3 tests/cache_rss_benchmark.py --samples 10 --cold-workbook --output build/cold.json
python3 tests/cache_rss_benchmark.py --samples 10 --output build/fresh.json
python3 tests/calculation_open_set.py --cold-workbook --output build/cold-million.json
python3 tests/calculation_open_set.py --output build/open-set.json
python3 tests/qualify_calculation.py --output build/calculation.json
python3 tests/qualify_managed_sql.py --output build/sql.json
```

The 323,158,016-byte fixture had 100,000 numeric cells and 270,000
1 KiB text cells. Each of ten cold copies had 19,724 pages. The other
ten fresh processes used uncontrolled caches. Warm reads reused an open
handle. With ten observations p95 is the largest observation.

| Metric | Cold workbook | Uncontrolled caches |
| --- | ---: | ---: |
| Process start through first read, median | 3,987 ms | 2,243 ms |
| Process start through first read, p95 | 4,411 ms | 2,991 ms |
| First viewport after validation, p95 | 66.3 ms | 56.6 ms |
| Separate warm viewport series, p95 | 31.2 ms | 29.8 ms |

### Operating limits

- **One million cells.** Each of eight distinct workbooks held 1,000,003
  cells including 100,003 formulas. Separate services kept all eight open
  in each mode, checked current tail values and opened a second handle to
  each path. The cold run checked all 4,943 pages per file. Opens took
  2.15–2.84 seconds. Peak service RSS reached 97.4 MiB read-only and
  **258.6 MiB writable**. Writable peaks rose by about 25 MiB per additional
  path from 84.7 MiB for one to 233.5 MiB for seven. Keep fewer than eight
  writable books of this shape open when aiming for 256 MiB. Even seven
  leaves little headroom for edits. A ninth distinct engine is refused
  with `WORKBOOK_LIMIT`. The uncontrolled run peaked at 70.7 and 164.6 MiB
  respectively. One writable open took 5.79 seconds end to end.
- **Calculation.** Three chain runs had median open 3.34 s, edit
  acknowledgements 5 and 2 ms, visible result 318 ms and full completion
  16.14 s. The median open and edits met 5 s and 100 ms budgets.
  The single-workbook qualification peaked at 154.12 MiB. With 150,000
  formulas the index stopped at 140,000. Recalculation still finished,
  taking 26.05 s after edit.
- **Navigation.** For 100 samples on the separate 390,001-cell shapes
  fixture, p95 was 7.26 ms warm, 6.11 ms distant, 25.21 ms dense, 11.66 ms
  for long text and 8.21 ms to acknowledge an edit. All four short chains
  met their 150 ms p95 target.
- **Temporary storage.** Sorting 100,000 rows took 24.63 s and retained
  341,798,912 bytes including its snapshot and journal. Release left zero
  measured bytes. Edit staging held 1,675,264 bytes. Cancellation after
  1,000 committed cells took 36 ms to confirm. Resume completed with
  20 distinct committed batches. Allow extra free space beyond these
  retained lengths for transient files.
- **Managed SQL.** On 300,000 indexed records, 20 updates took 2.84 ms
  p95. Updating 2,500 records (10,000 fields) took 238 ms. Cancellation
  took 2.58 ms against the 3 s target and left the digest unchanged.
  Service RSS peaked at 68.19 MiB.

**Contention matters.** During concurrent builds, long-text validation
timed out and the 300,000-record SQL open exceeded its validation budget
at 5.028 seconds. The same SQL fixture opened in 0.857 seconds on retest.
The initial calculation fixtures also failed the verified-cache assertion.
Two cold million-cell attempts during compilation or deployment took 5.304
and 5.108 seconds for the first read-only open. All 100,003 results remained
pending, so both attempts failed the current-result check. At lower load
(one-minute load average 5.55 at launch) the full cold set passed with
unchanged deadlines. Preserve pending or rejected outcomes under load.
These numbers cannot guarantee a five-second open on a busy machine.

## Earlier measurements

Task 3 extends repeatable capacity evidence without changing application limits.
PR/push checks now target macOS, as requested by the user. Manual dispatch with
`platforms=all` retains the Windows/macOS/Linux matrices for future qualification;
deferred platforms are not silently represented as passing.
Fresh processes and fresh SQLite connections do not imply cold OS caches. The
cache/RSS driver now records cache provenance explicitly and supports a required
macOS purge before every fresh sample. Failed eviction aborts that run and writes
an unsuccessful report; it never relabels warm measurements as OS-cold evidence.

```sh
python3 tests/cache_rss_benchmark.py --samples 100 --output build/cache-rss.json
python3 tests/cache_rss_benchmark.py --samples 100 --purge-os-cache --output build/os-cold.json
PYTHONPATH=service python3 tests/benchmark.py --samples 100 --output build/shapes.json
PYTHONPATH=service python3 tests/qualify_m3_m5.py build/jobs-memory-disk.json
```

The purge mode uses `sudo -n /usr/sbin/purge` and requires administrator access
already available to that process. It never prompts for or handles a password.
The current host rejects ordinary eviction and has no noninteractive sudo grant.
The actual failed run is retained as evidence. True OS-cold qualification remains
open; this is an external resource gate, not a passing result.

The 100-sample fresh/warm fixture contains 100,000 numeric cells and 270,000 1-KiB
Text cells in a 328,114,176-byte database, larger than the 256-MiB service target.
Fresh-process start/open/first-read p95 is 396.852 ms; the warm late viewport p95
is 1.550 ms. Peak isolated service RSS is 39,862,272 bytes. Separate 100-sample
sparse, dense, distant, edit, formula-chain and long-text measurements retain
their dataset descriptions and typed correctness checks. These measurements are
host/workload-specific and do not establish universal workbook capacity.

Job disk accounting reports retained file lengths after the frozen read has
completed, separately for full native snapshots, journals and other sidecars.
It confirms release removes those files. Edit staging is measured separately.
These are retained file lengths, not the peak allocated blocks or SQLite/OS
temporary space during execution. A narrow result scope can still need a full
native snapshot: reserve room for the workbook copy as well as result/stage
files. Do not infer disk cost from returned row counts alone.

GUI cache/RSS uses the existing bounded grid harness. Offscreen input events do
not certify physical interaction or compositor latency. Keep task 6 and VoiceOver
acceptance separate. The batch ledger links the actual reports and remaining gate.
