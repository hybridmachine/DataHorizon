# SPDX-License-Identifier: GPL-3.0-only
"""Lexical environment, LAMBDA closure values, eta-reduced function values, and invocation."""

from typing import Any, Sequence

from .errors import CELL_ERRORS, FormulaError
from .registry import SUPPORTED_FUNCTIONS

MAX_LAMBDA_DEPTH = 256


class _OmittedSentinel:
    """Singleton sentinel representing an omitted LAMBDA parameter (for ISOMITTED)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "OMITTED"


OMITTED = _OmittedSentinel()


class LambdaValue:
    """First-class lexical closure produced by Excel LAMBDA()."""

    __slots__ = ("params", "body_node", "closure_env", "sheet")

    def __init__(
        self,
        params: Sequence[str],
        body_node: tuple,
        closure_env: dict[str, Any],
        sheet: str,
    ):
        normalized: list[str] = []
        seen: set[str] = set()
        for param in params:
            upper = param.upper()
            if upper in seen:
                raise FormulaError("#VALUE!", f"Duplicate LAMBDA parameter: {param}")
            seen.add(upper)
            normalized.append(upper)
        self.params: tuple[str, ...] = tuple(normalized)
        self.body_node = body_node
        self.closure_env: dict[str, Any] = {k.upper(): v for k, v in closure_env.items()}
        self.sheet: str = sheet

    def invoke(self, calc, arg_values: Sequence[Any], *, raw_arg_nodes=None) -> Any:
        return invoke_callable(calc, self, arg_values, self.sheet, raw_arg_nodes=raw_arg_nodes)

    def __repr__(self) -> str:
        return f"LambdaValue(params={self.params!r}, sheet={self.sheet!r})"


class EtaFunctionValue:
    """Eta-reduced reference to a registered Excel worksheet function (e.g. SUM, AVERAGE)."""

    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name: str = name.upper()

    def invoke(self, calc, arg_values: Sequence[Any], sheet: str, *, raw_arg_nodes=None) -> Any:
        return invoke_callable(calc, self, arg_values, sheet, raw_arg_nodes=raw_arg_nodes)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EtaFunctionValue) and self.name == other.name

    def __repr__(self) -> str:
        return f"EtaFunctionValue({self.name!r})"


def capture_env(calc) -> dict[str, Any]:
    """Snapshot the currently visible lexical bindings from calc.env_stack (outer to inner)."""
    captured: dict[str, Any] = {}
    for frame in calc.env_stack:
        captured.update(frame)
    return captured


def value_to_ast(value: Any) -> tuple:
    """Wrap an already-evaluated Python/spreadsheet value in a synthetic AST node."""
    if value is OMITTED:
        return ("missing",)
    if isinstance(value, FormulaError):
        if value.code not in CELL_ERRORS:
            raise value
        return ("error", value.code)
    if value is None or type(value) in (bool, int, float, str):
        return ("literal", value)
    return ("_value", value)


def invoke_callable(
    calc,
    callee: Any,
    arg_values: Sequence[Any],
    sheet: str,
    *,
    raw_arg_nodes: Sequence[tuple] | None = None,
) -> Any:
    """Invoke a LambdaValue or EtaFunctionValue with recursion depth and budget checks."""
    calc.check()
    if calc.lambda_depth >= MAX_LAMBDA_DEPTH:
        raise FormulaError("#NUM!", "LAMBDA recursion limit exceeded")

    if isinstance(callee, LambdaValue):
        if len(arg_values) > len(callee.params):
            raise FormulaError(
                "#VALUE!",
                f"LAMBDA expected at most {len(callee.params)} arguments, got {len(arg_values)}",
            )
        frame = dict(callee.closure_env)
        for idx, param in enumerate(callee.params):
            frame[param] = arg_values[idx] if idx < len(arg_values) else OMITTED
        prev_stack = calc.env_stack
        calc.env_stack = [frame]
        calc.lambda_depth += 1
        try:
            return calc.evaluate(callee.body_node, callee.sheet)
        except RecursionError:
            raise FormulaError("#NUM!", "LAMBDA recursion limit exceeded") from None
        finally:
            calc.lambda_depth -= 1
            calc.env_stack = prev_stack

    if isinstance(callee, EtaFunctionValue):
        if callee.name not in SUPPORTED_FUNCTIONS:
            raise FormulaError("#NAME?", f"Unsupported function: {callee.name}")
        if raw_arg_nodes is not None:
            call_args = list(raw_arg_nodes)
        else:
            call_args = [value_to_ast(v) for v in arg_values]
        calc.lambda_depth += 1
        try:
            return calc._call_function(callee.name, call_args, sheet)
        finally:
            calc.lambda_depth -= 1

    if isinstance(callee, FormulaError):
        raise callee
    raise FormulaError("#VALUE!", "Expression is not callable")
