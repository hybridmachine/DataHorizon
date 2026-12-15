# SPDX-License-Identifier: GPL-3.0-only
"""Workbook- and sheet-scoped defined names (ranges, constants, and formula expressions).

Native format v6 stores workbook-scoped single-rectangle names in ``dh_relational(kind='name')``.
Native format v13 extends the same catalog table (zero DDL) with optional sheet scoping
(``scope_sheet_id``), formula/constant expressions (``kind='expression'``, ``formula``),
relative-reference origins (``base_sheet_id``/``base_row``/``base_col``), ``hidden``, ``comment``,
Excel-compatible identifiers up to 255 chars, and a raised cap of 1,024 names per workbook.
"""
import re
import uuid

from . import relational
from .engine import EngineError, boolean, encoded, integer, require, valid_uuid
from .formula import (
    ADDRESS,
    MAX_COLS,
    MAX_ROWS,
    FormulaError,
    Unmaintainable,
    adjust_interval,
    column_name,
    delete_sheet_references,
    has_sheet_reference,
    move_references,
    rename_sheet_references,
    split_ref,
    transform_structure,
)
from .functions import FUNCTIONS
from .hooks import invoke, supports_event

MAX_NAMES_V6 = 256
MAX_NAMES = 1_024
MAX_FORMULA_BYTES = 8_192
MAX_COMMENT_CHARS = 1_024

IDENTIFIER_V6 = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
IDENTIFIER_V13 = re.compile(r"[A-Za-z_\\][A-Za-z0-9_.\\]{0,254}\Z")
IDENTIFIER = IDENTIFIER_V6

FIELDS = {"id", "name", "sheet_id", "row1", "col1", "row2", "col2"}
V13_EXTRA_FIELDS = {"kind", "scope_sheet_id", "formula", "base_sheet_id", "base_row", "base_col", "hidden", "comment"}
ALL_FIELDS = FIELDS | V13_EXTRA_FIELDS
SPAN = ("row1", "col1", "row2", "col2")

# R1C1-notation cell, row and column references; rejected for new or renamed names only, so stored names still open.
R1C1 = re.compile(r"(?:[Rr][0-9]+[Cc][0-9]+|[RrCc][0-9]+)\Z")


def _has_disallowed_control(text):
    return any((ord(ch) < 32 and ch not in "\t\n\r") or ord(ch) == 127 for ch in text)


def valid_name(text, *, v13=True):
    if not isinstance(text, str):
        return False
    pattern = IDENTIFIER_V13 if v13 else IDENTIFIER_V6
    if pattern.match(text) is None:
        return False
    if text == "\\":
        return False
    upper = text.upper()
    return ADDRESS.fullmatch(text) is None and upper not in ("TRUE", "FALSE") and upper not in FUNCTIONS


def unique_identifier(base, used_lower):
    """Return the first available workbook spelling, reserving room for its suffix."""
    if base.lower() not in used_lower:
        return base
    suffix = 2
    while True:
        tag = f"_{suffix}"
        cand = base[: 255 - len(tag)] + tag
        if cand.lower() not in used_lower and valid_name(cand, v13=True):
            return cand
        suffix += 1


def rewrite_formula_names(source, rename_map, *, forbidden=(), calls=True):
    """Simultaneously rewrite bare identifier/call references in ``source`` using ``rename_map`` (folded -> new)."""
    if not (rename_map or forbidden) or not isinstance(source, str) or not source.startswith("="):
        return source
    from .formulas.parser import Parser, scoped_identifiers
    try:
        parser = Parser(source[1:], track_spans=True)
        tree = parser.parse()
    except FormulaError:
        return source
    replacements = []
    captured = set()
    for node, env in scoped_identifiers(tree):
        if node[1].upper() in env or (not calls and node[0] == "call"):
            continue
        folded = node[1].lower()
        require(folded not in forbidden, "INVALID_VALIDATION",
                f"Imported validation refers to destination-only name {node[1]}")
        new_name = rename_map.get(folded)
        if new_name is not None:
            if new_name.upper() in env:
                captured.add(new_name)
            start, end = parser.spans[id(node)]
            replacements.append((start + 1, end + 1, new_name))
    if captured:
        # A suffix chosen for a workbook name can fall inside a LET or
        # LAMBDA of the same spelling. Give those bindings a fresh name
        # within this formula, including every shadowing layer. Initializers
        # and postfix arguments outside the binding keep their free names.
        used = {value.lower() for kind, value in parser.tokens if kind == "name"}
        used.update(value.lower() for value in rename_map.values())
        fresh = {}
        for name in sorted(captured):
            alias = unique_identifier(name, used)
            used.add(alias.lower())
            fresh[name.upper()] = alias
        for node, env in scoped_identifiers(tree):
            name = node[1].upper()
            if name in env and name in fresh:
                start, end = parser.spans[id(node)]
                replacements.append((start + 1, end + 1, fresh[name]))
    if not replacements:
        return source
    parts = []
    pos = 0
    for start, end, replacement in sorted(replacements):
        parts.extend((source[pos:start], replacement))
        pos = end
    parts.append(source[pos:])
    return "".join(parts)


def name_needs_v13(value):
    """Return True if a defined-name payload uses any native format v13 feature."""
    if not isinstance(value, dict):
        return False
    if V13_EXTRA_FIELDS.intersection(value):
        return True
    ident = value.get("name")
    if isinstance(ident, str) and IDENTIFIER_V6.match(ident) is None:
        return True
    return False


def definition(value, *, format_version=13, sheet_ids=None):
    require(isinstance(value, dict), "INVALID_FORMAT", "Invalid stored name fields", 409)
    keys = set(value)
    require(not (keys - ALL_FIELDS), "INVALID_FORMAT", "Invalid stored name fields", 409)
    if format_version < 13:
        require(keys == FIELDS and not name_needs_v13(value), "INVALID_FORMAT",
                "Extended defined names require native format 13", 409)
    require(
        valid_uuid(value.get("id")) and str(uuid.UUID(value["id"])) == value["id"],
        "INVALID_FORMAT",
        "Stored name identity must be a canonical UUID",
        409,
    )
    require(
        valid_name(value.get("name"), v13=(format_version >= 13)),
        "INVALID_FORMAT",
        "Invalid stored name identifier",
        409,
    )

    kind = value.get("kind", "range")
    require(kind in ("range", "expression"), "INVALID_FORMAT", "Invalid stored name kind", 409)

    scope_sheet_id = value.get("scope_sheet_id")
    if scope_sheet_id is not None:
        require(
            valid_uuid(scope_sheet_id) and str(uuid.UUID(scope_sheet_id)) == scope_sheet_id,
            "INVALID_FORMAT",
            "Stored name scope_sheet_id must be a canonical UUID",
            409,
        )
        if sheet_ids is not None:
            require(scope_sheet_id in sheet_ids, "INVALID_FORMAT", "Stored name scope references missing sheet", 409)

    if "hidden" in value:
        require(type(value["hidden"]) is bool, "INVALID_FORMAT", "Stored name hidden must be boolean", 409)
    if "comment" in value and value["comment"] is not None:
        comment = value["comment"]
        require(
            isinstance(comment, str) and len(comment) <= MAX_COMMENT_CHARS and not _has_disallowed_control(comment),
            "INVALID_FORMAT",
            "Invalid stored name comment",
            409,
        )

    if kind == "range":
        require(FIELDS.issubset(keys), "INVALID_FORMAT", "Invalid stored name fields", 409)
        for forbidden in ("formula", "base_sheet_id", "base_row", "base_col"):
            require(forbidden not in value, "INVALID_FORMAT", f"Range name cannot specify {forbidden}", 409)
        broken = value["sheet_id"] is None or value["row1"] is None
        if broken:
            require(all(value[key] is None for key in SPAN), "INVALID_FORMAT", "A broken name has no coordinates", 409)
            require(value["sheet_id"] is None or valid_uuid(value["sheet_id"]), "INVALID_FORMAT", "Invalid stored name target", 409)
        else:
            require(
                valid_uuid(value["sheet_id"]) and all(type(value[key]) is int for key in SPAN),
                "INVALID_FORMAT",
                "Invalid stored name target",
                409,
            )
            require(
                1 <= value["row1"] <= value["row2"] <= MAX_ROWS and 1 <= value["col1"] <= value["col2"] <= MAX_COLS,
                "INVALID_FORMAT",
                "Stored name target is outside the grid",
                409,
            )
    else:
        formula = value.get("formula")
        require(
            isinstance(formula, str)
            and formula.startswith("=")
            and 2 <= len(formula.encode("utf-8")) <= MAX_FORMULA_BYTES
            and not _has_disallowed_control(formula),
            "INVALID_FORMAT",
            "Expression name requires a formula starting with '=' of at most 8 KiB",
            409,
        )
        for coord_key in ("sheet_id", *SPAN):
            require(value.get(coord_key) is None, "INVALID_FORMAT", "Expression name cannot carry range coordinates", 409)
        base_sheet_id = value.get("base_sheet_id")
        if base_sheet_id is not None:
            require(
                valid_uuid(base_sheet_id) and str(uuid.UUID(base_sheet_id)) == base_sheet_id,
                "INVALID_FORMAT",
                "Stored name base_sheet_id must be a canonical UUID",
                409,
            )
        if "base_row" in value and value["base_row"] is not None:
            require(type(value["base_row"]) is int and 1 <= value["base_row"] <= MAX_ROWS,
                    "INVALID_FORMAT", "Invalid stored name base_row", 409)
        if "base_col" in value and value["base_col"] is not None:
            require(type(value["base_col"]) is int and 1 <= value["base_col"] <= MAX_COLS,
                    "INVALID_FORMAT", "Invalid stored name base_col", 409)
    return value


def names(db):
    version = db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < 6:
        return []
    sheet_ids = {row[0] for row in db.execute("SELECT id FROM sheets")}
    result = [value for _, value in relational.objects(db, "name")]
    max_names = MAX_NAMES if version >= 13 else MAX_NAMES_V6
    require(len(result) <= max_names, "NAME_LIMIT", f"Workbook names exceed {max_names}", 409)
    seen = set()
    for value in result:
        definition(value, format_version=version, sheet_ids=sheet_ids)
        key = (value.get("scope_sheet_id") or "", value["name"].lower())
        require(key not in seen, "INVALID_FORMAT", "Duplicate stored names", 409)
        seen.add(key)
    return result


def find(db, key, *, scope_sheet_id=None):
    if not isinstance(key, str):
        return None
    items = names(db)
    by_id = next((item for item in items if item["id"] == key), None)
    if by_id is not None:
        return by_id
    lowered = key.lower()
    if scope_sheet_id is not None:
        scoped = next(
            (item for item in items if item.get("scope_sheet_id") == scope_sheet_id and item["name"].lower() == lowered),
            None,
        )
        if scoped is not None:
            return scoped
        return next(
            (item for item in items if item.get("scope_sheet_id") is None and item["name"].lower() == lowered),
            None,
        )
    wb = next((item for item in items if item.get("scope_sheet_id") is None and item["name"].lower() == lowered), None)
    if wb is not None:
        return wb
    return next((item for item in items if item["name"].lower() == lowered), None)


def index_for_evaluation(db):
    """Build a compact lookup dict ``{(scope_sheet_id_or_None, lowered_name): item}`` for formula evaluation."""
    if db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 6:
        return {}
    by_scope = {}
    for item in names(db):
        by_scope[(item.get("scope_sheet_id"), item["name"].lower())] = item
    return by_scope


def quote_sheet(sheet):
    return "'" + sheet.replace("'", "''") + "'"


def describe(db, item):
    kind = item.get("kind", "range")
    scope_sheet_id = item.get("scope_sheet_id")
    scope_sheet = None
    if scope_sheet_id is not None:
        row = db.execute("SELECT name FROM sheets WHERE id=?", (scope_sheet_id,)).fetchone()
        scope_sheet = row[0] if row else None
    if kind == "expression":
        result = dict(
            id=item["id"],
            name=item["name"],
            kind="expression",
            sheet_id=None,
            row1=None,
            col1=None,
            row2=None,
            col2=None,
            sheet=None,
            reference=None,
            broken=False,
            scope_sheet_id=scope_sheet_id,
            scope_sheet=scope_sheet,
            formula=item["formula"],
            hidden=bool(item.get("hidden", False)),
            comment=item.get("comment"),
        )
        if "base_sheet_id" in item:
            result["base_sheet_id"] = item["base_sheet_id"]
        if "base_row" in item:
            result["base_row"] = item["base_row"]
        if "base_col" in item:
            result["base_col"] = item["base_col"]
        return result
    sheet = None
    if item["sheet_id"] is not None:
        row = db.execute("SELECT name FROM sheets WHERE id=?", (item["sheet_id"],)).fetchone()
        sheet = row[0] if row else None
    result = dict(
        id=item["id"],
        name=item["name"],
        kind="range",
        sheet_id=item["sheet_id"],
        row1=item["row1"],
        col1=item["col1"],
        row2=item["row2"],
        col2=item["col2"],
        sheet=sheet,
        reference=None,
        broken=sheet is None or item["row1"] is None,
        scope_sheet_id=scope_sheet_id,
        scope_sheet=scope_sheet,
        formula=None,
        hidden=bool(item.get("hidden", False)),
        comment=item.get("comment"),
    )
    if not result["broken"]:
        first = column_name(item["col1"]) + str(item["row1"])
        last = column_name(item["col2"]) + str(item["row2"])
        result["reference"] = quote_sheet(sheet) + "!" + (first if first == last else first + ":" + last)
    return result


def parse_reference(book, reference, *, missing_sheet=("REFERENCE_INVALID", 400)):
    require(isinstance(reference, str) and "!" in reference, "REFERENCE_INVALID",
            "Reference requires a sheet-qualified cell or range such as Sheet1!A1:B2")
    sheet_text, _, span = reference.rpartition("!")
    require(sheet_text != "" and span != "", "REFERENCE_INVALID", "Reference requires a sheet and an address")
    if sheet_text.startswith("'"):
        require(
            len(sheet_text) >= 3 and sheet_text.endswith("'") and re.fullmatch(r"(?:[^']|'')+", sheet_text[1:-1]) is not None,
            "REFERENCE_INVALID",
            "Malformed quoted sheet name",
        )
        sheet_text = sheet_text[1:-1].replace("''", "'")
    parts = span.split(":")
    require(len(parts) <= 2, "REFERENCE_INVALID", "Reference must be one cell or one rectangle")
    try:
        corners = [split_ref(part) for part in parts]
    except FormulaError as error:
        raise EngineError("REFERENCE_INVALID", "Reference is not a valid A1 address within the grid") from error
    require(all(corner[0] is None for corner in corners), "REFERENCE_INVALID", "Qualify the whole reference with one sheet")
    row = sorted(corner[1] for corner in corners * (2 if len(corners) == 1 else 1))
    col = sorted(corner[2] for corner in corners * (2 if len(corners) == 1 else 1))
    row1, row2, col1, col2 = row[0], row[-1], col[0], col[-1]
    found = book.db.execute("SELECT id FROM sheets WHERE id=? OR name=? COLLATE NOCASE", (sheet_text, sheet_text)).fetchone()
    require(found is not None, missing_sheet[0], "Reference names a sheet that does not exist", missing_sheet[1])
    return dict(sheet_id=found[0], row1=row1, col1=col1, row2=row2, col2=col2)


def read(book, args):
    require(
        not set(args) - {"expected_state", "name", "scope_sheet", "include_hidden"},
        "INVALID_ARGUMENT",
        "Unsupported name inspection field",
    )
    include_hidden = boolean(args.get("include_hidden", True), "include_hidden")
    with book.lock:
        book.refresh()
        book.db.execute("BEGIN")
        try:
            book.refresh()
            require(args.get("expected_state") == book.state(), "STALE_STATE", "Refresh names before inspection", 409)
            scope_sheet_id = None
            if "scope_sheet" in args and args["scope_sheet"] is not None:
                scope_sheet_id = book.sheet(args["scope_sheet"])
            items = names(book.db)
            if "name" in args:
                found = find(book.db, args["name"], scope_sheet_id=scope_sheet_id)
                require(found is not None, "NAME_NOT_FOUND", "Name does not exist", 404)
                items = [found]
            elif "scope_sheet" in args:
                items = [item for item in items if item.get("scope_sheet_id") == scope_sheet_id]
            if not include_hidden:
                items = [item for item in items if not item.get("hidden", False)]
            return dict(state=book.state(), names=[describe(book.db, item) for item in items])
        finally:
            book.db.execute("ROLLBACK")


def _check_table_name_collision(book, ident, scope_sheet_id):
    """Workbook-scoped defined names cannot collide case-insensitively with any sheet_table name."""
    if scope_sheet_id is not None:
        return
    if book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0] < 13:
        return
    from . import sheet_tables
    lowered = ident.lower()
    for _, _, table in sheet_tables.tables(book.db):
        require(table["name"].lower() != lowered, "NAME_DUPLICATE",
                f"A table named {table['name']} already exists in this workbook", 409)


def mutate(book, request):
    action = request["action"]
    if action == "name_delete":
        allowed = {"action", "sheet", "operation_id", "expected_state", "label", "name_id"}
    else:
        allowed = {
            "action", "sheet", "operation_id", "expected_state", "label", "name_id", "name", "reference",
            "kind", "formula", "scope_sheet", "hidden", "comment", "base_sheet", "base_row", "base_col",
        }
    require(not set(request) - allowed, "INVALID_ARGUMENT", "Unsupported name operation field")
    current = names(book.db)
    before = None
    if "name_id" in request:
        before = (
            next((item for item in current if item["id"] == request["name_id"]), None)
            if isinstance(request["name_id"], str)
            else None
        )
        require(before is not None, "NAME_NOT_FOUND", "Name does not exist", 404)
    after = None
    if action == "name_save":
        raw_name = request.get("name")
        require(
            valid_name(raw_name, v13=True),
            "NAME_INVALID",
            "Names are identifiers of at most 255 characters that are not cell addresses, TRUE/FALSE or function names",
        )
        require(
            before is not None and before["name"] == raw_name or R1C1.match(raw_name) is None,
            "NAME_INVALID",
            "Names cannot look like R1C1-style references such as R1C1, R2 or C3",
        )

        # Determine kind ("range" vs "expression").
        if "kind" in request:
            name_kind = request["kind"]
            require(name_kind in ("range", "expression"), "INVALID_ARGUMENT", "Name kind must be range or expression")
        elif "formula" in request:
            name_kind = "expression"
        elif "reference" in request:
            name_kind = "range"
        elif before is not None:
            name_kind = before.get("kind", "range")
        else:
            name_kind = "range"

        # Determine scope_sheet_id.
        if "scope_sheet" in request:
            scope_sheet_id = None if request["scope_sheet"] is None else book.sheet(request["scope_sheet"])
        elif before is not None:
            scope_sheet_id = before.get("scope_sheet_id")
        else:
            scope_sheet_id = None

        # Optional hidden and comment.
        if "hidden" in request:
            hidden = boolean(request["hidden"], "hidden")
        elif before is not None and "hidden" in before:
            hidden = before["hidden"]
        else:
            hidden = None

        if "comment" in request:
            comment = request["comment"]
            if comment is not None:
                require(
                    isinstance(comment, str) and len(comment) <= MAX_COMMENT_CHARS and not _has_disallowed_control(comment),
                    "INVALID_ARGUMENT",
                    "Comment must be printable text of at most 1,024 characters",
                )
        elif before is not None and "comment" in before:
            comment = before["comment"]
        else:
            comment = None

        require(
            all(
                item["id"] == (before or {}).get("id")
                or (item.get("scope_sheet_id") or "") != (scope_sheet_id or "")
                or item["name"].lower() != raw_name.lower()
                for item in current
            ),
            "NAME_DUPLICATE",
            "A name with that identifier already exists in this scope",
            409,
        )
        _check_table_name_collision(book, raw_name, scope_sheet_id)
        require(before is not None or len(current) < MAX_NAMES, "NAME_LIMIT", f"A workbook holds at most {MAX_NAMES} names", 409)

        ident = before["id"] if before else str(uuid.uuid4())
        if name_kind == "expression":
            require("reference" not in request, "INVALID_ARGUMENT", "Expression names use formula, not reference")
            if "formula" in request:
                formula = request["formula"]
            elif before is not None and before.get("kind") == "expression":
                formula = before["formula"]
            else:
                require(False, "INVALID_INPUT", "An expression name requires a formula starting with '='")
            require(
                isinstance(formula, str)
                and formula.startswith("=")
                and 2 <= len(formula.encode("utf-8")) <= MAX_FORMULA_BYTES
                and not _has_disallowed_control(formula),
                "INVALID_INPUT",
                "Expression name formula must start with '=' and be at most 8 KiB",
            )
            if before is not None and before.get("kind", "range") == "range":
                from . import bindings as bindings_mod
                used_by_binding = any(
                    b.get("scope", {}).get("kind") == "name" and b.get("scope", {}).get("name_id") == ident
                    for b in bindings_mod.stored(book)
                )
                require(
                    not used_by_binding,
                    "BINDING_CONFLICT",
                    "Cannot convert a defined name used by an event binding into an expression; remove or retarget the binding first",
                    409,
                )
            payload = dict(id=ident, name=raw_name, kind="expression", formula=formula)
            if scope_sheet_id is not None:
                payload["scope_sheet_id"] = scope_sheet_id
            if "base_sheet" in request:
                if request["base_sheet"] is not None:
                    payload["base_sheet_id"] = book.sheet(request["base_sheet"])
            elif before is not None and before.get("base_sheet_id") is not None:
                payload["base_sheet_id"] = before["base_sheet_id"]
            if "base_row" in request:
                if request["base_row"] is not None:
                    payload["base_row"] = integer(request["base_row"], 1, MAX_ROWS, "base_row")
            elif before is not None and "base_row" in before:
                payload["base_row"] = before["base_row"]
            if "base_col" in request:
                if request["base_col"] is not None:
                    payload["base_col"] = integer(request["base_col"], 1, MAX_COLS, "base_col")
            elif before is not None and "base_col" in before:
                payload["base_col"] = before["base_col"]
            if hidden:
                payload["hidden"] = True
            if comment is not None:
                payload["comment"] = comment
            after = definition(payload, format_version=13)
        else:
            require("formula" not in request, "INVALID_ARGUMENT", "Range names use reference, not formula")
            for extra in ("base_sheet", "base_row", "base_col"):
                require(extra not in request, "INVALID_ARGUMENT", f"Range names cannot specify {extra}")
            if "reference" in request:
                target = parse_reference(book, request["reference"])
            else:
                require(before is not None and before.get("kind", "range") == "range",
                        "REFERENCE_INVALID", "A new range name requires a reference")
                require(before["row1"] is not None, "NAME_BROKEN", "A broken name needs a new reference", 409)
                target = {key: before[key] for key in ("sheet_id", *SPAN)}
            payload = dict(id=ident, name=raw_name, **target)
            if scope_sheet_id is not None:
                payload["scope_sheet_id"] = scope_sheet_id
            if hidden:
                payload["hidden"] = True
            if comment is not None:
                payload["comment"] = comment
            after = definition(payload, format_version=13)
    else:
        require(before is not None, "NAME_NOT_FOUND", "Choose the name to delete", 404)

    if book.handler:
        require(
            supports_event(book.handler, "on_name_structure"),
            "UNSUPPORTED_HOOK_SCOPE",
            "Required handler must explicitly define on_name_structure(ctx,event)",
        )

    def event(phase):
        if book.handler:
            invoke(
                book.handler,
                dict(phase=phase, action=action, operation_id=request["operation_id"], before=before, after=after),
                request["operation_id"],
                book.hook_dispatch,
                book.deadline,
                event="on_name_structure",
            )

    event("before")
    needs_v13 = after is not None and (name_needs_v13(after) or (before is None and len(current) >= MAX_NAMES_V6))
    if needs_v13:
        book.ensure_v13()
    else:
        relational.ensure_version(book, 6)
    if after:
        relational.store(book, "name", after)
    else:
        book.db.execute("DELETE FROM dh_relational WHERE kind='name' AND id=?", (before["id"],))
    names(book.db)
    event("after")
    result = dict(name_id=(after or before)["id"])
    if after is None:
        from .bindings import scoped
        broken = scoped(book, "name", [before["id"]])
        if broken:
            result["broken_bindings"] = broken
    return result


def check_rewritten_formula(source):
    """Reject an oversized rewrite before committing a stale definition."""
    require(len(source.encode("utf-8")) <= MAX_FORMULA_BYTES, "LIMIT",
            f"Rewritten defined name formula exceeds {MAX_FORMULA_BYTES} bytes")


def apply_rewrites(book, pairs):
    """Replace existing definitions and keep both images for bindings and history."""
    if not pairs:
        return
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    updates = []
    for before, after in pairs:
        book.check_operation()
        definition(after, format_version=version)
        book.change_bytes += len(encoded([before, after]).encode())
        require(book.change_bytes <= 8 * 1024 * 1024, "LIMIT", "Operation before/after history exceeds 8 MiB")
        key = ("dh_relational", "name", before["id"])
        original = book.changes[key][0] if key in book.changes else before
        book.changes[key] = [original, after]
        updates.append((encoded(after), before["id"]))
    # Check the catalog budget once for the entire batch, even on Undo/Redo.
    book.db.executemany("UPDATE dh_relational SET payload=? WHERE kind='name' AND id=?", updates)
    relational.objects(book.db)
    book._catalog_changed = True


def move_targets(book, sheet_id, target_name, sheet_order, rectangle, dr, dc):
    """Follow fixed targets without changing caller-relative name templates."""
    r1, c1, r2, c2 = rectangle
    pairs = []
    for item in names(book.db):
        book.check_operation()
        if item.get("kind", "range") == "range":
            if item["sheet_id"] != sheet_id or item["row1"] is None:
                continue
            top, left, bottom, right = (item[k] for k in ("row1", "col1", "row2", "col2"))
            if bottom < r1 or top > r2 or right < c1 or left > c2:
                continue
            require(r1 <= top and bottom <= r2 and c1 <= left and right <= c2,
                    "REFERENCE_TRANSFORM_UNAVAILABLE",
                    f"Cut partially intersects defined name {item['name']}. Move the entire named range or use Copy.")
            after = dict(item, row1=top + dr, col1=left + dc, row2=bottom + dr, col2=right + dc)
        else:
            local = item.get("scope_sheet_id") or item.get("base_sheet_id")
            source = item["formula"]
            if local != sheet_id and not has_sheet_reference(source):
                continue
            try:
                rewritten = move_references(
                    source, target_name if local == sheet_id else "", target_name, rectangle, dr, dc,
                    target_id=sheet_id, sheet_order=sheet_order, fixed_only="base_row" in item or "base_col" in item,
                )
            except FormulaError as error:
                raise EngineError("REFERENCE_TRANSFORM_UNAVAILABLE",
                                  f"Cannot safely move reference in defined name {item['name']}: {error}") from error
            if rewritten == source:
                continue
            check_rewritten_formula(rewritten)
            after = dict(item, formula=rewritten)
        pairs.append((item, after))
    apply_rewrites(book, pairs)


def adjust_structure(book, sheet_id, axis, start, count, delete):
    """Move, expand, contract or break stored names (range and expression) after a whole-row/column edit."""
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < 6:
        return []
    keys = ("row1", "row2") if axis == "row" else ("col1", "col2")
    row_name = book.db.execute("SELECT name FROM sheets WHERE id=?", (sheet_id,)).fetchone()
    target_name = row_name[0] if row_name else sheet_id
    sheet_order = [r[0] for r in book.db.execute("SELECT name FROM sheets ORDER BY position, id")]
    sheet_names = {r[0]: r[1] for r in book.db.execute("SELECT id, name FROM sheets")}
    broken = []
    for item in names(book.db):
        if item.get("kind", "range") == "expression":
            local_sid = item.get("scope_sheet_id") or item.get("base_sheet_id")
            local_name = sheet_names.get(local_sid, "") if local_sid else ""
            updated = dict(item)
            changed = False
            try:
                rewritten, newly_broken = transform_structure(
                    item["formula"],
                    local_name,
                    target_name,
                    axis,
                    start,
                    count,
                    delete=delete,
                    target_id=sheet_id,
                    sheet_order=sheet_order,
                )
            except (Unmaintainable, FormulaError):
                rewritten, newly_broken = item["formula"], 0
            if rewritten != item["formula"]:
                check_rewritten_formula(rewritten)
                updated["formula"] = rewritten
                changed = True
            anchor_sid = item.get("base_sheet_id") or item.get("scope_sheet_id")
            if anchor_sid == sheet_id:
                base_key = "base_row" if axis == "row" else "base_col"
                if base_key in item:
                    limit = MAX_ROWS if axis == "row" else MAX_COLS
                    moved_base = adjust_interval(item[base_key], item[base_key], start, count, delete, limit)
                    new_base = moved_base[0] if moved_base is not None else min(start, limit)
                    if new_base != item[base_key]:
                        updated[base_key] = new_base
                        changed = True
            if changed:
                relational.store(book, "name", definition(updated, format_version=version))
            if newly_broken:
                broken.append(item["name"])
            continue
        if item["sheet_id"] != sheet_id or item["row1"] is None:
            continue
        moved = adjust_interval(item[keys[0]], item[keys[1]], start, count, delete, MAX_ROWS if axis == "row" else MAX_COLS)
        if moved is None:
            item = dict(item, row1=None, col1=None, row2=None, col2=None)
            broken.append(item["name"])
        else:
            item = dict(item, **{keys[0]: moved[0], keys[1]: moved[1]})
        relational.store(book, "name", definition(item, format_version=version))
    return sorted(set(broken))


def rename_sheet(book, sheet_id, old_name, new_name):
    """Update sheet-qualified references inside expression defined names when a sheet is renamed."""
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < 13:
        return
    for item in names(book.db):
        if item.get("kind", "range") != "expression":
            continue
        try:
            rewritten = rename_sheet_references(item["formula"], old_name, new_name, target_id=sheet_id)
        except (Unmaintainable, FormulaError):
            continue
        if rewritten != item["formula"]:
            check_rewritten_formula(rewritten)
            relational.store(book, "name", definition(dict(item, formula=rewritten), format_version=version))


def duplicate_sheet(book, target_id, new_id, old_name, new_name, *, table_renames=None):
    """Duplicate sheet-scoped names onto ``new_id``, retargeting same-sheet and table references."""
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < 13:
        return
    existing = names(book.db)
    scoped = [item for item in existing if item.get("scope_sheet_id") == target_id]
    if not scoped:
        return
    require(len(existing) + len(scoped) <= MAX_NAMES, "NAME_LIMIT", f"Duplicating sheet exceeds {MAX_NAMES} names", 409)
    from .sheet_tables import rewrite_structured_refs
    for item in scoped:
        copied = dict(item, id=str(uuid.uuid4()), scope_sheet_id=new_id)
        if copied.get("kind", "range") == "range":
            if copied.get("sheet_id") == target_id:
                copied["sheet_id"] = new_id
        else:
            if copied.get("base_sheet_id") == target_id:
                copied["base_sheet_id"] = new_id
            formula_src = copied["formula"]
            try:
                formula_src = rename_sheet_references(
                    formula_src, old_name, new_name, target_id=target_id, new_id=new_id
                )
            except (Unmaintainable, FormulaError):
                pass
            if table_renames:
                for old_t, new_t in table_renames.items():
                    formula_src = rewrite_structured_refs(formula_src, old_t, new_t)
            check_rewritten_formula(formula_src)
            copied["formula"] = formula_src
        relational.store(book, "name", definition(copied, format_version=version))


def break_sheet(book, sheet_id):
    """Delete sheet-scoped names on ``sheet_id`` and break/rewrite remaining names targeting it."""
    version = book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0]
    if version < 6:
        return []
    row_name = book.db.execute("SELECT name FROM sheets WHERE id=?", (sheet_id,)).fetchone()
    target_name = row_name[0] if row_name else sheet_id
    sheet_names = {r[0]: r[1] for r in book.db.execute("SELECT id, name FROM sheets")}
    broken = []
    for item in names(book.db):
        if item.get("scope_sheet_id") == sheet_id:
            book.db.execute("DELETE FROM dh_relational WHERE kind='name' AND id=?", (item["id"],))
            continue
        if item.get("kind", "range") == "expression":
            local_sid = item.get("scope_sheet_id") or item.get("base_sheet_id")
            local_name = sheet_names.get(local_sid, "") if local_sid else ""
            updated = dict(item)
            changed = False
            if updated.get("base_sheet_id") == sheet_id:
                updated.pop("base_sheet_id", None)
                changed = True
            try:
                rewritten, newly_broken = delete_sheet_references(
                    updated["formula"], local_name, target_name, target_id=sheet_id
                )
            except (Unmaintainable, FormulaError):
                rewritten, newly_broken = updated["formula"], 0
            if rewritten != updated["formula"]:
                check_rewritten_formula(rewritten)
                updated["formula"] = rewritten
                changed = True
            if newly_broken:
                broken.append(item["name"])
            if changed:
                relational.store(book, "name", definition(updated, format_version=version))
            continue
        if item["sheet_id"] != sheet_id:
            continue
        if item["row1"] is not None:
            broken.append(item["name"])
        relational.store(
            book,
            "name",
            definition(dict(item, sheet_id=None, row1=None, col1=None, row2=None, col2=None), format_version=version),
        )
    return sorted(set(broken))
