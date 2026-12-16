# SPDX-License-Identifier: GPL-3.0-only
"""Tests for the compact in-memory dependents index and its interval lookup."""

import random
import unittest

from datahorizon.calculation_index import DependentsIndex, STORED_FORMULA_LIMIT


class DependentsIndexTests(unittest.TestCase):
    def test_repeated_point_patterns_survive_replacement_and_cleanup(self):
        # Start on another sheet to exercise both signs of a packed offset.
        readers = [("Totals", row, 16384) for row in range(62, 68)]
        def inputs(row):
            return [("Data", row, 1, row, 1), ("Totals", row-1, 16384, row-1, 16384)]
        idx = DependentsIndex((key, rect) for key in readers for rect in inputs(key[1]))
        self.assertEqual(idx.affected([("Data", 63, 1, 63, 1)]), set(readers[1:]))
        idx.link(readers[2], inputs(64))
        idx.link(readers[3], [("Other", 1048576, 1, 1048576, 1)])
        self.assertEqual(idx.affected([("Data", 1, 1, 64, 1)]), set(readers[:3]))
        self.assertEqual(idx.affected([("Other", 1, 1, 1048576, 16384)]), set(readers[3:]))
        idx.unlink(readers[-1])
        self.assertEqual(idx.affected([("Data", 67, 1, 67, 1)]), set())
        for key in readers:
            idx.unlink(key)
        self.assertEqual(len(idx), 0)
        for sheet in ("Data", "Totals", "Other"):
            self.assertFalse(idx.has_readers_on(sheet))

    def test_point_and_rectangle_invalidation_match_full_scan_after_relinks(self):
        rng = random.Random(4231)
        sheets = ("A", "B", "C")
        rows = (1, 2, 63, 64, 65, 66, 128, 129, 1048576)
        cols = (1, 2, 3, 20, 16384)
        def key():
            return rng.choice(sheets), rng.choice(rows), rng.choice(cols)

        def rect():
            sheet, row, col = key()
            if rng.randrange(5):
                return sheet, row, col, row, col
            return sheet, row, col, max(row, rng.choice(rows)), max(col, rng.choice(cols))

        def scan(roots):
            found = set()
            pending = list(roots)
            while pending:
                sheet, r1, c1, r2, c2 = pending.pop()
                for reader, edges in links.items():
                    if reader in found:
                        continue
                    if any(s == sheet and a <= r2 and b <= c2 and r1 <= x and c1 <= y
                           for s, a, b, x, y in edges):
                        found.add(reader)
                        s, row, col = reader
                        pending.append((s, row, col, row, col))
            return found

        links = {key(): [rect() for _ in range(rng.randint(1, 3))] for _ in range(70)}
        pairs = [(reader, edge) for reader, edges in links.items() for edge in edges]
        rng.shuffle(pairs)
        idx = DependentsIndex(pairs)
        for step in range(150):
            reader = key()
            if step % 3:
                links[reader] = [rect() for _ in range(rng.randrange(4))]
                idx.link(reader, links[reader])
            else:
                links.pop(reader, None)
                idx.unlink(reader)
            roots = [rect(), rect()]
            self.assertEqual(len(idx), len(links))
            self.assertEqual(idx.affected(roots), scan(roots), (step, roots))

    def test_single_point_runs_with_late_edges_and_cycles(self):
        keys = [("S", row, 1) for row in range(1, 5)]
        points = [("S", row, 2, row, 2) for row in range(1, 5)]
        idx = DependentsIndex([*zip(keys, points), (keys[1], points[1]), (keys[2], points[1])])
        self.assertEqual(idx.affected([points[1]]), {keys[1], keys[2]})
        self.assertEqual(idx.affected([points[2]]), {keys[2]})
        idx.link(keys[1], [("S", 2, 1, 2, 1)])
        idx.link(keys[2], [("S", 3, 1, 3, 1)])
        self.assertEqual(idx.affected([points[1]]), set())
        self.assertEqual(idx.affected([("S", 2, 1, 3, 1)]), {keys[1], keys[2]})
        idx.unlink(keys[2])
        self.assertEqual(idx.affected([("S", 2, 1, 3, 1)]), {keys[1]})

    def test_single_cells_ranges_and_transitive_readers(self):
        s = "sheet-1"
        b1, c1, d1, e1 = (s, 1, 2), (s, 1, 3), (s, 1, 4), (s, 1, 5)
        idx = DependentsIndex([
            (b1, (s, 1, 1, 1, 1)),
            (c1, (s, 1, 2, 1, 2)),
            (d1, (s, 1, 1, 10, 1)),
            (e1, (s, 1, 26, 1, 26)),
        ])
        self.assertEqual(len(idx), 4)
        self.assertEqual(idx.affected([(s, 1, 1, 1, 1)]), {b1, c1, d1})
        self.assertEqual(idx.affected([(s, 5, 1, 5, 1)]), {d1})
        self.assertEqual(idx.affected([(s, 1, 26, 1, 26)]), {e1})
        self.assertEqual(idx.affected([(s, 50, 50, 50, 50)]), set())

    def test_bulk_single_edges_handle_duplicates_shared_readers_and_late_ranges(self):
        first, second, third = ("B", 10, 1), ("B", 11, 1), ("B", 12, 1)
        source = ("A", 64, 2, 64, 2)
        other = ("C", 65, 3, 65, 3)
        area = ("D", 1, 2, 3, 20)
        idx = DependentsIndex([(first, source), (first, source),
                               (second, source), (second, other),
                               (third, source), (third, area),
                               (first, area)])
        self.assertEqual(idx.affected([source]), {first, second, third})
        self.assertEqual(idx.affected([other]), {second})
        self.assertEqual(idx.affected([("D", 2, 5, 2, 5)]), {first, third})
        idx.unlink(first)
        idx.link(second, [other])
        self.assertEqual(idx.affected([source]), {third})
        idx.unlink(third)
        self.assertEqual(idx.affected([source, area]), set())
        self.assertEqual(idx.affected([other]), {second})

    def test_rectangle_roots(self):
        s = "sheet-1"
        r64 = (s, 100, 2)
        r65 = (s, 101, 2)
        rrange = (s, 102, 2)
        idx = DependentsIndex([
            (r64, (s, 64, 1, 64, 1)),
            (r65, (s, 65, 1, 65, 1)),
            (rrange, (s, 60, 5, 70, 5)),
        ])
        self.assertEqual(idx.affected([(s, 1, 1, 64, 16384)]), {r64, rrange})
        self.assertEqual(idx.affected([(s, 65, 1, 128, 16384)]), {r65, rrange})

    def test_relink_and_unlink(self):
        s = "sheet-1"
        f1 = (s, 1, 2)
        f2 = (s, 2, 2)
        idx = DependentsIndex()
        idx.link(f1, [(s, 1, 1, 1, 1), (s, 2, 1, 5, 1)])
        idx.link(f2, [(s, 1, 2, 1, 2)])
        self.assertEqual(len(idx), 2)
        self.assertEqual(idx.affected([(s, 1, 1, 1, 1)]), {f1, f2})
        self.assertEqual(idx.affected([(s, 4, 1, 4, 1)]), {f1, f2})

        # Relink f1 to read C1:C10 instead of A1 and A2:A5.
        idx.link(f1, [(s, 1, 3, 10, 3)])
        self.assertEqual(len(idx), 2)
        self.assertEqual(idx.affected([(s, 1, 1, 1, 1)]), set())
        self.assertEqual(idx.affected([(s, 4, 1, 4, 1)]), set())
        self.assertEqual(idx.affected([(s, 5, 3, 5, 3)]), {f1, f2})

        # Unlink f1.
        idx.unlink(f1)
        self.assertEqual(len(idx), 1)
        self.assertEqual(idx.affected([(s, 5, 3, 5, 3)]), set())
        self.assertEqual(idx.affected([(s, 1, 2, 1, 2)]), {f2})

        # Unlink missing key is a no-op.
        idx.unlink(f1)
        self.assertEqual(len(idx), 1)

    def test_prefix_sums_over_a_formula_column_stay_cheap(self):
        s = "sheet-1"
        precedents = []
        expected = set()
        for row in range(2, 2002):
            key = (s, row, 10)
            precedents.append((key, (s, row - 1, 10, row - 1, 10)))
            expected.add(key)
        for row in range(1, 2001):
            key = (s, row, 11)
            precedents.append((key, (s, 1, 10, row, 10)))
            expected.add(key)
        idx = DependentsIndex(precedents)
        self.assertEqual(len(idx), 4000)
        idx.checks = 0
        got = idx.affected([(s, 1, 10, 1, 10)])
        self.assertEqual(got, expected)
        self.assertLess(idx.checks, 200_000)

    def test_other_sheets_are_not_affected(self):
        s1, s2 = "sheet-1", "sheet-2"
        f1 = (s1, 1, 2)
        f2 = (s2, 1, 2)
        cross = (s2, 2, 2)
        idx = DependentsIndex([
            (f1, (s1, 1, 1, 10, 1)),
            (f2, (s2, 1, 1, 10, 1)),
            (cross, (s1, 1, 1, 10, 1)),
        ])
        self.assertEqual(idx.affected([(s1, 5, 1, 5, 1)]), {f1, cross})
        self.assertEqual(idx.affected([(s2, 5, 1, 5, 1)]), {f2})

    def test_wide_ranges_and_formula_with_no_precedents(self):
        s = "sheet-1"
        wide = (s, 1, 1)
        const = (s, 2, 1)
        idx = DependentsIndex()
        idx.link(wide, [(s, 10, 1, 20, 100)])
        idx.link(const, ())
        self.assertEqual(len(idx), 2)
        self.assertEqual(idx.affected([(s, 15, 50, 15, 50)]), {wide})
        self.assertEqual(idx.affected([(s, 15, 101, 15, 101)]), set())
        self.assertEqual(idx.affected([(s, 1, 1, 64, 16384)]), {wide})
        self.assertGreater(STORED_FORMULA_LIMIT, 0)


if __name__ == "__main__":
    unittest.main()
