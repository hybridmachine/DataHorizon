# SPDX-License-Identifier: GPL-3.0-only
"""Build and verify a development DMG; never claims signed-release qualification."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile


def command(*args):
    try:
        return subprocess.check_output([str(a) for a in args], text=True, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as error:
        raise RuntimeError('Command failed: '+str(args[0])+'\n'+error.output) from error


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def macho(path):
    with path.open('rb') as stream:
        return stream.read(4) in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca')


def audit(bundle):
    """Resolve non-system Mach-O dependencies within their relocated bundle."""
    bundle = bundle.resolve()
    binaries = [p for p in bundle.rglob('*') if p.is_file() and not p.is_symlink() and macho(p)]
    main = bundle / 'Contents/MacOS/DataHorizon'
    runtime_main = bundle / 'Contents/Resources/runtime/bin/python3'
    def paths(binary):
        return re.findall(r'cmd LC_RPATH\n\s*cmdsize \d+\n\s*path (.*?) \(offset', command('otool', '-l', binary))
    def expand(value, owner, executable):
        return Path(value.replace('@loader_path', str(owner.parent)).replace('@executable_path', str(executable.parent)))
    for binary in binaries:
        details = command('otool', '-l', binary)
        identifiers = re.findall(r'cmd LC_ID_DYLIB\n\s*cmdsize \d+\n\s*name (.*?) \(offset', details)
        executable = runtime_main if binary.is_relative_to(bundle/'Contents/Resources/runtime') else main
        rpaths = [expand(p, binary, executable) for p in paths(binary)]
        rpaths += [expand(p, executable, executable) for p in paths(executable)]
        for dependency in command('otool', '-L', binary).splitlines()[1:]:
            if ' (compatibility version' not in dependency:
                continue  # Universal binaries repeat per-architecture headings.
            dependency = dependency.strip().split(' (compatibility')[0]
            if dependency in identifiers:
                continue  # A dylib's own install ID is not a loaded dependency.
            if dependency.startswith(('/System/Library/', '/usr/lib/')):
                continue
            candidates = [p/dependency[len('@rpath/'):] for p in rpaths] if dependency.startswith('@rpath/') else [expand(dependency, binary, executable)]
            if not any(p.exists() and p.resolve().is_relative_to(bundle) for p in candidates):
                raise ValueError(f'Unresolved/external dependency in {binary.relative_to(bundle)}: {dependency}')
        versions = re.findall(r'\bminos (\d+(?:\.\d+)*)', details)
        if any(tuple(map(int, version.split('.'))) > (15, 0, 0) for version in versions):
            raise ValueError(f'Binary exceeds macOS 15 baseline: {binary.relative_to(bundle)} {versions}')
    command('codesign', '--verify', '--deep', '--strict', bundle)
    return {'macho_files':len(binaries), 'all_non_system_dependencies_internal':True, 'strict_signature_verified':True}


def verify_materials(bundle, root):
    """Compare the pinned build's shipped notices and font with the source archive inputs."""
    resources = bundle / 'Contents/Resources'
    files = {Path(name): Path('licenses') / name for name in ('COPYING', 'LICENSES.md')}
    for name in ('DejaVuSans.ttf', 'LICENSE-DejaVu.txt', 'DejaVuSans-metrics.json'):
        path = Path('service/datahorizon/fonts') / name
        files[path] = path
    for source, target in [('packaging/python', 'licenses/python'),
                           ('packaging/qt/6.12.0', 'licenses/qt-6.12.0')]:
        entries = command('git', '-C', root, 'ls-files', '-z', '--', source).split('\0')
        if not any(entries):
            raise ValueError('Missing source materials for ' + source)
        for entry in filter(None, entries):
            files[Path(entry)] = Path(target) / Path(entry).relative_to(source)
    for source, target in files.items():
        installed = resources / target
        if not installed.is_file() or sha256(installed) != sha256(root / source):
            raise ValueError('Missing or changed distribution material: ' + str(target))
    frameworks = sorted(p.stem for p in (bundle / 'Contents/Frameworks').glob('*.framework'))
    if set(frameworks) != {'QtCore', 'QtDBus', 'QtGui', 'QtNetwork', 'QtSvg', 'QtWidgets'}:
        raise ValueError('Review Qt source and notice coverage for ' + str(frameworks))
    return {'verified_files': len(files), 'frameworks': frameworks,
            'plugins': sorted(p.name for p in (bundle / 'Contents/PlugIns').rglob('*.dylib'))}


def third_party_sources(root):
    """The exact source of every bundled component; raises when one is missing or incomplete."""
    def read(name):
        return json.loads((root / 'packaging' / name).read_text(encoding='utf-8'))
    python, runtime, sqlite = read('python/sources.json'), read('runtime-macos-arm64.json'), read('sqlite/macos-arm64.json')
    entries = read('qt/6.12.0/sources.json') + python + read('fonts/sources.json')
    entries.append({'module': 'python-build-standalone build archive', 'version': runtime['release'],
                    'sha256': runtime['provenance_archive_sha256'], 'url': runtime['provenance_archive_url']})
    # The interpreter still contains the SQLite of its own build, so both versions are listed.
    entries.append({'module': 'sqlite amalgamation', 'version': sqlite['sqlite_version'], **sqlite['sqlite']})
    for entry in entries:
        # A repository tree has no stable archive checksum, so it is pinned by its full Git commit.
        pinned = (re.fullmatch('[0-9a-f]{40}', entry['commit']) and entry['commit'] in entry['url'] if 'commit' in entry
                  else re.fullmatch('[0-9a-f]{64}', entry.get('sha256', '')))
        if not (entry.get('module') and entry.get('version') and entry.get('url', '').startswith('https://') and pinned):
            raise ValueError('Incomplete source entry: ' + str(entry.get('module')))
    versions = {entry['module']: entry['version'] for entry in entries}
    missing = {'qtbase', 'qtsvg', 'dejavu-fonts'} - set(versions)
    if missing:
        raise ValueError('No source entry for bundled components: ' + ', '.join(sorted(missing)))
    if {versions['qtbase'], versions['qtsvg']} != {'6.12.0'}:
        raise ValueError('Qt sources do not match the shipped Qt 6.12.0')
    if (versions.get('cpython'), versions.get('python-build-standalone')) != (runtime['python_version'], runtime['release']):
        raise ValueError('Python sources do not match the pinned runtime')
    if (sqlite['python_version'], sqlite['sqlite_version']) != (runtime['python_version'], runtime.get('sqlite_version')):
        raise ValueError('The SQLite module does not match the pinned runtime')
    covered = {name for entry in python for name in entry.get('libraries', ())}
    # The runtime ships its own Tcl and Tk, although its build record marks them as system libraries.
    linked = {link['name'] for variants in read('python/PYTHON.json')['build_info']['extensions'].values()
              for variant in variants for link in variant.get('links') or ()
              if not link.get('framework') and (not link.get('system') or link['name'].startswith('tcl'))}
    if linked - covered:
        raise ValueError('No source entry for bundled libraries: ' + ', '.join(sorted(linked - covered)))
    return entries


def write_source_files(root, head, output):
    """Archive DataHorizon's own source and list where to get everyone else's."""
    entries = third_party_sources(root)
    lines = ['# Source code for this DataHorizon release', '',
             f'DataHorizon was built from Git commit `{head}`. That exact source, with its build and',
             'installation scripts, is `DataHorizon-source.tar.gz`, offered beside the disk image.', '',
             'DataHorizon does not change the source of the components below. Each link is the exact version used.',
             'Check a downloaded archive against its SHA-256. Repository links name a full Git commit.',
             'If a link stops working, report it to the DataHorizon project so it can be replaced.', '',
             '| Component | Version | Source | SHA-256 or Git commit |', '| --- | --- | --- | --- |']
    lines += [f"| {e['module']} | {e['version']} | <{e['url']}> | `{e.get('sha256') or e['commit']}` |" for e in entries]
    (output / 'SOURCES.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    command('git', '-C', root, 'archive', '--format=tar.gz', '--prefix=DataHorizon/',
            '--output=' + str(output / 'DataHorizon-source.tar.gz'), head)


def build(prefix, output, root):
    if sys.platform != 'darwin':
        raise ValueError('The native DMG builder requires macOS')
    if command('git', '-C', root, 'status', '--porcelain').strip():
        raise ValueError('Commit all source changes before building a source-bound installer')
    head = command('git', '-C', root, 'rev-parse', 'HEAD').strip()
    app = prefix / 'DataHorizon.app'
    provenance = json.loads((app/'Contents/Resources/source.json').read_text())
    if provenance['source_commit'] != head:
        raise ValueError('Installed bundle is from another source commit; reconfigure/build/install')
    result = {'source_commit':head, 'platform':'macOS 15+ ARM64', 'audit':audit(app),
              'materials': verify_materials(app, root),
              'developer_id_signed':False, 'notarized':False, 'clean_machine_qualified':False,
              'release_qualified':False, 'files':[]}
    output.mkdir(parents=True, exist_ok=False)
    write_source_files(root, head, output)
    temp = tempfile.mkdtemp(prefix='datahorizon-dmg-')
    safe_to_remove = True
    try:
        stage = Path(temp)/'stage';stage.mkdir()
        shutil.copytree(app,stage/app.name,symlinks=True)
        (stage/'Applications').symlink_to('/Applications',target_is_directory=True)
        (stage/'READ ME.txt').write_text('DataHorizon development preview for macOS 15+ Apple Silicon.\nCopy DataHorizon.app to Applications to install. Workbooks store edits automatically.\nThis ad-hoc signed development image is not Developer ID signed or notarized.\nClean-machine and physical/VoiceOver acceptance remain pending.\nSee SOURCES.md for the source code of every component.\n')
        shutil.copyfile(output/'SOURCES.md', stage/'SOURCES.md')
        image = output/'DataHorizon-macOS-arm64-development.dmg'
        command('hdiutil','create','-quiet','-format','UDZO','-volname','DataHorizon Development','-srcfolder',stage,image)
        mount = Path(temp)/'mounted';mount.mkdir()
        attached = False
        try:
            safe_to_remove = False
            receipt = plistlib.loads(subprocess.check_output(['hdiutil','attach','-readonly','-nobrowse','-mountpoint',str(mount),'-plist',str(image)]))
            attached = any(Path(e.get('mount-point','/')).resolve()==mount.resolve() for e in receipt['system-entities'])
            if not attached:
                raise ValueError('Owned disk image mount was not confirmed')
            result['mounted_audit'] = audit(mount/app.name)
            if verify_materials(mount/app.name, root) != result['materials']:
                raise ValueError('Mounted framework, plugin or notice inventory differs')
            if sha256(mount/'SOURCES.md') != sha256(output/'SOURCES.md'):
                raise ValueError('Mounted source list differs')
            if (mount/'Applications').readlink()!=Path('/Applications'):
                raise ValueError('Installer application destination link differs')
            # Copy the mounted app into a private installation prefix, then use
            # the same relocated GUI/CLI/SDK smoke contract as ordinary installs.
            installed=Path(temp)/'installed';installed.mkdir()
            shutil.copytree(mount/app.name,installed/app.name,symlinks=True)
            smoke_report=Path(temp)/'smoke.json'
            command(sys.executable,root/'tests/package_smoke.py',installed,'--output',smoke_report)
            result['mounted_copy_smoke']=json.loads(smoke_report.read_text())
        finally:
            if attached:
                command('hdiutil','detach',mount)
                safe_to_remove = True
    finally:
        if safe_to_remove:
            shutil.rmtree(temp)
        else:
            print('Disk-image cleanup needs inspection; preserved '+temp, file=sys.stderr)
    for path in sorted(output.iterdir()):
        result['files'].append({'name':path.name,'bytes':path.stat().st_size,'sha256':sha256(path)})
    result['limits']=['Development signing only. This builder does not use Developer ID or notarization.',
                     'Mounted/relocated smoke is not an actual clean-machine run',
                     'Confirming the linked source archives and distribution review remain release gates']
    (output/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(build(args.prefix.resolve(),args.output.resolve(),Path(__file__).resolve().parents[1]),indent=2))
