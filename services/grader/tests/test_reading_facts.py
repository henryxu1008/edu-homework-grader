"""Structural evidence checks independent of model weights or a particular corpus."""

import json
from dataclasses import FrozenInstanceError
from unittest.mock import Mock

import pytest
from test_reading_nli import rubric
from test_semantic_review import facts, finding, snapshot

from edu_grader.contextual_reading import TextRange
from edu_grader.reading_alignment import align_point
from edu_grader.reading_facts import prepare_facts
from edu_grader.semantic_review import assisted_review, content_for, reconcile


def test_evidence_is_bound_to_the_literal_anchor_and_role_offsets():
    req, old = snapshot(
        "Six pins.",
        "Bo counted six pins. Jo counted nine pins.",
        rubric(("", "six pins", "6 pins")),
        "How many pins did Bo count?",
    )
    context = old.points[0].context
    context.subject = TextRange(start=0, end=2)
    context.action = TextRange(start=3, end=10)
    context.object = context.anchor
    (fact,) = prepare_facts(req, old).points
    assert (fact.source.actor, fact.source.action, fact.source.object) == (
        "Bo",
        "counted",
        "six pins",
    )
    assert fact.claim.text == req.text
    with pytest.raises(FrozenInstanceError):
        fact.owner = "Jo"
    context.action = TextRange(start=23, end=30)
    with pytest.raises(ValueError, match="source"):
        content_for(req, old)
    context.action = None
    context.anchor = TextRange(start=0, end=2)
    with pytest.raises(ValueError, match="reference"):
        reconcile(req, old, facts(finding()))


def test_same_words_cannot_substitute_a_count_for_a_percentage_anchor():
    req, old = snapshot(
        "50%.", "The rate was 50%.", rubric(("", "50%", "one half")), "What was the rate?"
    )
    anchor = old.points[0].context.anchor
    old.points[0].context.anchor = TextRange(start=anchor.start, end=anchor.end - 1)
    with pytest.raises(ValueError, match="reference"):
        content_for(req, old)


@pytest.mark.parametrize("owner", ["Lea", "Evan"])
@pytest.mark.parametrize("noun", ["markers", "trays"])
@pytest.mark.parametrize(
    "answer,ok", [("Six.", True), ("6", True), ("Seven", False), ("6 kg", False)]
)
def test_a_bare_count_requires_an_explicit_referent_in_the_question(owner, noun, answer, ok):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        answer,
        f"{owner} counted six blue {noun}.",
        rubric(("", f"six blue {noun}", f"6 blue {noun}")),
        f"How many blue {noun} did {owner} count?",
    )
    old.points[0].risks = ["quantity"]
    assert bool(reconcile(req, old, facts(finding())).points[0].risks) is not ok
    if ok:
        (fact,) = prepare_facts(req, old).points
        assert align_point(req, fact).amounts.reason == "question_object"
        req.prompt = f"How many red {noun} did {owner} count?"
        assert reconcile(req, old, facts(finding())).points[0].risks


@pytest.mark.parametrize(
    "reference,source,question",
    [
        ("6 children", "6 children came.", "How many children came?"),
        ("six blue birds", "Six blue birds flew away.", "How many blue birds flew away?"),
        ("three guests", "Three guests sat by the window.", "Who sat by the window?"),
    ],
)
def test_literal_source_keeps_the_anchored_count_separate_from_its_predicate(
    reference, source, question
):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        source.lower().removesuffix("."),
        source,
        rubric(("", reference, "another wording")),
        question,
    )
    (fact,) = prepare_facts(req, old).points
    assert align_point(req, fact).amounts.reason == "source_count"
    for previous in ([], ["quantity"]):
        old.points[0].risks = previous
        assert not reconcile(req, old, facts(finding())).points[0].risks


@pytest.mark.parametrize(
    "answer",
    ["6 children left.", "6 children came late.", "6 parents came.", "7 children came."],
)
def test_changed_claim_cannot_borrow_the_source_count_boundary(answer):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        answer, "6 children came.", rubric(("", "6 children", "six children")), "Who came?"
    )
    old.points[0].risks = []
    assert reconcile(req, old, facts(finding())).points[0].risks


def test_a_changed_referent_is_checked_even_when_the_baseline_did_not_flag_a_quantity():
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        "Twelve wooden boxes.",
        "The van carried twelve wooden chairs.",
        rubric(("", "twelve wooden chairs", "a dozen wooden chairs")),
        "What did the van carry?",
    )
    for previous in ([], ["ownership"]):
        old.points[0].risks = previous
        assert reconcile(req, old, facts(finding())).points[0].risks


def test_custom_reviewer_cannot_omit_answer_fit_or_use_a_non_offered_citation():
    req, old = snapshot(
        "It snapped.",
        "The bell rope had snapped. That ended the show. A dog slept by the gate.",
    )
    wire = json.loads(content_for(req, old))
    assert "1" not in wire["points"][0]["citation_options"]
    for row in (finding(source_ids=[1, 2]), finding() | {"answer_fit": "complete"}):
        reviewer = Mock()
        reviewer.review.return_value = facts(row)
        assert assisted_review(req, old, reviewer) is old


@pytest.mark.parametrize("answer,ok", [("seven maps", True), ("seven ropes", False)])
def test_a_named_answer_can_expand_the_same_bare_reference_only(answer, ok):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        answer,
        "The hikers packed seven.",
        rubric(("", "seven", "7")),
        "How many maps did the hikers pack?",
    )
    old.points[0].risks = ["quantity"]
    assert bool(reconcile(req, old, facts(finding())).points[0].risks) is not ok


@pytest.mark.parametrize(
    "answer,expected",
    [("Six parcels", True), ("Seven parcels", False), ("Six carts", False)],
)
def test_rubric_noun_alias_must_preserve_the_full_observation(answer, expected):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        answer,
        "Jo delivered six packages.",
        rubric(("", "six packages", "6 parcels")),
        "What did Jo deliver?",
    )
    old.points[0].risks = ["quantity"]
    assert bool(reconcile(req, old, facts(finding())).points[0].risks) is not expected


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("competitor", [False, True])
def test_shortened_owner_requires_a_unique_object_and_keeps_the_literal_answer(reverse, competitor):
    claims = ["The tray was blue", "The basket was green"]
    if reverse:
        claims.reverse()
    req, old = snapshot(
        ". ".join(claims) + ".",
        "The wide tray was blue. The tall basket was green."
        + (" A second tray was yellow." if competitor else ""),
        rubric(
            ("the wide tray", "blue", "blue in colour"),
            ("the tall basket", "green", "green in colour"),
        ),
        "What colours were the wide tray and the tall basket?",
    )
    first, second = prepare_facts(req, old).points
    assert (first.claim.fact is None) == competitor
    assert second.claim.fact
    if not competitor:
        span = first.claim.quote
        assert req.text[span.start : span.end] == "The tray was blue"
        for point in old.points:
            point.risks = ["ownership"]
        assert all(not p.risks for p in reconcile(req, old, facts(finding(), finding(2))).points)
        req.text = "The basket was blue. The tray was green."
        assert all(p.risks for p in reconcile(req, old, facts(finding(), finding(2))).points)


@pytest.mark.parametrize(
    "modifier", ["more than six", "six or seven", "at most six", "roughly six"]
)
def test_uncertain_count_cannot_establish_an_exact_observation(modifier):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        f"{modifier} blue markers.",
        "Jo counted six blue markers.",
        rubric(("", "six blue markers", "6 blue markers")),
        "How many blue markers did Jo count?",
    )
    for previous in ([], ["uncertain"], ["quantity"]):
        old.points[0].risks = previous
        assert reconcile(req, old, facts(finding())).points[0].risks


@pytest.mark.parametrize(
    "complement,ok",
    [
        ("from the bridge", False),
        ("longer than the rope", False),
        ("shorter than the rope", False),
        ("in length", True),
        ("long", True),
        ("", True),
    ],
)
def test_dimensionally_equal_values_must_express_the_requested_relation(complement, ok):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    req, old = snapshot(
        f"The red pole was 600 cm {complement}. The blue pole was 400 cm long.",
        "The red pole was six meters long. The blue pole was four meters long.",
        rubric(
            ("the red pole", "six meters long", "6 m"), ("the blue pole", "four meters long", "4 m")
        ),
        "How long were the red pole and the blue pole?",
    )
    for point in old.points:
        point.risks = ["quantity"]
    one, two = reconcile(req, old, facts(finding(), finding(2))).points
    assert (not one.risks) == ok
    assert not two.risks


@pytest.mark.parametrize(
    "dimension,expression,ok",
    [
        ("wide", "50 cm high plus 500 mm wide", False),
        ("high", "50 cm wide + 500 mm high", False),
        ("wide", "50 cm high plus 500 mm", False),
        ("thick", "50 cm deep plus 500 mm", False),
        ("wide", "50 cm wide plus another 500 mm", True),
        ("wide", "50 cm + 500 mm wide", True),
        ("high", "50 cm tall plus 500 mm high", True),
    ],
)
def test_added_measurements_preserve_the_requested_property(dimension, expression, ok):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    reference = f"one meter {dimension}"
    req, old = snapshot(
        f"The box was {expression}.",
        f"The box was {reference}.",
        rubric(("", reference, "100 cm")),
        f"How {dimension} was the box?",
    )
    for previous in ([], ["quantity"]):
        old.points[0].risks = previous
        point = reconcile(req, old, facts(finding())).points[0]
        assert point.risks == ([] if ok else previous or ["insufficient"])


def test_an_alias_used_as_the_answer_still_needs_its_unique_owner_bridge():
    req, old = snapshot(
        "Flo rode Moon. Ben rode Kite.",
        "The pony with a white mane is called Moon. The pony with a black mane is called Kite. "
        "Flo rode the white-maned pony and Ben rode the black-maned one.",
        rubric(("Flo", "Moon", "the pony Moon"), ("Ben", "Kite", "the pony Kite")),
        "Which pony did Flo ride and which did Ben ride?",
    )
    result = reconcile(req, old, facts(finding(1, [1, 3]), finding(2, [2, 3])))
    assert all(not p.risks for p in result.points)
    assert reconcile(req, old, facts(finding(), finding(2))).points[0].risks
    req.text = "Flo rode Kite. Ben rode Moon."
    assert all(
        p.risks for p in reconcile(req, old, facts(finding(1, [1, 3]), finding(2, [2, 3]))).points
    )


@pytest.mark.parametrize("reverse", [True, False])
def test_two_short_counts_bind_only_to_the_requested_object_and_quoted_owner(reverse):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    parts = ["Jo had five", "Tim had eight"]
    if reverse:
        parts.reverse()
    req, old = snapshot(
        ". ".join(parts) + ".",
        "Jo had five maps. Tim had eight maps.",
        rubric(("Jo", "five maps", "5 maps"), ("Tim", "eight maps", "8 maps")),
        "How many maps did Jo and Tim have?",
    )
    for point in old.points:
        point.risks = ["quantity"]
    assert all(not p.risks for p in reconcile(req, old, facts(finding(), finding(2))).points)
    req.text = "Tim had five. Jo had eight."
    assert all(p.risks for p in reconcile(req, old, facts(finding(), finding(2))).points)
