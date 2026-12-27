# SPDX-License-Identifier: GPL-3.0-only
"""Create the sample workbook of the user guide "Join Sheets & Build Live Views".

It has a plain range of orders on one sheet, an Excel sheet table of customers on another, and an empty sheet for a chart. The
data has no name in SQL yet, because the guide starts with that step.
"""
import argparse
import json

from datahorizon.client import LocalService

ORDERS = [
    ("OrderId", "OrderDate", "CustomerId", "Item", "Qty", "Price", "Total"),
    (1001, "2026-10-19", 101, "Paper", 10, 4.5),
    (1002, "2026-10-27", 102, "Toner", 2, 61),
    (1003, "2026-11-02", 101, "Toner", 3, 61),
    (1004, "2026-11-04", 103, "Desk lamp", 4, 28.5),
    (1005, "2026-11-05", 102, "Paper", 40, 4.5),
    (1006, "2026-11-09", 104, "Notebook", 25, 3.2),
    (1007, "2026-11-12", 105, "Toner", 1, 61),
    (1008, "2026-11-16", 101, "Desk lamp", 2, 28.5),
    (1009, "2026-11-18", 103, "Paper", 30, 4.5),
    (1010, "2026-11-20", 104, "Toner", 2, 61),
    (1011, "2026-11-24", 102, "Notebook", 50, 3.2),
    (1012, "2026-11-27", 105, "Desk lamp", 3, 28.5),
]
CUSTOMERS = [
    ("Id", "Name", "Region"),
    (101, "Northwind Studio", "West"),
    (102, "Harbor Press", "East"),
    (103, "Summit Labs", "Central"),
    (104, "Cedar Supply", "West"),
    (105, "Lakeside Books", "East"),
    (106, "Prairie Goods", "Central"),
]


def cells(rows):
    return [{"row": row, "col": col, "source": str(value), "kind": "auto"}
            for row, values in enumerate(rows, 1) for col, value in enumerate(values, 1)]


def build(book):
    book.apply("sheet_rename", sheet="Sheet1", name="Orders")
    book.apply("sheet_add", name="Customers")
    book.apply("sheet_add", name="Report")
    orders = cells(ORDERS) + [{"row": row, "col": 7, "source": f"=E{row}*F{row}", "kind": "auto"}
                              for row in range(2, len(ORDERS) + 1)]
    orders += [{"row": 1, "col": col, "style": {"bold": True}} for col in range(1, 8)]
    orders += [{"row": row, "col": col, "style": {"format": "fixed2"}}
               for row in range(2, len(ORDERS) + 1) for col in (6, 7)]
    merged = {}
    for cell in orders:
        merged.setdefault((cell["row"], cell["col"]), {}).update(cell)
    book.apply("edit", "Orders", cells=list(merged.values()), label="Orders")
    book.apply("edit", "Customers", cells=cells(CUSTOMERS), label="Customers")
    book.save_sheet_table("Customers", sheet="Customers", r1=1, c1=1, r2=len(CUSTOMERS), c2=3, header_row=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workbook", help="the new .dhwb file")
    path = parser.parse_args().workbook
    with LocalService() as client, client.open(path, create=True) as book:
        build(book)
        print(json.dumps({"workbook": path, "sheets": ["Orders", "Customers", "Report"]}))


if __name__ == "__main__":
    main()
