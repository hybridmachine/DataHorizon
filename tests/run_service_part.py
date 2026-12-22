# SPDX-License-Identifier: GPL-3.0-only
"""Run one part of the Python suite: every PARTS-th test file, subdirectories included, so new files join by themselves."""
import argparse
from pathlib import Path
import sys
import unittest


def part_files(part, parts):
    root = Path(__file__).resolve().parent
    files = sorted(".".join(path.relative_to(root).with_suffix("").parts) for path in root.rglob("test_*.py"))
    return files[part-1::parts]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", type=int)
    parser.add_argument("parts", type=int)
    args = parser.parse_args()
    if not 1 <= args.part <= args.parts:
        parser.error("part must be from 1 to parts")
    names = part_files(args.part, args.parts)
    print(f"Running part {args.part} of {args.parts} ({len(names)} files)", flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
