"""Exact, deliberately narrow checks for integer M2 variants.

Read the problem without seeing the proposed answer. Use integer coefficients and
strict linear inequalities only. Never pass source text to an algebra engine.
"""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from fractions import Fraction

from .verification_budget import VerificationBudgetExceeded, VerificationDependencyTimeout
from .verification_capacity import _bounded_json_size

_INCORRECT = "variant_math_incorrect"
_UNVERIFIED = "variant_math_unverified"
_PUNCTUATION = str.maketrans("（）：，、−－×·＋", "():,,--**+")
_LETTER = re.compile("[a-zA-Z]")
_SHAPES = {
    "三角形": 3,
    "三边形": 3,
    "四边形": 4,
    "梯形": 4,
    "五边形": 5,
    "六边形": 6,
    "七边形": 7,
    "八边形": 8,
}
_SIDE_COUNTS = "〇一二三四五六七八"
_PERIMETER = re.compile(
    rf"(?:一个|某|已知一个)?(?P<shape>{'|'.join(_SHAPES)})(?:的)?"
    r"(?P<count>[三四五六七八3-8])?(?:条|各)?边(?:长)?(?:的代数式)?分别(?:是|为):?"
    r"(?P<sides>[a-zA-Z0-9, +*()-]+?)[。,] *"
    rf"(?:请)?(?:用最简整式表示|求)(?:这个|该|此)?(?P<target>{'|'.join(_SHAPES)})?"
    r"(?:的)?周长(?:的最简整式)?"
)
_SIMPLIFY = re.compile(
    r"(?:用乘法分配律展开并合并同类项,系数用整数。求|"
    r"化简含一个字母的整式,正确处理括号前的负号。计算:|"
    r"化简:同底数幂相乘。 *)?"
    r"(?:请)?(?:化简(?:下列(?:整)?式|下式|并合并同类项)?|"
    r"(?:用乘法分配律)?展开并合并同类项|合并同类项|"
    r"将下式化为最简形式(?:\(只用正整数指数\))?)"
    r" *:? *(?P<expr>[a-zA-Z0-9^*() +\-]+)"
)
# "" denotes the constant; x and x^n denote distinct monomials.
_Terms = Counter[str]


class _Incorrect(ValueError):
    """A supported question or answer contradicts an exact check."""


def _integer(value: object) -> int:
    if type(value) is int and abs(value) <= 999_999:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,6}", value):
        return int(value)
    raise ValueError


def _linear(node: ast.expr) -> _Terms:
    match node:
        case ast.Constant(value=n):
            return Counter({"": _integer(n)})
        case ast.Name(id=symbol) if _LETTER.fullmatch(symbol):
            return Counter({symbol: 1})
        case ast.UnaryOp(op=ast.USub(), operand=child):
            return _scale(_linear(child), -1)
        case ast.BinOp(left=left, op=(ast.Add() | ast.Sub()) as op, right=right):
            terms = _linear(left)
            other = _linear(right)
            if isinstance(op, ast.Add):
                terms.update(other)
            else:
                terms.subtract(other)
            return terms
        case ast.BinOp(left=left, op=ast.Mult(), right=right):
            a, b = _linear(left), _linear(right)
            if set(a) == {""}:
                return _scale(b, a[""])
            if set(b) == {""}:
                return _scale(a, b[""])
    raise ValueError


def _scale(terms: _Terms, factor: int) -> _Terms:
    return Counter({name: _integer(factor * coefficient) for name, coefficient in terms.items()})


def _parse_linear(text: str) -> _Terms:
    if not re.fullmatch(r"[a-zA-Z0-9()+* \-]{1,160}", text) or "**" in text:
        raise ValueError
    # Only allow integer coefficients, never Python calls, attributes or literals
    # in other bases. The standard parser supplies parentheses and precedence.
    if re.search(r"[0-9]{7}|[a-zA-Z][a-zA-Z0-9]|[0-9][eE][+-][0-9]", text):
        raise ValueError
    text = re.sub(r"(?<=[0-9]) *(?=[(a-zA-Z])", "*", text.strip())
    tree = ast.parse(text)
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.Expr):
        raise ValueError
    if sum(1 for _ in ast.walk(tree)) > 80:
        raise ValueError
    return _linear(tree.body[0].value)


def _power_product(text: str) -> _Terms:
    factors = text.split("*")
    if len(factors) > 10:
        raise ValueError
    coefficient, degree, base = 1, 0, None
    for factor in factors:
        match = re.fullmatch(
            r"(-?)([0-9]{0,5}) *([a-zA-Z])(?: *\^ *([1-9][0-9]?))?", factor.strip()
        )
        if not match:
            coefficient = _integer(coefficient * _integer(factor.strip()))
            continue
        sign, scalar, name, exponent = match.groups()
        if base is not None and name != base:
            raise ValueError
        base = name
        coefficient = _integer(coefficient * int((sign or "") + (scalar or "1")))
        degree += int(exponent or "1")
    if not base or not degree or not coefficient:
        raise ValueError
    return Counter({base if degree == 1 else f"{base}^{degree}": coefficient})


def _perimeter(match: re.Match[str]) -> _Terms:
    shape, count = match["shape"], match["count"]
    if match["target"] not in {None, shape}:
        raise _Incorrect
    sides = [_parse_linear(side) for side in match["sides"].split(",")]
    n = _SHAPES[shape]
    if len(sides) != n or count not in {None, str(n), _SIDE_COUNTS[n]}:
        raise _Incorrect
    total = Counter()
    for side in sides:
        total.update(side)
    names = set(total) - {""}
    if len(names) != 1:
        raise ValueError
    variable = names.pop()

    # A nondegenerate polygon exists exactly when every side length s
    # satisfies s > 0 and perimeter - 2s > 0 for a common value of the variable.
    low, high = None, None
    for side in sides:
        slack = total.copy()
        slack.subtract(_scale(side, 2))
        for inequality in (side, slack):
            k, c = inequality[variable], inequality[""]
            if k == 0:
                if c <= 0:
                    raise _Incorrect
                continue
            bound = Fraction(-c, k)
            if k > 0:
                low = bound if low is None else max(low, bound)
            else:
                high = bound if high is None else min(high, bound)
    if low is not None and high is not None and low >= high:
        raise _Incorrect
    if shape == "梯形":
        # Take the opposite pair with the larger length difference as bases.
        # Identical absolute differences leave no strictly feasible pair.
        a, b, c, d = (s.copy() for s in sides)
        a.subtract(c)
        b.subtract(d)
        if a == b or a == _scale(b, -1):
            raise ValueError
    return total


def _solve(prompt: str) -> _Terms:
    if not isinstance(prompt, str) or len(prompt) > 320:
        raise ValueError
    text = " ".join(prompt.translate(_PUNCTUATION).replace("\\n", " ").split())
    text = text.removesuffix("。").strip()
    if match := _PERIMETER.fullmatch(text):
        return _perimeter(match)
    if not (match := _SIMPLIFY.fullmatch(text)):
        raise ValueError
    expr = match["expr"]
    if not 1 <= len(set(_LETTER.findall(expr))) <= 2:
        raise ValueError
    return _power_product(expr) if "^" in expr else _parse_linear(expr)


def _text_answer(text: str) -> _Terms:
    if not isinstance(text, str) or not 1 <= len(text) <= 96:
        raise ValueError
    text = text.translate(_PUNCTUATION).strip()
    if re.search(r"[0-9] +[0-9]|[+-] *[+-]", text):
        raise ValueError
    terms = Counter()
    for part in re.split(r"(?=[+-])", text.replace(" ", "")):
        if not part:
            continue
        part = part.removeprefix("+")
        m = re.fullmatch(r"(-?)(?:([0-9]{1,6})\*?)?([a-zA-Z](?:\^[1-9][0-9]?)?)", part)
        if m:
            key, value = m[3], int(m[1] + (m[2] or "1"))
        else:
            key, value = "", _integer(part)
        if key in terms or (not value and text != "0"):
            raise _Incorrect
        terms[key] = value
    if not terms:
        raise ValueError
    return terms


def _monomial(node: dict, *, allow_product: bool = True) -> tuple[str, int]:
    """Permit the sign on a coefficient, the symbol, or the whole term."""
    if node["type"] == "neg":
        node = node["arg"]
        sign = -1
    else:
        sign = 1
    match node:
        case {"type": "number", "value": value}:
            return "", sign * _integer(value)
        case {"type": "symbol", "name": str(name)} if _LETTER.fullmatch(name):
            return name, sign
        case {
            "type": "pow",
            "base": {"type": "symbol", "name": str(name)},
            "exponent": {"type": "number", "value": degree},
        }:
            power = _integer(degree)
            if not _LETTER.fullmatch(name) or not 2 <= power <= 10:
                raise ValueError
            return f"{name}^{power}", sign
        case {"type": "mul", "args": [left, right]} if allow_product:
            a, x = _monomial(left, allow_product=False)
            b, y = _monomial(right, allow_product=False)
            if bool(a) == bool(b):
                raise _Incorrect
            return a or b, sign * x * y
        case {"type": "mul" | "add"}:
            raise _Incorrect
    raise ValueError


def _normalized_terms(tree: dict) -> _Terms:
    nodes = tree["args"] if tree["type"] == "add" else [tree]
    terms = Counter()
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 3:
        raise ValueError
    # Two letters and a constant can be encoded with one n-ary Add or two
    # binary Adds. Preserve each term so duplicate powers still fail below.
    nodes = [part for node in nodes for part in (node["args"] if node["type"] == "add" else [node])]
    if len(nodes) > 3:
        raise _Incorrect
    for item in nodes:
        key, value = _monomial(item)
        if key in terms or (not value and (key or len(nodes) > 1)):
            raise _Incorrect
        terms[key] = value
    return terms


def verify_algebra(candidate: dict, grader_client) -> str | None:
    """Compare independently solved coefficients with text and both MathJSON answers."""
    try:
        solved = _solve(candidate["prompt"])
        assertions = candidate["verification_assertions"]
        if _text_answer(assertions["final_answer_text"]) != solved:
            return _INCORRECT
        rule = candidate["rule_json"]
        variables = rule.get("variables", [])
        if (
            not isinstance(variables, list)
            or len(variables) > 2
            or not all(isinstance(name, str) and _LETTER.fullmatch(name) for name in variables)
        ):
            return _UNVERIFIED
        encoded = assertions["final_answer_mathjson"]
        if not isinstance(encoded, str) or len(encoded) > 1024:
            return _UNVERIFIED
        seen = set()
        for value in (rule["expected"], json.loads(encoded)):
            size = _bounded_json_size(value, 1024)
            if size is None or size > 1024:
                return _UNVERIFIED
            payload = json.dumps(value, allow_nan=False)
            if payload in seen:
                continue
            seen.add(payload)
            tree = grader_client.normalize_math_answer({"mathjson": value, "variables": variables})
            if _normalized_terms(tree) != solved:
                return _INCORRECT
        return None
    except _Incorrect:
        return _INCORRECT
    except (VerificationBudgetExceeded, VerificationDependencyTimeout):
        raise
    except Exception:
        # Malformed input and unavailable normalizers cannot supply proof.
        return _UNVERIFIED
