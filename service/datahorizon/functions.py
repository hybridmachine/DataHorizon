# SPDX-License-Identifier: GPL-3.0-only
"""Public metadata for implemented formula functions; no workbook access."""

from copy import deepcopy

from .formulas import CATALOG

# Live mapping backed by formulas.registry.CATALOG so newly loaded modules
# appear automatically in FUNCTIONS and function_catalog().
FUNCTIONS = CATALOG


def function_catalog():
    return dict(
        version=1,
        functions=deepcopy([CATALOG[name] for name in sorted(CATALOG)]),
        notes=[
            "This catalog describes the implemented development tier, not full Excel compatibility.",
            "Formula source: at most 64 KiB UTF-8; parser: 1,024 tokens and nesting 128.",
            "Calculation is bounded by the time budget of the calling operation, 4,194,304 cells read by one formula and 8 MiB of cells read one at a time; a chain of formulas has no fixed depth and a range no fixed size.",
            "Numbers are finite binary64. Text, empty Text, blank/NULL and Booleans have explicit function-specific rules.",
        ],
    )
