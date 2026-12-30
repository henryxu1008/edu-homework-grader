"""Bounded AST evaluation without importing the API or result models."""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import sympy as sp

_SYMBOL_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,31}$")
_NUMBER = re.compile(r"^-?(?:\d{1,64})(?:\.\d{1,32})?(?:/\d{1,64})?$")
MAX_DEPTH = 20
MAX_NODES = 100
MAX_ARGS = 12


class _NeedsSymPy(Exception):
    """The expression is outside the domain of a direct permutation proof."""


@dataclass
class _BuildContext:
    allowed_symbols: set[str]
    sympy: ModuleType | None
    nodes: int = 0

    def use_node(self, depth: int) -> None:
        if depth > MAX_DEPTH:
            raise ValueError(f"AST depth exceeds {MAX_DEPTH}")
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise ValueError(f"AST node count exceeds {MAX_NODES}")


def _as_rational(value: str) -> sp.Rational:
    import sympy as sp

    if "/" in value:
        numerator, denominator = value.split("/", 1)
        if int(denominator) == 0:
            raise ValueError("Division by zero is not allowed")
        return sp.Rational(int(numerator), int(denominator))
    return sp.Rational(value)


def _require_dict(node: Any) -> dict[str, Any]:
    if not isinstance(node, dict):
        raise ValueError("Every AST node must be an object")
    return node


def _allowed_symbols(variables: list[str]) -> set[str]:
    allowed = set(variables)
    if any(not _SYMBOL_NAME.fullmatch(name) for name in allowed):
        raise ValueError("Variable names must be simple ASCII identifiers")
    return allowed


def build_expression(node: dict[str, Any], variables: list[str]) -> sp.Expr:
    import sympy as sp

    return _build(_require_dict(node), _BuildContext(_allowed_symbols(variables), sp), 0)


def proves_permutation(
    student: dict[str, object], expected: dict[str, object], variables: list[str]
) -> bool:
    """A match proves equality. A miss says nothing and requires full evaluation.

    Run the same bounded AST builder without a SymPy backend. Sorting only siblings
    preserves their operator, grouping, multiplicity and the exact spelling of leaves.
    """
    allowed = _allowed_symbols(variables)
    try:
        left = _build(student, _BuildContext(allowed, None), 0)
        right = _build(expected, _BuildContext(allowed, None), 0)
    except _NeedsSymPy:
        return False
    return left == right


def _build(node: dict[str, Any], context: _BuildContext, depth: int) -> sp.Expr | tuple:
    context.use_node(depth)
    kind = node.get("type")
    sp = context.sympy
    if sp is None and len(node) != 2:
        raise _NeedsSymPy

    if kind == "number":
        value = node.get("value")
        if not isinstance(value, str):
            raise ValueError("number.value must be a string")
        if not _NUMBER.fullmatch(value):
            raise ValueError("Number is outside the supported format or size limits")
        if sp is None:
            if not value.isascii() or "/" in value:
                raise _NeedsSymPy
            return kind, value
        return _as_rational(value)

    if kind == "symbol":
        name = node.get("name")
        if not isinstance(name, str) or not _SYMBOL_NAME.fullmatch(name):
            raise ValueError("Invalid symbol name")
        if name not in context.allowed_symbols:
            raise ValueError(f"Symbol '{name}' is not allowed for this question")
        if sp is None:
            return kind, name
        return sp.Symbol(name)

    if kind in {"add", "mul"}:
        args = node.get("args")
        if not isinstance(args, list) or not 2 <= len(args) <= MAX_ARGS:
            raise ValueError(f"{kind}.args must contain between 2 and {MAX_ARGS} nodes")
        expressions = [_build(_require_dict(arg), context, depth + 1) for arg in args]
        if sp is None:
            return kind, tuple(sorted(expressions))
        return (
            sp.Add(*expressions, evaluate=False)
            if kind == "add"
            else sp.Mul(*expressions, evaluate=False)
        )

    if sp is None:
        raise _NeedsSymPy

    if kind == "neg":
        return -_build(_require_dict(node.get("arg")), context, depth + 1)

    if kind == "div":
        numerator = _build(_require_dict(node.get("numerator")), context, depth + 1)
        denominator = _build(_require_dict(node.get("denominator")), context, depth + 1)
        if denominator == 0:
            raise ValueError("Division by zero is not allowed")
        return numerator / denominator

    if kind == "pow":
        base = _build(_require_dict(node.get("base")), context, depth + 1)
        exponent_node = _require_dict(node.get("exponent"))
        exponent = _build(exponent_node, context, depth + 1)
        if not exponent.is_Integer or not -10 <= int(exponent) <= 10:
            raise ValueError("Only integer exponents between -10 and 10 are supported")
        return sp.Pow(base, exponent, evaluate=False)

    raise ValueError(f"Unsupported AST node type: {kind!r}")


def evaluate_normalized_expression(
    student_ast: dict[str, object],
    expected_ast: dict[str, object],
    variables: list[str],
    required_form: str | None,
) -> tuple[bool, bool]:
    import sympy as sp

    student = build_expression(student_ast, variables)
    expected = build_expression(expected_ast, variables)
    equivalent = sp.cancel(sp.together(student - expected)) == 0
    form_ok = required_form is None or is_expanded_ast(student_ast)
    return equivalent, form_ok


def is_expanded_ast(node: dict[str, object]) -> bool:
    kind = node["type"]
    if kind == "number" or kind == "symbol":
        return True
    if kind == "neg":
        return is_expanded_ast(_node(node["arg"]))
    if kind == "div":
        return is_expanded_ast(_node(node["numerator"])) and is_expanded_ast(
            _node(node["denominator"])
        )
    if kind == "pow":
        base = _node(node["base"])
        return base["type"] != "add" and is_expanded_ast(base)
    if kind == "mul":
        arguments = _nodes(node["args"])
        return all(
            argument["type"] != "add" and is_expanded_ast(argument) for argument in arguments
        )
    if kind == "add":
        return all(is_expanded_ast(argument) for argument in _nodes(node["args"]))
    raise ValueError(f"Unsupported AST node type: {kind!r}")


def _node(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("AST node must be an object")
    return value


def _nodes(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or not all(isinstance(node, dict) for node in value):
        raise ValueError("AST arguments must be objects")
    return value
