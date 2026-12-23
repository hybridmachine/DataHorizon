# SPDX-License-Identifier: GPL-3.0-only
"""Run one part of the Python suite: every PARTS-th test file, subdirectories included, so new files join by themselves."""
import argparse
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parent


def part_files(part, parts):
    files = sorted(".".join(path.relative_to(ROOT).with_suffix("").parts) for path in ROOT.rglob("test_*.py"))
    return files[part-1::parts]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", type=int)
    parser.add_argument("parts", type=int)
    args = parser.parse_args()
    if not 1 <= args.part <= args.parts:
        parser.error("part must be from 1 to parts")
    # Discovery from the repository root also lets a test import its siblings as tests.<name>.
    sys.path.insert(1, str(ROOT.parent))
    names = part_files(args.part, args.parts)
    print(f"Running part {args.part} of {args.parts} ({len(names)} files)", flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
