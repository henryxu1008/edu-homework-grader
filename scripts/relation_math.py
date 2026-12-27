"""Offline exact comparison of canonical relations, independent of text and labels."""

from __future__ import annotations

from fractions import Fraction
from functools import cache
from typing import Literal

from edu_grader.reading_quantities import _REGISTRY_LOCK, _UNITS_BY_NAME, _registry
from pydantic import BaseModel, ConfigDict

SCHEMA_VERSION = "reading-relation-v1"
Verdict = Literal["supported", "conflict", "insufficient"]
Quantity = tuple[Fraction, str]


class Fact(BaseModel):
    """Canonical role IDs. Delta is owner − comparator, ratio is owner / comparator.

    A rate is per one denominator. Use lowercase grader aliases for physical units.
    """

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    kind: Literal["count", "measure", "rate", "ratio", "delta", "identifier"]
    owner: str
    predicate: str
    item: str
    value: str
    unit: str = ""
    recipient: str = ""
    comparator: str = ""
    denominator: str = ""
    denominator_unit: str = ""


def _valid_roles(f: Fact) -> bool:
    roles = (f.owner, f.predicate, f.item, f.recipient, f.comparator, f.denominator)
    if not (f.owner and f.predicate and f.item and f.value.strip()):
        return False
    if any(role != role.strip() for role in roles):
        return False
    if f.kind in ("ratio", "delta"):
        if not f.comparator or f.comparator == f.owner:
            return False
    elif f.comparator:
        return False
    if f.kind == "rate":
        if not f.denominator:
            return False
    elif f.denominator or f.denominator_unit:
        return False
    if f.kind == "measure":
        return bool(f.unit)
    if f.kind in ("count", "ratio", "identifier"):
        return not f.unit
    return f.kind in ("rate", "delta")


@cache
def _base(unit: str) -> Quantity:
    # Only canonical names from the grader's finite allowlist enter Pint or cache.
    with _REGISTRY_LOCK:
        _, registry = _registry()
    scale, powers = registry.Quantity(1, unit).to_base_units().to_tuple()
    name = "*".join(
        key if power == 1 else f"{key}^{power}" for key, power in sorted(powers)
    )
    return Fraction(scale), name


def _scale(raw: str) -> Quantity | None:
    if not raw:
        return Fraction(1), ""
    unit = _UNITS_BY_NAME.get(raw)
    if not unit or unit in ("month", "year"):
        # Calendar offsets have no context-free conversion to seconds.
        return None
    return _base(unit)


def quantity(f: Fact) -> Quantity | None:
    """Exact value and base units. A rate retains both roles even if units cancel."""
    if not _valid_roles(f) or f.kind == "identifier":
        return None
    # Keep exponent notation and unbounded integers out of Fraction's parser.
    if len(f.value) > 64 or not set(f.value) <= set("0123456789+-./"):
        return None
    try:
        value = Fraction(f.value)
    except (ValueError, ZeroDivisionError):
        return None
    if f.kind == "count" and value < 0:
        return None
    top, base = _scale(f.unit), _scale(f.denominator_unit)
    if top is None or base is None:
        return None
    units = f"{top[1] or '1'}/{base[1]}" if base[1] else top[1]
    return value * top[0] / base[0], units


def compare(a: Fact, b: Fact) -> Verdict:
    """Only unequal values in the same fully bound relation establish conflict."""
    if (a.kind, a.predicate, a.item, a.recipient, a.denominator) != (
        b.kind,
        b.predicate,
        b.item,
        b.recipient,
        b.denominator,
    ):
        return "insufficient"
    reverse = (a.owner, a.comparator) != (b.owner, b.comparator)
    if reverse and (
        a.kind not in ("delta", "ratio")
        or (a.owner, a.comparator) != (b.comparator, b.owner)
    ):
        return "insufficient"
    if a.kind == "identifier":
        if not (_valid_roles(a) and _valid_roles(b)):
            return "insufficient"
        return "supported" if a.value == b.value else "conflict"
    left, right = quantity(a), quantity(b)
    if left is None or right is None or left[1] != right[1]:
        return "insufficient"
    x, y = left[0], right[0]
    if reverse:
        if a.kind == "ratio":
            if not x or not y:
                return "insufficient"
            y = 1 / y
        else:
            y = -y
    return "supported" if x == y else "conflict"
