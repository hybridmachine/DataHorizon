# SPDX-License-Identifier: GPL-3.0-only
"""Sign a tested development build with Developer ID, then verify it after notarization.

Notarization and stapling happen between the two commands, by the owner. Neither
command uploads anything, and neither prints the signing identity.
"""
import argparse
import contextlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

from build_sqlite import FOLDER, record, recorded
from macos_installer import audit, command, macho, sha256, verify_materials

IMAGE = 'DataHorizon-arm64-candidate.dmg'
AUTHORITY = 'Authority=Developer ID Application:'


def developer_id(listing):
    """The one Developer ID Application identity in `security find-identity` output."""
    found = set(re.findall(r'\) ([0-9A-F]{40}) "Developer ID Application: ', listing))
    if len(found) != 1:
        raise ValueError(f'Signing needs exactly one Developer ID Application identity, found {len(found)}')
    return found.pop()


def signing_order(app, binaries):
    """Inner code first: a signature covers the code already nested inside it."""
    contents = app / 'Contents'
    frameworks = {parent for binary in binaries for parent in binary.parents
                  if parent.suffix == '.framework' and parent.parent == contents / 'Frameworks'}
    loose = [binary for binary in binaries
             if binary != contents / 'MacOS/DataHorizon' and not frameworks.intersection(binary.parents)]
    return sorted(loose) + sorted(frameworks) + [app]


def check_revision(source, installed, manifest):
    if not source == installed == manifest:
        raise ValueError(f'The files come from different source commits: source {source}, build {installed}, manifest {manifest}')


def redact(text, identity):
    text = text.replace(identity, '<identity>')
    return re.sub(r'(Developer ID Application: |TeamIdentifier=)[^\n"]*', r'\1<redacted>', text)


def _codesign(path, identity, *arguments):
    result = subprocess.run(['codesign', *arguments, str(path)], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f'codesign failed for {path.name}: ' + redact(result.stdout, identity)[-300:])
    return result.stdout


def check_signature(path, identity, runtime=True):
    _codesign(path, identity, '--verify', '--strict')
    details = _codesign(path, identity, '-d', '--verbose=4')
    if AUTHORITY not in details or 'Timestamp=' not in details or (runtime and not re.search(r'flags=\S*runtime', details)):
        raise RuntimeError('Incomplete Developer ID signature: ' + path.name)


def sign_path(path, identity, runtime=True):
    options = ['--options', 'runtime'] if runtime else []
    _codesign(path, identity, '--force', '--timestamp', *options, '--sign', identity)
    check_signature(path, identity, runtime)


def sign_app(app, binaries, identity):
    """Sign every binary and then the app. A signature changes the SQLite module, so its manifest gets the new checksum."""
    module = app / 'Contents/Resources/runtime' / FOLDER
    version = recorded(module)['sqlite_version']  # Refuses a module that changed after its checksum was written.
    for path in signing_order(app, binaries):
        if path == app:
            record(module, version)
        sign_path(path, identity)


def _head(source):
    if command('git', '-C', source, 'status', '--porcelain').strip():
        raise ValueError('Commit all source changes before signing or verifying a candidate')
    return command('git', '-C', source, 'rev-parse', 'HEAD').strip()


def _artifacts(artifacts):
    manifest, sources = artifacts / 'manifest.json', artifacts / 'SOURCES.md'
    for path in (manifest, sources):
        if not path.is_file():
            raise ValueError('The artifacts folder has no ' + path.name)
    recorded = json.loads(manifest.read_text(encoding='utf-8'))
    if sha256(sources) not in [item['sha256'] for item in recorded['files'] if item['name'] == sources.name]:
        raise ValueError('SOURCES.md differs from the one recorded in the manifest')
    return recorded, sources


def sign(source, prefix, artifacts, output):
    manifest, sources = _artifacts(artifacts)
    revision = _head(source)
    built = prefix / 'DataHorizon.app'
    stamp = json.loads((built / 'Contents/Resources/source.json').read_text(encoding='utf-8'))
    check_revision(revision, stamp['source_commit'], manifest['source_commit'])
    if not manifest['mounted_copy_smoke']['python_bundled']:
        raise ValueError('The development image was not tested with its bundled Python')
    identity = developer_id(command('security', 'find-identity', '-v', '-p', 'codesigning'))
    output.mkdir(parents=True)
    stage = output / 'stage'
    app = stage / built.name
    shutil.copytree(built, app, symlinks=True)
    if verify_materials(app, source) != manifest['materials'] or audit(app) != manifest['audit']:
        raise ValueError('The installed app differs from the tested development image')
    binaries = [p for p in app.rglob('*') if p.is_file() and not p.is_symlink() and macho(p)]
    sign_app(app, binaries, identity)
    for binary in binaries:
        check_signature(binary, identity)
    report = {'source_commit': revision, 'audit': audit(app), 'timestamped_runtime_signatures': len(binaries),
              'developer_id_signed': True, 'notarized': False, 'clean_machine_qualified': False, 'release_qualified': False}
    command(sys.executable, source / 'tests/package_smoke.py', stage, '--output', output / 'signed-smoke.json')
    _codesign(app, identity, '--verify', '--deep', '--strict')
    (stage / 'Applications').symlink_to('/Applications', target_is_directory=True)
    shutil.copyfile(sources, stage / sources.name)
    image = output / IMAGE
    command('hdiutil', 'create', '-quiet', '-format', 'UDZO', '-volname', 'DataHorizon', '-srcfolder', stage, image)
    sign_path(image, identity, runtime=False)
    command('hdiutil', 'verify', image)
    report.update(image_bytes=image.stat().st_size, sha256=sha256(image))
    (output / 'signed.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


@contextlib.contextmanager
def _workspace():
    """A private folder, removed even after a failed check unless the image is still mounted in it."""
    work = Path(tempfile.mkdtemp(prefix='datahorizon-candidate-'))
    try:
        yield work
    finally:
        if os.path.ismount(work / 'mounted'):  # Path.is_mount needs Python 3.12 on Windows, where the tests run too.
            print('The disk image is still mounted; preserved ' + str(work), file=sys.stderr)
        else:
            shutil.rmtree(work)


@contextlib.contextmanager
def _mounted(image, work):
    mount = work / 'mounted'
    mount.mkdir()
    receipt = plistlib.loads(subprocess.check_output(
        ['hdiutil', 'attach', '-readonly', '-nobrowse', '-mountpoint', str(mount), '-plist', str(image)]))
    try:
        if not any(Path(e.get('mount-point', '/')).resolve() == mount.resolve() for e in receipt['system-entities']):
            raise ValueError('Owned disk image mount was not confirmed')
        yield mount
    finally:
        command('hdiutil', 'detach', mount)


def _smoke(app, source, work):
    """Run the installed copy the way a user without developer tools would."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(('DATAHORIZON_', 'PYTHON', 'QT_', 'QML'))}
    env['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin'

    def run(*arguments):
        result = subprocess.run([str(a) for a in arguments], cwd=work, env=env, timeout=90, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'{Path(arguments[0]).name} failed: ' + (result.stderr or result.stdout)[-500:])
        return result.stdout

    def value(book):
        return json.loads(run(cli, book, 'read', 'A1'))['cells'][0]['value']

    gui, cli = app / 'Contents/MacOS/DataHorizon', app / 'Contents/MacOS/datahorizon-cli'
    python, service = app / 'Contents/Resources/runtime/bin/python3', app / 'Contents/Resources/service'
    run(gui, '--relational-smoke-test')
    run(gui, '--smoke-test')
    sdk = run(python, '-I', '-B', source / 'tests/installed_m3_m5.py', service).strip()
    supplies = json.loads(run(python, '-I', '-B', source / 'tests/qualify_supplies_interchange.py', '--installed-service', service))
    book, saved = work / 'fresh.dhwb', work / 'backup.dhwb'
    run(cli, book, 'create')
    run(cli, book, 'set', 'A1', '=SUM(7,13.5)')
    before = value(book)
    outcome = json.loads(run(cli, book, 'snapshot', saved))['outcome']
    run(cli, book, 'set', 'A1', '8')
    if (before, outcome, value(saved), value(book)) != (20.5, 'committed', 20.5, 8):
        raise RuntimeError('The installed CLI did not calculate, snapshot and edit as expected')
    return {'gui_smoke': True, 'relational_smoke': True, 'cli_snapshot': True, 'sdk': sdk, 'supplies': supplies,
            'developer_path_removed': True}


def verify(source, artifacts, output):
    manifest, sources = _artifacts(artifacts)
    report = json.loads((output / 'signed.json').read_text(encoding='utf-8'))
    check_revision(_head(source), report['source_commit'], manifest['source_commit'])
    image = output / IMAGE
    command('xcrun', 'stapler', 'validate', image)
    command('codesign', '--verify', '--strict', image)
    command('spctl', '--assess', '--type', 'open', '--context', 'context:primary-signature', '-v', image)
    report.update(notarized=True, staple_validated=True, gatekeeper_dmg=True,
                  stapled_sha256=sha256(image), stapled_bytes=image.stat().st_size)
    with _workspace() as work, _mounted(image, work) as mount:
        app = mount / 'DataHorizon.app'
        report['mounted_audit'] = audit(app)
        if verify_materials(app, source) != manifest['materials']:
            raise ValueError('Mounted framework, plugin or notice inventory differs')
        if not (mount / sources.name).is_file() or sha256(mount / sources.name) != sha256(sources):
            raise ValueError('Mounted source list differs')
        if (mount / 'Applications').readlink() != Path('/Applications'):
            raise ValueError('Installer application destination link differs')
        local = work / 'installed' / app.name
        shutil.copytree(app, local, symlinks=True)
        command('codesign', '--verify', '--deep', '--strict', local)
        command('spctl', '--assess', '--type', 'execute', '-v', local)
        report['gatekeeper_app'] = True
        report.update(_smoke(local, source, work))
        command('codesign', '--verify', '--deep', '--strict', local)
    report['detached'] = True
    report['limits'] = ['Verified on a development Mac. Clean-machine installation is a separate check.',
                        'Physical input and VoiceOver acceptance are separate checks.']
    (output / 'verified.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    actions = parser.add_subparsers(dest='action', required=True)
    for name in ('sign', 'verify'):
        action = actions.add_parser(name)
        action.add_argument('--source', type=Path, required=True, help='clean checkout of the tested commit')
        action.add_argument('--artifacts', type=Path, required=True, help='output folder of macos_installer.py')
        action.add_argument('--output', type=Path, required=True, help='folder for the signed image and reports')
        if name == 'sign':
            action.add_argument('--prefix', type=Path, required=True, help='folder holding the installed DataHorizon.app')
    paths = {name: value.resolve() for name, value in vars(parser.parse_args(argv)).items() if name != 'action'}
    print(json.dumps((sign if 'prefix' in paths else verify)(**paths), indent=2))


if __name__ == '__main__':
    main()
