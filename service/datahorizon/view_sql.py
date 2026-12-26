# SPDX-License-Identifier: GPL-3.0-only
"""Read, check and rewrite the SQL of a saved view.

A saved view is read by every SQLite program from version 3.31, so its text may use only what that version supports. The
parser here accepts that SELECT grammar and nothing else: whatever it does not know is refused, with the replacement when
there is one that gives the same result. It keeps the position of every token, so a rewrite changes the names it has to
and leaves comments and formatting alone.

``analyse`` finds what every name refers to, by SQLite's own rules. Nothing relies on that alone: ``saved_views`` lets
SQLite compile the text before and after a change and compares the programs.
"""

import json
import re

from .engine import EngineError, require

MAX_DEPTH = 40
MAX_COLUMNS = 2000  # Result columns of one SELECT, as in SQLite
MAX_READS = 256  # Tables a view may read, counting those inside the views and WITH queries it uses each time

_TOKEN = re.compile(r"""
    (?P<space>(?:[ \t\n\f\r]+|--[^\n]*|/\*.*?\*/)+)
  | (?P<string>'(?:[^']|'')*')
  | (?P<quoted>"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\])
  | (?P<blob>[xX]'(?:[0-9a-fA-F]{2})*')
  | (?P<number>0[xX][0-9a-fA-F]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)
  | (?P<word>[A-Za-z_\x80-\U0010ffff][A-Za-z0-9_$\x80-\U0010ffff]*)
  | (?P<op>->>|->|\|\||<<|>>|<=|>=|<>|!=|==|[-+*/%&|<>=~(),.])""", re.VERBOSE | re.DOTALL)

# Every SQLite keyword, and those that SQLite also reads as a plain name.
_NAMES = frozenset("""ABORT ACTION AFTER ALWAYS ANALYZE ATTACH BEFORE CASCADE COLUMN CONFLICT CURRENT DATABASE DEFERRED DETACH
    DO EACH EXCLUSIVE FAIL FIRST FOLLOWING FOR GENERATED GROUPS IGNORE IMMEDIATE INITIALLY INSTEAD KEY LAST NO OF OTHERS
    PARTITION PLAN PRAGMA PRECEDING QUERY RANGE REINDEX RELEASE RENAME REPLACE RESTRICT ROW ROWS SAVEPOINT TEMP TEMPORARY TIES
    TRIGGER UNBOUNDED VACUUM VIEW VIRTUAL WITHOUT""".split())
_KEYWORDS = _NAMES | frozenset("""ADD ALL ALTER AND AS ASC AUTOINCREMENT BEGIN BETWEEN BY CASE CAST CHECK COLLATE COMMIT
    CONSTRAINT CREATE CROSS CURRENT_DATE CURRENT_TIME CURRENT_TIMESTAMP DEFAULT DEFERRABLE DELETE DESC DISTINCT DROP ELSE END
    ESCAPE EXCEPT EXCLUDE EXISTS EXPLAIN FILTER FOREIGN FROM FULL GLOB GROUP HAVING IF IN INDEX INDEXED INNER INSERT INTERSECT
    INTO IS ISNULL JOIN LEFT LIKE LIMIT MATCH MATERIALIZED NATURAL NOT NOTHING NOTNULL NULL NULLS OFFSET ON OR ORDER OUTER OVER
    PRIMARY RAISE RECURSIVE REFERENCES REGEXP RETURNING RIGHT ROLLBACK SELECT SET TABLE THEN TO TRANSACTION UNION UNIQUE UPDATE
    USING VALUES WHEN WHERE WINDOW WITH""".split())
_CALLABLE = frozenset(("LIKE", "GLOB", "REPLACE"))

# The accepted functions with their least and greatest number of arguments in SQLite 3.31.
_ANY = 127
FUNCTIONS = dict(
    abs=(1, 1), avg=(1, 1), coalesce=(2, _ANY), count=(0, 1), group_concat=(1, 2), ifnull=(2, 2), instr=(2, 2), length=(1, 1),
    like=(2, 3), glob=(2, 2), likelihood=(2, 2), likely=(1, 1), unlikely=(1, 1), lower=(1, 1), ltrim=(1, 2), max=(1, _ANY),
    min=(1, _ANY), nullif=(2, 2), printf=(1, _ANY), quote=(1, 1), replace=(3, 3), round=(1, 2), rtrim=(1, 2), substr=(2, 3),
    sum=(1, 1), total=(1, 1), trim=(1, 2), typeof=(1, 1), unicode=(1, 1), upper=(1, 1), hex=(1, 1), date=(0, _ANY),
    datetime=(0, _ANY), time=(0, _ANY), julianday=(0, _ANY), strftime=(1, _ANY), json=(1, 1), json_extract=(2, _ANY),
    json_array=(0, _ANY), json_object=(0, _ANY), json_valid=(1, 1), json_type=(1, 2), json_array_length=(1, 2),
    json_group_array=(1, 1), json_group_object=(2, 2), row_number=(0, 0), rank=(0, 0), dense_rank=(0, 0), percent_rank=(0, 0),
    cume_dist=(0, 0), ntile=(1, 1), lag=(1, 3), lead=(1, 3), first_value=(1, 1), last_value=(1, 1), nth_value=(2, 2))
# Functions that newer versions have: the version, and what gives the same result.
NEWER = {
    "iif": ("3.32", "Use CASE"), "if": ("3.48", "Use CASE"), "substring": ("3.34", "Use substr()"),
    "format": ("3.38", "Use printf()"), "unixepoch": ("3.38", "Use CAST(strftime('%s', x) AS INTEGER)"),
    "sign": ("3.35", "For numbers, use CASE"), "unhex": ("3.41", None), "timediff": ("3.43", None),
    "string_agg": ("3.44", "Use group_concat()"), "concat": ("3.44", "Use || with coalesce()"), "concat_ws": ("3.44", None),
    "octet_length": ("3.43", None)}
_JSON_MAKERS = frozenset(("json", "json_array", "json_object", "json_extract", "json_group_array", "json_group_object"))
_JSON_BUILDERS = frozenset(("json_array", "json_object", "json_group_array", "json_group_object"))
_PASSING = frozenset(("coalesce", "ifnull", "nullif", "max", "min", "likely", "unlikely", "likelihood", "lag", "lead",
                      "first_value", "last_value", "nth_value"))
_DATES = frozenset(("date", "time", "datetime", "julianday", "strftime"))
_DECIMAL = frozenset(("sum", "total", "avg"))
_TOTALS = _DECIMAL | {"count", "group_concat", "json_group_array", "json_group_object"}
_MODIFIER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?\s+(?:day|hour|minute|second|month|year)s?|[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2}"
                       r"(?:\.[0-9]+)?)?|start of (?:month|year|day)|weekday [0-6]|unixepoch|localtime|utc", re.ASCII)
_DATE = re.compile(r"(?:([0-9]{4})-([0-9]{2})-([0-9]{2}))?(?:(?:(?<=.)[ T]\s*|^)([0-9]{2}):([0-9]{2})(?::([0-9]{2})(\.[0-9]+)?)?"
                   r"\s*(?:[+-][0-9]{2}:[0-9]{2}|[zZ])?)?", re.ASCII)
_USES = dict(shown="shows", calculated="calculates with", filtered="filters by", joined="joins on", grouped="groups by",
             sorted="sorts by", used="uses")


_LOWER = {ord(letter): letter.lower() for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


# SQLite does not let a column of a view or subquery have these names. It silently gives the column another one, and reads
# "True" as a text.
RESERVED = frozenset({"true", "false"})


def fold(name):
    """Return a name as SQLite compares it: only A to Z lose their case."""
    return name.lower() if name.isascii() else name.translate(_LOWER)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


class Token:
    __slots__ = ("kind", "text", "start", "end", "key")

    def __init__(self, kind, text, start, end):
        self.kind, self.text, self.start, self.end = kind, text, start, end
        self.key = text.upper() if kind == "word" else text if kind == "op" else None

    def name(self):
        """Return the identifier or text without its quotes."""
        if self.kind in ("quoted", "string"):
            mark = self.text[0]
            return self.text[1:-1] if mark == "[" else self.text[1:-1].replace(mark * 2, mark)
        return self.text


def invalid(message, token=None, **details):
    if token is not None:
        details["position"] = token.start
    return EngineError("INVALID_SQL", message, 409, **details)


def unportable(item, token, needs=None, instead=None, why=None, **details):
    """Return the refusal of something that not every supported SQLite version runs in the same way."""
    text = f"{item} cannot be used in a saved view"
    text += f": it needs SQLite {needs}, and a saved view must run on 3.31" if needs else f": {why}" if why else ""
    text += f". {instead}" if instead else ""
    if instead is None:
        text += ". A saved query can use it, because it runs only inside DataHorizon"
    return EngineError("VIEW_NOT_PORTABLE", text, 409, item=item, position=token.start, **details)


def tokenize(sql):
    tokens, at = [], 0
    for match in _TOKEN.finditer(sql):
        if match.start() != at:
            break
        at = match.end()
        if match.lastgroup != "space":
            tokens.append(Token(match.lastgroup, match.group(), match.start(), at))
            if len(tokens) > 1 and tokens[-1].kind == "word" and tokens[-2].kind == "number" and tokens[-2].end == match.start():
                raise invalid(f"{tokens[-2].text}{tokens[-1].text} is not a number", tokens[-2])
    if at != len(sql):
        what = "Parameters are not possible in a view. Use a saved query" if sql[at] in "?:@$" else (
            "Unterminated text, name or comment" if sql[at] in "'\"`[/" else f"Unexpected character {sql[at]}")
        raise EngineError("INVALID_SQL", what, 409, position=at)
    return tokens


class Node:
    """An expression. ``first`` and ``last`` are the positions of its tokens."""
    __slots__ = ("kind", "first", "last", "kids", "name", "query", "column", "extra", "window", "distinct")

    def __init__(self, kind, first, last, kids=(), name=None, query=None, extra=None):
        self.kind, self.first, self.last, self.kids, self.name, self.query = kind, first, last, list(kids), name, query
        self.column, self.extra, self.window, self.distinct = None, extra, False, False


class Result:
    __slots__ = ("first", "last", "expr", "star", "alias")


class Item:
    """One table or subquery of a FROM clause."""
    __slots__ = ("first", "last", "name", "query", "alias", "join", "on", "using", "using_at")


class Core:
    __slots__ = ("first", "distinct", "results", "items", "where", "group", "having", "windows", "values", "scope", "after_items")


class Query:
    __slots__ = ("first", "last", "ctes", "recursive", "cores", "ops", "order", "limits")


class Parser:
    def __init__(self, sql):
        self.sql, self.tokens, self.at, self.depth = sql, tokenize(sql), 0, 0
        self.tokens.append(Token("end", "", len(sql), len(sql)))

    # --- Tokens ---

    @property
    def token(self):
        return self.tokens[self.at]

    def key(self, ahead=0):
        return self.tokens[min(self.at + ahead, len(self.tokens) - 1)].key

    def take(self, *keys):
        if self.token.key in keys and self.token.key is not None:
            self.at += 1
            return True
        return False

    def expect(self, *keys):
        for key in keys:
            if not self.take(key):
                raise self.unexpected(f"{key} expected")

    def unexpected(self, wanted):
        found = self.token.text or "the end"
        return invalid(f"{wanted} before {found[:40]}", self.token)

    def text(self, first, last):
        return self.sql[self.tokens[first].start:self.tokens[last].end]

    def identifier(self, what="A name"):
        token = self.token
        if token.kind == "quoted" or token.kind == "word" and (token.key not in _KEYWORDS or token.key in _NAMES):
            self.at += 1
            return self.at - 1
        raise self.unexpected(f"{what} expected")

    def alias(self):
        """Return the position of an alias, or None."""
        if self.take("AS"):
            if self.token.kind == "string":
                self.at += 1
                return self.at - 1
            return self.identifier("An alias")
        if self.token.kind in ("quoted", "string") or self.token.kind == "word" and self.token.key not in _KEYWORDS:
            self.at += 1
            return self.at - 1
        return None

    def nested(self, parse):
        """Parse one level deeper, within a limit that keeps Python's stack small."""
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise invalid(f"The SQL is nested more than {MAX_DEPTH} levels deep", self.token)
        try:
            return parse()
        finally:
            self.depth -= 1

    # --- Statements ---

    def statement(self):
        query = self.nested(self.query)
        if self.token.kind != "end":
            raise self.unexpected("The end of the SELECT expected")
        return query

    def query(self):
        query = Query()
        query.first, query.ctes, query.recursive = self.at, [], False
        if self.take("WITH"):
            query.recursive = self.take("RECURSIVE")
            while True:
                name, columns = self.identifier("The name of a WITH query"), None
                if self.take("("):
                    columns = [self.identifier("A column name")]
                    while self.take(","):
                        columns.append(self.identifier("A column name"))
                    self.expect(")")
                self.expect("AS")
                if self.key() == "MATERIALIZED" or self.key() == "NOT" and self.key(1) == "MATERIALIZED":
                    raise unportable("MATERIALIZED", self.token, "3.35", "Leave out the hint")
                self.expect("(")
                query.ctes.append((name, columns, self.nested(self.query)))
                self.expect(")")
                if not self.take(","):
                    break
        query.cores, query.ops = [self.core()], []
        while self.key() in ("UNION", "INTERSECT", "EXCEPT"):
            op = self.token.key
            self.at += 1
            query.ops.append(op + " ALL" if op == "UNION" and self.take("ALL") else op)
            query.cores.append(self.core())
        query.order = self.order() if self.key() == "ORDER" else []
        query.limits = []
        if self.take("LIMIT"):
            query.limits.append(self.expression())
            if self.take("OFFSET") or self.take(","):
                query.limits.append(self.expression())
        query.last = self.at - 1
        return query

    def order(self):
        self.expect("ORDER", "BY")
        terms = []
        while True:
            terms.append(self.expression())
            self.take("ASC") or self.take("DESC")
            if self.take("NULLS") and not self.take("FIRST"):
                self.expect("LAST")
            if not self.take(","):
                return terms

    def expressions(self):
        items = [self.expression()]
        while self.take(","):
            items.append(self.expression())
        return items

    def core(self):
        core = Core()
        core.first, core.distinct, core.results, core.items, core.where, core.group = self.at, False, [], [], None, []
        core.having, core.windows, core.values, core.scope = None, [], None, None
        if self.take("VALUES"):
            core.values = []
            while True:
                self.expect("(")
                core.values.append(self.expressions())
                self.expect(")")
                if not self.take(","):
                    break
            core.after_items = self.at
            return core
        self.expect("SELECT")
        core.distinct = self.take("DISTINCT")
        if not core.distinct:
            self.take("ALL")
        while True:
            core.results.append(self.result())
            if not self.take(","):
                break
        if self.take("FROM"):
            core.items.append(self.item(None))
            while (join := self.join()) is not None:
                core.items.append(self.item(join))
        core.after_items = self.at
        if self.take("WHERE"):
            core.where = self.expression()
        if self.take("GROUP"):
            self.expect("BY")
            core.group = self.expressions()
        if self.key() == "HAVING":
            if not core.group:
                raise unportable("HAVING without GROUP BY", self.token, "3.39", "Test the total in an outer SELECT with WHERE")
            self.at += 1
            core.having = self.expression()
        if self.take("WINDOW"):
            while True:
                self.identifier("A window name")
                self.expect("AS")
                core.windows += self.window()
                if not self.take(","):
                    break
        return core

    def result(self):
        result = Result()
        result.first, result.expr, result.star, result.alias = self.at, None, None, None
        if self.take("*"):
            result.star = ()
        elif self.key(1) == "." and self.key(2) == "*":
            result.star = (self.identifier("A table name"),)
            self.at += 2
        else:
            result.expr = self.expression()
            result.last = self.at - 1
            result.alias = self.alias()
            return result
        result.last = self.at - 1
        return result

    def join(self):
        """Return the kind of the next join, or None after the last one."""
        token = self.token
        if self.take(","):
            return ","
        if self.key() == "NATURAL":
            raise unportable("NATURAL JOIN", token, why="its conditions change when a table gets a column",
                             instead="Use JOIN ... USING with the shared names listed")
        if self.key() in ("RIGHT", "FULL"):
            raise self.outer_join(token)
        if self.take("LEFT"):
            self.take("OUTER")
            self.expect("JOIN")
            return "LEFT"
        if self.take("INNER") or self.take("CROSS"):
            kind = self.tokens[self.at - 1].key
            self.expect("JOIN")
            return kind
        return "JOIN" if self.take("JOIN") else None

    def outer_join(self, token):
        if token.key == "RIGHT":
            return unportable("RIGHT JOIN", token, "3.39", "Use LEFT JOIN with the two sides swapped. Earlier joins move into a "
                              "subquery")
        return unportable("FULL JOIN", token, "3.39", "Join both ways with LEFT JOIN and UNION ALL, and keep only the unmatched "
                          "rows of the second SELECT")

    def item(self, join):
        item = Item()
        item.first, item.join, item.name, item.query, item.on, item.using, item.using_at = self.at, join, None, None, None, None, None
        if self.take("("):
            if self.key() not in ("SELECT", "WITH", "VALUES"):
                raise invalid("Write the joins without parentheses, or as a subquery with a name", self.token)
            item.query = self.nested(self.query)
            self.expect(")")
        else:
            item.name = self.identifier("A table, source or view")
            if self.key() == ".":
                raise invalid("Use the plain name of a table, source or view", self.token)
            if self.key() == "(":
                raise unportable(f"{self.tokens[item.name].text}() as a table", self.tokens[item.name],
                                 why="its result depends on how the reader was built")
        item.alias = self.alias()
        if self.key() == "INDEXED" or self.key() == "NOT" and self.key(1) == "INDEXED":
            raise invalid("Leave out INDEXED. SQLite chooses the index", self.token)
        if join is not None and self.take("ON"):
            item.on = self.expression()
        elif join is not None and self.key() == "USING":
            start = self.at
            self.expect("USING", "(")
            item.using = [self.identifier("A column name")]
            while self.take(","):
                item.using.append(self.identifier("A column name"))
            self.expect(")")
            item.using_at = start, self.at - 1
        item.last = self.at - 1
        return item

    # --- Expressions, from the weakest operator to the strongest ---

    def expression(self):
        return self.nested(self.disjunction)

    def chain(self, operand, *keys, kind="op"):
        node = operand()
        while self.key() in keys:
            self.at += 1
            right = operand()
            node = Node(kind, node.first, right.last, (node, right))
        return node

    def disjunction(self):
        return self.chain(lambda: self.chain(self.negation, "AND"), "OR")

    def negation(self):
        if self.key() == "NOT" and self.key(1) != "EXISTS":
            first = self.at
            self.at += 1
            kid = self.nested(self.negation)
            return Node("op", first, kid.last, (kid,))
        return self.equality()

    def equality(self):
        node = self.comparison()
        while True:
            start, key = self.at, self.key()
            if key in ("=", "==", "!=", "<>"):
                self.at += 1
                right = self.comparison()
                node = Node("compare", node.first, right.last, (node, right))
                continue
            if key == "IS":
                self.at += 1
                self.take("NOT")
                if self.key() == "DISTINCT" and self.key(1) == "FROM":
                    word = "IS" if self.key(-1) == "NOT" else "IS NOT"
                    raise unportable("IS DISTINCT FROM" if word == "IS NOT" else "IS NOT DISTINCT FROM", self.tokens[start], "3.39",
                                     f"Use {word}")
                right = self.comparison()
                missing = right.kind == "literal" and self.tokens[right.first].key == "NULL"
                node = Node("op" if missing else "compare", node.first, right.last, (node, right))
                continue
            if key in ("ISNULL", "NOTNULL"):
                self.at += 1
                node = Node("op", node.first, start, (node,))
                continue
            if key == "NOT":
                self.at += 1
                if self.take("NULL"):
                    node = Node("op", node.first, self.at - 1, (node,))
                    continue
                if self.key() not in ("IN", "LIKE", "GLOB", "REGEXP", "MATCH", "BETWEEN"):
                    raise self.unexpected("IN, LIKE, GLOB or BETWEEN expected")
            if self.take("BETWEEN"):
                low = self.comparison()
                self.expect("AND")
                high = self.comparison()
                node = Node("compare", node.first, high.last, (node, low, high))
            elif self.take("IN"):
                node = self.contained(node)
            elif self.take("LIKE") or self.take("GLOB"):
                kids = [node, self.comparison()]
                if self.take("ESCAPE"):
                    kids.append(self.comparison())
                node = Node("compare", node.first, self.at - 1, kids)
            elif self.key() in ("REGEXP", "MATCH"):
                raise unportable(self.key(), self.token, why="SQLite has no built-in function for it")
            else:
                return node

    def contained(self, node):
        if self.key() != "(":
            raise invalid("After IN, write a list or a SELECT in parentheses", self.token)
        self.at += 1
        if self.key() in ("SELECT", "WITH", "VALUES"):
            query = self.nested(self.query)
            self.expect(")")
            return Node("compare", node.first, self.at - 1, (node,), query=query)
        kids = [node] + ([] if self.key() == ")" else self.expressions())
        self.expect(")")
        return Node("compare", node.first, self.at - 1, kids)

    def comparison(self):
        return self.chain(self.bits, "<", "<=", ">", ">=", kind="compare")

    def bits(self):
        return self.chain(lambda: self.chain(lambda: self.chain(self.joined, "*", "/", "%"), "+", "-"), "&", "|", "<<", ">>")

    def joined(self):
        node = self.collated()
        while self.key() in ("||", "->", "->>"):
            if self.key() == "->>":
                raise unportable("->>", self.token, "3.38", "Use json_extract() with a full path such as '$.name'")
            if self.key() == "->":
                raise unportable("->", self.token, "3.38")
            self.at += 1
            right = self.collated()
            node = Node("op", node.first, right.last, (node, right))
        return node

    def collated(self):
        node = self.unary()
        while self.take("COLLATE"):
            name = self.tokens[self.identifier("A collation")]
            if fold(name.name()) not in ("binary", "nocase", "rtrim"):
                raise unportable(f"COLLATE {name.text}", name, why="only BINARY, NOCASE and RTRIM exist in every SQLite")
            node = Node("op", node.first, self.at - 1, (node,))
        return node

    def unary(self):
        first = self.at
        if self.take("-", "+", "~"):
            kid = self.nested(self.unary)
            return Node("op", first, kid.last, (kid,))
        if self.key() == "NOT" and self.key(1) != "EXISTS":
            return self.negation()
        return self.primary()

    def primary(self):
        first, token, key = self.at, self.token, self.key()
        if token.kind in ("string", "number", "blob"):
            self.at += 1
            return Node("literal", first, first)
        if key in ("NULL", "CURRENT_DATE", "CURRENT_TIME", "CURRENT_TIMESTAMP"):
            self.at += 1
            return Node("literal", first, first)
        if key == "NOT" or key == "EXISTS":
            self.take("NOT")
            self.expect("EXISTS", "(")
            query = self.nested(self.query)
            self.expect(")")
            return Node("exists", first, self.at - 1, query=query)
        if key == "CAST":
            self.at += 1
            self.expect("(")
            kid = self.expression()
            self.expect("AS")
            while self.token.kind == "quoted" or self.token.kind == "word":
                self.at += 1
            if self.take("("):
                while self.take("+", "-", ",") or self.token.kind == "number":
                    self.at += self.token.kind == "number"
                self.expect(")")
            self.expect(")")
            return Node("op", first, self.at - 1, (kid,))
        if key == "CASE":
            return self.case(first)
        if self.take("("):
            if self.key() in ("SELECT", "WITH", "VALUES"):
                query = self.nested(self.query)
                self.expect(")")
                return Node("query", first, self.at - 1, query=query)
            kids = self.expressions()
            self.expect(")")
            return Node("paren", first, self.at - 1, kids)
        if self.key(1) == "(" and (token.kind == "quoted" or token.kind == "word" and (
                key not in _KEYWORDS or key in _NAMES or key in _CALLABLE or key == "IF")):
            return self.call(first)
        self.identifier("A value")
        if self.take("."):
            self.identifier("A column name")
            if self.key() == ".":
                raise invalid("Use the plain name of a table, source or view", token)
            return Node("column", first, self.at - 1, extra=(first, self.at - 1))
        return Node("column", first, first, extra=(None, first))

    def case(self, first):
        self.expect("CASE")
        tests, values = [] if self.key() == "WHEN" else [self.expression()], []
        while self.take("WHEN"):
            tests.append(self.expression())
            self.expect("THEN")
            values.append(self.expression())
        if not values:
            raise self.unexpected("WHEN expected")
        if self.take("ELSE"):
            values.append(self.expression())
        self.expect("END")
        return Node("case", first, self.at - 1, tests + values, extra=len(tests))

    def call(self, first):
        token = self.token
        name = fold(token.name())
        self.at += 2
        distinct = self.take("DISTINCT")
        if self.take("*"):
            args = []
        else:
            args = [] if self.key() == ")" else self.expressions()
        if self.key() == "ORDER":
            raise unportable("ORDER BY inside a function", self.token, "3.44")
        self.expect(")")
        extra = []
        if self.key() == "FILTER" and self.key(1) == "(":
            self.at += 2
            self.expect("WHERE")
            extra.append(self.expression())
            self.expect(")")
        window = self.take("OVER")
        if window:
            if self.key() == "(":
                extra += self.window()
            else:
                self.identifier("A window name")
        node = Node("call", first, self.at - 1, args + extra, name=name, extra=len(args))
        node.window, node.distinct = window, distinct
        self.check_call(token, node, args)
        return node

    def window(self):
        """Parse a window definition and return the expressions in it."""
        self.expect("(")
        found = []
        if self.key() not in ("PARTITION", "ORDER", "ROWS", "RANGE", "GROUPS", ")"):
            self.identifier("A window name")
        if self.take("PARTITION"):
            self.expect("BY")
            found += self.expressions()
        if self.key() == "ORDER":
            found += self.order()
        if self.take("ROWS", "RANGE", "GROUPS"):
            if self.take("BETWEEN"):
                self.bound(found)
                self.expect("AND")
            self.bound(found)
            if self.take("EXCLUDE"):
                if self.take("NO"):
                    self.expect("OTHERS")
                elif self.take("CURRENT"):
                    self.expect("ROW")
                elif not self.take("GROUP", "TIES"):
                    raise self.unexpected("NO OTHERS, CURRENT ROW, GROUP or TIES expected")
        self.expect(")")
        return found

    def bound(self, found):
        if self.take("CURRENT"):
            self.expect("ROW")
            return
        if not self.take("UNBOUNDED"):
            found.append(self.expression())
        if not self.take("PRECEDING", "FOLLOWING"):
            raise self.unexpected("PRECEDING or FOLLOWING expected")

    # --- Functions that behave the same in every supported version ---

    def literal(self, node):
        """Return the text of a string literal, or None for anything else."""
        while node.kind == "paren" and len(node.kids) == 1:
            node = node.kids[0]
        return self.tokens[node.first].name() if node.kind == "literal" and self.tokens[node.first].kind == "string" else None

    def check_call(self, token, node, args):
        name = node.name
        if name in NEWER:
            needs, instead = NEWER[name]
            raise unportable(f"{name}()", token, needs, instead)
        if name == "sqlite_version":
            raise unportable("sqlite_version()", token, why="its result depends on the program that reads the view")
        if name not in FUNCTIONS:
            raise EngineError("SQL_DENIED", f"The function {token.text[:64]}() is not available", 409, position=token.start)
        low, high = FUNCTIONS[name]
        if not low <= len(args) <= high or name == "json_object" and len(args) % 2:
            if name == "json_valid" and len(args) == 2:
                raise unportable("json_valid() with two arguments", token, "3.45", "Use json_valid(x)")
            raise unportable(f"{name}() with {len(args)} arguments", token,
                             why=f"SQLite 3.31 accepts {low if low == high else f'{low} to {high}' if high < _ANY else f'at least {low}'}")
        if name in _DATES:
            self.check_dates(token, name, args)
        elif name == "printf" and args and (text := self.literal(args[0])) is not None:
            for found in re.finditer(r"%([-+ 0#,]*)(?:[0-9]+|\*)?(?:\.(?:[0-9]+|\*))?(.|\Z)", text, re.DOTALL):
                if not found[2] or found[2] not in ("diu" if "," in found[1] else "%diufeEgGxXocsqQw"):
                    raise unportable(f"printf() with {found[0]}", token, why="versions of SQLite read it differently",
                                     instead="Use another format")
        elif name in ("json", "json_extract", "json_type", "json_array_length") and (text := self.literal(args[0])) is not None:
            try:
                json.loads(text)
            except ValueError:
                raise unportable(f"{name}() with this text", token, why="it is not standard JSON", instead="Correct the text") from None

    def check_dates(self, token, name, args):
        args = list(args)
        if name == "strftime":
            text = self.literal(args.pop(0))
            for letter in re.findall(r"%(.|\Z)", text or "", re.DOTALL):
                if not letter or letter not in "dfHjJmMsSwWY%":
                    instead = {"F": "Use '%Y-%m-%d'", "T": "Use '%H:%M:%S'", "R": "Use '%H:%M'"}.get(letter)
                    raise unportable(f"strftime() with %{letter}", token, "3.46", instead)
        if not args:
            return
        text = self.literal(args[0])
        if text is not None and not _is_date(text.strip()):
            raise unportable(f"The date '{text[:40]}'", token, why="it is not a date that exists, and versions of SQLite read it "
                             "differently", instead="Correct the date")
        for modifier in args[1:]:
            text = self.literal(modifier)
            if text is not None and not _MODIFIER.fullmatch(text.strip().lower()):
                raise unportable(f"The date modifier '{text[:40]}'", token, why="SQLite 3.31 does not know it",
                                 instead="Use a modifier such as '+1 day' or 'start of month'")


def _is_date(text):
    """Whether every version of SQLite reads this text as the same date or time."""
    if text.lower() == "now" or re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text, re.ASCII):
        return True
    found = _DATE.fullmatch(text)
    if not text or found is None:
        return False
    year, month, day, hour, minute, second, _ = found.groups()
    if year is not None:
        lengths = (31, 29 if int(year) % 4 == 0 and (int(year) % 100 or int(year) % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
        if not 1 <= int(month) <= 12 or not 1 <= int(day) <= lengths[int(month) - 1]:
            return False
    return hour is None or int(hour) < 24 and int(minute) < 60 and int(second or 0) < 60


# --- What the names refer to ----------------------------------------------------------------------------------------

class Column:
    """A column that SQL can name. ``json`` and ``decimal_total`` say what versions of SQLite can treat differently."""
    __slots__ = ("name", "key", "id", "json", "decimal_total", "exact")

    def __init__(self, name, identity=None, json=False, decimal_total=False, exact=False):
        self.name, self.key, self.id, self.json = name, fold(name), identity, json
        self.decimal_total, self.exact = decimal_total, exact


class Binding:
    """A table, view or subquery in a FROM clause. ``relation`` is its catalog entry, or None for a subquery."""
    __slots__ = ("label", "at", "relation", "columns", "hidden", "item", "every", "repeated")

    def __init__(self, label, at, relation, columns, item):
        self.label, self.at, self.relation, self.columns, self.item = label, at, relation, {}, item
        self.hidden, self.every, self.repeated = set(), columns, None  # A name that a subquery cannot give, or gives to two columns
        for column in columns:
            if self.columns.setdefault(column.key, column) is not column or relation is None and column.key in RESERVED:
                self.repeated = column.name


class Scope:
    """What names mean in one SELECT. ``aliases`` tells that its result names can be used at this point."""
    __slots__ = ("bindings", "parent", "results", "aliases", "level", "env")

    def __init__(self, parent, level, env):
        self.bindings, self.parent, self.results, self.aliases, self.level, self.env = [], parent, {}, False, level, env


class Ref:
    """One use of a column. ``qualifier`` and ``at`` are token positions; ``alias`` is the result it names instead."""
    __slots__ = ("qualifier", "at", "binding", "column", "scope", "clause", "alias", "join")

    def __init__(self, at, scope, clause, binding=None, column=None, qualifier=None, alias=None, join=None):
        self.at, self.scope, self.clause, self.binding, self.column = at, scope, clause, binding, column
        self.qualifier, self.alias, self.join = qualifier, alias, join


class _With:
    __slots__ = ("query", "names", "env", "columns", "reads", "busy", "name", "references")


def _total(node):
    """Return the first aggregate function in an expression, outside its subqueries, or None."""
    if node.kind == "call" and not node.window and (node.name in _TOTALS or node.name in ("max", "min") and node.extra == 1):
        return node
    return next(filter(None, map(_total, node.kids)), None)


def _grouped(node):
    """Whether an expression has an aggregate function outside window functions and subqueries, which makes one group."""
    return _total(node) is not None and (_total(node) is node or not node.window and any(map(_grouped, node.kids)))


def _simple(node):
    while node.kind == "paren" and len(node.kids) == 1:
        node = node.kids[0]
    return node


def _operator(tokens, node):
    """Return the logical operator or comparison at the top of an expression, or None. ``NOT`` can also start NOT IN."""
    if node.kind not in ("op", "compare") or not node.kids:
        return None
    key = tokens[node.first if node.kids[0].first > node.first else node.kids[0].last + 1].key
    return key if node.kind == "compare" or key in ("AND", "OR", "NOT", "IS", "ISNULL", "NOTNULL") else None


class Analysis:
    """The parsed statement, every column it uses, and its result columns.

    ``catalog`` maps the folded name of each table, source and view to a dict with ``id``, ``name`` and ``columns``. A
    column has ``id`` and ``name``, and optionally ``type``, ``json`` and ``decimal_total``.
    """

    def __init__(self, sql, catalog):
        self.sql, self.catalog, self.parser = sql, catalog, Parser(sql)
        self.tokens = self.parser.tokens
        self.query = self.parser.statement()
        self.refs, self.tables, self.warnings, self.ordinals = [], [], [], False
        self.times, self.scopes, self.stars = {}, [], []
        self.shadowed = None  # A WITH query with the name of something in the catalog, which can also have come later
        self.columns, self.reads = self._query(self.query, None, {}, 0)

    # --- Queries ---

    def _name(self, at):
        return self.tokens[at].name()

    def _query(self, query, parent, env, level):
        """Resolve a query. Return its result columns and how many tables it reads."""
        if query.ctes:
            env = dict(env)
            entries = []
            for name, columns, inner in query.ctes:
                key = fold(self._name(name))
                require(not any(entry.name == key for entry in entries), "INVALID_SQL",
                        f"Two WITH queries are named {self._name(name)}", 409)
                if key in self.catalog:
                    self.shadowed = self.tokens[name]
                entry = _With()
                entry.query, entry.names, entry.env, entry.name = inner, columns, env, key
                entry.columns, entry.reads, entry.busy, entry.references = None, 0, False, 0
                env[key] = entry
                entries.append(entry)
            for entry in entries:
                self._with(entry, level)
        columns, reads, scope = None, 0, None
        for index, core in enumerate(query.cores):
            found, count, inner = self._core(core, parent, env, level)
            reads += count
            if columns is None:
                columns, scope = found, inner
                for entry in env.values():
                    if entry.query is query and entry.columns is None:
                        entry.columns = self._named(entry, columns)
            else:
                require(len(found) == len(columns), "INVALID_SQL", "Every SELECT of a combined query needs the same number of columns", 409)
                for first, other in zip(columns, found):
                    first.json, first.decimal_total = first.json or other.json, first.decimal_total or other.decimal_total
                    if first.decimal_total and any(op != "UNION ALL" for op in query.ops):
                        self._sensitive_warning("compares rows")
            self._limit(reads)
        self._order(query, scope, columns)
        for node in query.limits:
            self._expression(node, Scope(None, level, env), "calculated")
        if query.limits and not query.order:
            self.warn("LIMIT without ORDER BY can return other rows in another program")
        return columns, reads

    def _limit(self, reads):
        require(reads <= MAX_READS, "VIEW_LIMIT", f"A view reads at most {MAX_READS} tables, counting each use of a view or WITH "
                "query with everything it reads", 409)

    def _named(self, entry, columns):
        if entry.names is None:
            return columns
        require(len(entry.names) == len(columns), "INVALID_SQL",
                f"{self._name(entry.names[0])}: the WITH query needs one name for each column", 409)
        return [Column(self._name(at), None, column.json, column.decimal_total, column.exact)
                for at, column in zip(entry.names, columns)]

    def _with(self, entry, level):
        if entry.columns is None and not entry.busy:
            entry.busy = True
            columns, entry.reads = self._query(entry.query, None, entry.env, level + 1)
            entry.columns = self._named(entry, columns)
            entry.busy = False
            if entry.references > 1:
                raise unportable("A WITH query that reads itself twice", self.tokens[entry.query.first], "3.34")
        return entry

    def _core(self, core, parent, env, level):
        scope = core.scope = Scope(parent, level, env)
        self.scopes.append(core)
        if core.values is not None:
            for row in core.values:
                require(len(row) == len(core.values[0]), "INVALID_SQL", "Every row of VALUES needs the same number of values", 409)
                for node in row:
                    self._expression(node, scope, "calculated")
            return [Column(f"column{index + 1}") for index in range(len(core.values[0]))], 0, scope
        reads = 0
        for item in core.items:
            binding, count = self._item(item, scope, env, level)
            reads += count
            self._limit(reads)
            for at in item.using or ():
                key = fold(self._name(at))
                left = next((other for other in scope.bindings if key in other.columns), None)
                if left is None or key not in binding.columns:
                    raise invalid(f"{self._name(at)} is not a column of both sides of the join", self.tokens[at])
                for side in (left, binding):
                    self.refs.append(Ref(at, scope, "joined", side, side.columns[key], join=item))
                    if side.columns[key].decimal_total:
                        self._sensitive_warning("joins")
                binding.hidden.add(key)
            scope.bindings.append(binding)
        columns = []
        for index, result in enumerate(core.results):
            if result.star is not None:
                found = self._star(result, scope)
                self.stars.append((core, result, found))
                columns += [Column(column.name, None, column.json, column.decimal_total, column.exact) for _, column in found]
                continue
            node = _simple(result.expr)
            bare = node.kind == "column"
            reads += self._expression(result.expr, scope, ("shown" if bare else "calculated") if level == 0 else "used")
            name = self._name(result.alias) if result.alias is not None else (
                node.column.name if bare and node.column is not None else self.parser.text(result.expr.first, result.expr.last))
            if result.alias is not None:
                scope.results.setdefault(fold(name), (index, result))
            columns.append(Column(name, None, self._json(result.expr), self._decimal(result.expr), self._exact(result.expr)))
            self._sensitive(result.expr, "compares")
        require(len(columns) <= MAX_COLUMNS, "VIEW_LIMIT", f"A SELECT has at most {MAX_COLUMNS:,} columns", 409)
        if core.distinct and any(column.decimal_total for column in columns):
            self._sensitive_warning("compares rows")
        scope.aliases = True
        for item in core.items:
            if item.on is not None:
                reads += self._expression(item.on, scope, "joined")
                self._sensitive(item.on, "joins", True)
        if core.where is not None:
            reads += self._expression(core.where, scope, "filtered")
            self._sensitive(core.where, "filters", True)
        for node in core.group:
            self.ordinals |= self._is_number(node)
            reads += self._expression(node, scope, "grouped")
            self._sensitive(node, "groups", True)
        if core.having is not None:
            reads += self._expression(core.having, scope, "filtered")
            self._sensitive(core.having, "filters", True)
        for node in core.windows:
            reads += self._expression(node, scope, "calculated")
            self._sensitive(node, "sorts", True)
        self._limit(reads)
        self._one_group(core, [*(result.expr for result in core.results if result.expr is not None), *core.windows], "a window function")
        return columns, reads, scope

    def _one_group(self, core, nodes, place):
        """Refuse a total that SQLite 3.31 does not accept: without GROUP BY, the results need one outside window functions."""
        total = next(filter(None, map(_total, nodes)), None)
        if total is not None and not core.group and not any(result.expr is not None and _grouped(result.expr) for result in core.results):
            raise unportable(f"{total.name}() only in {place}", self.tokens[total.first],
                             why="SQLite 3.31 accepts it only in a SELECT that groups rows or shows a total", instead="Add GROUP BY")

    def _is_number(self, node):
        return _simple(node).kind == "literal" and self.tokens[_simple(node).first].kind == "number"

    def _item(self, item, scope, env, level):
        if item.query is not None:
            columns, reads = self._query(item.query, scope.parent, env, level + 1)
            label = fold(self._name(item.alias)) if item.alias is not None else None
            return Binding(label, item.alias, None, columns, item), reads
        key = fold(self._name(item.name))
        at = item.alias if item.alias is not None else item.name
        label = fold(self._name(at))
        entry = env.get(key)
        if entry is not None:
            if entry.busy:
                entry.references += 1
            else:
                self._with(entry, level)
            if entry.columns is None:
                raise invalid(f"The WITH query {self._name(item.name)} reads itself", self.tokens[item.name])
            return Binding(label, at, None, entry.columns, item), 0 if entry.busy else entry.reads
        relation = self.catalog.get(key)
        if relation is None:
            raise EngineError("SQL_DENIED", f"There is no table, source or view named {self._name(item.name)}", 409,
                              position=self.tokens[item.name].start)
        self.tables.append((item, relation))
        self.times[relation["id"]] = self.times.get(relation["id"], 0) + 1
        columns = [Column(column["name"], column["id"], column.get("json", False), column.get("decimal_total", False),
                          column.get("type") in ("integer", "boolean")) for column in relation["columns"]]
        return Binding(label, at, relation, columns, item), relation.get("reads", 1)

    def _star(self, result, scope):
        """Return the ``(binding, column)`` pairs that a star stands for."""
        if not result.star:
            require(bool(scope.bindings), "INVALID_SQL", "SELECT * needs a FROM clause", 409)
            return [(binding, column) for binding in scope.bindings for column in binding.every if column.key not in binding.hidden]
        label = fold(self._name(result.star[0]))
        binding = next((binding for binding in scope.bindings if binding.label == label), None)
        if binding is None:
            raise invalid(f"There is no table {self._name(result.star[0])} in this SELECT", self.tokens[result.star[0]])
        return [(binding, column) for column in binding.every]

    def _order(self, query, scope, columns):
        if not query.order:
            return
        names = {column.key for column in columns}
        for core in query.cores[1:]:
            names |= set(core.scope.results)
        core = query.cores[0]
        for node in query.order:
            simple = _simple(node)
            self._one_group(core, [node], "ORDER BY")
            if self._is_number(node):
                self.ordinals, text = True, self.tokens[simple.first].text
                if text.isdigit() and 1 <= int(text) <= len(columns) and columns[int(text) - 1].decimal_total:
                    self._sensitive_warning("sorts")
            if simple.kind == "column" and simple.extra[0] is None:
                key = fold(self._name(simple.extra[1]))
                if key in scope.results:
                    self.refs.append(Ref(simple.extra[1], scope, "alias", alias=scope.results[key]))
                    if self._decimal(scope.results[key][1].expr):
                        self._sensitive_warning("sorts")
                    continue
                if len(query.cores) > 1 and key in names and self._find(simple, scope)[0] is None:
                    continue  # The name of a result column that has no alias of its own in the first SELECT.
            self._expression(node, scope, "sorted")
            self._sensitive(node, "sorts", True)

    # --- Expressions ---

    def _expression(self, node, scope, clause):
        """Resolve every name below a node. Return how many tables its subqueries read."""
        reads = 0
        if node.kind == "column":
            self._column(node, scope, clause)
        for kid in node.kids:
            reads += self._expression(kid, scope, "calculated" if node.kind == "call" and clause == "shown" else clause)
        if node.query is not None:
            columns, count = self._query(node.query, scope, scope.env, scope.level + 1)
            node.extra = columns
            reads += count
        if node.kind == "call" and node.name in _JSON_BUILDERS:
            values = node.kids[1:node.extra:2] if node.name in ("json_object", "json_group_object") else node.kids[:node.extra]
            for kid in values:
                column = _simple(kid)
                if not (column.kind == "call" and column.name in _JSON_MAKERS) and self._json(kid):
                    raise unportable(f"{node.name}() over the JSON column {self.parser.text(kid.first, kid.last)[:60]}",
                                     self.tokens[kid.first], why="versions of SQLite embed it either as JSON or as text",
                                     instead=f"Write {node.name}(json(...))")
        return reads

    def _find(self, node, scope):
        """Return ``(binding, column, scope)`` or ``(None, alias or None, scope)`` for a column name."""
        qualifier, at = node.extra
        key = fold(self._name(at))
        label = fold(self._name(qualifier)) if qualifier is not None else None
        while scope is not None:
            found = [binding for binding in scope.bindings if key in binding.columns
                     and (binding.label == label if label is not None else key not in binding.hidden)]
            if len(found) > 1:
                raise invalid(f"{self.parser.text(node.first, node.last)} is ambiguous: more than one table has it",
                              self.tokens[node.first])
            if found:
                return found[0], found[0].columns[key], scope
            if label is None and scope.aliases and key in scope.results:
                return None, scope.results[key], scope
            scope = scope.parent
        return None, None, None

    def _column(self, node, scope, clause):
        qualifier, at = node.extra
        binding, column, found = self._find(node, scope)
        if binding is not None:
            node.column = column
            self.refs.append(Ref(at, scope, clause, binding, column, qualifier))
        elif column is not None:
            self.refs.append(Ref(at, scope, clause, alias=column))
            node.extra = (qualifier, at, column)
        elif qualifier is None and self.tokens[at].key in ("TRUE", "FALSE"):
            node.kind = "literal"
        else:
            hint = ". Use single quotes for text" if qualifier is None and self.tokens[at].text[0] == '"' else ""
            raise invalid(f"There is no column {self.parser.text(node.first, node.last)}{hint}", self.tokens[node.first])

    def _alias(self, node):
        """Return the expression behind a use of a result alias, or None."""
        return node.extra[2][1].expr if node.kind == "column" and node.column is None and len(node.extra) > 2 else None

    def _json(self, node):
        """Whether SQLite may mark the value of an expression as JSON."""
        node = _simple(node)
        if node.kind == "column":
            return node.column.json if node.column is not None else (
                (expr := self._alias(node)) is not None and expr is not node and self._json(expr))
        if node.kind == "call":
            return node.name in _JSON_MAKERS or node.name in _PASSING and any(map(self._json, node.kids[:node.extra]))
        if node.kind == "case":
            return any(map(self._json, node.kids[node.extra:]))
        return node.kind == "query" and node.extra[0].json

    def _decimal(self, node):
        """Whether an expression depends on a sum of decimal numbers, whose last digits depend on the SQLite version."""
        if node.kind == "column":
            return node.column.decimal_total if node.column is not None else (
                (expr := self._alias(node)) is not None and self._decimal(expr))
        if node.kind == "call" and node.name in _DECIMAL:
            return node.name == "avg" or not self._exact(node.kids[0])
        if node.kind == "call" and node.name == "count":
            return False
        return any(map(self._decimal, node.kids)) or node.kind == "query" and node.extra[0].decimal_total

    def _exact(self, node):
        """Whether an expression can only be a whole number."""
        node = _simple(node)
        if node.kind == "column":
            return node.column is not None and node.column.exact
        return node.kind == "call" and node.name in ("count", "length", "instr", "sum") and (
            node.name != "sum" or self._exact(node.kids[0]))

    def _sensitive(self, node, verb, itself=False):
        """Warn when an expression compares a decimal total, or, with ``itself``, is one."""
        tested = node.kids if node.kind == "compare" or node.name == "nullif" or node.distinct else \
            node.kids[:node.extra] if node.kind == "case" else node.kids[node.extra:] if node.window else ()
        if itself and self._decimal(node) or any(map(self._decimal, tested)) \
                or node.kind == "compare" and node.query is not None and node.extra[0].decimal_total:
            self._sensitive_warning(verb)
            return
        for kid in node.kids:
            self._sensitive(kid, verb)

    def _sensitive_warning(self, verb):
        self.warn(f"The view {verb} by a total of decimal numbers. Another SQLite version can round its last digits differently, "
                  "so it can return other rows or values. Exact totals need whole numbers, such as cents")

    def warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)

    # --- Results ---

    def dependencies(self):
        """Return the columns used directly, by the ID of the table, source or view."""
        used = {identity: set() for identity in self.times}
        for ref in self.refs:
            if ref.binding is not None and ref.binding.relation is not None:
                used[ref.binding.relation["id"]].add(ref.column.id)
        for _, _, found in self.stars:
            for binding, column in found:
                if binding.relation is not None:
                    used[binding.relation["id"]].add(column.id)
        return used

    def uses(self, relation, columns):
        """Say in words what the view does with these columns: ``groups by Region and shows Region``."""
        found = {}
        for ref in self.refs:
            if ref.binding is not None and ref.binding.relation is not None and ref.binding.relation["id"] == relation \
                    and ref.column.id in columns:
                found.setdefault(ref.clause, []).append(ref.column.name)
        if len(found) > 1:
            found.pop("used", None)
        order = [clause for clause in ("grouped", "joined", "filtered", "sorted", "calculated", "shown", "used") if clause in found]
        return " and ".join(f"{_USES[clause]} {', '.join(dict.fromkeys(found[clause]))}" for clause in order)


def analyse(sql, catalog):
    try:
        return Analysis(sql, catalog)
    except RecursionError:
        raise invalid(f"The SQL is nested more than {MAX_DEPTH} levels deep") from None


# --- Rewriting ------------------------------------------------------------------------------------------------------

def _apply(sql, edits):
    for start, end, text in sorted(edits, reverse=True):
        sql = sql[:start] + text + sql[end:]
    return sql


def _label(analysis, binding):
    """Return how the SQL can name a table of a FROM clause."""
    if binding.at is None:
        raise invalid("Give every subquery in FROM a name with AS")
    token = analysis.tokens[binding.at]
    return token.text if token.kind != "string" else quote(token.name())


def _reserved(name, token=None):
    return invalid(f"SQLite does not allow a view or subquery to name a column {name}. Give it another name with AS", token)


def expand(sql, catalog):
    """Replace every ``*`` by the columns it stands for, so that a column added later cannot change the view.

    Return the SQL and its analysis.
    """
    analysis = analyse(sql, catalog)
    while analysis.stars:
        # Two columns of a subquery can have one name. When a star in that subquery repeats it, the subquery goes first, which
        # gives the second one a number.
        edits = _expand(analysis)
        if not edits:
            result, found = analysis.stars[0][1:]
            name = next(binding.repeated for binding, _ in found if binding.repeated is not None)
            if fold(name) in RESERVED:
                raise _reserved(name, analysis.tokens[result.first])
            raise EngineError("DUPLICATE_COLUMN", f"* stands for two columns named {name}. Give one another name with AS", 409,
                              position=analysis.tokens[result.first].start)
        sql = _apply(sql, edits)
        analysis = analyse(sql, catalog)
    lost = next((ref.at for ref in analysis.refs if ref.binding is not None and ref.binding.relation is None
                 and ref.column.key in RESERVED), None)  # Only a table can have a column with such a name.
    shown = next((column.name for column in analysis.columns if column.key in RESERVED), None)
    if lost is not None or shown is not None:
        raise _reserved(shown or analysis.tokens[lost].name(), analysis.tokens[lost] if lost is not None else None)
    return sql, analysis


def _expand(analysis):
    """Return the edits for the stars of every SELECT that reads no subquery with a repeated name."""
    edits = []
    for core in analysis.scopes:
        stars = [(result, found) for owner, result, found in analysis.stars if owner is core]
        if not stars or any(binding.repeated is not None for _, found in stars for binding, _ in found):
            continue
        # Names that the SELECT gives itself come first; a column that a star repeats gets a number, as in a sheet table.
        used = {fold(analysis.tokens[result.alias].name()) if result.alias is not None else
                _simple(result.expr).column.key if _simple(result.expr).column is not None else
                fold(analysis.parser.text(result.expr.first, result.expr.last)) for result in core.results if result.star is None} | RESERVED
        for result, found in stars:
            fields = []
            for binding, column in found:
                field = quote(column.name)
                if len(core.scope.bindings) > 1:
                    field = f"{_label(analysis, binding)}.{field}"
                name, number = column.name, 2
                while fold(name) in used:
                    name, number = f"{column.name}{number}", number + 1
                used.add(fold(name))
                fields.append(field if name == column.name else f"{field} AS {quote(name)}")
            tokens = analysis.tokens
            edits.append((tokens[result.first].start, tokens[result.last].end, ", ".join(fields)))
    return edits


def rename(analysis, columns, names):
    """Return the SQL after columns, tables, sources or views got new names, with the same result.

    ``analysis`` knows the old names. ``columns`` maps the ID of a table, source or view to the new name of each renamed
    column by its ID, and ``names`` maps IDs to new names. Result columns keep their names, so everything that reads the view keeps
    working. The caller compares the compiled programs: this is not a proof.
    """
    tokens, edits, touched = analysis.tokens, {}, set()

    def new_name(binding, column):
        return columns.get(binding.relation["id"], {}).get(column.id) if binding.relation is not None else None
    fresh = {fold(name) for renamed in columns.values() for name in renamed.values()}
    # A new name that anything else in the statement already has could change what a plain name means.
    taken = {key for core in analysis.scopes for key in core.scope.results}
    for core in analysis.scopes:
        for binding in core.scope.bindings:
            taken |= {key for key, column in binding.columns.items() if new_name(binding, column) is None}
    opened = {}  # Joins whose USING becomes ON, with the names that then need a qualifier.
    for ref in analysis.refs:
        if ref.join is not None and new_name(ref.binding, ref.column) is not None:
            opened[id(ref.join)] = ref.join
    unhidden = {}
    for core in analysis.scopes:
        for item in core.items:
            if id(item) not in opened:
                continue
            pairs = []
            for at in item.using:
                left, right = [ref for ref in analysis.refs if ref.join is item and ref.at == at]
                pairs.append(" = ".join(f"{_label(analysis, side.binding)}.{quote(new_name(side.binding, side.column) or side.column.name)}"
                                        for side in (left, right)))
                unhidden.setdefault(id(core.scope), set()).add(fold(tokens[at].name()))
            first, last = item.using_at
            edits[tokens[first].start] = tokens[first].start, tokens[last].end, "ON " + " AND ".join(pairs)

    def replace(at, text):
        edits[tokens[at].start] = tokens[at].start, tokens[at].end, text
        touched.add(at)
    for ref in analysis.refs:
        if ref.join is not None or ref.at in touched:
            continue
        key = fold(tokens[ref.at].name())
        if ref.alias is not None:
            # A column that gets the name of an alias would win over it, so name the column behind the alias instead.
            target = _simple(ref.alias[1].expr)
            if key in fresh and ref.clause != "alias" and target.kind == "column" and target.column is not None:
                behind = next(other for other in analysis.refs if other.at == target.extra[1] and other.binding is not None)
                name = new_name(behind.binding, behind.column) or behind.column.name
                replace(ref.at, f"{_label(analysis, behind.binding)}.{quote(name)}")
            continue
        name = new_name(ref.binding, ref.column)
        scope = ref.scope
        while scope is not None and ref.binding not in scope.bindings:
            scope = scope.parent
        plain = ref.qualifier is None
        crowded = plain and (key in unhidden.get(id(scope), ()) or (fold(name) in taken if name is not None else key in fresh))
        if name is None and not crowded:
            continue
        text = quote(name) if name is not None else tokens[ref.at].text
        replace(ref.at, f"{_label(analysis, ref.binding)}.{text}" if crowded else text)
    for item, relation in analysis.tables:
        name = names.get(relation["id"])
        if name is not None:
            name = quote(name) if name.upper() in _KEYWORDS else name
            qualified = any(ref.qualifier is not None and ref.binding.item is item for ref in analysis.refs if ref.binding is not None)
            text = f"{name} AS {tokens[item.name].text}" if item.alias is None and (
                qualified or any(f"{tokens[item.name].text}." in edit[2] for edit in edits.values())) else name
            edits[tokens[item.name].start] = tokens[item.name].start, tokens[item.name].end, text
    for core in analysis.scopes:
        for result in core.results:
            if result.star is None and result.alias is None and any(result.expr.first <= at <= result.expr.last for at in touched):
                node = _simple(result.expr)
                name = node.column.name if node.kind == "column" and node.column is not None else \
                    analysis.parser.text(result.expr.first, result.expr.last)
                end = tokens[result.expr.last].end
                alias = f" AS {quote(name)}"
                last = edits.get(tokens[result.expr.last].start)
                if last is not None and last[1] == end:
                    edits[last[0]] = last[0], end, last[2] + alias
                else:
                    edits[end] = end, end, alias
    return _apply(analysis.sql, edits.values())


def remove_columns(analysis, gone):
    """Return the SQL without the result columns that only show these columns, or None when they are used in another way.

    ``gone`` maps the ID of a table, source or view to the IDs of its removed columns.
    """
    if len(analysis.query.cores) != 1 or analysis.ordinals:
        return None
    core, tokens = analysis.query.cores[0], analysis.tokens
    if core.distinct or core.values is not None:
        return None
    removed = set()
    for ref in analysis.refs:
        if ref.binding is not None and ref.binding.relation is not None and ref.column.id in gone.get(ref.binding.relation["id"], ()):
            index = next((index for index, result in enumerate(core.results) if result.expr is not None
                          and result.expr.first <= ref.at <= result.expr.last), None)
            if ref.clause != "shown" or index is None:
                return None
            removed.add(index)
    kept = [result for index, result in enumerate(core.results) if index not in removed]
    if not kept or not removed or any(ref.alias is not None and ref.alias[1] in (core.results[index] for index in removed)
                                      for ref in analysis.refs):
        return None
    edits = []
    ends = [tokens[result.alias if result.alias is not None else result.last].end for result in core.results]
    for index in sorted(removed):
        later = next((other for other in range(index + 1, len(core.results)) if other not in removed), None)
        if later is not None:
            if index + 1 in removed:
                continue  # Removed together with the columns behind it, below.
            first = index
            while first - 1 in removed:
                first -= 1
            edits.append((tokens[core.results[first].first].start, tokens[core.results[later].first].start, ""))
    last = max(index for index in range(len(core.results)) if index not in removed)
    if last + 1 < len(core.results):
        edits.append((ends[last], ends[-1], ""))
    return _apply(analysis.sql, edits)


def full_join(sql, identity):
    """Return SQL that gives the same rows as a FULL JOIN of two sources or tables, or None if there is no simple one.

    ``identity`` returns the column of a table that is never NULL, or None.
    """
    tokens = tokenize(sql)
    keys = [token.key for token in tokens]
    if keys.count("FULL") != 1 or keys.count("SELECT") != 1 or not {
            "WITH", "DISTINCT", "GROUP", "HAVING", "ORDER", "LIMIT", "UNION", "INTERSECT", "EXCEPT", "OVER", "WINDOW"}.isdisjoint(keys):
        return None
    full = keys.index("FULL")
    last = full + (keys[full + 1] == "OUTER")
    try:
        parser = Parser(sql[:tokens[full].start] + "LEFT" + sql[tokens[last].end:])
        core = parser.statement().cores[0]
    except EngineError:
        return None

    if len(core.items) != 2 or any(item.name is None for item in core.items) or core.items[1].on is None \
            or any(result.star is not None or _total(result.expr) for result in core.results):
        return None
    key = identity(parser.tokens[core.items[0].name].name())
    if key is None:
        return None
    end = core.results[-1]
    results = parser.text(core.results[0].first, end.alias if end.alias is not None else end.last)
    left, right = (parser.text(item.name, item.alias if item.alias is not None else item.name) for item in core.items)
    label = parser.tokens[core.items[0].alias if core.items[0].alias is not None else core.items[0].name].text
    condition = parser.text(core.items[1].on.first, core.items[1].on.last)
    where = parser.text(core.where.first, core.where.last) if core.where is not None else None
    return (f"SELECT {results} FROM {left} LEFT JOIN {right} ON {condition}" + (f" WHERE {where}" if where else "")
            + f"\nUNION ALL\nSELECT {results} FROM {right} LEFT JOIN {left} ON {condition}\nWHERE {label}.{key} IS NULL"
            + (f" AND ({where})" if where else ""))
