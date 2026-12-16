# SPDX-License-Identifier: GPL-3.0-only
"""Shared test helpers for Excel function parity test suites."""

from contextlib import closing
import math
from pathlib import Path
import random
import tempfile

from datahorizon.engine import Workbook
from datahorizon.formulas.arrays import ArrayValue, value_to_array
from datahorizon.formulas.errors import CELL_ERRORS, FormulaError
from datahorizon.formulas.evaluator import Calculator, RangeValue
from datahorizon.formulas.lambda_env import OMITTED, EtaFunctionValue, LambdaValue
from datahorizon.formulas.parser import Parser
from datahorizon.formulas.refs import ReferenceValue, _fold, split_ref
from datahorizon.formulas.registry import REGISTRY, load_module
from datahorizon.temporal import Temporal


def _normalize_cell_item(raw):
    if raw is None:
        return None
    if isinstance(raw, dict) and "kind" in raw:
        return raw
    if isinstance(raw, Temporal):
        return {"source": str(raw), "kind": raw.kind, "value": raw, "style": {}}
    if type(raw) is bool:
        return {"source": "TRUE" if raw else "FALSE", "kind": "boolean", "value": raw, "style": {}}
    if type(raw) in (int, float):
        return {"source": str(raw), "kind": "number", "value": raw, "style": {}}
    if isinstance(raw, str):
        if raw.startswith("="):
            return {"source": raw, "kind": "formula", "value": None, "style": {}}
        return {"source": raw, "kind": "text", "value": raw, "style": {}}
    raise TypeError(f"Unsupported test cell value: {raw!r}")


def _build_cell_store(cells, default_sheet, sheets):
    store = {}
    sheet_names = list(sheets) if sheets is not None else [default_sheet]
    known = {_fold(name): name for name in sheet_names}

    def ensure_sheet(name):
        folded = _fold(name)
        if folded not in known:
            known[folded] = name
            sheet_names.append(name)
        return known[folded]

    if cells:
        for key, raw in cells.items():
            if isinstance(key, str):
                sname, row, col = split_ref(key)
                target = ensure_sheet(default_sheet if sname is None else sname)
            elif isinstance(key, tuple) and len(key) == 2:
                target = ensure_sheet(default_sheet)
                row, col = key
            elif isinstance(key, tuple) and len(key) == 3:
                target = ensure_sheet(key[0])
                row, col = key[1], key[2]
            else:
                raise TypeError(f"Unsupported test cell key: {key!r}")
            item = _normalize_cell_item(raw)
            if item is not None:
                store[(target, row, col)] = item
    return store, sheet_names


def _make_calculator(
    cells=None,
    *,
    fixed_arrays=(),
    sheets=None,
    extra_modules=(),
    clock=None,
    rng_seed=None,
    sheet="Sheet1",
    seconds=2.0,
):
    for mod in extra_modules:
        load_module(mod)

    store, sheet_names = _build_cell_store(cells, sheet, sheets)
    by_sheet: dict[str, list[tuple[int, int, dict]]] = {}
    for (s, r, c), item in store.items():
        by_sheet.setdefault(s, []).append((r, c, item))
    for entries in by_sheet.values():
        entries.sort(key=lambda entry: (entry[0], entry[1]))

    sheet_map = {_fold(name): name for name in sheet_names}

    def read(target, row, col):
        return store.get((target, row, col))

    def resolve_sheet(name):
        canonical = sheet_map.get(_fold(name))
        if canonical is None:
            raise FormulaError("#REF!", "Referenced sheet does not exist")
        return canonical

    def scan(target, r1, c1, r2, c2):
        for r, c, item in by_sheet.get(target, ()):
            if r < r1:
                continue
            if r > r2:
                break
            if c1 <= c <= c2:
                yield r, c, item

    def sheet_order():
        return [(name, name) for name in sheet_names]

    rng = random.Random(rng_seed) if rng_seed is not None else None
    return Calculator(
        read,
        resolve_sheet,
        fixed_arrays=fixed_arrays,
        seconds=seconds,
        clock=clock,
        scan=scan,
        sheet_order=sheet_order,
        rng=rng,
    )


def eval_formula(
    source,
    cells=None,
    *,
    sheets=None,
    extra_modules=(),
    clock=None,
    rng_seed=None,
    sheet="Sheet1",
    cell=(1, 1),
    seconds=2.0,
):
    """Evaluate a formula string against an optional in-memory cell map.

    Supports sparse scanning (fast whole-row/column ranges), multi-sheet 3D spans
    via ``sheets=[...]``, deterministic ``rng_seed``, and ``current_cell`` context.
    """
    calc = _make_calculator(
        cells,
        sheets=sheets,
        extra_modules=extra_modules,
        clock=clock,
        rng_seed=rng_seed,
        sheet=sheet,
        seconds=seconds,
    )
    body = source[1:] if source.startswith("=") else source
    tree = Parser(body).parse()
    prev = calc.current_cell
    calc.current_cell = (sheet, cell[0], cell[1])
    try:
        result = calc.evaluate(tree, sheet)
        if result is OMITTED:
            return 0
        if isinstance(result, EtaFunctionValue):
            raise FormulaError("#NAME?", f"Unknown name: {result.name}")
        if isinstance(result, LambdaValue):
            raise FormulaError("#CALC!", "Lambda value cannot be a scalar result")
        if isinstance(result, ArrayValue):
            if result.is_scalar:
                scalar = result.rows[0][0]
                if isinstance(scalar, FormulaError):
                    raise scalar
                result = 0 if scalar is None else scalar
            else:
                raise FormulaError("#VALUE!", "Multi-cell array result requires eval_array")
        else:
            result = calc.deref_scalar(result)
            if isinstance(result, list):
                raise FormulaError("#VALUE!", "Range cannot be a scalar result")
        if isinstance(result, (int, float)) and not math.isfinite(result):
            raise FormulaError("#NUM!", "Non-finite result")
        return result
    finally:
        calc.current_cell = prev


def eval_array(
    source,
    cells=None,
    *,
    sheets=None,
    extra_modules=(),
    clock=None,
    rng_seed=None,
    sheet="Sheet1",
    cell=(1, 1),
    seconds=2.0,
):
    """Evaluate a formula returning an ArrayValue or scalar without erroring on multi-cell arrays."""
    calc = _make_calculator(
        cells,
        sheets=sheets,
        extra_modules=extra_modules,
        clock=clock,
        rng_seed=rng_seed,
        sheet=sheet,
        seconds=seconds,
    )
    body = source[1:] if source.startswith("=") else source
    tree = Parser(body).parse()
    prev = calc.current_cell
    calc.current_cell = (sheet, cell[0], cell[1])
    try:
        result = calc.evaluate(tree, sheet)
        if result is OMITTED:
            return 0
        if isinstance(result, EtaFunctionValue):
            raise FormulaError("#NAME?", f"Unknown name: {result.name}")
        if isinstance(result, LambdaValue):
            raise FormulaError("#CALC!", "Lambda value cannot be a cell result")
        if isinstance(result, ArrayValue):
            return result
        if isinstance(result, ReferenceValue):
            if result.is_single_cell:
                return calc.deref_scalar(result)
            return value_to_array(calc, result)
        if isinstance(result, RangeValue):
            return value_to_array(calc, result)
        if isinstance(result, (int, float)) and not math.isfinite(result):
            raise FormulaError("#NUM!", "Non-finite result")
        return result
    finally:
        calc.current_cell = prev


def assert_array_equal(test_case, actual, expected, *, tier=1, msg=None):
    """Assert that ``actual`` (ArrayValue) matches ``expected`` (ArrayValue or 2D sequence) element-wise."""
    test_case.assertIsInstance(
        actual,
        ArrayValue,
        f"Expected ArrayValue, got {type(actual).__name__} ({actual!r})" + (f" ({msg})" if msg else ""),
    )
    exp_rows = expected.rows if isinstance(expected, ArrayValue) else tuple(tuple(row) for row in expected)
    exp_shape = (len(exp_rows), len(exp_rows[0]) if exp_rows else 0)
    test_case.assertEqual(
        actual.shape,
        exp_shape,
        f"Shape mismatch: actual {actual.shape} != expected {exp_shape}" + (f" ({msg})" if msg else ""),
    )
    for r in range(exp_shape[0]):
        for c in range(exp_shape[1]):
            act = actual.rows[r][c]
            exp = exp_rows[r][c]
            cell_msg = f"cell ({r}, {c})" + (f" ({msg})" if msg else "")
            if isinstance(exp, FormulaError):
                test_case.assertIsInstance(act, FormulaError, f"Expected {exp.code}, got {act!r} at {cell_msg}")
                test_case.assertEqual(act.code, exp.code, cell_msg)
            elif isinstance(act, FormulaError) and isinstance(exp, str) and exp in CELL_ERRORS:
                test_case.assertEqual(act.code, exp, cell_msg)
            elif exp is None:
                test_case.assertIsNone(act, cell_msg)
            elif type(exp) is bool:
                test_case.assertIs(type(act), bool, cell_msg)
                test_case.assertEqual(act, exp, cell_msg)
            elif type(exp) in (int, float):
                assert_excel_close(test_case, act, exp, tier=tier, msg=cell_msg)
            else:
                test_case.assertEqual(act, exp, cell_msg)


def assert_excel_close(test_case, actual, expected, *, tier=1, msg=None):
    """Compare a numeric formula result against an Excel reference value at tier 0/1/2."""
    if type(actual) is bool or type(expected) is bool:
        test_case.assertIs(type(actual), type(expected), msg)
        test_case.assertEqual(actual, expected, msg)
        return
    if tier == 0:
        test_case.assertEqual(actual, expected, msg)
        return
    if tier == 1:
        rel_tol, abs_tol = 1e-12, 1e-15
    elif tier == 2:
        rel_tol, abs_tol = 1e-9, 1e-12
    else:
        raise ValueError(f"Unknown precision tier: {tier}")
    test_case.assertTrue(
        isinstance(actual, (int, float)) and math.isfinite(actual),
        f"Expected finite number, got {actual!r}" + (f" ({msg})" if msg else ""),
    )
    test_case.assertTrue(
        math.isclose(actual, expected, rel_tol=rel_tol, abs_tol=abs_tol),
        f"{actual!r} != {expected!r} within tier {tier} (rel={rel_tol}, abs={abs_tol})"
        + (f" ({msg})" if msg else ""),
    )


def assert_formula_error(test_case, source, expected_code, cells=None, **kwargs):
    """Assert that evaluating ``source`` raises FormulaError with ``expected_code``."""
    with test_case.assertRaises(FormulaError, msg=f"Expected {expected_code} for {source!r}") as caught:
        eval_formula(source, cells, **kwargs)
    test_case.assertEqual(caught.exception.code, expected_code, f"Formula {source!r}: {caught.exception}")


def verify_module_catalog(test_case, module_name):
    """Load ``module_name`` and execute every catalog example registered by it through Workbook."""
    mod = load_module(module_name)
    specs = [spec for spec in REGISTRY.values() if spec.handler.__module__ == mod.__name__]
    test_case.assertTrue(specs, f"Module {module_name!r} registered no functions")
    with tempfile.TemporaryDirectory() as temp:
        index = 0
        for spec in sorted(specs, key=lambda s: s.name):
            test_case.assertTrue(spec.signature, f"{spec.name} missing signature")
            test_case.assertTrue(spec.summary, f"{spec.name} missing summary")
            test_case.assertTrue(spec.rules, f"{spec.name} missing rules")
            test_case.assertTrue(spec.category, f"{spec.name} missing category")
            test_case.assertTrue(spec.examples, f"{spec.name} missing examples")
            for example in spec.examples:
                index += 1
                with closing(Workbook(Path(temp) / f"{index}.dhwb", create=True)) as book:
                    book.mutate({
                        "action": "edit",
                        "operation_id": f"example-{index}",
                        "expected_state": book.state(),
                        "cells": [*example.get("inputs", []), {"row": 1, "col": 1, "source": example["formula"]}],
                    })
                    cell = book.read("Sheet1", {"r2": 1, "c2": 1})["cells"][0]
                    test_case.assertEqual(cell["calculation"], "current", f"{spec.name}: {example['formula']}")
                    expected = example["result"]
                    if type(expected) is float:
                        assert_excel_close(test_case, cell["value"], expected, tier=1, msg=example["formula"])
                    else:
                        test_case.assertEqual(cell["value"], expected, f"{spec.name}: {example['formula']}")
