# SPDX-License-Identifier: GPL-3.0-only
"""Verify a relocated installation from a neutral directory, without developer overrides."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time


def check_ended_cli(command, python, folder, environment):
    """When the CLI program of Windows is ended from outside, its Python and its service must end too."""
    shell = Path(environment.get('SYSTEMROOT', r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'

    def running():
        listing = subprocess.run([str(shell), '-NoProfile', '-Command', 'Get-Process python -ErrorAction SilentlyContinue | ForEach-Object Path'],
                                 capture_output=True, text=True, timeout=30)
        return sum(os.path.samefile(line, python) for line in listing.stdout.splitlines() if os.path.isfile(line))

    def wait_for(done):
        deadline = time.monotonic()+20
        while not done(count := running()) and time.monotonic() < deadline:
            time.sleep(.2)
        return count

    # This command waits for its input after it has started the service.
    program = subprocess.Popen(command, cwd=folder, env=environment, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        started = wait_for(lambda count: count >= 2)
    finally:
        program.terminate()
        program.wait(timeout=10)
        program.stdin.close()
    left = wait_for(lambda count: count == 0)
    if started < 2 or left:
        raise RuntimeError(f'Ending the CLI program left {left} of its {started} Python processes')


def smoke(prefix):
    prefix=Path(prefix).resolve()
    relative="DataHorizon.app/Contents/MacOS/DataHorizon" if sys.platform=="darwin" else "bin/DataHorizon.exe" if os.name=="nt" else "bin/DataHorizon"
    service="DataHorizon.app/Contents/Resources/service/datahorizon/launch.py" if sys.platform=="darwin" else "share/datahorizon/service/datahorizon/launch.py"
    for path in prefix.rglob("*"):
        if path.is_symlink() and not path.resolve().is_relative_to(prefix):
            raise ValueError("Installation contains a symlink outside its prefix: "+str(path.relative_to(prefix)))
    environment={k:v for k,v in os.environ.items() if not k.startswith(("PYTHON","DATAHORIZON_")) and k not in ("QT_QPA_PLATFORM","QT_PLUGIN_PATH","QT_QPA_PLATFORM_PLUGIN_PATH","QML2_IMPORT_PATH")}
    if os.name == "nt":
        # GUI-subsystem Qt applications otherwise route qCritical to the
        # debugger even when the smoke test has redirected standard error.
        environment["QT_FORCE_STDERR_LOGGING"] = "1"
    runtime = 'DataHorizon.app/Contents/Resources/runtime/bin/python3' if sys.platform=='darwin' else 'share/datahorizon/runtime/python.exe'
    bundled = (sys.platform=='darwin' or os.name=='nt') and (prefix/runtime).is_file()
    if bundled:
        system = environment.get('SYSTEMROOT', r'C:\Windows')
        environment['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin' if sys.platform=='darwin' else system + r'\System32;' + system
        if os.name == 'nt' and any(shutil.which(name, path=environment['PATH']) for name in ('python', 'python3')):
            raise RuntimeError('The check of a bundled runtime needs a PATH without Python')
    with tempfile.TemporaryDirectory(prefix="datahorizon-install-") as temp:
        relocated=Path(temp)/"relocated"; shutil.copytree(prefix,relocated,symlinks=True)
        command=[str(relocated/relative),"--smoke-test"]
        result=subprocess.run(command,cwd=temp,env=environment,capture_output=True,text=True,timeout=30)
        if result.returncode: raise RuntimeError(f"Relocated installed application failed ({result.returncode}): {result.stdout} {result.stderr}")
        python=str(relocated/runtime) if bundled else sys.executable
        api=subprocess.run([python,'-I','-B',str(Path(__file__).with_name('installed_m3_m5.py')),str((relocated/service).parent.parent)],cwd=temp,env=environment,capture_output=True,text=True,timeout=30)
        if api.returncode:raise RuntimeError('Relocated SDK/service and recovery checks failed: '+api.stdout+' '+api.stderr)
        supplies = subprocess.run(
            [python, "-I", "-B", str(Path(__file__).with_name("qualify_supplies_interchange.py")),
             "--installed-service", str((relocated/service).parent.parent)],
            cwd=temp, env=environment, capture_output=True, text=True, timeout=60)
        if supplies.returncode:
            raise RuntimeError("Relocated Supplies interchange failed: "+supplies.stdout+" "+supplies.stderr)
        # Use the same isolated entry point even without a native CLI wrapper.
        cli_command = ([str(relocated/('DataHorizon.app/Contents/MacOS/datahorizon-cli' if sys.platform=='darwin' else 'bin/datahorizon-cli.exe'))] if bundled
                       else [python, '-I', '-B', str((relocated/service).with_name('launch_cli.py'))])

        def run_cli(*arguments, **options):
            cli = subprocess.run([*cli_command, *arguments], cwd=temp, env=environment,
                                 capture_output=True, text=True, timeout=20, **options)
            if cli.returncode:
                raise RuntimeError('Installed managed CLI failed: '+cli.stdout+' '+cli.stderr)
            return json.loads(cli.stdout)

        cli_book = str(Path(temp)/'cli.dhwb')
        cli_copy = str(Path(temp)/'backup.dhwb')
        run_cli(cli_book, 'create')
        run_cli(cli_book, 'set', 'A1', '=SUM(7,13.5)')
        if run_cli(cli_book, 'read', 'A1')['cells'][0]['value'] != 20.5:
            raise RuntimeError('Installed CLI calculation result differs')
        result = run_cli(cli_book, 'snapshot', cli_copy)
        if result != dict(path=str(Path(cli_copy).resolve()), outcome="committed"):
            raise RuntimeError('Installed CLI did not acknowledge the selected copy')
        run_cli(cli_book, 'set', 'A1', '8')
        if not run_cli(cli_copy, 'inspect')['inputs']['inputs_valid']:
            raise RuntimeError('Installed CLI native copy failed inspection')
        if (run_cli(cli_copy, 'read', 'A1')['cells'][0]['value'] != 20.5
                or run_cli(cli_book, 'read', 'A1')['cells'][0]['value'] != 8):
            raise RuntimeError('Installed CLI did not preserve independent workbook results')

        if bundled:
            # Programs pipe UTF-8 JSON, no matter which code page the computer has.
            text = 'café 東京'
            edit = json.dumps(dict(action='edit', cells=[dict(row=3, col=1, source=text)]), ensure_ascii=False).encode()
            applied = subprocess.run([*cli_command, cli_book, 'apply'], cwd=temp, env=environment, input=edit, capture_output=True, timeout=20)
            found = subprocess.run([*cli_command, cli_book, 'read', 'A3'], cwd=temp, env=environment, capture_output=True, timeout=20)
            if applied.returncode or found.returncode or json.loads(found.stdout)['cells'][0]['value'] != text:
                raise RuntimeError(f'The installed CLI changed piped text: {applied.stderr} {found.stdout} {found.stderr}')
        if bundled and os.name == 'nt':
            check_ended_cli([*cli_command, cli_book, 'charts', 'create'], Path(python), temp, environment)

        # Every process of the app must use the SQLite that the runtime carries: a script, the CLI, the service and Python workers.
        sqlite = None
        if bundled:
            handler = Path(temp)/'sqlite_handler.py'
            handler.write_text('import sqlite3\n\n\ndef on_change(context, changes):\n    context.set("Sheet1!B1", sqlite3.sqlite_version)\n')
            version_book = str(Path(temp)/'sqlite.dhwb')
            run_cli(version_book, 'create')
            run_cli('--handler', str(handler), version_book, 'set', 'A1', '1')
            query = 'SELECT sqlite_version()'
            script = subprocess.run([python, '-I', '-B', '-c', 'import sqlite3; print(sqlite3.sqlite_version)'], cwd=temp,
                                    env=environment, capture_output=True, text=True, timeout=20)
            found = dict(plain_script=script.stdout.strip(), cli=run_cli(version_book, 'direct-sql', query)['rows'][0][0],
                         service=run_cli(version_book, 'query', 'run', input=json.dumps(dict(sql=query)))['rows'][0]['values'][0],
                         python_handler=run_cli(version_book, 'read', 'B1')['cells'][0]['value'])
            # The Windows runtime uses the SQLite of its archive. The macOS app has one of its own.
            name, key = (('sqlite/macos-arm64.json', 'sqlite_version') if sys.platform=='darwin'
                         else ('runtime-windows-x64.json', 'included_sqlite_version'))
            sqlite = json.loads((Path(__file__).resolve().parents[1]/'packaging'/name).read_text(encoding='utf-8'))[key]
            if set(found.values()) != {sqlite}:
                raise RuntimeError(f'The installed app does not use SQLite {sqlite} everywhere: {found}')

        output = Path(temp)/"export.ods"
        report = Path(temp)/"missing"/"report.json"
        failed_report = subprocess.run([*cli_command, cli_copy, "export-spreadsheet", str(output),
                                        "--report-json", str(report)], cwd=temp, env=environment,
                                       capture_output=True, text=True, timeout=30)
        diagnostic = json.loads(failed_report.stderr)
        if (failed_report.returncode != 1 or diagnostic["code"] != "EXPORT_REPORT_FAILED"
                or diagnostic["outcome"] != "committed" or diagnostic["path"] != str(output)
                or report.exists() or diagnostic["receipt"]["sha256"] != hashlib.sha256(output.read_bytes()).hexdigest()):
            raise RuntimeError("Installed CLI lost the completed export after a report failure")

        # A broken override must fail before the smoke timeout, even when the
        # installed app includes a working runtime. Keep the chosen path private.
        bad_python = str(Path(temp)/'missing-private-interpreter')
        failed = subprocess.run(command, cwd=temp, env={**environment, "DATAHORIZON_PYTHON": bad_python},
                                capture_output=True, text=True, timeout=10)
        if (failed.returncode != 4 or 'Python 3.11+ with SQLite' not in failed.stderr
                or 'DATAHORIZON_PYTHON' not in failed.stderr
                or 'missing-private-interpreter' in failed.stdout + failed.stderr):
            raise RuntimeError("Invalid interpreter did not produce a safe startup diagnostic")
        if bundled:
            interpreter = Path(python)
            held = interpreter.with_name("python3.disabled")
            interpreter.rename(held)
            try:
                missing = subprocess.run(command, cwd=temp, env=environment, capture_output=True, text=True, timeout=10)
                cli = subprocess.run([*cli_command, cli_book, 'read', 'A1'], cwd=temp, env=environment, capture_output=True, text=True, timeout=10)
            finally:
                held.rename(interpreter)
            if missing.returncode != 4 or "installed Python runtime is incomplete" not in missing.stderr:
                raise RuntimeError("Missing bundled Python did not produce an explicit runtime error")
            if cli.returncode != 127 or not cli.stderr.strip() or cli.stdout:
                raise RuntimeError(f"The CLI did not explain the missing bundled Python: {cli.returncode} {cli.stdout} {cli.stderr}")
            if os.name == 'nt':
                # Python starts, but cannot load its own library. Windows must not open a dialog that waits for somebody.
                library = interpreter.with_name("python313.dll")
                held = library.with_suffix(".disabled")
                library.rename(held)
                try:
                    missing = subprocess.run(command, cwd=temp, env=environment, capture_output=True, text=True, timeout=10)
                    cli = subprocess.run([*cli_command, cli_book, 'read', 'A1'], cwd=temp, env=environment, capture_output=True, text=True, timeout=10)
                finally:
                    held.rename(library)
                if missing.returncode != 4 or "Check the bundled interpreter" not in missing.stderr:
                    raise RuntimeError(f"A damaged bundled Python did not produce a runtime error: {missing.returncode} {missing.stderr}")
                if cli.returncode != 127 or "incomplete" not in cli.stderr:
                    raise RuntimeError(f"The CLI did not explain the damaged bundled Python: {cli.returncode} {cli.stderr}")
        launcher=relocated/service; disabled=launcher.with_name("launch.disabled")
        launcher.rename(disabled)
        try: missing=subprocess.run(command,cwd=temp,env=environment,capture_output=True,text=True,timeout=10)
        finally: disabled.rename(launcher)
        if missing.returncode!=4 or "installation is incomplete" not in missing.stderr:
            raise RuntimeError("Missing installed launcher did not fail explicitly; development fallback may be masking an incomplete package")
    return {"platform":platform.system(),"relocated_managed_edit_calculation":True,"temporal_types_and_ten_functions":True,"m3_m5_installed_sdk_service":True,"developer_overrides_removed":True,
            "native_snapshot_recovery":True,"cli_snapshot_recovery":True,
            "supplies_interchange":json.loads(supplies.stdout),
            "sdk_protected_export":True,"cli_export_report_failure":True,
            "reviewed_sql_and_macro_undo":True,
            "missing_bundled_runtime_fails_explicitly":True if bundled else None,
            "missing_interpreter_fails_explicitly":True,
            "missing_service_fails_explicitly":True,"python_bundled":bundled,"developer_path_removed":bundled,
            "sqlite_in_script_cli_service_and_python_handler":sqlite,
            "runtime_dependency":"Bundled checksum-pinned CPython" if bundled else "Separately installed Python",
            "clean_machine_qualified":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("prefix",type=Path); parser.add_argument("--output",type=Path)
    args=parser.parse_args(); result=smoke(args.prefix)
    if args.output: args.output.write_text(json.dumps(result,indent=2)+'\n')
    print("Relocated app, SDK and CLI passed edit, calculation, native copy, Supplies interchange and missing-service checks")
