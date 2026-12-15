# SPDX-License-Identifier: GPL-3.0-only
"""Shared sheet-geometry interchange helpers for XLSX and ODS (tree and streaming).

Handles invertible unit conversions, bounded RLE collectors for row heights, column
widths, and hidden intervals, non-overlapping merge collection, frozen-pane clamping,
sheet visibility / R8 last-visible-sheet promotion, native dh_objects persistence, and
ECMA-376 / ODF 1.3 XML emission.
"""
import bisect
import heapq
import json
import math
import re
import xml.etree.ElementTree as ET

from . import geometry, metadata, styles as styles_mod
from .engine import EngineError, encoded, require
from .formula import FormulaError, MAX_COLS, MAX_ROWS, address, coordinates

GEOMETRY_CATEGORY = "sheet.geometry"
_TRUE = ("1", "true")
WIDTH_TOLERANCE = 0.1  # Excel characters, matching xlsx_features.WIDTH_TOLERANCE
_ODS_STOCK_COL_WIDTHS = frozenset(("2.258cm", "2.267cm", "0.889in", "0.8925in"))
_ODS_DEFAULT_ROW_PROMOTE_MIN = 65_536  # trailing repeated custom-height run promoted to default_row_height

_LENGTH_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(cm|mm|in|pt|pc|px)\s*$", re.IGNORECASE)
_ODS_UNIT_PX = {
    "px": 1.0,
    "pt": 96.0 / 72.0,
    "pc": 16.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
}


# ---------------------------------------------------------------------------
# Invertible unit conversions
# ---------------------------------------------------------------------------

def _parse_float(value):
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


MIN_ROW_HEIGHT, MAX_ROW_HEIGHT = metadata.ROW_HEIGHT_BOUNDS
MIN_COL_WIDTH, MAX_COL_WIDTH = metadata.COL_WIDTH_BOUNDS
MAX_RLE_INTERVALS = metadata.V10_MAX_RANGES
MAX_FROZEN_ROWS_V10 = metadata.V10_MAX_FROZEN_ROWS
MAX_FROZEN_COLS_V10 = metadata.V10_MAX_FROZEN_COLUMNS
OBJECT_BYTES_V3 = 256 * 1024
OBJECT_BYTES_V10 = 512 * 1024


def xlsx_height_to_px(points):
    """Convert XLSX row height in points to clamped native px (18..1000) and clamped flag."""
    raw = round(points * 96.0 / 72.0)
    clamped = max(MIN_ROW_HEIGHT, min(MAX_ROW_HEIGHT, raw))
    return clamped, clamped != raw


def px_to_xlsx_height(px):
    """Convert native row height in px (18..1000) to exact 2-decimal XLSX points."""
    return round(px * 72.0 / 96.0, 2)


def xlsx_width_to_px(chars):
    """Convert XLSX column width (Excel character units) to clamped native px (30..2000) and clamped flag."""
    raw = round(chars * 7.0) if chars >= 1.0 else round(chars * 12.0)
    clamped = max(MIN_COL_WIDTH, min(MAX_COL_WIDTH, raw))
    return clamped, clamped != raw


def px_to_xlsx_width(px):
    """Convert native column width in px (30..2000) to invertible XLSX character units."""
    return round(px / 7.0, 4)


def ods_length_to_px(text, *, is_col):
    """Parse an ODF CSS length (cm/mm/in/pt/pc/px) to (clamped_px, was_clamped), or (None, False)."""
    if not isinstance(text, str):
        return None, False
    match = _LENGTH_RE.match(text)
    if match is None:
        return None, False
    amount = float(match[1])
    if not math.isfinite(amount):
        return None, False
    raw = round(amount * _ODS_UNIT_PX[match[2].lower()])
    lo = MIN_COL_WIDTH if is_col else MIN_ROW_HEIGHT
    hi = MAX_COL_WIDTH if is_col else MAX_ROW_HEIGHT
    clamped = max(lo, min(hi, raw))
    return clamped, clamped != raw


def px_to_ods_cm(px):
    """Convert native pixel size to invertible 4-decimal ODF cm string."""
    return f"{px * 2.54 / 96.0:.4f}cm"


# ---------------------------------------------------------------------------
# Bounded RLE builders & workbook merge budget
# ---------------------------------------------------------------------------

class MergeBudget:
    """Workbook-wide limits for geometry and rules across imported sheets."""

    def __init__(self, limit=geometry.MAX_MERGES_PER_WORKBOOK):
        self.limit = limit
        self.used = 0
        self.validation_count = 0
        self.conditional_count = 0
        self.fixed_count = 0
        self.fixed_cells = 0

    def reserve_fixed(self, cells):
        from .fixed_arrays import MAX_ARRAYS, MAX_RESERVED_CELLS, MAX_SPILL_CELLS
        self.fixed_count += 1
        self.fixed_cells += cells
        require(cells <= MAX_SPILL_CELLS and self.fixed_cells <= MAX_RESERVED_CELLS
                and self.fixed_count <= MAX_ARRAYS, "LIMIT", "Workbook exceeds fixed array limits")

    @property
    def remaining(self):
        return max(0, self.limit - self.used)

    def consume(self, count):
        self.used += count


class _RleHiddenBuilder:
    """Streams hidden 0-based inclusive intervals while merging adjacent runs in O(K) memory."""

    def __init__(self, limit=MAX_RLE_INTERVALS):
        self.limit = limit
        self.intervals = []
        self.overflow = 0

    def add(self, start, end):
        if end < start:
            return
        if self.intervals:
            ps, pe = self.intervals[-1]
            if start >= ps and start <= pe + 1:
                if end > pe:
                    self.intervals[-1] = (ps, end)
                return
        if len(self.intervals) >= self.limit:
            self._compact()
            if len(self.intervals) >= self.limit:
                self.overflow += 1
                return
        self.intervals.append((start, end))

    def _compact(self):
        if not self.intervals:
            return
        compressed = metadata.compress_hidden_intervals(self.intervals)
        if len(compressed) > self.limit:
            self.overflow += len(compressed) - self.limit
            compressed = compressed[:self.limit]
        self.intervals = [tuple(item) for item in compressed]

    def finish(self):
        self._compact()
        return [[s, e] for s, e in self.intervals]


class _RleSizeBuilder:
    """Streams (start, end, px) 0-based inclusive intervals; later entries overwrite earlier ones on overlap."""

    def __init__(self, limit=MAX_RLE_INTERVALS):
        self.limit = limit
        self.intervals = []  # (seq, start, end, px)
        self._seq = 0
        self.overflow = 0

    def add(self, start, end, px):
        if end < start:
            return
        if self.intervals:
            pseq, ps, pe, ppx = self.intervals[-1]
            if px == ppx and start >= ps and start <= pe + 1:
                if end > pe:
                    self.intervals[-1] = (pseq, ps, end, ppx)
                return
        if len(self.intervals) >= self.limit:
            self._compact()
            if len(self.intervals) >= self.limit:
                self.overflow += 1
                return
        self._seq += 1
        self.intervals.append((self._seq, start, end, px))

    def _compact(self):
        if not self.intervals:
            return
        # Exact O(K log K) painter's sweep-line: later seq wins on overlap, preserving both prefix and suffix.
        events = []
        for seq, s, e, px in self.intervals:
            events.append((s, 0, seq, e, px))
            events.append((e + 1, 1, seq, e, px))
        events.sort(key=lambda ev: ev[0])
        active = []  # max-heap via (-seq, e, px)
        merged = []
        idx = 0
        n = len(events)
        while idx < n:
            pos = events[idx][0]
            while idx < n and events[idx][0] == pos:
                _, kind, seq, e, px = events[idx]
                if kind == 0:
                    heapq.heappush(active, (-seq, e, px))
                idx += 1
            while active and active[0][1] < pos:
                heapq.heappop(active)
            if not active or idx >= n:
                continue
            next_pos = events[idx][0]
            if next_pos <= pos:
                continue
            win_px = active[0][2]
            seg_end = next_pos - 1
            if merged and merged[-1][1] + 1 == pos and merged[-1][2] == win_px:
                merged[-1][1] = seg_end
            else:
                merged.append([pos, seg_end, win_px])
        if len(merged) > self.limit:
            self.overflow += len(merged) - self.limit
            merged = merged[:self.limit]
        self.intervals = [(i + 1, s, e, px) for i, (s, e, px) in enumerate(merged)]
        self._seq = len(self.intervals)

    def finish(self):
        self._compact()
        return [[s, e, px] for _, s, e, px in self.intervals]


def _filter_disjoint_merges(raw_ranges, cap):
    """Sort `raw_ranges`, drop overlapping merges in O(M log M), and cap at `cap`.

    Returns (accepted_sorted_lists, overlap_count, dropped_limit_count).
    """
    if not raw_ranges:
        return [], 0, 0
    ordered = sorted(raw_ranges)
    accepted = []
    active_heap = []  # (r2, c1, c2)
    active_cols = []  # sorted disjoint (c1, c2)
    overlaps = 0
    dropped_limit = 0
    for r1, c1, r2, c2 in ordered:
        while active_heap and active_heap[0][0] < r1:
            _, ac1, ac2 = heapq.heappop(active_heap)
            pos = bisect.bisect_left(active_cols, (ac1, ac2))
            if pos < len(active_cols) and active_cols[pos] == (ac1, ac2):
                active_cols.pop(pos)
        idx = bisect.bisect_left(active_cols, (c1, -1))
        conflict = (
            (idx > 0 and active_cols[idx - 1][1] >= c1)
            or (idx < len(active_cols) and active_cols[idx][0] <= c2)
        )
        if conflict:
            overlaps += 1
            continue
        if len(accepted) >= cap:
            dropped_limit += 1
            continue
        accepted.append([r1, c1, r2, c2])
        active_cols.insert(idx, (c1, c2))
        heapq.heappush(active_heap, (r2, c1, c2))
    return accepted, overlaps, dropped_limit


def _parse_merge_ref(ref):
    """Parse an XLSX mergeCell ref ('A1:B2' or 'A1') into (r1, c1, r2, c2), 'single', or None."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    parts = ref.strip().split(":")
    if len(parts) == 1:
        try:
            r, c = coordinates(parts[0])
        except FormulaError:
            return None
        if 1 <= r <= MAX_ROWS and 1 <= c <= MAX_COLS:
            return "single"
        return None
    if len(parts) != 2:
        return None
    try:
        r1, c1 = coordinates(parts[0])
        r2, c2 = coordinates(parts[1])
    except FormulaError:
        return None
    if r1 > r2:
        r1, r2 = r2, r1
    if c1 > c2:
        c1, c2 = c2, c1
    if not (1 <= r1 <= r2 <= MAX_ROWS and 1 <= c1 <= c2 <= MAX_COLS):
        return None
    if r1 == r2 and c1 == c2:
        return "single"
    return (r1, c1, r2, c2)


# ---------------------------------------------------------------------------
# Workbook visibility normalization (R8)
# ---------------------------------------------------------------------------

def resolve_workbook_visibilities(names, raw_states, report):
    """Normalize worksheet states ('visible'|'hidden'|'veryHidden') and enforce R8.

    Maps 'veryHidden' -> 'hidden' with a 'converted' report entry, and if every
    worksheet is hidden, promotes sheet 0 to 'visible' with 'all_sheets_hidden'.
    """
    visibilities = []
    for name, state in zip(names, raw_states):
        if state == "veryHidden":
            visibilities.append("hidden")
            report.add(GEOMETRY_CATEGORY, "converted", "very_hidden_sheet", sheet=name)
        elif state == "hidden":
            visibilities.append("hidden")
        else:
            visibilities.append("visible")
    if visibilities and all(v == "hidden" for v in visibilities):
        visibilities[0] = "visible"
        report.add(GEOMETRY_CATEGORY, "converted", "all_sheets_hidden", sheet=names[0])
    return visibilities


# ---------------------------------------------------------------------------
# XLSX geometry collector (shared by tree & streaming readers)
# ---------------------------------------------------------------------------

class _RleStyleCollector:
    """Streams (start1, end1, style_dict) 1-based inclusive intervals with bounded palette & range caps."""

    def __init__(self, range_limit=styles_mod.MAX_STYLE_RANGES, palette_limit=styles_mod.MAX_PALETTE_STYLES):
        self._builder = _RleSizeBuilder(limit=range_limit)
        self._palette = []
        self._by_key = {}
        self._palette_limit = palette_limit
        self.overflow = 0

    def add(self, start1, end1, style_dict):
        if not style_dict or end1 < start1:
            return
        key = encoded(style_dict)
        idx = self._by_key.get(key)
        if idx is None:
            if len(self._palette) >= self._palette_limit:
                self.overflow += 1
                return
            idx = len(self._palette)
            self._by_key[key] = idx
            self._palette.append(style_dict)
        self._builder.add(start1, end1, idx)

    def finish(self):
        self.overflow += self._builder.overflow
        return [(s, e, self._palette[idx]) for s, e, idx in self._builder.finish()]


def _build_imported_sheet_styles(row_collector, col_collector, sheet_name, report):
    rows = row_collector.finish()
    cols = col_collector.finish()
    overflow = row_collector.overflow + col_collector.overflow
    payload = None
    if rows or cols:
        try:
            payload = styles_mod._compact_sheet_styles(rows, cols)
        except EngineError:
            # Binary search the largest kept prefix across combined (rows + cols) in O(log N).
            total = len(rows) + len(cols)
            lo, hi = 0, total - 1
            best = None
            best_kept = 0
            while lo <= hi:
                mid = (lo + hi) // 2
                # Keep proportional prefixes of cols and rows (prioritizing cols first, then rows).
                keep_cols = min(len(cols), mid)
                keep_rows = max(0, mid - keep_cols)
                try:
                    cand = styles_mod._compact_sheet_styles(rows[:keep_rows], cols[:keep_cols])
                except EngineError:
                    hi = mid - 1
                else:
                    best = cand
                    best_kept = keep_cols + keep_rows
                    lo = mid + 1
            payload = best
            overflow += total - best_kept
    if overflow:
        report.add(GEOMETRY_CATEGORY, "omitted", "sheet_styles_limit_exceeded", sheet=sheet_name, count=overflow)
    return payload


class XlsxSheetGeometryCollector:
    """Collects merges, sizes, defaults, hidden rows/cols, frozen panes, tab color, and row/col default styles for one XLSX sheet."""

    def __init__(self, sheet_name, colors, report, *, merge_budget=None, visibility="visible", styles=None):
        self.sheet_name = sheet_name
        self.colors = colors
        self.report = report
        self.styles = styles
        self.merge_budget = merge_budget if merge_budget is not None else MergeBudget()
        self.visibility = visibility
        self.tab_color_hex = None
        self.tab_color_resolved = True

        self.default_row_height = None
        self.default_col_width = None
        self._default_col_width_chars = None
        self._col_specs = []  # (min0, max0, width_float, is_custom)
        self._width_shares = {}
        self._plain_width_shares = {}
        self._row_heights = _RleSizeBuilder()
        self._hidden_rows = _RleHiddenBuilder()
        self._hidden_cols = _RleHiddenBuilder()
        self._row_styles = _RleStyleCollector()
        self._col_styles = _RleStyleCollector()
        self._frozen_rows = 0
        self._frozen_cols = 0
        self._frozen_clamped = False

        self._raw_merges = []
        self._seen_merge_refs = set()
        self._invalid_merges = 0
        self._overlap_merges = 0
        self._limit_merges = 0
        self._row_height_clamped = 0
        self._col_width_clamped = 0

    def sheet_format_pr(self, item):
        default_col = _parse_float(item.get("defaultColWidth"))
        if default_col is not None and default_col > 0:
            self._default_col_width_chars = default_col
            px, clamped = xlsx_width_to_px(default_col)
            self.default_col_width = px
            if clamped:
                self._col_width_clamped += 1
        if item.get("customHeight") in _TRUE:
            default_row = _parse_float(item.get("defaultRowHeight"))
            if default_row is not None and default_row > 0:
                px, clamped = xlsx_height_to_px(default_row)
                self.default_row_height = px
                if clamped:
                    self._row_height_clamped += 1

    def tab_color(self, item):
        """Process <sheetPr><tabColor>. Returns True if handled/resolved (or auto), False if explicit & unresolvable."""
        resolved = self.colors.resolve(item)
        if resolved is not None:
            self.tab_color_hex = resolved
            self.tab_color_resolved = True
            return True
        if self.colors.has_unresolvable_explicit_color(item):
            self.tab_color_resolved = False
            return False
        self.tab_color_resolved = True
        return True

    def pane(self, item):
        if item.get("state") not in ("frozen", "frozenSplit"):
            return
        x_raw = _parse_float(item.get("xSplit"))
        y_raw = _parse_float(item.get("ySplit"))
        cols = max(0, int(round(x_raw))) if x_raw is not None else 0
        rows = max(0, int(round(y_raw))) if y_raw is not None else 0
        if rows > MAX_FROZEN_ROWS_V10 or cols > MAX_FROZEN_COLS_V10:
            self._frozen_clamped = True
            rows = min(rows, MAX_FROZEN_ROWS_V10)
            cols = min(cols, MAX_FROZEN_COLS_V10)
        self._frozen_rows = rows
        self._frozen_cols = cols

    def col(self, item):
        try:
            first = int(item.get("min", ""))
            last = int(item.get("max", ""))
        except ValueError:
            return
        if first < 1 or last < first or first > MAX_COLS:
            return
        last = min(last, MAX_COLS)
        start0, end0 = first - 1, last - 1
        hidden = item.get("hidden") in _TRUE
        if hidden:
            self._hidden_cols.add(start0, end0)
        if "width" in item.attrib:
            width = _parse_float(item.get("width"))
            if width is not None:
                span = end0 - start0 + 1
                is_custom = item.get("customWidth") in _TRUE
                self._width_shares[width] = self._width_shares.get(width, 0) + span
                if not is_custom:
                    self._plain_width_shares[width] = self._plain_width_shares.get(width, 0) + span
                if width > 0:
                    self._col_specs.append((start0, end0, width, is_custom))
                elif width == 0 and not hidden:
                    self._col_specs.append((start0, end0, 0.0, is_custom))
        col_style_idx = item.get("style")
        if self.styles is not None and col_style_idx not in (None, "", "0"):
            st = self.styles.style(col_style_idx, sheet=self.sheet_name)
            if st:
                self._col_styles.add(first, last, st)

    def row(self, item):
        raw_r = item.get("r")
        if raw_r is None or not re.fullmatch(r"[0-9]{1,10}", raw_r):
            return
        r1 = int(raw_r)
        if r1 < 1 or r1 > MAX_ROWS:
            return
        r0 = r1 - 1
        hidden = item.get("hidden") in _TRUE
        if hidden:
            self._hidden_rows.add(r0, r0)
        if item.get("customHeight") in _TRUE:
            ht = _parse_float(item.get("ht"))
            if ht is not None:
                if ht <= 0:
                    if not hidden:
                        self._row_height_clamped += 1
                        self._row_heights.add(r0, r0, MIN_ROW_HEIGHT)
                else:
                    px, clamped = xlsx_height_to_px(ht)
                    if clamped:
                        self._row_height_clamped += 1
                    self._row_heights.add(r0, r0, px)
        if self.styles is not None and item.get("customFormat") in _TRUE:
            row_style_idx = item.get("s")
            if row_style_idx not in (None, "", "0"):
                st = self.styles.style(row_style_idx, sheet=self.sheet_name)
                if st:
                    self._row_styles.add(r1, r1, st)

    def merge_cell(self, item):
        ref = item.get("ref")
        if isinstance(ref, str):
            stripped = ref.strip()
            if stripped in self._seen_merge_refs:
                self._overlap_merges += 1
                return
        else:
            stripped = None
        parsed = _parse_merge_ref(ref)
        if parsed == "single":
            return
        if parsed is None:
            self._invalid_merges += 1
            return
        if stripped is not None and len(self._seen_merge_refs) < geometry.MAX_MERGES_PER_SHEET * 2:
            self._seen_merge_refs.add(stripped)
        cap = min(geometry.MAX_MERGES_PER_SHEET, self.merge_budget.remaining)
        if cap == 0:
            self._limit_merges += 1
            return
        if len(self._raw_merges) >= cap and self._limit_merges > 0:
            # Already compacted and full.
            self._limit_merges += 1
            return
        if len(self._raw_merges) >= cap * 2:
            accepted, ov, dropped = _filter_disjoint_merges(self._raw_merges, cap)
            self._overlap_merges += ov
            self._limit_merges += dropped
            self._raw_merges = [tuple(r) for r in accepted]
            if len(self._raw_merges) >= cap:
                self._limit_merges += 1
                return
        self._raw_merges.append(parsed)

    def finish(self):
        cap = min(geometry.MAX_MERGES_PER_SHEET, self.merge_budget.remaining)
        merges, ov, dropped = _filter_disjoint_merges(self._raw_merges, cap)
        self._overlap_merges += ov
        self._limit_merges += dropped
        self.merge_budget.consume(len(merges))

        # Resolve column widths against sheet default or modal non-custom width (falling back to all widths).
        default_chars = self._default_col_width_chars
        if default_chars is None:
            shares = self._plain_width_shares or self._width_shares
            if shares:
                default_chars = max(shares, key=shares.get)
        col_builder = _RleSizeBuilder()
        for start0, end0, width, is_custom in self._col_specs:
            if not is_custom and default_chars is not None and abs(width - default_chars) <= WIDTH_TOLERANCE:
                continue
            if width <= 0:
                self._col_width_clamped += 1
                col_builder.add(start0, end0, MIN_COL_WIDTH)
            else:
                px, clamped = xlsx_width_to_px(width)
                if clamped:
                    self._col_width_clamped += 1
                col_builder.add(start0, end0, px)

        row_ranges = self._row_heights.finish()
        col_ranges = col_builder.finish()
        hidden_rows = self._hidden_rows.finish()
        hidden_cols = self._hidden_cols.finish()
        merges, extra_m = _trim_merges_to_bytes(merges, geometry.MAX_MERGES_PAYLOAD_BYTES)
        self._limit_merges += extra_m
        self.merge_budget.used -= extra_m

        # Report degradations.
        if self._frozen_clamped:
            self.report.add(GEOMETRY_CATEGORY, "approximated", "frozen_panes_clamped", sheet=self.sheet_name)
        if self._row_height_clamped:
            self.report.add(GEOMETRY_CATEGORY, "approximated", "row_height_clamped",
                            sheet=self.sheet_name, count=self._row_height_clamped)
        if self._col_width_clamped:
            self.report.add(GEOMETRY_CATEGORY, "approximated", "column_width_clamped",
                            sheet=self.sheet_name, count=self._col_width_clamped)
        if self._invalid_merges:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "invalid_merge_range",
                            sheet=self.sheet_name, count=self._invalid_merges)
        if self._overlap_merges:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "overlapping_merge_range",
                            sheet=self.sheet_name, count=self._overlap_merges)
        if self._limit_merges:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "merges_limit_exceeded",
                            sheet=self.sheet_name, count=self._limit_merges)
        packed = _pack_geometry(
            merges=merges,
            visibility=self.visibility,
            tab_color=self.tab_color_hex,
            default_row_height=self.default_row_height,
            default_column_width=self.default_col_width,
            row_ranges=row_ranges,
            column_ranges=col_ranges,
            hidden_row_ranges=hidden_rows,
            hidden_column_ranges=hidden_cols,
            frozen_rows=self._frozen_rows,
            frozen_columns=self._frozen_cols,
        )
        trim_size, trim_hidden = _trim_presentation_to_bytes(packed)
        size_overflow = self._row_heights.overflow + col_builder.overflow + trim_size
        if size_overflow:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "size_ranges_limit_exceeded",
                            sheet=self.sheet_name, count=size_overflow)
        hidden_overflow = self._hidden_rows.overflow + self._hidden_cols.overflow + trim_hidden
        if hidden_overflow:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "hidden_ranges_limit_exceeded",
                            sheet=self.sheet_name, count=hidden_overflow)
        sheet_styles = _build_imported_sheet_styles(self._row_styles, self._col_styles, self.sheet_name, self.report)
        if sheet_styles is not None:
            packed["sheet_styles"] = sheet_styles
        return packed


def feed_xlsx_end(ancestors, item, ns, collector):
    """Feed one non-<sheetData> element end event to `collector` (shared by tree and streaming readers)."""
    depth = len(ancestors)
    tag = item.tag
    main = "{" + ns.main + "}"
    if not tag.startswith(main):
        return
    name = tag[len(main):]
    if depth == 1:
        if name == "sheetFormatPr":
            collector.sheet_format_pr(item)
        return
    if depth < 2 or not ancestors[1].startswith(main):
        return
    top = ancestors[1][len(main):]
    if depth == 2:
        if top == "cols" and name == "col":
            collector.col(item)
        elif top == "sheetPr" and name == "tabColor":
            collector.tab_color(item)
        elif top == "mergeCells" and name == "mergeCell":
            collector.merge_cell(item)
    elif depth == 3 and top == "sheetViews" and name == "pane":
        collector.pane(item)


def feed_xlsx_tree(root, ns, collector):
    """Walk a parsed XLSX <worksheet> tree and feed geometry elements to `collector` in document order."""
    main = "{" + ns.main + "}"
    sheet_data = main + "sheetData"
    row_tag = main + "row"
    for child in root:
        if child.tag == sheet_data:
            for row in child:
                if row.tag == row_tag:
                    collector.row(row)
            continue
        _walk_xlsx_end(child, [root.tag], ns, collector)


def _walk_xlsx_end(item, ancestors, ns, collector):
    ancestors.append(item.tag)
    for child in item:
        _walk_xlsx_end(child, ancestors, ns, collector)
    ancestors.pop()
    feed_xlsx_end(ancestors, item, ns, collector)


# ---------------------------------------------------------------------------
# ODS geometry collector (shared by tree & streaming readers)
# ---------------------------------------------------------------------------

class OdsSheetGeometryCollector:
    """Collects merges, sizes, defaults, hidden rows/cols, frozen panes, visibility, tab color, and row/col styles for one ODS sheet."""

    def __init__(self, sheet_name, layout, pane_info, report, *, merge_budget=None, visibility="visible", tab_color=None, cell_styles=None):
        self.sheet_name = sheet_name
        self.layout = layout
        self.report = report
        self.cell_styles = cell_styles
        self.merge_budget = merge_budget if merge_budget is not None else MergeBudget()
        self.visibility = visibility
        self.tab_color_hex = tab_color

        self._col_pos = 0
        self._col_runs = []  # (start0, end0, raw_width_str)
        self._col_width_shares = {}
        self._row_heights = _RleSizeBuilder()
        self._hidden_rows = _RleHiddenBuilder()
        self._hidden_cols = _RleHiddenBuilder()
        self._row_styles = _RleStyleCollector()
        self._col_styles = _RleStyleCollector()
        self._row_height_clamped = 0
        self._col_width_clamped = 0
        self._frozen_rows = 0
        self._frozen_cols = 0
        self._frozen_clamped = False
        if pane_info is not None and pane_info[0] == "frozen_panes":
            raw_r, raw_c = pane_info[1], pane_info[2]
            if raw_r > MAX_FROZEN_ROWS_V10 or raw_c > MAX_FROZEN_COLS_V10:
                self._frozen_clamped = True
                raw_r = min(raw_r, MAX_FROZEN_ROWS_V10)
                raw_c = min(raw_c, MAX_FROZEN_COLS_V10)
            self._frozen_rows, self._frozen_cols = max(0, raw_r), max(0, raw_c)

        self._raw_merges = []
        self._overlap_merges = 0
        self._limit_merges = 0

    def column(self, style_name, visibility, repeats, default_cell_style=None):
        if self._col_pos >= MAX_COLS or repeats <= 0:
            self._col_pos += max(0, repeats)
            return
        start0 = self._col_pos
        end0 = min(MAX_COLS - 1, start0 + repeats - 1)
        self._col_pos += repeats
        if visibility in ("collapse", "filter"):
            self._hidden_cols.add(start0, end0)
        width_str = self.layout.widths.get(style_name)
        if width_str is not None:
            span = end0 - start0 + 1
            self._col_width_shares[width_str] = self._col_width_shares.get(width_str, 0) + span
            self._col_runs.append((start0, end0, width_str))
        if self.cell_styles is not None and default_cell_style not in (None, "", "Default"):
            st = self.cell_styles.style(default_cell_style, sheet=self.sheet_name)
            if st:
                self._col_styles.add(start0 + 1, end0 + 1, st)

    def row(self, start_row1, repeats, style_name, visibility, default_cell_style=None):
        if start_row1 > MAX_ROWS or repeats <= 0:
            return
        start0 = start_row1 - 1
        end0 = min(MAX_ROWS - 1, start0 + repeats - 1)
        if visibility in ("collapse", "filter"):
            self._hidden_rows.add(start0, end0)
        height_str = self.layout.row_heights.get(style_name)
        if height_str is not None:
            px, clamped = ods_length_to_px(height_str, is_col=False)
            if px is not None:
                if clamped:
                    self._row_height_clamped += 1
                self._row_heights.add(start0, end0, px)
        if self.cell_styles is not None and default_cell_style not in (None, "", "Default"):
            st = self.cell_styles.style(default_cell_style, sheet=self.sheet_name)
            if st:
                self._row_styles.add(start0 + 1, end0 + 1, st)

    def merge(self, r1, c1, row_span, col_span):
        if row_span <= 1 and col_span <= 1:
            return
        if r1 < 1 or r1 > MAX_ROWS or c1 < 1 or c1 > MAX_COLS:
            return
        r2 = min(MAX_ROWS, r1 + row_span - 1)
        c2 = min(MAX_COLS, c1 + col_span - 1)
        if r1 == r2 and c1 == c2:
            return
        cap = min(geometry.MAX_MERGES_PER_SHEET, self.merge_budget.remaining)
        if len(self._raw_merges) >= cap * 2 and cap > 0:
            accepted, ov, dropped = _filter_disjoint_merges(self._raw_merges, cap)
            self._overlap_merges += ov
            self._limit_merges += dropped
            self._raw_merges = [tuple(r) for r in accepted]
        if cap == 0:
            self._limit_merges += 1
            return
        if len(self._raw_merges) >= cap and self._limit_merges > 0:
            self._limit_merges += 1
            return
        self._raw_merges.append((r1, c1, r2, c2))

    def merge_repeated(self, r1, c1, row_count, col_count, row_span, col_span):
        """Record a repeated spanning ODS cell in bounded time (O(min(cap, non_overlapping)))."""
        if row_span <= 1 and col_span <= 1:
            return
        if row_count <= 0 or col_count <= 0:
            return
        if row_count == 1 and col_count == 1:
            self.merge(r1, c1, row_span, col_span)
            return
        # Clamp repeat bounds to grid so off-grid repeats never spin.
        max_rc = min(row_count, max(0, MAX_ROWS - r1 + 1))
        max_cc = min(col_count, max(0, MAX_COLS - c1 + 1))
        if max_rc <= 0 or max_cc <= 0:
            return
        nr = (max_rc + row_span - 1) // row_span
        nc = (max_cc + col_span - 1) // col_span
        winners = nr * nc
        self._overlap_merges += (max_rc * max_cc) - winners
        cap = min(geometry.MAX_MERGES_PER_SHEET, self.merge_budget.remaining)
        if cap == 0 or (len(self._raw_merges) >= cap and self._limit_merges > 0):
            self._limit_merges += winners
            return
        emitted = 0
        for ro in range(0, max_rc, row_span):
            for co in range(0, max_cc, col_span):
                if len(self._raw_merges) >= cap and self._limit_merges > 0:
                    self._limit_merges += winners - emitted
                    return
                self.merge(r1 + ro, c1 + co, row_span, col_span)
                emitted += 1

    def finish(self):
        cap = min(geometry.MAX_MERGES_PER_SHEET, self.merge_budget.remaining)
        merges, ov, dropped = _filter_disjoint_merges(self._raw_merges, cap)
        self._overlap_merges += ov
        self._limit_merges += dropped
        merges, extra_m = _trim_merges_to_bytes(merges, geometry.MAX_MERGES_PAYLOAD_BYTES)
        self._limit_merges += extra_m
        self.merge_budget.consume(len(merges))

        # Modal column width: promote to default_column_width only when column declarations cover the
        # entire grid (MAX_COLS) and the modal width is non-stock; never mutate uncovered columns.
        default_col_width = None
        modal_width = max(self._col_width_shares, key=self._col_width_shares.get) if self._col_width_shares else None
        full_col_cover = self._col_pos >= MAX_COLS
        if modal_width is not None and full_col_cover and modal_width.strip().lower() not in _ODS_STOCK_COL_WIDTHS:
            modal_px, clamped = ods_length_to_px(modal_width, is_col=True)
            if modal_px is not None:
                default_col_width = modal_px
                if clamped:
                    self._col_width_clamped += 1
        modal_is_default = (
            modal_width is not None
            and (
                default_col_width is not None
                or modal_width.strip().lower() in _ODS_STOCK_COL_WIDTHS
                or full_col_cover
            )
        )
        col_builder = _RleSizeBuilder()
        for start0, end0, width_str in self._col_runs:
            if modal_is_default and width_str == modal_width:
                continue
            px, clamped = ods_length_to_px(width_str, is_col=True)
            if px is None:
                continue
            if default_col_width is not None and px == default_col_width:
                continue
            if clamped:
                self._col_width_clamped += 1
            col_builder.add(start0, end0, px)

        # Row heights: promote the modal height to default_row_height only when all MAX_ROWS rows are covered.
        row_ranges = self._row_heights.finish()
        default_row_height = None
        if row_ranges:
            covered_rows = sum(e - s + 1 for s, e, _ in row_ranges)
            if covered_rows >= MAX_ROWS:
                by_px = {}
                for s, e, px in row_ranges:
                    by_px[px] = by_px.get(px, 0) + (e - s + 1)
                default_row_height = max(by_px, key=by_px.get)
                row_ranges = [item for item in row_ranges if item[2] != default_row_height]

        col_ranges = col_builder.finish()
        hidden_rows = self._hidden_rows.finish()
        hidden_cols = self._hidden_cols.finish()

        if self._frozen_clamped:
            self.report.add(GEOMETRY_CATEGORY, "approximated", "frozen_panes_clamped", sheet=self.sheet_name)
        if self._row_height_clamped:
            self.report.add(GEOMETRY_CATEGORY, "approximated", "row_height_clamped",
                            sheet=self.sheet_name, count=self._row_height_clamped)
        if self._col_width_clamped:
            self.report.add(GEOMETRY_CATEGORY, "approximated", "column_width_clamped",
                            sheet=self.sheet_name, count=self._col_width_clamped)
        if self._overlap_merges:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "overlapping_merge_range",
                            sheet=self.sheet_name, count=self._overlap_merges)
        if self._limit_merges:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "merges_limit_exceeded",
                            sheet=self.sheet_name, count=self._limit_merges)
        packed = _pack_geometry(
            merges=merges,
            visibility=self.visibility,
            tab_color=self.tab_color_hex,
            default_row_height=default_row_height,
            default_column_width=default_col_width,
            row_ranges=row_ranges,
            column_ranges=col_ranges,
            hidden_row_ranges=hidden_rows,
            hidden_column_ranges=hidden_cols,
            frozen_rows=self._frozen_rows,
            frozen_columns=self._frozen_cols,
        )
        trim_size, trim_hidden = _trim_presentation_to_bytes(packed)
        size_overflow = self._row_heights.overflow + col_builder.overflow + trim_size
        if size_overflow:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "size_ranges_limit_exceeded",
                            sheet=self.sheet_name, count=size_overflow)
        hidden_overflow = self._hidden_rows.overflow + self._hidden_cols.overflow + trim_hidden
        if hidden_overflow:
            self.report.add(GEOMETRY_CATEGORY, "omitted", "hidden_ranges_limit_exceeded",
                            sheet=self.sheet_name, count=hidden_overflow)
        sheet_styles = _build_imported_sheet_styles(self._row_styles, self._col_styles, self.sheet_name, self.report)
        if sheet_styles is not None:
            packed["sheet_styles"] = sheet_styles
        return packed


def _pack_geometry(*, merges, visibility, tab_color, default_row_height, default_column_width,
                   row_ranges, column_ranges, hidden_row_ranges, hidden_column_ranges,
                   frozen_rows, frozen_columns):
    result = {}
    if merges:
        result["merges"] = merges
    if visibility == "hidden" or tab_color is not None:
        result["properties"] = {"visibility": visibility, "tab_color": tab_color}
    pres = {}
    if default_row_height is not None:
        pres["default_row_height"] = default_row_height
    if default_column_width is not None:
        pres["default_column_width"] = default_column_width
    if row_ranges:
        pres["row_ranges"] = row_ranges
    if column_ranges:
        pres["column_ranges"] = column_ranges
    if hidden_row_ranges:
        pres["hidden_row_ranges"] = hidden_row_ranges
    if hidden_column_ranges:
        pres["hidden_column_ranges"] = hidden_column_ranges
    if frozen_rows > 0:
        pres["frozen_rows"] = frozen_rows
    if frozen_columns > 0:
        pres["frozen_columns"] = frozen_columns
    if pres:
        result["presentation"] = pres
    return result


def _trim_merges_to_bytes(merges, byte_limit):
    """Trim tail merges if serialized merges payload would exceed `byte_limit`."""
    if not merges or len(encoded({"ranges": merges}).encode()) <= byte_limit:
        return merges, 0
    lo, hi = 0, len(merges)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(encoded({"ranges": merges[:mid]}).encode()) <= byte_limit:
            lo = mid
        else:
            hi = mid - 1
    return merges[:lo], len(merges) - lo


def _trim_presentation_to_bytes(packed):
    """Ensure packed['presentation'] fits inside its v10/v3 byte limit; returns (size_trimmed, hidden_trimmed)."""
    pres = packed.get("presentation")
    if not pres:
        return 0, 0
    limit = OBJECT_BYTES_V10 if metadata.presentation_needs_v10(pres) else OBJECT_BYTES_V3
    if len(encoded(pres).encode()) <= limit:
        return 0, 0
    size_trimmed = hidden_trimmed = 0
    keys = ("row_ranges", "column_ranges", "hidden_row_ranges", "hidden_column_ranges")
    while len(encoded(pres).encode()) > limit:
        candidates = [(len(pres[k]), k) for k in keys if k in pres and pres[k]]
        if not candidates:
            break
        _, key = max(candidates)
        cur = pres[key]
        drop = max(1, len(cur) // 4)
        pres[key] = cur[:-drop]
        if not pres[key]:
            del pres[key]
        if key.startswith("hidden_"):
            hidden_trimmed += drop
        else:
            size_trimmed += drop
    if not pres:
        packed.pop("presentation", None)
    return size_trimmed, hidden_trimmed


def _effective_frozen(pres):
    """Return (frozen_rows, frozen_columns), honoring legacy v3 freeze_top_row / freeze_first_column."""
    if not pres:
        return 0, 0
    fr = pres["frozen_rows"] if "frozen_rows" in pres else (1 if pres.get("freeze_top_row") else 0)
    fc = pres["frozen_columns"] if "frozen_columns" in pres else (1 if pres.get("freeze_first_column") else 0)
    return int(fr or 0), int(fc or 0)


# ---------------------------------------------------------------------------
# Native DB read / validate / apply
# ---------------------------------------------------------------------------

def read_sheet_geometry(db, sheet_id):
    """Read sheet geometry, styles and data validations in a constant number of queries."""
    ver_row = db.execute("SELECT format_version FROM dh_meta").fetchone()
    if ver_row is None or ver_row[0] < 3:
        return {}
    result = {}
    if ver_row[0] >= geometry.FORMAT_VERSION:
        merges = geometry.sheet_merges(db, sheet_id)
        if merges:
            result["merges"] = [list(r) for r in merges]
        prop_row = db.execute(
            "SELECT payload FROM dh_objects WHERE namespace=? AND sheet_id=? AND id=?",
            (geometry.SHEET_PROPS_NAMESPACE, sheet_id, geometry.SHEET_PROPS_ID),
        ).fetchone()
        if prop_row is not None:
            props = json.loads(prop_row[0])
            if props.get("visibility") == "hidden" or props.get("tab_color") is not None:
                result["properties"] = {
                    "visibility": props.get("visibility", "visible"),
                    "tab_color": props.get("tab_color"),
                }
    row = db.execute(
        "SELECT payload FROM dh_objects WHERE namespace='presentation' AND sheet_id=? AND id='view'",
        (sheet_id,),
    ).fetchone()
    if row is not None:
        pres = json.loads(row[0])
        if isinstance(pres, dict) and pres:
            result["presentation"] = pres
    if ver_row[0] >= styles_mod.FORMAT_VERSION:
        ss = styles_mod.load_sheet_styles(db, sheet_id)
        if ss is not None:
            result["sheet_styles"] = ss
    if ver_row[0] >= 16:
        from . import conditional_formats as cf
        items = cf.rules(db,sheet_id)
        if items:
            result["conditional_formats"] = items
    if ver_row[0] >= 15:
        from .validations import sheet_rules
        rules = sheet_rules(db, sheet_id)
        if rules:
            result["data_validations"] = rules
    return result


def validate_import_geometry(raw):
    """Validate optional inline geometry dict on a workbook_import sheet."""
    if raw is None:
        return {}
    require(isinstance(raw, dict), "INVALID_ARGUMENT", "Sheet geometry must be an object")
    unknown = set(raw) - {"merges", "properties", "presentation", "sheet_styles", "sheet_tables", "auto_filter", "data_validations", "conditional_formats", "fixed_arrays"}
    require(not unknown, "INVALID_ARGUMENT", f"Unsupported sheet geometry field(s): {', '.join(sorted(unknown))}")
    cleaned = {}
    if "conditional_formats" in raw:
        from . import conditional_formats as cf
        cleaned["conditional_formats"] = cf.validate({"rules":raw["conditional_formats"]})
    if "data_validations" in raw:
        from .validations import validate_sheet_payload
        rules = validate_sheet_payload({"rules": raw["data_validations"]}, code="INVALID_ARGUMENT", status=400)["rules"]
        if rules:
            cleaned["data_validations"] = rules
    if "merges" in raw and raw["merges"] is not None:
        require(isinstance(raw["merges"], list), "INVALID_ARGUMENT", "Sheet merges must be an array")
        if raw["merges"]:
            try:
                cleaned["merges"] = geometry.validate_merges({"ranges": raw["merges"]})["ranges"]
            except EngineError as error:
                if error.body.get("code") == "INVALID_FORMAT":
                    raise EngineError("INVALID_ARGUMENT", error.body["message"], 400) from error
                raise
    if "fixed_arrays" in raw:
        from .fixed_arrays import import_bounds
        cleaned["fixed_arrays"] = import_bounds(raw["fixed_arrays"], cleaned.get("merges", []))
    if "properties" in raw and raw["properties"] is not None:
        raw_props = raw["properties"]
        require(isinstance(raw_props, dict), "INVALID_ARGUMENT", "Sheet properties must be an object")
        bad_keys = set(raw_props) - {"visibility", "tab_color"}
        require(not bad_keys, "INVALID_ARGUMENT", f"Unsupported sheet properties field(s): {', '.join(sorted(bad_keys))}")
        vis = raw_props.get("visibility", "visible")
        require(vis in geometry.VISIBILITIES, "INVALID_ARGUMENT", "Sheet visibility must be 'visible' or 'hidden'")
        color = geometry.normalize_tab_color(raw_props.get("tab_color"))
        props = geometry.validate_sheet_properties({"visibility": vis, "tab_color": color})
        if props["visibility"] == "hidden" or props["tab_color"] is not None:
            cleaned["properties"] = props
    if "presentation" in raw and raw["presentation"] is not None:
        require(isinstance(raw["presentation"], dict), "INVALID_ARGUMENT", "Sheet presentation must be an object")
        if raw["presentation"]:
            cleaned["presentation"] = metadata.validate(
                "presentation", "view", raw["presentation"], format_version=geometry.FORMAT_VERSION
            )
    if "sheet_styles" in raw and raw["sheet_styles"] is not None:
        require(isinstance(raw["sheet_styles"], dict), "INVALID_ARGUMENT", "Sheet styles must be an object")
        if raw["sheet_styles"]:
            try:
                cleaned["sheet_styles"] = styles_mod.validate_sheet_styles(raw["sheet_styles"])
            except EngineError as error:
                if error.body.get("code") == "INVALID_FORMAT":
                    raise EngineError("INVALID_ARGUMENT", error.body["message"], 400) from error
                raise
    if "sheet_tables" in raw and raw["sheet_tables"] is not None:
        from .xlsx_tables import validate_import_sheet_tables
        tables = validate_import_sheet_tables(raw["sheet_tables"])
        if tables:
            cleaned["sheet_tables"] = tables
    if "auto_filter" in raw and raw["auto_filter"] is not None:
        from .xlsx_tables import validate_import_auto_filter
        af = validate_import_auto_filter(raw["auto_filter"])
        if af is not None:
            cleaned["auto_filter"] = af
    return cleaned


def apply_sheet_geometries(workbook, identities, geometries):
    """Persist imported sheet geometries and sheet_styles to dh_objects inside workbook's open transaction."""
    if not geometries or not any(geometries):
        return
    needs_v12 = False
    needs_v11 = False
    needs_v10 = False
    needs_v3 = False
    added_merges = 0
    for geom in geometries:
        if not geom:
            continue
        if geom.get("sheet_styles"):
            needs_v11 = True
            if styles_mod.sheet_styles_needs_v12(geom["sheet_styles"]):
                needs_v12 = True
        if geom.get("merges"):
            needs_v10 = True
            added_merges += len(geom["merges"])
        if geom.get("properties"):
            needs_v10 = True
        pres = geom.get("presentation")
        if pres:
            if metadata.presentation_needs_v10(pres):
                needs_v10 = True
            else:
                needs_v3 = True

    if needs_v12:
        workbook.ensure_v12()
    elif needs_v11:
        workbook.ensure_v11()
    elif needs_v10:
        workbook.ensure_v10()
    elif needs_v3:
        workbook.ensure_metadata()

    if added_merges:
        total = geometry.workbook_merge_count(workbook.db) + added_merges
        require(
            total <= geometry.MAX_MERGES_PER_WORKBOOK,
            "LIMIT",
            f"Workbook cannot exceed {geometry.MAX_MERGES_PER_WORKBOOK:,} merged ranges",
        )

    for sheet_id, geom in zip(identities, geometries):
        if not geom:
            continue
        if geom.get("fixed_arrays"):
            from . import fixed_arrays
            fixed_arrays.store(workbook, sheet_id, geom["fixed_arrays"])
        if geom.get("merges"):
            payload = encoded({"ranges": geom["merges"]})
            require(
                len(payload.encode()) <= geometry.MAX_MERGES_PAYLOAD_BYTES,
                "LIMIT",
                "Sheet merges metadata exceeds 512 KiB",
            )
            workbook.db.execute(
                "INSERT INTO dh_objects(namespace,id,sheet_id,payload) VALUES(?,?,?,?) "
                "ON CONFLICT(namespace,sheet_id,id) DO UPDATE SET payload=excluded.payload",
                (geometry.MERGE_NAMESPACE, geometry.MERGE_ID, sheet_id, payload),
            )
        if geom.get("properties"):
            payload = encoded(geom["properties"])
            workbook.db.execute(
                "INSERT INTO dh_objects(namespace,id,sheet_id,payload) VALUES(?,?,?,?) "
                "ON CONFLICT(namespace,sheet_id,id) DO UPDATE SET payload=excluded.payload",
                (geometry.SHEET_PROPS_NAMESPACE, geometry.SHEET_PROPS_ID, sheet_id, payload),
            )
        if geom.get("presentation"):
            pres = geom["presentation"]
            payload = encoded(pres)
            limit = OBJECT_BYTES_V10 if metadata.presentation_needs_v10(pres) else OBJECT_BYTES_V3
            require(
                len(payload.encode()) <= limit,
                "LIMIT",
                f"Presentation metadata exceeds {limit // 1024} KiB",
            )
            workbook.db.execute(
                "INSERT INTO dh_objects(namespace,id,sheet_id,payload) VALUES('presentation','view',?,?) "
                "ON CONFLICT(namespace,sheet_id,id) DO UPDATE SET payload=excluded.payload",
                (sheet_id, payload),
            )
        if geom.get("sheet_styles"):
            ss = styles_mod.validate_sheet_styles(geom["sheet_styles"])
            payload = encoded(ss)
            workbook.db.execute(
                "INSERT INTO dh_objects(namespace,id,sheet_id,payload) VALUES(?,?,?,?) "
                "ON CONFLICT(namespace,sheet_id,id) DO UPDATE SET payload=excluded.payload",
                (styles_mod.SHEET_STYLES_NAMESPACE, styles_mod.SHEET_STYLES_ID, sheet_id, payload),
            )
    # Enforce R8 last-visible-sheet invariant after applying all imported visibilities.
    geometry.validate_visible_sheets(workbook.db, code="LAST_VISIBLE_SHEET", status=400)
    # Enforce workbook-wide dh_objects bounds.
    geometry.check_objects_budget(workbook.db)


# ---------------------------------------------------------------------------
# XLSX export helpers (shared by bounded & streaming writers)
# ---------------------------------------------------------------------------

def _normalized_size_intervals(pres, axis):
    return metadata.compress_size_intervals(metadata.size_intervals(pres, axis))


def _normalized_hidden_intervals(pres, axis):
    return metadata.compress_hidden_intervals(metadata.hidden_intervals(pres, axis))


def xlsx_col_entries(pres, sheet_styles=None):
    """Merge column_ranges + hidden_column_ranges + sheet_styles column_ranges into sorted disjoint
    (c1, c2, width_px_or_None, is_custom_width, hidden_bool, col_style_or_None) (1-based)."""
    sizes = _normalized_size_intervals(pres, "col") if pres else []
    hiddens = _normalized_hidden_intervals(pres, "col") if pres else []
    c_styles = []
    if sheet_styles and sheet_styles.get("column_ranges"):
        palette = sheet_styles["styles"]
        c_styles = [(s - 1, e - 1, palette[i]) for s, e, i in sheet_styles["column_ranges"]]
    if not sizes and not hiddens and not c_styles:
        return []
    points = set()
    for s, e, _ in sizes:
        points.add(s)
        points.add(e + 1)
    for s, e in hiddens:
        points.add(s)
        points.add(e + 1)
    for s, e, _ in c_styles:
        points.add(s)
        points.add(e + 1)
    cuts = sorted(points)
    size_starts = [s for s, _, _ in sizes]
    hid_starts = [s for s, _ in hiddens]
    st_starts = [s for s, _, _ in c_styles]
    default_col_px = pres.get("default_column_width") if pres else None
    entries = []
    for i in range(len(cuts) - 1):
        seg_s, seg_e = cuts[i], cuts[i + 1] - 1
        px = None
        si = bisect.bisect_right(size_starts, seg_s) - 1
        if si >= 0 and sizes[si][0] <= seg_s <= sizes[si][1]:
            px = sizes[si][2]
        hid = False
        hi = bisect.bisect_right(hid_starts, seg_s) - 1
        if hi >= 0 and hiddens[hi][0] <= seg_s <= hiddens[hi][1]:
            hid = True
        col_st = None
        ci = bisect.bisect_right(st_starts, seg_s) - 1
        if ci >= 0 and c_styles[ci][0] <= seg_s <= c_styles[ci][1]:
            col_st = c_styles[ci][2]
        if px is None and not hid and col_st is None:
            continue
        if px is None:
            px_for_width = default_col_px if default_col_px is not None else None
            entries.append((seg_s + 1, seg_e + 1, px_for_width, False, hid, col_st))
        else:
            entries.append((seg_s + 1, seg_e + 1, px, True, hid, col_st))
    return entries


def xlsx_sheet_prefix_elements(geom, *, style_table=None):
    """Return ordered list of ElementTree children preceding <sheetData> in an XLSX <worksheet>."""
    if not geom:
        return []
    elements = []
    props = geom.get("properties") or {}
    tab_color = props.get("tab_color")
    if tab_color:
        sheet_pr = ET.Element("sheetPr")
        ET.SubElement(sheet_pr, "tabColor", rgb="FF" + tab_color[1:].upper())
        elements.append(sheet_pr)

    pres = geom.get("presentation") or {}
    fr, fc = _effective_frozen(pres)
    if fr > 0 or fc > 0:
        views = ET.Element("sheetViews")
        view = ET.SubElement(views, "sheetView", workbookViewId="0")
        pane_attrs = {"topLeftCell": address(fr + 1, fc + 1), "state": "frozen"}
        if fc > 0:
            pane_attrs["xSplit"] = str(fc)
        if fr > 0:
            pane_attrs["ySplit"] = str(fr)
        pane_attrs["activePane"] = "bottomRight" if (fr > 0 and fc > 0) else ("bottomLeft" if fr > 0 else "topRight")
        ET.SubElement(view, "pane", **pane_attrs)
        elements.append(views)

    def_row = pres.get("default_row_height")
    def_col = pres.get("default_column_width")
    if def_row is not None or def_col is not None:
        fmt_attrs = {}
        if def_col is not None:
            fmt_attrs["defaultColWidth"] = f"{px_to_xlsx_width(def_col):g}"
        if def_row is not None:
            fmt_attrs["defaultRowHeight"] = f"{px_to_xlsx_height(def_row):g}"
            fmt_attrs["customHeight"] = "1"
        else:
            fmt_attrs["defaultRowHeight"] = "15"
        elements.append(ET.Element("sheetFormatPr", **fmt_attrs))

    cols = xlsx_col_entries(pres, geom.get("sheet_styles"))
    if cols:
        cols_elem = ET.Element("cols")
        for c1, c2, px, is_custom, hidden, col_st in cols:
            attrs = {"min": str(c1), "max": str(c2)}
            if px is not None:
                attrs["width"] = f"{px_to_xlsx_width(px):g}"
            else:
                attrs["width"] = f"{px_to_xlsx_width(110):g}"
            if is_custom:
                attrs["customWidth"] = "1"
            if hidden:
                attrs["hidden"] = "1"
            if col_st is not None and style_table is not None:
                attrs["style"] = str(style_table.index(col_st))
            ET.SubElement(cols_elem, "col", **attrs)
        elements.append(cols_elem)
    return elements


def xlsx_sheet_prefix_xml(geom, *, style_table=None):
    """Serialize XLSX prefix elements before <sheetData> as XML text."""
    return "".join(ET.tostring(el, encoding="unicode") for el in xlsx_sheet_prefix_elements(geom, style_table=style_table))


def xlsx_iter_row_meta(pres, sheet_styles=None):
    """Yield (row1, height_px_or_None, hidden_bool, row_style_or_None) in ascending 1-based row order."""
    sizes = _normalized_size_intervals(pres, "row") if pres else []
    hiddens = _normalized_hidden_intervals(pres, "row") if pres else []
    r_styles = []
    if sheet_styles and sheet_styles.get("row_ranges"):
        palette = sheet_styles["styles"]
        r_styles = [(s - 1, e - 1, palette[i]) for s, e, i in sheet_styles["row_ranges"]]
    if not sizes and not hiddens and not r_styles:
        return
    si = hi = ri = 0
    cur_s = sizes[0][0] if sizes else None
    cur_h = hiddens[0][0] if hiddens else None
    cur_r = r_styles[0][0] if r_styles else None
    while cur_s is not None or cur_h is not None or cur_r is not None:
        cands = [v for v in (cur_s, cur_h, cur_r) if v is not None]
        row0 = min(cands)
        px = None
        hidden = False
        row_st = None
        if cur_s == row0:
            px = sizes[si][2]
            cur_s = cur_s + 1 if cur_s < sizes[si][1] else None
            if cur_s is None:
                si += 1
                cur_s = sizes[si][0] if si < len(sizes) else None
        if cur_h == row0:
            hidden = True
            cur_h = cur_h + 1 if cur_h < hiddens[hi][1] else None
            if cur_h is None:
                hi += 1
                cur_h = hiddens[hi][0] if hi < len(hiddens) else None
        if cur_r == row0:
            row_st = r_styles[ri][2]
            cur_r = cur_r + 1 if cur_r < r_styles[ri][1] else None
            if cur_r is None:
                ri += 1
                cur_r = r_styles[ri][0] if ri < len(r_styles) else None
        yield row0 + 1, px, hidden, row_st


def xlsx_row_attrs(row1, height_px, hidden, row_style=None, *, style_table=None):
    """Return XML attributes dict for an XLSX <row> element."""
    attrs = {"r": str(row1)}
    if height_px is not None:
        attrs["ht"] = f"{px_to_xlsx_height(height_px):g}"
        attrs["customHeight"] = "1"
    if hidden:
        attrs["hidden"] = "1"
    if row_style is not None and style_table is not None:
        attrs["s"] = str(style_table.index(row_style))
        attrs["customFormat"] = "1"
    return attrs


def xlsx_row_open_tag(row1, height_px, hidden, row_style=None, *, style_table=None, empty=False):
    attrs = xlsx_row_attrs(row1, height_px, hidden, row_style, style_table=style_table)
    parts = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    return f"<row {parts} />" if empty else f"<row {parts}>"


def xlsx_merge_cells_element(merges):
    """Return <mergeCells> element or None if no merges."""
    if not merges:
        return None
    elem = ET.Element("mergeCells", count=str(len(merges)))
    for r1, c1, r2, c2 in merges:
        ET.SubElement(elem, "mergeCell", ref=f"{address(r1, c1)}:{address(r2, c2)}")
    return elem


def xlsx_emit_merge_cells(emit, merges):
    """Stream <mergeCells> markup through `emit(text)` without building a giant ElementTree."""
    if not merges:
        return
    emit(f'<mergeCells count="{len(merges)}">')
    for r1, c1, r2, c2 in merges:
        emit(f'<mergeCell ref="{address(r1, c1)}:{address(r2, c2)}" />')
    emit("</mergeCells>")


# ---------------------------------------------------------------------------
# ODS export helpers (shared by bounded & streaming writers)
# ---------------------------------------------------------------------------

def ods_settings_element(names, geometries):
    """Build ODF settings.xml for frozen panes, or None if no sheet has frozen panes."""
    from .ods import O, q
    from .ods_features import CONFIG
    frozen_entries = []
    for name, geom in zip(names, geometries):
        pres = (geom or {}).get("presentation") or {}
        fr, fc = _effective_frozen(pres)
        if fr > 0 or fc > 0:
            frozen_entries.append((name, fr, fc))
    if not frozen_entries:
        return None
    root = ET.Element(q(O, "document-settings"), {q(O, "version"): "1.3"})
    settings = ET.SubElement(root, q(O, "settings"))
    view_set = ET.SubElement(settings, q(CONFIG, "config-item-set"), {q(CONFIG, "name"): "ooo:view-settings"})
    views = ET.SubElement(view_set, q(CONFIG, "config-item-map-indexed"), {q(CONFIG, "name"): "Views"})
    view_entry = ET.SubElement(views, q(CONFIG, "config-item-map-entry"))
    tables = ET.SubElement(view_entry, q(CONFIG, "config-item-map-named"), {q(CONFIG, "name"): "Tables"})
    for name, fr, fc in frozen_entries:
        entry = ET.SubElement(tables, q(CONFIG, "config-item-map-entry"), {q(CONFIG, "name"): name})
        items = [
            ("HorizontalSplitMode", "short", "2" if fc > 0 else "0"),
            ("VerticalSplitMode", "short", "2" if fr > 0 else "0"),
            ("HorizontalSplitPosition", "int", str(fc)),
            ("VerticalSplitPosition", "int", str(fr)),
            ("PositionRight", "int", str(fc)),
            ("PositionBottom", "int", str(fr)),
        ]
        for key, typ, val in items:
            el = ET.SubElement(entry, q(CONFIG, "config-item"), {q(CONFIG, "name"): key, q(CONFIG, "type"): typ})
            el.text = val
    return root


class OdsLayoutStyles:
    """Emits ODS table, table-column, and table-row automatic styles into <office:automatic-styles>."""

    def __init__(self, automatic):
        from .ods import T, Y, q
        self.automatic = automatic
        self.q = q
        self.T = T
        self.Y = Y
        self._table_styles = {}
        self._col_styles = {}
        self._row_styles = {}

    def table_style(self, visibility, tab_color):
        if visibility != "hidden" and tab_color is None:
            return None
        key = (visibility, tab_color)
        if key in self._table_styles:
            return self._table_styles[key]
        name = f"ta{len(self._table_styles) + 1}"
        self._table_styles[key] = name
        st = ET.SubElement(self.automatic, self.q(self.Y, "style"), {
            self.q(self.Y, "name"): name,
            self.q(self.Y, "family"): "table",
        })
        props = {self.q(self.T, "display"): "false" if visibility == "hidden" else "true"}
        if tab_color is not None:
            props[self.q(self.T, "tab-color")] = tab_color
        ET.SubElement(st, self.q(self.Y, "table-properties"), props)
        return name

    def col_style(self, px):
        if px in self._col_styles:
            return self._col_styles[px]
        name = f"co{len(self._col_styles) + 1}"
        self._col_styles[px] = name
        st = ET.SubElement(self.automatic, self.q(self.Y, "style"), {
            self.q(self.Y, "name"): name,
            self.q(self.Y, "family"): "table-column",
        })
        ET.SubElement(st, self.q(self.Y, "table-column-properties"), {
            self.q(self.Y, "column-width"): px_to_ods_cm(px),
        })
        return name

    def row_style(self, px):
        if px in self._row_styles:
            return self._row_styles[px]
        name = f"ro{len(self._row_styles) + 1}"
        self._row_styles[px] = name
        st = ET.SubElement(self.automatic, self.q(self.Y, "style"), {
            self.q(self.Y, "name"): name,
            self.q(self.Y, "family"): "table-row",
        })
        ET.SubElement(st, self.q(self.Y, "table-row-properties"), {
            self.q(self.Y, "row-height"): px_to_ods_cm(px),
            self.q(self.Y, "use-optimal-row-height"): "false",
        })
        return name


def ods_column_elements(layout_styles, pres, *, sheet_styles=None, cell_styles=None, report=None):
    """Build ordered <table:table-column> elements covering custom widths, default width, hidden columns, and default styles."""
    from .ods import T, q
    def_col = pres.get("default_column_width") if pres else None
    sizes = _normalized_size_intervals(pres, "col") if pres else []
    hiddens = _normalized_hidden_intervals(pres, "col") if pres else []
    c_styles = []
    if sheet_styles and sheet_styles.get("column_ranges"):
        palette = sheet_styles["styles"]
        c_styles = [(s - 1, e - 1, palette[i]) for s, e, i in sheet_styles["column_ranges"]]
    if def_col is None and not sizes and not hiddens and not c_styles:
        return []
    max_col0 = MAX_COLS - 1 if def_col is not None else max(
        [e for _, e, _ in sizes] + [e for _, e in hiddens] + [e for _, e, _ in c_styles]
    )
    points = {0, max_col0 + 1}
    for s, e, _ in sizes:
        points.add(s)
        points.add(e + 1)
    for s, e in hiddens:
        points.add(s)
        points.add(e + 1)
    for s, e, _ in c_styles:
        points.add(s)
        points.add(e + 1)
    cuts = sorted(p for p in points if p <= max_col0 + 1)
    size_starts = [s for s, _, _ in sizes]
    hid_starts = [s for s, _ in hiddens]
    st_starts = [s for s, _, _ in c_styles]
    elements = []
    for i in range(len(cuts) - 1):
        seg_s, seg_e = cuts[i], cuts[i + 1] - 1
        span = seg_e - seg_s + 1
        px = def_col
        si = bisect.bisect_right(size_starts, seg_s) - 1
        if si >= 0 and sizes[si][0] <= seg_s <= sizes[si][1]:
            px = sizes[si][2]
        hid = False
        hi = bisect.bisect_right(hid_starts, seg_s) - 1
        if hi >= 0 and hiddens[hi][0] <= seg_s <= hiddens[hi][1]:
            hid = True
        col_st = None
        ci = bisect.bisect_right(st_starts, seg_s) - 1
        if ci >= 0 and c_styles[ci][0] <= seg_s <= c_styles[ci][1]:
            col_st = c_styles[ci][2]
        attrs = {}
        if px is not None:
            attrs[q(T, "style-name")] = layout_styles.col_style(px)
        if hid:
            attrs[q(T, "visibility")] = "collapse"
        if col_st is not None and cell_styles is not None:
            attrs[q(T, "default-cell-style-name")] = cell_styles.name(col_st, report=report)
        if span > 1:
            attrs[q(T, "number-columns-repeated")] = str(span)
        elements.append(ET.Element(q(T, "table-column"), attrs))
    return elements


def ods_row_meta_segments(pres, sheet_styles=None):
    """Build sorted disjoint 1-based row segments (r1, r2, height_px_or_None, hidden_bool, row_style_or_None) for ODS row emission."""
    def_row = pres.get("default_row_height") if pres else None
    sizes = _normalized_size_intervals(pres, "row") if pres else []
    hiddens = _normalized_hidden_intervals(pres, "row") if pres else []
    r_styles = []
    if sheet_styles and sheet_styles.get("row_ranges"):
        palette = sheet_styles["styles"]
        r_styles = [(s - 1, e - 1, palette[i]) for s, e, i in sheet_styles["row_ranges"]]
    if def_row is None and not sizes and not hiddens and not r_styles:
        return []
    max_row0 = MAX_ROWS - 1 if def_row is not None else max(
        [e for _, e, _ in sizes] + [e for _, e in hiddens] + [e for _, e, _ in r_styles]
    )
    points = {0, max_row0 + 1}
    for s, e, _ in sizes:
        points.add(s)
        points.add(e + 1)
    for s, e in hiddens:
        points.add(s)
        points.add(e + 1)
    for s, e, _ in r_styles:
        points.add(s)
        points.add(e + 1)
    cuts = sorted(p for p in points if p <= max_row0 + 1)
    size_starts = [s for s, _, _ in sizes]
    hid_starts = [s for s, _ in hiddens]
    st_starts = [s for s, _, _ in r_styles]
    segments = []
    for i in range(len(cuts) - 1):
        seg_s, seg_e = cuts[i], cuts[i + 1] - 1
        px = def_row
        si = bisect.bisect_right(size_starts, seg_s) - 1
        if si >= 0 and sizes[si][0] <= seg_s <= sizes[si][1]:
            px = sizes[si][2]
        hid = False
        hi = bisect.bisect_right(hid_starts, seg_s) - 1
        if hi >= 0 and hiddens[hi][0] <= seg_s <= hiddens[hi][1]:
            hid = True
        row_st = None
        ri = bisect.bisect_right(st_starts, seg_s) - 1
        if ri >= 0 and r_styles[ri][0] <= seg_s <= r_styles[ri][1]:
            row_st = r_styles[ri][2]
        if px is None and not hid and row_st is None:
            continue
        segments.append((seg_s + 1, seg_e + 1, px, hid, row_st))
    return segments


class OdsMergeTracker:
    """Tracks per-row merge anchors and covered spans for O(M) streaming ODS table emission."""

    def __init__(self, merges):
        # merges: sorted disjoint 1-based [r1, c1, r2, c2]
        self.merges = list(merges or ())
        self._idx = 0
        self._active = []  # merges with r1 <= current_row <= r2

    def has_pending(self):
        return bool(self._active) or self._idx < len(self.merges)

    def next_row(self, after_row):
        """Smallest row > after_row touched by any merge (anchor or covered), or None."""
        cand = None
        if self._active:
            # Every active merge with r2 > after_row touches after_row + 1.
            if any(m[2] > after_row for m in self._active):
                return after_row + 1
        if self._idx < len(self.merges):
            cand = self.merges[self._idx][0]
            if cand <= after_row:
                return after_row + 1
        return cand

    def row_events(self, row):
        """Return (anchors_by_col, covered_intervals) for `row`.

        anchors_by_col: {c1: (row_span, col_span)}
        covered_intervals: sorted disjoint list of (c_start, c_end) covered cells on `row`
        """
        self._active = [m for m in self._active if m[2] >= row]
        while self._idx < len(self.merges) and self.merges[self._idx][0] <= row:
            m = self.merges[self._idx]
            self._idx += 1
            if m[2] >= row:
                self._active.append(m)
        if not self._active:
            return {}, []
        anchors = {}
        covered = []
        for r1, c1, r2, c2 in self._active:
            if row == r1:
                anchors[c1] = (r2 - r1 + 1, c2 - c1 + 1)
                if c2 > c1:
                    covered.append((c1 + 1, c2))
            else:
                covered.append((c1, c2))
        covered.sort()
        return anchors, covered


class OdsRowMetaHelper:
    """Lookup and gap-splitting helper over ods_row_meta_segments(pres, sheet_styles)."""

    def __init__(self, pres, sheet_styles=None):
        self.segments = ods_row_meta_segments(pres, sheet_styles)
        self._starts = [s[0] for s in self.segments]
        self._max_row = self.segments[-1][1] if self.segments else 0

    @property
    def max_row(self):
        return self._max_row

    def at(self, row):
        """Return (height_px_or_None, hidden_bool, row_style_or_None) for 1-based `row`."""
        if not self.segments:
            return None, False, None
        idx = bisect.bisect_right(self._starts, row) - 1
        if idx >= 0:
            r1, r2, px, hid, st = self.segments[idx]
            if r1 <= row <= r2:
                return px, hid, st
        return None, False, None

    def gap_runs(self, start_row, end_row, *, include_plain=True):
        """Yield (count, height_px_or_None, hidden_bool, row_style_or_None) covering [start_row..end_row] inclusive."""
        if end_row < start_row:
            return
        if not self.segments:
            if include_plain:
                yield (end_row - start_row + 1, None, False, None)
            return
        cur = start_row
        idx = max(0, bisect.bisect_right(self._starts, start_row) - 1)
        n = len(self.segments)
        while cur <= end_row:
            while idx < n and self.segments[idx][1] < cur:
                idx += 1
            if idx >= n or self.segments[idx][0] > end_row:
                if include_plain:
                    yield (end_row - cur + 1, None, False, None)
                break
            r1, r2, px, hid, st = self.segments[idx]
            if r1 > cur:
                if include_plain:
                    yield (r1 - cur, None, False, None)
                cur = r1
            seg_end = min(r2, end_row)
            yield (seg_end - cur + 1, px, hid, st)
            cur = seg_end + 1
            if seg_end == r2:
                idx += 1


def ods_row_attrs(layout_styles, height_px, hidden, repeat_count=1, *, row_style=None, cell_styles=None, report=None):
    """Build XML attributes dict for a <table:table-row>."""
    from .ods import T, q
    attrs = {}
    if height_px is not None:
        attrs[q(T, "style-name")] = layout_styles.row_style(height_px)
    if hidden:
        attrs[q(T, "visibility")] = "collapse"
    if row_style is not None and cell_styles is not None:
        attrs[q(T, "default-cell-style-name")] = cell_styles.name(row_style, report=report)
    if repeat_count > 1:
        attrs[q(T, "number-rows-repeated")] = str(repeat_count)
    return attrs


def ods_covered_elements(cs, ce, row_placed):
    """Emit <table:covered-table-cell> element(s) for [cs..ce], preserving any chart frames anchored inside."""
    from .ods import T, q
    tag = q(T, "covered-table-cell")
    frame_cols = sorted(c for c in row_placed if cs <= c <= ce) if row_placed else []
    if not frame_cols:
        attrs = {q(T, "number-columns-repeated"): str(ce - cs + 1)} if ce > cs else {}
        return [ET.Element(tag, attrs)]
    elements = []
    cur = cs
    for col in frame_cols:
        if col > cur:
            span = col - cur
            attrs = {q(T, "number-columns-repeated"): str(span)} if span > 1 else {}
            elements.append(ET.Element(tag, attrs))
        el = ET.Element(tag)
        el.extend(row_placed[col])
        elements.append(el)
        cur = col + 1
    if cur <= ce:
        span = ce - cur + 1
        attrs = {q(T, "number-columns-repeated"): str(span)} if span > 1 else {}
        elements.append(ET.Element(tag, attrs))
    return elements

