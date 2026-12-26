"""Exact, inspectable quantity comparisons independent of the English parser."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Literal

Comparison = Literal["equivalent", "conflict", "unknown", "absent"]


@dataclass(frozen=True, slots=True)
class Amount:
    """One observation. Values and units are in the same Pint base system on both sides."""

    value: Fraction
    kind: Literal["measure", "calendar", "count", "share"]
    unit: str = ""
    referent: tuple[str, ...] = ()
    per: bool = False
    # Bind relational complements separately from dimensional equivalence.
    complement: tuple[str, ...] = field(default=(), compare=False)

    @property
    def role(self) -> tuple[bool, str, str, tuple[str, ...]]:
        return self.per, self.kind, self.unit, self.referent


Amounts = tuple[Amount, ...]


@dataclass(frozen=True, slots=True)
class QuantityComparison:
    """An independent check of quantities only, never a verdict on the whole answer."""

    result: Comparison
    reason: str
    expected: Amounts = ()
    actual: Amounts = ()


def _values(a: Fraction, b: Fraction, reason: str = "value") -> tuple[Comparison, str]:
    return ("equivalent" if a == b else "conflict"), reason


def _single(a: Amount, b: Amount) -> tuple[Comparison, str]:
    if a.kind != b.kind or a.per != b.per:
        return "unknown", "role"
    if a.unit != b.unit:
        return ("conflict" if a.kind == "measure" else "unknown"), "unit"
    if a.referent != b.referent:
        short, long = sorted((a.referent, b.referent), key=len)
        # One isolated share or measurement can be stated without its complement.
        # Counts can add detail to an explicit head, but cannot replace it.
        if a.kind == "count":
            if not short or long[-len(short) :] != short:
                return "unknown", "referent"
        elif short:
            return "unknown", "referent"
    return _values(a.value, b.value)


def _rate(amounts: Amounts) -> tuple[Amount, Amount] | None:
    if len(amounts) != 2:
        return None
    top, base = sorted(amounts, key=lambda a: a.per)
    if top.per or not base.per or base.value <= 0:
        return None
    if base.kind == "count" and not base.referent:
        return None
    return top, base


def _compare(expected: Amounts, actual: Amounts) -> tuple[Comparison, str]:
    if not expected or not actual:
        return "unknown", "missing"
    if len(expected) != len(actual):
        return "unknown", "cardinality"
    if len(expected) == 1:
        return _single(expected[0], actual[0])
    if any(a.per for a in expected + actual):
        left, right = _rate(expected), _rate(actual)
        if not left or not right:
            return "unknown", "rate_structure"
        a, b = left
        c, d = right
        if (a.kind, b.kind) != (c.kind, d.kind):
            return "unknown", "role"
        if (a.unit, b.unit) != (c.unit, d.unit):
            return ("conflict" if "calendar" not in (a.kind, b.kind) else "unknown"), "unit"
        if (a.referent, b.referent) != (c.referent, d.referent):
            # Two *named* counts can exchange numerator and denominator only
            # if the corresponding values are reciprocal.
            if (
                a.kind == b.kind == "count"
                and (a.referent, b.referent) == (d.referent, c.referent)
                and a.value > 0
                and c.value > 0
            ):
                return _values(a.value / b.value, d.value / c.value, "ratio")
            return "unknown", "referent"
        return _values(a.value / b.value, c.value / d.value, "rate")

    # Match roles first. Sorting by value alone permits a swap, while zipping
    # positions rejects a legitimate permutation of complete observations.
    if Counter(a.role for a in expected) != Counter(a.role for a in actual):
        return "unknown", "referent"
    if len({a.role for a in expected}) != len(expected):
        if Counter(expected) != Counter(actual):
            return "conflict", "value"
        return "unknown", "ambiguous"
    return ("equivalent" if set(expected) == set(actual) else "conflict"), "bindings"


def compare_amounts(expected: Amounts, actual: Amounts) -> QuantityComparison:
    result, reason = _compare(expected, actual)
    return QuantityComparison(result, reason, expected, actual)
