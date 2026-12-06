# SPDX-License-Identifier: GPL-3.0-only
"""Conditional criteria matching for COUNTIF*/SUMIF*/AVERAGEIF*/MAXIFS/MINIFS and D* database functions."""

import math
import re

from ..temporal import Temporal, temporal_key
from .coercion import NUMBER_TEXT
from .errors import FormulaError


class Criterion:
    """Bounded explicit conditional comparison; never writes/coerces stored inputs."""

    def __init__(self, value, calculator):
        self.calculator = calculator
        self.op = "="
        self.pattern = []
        self.wildcards = False
        if isinstance(value, list):
            raise FormulaError("#VALUE!", "Criteria must be scalar")
        if value is None:
            value = 0
        if type(value) is str:
            if len(value) > 255:
                raise FormulaError("#LIMIT!", "Criteria Text exceeds 255 characters")
            match = re.match(r"^(<=|>=|<>|=|<|>)(.*)\Z", value, re.S)
            if match:
                self.op, value = match[1], match[2]
            if NUMBER_TEXT.fullmatch(value.strip()):
                value = float(value.strip())
        self.value = value
        self.kind = (
            "temporal" if isinstance(value, Temporal)
            else "boolean" if type(value) is bool
            else "number" if type(value) in (int, float)
            else "text"
        )
        if self.kind == "number" and not math.isfinite(value):
            raise FormulaError("#NUM!", "Criteria must be finite")
        if self.kind == "text":
            value = value.casefold()
            i = 0
            while i < len(value):
                ch = value[i]
                if ch == "~" and i + 1 < len(value) and value[i + 1] in "*?~":
                    i += 1
                    self.pattern.append(("literal", value[i]))
                elif ch in "*?":
                    self.pattern.append((ch, ""))
                    self.wildcards = True
                else:
                    self.pattern.append(("literal", ch))
                i += 1
            self.value = "".join(ch for kind, ch in self.pattern)
            if self.wildcards and self.op not in ("=", "<>"):
                raise FormulaError("#VALUE!", "Wildcard criteria require = or <>")

    def wildcard_match(self, text):
        p = t = 0
        star = -1
        retry = 0
        steps = 0
        while t < len(text):
            steps += 1
            if steps % 64 == 1:
                self.calculator.check()
            if p < len(self.pattern) and (self.pattern[p][0] == "?" or self.pattern[p] == ("literal", text[t])):
                p += 1
                t += 1
            elif p < len(self.pattern) and self.pattern[p][0] == "*":
                star = p
                p += 1
                retry = t
            elif star >= 0:
                retry += 1
                t = retry
                p = star + 1
            else:
                return False
        while p < len(self.pattern) and self.pattern[p][0] == "*":
            p += 1
        return p == len(self.pattern)

    def matches(self, left):
        self.calculator.check()
        if isinstance(left, FormulaError):
            return False
        if self.kind == "temporal":
            if not isinstance(left, Temporal) or temporal_key(left)[0] != temporal_key(self.value)[0]:
                return self.op == "<>"
            left = temporal_key(left)
            right = temporal_key(self.value)
            return {
                "=": lambda: left == right,
                "<>": lambda: left != right,
                "<": lambda: left < right,
                ">": lambda: left > right,
                "<=": lambda: left <= right,
                ">=": lambda: left >= right,
            }[self.op]()
        if self.kind == "number":
            if left is None:
                left = 0
            elif isinstance(left, str):
                self.calculator.text_work(left)
                if NUMBER_TEXT.fullmatch(left.strip()):
                    left = float(left.strip())
            compatible = type(left) in (int, float) and math.isfinite(left)
        elif self.kind == "boolean":
            compatible = type(left) is bool
        else:
            if left is None and not self.value and not self.wildcards:
                left = ""
            compatible = type(left) is str
            if compatible:
                self.calculator.text_work(left)
                left = left.casefold()
                if self.wildcards:
                    matched = self.wildcard_match(left)
                    return matched if self.op == "=" else not matched
        if not compatible:
            return self.op == "<>"
        right = self.value
        return {
            "=": lambda: left == right,
            "<>": lambda: left != right,
            "<": lambda: left < right,
            ">": lambda: left > right,
            "<=": lambda: left <= right,
            ">=": lambda: left >= right,
        }[self.op]()


def db_criterion(value, calculator):
    """Build a Criterion with Excel D* database text-prefix semantics.

    In Excel database functions (DSUM, DCOUNT, etc.), a bare text criterion without
    leading operator (e.g. "App") matches any cell beginning with "App" (like "App*"),
    whereas "=App" matches strictly "App" and "=" matches blank cells.
    """
    if type(value) is str:
        if value == "=":
            return Criterion("=", calculator)
        if not re.match(r"^(<=|>=|<>|=|<|>)", value):
            if not NUMBER_TEXT.fullmatch(value.strip()) and value:
                if len(value) >= 255:
                    raise FormulaError("#LIMIT!", "Criteria Text exceeds 255 characters")
                return Criterion(value + "*", calculator)
    return Criterion(value, calculator)


def match_db_criteria(record: dict, criteria_rows: list, calculator) -> bool:
    """Evaluate Excel database criteria rows (OR across rows, AND across columns in a row).

    Each entry in ``criteria_rows`` is a list of ``(folded_header, criterion)`` pairs,
    where ``criterion`` is a ``Criterion`` instance (or callable ``(val) -> bool``).
    An empty criteria row matches every record.
    """
    calculator.check()
    if not criteria_rows:
        return True
    for row_conditions in criteria_rows:
        calculator.check()
        if not row_conditions:
            return True
        matched = True
        for header, cond in row_conditions:
            cell_val = record.get(header)
            if callable(cond):
                ok = cond(cell_val)
            else:
                ok = cond.matches(cell_val)
            if not ok:
                matched = False
                break
        if matched:
            return True
    return False
