# SPDX-License-Identifier: GPL-3.0-only
"""Calculator-only fixed array contract. No native ownership is implied."""
import unittest

from datahorizon.formulas.arrays import MAX_SPILL_CELLS
from datahorizon.formulas.errors import FormulaError
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.spill import ArrayBounds
from formulas.helpers import _make_calculator, assert_array_equal


class FixedArrayTests(unittest.TestCase):
    def setUp(self):
        self.calc = _make_calculator({
            "A1": 1, "A2": 3, "A3": 5, "B1": 2, "B2": 4, "B3": 6,
            "D1": "=A1:A3*B1:B3", "D2": "=SUM(A1:A3*B1:B3)",
        })

    def fixed(self, body, rows, cols):
        return self.calc.evaluate_fixed_array(Parser(body).parse(), ("Sheet1", 1, 3), rows, cols)

    def test_corpus_product_and_scalar_aggregate(self):
        assert_array_equal(self, self.fixed("A1:A3*B1:B3", 3, 1), [[2], [12], [30]])
        assert_array_equal(self, self.fixed("SUM(A1:A3*B1:B3)", 1, 1), [[44]])
        self.assertEqual(self.calc.spilled_cells, {})
        self.assertIsNone(self.calc.current_cell)

    def test_clip_repeat_and_pad(self):
        assert_array_equal(self, self.fixed("A1:B3", 2, 1), [[1], [3]])
        assert_array_equal(self, self.fixed("A1:B2", 3, 3),
                           [[1, 2, "#N/A"], [3, 4, "#N/A"], ["#N/A"] * 3])
        assert_array_equal(self, self.fixed("A1:A2", 2, 2), [[1, 1], [3, 3]])
        assert_array_equal(self, self.fixed("A1:B1", 2, 2), [[1, 2], [1, 2]])
        assert_array_equal(self, self.fixed("42", 2, 2), [[42, 42], [42, 42]])
        assert_array_equal(self, self.fixed("1/(A1:A3-3)", 3, 1), [[-0.5], ["#DIV/0!"], [0.5]])

    def test_array_context_does_not_leak_into_precedents(self):
        assert_array_equal(self, self.fixed("D1:D2", 2, 1), [["#VALUE!"], ["#VALUE!"]])
        with self.assertRaises(FormulaError) as error:
            self.calc.evaluate(Parser("SUM(A1:A3*B1:B3)").parse(), "Sheet1")
        self.assertEqual(error.exception.code, "#VALUE!")

    def test_child_first_and_sparse_ranges(self):
        fixed = ArrayBounds("Sheet1", 1, 3, 3, 3)
        for expression, expected in (
            ("C3", 30), ("SUM(C2:C3)", 42), ("COUNTIF(C2:C3,30)", 1),
            ("SUBTOTAL(9,C2:C3)", 42), ("XMATCH(30,C2:C3,0,-1)", 2),
            ("SUM(C1#)", 2),
        ):
            with self.subTest(expression=expression):
                calc = _make_calculator({
                    "A1": 1, "A2": 3, "A3": 5, "B1": 2, "B2": 4, "B3": 6,
                    "C1": "=A1:A3*B1:B3", "E1": "=" + expression,
                }, fixed_arrays=[fixed])
                self.assertEqual(calc.cell("Sheet1", 1, 5), expected)
                self.assertEqual(calc.cell("Sheet1", 3, 3), 30)

    def test_reservation_blocks_growth_before_calculation(self):
        fixed = ArrayBounds("Sheet1", 1, 3, 3, 3)
        calc = _make_calculator({"B2": "=SEQUENCE(1,2)", "C1": "=42"}, fixed_arrays=[fixed])
        with self.assertRaises(FormulaError) as error:
            calc.cell("Sheet1", 2, 2)
        self.assertEqual(error.exception.code, "#SPILL!")
        self.assertNotIn(fixed.anchor, calc.cache)
        self.assertEqual(calc.cell("Sheet1", 2, 3), 42)

    def test_anchor_error_does_not_hide_other_elements(self):
        fixed = ArrayBounds("Sheet1", 1, 3, 3, 3)
        calc = _make_calculator({"C1": "=1/{0;2;4}", "D1": "=SUM(C2:C3)"}, fixed_arrays=[fixed])
        self.assertEqual(calc.cell("Sheet1", 1, 4), 0.75)
        with self.assertRaises(FormulaError) as error:
            calc.cell(*fixed.anchor)
        self.assertEqual(error.exception.code, "#DIV/0!")

    def test_cross_sheet_precedent_and_nested_operators(self):
        fixed = ArrayBounds("Sheet1", 1, 3, 3, 3)
        calc = _make_calculator({
            "C1": "=IF(A1:A3>1,A1:A3*2,0)", "A1": 1, "A2": 2, "A3": 3,
            ("Other", 1, 1): "=SUM(Sheet1!C2:C3)",
        }, fixed_arrays=[fixed])
        self.assertEqual(calc.cell("Other", 1, 1), 10)

    def test_fixed_formula_cannot_read_its_own_child(self):
        fixed = ArrayBounds("Sheet1", 1, 3, 3, 3)
        for formula in ("=C2", "=SUM(C2:C3)"):
            calc = _make_calculator({"C1": formula}, fixed_arrays=[fixed])
            with self.assertRaises(FormulaError) as error:
                calc.cell("Sheet1", 1, 3)
            self.assertEqual(error.exception.code, "#CYCLE!")

    def test_fixed_single_cell_does_not_grow(self):
        fixed = ArrayBounds("Sheet1", 1, 3, 1, 3)
        calc = _make_calculator({"C1": "=SEQUENCE(3)", "C2": 9}, fixed_arrays=[fixed])
        self.assertEqual(calc.cell("Sheet1", 1, 3), 1)
        self.assertEqual(calc.cell("Sheet1", 2, 3), 9)
        self.assertFalse(calc.spilled_cells)

    def test_limit_and_interruption_restore_context(self):
        self.assertEqual(self.fixed("1", 256, 256).size, MAX_SPILL_CELLS)
        for rows, cols, expected in ((256, 257, "#LIMIT!"), (0, 1, "#CALC!")):
            with self.assertRaises(FormulaError) as error:
                self.fixed("D1", rows, cols)
            self.assertEqual(error.exception.code, expected)
        self.assertEqual(self.calc.cache, {})
        self.calc.current_cell = ("Sheet1", 2, 3)
        with self.assertRaises(FormulaError):
            self.fixed("A1:A65537", 1, 1)
        self.assertEqual(self.calc.current_cell, ("Sheet1", 2, 3))
        self.assertIsNone(self.calc._array_anchor)
