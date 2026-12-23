# SPDX-License-Identifier: GPL-3.0-only
"""Writes the hand-built feature workbooks of the interchange corpus (standard library only).

Each workbook exercises one spreadsheet feature area so the scorecard shows how it imports today. The XML is
written by hand through tests/xlsx_builder.py and tests/ods_builder.py as an approximation of what Excel or
LibreOffice would save; the files are meant to be replaced or supplemented by application-saved ones. Output is
byte-for-byte reproducible (fixed ZIP times). Run: python3 tests/fixtures/corpus/generate_feature_workbooks.py
[--check] [--out DIRECTORY]; --check exits non-zero if a file on disk differs from what this script produces."""
import argparse
import re
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TESTS)); sys.path.insert(0, str(TESTS.parent / "service"))
import ods_builder  # noqa: E402
import xlsx_builder  # noqa: E402

STAMP = (2026, 11, 11, 0, 0, 0)
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
CT = {"workbook": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
      "sheet": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
      "styles": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"}


def n(ref, value, style=None):
    return f'<c r="{ref}"' + (f' s="{style}"' if style is not None else "") + f"><v>{value}</v></c>"


def s(ref, text, style=None):
    return f'<c r="{ref}" t="inlineStr"' + (f' s="{style}"' if style is not None else "") + f"><is><t>{text}</t></is></c>"


def f(ref, formula, value=None, style=None, extra=""):
    return (f'<c r="{ref}"' + (f' s="{style}"' if style is not None else "") + f"><f{extra}>{formula}</f>"
            + (f"<v>{value}</v>" if value is not None else "") + "</c>")


def rows(*lines, attributes=None):
    """Row elements numbered from their cells' references. Excel refuses a sheet whose cells sit in another row."""
    attributes, numbered = attributes or {}, {}
    for line in lines:
        cells = "".join(line)
        references = re.findall(r'<c r="([A-Z]+)(\d+)"', cells)
        columns, numbers = [(len(column), column) for column, _ in references], {int(number) for _, number in references}
        if columns != sorted(set(columns)):
            raise ValueError("Cells in a row need increasing columns")
        if len(numbers) != 1:
            raise ValueError(f"A row needs cells from exactly one row, found {sorted(numbers)}")
        number = numbers.pop()
        if number <= max(numbered, default=0):
            raise ValueError(f"Row {number} is out of order")
        numbered[number] = cells
    if set(attributes) - set(numbered):
        raise ValueError(f"Attributes name absent rows: {sorted(set(attributes) - set(numbered))}")
    return "".join(f'<row r="{number}"{attributes.get(number, "")}>{cells}</row>' for number, cells in numbered.items())


def content_types(overrides, defaults=()):
    entries = {"/xl/workbook.xml": CT["workbook"], **overrides}
    return ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(f'<Default Extension="{e}" ContentType="{c}"/>' for e, c in defaults)
            + "".join(f'<Override PartName="{p}" ContentType="{t}"/>' for p, t in entries.items()) + "</Types>")


def root_rels():
    return (f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{RELS}/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>')


def sheet_rels(*items):
    return f'<Relationships xmlns="{PKG}">{"".join(items)}</Relationships>'


def book(sheets, *, overrides=None, parts=None, defaults=(), **options):
    """A package with [Content_Types].xml and the package relationships Excel writes."""
    types = {f"/xl/worksheets/sheet{i}.xml": CT["sheet"] for i in range(1, len(sheets) + 1)}
    if options.get("styles_xml") is not None: types["/xl/styles.xml"] = CT["styles"]
    types.update(overrides or {})
    extra = {"[Content_Types].xml": content_types(types, defaults), "_rels/.rels": root_rels(), **(parts or {})}
    return xlsx_builder.workbook_bytes(sheets, extra_parts=extra, timestamp=STAMP, **options)


def styles(*, numfmts="", fonts='<font><sz val="11"/><name val="Calibri"/></font>',
           fills='<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>',
           borders='<border><left/><right/><top/><bottom/><diagonal/></border>',
           xfs='<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>', cell_styles="", dxfs="",
           style_xfs='<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'):
    return (f'<styleSheet xmlns="{MAIN}">'
            + (f'<numFmts count="{numfmts.count("<numFmt ")}">{numfmts}</numFmts>' if numfmts else "")
            + f'<fonts count="{fonts.count("<font>")}">{fonts}</fonts>'
            + f'<fills count="{fills.count("<fill>")}">{fills}</fills>'
            + f'<borders count="{borders.count("<border")}">{borders}</borders>'
            + f'<cellStyleXfs count="{style_xfs.count("<xf ")}">{style_xfs}</cellStyleXfs>'
            + f'<cellXfs count="{xfs.count("<xf ")}">{xfs}</cellXfs>'
            + (f'<cellStyles count="{cell_styles.count("<cellStyle ")}">{cell_styles}</cellStyles>' if cell_styles else "")
            + (f'<dxfs count="{dxfs.count("<dxf>")}">{dxfs}</dxfs>' if dxfs else "") + "</styleSheet>")


def merged_cells():
    cells = rows([s("A1", "Quarterly report")], [s("A2", "Region"), n("B2", 10)], [n("B3", 20)], [s("A4", "Total"), f("B4", "SUM(B2:B3)", 30)])
    after = '<mergeCells count="2"><mergeCell ref="A1:C1"/><mergeCell ref="A2:A3"/></mergeCells>'
    return book({"Merged": cells}, sheet_after={"Merged": after})


def layout():
    cols = ('<cols><col min="1" max="1" width="24.5" customWidth="1"/><col min="2" max="2" width="9.140625" hidden="1" customWidth="1"/>'
            '<col min="3" max="4" width="14" customWidth="1"/></cols>')
    view = ('<sheetViews><sheetView workbookViewId="0"><pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/>'
            '<selection pane="topRight"/><selection pane="bottomLeft"/><selection pane="bottomRight" activeCell="B2" sqref="B2"/></sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/>')
    cells = rows([s("A1", "Item"), s("B1", "Hidden column"), s("C1", "Qty"), s("D1", "Price")],
                 [s("A2", "Tall row"), n("B2", 1), n("C2", 2), n("D2", 3)],
                 [s("A3", "Hidden row"), n("B3", 4), n("C3", 5), n("D3", 6)],
                 [s("A4", "Short row"), n("B4", 7), n("C4", 8), n("D4", 9)],
                 attributes={2: ' ht="42" customHeight="1"', 3: ' hidden="1"', 4: ' ht="9.75" customHeight="1"'})
    return book({"Layout": cells}, sheet_before={"Layout": view + cols})


def number_formats():
    numfmts = ('<numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/>'
               '<numFmt numFmtId="165" formatCode="#,##0.00;[Red]\\-#,##0.00"/>'
               '<numFmt numFmtId="166" formatCode="# ?/?"/>'
               '<numFmt numFmtId="167" formatCode="&quot;EUR&quot;\\ #,##0.00"/>')
    xfs = ('<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           + "".join(f'<xf numFmtId="{i}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>' for i in (164, 165, 166, 167, 10)))
    cells = rows([s("A1", "Date"), n("B1", 46000, 1)],
                 [s("A2", "Negative in red"), n("B2", -1234.5, 2)],
                 [s("A3", "Fraction"), n("B3", 0.75, 3)],
                 [s("A4", "Currency text"), n("B4", 99.5, 4)],
                 [s("A5", "Percent"), n("B5", 0.1234, 5)])
    return book({"Formats": cells}, styles_xml=styles(numfmts=numfmts, xfs=xfs))


def conditional_formatting():
    dxfs = '<dxf><font><b/><color rgb="FF9C0006"/></font><fill><patternFill><bgColor rgb="FFFFC7CE"/></patternFill></fill></dxf>'
    cells = rows([n("A1", 5), n("B1", 1)], [n("A2", 50), n("B2", 2)], [n("A3", 500), n("B3", 3)])
    after = ('<conditionalFormatting sqref="A1:A3"><cfRule type="cellIs" dxfId="0" priority="1" operator="greaterThan"><formula>100</formula></cfRule></conditionalFormatting>'
             '<conditionalFormatting sqref="B1:B3"><cfRule type="colorScale" priority="2"><colorScale><cfvo type="min"/><cfvo type="max"/>'
             '<color rgb="FFFFFFFF"/><color rgb="FF63BE7B"/></colorScale></cfRule></conditionalFormatting>')
    return book({"Rules": cells}, styles_xml=styles(dxfs=dxfs), sheet_after={"Rules": after})


def data_validation():
    cells = rows([s("A1", "Status"), s("B1", "Count")], [s("A2", "Open"), n("B2", 3)])
    after = ('<dataValidations count="2">'
             '<dataValidation type="list" allowBlank="1" showErrorMessage="1" errorTitle="Status" error="Pick one." sqref="A2:A10"><formula1>"Open,Closed,Pending"</formula1></dataValidation>'
             '<dataValidation type="whole" operator="between" allowBlank="1" showInputMessage="1" promptTitle="Count" prompt="0 to 100" sqref="B2:B10"><formula1>0</formula1><formula2>100</formula2></dataValidation>'
             '</dataValidations>')
    return book({"Validation": cells}, sheet_after={"Validation": after})


def hyperlink_and_comment():
    cells = rows([s("A1", "Project site"), n("B1", 1)])
    after = ('<hyperlinks><hyperlink ref="A1" r:id="rId1" tooltip="Example"/></hyperlinks>'
             '<legacyDrawing r:id="rId2"/>')
    rels = sheet_rels(f'<Relationship Id="rId1" Type="{RELS}/hyperlink" Target="https://example.com/" TargetMode="External"/>',
                      f'<Relationship Id="rId2" Type="{RELS}/vmlDrawing" Target="../drawings/vmlDrawing1.vml"/>',
                      f'<Relationship Id="rId3" Type="{RELS}/comments" Target="../comments1.xml"/>')
    comments = (f'<comments xmlns="{MAIN}"><authors><author>Test author</author></authors><commentList>'
                '<comment ref="B1" authorId="0"><text><r><t>Check this value.</t></r></text></comment></commentList></comments>')
    vml = ('<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:x="urn:schemas-microsoft-com:office:excel">'
           '<v:shape id="_x0000_s1025" type="#_x0000_t202" style="position:absolute;margin-left:59.25pt;margin-top:1.5pt;width:108pt;height:59.25pt;visibility:hidden">'
           '<x:ClientData ObjectType="Note"><x:Row>0</x:Row><x:Column>1</x:Column></x:ClientData></v:shape></xml>')
    parts = {"xl/worksheets/_rels/sheet1.xml.rels": rels, "xl/comments1.xml": comments, "xl/drawings/vmlDrawing1.vml": vml}
    return book({"Links": cells}, sheet_after={"Links": after}, parts=parts,
                defaults=[("vml", "application/vnd.openxmlformats-officedocument.vmlDrawing")],
                overrides={"/xl/comments1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml"})


def defined_names():
    cells = rows([s("A1", "Net"), n("B1", 200)], [s("A2", "Rate"), n("B2", 0.2)],
                 [s("A3", "Tax"), f("B3", "Net*TaxRate", 40)], [s("A4", "Local"), f("B4", "LocalOffset+1", 6)])
    names = ('<definedNames><definedName name="Net">Names!$B$1</definedName><definedName name="TaxRate">Names!$B$2</definedName>'
             '<definedName name="LocalOffset" localSheetId="0">5</definedName></definedNames>')
    return book({"Names": cells}, workbook_after_sheets=names)


def lookup_criteria():
    cells = rows(
        [n("A1", 10), n("B1", 2), s("C1", "red"), n("D1", 10), n("E1", 20), n("F1", 30),
         f("G1", "VLOOKUP(20,A1:B3,2,FALSE)", 4)],
        [n("A2", 20), n("B2", 4), s("C2", "blue"), n("D2", 11), n("E2", 22), n("F2", 33),
         f("G2", "HLOOKUP(A2,D1:F2,2,FALSE)", 22)],
        [n("A3", 30), n("B3", 6), s("C3", "red"), f("G3", "SUMPRODUCT(A1:A3,B1:B3)", 280)],
        [f("G4", "COUNTBLANK(B1:B4)", 1)],
        [f("G5", 'AVERAGEIF(C1:C3,"red",B1:B3)', 4)],
        [f("G6", 'AVERAGEIFS(B1:B3,A1:A3,"&gt;=20",C1:C3,"red")', 6)],
        [f("G7", '_xlfn.MAXIFS(B1:B3,C1:C3,"red")', 6)],
        [f("G8", '_xlfn.MINIFS(B1:B3,C1:C3,"red")', 2)],
        [f("G9", "CHOOSE(B1,A1,A2,A3)", 20)],
        [f("G10", "OFFSET(A1,1,1)", 4)],
        [f("G11", 'INDIRECT("B2")', 4)])
    return book({"Lookup": cells})


def math_dates():
    # Excel's 1900 date system encodes 2024-02-29 as serial 45351.
    cells = rows(
        [n("A1", -7.25), '<c r="B1" t="str"><f>TEXT(A3,"0.00")</f><v>16.00</v></c>'],
        [n("A2", 2), f("B2", "VALUE(B1)", 16)],
        [n("A3", 16), f("B3", "INT(A1)", -8)],
        [n("A4", 2024), f("B4", "MOD(A1,A2)", 0.75)],
        [n("A5", 1), f("B5", "POWER(A3,A2)", 256)],
        [f("B6", "SQRT(A3)", 4)],
        [f("B7", "EDATE(DATE(A4,1,31),A5)", 45351, style=1)],
        [f("B8", "EOMONTH(DATE(A4,1,10),A5)", 45351, style=1)],
        [f("B9", 'DATEDIF(DATE(A4,1,1),B8,"D")', 59)],
        [f("B10", "WEEKDAY(B7,2)", 4)],
        [f("B11", "NETWORKDAYS(DATE(A4,2,26),B8)", 4)])
    xfs = ('<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>')
    normal = '<cellStyle name="Normal" xfId="0" builtinId="0"/>'
    return book({"Math": cells}, styles_xml=styles(xfs=xfs, cell_styles=normal))


def information_checks():
    # Formula caches are Boolean, including a false result for a supplied blank reference.
    checks = [
        ("ISBLANK(A5)", True), ("ISERR(A3)", False), ("ISERROR(A3)", True),
        ("ISEVEN(A1)", True), ("_xlfn.ISFORMULA(B1)", True), ("ISLOGICAL(A4)", True),
        ("ISNA(A3)", True), ("ISNONTEXT(A1)", True), ("ISNUMBER(A1)", True),
        ("ISODD(A1)", False), ("ISREF(A5)", True), ("ISTEXT(A2)", True),
        ("_xlfn.ISOMITTED(A5)", False)]
    inputs = {1: n("A1", 4), 2: s("A2", "word"), 3: '<c r="A3" t="e"><v>#N/A</v></c>',
              4: '<c r="A4" t="b"><v>1</v></c>'}
    cells = rows(*[[inputs.get(i, ""), f'<c r="B{i}" t="b"><f>{expr}</f><v>{int(value)}</v></c>']
                   for i, (expr, value) in enumerate(checks, 1)])
    return book({"Info": cells})


def rounding():
    checks = [
        ("ROUND(A1,0)", 6), ("ROUNDUP(A2,0)", -6), ("ROUNDDOWN(A2,0)", -5),
        ("TRUNC(A1)", 5), ("MROUND(A1,2)", 6), ("EVEN(A2)", -6), ("ODD(A1)", 7),
        ("CEILING(A1,2)", 6), ("FLOOR(A1,2)", 4),
        ("_xlfn.CEILING.MATH(A2,2)", -4), ("_xlfn.FLOOR.MATH(A2,2)", -6),
        ("_xlfn.CEILING.PRECISE(A2,2)", -4), ("_xlfn.FLOOR.PRECISE(A2,2)", -6),
        ("_xlfn.ISO.CEILING(A2,2)", -4)]
    inputs = {1: n("A1", 5.5), 2: n("A2", -5.5)}
    cells = rows(*[[inputs.get(i, ""), f(f"B{i}", expr, value)]
                   for i, (expr, value) in enumerate(checks, 1)])
    return book({"Rounding": cells})


def dynamic_arrays():
    # Deliberately stale child caches distinguish recalculation from values mode.
    cells = rows([n("A1", 3),
                  '<c r="B1" cm="1"><f t="array" ref="B1:B3">_xlfn.SEQUENCE(A1)</f><v>1</v></c>',
                  f("C1", "SUM(_xlfn.ANCHORARRAY(B1))", 6)],
                 [n("B2", 92), f("C2", "_xlfn.SINGLE(B1:B3)", 2)], [n("B3", 93)])
    metadata = (f'<metadata xmlns="{MAIN}" xmlns:xda="http://schemas.microsoft.com/office/spreadsheetml/2017/dynamicarray">'
                '<metadataTypes count="1"><metadataType name="XLDAPR" minSupportedVersion="120000" cellMeta="1"/></metadataTypes>'
                '<futureMetadata name="XLDAPR" count="1"><bk><extLst><ext uri="{bdbb8cdc-fa1e-496e-a857-3c3f30c029c3}">'
                '<xda:dynamicArrayProperties fDynamic="1" fCollapsed="0"/></ext></extLst></bk></futureMetadata>'
                '<cellMetadata count="1"><bk><rc t="1" v="0"/></bk></cellMetadata></metadata>')
    return book({"Sheet1": cells}, parts={"xl/metadata.xml": metadata},
                overrides={"/xl/metadata.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheetMetadata+xml"},
                workbook_rels=[f'<Relationship Id="rMeta" Type="{RELS}/sheetMetadata" Target="metadata.xml"/>'])


def array_and_data_table():
    cells = rows([n("A1", 1), n("B1", 2), f("C1", "A1:A3*B1:B3", 2, extra=' t="array" ref="C1:C3"')],
                 [n("A2", 3), n("B2", 4), n("C2", 12)], [n("A3", 5), n("B3", 6), n("C3", 30)],
                 [s("A5", "Input"), n("B5", 10)], [s("A6", "Result"), f("B6", "B5*2", 20)],
                 [n("A8", 1), f("B8", "", 2, extra=' t="dataTable" ref="B8:B9" dt2D="0" dtr="0" r1="B5"')],
                 [n("A9", 2), n("B9", 4)])
    return book({"Arrays": cells})


def excel_table():
    cells = rows([s("A1", "Item"), s("B1", "Amount"), s("D1", "Total")],
                 [s("A2", "Pens"), n("B2", 3), f("D2", "SUM(Sales[Amount])", 12)], [s("A3", "Ink"), n("B3", 9)])
    table = (f'<table xmlns="{MAIN}" id="1" name="Sales" displayName="Sales" ref="A1:B3" totalsRowShown="0">'
             '<autoFilter ref="A1:B3"/><tableColumns count="2"><tableColumn id="1" name="Item"/><tableColumn id="2" name="Amount"/></tableColumns>'
             '<tableStyleInfo name="TableStyleMedium2" showFirstColumn="0" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/></table>')
    rels = sheet_rels(f'<Relationship Id="rId1" Type="{RELS}/table" Target="../tables/table1.xml"/>')
    return book({"Tables": cells}, sheet_after={"Tables": '<tableParts count="1"><tablePart r:id="rId1"/></tableParts>'},
                parts={"xl/worksheets/_rels/sheet1.xml.rels": rels, "xl/tables/table1.xml": table},
                overrides={"/xl/tables/table1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml"})


def theme_colours():
    scheme = "".join(f'<a:{tag}><a:srgbClr val="{value}"/></a:{tag}>' for tag, value in (
        ("dk1", "000000"), ("lt1", "FFFFFF"), ("dk2", "44546A"), ("lt2", "E7E6E6"), ("accent1", "4472C4"), ("accent2", "ED7D31"),
        ("accent3", "A5A5A5"), ("accent4", "FFC000"), ("accent5", "5B9BD5"), ("accent6", "70AD47"), ("hlink", "0563C1"), ("folHlink", "954F72")))
    typeface = '<a:ea typeface=""/><a:cs typeface=""/>'
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    lines = "".join(f'<a:ln w="{width}">{fill}<a:prstDash val="solid"/></a:ln>' for width in (6350, 12700, 19050))
    effects = "<a:effectStyle><a:effectLst/></a:effectStyle>" * 3
    theme = ('<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Office Theme"><a:themeElements>'
             f'<a:clrScheme name="Office">{scheme}</a:clrScheme>'
             f'<a:fontScheme name="Office"><a:majorFont><a:latin typeface="Calibri Light"/>{typeface}</a:majorFont>'
             f'<a:minorFont><a:latin typeface="Calibri"/>{typeface}</a:minorFont></a:fontScheme>'
             f'<a:fmtScheme name="Office"><a:fillStyleLst>{fill * 3}</a:fillStyleLst><a:lnStyleLst>{lines}</a:lnStyleLst>'
             f'<a:effectStyleLst>{effects}</a:effectStyleLst><a:bgFillStyleLst>{fill * 3}</a:bgFillStyleLst></a:fmtScheme>'
             '</a:themeElements></a:theme>')
    fonts = ('<font><sz val="11"/><name val="Calibri"/></font>'
             '<font><b/><sz val="11"/><color theme="4"/><name val="Calibri"/></font>'
             '<font><sz val="11"/><color indexed="10"/><name val="Calibri"/></font>'
             '<font><sz val="11"/><color theme="5" tint="-0.249977111117893"/><name val="Calibri"/></font>')
    fills = ('<fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
             '<fill><patternFill patternType="solid"><fgColor theme="4" tint="0.79998168889431442"/><bgColor indexed="64"/></patternFill></fill>'
             '<fill><patternFill patternType="solid"><fgColor indexed="13"/><bgColor indexed="64"/></patternFill></fill>')
    xfs = ('<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="1" applyFont="1" applyFill="1"/>'
           '<xf numFmtId="0" fontId="2" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
           '<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/>')
    style_xfs = ('<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
                 '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" applyFont="1" applyFill="1"/>')
    cell_styles = '<cellStyle name="Normal" xfId="0" builtinId="0"/><cellStyle name="Accent Note" xfId="1"/>'
    cells = rows([s("A1", "Named style", 1), s("B1", "Indexed colours", 2), s("C1", "Tinted theme font", 3)])
    rel = f'<Relationship Id="rIdTheme" Type="{RELS}/theme" Target="theme/theme1.xml"/>'
    return book({"Colours": cells}, styles_xml=styles(fonts=fonts, fills=fills, xfs=xfs, style_xfs=style_xfs, cell_styles=cell_styles),
                workbook_rels=[rel], parts={"xl/theme/theme1.xml": theme},
                overrides={"/xl/theme/theme1.xml": "application/vnd.openxmlformats-officedocument.theme+xml"})


def strict_namespace():
    cells = rows([n("A1", 2), n("B1", 3), f("C1", "A1*B1", 6)], [s("A2", "Strict")])
    return xlsx_builder.workbook_bytes({"Strict": cells}, strict=True, timestamp=STAMP,
                                       extra_parts={"[Content_Types].xml": content_types({"/xl/worksheets/sheet1.xml": CT["sheet"]}),
                                                    "_rels/.rels": root_rels()})


def shared_formulas():
    cells = rows([n("A1", 1), n("B1", 10), f("C1", "A1+B1", 11, extra=' t="shared" ref="C1:C3" si="0"')],
                 [n("A2", 2), n("B2", 20), '<c r="C2"><f t="shared" si="0"/><v>22</v></c>'],
                 [n("A3", 3), n("B3", 30), '<c r="C3"><f t="shared" si="0"/><v>33</v></c>'])
    return book({"Shared": cells})


def error_cells():
    errors = ("#DIV/0!", "#N/A", "#NAME?", "#NULL!", "#NUM!", "#REF!", "#VALUE!")
    lines = [[f'<c r="A{i}" t="e"><v>{e}</v></c>'] for i, e in enumerate(errors, 1)]
    lines[0].append('<c r="B1" t="e"><f>1/0</f><v>#DIV/0!</v></c>')
    lines[1].append(f("B2", "B1+1", 2).replace('<c r="B2">', '<c r="B2" t="e">').replace("<v>2</v>", "<v>#DIV/0!</v>"))
    cells = rows(*lines)
    return book({"Errors": cells})


def external_and_3d_references():
    first = rows([n("A1", 1), n("B1", 2)], [f("A3", "SUM(First:Last!A1)", 3)], [f("A4", "[1]Budget!$A$1", 100)])
    middle = rows([n("A1", 2)])
    last = rows([n("A1", 0)])
    link = (f'<externalLink xmlns="{MAIN}" xmlns:r="{RELS}"><externalBook r:id="rId1"><sheetNames><sheetName val="Budget"/></sheetNames>'
            '<sheetDataSet><sheetData sheetId="0"><row r="1"><cell r="A1"><v>100</v></cell></row></sheetData></sheetDataSet></externalBook></externalLink>')
    link_rels = sheet_rels(f'<Relationship Id="rId1" Type="{RELS}/externalLinkPath" Target="Budget.xlsx" TargetMode="External"/>')
    workbook_links = '<externalReferences><externalReference r:id="rIdLink"/></externalReferences>'
    return book({"First": first, "Middle": middle, "Last": last}, workbook_after_sheets=workbook_links,
                workbook_rels=[f'<Relationship Id="rIdLink" Type="{RELS}/externalLink" Target="externalLinks/externalLink1.xml"/>'],
                parts={"xl/externalLinks/externalLink1.xml": link, "xl/externalLinks/_rels/externalLink1.xml.rels": link_rels},
                overrides={"/xl/externalLinks/externalLink1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.externalLink+xml"})


def chart_sheet():
    """One worksheet and one chart sheet (with its drawing and a minimal chart), as Excel lays them out."""
    cells = rows([s("A1", "Month"), s("B1", "Sales")], [s("A2", "Jan"), n("B2", 10)], [s("A3", "Feb"), n("B3", 14)],
                 [s("A4", "Total"), f("B4", "SUM(B2:B3)", 24)])
    drawing_ns = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
    chart_ns = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    chartsheet = (f'<chartsheet xmlns="{MAIN}" xmlns:r="{RELS}"><sheetPr/><sheetViews><sheetView workbookViewId="0"/></sheetViews>'
                  '<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/><drawing r:id="rId1"/></chartsheet>')
    drawing = (f'<xdr:wsDr xmlns:xdr="{drawing_ns}" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
               '<xdr:absoluteAnchor><xdr:pos x="0" y="0"/><xdr:ext cx="8670000" cy="6300000"/><xdr:graphicFrame macro="">'
               '<xdr:nvGraphicFramePr><xdr:cNvPr id="2" name="Chart 1"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>'
               '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="' + chart_ns + '">'
               f'<c:chart xmlns:c="{chart_ns}" xmlns:r="{RELS}" r:id="rId1"/></a:graphicData></a:graphic></xdr:graphicFrame>'
               '<xdr:clientData/></xdr:absoluteAnchor></xdr:wsDr>')
    chart = (f'<c:chartSpace xmlns:c="{chart_ns}"><c:chart><c:plotArea><c:layout/><c:barChart><c:barDir val="col"/>'
             '<c:grouping val="clustered"/><c:ser><c:idx val="0"/><c:order val="0"/><c:val><c:numRef><c:f>Data!$B$2:$B$3</c:f>'
             '</c:numRef></c:val></c:ser><c:axId val="1"/><c:axId val="2"/></c:barChart></c:plotArea></c:chart></c:chartSpace>')
    parts = {"xl/chartsheets/sheet1.xml": chartsheet,
             "xl/chartsheets/_rels/sheet1.xml.rels": sheet_rels(f'<Relationship Id="rId1" Type="{RELS}/drawing" Target="../drawings/drawing1.xml"/>'),
             "xl/drawings/drawing1.xml": drawing,
             "xl/drawings/_rels/drawing1.xml.rels": sheet_rels(f'<Relationship Id="rId1" Type="{RELS}/chart" Target="../charts/chart1.xml"/>'),
             "xl/charts/chart1.xml": chart}
    data = book({"Data": cells}, parts=parts, extra_sheets='<sheet name="Sales chart" sheetId="2" r:id="rIdChart"/>', workbook_rels=[f'<Relationship Id="rIdChart" Type="{RELS}/chartsheet" Target="chartsheets/sheet1.xml"/>'],
                overrides={"/xl/chartsheets/sheet1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.chartsheet+xml",
                           "/xl/drawings/drawing1.xml": "application/vnd.openxmlformats-officedocument.drawing+xml",
                           "/xl/charts/chart1.xml": "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"})
    return data


def ods_cell(value, style=""):
    return f'<table:table-cell office:value-type="float" office:value="{value}"{style}/>'


def ods_text(text, style=""):
    return f'<table:table-cell office:value-type="string"{style}><text:p>{text}</text:p></table:table-cell>'


def ods_merged():
    rows_ = ('<table:table-row><table:table-cell table:number-columns-spanned="3" table:number-rows-spanned="1" office:value-type="string"><text:p>Quarterly report</text:p></table:table-cell>'
             '<table:covered-table-cell/><table:covered-table-cell/></table:table-row>'
             '<table:table-row>' + ods_text("Region") + ods_cell(10) + '</table:table-row>')
    return ods_builder.workbook_bytes({"Merged": rows_}, timestamp=STAMP)


def ods_number_format():
    styles_ = ('<number:number-style style:name="NegRed"><number:text>-</number:text><number:number number:decimal-places="2" number:min-integer-digits="1" number:grouping="true"/></number:number-style>'
               '<style:style style:name="Money" style:family="table-cell" style:data-style-name="NegRed"/>')
    rows_ = '<table:table-row>' + ods_cell("-1234.5", ' table:style-name="Money"') + ods_cell(3) + '</table:table-row>'
    return ods_builder.workbook_bytes({"Formats": rows_}, styles=styles_, timestamp=STAMP)


def ods_validation():
    validations = ('<table:content-validations><table:content-validation table:name="val1" table:condition="of:cell-content-is-between(0;100)" '
                   'table:allow-empty-cell="true" table:base-cell-address="Validation.A1"><table:error-message table:display="true" table:message-type="stop" table:title="Range"><text:p>0 to 100</text:p></table:error-message>'
                   '</table:content-validation></table:content-validations>')
    rows_ = '<table:table-row>' + ods_cell(5, ' table:content-validation-name="val1"') + '</table:table-row>'
    content = (f'<office:document-content {ods_builder.NAMESPACES}><office:automatic-styles/><office:body><office:spreadsheet>{validations}'
               f'<table:table table:name="Validation">{rows_}</table:table></office:spreadsheet></office:body></office:document-content>')
    return ods_builder.workbook_bytes({}, content=content, timestamp=STAMP)


def wider_styles():
    fonts = (
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><u val="double"/><strike/><sz val="13.5"/><color rgb="FF1D4ED8"/><name val="DejaVu Sans"/></font>'
        '<font><vertAlign val="superscript"/><sz val="10.5"/><name val="Calibri"/></font>'
    )
    fills = (
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="lightGrid"><fgColor rgb="FF2563EB"/><bgColor rgb="FFEFF6FF"/></patternFill></fill>'
        '<fill><gradientFill degree="45"><stop position="0"><color rgb="FFDBEAFE"/></stop><stop position="1"><color rgb="FF93C5FD"/></stop></gradientFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF1F5F9"/></patternFill></fill>'
    )
    borders = (
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border diagonalDown="1"><left style="slantDashDot"><color rgb="FFDC2626"/></left>'
        '<right style="double"><color rgb="FF16A34A"/></right>'
        '<top style="hair"/><bottom style="mediumDashDotDot"/>'
        '<diagonal style="thin"><color rgb="FF7C3AED"/></diagonal></border>'
    )
    xfs = (
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1">'
        '<alignment horizontal="centerContinuous" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">'
        '<alignment vertical="top" indent="2" textRotation="45" shrinkToFit="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
        '<alignment horizontal="center" textRotation="255"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="0" xfId="0" applyFill="1"/>'
    )
    cols = '<cols><col min="1" max="1" width="18" customWidth="1" style="4"/></cols>'
    cells = rows(
        [s("A1", "Increment 3 Banner", 1), s("B1", "", 1)],
        [s("A2", "Pattern &amp; Borders", 2), s("B2", "STACK", 3)],
        [s("A3", "Default row")],
        attributes={3: ' s="4" customFormat="1"'},
    )
    return book({"Styles": cells}, sheet_before={"Styles": cols},
                styles_xml=styles(fonts=fonts, fills=fills, borders=borders, xfs=xfs))


def ods_wider_styles():
    draw_ns = 'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
    styles_ = (
        '<draw:gradient draw:name="G1" draw:style="linear" draw:angle="450" '
        'draw:start-color="#dbeafe" draw:end-color="#93c5fd"/>'
        '<style:style style:name="SGrad" style:family="table-cell">'
        '<style:table-cell-properties draw:fill="gradient" draw:fill-gradient-name="G1" '
        'style:vertical-align="middle" style:diagonal-tl-br="0.06pt solid #7c3aed"/>'
        '<style:text-properties fo:font-size="13.5pt" fo:font-weight="bold" '
        'style:text-underline-type="double" style:text-underline-style="solid" '
        'style:text-line-through-style="solid" style:text-position="super 58%"/>'
        '</style:style>'
        '<style:style style:name="SRot" style:family="table-cell">'
        '<style:table-cell-properties style:rotation-angle="45" style:shrink-to-fit="true" '
        'fo:border-left="0.06pt dashed #dc2626" fo:border-right="0.06pt double #16a34a"/>'
        '<style:paragraph-properties fo:margin-left="20pt"/>'
        '</style:style>'
        '<style:style style:name="SDef" style:family="table-cell">'
        '<style:table-cell-properties fo:background-color="#f1f5f9"/>'
        '</style:style>'
    )
    rows_ = (
        '<table:table-column table:default-cell-style-name="SDef"/>'
        '<table:table-column/>'
        '<table:table-row>' + ods_text("Gradient Header", ' table:style-name="SGrad"') + ods_text("Rotated", ' table:style-name="SRot"') + '</table:table-row>'
    )
    content = (
        f'<office:document-content {ods_builder.NAMESPACES} {draw_ns}>'
        f'<office:automatic-styles>{styles_}</office:automatic-styles>'
        f'<office:body><office:spreadsheet><table:table table:name="Styles">{rows_}</table:table>'
        f'</office:spreadsheet></office:body></office:document-content>'
    )
    return ods_builder.workbook_bytes({}, content=content, timestamp=STAMP)


def ods_formula_reach():
    rows_ = (
        '<table:table-row>' + ods_text("Item") + ods_text("Amount") + '</table:table-row>'
        '<table:table-row>' + ods_text("Pens") + '<table:table-cell office:value-type="float" office:value="10"><text:p>10</text:p></table:table-cell></table:table-row>'
        '<table:table-row>' + ods_text("Ink") + '<table:table-cell office:value-type="float" office:value="20"><text:p>20</text:p></table:table-cell></table:table-row>'
        '<table:table-row>'
        '<table:table-cell office:value-type="string" calcext:value-type="error" office:string-value="#N/A"><text:p>#N/A</text:p></table:table-cell>'
        '<table:table-cell office:value-type="float" office:value="99" table:formula="of:=IFERROR([.A4];99)"><text:p>99</text:p></table:table-cell>'
        '</table:table-row>'
        '<table:table-row>'
        '<table:table-cell office:value-type="float" office:value="30" table:formula="of:=SUM(Amounts)"><text:p>30</text:p></table:table-cell>'
        '<table:table-cell office:value-type="float" office:value="6" table:formula="of:=SUM(Amounts)*TaxRate"><text:p>6</text:p></table:table-cell>'
        '</table:table-row>'
    )
    named = (
        '<table:named-expressions>'
        '<table:named-range table:name="Amounts" table:base-cell-address="$Data.$A$1" table:cell-range-address="$Data.$B$2:$Data.$B$3"/>'
        '<table:named-expression table:name="TaxRate" table:base-cell-address="$Data.$A$1" table:expression="of:=0.2"/>'
        '</table:named-expressions>'
    )
    db_ranges = (
        '<table:database-ranges>'
        '<table:database-range table:name="Sales" table:target-range-address="$Data.$A$1:$Data.$B$3" table:display-filter-buttons="true"/>'
        '</table:database-ranges>'
    )
    content = (
        f'<office:document-content {ods_builder.NAMESPACES}>'
        f'<office:body><office:spreadsheet>'
        f'<table:table table:name="Data">{rows_}</table:table>'
        f'{named}{db_ranges}'
        f'</office:spreadsheet></office:body></office:document-content>'
    )
    return ods_builder.workbook_bytes({}, content=content, timestamp=STAMP)


def attachments_rich_threaded():
    """Shared & inline rich text, threaded comments + persons + legacy fallback dedup, and external/internal hyperlinks."""
    threaded_ns = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"
    threaded_rel = "http://schemas.microsoft.com/office/2017/10/relationships/threadedComment"
    person_rel = "http://schemas.microsoft.com/office/2017/10/relationships/person"
    sst = (
        f'<sst xmlns="{MAIN}" count="2" uniqueCount="2">'
        '<si>'
        '<r><rPr><b/><rFont val="Georgia"/><sz val="12.5"/><color rgb="FF1E40AF"/></rPr><t>Bold</t></r>'
        '<r><t xml:space="preserve"> </t></r>'
        '<r><rPr><i/><u val="double"/><strike/></rPr><t>Italic</t></r>'
        '<r><t xml:space="preserve"> </t></r>'
        '<r><rPr><vertAlign val="superscript"/><color rgb="FF047857"/></rPr><t>Super</t></r>'
        '</si>'
        '<si><t>Project Docs</t></si>'
        '</sst>'
    )
    cells_main = rows(
        [
            '<c r="A1" t="s"><v>0</v></c>',
            '<c r="B1" t="inlineStr"><is>'
            '<r><rPr><b/><i/><u/><color rgb="FF991B1B"/></rPr><t>Inline</t></r>'
            '<r><t xml:space="preserve"> </t></r>'
            '<r><rPr><b val="0"/><vertAlign val="subscript"/></rPr><t>Sub</t></r>'
            '</is></c>',
            '<c r="C1" t="s"><v>1</v></c>',
            s("D1", "Go Summary"),
        ],
        [n("A2", 10), n("B2", 20), f("C2", "SUM(A2:B2)", 30)],
    )
    cells_summary = rows([s("A1", "Summary Total"), n("B1", 42)])
    after = (
        '<hyperlinks>'
        '<hyperlink ref="C1" r:id="rIdHl1" display="Project Docs" tooltip="Open documentation"/>'
        '<hyperlink ref="D1" location="Summary!A1" tooltip="Jump to Summary"/>'
        '</hyperlinks>'
        '<legacyDrawing r:id="rIdVml"/>'
    )
    rels = sheet_rels(
        f'<Relationship Id="rIdHl1" Type="{RELS}/hyperlink" Target="https://example.com/docs" TargetMode="External"/>',
        f'<Relationship Id="rIdVml" Type="{RELS}/vmlDrawing" Target="../drawings/vmlDrawing1.vml"/>',
        f'<Relationship Id="rIdCm" Type="{RELS}/comments" Target="../comments1.xml"/>',
        f'<Relationship Id="rIdTc" Type="{threaded_rel}" Target="../threadedComments/threadedComment1.xml"/>',
    )
    persons = (
        f'<personList xmlns="{threaded_ns}">'
        '<person displayName="Alice" id="{11111111-1111-4111-8111-111111111111}" userId="alice" providerId="None"/>'
        '<person displayName="Bob" id="{22222222-2222-4222-8222-222222222222}" userId="bob" providerId="None"/>'
        '</personList>'
    )
    threaded = (
        f'<ThreadedComments xmlns="{threaded_ns}">'
        '<threadedComment ref="A1" dT="2026-12-09T10:00:00Z" '
        'personId="{11111111-1111-4111-8111-111111111111}" '
        'id="{AAAAAAAA-1111-4111-8111-111111111111}" done="1">'
        '<text>Initial review</text></threadedComment>'
        '<threadedComment ref="A1" dT="2026-12-09T11:30:00Z" '
        'personId="{22222222-2222-4222-8222-222222222222}" '
        'id="{BBBBBBBB-2222-4222-8222-222222222222}" '
        'parentId="{AAAAAAAA-1111-4111-8111-111111111111}">'
        '<text>Verified and resolved</text></threadedComment>'
        '</ThreadedComments>'
    )
    comments = (
        f'<comments xmlns="{MAIN}"><authors><author>tc={{AAAAAAAA}}</author><author>Carol</author></authors><commentList>'
        '<comment ref="A1" authorId="0"><text><t>[Threaded comment]\n\nFallback note</t></text></comment>'
        '<comment ref="B1" authorId="1"><text><r><t>Legacy review note.</t></r></text></comment>'
        '</commentList></comments>'
    )
    vml = (
        '<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:x="urn:schemas-microsoft-com:office:excel">'
        '<v:shape id="_x0000_s1025" type="#_x0000_t202" style="position:absolute;visibility:hidden">'
        '<x:ClientData ObjectType="Note"><x:Row>0</x:Row><x:Column>0</x:Column></x:ClientData></v:shape>'
        '<v:shape id="_x0000_s1026" type="#_x0000_t202" style="position:absolute;visibility:hidden">'
        '<x:ClientData ObjectType="Note"><x:Row>0</x:Row><x:Column>1</x:Column></x:ClientData></v:shape></xml>'
    )
    wb_rels = [
        f'<Relationship Id="rIdSst" Type="{RELS}/sharedStrings" Target="sharedStrings.xml"/>',
        f'<Relationship Id="rIdPersons" Type="{person_rel}" Target="persons/person.xml"/>',
    ]
    parts = {
        "xl/sharedStrings.xml": sst,
        "xl/persons/person.xml": persons,
        "xl/worksheets/_rels/sheet1.xml.rels": rels,
        "xl/comments1.xml": comments,
        "xl/threadedComments/threadedComment1.xml": threaded,
        "xl/drawings/vmlDrawing1.vml": vml,
    }
    overrides = {
        "/xl/sharedStrings.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml",
        "/xl/comments1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml",
        "/xl/threadedComments/threadedComment1.xml": "application/vnd.ms-excel.threadedcomments+xml",
        "/xl/persons/person.xml": "application/vnd.ms-excel.person+xml",
    }
    return book(
        {"Attachments": cells_main, "Summary": cells_summary},
        sheet_after={"Attachments": after},
        workbook_rels=wb_rels,
        parts=parts,
        defaults=[("vml", "application/vnd.openxmlformats-officedocument.vmlDrawing")],
        overrides=overrides,
    )


def ods_attachments():
    """ODF hyperlinks (external & internal #Sheet2.A1), annotations (creator/date/text), and rich-text spans."""
    extra_ns = 'xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:dc="http://purl.org/dc/elements/1.1/"'
    text_styles = (
        '<style:style style:name="T_rich" style:family="text">'
        '<style:text-properties fo:font-weight="bold" fo:font-style="italic" '
        'fo:font-family="Georgia" fo:font-size="12.5pt" fo:color="#1e40af" '
        'style:text-underline-style="solid" style:text-underline-type="double" '
        'style:text-line-through-style="solid" style:text-position="super 58%"/>'
        '</style:style>'
        '<style:style style:name="T_sub" style:family="text">'
        '<style:text-properties fo:font-weight="normal" fo:color="#047857" style:text-position="sub 58%"/>'
        '</style:style>'
    )
    sheet1_rows = (
        '<table:table-row>'
        '<table:table-cell office:value-type="string" office:string-value="Project Docs">'
        '<office:annotation office:resolved="true">'
        '<dc:creator>Alice</dc:creator><dc:date>2026-12-09T12:00:00Z</dc:date>'
        '<text:p>Verified link and formatting.</text:p>'
        '</office:annotation>'
        '<text:p><text:a xlink:href="https://example.com/" office:title="Project site">'
        '<text:span text:style-name="T_rich">Project</text:span> '
        '<text:span text:style-name="T_sub">Docs</text:span>'
        '</text:a></text:p>'
        '</table:table-cell>'
        '<table:table-cell office:value-type="string" office:string-value="Jump">'
        '<text:p><text:a xlink:href="#Sheet2.A1" office:title="Go to Sheet2">Jump</text:a></text:p>'
        '</table:table-cell>'
        '</table:table-row>'
        '<table:table-row>'
        '<table:table-cell office:value-type="float" office:value="42">'
        '<office:annotation>'
        '<dc:creator>Bob</dc:creator><dc:date>2026-12-09T13:15:00Z</dc:date>'
        '<text:p>Check figure.</text:p>'
        '</office:annotation>'
        '<text:p>42</text:p>'
        '</table:table-cell>'
        '</table:table-row>'
    )
    sheet2_rows = '<table:table-row>' + ods_text("Target cell") + ods_cell(100) + '</table:table-row>'
    content = (
        f'<office:document-content {ods_builder.NAMESPACES} {extra_ns}>'
        f'<office:automatic-styles>{text_styles}</office:automatic-styles>'
        '<office:body><office:spreadsheet>'
        f'<table:table table:name="Sheet1">{sheet1_rows}</table:table>'
        f'<table:table table:name="Sheet2">{sheet2_rows}</table:table>'
        '</office:spreadsheet></office:body></office:document-content>'
    )
    return ods_builder.workbook_bytes({}, content=content, timestamp=STAMP)


def validation_expressions():
    after = (
        '<dataValidations count="3">'
        '<dataValidation type="custom" sqref="B2:B5 B7"><formula1>B2&gt;$A2</formula1></dataValidation>'
        '<dataValidation type="date" operator="greaterThanOrEqual" sqref="C2:C5"><formula1>45658</formula1></dataValidation>'
        '<dataValidation type="time" operator="lessThan" sqref="D2:D5"><formula1>0.5</formula1></dataValidation>'
        '</dataValidations>'
        '<extLst xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main" '
        'xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">'
        '<ext uri="{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}"><x14:dataValidations count="1">'
        '<x14:dataValidation type="list"><x14:formula1><xm:f>Lists!$A$1:$A$2</xm:f></x14:formula1>'
        '<xm:sqref>E2:E5</xm:sqref></x14:dataValidation></x14:dataValidations></ext></extLst>'
    )
    return book({"Validation": rows([s("A1", "Low")], [n("A2", 10), n("B2", 11)]),
                 "Lists": rows([s("A1", "Open")], [s("A2", "Closed")])},
                sheet_after={"Validation": after})


def ods_validation_spans():
    content = (
        f'<office:document-content {ods_builder.NAMESPACES}><office:automatic-styles/>'
        '<office:body><office:spreadsheet><table:content-validations>'
        '<table:content-validation table:name="hint"><table:help-message table:display="true">'
        '<text:p>Enter a count</text:p></table:help-message></table:content-validation>'
        '<table:content-validation table:name="positive" table:base-cell-address="Validation.B1" '
        'table:condition="of:is-true-formula([.B1]&gt;[.A1])"/>'
        '<table:content-validation table:name="choices" table:condition="of:cell-content-is-in-list(&quot;A&quot;;&quot;B&quot;)"/>'
        '</table:content-validations><table:table table:name="Validation">'
        '<table:table-row table:number-rows-repeated="5000">'
        '<table:table-cell table:content-validation-name="hint"/>'
        '<table:table-cell table:content-validation-name="positive"/>'
        '<table:table-cell table:content-validation-name="choices" table:number-columns-repeated="2"/>'
        '</table:table-row></table:table></office:spreadsheet></office:body></office:document-content>'
    )
    return ods_builder.workbook_bytes({}, content=content, timestamp=STAMP)


def ods_conditional():
    content = (
        f'<office:document-content {ods_builder.NAMESPACES}><office:automatic-styles>'
        '<style:style style:name="High" style:family="table-cell">'
        '<style:table-cell-properties fo:background-color="#ffc7ce"/>'
        '<style:text-properties fo:color="#9c0006" fo:font-weight="bold"/></style:style>'
        '</office:automatic-styles><office:body><office:spreadsheet><table:table table:name="Rules">'
        + "".join("<table:table-row>"+ods_cell(a)+ods_cell(b)+"</table:table-row>"
                  for b,a in enumerate((5,50,500),1)) +
        '<calcext:conditional-formats xmlns:calcext="urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0">'
        '<calcext:conditional-format calcext:target-range-address="Rules.A1:Rules.A3">'
        '<calcext:condition calcext:apply-style-name="High" calcext:value="&gt;100"/></calcext:conditional-format>'
        '<calcext:conditional-format calcext:target-range-address="Rules.B1:Rules.B3"><calcext:color-scale>'
        '<calcext:color-scale-entry calcext:type="minimum" calcext:color="#ffffff"/>'
        '<calcext:color-scale-entry calcext:type="maximum" calcext:color="#63be7b"/>'
        '</calcext:color-scale></calcext:conditional-format></calcext:conditional-formats>'
        '</table:table></office:spreadsheet></office:body></office:document-content>')
    return ods_builder.workbook_bytes({},content=content,timestamp=STAMP)


def unsupported_conditional():
    return book({"Rules":rows([n("A1",1)])},sheet_after={"Rules":
        '<conditionalFormatting sqref="A1"><cfRule type="iconSet" priority="1">'
        '<iconSet iconSet="3Stars"><cfvo type="percent" val="0"/><cfvo type="percent" val="33"/>'
        '<cfvo type="percent" val="67"/></iconSet></cfRule></conditionalFormatting>'})


FILES = {
    "information.xlsx": information_checks, "rounding.xlsx": rounding,
    "lookup-criteria.xlsx": lookup_criteria, "math-dates.xlsx": math_dates,
    "dynamic-arrays.xlsx": dynamic_arrays,
    "conditional-formatting.ods": ods_conditional, "conditional-unsupported.xlsx": unsupported_conditional,
    "validation-expressions.xlsx": validation_expressions, "validation-spans.ods": ods_validation_spans,
    "merged-cells.xlsx": merged_cells, "layout-hidden-frozen.xlsx": layout, "number-formats.xlsx": number_formats,
    "conditional-formatting.xlsx": conditional_formatting, "data-validation.xlsx": data_validation,
    "hyperlink-comment.xlsx": hyperlink_and_comment, "defined-names.xlsx": defined_names,
    "array-data-table.xlsx": array_and_data_table, "excel-table.xlsx": excel_table, "theme-colours.xlsx": theme_colours,
    "strict-namespace.xlsx": strict_namespace, "shared-formulas.xlsx": shared_formulas, "error-cells.xlsx": error_cells,
    "external-3d-references.xlsx": external_and_3d_references, "chart-sheet.xlsx": chart_sheet,
    "wider-styles.xlsx": wider_styles, "attachments-rich-threaded.xlsx": attachments_rich_threaded,
    "merged-cells.ods": ods_merged, "number-format.ods": ods_number_format, "data-validation.ods": ods_validation,
    "wider-styles.ods": ods_wider_styles, "formula-reach.ods": ods_formula_reach,
    "attachments.ods": ods_attachments}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent), help="directory to write the workbooks into")
    parser.add_argument("--check", action="store_true", help="compare with the files on disk instead of writing")
    arguments = parser.parse_args(argv)
    target, stale = Path(arguments.out), []
    for name, build in FILES.items():
        data = build()
        path = target / name
        if arguments.check:
            if not path.is_file() or path.read_bytes() != data: stale.append(name)
        else:
            path.write_bytes(data)
    if stale:
        print("Differs from the generator: " + ", ".join(stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
