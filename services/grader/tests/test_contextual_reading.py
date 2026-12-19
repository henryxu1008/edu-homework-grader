"""Evidence extraction, alignment and safety. Real parser checks use reading-context."""

import pytest
from pydantic import ValidationError

from edu_grader.contextual_reading import (
    ContextParser,
    Observation,
    ReadingContext,
    _focus,
    _locate,
    _qualifier_changed,
    joint_review,
)
from edu_grader.reading_assistance import AssistanceRequest
from test_reading_nli import SIMILAR, SINGLE, Model, rubric


def request(material, question, text, rule=SINGLE):
    return AssistanceRequest(
        schema_version="reading-evidence-v2",
        reading_material=material,
        prompt=question,
        rule=rule,
        text=text,
    )


@pytest.mark.parametrize(
    "prompt,focus",
    [
        ("Why did she leave?", "cause"),
        ("What was his purpose?", "purpose"),
        ("What happened immediately after he left?", "sequence"),
        ("How far away is it?", "quantity"),
        ("Where did she go?", "place"),
        ("What did Nora and Leo each buy?", "comparison"),
        ("What broke?", "detail"),
    ],
)
def test_question_focus(prompt, focus):
    assert _focus(prompt) == focus


def test_anchors_preserve_unicode_offsets_spacing_case_and_word_boundaries():
    text = "  🔔 A postbell rope. The BELL   rope snapped. Bell rope."
    matches = _locate(text, "bell rope")
    assert [text[r.start : r.end] for r in matches] == ["BELL   rope", "Bell rope"]
    assert _locate(text, "rop") == []


def test_old_or_partial_payload_is_never_treated_as_joint_evidence():
    with pytest.raises(ValidationError):
        AssistanceRequest(rule=SINGLE, text="Everything was quiet.")


def test_context_can_only_add_risks():
    class MissingSource:
        def extract(self, req):
            return [Observation(ReadingContext(focus="cause"), ("source",))]

    req = request("It was quiet.", "Why?", "The bell rope had not snapped.")
    result = joint_review(req, SIMILAR, Model(), MissingSource())
    point = result.points[0]
    assert result.requires_review and point.risks == ["negation", "source"]
    assert point.reason == "needs_check" and point.context.source is None
    assert "score" not in result.model_dump_json()


@pytest.mark.parametrize(
    "actual", ["less than four miles", "at least four miles", "almost four miles"]
)
def test_a_boundary_is_not_the_exact_distance(actual):
    assert _qualifier_changed("the track was four miles long", actual, "quantity")
    assert not _qualifier_changed(actual, actual, "quantity")


@pytest.fixture(scope="module")
def parser():
    pytest.importorskip("en_core_web_sm")
    return ContextParser()


@pytest.mark.parametrize(
    "material",
    [
        "The bell rope had snapped. Later the bell rope had snapped again.",
        "The rope looked fine.",
        "The bell rope had snappedness.",
    ],
)
def test_unattributable_anchors_return_no_invented_coordinates(parser, material):
    obs = parser.extract(request(material, "Why did it stop?", "The bell rope had snapped."))[0]
    assert obs.risks == ("source",) and obs.context.anchor is None


def test_exact_quote_can_still_reverse_event_order(parser):
    phrase = "checked the brakes"
    rule = rubric(("", phrase, "tested the brakes"))
    source = "  Before collecting her card, Leah checked the brakes. She waved."

    def check(prompt, answer):
        return parser.extract(request(source, prompt, answer, rule))[0]

    prompt = "What did Leah do before collecting her card?"
    correct = check(prompt, "Leah checked the brakes.")
    assert not correct.risks
    ranges = correct.context

    def actual(r):
        return source[r.start : r.end]

    assert actual(ranges.subject) == "Leah" and actual(ranges.action) == "checked"
    assert actual(ranges.object) == "the brakes" and actual(ranges.anchor) == phrase
    assert "Before collecting" in actual(ranges.time)
    assert "context" in check(prompt, "Leah checked the brakes after collecting her card.").risks
    assert not check(prompt, "After Leah checked the brakes, she collected her card.").risks
    assert (
        "context"
        in check("What did Leah do after collecting her card?", "Leah checked the brakes.").risks
    )


def test_do_not_treat_recipient_as_actor(parser):
    rule = rubric(("", "a large orange bag", "a big orange bag"))
    args = ("Max gave Iris a large orange bag.", "What did Max give Iris?")
    assert (
        "role" in parser.extract(request(*args, "Iris gave Max a large orange bag.", rule))[0].risks
    )
    assert not parser.extract(request(*args, "Iris was given a large orange bag by Max.", rule))[
        0
    ].risks


def test_cause_cannot_be_reversed(parser):
    source = "The band stopped playing because the bell rope had snapped."
    prompt = "Why did the band stop playing?"
    r = parser.extract(request(source, prompt, "Stopping the band caused the bell rope to snap."))[
        0
    ]
    assert "context" in r.risks
    assert "because" in source[r.context.cause.start : r.context.cause.end]


def test_ownership_not_transferred_between_two_actions(parser):
    rule = rubric(("Mia", "red boots", "red shoes"), ("Leo", "blue boots", "blue shoes"))
    material = "Mia packed red boots. Leo packed blue boots."
    req = request(material, "What did Mia and Leo each pack?", material, rule)
    assert all(not r.risks for r in parser.extract(req))
    other = "Mia packed blue boots. Leo packed red boots."
    assert all(
        "ownership" in r.risks
        for r in parser.extract(req.model_copy(update={"reading_material": other}))
    )


def test_separate_temporal_anchors_and_counted_nouns(parser):
    rule = rubric(("", "checked the straps", "tested the straps"))
    req = request(
        "After choosing a paddle, Kim checked the straps. Then she boarded the canoe.",
        "What did Kim do before boarding the canoe?",
        "She checked the straps.",
        rule,
    )
    assert not parser.extract(req)[0].risks
    pair = rubric(
        ("July", "thirty minutes late", "half an hour late"),
        ("August", "ten minutes late", "10 minutes late"),
    )
    req = request(
        "In July, they were thirty minutes late. In August, they were ten minutes late.",
        "How late were they in July and in August?",
        "In July, they were half an hour late. In August, they were ten minutes late.",
        pair,
    )
    assert all(not obs.risks for obs in parser.extract(req))
    changed = req.model_copy(
        update={
            "text": "In July, they were twenty minutes late. In August, they were ten minutes late."
        }
    )
    assert "quantity" in parser.extract(changed)[0].risks


def test_question_and_passage_must_agree_even_if_the_answer_omits_the_actor(parser):
    rule = rubric(("", "an orange bag", "a bag that was orange"))
    req = request("Noah bought an orange bag.", "What did Maya buy?", "An orange bag.", rule)
    assert "role" in parser.extract(req)[0].risks


def test_condition_marker_and_changed_owner(parser):
    rule = rubric(("", "wear his helmet", "put on his helmet"))
    req = request(
        "Tim must wear his helmet if he rides.",
        "What must Tim do if he rides?",
        "He must wear his helmet unless he rides.",
        rule,
    )
    obs = parser.extract(req)[0]
    assert obs.context.condition and "context" in obs.risks
    changed = req.model_copy(update={"text": "He must wear his friend's helmet."})
    assert "entity" in parser.extract(changed)[0].risks


def test_date_offsets_refer_to_the_specific_source_action(parser):
    rule = rubric(("Mia", "two books", "a pair of books"), ("Leo", "five books", "five volumes"))
    material = "Mia borrowed two books on Monday. Leo borrowed five books on Tuesday."
    observations = parser.extract(
        request(material, "How many books did Mia and Leo each borrow?", material, rule)
    )
    dates = [r.context.time for r in observations]
    assert [material[s.start : s.end] for s in dates] == ["on Monday", "on Tuesday"]


@pytest.mark.parametrize(
    "answer, reversed_points",
    [
        ("On Monday, Mia gave Leo two books. On Tuesday, Leo gave Mia five books.", []),
        ("On Tuesday, Leo gave Mia five books and on Monday, Mia gave Leo two books.", []),
        ("On Monday, Leo gave Mia two books. On Tuesday, Leo gave Mia five books.", [0]),
        ("On Monday, Mia gave Leo two books. On Tuesday, Mia gave Leo five books.", [1]),
        ("On Monday, Mia gave Leo two books.", []),
    ],
)
def test_reciprocal_actions_only_compare_the_corresponding_roles(parser, answer, reversed_points):
    material = "On Monday, Mia gave Leo two books. On Tuesday, Leo gave Mia five books."
    rule = rubric(
        ("Monday", "two books", "a pair of books"),
        ("Tuesday", "five books", "five volumes"),
    )
    req = request(material, "How many books were given on Monday and on Tuesday?", answer, rule)
    result = joint_review(req, SIMILAR, Model(), parser)
    assert [i for i, p in enumerate(result.points) if "role" in p.risks] == reversed_points
    if "Tuesday" not in answer:
        assert "ownership" in result.points[1].risks
    elif not reversed_points:
        assert all(not p.risks for p in result.points)


def test_reciprocal_actions_align_coordinated_source_and_question_clauses(parser):
    material = "On Monday, Mia gave Leo two books and on Tuesday, Leo gave Mia five books."
    question = "How many books did Mia give Leo on Monday and how many did Leo give Mia on Tuesday?"
    rule = rubric(
        ("Monday", "two books", "a pair of books"),
        ("Tuesday", "five books", "five volumes"),
    )
    req = request(material, question, material, rule)
    assert all(not obs.risks for obs in parser.extract(req))
    swapped = req.model_copy(update={"text": material.replace("Leo gave Mia", "Mia gave Leo")})
    first, second = parser.extract(swapped)
    assert not first.risks and "role" in second.risks


@pytest.mark.parametrize(
    "answer, reversed_cause",
    [
        ("The band stopped playing as a result of the bell rope snapping.", False),
        ("As a result of the bell rope snapping, the band stopped playing.", False),
        ("The bell rope snapped. As a result, the band stopped playing.", False),
        ("The bell rope snapped as a result of the band stopping.", True),
        ("As a result of the band stopping, the bell rope snapped.", True),
        ("The band stopped playing. As a result, the bell rope snapped.", True),
        ("The bell rope snapping caused the band to stop playing.", False),
        ("The bell rope snapping was caused by the band stopping.", True),
        (
            "The band stopped playing because the bell rope had snapped, which caused a crash.",
            False,
        ),
        ("The band stopped playing. A loose roof tile caused a crash.", False),
        ("The rope broke. The band stopping caused the crash.", True),
        ("There was a crash. The band stopping caused the bell rope to snap.", True),
    ],
)
def test_causal_connector_direction(parser, answer, reversed_cause):
    material = "The band stopped playing as a result of the bell rope snapping."
    rule = rubric(("", "the bell rope snapping", "the bell rope snapped"))
    req = request(material, "Why did the band stop playing?", answer, rule)
    assert ("context" in parser.extract(req)[0].risks) is reversed_cause


@pytest.mark.parametrize(
    "answer, expected",
    [
        ("The coach gave Mia a red hat and gave Leo a green scarf.", [0, 1]),
        ("Mia gave the coach a red hat and Leo gave the coach a green scarf.", []),
        ("The coach gave Mia a red hat and Leo gave the coach a green scarf.", [0]),
    ],
)
def test_coordinated_action_keeps_its_own_or_inherited_actor(parser, answer, expected):
    material = "Mia gave the coach a red hat. Leo gave the coach a green scarf."
    rule = rubric(("Mia", "a red hat", "a red cap"), ("Leo", "a green scarf", "a green wrap"))
    req = request(material, "What did Mia and Leo each give their coach?", answer, rule)
    assert [i for i, obs in enumerate(parser.extract(req)) if "role" in obs.risks] == expected


def test_do_supported_predicate_is_compared_even_with_ambiguous_part_of_speech(parser):
    material = "The soccer team practiced in the gym because the field was muddy."
    rule = rubric(("", "the field was muddy", "the pitch was wet"))
    question = "Why did the soccer team practice in the gym?"
    correct = request(material, question, "The muddy field made them practice in the gym.", rule)
    wrong = request(material, question, "Practicing in the gym made the field muddy.", rule)
    assert "context" not in parser.extract(correct)[0].risks
    assert "context" in parser.extract(wrong)[0].risks
