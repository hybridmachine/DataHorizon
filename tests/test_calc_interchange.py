# SPDX-License-Identifier: GPL-3.0-only
"""Recalculation and rule behavior in LibreOffice-saved workbooks."""
import unittest

from datahorizon import validations
from datahorizon.engine import EngineError
from datahorizon.ods import OdsStyles, ods_to_native, ods_preview
from datahorizon.interchange import native_formula_to_xlsx, xlsx_formula_to_native
from ods_builder import content_xml, workbook_bytes
from test_attachments_interchange import _apply_preview_workbook, _op, _stage_and_apply, b64
from test_ods_stream import ListSink, cell, empty, row
import test_conditional_formats_interchange as conditional
import test_validations_interchange as transfer


class CalcTransfers(unittest.TestCase):
    setUp = transfer.ValidationInterchange.setUp
    book = transfer.ValidationInterchange.book

    def imports(self, stem, mode="mixed"):
        for fmt, (preview, _, _) in transfer.FORMATS.items():
            path = transfer.CORPUS / f"calc-{stem}.{fmt}"
            for streamed in (False, True):
                book = self.book()
                if streamed:
                    summary, _ = _stage_and_apply(book, path, fmt, self.tmp, mode=mode)
                else:
                    summary = preview(dict(scope="workbook", mode=mode, file_base64=b64(path.read_bytes())))
                    _apply_preview_workbook(book, summary)
                yield book, summary

    def test_conditional_rules_and_validation_survive_edits(self):
        for book, _ in self.imports("conditional-formatting"):
            conditional.ConditionalTransfers.verify(self, book)
            _op(book, "edit", sheet="Rules", cells=[dict(row=1, col=1, source="101")])
            cell = book.read("Rules", dict(r1=1, c1=1, r2=1, c2=1))["cells"][0]
            self.assertEqual(cell["effective_style"]["background"].lower(), "#ffc7ce")
        for book, _ in self.imports("data-validation"):
            choices = validations.list_choices(book, "Validation", 2, 1)["choices"]
            self.assertEqual([item["display"] for item in choices], ["Open", "Closed", "Pending"])
            for col, value in ((1, "Unknown"), (2, "101")):
                with self.assertRaises(EngineError) as caught:
                    _op(book, "edit", sheet="Validation", cells=[dict(row=10, col=col, source=value)])
                self.assertEqual(caught.exception.body["code"], "VALIDATION_FAILED")

    def test_rounding_is_live_after_mixed_import(self):
        for book, _ in self.imports("rounding"):
            _op(book, "edit", sheet="Rounding", cells=[dict(row=1, col=1, source="7.5"),
                                                       dict(row=2, col=1, source="-7.5")])
            cells = book.read("Rounding", dict(r1=8, c1=2, r2=14, c2=2))["cells"]
            self.assertEqual([c["value"] for c in cells], [8, 6, -6, -8, -6, -8, -6])
            self.assertTrue(all(c["kind"] == "formula" for c in cells))

    def test_matrix_children_recalculate_and_are_protected(self):
        for book, _ in self.imports("matrix"):
            _op(book, "edit", sheet="Arrays", cells=[dict(row=2, col=1, source="7")])
            with self.assertRaises(EngineError) as caught:
                _op(book, "edit", sheet="Arrays", cells=[dict(row=2, col=3, source="5")])
            self.assertEqual(caught.exception.body["code"], "FIXED_ARRAY_CONFLICT")
            cells = book.read("Arrays", dict(r1=1, c1=3, r2=3, c2=3))["cells"]
            self.assertEqual([c["value"] for c in cells], [2, 28, 30])

    def test_values_keep_saved_errors_including_the_unsupported_calc_function(self):
        for book, _ in self.imports("information", "values"):
            cells = book.read("Info", dict(r1=1, c1=1, r2=13, c2=2))["cells"]
            errors = {(c["row"], c["col"]): c["source"] for c in cells if c["kind"] == "error"}
            self.assertEqual(errors, {(3, 1): "#N/A", (13, 2): "#NAME?"})

    def test_error_shaped_text_result_remains_text_on_values_import(self):
        book = self.book()
        _op(book, "edit", cells=[dict(row=1, col=1, source='="#N/A"')])
        result = transfer.ods_export(book.read_workbook(), dict(mode="formulas", scope="workbook"))
        item, = ods_preview(dict(mode="values", file_base64=result["file_base64"]))["cells"]
        self.assertEqual((item["kind"], item["source"]), ("text", "#N/A"))

    def test_link_labels_preserve_only_actual_formula_caches(self):
        from base64 import b64decode
        from io import BytesIO
        from xml.etree import ElementTree as ET
        from zipfile import ZipFile
        from datahorizon.ods import O, T, X, UNTRANSLATED_FORMULA, q

        book = self.book()
        _op(book, "edit", cells=[
            dict(row=1, col=1, source='="Project site"'),
            dict(row=2, col=1, source='=IF(2^2=4,"Site","Other")'),
            dict(row=3, col=1, source="", kind="text"),
        ])
        for r in range(1, 4):
            _op(book, "hyperlink_set", sheet="Sheet1", row=r, col=1,
                target="https://example.com/", target_kind="url")
        for mode in ("values", "formulas"):
            result = transfer.ods_export(book.read_workbook(), dict(mode=mode, scope="workbook"))
            with ZipFile(BytesIO(b64decode(result["file_base64"]))) as archive:
                root = ET.fromstring(archive.read("content.xml"))
            cells = root.findall(".//" + q(T, "table-cell"))
            self.assertEqual([c.findtext(".//" + q(X, "a")) for c in cells], ["Project site", "Site", ""])
            self.assertEqual([c.get(q(O, "string-value")) for c in cells],
                             ["Project site" if mode == "formulas" else None, None, None])
            self.assertEqual([q(T, "formula") in c.attrib for c in cells], [mode == "formulas", False, False])
            self.assertCountEqual([e["category"] for e in result["report_entries"]],
                                  [UNTRANSLATED_FORMULA, "sheet.hyperlink"] if mode == "formulas" else [])
            if mode == "formulas":
                warning, = (e for e in result["report_entries"] if e["category"] == "sheet.hyperlink")
                self.assertEqual(warning["samples"], [{"sheet": "Sheet1", "cell": "A1"}])
                self.assertEqual(warning["count"], 1)
            restored = ods_preview(dict(mode="values", scope="workbook", file_base64=result["file_base64"]))
            sheet = restored["workbook_sheets"][0]
            self.assertEqual([(c["kind"], c["source"]) for c in sheet["cells"]],
                             [("text", "Project site"), ("text", "Site"), ("text", "")])
            self.assertEqual(len(sheet["attachments"]), 3)

    def test_link_labels_survive_both_ods_writers(self):
        from xml.etree import ElementTree as ET
        from zipfile import ZipFile
        from datahorizon.ods import O, X, q

        book = self.book()
        labels = ["Project site", " leading", "two  spaces", "a\tb", "a\nb", "end "]
        _op(book, "edit", cells=[dict(row=i, col=1, kind="text", source=s) for i,s in enumerate(labels, 1)])
        for i in range(1, len(labels) + 1):
            _op(book, "hyperlink_set", sheet="Sheet1", row=i, col=1,
                target="https://example.com/", target_kind="url")
        for streamed in (False, True):
            if streamed:
                from datahorizon import ods_stream
                from datahorizon.conversion_report import ConversionReport
                report = ConversionReport()
                path = self.tmp / "labels.ods"
                with book.stream_workbook() as source:
                    ods_stream.write_workbook(path, source, report, lambda *_: None)
                entries, payload = report.entries(), b64(path.read_bytes())
            else:
                from base64 import b64decode
                result = transfer.ods_export(book.read_workbook(), dict(mode="formulas", scope="workbook"))
                entries, payload = result["report_entries"], result["file_base64"]
                path = self.tmp / "bounded.ods"
                path.write_bytes(b64decode(payload))
            self.assertEqual([(e["category"], e["count"]) for e in entries], [("sheet.hyperlink", 5)])
            with ZipFile(path) as archive:
                first = ET.fromstring(archive.read("content.xml")).find(".//{*}table-cell")
                self.assertNotIn(q(O, "string-value"), first.attrib)
                self.assertEqual(first.findtext(".//" + q(X, "a")), labels[0])
            restored = ods_preview(dict(mode="mixed", scope="workbook", file_base64=payload))["workbook_sheets"][0]
            self.assertEqual([c["source"] for c in restored["cells"]], labels)
            self.assertEqual([a["payload"]["target"] for a in restored["attachments"]],
                             ["https://example.com/"] * len(labels))

    def test_padded_rows_fit_bounded_and_staged_import_and_dates_update(self):
        for book, summary in self.imports("math-dates"):
            self.assertEqual(summary["stored_cells"], 16)
            _op(book, "edit", sheet="Math", cells=[dict(row=4, col=1, source="2023")])
            cells = book.read("Math", dict(r1=7, c1=2, r2=8, c2=2))["cells"]
            self.assertEqual([c["value"] for c in cells], ["2023-02-28"] * 2)
        single = ods_preview(dict(mode="mixed", file_base64=b64((transfer.CORPUS/"calc-math-dates.ods").read_bytes())))
        self.assertEqual(len(single["cells"]), 16)
        entry, = single["report_entries"]
        self.assertEqual((entry["severity"], entry["count"]), ("approximated", 180202))


class CalcSyntax(unittest.TestCase):
    def test_ods_uses_live_registry_and_legacy_calendar_names(self):
        from unittest.mock import patch
        from datahorizon.formulas.registry import ODS_TO_NATIVE
        with patch.dict(ODS_TO_NATIVE, {"ORG.EXAMPLE.MAGNITUDE": "ABS"}):
            self.assertEqual(ods_to_native("of:=ORG.EXAMPLE.MAGNITUDE(-1)"), "=ABS(-1)")
        for name in ("WORKDAY.INTL", "NETWORKDAYS.INTL"):
            source = f"of:=_xlfn.{name.lower()}([.A1];[.A2];1)"
            self.assertEqual(ods_to_native(source), f"={name}(A1,A2,1)")

    def test_legacy_xlsx_prefix_is_accepted_but_not_added_back(self):
        for name in ("ISO.CEILING", "NETWORKDAYS.INTL", "WORKDAY.INTL"):
            native = "=" + name + "(A1,2)"
            self.assertEqual(xlsx_formula_to_native("=_xlfn." + name.lower() + "(A1,2)"), native)
            self.assertEqual(native_formula_to_xlsx(native), native)
            self.assertEqual(native_formula_to_xlsx("=@" + native[1:]), "=_xlfn.SINGLE(" + native[1:] + ")")

    def test_aliases_do_not_rewrite_literals_or_other_extension_calls(self):
        source = 'of:=IF([.A1];"_xlfn.isomitted()";_xlfn.other(COM.MICROSOFT.FLOOR(2;1)))'
        self.assertEqual(ods_to_native(source, strict=False),
                         '=IF(A1,"_xlfn.isomitted()",_xlfn.other(FLOOR(2,1)))')

    def test_ambiguous_style_display_names_do_not_select_an_arbitrary_rule(self):
        from xml.etree import ElementTree as ET
        styles = ''.join(f'<style:style style:name="{s}" style:family="table-cell" style:display-name="A B"/>'
                         for s in ("A_20_B", "Second"))
        table = OdsStyles([ET.fromstring(content_xml({}, styles=styles))])
        self.assertIsNone(table.conditional_style_name("A B"))
        self.assertEqual(table.conditional_style_name("Second"), "Second")

    def test_calc_text_cache_is_distinct_from_a_marked_error(self):
        values = row(cell("#N/A", "string", formula='of:="#N/A"', extra=' calcext:value-type="string"'),
                     cell("", "string", formula="of:=NA()", extra=' calcext:value-type="error"',
                          text="<text:p><text:span>#N/A</text:span></text:p>"),
                     cell("", "string", text="<text:p>unused</text:p>"))
        result = ods_preview(dict(mode="values", file_base64=b64(workbook_bytes({"Data": values}))))
        self.assertEqual([(c["kind"], c["source"]) for c in result["cells"]],
                         [("text", "#N/A"), ("error", "#N/A"), ("text", "")])

    def test_padding_does_not_expand_a_million_cells_or_hide_explicit_formats(self):
        from tempfile import TemporaryFile
        from datahorizon import ods_stream
        font = '<style:text-properties fo:font-size="11pt"/>'
        style = '<style:style style:name="Default" style:family="table-cell">{}</style:style>'
        rows = row(empty(2, "Default"), cell(42), empty(16381, "Default"), repeat=100)
        data = workbook_bytes({"Pad": rows}, styles=style.format(font))
        sink = ListSink()
        with TemporaryFile() as source:
            source.write(data)
            source.seek(0)
            report = ods_stream.read_workbook(source, dict(mode="mixed"), sink, lambda *_: None)
        self.assertEqual(len(sink.sheets[0][1]), 300)
        self.assertEqual(report.entries()[0]["count"], 1638100)
        self.assertEqual(sink.sheets[0][1][0]["style"]["font_size"], 11)
        self.assertEqual(sink.sheets[0][1][-1]["source"], "42")
        for props, expected in ((font, 1), ('<style:table-cell-properties fo:background-color="#ff0000"/>', 3)):
            data = workbook_bytes({"Pad": row(empty(16381), cell(1, style="Default"), empty(2, "Default"))},
                                  styles=style.format(props))
            result = ods_preview(dict(mode="mixed", file_base64=b64(data)))
            self.assertEqual(len(result["cells"]), expected)
            self.assertEqual(result["cells"][0]["col"], 16382)
