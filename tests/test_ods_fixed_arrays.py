# SPDX-License-Identifier: GPL-3.0-only
"""Bounded and streaming ODS matrix transfers."""
import base64
import unittest
from xml.etree import ElementTree as ET
import zipfile

from datahorizon import ods_stream
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError
from datahorizon.ods import O, T, q, ods_export, ods_preview
from ods_builder import workbook_bytes
from test_attachments_interchange import _apply_preview_workbook, _stage_and_apply
from test_fixed_array_catalog import op
from test_ods_degrade import row, number, formula
from test_ods_stream import ListSink
import test_validations_interchange as transfer


def span(height, width):
    return f' table:number-matrix-rows-spanned="{height}" table:number-matrix-columns-spanned="{width}"'


STYLES = ('<style:style style:name="bold" style:family="table-cell">'
          '<style:text-properties fo:font-weight="bold"/></style:style>')
ROWS = (row(number(2), formula("of:=[.A1:.A3]*2", 91, extra=span(3, 1)),
            formula("of:=SUM([.A1:.A3]*2)", 92, extra=span(1, 1))) +
        row(number(3), number(94, **{"table:style-name":"bold"})) +
        row(number(4), number(96)))


class MatrixTransfers(unittest.TestCase):
    setUp = transfer.ValidationInterchange.setUp
    book = transfer.ValidationInterchange.book

    def read(self, rows, mode="formulas", stream=False):
        data = workbook_bytes({"Matrix":rows}, styles=STYLES)
        if stream:
            path = self.tmp/"input.ods"
            path.write_bytes(data)
            sink = ListSink()
            report = ods_stream.read_workbook(path, dict(mode=mode), sink, lambda *_:None)
            return sink.sheets[0][1], sink.geometries[0], report.entries()
        preview = ods_preview(dict(mode=mode, scope="workbook", file_base64=base64.b64encode(data).decode()))
        sheet = preview["workbook_sheets"][0]
        return sheet["cells"], sheet.get("geometry", {}), preview["report_entries"]

    def test_stale_styled_children_and_one_cell_matrix(self):
        for mode in ("formulas","mixed","values"):
            cells, geom, reports = self.read(ROWS, mode)
            self.assertEqual((cells, geom, reports), self.read(ROWS, mode, True))
            self.assertFalse(reports)
            column = [c for c in cells if c["col"] == 2]
            self.assertTrue(column[1]["style"]["bold"])
            if mode == "values":
                self.assertNotIn("fixed_arrays", geom)
                self.assertEqual([c["source"] for c in column], ["91","94","96"])
            else:
                self.assertEqual(geom["fixed_arrays"], [[1,2,3,2],[1,3,1,3]])
                self.assertEqual([c["source"] for c in column], ["=A1:A3*2",""])

    def test_formula_export_keeps_style_but_drops_dynamic_cache(self):
        book = self.book()
        op(book, "edit", cells=[dict(row=1, col=1, source="=SEQUENCE(2)"),
                                dict(row=2, col=1, source="", style={"bold": True})])
        output = ods_export(book.read_workbook(), dict(mode="formulas"))
        preview = ods_preview(dict(file_base64=output["file_base64"], scope="workbook", mode="formulas"))
        cells = preview["workbook_sheets"][0]["cells"]
        child = next(c for c in cells if c["row"] == 2)
        self.assertEqual(child["source"], "")
        self.assertTrue(child["style"]["bold"])

    def test_matrix_writers_round_trip_both_readers(self):
        original = self.book()
        cells, geom, _ = self.read(ROWS)
        op(original, "workbook_import", sheets=[dict(name="Matrix",cells=cells,geometry=geom)])
        op(original, "sheet_add", name="Other")
        op(original, "fixed_array_set", sheet="Other", r1=1,c1=2,r2=2,c2=3, formula="=7")
        for writer in (False, True):
            path = self.tmp/f"output-{writer}.ods"
            if writer:
                with original.stream_workbook() as source:
                    ods_stream.write_workbook(path, source, ConversionReport(), lambda *_:None)
            else:
                output = ods_export(original.read_workbook(), dict(mode="formulas"))
                path.write_bytes(base64.b64decode(output["file_base64"]))
            with zipfile.ZipFile(path) as archive:
                root = ET.fromstring(archive.read("content.xml"))
                anchors = [e for e in root.iter(q(T,"table-cell")) if q(T,"formula") in e.attrib]
                self.assertEqual([(e.get(q(T,"number-matrix-rows-spanned")), e.get(q(T,"number-matrix-columns-spanned")))
                                  for e in anchors], [("3","1"), ("1","1"), ("2","2")])
                if not writer:
                    values = [e.get(q(O,"value")) for e in root.iter(q(T,"table-cell"))]
                    self.assertIn(8, [float(v) for v in values if v])
                    cached = ods_preview(dict(file_base64=base64.b64encode(path.read_bytes()).decode(),
                                              scope="workbook", mode="values"))
                    inputs = cached["workbook_sheets"][0]["cells"]
                    self.assertEqual([float(c["source"]) for c in inputs if c["col"] == 2], [4, 6, 8])
            for staged in (False, True):
                dest = self.book()
                if staged:
                    summary, _ = _stage_and_apply(dest, path, "ods", self.tmp, mode="mixed")
                else:
                    summary = ods_preview(dict(file_base64=base64.b64encode(path.read_bytes()).decode(),
                                               scope="workbook", mode="mixed"))
                    _apply_preview_workbook(dest, summary)
                self.assertEqual(summary["report_entries"], [])
                result = dest.read("Matrix", dict(r1=1,c1=2,r2=3,c2=3))
                self.assertEqual(result["fixed_arrays"], geom["fixed_arrays"])
                self.assertEqual([c["value"] for c in result["cells"]], [4,18,6,8])
                self.assertTrue(result["cells"][2]["style"]["bold"])
                self.assertEqual(dest.read("Other", dict(r1=2,r2=2,c1=3,c2=3))["cells"][0]["value"], 7)
                op(dest, "edit", sheet="Matrix", cells=[dict(row=3,col=1,source="5")])
                self.assertEqual(dest.read("Matrix", dict(r1=3,r2=3,c1=2,c2=2))["cells"][0]["value"], 10)

    def test_repeated_caches_and_unadmitted_fallback(self):
        body = (row(formula("of:=1", 0, extra=span(3,2)), number(8)) +
                '<table:table-row table:number-rows-repeated="2">' +
                number(7, **{"table:number-columns-repeated":"2"}) + '</table:table-row>')
        for stream in (False, True):
            cells, geom, entries = self.read(body, "mixed", stream)
            self.assertEqual(geom["fixed_arrays"], [[1,1,3,2]])
            self.assertFalse(entries)
            self.assertEqual([c["source"] for c in cells], ["=1"])
            cells, geom, entries = self.read(body.replace("of:=1","of:=UNKNOWN()"), "mixed", stream)
            self.assertNotIn("fixed_arrays", geom)
            self.assertTrue(entries)
            self.assertEqual(len(cells), 6)

    def test_repeated_input_straddling_edge_and_bad_spans_fail(self):
        anchor = formula("of:=1", 0, extra=span(2,1))
        for body, code in (
            (row(anchor)+row(formula("of:=2")), "INVALID_SPREADSHEET"),
            (row(anchor)+row(number(8, **{"table:number-columns-repeated":"2"})), "INVALID_SPREADSHEET"),
            (row(anchor.replace("table:formula=", 'table:number-columns-repeated="2" table:formula=')), "INVALID_SPREADSHEET"),
            (row(formula("of:=1", 0, extra=span(65537,1))), "LIMIT"),
            (row(formula("of:=1", 0, extra=span(0,1))), "LIMIT"),
        ):
            for stream in (False, True):
                with self.subTest(stream=stream,body=body), self.assertRaises(EngineError) as error:
                    self.read(body, "mixed", stream)
                self.assertEqual(error.exception.body["code"], code)
