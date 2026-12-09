#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Standalone Doxygen developer API documentation builder for DataHorizon.

Configures ``docs/dev/Doxyfile.in`` (the same template used by CMake's
``dev-docs`` target) without requiring Qt 6 or CMake, runs Doxygen, verifies
that ``index.html`` is produced, and optionally fails on Doxygen warnings.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DOXYFILE_TEMPLATE = REPO_ROOT / "docs" / "dev" / "Doxyfile.in"
CMAKE_LISTS = REPO_ROOT / "CMakeLists.txt"
DEFAULT_OUT_DIR = REPO_ROOT / "build" / "dev-docs" / "html"


def read_project_version() -> str:
    """Read the DataHorizon version from CMakeLists.txt."""
    text = CMAKE_LISTS.read_text(encoding="utf-8")
    m = re.search(r"project\s*\(\s*DataHorizon\s+VERSION\s+([0-9]+(?:\.[0-9]+)*)", text)
    return m.group(1) if m else "0.1.0"


def render_doxyfile(
    binary_dir: Path,
    *,
    source_dir: Path = REPO_ROOT,
    project_version: str | None = None,
    dot_executable: str | None = None,
) -> str:
    """Substitute CMake @VARS@ in docs/dev/Doxyfile.in."""
    version = project_version or read_project_version()
    have_dot = "YES" if dot_executable else "NO"
    dot_dir = Path(dot_executable).resolve().parent.as_posix() if dot_executable else ""

    template = DOXYFILE_TEMPLATE.read_text(encoding="utf-8")
    return (
        template
        .replace("@PROJECT_VERSION@", version)
        .replace("@CMAKE_CURRENT_SOURCE_DIR@", source_dir.resolve().as_posix())
        .replace("@CMAKE_CURRENT_BINARY_DIR@", binary_dir.resolve().as_posix())
        .replace("@DATAHORIZON_HAVE_DOT@", have_dot)
        .replace("@DATAHORIZON_DOT_PATH@", dot_dir)
    )


def build_dev_docs(
    out_dir: Path = DEFAULT_OUT_DIR,
    *,
    doxygen_executable: str | None = None,
    use_dot: bool = True,
    strict: bool = False,
) -> dict[str, Any]:
    """Generate Doxygen HTML developer documentation into ``out_dir``."""
    doxygen_bin = doxygen_executable or shutil.which("doxygen")
    if not doxygen_bin:
        raise FileNotFoundError(
            "Doxygen executable not found on PATH. Install Doxygen 1.9.3+ or pass --doxygen."
        )

    dot_bin = shutil.which("dot") if use_dot else None
    version = read_project_version()

    with tempfile.TemporaryDirectory(prefix="datahorizon-doxygen-") as tmp_str:
        tmp_dir = Path(tmp_str)
        doxyfile = tmp_dir / "Doxyfile"
        doxyfile.write_text(
            render_doxyfile(tmp_dir, project_version=version, dot_executable=dot_bin),
            encoding="utf-8",
        )

        proc = subprocess.run(
            [doxygen_bin, str(doxyfile)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        warn_log = tmp_dir / "dev-docs-warnings.log"
        warnings_text = warn_log.read_text(encoding="utf-8", errors="replace") if warn_log.exists() else ""
        warning_lines: list[str] = []
        seen_warnings: set[str] = set()
        for raw_line in warnings_text.splitlines():
            line = raw_line.strip()
            if line and line not in seen_warnings:
                seen_warnings.add(line)
                warning_lines.append(line)
        # Doxygen emits configuration-file warnings (e.g. obsolete tags) to stderr
        # before WARN_LOGFILE is opened; capture those too.
        for raw_line in (proc.stderr or "").splitlines():
            line = raw_line.strip()
            if line and ("warning:" in line.lower() or "error:" in line.lower()) and line not in seen_warnings:
                seen_warnings.add(line)
                warning_lines.append(line)

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"Doxygen failed with exit code {proc.returncode}: {detail}")

        generated_html = tmp_dir / "dev-docs" / "html"
        if not (generated_html / "index.html").is_file():
            raise RuntimeError(f"Doxygen completed but did not produce {generated_html / 'index.html'}")

        if strict and warning_lines:
            sample = "\n".join(warning_lines[:20])
            raise RuntimeError(
                f"Doxygen emitted {len(warning_lines)} warning(s) in --strict mode:\n{sample}"
            )

        out_resolved = out_dir.resolve()
        if out_resolved.exists():
            shutil.rmtree(out_resolved)
        out_resolved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(generated_html, out_resolved)

        html_files = sum(1 for _ in out_resolved.rglob("*.html"))
        return {
            "out_dir": str(out_resolved),
            "version": version,
            "have_dot": bool(dot_bin),
            "html_files": html_files,
            "warnings": warning_lines,
        }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build DataHorizon Doxygen developer API documentation."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for generated HTML (default: build/dev-docs/html)",
    )
    parser.add_argument(
        "--doxygen",
        default=None,
        help="Explicit path to doxygen executable (default: discover on PATH)",
    )
    parser.add_argument(
        "--no-dot",
        action="store_true",
        help="Disable Graphviz dot diagrams even if dot is installed",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if Doxygen emits any warnings",
    )
    args = parser.parse_args()

    try:
        result = build_dev_docs(
            args.out,
            doxygen_executable=args.doxygen,
            use_dot=not args.no_dot,
            strict=args.strict,
        )
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Built DataHorizon v{result['version']} Doxygen API docs "
        f"({result['html_files']} HTML files, dot={'yes' if result['have_dot'] else 'no'}, "
        f"warnings={len(result['warnings'])}) -> {result['out_dir']}"
    )
    for line in result["warnings"]:
        print(f"  warning: {line}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
