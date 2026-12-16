# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive engine, evaluator, enforcement, undo, hook, audit, direct-SQLite, and calc-isolation tests for v15 data validation."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

from datahorizon import validations
from datahorizon.calculation_freshness import CALCULATION_VERSION
from datahorizon.engine import EngineError, Workbook
from datahorizon.recovery import inspect_inputs, inspect_native


class DataValidationEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "book.dhwb"
        self.book = Workbook(self.path, create=True)
        self.addCleanup(self.book.close)
        self.sheet = self.book.sheet("Sheet1")

    def op(self, action, **kwargs):
        return self.book.mutate({
            "action": action,
            "operation_id": str(uuid.uuid4()),
            "expected_state": self.book.state(),
            **kwargs,
        })

    def edit(self, cells, *, sheet="Sheet1"):
        return self.op("edit", sheet=sheet, cells=cells)

    def cell(self, row, col, *, sheet="Sheet1"):
        res = self.book.read(sheet, {"r1": row, "c1": col, "r2": row, "c2": col})
        return res["cells"][0] if res["cells"] else None

    # ------------------------------------------------------------------
    # 1. Native format v15 auto-upgrade, schema gate, Undo & calc isolation
    # ------------------------------------------------------------------

    def test_v15_auto_upgrade_undo_redo_and_calc_isolation(self):
        self.assertEqual(self.book.info()["format_version"], 9)
        self.assertEqual(self.book.store.calculation_version(), CALCULATION_VERSION)
        # Seed a formula so dh_calc_results has a stored result.
        self.edit([{"row": 1, "col": 1, "source": "10"}, {"row": 1, "col": 2, "source": "=A1*2"}])
        self.assertEqual(self.cell(1, 2)["value"], 20)
        gen_before = self.book.db.execute("SELECT generation FROM dh_calc_meta").fetchone()[0]

        res = self.op(
            "validation_set",
            ranges=[[2, 1, 10, 1]],
            type="whole",
            operator="between",
            formula1="0",
            formula2="100",
            prompt_title="Count",
            prompt="0 to 100",
            show_input_message=True,
            error_title="Bad Count",
            error="Must be 0..100",
        )
        self.assertEqual(self.book.info()["format_version"], 15)
        self.assertEqual(self.book.info()["undo"], "Set data validation")
        self.assertEqual(res["validation"]["anchor"], [2, 1])
        # Zero calculation-store invalidation on validation-only commit.
        gen_after = self.book.db.execute("SELECT generation FROM dh_calc_meta").fetchone()[0]
        self.assertEqual(gen_after, gen_before)

        # Undo removes the rule but never downgrades format_version.
        self.op("undo")
        self.assertEqual(self.book.info()["format_version"], 15)
        self.assertEqual(validations.list_rules(self.book)["rules"], [])

        # Redo restores the exact rule.
        self.op("redo")
        rules = validations.list_rules(self.book)["rules"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["id"], res["validation"]["id"])

        # Reopen in a fresh Workbook verifies v15 open validation passes cleanly.
        self.book.close()
        reopened = Workbook(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.info()["format_version"], 15)
        self.assertEqual(len(validations.list_rules(reopened)["rules"]), 1)

    def test_v15_format_gate_below_v15_and_corrupt_payload(self):
        p1 = Path(self.temp.name) / "v14_with_validation.dhwb"
        with closing(Workbook(p1, create=True)) as b:
            b.mutate({
                "action": "hyperlink_set",
                "operation_id": str(uuid.uuid4()),
                "expected_state": b.state(),
                "row": 1,
                "col": 1,
                "target": "https://example.com/",
            })
            sid = b.sheet("Sheet1")
            payload = json.dumps({"rules": [validations.validate_rule({
                "ranges": [[1, 1, 1, 1]],
                "type": "any",
            })]})
            b.db.execute(
                "INSERT INTO dh_objects VALUES('data_validation', 'rules', ?, ?)",
                (sid, payload),
            )
            b.db.commit()
        with self.assertRaises(EngineError) as err:
            Workbook(p1)
        self.assertEqual(err.exception.status, 409)
        self.assertEqual(err.exception.body["code"], "INVALID_FORMAT")

        # Duplicate rule IDs across two sheets at v15 must reject on open.
        p2 = Path(self.temp.name) / "dup_ids.dhwb"
        with closing(Workbook(p2, create=True)) as b:
            b.mutate({"action": "sheet_add", "operation_id": str(uuid.uuid4()), "expected_state": b.state(), "name": "Sheet2"})
            r = b.mutate({
                "action": "validation_set",
                "operation_id": str(uuid.uuid4()),
                "expected_state": b.state(),
                "ranges": [[1, 1, 1, 1]],
                "type": "any",
            })
            sid2 = b.sheet("Sheet2")
            b.db.execute(
                "INSERT INTO dh_objects VALUES('data_validation', 'rules', ?, ?)",
                (sid2, json.dumps({"rules": [r["validation"]]})),
            )
            b.db.commit()
        with self.assertRaises(EngineError) as err2:
            Workbook(p2)
        self.assertEqual(err2.exception.status, 409)

    def test_recovery_inspects_v15_validations(self):
        self.op("validation_set", ranges=[[1, 1, 5, 1]], type="whole", operator="greater_than", formula1="0")
        inspected = inspect_inputs(self.book)
        self.assertTrue(inspected["inputs_valid"])
        self.assertEqual(inspected["issue_count"], 0)
        native = inspect_native(self.path)
        self.assertEqual(native["format_version"], 15)
        self.assertTrue(native["inputs"]["inputs_valid"])

    # ------------------------------------------------------------------
    # 2. Range carving, multi-range sqref, and validation_delete
    # ------------------------------------------------------------------

    def test_range_carving_and_partial_delete(self):
        r1 = self.op(
            "validation_set",
            ranges=[[1, 1, 10, 4]],
            type="whole",
            operator="between",
            formula1="1",
            formula2="10",
        )["validation"]
        # Apply a new rule on the interior hole [4..6, 2..3]; original rule should carve into 4 strips.
        r2 = self.op(
            "validation_set",
            ranges=[[4, 2, 6, 3]],
            type="list",
            formula1="Yes,No",
        )["validation"]
        rules = validations.list_rules(self.book)["rules"]
        self.assertEqual(len(rules), 2)
        carved_r1 = next(r for r in rules if r["id"] == r1["id"])
        self.assertEqual(carved_r1["ranges"], [[1, 1, 3, 4], [4, 1, 6, 1], [4, 4, 6, 4], [7, 1, 10, 4]])
        # Inline list canonicalized with double quotes.
        self.assertEqual(r2["formula1"], '"Yes,No"')

        # Delete by rectangle clears r2 and part of r1.
        self.op("validation_delete", r1=4, c1=1, r2=6, c2=4)
        rules_after = validations.list_rules(self.book)["rules"]
        self.assertEqual(len(rules_after), 1)
        self.assertEqual(rules_after[0]["ranges"], [[1, 1, 3, 4], [7, 1, 10, 4]])

        # Delete by ID removes remaining rule completely.
        del_res = self.op("validation_delete", id=r1["id"])
        self.assertEqual(del_res["deleted"], 1)
        self.assertEqual(validations.list_rules(self.book)["rules"], [])

    # ------------------------------------------------------------------
    # 3. All 8 rule types & 8 operators
    # ------------------------------------------------------------------

    def test_whole_decimal_text_length_and_any_rules(self):
        self.op("validation_set", ranges=[[1, 1, 1, 1]], type="whole", operator="between", formula1="0", formula2="10")
        self.op("validation_set", ranges=[[2, 1, 2, 1]], type="decimal", operator="greater_than_or_equal", formula1="1.5")
        self.op("validation_set", ranges=[[3, 1, 3, 1]], type="text_length", operator="less_than_or_equal", formula1="5")
        self.op("validation_set", ranges=[[4, 1, 4, 1]], type="any", show_input_message=True, prompt="Anything goes")

        # Valid values commit cleanly.
        self.edit([
            {"row": 1, "col": 1, "source": "0"},
            {"row": 2, "col": 1, "source": "1.5"},
            {"row": 3, "col": 1, "source": "hello"},
            {"row": 4, "col": 1, "source": "arbitrary"},
        ])
        # Whole rejects float 3.5, bool TRUE, and out-of-range 11.
        for bad in ("3.5", "TRUE", "11", "-1", "abc"):
            with self.assertRaises(EngineError) as err:
                self.edit([{"row": 1, "col": 1, "source": bad}])
            self.assertEqual(err.exception.status, 422)
            self.assertEqual(err.exception.body["code"], "VALIDATION_FAILED")
        # Decimal rejects 1.49 and text.
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 2, "col": 1, "source": "1.49"}])
        self.assertEqual(err.exception.status, 422)
        # Text length rejects 6-char string.
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 3, "col": 1, "source": "123456"}])
        self.assertEqual(err.exception.status, 422)
        # Original values untouched after rejected edits.
        self.assertEqual(self.cell(1, 1)["value"], 0)
        self.assertEqual(self.cell(2, 1)["value"], 1.5)
        self.assertEqual(self.cell(3, 1)["value"], "hello")

    def test_all_eight_operators(self):
        cases = [
            (1, "between", "10", "20", "15", "25"),
            (2, "not_between", "10", "20", "5", "15"),
            (3, "equal", "42", None, "42", "41"),
            (4, "not_equal", "0", None, "1", "0"),
            (5, "greater_than", "10", None, "10.1", "10"),
            (6, "less_than", "10", None, "9.9", "10"),
            (7, "greater_than_or_equal", "10", None, "10", "9.9"),
            (8, "less_than_or_equal", "10", None, "10", "10.1"),
        ]
        for row, op_name, f1, f2, good, bad in cases:
            kwargs = {"ranges": [[row, 1, row, 1]], "type": "decimal", "operator": op_name, "formula1": f1}
            if f2 is not None:
                kwargs["formula2"] = f2
            self.op("validation_set", **kwargs)
            self.edit([{"row": row, "col": 1, "source": good}])
            with self.assertRaises(EngineError) as err:
                self.edit([{"row": row, "col": 1, "source": bad}])
            self.assertEqual(err.exception.status, 422, f"Operator {op_name} should reject {bad}")

    def test_date_and_time_rules_bridge_iso_and_serial_bounds(self):
        # ISO date bounds + Excel serial bound (2026-01-01 = 46023, 2026-12-31 = 46387).
        self.op("validation_set", ranges=[[1, 1, 1, 1]], type="date", operator="between", formula1="2026-01-01", formula2="46387")
        self.op("validation_set", ranges=[[2, 1, 2, 1]], type="time", operator="between", formula1="09:00:00", formula2="0.75")  # 18:00

        self.edit([
            {"row": 1, "col": 1, "source": "2026-06-15", "kind": "date"},
            {"row": 2, "col": 1, "source": "12:30:00", "kind": "time"},
        ])
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 1, "col": 1, "source": "2025-12-31", "kind": "date"}])
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "date_out_of_range")

        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 2, "col": 1, "source": "19:00:00", "kind": "time"}])
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "time_out_of_range")

    def test_list_inline_range_cross_sheet_name_and_whole_column(self):
        self.op("sheet_add", name="Lists")
        self.edit([
            {"row": 1, "col": 1, "source": "Alpha"},
            {"row": 2, "col": 1, "source": "Beta"},
            {"row": 3, "col": 1, "source": "Gamma"},
            {"row": 1, "col": 2, "source": "100"},
            {"row": 2, "col": 2, "source": "200"},
        ], sheet="Lists")
        self.op("name_save", name="StatusChoices", reference="Lists!$A$1:$A$3")

        # Inline list (case-insensitive match like Excel).
        self.op("validation_set", ranges=[[1, 1, 1, 1]], type="list", formula1='"Open,Closed,Pending"')
        # Cross-sheet range list.
        self.op("validation_set", ranges=[[2, 1, 2, 1]], type="list", formula1="=Lists!$A$1:$A$3")
        # Defined-name list.
        self.op("validation_set", ranges=[[3, 1, 3, 1]], type="list", formula1="=StatusChoices")
        # Sparse whole-column list (=Lists!$B:$B).
        self.op("validation_set", ranges=[[4, 1, 4, 1]], type="list", formula1="=Lists!$B:$B")

        self.edit([
            {"row": 1, "col": 1, "source": "open"},  # case-insensitive match!
            {"row": 2, "col": 1, "source": "Beta"},
            {"row": 3, "col": 1, "source": "Gamma"},
            {"row": 4, "col": 1, "source": "200"},
        ])
        for row, bad in ((1, "Unknown"), (2, "Delta"), (3, "Nope"), (4, "300")):
            with self.assertRaises(EngineError) as err:
                self.edit([{"row": row, "col": 1, "source": bad}])
            self.assertEqual(err.exception.status, 422)
            self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "not_in_list")

        # Verify list_choices resolves inline, cross-sheet, named, and whole-column sources.
        c1 = validations.list_choices(self.book, "Sheet1", 1, 1)
        self.assertTrue(c1["show_dropdown"])
        self.assertEqual([c["display"] for c in c1["choices"]], ["Open", "Closed", "Pending"])
        c2 = validations.list_choices(self.book, "Sheet1", 2, 1)
        self.assertEqual([c["display"] for c in c2["choices"]], ["Alpha", "Beta", "Gamma"])
        c4 = validations.list_choices(self.book, "Sheet1", 4, 1)
        self.assertEqual([c["display"] for c in c4["choices"]], ["100", "200"])

    def test_custom_formula_relative_anchor_and_formula_cell_evaluation(self):
        # Column A holds limits, Column B must be strictly greater than same-row Column A.
        self.edit([
            {"row": 2, "col": 1, "source": "10"},
            {"row": 3, "col": 1, "source": "50"},
        ])
        self.op("validation_set", ranges=[[2, 2, 5, 2]], type="custom", formula1="=B2>A2")

        self.edit([
            {"row": 2, "col": 2, "source": "15"},
            {"row": 3, "col": 2, "source": "=A3+5"},  # Formula cell evaluates to 55 > 50!
        ])
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 3, "col": 2, "source": "40"}])
        self.assertEqual(err.exception.status, 422)
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "custom_formula_false")

        # Entering a formula that evaluates to an error (#DIV/0!) in a whole-number cell rejects.
        self.op("validation_set", ranges=[[1, 3, 1, 3]], type="whole", operator="between", formula1="0", formula2="100")
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 1, "col": 3, "source": "=1/0"}])
        self.assertEqual(err.exception.status, 422)
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "error_value_not_allowed")

    # ------------------------------------------------------------------
    # 4. Blank handling, style-only edits, Clear Contents vs Clear All
    # ------------------------------------------------------------------

    def test_allow_blank_clear_modes_and_style_only_edits(self):
        # Put an existing invalid value BEFORE adding the rule.
        self.edit([{"row": 1, "col": 1, "source": "999"}])
        self.op("validation_set", ranges=[[1, 1, 3, 1]], type="whole", operator="between", formula1="0", formula2="10", allow_blank=False)

        # Style-only edit on an already-invalid cell must NOT be rejected.
        self.edit([{"row": 1, "col": 1, "style": {"bold": True}}])
        self.assertTrue(self.cell(1, 1)["style"]["bold"])

        # Explicit edit to empty string rejects when allow_blank=False.
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 2, "col": 1, "source": "", "kind": "text"}])
        self.assertEqual(err.exception.status, 422)
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "blank_not_allowed")

        # Clear Contents (clear_input=True) is permitted and keeps the validation rule.
        self.edit([{"row": 1, "col": 1, "clear_input": True}])
        self.assertEqual(len(validations.list_rules(self.book)["rules"]), 1)

        # Clear All (clear=True) removes the cell AND carves it out of the validation rule.
        self.edit([{"row": 1, "col": 1, "clear": True}])
        rules = validations.list_rules(self.book)["rules"]
        self.assertEqual(rules[0]["ranges"], [[2, 1, 3, 1]])
        # Now row 1 accepts 999 freely.
        self.edit([{"row": 1, "col": 1, "source": "999"}])

    # ------------------------------------------------------------------
    # 5. Warning & information rules (Owner ruling A2)
    # ------------------------------------------------------------------

    def test_warning_and_information_commit_with_receipt_warnings(self):
        self.op(
            "validation_set",
            ranges=[[1, 1, 1, 1]],
            type="whole",
            operator="between",
            formula1="0",
            formula2="10",
            error_style="warning",
            error_title="Soft cap",
            error="Usually 0..10",
        )
        self.op(
            "validation_set",
            ranges=[[2, 1, 2, 1]],
            type="whole",
            operator="between",
            formula1="0",
            formula2="10",
            error_style="information",
            error_title="Heads up",
            error="Informational only",
        )
        res = self.edit([
            {"row": 1, "col": 1, "source": "99"},
            {"row": 2, "col": 1, "source": "-5"},
        ])
        self.assertEqual(res["outcome"], "committed")
        self.assertEqual(res["validation_warning_count"], 2)
        self.assertEqual(len(res["validation_warnings"]), 2)
        self.assertEqual(res["validation_warnings"][0]["error_style"], "warning")
        self.assertEqual(res["validation_warnings"][1]["error_style"], "information")
        self.assertEqual(self.cell(1, 1)["value"], 99)
        self.assertEqual(self.cell(2, 1)["value"], -5)

    # ------------------------------------------------------------------
    # 6. Enforcement across paste, fill, move, replace_all, undo & hooks (A1)
    # ------------------------------------------------------------------

    def test_strict_enforcement_across_paste_fill_move_replace_and_undo(self):
        self.op("validation_set", ranges=[[1, 2, 5, 2]], type="whole", operator="between", formula1="0", formula2="100")

        # paste(mode="all") without clipboard validations preserves destination rule and rejects 500.
        with self.assertRaises(EngineError) as err:
            self.op("paste", row=1, col=2, mode="all", rows=[[{"source": "500", "input_kind": "number"}]])
        self.assertEqual(err.exception.status, 422)

        # paste(mode="values") rejects 500.
        with self.assertRaises(EngineError) as err:
            self.op("paste", row=1, col=2, mode="values", rows=[[{"value": 500}]])
        self.assertEqual(err.exception.status, 422)

        # paste(mode="formats") on an existing invalid cell (seed before rule) is allowed.
        self.edit([{"row": 1, "col": 3, "source": "500"}])
        self.op("validation_set", ranges=[[1, 3, 1, 3]], type="whole", operator="between", formula1="0", formula2="100")
        self.op("paste", row=1, col=3, mode="formats", rows=[[{"style": {"italic": True}}]])
        self.assertTrue(self.cell(1, 3)["style"]["italic"])

        # fill series exceeding 100 rejects atomically.
        self.edit([{"row": 1, "col": 2, "source": "90"}])
        with self.assertRaises(EngineError) as err:
            self.op("fill", r1=1, c1=2, r2=5, c2=2, mode="series", step=10)
        self.assertEqual(err.exception.status, 422)
        self.assertIsNone(self.cell(2, 2))

        # Valid fill down extends rule cleanly and commits.
        self.op("fill", r1=1, c1=2, r2=3, c2=2, mode="down")
        self.assertEqual(self.cell(3, 2)["value"], 90)

        # move (cut+paste) of an unvalidated invalid cell into validated B4 rejects.
        self.edit([{"row": 10, "col": 10, "source": "999"}])
        with self.assertRaises(EngineError) as err:
            self.op("move", r1=10, c1=10, r2=10, c2=10, row=4, col=2, cut_state=self.book.state())
        self.assertEqual(err.exception.status, 422)
        self.assertEqual(self.cell(10, 10)["value"], 999)
        self.assertIsNone(self.cell(4, 2))

        # replace_all producing an invalid value rolls back atomically.
        self.op("validation_set", ranges=[[1, 4, 2, 4]], type="text_length", operator="less_than_or_equal", formula1="4")
        self.edit([{"row": 1, "col": 4, "source": "cat"}, {"row": 2, "col": 4, "source": "bat"}])
        with self.assertRaises(EngineError) as err:
            self.op("replace_all", r1=1, c1=4, r2=2, c2=4, needle="at", replacement="aterpillar", field="source")
        self.assertEqual(err.exception.status, 422)
        self.assertEqual(self.cell(1, 4)["value"], "cat")
        self.assertEqual(self.cell(2, 4)["value"], "bat")

        # Undo attempting to restore an invalid pre-rule value rejects without partial reversal.
        self.edit([{"row": 1, "col": 3, "source": "50"}])  # was 500 before rule on C1!
        with self.assertRaises(EngineError) as err:
            self.op("undo")
        self.assertEqual(err.exception.status, 422)
        self.assertEqual(self.cell(1, 3)["value"], 50)

    def test_hook_generated_edit_enforces_stop_and_rolls_back_atomically(self):
        handler = Path(self.temp.name) / "handler.py"
        handler.write_text(
            "def on_change(context, changes):\n"
            "    for change in changes:\n"
            "        if change['row'] == 1 and change['col'] == 1:\n"
            "            context.set('Sheet1!B1', 999)\n",
            encoding="utf-8",
        )
        book_path = Path(self.temp.name) / "hooked.dhwb"
        with closing(Workbook(book_path, create=True, handler=handler)) as b:
            b.mutate({
                "action": "validation_set",
                "operation_id": str(uuid.uuid4()),
                "expected_state": b.state(),
                "ranges": [[1, 2, 1, 2]],
                "type": "whole",
                "operator": "between",
                "formula1": "0",
                "formula2": "100",
            })
            # Editing A1 triggers hook writing 999 into validated B1 -> whole tx rolls back!
            with self.assertRaises(EngineError) as err:
                b.mutate({
                    "action": "edit",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": b.state(),
                    "cells": [{"row": 1, "col": 1, "source": "42"}],
                })
            self.assertEqual(err.exception.status, 422)
            self.assertEqual(err.exception.body["code"], "VALIDATION_FAILED")
            # Neither A1 nor B1 was committed!
            r = b.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 2})
            self.assertEqual(r["cells"], [])

    # ------------------------------------------------------------------
    # 7. Audit ('Circle Invalid Data') & Direct SQLite tolerance
    # ------------------------------------------------------------------

    def test_audit_direct_sqlite_and_pagination(self):
        # Seed pre-rule cells: row 1 valid, row 2 invalid, row 3 formula becoming invalid after upstream edit.
        self.edit([
            {"row": 1, "col": 1, "source": "5"},
            {"row": 2, "col": 1, "source": "50"},
            {"row": 3, "col": 1, "source": "=C1*2"},
            {"row": 1, "col": 3, "source": "3"},
        ])
        rule = self.op(
            "validation_set",
            ranges=[[1, 1, 5, 1]],
            type="whole",
            operator="between",
            formula1="0",
            formula2="10",
            allow_blank=False,
        )["validation"]

        # Upstream edit to C1 makes A3 (=C1*2 = 40) invalid; editing C1 is allowed, audit catches A3!
        self.edit([{"row": 1, "col": 3, "source": "20"}])

        # Direct SQLite insert of an invalid value into A4 bypasses managed validation, never breaks open.
        with closing(sqlite3.connect(self.path)) as raw:
            raw.execute(
                "INSERT INTO cells VALUES(?, 4, 1, 'bad', 'text', '{}')",
                (self.sheet,),
            )
            raw.commit()

        # Paginate audit with limit=2: invalid cells are A2 (50), A3 (=40), A4 ('bad'), A5 (blank).
        page1 = validations.audit_workbook(self.book, sheet="Sheet1", limit=2)
        self.assertEqual(len(page1["violations"]), 2)
        self.assertTrue(page1["has_more"])
        self.assertEqual([(v["row"], v["col"]) for v in page1["violations"]], [(2, 1), (3, 1)])

        page2 = validations.audit_workbook(self.book, sheet="Sheet1", after=page1["next_cursor"], limit=2)
        self.assertEqual([(v["row"], v["col"]) for v in page2["violations"]], [(4, 1), (5, 1)])
        self.assertEqual(page2["violations"][1]["reason"], "blank_not_allowed")
        self.assertFalse(page2["has_more"])

        # Whole-column allow_blank=False rule sets truncated_reason='blank_scan_limit' safely instead of hanging.
        self.op(
            "validation_set",
            ranges=[[1, 5, 1_048_576, 5]],
            type="whole",
            operator="greater_than",
            formula1="0",
            allow_blank=False,
        )
        whole_col_audit = validations.audit_workbook(self.book, sheet="Sheet1", r1=1, c1=5, r2=1_048_576, c2=5)
        self.assertEqual(whole_col_audit["truncated_reason"], "blank_scan_limit")
        self.assertEqual(rule["type"], "whole")

    def test_dynamic_array_list_source_paste_carried_rules_and_schema_rejections(self):
        # Dynamic array list source (=UNIQUE(D1:D4)) and 2D invalid list source.
        self.edit([
            {"row": 1, "col": 4, "source": "Red"},
            {"row": 2, "col": 4, "source": "Blue"},
            {"row": 3, "col": 4, "source": "Red"},
            {"row": 4, "col": 4, "source": "Green"},
        ])
        self.op("validation_set", ranges=[[1, 1, 1, 1]], type="list", formula1="=UNIQUE($D$1:$D$4)")
        choices = validations.list_choices(self.book, "Sheet1", 1, 1)
        self.assertEqual([c["display"] for c in choices["choices"]], ["Red", "Blue", "Green"])
        self.edit([{"row": 1, "col": 1, "source": "Green"}])
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 1, "col": 1, "source": "Yellow"}])
        self.assertEqual(err.exception.status, 422)

        # 2D range list source fails gracefully with source_error / invalid_list_source.
        self.op("validation_set", ranges=[[2, 1, 2, 1]], type="list", formula1="=$D$1:$E$2")
        bad_choices = validations.list_choices(self.book, "Sheet1", 2, 1)
        self.assertIsNotNone(bad_choices["source_error"])
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 2, "col": 1, "source": "Red"}])
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "invalid_list_source")

        # paste(mode="all") carrying explicit validations applies and enforces them!
        carried = [{
            "ranges": [[5, 5, 5, 5]],
            "type": "whole",
            "operator": "between",
            "formula1": "1",
            "formula2": "5",
        }]
        self.op("paste", row=5, col=5, mode="all", rows=[[{"source": "3", "input_kind": "number"}]], validations=carried)
        self.assertEqual(self.cell(5, 5)["value"], 3)
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 5, "col": 5, "source": "99"}])
        self.assertEqual(err.exception.status, 422)

        # Schema rejections: missing formula2 on between, formula2 on equal, operator on list, control chars.
        for bad_req in (
            {"ranges": [[1, 1, 1, 1]], "type": "whole", "operator": "between", "formula1": "1"},
            {"ranges": [[1, 1, 1, 1]], "type": "whole", "operator": "equal", "formula1": "1", "formula2": "2"},
            {"ranges": [[1, 1, 1, 1]], "type": "list", "operator": "equal", "formula1": "A,B"},
            {"ranges": [[1, 1, 1, 1]], "type": "any", "prompt_title": "Bad\x00Title"},
            {"ranges": [], "type": "any"},
        ):
            with self.assertRaises(EngineError):
                self.op("validation_set", **bad_req)

    # ------------------------------------------------------------------
    # 8. Code review regression suite (Findings #3–#11, #14–#19)
    # ------------------------------------------------------------------

    def test_list_source_tolerates_error_cells_and_whole_column_spills(self):
        # Range list containing an error cell (=1/0) must not break valid choices.
        self.edit([
            {"row": 1, "col": 2, "source": "Alpha"},
            {"row": 2, "col": 2, "source": "=1/0"},
            {"row": 3, "col": 2, "source": "Gamma"},
        ])
        self.op("validation_set", ranges=[[1, 1, 1, 1]], type="list", formula1="=$B$1:$B$3")
        choices = validations.list_choices(self.book, "Sheet1", 1, 1)
        self.assertIsNone(choices["source_error"])
        self.assertEqual([c["display"] for c in choices["choices"]], ["Alpha", "#DIV/0!", "Gamma"])
        self.edit([{"row": 1, "col": 1, "source": "Alpha"}])
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 1, "col": 1, "source": "Beta"}])
        self.assertEqual(err.exception.body["validation_errors"][0]["reason"], "not_in_list")

        # Whole-column list source includes spilled cells (=UNIQUE in C1 spilling to C2).
        self.edit([
            {"row": 1, "col": 4, "source": "Red"},
            {"row": 2, "col": 4, "source": "Blue"},
            {"row": 1, "col": 3, "source": "=UNIQUE($D$1:$D$2)"},
        ])
        self.op("validation_set", ranges=[[2, 1, 2, 1]], type="list", formula1="=$C:$C")
        spill_choices = validations.list_choices(self.book, "Sheet1", 2, 1)
        self.assertEqual([c["display"] for c in spill_choices["choices"]], ["Red", "Blue"])
        self.edit([{"row": 2, "col": 1, "source": "Blue"}])

    def test_error_literal_audit_display_and_exact_small_decimal(self):
        # Stored error literal produces display="#DIV/0!" in audit_workbook.
        self.edit([{"row": 1, "col": 1, "source": "#DIV/0!", "kind": "error"}])
        self.op("validation_set", ranges=[[1, 1, 1, 1]], type="whole", operator="between", formula1="0", formula2="10")
        audit = validations.audit_workbook(self.book, sheet="Sheet1")
        self.assertEqual(len(audit["violations"]), 1)
        self.assertEqual(audit["violations"][0]["display"], "#DIV/0!")
        self.assertIsNone(audit["violations"][0]["value"])

        # Exact small decimal comparisons (no 1e-12 epsilon swallowing 1e-13).
        self.op("validation_set", ranges=[[2, 1, 2, 1]], type="decimal", operator="greater_than", formula1="0")
        self.edit([{"row": 2, "col": 1, "source": "1e-13"}])
        self.op("validation_set", ranges=[[3, 1, 3, 1]], type="decimal", operator="equal", formula1="0")
        with self.assertRaises(EngineError) as err:
            self.edit([{"row": 3, "col": 1, "source": "1e-13"}])
        self.assertEqual(err.exception.status, 422)

    def test_replace_empty_import_rejects_when_validations_exist(self):
        self.op("validation_set", ranges=[[1, 1, 5, 1]], type="any", prompt="Keep me")
        with self.assertRaises(EngineError) as err:
            self.op(
                "workbook_import",
                target="replace_empty",
                sheets=[{"name": "Imported", "cells": []}],
            )
        self.assertEqual(err.exception.body["code"], "DESTINATION_NOT_EMPTY")
        self.assertIn("data validation", err.exception.body["message"])

    def test_merged_cells_under_allow_blank_false_audit_and_fill(self):
        self.op("validation_set", ranges=[[1, 1, 2, 2]], type="whole", operator="between", formula1="1", formula2="10", allow_blank=False)
        self.edit([
            {"row": 1, "col": 1, "source": "5"},
            {"row": 2, "col": 1, "source": "7"},
            {"row": 2, "col": 2, "source": "8"},
        ])
        self.op("merge_cells", r1=1, c1=1, r2=1, c2=2, confirm_discard=True)
        # Covered cell (1, 2) must not be flagged as blank_not_allowed by audit_workbook.
        audit = validations.audit_workbook(self.book, sheet="Sheet1")
        self.assertEqual(audit["violations"], [])
        # Filling merged tile A1:B1 down to row 2 must succeed without rejecting covered cell B2.
        self.op("fill", r1=1, c1=1, r2=2, c2=2, mode="copy")
        self.assertEqual(self.cell(2, 1)["value"], 5)

    def test_on_structure_hook_cell_write_enforces_stop_validation(self):
        handler = Path(self.temp.name) / "struct_handler.py"
        handler.write_text(
            "def on_structure(context, event):\n"
            "    if event['phase'] == 'after' and event['action'] == 'sheet_add':\n"
            "        context.set('Sheet1!A1', 999)\n"
            "def on_change(context, changes):\n"
            "    pass\n",
            encoding="utf-8",
        )
        p = Path(self.temp.name) / "struct_hook.dhwb"
        with closing(Workbook(p, create=True, handler=handler)) as b:
            b.mutate({
                "action": "validation_set",
                "operation_id": str(uuid.uuid4()),
                "expected_state": b.state(),
                "ranges": [[1, 1, 1, 1]],
                "type": "whole",
                "operator": "between",
                "formula1": "0",
                "formula2": "10",
            })
            with self.assertRaises(EngineError) as err:
                b.mutate({
                    "action": "sheet_add",
                    "operation_id": str(uuid.uuid4()),
                    "expected_state": b.state(),
                    "name": "Extra",
                })
            self.assertEqual(err.exception.status, 422)
            self.assertEqual(err.exception.body["code"], "VALIDATION_FAILED")
            # Atomic rollback: Extra sheet was NOT added and A1 remains empty.
            self.assertEqual([s["name"] for s in b.info()["sheets"]], ["Sheet1"])
            self.assertEqual(b.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"], [])

    def test_input_range_bounds_rect_validation_and_anchor_default(self):
        # Default anchor uses first input range top-left before sorting.
        r = self.op("validation_set", ranges=[[5, 2, 10, 2], [2, 1, 3, 1]], type="custom", formula1="=B5>0")["validation"]
        self.assertEqual(r["anchor"], [5, 2])
        self.assertEqual(r["ranges"], [[2, 1, 3, 1], [5, 2, 10, 2]])

        # Exceeding MAX_RANGES_PER_RULE input rects rejects cleanly with LIMIT.
        too_many = [[i, 1, i, 1] for i in range(1, validations.MAX_RANGES_PER_RULE + 2)]
        with self.assertRaises(EngineError) as err:
            self.op("validation_set", ranges=too_many, type="any")
        self.assertEqual(err.exception.body["code"], "LIMIT")

        # Partial rect filter and unknown audit cursor sheet_id reject cleanly with INVALID_ARGUMENT.
        with self.assertRaises(EngineError) as err:
            validations.list_rules(self.book, r1=1)
        self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")
        with self.assertRaises(EngineError) as err:
            validations.audit_workbook(self.book, after={"sheet_id": str(uuid.uuid4()), "row": 1, "col": 1})
        self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

        # Uppercase UUID rejected by validation_delete consistently with validate_rule.
        with self.assertRaises(EngineError) as err:
            self.op("validation_delete", id=r["id"].upper())
        self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")


if __name__ == "__main__":
    unittest.main()
