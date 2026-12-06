# SPDX-License-Identifier: GPL-3.0-only
"""Self-registering spreadsheet formula engine package."""

from ._manifest import MODULES
from .coercion import (
    MAX_TEXT_BYTES,
    MAX_TEXT_CHARACTERS,
    NUMBER_TEXT,
    bounded_text,
    bounded_text_size,
    extract_paired_numbers,
    from_date_serial,
    iter_numbers,
    iter_numbers_a,
    numeric,
    scalar_text,
    to_bool,
    to_date_serial,
    to_int_trunc,
    to_number,
    to_time_serial,
)
from .criteria import Criterion, db_criterion, match_db_criteria
from .errors import (
    CELL_ERRORS,
    ERROR_CODES,
    ERROR_LITERAL,
    FormulaError,
    UNMAINTAINED_MESSAGE,
    Unmaintainable,
)
from .evaluator import (
    FORMULA_CELL_LIMIT,
    IN_PLACE_DEPTH,
    SCAN_ROWS,
    Calculator,
    Pending,
    RangeValue,
    Unread,
)
from .parser import REF, TOKEN, Parser
from .refs import (
    ADDRESS,
    COL_ADDRESS,
    MAX_COLS,
    MAX_ROWS,
    QUOTED_TOKEN,
    ROW_ADDRESS,
    MultiAreaRef,
    Ref3D,
    RefArea,
    ReferenceValue,
    _fold,
    address,
    adjust_interval,
    column_name,
    column_number,
    coordinates,
    delete_sheet_references,
    has_sheet_reference,
    move_references,
    parse_ref_endpoint,
    rename_sheet_references,
    split_ref,
    split_sheet_prefix,
    transform_structure,
    translate,
)
from .registry import (
    CATALOG,
    DYNAMIC_PRECEDENT_FUNCTIONS,
    NATIVE_TO_ODS,
    ODS_TO_NATIVE,
    REGISTRY,
    SUPPORTED_FUNCTIONS,
    VOLATILE_FUNCTIONS,
    FunctionSpec,
    get_function,
    has_dynamic_precedents,
    is_volatile,
    load_module,
    register_function,
)

for _mod_name in MODULES:
    load_module(_mod_name)
