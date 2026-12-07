# SPDX-License-Identifier: GPL-3.0-only
"""Versioned portable presentation and explicitly declared list definitions."""
from bisect import bisect_right
import json
import math
import re
from .engine import EngineError, require, integer, rectangle, boolean, encoded
from .temporal import Temporal

MAX_ROWS = 1_048_576
MAX_COLS = 16_384
V3_MAX_SECTIONS = 1024
V10_MAX_RANGES = 16_384
V3_MAX_FROZEN_ROWS = 16
V3_MAX_FROZEN_COLUMNS = 8
V10_MAX_FROZEN_ROWS = 64
V10_MAX_FROZEN_COLUMNS = 26
ROW_HEIGHT_BOUNDS = (18, 1000)
COL_WIDTH_BOUNDS = (30, 2000)

V3_PRESENTATION_KEYS = frozenset({
    'rows', 'columns', 'hidden_rows', 'hidden_columns',
    'freeze_top_row', 'freeze_first_column', 'frozen_rows', 'frozen_columns',
    'named_views',
})
V10_PRESENTATION_KEYS = frozenset({
    'default_row_height', 'default_column_width',
    'row_ranges', 'column_ranges',
    'hidden_row_ranges', 'hidden_column_ranges',
})
ALL_PRESENTATION_KEYS = V3_PRESENTATION_KEYS | V10_PRESENTATION_KEYS


def name(value):
    require(isinstance(value, str) and 1 <= len(value) <= 64 and value == value.strip() and not any(ord(c) < 32 or ord(c) == 127 for c in value),
            'INVALID_METADATA', 'Names need 1–64 printable characters')
    return value


def list_spec(value):
    require(isinstance(value, dict) and not set(value) - {'r1', 'c1', 'r2', 'c2', 'header', 'sort', 'filters'},
            'INVALID_METADATA', 'Unsupported list definition')
    r1, c1, r2, c2 = rectangle(value)
    boolean(value.get('header', False), 'header')
    for key in ('sort', 'filters'):
        items = value.get(key, [])
        require(isinstance(items, list) and len(items) <= 8, 'INVALID_METADATA', 'At most eight list criteria')
        for item in items:
            require(isinstance(item, dict), 'INVALID_METADATA', 'List criteria must be objects')
            integer(item.get('col'), c1, c2, 'column')
            if key == 'sort':
                require(not set(item) - {'col', 'descending'}, 'INVALID_METADATA', 'Invalid sort key')
                boolean(item.get('descending', False), 'descending')
            else:
                require(not set(item) - {'col', 'op', 'value', 'value_kind'} and item.get('op') in ('=', '<>', '<', '>', '<=', '>=', 'contains'),
                        'INVALID_METADATA', 'Invalid filter')
                scalar = item.get('value')
                require(type(scalar) in (str, int, float, bool, type(None)), 'INVALID_METADATA', 'Filter must be scalar')
                require(type(scalar) not in (int, float) or math.isfinite(scalar), 'INVALID_METADATA', 'Filter must be finite')
                if 'value_kind' in item:
                    require(item['value_kind'] in ('date', 'time', 'datetime') and item['op'] != 'contains',
                            'INVALID_METADATA', 'Invalid temporal filter')
                    try:
                        Temporal(scalar, item['value_kind'])
                    except ValueError:
                        require(False, 'INVALID_METADATA', 'Invalid ISO filter value')
                if item['op'] == 'contains':
                    require(type(scalar) is str, 'INVALID_METADATA', 'Contains requires Text')
    return dict(r1=r1, c1=c1, r2=r2, c2=c2, header=value.get('header', False), sort=value.get('sort', []), filters=value.get('filters', []))


def presentation_needs_v10(value):
    """Return True if a validated presentation dict uses v10-only keys or raised frozen bounds."""
    if not isinstance(value, dict):
        return False
    if V10_PRESENTATION_KEYS.intersection(value):
        return True
    fr = value.get('frozen_rows', 0)
    fc = value.get('frozen_columns', 0)
    if type(fr) is int and fr > V3_MAX_FROZEN_ROWS:
        return True
    if type(fc) is int and fc > V3_MAX_FROZEN_COLUMNS:
        return True
    return False


def _validate_size_ranges(ranges, maximum, low, high, legacy_indices):
    require(isinstance(ranges, list) and len(ranges) <= V10_MAX_RANGES,
            'INVALID_METADATA', f'At most {V10_MAX_RANGES:,} size ranges')
    prev_end = -1
    starts = []
    ends = []
    for item in ranges:
        require(isinstance(item, list) and len(item) == 3, 'INVALID_METADATA', 'Size range must be [start, end, size]')
        start = integer(item[0], 0, maximum - 1, 'range start')
        end = integer(item[1], start, maximum - 1, 'range end')
        integer(item[2], low, high, 'size')
        require(start > prev_end, 'INVALID_METADATA', 'Size ranges must be strictly sorted and non-overlapping')
        prev_end = end
        starts.append(start)
        ends.append(end)
    if legacy_indices and starts:
        for idx in legacy_indices:
            pos = bisect_right(starts, idx) - 1
            require(pos < 0 or idx > ends[pos], 'INVALID_METADATA', 'Size range overlaps individual section size')


def _validate_hidden_ranges(ranges, maximum, legacy_indices):
    require(isinstance(ranges, list) and len(ranges) <= V10_MAX_RANGES,
            'INVALID_METADATA', f'At most {V10_MAX_RANGES:,} hidden ranges')
    prev_end = -1
    starts = []
    ends = []
    for item in ranges:
        require(isinstance(item, list) and len(item) == 2, 'INVALID_METADATA', 'Hidden range must be [start, end]')
        start = integer(item[0], 0, maximum - 1, 'hidden start')
        end = integer(item[1], start, maximum - 1, 'hidden end')
        require(start > prev_end, 'INVALID_METADATA', 'Hidden ranges must be strictly sorted and non-overlapping')
        prev_end = end
        starts.append(start)
        ends.append(end)
    if legacy_indices and starts:
        for idx in legacy_indices:
            pos = bisect_right(starts, idx) - 1
            require(pos < 0 or idx > ends[pos], 'INVALID_METADATA', 'Hidden range overlaps individual hidden section')


def presentation(value, *, format_version=10):
    require(isinstance(value, dict) and not set(value) - ALL_PRESENTATION_KEYS,
            'INVALID_METADATA', 'Unsupported presentation setting')
    if format_version < 10 and presentation_needs_v10(value):
        raise EngineError('INVALID_FORMAT', 'Extended presentation settings require native format 10', 409)
    legacy_sizes = {}
    for key, maximum, (low, high) in (('rows', MAX_ROWS, ROW_HEIGHT_BOUNDS), ('columns', MAX_COLS, COL_WIDTH_BOUNDS)):
        sizes = value.get(key, {})
        require(isinstance(sizes, dict) and len(sizes) <= V3_MAX_SECTIONS, 'INVALID_METADATA', 'At most 1,024 section sizes')
        indices = set()
        for section, size in sizes.items():
            require(isinstance(section, str) and re.fullmatch(r'0|[1-9][0-9]{0,6}', section), 'INVALID_METADATA', 'Invalid section key')
            idx = integer(int(section), 0, maximum - 1, 'section')
            integer(size, low, high, 'size')
            indices.add(idx)
        legacy_sizes[key] = indices
    legacy_hidden = {}
    for key, maximum in (('hidden_rows', MAX_ROWS), ('hidden_columns', MAX_COLS)):
        sections = value.get(key, [])
        require(isinstance(sections, list) and len(sections) <= V3_MAX_SECTIONS, 'INVALID_METADATA', 'At most 1,024 hidden sections')
        for section in sections:
            integer(section, 0, maximum - 1, 'hidden section')
        require(len(set(sections)) == len(sections), 'INVALID_METADATA', 'Duplicate hidden sections')
        legacy_hidden[key] = set(sections)
    if 'default_row_height' in value:
        integer(value['default_row_height'], ROW_HEIGHT_BOUNDS[0], ROW_HEIGHT_BOUNDS[1], 'default_row_height')
    if 'default_column_width' in value:
        integer(value['default_column_width'], COL_WIDTH_BOUNDS[0], COL_WIDTH_BOUNDS[1], 'default_column_width')
    if 'row_ranges' in value:
        _validate_size_ranges(value['row_ranges'], MAX_ROWS, ROW_HEIGHT_BOUNDS[0], ROW_HEIGHT_BOUNDS[1], legacy_sizes['rows'])
    if 'column_ranges' in value:
        _validate_size_ranges(value['column_ranges'], MAX_COLS, COL_WIDTH_BOUNDS[0], COL_WIDTH_BOUNDS[1], legacy_sizes['columns'])
    if 'hidden_row_ranges' in value:
        _validate_hidden_ranges(value['hidden_row_ranges'], MAX_ROWS, legacy_hidden['hidden_rows'])
    if 'hidden_column_ranges' in value:
        _validate_hidden_ranges(value['hidden_column_ranges'], MAX_COLS, legacy_hidden['hidden_columns'])
    max_fr = V10_MAX_FROZEN_ROWS if format_version >= 10 else V3_MAX_FROZEN_ROWS
    max_fc = V10_MAX_FROZEN_COLUMNS if format_version >= 10 else V3_MAX_FROZEN_COLUMNS
    for key, maximum in (('frozen_rows', max_fr), ('frozen_columns', max_fc)):
        if key in value:
            integer(value[key], 0, maximum, key)
    for key in ('freeze_top_row', 'freeze_first_column'):
        if key in value:
            boolean(value[key], key)
    views = value.get('named_views', {})
    require(isinstance(views, dict) and len(views) <= 16, 'INVALID_METADATA', 'At most 16 named lists')
    for label, spec in views.items():
        name(label)
        list_spec(spec)
    return value


def validate(namespace, identifier, value, *, format_version=10):
    name(identifier)
    require(namespace in ('presentation', 'list'), 'INVALID_METADATA', 'Unsupported metadata namespace')
    limit = 512 * 1024 if (namespace == 'presentation' and format_version >= 10 and presentation_needs_v10(value)) else 256 * 1024
    require(len(encoded(value).encode()) <= limit, 'LIMIT', f'Metadata payload exceeds {limit // 1024} KiB')
    return presentation(value, format_version=format_version) if namespace == 'presentation' else list_spec(value)


def compress_hidden_intervals(intervals):
    """Coalesce sorted or unsorted 0-based (start, end) intervals into canonical [[s, e], ...]."""
    if not intervals:
        return []
    ordered = sorted((int(a), int(b)) for a, b in intervals)
    out = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start <= out[-1][1] + 1:
            if end > out[-1][1]:
                out[-1][1] = end
        else:
            out.append([start, end])
    return out


def compress_size_intervals(intervals):
    """Coalesce sorted or unsorted 0-based (start, end, size) intervals into canonical [[s, e, px], ...]."""
    if not intervals:
        return []
    ordered = sorted((int(a), int(b), int(sz)) for a, b, sz in intervals)
    out = [list(ordered[0])]
    for start, end, size in ordered[1:]:
        if start == out[-1][1] + 1 and size == out[-1][2]:
            out[-1][1] = end
        else:
            out.append([start, end, size])
    return out


def hidden_intervals(payload, axis):
    """Return sorted coalesced 0-based (start, end) tuples of hidden sections on ``axis`` ('row' or 'col')."""
    if not payload:
        return []
    raw = []
    legacy_key = 'hidden_rows' if axis == 'row' else 'hidden_columns'
    range_key = 'hidden_row_ranges' if axis == 'row' else 'hidden_column_ranges'
    for idx in payload.get(legacy_key, ()):
        raw.append((idx, idx))
    for start, end in payload.get(range_key, ()):
        raw.append((start, end))
    return [tuple(pair) for pair in compress_hidden_intervals(raw)]


def size_intervals(payload, axis):
    """Return sorted coalesced 0-based (start, end, px) tuples of custom sizes on ``axis`` ('row' or 'col')."""
    if not payload:
        return []
    raw = []
    legacy_key = 'rows' if axis == 'row' else 'columns'
    range_key = 'row_ranges' if axis == 'row' else 'column_ranges'
    for key, size in payload.get(legacy_key, {}).items():
        idx = int(key)
        raw.append((idx, idx, size))
    for start, end, size in payload.get(range_key, ()):
        raw.append((start, end, size))
    return [tuple(triple) for triple in compress_size_intervals(raw)]


def is_section_hidden(intervals, index_0based):
    """O(log K) membership check against sorted coalesced 0-based (start, end) intervals."""
    if not intervals:
        return False
    # bisect_right with (index_0based, MAX_ROWS) finds the last interval with start <= index_0based.
    pos = bisect_right(intervals, (index_0based, MAX_ROWS)) - 1
    return pos >= 0 and intervals[pos][0] <= index_0based <= intervals[pos][1]


def _shift_interval(start, end, start0, count, delete, maximum):
    """Shift a 0-based inclusive interval [start, end] under insert/delete at 0-based start0."""
    if not delete:
        if end < start0:
            return [(start, end)]
        if start >= start0:
            ns, ne = start + count, min(end + count, maximum - 1)
            return [(ns, ne)] if ns < maximum else []
        # Straddles insertion point: split into before-insert and shifted-after-insert so newly inserted
        # rows/columns stay at default size / visible.
        out = [(start, start0 - 1)]
        ns, ne = start0 + count, min(end + count, maximum - 1)
        if ns < maximum:
            out.append((ns, ne))
        return out
    end0 = start0 + count - 1
    if end < start0:
        return [(start, end)]
    if start > end0:
        return [(start - count, end - count)]
    if start >= start0 and end <= end0:
        return []
    out = []
    if start < start0:
        out.append((start, start0 - 1))
    if end > end0:
        out.append((start0, end - count))
    return out


def shift_presentation(payload, axis, start_1based, count, delete):
    """Shift custom sizes and hidden sections in a presentation dict for a whole-row/column structural edit.

    Returns ``(updated_payload, changed, hidden_changed)``.
    """
    if not isinstance(payload, dict) or not payload:
        return payload, False, False
    maximum = MAX_ROWS if axis == 'row' else MAX_COLS
    start0 = start_1based - 1
    legacy_size_key = 'rows' if axis == 'row' else 'columns'
    range_size_key = 'row_ranges' if axis == 'row' else 'column_ranges'
    legacy_hidden_key = 'hidden_rows' if axis == 'row' else 'hidden_columns'
    range_hidden_key = 'hidden_row_ranges' if axis == 'row' else 'hidden_column_ranges'

    old_sizes = size_intervals(payload, axis)
    old_hidden = hidden_intervals(payload, axis)
    new_sizes_raw = []
    for s, e, px in old_sizes:
        for ns, ne in _shift_interval(s, e, start0, count, delete, maximum):
            new_sizes_raw.append((ns, ne, px))
    new_sizes = [tuple(x) for x in compress_size_intervals(new_sizes_raw)]

    new_hidden_raw = []
    for s, e in old_hidden:
        for ns, ne in _shift_interval(s, e, start0, count, delete, maximum):
            new_hidden_raw.append((ns, ne))
    new_hidden = [tuple(x) for x in compress_hidden_intervals(new_hidden_raw)]

    sizes_changed = new_sizes != old_sizes
    hidden_changed = new_hidden != old_hidden
    if not sizes_changed and not hidden_changed:
        return payload, False, False

    updated = dict(payload)
    if sizes_changed:
        used_ranges = range_size_key in payload
        total_cells = sum(e - s + 1 for s, e, _ in new_sizes)
        if not used_ranges and total_cells <= V3_MAX_SECTIONS:
            updated.pop(range_size_key, None)
            if new_sizes:
                updated[legacy_size_key] = {str(idx): px for s, e, px in new_sizes for idx in range(s, e + 1)}
            else:
                updated.pop(legacy_size_key, None)
        else:
            updated.pop(legacy_size_key, None)
            if new_sizes:
                require(len(new_sizes) <= V10_MAX_RANGES, 'LIMIT', f'Shifted size ranges exceed {V10_MAX_RANGES:,}')
                updated[range_size_key] = [list(x) for x in new_sizes]
            else:
                updated.pop(range_size_key, None)
    if hidden_changed:
        used_ranges = range_hidden_key in payload
        total_cells = sum(e - s + 1 for s, e in new_hidden)
        if not used_ranges and total_cells <= V3_MAX_SECTIONS:
            updated.pop(range_hidden_key, None)
            if new_hidden:
                updated[legacy_hidden_key] = [idx for s, e in new_hidden for idx in range(s, e + 1)]
            else:
                updated.pop(legacy_hidden_key, None)
        else:
            updated.pop(legacy_hidden_key, None)
            if new_hidden:
                require(len(new_hidden) <= V10_MAX_RANGES, 'LIMIT', f'Shifted hidden ranges exceed {V10_MAX_RANGES:,}')
                updated[range_hidden_key] = [list(x) for x in new_hidden]
            else:
                updated.pop(range_hidden_key, None)
    return updated, True, hidden_changed


def read(book, sheet, args):
    with book.lock:
        book.refresh()
        book.db.execute('BEGIN')
        try:
            book.refresh()
            require(args.get('expected_state') == book.state(), 'STALE_STATE', 'Refresh metadata before continuing', 409)
            identity = book.sheet(sheet)
            rows = [] if book.db.execute('SELECT format_version FROM dh_meta').fetchone()[0] < 3 else book.db.execute(
                'SELECT namespace,id,payload FROM dh_objects WHERE sheet_id=? ORDER BY namespace,id', (identity,)).fetchall()
            result = dict(
                state=book.state(),
                sheet=identity,
                objects=[dict(namespace=n, id=i, payload=json.loads(p)) for n, i, p in rows if n in ('presentation', 'list')],
            )
            require(len(encoded(result).encode()) <= 4 * 1024 * 1024, 'READ_LIMIT', 'Metadata response exceeds 4 MiB')
            return result
        finally:
            book.db.execute('ROLLBACK')
