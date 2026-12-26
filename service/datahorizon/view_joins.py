# SPDX-License-Identifier: GPL-3.0-only
"""What the wizard says about joins: which columns could connect the data, and which rows a join repeats.

Both answers come from the present data, so they run as jobs of ``query_jobs`` on a private copy, with a time limit. SQLite
compares the values, with the same columns in the same places as in the view. So NULL, numbers against text, and
collations count as they do there. Equal values are counted once, so the check stays fast where the join itself makes very many rows.

The check looks at the data before any filter. A filter can only remove rows, so it can make a warning unnecessary, never
a join without a warning wrong. When the time is up, the answer says that DataHorizon does not know.
"""

import re
import sqlite3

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
        return dict(suggestions=_suggest(plan, ask))
    return dict(joins=[_check(plan["steps"], index, ask) for index in range(len(plan["steps"]["joins"]))])


# --- Suggestions ----------------------------------------------------------------------------------------------------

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
        for column in entry[new["alias"]]["columns"] if item["relation"] != new["relation"] else ():
            left = names.get(view_steps.fold(column["name"]))
            if left is not None and left not in view_steps.HIDDEN and pair(item, left, column["name"]) not in seen:
                same.append((item, left, column["name"]))
    late = False
    for item in earlier:
        pairs = [(left, right) for entry, left, right in same[:MAX_CANDIDATES] if entry is item]
        counts, own = None, [_OWN_NUMBER.fullmatch(left) is not None for left, _ in pairs]
        if pairs and not late:
            def names(side):
                return ",".join(f"{_name(pair[side])} AS k{at}" for at, pair in enumerate(pairs))
            whole = "typeof(k{0})='integer' OR typeof(k{0})='real' AND k{0}=CAST(k{0} AS INTEGER)"
            try:  # One look at each table, however many columns have the same name.
                (counts,) = ask(f"WITH _dh_l AS {ONCE}(SELECT {names(0)} FROM {_name(item['relation'])} LIMIT {SAMPLE}), _dh_r AS {ONCE}(SELECT {names(1)} FROM "
                                f"{_name(new['relation'])}) SELECT " + ",".join(
                                    f"(SELECT count(k{at}) FROM _dh_l),(SELECT coalesce(sum(k{at} IN (SELECT k{at} FROM _dh_r)),0) FROM _dh_l)"
                                    for at in range(len(pairs))) + "".join(
                                        f",(SELECT min(count(k{at})=count(DISTINCT k{at}),count(k{at})=sum({whole.format(at)})) FROM {side})" if own[at] else ",0"
                                        for at in range(len(pairs)) for side in ("_dh_l", "_dh_r")))
            except EngineError as error:
                if error.body["code"] != "TIMEOUT":
                    raise
                late = True
        for at, (left, right) in enumerate(pairs):
            sampled, matched = counts[2 * at:2 * at + 2] if counts else (None, None)
            if matched == 0:
                continue  # Values that never match do not connect anything, whatever the columns are called.
            if own[at] and (counts is None or all(counts[2 * (len(pairs) + at):][:2])):
                continue  # Each table numbers its own rows, so the 7 of one has nothing to do with the 7 of the other.
            found.append(dict(keys=[pair(item, left, right)], basis="name", matched=matched, sampled=sampled, reason=(
                f"{item['relation']} and {new['relation']} both have {left}. " + (
                    "There was no time to compare the values" if matched is None else
                    f"{matched:,} of the first {sampled:,} values in {item['relation']} are in {new['relation']}"))))
    return sorted(found, key=lambda item: (item["basis"] != "relationship", item["matched"] is None, -(item["matched"] or 0) / (item["sampled"] or 1)))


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

    def side(table, found):
        return (f"(SELECT coalesce(sum(n),0) FROM {table}),(SELECT coalesce(sum(n),0) FROM {table} WHERE {missing}),(SELECT coalesce(sum(n),0) FROM {found}),"
                f"(SELECT coalesce(sum(n),0) FROM {found} WHERE m>1),(SELECT count(DISTINCT first) FROM {found} WHERE m>1)")
    kinds = ",".join(f"(SELECT coalesce(max(typeof(k{at}) {test}),0) FROM {table})" for at in places for table in ("_dh_l", "_dh_r")
                     for test in ("IN ('integer','real')", "='text'"))
    own = f"FROM {_name(new['relation'])} {_name(new['alias'])}"
    return (f"WITH _dh_l AS {ONCE}{values(False, ' '.join(view_steps.joined(steps, index + 1)))},\n_dh_r AS {ONCE}{values(True, own)},\n"
            f"_dh_m AS {ONCE}(SELECT l.id AS l,r.id AS r,l.n AS ln,r.n AS rn FROM _dh_l l JOIN _dh_r r ON {match}),\n"
            f"_dh_lm AS {ONCE}(SELECT l AS id,max(ln) AS n,sum(rn) AS m,min(r) AS first FROM _dh_m GROUP BY l),\n"
            f"_dh_rm AS {ONCE}(SELECT r AS id,max(rn) AS n,sum(ln) AS m,min(l) AS first FROM _dh_m GROUP BY r),\n"
            f"_dh_t AS (SELECT DISTINCT {texts} FROM _dh_r),\n"
            f"_dh_x AS {ONCE}(SELECT n,t0 FROM (SELECT n,{texts} FROM _dh_l WHERE id NOT IN (SELECT id FROM _dh_lm)) JOIN _dh_t USING ({','.join(f't{at}' for at in places)}))\n"
            f"SELECT {side('_dh_l', '_dh_lm')},{side('_dh_r', '_dh_rm')},(SELECT coalesce(sum(n),0) FROM _dh_x),(SELECT min(t0) FROM _dh_x),{kinds}")


def _count(number, noun):
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _columns(keys):
    return " and ".join(key["column"] for key in keys)


def _kind(numbers, text):
    return "numbers and text" if numbers and text else "numbers" if numbers else "text" if text else "no values"
