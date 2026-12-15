# SPDX-License-Identifier: GPL-3.0-only
"""Bounded, structured record of what an import converted, omitted or could not evaluate."""

from itertools import islice

SEVERITIES = ("converted", "approximated", "omitted", "unevaluable")
MAX_SAMPLES = 100
MAX_ENTRIES = 200
MAX_DETAIL = 160
MAX_CATEGORY = 64
MAX_SAMPLE_SHEET = 64
MAX_SAMPLE_CELL = 32
TRUNCATED_CATEGORY = "report.truncated"
# A worksheet or workbook feature DataHorizon does not import; the detail is its feature id (see xlsx_features).
SHEET_FEATURE = "sheet.feature"
WORKBOOK_FEATURE = "workbook.feature"
FEATURE_CATEGORIES = (SHEET_FEATURE, WORKBOOK_FEATURE)
TRUNCATED_DETAIL = "further distinct entries were not itemized"
_SEVERITY_RANK = {severity: rank for rank, severity in enumerate(SEVERITIES)}


def place(sample):
    """A sample as text: Sheet!A1, a whole sheet, or a bare cell."""
    if sample.get("cell") is None: return sample.get("sheet") or "workbook"
    return f"{sample['sheet']}!{sample['cell']}" if sample.get("sheet") else sample["cell"]


class ConversionReport:
    def __init__(self):
        # Keyed by (category, severity, detail); dicts keep first-seen order.
        self._items = {}
        self._overflow = {}

    def add(self, category, severity, detail="", *, sheet=None, cell=None, count=1, places=None, at_least=False):
        """Record `count` items at one place: a cell, a whole sheet (cell None) or the workbook (both None).

        `places` instead lists several (sheet, cell) places for the same items, such as the hidden sheets. `at_least`
        marks a count that saturated at a scanner bound: the entry then reads "at least" its count."""
        if severity not in _SEVERITY_RANK:
            raise ValueError(f"Unknown severity {severity!r}; expected one of {SEVERITIES}")
        if type(count) is not int or count < 1:
            raise ValueError("count must be a positive integer")
        key = (category[:MAX_CATEGORY], severity, detail[:MAX_DETAIL])
        if places is None:
            places = ((sheet, cell),)
        self._record(key, count, places, at_least)

    def merge(self, other):
        for key, item in other._items.items():
            places = ((sample["sheet"], sample["cell"]) for sample in item["samples"])
            self._record(key, item["count"], places, item.get("at_least", False))
        for severity, item in other._overflow.items():
            self._fold(severity, item["count"], item.get("at_least", False))

    def entries(self):
        result = [self._entry(key, item) for key, item in self._items.items()]
        result.sort(key=lambda e: (-_SEVERITY_RANK[e["severity"]], -e["count"], e["category"]))
        for severity in reversed(SEVERITIES):
            if severity in self._overflow:
                result.append({"category": TRUNCATED_CATEGORY, "severity": severity,
                               "detail": TRUNCATED_DETAIL, "samples": [], **self._overflow[severity]})
        return result

    def lines(self):
        return [self._line(entry) for entry in self.entries()]

    def totals(self):
        totals = dict.fromkeys(SEVERITIES, 0)
        for key, item in self._items.items():
            totals[key[1]] += item["count"]
        for severity, item in self._overflow.items():
            totals[severity] += item["count"]
        return totals

    def _fold(self, severity, count, at_least):
        """Keep one summary per affected severity within the shared entry budget."""
        while True:
            bucket = self._overflow.setdefault(severity, {"count": 0})
            bucket["count"] += count
            if at_least:
                bucket["at_least"] = True
            if len(self._items) + len(self._overflow) <= MAX_ENTRIES:
                return
            # Retain the earliest details. Folding the last detail may itself
            # require a new severity bucket, at most once per severity.
            key, item = self._items.popitem()
            severity, count, at_least = key[1], item["count"], item.get("at_least", False)

    def _record(self, key, count, places, at_least):
        item = self._items.get(key)
        if item is None:
            if len(self._items) >= MAX_ENTRIES - max(1, len(self._overflow)):
                self._fold(key[1], count, at_least)
                return
            item = self._items[key] = {"count": 0, "samples": []}
        item["count"] += count
        if at_least: item["at_least"] = True
        room = MAX_SAMPLES - len(item["samples"])
        if room > 0:
            locations = ((sheet, cell) for sheet, cell in places if sheet is not None or cell is not None)
            for sheet, cell in islice(locations, room):
                item["samples"].append({"sheet": sheet[:MAX_SAMPLE_SHEET] if sheet is not None else None,
                                        "cell": cell[:MAX_SAMPLE_CELL] if cell is not None else None})

    @staticmethod
    def _entry(key, item):
        category, severity, detail = key
        entry = {"category": category, "severity": severity, "detail": detail,
                 "count": item["count"], "samples": [dict(sample) for sample in item["samples"]]}
        # Only a saturated count carries the key, so every other entry keeps its shape.
        if item.get("at_least"): entry["at_least"] = True
        return entry

    @staticmethod
    def _line(entry):
        noun = "item" if entry["category"] in (*FEATURE_CATEGORIES, "workbook.defined_name", TRUNCATED_CATEGORY) else "cell"
        line = f"{'at least ' if entry.get('at_least') else ''}{entry['count']} {noun}{'' if entry['count'] == 1 else 's'}: {entry['detail'] or entry['category']} ({entry['severity']})"
        if entry["samples"]:
            line += f"; first at {place(entry['samples'][0])}"
        return line
