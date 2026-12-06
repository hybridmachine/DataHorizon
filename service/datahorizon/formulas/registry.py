# SPDX-License-Identifier: GPL-3.0-only
"""Self-registering Excel formula function registry and live catalog views."""

from dataclasses import dataclass
import importlib
from typing import Any, Callable


@dataclass(frozen=True)
class FunctionSpec:
    name: str                                         # Canonical uppercase Excel name (e.g. "STDEV.S")
    handler: Callable                                 # (calc, ast_args, sheet) -> value
    min_args: int
    max_args: int | None                              # None = unbounded
    signature: str
    summary: str
    rules: str
    category: str
    examples: tuple[dict, ...]
    volatile: bool = False                            # True for TODAY, NOW, RAND, RANDBETWEEN, RANDARRAY, OFFSET, INDIRECT, CELL, SHEET, SHEETS
    dynamic_precedents: bool = False                  # True for OFFSET, INDIRECT, dynamic INDEX
    takes_refs: bool = False                          # True if handler inspects raw AST ref/range/union/missing nodes
    array_lifting: bool = True                        # Phase 6 element-wise scalar lifting
    ods_name: str | None = None                       # Optional OpenFormula / COM.MICROSOFT.* export name
    xlfn: str | None = None                           # Optional "_xlfn." or "_xlfn._xlws."


# Live mutable containers updated in-place by register_function() so all
# importers (formula.py, functions.py, ods.py, formula_admission.py, etc.)
# immediately observe newly loaded modules.
REGISTRY: dict[str, FunctionSpec] = {}
CATALOG: dict[str, dict] = {}
SUPPORTED_FUNCTIONS: set[str] = set()
VOLATILE_FUNCTIONS: set[str] = set()
DYNAMIC_PRECEDENT_FUNCTIONS: set[str] = set()
ODS_TO_NATIVE: dict[str, str] = {}
NATIVE_TO_ODS: dict[str, str] = {}
_LOADED_MODULES: set[str] = set()


def _normalize_examples(example: tuple | dict | list | None) -> tuple[dict, ...]:
    if example is None:
        return ()
    if isinstance(example, dict):
        return (dict(example),)
    if isinstance(example, tuple) and (len(example) in (2, 3)) and isinstance(example[0], str):
        entry: dict[str, Any] = {"formula": example[0], "result": example[1]}
        if len(example) == 3 and example[2]:
            entry["inputs"] = example[2]
        return (entry,)
    if isinstance(example, (list, tuple)):
        return tuple(dict(item) for item in example)
    raise TypeError(f"Unsupported example specification: {type(example).__name__}")


def register_function(
    name: str,
    *,
    min_args: int,
    max_args: int | None,
    signature: str,
    summary: str,
    rules: str,
    category: str,
    example: tuple | dict | list,
    volatile: bool = False,
    dynamic_precedents: bool = False,
    takes_refs: bool = False,
    array_lifting: bool = True,
    ods_name: str | None = None,
    xlfn: str | None = None,
    override: bool = False,
):
    """Decorator registering an Excel function implementation and catalog metadata."""
    canonical = name.upper()
    examples = _normalize_examples(example)

    def decorator(handler: Callable):
        if canonical in REGISTRY and not override:
            raise ValueError(f"Function {canonical!r} is already registered (pass override=True to replace)")
        prior = REGISTRY.get(canonical)
        effective_ods = ods_name if ods_name is not None else (prior.ods_name if prior is not None and override else None)
        effective_xlfn = xlfn if xlfn is not None else (prior.xlfn if prior is not None and override else None)
        spec = FunctionSpec(
            name=canonical,
            handler=handler,
            min_args=min_args,
            max_args=max_args,
            signature=signature,
            summary=summary,
            rules=rules,
            category=category,
            examples=examples,
            volatile=volatile,
            dynamic_precedents=dynamic_precedents,
            takes_refs=takes_refs,
            array_lifting=array_lifting,
            ods_name=effective_ods,
            xlfn=effective_xlfn,
        )
        REGISTRY[canonical] = spec
        CATALOG[canonical] = {
            "name": canonical,
            "signature": signature,
            "summary": summary,
            "rules": rules,
            "examples": [dict(item) for item in examples],
            "category": category,
        }
        SUPPORTED_FUNCTIONS.add(canonical)
        if volatile:
            VOLATILE_FUNCTIONS.add(canonical)
        else:
            VOLATILE_FUNCTIONS.discard(canonical)
        if dynamic_precedents:
            DYNAMIC_PRECEDENT_FUNCTIONS.add(canonical)
        else:
            DYNAMIC_PRECEDENT_FUNCTIONS.discard(canonical)
        if effective_ods is not None:
            ODS_TO_NATIVE[effective_ods.upper()] = canonical
            NATIVE_TO_ODS[canonical] = effective_ods
        return handler

    return decorator


def is_volatile(name: str) -> bool:
    return name.upper() in VOLATILE_FUNCTIONS


def has_dynamic_precedents(name: str) -> bool:
    return name.upper() in DYNAMIC_PRECEDENT_FUNCTIONS


def get_function(name: str) -> FunctionSpec | None:
    return REGISTRY.get(name.upper())


def load_module(mod_name: str):
    """Import a function module under ``datahorizon.formulas`` so its decorators execute."""
    module = importlib.import_module(f".{mod_name}", package=__package__)
    _LOADED_MODULES.add(mod_name)
    return module
