# SPDX-License-Identifier: GPL-3.0-only
"""Compare fresh Calc saves and reopens to the development-build measurements.

PYTHONPATH=service python3 tests/qualify_calc_saves.py --soffice PATH --output report.json
Exit 1 retains the strict XLSX mismatch signal. Exit 2 means a baseline changed.
Only generated examples and digest-checked test fixtures go to Calc.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import calculation_excel_parity as parity
import corpus_scorecard as corpus
from datahorizon.client import LocalService
from fixtures.corpus import generate_feature_workbooks as gen
import formula_scorecard as formulas
from qualify_calc_interchange import qualify

EVIDENCE = corpus.ROOT / "docs/design/evidence"
SEEDS = ("calendar", "conditional-formatting", "data-validation", "defined-names", "excel-table",
         "hyperlink-comment", "information", "lookup-criteria", "math-dates", "matrix", "merged-cells",
         "number-formats", "rounding", "shared-formulas", "theme-colours")


def seed_bytes(name):
    if name == "matrix":
        # Only rows 1 to 3 of array_and_data_table(). Keep the matrix followers.
        return gen.book({"Arrays": gen.rows(
            [gen.n("A1", 1), gen.n("B1", 2),
             gen.f("C1", "A1:A3*B1:B3", 2, extra=' t="array" ref="C1:C3"')],
            [gen.n("A2", 3), gen.n("B2", 4), gen.n("C2", 12)],
            [gen.n("A3", 5), gen.n("B3", 6), gen.n("C3", 30)])})
    if name == "calendar":
        return gen.book({"Calendar": gen.rows(
            [gen.n("A1", 2026), gen.f("B1", "NETWORKDAYS.INTL(DATE(A1,1,1),DATE(A1,1,5),1)", 3)],
            [gen.n("A2", 3), gen.f("B2", "DAY(WORKDAY.INTL(DATE(A1,1,1),A2,1))", 6)],
            [gen.n("A3", -7.5), gen.f("B3", "ISO.CEILING(A3,2)", -6)])})
    return gen.FILES[name + ".xlsx"]()


def paired_saves(soffice, work):
    seeds, saved = work / "seeds", work / "saved"
    seeds.mkdir()
    saved.mkdir()
    paths = []
    for name in SEEDS:
        path = seeds / f"calc-{name}.xlsx"
        path.write_bytes(seed_bytes(name))
        paths.append(str(path))
    command = [soffice, "-env:UserInstallation=" + (work / "profile").as_uri(), "--headless"]
    for fmt in ("ods", "xlsx"):
        subprocess.run(command + ["--convert-to", fmt, "--outdir", str(saved), *paths],
                       check=True, timeout=120, stdout=subprocess.PIPE)
    return saved


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def differences(baseline, current):
    return {name: dict(baseline=baseline.get(name), current=current.get(name))
            for name in sorted(set(baseline) | set(current)) if baseline.get(name) != current.get(name)}


def measure_imports(work, saved, entries):
    imports, records, changed_positions = {}, {}, []
    with LocalService() as client:
        for name in entries:
            path = saved / Path(name).name
            imports[name] = {mode: corpus.score_file(client, path, mode) for mode in corpus.MODES}
            positions = formulas.census(path)
            if positions != formulas.census(corpus.ROOT / name):
                changed_positions.append(name)
            if not positions:
                continue
            record = dict(producer="LibreOffice Calc", hand_built=False, data_tables=sum(p.data_table for p in positions))
            for mode in formulas.MODES:
                summary = client.prepare_spreadsheet_file(path, mode=mode, local=True)
                with closing(client.open(work / (path.name + mode + ".dhwb"), create=True)) as book:
                    book.import_staged(summary)
                    record[mode] = formulas.score(book, positions)
            records[name] = record
    old_imports, old_formulas = read(corpus.DEFAULT_OUT)["files"], read(formulas.DEFAULT_OUT)["files"]
    summary = corpus.summarize(imports, entries.values())
    return dict(files=len(imports), formula_files=len(records), changed_positions_or_caches=changed_positions,
                imports=summary["status_by_mode"], known_unreported=summary["known_unreported"],
                formulas={mode: formulas.summarize(records.values(), mode) for mode in formulas.MODES},
                issues={name: {mode: r[mode]["issues"] for mode in formulas.MODES}
                        for name, r in records.items() if any(r[m]["issues"] for m in formulas.MODES)},
                import_differences=differences({n: old_imports[n] for n in entries}, imports),
                formula_differences=differences({n: old_formulas[n] for n in entries if n in old_formulas}, records))


def measure_strict(saved, entries):
    # Substitute the fifteen XLSX saves into the complete Stage 5 suite.
    baseline = read(EVIDENCE / "calc-xlsx-parity.json")
    old = {item["file"]: item for item in baseline["workbooks"]}
    current = {}
    provenance = {e["file"]: e for e in corpus.load_provenance()}
    with LocalService() as client:
        for seed in parity.default_fixture_paths():
            name = str(seed.relative_to(corpus.ROOT))
            path = saved / seed.name if name in entries else seed
            record = parity.compare_workbook(client, path, provenance_entry=provenance.get(name))
            record["file"] = name
            current[name] = record
    totals = {key: sum(item["counts"][key] for item in current.values())
              for key in baseline["totals"] if key != "workbooks"}
    totals["workbooks"] = len(current)
    return dict(totals=totals, differences=differences(old, current),
                mismatches={n: r["mismatches"] for n, r in current.items() if r["mismatches"]})


def run(soffice):
    entries = {e["file"]: e for e in corpus.load_provenance() if e["producer"] == "LibreOffice Calc"}
    if set(entries) != {f"tests/fixtures/corpus/calc-{n}.{f}" for n in SEEDS for f in ("xlsx", "ods")}:
        raise ValueError("Calc cohort changed, review seed list")
    with TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        saved = paired_saves(soffice, work)
        scores = measure_imports(work, saved, entries)
        strict = measure_strict(saved, entries)
    reopened = qualify(soffice)
    old = read(EVIDENCE / "calc-reopen.json")
    exports = reopened["exports"]
    result = dict(producer=reopened["producer"], baseline=old["producer"], saves=scores, strict_xlsx=strict,
                  reopen=dict(files=len(exports), formulas=sum(r.get("formulas", 0) for r in exports.values()),
                              matched=sum(r.get("caches", {}).get("matched", 0) for r in exports.values()),
                              changed_from_seed=sum(r.get("changed_from_seed", 0) for r in exports.values()),
                              differences=differences(old["exports"], exports)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soffice", default="soffice")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run(args.soffice)
    text = corpus.render(result)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    saves = result["saves"]
    if (saves["import_differences"] or saves["formula_differences"] or saves["changed_positions_or_caches"]
            or result["strict_xlsx"]["differences"] or result["reopen"]["differences"]):
        return 2
    return int(bool(result["strict_xlsx"]["mismatches"]))


if __name__ == "__main__":
    raise SystemExit(main())
