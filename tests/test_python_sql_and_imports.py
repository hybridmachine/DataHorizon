# SPDX-License-Identifier: GPL-3.0-only
"""Tests for Add-On A (ctx.sql in macros/hooks) and Add-On B (workbook inter-module imports)."""
from pathlib import Path
import tempfile
import unittest

from datahorizon.engine import EngineError, Workbook
from datahorizon.workbook_code import activation, fingerprint


def _make_orders_workbook(temp):
    path = Path(temp) / "prog_sql.dhwb"
    book = Workbook(path, create=True)
    r1 = book.mutate({
        "action": "table_create",
        "operation_id": "op-t-orders",
        "expected_state": book.state(),
        "name": "Orders",
        "columns": [
            {"name": "code", "type": "text", "required": True, "unique": True},
            {"name": "qty", "type": "integer", "required": True},
            {"name": "status", "type": "text", "required": True},
            {"name": "due", "type": "date", "nullable": True} if False else {"name": "due", "type": "date", "required": False},
        ],
    })
    table_id = r1["table"]["id"]
    book.mutate({
        "action": "table_insert",
        "operation_id": "op-seed-orders",
        "expected_state": book.state(),
        "table": "Orders",
        "rows": [
            {"code": "A1", "qty": 5, "status": "open", "due": "2026-12-20"},
            {"code": "A2", "qty": 12, "status": "open", "due": "2026-12-25"},
            {"code": "A3", "qty": 2, "status": "closed", "due": None},
        ],
    })
    return book, path, table_id


def _save_module(book, op_id, name, source, macros=(), module_id=None):
    req = {
        "action": "module_save",
        "operation_id": op_id,
        "expected_state": book.state(),
        "fingerprint": fingerprint(book.db),
        "name": name,
        "source": source,
        "macros": list(macros),
    }
    if module_id is not None:
        req["module"] = module_id
    return book.mutate(req)


def _approve_current(book):
    info = activation(book)
    book.approved_code = {info["activation_key"]}
    return info["fingerprint"]


class WorkbookModuleImportsTests(unittest.TestCase):
    def test_macro_imports_sibling_workbook_module_and_stdlib(self):
        with tempfile.TemporaryDirectory() as temp:
            book = Workbook(Path(temp) / "imports.dhwb", create=True)
            try:
                m1 = _save_module(
                    book,
                    "op-m1",
                    "pricing",
                    "import math\nTAX = 0.1\ndef total(x):\n    return round(x * (1.0 + TAX), 2)\n",
                )
                _save_module(
                    book,
                    "op-m2",
                    "runner",
                    (
                        "import pricing\n"
                        "from pricing import total\n"
                        "def compute(ctx, amount):\n"
                        "    val = total(amount)\n"
                        "    ctx.set('Sheet1!A1', val)\n"
                        "    return val\n"
                    ),
                    macros=[{
                        "name": "compute",
                        "parameters": [{"name": "amount", "type": "number", "nullable": False}],
                        "result": {"type": "number", "nullable": False},
                    }],
                )
                fp = _approve_current(book)
                receipt = book.mutate({
                    "action": "macro_run",
                    "operation_id": "op-run",
                    "expected_state": book.state(),
                    "fingerprint": fp,
                    "module": "runner",
                    "macro": "compute",
                    "arguments": {"amount": 20.0},
                })
                self.assertEqual(receipt["macro_result"], 22.0)
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 1)["source"], "22")

                # Editing the imported helper changes the workbook code fingerprint,
                # so old operator approval no longer authorizes execution.
                _save_module(
                    book,
                    "op-m1-edit",
                    "pricing",
                    "TAX = 0.25\ndef total(x):\n    return round(x * (1.0 + TAX), 2)\n",
                    module_id=m1["module_id"],
                )
                with self.assertRaises(EngineError) as ctx_err:
                    book.mutate({
                        "action": "macro_run",
                        "operation_id": "op-run-unapproved",
                        "expected_state": book.state(),
                        "fingerprint": fingerprint(book.db),
                        "module": "runner",
                        "macro": "compute",
                        "arguments": {"amount": 20.0},
                    })
                self.assertEqual(ctx_err.exception.body["code"], "CODE_NOT_APPROVED")
            finally:
                book.close()

    def test_binding_imports_sibling_module_and_stdlib_not_shadowed(self):
        with tempfile.TemporaryDirectory() as temp:
            book = Workbook(Path(temp) / "binding_imports.dhwb", create=True)
            try:
                _save_module(
                    book,
                    "op-m-rules",
                    "rules",
                    "def validate_positive(v):\n    if float(v) < 0:\n        raise ValueError('negative')\n",
                )
                # Deliberately name a workbook module "json" to confirm stdlib cannot be shadowed.
                _save_module(
                    book,
                    "op-m-shadow",
                    "json",
                    "HIJACKED = True\n",
                )
                mod = _save_module(
                    book,
                    "op-m-hook",
                    "guard",
                    (
                        "import json\n"
                        "from rules import validate_positive\n"
                        "def on_cell(ctx, changes):\n"
                        "    assert not hasattr(json, 'HIJACKED')\n"
                        "    for ch in changes:\n"
                        "        if ch.get('col') != 1:\n"
                        "            continue\n"
                        "        after = ch.get('after')\n"
                        "        if after and after.get('source'):\n"
                        "            validate_positive(after['source'])\n"
                        "            ctx.set('Sheet1!B1', json.dumps({'ok': True}))\n"
                    ),
                )
                book.mutate({
                    "action": "binding_save",
                    "operation_id": "op-bind",
                    "expected_state": book.state(),
                    "fingerprint": fingerprint(book.db),
                    "event": "cell_change",
                    "scope": {"kind": "sheet", "sheet": "Sheet1"},
                    "module": mod["module_id"],
                    "function": "on_cell",
                    "required": True,
                })
                _approve_current(book)

                # Valid edit triggers binding importing sibling `rules` + real stdlib `json`.
                book.mutate({
                    "action": "edit",
                    "operation_id": "op-ok",
                    "expected_state": book.state(),
                    "sheet": "Sheet1",
                    "cells": [{"row": 1, "col": 1, "source": "7"}],
                })
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 2)["source"], '{"ok": true}')

                # Negative edit is rejected by sibling helper and rolls back cleanly.
                with self.assertRaises(EngineError) as ctx_err:
                    book.mutate({
                        "action": "edit",
                        "operation_id": "op-bad",
                        "expected_state": book.state(),
                        "sheet": "Sheet1",
                        "cells": [{"row": 1, "col": 1, "source": "-3"}],
                    })
                self.assertEqual(ctx_err.exception.body["code"], "BINDING_FAILED")
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 1)["source"], "7")
            finally:
                book.close()

    def test_sibling_module_executes_once_and_shares_state_across_bindings_in_one_round(self):
        for order, importer_name, target_name in (
            ("importer_first", "a_importer", "z_target"),
            ("target_first", "z_importer", "a_target"),
        ):
            with self.subTest(order=order), tempfile.TemporaryDirectory() as temp:
                book = Workbook(Path(temp) / f"shared_{order}.dhwb", create=True)
                try:
                    mod_target = _save_module(
                        book,
                        "op-m-target",
                        target_name,
                        (
                            "import sys\n"
                            "seen = []\n"
                            "sys._dh_target_inits = getattr(sys, '_dh_target_inits', 0) + 1\n"
                            "def run(ctx, changes):\n"
                            "    seen.append('target')\n"
                            "    ctx.set('Sheet1!B1', ','.join(seen) + ':' + str(sys._dh_target_inits))\n"
                        ),
                    )
                    mod_importer = _save_module(
                        book,
                        "op-m-importer",
                        importer_name,
                        (
                            f"import sys, {target_name}\n"
                            "def run(ctx, changes):\n"
                            f"    {target_name}.seen.append('importer')\n"
                            f"    ctx.set('Sheet1!C1', ','.join({target_name}.seen) + ':' + str(sys._dh_target_inits))\n"
                        ),
                    )
                    b_ids = sorted(
                        book.mutate({
                            "action": "binding_save",
                            "operation_id": op_id,
                            "expected_state": book.state(),
                            "fingerprint": fingerprint(book.db),
                            "event": "cell_change",
                            "scope": {"kind": "sheet", "sheet": "Sheet1"},
                            "module": mod_target["module_id"],
                            "function": "run",
                            "required": True,
                        })["binding_id"]
                        for op_id in ("op-b1", "op-b2")
                    )
                    ordered_mods = (
                        (mod_importer["module_id"], mod_target["module_id"])
                        if order == "importer_first"
                        else (mod_target["module_id"], mod_importer["module_id"])
                    )
                    for idx, (bid, mod_id) in enumerate(zip(b_ids, ordered_mods)):
                        book.mutate({
                            "action": "binding_save",
                            "operation_id": f"op-b-assign-{idx}",
                            "expected_state": book.state(),
                            "fingerprint": fingerprint(book.db),
                            "binding_id": bid,
                            "event": "cell_change",
                            "scope": {"kind": "sheet", "sheet": "Sheet1"},
                            "module": mod_id,
                            "function": "run",
                            "required": True,
                        })
                    _approve_current(book)

                    book.mutate({
                        "action": "edit",
                        "operation_id": "op-trigger",
                        "expected_state": book.state(),
                        "sheet": "Sheet1",
                        "cells": [{"row": 1, "col": 1, "source": "42"}],
                    })
                    b1 = book.raw(book.sheet("Sheet1"), 1, 2)["source"]
                    c1 = book.raw(book.sheet("Sheet1"), 1, 3)["source"]
                    if order == "importer_first":
                        self.assertEqual(c1, "importer:1")
                        self.assertEqual(b1, "importer,target:1")
                    else:
                        self.assertEqual(b1, "target:1")
                        self.assertEqual(c1, "target,importer:1")
                finally:
                    book.close()


class PythonCtxSqlTests(unittest.TestCase):
    def test_macro_ctx_sql_query_dml_hooks_and_single_undo(self):
        with tempfile.TemporaryDirectory() as temp:
            book, _path, table_id = _make_orders_workbook(temp)
            try:
                # Attach a table_change binding that logs count to Sheet1!A1 whenever Orders changes.
                mod_b = _save_module(
                    book,
                    "op-mod-b",
                    "audit",
                    (
                        "def on_orders(ctx, changes):\n"
                        "    res = ctx.sql('SELECT COUNT(*) FROM Orders WHERE status = :st', {'st': 'flagged'})\n"
                        "    ctx.set('Sheet1!A1', res['rows'][0][0])\n"
                    ),
                )
                book.mutate({
                    "action": "binding_save",
                    "operation_id": "op-bind-orders",
                    "expected_state": book.state(),
                    "fingerprint": fingerprint(book.db),
                    "event": "table_change",
                    "scope": {"kind": "table", "table": table_id},
                    "module": mod_b["module_id"],
                    "function": "on_orders",
                    "required": True,
                })
                _save_module(
                    book,
                    "op-mod-macro",
                    "ops",
                    (
                        "def flag_large(ctx, threshold):\n"
                        "    res = ctx.sql(\n"
                        "        'UPDATE Orders SET status = :st WHERE qty >= :min_qty RETURNING code, qty',\n"
                        "        {'st': 'flagged', 'min_qty': threshold},\n"
                        "    )\n"
                        "    assert res['mode'] == 'execute'\n"
                        "    return res['summary']['net_rows']\n"
                    ),
                    macros=[{
                        "name": "flag_large",
                        "parameters": [{"name": "threshold", "type": "integer", "nullable": False}],
                        "result": {"type": "integer", "nullable": False},
                    }],
                )
                fp = _approve_current(book)

                receipt = book.mutate({
                    "action": "macro_run",
                    "operation_id": "op-flag",
                    "expected_state": book.state(),
                    "fingerprint": fp,
                    "module": "ops",
                    "macro": "flag_large",
                    "arguments": {"threshold": 5},
                })
                self.assertEqual(receipt["macro_result"], 2)
                # Binding observed the uncommitted SQL UPDATE via ctx.sql SELECT and updated Sheet1!A1!
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 1)["source"], "2")

                # Single Undo reverses BOTH the macro's SQL UPDATE and the binding's Sheet1!A1 edit!
                book.mutate({
                    "action": "undo",
                    "operation_id": "op-undo-flag",
                    "expected_state": book.state(),
                })
                statuses = [row[0] for row in book.db.execute('SELECT status FROM "Orders" ORDER BY code')]
                self.assertEqual(statuses, ["open", "open", "closed"])
                # Undo itself ran the table_change binding, which saw 0 flagged rows!
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 1)["source"], "0")
            finally:
                book.close()

    def test_macro_ctx_sql_failure_rolls_back_all_writes(self):
        with tempfile.TemporaryDirectory() as temp:
            book, _path, _table_id = _make_orders_workbook(temp)
            try:
                _save_module(
                    book,
                    "op-mod-fail",
                    "bad_ops",
                    (
                        "def partial_then_fail(ctx):\n"
                        "    ctx.sql('UPDATE Orders SET status = :st WHERE code = :c', {'st': 'shipped', 'c': 'A1'})\n"
                        "    ctx.sql('DELETE FROM dh_meta')\n"
                        "    return 1\n"
                    ),
                    macros=[{
                        "name": "partial_then_fail",
                        "parameters": [],
                        "result": {"type": "integer", "nullable": False},
                    }],
                )
                fp = _approve_current(book)
                with self.assertRaises(EngineError) as ctx_err:
                    book.mutate({
                        "action": "macro_run",
                        "operation_id": "op-fail",
                        "expected_state": book.state(),
                        "fingerprint": fp,
                        "module": "bad_ops",
                        "macro": "partial_then_fail",
                        "arguments": {},
                    })
                self.assertEqual(ctx_err.exception.body["code"], "MACRO_CONTEXT")
                statuses = [row[0] for row in book.db.execute('SELECT status FROM "Orders" ORDER BY code')]
                self.assertEqual(statuses, ["open", "open", "closed"])
            finally:
                book.close()


if __name__ == "__main__":
    unittest.main()
