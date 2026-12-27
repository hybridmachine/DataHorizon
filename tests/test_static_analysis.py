# SPDX-License-Identifier: GPL-3.0-only
import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("static_analysis", ROOT / "tools" / "static_analysis.py")
analysis = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(analysis)


class StaticAnalysisTests(unittest.TestCase):
    def test_selects_first_party_sources_once(self):
        def entry(name):
            return {"directory": str(ROOT / "build"), "file": str(ROOT / name), "command": "c++"}
        database = [entry("desktop/main.cpp"), entry("desktop/main.cpp"), entry("tests/test_desktop.cpp"),
                    entry("build/desktop_autogen/mocs_compilation.cpp")]
        files = [pathlib.Path(item["file"]).name for item in analysis.select_entries(database, [])]
        self.assertEqual(files, ["main.cpp", "test_desktop.cpp"])
        narrowed = analysis.select_entries(database, [ROOT / "tests"])
        self.assertEqual([pathlib.Path(item["file"]).name for item in narrowed], ["test_desktop.cpp"])

    def test_parses_and_merges_findings(self):
        line = f"{ROOT / 'desktop' / 'a.h'}:12:3: warning: narrowing [int] here [bugprone-narrowing-conversions]"
        traversed = f"{ROOT / 'tools' / '..' / 'desktop' / 'a.h'}:12:3: warning: narrowing [int] here [bugprone-narrowing-conversions]"
        output = "\n".join([line, "   12 | code", line, traversed,
                            "tools/../desktop/a.h:12:3: warning: narrowing [int] here [bugprone-narrowing-conversions]",
                            "C:\\src\\b.cpp:1:2: style: text [shadowFunction]",
                            "desktop/a.h:12:3: note: no check name"])
        findings = analysis.parse_findings(output)
        self.assertEqual({(item.line, item.check) for item in findings},
                         {(12, "bugprone-narrowing-conversions"), (1, "shadowFunction")})
        self.assertEqual(len(findings), 2)
        self.assertIn("desktop/a.h", {item.file for item in findings})

    def test_hides_only_moc_output_from_cppcheck(self):
        for generated in ("-I/b/app_autogen/include", '-I"/b c/app_autogen/include"', '"-I/b c/app_autogen/include"',
                          "-IC:\\b\\app_autogen\\include_Debug"):
            with self.subTest(generated=generated):
                entry = {"command": f"c++ -I/src/desktop {generated} -isystem /qt -c a.cpp"}
                self.assertEqual(analysis.without_moc(entry)["command"], "c++ -I/src/desktop -isystem /qt -c a.cpp")
                trailing = {"command": f"c++ -I/src/desktop {generated}"}
                self.assertEqual(analysis.without_moc(trailing)["command"], "c++ -I/src/desktop")

    def run_main(self, output, *options, tool="cppcheck", returncode=0):
        with tempfile.TemporaryDirectory() as folder:
            build = pathlib.Path(folder)
            (build / "compile_commands.json").write_text(json.dumps(
                [{"directory": folder, "file": str(ROOT / "desktop/main.cpp"), "command": "c++ -c main.cpp"}]))
            # clang-tidy reports on stdout, cppcheck on stderr.
            result = mock.Mock(stdout=output if tool == "clang-tidy" else "",
                               stderr=output if tool == "cppcheck" else "", returncode=returncode)
            with mock.patch.object(analysis, "find_tool", return_value=tool), \
                    mock.patch.object(analysis.subprocess, "run", return_value=result) as self.tool_run, \
                    contextlib.redirect_stdout(io.StringIO()) as self.printed, \
                    contextlib.redirect_stderr(io.StringIO()) as self.errors:
                return analysis.main(["--build", folder, "--tool", tool, *options])

    def test_exit_status_separates_findings_from_skipped_code(self):
        finding = "desktop/main.cpp:1:1: style: text [shadowFunction]"
        self.assertEqual(self.run_main(finding), 0)
        self.assertEqual(self.run_main(finding, "--strict"), 1)
        self.assertEqual(self.run_main("desktop/main.cpp:1:1: error: text [syntaxError]"), 2)
        self.assertEqual(self.run_main("", returncode=1), 2)

    def test_clang_tidy_failures_are_not_reported_as_clean(self):
        finding = "desktop/main.cpp:1:1: warning: text [bugprone-integer-division]"
        broken = "desktop/main.cpp:1:1: error: text [clang-diagnostic-error]"
        self.assertEqual(self.run_main("", tool="clang-tidy", returncode=1), 2)
        self.assertIn("could not analyze", self.errors.getvalue())
        self.assertEqual(self.run_main(broken, tool="clang-tidy", returncode=1), 2)
        self.assertIn("clang-diagnostic-error", self.errors.getvalue())
        self.assertEqual(self.run_main(finding, tool="clang-tidy"), 0)
        self.assertEqual(self.run_main(finding, "--strict", tool="clang-tidy"), 1)

    def test_a_path_that_matches_no_source_stops_the_run(self):
        good, bad = str(ROOT / "desktop/main.cpp"), str(ROOT / "desktop/nosuchfile.cpp")
        self.assertEqual(self.run_main("", good, bad), 2)
        errors = self.errors.getvalue()
        self.assertTrue(errors.startswith("error: "), errors)
        self.assertIn(bad, errors)
        self.assertNotIn(good, errors)
        self.assertIn("not headers", errors)
        self.tool_run.assert_not_called()

    def test_a_full_run_lists_sources_that_the_build_leaves_out(self):
        self.assertEqual(self.run_main("", "--strict"), 0)
        lines = [line.strip() for line in self.errors.getvalue().splitlines()]
        self.assertIn("not analyzed", self.errors.getvalue())
        self.assertIn("desktop/cli_main.cpp", lines)
        self.assertNotIn("desktop/main.cpp", lines)
        self.assertEqual(self.run_main("", str(ROOT / "desktop/main.cpp")), 0)
        self.assertNotIn("not analyzed", self.errors.getvalue())

    def test_summary_counts_the_analyzed_sources(self):
        for tool in analysis.TOOLS:
            with self.subTest(tool=tool):
                self.run_main("", tool=tool)
                self.assertIn(f"{tool}: 0 findings in 0 files from 1 analyzed sources.", self.printed.getvalue())

    def test_missing_compile_commands_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(analysis, "find_tool", return_value="x"), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(analysis.main(["--build", folder]), 2)
        self.assertIn("compile_commands.json is missing", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
