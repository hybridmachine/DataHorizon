# SPDX-License-Identifier: GPL-3.0-only
"""Execute the CLI and Python SDK examples in the end-user documentation.

A fenced code block in ``docs/user/content/**/*.md`` runs only when an HTML comment
directive precedes it (blank lines, ``:::tabs`` and ``=== Label`` lines may sit between):

    <!-- doc-test: group=<name>[ expect=<int> expect-code=<CODE>][ skip-os=windows|posix][ reason="..."] -->
    <!-- doc-test: skip reason="..." -->

* ``group`` blocks with the same name on one page run in document order in one fresh
  temporary working directory. ``sh``/``bash`` and ``python`` blocks share a directory
  (family "posix"); ``powershell`` blocks form a separate family ("pwsh") and run only
  when ``pwsh`` is on PATH. A failing block stops its group.
* ``expect`` is the exit status the block must finish with (default 0). A non-zero ``expect``
  requires ``expect-code``: the structured error code (``"code": "<CODE>"``) that must appear
  in the block's output, so an unrelated failure with the same status cannot pass. Shell blocks run
  under ``set -euo pipefail``, so the first failing command ends the block.
* ``skip-os`` skips that block (not the group) on Windows or on POSIX systems.
* ``skip`` marks a block as intentionally not executed (desktop launches, long-running
  services, cmake, curl against a live service, the sqlite3 binary, ...).

Every sh/bash/python/powershell block that uses ``datahorizon.cli`` or imports
``datahorizon`` must carry one of these directives, so new examples cannot land untested.

Examples stay copy-pasteable from the repository root: the runner sets an absolute
PYTHONPATH, removes ``PYTHONPATH=service`` prefixes and ``export PYTHONPATH=service`` /
``$env:PYTHONPATH = "service"`` lines, maps ``python``/``python3`` (and PowerShell ``py``)
to the interpreter running the tests, and rewrites ``examples/`` and
``service/datahorizon/`` path prefixes to absolute repository paths.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTENT_ROOT = REPO_ROOT / "docs" / "user" / "content"
BLOCK_TIMEOUT_SECONDS = 180
OUTPUT_TAIL_CHARS = 4000

LANGUAGE_FAMILY = {"sh": "posix", "bash": "posix", "python": "posix", "powershell": "pwsh", "pwsh": "pwsh", "ps1": "pwsh"}
SHELL_LANGUAGES = {"sh", "bash"}
PWSH_LANGUAGES = {"powershell", "pwsh", "ps1"}
RUNNABLE_PATTERN = re.compile(r"\bdatahorizon\.cli\b|\bfrom\s+datahorizon\b|\bimport\s+datahorizon\b")

DIRECTIVE_LINE = re.compile(r"<!--\s*doc-test:(?P<body>.*?)-->")
DIRECTIVE_TOKEN = re.compile(r'\s*(?P<key>[A-Za-z][\w-]*)(?:=(?P<value>"[^"]*"|[^\s"]+))?')
FENCE_OPEN = re.compile(r"(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})(?P<info>[^`]*)")
GROUP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")

SH_PRELUDE = """set -euo pipefail
python3() { "$DH_PY" "$@"; }
python() { "$DH_PY" "$@"; }
export -f python3 python
"""

PWSH_PRELUDE = """$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
function python { if ($MyInvocation.ExpectingInput) { $input | & $env:DH_PY @args } else { & $env:DH_PY @args } }
function python3 { if ($MyInvocation.ExpectingInput) { $input | & $env:DH_PY @args } else { & $env:DH_PY @args } }
function py {
    $pyArgs = @(@($args) | Where-Object { $_ -ne '-3' })
    if ($MyInvocation.ExpectingInput) { $input | & $env:DH_PY @pyArgs } else { & $env:DH_PY @pyArgs }
}
$global:LASTEXITCODE = 0
try {
"""

PWSH_EPILOGUE = """
} catch {
    [Console]::Error.WriteLine(($_ | Out-String))
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    exit 1
}
exit $LASTEXITCODE
"""


@dataclass(frozen=True)
class Directive:
    line: int
    group: str | None = None
    expect: int = 0
    expect_code: str | None = None
    skip_os: str | None = None
    skip: bool = False
    reason: str = ""


@dataclass(frozen=True)
class Block:
    page: str
    line: int
    language: str
    code: str
    directive: Directive | None

    @property
    def where(self) -> str:
        return f"{self.page}:{self.line}"


def parse_directive(body: str, line: int) -> tuple[Directive | None, str | None]:
    """Parse the text after ``doc-test:``; returns (directive, error)."""
    fields: dict[str, str | None] = {}
    position = 0
    body = body.rstrip()
    while position < len(body):
        match = DIRECTIVE_TOKEN.match(body, position)
        if not match or match.end() == position:
            return None, f"cannot parse doc-test directive near {body[position:]!r}"
        key, value = match["key"], match["value"]
        if value is not None and value.startswith('"'):
            value = value[1:-1]
        if key in fields:
            return None, f"duplicate doc-test key {key!r}"
        fields[key] = value
        position = match.end()
    unknown = set(fields) - {"group", "expect", "expect-code", "skip-os", "reason", "skip"}
    if unknown:
        return None, f"unknown doc-test key(s) {sorted(unknown)}"
    if "skip" in fields:
        if fields["skip"] is not None or set(fields) - {"skip", "reason"}:
            return None, 'a skip directive takes only reason="..."'
        if not fields.get("reason"):
            return None, 'a skip directive needs reason="..."'
        return Directive(line, skip=True, reason=fields["reason"] or ""), None
    group = fields.get("group")
    if not group or not GROUP_NAME.fullmatch(group):
        return None, "a doc-test directive needs group=<name> (letters, digits, '.', '_', '-') or skip"
    expect = fields.get("expect")
    if expect is not None and not re.fullmatch(r"\d+", expect):
        return None, f"expect must be a non-negative integer, got {expect!r}"
    expect_code = fields.get("expect-code")
    if "expect-code" in fields and not (expect_code and re.fullmatch(r"[A-Z][A-Z0-9_]+", expect_code)):
        return None, f"expect-code must be an error code such as CONFIRMATION_REQUIRED, got {expect_code!r}"
    if expect_code and not int(expect or 0):
        return None, "expect-code needs a non-zero expect=<status>"
    if int(expect or 0) and not expect_code:
        return None, ("a non-zero expect=<status> needs expect-code=<CODE>, so an unrelated failure "
                      "(a traceback or usage error) cannot pass")
    skip_os = fields.get("skip-os")
    if "skip-os" in fields and skip_os not in ("windows", "posix"):
        return None, f"skip-os must be windows or posix, got {skip_os!r}"
    if "reason" in fields and not fields["reason"]:
        return None, "reason must not be empty"
    return Directive(line, group=group, expect=int(expect or 0), expect_code=expect_code, skip_os=skip_os,
                     reason=fields.get("reason") or ""), None


def parse_page(text: str, page: str) -> tuple[list[Block], list[str]]:
    """Fenced blocks of one page, each with the directive that precedes it, plus authoring errors."""
    lines = text.splitlines()
    blocks: list[Block] = []
    errors: list[str] = []
    pending: Directive | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        fence = FENCE_OPEN.fullmatch(line)
        if fence:
            indent, marker = len(fence["indent"]), fence["fence"]
            info = fence["info"].strip()
            language = info.split()[0].lower() if info else ""
            closing = re.compile(re.escape(marker[0]) + "{%d,}" % len(marker))
            body: list[str] = []
            cursor = index + 1
            while cursor < len(lines) and not closing.fullmatch(lines[cursor].strip()):
                raw = lines[cursor]
                trim = len(raw) - len(raw.lstrip(" \t"))
                body.append(raw[min(indent, trim):])
                cursor += 1
            if cursor >= len(lines):
                errors.append(f"{page}:{index + 1}: unterminated code fence")
            if pending is not None and not pending.skip and language not in LANGUAGE_FAMILY:
                errors.append(f"{page}:{pending.line}: doc-test group directive precedes a ```{language or '(none)'} block; "
                              f"only sh, bash, python and powershell blocks run")
            blocks.append(Block(page, index + 1, language, "\n".join(body) + "\n", pending))
            pending = None
            index = cursor + 1
            continue
        directive = DIRECTIVE_LINE.fullmatch(stripped)
        if directive:
            if pending is not None:
                errors.append(f"{page}:{pending.line}: doc-test directive is not followed by a fenced code block")
            pending, error = parse_directive(directive["body"], index + 1)
            if error:
                errors.append(f"{page}:{index + 1}: {error}")
        elif stripped.startswith("<!--") and "doc-test" in stripped:
            errors.append(f"{page}:{index + 1}: malformed doc-test directive (expected one line '<!-- doc-test: ... -->')")
        elif pending is not None and stripped and not (stripped.startswith(":::tabs") or line.startswith("=== ")):
            errors.append(f"{page}:{pending.line}: doc-test directive is not followed by a fenced code block")
            pending = None
        index += 1
    if pending is not None:
        errors.append(f"{page}:{pending.line}: doc-test directive is not followed by a fenced code block")
    return blocks, errors


def collect(content_root: Path = CONTENT_ROOT) -> tuple[list[Block], list[str]]:
    blocks: list[Block] = []
    errors: list[str] = []
    for path in sorted(content_root.rglob("*.md")):
        page_blocks, page_errors = parse_page(path.read_text(encoding="utf-8"), path.relative_to(content_root).as_posix())
        blocks += page_blocks
        errors += page_errors
    return blocks, errors


def groups_of(blocks: list[Block]) -> dict[tuple[str, str, str], list[Block]]:
    """(page, group, family) -> blocks in document order."""
    groups: dict[tuple[str, str, str], list[Block]] = {}
    for block in blocks:
        directive = block.directive
        if directive is None or directive.skip or block.language not in LANGUAGE_FAMILY:
            continue
        groups.setdefault((block.page, directive.group, LANGUAGE_FAMILY[block.language]), []).append(block)
    return groups


def unaccounted(blocks: list[Block]) -> list[Block]:
    return [block for block in blocks
            if block.language in LANGUAGE_FAMILY and block.directive is None and RUNNABLE_PATTERN.search(block.code)]


def find_bash() -> str | None:
    if os.name != "nt":
        return shutil.which("bash")
    # Prefer Git Bash; System32\bash.exe and the WindowsApps alias start WSL instead.
    candidates = []
    found = shutil.which("bash")
    if found and not re.search(r"\\(system32|windowsapps)\\", found, re.IGNORECASE):
        candidates.append(Path(found))
    git = shutil.which("git")
    if git:
        root = Path(git).resolve().parent.parent
        candidates += [root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"]
    for variable in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / "Git" / "bin" / "bash.exe")
    return next((str(path) for path in candidates if path.is_file()), None)


def repository_paths(code: str, root: str) -> str:
    """Rewrite repository-relative example paths so a block also runs from its temp directory."""
    return re.sub(r"(?<![\w./\\-])(examples|service/datahorizon)/", lambda match: f"{root}/{match[1]}/", code)


def adapt_shell(code: str, root: str) -> str:
    code = re.sub(r"(?m)^[ \t]*export[ \t]+PYTHONPATH=service[ \t]*;?[ \t]*$\n?", "", code)
    code = re.sub(r"(?m)(^[ \t]*|[|;&(][ \t]*)PYTHONPATH=service[ \t]+", r"\1", code)
    return repository_paths(code, root)


def adapt_pwsh(code: str, root: str) -> str:
    code = re.sub(r"(?im)^[ \t]*\$env:PYTHONPATH[ \t]*=[ \t]*[\"']service[\"'][ \t]*;?[ \t]*$\n?", "", code)
    return repository_paths(code, root)


def adapt_python(code: str, root: str) -> str:
    return repository_paths(code, root)


def tail(text: str) -> str:
    return text if len(text) <= OUTPUT_TAIL_CHARS else "...\n" + text[-OUTPUT_TAIL_CHARS:]


def skipped_on_this_os(directive: Directive) -> bool:
    return directive.skip_os == ("windows" if os.name == "nt" else "posix")


class GroupSkipped(Exception):
    pass


def run_command(command: list[str], cwd: str, env: dict[str, str]) -> tuple[int | str, bytes, bytes]:
    """Run with output in files, not pipes: a service left behind by a timed-out block must not keep
    the runner waiting for end-of-file. On timeout the whole process tree is killed."""
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                   **({} if os.name == "nt" else {"start_new_session": True}))
        try:
            status: int | str = process.wait(timeout=BLOCK_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
            else:
                import signal
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    pass
            process.kill()
            process.wait()
            status = f"timeout after {BLOCK_TIMEOUT_SECONDS} s"
        stdout.seek(0)
        stderr.seek(0)
        return status, stdout.read(), stderr.read()


def run_group(blocks: list[Block], *, bash: str | None, pwsh: str | None) -> list[str]:
    """Run one group in a fresh working directory. Returns notes about blocks skipped by skip-os;
    raises AssertionError on the first failing block and GroupSkipped when nothing can run."""
    root = REPO_ROOT.as_posix()
    if re.search(r"\s", root):
        raise GroupSkipped(f"repository path {root!r} contains whitespace; example path rewriting would split "
                           "it into several arguments. Run the examples from a checkout without spaces.")
    runnable = [block for block in blocks if not skipped_on_this_os(block.directive)]
    notes = [f"{block.where} skipped on this OS ({block.directive.skip_os}): {block.directive.reason or 'no reason given'}"
             for block in blocks if skipped_on_this_os(block.directive)]
    if not runnable:
        raise GroupSkipped("; ".join(notes))
    if any(block.language in PWSH_LANGUAGES for block in runnable) and not pwsh:
        raise GroupSkipped("pwsh is not on PATH")
    if any(block.language in SHELL_LANGUAGES for block in runnable) and not bash:
        raise GroupSkipped("bash is not available (on Windows, install Git for Windows)")
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT / "service"), PYTHONIOENCODING="utf-8")
    with tempfile.TemporaryDirectory(prefix="dh-doc-work-", ignore_cleanup_errors=True) as work, \
            tempfile.TemporaryDirectory(prefix="dh-doc-scripts-", ignore_cleanup_errors=True) as scripts:
        for number, block in enumerate(runnable):
            if block.language in SHELL_LANGUAGES:
                source = adapt_shell(block.code, root)
                script = Path(scripts) / f"block-{number}.sh"
                script.write_text(SH_PRELUDE + source, encoding="utf-8", newline="\n")
                command = [bash, script.as_posix()]
                block_env = dict(env, DH_PY=Path(sys.executable).as_posix())
            elif block.language in PWSH_LANGUAGES:
                source = adapt_pwsh(block.code, root)
                script = Path(scripts) / f"block-{number}.ps1"
                script.write_text(PWSH_PRELUDE + source + PWSH_EPILOGUE, encoding="utf-8")
                command = [pwsh, "-NoProfile", "-NonInteractive", "-File", str(script)]
                block_env = dict(env, DH_PY=sys.executable)
            else:
                source = adapt_python(block.code, root)
                script = Path(scripts) / f"block-{number}.py"
                script.write_text(source, encoding="utf-8")
                command = [sys.executable, str(script)]
                block_env = env
            status, stdout, stderr = run_command(command, work, block_env)
            expected_code = block.directive.expect_code
            output = stdout.decode("utf-8", "replace") + stderr.decode("utf-8", "replace")
            code_seen = expected_code is None or re.search(
                r'"code"\s*:\s*"' + re.escape(expected_code) + '"', output) is not None
            if status != block.directive.expect or not code_seen:
                missing_code = "" if code_seen else f" and error code {expected_code} (not found in output)"
                raise AssertionError(
                    f"{block.where} ```{block.language} block (group {block.directive.group!r}) "
                    f"exited with {status}, expected {block.directive.expect}{missing_code}\n"
                    f"--- block as run ---\n{source}"
                    f"--- stdout ---\n{tail(stdout.decode('utf-8', 'replace'))}\n"
                    f"--- stderr ---\n{tail(stderr.decode('utf-8', 'replace'))}")
    return notes


class DocumentationExamplesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blocks, cls.errors = collect()

    def test_directives_are_well_formed(self):
        self.assertEqual(self.errors, [], "doc-test directive errors:\n" + "\n".join(self.errors))

    def test_runnable_examples_are_accounted_for(self):
        missing = [f"{block.where} (```{block.language})" for block in unaccounted(self.blocks)]
        self.assertEqual(missing, [], "These examples use DataHorizon but have no <!-- doc-test: group=... --> or "
                         "<!-- doc-test: skip reason=\"...\" --> directive:\n" + "\n".join(missing))

    def test_examples_execute(self):
        bash, pwsh = find_bash(), shutil.which("pwsh")
        for (page, group, family), blocks in sorted(groups_of(self.blocks).items()):
            notes: list[str] = []
            with self.subTest(page=page, group=group, family=family):
                try:
                    notes = run_group(blocks, bash=bash, pwsh=pwsh)
                except GroupSkipped as skipped:
                    self.skipTest(str(skipped))
            # Report blocks skipped by skip-os even when the rest of their group ran.
            for note in notes:
                with self.subTest(page=page, group=group, skipped_block=note):
                    self.skipTest(note)


class DocTestRunnerSelfTest(unittest.TestCase):
    """The parser and runner on a throwaway fixture page, independent of the documentation content."""

    FIXTURE = (
        "# Fixture\n\n"
        "<!-- doc-test: group=demo -->\n"
        "```sh\n"
        "export PYTHONPATH=service\n"
        "PYTHONPATH=service python3 -c \"import datahorizon.cli, pathlib; pathlib.Path('made.txt').write_text('ok')\"\n"
        "test -f service/datahorizon/cli.py\n"
        "```\n\n"
        ":::tabs[sync=iface]\n"
        "=== Python\n"
        "<!-- doc-test: group=demo -->\n"
        "```python\n"
        "from datahorizon import cli\n"
        "assert open('made.txt').read() == 'ok'\n"
        "```\n"
        "=== PowerShell\n"
        "<!-- doc-test: group=demo -->\n"
        "```powershell\n"
        "$env:PYTHONPATH = \"service\"\n"
        "py -3 -c \"import datahorizon.cli, os; assert not os.path.exists('made.txt')\"\n"
        "'{\"piped\": true}' | python -c \"import json, sys; assert json.load(sys.stdin) == {'piped': True}\"\n"
        "'{}' | py -3 -c \"import json, sys; assert json.load(sys.stdin) == {}\"\n"
        "```\n"
        ":::\n\n"
        "<!-- doc-test: group=demo expect=2 expect-code=DEMO_CODE -->\n"
        "```bash\n"
        "echo '{\"code\": \"DEMO_CODE\"}'\n"
        "echo '{}' | PYTHONPATH=service python -c \"import sys; sys.exit(2)\"\n"
        "```\n\n"
        "<!-- doc-test: skip reason=\"starts the desktop app\" -->\n"
        "```sh\n"
        "python3 -m datahorizon.cli demo.dhwb info\n"
        "```\n\n"
        "```python\n"
        "from datahorizon.client import LocalService\n"
        "```\n\n"
        "<!-- doc-test: group=other skip-os=windows skip-os=posix -->\n"
        "```sh\nexit 0\n```\n\n"
        "<!-- doc-test: group=dangling -->\n"
        "Some prose instead of a block.\n"
    )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        page = Path(self.temp.name) / "guide" / "fixture.md"
        page.parent.mkdir(parents=True)
        page.write_text(self.FIXTURE, encoding="utf-8")
        self.blocks, self.errors = collect(Path(self.temp.name))

    def test_parsing_grouping_and_accounting(self):
        self.assertEqual([block.language for block in self.blocks], ["sh", "python", "powershell", "bash", "sh", "python", "sh"])
        self.assertEqual(len(self.errors), 2, self.errors)
        self.assertIn("duplicate doc-test key 'skip-os'", self.errors[0])
        self.assertIn("not followed by a fenced code block", self.errors[1])
        groups = groups_of(self.blocks)
        self.assertEqual(sorted(groups), [("guide/fixture.md", "demo", "posix"), ("guide/fixture.md", "demo", "pwsh")])
        self.assertEqual([block.directive.expect for block in groups["guide/fixture.md", "demo", "posix"]], [0, 0, 2])
        fence_line = self.FIXTURE.splitlines().index("from datahorizon.client import LocalService")  # 1-based line of the fence above
        self.assertEqual([block.line for block in unaccounted(self.blocks)], [fence_line])

    def test_shell_adaptation(self):
        adapted = adapt_shell(self.blocks[0].code, "/repo")
        self.assertNotIn("PYTHONPATH", adapted)
        self.assertIn("test -f /repo/service/datahorizon/cli.py", adapted)
        self.assertEqual(adapt_shell("a | PYTHONPATH=service python3 x && PYTHONPATH=service python y\n", "/r"),
                         "a | python3 x && python y\n")
        self.assertEqual(adapt_pwsh('$env:PYTHONPATH = "service"\npython examples/x.py\n', "C:/r"), "python C:/r/examples/x.py\n")

    def test_groups_run_in_one_directory_with_expected_status(self):
        groups = groups_of(self.blocks)
        try:
            run_group(groups["guide/fixture.md", "demo", "posix"], bash=find_bash(), pwsh=None)
        except GroupSkipped as skipped:
            self.skipTest(str(skipped))

    def test_powershell_group_runs_when_pwsh_is_available(self):
        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("pwsh is not on PATH")
        run_group(groups_of(self.blocks)["guide/fixture.md", "demo", "pwsh"], bash=None, pwsh=pwsh)

    def test_failures_show_the_block_and_its_output(self):
        block = Block("p.md", 1, "python", "print('visible output')\nraise SystemExit(3)\n", Directive(1, group="g"))
        with self.assertRaises(AssertionError) as caught:
            run_group([block], bash=None, pwsh=None)
        message = str(caught.exception)
        self.assertIn("exited with 3, expected 0", message)
        self.assertIn("raise SystemExit(3)", message)
        self.assertIn("visible output", message)

    def test_expected_failure_must_carry_the_expected_error_code(self):
        # An unrelated failure with the same exit status (a traceback exits 1) must not pass.
        block = Block("p.md", 1, "python", "import missing_module_for_doc_test\n",
                      Directive(1, group="g", expect=1, expect_code="DATA_REPAIR_REQUIRED"))
        with self.assertRaises(AssertionError) as caught:
            run_group([block], bash=None, pwsh=None)
        self.assertIn("error code DATA_REPAIR_REQUIRED (not found in output)", str(caught.exception))
        self.assertEqual(parse_directive("group=g expect=1", 1)[1],
                         "a non-zero expect=<status> needs expect-code=<CODE>, so an unrelated failure "
                         "(a traceback or usage error) cannot pass")

    def test_a_hung_block_times_out(self):
        global BLOCK_TIMEOUT_SECONDS
        saved, BLOCK_TIMEOUT_SECONDS = BLOCK_TIMEOUT_SECONDS, 1
        self.addCleanup(lambda: globals().__setitem__("BLOCK_TIMEOUT_SECONDS", saved))
        block = Block("p.md", 1, "python", "import time\ntime.sleep(60)\n", Directive(1, group="g"))
        with self.assertRaises(AssertionError) as caught:
            run_group([block], bash=None, pwsh=None)
        self.assertIn("exited with timeout after 1 s", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
