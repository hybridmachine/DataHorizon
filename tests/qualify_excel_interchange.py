# SPDX-License-Identifier: GPL-3.0-only
"""Prepare and inspect the Windows Excel handoff. See docs/design/excel-interchange.md."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from datahorizon.client import APIError, LocalService

MODES = ("formulas", "mixed", "values")
FEATURES = {
    "D2": "name", "E2": "table", "F2": "fixed array", "F3": "fixed array",
    "J2": "dynamic array", "J3": "dynamic array", "G2": "date", "K2": "day",
}
ANCHORS = {"D2", "E2", "F2", "J2", "K2"}


def expected(quantity, mode):
    n = 2 if mode == "values" else quantity
    return {"B2": quantity, "D2": n+3, "E2": n+3, "F2": n*2, "F3": 6,
            "J2": n, "J3": n+1, "K2": 29}


def seed(client, path):
    with TemporaryDirectory() as temp, client.open(Path(temp)/"seed.dhwb", create=True) as book:
        book.apply("edit", cells=[
            dict(row=1, col=1, source="Item", style={"bold": True}),
            dict(row=1, col=2, source="Qty"),
            dict(row=2, col=1, source="Pen"), dict(row=2, col=2, source="2"),
            dict(row=3, col=1, source="Pad"), dict(row=3, col=2, source="3"),
            dict(row=2, col=7, source="2024-02-29", kind="date", style={"format": "date_dmy"}),
            dict(row=2, col=8, source="Project site"), dict(row=2, col=9, source="Review"),
        ])
        book.save_name("Quantities", "Sheet1!B2:B3")
        book.save_sheet_table("Sales", r1=1, c1=1, r2=3, c2=2)
        book.set(2, 4, "=SUM(Quantities)")
        book.set(2, 5, "=SUM(Sales[Qty])")
        book.set_fixed_array(2, 6, 3, 6, "=B2:B3*2")
        book.set(2, 10, "=SEQUENCE(2,1,B2)")
        book.set(2, 11, "=DAY(G2)")
        book.set_hyperlink(2, 8, "https://example.com/")
        book.add_comment(2, 9, "Check quantity.", author="Fixture")
        book.set_validation([[2, 2, 3, 2]], "whole", operator="between", formula1="0", formula2="10")
        book.set_conditional_format([[2, 2, 3, 2]], "cellIs", operator="greaterThan",
                                    formula1="3", style={"bold": True})
        # Keep the date and link legible and the input cells accessible in Excel.
        book.set_presentation({"column_ranges": [[6, 7, 128]]})
        chart = book.suggest_chart("Sheet1", r1=1, c1=1, r2=3, c2=2, type="column")
        book.create_chart(chart["spec"], anchor={"row": 5, "col": 1})
        return book.export_spreadsheet_file(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as output:
        json.dump(data, output, indent=2, sort_keys=True, allow_nan=False)
        output.write("\n")


def differences(stage, expected_data, actual):
    return [dict(stage=stage, location="Sheet1!" + ref, feature=FEATURES.get(ref, "input"),
                 expected=value, actual=actual.get(ref))
            for ref, value in expected_data.items()
            if actual.get(ref) != value or isinstance(actual.get(ref), bool)]


def managed_cells(book):
    cells = book.read(r2=3, c2=11)["cells"]
    return {chr(64 + c["col"]) + str(c["row"]): c.get("value") for c in cells}


def transfer(client, source, directory):
    """Keep complete conversion entries, including cell samples, beside each measurement."""
    record = dict(source_sha256=digest(source), modes={}, discrepancies=[])
    for mode in MODES:
        row = record["modes"][mode] = {}
        try:
            summary = client.prepare_spreadsheet_file(source, mode=mode, local=True)
        except APIError as error:
            record["discrepancies"].append(dict(stage=mode, feature="import", location="workbook", actual=error.body))
            continue
        row["import"] = summary["report_entries"]
        if not summary["can_import"]:
            record["discrepancies"].append(dict(stage=mode, feature="import", location="workbook",
                                                actual=summary.get("issues", [])))
            continue
        with TemporaryDirectory() as temp, client.open(Path(temp)/"import.dhwb", create=True) as book:
            book.import_staged(summary)
            for phase, quantity in (("imported", 2), ("edited", 4)):
                if phase == "edited":
                    book.set(2, 2, str(quantity))
                row[phase] = managed_cells(book)
                wanted = dict(expected(quantity, mode), G2="2024-02-29")
                record["discrepancies"].extend(differences(mode + " " + phase, wanted, row[phase]))
            out = directory / (mode + ".xlsx")
            exported = book.export_spreadsheet_file(out)
            row["export"] = exported["report_entries"]
            row["scope"] = exported["scope_lines"]
            row["sha256"] = digest(out)
            row["package"] = inspect_package(out)
            record["discrepancies"].extend(check_package(mode + " export", row["package"], mode, 4, excel=False))
    return record


def inspect_package(path):
    """Independent XML checks specific to this one-sheet fixture. Only inspect trusted test saves."""
    with ZipFile(path) as archive:
        def xml(name):
            return ET.fromstring(archive.read(name))

        sheet = xml("xl/worksheets/sheet1.xml")
        workbook = xml("xl/workbook.xml")
        cells = {cell.get("r"): cell for cell in sheet.findall(".//{*}c")}
        formulas = {ref: c.findtext("{*}f") for ref, c in cells.items() if c.find("{*}f") is not None}
        numbers = {}
        for ref, cell in cells.items():
            value = cell.findtext("{*}v")
            if value and cell.get("t", "n") == "n":
                numbers[ref] = float(value)
        link = sheet.find(".//{*}hyperlink[@ref='H2']")
        target = None
        if link is not None:
            rid = link.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
            rels = xml("xl/worksheets/_rels/sheet1.xml.rels")
            target = next((r.get("Target") for r in rels if r.get("Id") == rid), None)
        styles = xml("xl/styles.xml")
        style = int(cells.get("A1", {}).get("s", "0"))
        font = int(styles.find("{*}cellXfs")[style].get("fontId", "0"))
        bold = styles.find("{*}fonts")[font].find("{*}b")
        validation = sheet.find(".//{*}dataValidation[@sqref='B2:B3'][@type='whole']")
        rule = sheet.find(".//{*}conditionalFormatting[@sqref='B2:B3']/{*}cfRule")
        fixed = sheet.find(".//{*}c[@r='F2']/{*}f[@t='array']")
        props = workbook.find("{*}workbookPr")
        epoch_1904 = props is not None and props.get("date1904") in ("1", "true")
        epoch = date(1904, 1, 1) if epoch_1904 else date(1899, 12, 30)
        leap_day = (date(2024, 2, 29) - epoch).days
        table = "xl/tables/table1.xml"
        chart = "xl/charts/chart1.xml"
        notes = [note for part in archive.namelist() if part.startswith(("xl/comments", "xl/threadedComments/"))
                 and part.endswith(".xml") for note in xml(part).iter() if note.get("ref") == "I2"]
        features = {
            "G2 leap day": numbers.get("G2") == leap_day or (
                cells.get("G2", {}).get("t") == "d" and
                cells["G2"].findtext("{*}v") in ("2024-02-29", "2024-02-29T00:00:00")),
            "A1 bold": bold is not None and bold.get("val", "1") not in ("0", "false"),
            "A1:B3 table": table in archive.namelist() and xml(table).get("name") == "Sales"
                           and xml(table).get("ref") == "A1:B3",
            "B2:B3 name": workbook.findtext(".//{*}definedName[@name='Quantities']", "").replace("'", "") == "Sheet1!$B$2:$B$3",
            "B2:B3 validation": validation is not None and validation.get("operator", "between") == "between"
                                and [validation.findtext("{*}formula"+i) for i in "12"] == ["0", "10"],
            "B2:B3 conditional format": rule is not None and rule.get("operator") == "greaterThan"
                                        and rule.findtext("{*}formula") == "3",
            "B2:B3 chart": chart in archive.namelist() and any(
                (f.text or "").replace("'", "") == "Sheet1!$B$2:$B$3" for f in xml(chart).findall(".//{*}f")),
            "H2 hyperlink": target == "https://example.com/",
            "I2 comment": any("Check quantity." in "".join(note.itertext()) for note in notes),
            "I2 threaded comment": any(note.tag.endswith("}threadedComment") and
                                       "Check quantity." in "".join(note.itertext()) for note in notes),
            "F2:F3 fixed range": fixed is not None and fixed.get("ref") == "F2:F3",
        }
        app = xml("docProps/app.xml") if "docProps/app.xml" in archive.namelist() else ET.Element("empty")
        return dict(application=app.findtext("{*}Application"), version=app.findtext("{*}AppVersion"),
                    features=features, numbers=numbers, formulas=formulas)


def check_package(stage, package, mode, quantity, *, excel):
    issues = []
    if excel and package["application"] != "Microsoft Excel":
        issues.append(dict(stage=stage, feature="producer", location="docProps/app.xml",
                           expected="Microsoft Excel", actual=package["application"]))
    for key, present in package["features"].items():
        wanted = key != "F2:F3 fixed range" or mode != "values"
        if present != wanted:
            address, feature = key.split(" ", 1)
            issues.append(dict(stage=stage, location="Sheet1!" + address, feature=feature,
                               expected=wanted, actual=present))
    wanted = ANCHORS if mode != "values" else set()
    for ref in sorted(wanted.symmetric_difference(package["formulas"])):
        issues.append(dict(stage=stage, location="Sheet1!" + ref, feature="formula",
                           expected=ref in wanted, actual=ref in package["formulas"]))
    # DataHorizon formula exports request calculation on open and omit formula caches.
    targets = expected(quantity, mode) if excel or mode == "values" else {"B2": quantity}
    return issues + differences(stage, targets, package["numbers"])


def verify(directory):
    observations = json.loads((directory/"observations.json").read_text(encoding="utf-8-sig"))
    runs = json.loads((directory/"transfers.json").read_text(encoding="utf-8"))
    issues = list(runs["discrepancies"])
    report = dict(observations=observations, transfers=runs, excel={}, discrepancies=issues)
    for key in ("excel_build", "windows_version", "saved_on", "redistribution_terms"):
        if not str(observations.get(key) or "").strip():
            issues.append(dict(stage="provenance", feature=key, location="observations.json"))
    for name in ("source", *MODES):
        observation = observations.get(name, {})
        if observation.get("repair_prompt") is not False or observation.get("visual_check") is not True:
            issues.append(dict(stage=name, feature="manual inspection", location="observations.json", actual=observation))
        mode = "formulas" if name == "source" else name
        quantity = 2 if name == "source" else 7
        path = directory / ("excel-" + name + ".xlsx")
        basis = "seed" if name == "source" else name
        exported = directory / (basis + ".xlsx")
        original = observations.get("seed_sha256") if name == "source" else runs["modes"][mode].get("sha256")
        if not exported.is_file() or digest(exported) != original:
            issues.append(dict(stage=name, feature="missing or changed input", location=exported.name))
        if not path.is_file():
            issues.append(dict(stage=name, feature="missing Excel save", location=path.name))
            continue
        package = inspect_package(path)
        sha = digest(path)
        report["excel"][name] = dict(sha256=sha, **package)
        if name == "source" and sha != runs["source_sha256"]:
            issues.append(dict(stage=name, feature="changed source", location=path.name))
        issues.extend(check_package("Excel " + name, package, mode, quantity, excel=True))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "transfer", "verify"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = args.directory.resolve()
    if args.action == "seed":
        directory.mkdir(parents=True)
        with LocalService() as client:
            path = directory/"seed.xlsx"
            receipt = seed(client, path)
        observations = dict(seed_sha256=digest(path), export=receipt["report_entries"],
                            excel_build="", windows_version="", saved_on="", redistribution_terms="")
        for name in ("source", *MODES):
            observations[name] = dict(repair_prompt=None, visual_check=None, notes="")
        save(directory/"observations.json", observations)
        return 0
    if args.action == "transfer":
        with LocalService() as client:
            result = transfer(client, directory/"excel-source.xlsx", directory)
        save(directory/"transfers.json", result)
    else:
        result = verify(directory)
        save(directory/"verification.json", result)
    print(json.dumps(result["discrepancies"], indent=2))
    return int(bool(result["discrepancies"]))


if __name__ == "__main__":
    raise SystemExit(main())
