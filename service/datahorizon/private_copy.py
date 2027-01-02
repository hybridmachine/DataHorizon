# SPDX-License-Identifier: GPL-3.0-only
"""Copy a workbook into another file without holding it, for queries, list jobs and Save a copy.

SQLite holds the workbook for one step at a time, so whoever edits it waits for a few milliseconds at most. What was copied counts
only when nobody wrote anything from before the first look at the workbook until after the last step."""
import math
from pathlib import Path
import sqlite3
import time
from .engine import EngineError

# A copy may take a fixed time, and more for a larger workbook: one second for each COPY_RATE bytes. That is about what a slow USB
# drive writes. A disk that is slower than this gives an error instead of a job that seems to hang.
COPY_SECONDS=10
COPY_RATE=10_000_000
SAVE_SECONDS=900  # The most for Save a copy, because its client waits for one answer.
COPY_PAGES=256  # SQLite holds the workbook for one step of this many pages, a few milliseconds. Whoever writes waits that long.


def copy_limit(size):
    """Return how many seconds the copy of a workbook with this many bytes may take."""
    return COPY_SECONDS+size/COPY_RATE


def stored_bytes(path):
    """Return the size of a workbook, with the pages that only the -wal file of another program's connection holds."""
    size=path.stat().st_size
    try:return size+Path(str(path)+'-wal').stat().st_size
    except FileNotFoundError:return size


class Moved(Exception):
    """Something was written to the workbook, or its results changed, during a copy."""


class Clock:
    """What one kind of work may take, however often a copy starts again."""
    def __init__(self,seconds,bound=math.inf):self.left=seconds;self.bound=bound;self.deadline=math.inf;self.took=0
    def __enter__(self):self.started=time.monotonic();self.deadline=min(self.started+self.left-self.took,self.bound);return self
    def __exit__(self,*_):self.took+=time.monotonic()-self.started;self.deadline=math.inf


def busy(error):
    """Another program holds the workbook at this moment."""
    return getattr(error,'sqlite_errorcode',0)&255 in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED)


def refreshed(book):
    """Refresh the workbook for an answer about a job. Return the error when another program writes at this moment.

    A job that still runs has an answer without the workbook. Only an answer that depends on it raises the error."""
    try:book.refresh()
    except sqlite3.OperationalError as error:
        if not busy(error):raise
        return error


def left_by_a_dead_writer(error):
    """A program died while it wrote. Only a connection that can write puts the file in order."""
    return getattr(error,'sqlite_errorcode',0)==sqlite3.SQLITE_READONLY_ROLLBACK


def written(source,check):
    """Return a number that is another one after every change that anyone else wrote to the file of this connection."""
    while True:
        check()
        try:return source.execute('PRAGMA data_version').fetchall()[0][0]
        except sqlite3.OperationalError as error:
            if not busy(error):raise
        time.sleep(.001)  # Someone is writing at this moment.


def copy_pages(source,target,version,check,pages=COPY_PAGES,*,keep=False):
    """Copy the file of ``source``, which ``written`` gave this version, step by step. Raise Moved after any write by others.

    With ``keep`` somebody needs the copy later, so SQLite protects it against a crash or a power failure."""
    def progress(status,*_):
        check()
        if status not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED) and written(source,check)!=version:raise Moved
    if not keep:  # Nobody needs this file after a crash.
        target.execute('PRAGMA synchronous=OFF');target.execute('PRAGMA journal_mode=OFF').fetchall()
    source.backup(target,pages=pages,progress=progress,sleep=.001)
    if written(source,check)!=version:raise Moved


def copy_timeout(size,took,tries):
    """Return the error for a copy that took too long, or that started too often."""
    if tries>2:return EngineError('TIMEOUT',f'The results in the workbook changed {tries-1} times while DataHorizon copied it. DataHorizon stopped after {took:.0f} s. Try again when the changes pause',409)
    return EngineError('TIMEOUT',f'Copying the workbook ({size/1e6:,.1f} MB) took too long. DataHorizon stopped after {took:.0f} s. Try again when the computer or the disk is less busy',409,workbook_bytes=size,copy_seconds=round(took,1))
