# SPDX-License-Identifier: GPL-3.0-only
"""Regenerate the empty-cell attachment packages used by the desktop and SDK tests."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "service"))
import ods_builder
import xlsx_builder


def samples():
    stamp = (2026, 12, 15, 0, 0, 0)
    ns = xlsx_builder.TRANSITIONAL
    links = '<hyperlinks><hyperlink ref="A1" r:id="rId1"/></hyperlinks>'
    rels = (f'<Relationships xmlns="{ns["pkg"]}"><Relationship Id="rId1" Type="{ns["rel"]}/hyperlink" '
            'Target="https://example.com/" TargetMode="External"/></Relationships>')
    yield "link-only.xlsx", xlsx_builder.workbook_bytes(
        {"Links": ""}, sheet_after={"Links": links},
        extra_parts={"xl/worksheets/_rels/sheet1.xml.rels": rels}, timestamp=stamp)
    note = ('<table:table-row><table:table-cell><office:annotation><text:p>Blank cell</text:p>'
            '</office:annotation></table:table-cell></table:table-row>')
    yield "note-only.ods", ods_builder.workbook_bytes({"Notes": note}, timestamp=stamp)


if __name__ == "__main__":
    for name, data in samples():
        (HERE / name).write_bytes(data)
