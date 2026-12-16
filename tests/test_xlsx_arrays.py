# SPDX-License-Identifier: GPL-3.0-only
"""Dynamic array behavior at the XLSX and calculation boundaries."""
import base64
from contextlib import closing
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile

from datahorizon.conversion_report import ConversionReport
from datahorizon.xlsx_stream import read_workbook, write_workbook
from test_export_unevaluable import ServiceCase, CORPUS
from test_xlsx_stream import ListSink, STYLES
from xlsx_builder import workbook_bytes, STRICT, TRANSITIONAL

from datahorizon.engine import EngineError, Workbook
from datahorizon.formulas.parser import Parser
from datahorizon.interchange import (
    xlsx_export, xlsx_preview, FUTURE_PREFIX, map_formula_functions, native_formula_to_xlsx, xlsx_formula_to_native,
)


class OperatorTests(unittest.TestCase):
    def test_nested_operator_round_trip(self):
        for source, expected in (
            ("=@A1:A3+SUM(A1#)", "=_xlfn.SINGLE(A1:A3)+SUM(_xlfn.ANCHORARRAY(A1))"),
            ("=@A1#", "=_xlfn.SINGLE(_xlfn.ANCHORARRAY(A1))"),
            ("=@SEQUENCE(3)", "=_xlfn.SINGLE(_xlfn.SEQUENCE(3))"),
            ("=IFERROR(A1#,#REF!)", "=IFERROR(_xlfn.ANCHORARRAY(A1),#REF!)"),
            ("=SUM('A#@''s'!$A$1#)", "=SUM(_xlfn.ANCHORARRAY('A#@''s'!$A$1))"),
        ):
            with self.subTest(source=source):
                encoded = native_formula_to_xlsx(source, sheet_names=["A#@'s"])
                self.assertEqual(encoded, expected)
                self.assertEqual(xlsx_formula_to_native(encoded), source)

    def test_precedence_and_repeat_export(self):
        for body in ("@(A1+A2)%", "(A1:B2)#", "@SUM(@A1#)", "@(A1+A2)*2",
                     "@(A1%)", "@(A1:A3 B2:B4)", "SUM(A1#,A1#)", "@(A1#*2)"):
            with self.subTest(body=body):
                restored = xlsx_formula_to_native(native_formula_to_xlsx("=" + body))
                self.assertEqual(Parser(body).parse(), Parser(restored[1:]).parse())
                self.assertEqual(xlsx_formula_to_native(native_formula_to_xlsx(restored)), restored)
        self.assertEqual(xlsx_formula_to_native("=_xlfn.single(A1+A2)*2"), "=@(A1+A2)*2")

    def test_single_grouping_on_intersection_and_inside_anchorarray(self):
        for source, native in (("=A1 _xlfn.SINGLE(B1)", "=A1 (@B1)"),
                               ("=_xlfn.ANCHORARRAY(_xlfn.SINGLE(A1))", "=(@A1)#")):
            self.assertEqual(xlsx_formula_to_native(source), native)
            self.assertEqual(Parser(xlsx_formula_to_native(native_formula_to_xlsx(native))[1:]).parse(),
                             Parser(native[1:]).parse())

    def test_literal_text_table_headers_and_bad_arity(self):
        source = '="A1# @ _xlfn.SINGLE(B1)"&Sales[@Amount]&Sales[SEQUENCE(3)]'
        self.assertEqual(map_formula_functions(source, FUTURE_PREFIX), source)
        self.assertEqual(xlsx_formula_to_native(source), source)
        self.assertEqual(xlsx_formula_to_native("=_xlfn.SINGLE(A1,B1)"), "=SINGLE(A1,B1)")
        self.assertEqual(xlsx_formula_to_native("=_xlfn.ANCHORARRAY()"), "=ANCHORARRAY()")
        for name in ("SINGLE", "ANCHORARRAY"):
            source = f"={name}(A1)"
            self.assertEqual(xlsx_formula_to_native(source), source)
            self.assertEqual(map_formula_functions(source, FUTURE_PREFIX), source)

    def test_selection_still_checks_native_bounds(self):
        for source in ("=SUM(A1#)", "=@A1:A4"):
            with self.assertRaises(EngineError):
                native_formula_to_xlsx(source, (1, 1, 3, 3))


def edit(book, cells):
    book.mutate(dict(action="edit", operation_id=str(uuid.uuid4()),
                     expected_state=book.state(), cells=cells))


def read_cell(book, row, col):
    cells = book.read("Sheet1", {"r1": row, "r2": row, "c1": col, "c2": col})["cells"]
    return cells[0] if cells else None


class DynamicCalculationTests(unittest.TestCase):
    def test_spill_read_without_anchor_resize_block_reopen_and_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dynamic.dhwb"
            with closing(Workbook(path, create=True)) as book:
                edit(book, [
                    dict(row=1, col=1, source="3"),
                    dict(row=1, col=2, source="=SEQUENCE(A1)"),
                    dict(row=1, col=3, source="=B3+10"),
                    dict(row=1, col=4, source="=SUM(B1#)"),
                    dict(row=2, col=5, source="=@B1:B3"),
                ])
                self.assertEqual(read_cell(book, 3, 2)["value"], 3)
                self.assertEqual(read_cell(book, 1, 3)["value"], 13)
                self.assertEqual(read_cell(book, 1, 4)["value"], 6)
                self.assertEqual(read_cell(book, 2, 5)["value"], 2)
                edit(book, [dict(row=1, col=1, source="2")])
                self.assertIsNone(read_cell(book, 3, 2))
                self.assertEqual(read_cell(book, 1, 3)["value"], 10)
                edit(book, [dict(row=2, col=2, source="blocker")])
                self.assertEqual(read_cell(book, 1, 2)["display"], "#SPILL!")
                edit(book, [dict(row=2, col=2, source="")])
                self.assertEqual(read_cell(book, 2, 2)["value"], 2)
            with closing(Workbook(path)) as book:
                self.assertEqual(read_cell(book, 2, 2)["spill_origin"], "B1")
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM cells WHERE col=2").fetchone()[0], 1)
                    db.execute("UPDATE cells SET source='4' WHERE row=1 AND col=1")
                    db.commit()
                book.refresh()
                self.assertEqual(read_cell(book, 1, 3)["value"], 13)
                self.assertEqual(read_cell(book, 4, 2)["value"], 4)


ROWS = """<row r="1"><c r="A1"><v>3</v></c>
<c r="B1" cm="2"><f t="array" ref="B1:B3">_xlfn.SEQUENCE(A1)</f><v>91</v></c>
<c r="C1"><f>SUM(_xlfn.ANCHORARRAY(B1))</f><v>6</v></c></row>
<row r="2"><c r="B2" s="1"><v>92</v></c>
<c r="C2"><f>_xlfn.SINGLE(B1:B3)</f><v>2</v></c></row>
<row r="3"><c r="B3"><v>93</v></c></row>"""


def package(rows=ROWS, *, strict=False, flag="1", external=False):
    ns = STRICT if strict else TRANSITIONAL
    metadata = f"""<metadata xmlns="{ns['main']}"
        xmlns:xda="http://schemas.microsoft.com/office/spreadsheetml/2017/dynamicarray">
        <metadataTypes count="2"><metadataType name="Other"/><metadataType name="XLDAPR" cellMeta="1"/></metadataTypes>
        <futureMetadata name="XLDAPR" count="2"><bk/><bk><extLst>
          <ext uri="{{BDBB8CDC-FA1E-496E-A857-3C3F30C029C3}}">
            <xda:dynamicArrayProperties fDynamic="{flag}" fCollapsed="0"/>
          </ext></extLst></bk></futureMetadata>
        <cellMetadata count="2"><bk><rc t="1" v="0"/></bk><bk><rc t="2" v="1"/></bk></cellMetadata>
    </metadata>"""
    target = 'TargetMode="External" Target="https://example.invalid/"' if external else 'Target="other.xml"'
    rel = f'<Relationship Id="rMeta" Type="{ns["rel"]}/sheetMetadata" {target}/>'
    return workbook_bytes({"Sheet1": rows}, strict=strict, styles_xml=STYLES.format(ns=ns["main"]),
                          extra_parts={"xl/other.xml": metadata}, workbook_rels=[rel])


class ArrayPackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def read(self, data, mode="formulas", stream=False):
        if stream:
            path = self.path / "book.xlsx"
            path.write_bytes(data)
            sink = ListSink()
            report = read_workbook(path, {"mode": mode}, sink, lambda *_: None)
            return sink.sheets[0][1], report.entries()
        result = xlsx_preview({"file_base64": base64.b64encode(data).decode(), "scope": "workbook", "mode": mode})
        return result["workbook_sheets"][0]["cells"], result["report_entries"]

    def both(self, data, mode="formulas"):
        result = self.read(data, mode)
        self.assertEqual(result, self.read(data, mode, stream=True))
        return result

    def test_cached_children_are_styled_blanks_only_in_formula_modes(self):
        for strict in (False, True):
            data = package(strict=strict)
            for mode in ("mixed", "formulas", "values"):
                with self.subTest(strict=strict, mode=mode):
                    cells, entries = self.both(data, mode)
                    self.assertEqual(entries, [])
                    column = [cell for cell in cells if cell["col"] == 2]
                    self.assertEqual([cell["source"] for cell in column],
                                     ["91", "92", "93"] if mode == "values" else ["=SEQUENCE(A1)", "", ""])
                    self.assertTrue(column[1]["style"]["bold"])
                    if mode == "values":
                        continue
                    preview = xlsx_preview({"file_base64": base64.b64encode(data).decode(), "mode": mode})
                    self.assertEqual(cells, preview["cells"])
                    with closing(Workbook(self.path / f"{strict}-{mode}.dhwb", create=True)) as book:
                        edit(book, cells)
                        self.assertEqual(read_cell(book, 1, 3)["value"], 6)
                        self.assertEqual(read_cell(book, 2, 3)["value"], 2)
                        self.assertTrue(read_cell(book, 2, 2)["style"]["bold"])
                        self.assertEqual(read_cell(book, 3, 2)["value"], 3)
                        edit(book, [dict(row=1, col=1, source="5")])
                        self.assertEqual(read_cell(book, 1, 3)["value"], 15)
                        self.assertEqual(read_cell(book, 5, 2)["value"], 5)

    def test_filter_with_computed_mask_recalculates_two_columns(self):
        data = package("""
        <row r="1"><c r="A1"><v>1</v></c><c r="B1"><v>8</v></c>
          <c r="D1" cm="2"><f t="array" ref="D1:E2">_xlfn._xlws.FILTER(A1:B3,B1:B3&gt;10)</f><v>0</v></c>
          <c r="E1"><v>0</v></c></row>
        <row r="2"><c r="A2"><v>2</v></c><c r="B2"><v>11</v></c>
          <c r="D2"><v>0</v></c><c r="E2"><v>0</v></c></row>
        <row r="3"><c r="A3"><v>3</v></c><c r="B3"><v>15</v></c></row>""")
        cells, entries = self.both(data, "mixed")
        self.assertEqual(entries, [])
        with closing(Workbook(self.path / "filter.dhwb", create=True)) as book:
            edit(book, cells)
            self.assertEqual(read_cell(book, 2, 5)["value"], 15)
            self.assertEqual(read_cell(book, 1, 4)["value"], 2)
            edit(book, [dict(row=1, col=2, source="12")])
            self.assertEqual(read_cell(book, 1, 4)["value"], 1)
            self.assertEqual(read_cell(book, 3, 5)["value"], 15)
            restored = xlsx_export(book.read_workbook(), {"mode": "formulas"})
            saved, entries = self.both(base64.b64decode(restored["file_base64"]), "mixed")
            self.assertEqual(entries, [])
            self.assertEqual([c["source"] for c in saved if c["kind"] == "formula"], ["=FILTER(A1:B3,B1:B3>10)"])

    def test_wrapped_producers_consume_stale_children(self):
        for index, expression in enumerate(("IFERROR(_xlfn.SEQUENCE(A1),0)", "ABS(-_xlfn.SEQUENCE(A1))",
                                            "_xlfn.LET(n,A1,_xlfn.SEQUENCE(n))",
                                            "_xlfn.LET(x,_xlfn.SEQUENCE(3),x)",
                                            "_xlfn.LAMBDA(n,_xlfn.SEQUENCE(n))(3)",
                                            "_xlfn.LAMBDA(n,n)(_xlfn.SEQUENCE(3))",
                                            "_xlfn.IFS(TRUE,_xlfn.SEQUENCE(3))",
                                            "_xlfn.SWITCH(1,1,_xlfn.SEQUENCE(3))",
                                            "CHOOSE(1,_xlfn.SEQUENCE(3))")):
            with self.subTest(expression=expression):
                cells, entries = self.both(package(ROWS.replace("_xlfn.SEQUENCE(A1)", expression)), "mixed")
                self.assertEqual(entries, [])
                with closing(Workbook(self.path / f"wrapped-{index}.dhwb", create=True)) as book:
                    edit(book, cells)
                    self.assertEqual(read_cell(book, 3, 2)["value"], 3)

    def test_vector_xlookup_consumes_cached_children(self):
        rows = ROWS.replace("_xlfn.SEQUENCE(A1)", "_xlfn.XLOOKUP(E1:E3,A1:A5,D1:D5)")
        cells, entries = self.both(package(rows), "mixed")
        self.assertEqual(entries, [])
        self.assertFalse(any(c.get("source") in ("92", "93") for c in cells))

    def test_unrecognized_arrays_keep_their_caches_and_report(self):
        for data in (package(flag="0"), package(ROWS.replace('cm="2"', 'cm="1"')),
                     package(ROWS.replace("_xlfn.SEQUENCE(A1)", "A1:A3*2")),
                     package(ROWS.replace("_xlfn.SEQUENCE(A1)", "_xlfn.SEQUENCE()")),
                     package(ROWS.replace("_xlfn.SEQUENCE(A1)", "SUM(_xlfn.SEQUENCE(3))")),
                     package(ROWS.replace("_xlfn.SEQUENCE(A1)", "_xlfn.SEQUENCE(UNKNOWN())"))):
            cells, entries = self.both(data, "mixed")
            self.assertIn(entries[0]["category"], ("formula.array", "formula.unsupported_function"))
            self.assertEqual([c["source"] for c in cells if c["col"] == 2], ["91", "92", "93"])

    def test_lambda_and_shadowed_producers_do_not_claim_sibling_caches(self):
        for expression in ("_xlfn.LAMBDA(_xlpm.n,_xlpm.n+1)(A1)",
                           "_xlfn.XLOOKUP(A1,A1:A1,A1:A1)", "_xlfn.SWITCH(A1,3,10,0)",
                           "_xlfn.REDUCE(1,A1:A1,SUM)",
                           "_xlfn.LET(x,_xlfn.SEQUENCE(3),SUM(x))",
                           "_xlfn.LET(_xlpm.Filter,_xlfn.LAMBDA(_xlpm.n,_xlpm.n),_xlpm.Filter(A1))",
                           "_xlfn.LET(_xlpm.SEQUENCE,1,_xlpm.SEQUENCE(3))"):
            with self.subTest(expression=expression):
                cells, entries = self.both(package(ROWS.replace("_xlfn.SEQUENCE(A1)", expression)), "mixed")
                self.assertEqual(entries[0]["category"], "formula.array")
                self.assertEqual([c["source"] for c in cells if c["col"] == 2], ["91", "92", "93"])

    def test_horizontal_overlap_and_deferred_shared_members(self):
        first = '<row r="1"><c r="C1" cm="2"><f t="array" ref="C1:D2">_xlfn.SEQUENCE(2,2)</f></c></row>'
        overlap = '<row r="2"><c r="A2" cm="2"><f t="array" ref="A2:C2">_xlfn.SEQUENCE(1,3)</f></c></row>'
        deferred = ('<row r="2"><c r="C2"><f t="shared" si="1"/></c></row>'
                    '<row r="3"><c r="C3"><f t="shared" si="1" ref="C2:C3">B3+1</f></c></row>')
        for extra in (overlap, deferred):
            for stream in (False, True):
                with self.assertRaises(EngineError) as raised:
                    self.read(package(first + extra), stream=stream)
                self.assertEqual(raised.exception.body["code"], "INVALID_SPREADSHEET")
        separate = deferred.replace("C2", "A2").replace("C3", "A3")
        # The streaming sink receives deferred members after their master.
        for stream in (False, True):
            cells, entries = self.read(package(first + separate), stream=stream)
            self.assertEqual(entries, [])
            self.assertEqual({c["row"]: c["source"] for c in cells if c["col"] == 1}, {2: "=B2+1", 3: "=B3+1"})

    def test_bad_extents_and_conflicts_fail_before_apply(self):
        for data, code in (
            (package(external=True), "INVALID_SPREADSHEET"),
            (package(ROWS.replace('ref="B1:B3"', 'ref="A1:B3"')), "INVALID_SPREADSHEET"),
            (package(ROWS.replace('ref="B1:B3"', 'ref="B1:B65537"')), "LIMIT"),
            (package(ROWS.replace("<v>92", "<f>3</f><v>92")), "INVALID_SPREADSHEET"),
            (package('<row r="3"><c r="B3"><v>7</v></c></row>' + ROWS), "INVALID_SPREADSHEET"),
        ):
            for stream in (False, True):
                with self.subTest(code=code, stream=stream):
                    with self.assertRaises(EngineError) as raised:
                        self.read(data, stream=stream)
                    self.assertEqual(raised.exception.body["code"], code)

    def test_single_cell_dynamic_consumers_are_not_replaced_by_caches(self):
        rows = ROWS.replace('<c r="C1"><f>', '<c r="C1" cm="2"><f t="array" ref="C1">')
        rows = rows.replace('<c r="C2"><f>', '<c r="C2" cm="2"><f t="array" ref="C2:C2">')
        cells, entries = self.both(package(rows), "mixed")
        self.assertEqual(entries, [])
        self.assertEqual([c["source"] for c in cells if c["col"] == 3], ["=SUM(B1#)", "=@B1:B3"])

    def test_independent_package_implementations(self):
        try:
            import xlsxwriter
            import openpyxl
        except ImportError:
            self.skipTest("Optional XlsxWriter and openpyxl readers unavailable")
        buf = io.BytesIO()
        with xlsxwriter.Workbook(buf, {"in_memory": True}) as writer:
            sheet = writer.add_worksheet()
            sheet.write("A1", 3)
            sheet.write_dynamic_array_formula("B1:B3", "=SEQUENCE(A1)")
            sheet.write_formula("C1", "=SUM(ANCHORARRAY(B1))")
            sheet.write_formula("C2", "=SINGLE(B1:B3)")
        cells, entries = self.both(buf.getvalue(), "mixed")
        self.assertEqual(entries, [])
        with closing(Workbook(self.path / "independent.dhwb", create=True)) as book:
            edit(book, cells)
            self.assertEqual(read_cell(book, 1, 3)["value"], 6)
            self.assertEqual(read_cell(book, 2, 3)["value"], 2)
            snapshot = book.read_workbook()
            out = self.path / "independent.xlsx"
            write_workbook(out, [(s["name"], iter(s["cells"])) for s in snapshot["sheets"]],
                           ConversionReport(), lambda *_: None)
            bounded = base64.b64decode(xlsx_export(snapshot, {"mode": "formulas"})["file_base64"])
        for data in (bounded, out.read_bytes()):
            with closing(openpyxl.load_workbook(io.BytesIO(data))) as check:
                self.assertEqual(check.active["B1"].value.text, "=_xlfn.SEQUENCE(A1)")
                self.assertEqual(check.active["C1"].value.text, "=SUM(_xlfn.ANCHORARRAY(B1))")
                self.assertEqual(check.active["C2"].value.text, "=_xlfn.SINGLE(B1:B3)")

    def test_writers_share_metadata_and_round_trip_after_edit(self):
        with closing(Workbook(self.path / "export.dhwb", create=True)) as book:
            edit(book, self.both(package())[0])
            snapshot = book.read_workbook()
            out = self.path / "stream.xlsx"
            write_workbook(out, [(s["name"], iter(s["cells"])) for s in snapshot["sheets"]],
                           ConversionReport(), lambda *_: None)
            bounded = base64.b64decode(xlsx_export(snapshot, {"mode": "formulas"})["file_base64"])
            values = base64.b64decode(xlsx_export(snapshot, {"mode": "values"})["file_base64"])
        with zipfile.ZipFile(io.BytesIO(values)) as archive:
            self.assertNotIn("xl/metadata.xml", archive.namelist())
            sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertIsNone(sheet.find(".//{*}f"))
            for address, value in (("B1", 1), ("B2", 2), ("B3", 3), ("C1", 6)):
                self.assertEqual(float(sheet.find(f".//{{*}}c[@r='{address}']/{{*}}v").text), value)
        for i, data in enumerate((bounded, out.read_bytes())):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                self.assertEqual(archive.namelist().count("xl/metadata.xml"), 1)
                self.assertIn(b"sheetMetadata+xml", archive.read("[Content_Types].xml"))
                self.assertIn(b"/sheetMetadata", archive.read("xl/_rels/workbook.xml.rels"))
                sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                self.assertEqual([c.get("r") for c in sheet.findall(".//{*}c[@cm='1']")], ["B1", "C1", "C2"])
                self.assertEqual(sheet.find(".//{*}f[@t='array']").get("ref"), "B1")
                self.assertEqual(sheet.find(".//{*}c[@r='C1']/{*}f").text, "SUM(_xlfn.ANCHORARRAY(B1))")
            cells, entries = self.both(data)
            self.assertEqual(entries, [])
            with closing(Workbook(self.path / f"read-{i}.dhwb", create=True)) as book:
                edit(book, cells)
                edit(book, [dict(row=1, col=1, source="4")])
                self.assertEqual(read_cell(book, 1, 3)["value"], 10)
                self.assertTrue(read_cell(book, 2, 2)["style"]["bold"])


class ArrayServiceTests(ServiceCase):
    def test_staged_apply_worker_history_and_streamed_export(self):
        for mode in ("mixed", "formulas", "values"):
            with self.subTest(mode=mode):
                summary = self.client.prepare_spreadsheet_file(CORPUS / "dynamic-arrays.xlsx", mode=mode, local=True)
                self.assertEqual(summary["report_entries"], [])
                with closing(self.client.open(self.temp / (mode + ".dhwb"), create=True)) as book:
                    book.import_staged(summary)

                    def cell(row, col):
                        return book.read(r1=row, r2=row, c1=col, c2=col)["cells"][0]

                    self.assertEqual(cell(3, 2)["value"], 93 if mode == "values" else 3)
                    book.set(1, 1, "5")
                    if mode == "values":
                        self.assertEqual(cell(3, 2)["value"], 93)
                        self.assertEqual(cell(1, 3)["value"], 6)
                        continue
                    self.assertEqual(cell(5, 2)["value"], 5)
                    self.assertEqual(cell(1, 3)["value"], 15)
                    self.assertEqual(cell(2, 3)["value"], 2)
                    book.apply("undo")
                    self.assertEqual(cell(1, 3)["value"], 6)
                    book.apply("redo")
                    self.assertEqual(cell(1, 3)["value"], 15)
                    out = self.temp / (mode + ".xlsx")
                    book.export_spreadsheet_file(out)
                    with closing(self.imported(out, mode + "-restored")) as restored:
                        self.assertEqual(restored.read(r1=5, r2=5, c1=2, c2=2)["cells"][0]["value"], 5)
