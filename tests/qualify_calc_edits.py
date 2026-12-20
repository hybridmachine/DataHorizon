# SPDX-License-Identifier: GPL-3.0-only
"""Exercise live recalculation and print visual checks in headless Calc.

PYTHONPATH=service python3 tests/qualify_calc_edits.py --soffice PATH --output NEW_DIRECTORY
Only synthetic streamed exports enter Calc. The application macro lives in a disposable profile.
"""
import argparse
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

from datahorizon.client import LocalService

FORMATS = ("ods", "xlsx")


def export_pair(book, work, name):
    for fmt in FORMATS:
        book.export_spreadsheet_file(work / f"{name}.{fmt}")


def formula_examples(book, work):
    book.apply("edit", cells=[dict(row=r, col=c, source=v) for r, c, v in [
        (1, 1, "1"), (1, 2, "2"), (2, 1, "3"), (2, 2, "4"), (3, 1, "5"), (3, 2, "6"),
        (4, 1, "2024"), (7, 2, "=EDATE(DATE(A4,1,31),1)"), (8, 2, "=EOMONTH(DATE(A4,1,10),1)"),
        (12, 2, "=ISBLANK(A5)"), (13, 2, "=ISOMITTED(A5)")]])
    book.set_fixed_array(1, 3, 3, 3, "=A1:A3*B1:B3")
    export_pair(book, work, "edits")
    for stage, values in [("before", [2, 12, 30, "2024-02-29", "2024-02-29", True, False]),
                          ("after", [8, 28, 30, "2023-02-28", "2023-02-28", False, False])]:
        if stage == "after":
            book.apply("edit", cells=[dict(row=r, col=1, source=v)
                                      for r, v in [(1, "4"), (2, "7"), (4, "2023"), (5, "1")]])
        cells = {(c["row"], c["col"]): c["value"] for c in book.read()["cells"]}
        actual = [cells[r, c] for r, c in [(1, 3), (2, 3), (3, 3), (7, 2), (8, 2), (12, 2), (13, 2)]]
        if actual != values or any(type(v) is not bool for v in actual[-2:]):
            raise AssertionError(f"Unexpected managed results {stage} edits: {actual}")


def visual_example(book, work):
    rows = [("Product", "Units", "Price"), ("Pen", "2", "10"), ("Pad", "4", "20"),
            ("Folder", "6", "30"), (), (), ("Project site",), ("Review",)]
    book.apply("edit", cells=[dict(row=r, col=c, source=v) for r, row in enumerate(rows, 1)
                              for c, v in enumerate(row, 1)])
    book.set_hyperlink(7, 1, "https://example.com/")
    book.add_comment(8, 1, "Check this value.", author="Test author")
    book.set_validation([[2, 1, 5, 1]], "list", formula1="Pen,Pad,Folder")
    book.set_validation([[2, 2, 5, 2]], "whole", operator="between", formula1="0", formula2="100")
    book.set_conditional_format([[2, 2, 4, 2]], "cellIs", operator="greaterThan",
                                formula1="5", style={"bold": True, "background": "#ffc7ce"})
    book.set_conditional_format([[2, 3, 4, 3]], "colorScale", colors=["#ffffff", "#63be7b"])
    spec = book.suggest_chart(r1=1, c1=1, r2=4, c2=2, type="column")["spec"]
    book.create_chart(spec, anchor={"row": 10, "col": 1}, size={"width": 380, "height": 225})
    export_pair(book, work, "visual")


# Run inside Calc to change the imported model, force calculation and inspect
# live values. Print invalid-value circles without opening a desktop window.
BASIC = """
Sub Main
Dim args(0) As New com.sun.star.beans.PropertyValue
Open ConvertFromURL("WORK/results.txt") For Output As #1
On Error Goto Fail
For Each fmt In Array("ods", "xlsx")
    args(0).Name = "Hidden"
    args(0).Value = True
    d = StarDesktop.loadComponentFromURL("WORK/edits." & fmt, "_blank", 0, args())
    s = d.Sheets.getByIndex(0)
    For Each stage In Array("before", "after")
        If stage = "after" Then
            s.getCellRangeByName("A1").Value = 4
            s.getCellRangeByName("A2").Value = 7
            s.getCellRangeByName("A4").Value = 2023
            s.getCellRangeByName("A5").Value = 1
        End If
        d.calculateAll()
        line = fmt & " " & stage
        For Each ref In Array("C1", "C2", "C3", "B7", "B8")
            c = s.getCellRangeByName(ref)
            line = line & " " & CStr(c.Value)
        Next ref
        For Each ref In Array("B12", "B13")
            line = line & " " & s.getCellRangeByName(ref).String
        Next ref
        Print #1, line
    Next stage
    d.close(True)
    d = StarDesktop.loadComponentFromURL("WORK/visual." & fmt, "_blank", 0, args())
    s = d.Sheets.getByIndex(0)
    s.getCellRangeByName("A5").String = "Other"
    s.getCellRangeByName("B5").Value = 101
    helper = CreateUnoService("com.sun.star.frame.DispatchHelper")
    helper.executeDispatch(d.CurrentController.Frame, ".uno:ShowInvalid", "", 0, Array())
    ' Force lazy VML note loading, then hide the callout so it won't cover the chart.
    note = s.getCellRangeByName("A8").Annotation
    note.IsVisible = True
    note.IsVisible = False
    style = d.StyleFamilies.getByName("PageStyles").getByName(s.PageStyle)
    style.PrintAnnotations = True
    args(0).Name = "FilterName"
    args(0).Value = "calc_pdf_Export"
    d.storeToURL("WORK/" & fmt & ".pdf", args())
    d.close(True)
Next fmt
Close #1
Exit Sub
Fail:
Print #1, Error$ & Str(Err)
Close #1
End Sub
"""


def run(soffice, output):
    with TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        with LocalService() as client:
            for name, populate in [("edits", formula_examples), ("visual", visual_example)]:
                with client.open(work / (name + ".dhwb"), create=True) as book:
                    populate(book, work)
        profile = work / "profile"
        command = [soffice, "-env:UserInstallation=" + profile.as_uri(), "--headless"]
        # Initialize Calc's local Standard library. No document macros are needed.
        subprocess.run(command + ["--convert-to", "pdf", "--outdir", str(work), str(work / "visual.xlsx")],
                       check=True, timeout=60)
        module = profile / "user/basic/Standard/Module1.xba"
        module.write_text('<script:module xmlns:script="http://openoffice.org/2000/script" '
                          'script:name="Module1" script:language="StarBasic">'
                          + escape(BASIC.replace("WORK", work.as_uri())) + '</script:module>', encoding="utf-8")
        subprocess.run(command + ["macro:///Standard.Module1.Main()"], check=True, timeout=60)
        lines = (work / "results.txt").read_text().splitlines()
        expected = ["ods before 2 12 30 45351 45351 1 #NAME?", "ods after 8 28 30 44985 44985 0 #NAME?",
                    "xlsx before 2 12 30 45351 45351 TRUE #NAME?", "xlsx after 8 28 30 44985 44985 FALSE #NAME?"]
        output.mkdir()
        for path in ("results.txt", "ods.pdf", "xlsx.pdf"):
            shutil.copyfile(work / path, output / path)
        if lines != expected:
            raise AssertionError(f"Calc results changed: {lines}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soffice", default="soffice")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.soffice, args.output)
