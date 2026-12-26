"""Offline regression tests with independent invented answers and unanimous reviewers."""

import pytest
from test_reading_nli import rubric
from test_semantic_review import facts, finding, snapshot

from edu_grader.reading_quantities import compare_quantities
from edu_grader.semantic_review import reconcile


@pytest.mark.parametrize(
    "reference,answer,expected",
    [
        ("100 meters", "one tenth of a kilometre", "equivalent"),
        ("30 minutes", "five twelfths of an hour", "conflict"),
        ("20 minutes", "a third of an hour", "equivalent"),
        ("20 minutes", "about a third of an hour", "unknown"),
        ("twice every five minutes", "24 times per hour", "equivalent"),
        ("twice every five minutes", "24 times in an hour", "unknown"),
        ("twice every five minutes", "12 times per hour", "conflict"),
        ("four grams per two litres", "each litre contains two grams", "equivalent"),
        ("four grams per two litres", "two litres per four grams", "conflict"),
        (
            "two parts lime to three parts water",
            "water made up three fifths and lime the other two fifths",
            "equivalent",
        ),
        (
            "one part oil to three parts vinegar",
            "vinegar occupied 75 percent and oil the remaining 25 percent",
            "equivalent",
        ),
        (
            "two parts lime to three parts water",
            "water made up two fifths and lime the other three fifths",
            "conflict",
        ),
        ("two parts lime to three parts water", "two parts water to three parts lime", "conflict"),
        (
            "two parts lime to three parts water",
            "water made up two fifths and milk the other three fifths",
            "unknown",
        ),
        (
            "three parts milk to one part syrup",
            "milk formed a quarter and syrup the other quarter",
            "unknown",
        ),
    ],
)
def test_quantities_keep_roles(reference, answer, expected):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    assert compare_quantities(reference, answer) == expected
    assert compare_quantities(answer, reference) == expected


@pytest.mark.parametrize(
    "question,reference,answer",
    [
        ("Why did the race stop?", "A flooded road", "Something happened to stop the race."),
        (
            "Where was it in relation to the hat?",
            "under the hat",
            "It had a place in relation to the hat.",
        ),
        ("Where did the train go?", "the old town", "It went to the beach."),
        ("When was the pie baked?", "two days after it opened", "The pie was baked on Friday."),
        (
            "How did the cabin compare?",
            "three degrees cooler than the porch",
            "The cabin was three degrees warmer than the porch.",
        ),
        ("What happened?", "The light came on", "The light did not come on."),
        ("What colour was the door?", "the door was blue", "The door was yellow."),
        ("Why did the race stop?", "A flooded road", "Why did the race stop?"),
    ],
)
@pytest.mark.parametrize("previous", [[], ["insufficient", "entity"]])
def test_a_support_vote_cannot_erase_independent_conflicts(question, reference, answer, previous):
    req, old = snapshot(
        answer, reference + ".", rubric(("", reference, "another answer")), question
    )
    old.points[0].risks = previous.copy()
    point = reconcile(req, old, facts(finding())).points[0]
    assert point.reason == "needs_check"
    assert point.semantic.previous_risks == previous
    assert set(previous) <= set(point.risks)
    if not previous:
        assert point.semantic.status == "insufficient"
        assert point.risks == ["insufficient"]


@pytest.mark.parametrize(
    "answer,prior_risks,object_check,supported",
    [
        ("They went to the movie theater.", [], "aligned", True),
        ("They went to a movie theater.", [], "aligned", True),
        ("They went to the movie theater.", ["entity"], "aligned", False),
        ("They went to the movie theater.", [], "irrelevant", False),
        ("They waited at the movie theater.", [], "aligned", False),
    ],
)
def test_destination_paraphrase_needs_entailment_and_the_same_event(
    answer, prior_risks, object_check, supported
):
    req, old = snapshot(
        answer,
        "They went to the cinema.",
        rubric(("", "the cinema", "a cinema")),
        "Where did they go?",
    )
    assert old.points[0].reason == "supported_entailment"
    old.points[0].risks = prior_risks
    point = reconcile(req, old, facts(finding(object=object_check))).points[0]
    assert (not point.risks) == supported


@pytest.mark.parametrize("swapped", [False, True])
def test_short_group_names_keep_their_own_evidence_and_offsets(swapped):
    first, second = ("the red flag", "the green ball")
    one, two = (second, first) if swapped else (first, second)
    req, old = snapshot(
        f"Oak got {two} and Pine got {one}.",
        f"The Pine club received {first}. The Oak club received {second}.",
        rubric(("the Pine club", first, "a red flag"), ("the Oak club", second, "a green ball")),
        "What did each club get?",
    )
    result = reconcile(req, old, facts(finding(), finding(2)))
    for i, p in enumerate(result.points):
        quote = p.semantic.answer_quote
        assert req.text[quote.start : quote.end] == (f"Pine got {one}", f"Oak got {two}")[i]
        assert bool(p.risks) == swapped


def test_spatial_subject_is_not_an_actor_but_requires_its_own_relation():
    req, old = snapshot(
        "The stall was north of the hall.",
        "The stall stood north of the hall. The road ran west of the hall.",
        rubric(
            ("the stall", "north of the hall", "due north"),
            ("the road", "west of the hall", "due west"),
        ),
        "Where were the stall and road?",
    )
    old.points[0].risks = ["ownership"]
    result = reconcile(req, old, facts(finding(actor="irrelevant"), finding(2)))
    assert not result.points[0].risks
    assert "ownership" in result.points[1].risks
    result = reconcile(
        req, old, facts(finding(actor="irrelevant", relation="irrelevant"), finding(2))
    )
    assert "ownership" in result.points[0].risks
    req.text = "The hall was north of the stall."
    result = reconcile(req, old, facts(finding(), finding(2)))
    assert "ownership" in result.points[0].risks


def test_explicit_measurements_cannot_clear_unchecked_actor_ownership():
    req, old = snapshot(
        "Jan gave Ed six shells.",
        "Jan received six shells. Zed received three marbles.",
        rubric(
            ("Jan", "six shells", "six seashells"),
            ("Zed", "three marbles", "a trio of marbles"),
        ),
        "What did each child receive?",
    )
    old.points[0].risks = ["ownership"]
    result = reconcile(req, old, facts(finding(actor="irrelevant"), finding(2)))
    assert result.points[0].risks == ["ownership"]


@pytest.mark.parametrize("unavailable", ["number_parser", "pint"])
def test_fractions_require_tools_and_an_explicit_quantity_check(monkeypatch, unavailable):
    import sys

    from edu_grader import reading_quantities

    req, old = snapshot(
        "It took one fifth of an hour.",
        "The transfer took twelve minutes.",
        rubric(("", "twelve minutes", "12 minutes")),
        "How long did the transfer take?",
    )
    assert old.points[0].risks == ["quantity"]
    unchecked = reconcile(req, old, facts(finding(quantity="irrelevant")))
    assert "quantity" in unchecked.points[0].risks
    reading_quantities._registry.cache_clear()
    monkeypatch.setitem(sys.modules, unavailable, None)
    point = reconcile(req, old, facts(finding())).points[0]
    assert point.risks == ["quantity"]


@pytest.mark.parametrize(
    "left,right,result",
    [
        ("twelve buns", "a dozen sesame buns", "equivalent"),
        ("twelve sweet buns", "a dozen salted buns", "unknown"),
        ("twelve buns", "eleven sesame buns", "conflict"),
        ("sixty tiles per hour", "one tile each minute", "equivalent"),
        ("sixty tiles per hour", "a tile every two minutes", "conflict"),
        ("sixty tiles per hour", "a basket every minute", "unknown"),
        ("sixty paper cranes per hour", "one paper crane each minute", "equivalent"),
        ("sixty paper cranes per hour", "a paper crane every two minutes", "conflict"),
        ("sixty paper cranes per hour", "one paper boat each minute", "unknown"),
        ("sixty paper cranes per hour", "a paper boat per minute", "unknown"),
        ("sixty paper cranes per hour", "one metal crane each minute", "unknown"),
        ("sixty paper cranes", "sixty paper boats", "unknown"),
        ("five small red paper boats", "five small red paper cranes", "unknown"),
        ("10 millilitres per minute", "0.6 litres per hour", "equivalent"),
        ("10 milliliters a minute", "0.5 litres per hour", "conflict"),
        ("a millilitre per second", "60 ml per minute", "equivalent"),
        ("one milliliter per second", "60 grams per minute", "conflict"),
        ("six litres a minute", "a litre every ten seconds", "equivalent"),
        ("six litres a minute", "a litre every five seconds", "conflict"),
        ("sixty ticks per hour", "one tick in a minute", "unknown"),
        ("three pins", "three pins plus four tacks", "unknown"),
    ],
)
def test_count_noun_modifiers_and_frequency(left, right, result):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    assert compare_quantities(left, right) == compare_quantities(right, left) == result


@pytest.mark.parametrize("noun,ok", [("crane", True), ("boat", False)])
def test_equivalent_rate_still_requires_the_counted_object(noun, ok):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    req, old = snapshot(
        f"Mo folded one paper {noun} per minute.",
        "Mo folded sixty paper cranes per hour.",
        rubric(("", "sixty paper cranes per hour", "60 paper cranes each hour")),
        "How many paper cranes did Mo fold per hour?",
    )
    assert "quantity" in old.points[0].risks
    point = reconcile(req, old, facts(finding())).points[0]
    assert (not point.risks) == ok
    if not ok:
        assert "quantity" in point.risks


def _review_property(req, old, actor):
    first = finding(1, [1, 2], actor=actor) | {"answer_fit": "complete"}
    second = finding(2, [3]) | {"answer_fit": "complete"}
    return reconcile(req, old, facts(first, second)).points


@pytest.mark.parametrize("actor", ["aligned", "irrelevant"])
@pytest.mark.parametrize(
    "first,ok",
    [
        ("The ribbon was 50 cm long.", True),
        ("The length of the ribbon was 50 cm.", True),
        ("The ribbon's length was fifty centimetres.", True),
        ("The ribbon was 50 cm wide.", False),
        ("The ribbon box was 50 cm long.", False),
        ("The ribbon was stored in a box that measured 50 cm.", False),
        ("The ribbon's box was 50 cm long.", False),
        ("The box for the ribbon measured 50 cm.", False),
    ],
)
def test_owner_must_govern_the_measurement_even_if_the_value_is_equivalent(first, ok, actor):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    req, old = snapshot(
        f"{first} The rope measured 200 cm.",
        "Ella picked up a ribbon. It measured half a metre. The rope measured two metres.",
        rubric(("ribbon", "half a metre", "0.50 metres"), ("rope", "two metres", "2 m")),
        "How long were the ribbon and the rope?",
    )
    old.points[0].risks = ["ownership", "quantity"]
    one, two = _review_property(req, old, actor)
    assert one.risks == ([] if ok else old.points[0].risks)
    assert not two.risks
    if not ok:
        old.points[0].risks = []
        unverified, _ = _review_property(req, old, actor)
        assert unverified.semantic.status == "insufficient"
        assert unverified.risks == ["insufficient"]


@pytest.mark.parametrize("actor", ["aligned", "irrelevant"])
@pytest.mark.parametrize(
    "location,ok",
    [
        ("north of the old mill", True),
        ("north of the mill", True),
        ("to the north of the mill", True),
        ("south of the mill", False),
        ("north of the castle", False),
        ("near a shed north of the mill", False),
        ("to the north of the old mill", True),
        ("to the north of the old school", False),
        ("to the south of the old mill", False),
        ("near a tower to the north of the old mill", False),
        ("north of the old school", False),
        ("south of the old mill", False),
    ],
)
def test_spatial_ownership_requires_the_whole_landmark(location, ok, actor):
    req, old = snapshot(
        f"The hotel stood {location}. The inn stood west of the castle.",
        "I stopped at a hotel. It stood north of the old mill. The inn stood west of the castle.",
        rubric(
            ("hotel", "north of the old mill", "north of the mill"),
            ("inn", "west of the castle", "west of a castle"),
        ),
        "Where were the hotel and the inn?",
    )
    old.points[0].risks = ["ownership"]
    one, two = _review_property(req, old, actor)
    assert one.risks == ([] if ok else ["ownership"])
    assert not two.risks


@pytest.mark.parametrize(
    "answer,ok",
    [
        ("The ribbon was 50 cm long. The rope measured 2 meters.", True),
        ("The ribbon is exactly 50 cm long. The rope measured precisely 2 meters.", True),
        ("The ribbon box is exactly 50 cm long. The rope measured 2 meters.", False),
        ("The ribbon is exactly 50 cm wide. The rope measured 2 meters.", False),
        ("The ribbon is about 50 cm long. The rope measured 2 meters.", False),
        ("The ribbon measured 2 meters. The rope was 50 cm long.", False),
        ("The ribbon was 50 cm long. The rope measured 4 meters.", False),
    ],
)
def test_measurements_can_belong_to_properties_but_must_not_migrate(answer, ok):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    req, old = snapshot(
        answer,
        "The ribbon measured half a metre. The rope measured two metres.",
        rubric(("ribbon", "half a metre", "0.50 metres"), ("rope", "two metres", "200 cm")),
        "How long were the ribbon and the rope?",
    )
    for p in old.points:
        p.risks = ["ownership", "quantity"]
    reviewed = reconcile(
        req, old, facts(finding(actor="irrelevant"), finding(2, actor="irrelevant"))
    )
    assert all(not p.risks for p in reviewed.points) == ok
    if ok:
        unchecked = reconcile(
            req, old, facts(finding(actor="irrelevant", quantity="irrelevant"), finding(2))
        )
        assert "ownership" in unchecked.points[0].risks and "quantity" in unchecked.points[0].risks


@pytest.mark.parametrize(
    "object_name,place,ok",
    [
        ("basket", "beside the brass bell", True),
        ("basket", "beside the brass lamp", False),
        ("kite", "beside the brass bell", False),
        ("basket", "was beside the brass bell", False),
    ],
)
def test_bare_location_can_inherit_the_requested_object_only(object_name, place, ok):
    req, old = snapshot(
        f"Pat: {place}. Roy: behind the drummer.",
        "Pat left a basket beside the brass bell. Roy sat behind the drummer.",
        rubric(
            ("Pat", "beside the brass bell", "by the bell"),
            ("Roy", "behind the drummer", "at the drummer's back"),
        ),
        f"Where did Pat leave the {object_name} and where did Roy sit?",
    )
    one, two = reconcile(req, old, facts(finding(), finding(2))).points
    assert (not one.risks) == ok
    assert not two.risks


@pytest.mark.parametrize("actor", ["aligned", "irrelevant"])
@pytest.mark.parametrize(
    "answer,ok",
    [
        ("Pat left a basket beside the brass bell", True),
        ("Pat left the basket beside the brass bell", True),
        ("Pat left a basket beside the brass lamp", False),
        ("Pat left a basket beside her brass bell", False),
        ("Pat left a kite beside the brass bell", False),
        ("Pat found a basket beside the brass bell", False),
        ("Pat was beside the brass bell", False),
        ("Pat's friend left a basket beside the brass bell", False),
        ("Pat did not leave a basket beside the brass bell", False),
    ],
)
@pytest.mark.parametrize("posture", ["sits", "was sitting"])
def test_location_preserves_actor_placement_and_object(answer, ok, actor, posture):
    req, old = snapshot(
        f"Roy {posture} behind the drummer and {answer}.",
        "Pat left a basket beside the brass bell. Roy sat behind the drummer.",
        rubric(
            ("Pat", "beside the brass bell", "by the bell"),
            ("Roy", "behind the drummer", "at the drummer's back"),
        ),
        "Where did Pat leave the basket and where did Roy sit?",
    )
    for point in old.points:
        point.risks = ["ownership"]
    first, second = reconcile(req, old, facts(finding(actor=actor), finding(2, actor=actor))).points
    assert (not first.risks) == ok
    assert not second.risks
    if not ok:
        old.points[0].risks = []
        assert reconcile(req, old, facts(finding(), finding(2))).points[0].risks


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("swapped", [False, True])
@pytest.mark.parametrize(
    "topics,subjects",
    [
        (("Lemons", "Limes"), ("the lemons", "the limes")),
        (("Lemons", "Limes"), ("the lemon", "the lime")),
        (("First crate", "Second crate"), ("the first crate", "the second crate")),
    ],
)
def test_only_an_explicit_topic_can_disambiguate_details_from_the_question(
    topics, subjects, reverse, swapped
):
    details = ("warm", "cold") if swapped else ("cold", "warm")
    claims = [f"{name}: {detail}" for name, detail in zip(topics, details, strict=True)]
    req, old = snapshot(
        ". ".join(reversed(claims) if reverse else claims) + ".",
        f"{subjects[0].capitalize()} felt cold. {subjects[1].capitalize()} felt warm.",
        rubric((subjects[0], "cold", "chilly"), (subjects[1], "warm", "hot")),
        "Which felt cold and which felt warm?",
    )
    for actor in ("aligned", "irrelevant"):
        result = reconcile(req, old, facts(finding(actor=actor), finding(2, actor=actor)))
        for claim, point in zip(claims, result.points, strict=True):
            assert "ownership" in point.semantic.previous_risks
            assert bool(point.risks) == swapped
            span = point.semantic.answer_quote
            assert req.text[span.start : span.end] == claim


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "predicate,ok",
    [
        ("carried a lantern", True),
        ("carried a rope", False),
        ("carried a lantern and a rope", False),
        ("dropped a lantern", False),
        ("never carried a lantern", False),
        ("had a crew that carried a lantern", False),
    ],
)
def test_colour_proform_requires_same_noun_and_action(reverse, predicate, ok):
    first, second = "the pink raft carried a rope", f"the blue one {predicate}"
    req, old = snapshot(
        f"{second} and {first}." if reverse else f"{first} and {second}.",
        "The pink raft carried a rope. The blue raft carried a lantern.",
        rubric(("the pink raft", "a rope", "some rope"), ("the blue raft", "a lantern", "a lamp")),
        "What did each raft carry?",
    )
    for actor in ("aligned", "irrelevant"):
        one, two = reconcile(req, old, facts(finding(actor=actor), finding(2, actor=actor))).points
        assert not one.risks
        assert (not two.risks) == ok
        quote = two.semantic.answer_quote
        assert req.text[quote.start : quote.end] == second
    if ok:
        unchecked = finding(2, actor="irrelevant", action="irrelevant", relation="irrelevant")
        assert "ownership" in reconcile(req, old, facts(finding(), unchecked)).points[1].risks
        original = req.text
        req.text = original.replace("pink raft carried", "pink raft's crew carried")
        assert reconcile(req, old, facts(finding(), finding(2))).points[0].risks
        req.text = original
        req.text = req.text.replace("pink raft", "pink train")
        assert reconcile(req, old, facts(finding(), finding(2))).points[1].risks
