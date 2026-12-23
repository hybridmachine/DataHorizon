# SPDX-License-Identifier: GPL-3.0-only
"""Managed single-statement DML and transaction-local Python SQL.

The caller owns the transaction and hook rounds. RETURNING is only a bounded
result projection: TEMP row images are the sole source of recorded changes.
"""
from contextlib import closing
import hashlib
from pathlib import Path
import re
import sqlite3
import struct
import time
from types import SimpleNamespace

from .engine import EngineError, encoded, require
from . import query_sql, relational, relational_rows, sql_capture

ACTIONS = {'sql_execute'}
MAX_RAW_EVENTS = sql_capture.MAX_RAW_EVENTS
MAX_RAW_BYTES = sql_capture.MAX_RAW_BYTES
MAX_RETURNING_ROWS = 1_000
MAX_RETURNING_BYTES = 1 * 1024 * 1024
MANAGED_SQL_MATRIX = dict(
    statements=['INSERT', 'INSERT SELECT', 'UPDATE', 'DELETE', 'WITH DML',
                'ON CONFLICT DO UPDATE', 'ON CONFLICT DO NOTHING',
                'INSERT OR REPLACE', 'UPDATE OR REPLACE', 'RETURNING'],
    max_raw_events=MAX_RAW_EVENTS, max_raw_bytes=MAX_RAW_BYTES,
    max_returning_rows=MAX_RETURNING_ROWS, max_returning_bytes=MAX_RETURNING_BYTES,
    max_returning_columns=256, parameters='typed :name only',
    exclusions=['DDL', 'PRAGMA', 'ATTACH', 'transactions', 'savepoints',
                'internal tables', 'identity writes', 'positional INSERT',
                'OR ROLLBACK', 'non-allowlisted functions', 'multiple statements'])
_IDENTITIES = {'_dh_row_id', 'rowid', '_rowid_', 'oid'}
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}\Z')
_WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


def _tokens(sql):
    require(isinstance(sql, str), 'INVALID_SQL', 'SQL must be text')
    try:
        length = len(sql.encode('utf-8'))
    except UnicodeError as error:
        raise EngineError('INVALID_SQL', 'SQL must be valid UTF-8 text') from error
    require(0 < length <= 65536 and '\0' not in sql, 'INVALID_SQL',
            'SQL needs 1–65,536 UTF-8 bytes without NUL')
    tokens = []
    i = 0
    ended = False
    depth = 0
    while i < len(sql):
        ch = sql[i]
        if ch.isspace() or ch == '\ufeff':
            i += 1
            continue
        if sql.startswith('--', i):
            end = sql.find('\n', i + 2)
            i = len(sql) if end < 0 else end + 1
            continue
        if sql.startswith('/*', i):
            end = sql.find('*/', i + 2)
            require(end >= 0, 'INVALID_SQL', 'Unterminated SQL comment')
            i = end + 2
            continue
        require(not ended, 'INVALID_SQL', 'Exactly one SQL statement is required')
        if ch in "'\"`[":
            endquote = ']' if ch == '[' else ch
            kind = 'string' if ch == "'" else 'identifier'
            i += 1
            value = ''
            while i < len(sql):
                if sql[i] == endquote:
                    i += 1
                    if endquote != ']' and i < len(sql) and sql[i] == endquote:
                        value += endquote
                        i += 1
                        continue
                    break
                value += sql[i]
                i += 1
            else:
                raise EngineError('INVALID_SQL', 'Unterminated SQL quote')
            tokens.append((kind, value))
            continue
        require(ch not in '?@$', 'INVALID_SQL', 'Only :name parameters are supported')
        if ch == ':':
            match = _WORD.match(sql, i + 1)
            require(match is not None and _NAME.fullmatch(match.group()), 'INVALID_SQL',
                    'Use :name parameters with ASCII letters/digits/underscores')
            tokens.append(('parameter', match.group()))
            i = match.end()
            continue
        match = _WORD.match(sql, i)
        if match:
            tokens.append(('word', match.group()))
            i = match.end()
            continue
        if ch == ';':
            require(depth == 0 and tokens, 'INVALID_SQL', 'Unexpected statement terminator')
            ended = True
        else:
            depth += (ch == '(') - (ch == ')')
            require(depth >= 0, 'INVALID_SQL', 'Unbalanced SQL parentheses')
            tokens.append(('punctuation', ch))
        i += 1
    require(tokens and depth == 0, 'INVALID_SQL', 'A complete SQL statement is required')
    # Do not confuse quoted identifiers/literals or intervening punctuation with
    # conflict-policy keywords. SQLite remains the authoritative syntax parser.
    words = [(kind, text.upper()) for kind, text in tokens]
    for n, token in enumerate(words):
        if token == ('word', 'ROLLBACK'):
            require(not (n and words[n-1] == ('word', 'OR')) and
                    not (n >= 2 and words[n-2:n] == [('word', 'ON'), ('word', 'CONFLICT')]),
                    'SQL_DENIED', 'ROLLBACK conflict policies are not supported')
    return tokens


def _statement(tokens):
    def word(index, value):
        return index < len(tokens) and tokens[index][0] == 'word' and tokens[index][1].upper() == value

    def group(index):
        require(index < len(tokens) and tokens[index][1] == '(', 'INVALID_SQL', 'Expected CTE parentheses')
        depth = 1
        index += 1
        while index < len(tokens) and depth:
            if tokens[index][0] == 'punctuation':
                depth += (tokens[index][1] == '(') - (tokens[index][1] == ')')
            index += 1
        require(depth == 0, 'INVALID_SQL', 'Unbalanced CTE')
        return index

    index = 0
    if word(index, 'WITH'):
        index += 1
        if word(index, 'RECURSIVE'):
            index += 1
        while True:
            require(index < len(tokens) and tokens[index][0] in ('word', 'identifier', 'string'),
                    'INVALID_SQL', 'Expected CTE name')
            index += 1
            if index < len(tokens) and tokens[index] == ('punctuation', '('):
                index = group(index)
            require(word(index, 'AS'), 'INVALID_SQL', 'Expected CTE AS')
            index += 1
            if word(index, 'NOT'):
                index += 1
                require(word(index, 'MATERIALIZED'), 'INVALID_SQL', 'Expected MATERIALIZED')
            if word(index, 'MATERIALIZED'):
                index += 1
            index = group(index)
            if index < len(tokens) and tokens[index] == ('punctuation', ','):
                index += 1
                continue
            break
    require(index < len(tokens) and tokens[index][0] == 'word', 'SQL_DENIED', 'Unsupported SQL statement')
    statement = tokens[index][1].upper()
    require(statement in ('SELECT', 'INSERT', 'UPDATE', 'DELETE'), 'SQL_DENIED',
            'Only SELECT, INSERT, UPDATE and DELETE are supported')
    return statement, index


def classify(sql):
    statement, _ = _statement(_tokens(sql))
    return 'query' if statement == 'SELECT' else 'dml'


def _cte_names(tokens):
    """Recognize CTE declarations, including nested ones, for authorizer sources.

    SQLite emits READ(name, '', database=None) for a constant projection over a
    CTE. This is not a physical table read. Only that exact callback is extended.
    """
    result = set()
    for index, (kind, name) in enumerate(tokens):
        if kind not in ('word', 'identifier', 'string'):
            continue
        cursor = index + 1
        if cursor < len(tokens) and tokens[cursor] == ('punctuation', '('):
            depth = 1
            cursor += 1
            while cursor < len(tokens) and depth:
                if tokens[cursor][0] == 'punctuation':
                    depth += (tokens[cursor][1] == '(') - (tokens[cursor][1] == ')')
                cursor += 1
        if cursor < len(tokens) and tokens[cursor][0] == 'word' and tokens[cursor][1].upper() == 'AS':
            cursor += 1
            for keyword in ('NOT', 'MATERIALIZED'):
                if cursor < len(tokens) and tokens[cursor][0] == 'word' and tokens[cursor][1].upper() == keyword:
                    cursor += 1
            if cursor < len(tokens) and tokens[cursor] == ('punctuation', '('):
                require(not name.lower().startswith('_dh_cap_'), 'SQL_DENIED', 'Capture names are reserved')
                result.add(name.lower())
    return result


def _bindings(tokens, declarations, values):
    used = {value for kind, value in tokens if kind == 'parameter'}
    require(isinstance(declarations, (list, tuple)) and len(declarations) <= 64 and
            len(used) <= 64 and isinstance(values, dict), 'INVALID_PARAMETERS',
            'Declare up to 64 typed named parameters')
    result = {}
    normalized = []
    for declaration in declarations:
        require(isinstance(declaration, dict) and not set(declaration) - {'name', 'type', 'nullable'} and
                isinstance(declaration.get('name'), str) and _NAME.fullmatch(declaration['name']),
                'INVALID_PARAMETERS', 'Invalid named parameter declaration')
        key = declaration['name']
        kind = declaration.get('type', 'text')
        nullable = declaration.get('nullable', False)
        require(key not in result and kind in query_sql.TYPES and type(nullable) is bool and key in values,
                'INVALID_PARAMETERS', 'Each parameter needs a unique name, declared type and explicit value')
        stored = query_sql.convert(dict(name=key, type=kind, required=not nullable), values[key], 'invariant')
        result[key] = int(stored) if type(stored) is bool else stored
        normalized.append(dict(name=key, type=kind, nullable=nullable))
    require(set(result) == used == set(values), 'INVALID_PARAMETERS',
            'Declarations and values must exactly match SQL :names')
    return sorted(normalized, key=lambda item: item['name']), result


def _insert_target(tokens, index):
    """INSERT authorizers omit column names; require a safe explicit list."""
    index += 1
    if index < len(tokens) and tokens[index][1].upper() == 'OR':
        index += 2
    require(index < len(tokens) and tokens[index][1].upper() == 'INTO', 'INVALID_SQL', 'Expected INSERT INTO')
    index += 1
    require(index < len(tokens) and tokens[index][0] in ('word', 'identifier', 'string'),
            'INVALID_SQL', 'Expected INSERT target')
    target = tokens[index][1]
    index += 1
    if index < len(tokens) and tokens[index] == ('punctuation', '.'):
        require(target.lower() == 'main', 'SQL_DENIED', 'Only main native tables may be written')
        index += 1
        require(index < len(tokens) and tokens[index][0] in ('word', 'identifier', 'string'),
                'INVALID_SQL', 'Expected INSERT target')
        target = tokens[index][1]
        index += 1
    if index < len(tokens) and tokens[index][0] == 'word' and tokens[index][1].upper() == 'AS':
        index += 2
    require(index < len(tokens) and tokens[index] == ('punctuation', '('), 'SQL_DENIED',
            'INSERT requires an explicit user-column list; record identities are allocated automatically')
    index += 1
    while index < len(tokens) and tokens[index] != ('punctuation', ')'):
        require(tokens[index][1].lower() not in _IDENTITIES, 'SQL_DENIED', 'Record identity is immutable')
        index += 1
    require(index < len(tokens), 'INVALID_SQL', 'Unterminated INSERT column list')
    return target


def _wal_committed_token(path):
    wal = Path(str(path) + '-wal')
    try:
        data = wal.read_bytes()
    except OSError:
        return None
    if len(data) < 32:
        return None
    magic, _fmt, page_size, checkpoint_seq, salt1, salt2, cksum1, cksum2 = struct.unpack('>8I', data[:32])
    if magic not in (0x377f0682, 0x377f0683) or page_size < 512 or (page_size & (page_size - 1)):
        return None
    frame_size = 24 + page_size
    last_commit = None
    offset = 32
    frame_idx = 0
    while offset + frame_size <= len(data):
        pgno, db_size, fs1, fs2, fck1, fck2 = struct.unpack('>6I', data[offset:offset + 24])
        if fs1 != salt1 or fs2 != salt2:
            break
        if db_size != 0:
            last_commit = (frame_idx, pgno, db_size, fck1, fck2)
        offset += frame_size
        frame_idx += 1
    return (checkpoint_seq, salt1, salt2, cksum1, cksum2, last_commit)


def _persistent_state_token(book):
    """Persistent across fresh service opens on an untouched workbook, yet sensitive
    to every managed commit and every direct SQLite write (rollback or WAL mode)."""
    db = book.db
    revision = db.execute('SELECT revision FROM dh_meta').fetchone()[0]
    schema_version = db.execute('PRAGMA schema_version').fetchone()[0]
    workbook_id = getattr(book, 'id', None)
    if workbook_id is None:
        row = db.execute('SELECT workbook_id FROM dh_meta').fetchone()
        workbook_id = row[0] if row else ''
    generation = None
    try:
        row = db.execute('SELECT generation FROM main.dh_calc_meta').fetchone()
        if row is not None and type(row[0]) is int:
            generation = row[0]
    except sqlite3.Error:
        generation = None
    path = getattr(book, 'path', None)
    file_header = None
    wal_token = None
    if path is not None:
        try:
            with open(path, 'rb') as handle:
                header = handle.read(100)
            if len(header) >= 100 and header[:16] == b'SQLite format 3\x00':
                change_counter, page_count = struct.unpack('>2I', header[24:32])
                schema_cookie = struct.unpack('>I', header[40:44])[0]
                if generation is not None and header[18] == 1 and header[19] == 1:
                    change_counter = (change_counter - generation) % (1 << 32)
                file_header = (change_counter, page_count, schema_cookie)
        except OSError:
            pass
        wal_token = _wal_committed_token(path)
    return dict(workbook_id=workbook_id, revision=revision, schema_version=schema_version,
                file_header=file_header, wal_token=wal_token)


def _transitions_digest(transitions):
    canonical = sorted(
        ([item['id'], row_id, before, after] for item, row_id, before, after in transitions),
        key=lambda entry: (entry[0], int(entry[1])),
    )
    return hashlib.sha256(encoded(canonical).encode()).hexdigest()


def _review(persistent_state, tables, sql, normalized, bound, transitions):
    payload = dict(persistent_state=persistent_state, tables_schema=tables, sql=sql,
                   normalized_parameters=normalized, bound_values=bound,
                   transitions_digest=_transitions_digest(transitions))
    return hashlib.sha256(encoded(payload).encode()).hexdigest()


def _progress(book):
    def check():
        event = getattr(book, 'cancel_event', None)
        return int(event is not None and event.is_set() or time.monotonic() > book.deadline)
    return check


def _checkpoint(book):
    event = getattr(book, 'cancel_event', None)
    require(event is None or not event.is_set(), 'CANCELLED', 'Cancellation confirmed before commit', 409)
    require(time.monotonic() <= book.deadline, 'TIMEOUT', 'Operation exceeded its time budget')


def _sql_error(error, denied, book):
    if getattr(error, 'sqlite_errorcode', 0) & 255 == sqlite3.SQLITE_INTERRUPT:
        event = getattr(book, 'cancel_event', None)
        cancelled = event is not None and event.is_set()
        return EngineError('CANCELLED' if cancelled else 'TIMEOUT',
                           'Cancellation confirmed before commit' if cancelled else 'Operation exceeded its time budget',
                           409 if cancelled else 400)
    if denied:
        return EngineError('SQL_DENIED', 'SQL attempted a forbidden operation, object or function', 403)
    if 'CAPTURE_ROW_LIMIT' in str(error) or 'CAPTURE_BYTE_LIMIT' in str(error):
        return EngineError('LIMIT', 'SQL raw capture exceeds 10,000 events or 4 MiB', 409)
    if isinstance(error, sqlite3.IntegrityError):
        return EngineError('CONSTRAINT', str(error), 409)
    return EngineError('INVALID_SQL', str(error))


def _returning(cursor, row_limit, byte_limit, book, *, strict=False):
    if cursor.description is None:
        return None
    columns = [column[0] for column in cursor.description]
    require(len(columns) <= 256, 'QUERY_LIMIT', 'SQL results support at most 256 columns', 409)
    size = len(encoded(columns).encode())
    require(size <= byte_limit, 'QUERY_LIMIT', 'SQL result column names exceed the byte limit', 409)
    rows = []
    truncated = False
    # Drain even after the projection fills: RETURNING completion is part of
    # statement execution, and must not truncate the actual mutation.
    for raw in cursor:
        _checkpoint(book)
        if truncated or len(rows) >= row_limit:
            require(not strict, 'QUERY_LIMIT', 'Python SQL query exceeds its result limit', 409)
            truncated = True
            continue
        row = [query_sql.scalar(value) for value in raw]
        charge = len(encoded(row).encode()) + 1
        if size + charge > byte_limit:
            require(not strict, 'QUERY_LIMIT', 'Python SQL query exceeds its result limit', 409)
            truncated = True
            continue
        rows.append(row)
        size += charge
    return dict(columns=columns, rows=rows, truncated=truncated)


def _transitions(journal, book):
    transitions = {}
    raw_steps = []
    for _, item, old, new in journal.events():
        _checkpoint(book)
        def image(raw, validate):
            if raw is None:
                return None
            result = {col['id']: relational.from_sql(col, stored)
                      for col, stored in zip(item['columns'], raw[1:])}
            if validate:
                for col in item['columns']:
                    relational.value(col, result[col['id']])
            return result
        before, after = image(old, False), image(new, True)
        row_id = str((new if new is not None else old)[0])
        relational_rows.identity(row_id)
        if not relational_rows._same_image(before, after):
            if raw_steps and raw_steps[-1][0]['id'] == item['id'] and raw_steps[-1][1] == row_id:
                merged_before = raw_steps[-1][2]
                if relational_rows._same_image(merged_before, after):
                    raw_steps.pop()
                else:
                    raw_steps[-1] = (item, row_id, merged_before, after)
            else:
                raw_steps.append((item, row_id, before, after))
        key = (item['id'], row_id)
        if key in transitions:
            transitions[key][3] = after
        else:
            transitions[key] = [item, row_id, before, after]
    net = [entry for entry in transitions.values() if not relational_rows._same_image(entry[2], entry[3])]
    return net, raw_steps


def _summary(journal, transitions):
    raw_events, charged_bytes = journal.budget()
    result = dict(raw_events=raw_events, charged_bytes=charged_bytes, inserted=0, updated=0, deleted=0,
                  net_rows=len(transitions), tables=[])
    tables = {}
    for item, _, before, after in transitions:
        entry = tables.setdefault(item['id'], dict(table_id=item['id'], table_name=item['name'],
                                                   inserted=0, updated=0, deleted=0, net_rows=0))
        kind = 'inserted' if before is None else 'deleted' if after is None else 'updated'
        entry[kind] += 1
        entry['net_rows'] += 1
        result[kind] += 1
    result['tables'] = [tables[key] for key in sorted(tables)]
    return result


def execute_dml(book, sql, *, parameters=(), values=None, review_digest=None,
                returning_limit=MAX_RETURNING_ROWS, returning_bytes=MAX_RETURNING_BYTES,
                _out_meta=None):
    tokens = _tokens(sql)
    statement, index = _statement(tokens)
    ctes = _cte_names(tokens)
    require(statement != 'SELECT', 'SQL_DENIED', 'Use the read-only query interface for SELECT')
    normalized, bound = _bindings(tokens, parameters, {} if values is None else values)
    db = book.db
    require(db.in_transaction, 'INVALID_OPERATION', 'Managed SQL requires an active parent transaction')
    _checkpoint(book)
    registered = relational.tables(db)
    pre_state = _persistent_state_token(book)
    if review_digest is not None:
        require(isinstance(review_digest, str) and bool(review_digest),
                'STALE_REVIEW', 'Review the exact SQL, parameters and workbook state again', 409)
    if statement == 'INSERT':
        target = _insert_target(tokens, index)
        item = next((item for item in registered if item['name'].lower() == target.lower()), None)
        require(item is not None, 'SQL_DENIED', 'Only registered native tables may be written')
        sequence = db.execute('SELECT seq FROM sqlite_sequence WHERE name=?', (item['name'],)).fetchone()
        maximum = db.execute('SELECT coalesce(max("_dh_row_id"),0) FROM ' + relational.quote(item['name'])).fetchone()[0]
        require(sequence is None or type(sequence[0]) is int, 'INVALID_FORMAT', 'Invalid native identity high-water mark', 409)
        require(max(maximum, sequence[0] if sequence else 0) < 2**63-1, 'ROW_ID_LIMIT', 'Record identity limit reached', 409)
    require(type(returning_limit) is int and 0 <= returning_limit <= MAX_RETURNING_ROWS and
            type(returning_bytes) is int and 0 < returning_bytes <= MAX_RETURNING_BYTES,
            'INVALID_ARGUMENT', 'Invalid RETURNING bounds')
    recursive = db.execute('PRAGMA recursive_triggers').fetchone()[0]
    journal = None
    denied = []
    saved = {name: getattr(book, name).copy() for name in
             ('changes', 'pending_tables', 'table_record_keys', 'table_field_changes')}
    saved['change_bytes'] = book.change_bytes
    saved['_table_step_seq'] = getattr(book, '_table_step_seq', 0)
    saved['_table_change_count'] = getattr(book, '_table_change_count', 0)
    db.execute('SAVEPOINT dh_sql_dml')
    try:
        journal = sql_capture.Journal(db, registered, max_events=MAX_RAW_EVENTS, max_bytes=MAX_RAW_BYTES)
        journal.start()
        db.execute('PRAGMA recursive_triggers=ON')
        try:
            denied = sql_capture.authorize(db, registered, cte_names=ctes)
            db.set_progress_handler(_progress(book), 1000)
            with closing(db.execute(sql, bound)) as cursor:
                returning = _returning(cursor, returning_limit, returning_bytes, book)
        finally:
            db.set_authorizer(None)
            db.set_progress_handler(None, 0)
        _checkpoint(book)
        transitions, raw_steps = _transitions(journal, book)
        actual_review = _review(pre_state, registered, sql, normalized, bound, transitions)
        if review_digest is not None:
            require(review_digest == actual_review,
                    'STALE_REVIEW', 'Review the exact SQL, parameters, workbook state and affected rows again', 409)
        summary = _summary(journal, transitions)
        seen_keys = set()
        multi_step = False
        for item, row_id, _, _ in raw_steps:
            rec_key = (item['id'], row_id)
            if rec_key in seen_keys:
                multi_step = True
                break
            seen_keys.add(rec_key)
        if multi_step:
            relational_rows.record_steps(book, raw_steps, transitions)
        else:
            for item, row_id, before, after in transitions:
                relational_rows.record_change(book, item, row_id, before, after)
        journal.clear()
        db.execute('RELEASE dh_sql_dml')
        if _out_meta is not None:
            _out_meta['review_digest'] = actual_review
            _out_meta['transitions'] = transitions
        return dict(sql_summary=summary, returning=returning)
    except BaseException as error:
        db.set_authorizer(None)
        db.set_progress_handler(None, 0)
        for name, value in saved.items():
            current = getattr(book, name)
            if isinstance(current, (dict, set)):
                current.clear()
                current.update(value)
            else:
                setattr(book, name, value)
        if db.in_transaction:
            db.execute('ROLLBACK TO dh_sql_dml')
            db.execute('RELEASE dh_sql_dml')
        if isinstance(error, sqlite3.Error):
            raise _sql_error(error, denied, book) from error
        raise
    finally:
        db.set_authorizer(None)
        db.set_progress_handler(None, 0)
        if journal is not None:
            journal.clear()
        db.execute(f'PRAGMA recursive_triggers={int(recursive)}')


def preview(book, args):
    require(isinstance(args, dict) and not set(args) - {'expected_state', 'sql', 'parameters', 'values', 'sample_limit'},
            'INVALID_ARGUMENT', 'Unsupported SQL preview fields')
    sample_limit = args.get('sample_limit', 20)
    require(type(sample_limit) is int and 0 <= sample_limit <= 100, 'INVALID_ARGUMENT', 'sample_limit must be 0–100')
    with book.lock:
        deadline = time.monotonic() + 5
        book.refresh(deadline=deadline)
        require(not book.repair, 'REPAIR_SCOPE', 'SQL is unavailable during table repair', 409)
        require(args.get('expected_state') == book.state(), 'STALE_STATE', 'Refresh before reviewing SQL', 409)
        require(not book.db.in_transaction, 'INVALID_OPERATION', 'SQL preview cannot nest in an operation')
        book.db.execute('BEGIN IMMEDIATE')
        try:
            book.refresh(deadline=deadline)
            state = book.state()
            require(args.get('expected_state') == state, 'STALE_STATE', 'Refresh before reviewing SQL', 409)
            sql = args.get('sql')
            parameters, bound = _bindings(_tokens(sql), args.get('parameters', []), args.get('values', {}))
            # Isolated accumulator: preview must never modify even the identity
            # of live operation dictionaries, pending hook rounds or budgets.
            shadow = SimpleNamespace(db=book.db, id=book.id, path=book.path, state=book.state,
                                     deadline=deadline, cancel_event=None,
                                     changes={}, pending_tables={}, table_record_keys=set(),
                                     table_field_changes=set(), change_bytes=0, _table_step_seq=0, _table_change_count=0)
            meta = {}
            result = execute_dml(shadow, sql, parameters=parameters, values=args.get('values', {}), _out_meta=meta)
            digest = meta['review_digest']
            transitions = meta['transitions']
            samples = [dict(table_id=item['id'], table_name=item['name'], row_id=row_id,
                            op='insert' if before is None else 'delete' if after is None else 'update',
                            before=before, after=after)
                       for item, row_id, before, after in transitions[:sample_limit]]
            return dict(state=state, can_apply=True, review_digest=digest, hooks_executed=False,
                        summary=result['sql_summary'], samples=samples, returning=result['returning'],
                        report=['Preview ran inside a rolled-back savepoint. Required Python rules and event bindings '
                                'do not run during preview and will run on Apply.'])
        finally:
            book.db.set_authorizer(None)
            book.db.set_progress_handler(None, 0)
            if book.db.in_transaction:
                book.db.execute('ROLLBACK')


def mutate(book, request):
    require(isinstance(request, dict) and not set(request) - {
        'action', 'sheet', 'operation_id', 'expected_state', 'label', 'sql', 'parameters', 'values', 'review_digest'
    } and request.get('action') == 'sql_execute', 'INVALID_ARGUMENT', 'Unsupported SQL operation fields')
    result = execute_dml(book, request.get('sql'), parameters=request.get('parameters', []),
                         values=request.get('values', {}), review_digest=request.get('review_digest'))
    return dict(sql_summary=result['sql_summary'], returning=result['returning'])


def execute_broker_sql(book, args):
    require(isinstance(args, dict) and not set(args) - {'sql', 'params', 'parameters'},
            'INVALID_ARGUMENT', 'Unsupported Python SQL fields')
    sql = args.get('sql')
    mode = classify(sql)
    params = args.get('params')
    params = {} if params is None else params
    require(isinstance(params, dict), 'INVALID_PARAMETERS', 'params must be a named-value object')
    declarations = args.get('parameters')
    if declarations is None:
        declarations = []
        kinds = {bool: 'boolean', int: 'integer', float: 'number', str: 'text', type(None): 'text'}
        for name, value in params.items():
            require(type(value) in kinds, 'INVALID_PARAMETERS', 'Python SQL parameters must be scalar values')
            declarations.append(dict(name=name, type=kinds[type(value)], nullable=value is None))
    if mode == 'dml':
        result = execute_dml(book, sql, parameters=declarations, values=params,
                             returning_limit=200, returning_bytes=256*1024)
        return dict(mode='execute', summary=result['sql_summary'], returning=result['returning'])
    tokens = _tokens(sql)
    _, bound = _bindings(tokens, declarations, params)
    ctes = _cte_names(tokens)
    require(book.db.in_transaction, 'INVALID_OPERATION', 'Python SQL requires an active parent transaction')
    registered = relational.tables(book.db)
    denied = []
    try:
        _checkpoint(book)
        # Keep the existing SELECT policy and extend only SQLite's ephemeral
        # zero-column CTE read callback (never main/temp physical table reads).
        def install(check):
            def authorize(action, one, two, database, source):
                if (action == sqlite3.SQLITE_READ and database is None and not two
                        and (one or '').lower() in ctes):
                    return sqlite3.SQLITE_OK
                return check(action, one, two, database, source)
            book.db.set_authorizer(authorize)
        _, denied = query_sql.authorize(SimpleNamespace(set_authorizer=install), registered)
        book.db.set_progress_handler(_progress(book), 1000)
        with closing(book.db.execute(sql, bound)) as cursor:
            result = _returning(cursor, 1000, 512*1024, book, strict=True)
        _checkpoint(book)
        return dict(mode='query', columns=result['columns'], rows=result['rows'])
    except sqlite3.Error as error:
        raise _sql_error(error, denied, book) from error
    finally:
        book.db.set_authorizer(None)
        book.db.set_progress_handler(None, 0)
