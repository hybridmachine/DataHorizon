# SPDX-License-Identifier: GPL-3.0-only
"""Connection-local, bounded SQLite row images; no persisted objects or callbacks.

Log columns deliberately have no affinity. A JSON journal would lose storage
classes (and cannot carry BLOBs), before semantic validation can reject them.
"""
import hashlib
import sqlite3
from contextlib import closing

from .engine import encoded
from .relational import quote

MAX_RAW_EVENTS = 10_000
MAX_RAW_BYTES = 4 * 1024 * 1024


class Journal:
    def __init__(self, db, tables, *, max_events=MAX_RAW_EVENTS, max_bytes=MAX_RAW_BYTES):
        self.db = db
        self.tables = tables
        # Relationship/schema operations may rebuild a physical table without
        # changing its table catalog entry; DROP TABLE removes its TEMP triggers.
        schema_version = db.execute('PRAGMA main.schema_version').fetchone()[0]
        signature = hashlib.sha256(encoded([tables, schema_version, max_events, max_bytes]).encode()).hexdigest()
        exists = db.execute("SELECT 1 FROM sqlite_temp_schema WHERE name='_dh_cap_config'").fetchone()
        if exists and db.execute('SELECT digest FROM temp._dh_cap_config').fetchone() == (signature,):
            self.clear()
            return
        # TEMP DDL is transactional: inspect actual schema rather than caching a
        # Python flag which could survive a rollback of the installation.
        objects = db.execute("SELECT type,name FROM sqlite_temp_schema WHERE name GLOB '_dh_cap_*' ORDER BY type DESC").fetchall()
        for kind, name in objects:
            if kind in ('trigger', 'table'):
                db.execute('DROP ' + kind + ' temp.' + quote(name))
        db.execute('CREATE TEMP TABLE _dh_cap_config(digest TEXT)')
        db.execute('INSERT INTO temp._dh_cap_config VALUES(?)', (signature,))
        db.execute('CREATE TEMP TABLE _dh_cap_budget(events INTEGER, bytes INTEGER, active INTEGER)')
        db.execute('INSERT INTO temp._dh_cap_budget VALUES(0,0,0)')
        db.execute('CREATE TEMP TABLE _dh_cap_seq(seq INTEGER PRIMARY KEY, table_idx INTEGER)')
        for index, item in enumerate(tables):
            columns = ['_dh_row_id', *(col['name'] for col in item['columns'])]
            names = [f'{prefix}{i}' for prefix in ('o', 'n') for i in range(len(columns))]
            db.execute(f'CREATE TEMP TABLE "_dh_cap_t_{index}"(seq INTEGER PRIMARY KEY, op TEXT, {",".join(names)})')
            for op in ('INSERT', 'UPDATE', 'DELETE'):
                values = [
                    'NULL' if absent else prefix + '.' + quote(column)
                    for prefix, absent in (('OLD', op == 'INSERT'), ('NEW', op == 'DELETE'))
                    for column in columns
                ]
                charge = '128+' + '+'.join(f'coalesce(length(CAST({value} AS BLOB)),0)' for value in values)
                db.execute(f'''CREATE TEMP TRIGGER "_dh_cap_{index}_{op}"
                    AFTER {op} ON main.{quote(item['name'])}
                    WHEN (SELECT active FROM _dh_cap_budget)=1 BEGIN
                    UPDATE _dh_cap_budget SET events=events+1,bytes=bytes+{charge};
                    SELECT CASE WHEN (SELECT events FROM _dh_cap_budget)>{int(max_events)}
                        THEN RAISE(ABORT,'CAPTURE_ROW_LIMIT') END;
                    SELECT CASE WHEN (SELECT bytes FROM _dh_cap_budget)>{int(max_bytes)}
                        THEN RAISE(ABORT,'CAPTURE_BYTE_LIMIT') END;
                    INSERT INTO _dh_cap_seq SELECT events,{index} FROM _dh_cap_budget;
                    INSERT INTO "_dh_cap_t_{index}" SELECT events,'{op}',{','.join(values)} FROM _dh_cap_budget;
                    END''')

    def start(self):
        self.db.execute('UPDATE temp._dh_cap_budget SET active=1')

    def clear(self):
        # SQLITE_INTERRUPT can roll back the entire transaction, including TEMP
        # installation. Cleanup must not mask the original interrupt.
        if not self.db.execute("SELECT 1 FROM sqlite_temp_schema WHERE name='_dh_cap_budget'").fetchone():
            return
        self.db.execute('UPDATE temp._dh_cap_budget SET events=0,bytes=0,active=0')
        self.db.execute('DELETE FROM temp._dh_cap_seq')
        names = self.db.execute("SELECT name FROM sqlite_temp_schema WHERE type='table' AND name GLOB '_dh_cap_t_*'").fetchall()
        for (name,) in names:
            self.db.execute('DELETE FROM temp.' + quote(name))

    def budget(self):
        return self.db.execute('SELECT events,bytes FROM temp._dh_cap_budget').fetchone()

    def events(self):
        """Yield global sequence order with bounded row-at-a-time materialization."""
        with closing(self.db.execute('SELECT seq,table_idx FROM temp._dh_cap_seq ORDER BY seq')) as cursor:
            for seq, index in cursor:
                item = self.tables[index]
                row = self.db.execute(f'SELECT * FROM temp."_dh_cap_t_{index}" WHERE seq=?', (seq,)).fetchone()
                _, op, *values = row
                width = len(item['columns']) + 1
                before = None if op == 'INSERT' else tuple(values[:width])
                after = None if op == 'DELETE' else tuple(values[width:])
                yield seq, item, before, after


def authorize(db, registered, *, cte_names=()):
    """Allow native user tables and our TEMP trigger writes; deny everything else."""
    from .query_sql import FUNCTIONS
    known = {item['name'].lower(): item for item in registered}
    denied = []

    def check(action, one, two, database, trigger):
        own_trigger = (trigger or '').startswith('_dh_cap_')
        if database == 'temp':
            allowed = own_trigger and (one or '').startswith('_dh_cap_') and action in (
                sqlite3.SQLITE_READ, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE)
        elif action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            allowed = True
        elif action == sqlite3.SQLITE_READ and database is None and not two and (one or '').lower() in cte_names:
            allowed = True
        elif action == sqlite3.SQLITE_FUNCTION:
            allowed = (two or '').lower() in FUNCTIONS or own_trigger and (two or '').lower() == 'raise'
        else:
            item = known.get((one or '').lower()) if database == 'main' else None
            columns = {col['name'].lower() for col in item['columns']} if item else set()
            allowed = bool(item) and (
                action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE) and (not trigger or own_trigger)
                or action == sqlite3.SQLITE_UPDATE and (not trigger or own_trigger) and (two or '').lower() in columns
                and (two or '').lower() not in {'_dh_row_id', 'rowid', '_rowid_', 'oid'}
                or action == sqlite3.SQLITE_READ and (not two or two.lower() in columns | {'_dh_row_id'}))
        if allowed:
            return sqlite3.SQLITE_OK
        if not denied:
            denied.append(dict(action=action, object=one or two))
        return sqlite3.SQLITE_DENY

    db.set_authorizer(check)
    return denied
