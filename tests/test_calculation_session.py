# SPDX-License-Identifier: GPL-3.0-only
"""Errors that the session keeps as results hold no frames, whoever raised them before or raises them later."""
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from datahorizon import calculation_session, calculation_worker
from datahorizon.calculation_session import SessionCalculationStore
from datahorizon.calculation_wait import SnapshotStoredCalculator, StoredValueReader
from datahorizon.engine import Workbook
from datahorizon.formula import Calculator, FormulaError, Parser
from datahorizon.formulas.arrays import ArrayValue
from datahorizon.formulas.errors import Unmaintainable
from datahorizon.formulas.spill import SpillRect


def raised(error):
    """The error as a formula leaves it: raised and handled while another one was handled."""
    try:
        try:
            1 / 0
        except ZeroDivisionError as cause:
            raise error from cause
    except FormulaError:
        return error


def kept_errors(session):
    """All errors that a session store refers to, by the place where it keeps them."""
    for name in ("_results", "_overflow", "_clock_recheck"):
        for key, value in getattr(session, name).items():
            if isinstance(value, FormulaError):
                yield (name, key), value
    for spills in session._spills_by_sheet.values():
        for key, rect in spills.items():
            for value in rect.array.iter_flat():
                if isinstance(value, FormulaError):
                    yield ("spill", key), value
    for cells in session._spilled_by_sheet.values():
        for key, (_, value) in cells.items():
            if isinstance(value, FormulaError):
                yield ("spilled", key), value


class SessionErrorTests(unittest.TestCase):
    def assert_no_frames(self, session, places=None):
        found = dict(kept_errors(session))
        self.assertEqual([place for place, error in found.items()
                          if error.__traceback__ or error.__context__ or error.__cause__], [])
        if places is not None:
            self.assertEqual(set(found), places)

    def assert_error(self, reader, *cell):
        """Not assertRaises: it removes the traceback from the error."""
        try:
            reader.cell(*cell)
        except FormulaError:
            return
        self.fail("No error")

    def test_kept_error_is_the_same_error_without_frames(self):
        key = "s", 1, 1
        for error in (FormulaError("#N/A"), FormulaError("#DIV/0!", "Division by zero"),
                      FormulaError("#LIMIT!", "Late", storable=False, timeout=True), Unmaintainable(), Unmaintainable("Odd")):
            for kind in ("clock", "overflow"):
                with self.subTest(error=str(error), kind=kind):
                    session = SessionCalculationStore()
                    raised(error)
                    session.publish([(key, error, (), kind)])
                    self.assertIsNotNone(error.__traceback__)  # Whoever is still handling it keeps its traceback.
                    self.assert_no_frames(session, {("_overflow" if kind == "overflow" else "_results", key)})
                    for read in (lambda: session.result(key)[1], lambda: session.results_in(("s", 1, 1, 9, 9))[key],
                                 lambda: session.snapshot_for_consumer()[0][key]):
                        value = read()
                        self.assertEqual((type(value), value.args, vars(value)), (type(error), error.args, vars(error)))
                        raised(value)
                        self.assert_no_frames(session)

    def test_array_with_errors_is_kept_without_frames(self):
        session, key = SessionCalculationStore(), ("s", 1, 1)

        def publish():
            error = raised(FormulaError("#DIV/0!", "Division by zero"))
            rect = SpillRect("s", 1, 1, 3, 1, ArrayValue(((1,), (error,), (error,))))
            return session.publish([], spills={key: rect}, spilled_cells={("s", row, 1): (key, error) for row in (2, 3)})
        self.assertEqual(publish(), (True, set()))
        places = {("spill", key), ("spilled", ("s", 2, 1)), ("spilled", ("s", 3, 1))}
        self.assert_no_frames(session, places)
        self.assertEqual(len({id(error) for _, error in kept_errors(session)}), 1)  # One error may fill a large array.
        for read in (lambda: session.spilled_in("s", 1, 1, 9, 9), lambda: session.spilled_in("s", 2, 1, 3, 1),
                     lambda: session.snapshot_for_consumer()[1]["s"]):
            cells = read()
            self.assertEqual({cell: (origin, value.code) for cell, (origin, value) in cells.items()},
                             {("s", row, 1): (key, "#DIV/0!") for row in (2, 3)})
            raised(cells["s", 2, 1][1])
            self.assert_no_frames(session, places)
        # The same values again are no change, or each pass that reads the array would invalidate its dependents.
        self.assertEqual(publish(), (False, set()))

    def test_batch_copies_an_array_with_errors_once(self):
        """Each formula has its own calculator, and each takes over the whole array."""
        count = 40
        for formula, copied, value in (("=1/MOD(SEQUENCE(600),2)", 1, 1), ("=SEQUENCE(600)", 0, 6)):
            with (self.subTest(formula), tempfile.TemporaryDirectory() as temp,
                  closing(Workbook(Path(temp) / "array.dhwb", create=True)) as book):
                sheet = book.sheet("Sheet1")
                cells = [dict(row=1, col=1, source=formula)] + [
                    dict(row=row, col=3, source="=IFERROR(A6,A5)+0*YEAR(TODAY())") for row in range(1, count + 1)]
                book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(), cells=cells))
                book.start_calculation_worker()
                self.assertTrue(book.wait_for_calculation(timeout=30)["completed"])
                with book.lock:
                    snapshot, _, clock, candidates = book.worker._snapshot_context()
                keys = [(sheet, row, 3) for row in range(1, count + 1)]
                for key in keys:
                    del snapshot._results[key]  # As if only the array had been published so far.
                copies, scans, scan = [], [], ArrayValue.iter_flat

                def copy(rows):
                    copies.append(len(rows))
                    return ArrayValue(rows)

                def counted(array):
                    scans.append(array.height)
                    return scan(array)

                with (patch.object(calculation_session, "ArrayValue", copy), patch.object(ArrayValue, "iter_flat", counted),
                      patch.object(calculation_worker, "_Calculator", wraps=calculation_worker._Calculator) as calculators):
                    results = calculation_worker.evaluate_clock_keys(
                        book.path, None, keys, lambda: None, session_snapshot=snapshot, spill_candidates=candidates, clock=clock)
                self.assertEqual({key: item for key, item, *_ in results[3]}, dict.fromkeys(keys, value))
                self.assertEqual(calculators.call_count, count)
                self.assertEqual((copies, scans), ([600] * copied, []))
                # The next batch may use the same snapshot, and must not find the frames of this one.
                self.assertEqual(snapshot._copies, {})
                with book.lock:
                    self.assert_no_frames(book.session)

    def test_consumer_snapshot_copies_only_sheets_with_errors(self):
        session = SessionCalculationStore()
        for sheet, value in (("plain", 2), ("errors", raised(FormulaError("#N/A")))):
            key = sheet, 1, 1
            session.publish([(key, 1, (), "volatile")], spills={key: SpillRect(sheet, 1, 1, 2, 1, ArrayValue(((1,), (value,))))},
                            spilled_cells={(sheet, 2, 1): (key, value)})
        with patch.object(calculation_session, "_keep_entry", wraps=calculation_session._keep_entry) as keep:
            cells = session.snapshot_for_consumer()[1]
            self.assertEqual([call.args[0][0][0] for call in keep.call_args_list], ["errors"])
            keep.reset_mock()
            self.assertEqual(session.spilled_in("plain", 1, 1, 9, 9), cells["plain"])
            self.assertEqual(keep.call_count, 0)
        self.assertEqual((cells["plain"], cells["errors"]["errors", 2, 1][1].code), ({("plain", 2, 1): (("plain", 1, 1), 2)}, "#N/A"))
        session.advance_clock()
        self.assertEqual((session.snapshot_for_consumer()[1], session._error_sheets), ({}, set()))

    def test_replaced_array_updates_the_marks_and_outdates_copies(self):
        key, other = ("s", 1, 1), ("s", 1, 3)

        def publish(session, origin, rect):
            cells = {("s", rect.r1 + row, rect.c1): (origin, rect.array.rows[row][0]) for row in (1, 2)}
            return session.publish([], spills={origin: rect}, spilled_cells=cells)[0]

        def array(origin, value):
            return SpillRect("s", 1, origin[2], 3, origin[2], ArrayValue(((1,), (value,), (3,))))

        def check(session, value):
            """The array holds the value everywhere, and no reader can leave frames in what is kept."""
            rect, shown = session.spill_rect(key), session.spilled_in("s", 1, 1, 9, 9)
            self.assertEqual(session.kept_spill_rect(key).errors, value == "#N/A")
            for read in (rect.array.rows[1][0], shown["s", 2, 1][1], session.snapshot_for_consumer()[1]["s"]["s", 2, 1][1]):
                self.assertEqual(getattr(read, "code", read), value)
            for error in (*rect.array.iter_flat(), *session.spill_rect(other).array.iter_flat(), *(item for _, item in shown.values())):
                if isinstance(error, FormulaError):
                    raised(error)
            self.assert_no_frames(session)

        for beside in (7, FormulaError("#NUM!")):  # The other array keeps the sheet's cells when this one is replaced.
            with self.subTest(beside=beside):
                session = SessionCalculationStore()
                publish(session, other, array(other, beside))
                self.assertTrue(publish(session, key, array(key, raised(FormulaError("#N/A")))))
                check(session, "#N/A")
                copy = session.spill_rect(key)
                self.assertFalse(publish(session, key, copy))
                self.assertTrue(publish(session, key, array(key, 5)))
                check(session, 5)
                self.assertTrue(publish(session, key, copy))  # Its original was replaced, so this is a change back.
                check(session, "#N/A")
                self.assertTrue(publish(session, key, array(key, 5)))
                self.assertTrue(publish(session, key, array(key, raised(FormulaError("#N/A")))))
                check(session, "#N/A")

    def test_no_error_is_shared_by_all_formulas(self):
        """An error that lives as long as the process would collect the frames of every formula that raises it."""
        calc = Calculator(lambda *key: None, lambda name: name, seconds=30)
        with self.assertRaises(FormulaError):
            calc.evaluate(Parser("SUM({1;2;3}+{1;2})").parse(), "s")
        modules = [module for name, module in sys.modules.items() if name.startswith("datahorizon.")]
        self.assertIn("datahorizon.formulas.fn_dynamic_arrays", {module.__name__ for module in modules})
        self.assertEqual([(module.__name__, name) for module in modules for name, value in vars(module).items()
                          if isinstance(value, FormulaError)], [])

    def test_errors_kept_by_the_worker_hold_no_frames(self):
        formulas = {"A1": "=IF(YEAR(TODAY())>B1,1/0,1)", "A2": "=A40+TODAY()/0", "A3": "=VLOOKUP(TODAY(),B1:C5,2,FALSE)",
                    "A4": "=A1+1", "A5": "=IFERROR(A2,7)", "E1": "=SEQUENCE(3)/(SEQUENCE(3)-2)", "F1": "=SUM(E1:E3)",
                    "G1": "=IFERROR(E2,9)", "H1": "=SEQUENCE(3)+{1;2}", "I1": "=SUM(H1:H3)"}
        with tempfile.TemporaryDirectory() as temp, closing(Workbook(Path(temp) / "errors.dhwb", create=True)) as book:
            sheet = book.sheet("Sheet1")
            place = lambda name: (int(name[1:]), ord(name[0]) - 64)
            cells = [dict(row=place(name)[0], col=place(name)[1], source=source) for name, source in formulas.items()]
            # Rows of another batch raise the error again from what the session kept.
            cells += [dict(row=row, col=10, source="=A$1+E$2") for row in range(1, 401)]
            book.mutate(dict(action="edit", operation_id=uuid.uuid4().hex, expected_state=book.state(), cells=cells))
            book.start_calculation_worker()
            self.assertTrue(book.wait_for_calculation(timeout=30)["completed"])
            with book.lock:
                self.assertEqual({name: getattr(value, "code", value) for name in formulas
                                  for value in [book.session.result((sheet, *place(name)))[1]]},
                                 dict(A1="#DIV/0!", A2="#VALUE!", A3="#N/A", A4="#DIV/0!", A5=7, E1=-1, F1="#DIV/0!", G1=9,
                                      H1=2, I1="#N/A"))
                self.assert_no_frames(book.session)
                self.assertGreater(len(dict(kept_errors(book.session))), 400)
                shown = book.read(sheet, dict(r1=1, c1=1, r2=5, c2=10))["cells"]
                self.assertIn(("#DIV/0!", "#DIV/0!"), {(cell["display"], cell.get("error")) for cell in shown})
                reader = StoredValueReader(book, deadline=time.monotonic() + 30)
                for name in ("A1", "A2", "E2", "H3", "I1"):
                    self.assert_error(reader, sheet, *place(name))
                calc = book.calculator(seconds=30)
                for name in ("A1", "A4", "E2", "F1"):
                    self.assert_error(calc, sheet, *place(name))
                self.assert_no_frames(book.session)
                # An export can read a million cells from one snapshot, and many of them can share an error.
                copied = SnapshotStoredCalculator(book, pinned_state=book.state(), session_snap=book.session.snapshot_for_consumer(),
                                                  unserved_snap=frozenset(), use_main_store=True, fallback_factory=None)
                for name in ("A1", "E2", "H3"):
                    self.assert_error(copied, sheet, *place(name))
                held = [*copied.session_snap[0].values(), *(value for _, value in copied.spilled_cells.values()),
                        *(value for _, value in reader.spilled_cells.values())]
                self.assertEqual([error for error in held if isinstance(error, FormulaError) and error.__traceback__], [])


if __name__ == "__main__":
    unittest.main()
