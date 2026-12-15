# SPDX-License-Identifier: GPL-3.0-only
"""Coordinate helpers, reference value objects, and formula reference transforms."""

from dataclasses import dataclass
import re

from .errors import ERROR_LITERAL, FormulaError, Unmaintainable

MAX_ROWS, MAX_COLS = 1_048_576, 16_384
ADDRESS = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]*)\Z")
COL_ADDRESS = re.compile(r"(\$?)([A-Za-z]{1,3})\Z")
ROW_ADDRESS = re.compile(r"(\$?)([1-9][0-9]*)\Z")
QUOTED_TOKEN = re.compile(r''' "(?:[^"]|"")*" | '(?:[^']|'')*' ''', re.VERBOSE)


@dataclass(frozen=True)
class RefArea:
    """A single rectangular reference area on one sheet (1-based inclusive coordinates)."""
    sheet: str
    r1: int
    c1: int
    r2: int
    c2: int

    def as_tuple(self) -> tuple[str, int, int, int, int]:
        return (self.sheet, self.r1, self.c1, self.r2, self.c2)


@dataclass(frozen=True)
class MultiAreaRef:
    """A union of one or more RefArea rectangles."""
    areas: tuple[RefArea, ...]


@dataclass(frozen=True)
class Ref3D:
    """A 3D sheet-span reference across workbook display order."""
    sheet_first: str
    sheet_last: str
    r1: int
    c1: int
    r2: int
    c2: int


@dataclass(frozen=True)
class ReferenceValue:
    """Reference-valued expression result: one or more (sheet_id, r1, c1, r2, c2) areas."""
    areas: tuple[tuple[str, int, int, int, int], ...]

    @property
    def is_single_cell(self) -> bool:
        if len(self.areas) != 1:
            return False
        _, r1, c1, r2, c2 = self.areas[0]
        return r1 == r2 and c1 == c2

    @property
    def is_single_area(self) -> bool:
        return len(self.areas) == 1

    @property
    def scope(self) -> tuple[str, int, int, int, int]:
        if len(self.areas) != 1:
            raise FormulaError("#VALUE!", "Expected a single contiguous reference")
        return self.areas[0]


def column_name(col):
    out = ""
    while col:
        col, digit = divmod(col - 1, 26)
        out = chr(65 + digit) + out
    return out


def column_number(letters):
    col = 0
    for char in letters.upper():
        col = col * 26 + ord(char) - 64
    if not 1 <= col <= MAX_COLS:
        raise FormulaError("#REF!", "Address exceeds the supported grid")
    return col


def address(row, col):
    return f"{column_name(col)}{row}"


def coordinates(source):
    match = ADDRESS.fullmatch(source)
    if not match:
        raise FormulaError("#REF!", "Expected an A1 address")
    col = 0
    for char in match[2].upper():
        col = col * 26 + ord(char) - 64
    if len(match[4]) > len(str(MAX_ROWS)):
        raise FormulaError("#REF!", "Address exceeds the supported grid")
    row = int(match[4])
    if row > MAX_ROWS or col > MAX_COLS:
        raise FormulaError("#REF!", "Address exceeds the supported grid")
    return row, col


def is_cell_address(text):
    match = ADDRESS.fullmatch(text)
    if not match or len(match[4]) > len(str(MAX_ROWS)):
        return False
    col = 0
    for char in match[2].upper():
        col = col * 26 + ord(char) - 64
    return 1 <= int(match[4]) <= MAX_ROWS and 1 <= col <= MAX_COLS


def is_valid_col(text):
    match = COL_ADDRESS.fullmatch(text)
    if not match:
        return False
    col = 0
    for char in match[2].upper():
        col = col * 26 + ord(char) - 64
    return 1 <= col <= MAX_COLS


def is_valid_row(text):
    match = ROW_ADDRESS.fullmatch(text)
    if not match or len(match[2]) > len(str(MAX_ROWS)):
        return False
    return 1 <= int(match[2]) <= MAX_ROWS


def split_sheet_prefix(source):
    """Split optional sheet prefix from ref body -> (sheet_first, sheet_last, body).

    Handles quoted and unquoted single sheets and 3D sheet spans (Sheet1:Sheet3! or 'Sheet 1:Sheet 3'!).
    """
    if "!" not in source:
        return None, None, source
    prefix, body = source.rsplit("!", 1)
    if prefix.startswith("'") and prefix.endswith("'"):
        unquoted = prefix[1:-1].replace("''", "'")
        if ":" in unquoted and "[" not in unquoted:
            first, last = unquoted.split(":", 1)
            return first, last, body
        return unquoted, None, body
    if ":" in prefix:
        first, last = prefix.split(":", 1)
        return first, last, body
    return prefix, None, body


def split_ref(source):
    if "!" in source:
        sheet, source = source.rsplit("!", 1)
        if sheet.startswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
    else:
        sheet = None
    return sheet, *coordinates(source)


def parse_ref_endpoint(source):
    """Parse a cell, column, or row ref endpoint -> (sheet_first, sheet_last, kind, row, col)."""
    sheet_first, sheet_last, body = split_sheet_prefix(source)
    if ADDRESS.fullmatch(body):
        row, col = coordinates(body)
        return sheet_first, sheet_last, "cell", row, col
    col_match = COL_ADDRESS.fullmatch(body)
    if col_match:
        return sheet_first, sheet_last, "column", None, column_number(col_match[2])
    row_match = ROW_ADDRESS.fullmatch(body)
    if row_match:
        if len(row_match[2]) > len(str(MAX_ROWS)):
            raise FormulaError("#REF!", "Address exceeds the supported grid")
        row = int(row_match[2])
        if not 1 <= row <= MAX_ROWS:
            raise FormulaError("#REF!", "Address exceeds the supported grid")
        return sheet_first, sheet_last, "row", row, None
    raise FormulaError("#REF!", "Expected an A1, column, or row reference")


def has_sheet_reference(source):
    """Ignore error literals and quotes, retaining a quoted sheet's separator.

    Structural edits use it for formulas no transform can read: one on a sheet
    the edit does not touch can refer to that sheet only through a `!`, so a
    False result leaves it unmarked. An incomplete quoted token stays
    conservative, so an unclassified ! counts. Intentionally not scanner-based:
    `=Other!#REF!` must stay True.
    """
    pos = 1
    while pos < len(source):
        if source[pos] == "!":
            return True
        if source[pos] == "#" and (token := ERROR_LITERAL.match(source, pos)):
            pos = token.end()
        elif source[pos] in ("\"", "'"):
            token = QUOTED_TOKEN.match(source, pos)
            if not token:
                return "!" in source[pos:]
            pos = token.end()
        else:
            pos += 1
    return False


def _fold(name):
    # SQLite NOCASE is ASCII-only, unlike str.casefold().
    return name.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))


def adjust_interval(first, last, start, count, delete, maximum=None):
    """Retarget an interval after inserting or deleting count members at start.

    Contracts around deleted members and expands for insertions inside it;
    return None when wholly deleted or moved off the grid. Preserve the
    order of first and last.
    """
    end = start + count - 1
    low, high = sorted((first, last))
    if delete:
        if start <= low and high <= end:
            return None
        low = low if low < start else max(low, end + 1) - count
        high = high - count if high > end else min(high, start - 1)
    else:
        low += count if low >= start else 0
        high += count if high >= start else 0
    if not (1 <= low <= high <= (MAX_ROWS if maximum is None else maximum)):
        return None
    return (low, high) if first <= last else (high, low)


DYNAMIC_REF_FUNCTIONS = frozenset({
    "INDEX",
    "OFFSET",
    "INDIRECT",
    "CHOOSE",
    "IF",
    "IFS",
    "SWITCH",
    "IFERROR",
    "IFNA",
    "XLOOKUP",
    "LET",
})


def _is_dynamic_range_endpoint(node):
    return node[0] == "call" and node[1] in DYNAMIC_REF_FUNCTIONS


def _strict_parse(source):
    """Return (parser, tree) for the strict transforms, or None when only the scanner reads it right.

    Strict transforms handle simple single-sheet A1 cell references and ranges.
    Whole-row/column ranges, 3D or external references, dynamic reference-returning
    range endpoints, unions, intersections, arrays, bare names, call_expr, omitted
    args, and @/# operators fall back to the lenient scanner, which preserves
    verbatim text and handles 3D/whole-axis clamping rules.
    """
    from .parser import Parser

    try:
        parser = Parser(source[1:], track_spans=True)
        tree = parser.parse()
    except FormulaError:
        return None
    pending = [tree]
    while pending:
        node = pending.pop()
        kind = node[0]
        if kind == "call":
            pending.extend(node[2])
        elif kind == "binary":
            pending.extend(node[2:])
        elif kind == "range":
            first, last = node[2], node[3]
            if (
                (_is_dynamic_range_endpoint(first) and (last[0] == "ref" or _is_dynamic_range_endpoint(last)))
                or (_is_dynamic_range_endpoint(last) and (first[0] == "ref" or _is_dynamic_range_endpoint(first)))
            ):
                return None
            pending.extend(node[2:])
        elif kind == "unary":
            if node[1] in ("@", "#"):
                return None
            pending.append(node[2])
        elif kind == "ref":
            if "!" in node[1]:
                prefix, cell = node[1].rsplit("!", 1)
                if any(char in prefix for char in ":["):
                    return None
            else:
                cell = node[1]
            if not ADDRESS.fullmatch(cell):
                return None
        elif kind not in ("literal", "error"):
            return None
    return parser, tree


def translate(source, rows, cols, *, reject_out_of_grid=False):
    """Copy/fill offsets affect relative components; string literals are untouched."""
    if not source.startswith("="):
        return source
    if _strict_parse(source) is None:
        return _scanned_translate(source, rows, cols, reject_out_of_grid)
    from .parser import TOKEN

    out, pos = ["="], 1
    while pos < len(source):
        if source[pos:].isspace():
            out.append(source[pos:])
            break
        match = TOKEN.match(source, pos)
        if not match:
            # Unreachable after a successful parse; never corrupt the source.
            raise FormulaError("#VALUE!", "Cannot translate unsupported formula syntax")
        token = match.group(0)
        if match.lastgroup == "ref":
            ref = match["ref"]
            prefix, cell = ref.rsplit("!", 1) if "!" in ref else (None, ref)
            parts = ADDRESS.fullmatch(cell)
            row, col = coordinates(cell)
            row += 0 if parts[3] else rows
            col += 0 if parts[1] else cols
            if not (1 <= row <= MAX_ROWS and 1 <= col <= MAX_COLS):
                if reject_out_of_grid:
                    raise FormulaError("#REF!", "Reference would move outside the grid")
                new = "#REF!"
            else:
                new = f"{parts[1]}{column_name(col)}{parts[3]}{row}"
                if prefix:
                    new = prefix + "!" + new
            token = token[:len(token) - len(ref)] + new
        out.append(token)
        pos = match.end()
    return "".join(out)


def rename_sheet_references(source, old_name, new_name, *, target_id=None, new_id=None):
    """Retarget qualified names; copies can also retarget explicit self UUIDs."""
    if (parsed := _strict_parse(source)) is None:
        return _scanned_rename(source, old_name, new_name, target_id, new_id)
    parser, pending = parsed[0], [parsed[1]]
    fold = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
    edits = []
    while pending:
        node = pending.pop()
        if node[0] == "call":
            pending.extend(node[2])
        elif node[0] in ("binary", "range"):
            pending.extend(node[2:])
        elif node[0] == "unary":
            pending.append(node[2])
        elif node[0] == "ref":
            name, _, _ = split_ref(node[1])
            replacement_name = None
            if name is not None:
                if name == target_id:
                    replacement_name = new_id  # Rename preserves identity; copy creates one.
                elif name.translate(fold) == old_name.translate(fold):
                    replacement_name = new_name
            if replacement_name is not None:
                _, cell = node[1].rsplit("!", 1)
                begin, end = parser.spans[id(node)]
                edits.append((begin + 1, end + 1, "'" + replacement_name.replace("'", "''") + "'!" + cell))
    out, pos = [], 0
    for begin, end, replacement in sorted(edits):
        out.extend((source[pos:begin], replacement))
        pos = end
    out.append(source[pos:])
    return "".join(out)


def delete_sheet_references(source, local_sheet, target_sheet, *, target_id=None):
    """Make deleted-sheet references permanent errors, including inherited ranges."""
    if (parsed := _strict_parse(source)) is None:
        return _scanned_delete(source, _sheet_matcher(local_sheet, target_sheet, target_id))
    parser, pending = parsed[0], [parsed[1]]
    fold = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

    def targets(name):
        return (
            target_id is not None and name == target_id
            or (local_sheet if name is None else name).translate(fold) == target_sheet.translate(fold)
        )

    edits = []
    while pending:
        node = pending.pop()
        if node[0] == "call":
            pending.extend(node[2])
        elif node[0] == "binary":
            pending.extend(node[2:])
        elif node[0] == "unary":
            pending.append(node[2])
        elif node[0] in ("ref", "range"):
            if node[0] == "range":
                first, last = node[2:]
                if first[0] != "ref" or last[0] != "ref":
                    raise FormulaError("#REF!", "Range endpoints must be cell references")
                name, _, _ = split_ref(first[1])
                last_name, _, _ = split_ref(last[1])
                if last_name is None:
                    last_name = name
                if targets(name) != targets(last_name):
                    raise FormulaError("#REF!", "Cannot transform a range spanning different sheets")
            else:
                name, _, _ = split_ref(node[1])
            if targets(name):
                begin, end = parser.spans[id(node)]
                edits.append((begin + 1, end + 1, "#REF!"))
    out, pos = [], 0
    for begin, end, replacement in sorted(edits):
        out.extend((source[pos:begin], replacement))
        pos = end
    out.append(source[pos:])
    return "".join(out), len(edits)


def transform_structure(
    source, local_sheet, target_sheet, axis, start, count, delete=False, *, target_id=None, sheet_order=None
):
    """Retarget A1 references after a whole-row/column edit; preserve token spelling.

    Absolute markers control copying, not structural edits. A range contracts
    around deleted members and expands for insertions inside its endpoints.
    Return the source and number of newly broken reference expressions.
    sheet_order contains (id, name) pairs in display order, or plain names
    when IDs are unavailable. Without it only the ends of a 3D span match.
    """
    if (parsed := _strict_parse(source)) is None:
        matcher = _sheet_matcher(local_sheet, target_sheet, target_id, sheet_order)
        return _scanned_structure(source, matcher, axis, start, count, delete)
    parser, pending = parsed[0], [parsed[1]]  # Use the same range semantics as the calculator.
    fold = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

    def targets(name):
        if target_id is not None and name == target_id:
            return True  # The calculator also accepts an exact sheet UUID.
        return (local_sheet if name is None else name).translate(fold) == target_sheet.translate(fold)

    def coordinate(ref):
        name, row, col = split_ref(ref)
        return name, row if axis == "row" else col

    maximum = MAX_ROWS if axis == "row" else MAX_COLS

    def interval(first, last):
        return adjust_interval(first, last, start, count, delete, maximum)

    def render(ref, value):
        prefix, cell = ref.rsplit("!", 1) if "!" in ref else (None, ref)
        parts = ADDRESS.fullmatch(cell)
        row, col = coordinates(cell)
        if axis == "row":
            row = value
        else:
            col = value
        result = f"{parts[1]}{column_name(col)}{parts[3]}{row}"
        return prefix + "!" + result if prefix is not None else result

    edits, broken = [], 0
    while pending:
        node = pending.pop()
        if node[0] == "call":
            pending.extend(reversed(node[2]))
            continue
        if node[0] == "binary":
            pending.extend((node[3], node[2]))
            continue
        if node[0] == "unary":
            pending.append(node[2])
            continue
        if node[0] not in ("ref", "range"):
            continue
        first = last = node
        if node[0] == "range":
            first, last = node[2:]
            if first[0] != "ref" or last[0] != "ref":
                raise FormulaError("#REF!", "Range endpoints must be cell references")
        name, value = coordinate(first[1])
        last_name, last_value = coordinate(last[1])
        if last is not first and last_name is None:
            last_name = name  # Sheet!A1:A3 inherits the first endpoint's sheet.
        if last is not first and targets(name) != targets(last_name):
            raise FormulaError("#REF!", "Cannot transform a range spanning different sheets")
        if targets(name):
            values = interval(value, last_value)
            if values is None:
                begin, finish = parser.spans[id(node)]
                edits.append((begin + 1, finish + 1, "#REF!"))
                broken += 1
            else:
                endpoints = (
                    ((first, value, values[0]),)
                    if last is first
                    else ((first, value, values[0]), (last, last_value, values[1]))
                )
                for endpoint, old, new in endpoints:
                    if old != new:
                        begin, finish = parser.spans[id(endpoint)]
                        edits.append((begin + 1, finish + 1, render(endpoint[1], new)))
    out, pos = [], 0
    for begin, end, replacement in sorted(edits):
        out.extend((source[pos:begin], replacement))
        pos = end
    out.append(source[pos:])
    return "".join(out), broken


def move_references(source, local_sheet, target_sheet, rectangle, rows, cols, *, target_id=None, sheet_order=None,
                    absolute_only=False, fixed_only=False):
    """Same-sheet cut: referenced targets follow the moved rectangle, even $ refs.

    Discontiguous partial range moves cannot be represented in the scalar tier.
    Moved formulas keep their original external targets, unlike Copy/Fill.
    A moved conditional rule rebases relative components separately. In that
    case only shift absolute components of references inside the cut box.
    A caller-relative name (fixed_only) instead keeps each varying reference
    intact, including a range with even one varying component.
    """
    edits = []
    if (parsed := _strict_parse(source)) is None:
        matcher = _sheet_matcher(local_sheet, target_sheet, target_id, sheet_order)
        return _scanned_move(source, matcher, rectangle, rows, cols, absolute_only=absolute_only,
                             fixed_only=fixed_only)
    parser, pending = parsed[0], [parsed[1]]
    fold = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
    r1, c1, r2, c2 = rectangle

    def targets(name):
        return (
            target_id is not None and name == target_id
            or (local_sheet if name is None else name).translate(fold) == target_sheet.translate(fold)
        )

    def render(ref):
        prefix, cell = ref.rsplit("!", 1) if "!" in ref else (None, ref)
        parts = ADDRESS.fullmatch(cell)
        row, col = coordinates(cell)
        if not absolute_only or parts[1]:
            col += cols
        if not absolute_only or parts[3]:
            row += rows
        result = f"{parts[1]}{column_name(col)}{parts[3]}{row}"
        return prefix + "!" + result if prefix is not None else result

    while pending:
        node = pending.pop()
        if node[0] == "call":
            pending.extend(node[2])
            continue
        if node[0] == "binary":
            pending.extend(node[2:])
            continue
        if node[0] == "unary":
            pending.append(node[2])
            continue
        if node[0] not in ("ref", "range"):
            continue
        first = last = node
        if node[0] == "range":
            first, last = node[2:]
            if first[0] != "ref" or last[0] != "ref":
                raise FormulaError("#REF!", "Move requires cell reference range endpoints")
        name, row, col = split_ref(first[1])
        last_name, end_row, end_col = split_ref(last[1])
        if last is not first and last_name is None:
            last_name = name
        if targets(name) != targets(last_name):
            raise FormulaError("#REF!", "Cannot move a range spanning different sheets")
        if not targets(name):
            continue
        if fixed_only and any(end[1].rsplit("!", 1)[-1].count("$") != 2 for end in (first, last)):
            continue
        if absolute_only and not any("$" in end[1].rsplit("!", 1)[-1] for end in (first, last)):
            # The rule's anchor translation handles the entire relative
            # range, even if the cut box intersects just part of it.
            continue
        low_row, high_row = sorted((row, end_row))
        low_col, high_col = sorted((col, end_col))
        if high_row < r1 or low_row > r2 or high_col < c1 or low_col > c2:
            continue
        if not (r1 <= low_row <= high_row <= r2 and c1 <= low_col <= high_col <= c2):
            raise FormulaError("#REF!", "Cut partially intersects a formula range; move its entire referenced range or use Copy")
        for endpoint in (first,) if last is first else (first, last):
            begin, end = parser.spans[id(endpoint)]
            edits.append((begin + 1, end + 1, render(endpoint[1])))
    out, pos = [], 0
    for begin, end, replacement in sorted(edits):
        out.extend((source[pos:begin], replacement))
        pos = end
    out.append(source[pos:])
    return "".join(out)


# Fallbacks for formulas the strict parser rejects (unknown functions, whole
# rows/columns, 3D and external references). They apply the strict rules to
# the references formula_refs.scan finds and keep all other text verbatim.

def _scanned(source):
    from ..formula_refs import scan
    items = scan(source)
    if items is None:
        raise Unmaintainable()
    return items


def _rewrite(source, change):
    from ..formula_refs import rewrite
    return rewrite(source, change)


def _endpoints(item):
    """[(ref, sheet, sheet_last, external)], resolving a second endpoint's inherited prefix."""
    from ..formula_refs import RefRange
    if not isinstance(item, RefRange):
        return [(item, item.sheet, item.sheet_last, item.external)]
    first, last = item.first, item.last
    resolved = [(first, first.sheet, first.sheet_last, first.external)]
    if last.prefix_start == last.start:  # Sheet1!A1:B2 inherits Sheet1 (and a 3D span or workbook)
        resolved.append((last, first.sheet, first.sheet_last, first.external))
    else:
        resolved.append((last, last.sheet, last.sheet_last, last.external))
    return resolved


def _sheet_matcher(local_sheet, target_sheet, target_id=None, sheet_order=None):
    """Return matches(sheet, sheet_last): does a reference with this prefix point at the target sheet?"""
    target = _fold(target_sheet)

    def position(name):
        # Match the evaluator's first exact UUID or ASCII-folded sheet name.
        # Ordinary single-sheet references need no position lookups.
        folded = _fold(name)
        for index, entry in enumerate(sheet_order or ()):
            sid, label = (None, entry) if isinstance(entry, str) else entry
            if sid == name or _fold(label) == folded:
                return index
        return None

    def named(name):
        return target_id is not None and name == target_id or _fold(name) == target

    def matches(sheet, sheet_last=None):
        if sheet is None:
            return _fold(local_sheet) == target
        if sheet_last is None:
            return named(sheet)
        if named(sheet) or named(sheet_last):
            return True
        low, high, edited = position(sheet), position(sheet_last), position(target_sheet)
        return None not in (low, high, edited) and min(low, high) <= edited <= max(low, high)

    matches.named = named
    return matches


def _body(ref, row, col):
    column = "" if ref.kind == "row" else ("$" if ref.abs_col else "") + column_name(col)
    number = "" if ref.kind == "column" else ("$" if ref.abs_row else "") + str(row)
    return column + number


def _item_text(source, endpoints, bodies=None, prefixes=None):
    """Rebuild an item's text, replacing the given endpoint bodies/prefixes by index."""
    bodies, prefixes = bodies or {}, prefixes or {}
    out = []
    for index, (ref, *_ignored) in enumerate(endpoints):
        if index:
            out.append(source[endpoints[0][0].end:ref.prefix_start])
        out.append(prefixes.get(index, source[ref.prefix_start:ref.start]))
        out.append(bodies.get(index, source[ref.start:ref.end]))
    return "".join(out)


def _target_endpoints(item, matches, action):
    """Endpoints of a non-external item on the target sheet, or None; a split range is refused."""
    endpoints = _endpoints(item)
    if any(external for *_ignored, external in endpoints):
        return None
    hits = {matches(sheet, sheet_last) for _ref, sheet, sheet_last, _external in endpoints}
    if len(hits) > 1:
        raise FormulaError("#REF!", f"Cannot {action} a range spanning different sheets")
    return endpoints if hits.pop() else None


def _scanned_translate(source, rows, cols, reject_out_of_grid):
    _scanned(source)

    def change(item):
        # Copy/fill shifts relative parts of external references too; only their prefix stays verbatim.
        endpoints = _endpoints(item)
        bodies = {}
        for index, (ref, *_ignored) in enumerate(endpoints):
            row = ref.row if ref.row is None or ref.abs_row else ref.row + rows
            col = ref.col if ref.col is None or ref.abs_col else ref.col + cols
            if (row is not None and not 1 <= row <= MAX_ROWS) or (col is not None and not 1 <= col <= MAX_COLS):
                if reject_out_of_grid:
                    raise FormulaError("#REF!", "Reference would move outside the grid")
                return "#REF!"
            if (row, col) != (ref.row, ref.col):
                bodies[index] = _body(ref, row, col)
        return _item_text(source, endpoints, bodies) if bodies else None

    return _rewrite(source, change)


def _scanned_structure(source, matches, axis, start, count, delete):
    _scanned(source)
    field, maximum = ("row", MAX_ROWS) if axis == "row" else ("col", MAX_COLS)
    broken = 0

    def change(item):
        nonlocal broken
        endpoints = _target_endpoints(item, matches, "transform")
        if endpoints is None:
            return None
        refs = [ref for ref, *_ignored in endpoints]
        old = [getattr(ref, field) for ref in refs]
        if old[0] is None:
            return None  # a whole column under a row edit, or a whole row under a column edit
        if refs[0].kind != "cell" and not delete:
            # A range already spanning the whole axis (A:XFD, 1:1048576) stays; otherwise an insert
            # pushing its far end past the grid edge clamps it there instead of breaking it.
            shifted = [value + count if value >= start else value for value in old]
            if sorted(old) == [1, maximum]:
                shifted = old
            new = None if min(shifted) > maximum else [min(value, maximum) for value in shifted]
        else:
            new = adjust_interval(old[0], old[-1], start, count, delete, maximum)
        if (new is None or any(before != after for before, after in zip(old, new))) and any(
            sheet_last is not None for _ref, _sheet, sheet_last, _external in endpoints
        ):
            # One rectangle stands for every sheet of the span, and only the edited sheet's cells moved:
            # no rewrite keeps pointing at the same cells on all of them.
            raise Unmaintainable("A structural edit on one sheet of a 3D reference cannot be followed")
        if new is None:
            broken += 1
            return "#REF!"
        bodies = {}
        for index, (ref, before, after) in enumerate(zip(refs, old, new)):
            if before != after:
                bodies[index] = _body(ref, after if field == "row" else ref.row, after if field == "col" else ref.col)
        return _item_text(source, endpoints, bodies) if bodies else None

    return _rewrite(source, change), broken


def _scanned_move(source, matches, rectangle, rows, cols, *, absolute_only=False, fixed_only=False):
    _scanned(source)
    r1, c1, r2, c2 = rectangle

    def change(item):
        endpoints = _target_endpoints(item, matches, "move")
        if endpoints is None:
            return None
        refs = [ref for ref, *_ignored in endpoints]
        if fixed_only and any((ref.row is not None and not ref.abs_row)
                              or (ref.col is not None and not ref.abs_col) for ref in refs):
            return None
        if absolute_only and not any(ref.abs_row or ref.abs_col for ref in refs):
            return None
        low_row, high_row = (1, MAX_ROWS) if refs[0].row is None else sorted((refs[0].row, refs[-1].row))
        low_col, high_col = (1, MAX_COLS) if refs[0].col is None else sorted((refs[0].col, refs[-1].col))
        if high_row < r1 or low_row > r2 or high_col < c1 or low_col > c2:
            return None
        if any(sheet_last is not None for _ref, _sheet, sheet_last, _external in endpoints):
            raise FormulaError("#REF!", "Cut intersects a 3D reference; a move cannot retarget one sheet of it")
        if source[:refs[0].prefix_start].rstrip().endswith(":") or source[refs[-1].end:].lstrip().startswith(":"):
            # One end of a range the scanner cannot pair, such as A1:Sheet2!B:B: its extent is unknown.
            raise FormulaError("#REF!", "Cut intersects a range whose extent cannot be followed; use Copy")
        if not (r1 <= low_row <= high_row <= r2 and c1 <= low_col <= high_col <= c2):
            raise FormulaError("#REF!", "Cut partially intersects a formula range; move its entire referenced range or use Copy")
        bodies = {}
        for index, ref in enumerate(refs):
            row, col = ref.row, ref.col
            if row is not None and (not absolute_only or ref.abs_row):
                row += rows
            if col is not None and (not absolute_only or ref.abs_col):
                col += cols
            if (row is not None and not 1 <= row <= MAX_ROWS) or (col is not None and not 1 <= col <= MAX_COLS):
                raise FormulaError("#REF!", "Move would place a reference outside the grid")
            if ref.kind == "column" and rows or ref.kind == "row" and cols:
                raise FormulaError("#REF!", "Move would place a reference outside the grid")
            bodies[index] = _body(ref, row, col)
        return _item_text(source, endpoints, bodies)

    return _rewrite(source, change)


def _scanned_rename(source, old_name, new_name, target_id, new_id):
    _scanned(source)

    def renamed(name):
        if name == target_id:
            return new_id  # Rename preserves identity; copy creates one.
        return new_name if _fold(name) == _fold(old_name) else None

    def quoted(name):
        return name.replace("'", "''")

    def change(item):
        endpoints = _endpoints(item)
        if any(external for *_ignored, external in endpoints):
            return None
        prefixes = {}
        for index, (ref, *_ignored) in enumerate(endpoints):
            if ref.sheet is None or ref.prefix_start == ref.start:
                continue  # unqualified, or inheriting the first endpoint's prefix
            first = renamed(ref.sheet)
            last = None if ref.sheet_last is None else renamed(ref.sheet_last)
            if first is None and last is None:
                continue
            name = quoted(ref.sheet if first is None else first)
            if ref.sheet_last is not None:
                name += ":" + quoted(ref.sheet_last if last is None else last)
            prefixes[index] = "'" + name + "'!"
        return _item_text(source, endpoints, prefixes=prefixes) if prefixes else None

    return _rewrite(source, change)


def _scanned_delete(source, matches):
    _scanned(source)
    broken = 0

    def deleted(sheet, sheet_last):
        # Removing an inner sheet leaves a 3D span valid; removing an end breaks it. Known limitation:
        # Excel shrinks the span to the neighbouring sheet instead, which needs the display order.
        if sheet_last is None:
            return matches(sheet)
        return matches.named(sheet) or matches.named(sheet_last)

    def change(item):
        nonlocal broken
        endpoints = _endpoints(item)
        if any(external for *_ignored, external in endpoints):
            return None
        hits = {deleted(sheet, sheet_last) for _ref, sheet, sheet_last, _external in endpoints}
        if len(hits) > 1:
            raise FormulaError("#REF!", "Cannot transform a range spanning different sheets")
        if not hits.pop():
            return None
        broken += 1
        return "#REF!"

    return _rewrite(source, change), broken
