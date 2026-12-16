# SPDX-License-Identifier: GPL-3.0-only
"""Check edited DataHorizon exports using a separately installed headless LibreOffice Calc.

PYTHONPATH=service python3 tests/qualify_calc_interchange.py [--soffice PATH] [--output PATH]
Only the checked-in test cases below are opened. The profile and all transfers are temporary.
"""
import argparse
import base64
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from datahorizon.client import LocalService
from formula_scorecard import ROOT, census, load_provenance, score

# The edits make the expected answers different from the input caches.
CASES = {
    "calendar": ("Calendar", [(1, 1, 2024), (2, 1, 2), (3, 1, -3.5)]),
    "lookup-criteria": ("Lookup", [(2, 2, 8), (3, 2, 12), (2, 5, 42), (4, 2, 1)]),
    "math-dates": ("Math", [(1, 1, -3.5), (3, 1, 25), (4, 1, 2023)]),
    "rounding": ("Rounding", [(1, 1, 7.5), (2, 1, -7.5)]),
    "matrix": ("Arrays", [(1, 1, 4), (2, 1, 7)]),
    "hyperlink-comment": ("Links", []),
    "conditional-formatting": ("Rules", []),
    "data-validation": ("Validation", []),
}


def coordinates(positions):
    return {(p.sheet, p.row, p.col) for p in positions}


def check_saved_features(name, path):
    """Inspect Calc's own XLSX output independently of DataHorizon's readers."""
    with ZipFile(path) as archive:
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        if name == "matrix":
            anchor = sheet.find(".//{*}c[@r='C1']/{*}f")
            values = [float(sheet.findtext(f".//{{*}}c[@r='C{r}']/{{*}}v")) for r in (1, 2, 3)]
            if anchor.get("ref") != "C1:C3" or anchor.get("t") != "array" or values != [8, 28, 30]:
                raise AssertionError(f"Changed matrix in {path.name}")
            return dict(matrix=values)
        if name == "hyperlink-comment":
            link = sheet.find(".//{*}hyperlink[@ref='A1']")
            rels = ET.fromstring(archive.read("xl/worksheets/_rels/sheet1.xml.rels"))
            comments = ET.fromstring(archive.read("xl/comments1.xml"))
            note = comments.find(".//{*}comment[@ref='B1']/{*}text")
            if link is None or note is None:
                raise AssertionError(f"Missing link or comment in {path.name}")
            rid = link.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            target, = [r.get("Target") for r in rels if r.get("Id") == rid and r.get("TargetMode") == "External"]
            if (link.get("display"), target, "".join(note.itertext())) != (
                    "Project site", "https://example.com/", "Check this value."):
                raise AssertionError(f"Changed link or comment in {path.name}")
            return dict(link="A1", comment="B1")
        if name == "data-validation":
            rules = [(r.get("sqref"), r.get("type"), r.findtext("{*}formula1")) for r in sheet.findall(".//{*}dataValidation")]
            if sorted(rules) != [("A2:A10", "list", '"Open,Closed,Pending"'), ("B2:B10", "whole", "0")]:
                raise AssertionError(f"Changed validation in {path.name}")
            if sheet.findtext(".//{*}dataValidation[@type='whole']/{*}formula2") != "100":
                raise AssertionError(f"Lost upper bound in {path.name}")
            return dict(validation=["list", "whole"])
        if name == "conditional-formatting":
            rule = sheet.find(".//{*}conditionalFormatting[@sqref='A1:A3']/{*}cfRule")
            scale = sheet.findall(".//{*}conditionalFormatting[@sqref='B1:B3']/{*}cfRule/{*}colorScale/{*}color")
            if (rule is None or rule.get("operator") != "greaterThan" or rule.findtext("{*}formula") != "100"
                    or [c.get("rgb") for c in scale] != ["FFFFFFFF", "FF63BE7B"]):
                raise AssertionError(f"Changed conditional formats in {path.name}")
            return dict(conditional_formats=["cellIs", "colorScale"])
    return {}


def qualify(soffice):
    hashes = {entry["file"]: entry["sha256"] for entry in load_provenance()}
    results = {}
    with TemporaryDirectory() as directory, LocalService() as client, ExitStack() as books:
        work = Path(directory).resolve()
        converted = work / "saved"
        converted.mkdir()
        command = [soffice, "-env:UserInstallation=" + (work / "profile").as_uri(), "--headless"]
        version = subprocess.run(command + ["--version"], check=True, capture_output=True,
                                 text=True, timeout=30).stdout.strip()
        targets = {}
        for name, (sheet, edits) in CASES.items():
            relative = f"tests/fixtures/corpus/calc-{name}.ods"
            seed = ROOT / relative
            if hashlib.sha256(seed.read_bytes()).hexdigest() != hashes[relative]:
                raise ValueError(f"Unexpected workbook digest for {relative}")
            source = census(seed)
            summary = client.prepare_spreadsheet_file(seed, mode="mixed", local=True)
            book = books.enter_context(client.open(work / (name + ".dhwb"), create=True))
            book.import_staged(summary)
            changed = 0
            if edits:
                book.apply("edit", sheet=sheet, cells=[dict(row=r, col=c, source=str(v)) for r, c, v in edits])
                changed = score(book, source)["caches"].get("different", 0)
                if not changed:
                    raise AssertionError(f"Edit had no effect for {name}")
            for fmt in ("ods", "xlsx"):
                for route in ("bounded", "streamed"):
                    path = work / f"{name}-{fmt}-{route}.{fmt}"
                    if route == "streamed":
                        book.export_spreadsheet_file(path)
                    else:
                        response = book.export_spreadsheet(fmt, scope="workbook", mode="formulas")
                        path.write_bytes(base64.b64decode(response["file_base64"], validate=True))
                    if coordinates(census(path)) != coordinates(source):
                        raise AssertionError(f"Export changed formula positions for {path.name}")
                    targets[path] = book, source, changed, name

        # Use a common result format so both input formats have typed XLSX caches.
        subprocess.run(command + ["--convert-to", "xlsx", "--outdir", str(converted), *map(str, targets)],
                       check=True, timeout=120, stdout=subprocess.PIPE)
        for path, (book, source, changed, name) in targets.items():
            saved = converted / (path.stem + ".xlsx")
            positions = census(saved)
            if coordinates(source) != coordinates(positions):
                raise AssertionError(f"Calc changed formula positions for {path.name}")
            results[path.name] = check_saved_features(name, saved)
            if positions:
                measured = score(book, positions)
                results[path.name].update(formulas=len(positions), changed_from_seed=changed,
                                          caches=measured["caches"], issues=measured["issues"])
    return dict(producer=version, exports=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soffice", default="soffice")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = qualify(args.soffice)
    text = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return int(any(not r or ("formulas" in r and r["caches"] != {"matched": r["formulas"]})
                   for r in result["exports"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
