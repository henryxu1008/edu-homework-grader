"""Assertions that cannot be completed by the reader on the student's behalf."""

import pytest
from test_reading_nli import rubric
from test_semantic_review import facts, finding, snapshot

from edu_grader.reading_answer_slots import calendar_equivalent, missing_detail, reversed_movement
from edu_grader.semantic_review import reconcile


@pytest.mark.parametrize(
    "prompt,answer,reference",
    [
        ("where did bo finish the race", "at the end of the race", "a stone arch"),
        ("where did bo finish the race", "somewhere else", "a stone arch"),
        ("how much did they pay", "the price shown on the tag", "sixty pence"),
        ("what did it lift", "it lifted an object", "a heavy crate"),
        ("what day did the boat arrive", "the day it arrived", "friday"),
        ("which member won", "one of the members", "ada"),
        ("what date was the trip", "the date of the trip", "the sixth"),
    ],
)
def test_missing_answer_cannot_be_filled_by_the_rubric(prompt, answer, reference):
    assert missing_detail(prompt, answer, [reference])


@pytest.mark.parametrize(
    "prompt,answer,reference",
    [
        ("where did bo finish the race", "at the end of maple street", "the maple cul de sac"),
        ("how much did they pay", "the price shown on the tag was 60p", "sixty pence"),
        ("what did it lift", "it lifted an object", "an object"),
        ("what day was the concert", "the day after the parade", "sunday"),
        ("which member won", "one of the members named aria", "the youngest member"),
        ("what came first the van or the train", "the van", "the delivery van"),
        ("when did ellie arrive", "on the day of the exhibition", "on friday"),
    ],
)
def test_descriptive_details_and_direct_options_are_not_placeholders(prompt, answer, reference):
    assert not missing_detail(prompt, answer, [reference])


@pytest.mark.parametrize(
    "answer,ok",
    [
        ("Fire engine", True),
        ("Police car", False),
        ("Engine fire", False),
        ("Arrived first", False),
    ],
)
def test_option_words_are_compared_as_a_whole_before_rejecting_echoes(answer, ok):
    req, old = snapshot(
        answer,
        "The fire engine arrived first. The other vehicles came later.",
        rubric(("", "the fire engine", "fire truck")),
        "Which arrived first: the fire engine, the police car, the ambulance?",
    )
    old.points[0].risks = ["insufficient"]
    point = reconcile(req, old, facts(finding())).points[0]
    assert (not point.risks) == ok


def test_inserting_and_removing_are_opposite_events():
    assert reversed_movement(
        "which key fitted the lock", "the small key", "the little key was removed from the lock"
    )
    assert not reversed_movement(
        "which key was removed from the lock",
        "the small key",
        "the little key was removed from the lock",
    )
    assert not reversed_movement("what fit the lock", "the small key", "the short key")
    assert not reversed_movement(
        "which key fitted the lock",
        "the small key",
        "the small key she pulled out of her pocket fitted the lock",
    )
    assert reversed_movement(
        "which key fitted the lock", "the small key", "the little key was pulled out of the lock"
    )
    assert not reversed_movement(
        "what went into the tin", "rice", "the rice was taken out of the sack and put into the tin"
    )


def test_calendar_terms_require_a_matching_rubric_and_no_extra_values():
    pytest.importorskip("number_parser")
    assert calendar_equivalent("september", "the ninth month of the year", [])
    assert not calendar_equivalent("august", "the ninth month of the year", [])
    assert not calendar_equivalent("september", "the ninth month of last year", [])
    when = "at dusk on the day of the match"
    assert calendar_equivalent(when, "at dusk on tuesday", ["tuesday evening"])
    assert not calendar_equivalent(when, "at dawn on tuesday", ["tuesday evening"])
    assert not calendar_equivalent(when, "at dusk on tuesday", ["wednesday evening"])
    assert not calendar_equivalent(when, "at dusk on tuesday", [])


def test_generic_location_is_insufficient_despite_confident_reviewer():
    req, old = snapshot(
        "At the end of the route.",
        "The route ended at a stone arch.",
        rubric(("", "a stone arch", "a stone gateway")),
        "Where did the route end?",
    )
    result = reconcile(req, old, facts(finding()))
    assert result.points[0].risks


@pytest.mark.parametrize(
    "answer,valid",
    [
        ("The east wall is 12 centimetres lower than the west wall", True),
        ("The east wall is 12 centimetres less high than the west wall", True),
        ("The east wall is 12 centimetres higher than the west wall", False),
        ("The west wall is 12 centimetres lower than the east wall", False),
        ("The north wall is 12 centimetres lower than the west wall", False),
        ("The east wall is not 12 centimetres lower than the west wall", False),
    ],
)
def test_inverted_measurement_binds_both_endpoints(answer, valid):
    from edu_grader.reading_alignment import _comparison_bound

    assert (
        _comparison_bound(
            "west wall",
            answer.lower(),
            "the west wall is twelve centimetres higher than the east one",
            answer.lower(),
        )
        is valid
    )


@pytest.mark.parametrize(
    "claim,expected",
    [
        ("Give each camper 35 centilitres.", "equivalent"),
        ("Give each of the hikers 35 cl.", "equivalent"),
        ("Each camper gets 45 centilitres.", "conflict"),
        ("35 centilitres each hour", "unknown"),
        ("35 millilitres per minute", "unknown"),
    ],
)
def test_each_recipient_does_not_create_a_second_measurement(claim, expected):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    from edu_grader.reading_quantities import compare_quantities

    assert compare_quantities("350 millilitres", claim) == expected


@pytest.mark.parametrize("ids,expected", [([1], False), ([1, 2], False), ([1, 3], True)])
@pytest.mark.parametrize("wrong", [True, False])
def test_separate_identity_and_location_must_both_be_cited(ids, expected, wrong):
    who = "pianist" if wrong else "drummer"
    req, old = snapshot(
        "Pat sits behind the conductor. Bo sits beside the exit.",
        f"The place behind the conductor is for the drummer. A place beside the exit is for a singer. Pat is the {who} and Bo is the singer.",
        rubric(
            ("Pat", "behind the conductor", "at the back"),
            ("Bo", "beside the exit", "next to the exit"),
        ),
        "Where do Pat and Bo sit?",
    )
    point = reconcile(req, old, facts(finding(1, ids), finding(2, [2, 3]))).points[0]
    assert (not point.risks) == (expected and not wrong)


@pytest.mark.parametrize(
    "object_name,verb,ok",
    [("jacket", "left", True), ("bag", "left", False), ("jacket", "found", False)],
)
def test_cross_sentence_placement_binds_one_object_to_the_correct_owner(object_name, verb, ok):
    req, old = snapshot(
        f"Pat {verb} a {object_name} beside the window. Bo left a jacket behind the desk.",
        "The red jacket hangs beside the window. The blue jacket hangs behind the desk. Pat left the red jacket and Bo left the blue one.",
        rubric(
            ("Pat", "beside the window", "at the window"), ("Bo", "behind the desk", "at the desk")
        ),
        "Where did Pat and Bo leave their jackets?",
    )
    point = reconcile(req, old, facts(finding(1, [1, 3]), finding(2, [2, 3]))).points[0]
    assert (not point.risks) == ok
