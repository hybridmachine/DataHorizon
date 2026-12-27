# SPDX-License-Identifier: GPL-3.0-only
"""What the wizard says about joins: which columns could connect the data, and which rows a join repeats.

Both answers come from the present data, so they run as jobs of ``query_jobs`` on a private copy, with a time limit. SQLite
compares the values, with the same columns in the same places as in the view. So NULL, numbers against text, and
collations count as they do there. Equal values are counted once, so the check stays fast where the join itself makes very many rows.

The check looks at the data before any filter. A filter can only remove rows, so it can make a warning unnecessary, never
a join without a warning wrong. When the time is up, the answer says that DataHorizon does not know.
"""

from itertools import zip_longest
import re
import sqlite3
import unicodedata

from . import saved_views, view_steps
from .engine import EngineError, require
from .relationships import relationships
from .view_steps import _full, _name

CHECK_SECONDS = 10
SUGGEST_SECONDS = 10
SAMPLE = 1000
MAX_CANDIDATES = 12
# How people call a column that only numbers the rows of its own table. CustomerId is no such name: it says what it counts.
_OWN_NUMBER = re.compile(r"_?(?:row|record)?[ _-]?(?:id|key|no|nr|num|number)\.?|#|pk", re.ASCII | re.IGNORECASE)
# The key of any table, with what it counts before the word: customer in CustomerId, nothing in Id.
_KEY = re.compile(r"(.*?)(id|key|code|no|nr|num|number|#|pk|fk)")
_NUMBER = ("no", "nr", "num", "number", "#")
# CustomerCode, customer_code and Code, but not Barcode or POSTCODE, where it is the end of another word.
_CODE = re.compile(r"(?:(?<![^\W\d_])(?i:code)|(?<=[^\W\d_A-Z])C(?i:ode))[\W_]*")
GUESS_SHARE = .5  # At least this part of the compared values must match before columns with different names are suggested.
ONCE = "MATERIALIZED " if sqlite3.sqlite_version_info >= (3, 35) else ""  # Read the data once, however often a WITH query is named.


def plan(book, kind, request):
    """Prepare a job without holding the workbook. Return what ``run`` needs, and SQL that reads the same data."""
    with book.lock:
        snapshot = saved_views._snapshot(book, request.get("expected_state"))
        related = relationships(book.db)
    catalog, asked = saved_views.by_name(snapshot["catalog"]), request[kind]
    if kind == "join_check":
        steps = view_steps.normalize(asked, catalog)
    else:
        require(isinstance(asked, dict) and set(asked) == {"data"}, "INVALID_ARGUMENT", "join_suggestions needs data")
        steps = dict(data=view_steps.Checker(catalog).data(asked["data"]))
    require(len(steps["data"]) > 1, "INVALID_STEPS", "A join needs a second table in the data step", 409)
    sources = dict.fromkeys(entry["relation"] for entry in steps["data"])
    # With a column of each. SQLite does not say that a query reads a view when it uses no column of it.
    columns = ",".join(_full(name, catalog[view_steps.fold(name)]["columns"][0]["name"]) for name in sources)
    return dict(kind=kind, steps=steps, catalog=catalog, relationships=related), f"SELECT {columns} FROM {', '.join(map(_name, sources))}"


def run(plan, ask):
    """Answer a planned job. ``ask`` runs a SELECT, and raises TIMEOUT when the time of the job is over."""
    if plan["kind"] == "join_suggestions":
        return _suggest(plan, ask)
    return dict(joins=[_check(plan["steps"], index, ask) for index in range(len(plan["steps"]["joins"]))])


# --- Suggestions ----------------------------------------------------------------------------------------------------

def _joined(name):
    """Return a name as one word, so that Order Line, order_line and OrderLine are the same."""
    return re.sub(r"[\s_.-]+", "", unicodedata.normalize("NFC", name)).casefold()


def _key(column):
    """Return what a column counts and its word for a key: customer and id for CustomerId. All words for a number are "no". Without
    such a word, both are empty."""
    found = _KEY.fullmatch(_joined(column))
    if not found or found[2] == "code" and not _CODE.search(column):
        return "", ""
    return found[1], "no" if found[2] in _NUMBER else found[2]


def _forms(noun):
    """Return a noun and its regular English plural. People and other irregular ones are not known."""
    return noun, noun + "s", noun[:-1] + "ies" if noun.endswith("y") else noun + "es" if noun.endswith(("s", "x", "z", "ch", "sh", "o")) else noun


def _same(noun, other):
    return bool(noun and other) and (noun in _forms(other) or other in _forms(noun))


def _refers(column, table):
    """Say whether a column is called like a reference to a table: "key" for CustomerId and "noun" for Customer in Customers. The
    noun alone is often an amount, a place in an order or TRUE, such as Price, so it needs text. Orders No says how many there are."""
    (noun, word), table = _key(column), _joined(table)
    if _same(noun, table):
        plural = re.search("[^s]s$", noun) and (noun == table or table not in _forms(noun))
        return None if word == "no" and plural else "key"
    return "noun" if _same(_joined(column), table) else None


def _identifies(column, table):
    """Say whether a column is called like the key of its own table: Id, or CustomerNo in Customers."""
    noun, word = _key(column)
    return bool(word) and (noun in ("", "row", "record") or _same(noun, _joined(table)))


def _suggest(plan, ask):
    """Return the ways to connect the last table with those before it, the best first."""
    *earlier, new = plan["steps"]["data"]
    entry = {item["alias"]: plan["catalog"][view_steps.fold(item["relation"])] for item in plan["steps"]["data"]}

    def pair(item, left, right):
        return dict(left=dict(of=item["alias"], column=left), right=dict(of=new["alias"], column=right))
    found, seen = [], []
    for item in earlier:
        for link in plan["relationships"]:
            for child, parent in ((item, new), (new, item)):
                if (link["child_table"], link["parent_table"]) == (entry[child["alias"]]["id"], entry[parent["alias"]]["id"]):
                    name = {column["id"]: column["name"] for end in (child, parent) for column in entry[end["alias"]]["columns"]}
                    keys = pair(item, *(name[link[side]] for side in (("child_column", "parent_column") if child is item else ("parent_column", "child_column"))))
                    seen.append(keys)
                    found.append(dict(keys=[keys], basis="relationship", matched=None, sampled=None, reason=(
                        f"The relationship {link['name']} connects {child['relation']}.{name[link['child_column']]} with "
                        f"{parent['relation']}.{name[link['parent_column']]}")))
    same = []
    for item in earlier:
        names = {view_steps.fold(column["name"]): column["name"] for column in entry[item["alias"]]["columns"]}
        same.append([])
        for column in entry[new["alias"]]["columns"] if item["relation"] != new["relation"] else ():
            left = names.get(view_steps.fold(column["name"]))
            if left is not None and left not in view_steps.HIDDEN and pair(item, left, column["name"]) not in seen:
                same[-1].append((left, column["name"]))
    late = False
    for item, pairs in zip(earlier, _shared(same)):
        def sql(pairs):
            def names(side):
                return ",".join(f"{_name(pair[side])} AS k{at}" for at, pair in enumerate(pairs))
            whole = "typeof(k{0})='integer' OR typeof(k{0})='real' AND k{0}=CAST(k{0} AS INTEGER)"
            return (f"WITH _dh_l AS {ONCE}(SELECT {names(0)} FROM {_name(item['relation'])} LIMIT {SAMPLE}), _dh_r AS {ONCE}(SELECT {names(1)} FROM "
                    f"{_name(new['relation'])}) SELECT " + ",".join(
                        f"(SELECT count(k{at}) FROM _dh_l),(SELECT coalesce(sum(k{at} IN (SELECT k{at} FROM _dh_r)),0) FROM _dh_l)" + "".join(
                            f",(SELECT min(count(k{at})=count(DISTINCT k{at}),count(k{at})=sum({whole.format(at)})) FROM {side})" if _OWN_NUMBER.fullmatch(left) else ",0"
                            for side in ("_dh_l", "_dh_r")) for at, (left, _) in enumerate(pairs)))
        for (left, right), counts in _compare(pairs, sql, ask):
            late |= counts is None
            sampled, matched, *own = counts or (None, None)
            if matched == 0:
                continue  # Values that never match do not connect anything, whatever the columns are called.
            if _OWN_NUMBER.fullmatch(left) and all(own):
                continue  # Each table numbers its own rows, so the 7 of one has nothing to do with the 7 of the other.
            found.append(dict(keys=[pair(item, left, right)], basis="name", matched=matched, sampled=sampled, reason=(
                f"{item['relation']} and {new['relation']} both have {left}. " + (
                    "There was no time to compare the values" if matched is None else
                    f"{matched:,} of the first {sampled:,} values in {item['relation']} are in {new['relation']}"))))
    guesses, later = _guesses(earlier, new, entry, pair, found, ask)
    return dict(timed_out=late or later, suggestions=sorted(found + guesses, key=lambda item: (
        ("relationship", "name", "guess").index(item["basis"]), item["matched"] is None, -(item["matched"] or 0) / (item["sampled"] or 1))))


def _shared(groups):
    """Keep at most MAX_CANDIDATES of all pairs. Every group has its turn, so that the first table does not use up the limit."""
    turns = [(at, pair) for row in zip_longest(*groups) for at, pair in enumerate(row) if pair is not None][:MAX_CANDIDATES]
    return [[pair for at, pair in turns if at == group] for group in range(len(groups))]


def _compare(pairs, sql, ask):
    """Return each pair with what ``sql`` counts for it, or with None when there was no time. One question reads a table once for all
    pairs. If that fails, such as for a calculation in a view, each pair has its own, and those that fail are left out."""
    if not pairs:
        return []
    try:
        (row,) = ask(sql(pairs))
    except EngineError as error:
        if error.body["code"] == "TIMEOUT":
            return [(pair, None) for pair in pairs]
        if error.body["code"] not in ("QUERY_FAILED", "QUERY_LIMIT"):
            raise
        return [found for pair in pairs for found in _compare([pair], sql, ask)] if len(pairs) > 1 else []
    size = len(row) // len(pairs)
    return [(pair, row[at * size:(at + 1) * size]) for at, pair in enumerate(pairs)]


def _guesses(earlier, new, entry, pair, known, ask):
    """Return keys with different names, such as CustomerId and Id, and whether there was no time for some. Small whole numbers match
    almost anything, so the names and the values must both speak for them. A guess without compared values would be worthless."""
    connected = [(side["of"], side["column"], other["of"]) for item in known for one in item["keys"] for side, other in ((one["left"], one["right"]), (one["right"], one["left"]))]
    ways = [(item, child, parent) for item in earlier if item["relation"] != new["relation"] for child, parent in ((item, new), (new, item))]
    groups = []
    for _, child, parent in ways:
        columns, keys = ([column["name"] for column in entry[end["alias"]]["columns"] if column["name"] not in view_steps.HIDDEN] for end in (child, parent))
        keys = [key for key in keys if _identifies(key, parent["relation"])]
        groups.append(sorted(((reference, key, called) for reference in columns if (called := _refers(reference, parent["relation"])) and (child["alias"], reference, parent["alias"]) not in connected
                              for key in keys if view_steps.fold(reference) != view_steps.fold(key)),  # The same name was looked at above.
                             key=lambda one: _key(one[0])[1] != _key(one[1])[1]))  # Of equally good keys, CustomerNo means Number rather than Id.
    late, best = False, {}
    for (item, child, parent), tries in zip(ways, _shared(groups)):
        def sql(tries):
            """Join the first values of each reference with all keys, as the view would. A key that repeats is not worth joining."""
            return (f"WITH _dh_k AS {ONCE}(SELECT {','.join(f'{_name(key)} AS k{at}' for at, (_, key, _) in enumerate(tries))} FROM {_name(parent['relation'])})" + "".join(
                f",\n_dh_r{at} AS {ONCE}(SELECT row_number() OVER () AS id,r FROM (SELECT {_name(reference)} AS r FROM {_name(child['relation'])} WHERE {_name(reference)} IS NOT NULL LIMIT {SAMPLE})),\n"
                f"_dh_m{at} AS {ONCE}(SELECT count(*) AS n FROM _dh_r{at} JOIN _dh_k ON {f'r=k{at}' if child is item else f'k{at}=r'} "
                f"WHERE (SELECT count(k{at})=count(DISTINCT k{at}) FROM _dh_k) GROUP BY id)" for at, (reference, _, _) in enumerate(tries)) + "\nSELECT " + ",".join(
                    f"(SELECT count(r) FROM _dh_r{at}),(SELECT count(n) FROM _dh_m{at}),(SELECT max(n)=1 FROM _dh_m{at})" + (
                        f" AND (SELECT min(typeof(r)='text') FROM _dh_r{at})" if called == "noun" else "") for at, (_, _, called) in enumerate(tries)))
        for (reference, key, _), counts in _compare(tries, sql, ask):
            late |= counts is None
            sampled, matched, fits = counts or (0, 0, 0)
            place = child["alias"], reference, parent["alias"]
            if fits and matched >= GUESS_SHARE * sampled and (place not in best or matched > best[place]["matched"]):  # One guess for a reference
                best[place] = dict(keys=[pair(item, *((reference, key) if child is item else (key, reference)))], basis="guess", matched=matched, sampled=sampled, reason=(
                    f"{reference} in {child['relation']} seems to name a row of {parent['relation']}, where all values of {key} are different. "
                    f"{matched:,} of the first {sampled:,} values of {reference} are in {key}"))
    return list(best.values()), late


# --- Repeated rows --------------------------------------------------------------------------------------------------

def _check(steps, index, ask):
    """Say which rows the join of ``data[index + 1]`` repeats, and which keys cannot match."""
    new, keys = steps["data"][index + 1], steps["joins"][index]["keys"]
    before = steps["data"][0]["relation"] if index == 0 else None
    try:
        (row,) = ask(_check_sql(steps, index))
    except EngineError as error:
        if error.body["code"] != "TIMEOUT":
            raise
        return dict(known=False, left=None, right=None, warnings=[dict(kind="unknown", message=(
            f"DataHorizon could not compare all values in {CHECK_SECONDS} seconds, so it does not know whether the join with {new['relation']} "
            "repeats rows. Totals can count rows more than once"))])
    names = ("rows", "without_key", "matched", "repeated", "repeated_keys")
    left, right = (dict(zip(names, row[at:at + 5])) for at in (0, 5))
    for side in (left, right):
        side["unmatched"] = side["rows"] - side.pop("matched")
    mixed, example, *kinds = row[10:]
    ours = [key["left"] if key["left"]["of"] != new["alias"] else key["right"] for key in keys]
    theirs = [key["right"] if key["left"]["of"] != new["alias"] else key["left"] for key in keys]
    warnings = []

    def warn(kind, message):
        warnings.append(dict(kind=kind, message=message))
    rows = f"of {before}" if before else "of the data before it"
    totals = ", so totals can count {} more than once" if view_steps.counts_rows(steps) is not False else ""
    if left["repeated"]:
        warn("right_repeats", f"{_count(left['repeated_keys'], 'value')} of {_columns(theirs)} {'appears' if left['repeated_keys'] == 1 else 'appear'} "
             f"more than once in {new['relation']}. {_count(left['repeated'], 'row')} {rows} {'matches' if left['repeated'] == 1 else 'match'} more "
             f"than one row there{totals.format('it' if left['repeated'] == 1 else 'them')}")
    if right["repeated"] and new["alias"] in view_steps.totalled(steps):
        warn("left_repeats", f"{_count(right['repeated'], 'row')} of {new['relation']} {'matches' if right['repeated'] == 1 else 'match'} more than one row "
             f"{rows}, so a total over {new['relation']} counts {'it' if right['repeated'] == 1 else 'them'} more than once")
    none = left["rows"] and right["rows"] and left["unmatched"] == left["rows"]
    if mixed:
        warn("types", f"{_count(mixed, 'row')} {rows} {'has' if mixed == 1 else 'have'} a value of {_columns(ours)} that is a number on one side of the "
             f"join and text on the other, such as {example}. Such values never match" + (". No row matches" if none else ""))
    elif none:
        said = [f"{_columns([one])} holds {_kind(*kinds[at * 4:at * 4 + 2])} and {_columns([other])} holds {_kind(*kinds[at * 4 + 2:at * 4 + 4])}"
                for at, (one, other) in enumerate(zip(ours, theirs))
                if not (kinds[at * 4] and kinds[at * 4 + 2] or kinds[at * 4 + 1] and kinds[at * 4 + 3])]
        warn("no_match", f"No row {rows} matches a row of {new['relation']}" + (f". {'. '.join(said)}" if said else ""))
    return dict(known=True, left=left, right=right, warnings=warnings)


def _check_sql(steps, index):
    new, keys = steps["data"][index + 1], steps["joins"][index]["keys"]
    places = range(len(keys))

    def values(mine, clause):
        """Count the equal keys of one side. 5 and 5.0 are equal but differ as text, which a comparison with text uses."""
        columns = [_full(**key[side]) for key in keys for side in ("left", "right") if (key[side]["of"] == new["alias"]) == mine]
        return (f"(SELECT row_number() OVER () AS id,* FROM (SELECT count(*) AS n,{','.join(f'{column} AS k{at}' for at, column in enumerate(columns))} "
                f"{clause} GROUP BY {','.join(f'{column} COLLATE BINARY,typeof({column})' for column in columns)}))")
    match = " AND ".join("=".join(f"{'r' if key[side]['of'] == new['alias'] else 'l'}.k{at}" for side in ("left", "right")) for at, key in enumerate(keys))
    texts = ",".join(f"CAST(k{at} AS TEXT) AS t{at}" for at in places)
    missing = " OR ".join(f"k{at} IS NULL" for at in places)

    # Each WITH query is read as rarely as possible, because SQLite copies it for every use and SQLite 3.54 limits the copies.
    def side(table):
        """Count all rows, those without a key, and which kinds of values each key has."""
        kinds = "".join(f",coalesce(max(typeof(k{at}) {test}),0) AS {kind}{at}" for at in places for kind, test in (("number", "IN ('integer','real')"), ("text", "='text'")))
        return f"(SELECT coalesce(sum(n),0) AS n,coalesce(sum(n) FILTER (WHERE {missing}),0) AS missing{kinds} FROM {table})"

    def matched(table):
        return (f"(SELECT coalesce(sum(n),0) AS n,coalesce(sum(n) FILTER (WHERE m>1),0) AS repeated,"
                f"count(DISTINCT CASE WHEN m>1 THEN first END) AS keys FROM {table})")
    kinds = ",".join(f"{table}.{kind}{at}" for at in places for table in "lr" for kind in ("number", "text"))
    own = f"FROM {_name(new['relation'])} {_name(new['alias'])}"
    return (f"WITH _dh_l AS {ONCE}{values(False, ' '.join(view_steps.joined(steps, index + 1)))},\n_dh_r AS {ONCE}{values(True, own)},\n"
            f"_dh_m AS {ONCE}(SELECT l.id AS l,r.id AS r,l.n AS ln,r.n AS rn FROM _dh_l l JOIN _dh_r r ON {match}),\n"
            f"_dh_lm AS {ONCE}(SELECT l AS id,max(ln) AS n,sum(rn) AS m,min(r) AS first FROM _dh_m GROUP BY l),\n"
            f"_dh_rm AS {ONCE}(SELECT r AS id,max(rn) AS n,sum(ln) AS m,min(l) AS first FROM _dh_m GROUP BY r),\n"
            f"_dh_t AS (SELECT DISTINCT {texts} FROM _dh_r),\n"
            f"_dh_x AS {ONCE}(SELECT n,t0 FROM (SELECT n,{texts} FROM _dh_l WHERE id NOT IN (SELECT id FROM _dh_lm)) JOIN _dh_t USING ({','.join(f't{at}' for at in places)}))\n"
            f"SELECT l.n,l.missing,lm.n,lm.repeated,lm.keys,r.n,r.missing,rm.n,rm.repeated,rm.keys,x.n,x.example,{kinds} FROM {side('_dh_l')} l,{side('_dh_r')} r,"
            f"{matched('_dh_lm')} lm,{matched('_dh_rm')} rm,(SELECT coalesce(sum(n),0) AS n,min(t0) AS example FROM _dh_x) x")


def _count(number, noun):
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _columns(keys):
    return " and ".join(key["column"] for key in keys)


def _kind(numbers, text):
    return "numbers and text" if numbers and text else "numbers" if numbers else "text" if text else "no values"
