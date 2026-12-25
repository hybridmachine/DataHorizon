# SPDX-License-Identifier: GPL-3.0-only
"""One-step Undo for edits of rows, columns, sheets and names that a sheet source reads.

Such an edit changes cells one by one, which ``Workbook.changes`` already records. It also rewrites sheets, metadata,
definitions and attachments in many places. TEMP triggers keep the first image of each of those rows, so the history entry
holds everything the edit changed, whichever code changed it.

An entry of ``changes`` for such a row has the key ``("row", table, *primary key)`` and holds the complete row before and
after, or None where it does not exist.
"""

from .engine import require
from .relational import quote

KEYS = {
    "sheets": ("id",),
    "dh_objects": ("namespace", "sheet_id", "id"),
    "dh_relational": ("kind", "id"),
    "dh_cell_attachments": ("sheet_id", "row", "col", "kind"),
}
RECORDS = {"dh_object": "dh_objects", "dh_relational": "dh_relational", "dh_attachment": "dh_cell_attachments"}
LABELS = {"rows_insert": "Insert rows", "rows_delete": "Delete rows", "columns_insert": "Insert columns",
          "columns_delete": "Delete columns", "sheet_rename": "Rename sheet", "sheet_delete": "Delete sheet",
          "name_save": "Change name", "name_delete": "Delete name"}


def affects_source(book, request):
    """Whether this structural edit can change a source, so that it needs a history entry."""
    from .live_sources import sources
    action = request["action"]
    if action not in LABELS:
        return False
    items = sources(book.db)
    if not items:
        return False
    if action.startswith("name_"):
        return any(item["target"]["id"] == request.get("name_id") for item in items)
    sheet = request.get("sheet", None if action.startswith("sheet_") else "Sheet1")
    row = book.db.execute("SELECT id FROM sheets WHERE id=? OR name=? COLLATE NOCASE", (sheet, sheet)).fetchone() \
        if isinstance(sheet, str) else None
    return row is not None and any(item["sheet_id"] == row[0] for item in items)


def _columns(db, table):
    return [row[1] for row in db.execute(f"PRAGMA main.table_info({table})")]


class Capture:
    """Records the rows an edit changes. The caller's transaction owns its TEMP tables and triggers."""

    def __init__(self, book):
        self.db, self.columns = book.db, {table: _columns(book.db, table) for table in KEYS}
        for table, columns in self.columns.items():
            log, keys = f"_dh_undo_{table}", KEYS[table]
            self.db.execute(f"CREATE TEMP TABLE {log}({','.join(f'k{i}' for i in range(len(keys)))},present,"
                            f"{','.join(f'c{i}' for i in range(len(columns)))})")
            self.db.execute(f"CREATE INDEX temp.{log}_key ON {log}({','.join(f'k{i}' for i in range(len(keys)))})")
            for action, image in (("INSERT", "NEW"), ("UPDATE", "OLD"), ("DELETE", "OLD")):
                known = " AND ".join(f"k{i}={image}.{quote(key)}" for i, key in enumerate(keys))
                values = ",".join([*(f"{image}.{quote(key)}" for key in keys), str(int(image == "OLD")),
                                   *(f"{image}.{quote(column)}" for column in columns)])
                self.db.execute(f"CREATE TEMP TRIGGER {log}_{action} AFTER {action} ON main.{table}"
                                f" WHEN NOT EXISTS(SELECT 1 FROM {log} WHERE {known}) BEGIN INSERT INTO {log} VALUES({values}); END")

    def finish(self, changes):
        """Stop recording. Return the history entry: the cells and table records in ``changes``, and every other row."""
        rows = {}
        for table in self.columns:
            for action in ("INSERT", "UPDATE", "DELETE"):
                self.db.execute(f"DROP TRIGGER temp._dh_undo_{table}_{action}")
        for table, columns in self.columns.items():
            keys, log = KEYS[table], f"_dh_undo_{table}"
            join = " AND ".join(f"t.{quote(key)}=l.k{i}" for i, key in enumerate(keys))
            for found in self.db.execute(
                    f"SELECT {','.join(f'l.k{i}' for i in range(len(keys)))},l.present,{','.join(f'l.c{i}' for i in range(len(columns)))},"
                    f"t.{quote(keys[0])} IS NOT NULL,{','.join(f't.{quote(column)}' for column in columns)}"
                    f" FROM temp.{log} l LEFT JOIN main.{table} t ON {join}").fetchall():
                key, found = found[:len(keys)], found[len(keys):]
                before = list(found[1:1 + len(columns)]) if found[0] else None
                after = list(found[2 + len(columns):]) if found[1 + len(columns)] else None
                if before != after:
                    rows[("row", table, *key)] = [before, after]
            self.db.execute(f"DROP TABLE temp.{log}")
        cells = {key: pair for key, pair in changes.items() if key[0] in ("table", "table_step") or key[0] not in _others()}
        return {**rows, **cells}


def _others():
    from .engine import _NON_CELL_CHANGE_KEYS
    return _NON_CELL_CHANGE_KEYS


def restore_sheets(book, rows, removed=False):
    """Put back sheets before their cells, or, with ``removed``, delete added sheets after them."""
    _restore(book, [entry for entry in rows if entry[0][1] == "sheets" and (entry[2] is None) == removed])


def restore_rows(book, rows):
    """Write the earlier image of every other row, and forget everything derived from them."""
    _restore(book, [entry for entry in rows if entry[0][1] != "sheets"])
    book._tx_fixed_arrays = book._fixed_arrays = None
    book._hidden_rows_cache = {}
    book._hidden_rows_changed = book._catalog_changed = True


def merge(book):
    """Leave one record for each row that Undo or Redo of such an edit put back.

    A handler can change a row again in the same operation, for example when it writes into a header. ``changes`` then has a
    second record of that row, and the next Undo could apply neither of them.
    """
    for key in [key for key in book.changes if key[0] in RECORDS]:
        table = RECORDS[key[0]]
        whole = ("row", table, *key[1:])
        if whole in book.changes:
            del book.changes[key]
            where = " AND ".join(f"{quote(column)}=?" for column in KEYS[table])
            found = book.db.execute(f"SELECT {','.join(map(quote, _columns(book.db, table)))} FROM main.{table} WHERE {where}", key[1:]).fetchone()
            book.changes[whole] = [book.changes[whole][0], list(found) if found is not None else None]


def _restore(book, rows):
    """``rows`` holds ``(key, current, wanted)``."""
    # Removing rows first lets two sheets exchange their names or positions.
    for key, current, wanted in sorted(rows, key=lambda entry: entry[2] is not None):
        book.check_operation()
        table = key[1]
        columns = _columns(book.db, table)
        where = " AND ".join(f"{quote(column)}=?" for column in KEYS[table])
        found = book.db.execute(f"SELECT {','.join(map(quote, columns))} FROM main.{table} WHERE {where}", key[2:]).fetchone()
        require((list(found) if found is not None else None) == current, "HISTORY_CONFLICT", "Undo target changed", 409)
        if wanted is None:
            book.db.execute(f"DELETE FROM main.{table} WHERE {where}", key[2:])
        elif current is None:
            book.db.execute(f"INSERT INTO main.{table}({','.join(map(quote, columns))}) VALUES({','.join('?' * len(columns))})", wanted)
        else:
            book.db.execute(f"UPDATE main.{table} SET {','.join(f'{quote(column)}=?' for column in columns)} WHERE {where}",
                            (*wanted, *key[2:]))
        book.changes[key] = [current, wanted]
