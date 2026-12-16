# SPDX-License-Identifier: GPL-3.0-only
"""Represent the evaluator's fixed and caller-relative names in workbook exports."""

from .formula import FormulaError, column_name, translate
from .formula_refs import RefRange, scan
from .names import MAX_FORMULA_BYTES, quote_sheet
from .xlsx_tables import _fold, _parse_pure_absolute_range


def _expression(item, sheet_positions, report, target):
    source = item["formula"]
    based = item.get("base_row") is not None or item.get("base_col") is not None
    scope = item.get("scope_sheet")
    base = scope or item.get("base_sheet")

    def warn(detail):
        report.add("workbook.defined_name", "approximated", f"{item['name'][:64]} — {detail}", sheet=scope)

    # The XLSX reader interprets offsets from A1. ODS carries its base cell.
    formula = source
    if target == "xlsx" and based:
        dr, dc = 1 - (item.get("base_row") or 1), 1 - (item.get("base_col") or 1)
        if dr or dc:
            try:
                formula = translate(source, dr, dc, reject_out_of_grid=True)
            except (FormulaError, ValueError):
                warn("Cannot rebase relative references to A1. Kept the original expression.")
                return item

    try:
        refs = scan(formula)
    except ValueError:  # Oversized numeric token in an opaque stored expression.
        refs = None
    if refs is None:
        warn("Could not verify reference origins. Kept the original expression.")
        return item
    edits = []
    caller_sheet = False
    for ref in refs:
        ends = (ref.first, ref.last) if isinstance(ref, RefRange) else (ref,)
        first = ends[0]
        if first.external:
            continue
        if first.sheet is None:
            if target == "xlsx" and base and not scope:
                # Only the first endpoint needs a prefix. The second inherits it.
                edits.append((first.start, first.start, quote_sheet(base) + "!"))
            elif target == "ods" and not base and len(sheet_positions) > 1:
                caller_sheet = True
        if not based:
            # Without a base coordinate the native evaluator never translates
            # A1 references. Both readers otherwise treat them as relative.
            for end in ends:
                col = "$" + column_name(end.col) if end.col is not None else ""
                row = "$" + str(end.row) if end.row is not None else ""
                edits.append((end.start, end.end, col + row))
    if caller_sheet:
        warn("The ODS base is the first sheet. Unqualified references can change on other sheets.")
    if edits:
        parts, pos = [], 0
        for start, end, replacement in edits:
            parts.extend((formula[pos:start], replacement))
            pos = end
        parts.append(formula[pos:])
        formula = "".join(parts)
    if target == "xlsx" and len(refs) == 1:
        # Preserve expression identity when a fixed single reference would
        # otherwise be imported as a range name.
        if _parse_pure_absolute_range(formula[1:].strip(), sheet_positions) is not None:
            formula = "=(" + formula[1:] + ")"
    if len(formula.encode()) > MAX_FORMULA_BYTES:
        warn("Adjusted references exceed 8 KiB. Kept the original expression.")
        return item
    if formula != source:
        report.add("workbook.defined_name", "converted", "Adjusted defined name references for the export base", sheet=scope)
    return dict(item, formula=formula, base_sheet=base)


def export_names(items, sheets, report, target):
    """Prepare an export copy shared by the bounded and streaming writers."""
    if not items:
        return []
    sheet_positions = {_fold(name): i for i, name in enumerate(sheets)}
    return [_expression(item, sheet_positions, report, target) if item.get("kind") == "expression" else item
            for item in items]
