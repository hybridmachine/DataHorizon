# SPDX-License-Identifier: GPL-3.0-only
"""The steps of the view wizard, read from the SQL of a view and written as SQL.

SQL is the only thing that is stored. ``read`` returns the steps of a SELECT, or what the wizard cannot show. ``normalize``
checks steps from a client and gives them their one form, and ``write`` returns the SQL of steps in that form. For every
SELECT that fits, reading what ``write`` returns gives the same steps, and writing those gives the same text.

``convert`` answers a client. It says that SQL fits only when SQLite compiles the SQL and its rewritten form to the same
program over the real tables, sources and views, with the same names. In every other case the SQL does not fit.

The form of the steps::

    {"data": [{"relation": "Sales", "alias": "s"}, {"relation": "Customers", "alias": "c"}],
     "joins": [{"keep": "matching", "keys": [{"left": {"of": "s", "column": "CustomerId"}, "right": {"of": "c", "column": "Id"}}]}],
     "columns": [{"name": "Region", "value": {"of": "c", "column": "Region"}},
                 {"name": "Total", "value": {"total": "sum", "value": {"of": "s", "column": "Total"}}}],
     "distinct": false,
     "filters": {"value": {"of": "s", "column": "Total"}, "test": "greater", "to": {"number": "10"}},
     "summarize": {"group": [{"of": "c", "column": "Region"}], "filters": null},
     "sort": [{"column": "Total", "direction": "desc", "empty": "last"}],
     "limit": null}

``joins[n]`` connects ``data[n + 1]`` to what comes before it. A value is a column, ``{"text": "..."}``, ``{"number": "12.5"}``, a
total, or ``{"expression": "s.Qty * s.Price"}`` for everything else that has no SELECT and no window function. A condition
is a test of a value, ``{"all": [...]}``, ``{"any": [...]}``, ``{"not": ...}`` or an expression. An expression names every column with
its alias, so it keeps its meaning when a step adds more data.
"""

import re
import time

from . import saved_views, view_sql
from .engine import EngineError, require
from .live_sources import ERRORS, ROW
from .query_views import statement
from .view_sql import _operator, _simple, _total, fold

FIELDS = ("data", "joins", "columns", "distinct", "filters", "summarize", "sort", "limit")
TOTALS = {"sum": "Sum", "avg": "Average", "min": "Smallest", "max": "Largest", "count": "Count"}
TESTS = {"equal": "=", "not_equal": "<>", "less": "<", "less_or_equal": "<=", "greater": ">", "greater_or_equal": ">="}
_COMPARES = {**{text: name for name, text in TESTS.items()}, "==": "equal", "!=": "not_equal"}
# What stands before and after the text in the pattern of a test that looks for it.
SEARCHES = {"contains": ("%", "%"), "starts_with": ("", "%"), "ends_with": ("%", "")}
_NEGATED = {f"not_{name}": name for name in ("between", "in", "like", *SEARCHES)}
_LISTS = {"between", "in"}
KEEPS = {"matching": "JOIN", "all_left": "LEFT JOIN"}
HIDDEN = frozenset((ROW, ERRORS, "_dh_row_id"))  # What a new view leaves out until the user adds it
MAX_NESTING = 20
MAX_LINE = 100
MAX_LIMIT = 2 ** 53 - 1
HERE = "A total cannot be used here"
ROWS = "This filter tests single rows. Put a filter on a total into the summarize step"
_NUMBER = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", re.ASCII)
_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)


def _name(text):
    """Return a name as SQL: quoted only when it has to be."""
    return text if _PLAIN.fullmatch(text) and text.upper() not in view_sql._KEYWORDS and text.upper() not in ("TRUE", "FALSE") \
        else view_sql.quote(text)


def _full(of, column):
    return f"{_name(of)}.{_name(column)}"


def _text(value):
    return "'" + value.replace("'", "''") + "'"


def _wrong(path, message, **details):
    return EngineError("INVALID_STEPS", message, 409, path=path, **details)


# --- Reading expressions --------------------------------------------------------------------------------------------

def _columns(node):
    """Yield every column below a node, outside its subqueries."""
    if node.kind == "column":
        yield node
    for kid in node.kids:
        yield from _columns(kid)


class Reader:
    """Turns parsed expressions into values and conditions.

    ``find`` returns ``(alias, column)`` for a column node, or the value of the result column that it names instead.
    ``problems`` collects what the wizard cannot show, with its place in the text.
    """

    def __init__(self, parser, find):
        self.parser, self.tokens, self.find, self.problems = parser, parser.tokens, find, []

    def problem(self, message, first, last=None):
        last = first if last is None else last
        self.problems.append(dict(message=message, position=self.tokens[first].start, end=self.tokens[last].end))

    def shown(self, node):
        """Whether the wizard can show an expression. Otherwise note why."""
        if node.query is not None:
            self.problem("The wizard does not show a SELECT inside an expression", node.first, node.last)
        elif node.window:
            self.problem(f"The wizard does not show window functions such as {node.name}() OVER", node.first, node.last)
        elif node.kind == "paren" and len(node.kids) > 1:
            self.problem("The wizard does not compare several values at once", node.first, node.last)
        else:
            return all([self.shown(kid) for kid in node.kids])
        return False

    def text(self, node):
        """Return an expression with one space where the text has any space or comment, and full names for the columns."""
        columns, parts, at, end = {column.first: column for column in _columns(node)}, [], node.first, None
        while at <= node.last:
            token, last = self.tokens[at], at
            if end is not None and end != token.start:
                parts.append(" ")
            if at in columns:
                last, found = columns[at].last, self.find(columns[at])
                if isinstance(found, dict):  # The name of a result column stands for its expression.
                    inner = _value(found, _full)
                    parts.append(f"({inner})" if "expression" in found or inner[0] == "-" else inner)
                else:
                    parts.append(_full(*found))
            else:
                parts.append(token.text)
            end, at = self.tokens[last].end, last + 1
        return "".join(parts)

    def value(self, node):
        node = _simple(node)
        first = self.tokens[node.first]
        if node.kind == "column":
            found = self.find(node)
            return found if isinstance(found, dict) else dict(of=found[0], column=found[1])
        if node.kind == "literal" and first.kind in ("string", "number"):
            return dict(text=first.name()) if first.kind == "string" else dict(number=first.text)
        if node.kind == "op" and first.key == "-" and node.last == node.first + 1 and self.tokens[node.last].kind == "number":
            return dict(number="-" + self.tokens[node.last].text)
        if node.kind == "call" and node.name in TOTALS and not node.window and len(node.kids) == node.extra <= 1 and (
                node.extra or node.name == "count" and not node.distinct):
            return dict(total=node.name, value=self.value(node.kids[0]) if node.extra else None, **({"distinct": True} if node.distinct else {}))
        return dict(expression=self.text(node))

    def condition(self, node):
        node = _simple(node)
        operator = _operator(self.tokens, node)
        if operator in ("AND", "OR"):
            kind, found = "all" if operator == "AND" else "any", []
            for kid in node.kids:
                entry = self.condition(kid)
                found += entry[kind] if kind in entry else [entry]
            return {kind: found}
        if operator == "NOT" and node.kids[0].first > node.first:
            return {"not": self.condition(node.kids[0])}
        if operator is None or operator == "GLOB":
            return dict(expression=self.text(node))
        kids, after = node.kids, node.kids[0].last + 1
        if node.kind == "op" and operator in ("IS", "ISNULL", "NOTNULL", "NOT"):  # IS NULL is an op, IS with a value a compare.
            missing = operator == "ISNULL" or operator == "IS" and self.tokens[after + 1].key != "NOT"
            return dict(value=self.value(kids[0]), test="is_null" if missing else "is_not_null")
        if operator in _COMPARES:
            return dict(value=self.value(kids[0]), test=_COMPARES[operator], to=self.value(kids[1]))
        negated = operator == "NOT"
        if negated:
            operator = self.tokens[after + 1].key
        test = dict(BETWEEN="between", IN="in", LIKE="like").get(operator)
        if test is None:
            return dict(expression=self.text(node))
        found = dict(value=self.value(kids[0]), test="not_" * negated + test,
                     to=[self.value(kid) for kid in kids[1:]] if test in _LISTS else self.value(kids[1]))
        if test == "like":
            escape = self.value(kids[2]) if len(kids) > 2 else None
            if escape is not None and "text" not in escape:
                return dict(expression=self.text(node))
            for name, (before, behind) in SEARCHES.items() if "text" in found["to"] else ():
                pattern = found["to"]["text"]
                inner = pattern[len(before):len(pattern) - len(behind)]
                inner = re.sub("!(.)", r"\1", inner, flags=re.DOTALL) if escape else inner
                if inner and _search(name, inner) == (pattern, escape and escape["text"]):
                    return dict(found, test="not_" * negated + name, to=dict(text=inner))
            if escape is not None:
                found["escape"] = escape["text"]
        return found


def _search(test, text):
    """Return the pattern and the escape character that find a text."""
    escaped = re.sub("[%_!]", r"!\g<0>", text) if re.search("[%_]", text) else text
    return escaped.join(SEARCHES[test]), "!" if escaped != text else None


# --- Checking steps from a client -----------------------------------------------------------------------------------

class Checker:
    """Gives steps their one form. ``relations`` maps the folded alias of each entry of ``data`` to its alias and entry."""

    def __init__(self, catalog):
        self.catalog, self.relations = catalog, {}

    def fields(self, value, path, needed, optional=()):
        if not isinstance(value, dict) or not set(needed) <= set(value) <= {*needed, *optional}:
            raise _wrong(path, " and ".join(filter(None, (needed and f"This part needs {', '.join(needed)}", optional and
                                                          f"{'' if needed else 'This part '}can have {', '.join(optional)}"))))
        return value

    def entries(self, value, path):
        if not isinstance(value, list):
            raise _wrong(path, "This part needs a list")
        return enumerate(value)

    def unicode(self, value, path):
        try:
            value.encode()
        except UnicodeEncodeError:
            raise _wrong(path, "This text has half of a character (a lone surrogate). Send whole characters") from None
        return value

    def string(self, value, path, what, longest=1024):
        if not isinstance(value, str) or not value.strip() or len(value.encode("utf-8", "replace")) > longest or "\0" in value:
            raise _wrong(path, f"{what} needs text of 1 to {longest:,} bytes")
        return self.unicode(value, path)

    def choice(self, value, path, allowed):
        if not isinstance(value, str) or value not in allowed:
            raise _wrong(path, f"Choose one of {', '.join(allowed)}")
        return value

    def data(self, value):
        found = []
        for index, item in self.entries(value, "/data"):
            path = f"/data/{index}"
            self.fields(item, path, ("relation",), ("alias",))
            name = self.string(item["relation"], path + "/relation", "A table, source or view")
            entry = self.catalog.get(fold(name)) or next((entry for entry in self.catalog.values() if entry["id"] == name), None)
            if entry is None:
                raise _wrong(path + "/relation", f"There is no table, source or view named {name[:64]}")
            alias = item.get("alias")
            if alias is None:
                alias, number = entry["name"], 2
                while fold(alias) in self.relations:
                    alias, number = f"{entry['name']}{number}", number + 1
            alias = self.string(alias, path + "/alias", "A short name", 128)
            if fold(alias) == fold(entry["name"]):
                alias = entry["name"]
            if fold(alias) in self.relations:
                raise _wrong(path + "/alias", f"Two tables have the short name {alias}. Give one another name")
            self.relations[fold(alias)] = alias, entry, {fold(column["name"]): column["name"] for column in entry["columns"]}
            found.append(dict(relation=entry["name"], alias=alias))
        if not found:
            raise _wrong("/data", "Choose the data first")
        return found

    def column(self, of, name, path, **details):
        """Return ``(alias, column)``. Without ``of``, only one table may have the column."""
        if of is not None:
            entry = self.relations.get(fold(of))
            if entry is None:
                raise _wrong(path, f"There is no table {of[:64]} in the data step", **details)
            if fold(name) not in entry[2]:
                raise _wrong(path, f"{entry[0]} has no column {name[:64]}", **details)
            return entry[0], entry[2][fold(name)]
        found = [(alias, names[fold(name)]) for alias, _, names in self.relations.values() if fold(name) in names]
        if len(found) != 1:
            raise _wrong(path, f"There is no column {name[:64]}" if not found else
                         f"More than one table has the column {name[:64]}. Write {' or '.join(_full(*entry) for entry in found)}", **details)
        return found[0]

    def reader(self, text, path):
        """Parse the text of an expression. Return its reader and its node."""
        text = self.string(text, path + "/expression", "An expression", saved_views.MAX_SQL)
        try:
            parser = view_sql.Parser(text)
            node = parser.expression()
            if parser.token.kind != "end":
                raise parser.unexpected("The end of the expression expected")
        except EngineError as error:
            error.body["path"] = path + "/expression"
            raise
        names = {}
        for column in _columns(node):
            qualifier, at = column.extra
            token = parser.tokens[at]
            if qualifier is None and token.key in ("TRUE", "FALSE"):
                # The steps name every column with its table. SQL could not: there the word is the column as soon as a table has it.
                owner = next(((alias, found[fold(token.text)]) for alias, _, found in self.relations.values() if fold(token.text) in found), None)
                if owner is not None:
                    raise _wrong(path + "/expression", f"{owner[0]} has a column {owner[1]}, so SQL cannot use {token.key} as a value here. Write "
                                 f"{1 if token.key == 'TRUE' else 0} for the value, or {_full(*owner)} for the column", position=token.start)
                column.kind = "literal"
                continue
            names[at] = self.column(parser.tokens[qualifier].name() if qualifier is not None else None, token.name(), path + "/expression",
                                    position=token.start)
        reader = Reader(parser, lambda column: names[column.extra[1]])
        if not reader.shown(node):
            raise _wrong(path + "/expression", reader.problems[0]["message"], position=reader.problems[0]["position"])
        return reader, node

    def value(self, value, path, refuse=None):
        """Return the one form of a value. ``refuse`` says why it cannot be a total, where that is so."""
        if isinstance(value, dict) and set(value) == {"expression"}:
            reader, node = self.reader(value["expression"], path)
            if refuse and _total(node) is not None:
                raise _wrong(path, refuse)
            return reader.value(node)
        if isinstance(value, dict) and "total" in value:
            self.fields(value, path, ("total",), ("value", "distinct"))
            if refuse:
                raise _wrong(path, refuse)
            kind, inner = self.choice(value["total"], path + "/total", TOTALS), value.get("value")
            if inner is None and (kind != "count" or value.get("distinct")):
                raise _wrong(path + "/value", "Choose what to summarize")
            return dict(total=kind, value=inner if inner is None else self.value(inner, path + "/value", HERE),
                        **({"distinct": True} if self.flag(value.get("distinct", False), path + "/distinct") else {}))
        if isinstance(value, dict) and set(value) == {"text"} and isinstance(value["text"], str) and "\0" not in value["text"]:
            return dict(text=self.unicode(value["text"], path + "/text"))
        if isinstance(value, dict) and set(value) == {"number"} and isinstance(value["number"], str) and _NUMBER.fullmatch(value["number"]):
            return dict(value)
        if isinstance(value, dict) and set(value) == {"of", "column"} and all(isinstance(part, str) for part in value.values()):
            of, column = self.column(value["of"], value["column"], path)
            return dict(of=of, column=column)
        raise _wrong(path, "A value is a column with of and column, a text, a number written as text, a total or an expression")

    def flag(self, value, path):
        if type(value) is not bool:
            raise _wrong(path, "Choose true or false")
        return value

    def condition(self, value, path, refuse=None, depth=0):
        """Return the one form of a condition, or None for an empty group. No group directly holds one of its own kind."""
        if depth > MAX_NESTING:
            raise _wrong(path, f"Conditions can be nested at most {MAX_NESTING} levels deep")
        kind = next(iter(value)) if isinstance(value, dict) and len(value) == 1 else None
        if kind in ("all", "any"):
            found = []
            for index, entry in self.entries(value[kind], f"{path}/{kind}"):
                entry = self.condition(entry, f"{path}/{kind}/{index}", refuse, depth + 1)
                found += [] if entry is None else entry[kind] if kind in entry else [entry]
            return None if not found else found[0] if len(found) == 1 else {kind: found}
        if kind == "not":
            entry = self.condition(value[kind], f"{path}/not", refuse, depth + 1)
            return None if entry is None else {"not": entry}
        if kind == "expression":
            reader, node = self.reader(value[kind], path)
            if refuse and _total(node) is not None:
                raise _wrong(path, refuse)
            return reader.condition(node)
        self.fields(value, path, ("value", "test"), ("to", "escape"))
        test = value["test"] if isinstance(value["test"], str) else None
        plain = _NEGATED.get(test, test)
        self.choice(plain, path + "/test", (*TESTS, "is_null", "is_not_null", *_LISTS, "like", *SEARCHES))
        self.fields(value, path, ("value", "test", *(() if plain in ("is_null", "is_not_null") else ("to",))), ("escape",) if plain == "like" else ())
        found, to = dict(value=self.value(value["value"], path + "/value", refuse), test=test), value.get("to")
        if "to" not in value:
            return found
        if plain in _LISTS:
            found["to"] = [self.value(entry, f"{path}/to/{index}", refuse) for index, entry in self.entries(to, path + "/to")]
            if not found["to"] or plain == "between" and len(found["to"]) != 2:
                raise _wrong(path + "/to", "Give the first and the last value" if plain == "between" else "Give at least one value")
            return found
        found["to"] = self.value(to, path + "/to", refuse)
        if plain in SEARCHES and not found["to"].get("text"):
            raise _wrong(path + "/to", "Give the text to look for")
        if "escape" in value:
            if not isinstance(value["escape"], str) or len(value["escape"]) != 1:
                raise _wrong(path + "/escape", "The escape character is one character")
            found["escape"] = self.unicode(value["escape"], path + "/escape")
        if plain == "like" and "text" in found["to"]:  # A pattern that only looks for a text is that test.
            reader, node = self.reader(_condition(found, _full), path)
            return reader.condition(node)
        return found

    def ordered(self, value, path):
        """Return a value to group or sort by. SQL would read a bare number as the place of a column."""
        value = self.value(value, path)
        constant = "text" in value or "number" in value
        if "expression" in value:
            node = self.reader(value["expression"], path)[1]
            constant = _total(node) is None and next(_columns(node), None) is None
        if constant:
            raise _wrong(path, "Choose a column or a calculation with a column")
        return value


def normalize(steps, catalog):
    """Check steps and return them in their one form. ``catalog`` maps folded names to entries, as in ``saved_views``."""
    checker = Checker(catalog)
    checker.fields(steps, "", ("data",), FIELDS[1:])
    data = checker.data(steps["data"])
    joins, given = [], dict(checker.entries(steps.get("joins") or [], "/joins"))
    if len(given) >= len(data):
        raise _wrong("/joins", "There is one join for each table after the first")
    for index, added in enumerate(data[1:]):
        path = f"/joins/{index}"
        join = checker.fields(given.get(index, {}), path, (), ("keep", "keys"))
        before, keys = {fold(entry["alias"]) for entry in data[:index + 1]}, []
        for number, pair in checker.entries(join.get("keys", []), path + "/keys"):
            place = f"{path}/keys/{number}"
            checker.fields(pair, place, ("left", "right"))
            sides = {}
            for side in ("left", "right"):
                found = checker.value(pair[side], f"{place}/{side}")
                if "column" not in found:
                    raise _wrong(f"{place}/{side}", "A join compares columns")
                sides[side] = found
            ofs = [fold(sides[side]["of"]) for side in ("left", "right")]
            if sorted(of == fold(added["alias"]) for of in ofs) != [False, True] or not (before & set(ofs)):
                raise _wrong(place, f"Compare a column of {added['alias']} with a column of the data before it")
            keys.append(sides)
        if not keys:
            raise _wrong(path + "/keys", f"Choose the columns that connect {added['alias']} with the data before it")
        joins.append(dict(keep=checker.choice(join.get("keep", "matching"), path + "/keep", KEEPS), keys=keys))
    columns = []
    for index, column in checker.entries(steps.get("columns") or [], "/columns"):
        path = f"/columns/{index}"
        checker.fields(column, path, ("value",), ("name",))
        columns.append((column.get("name"), checker.value(column["value"], path + "/value")))
    if not columns:
        repeated = {(fold(key["right"]["of"]), fold(key["right"]["column"])) for join in joins for key in join["keys"]
                    if fold(key["left"]["column"]) == fold(key["right"]["column"])}
        columns = [(None, dict(of=alias, column=column)) for of, (alias, _, names) in checker.relations.items()
                   for key, column in names.items() if column not in HIDDEN and (of, key) not in repeated]
    used, named = {}, []
    for index, (name, _) in enumerate(columns):
        if name is not None:
            checker.string(name, f"/columns/{index}/name", "A column name")
            if used.setdefault(fold(name), index) != index:
                raise _wrong(f"/columns/{index}/name", f"Two columns are named {name[:64]}")
    for index, (name, value) in enumerate(columns):
        if name is None:
            base = name = _suggested(value, index)
            number = 2
            while fold(name) in used or fold(name) in view_sql.RESERVED:
                name, number = f"{base}{number}", number + 1
            used[fold(name)] = index
        named.append(dict(name=name, value=value))
    filters = checker.condition(steps["filters"], "/filters", ROWS) if steps.get("filters") is not None else None
    summarize = checker.fields(steps.get("summarize") or {}, "/summarize", (), ("group", "filters"))
    group = []
    for index, value in checker.entries(summarize.get("group", []), "/summarize/group"):
        path = f"/summarize/group/{index}"
        value = checker.ordered(value, path)
        if "total" in value or "expression" in value and _total(checker.reader(value["expression"], path)[1]) is not None:
            raise _wrong(path, "Rows cannot be grouped by a total")
        group.append(value)
    having = checker.condition(summarize["filters"], "/summarize/filters") if summarize.get("filters") is not None else None
    if having is not None and not group:
        raise _wrong("/summarize/filters", "A filter on summarized values needs a column to group by")
    sort = []
    for index, term in checker.entries(steps.get("sort") or [], "/sort"):
        path = f"/sort/{index}"
        checker.fields(term, path, ("column",) if isinstance(term, dict) and "column" in term else ("value",), ("direction", "empty"))
        if "column" in term:
            place = next((place for place, column in enumerate(named) if isinstance(term["column"], str)
                          and fold(column["name"]) == fold(term["column"])), None)
            if place is None:
                raise _wrong(path + "/column", f"The view shows no column {str(term['column'])[:64]}")
            found = dict(column=named[place]["name"])
        else:
            value = checker.ordered(term["value"], path + "/value")
            found = _shown(value, named) or dict(value=value)
        direction = checker.choice(term.get("direction", "asc"), path + "/direction", ("asc", "desc"))
        empty = "first" if direction == "asc" else "last"  # As SQLite sorts
        sort.append(dict(found, direction=direction, empty=checker.choice(term.get("empty") or empty, path + "/empty", ("first", "last"))))
    limit = steps.get("limit")
    if limit is not None and (type(limit) is not int or not 0 <= limit <= MAX_LIMIT):
        raise _wrong("/limit", "The number of rows is a whole number")
    return dict(data=data, joins=joins, columns=named, distinct=checker.flag(steps.get("distinct", False), "/distinct"), filters=filters,
                summarize=dict(group=group, filters=having), sort=sort, limit=limit)


def _suggested(value, index):
    """Return a name for a column that the client gave none."""
    if "column" in value:
        return value["column"]
    if "total" not in value:
        return f"Column{index + 1}"
    inner = value["value"] or {}
    return TOTALS[value["total"]] + (f" of {inner['column']}" if "column" in inner else "")


def _bare(column):
    """Whether a result column needs no AS."""
    return column["value"].get("column") == column["name"]


def _shown(value, columns):
    """Return the result column with this value, as a sort step names it, or None."""
    found = [column for column in columns if column["value"] == value]
    return dict(column=min(found, key=lambda column: not _bare(column))["name"]) if found else None


# --- Writing --------------------------------------------------------------------------------------------------------

def _value(value, show):
    """Return the SQL of a value. ``show`` writes a column."""
    if "column" in value:
        return show(value["of"], value["column"])
    if "text" in value:
        return _text(value["text"])
    if "number" in value:
        return value["number"]
    if "total" in value:
        inner = "*" if value["value"] is None else _value(value["value"], show)
        return f"{value['total']}({'DISTINCT ' if value.get('distinct') else ''}{inner})"
    return _expression(value["expression"], show)


def _parsed(text):
    parser = view_sql.Parser(text)
    return parser, parser.expression()


def _expression(text, show):
    """Return the text of an expression with its columns as ``show`` writes them."""
    parser, node = _parsed(text)
    edits = [(parser.tokens[column.first].start, parser.tokens[column.last].end,
              show(parser.tokens[column.extra[0]].name(), parser.tokens[column.extra[1]].name()))
             for column in _columns(node) if column.extra[0] is not None]
    return view_sql._apply(text, edits)


def _operand(value, show):
    """Return the SQL of one side of a comparison, in parentheses when it binds more weakly."""
    text = _value(value, show)
    if "expression" in value:
        parser, node = _parsed(value["expression"])
        if _operator(parser.tokens, node) is not None:
            return f"({text})"
    return text


def _condition(condition, show, inside=False):
    """Return the SQL of a condition. ``inside`` tells that it stands in a group or behind NOT."""
    kind = next(iter(condition))
    if kind in ("all", "any"):
        text = (" AND " if kind == "all" else " OR ").join(_condition(entry, show, True) for entry in condition[kind])
        return f"({text})" if inside else text
    if kind == "not":
        text = _condition(condition[kind], show)
        return f"NOT ({text})"
    if kind == "expression":
        return _expression(condition[kind], show)
    test = condition["test"]
    word, plain = "NOT " if test in _NEGATED else "", _NEGATED.get(test, test)
    left = _operand(condition["value"], show)
    if plain in ("is_null", "is_not_null"):
        return f"{left} IS {'NOT ' if plain == 'is_not_null' else ''}NULL"
    if plain in _LISTS:
        values = [(_operand if plain == "between" else _value)(entry, show) for entry in condition["to"]]
        return f"{left} {word}BETWEEN {values[0]} AND {values[1]}" if plain == "between" else f"{left} {word}IN ({', '.join(values)})"
    if plain in TESTS:
        return f"{left} {TESTS[plain]} {_operand(condition['to'], show)}"
    pattern, escape = _search(plain, condition["to"]["text"]) if plain in SEARCHES else (None, condition.get("escape"))
    text = _text(pattern) if pattern is not None else _operand(condition["to"], show)
    return f"{left} {word}LIKE {text}" + (f" ESCAPE {_text(escape)}" if escape is not None else "")


def joined(steps, count=None):
    """Return the lines of the FROM clause with the first ``count`` tables."""
    names = [_name(entry["relation"]) + ("" if entry["alias"] == entry["relation"] else f" {_name(entry['alias'])}") for entry in steps["data"]]
    return [f"FROM {names[0]}"] + [f"{KEEPS[join['keep']]} {name} ON {on(join['keys'])}" for name, join in zip(names[1:count], steps["joins"])]


def on(keys):
    return " AND ".join(" = ".join(_full(key[side]["of"], key[side]["column"]) for side in ("left", "right")) for key in keys)


def write(steps):
    """Return the SQL of normalized steps, and the start, end and path of each part of it."""
    parts, length, spans = [], 0, []

    def add(text, path=None):
        nonlocal length
        if path is not None:
            spans.append((length, length + len(text), path))
        parts.append(text)
        length += len(text)

    def lines(word, condition, path):
        entries = condition["all"] if "all" in condition else [condition]
        for index, entry in enumerate(entries):
            add(f"\n{word} " if index == 0 else "\n  AND ")
            add(_condition(entry, show, len(entries) > 1), f"{path}/all/{index}" if len(entries) > 1 else path)
    one = len(steps["data"]) == 1
    renamed = {fold(column["name"]) for column in steps["columns"] if not _bare(column)}

    def show(of, column):
        return _name(column) if one else _full(of, column)

    def sorted_by(of, column):  # In ORDER BY, the name of a result column goes before a column of the table.
        return _full(of, column) if fold(column) in renamed else show(of, column)
    fields = [_value(column["value"], show) + ("" if _bare(column) else f" AS {_name(column['name'])}") for column in steps["columns"]]
    wide = sum(map(len, fields)) + 2 * len(fields) > MAX_LINE
    add("SELECT DISTINCT" if steps["distinct"] else "SELECT")
    for index, field in enumerate(fields):
        add(("\n  " if wide else " ") if index == 0 else ",\n  " if wide else ", ")
        add(field, f"/columns/{index}")
    for index, line in enumerate(joined(steps)):
        add("\n")
        add(line, f"/joins/{index - 1}" if index else "/data/0")
    if steps["filters"] is not None:
        lines("WHERE", steps["filters"], "/filters")
    for index, value in enumerate(steps["summarize"]["group"]):
        add(", " if index else "\nGROUP BY ")
        add(_value(value, show), f"/summarize/group/{index}")
    if steps["summarize"]["filters"] is not None:
        lines("HAVING", steps["summarize"]["filters"], "/summarize/filters")
    shown = {column["name"]: column for column in steps["columns"]}
    for index, term in enumerate(steps["sort"]):
        add(", " if index else "\nORDER BY ")
        column = shown[term["column"]] if "column" in term else None
        text = _name(column["name"]) if column is not None and not _bare(column) else _value((column or term)["value"], sorted_by)
        default = "first" if term["direction"] == "asc" else "last"
        add(text + (" DESC" if term["direction"] == "desc" else "") + (f" NULLS {term['empty'].upper()}" if term["empty"] != default else ""),
            f"/sort/{index}")
    if steps["limit"] is not None:
        add("\nLIMIT ")
        add(str(steps["limit"]), "/limit")
    return "".join(parts), spans


# --- Reading a SELECT -----------------------------------------------------------------------------------------------

def read(analysis, names):
    """Return the steps of an analysed SELECT and the list of what the wizard cannot show. ``names`` are its result names.

    A star is skipped: the caller expands it first when nothing else is in the way."""
    query, tokens = analysis.query, analysis.tokens
    refs = {ref.at: ref for ref in analysis.refs if ref.join is None}
    core, aliases, shown = query.cores[0], {}, []  # The alias of each binding, and the result columns

    def find(node):
        ref = refs[node.extra[1]]
        return shown[ref.alias[0]]["value"] if ref.alias is not None else (aliases[id(ref.binding)], ref.column.name)
    reader = Reader(analysis.parser, find)
    problem = reader.problem
    if query.ctes:
        problem("The wizard does not show WITH queries", query.first)
    for op, other in zip(query.ops, query.cores[1:]):
        problem(f"The wizard shows one SELECT. {op} combines two", other.first - len(op.split()), other.first - 1)
    if core.values is not None:
        problem("The wizard does not show VALUES", core.first)
    if core.values is None and not core.items:
        problem("The wizard needs a FROM clause", core.first)
    data, joins = [], []
    for binding, item in zip(core.scope.bindings, core.items):
        name = tokens[binding.at].name() if binding.at is not None else ""
        if binding.relation is None:
            problem("The wizard does not show a WITH query as data" if item.query is None else
                    "The wizard does not show a SELECT in FROM. Save it as a view and read that", item.first, item.last)
        else:
            name = binding.relation["name"] if fold(name) == fold(binding.relation["name"]) else name
            data.append(dict(relation=binding.relation["name"], alias=name))
        aliases[id(binding)] = name
        if item.join is not None:
            joins.append(dict(keep="all_left" if item.join == "LEFT" else "matching", keys=_keys(analysis, item, binding, aliases, reader)))

    def checked(node, turn):
        return turn(node) if reader.shown(node) and not reader.problems else None
    for index, result in enumerate(core.results):
        value = checked(result.expr, reader.value) if result.star is None else None
        shown.append(dict(name=names[index] if index < len(names) else "", value=value or dict(text="")))
    filters = checked(core.where, reader.condition) if core.where is not None else None
    group = []
    for node in core.group:
        place = _place(node, tokens)
        group.append(shown[place]["value"] if place is not None and place < len(shown) else checked(node, reader.value))
    having = checked(core.having, reader.condition) if core.having is not None else None
    sort = []
    for node in query.order:
        place, simple = _place(node, tokens), _simple(node)
        ref = refs.get(simple.extra[1]) if simple.kind == "column" else None
        value = None
        if ref is not None and ref.alias is not None:
            place = ref.alias[0]
        elif place is None:
            value = checked(node, reader.value)
        after = tokens[node.last + 1:node.last + 4]
        down = after[0].key == "DESC"
        at = 1 if after[0].key in ("ASC", "DESC") else 0
        empty = after[at + 1].key.lower() if after[at].key == "NULLS" else "last" if down else "first"
        found = dict(column=shown[place]["name"]) if place is not None and place < len(shown) else _shown(value, shown) or dict(value=value)
        sort.append(dict(found, direction="desc" if down else "asc", empty=empty))
    limit = None
    if query.limits:
        token = tokens[query.limits[0].first]
        if query.limits[0].kind != "literal" or not token.text.isdigit():
            problem("The wizard needs a whole number after LIMIT", query.limits[0].first, query.limits[0].last)
        elif len(query.limits) == 2:
            problem("The wizard does not skip rows with OFFSET", query.limits[1].first, query.limits[1].last)
        else:
            limit = int(token.text)
    for at, token in enumerate(tokens):
        if token.key == "WINDOW" and not any(found["position"] <= token.start < found["end"] for found in reader.problems):
            problem("The wizard does not show WINDOW", at)
    if reader.problems:
        return None, sorted(reader.problems, key=lambda found: found["position"])
    return dict(data=data, joins=joins, columns=shown, distinct=core.distinct, filters=filters, summarize=dict(group=group, filters=having),
                sort=sort, limit=limit), []


def _place(node, tokens):
    """Return which result column a number in GROUP BY or ORDER BY stands for, or None."""
    node = _simple(node)
    text = tokens[node.first].text
    return int(text) - 1 if node.kind == "literal" and tokens[node.first].kind == "number" and text.isdigit() else None


def _keys(analysis, item, binding, aliases, reader):
    """Return the pairs of columns that a join compares, or note why there are none."""
    def pair(refs):
        return {side: dict(of=aliases[id(ref.binding)], column=ref.column.name) for side, ref in zip(("left", "right"), refs)}
    if item.join == "CROSS" or item.on is None and item.using is None:
        reader.problem("The wizard does not show CROSS JOIN" if item.join == "CROSS" else
                       "The wizard connects data with JOIN ... ON or JOIN ... USING. There is no such condition here", item.first, item.last)
        return []
    if item.using is not None:
        return [pair([ref for ref in analysis.refs if ref.join is item and ref.at == at]) for at in item.using]
    refs, keys, waiting = {ref.at: ref for ref in analysis.refs if ref.join is None}, [], [item.on]
    while waiting:
        node = _simple(waiting.pop(0))
        operator = _operator(analysis.tokens, node)
        if operator == "AND":
            waiting[:0] = node.kids
            continue
        sides = [refs[kid.extra[1]] for kid in map(_simple, node.kids) if kid.kind == "column"] if operator in ("=", "==") else []
        own = [ref.binding is binding for ref in sides if id(ref.binding) in aliases]  # Not the name of a result column
        if sorted(own) == [False, True]:
            keys.append(pair(sides))
        else:
            reader.problem("The wizard joins where a column of the new data equals a column of the data before it", node.first, node.last)
    return keys


# --- Answers to clients ---------------------------------------------------------------------------------------------

NAME = "Steps"  # Nothing is saved, so the name of the view plays no part.
UNSURE = "DataHorizon could write this SQL from steps, but cannot show that it would return the same rows"


def convert(book, request):
    """Return the SQL of steps, or the steps of SQL and what the wizard cannot show. Nothing is saved, and no row is read."""
    require(isinstance(request, dict) and set(request) in ({"expected_state", "sql"}, {"expected_state", "steps"}), "INVALID_ARGUMENT",
            "Give expected_state with either sql or steps")
    check = saved_views.deadline_check(time.monotonic() + saved_views.COMPILE_SECONDS)
    snapshot = saved_views._snapshot(book, request["expected_state"])
    catalog = saved_views.by_name(snapshot["catalog"])
    try:
        if "steps" in request:
            steps, sql, view, warnings = from_steps(request["steps"], catalog, check)
            found = dict(fits=True, steps=steps, sql=sql, loses=[], problems=[])
        else:
            found, view, warnings = from_sql(request["sql"], catalog, snapshot, check)
    except RecursionError:
        raise view_sql.invalid(f"The SQL or a condition is nested more than {view_sql.MAX_DEPTH} levels deep") from None
    warnings = [*warnings, *(_unclear(found["steps"]) if found["fits"] else ())]
    totals = [index for index, column in enumerate(found["steps"]["columns"]) if _totals(column["value"])[0]] if found["fits"] else []
    return dict(state=request["expected_state"], **found, totals=totals, counts_rows=bool(found["fits"] and counts_rows(found["steps"])), columns=[column["name"] for column in view["columns"]],
                reads=saved_views._reads(view, snapshot["catalog"]), warnings=warnings)


def from_steps(steps, catalog, check):
    """Return the steps in their one form, their SQL, the definition of its view and its warnings."""
    steps = normalize(steps, catalog)
    sql, spans = write(steps)
    try:
        view, warnings = saved_views.define(NAME, sql, catalog, check)
    except EngineError as error:  # Say which step it is, and show the SQL that the position belongs to.
        at = error.body.get("position")
        path = next((path for start, end, path in spans if at is not None and start <= at < end), None)
        error.body.update(sql=sql, **({"path": path} if path is not None else {}))
        raise
    if _again(view, catalog) != steps:
        raise EngineError("INVALID_STEPS", "These steps cannot be written as SQL that gives the same steps again", 409, sql=sql)
    return steps, sql, view, warnings


def from_sql(sql, catalog, snapshot, check):
    """Return what the wizard makes of a SELECT, the definition of its view and its warnings. The text is never changed."""
    before = len(sql) - len(sql.lstrip("\ufeff").lstrip()) if isinstance(sql, str) else 0
    try:
        view, warnings = saved_views.define(NAME, sql, catalog, check)
    except EngineError as error:
        if "position" in error.body:
            error.body["position"] += before
        raise
    text = statement(sql.removeprefix("\ufeff")).strip()
    analysis = view_sql.analyse(text, catalog)
    _, problems = read(analysis, [])
    steps = written = None
    if not problems:
        try:
            steps = _again(view, catalog)
            written, _ = write(steps)
            other, _ = saved_views.define(NAME, written, catalog, check)
            one, two = saved_views.compile_whole(snapshot, snapshot["views"], [view["sql"], written], check)
            if (one, view["columns"], view["dependencies"]) != (two, other["columns"], other["dependencies"]) or _again(other, catalog) != steps:
                problems = [UNSURE]
        except EngineError as error:
            if error.body["code"] in ("TIMEOUT", "CANCELLED"):
                raise
            problems = [error.body["message"]]
        problems = [dict(message=message, position=0, end=len(text)) for message in problems]
    problems = [dict(found, position=found["position"] + before, end=found["end"] + before) for found in problems]
    if problems:
        return dict(fits=False, steps=None, sql=None, loses=[], problems=problems), view, warnings
    gaps = [text[one.end:two.start] for one, two in zip([view_sql.Token("", "", 0, 0), *analysis.tokens], analysis.tokens)]
    loses = [name for name, lost in (("comments", any("--" in gap or "/*" in gap for gap in gaps)), ("star", bool(analysis.stars)),
                                     ("layout", text != written)) if lost]
    return dict(fits=True, steps=steps, sql=written, loses=loses, problems=[]), view, warnings


def _again(view, catalog):
    """Return the steps of a definition whose SQL fits."""
    steps, problems = read(view_sql.analyse(view["sql"], catalog), [column["name"] for column in view["columns"]])
    require(not problems, "INVALID_STEPS", problems[0]["message"] if problems else "", 409)
    return normalize(steps, catalog)


# --- Totals ---------------------------------------------------------------------------------------------------------

def _values(part):
    """Yield every value and expression in a condition, or in a list of values."""
    if isinstance(part, list):
        for entry in part:
            yield from _values(entry)
    elif part is not None and "test" in part:
        yield from _values([part["value"], part.get("to")])
    elif part is not None and next(iter(part)) in ("all", "any", "not"):
        yield from _values(next(iter(part.values())))
    elif part is not None:
        yield part


def _counts(name, distinct):
    """Whether a total changes when a join repeats its rows. The smallest value and the number of different values do not."""
    return not distinct and name not in ("min", "max")


def _totals(value):
    """Return the names of the totals in a value, whether one of them counts repeated rows, the columns inside those that do, and
    the columns outside every total."""
    names, counts, inside, outside = [], False, [], []
    if "column" in value:
        outside.append(value)
    elif "total" in value:
        names.append(value["total"])
        counts = _counts(value["total"], value.get("distinct"))
        inside += _totals(value["value"])[3] if counts and value["value"] is not None else []
    elif "expression" in value:
        parser, node = _parsed(value["expression"])

        def visit(node, found):
            nonlocal counts
            if _total(node) is node:
                names.append(node.name)
                found = inside if _counts(node.name, node.distinct) else []
                counts = counts or found is inside
            if node.kind == "column" and node.extra[0] is not None:
                found.append(dict(of=parser.tokens[node.extra[0]].name(), column=parser.tokens[node.extra[1]].name()))
            for kid in node.kids:
                visit(kid, found)
        visit(node, outside)
    return names, counts, inside, outside


def _used(steps):
    """Return the values of a view that can hold a total, with what ``_totals`` finds in each."""
    values = [*(column["value"] for column in steps["columns"]), *_values(steps["summarize"]["filters"]),
              *(term["value"] for term in steps["sort"] if "value" in term)]
    return [(value, *_totals(value)) for value in values]


def totalled(steps):
    """Return the short names of the tables whose columns are in a total that counts repeated rows."""
    return {column["of"] for _, _, _, inside, _ in _used(steps) for column in inside}


def counts_rows(steps):
    """Whether a total of the view changes when a join repeats rows, or None without any total."""
    used = _used(steps)
    return any(counts for _, _, counts, _, _ in used) if any(names for _, names, _, _, _ in used) else None


def _unclear(steps):
    """Warn about columns that show the value of any one row of a group, because they are neither grouped nor summarized."""
    group, used = steps["summarize"]["group"], _used(steps)
    totals = [name for _, names, _, _, _ in used for name in names]
    if not group and not totals or totals in (["min"], ["max"]):  # SQLite takes the other values from the row with that one.
        return []
    names = [column["name"] for column, (value, _, _, _, outside) in zip(steps["columns"], used)
             if value not in group and any(entry not in group for entry in outside)]
    return [f"{saved_views._listed(names)} {'is' if len(names) == 1 else 'are'} neither grouped nor summarized. Each group shows the value of "
            "any one of its rows"] if names else []
