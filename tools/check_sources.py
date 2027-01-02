# SPDX-License-Identifier: GPL-3.0-only
"""Check that every third-party source that a macOS release links to is still there and unchanged.

Repeat this before each public delivery. Archives are read and compared with their recorded SHA-256. They are not saved
or opened. A Git commit is pinned by its full name, so its page only has to exist.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
import urllib.error
import urllib.request

from macos_installer import third_party_sources

SAME, DIFFERENT, MISSING, UNKNOWN = 'same', 'DIFFERENT', 'MISSING', 'NOT CHECKED'


def check(entry, *, timeout=60):
    """The state of one source and a detail for people."""
    # Some hosts refuse the default agent of Python. This one names no person and no project.
    request = urllib.request.Request(entry['url'], headers={'User-Agent': 'source-check'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            if 'commit' in entry:
                return SAME, 'commit ' + entry['commit'][:12]
            digest, size = hashlib.sha256(), 0
            while block := answer.read(1 << 20):
                digest.update(block)
                size += len(block)
            expected = answer.headers.get('Content-Length')
    except urllib.error.HTTPError as error:
        error.close()
        return (MISSING if error.code in (404, 410) else UNKNOWN), f'HTTP {error.code}'
    except OSError as error:  # A failed connection says nothing about the source.
        return UNKNOWN, str(error)
    if expected and expected.isdigit() and int(expected) != size:
        return UNKNOWN, f'the download ended after {size} of {expected} bytes'
    if digest.hexdigest() != entry['sha256']:
        return DIFFERENT, f'found SHA-256 {digest.hexdigest()}, recorded {entry["sha256"]}'
    return SAME, f'{size} bytes'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parent.parent, help='checkout of the release')
    entries = third_party_sources(parser.parse_args(argv).source.resolve())
    with ThreadPoolExecutor(4) as pool:
        states = []
        for entry, (state, detail) in zip(entries, pool.map(check, entries)):
            states.append(state)
            print(f"{state}: {entry['module']} {entry['version']}, {detail}\n    {entry['url']}", flush=True)
    print(', '.join(f'{states.count(state)} {state}' for state in (SAME, DIFFERENT, MISSING, UNKNOWN) if state in states))
    return 0 if set(states) == {SAME} else 1


if __name__ == '__main__':
    sys.exit(main())
