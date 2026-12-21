# SPDX-License-Identifier: GPL-3.0-only
"""Comprehensive round-trip, streaming, selection-scope, security, and XML verification tests for PR 5C cell attachments."""
import base64
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile

from datahorizon import attachments as att_mod, ods_stream, xlsx_stream
from datahorizon.conversion_report import ConversionReport
from datahorizon.engine import EngineError, STAGE_PATH, Workbook
from datahorizon.import_stage import ImportStage, VERSION as STAGE_VERSION, open_readonly
from datahorizon.interchange import P, R, S, xlsx_export, xlsx_preview
from datahorizon.ods import F, O, T, X, Y, ods_export, ods_preview, q
from datahorizon.ods_attachments import DC, location_to_ods_anchor, ods_anchor_to_location
from datahorizon.ods_features import XLINK
from datahorizon.xlsx_attachments import (
    COMMENTS_CONTENT_TYPE,
    PERSON_CONTENT_TYPE,
    PERSON_REL_TYPE,
    THREADED_COMMENTS_CONTENT_TYPE,
    THREADED_NS,
    THREADED_REL_TYPE,
    VML_CONTENT_TYPE,
)
import ods_builder
from xlsx_builder import workbook_bytes


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _op(wb: Workbook, action: str, **kwargs):
    return wb.mutate({
        "action": action,
        "operation_id": str(uuid.uuid4()),
        "expected_state": wb.state(),
        **kwargs,
    })


def _apply_preview_workbook(wb: Workbook, preview: dict, target: str = "replace_empty"):
    req = {
        "action": "workbook_import",
        "operation_id": str(uuid.uuid4()),
        "expected_state": wb.state(),
        "target": target,
        "sheets": preview["workbook_sheets"],
    }
    if preview.get("workbook_charts"):
        req["charts"] = preview["workbook_charts"]
    if preview.get("workbook_names"):
        req["defined_names"] = preview["workbook_names"]
    return wb.mutate(req)


def _apply_preview_selection(wb: Workbook, preview: dict, sheet: str = "Sheet1"):
    req = {
        "action": "edit",
        "sheet": sheet,
        "operation_id": str(uuid.uuid4()),
        "expected_state": wb.state(),
        "cells": preview["cells"],
    }
    if preview.get("charts"):
        req["charts"] = preview["charts"]
    if preview.get("attachments"):
        req["attachments"] = preview["attachments"]
    return wb.mutate(req)


def _stage_and_apply(wb: Workbook, src_path: Path, fmt: str, tmp_dir: Path, *, mode: str = "formulas", target: str = "replace_empty"):
    stage_path = tmp_dir / f"stage-{uuid.uuid4().hex}.stage"
    stage_path.touch(mode=0o600)
    with ImportStage(stage_path) as stage:
        reader = xlsx_stream.read_workbook if fmt == "xlsx" else ods_stream.read_workbook
        report = reader(src_path, {"mode": mode}, stage, lambda *_: None)
        summary = stage.finish(report, {"format": fmt, "mode": mode, "source": {"kind": "upload", "upload_id": "u1"}})
    receipt = wb.mutate({
        "action": "workbook_import",
        "operation_id": str(uuid.uuid4()),
        "expected_state": wb.state(),
        "target": target,
        "stage_id": summary["stage_id"],
        "stage_digest": summary["stage_digest"],
        STAGE_PATH: str(stage_path),
    })
    return summary, receipt


def _list_atts(wb: Workbook, sheet: str):
    page = att_mod.list_attachments(wb, {"expected_state": wb.state(), "sheet": sheet, "limit": 500})
    return {(item["row"], item["col"], item["kind"]): item["payload"] for item in page["items"]}


class AnchorTranslationTests(unittest.TestCase):
    def test_ods_anchor_and_location_roundtrip(self):
        cases = [
            ("#Sheet2.A1", "Sheet2!A1", "#Sheet2.A1"),
            ("#$Sheet2.$B$3", "Sheet2!$B$3", "#Sheet2.$B$3"),
            ("#$'My Sheet'.A1:B2", "'My Sheet'!A1:B2", "#'My Sheet'.A1:B2"),
            ("#$'My Sheet'.A1:$'My Sheet'.C5", "'My Sheet'!A1:C5", "#'My Sheet'.A1:C5"),
            ("#Sheet2.A1:.D4", "Sheet2!A1:D4", "#Sheet2!A1:D4" if False else "#Sheet2.A1:D4"),
            ("#MyDefinedName", "MyDefinedName", "#MyDefinedName"),
        ]
        for raw, expected_loc, expected_anchor in cases:
            with self.subTest(raw=raw):
                loc = ods_anchor_to_location(raw)
                self.assertEqual(loc, expected_loc)
                self.assertEqual(location_to_ods_anchor(loc), expected_anchor)
                self.assertEqual(ods_anchor_to_location(expected_anchor), expected_loc)


class ImportStageV6Tests(unittest.TestCase):
    def test_stage_v6_attachments_strings_runs_and_digest_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stage-v6.stage"
            path.touch(mode=0o600)
            stage = ImportStage(path)
            try:
                stage.sheet("Sheet1")
                runs = {"runs": [{"start": 0, "end": 4, "style": {"bold": True}}]}
                stage.put_string(0, "Bold text", runs=runs)
                stage.put_string(1, "Plain")
                self.assertEqual(stage.strings.get(0), "Bold text")
                self.assertEqual(json.loads(stage.strings.get_runs(0)), runs)
                self.assertIsNone(stage.strings.get_runs(1))
                stage.cells([{"row": 1, "col": 1, "source": "Bold text", "kind": "text", "style": {}}])
                stage.put_attachment(0, 1, 1, "rich_text", runs)
                stage.put_attachment(0, 2, 2, "hyperlink", {"target": "https://example.com/", "target_kind": "url"})
                self.assertTrue(stage.has_v14_features())
                summary = stage.finish(ConversionReport(), {})
            finally:
                stage.close()

            self.assertEqual(STAGE_VERSION, 9)
            with open_readonly(path) as reader:
                self.assertTrue(reader.has_v14_features())
                self.assertEqual(reader.digest(), summary["stage_digest"])
                rows = [r for batch in reader.iter_attachments(0, batch=1) for r in batch]
                self.assertEqual(len(rows), 2)
                self.assertEqual([(r[0], r[1], r[2]) for r in rows], [(1, 1, "rich_text"), (2, 2, "hyperlink")])

            # Tampering with a staged attachment changes the recomputed digest and blocks apply with STALE_PLAN.
            with closing(sqlite3.connect(path)) as db:
                db.execute(
                    "UPDATE attachments SET payload=? WHERE sheet=0 AND row=2 AND col=2 AND kind='hyperlink'",
                    (json.dumps({"target": "https://evil.example/", "target_kind": "url"}),),
                )
                db.commit()
            with open_readonly(path) as reader:
                self.assertNotEqual(reader.digest(), summary["stage_digest"])

            wb = Workbook(Path(tmp) / "tamper.dhwb", create=True)
            try:
                with self.assertRaises(EngineError) as err:
                    wb.mutate({
                        "action": "workbook_import",
                        "operation_id": "op-tamper",
                        "expected_state": wb.state(),
                        "stage_id": summary["stage_id"],
                        "stage_digest": summary["stage_digest"],
                        STAGE_PATH: str(path),
                    })
                self.assertEqual(err.exception.body["code"], "STALE_PLAN")
            finally:
                wb.close()


class XlsxAttachmentsInterchangeTests(unittest.TestCase):
    def _build_rich_xlsx(self) -> bytes:
        theme_xml = (
            '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Custom">'
            '<a:themeElements><a:clrScheme name="Custom">'
            '<a:dk1><a:srgbClr val="000000"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
            '<a:dk2><a:srgbClr val="112233"/></a:dk2><a:lt2><a:srgbClr val="EEEEEE"/></a:lt2>'
            '<a:accent1><a:srgbClr val="2266AA"/></a:accent1>'
            '</a:clrScheme></a:themeElements></a:theme>'
        )
        styles_xml = (
            f'<styleSheet xmlns="{S}">'
            '<fonts count="1"><font/></fonts>'
            '<fills count="1"><fill/></fills>'
            '<borders count="1"><border/></borders>'
            '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellXfs>'
            '<colors><indexedColors>'
            '<rgbColor rgb="FF000000"/><rgbColor rgb="FFFFFFFF"/><rgbColor rgb="FFCC3300"/>'
            '</indexedColors></colors></styleSheet>'
        )
        sst_xml = (
            f'<sst xmlns="{S}" count="2" uniqueCount="2">'
            '<si>'
            '<r><rPr><b/><i/><strike/><u val="double"/><vertAlign val="superscript"/>'
            '<rFont val="Georgia"/><sz val="12.5"/><color theme="4" tint="0.25"/></rPr><t>Hello</t></r>'
            '<r><t xml:space="preserve"> </t></r>'
            '<r><rPr><u val="singleAccounting"/><color indexed="2"/></rPr><t>Wor</t></r>'
            '<r><rPr><u val="singleAccounting"/><color indexed="2"/></rPr><t>ld</t></r>'
            '<rPh sb="0" eb="5"><t>RUBY</t></rPh>'
            '</si>'
            '<si><t>Link cell</t></si>'
            '</sst>'
        )
        sheet1_rows = (
            '<row r="1">'
            '<c r="A1" t="s"><v>0</v></c>'
            '<c r="B1" t="inlineStr"><is>'
            '<r><rPr><b/><color rgb="FF1E40AF"/><vertAlign val="subscript"/></rPr><t>Inline</t></r>'
            '<r><t xml:space="preserve"> plain</t></r>'
            '</is></c>'
            '<c r="C1" t="s"><v>1</v></c>'
            '</row>'
            '<row r="2">'
            '<c r="A2" t="inlineStr"><is><t>Multi1</t></is></c>'
            '<c r="C2" t="inlineStr"><is><t>Mail</t></is></c>'
            '<c r="D2" t="inlineStr"><is><t>Loc</t></is></c>'
            '<c r="E2" t="inlineStr"><is><t>File</t></is></c>'
            '<c r="F2" t="inlineStr"><is><t>Unsafe</t></is></c>'
            '</row>'
        )
        sheet1_after = (
            '<hyperlinks>'
            '<hyperlink ref="C1" r:id="rIdHl1" display="Example Site" tooltip="Open docs"/>'
            '<hyperlink ref="A2:B3" r:id="rIdHl1"/>'
            '<hyperlink ref="C2" r:id="rIdHl2" tooltip="Email us"/>'
            '<hyperlink ref="D2" location="\'Summary Sheet\'!B2:C4" tooltip="Jump"/>'
            '<hyperlink ref="E2" r:id="rIdHl3"/>'
            '<hyperlink ref="F2" r:id="rIdHlBad"/>'
            '<hyperlink ref="G5" location="Summary"/>'
            '</hyperlinks>'
            '<legacyDrawing r:id="rIdVml"/>'
        )
        sheet1_rels = (
            f'<Relationships xmlns="{P}">'
            f'<Relationship Id="rIdHl1" Type="{R}/hyperlink" Target="https://example.com/docs" TargetMode="External"/>'
            f'<Relationship Id="rIdHl2" Type="{R}/hyperlink" Target="mailto:team@example.com?subject=Hi" TargetMode="External"/>'
            f'<Relationship Id="rIdHl3" Type="{R}/hyperlink" Target="\\\\fileserver\\share\\q4.pdf" TargetMode="External"/>'
            f'<Relationship Id="rIdHlBad" Type="{R}/hyperlink" Target="javascript:alert(1)" TargetMode="External"/>'
            f'<Relationship Id="rIdVml" Type="{R}/vmlDrawing" Target="../drawings/vmlDrawing1.vml"/>'
            f'<Relationship Id="rIdCm" Type="{R}/comments" Target="../comments1.xml"/>'
            f'<Relationship Id="rIdTc" Type="{THREADED_REL_TYPE}" Target="../threadedComments/threadedComment1.xml"/>'
            '</Relationships>'
        )
        persons_xml = (
            f'<personList xmlns="{THREADED_NS}">'
            '<person displayName="Alice" id="{11111111-1111-4111-8111-111111111111}" userId="alice" providerId="None"/>'
            '<person displayName="Bob" id="{22222222-2222-4222-8222-222222222222}" userId="bob" providerId="None"/>'
            '</personList>'
        )
        threaded_xml = (
            f'<ThreadedComments xmlns="{THREADED_NS}">'
            '<threadedComment ref="A1" dT="2026-12-09T10:00:00Z" '
            'personId="{11111111-1111-4111-8111-111111111111}" '
            'id="{AAAAAAAA-1111-4111-8111-111111111111}" done="1">'
            '<text>Initial review</text></threadedComment>'
            '<threadedComment ref="A1" dT="2026-12-09T11:30:00.00" '
            'personId="{22222222-2222-4222-8222-222222222222}" '
            'id="{BBBBBBBB-2222-4222-8222-222222222222}" '
            'parentId="{AAAAAAAA-1111-4111-8111-111111111111}">'
            '<text>Fixed and verified</text></threadedComment>'
            '</ThreadedComments>'
        )
        comments_xml = (
            f'<comments xmlns="{S}">'
            '<authors><author>tc={AAAAAAAA}</author><author>Carol</author></authors>'
            '<commentList>'
            '<comment ref="A1" authorId="0"><text><t>[Threaded comment]\n\nFallback text</t></text></comment>'
            '<comment ref="B1" authorId="1"><text><r><rPr><b/></rPr><t>Bold note</t></r><r><t> text</t></r></text></comment>'
            '<comment ref="H6" authorId="1"><text><r><t>Blank cell note</t></r></text></comment>'
            '</commentList></comments>'
        )
        wb_rels = [
            f'<Relationship Id="rIdTheme" Type="{R}/theme" Target="theme/theme1.xml"/>',
            f'<Relationship Id="rIdSst" Type="{R}/sharedStrings" Target="sharedStrings.xml"/>',
            f'<Relationship Id="rIdPersons" Type="{PERSON_REL_TYPE}" Target="persons/person.xml"/>',
        ]
        extra = {
            "xl/theme/theme1.xml": theme_xml,
            "xl/sharedStrings.xml": sst_xml,
            "xl/persons/person.xml": persons_xml,
            "xl/worksheets/_rels/sheet1.xml.rels": sheet1_rels,
            "xl/comments1.xml": comments_xml,
            "xl/threadedComments/threadedComment1.xml": threaded_xml,
            "xl/drawings/vmlDrawing1.vml": "<xml/>",
        }
        return workbook_bytes(
            {"Data": sheet1_rows, "Summary Sheet": '<row r="2"><c r="B2"><v>42</v></c></row>'},
            styles_xml=styles_xml,
            sheet_after={"Data": sheet1_after},
            workbook_after_sheets='<definedNames><definedName name="Summary">\'Summary Sheet\'!$B$2</definedName></definedNames>',
            workbook_rels=wb_rels,
            extra_parts=extra,
        )

    def _assert_imported_data(self, wb: Workbook):
        self.assertEqual(wb.info()["format_version"], 14)
        by_key = _list_atts(wb, "Data")

        # A1: rich_text from <si> with theme+tint & indexed color & coalesced runs, NO phonetic text!
        a1 = wb.read("Data", {"r1": 1, "c1": 1, "r2": 1, "c2": 1})["cells"][0]
        self.assertEqual(a1["value"], "Hello World")  # <rPh> RUBY excluded!
        a1_rt = by_key[(1, 1, "rich_text")]["runs"]
        self.assertEqual(len(a1_rt), 2)
        self.assertEqual((a1_rt[0]["start"], a1_rt[0]["end"]), (0, 5))
        self.assertEqual(a1_rt[0]["style"]["bold"], True)
        self.assertEqual(a1_rt[0]["style"]["italic"], True)
        self.assertEqual(a1_rt[0]["style"]["strike"], True)
        self.assertEqual(a1_rt[0]["style"]["underline"], "double")
        self.assertEqual(a1_rt[0]["style"]["vert_align"], "superscript")
        self.assertEqual(a1_rt[0]["style"]["font_family"], "Georgia")
        self.assertEqual(a1_rt[0]["style"]["font_size"], 12.5)
        from datahorizon.xlsx_colors import apply_tint
        self.assertEqual(a1_rt[0]["style"]["text_color"], apply_tint("#2266AA", 0.25).lower())
        self.assertEqual((a1_rt[1]["start"], a1_rt[1]["end"]), (6, 11))
        self.assertEqual(a1_rt[1]["style"], {"underline": "single", "text_color": "#cc3300"})

        # B1: inline rich text
        b1_rt = by_key[(1, 2, "rich_text")]["runs"]
        self.assertEqual(b1_rt, [{"start": 0, "end": 6, "style": {"bold": True, "text_color": "#1e40af", "vert_align": "subscript"}}])

        # A1: threaded comment deduplicated (2 entries, NOT 3; resolved=True, authors from person.xml)
        a1_cm = by_key[(1, 1, "comment")]
        self.assertTrue(a1_cm["resolved"])
        self.assertEqual(len(a1_cm["entries"]), 2)
        self.assertEqual(a1_cm["entries"][0]["author"], "Alice")
        self.assertEqual(a1_cm["entries"][0]["created_at"], "2026-12-09T10:00:00Z")
        self.assertEqual(a1_cm["entries"][0]["text"], "Initial review")
        self.assertEqual(a1_cm["entries"][1]["author"], "Bob")
        self.assertEqual(a1_cm["entries"][1]["created_at"], "2026-12-09T11:30:00Z")
        self.assertEqual(a1_cm["entries"][1]["text"], "Fixed and verified")

        # B1: legacy comment with flattened rich text
        b1_cm = by_key[(1, 2, "comment")]
        self.assertFalse(b1_cm["resolved"])
        self.assertEqual(len(b1_cm["entries"]), 1)
        self.assertEqual(b1_cm["entries"][0]["author"], "Carol")
        self.assertIsNone(b1_cm["entries"][0]["created_at"])
        self.assertEqual(b1_cm["entries"][0]["text"], "Bold note text")

        # H6 (row 6, col 8): blank cell carrying legacy comment!
        h6_cm = by_key[(6, 8, "comment")]
        self.assertEqual(h6_cm["entries"][0]["text"], "Blank cell note")
        h6_cells = wb.read("Data", {"r1": 6, "c1": 8, "r2": 6, "c2": 8})["cells"]
        self.assertEqual(len(h6_cells), 1)
        self.assertEqual(h6_cells[0]["kind"], "blank")
        self.assertIn("comment", h6_cells[0])

        # Hyperlinks: url, multi-cell expansion A2:B3, mailto, internal location, UNC file, blank cell G5, unsafe F2 omitted
        self.assertEqual(by_key[(1, 3, "hyperlink")], {
            "target": "https://example.com/docs", "target_kind": "url",
            "display": "Example Site", "tooltip": "Open docs",
        })
        for r in (2, 3):
            for c in (1, 2):
                self.assertEqual(by_key[(r, c, "hyperlink")]["target"], "https://example.com/docs")
        self.assertEqual(by_key[(2, 3, "hyperlink")], {
            "target": "mailto:team@example.com?subject=Hi", "target_kind": "mailto", "tooltip": "Email us",
        })
        self.assertEqual(by_key[(2, 4, "hyperlink")], {
            "target": "'Summary Sheet'!B2:C4", "target_kind": "location", "tooltip": "Jump",
        })
        self.assertEqual(by_key[(2, 5, "hyperlink")], {
            "target": "\\\\fileserver\\share\\q4.pdf", "target_kind": "file",
        })
        self.assertNotIn((2, 6, "hyperlink"), by_key)
        self.assertEqual(by_key[(5, 7, "hyperlink")], {"target": "Summary", "target_kind": "location"})

    def _verify_exported_xlsx_xml(self, data: bytes, *, expect_chart_and_table: bool):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            self.assertIn("xl/comments1.xml", names)
            self.assertIn("xl/drawings/vmlDrawing1.vml", names)
            self.assertIn("xl/threadedComments/threadedComment1.xml", names)
            self.assertIn("xl/persons/person.xml", names)

            ct = ET.fromstring(zf.read("[Content_Types].xml"))
            defaults = {el.get("Extension"): el.get("ContentType") for el in ct if el.tag.endswith("Default")}
            overrides = {el.get("PartName"): el.get("ContentType") for el in ct if el.tag.endswith("Override")}
            self.assertEqual(defaults.get("vml"), VML_CONTENT_TYPE)
            self.assertEqual(overrides.get("/xl/comments1.xml"), COMMENTS_CONTENT_TYPE)
            self.assertEqual(overrides.get("/xl/threadedComments/threadedComment1.xml"), THREADED_COMMENTS_CONTENT_TYPE)
            self.assertEqual(overrides.get("/xl/persons/person.xml"), PERSON_CONTENT_TYPE)

            wb_rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            self.assertTrue(any(el.get("Type") == PERSON_REL_TYPE and el.get("Target") == "persons/person.xml" for el in wb_rels))

            s1_rels = ET.fromstring(zf.read("xl/worksheets/_rels/sheet1.xml.rels"))
            rids = [el.get("Id") for el in s1_rels]
            self.assertEqual(len(rids), len(set(rids)), f"Duplicate rIds in sheet1.xml.rels: {rids}")
            rel_types = {el.get("Type").rsplit("/", 1)[-1] for el in s1_rels}
            for expected_kind in ("hyperlink", "comments", "vmlDrawing", "threadedComment"):
                self.assertIn(expected_kind, rel_types)
            if expect_chart_and_table:
                self.assertIn("drawing", rel_types)
                self.assertIn("table", rel_types)

            s1 = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            child_names = [el.tag.rsplit("}", 1)[-1] for el in s1]
            self.assertIn("hyperlinks", child_names)
            self.assertIn("legacyDrawing", child_names)
            self.assertLess(child_names.index("sheetData"), child_names.index("hyperlinks"))
            self.assertLess(child_names.index("hyperlinks"), child_names.index("legacyDrawing"))
            if expect_chart_and_table:
                self.assertLess(child_names.index("hyperlinks"), child_names.index("drawing"))
                self.assertLess(child_names.index("drawing"), child_names.index("legacyDrawing"))
                self.assertLess(child_names.index("legacyDrawing"), child_names.index("tableParts"))

            vml = ET.fromstring(zf.read("xl/drawings/vmlDrawing1.vml"))
            self.assertTrue(any(el.tag.endswith("ClientData") and el.get("ObjectType") == "Note" for el in vml.iter()))

            tc = ET.fromstring(zf.read("xl/threadedComments/threadedComment1.xml"))
            self.assertEqual([el.get("ref") for el in tc], ["A1", "A1"])
            self.assertEqual(tc[0].get("done"), "1")
            self.assertEqual(tc[1].get("parentId"), tc[0].get("id"))
            legacy = ET.fromstring(zf.read("xl/comments1.xml"))
            authors = [el.text for el in legacy.find("{*}authors")]
            by_ref = {note.get("ref"): authors[int(note.get("authorId"))]
                      for note in legacy.find("{*}commentList")}
            self.assertEqual(by_ref["A1"], "tc=" + tc[0].get("id"))
            self.assertEqual(by_ref["B1"], "Carol")

    def test_legacy_fallback_without_thread_part_does_not_import_link_as_author(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            with closing(Workbook(tmp / "threads.dhwb", create=True)) as wb:
                _op(wb, "comment_add", sheet="Sheet1", row=1, col=1, text="Check quantity.", author="Fixture")
                _op(wb, "comment_add", sheet="Sheet1", row=1, col=1, text="Confirmed.", author="Responder", reply=True)
                exported = base64.b64decode(xlsx_export(wb.read_workbook(), {"mode": "formulas", "scope": "workbook"})["file_base64"])
            # A reader that drops the threaded part keeps only Excel's fallback note.
            stripped = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(exported)) as src, zipfile.ZipFile(stripped, "w") as dst:
                self.assertTrue(any(name.startswith("xl/threadedComments/") for name in src.namelist()))
                for name in src.namelist():
                    if not name.startswith("xl/threadedComments/"):
                        dst.writestr(name, src.read(name))
            preview = xlsx_preview({"file_base64": b64(stripped.getvalue()), "scope": "workbook"})
            with closing(Workbook(tmp / "reimported.dhwb", create=True)) as wb2:
                _apply_preview_workbook(wb2, preview)
                notes = [payload for (row, col, kind), payload in _list_atts(wb2, "Sheet1").items()
                         if (row, col, kind) == (1, 1, "comment")]
            self.assertEqual(len(notes), 1)
            self.assertEqual([entry["author"] for entry in notes[0]["entries"]], [""])
            self.assertIn("Comment: (Fixture) Check quantity.", notes[0]["entries"][0]["text"])

    def test_xlsx_bounded_and_streaming_roundtrip_and_xml_verification(self):
        raw = self._build_rich_xlsx()
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            src_path = tmp / "rich.xlsx"
            src_path.write_bytes(raw)

            # 1. Bounded workbook import + report verification
            bounded_preview = xlsx_preview({"file_base64": b64(raw), "scope": "workbook"})
            entries = bounded_preview["report_entries"]
            cats = {(e["category"], e["severity"], e["detail"]) for e in entries}
            self.assertIn(("workbook.feature", "omitted", "phonetic"), cats)
            self.assertIn(("sheet.comment", "approximated", "rich_text_in_comments"), cats)
            self.assertTrue(any(e["category"] == "sheet.hyperlink" and e["severity"] == "omitted" for e in entries))
            self.assertTrue(any(e["category"] == "style.font" and e["severity"] == "approximated" for e in entries))
            for feat in ("hyperlinks", "comments", "rich_text"):
                self.assertFalse(any(e["category"].endswith(".feature") and e["detail"] == feat for e in entries), entries)

            wb = Workbook(tmp / "bounded.dhwb", create=True)
            try:
                _apply_preview_workbook(wb, bounded_preview)
                self._assert_imported_data(wb)

                # Add a sheet table and chart on Data to prove non-colliding rIds across charts + tables + hyperlinks + comments!
                _op(wb, "sheet_table_save", sheet="Data", name="MiniTbl", r1=10, c1=1, r2=11, c2=2,
                    columns=[{"name": "K"}, {"name": "V"}])
                _op(wb, "chart_create", sheet="Data", name="C1", anchor={"row": 12, "col": 1},
                    offset={"x": 0, "y": 0}, size={"width": 300, "height": 200},
                    spec={"spec_version": 1, "type": "bar", "series": [{"name": {"text": "S1"}, "values": {"source": {"kind": "range", "sheet": "Summary Sheet", "ref": "B2:B2"}}}]})

                snapshot = wb.read_workbook()
                exported = xlsx_export(snapshot, {"mode": "formulas", "scope": "workbook"})
                exp_bytes = base64.b64decode(exported["file_base64"])
                self._verify_exported_xlsx_xml(exp_bytes, expect_chart_and_table=True)

                re_preview = xlsx_preview({"file_base64": exported["file_base64"], "scope": "workbook"})
                self.assertEqual(re_preview["report_entries"], [])
                wb2 = Workbook(tmp / "reimported.dhwb", create=True)
                try:
                    _apply_preview_workbook(wb2, re_preview)
                    self._assert_imported_data(wb2)
                finally:
                    wb2.close()
            finally:
                wb.close()

            # 2. Streaming workbook import -> streaming export -> streaming re-import!
            swb = Workbook(tmp / "streamed.dhwb", create=True)
            try:
                summary, _ = _stage_and_apply(swb, src_path, "xlsx", tmp)
                s_entries = summary["report_entries"]
                self.assertTrue(any(e["category"] == "workbook.feature" and e["detail"] == "phonetic" for e in s_entries))
                self.assertTrue(any(e["category"] == "sheet.comment" and e["detail"] == "rich_text_in_comments" for e in s_entries))
                self.assertTrue(any(e["category"] == "sheet.hyperlink" and e["severity"] == "omitted" for e in s_entries))
                self._assert_imported_data(swb)

                out_xlsx = tmp / "stream-export.xlsx"
                rep = ConversionReport()
                with swb.stream_workbook() as stream:
                    xlsx_stream.write_workbook(out_xlsx, stream, rep, lambda *_: None)
                self.assertEqual(rep.entries(), [])
                self._verify_exported_xlsx_xml(out_xlsx.read_bytes(), expect_chart_and_table=False)

                swb2 = Workbook(tmp / "stream-reimported.dhwb", create=True)
                try:
                    re_sum, _ = _stage_and_apply(swb2, out_xlsx, "xlsx", tmp)
                    self.assertEqual(re_sum["report_entries"], [])
                    self._assert_imported_data(swb2)
                finally:
                    swb2.close()
            finally:
                swb.close()

    def test_xlsx_selection_scope_offset_undo_hook_rollback_and_clipped_export(self):
        raw = self._build_rich_xlsx()
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            sel_preview = xlsx_preview({"file_base64": b64(raw), "scope": "selection", "sheet_index": 1, "row": 5, "col": 4})
            self.assertTrue(sel_preview["can_import"])
            self.assertTrue(sel_preview.get("attachments"))

            wb = Workbook(tmp / "sel.dhwb", create=True)
            try:
                _apply_preview_selection(wb, sel_preview, "Sheet1")
                atts = _list_atts(wb, "Sheet1")
                # Original A1 (1,1) -> shifted D5 (5,4)
                self.assertIn((5, 4, "rich_text"), atts)
                self.assertEqual(atts[(5, 4, "comment")]["entries"][0]["author"], "Alice")
                # Original C1 (1,3) -> shifted F5 (5,6)
                self.assertEqual(atts[(5, 6, "hyperlink")]["target"], "https://example.com/docs")
                # Original blank H6 (6,8) -> shifted K10 (10,11)
                self.assertEqual(atts[(10, 11, "comment")]["entries"][0]["text"], "Blank cell note")

                # Single-step Undo removes BOTH cells and attachments atomically!
                _op(wb, "undo", sheet="Sheet1")
                self.assertEqual(_list_atts(wb, "Sheet1"), {})
                self.assertEqual(wb.read("Sheet1", {"r1": 5, "c1": 4, "r2": 10, "c2": 11})["cells"], [])

                # Redo restores them!
                _op(wb, "redo", sheet="Sheet1")
                self.assertEqual(len(_list_atts(wb, "Sheet1")), len(atts))

                # Selection export clipped strictly to D5:F5 (excludes K10 blank comment & row 6 links)
                sel_snap = wb.read("Sheet1", {"r1": 5, "c1": 4, "r2": 5, "c2": 6, "preview": False}, native=True)
                clipped = xlsx_export(sel_snap, {"mode": "formulas", "scope": "selection"})
                re_sel = xlsx_preview({"file_base64": clipped["file_base64"], "scope": "selection"})
                re_keys = {(a["row"], a["col"], a["kind"]) for a in re_sel.get("attachments", [])}
                self.assertIn((5, 4, "rich_text"), re_keys)
                self.assertIn((5, 4, "comment"), re_keys)
                self.assertIn((5, 6, "hyperlink"), re_keys)
                self.assertNotIn((10, 11, "comment"), re_keys)
            finally:
                wb.close()

            # on_change hook veto rolls back both cells and selection-imported attachments atomically!
            handler_path = tmp / "veto.py"
            handler_path.write_text("def on_change(context, changes):\n    raise ValueError('blocked by hook')\n", encoding="utf-8")
            hwb = Workbook(tmp / "hooked.dhwb", create=True, handler=handler_path)
            try:
                with self.assertRaises(EngineError):
                    _apply_preview_selection(hwb, sel_preview, "Sheet1")
                self.assertEqual(hwb.read("Sheet1", {"r1": 1, "c1": 1, "r2": 20, "c2": 20})["cells"], [])
                self.assertEqual(_list_atts(hwb, "Sheet1"), {})
            finally:
                hwb.close()


class OdsAttachmentsInterchangeTests(unittest.TestCase):
    def _build_rich_ods(self) -> bytes:
        styles = (
            '<style:style style:name="T_bold" style:family="text">'
            '<style:text-properties fo:font-weight="bold" fo:font-style="italic" '
            'fo:font-family="Georgia" fo:font-size="13.5pt" fo:color="#1E40AF" '
            'style:text-underline-style="solid" style:text-underline-type="double" '
            'style:text-line-through-style="solid" style:text-position="super 58%"/>'
            '</style:style>'
            '<style:style style:name="T_sub" style:family="text">'
            '<style:text-properties style:text-position="sub 58%" fo:color="#008000"/>'
            '</style:style>'
        )
        rows = (
            '<table:table-row>'
            '<table:table-cell office:value-type="string" office:string-value="Click Here">'
            '<office:annotation office:resolved="true">'
            '<dc:creator>Alice</dc:creator><dc:date>2026-12-09T14:00:00Z</dc:date>'
            '<text:p><text:span text:style-name="T_bold">Styled</text:span> note</text:p>'
            '</office:annotation>'
            '<text:p><text:a xlink:href="https://example.org/page" office:title="Visit">'
            '<text:span text:style-name="T_bold">Click</text:span> '
            '<text:span text:style-name="T_sub">Here</text:span>'
            '</text:a></text:p>'
            '</table:table-cell>'
            '<table:table-cell office:value-type="string" office:string-value="Go">'
            '<text:p><text:a xlink:href="#$\'Summary Sheet\'.B2:C4">Go</text:a></text:p>'
            '</table:table-cell>'
            '<table:table-cell office:value-type="string" office:string-value="Bad">'
            '<text:p><text:a xlink:href="javascript:void(0)">Bad</text:a></text:p>'
            '</table:table-cell>'
            '<table:table-cell office:value-type="string" office:string-value="One Two">'
            '<text:p><text:a xlink:href="https://first.example/">One</text:a> '
            '<text:a xlink:href="https://second.example/">Two</text:a></text:p>'
            '</table:table-cell>'
            '</table:table-row>'
            '<table:table-row>'
            '<table:table-cell>'
            '<office:annotation><dc:creator>Bob</dc:creator><text:p>Empty cell note</text:p></office:annotation>'
            '</table:table-cell>'
            '</table:table-row>'
        )
        content = (
            f'<office:document-content xmlns:office="{O}" xmlns:table="{T}" xmlns:text="{X}" '
            f'xmlns:style="{Y}" xmlns:fo="{F}" xmlns:xlink="{XLINK}" xmlns:dc="{DC}" office:version="1.3">'
            f'<office:automatic-styles>{styles}</office:automatic-styles>'
            '<office:body><office:spreadsheet>'
            f'<table:table table:name="Data">{rows}</table:table>'
            '<table:table table:name="Summary Sheet"><table:table-row><table:table-cell office:value-type="float" office:value="9"/></table:table-row></table:table>'
            '</office:spreadsheet></office:body></office:document-content>'
        )
        return ods_builder.workbook_bytes({}, content=content)

    def _assert_ods_imported(self, wb: Workbook):
        atts = _list_atts(wb, "Data")
        self.assertEqual(atts[(1, 1, "hyperlink")], {
            "target": "https://example.org/page", "target_kind": "url", "tooltip": "Visit",
        })
        self.assertEqual(atts[(1, 1, "rich_text")]["runs"], [
            {
                "start": 0, "end": 5,
                "style": {
                    "bold": True, "italic": True, "font_family": "Georgia", "font_size": 13.5,
                    "text_color": "#1e40af", "underline": "double", "strike": True, "vert_align": "superscript",
                },
            },
            {"start": 6, "end": 10, "style": {"vert_align": "subscript", "text_color": "#008000"}},
        ])
        cm = atts[(1, 1, "comment")]
        self.assertTrue(cm["resolved"])
        self.assertEqual(cm["entries"][0]["author"], "Alice")
        self.assertEqual(cm["entries"][0]["created_at"], "2026-12-09T14:00:00Z")
        self.assertEqual(cm["entries"][0]["text"], "Styled note")

        self.assertEqual(atts[(1, 2, "hyperlink")], {"target": "'Summary Sheet'!B2:C4", "target_kind": "location"})
        self.assertNotIn((1, 3, "hyperlink"), atts)
        self.assertEqual(atts[(1, 4, "hyperlink")]["target"], "https://first.example/")
        self.assertEqual(atts[(2, 1, "comment")]["entries"][0]["text"], "Empty cell note")
        a2_cells = wb.read("Data", {"r1": 2, "c1": 1, "r2": 2, "c2": 1})["cells"]
        self.assertEqual(a2_cells[0]["kind"], "blank")

    def _verify_exported_ods_xml(self, data: bytes):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            content_bytes = zf.read("content.xml")
            # Must parse cleanly as well-formed XML (zero duplicate xmlns:xlink attributes even with charts!).
            root = ET.fromstring(content_bytes)
            auto = root.find(q(O, "automatic-styles"))
            self.assertIsNotNone(auto)
            text_styles = [el for el in auto if el.tag == q(Y, "style") and el.get(q(Y, "family")) == "text"]
            self.assertGreaterEqual(len(text_styles), 2)
            table = root.find(f"{q(O, 'body')}/{q(O, 'spreadsheet')}/{q(T, 'table')}")
            first_row = table.find(q(T, "table-row"))
            cells = first_row.findall(q(T, "table-cell"))
            a1 = cells[0]
            ann = a1.find(q(O, "annotation"))
            self.assertIsNotNone(ann)
            self.assertEqual(ann.get(q(O, "resolved")), "true")
            self.assertEqual(ann.findtext(q(DC, "creator")), "Alice")
            p = a1.find(q(X, "p"))
            a_el = p.find(q(X, "a"))
            self.assertIsNotNone(a_el)
            self.assertEqual(a_el.get(q(XLINK, "href")), "https://example.org/page")
            self.assertEqual(a_el.get(q(O, "title")), "Visit")
            spans = a_el.findall(q(X, "span"))
            self.assertEqual(len(spans), 2)
            b1_a = cells[1].find(f"{q(X, 'p')}/{q(X, 'a')}")
            self.assertEqual(b1_a.get(q(XLINK, "href")), "#'Summary Sheet'.B2:C4")

    def test_ods_bounded_streaming_selection_roundtrip_and_xml_verification(self):
        raw = self._build_rich_ods()
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            src_path = tmp / "rich.ods"
            src_path.write_bytes(raw)

            # 1. Bounded ODS import + export with multi-entry flattening + chart coexistence
            preview = ods_preview({"file_base64": b64(raw), "scope": "workbook"})
            entries = preview["report_entries"]
            self.assertTrue(any(e["category"] == "sheet.comment" and e["detail"] == "rich_text_in_comments" for e in entries))
            self.assertTrue(any(e["category"] == "sheet.hyperlink" and e["severity"] == "omitted" for e in entries))
            self.assertTrue(any(e["category"] == "sheet.hyperlink" and e["severity"] == "approximated" for e in entries))
            for feat in ("hyperlinks", "comments", "rich_text"):
                self.assertFalse(any(e["category"].endswith(".feature") and e["detail"] == feat for e in entries), entries)

            wb = Workbook(tmp / "ods_bounded.dhwb", create=True)
            try:
                _apply_preview_workbook(wb, preview)
                self._assert_ods_imported(wb)

                _op(wb, "comment_add", sheet="Data", row=1, col=1, text="Second reply", author="Bob", reply=True)
                _op(wb, "chart_create", sheet="Data", name="OdsC", anchor={"row": 5, "col": 1},
                    offset={"x": 0, "y": 0}, size={"width": 300, "height": 200},
                    spec={"spec_version": 1, "type": "bar", "series": [{"name": {"text": "S1"}, "values": {"source": {"kind": "range", "sheet": "Summary Sheet", "ref": "A1:A1"}}}]})

                snap = wb.read_workbook()
                exported = ods_export(snap, {"mode": "formulas", "scope": "workbook"})
                self.assertTrue(any(e["category"] == "sheet.comment" and e["severity"] == "approximated" for e in exported["report_entries"]))
                exp_bytes = base64.b64decode(exported["file_base64"])
                self._verify_exported_ods_xml(exp_bytes)

                re_preview = ods_preview({"file_base64": exported["file_base64"], "scope": "workbook"})
                wb2 = Workbook(tmp / "ods_re.dhwb", create=True)
                try:
                    _apply_preview_workbook(wb2, re_preview)
                    atts2 = _list_atts(wb2, "Data")
                    self.assertEqual(atts2[(1, 1, "hyperlink")]["target"], "https://example.org/page")
                    self.assertEqual(len(atts2[(1, 1, "rich_text")]["runs"]), 2)
                    self.assertEqual(atts2[(1, 2, "hyperlink")]["target"], "'Summary Sheet'!B2:C4")
                    self.assertIn("Alice", atts2[(1, 1, "comment")]["entries"][0]["text"])
                    self.assertIn("Bob", atts2[(1, 1, "comment")]["entries"][0]["text"])
                finally:
                    wb2.close()
            finally:
                wb.close()

            # 2. Streaming ODS import -> streaming ODS export -> XML verification
            swb = Workbook(tmp / "ods_stream.dhwb", create=True)
            try:
                _stage_and_apply(swb, src_path, "ods", tmp)
                self._assert_ods_imported(swb)
                _op(swb, "comment_add", sheet="Data", row=1, col=1, text="Stream reply", author="Bob", reply=True)
                out_ods = tmp / "stream-export.ods"
                rep = ConversionReport()
                with swb.stream_workbook() as stream:
                    ods_stream.write_workbook(out_ods, stream, rep, lambda *_: None)
                self.assertTrue(any(e["category"] == "sheet.comment" and e["severity"] == "approximated" for e in rep.entries()))
                self._verify_exported_ods_xml(out_ods.read_bytes())
            finally:
                swb.close()

            # 3. Selection-scope ODS import (shifted) & export (clipped)
            sel = ods_preview({"file_base64": b64(raw), "scope": "selection", "sheet_index": 1, "row": 3, "col": 2})
            sel_wb = Workbook(tmp / "ods_sel.dhwb", create=True)
            try:
                _apply_preview_selection(sel_wb, sel, "Sheet1")
                sel_atts = _list_atts(sel_wb, "Sheet1")
                self.assertIn((3, 2, "hyperlink"), sel_atts)
                self.assertIn((3, 2, "rich_text"), sel_atts)
                self.assertIn((3, 2, "comment"), sel_atts)
                self.assertIn((4, 2, "comment"), sel_atts)

                sel_snap = sel_wb.read("Sheet1", {"r1": 3, "c1": 2, "r2": 3, "c2": 3, "preview": False}, native=True)
                clipped = ods_export(sel_snap, {"mode": "formulas", "scope": "selection"})
                re_sel = ods_preview({"file_base64": clipped["file_base64"], "scope": "selection"})
                re_keys = {(a["row"], a["col"], a["kind"]) for a in re_sel.get("attachments", [])}
                self.assertIn((3, 2, "hyperlink"), re_keys)
                self.assertIn((3, 2, "rich_text"), re_keys)
                self.assertIn((3, 2, "comment"), re_keys)
                self.assertNotIn((4, 2, "comment"), re_keys)
            finally:
                sel_wb.close()


class AddSheetsHyperlinkRewriteTests(unittest.TestCase):
    def test_add_sheets_rewrites_colliding_defined_name_location_and_sheet_rename_rewrites_sheet_location(self):
        rows = (
            '<row r="1">'
            '<c r="A1" t="inlineStr"><is><t>Go Name</t></is></c>'
            '<c r="B1"><v>10</v></c>'
            '<c r="C1" t="inlineStr"><is><t>Go Sheet</t></is></c>'
            '</row>'
        )
        after = (
            '<hyperlinks>'
            '<hyperlink ref="A1" location="TargetRange"/>'
            '<hyperlink ref="C1" location="Imported!B1"/>'
            '</hyperlinks>'
        )
        names = '<definedNames><definedName name="TargetRange">Imported!$B$1</definedName></definedNames>'
        data = workbook_bytes({"Imported": rows}, sheet_after={"Imported": after}, workbook_after_sheets=names)

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            src = tmp / "extra.xlsx"
            src.write_bytes(data)
            wb = Workbook(tmp / "dest.dhwb", create=True)
            try:
                _op(wb, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "99"}])
                _op(wb, "name_save", name="TargetRange", reference="Sheet1!A1:A1")

                _, receipt = _stage_and_apply(wb, src, "xlsx", tmp, target="add_sheets")
                self.assertEqual(receipt.get("renamed_names"), [{"from": "TargetRange", "to": "TargetRange_2"}])

                atts = _list_atts(wb, "Imported")
                self.assertEqual(atts[(1, 1, "hyperlink")]["target"], "TargetRange_2")
                self.assertEqual(atts[(1, 3, "hyperlink")]["target"], "Imported!B1")

                _op(wb, "sheet_rename", sheet="Imported", name="Renamed Sheet")
                atts_after = _list_atts(wb, "Renamed Sheet")
                self.assertEqual(atts_after[(1, 3, "hyperlink")]["target"], "'Renamed Sheet'!B1")
            finally:
                wb.close()


class SecurityAndCorpusFixtureTests(unittest.TestCase):
    def test_dtd_in_comment_threaded_and_person_parts_rejected(self):
        rels_cm = f'<Relationships xmlns="{P}"><Relationship Id="r1" Type="{R}/comments" Target="../comments1.xml"/></Relationships>'
        rels_tc = f'<Relationships xmlns="{P}"><Relationship Id="r1" Type="{THREADED_REL_TYPE}" Target="../threadedComments/threadedComment1.xml"/></Relationships>'
        dtd = '<!DOCTYPE x [<!ENTITY a "b">]><comments/>'
        cases = [
            ("comments", {"xl/worksheets/_rels/sheet1.xml.rels": rels_cm, "xl/comments1.xml": dtd}, []),
            ("threaded", {"xl/worksheets/_rels/sheet1.xml.rels": rels_tc, "xl/threadedComments/threadedComment1.xml": dtd}, []),
            ("persons", {"xl/persons/person.xml": dtd}, [f'<Relationship Id="rP" Type="{PERSON_REL_TYPE}" Target="persons/person.xml"/>']),
        ]
        for label, extra, wb_rels in cases:
            with self.subTest(label=label):
                data = workbook_bytes({"Sheet1": '<row r="1"><c r="A1"><v>1</v></c></row>'}, workbook_rels=wb_rels, extra_parts=extra)
                with self.assertRaises(EngineError) as err:
                    xlsx_preview({"file_base64": b64(data), "scope": "workbook"})
                self.assertEqual(err.exception.body["code"], "INVALID_SPREADSHEET")

    def test_unsafe_schemes_vbscript_and_data_are_omitted_without_blocking(self):
        rels = (
            f'<Relationships xmlns="{P}">'
            f'<Relationship Id="r1" Type="{R}/hyperlink" Target="vbscript:msgbox(1)" TargetMode="External"/>'
            f'<Relationship Id="r2" Type="{R}/hyperlink" Target="data:text/html,hi" TargetMode="External"/>'
            f'<Relationship Id="r3" Type="{R}/hyperlink" Target="https://safe.example/" TargetMode="External"/>'
            '</Relationships>'
        )
        after = '<hyperlinks><hyperlink ref="A1" r:id="r1"/><hyperlink ref="A2" r:id="r2"/><hyperlink ref="A3" r:id="r3"/></hyperlinks>'
        rows = '<row r="1"><c r="A1"><v>1</v></c></row><row r="2"><c r="A2"><v>2</v></c></row><row r="3"><c r="A3"><v>3</v></c></row>'
        data = workbook_bytes({"Sheet1": rows}, sheet_after={"Sheet1": after}, extra_parts={"xl/worksheets/_rels/sheet1.xml.rels": rels})
        res = xlsx_preview({"file_base64": b64(data), "scope": "selection"})
        self.assertTrue(res["can_import"])
        self.assertEqual(len(res["attachments"]), 1)
        self.assertEqual(res["attachments"][0]["row"], 3)
        self.assertEqual(res["attachments"][0]["payload"]["target"], "https://safe.example/")
        omitted = [e for e in res["report_entries"] if e["category"] == "sheet.hyperlink" and e["severity"] == "omitted"]
        self.assertEqual(sum(e["count"] for e in omitted), 2)

    def test_corpus_hyperlink_comment_fixture_is_clean_in_all_modes(self):
        fixture = Path(__file__).parent / "fixtures" / "corpus" / "hyperlink-comment.xlsx"
        raw = fixture.read_bytes()
        for mode in ("formulas", "mixed", "values"):
            with self.subTest(mode=mode):
                preview = xlsx_preview({"file_base64": b64(raw), "scope": "workbook", "mode": mode})
                self.assertEqual(preview["report_entries"], [], preview["report_entries"])
                atts = preview["workbook_sheets"][0]["attachments"]
                by_key = {(a["row"], a["col"], a["kind"]): a["payload"] for a in atts}
                self.assertEqual(by_key[(1, 1, "hyperlink")], {
                    "target": "https://example.com/", "target_kind": "url", "tooltip": "Example",
                })
                self.assertEqual(by_key[(1, 2, "comment")]["entries"][0]["author"], "Test author")
                self.assertEqual(by_key[(1, 2, "comment")]["entries"][0]["text"], "Check this value.")
                # Verify streaming reader agrees cleanly.
                with tempfile.TemporaryDirectory() as tmp_str:
                    stage_path = Path(tmp_str) / "stage-hc.stage"
                    stage_path.touch(mode=0o600)
                    with ImportStage(stage_path) as stage:
                        rep = xlsx_stream.read_workbook(fixture, {"mode": mode}, stage, lambda *_: None)
                        self.assertEqual(rep.entries(), [])
                        self.assertTrue(stage.has_v14_features())


class AdversarialRegressionTests(unittest.TestCase):
    def test_dos_full_grid_hyperlink_and_ods_repeated_annotation_finish_fast(self):
        # 1. XLSX full-grid <hyperlink ref="A1:XFD1048576"/> (17,179,869,184 cells)
        total_grid = 1_048_576 * 16_384
        hl_xlsx = workbook_bytes(
            {"Sheet1": '<row r="1"><c r="A1"><v>1</v></c></row>'},
            sheet_after={"Sheet1": '<hyperlinks><hyperlink ref="A1:XFD1048576" location="Sheet1!A1"/></hyperlinks>'},
        )
        t0 = time.monotonic()
        sel_preview = xlsx_preview({"file_base64": b64(hl_xlsx), "scope": "selection"})
        elapsed_sel = time.monotonic() - t0
        self.assertLess(elapsed_sel, 2.0)
        self.assertEqual(len(sel_preview["attachments"]), 10_000)
        omitted_sel = sum(
            e["count"] for e in sel_preview["report_entries"]
            if e["category"] == "sheet.hyperlink" and e["severity"] == "omitted"
        )
        self.assertEqual(omitted_sel, total_grid - 10_000)

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            p = tmp / "huge_hl.xlsx"
            p.write_bytes(hl_xlsx)
            stage_path = tmp / "huge_hl.stage"
            stage_path.touch(mode=0o600)
            t0 = time.monotonic()
            with ImportStage(stage_path) as stage:
                rep = xlsx_stream.read_workbook(p, {"mode": "mixed"}, stage, lambda *_: None)
            elapsed_stream = time.monotonic() - t0
            self.assertLess(elapsed_stream, 2.0)
            omitted_stream = sum(
                e["count"] for e in rep.entries()
                if e["category"] == "sheet.hyperlink" and e["severity"] == "omitted"
            )
            self.assertEqual(omitted_stream, total_grid - att_mod.MAX_ATTACHMENTS_PER_SHEET)

        # 2. ODS 1,048,576 x 16,384 repeated cell with <office:annotation>
        ods_content = (
            f'<office:document-content xmlns:office="{O}" xmlns:table="{T}" xmlns:text="{X}" '
            f'xmlns:dc="{DC}" office:version="1.3"><office:body><office:spreadsheet>'
            '<table:table table:name="Sheet1">'
            '<table:table-row table:number-rows-repeated="1048576">'
            '<table:table-cell table:number-columns-repeated="16384">'
            '<office:annotation><dc:creator>Ann</dc:creator><text:p>Repeated note</text:p></office:annotation>'
            '</table:table-cell></table:table-row></table:table>'
            '</office:spreadsheet></office:body></office:document-content>'
        )
        ods_raw = ods_builder.workbook_bytes({}, content=ods_content)
        t0 = time.monotonic()
        ods_sel = ods_preview({"file_base64": b64(ods_raw), "scope": "selection"})
        elapsed_ods_sel = time.monotonic() - t0
        self.assertLess(elapsed_ods_sel, 2.0)
        self.assertLessEqual(len(ods_sel["attachments"]), 10_000)
        omitted_ods_sel = sum(
            e["count"] for e in ods_sel["report_entries"]
            if e["category"] == "sheet.attachment" and e["severity"] == "omitted"
        )
        self.assertEqual(omitted_ods_sel, total_grid - len(ods_sel["attachments"]))

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            p = tmp / "huge_ann.ods"
            p.write_bytes(ods_raw)
            stage_path = tmp / "huge_ann.stage"
            stage_path.touch(mode=0o600)
            t0 = time.monotonic()
            with ImportStage(stage_path) as stage:
                rep = ods_stream.read_workbook(p, {"mode": "mixed"}, stage, lambda *_: None)
            elapsed_ods_stream = time.monotonic() - t0
            self.assertLess(elapsed_ods_stream, 2.0)
            omitted_ods_stream = sum(
                e["count"] for e in rep.entries()
                if e["category"] == "sheet.attachment" and e["severity"] == "omitted"
            )
            self.assertEqual(omitted_ods_stream, total_grid - att_mod.MAX_ATTACHMENTS_PER_SHEET)

    def test_50k_threaded_comments_on_one_cell_finish_fast_without_oom(self):
        persons_xml = (
            f'<personList xmlns="{THREADED_NS}">'
            '<person displayName="Alice" id="{A0000001-0000-0000-0000-000000000001}"/>'
            '</personList>'
        )
        parts = [f'<ThreadedComments xmlns="{THREADED_NS}">']
        root_id = "{C0000000-0000-0000-0000-000000000000}"
        parts.append(
            f'<threadedComment ref="A1" dT="2026-12-09T10:00:00Z" personId="{{A0000001-0000-0000-0000-000000000001}}" '
            f'id="{root_id}"><text>Root</text></threadedComment>'
        )
        for i in range(1, 50_000):
            cid = f"{{C{i:07d}-0000-0000-0000-000000000000}}"
            parts.append(
                f'<threadedComment ref="A1" dT="2026-12-09T10:01:00Z" personId="{{A0000001-0000-0000-0000-000000000001}}" '
                f'id="{cid}" parentId="{root_id}"><text>Reply {i}</text></threadedComment>'
            )
        parts.append("</ThreadedComments>")
        tc_xml = "".join(parts)
        sheet_rels = (
            f'<Relationships xmlns="{P}">'
            f'<Relationship Id="r1" Type="{THREADED_REL_TYPE}" Target="../threadedComments/threadedComment1.xml"/>'
            '</Relationships>'
        )
        wb_rels = [f'<Relationship Id="rP" Type="{PERSON_REL_TYPE}" Target="persons/person.xml"/>']
        data = workbook_bytes(
            {"Sheet1": '<row r="1"><c r="A1"><v>1</v></c></row>'},
            workbook_rels=wb_rels,
            extra_parts={
                "xl/persons/person.xml": persons_xml,
                "xl/worksheets/_rels/sheet1.xml.rels": sheet_rels,
                "xl/threadedComments/threadedComment1.xml": tc_xml,
            },
        )
        t0 = time.monotonic()
        preview = xlsx_preview({"file_base64": b64(data), "scope": "workbook"})
        self.assertLess(time.monotonic() - t0, 2.0)
        atts = preview["workbook_sheets"][0]["attachments"]
        self.assertEqual(len(atts), 1)
        self.assertEqual(len(atts[0]["payload"]["entries"]), att_mod.MAX_COMMENT_ENTRIES)
        self.assertTrue(any(
            e["category"] == "sheet.comment" and e["detail"] == "comment_entries_truncated"
            for e in preview["report_entries"]
        ))

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            p = tmp / "50k_tc.xlsx"
            p.write_bytes(data)
            stage_path = tmp / "50k_tc.stage"
            stage_path.touch(mode=0o600)
            t0 = time.monotonic()
            with ImportStage(stage_path) as stage:
                rep = xlsx_stream.read_workbook(p, {"mode": "mixed"}, stage, lambda *_: None)
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertTrue(any(
                e["category"] == "sheet.comment" and e["detail"] == "comment_entries_truncated"
                for e in rep.entries()
            ))

    def test_streaming_ods_formula_with_hyperlink_values_mode_reports_missing_cache(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            wb = Workbook(tmp / "src.dhwb", create=True)
            try:
                _op(wb, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "=1+2"}])
                _op(wb, "hyperlink_set", sheet="Sheet1", row=1, col=1,
                    target="https://example.com/", target_kind="url", display="Link")
                out_ods = tmp / "stream.ods"
                with wb.stream_workbook() as stream:
                    ods_stream.write_workbook(out_ods, stream, ConversionReport(), lambda *_: None)
            finally:
                wb.close()

            raw = out_ods.read_bytes()
            # Bounded re-import in values mode: must report cell.missing_cache, NOT invent string "Link"!
            prev = ods_preview({"file_base64": b64(raw), "scope": "workbook", "mode": "values"})
            self.assertTrue(any(e["category"] == "cell.missing_cache" for e in prev["report_entries"]), prev["report_entries"])
            self.assertEqual(prev["workbook_sheets"][0]["cells"], [])
            atts = prev["workbook_sheets"][0].get("attachments", [])
            self.assertEqual(len(atts), 1)
            self.assertEqual(atts[0]["payload"]["target"], "https://example.com/")

            # Streaming re-import in values mode agrees!
            stage_path = tmp / "re.stage"
            stage_path.touch(mode=0o600)
            with ImportStage(stage_path) as stage:
                rep = ods_stream.read_workbook(out_ods, {"mode": "values"}, stage, lambda *_: None)
                stage.finish(rep, [])
            self.assertTrue(any(e["category"] == "cell.missing_cache" for e in rep.entries()), rep.entries())
            with open_readonly(stage_path) as ro:
                self.assertEqual(ro.sheet_counts(), [0])
                staged_atts = list(ro.iter_attachments(0))
                self.assertEqual(len(staged_atts), 1)
                self.assertEqual(len(staged_atts[0]), 1)

    def test_ods_formulas_export_preserves_attachments_on_spilled_cells(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            wb = Workbook(tmp / "spill.dhwb", create=True)
            try:
                _op(wb, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "=SEQUENCE(2, 1)"}])
                _op(wb, "comment_add", sheet="Sheet1", row=2, col=1, text="Note on spilled A2", author="Alice")
                _op(wb, "hyperlink_set", sheet="Sheet1", row=2, col=1, target="https://spill.example/", target_kind="url")

                # 1. Bounded ODS formulas export -> re-import
                exported = ods_export(wb.read_workbook(), {"mode": "formulas", "scope": "workbook"})
                re_prev = ods_preview({"file_base64": exported["file_base64"], "scope": "workbook", "mode": "formulas"})
                wb_re = Workbook(tmp / "spill_re.dhwb", create=True)
                try:
                    _apply_preview_workbook(wb_re, re_prev)
                    cells = wb_re.read("Sheet1", {"r1": 1, "c1": 1, "r2": 2, "c2": 1})["cells"]
                    self.assertEqual(cells[0]["kind"], "formula")
                    self.assertEqual(cells[0]["value"], 1)
                    self.assertEqual(cells[1]["kind"], "spilled")
                    self.assertEqual(cells[1]["value"], 2)
                    atts = _list_atts(wb_re, "Sheet1")
                    self.assertEqual(atts[(2, 1, "comment")]["entries"][0]["text"], "Note on spilled A2")
                    self.assertEqual(atts[(2, 1, "hyperlink")]["target"], "https://spill.example/")
                finally:
                    wb_re.close()

                # 2. Streaming ODS export -> streaming re-import
                out_ods = tmp / "spill_stream.ods"
                with wb.stream_workbook() as stream:
                    ods_stream.write_workbook(out_ods, stream, ConversionReport(), lambda *_: None)
                wb_st = Workbook(tmp / "spill_st.dhwb", create=True)
                try:
                    _stage_and_apply(wb_st, out_ods, "ods", tmp, mode="formulas")
                    cells = wb_st.read("Sheet1", {"r1": 1, "c1": 1, "r2": 2, "c2": 1})["cells"]
                    self.assertEqual(cells[1]["kind"], "spilled")
                    self.assertEqual(cells[1]["value"], 2)
                    atts = _list_atts(wb_st, "Sheet1")
                    self.assertEqual(atts[(2, 1, "comment")]["entries"][0]["text"], "Note on spilled A2")
                    self.assertEqual(atts[(2, 1, "hyperlink")]["target"], "https://spill.example/")
                finally:
                    wb_st.close()
            finally:
                wb.close()

    def test_ods_multiparagraph_spaces_false_style_overrides_and_col_row_anchors(self):
        # 1. Anchor translation for whole-column & whole-row ranges
        for canonical, expected_anchor in (
            ("Sheet2!A:C", "#Sheet2.A:C"),
            ("'My Sheet'!$A:$C", "#'My Sheet'.$A:$C"),
            ("Sheet2!1:5", "#Sheet2.1:5"),
            ("'My Sheet'!$1:$5", "#'My Sheet'.$1:$5"),
        ):
            anchor = location_to_ods_anchor(canonical)
            self.assertEqual(anchor, expected_anchor)
            self.assertEqual(ods_anchor_to_location(anchor), canonical)
        self.assertEqual(ods_anchor_to_location("#Sheet2.A:Sheet2.C"), "Sheet2!A:C")
        self.assertEqual(ods_anchor_to_location("#$'My Sheet'.$A:$'My Sheet'.$C"), "'My Sheet'!$A:$C")
        self.assertEqual(ods_anchor_to_location("#Sheet2.1:.5"), "Sheet2!1:5")
        self.assertEqual(ods_anchor_to_location("#$Sheet2.$1:$Sheet2.$5"), "Sheet2!$1:$5")

        # 2. Multi-paragraph <text:p> + <text:s text:c="3"/> inside <text:span> / <text:a>
        ods_content = (
            f'<office:document-content xmlns:office="{O}" xmlns:table="{T}" xmlns:text="{X}" '
            f'xmlns:style="{Y}" xmlns:fo="{F}" xmlns:xlink="{XLINK}" office:version="1.3">'
            '<office:automatic-styles>'
            '<style:style style:name="T_B" style:family="text"><style:text-properties fo:font-weight="bold"/></style:style>'
            '<style:style style:name="T_OFF" style:family="text">'
            '<style:text-properties fo:font-weight="normal" fo:font-style="normal" style:text-line-through-style="none"/>'
            '</style:style>'
            '</office:automatic-styles>'
            '<office:body><office:spreadsheet><table:table table:name="Sheet1">'
            '<table:table-row>'
            '<table:table-cell office:value-type="string">'
            '<text:p><text:a xlink:href="#Sheet2.A:C"><text:span text:style-name="T_B">A<text:s text:c="3"/>B</text:span></text:a></text:p>'
            '<text:p><text:span text:style-name="T_OFF">C<text:s text:c="3"/>D</text:span></text:p>'
            '</table:table-cell>'
            '<table:table-cell office:value-type="string">'
            '<text:p><text:a xlink:href="#Sheet2.1:5">Rows</text:a></text:p>'
            '</table:table-cell>'
            '</table:table-row></table:table>'
            '<table:table table:name="Sheet2"><table:table-row><table:table-cell office:value-type="float" office:value="1"/></table:table-row></table:table>'
            '</office:spreadsheet></office:body></office:document-content>'
        )
        raw_ods = ods_builder.workbook_bytes({}, content=ods_content)
        prev = ods_preview({"file_base64": b64(raw_ods), "scope": "workbook"})
        cells = prev["workbook_sheets"][0]["cells"]
        self.assertEqual(cells[0]["source"], "A   B\nC   D")
        atts = {(a["row"], a["col"], a["kind"]): a["payload"] for a in prev["workbook_sheets"][0]["attachments"]}
        self.assertEqual(atts[(1, 1, "hyperlink")]["target"], "Sheet2!A:C")
        self.assertEqual(atts[(1, 2, "hyperlink")]["target"], "Sheet2!1:5")
        self.assertEqual(atts[(1, 1, "rich_text")]["runs"], [
            {"start": 0, "end": 5, "style": {"bold": True}},
            {"start": 6, "end": 11, "style": {"bold": False, "italic": False, "strike": False}},
        ])

        # 3. Round-trip explicit bold=False / italic=False / strike=False overrides through XLSX & ODS (bounded + streaming)
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            wb = Workbook(tmp / "false_runs.dhwb", create=True)
            try:
                _apply_preview_workbook(wb, prev)
                # XLSX bounded round-trip
                x_exp = xlsx_export(wb.read_workbook(), {"mode": "formulas", "scope": "workbook"})
                x_prev = xlsx_preview({"file_base64": x_exp["file_base64"], "scope": "workbook"})
                x_atts = {(a["row"], a["col"], a["kind"]): a["payload"] for a in x_prev["workbook_sheets"][0]["attachments"]}
                self.assertEqual(x_atts[(1, 1, "rich_text")]["runs"], [
                    {"start": 0, "end": 5, "style": {"bold": True}},
                    {"start": 6, "end": 11, "style": {"bold": False, "italic": False, "strike": False}},
                ])
                # ODS bounded round-trip
                o_exp = ods_export(wb.read_workbook(), {"mode": "formulas", "scope": "workbook"})
                o_prev = ods_preview({"file_base64": o_exp["file_base64"], "scope": "workbook"})
                o_atts = {(a["row"], a["col"], a["kind"]): a["payload"] for a in o_prev["workbook_sheets"][0]["attachments"]}
                self.assertEqual(o_atts[(1, 1, "rich_text")]["runs"], [
                    {"start": 0, "end": 5, "style": {"bold": True}},
                    {"start": 6, "end": 11, "style": {"bold": False, "italic": False, "strike": False}},
                ])
                self.assertEqual(o_atts[(1, 1, "hyperlink")]["target"], "Sheet2!A:C")
                self.assertEqual(o_atts[(1, 2, "hyperlink")]["target"], "Sheet2!1:5")
            finally:
                wb.close()

    def test_16384_4byte_emoji_comment_trims_cleanly_and_never_leaks_fallback(self):
        emoji_text = "😀" * 16_384  # 16,384 chars = 65,536 UTF-8 bytes (> 64 KiB JSON envelope)
        persons_xml = (
            f'<personList xmlns="{THREADED_NS}">'
            '<person displayName="Alice" id="{A0000001-0000-0000-0000-000000000001}"/>'
            '</personList>'
        )
        tc_xml = (
            f'<ThreadedComments xmlns="{THREADED_NS}">'
            f'<threadedComment ref="A1" dT="2026-12-09T10:00:00Z" personId="{{A0000001-0000-0000-0000-000000000001}}" '
            f'id="{{C0000001-0000-0000-0000-000000000001}}"><text>{emoji_text}</text></threadedComment>'
            '</ThreadedComments>'
        )
        legacy_xml = (
            f'<comments xmlns="{S}"><authors><author>tc={{C0000001-0000-0000-0000-000000000001}}</author></authors>'
            '<commentList><comment ref="A1" authorId="0"><text>'
            '<t>[Threaded comment]\n\nYour version of Excel allows you to read this threaded comment.</t>'
            '</text></comment></commentList></comments>'
        )
        rels = (
            f'<Relationships xmlns="{P}">'
            f'<Relationship Id="r1" Type="{R}/comments" Target="../comments1.xml"/>'
            f'<Relationship Id="r2" Type="{THREADED_REL_TYPE}" Target="../threadedComments/threadedComment1.xml"/>'
            '</Relationships>'
        )
        wb_rels = [f'<Relationship Id="rP" Type="{PERSON_REL_TYPE}" Target="persons/person.xml"/>']
        data = workbook_bytes(
            {"Sheet1": '<row r="1"><c r="A1"><v>1</v></c></row>'},
            workbook_rels=wb_rels,
            extra_parts={
                "xl/persons/person.xml": persons_xml,
                "xl/worksheets/_rels/sheet1.xml.rels": rels,
                "xl/comments1.xml": legacy_xml,
                "xl/threadedComments/threadedComment1.xml": tc_xml,
            },
        )
        prev = xlsx_preview({"file_base64": b64(data), "scope": "workbook"})
        atts = prev["workbook_sheets"][0]["attachments"]
        self.assertEqual(len(atts), 1)
        payload = atts[0]["payload"]
        self.assertLessEqual(len(json.dumps(payload, separators=(",", ":")).encode("utf-8")), att_mod.MAX_ATTACHMENT_PAYLOAD_BYTES)
        self.assertTrue(payload["entries"][0]["text"].startswith("😀"))
        self.assertNotIn("[Threaded comment]", payload["entries"][0]["text"])
        self.assertTrue(any(
            e["category"] == "sheet.comment" and e["detail"] == "comment_text_truncated"
            for e in prev["report_entries"]
        ))

        # ODS 16,384-char 4-byte emoji annotation trims cleanly too
        ods_content = (
            f'<office:document-content xmlns:office="{O}" xmlns:table="{T}" xmlns:text="{X}" '
            f'xmlns:dc="{DC}" office:version="1.3"><office:body><office:spreadsheet>'
            '<table:table table:name="Sheet1"><table:table-row><table:table-cell>'
            f'<office:annotation><dc:creator>Alice</dc:creator><text:p>{emoji_text}</text:p></office:annotation>'
            '</table:table-cell></table:table-row></table:table>'
            '</office:spreadsheet></office:body></office:document-content>'
        )
        ods_prev = ods_preview({"file_base64": b64(ods_builder.workbook_bytes({}, content=ods_content)), "scope": "workbook"})
        ods_atts = ods_prev["workbook_sheets"][0]["attachments"]
        self.assertEqual(len(ods_atts), 1)
        self.assertLessEqual(len(json.dumps(ods_atts[0]["payload"], separators=(",", ":")).encode("utf-8")), att_mod.MAX_ATTACHMENT_PAYLOAD_BYTES)
        self.assertTrue(ods_atts[0]["payload"]["entries"][0]["text"].startswith("😀"))
        self.assertTrue(any(
            e["category"] == "sheet.comment" and e["detail"] == "comment_text_truncated"
            for e in ods_prev["report_entries"]
        ))

    def test_inline_workbook_import_and_streaming_writer_contracts(self):
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            wb = Workbook(tmp / "contracts.dhwb", create=True)
            try:
                # Extra key rejected in selection edit
                with self.assertRaises(EngineError) as err:
                    _op(wb, "edit", sheet="Sheet1", cells=[{"row": 1, "col": 1, "source": "hi", "input_kind": "text"}],
                        attachments=[{"row": 1, "col": 1, "kind": "hyperlink",
                                      "payload": {"target": "https://example.com/", "target_kind": "url"},
                                      "extra": True}])
                self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

                # Extra key rejected in inline workbook_import
                with self.assertRaises(EngineError) as err:
                    _op(wb, "workbook_import", target="replace_empty", sheets=[{
                        "name": "Sheet1", "cells": [],
                        "attachments": [{"row": 1, "col": 1, "kind": "hyperlink",
                                         "payload": {"target": "https://example.com/", "target_kind": "url"},
                                         "extra": True}],
                    }])
                self.assertEqual(err.exception.body["code"], "INVALID_ARGUMENT")

                # Inline workbook_import rejects rich_text on non-text cell
                with self.assertRaises(EngineError) as err:
                    _op(wb, "workbook_import", target="replace_empty", sheets=[{
                        "name": "Sheet1",
                        "cells": [{"row": 1, "col": 1, "source": "42", "input_kind": "number"}],
                        "attachments": [{"row": 1, "col": 1, "kind": "rich_text",
                                         "payload": {"runs": [{"start": 0, "end": 1, "style": {"bold": True}}]}}],
                    }])
                self.assertEqual(err.exception.body["code"], "INVALID_RICH_TEXT")

                # Inline workbook_import rejects rich_text run past cell text length
                with self.assertRaises(EngineError) as err:
                    _op(wb, "workbook_import", target="replace_empty", sheets=[{
                        "name": "Sheet1",
                        "cells": [{"row": 1, "col": 1, "source": "Hi", "input_kind": "text"}],
                        "attachments": [{"row": 1, "col": 1, "kind": "rich_text",
                                         "payload": {"runs": [{"start": 0, "end": 5, "style": {"bold": True}}]}}],
                    }])
                self.assertEqual(err.exception.body["code"], "INVALID_RICH_TEXT")
            finally:
                wb.close()

            # Streaming XLSX writer given a plain generator (no sheet_has_attachments attr) produces valid XML with xmlns:r
            def gen_cells():
                yield {
                    "row": 1, "col": 1, "kind": "text", "source": "Go", "value": "Go",
                    "style": {}, "calculation": "current",
                    "hyperlink": {"target": "https://example.com/", "target_kind": "url"},
                    "comment": {"resolved": False, "entries": [{"id": str(uuid.uuid4()), "author": "Bob", "created_at": None, "updated_at": None, "text": "Hi"}]},
                }

            out_xlsx = tmp / "gen_stream.xlsx"
            xlsx_stream.write_workbook(out_xlsx, [("Sheet1", gen_cells())], ConversionReport(), lambda *_: None)
            with zipfile.ZipFile(out_xlsx) as zf:
                ws_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
                self.assertIsNotNone(ws_root.find(f"{{{S}}}hyperlinks"))
                self.assertIsNotNone(ws_root.find(f"{{{S}}}legacyDrawing"))
            re_prev = xlsx_preview({"file_base64": b64(out_xlsx.read_bytes()), "scope": "workbook"})
            re_atts = {(a["row"], a["col"], a["kind"]): a["payload"] for a in re_prev["workbook_sheets"][0]["attachments"]}
            self.assertEqual(re_atts[(1, 1, "hyperlink")]["target"], "https://example.com/")
            self.assertEqual(re_atts[(1, 1, "comment")]["entries"][0]["text"], "Hi")

    def test_overlapping_hyperlinks_extreme_timestamps_corrupt_zip_and_ods_relative_file(self):
        # 1. Overlapping multi-cell <hyperlink> ranges must stay O(max_attachments), never quadratic/4B loop.
        links_xml = "<hyperlinks>" + "".join(
            '<hyperlink ref="A1:Z500" location="Sheet1!A1"/>' for _ in range(500)
        ) + "</hyperlinks>"
        data = workbook_bytes(
            {"Sheet1": '<row r="1"><c r="A1"><v>1</v></c></row>'},
            sheet_after={"Sheet1": links_xml},
        )
        t0 = time.monotonic()
        prev = xlsx_preview({"file_base64": b64(data), "scope": "selection"})
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertLessEqual(len(prev["attachments"]), 10_000)
        self.assertTrue(any(e["category"] == "sheet.hyperlink" and e["severity"] == "omitted" for e in prev["report_entries"]))

        # 2. Extreme-year timezone offsets must never raise OverflowError (XLSX & ODS).
        from datahorizon.xlsx_attachments import _normalize_xlsx_timestamp, _forbidden_budgeted
        from datahorizon.ods_attachments import _normalize_ods_timestamp
        self.assertIsNone(_normalize_xlsx_timestamp("9999-12-31T23:00:00-05:00"))
        self.assertIsNone(_normalize_xlsx_timestamp("0001-01-01T00:00:00+05:00"))
        self.assertIsNone(_normalize_ods_timestamp("9999-12-31T23:00:00-05:00"))
        self.assertIsNone(_normalize_ods_timestamp("0001-01-01T00:00:00+05:00"))

        # 3. _forbidden_budgeted must catch corrupt ZIP deflate errors cleanly without crashing 500.
        class _BadArchive:
            def open(self, path):
                raise zipfile.BadZipFile("corrupt deflate stream")

        self.assertFalse(_forbidden_budgeted(_BadArchive(), "xl/comments1.xml", None))

        # 4. ODS non-# bare relative filename xlink:href classifies as target_kind="file".
        ods_content = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
            ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
            ' xmlns:xlink="http://www.w3.org/1999/xlink" office:version="1.3">'
            '<office:body><office:spreadsheet><table:table table:name="Sheet1">'
            '<table:table-row><table:table-cell office:value-type="string">'
            '<text:p><text:a xlink:href="report.pdf">Report</text:a></text:p>'
            '</table:table-cell></table:table-row></table:table></office:spreadsheet></office:body></office:document-content>'
        )
        ods_raw = ods_builder.workbook_bytes({}, content=ods_content)
        ods_prev = ods_preview({"file_base64": b64(ods_raw), "scope": "workbook"})
        ods_atts = ods_prev["workbook_sheets"][0]["attachments"]
        self.assertEqual(len(ods_atts), 1)
        self.assertEqual(ods_atts[0]["payload"]["target"], "report.pdf")
        self.assertEqual(ods_atts[0]["payload"]["target_kind"], "file")


if __name__ == "__main__":
    unittest.main()
