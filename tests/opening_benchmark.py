# SPDX-License-Identifier: GPL-3.0-only
"""Compare native opening and storage geometry; each open retains its five-second budget."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import platform
import shutil
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'service'))
from datahorizon.engine import Workbook,EngineError,encoded
from datahorizon.calculation_store import BLOCK_ROWS
from cache_rss_benchmark import distribution,peak_rss


def fingerprint(db):
    """Stream the fixture's persistent tables in key order, including BLOB digests."""
    def quote(name):
        return '"' + name.replace('"', '""') + '"'

    digest = hashlib.sha256()
    count = 0
    for table, in db.execute("SELECT name FROM sqlite_schema WHERE type='table' "
                             "AND name NOT GLOB 'sqlite_*' ORDER BY name"):
        keys = [quote(name) for name, in db.execute(
            "SELECT name FROM pragma_table_info(?) WHERE pk>0 ORDER BY pk", (table,))]
        if not keys:
            raise ValueError(f"Fixture table {table!r} needs a stable key for comparison")
        rows = db.execute(f"SELECT * FROM {quote(table)} ORDER BY {','.join(keys)}")
        digest.update(encoded(dict(table=table, columns=[column[0] for column in rows.description])).encode())
        for row in rows:
            fields = [dict(blob=value.hex()) if isinstance(value, bytes) else value for value in row]
            digest.update(encoded(fields).encode())
            digest.update(b'\n')
            count += table == 'cells'
    return digest.hexdigest(), count


def measure(path,samples,last_row,*,readonly=True):
    times=[];failures=[]
    for _ in range(samples):
        start=time.perf_counter()
        try:
            with closing(Workbook(path,readonly=readonly)) as book:
                cells=book.read('Sheet1',dict(r1=last_row,r2=last_row,c1=1,c2=1))['cells']
                if len(cells) != 1 or cells[0]['source'] != 'x'*1024:
                    raise AssertionError("Expected a final 1-KiB text cell in the opening fixture")
            times.append((time.perf_counter()-start)*1000)
        except EngineError as error:
            failures.append(dict(code=error.body['code'],milliseconds=round((time.perf_counter()-start)*1000,3)))
    return dict(successful=distribution(times) if times else None,failures=failures)


def digest_all_blocks(path, rows):
    """Ensure every block digest of a v9 file is stored before measuring repeated opens."""
    with closing(Workbook(path)) as book:
        if not book.verified:
            raise AssertionError("Could not verify the disposable copy within the opening budget")
        sheet = book.sheet('Sheet1')
        block_count = (rows + BLOCK_ROWS - 1) // BLOCK_ROWS
        for block in range(block_count):
            if book.store.digest(sheet, block) is None:
                raise AssertionError(f"Missing digest for block {block}")
        return block_count


def benchmark(rows,samples,legacy=None):
    with tempfile.TemporaryDirectory(prefix='dh-opening-') as temp:
        root=Path(temp);old=legacy or root/'legacy.dhwb';new=root/'optimized.dhwb'
        if legacy is None:
            with closing(Workbook(old,create=True)) as book:sid=book.sheet('Sheet1')
            with closing(sqlite3.connect(old)) as db:
                db.execute('PRAGMA page_size=4096');db.execute('VACUUM')
                with db:db.executemany("INSERT INTO cells(sheet_id,row,col,source,kind) VALUES(?,?,1,?,'text')",((sid,r,'x'*1024) for r in range(1,rows+1)))
        with closing(sqlite3.connect(old.as_uri()+'?mode=ro',uri=True)) as db:
            before,count=fingerprint(db)
            page=db.execute('PRAGMA page_size').fetchone()[0]
            # An explicit, independent SQLite maintenance copy changes physical
            # layout, not source data. It never updates or replaces the source.
            db.execute('PRAGMA page_size=8192');db.execute('PRAGMA synchronous=FULL')
            started=time.perf_counter();db.execute('VACUUM INTO ?', (str(new),));copy_ms=(time.perf_counter()-started)*1000
            if fingerprint(db) != (before, count):
                raise AssertionError("Source changed during the maintenance copy")
        with closing(sqlite3.connect(new)) as db:
            if fingerprint(db) != (before, count):
                raise AssertionError("Copied rows or table columns differ from the source")
            if db.execute('PRAGMA page_size').fetchone()[0] != 8192:
                raise AssertionError("SQLite did not create the requested 8-KiB page layout")
        digested = root / 'digested.dhwb'
        shutil.copyfile(new, digested)
        block_count = digest_all_blocks(digested, count)
        return dict(platform=platform.platform(),python=platform.python_version(),sqlite=sqlite3.sqlite_version,
                    cells=count,source_fingerprint=before,fingerprint_scope="all keyed tables, columns and rows",
                    logical_content_preserved=True,copy_ms=round(copy_ms,3),
                    legacy=dict(page_bytes=page,file_bytes=old.stat().st_size,**measure(old,samples,count)),
                    optimized=dict(page_bytes=8192,file_bytes=new.stat().st_size,**measure(new,samples,count)),
                    digested_v9=dict(page_bytes=8192,file_bytes=digested.stat().st_size,verified_blocks=block_count,
                                     **measure(digested,samples,count,readonly=False)),
                    driver_peak_rss_bytes=peak_rss(),opening_budget_seconds=5,
                    limitations=['Fresh connections with uncontrolled OS cache state; this is not OS-cold qualification.',
                                 'Source fingerprints and the maintenance copy warm OS caches before opening measurements.',
                                 'The driver peak includes SQLite copying and fingerprinting; it is not isolated service RSS.',
                                 'Existing native files retain their page size until explicitly copied; no automatic rewrite.'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows',type=int,default=270000);parser.add_argument('--samples',type=int,default=5)
    parser.add_argument('--legacy',type=Path);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not 1<=args.rows<=1048576 or args.samples<1:parser.error('Positive bounded rows and sample count required')
    report=benchmark(args.rows,args.samples,args.legacy.resolve() if args.legacy else None)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
