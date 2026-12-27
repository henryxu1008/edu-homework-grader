"""Synthetic role and arithmetic controls. No passage or previous grading data."""

from fractions import Fraction
from pathlib import Path

import pytest
from pydantic import ValidationError


@pytest.fixture
def rel(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("services/grader/src", "packages/processor-policy/src", "scripts"):
        monkeypatch.syspath_prepend(str(root / folder))
    import relation_math

    return relation_math


def fact(rel, **changes):
    base = dict(kind="count", owner="A", predicate="send", item="parcel", value="3")
    return rel.Fact(**(base | changes))


def check(rel, a, b, expected):
    assert rel.compare(a, b) == rel.compare(b, a) == expected


def test_contract_is_closed_strict_and_does_not_echo_input(rel):
    assert rel.SCHEMA_VERSION == "reading-relation-v1"
    for invalid in (
        {"kind": "other"},
        {"value": 3},
        {"expected": "private grade label"},
        {"passage": "private passage text"},
    ):
        with pytest.raises(ValidationError) as error:
            fact(rel, **invalid)
        assert "private" not in str(error.value)
    with pytest.raises(ValidationError):
        fact(rel).owner = "B"


@pytest.mark.parametrize(
    "changed",
    [
        {"owner": "B", "recipient": "A"},
        {"owner": "C"},
        {"recipient": ""},
        {"item": "letter"},
        {"predicate": "receive"},
        {"kind": "measure", "unit": "kg"},
        {"kind": "identifier"},
    ],
)
def test_role_change_cannot_verify_or_contradict_even_when_values_match(rel, changed):
    left = fact(rel, recipient="B")
    for value in ("3", "4"):
        right = rel.Fact(**(left.model_dump() | changed | {"value": value}))
        check(rel, left, right, "insufficient")


@pytest.mark.parametrize(
    "invalid",
    [
        {"owner": " "},
        {"predicate": ""},
        {"item": ""},
        {"value": "1/0"},
        {"value": "1e100000000"},
        {"value": "1" * 65},
        {"value": "NaN"},
        {"value": "-3"},
        {"unit": "m"},
        {"denominator_unit": "s"},
        {"denominator": "day"},
        {"comparator": "B"},
        {"kind": "delta"},
        {"kind": "ratio", "comparator": "A"},
        {"kind": "ratio", "comparator": "B", "unit": "kg"},
        {"kind": "measure"},
        {"kind": "measure", "unit": "m**2"},
        {"kind": "measure", "unit": "month"},
        {"kind": "rate", "denominator_unit": "h"},
        {"kind": "rate", "denominator": "time", "denominator_unit": "nope"},
        {"kind": "identifier", "unit": "m"},
        {"kind": "identifier", "value": ""},
    ],
)
def test_unusable_facts_cannot_support_themselves(rel, invalid):
    left = fact(rel, **invalid)
    assert rel.quantity(left) is None
    check(rel, left, left, "insufficient")


def test_identifiers_are_opaque_and_never_arithmetic(rel):
    left = fact(rel, kind="identifier", value="007")
    assert rel.quantity(left) is None
    check(rel, left, left, "supported")
    check(rel, left, fact(rel, kind="identifier", value="7"), "conflict")
    check(rel, left, fact(rel, kind="count", value="7"), "insufficient")


def test_exact_measure_scales_and_unequal_dimensions(rel):
    left = fact(rel, kind="measure", value="1/10", unit="litre")
    assert rel.quantity(left) == (Fraction(1, 10000), "meter^3")
    check(rel, left, fact(rel, kind="measure", value="100", unit="ml"), "supported")
    check(rel, left, fact(rel, kind="measure", value="100", unit="mm"), "insufficient")
    right = fact(rel, kind="measure", value="100.00000000000000001", unit="ml")
    check(rel, left, right, "conflict")


def test_rate_keeps_numerator_and_denominator_in_separate_roles(rel):
    speed = dict(kind="rate", denominator="time", item="distance")
    left = fact(rel, **speed, value="36", unit="km", denominator_unit="hour")
    right = fact(rel, **speed, value="10", unit="m", denominator_unit="s")
    assert rel.quantity(left) == (Fraction(10), "meter/second")
    check(rel, left, right, "supported")
    check(rel, left, right.model_copy(update={"value": "36"}), "conflict")
    check(rel, left, right.model_copy(update={"denominator": "trip"}), "insufficient")
    check(rel, left, right.model_copy(update={"denominator_unit": ""}), "insufficient")
    count_rate = fact(rel, kind="rate", denominator="time", denominator_unit="min")
    assert rel.quantity(count_rate) == (Fraction(1, 20), "1/second")
    per_box = fact(rel, kind="rate", denominator="box")
    assert rel.quantity(per_box) == (Fraction(3), "")
    check(rel, per_box, fact(rel), "insufficient")
    length = fact(rel, kind="rate", denominator="base", unit="m", denominator_unit="m")
    mass = fact(rel, kind="rate", denominator="base", unit="g", denominator_unit="g")
    check(rel, length, mass, "insufficient")


@pytest.mark.parametrize(
    ("kind", "direct", "reverse", "verdict"),
    [
        ("ratio", "3/2", "2/3", "supported"),
        ("ratio", "3/2", "3/2", "conflict"),
        ("ratio", "0", "3", "insufficient"),
        ("ratio", "0", "0", "insufficient"),
        ("delta", "+2.5", "-5/2", "supported"),
        ("delta", "+2.5", "2.5", "conflict"),
        ("delta", "0", "-0", "supported"),
    ],
)
def test_inverse_is_specific_to_both_roles_and_relation(
    rel, kind, direct, reverse, verdict
):
    left = fact(rel, kind=kind, comparator="B", value=direct)
    right = fact(rel, kind=kind, owner="B", comparator="A", value=reverse)
    check(rel, left, left, "supported")
    check(rel, left, right, verdict)
    check(rel, left, right.model_copy(update={"owner": "C"}), "insufficient")


def test_signed_delta_converts_units_before_comparing(rel):
    left = fact(rel, kind="delta", comparator="B", value="0.125", unit="kg")
    right = fact(rel, kind="delta", owner="B", comparator="A", value="-125", unit="g")
    check(rel, left, right, "supported")
    check(rel, left, right.model_copy(update={"unit": ""}), "insufficient")
