"""Exact integer-polynomial checks for M2 variants, independent of generated answers.

Each term is keyed by its sorted variables with multiplicity: "" for a constant,
"xxy" for x²y. The input language is bounded before expansion. No source text
is executed or passed to an algebra engine.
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
_PUNCTUATION = str.maketrans("（）：，、−－×·＋÷", "():,,--**+/")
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
    r"(?P<sides>[a-zA-Z0-9, +*/^()-]+?)"
    r"(?:, *其中 *(?P<condition>[a-zA-Z0-9 >,=且+-]+))?[。,] *"
    rf"(?:请)?(?:用(?:只含 *(?P<only>[a-zA-Z]) *的)?最简整式表示|求)"
    rf"(?:这个|该|此)?(?P<target>{'|'.join(_SHAPES)})?"
    r"(?:的)?周长(?:的最简整式)?"
)
_SIMPLIFY = re.compile(
    r"(?:用乘法分配律展开并合并同类项,系数用整数。求|"
    r"化简含一个字母的整式,正确处理括号前的负号。计算:|"
    r"化简:同底数幂相乘。 *)?"
    r"(?:请)?(?:化简(?:下列(?:整)?式|下式|并合并同类项)?|"
    r"(?:用乘法分配律)?展开并合并同类项|合并同类项|"
    r"将下式化为最简形式(?:\(只用正整数指数\))?)"
    r" *:? *(?P<expr>[a-zA-Z0-9^*/() +\-]+)"
)
_Terms = Counter[str]


class _Incorrect(ValueError):
    """A supported question or answer contradicts an exact check."""


def _integer(value: object) -> int:
    if type(value) is int and abs(value) <= 999_999:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,6}", value):
        return int(value)
    raise ValueError


def _scale(terms: _Terms, factor: int) -> _Terms:
    return Counter({name: _integer(factor * coefficient) for name, coefficient in terms.items()})


def _product(a: _Terms, b: _Terms) -> _Terms:
    result = Counter()
    for x, i in a.items():
        for y, j in b.items():
            key = "".join(sorted(x + y))
            if any(key.count(name) > 10 for name in set(key)):
                raise ValueError
            result[key] = _integer(result[key] + _integer(i * j))
            if len(result) > 16:
                raise ValueError
    return result


def _polynomial(node: ast.expr) -> _Terms:
    match node:
        case ast.Constant(value=n):
            return Counter({"": _integer(n)})
        case ast.Name(id=symbol) if _LETTER.fullmatch(symbol):
            return Counter({symbol: 1})
        case ast.UnaryOp(op=ast.USub(), operand=child):
            return _scale(_polynomial(child), -1)
        case ast.BinOp(left=left, op=(ast.Add() | ast.Sub()) as op, right=right):
            terms = _polynomial(left)
            other = _polynomial(right)
            if isinstance(op, ast.Add):
                terms.update(other)
            else:
                terms.subtract(other)
            if len(terms) > 16:
                raise ValueError
            return _scale(terms, 1)
        case ast.BinOp(left=left, op=ast.Mult(), right=right):
            return _product(_polynomial(left), _polynomial(right))
        case ast.BinOp(left=left, op=ast.Div(), right=right):
            match right:
                case ast.Constant(value=n):
                    divisor = _integer(n)
                case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=n)):
                    divisor = -_integer(n)
                case _:
                    raise ValueError
            terms = _polynomial(left)
            if not divisor or any(c % divisor for c in terms.values()):
                raise ValueError
            return Counter({k: c // divisor for k, c in terms.items()})
        case ast.BinOp(left=left, op=ast.Pow(), right=ast.Constant(value=n)):
            if not 1 <= _integer(n) <= 10:
                raise ValueError
            base = _polynomial(left)
            result = base
            for _ in range(n - 1):
                result = _product(result, base)
            return result
    raise ValueError


def _parse(text: str) -> _Terms:
    if not re.fullmatch(r"[a-zA-Z0-9()+*/^ \-]{1,160}", text) or "**" in text:
        raise ValueError
    # Require an unambiguous literal denominator. Reject e.g. 6x/2y, where
    # implicit multiplication could change what is in the denominator.
    if re.search(r"[0-9]{7}|[a-zA-Z][a-zA-Z0-9]|[0-9][eE][+-][0-9]|[+-] *[+-]", text):
        raise ValueError
    if re.search(r"/(?! *(?:-?[0-9]{1,6}|\( *-?[0-9]{1,6} *\)) *(?:$|[)+*/-]))", text):
        raise ValueError
    text = re.sub(r"(?<=[0-9]) *(?=[(a-zA-Z])", "*", text.strip())
    tree = ast.parse(text.replace("^", "**"), mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 80:
        raise ValueError
    return _polynomial(tree.body)


def _check_feasible(inequalities: list[_Terms], variable: str) -> None:
    """Without explicit parameter bounds, all strict linear inequalities must
    hold at a common point. The feasible set is open if nonempty.
    """
    low, high = None, None
    for inequality in inequalities:
        if set(inequality) - {variable, ""}:
            raise ValueError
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


def _check_positive(terms: _Terms, x: str, lower: int, y: str | None) -> None:
    """Prove strict positivity over x > lower or x > y > lower."""
    if y:
        # x = lower + u + v, y = lower + v, with independent u,v > 0.
        if set(terms) - {x, y, ""}:
            raise ValueError
        a, b = terms[x], terms[x] + terms[y]
        c = terms[""] + lower * b
        if min(a, b, c) < 0 or a == b == c == 0:
            raise _Incorrect
        return
    if set(terms) - {x, x * 2, ""}:
        raise ValueError
    # Shift to u = x - lower > 0. A zero at the excluded endpoint is OK,
    # but the minimum at any interior vertex must be strictly positive.
    a = terms[x * 2]
    b = terms[x] + 2 * a * lower
    c = terms[""] + lower * (terms[x] + a * lower)
    if a < 0 or c < 0 or a == b == c == 0 or (b < 0 and 4 * a * c <= b * b):
        raise _Incorrect


def _perimeter(match: re.Match[str]) -> _Terms:
    shape, count = match["shape"], match["count"]
    if match["target"] not in {None, shape}:
        raise _Incorrect
    names = set(_LETTER.findall(match["sides"]))
    if not 1 <= len(names) <= 2:
        raise ValueError
    sides = [_parse(side) for side in match["sides"].split(",")]
    n = _SHAPES[shape]
    if len(sides) != n or count not in {None, str(n), _SIDE_COUNTS[n]}:
        raise _Incorrect
    condition = match["condition"]
    if condition:
        if shape == "梯形" or re.search(r"[0-9] +[0-9]", condition):
            raise ValueError
        bounds = re.fullmatch(
            r"([a-zA-Z])>(?:([a-zA-Z])>)?(-?[0-9]{1,6})"
            r"(?:,?且([a-zA-Z])=([a-zA-Z])([+-][0-9]{1,6}))?",
            condition.replace(" ", ""),
        )
        if not bounds:
            raise ValueError
        x, y, lower, dependent, base, offset = bounds.groups()
        if dependent:
            if y or dependent == x or base != x or names != {x, dependent}:
                raise ValueError
            # Only affine sides are supported for the substitution b = a + k.
            for side in sides:
                if set(side) - {x, dependent, ""}:
                    raise ValueError
                factor = side.pop(dependent, 0)
                side[x] = _integer(side[x] + factor)
                side[""] = _integer(side[""] + factor * int(offset))
        elif y == x or names != ({x, y} if y else {x}):
            raise ValueError
    total = Counter()
    for side in sides:
        total.update(side)
    if match["only"] and any(set(k) - {match["only"]} and v for k, v in total.items()):
        raise _Incorrect
    # A nondegenerate polygon exists exactly when every side length s
    # satisfies s > 0 and perimeter - 2s > 0.
    inequalities = list(sides)
    for side in sides:
        slack = total.copy()
        slack.subtract(_scale(side, 2))
        inequalities.append(slack)
    if condition:
        for inequality in inequalities:
            _check_positive(inequality, x, int(lower), y)
    else:
        if len(names) != 1:
            raise ValueError
        _check_feasible(inequalities, names.pop())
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
    return _parse(expr)


def _text_answer(text: str) -> _Terms:
    if not isinstance(text, str) or not 1 <= len(text) <= 96:
        raise ValueError
    text = text.translate(_PUNCTUATION).strip()
    if re.search(r"[0-9] +[0-9]|[+-] *[+-]|[+-]$", text):
        raise ValueError
    terms = Counter()
    for part in re.split(r"(?=[+-])", text.replace(" ", "")):
        if not part:
            continue
        part = part.removeprefix("+")
        m = re.fullmatch(
            r"(-?)(?:([0-9]{1,6})\*?)?([a-zA-Z](?:\^(?:[2-9]|10))?)"
            r"(?:\*?([a-zA-Z](?:\^(?:[2-9]|10))?))?",
            part,
        )
        if m:
            if m[2] and (m[2].startswith("0") or m[2] == "1"):
                raise _Incorrect
            key, value = "", int(m[1] + (m[2] or "1"))
            for factor in filter(None, m.groups()[2:]):
                if factor[0] in key:
                    raise _Incorrect
                key += factor[0] * int(factor[2:] or "1")
            key = "".join(sorted(key))
        else:
            key, value = "", _integer(part)
        if key in terms or (not value and text != "0"):
            raise _Incorrect
        terms[key] = value
    if not terms:
        raise ValueError
    return terms


def _monomial(node: dict) -> tuple[str, int]:
    """Permit one coefficient, each variable once, and signs on any factor."""
    key, value, has_number = "", 1, False
    stack = [node]
    while stack:
        item = stack.pop()
        match item:
            case {"type": "neg", "arg": child}:
                stack.append(child)
                value *= -1
            case {"type": "number", "value": number}:
                if has_number:
                    raise _Incorrect
                has_number = True
                value *= _integer(number)
            case {"type": "symbol", "name": str(name)} if _LETTER.fullmatch(name):
                if name in key:
                    raise _Incorrect
                key += name
            case {
                "type": "pow",
                "base": {"type": "symbol", "name": str(name)},
                "exponent": {"type": "number", "value": degree},
            }:
                power = _integer(degree)
                if not _LETTER.fullmatch(name) or not 2 <= power <= 10:
                    raise ValueError
                if name in key:
                    raise _Incorrect
                key += name * power
            case {"type": "mul", "args": list(args)} if 2 <= len(args) <= 3:
                stack.extend(args)
            case {"type": "mul" | "add"}:
                raise _Incorrect
            case _:
                raise ValueError
    return "".join(sorted(key)), value


def _normalized_terms(tree: dict) -> _Terms:
    nodes = tree["args"] if tree["type"] == "add" else [tree]
    terms = Counter()
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 3:
        raise ValueError
    # Three terms can be encoded with one n-ary Add or two
    # binary Adds. Preserve each term so duplicate powers still fail below.
    nodes = [part for node in nodes for part in (node["args"] if node["type"] == "add" else [node])]
    for item in nodes:
        key, value = _monomial(item)
        if key in terms or (not value and (key or len(nodes) > 1)):
            raise _Incorrect
        terms[key] = value
    if len(terms) > 3:
        raise ValueError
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
