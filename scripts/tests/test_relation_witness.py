"""Independent numerical controls with synthetic, single-event inputs."""

from pathlib import Path

import pytest


@pytest.fixture
def witness(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("services/grader/src", "packages/processor-policy/src", "scripts"):
        monkeypatch.syspath_prepend(str(root / folder))
    import relation_witness

    return relation_witness


def fact(witness, **changes):
    fields = dict(
        kind="count", owner="Kai", predicate="carry", item="parcel", value="3"
    )
    return witness.Fact(**(fields | changes))


def test_shared_bad_extraction_does_not_prove_a_value(witness):
    error = fact(witness, value="4")
    assert witness.compare(error, error) == "supported"
    for quote in ("three parcels", "3 parcels"):
        text = f"Kai carried {quote} to Jo."
        assert witness.verify_value(text, quote, error) == "conflict"
        assert witness.verify_value(text, text, fact(witness)) == "supported"


def test_count_keeps_modifiers_and_requires_its_noun(witness):
    text = "Kai carried twenty-one red parcels to Jo."
    claim = fact(witness, item="red parcel", value="21")
    assert witness.verify_value(text, "twenty-one red parcels", claim) == "supported"
    for quote in (
        "one red parcels",
        "twenty-one",
        "red parcels",
        "Twenty-one red parcels",
    ):
        assert witness.verify_value(text, quote, claim) == "insufficient"
    for item in ("parcel", "red label", "blue parcel"):
        other = fact(witness, item=item, value="21")
        assert witness.verify_value(text, text, other) == "insufficient"


@pytest.mark.parametrize(
    "text",
    [
        "Kai carried 3 parcels and Jo carried 3 parcels.",
        "Kai carried 3 parcels and 4 boxes.",
        "Kai carried 3 parcels per day.",
        "Kai carried 3 parcels each.",
        "Kai did not carry 3 parcels.",
        "Kai didn't carry 3 parcels.",
        "Kai’ll carry 3 parcels.",
        "Did Kai carry 3 parcels?",
        "Kai might carry 3 parcels.",
        "If Kai carried 3 parcels, Jo waited.",
        "Kai carried at least 3 parcels.",
        "Kai carried more than 3 parcels.",
        "Kai carried 3 parcels more than Jo.",
        "Kai carried about 3 parcels.",
        "Kai carried 3 parcels of labels.",
    ],
)
def test_stripped_context_is_not_a_counterexample(witness, text):
    assert witness.verify_value(text, "3 parcels", fact(witness)) == "insufficient"


@pytest.mark.parametrize(
    ("phrase", "quote"),
    [
        ("1.5 kg", "5 kg"),
        (".5 kg", "5 kg"),
        ("1/5 kg", "5 kg"),
        ("1 / 5 kg", "5 kg"),
        ("-5 kg", "5 kg"),
        ("− 5 kg", "5 kg"),
        ("+ 5 kg", "5 kg"),
        ("±5 kg", "5 kg"),
        ("≥ 5 kg", "5 kg"),
        ("－5 kg", "5 kg"),
        ("2,005 kg", "005 kg"),
        ("05 kg", "05 kg"),
        ("5 kg", "5"),
        ("5 kg per hour", "5 kg"),
        ("5 kg more than Jo", "5 kg"),
        ("5 kg and 300 grams", "5 kg"),
        ("5 kg and 0 grams", "5 kg"),
    ],
)
def test_partial_number_or_relation_cannot_support_a_measure(witness, phrase, quote):
    claim = fact(witness, kind="measure", item="mass", unit="kg", value="5")
    assert (
        witness.verify_value(f"Kai carried {phrase}.", quote, claim) == "insufficient"
    )


def test_physical_dimensions_and_explicit_material(witness):
    text = "Kai carried half a liter of oil."
    claim = fact(witness, kind="measure", item="oil", unit="ml", value="500")
    assert witness.verify_value(text, "half a liter of oil", claim) == "supported"
    for changes, verdict in (
        ({"item": "water"}, "insufficient"),
        ({"unit": "meter"}, "insufficient"),
        ({"value": "49/100", "unit": "liter"}, "conflict"),
    ):
        assert (
            witness.verify_value(text, text, claim.model_copy(update=changes))
            == verdict
        )


def test_measurement_property_cannot_be_swapped_with_same_units(witness):
    claim = fact(witness, kind="measure", item="height", unit="m")
    for word, verdict in (
        ("tall", "supported"),
        ("high", "supported"),
        ("wide", "insufficient"),
    ):
        assert witness.verify_value(f"The arch is 3 m {word}.", "3 m", claim) == verdict


def test_scoped_determiner_requires_a_verified_measured_subject(witness):
    text = "Each blue crate weighs 7 kg."
    claim = fact(
        witness,
        kind="measure",
        predicate="weigh",
        item="blue crate",
        unit="kg",
        value="7",
    )
    check = witness.verify_value
    assert check(text, "7 kg", claim) == "insufficient"
    for quote in (text, "7 kg"):
        assert check(text, quote, claim, measured_subject="blue crate") == "supported"
    for changed, subject in (
        (text, "crate"),
        ("Each crate weighs 7 kg.", "blue crate"),
        ("Each blue crate weighs 7 kg each hour.", "blue crate"),
        ("Each blue crate loses 7 kg per day.", "blue crate"),
        ("Each blue crate weighs 7 kg each.", "blue crate"),
        ("The scales showed 7 kg for each blue crate.", "blue crate"),
        ("Each blue crate could weigh 7 kg.", "blue crate"),
    ):
        assert check(changed, "7 kg", claim, measured_subject=subject) == "insufficient"


@pytest.mark.parametrize(
    "quote", ["60 km per hour", "60 km/h", "120 km every two hours"]
)
def test_physical_rate_requires_its_denominator_and_preserves_scale(witness, quote):
    text = f"Kai drove {quote}."
    claim = fact(
        witness,
        kind="rate",
        predicate="drive",
        item="distance",
        unit="meter",
        value="1000",
        denominator="time",
        denominator_unit="minute",
    )
    assert witness.verify_value(text, quote, claim) == "supported"
    assert (
        witness.verify_value(
            text, quote.split("/")[0].split(" per ")[0].split(" every ")[0], claim
        )
        == "insufficient"
    )
    for changes, verdict in (
        ({"denominator_unit": "second"}, "conflict"),
        ({"denominator_unit": "kg"}, "insufficient"),
        ({"denominator": "distance"}, "insufficient"),
    ):
        assert (
            witness.verify_value(text, text, claim.model_copy(update=changes))
            == verdict
        )


def test_count_rate_uses_nominal_denominator(witness):
    text = "Kai carried six parcels per two trips."
    claim = fact(witness, kind="rate", denominator="trip")
    assert witness.verify_value(text, text, claim) == "supported"
    other = claim.model_copy(update={"denominator": "traveler"})
    assert witness.verify_value(text, text, other) == "insufficient"


def test_comparative_has_an_ordered_target_and_a_signed_value(witness):
    claim = fact(witness, kind="delta", comparator="Jo", value="-3")
    for op, expected in (("fewer", "supported"), ("more", "conflict")):
        quote = f"three {op} parcels than Jo"
        text = f"Kai carried {quote}."
        assert witness.verify_value(text, quote, claim) == expected
        assert (
            witness.verify_value(text, quote.partition(" than")[0], claim)
            == "insufficient"
        )
        assert (
            witness.verify_value(
                text.replace("Jo", "Lee"), text.replace("Jo", "Lee"), claim
            )
            == "insufficient"
        )


def test_comparison_of_a_total_cannot_be_reused_as_a_difference(witness):
    claim = fact(witness, kind="delta", item="mass", unit="kg", comparator="Jo")
    assert (
        witness.verify_value(
            "Kai carried 3 kg more than Jo.", "3 kg more than Jo", claim
        )
        == "supported"
    )
    for total in ("3 kg, more than Jo", "3 kg yesterday, more than Jo"):
        assert (
            witness.verify_value(f"Kai carried {total}.", total, claim)
            == "insufficient"
        )


def test_ratio_needs_both_explicit_operands(witness):
    claim = fact(witness, kind="ratio", comparator="Jo", value="3/2")
    assert witness.verify_value("Kai:Jo = 6:4", "6:4", claim) == "supported"
    assert witness.verify_value("Kai:Jo = 4:6", "4:6", claim) == "conflict"
    for text in (
        "Jo:Kai = 6:4",
        "Kai:Jo = 6:0",
        "Kai carried 3/2.",
        "Kai carried 3:2.",
    ):
        assert witness.verify_value(text, text, claim) == "insufficient"


def test_identifier_is_opaque_and_delimited(witness):
    claim = fact(witness, kind="identifier", item="gate", value="007")
    assert witness.verify_value("Kai reached gate 007.", "007", claim) == "supported"
    assert witness.verify_value("Kai reached gate 7.", "7", claim) == "conflict"
    for text in (
        "Kai reached gate 007-B.",
        "Kai reached gate 007A.",
        "Kai carried 007 parcels.",
    ):
        assert witness.verify_value(text, "007", claim) == "insufficient"
