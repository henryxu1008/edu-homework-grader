"""Offline, adversarial role checks. No fixture IDs, answer keys, parser or model calls."""

import pytest
from test_reading_nli import rubric
from test_semantic_review import facts, finding, snapshot

from edu_grader.contextual_reading import TextRange
from edu_grader.reading_role_review import review_roles
from edu_grader.semantic_review import reconcile

pytest.importorskip("number_parser")
pytest.importorskip("pint")


def check(answer, material, prompt, reference, *, prior=("quantity",), roles=None, **checks):
    req, old = snapshot(answer, material, rubric(("", reference, reference)), prompt)
    point = old.points[0]
    point.risks = list(prior)
    for key, phrase in (roles or {}).items():
        start = material.index(phrase)
        setattr(point.context, key, TextRange(start=start, end=start + len(phrase)))
    reply = facts(finding(**checks))
    before = reconcile(req, old, reply)
    saved = before.model_dump()
    revised, (trace,) = review_roles(req, old, reply)
    assert saved == reconcile(req, old, reply).model_dump()
    original, current = before.points[0].semantic, revised.points[0].semantic
    assert (original.answer_quote, original.source_quotes, original.checks) == (
        current.answer_quote,
        current.source_quotes,
        current.checks,
    )
    return revised.points[0], trace


@pytest.mark.parametrize("entity", ["platform", "machine", "station"])
@pytest.mark.parametrize("code", ["7", "03", "twelve"])
def test_attested_label_is_an_entity_slot_not_an_extra_observation(entity, code):
    sentence = f"Ari sold nine tickets on {entity} number {code}."
    p, trace = check(
        sentence.replace("nine", "9"),
        sentence,
        f"How many tickets did Ari sell on {entity} number {code}?",
        "nine tickets",
    )
    assert (trace, p.risks) == ("verified/identifier", [])


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ("Ari sold 9 tickets on red platform number 4.", "conflict/identifier"),
        ("Ari sold 9 tickets on red platform number 03.", "conflict/identifier"),
        ("Jo sold 9 tickets on red platform number 3.", "insufficient/event"),
        ("Ari sold 9 tickets on blue platform number 3.", "insufficient/event"),
        ("Ari returned 9 tickets on red platform number 3.", "insufficient/event"),
        ("Ari sold 9 tickets on red platform number 3A.", "insufficient/"),
        ("Ari sold 9 tickets on red platform number 3, not 4.", "insufficient/"),
    ],
)
def test_conflicts_and_unverified_events_never_clear_a_warning(answer, reason):
    p, trace = check(
        answer,
        "Ari sold nine tickets on red platform number 3.",
        "How many tickets did Ari sell on red platform number 3?",
        "nine tickets",
    )
    assert trace.startswith(reason)
    assert p.semantic.status == "insufficient" and set(p.risks) == {"quantity", "insufficient"}


@pytest.mark.parametrize(
    "source,question",
    [
        ("The second coach carried nine bags.", "How many bags did the second coach carry?"),
        ("There were nine bags on coach number 2A.", "How many bags were on coach number 2?"),
        ("There were nine bags on coach number 2.", "How many bags were moved?"),
    ],
)
def test_an_ordinal_or_partial_code_cannot_prove_an_identifier(source, question):
    p, trace = check("There were nine bags on coach number 2.", source, question, "nine bags")
    assert trace.startswith("insufficient/")
    assert p.risks


@pytest.mark.parametrize(
    "container, material", [("jar", "honey"), ("bag", "rice"), ("tank", "fuel")]
)
def test_distributive_subject_requires_a_complete_antecedent_and_measured_event(
    container, material
):
    sentence = f"They stored four {container}s of {material}, each weighing six kilograms."
    roles = dict(subject="each", action="weighing", object="six kilograms")
    prompt = f"How much did one {container} weigh?"
    p, trace = check(
        f"One {material} {container} weighed 6000 grams.",
        sentence,
        prompt,
        "six kilograms",
        roles=roles,
        actor="irrelevant",
    )
    assert (trace, p.risks) == ("verified/subject", [])
    for answer in (
        f"One sand {container} weighed 6 kilograms.",
        f"One {material} {container} weighed 7 kilograms.",
        f"Two {material} {container}s weighed 6 kilograms.",
        f"One {material} {container} weighed 6 kilograms on another planet.",
    ):
        p, trace = check(answer, sentence, prompt, "six kilograms", roles=roles)
        assert p.risks and not trace.startswith("verified/")


def test_a_modifier_elsewhere_in_the_sentence_is_not_part_of_the_subject():
    p, trace = check(
        "One blue cart weighed six kilos.",
        "Each red cart weighed six kilos beside a blue cart.",
        "How much did one cart weigh?",
        "six kilos",
        roles=dict(subject="Each red cart", action="weighed", object="six kilos"),
    )
    assert p.risks and trace == "insufficient/cardinality"


@pytest.mark.parametrize("prior", [(), ("ownership",)])
@pytest.mark.parametrize(
    ("source", "answer", "prompt", "reference"),
    [
        (
            "The van held six crates and twelve boxes.",
            "Six crates and thirteen boxes.",
            "What did the van hold?",
            "six crates",
        ),
        (
            "Mia lent Pat six stamps.",
            "Mia borrowed six stamps from Pat.",
            "How many stamps did Mia lend Pat?",
            "six stamps",
        ),
        (
            "They sold six tickets to adults.",
            "Six child tickets.",
            "How many tickets did they sell to adults?",
            "six tickets",
        ),
        (
            "The librarian renewed six books for Liz.",
            "The librarian renewed six books for Sam.",
            "How many books did the librarian renew for Liz?",
            "six books",
        ),
    ],
)
def test_equal_numbers_do_not_prove_an_event_or_participant(
    prior, source, answer, prompt, reference
):
    point, trace = check(answer, source, prompt, reference, prior=prior)
    assert trace.startswith("insufficient/")
    assert "insufficient" in point.risks
    assert set(prior) <= set(point.risks)


def test_semantic_conflict_remains_a_conflict_and_uncertainty_is_not_promoted():
    for signal, expected in [("unknown", "insufficient"), ("conflict", "contradicted")]:
        p, trace = check(
            "Ari sold nine tickets on platform number 7.",
            "Ari sold nine tickets on platform number 7.",
            "How many tickets did Ari sell on platform number 7?",
            "nine tickets",
            actor=signal,
        )
        assert trace == "unchanged/" + expected and p.semantic.status == expected
        assert p.risks


@pytest.mark.parametrize(
    ("noun", "measurement", "converted"),
    [
        ("blue barrel", "six liters", "6000 milliliters"),
        ("red carton", "three kilograms", "3000 grams"),
    ],
)
def test_literal_subject_inherits_only_its_own_property(noun, measurement, converted):
    action = "held" if "liters" in measurement else "weighed"
    roles = dict(subject=f"Each {noun}", action=action, object=measurement)
    p, trace = check(
        f"One {noun} {action} {converted}.",
        f"Each {noun} {action} {measurement}.",
        f"How much did one {noun} hold?",
        measurement,
        roles=roles,
    )
    assert not p.risks and trace == "verified/subject"


@pytest.mark.parametrize("modifier", ["red", "white"])
def test_multiple_possible_antecedents_abstain(modifier):
    p, trace = check(
        f"One {modifier} bag weighed 6 kilograms.",
        "They bought three red bags and two white bags, each weighing six kilograms.",
        "How much did one bag weigh?",
        "six kilograms",
        roles=dict(subject="each", action="weighing", object="six kilograms"),
    )
    assert p.risks and trace.startswith("insufficient/")


def test_a_verified_identifier_cannot_silence_an_unrelated_warning_or_an_unconfirmed_actor():
    sentence = "Ari sold nine tickets on platform number 7."
    for prior, actor in [(("quantity", "role"), "aligned"), (("quantity",), "irrelevant")]:
        p, trace = check(
            sentence,
            sentence,
            "How many tickets did Ari sell on platform number 7?",
            "nine tickets",
            prior=prior,
            actor=actor,
        )
        assert p.risks and trace.startswith("insufficient/")


def test_an_independent_value_conflict_is_not_a_fabricated_model_conflict():
    point, trace = check(
        "Ten parcels.",
        "They packed eight parcels.",
        "How many parcels were packed?",
        "eight parcels",
        prior=(),
    )
    assert trace == "conflict/value"
    assert point.semantic.checks.quantity == "aligned"
    assert point.semantic.status == "insufficient"
    assert set(point.risks) == {"quantity", "insufficient"}


@pytest.mark.parametrize(
    ("answer", "reference"),
    [
        ("Three apples per basket.", "three apples"),
        ("Half past two.", "thirty minutes"),
        ("One meter and five centimeters in height.", "105 centimeters"),
    ],
)
def test_rates_clocks_and_compound_measures_are_outside_the_extra_count_guard(answer, reference):
    point, trace = check(
        answer, f"The report stated {reference}.", "What did it say?", reference, prior=()
    )
    assert trace.startswith("unchanged/") and not point.risks


@pytest.mark.parametrize(
    "sentence,prompt",
    [
        ("Container number 4 held eleven apples.", "Container number 4 held how many apples?"),
        (
            "At counter number 4 Jo sold eleven apples.",
            "How many apples did Jo sell at counter number 4?",
        ),
    ],
)
def test_label_position_does_not_define_its_role(sentence, prompt):
    point, trace = check(sentence.replace("eleven", "11"), sentence, prompt, "eleven apples")
    assert (point.risks, trace) == ([], "verified/identifier")


def test_label_with_a_conflicting_qualifier_in_the_question_is_not_bound():
    sentence = "Ari sold eight pens at green kiosk number 3."
    point, trace = check(
        sentence, sentence, "How many pens did Ari sell at blue kiosk number 3?", "eight pens"
    )
    assert trace.startswith("insufficient/") and point.risks
