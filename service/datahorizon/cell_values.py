# SPDX-License-Identifier: GPL-3.0-only
"""Typed cell values computed by SQLite itself, for views over sheet cells (native format 18).

``cells.value`` is a stored generated column holding a cell's number or boolean. SQLite fills it on every write,
including writes by outside tools, so it cannot disagree with the input beside it. Everything else is NULL there:
finding out that text is not a number is the slow part, and storing the text again would only grow the file.
``cell_sql`` reads the typed value of any cell from the column and the input. Formulas, errors and blanks are NULL;
a source view reads a formula's stored result from ``dh_calc_results``.

The expressions follow ``engine.typed`` using only built-in functions that SQLite 3.31 has. Two differences are
accepted:

- SQLite and Python can round the last digit of a decimal number differently.
- ``typed`` also reads non-ASCII digits as numbers and folds a few non-ASCII letters into TRUE and FALSE.
  Such cells are text here.
"""

from .formulas.errors import CELL_ERRORS


def _is_number(text):
    """SQL for engine.NUMBER_SOURCE: one optional sign, digits with at most one point, an optional exponent."""
    body = f"ltrim({text},'+-')"
    mark = f"instr(lower({body}),'e')"
    mantissa = f"CASE WHEN {mark}>0 THEN substr({body},1,{mark}-1) ELSE {body} END"
    exponent = f"CASE WHEN {mark}>0 THEN substr({body},{mark}+1) ELSE '0' END"
    digits = f"ltrim({exponent},'+-')"
    return (f"(length({text})-length({body})<=1 AND ({mantissa}) GLOB '*[0-9]*'"
            f" AND ({mantissa}) NOT GLOB '*[^0-9.]*' AND ({mantissa}) NOT GLOB '*.*.*'"
            f" AND {digits} GLOB '[0-9]*' AND {digits} NOT GLOB '*[^0-9]*'"
            f" AND length({exponent})-length({digits})<=1)")


# Imports write mostly digits, plain decimals and words, so those are recognized before the full number test.
VALUE_SQL = f"""CASE kind
 WHEN 'auto' THEN CASE
  WHEN source='' THEN NULL
  WHEN source NOT GLOB '*[^0-9]*' THEN CAST(source AS NUMERIC)
  WHEN source GLOB '[A-Za-z]*' THEN CASE WHEN length(source) IN (4,5) AND upper(source) IN ('TRUE','FALSE')
   THEN upper(source)='TRUE' END
  WHEN source NOT GLOB '*[^0-9.]*' AND source NOT GLOB '*.*.*' AND source<>'.' THEN CAST(source AS NUMERIC)
  WHEN source GLOB '[0-9.+-]*' AND source NOT GLOB '*[^0-9.eE+-]*' AND {_is_number("source")}
   THEN CAST(source AS NUMERIC) END
 WHEN 'number' THEN CAST(source AS NUMERIC)
 WHEN 'boolean' THEN upper(source)='TRUE' END"""

_ERRORS = ",".join(f"'{code}'" for code in sorted(CELL_ERRORS))


def cell_sql(cells="cells"):
    """SQL for the typed value of a row of ``cells`` that is not a formula."""
    kind, source, value = f"{cells}.kind", f"{cells}.source", f"{cells}.value"
    return f"""CASE WHEN {value} IS NOT NULL THEN {value}
 WHEN {kind}='auto' THEN CASE
  WHEN {source}='' OR {source} GLOB '=*' THEN NULL
  WHEN {source} GLOB '''*' THEN substr({source},2)
  WHEN {source} GLOB '#*' AND upper({source}) IN ({_ERRORS}) THEN NULL
  ELSE {source} END
 WHEN {kind} IN ('text','date','time','datetime') THEN {source} END"""


def error_sql(cells="cells"):
    """SQL that is 1 for a typed or unmaintained error cell and 0 for any other cell that is not a formula."""
    kind, source = f"{cells}.kind", f"{cells}.source"
    return (f"({kind} IN ('error','unmaintained')"
            f" OR ({kind}='auto' AND {source} GLOB '#*' AND upper({source}) IN ({_ERRORS})))")


# The version 1 table with the generated column added after its last stored column.
CELLS = f"""CREATE TABLE cells (sheet_id TEXT NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
 row INTEGER NOT NULL CHECK(row BETWEEN 1 AND 1048576),
 col INTEGER NOT NULL CHECK(col BETWEEN 1 AND 16384),
 source TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'auto',
 style TEXT NOT NULL DEFAULT '{{}}',
 value GENERATED ALWAYS AS ({VALUE_SQL}) STORED,
 PRIMARY KEY(sheet_id,row,col)) WITHOUT ROWID"""

STATE = """CREATE TABLE dh_source_state (source_id TEXT NOT NULL PRIMARY KEY, reason TEXT) WITHOUT ROWID"""


def base_schema(schema):
    """Return the version 18 form of the engine's base schema script."""
    start = schema.index("CREATE TABLE cells ")
    return schema[:start] + CELLS + schema[schema.index(";", start):] + STATE + ";"


def upgrade(db):
    """Rebuild ``cells`` with its typed column and add the source state table, inside the caller's transaction.

    SQLite cannot add a stored generated column to an existing table.
    """
    db.execute("ALTER TABLE cells RENAME TO dh_cells_before_v18")
    db.execute(CELLS)
    db.execute("INSERT INTO cells(sheet_id,row,col,source,kind,style)"
               " SELECT sheet_id,row,col,source,kind,style FROM dh_cells_before_v18 ORDER BY sheet_id,row,col")
    db.execute("DROP TABLE dh_cells_before_v18")
    db.execute(STATE)
