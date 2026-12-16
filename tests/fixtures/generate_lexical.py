# SPDX-License-Identifier: GPL-3.0-only
"""Build lexical.xlsx with XlsxWriter 3.3.5. The expected caches are supplied here."""
from datetime import datetime
from pathlib import Path

import xlsxwriter


def build(path):
    with xlsxwriter.Workbook(path) as book:
        book.set_properties({"created": datetime(2026, 12, 15)})
        book.define_name("Triple", "=_xlfn.LAMBDA(_xlpm.n,_xlpm.n*3)")
        book.define_name("Plus", "=_xlfn.LAMBDA(_xlpm.lhs,_xlpm.rhs,_xlpm.lhs+_xlpm.rhs)")
        book.define_name("TaxRate", "=5")
        sheet = book.add_worksheet("Data")
        sheet.write_number("A1", 3)
        for row, (formula, cache) in enumerate((
            ("=_xlfn.LET(_xlpm.x,A1,_xlpm.y,_xlpm.x+1,_xlpm.X*_xlpm.y)", 12),
            ("=LAMBDA(_xlpm.x,_xlpm.x+1)(A1)", 4),
            ("=Triple(A1)", 9),
            ("=_xlfn.LET(_xlpm.x,A1,_xlpm.f,_xlfn.LAMBDA(_xlpm.y,_xlpm.x+_xlpm.y),_xlpm.f(2))", 5),
            ("=_xlfn.LET(_xlpm.x,A1,_xlfn.LAMBDA(_xlpm.x,_xlpm.x*2)(_xlpm.x+1)+_xlpm.x)", 11),
            ("=_xlfn.LET(_xlpm.Filter,_xlfn.LAMBDA(_xlpm.n,_xlpm.n-1),_xlpm.Filter(A1))", 2),
            ("=_xlfn.LET(_xlpm.TaxRate,TaxRate+1,_xlpm.TaxRate*A1)", 18),
            ("=_xlfn.LET(_xlpm.Data,A1,_xlpm.Data+'Data'!A1)", 6),
            ('=_xlfn.LET(_xlpm.x,A1,"_xlpm.x="&_xlpm.x)', "_xlpm.x=3"),
            ("=XLOOKUP(A1,A1:A1,A1:A1)", 3),
            ("=SWITCH(A1,3,10,0)", 10),
            ("=REDUCE(1,A1:A1,Plus)", 4),
        )):
            sheet.write_formula(row, 1, formula, None, cache)


if __name__ == "__main__":
    build(Path(__file__).with_name("lexical.xlsx"))
