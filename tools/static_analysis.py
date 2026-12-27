#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Run clang-tidy and cppcheck over DataHorizon's C++ sources.

    python3 tools/static_analysis.py --build build [--tool clang-tidy|cppcheck] [path ...]

Reads compile_commands.json from a configured build tree. Paths (files or
folders) narrow the run, and each one must match a source. A run without paths
lists the sources that the build leaves out. Each tool's findings go to
``<build>/static-analysis/<tool>.txt`` and a count per check is printed.

Exit status: 0 when the tools ran, 1 when --strict is given and there are
findings, 2 when a tool is missing, a path matches no source or a tool could not
analyze a file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIRS = ("desktop", "tests", "tools")
TOOLS = ("clang-tidy", "cppcheck")
# Homebrew does not put its LLVM on PATH.
LLVM_DIRS = ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin")
# These mean that code was skipped, so the results are incomplete.
BROKEN = {"clang-diagnostic-error", "cppcheckError", "internalAstError", "internalError",
          "preprocessorErrorDirective", "syntaxError", "unknownMacro"}
FINDING = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<column>\d+): "
                     r"(?P<severity>\w+): (?P<message>.*) \[(?P<check>[\w.,-]+)\]$")

MOC_INCLUDE = re.compile(r'\s"?[-/]I"?(?:(?!\s"?[-/]).)*?_autogen[\\/]include(?:_\w+)?"?(?=\s|$)')


class AnalysisError(Exception):
    """A tool or its input is missing."""


class Finding(NamedTuple):
    file: str
    line: int
    column: int
    severity: str
    message: str
    check: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.column}: {self.severity}: {self.message} [{self.check}]"


def find_tool(name: str) -> str:
    """Return the tool named by CLANG_TIDY or CPPCHECK, or the one on PATH."""
    override = os.environ.get(name.upper().replace("-", "_"))
    found = shutil.which(override or name)
    if not found and not override and name == "clang-tidy":
        found = shutil.which(name, path=os.pathsep.join(LLVM_DIRS))
    if not found:
        raise AnalysisError(f"{override or name} was not found. See docs/dev/static-analysis.md.")
    return found


def select_entries(database: list[dict], paths: list[Path], root: Path = REPO_ROOT) -> list[dict]:
    """Keep first-party sources, once each, that are at or below one of the paths."""
    selected = {}
    for entry in database:
        file = (Path(entry["directory"]) / entry["file"]).resolve()
        if not any(file.is_relative_to(root / name) for name in SOURCE_DIRS):
            continue
        if paths and not any(file.is_relative_to(path) for path in paths):
            continue
        selected.setdefault(file, {**entry, "file": str(file)})
    return list(selected.values())


def unmatched_paths(paths: list[Path], entries: list[dict]) -> list[Path]:
    """Return the named paths that select no source."""
    return [path for path in paths if not any(Path(entry["file"]).is_relative_to(path.resolve()) for entry in entries)]


def left_out_sources(entries: list[dict], root: Path = REPO_ROOT) -> list[str]:
    """Return the first-party sources that have no compile command."""
    built = {Path(entry["file"]) for entry in entries}
    return sorted(file.relative_to(root).as_posix() for name in SOURCE_DIRS
                  for file in (root / name).rglob("*.cpp") if file.resolve() not in built)


def parse_findings(output: str, root: Path = REPO_ROOT) -> set[Finding]:
    """Read findings in the shared format. Headers repeat, so return a set."""
    findings = set()
    for line in output.splitlines():
        match = FINDING.match(line)
        if not match:
            continue
        file = Path(os.path.normpath(match["file"]))
        if file.is_absolute() and file.is_relative_to(root):
            file = file.relative_to(root)
        findings.add(Finding(file.as_posix(), int(match["line"]), int(match["column"]),
                             match["severity"], match["message"], match["check"]))
    return findings


def run_clang_tidy(tool: str, entries: list[dict], build: Path, jobs: int) -> tuple[set[Finding], list[str]]:
    def analyze(entry: dict) -> tuple[set[Finding], str | None]:
        result = subprocess.run([tool, "-p", str(build), "--quiet", entry["file"]],
                                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        findings = parse_findings(result.stdout)
        failed = result.returncode and not any(item.check in BROKEN for item in findings)
        return findings, f"{entry['file']}: exit {result.returncode}\n{result.stderr.strip()}" if failed else None

    # The largest file takes far longer than the rest. Start it first.
    ordered = sorted(entries, key=lambda entry: -Path(entry["file"]).stat().st_size)
    findings, failures = set(), []
    with ThreadPoolExecutor(jobs) as pool:
        for done, (found, failure) in enumerate(pool.map(analyze, ordered), 1):
            findings |= found
            if failure:
                failures.append(failure)
            print(f"clang-tidy {done}/{len(ordered)}", file=sys.stderr, flush=True)
    return findings, failures


def without_moc(entry: dict) -> dict:
    """Hide moc output from cppcheck. It stops at an #error there, because it does not read Qt's headers."""
    return {**entry, "command": MOC_INCLUDE.sub("", entry["command"])}


def run_cppcheck(tool: str, entries: list[dict], out: Path, jobs: int) -> tuple[set[Finding], list[str]]:
    database = out / "cppcheck_commands.json"
    database.write_text(json.dumps([without_moc(entry) for entry in entries], indent=1), encoding="utf-8")
    # Parallel runs share data between files through this folder. Do not keep it:
    # cppcheck reuses old results after include paths change.
    with tempfile.TemporaryDirectory(prefix="cppcheck-", dir=out) as shared:
        result = subprocess.run(
            [tool, f"--project={database}", f"--cppcheck-build-dir={shared}", "-j", str(jobs), "--quiet",
             "--library=qt", "--enable=warning,style,performance,portability", "--inline-suppr",
             f"--suppressions-list={REPO_ROOT / '.cppcheck-suppressions'}",
             "--template={file}:{line}:{column}: {severity}: {message} [{id}]", "--template-location="],
            cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    failures = [f"exit {result.returncode}\n{result.stdout}{result.stderr}".strip()] if result.returncode else []
    return parse_findings(result.stderr), failures


def report(name: str, findings: set[Finding], sources: int, path: Path) -> None:
    path.write_text("".join(f"{item}\n" for item in sorted(findings)), encoding="utf-8")
    files = len({item.file for item in findings})
    print(f"\n{name}: {len(findings)} findings in {files} files from {sources} analyzed sources. See {path}")
    for check, count in sorted(Counter(item.check for item in findings).items(), key=lambda pair: (-pair[1], pair[0])):
        print(f"{count:6}  {check}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run clang-tidy and cppcheck over the C++ sources.")
    parser.add_argument("--build", type=Path, default=REPO_ROOT / "build", help="configured build tree")
    parser.add_argument("--tool", choices=TOOLS, action="append", help="run only this tool (default: both)")
    parser.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1), help="parallel processes")
    parser.add_argument("--strict", action="store_true", help="exit 1 when there are findings")
    parser.add_argument("paths", nargs="*", type=Path, help="files or folders to analyze (default: all)")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    build = args.build.resolve()
    broken = found = False
    try:
        tools = {name: find_tool(name) for name in args.tool or TOOLS}
        database = build / "compile_commands.json"
        if not database.is_file():
            raise AnalysisError(f"{database} is missing. Configure with a Makefile or Ninja generator first.")
        entries = select_entries(json.loads(database.read_text(encoding="utf-8")), [path.resolve() for path in args.paths])
        unmatched = unmatched_paths(args.paths, entries)
        if unmatched:
            raise AnalysisError(f"No C++ source in the build matches {', '.join(map(str, unmatched))}. "
                                "Name .cpp files or folders, not headers.")
        if not entries:
            raise AnalysisError(f"The build has no C++ source in {', '.join(SOURCE_DIRS)}.")
        out = build / "static-analysis"
        out.mkdir(exist_ok=True)
        for name, tool in tools.items():
            if name == "clang-tidy":
                findings, failures = run_clang_tidy(tool, entries, build, args.jobs)
            else:
                findings, failures = run_cppcheck(tool, entries, out, args.jobs)
            report(name, findings, len(entries), out / f"{name}.txt")
            failures += [str(item) for item in sorted(findings) if item.check in BROKEN]
            for failure in failures:
                print(f"{name} could not analyze: {failure}", file=sys.stderr)
            broken |= bool(failures)
            found |= bool(findings)
        left_out = [] if args.paths else left_out_sources(entries)
        if left_out:
            print("\nnot analyzed: no compile command, probably because this build's system or options "
                  "leave these sources out:", *left_out, sep="\n  ", file=sys.stderr)
    except AnalysisError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 2 if broken else int(args.strict and found)


if __name__ == "__main__":
    sys.exit(main())
