# SPDX-License-Identifier: GPL-3.0-only
"""What the wizard says about a join: suggestions, repeated rows, keys that cannot match, and the preview of its steps."""

from collections import Counter, defaultdict
from contextlib import closing
import random
import unittest

from datahorizon import view_joins, view_steps
from test_view_steps import CATALOG, VALUES, filled


class CountTests(unittest.TestCase):
    def test_the_counts_agree_with_the_join_itself(self):
        """Compare the grouped counts with every row that SQLite joins, over columns of every affinity and collation."""
        rnd, identity, seen = random.Random(7), dict(Sales="_row", People="_row", Orders="_dh_row_id", Places="x y"), Counter()
        for turn in range(400):
            with closing(filled(rnd)) as db:
                db.execute('UPDATE Raw SET "x y"=rowid')
                for table in ("Sales", "People", "Orders", "Raw"):  # Few values, so that many of them repeat.
                    few = rnd.sample(VALUES + ["5", "5.0", "'5'", "'5.0'"], 4)
                    for row in range(1, 12):
                        db.execute(f"UPDATE {table} SET Code={rnd.choice(few)} WHERE rowid={row}")
                data = [dict(relation=rnd.choice(list(identity))) for _ in range(rnd.randint(2, 3))]
                aliases = [f"t{index}" for index in range(len(data))]
                for item, alias in zip(data, aliases):
                    item["alias"] = alias
                joins = []
                for index in range(1, len(data)):
                    keys = []
                    for _ in range(rnd.choice([1, 1, 2])):
                        def column(at):
                            names = [entry["name"] for entry in CATALOG[data[at]["relation"].lower()]["columns"]]
                            return dict(of=aliases[at], column="Code" if rnd.random() < .7 else rnd.choice(names))
                        pair = [column(rnd.randrange(index)), column(index)]
                        rnd.shuffle(pair)
                        keys.append(dict(zip(("left", "right"), pair)))
                    joins.append(dict(keep=rnd.choice(["matching", "all_left"]), keys=keys))
                steps = view_steps.normalize(dict(data=data, joins=joins, columns=[dict(value=dict(total="count"))]), CATALOG)
                for index, join in enumerate(steps["joins"]):
                    found = view_joins._check(steps, index, lambda sql: db.execute(sql).fetchall())
                    ids = [f'{alias}."{identity[item["relation"]]}"' for alias, item in zip(aliases, data)][:index + 2]
                    missing = [" OR ".join(f'{key[side]["of"]}."{key[side]["column"]}" IS NULL' for key in join["keys"] for side in ("left", "right")
                                           if (key[side]["of"] == aliases[index + 1]) == new) for new in (False, True)]
                    prefix, own = " ".join(view_steps.joined(steps, index + 1)), f"FROM {data[index + 1]['relation']} {aliases[index + 1]}"
                    every = [Counter(dict.fromkeys(db.execute(f"SELECT {','.join(columns)} {clause}"), 0))
                             for columns, clause in ((ids[:-1], prefix), (ids[-1:], own))]
                    matches = [defaultdict(set), defaultdict(set)]
                    for row in db.execute(f"SELECT {','.join(ids)} {prefix} JOIN {own[5:]} ON {view_steps.on(join['keys'])}"):
                        matches[0][row[:-1]].add(row[-1:])
                        matches[1][row[-1:]].add(row[:-1])
                    for side, rows, matched, clause, empty in zip(("left", "right"), every, matches, (prefix, own), missing):
                        repeated = [frozenset(others) for others in matched.values() if len(others) > 1]
                        self.assertEqual(found[side], dict(
                            rows=len(rows), without_key=db.execute(f"SELECT count(*) {clause} WHERE {empty}").fetchone()[0],
                            unmatched=len(rows) - len(matched), repeated=len(repeated), repeated_keys=len(set(repeated))), (steps, side))
                    kinds = {warning["kind"] for warning in found["warnings"]}
                    self.assertEqual("right_repeats" in kinds, found["left"]["repeated"] > 0)
                    seen.update(kinds or ["fine"])
        self.assertGreater(min(seen[kind] for kind in ("right_repeats", "types", "no_match", "fine")), 10, seen)


if __name__ == "__main__":
    unittest.main()
