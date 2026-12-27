# SPDX-License-Identifier: GPL-3.0-only
"""The streamed XLSX writer's shortcut for plain numbers writes exactly what export_cell writes."""
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest import mock

from datahorizon import xlsx_stream
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError
from datahorizon.interchange import export_cell
from datahorizon.temporal import Temporal, export_temporal_style
from datahorizon.xlsx_stream import plain_number, shows_as_stored, write_workbook
from datahorizon.xlsx_styles import StyleTable

VALUES = (0.0, -0.0, 1.0, 0.1, 1e-300, 1.7976931348623157e308, 9007199254740991.0)


def number(value=1.5, row=1, col=1, **extra):
    return {"row": row, "col": col, "source": str(value), "kind": "number", "style": {}, "value": value,
            "calculation": "current", **extra}


def element_text(cell, style):
    element = export_cell(cell, style, sheet="S", mode="formulas", report=ConversionReport(), whole=True, names=["S"])
    return ET.tostring(element, encoding="unicode")


class Sheets(list):
    """(name, cells) pairs with the sheet geometries, as a workbook stream carries them."""
    def __init__(self, pairs, geometries):
        super().__init__(pairs)
        self.geometries = geometries


def parts(cells):
    """Every part of the package written for one sheet of `cells`, and the report's lines."""
    return package(Sheets([("S", iter(cells))], [{}]))


def package(sheets):
    report = ConversionReport()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "out.xlsx"
        write_workbook(path, sheets, report, lambda completed, phase: None)
        with zipfile.ZipFile(path) as archive:
            return {name: archive.read(name) for name in archive.namelist()}, report.lines()


def dated(kind, text, **extra):
    """A number cell carrying a temporal result, as a calculated value does."""
    return {**number(**extra), "value": Temporal(text, kind), "value_kind": kind}


def defaults_book():
    """A sheet without default styles whose first cell is styled, and one with row and column default styles.

    Both hold dates by value_kind, by cell format and formulas with date results; the second also by column format."""
    styled = {"format": "fixed2", "bold": True}
    day = {"format": "date_iso"}
    plain = [
        number(1.5, col=1, style=styled), number(2.5, col=2), number(46095.0, col=3, style=day),
        dated("date", "2026-03-14", col=4), dated("time", "12:00:00", col=5),
        dated("datetime", "2026-03-14T12:00:00", col=6, style=styled),
        {**number(col=7), "kind": "date", "value": Temporal("2026-01-02", "date"), "value_kind": "date"},
        {**number(col=8), "kind": "formula", "source": "=TODAY()", "value_kind": "date"},
        {**number(col=9), "kind": "formula", "source": "=NOW()", "value_kind": "datetime", "style": day},
        {**number(col=10), "kind": "text", "value": "x"}, number(3.5, col=11),
        number(4.5, col=12, style={"bold": True}),  # a style that names no format
    ]
    defaulted = [
        number(1.0, col=1), number(46095.0, col=3), dated("date", "2026-03-14", col=4),
        number(2.0, row=2, col=1), dated("date", "2026-03-14", row=2, col=2), number(4.0, row=2, col=3),
        number(5.0, row=3, col=1, style=styled), number(46095.0, row=3, col=2, style=day),
        dated("date", "2026-03-14", row=3, col=3),
        {**number(row=3, col=4), "kind": "formula", "source": "=TODAY()", "value_kind": "date"},
        {**number(row=4, col=3), "kind": "formula", "source": "=A1"},
    ]
    sheet_styles = {"styles": [{"background": "#ff0000"}, day, {"format": "percent"}],
                    "row_ranges": [[2, 2, 0]], "column_ranges": [[3, 3, 1], [4, 4, 2]]}
    return Sheets([("Plain", iter(plain)), ("Defaults", iter(defaulted))], [{}, {"sheet_styles": sheet_styles}])


# defaults_book()'s two sheet parts and its report as the writer wrote them at commit a09fa62, before it skipped
# anything; one tag per line, so that a failure shows what differs.
SHEETS = {
    "xl/worksheets/sheet1.xml": """\
<?xml version='1.0' encoding='utf-8'?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheetData>
<row r="1">
<c r="A1" s="1">
<v>1.5</v>
</c>
<c r="B1" s="0">
<v>2.5</v>
</c>
<c r="C1" s="2">
<v>46095.0</v>
</c>
<c r="D1" s="2" t="d">
<v>2026-03-14</v>
</c>
<c r="E1" s="3" t="d">
<v>12:00:00</v>
</c>
<c r="F1" s="1" t="d">
<v>2026-03-14T12:00:00</v>
</c>
<c r="G1" s="2" t="d">
<v>2026-01-02</v>
</c>
<c r="H1" s="2">
<f>TODAY()</f>
</c>
<c r="I1" s="2">
<f>NOW()</f>
</c>
<c r="J1" s="0" t="inlineStr">
<is>
<t xml:space="preserve">x</t>
</is>
</c>
<c r="K1" s="0">
<v>3.5</v>
</c>
<c r="L1" s="4">
<v>4.5</v>
</c>
</row>
</sheetData>
</worksheet>""",
    "xl/worksheets/sheet2.xml": """\
<?xml version='1.0' encoding='utf-8'?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<cols>
<col min="3" max="3" width="15.7143" style="2" />
<col min="4" max="4" width="15.7143" style="5" />
</cols>
<sheetData>
<row r="1">
<c r="A1" s="0">
<v>1.0</v>
</c>
<c r="C1">
<v>46095.0</v>
</c>
<c r="D1" t="d">
<v>2026-03-14</v>
</c>
</row>
<row r="2" s="6" customFormat="1">
<c r="A2">
<v>2.0</v>
</c>
<c r="B2" s="7" t="d">
<v>2026-03-14</v>
</c>
<c r="C2" s="7">
<v>4.0</v>
</c>
</row>
<row r="3">
<c r="A3" s="1">
<v>5.0</v>
</c>
<c r="B3" s="2">
<v>46095.0</v>
</c>
<c r="C3" t="d">
<v>2026-03-14</v>
</c>
<c r="D3">
<f>TODAY()</f>
</c>
</row>
<row r="4">
<c r="C4">
<f>A1</f>
</c>
</row>
</sheetData>
</worksheet>""",
}
REPORT = ["2 cells: result not evaluated; a date or time result takes no calendar display (approximated); first at Defaults!D3"]


def lines_of(data):
    return data.decode().replace("><", ">\n<").splitlines()


class PlainNumberTest(unittest.TestCase):
    def test_plain_number_matches_export_cell(self):
        for value in VALUES:
            for row, col in ((1, 1), (1048576, 16384)):
                for style in (0, 7):
                    with self.subTest(value=value, row=row, col=col, style=style):
                        cell = number(value, row, col)
                        self.assertEqual(plain_number(cell, style), element_text(cell, style))

    def test_other_cells_are_left_to_export_cell(self):
        base = number()
        others = {
            "boolean": {**base, "kind": "boolean", "value": True},
            "text": {**base, "kind": "text", "value": "1.5"},
            "date": {**base, "kind": "date", "value": Temporal("2026-01-02", "date"), "value_kind": "date"},
            "error": {**base, "kind": "error", "source": "#DIV/0!", "value": None},
            "formula": {**base, "kind": "formula", "source": "=1+1"},
            "unmaintained": {**base, "kind": "unmaintained", "source": "=A2"},
            "spilled": {**base, "kind": "spilled"},
            "blank": {**base, "kind": "blank", "value": None},
        }
        for name, cell in others.items():
            with self.subTest(name):
                self.assertIsNone(plain_number(cell, 0))
        self.assertIsNone(plain_number(base, None))

    def test_values_that_are_not_finite_floats_are_left_to_export_cell(self):
        for value in (True, 1, 2**53 + 1, float("inf"), float("-inf"), float("nan"), None, "1.5"):
            with self.subTest(value=value):
                self.assertIsNone(plain_number(number(value), 0))

    def test_temporal_value_kind_on_a_number_is_left_to_export_cell(self):
        for kind in ("date", "time", "datetime"):
            with self.subTest(kind):
                self.assertIsNone(plain_number(number(value_kind=kind), 0))

    def test_number_without_current_calculation_keeps_its_error(self):
        for extra in ({"calculation": "pending"}, {"calculation": None}):
            with self.subTest(extra):
                self.assertIsNone(plain_number(number(**extra), 0))
        stale = number()
        del stale["calculation"]
        self.assertIsNone(plain_number(stale, 0))
        with self.assertRaisesRegex(EngineError, "current, error-free"):
            parts([stale])

    def test_package_is_the_same_without_the_shortcut(self):
        fixed = {"format": "fixed2", "bold": True}
        cells = [
            number(0.1), number(-0.0, col=2, style=fixed), number(1e-300, col=3),
            number(2.0, col=4, hyperlink={"target_kind": "url", "target": "https://example.com/", "display": "2.0"}),
            number(3.0, col=5, comment={"author": "a", "text": "note", "replies": []}),
            number(float("inf"), col=6), number(7, col=7),
            {**number(col=8), "kind": "text", "value": "a & <b>"},
            {**number(col=9), "kind": "boolean", "value": False},
            {**number(col=10), "kind": "date", "value": Temporal("2026-01-02", "date"), "value_kind": "date"},
            {**number(col=11), "kind": "formula", "source": "=A1*2"},
            {**number(col=12), "kind": "error", "source": "#DIV/0!", "value": None},
            {**number(col=13), "kind": "blank", "value": None, "style": fixed},
            number(4.0, row=3, style=fixed), number(5.0, row=1048576, col=16384),
        ]
        written = plain_number
        used = []

        def counting(cell, style):
            text = written(cell, style)
            used.append(text is not None)
            return text

        with mock.patch.object(xlsx_stream, "plain_number", counting):
            fast = parts([dict(cell) for cell in cells])
        with mock.patch.object(xlsx_stream, "plain_number", lambda cell, style: None):
            slow = parts([dict(cell) for cell in cells])
        self.assertEqual(sum(used), 7)
        self.assertEqual(fast, slow)

    def test_sheets_and_report_are_what_the_writer_wrote_before_the_shortcuts(self):
        self.maxDiff = None
        written, report = package(defaults_book())
        for part, expected in SHEETS.items():
            with self.subTest(part):
                self.assertEqual(lines_of(written[part]), expected.splitlines())
        self.assertEqual(report, REPORT)

    def test_a_cell_that_shows_as_stored_is_one_the_temporal_style_leaves_alone(self):
        cell = number()
        self.assertTrue(shows_as_stored(cell))
        for fmt in (None, "general", "date_iso"):
            self.assertEqual(export_temporal_style(cell, effective_format=fmt), cell)
        others = [number(value_kind=kind) for kind in ("date", "time", "datetime", "number", None)]
        others += [number(Temporal("2026-01-02", "date")), number(1), number(None),
                   {**cell, "kind": "date"}, {**cell, "kind": "formula"}, {**cell, "kind": "text"}]
        for other in others:
            with self.subTest(other):
                self.assertFalse(shows_as_stored(other))

    def test_only_cells_that_need_them_take_the_temporal_and_style_steps(self):
        with mock.patch.object(xlsx_stream, "export_temporal_style", wraps=export_temporal_style) as temporal, \
                mock.patch.object(StyleTable, "index", autospec=True, side_effect=StyleTable.index) as index:
            parts([number(), number(2.0, col=2)])
        self.assertEqual(temporal.call_count, 0)
        self.assertEqual(index.call_count, 0)

    def test_the_empty_style_is_index_zero_after_other_styles(self):
        table = StyleTable()
        self.assertEqual(table.index({"bold": True}), 1)
        before = (list(table.styles), dict(table.mapping))
        self.assertEqual(table.index({}), 0)
        self.assertEqual((table.styles, table.mapping), before)


if __name__ == "__main__":
    unittest.main()
