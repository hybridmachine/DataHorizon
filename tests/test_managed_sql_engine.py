# SPDX-License-Identifier: GPL-3.0-only
"""End-to-end engine & REST/OpenAPI integration tests for M8 Managed SQL Mutations."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from datahorizon.engine import EngineError, Workbook
from datahorizon.service import CAPABILITIES, openapi
from datahorizon.workbook_code import activation, fingerprint


class ManagedSqlEngineTests(unittest.TestCase):
    def _create_fixture(self, temp, *, handler=None):
        path = Path(temp) / "managed_sql.dhwb"
        book = Workbook(path, create=True, handler=handler)
        t_cust = book.mutate({
            "action": "table_create",
            "operation_id": "op-t-cust",
            "expected_state": book.state(),
            "name": "Customers",
            "columns": [
                {"name": "code", "type": "text", "required": True, "unique": True},
                {"name": "name", "type": "text", "required": True},
                {"name": "active", "type": "boolean", "required": True},
            ],
        })["table"]["id"]
        t_ord = book.mutate({
            "action": "table_create",
            "operation_id": "op-t-ord",
            "expected_state": book.state(),
            "name": "Orders",
            "columns": [
                {"name": "cust_code", "type": "text", "required": True},
                {"name": "qty", "type": "integer", "required": True},
                {"name": "price", "type": "number", "required": True},
                {"name": "order_date", "type": "date", "required": False},
            ],
        })["table"]["id"]
        book.mutate({
            "action": "relationship_create",
            "operation_id": "op-rel",
            "expected_state": book.state(),
            "name": "orders_customer",
            "child_table": t_ord,
            "child_column": "cust_code",
            "parent_table": t_cust,
            "parent_column": "code",
        })
        book.mutate({
            "action": "table_insert",
            "operation_id": "op-seed-c",
            "expected_state": book.state(),
            "table": "Customers",
            "rows": [
                {"code": "C1", "name": "Acme", "active": True},
                {"code": "C2", "name": "Beta", "active": False},
            ],
        })
        book.mutate({
            "action": "table_insert",
            "operation_id": "op-seed-o",
            "expected_state": book.state(),
            "table": "Orders",
            "rows": [
                {"cust_code": "C1", "qty": 4, "price": 10.5, "order_date": "2026-12-01"},
                {"cust_code": "C1", "qty": 6, "price": 20.0, "order_date": "2026-12-05"},
            ],
        })
        return book, path, t_cust, t_ord

    def test_preview_execute_undo_redo_and_idempotent_receipt(self):
        from datahorizon import sql_mutations
        with tempfile.TemporaryDirectory() as temp:
            book, _path, _t_cust, _t_ord = self._create_fixture(temp)
            try:
                state0 = book.state()
                preview = sql_mutations.preview(book, {
                    "expected_state": state0,
                    "sql": "UPDATE Orders SET qty = qty + :delta WHERE cust_code = :c RETURNING cust_code, qty",
                    "parameters": [
                        {"name": "delta", "type": "integer", "nullable": False},
                        {"name": "c", "type": "text", "nullable": False},
                    ],
                    "values": {"delta": 3, "c": "C1"},
                })
                self.assertTrue(preview["can_apply"])
                self.assertFalse(preview["hooks_executed"])
                self.assertEqual(preview["summary"]["updated"], 2)
                self.assertEqual(preview["summary"]["net_rows"], 2)
                self.assertEqual(len(preview["samples"]), 2)
                self.assertEqual(preview["returning"]["rows"], [["C1", 7], ["C1", 9]])
                # Preview must not mutate state or data.
                self.assertEqual(book.state(), state0)

                op_req = {
                    "action": "sql_execute",
                    "operation_id": "op-sql-1",
                    "expected_state": state0,
                    "sql": "UPDATE Orders SET qty = qty + :delta WHERE cust_code = :c RETURNING cust_code, qty",
                    "parameters": [
                        {"name": "delta", "type": "integer", "nullable": False},
                        {"name": "c", "type": "text", "nullable": False},
                    ],
                    "values": {"delta": 3, "c": "C1"},
                    "review_digest": preview["review_digest"],
                }
                receipt = book.mutate(op_req)
                self.assertEqual(receipt["outcome"], "committed")
                self.assertEqual(receipt["sql_summary"]["net_rows"], 2)
                self.assertEqual(receipt["returning"]["rows"], [["C1", 7], ["C1", 9]])
                self.assertEqual(book.undo[-1][0], "SQL change (2 rows)")

                # Idempotent replay returns exact same receipt without re-executing!
                replay = book.mutate(op_req)
                self.assertEqual(replay, receipt)
                qtys = [r[0] for r in book.db.execute('SELECT qty FROM "Orders" ORDER BY "_dh_row_id"')]
                self.assertEqual(qtys, [7, 9])

                # Undo restores original values; Redo reapplies them!
                book.mutate({"action": "undo", "operation_id": "op-u1", "expected_state": book.state()})
                qtys = [r[0] for r in book.db.execute('SELECT qty FROM "Orders" ORDER BY "_dh_row_id"')]
                self.assertEqual(qtys, [4, 6])

                book.mutate({"action": "redo", "operation_id": "op-r1", "expected_state": book.state()})
                qtys = [r[0] for r in book.db.execute('SELECT qty FROM "Orders" ORDER BY "_dh_row_id"')]
                self.assertEqual(qtys, [7, 9])
            finally:
                book.close()

    def test_required_handler_and_binding_rollback_and_generated_edits(self):
        with tempfile.TemporaryDirectory() as temp:
            handler_path = Path(temp) / "handler.py"
            handler_path.write_text(
                "def on_change(ctx, changes): pass\n"
                "def on_structure(ctx, event): pass\n"
                "def on_table_structure(ctx, event): pass\n"
                "def on_code_structure(ctx, event): pass\n"
                "def on_table_change(ctx, changes):\n"
                "    for ch in changes:\n"
                "        after = ch.get('after')\n"
                "        if after:\n"
                "            for val in after.values():\n"
                "                if isinstance(val, int) and not isinstance(val, bool) and val > 50:\n"
                "                    raise ValueError('qty cap 50 exceeded')\n"
                "    ctx.set('Sheet1!C1', len(changes))\n",
                encoding="utf-8",
            )
            book, _path, _t_cust, _t_ord = self._create_fixture(temp, handler=handler_path)
            try:
                # Valid SQL UPDATE triggers on_table_change and commits generated Sheet1!C1 edit.
                book.mutate({
                    "action": "sql_execute",
                    "operation_id": "op-ok-sql",
                    "expected_state": book.state(),
                    "sql": "UPDATE Orders SET qty = 10 WHERE cust_code = 'C1'",
                })
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 3)["source"], "2")

                # Rule-violating SQL UPDATE rolls back ALL rows and leaves Sheet1!C1 untouched.
                with self.assertRaises(EngineError):
                    book.mutate({
                        "action": "sql_execute",
                        "operation_id": "op-bad-sql",
                        "expected_state": book.state(),
                        "sql": "UPDATE Orders SET qty = 99 WHERE cust_code = 'C1'",
                    })
                qtys = [r[0] for r in book.db.execute('SELECT qty FROM "Orders" ORDER BY "_dh_row_id"')]
                self.assertEqual(qtys, [10, 10])
                self.assertEqual(book.raw(book.sheet("Sheet1"), 1, 3)["source"], "2")

                # Direct SQLite edit bypasses handler and does not replay on refresh.
                direct = sqlite3.connect(_path)
                try:
                    direct.execute('UPDATE "Orders" SET qty = 200 WHERE "_dh_row_id" = 1')
                    direct.commit()
                finally:
                    direct.close()
                book.refresh()
                qtys = [r[0] for r in book.db.execute('SELECT qty FROM "Orders" ORDER BY "_dh_row_id"')]
                self.assertEqual(qtys, [200, 10])
            finally:
                book.close()

    def test_capabilities_and_openapi_expose_managed_sql(self):
        self.assertTrue(CAPABILITIES["managed_sql"])
        self.assertIn("sql_execute", CAPABILITIES["operations"])
        self.assertIn("managed_sql_matrix", CAPABILITIES)
        self.assertTrue(CAPABILITIES["python_sql"])
        self.assertTrue(CAPABILITIES["workbook_module_imports"])
        spec = openapi()
        self.assertIn("/v1/workbooks/{workbook}/sql/preview", spec["paths"])
        self.assertIn("SqlPreviewRequest", spec["components"]["schemas"])
        self.assertIn("SqlPreviewResponse", spec["components"]["schemas"])
        self.assertIn("SqlExecuteOperation", spec["components"]["schemas"])
        self.assertIn("sql_summary", spec["components"]["schemas"]["Receipt"]["properties"])


if __name__ == "__main__":
    unittest.main()
