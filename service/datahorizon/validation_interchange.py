# SPDX-License-Identifier: GPL-3.0-only
"""Shared bounds and reporting for foreign validation records."""
from . import validations as v
from .engine import EngineError, encoded
from .formula import FormulaError

CATEGORY = "sheet.data_validation"


def arguments(source, separators=";"):
    """Split only at top-level separators, keeping quoted and nested values intact."""
    depth = 0
    quote = None
    start = 0
    for i, char in enumerate(source):
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char in separators and depth == 0:
            yield source[start:i].strip()
            start = i + 1
    if quote or depth:
        raise ValueError()
    yield source[start:].strip()


class Collector:
    def __init__(self, sheet, report, budget):
        self.sheet, self.report, self.budget = sheet, report, budget
        self.rules = []
        self.size = len(encoded({"rules": []}))
        self.seen = {}
        self.excess = 0

    def note(self, detail, severity="omitted"):
        self.report.add(CATEGORY, severity, detail, sheet=self.sheet)

    def accept(self, parse, *, extension=False):
        if (len(self.rules) >= v.MAX_RULES_PER_SHEET or
                self.budget.validation_count >= v.MAX_RULES_PER_WORKBOOK):
            self.excess += 1
            return
        try:
            raw = parse()
            rule = v.validate_rule(raw)
            key = encoded({k: val for k, val in rule.items() if k != "id"})
            if key in self.seen and self.seen[key] != extension:
                return
            size = len(encoded(rule).encode()) + bool(self.rules)
            if self.size + size > v.MAX_PAYLOAD_BYTES:
                self.excess += 1
                return
            self.seen[key] = extension
            self.size += size
            self.rules.append(rule)
            self.budget.validation_count += 1
        except (EngineError, FormulaError, ValueError, OverflowError, RecursionError):
            self.note("Invalid or unsupported validation rule")

    def finish(self, geom):
        if self.excess:
            self.report.add(CATEGORY, "omitted", "Validation rule exceeds native limits",
                            sheet=self.sheet, count=self.excess)
        if self.rules:
            geom["data_validations"] = self.rules
