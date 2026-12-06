# SPDX-License-Identifier: GPL-3.0-only
"""Spreadsheet formula error types, error codes, and error literal patterns."""

import re

CELL_ERRORS = {
    "#REF!",
    "#DIV/0!",
    "#VALUE!",
    "#NAME?",
    "#NUM!",
    "#N/A",
    "#NULL!",
    "#SPILL!",
    "#CALC!",
}

# Excel ERROR.TYPE() numeric codes (1-8). #SPILL!, #CALC!, #CYCLE!, #LIMIT! are
# intentionally absent so ERROR.TYPE returns #N/A for unmapped errors.
ERROR_CODES = {
    "#NULL!": 1,
    "#DIV/0!": 2,
    "#VALUE!": 3,
    "#REF!": 4,
    "#NAME?": 5,
    "#NUM!": 6,
    "#N/A": 7,
    "#GETTING_DATA": 8,
}

ERROR_LITERAL = re.compile(
    r"#(?:REF!|DIV/0!|VALUE!|NAME\?|NUM!|N/A|NULL!|SPILL!|CALC!|CYCLE!|LIMIT!)",
    re.IGNORECASE,
)


class FormulaError(Exception):
    def __init__(self, code, message="", *, storable=True, timeout=False):
        super().__init__(message or code)
        self.code = code
        self.storable = storable
        self.timeout = timeout


class Unmaintainable(FormulaError):
    """Neither the strict parser nor the lenient scanner can find this formula's references."""

    def __init__(self, message="Cannot maintain references in unsupported formula syntax"):
        super().__init__("#VALUE!", message)


# The typed value of an `unmaintained` cell: a formula whose references a
# structural edit met as Unmaintainable. It is never evaluated.
UNMAINTAINED_MESSAGE = (
    "References in this formula were not maintained through a structural edit. "
    "Re-enter the formula."
)
