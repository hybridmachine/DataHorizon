# SPDX-License-Identifier: GPL-3.0-only
"""Bounded & streaming XLSX/ODS interchange, ImportStage v5, and formula admission tests for Increment 8a."""
import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile

from datahorizon import (
    import_stage,
    interchange,
    names as names_mod,
    ods,
    ods_stream,
    recovery,
    sheet_tables as st_mod,
    xlsx_stream,
)
from datahorizon.client import APIError, LocalService
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError, Workbook
from datahorizon.formula_admission import status as formula_status

CORPUS = Path(__file__).resolve().parent / "fixtures" / "corpus"
S = interchange.S
R = interchange.R
P = interchange.P


def _make_xlsx(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in parts.items():
            zf.writestr(name, content.encode("utf-8") if isinstance(content, str) else content)
    return buf.getvalue()


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def _mutate(book, payload):
    return book.mutate({"operation_id": str(uuid.uuid4()), "expected_state": book.state(), **payload})


class FormulaAdmissionV13Tests(unittest.TestCase):
    def test_admits_v13_constructs_and_keeps_non_goals_degraded(self):
        sheets = ["First", "Middle", "Last"]
        tables = {
            "sales": {
                "name": "Sales",
                "sheet": "First",
                "r1": 1,
                "c1": 1,
                "r2": 4,
                "c2": 2,
                "header_row": True,
                "totals_row": False,
                "columns": [
                    {"name": "Item", "totals_function": None, "totals_formula": None, "calculated_formula": None},
                    {"name": "Amount", "totals_function": None, "totals_formula": None, "calculated_formula": None},
                ],
            }
        }
        self.assertIsNone(formula_status("=SUM(First:Last!A1)", sheets))
        self.assertIsNone(formula_status("=SUM(First:Last!A1:B2)", sheets))
        self.assertEqual(formula_status("=SUM(First:Missing!A1)", sheets), ("formula.missing_sheet", "Missing"))
        self.assertIsNone(formula_status("=SUM(A:A)", sheets))
        self.assertIsNone(formula_status("=SUM(First!1:2)", sheets))
        self.assertIsNone(formula_status("=SUM({1,2,3})", sheets))
        self.assertIsNone(formula_status("=Net*TaxRate", sheets, defined_names={"net", "taxrate"}))
        self.assertIsNone(formula_status("=Double(7)", sheets, defined_names={"double"}))
        self.assertIsNone(formula_status("=SUM(Sales[Amount])", sheets, sheet_tables=tables, current_sheet="First", current_cell=(5, 1)))
        self.assertIsNone(formula_status("=[@Amount]*2", sheets, sheet_tables=tables, current_sheet="First", current_cell=(2, 2)))
        self.assertEqual(formula_status("=UnknownName*2", sheets, defined_names={"net"}), ("formula.name", "UnknownName"))
        self.assertEqual(formula_status("=SUM(NoSuchTable[Amount])", sheets, sheet_tables=tables), ("formula.name", "NoSuchTable"))
        self.assertEqual(formula_status("=[1]Budget!$A$1", sheets), ("formula.external_reference", ""))


class XlsxFormulaReachInterchangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _build_rich_xlsx(self):
        workbook_xml = (
            f'<workbook xmlns="{S}" xmlns:r="{R}">'
            '<sheets>'
            '<sheet name="Data" sheetId="1" r:id="rId1"/>'
            '<sheet name="Summary" sheetId="2" r:id="rId2"/>'
            '</sheets>'
            '<definedNames>'
            '<definedName name="TaxRate" comment="Standard tax">Data!$D$1</definedName>'
            '<definedName name="LocalBonus" localSheetId="1" hidden="1">10</definedName>'
            '<definedName name="Doubler">LAMBDA(x,x*2)</definedName>'
            '<definedName name="_xlnm._FilterDatabase" localSheetId="0">Data!$A$1:$B$3</definedName>'
            '</definedNames>'
            '</workbook>'
        )
        wb_rels = (
            f'<Relationships xmlns="{P}">'
            f'<Relationship Id="rId1" Type="{R}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{R}/worksheet" Target="worksheets/sheet2.xml"/>'
            '</Relationships>'
        )
        sheet1_xml = (
            f'<worksheet xmlns="{S}" xmlns:r="{R}">'
            '<sheetData>'
            '<row r="1">'
            '<c r="A1" t="inlineStr"><is><t>Item</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>Amount</t></is></c>'
            '<c r="C1" t="inlineStr"><is><t>WithTax</t></is></c>'
            '<c r="D1"><v>0.2</v></c>'
            '</row>'
            '<row r="2">'
            '<c r="A2" t="inlineStr"><is><t>Pens</t></is></c>'
            '<c r="B2"><v>10</v></c>'
            '<c r="C2"><f>[@Amount]*(1+TaxRate)</f><v>12</v></c>'
            '</row>'
            '<row r="3">'
            '<c r="A3" t="inlineStr"><is><t>Ink</t></is></c>'
            '<c r="B3"><v>20</v></c>'
            '<c r="C3"><f>[@Amount]*(1+TaxRate)</f><v>24</v></c>'
            '</row>'
            '<row r="4">'
            '<c r="A4" t="inlineStr"><is><t>Total</t></is></c>'
            '<c r="B4"><f>SUBTOTAL(109,Sales[Amount])</f><v>30</v></c>'
            '<c r="C4"><f>SUM(Sales[WithTax])</f><v>36</v></c>'
            '</row>'
            '<row r="6">'
            '<c r="A6" t="e"><v>#N/A</v></c>'
            '<c r="B6" t="e"><v>#DIV/0!</v></c>'
            '<c r="C6"><f>IFERROR(B6,99)</f><v>99</v></c>'
            '</row>'
            '</sheetData>'
            '<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'
            '</worksheet>'
        )
        sheet1_rels = (
            f'<Relationships xmlns="{P}">'
            f'<Relationship Id="rId1" Type="{R}/table" Target="../tables/table1.xml"/>'
            '</Relationships>'
        )
        table1_xml = (
            f'<table xmlns="{S}" id="1" name="Sales" displayName="Sales" ref="A1:C4" totalsRowCount="1">'
            '<autoFilter ref="A1:C3">'
            '<filterColumn colId="0"><customFilters><customFilter operator="equal" val="*e*"/></customFilters></filterColumn>'
            '<filterColumn colId="1"><customFilters><customFilter operator="greaterThan" val="5"/></customFilters></filterColumn>'
            '</autoFilter>'
            '<tableColumns count="3">'
            '<tableColumn id="1" name="Item"/>'
            '<tableColumn id="2" name="Amount" totalsRowFunction="sum"/>'
            '<tableColumn id="3" name="WithTax" totalsRowFunction="custom">'
            '<calculatedColumnFormula>[@Amount]*(1+TaxRate)</calculatedColumnFormula>'
            '<totalsRowFormula>SUM(Sales[WithTax])</totalsRowFormula>'
            '</tableColumn>'
            '</tableColumns>'
            '<tableStyleInfo name="TableStyleMedium2" showFirstColumn="0" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/>'
            '</table>'
        )
        sheet2_xml = (
            f'<worksheet xmlns="{S}">'
            '<sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>Metric</t></is></c><c r="B1" t="inlineStr"><is><t>Val</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>Grand</t></is></c><c r="B2"><f>SUM(Sales[Amount])+LocalBonus+Doubler(5)</f><v>50</v></c></row>'
            '<row r="3"><c r="A3" t="inlineStr"><is><t>ArraySum</t></is></c><c r="B3"><f>SUM({1,2,3})</f><v>6</v></c></row>'
            '</sheetData>'
            '<autoFilter ref="A1:B3">'
            '<filterColumn colId="1"><customFilters><customFilter operator="greaterThanOrEqual" val="6"/></customFilters></filterColumn>'
            '</autoFilter>'
            '</worksheet>'
        )
        return _make_xlsx({
            "xl/workbook.xml": workbook_xml,
            "xl/_rels/workbook.xml.rels": wb_rels,
            "xl/worksheets/sheet1.xml": sheet1_xml,
            "xl/worksheets/_rels/sheet1.xml.rels": sheet1_rels,
            "xl/tables/table1.xml": table1_xml,
            "xl/worksheets/sheet2.xml": sheet2_xml,
        })

    def test_bounded_xlsx_round_trip_preserves_names_tables_autofilter_and_errors(self):
        raw = self._build_rich_xlsx()
        preview = interchange.xlsx_preview({"file_base64": _b64(raw), "scope": "workbook", "mode": "formulas"})
        self.assertTrue(preview["can_import"])
        self.assertEqual(preview["report_entries"], [])
        self.assertEqual(len(preview["workbook_names"]), 3)

        book = Workbook(self.dir / "bounded.dhwb", create=True)
        try:
            plan = book.plan_import({
                "sheets": preview["workbook_sheets"],
                "charts": preview.get("workbook_charts", []),
                "defined_names": preview.get("workbook_names", []),
            })
            _mutate(book, {"action": "workbook_import", "sheets": preview["workbook_sheets"],
                         "defined_names": preview["workbook_names"]})
            self.assertEqual(book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0], 13)
            # Verify formula evaluation
            s_data = book.sheet("Data")
            s_sum = book.sheet("Summary")
            calc = book.calculator()
            self.assertAlmostEqual(calc.cell(s_data, 2, 3), 12.0)
            self.assertAlmostEqual(calc.cell(s_data, 3, 3), 24.0)
            self.assertAlmostEqual(calc.cell(s_data, 4, 2), 30.0)
            self.assertAlmostEqual(calc.cell(s_data, 4, 3), 36.0)
            self.assertEqual(calc.cell(s_data, 6, 3), 99)
            self.assertAlmostEqual(calc.cell(s_sum, 2, 2), 50.0)
            self.assertEqual(calc.cell(s_sum, 3, 2), 6)
            # Verify native inspection reports 0 unevaluable formulas
            insp = recovery.inspect_inputs(book)
            self.assertTrue(insp["inputs_valid"])
            self.assertEqual(insp["unevaluable_formulas"]["count"], 0)
            # Export bounded XLSX (formulas mode) and inspect XML independently
            snap = book.read_workbook()
            exp = interchange.xlsx_export(snap, {"mode": "formulas"})
            self.assertEqual(exp["report_entries"], [])
            self.assertNotIn("Workbook names are native-only", " ".join(exp["report"]))
            exp_bytes = base64.b64decode(exp["file_base64"])
            with zipfile.ZipFile(io.BytesIO(exp_bytes)) as zf:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                dn_names = [el.get("name") for el in wb_root.findall(f"{{{S}}}definedNames/{{{S}}}definedName")]
                self.assertEqual(set(dn_names), {"TaxRate", "LocalBonus", "Doubler"})
                local_el = next(el for el in wb_root.findall(f"{{{S}}}definedNames/{{{S}}}definedName") if el.get("name") == "LocalBonus")
                self.assertEqual(local_el.get("localSheetId"), "1")
                self.assertEqual(local_el.get("hidden"), "1")
                self.assertIn("xl/tables/table1.xml", zf.namelist())
                tbl_root = ET.fromstring(zf.read("xl/tables/table1.xml"))
                self.assertEqual(tbl_root.get("displayName"), "Sales")
                self.assertEqual(tbl_root.get("totalsRowCount"), "1")
                sh1_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                err_a6 = next(c for c in sh1_root.iter(f"{{{S}}}c") if c.get("r") == "A6")
                self.assertEqual(err_a6.get("t"), "e")
                self.assertEqual(err_a6.findtext(f"{{{S}}}v"), "#N/A")
                sh2_root = ET.fromstring(zf.read("xl/worksheets/sheet2.xml"))
                self.assertIsNotNone(sh2_root.find(f"{{{S}}}autoFilter"))
            # Re-import exported XLSX and verify identical results
            re_preview = interchange.xlsx_preview({"file_base64": exp["file_base64"], "scope": "workbook", "mode": "formulas"})
            self.assertEqual(re_preview["report_entries"], [])
            re_book = Workbook(self.dir / "reimported.dhwb", create=True)
            try:
                _mutate(re_book, {"action": "workbook_import", "sheets": re_preview["workbook_sheets"],
                                "defined_names": re_preview["workbook_names"]})
                rc = re_book.calculator()
                self.assertAlmostEqual(rc.cell(re_book.sheet("Summary"), 2, 2), 50.0)
                self.assertEqual(len(st_mod.tables(re_book.db)), 1)
                self.assertEqual(len(st_mod.auto_filters(re_book.db)), 1)
                self.assertEqual(len(names_mod.names(re_book.db)), 3)
            finally:
                re_book.close()
        finally:
            book.close()

    def test_streaming_xlsx_round_trip_and_stage_v5(self):
        self.assertGreaterEqual(import_stage.VERSION, 5)
        raw = self._build_rich_xlsx()
        src_xlsx = self.dir / "rich.xlsx"
        src_xlsx.write_bytes(raw)
        stage_path = self.dir / "stage-rich.sqlite"
        stage_path.write_bytes(b"")
        with import_stage.ImportStage(stage_path) as stage:
            report = xlsx_stream.read_workbook(src_xlsx, {"mode": "formulas"}, stage, lambda *_: None)
            self.assertEqual(report.entries(), [])
            summary = stage.finish(report, {"format": "xlsx", "mode": "formulas", "source": {"kind": "upload", "upload_id": "u1"}})
            self.assertTrue(stage.has_v13_features())
            self.assertEqual(len(stage.defined_names()), 3)

        book = Workbook(self.dir / "staged.dhwb", create=True)
        try:
            _mutate(book, {
                "action": "workbook_import",
                "stage_id": summary["stage_id"],
                "stage_digest": summary["stage_digest"],
                "_stage_path": str(stage_path),
            })
            self.assertEqual(book.db.execute("SELECT format_version FROM dh_meta").fetchone()[0], 13)
            self.assertAlmostEqual(book.calculator().cell(book.sheet("Summary"), 2, 2), 50.0)
            # Stream export back to XLSX
            out_xlsx = self.dir / "streamed-out.xlsx"
            exp_report = ConversionReport()
            with book.stream_workbook() as stream:
                written = xlsx_stream.write_workbook(out_xlsx, stream, exp_report, lambda *_: None)
            self.assertGreater(written["bytes"], 0)
            # Re-stage streamed export
            stage2_path = self.dir / "stage-roundtrip.sqlite"
            stage2_path.write_bytes(b"")
            with import_stage.ImportStage(stage2_path) as stage2:
                report2 = xlsx_stream.read_workbook(out_xlsx, {"mode": "formulas"}, stage2, lambda *_: None)
                self.assertEqual(report2.entries(), [])
                self.assertEqual(len(stage2.defined_names()), 3)
                geoms = stage2.sheet_geometries()
                self.assertEqual(len(geoms[0].get("sheet_tables", [])), 1)
                self.assertIsNotNone(geoms[1].get("auto_filter"))
        finally:
            book.close()

    def test_add_sheets_disambiguates_colliding_names_and_tables(self):
        raw = self._build_rich_xlsx()
        preview = interchange.xlsx_preview({"file_base64": _b64(raw), "scope": "workbook", "mode": "formulas"})
        # Create a destination workbook already containing Sales table and TaxRate workbook-scoped name on Sheet1.
        book = Workbook(self.dir / "existing.dhwb", create=True)
        try:
            _mutate(book, {"action": "edit", "sheet": "Sheet1", "cells": [
                {"row": 1, "col": 1, "source": "K", "kind": "text"},
                {"row": 1, "col": 2, "source": "V", "kind": "text"},
                {"row": 2, "col": 1, "source": "x", "kind": "text"},
                {"row": 2, "col": 2, "source": "100", "kind": "number"},
                {"row": 1, "col": 4, "source": "0.5", "kind": "number"},
            ]})
            _mutate(book, {"action": "name_save", "name": "TaxRate", "reference": "Sheet1!D1"})
            _mutate(book, {
                "action": "sheet_table_save",
                "sheet": "Sheet1",
                "name": "Sales",
                "r1": 1, "c1": 1, "r2": 2, "c2": 2,
            })
            receipt = _mutate(book, {
                "action": "workbook_import",
                "target": "add_sheets",
                "sheets": preview["workbook_sheets"],
                "defined_names": preview["workbook_names"],
            })
            self.assertEqual(receipt.get("renamed_tables"), [{"from": "Sales", "to": "Sales_2"}])
            self.assertEqual(receipt.get("renamed_names"), [{"from": "TaxRate", "to": "TaxRate_2"}])
            # Existing TaxRate and Sales stay untouched, while imported Data/Summary use Sales_2 and TaxRate_2!
            calc = book.calculator()
            self.assertAlmostEqual(calc.cell(book.sheet("Data"), 2, 3), 12.0)
            self.assertAlmostEqual(calc.cell(book.sheet("Summary"), 2, 2), 50.0)
        finally:
            book.close()

    def test_unsupported_autofilter_types_and_unrecognized_error_reported(self):
        wb_xml = (
            f'<workbook xmlns="{S}" xmlns:r="{R}">'
            '<sheets><sheet name="S1" sheetId="1" r:id="rId1"/></sheets>'
            '<definedNames><definedName name="_xlnm.Print_Area" localSheetId="0">S1!$A$1:$B$2</definedName></definedNames>'
            '</workbook>'
        )
        wb_rels = f'<Relationships xmlns="{P}"><Relationship Id="rId1" Type="{R}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
        sh_xml = (
            f'<worksheet xmlns="{S}">'
            '<sheetData>'
            '<row r="1"><c r="A1" t="e"><v>#CUSTOM!</v></c><c r="B1" t="e"><v>#SPILL!</v></c></row>'
            '</sheetData>'
            '<autoFilter ref="A1:B2"><filterColumn colId="0"><top10 val="5"/></filterColumn></autoFilter>'
            '</worksheet>'
        )
        raw = _make_xlsx({"xl/workbook.xml": wb_xml, "xl/_rels/workbook.xml.rels": wb_rels, "xl/worksheets/sheet1.xml": sh_xml})
        preview = interchange.xlsx_preview({"file_base64": _b64(raw), "scope": "workbook", "mode": "formulas"})
        cats = {(e["category"], e["severity"], e["detail"]) for e in preview["report_entries"]}
        self.assertIn(("cell.error_value", "converted", ""), cats)
        self.assertIn(("sheet.feature", "omitted", "page_setup"), cats)
        self.assertTrue(any(c == "sheet.auto_filter" and s == "approximated" for c, s, _ in cats))
        # Recognized #SPILL! became kind="error", unrecognized #CUSTOM! degraded to text.
        cells = {(c["row"], c["col"]): c for c in preview["workbook_sheets"][0]["cells"]}
        self.assertEqual(cells[(1, 1)]["kind"], "text")
        self.assertEqual(cells[(1, 2)]["kind"], "error")
        self.assertEqual(cells[(1, 2)]["source"], "#SPILL!")

    def test_values_export_allows_literal_errors_and_blocks_formula_errors(self):
        book = Workbook(self.dir / "errors.dhwb", create=True)
        try:
            _mutate(book, {"action": "edit", "sheet": "Sheet1", "cells": [
                {"row": 1, "col": 1, "source": "#N/A", "kind": "error"},
                {"row": 1, "col": 2, "source": "42", "kind": "number"},
            ]})
            exp = interchange.xlsx_export(book.read_workbook(require_values=True), {"mode": "values"})
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(exp["file_base64"]))) as zf:
                sh = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                c1 = next(c for c in sh.iter(f"{{{S}}}c") if c.get("r") == "A1")
                self.assertEqual(c1.get("t"), "e")
                self.assertEqual(c1.findtext(f"{{{S}}}v"), "#N/A")
            # Now add a formula cell evaluating to #DIV/0! -> values export must still block.
            _mutate(book, {"action": "edit", "sheet": "Sheet1", "cells": [
                {"row": 2, "col": 1, "source": "=1/0", "kind": "formula"},
            ]})
            with self.assertRaises(EngineError) as ctx:
                interchange.xlsx_export(book.read_workbook(require_values=True), {"mode": "values"})
            self.assertEqual(ctx.exception.body["code"], "CALCULATION_ERROR")
        finally:
            book.close()

    def test_selection_export_still_rejects_names_structured_refs_and_3d(self):
        book = Workbook(self.dir / "sel.dhwb", create=True)
        try:
            _mutate(book, {"action": "sheet_add", "name": "Sheet2"})
            _mutate(book, {"action": "name_save", "name": "RateX", "reference": "Sheet1!A1"})
            _mutate(book, {"action": "edit", "sheet": "Sheet1", "cells": [
                {"row": 1, "col": 1, "source": "10", "kind": "number"},
                {"row": 1, "col": 2, "source": "=RateX*2", "kind": "formula"},
            ]})
            snap = book.read("Sheet1", {"r1": 1, "c1": 1, "r2": 1, "c2": 2})
            with self.assertRaises(EngineError) as ctx:
                interchange.xlsx_export(snap, {"mode": "formulas"})
            self.assertEqual(ctx.exception.body["code"], "UNSUPPORTED_FORMULA")
        finally:
            book.close()


class OdsFormulaReachInterchangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ods_bounded_and_streaming_round_trip(self):
        book = Workbook(self.dir / "ods_src.dhwb", create=True)
        try:
            _mutate(book, {"action": "sheet_add", "name": "Summary"})
            _mutate(book, {"action": "edit", "sheet": "Sheet1", "cells": [
                {"row": 1, "col": 1, "source": "Item", "kind": "text"},
                {"row": 1, "col": 2, "source": "Amount", "kind": "text"},
                {"row": 2, "col": 1, "source": "Pens", "kind": "text"},
                {"row": 2, "col": 2, "source": "15", "kind": "number"},
                {"row": 3, "col": 1, "source": "Ink", "kind": "text"},
                {"row": 3, "col": 2, "source": "25", "kind": "number"},
                {"row": 1, "col": 4, "source": "2", "kind": "number"},
                {"row": 5, "col": 1, "source": "#N/A", "kind": "error"},
            ]})
            _mutate(book, {"action": "name_save", "name": "Factor", "reference": "Sheet1!D1"})
            _mutate(book, {"action": "name_save", "name": "SheetBonus", "kind": "expression", "formula": "=5", "scope_sheet": "Summary"})
            _mutate(book, {
                "action": "sheet_table_save",
                "sheet": "Sheet1",
                "name": "Orders",
                "r1": 1, "c1": 1, "r2": 3, "c2": 2,
                "auto_filter": True,
                "filters": [{"col": 2, "op": ">", "value": 10}],
            })
            _mutate(book, {"action": "edit", "sheet": "Summary", "cells": [
                {"row": 1, "col": 1, "source": "Metric", "kind": "text"},
                {"row": 1, "col": 2, "source": "Val", "kind": "text"},
                {"row": 2, "col": 1, "source": "Named", "kind": "text"},
                {"row": 2, "col": 2, "source": "=Factor*10+SheetBonus", "kind": "formula"},
                {"row": 3, "col": 1, "source": "TableSum", "kind": "text"},
                {"row": 3, "col": 2, "source": "=SUM(Orders[Amount])", "kind": "formula"},
            ]})
            _mutate(book, {
                "action": "auto_filter_set",
                "sheet": "Summary",
                "r1": 1, "c1": 1, "r2": 3, "c2": 2,
                "filters": [{"col": 2, "op": ">=", "value": 20}],
            })
            # Bounded ODS export
            exp = ods.ods_export(book.read_workbook(require_values=True), {"mode": "formulas"})
            self.assertNotIn("Workbook names are native-only", " ".join(exp["report"]))
            self.assertTrue(any(e["category"] == "formula.structured_reference" and e["severity"] == "approximated"
                                for e in exp["report_entries"]))
            # Bounded ODS re-import
            prev = ods.ods_preview({"file_base64": exp["file_base64"], "scope": "workbook", "mode": "formulas"})
            self.assertEqual(prev["report_entries"], [])
            re_book = Workbook(self.dir / "ods_re.dhwb", create=True)
            try:
                _mutate(re_book, {"action": "workbook_import", "sheets": prev["workbook_sheets"],
                                "defined_names": prev["workbook_names"]})
                rc = re_book.calculator()
                self.assertEqual(rc.cell(re_book.sheet("Summary"), 2, 2), 25)
                self.assertEqual(rc.cell(re_book.sheet("Summary"), 3, 2), 40)
                self.assertEqual(re_book.raw(re_book.sheet("Sheet1"), 5, 1)["kind"], "error")
                self.assertEqual(len(names_mod.names(re_book.db)), 2)
                tbls = st_mod.tables(re_book.db)
                self.assertEqual(len(tbls), 1)
                self.assertEqual(tbls[0][2]["name"], "Orders")
                self.assertEqual([c["name"] for c in tbls[0][2]["columns"]], ["Item", "Amount"])
                self.assertEqual(len(st_mod.auto_filters(re_book.db)), 1)
            finally:
                re_book.close()

            # Streaming ODS export & streaming ODS re-import
            out_ods = self.dir / "streamed.ods"
            srep = ConversionReport()
            with book.stream_workbook() as stream:
                ods_stream.write_workbook(out_ods, stream, srep, lambda *_: None)
            stage_path = self.dir / "stage-ods.sqlite"
            stage_path.write_bytes(b"")
            with import_stage.ImportStage(stage_path) as stage:
                rep2 = ods_stream.read_workbook(out_ods, {"mode": "formulas"}, stage, lambda *_: None)
                self.assertEqual(rep2.entries(), [])
                self.assertEqual(len(stage.defined_names()), 2)
                geoms = stage.sheet_geometries()
                self.assertEqual(len(geoms[0].get("sheet_tables", [])), 1)
                self.assertIsNotNone(geoms[1].get("auto_filter"))
        finally:
            book.close()


class CorpusFormulaReachVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _import_corpus(self, filename, mode="formulas"):
        path = CORPUS / filename
        stage_path = self.dir / f"stage-{filename}-{mode}.sqlite"
        stage_path.write_bytes(b"")
        with import_stage.ImportStage(stage_path) as stage:
            report = xlsx_stream.read_workbook(path, {"mode": mode}, stage, lambda *_: None)
            summary = stage.finish(report, {"format": "xlsx", "mode": mode, "source": {"kind": "upload", "upload_id": "c1"}})
        book = Workbook(self.dir / f"{filename}-{mode}.dhwb", create=True)
        _mutate(book, {
            "action": "workbook_import",
            "stage_id": summary["stage_id"],
            "stage_digest": summary["stage_digest"],
            "_stage_path": str(stage_path),
        })
        return book, summary

    def test_defined_names_corpus_is_clean_and_matches_excel(self):
        book, summary = self._import_corpus("defined-names.xlsx", "formulas")
        try:
            self.assertEqual(summary["report_entries"], [])
            calc = book.calculator()
            sid = book.sheet("Names")
            self.assertAlmostEqual(calc.cell(sid, 3, 2), 40.0)
            self.assertEqual(calc.cell(sid, 4, 2), 6)
            self.assertEqual(recovery.inspect_inputs(book)["unevaluable_formulas"]["count"], 0)
        finally:
            book.close()

    def test_error_cells_corpus_is_clean_and_preserves_all_error_codes(self):
        book, summary = self._import_corpus("error-cells.xlsx", "formulas")
        try:
            self.assertEqual(summary["report_entries"], [])
            sid = book.sheet("Errors")
            self.assertEqual(book.raw(sid, 1, 1), {"source": "#DIV/0!", "kind": "error", "style": {}})
            self.assertEqual(book.raw(sid, 2, 1)["kind"], "error")
            self.assertEqual(book.raw(sid, 2, 1)["source"], "#N/A")
            self.assertEqual(book.raw(sid, 1, 2)["kind"], "formula")
        finally:
            book.close()

    def test_excel_table_corpus_is_clean_and_matches_excel(self):
        book, summary = self._import_corpus("excel-table.xlsx", "formulas")
        try:
            self.assertEqual(summary["report_entries"], [])
            calc = book.calculator()
            self.assertEqual(calc.cell(book.sheet("Tables"), 2, 4), 12)
            self.assertEqual(recovery.inspect_inputs(book)["unevaluable_formulas"]["count"], 0)
        finally:
            book.close()

    def test_external_3d_corpus_evaluates_3d_cleanly_and_reports_only_external(self):
        book, summary = self._import_corpus("external-3d-references.xlsx", "formulas")
        try:
            cats = {e["category"] for e in summary["report_entries"]}
            self.assertNotIn("formula.unsupported_reference", cats)
            self.assertIn("formula.external_reference", cats)
            self.assertEqual(book.calculator().cell(book.sheet("First"), 3, 1), 3)
        finally:
            book.close()


class Pr8aCReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ods_this_row_structured_ref_2d_array_and_3d_whole_col_row(self):
        from datahorizon import ods_tables
        # Fix #1: [@Qty] inside a table row resolves using 3-tuple current_cell (sheet, row, col).
        tmap = {
            "orders": {
                "sheet": "Sheet1", "name": "Orders",
                "r1": 1, "c1": 1, "r2": 3, "c2": 3,
                "header_row": True, "totals_row": False,
                "columns": [{"name": "Item"}, {"name": "Qty"}, {"name": "Double"}],
            }
        }
        rep = ConversionReport()
        out = ods.native_to_ods(
            "=[@Qty]*2", report=rep, sheet_names=["Sheet1"],
            sheet_tables=tmap, current_sheet="Sheet1", current_cell=(2, 3),
        )
        self.assertIn("B2", out)
        self.assertTrue(any(e["category"] == "formula.structured_reference" for e in rep.entries()))

        # Fix #2: 2D inline array constant {1,2;3,4} round-trips through OpenFormula {1.0;2.0|3.0;4.0}.
        of_arr = ods.native_to_ods("=SUM(BYCOL({1,2;3,4},MAX))", sheet_names=["Sheet1"])
        self.assertIn("|", of_arr)
        self.assertEqual(ods.ods_to_native(of_arr, ["Sheet1"]), "=SUM(BYCOL({1.0,2.0;3.0,4.0},MAX))")

        # Fix #3: 3D whole-column and whole-row ODS refs preserve both endpoints.
        self.assertEqual(ods.ods_to_native("of:=SUM([One.A:Two.A])", ["One", "Two"]), "=SUM(One:Two!A:A)")
        self.assertEqual(ods.ods_to_native("of:=SUM([One.1:Two.1])", ["One", "Two"]), "=SUM(One:Two!1:1)")

        # Fix #12: relative ODF <table:named-range> preserved as expression name; base_sheet honored on export.
        import xml.etree.ElementTree as ET
        nr = ET.Element(ods.q(ods.T, "named-range"), {
            ods.q(ods.T, "name"): "RelCell",
            ods.q(ods.T, "cell-range-address"): "Sheet1.A1",
            ods.q(ods.T, "base-cell-address"): "$Sheet2.$B$3",
        })
        rec = ods_tables.parse_ods_named_item(nr, None, {"sheet1": 0, "sheet2": 1}, set(), 0)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["kind"], "expression")
        self.assertEqual((rec["base_sheet_pos"], rec["base_row"], rec["base_col"]), (1, 3, 2))
        ne_el = ods_tables.ods_named_expressions_element(
            [{"name": "RelCell", "kind": "expression", "formula": "=A1", "base_sheet": "Sheet2", "base_row": 3, "base_col": 2}],
            ["Sheet1", "Sheet2"],
            scope_sheet=None,
            convert_formula=lambda f: ods.native_to_ods(f, None, ["Sheet1", "Sheet2"]),
        )
        child = list(ne_el)[0]
        self.assertEqual(child.get(ods.q(ods.T, "base-cell-address")), "$'Sheet2'.$B$3")

    def test_xlsx_quoted_sheet_range_nameless_table_style_and_table_parts_rid(self):
        import xml.etree.ElementTree as ET
        from datahorizon import xlsx_tables
        # Fix #7: quoted sheet names containing &, -, (, ) parse as pure absolute range names.
        for ref, sh in (("'P&L'!$A$1:$B$2", "p&l"), ("'Sales (2026)'!$A$1", "sales (2026)"), ("'Q1-Q2'!$C$4", "q1-q2")):
            parsed = xlsx_tables._parse_pure_absolute_range(ref, {sh: 0})
            self.assertIsNotNone(parsed, ref)
            self.assertEqual(parsed[0], 0)

        # Fix #6: <tableStyleInfo> without name attribute preserves show* flags and exports cleanly.
        ns = interchange.TRANSITIONAL
        tbl_xml = ET.fromstring(
            f'<table xmlns="{xlsx_tables.S_NS}" id="1" name="Orders1" displayName="Orders1" ref="A1:B2">'
            f'<tableColumns count="2"><tableColumn id="1" name="A"/><tableColumn id="2" name="B"/></tableColumns>'
            f'<tableStyleInfo showFirstColumn="1" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/>'
            f'</table>'
        )
        parsed_tbl = xlsx_tables._parse_xlsx_table_part(tbl_xml, ns, ConversionReport(), "Sheet1")
        self.assertIsNotNone(parsed_tbl)
        self.assertIsNotNone(parsed_tbl["style"])
        self.assertNotIn("name", parsed_tbl["style"])
        self.assertTrue(parsed_tbl["style"]["show_first_column"])
        exported_el = xlsx_tables.xlsx_table_element(parsed_tbl, 1)
        si = exported_el.find("tableStyleInfo")
        self.assertIsNotNone(si)
        self.assertIsNone(si.get("name"))
        self.assertEqual(si.get("showFirstColumn"), "1")

        # Fix #13: xlsx_table_parts_element emits r:id instead of {R_NS}id (ns0:id).
        tp_bytes = ET.tostring(xlsx_tables.xlsx_table_parts_element(["rId1"]), encoding="unicode")
        self.assertIn('r:id="rId1"', tp_bytes)
        self.assertNotIn("ns0:", tp_bytes)

    def test_add_sheets_chained_rename_shadowing_lambda_call_and_v13_upgrade(self):
        # Fixes #4, #5a, #5b, #5c, #5d, #8:
        # Destination already has MyRate, MyFn (LAMBDA), 64-char v6 name, and Sales table.
        long_v6 = "A" * 64
        dest = Workbook(self.dir / "dest.dhwb", create=True)
        try:
            _mutate(dest, {"action": "edit", "sheet": "Sheet1", "cells": [
                {"row": 1, "col": 1, "source": "10", "kind": "number"},
                {"row": 2, "col": 1, "source": "Item", "kind": "text"},
                {"row": 2, "col": 2, "source": "Val", "kind": "text"},
                {"row": 3, "col": 1, "source": "A", "kind": "text"},
                {"row": 3, "col": 2, "source": "1", "kind": "number"},
            ]})
            _mutate(dest, {"action": "name_save", "name": "MyRate", "reference": "Sheet1!A1"})
            _mutate(dest, {"action": "name_save", "name": "MyFn", "kind": "expression", "formula": "=LAMBDA(x,x+1)"})
            _mutate(dest, {"action": "name_save", "name": long_v6, "reference": "Sheet1!A1"})
            _mutate(dest, {"action": "sheet_table_save", "sheet": "Sheet1", "name": "Sales", "r1": 2, "c1": 1, "r2": 3, "c2": 2})

            # Source imports colliding MyRate AND already-named MyRate_2 (must not double-rewrite!),
            # colliding MyFn called as =MyFn(5), sheet-scoped MyRate shadowing wb MyRate on ShadowSheet,
            # colliding Sales table with calculated_formula referencing Sales and MyRate, and colliding 64-char v6 name.
            _mutate(dest, {
                "action": "workbook_import",
                "target": "add_sheets",
                "sheets": [
                    {
                        "name": "Imp",
                        "cells": [
                            {"row": 1, "col": 1, "kind": "number", "source": "2"},
                            {"row": 1, "col": 2, "kind": "number", "source": "3"},
                            {"row": 2, "col": 1, "kind": "formula", "source": "=MyRate+MyRate_2"},
                            {"row": 2, "col": 2, "kind": "formula", "source": "=MyFn(5)"},
                            {"row": 4, "col": 1, "kind": "text", "source": "Qty"},
                            {"row": 4, "col": 2, "kind": "text", "source": "Total"},
                            {"row": 5, "col": 1, "kind": "number", "source": "4"},
                            {"row": 5, "col": 2, "kind": "formula", "source": "=[@Qty]*MyRate"},
                        ],
                        "geometry": {
                            "sheet_tables": [{
                                "id": "11111111-1111-4111-8111-111111111111",
                                "name": "Sales",
                                "r1": 4, "c1": 1, "r2": 5, "c2": 2,
                                "header_row": True, "totals_row": False,
                                "columns": [
                                    {"name": "Qty", "totals_function": None, "totals_formula": None, "calculated_formula": None},
                                    {"name": "Total", "totals_function": None, "totals_formula": None, "calculated_formula": "=Sales[@Qty]*MyRate"},
                                ],
                                "auto_filter": True, "filters": [], "style": None,
                            }],
                        },
                    },
                    {
                        "name": "ShadowSheet",
                        "cells": [
                            {"row": 1, "col": 1, "kind": "number", "source": "99"},
                            {"row": 2, "col": 1, "kind": "formula", "source": "=MyRate"},
                        ],
                    },
                ],
                "defined_names": [
                    {"name": "MyRate", "kind": "range", "sheet_pos": 0, "row1": 1, "col1": 1, "row2": 1, "col2": 1},
                    {"name": "MyRate_2", "kind": "range", "sheet_pos": 0, "row1": 1, "col1": 2, "row2": 1, "col2": 2},
                    {"name": "MyFn", "kind": "expression", "formula": "=LAMBDA(x,x*10)"},
                    {"name": long_v6, "kind": "range", "sheet_pos": 0, "row1": 1, "col1": 1, "row2": 1, "col2": 1},
                    {"name": "MyRate", "kind": "range", "scope_sheet_pos": 1, "sheet_pos": 1, "row1": 1, "col1": 1, "row2": 1, "col2": 1},
                ],
            })
            calc = dest.calculator()
            imp_id = dest.sheet("Imp")
            sh_id = dest.sheet("ShadowSheet")
            # MyRate -> MyRate_3 (did not collide with MyRate_2!), so Imp!A2 = 2 + 3 = 5.
            self.assertEqual(dest.raw(imp_id, 2, 1)["source"], "=MyRate_3+MyRate_2")
            self.assertEqual(calc.cell(imp_id, 2, 1), 5)
            # Colliding LAMBDA call MyFn(5) -> MyFn_2(5) = 50.
            self.assertEqual(dest.raw(imp_id, 2, 2)["source"], "=MyFn_2(5)")
            self.assertEqual(calc.cell(imp_id, 2, 2), 50)
            # ShadowSheet defines sheet-scoped MyRate=99 -> MUST NOT be rewritten to MyRate_3!
            self.assertEqual(dest.raw(sh_id, 2, 1)["source"], "=MyRate")
            self.assertEqual(calc.cell(sh_id, 2, 1), 99)
            # Table calculated_formula was rewritten to Sales_2 and MyRate_3.
            imp_tbl = next(t for sid, _, t in st_mod.tables(dest.db) if sid == imp_id)
            self.assertEqual(imp_tbl["name"], "Sales_2")
            self.assertEqual(imp_tbl["columns"][1]["calculated_formula"], "=Sales_2[@Qty]*MyRate_3")
        finally:
            dest.close()

        # Verify v6-only destination with 64-char name upgrades to v13 when disambiguation grows name to 66 chars.
        v6_dest = Workbook(self.dir / "v6dest.dhwb", create=True)
        try:
            _mutate(v6_dest, {"action": "name_save", "name": long_v6, "reference": "Sheet1!A1"})
            self.assertLess(v6_dest.db.execute("SELECT format_version FROM dh_meta").fetchone()[0], 13)
            _mutate(v6_dest, {
                "action": "workbook_import",
                "target": "add_sheets",
                "sheets": [{"name": "Extra", "cells": [{"row": 1, "col": 1, "kind": "number", "source": "7"}]}],
                "defined_names": [{"name": long_v6, "kind": "range", "sheet_pos": 0, "row1": 1, "col1": 1, "row2": 1, "col2": 1}],
            })
            self.assertEqual(v6_dest.db.execute("SELECT format_version FROM dh_meta").fetchone()[0], 13)
        finally:
            v6_dest.close()


if __name__ == "__main__":
    unittest.main()
